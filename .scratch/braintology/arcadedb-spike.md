# ArcadeDB spike

**Status:** All fixture checks passed on two fresh containers on 2026-12-19. The project owner selected ArcadeDB for the first release. [Ticket 01](issues/01-verify-and-select-graph-database.md) · [Database decision](../../docs/adr/0005-use-arcadedb-for-the-first-release.md)

## Runtime and workload

- `arcadedata/arcadedb:26.12.1`, image digest `sha256:6d1f66511614d59c8d696963eefb6be176bc65d23986df2c66d99871c02f4892`. The server reported version 26.12.1 and Eclipse Temurin OpenJDK 25.0.5.1. [Official release](https://arcadedb.com/blog/arcadedb-26-12-1/)
- Docker Engine 29.9.3 on Linux amd64 (kernel 6.8.0-149-generic, cgroup v2). Fresh single-server container using the image's defaults (development mode, server-reported maximum JVM memory 768 MiB), with a 1 GiB memory limit and two CPUs. The HTTP API was published on a loopback port and the container was removed after each run. [ArcadeDB Docker documentation](https://docs.arcadedb.com/arcadedb/how-to/operations/docker)
- The `Diary` database contained two synthetic diary paragraphs, three entities and three edges. It used a `FULL_TEXT` index and a cosine `LSM_VECTOR` index with hand-authored three-dimensional vectors. One Python client ran setup and queries serially.

## Verified

| Check | Observation |
|---|---|
| Keyword search | `+Jake +Product` returned only paragraph `p1`. |
| Vector search | A vector close to `p1` ranked it first ahead of the unrelated library paragraph. |
| Hybrid search and bounded expansion | `p1` ranked first. Outbound expansion reached Jake and Product at depth 2. HQ was excluded at depth 2 and appeared when the depth increased to 3. |
| Two-hop path | `shortestPath` returned `p1 → Jake → Product` with a two-hop limit and returned an empty path with a one-hop limit. |
| Independent dates on a link | A query filtered on both typed `DATE` properties and read back a submission date of 2026-12-18 and a join date of 2026-09-01 on the same membership link. |
| Citation lookup | The membership link's source ID `p1` resolved to the exact stored diary prose, “Jake joined the Product team in September.” |

The initial image and package download attempts had timed out. The image was available locally for this run. The harness now makes its Docker loopback requests directly and retries connection resets while the server starts. An initial path query returned HTTP 400 when the fixture passed record IDs as JSON strings. Resolving both endpoints to vertices in parameterized SQL subqueries passed. [HTTP/JSON API](https://docs.arcadedb.com/arcadedb/reference/http-api/http) · [SQL path functions](https://docs.arcadedb.com/arcadedb/reference/graph-algorithms/sql-path-functions)

## Memory

| Clean run | Idle at readiness, before database creation | After the fixture and queries | Peak through measurement |
|---|---:|---:|---:|
| 1 | 229.2 MiB | 302.2 MiB | 328,151,040 bytes (312.9 MiB) |
| 2 | 226.9 MiB | 288.3 MiB | 310,644,736 bytes (296.3 MiB) |

The first two columns are point-in-time `docker stats` readings, which subtract inactive file cache. The peak is the container's cgroup v2 `memory.peak`, including startup and cache through the time it was read. The idle reading is an empty server immediately after readiness. [Docker memory reporting](https://docs.docker.com/reference/cli/docker/container/stats/)

With the image present locally, reproduce from the workspace with `python3 .scratch/braintology/arcadedb-spike.py`.

## Still unverified

- Retrieval relevance with actual embeddings, latency and resource use on a representative diary, concurrent indexing and recall, and headroom on the self-hosted machine while local models run. The experiment establishes the query behavior on a tiny fixture.
- Durable volumes, restart and interrupted-write recovery, backup and restore, and application-level transaction and retry behavior for publishing graph changes.
- Graph correction, relationship dates at the original precision (such as month only), embedding-index replacement, and opening an exact citation in the editor. The fixture establishes typed full dates and source lookup at the database layer.

## Database trade-offs

**ArcadeDB:** One service exercised indexed keyword and vector searches, native graph expansion and path lookup, typed link properties, and source lookup. The operating trade-offs are the separate JVM service and reliance on ArcadeDB-specific search and graph APIs. Its measured memory footprint should be considered alongside the local model workload. Persistent storage and a successful backup and restore matter before using real diary data. [ArcadeDB Docker documentation](https://docs.arcadedb.com/arcadedb/how-to/operations/docker) · [ArcadeDB restore documentation](https://docs.arcadedb.com/arcadedb/how-to/operations/restore)

**Alternative:** PostgreSQL with pgvector is a viable option if operating PostgreSQL is a priority. It has full-text search and pgvector indexes, and can represent links in tables with bounded recursive SQL. Braintology would implement result fusion and traversal queries. This comparison is based on documentation. The PostgreSQL fixture and memory footprint are unmeasured. [PostgreSQL full-text search](https://www.postgresql.org/docs/17/textsearch-intro.html) · [Recursive queries](https://www.postgresql.org/docs/17/queries-with.html#QUERIES-WITH-RECURSIVE) · [pgvector](https://github.com/pgvector/pgvector)
