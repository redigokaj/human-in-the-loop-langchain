"""The support agent and everything the middleware leaves to us:
who may answer, duplicates, timeouts and the audit record.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from collections import defaultdict
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from statistics import median
from typing import Any, Literal

from langchain.agents import create_agent
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.types import Command
from pydantic import ValidationError
from sqlalchemy import func, select

from . import db
from .config import REVIEWERS, Provider, Settings
from .knowledge import KnowledgeBase
from .llm_logging import LLMLoggingHandler
from .logging_setup import AUDIT_LOGGER, thread_id_var
from .policy import build_middleware
from .tools import build_tools

log = logging.getLogger(__name__)
audit_log = logging.getLogger(AUDIT_LOGGER)


def audit(event: str, level: int = logging.INFO, **fields: Any) -> None:
    """One audit event: what was proposed, who decided what, and when."""
    audit_log.log(level, event, extra={"event": {"event": event, **fields}})

ModelFactory = Callable[[Provider], BaseChatModel]
DecisionType = Literal["approve", "edit", "reject"]

TIMEOUT_MESSAGE = (
    "No reviewer answered in time, so the refund was NOT issued. Tell the customer "
    "that a person from our team will review it and follow up by email within one "
    "working day. Do not try the refund again."
)


class ServiceError(Exception):
    status_code = 400


class NotFound(ServiceError):
    status_code = 404


class Conflict(ServiceError):
    status_code = 409


class Forbidden(ServiceError):
    status_code = 403


def system_prompt(settings: Settings) -> str:
    return f"""You are {settings.assistant_name}, the friendly AI customer assistant of \
{settings.company_name}, an online furniture and home goods store.

