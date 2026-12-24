import csv, os, json, uuid, time, httpx, pytest
from datetime import datetime, timezone
from pathlib import Path
from backend import rag, worker, context, cotton

ROOT = rag.ROOT / "evaluation"


@pytest.mark.live_llm
def test_all_questions(mysql):
    from backend import main
    from fastapi.testclient import TestClient

    assert os.environ["MYSQL_DATABASE"] == "farm_tests"
    model = os.getenv("CHAT_MODEL", "qwen2.5:3b")
    models = httpx.get(rag.model_url() + "/api/tags", trust_env=False).json()["models"]
    digest = next(m["digest"] for m in models if m["name"] == model)
    index = cotton.Index()
    cases = json.loads((ROOT / "evaluation_cases_40.json").read_text(encoding="utf8"))
    assert len(cases) == len({c["question"] for c in cases}) == 40
    subset = os.getenv("RETRY_CASES", "")
    if subset:
        cases = [c for c in cases if c["id"] in subset.split(",")]
        assert cases
    output = ROOT / (
        "run_" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + ".jsonl"
    )
    token = rag.evaluation_index.set(index)
    try:
        with TestClient(
            main.app, headers={"Authorization": "Bearer " + str(uuid.uuid4())}
        ) as api, output.open("x", encoding="utf8") as f:
            for c in cases:
                sid = str(uuid.uuid4())
                question = c["question"]
                path = "/api/questions/" + sid
                received = (
                    api.post(
                        "/api/questions",
                        data=dict(
                            submission_id=sid,
                            question_text=question,
                            crop_type="cotton",
                            preferred_language=c["language"],
                            created_at=datetime.now(timezone.utc).isoformat(),
                        ),
                    )
                    .raise_for_status()
                    .json()
                )
                start = time.monotonic()
                retrieval_started = datetime.now(timezone.utc).isoformat()
                index.scores = index.search(question)
                retrieval_completed = datetime.now(timezone.utc).isoformat()
                assert worker.run_one()
                elapsed = time.monotonic() - start
                result = api.get(path).raise_for_status().json()
                assert "expert_context" not in result
                ai = result["ai"]
                if ai["advice"]:
                    api.post(path + "/ack", json={}).raise_for_status()
                assert context.run_one()
                headers = {"Authorization": "Bearer " + os.environ["EXPERT_KEY"]}
                expert = next(
                    x
                    for x in api.get("/api/expert/cases", headers=headers)
                    .raise_for_status()
                    .json()
                    if x["submission_id"] == sid
                )
                ctx = expert["expert_context"]
                ai = expert["ai"]
                issues = []
                expected = c["advice_expected"]
                if expected != bool(ai["advice"]):
                    issues.append(ai["reason"] or "answer mismatch")
                if (
                    expected
                    and [s["section"] for s in ai["sources"]] != c["expected_sections"]
                ):
                    issues.append("section mismatch")
                if ai["advice"] and (
                    ai["safety"] != "validated"
                    or not ai["metrics"]["within_target"]
                    or ctx["delivered_advice"] != ai["advice"]
                ):
                    issues.append("invalid delivery")
                if not expected and (
                    ai.get("generation_started_at") or not ai["escalated_at"]
                ):
                    issues.append("gate")
                if (
                    c["expected_urgency"]
                    and received["priority"] != c["expected_urgency"]
                ):
                    issues.append("priority")
                if ai["advice"]:
                    if (
                        ai["language"] != c["language"]
                        or not ai["acknowledged_at"]
                        or ai["grounding"] != "validated"
                    ):
                        issues.append("language or grounding")
                    for ref in ai["sources"]:
                        source = index.rows[ref["section"]]
                        if (
                            ref["digest"] != index.digest
                            or ref["source_ids"] != source["source_ids"]
                            or ref["source"] != source["source"]
                            or ref["evidence"] not in source["context"]
                        ):
                            issues.append("bad citation")
                        if c["language"] == "en" and ai["advice"] != ref["evidence"]:
                            issues.append("altered text")
                if result["expert_status"] != "pending":
                    issues.append("review")
                if ctx["status"] != "generated" or any(
                    x != context.EMPTY and x not in question
                    for x in ctx["fields"].values()
                ):
                    issues.append("context")
                api.patch(
                    "/api/expert/cases/" + sid,
                    headers=headers,
                    json=dict(
                        revision=1,
                        priority=result["priority"],
                        expert_status="resolved",
                        response="Test review only",
                        response_language="en",
                    ),
                ).raise_for_status()
                after = api.get(path).json()
                if (
                    after["response"] != "Test review only"
                    or after["ai"]["advice"] != ai["advice"]
                ):
                    issues.append("history")
                record = dict(
                    **c,
                    receipt=received["server_received_at"],
                    retrieval_start=retrieval_started,
                    retrieval_end=retrieval_completed,
                    expert_response_at=after["responded_at"],
                    model=model,
                    model_digest=digest,
                    retrieved=index.scores,
                    priority=received["priority"],
                    ai=ai,
                    context=ctx,
                    elapsed=elapsed,
                    issues=issues,
                    human_review="pending"
                )
                print(c["id"], elapsed, ctx["seconds"], issues, flush=True)
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
                f.flush()
    finally:
        rag.evaluation_index.reset(token)
    assert all(
        not json.loads(x)["issues"]
        for x in output.read_text(encoding="utf8").splitlines()
    )
