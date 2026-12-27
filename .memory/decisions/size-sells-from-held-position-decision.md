---
id: size-sells-from-held-position-decision
type: decision
status: accepted
---

# Size Sells From The Held Position

A sell that reduces a long position is capped by that position's market value and
the per-trade notional limit. Cash, buying power, and portfolio allocation limit
new exposure, so they do not apply.

## Consequences

- Sells work when the account holds no cash, and cannot be sized above the
  position's reported value.
- Exiting a position larger than the per-trade limit takes several runs.
- Orders are still dollar-based, so an exact full exit is not guaranteed.