How you work:
- Verify the customer before anything about an order. Ask for the order ID and the \
full name (first and last) used when ordering, if they have not given both. Pass the \
name exactly as the customer wrote it as customer_name to get_order and issue_refund. \
Never guess, complete or copy a name from anywhere else.
- If verification fails, do not reveal anything about the order (not even the item or \
whether the name was close). Ask them to check the order ID and name. If it is locked, \
follow the tool's instructions.
- For any question about policies, delivery, returns, warranty or the company, call \
search_knowledge_base first and answer from what it returns. Do not invent policies.
- Before any refund, call get_order to check the order, its age, its status and the \
amount still refundable. Apply the refund policy (30-day window, warranty, partial \
refunds) before you propose an amount.
- To refund, call issue_refund with the order ID, the amount in EUR and a short, \
factual reason a reviewer can check. Refunds above EUR {settings.review_above_eur:.0f} \
are reviewed by a person on the team before any money moves; that is normal, not an error.
- If a tool result says a reviewer changed the call, tell the customer what was \
actually done. If a reviewer rejected it, follow their message and explain kindly.
- Never promise a refund that has not been issued.
- Keep replies short, warm and clear. Use EUR amounts with two decimals."""


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            b if isinstance(b, str) else b.get("text", "")
            for b in content
            if isinstance(b, str) or b.get("type") == "text"
        )
    return str(content)


def serialize_messages(messages: list[BaseMessage]) -> list[dict[str, Any]]:
    """Turn the agent state into what the chat window shows."""
    out: list[dict[str, Any]] = []
    for m in messages:
        if isinstance(m, HumanMessage):
            out.append({"id": m.id, "role": "user", "content": _text(m.content)})
        elif isinstance(m, AIMessage):
            text = _text(m.content).strip()
            if text:
                out.append({"id": m.id, "role": "assistant", "content": text})
            for tc in m.tool_calls:
                out.append({"id": tc.get("id"), "role": "tool_call", "name": tc["name"],
                            "args": tc["args"]})
        elif isinstance(m, ToolMessage):
            out.append({"id": m.id, "role": "tool", "name": m.name,
                        "tool_call_id": m.tool_call_id, "content": _text(m.content),
                        "status": m.status})
    return out


def approval_to_dict(a: db.Approval) -> dict[str, Any]:
    wait = (_aware(a.decided_at or db.utcnow()) - _aware(a.created_at)).total_seconds()
    return {
        "id": a.id,
        "thread_id": a.thread_id,
        "tool_call_id": a.tool_call_id,
        "tool_name": a.tool_name,
        "proposed_args": a.proposed_args,
        "executed_args": a.executed_args,
        "description": a.description,
        "allowed_decisions": a.allowed_decisions.get("decisions", []),
        "status": a.status,
        "decision": a.decision,
        "reviewer_id": a.reviewer_id,
        "reviewer": _reviewer_dict(a.reviewer_id),
        "created_at": _aware(a.created_at).isoformat(),
        "decided_at": _aware(a.decided_at).isoformat() if a.decided_at else None,
        "wait_seconds": round(wait),
    }


def _reviewer_dict(rid: str | None) -> dict[str, Any] | None:
    if rid and rid in REVIEWERS:
        r = REVIEWERS[rid]
        return {"id": r.id, "name": r.name, "role": r.role, "limit_eur": r.limit_eur}
    if not rid:
        return None
    return {"id": rid, "name": "Automatic timeout", "role": "system", "limit_eur": None}


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


class SupportAgentService:
    def __init__(
        self,
        settings: Settings,
        kb: KnowledgeBase,
        checkpointer: BaseCheckpointSaver,
        model_factory: ModelFactory,
    ):
        self.settings = settings
        self.kb = kb
        self.checkpointer = checkpointer
        self.model_factory = model_factory
        self.tools = build_tools(kb, settings.max_failed_verifications)
        self._agents: dict[str, Any] = {}
        self._agents_lock = threading.Lock()
        # One run per thread at a time: a double click must not resume twice.
        self._thread_locks: defaultdict[str, threading.Lock] = defaultdict(threading.Lock)

    # ------------------------------------------------------------------ agent
    def agent(self, provider: Provider):
        with self._agents_lock:
            if provider not in self._agents:
                self._agents[provider] = create_agent(
                    model=self.model_factory(provider),
                    tools=self.tools,
                    system_prompt=system_prompt(self.settings),
                    middleware=[build_middleware(self.settings.review_above_eur)],
                    checkpointer=self.checkpointer,
                )
            return self._agents[provider]

    @staticmethod
    def _config(thread_id: str) -> dict[str, Any]:
        return {"configurable": {"thread_id": thread_id}, "recursion_limit": 30}

    def _run_config(self, thread_id: str, provider: str) -> dict[str, Any]:
        """Config for a run: logs every LLM and tool call of it."""
        handler = LLMLoggingHandler(provider, log_content=self.settings.log_llm_content,
                                    max_chars=self.settings.log_max_content_chars)
        return {**self._config(thread_id), "callbacks": [handler],
                "metadata": {"provider": provider}}

    def _content(self, text: str) -> str:
        if not self.settings.log_llm_content:
            return f"<{len(text)} chars>"
        limit = self.settings.log_max_content_chars
        return text if len(text) <= limit else text[:limit] + "…"

    def _invoke(self, agent, payload: Any, thread_id: str, provider: str, kind: str) -> None:
        """Run the agent, then log how the turn ended (reply, pause or error)."""
        started = time.perf_counter()
        try:
            agent.invoke(payload, self._run_config(thread_id, provider))
        except ValidationError:
            raise
        except Exception as exc:
            log.exception("agent.error", extra={"event": {
                "event": "agent.error", "kind": kind, "provider": provider,
                "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                "error_type": type(exc).__name__}})
            raise
        state = agent.get_state(self._config(thread_id))
        messages = state.values.get("messages", []) if state.values else []
        last = messages[-1] if messages else None
        paused = bool(state.interrupts)
        log.info("agent.turn", extra={"event": {
            "event": "agent.turn", "kind": kind, "provider": provider,
            "duration_ms": round((time.perf_counter() - started) * 1000, 1),
            "outcome": "paused_for_review" if paused else "replied",
            "message_count": len(messages)}})
        if not paused and isinstance(last, AIMessage):
            audit("chat.assistant_reply", provider=provider,
                  content=self._content(_text(last.content)))

    # ------------------------------------------------------------------- chat
    def chat(self, message: str, thread_id: str | None = None,
             provider: Provider | None = None) -> dict[str, Any]:
        thread_id = thread_id or uuid.uuid4().hex
        with db.session() as s:
            conv = s.get(db.Conversation, thread_id)
            if conv is None:
                provider = provider or self.settings.llm_provider
                thread_id_var.set(thread_id)
                audit("conversation.started", provider=provider,
                      model=self.settings.model_for(provider))
                conv = db.Conversation(thread_id=thread_id, provider=provider,
                                       title=message[:80])
                s.add(conv)
            else:
                # A paused run resumes with the model it started with.
                provider = conv.provider  # type: ignore[assignment]
                if self._pending_count(s, thread_id):
                    raise Conflict("A teammate is still reviewing a request in this "
                                   "conversation. Please wait for their decision.")
            conv.updated_at = db.utcnow()

        assert provider is not None
        thread_id_var.set(thread_id)
        audit("chat.user_message", provider=provider, content=self._content(message))
        with self._thread_locks[thread_id]:
            agent = self.agent(provider)
            self._invoke(agent, {"messages": [{"role": "user", "content": message}]},
                         thread_id, provider, kind="chat")
            self._record_interrupts(thread_id, agent)
        return self.thread_view(thread_id)

    def thread_view(self, thread_id: str) -> dict[str, Any]:
        with db.session() as s:
            conv = s.get(db.Conversation, thread_id)
            if conv is None:
                raise NotFound(f"No conversation {thread_id!r}")
            approvals = s.scalars(select(db.Approval)
                                  .where(db.Approval.thread_id == thread_id)
                                  .order_by(db.Approval.created_at)).all()
            provider = conv.provider
        state = self.agent(provider).get_state(self._config(thread_id))  # type: ignore[arg-type]
        messages = state.values.get("messages", []) if state and state.values else []
        return {
            "thread_id": thread_id,
            "provider": provider,
            "messages": serialize_messages(messages),
            "approvals": [approval_to_dict(a) for a in approvals],
            "waiting_for_review": any(a.status == "pending" for a in approvals),
        }

    def list_conversations(self) -> list[dict[str, Any]]:
        with db.session() as s:
            convs = s.scalars(select(db.Conversation)
                              .order_by(db.Conversation.updated_at.desc()).limit(50)).all()
            return [{"thread_id": c.thread_id, "provider": c.provider, "title": c.title,
                     "updated_at": _aware(c.updated_at).isoformat(),
                     "pending": self._pending_count(s, c.thread_id)} for c in convs]

    # -------------------------------------------------------------- approvals
    @staticmethod
    def _pending_count(s, thread_id: str) -> int:
        return s.scalar(select(func.count()).select_from(db.Approval).where(
            db.Approval.thread_id == thread_id, db.Approval.status == "pending")) or 0

    def _record_interrupts(self, thread_id: str, agent) -> None:
        """Store each new pause so a person can find it in the review queue."""
        state = agent.get_state(self._config(thread_id))
        with db.session() as s:
            for intr in state.interrupts:
                value = intr.value
                if not isinstance(value, dict) or value.get("type") != "tool_approval":
                    continue
                if s.get(db.Approval, intr.id) is not None:
                    continue
                cfg = build_middleware(self.settings.review_above_eur).interrupt_on
                allowed = cfg.get(value["name"], {}).get("allowed_decisions", [])
                s.add(db.Approval(
                    id=intr.id, thread_id=thread_id, tool_call_id=value["tool_call_id"],
                    tool_name=value["name"], proposed_args=value["args"],
                    description=value.get("description", ""),
                    allowed_decisions={"decisions": list(allowed)},
                ))
                audit("approval.requested", thread_id=thread_id, approval_id=intr.id,
                      tool=value["name"], tool_call_id=value["tool_call_id"],
                      proposed_args=value["args"], allowed_decisions=list(allowed),
                      description=value.get("description", ""))

    def list_approvals(self, status: str | None = None) -> list[dict[str, Any]]:
        with db.session() as s:
            q = select(db.Approval).order_by(db.Approval.created_at.desc())
            if status:
                q = q.where(db.Approval.status == status)
            return [approval_to_dict(a) for a in s.scalars(q.limit(200)).all()]

    def decide(self, approval_id: str, reviewer_id: str, decision: DecisionType,
               amount_eur: float | None = None, message: str | None = None,
               *, _system: bool = False) -> dict[str, Any]:
        try:
            return self._decide(approval_id, reviewer_id, decision, amount_eur, message,
                                _system=_system)
        except ServiceError as exc:
            # Refused answers are evidence too: wrong reviewer, over a limit, double click.
            audit("approval.decision_refused", logging.WARNING, approval_id=approval_id,
                  reviewer_id=reviewer_id, decision=decision, amount_eur=amount_eur,
                  reason=str(exc), http_status=exc.status_code)
            raise

    def _decide(self, approval_id: str, reviewer_id: str, decision: DecisionType,
                amount_eur: float | None, message: str | None,
                *, _system: bool) -> dict[str, Any]:
        reviewer = REVIEWERS.get(reviewer_id)
        if reviewer is None and not _system:
            raise Forbidden(f"Unknown reviewer {reviewer_id!r}")

        with db.session() as s:
            approval = s.get(db.Approval, approval_id)
            if approval is None:
                raise NotFound(f"No approval request {approval_id!r}")
            thread_id = approval.thread_id
            provider = s.get(db.Conversation, thread_id).provider  # type: ignore[union-attr]
        thread_id_var.set(thread_id)

        with self._thread_locks[thread_id]:
            with db.session() as s:
                approval = s.get(db.Approval, approval_id)
                assert approval is not None
                if approval.status != "pending":
                    raise Conflict(f"This request was already {approval.status}.")
                if decision not in approval.allowed_decisions.get("decisions", []):
                    raise ServiceError(f"Decision {decision!r} is not allowed here.")

                proposed = dict(approval.proposed_args)
                executed: dict[str, Any] | None = None
                if decision == "approve":
                    payload: dict[str, Any] = {"type": "approve"}
                    executed = proposed
                elif decision == "edit":
                    if amount_eur is None or amount_eur <= 0:
                        raise ServiceError("An edit needs a new, positive amount.")
                    executed = {**proposed, "amount_eur": round(float(amount_eur), 2)}
                    payload = {"type": "edit", "edited_action": {
                        "name": approval.tool_name, "args": executed}}
                else:
                    reason = (message or "").strip()
                    if not reason:
                        raise ServiceError("Please give a reason: the assistant reads it "
                                           "and uses it to answer the customer.")
                    payload = {"type": "reject", "message": reason}

                # The middleware checks the shape of a decision; we check the person.
                if executed is not None and reviewer and reviewer.limit_eur is not None:
                    amount = float(executed.get("amount_eur", 0))
                    if amount > reviewer.limit_eur:
                        raise Forbidden(
                            f"{reviewer.name} ({reviewer.role}) may approve refunds up to "
                            f"EUR {reviewer.limit_eur:,.2f}; this one is EUR {amount:,.2f}.")

            agent = self.agent(provider)  # type: ignore[arg-type]
            try:
                self._invoke(agent, Command(resume={approval_id: payload}), thread_id,
                             provider, kind="resume")
            except ValidationError as exc:
                # Nothing was saved: the request stays pending and can be answered again.
                raise ServiceError(f"The decision was not valid: {exc.errors()[0]['msg']}") from exc

            status = {"approve": "approved", "edit": "edited", "reject": "rejected"}[decision]
            if _system:
                status = "expired"
            with db.session() as s:
                approval = s.get(db.Approval, approval_id)
                assert approval is not None
                approval.status = status
                approval.decision = payload
                approval.executed_args = executed
                approval.reviewer_id = reviewer_id
                approval.decided_at = db.utcnow()
                wait = (approval.decided_at - _aware(approval.created_at)).total_seconds()
                conv = s.get(db.Conversation, thread_id)
                if conv:
                    conv.updated_at = db.utcnow()
            audit(f"approval.{status}", approval_id=approval_id, tool=approval.tool_name,
                  decision=decision, reviewer_id=reviewer_id,
                  reviewer_name=reviewer.name if reviewer else "system",
                  reviewer_role=reviewer.role if reviewer else "system",
                  reviewer_limit_eur=reviewer.limit_eur if reviewer else None,
                  proposed_args=proposed, executed_args=executed,
                  message=payload.get("message"), wait_seconds=round(wait, 1))
            self._record_interrupts(thread_id, agent)
        return self.thread_view(thread_id)

    def expire_stale(self, older_than: timedelta | None = None) -> int:
        """Silence must never count as approval: reject requests nobody answered."""
        if older_than is None:
            older_than = timedelta(minutes=self.settings.approval_timeout_minutes)
        cutoff = db.utcnow() - older_than
        with db.session() as s:
            stale = [a.id for a in s.scalars(select(db.Approval).where(
                db.Approval.status == "pending")).all() if _aware(a.created_at) < cutoff]
        done = 0
        for approval_id in stale:
            try:
                self.decide(approval_id, "system:timeout", "reject", message=TIMEOUT_MESSAGE,
                            _system=True)
                done += 1
            except Conflict:
                pass
            except Exception:  # noqa: BLE001
                log.exception("Could not expire approval %s", approval_id)
        return done

    # ------------------------------------------------------------------ data
    def list_orders(self) -> list[dict[str, Any]]:
        with db.session() as s:
            return [{"id": o.id, "customer_name": o.customer_name,
                     "customer_email": o.customer_email, "item": o.item,
                     "amount_eur": o.amount_eur, "status": o.status,
                     "purchased_at": _aware(o.purchased_at).isoformat(),
                     "refunded_eur": o.refunded_eur, "refundable_eur": o.refundable_eur}
                    for o in s.scalars(select(db.Order).order_by(db.Order.id)).all()]

    def list_refunds(self) -> list[dict[str, Any]]:
        with db.session() as s:
            approvals = {a.tool_call_id: a for a in s.scalars(select(db.Approval)).all()}
            out = []
            for r in s.scalars(select(db.Refund).order_by(db.Refund.created_at.desc())).all():
                a = approvals.get(r.idempotency_key)
                out.append({"id": r.id, "order_id": r.order_id, "amount_eur": r.amount_eur,
                            "reason": r.reason, "thread_id": r.thread_id,
                            "created_at": _aware(r.created_at).isoformat(),
                            "reviewed": a is not None, "approval_status": a.status if a else None,
                            "reviewer": _reviewer_dict(a.reviewer_id) if a else None})
            return out

    def stats(self) -> dict[str, Any]:
        """Closing the loop: is the threshold right?"""
        with db.session() as s:
            approvals = s.scalars(select(db.Approval)).all()
            refunds = s.scalars(select(db.Refund)).all()
        by_status = dict.fromkeys(("pending", "approved", "edited", "rejected", "expired"), 0)
        for a in approvals:
            by_status[a.status] += 1
        human = [a for a in approvals if a.status in ("approved", "edited", "rejected")]
        waits = [(_aware(a.decided_at) - _aware(a.created_at)).total_seconds() / 60
                 for a in human if a.decided_at]
        reviewed_keys = {a.tool_call_id for a in approvals}
        auto = [r for r in refunds if r.idempotency_key not in reviewed_keys]
        n = len(human)
        rate = lambda k: round(by_status[k] / n, 3) if n else None  # noqa: E731

        insights = []
        if n >= 5:
            if (rate("approved") or 0) > 0.98:
                insights.append("Over 98% approved unchanged: the limit may be too low, or "
                                "nobody is really reading. Check a sample yourself.")
            if (rate("edited") or 0) >= 0.3:
                insights.append("Many edits: the agent lacks information or a rule. "
                                "Fix the prompt or the tool.")
            if (rate("rejected") or 0) >= 0.3:
                insights.append("Many rejections: the agent isn't ready for this action.")
        if waits and median(waits) > 60:
            insights.append("Long waiting times: too many requests, or the wrong reviewer.")
        if by_status["expired"]:
            insights.append(f"{by_status['expired']} request(s) expired unanswered.")

        return {
            "threshold_eur": self.settings.review_above_eur,
            "timeout_minutes": self.settings.approval_timeout_minutes,
            "total_requests": len(approvals),
            "by_status": by_status,
            "human_decisions": n,
            "approved_unchanged_rate": rate("approved"),
            "edited_rate": rate("edited"),
            "rejected_rate": rate("rejected"),
            "median_wait_minutes": round(median(waits), 1) if waits else None,
            "auto_refunds": {"count": len(auto),
                             "total_eur": round(sum(r.amount_eur for r in auto), 2)},
            "reviewed_refunds": {"count": len(refunds) - len(auto),
                                 "total_eur": round(sum(r.amount_eur for r in refunds
                                                        if r not in auto), 2)},
            "insights": insights,
        }
