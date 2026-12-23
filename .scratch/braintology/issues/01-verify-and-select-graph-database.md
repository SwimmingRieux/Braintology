# 01: Verify and select the graph database

**What to build:** Run the synthetic database spike and record the database choice for Braintology.

**Blocked by:** None (can start immediately)

**Status:** resolved

- [x] Exercise ArcadeDB with the synthetic diary. Verify keyword and vector search, bounded graph expansion, a two-hop path, independent link dates, and a citation back to diary prose.
- [x] Record the runtime version, configuration, workload, idle memory, and peak memory. If ArcadeDB cannot be run or fails, document the blocker or failure and use evidence from a viable candidate to guide the decision.
- [x] Review the evidence with the project owner and record the chosen database and trade-offs before closing this ticket.

[First-release spec](../spec.md) · [ArcadeDB spike](../arcadedb-spike.md) · [Database decision](../../../docs/adr/0005-use-arcadedb-for-the-first-release.md)

## Comments

2026-12-19 — ArcadeDB 26.12.1 passed all fixture checks on two fresh containers. The [spike report](../arcadedb-spike.md) records the measurements and remaining verification. The project owner selected ArcadeDB for the first release and the trade-offs are recorded in [ADR 0005](../../../docs/adr/0005-use-arcadedb-for-the-first-release.md).
