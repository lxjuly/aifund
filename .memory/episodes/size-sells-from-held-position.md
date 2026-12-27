---
id: size-sells-from-held-position
type: episode
status: completed
created: 2026-12-23
---

# Size Sells From Held Position

Fixed sell sizing in `RiskPolicy`, which had used cash-based buying limits.

## Participants

- project steward
- Claude

## Outputs

- Sell notional follows [[size-sells-from-held-position-decision]].
- Sells against short or zero-value positions are rejected.
- Six risk-policy harness cases.

## Transitions

- complete-sell-sizing-fix
