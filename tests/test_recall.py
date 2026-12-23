from pathlib import Path
import tempfile
import threading
import unittest

from braintology.diary import Diary
from braintology.web import create_server
import test_diary


class RecallWorkflow(unittest.TestCase):
    request = test_diary.DiaryWorkflow.request
    stop_server = test_diary.DiaryWorkflow.stop_server

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.database = Path(temporary.name) / "diary.sqlite3"

    def start_server(self, agent):
        self.server = create_server(Diary(self.database), port=0, answer_agent=agent)
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01})
        self.thread.start()

    def test_confirmed_question_and_citation_survive_reopening(self):
        questions = []

        class Agent:
            def answer(self, question):
                questions.append(question)
                return {
                    "text": "Ellis joined the Orchard team.",
                    "insufficient": False,
                    "citations": [{"id": passage["id"], "note_id": source["id"], "paragraph_id": passage["id"]}],
                }

        self.start_server(Agent())
        try:
            source = self.request("POST", "/api/notes", {"title": "Orchard handoff"})
            passage = self.request("POST", f"/api/notes/{source['id']}/paragraphs", {
                "html": "Ellis joined the <b>Orchard</b> team in early May.",
            })
            note = self.request("POST", "/api/notes", {"title": "At the orchard"})
            path = f"/api/notes/{note['id']}"
            self.request("PUT", f"{path}/draft", {"html": "Checking my notes before the meeting."})
            request = {"id": "orchard-answer", "question": "Which team did Ellis join?"}
            answer = self.request("POST", f"{path}/answers", request)
            self.assertEqual(self.request("POST", f"{path}/answers", request), answer)
        finally:
            self.stop_server()

        self.start_server(None)
        self.addCleanup(self.stop_server)
        reopened = self.request("GET", path)
        self.assertEqual(questions, ["Which team did Ellis join?"])
        self.assertEqual(reopened["draft"], "Checking my notes before the meeting.")
        self.assertEqual(reopened["paragraphs"], [])
        self.assertEqual(reopened["answers"], [answer])
        self.assertEqual(answer["question"], "Which team did Ellis join?")
        citation = answer["citations"][0]
        self.assertEqual((citation["title"], citation["text"]),
                         ("Orchard handoff", "Ellis joined the Orchard team in early May."))
        original = self.request("GET", f"/api/notes/{citation['note_id']}")
        self.assertEqual(original["paragraphs"][0]["id"], citation["paragraph_id"])

    def test_a_citation_with_a_missing_source_cannot_support_an_answer(self):
        class Agent:
            def answer(self, question):
                return {"text": "Ellis joined the Orchard team.", "insufficient": False, "citations": [{
                    "id": "missing", "note_id": "not-a-note", "paragraph_id": "missing",
                }]}

        self.start_server(Agent())
        self.addCleanup(self.stop_server)
        note = self.request("POST", "/api/notes", {"title": "Missing sources"})
        answer = self.request("POST", f"/api/notes/{note['id']}/answers", {"question": "Which team did Ellis join?"})

        self.assertEqual(answer["citations"], [])
        self.assertTrue(answer["insufficient"])
        self.assertIn("does not contain enough evidence", answer["text"])
