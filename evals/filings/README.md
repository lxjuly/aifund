# Filing extraction eval

Measures how well a prompt and model read quarterly earnings press releases. This
is layer 1 of the experiment in
[llm-trading-experiment.md](../../docs/task-specs/llm-trading-experiment.md).

Run everything from the repository root.

## 1. Collect

```bash
export SEC_CONTACT=<email to give SEC>
uv run python -m evals.filings collect
```

SEC refuses automated downloads that carry no contact address. It is sent only to
SEC. By default this takes the two latest earnings releases since 2026-07-01 for
each company in `universe.txt`. Running it again adds only new filings.

## 2. Label

```bash
uv run python -m evals.filings label
```

Label only what the text states, and type `n/a` for a value it does not give. The
page never shows model output. The field definitions are in `schema.py`, and the
model gets the same wording. Changing a definition means reviewing the labels.

To label from another device, use the hosted page (private to its owner):
https://claude.ai/artifact/2zm4zCMGd9S6PYP9fjhrVd. It links to each release on
SEC's site and saves to its own storage. Claude reads the `labels` collection from
there, writes it as JSON lines and runs `import-labels <file>`. A label that is newer
in the project is kept. `remote-page <file>` rebuilds the page, for example after
collecting more filings or changing a definition.

Labels can also start as drafts in `drafts.json`, which a person reviews on the hosted
page. `official.py` reads the quarter end, revenue and GAAP EPS from SEC's structured
data, with no model involved. Claude drafts adjusted EPS and guidance with quotes that
are checked against the filing. Each label records its `sources`. On blind filings the
person answers guidance before seeing the suggestion (`guidance_blind`), which shows how
often the two differ. Drafts are never scored.

`compare-drafts --prompt v1 --model claude-haiku-5-5` asks a second model about the
unlabeled `dev` drafts (add `--max-usd` to send) and marks which drafts to review: close
calls, disagreements, and a random blind sample of the rest. `holdout` drafts are never
sent; only their close calls and a random sample are reviewed. Answers go to
`data/draft_checks/`, apart from scored runs. Labels accepted without a review lean on
Claude's own reading, so guidance scores on them flatter Claude models.

About 30% of companies are held back as `holdout`; the rest are `dev`.
`status` shows the counts.

## 3. Evaluate

```bash
uv run python -m evals.filings eval --prompt v1 --model claude-opus-5-6@low
```

This prints a cost estimate and sends nothing. Add `--max-usd 5` to run it. The run
stops before a call that could pass the cap; continue it with `--resume <run>`.
The report shows accuracy per field, then what improved or broke since the last
complete run on the same split. Use `--against <run>` to pick another run.

Calls use the `ant auth login` sign-in when there is one, otherwise `ANTHROPIC_API_KEY`.

To try a new prompt, add `prompts/v2.txt`. Tune on `dev` only. Use
`--split holdout` for a final check: each use is counted, and its report hides
individual mistakes.

To set the accuracy needed to move on, create `data/bar.json` before the first run,
for example `{"revenue_usd_m": 0.98}`.

## How it scores

- Revenue matches within 0.1% (at least $0.5 million); EPS to the cent; dates and
  guidance exactly.
- Refused, cut-off and invalid answers count as incorrect. API errors do not; they
  leave the run incomplete.
- Each run in `data/runs/` stores the prompt text and hash, field-definition hash,
  model requested and served, effort, code commit, and each filing's text hash and
  public timestamp.

## Limits

- Models may remember filings from before their training cutoff. That can flatter
  extraction scores, and it rules those filings out as evidence for layer 2.
- With 100 labels, a score of 90% has a range of about 83% to 94%, so small
  differences between runs mean little.
- Filings from one company are alike, so the real uncertainty is somewhat larger.
