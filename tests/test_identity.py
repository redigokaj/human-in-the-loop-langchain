"""The order ID must match the customer's name, and the model can't skip the check."""

import pytest
from sqlalchemy import select

from hitl import db
from hitl.identity import name_tokens, names_match

from .conftest import call, echo_last_tool, refunds_for


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("Chloé Martin", True),
        ("chloe martin", True),  # case and accents
        ("  CHLOÉ   MARTIN. ", True),  # spacing and punctuation
        ("Martin Chloé", True),  # order of names
        ("Chloé", False),  # full name required
        ("Chloé Martins", False),
        ("Ana Silva", False),
        ("", False),
    ],
)
def test_names_match(given, expected):
    assert names_match(given, "Chloé Martin") is expected


def test_name_tokens():
    assert name_tokens("Jean-Luc  O'Brien") == ["jean", "luc", "o", "brien"]


def last_tool_result(view):
    return [m for m in view["messages"] if m["role"] == "tool"][-1]["content"]


def test_correct_name_reveals_the_order(harness):
    svc = harness.service(
        call("get_order", order_id="A-1042", customer_name="chloe martin"), echo_last_tool()
    )
    result = last_tool_result(svc.chat("I'm Chloe Martin, order A-1042"))
    assert result.startswith("Customer verified")
    assert "Oak dining chair" in result


def test_wrong_name_reveals_nothing(harness):
    svc = harness.service(
        call("get_order", order_id="A-1042", customer_name="John Smith"), echo_last_tool()
    )
    result = last_tool_result(svc.chat("I'm John Smith, order A-1042"))
    assert result.startswith("Verification failed")
    for secret in ("Chloé", "Martin", "Oak", "480", "chloe@example.com"):
        assert secret not in result
    assert "2 attempt(s) left" in result


def test_refund_with_wrong_name_is_blocked_even_under_the_limit(harness):
    svc = harness.service(
        call(
            "issue_refund",
            order_id="A-1001",
            customer_name="Mallory Evil",
            amount_eur=19.90,
            reason="x",
        ),
        echo_last_tool(),
    )
    view = svc.chat("refund A-1001")
    assert not view["approvals"]  # under the limit: no review, the tool itself refuses
    assert refunds_for("A-1001") == []
    assert "Refund not issued. Verification failed" in last_tool_result(view)


def test_reviewer_sees_name_mismatch_and_approval_still_cannot_pay(harness):
    svc = harness.service(
        call(
            "issue_refund",
            order_id="A-1042",
            customer_name="John Smith",
            amount_eur=480,
            reason="x",
        ),
        echo_last_tool(),
    )
    [req] = svc.chat("refund A-1042")["approvals"]
    assert "DOES NOT match" in req["description"]
    view = svc.decide(req["id"], "fin", "approve")
    assert refunds_for("A-1042") == []
    assert "Verification failed" in view["messages"][-1]["content"]


def test_lockout_after_three_failures(harness):
    bad = [call("get_order", order_id="A-1042", customer_name=f"Guess {i}") for i in range(3)]
    svc = harness.service(
        *bad,
        # Even the right name is refused now: no brute force in this conversation.
        call("get_order", order_id="A-1042", customer_name="Chloé Martin"),
        echo_last_tool(),
    )
    result = last_tool_result(svc.chat("try names"))
    assert result.startswith("Verification locked")
    assert "Oak" not in result
    with db.session() as s:
        attempts = s.scalars(select(db.VerificationAttempt)).all()
        assert [a.success for a in attempts] == [False, False, False]


def test_lockout_is_per_conversation(harness):
    bad = [call("get_order", order_id="A-1042", customer_name=f"Guess {i}") for i in range(3)]
    svc = harness.service(
        *bad,
        echo_last_tool(),
        call("get_order", order_id="A-1042", customer_name="Chloé Martin"),
        echo_last_tool(),
    )
    svc.chat("first conversation")
    result = last_tool_result(svc.chat("new conversation"))
    assert result.startswith("Customer verified")


def test_unknown_order(harness):
    svc = harness.service(
        call("get_order", order_id="Z-9", customer_name="Ana Silva"), echo_last_tool()
    )
    assert "No order found" in last_tool_result(svc.chat("order Z-9"))


def test_missing_name_asks_for_it(harness):
    svc = harness.service(call("get_order", order_id="A-1042", customer_name=""), echo_last_tool())
    assert last_tool_result(svc.chat("order A-1042")).startswith("Verification needed")
