"""Schedule and durably complete construction work for committed prose."""

from contextlib import closing, contextmanager
import json
import logging
import os
import re
import sqlite3
from threading import Event, Thread

from .construction import ConstructionInvalid, clarification_scope, stable_id
from .generation import GenerationUnavailable
from .graph import GraphUnavailable


def initialize_ingestion(connection):
    connection.executescript("""
        CREATE TABLE IF NOT EXISTS construction_jobs (
            paragraph_id TEXT PRIMARY KEY REFERENCES paragraphs(id),
            offset INTEGER DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS construction_pending_jobs
            ON construction_jobs(paragraph_id) WHERE offset IS NOT NULL;
        CREATE TABLE IF NOT EXISTS construction_runs (
            id INTEGER PRIMARY KEY,
            note_id TEXT NOT NULL REFERENCES notes(id),
            targets TEXT NOT NULL,
            reference TEXT NOT NULL,
            outcome TEXT,
            published INTEGER NOT NULL DEFAULT 0
        );
        CREATE UNIQUE INDEX IF NOT EXISTS construction_one_active_run
            ON construction_runs(published) WHERE published = 0;
        CREATE TABLE IF NOT EXISTS clarifications (
            id TEXT PRIMARY KEY,
            note_id TEXT NOT NULL REFERENCES notes(id),
            question TEXT NOT NULL,
            reply TEXT,
            replied_at TEXT,
            outcome TEXT,
            resumed INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS clarifications_by_note ON clarifications(note_id);
        INSERT OR IGNORE INTO clarifications (id, note_id, question)
            SELECT json_extract(item.value, '$.id'), note_id, item.value
            FROM construction_runs, json_each(outcome, '$.clarifications') AS item
            WHERE published = 1;
        INSERT OR IGNORE INTO construction_jobs (paragraph_id)
            SELECT id FROM paragraphs;
    """)


def save_clarifications(connection, note_id, questions):
    connection.executemany("""
        INSERT OR IGNORE INTO clarifications (id, note_id, question) VALUES (?, ?, ?)
    """, [(question["id"], note_id, json.dumps(question, ensure_ascii=False)) for question in questions])


