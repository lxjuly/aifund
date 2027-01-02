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

- The portfolio manager prompt asks for a confidence from 0 to 1 after the rating.
  Decisions captured before that, such as NVDA (2026-06-17), state none and are
  blocked.
- The number is the model's own estimate and has not been checked against results,
  so the minimum is only a rough filter.
- Only a number stated at the first "Confidence" label counts. "Confidence: high"
  followed by a numbered list is unreadable, where it was once read as 1.0.
- A bare number above 1, such as "Confidence: 70", counts as unreadable.
