# Backend: FastAPI + LangChain agent
FROM python:3.13-slim

COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    EMBEDDING_CACHE_DIR=/opt/models

WORKDIR /app

# Dependencies first, for layer caching
COPY pyproject.toml uv.lock .python-version ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

COPY src ./src
COPY data/knowledge ./data/knowledge
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev

# Bake the embedding model into the image so startup needs no download
RUN python -c "from hitl.config import get_settings as g; from hitl.embeddings import Embedder; \
s = g(); Embedder(s.embedding_model, s.embedding_cache_dir, s.embedding_dim).embed_query('warm up')"

EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --start-period=60s --retries=10 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/api/health')"
CMD ["hitl", "--host", "0.0.0.0", "--port", "8000"]
