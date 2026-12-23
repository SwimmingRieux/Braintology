import json
import os
import unittest

from braintology.embedding import EmbeddingConfiguration, EmbeddingIndex, EmbeddingLifecycle
from braintology.retrieval import MemoryRetrieval
from braintology.recall import AnswerAgent
import test_graph


def fixture(graph):
    entities = [
        {"id": identifier, "name": name, "labels": [label]}
        for identifier, name, label in [
            ("mira", "Mira", "Person"), ("harbor", "Harbor", "Team"),
            ("cedar", "Cedar", "Team"), ("summit", "Summit", "Place"),
            ("expo", "Prototype demo", "Event"),
        ]
    ]
    claims = [
        ("harbor-membership", "mira", "harbor", "member_of", "Mira joined Harbor in early May 2025.",
         {"dates": {"join": {"original": "early May 2025", "from": "2025-05-01", "to": "2025-05-10"}}}),
        ("cedar-membership", "mira", "cedar", "member_of", "Mira moved to Cedar in August 2025.",
         {"dates": {"join": {"original": "August 2025"}}, "supersedes": "harbor-membership"}),
        ("observatory", "cedar", "summit", "based_at", "Cedar operates from the Summit observatory.", {}),
        ("impression", "mira", "expo", "impression_of", "Mira seemed composed under pressure.",
         {"attribution": "diary author", "occasion": "prototype demo"}),
    ]
    graph.publish(entities, [
        {"id": identifier, "subject_id": subject, "object_id": target, "relationship": relationship,
         "description": text, "evidence": [
             {"id": f"passage-{identifier}", "note_id": f"note-{identifier}", "paragraph_id": f"entry-{identifier}",
              "text": text}
         ], **metadata}
        for identifier, subject, target, relationship, text, metadata in claims
    ])


