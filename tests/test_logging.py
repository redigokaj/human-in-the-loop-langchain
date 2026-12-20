"""The logs are evidence: check that LLM calls, decisions and refunds are recorded."""

import json
import logging

import pytest

from hitl.logging_setup import (
    AUDIT_LOGGER,
    LLM_LOGGER,
    ContextFilter,
    JsonFormatter,
    configure_logging,
    redact,
    request_id_var,
    thread_id_var,
)
from hitl.service import Forbidden

from .conftest import call, echo_last_tool, say


def events(caplog, logger: str | None = None) -> list[dict]:
    out = []
    for r in caplog.records:
        if logger and r.name != logger:
            continue
        ev = getattr(r, "event", None)
        if isinstance(ev, dict):
            out.append(ev)
    return out


def named(evs: list[dict], name: str) -> list[dict]:
    return [e for e in evs if e.get("event") == name]


def refund_480():
    return (
        call("get_order", order_id="A-1042", customer_name="Chloé Martin"),
        call(
            "issue_refund",
            order_id="A-1042",
            customer_name="Chloé Martin",
            amount_eur=480,
            reason="Scratched chairs",
        ),
        echo_last_tool(),
    )


# ------------------------------------------------------------------ format
def test_json_formatter_merges_event_and_context():
    rec = logging.LogRecord(
        "hitl.audit", logging.INFO, __file__, 1, "approval.approved", None, None
    )
    rec.event = {"event": "approval.approved", "amount": 480}
    tok1, tok2 = request_id_var.set("req-1"), thread_id_var.set("thr-1")
    try:
        ContextFilter().filter(rec)
    finally:
        request_id_var.reset(tok1)
        thread_id_var.reset(tok2)
    line = json.loads(JsonFormatter().format(rec))
    assert line["event"] == "approval.approved"
    assert line["amount"] == 480
    assert line["request_id"] == "req-1" and line["thread_id"] == "thr-1"
    assert line["level"] == "INFO" and line["logger"] == "hitl.audit"
    assert line["ts"].endswith("+00:00")


@pytest.mark.parametrize(
    "secret",
    [
        "gsk_" + "a" * 40,
        "sk-ant-api03-" + "b" * 40,
        "sk-proj-" + "c" * 40,
        "Bearer abcdefghijklmnopqrstuvwxyz",
    ],
)
def test_secrets_are_redacted(secret):
    assert secret not in redact(f"key={secret} end")
    rec = logging.LogRecord("x", logging.ERROR, __file__, 1, f"failed with {secret}", None, None)
    rec.event = {"nested": {"headers": [secret]}}
    assert secret not in JsonFormatter().format(rec)


def test_database_password_is_redacted():
    assert "s3cret" not in redact("postgresql+psycopg://hitl:s3cret@postgres:5432/hitl")


def test_configure_logging_writes_jsonl_files(tmp_path):
    configure_logging("INFO", "json", str(tmp_path))
    try:
        logging.getLogger(AUDIT_LOGGER).info(
            "approval.rejected", extra={"event": {"event": "approval.rejected", "x": 1}}
        )
        logging.getLogger(LLM_LOGGER).info("llm.end", extra={"event": {"event": "llm.end"}})
        for h in (
            logging.getLogger().handlers
            + logging.getLogger(AUDIT_LOGGER).handlers
            + logging.getLogger(LLM_LOGGER).handlers
        ):
            h.flush()
        audit_lines = (tmp_path / "audit.jsonl").read_text().splitlines()
        llm_lines = (tmp_path / "llm.jsonl").read_text().splitlines()
        app_lines = (tmp_path / "app.jsonl").read_text().splitlines()
        assert json.loads(audit_lines[-1])["event"] == "approval.rejected"
        assert json.loads(llm_lines[-1])["event"] == "llm.end"
        assert len(app_lines) >= 2  # app.jsonl gets everything
    finally:
        logging.config.dictConfig({"version": 1, "disable_existing_loggers": False})
        for name in ("", AUDIT_LOGGER, LLM_LOGGER):
            lg = logging.getLogger(name)
            for h in list(lg.handlers):
                lg.removeHandler(h)
                h.close()
            lg.propagate = True


