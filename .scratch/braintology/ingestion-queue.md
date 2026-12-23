# Ontology ingestion queue

The editor autosaves the draft. Enter that finishes a nonempty paragraph commits it. A soft line break keeps the paragraph editable, and reopening an unfinished note restores its draft. The construction agent receives the newly completed prose as its target and earlier prose from the same note as reference. New claims must be grounded in the target paragraphs. Both inputs consist of author-written diary prose.

Persist completed paragraphs and pending work together. Give paragraphs stable IDs and an order within their note. Start with one worker backed by persistent pending work. It takes the next contiguous group of paragraphs in order. The cap for new paragraphs and the input budget for the complete request are configurable alongside the construction LLM settings, so different models can use different limits. Mark work complete when the validated claims and any pending clarification have been saved. A pending clarification can release the worker to process later paragraphs. Retries can use the same paragraph IDs to avoid recording the same claim twice.

When input exceeds the budget, prioritize newly completed paragraphs, make the batch smaller as needed, and use the remaining budget for the most relevant earlier prose. If one paragraph alone exceeds the budget, process it in sections and keep their evidence anchored in the original paragraph.

An ordinary model response can signal that generation has returned. A background API can instead report completion through polling or a webhook. The app still decides what to send, when to retry, which results were applied, and what the sidebar should show after a restart. [Background requests](https://developers.openai.com/api/docs/guides/background) · [Completion webhooks](https://developers.openai.com/api/docs/guides/webhooks) · [Provider rate limits](https://developers.openai.com/api/docs/guides/rate-limits)

The worker owns scheduling and observes a validated outcome for the run. The agent runtime owns model turns and dispatches tools through their declared interfaces. Tools own their operations and return results to the runtime. Construction tools stage changes for their run, and the runtime publishes verified changes after validation. An asynchronous tool can supply its own task status and result while the run remains active. [MCP task lifecycle](https://modelcontextprotocol.io/specification/2025-11-25/basic/utilities/tasks)

Construction can span several rounds with the diary author. A run can finish with a saved clarification while the underlying question about the prose remains open. It publishes verified claims that stand on their own and holds each claim that depends on an unanswered clarification. For example, it can record that Jake joined the Product team while his comparison with an unidentified Jeff stays pending.

On reply, construction can use the original passage, the question, and the author's choice or written answer. A choice resolves the mention it addresses. It can provide context for later mentions, and construction asks again if the later mention remains ambiguous. Written clarifications can provide new evidence and are cited as the source of details supplied in the reply.

Exercise the queue with a burst of paragraphs, a transient model failure, a restart after receiving a response, and an unanswered clarification.
