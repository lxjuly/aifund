"""Score extractions against hand labels and compare two runs."""

from __future__ import annotations

from collections import Counter
from math import comb, sqrt
from typing import Any, Optional

from .schema import FIELDS

# Outcomes: correct, wrong (both have a value), missed (we returned null),
# invented (the release has no value), no_answer (refused, cut off or invalid).


def matches(field: str, gold: Any, pred: Any) -> bool:
    if gold is None or pred is None:
        return gold is pred
    if field == "revenue_usd_m":
        return abs(gold - pred) <= max(0.5, 0.001 * abs(gold))
    if field.startswith("eps_"):
        return abs(gold - pred) < 0.005
    return gold == pred


def outcome(field: str, gold: dict[str, Any], pred: Optional[dict[str, Any]]) -> str:
    if pred is None:
        return "no_answer"
    g, p = gold[field], pred[field]
    if matches(field, g, p):
        return "correct"
    if p is None:
        return "missed"
    return "invented" if g is None else "wrong"


def wilson(k: int, n: int) -> tuple[float, float]:
    """95% interval for a proportion."""
    if n == 0:
        return (0.0, 1.0)
    z = 1.96
    p, d = k / n, 1 + z * z / n
    mid = (p + z * z / (2 * n)) / d
    half = z * sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, mid - half), min(1.0, mid + half))


def sign_test(a: int, b: int) -> float:
    """Two-sided exact p-value that a and b are equally likely."""
    n = a + b
    if n == 0:
        return 1.0
    return min(1.0, 2 * sum(comb(n, i) for i in range(min(a, b) + 1)) / 2**n)


def score(cases: list[dict[str, Any]], results: list[dict[str, Any]]) -> dict[str, Any]:
    gold = {case["id"]: case["gold"] for case in cases}
    outcomes = {
        r["id"]: {f: outcome(f, gold[r["id"]], r["prediction"]) for f in FIELDS}
        for r in results
        if r["id"] in gold
    }
    n = len(outcomes)
    fields = {}
    for f in FIELDS:
        counts = Counter(o[f] for o in outcomes.values())
        # What always giving the most common label would score.
        common = Counter(repr(gold[i][f]) for i in outcomes).most_common(1)
        fields[f] = {
            "n": n,
            "correct": counts["correct"],
            "accuracy": counts["correct"] / n if n else 0.0,
            "interval": wilson(counts["correct"], n),
            "baseline": common[0][1] / n if n else 0.0,
            "errors": {k: counts[k] for k in ("wrong", "missed", "invented", "no_answer")},
        }
    perfect = sum(all(v == "correct" for v in o.values()) for o in outcomes.values())
    return {"n": n, "fields": fields, "all_fields_correct": perfect, "outcomes": outcomes}


def compare(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    """Changes per field on the cases both runs answered."""
    shared = sorted(old["outcomes"].keys() & new["outcomes"].keys())
    fields = {}
    for f in FIELDS:
        was = {i: old["outcomes"][i][f] == "correct" for i in shared}
        now = {i: new["outcomes"][i][f] == "correct" for i in shared}
        improved = [i for i in shared if now[i] and not was[i]]
        broke = [i for i in shared if was[i] and not now[i]]
        fields[f] = {"improved": improved, "broke": broke, "p": sign_test(len(improved), len(broke))}
    return {"n": len(shared), "fields": fields}