class ConstructionWorker:
    def __init__(self, diary, agent, *, batch_size=4):
        if not 1 <= batch_size <= 24:
            raise ValueError("The construction batch size must be between 1 and 24.")
        self.diary = diary
        self.agent = agent
        self.batch_size = batch_size

    @classmethod
    def from_environment(cls, diary, agent):
        return cls(diary, agent, batch_size=int(os.environ.get("BRAINTOLOGY_CONSTRUCTION_BATCH_SIZE", "4")))

    @staticmethod
    def _section(paragraph, start, end):
        paragraph_id = paragraph["id"]
        size = len(paragraph["text"])
        section_id = paragraph_id if start == 0 and end == size else stable_id("section", paragraph_id, start, end)
        return {
            "id": section_id, "paragraph_id": paragraph_id, "note_id": paragraph["note_id"],
            "text": paragraph["text"][start:end], "created_at": paragraph["created_at"],
            "start": start, "end": end, "paragraph_length": size,
        }

    @staticmethod
    def _largest_prefix(text, fits):
        start, end = 0, len(text) + 1
        while end - start > 1:
            middle = (start + end) // 2
            if fits(middle):
                start = middle
            else:
                end = middle
        if start and start < len(text):
            boundary = max(text.rfind(delimiter, start // 2, start) for delimiter in ("\n", ". ", "? ", "! "))
            if boundary < 0:
                boundary = text.rfind(" ", start // 2, start)
            if boundary >= 0:
                return boundary + 1
        return start

    def _plan(self, connection):
        rows = connection.execute("""
            SELECT paragraphs.id, note_id, position, text, created_at, offset
            FROM construction_jobs JOIN paragraphs ON paragraphs.id = paragraph_id
            WHERE offset IS NOT NULL
            ORDER BY paragraphs.rowid LIMIT ?
        """, (self.batch_size,)).fetchall()
        if not rows:
            return None
        first = rows[0]
        targets = []
        for paragraph in rows:
            if paragraph["note_id"] != first["note_id"] or paragraph["position"] != first["position"] + len(targets):
                break
            start = paragraph["offset"]
            target = self._section(paragraph, start, len(paragraph["text"]))
            if not self.agent.fits([*targets, target], []):
                if not targets:
                    size = self._largest_prefix(paragraph["text"][start:], lambda length: self.agent.fits([
                        self._section(paragraph, start, start + length),
                    ], []))
                    if not size:
                        raise ConstructionInvalid("The input budget cannot fit the next target character.")
                    targets.append(self._section(paragraph, start, start + size))
                break
            targets.append(target)

        earlier = connection.execute("""
            SELECT position, text FROM paragraphs WHERE note_id = ? AND position < ?
            ORDER BY position DESC LIMIT 64
        """, (first["note_id"], first["position"])).fetchall()
        replies = connection.execute("""
            SELECT paragraphs.position, question, reply, outcome
            FROM clarifications JOIN paragraphs ON paragraphs.id = json_extract(question, '$.evidence.paragraph_id')
            WHERE clarifications.note_id = ? AND paragraphs.position < ? AND resumed = 1
            ORDER BY position DESC, clarifications.rowid DESC LIMIT 16
        """, (first["note_id"], first["position"]))
        reference = self._select_reference(targets, [*map(dict, earlier), *self._reply_references(replies)], first)
        targets_json, reference_json = json.dumps(targets), json.dumps(reference)
        run_id = connection.execute("""
            INSERT INTO construction_runs (note_id, targets, reference) VALUES (?, ?, ?)
        """, (first["note_id"], targets_json, reference_json)).lastrowid
        return {"id": run_id, "note_id": first["note_id"], "targets": targets_json,
                "reference": reference_json, "outcome": None}

    @staticmethod
    def _reply_references(rows):
        for row in rows:
            question = json.loads(row["question"])
            reply = json.loads(row["reply"])
            selected = json.loads(row["outcome"])["resolution"]
            yield {
                "position": row["position"], "text": question.get("excerpt", question["evidence"]["text"])[:360],
                "clarification": {
                    "mention": question["mention"], "question": question["question"], **reply,
                    **({"selected": {key: selected[key] for key in ("id", "name")}} if selected else {}),
                },
            }

    def _select_reference(self, targets, earlier, first):
        target_words = set(re.findall(r"[^\W_]{4,}", " ".join(target["text"] for target in targets).casefold()))

        def relevance(paragraph):
            content = paragraph["text"] + " " + json.dumps(paragraph.get("clarification", {}), ensure_ascii=False)
            overlap = target_words.intersection(re.findall(r"[^\W_]{4,}", content.casefold()))
            return len(overlap), "clarification" in paragraph, paragraph["position"]

        ranked = sorted(earlier, key=relevance, reverse=True)
        if first["offset"]:
            ranked.insert(0, {"position": first["position"], "text": first["text"][:first["offset"]]})
        chosen = []
        for paragraph in ranked:
            entry = {key: value for key, value in paragraph.items() if key != "position"}
            reference = [value for _, value in chosen]
            if self.agent.fits(targets, [*reference, entry]):
                chosen.append((paragraph["position"], entry))
                continue
            if "clarification" in entry:
                continue
            text = entry["text"]
            fits = lambda length: self.agent.fits(targets, [*reference, {"text": text[-length:]}])
            size = self._largest_prefix(text[::-1], fits)
            if size:
                chosen.append((paragraph["position"], {"text": text[-size:]}))
                break
        return [entry for _, entry in sorted(chosen, key=lambda item: item[0])]

    def run_once(self):
        """Process the next contiguous batch or resume an interrupted batch."""
        lock_path = self.diary.database.resolve().with_suffix(self.diary.database.suffix + ".construction.lock")
        # A separate database serializes workers without locking out diary edits during generation.
        with closing(sqlite3.connect(lock_path, timeout=0)) as lock:
            try:
                lock.execute("BEGIN EXCLUSIVE")
            except sqlite3.OperationalError as error:
                if str(error) == "database is locked":
                    return False
                raise
            with self.diary.transaction(write=True) as connection:
                run = connection.execute("SELECT * FROM construction_runs WHERE published = 0").fetchone()
                clarification = None
                if run is not None and run["outcome"] is None and not self.agent.fits(
                    json.loads(run["targets"]), json.loads(run["reference"])
                ):
                    connection.execute("DELETE FROM construction_runs WHERE id = ?", (run["id"],))
                    run = None
                if run is None:
                    clarification = connection.execute("""
                        SELECT * FROM clarifications WHERE reply IS NOT NULL AND resumed = 0
                        ORDER BY replied_at, id LIMIT 1
                    """).fetchone()
                    if clarification is None:
                        run = self._plan(connection)
            if clarification is not None:
                self._resume(clarification)
                return True
            if run is None:
                return False

            targets = json.loads(run["targets"])
            if run["outcome"] is None:
                # A crash after ArcadeDB commits can replay this outcome using the same operation IDs.
                outcome = self.agent.construct(targets, json.loads(run["reference"]))
                with self.diary.transaction(write=True) as connection:
                    connection.execute("UPDATE construction_runs SET outcome = ? WHERE id = ?",
                                       (json.dumps(outcome, ensure_ascii=False), run["id"]))
            else:
                outcome = json.loads(run["outcome"])

            self.agent.publish(outcome)
            with self.diary.transaction(write=True) as connection:
                for target in targets:
                    offset = None if target["end"] == target["paragraph_length"] else target["end"]
                    connection.execute("UPDATE construction_jobs SET offset = ? WHERE paragraph_id = ?",
                                       (offset, target["paragraph_id"]))
                save_clarifications(connection, run["note_id"], outcome["clarifications"])
                connection.execute("UPDATE construction_runs SET published = 1 WHERE id = ?", (run["id"],))
            return True

    def _resume(self, row):
        if row["outcome"] is None:
            question = json.loads(row["question"])
            requirements = {item["id"]: {} for item in question["held_claims"]}
            resolutions = {}
            with self.diary.transaction() as connection:
                related = connection.execute("""
                    SELECT question, outcome, resumed FROM clarifications
                    WHERE note_id = ? AND json_extract(question, '$.evidence.paragraph_id') = ?
                """, (row["note_id"], question["evidence"]["paragraph_id"])) if requirements else ()
                for item in related:
                    candidate = json.loads(item["question"])
                    scope = clarification_scope(candidate)
                    for claim in candidate["held_claims"]:
                        if claim["id"] in requirements:
                            requirements[claim["id"]].setdefault(claim["endpoint"], set()).add(scope)
                    if item["resumed"]:
                        resolution = json.loads(item["outcome"])["resolution"]
                        if resolution:
                            resolutions[scope] = resolution
            outcome = self.agent.resume(question, json.loads(row["reply"]), row["replied_at"], resolutions, requirements)
            with self.diary.transaction(write=True) as connection:
                connection.execute("UPDATE clarifications SET outcome = ? WHERE id = ?",
                                   (json.dumps(outcome, ensure_ascii=False), row["id"]))
        else:
            outcome = json.loads(row["outcome"])
        self.agent.publish(outcome)
        with self.diary.transaction(write=True) as connection:
            save_clarifications(connection, row["note_id"], outcome["clarifications"])
            connection.execute("UPDATE clarifications SET resumed = 1 WHERE id = ?", (row["id"],))

    def pending_clarifications(self, note_id):
        """Return open questions belonging to successfully published runs."""
        with self.diary.transaction() as connection:
            rows = connection.execute("""
                SELECT question FROM clarifications WHERE note_id = ? AND reply IS NULL ORDER BY rowid
            """, (note_id,))
            return [json.loads(row["question"]) for row in rows]

    @contextmanager
    def background(self):
        stopping = Event()
        thread = Thread(target=self._serve, args=(stopping,), name="diary-construction", daemon=True)
        thread.start()
        try:
            yield
        finally:
            stopping.set()
            thread.join(timeout=1)

    def _serve(self, stopping):
        delay = 1
        while not stopping.is_set():
            try:
                progressed = self.run_once()
            except (ConstructionInvalid, GenerationUnavailable, GraphUnavailable, sqlite3.OperationalError) as error:
                logging.warning("Diary construction will retry in %d seconds. %s", delay, error)
                stopping.wait(delay)
                delay = min(delay * 2, 60)
            else:
                delay = 1
                if not progressed:
                    stopping.wait(0.25)
