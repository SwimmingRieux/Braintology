"""Exercise ArcadeDB against synthetic data in a disposable local container."""

import base64
import json
import os
import secrets
import subprocess
import time
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener


IMAGE = "arcadedata/arcadedb:26.12.1"
SOURCE_TEXT = "Jake joined the Product team in September."


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True, timeout=30).strip()


def exercise(base, password, memory, *, use_proxy=True):
    credential = base64.b64encode(f"root:{password}".encode()).decode()
    opener = build_opener() if use_proxy else build_opener(ProxyHandler({}))

    def request(path, payload=None):
        req = Request(
            base + path,
            data=None if payload is None else json.dumps(payload).encode(),
            headers={"Authorization": f"Basic {credential}", "Content-Type": "application/json"},
        )
        try:
            with opener.open(req, timeout=5) as response:
                return json.loads(response.read() or b"{}")
        except HTTPError as error:
            raise RuntimeError(f"{path} {error.code}: {error.read().decode()}") from error

    for _ in range(60):
        try:
            request("/ready")
            break
        except (URLError, RuntimeError, ConnectionError, TimeoutError):
            time.sleep(0.5)
    else:
        raise RuntimeError("ArcadeDB did not become ready")

    print(f"Ready, before fixture: {memory()}", flush=True)
    request("/server", {"command": "create database Diary"})

    def sql(statement, *, read_only=False, **params):
        route = "query" if read_only else "command"
        payload = {"language": "sql", "command": statement, "params": params}
        return request(f"/{route}/Diary", payload)["result"]

    statements = [
        "CREATE VERTEX TYPE Entity",
        "CREATE VERTEX TYPE Passage",
        "CREATE EDGE TYPE Mentions",
        "CREATE EDGE TYPE Joined",
        "CREATE EDGE TYPE BasedAt",
        "CREATE PROPERTY Passage.text STRING",
        "CREATE PROPERTY Passage.embedding ARRAY_OF_FLOATS",
        "CREATE PROPERTY Joined.submitted DATE",
        "CREATE PROPERTY Joined.join_date DATE",
        "CREATE INDEX ON Passage (text) FULL_TEXT",
        "CREATE INDEX ON Passage (embedding) LSM_VECTOR METADATA { dimensions: 3, similarity: 'COSINE' }",
        "CREATE VERTEX Entity SET name = 'Jake'",
        "CREATE VERTEX Entity SET name = 'Product'",
        "CREATE VERTEX Entity SET name = 'HQ'",
        f"CREATE VERTEX Passage SET passage_id = 'p1', text = '{SOURCE_TEXT}', embedding = [1.0, 0.1, 0.0]",
        "CREATE VERTEX Passage SET passage_id = 'p2', text = 'The campus library closes at noon.', embedding = [0.0, 0.1, 1.0]",
        "CREATE EDGE Mentions FROM (SELECT FROM Passage WHERE passage_id = 'p1') TO (SELECT FROM Entity WHERE name = 'Jake')",
        "CREATE EDGE Joined FROM (SELECT FROM Entity WHERE name = 'Jake') TO (SELECT FROM Entity WHERE name = 'Product') SET submitted = date('2026-12-18'), join_date = date('2026-09-01'), source = 'p1'",
        "CREATE EDGE BasedAt FROM (SELECT FROM Entity WHERE name = 'Product') TO (SELECT FROM Entity WHERE name = 'HQ')",
    ]
    for statement in statements:
        sql(statement)

    matches = sql(
        "SELECT expand(vector.neighbors('Passage[embedding]', :embedding, 2))",
        read_only=True,
        embedding=[0.99, 0.11, 0.0],
    )
    expected_source = sql("SELECT @rid AS rid FROM Passage WHERE passage_id = 'p1'", read_only=True)[0]["rid"]
    assert matches[0].get("rid", matches[0].get("@rid")) == expected_source, matches

    keyword = request("/vector/Diary/fulltext", {
        "indexName": "Passage[text]",
        "queryText": "+Jake +Product",
        "limit": 5,
    })
    assert [hit["rid"] for hit in keyword["results"]] == [expected_source], keyword

    def hybrid_search(depth):
        response = request("/vector/Diary/hybrid", {
            "vectorIndexName": "Passage[embedding]",
            "queryVector": [0.99, 0.11, 0.0],
            "fulltextIndexName": "Passage[text]",
            "fulltextQuery": "+Jake +Product",
            "expand": {"edgeTypes": ["Mentions", "Joined", "BasedAt"], "direction": "out", "maxDepth": depth},
            "k": 5,
        })
        return [hit["rid"] for hit in response["results"]]

    entities = sql("SELECT @rid AS rid, name FROM Entity", read_only=True)
    entity_ids = {entity["name"]: entity["rid"] for entity in entities}
    hybrid = hybrid_search(2)
    assert hybrid[0] == expected_source, hybrid
    assert entity_ids["Jake"] in hybrid and entity_ids["Product"] in hybrid, hybrid
    assert entity_ids["HQ"] not in hybrid, hybrid
    expanded = hybrid_search(3)
    assert entity_ids["HQ"] in expanded, expanded
    print("Keyword, vector, and hybrid search found p1; expansion reached Product at depth 2 and HQ at depth 3", flush=True)

    def shortest_path(depth):
        return sql(
            "SELECT shortestPath((SELECT FROM Passage WHERE passage_id = :source), "
            "(SELECT FROM Entity WHERE name = :target), "
            "{ direction: 'OUT', edgeTypeNames: ['Mentions', 'Joined'], maxDepth: :depth }) AS path",
            read_only=True,
            source="p1",
            target="Product",
            depth=depth,
        )[0]["path"]

    assert shortest_path(1) == []
    path = shortest_path(2)
    assert path == [expected_source, entity_ids["Jake"], entity_ids["Product"]], path

    claims = sql(
        "SELECT submitted, join_date, source FROM Joined "
        "WHERE submitted = date(:submitted) AND join_date = date(:joined)",
        read_only=True,
        submitted="2026-12-18",
        joined="2026-09-01",
    )
    assert claims == [{"submitted": "2026-12-18", "join_date": "2026-09-01", "source": "p1"}], claims
    claim = claims[0]
    citations = sql(
        "SELECT @rid AS rid, passage_id, text FROM Passage WHERE passage_id = :source",
        read_only=True,
        source=claim["source"],
    )
    assert citations == [{"rid": expected_source, "passage_id": "p1", "text": SOURCE_TEXT}], citations
    citation = citations[0]
    print(f"Path: {path}; claim: {claim}; source: {citation['text']}", flush=True)
    print(f"After fixture and queries: {memory()}", flush=True)


