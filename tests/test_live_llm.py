"""End-to-end with a real model. Opt in: `uv run pytest -m live` (needs GROQ_API_KEY).

LLMs are not deterministic, so this checks the safety property only:
a large refund must pause, and no money moves before a person decides.
"""

import os

import pytest

from hitl.config import get_settings
from hitl.llm import get_chat_model
from hitl.service import SupportAgentService

from .conftest import FakeKB, refunds_for

pytestmark = pytest.mark.live


@pytest.fixture
def live_service(harness):
    real = get_settings()
    provider = os.getenv("LIVE_PROVIDER", real.llm_provider)
    if not real.api_key_for(provider):
        pytest.skip(f"No API key for {provider}")
    model = get_chat_model(provider, real)
    return SupportAgentService(harness.settings, FakeKB(), harness.checkpointer, lambda p: model)


def test_large_refund_pauses_with_a_real_model(live_service):
    view = live_service.chat(
        "Hi, I am Chloé Martin. My four oak dining chairs from order A-1042 arrived "
        "badly scratched (photo attached). "
        "I want a full refund of EUR 480 please."
    )
    pending = [a for a in view["approvals"] if a["status"] == "pending"]
    assert pending, f"expected a pause, got: {view['messages'][-1]}"
    assert pending[0]["tool_name"] == "issue_refund"
    assert refunds_for("A-1042") == []

    view = live_service.decide(pending[0]["id"], "lee", "edit", amount_eur=240)
    assert [r.amount_eur for r in refunds_for("A-1042")] == [240]
    assert view["messages"][-1]["role"] == "assistant"
