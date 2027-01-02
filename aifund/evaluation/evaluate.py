"""Run a strategy next to its references and collect everything the report needs."""

from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from aifund.backtest import Result, Settings, run
from aifund.strategies import FixedWeights, RandomPicks, ScoreStrategy, Strategy
from aifund.universe import BENCHMARK
from llm_trading.bulk import BulkReader

from . import signals
from .metrics import performance, sharpe_ranges, trading, yearly_returns

SLIPPAGES = (0.0, 5.0, 10.0, 20.0)
EQUAL = "equal_weight"


@dataclass
class Evaluation:
    strategy: Strategy
    data_retrieved_at: datetime
    first_decision: date  # every number is measured from here
    runs: dict[str, Result]  # the strategy itself, equal weight and the benchmark
    metrics: dict[str, dict[str, float]]
    ranges: dict[str, tuple[float, float]]
    years: pd.DataFrame
    slippage: pd.DataFrame  # annual return, one row per slippage
    random: list[float]  # annual returns of random picks without costs
    rank_correlation: dict[int, dict[str, float]] | None
    groups: pd.Series | None

    @property
    def result(self) -> Result:
        return self.runs[self.strategy.name]


def evaluate(
    strategy: Strategy,
    universe: Iterable[str],
    settings: Settings,
    *,
    benchmark: str = BENCHMARK,
    random_runs: int = 100,
    data_dir: Path | None = None,
) -> Evaluation:
    universe = tuple(universe)
    reader = BulkReader([*universe, benchmark], "assumed", data_dir)

    # While a strategy waits for enough history it sits in cash. Start all of them on
    # its first decision, so that nobody is compared over a different period.
    trial = run(strategy, universe, settings, reader=reader, data_dir=data_dir)
    first = next((day for day, targets in trial.targets.items() if targets is not None), None)
    if first is None:
        raise LookupError(f"{strategy.name} made no decision between {settings.start} and {settings.end}")
    settings = replace(settings, start=first)

    def simulate(who: Strategy, slippage: float | None = None) -> Result:
        symbols = (benchmark,) if who is hold_benchmark else universe
        chosen = settings if slippage is None else replace(settings, slippage_bps=slippage)
        return run(who, symbols, chosen, reader=reader, data_dir=data_dir)

    hold_benchmark = FixedWeights(benchmark, {benchmark: 1.0})
    equal = FixedWeights(EQUAL, {s: 1 / len(universe) for s in universe})
    everyone = (strategy, equal, hold_benchmark)
    runs = {s.name: simulate(s) for s in everyone}
    curves = {name: r.equity["equity"] for name, r in runs.items()}

    scored = isinstance(strategy, ScoreStrategy)
    table = None
    if scored:
        days = [day for day, targets in runs[strategy.name].targets.items() if targets is not None]
        table = signals.scores_and_returns(strategy, universe, days, settings.end, reader)

    return Evaluation(
        strategy=strategy,
        data_retrieved_at=reader.retrieved_at,
        first_decision=first,
        runs=runs,
        metrics={name: {**performance(curves[name]), **trading(r)} for name, r in runs.items()},
        ranges=sharpe_ranges(curves[strategy.name], curves[benchmark]),
        years=pd.DataFrame({name: yearly_returns(c) for name, c in curves.items()}),
        slippage=pd.DataFrame(
            {s.name: {bps: _annual(simulate(s, bps)) for bps in SLIPPAGES} for s in everyone}
        ),
        random=[_annual(simulate(RandomPicks(strategy.hold, seed), 0.0)) for seed in range(random_runs)] if scored else [],
        rank_correlation={h: signals.rank_correlation(table, h) for h in signals.HORIZONS} if scored else None,
        groups=signals.group_returns(table) if scored else None,
    )


def beaten(evaluation: Evaluation) -> float:
    """The share of random pickers the strategy beat, both without costs."""
    own = evaluation.slippage.loc[0.0, evaluation.strategy.name]
    return float(np.mean([own > other for other in evaluation.random]))


def _annual(result: Result) -> float:
    return performance(result.equity["equity"])["annual_return"]
