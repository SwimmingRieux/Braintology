# 03: Ask memory and follow a citation

**What to build:** Ask a standalone question from the editor and verify the cited answer against a synthetic diary and seeded graph.

**Blocked by:** [02 Write, save, and reopen a diary note](02-write-save-and-reopen-a-diary-note.md)

**Status:** resolved

- [x] Open the prompt composer through the agreed inline markers or Ask memory. Edit, confirm, or cancel the prompt.
- [x] Return an answer using read-only retrieval from the seeded graph. Keep the question and answer in a collapsible block and provide a clear result when evidence is insufficient.
- [x] Open a citation at the saved passage and return to the writing position. Tests verify that the answer uses the submitted prompt and only valid source references.

[First-release spec](../spec.md) · [Interface design](../ui-design.md) · [Evaluation plan](../evaluation-plan.md)

## Comments

2026-12-19 — Implemented confirmed inline questions, durable collapsible answers, and linked citations. Verified live ArcadeDB and Ollama recall, exact source navigation, and return to the writing caret.
