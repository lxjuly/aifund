"""Filing extraction eval. See evals/filings/README.md."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

from . import drafts, edgar, remote, report, runner
from .label import make_server
from .store import DEFAULT_ROOT, Store, append_jsonl, read_jsonl, write_atomic


def status(store: Store) -> None:
    docs, labels = list(store.iter_documents()), store.labels()
    for split in ("dev", "holdout"):
        mine = [d for d in docs if d["split"] == split]
        states = Counter(labels[d["id"]]["status"] for d in mine if d["id"] in labels)
        print(f"{split}: {len(mine)} collected, {states['ok']} labeled, {states['unsure']} unsure, {states['skip']} skipped")
    runs = sorted(p.name for p in store.runs.glob("*") if p.is_dir())
    print(f"runs: {len(runs)}" + "".join(f"\n  {r}" for r in runs[-10:]))


def evaluate(store: Store, args: argparse.Namespace) -> None:
    model, _ = runner.parse_model(args.model)
    prompt = runner.load_prompt(args.prompt)
    cases = store.labeled_cases(args.split)
    if not cases:
        raise SystemExit(f"No labeled {args.split} filings yet. Run collect, then label.")
    guess = runner.estimate(model, prompt, cases)
    print(f"{len(cases)} {args.split} filings: about ${guess['expected']:.2f}, at most ${guess['worst']:.2f}.")
    if args.max_usd is None:
        print("Nothing was sent. Add --max-usd to run it; spending stops at that amount.")
        return
    if args.split == "holdout":
        append_jsonl(
            store.holdout_log,
            {"at": datetime.now(timezone.utc).isoformat(), "prompt": args.prompt, "model": args.model, "resume": args.resume},
        )
    run_id = runner.run(
        store, cases, prompt_name=args.prompt, model_spec=args.model, split=args.split,
        max_usd=args.max_usd, resume=args.resume,
    )
    show(store, run_id, args.against)


def compare_drafts(store: Store, args: argparse.Namespace) -> None:
    """Get a second opinion on unlabeled dev drafts, then mark which ones to review.

    Kept in data/draft_checks/, apart from scored runs: drafts are not labels.
    """
    labels, docs = store.labels(), {d["id"]: d for d in store.iter_documents()}
    todo = {i: d for i, d in store.drafts().items() if i not in labels}
    cases = [docs[i] for i in todo if docs[i]["split"] == "dev"]
    model, _ = runner.parse_model(args.model)
    guess = runner.estimate(model, runner.load_prompt(args.prompt), cases)
    print(f"{len(cases)} dev drafts: about ${guess['expected']:.2f}, at most ${guess['worst']:.2f}.")
    if args.max_usd is None:
        print("Nothing was sent. Add --max-usd to run it; spending stops at that amount.")
        return
    side = Store(store.root)
    side.runs = store.root / "draft_checks"
    run_id = runner.run(side, cases, prompt_name=args.prompt, model_spec=args.model, split="dev",
                        max_usd=args.max_usd, resume=args.resume)
    if not runner.load_meta(side, run_id)["complete"]:
        raise SystemExit(f"Incomplete. Run again with --resume {run_id}.")
    answers = {r["id"]: r["prediction"] for r in read_jsonl(side.runs / run_id / "results.jsonl")}
    chosen = drafts.choose_review(todo, {i: docs[i]["split"] for i in todo}, answers, model.split("-")[1].title(),
                                  {"dev": args.sample_dev, "holdout": args.sample_holdout})
    write_atomic(store.drafts_path, json.dumps({**store.drafts(), **chosen}, indent=1) + "\n")
    counts = Counter((docs[i]["split"], d["review"] or "not shown") for i, d in chosen.items())
    print(f"Cost ${runner.load_meta(side, run_id)['cost_usd']:.3f}. " + ", ".join(f"{s} {w}: {n}" for (s, w), n in sorted(counts.items())))


def show(store: Store, run_id: str, against: str | None) -> None:
    text = report.build(store, run_id, against or runner.previous_run(store, run_id))
    path = store.runs / run_id / "report.md"
    write_atomic(path, text)
    print(f"\n{text}\nSaved to {path}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m evals.filings", description=__doc__)
    parser.add_argument("--data", type=Path, default=DEFAULT_ROOT, help="data folder")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("collect", help="download earnings releases from SEC EDGAR")
    p.add_argument("--since", default="2026-07-01", help="earliest filing date")
    p.add_argument("--per-company", type=int, default=2)
    p.add_argument("--tickers", nargs="*", help="default: universe.txt")

    p = sub.add_parser("label", help="label filings in the browser")
    p.add_argument("--port", type=int, default=8765)

    p = sub.add_parser("remote-page", help="write a labeling page to host elsewhere")
    p.add_argument("output", type=Path)

    p = sub.add_parser("import-labels", help="import labels saved by the hosted page")
    p.add_argument("rows", type=Path, help="JSON lines, each with id and data")

    sub.add_parser("status", help="show progress")

    p = sub.add_parser("eval", help="run a prompt and model, score it, compare with the last run")
    p.add_argument("--prompt", required=True, help="file name in prompts/, without .txt")
    p.add_argument("--model", required=True, help="model or model@effort")
    p.add_argument("--split", choices=["dev", "holdout"], default="dev")
    p.add_argument("--max-usd", type=float, help="spending cap; without it, only the estimate is shown")
    p.add_argument("--against", help="run to compare with (default: the last complete run)")
    p.add_argument("--resume", help="finish an incomplete run")

    p = sub.add_parser("compare-drafts", help="ask a model about unlabeled dev drafts and pick which to review")
    p.add_argument("--prompt", required=True)
    p.add_argument("--model", required=True)
    p.add_argument("--max-usd", type=float)
    p.add_argument("--resume")
    p.add_argument("--sample-dev", type=int, default=6, help="random checks among drafts nobody disputes")
    p.add_argument("--sample-holdout", type=int, default=4)

    p = sub.add_parser("report", help="rebuild a report without calling a model")
    p.add_argument("run")
    p.add_argument("--against")

    args = parser.parse_args(argv)
    load_dotenv(Path(__file__).resolve().parents[2] / ".env.local")
    store = Store(args.data)
    if args.command == "collect":
        tickers = [t.upper() for t in args.tickers] if args.tickers else edgar.load_universe()
        print(f"Added {edgar.Edgar().collect(store, tickers, args.since, args.per_company)} filings.")
    elif args.command == "label":
        server = make_server(store, args.port)
        print(f"Label at http://127.0.0.1:{server.server_address[1]} (Ctrl-C to stop)")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    elif args.command == "remote-page":
        write_atomic(args.output, remote.build_page(store))
        print(f"Wrote {args.output}")
    elif args.command == "import-labels":
        print(remote.import_labels(store, read_jsonl(args.rows)))
    elif args.command == "status":
        status(store)
    elif args.command == "eval":
        evaluate(store, args)
    elif args.command == "compare-drafts":
        compare_drafts(store, args)
    else:
        show(store, args.run, args.against)


if __name__ == "__main__":
    main()
