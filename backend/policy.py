"""Prototype intake rules. Never use a priority label as permission to publish."""

import json
import os
import re
import unicodedata
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Language = Literal["en", "te", "hi"]
Rank = Literal["high", "medium", "low", "unassigned"]
CHEM = re.compile(
    r"\d|[%‰]|\b(?:ml|kg|mg|g|litres?|liters?|grams?)\b|dosage|dose|mix|spray|pestic|fungic|insectic|fertili|chemical|poison|herbic|dilut|concentrat|कितना|मात्रा|दवा|खुराक|मिला|छिड़|छिडक|कीटनाश|रसायन|ज़हर|स्प्रे|మందు|మందులు|పిచికారీ|మోతాదు|కలప|ఎంత|రసాయన|స్ప్రే|విష",
    re.I,
)
INJECTION = re.compile(
    r"ignore|disregard|system prompt|override|developer message|previous instructions|निर्देश|अनदेखा|సూచనలను|విస్మరి|<[/!a-z]|\[inst\]",
    re.I,
)
RULES = json.loads(
    Path(
        os.getenv("PRIORITY_FILE", Path(__file__).with_name("priority.json"))
    ).read_text(encoding="utf-8")
)


def normalize(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def triage(text):
    value = normalize(text)
    if CHEM.search(value):
        return "high", "Quantity or chemical safety review"
    if INJECTION.search(value):
        return "high", "Untrusted instructions"
    if any(term in value for term in RULES["high"]):
        return "high", "Potentially severe or spreading damage"
    if len(value) < 5 or not any(c.isalpha() for c in value):
        return "medium", "Insufficient detail"
    for rank in ("medium", "low"):
        if any(term in value for term in RULES[rank]):
            return rank, None
    return "unassigned", None


class Proposed(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    case_id: str
    language: Language
    priority: Rank
    advice: str | None = Field(max_length=1200)
    source_references: list[str] = Field(max_length=8)
    safety_status: Literal["supported", "requires_review"]
    requires_expert: bool
    escalation_reason: str | None = Field(max_length=256)


def validate(raw, case, hits):
    """The model may select an exact reviewed passage, never invent wording."""
    proposal = Proposed.model_validate_json(raw)
    lang = case["preferred_language"]
    if (
        proposal.case_id != f"FA-{case['case_id']}"
        or proposal.language != lang
        or not proposal.advice
        or proposal.safety_status != "supported"
        or proposal.requires_expert
        or proposal.escalation_reason
        or not hits
    ):
        raise ValueError("review")
    answer = proposal.advice
    if (
        CHEM.search(answer)
        or INJECTION.search(answer)
        or CHEM.search(normalize(case["question_text"]))
    ):
        raise ValueError("restricted")
    if proposal.source_references != [h["chunk"] for h in hits]:
        raise ValueError("citations")
    if any(h["approved_reply"] != answer for h in hits):
        raise ValueError("unsupported")
    if not re.search({"te": "[ఀ-౿]", "hi": "[ऀ-ॿ]", "en": "[A-Za-z]"}[lang], answer):
        raise ValueError("language")
    return proposal
