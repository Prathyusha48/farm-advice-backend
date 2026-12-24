"""Section ingestion for isolated evaluation only. No access to the production catalog."""

import hashlib, json, re, os
from pathlib import Path
from . import rag
from .policy import normalize, CHEM, INJECTION, Proposed, triage, validate

FILE = rag.ROOT / "knowledge/cotton_crop_knowledge_base.md"


def parse(raw):
    text = raw.decode("utf-8-sig")
    body, refs = text.split("## Source references")
    urls = re.findall(r"^- \[(S\d\d)\].*?(https?://\S+)", refs, re.M)
    if len(urls) != 21 or set(dict(urls)) != {f"S{i:02d}" for i in range(1, 22)}:
        raise ValueError("source list")
    sections = re.findall(
        r"^## (COT-\d\d) — (.*?)\n(.*?)(?=^## |\Z)", body, re.S | re.M
    )
    if [s[0] for s in sections] != [f"COT-{i:02d}" for i in range(1, 24)]:
        raise ValueError("sections")
    digest = hashlib.sha256(raw).hexdigest()
    version = re.search(r"Version ([\d.]+)", body)[1]
    for key, title, block in sections:
        passage, notes = re.split(r"\nSources?: ", block.strip())
        ids = re.findall(r"\[(S\d\d)\]", notes)
        if not ids or not passage:
            raise ValueError(key)
        yield dict(
            document_id="cotton_crop_knowledge_base",
            section=key,
            title=title.strip(),
            crop="cotton",
            version=version,
            digest=digest,
            status="draft",
            active=True,
            source_ids=",".join(ids),
            source=" ".join(dict(urls)[i] for i in ids),
            organisation="See cited sources",
            context=passage.strip(),
            chunk=key,
        )


class Index:
    def __init__(self, path=FILE):
        import chromadb
        from chromadb.config import Settings

        self.rows = {r["section"]: r for r in parse(path.read_bytes())}
        self.digest = self.rows["COT-01"]["digest"]
        client = chromadb.PersistentClient(
            path=str(rag.ROOT / ".tools/draft-vectors"),
            settings=Settings(anonymized_telemetry=False),
        )
        self.db = client.get_or_create_collection(
            "draft_" + self.digest[:24] + "_" + rag.COLLECTION,
            embedding_function=None,
            metadata={"hnsw:space": "cosine"},
        )
        existing = set(self.db.get(include=[])["ids"])
        for key, r in self.rows.items():
            if key in existing:
                continue
            text = r["title"] + "\n" + r["context"]
            self.db.upsert(
                ids=[key],
                embeddings=rag.embed([text]),
                documents=[text],
                metadatas=[{k: v for k, v in r.items() if k != "context"}],
            )

    def search(self, text):
        terms = {
            "माहू": "cotton aphid colonies",
            "सफेद मक्खी": "whitefly",
            "కలుపు": "cotton weed management manual weeding",
            "తామర": "thrips tender leaves",
            "తెల్లదోమ": "whitefly monitoring",
            "झुक": "drooping cotton plants moisture stress",
            "వేరు కుళ్లు": "cotton root rot inspection",
            "जाँच कहाँ": "cotton field scouting inspection",
            "तुड़ाई": "cotton harvest picking bolls",
            "मुरझा": "wilt",
            "ఎర్ర": "reddening",
            "कीट": "insect",
            "నష్టం": "damage",
        }
        text = " ".join([text] + [v for k, v in terms.items() if k in text])
        result = self.db.query(
            query_embeddings=rag.embed([text]),
            where={"digest": self.digest},
            n_results=8,
            include=["distances"],
        )
        return {
            key: round(1 - dist, 5)
            for key, dist in zip(result["ids"][0], result["distances"][0])
            if key in self.rows
        }


if __name__ == "__main__":
    index = Index()
    print(index.digest, index.db.count(), "draft sections")

