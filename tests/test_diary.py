import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

from braintology.diary import Diary
from braintology.web import create_server


class DiaryWorkflow(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.database = Path(temporary.name) / "diary.sqlite3"
        self.start_server()
        self.addCleanup(self.stop_server)

    def start_server(self):
        self.server = create_server(Diary(self.database), port=0)
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01})
        self.thread.start()

    def stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def request(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        request = Request(self.base + path, data=data, method=method)
        if data is not None:
            request.add_header("Content-Type", "application/json")
        with build_opener(ProxyHandler({})).open(request, timeout=5) as response:
            return json.load(response)

    def test_create_and_reopen_note_from_the_folder_tree(self):
        note = self.request("POST", "/api/notes", {"title": "A January walk", "folder": "Diary/Trips"})

        self.stop_server()
        self.start_server()
        listing = self.request("GET", "/api/notes")
        reopened = self.request("GET", f"/api/notes/{listing[0]['id']}")

        self.assertEqual((listing[0]["folder"], reopened["id"], reopened["title"], reopened["paragraphs"]),
                         ("Diary/Trips", note["id"], "A January walk", []))

    def test_reopening_keeps_completed_formatting_order_and_the_active_draft(self):
        note = self.request("POST", "/api/notes", {"title": "Morning notes"})
        path = f"/api/notes/{note['id']}"
        first = self.request("POST", f"{path}/paragraphs", {
            "html": "<b>Fog</b><br>over the hills.", "revision": 0,
        })
        second = self.request("POST", f"{path}/paragraphs", {
            "html": "We walked <i>past</i> the garden.", "revision": first["revision"],
        })
        self.request("PUT", f"{path}/draft", {
            "html": "Next time<br><u>bring a map</u>", "revision": second["revision"],
        })

        self.stop_server()
        self.start_server()
        reopened = self.request("GET", path)

        self.assertEqual(reopened["draft"], "Next time<br><u>bring a map</u>")
        self.assertEqual([(paragraph["id"], paragraph["position"], paragraph["html"], paragraph["text"])
                          for paragraph in reopened["paragraphs"]], [
            (first["id"], 1, "<b>Fog</b><br>over the hills.", "Fog\nover the hills."),
            (second["id"], 2, "We walked <i>past</i> the garden.", "We walked past the garden."),
        ])

    def test_search_ranks_title_matches_and_shows_matching_prose_and_folder(self):
        title_match = self.request("POST", "/api/notes", {"title": "Garden plans", "folder": "Diary/Projects"})
        text_match = self.request("POST", "/api/notes", {"title": "Sunday", "folder": "Diary/Trips"})
        self.request("POST", f"/api/notes/{text_match['id']}/paragraphs", {
            "html": "We walked <strong>through the garden</strong> with Rae.",
        })

        results = self.request("GET", "/api/search?q=Garden")

        self.assertEqual([(result["id"], result["folder"], result["excerpt"]) for result in results], [
            (title_match["id"], "Diary/Projects", ""),
            (text_match["id"], "Diary/Trips", "We walked through the garden with Rae."),
        ])
        self.assertEqual(self.request("GET", f"/api/notes/{results[1]['id']}")["title"], "Sunday")
        self.assertEqual(self.request("GET", "/api/search")[0]["id"], text_match["id"])

    def test_retrying_a_completion_preserves_the_next_draft(self):
        note = self.request("POST", "/api/notes", {"title": "A walk"})
        path = f"/api/notes/{note['id']}"
        completion = {"id": "first-walk", "revision": 0, "html": "Arrived at the lake."}
        first = self.request("POST", f"{path}/paragraphs", completion)
        self.request("PUT", f"{path}/draft", {"revision": first["revision"], "html": "The next day"})

        retry = self.request("POST", f"{path}/paragraphs", completion)
        with self.assertRaises(HTTPError) as conflict:
            self.request("PUT", f"{path}/draft", {"revision": retry["revision"], "html": "Arrived at the lake."})

        self.assertEqual(conflict.exception.code, 409)
        reopened = self.request("GET", path)
        self.assertEqual(reopened["draft"], "The next day")
        self.assertEqual([paragraph["id"] for paragraph in reopened["paragraphs"]], ["first-walk"])
