# 07: Retrieve evidence across the graph

**What to build:** Ask questions that need semantic matches, dates, and links between entities, and get answers that cite supporting passages.

**Blocked by:** [03 Ask memory and follow a citation](03-ask-memory-and-follow-a-citation.md)

**Status:** resolved

- [x] Retrieve evidence with lexical search, embedding search, and bounded graph traversal. Support a path lookup and constrain the results returned to the answer agent.
- [x] Verify a historical question, a multi-source question, and a question the archive cannot answer. Keep impressions tied to their author and occasion.
- [x] Compare lexical, hybrid, and graph-assisted retrieval using the same representative questions and expected sources.

[First-release spec](../spec.md) · [Evaluation plan](../evaluation-plan.md)

## Comments

2026-12-19 — Implemented lexical and semantic retrieval, bounded graph expansion, and path queries. Compared retrieval modes on shared fixture questions and verified historical, multi-source, and insufficient-evidence answers. [Evaluation results](../evaluation-results.md)
