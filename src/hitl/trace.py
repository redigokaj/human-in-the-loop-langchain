"""Read the JSON logs back as a timeline.

    uv run hitl-trace                     # list recent conversations
    uv run hitl-trace <thread_id>         # one conversation: messages, LLM calls, decisions
    uv run hitl-trace <thread_id> --full  # also print the messages sent to the model
    uv run hitl-trace --audit             # every approval decision, newest last

Reads logs/app.jsonl and its rotated files (app.jsonl.1 …). Use --dir for another folder.
"""

from __future__ import annotations

import argparse
import json
from collections import OrderedDict
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from .config import get_settings


def read_events(log_dir: Path, name: str = "app") -> Iterator[dict[str, Any]]:
    files = sorted(log_dir.glob(f"{name}.jsonl*"),
                   key=lambda p: -int(p.suffix[1:]) if p.suffix[1:].isdigit() else 0)
    for path in files:
        with path.open(encoding="utf-8") as fh:
            for line in fh:
                try:
                    yield json.loads(line)
                except json.JSONDecodeError:
                    continue


def _short(v: Any, n: int = 160) -> str:
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str)
    s = s.replace("\n", " ⏎ ")
    return s if len(s) <= n else s[: n - 1] + "…"


def _line(e: dict[str, Any], full: bool) -> str | None:
    ts = e.get("ts", "")[11:23]
    ev = e.get("event")
    match ev:
        case "conversation.started":
            return f"{ts}  ▶ conversation started  provider={e.get('provider')} model={e.get('model')}"
        case "chat.user_message":
            return f"{ts}  👤 customer: {_short(e.get('content'), 400)}"
        case "chat.assistant_reply":
            return f"{ts}  🤖 assistant: {_short(e.get('content'), 400)}"
        case "llm.start":
            out = f"{ts}     llm.start  {e.get('model')}  {e.get('message_count')} messages"
            if full:
                out += "".join(f"\n               [{m.get('role')}] {_short(m.get('content', m), 300)}"
                               for m in e.get("messages", []))
            return out
        case "llm.end":
            o = e.get("output") or {}
            what = (", ".join(f"{t['name']}({_short(t.get('args'), 80)})" for t in o["tool_calls"])
                    if o.get("tool_calls") else _short(o.get("content", ""), 100))
            return (f"{ts}     llm.end    {e.get('latency_ms')} ms  "
                    f"tokens {e.get('input_tokens')}→{e.get('output_tokens')}  {what}")
        case "llm.error" | "tool.error" | "agent.error":
            return f"{ts}  ❌ {ev}: {e.get('error_type')} {_short(e.get('error', ''))}"
        case "tool.end":
            return f"{ts}     tool  {e.get('tool')}  {e.get('latency_ms')} ms  → {_short(e.get('output'), 100)}"
        case "agent.turn":
            return f"{ts}     turn {e.get('kind')}: {e.get('outcome')} in {e.get('duration_ms')} ms"
        case "approval.requested":
            return f"{ts}  ⏸  REVIEW REQUESTED {e.get('tool')} {_short(e.get('proposed_args'))}"
        case "approval.decision_refused":
            return (f"{ts}  ⛔ decision refused: {e.get('reviewer_id')} {e.get('decision')} "
                    f"→ {e.get('reason')}")
        case str() if ev.startswith("approval."):
            extra = ""
            if e.get("executed_args") and e.get("executed_args") != e.get("proposed_args"):
                extra = f" → executed {_short(e.get('executed_args'))}"
            if e.get("message"):
                extra += f" · “{_short(e.get('message'), 200)}”"
            status = ev.split(".", 1)[1]
            icon = {"approved": "✅", "edited": "✏️ ", "rejected": "🚫", "expired": "⌛"}.get(status, "•")
            return (f"{ts}  {icon} {status.upper()} by {e.get('reviewer_name')} "
                    f"({e.get('reviewer_role')}) after {e.get('wait_seconds')}s{extra}")
        case str() if ev.startswith("refund."):
            return f"{ts}  💶 {ev}: EUR {e.get('amount_eur')} on {e.get('order_id')} — {_short(e.get('result'))}"
    return None


def main() -> None:
    parser = argparse.ArgumentParser(description="Inspect the JSON logs")
    parser.add_argument("thread_id", nargs="?")
    parser.add_argument("--dir", default=get_settings().log_dir)
    parser.add_argument("--full", action="store_true", help="print prompts sent to the model")
    parser.add_argument("--audit", action="store_true", help="list all approval decisions")
    args = parser.parse_args()
    log_dir = Path(args.dir)

    if args.audit:
        for e in read_events(log_dir, "audit"):
            if str(e.get("event", "")).startswith(("approval.", "refund.")):
                line = _line(e, False)
                if line:
                    print(f"{e.get('ts', '')[:10]} {line}  [thread {str(e.get('thread_id'))[:8]}]")
        return

    if not args.thread_id:
        threads: OrderedDict[str, dict[str, Any]] = OrderedDict()
        for e in read_events(log_dir):
            tid = e.get("thread_id")
            if not tid:
                continue
            t = threads.setdefault(tid, {"first": e.get("ts"), "llm": 0, "tokens": 0,
                                         "reviews": 0, "title": ""})
            t["last"] = e.get("ts")
            if e.get("event") == "llm.end":
                t["llm"] += 1
                t["tokens"] += e.get("total_tokens") or 0
            if e.get("event") == "approval.requested":
                t["reviews"] += 1
            if e.get("event") == "chat.user_message" and not t["title"]:
                t["title"] = e.get("content", "")
        print(f"{'thread':34} {'last activity':24} {'llm':>4} {'tokens':>7} {'reviews':>7}  first message")
        for tid, t in list(threads.items())[-30:]:
            print(f"{tid:34} {t['last'][:23]:24} {t['llm']:>4} {t['tokens']:>7} "
                  f"{t['reviews']:>7}  {_short(t['title'], 60)}")
        return

    found = False
    for e in read_events(log_dir):
        if not str(e.get("thread_id", "")).startswith(args.thread_id):
            continue
        found = True
        if e.get("logger") == "hitl.access":
            continue
        line = _line(e, args.full)
        if line:
            print(line)
    if not found:
        print(f"No log events for thread {args.thread_id!r} in {log_dir}")


if __name__ == "__main__":
    main()
