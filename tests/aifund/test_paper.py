import json
import random
import sys
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

import pytest

from aifund.backtest import Settings, run
from aifund import cli
from aifund.calendar import is_session, last_published, opening
from aifund.cli import main
from aifund.paper import AccountError, StalePrices, run_day
from aifund.paper import daily
from aifund.paper.account import locked
from aifund.risk import PAPER, RESEARCH
from aifund.strategies import FixedWeights, Targets, momentum
from aifund.universe import SECTOR_ETFS
from llm_trading import checks
from llm_trading.bulk import BulkReader
from llm_trading.landing import land
from llm_trading.read import NEW_YORK
from tradingagents.execution.kill_switch import KillSwitch

sys.path.insert(0, str(Path(__file__).parent))
from market import SYMBOLS, bar, land_all, random_walks, weekdays  # noqa: E402

DAYS = [d for d in weekdays(date(2022, 1, 3), 420) if is_session(d)]
SETTINGS = Settings(date.min, date.max, cash=10_000.0, risk=RESEARCH, max_participation=1e9)


def evening(day, at=time(21)):
    return datetime.combine(day, at, NEW_YORK)


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    data_dir = tmp_path_factory.mktemp("store")
    land_all(data_dir, random_walks(DAYS))
    return data_dir


@pytest.fixture(scope="module")
def reader(store):
    return BulkReader(SYMBOLS, "assumed", store)


@pytest.fixture
def paper(tmp_path, store, reader):
    """Runs one evening for an account in a temporary folder."""
    def paper(now, strategy=FixedWeights("mix", {"AAA": 0.5, "BBB": 0.3}), settings=SETTINGS, **kwargs):
        now = now if isinstance(now, datetime) else evening(now)
        return run_day(tmp_path / "account", strategy, SYMBOLS, settings, now=now, **{
            "reader": reader, "data_dir": store, "kill_switch": KillSwitch(tmp_path / "STOP"), **kwargs})
    paper.file = tmp_path / "account" / "account.json"
    paper.switch = KillSwitch(tmp_path / "STOP")
    return paper


def month_ends(days=DAYS):
    return [a for a, b in zip(days, days[1:]) if a.month != b.month]


# The same as the backtest

@pytest.mark.parametrize("strategy, settings, count", [
    (momentum(2), SETTINGS, 70),
    (momentum(2), replace(SETTINGS, schedule="weekly", risk=PAPER, cash=1000.0), 35),
    (FixedWeights("mix", {"AAA": 0.5, "CCC": 0.5}),
     replace(SETTINGS, schedule="daily", min_trade=0, commission_per_share=0.01), 35),
])
def test_replaying_past_days_gives_the_backtest(paper, store, strategy, settings, count):
    """Every evening, twice, through a file on disk: the same orders, fills and equity."""
    days = DAYS[255:255 + count]
    backtest = run(strategy, SYMBOLS, replace(settings, start=days[0], end=days[-1]), data_dir=store)
    for day in days:
        paper(day, strategy, settings)
        last = paper(evening(day, time(23)), strategy, settings)
    assert last.broker.fills == backtest.fills and len(backtest.fills) >= 5
    assert last.broker.events == backtest.events and backtest.events
    # The backtest asks nothing on its final day.
    orders = [o for o in last.broker.orders if not o.client_order_id.startswith(days[-1].isoformat())]
    assert orders == backtest.orders
    saved = json.loads(paper.file.read_text())["equity"]
    assert [row["equity"] for row in saved] == backtest.equity["equity"].tolist()
    assert [row["date"] for row in saved] == [d.isoformat() for d in days]


# Running more than once, or not often enough

def test_running_again_changes_nothing(paper):
    end = month_ends()[3]
    first = paper(end)
    assert [o.symbol for o in first.orders] == ["AAA", "BBB"]
    before = paper.file.read_bytes()
    for now in (evening(end, time(22)), evening(end + timedelta(1), time(8))):
        again = paper(now)
        assert again.orders == [] and again.days == 0
        assert paper.file.read_bytes() == before
    filled = paper(DAYS[DAYS.index(end) + 1])
    assert len(filled.fills) == 2 and len(filled.broker.orders) == 2


