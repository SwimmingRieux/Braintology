import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import unittest
from unittest.mock import patch

from braintology.construction import ConstructionAgent
from braintology.embedding import EmbeddingConfiguration, EmbeddingLifecycle, EmbeddingUnavailable
from braintology.generation import OllamaGeneration, generation_from_environment
from braintology.recall import AnswerAgent
from braintology.retrieval import MemoryRetrieval

from test_construction import WorkflowGraph
import test_graph
import test_retrieval


class ProviderContract(unittest.TestCase):
    def setUp(self):
        requests = self.requests = []
        replies = self.replies = []

        class Endpoint(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                requests.append((self.path, self.headers.get("Authorization"), request))
                reply = replies.pop(0)
                response = json.dumps(reply(request) if callable(reply) else reply).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(response)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Endpoint)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        self.base = f"http://127.0.0.1:{server.server_port}/v1"
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)

    def test_local_generation_honors_the_generation_url_and_legacy_fallback(self):
        for configured in [{"BRAINTOLOGY_GENERATION_URL": self.base}, {"BRAINTOLOGY_OLLAMA_URL": self.base}]:
            settings = {"BRAINTOLOGY_OLLAMA_URL": self.base + "/legacy", "BRAINTOLOGY_GENERATION_MODEL": "test-local",
                        **configured}
            with self.subTest(configured=configured), patch.dict(os.environ, settings, clear=True):
                self.replies.append({"message": {"content": "ok"}})
                result = OllamaGeneration.from_environment().chat([{"role": "user", "content": "Hello"}])
                self.assertEqual(result["content"], "ok")
                path, authorization, payload = self.requests.pop()
                self.assertEqual((path, authorization, payload["model"]), ("/v1/api/chat", None, "test-local"))

    def test_explicit_hosted_generation_builds_a_claim_and_recalls_its_citation(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsInstance(generation_from_environment(), OllamaGeneration)
        for provider in ("gemini", "openai-compatible"):
            with self.subTest(provider=provider), patch.dict(os.environ, {
                "BRAINTOLOGY_GENERATION_PROVIDER": provider,
                "BRAINTOLOGY_GENERATION_URL": self.base,
                "BRAINTOLOGY_GENERATION_MODEL": "synthetic-chat",
                "BRAINTOLOGY_GENERATION_API_KEY": "synthetic-key",
                "BRAINTOLOGY_EMBEDDING_PROVIDER": "ollama",
            }, clear=True):
                generation = generation_from_environment()
                graph = WorkflowGraph()
                example = "Marisol joined the Kiteworks team."
                claim = {
                    "subject": "Marisol", "subject_label": "Person",
                    "object": "Kiteworks", "object_label": "Team", "relationship": "member_of",
                    "description": example, "source": "p1", "quote": example, "dates": [],
                }
                outcome = {"claims": [], "keep_staged": ["s1"], "unresolved": []}
                self.replies.extend([
                    completion(tool_calls=[tool_call("stage_claim", claim, "stage-11")]),
                    completion(parsed=outcome) if provider == "gemini" else completion(content=json.dumps(outcome)),
                ])
                construction = ConstructionAgent(graph, generation)
                construction.publish(construction.construct([{
                    "note_id": "handoff", "id": "evidence-7", "paragraph_id": "entry-7", "text": example,
                    "created_at": "2026-01-01T10:00:00+00:00",
                }], []))
                recorded, = graph.claims.values()
                source, = recorded["evidence"]
                self.assertEqual(source["text"], example)

                self.replies.extend([
                    completion(tool_calls=[
                        tool_call("search_memory", {"query": "Marisol Kiteworks"}, "search-21"),
                        tool_call("search_memory", {"query": "Marisol team"}, "search-22"),
                    ]),
                    completion(content="I found the evidence."),
                    completion(content=json.dumps({"text": example, "citation_ids": [source["id"]],
                                                   "insufficient": False})),
                ])
                answer = AnswerAgent(graph, generation).answer("Which team did Marisol join?")
                self.assertFalse(answer["insufficient"])
                self.assertEqual(answer["citations"][0]["paragraph_id"], "entry-7")

                self.assertEqual(len(self.requests), 5)
                for path, authorization, payload in self.requests:
                    self.assertEqual(path, "/v1/chat/completions")
                    self.assertEqual(authorization, "Bearer synthetic-key")
                    self.assertEqual(payload["model"], "synthetic-chat")
                construction_tool, construction_final, recall_tool, recall_followup, recall_final = [
                    payload for _, _, payload in self.requests
                ]
                self.assertIn("stage_claim", [tool["function"]["name"] for tool in construction_tool["tools"]])
                self.assertIn("search_memory", [tool["function"]["name"] for tool in recall_tool["tools"]])
                for payload, call_ids in ((construction_final, ["stage-11"]), (recall_followup, ["search-21", "search-22"]),
                                          (recall_final, ["search-21", "search-22"])):
                    messages = payload["messages"]
                    calls = next(message["tool_calls"] for message in messages if "tool_calls" in message)
                    self.assertEqual([call["id"] for call in calls], call_ids)
                    self.assertTrue(all(isinstance(call["function"]["arguments"], str) for call in calls))
                    self.assertEqual([message["tool_call_id"] for message in messages if message["role"] == "tool"],
                                     call_ids)
                self.assertIn("keep_staged", construction_final["response_format"]["json_schema"]["schema"]["properties"])
                self.assertIn("citation_ids", recall_final["response_format"]["json_schema"]["schema"]["required"])
                self.requests.clear()

    def test_explicit_hosted_embeddings_are_independent_and_in_input_order(self):
        for provider in ("gemini", "openai-compatible"):
            with self.subTest(provider=provider), patch.dict(os.environ, {
                "BRAINTOLOGY_EMBEDDING_PROVIDER": provider,
                "BRAINTOLOGY_EMBEDDING_URL": self.base,
                "BRAINTOLOGY_EMBEDDING_MODEL": "synthetic-embedding",
                "BRAINTOLOGY_EMBEDDING_DIMENSIONS": "3",
                "BRAINTOLOGY_EMBEDDING_API_KEY": "embedding-key",
            }, clear=True):
                self.assertIsInstance(generation_from_environment(), OllamaGeneration)
                settings, key = EmbeddingConfiguration.from_environment()
                embedding = settings.embedding(key)
                self.replies.extend([
                    {"data": [{"index": 1, "embedding": [0, 1, 0]}, {"index": 0, "embedding": [1, 0, 0]}]},
                    {"data": [{"index": 0, "embedding": [0, 1, 0]}]},
                ])
                self.assertEqual(embedding.embed_documents(["Orchard", "Kiteworks"]), [[1, 0, 0], [0, 1, 0]])
                self.assertEqual(embedding.embed_query("A team"), [0, 1, 0])
                self.assertEqual(self.requests, [
                    ("/v1/embeddings", "Bearer embedding-key", {
                        "model": "synthetic-embedding", "input": ["Orchard", "Kiteworks"], "encoding_format": "float",
                    }),
                    ("/v1/embeddings", "Bearer embedding-key", {
                        "model": "synthetic-embedding", "input": ["A team"], "encoding_format": "float",
                    }),
                ])
                self.requests.clear()

    @unittest.skipUnless(os.environ.get("BRAINTOLOGY_TEST_ARCADE_URL"), "ArcadeDB integration service is unconfigured")
    def test_recall_keeps_the_active_model_during_failure_and_rechecks_after_a_concurrent_correction(self):
        test_graph.ArcadeGraphWorkflow.setUp(self)
        test_retrieval.fixture(self.graph)
        old = EmbeddingConfiguration("openai-compatible", "old-model", self.base, 4)
        candidate = EmbeddingConfiguration("openai-compatible", "new-model", self.base, 5)
        question = "What reaction did I record during the showing?"
        revised_question = "Where is the telescope established?"
        original_model = test_retrieval.FixtureEmbedding()

        def original(request):
            self.assertEqual(request["model"], "old-model")
            texts = request["input"]
            vectors = original_model.embed_documents(texts) if texts[0] != question else [original_model.question]
            return {"data": [{"index": n, "embedding": vector} for n, vector in enumerate(vectors)]}

        def replacement(request):
            self.assertEqual(request["model"], "new-model")
            vectors = []
            for item in request["input"]:
                if item == revised_question or "depot" in item:
                    vectors.append([0, 0, 0, 0, 1])
                elif item == question or "composed" in item:
                    vectors.append([0, 0, 0, 1, 0])
                else:
                    vectors.append([1, 0, 0, 0, 0])
            return {"data": [{"index": n, "embedding": vector} for n, vector in enumerate(vectors)]}

        first = EmbeddingLifecycle(self.graph, old, "old-key")
        first.initialize()
        self.replies.extend([lambda _: {"data": [{"index": 0, "embedding": [1, 0, 0, 0]}]}, original])
        first.run_once()

        building = EmbeddingLifecycle(self.graph, candidate, "new-key", previous_key="old-key")
        building.initialize()
        memory = MemoryRetrieval(self.graph, embedding_pair=building.active_pair)
        self.replies.append(original)
        self.assertEqual([link["id"] for link in memory.search_claims(question, mode="hybrid")], ["impression"])
        self.assertEqual(self.requests[-1][1], "Bearer old-key")
        self.replies.append({"data": [{"index": 0, "embedding": [1, 0, 0, 0]}]})
        with self.assertRaises(EmbeddingUnavailable):
            building.run_once()
        self.assertEqual(self.requests[-1][1], "Bearer new-key")

        restarted = EmbeddingLifecycle(self.graph, candidate, "new-key", previous_key="old-key")
        restarted.initialize()
        memory = MemoryRetrieval(self.graph, embedding_pair=restarted.active_pair)
        self.replies.append(original)
        self.assertEqual([link["id"] for link in memory.search_claims(question, mode="hybrid")], ["impression"])

        def correct_during_embedding(request):
            self.graph.correct_claim("observatory", "aardvark-location", {
                "description": "Cedar operates from the Harbor depot.", "object_id": "harbor",
            })
            return replacement(request)

        self.replies.extend([replacement, correct_during_embedding])
        restarted.run_once()
        self.replies.append(original)
        self.assertEqual([link["id"] for link in memory.search_claims(question, mode="hybrid")], ["impression"])
        self.assertEqual(self.requests[-1][2]["model"], "old-model")

        def promote_while_querying(request):
            restarted.run_once()
            return original(request)

        self.replies.extend([promote_while_querying, original, replacement, replacement])
        self.assertEqual([link["id"] for link in memory.search_claims(question, mode="hybrid")], ["impression"])
        revised, = memory.search_claims(revised_question, mode="hybrid")
        self.assertEqual(revised["id"], "aardvark-location")
        self.assertEqual(revised["evidence"][0]["id"], "passage-observatory")
        self.assertEqual(self.requests[-1][2]["model"], "new-model")


def tool_call(name, arguments, identifier):
    return {"type": "function", "id": identifier, "function": {"name": name, "arguments": json.dumps(arguments)}}


def completion(**message):
    return {"choices": [{"message": {"role": "assistant", "content": None, **message}}]}
