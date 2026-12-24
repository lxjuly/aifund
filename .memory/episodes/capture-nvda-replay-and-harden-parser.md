---
id: capture-nvda-replay-and-harden-parser
type: episode
status: completed
created: 2026-12-23
---

# Capture NVDA Replay And Harden Parser

Captured the first real research output (NVDA, 2026-06-17) as a replay fixture,
and fixed two signal-parser defects found while doing so.

## Participants

- project steward
- Claude

## Inputs

- episode: run-nvda-research-pass
- goal: reliable-low-cost-paper-trading

## Outputs

- Replay case `nvda_2026_06_17_buy`.
- Rating extraction accepts markdown variants and refuses ambiguous text.
- Percentage confidence is scaled correctly (15% was read as 1.0).
- Parser regression cases; suite green at 36 tests.

## Transitions

- accept-signal-parser-fails-closed
- complete-nvda-replay-capture