@unittest.skipUnless(os.environ.get("BRAINTOLOGY_TEST_ARCADE_URL"), "ArcadeDB integration service is unconfigured")
class RetrievalWorkflow(unittest.TestCase):
    def setUp(self):
        test_graph.ArcadeGraphWorkflow.setUp(self)
        fixture(self.graph)

    def test_find_path_returns_each_link_and_its_original_passage_within_hop_budget(self):
        memory = MemoryRetrieval(self.graph)

        result = memory.find_path("Mira", "Summit", max_hops=2)
        self.assertEqual([link["id"] for link in result], ["cedar-membership", "observatory"])
        self.assertEqual([link["evidence"][0]["id"] for link in result],
                         ["passage-cedar-membership", "passage-observatory"])
        self.assertEqual(memory.find_path("Mira", "Summit", max_hops=1), [])
        self.assertEqual(memory.find_path("Mira", "Unrecorded place"), [])


    def test_native_semantic_index_supplies_paraphrased_evidence(self):
        index = EmbeddingIndex(self.graph, version=1, dimensions=4)
        index.initialize()
        self.assertIsNone(index.sync(FixtureEmbedding()))
        memory = MemoryRetrieval(self.graph, embedding=FixtureEmbedding(), index=index)

        question = "What reaction did I record during the showing?"
        self.assertEqual(memory.search_claims(question, mode="lexical"), [])
        match, = memory.search_claims(question, mode="hybrid")
        self.assertEqual(match["id"], "impression")
        self.assertEqual(match["attribution"], "diary author")
        self.assertEqual(match["occasion"], "prototype demo")
        self.assertEqual(match["evidence"][0]["id"], "passage-impression")


    def test_compare_evidence_on_the_same_questions_with_a_two_link_budget(self):
        index = EmbeddingIndex(self.graph, version=1, dimensions=4)
        index.initialize()
        cursor = index.sync(FixtureEmbedding(), limit=2)
        while cursor:
            cursor = index.sync(FixtureEmbedding(), after=cursor, limit=2)
        memory = MemoryRetrieval(self.graph, embedding=FixtureEmbedding(), index=index)
        questions = {
            "When did Mira join Harbor?": {"passage-harbor-membership"},
            "What reaction did I record during the showing?": {"passage-impression"},
            "Which building houses the group Mira moved to?": {"passage-cedar-membership", "passage-observatory"},
            "What happened at the aquarium?": set(),
        }
        matches = {}
        for mode in ("lexical", "hybrid", "graph"):
            matches[mode] = {}
            for question in questions:
                links = memory.search_claims(question, mode=mode, limit=2)
                self.assertLessEqual(len(links), 2)
                matches[mode][question] = {source["id"] for link in links for source in link["evidence"]}

        historical, paraphrase, cross_source, unanswerable = questions
        self.assertTrue(questions[historical] <= matches["lexical"][historical])
        self.assertEqual(matches["lexical"][paraphrase], set())
        self.assertTrue(questions[paraphrase] <= matches["hybrid"][paraphrase])
        self.assertFalse(questions[cross_source] <= matches["hybrid"][cross_source])
        self.assertTrue(questions[cross_source] <= matches["graph"][cross_source])
        for mode in matches:
            self.assertEqual(matches[mode][unanswerable], set())


    def test_current_retrieval_excludes_prior_membership_but_history_keeps_it(self):
        memory = MemoryRetrieval(self.graph)

        history = memory.search_claims("Mira membership", mode="lexical", scope="history")
        current = memory.search_claims("Mira membership", mode="lexical", scope="current")
        self.assertIn("harbor-membership", [link["id"] for link in history])
        self.assertNotIn("harbor-membership", [link["id"] for link in current])
        self.assertIn("cedar-membership", [link["id"] for link in current])
        self.assertEqual(memory.find_path("Mira", "Harbor", max_hops=1, scope="current"), [])
        self.assertEqual([link["id"] for link in memory.find_path("Mira", "Harbor", max_hops=1)],
                         ["harbor-membership"])

    def test_a_correction_is_searchable_after_the_next_index_pass(self):
        embedding = FixtureEmbedding()
        index = EmbeddingIndex(self.graph, version=1, dimensions=4)
        index.initialize()
        index.sync(embedding)
        memory = MemoryRetrieval(self.graph, embedding=embedding, index=index)
        question = "Where is the telescope established?"
        self.assertEqual([link["id"] for link in memory.search_claims(question, mode="hybrid")], ["observatory"])
        cursor = index.sync(embedding, limit=1)

        self.graph.correct_claim("observatory", "aardvark-location", {
            "description": "Cedar operates from the Harbor depot.", "object_id": "harbor",
        })

        self.assertEqual(memory.find_path("Mira", "Summit", max_hops=2), [])
        self.assertEqual(memory.search_claims("Summit", mode="lexical"), [])
        self.assertEqual(memory.search_claims(question, mode="hybrid"), [])
        self.assertIsNone(index.sync(embedding, after=cursor))
        self.assertEqual(memory.search_claims(question, mode="hybrid"), [])
        self.assertIsNone(index.sync(embedding))
        replacement, = memory.search_claims(question, mode="hybrid")
        self.assertEqual(replacement["id"], "aardvark-location")
        self.assertEqual(replacement["evidence"][0]["id"], "passage-observatory")
        self.assertEqual([hit["claim_id"] for hit in index.search(embedding.embed_query(question), 1)],
                         ["aardvark-location"])

    def test_answers_keep_historical_dates_attribution_and_cross_source_citations(self):
        memory = MemoryRetrieval(self.graph)
        historical = AnswerAgent(memory, RecallModel(
            "search_memory", {"query": "Mira Harbor", "scope": "history"}, ["passage-harbor-membership"],
            "Mira joined Harbor in early May 2025.",
        )).answer("When did Mira join Harbor?")
        self.assertIn("early May 2025", historical["text"])
        self.assertEqual(historical["citations"][0]["paragraph_id"], "entry-harbor-membership")

        impression = AnswerAgent(memory, RecallModel(
            "search_memory", {"query": "Mira composed"}, ["passage-impression"],
            "The diary author found Mira composed at the prototype demo.",
        )).answer("Who described Mira as composed and when?")
        self.assertIn("diary author", impression["text"])
        self.assertIn("prototype demo", impression["text"])

        combined = AnswerAgent(memory, RecallModel(
            "find_path", {"start": "Mira", "end": "Summit", "max_hops": 2},
            ["passage-cedar-membership", "passage-observatory"],
            "Mira moved to Cedar, which operates from the Summit observatory.",
        )).answer("How does Mira connect to Summit?")
        self.assertFalse(combined["insufficient"])
        self.assertEqual([source["paragraph_id"] for source in combined["citations"]],
                         ["entry-cedar-membership", "entry-observatory"])

        unanswered = AnswerAgent(memory, RecallModel(
            "search_memory", {"query": "aquarium"}, [],
            "",
        )).answer("What happened at the aquarium?")
        self.assertTrue(unanswered["insufficient"])
        self.assertEqual(unanswered["citations"], [])


    @unittest.skipUnless(os.environ.get("BRAINTOLOGY_TEST_OLLAMA_REPLACEMENT_MODEL"),
                         "Ollama replacement embedding model is unconfigured")
    def test_local_replacement_keeps_semantic_recall_across_dimension_changes(self):
        old, key = EmbeddingConfiguration.from_environment()
        replacement = EmbeddingConfiguration(
            "ollama", os.environ["BRAINTOLOGY_TEST_OLLAMA_REPLACEMENT_MODEL"], old.url,
            int(os.environ.get("BRAINTOLOGY_TEST_OLLAMA_REPLACEMENT_DIMENSIONS", "384")),
        )
        self.assertNotEqual(old.dimensions, replacement.dimensions)
        initial = EmbeddingLifecycle(self.graph, old, key)
        initial.initialize()
        initial.run_once()

        lifecycle = EmbeddingLifecycle(self.graph, replacement)
        lifecycle.initialize()
        memory = MemoryRetrieval(self.graph, embedding_pair=lifecycle.active_pair)
        question = "What reaction did I record during the showing?"
        self.assertEqual(memory.search_claims(question, mode="lexical"), [])
        expected = "passage-impression"
        self.assertIn(expected, [source["id"] for link in memory.search_claims(question, mode="hybrid")
                                 for source in link["evidence"]])
        self.assertEqual(lifecycle.active_pair()[1].dimensions, old.dimensions)

        lifecycle.run_once()
        self.assertEqual(lifecycle.active_pair()[1].dimensions, replacement.dimensions)
        self.assertIn(expected, [source["id"] for link in memory.search_claims(question, mode="hybrid")
                                 for source in link["evidence"]])