def test_a_run_that_crashes_has_done_nothing(paper, monkeypatch):
    end = month_ends()[3]
    paper(DAYS[DAYS.index(end) - 1])
    before = paper.file.read_bytes()
    with monkeypatch.context() as patch:
        patch.setattr(daily, "save", lambda *a: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            paper(end)
    assert paper.file.read_bytes() == before
    assert len(paper(end).orders) == 2
    assert len(paper(DAYS[DAYS.index(end) + 1]).fills) == 2


def test_missed_days_are_caught_up_but_never_traded_in_hindsight(paper):
    first, second = month_ends()[3:5]
    paper(first)
    # Away for five weeks, past the next decision. Back around noon, with the market open.
    back = DAYS[DAYS.index(second) + 3]
    noon = evening(back, time(12))
    outcome = paper(noon)
    assert outcome.day == DAYS[DAYS.index(back) - 1] and outcome.days > 20
    assert {f.day for f in outcome.fills} == {DAYS[DAYS.index(first) + 1]}  # placed in time, before leaving
    assert outcome.orders == [] and "already opened" in outcome.note

    # That evening the missed decision is made, for the next morning.
    outcome = paper(back, FixedWeights("mix", {"AAA": 0.5, "BBB": 0.3}))
    assert f"missed decision of {second}" in outcome.note and outcome.orders
    assert all(o.client_order_id.startswith(back.isoformat()) for o in outcome.orders)
    filled = paper(DAYS[DAYS.index(back) + 1])
    assert {f.day for f in filled.fills} == {DAYS[DAYS.index(back) + 1]}


@pytest.mark.parametrize("seed", range(3))
def test_every_order_is_placed_before_the_open_it_fills_at(paper, seed):
    """Runs at random moments, sometimes days apart."""
    rng = random.Random(seed)
    now, outcome = evening(DAYS[30], time(0)), None
    settings = replace(SETTINGS, schedule="weekly", min_trade=0)
    while now.date() < DAYS[110]:
        now += timedelta(hours=rng.choice([1, 5, 14, 30, 100]))
        outcome = paper(now, settings=settings)
    made = {d["day"]: datetime.fromisoformat(d["made_at"]) for d in json.loads(paper.file.read_text())["decisions"]}
    assert len(outcome.broker.fills) > 10
    for fill in outcome.broker.fills:
        assert made[fill.client_order_id.split(":")[0]] < opening(fill.day)


def test_an_account_opened_mid_month_waits_for_the_month_end(paper):
    end = month_ends()[3]
    outcome = paper(DAYS[DAYS.index(end) - 5])
    assert outcome.opened and outcome.orders == [] and str(end) in outcome.note


# Reasons to stop

def test_stale_prices_stop_the_run(tmp_path):
    market = {s: [bar(d, 10.0) for d in DAYS[:30]] for s in SYMBOLS}
    market["DDD"] = market["DDD"][:-1]
    land_all(tmp_path, market)
    reader = BulkReader(SYMBOLS, "assumed", tmp_path)

    def attempt(day):
        return run_day(tmp_path / "account", FixedWeights("a", {"AAA": 1.0}), SYMBOLS, SETTINGS, now=evening(day),
                       reader=reader, data_dir=tmp_path, kill_switch=KillSwitch(tmp_path / "STOP"))

    with pytest.raises(StalePrices, match=rf"DDD \({DAYS[28]}\)$"):
        attempt(DAYS[29])
    assert not (tmp_path / "account").exists()
    assert attempt(DAYS[28]).opened
    with pytest.raises(StalePrices, match="AAA"):
        attempt(DAYS[30])


def test_the_kill_switch_postpones_the_decision(paper):
    end = month_ends()[3]
    paper.switch.stop("checking something")
    outcome = paper(end)
    assert outcome.orders == [] and "checking something" in outcome.note
    paper.switch.resume()
    assert len(paper(end).orders) == 2


def test_no_decision_is_recorded_as_such(paper):
    class Keep:
        name = "keep"

        def __repr__(self):
            return "Keep()"

        def decide(self, ctx):
            return None

    end = month_ends()[3]
    assert "keep the current holdings" in paper(end, Keep()).note
    (decision,) = json.loads(paper.file.read_text())["decisions"]
    assert decision["weights"] is None and decision["day"] == end.isoformat()


def test_the_strategy_sees_what_is_known_now(paper):
    class Look:
        name = "look"
        seen = []

        def __repr__(self):
            return "Look()"

        def decide(self, ctx):
            self.seen.append((ctx.as_of, ctx.bars().index.get_level_values("date").max().date()))
            return Targets({})

    end = month_ends()[3]
    paper(end, Look())
    assert Look.seen == [(evening(end), end)]


def test_an_account_keeps_its_strategy_and_settings(paper):
    paper(DAYS[50], momentum(2))
    for other in (dict(strategy=replace(momentum(2), feature="other")),
                  dict(settings=replace(SETTINGS, slippage_bps=0)), dict(settings=replace(SETTINGS, risk=PAPER))):
        with pytest.raises(AccountError, match="other settings"):
            paper(DAYS[51], **{"strategy": momentum(2), **other})
    paper(DAYS[51], momentum(2))


def test_the_starting_cash_may_differ_later(paper):
    paper(DAYS[50])
    assert paper(DAYS[51], settings=replace(SETTINGS, cash=5.0)).broker.cash == 10_000


@pytest.mark.parametrize("damage", [
    lambda a: a["broker"].update(cash=a["broker"]["cash"] + 1),
    lambda a: a["broker"]["shares"].update(AAA=a["broker"]["shares"]["AAA"] * 2),
    lambda a: a["broker"]["shares"].update(DDD=1.0),
    lambda a: a["broker"]["fills"].pop(),
    lambda a: a.update(version=99),
])
def test_an_account_that_does_not_add_up_is_refused(paper, damage):
    end = month_ends()[3]
    following = DAYS[DAYS.index(end) + 1:]
    paper(end)
    paper(following[0])
    account = json.loads(paper.file.read_text())
    damage(account)
    paper.file.write_text(json.dumps(account))
    with pytest.raises(AccountError):
        paper(following[1])


def test_a_damaged_file_is_refused_not_replaced(paper):
    paper(DAYS[50])
    paper.file.write_text("{")
    with pytest.raises(AccountError, match="damaged"):
        paper(DAYS[51])
    assert paper.file.read_text() == "{"


def test_a_clock_that_went_back_is_refused(paper):
    paper(DAYS[50])
    with pytest.raises(AccountError, match="clock"):
        paper(DAYS[48])


def test_two_runs_at_once(paper):
    with locked(paper.file.parent):
        with pytest.raises(AccountError, match="another run"):
            paper(DAYS[50])
    paper(DAYS[50])


# The command

def test_command_line(tmp_path, capsys, monkeypatch):
    """With the real clock, so the prices are made to end today."""
    today = last_published(datetime.now(UTC))
    days = [d for d in weekdays(today - timedelta(400), 420) if d <= today and is_session(d)]
    def prices(i):
        return [{**bar(d, 50 + i + n * 0.01 * i), "volume": 10**6, "adjClose": 50 + i + n * 0.01 * i} for n, d in enumerate(days)]
    for i, symbol in enumerate(SECTOR_ETFS):
        land(tmp_path, symbol, prices(i), datetime.now(UTC) - timedelta(minutes=1), "r")
    fetched = []
    monkeypatch.setattr(checks, "SPLITS", {})  # The invented prices have none of the real splits.
    monkeypatch.setattr(cli.store, "fetch", lambda args: fetched.append(args.data_dir) or 1)
    switch = KillSwitch(tmp_path / "STOP")
    command = ["--data-dir", str(tmp_path), "paper", "momentum"]

    main(command, switch)
    out = capsys.readouterr().out
    assert fetched == [tmp_path] and f"on {today} (new)" in out and "worth $1,000.00" in out
    main([*command, "--no-fetch"], switch)
    assert fetched == [tmp_path] and "0 new days" in capsys.readouterr().out

    (tmp_path / "raw" / "tiingo" / "daily" / "XLB").rename(tmp_path / "gone")
    with pytest.raises(SystemExit) as stopped:
        main([*command, "--no-fetch"], switch)
    assert stopped.value.code == 1 and "Nothing was done" in capsys.readouterr().err
