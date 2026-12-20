"""Text embeddings with fastembed (ONNX, no PyTorch).

Default model: BAAI/bge-small-en-v1.5, 384 dimensions, unit-length vectors,
so cosine distance = 1 - dot product. Downloaded once into EMBEDDING_CACHE_DIR
(baked into the Docker image at build time).
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path

log = logging.getLogger(__name__)


class Embedder:
    def __init__(self, model_name: str, cache_dir: str | None = None, dim: int = 384):
        self.model_name = model_name
        self.cache_dir = cache_dir
        self.dim = dim
        self._model = None
        self._lock = threading.Lock()

    def _load(self):
        with self._lock:
            if self._model is None:
                from fastembed import TextEmbedding

                if self.cache_dir:
                    Path(self.cache_dir).mkdir(parents=True, exist_ok=True)
                log.info("Loading embedding model %s", self.model_name)
                self._model = TextEmbedding(self.model_name, cache_dir=self.cache_dir)
            return self._model

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        vectors = [v.tolist() for v in self._load().embed(texts)]
        self._check(vectors)
        return vectors

    def embed_query(self, text: str) -> list[float]:
        # bge models embed queries with an instruction prefix; fastembed handles it.
        vector = next(iter(self._load().query_embed(text))).tolist()
        self._check([vector])
        return vector

    def _check(self, vectors: list[list[float]]) -> None:
        if vectors and len(vectors[0]) != self.dim:
            raise ValueError(f"{self.model_name} returns {len(vectors[0])} dimensions, but "
                             f"EMBEDDING_DIM is {self.dim}. Set EMBEDDING_DIM to match.")
