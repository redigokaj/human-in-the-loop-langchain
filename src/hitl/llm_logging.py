"""A LangChain callback handler that logs every LLM call and tool call to `hitl.llm`.

Events:
    llm.start / llm.end / llm.error    chat model calls: model, messages, reply, tool calls,
                                       token usage and latency
    tool.start / tool.end / tool.error tool runs: name, input, output, latency

Message content is included unless LOG_LLM_CONTENT=false, and truncated to
LOG_MAX_CONTENT_CHARS. The system prompt is logged by length and hash only.
"""

from __future__ import annotations

import hashlib
import logging
import time
from typing import Any
from uuid import UUID

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import BaseMessage
from langchain_core.outputs import LLMResult

from .logging_setup import LLM_LOGGER

log = logging.getLogger(LLM_LOGGER)


def _truncate(text: str, limit: int) -> str:
    return text if len(text) <= limit else f"{text[:limit]}… [+{len(text) - limit} chars]"


def _content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                parts.append(block.get("text", ""))
        return "".join(parts)
    return str(content)


class LLMLoggingHandler(BaseCallbackHandler):
    """Thread-safe enough for our use: state is keyed by the run ID."""

    raise_error = False  # logging must never break the agent

    def __init__(self, provider: str, *, log_content: bool = True, max_chars: int = 4000):
        self.provider = provider
        self.log_content = log_content
        self.max_chars = max_chars
        self._started: dict[UUID, float] = {}

    # ---------------------------------------------------------------- helpers
    def _message(self, m: BaseMessage) -> dict[str, Any]:
        out: dict[str, Any] = {"role": m.type}
        text = _content_text(m.content)
        if m.type == "system":
            out["chars"] = len(text)
            out["sha256"] = hashlib.sha256(text.encode()).hexdigest()[:12]
            return out
        if self.log_content:
            out["content"] = _truncate(text, self.max_chars)
        else:
            out["chars"] = len(text)
        tool_calls = getattr(m, "tool_calls", None)
        if tool_calls:
            out["tool_calls"] = [{"id": tc.get("id"), "name": tc["name"],
                                  "args": tc["args"] if self.log_content else "…"}
                                 for tc in tool_calls]
        if m.type == "tool":
            out["tool_call_id"] = getattr(m, "tool_call_id", None)
            out["name"] = getattr(m, "name", None)
        return out

    def _elapsed_ms(self, run_id: UUID) -> float | None:
        start = self._started.pop(run_id, None)
        return round((time.perf_counter() - start) * 1000, 1) if start else None

    @staticmethod
    def _ids(run_id: UUID, parent_run_id: UUID | None) -> dict[str, Any]:
        return {"run_id": str(run_id),
                "parent_run_id": str(parent_run_id) if parent_run_id else None}

    # ------------------------------------------------------------ chat models
    def on_chat_model_start(self, serialized: dict[str, Any], messages: list[list[BaseMessage]],
                            *, run_id: UUID, parent_run_id: UUID | None = None,
                            metadata: dict[str, Any] | None = None, **kwargs: Any) -> None:
        self._started[run_id] = time.perf_counter()
        md = metadata or {}
        flat = messages[0] if messages else []
        log.info("llm.start", extra={"event": {
            "event": "llm.start", **self._ids(run_id, parent_run_id),
            "provider": md.get("ls_provider", self.provider),
            "model": md.get("ls_model_name"),
            "temperature": md.get("ls_temperature"),
            "langgraph_step": md.get("langgraph_step"),
            "message_count": len(flat),
            "messages": [self._message(m) for m in flat],
        }})

    def on_llm_end(self, response: LLMResult, *, run_id: UUID,
                   parent_run_id: UUID | None = None, **kwargs: Any) -> None:
        first = response.generations[0] if response.generations else []
        gen = first[0] if first else None
        msg = getattr(gen, "message", None)
        usage = getattr(msg, "usage_metadata", None) or {}
        meta = getattr(msg, "response_metadata", None) or {}
        event: dict[str, Any] = {
            "event": "llm.end", **self._ids(run_id, parent_run_id),
            "provider": self.provider,
            "model": meta.get("model_name") or meta.get("model"),
            "latency_ms": self._elapsed_ms(run_id),
            "finish_reason": meta.get("finish_reason") or meta.get("stop_reason"),
            "input_tokens": usage.get("input_tokens"),
            "output_tokens": usage.get("output_tokens"),
            "total_tokens": usage.get("total_tokens"),
        }
        if msg is not None:
            event["output"] = self._message(msg)
        log.info("llm.end", extra={"event": event})

    def on_llm_error(self, error: BaseException, *, run_id: UUID,
                     parent_run_id: UUID | None = None, **kwargs: Any) -> None:
        log.error("llm.error", extra={"event": {
            "event": "llm.error", **self._ids(run_id, parent_run_id),
            "provider": self.provider, "latency_ms": self._elapsed_ms(run_id),
            "error_type": type(error).__name__, "error": str(error)[:2000],
        }})

    # ------------------------------------------------------------------ tools
    def on_tool_start(self, serialized: dict[str, Any], input_str: str, *, run_id: UUID,
                      parent_run_id: UUID | None = None, inputs: dict[str, Any] | None = None,
                      **kwargs: Any) -> None:
        self._started[run_id] = time.perf_counter()
        log.info("tool.start", extra={"event": {
            "event": "tool.start", **self._ids(run_id, parent_run_id),
            "tool": (serialized or {}).get("name") or kwargs.get("name"),
            "input": _truncate(str(inputs if inputs is not None else input_str), self.max_chars)
            if self.log_content else "…",
        }})

    def on_tool_end(self, output: Any, *, run_id: UUID, parent_run_id: UUID | None = None,
                    **kwargs: Any) -> None:
        text = _content_text(getattr(output, "content", output))
        log.info("tool.end", extra={"event": {
            "event": "tool.end", **self._ids(run_id, parent_run_id),
            "tool": kwargs.get("name") or getattr(output, "name", None),
            "latency_ms": self._elapsed_ms(run_id),
            "status": getattr(output, "status", None),
            "output": _truncate(text, self.max_chars) if self.log_content else f"{len(text)} chars",
        }})

    def on_tool_error(self, error: BaseException, *, run_id: UUID,
                      parent_run_id: UUID | None = None, **kwargs: Any) -> None:
        # GraphInterrupt is how a human-in-the-loop pause travels; it is not a failure.
        if type(error).__name__ in ("GraphInterrupt", "NodeInterrupt"):
            self._started.pop(run_id, None)
            log.info("tool.paused", extra={"event": {
                "event": "tool.paused", **self._ids(run_id, parent_run_id),
                "tool": kwargs.get("name")}})
            return
        log.error("tool.error", extra={"event": {
            "event": "tool.error", **self._ids(run_id, parent_run_id),
            "tool": kwargs.get("name"), "latency_ms": self._elapsed_ms(run_id),
            "error_type": type(error).__name__, "error": str(error)[:2000],
        }})
