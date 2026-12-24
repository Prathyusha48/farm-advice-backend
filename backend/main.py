from contextlib import asynccontextmanager
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import secrets
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, FastAPI, File, Form, HTTPException, Response, UploadFile
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from PIL import Image
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
import pymysql

from fastapi.middleware.cors import CORSMiddleware
from dotenv import load_dotenv

load_dotenv()
from .db import initialize, transaction, event
from . import worker

Language = Literal["en", "te", "hi"]
Rank = Literal["high", "medium", "low", "unassigned"]
Status = Literal["pending", "inReview", "responded", "resolved"]
Auth = Annotated[HTTPAuthorizationCredentials, Depends(HTTPBearer())]
EXPERT = os.environ["EXPERT_KEY"]
ACTOR = os.getenv("EXPERT_ID", "local-reviewer")
MAX_BYTES = 8 * 1024 * 1024
PUBLIC = """case_id,submission_id,crop_type,question_text,preferred_language,
created_at,server_received_at,priority,expert_status,response,response_language,
responded_at,revision,photo IS NOT NULL AS has_photo"""


def owner(auth: Auth):
    try:
        key = UUID(auth.credentials)
        if key.version != 4:
            raise ValueError
    except ValueError:
        raise HTTPException(401, "Invalid device key")
    return sha256(key.bytes).hexdigest()


def expert(auth: Auth):
    if not EXPERT or not secrets.compare_digest(
        auth.credentials.encode(), EXPERT.encode()
    ):
        raise HTTPException(403, "Expert access required")


@asynccontextmanager
async def lifespan(app):
    initialize()
    stop = worker.start()
    try:
        yield
    finally:
        stop.set()


app = FastAPI(title="Farm Advice", version="3.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv(
        "WEB_ORIGINS", "http://localhost:8731,http://127.0.0.1:8731"
    ).split(","),
    allow_methods=["GET", "POST", "PUT", "PATCH"],
    allow_headers=["Authorization", "Content-Type"],
)


@app.exception_handler(pymysql.MySQLError)
async def database_error(request, exc):
    return JSONResponse({"detail": "Database unavailable"}, status_code=503)


@app.middleware("http")
async def limits(request, call_next):
    if request.method in ("POST", "PATCH"):
        size = request.headers.get("content-length", "")
        if not size.isdigit() or int(size) > MAX_BYTES + 128 * 1024:
            return JSONResponse(
                {"detail": "Body size missing or too large"}, status_code=413
            )
    result = await call_next(request)
    if request.url.path.startswith("/api/"):
        result.headers["Cache-Control"] = "no-store"
    return result


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def render(row):
    if not row:
        raise HTTPException(404, "Case not found")
    for field in ("created_at", "server_received_at", "responded_at"):
        if row[field]:
            row[field] = row[field].isoformat(timespec="microseconds") + "Z"
    row["case_id"] = f"FA-{row['case_id']}"
    row["has_photo"] = bool(row["has_photo"])
    return row


def attachment(file):
    if not file:
        return None, None
    raw = file.file.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise HTTPException(413, "Image too large")
    try:
        with Image.open(BytesIO(raw), formats=["JPEG", "PNG", "WEBP"]) as img:
            if img.width * img.height > 16000000:
                raise ValueError
            mime = Image.MIME[img.format]
            img.load()
    except (OSError, ValueError, Image.DecompressionBombError, SyntaxError):
        raise HTTPException(422, "Invalid photo")
    return raw, mime


@app.get("/api/health")
def health():
    with transaction() as db:
        db.execute("SELECT 1 FROM cases LIMIT 1")
    return {"ok": True}


class Preference(BaseModel):
    language: Language


@app.put("/api/me")
def preference(data: Preference, device: Annotated[str, Depends(owner)]):
    with transaction() as db:
        db.execute(
            """INSERT INTO farmers VALUES (%s,%s,UTC_TIMESTAMP(6))
          ON DUPLICATE KEY UPDATE language=%s,changed_at=UTC_TIMESTAMP(6)""",
            (device, data.language, data.language),
        )
    return data


@app.get("/api/questions")
def history(device: Annotated[str, Depends(owner)]):
    with transaction() as db:
        db.execute(
            f"SELECT {PUBLIC} FROM cases WHERE owner_hash=%s ORDER BY created_at DESC",
            (device,),
        )
        return [render(r) for r in worker.enrich(db, db.fetchall())]


@app.post("/api/questions")
def submit(
    device: Annotated[str, Depends(owner)],
    submission_id: Annotated[UUID, Form()],
    question_text: Annotated[str, Form(min_length=1, max_length=16000)],
    preferred_language: Annotated[Language, Form()],
    crop_type: Annotated[Literal["cotton"], Form()],
    created_at: Annotated[AwareDatetime, Form()],
    photo: Annotated[UploadFile | None, File()] = None,
):
    if not question_text.strip():
        raise HTTPException(422, "Question required")
    image, mime = attachment(photo)
    sid = str(submission_id)
    created = created_at.astimezone(timezone.utc).replace(tzinfo=None)
    fingerprint = sha256(
        json.dumps(
            [question_text, preferred_language, crop_type, created.isoformat()]
        ).encode()
        + (image or b"")
    ).hexdigest()
    with transaction() as db:
        db.execute(
            """INSERT INTO cases (submission_id,owner_hash,payload_hash,crop_type,
            question_text,preferred_language,created_at,server_received_at,photo,mime)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON DUPLICATE KEY UPDATE case_id=case_id""",
            (
                sid,
                device,
                fingerprint,
                crop_type,
                question_text,
                preferred_language,
                created,
                now(),
                image,
                mime,
            ),
        )
        inserted = db.rowcount == 1
        db.execute(
            f"SELECT {PUBLIC} FROM cases WHERE submission_id=%s AND owner_hash=%s AND payload_hash=%s",
            (sid, device, fingerprint),
        )
        row = db.fetchone()
        if not row:
            raise HTTPException(409, "Submission ID already used")
        if inserted:
            db.execute(
                "INSERT IGNORE INTO farmers VALUES (%s,%s,UTC_TIMESTAMP(6))",
                (device, preferred_language),
            )
            event(db, row["case_id"], "received")
            worker.enqueue(db, row)
        worker.enrich(db, [row])
    return render(row)


