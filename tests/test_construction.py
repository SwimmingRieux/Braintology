import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from urllib.request import ProxyHandler, Request, build_opener

from braintology.construction import ConstructionAgent, ConstructionInvalid
from braintology.diary import Diary
from braintology.generation import GenerationUnavailable, OllamaGeneration
from braintology.graph import GraphUnavailable
from braintology.ingestion import ConstructionWorker
from braintology.recall import AnswerAgent
from braintology.web import create_server
import test_diary
import test_graph


class WorkflowGraph:
    def __init__(self):
        self.entities = {}
        self.claims = {}
        self.interrupt_publish = False

    def find_entities(self, name, limit=4):
        return [entity for entity in self.entities.values() if entity["name"] == name][:limit]

    def publish(self, entities, claims):
        self.entities.update((entity["id"], entity) for entity in entities)
        for claim in claims:
            self.claims.setdefault(claim["id"], claim)
        if self.interrupt_publish:
            self.interrupt_publish = False
            raise GraphUnavailable("The connection closed after commit.")

    def get_current_claims(self, subject_id, relationship, *, limit=8):
        superseded = {claim.get("supersedes") for claim in self.claims.values()}
        return [{**claim, "object": self.entities[claim["object_id"]]["name"]}
                for claim in self.claims.values() if claim["subject_id"] == subject_id
                and claim["relationship"] == relationship and claim["id"] not in superseded][:limit]

    def search_claims(self, query, limit=8):
        return [claim for claim in self.claims.values() if "Marisol" in query][:limit]


class DiaryModel:
    def __init__(self):
        self.inputs = []
        self.request_sizes = []
        self.failure = False

    def chat(self, messages, *, tools=None, schema=None):
        data = messages[1]["content"]
        if data.startswith("{"):
            source = json.loads(data)
            request = {"messages": messages, **({"tools": tools} if tools else {"schema": schema})}
            self.request_sizes.append(len(json.dumps(request, ensure_ascii=False, separators=(",", ":")).encode()))
            if tools:
                self.inputs.append(source)
                if self.failure:
                    self.failure = False
                    raise GenerationUnavailable("Model offline.")
                return {}
            claims = []
            for target in source["targets"]:
                quote = "She joined the Kiteworks team."
                if quote in target["text"]:
                    claims.append({
                        "subject": "Marisol", "subject_label": "Person",
                        "object": "Kiteworks", "object_label": "Team", "relationship": "member_of",
                        "description": "Marisol joined the Kiteworks team.", "source": target["source"],
                        "quote": quote,
                        "dates": [{"kind": "join", "original": "March 14, 2034", "from": "2034-03-14"}],
                    })
            return {"content": json.dumps({"claims": claims, "unresolved": []})}
        if tools:
            return {"role": "assistant", "tool_calls": [
                {"function": {"name": "search_memory", "arguments": {"query": data}}},
            ]}
        evidence = json.loads(next(item["content"] for item in messages if item["role"] == "tool"))
        return {"content": json.dumps({"text": "Marisol joined Kiteworks.",
                    "citation_ids": [evidence[0]["evidence"][0]["id"]], "insufficient": False})}


