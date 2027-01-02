import json
import math
import sys
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from aifund.backtest import Settings, run
from aifund.cli import main
from aifund.evaluation import HOLDOUT_START, HoldoutUsed, check_holdout, evaluate, render, runs, save, saved_runs
from aifund.evaluation import signals
from aifund.evaluation.metrics import performance, sharpe_ranges, trading, yearly_returns
from aifund.strategies import FixedWeights, RandomPicks, ScoreStrategy, momentum
from aifund.universe import BENCHMARK, SECTOR_ETFS
from llm_trading import get_data
from llm_trading.bulk import BulkReader

sys.path.insert(0, str(Path(__file__).parent))
from market import SYMBOLS, land_all, random_walks, weekdays  # noqa: E402

DAYS = weekdays(date(2022, 1, 3), 560)
STOCKS = SYMBOLS[:3]
INDEX = SYMBOLS[3]
NOW = datetime(2027, 1, 2, 3, 4, 5, tzinfo=UTC)


def settings(**kwargs):
    return Settings(**{"start": DAYS[0], "end": DAYS[-1], "max_participation": 1e9, **kwargs})


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    data_dir = tmp_path_factory.mktemp("store")
    land_all(data_dir, random_walks(DAYS))
    return data_dir


@pytest.fixture(scope="module")
def evaluation(store):
    return evaluate(momentum(1), STOCKS, settings(), benchmark=INDEX, random_runs=5, data_dir=store)


def curve(values, start=date(2023, 1, 2), step=1):
    return pd.Series(values, index=[start + timedelta(i * step) for i in range(len(values))], dtype=float)


# Numbers

def test_performance_by_hand():
    numbers = performance(curve([100, 110, 99, 121]))
    returns = [0.1, -0.1, 121 / 99 - 1]
    mean = sum(returns) / 3
    spread = math.sqrt(sum((r - mean) ** 2 for r in returns) / 2)
    assert numbers["annual_return"] == pytest.approx(1.21 ** (365.25 / 3) - 1)
    assert numbers["volatility"] == pytest.approx(spread * math.sqrt(252))
    assert numbers["sharpe"] == pytest.approx(mean / spread * math.sqrt(252))
    assert numbers["sortino"] == pytest.approx(mean / math.sqrt(0.01 / 3) * math.sqrt(252))
    assert numbers["max_drawdown"] == pytest.approx(-0.1)


def test_a_flat_curve_has_no_ratio():
    numbers = performance(curve([100.0] * 5))
    assert numbers["annual_return"] == 0 and math.isnan(numbers["sharpe"]) and math.isnan(numbers["sortino"])


def test_yearly_returns_multiply_to_the_total():
    equity = curve(np.exp(np.random.default_rng(1).normal(0, 0.02, 900).cumsum()), date(2021, 6, 1))
    years = yearly_returns(equity)
    assert list(years.index) == [2021, 2022, 2023]
    assert (1 + years).prod() == pytest.approx(equity.iloc[-1] / equity.iloc[0])


def test_turnover_costs_and_time_invested(store):
    result = run(FixedWeights("half", {"AAA": 0.5}), ["AAA"], settings(end=DAYS[40], slippage_bps=10), data_dir=store)
    numbers = trading(result)
    traded = sum(f.qty * f.price for f in result.fills)
    years = (DAYS[40] - DAYS[0]).days / 365.25
    assert numbers["turnover"] == pytest.approx(traded / 2 / result.equity["equity"].mean() / years)
    assert numbers["costs"] == result.costs > 0
    # Bought on day 21 of 41.
    assert 0.2 < numbers["invested"] < 0.3


def test_ranges_hold_the_true_value_and_compare_like_with_like():
    rng = np.random.default_rng(2)
    market = rng.normal(0.0006, 0.01, 2000)
    a = curve(np.cumprod(1 + market))
    better = curve(np.cumprod(1 + market + 0.0005))
    ranges = sharpe_ranges(a, a)
    low, high = ranges["sharpe"]
    assert low < performance(a)["sharpe"] < high and high - low > 0.8
    assert ranges["difference"] == (0, 0)
    # The same days with a little more each day: uncertain alone, certain in comparison.
    assert sharpe_ranges(better, a)["difference"][0] > 0
    assert sharpe_ranges(better, a) == sharpe_ranges(better, a)


