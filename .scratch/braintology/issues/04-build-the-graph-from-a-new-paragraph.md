# 04: Build the graph from a new paragraph

**What to build:** Finish a paragraph and ask a later question that cites the new claim extracted by the construction agent.

**Blocked by:** [03 Ask memory and follow a citation](03-ask-memory-and-follow-a-citation.md)

**Status:** resolved

- [x] Process newly finished prose through a durable background worker with configurable batching and input budgets. Use earlier prose as reference and anchor any split sections to their original paragraph.
- [x] Stage tool changes and publish validated claims with stable evidence, attribution, and link submission dates. Retrying or restarting a run avoids duplicate claims. Inline questions and answers stay outside construction inputs.
- [x] Demonstrate the full path from writing an unambiguous paragraph to receiving a cited answer based on its claim.

[First-release spec](../spec.md) · [Ingestion design](../ingestion-queue.md) · [Graph claims](../graph-claims.md)

## Comments

2026-12-19 — Implemented the durable construction queue with bounded input and staged graph publication. Verified recovery, exact paragraph anchors, and live construction followed by cited recall.
