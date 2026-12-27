# LLM Trading Experiment

An LLM turns filings into structured scores. Plain code handles sizing, risk and
orders. The project is also a way to learn evals, and the harness is useful even if
the strategy fails. Steady income is unlikely.

| Layer | Question | Feedback time | Status |
|---|---|---|---|
| 1. Extraction | Did it read the filing correctly? | Minutes | Harness built, 172 filings collected; needs labels |
| 2. Prediction | Do its scores predict moves relative to the market? | Weeks | Not started |
| 3. Portfolio | Does it beat the baselines after costs? | Months to years | Not started |

## Layer 1

Code and instructions: `evals/filings/`.

Done when one command scores any prompt and model pair, and shows what improved or
broke since the last run. The command exists; it needs 100-200 hand labels.

## Rules for later layers

- **Universe:** liquid US large caps, daily data, weekly rebalancing. AMZN
  is currently left out.
- **Leakage:** only data after the model's training cutoff counts as evidence.
- **Baselines:** SPY buy-and-hold, the same rules without the LLM, and random picks
  with equal turnover.
- **Order:** paper trade first, then $500-$1,000 at most. No leverage, options or
  crypto perpetuals.
- **Limits in code:** 5% per position, a halt at 10% drawdown, and a manual kill
  switch. `RiskPolicy` has none of these yet: its allocation limit is per trade.
- **Go-live test:** beat all three baselines after costs over about 800 predictions.
  Correlated trades need more.

## Evidence to recheck before relying on it

- [Alpha Arena tracker](https://tradingagentstack.com/alpha-arena-results/)
- [Long-run LLM strategy study](https://arxiv.org/abs/2505.07078)
- [Brazilian day-trading study](https://ideas.repec.org/p/fgv/eesptd/525.html)

## Open decisions

- Which models to compare, and the API budget.
- The accuracy needed to move to layer 2, set before seeing results.
