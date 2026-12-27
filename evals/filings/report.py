"""Write the report for a run: accuracy per field, then what changed."""

from __future__ import annotations

import json
from collections import Counter
from typing import Any, Optional

from .runner import load_meta
from .schema import FIELDS
from .scoring import compare, score
from .store import Store, read_jsonl


def _label(meta: dict[str, Any]) -> str:
    return f"{meta['prompt']} ({meta['prompt_sha256'][:8]}) on {meta['model']}@{meta['effort']}"


def _results(store: Store, run_id: str, cases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Results for the labeled cases, leaving out any produced from different text."""
    current = {c["id"]: c["text_sha256"] for c in cases}
    rows = read_jsonl(store.runs / run_id / "results.jsonl")
    return [r for r in rows if current.get(r["id"]) == r["text_sha256"]]


def build(store: Store, run_id: str, against: Optional[str]) -> str:
    meta = load_meta(store, run_id)
    split = meta["split"]
    cases = store.labeled_cases(split)
    results = _results(store, run_id, cases)
    by_id = {r["id"]: r for r in results}
    gold = {c["id"]: c["gold"] for c in cases}
    scored = score(cases, results)
    n = scored["n"]

    out = [
        f"# {_label(meta)}",
        "",
        f"Run `{run_id}`, split `{split}`, {n} of {len(cases)} labeled filings, ${meta.get('cost_usd', 0):.2f}.",
    ]
    statuses = Counter(r["status"] for r in results if r["status"] != "ok")
    if statuses:
        out.append("No usable answer, counted as incorrect: " + ", ".join(f"{k} {v}" for k, v in statuses.items()) + ".")
    if n < len(cases):
        failed = {e["id"] for e in read_jsonl(store.runs / run_id / "errors.jsonl")} - by_id.keys()
        out.append(
            f"**Incomplete:** {len(cases) - n} filings have no result ({len(failed)} API errors, the rest "
            f"not run). They are left out of the scores. Finish with `--resume {run_id}`."
        )

    bar = json.loads(store.bar_path.read_text(encoding="utf-8")) if store.bar_path.exists() else {}
    out += [
        "",
        "| Field | Accuracy | 95% range | Always-guess-most-common | Wrong | Missed | Invented | Bar |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for f in FIELDS:
        s = scored["fields"][f]
        low, high = s["interval"]
        need = bar.get(f)
        verdict = "not set" if need is None else f"{need:.0%} {'met' if s['accuracy'] >= need else 'NOT met'}"
        e = s["errors"]
        out.append(
            f"| {f} | {s['accuracy']:.1%} ({s['correct']}/{n}) | {low:.0%}-{high:.0%} | {s['baseline']:.0%} "
            f"| {e['wrong']} | {e['missed']} | {e['invented']} | {verdict} |"
        )
    out += ["", f"Every field correct: {scored['all_fields_correct']}/{n}."]

    if against:
        other = load_meta(store, against)
        if other["split"] != split:
            raise SystemExit(f"{against} ran on {other['split']}, not {split}.")
        delta = compare(score(cases, _results(store, against, cases)), scored)
        out += [
            "",
            f"## Compared with {_label(other)}",
            "",
            f"Run `{against}`, on the {delta['n']} filings both runs answered. A p-value above 0.05 means the",
            "change could easily be chance.",
            "",
            "| Field | Improved | Broke | p |",
            "|---|---|---|---|",
        ]
        for f, d in delta["fields"].items():
            out.append(f"| {f} | {len(d['improved'])} | {len(d['broke'])} | {d['p']:.2f} |")
        if other["schema_sha256"] != meta["schema_sha256"]:
            out += ["", "**The field definitions changed between these runs**, not only the prompt or model."]
    else:
        delta = None
        out += ["", "No earlier complete run on this split to compare with."]

    if split == "holdout":
        looks = len(read_jsonl(store.holdout_log))
        out += [
            "",
            f"Holdout runs so far: {looks}. Individual mistakes are hidden, so they cannot steer the prompt.",
        ]
        return "\n".join(out) + "\n"

    def line(i: str, f: str) -> str:
        r = by_id[i]
        got = r["status"] if r["prediction"] is None else r["prediction"][f]
        return f"- {i} `{f}`: label {gold[i][f]!r}, got {got!r}"

    if delta:
        for title, key in (("Broke", "broke"), ("Improved", "improved")):
            lines = [line(i, f) for f, d in delta["fields"].items() for i in d[key]]
            if lines:
                out += ["", f"### {title}", "", *lines]
    mistakes = [line(i, f) for f in FIELDS for i, o in scored["outcomes"].items() if o[f] != "correct"]
    if mistakes:
        out += ["", "## All mistakes", "", *mistakes]
    return "\n".join(out) + "\n"
