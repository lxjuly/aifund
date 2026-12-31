"""Fetch daily bars from Tiingo into the landing area."""

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import pyarrow.compute as pc
import pyarrow.parquet as pq

from .landing import land, landed_files

LOOKBACK = timedelta(days=30)


def make_client(token: str, transport: httpx.BaseTransport | None = None) -> httpx.Client:
    return httpx.Client(
        base_url="https://api.tiingo.com",
        headers={"Authorization": f"Token {token}"},
        timeout=30,
        transport=transport or httpx.HTTPTransport(retries=2),
    )


def start_date(data_dir: Path, ticker: str, backfill_start: date, full: bool = False) -> date:
    """30 days before the newest landed bar, so missed runs leave no gap."""
    files = landed_files(data_dir, ticker)
    if full or not files:
        return backfill_start
    newest = max(pc.max(pq.read_table(f, columns=["date"])["date"]).as_py() for f in files)
    return max(backfill_start, newest - LOOKBACK)


def fetch_ticker(client: httpx.Client, data_dir: Path, ticker: str, start: date, run_id: str) -> Path:
    response = client.get(
        f"/tiingo/daily/{ticker}/prices", params={"startDate": start.isoformat(), "format": "json"}
    )
    response.raise_for_status()
    # Stamped after the response arrives: we did not know the data any earlier.
    retrieved_at = datetime.now(UTC)
    return land(data_dir, ticker, response.json(), retrieved_at, run_id)