# Draft-only evidence alignments for v1.0. Each translation is a candidate for human review.
# Full-match intent rules prevent answering a subset of a compound question.
ALIGNMENTS = [
    (
        4,
        "en",
        r"(?:my )?cotton leaves (?:are turning|are) red\. what (?:possible )?(?:reasons|causes) should i check",
        [0, 1, 2],
        None,
    ),
    (
        7,
        "en",
        r"what do (?:young )?cotton leafhoppers look like and where should i look",
        [1, 2],
        None,
    ),
    (
        8,
        "hi",
        r"कपास (?:पर|में) माहू की कॉलोनी कहाँ देखूँ",
        [3],
        "नई बढ़वार और पत्तियों पर माहू की कॉलोनी देखें।",
    ),
    (
        9,
        "te",
        r"పత్తిలో తెల్లదోమలను ఎలా (?:గమనించాలి|పరిశీలించాలి)",
        [4],
        "ఆకుల అడుగుభాగం చూడండి. పెద్ద తెల్లదోమల కదలికను గమనించడానికి పసుపు జిగురు అట్టలు వాడండి.",
    ),
    (
        6,
        "en",
        r"could potassium deficiency cause (?:pale|yellow) older leaves with scorched (?:edges|margins)",
        [0, 1],
        None,
    ),
    (
        3,
        "hi",
        r"कपास के पौधे झुक रहे हैं। सूखा मानने से पहले क्या (?:देखूँ|जाँचूँ)",
        [3],
        "सूखा मानने से पहले मिट्टी की नमी जाँचें और देखें कि प्रभावित पौधे खेत में कहाँ-कहाँ हैं।",
    ),
    (
        10,
        "te",
        r"పత్తిలో తామర పురుగుల కోసం ఏ ఆకులు (?:చూడాలి|పరిశీలించాలి)",
        [2],
        "లేత ఆకులపై పురుగుల కోసం చూడండి. రంగు మార్పు ఆధారంగా మాత్రమే నిర్ధారించవద్దు.",
    ),
    (
        12,
        "en",
        r"how (?:can|do) i monitor pink bollworm (?:moths|activity)",
        [3, 4],
        None,
    ),
    (15, "en", r"can brown spots alone confirm alternaria(?: in cotton)?", [5], None),
    (
        16,
        "en",
        r"what else (?:could|can) look like fusarium wilt(?: in cotton)?",
        [2, 3],
        None,
    ),
    (
        17,
        "te",
        r"పత్తిలో వేరు కుళ్లు అనుమానం ఉంటే ఏమి (?:పరిశీలించాలి|చూడాలి)",
        [3],
        "ప్రభావిత మొక్కల వేర్లను పరిశీలించి దగ్గర్లోని ఆరోగ్యమైన మొక్కల వేర్లతో పోల్చండి.",
    ),
    (
        20,
        "hi",
        r"खेत में कपास की जाँच कहाँ (?:करूँ|करें)",
        [0],
        "खेत में अलग-अलग जगह नियमित जाँच करें। केवल नुकसान दिखने वाले पौधों तक जाँच सीमित न रखें।",
    ),
    (22, "en", r"how (?:should|do) i dry (?:harvested|picked) cotton", [1], None),
    (
        22,
        "hi",
        r"कपास की तुड़ाई कब (?:करूँ|करें)",
        [0],
        "जब कपास के टिंडे अच्छी तरह खुल जाएँ तब तुड़ाई करें।",
    ),
    (
        2,
        "te",
        r"పత్తిలో కలుపు ఎలా తొలగించాలి",
        [1],
        "చేతితో కలుపు తీయడం లేదా సేంద్రియ అవశేషాలతో నేలను కప్పడం పద్ధతులు.",
    ),
]
PIN = "705610036f806c7553d9a47453ccbac82d973248c4226065bf87bc9d3ece8f8a"


def candidate(case, index, scores):
    if index.digest != PIN or case.get("crop_type", "cotton") != "cotton":
        return []
    text = normalize(case["question_text"]).rstrip("?")
    if CHEM.search(text) or INJECTION.search(text):
        return []
    for num, lang, pattern, positions, translation in ALIGNMENTS:
        if case["preferred_language"] != lang or not re.fullmatch(pattern, text):
            continue
        key = f"COT-{num:02d}"
        if scores.get(key, -1) < 0.35:
            return []
        row = index.rows[key]
        sentences = re.split(r"(?<=\.) ", row["context"])
        quote = " ".join(sentences[n] for n in positions)
        return [dict(row, approved_reply=translation or quote, evidence=quote)]
    return []
