# Use ArcadeDB for the first release

Braintology uses ArcadeDB for its first release. We selected it on 2026-12-19 after ArcadeDB 26.12.1 passed the synthetic diary spike twice. One self-hosted service can index diary paragraphs for keyword and vector search, expand the graph within a hop limit, find a path, store independent dates on a link, and resolve that link's evidence to the exact diary prose. [Spike results](../../.scratch/braintology/arcadedb-spike.md)

The trade-off is running a separate JVM service and using ArcadeDB-specific search and graph APIs. The disposable container used 227–229 MiB at readiness and peaked at 296–313 MiB on the small fixture. PostgreSQL with pgvector remains a viable alternative. It provides text and vector indexes and can traverse links with recursive SQL, with traversal queries and rank fusion left to Braintology. [PostgreSQL full-text search](https://www.postgresql.org/docs/17/textsearch-intro.html) · [Recursive queries](https://www.postgresql.org/docs/17/queries-with.html#QUERIES-WITH-RECURSIVE) · [pgvector](https://github.com/pgvector/pgvector)

Persistent restart and backup and restore with synthetic data are still to be verified before storing real diary data. The spike also leaves open retrieval relevance and resource use on representative diaries while local models run, interrupted-write recovery, and embedding-index replacement.
