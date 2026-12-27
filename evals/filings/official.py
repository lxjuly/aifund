"""Quarter figures from SEC's structured data (XBRL company facts).

These come from the company's 10-Q, tagged by the company, so they give an answer
key for the numeric fields that no language model has touched.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any, Optional

# Companies differ in which tag holds total revenue.
REVENUE_TAGS = [
    "Revenues",
    "RevenuesNetOfInterestExpense",
    "RevenueFromContractWithCustomerExcludingAssessedTax",
    "RevenueFromContractWithCustomerIncludingAssessedTax",
    "SalesRevenueNet",
    "RegulatedAndUnregulatedOperatingRevenue",  # Utilities.
]
EPS_TAGS = ["EarningsPerShareDiluted", "EarningsPerShareBasicAndDiluted"]
MAX_DAYS_TO_RELEASE = 100  # The quarter ended at most this long before the release.


def quarter_facts(facts: dict[str, Any], filed_date: str) -> dict[str, Any]:
    """Candidates for the last quarter that ended before the release."""
    gaap, filed = facts["facts"].get("us-gaap", {}), date.fromisoformat(filed_date)

    def rows(tag: str, unit: str) -> dict[str, float]:
        found: dict[str, tuple[str, float]] = {}
        for r in gaap.get(tag, {}).get("units", {}).get(unit, []):
            if "start" not in r:
                continue
            start, end = date.fromisoformat(r["start"]), date.fromisoformat(r["end"])
            if 75 <= (end - start).days <= 120 and 0 <= (filed - end).days <= MAX_DAYS_TO_RELEASE:
                # The first report is the one closest to the release; later ones may restate.
                if r["end"] not in found or r["filed"] < found[r["end"]][0]:
                    found[r["end"]] = (r["filed"], r["val"])
        return {end: value for end, (_, value) in found.items()}

    revenue = {tag: rows(tag, "USD") for tag in REVENUE_TAGS}
    eps = {tag: rows(tag, "USD/shares") for tag in EPS_TAGS}
    ends = [end for found in [*revenue.values(), *eps.values()] for end in found]
    if not ends:
        return {"period_end": None, "revenue": [], "eps": []}
    end = max(ends)
    return {
        "period_end": end,
        "revenue": [found[end] / 1e6 for found in revenue.values() if end in found],
        "eps": [found[end] for found in eps.values() if end in found],
    }


def _in_text(text: str, forms: list[str]) -> bool:
    return any(re.search(rf"(?<![\d.,]){re.escape(f)}(?![\d]|[.,]\d)", text) for f in forms)


def leads_revenue_row(value: float, text: str) -> bool:
    """Whether the value is the first number after a revenue or sales heading.

    A partial figure can equal last year's total by chance, so a value that fails
    this needs a person to look at it. Some layouts fail it for harmless reasons.
    """
    forms = {f"{value:,.0f}", f"{value:,.1f}", f"{value:,.2f}", f"{value:,.3f}", f"{value * 1000:,.0f}"}
    rows = re.finditer(r"(?:revenues?|sales)\b[^\d\n]{0,90}?([\d,]+(?:\.\d+)?)", text, re.IGNORECASE)
    return any(m[1] in forms for m in rows)


def pick(facts: dict[str, Any], text: str) -> dict[str, Optional[Any]]:
    """Official values that the release itself also states; None where unconfirmed."""
    end = facts["period_end"]
    out: dict[str, Optional[Any]] = {"period_end": None, "revenue_usd_m": None, "eps_gaap": None}
    if end is None:
        return out
    d, flat = date.fromisoformat(end), " ".join(text.split())
    names = [f"{d:%B}", f"{d:%b}.", f"{d:%b}"] + (["Sept.", "Sept"] if d.month == 9 else [])
    if re.search(rf"\b(?:{'|'.join(map(re.escape, names))})\s*{d.day}\b", flat, re.IGNORECASE):
        out["period_end"] = end
    # Largest first: a segment or partial tag is never larger than the total.
    for value in sorted(set(facts["revenue"]), reverse=True):
        if _in_text(flat, [f"{value:,.0f}", f"{value:,.1f}", f"{value:,.2f}", f"{value:,.3f}", f"{value * 1000:,.0f}"]):
            out["revenue_usd_m"] = round(value, 3)
            break
    for value in facts["eps"]:
        size = f"{abs(value):.2f}"
        if _in_text(flat, [size, size.lstrip("0")] if size.startswith("0") else [size]):
            out["eps_gaap"] = value
            break
    return out
