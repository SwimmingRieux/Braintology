"""Document and query embeddings with versioned ArcadeDB indexes."""

from dataclasses import asdict, dataclass
import logging
import math
import os
from threading import Event, Thread
from urllib.error import URLError

from .graph import CLAIM_FIELDS, GraphUnavailable
from .providers import OLLAMA_URL, post_json, provider_settings


class EmbeddingUnavailable(RuntimeError):
    """The configured embedding model did not return usable vectors."""


class OllamaEmbedding:
    def __init__(self, model="nomic-embed-text:latest", url=OLLAMA_URL, *, timeout=30):
        self.model = model
        self.url = url.rstrip("/")
        self.timeout = timeout
        name = model.casefold()
        if "nomic-embed-text" in name:
            self.query_prefix, self.document_prefix = "search_query: ", "search_document: "
        elif "e5" in name:
            self.query_prefix, self.document_prefix = "query: ", "passage: "
        else:
            self.query_prefix, self.document_prefix = "", ""

    @classmethod
    def from_environment(cls):
        return cls(
            model=os.environ.get("BRAINTOLOGY_EMBEDDING_MODEL", "nomic-embed-text:latest"),
            url=os.environ.get("BRAINTOLOGY_EMBEDDING_URL", OLLAMA_URL),
        )

    def embed_query(self, query):
        return self._embed([self.query_prefix + query])[0]

    def embed_documents(self, texts):
        return self._embed([self.document_prefix + text for text in texts])

    def _embed(self, texts):
        try:
            vectors = post_json(self.url + "/api/embed", {
                "model": self.model, "input": texts, "truncate": True,
            }, timeout=self.timeout)["embeddings"]
            if not isinstance(vectors, list) or len(vectors) != len(texts):
                raise ValueError
            return vectors
        except (URLError, OSError, ValueError, KeyError, TypeError) as error:
            raise EmbeddingUnavailable("The embedding model could not produce vectors.") from error


class OpenAICompatibleEmbedding:
    """Adapt embeddings from Gemini and OpenAI-compatible endpoints."""

    def __init__(self, model, url, api_key, *, timeout=30):
        self.model = model
        self.url = url
        self.api_key = api_key
        self.timeout = timeout

    def embed_query(self, query):
        return self.embed_documents([query])[0]

    def embed_documents(self, texts):
        if not texts:
            return []
        try:
            data = post_json(self.url + "/embeddings", {
                "model": self.model, "input": texts, "encoding_format": "float",
            }, timeout=self.timeout, api_key=self.api_key)["data"]
            by_index = sorted(data, key=lambda row: row["index"])
            if [row["index"] for row in by_index] != list(range(len(texts))):
                raise ValueError
            return [row["embedding"] for row in by_index]
        except (URLError, OSError, ValueError, KeyError, TypeError) as error:
            raise EmbeddingUnavailable("The embedding model could not produce vectors.") from error


def _validate_dimensions(dimensions):
    if type(dimensions) is not int or not 1 <= dimensions <= 16_384:
        raise ValueError("The embedding dimensions must be between 1 and 16384.")


@dataclass(frozen=True)
class EmbeddingConfiguration:
    """The persisted identity of a model's vectors. Credentials are supplied separately."""

    provider: str
    model: str
    url: str
    dimensions: int

    def __post_init__(self):
        _validate_dimensions(self.dimensions)

    @classmethod
    def from_environment(cls):
        provider, model, url, key = provider_settings(
            "EMBEDDING", local_model="nomic-embed-text:latest",
            local_url=OLLAMA_URL,
        )
        dimensions = int(os.environ.get("BRAINTOLOGY_EMBEDDING_DIMENSIONS", "768"))
        return cls(provider, model, url, dimensions), key

    def embedding(self, api_key=""):
        if self.provider == "ollama":
            return OllamaEmbedding(self.model, self.url)
        return OpenAICompatibleEmbedding(self.model, self.url, api_key)


