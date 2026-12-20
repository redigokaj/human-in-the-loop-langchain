"""The human-in-the-loop policy: which tool calls stop for a person.

    chance of a mistake x cost of that mistake > cost of one review

A tool that is not listed in `interrupt_on` runs WITHOUT review, so every tool
must appear either there or in AUTOMATIC_TOOLS. tests/test_policy.py fails
when somebody adds a tool and forgets to classify it.
"""

from __future__ import annotations

from typing import Any

from langchain.agents.middleware import HumanInTheLoopMiddleware, ToolCallRequest
from langchain.agents.middleware.human_in_the_loop import InterruptOnConfig
from langchain_core.messages import ToolCall

from . import db
from .identity import names_match
from .tools import describe_order

# Read-only tools: the cheapest mistake is a wrong answer, which a person sees anyway.
AUTOMATIC_TOOLS: frozenset[str] = frozenset({"search_knowledge_base", "get_order"})


def refund_needs_approval(threshold_eur: float):
    """Decide from the call's arguments only, so the answer is the same on resume."""

    def needs_approval(request: ToolCallRequest) -> bool:
        try:
            amount = float(request.tool_call["args"].get("amount_eur", 0))
        except (TypeError, ValueError):
            return True  # can't read the amount: ask a person
        return amount > threshold_eur

    return needs_approval


def describe_refund(tool_call: ToolCall, state: Any, runtime: Any) -> str:
    """What the reviewer needs to see: the order, the amount and the reason."""
    args = tool_call["args"]
    lines = [
        f"Refund EUR {float(args.get('amount_eur', 0)):.2f} on order {args.get('order_id')}.",
        f"Agent's reason: {args.get('reason') or '(none given)'}",
    ]
    try:
        with db.session() as s:
            order = s.get(db.Order, str(args.get("order_id", "")).strip().upper())
            given = str(args.get("customer_name", ""))
            if order is None:
                lines.append("Order not found.")
            else:
                verdict = ("matches the order" if names_match(given, order.customer_name)
                           else "DOES NOT match the order")
                lines.append(f"Identity: customer gave the name {given!r}, which {verdict}.")
                lines.append(describe_order(order))
    except Exception:  # noqa: BLE001 - the description must never break the pause
        pass
    return "\n".join(lines)


def interrupt_on(threshold_eur: float) -> dict[str, bool | InterruptOnConfig]:
    return {
        "issue_refund": {
            "allowed_decisions": ["approve", "edit", "reject"],
            "when": refund_needs_approval(threshold_eur),
            "description": describe_refund,
        },
    }


def build_middleware(threshold_eur: float) -> HumanInTheLoopMiddleware:
    return HumanInTheLoopMiddleware(
        interrupt_on=interrupt_on(threshold_eur),
        interrupt_mode="per_call",
    )
