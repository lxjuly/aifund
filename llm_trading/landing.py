"""Append-only raw landing area: one new Parquet file per ticker per run."""

import os
import re
import uuid
from datetime import UTC, date, datetime
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

# Outside the repo: vendor data must not reach git or a synced folder.
DEFAULT_DATA_DIR = Path.home() / ".local" / "aifund"
SOURCE = "tiingo"

_PRICES = ["open", "high", "low", "close", "volume"]
_ADJUSTED = ["adjOpen", "adjHigh", "adjLow", "adjClose", "adjVolume"]
VENDOR_FIELDS = [*_PRICES, *_ADJUSTED, "divCash", "splitFactor"]
# The vendor's adjusted fields are kept for comparison only: they include later actions.
_REQUIRED = [*_PRICES, "divCash", "splitFactor"]

SCHEMA = pa.schema(
    [
        pa.field("ticker", pa.string(), nullable=False),
        pa.field("date", pa.date32(), nullable=False),
        *[pa.field(f, pa.float64(), nullable=f not in _REQUIRED) for f in VENDOR_FIELDS],
        pa.field("retrieved_at", pa.timestamp("us", tz="UTC"), nullable=False),
        pa.field("source", pa.string(), nullable=False),
        pa.field("run_id", pa.string(), nullable=False),
    ]
)


def ticker_dir(data_dir: Path, ticker: str) -> Path:
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9-]*", ticker):
        raise ValueError(f"invalid ticker: {ticker!r}")
    return Path(data_dir) / "raw" / SOURCE / "daily" / ticker


def landed_files(data_dir: Path, ticker: str) -> list[Path]:
    return sorted(ticker_dir(data_dir, ticker).glob("*.parquet"))


def land(data_dir: Path, ticker: str, bars: list[dict], retrieved_at: datetime, run_id: str) -> Path:
    """Write vendor bars to a new file. Existing files are never touched."""
    if retrieved_at.tzinfo is None:
        raise ValueError("retrieved_at must have a time zone")
    if not bars:
        raise ValueError(f"no bars to land for {ticker}")
    folder = ticker_dir(data_dir, ticker)
    retrieved_at = retrieved_at.astimezone(UTC)

    rows = []
    for bar in bars:
        missing = [f for f in _REQUIRED if bar.get(f) is None]
        if missing:
            raise ValueError(f"{ticker} {bar.get('date')}: missing {', '.join(missing)}")
        if bar["close"] <= 0 or bar["splitFactor"] <= 0 or bar["divCash"] < 0:
            raise ValueError(f"{ticker} {bar['date']}: impossible close, splitFactor or divCash")
        rows.append(
            {
                "ticker": ticker,
                "date": date.fromisoformat(str(bar["date"])[:10]),
                **{f: None if bar.get(f) is None else float(bar[f]) for f in VENDOR_FIELDS},
                "retrieved_at": retrieved_at,
                "source": SOURCE,
                "run_id": run_id,
            }
        )
    if len({r["date"] for r in rows}) != len(rows):
        raise ValueError(f"{ticker}: the same date appears twice in one response")

    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{retrieved_at:%Y%m%dT%H%M%S%fZ}_{run_id}.parquet"
    temp = folder / f".{uuid.uuid4().hex}.tmp"
    try:
        pq.write_table(pa.Table.from_pylist(rows, schema=SCHEMA), temp)
        temp.chmod(0o444)
        # A hard link is atomic and, unlike a rename, fails if the target exists.
        os.link(temp, target)
    finally:
        temp.unlink(missing_ok=True)
    return target
