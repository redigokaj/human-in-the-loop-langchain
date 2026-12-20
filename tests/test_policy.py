"""A tool you don't list runs without review. These tests make forgetting loud."""

from types import SimpleNamespace

import pytest

from hitl.policy import AUTOMATIC_TOOLS, build_middleware, interrupt_on, refund_needs_approval
from hitl.tools import build_tools

from .conftest import FakeKB


def test_every_tool_is_classified():
    tools = {t.name for t in build_tools(FakeKB())}  # type: ignore[arg-type]
    gated = set(interrupt_on(50))
    unclassified = tools - gated - AUTOMATIC_TOOLS
    assert not unclassified, (
        f"Tools {sorted(unclassified)} would run WITHOUT review. Add them to "
        "policy.interrupt_on or, if they are harmless, to AUTOMATIC_TOOLS."
    )


def test_policy_has_no_stale_entries():
    tools = {t.name for t in build_tools(FakeKB())}  # type: ignore[arg-type]
    assert set(interrupt_on(50)) | AUTOMATIC_TOOLS <= tools


def test_gated_and_automatic_do_not_overlap():
    assert not set(interrupt_on(50)) & AUTOMATIC_TOOLS


def test_no_human_only_actions_are_tools():
    """Actions we never want automated get no tool at all."""
    names = {t.name for t in build_tools(FakeKB())}  # type: ignore[arg-type]
    for forbidden in ("delete_customer", "change_price", "send_bulk_email"):
        assert forbidden not in names


def _req(args):
    return SimpleNamespace(tool_call={"name": "issue_refund", "args": args, "id": "x"})


@pytest.mark.parametrize(
    ("amount", "expected"),
    [(20, False), (50, False), (50.01, True), (480, True), ("480", True), ("abc", True)],
)
def test_refund_threshold(amount, expected):
    assert refund_needs_approval(50)(_req({"amount_eur": amount})) is expected


def test_threshold_moves_with_the_business_numbers():
    # Error rate halves from 2% to 1% -> the break-even threshold doubles to EUR 100.
    review_cost, error_rate = 1.0, 0.01
    threshold = review_cost / error_rate
    assert refund_needs_approval(threshold)(_req({"amount_eur": 80})) is False
    assert refund_needs_approval(threshold)(_req({"amount_eur": 120})) is True


def test_middleware_is_per_call_with_all_three_decisions():
    mw = build_middleware(50)
    assert mw.interrupt_mode == "per_call"
    assert mw.interrupt_on["issue_refund"]["allowed_decisions"] == ["approve", "edit", "reject"]
