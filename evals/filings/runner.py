"""Run one prompt and model over labeled filings, under a hard dollar cap."""

from __future__ import annotations

import json
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import anthropic
from pydantic import ValidationError

from .schema import Extraction, output_schema, schema_sha, sha256
from .store import Store, append_jsonl, read_jsonl, write_atomic

PROMPTS = Path(__file__).parent / "prompts"
MAX_TOKENS = 8000
EFFORTS = {"low", "medium", "high", "xhigh", "max"}

# Dollars per million tokens (input, output). Checked 2026-12-10. A model must be
# listed here to run, because the dollar cap depends on its price.
PRICES = {
    "claude-fable-5-2": (8.00, 40.00),
    "claude-opus-5-6": (4.00, 20.00),
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-6": (2.00, 10.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
}
# Prompts above this many input tokens are billed at the second price.
LONG_PROMPT_PRICES = {"claude-haiku-5-5": (100_000, (0.50, 2.50))}


def cost(model: str, input_tokens: float, output_tokens: float) -> float:
    price = PRICES[model]
    if model in LONG_PROMPT_PRICES and input_tokens > LONG_PROMPT_PRICES[model][0]:
        price = LONG_PROMPT_PRICES[model][1]
    return (input_tokens * price[0] + output_tokens * price[1]) / 1e6


def parse_model(spec: str) -> tuple[str, str]:
    """Split "model@effort". Effort defaults to medium and is always sent."""
    model, _, effort = spec.partition("@")
    effort = effort or "medium"
    if model not in PRICES:
        raise SystemExit(f"No price for {model!r}. Add it to PRICES in runner.py. Known: {', '.join(PRICES)}")
    if effort not in EFFORTS:
        raise SystemExit(f"Unknown effort {effort!r}. Use one of: {', '.join(sorted(EFFORTS))}")
    return model, effort


def load_prompt(name: str) -> str:
    path = PROMPTS / f"{name}.txt"
    if not path.exists():
        raise SystemExit(f"No prompt {name!r}. Available: {', '.join(sorted(p.stem for p in PROMPTS.glob('*.txt')))}")
    return path.read_text(encoding="utf-8").strip()


def user_message(case: dict[str, Any]) -> str:
    return f"<release>\n{case['text']}\n</release>"


def estimate(model: str, prompt: str, cases: list[dict[str, Any]]) -> dict[str, float]:
    chars = [len(prompt) + len(user_message(c)) for c in cases]
    return {
        "expected": sum(cost(model, n / 3 + 800, 1500) for n in chars),
        "worst": sum(worst_case(model, n) for n in chars),
    }


def worst_case(model: str, chars: int) -> float:
    return cost(model, chars / 1.5 + 2000, MAX_TOKENS)


class Budget:
    """Reserve the worst case before each call, so the cap cannot be overshot."""

    def __init__(self, limit: float, spent: float = 0.0):
        self.limit, self.spent, self.reserved = limit, spent, 0.0
        self.changed = threading.Condition()

    def reserve(self, amount: float) -> bool:
        with self.changed:
            while self.spent + self.reserved + amount > self.limit:
                if self.reserved < 1e-12:
                    return False
                self.changed.wait()
            self.reserved += amount
            return True

    def settle(self, reserved: float, actual: float) -> None:
        with self.changed:
            self.reserved -= reserved
            self.spent += actual
            self.changed.notify_all()


def make_client() -> anthropic.Anthropic:
    """Prefer the `ant auth login` sign-in over an API key, which may be an old one.

    The token stays in memory. This SDK version cannot read the sign-in by itself.
    """
    try:
        done = subprocess.run(["ant", "auth", "print-credentials", "--access-token"], capture_output=True, text=True)
        token = done.stdout.strip() if done.returncode == 0 else ""
    except FileNotFoundError:
        token = ""
    if not token:
        return anthropic.Anthropic()
    client = anthropic.Anthropic(auth_token=token)
    client.api_key = None  # Otherwise a key in the environment is sent as well.
    return client