class RecallModel:
    """A model boundary double that requires the expected evidence in tool output."""

    def __init__(self, tool, arguments, citations, text):
        self.tool = tool
        self.arguments = arguments
        self.citations = citations
        self.text = text

    def chat(self, messages, *, tools=None, schema=None):
        if tools:
            if len(messages) == 2:
                return {"role": "assistant", "tool_calls": [
                    {"function": {"name": self.tool, "arguments": self.arguments}},
                ]}
            return {"role": "assistant"}
        tool_reply = next(json.loads(message["content"]) for message in messages if message["role"] == "tool")
        sources = {source["id"]: claim for claim in tool_reply for source in claim["evidence"]}
        if not self.citations or any(identifier not in sources for identifier in self.citations):
            raise AssertionError("The expected evidence was missing from recall context.")
        if "passage-harbor-membership" in sources:
            claim = sources["passage-harbor-membership"]
            assert claim["dates"]["join"]["original"] == "early May 2025"
            assert claim["submitted_at"] != "2025-05-01"
        if "passage-impression" in sources:
            claim = sources["passage-impression"]
            assert (claim["attribution"], claim["occasion"]) == ("diary author", "prototype demo")
        return {"role": "assistant", "content": json.dumps({
            "text": self.text, "citation_ids": self.citations, "insufficient": False,
        })}


class FixtureEmbedding:
    question = [0.0, 0.0, 0.0, 1.0]
    vectors = {
        "Mira joined Harbor": [1.0, 0.0, 0.0, 0.0],
        "Mira moved to Cedar": [0.0, 1.0, 0.0, 0.0],
        "Cedar operates from": [0.0, 0.0, 1.0, 0.0],
        "Mira seemed composed": question,
    }

    def embed_query(self, text):
        if "telescope" in text:
            return self.vectors["Cedar operates from"]
        if "building" in text:
            return self.vectors["Mira moved to Cedar"]
        if "aquarium" in text:
            return [-0.5, -0.5, -0.5, -0.5]
        if "Harbor" in text:
            return self.vectors["Mira joined Harbor"]
        return self.question

    def embed_documents(self, texts):
        return [next(vector for phrase, vector in self.vectors.items() if phrase in text) for text in texts]
