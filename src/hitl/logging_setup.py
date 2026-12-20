"""Structured logging: one JSON object per line, ready for jq, Loki, ELK or CloudWatch.

Three streams, all on stdout and (optionally) in rotating files under LOG_DIR:

    logs/app.jsonl    everything: HTTP requests, startup, errors, LLM calls, audit events
    logs/llm.jsonl    logger `hitl.llm`:   every chat-model call and tool call
    logs/audit.jsonl  logger `hitl.audit`: approvals requested/decided, refunds, chat turns

Every record carries the current `request_id` and `thread_id` (from contextvars), so one
conversation can be followed across requests: `jq 'select(.thread_id=="…")' logs/app.jsonl`.

Log a structured event with `log.info("approval.decided", extra={"event": {...}})`;
the fields of `event` are merged into the JSON object.
"""

from __future__ import annotations

import json
import logging
import logging.config
import re
import socket
import traceback
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)
thread_id_var: ContextVar[str | None] = ContextVar("thread_id", default=None)

LLM_LOGGER = "hitl.llm"
AUDIT_LOGGER = "hitl.audit"

# Never write credentials, whatever ends up in a message or an exception.
_SECRET_PATTERNS = [
    (re.compile(r"gsk_[A-Za-z0-9]{20,}"), "gsk_***"),
    (re.compile(r"sk-ant-[A-Za-z0-9_\-]{20,}"), "sk-ant-***"),
    (re.compile(r"sk-(?:proj-)?[A-Za-z0-9_\-]{20,}"), "sk-***"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{16,}"), r"\1***"),
    (re.compile(r"(?i)(postgres(?:ql)?(?:\+\w+)?://[^:/\s]+:)[^@\s]+@"), r"\1***@"),
]

_RESERVED = set(vars(logging.makeLogRecord({}))) | {
    "message", "asctime", "event", "color_message"}
_HOSTNAME = socket.gethostname()


def redact(text: str) -> str:
    for pattern, repl in _SECRET_PATTERNS:
        text = pattern.sub(repl, text)
    return text


def _scrub(value: Any) -> Any:
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {k: _scrub(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_scrub(v) for v in value]
    return value


class ContextFilter(logging.Filter):
    """Stamp each record with the request and conversation it belongs to."""

    def filter(self, record: logging.LogRecord) -> bool:
        if not getattr(record, "request_id", None):
            record.request_id = request_id_var.get()
        if not getattr(record, "thread_id", None):
            record.thread_id = thread_id_var.get()
        return True


def _install_record_factory() -> None:
    """Stamp request_id/thread_id when a record is created, so every handler sees them
    (including records from LangGraph's worker threads, which copy the context)."""
    base = logging.getLogRecordFactory()
    if getattr(base, "_hitl_context", False):
        return

    def factory(*args: Any, **kwargs: Any) -> logging.LogRecord:
        record = base(*args, **kwargs)
        record.request_id = request_id_var.get()
        record.thread_id = thread_id_var.get()
        return record

    factory._hitl_context = True  # type: ignore[attr-defined]
    logging.setLogRecordFactory(factory)


_install_record_factory()


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        out: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
            "request_id": getattr(record, "request_id", None),
            "thread_id": getattr(record, "thread_id", None),
            "host": _HOSTNAME,
        }
        event = getattr(record, "event", None)
        if isinstance(event, dict):
            out.update(event)
        # Any other `extra=` keys
        for key, value in record.__dict__.items():
            if key not in _RESERVED and key not in out and not key.startswith("_"):
                out[key] = value
        if record.exc_info:
            out["exc_type"] = record.exc_info[0].__name__ if record.exc_info[0] else None
            out["exc"] = "".join(traceback.format_exception(*record.exc_info))
        out = {k: v for k, v in out.items() if v is not None}
        return json.dumps(_scrub(out), ensure_ascii=False, default=str)


class TextFormatter(logging.Formatter):
    """Human-readable variant for a dev terminal (LOG_FORMAT=text)."""

    def format(self, record: logging.LogRecord) -> str:
        ts = datetime.fromtimestamp(record.created).strftime("%H:%M:%S.%f")[:-3]
        ctx = " ".join(
            f"{k}={str(v)[:8]}"
            for k in ("request_id", "thread_id")
            if (v := getattr(record, k, None))
        )
        line = f"{ts} {record.levelname:<7} {record.name:<14} {record.getMessage()}"
        event = getattr(record, "event", None)
        if isinstance(event, dict):
            brief = {k: v for k, v in event.items() if k not in ("messages", "output", "input")}
            line += " " + json.dumps(brief, ensure_ascii=False, default=str)
        if ctx:
            line += f"  [{ctx}]"
        if record.exc_info:
            line += "\n" + "".join(traceback.format_exception(*record.exc_info))
        return redact(line)


def configure_logging(
    level: str = "INFO",
    fmt: str = "json",
    log_dir: str | None = None,
    max_bytes: int = 20 * 1024 * 1024,
    backups: int = 10,
) -> None:
    """Configure the root logger, uvicorn's loggers and the LLM/audit streams."""
    handlers: dict[str, dict[str, Any]] = {
        "console": {
            "class": "logging.StreamHandler",
            "stream": "ext://sys.stdout",
            "formatter": fmt if fmt in ("json", "text") else "json",
            "filters": ["context"],
        }
    }
    root_handlers = ["console"]
    if log_dir:
        Path(log_dir).mkdir(parents=True, exist_ok=True)

        def rotating(name: str) -> dict[str, Any]:
            return {
                "class": "logging.handlers.RotatingFileHandler",
                "filename": str(Path(log_dir) / f"{name}.jsonl"),
                "maxBytes": max_bytes,
                "backupCount": backups,
                "encoding": "utf-8",
                "formatter": "json",  # files are always JSON
                "filters": ["context"],
            }

        handlers |= {"app_file": rotating("app"), "llm_file": rotating("llm"),
                     "audit_file": rotating("audit")}
        root_handlers.append("app_file")

    logging.config.dictConfig({
        "version": 1,
        "disable_existing_loggers": False,
        "filters": {"context": {"()": ContextFilter}},
        "formatters": {"json": {"()": JsonFormatter}, "text": {"()": TextFormatter}},
        "handlers": handlers,
        "root": {"level": level.upper(), "handlers": root_handlers},
        "loggers": {
            # Requests are logged by our middleware with timings and request IDs.
            "uvicorn.access": {"level": "WARNING", "handlers": [], "propagate": True},
            "uvicorn": {"level": level.upper(), "handlers": [], "propagate": True},
            "uvicorn.error": {"level": level.upper(), "handlers": [], "propagate": True},
            # Chatty libraries
            "httpx": {"level": "WARNING"},
            "httpcore": {"level": "WARNING"},
            "fastembed": {"level": "WARNING"},
            "huggingface_hub": {"level": "WARNING"},
            "groq": {"level": "WARNING"},
            "anthropic": {"level": "WARNING"},
            "openai": {"level": "WARNING"},
            LLM_LOGGER: {"level": "INFO",
                         "handlers": ["llm_file"] if log_dir else [], "propagate": True},
            AUDIT_LOGGER: {"level": "INFO",
                           "handlers": ["audit_file"] if log_dir else [], "propagate": True},
        },
    })
