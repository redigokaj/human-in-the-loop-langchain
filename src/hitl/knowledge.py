"""The company knowledge base, stored next to the app data.

- Postgres (Docker): the pgvector extension, HNSW index, cosine distance.
- SQLite (local dev): SQLite AI's sqlite-vector extension (pip: sqliteai-vector).

Markdown files in `data/knowledge` are split on `##` headings, embedded with
fastembed and synced into the `knowledge_chunks` table: new or changed chunks are
added, chunks that no longer exist (or were embedded by another model) are removed.
"""

from __future__ import annotations

import hashlib
import importlib.resources
import json
import logging
import re
from pathlib import Path
from typing import Any

from sqlalchemy import Connection, event, text
from sqlalchemy.engine import Engine

from .config import Settings
from .embeddings import Embedder

log = logging.getLogger(__name__)

TABLE = "knowledge_chunks"


class KnowledgeBase:
    """Shared sync logic; subclasses supply the storage and the nearest-neighbour query."""

    name = "base"

    def __init__(self, engine: Engine, embedder: Embedder):
        self.engine = engine
        self.embedder = embedder
        with self.engine.begin() as conn:
            self._create_schema(conn)

    @classmethod
    def from_settings(cls, settings: Settings, engine: Engine) -> KnowledgeBase:
        embedder = Embedder(settings.embedding_model, settings.embedding_cache_dir,
                            settings.embedding_dim)
        store = PgVectorKnowledgeBase if settings.is_postgres else SqliteVectorKnowledgeBase
        return store(engine, embedder)

    # ---------------------------------------------------------------- public
    def ingest_dir(self, directory: str | Path) -> int:
        """Sync the table with the markdown files. Only new or changed chunks are embedded."""
        chunks = {c["id"]: c for p in sorted(Path(directory).glob("*.md"))
                  for c in split_markdown(p)}
        model = self.embedder.model_name
        with self.engine.begin() as conn:
            self._prepare(conn)
            stored = {row.chunk_id: row.model for row in conn.execute(
                text(f"SELECT chunk_id, model FROM {TABLE}"))}
            stale = [cid for cid, m in stored.items() if cid not in chunks or m != model]
            new = [c for cid, c in chunks.items() if stored.get(cid) != model]
            for cid in stale:
                conn.execute(text(f"DELETE FROM {TABLE} WHERE chunk_id = :id"), {"id": cid})
            if new:
                vectors = self.embedder.embed_documents([c["text"] for c in new])
                for c, vec in zip(new, vectors, strict=True):
                    self._insert(conn, c, model, vec)
        log.info("knowledge.synced", extra={"event": {
            "event": "knowledge.synced", "store": self.name, "chunks": len(chunks),
            "added": len(new), "removed": len(stale), "model": model}})
        return len(chunks)

    def search(self, query: str, k: int = 4) -> list[dict[str, Any]]:
        if self.count() == 0:
            return []
        vec = self.embedder.embed_query(query)
        with self.engine.begin() as conn:
            self._prepare(conn)
            rows = self._nearest(conn, vec, k)
        return [{"text": r.text, "source": r.source, "section": r.section,
                 "score": round(1 - float(r.distance), 3)} for r in rows]

    def count(self) -> int:
        with self.engine.connect() as conn:
            return conn.execute(text(f"SELECT count(*) FROM {TABLE}")).scalar_one()

    # ------------------------------------------------------------- per store
    def _create_schema(self, conn: Connection) -> None:
        raise NotImplementedError

    def _prepare(self, conn: Connection) -> None:
        """Per-connection setup before vector operations (none by default)."""

    def _insert(self, conn: Connection, chunk: dict[str, str], model: str,
                vec: list[float]) -> None:
        raise NotImplementedError

    def _nearest(self, conn: Connection, vec: list[float], k: int):
        raise NotImplementedError


class PgVectorKnowledgeBase(KnowledgeBase):
    name = "pgvector"

    def _create_schema(self, conn: Connection) -> None:
        dim = self.embedder.dim
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        conn.execute(text(f"""
            CREATE TABLE IF NOT EXISTS {TABLE} (
                chunk_id  TEXT PRIMARY KEY,
                source    TEXT NOT NULL,
                section   TEXT NOT NULL,
                text      TEXT NOT NULL,
                model     TEXT NOT NULL,
                embedding vector({dim}) NOT NULL
            )"""))
        conn.execute(text(f"CREATE INDEX IF NOT EXISTS {TABLE}_embedding_hnsw "
                          f"ON {TABLE} USING hnsw (embedding vector_cosine_ops)"))

    def _insert(self, conn, chunk, model, vec) -> None:
        conn.execute(text(f"""
            INSERT INTO {TABLE} (chunk_id, source, section, text, model, embedding)
            VALUES (:id, :source, :section, :text, :model, CAST(:emb AS vector))
            ON CONFLICT (chunk_id) DO NOTHING"""),
            {**_row(chunk), "model": model, "emb": json.dumps(vec)})

    def _nearest(self, conn, vec, k):
        return conn.execute(text(f"""
            SELECT text, source, section, embedding <=> CAST(:q AS vector) AS distance
            FROM {TABLE} ORDER BY distance LIMIT :k"""), {"q": json.dumps(vec), "k": k}).all()


