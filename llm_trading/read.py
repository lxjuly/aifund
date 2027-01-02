"""Point-in-time reads over the landing area.

Every query goes through the same `known` rows: the latest version of each bar
that was known by `as_of`. Prices, corporate actions and adjustments all derive
from those rows, so none of them can see further ahead than the others.
"""

from datetime import UTC, date, datetime, time
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

import duckdb
import pyarrow as pa

from .known_actions import SPINOFFS
from .landing import DEFAULT_DATA_DIR, landed_files

NEW_YORK = ZoneInfo("America/New_York")
Mode = Literal["strict", "assumed"]

# Every version of every bar, with the moment it became known. Shared with bulk.py.
_TIMED = """
WITH versions AS (
    SELECT *, row_number() OVER (PARTITION BY date ORDER BY retrieved_at, run_id) = 1 AS is_first
    FROM read_parquet($files, hive_partitioning = false)
), timed AS (
    SELECT *,
        CASE WHEN $mode = 'assumed' AND is_first
             THEN least(retrieved_at, (date + TIME '20:30') AT TIME ZONE 'America/New_York')
             ELSE retrieved_at
        END AS known_at,
        list_contains($spinoffs::DATE[], date) AND (splitFactor <> 1 OR divCash <> 0) AS is_spinoff
    FROM versions
)
"""

_KNOWN = _TIMED + """
, known AS (
    SELECT * FROM timed
    WHERE known_at <= $as_of AND date <= $as_of_date
    QUALIFY row_number() OVER (PARTITION BY date ORDER BY retrieved_at DESC, run_id DESC) = 1
)
"""

# An action on ex-date D scales every bar before D. A dividend on a split's ex-date
# is taken to be per new (post-split) share.
_FACTORS = _KNOWN + """
, factors AS (
    SELECT *,
        lag(close) OVER (ORDER BY date) AS prior_close,
        coalesce(1 / splitFactor - divCash / prior_close, 1) AS price_factor,
        -- A spin-off leaves the share count alone, even when the vendor codes it as a split.
        CASE WHEN is_spinoff THEN 1 ELSE splitFactor END AS share_factor
    FROM known
)
"""

_DATA = _FACTORS + """
, cumulative AS (
    SELECT *,
        coalesce(product(price_factor) OVER later, 1) AS price_adj,
        coalesce(product(share_factor) OVER later, 1) AS volume_adj
    FROM factors
    WINDOW later AS (ORDER BY date ROWS BETWEEN 1 FOLLOWING AND UNBOUNDED FOLLOWING)
)
SELECT ticker, date, open, high, low, close, volume,
    open * price_adj AS adj_open, high * price_adj AS adj_high,
    low * price_adj AS adj_low, close * price_adj AS adj_close,
    volume * volume_adj AS adj_volume,
    known_at, known_at < retrieved_at AS known_at_assumed, retrieved_at, source
FROM cumulative ORDER BY date
"""

# A spin-off's value is the cash equivalent per share, however the vendor coded it.
_ACTIONS = _FACTORS + """
, actions AS (
    SELECT *, 'split' AS action_type, splitFactor AS value
    FROM factors WHERE splitFactor <> 1 AND NOT is_spinoff
    UNION ALL
    SELECT *, 'dividend' AS action_type, divCash AS value
    FROM factors WHERE divCash <> 0 AND NOT is_spinoff
    UNION ALL
    SELECT *, 'spinoff' AS action_type, prior_close * (1 - price_factor) AS value
    FROM factors WHERE is_spinoff
)
SELECT ticker, date AS ex_date, action_type, value,
    known_at, known_at < retrieved_at AS known_at_assumed, retrieved_at, source
FROM actions ORDER BY ex_date, action_type
"""


def parse_as_of(as_of: str | date | datetime) -> datetime:
    """A plain date means the end of that day in New York. Times need a time zone."""
    if isinstance(as_of, str):
        as_of = date.fromisoformat(as_of) if len(as_of) == 10 else datetime.fromisoformat(as_of)
    if not isinstance(as_of, datetime):
        return datetime.combine(as_of, time.max, NEW_YORK)
    if as_of.tzinfo is None:
        raise ValueError("as_of has a time but no time zone")
    return as_of


def _run(sql: str, ticker: str, mode: Mode, data_dir: Path | None, **params) -> pa.Table:
    if mode not in ("strict", "assumed"):
        raise ValueError(f"mode must be 'strict' or 'assumed', not {mode!r}")
    files = landed_files(data_dir or DEFAULT_DATA_DIR, ticker)
    if not files:
        raise LookupError(f"nothing has been fetched for {ticker}")
    with duckdb.connect(config={"TimeZone": "UTC"}) as con:
        return con.sql(
            sql,
            params={
                "files": [str(f) for f in files],
                "mode": mode,
                "spinoffs": list(SPINOFFS.get(ticker, {})),
                **params,
            },
        ).to_arrow_table()


def _query(sql: str, ticker: str, as_of, mode: Mode, data_dir: Path | None) -> pa.Table:
    moment = parse_as_of(as_of)
    return _run(
        sql, ticker, mode, data_dir,
        as_of=moment.astimezone(UTC), as_of_date=moment.astimezone(NEW_YORK).date(),
    )


def read_versions(ticker: str, mode: Mode = "strict", data_dir: Path | None = None) -> pa.Table:
    """Every landed version of every bar, whenever it became known. For bulk.py only:
    unlike everything else here, this can show the future."""
    return _run(
        _TIMED + "SELECT * FROM timed ORDER BY date, retrieved_at, run_id", ticker, mode, data_dir
    )


def get_data(
    ticker: str, as_of: str | date | datetime, mode: Mode = "strict", data_dir: Path | None = None
) -> pa.Table:
    """Daily bars for `ticker` as they were known at `as_of`, oldest first.

    strict:  a row is visible only from the moment we retrieved it.
    assumed: the first version we retrieved of each bar counts as known at 20:30
             New York time on its trading day. Later versions still count from
             their real retrieval. Rows relying on this have known_at_assumed = true.

    adj_* columns use only the splits, dividends and spin-offs known and effective by
    `as_of`. Spin-offs adjust prices but not volume.
    Returns no rows if nothing was known yet. A result is final only once `as_of`
    has passed: a later fetch today can still change today's answer.
    """
    return _query(_DATA, ticker, as_of, mode, data_dir)


def get_actions(
    ticker: str, as_of: str | date | datetime, mode: Mode = "strict", data_dir: Path | None = None
) -> pa.Table:
    """Splits, dividends and spin-offs as known at `as_of`, derived from the landed bars.

    `value` is new shares per old share for a split, and dollars per share for a
    dividend or spin-off. It is null for a spin-off on the first bar known.
    Spin-offs are recognised only if listed in known_actions.py.
    """
    return _query(_ACTIONS, ticker, as_of, mode, data_dir)


def get_vendor_bars(
    ticker: str, as_of: str | date | datetime, mode: Mode = "strict", data_dir: Path | None = None
) -> pa.Table:
    """Bars as the vendor sent them. Its adjusted fields include later actions: for checks only."""
    return _query(_KNOWN + "SELECT * FROM known ORDER BY date", ticker, as_of, mode, data_dir)
