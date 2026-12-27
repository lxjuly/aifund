"""Fields extracted from an earnings press release.

The descriptions are the single definition used by both the model (through the
JSON schema) and the person labeling, so the two cannot drift apart.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

GuidanceDirection = Literal["raised", "maintained", "lowered", "mixed", "new", "none"]


class Extraction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    period_end: Optional[str] = Field(
        description=(
            "Last day of the fiscal quarter being reported, as YYYY-MM-DD. Not the filing date. It is "
            "often stated only above the income statement, as in 'Three Months Ended'. Null if not "
            "stated."
        )
    )
    revenue_usd_m: Optional[float] = Field(
        description=(
            "Total company revenue for that quarter only (not year to date), in millions of US "
            "dollars. Use the GAAP figure and the most precise one given, normally the income "
            "statement, not a rounded headline figure. Banks: total net revenue as reported. Null if not stated."
        )
    )
    eps_gaap: Optional[float] = Field(
        description=(
            "GAAP diluted earnings per share for that quarter, in dollars. Losses are negative. "
            "Not basic earnings per share. "
            "Use the total, not continuing operations only, when both are given. Null if not stated."
        )
    )
    eps_adjusted: Optional[float] = Field(
        description=(
            "Company-reported adjusted, core or non-GAAP diluted earnings per share for that "
            "quarter, in dollars. It may be called operating earnings per share or earnings per share "
            "excluding certain items or charges. Null if the company reports only GAAP."
        )
    )
    guidance_direction: GuidanceDirection = Field(
        description=(
            "How this release changes the company's own financial guidance, for a period it had "
            "already guided on. raised, maintained or lowered: as stated, or by comparing with the "
            "prior range when the release gives it. All financial metrics count, such as revenue, "
            "earnings, margins, cash flow and capital spending. raised: at least one metric up and "
            "none down, even if others are unchanged. lowered: at least one down and none up. mixed: "
            "some metrics up and others down. For costs and tax, go by the effect on profit: higher "
            "expected costs count as down. new: guidance is given, but nothing in the release relates "
            "any of it to earlier guidance (typical of next-quarter outlooks). none: no guidance in "
            "the release. Guidance may be called outlook, expectations or forecast. Expected dividends "
            "and share buybacks do not count as guidance."
        )
    )

    @field_validator("period_end")
    @classmethod
    def _iso_date(cls, value: Optional[str]) -> Optional[str]:
        return None if value is None else date.fromisoformat(value).isoformat()


FIELDS = list(Extraction.model_fields)
GUIDANCE_VALUES = list(GuidanceDirection.__args__)


def output_schema() -> dict[str, Any]:
    return Extraction.model_json_schema()


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def schema_sha() -> str:
    return sha256(json.dumps(output_schema(), sort_keys=True))