# Signals

class Known:
    """Scores that are a given function of (day, symbol)."""

    def __init__(self, score):
        self.score = score

    def scores(self, ctx):
        return pd.Series({s: self.score(ctx.as_of.date(), s) for s in ctx.universe})


def later_return(store, day, symbol, horizon):
    """From the next open, in adjusted prices."""
    bars = get_data(symbol, DAYS[-1], "assumed", store).to_pylist()
    i = next(i for i, b in enumerate(bars) if b["date"] == day)
    return bars[i + horizon]["adj_close"] / bars[i + 1]["adj_open"] - 1


def test_returns_start_at_the_next_open(store):
    reader = BulkReader(SYMBOLS, "assumed", store)
    table = signals.scores_and_returns(Known(lambda d, s: 1.0), SYMBOLS, [DAYS[100], DAYS[-30]], DAYS[-1], reader)
    for symbol in SYMBOLS:
        for horizon in signals.HORIZONS:
            assert table.loc[(DAYS[100], symbol), horizon] == pytest.approx(later_return(store, DAYS[100], symbol, horizon))
        # 21 days fit before the end, 63 do not.
        assert table.loc[(DAYS[-30], symbol)].isna().tolist() == [False, False, True, True]


@pytest.mark.parametrize("sign", [1, -1])
def test_perfect_scores_are_recognised(store, sign):
    reader = BulkReader(SYMBOLS, "assumed", store)
    strategy = Known(lambda day, symbol: sign * later_return(store, day, symbol, 21))
    table = signals.scores_and_returns(strategy, SYMBOLS, DAYS[50:400:60], DAYS[-1], reader)
    assert signals.rank_correlation(table, 21)["mean"] == pytest.approx(sign)
    groups = signals.group_returns(table)
    assert list(groups.index) == list(signals.GROUPS)
    assert groups.is_monotonic_increasing if sign > 0 else groups.is_monotonic_decreasing


def test_overlapping_returns_count_for_less():
    rng = np.random.default_rng(3)
    days = weekdays(date(2020, 1, 1), 1050)[::21]
    index = pd.MultiIndex.from_product([days, list("ABCDE")], names=["day", "symbol"])
    later = rng.normal(size=len(index))
    table = pd.DataFrame({"score": rng.normal(size=len(index)), 21: later, 63: later}, index=index)
    short, long = (signals.rank_correlation(table, h) for h in (21, 63))
    assert short["mean"] == long["mean"] and long["error"] == pytest.approx(short["error"] * math.sqrt(3), rel=0.01)


# The whole evaluation

def test_everyone_is_measured_over_the_same_days(evaluation):
    first = evaluation.first_decision
    assert first == next(d for d, t in evaluation.result.targets.items() if t is not None)
    assert list(evaluation.runs) == ["momentum_12_1_top1", "equal_weight", INDEX]
    for result in evaluation.runs.values():
        assert result.equity.index[0] == first and result.equity.index[-1] == DAYS[-1]
        assert result.equity["holdings"].iloc[1] > 0  # invested the next morning


def test_the_cost_table_reruns_each_strategy_at_each_cost(evaluation, store):
    table = evaluation.slippage
    assert list(table.index) == [0, 5, 10, 20]
    # The run itself used 5 bps.
    for name in table:
        assert table.loc[5, name] == evaluation.metrics[name]["annual_return"]
    chosen = replace(evaluation.result.settings, slippage_bps=20.0)
    costly = run(evaluation.strategy, STOCKS, chosen, data_dir=store).equity["equity"]
    assert table.loc[20, evaluation.strategy.name] == performance(costly)["annual_return"] != table.loc[5, evaluation.strategy.name]


