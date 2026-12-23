import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener
from base64 import b64encode
from uuid import uuid4

from braintology.diary import Diary
from braintology.graph import ArcadeGraph
from braintology.recall import AnswerAgent
from braintology.web import create_server
import test_diary


@unittest.skipUnless(os.environ.get("BRAINTOLOGY_TEST_ARCADE_URL"), "ArcadeDB integration service is unconfigured")
class ArcadeGraphWorkflow(unittest.TestCase):
    request = test_diary.DiaryWorkflow.request
    stop_server = test_diary.DiaryWorkflow.stop_server

    def setUp(self):
        url = os.environ["BRAINTOLOGY_TEST_ARCADE_URL"]
        user = os.environ["BRAINTOLOGY_TEST_ARCADE_USER"]
        password = os.environ["BRAINTOLOGY_TEST_ARCADE_PASSWORD"]
        database = "RecallTest_" + uuid4().hex

        def database_command(action):
            credential = b64encode(f"{user}:{password}".encode()).decode()
            request = Request(url.rstrip("/") + "/server", headers={
                "Authorization": f"Basic {credential}", "Content-Type": "application/json",
            }, data=json.dumps({"command": f"{action} database {database}"}).encode())
            with build_opener(ProxyHandler({})).open(request, timeout=5):
                pass

        database_command("create")
        self.addCleanup(database_command, "drop")
        self.graph = ArcadeGraph(url, database, user, password)
        self.graph.initialize()

    def test_seeded_claims_keep_identity_evidence_and_independent_dates(self):
        people = [{"id": "ellis", "name": "Ellis", "labels": ["Person", "Coworker"]},
                  {"id": "orchard", "name": "Orchard", "labels": ["Team"]}]
        evidence = {"id": "source-one", "note_id": "june", "paragraph_id": "entry",
                    "text": "Ellis joined the Orchard team in early May."}
        claim = {"id": "orchard-membership", "subject_id": "ellis", "object_id": "orchard",
                 "relationship": "member_of", "description": "Ellis's membership in Orchard",
                 "attribution": "diary author", "occasion": "handoff meeting",
                 "dates": {"join": {"original": "early May", "from": "2026-05-01", "to": "2026-05-10"}},
                 "evidence": [evidence]}

        self.graph.publish(people, [claim])
        self.graph.initialize()
        first = self.graph.get_claim("orchard-membership")
        self.graph.publish(people, [claim])
        matched = self.graph.search_claims("Which group did Ellis join?")

        self.assertEqual(self.graph.get_entity("ellis"), people[0])
        self.assertEqual(matched, [first])
        self.assertEqual((first["subject_id"], first["object_id"], first["relationship"]),
                         ("ellis", "orchard", "member_of"))
        self.assertEqual((first["attribution"], first["occasion"]), ("diary author", "handoff meeting"))
        self.assertEqual(first["dates"], claim["dates"])
        self.assertRegex(first["submitted_at"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertNotEqual(first["submitted_at"], "2026-05-01")
        self.assertEqual(first["evidence"], [evidence])
        self.assertEqual(self.graph.search_claims("rainfall"), [])

    def test_rejected_claim_leaves_no_staged_entities_in_memory(self):
        with self.assertRaises(ValueError):
            self.graph.publish([
                {"id": "ellis", "name": "Ellis", "labels": ["Person"]},
            ], [{
                "id": "missing-team", "subject_id": "ellis", "object_id": "missing",
                "relationship": "member_of", "description": "Unresolved team membership", "evidence": [],
            }])

        self.assertIsNone(self.graph.get_entity("ellis"))
        self.assertIsNone(self.graph.get_claim("missing-team"))

    def test_correcting_an_inspected_claim_changes_fresh_recall_and_preserves_the_original(self):
        class Generation:
            def chat(self, messages, *, tools=None, schema=None):
                if tools:
                    return {"content": ""}
                claims = next(json.loads(message["content"]) for message in messages if message["role"] == "tool")
                return {"content": json.dumps({"text": claims[0]["description"], "insufficient": False,
                                               "citation_ids": [claims[0]["evidence"][0]["id"]]})}

        self.start_claim_server(AnswerAgent(self.graph, Generation()))

        note = self.request("POST", "/api/notes", {"title": "Orchard handoff"})
        note_path = f"/api/notes/{note['id']}"
        passage = self.request("POST", f"{note_path}/paragraphs", {
            "html": "Ellis helped with the <b>Orchard</b> handoff in early May.",
        })
        self.graph.publish([
            {"id": "ellis", "name": "Ellis", "labels": ["Person"]},
            {"id": "orchard", "name": "Orchard", "labels": ["Team"]},
        ], [{
            "id": "misread-handoff", "subject_id": "ellis", "object_id": "orchard",
            "relationship": "member_of", "description": "Ellis joined the Orchard team.",
            "attribution": "diary author", "occasion": "handoff",
            "dates": {"join": {"original": "early May", "from": "2026-05-01", "to": "2026-05-10"}},
            "evidence": [{"id": passage["id"], "note_id": note["id"], "paragraph_id": passage["id"],
                          "text": passage["text"]}],
        }])

        question = {"question": "What did Ellis do with Orchard?"}
        prior = self.request("POST", f"{note_path}/answers", question)
        self.assertEqual(prior["text"], "Ellis joined the Orchard team.")
        [claim_id] = prior["citations"][0]["claim_ids"]
        claim_path = f"/api/claims/{claim_id}"
        original = self.request("GET", claim_path)
        self.assertEqual((original["subject"], original["relationship"], original["object"]),
                         ("Ellis", "member_of", "Orchard"))
        self.assertEqual((original["attribution"], original["occasion"]), ("diary author", "handoff"))
        self.assertEqual(original["dates"]["join"]["original"], "early May")
        self.assertRegex(original["submitted_at"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertEqual(original["evidence"][0]["text"], passage["text"])
        self.assertEqual(self.request("GET", "/api/claim-entities?q=chard"), [
            {"id": "orchard", "name": "Orchard", "labels": ["Team"]},
        ])

        correction = {"id": "corrected-handoff", "changes": {
            "relationship": "worked_on", "description": "Ellis helped with the Orchard handoff.", "dates": {},
        }}
        replacement = self.request("POST", f"{claim_path}/corrections", correction)
        self.assertEqual(self.request("POST", f"{claim_path}/corrections", correction), replacement)
        self.assertEqual(replacement["corrected_from"], claim_id)
        retired = self.request("GET", claim_path)
        self.assertFalse(retired["eligible"])
        self.assertEqual(retired["corrected_by"], replacement["id"])
        self.assertEqual(retired["submitted_at"], original["submitted_at"])
        self.assertEqual(retired["dates"], original["dates"])
        self.assertEqual(retired["evidence"], replacement["evidence"])
        with self.assertRaises(HTTPError) as conflict:
            self.request("POST", f"{claim_path}/corrections", {**correction, "id": "stale-correction"})
        self.assertEqual(conflict.exception.code, 409)

        fresh = self.request("POST", f"{note_path}/answers", question)
        self.assertEqual(fresh["text"], "Ellis helped with the Orchard handoff.")
        [citation] = fresh["citations"]
        self.assertEqual(citation["claim_ids"], [replacement["id"]])
        reopened = self.request("GET", f"/api/notes/{citation['note_id']}")
        self.assertIn(prior, reopened["answers"])
        self.assertEqual(reopened["paragraphs"][0]["id"], citation["paragraph_id"])
        self.assertEqual(reopened["paragraphs"][0]["html"], passage["html"])

    def test_correcting_a_historical_membership_preserves_the_transfer_and_its_evidence(self):
        self.start_claim_server()
        note = self.request("POST", "/api/notes", {"title": "Ellis's teams"})
        source = f"/api/notes/{note['id']}/paragraphs"
        joined = self.request("POST", source, {"html": "Ellis joined the Orchard team in early May."})
        moved = self.request("POST", source, {"html": "Ellis moved from Orchard to Meadow on August 10."})
        entities = [
            {"id": "ellis", "name": "Ellis", "labels": ["Person"]},
            {"id": "orchard", "name": "Orchard", "labels": ["Team"]},
            {"id": "meadow", "name": "Meadow", "labels": ["Team"]},
        ]
        claims = [
            {"id": "first-team", "subject_id": "ellis", "object_id": "orchard", "relationship": "member_of",
             "description": "Ellis joined Orchard in May.",
             "dates": {"join": {"original": "early May"}}, "evidence": [self.evidence(joined)]},
            {"id": "second-team", "subject_id": "ellis", "object_id": "meadow", "relationship": "member_of",
             "description": "Ellis transferred to Meadow.", "supersedes": "first-team",
             "dates": {"join": {"original": "August 10", "from": "2026-08-10", "to": "2026-08-10"}},
             "evidence": [self.evidence(moved)]},
        ]
        self.graph.publish(entities, claims)
        self.graph.publish(entities, claims)

        historical = self.request("GET", "/api/claims/first-team")
        current = self.request("GET", "/api/claims/second-team")
        self.assertTrue(historical["eligible"])
        self.assertEqual(historical["superseded_by"], current["id"])
        self.assertFalse(historical.get("corrected_by"))

        replacement = self.request("POST", "/api/claims/first-team/corrections", {
            "id": "corrected-first-team", "changes": {"description": "Ellis joined Orchard in early May."},
        })
        later = self.request("GET", "/api/claims/second-team")
        self.assertTrue(replacement["eligible"])
        self.assertEqual(replacement["superseded_by"], later["id"])
        self.assertEqual(replacement["evidence"], historical["evidence"])
        self.assertEqual(later["supersedes"], replacement["id"])
        self.assertEqual(later["evidence"], current["evidence"])
        self.assertEqual([claim["id"] for claim in self.graph.get_current_claims("ellis", "member_of")],
                         ["second-team"])

        updated_current = self.request("POST", "/api/claims/second-team/corrections", {
            "id": "corrected-second-team", "changes": {"description": "Ellis transferred to Meadow on August 10."},
        })
        returned = self.request("POST", source, {"html": "Ellis transferred back to Orchard on December 11."})
        self.graph.publish([], [{
            "id": "return-to-orchard", "subject_id": "ellis", "object_id": "orchard", "relationship": "member_of",
            "description": "Ellis transferred back to Orchard.", "supersedes": "second-team",
            "evidence": [self.evidence(returned)],
        }])
        latest = self.request("GET", "/api/claims/return-to-orchard")
        self.assertEqual(latest["supersedes"], updated_current["id"])
        self.assertEqual([claim["id"] for claim in self.graph.get_current_claims("ellis", "member_of")],
                         [latest["id"]])

    def test_correcting_an_incompatible_state_reconnects_the_remaining_history(self):
        self.start_claim_server()
        entities = [{"id": name, "name": name.title(), "labels": [label]} for name, label in [
            ("ellis", "Person"), ("rae", "Person"), ("orchard", "Team"), ("meadow", "Team"), ("willow", "Team"),
        ]]
        self.graph.publish(entities, [
            {"id": team, "subject_id": "ellis", "object_id": team, "relationship": "member_of",
             "description": f"Ellis joined {team.title()}.", "supersedes": before, "evidence": []}
            for team, before in [("orchard", None), ("meadow", "orchard"), ("willow", "meadow")]
        ])

        corrected = self.request("POST", "/api/claims/meadow/corrections", {
            "id": "rae-meadow", "changes": {"subject_id": "rae", "description": "Rae joined Meadow."},
        })
        self.assertIsNone(corrected.get("supersedes"))
        self.assertIsNone(corrected.get("superseded_by"))
        self.assertEqual(self.request("GET", "/api/claims/orchard")["superseded_by"], "willow")
        self.assertEqual(self.request("GET", "/api/claims/willow")["supersedes"], "orchard")
        self.assertEqual([claim["id"] for claim in self.graph.get_current_claims("rae", "member_of")], ["rae-meadow"])

        corrected = self.request("POST", "/api/claims/willow/corrections", {
            "id": "ellis-willow-project", "changes": {"relationship": "worked_on"},
        })
        self.assertIsNone(corrected.get("supersedes"))
        self.assertEqual([claim["id"] for claim in self.graph.get_current_claims("ellis", "member_of")], ["orchard"])

    def test_exact_rich_text_citation_is_validated_for_recall_and_claim_inspection(self):
        class Generation:
            def chat(self, messages, *, tools=None, schema=None):
                if tools:
                    return {}
                claims = next(json.loads(message["content"]) for message in messages if message["role"] == "tool")
                return {"content": json.dumps({"text": claims[0]["description"], "insufficient": False,
                                               "citation_ids": [claims[0]["evidence"][0]["id"]]})}

        self.start_claim_server(AnswerAgent(self.graph, Generation()))
        note = self.request("POST", "/api/notes", {"title": "Orchard handoff"})
        path = f"/api/notes/{note['id']}"
        passage = self.request("POST", f"{path}/paragraphs", {
            "html": "🌿 Earlier notes.<br>Ellis joined the <b>Orchard</b><br><em>team</em> in May. Later notes.",
        })
        quote = "the Orchard\nteam in May"
        self.graph.publish([
            {"id": "ellis", "name": "Ellis", "labels": ["Person"]},
            {"id": "orchard", "name": "Orchard", "labels": ["Team"]},
            {"id": "meadow", "name": "Meadow", "labels": ["Team"]},
        ], [
            {"id": team, "subject_id": "ellis", "object_id": team, "relationship": "member_of",
             "description": f"Ellis joined {team.title()}.", "evidence": [
                 {**self.evidence(passage), "id": team + "-excerpt", "text": quote, "start": start, "end": 53},
             ]}
            for team, start in [("orchard", 30), ("meadow", 31)]
        ])
        answer = self.request("POST", f"{path}/answers", {"question": "Orchard?"})
        citation, = answer["citations"]
        self.assertEqual((citation["start"], citation["end"], citation["text"]), (30, 53, quote))
        evidence, = self.request("GET", "/api/claims/orchard")["evidence"]
        self.assertEqual((evidence["start"], evidence["end"], evidence["text"]), (30, 53, quote))
        invalid = self.request("POST", f"{path}/answers", {"question": "Meadow?"})
        self.assertTrue(invalid["insufficient"])
        self.assertEqual(invalid["citations"], [])
        self.assertEqual(self.request("GET", "/api/claims/meadow")["evidence"], [])

    @staticmethod
    def evidence(passage):
        return {"id": passage["id"], "note_id": passage["note_id"],
                "paragraph_id": passage["id"], "text": passage["text"]}

    def start_claim_server(self, agent=None):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        diary = Diary(Path(temporary.name) / "diary.sqlite3")
        self.server = create_server(diary, port=0, graph=self.graph, answer_agent=agent)
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01})
        self.thread.start()
        self.addCleanup(self.stop_server)