# ------------------------------------------------------------- LLM calls
def test_every_llm_and_tool_call_is_logged(harness, caplog):
    caplog.set_level(logging.INFO)
    svc = harness.service(
        call("get_order", order_id="A-1001", customer_name="Ana Silva"), say("Found it!")
    )
    view = svc.chat("Where is my order A-1001?")
    evs = events(caplog, LLM_LOGGER)

    starts, ends = named(evs, "llm.start"), named(evs, "llm.end")
    assert len(starts) == 2 and len(ends) == 2
    first = starts[0]["messages"]
    assert first[0]["role"] == "system" and "content" not in first[0]  # hash only
    assert first[-1] == {"role": "human", "content": "Where is my order A-1001?"}
    assert ends[0]["output"]["tool_calls"][0]["name"] == "get_order"
    assert ends[1]["output"]["content"] == "Found it!"
    assert all(e["latency_ms"] is not None for e in ends)

    [tool_end] = named(evs, "tool.end")
    assert "A-1001" in tool_end["output"]

    # thread_id ties the call log to the conversation
    llm_records = [r for r in caplog.records if r.name == LLM_LOGGER]
    assert {getattr(r, "thread_id", None) for r in llm_records} == {view["thread_id"]}


def test_content_logging_can_be_switched_off(harness, caplog):
    caplog.set_level(logging.INFO)
    harness.settings.log_llm_content = False
    svc = harness.service(say("Personal reply"))
    svc.chat("My address is 1 Secret Street")
    text = caplog.text + json.dumps(events(caplog), default=str)
    assert "Secret Street" not in text and "Personal reply" not in text
    assert named(events(caplog, LLM_LOGGER), "llm.end")[0]["output"]["chars"] == 14


# ----------------------------------------------------------------- audit
def test_audit_trail_of_a_review(harness, caplog):
    caplog.set_level(logging.INFO)
    svc = harness.service(*refund_480())
    view = svc.chat("refund A-1042")
    [req] = [a for a in view["approvals"] if a["status"] == "pending"]

    with pytest.raises(Forbidden):
        svc.decide(req["id"], "sam", "approve")
    svc.decide(req["id"], "lee", "edit", amount_eur=240)

    evs = events(caplog, AUDIT_LOGGER)
    names = [e["event"] for e in evs]
    assert names == [
        "conversation.started",
        "chat.user_message",
        "identity.verified",  # get_order
        "approval.requested",
        "approval.decision_refused",
        "identity.verified",  # checked again when the refund runs
        "refund.issued",
        "chat.assistant_reply",
        "approval.edited",
    ]
    requested = named(evs, "approval.requested")[0]
    assert requested["proposed_args"]["amount_eur"] == 480
    refused = named(evs, "approval.decision_refused")[0]
    assert refused["reviewer_id"] == "sam" and refused["http_status"] == 403
    edited = named(evs, "approval.edited")[0]
    assert edited["reviewer_name"] == "Lee Novak"
    assert edited["proposed_args"]["amount_eur"] == 480
    assert edited["executed_args"]["amount_eur"] == 240
    assert edited["wait_seconds"] >= 0
    assert named(evs, "refund.issued")[0]["amount_eur"] == 240


def test_rejection_and_expiry_are_audited(harness, caplog):
    from datetime import timedelta

    caplog.set_level(logging.INFO)
    svc = harness.service(*refund_480(), *refund_480())
    a = [x for x in svc.chat("refund A-1042")["approvals"] if x["status"] == "pending"][0]
    svc.decide(a["id"], "fin", "reject", message="Outside the window")
    b = [x for x in svc.chat("refund A-1042 again")["approvals"] if x["status"] == "pending"][0]
    svc.expire_stale(timedelta(0))

    evs = events(caplog, AUDIT_LOGGER)
    [rej] = named(evs, "approval.rejected")
    assert rej["message"] == "Outside the window" and rej["reviewer_role"] == "Finance"
    [exp] = named(evs, "approval.expired")
    assert exp["approval_id"] == b["id"] and exp["reviewer_role"] == "system"
    assert not named(evs, "refund.issued")


def test_blocked_refund_is_audited(harness, caplog):
    caplog.set_level(logging.INFO)
    svc = harness.service(
        call(
            "issue_refund",
            order_id="A-1078",
            customer_name="Felix Wagner",
            amount_eur=20,
            reason="x",
        ),
        echo_last_tool(),
    )
    svc.chat("refund my shipped casserole")
    [blocked] = named(events(caplog, AUDIT_LOGGER), "refund.blocked")
    assert "not been delivered" in blocked["result"]


# ------------------------------------------------------------------ HTTP
def test_request_id_header_and_access_log(make_client, caplog):
    caplog.set_level(logging.DEBUG)
    c = make_client(say("hi"))
    r = c.post("/api/chat", json={"message": "hello"}, headers={"X-Request-ID": "abc123"})
    assert r.headers["X-Request-ID"] == "abc123"
    [access] = [e for e in events(caplog, "hitl.access") if e["path"] == "/api/chat"]
    assert access["status"] == 200 and access["method"] == "POST"
    assert access["duration_ms"] >= 0
    # Records logged during the request carry its ID.
    llm = [r for r in caplog.records if r.name == LLM_LOGGER]
    assert llm and all(getattr(r, "request_id", None) == "abc123" for r in llm)
    assert c.get("/api/health").headers["X-Request-ID"]