def test_no_part_of_an_evaluation_uses_later_data(store, tmp_path):
    """Everything after the end is different in the second store. The report may not be."""
    end = DAYS[450]
    market = random_walks(DAYS)
    for bars in market.values():
        for b in bars[451:]:
            b.update(open=7.0, high=900.0, low=1.0, close=444.0, splitFactor=3, divCash=2.0)
    land_all(tmp_path, market)
    real, wrecked = (
        render(evaluate(momentum(1), STOCKS, settings(end=end), benchmark=INDEX, random_runs=3, data_dir=d),
               holdout=False, earlier_runs=0)
        for d in (store, tmp_path)
    )
    assert real == wrecked


def test_random_picks_earn_nothing_extra(tmp_path):
    """Averaged over many seeds they earn what an equal weighting earns, minus costs."""
    symbols = ["S%d" % i for i in range(8)]
    days = weekdays(date(2022, 1, 3), 380)
    land_all(tmp_path, random_walks(days, seed=8, symbols=symbols))
    reader = BulkReader(symbols, "assumed", tmp_path)

    def daily(strategy, bps):
        chosen = Settings(days[0], days[-1], schedule="weekly", slippage_bps=bps, min_trade=0, max_participation=1e9)
        result = run(strategy, symbols, chosen, reader=reader, data_dir=tmp_path)
        return result.equity["equity"].pct_change().mean() * 252, trading(result)["turnover"]

    equal, _ = daily(FixedWeights("equal", {s: 1 / 8 for s in symbols}), 0)
    free = np.array([daily(RandomPicks(3, seed), 0)[0] for seed in range(60)])
    error = free.std(ddof=1) / math.sqrt(len(free))
    assert abs(free.mean() - equal) < 3 * error
    assert free.std() > 0.02, "the picks hardly differ, so this proves little"

    costly = [daily(RandomPicks(3, seed), 20) for seed in range(20)]
    paid = free[:20].mean() - np.mean([c[0] for c in costly])
    # Turnover counts one side; slippage is paid on both.
    assert paid == pytest.approx(np.mean([c[1] for c in costly]) * 2 * 0.0020, rel=0.1)


def test_random_picks_can_be_repeated(store):
    picks = [
        [t.weights for t in run(RandomPicks(2, seed), SYMBOLS, settings(), data_dir=store).targets.values()]
        for seed in (1, 1, 2)
    ]
    assert picks[0] == picks[1] != picks[2]


def test_a_strategy_that_never_decides_is_an_error(store):
    with pytest.raises(LookupError, match="made no decision"):
        evaluate(momentum(1), STOCKS, settings(end=DAYS[100]), benchmark=INDEX, data_dir=store)


def test_a_strategy_without_scores_gets_a_shorter_report(store):
    evaluation = evaluate(FixedWeights("only_a", {"AAA": 1.0}), STOCKS, settings(), benchmark=INDEX, data_dir=store)
    text = render(evaluation, holdout=False, earlier_runs=0)
    assert "only_a" in text and "Against luck" not in text and "Does the score" not in text


def test_the_report_states_what_matters(evaluation):
    text = render(evaluation, holdout=True, earlier_runs=7)
    for part in ("95% range", "Against luck", "Earlier tries on record:** 7.", "20 bps", "Holdout run", "2023", "is assumed to have been"):
        assert part in text
    assert "nan" not in text


# Records

