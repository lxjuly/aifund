---
id: strategy-neutral-pipeline-first
type: decision
status: accepted
---

# Build A Strategy-Neutral Pipeline First

AIfund builds the pipeline for testing any strategy before continuing with the LLM
strategy. The LLM agents become one strategy among rules and ML models.

The structure follows *Machine Learning for Algorithmic Trading*. The design is in
`docs/system-specs/strategy-pipeline.md`.

## Settled With It

- Strategies are first tested on the nine original sector ETFs, because the stored
  stocks were picked knowing they did well.
- The confidence rule in [[block-trades-without-confidence]] will apply only to the
  LLM strategy. The code still applies it to every trade until the risk step is built.

## Consequences

- The pending LLM test run is paused. It also needs a new Anthropic API key.
- [[execution-safety-boundaries]] and [[execution-outside-debate-graph]] still hold.
