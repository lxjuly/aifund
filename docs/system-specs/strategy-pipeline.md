# Strategy Pipeline

Status: accepted direction. Steps 0 to 5 of the build order are done: a strategy
can be backtested, evaluated, recorded and run on paper with a simulated broker.

## Goal

One pipeline that can test any strategy, whether it is a rule, an ML model or the
LLM agents, and then run the same strategy on paper through the same code.

The structure follows *Machine Learning for Algorithmic Trading* (Stefan Jansen):
data, features, signals, portfolio, execution, evaluation. Today aifund wires one
LLM strategy straight to orders. Here it becomes one plugin among several.

**First version:** US stocks and ETFs, daily bars, long only, no leverage, one
currency. Out of scope: intraday data, shorting, options, taxes, live trading.

## Shape

```text
price store --> features --> strategy --> target weights
 (as_of)                                       |
                                               v
                     orders <-- risk checks <-- rebalancer
                        |
        +---------------+----------------+
        v                                v
  simulated broker                 external broker
  (backtest, local paper)          (paper first, live later)
        |
        v
  fills, equity --> evaluation
```

A backtest and a daily paper run differ only in the clock and the broker. The
features, strategy, rebalancer and risk checks are the same code.

## Strategy interface

```python
class Strategy(Protocol):
    name: str
    def decide(self, ctx: Context) -> Targets | None: ...

class Context:
    as_of: datetime
    universe: tuple[str, ...]                    # members known at as_of
    weights: Mapping[str, float]                 # current holdings
    def bars(self, symbols, lookback) -> DataFrame   # only what was known at as_of
    def features(self, names) -> DataFrame           # symbol x feature, same rule

@dataclass(frozen=True)
class Targets:
    weights: Mapping[str, float]                 # share of equity, each >= 0, sum <= 1
    notes: Mapping[str, str]                     # optional reasons, for the run record
```

- **Target weights are the only output.** A symbol left out means zero; the
  unallocated rest is cash. `None` means "no decision, keep holdings", which is
  different from empty weights, which means "sell everything".
- **The context is the only input.** It has no method that returns data after
  `as_of`, so a strategy cannot look ahead by accident.
- **Scores are optional.** Most factor and ML strategies produce a score per
  symbol. A shared `ScoreStrategy` turns scores into weights, such as the top N
  equally weighted, so the same scores also feed the factor evaluation.
- **ML training happens inside `decide`.** The model trains on `ctx` data, so its
  labels end at `as_of`. A 21-day forward return can only be used once those 21
  days have passed. Models are cached by strategy settings and training date.

| Strategy | How it fits |
|---|---|
| Rule, such as momentum | Feature to score to top N |
| ML model | Retrains on a schedule, predicts scores, then top N |
| LLM agents | Ratings become weights; Hold keeps the current weight |

**The LLM cannot be fairly backtested.** It may remember past markets from
training, and some of its research data is still not point-in-time. Judge it on
forward paper results, next to a baseline run over the same days.

## Data and features

The point-in-time store (`llm_trading`) is the only price source.

- Backtests read in `assumed` mode, because history was fetched on 2027-01-01 and
  `strict` shows nothing earlier. Paper runs use `strict`. Every result records
  which mode it used.
- Features use `adj_*` prices as known at `as_of`. Fills and cash use raw prices.
- `get_data` reads one ticker for one date in about 20 ms. That is fine for a few
  tickers, but 500 tickers daily for 12 years would take hours. `llm_trading/bulk.py`
  loads the landed rows once and applies the same rule in memory, in about 0.2 ms. A
  test holds it to the answers `get_data` gives.
- Momentum is built. Next: volatility, distance from the 200-day average, dollar
  volume. Value and quality wait until there are fundamentals dated by when they
  were filed. Yahoo's current values must not enter a backtest.

## Backtester

For each trading day D:

1. **Before the open:** apply actions with ex-date D to what was held overnight.
   Splits change share counts, including queued orders. Dividends are paid in cash.
   Spin-offs are paid as their cash value, which the store already provides.
2. **At the open:** fill orders queued on the previous day, sells first. If cash is
   short, scale the buys down together.
3. **At the close:** value holdings and record equity.
4. **If D is a rebalance day:** call the strategy with `as_of` = end of D, run the
   rebalancer and risk checks, and queue the orders for the next open.

So a decision made with Monday's close trades at Tuesday's open. Nothing fills at
the price that produced the signal.

| Topic | First version |
|---|---|
| Rebalancing | Set per strategy: daily, weekly or monthly (last trading day). Skip trades under 0.5% of equity |
| Fill price | Next open, moved against us by the slippage |
| Slippage | 5 bps per side by default. Every report also shows 0, 10 and 20 |
| Commission | Configurable, 0 by default |
| Size limit | 1% of the 20-day average volume known at decision time; the rest is cancelled |
| No bar that day | The order is cancelled and reported |
| Bars stop for good | Hold at the last close for 5 days, then sell at a configurable loss (30% by default), and flag it |
| Idle cash | Earns nothing, which slightly understates cash-heavy strategies |

