"""Named sets of limits. Every result records which one was used."""

import math
from dataclasses import dataclass

from tradingagents.execution.risk_policy import RiskPolicyConfig


@dataclass(frozen=True)
class RiskProfile:
    name: str
    max_order_usd: float  # per order, sells included
    max_position: float  # share of equity in one symbol
    max_exposure: float  # share of equity in all symbols together
    block_pattern_day_trader: bool = True

    def __post_init__(self):
        if not self.max_order_usd > 0:
            raise ValueError("max_order_usd must be positive")
        for limit in (self.max_position, self.max_exposure):
            if not 0 < limit <= 1:  # Above 1 would be leverage.
                raise ValueError("max_position and max_exposure must be above 0 and at most 1")


# Only the rules that always hold: long only, no leverage.
RESEARCH = RiskProfile("research", max_order_usd=math.inf, max_position=1.0, max_exposure=1.0)

# The same limits as the LLM runner.
_limits = RiskPolicyConfig()
PAPER = RiskProfile(
    "paper",
    max_order_usd=_limits.max_notional_per_trade_usd,
    max_position=_limits.max_portfolio_allocation_pct,
    max_exposure=_limits.max_total_exposure_pct,
)
