---
id: aifund-current-plan
type: plan
status: active
projection: task-planning
---

# AIfund Current Plan

This plan is a projection over AIfund project memory. It ports
`docs/task-specs/backlog.md` into task records grounded in memory primitives.

## Active

### Label filings for the extraction eval

- id: label-filing-eval
- status: proposed
- why: The layer 1 harness has 172 real filings and needs about 100 labels.
- next action: 22 usable labels (15 dev, 7 holdout). 80 more filings are drafted. The
  steward reviews 37 of them on the hosted page linked in `evals/filings/README.md`: 18
  dev disputes or close calls, 9 holdout close calls, 10 random blind checks. Then import
  them, compare the blind answers, and only if those agree accept the other 43 drafts,
  marked as not reviewed. Accepting them needs a small command that does not exist yet.
  `bar.json` was set 2026-12-26, before the first run. First Haiku run (prompt v1): all
  numbers right on 15 dev filings, guidance 12 of 15, then 11 of 15 after the rule that
  dividends and buybacks are not guidance.
- related memory:
  - goal: llm-trading-experiment
  - episode: build-filing-extraction-eval

### Deep-research the sell candidates (sell-side funnel)

- id: research-sell-candidates
- status: proposed
- why: The rating shortlists sells cheaply; the debate graph can confirm them, the
  sell-side mirror of the discovery funnel.
- next action: Feed `rate_holdings.py` sell/trim names into the research graph for
  a final verdict. Needs a model backend.
- related memory:
  - goal: portfolio-sell-review
  - decision: holdings-sell-rating

### Wire the discovery shortlist into research (funnel stage two)

- id: wire-discovery-into-research
- status: proposed
- why: The screener shortlists candidates but nothing yet feeds them into the
  debate graph. Closing the funnel makes "what to buy" end-to-end.
- next action: Take the top-N shortlist from `screen_candidates.py` and run the
  research graph per name, then rank the resulting buy decisions. Needs a model
  backend (Anthropic key or Thunder + Ollama).
- related memory:
  - goal: equity-discovery
  - decision: discovery-funnel-multifactor-screener
  - decision: anthropic-research-backend

### Broaden and harden the screener

- id: broaden-screener
- status: proposed
- why: The first screen uses a curated 30-name universe and best-effort
  fundamentals.
- next action: Support a larger universe (for example index membership), add
  liquidity filters, and make value/quality fetch more robust.
- related memory:
  - decision: discovery-funnel-multifactor-screener

### Wire Robinhood quotes into pre-trade context

- id: wire-robinhood-quotes
- status: proposed
- why: `RobinhoodQuoteSource` exists but nothing consumes it yet; the risk policy
  already accepts a `QuoteSnapshot` for spread checks.
- next action: Optionally feed `RobinhoodQuoteSource.get_quote` into the runner's
  pre-trade quote, behind config, defaulting off. Add a real MCP caller only with
  steward approval (account setup).
- related memory:
  - decision: adopt-robinhood-mcp-readonly
  - decision: execution-outside-debate-graph

## Proposed

### Design the Moomoo OpenAPI broker adapter

- id: design-moomoo-adapter
- status: proposed
- why: Moomoo simulated is the default broker but no adapter exists yet (backlog
  TA-008).
- next action: Design the Moomoo adapter interface against the existing broker
  shape (`get_account`, `get_positions`, `submit_order`); document OpenD runtime
  assumptions.
- related memory:
  - decision: moomoo-simulated-default-broker
  - decision: execution-outside-debate-graph

### Verify the Cloudflare Pages web build

- id: verify-web-build
- status: proposed
- why: The Astro scaffold exists but the build is unverified (backlog TA-010).
  npm is available on the current machine, so this is unblocked here.
- next action: Run `npm install` and `npm run build` under `apps/web`; fix
  errors; sanity-check pages.
- related memory:
  - decision: cloudflare-pages-public-site

## Done

### Size sells from the held position

- id: fix-sell-sizing
- status: done
- why: Sells were capped by cash and buying power instead of the position held.
- related memory:
  - goal: portfolio-sell-review
  - decision: size-sells-from-held-position-decision
  - episode: size-sells-from-held-position

### Capture the NVDA run into replay fixtures

- id: capture-nvda-replay
- status: done
- why: Real outputs in the replay corpus are the safety layer for autonomous work
  (backlog TA-002). Also closes `capture-first-replay-fixture`.
- related memory:
  - episode: capture-nvda-replay-and-harden-parser
  - decision: signal-parser-fails-closed

### Add position context to the sell-rating

- id: sell-rating-position-context
- status: done
- why: A real portfolio has weights and cost basis; "what to sell" is sharper with
  position size and unrealized gain or loss.
- related memory:
  - decision: holdings-sell-rating
  - decision: incorporate-optional-position-context-into-holdings-sell-rating
  - episode: add-position-context-to-sell-rating
  - experiment: chronelle-local-agent-e2e-dogfood-on-aifund-position-context-task

### Build the holdings sell-rating

- id: build-holdings-sell-rating
- status: done
- why: The steward holds a portfolio and wanted to rate each stock to find what
  to sell.
- related memory:
  - goal: portfolio-sell-review
  - decision: holdings-sell-rating
  - episode: build-holdings-sell-rating

### Run the first Anthropic-backed research pass

- id: run-anthropic-research-pass
- status: done
- why: Proving a real deep-research run on a reachable backend was the milestone
  for the near-term goal.
- related memory:
  - episode: run-nvda-research-pass
  - decision: anthropic-research-backend

### Build the discovery screener

- id: build-discovery-screener
- status: done
- why: TradingAgents analyzes a given ticker but could not surface candidates;
  the steward wanted to try the "what to buy" use case.
- related memory:
  - goal: equity-discovery
  - decision: discovery-funnel-multifactor-screener
  - episode: build-discovery-screener

### Build the Robinhood read-only data source

- id: build-robinhood-readonly-source
- status: done
- why: The Robinhood MCP question resolved to a read-only data source, which
  needed an implementation.
- related memory:
  - episode: build-robinhood-readonly-source
  - decision: adopt-robinhood-mcp-readonly

### Resolve the Robinhood MCP question

- id: resolve-adopt-robinhood-mcp
- status: done
- why: The choice of whether and how to use Robinhood's MCP was open and affected
  broker and data strategy.
- related memory:
  - decision: adopt-robinhood-mcp-readonly
  - episode: resolve-robinhood-mcp-question
  - question: adopt-robinhood-mcp

### Bootstrap AIfund project memory

- id: bootstrap-aifund-project-memory
- status: done
- why: AIfund needed shared organizational memory under the Chronelle ontology.
- related memory:
  - episode: bootstrap-aifund-project-memory
  - episode: investigate-robinhood-mcp
