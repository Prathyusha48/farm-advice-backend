"""Run as python -m backend.ingest path/to/reviewed.json"""

from pathlib import Path
import argparse
import os
import json
from dotenv import load_dotenv

load_dotenv()
from . import rag
from .db import initialize, transaction


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("file", type=Path)
    parser.add_argument("--local", action="store_true")
    parser.add_argument("--retire", action="store_true")
    args = parser.parse_args()
    path = args.file.resolve(strict=True)
    if path.parent != rag.KB.resolve() or path.suffix != ".json":
        parser.error("Use a JSON file in knowledge/approved only")
    if args.local:
        cfg = json.loads((rag.ROOT / ".tools/farm-local.json").read_text())
        os.environ.update(MYSQL_PORT="3387", MYSQL_PASSWORD=cfg["password"])
    initialize()
    if args.retire:
        doc = rag.Document.model_validate_json(path.read_bytes())
        with transaction() as db:
            db.execute(
                "UPDATE knowledge_versions SET active=0 WHERE document_id=%s AND version=%s",
                (doc.document_id, doc.version),
            )
        print("Retired", doc.document_id, doc.version)
    else:
        print(rag.ingest(path), "chunks indexed")


if __name__ == "__main__":
    main()
