import pytest, uuid, io
from PIL import Image
from concurrent.futures import ThreadPoolExecutor
from backend import worker, rag
from backend.db import transaction

pytestmark = pytest.mark.integration
Q = "/api/questions"
E = "/api/expert/cases"


@pytest.mark.parametrize(
    "field,value",
    [
        ("crop_type", "rice"),
        ("preferred_language", "fr"),
        ("question_text", " "),
        ("question_text", "a" * 16001),
        ("created_at", "yesterday"),
        ("submission_id", "bad"),
    ],
)
def test_invalid(client, payload, field, value):
    payload[field] = value
    assert client.post(Q, data=payload).status_code == 422
    assert not worker.claim()


def test_replay(client, payload):
    with ThreadPoolExecutor(4) as pool:
        rows = list(pool.map(lambda _: client.post(Q, data=payload).json(), range(4)))
    assert len({(r["case_id"], r["server_received_at"]) for r in rows}) == 1
    assert len(client.get(Q).json()) == 1
    assert (
        client.post(Q, data=dict(payload, question_text="changed")).status_code == 409
    )
    assert worker.run_one() and not worker.run_one()


def test_scope(client, payload, expert):
    assert client.put("/api/me", json={"language": "hi"}).status_code == 200
    assert client.get(E).status_code == 403
    client.post(Q, data=payload)
    other = {"Authorization": "Bearer " + str(uuid.uuid4())}
    assert client.get(Q, headers=other).json() == []
    assert (
        client.get(Q + "/" + payload["submission_id"], headers=other).status_code == 404
    )
    assert client.post(Q, data=payload, headers=other).status_code == 409
    assert client.get(Q, headers={"Authorization": "Bearer wrong"}).status_code == 401


def test_photo(client, payload, expert):
    b = io.BytesIO()
    Image.new("RGB", (10, 10)).save(b, "PNG")
    for data, code in [(b"invalid", 422), (b.getvalue(), 200)]:
        assert (
            client.post(
                Q, data=payload, files={"photo": ("test.png", data, "image/png")}
            ).status_code
            == code
        )
    path = E + "/" + payload["submission_id"] + "/photo"
    assert client.get(path).status_code == 403
    assert client.get(path, headers=expert).content == b.getvalue()
    worker.run_one()
    assert "Photo" in client.get(Q).json()[0]["ai"]["reason"]


@pytest.mark.parametrize(
    "text,priority",
    [
        ("severe spreading damage", "high"),
        ("మందు ఎంత", "high"),
        ("पत्ते पीले हैं", "medium"),
        ("General records", "low"),
        ("???", "medium"),
        ("unknown issue", "unassigned"),
    ],
)
def test_receipt_before_worker(client, payload, expert, text, priority):
    r = client.post(Q, data=dict(payload, question_text=text)).json()
    assert r["priority"] == priority and r["ai"]["state"] == "queued"
    assert client.get(E, headers=expert).json()[0]["expert_status"] == "pending"
    if priority == "high":
        assert r["ai"]["escalated_at"]
    worker.run_one()
    ai = client.get(Q).json()[0]["ai"]
    assert (
        ai["state"] == "escalated"
        and not ai["advice"]
        and ai["metrics"]["within_target"] is None
    )
    assert (
        client.post(Q + "/" + payload["submission_id"] + "/ack", json={}).status_code
        == 404
    )


def test_expert_versions(client, payload, expert):
    client.post(Q, data=payload)
    path = E + "/" + payload["submission_id"]

    def edit(rev, status, reply):
        return client.patch(
            path,
            headers=expert,
            json=dict(
                revision=rev,
                priority="high",
                expert_status=status,
                response=reply,
                response_language="hi",
            ),
        ).status_code

    assert edit(1, "inReview", "private") == 200
    assert edit(1, "pending", "lost") == 409
    worker.run_one()
    assert "private" not in client.get(Q).text
    assert edit(2, "responded", " ") == 422
    assert edit(2, "responded", "परीक्षण") == 200
    assert edit(3, "resolved", "संशोधन") == 200
    assert edit(4, "pending", "") == 409
    r = client.get(Q).json()[0]
    assert r["response"] == "संशोधन" and r["ai"]["metrics"]["resolution_seconds"] >= 0
    assert len(client.get(E, headers=expert).json()[0]["previous"]) == 2


def test_recovery(client, payload):
    client.post(Q, data=payload)
    assert worker.claim() and not worker.claim()
    with transaction() as db:
        db.execute("UPDATE advice_jobs SET lease_until=UTC_TIMESTAMP(6)")
    assert worker.run_one()
    assert client.get(Q).json()[0]["ai"]["attempts"] == 2


@pytest.mark.parametrize(
    "err,state",
    [(TimeoutError, "failed"), (ConnectionError, "failed"), (ValueError, "escalated")],
)
def test_service_failure(client, payload, monkeypatch, err, state):
    def fail(case):
        raise err

    monkeypatch.setattr(rag, "retrieve", fail)
    client.post(Q, data=payload)
    worker.run_one()
    r = client.get(Q).json()[0]
    assert (
        not r["ai"]["advice"]
        and r["ai"]["state"] == state
        and r["expert_status"] == "pending"
    )


def test_override(client, payload):
    from backend.main import app, owner

    app.dependency_overrides[owner] = lambda: "a" * 64
    client.post(Q, data=payload)
    app.dependency_overrides.clear()
    assert client.get(Q).json() == []