class EmbeddingIndex:
    """One native cosine index for a specific model version and its vector dimensions."""

    def __init__(self, graph, version, dimensions):
        if type(version) is not int or version < 1:
            raise ValueError("The embedding index version must be a positive integer.")
        _validate_dimensions(dimensions)
        self.graph = graph
        self.version = version
        self.dimensions = dimensions
        self.type_name = f"ClaimEmbeddingV{version}"
        self.index_name = f"{self.type_name}[embedding]"

    def initialize(self):
        for statement in (
            f"CREATE VERTEX TYPE {self.type_name} IF NOT EXISTS BUCKETS 1",
            f"CREATE PROPERTY {self.type_name}.claim_id IF NOT EXISTS STRING",
            f"CREATE PROPERTY {self.type_name}.source_id IF NOT EXISTS STRING",
            f"CREATE PROPERTY {self.type_name}.embedding IF NOT EXISTS ARRAY_OF_FLOATS",
            f"CREATE INDEX IF NOT EXISTS ON {self.type_name} (claim_id, source_id) UNIQUE",
            f"CREATE INDEX IF NOT EXISTS ON {self.type_name} (embedding) LSM_VECTOR "
            f"METADATA {{dimensions: {self.dimensions}, similarity: 'COSINE'}}",
        ):
            self.graph._sql(statement)

    def _validate_vector(self, vector):
        if (not isinstance(vector, (list, tuple)) or len(vector) != self.dimensions
                or not all(type(value) in (float, int) and math.isfinite(value) for value in vector)
                or not any(vector)):
            raise EmbeddingUnavailable("A vector did not match the embedding index dimensions or format.")

    def search(self, vector, limit):
        self._validate_vector(vector)
        return self.graph._query("""
            SELECT record.claim_id AS claim_id, record.source_id AS source_id, distance
            FROM (SELECT expand(vector.neighbors(:index, :vector, :limit)))
        """, index=self.index_name, vector=vector, limit=max(1, min(int(limit), 96)))

    def sync(self, embedding, *, after=None, limit=8):
        """Fill missing claim/passage pairs in one bounded page and return the next cursor."""
        limit = max(1, min(int(limit), 64))
        rows = self.graph._query(f"""
            SELECT {CLAIM_FIELDS} FROM ClaimLink
            WHERE id > :after ORDER BY id LIMIT :limit
        """, after=after or "", limit=limit)
        if not rows:
            return None
        retired = [row["id"] for row in rows if not row["eligible"]]
        if retired:
            self.graph._sql(f"DELETE VERTEX FROM {self.type_name} WHERE claim_id IN :ids", ids=retired)
        eligible = [row for row in rows if row["eligible"]]
        existing = self.graph._query(f"""
            SELECT claim_id, source_id FROM {self.type_name} WHERE claim_id IN :claim_ids
        """, claim_ids=[row["id"] for row in eligible]) if eligible else []
        indexed = {(row["claim_id"], row["source_id"]) for row in existing}
        missing = []
        for claim in self.graph._with_evidence(eligible):
            for source in claim["evidence"]:
                key = (claim["id"], source["id"])
                if key not in indexed:
                    text = f'{claim["subject"]} · {claim["object"]}\n{claim["description"][:500]}\n{source["text"][:1500]}'
                    missing.append((key, text))
        for offset in range(0, len(missing), 16):
            batch = missing[offset:offset + 16]
            vectors = embedding.embed_documents([text for _, text in batch])
            if len(vectors) != len(batch):
                raise EmbeddingUnavailable("The embedding model returned an incomplete batch.")
            for vector in vectors:
                self._validate_vector(vector)
            with self.graph._transaction() as session:
                for ((claim_id, source_id), _), vector in zip(batch, vectors):
                    self.graph._sql(f"""
                        UPDATE {self.type_name} SET embedding = :vector UPSERT
                        WHERE claim_id = :claim_id AND source_id = :source_id
                    """, session=session, vector=vector, claim_id=claim_id, source_id=source_id)
        return rows[-1]["id"] if len(rows) == limit else None


