---
id: block-trades-without-confidence
type: decision
status: accepted
---

# Block Trades Without A Confidence

A buy or sell whose confidence is missing or unreadable is rejected by the risk
policy. Holds are unaffected, because they place no order.

## Rationale

The minimum-confidence check was skipped when no confidence was stated. That
guessed in favor of trading, which conflicts with [[signal-parser-fails-closed]].

## Consequences

- The portfolio manager prompt does not ask for a confidence yet, so its decisions
  are normally blocked until it does. The captured NVDA run (2026-06-17) is one.
- A bare number above 1, such as "Confidence: 70", counts as unreadable.
