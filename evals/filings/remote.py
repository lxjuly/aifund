"""Label or review drafts from another device: build a hosted page, then import what it saved."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .drafts import check_drafts
from .schema import GUIDANCE_VALUES, Extraction
from .store import Store

TEMPLATE = Path(__file__).with_name("remote_label.html")


def build_page(store: Store) -> str:
    """The page links to SEC for the filing text.

    Filings with a draft show its values and quotes for review. Other filings show
    an empty form. A blind draft hides its guidance suggestion until the person answers.
    """
    drafts = store.drafts()
    check_drafts(store, drafts)
    data = {
        "docs": [
            {"id": d["id"], "ticker": d["ticker"], "filed": d["filed_date"], "url": d["url"], "sha": d["text_sha256"],
             "draft": drafts.get(d["id"])}
            for d in store.iter_documents()
        ],
        "fields": {
            name: {"help": field.description, "options": GUIDANCE_VALUES if name == "guidance_direction" else None}
            for name, field in Extraction.model_fields.items()
        },
    }
    return TEMPLATE.read_text(encoding="utf-8").replace("__DATA__", json.dumps(data).replace("<", "\\u003c"))


def import_labels(store: Store, rows: list[dict[str, Any]]) -> dict[str, int]:
    """Save rows of {id, data}. A label that is newer here is kept."""
    docs = {d["id"]: d for d in store.iter_documents()}
    counts = {"imported": 0, "unchanged": 0, "rejected": 0}
    for row in rows:
        doc, data = docs.get(row["id"]), row["data"]
        have = store.labels().get(row["id"])
        if have and have["labeled_at"] >= data["saved_at"]:
            counts["unchanged"] += 1
            continue
        try:
            if doc is None or doc["text_sha256"] != data["text_sha256"]:
                raise ValueError("no matching document")
            store.save_label(doc, data["status"], data["values"], data["note"], data["saved_at"],
                             **{k: data.get(k) for k in ("sources", "guidance_suggested", "guidance_blind")})
            counts["imported"] += 1
        except ValueError as exc:
            print(f"{row['id']}: not imported: {exc}")
            counts["rejected"] += 1
    return counts
