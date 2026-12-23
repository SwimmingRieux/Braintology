# 08: Switch providers and rebuild the embedding index

**What to build:** Change generation and embedding providers independently and keep semantic recall available during an embedding rebuild.

**Blocked by:** [04 Build the graph from a new paragraph](04-build-the-graph-from-a-new-paragraph.md), [07 Retrieve evidence across the graph](07-retrieve-evidence-across-the-graph.md)

**Status:** resolved

- [x] Configure local defaults and explicit hosted adapters for Gemini and OpenAI-compatible endpoints. Check provider contracts through the construction and recall interfaces.
- [x] Build replacement vectors with the new embedding configuration while the original model and index remain active.
- [x] Switch the active model and index together once the replacement is ready and verify that retrieval uses the matching configuration.

[First-release spec](../spec.md) · [Model configuration decision](../../../docs/adr/0002-configure-generation-and-embedding-models-independently.md)

## Comments

2026-12-19 — Implemented independent generation and embedding providers and a persistent model-and-index switch. Verified the hosted contracts with local endpoints and tested a live Ollama rebuild from 768 to 384 dimensions.
