---
id: strategy-neutral-pipeline-first
type: decision
status: accepted
---

# Build A Strategy-Neutral Pipeline First

AIfund builds the pipeline for testing any strategy before continuing with the LLM
strategy. The LLM agents become one strategy among rules and ML models.

The structure follows *Machine Learning for Algorithmic Trading*. The design is a
draft in `docs/system-specs/strategy-pipeline.md`; its open decisions are not
settled by this record.

## Consequences

- The pending LLM test run is paused. It also needs a new Anthropic API key.
- [[execution-safety-boundaries]] and [[execution-outside-debate-graph]] still hold.
