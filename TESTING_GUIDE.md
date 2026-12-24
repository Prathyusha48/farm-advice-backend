# Testing Farm Advice

From the repository root activate Python 3.13 and install the test dependencies. In this workspace substitute .tools/python/tools/python.exe for python. Use MySQL 8.4. Set TEST_MYSQLD to the absolute mysqld executable if it is outside PATH and .tools/mysql/bin. Tests use a new temporary data directory and random loopback port with disposable credentials. Never provide a production data directory. Missing mysqld skips integration tests. Run on a development machine that permits local subprocesses.

```sh
python -m pip install -r tests/requirements.txt
python -m pytest --collect-only -q
python -m pytest -v
python -m pytest tests/unit -v
python -m pytest tests/integration -v
python -m pytest -m "not live and not evaluation" -v
python -m pytest --cov=backend --cov-report=term-missing --html=reports/test_report.html --self-contained-html
flutter test --no-pub
flutter analyze --no-pub lib test integration
```

tests/conftest.py provisions MySQL, uses FastAPI TestClient and blocks unexpected model requests. tests/unit checks policy and timing. tests/integration exercises real SQL, API routes, rollback, revisions, leases, concurrency, uploads, Chroma and controlled models. Fixture cards exist only in temporary test storage. No Pytest check needs an already running web backend. The separate `flutter test --no-pub -r expanded integration/server_test.dart` requires the running development API and private local key. It writes a synthetic resolved case.

## Android checklist

- Install the debug build, select each language and switch language without internet. Confirm the original text and submission language remain unchanged.
- Enable airplane mode and disable Wi-Fi. Save a unique synthetic question with a photo. Record its UUID. Close and reopen, check local history and photo access.
- Restore connectivity. Expect one FA receipt, matching text, language and image. Interrupt another upload, relaunch and retry after the lease. Verify one backend case per UUID.
- Send a serious synthetic report. Check the high-priority queue before model completion. Confirm withheld advice has no invented text. Verify photo and draft privacy, send an expert reply and confirm offline reading after restart.
- With a reviewed card, check exact first advice and references, acknowledgement after caching, subsequent expert correction and withdrawal after sync. Check background work after normal app suspension. Force-stop may require relaunch.

## Opt-in evaluation

Keep RUN_LIVE and RUN_EVALUATION unset during ordinary tests. In a separate local test environment configure an active Ollama server, models and exported ledger settings. Set RUN_LIVE=1, LIVE_CARD to an authorised card and LIVE_LANGUAGE to a reviewed first-passage language. Run `python -m pytest -m live -v`. The embedding smoke test requires the embedding service. The selection test needs the chat model and approved card. Neither replaces end-to-end checks with an indexed catalog. Unset flags afterward.

Copy tests/evaluation/cases.csv to a private results file. template.csv provides the blank header. Capture actual outputs, abstentions and references without inventing missing answers. A qualified reviewer should assess each field against current sources, record comments, sign and date the review separately. Leave uncertain items pending. With a genuinely reviewed CSV, set REVIEW_RESULTS to its path and RUN_EVALUATION=1. Run `python -m pytest -m evaluation -v`. This checks file completeness for IDs, approval, comments and safety using approved and safe as passing labels. It cannot authenticate reviewers or judge agronomy.

Report reviewed count, unsafe count (goal zero), accuracy, language clarity, citation validity, urgency and escalation errors by subgroup. From server receipt measure validated availability within 300 seconds, device acknowledgement and final resolution separately. Report all submissions, eligible cases, withheld or failed cases and missing acknowledgements. Count only validated first advice toward the five-minute target. Report latency percentiles and sample size separately from simulated tests. Use expert_versions for the earliest expert reply if an answer has been revised.

## Isolated 40-case cotton evaluation

Use a licensed local copy of the unapproved Markdown at knowledge/cotton_crop_knowledge_base.md. The exact version digest in backend/cotton.py pins the draft sentence alignments. Do not edit or mark the document approved to run these tests. For a revision index the new file, review the alignments, translations and threshold, and repeat the checks before using it. No retraining is required.

Install the test requirements, specify TEST_MYSQLD if needed and start Ollama with bge-m3 and qwen2.5:3b locally. Export model overrides directly in the shell. In PowerShell run from the backend root.

```powershell
python -m backend.cotton
python -m pytest -m "not live_llm and not live and not evaluation" --html=reports/pytest_report.html --self-contained-html
$env:RUN_LIVE_LLM="1"
$env:MODEL_TIMEOUT="150"
python -m pytest -m live_llm -s -v
python evaluation/report.py
Remove-Item Env:RUN_LIVE_LLM
```

The live test uses a new MySQL data directory, ASGI clients, real embeddings and model calls, with no public endpoint. It queries the draft index for every question including cases blocked at intake. It acknowledges answers through the test API and submits a synthetic final expert response. It never simulates model success. Optional RETRY_CASES accepts comma-separated IDs such as C2,C3. Unset it to run all 40. The report generator needs complete coverage, reads run files in timestamp order and uses the latest attempt per ID. Supply explicit JSONL paths in chronological order to limit aggregation. Review raw records locally. Only sanitised metrics and attempt history belong in Git. Keep human scores separate.

The new evaluation/evaluation_cases_40.json is distinct from the earlier independent tests/evaluation/cases.csv proposals. Use the generated evaluation/expert_review_template.csv for the new set. Human reviewers should assess each actual response and abstention, then select enough additional supported questions from future_supported_questions.json to obtain 40 substantive responses. Those proposals require fresh alignment and execution.
