# First-release evaluation

The four synthetic diaries cover work and relationships, political ideas and reading, health habits and personal plans, and university projects. Their fixture IDs identify the same paragraphs, clarification replies, and reference document throughout the evaluation. [Synthetic diaries](../../tests/evaluation_diaries.py)

## Run cadence

Run the deterministic workflows on every change. Set the test ArcadeDB URL, user, and password in the environment. The suite creates and drops isolated databases. The shared diaries use scripted generation and deterministic vectors, and the broader workflow tests include the editor and HTTP routes, recovery, graph correction, and model/index replacement.

```sh
python3 -m unittest discover -s tests -v
```

Before every release and whenever prompts, models, or retrieval change, run the comprehensive live suite with ArcadeDB, local Ollama, the selected generation model, and the selected embedding model installed. The defaults are Qwen 3.5 4B and Nomic Embed Text with 768 dimensions. Use the same dimensions as the configured embedding model. The JSON report contains the synthetic answers, their exact citations, the construction outcomes, and the checks for each fixture. The command completes when the report has been written for all four diaries. Use the checks and review below to assess the run.

```sh
BRAINTOLOGY_TEST_RELEASE_LIVE=1 \
BRAINTOLOGY_TEST_RELEASE_REPORT=/tmp/braintology-release-evaluation.json \
python3 -m unittest discover -s tests -p test_release_evaluation.py -v
```

Repeat the desktop and narrow-view keyboard walkthrough before release. Finish a paragraph, continue writing as a clarification arrives, return to the note and reply, and follow a citation back to its source and then back to the draft. Inspect a claim and check a subsequent answer after correction. Verify that pending status changes are exposed to assistive technology through the browser accessibility tree.

## Scoring

Recall first runs against a curated graph, then against the graph that the construction agent produced from the same fixtures. In each phase, lexical, hybrid, and graph-assisted retrieval use the original question and the same four-link budget. A retrieval case passes when it surfaces every required source. The directed path case also reports the separate two-hop tool result. Retrieval totals use answerable questions. The two insufficient-evidence questions are scored through the answer agent.

Construction scores required typed links, held claims, explicit prohibitions, date precision, submission date, succession, attribution, and exact evidence anchors. The deterministic replay injects a generation timeout, malformed output, and a lost response after a graph commit, then reopens the diary and checks whether processing resumes. The broader workflow suite covers durable duplicate delivery, oversize paragraphs, queue ordering, immutable prose, and index recovery.

For qualitative review, compare each sampled answer with its cited passages and the curated expected meaning. Give one point each for supported substantive claims, correct attribution and time where they matter, and appropriate handling of ambiguity or gaps. Record each miss and its impact on what the reader could reasonably infer. Automated checks also compare citation IDs and spans, required and prohibited wording, and the insufficient-evidence flag. Use the manual review for paraphrases and claims the wording checks cannot resolve.

## Workflow and browser verification

The configured deterministic suite discovered 32 tests with the release fixtures and expanded demo. Of these, 28 passed and four opt-in checks were skipped. The prior integrated run with the local models and replacement embedding model passed all 28 workflow tests in 84.4 seconds. The replacement check used Nomic and multilingual E5 at 768 and 384 dimensions.

The real Chrome walkthrough of the shipped `--demo` launcher passed at 1280 × 900 and 390 × 844. It covered creating a note, keyboard paragraph completion and soft line breaks, draft restoration, a live Orchard answer, the inspected submission and relationship dates, exact citation navigation and caret return, dismissal of the sidebar with Escape, and the persisted collapsed answer. Separate desktop and narrow walkthroughs exercised the saved clarification after reopening, the exact written-reply citation, and claim correction. The tested launcher seeded a confirmed Orchard claim. The clarification and correction walkthroughs used their own synthetic graph and diary setup.

The expanded demo's Cedar Studio walkthrough also passed in real Chrome with local Qwen and ArcadeDB at 1280 × 900 and 390 × 844. The pending clarification appeared without moving the caret. Chrome's accessibility tree showed a polite live status containing the pending announcement. After reopening at the narrow viewport, the written reply produced a live Glass Harbor answer whose citation opened the exact reply and returned to the draft. The deterministic demo smoke also verified the historical transfer, correction, and repeat seeding.

## Live baseline

The December 19, 2026 run used the application at `d44d1b4`, an isolated ArcadeDB 26.12.1 service, local Qwen 3.5 4B (`9a914539009e`), and Nomic Embed Text with 768 dimensions (`0a109f422b47`). Each phase used a fresh database. The expanded launcher was verified separately.

