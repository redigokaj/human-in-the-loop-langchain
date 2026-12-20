from __future__ import annotations

import itertools
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from hitl import db
from hitl.api import create_app
from hitl.checkpoint import create_checkpointer
from hitl.config import Settings
from hitl.service import SupportAgentService

_ids = itertools.count(1)

Script = Callable[[list[BaseMessage]], AIMessage]


class ScriptedChatModel(BaseChatModel):
    """A chat model whose replies come from a script: no API key, no network.

    Each item of `responses` is an AIMessage or a function of the conversation.
    """

    responses: list[Any]
    calls: int = 0

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools: Any, **kwargs: Any) -> ScriptedChatModel:
        return self

    def _generate(
        self, messages: list[BaseMessage], stop=None, run_manager=None, **kwargs: Any
    ) -> ChatResult:
        if self.calls >= len(self.responses):
            msg = AIMessage(content="(script finished)")
        else:
            item = self.responses[self.calls]
            msg = item(messages) if callable(item) else item
        self.calls += 1
        return ChatResult(generations=[ChatGeneration(message=msg.model_copy())])


def call(name: str, **args: Any) -> AIMessage:
    """An AI message that calls one tool."""
    return AIMessage(
        content="",
        tool_calls=[{"name": name, "args": args, "id": f"call_{next(_ids)}", "type": "tool_call"}],
    )


def say(text: str) -> AIMessage:
    return AIMessage(content=text)


def echo_last_tool() -> Script:
    """Reply with the last tool result, so tests can see what the model was told."""

    def reply(messages: list[BaseMessage]) -> AIMessage:
        return AIMessage(content=f"MODEL SAW: {messages[-1].content}")

    return reply


class FakeKB:
    def search(self, query: str, k: int = 4) -> list[dict[str, Any]]:
        return [
            {
                "text": "Refunds within 30 days.",
                "source": "refunds.md",
                "section": "Return window",
                "score": 0.9,
            }
        ]

    def ingest_dir(self, directory: Any) -> int:
        return 0


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        _env_file=None,
        groq_api_key="test",
        database_url=f"sqlite:///{tmp_path / 'app.db'}",
        checkpoint_sqlite_path=str(tmp_path / "checkpoints.db"),
        review_above_eur=50,
        expiry_check_seconds=0,
        frontend_dist=str(tmp_path / "no-dist"),
    )


class Harness:
    """Builds services that share one database and checkpointer, like two servers."""

    def __init__(self, settings: Settings):
        self.settings = settings
        db.configure(settings.database_url)
        db.seed_orders()
        self.checkpointer, self._close = create_checkpointer(settings)
        self.model: ScriptedChatModel | None = None

    def service(self, *responses: Any) -> SupportAgentService:
        self.model = ScriptedChatModel(responses=list(responses))
        model = self.model
        return SupportAgentService(
            self.settings, FakeKB(), self.checkpointer, lambda provider: model
        )

    def close(self) -> None:
        self._close()


@pytest.fixture
def harness(settings) -> Iterator[Harness]:
    h = Harness(settings)
    yield h
    h.close()


@pytest.fixture
def make_client(settings) -> Iterator[Callable[..., TestClient]]:
    clients: list[TestClient] = []

    def make(*responses: Any) -> TestClient:
        model = ScriptedChatModel(responses=list(responses))
        app = create_app(settings, model_factory=lambda p: model, kb=FakeKB())  # type: ignore[arg-type]
        client = TestClient(app)
        client.__enter__()
        clients.append(client)
        return client

    yield make
    for c in clients:
        c.__exit__(None, None, None)


def refunds_for(order_id: str) -> list[db.Refund]:
    from sqlalchemy import select

    with db.session() as s:
        return list(s.scalars(select(db.Refund).where(db.Refund.order_id == order_id)).all())