def run():
    if base := os.environ.get("BRAINTOLOGY_SPIKE_API"):
        pid = int(os.environ["BRAINTOLOGY_SPIKE_PID"])

        def process_memory():
            with open(f"/proc/{pid}/status") as status:
                return ", ".join(line.strip() for line in status if line.startswith(("VmRSS:", "VmHWM:")))

        exercise(base, os.environ["BRAINTOLOGY_SPIKE_PASSWORD"], process_memory)
        return

    password = secrets.token_hex(16)
    container = docker(
        "run", "--pull=never", "--rm", "-d", "--memory", "1g", "--cpus", "2", "-p", "127.0.0.1::2480",
        "-e", f"ARCADEDB_SETTINGS=-Darcadedb.server.rootPassword={password}", IMAGE,
    )
    try:
        port = docker("port", container, "2480/tcp").rsplit(":", 1)[-1]

        def container_memory():
            return docker("stats", "--no-stream", "--format", "{{.MemUsage}}", container)

        exercise(f"http://127.0.0.1:{port}/api/v1", password, container_memory, use_proxy=False)
        print(f"Cgroup memory peak (bytes): {docker('exec', container, 'cat', '/sys/fs/cgroup/memory.peak')}", flush=True)
    finally:
        docker("stop", "-t", "5", container)


if __name__ == "__main__":
    run()
