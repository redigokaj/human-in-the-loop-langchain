"""Where paused runs live. Without a checkpointer there is nothing to come back to.

SQLite on one machine; Postgres in Docker so any server can resume a run.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path

from langgraph.checkpoint.base import BaseCheckpointSaver

from .config import Settings


def create_checkpointer(settings: Settings) -> tuple[BaseCheckpointSaver, Callable[[], None]]:
    if settings.is_postgres:
        from langgraph.checkpoint.postgres import PostgresSaver
        from psycopg.rows import dict_row
        from psycopg_pool import ConnectionPool

        pool = ConnectionPool(
            settings.postgres_dsn,
            min_size=1,
            max_size=10,
            kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
            open=True,
        )
        saver = PostgresSaver(pool)
        saver.setup()
        return saver, pool.close

    from langgraph.checkpoint.sqlite import SqliteSaver

    path = settings.checkpoint_sqlite_path
    if path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False)
    saver = SqliteSaver(conn)
    saver.setup()
    return saver, conn.close
