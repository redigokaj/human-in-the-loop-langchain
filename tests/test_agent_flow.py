"""The four outcomes from the blog post, plus what the middleware leaves to us."""

from datetime import timedelta

import pytest

from hitl import db
from hitl.service import Conflict, Forbidden, ServiceError

from .conftest import call, echo_last_tool, refunds_for, say


def refund_480():
    return (
        call("get_order", order_id="A-1042", customer_name="Chloé Martin"),
        call(
            "issue_refund",
            order_id="A-1042",
            customer_name="Chloé Martin",
            amount_eur=480,
            reason="Chairs arrived scratched",
        ),
        echo_last_tool(),
    )


def pending(view):
    return [a for a in view["approvals"] if a["status"] == "pending"]


def test_small_refund_runs_without_review(harness):
    svc = harness.service(
        call(
            "issue_refund",
            order_id="A-1001",
            customer_name="Ana Silva",
            amount_eur=19.90,
            reason="Wrong colour",
        ),
        echo_last_tool(),
    )
    view = svc.chat("Refund my cushion cover please")
    assert not view["approvals"]
    assert not view["waiting_for_review"]
    assert [r.amount_eur for r in refunds_for("A-1001")] == [19.90]
    assert "Refunded EUR 19.90" in view["messages"][-1]["content"]


def test_large_refund_pauses_and_no_money_moves(harness):
    svc = harness.service(*refund_480())
    view = svc.chat("Please refund order A-1042")
    [req] = pending(view)
    assert view["waiting_for_review"]
    assert req["tool_name"] == "issue_refund"
    assert req["proposed_args"]["amount_eur"] == 480
    assert "Chloé Martin" in req["description"]  # the reviewer sees the order
    assert refunds_for("A-1042") == []


def test_approve(harness):
    svc = harness.service(*refund_480())
    [req] = pending(svc.chat("Please refund order A-1042"))
    view = svc.decide(req["id"], "lee", "approve")
    assert [r.amount_eur for r in refunds_for("A-1042")] == [480]
    assert "Refunded EUR 480.00" in view["messages"][-1]["content"]
    assert view["approvals"][0]["status"] == "approved"
    assert view["approvals"][0]["reviewer_id"] == "lee"


def test_edit(harness):
    svc = harness.service(*refund_480())
    [req] = pending(svc.chat("Please refund order A-1042"))
    view = svc.decide(req["id"], "lee", "edit", amount_eur=240)
    assert [r.amount_eur for r in refunds_for("A-1042")] == [240]
    told = view["messages"][-1]["content"]
    assert "reviewer" in told.lower() and "240" in told
    a = view["approvals"][0]
    assert a["status"] == "edited" and a["executed_args"]["amount_eur"] == 240


def test_reject_tells_the_model_why(harness):
    svc = harness.service(*refund_480())
    [req] = pending(svc.chat("Please refund order A-1042"))
    view = svc.decide(
        req["id"], "sam", "reject", message="Outside the 30-day window. Offer store credit."
    )
    assert refunds_for("A-1042") == []
    assert "Offer store credit" in view["messages"][-1]["content"]
    assert view["approvals"][0]["status"] == "rejected"


def test_reject_needs_a_reason(harness):
    svc = harness.service(*refund_480())
    [req] = pending(svc.chat("Please refund order A-1042"))
    with pytest.raises(ServiceError):
        svc.decide(req["id"], "sam", "reject", message="  ")


def test_reviewer_limit_is_checked_and_request_stays_pending(harness):
    svc = harness.service(*refund_480())
    [req] = pending(svc.chat("Please refund order A-1042"))
    with pytest.raises(Forbidden):
        svc.decide(req["id"], "sam", "approve")  # Sam approves up to EUR 200
    assert refunds_for("A-1042") == []
    assert pending(svc.thread_view(req["thread_id"]))
    # A correct answer can still be sent.
    svc.decide(req["id"], "lee", "approve")
    assert [r.amount_eur for r in refunds_for("A-1042")] == [480]


def test_unknown_reviewer_is_refused(harness):
    svc = harness.service(*refund_480())
    [req] = pending(svc.chat("Please refund order A-1042"))
    with pytest.raises(Forbidden):
        svc.decide(req["id"], "mallory", "approve")


