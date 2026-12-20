from .conftest import call, echo_last_tool, say


def _refund_script():
    return (
        call("get_order", order_id="A-1042", customer_name="Chloé Martin"),
        call(
            "issue_refund",
            order_id="A-1042",
            customer_name="Chloé Martin",
            amount_eur=480,
            reason="Scratched",
        ),
        echo_last_tool(),
    )


def test_health_and_config(make_client):
    c = make_client()
    assert c.get("/api/health").json() == {"status": "ok"}
    cfg = c.get("/api/config").json()
    assert cfg["default_provider"] == "groq"
    assert {p["id"] for p in cfg["providers"]} == {"groq", "anthropic", "openai"}
    assert cfg["review_above_eur"] == 50
    assert {r["id"] for r in cfg["reviewers"]} == {"sam", "lee", "fin"}


def test_plain_chat(make_client):
    c = make_client(say("Hi! I'm Mila."))
    r = c.post("/api/chat", json={"message": "hello"})
    assert r.status_code == 200
    body = r.json()
    assert body["messages"][-1] == {
        "id": body["messages"][-1]["id"],
        "role": "assistant",
        "content": "Hi! I'm Mila.",
    }
    assert c.get("/api/conversations").json()[0]["thread_id"] == body["thread_id"]


def test_full_review_cycle_over_http(make_client):
    c = make_client(*_refund_script())
    body = c.post("/api/chat", json={"message": "refund A-1042"}).json()
    assert body["waiting_for_review"]
    thread = body["thread_id"]

    queue = c.get("/api/approvals", params={"status": "pending"}).json()
    assert len(queue) == 1
    approval_id = queue[0]["id"]

    # The customer has to wait for the decision.
    assert c.post("/api/chat", json={"message": "?", "thread_id": thread}).status_code == 409
    # Sam may not approve EUR 480.
    r = c.post(
        f"/api/approvals/{approval_id}/decision", json={"reviewer_id": "sam", "decision": "approve"}
    )
    assert r.status_code == 403
    assert "200" in r.json()["detail"]
    # Sam may lower it to a amount within the limit.
    r = c.post(
        f"/api/approvals/{approval_id}/decision",
        json={"reviewer_id": "sam", "decision": "edit", "amount_eur": 150},
    )
    assert r.status_code == 200, r.text
    assert not r.json()["waiting_for_review"]

    # Second click: conflict, not a second refund.
    r = c.post(
        f"/api/approvals/{approval_id}/decision",
        json={"reviewer_id": "sam", "decision": "edit", "amount_eur": 150},
    )
    assert r.status_code == 409

    refunds = c.get("/api/refunds").json()
    assert [(x["order_id"], x["amount_eur"], x["reviewed"]) for x in refunds] == [
        ("A-1042", 150, True)
    ]
    order = next(o for o in c.get("/api/orders").json() if o["id"] == "A-1042")
    assert order["refundable_eur"] == 330
    stats = c.get("/api/stats").json()
    assert stats["by_status"]["edited"] == 1


def test_decision_validation(make_client):
    c = make_client(*_refund_script())
    c.post("/api/chat", json={"message": "refund A-1042"})
    approval_id = c.get("/api/approvals").json()[0]["id"]
    bad = c.post(
        f"/api/approvals/{approval_id}/decision", json={"reviewer_id": "lee", "decision": "respond"}
    )
    assert bad.status_code == 422
    no_reason = c.post(
        f"/api/approvals/{approval_id}/decision", json={"reviewer_id": "lee", "decision": "reject"}
    )
    assert no_reason.status_code == 400
    assert c.get("/api/approvals/x").status_code in (404, 405)
    missing = c.post(
        "/api/approvals/nope/decision", json={"reviewer_id": "lee", "decision": "approve"}
    )
    assert missing.status_code == 404


def test_expire_endpoint(make_client):
    c = make_client(*_refund_script())
    c.post("/api/chat", json={"message": "refund A-1042"})
    assert c.post("/api/approvals/expire", json={"older_than_minutes": 0}).json() == {"expired": 1}
    assert c.get("/api/approvals").json()[0]["status"] == "expired"


def test_unknown_conversation(make_client):
    c = make_client()
    assert c.get("/api/conversations/does-not-exist").status_code == 404


def test_unconfigured_provider_is_a_clear_error(settings, tmp_path):
    from fastapi.testclient import TestClient

    from hitl.api import create_app

    from .conftest import FakeKB

    with TestClient(create_app(settings, kb=FakeKB())) as c:  # real factory, no OpenAI key
        r = c.post("/api/chat", json={"message": "hi", "provider": "openai"})
        assert r.status_code == 400
        assert "OPENAI_API_KEY" in r.json()["detail"]
