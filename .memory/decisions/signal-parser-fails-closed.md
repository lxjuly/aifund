---
id: signal-parser-fails-closed
type: decision
status: accepted
---

# Signal Parser Fails Closed

The execution signal parser accepts only an explicitly stated rating. Missing,
listed, or conflicting ratings raise `ValueError`, so no order is derived.

## Rationale

The previous fallback took the first rating word anywhere in the text. Real model
output (`## 1. Rating: **Buy**`) missed the strict patterns and relied on that
fallback, so a Sell decision that mentioned "buy" earlier parsed as a buy.

## Consequences

- An unusual output format now stops a run instead of guessing.
- Supports [[execution-outside-debate-graph]].
