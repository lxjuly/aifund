"""Files on disk: collected documents, hand labels and run logs."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Iterator

from .schema import Extraction, sha256

DEFAULT_ROOT = Path(__file__).parent / "data"
HOLDOUT_PERCENT = 30


def split_for(ticker: str) -> str:
    """Split by company, so holdout never shares a release format with dev."""
    return "holdout" if int(sha256(ticker.upper())[:8], 16) % 100 < HOLDOUT_PERCENT else "dev"


def write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def append_jsonl(path: Path, row: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, sort_keys=True) + "\n")


class Store:
    def __init__(self, root: Path = DEFAULT_ROOT):
        self.root = Path(root)
        self.documents = self.root / "documents"
        self.labels_path = self.root / "labels.json"
        self.drafts_path = self.root / "drafts.json"
        self.runs = self.root / "runs"
        self.holdout_log = self.root / "holdout_log.jsonl"
        self.bar_path = self.root / "bar.json"

    def save_document(self, doc: dict[str, Any]) -> None:
        doc = {**doc, "text_sha256": sha256(doc["text"]), "split": split_for(doc["ticker"])}
        write_atomic(self.documents / f"{doc['id']}.json", json.dumps(doc, indent=1))

    def iter_documents(self) -> Iterator[dict[str, Any]]:
        docs = [json.loads(p.read_text(encoding="utf-8")) for p in self.documents.glob("*.json")]
        # Stable shuffle: partial labeling still covers a mix of companies.
        yield from sorted(docs, key=lambda d: sha256(d["id"]))

    def labels(self) -> dict[str, dict[str, Any]]:
        return json.loads(self.labels_path.read_text(encoding="utf-8")) if self.labels_path.exists() else {}

    def drafts(self) -> dict[str, dict[str, Any]]:
        """Suggested labels waiting for a person to review. Never used for scoring."""
        return json.loads(self.drafts_path.read_text(encoding="utf-8")) if self.drafts_path.exists() else {}

    def save_label(self, doc: dict[str, Any], status: str, values: dict[str, Any] | None, note: str, at: str, **extra: Any) -> None:
        if status not in {"ok", "unsure", "skip"}:
            raise ValueError(f"Unknown label status: {status}")
        if status == "ok":
            values = Extraction.model_validate(values).model_dump()
        labels = self.labels()
        labels[doc["id"]] = {
            "status": status,
            "values": values if status == "ok" else None,
            "note": note,
            "text_sha256": doc["text_sha256"],
            "labeled_at": at,
            # Where each value came from, and the guidance answer given before seeing a suggestion.
            **{k: v for k, v in extra.items() if v is not None},
        }
        write_atomic(self.labels_path, json.dumps(labels, indent=1, sort_keys=True) + "\n")

    def labeled_cases(self, split: str) -> list[dict[str, Any]]:
        """Documents with a usable label. A label for different text is an error."""
        labels = self.labels()
        cases = []
        for doc in self.iter_documents():
            label = labels.get(doc["id"])
            if doc["split"] != split or not label or label["status"] != "ok":
                continue
            if label["text_sha256"] != doc["text_sha256"]:
                raise ValueError(f"{doc['id']}: the document changed after it was labeled. Relabel it.")
            cases.append({**doc, "gold": label["values"]})
        return cases