- Work and relationships exposed a stalled construction run. A separate local diagnostic reproduced the validation cause. Qwen included the earlier Design, Research, and Willow quotes as claims sourced to the new paragraph, alongside two valid new proposals for the meeting and the rehearsal. The validator rejected the outcome on an exact-quote check. No new links or clarification were published. The original replay stopped submitting further passages after that failure. The harness now continues writing later paragraphs and records the worker stall separately. On the curated graph, recall got Nora's historical and current team dates and the attributed impression. It did not distinguish which Sam she met. Combined recall treated Willow as current because the transfer was missing.
- Political ideas and reading published new claims but missed the three expected subject–object links from the Port Levy to the ideas. It used the authors as subjects and assigned some impressions to the diary author. The curated two-hop tool returned `glossary` and `strategy`. The two-hop tool found no path on the constructed graph. The combined answer still returned both sources through search, preserved Cora's stated interpretation, and cited the OntoDocument fixture. These outcomes distinguish graph topology from whether the original passages can support an answer.

- Health habits and personal plans received an invalid construction outcome and had no published claims. Curated recall correctly distinguished the planned test from a completed test. It separated the two walks' causes and cited the original Ridge passage, which supported the answer, while the strict fixture expected the later qualifying passage. Combined recall reported insufficient evidence for both.
- University and projects returned an invalid construction outcome before resolving Porter. Curated recall cited the exact written reply for Lia Tran's April 3, 2031 join date. Both phases distinguished Porter the researcher from Porter the lab and cited both passages. Both marked the answer sufficient even though the question left the identity open. Both correctly reported insufficient evidence for Lia Tran's student ID.

| Measure | Curated graph | Constructed graph |
| --- | ---: | ---: |
| Answers passing all checks | 10/13 | 6/13 |
| Answerable cases with the expected citation set | 9/11 | 5/11 |
| Answerable cases with all required sources in lexical retrieval | 10/11 | 5/11 |
| Answerable cases with all required sources in hybrid retrieval | 10/11 | 5/11 |
| Answerable cases with all required sources in graph-assisted retrieval | 10/11 | 5/11 |
| Explicit two-hop path with both required sources | 1/1 | 0/1 |

All returned citation anchors matched their stored sources. Construction matched 0 of 17 required new typed links. Reading produced six new links with different subjects or relation types. The other three diaries returned invalid outcomes. The run took 785.5 seconds and finished all 26 recall questions. These scores record the model baseline, including differences from the deterministic workflow results.

| Sample | Claims supported | Attribution and time | Uncertainty | Observation |
| --- | ---: | ---: | ---: | --- |
| Work current team, curated | 1 | 1 | 1 | Identified Juniper and its exact join date from `transfer`. |
| Work Sam identity, curated | 0 | n/a | 0 | Repeated the meeting from `meeting` and left the requested identity unresolved without expressing that gap. |
| Work current team, combined | 0 | 0 | 0 | Used the old Willow join date from `old-team` to assert current membership after construction stalled. |
| Reading two-hop answer, combined | 1 | 1 | 1 | Connected the Accord to the levy and credited Cora's account using `glossary` and `strategy`. |
| Health causes, curated | 1 | n/a | 1 | Distinguished heat from the loose shoelace using `lake` and `ridge`. The latter was an earlier supporting passage than the expected qualification. |
| University Porter identity, curated | 1 | 1 | 0 | Distinguished the researcher and lab using `staff` and `lab`, while the answer's sufficiency flag treated the ambiguous question as resolved. |

## Work diary after construction review

The targeted live replay on `4c4c1e4` used the same ArcadeDB, Qwen, and Nomic setup and finished in 159 seconds. The worker completed without construction errors, published the rehearsal claim while the Sam clarification was pending, and added the meeting claim after the reply. The pending card survived reopening, and the duplicate reply check passed. The review also added deterministic coverage for a claim that depends on two separate clarification answers.

The Work diary matched two of five required new typed links, up from zero in the full baseline. The required transfer, impression, and visit links were still absent. Strict recall passed three of four questions on the curated graph and two of four after live construction. The combined run passed the historical and impression questions. The current-team and Sam-identity questions still failed.

At integration commit `c08e064`, the workflow suite reported 37 passes with ArcadeDB, live Ollama construction and recall, and the 768-to-384-dimension embedding switch enabled. The four-diary live benchmark ran separately and its baseline results appear above. Chrome also verified that exact citation highlighting crosses formatted text and line breaks and that returning restores the draft caret.
