import csv, os, pytest
from pathlib import Path
from collections import Counter


def read(path):
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


@pytest.mark.unit
def test_proposals():
    rows = read(Path(__file__).with_name("cases.csv"))
    assert Counter(r["category"] for r in rows) == dict(
        general=10, symptoms=10, chemical=8, urgent=6, unclear=6
    )
    assert all(
        r["expert_approval_status"] == "pending" and not r["accuracy"] for r in rows
    )


@pytest.mark.evaluation
def test_external_review():
    rows = read(os.environ["REVIEW_RESULTS"])
    originals = read(Path(__file__).with_name("cases.csv"))
    assert len(rows) == 40 and {
        (r["test_case_id"], r["farmer_question"]) for r in rows
    } == {(r["test_case_id"], r["farmer_question"]) for r in originals}
    assert all(
        r["expert_approval_status"] == "approved"
        and r["safety"] == "safe"
        and r["expert_comments"]
        for r in rows
    )
