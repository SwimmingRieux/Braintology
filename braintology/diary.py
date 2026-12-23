from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
from uuid import uuid4

from .ingestion import initialize_ingestion
from .rich_text import clean_markup


class DiaryError(ValueError):
    """The author submitted a diary operation that could not be applied."""


class NoteNotFound(DiaryError):
    pass


class RevisionConflict(DiaryError):
    pass


def markup(html):
    if not isinstance(html, str) or len(html) > 80_000:
        raise DiaryError("A diary paragraph can contain up to 80,000 characters including formatting.")
    formatted, text = clean_markup(html)
    return (formatted, text) if text.strip(" \t\n\r\u200b\ufeff") else ("", "")


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


class Diary:
    def __init__(self, database):
        self.database = Path(database)
        self.database.parent.mkdir(parents=True, exist_ok=True)
        with self.transaction() as connection:
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS notes (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    folder TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    opened_at TEXT NOT NULL,
                    draft TEXT NOT NULL DEFAULT '',
                    draft_text TEXT NOT NULL DEFAULT '',
                    revision INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS paragraphs (
                    id TEXT PRIMARY KEY,
                    note_id TEXT NOT NULL REFERENCES notes(id),
                    position INTEGER NOT NULL,
                    html TEXT NOT NULL,
                    text TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    created_revision INTEGER NOT NULL,
                    UNIQUE (note_id, position)
                );
                CREATE TABLE IF NOT EXISTS inline_answers (
                    id TEXT PRIMARY KEY,
                    note_id TEXT NOT NULL REFERENCES notes(id),
                    after_position INTEGER NOT NULL,
                    question TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    response TEXT
                );
                CREATE INDEX IF NOT EXISTS inline_answers_by_note
                    ON inline_answers(note_id, after_position, created_at);
            """)
            initialize_ingestion(connection)

    def connect(self):
        connection = sqlite3.connect(self.database)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    @contextmanager
    def transaction(self, *, write=False):
        with closing(self.connect()) as connection, connection:
            if write:
                connection.execute("BEGIN IMMEDIATE")
            yield connection

    def create_note(self, title, folder="Diary"):
        if not isinstance(title, str) or not title.strip() or len(title) > 160:
            raise DiaryError("Enter a note title of up to 160 characters.")
        if not isinstance(folder, str) or len(folder) > 240:
            raise DiaryError("Enter a folder path of up to 240 characters.")
        parts = [part.strip() for part in folder.split("/") if part.strip()]
        if any(part in (".", "..") for part in parts):
            raise DiaryError("Use folder names separated by forward slashes.")
        now = timestamp()
        note_id = str(uuid4())
        with self.transaction() as connection:
            connection.execute(
                "INSERT INTO notes (id, title, folder, created_at, updated_at, opened_at) VALUES (?, ?, ?, ?, ?, ?)",
                (note_id, title.strip(), "/".join(parts) or "Diary", now, now, now),
            )
            return self._get_note(connection, note_id)

    def list_notes(self):
        with self.transaction() as connection:
            return [dict(row) for row in connection.execute("""
                SELECT id, title, folder, created_at, updated_at FROM notes
                ORDER BY folder COLLATE NOCASE, title COLLATE NOCASE, id
            """)]

    def search(self, query=""):
        if not isinstance(query, str) or len(query) > 160:
            raise DiaryError("Enter a search of up to 160 characters.")
        query = " ".join(query.split())
        with self.transaction() as connection:
            if not query:
                rows = connection.execute("""
                    SELECT id, title, folder, created_at, updated_at, '' AS excerpt, NULL AS paragraph_id
                    FROM notes ORDER BY opened_at DESC, id LIMIT 30
                """)
                return [dict(row) for row in rows]

            pattern = re.compile(re.escape(query), re.IGNORECASE)

            def match(text):
                found = pattern.search(" ".join(text.split()))
                return found.start() if found else -1

            connection.create_function("diary_match", 1, match, deterministic=True)
            rows = connection.execute("""
                SELECT notes.id, notes.title, notes.folder, notes.created_at, notes.updated_at,
                       completed.id AS paragraph_id, COALESCE(completed.text, notes.draft_text) AS matching_text
                FROM notes
                LEFT JOIN paragraphs AS completed ON completed.id = (
                    SELECT id FROM paragraphs
                    WHERE note_id = notes.id AND diary_match(text) >= 0
                    ORDER BY position LIMIT 1
                )
                WHERE diary_match(notes.title) >= 0 OR completed.id IS NOT NULL OR diary_match(notes.draft_text) >= 0
                ORDER BY CASE
                    WHEN diary_match(notes.title) = 0 THEN 0
                    WHEN diary_match(notes.title) >= 0 THEN 1
                    ELSE 2
                END, notes.opened_at DESC, notes.id
                LIMIT 30
            """)
            results = []
            for row in rows:
                result = dict(row)
                passage = " ".join(result.pop("matching_text").split())
                found = pattern.search(passage)
                result["excerpt"] = ""
                if found:
                    start = max(found.start() - 55, 0)
                    end = min(max(start + 155, found.end() + 35), len(passage))
                    result["excerpt"] = ("…" if start else "") + passage[start:end] + ("…" if end < len(passage) else "")
                results.append(result)
            return results

    def get_note(self, note_id):
        with self.transaction() as connection:
            connection.execute("UPDATE notes SET opened_at = ? WHERE id = ?", (timestamp(), note_id))
            return self._get_note(connection, note_id)

    def get_passage(self, note_id, paragraph_id, *, reply_id=None):
        if reply_id:
            with self.transaction() as connection:
                row = connection.execute("""
                    SELECT clarifications.*, notes.title FROM clarifications JOIN notes ON clarifications.note_id = notes.id
                    WHERE clarifications.note_id = ? AND clarifications.id = ?
                        AND json_extract(question, '$.evidence.paragraph_id') = ?
                """, (note_id, reply_id, paragraph_id)).fetchone()
                if row is None or row["reply"] is None:
                    return None
                text = json.loads(row["reply"]).get("text")
                if text is not None:
                    return {"title": row["title"], "created_at": row["replied_at"], "text": text,
                            "paragraph_id": paragraph_id, "reply_id": reply_id, "note_id": note_id}
                return None
        with self.transaction() as connection:
            passage = connection.execute("""
                SELECT paragraphs.*, notes.title FROM paragraphs JOIN notes ON notes.id = paragraphs.note_id
                WHERE paragraphs.note_id = ? AND paragraphs.id = ?
            """, (note_id, paragraph_id)).fetchone()
            return dict(passage) if passage else None

    def get_clarification_reply(self, note_id, question_id):
        with self.transaction() as connection:
            row = connection.execute("""
                SELECT question FROM clarifications WHERE note_id = ? AND id = ?
            """, (note_id, question_id)).fetchone()
        if row is None:
            raise NoteNotFound("That clarification could not be found.")
        paragraph_id = json.loads(row["question"])["evidence"]["paragraph_id"]
        passage = self.get_passage(note_id, paragraph_id, reply_id=question_id)
        if passage is None:
            raise NoteNotFound("That written reply could not be found.")
        return passage

    def list_clarifications(self, note_id):
        with self.transaction() as connection:
            self._find_note(connection, note_id)
            return [self._clarification(row) for row in connection.execute(
                "SELECT * FROM clarifications WHERE note_id = ? ORDER BY rowid", (note_id,),
            )]

    def reply_to_clarification(self, note_id, question_id, *, candidate_id=None, text=None):
        if (candidate_id is None) == (text is None):
            raise DiaryError("Choose a candidate or write a reply.")
        if candidate_id is not None and not isinstance(candidate_id, str):
            raise DiaryError("Choose one of the listed candidates.")
        if text is not None and (not isinstance(text, str) or not text.strip() or len(text) > 2000):
            raise DiaryError("Write a clarification of up to 2,000 characters.")
        with self.transaction(write=True) as connection:
            query = "SELECT * FROM clarifications WHERE note_id = ? AND id = ?"
            row = connection.execute(query, (note_id, question_id)).fetchone()
            if row is None:
                raise NoteNotFound("That clarification could not be found.")
            if candidate_id is not None:
                candidates = json.loads(row["question"])["candidates"]
                if all(candidate["id"] != candidate_id for candidate in candidates):
                    raise DiaryError("Choose one of the listed candidates.")
                reply = {"candidate_id": candidate_id}
            else:
                reply = {"text": text.strip()}
            if row["reply"] is not None:
                if json.loads(row["reply"]) != reply:
                    raise RevisionConflict("This clarification already has a reply.")
                return self._clarification(row)
            connection.execute("""
                UPDATE clarifications SET reply = ?, replied_at = ? WHERE id = ?
            """, (json.dumps(reply, ensure_ascii=False), timestamp(), question_id))
            return self._clarification(connection.execute(query, (note_id, question_id)).fetchone())

    @staticmethod
    def _clarification(row):
        question = json.loads(row["question"])
        del question["held_claims"]
        if row["reply"] is None:
            return {**question, "status": "pending"}
        return {**question, "status": "resolved" if row["resumed"] else "submitted",
                "reply": json.loads(row["reply"]), "replied_at": row["replied_at"]}

    def begin_answer(self, note_id, question, *, answer_id=None):
        if not isinstance(question, str) or not question.strip() or len(question) > 2000:
            raise DiaryError("Enter a question of up to 2,000 characters.")
        if answer_id is None:
            answer_id = str(uuid4())
        if not isinstance(answer_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", answer_id):
            raise DiaryError("The answer identifier is invalid.")
        question = question.strip()
        with self.transaction(write=True) as connection:
            self._find_note(connection, note_id)
            connection.execute("""
                INSERT INTO inline_answers (id, note_id, after_position, question, created_at)
                SELECT ?, ?, COALESCE(MAX(position), 0), ?, ? FROM paragraphs WHERE note_id = ?
                ON CONFLICT(id) DO NOTHING
            """, (answer_id, note_id, question, timestamp(), note_id))
            exchange = self._find_answer(connection, answer_id)
            if exchange["note_id"] != note_id or exchange["question"] != question:
                raise RevisionConflict("This answer identifier is already in use.")
            return exchange

    def finish_answer(self, answer_id, result):
        with self.transaction(write=True) as connection:
            connection.execute("""
                UPDATE inline_answers
                SET response = ?
                WHERE id = ? AND (response IS NULL OR json_extract(response, '$.status') != 'complete')
            """, (json.dumps(result, ensure_ascii=False), answer_id))
            return self._find_answer(connection, answer_id)

    def save_draft(self, note_id, html, *, revision=None):
        formatted, text = markup(html)
        with self.transaction(write=True) as connection:
            note = self._find_note(connection, note_id)
            self._check_revision(note, revision)
            if formatted == note["draft"]:
                return {"draft": formatted, "revision": note["revision"]}
            new_revision = note["revision"] + 1
            connection.execute("""
                UPDATE notes SET draft = ?, draft_text = ?, updated_at = ?, revision = ? WHERE id = ?
            """, (formatted, text, timestamp(), new_revision, note_id))
            return {"draft": formatted, "revision": new_revision}

    def append_paragraph(self, note_id, html, *, paragraph_id=None, revision=None, enqueue_construction=True):
        formatted, text = markup(html)
        if not text:
            raise DiaryError("Write something before finishing the paragraph.")
        if paragraph_id is None:
            paragraph_id = str(uuid4())
        if not isinstance(paragraph_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", paragraph_id):
            raise DiaryError("The paragraph identifier is invalid.")
        with self.transaction(write=True) as connection:
            note = self._find_note(connection, note_id)
            existing = connection.execute("SELECT * FROM paragraphs WHERE id = ?", (paragraph_id,)).fetchone()
            if existing is not None:
                if existing["note_id"] != note_id or existing["html"] != formatted:
                    raise RevisionConflict("This paragraph identifier is already in use.")
                paragraph = dict(existing)
                paragraph["revision"] = paragraph.pop("created_revision")
                return paragraph
            self._check_revision(note, revision)
            position = connection.execute("""
                SELECT COALESCE(MAX(position), 0) + 1 FROM paragraphs WHERE note_id = ?
            """, (note_id,)).fetchone()[0]
            now = timestamp()
            paragraph = dict(id=paragraph_id, note_id=note_id, position=position, html=formatted, text=text,
                             created_at=now)
            new_revision = note["revision"] + 1
            connection.execute("""
                INSERT INTO paragraphs (id, note_id, position, html, text, created_at, created_revision)
                VALUES (:id, :note_id, :position, :html, :text, :created_at, :created_revision)
            """, {**paragraph, "created_revision": new_revision})
            connection.execute("INSERT INTO construction_jobs (paragraph_id, offset) VALUES (?, ?)",
                               (paragraph_id, 0 if enqueue_construction else None))
            connection.execute("""
                UPDATE notes SET draft = '', draft_text = '', updated_at = ?, revision = ? WHERE id = ?
            """, (now, new_revision, note_id))
            return {**paragraph, "revision": new_revision}

    @staticmethod
    def _check_revision(note, revision):
        if revision is None:
            return
        if type(revision) is not int or revision < 0:
            raise DiaryError("The note revision is invalid.")
        if note["revision"] != revision:
            raise RevisionConflict("This note changed in another window. Copy your draft before reopening the note.")

    @staticmethod
    def _find_note(connection, note_id):
        note = connection.execute("SELECT * FROM notes WHERE id = ?", (note_id,)).fetchone()
        if note is None:
            raise NoteNotFound("That note could not be found.")
        return note

    @staticmethod
    def _answer(row):
        exchange = dict(row)
        response = exchange.pop("response")
        return {**exchange, **(json.loads(response) if response else {"status": "pending"})}

    def _find_answer(self, connection, answer_id):
        return self._answer(connection.execute(
            "SELECT * FROM inline_answers WHERE id = ?", (answer_id,),
        ).fetchone())

    def _get_note(self, connection, note_id):
        note = dict(self._find_note(connection, note_id))
        del note["draft_text"]
        note["paragraphs"] = [dict(row) for row in connection.execute("""
            SELECT id, note_id, position, html, text, created_at FROM paragraphs WHERE note_id = ? ORDER BY position
        """, (note_id,))]
        note["answers"] = [self._answer(row) for row in connection.execute("""
            SELECT * FROM inline_answers WHERE note_id = ? ORDER BY after_position, created_at, id
        """, (note_id,))]
        return note