Payouts are reinvested at the next rebalance, so results differ slightly from adjusted
prices, which assume it happens at once.

The 5 bps figure is an assumption, not a measurement. Replace it once paper fills
exist to compare against.

**Build a small engine rather than adopt one.** `backtrader` is installed but
unused, and `zipline-reloaded` is the book's engine. Both expect to manage prices
and adjustments themselves, which would bypass the `as_of` rule, and neither would
run our risk and broker code. The cost is that we must prove our own engine, which
is what the checks below are for.

## Fitting the existing execution code

`tradingagents/execution` loads without the LLM libraries, so it can be reused
where it is.

| Existing piece | Plan |
|---|---|
| `AccountSnapshot`, `PositionSnapshot` | Reuse |
| `OrderRequest` | Now also takes a share quantity and a client order id. Dollar amounts cannot guarantee a full exit, and the id stops a retry from ordering twice |
| `RiskPolicy` | Stays in front of the LLM runner. The pipeline uses `aifund/risk`, which checks the whole order list with the same limits |
| Confidence check, `SignalParser` | LLM runner only; move into the LLM plugin with it |
| `TradingAgentRunner` | Keep until the LLM plugin replaces it |
| `AlpacaBroker` | Put behind the broker interface; stays optional |

## Risk checks

`aifund/risk` is the only way from a list of orders to a broker, in backtests and paper
runs alike. It checks the orders together against the account they would leave behind.
Checked one at a time, five buys of $100 each used to pass a $300 cap.

- **Sells come first**, so the buys can use the room they free up. If the buys together
  need more than there is, all shrink by the same share.
- **Too large is trimmed, unclear is blocked.** An unknown symbol, price, size or account
  value blocks the order.
- **Named profiles.** Every result records which one ran. Long only and no leverage hold
  in both.

| Profile | Per order | Per symbol | Total invested |
|---|---|---|---|
| `research` | no limit | 100% | 100% |
| `paper` | $100 | 10% | 30% |

- **Limits stop buying; they do not force selling.** Rising prices can carry holdings
  above a cap. In a 2016 to 2024 paper-profile backtest the 30% cap peaked at 33.8%.
- **No confidence needed.** Only the LLM runner asks for one, and there the rule is
  unchanged.
- **The LLM runner still checks one order per run.** It sees what the broker holds, but
  not orders that are still waiting to fill. This ends when step 7 replaces it.

**Kill switch:** `aifund stop`, `aifund resume` and `aifund status`. While the file
`~/.local/aifund/STOP` exists, no order is sent, sells included. The Alpaca broker
checks it too, so the LLM runner cannot get around it. It does not cancel orders already
sent or close positions, and nothing switches it on automatically.

## Broker interface

```python
class Broker(Protocol):
    def get_account(self) -> AccountSnapshot: ...
    def get_positions(self) -> list[PositionSnapshot]: ...
    def submit_order(self, order: OrderRequest) -> OrderStatus: ...
    def get_order(self, client_order_id: str) -> OrderStatus: ...
```

1. **Simulated broker.** Used by the backtester. With its state saved to disk it is
   also the local paper broker: orders placed tonight fill when the next bar lands
   in the store. It needs no account or credentials.
2. **External paper broker.** Moomoo simulated trading is the accepted default
   (`moomoo-simulated-default-broker`). It tests real order handling.
3. **Live broker.** Not built. It would use the same interface and still need
   explicit approval, as `execution-safety-boundaries` requires.

### Daily paper run

`uv run aifund paper momentum`, every evening after 20:30 New York time. It fetches,
checks the data, works through the new days, decides if a decision is due, checks risk
and places the orders. The account is one file, in `~/.local/aifund/paper/<strategy>/`.
It starts with $1,000, uses the `paper` limits and reads prices in `strict` mode.

- **Safe to run twice, or to crash.** Everything is saved in one step at the end. Two
  runs at once are refused.
- **Never trades in hindsight.** Orders are only placed before the open they fill at. Days
  that were missed are worked through, and a missed decision is made late, on the next
  evening, for the next open.
- **Stops rather than guesses** when prices are not up to date, a data check fails, the
  kill switch is on, the clock went back, the settings changed, or the saved cash and
  shares do not follow from the recorded trades.
- **Trading days** come from the exchange's holiday rules in `aifund/calendar.py`. They
  match all stored days since 2015 except two days of mourning. After such a closure the
  prices look late, so the run stops for an evening.
- **One bad ticker stops everything.** A symbol in the universe that stops trading for
  good needs a person to decide what to do.
- **Later corrections to a day already worked through are not applied** to the account.

Before an external order goes in, step 7 must compare the live price with the last close,
so an overnight split cannot produce a wrong-sized order. The simulated broker resizes
queued orders itself.

## Evaluation

`uv run aifund backtest momentum` runs a strategy, prints a report and saves the run.
`uv run aifund runs` lists what is saved.

