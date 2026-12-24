import pytest, os, json, hashlib
from pathlib import Path
from backend import rag, policy

pytestmark = pytest.mark.live


def test_embedding():
    vectors = rag.embed(["Cotton", "పత్తి", "कपास"])
    assert len(vectors) == 3 and len(set(map(len, vectors))) == 1


def test_approved_selection():
    raw = Path(os.environ["LIVE_CARD"]).read_bytes()
    doc = rag.Document.model_validate_json(raw)
    digest = hashlib.sha256(raw).hexdigest()
    assert rag.approved(doc, digest)
    lang = os.environ["LIVE_LANGUAGE"]
    p = doc.passages[0]
    case = dict(case_id=1, preferred_language=lang, question_text=p.questions[lang][0])
    assert not policy.triage(case["question_text"])[1]
    key, text, _ = next(rag.chunks(doc, digest))
    hits = [dict(chunk=key, approved_reply=p.replies[lang], context=text)]
    assert policy.validate(rag.generate(case, hits), case, hits)
