from base64 import b64encode
from contextlib import contextmanager, suppress
from datetime import date, datetime, timezone
import json
import os
import re
from urllib.error import URLError
from urllib.parse import quote
from urllib.request import ProxyHandler, Request, build_opener

from .relationships import RELATIONSHIPS


class GraphUnavailable(RuntimeError):
    """ArcadeDB could not complete a graph operation."""


class ClaimNotFound(LookupError):
    """A claim identifier does not exist in memory."""


class ClaimConflict(ValueError):
    """A correction conflicts with the version already recorded."""


CLAIM_FIELDS = """
    id, out.id AS subject_id, out.name AS subject, out.labels AS subject_labels,
    in.id AS object_id, in.name AS object, in.labels AS object_labels,
    relationship, description, attribution, occasion, dates, submitted_at, eligible, evidence_ids,
    corrected_from, corrected_by, supersedes, superseded_by
"""
INTERPRETATION_FIELDS = ("subject_id", "object_id", "relationship", "description", "attribution", "occasion", "dates")


class ArcadeGraph:
    """The diary's persistent entities, claims, and evidence references."""

    def __init__(self, url, database, user, password):
        self.url = url.rstrip("/")
        self.database = quote(database, safe="")
        self.authorization = "Basic " + b64encode(f"{user}:{password}".encode()).decode()

    @classmethod
    def from_environment(cls):
        url = os.environ.get("BRAINTOLOGY_ARCADE_URL")
        if not url:
            return None
        return cls(
            url, os.environ.get("BRAINTOLOGY_ARCADE_DATABASE", "Braintology"),
            os.environ.get("BRAINTOLOGY_ARCADE_USER", "root"),
            os.environ.get("BRAINTOLOGY_ARCADE_PASSWORD", ""),
        )

    def _request(self, path, payload, session=None):
        headers = {"Authorization": self.authorization, "Content-Type": "application/json"}
        if session is not None:
            headers["arcadedb-session-id"] = session
        request = Request(self.url + path, headers=headers, data=json.dumps(payload).encode())
        try:
            with build_opener(ProxyHandler({})).open(request, timeout=10) as response:
                return response.headers, json.loads(response.read() or b"{}")
        except (URLError, OSError, ValueError) as error:
            raise GraphUnavailable("The memory graph could not complete the request.") from error

    def _sql(self, statement, *, session=None, **params):
        payload = {"language": "sql", "command": statement, "params": params}
        return self._request(f"/command/{self.database}", payload, session)[1].get("result", [])

    def _query(self, statement, **params):
        payload = {"language": "sql", "command": statement, "params": params}
        return self._request(f"/query/{self.database}", payload)[1].get("result", [])

    @contextmanager
    def _transaction(self):
        headers, _ = self._request(f"/begin/{self.database}", {})
        session = headers.get("arcadedb-session-id")
        if not session:
            raise GraphUnavailable("The memory graph could not start a transaction.")
        try:
            yield session
            self._request(f"/commit/{self.database}", {}, session)
        except BaseException:
            with suppress(GraphUnavailable):
                self._request(f"/rollback/{self.database}", {}, session)
            raise

    def initialize(self):
        for statement in (
            "CREATE VERTEX TYPE MemoryEntity IF NOT EXISTS",
            "CREATE VERTEX TYPE MemoryEvidence IF NOT EXISTS",
            "CREATE EDGE TYPE ClaimLink IF NOT EXISTS",
            "CREATE DOCUMENT TYPE MemoryGraphState IF NOT EXISTS BUCKETS 1",
            "CREATE PROPERTY MemoryGraphState.id IF NOT EXISTS STRING",
            "CREATE PROPERTY MemoryGraphState.revision IF NOT EXISTS LONG",
            "CREATE INDEX IF NOT EXISTS ON MemoryGraphState (id) UNIQUE",
            "CREATE PROPERTY MemoryEntity.id IF NOT EXISTS STRING",
            "CREATE PROPERTY MemoryEvidence.id IF NOT EXISTS STRING",
            "CREATE PROPERTY ClaimLink.id IF NOT EXISTS STRING",
            "CREATE PROPERTY ClaimLink.submitted_at IF NOT EXISTS DATE",
            "CREATE PROPERTY ClaimLink.search_text IF NOT EXISTS STRING",
            "CREATE INDEX IF NOT EXISTS ON MemoryEntity (id) UNIQUE",
            "CREATE INDEX IF NOT EXISTS ON MemoryEvidence (id) UNIQUE",
            "CREATE INDEX IF NOT EXISTS ON ClaimLink (id) UNIQUE",
            "CREATE INDEX IF NOT EXISTS ON ClaimLink (search_text) FULL_TEXT",
        ):
            self._sql(statement)
        if not self._query("SELECT id FROM MemoryGraphState WHERE id = 'memory'"):
            self._sql("""
                UPDATE MemoryGraphState SET revision = ifnull(revision, 0),
                    last_index_version = ifnull(last_index_version, 1)
                UPSERT WHERE id = 'memory'
            """)

    def publish(self, entities, claims):
        """Publish a validated run atomically. Stable IDs identify retries."""
        with self._transaction() as session:
            for entity in entities:
                current = self.get_entity(entity["id"], session=session)
                labels = list(dict.fromkeys([*(current["labels"] if current else []), *entity["labels"]]))
                self._sql("""
                    UPDATE MemoryEntity SET name = :name, labels = :labels UPSERT WHERE id = :id
                """, session=session, id=entity["id"], name=current["name"] if current else entity["name"],
                    labels=labels)
            for claim in claims:
                self._publish_claim(claim, session)

    def _publish_claim(self, claim, session):
        claim_id = claim["id"]
        if self._sql("SELECT id FROM ClaimLink WHERE id = :id", session=session, id=claim_id):
            return
        subject = self.get_entity(claim["subject_id"], session=session)
        target = self.get_entity(claim["object_id"], session=session)
        if subject is None or target is None:
            raise ValueError("Both endpoints of a claim must be known entities.")
        supersedes = self._supersession_target(claim, session)
        evidence_ids = []
        for source in claim["evidence"]:
            identifier = source["id"]
            stored = self._sql("SELECT payload FROM MemoryEvidence WHERE id = :id", session=session, id=identifier)
            if stored:
                previous = json.loads(stored[0]["payload"])
                if any(previous[key] != source[key] for key in ("note_id", "paragraph_id")):
                    raise ValueError("The evidence identifier already refers to another passage.")
            else:
                self._sql("CREATE VERTEX MemoryEvidence SET id = :id, payload = :payload", session=session,
                          id=identifier, payload=json.dumps(source, ensure_ascii=False))
            if identifier not in evidence_ids:
                evidence_ids.append(identifier)
        self._insert_claim(
            {**claim, "supersedes": supersedes, "superseded_by": None, "corrected_from": None},
            subject, target, evidence_ids, session,
        )
        if supersedes is not None:
            self._sql("UPDATE ClaimLink SET superseded_by = :next WHERE id = :id",
                      session=session, next=claim_id, id=supersedes)

    def _supersession_target(self, claim, session):
        if claim.get("supersedes") is None:
            return None
        prior = self._find_claim(claim["supersedes"], session=session)
        if not self._same_state_series(prior, claim):
            raise ValueError("A new state must refer to an earlier claim for the same subject and relationship.")
        version = prior
        while version.get("corrected_by"):
            version = self._find_claim(version["corrected_by"], session=session)
        # A construction outcome may already be staged when the author corrects a claim.
        identity = ("subject_id", "object_id", "relationship")
        if version["eligible"] and not version.get("superseded_by") and all(
            version[key] == prior[key] for key in identity
        ):
            return version["id"]
        return None

    def _insert_claim(self, claim, subject, target, evidence_ids, session):
        fields = {
            "id": claim["id"], "subject_id": subject["id"], "object_id": target["id"],
            "relationship": claim["relationship"], "description": claim["description"],
            "attribution": claim.get("attribution"), "occasion": claim.get("occasion"),
            "dates": claim.get("dates", {}), "evidence_ids": evidence_ids,
            "corrected_from": claim.get("corrected_from"),
            "supersedes": claim.get("supersedes"), "superseded_by": claim.get("superseded_by"),
            "submitted_at": datetime.now(timezone.utc).date().isoformat(),
        }
        search_text = " ".join((subject["name"], target["name"], fields["relationship"].replace("_", " "),
                                fields["description"], str(fields["attribution"] or ""), str(fields["occasion"] or "")))
        self._sql("""
            CREATE EDGE ClaimLink FROM (SELECT FROM MemoryEntity WHERE id = :subject_id)
            TO (SELECT FROM MemoryEntity WHERE id = :object_id)
            SET id = :id, relationship = :relationship, description = :description,
                attribution = :attribution, occasion = :occasion, dates = :dates,
                submitted_at = date(:submitted_at, 'yyyy-MM-dd'), eligible = true,
                evidence_ids = :evidence_ids, search_text = :search_text, corrected_from = :corrected_from,
                supersedes = :supersedes, superseded_by = :superseded_by
        """, session=session, search_text=search_text, **fields)
        self._sql("UPDATE MemoryGraphState SET revision += 1 WHERE id = 'memory'", session=session)

    def get_entity(self, entity_id, *, session=None):
        rows = self._sql("SELECT id, name, labels FROM MemoryEntity WHERE id = :id", session=session, id=entity_id)
        return rows[0] if rows else None

    def find_entities(self, name, limit=4):
        name = name[:160].strip().lower()
        if not name:
            return []
        limit = max(1, min(int(limit), 24))
        exact = self._sql(f"""
            SELECT id, name, labels FROM MemoryEntity WHERE name.toLowerCase() = :name ORDER BY id LIMIT {limit}
        """, name=name)
        remaining = limit - len(exact)
        if remaining:
            exact.extend(self._sql(f"""
                SELECT id, name, labels FROM MemoryEntity
                WHERE name.toLowerCase() LIKE :pattern AND name.toLowerCase() <> :name ORDER BY name, id LIMIT {remaining}
            """, name=name, pattern=f"%{name}%"))
        return exact

    def get_claim(self, claim_id):
        claim = self._find_claim(claim_id)
        return self._with_evidence([claim])[0] if claim else None

    def entity_context(self, entity_id):
        rows = self._query("""
            SELECT description FROM ClaimLink
            WHERE eligible = true AND superseded_by IS NULL AND (out.id = :id OR in.id = :id)
            ORDER BY submitted_at DESC, id LIMIT 3
        """, id=entity_id)
        return list(dict.fromkeys(row["description"][:220] for row in rows))

    def _find_claim(self, claim_id, *, session=None):
        rows = self._sql(f"SELECT {CLAIM_FIELDS} FROM ClaimLink WHERE id = :id", session=session, id=claim_id)
        return rows[0] if rows else None

    def get_current_claims(self, subject_id, relationship, *, limit=8):
        limit = max(1, min(int(limit), 24))
        rows = self._sql(f"""
            SELECT {CLAIM_FIELDS} FROM ClaimLink
            WHERE out.id = :subject AND relationship = :relationship AND eligible = true AND superseded_by IS NULL
            ORDER BY id LIMIT {limit}
        """, subject=subject_id, relationship=relationship)
        return self._with_evidence(rows)

    def correct_claim(self, claim_id, correction_id, changes):
        """Replace an interpretation while preserving evidence and compatible relationship history."""
        if not isinstance(correction_id, str) or not re.fullmatch(r"[a-zA-Z0-9._-]{1,128}", correction_id):
            raise ValueError("The correction identifier is invalid.")
        if not isinstance(changes, dict) or not changes or changes.keys() - set(INTERPRETATION_FIELDS):
            raise ValueError("Provide changes to the claim's interpretation.")
        with self._transaction() as session:
            original = self._find_claim(claim_id, session=session)
            if original is None:
                raise ClaimNotFound("Claim not found.")
            updates = self._interpretation_changes(original, changes)
            existing = self._find_claim(correction_id, session=session)
            if existing is not None:
                if original.get("corrected_by") != correction_id or any(
                    existing.get(key) != value for key, value in updates.items()
                ):
                    raise ClaimConflict("This correction identifier is already in use.")
            else:
                if not original["eligible"]:
                    raise ClaimConflict("This claim has been corrected. Open its replacement to make another correction.")
                if all(original.get(key) == value for key, value in updates.items()):
                    raise ValueError("Change at least one field before saving a correction.")
                subject = self.get_entity(updates["subject_id"], session=session)
                target = self.get_entity(updates["object_id"], session=session)
                if subject is None or target is None:
                    raise ValueError("Both endpoints of a claim must be known entities.")
                replacement = {
                    **updates, "id": correction_id, "corrected_from": claim_id,
                }
                replacement.update(self._corrected_history(original, replacement, session))
                self._insert_claim(replacement, subject, target, original["evidence_ids"], session)
                self._sql("""
                    UPDATE ClaimLink SET eligible = false, corrected_by = :replacement, search_text = null
                    WHERE id = :id
                """, session=session, id=claim_id, replacement=correction_id)
        return self.get_claim(correction_id)

    @staticmethod
    def _same_state_series(first, second):
        return first and second and all(first[key] == second[key] for key in ("subject_id", "relationship"))

    def _corrected_history(self, original, replacement, session):
        neighbors = {}
        for link, opposite in (("supersedes", "superseded_by"), ("superseded_by", "supersedes")):
            identifier = original.get(link)
            neighbor = self._find_claim(identifier, session=session) if identifier else None
            if neighbor and neighbor["eligible"] and neighbor.get(opposite) == original["id"]:
                neighbors[link] = neighbor
        links = {link: neighbor["id"] for link, neighbor in neighbors.items()
                 if self._same_state_series(neighbor, replacement)}
        bridge = not links and self._same_state_series(neighbors.get("supersedes"), neighbors.get("superseded_by"))
        for link, opposite in (("supersedes", "superseded_by"), ("superseded_by", "supersedes")):
            if link in neighbors:
                new_neighbor = replacement["id"] if link in links else neighbors[opposite]["id"] if bridge else None
                self._sql(f"UPDATE ClaimLink SET {opposite} = :neighbor WHERE id = :id", session=session,
                          id=neighbors[link]["id"], neighbor=new_neighbor)
        return links

    @staticmethod
    def _interpretation_changes(original, changes):
        interpretation = {key: original.get(key) for key in INTERPRETATION_FIELDS}
        for key, value in changes.items():
            if key == "dates":
                ArcadeGraph._validate_relationship_dates(value)
            elif key in ("attribution", "occasion") and value is None:
                pass
            elif not isinstance(value, str) or not value.strip() or len(value) > 4000:
                raise ValueError("Use nonempty text of up to 4000 characters for claim fields.")
            else:
                value = value.strip()
            if key == "relationship" and value != original["relationship"] and value not in RELATIONSHIPS:
                raise ValueError("Choose a supported relationship type.")
            interpretation[key] = value
        return interpretation

    @staticmethod
    def _validate_relationship_dates(dates):
        if not isinstance(dates, dict) or len(dates) > 24:
            raise ValueError("Provide up to 24 relationship dates.")
        for kind, details in dates.items():
            if (not isinstance(kind, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,49}", kind)
                    or not isinstance(details, dict) or not details.get("original")
                    or any(not isinstance(part, str) or not part.strip() or len(part) > 400
                           for part in details.values())):
                raise ValueError("Use relationship dates with their original wording.")
            start = details.get("from")
            end = details.get("to")
            try:
                if any(value and date.fromisoformat(value).isoformat() != value for value in (start, end)):
                    raise ValueError
            except ValueError as error:
                raise ValueError("Use calendar dates for the relationship date range.") from error
            if start and end and start > end:
                raise ValueError("The relationship date range must end on or after it starts.")

    def _with_evidence(self, rows):
        ids = list(dict.fromkeys(source for row in rows for source in row["evidence_ids"]))
        evidence = {}
        if ids:
            sources = self._query("SELECT id, payload FROM MemoryEvidence WHERE id IN :ids", ids=ids)
            evidence = {row["id"]: json.loads(row["payload"]) for row in sources}
        return [
            {**{key: value for key, value in row.items() if key != "evidence_ids"},
             "evidence": [evidence[source] for source in row["evidence_ids"] if source in evidence]}
            for row in rows
        ]

    def search_claims(self, query, limit=8, *, current=False):
        limit = max(1, min(int(limit), 24))
        words = re.findall(r"[^\W_]+", query[:2000].casefold())
        stop_words = {"a", "an", "the", "of", "to", "from", "in", "on", "at", "by", "or", "and",
                      "is", "was", "did", "i", "me", "my", "what", "which", "who", "where", "when", "how"}
        words = list(dict.fromkeys(word for word in words if word not in stop_words))[:24]
        if not words:
            return []
        query_text = " OR ".join(f'"{word}"' for word in words)
        scope_clause = "AND superseded_by IS NULL" if current else ""
        rows = self._query(f"""
            SELECT {CLAIM_FIELDS} FROM ClaimLink
            WHERE SEARCH_INDEX('ClaimLink[search_text]', :query) AND eligible = true {scope_clause}
            LIMIT :limit
        """, query=query_text, limit=limit)
        return self._with_evidence(rows)
