"""Checks on suggested labels before a person reviews them."""

from __future__ import annotations

import random
from typing import Any, Optional

from .schema import FIELDS, Extraction
from .scoring import matches
from .store import Store

# sec: SEC structured data that the release also states. release: read from the
# release by Claude, with a quote.
SOURCES = {"sec", "release"}


def squash(text: str) -> str:
    return " ".join(text.replace("\u200b", "").split())


def check_drafts(store: Store, drafts: dict[str, dict[str, Any]]) -> None:
    """Every draft must be valid, and every quote must really be in the filing."""
    docs = {d["id"]: d for d in store.iter_documents()}
    for doc_id, draft in drafts.items():
        Extraction.model_validate(draft["values"])
        if set(draft["sources"]) != set(FIELDS) or not set(draft["sources"].values()) <= SOURCES:
            raise ValueError(f"{doc_id}: bad sources")
        text = squash(docs[doc_id]["text"])
        for quotes in draft["quotes"].values():
            for quote in quotes:
                if squash(quote) not in text:
                    raise ValueError(f"{doc_id}: quote not found in the filing: {quote}")


def choose_review(
    drafts: dict[str, dict[str, Any]],
    splits: dict[str, str],
    predictions: dict[str, Optional[dict[str, Any]]],
    second_model: str,
    samples: dict[str, int],
    seed: int = 0,
) -> dict[str, dict[str, Any]]:
    """Mark which drafts a person must review, in the "review" key.

    close: the draft has a close-call note. For a number, the second model reading
    the same value settles it. disagree: the second model answered
    differently. sample: a random check among the rest, answered blind. None: not
    shown. Holdout filings are never sent to the second model, so that nothing
    about them is learned before the final test.
    """
    out, quiet = {}, {"dev": [], "holdout": []}
    for doc_id, draft in sorted(drafts.items()):
        draft = {**draft, "close": dict(draft["close"])}
        split = splits[doc_id]
        if split == "holdout" and doc_id in predictions:
            raise ValueError(f"{doc_id}: a holdout filing was sent to a model")
        if split == "dev" and doc_id not in predictions:
            raise ValueError(f"{doc_id}: no second answer. Finish the comparison first.")
        why = None
        if split == "dev":
            other = predictions[doc_id]
            for field in FIELDS:
                if other and field != "guidance_direction" and matches(field, draft["values"][field], other[field]):
                    draft["close"].pop(field, None)
                elif other is None or not matches(field, draft["values"][field], other[field]):
                    said = "gave no usable answer" if other is None else f"answered {other[field] if other[field] is not None else 'not stated'}"
                    draft["close"][field] = " ".join(filter(None, [draft["close"].get(field), f"{second_model} {said}."]))
                    why = "disagree"
        draft["review"], draft["blind"] = why or ("close" if draft["close"] else None), False
        out[doc_id] = draft
        if draft["review"] is None:
            quiet[split].append(doc_id)
    rng = random.Random(seed)
    for split, ids in quiet.items():
        for doc_id in rng.sample(ids, min(samples[split], len(ids))):
            out[doc_id].update(review="sample", blind=True)
    return out