- **Portfolio:** annual return, volatility, Sharpe, Sortino, worst fall, turnover, costs
  and time invested, next to SPY and to holding the whole universe equally. All are
  measured from the strategy's first decision, so waiting for history does not count
  against it.
- **Signals:** rank correlation between scores and the returns after 21, 63 and 126 days,
  and the average return of low, middle and high scores. Returns start at the next open.
- **Honesty:** results by year and at 0, 5, 10 and 20 bps, a 95% range for Sharpe and for
  its difference from SPY, a comparison with 100 portfolios picked at random, and the
  number of earlier tries on record.

**The holdout is 2025 and later.** The command refuses that period unless asked with
`--holdout`, and then allows it once per strategy name. This guards against habit, not
intent: calling the Python functions directly, or changing a setting that is part of the
name, gets around it.

Each run is saved in `~/.local/aifund/runs/<run-id>/` with its settings, git commit, data
mode, latest retrieval time, decisions, risk changes, orders, fills, equity, metrics and
report. Runs are never overwritten.

## Proving it with 12-month momentum

The baseline ranks by the 12-month return, skipping the latest month as is usual,
holds the top 3 equally weighted, and rebalances monthly.

**The universe matters more than the rule.** The five stored tickers, and the 30 in
`DEFAULT_UNIVERSE`, were picked knowing which companies did well. Momentum on a
list containing NVDA would look brilliant and prove nothing.

The test universe is the nine original sector ETFs instead: XLB, XLE, XLF, XLI, XLK, XLP, XLU, XLV
and XLY, with SPY as the benchmark. They all traded for the whole period, so there
is little hindsight in the choice. Nine assets cannot prove that momentum works,
but they can prove that the pipeline does. One known data trap: XLF paid out XLRE
shares with an ex-date of 2016-09-19. Tiingo codes it as a $4.44 cash dividend, so it
is recorded as a spin-off in `known_actions.py`.

The engine is accepted when all of these hold:

1. **Known answer:** buying and holding SPY at zero cost matches an independent
   calculation from prices and dividends.
2. **No look-ahead:** corrupting every bar after a date changes no decision made on
   or before it.
3. **Accounting:** cash plus holdings equals equity every day, through a split, a
   dividend and a spin-off.
4. **No free money:** random scores, averaged over many seeds, earn about the
   equal-weight return minus costs.
5. **Costs bite:** higher slippage never improves a fixed list of trades.
6. **Same path:** replaying past days through the daily paper run gives the same
   orders as the backtest.

Momentum itself should look unremarkable. A very high Sharpe is a bug to find, not
a result to celebrate. It does look unremarkable: from 2016 to 2024 it returned 13.1% a
year against 15.2% for SPY, beat about half of the random portfolios, and its scores did
not predict returns.

## Layout

```text
llm_trading/             price store, including the bulk reader
aifund/
  features/              pure functions on point-in-time bars
  strategies/            base.py, momentum.py, later ml.py and llm.py
  portfolio/             scores to weights, weights to orders
  risk/                  order-list checks, profiles, the gate to the broker
  brokers/               interface, simulated broker, later external ones
  backtest/              clock and daily loop
  paper/                 saved account and daily run
  calendar.py            exchange trading days
  evaluation/            metrics and run records
  cli.py                 aifund backtest | runs | paper | stop | resume | status
tradingagents/           LLM agents; only strategies/llm.py imports the graph
```

## Build order

| Step | Delivers | Done when |
|---|---|---|
| 0 (done) | Price store branches merged to `main`; sector ETFs fetched | `check` passes for all tickers |
| 1 (done) | Interface, bulk reader, momentum feature | Bulk reader matches `get_data`; look-ahead test passes |
| 2 (done) | Simulated broker, daily loop, costs, actions | Checks 1, 3 and 5 pass |
| 3 (done) | Order-list risk checks, profiles, kill switch | The $500 against $300 case is stopped |
| 4 (done) | Metrics, run records, momentum report | Checks 2 and 4 pass on the full engine |
| 5 (done) | Daily local paper run | Check 6 passes; running twice orders once |
| 6 | First ML strategy | Compared with momentum after costs, on the holdout |
| 7 | LLM plugin, external paper broker | LLM and momentum run side by side on paper |

Steps 1 to 4 are the core. Broad stock selection with ML also needs a list of past
index members that includes delisted companies, and a source for their prices. That
is a separate data decision before step 6 uses individual stocks.

## Decisions

Settled on 2027-01-01:

1. **Test universe:** the nine original sector ETFs.
2. **Confidence rule:** applies only to the LLM strategy, which it does since step 3.
3. **Price store branches:** merged to `main` before step 1.

Still open: the source for past index members and delisted prices, needed before
step 6 uses individual stocks.

## Sources

- [Options Clearing memo 39575, on the XLF distribution](https://miaxglobal.com/sites/default/files/alert-files/XLF_Distribution_39575.pdf)
- [zipline-reloaded](https://github.com/stefan-jansen/zipline-reloaded)