def _load_sqlite_vector(dbapi_conn, _record) -> None:
    path = importlib.resources.files("sqlite_vector.binaries") / "vector"
    try:
        dbapi_conn.enable_load_extension(True)
        dbapi_conn.load_extension(str(path))
        dbapi_conn.enable_load_extension(False)
    except AttributeError as exc:
        raise RuntimeError(
            "This Python's sqlite3 cannot load extensions, which sqlite-vector needs. "
            "Use the uv-managed Python (`uv run hitl`), or a Python built with "
            "--enable-loadable-sqlite-extensions.") from exc


class SqliteVectorKnowledgeBase(KnowledgeBase):
    name = "sqlite-vector"

    def __init__(self, engine: Engine, embedder: Embedder):
        if not event.contains(engine, "connect", _load_sqlite_vector):
            event.listen(engine, "connect", _load_sqlite_vector)
            engine.dispose()  # pooled connections opened before this lack the extension
        super().__init__(engine, embedder)

    @property
    def _options(self) -> str:
        # Vectors from the embedder are unit length: normalized=1 makes cosine a dot product.
        return f"dimension={self.embedder.dim},type=FLOAT32,distance=COSINE,normalized=1"

    def _create_schema(self, conn: Connection) -> None:
        # sqlite-vector needs an INTEGER rowid; chunk_id stays the stable content hash.
        conn.execute(text(f"""
            CREATE TABLE IF NOT EXISTS {TABLE} (
                id        INTEGER PRIMARY KEY,
                chunk_id  TEXT NOT NULL UNIQUE,
                source    TEXT NOT NULL,
                section   TEXT NOT NULL,
                text      TEXT NOT NULL,
                model     TEXT NOT NULL,
                embedding BLOB NOT NULL
            )"""))

    def _prepare(self, conn: Connection) -> None:
        # vector_init is per connection; it is idempotent and takes microseconds.
        conn.execute(text("SELECT vector_init(:t, 'embedding', :o)"),
                     {"t": TABLE, "o": self._options})

    def _insert(self, conn, chunk, model, vec) -> None:
        conn.execute(text(f"""
            INSERT OR IGNORE INTO {TABLE} (chunk_id, source, section, text, model, embedding)
            VALUES (:id, :source, :section, :text, :model, vector_as_f32(:emb))"""),
            {**_row(chunk), "model": model, "emb": json.dumps(vec)})

    def _nearest(self, conn, vec, k):
        # Exact scan: right for a small knowledge base. For large tables run
        # vector_quantize() after ingest and query vector_quantize_scan() instead.
        return conn.execute(text(f"""
            SELECT c.text, c.source, c.section, v.distance
            FROM vector_full_scan(:t, 'embedding', vector_as_f32(:q), :k) AS v
            JOIN {TABLE} AS c ON c.id = v.rowid
            ORDER BY v.distance"""), {"t": TABLE, "q": json.dumps(vec), "k": k}).all()


def _row(chunk: dict[str, str]) -> dict[str, str]:
    return {"id": chunk["id"], "source": chunk["source"], "section": chunk["section"],
            "text": chunk["text"]}


def split_markdown(path: Path) -> list[dict[str, str]]:
    text_ = path.read_text(encoding="utf-8")
    title_match = re.search(r"^# (.+)$", text_, re.M)
    title = title_match.group(1).strip() if title_match else path.stem
    parts = re.split(r"^## ", text_, flags=re.M)
    chunks = []
    intro = re.sub(r"^# .+$", "", parts[0], flags=re.M).strip()
    if intro:
        chunks.append((title, intro))
    for part in parts[1:]:
        heading, _, body = part.partition("\n")
        if body.strip():
            chunks.append((heading.strip(), body.strip()))
    out = []
    for section, body in chunks:
        doc = f"{title} — {section}\n{body}"
        out.append({
            "id": hashlib.sha1(f"{path.name}:{section}:{body}".encode()).hexdigest(),
            "text": doc,
            "source": path.name,
            "section": section,
        })
    return out
