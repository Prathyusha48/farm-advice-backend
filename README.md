# Farm Advice Service — Backend

**Developer** Prathyusha Buddha · [Flutter app and expert dashboard](https://github.com/Prathyusha48/farm-advice-frontend)

Poor connectivity and expert backlogs can delay help for cotton farmers. This FastAPI service accepts retried submissions, prioritises serious cases immediately and lets experts review both evidence and previous replies. Safe first advice within five minutes of server receipt is a target. Live performance and agricultural accuracy await evaluation.

## Architecture and API

Python 3.13, FastAPI, Pydantic, PyMySQL and MySQL 8.4 handle requests and durable jobs. Pillow validates photos. A worker claims committed jobs, retrieves reviewed evidence from ChromaDB and requests structured output from Ollama. SQL transactions preserve case history, revisions, timestamps and delivery acknowledgements.

| Endpoint | Purpose |
| --- | --- |
| GET /api/health | Check database connectivity |
| PUT /api/me | Save the device language |
| POST /api/questions | Accept a multipart question and optional photo, deduplicated by submission UUID |
| GET /api/questions and /api/questions/{sid} | Return the device owner's history and details |
| POST /api/questions/{sid}/ack | Acknowledge cached AI advice |
| GET /api/expert/cases and /api/expert/cases/{sid}/photo | Review the queue, evidence and protected photos |
| PATCH /api/expert/cases/{sid} | Update priority, save a draft, publish a reply or resolve with revision checking |

The app uses a per-install UUID v4 bearer credential. Experts use a separate operator-managed bearer key. Queue order follows priority and then receipt time. Reviewers can inspect withheld or delivered AI text, sources, escalation reasons and prior expert responses.

## Installation

```sh
git clone https://github.com/Prathyusha48/farm-advice-backend.git
cd farm-advice-backend
python -m venv .venv
```

Activate with `.venv\Scripts\Activate.ps1` on Windows or `source .venv/bin/activate` on Unix. Run from the repository root.

```sh
python -m pip install -r backend/requirements.txt
```

Create a dedicated MySQL database using `CREATE DATABASE farm_advice CHARACTER SET utf8mb4;`. Provision a dedicated account with SELECT, INSERT, UPDATE and CREATE on that database. Copy .env.example to .env, set MYSQL_HOST, MYSQL_PORT, MYSQL_DATABASE, MYSQL_USER, MYSQL_PASSWORD, a random private EXPERT_KEY and EXPERT_ID. Set WEB_ORIGINS to comma-separated exact frontend origins. Keep development on loopback. Startup creates missing tables from backend/schema.sql, accounts.sql and advice.sql. Back up existing data before upgrading.

```sh
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8765 --no-access-log
```

See [interactive API docs](http://127.0.0.1:8765/docs). For a phone use the laptop LAN IP as --host on a trusted network. The optional Windows launcher `python backend/local.py` expects .tools/mysql/bin/mysqld.exe, provisions separate local credentials and uses FARM_BIND and FARM_PORT. Run the linked frontend independently.

## Optional retrieval and model setup

Without eligible evidence the expert queue remains available. Obtain authorised cotton cards and review [AI safety and approvals](AI_SAFETY.md) before ingestion. No approved documents or model weights are bundled. Allow several GB of storage and memory. With a local Ollama service running, operators can install the defaults using `ollama pull bge-m3` and `ollama pull qwen2.5:3b`.

Configure OLLAMA_URL, EMBED_MODEL, CHAT_MODEL, CHROMA_PATH, MODEL_TIMEOUT, MIN_SIMILARITY, REVIEWERS, APPROVAL_LEDGER, FARM_REGION and FARM_SEASON. Stop the API before indexing into the embedded store.

```sh
python -m backend.ingest knowledge/approved/card.json
```

Repeat for each current approved file to recreate the index, then restart the service. Use --local with the Windows launcher database. Reindex after changing embedding models. The worker accepts only exact reviewed wording and verified chunk references in English, Telugu or Hindi. Chemical quantities, unsafe requests, ambiguous input, photos and provider failures go to experts. Proposed urgency rules in backend/priority.json require expert validation. High-priority cases can stay under review after first advice.

## Testing and limitations

```sh
python -m pip install -r tests/requirements.txt
python -m pytest --collect-only -q
python -m pytest -m "not live and not evaluation" -v
```

See [testing guide](TESTING_GUIDE.md) for disposable MySQL, model checks and the 40 pending human evaluation cases. Exact question matching limits coverage. A shared expert key and per-install identities are development controls. Production rollout requires individual accounts, HTTPS, monitoring, backups and privacy controls.

## Cotton draft evaluation and expert context

Read the [isolated evaluation procedure](TESTING_GUIDE.md) and [measured results](evaluation/LLM_EVALUATION_REPORT.md). Place the authorised local draft in knowledge/cotton_crop_knowledge_base.md and run `python -m backend.cotton` with Ollama running. The importer splits COT-01 through COT-23 and associates S01–S21 URLs without embedding the bibliography. Chroma uses a separate collection per document digest and embedding model. This draft is excluded from Git and cannot authorise real answers.

The isolated harness uses full-question language patterns, multilingual vector retrieval and bounded model selection of an aligned passage or abstention. English quotations are extracted by sentence position. Hindi and Telugu candidates are fixed draft translations awaiting review. This deliberately narrow demonstration cannot answer arbitrary paraphrases. Production uses the reviewed JSON card workflow above. An optional section ID on a reviewed passage preserves its COT reference. Replacing a seasonal card requires a new version and ledger entry.

All cases remain in expert review after AI availability. The expert-only worker selects verbatim spans from the reported text. Field labels are in English, with original-language evidence. Missing details are marked explicitly. Failures use a labelled fallback. Summaries are evidence excerpts, not diagnoses. Processing stages and expert context use existing case_events. No destructive migration is required. The advice worker withholds late results after 300 seconds from server receipt. Delivery timing uses a separate cache acknowledgement.
