# Braintology first release

Status: resolved

## Problem Statement

I write about work, relationships, decisions, experiences, and ideas in a diary. When a similar situation comes up, I want to find what I wrote and what I knew at the time. Prefix search helps when I remember the words, but I want to be able to ask a question in the middle of writing and see the evidence behind the answer. I also need a way to resolve ambiguous references and correct what the memory inferred.

## Solution

Braintology is a self-hosted web diary with a note tree, a rich-text editor, and a right sidebar for clarifications. An ontology construction agent uses completed diary paragraphs to build a graph of people, things, ideas, and their relationships. A separate read-only agent answers standalone questions in the editor with citations. The first release includes a claim inspector for checking and correcting the memory. The following milestone adds the full graph browser and an editor for searchable OntoDocuments attached to entities.

## User Stories

1. As a diary author, I want to create and find notes from a folder tree so that writing a new entry is quick.
2. As a diary author, I want title search and matching text excerpts so that I can get back to a note without browsing folders.
3. As a diary author, I want rich-text formatting and keyboard shortcuts so that I can write long entries comfortably.
4. As a diary author, I want drafts to autosave and restore so that I can leave a paragraph unfinished and resume it later.
5. As a diary author, I want a clear distinction between the editable paragraph and finished paragraphs so that I know when my wording becomes final.
6. As a diary author, I want a soft line break to keep my paragraph editable so that I control what becomes a completed paragraph.
7. As a diary author, I want construction to run in the background so that I can write several paragraphs without waiting for the model.
8. As a diary author, I want construction to use earlier prose to interpret the new paragraph so that references such as “he” and “that project” can be resolved.
9. As a diary author, I want clear claims to reach memory while ambiguous ones wait so that an unanswered question does not hold up unrelated information.
10. As a diary author, I want clarification cards to show the passage and distinguishing details for each candidate so that I can tell which person or project I meant.
11. As a diary author, I want to choose a candidate, write my own answer, or leave a question unanswered so that I can decide how much to clarify.
12. As a diary author, I want to reopen the sidebar and pick up a clarification after I return to the note so that I can answer on my own time.
13. As a diary author, I want later paragraphs to benefit from relevant earlier clarifications so that I can write naturally across an entry.
14. As a diary author, I want any new detail I supply in a clarification to be cited to that reply so that I can check where it came from.
15. As a diary author, I want memory to preserve the dates and attribution of my impressions so that a later answer recalls the perspective I recorded then.
16. As a diary author, I want the date a link entered the graph and any dates about the relationship to be visible so that I can distinguish what happened from when it was recorded.
17. As a diary author, I want transfers and changed circumstances to leave a history so that I can ask both what is current and what was true earlier.
18. As a diary author, I want to submit a standalone question with the `@llm` markers or an Ask memory control so that I can consult memory without leaving the editor.
19. As a diary author, I want to review, edit, or cancel the submitted question so that the model receives the wording I intend.
20. As a diary author, I want a collapsible answer that stays in the note so that I can revisit it while preserving the flow of the diary.
21. As a diary author, I want an answer to identify missing or conflicting evidence so that I can distinguish recall from inference.
22. As a diary author, I want to open a citation at the exact source passage and return to my writing position so that I can verify claims without losing my place.
23. As a diary author, I want to inspect and correct a mistaken graph claim so that future answers use the correction while I can still read my original diary entry.
24. As a diary author, I want to finish these tasks with a keyboard and on a narrow screen so that I can write and recall comfortably across devices.
25. As the person running Braintology, I want local generation and embeddings by default so that the real diary can stay on my machine.
26. As the person running Braintology, I want to configure the generation and embedding providers independently so that I can choose a local model, Gemini, or an OpenAI-compatible endpoint as appropriate.
27. As the person running Braintology, I want to change embedding models while the current index stays usable so that search remains available during the transition.
28. As the person developing Braintology, I want reusable synthetic diary fixtures so that I can see what changed when I swap models, prompts, or retrieval methods.

## Implementation Decisions

