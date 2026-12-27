# v1 (ac8ff94d) on claude-haiku-5-5@medium

Run `20261227T041536420359-v1-claude-haiku-5-5-medium`, split `dev`, 15 of 15 labeled filings, $0.03.

| Field | Accuracy | 95% range | Always-guess-most-common | Wrong | Missed | Invented | Bar |
|---|---|---|---|---|---|---|---|
| period_end | 100.0% (15/15) | 80%-100% | 53% | 0 | 0 | 0 | 98% met |
| revenue_usd_m | 100.0% (15/15) | 80%-100% | 7% | 0 | 0 | 0 | 98% met |
| eps_gaap | 100.0% (15/15) | 80%-100% | 7% | 0 | 0 | 0 | 98% met |
| eps_adjusted | 100.0% (15/15) | 80%-100% | 27% | 0 | 0 | 0 | 95% met |
| guidance_direction | 80.0% (12/15) | 55%-93% | 53% | 3 | 0 | 0 | 85% NOT met |

Every field correct: 12/15.

No earlier complete run on this split to compare with.

## All mistakes

- WFC-0000072971-26-000288 `guidance_direction`: label 'none', got 'new'
- LLY-0000059478-26-000077 `guidance_direction`: label 'mixed', got 'raised'
- CSCO-0000858877-26-000106 `guidance_direction`: label 'raised', got 'new'
