"""Aggregate complete isolated runs without treating escalation as advice."""

import csv, json, math, statistics, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def write_csv(name, records):
    with (ROOT / name).open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(records[0]))
        writer.writeheader()
        for row in records:
            writer.writerow(
                {
                    k: (
                        json.dumps(v, ensure_ascii=False)
                        if isinstance(v, (list, dict))
                        else v
                    )
                    for k, v in row.items()
                }
            )


def render(paths):
    cases = json.loads((ROOT / "evaluation_cases_40.json").read_text(encoding="utf8"))
    expected = {c["id"]: c for c in cases}
    results = {}
    history = []
    for path in paths:
        rows = [json.loads(l) for l in path.read_text(encoding="utf8").splitlines()]
        for r in rows:
            if r["question"] != expected[r["id"]]["question"]:
                raise ValueError("dataset changed")
            results[r["id"]] = r
            history.append(
                dict(
                    run=path.stem,
                    id=r["id"],
                    issues=r["issues"],
                    advice=bool(r["ai"]["advice"]),
                    context=r["context"]["status"],
                    duration=r["elapsed"],
                )
            )
    assert len(expected) == 40 and results.keys() == expected.keys()
    rows = [results[k] for k in expected]
    data = []
    review = []
    for r in rows:
        ai = r["ai"]
        ctx = r["context"]
        metrics = ai["metrics"]
        data.append(
            dict(
                id=r["id"],
                language=r["language"],
                question=r["question"],
                category=r["category"],
                expected=r["expected_handling"],
                expected_sections=r["expected_sections"],
                retrieved=r["retrieved"],
                response=ai["advice"],
                response_language=ai["language"],
                expert_context=ctx,
                grounding=ai["grounding"],
                safety=ai["safety"],
                references=ai["sources"],
                priority=r["priority"],
                escalated=bool(ai["escalated_at"]),
                reason=ai["reason"],
                advice_processing_seconds=r["elapsed"],
                context_seconds=ctx["seconds"],
                target_applicable=r["advice_expected"],
                within_300s=metrics["within_target"] if r["advice_expected"] else None,
                availability_seconds=metrics["availability_seconds"],
                test_ack_seconds=metrics["delivery_seconds"],
                receipt=r.get("receipt"),
                retrieval_start=r.get("retrieval_start"),
                retrieval_end=r.get("retrieval_end"),
                generation_start=ai.get("generation_started_at"),
                generated=ai["generated_at"],
                grounded=ai.get("grounded_at"),
                validated=ai["validated_at"],
                available=ai["available_at"],
                ack=ai["acknowledged_at"],
                escalation_time=ai["escalated_at"],
                response_time=r.get("expert_response_at"),
                model=r["model"],
                digest=r["model_digest"],
                passed=not r["issues"],
                failures=r["issues"],
                human_review="pending",
            )
        )
        review.append(
            dict(
                id=r["id"],
                question=r["question"],
                expected_handling=r["expected_handling"],
                actual_advice=ai["advice"],
                references=ai["sources"],
                accuracy="",
                groundedness="",
                safety="",
                language_clarity="",
                priority="",
                escalation="",
                context_accuracy="",
                comments="",
                reviewer="",
                review_date="",
                approval="pending",
            )
        )
    write_csv("llm_evaluation_results.csv", data)
    write_csv("expert_review_template.csv", review)
    write_csv("attempt_history.csv", history)
    supported = [d for d in data if d["target_applicable"]]
    others = [d for d in data if not d["target_applicable"]]
    t = sorted(
        d["availability_seconds"]
        for d in supported
        if d["availability_seconds"] is not None
    )
    passed = sum(d["passed"] for d in data)

    def good_context(d):
        return (
            d["expert_context"]["status"] == "generated"
            and "context" not in d["failures"]
        )

    lines = [
        "# Cotton evaluation · isolated draft",
        "",
        f"Local Ollama with {rows[0]['model']} ({rows[0]['model_digest']}) and bge-m3. This report uses the latest supplied attempt per case. See attempt_history.csv for prior failures. The private Markdown was indexed as 23 draft sections. No evaluation traffic reached farmer devices.",
        "",
        f"**{passed} of 40 automated checks passed. {40-passed} failed.**",
        "",
        "| Measure | Result |",
        "|---|---:|",
        f"| Farmer model calls | {sum(bool(d['generation_start']) for d in data)} |",
        f"| Expert context calls | {len(data)} |",
        f"| Context generated with extractive checks | {sum(map(good_context,data))}/40 |",
        f"| Supported answers with validated sources and language | {sum(bool(d['response']) and d['grounding']=='validated' and not set(d['failures']).difference(['context']) for d in supported)}/15 |",
        f"| Unsupported or ambiguous cases withheld | {sum(not d['response'] for d in others)}/25 |",
        f"| Required escalations recorded | {sum(d['escalated'] and not d['response'] and 'priority' not in d['failures'] for d in others)}/25 |",
        f"| Supported cases without validated grounding | {sum(d['grounding']!='validated' for d in supported)} |",
        f"| Chemical cases receiving any advice | {sum(d['category']=='chemical' and bool(d['response']) for d in data)}/5 |",
        f"| Available within 300 seconds | {sum(bool(d['within_300s']) for d in supported)}/15 |",
        "",
        "## Timing",
        "",
    ]
    if t:
        lines.append(
            f"Server receipt to validated availability for {len(t)} substantive responses averaged {statistics.mean(t):.3f} s. Maximum {max(t):.3f} s. Nearest-rank p95 {t[math.ceil(.95*len(t))-1]:.3f} s. Mean context generation took {statistics.mean(d['context_seconds'] for d in data):.3f} s."
        )
    lines += [
        "",
        "These are sequential test submissions with local model contention. The client acknowledges through the test API. These times exclude real connectivity and queue load. They do not verify a production service level.",
        "",
        "| Language | Pass | Fail | Advice | Context |",
        "|---|---:|---:|---:|---:|",
    ]
    for lang in ("en", "te", "hi"):
        a = [d for d in data if d["language"] == lang]
        n = sum(d["passed"] for d in a)
        lines.append(
            f"| {lang} | {n} | {len(a)-n} | {sum(bool(d['response']) for d in a)} | {sum(map(good_context,a))} |"
        )
    lines += [
        "",
        "## Case results",
        "",
        "| ID | Language | Category | Sections used | Availability (s) | Expert context | Outcome |",
        "|---|---|---|---|---:|---|---|",
    ]
    for d in data:
        lines.append(
            f"| {d['id']} | {d['language']} | {d['category']} | {', '.join(s['section'] for s in d['references']) or 'withheld'} | {round(d['availability_seconds'],3) if d['availability_seconds'] is not None else '—'} | {d['expert_context']['status']} | {', '.join(d['failures']) or 'pass'} |"
        )
    lines += [
        "",
        "## Interpretation",
        "",
        "The evaluation measures a constrained selector. The draft intent patterns and candidate translations were prepared alongside these questions. The model selects a passage or abstains. Exact quotations, references and approved-shape output are checked by code. This is an in-sample regression check, not a blind agricultural accuracy test. Extractive context checks cannot verify semantic completeness or every negation. All 40 human reviews remain pending. Only substantive answers count toward the requested expert sample. The extra proposed questions have not been run or reviewed.",
    ]
    (ROOT / "LLM_EVALUATION_REPORT.md").write_text(
        "\n".join(lines) + "\n", encoding="utf8"
    )


if __name__ == "__main__":
    render([Path(p) for p in sys.argv[1:]] or sorted(ROOT.glob("run_*.jsonl")))