def test_a_saved_run_can_be_understood_and_repeated(evaluation, store, tmp_path):
    saved = save(evaluation, holdout=False, runs_dir=tmp_path, now=NOW)
    assert saved.id == "20270102T030405000000Z_momentum_12_1_top1"
    assert {f.name for f in saved.folder.iterdir()} == {
        "run.json", "metrics.json", "decisions.json", "equity.csv", "orders.csv", "fills.csv", "events.csv", "report.md"}

    (found,) = saved_runs(tmp_path)
    record = found.record
    assert record == saved.record and record["data_mode"] == "assumed"
    assert record["data_retrieved_at"].startswith("2030-01-01") and len(record["code"]["commit"]) == 40
    assert record["settings"]["risk"] == {"name": "research", "max_order_usd": None, "max_position": 1.0,
                                          "max_exposure": 1.0, "block_pattern_day_trader": True}

    # Build the same run from the record alone.
    dates = {k: date.fromisoformat(record["settings"][k]) for k in ("start", "end")}
    numbers = {k: v for k, v in record["settings"].items() if k not in ("start", "end", "risk")}
    again = run(ScoreStrategy(**record["strategy"]["settings"]), record["universe"], Settings(**dates, **numbers), data_dir=store)
    written = pd.read_csv(saved.folder / "equity.csv")["momentum_12_1_top1_equity"]
    assert again.equity["equity"].tolist() == pytest.approx(written.tolist(), rel=1e-12)
    decisions = json.loads((saved.folder / "decisions.json").read_text())
    assert decisions[evaluation.first_decision.isoformat()]["weights"]


def test_a_record_is_never_overwritten_or_half_written(evaluation, tmp_path, monkeypatch):
    saved = save(evaluation, holdout=False, runs_dir=tmp_path, now=NOW)
    before = {f.name: f.read_bytes() for f in saved.folder.iterdir()}
    with pytest.raises(OSError):
        save(evaluation, holdout=False, runs_dir=tmp_path, now=NOW)
    assert {f.name: f.read_bytes() for f in saved.folder.iterdir()} == before

    monkeypatch.setattr(runs, "render", lambda *a, **k: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        save(evaluation, holdout=False, runs_dir=tmp_path)
    assert [f.name for f in tmp_path.iterdir()] == [saved.id]


def test_reports_count_the_earlier_tries(evaluation, tmp_path):
    texts = [(save(evaluation, holdout=False, runs_dir=tmp_path).folder / "report.md").read_text() for _ in range(3)]
    assert ["on record:** %d." % i in text for i, text in enumerate(texts)] == [True] * 3


def test_the_holdout_can_be_seen_once(evaluation, tmp_path):
    strategy, before = evaluation.strategy, HOLDOUT_START - timedelta(1)
    check_holdout(strategy, before, False, tmp_path)
    with pytest.raises(HoldoutUsed, match="held back"):
        check_holdout(strategy, HOLDOUT_START, False, tmp_path)
    with pytest.raises(ValueError, match="must end on or after"):
        check_holdout(strategy, before, True, tmp_path)

    save(evaluation, holdout=False, runs_dir=tmp_path)
    check_holdout(strategy, HOLDOUT_START, True, tmp_path)  # An ordinary run does not use it up.
    save(evaluation, holdout=True, runs_dir=tmp_path)
    with pytest.raises(HoldoutUsed, match="already had its one look"):
        check_holdout(strategy, HOLDOUT_START, True, tmp_path)
    check_holdout(momentum(2), HOLDOUT_START, True, tmp_path)


def test_command_line(tmp_path, capsys):
    # Runs into 2025, so that both sides of the holdout border have data.
    days = weekdays(date(2023, 6, 1), 480)
    land_all(tmp_path, random_walks(days, symbols=(*SECTOR_ETFS, BENCHMARK)))
    common = ["--data-dir", str(tmp_path)]
    test = [*common, "backtest", "momentum", "--random", "2"]

    main([*common, "runs"])
    assert "No saved backtests" in capsys.readouterr().out
    main(test)
    out = capsys.readouterr().out
    assert "# momentum_12_1_top3" in out and "to 2024-12-31" in out
    with pytest.raises(SystemExit):
        main([*test, "--end", "2025-02-28"])
    assert "held back" in capsys.readouterr().err
    main([*test, "--holdout", "--end", "2025-03-31"])
    assert "2024-12-31 to 2025-03-31" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        main([*test, "--holdout", "--end", "2025-03-31"])
    assert "already had" in capsys.readouterr().err
    main([*common, "runs"])
    listed = capsys.readouterr().out.splitlines()
    assert len(listed) == 2 and listed[1].endswith("holdout") and not listed[0].endswith("holdout")