class ConstructionWorkflow(unittest.TestCase):
    request = test_diary.DiaryWorkflow.request
    stop_server = test_diary.DiaryWorkflow.stop_server

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.database = Path(directory.name) / "diary.sqlite3"
        self.diary = Diary(self.database)
        self.graph = WorkflowGraph()
        self.model = DiaryModel()
        self.server = create_server(self.diary, port=0, answer_agent=AnswerAgent(self.graph, self.model))
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01})
        self.thread.start()
        self.addCleanup(self.stop_server)

    def test_completed_paragraph_is_available_to_recall_after_a_publish_retry(self):
        note = self.request("POST", "/api/notes", {"title": "Kiteworks"})
        path = f"/api/notes/{note['id']}"
        self.request("POST", f"{path}/paragraphs", {"html": "I met Marisol at the handoff."})
        paragraph = self.request("POST", f"{path}/paragraphs", {"html": "She joined the Kiteworks team."})
        self.request("PUT", f"{path}/draft", {"html": "My draft is still private to the editor."})
        worker = ConstructionWorker(self.diary, ConstructionAgent(self.graph, self.model), batch_size=1)
        self.assertTrue(worker.run_once())
        self.model.failure = True
        with self.assertRaises(GenerationUnavailable):
            worker.run_once()
        self.graph.interrupt_publish = True
        with self.assertRaises(GraphUnavailable):
            worker.run_once()
        calls_before_restart = len(self.model.inputs)

        reopened = Diary(self.database)
        restarted = ConstructionWorker(reopened, ConstructionAgent(self.graph, self.model))
        self.assertTrue(restarted.run_once())
        self.assertFalse(restarted.run_once())
        self.assertEqual(len(self.model.inputs), calls_before_restart)
        self.assertEqual([claim["relationship"] for claim in self.graph.claims.values()], ["member_of"])
        self.assertEqual(next(iter(self.graph.claims.values()))["dates"], {})
        self.assertEqual(self.model.inputs[-1]["reference"][0]["text"], "I met Marisol at the handoff.")
        self.assertNotIn("My draft", json.dumps(self.model.inputs))

        answer = self.request("POST", f"{path}/answers", {"question": "Which team did Marisol join?"})
        self.assertIn("Kiteworks", answer["text"])
        self.assertEqual(answer["citations"][0]["paragraph_id"], paragraph["id"])
        self.request("POST", f"{path}/paragraphs", {"html": "I went home after lunch."})
        self.assertTrue(restarted.run_once())
        self.assertNotIn("Which team", json.dumps(self.model.inputs))
        self.assertNotIn("Marisol joined Kiteworks", json.dumps(self.model.inputs))


    def test_prior_only_claims_do_not_hide_supported_target_claims(self):
        class WorkModel:
            invalid_envelope = True

            def chat(self, messages, *, tools=None, schema=None):
                if tools:
                    return {}
                data = json.loads(messages[1]["content"])
                if "Nora" not in data["targets"][0]["text"]:
                    return {"content": json.dumps({"claims": [], "unresolved": []})}
                self.reference = data["reference"]
                if self.invalid_envelope:
                    self.invalid_envelope = False
                    return {"content": json.dumps({"claims": [], "unresolved": {}})}
                return {"content": json.dumps({"unresolved": [], "claims": [
                    {"subject": subject, "subject_label": "Person", "object": team, "object_label": "Team",
                     "relationship": "member_of", "description": quote, "quote": quote, "source": source}
                    for subject, team, quote, source in [
                        ("Sam", "Design", "Sam joined the Design team.", "p1"),
                        ("Sam", "Design", "Sam joined the Design team.", "p2"),
                        ("Nora Vale", "Willow", "Nora Vale joined the Willow team in early May 2028.", "p1"),
                    ]
                ]})}

        note = self.request("POST", "/api/notes", {"title": "Work"})
        path = f"/api/notes/{note['id']}"
        self.request("POST", f"{path}/paragraphs", {"html": "Sam joined the Design team."})
        self.request("POST", f"{path}/paragraphs", {"html": "Nora Vale joined the Willow team in early May 2028."})
        model = WorkModel()
        worker = ConstructionWorker(self.diary, ConstructionAgent(self.graph, model), batch_size=1)
        self.assertTrue(worker.run_once())
        with self.assertRaises(ConstructionInvalid):
            worker.run_once()
        self.assertFalse(self.graph.claims)
        self.assertTrue(worker.run_once())
        self.assertFalse(worker.run_once())
        self.assertIn("Sam joined the Design team.", [entry["text"] for entry in model.reference])
        self.assertEqual([claim["description"] for claim in self.graph.claims.values()],
                         ["Nora Vale joined the Willow team in early May 2028."])

    def test_limit_prioritizes_targets_and_keeps_split_evidence_at_the_original_paragraph(self):
        note = self.request("POST", "/api/notes", {"title": "Long handoff"})
        path = f"/api/notes/{note['id']}"
        text = "é" * 1700 + ". She joined the Kiteworks team."
        paragraph = self.request("POST", f"{path}/paragraphs", {"html": text})
        self.request("POST", f"{path}/paragraphs", {"html": "Afterward we went home."})
        worker = ConstructionWorker(self.diary, ConstructionAgent(self.graph, self.model, input_budget=4200))

        for _ in range(10):
            if not worker.run_once():
                break
        else:
            self.fail("Construction did not finish the pending burst.")

        targets = [target["text"] for batch in self.model.inputs for target in batch["targets"]]
        self.assertGreater(len(targets), 2)
        self.assertEqual("".join(targets[:-1]), text)
        self.assertEqual(targets[-1], "Afterward we went home.")
        self.assertLessEqual(max(self.model.request_sizes), 4200)
        claim = next(iter(self.graph.claims.values()))
        evidence = claim["evidence"][0]
        self.assertEqual(evidence["paragraph_id"], paragraph["id"])
        self.assertEqual(text[evidence["start"]:evidence["end"]], evidence["text"])
        self.assertEqual(evidence["text"], "She joined the Kiteworks team.")
        citation, = self.request("POST", f"{path}/answers", {
            "question": "Which team did Marisol join?",
        })["citations"]
        self.assertEqual((citation["paragraph_id"], citation["text"], citation["start"], citation["end"]),
                         (paragraph["id"], "She joined the Kiteworks team.", 1702, len(text)))

    def test_ambiguous_staged_claim_is_held_while_independent_claims_publish(self):
        graph = self.graph
        graph.publish([{"id": identifier, "name": "Jeff", "labels": ["Person"]}
                       for identifier in ("jeff-design", "jeff-research")], [])
        proposal = {"subject": "Marisol", "subject_label": "Person",
                    "object": "Jeff", "object_label": "Person", "relationship": "met",
                    "description": "Marisol met Jeff.", "source": "p1", "quote": "She met Jeff."}

        class AmbiguityModel(DiaryModel):
            def chat(self, messages, *, tools=None, schema=None):
                reply = super().chat(messages, tools=tools, schema=schema)
                targets = json.loads(messages[1]["content"])["targets"]
                if tools and any("She met Jeff." in target["text"] for target in targets):
                    return {"role": "assistant", "tool_calls": [
                        {"function": {"name": "stage_claim", "arguments": proposal}},
                    ]}
                if not tools and any(message["role"] == "tool" for message in messages):
                    value = json.loads(reply["content"])
                    value["keep_staged"] = ["s1"]
                    return {"content": json.dumps(value)}
                return reply

        note = self.request("POST", "/api/notes", {"title": "Marisol's handoff"})
        path = f"/api/notes/{note['id']}"
        passage = self.request("POST", f"{path}/paragraphs", {
            "html": "She met Jeff. She joined the Kiteworks team.",
        })
        worker = ConstructionWorker(self.diary, ConstructionAgent(graph, AmbiguityModel()))
        self.assertTrue(worker.run_once())
        restarted = ConstructionWorker(Diary(self.database), ConstructionAgent(graph, AmbiguityModel()))
        questions = restarted.pending_clarifications(note["id"])
        self.assertEqual([claim["relationship"] for claim in graph.claims.values()], ["member_of"])
        self.assertEqual([question["mention"] for question in questions], ["Jeff"])
        cards = self.request("GET", f"{path}/clarifications")
        self.assertEqual([(card["status"], card["evidence"]["paragraph_id"]) for card in cards],
                         [("pending", passage["id"])])
        self.assertEqual({candidate["id"] for candidate in cards[0]["candidates"]},
                         {"jeff-design", "jeff-research"})
        self.stop_server()
        self.server = create_server(Diary(self.database), port=0)
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01})
        self.thread.start()
        self.assertEqual(self.request("GET", f"{path}/clarifications"), cards)
        self.assertEqual(questions[0]["evidence"]["paragraph_id"], passage["id"])
        self.assertEqual({candidate["id"] for candidate in questions[0]["candidates"]},
                         {"jeff-design", "jeff-research"})
        self.request("POST", f"{path}/paragraphs", {"html": "It started raining."})
        self.assertTrue(restarted.run_once())
        self.assertFalse(restarted.run_once())
        self.assertEqual(restarted.pending_clarifications(note["id"]), questions)

        route = f"{path}/clarifications/{cards[0]['id']}/reply"
        selected = self.request("POST", route, {"candidate_id": "jeff-research"})
        self.assertEqual(selected["status"], "submitted")
        self.assertEqual(self.request("POST", route, {"candidate_id": "jeff-research"}), selected)
        graph.interrupt_publish = True
        with self.assertRaises(GraphUnavailable):
            restarted.run_once()
        model = AmbiguityModel()
        restarted = ConstructionWorker(Diary(self.database), ConstructionAgent(graph, model))
        self.assertTrue(restarted.run_once())
        self.assertFalse(restarted.run_once())
        self.assertEqual(self.request("GET", f"{path}/clarifications")[0]["status"], "resolved")
        self.assertEqual([(claim["relationship"], claim["object_id"]) for claim in graph.claims.values()
                          if claim["relationship"] == "met"], [("met", "jeff-research")])
        self.assertEqual(len(graph.claims), 2)

        self.request("POST", f"{path}/paragraphs", {"html": "She met Jeff. Again."})
        self.assertTrue(restarted.run_once())
        self.assertEqual([card["status"] for card in self.request("GET", f"{path}/clarifications")],
                         ["resolved", "pending"])
        self.assertEqual(len(graph.claims), 2)
        context = [entry["clarification"] for entry in model.inputs[-1]["reference"] if "clarification" in entry]
        self.assertEqual([(entry["mention"], entry["selected"]["id"]) for entry in context], [("Jeff", "jeff-research")])


    def test_transfer_links_memberships_proposed_in_the_same_batch(self):
        class TransferModel:
            def chat(self, messages, *, tools=None, schema=None):
                if tools:
                    return {}
                joined, moved = json.loads(messages[1]["content"])["targets"]
                person = {"subject": "Marisol", "subject_label": "Person",
                          "object_label": "Team", "relationship": "member_of"}
                # A model need not return claims in diary order.
                return {"content": json.dumps({"unresolved": [], "claims": [
                    {**person, "object": "Hilltop", "source": moved["source"], "quote": moved["text"],
                     "description": moved["text"], "previous_team": "Kiteworks"},
                    {**person, "object": "Kiteworks", "source": joined["source"], "quote": joined["text"],
                     "description": joined["text"]},
                ]})}

        note = self.request("POST", "/api/notes", {"title": "Team transfer"})
        path = f"/api/notes/{note['id']}"
        joined = self.request("POST", f"{path}/paragraphs", {"html": "Marisol joined Kiteworks."})
        moved = self.request("POST", f"{path}/paragraphs", {"html": "Marisol moved from Kiteworks to Hilltop."})
        worker = ConstructionWorker(self.diary, ConstructionAgent(self.graph, TransferModel()))
        self.assertTrue(worker.run_once())
        self.assertFalse(worker.run_once())
        first, second = self.graph.claims.values()
        self.assertEqual(second["supersedes"], first["id"])
        self.assertEqual(first["evidence"][0]["id"], joined["id"])
        self.assertEqual(second["evidence"][0]["id"], moved["id"])

    def test_explicit_questions_hold_only_claims_about_the_scoped_occurrence(self):
        proposal = {"subject": "Sam", "subject_label": "Person", "object": "Nora",
                    "object_label": "Person", "relationship": "met", "source": "p1"}
        same_target = "Sam met Nora again."
        staged_quote = "Sam called Nora."
        held_quote = "Sam met Nora."
        other_target = "Sam saw Nora."

        class AmbiguityModel:
            def chat(self, messages, *, tools=None, schema=None):
                if tools:
                    return {"tool_calls": [{"function": {"name": "stage_claim", "arguments": {
                        **proposal, "relationship": "related_to", "quote": staged_quote, "description": staged_quote,
                    }}}]}
                return {"content": json.dumps({"claims": [
                    {**proposal, "quote": quote, "description": quote, "source": source}
                    for quote, source in [(held_quote, "p1"), (same_target, "p1"), (other_target, "p2")]
                ], "keep_staged": ["s1"], "unresolved": [
                    {"mention": "Sam", "source": "p1", "quote": quote, "question": "Which Sam did you mean?"}
                    for quote in [held_quote, staged_quote]
                ]})}

        self.graph.publish([{"id": "sam", "name": "Sam", "labels": ["Person"]}], [])
        note = self.request("POST", "/api/notes", {"title": "Handoffs"})
        path = f"/api/notes/{note['id']}"
        self.request("POST", f"{path}/paragraphs", {"html": f"{held_quote} {staged_quote} {same_target}"})
        self.request("POST", f"{path}/paragraphs", {"html": other_target})
        worker = ConstructionWorker(self.diary, ConstructionAgent(self.graph, AmbiguityModel()))
        self.assertTrue(worker.run_once())
        self.assertEqual({claim["description"] for claim in self.graph.claims.values()}, {same_target, other_target})
        self.assertEqual({card["excerpt"] for card in self.request("GET", f"{path}/clarifications")},
                         {held_quote, staged_quote})

    def test_second_clarification_keeps_its_own_name_after_worker_restart(self):
        quote = "Dr Kim met Dr Kim Lee."

        class AmbiguityModel:
            def chat(self, messages, *, tools=None, schema=None):
                if tools:
                    return {}
                return {"content": json.dumps({"claims": [{
                    "subject": "Dr Kim", "subject_label": "Person", "object": "Dr Kim Lee", "object_label": "Person",
                    "relationship": "met", "source": "p1", "quote": quote, "description": quote,
                }], "unresolved": [
                    {"mention": mention, "source": "p1", "quote": quote, "question": f"Which {mention}?"}
                    for mention in ["Dr Kim", "Dr Kim Lee"]
                ]})}

        graph = self.graph
        graph.publish([{"id": ident, "name": "Dr Kim Lee", "labels": ["Person"]}
                       for ident in ("kim-at-lab", "kim-at-clinic")], [])
        graph.find_entities = lambda name, limit=4: list(graph.entities.values())[:limit]
        note = self.request("POST", "/api/notes", {"title": "Meeting"})
        path = f"/api/notes/{note['id']}"
        self.request("POST", f"{path}/paragraphs", {"html": quote})
        self.assertTrue(ConstructionWorker(self.diary, ConstructionAgent(graph, AmbiguityModel())).run_once())
        self.assertFalse(graph.claims)
        cards = {card["mention"]: card["id"] for card in self.request("GET", f"{path}/clarifications")}
        self.request("POST", f"{path}/clarifications/{cards['Dr Kim']}/reply", {"candidate_id": "kim-at-lab"})
        self.assertTrue(ConstructionWorker(Diary(self.database), ConstructionAgent(graph, AmbiguityModel())).run_once())
        self.assertFalse(graph.claims)
        self.request("POST", f"{path}/clarifications/{cards['Dr Kim Lee']}/reply", {"candidate_id": "kim-at-clinic"})
        self.assertTrue(ConstructionWorker(Diary(self.database), ConstructionAgent(graph, AmbiguityModel())).run_once())
        claim, = graph.claims.values()
        self.assertEqual((claim["subject_id"], claim["object_id"]), ("kim-at-lab", "kim-at-clinic"))

    def test_written_clarification_is_cited_to_the_reply_and_preserves_original_evidence(self):
        creator = {"id": "lee-woodshop", "name": "Lee", "labels": ["Person"]}
        editor = {"id": "lee-library", "name": "Lee", "labels": ["Person"]}
        self.graph.publish([creator, editor], [])
        quote = "Lee founded the River Archive."

        class ReplyModel:
            def chat(self, messages, *, tools=None, schema=None):
                if tools:
                    return {}
                sources = json.loads(messages[1]["content"])
                target = sources["targets"][-1]
                claim = {"subject": "Lee", "subject_label": "Person", "object_label": "Project",
                         "relationship": "worked_on", "source": target["source"]}
                if quote in target["text"]:
                    return {"content": json.dumps({"resolution": {"candidate_id": "lee-library"}, "unresolved": [],
                        "claims": [{**claim, "object": "River Archive", "description": quote, "quote": quote}]})}
                if "Seed Index" not in target["text"]:
                    return {"content": json.dumps({"unresolved": [], "claims": []})}
                return {"content": json.dumps({"unresolved": [], "claims": [
                    {**claim, "object": "Seed Index", "description": target["text"], "quote": target["text"]},
                ]})}

        class ReplyRecall:
            def answer(self, question):
                supporting = next(claim for claim in graph.claims.values() if
                                  claim["description"] == quote)
                return {"text": quote, "citations": supporting["evidence"], "insufficient": False}

        graph = self.graph
        self.server.answer_agent = ReplyRecall()
        note = self.request("POST", "/api/notes", {"title": "Projects"})
        path = f"/api/notes/{note['id']}"
        paragraph = self.request("POST", f"{path}/paragraphs", {"html": "Lee created the Seed Index."})
        worker = ConstructionWorker(self.diary, ConstructionAgent(graph, ReplyModel()))
        self.assertTrue(worker.run_once())
        self.assertEqual(len(graph.claims), 0)
        card, = self.request("GET", f"{path}/clarifications")
        route = f"{path}/clarifications/{card['id']}/reply"
        reply = f"I meant the Lee from the library. {'🌿' * 1200} {quote}"
        self.assertEqual(self.request("POST", route, {"text": reply})["status"], "submitted")
        self.assertTrue(ConstructionWorker(Diary(self.database), ConstructionAgent(
            graph, ReplyModel(), input_budget=4200,
        )).run_once())
        self.assertEqual(self.request("GET", route)["text"], reply)
        self.assertEqual(self.request("GET", f"{path}/clarifications")[0]["status"], "resolved")
        self.assertEqual({claim["subject_id"] for claim in graph.claims.values()}, {"lee-library"})
        original = next(claim for claim in graph.claims.values() if "Seed Index" in claim["description"])
        self.assertEqual(original["evidence"][0]["id"], paragraph["id"])
        citation, = self.request("POST", f"{path}/answers", {"question": "Who founded the River Archive?"})["citations"]
        self.assertEqual(citation["reply_id"], card["id"])
        self.assertNotEqual(citation["id"], paragraph["id"])
        self.assertEqual(citation["text"], quote)
        self.assertEqual(reply[citation["start"]:citation["end"]], quote)


