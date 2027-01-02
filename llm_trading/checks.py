"""Checks on the landed data itself. Read-only, and needs no network."""

from datetime import UTC, date, datetime
from fractions import Fraction
from pathlib import Path

from .known_actions import SPINOFFS, SPLITS
from .read import get_actions, get_data, get_vendor_bars

MAX_GAP_DAYS = 4  # a holiday weekend
# Tiingo rounds its factors, so a long history drifts by about 0.1%.
ADJUSTED_TOLERANCE = 0.0025


def check_data(tickers: list[str], data_dir: Path | None = None) -> dict[str, list[str]]:
    """Problems found per ticker, using everything known now. Empty lists mean all is well."""
    now = datetime.now(UTC)
    problems: dict[str, list[str]] = {t: [] for t in tickers}
    bars = {}
    for ticker in tickers:
        try:
            bars[ticker] = get_vendor_bars(ticker, now, data_dir=data_dir).to_pylist()
        except LookupError as error:
            problems[ticker].append(str(error))

    all_dates = {row["date"] for rows in bars.values() for row in rows}
    for ticker, rows in bars.items():
        actions = get_actions(ticker, now, data_dir=data_dir).to_pylist()
        adjusted = [r["adj_close"] for r in get_data(ticker, now, data_dir=data_dir).to_pylist()]
        problems[ticker] += [
            *_check_dates([r["date"] for r in rows], all_dates),
            *_check_bars(rows),
            *_check_actions(ticker, rows[0]["date"], rows[-1]["date"], actions),
            *_check_adjusted(rows, adjusted),
        ]
    return problems


def _check_dates(dates: list[date], all_dates: set[date]):
    for day in dates:
        if day.weekday() > 4:
            yield f"{day}: bar on a weekend"
    for before, after in zip(dates, dates[1:]):
        if (after - before).days > MAX_GAP_DAYS:
            yield f"{before} to {after}: gap of {(after - before).days} days"
    # Days before a ticker's first bar are fine: it may have listed later.
    for day in sorted(d for d in all_dates - set(dates) if d > dates[0]):
        yield f"{day}: no bar, but other tickers have one"


def _check_bars(rows: list[dict]):
    for r in rows:
        if r["low"] > min(r["open"], r["close"]) or r["high"] < max(r["open"], r["close"]):
            yield f"{r['date']}: open or close outside the low-high range"
        if r["volume"] <= 0:
            yield f"{r['date']}: no volume"


def _check_actions(ticker: str, first: date, last: date, actions: list[dict]):
    splits = {a["ex_date"]: a["value"] for a in actions if a["action_type"] == "split"}
    spinoffs = {a["ex_date"] for a in actions if a["action_type"] == "spinoff"}
    for day, ratio in SPLITS.get(ticker, {}).items():
        if first < day <= last and abs(splits.get(day, 1) / ratio - 1) > 1e-4:
            yield f"{day}: expected a split of {ratio}, found {splits.get(day, 'none')}"
    for day, name in SPINOFFS.get(ticker, {}).items():
        if first < day <= last and day not in spinoffs:
            yield f"{day}: the {name} spin-off is missing"
    for day, ratio in splits.items():
        # Real splits are simple ratios such as 4, 3/2 or 1/8.
        larger = max(ratio, 1 / ratio)
        if abs(float(Fraction(larger).limit_denominator(10)) / larger - 1) > 1e-4:
            yield f"{day}: split of {ratio} looks like a spin-off missing from known_actions.py"


def _check_adjusted(rows: list[dict], adjusted: list[float]):
    """Compare with Tiingo's adjusted close, within one retrieval at a time.

    Tiingo rebases its whole history at every new action, so values retrieved at
    different times are on different bases. Scaling to each retrieval's last bar
    removes the base.
    """
    groups: dict[datetime, list[tuple[date, float]]] = {}
    for row, ours in zip(rows, adjusted, strict=True):
        if not row["adjClose"]:
            yield f"{row['date']}: no vendor adjusted close to compare with"
            continue
        groups.setdefault(row["retrieved_at"], []).append((row["date"], ours / row["adjClose"]))
    for ratios in groups.values():
        base = ratios[-1][1]
        day, worst = max(ratios, key=lambda r: abs(r[1] / base - 1))
        if abs(worst / base - 1) > ADJUSTED_TOLERANCE:
            yield f"{day}: adjusted close is {worst / base - 1:+.2%} away from Tiingo's"
