"""The agent's tools.

Levels of autonomy (see the blog post):
- Automatic:      search_knowledge_base, get_order (read-only, name-verified)
- Approve first:  issue_refund above the threshold (policy.py)
- Human only:     there is deliberately no tool to delete customers or change prices.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from langchain.tools import ToolRuntime, tool
from langchain_core.tools import BaseTool
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from . import db
from .identity import verify_customer
from .knowledge import KnowledgeBase
from .logging_setup import AUDIT_LOGGER

audit_log = logging.getLogger(AUDIT_LOGGER)


def _audit(event: str, **fields) -> None:
    level = logging.INFO if event == "refund.issued" else logging.WARNING
    audit_log.log(level, event, extra={"event": {"event": event, **fields}})


def describe_order(order: db.Order) -> str:
    purchased = order.purchased_at
    if purchased.tzinfo is None:
        purchased = purchased.replace(tzinfo=UTC)
    days = (datetime.now(UTC) - purchased).days
    return (
        f"Order {order.id}: {order.item}, EUR {order.amount_eur:.2f}, "
        f"bought by {order.customer_name} <{order.customer_email}> {days} days ago "
        f"({purchased:%Y-%m-%d}). Status: {order.status}. "
        f"Already refunded: EUR {order.refunded_eur:.2f}. "
        f"Still refundable: EUR {order.refundable_eur:.2f}."
    )


def _thread_id(runtime: ToolRuntime) -> str | None:
    return (runtime.config or {}).get("configurable", {}).get("thread_id")


def build_tools(kb: KnowledgeBase, max_failed_verifications: int = 3) -> list[BaseTool]:
    @tool
    def search_knowledge_base(query: str) -> str:
        """Search Brightwave Home's policies and help articles (refunds, returns,
        shipping, warranty, store credit, care, contact details). Use it before
        answering any policy question. Write the query as the topic itself (e.g.
        "return window", "delivery time"); leave out the company name, since every
        article is about Brightwave Home."""
        hits = kb.search(query, k=4)
        if not hits:
            return "No matching articles found."
        return "\n\n".join(f"[{h['source']} / {h['section']}]\n{h['text']}" for h in hits)

    @tool
    def get_order(order_id: str, customer_name: str, runtime: ToolRuntime) -> str:
        """Look up an order by its ID (for example A-1042): item, amount, purchase
        date, status and how much is still refundable. customer_name is the full
        name (first and last) the customer gave in the chat; it must match the
        name on the order. Never guess or fill in a name the customer did not give."""
        with db.session() as s:
            check = verify_customer(s, order_id, customer_name, _thread_id(runtime),
                                    max_failed_verifications)
            if not check.ok:
                return check.message
            assert check.order is not None
            return "Customer verified: the name matches the order.\n" + describe_order(check.order)

    @tool
    def issue_refund(order_id: str, customer_name: str, amount_eur: float, reason: str,
                     runtime: ToolRuntime) -> str:
        """Refund money to the customer's original payment method. Refunds above
        the review limit are checked by a person first. Give the order ID, the
        customer's full name as they gave it (it must match the order), the amount
        in EUR, and a short reason the reviewer can read."""
        key = runtime.tool_call_id or ""
        thread_id = _thread_id(runtime)
        result = _issue(order_id, customer_name, amount_eur, reason, key, thread_id)
        fields = {"thread_id": thread_id, "order_id": order_id, "amount_eur": amount_eur,
                  "reason": reason,
                  "idempotency_key": key, "result": result}
        if result.startswith("Refunded"):
            _audit("refund.issued", **fields)
        elif "duplicate" in result:
            _audit("refund.duplicate_ignored", **fields)
        else:
            _audit("refund.blocked", **fields)
        return result

    def _issue(order_id: str, customer_name: str, amount_eur: float, reason: str, key: str,
               thread_id: str | None) -> str:
        with db.session() as s:
            # Idempotency: a crash or a double "Approve" must not pay twice.
            existing = s.scalar(select(db.Refund).where(db.Refund.idempotency_key == key))
            if existing is not None:
                return (f"Refund of EUR {existing.amount_eur:.2f} on {existing.order_id} "
                        "was already issued (duplicate request ignored).")

            # Verify the customer again, here: the money only moves for the right person.
            check = verify_customer(s, order_id, customer_name, thread_id,
                                    max_failed_verifications, lock_order=True)
            if not check.ok:
                s.commit()  # keep the failed attempt on record
                return f"Refund not issued. {check.message}"
            # Check the world again: a lot can change during a long pause.
            order = check.order
            assert order is not None
            if order.status == "shipped":
                return (f"Refund not issued: order {order.id} has not been delivered yet. "
                        "The customer can refuse the delivery to get a refund.")
            if amount_eur <= 0:
                return "Refund not issued: the amount must be positive."
            if amount_eur > order.refundable_eur + 1e-9:
                return (f"Refund not issued: EUR {amount_eur:.2f} is more than the "
                        f"EUR {order.refundable_eur:.2f} still refundable on {order.id}.")

            order.refunded_eur = round(order.refunded_eur + amount_eur, 2)
            if order.refundable_eur <= 0:
                order.status = "refunded"
            s.add(db.Refund(order_id=order.id, amount_eur=amount_eur, reason=reason,
                            idempotency_key=key, thread_id=thread_id))
            try:
                s.flush()
            except IntegrityError:
                s.rollback()
                return "Refund was already issued (duplicate request ignored)."
        return f"Refunded EUR {amount_eur:.2f} on {order.id}. It arrives in 3-5 working days."

    return [search_knowledge_base, get_order, issue_refund]