@unittest.skipUnless(os.environ.get("BRAINTOLOGY_TEST_ARCADE_URL") and os.environ.get("BRAINTOLOGY_TEST_OLLAMA"),
                     "Live construction requires configured ArcadeDB and Ollama test services")
class LiveConstructionWorkflow(unittest.TestCase):
    request = test_diary.DiaryWorkflow.request
    stop_server = test_diary.DiaryWorkflow.stop_server

    def setUp(self):
        test_graph.ArcadeGraphWorkflow.setUp(self)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.diary = Diary(Path(directory.name) / "diary.sqlite3")
        generation = OllamaGeneration.from_environment()
        self.worker = ConstructionWorker(self.diary, ConstructionAgent(self.graph, generation))
        self.server = create_server(self.diary, port=0, answer_agent=AnswerAgent(self.graph, generation))
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01})
        self.thread.start()
        self.addCleanup(self.stop_server)

    def test_completed_prose_produces_a_cited_answer_using_local_services(self):
        note = self.request("POST", "/api/notes", {"title": "Cedar Lab handoff"})
        path = f"/api/notes/{note['id']}"
        with self.worker.background():
            passage = self.request("POST", f"{path}/paragraphs", {
                "html": "Nadia Voss joined the Cedar Lab team in early May 2026.",
            })
            deadline = time.monotonic() + 90
            membership = None
            while time.monotonic() < deadline:
                claims = self.graph.search_claims("Nadia Voss Cedar Lab")
                membership = next((claim for claim in claims if claim["relationship"] == "member_of"), None)
                if membership:
                    break
                time.sleep(0.25)
            self.assertIsNotNone(membership)
        self.assertEqual(membership["evidence"][0]["paragraph_id"], passage["id"])
        self.assertEqual(membership["dates"]["join"]["original"], "early May 2026")
        self.assertRegex(membership["submitted_at"], r"^\d{4}-\d{2}-\d{2}$")

        request = Request(self.base + path + "/answers",
                          data=json.dumps({"question": "Which team did Nadia Voss join?"}).encode(),
                          headers={"Content-Type": "application/json"})
        with build_opener(ProxyHandler({})).open(request, timeout=120) as response:
            answer = json.load(response)
        self.assertIn("Cedar Lab", answer["text"])
        self.assertFalse(answer["insufficient"])
        self.assertEqual(answer["citations"][0]["paragraph_id"], passage["id"])

    def test_reply_disambiguates_a_same_name_entity_and_adds_citable_evidence(self):
        note = self.request("POST", "/api/notes", {"title": "Cedar Studio"})
        path = f"/api/notes/{note['id']}"
        people = [{"id": f"ari-{team.lower()}", "name": "Ari", "labels": ["Person"]} for team in ("Design", "Research")]
        teams = [{"id": team.lower(), "name": team, "labels": ["Team"]} for team in ("Design", "Research")]
        self.graph.publish(people + teams, [
            {"id": f"works-in-{team['id']}", "subject_id": person["id"], "object_id": team["id"],
             "relationship": "member_of", "description": f"Ari works on the {team['name']} team.", "evidence": []}
            for person, team in zip(people, teams)
        ])
        paragraph = self.request("POST", f"{path}/paragraphs", {
            "html": "Ari met Mina Iqbal at the handoff. Mina Iqbal joined the Cedar Studio team.",
        })
        self.assertTrue(self.worker.run_once())
        cards = self.request("GET", f"{path}/clarifications")
        matching = next(card for card in cards if card["mention"] == "Ari")
        self.assertEqual({candidate["context"][0] for candidate in matching["candidates"]},
                         {"Ari works on the Design team.", "Ari works on the Research team."})
        before = self.graph.search_claims("Mina Iqbal")
        self.assertTrue(any(claim["relationship"] == "member_of" for claim in before))
        self.assertFalse(any(claim["relationship"] == "met" for claim in before))

        quote = "Ari joined the Glass Harbor team."
        self.request("POST", f"{path}/clarifications/{matching['id']}/reply", {
            "text": f"I meant Ari from the Research team. {quote}",
        })
        self.assertTrue(self.worker.run_once())
        claims = self.graph.search_claims("Glass Harbor")
        membership = next(claim for claim in claims if claim["object"] == "Glass Harbor")
        self.assertEqual(membership["subject_id"], "ari-research")
        self.assertEqual(membership["evidence"][0]["reply_id"], matching["id"])
        self.assertEqual(membership["evidence"][0]["text"], quote)
        met = next(claim for claim in self.graph.search_claims("Mina Iqbal") if claim["relationship"] == "met")
        self.assertIn("ari-research", (met["subject_id"], met["object_id"]))
        self.assertEqual(met["evidence"][0]["paragraph_id"], paragraph["id"])