@app.get("/api/questions/{sid}")
def read(sid: UUID, device: Annotated[str, Depends(owner)]):
    with transaction() as db:
        db.execute(
            f"SELECT {PUBLIC} FROM cases WHERE submission_id=%s AND owner_hash=%s",
            (str(sid), device),
        )
        rows = worker.enrich(db, db.fetchall())
        return render(rows[0] if rows else None)


@app.post("/api/questions/{sid}/ack")
def acknowledge(sid: UUID, device: Annotated[str, Depends(owner)]):
    with transaction() as db:
        db.execute(
            """SELECT j.case_id,j.acknowledged_at FROM advice_jobs j JOIN cases c USING(case_id)
          WHERE c.submission_id=%s AND c.owner_hash=%s AND j.advice IS NOT NULL FOR UPDATE""",
            (str(sid), device),
        )
        row = db.fetchone()
        if not row:
            raise HTTPException(404, "No available advice")
        if not row["acknowledged_at"]:
            db.execute(
                "UPDATE advice_jobs SET acknowledged_at=UTC_TIMESTAMP(6) WHERE case_id=%s",
                (row["case_id"],),
            )
            event(db, row["case_id"], "farmer_received")
    return {"ok": True}


@app.get("/api/expert/cases", dependencies=[Depends(expert)])
def cases():
    with transaction() as db:
        db.execute(
            f"""SELECT {PUBLIC},draft,CONCAT('Farmer ',LEFT(owner_hash,8)) AS farmer_id
            FROM cases ORDER BY priority,server_received_at,case_id"""
        )
        rows = worker.enrich(db, db.fetchall(), True)
        db.execute(
            "SELECT case_id,response,language,published_at FROM expert_versions ORDER BY revision"
        )
        versions = {}
        for v in db.fetchall():
            v["published_at"] = v["published_at"].isoformat() + "Z"
            versions.setdefault(v.pop("case_id"), []).append(v)
        for row in rows:
            row["previous"] = versions.get(row["case_id"], [])
        return [render(row) for row in rows]


@app.get("/api/expert/cases/{sid}/photo", dependencies=[Depends(expert)])
def photo(sid: UUID):
    with transaction() as db:
        db.execute("SELECT photo,mime FROM cases WHERE submission_id=%s", (str(sid),))
        row = db.fetchone()
    if not row or not row["photo"]:
        raise HTTPException(404, "Photo not found")
    return Response(row["photo"], media_type=row["mime"])


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=1)
    priority: Rank
    expert_status: Status
    response: str = Field(max_length=10000)
    response_language: Language


@app.patch("/api/expert/cases/{sid}", dependencies=[Depends(expert)])
def update(sid: UUID, change: Change):
    with transaction() as db:
        db.execute("SELECT * FROM cases WHERE submission_id=%s FOR UPDATE", (str(sid),))
        row = db.fetchone()
        if not row:
            raise HTTPException(404, "Case not found")
        status = change.expert_status
        if row["revision"] != change.revision or row["expert_status"] == "resolved":
            raise HTTPException(409, "Case changed. Refresh and reopen.")
        if row["expert_status"] == "responded" and status not in (
            "responded",
            "resolved",
        ):
            raise HTTPException(409, "Published response cannot be withdrawn")
        answer = change.response.strip()
        publish = status in ("responded", "resolved")
        if publish and not answer:
            raise HTTPException(422, "Enter a response before publishing or resolving")
        db.execute("INSERT IGNORE INTO experts VALUES (%s,UTC_TIMESTAMP(6))", (ACTOR,))
        if row["response"]:
            db.execute(
                """INSERT IGNORE INTO expert_versions VALUES (%s,%s,NULL,%s,%s,%s)""",
                (
                    row["case_id"],
                    row["revision"],
                    row["response"],
                    row["response_language"],
                    row["responded_at"],
                ),
            )
        stamp = now()
        if publish:
            db.execute(
                "INSERT INTO expert_versions VALUES (%s,%s,%s,%s,%s,%s)",
                (
                    row["case_id"],
                    row["revision"] + 1,
                    ACTOR,
                    answer,
                    change.response_language,
                    stamp,
                ),
            )
        event(
            db,
            row["case_id"],
            status,
            ACTOR,
            priority=change.priority,
            revision=row["revision"] + 1,
        )
        db.execute(
            """UPDATE cases SET priority=%s,expert_status=%s,draft=%s,response=%s,
            response_language=%s,responded_at=%s,revision=revision+1 WHERE submission_id=%s""",
            (
                change.priority,
                status,
                None if publish else answer,
                answer if publish else None,
                change.response_language,
                stamp if publish else None,
                str(sid),
            ),
        )
    return {"revision": change.revision + 1}


web = Path(__file__).resolve().parents[1] / "build/web"
if web.is_dir():
    app.mount("/", StaticFiles(directory=web, html=True), name="dashboard")
