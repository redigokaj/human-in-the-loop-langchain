"""Entry point: `uv run hitl` (add --reload for development)."""

from __future__ import annotations

import argparse
import os

import uvicorn


def main() -> None:
    from .config import get_settings

    settings = get_settings()
    parser = argparse.ArgumentParser(description="Human in the loop - LangChain API")
    parser.add_argument("--host", default=os.getenv("API_HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=settings.api_port)
    parser.add_argument("--reload", action="store_true")
    args = parser.parse_args()

    # log_config=None: keep our JSON logging instead of uvicorn's default config.
    uvicorn.run("hitl.main:app", host=args.host, port=args.port, reload=args.reload,
                log_config=None, access_log=False)


def _make_app():
    from .api import create_app
    from .config import get_settings
    from .logging_setup import configure_logging

    settings = get_settings()
    configure_logging(settings.log_level, settings.log_format, settings.log_dir or None,
                      settings.log_max_bytes, settings.log_backup_count)
    return create_app(settings)


app = _make_app()

if __name__ == "__main__":
    main()
