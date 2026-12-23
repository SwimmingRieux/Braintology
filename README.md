# Braintology

Braintology is a self-hosted diary. It saves your notes and unfinished paragraphs in SQLite.

Run the workspace from the repository root with Python 3.10 or later.

```sh
python3 -m braintology
```

Open [Braintology on localhost](http://127.0.0.1:8000). The default database is `.braintology/diary.sqlite3`. Set `BRAINTOLOGY_DATABASE` or pass `--database` to use a different file.

## Ask memory

Create a database in ArcadeDB and configure its URL and credentials. Braintology creates the graph schema on startup.

| Environment variable | Value |
| --- | --- |
| `BRAINTOLOGY_ARCADE_URL` | ArcadeDB HTTP API, for example `http://127.0.0.1:2480/api/v1` |
| `BRAINTOLOGY_ARCADE_DATABASE` | Database name, defaults to `Braintology` |
| `BRAINTOLOGY_ARCADE_USER` | ArcadeDB user, defaults to `root` |
| `BRAINTOLOGY_ARCADE_PASSWORD` | Password for the configured user |
| `BRAINTOLOGY_CONSTRUCTION_BATCH_SIZE` | Maximum new paragraphs per construction run, defaults to 4 |
| `BRAINTOLOGY_CONSTRUCTION_INPUT_BUDGET` | Construction request budget in UTF-8 bytes including prompts, tool definitions, and schema, defaults to 12000 |

Finish a paragraph with Enter to queue it for background construction. Once the worker publishes its claims, **Ask memory** can cite that paragraph. Pending work resumes when you restart Braintology.

Use a separate ArcadeDB database and run `python3 -m braintology --database .braintology/demo.sqlite3 --demo` to try the synthetic diary. Open any note, click **Ask memory**, or type `@llm Which team did Ellis join? @llm` in the draft. Confirm the question and open the answer’s citation to read the original passage. **Back to writing** returns to the draft.

The notes in **Diary / Synthetic** also support these walkthroughs.

- In **Cedar Studio**, finish a paragraph containing “Ari met Mina Iqbal at the handoff. Mina Iqbal joined the Cedar Studio team.” Ask which team Mina joined while Ari's clarification is pending. Reopen the note and reply with “I meant Ari from the Research team. Ari joined the Glass Harbor team.” Ask “Who joined the Glass Harbor team?” and follow its citation to the written reply.
- In **Team transfer**, ask “When did Nadia Voss initially join Cedar Lab?” and “Which team is Nadia Voss on now, and when did she join it?” Compare the cited paragraphs and the link dates in the inspector.
- In **Beacon kickoff**, ask “What did Eli Chen do with Beacon?” Open the claim inspector. Change the relationship to `worked_on` and the description to “Eli Chen helped at the Beacon kickoff.” Ask the same question again, then follow the citation to the preserved diary paragraph.

## Model providers

Generation and embeddings default to local Ollama. Configure each role independently before starting Braintology. A hosted generation provider receives model prompts and the diary passages used by the agents. A hosted embedding provider receives search queries and the original passages used to index claims.

| Environment variable | Value |
| --- | --- |
| `BRAINTOLOGY_GENERATION_PROVIDER` | `ollama` (default), `gemini`, or `openai-compatible` |
| `BRAINTOLOGY_GENERATION_MODEL` | Defaults to `qwen3.5-4b:latest` for Ollama. Set explicitly for hosted generation. |
| `BRAINTOLOGY_GENERATION_URL` | Base API URL. Defaults to `BRAINTOLOGY_OLLAMA_URL` or `http://127.0.0.1:11434` for Ollama. |
| `BRAINTOLOGY_GENERATION_API_KEY` | Required for Gemini. Set for OpenAI-compatible endpoints that require authentication. |
| `BRAINTOLOGY_EMBEDDING_PROVIDER` | `ollama` (default), `gemini`, or `openai-compatible` |
| `BRAINTOLOGY_EMBEDDING_MODEL` | Defaults to `nomic-embed-text:latest` for Ollama. Set explicitly for hosted embeddings. |
| `BRAINTOLOGY_EMBEDDING_URL` | Base API URL. Defaults to `http://127.0.0.1:11434` for Ollama. |
| `BRAINTOLOGY_EMBEDDING_API_KEY` | Required for Gemini. Set for OpenAI-compatible endpoints that require authentication. |
| `BRAINTOLOGY_EMBEDDING_DIMENSIONS` | Number of values returned per vector, defaults to `768` for the default Ollama model. Set to the model's output size. |

For `gemini`, the URL defaults to Google's [OpenAI compatibility endpoint](https://ai.google.dev/gemini-api/docs/openai). For `openai-compatible`, set the URL explicitly, including the version path where applicable, for example `https://api.openai.com/v1`. Generation uses `/chat/completions` with tool calling and JSON schema replies. Embeddings use `/embeddings` with float vectors.

### Change the embedding model

Update the embedding settings and restart Braintology with the same ArcadeDB database. The application builds a replacement index from the graph's original passages in the background. Queries keep using the active model and index until the replacement includes all eligible claims. A failed or interrupted build can resume without changing the active pair.

Keep the old endpoint and model available during the build. If the active hosted endpoint uses a different key from the replacement, set `BRAINTOLOGY_PREVIOUS_EMBEDDING_API_KEY` to that key during the transition. API keys stay in the application environment. Older databases with vectors created before model tracking use lexical and graph recall until their first paired index is ready.

## Tests

Run the workflow tests with `python3 -m unittest discover -s tests -v`. Set `BRAINTOLOGY_TEST_ARCADE_URL`, `BRAINTOLOGY_TEST_ARCADE_USER`, and `BRAINTOLOGY_TEST_ARCADE_PASSWORD` to include the ArcadeDB integration test, which creates and removes its own test database.

Set `BRAINTOLOGY_TEST_OLLAMA=1` with the ArcadeDB test variables to also run construction and recall against the configured local Ollama model.

Set `BRAINTOLOGY_TEST_OLLAMA_REPLACEMENT_MODEL` to an installed embedding model to include a live index replacement check. The replacement is expected to return 384 values per vector unless you set `BRAINTOLOGY_TEST_OLLAMA_REPLACEMENT_DIMENSIONS`. Use a different dimension from the configured starting model.