def test_double_click_does_not_pay_twice(harness):
    svc = harness.service(*refund_480())
    [req] = pending(svc.chat("Please refund order A-1042"))
    svc.decide(req["id"], "lee", "approve")
    with pytest.raises(Conflict):
        svc.decide(req["id"], "lee", "approve")
    assert len(refunds_for("A-1042")) == 1


def test_customer_cannot_chat_past_a_pending_review(harness):
    svc = harness.service(*refund_480())
    view = svc.chat("Please refund order A-1042")
    with pytest.raises(Conflict):
        svc.chat("hello?", thread_id=view["thread_id"])


def test_another_server_can_resume(harness):
    """A newly built agent on the same checkpointer picks up the paused run."""
    first = harness.service(*refund_480())
    [req] = pending(first.chat("Please refund order A-1042"))
    second = harness.service(echo_last_tool())
    view = second.decide(req["id"], "fin", "approve")
    assert [r.amount_eur for r in refunds_for("A-1042")] == [480]
    assert "Refunded EUR 480.00" in view["messages"][-1]["content"]


def test_silence_is_never_approval(harness):
    svc = harness.service(*refund_480())
    [req] = pending(svc.chat("Please refund order A-1042"))
    assert svc.expire_stale(timedelta(hours=1)) == 0  # not old yet
    assert svc.expire_stale(timedelta(seconds=0)) == 1
    view = svc.thread_view(req["thread_id"])
    assert view["approvals"][0]["status"] == "expired"
    assert refunds_for("A-1042") == []
    assert "follow up" in view["messages"][-1]["content"]


def test_world_is_checked_again_after_the_pause(harness):
    svc = harness.service(*refund_480())
    [req] = pending(svc.chat("Please refund order A-1042"))
    # Meanwhile a colleague refunded it by hand.
    with db.session() as s:
        order = s.get(db.Order, "A-1042")
        order.refunded_eur = 480
        order.status = "refunded"
    view = svc.decide(req["id"], "lee", "approve")
    assert refunds_for("A-1042") == []
    assert "Refund not issued" in view["messages"][-1]["content"]


def test_two_refunds_in_one_turn_get_their_own_pause(harness):
    two = say("")
    two.tool_calls = [
        {
            "name": "issue_refund",
            "args": {
                "order_id": "A-1042",
                "customer_name": "Chloé Martin",
                "amount_eur": 100,
                "reason": "a",
            },
            "id": "c1",
            "type": "tool_call",
        },
        {
            "name": "issue_refund",
            "args": {
                "order_id": "A-1055",
                "customer_name": "Dario Rossi",
                "amount_eur": 300,
                "reason": "b",
            },
            "id": "c2",
            "type": "tool_call",
        },
    ]
    svc = harness.service(two, say("done"))
    view = svc.chat("Refund both")
    reqs = pending(view)
    assert len(reqs) == 2
    by_order = {r["proposed_args"]["order_id"]: r for r in reqs}
    view = svc.decide(by_order["A-1055"]["id"], "lee", "reject", message="Not eligible")
    # The other request is still waiting, and nothing was paid twice or by accident.
    assert [r["proposed_args"]["order_id"] for r in pending(view)] == ["A-1042"]
    assert refunds_for("A-1042") == [] and refunds_for("A-1055") == []
    view = svc.decide(by_order["A-1042"]["id"], "sam", "approve")
    assert not pending(view)
    assert [r.amount_eur for r in refunds_for("A-1042")] == [100]
    assert refunds_for("A-1055") == []
    assert view["messages"][-1]["content"] == "done"


def test_stats_close_the_loop(harness):
    svc = harness.service(*refund_480())
    [req] = pending(svc.chat("Please refund order A-1042"))
    svc.decide(req["id"], "lee", "edit", amount_eur=240)
    stats = svc.stats()
    assert stats["total_requests"] == 1
    assert stats["by_status"]["edited"] == 1
    assert sum(stats["by_status"].values()) == 1
    assert stats["edited_rate"] == 1.0
    assert stats["reviewed_refunds"] == {"count": 1, "total_eur": 240.0}
