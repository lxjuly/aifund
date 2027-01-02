"""One folder per evaluation, so every try is on record, including the bad ones."""

import json
import math
import os
import shutil
import subprocess
from dataclasses import asdict, dataclass, is_dataclass
from datetime import UTC, date, datetime
from pathlib import Path

import pandas as pd

from aifund.strategies import Strategy
from llm_trading.landing import DEFAULT_DATA_DIR

from .evaluate import Evaluation, beaten
from .report import render

RUNS_DIR = DEFAULT_DATA_DIR / "runs"

# Kept unseen while strategies are developed.
HOLDOUT_START = date(2025, 1, 1)


class HoldoutUsed(RuntimeError):
    pass


@dataclass(frozen=True)
class Saved:
    id: str
    folder: Path
    record: dict


def saved_runs(runs_dir: Path = RUNS_DIR) -> list[Saved]:
    """Oldest first."""
    files = sorted(Path(runs_dir).glob("[0-9]*/run.json"))
    return [Saved(f.parent.name, f.parent, json.loads(f.read_text(encoding="utf-8"))) for f in files]


def check_holdout(strategy: Strategy, end: date, holdout: bool, runs_dir: Path = RUNS_DIR) -> None:
    """Call before running. Raises unless this strategy may be run up to `end`."""
    if end < HOLDOUT_START:
        if holdout:
            raise ValueError(f"a holdout run must end on or after {HOLDOUT_START}")
        return
    if not holdout:
        raise HoldoutUsed(f"data from {HOLDOUT_START} on is held back; end before it, or ask for the holdout")
    for earlier in saved_runs(runs_dir):
        if earlier.record["holdout"] and earlier.record["strategy"]["name"] == strategy.name:
            raise HoldoutUsed(f"{strategy.name} has already had its one look at the holdout, in {earlier.id}")


def save(evaluation: Evaluation, *, holdout: bool, runs_dir: Path = RUNS_DIR, now: datetime | None = None) -> Saved:
    """Write everything needed to understand or repeat the run. Never overwrites one."""
    now = now or datetime.now(UTC)
    result = evaluation.result
    earlier = len(saved_runs(runs_dir))
    record = _plain({
        "created_at": now,
        "holdout": holdout,
        "strategy": {"name": evaluation.strategy.name, "type": type(evaluation.strategy).__name__,
                     "settings": evaluation.strategy},
        "universe": result.universe,
        "settings": result.settings,
        "data_mode": result.mode,
        "data_retrieved_at": evaluation.data_retrieved_at,
        "code": _git_state(),
    })
    metrics = _plain({
        "runs": evaluation.metrics,
        "ranges": evaluation.ranges,
        "by_year": evaluation.years.to_dict(),
        "by_slippage": evaluation.slippage.to_dict(),
        "random_annual_returns": evaluation.random,
        "random_beaten": beaten(evaluation) if evaluation.random else None,
        "rank_correlation": evaluation.rank_correlation,
        "return_by_score": None if evaluation.groups is None else evaluation.groups.to_dict(),
    })
    decisions = _plain({
        day: {
            "weights": None if targets is None else targets.weights,
            "notes": None if targets is None else targets.notes,
            "risk": [
                {"order": c.order.client_order_id, "asked": c.order.qty, "allowed": c.qty, "reasons": c.reasons}
                for c in result.checks[day] if c.reasons
            ],
        }
        for day, targets in result.targets.items()
    })
    equity = pd.concat({name: r.equity for name, r in evaluation.runs.items()}, axis=1)
    equity.columns = [f"{name}_{column}" for name, column in equity.columns]

    run_id = f"{now.astimezone(UTC):%Y%m%dT%H%M%S%fZ}_{evaluation.strategy.name}"
    folder = Path(runs_dir) / run_id
    folder.parent.mkdir(parents=True, exist_ok=True)
    # Built under another name, so a half-written run is never mistaken for a whole one.
    temp = folder.with_name(f".{run_id}.{os.getpid()}.tmp")
    temp.mkdir()
    try:
        for name, content in (("run", record), ("metrics", metrics), ("decisions", decisions)):
            (temp / f"{name}.json").write_text(json.dumps(content, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        for name, rows in (("orders", result.orders), ("fills", result.fills), ("events", result.events)):
            pd.DataFrame([asdict(r) for r in rows]).to_csv(temp / f"{name}.csv", index=False)
        equity.to_csv(temp / "equity.csv")
        (temp / "report.md").write_text(render(evaluation, holdout=holdout, earlier_runs=earlier), encoding="utf-8")
        temp.rename(folder)
    except BaseException:
        shutil.rmtree(temp, ignore_errors=True)
        raise
    return Saved(run_id, folder, record)


def _plain(value):
    """Only what JSON can hold. "No limit" and "not known" have no JSON number, so they become null."""
    if is_dataclass(value):
        return _plain({name: getattr(value, name) for name in value.__dataclass_fields__})
    if hasattr(value, "items"):
        return {k.isoformat() if isinstance(k, date) else str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_plain(v) for v in value]
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if hasattr(value, "item"):
        value = value.item()
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _git_state() -> dict:
    """The commit that ran, and whether files had been changed since."""
    def git(*args):
        done = subprocess.run(["git", *args], cwd=Path(__file__).parent, capture_output=True, text=True)
        return done.stdout.strip() if done.returncode == 0 else None

    try:
        commit, changes = git("rev-parse", "HEAD"), git("status", "--porcelain")
    except OSError:
        commit = changes = None
    return {"commit": commit, "uncommitted_changes": None if changes is None else bool(changes)}
