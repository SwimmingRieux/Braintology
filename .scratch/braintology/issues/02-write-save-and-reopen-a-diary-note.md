# 02: Write, save, and reopen a diary note

**What to build:** Run the self-hosted diary and use its note tree, search, and rich-text editor to write and recover a note.

**Blocked by:** [01 Verify and select the graph database](01-verify-and-select-graph-database.md)

**Status:** resolved

- [x] Create and reopen a note through the folder tree or search. Search results show identifying context and matching text where available.
- [x] Write and format a paragraph. A soft line break keeps the draft editable, Enter finishes a nonempty paragraph, and completed paragraphs retain their wording and position.
- [x] Reopen an unfinished note and recover its draft. The writing flow works at wide and narrow widths and with keyboard navigation.

[First-release spec](../spec.md) · [Interface design](../ui-design.md)

## Comments

2026-12-19 — Implemented note navigation and search, rich-text drafts, and append-only paragraph completion. Verified keyboard writing, reopening, draft recovery, and search at desktop and narrow widths.
