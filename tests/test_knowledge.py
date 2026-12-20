"""Knowledge base: sqlite-vector always; pgvector too when TEST_POSTGRES_URL is set, e.g.

    TEST_POSTGRES_URL=postgresql+psycopg://hitl:hitl@localhost:5433/hitl \
        uv run pytest tests/test_knowledge.py

The Postgres run uses a throwaway schema, so the app's own table is never touched.
"""

import os
import shutil
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

from hitl.config import ROOT_DIR, Settings
from hitl.embeddings import Embedder
from hitl.knowledge import (
    KnowledgeBase,
    PgVectorKnowledgeBase,
    SqliteVectorKnowledgeBase,
    split_markdown,
)

KNOWLEDGE = ROOT_DIR / "data" / "knowledge"


def test_split_markdown_by_section(tmp_path: Path):
    f = tmp_path / "x.md"
    f.write_text("# Title\nIntro text.\n\n## One\nFirst.\n\n## Two\nSecond.\n")
    chunks = split_markdown(f)
    assert [c["section"] for c in chunks] == ["Title", "One", "Two"]
    assert chunks[1]["text"] == "Title — One\nFirst."
    assert len({c["id"] for c in chunks}) == 3


def test_knowledge_files_exist():
    assert len(list(KNOWLEDGE.glob("*.md"))) >= 3


@pytest.fixture(scope="module")
def embedder() -> Embedder:
    s = Settings(_env_file=None)
    emb = Embedder(s.embedding_model, s.embedding_cache_dir, s.embedding_dim)
    try:
        emb.embed_query("warm up")
    except Exception as exc:  # noqa: BLE001 - the model is downloaded once
        pytest.skip(f"Embedding model unavailable: {exc}")
    return emb


def _sqlite_kb(tmp_path, embedder):
    engine = create_engine(f"sqlite:///{tmp_path / 'kb.db'}")
    return SqliteVectorKnowledgeBase(engine, embedder), engine.dispose


def _pg_kb(tmp_path, embedder):
    url = os.getenv("TEST_POSTGRES_URL")
    if not url:
        pytest.skip("set TEST_POSTGRES_URL to test pgvector")
    schema = f"test_kb_{uuid.uuid4().hex[:8]}"
    admin = create_engine(url)
    with admin.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_engine(url, connect_args={"options": f"-csearch_path={schema},public"})

    def cleanup():
        engine.dispose()
        with admin.begin() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()

    return PgVectorKnowledgeBase(engine, embedder), cleanup


@pytest.fixture(params=["sqlite-vector", "pgvector"])
def kb_factory(request, tmp_path, embedder):
    cleanups = []

    def make() -> KnowledgeBase:
        build = _sqlite_kb if request.param == "sqlite-vector" else _pg_kb
        kb, cleanup = build(tmp_path, embedder)
        cleanups.append(cleanup)
        return kb

    yield make
    for c in cleanups:
        c()


@pytest.fixture
def kb(kb_factory) -> KnowledgeBase:
    kb = kb_factory()
    kb.ingest_dir(KNOWLEDGE)
    return kb


def test_ingest_counts_every_chunk(kb):
    expected = sum(len(split_markdown(p)) for p in KNOWLEDGE.glob("*.md"))
    assert kb.count() == expected


def test_ingest_is_idempotent(kb):
    before = kb.count()
    kb.ingest_dir(KNOWLEDGE)
    assert kb.count() == before


def test_sync_removes_edited_and_deleted_articles(kb_factory, tmp_path):
    docs = tmp_path / "docs"
    shutil.copytree(KNOWLEDGE, docs)
    kb = kb_factory()
    kb.ingest_dir(docs)
    before = kb.count()

    (docs / "store-credit.md").unlink()
    shipping = docs / "shipping.md"
    shipping.write_text(shipping.read_text().replace("3 to 6 working days", "2 to 4 working days"))
    kb.ingest_dir(docs)

    assert kb.count() == before - len(split_markdown(KNOWLEDGE / "store-credit.md"))
    texts = " ".join(h["text"] for h in kb.search("standard delivery time", k=5))
    assert "2 to 4 working days" in texts
    assert "3 to 6 working days" not in texts  # the old version is gone
    assert all(h["source"] != "store-credit.md" for h in kb.search("store credit voucher", k=5))


@pytest.mark.parametrize(
    ("question", "expected_source"),
    [
        ("How many days do I have to return something?", "refunds-and-returns.md"),
        ("How long does delivery take?", "shipping.md"),
        ("How do I clean my oak table?", "warranty-and-care.md"),
    ],
)
def test_search_finds_the_right_article(kb, question, expected_source):
    hits = kb.search(question, k=2)
    assert hits[0]["source"] == expected_source


def test_scores_are_cosine_similarities(kb):
    hits = kb.search("refund policy", k=4)
    assert len(hits) == 4
    scores = [h["score"] for h in hits]
    assert all(0 <= s <= 1 for s in scores)
    assert scores == sorted(scores, reverse=True)
    assert set(hits[0]) == {"text", "source", "section", "score"}


def test_empty_knowledge_base_returns_nothing(kb_factory):
    assert kb_factory().search("anything") == []
