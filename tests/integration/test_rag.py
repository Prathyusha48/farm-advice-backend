import pytest, json, hashlib, os
from backend import worker, rag
from backend.db import transaction

pytestmark = pytest.mark.integration
Q = "/api/questions"
langs = {
    "en": ("General record question", "Test receipt"),
    "te": ("సాధారణ నమోదు ప్రశ్న", "పరీక్ష సమాధానం"),
    "hi": ("सामान्य रिकॉर्ड प्रश्न", "परीक्षण उत्तर"),
}


@pytest.fixture
def index(client, tmp_path, monkeypatch):
    ledger = tmp_path / "ledger.json"
    approvals = {}
    monkeypatch.setenv("APPROVAL_LEDGER", str(ledger))
    monkeypatch.setenv("REVIEWERS", "fixture")
    monkeypatch.setattr(rag, "embed", lambda texts: [[1.0, 0.0] for _ in texts])

    def write(**changes):
        passage = dict(
            category="recordkeeping",
            text="Test receipt only.\n\nSynthetic text.",
            questions={k: [v[0]] for k, v in langs.items()},
            replies={k: v[1] for k, v in langs.items()},
        )
        doc = dict(
            document_id="demo",
            version="a",
            title="Fixture",
            organisation="Fixture",
            source="test",
            reviewer="fixture",
            crop="cotton",
            active=True,
            region="all",
            season="all",
            status="approved",
            approval_date="2020-01-01",
            valid_from="2020-01-01",
            valid_until="2099-12-31",
            passages=[passage],
        )
        if changes.pop("conflict", False):
            passage["replies"]["en"] = "Alternative"
        doc.update(changes)
        file = tmp_path / "demo.json"
        file.write_text(json.dumps(doc))
        approvals[hashlib.sha256(file.read_bytes()).hexdigest()] = "fixture"
        ledger.write_text(json.dumps(approvals))
        return rag.ingest(file)

    return write


def model(route, payload):
    assert route == "/api/chat"
    body = json.loads(payload["messages"][1]["content"])
    return {
        "message": {
            "content": json.dumps(
                dict(
                    case_id=body["case_id"],
                    language=body["language"],
                    priority="low",
                    advice=body["context"][0]["approved_reply"],
                    source_references=[h["chunk"] for h in body["context"]],
                    safety_status="supported",
                    requires_expert=False,
                    escalation_reason=None,
                )
            )
        }
    }


@pytest.mark.parametrize("lang", langs)
def test_delivery(client, index, payload, monkeypatch, lang, expert):
    assert index() == index() == 2
    assert len(rag.eligible()) == 1
    monkeypatch.setattr(rag, "request", model)
    text, answer = langs[lang]
    client.post(Q, data=dict(payload, question_text=text, preferred_language=lang))
    worker.run_one()
    r = client.get(Q).json()[0]
    ai = r["ai"]
    assert (
        ai["advice"] == answer
        and ai["language"] == lang
        and ai["metrics"]["within_target"]
    )
    assert r["expert_status"] == "notRequired" and len(ai["sources"]) == 2
    for _ in range(2):
        assert client.post(
            Q + "/" + payload["submission_id"] + "/ack", json={}
        ).is_success
    assert client.get(Q).json()[0]["ai"]["metrics"]["delivery_seconds"] >= 0
    index(version="b")
    assert len(rag.eligible()) == 1
    r = client.get(Q).json()[0]
    assert r["ai"]["advice"] is None and r["expert_status"] == "pending"
    assert client.get("/api/expert/cases", headers=expert).json()[0]["ai"][
        "recheck_required"
    ]


@pytest.mark.parametrize(
    "invalid",
    [
        dict(active=False),
        dict(status="draft"),
        dict(valid_until="2021-01-01"),
        dict(valid_from="2099-01-01"),
        dict(reviewer="other"),
        dict(crop="rice"),
    ],
)
def test_reject(index, invalid):
    with pytest.raises(ValueError):
        index(**invalid)
    assert not rag.eligible()


def test_conflict(index, payload):
    index()
    index(document_id="other", conflict=True)
    with pytest.raises(ValueError):
        rag.retrieve(payload)


def test_no_match(index, payload, monkeypatch):
    index()
    assert not rag.retrieve(dict(payload, question_text="Unrelated"))
    monkeypatch.setattr(rag, "embed", lambda texts: [[0.0, 1.0]])
    assert not rag.retrieve(payload)
    monkeypatch.setenv("REVIEWERS", "")
    assert not rag.eligible()


def test_rollback(client, payload, monkeypatch):
    import pymysql

    def broken(*a):
        raise pymysql.OperationalError("interrupted")

    with monkeypatch.context() as patch:
        patch.setattr(worker, "enqueue", broken)
        assert client.post(Q, data=payload).status_code == 503
    assert client.get(Q).json() == []
    assert client.post(Q, data=payload).is_success


def test_backlog(client, payload):
    from uuid import uuid4

    for _ in range(5):
        assert client.post(Q, data=dict(payload, submission_id=str(uuid4()))).is_success
    for _ in range(5):
        assert worker.run_one()
    assert not worker.run_one() and len(client.get(Q).json()) == 5


def test_limits(client, payload):
    assert (
        client.post(
            Q,
            data=payload,
            files={"photo": ("large.jpg", bytes(9 * 1024 * 1024), "image/jpeg")},
        ).status_code
        == 413
    )
    assert client.get(Q + "/invalid").status_code == 422
    assert client.get(Q + "/" + payload["submission_id"]).status_code == 404


def test_urgent_delivery(client, index, payload, monkeypatch, expert):
    monkeypatch.setitem(langs, "en", ("Rapid spreading damage", "Synthetic receipt"))
    index()
    monkeypatch.setattr(rag, "request", model)
    client.post(Q, data=dict(payload, question_text=langs["en"][0]))
    worker.run_one()
    row = client.get("/api/expert/cases", headers=expert).json()[0]
    assert row["ai"]["advice"] == "Synthetic receipt"
    assert row["priority"] == "high" and row["expert_status"] == "pending"


def test_conflicting_edit(client, index, payload, monkeypatch, expert):
    index()

    def interrupted(route, body):
        assert client.patch(
            "/api/expert/cases/" + payload["submission_id"],
            headers=expert,
            json=dict(
                revision=1,
                priority="high",
                expert_status="inReview",
                response="private",
                response_language="te",
            ),
        ).is_success
        return model(route, body)

    monkeypatch.setattr(rag, "request", interrupted)
    client.post(Q, data=payload)
    worker.run_one()
    row = client.get(Q).json()[0]
    assert row["priority"] == "high" and row["ai"]["advice"] is None


def test_unavailable_index(client, index, payload, monkeypatch):
    index()

    def unavailable():
        raise ConnectionError

    monkeypatch.setattr(rag, "collection", unavailable)
    client.post(Q, data=payload)
    worker.run_one()
    assert client.get(Q).json()[0]["ai"]["state"] == "failed"
