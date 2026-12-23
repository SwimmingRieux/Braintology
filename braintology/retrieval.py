"""Read-only retrieval of supported links and original diary passages."""

from collections import deque

from .embedding import EmbeddingUnavailable
from .graph import CLAIM_FIELDS


def _eligibility(scope):
    if scope == "history":
        return "eligible = true"
    if scope == "current":
        return "eligible = true AND superseded_by IS NULL"
    raise ValueError("Choose current or history for the claim scope.")


class MemoryRetrieval:
    def __init__(self, graph, *, embedding=None, index=None, embedding_pair=None):
        self.graph = graph
        self.embedding_pair = embedding_pair if embedding_pair is not None else lambda: (embedding, index)

    def search_claims(self, query, limit=8, *, mode="graph", scope="history"):
        limit = max(1, min(int(limit), 12))
        if mode not in ("lexical", "hybrid", "graph"):
            raise ValueError("Choose lexical, hybrid, or graph retrieval.")
        _eligibility(scope)
        lexical = [
            claim for claim in self.graph.search_claims(query, limit=limit, current=scope == "current")
            if claim["evidence"]
        ]
        if mode == "lexical":
            return lexical
        hits = self._semantic_hits(query, limit)
        ranked = {}
        preferred_sources = {}
        for rank, claim in enumerate(lexical):
            ranked[claim["id"]] = 1 / (10 + rank)
        for hit in hits:
            identifier = hit["claim_id"]
            if identifier not in preferred_sources:
                ranked[identifier] = ranked.get(identifier, 0) + 1 / (10 + len(preferred_sources))
                preferred_sources[identifier] = hit["source_id"]
        ids = sorted(ranked, key=ranked.get, reverse=True)
        claims = [claim for claim in self._claims(ids, scope) if claim["evidence"]]
        for claim in claims:
            preferred = preferred_sources.get(claim["id"])
            claim["evidence"].sort(key=lambda source: source["id"] != preferred)
        if mode == "graph" and limit > 1 and claims:
            reserve = max(1, limit // 4)
            kept = claims[:limit - reserve]
            extra = self._expand(kept, scope, limit=reserve)
            selected = {claim["id"] for claim in [*kept, *extra]}
            return [*kept, *extra, *(claim for claim in claims if claim["id"] not in selected)][:limit]
        return claims[:limit]

    def _expand(self, anchors, scope, limit):
        selected = {claim["id"] for claim in anchors}
        endpoints = list(dict.fromkeys(
            claim[field] for claim in anchors[:2] for field in ("object_id", "subject_id")
        ))
        for entity in endpoints:
            adjacent = self._adjacent(entity, scope, limit=8)
            ids = [row["id"] for row in adjacent if row["id"] not in selected and row["evidence_ids"]]
            if ids:
                return self._claims(ids[:limit], scope)
        return []

    def _semantic_hits(self, query, limit):
        if not query.strip():
            return []
        embedding, index = self.embedding_pair()
        if embedding is None or index is None:
            return []
        try:
            vector = embedding.embed_query(query[:2000])
            return [hit for hit in index.search(vector, limit * 4) if hit["distance"] <= 0.5]
        except EmbeddingUnavailable:
            return []

    def _entity_id(self, reference):
        exact = self.graph._query("SELECT id FROM MemoryEntity WHERE id = :id", id=reference)
        if exact:
            return exact[0]["id"]
        matches = self.graph._query("""
            SELECT id FROM MemoryEntity WHERE name.toLowerCase() = :name LIMIT 2
        """, name=reference.lower())
        return matches[0]["id"] if len(matches) == 1 else None

    def _adjacent(self, entity_id, scope, limit):
        return self.graph._query(f"""
            SELECT {CLAIM_FIELDS}
            FROM (SELECT expand(bothE('ClaimLink')) FROM MemoryEntity WHERE id = :entity_id)
            WHERE {_eligibility(scope)} ORDER BY id LIMIT :limit
        """, entity_id=entity_id, limit=limit)

    def _claims(self, ids, scope):
        if not ids:
            return []
        rows = self.graph._query(f"""
            SELECT {CLAIM_FIELDS} FROM ClaimLink WHERE id IN :ids AND {_eligibility(scope)}
        """, ids=list(ids))
        by_id = {row["id"]: row for row in rows}
        return self.graph._with_evidence([by_id[identifier] for identifier in ids if identifier in by_id])

    def find_path(self, start, end, *, max_hops=3, scope="history"):
        """Find a short, supported path between unambiguous graph endpoints."""
        _eligibility(scope)
        max_hops = max(1, min(int(max_hops), 3))
        start_id, end_id = self._entity_id(start), self._entity_id(end)
        if not start_id or not end_id or start_id == end_id:
            return []
        queue = deque([(start_id, ())])
        visited = {start_id}
        for _ in range(24):
            if not queue:
                break
            entity, path = queue.popleft()
            for row in self._adjacent(entity, scope, limit=16):
                if not row["evidence_ids"]:
                    continue
                neighbor = row["object_id"] if row["subject_id"] == entity else row["subject_id"]
                candidate = (*path, row["id"])
                if neighbor == end_id:
                    links = self._claims(candidate, scope)
                    if len(links) == len(candidate) and all(link["evidence"] for link in links):
                        return links
                elif neighbor not in visited and len(candidate) < max_hops:
                    queue.append((neighbor, candidate))
                    visited.add(neighbor)
        return []
