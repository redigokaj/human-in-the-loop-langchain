"""Customer verification: the name given in the chat must match the order.

Enforced in the tools, not only in the prompt: the model never sees an order's
details (or the real customer name) until the name it passes matches. After too
many failed checks in one conversation, order tools are locked for that conversation.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import db
from .logging_setup import AUDIT_LOGGER

audit_log = logging.getLogger(AUDIT_LOGGER)


def name_tokens(name: str) -> list[str]:
    """'  Chloé  MARTIN ' -> ['chloe', 'martin'] (accents, case and punctuation ignored)."""
    decomposed = unicodedata.normalize("NFKD", name)
    ascii_only = "".join(c for c in decomposed if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", ascii_only.lower()).split()


def names_match(given: str, on_record: str) -> bool:
    """Full name required, in any order: 'Martin Chloe' matches, 'Chloé' alone does not."""
    given_t, record_t = name_tokens(given), name_tokens(on_record)
    return bool(given_t) and sorted(given_t) == sorted(record_t)


@dataclass(frozen=True)
class Verification:
    ok: bool
    order: db.Order | None
    message: str  # what the model is told when not ok


def failed_attempts(s: Session, thread_id: str | None) -> int:
    if not thread_id:
        return 0
    return s.scalar(select(func.count()).select_from(db.VerificationAttempt).where(
        db.VerificationAttempt.thread_id == thread_id,
        db.VerificationAttempt.success.is_(False))) or 0


def verify_customer(s: Session, order_id: str, customer_name: str, thread_id: str | None,
                    max_failed: int, *, lock_order: bool = False) -> Verification:
    order_id = order_id.strip().upper()
    fields = {"thread_id": thread_id, "order_id": order_id}

    if failed_attempts(s, thread_id) >= max_failed:
        audit_log.warning("identity.locked", extra={"event": {"event": "identity.locked",
                                                               **fields}})
        return Verification(False, None, (
            "Verification locked: too many failed name checks in this conversation. "
            "Do not look up or refund any order. Tell the customer, kindly, that for their "
            "security a person from our team will help them at help@brightwave.example."))

    if not name_tokens(customer_name):
        return Verification(False, None, (
            "Verification needed: ask the customer for the full name on the order "
            "(first and last name) before looking it up."))

    order = s.get(db.Order, order_id, with_for_update=lock_order)
    if order is None:
        return Verification(False, None, f"No order found with ID {order_id!r}.")

    ok = names_match(customer_name, order.customer_name)
    s.add(db.VerificationAttempt(thread_id=thread_id, order_id=order_id,
                                 given_name=customer_name[:200], success=ok))
    s.flush()
    event = "identity.verified" if ok else "identity.verification_failed"
    audit_log.log(logging.INFO if ok else logging.WARNING, event, extra={"event": {
        "event": event, **fields, "given_name": customer_name[:200]}})
    if ok:
        return Verification(True, order, "")

    left = max_failed - failed_attempts(s, thread_id)
    # Never reveal the real name, or anything about the order.
    return Verification(False, None, (
        f"Verification failed: the name {customer_name!r} does not match our records for "
        f"order {order_id}. Do not share any details of this order. Ask the customer to "
        f"check the order ID and the full name used when ordering. "
        f"{max(left, 0)} attempt(s) left in this conversation."))
