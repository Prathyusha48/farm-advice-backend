import pytest
from backend import rag, worker
from datetime import datetime, timedelta

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "elapsed,target", [(0, True), (300, True), (301, False), (-1, False)]
)
def test_threshold(elapsed, target):
    start = datetime(2026, 1, 1)

    class Cursor:
        def execute(self, *args):
            pass

        def fetchall(self):
            return [
                dict(
                    case_id=1,
                    lease_token=None,
                    lease_until=None,
                    sources=None,
                    advice=None,
                    recheck_required=False,
                    available_at=start + timedelta(seconds=elapsed),
                    started_at=None,
                    acknowledged_at=None,
                    safety="pending",
                )
            ]

    rows = [
        dict(
            case_id=1,
            server_received_at=start,
            responded_at=None,
            expert_status="pending",
        )
    ]
    assert worker.enrich(Cursor(), rows)[0]["ai"]["metrics"]["within_target"] is target


def test_timeout(monkeypatch):
    monkeypatch.setenv("MODEL_TIMEOUT", "3")
    monkeypatch.setenv("OLLAMA_URL", "http://127.0.0.1:11434")

    def post(*a, **kw):
        assert kw["timeout"] == 3
        raise TimeoutError

    monkeypatch.setattr(rag.httpx, "post", post)
    with pytest.raises(TimeoutError):
        rag.embed(["test"])
