"""Persistent MySQL queue. Transactions never span model requests."""

import json
import logging
import os
import threading
from uuid import uuid4
from datetime import datetime, timezone
import httpx

from . import rag, context
from .db import transaction, event
from .policy import triage, validate, INJECTION, normalize

log = logging.getLogger("uvicorn.error")


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def enqueue(db, row):
    rank, reason = triage(row["question_text"])
    cid = row["case_id"]
    db.execute("UPDATE cases SET priority=%s WHERE case_id=%s", (rank, cid))
    row["priority"] = rank
    db.execute(
        """INSERT INTO advice_jobs(case_id,state,reason,escalated_at)
               VALUES (%s,'queued',%s,%s)""",
        (cid, reason, now() if reason else None),
    )
    event(db, cid, "queued", priority=rank, reason=reason)


def claim():
    with transaction() as db:
        db.execute("""SELECT case_id FROM advice_jobs
            WHERE state='queued' OR (state='processing' AND lease_until<=UTC_TIMESTAMP(6))
            ORDER BY case_id LIMIT 1 FOR UPDATE SKIP LOCKED""")
        job = db.fetchone()
        if not job:
            return None
        cid = job["case_id"]
        token = str(uuid4())
        db.execute(
            """UPDATE advice_jobs SET state='processing',lease_token=%s,
             lease_until=DATE_ADD(UTC_TIMESTAMP(6),INTERVAL 360 SECOND),
             started_at=COALESCE(started_at,UTC_TIMESTAMP(6)),attempts=attempts+1 WHERE case_id=%s""",
            (token, cid),
        )
        db.execute(
            """SELECT case_id,server_received_at,question_text,preferred_language,revision,expert_status,
                     photo IS NOT NULL AS has_photo FROM cases WHERE case_id=%s""",
            (cid,),
        )
        record = db.fetchone()
        event(db, cid, "processing")
        return record, token


def overdue(case):
    return (now() - case["server_received_at"]).total_seconds() > 300


def run_one():
    pair = claim()
    if not pair:
        return False
    case, token = pair
    cid = case["case_id"]
    rank, reason = triage(case["question_text"])
    state, safety = "escalated", "withheld"
    answer = retrieved = generated = None
    sources = []
    trace = {}

    def mark(name):
        trace[name] = now().isoformat() + "Z"

    try:
        if overdue(case):
            reason = "Advice deadline exceeded"
        elif case["expert_status"] != "pending" or case["revision"] != 1:
            reason = "Expert already handling case"
        elif reason and not reason.startswith("Potentially"):
            pass
        elif INJECTION.search(normalize(case["question_text"])):
            reason = "Untrusted instructions"
        elif case["has_photo"]:
            reason = reason or "Photo requires expert review"
        else:
            mark("retrieval_started_at")
            hits = rag.retrieve(case)
            retrieved = now()
            if hits and not overdue(case):
                mark("generation_started_at")
                raw = rag.generate(case, hits)
                generated = now()
                proposal = validate(raw, case, hits)
                mark("grounded_at")
                answer = proposal.advice
                if proposal.priority == "high":
                    rank, reason = "high", "Model suggested urgent review"
                sources = [
                    {
                        k: v
                        for k, v in h.items()
                        if k not in ("context", "approved_reply")
                    }
                    for h in hits
                ]
                state, safety = "completed", "validated"
            else:
                reason = reason or "No matching approved information"
    except (TimeoutError, httpx.TimeoutException):
        state, safety, reason = "failed", "unavailable", "Model timeout"
    except (ValueError, KeyError, TypeError):
        reason = "Invalid or conflicting evidence or output"
    except Exception as exc:
        log.warning("Case %s service failure: %s", cid, type(exc).__name__)
        state, safety, reason = (
            "failed",
            "unavailable",
            "Retrieval or model unavailable",
        )
    with transaction() as db:
        db.execute(
            "SELECT revision,expert_status FROM cases WHERE case_id=%s FOR UPDATE",
            (cid,),
        )
        latest = db.fetchone()
        db.execute(
            "SELECT lease_token FROM advice_jobs WHERE case_id=%s FOR UPDATE", (cid,)
        )
        if db.fetchone()["lease_token"] != token:
            return True
        if overdue(case):
            answer, sources, state, safety, reason = (
                None,
                [],
                "escalated",
                "withheld",
                "Advice deadline exceeded",
            )
        if answer:
            try:
                active = rag.catalog(db, True)
                if latest["revision"] != 1 or any(
                    s["digest"] not in active for s in sources
                ):
                    raise ValueError("stale evidence")
            except Exception:
                answer, sources, state, safety, reason = (
                    None,
                    [],
                    "escalated",
                    "withheld",
                    "Case or approval changed",
                )
        if latest["revision"] == 1:
            db.execute("UPDATE cases SET priority=%s WHERE case_id=%s", (rank, cid))
        stamp = now()
        if answer and (stamp - case["server_received_at"]).total_seconds() > 300:
            answer, sources, state, safety, reason = (
                None,
                [],
                "escalated",
                "withheld",
                "Advice deadline exceeded",
            )
        db.execute(
            """UPDATE advice_jobs SET state=%s,reason=%s,safety=%s,lease_token=NULL,
          lease_until=NULL,retrieved_at=%s,generated_at=%s,validated_at=%s,available_at=%s,
          escalated_at=COALESCE(escalated_at,%s),advice=%s,language=%s,sources=%s WHERE case_id=%s""",
            (
                state,
                reason,
                safety,
                retrieved,
                generated,
                stamp,
                stamp if answer else None,
                stamp if reason else None,
                answer,
                case["preferred_language"] if answer else None,
                json.dumps(sources),
                cid,
            ),
        )
        event(db, cid, "processing_trace", **trace)
        event(db, cid, state, reason=reason, safety=safety, sources=sources)
    return True


