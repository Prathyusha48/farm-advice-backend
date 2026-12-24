import pytest
from backend import worker, context, rag
from backend.db import transaction

pytestmark = pytest.mark.integration


def test_expert_only(client, payload, expert, monkeypatch):
    client.post("/api/questions", data=payload)
    worker.run_one()
    monkeypatch.setattr(
        rag, "request", lambda *args: {"message": {"content": '{"summary":1}'}}
    )
    assert context.run_one() and not context.run_one()
    e = client.get("/api/expert/cases", headers=expert).json()[0]
    assert e["expert_context"]["fields"]["summary"] == payload["question_text"]
    assert e["expert_context"]["escalation"]
    assert "expert_context" not in client.get("/api/questions").json()[0]
    assert (
        "expert_context"
        not in client.get("/api/questions/" + payload["submission_id"]).json()
    )


def test_deadline(client, payload):
    client.post("/api/questions", data=payload)
    with transaction() as db:
        db.execute(
            "UPDATE cases SET server_received_at=UTC_TIMESTAMP(6)-INTERVAL 301 SECOND"
        )
    worker.run_one()
    ai = client.get("/api/questions").json()[0]["ai"]
    assert not ai["advice"] and "deadline" in ai["reason"] and ai["escalated_at"]
