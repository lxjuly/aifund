# v1 (ac8ff94d) on claude-haiku-5-5@medium

Run `20261227T042126006659-v1-claude-haiku-5-5-medium`, split `dev`, 15 of 15 labeled filings, $0.03.

| Field | Accuracy | 95% range | Always-guess-most-common | Wrong | Missed | Invented | Bar |
|---|---|---|---|---|---|---|---|
| period_end | 100.0% (15/15) | 80%-100% | 53% | 0 | 0 | 0 | 98% met |
| revenue_usd_m | 100.0% (15/15) | 80%-100% | 7% | 0 | 0 | 0 | 98% met |
| eps_gaap | 100.0% (15/15) | 80%-100% | 7% | 0 | 0 | 0 | 98% met |
| eps_adjusted | 100.0% (15/15) | 80%-100% | 27% | 0 | 0 | 0 | 95% met |
| guidance_direction | 73.3% (11/15) | 48%-89% | 53% | 4 | 0 | 0 | 85% NOT met |

Every field correct: 11/15.

## Compared with v1 (ac8ff94d) on claude-haiku-5-5@medium

Run `20261227T041536420359-v1-claude-haiku-5-5-medium`, on the 15 filings both runs answered. A p-value above 0.05 means the
change could easily be chance.

| Field | Improved | Broke | p |
|---|---|---|---|
| period_end | 0 | 0 | 1.00 |
| revenue_usd_m | 0 | 0 | 1.00 |
| eps_gaap | 0 | 0 | 1.00 |
| eps_adjusted | 0 | 0 | 1.00 |
| guidance_direction | 0 | 1 | 1.00 |

**The field definitions changed between these runs**, not only the prompt or model.

### Broke

- DE-0001104659-26-098904 `guidance_direction`: label 'raised', got 'lowered'

## All mistakes

- WFC-0000072971-26-000288 `guidance_direction`: label 'none', got 'new'
- DE-0001104659-26-098904 `guidance_direction`: label 'raised', got 'lowered'
- LLY-0000059478-26-000077 `guidance_direction`: label 'mixed', got 'raised'
- CSCO-0000858877-26-000106 `guidance_direction`: label 'raised', got 'new'