- **Writing and sidebar.** Completed diary paragraphs are append-only. Autosave preserves the active draft, soft line breaks keep it editable, and Enter that finishes a nonempty paragraph commits it. The on-demand right sidebar is docked beside the writing column on wide screens and presented as a drawer on narrow screens. Incoming questions update an indicator without opening the panel or taking focus. Cards link to their passages, and answers and citations preserve the reading position.
- **Input and worker.** Persist paragraph completion with pending work. One worker consumes contiguous groups in order. Set the batch cap and complete input budget alongside the construction model settings. Prioritize new prose, add relevant earlier prose as reference, and split oversized paragraphs into sections anchored to the original. Construction inputs are author-written diary prose and relevant clarifications. Earlier prose alone supplies context for interpreting the target, and new claims are grounded in the target paragraphs or the author's clarification.
- **Agent and tool boundaries.** The worker observes a validated outcome. The runtime manages the model loop and dispatches tools through their declared interfaces. Construction tools stage changes per run. Publish verified changes after validation and use stable operation identifiers to avoid repeating side effects on retries. A run can finish with an open clarification while other work continues. On reply, resume with the original passage, the question, and relevant replies. Save independently supported claims and hold only the claims that depend on the unresolved reference.
- **Graph and evidence.** Use stable entity identities, several labels per entity, a small vocabulary of relationship types, and searchable claim descriptions. Every link carries its submission date. Optional relationship dates preserve their original precision. Keep citations, attribution, and the context of impressions. New events can supersede earlier states for present-tense recall while preserving history. Corrections change which claim is eligible for future recall and preserve the original source.
- **Inline questions and retrieval.** Confirm the prompt before running the read-only answer agent. Each question starts with the submitted prompt. The runtime retrieves context through bounded tools and validates cited source identifiers before displaying the answer. Evaluate lexical search, semantic search, and shallow graph expansion on the same fixtures, including an explicit path query where useful. Keep the question and answer in a collapsible editor block distinct from diary prose. Return usable evidence when available and express uncertainty when support is missing.
- **Providers and indexing.** Separate generation from embedding configuration. Default real diary processing to local providers and require explicit configuration for hosted providers. Normalize tool-call and structured-output behavior at the provider boundary. Maintain the active embedding model and its matching index during rebuilds, then switch the pair together.
- **Database selection.** Use ArcadeDB for the first release. The spike passed lexical, vector, and hybrid retrieval, bounded graph expansion, a path query, typed dates, and evidence lookup on a synthetic diary. The prototype validated interaction alternatives using simulated state only. [Database decision](../../docs/adr/0005-use-arcadedb-for-the-first-release.md) · [ArcadeDB spike](arcadedb-spike.md)

## Testing Decisions

- Exercise deterministic workflows through normal app entry points or their public application interfaces. Check observable results across writing, persistence, clarification, answers and citations, corrections, recovery after interruption, and embedding-index replacement.
- Replay the same fixtures through the construction and recall interfaces with live models. Test construction against an expected graph, recall against a known-good graph, and both together. Score required and prohibited claims, ambiguity handling, retrieval of supporting sources, exact citation targets, attribution, and uncertainty. Compare meanings and evidence without requiring identical wording.
- Run deterministic workflow tests on every change. Run the comprehensive live-model suite before a release and when prompts, models, or retrieval change. Use varied independent diaries with different entities and relationships, and compare lexical, hybrid, and graph-assisted retrieval where applicable.
- Check the UI flow on desktop and narrow viewports with keyboard operation and assistive-technology feedback. Walk through continuing to write as a question arrives, answering after reopening the note, following a citation and returning, and correcting a claim. The current workspace has a simulated UI prototype and a synthetic database spike but no established application test suite.

## Out of Scope

- The following milestone covers the full graph explorer, the entity detail view for authoring OntoDocuments, and end-user search across those documents. First-release evaluation fixtures can still exercise OntoDocuments as retrieval sources.
- Import from another diary or Trilium is a separate decision.
- User-defined relationship schemas are a separate decision. The first release uses a stable shared vocabulary for relationship types.

## Further Notes

The interface brief, evaluation plan, ingestion design, and architecture decisions record the rationale behind the first release. The reachable demo should cover independent claims and unresolved references in the same paragraph, a clarification that adds evidence, a temporal question, and a correction that changes a later answer.
