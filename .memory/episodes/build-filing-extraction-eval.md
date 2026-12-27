---
id: build-filing-extraction-eval
type: episode
status: completed
created: 2026-12-23
---

# Build Filing Extraction Eval

Built the layer 1 harness in `evals/filings/` for [[llm-trading-experiment]]:
SEC collector, labeling page, runner with a dollar cap, scorer and run comparison.

## Participants

- project steward
- Claude

## Outputs

- `python -m evals.filings` with collect, label, status, eval and report.
- Offline tests in `tests/test_filing_evals.py`.
- 172 releases collected on 2026-12-23 (86 companies, two each): 124 dev, 48
  holdout. Two are not earnings releases (ABBV-0001551152-26-000030 and
  TSLA-0001628280-26-064366); skip them when labeling.
- The steward accepted the five fields in `schema.py`. No labels or model runs yet.

## Transitions

- create-llm-trading-experiment-goal
