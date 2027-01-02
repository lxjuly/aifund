from __future__ import annotations

import re
from typing import Optional

from .schemas import TradeIntent


_RATING_TO_ACTION = {
    "BUY": "buy",
    "OVERWEIGHT": "buy",
    "HOLD": "hold",
    "UNDERWEIGHT": "sell",
    "SELL": "sell",
}


_RATING_WORD = r"(Buy|Overweight|Hold|Underweight|Sell)\b"
# Reject option lists such as "Buy / Hold" or "Buy or Sell": they state no single rating.
_NOT_A_LIST = (
    r"(?![\s*_]*(?:/|,|\bor\b|->|\u2192)[\s*_]*(?:Buy|Overweight|Hold|Underweight|Sell)\b)"
)


class SignalParser:
    """Deterministically maps TradingAgents prose into a trade intent.

    Only explicitly stated ratings are accepted. Prose that merely mentions a
    rating word, or states conflicting ratings, raises ValueError so that no
    order is derived from a guess.
    """

    # Ordered by precedence; the first pattern with any match decides.
    _rating_patterns = [
        # A line that starts with "Rating", in any markdown dressing:
        # "**Rating**: Buy", "## 1. Rating: **Buy**", "### Rating\n**Buy**".
        re.compile(
            r"^[\W\d_]*(?:(?:final|overall|portfolio|investment|recommended)\s+)?"
            r"rating[\s*_:#|\-\u2013\u2014]*" + _RATING_WORD + _NOT_A_LIST,
            re.IGNORECASE | re.MULTILINE,
        ),
        re.compile(
            r"\brating[*_]*\s*:[\s*_]*" + _RATING_WORD + _NOT_A_LIST,
            re.IGNORECASE,
        ),
        re.compile(
            r"FINAL TRANSACTION PROPOSAL[*_]*:[\s*_]*" + _RATING_WORD + _NOT_A_LIST,
            re.IGNORECASE,
        ),
        # The whole decision is a single rating word.
        re.compile(r"\A[\s*_]*" + _RATING_WORD + r"[\s*_.]*\Z", re.IGNORECASE),
    ]

    # A "Confidence" label: at the start of a line, or after the rating on its line.
    # It ends with a separator, or is a heading with the value on the next line.
    _confidence_label = re.compile(
        r"^(?:[^\n]*\brating\b[^\n]*[^\w\n])?(?:[^\w\n]|[\d_])*"
        r"(?:(?:overall|final|decision|rating)[ \t]+)?confidence(?:[ \t]+(?:level|score))?"
        r"[ \t*_]*(?:\([^)\n]*\))?[ \t*_]*(?:[:=|\u2013\u2014](?P<inline>[^\n]*)|$)",
        re.IGNORECASE | re.MULTILINE,
    )
    _confidence_value = re.compile(
        r"[\s*_|:]*(?P<number>\d+(?:\.\d+)?|\.\d+)[ \t]*(?P<unit>%|/[ \t]*100?(?![\d.]))?(?P<rest>.*)"
    )

    def parse(
        self,
        *,
        symbol: str,
        raw_decision: str,
        time_horizon: Optional[str] = None,
        max_notional_usd: Optional[float] = None,
    ) -> TradeIntent:
        rating = self._extract_rating(raw_decision)
        action = _RATING_TO_ACTION[rating]
        confidence = self._extract_confidence(raw_decision)
        thesis_excerpt = self._extract_thesis_excerpt(raw_decision)

        return TradeIntent(
            symbol=symbol.upper(),
            action=action,
            rating=rating,
            confidence=confidence,
            thesis=raw_decision.strip(),
            thesis_excerpt=thesis_excerpt,
            time_horizon=time_horizon,
            max_notional_usd=max_notional_usd,
            raw_decision=raw_decision,
            metadata={"parser": "deterministic_v1"},
        )

    def _extract_rating(self, text: str) -> str:
        for pattern in self._rating_patterns:
            ratings = {match.group(1).upper() for match in pattern.finditer(text)}
            if len(ratings) > 1:
                raise ValueError(
                    f"Conflicting ratings in the final trade decision: {', '.join(sorted(ratings))}."
                )
            if ratings:
                return ratings.pop()
        raise ValueError("Could not extract a supported rating from the final trade decision.")

    def _extract_confidence(self, text: str) -> Optional[float]:
        """Return the number stated at the first confidence label, or None if unclear."""
        label = self._confidence_label.search(text)
        if not label:
            return None
        stated = (label.group("inline") or "").strip(" \t\r*_|")
        on_label_line = bool(stated)
        if not on_label_line:
            following = text[label.end():].strip()
            stated = following.splitlines()[0] if following else ""

        match = self._confidence_value.fullmatch(stated)
        if not match:
            return None
        number, unit = match.group("number"), match.group("unit")
        rest = match.group("rest").strip(" \t\r*_|")
        if rest:
            # Only a comment may follow the number, and only where the number cannot
            # be something else, such as the "1." of a list or the 1 in "1 of 5".
            is_clear = on_label_line and (unit or "." in number)
            if not is_clear or not re.match(r"[(,;\u2013\u2014]|-\s|\.(?:\s|$)", rest):
                return None

        value = float(number)
        if unit:
            value /= 100.0 if unit == "%" else float(unit.lstrip("/ \t"))
        # A bare number above 1 has no known scale, so it is not a confidence.
        return value if value <= 1.0 else None

    def _extract_thesis_excerpt(self, text: str) -> str:
        cleaned = " ".join(text.split())
        if not cleaned:
            return ""
        if len(cleaned) <= 280:
            return cleaned
        return cleaned[:277].rstrip() + "..."