def start():
    stop = threading.Event()

    def loop(task):
        while not stop.is_set():
            try:
                if task():
                    continue
            except Exception as exc:
                log.warning("Queue deferred: %s", type(exc).__name__)
            stop.wait(1)

    if os.getenv("WORKER_ENABLED", "1") == "1":
        threading.Thread(
            target=loop, args=(run_one,), daemon=True, name="advice-worker"
        ).start()
        threading.Thread(
            target=loop, args=(context.run_one,), daemon=True, name="context-worker"
        ).start()
    return stop


def seconds(start, end):
    return None if not end else (end - start).total_seconds()


def enrich(db, rows, expert=False):
    if not rows:
        return []
    indexed = {r["case_id"]: r for r in rows}
    ids = list(indexed)
    db.execute("SELECT * FROM advice_jobs WHERE case_id IN %s", (ids,))
    jobs = db.fetchall()
    active = None
    if any(j["advice"] for j in jobs):
        try:
            active = rag.catalog(db)
        except Exception:
            active = {}
    for j in jobs:
        cid = j["case_id"]
        row = indexed[cid]
        j.pop("lease_token")
        j.pop("lease_until")
        j["sources"] = json.loads(j["sources"] or "[]")
        if j["advice"] and any(h["digest"] not in active for h in j["sources"]):
            if not j["recheck_required"]:
                rag.flag(db, cid, "Approval expired or withdrawn")
            j["recheck_required"] = True
        if j["recheck_required"]:
            j["safety"] = "revalidation required"
            j["reason"] = "Evidence changed. Expert revalidation required."
            if not expert:
                j["advice"] = None
                j["sources"] = []
        j["grounding"] = (
            "validated"
            if j["advice"] and not j["recheck_required"]
            else "not established"
        )
        start = row["server_received_at"]
        available = seconds(start, j["available_at"])
        j["metrics"] = {
            "availability_seconds": available,
            "within_target": None if available is None else 0 <= available <= 300,
            "delivery_seconds": seconds(start, j["acknowledged_at"]),
            "processing_seconds": (
                seconds(j["started_at"], j["validated_at"]) if j["started_at"] else None
            ),
            "expert_seconds": seconds(start, row["responded_at"]),
            "resolution_seconds": (
                seconds(start, row["responded_at"])
                if row["expert_status"] == "resolved"
                else None
            ),
        }
        j["delivery"] = (
            "received"
            if j["acknowledged_at"]
            else "available" if j["advice"] else j["safety"]
        )
        row["ai"] = {
            k: v.isoformat() + "Z" if isinstance(v, datetime) else v
            for k, v in j.items()
        }
    if expert:
        context.attach(db, rows)
    return rows