class EmbeddingLifecycle:
    """Build a replacement while queries capture the current model and index together."""

    def __init__(self, graph, configuration, api_key="", *, previous_key=""):
        self.graph = graph
        self.configuration = configuration
        self.api_key = api_key
        self.previous_key = previous_key
        self._previous_endpoint = None
        self._candidate = None
        self._build_revision = None
        self._build_initialized = False
        self._build_cursor = None
        self._active_version = None
        self._active_cursor = None

    def _selection(self):
        rows = self.graph._query("""
            SELECT revision, active_version, active_configuration, building_version,
                   building_configuration, last_index_version
            FROM MemoryGraphState WHERE id = 'memory'
        """)
        if not rows:
            raise GraphUnavailable("The memory graph embedding configuration is missing.")
        return rows[0]

    def initialize(self):
        desired = asdict(self.configuration)
        state = self._selection()
        active = state.get("active_configuration")
        if self.previous_key and active and active != desired:
            self._previous_endpoint = active["provider"], active["url"]
        while True:
            if state.get("active_configuration") == desired:
                return
            if state.get("building_configuration") == desired:
                self._candidate = state["building_version"]
                return
            previous = state["last_index_version"]
            # Version 1 was originally built without a persisted model configuration.
            updated, = self.graph._sql("""
                UPDATE MemoryGraphState SET building_configuration = :config,
                    building_version = :version, last_index_version = :version
                WHERE id = 'memory' AND last_index_version = :previous
            """, config=desired, version=previous + 1, previous=previous)
            if updated["count"]:
                self._candidate = previous + 1
                return
            state = self._selection()

    def active_pair(self):
        return self._pair(self._selection())

    def _pair(self, state):
        if state.get("active_version") is None:
            return None, None
        settings = EmbeddingConfiguration(**state["active_configuration"])
        key = ""
        if settings.provider != "ollama":
            if settings == self.configuration:
                key = self.api_key
            elif (settings.provider, settings.url) == self._previous_endpoint:
                key = self.previous_key
            elif settings.provider == self.configuration.provider and settings.url == self.configuration.url:
                key = self.api_key
        return settings.embedding(key), EmbeddingIndex(self.graph, state["active_version"], settings.dimensions)

    def run_once(self):
        """Advance the active and replacement indexes by up to one page each."""
        state = self._selection()
        embedding, index = self._pair(state)
        if index is not None:
            if index.version != self._active_version:
                self._active_version, self._active_cursor = index.version, None
            try:
                self._active_cursor = index.sync(embedding, after=self._active_cursor)
            except EmbeddingUnavailable as error:
                logging.getLogger(__name__).debug("Active embedding indexing will retry: %s", error)
        if self._candidate is not None and state.get("building_version") == self._candidate:
            return self._build(state["revision"])
        return self._active_cursor is not None

    def _build(self, revision):
        index = EmbeddingIndex(self.graph, self._candidate, self.configuration.dimensions)
        embedding = self.configuration.embedding(self.api_key)
        if not self._build_initialized:
            index._validate_vector(embedding.embed_query("Braintology embedding configuration check"))
            index.initialize()
            self._build_initialized = True
        if self._build_revision != revision:
            self._build_revision, self._build_cursor = revision, None
        self._build_cursor = index.sync(embedding, after=self._build_cursor)
        if self._build_cursor is not None:
            return True

        # Publications and corrections update revision in the same graph transaction.
        updated, = self.graph._sql("""
            UPDATE MemoryGraphState SET active_version = building_version,
                active_configuration = building_configuration,
                building_version = null, building_configuration = null
            WHERE id = 'memory' AND revision = :revision AND building_version = :version
        """, revision=revision, version=self._candidate)
        if updated["count"]:
            self._candidate = None
            return False
        return True


class EmbeddingIndexer:
    """Keep the active and replacement versions caught up in the background."""

    def __init__(self, lifecycle):
        self.lifecycle = lifecycle
        self.stopped = Event()
        self.thread = Thread(target=self._run, name="embedding-indexer", daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stopped.set()
        self.thread.join()

    def _run(self):
        delay = 0
        while not self.stopped.wait(delay):
            try:
                delay = 0.1 if self.lifecycle.run_once() else 3
            except (EmbeddingUnavailable, GraphUnavailable) as error:
                logging.getLogger(__name__).debug("Embedding indexing will retry: %s", error)
                delay = 5