def call(client: Any, model: str, effort: str, prompt: str, case: dict[str, Any]) -> dict[str, Any]:
    response = client.messages.create(
        model=model,
        max_tokens=MAX_TOKENS,
        system=prompt,
        messages=[{"role": "user", "content": user_message(case)}],
        output_config={"effort": effort, "format": {"type": "json_schema", "schema": output_schema()}},
    )
    text = "".join(block.text for block in response.content if block.type == "text")
    prediction: Optional[dict[str, Any]] = None
    status = response.stop_reason
    if status == "end_turn":
        try:
            prediction = Extraction.model_validate_json(text).model_dump()
            status = "ok"
        except ValidationError:
            status = "invalid"
    return {
        "id": case["id"],
        "status": status,  # ok, invalid, or the stop reason: refusal, max_tokens, ...
        "prediction": prediction,
        "raw": text,
        "served_model": response.model,
        "request_id": getattr(response, "_request_id", None),
        "input_tokens": response.usage.input_tokens,
        "output_tokens": response.usage.output_tokens,
        "cost_usd": cost(model, response.usage.input_tokens, response.usage.output_tokens),
        "input_accepted_at": case["accepted_at"],
        "text_sha256": case["text_sha256"],
        "called_at": datetime.now(timezone.utc).isoformat(),
    }


def git_commit() -> Optional[str]:
    done = subprocess.run(["git", "rev-parse", "HEAD"], cwd=PROMPTS, capture_output=True, text=True)
    return done.stdout.strip() or None


def run(
    store: Store,
    cases: list[dict[str, Any]],
    *,
    prompt_name: str,
    model_spec: str,
    split: str,
    max_usd: float,
    client: Any = None,
    resume: Optional[str] = None,
    workers: int = 4,
) -> str:
    """Run every case and return the run id. Raises nothing for single-case failures."""
    model, effort = parse_model(model_spec)
    prompt = load_prompt(prompt_name)
    identity = {
        "prompt": prompt_name,
        "prompt_sha256": sha256(prompt),
        "schema_sha256": schema_sha(),
        "model": model,
        "effort": effort,
        "max_tokens": MAX_TOKENS,
        "split": split,
    }
    now = datetime.now(timezone.utc)
    if resume:
        run_id = resume
        meta = load_meta(store, run_id)
        changed = [k for k, v in identity.items() if meta[k] != v]
        if changed:
            raise SystemExit(f"Cannot resume {run_id}: {', '.join(changed)} changed. Start a new run.")
    else:
        run_id = f"{now:%Y%m%dT%H%M%S%f}-{prompt_name}-{model}-{effort}"
        meta = {
            **identity,
            "run_id": run_id,
            "started_at": now.isoformat(),
            "git_commit": git_commit(),
            "sdk_version": anthropic.__version__,
            "prompt_text": prompt,
        }
    folder = store.runs / run_id
    done = read_jsonl(folder / "results.jsonl")
    finished = {row["id"] for row in done}
    todo = [case for case in cases if case["id"] not in finished]
    budget = Budget(max_usd)
    client = client or make_client()
    meta["complete"] = False
    write_atomic(folder / "meta.json", json.dumps(meta, indent=1))
    write_lock = threading.Lock()

    def work(case: dict[str, Any]) -> None:
        reserve = worst_case(model, len(prompt) + len(user_message(case)))
        if not budget.reserve(reserve):
            return
        actual = 0.0
        try:
            row = call(client, model, effort, prompt, case)
            actual = row["cost_usd"]
            with write_lock:
                append_jsonl(folder / "results.jsonl", row)
        except anthropic.APIError as exc:
            # Plumbing failures are kept apart so they never count as model errors.
            with write_lock:
                append_jsonl(
                    folder / "errors.jsonl",
                    {"id": case["id"], "type": type(exc).__name__, "message": str(exc)[:500]},
                )
        finally:
            budget.settle(reserve, actual)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for future in [pool.submit(work, case) for case in todo]:
            future.result()

    results = read_jsonl(folder / "results.jsonl")
    meta["complete"] = {c["id"] for c in cases} <= {r["id"] for r in results}
    meta["cost_usd"] = sum(r["cost_usd"] for r in results)
    meta["served_models"] = sorted({r["served_model"] for r in results})
    write_atomic(folder / "meta.json", json.dumps(meta, indent=1))
    return run_id


def load_meta(store: Store, run_id: str) -> dict[str, Any]:
    path = store.runs / run_id / "meta.json"
    if not path.exists():
        raise SystemExit(f"No run {run_id!r}.")
    return json.loads(path.read_text(encoding="utf-8"))


def previous_run(store: Store, run_id: str) -> Optional[str]:
    """The latest complete run before this one, on the same split."""
    split = load_meta(store, run_id)["split"]
    earlier = sorted(p.name for p in store.runs.iterdir() if p.is_dir() and p.name < run_id)
    for name in reversed(earlier):
        meta = load_meta(store, name)
        if meta["split"] == split and meta["complete"]:
            return name
    return None
