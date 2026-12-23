# Configure generation and embedding models independently

Braintology owns its notes and defaults to local generation and embeddings for real diary content. Generation and embedding providers are configured independently so the application can add Gemini and OpenAI-compatible endpoints without tying ingestion or retrieval to one provider. An embedding index is tied to its embedding configuration, so switching to an incompatible configuration means rebuilding vectors from the original text.

Keep the current embedding model and its index active during a rebuild. Once the replacement index is ready, switch the active model and index together so each query uses the matching vectors.
