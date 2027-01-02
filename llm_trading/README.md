# Point-in-time price data

Daily prices, splits and dividends that can be read back as they were known on any date.

    uv sync
    export TIINGO_API_TOKEN=...
    uv run llm-trading fetch          # first run backfills, later runs refetch the last 30 days
    uv run llm-trading check          # offline checks on the landed data
    uv run llm-trading show AAPL 2024-06-03 --mode assumed
    uv run pytest tests/llm_trading

```python
from llm_trading import get_actions, get_data
get_data("AAPL", "2027-01-15")                    # pyarrow Table
get_data("AAPL", "2024-06-03", mode="assumed")
```

Run these from the repo root. Prices are stored in `~/.local/aifund`, or wherever `--data-dir`
(before the command) points. Tickers and the backfill start are in `config.toml`. Run `fetch` after 20:30 New York time.

## What "known" means

- **strict** (default): a row is visible only from its real `retrieved_at`. Backfilled history is
  therefore invisible before the day you fetched it.
- **assumed**: the first version fetched of each bar counts as known at 20:30 New York time on its
  trading day, and is flagged `known_at_assumed`. Backfilled values may include corrections the
  vendor made before we first fetched them.
- A plain date means the end of that day in New York. Trade on it at the next open.
- `adj_*` columns use only the splits, dividends and spin-offs known and effective by then. The vendor's own
  adjusted prices are landed but not used, because they include later actions.

## Limits

- Tiingo reports spin-offs as splits or dividends. They are recognised only if listed in
  `known_actions.py`; `check` flags odd split ratios, but not a spin-off coded as a dividend.
- Dividends become known on their ex-date, not when they were announced.
- A bar that the vendor deletes outright stays visible. Changed values are handled.
- Tiingo's free tier is for personal, internal use. Keep the data out of git.
- `as_of` cannot stop an LLM from remembering past markets from its training.
