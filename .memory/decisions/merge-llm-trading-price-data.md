---
id: merge-llm-trading-price-data
type: decision
status: accepted
---

# Merge llm-trading Into AIfund

AIfund is the sole repo. The separate `llm-trading` project now lives here, with
its history, as the `llm_trading/` package.

- It reads prices, splits and dividends as they were known on a date, so a
  backtest does not see later corrections or corporate actions.
- Data is stored in `~/.local/aifund`, outside git and iCloud. Tiingo's free tier
  is for personal, internal use.
- The minimum Python version is now 3.12, as `.python-version` and the Dockerfile
  already used.

## Next

Offer Tiingo as a price vendor in `tradingagents/dataflows/`. Until then research
still uses yfinance; see [[yfinance-data-adequate]].
