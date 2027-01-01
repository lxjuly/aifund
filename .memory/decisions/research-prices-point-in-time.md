---
id: research-prices-point-in-time
type: decision
status: accepted
---

# Research Agents Read Point-In-Time Prices

The market analyst gets prices and indicators from the local Tiingo store
([[merge-llm-trading-price-data]]), as known on the trade date.

- The trade date comes from the run, so the model cannot ask for later dates.
- Yahoo is a fallback only for a ticker that is not stored and a trade date in the
  last few days. Its prices include every later split and dividend, which would
  leak the future into research on a past date.
- With no trustworthy prices the run stops instead of deciding without them.

## Still Not Point-In-Time

Fundamentals overview, insider transactions and some news come from Yahoo as of
today, whatever the trade date. Results for past dates are not clean evidence
until those are fixed. See [[yfinance-data-adequate]].
