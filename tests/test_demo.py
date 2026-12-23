import os
from pathlib import Path
import tempfile
import unittest

from braintology.demo import seed_demo
from braintology.diary import Diary
from braintology.retrieval import MemoryRetrieval
import test_graph


@unittest.skipUnless(os.environ.get("BRAINTOLOGY_TEST_ARCADE_URL"), "ArcadeDB integration service is unconfigured")
class DemoWorkflow(unittest.TestCase):
    def setUp(self):
        test_graph.ArcadeGraphWorkflow.setUp(self)

    def test_seeded_walkthrough_preserves_exact_sources_and_corrections_on_reopen(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "demo.sqlite3"
            diary = Diary(database)
            first = seed_demo(diary, self.graph)

            self.assertEqual({note["title"] for note in diary.list_notes()},
                             {"Orchard handoff", "Cedar Studio", "Cedar Studio contacts",
                              "Team transfer", "Beacon kickoff"})
            studio = next(note for note in diary.list_notes() if note["title"] == "Cedar Studio")
            self.assertEqual(diary.get_note(studio["id"])["paragraphs"], [])
            memory = MemoryRetrieval(self.graph)
            orchard, = memory.search_claims("Ellis Orchard", mode="lexical")
            self.assertEqual(orchard["evidence"][0]["paragraph_id"], first["paragraph_id"])
            ari = self.graph.find_entities("Ari")
            self.assertEqual({self.graph.entity_context(person["id"])[0] for person in ari},
                             {"Ari works on the Design team.", "Ari works on the Research team."})

            historical = memory.find_path("Nadia Voss", "Cedar Lab", max_hops=1)
            self.assertEqual(historical[0]["dates"]["join"]["original"], "early May 2026")
            self.assertEqual(memory.find_path("Nadia Voss", "Cedar Lab", max_hops=1, scope="current"), [])
            current, = memory.find_path("Nadia Voss", "Lantern", max_hops=1, scope="current")
            self.assertEqual(current["dates"]["join"]["original"], "September 12, 2026")

            mistaken, = memory.search_claims("Eli Chen Beacon", mode="lexical")
            replacement = self.graph.correct_claim(mistaken["id"], "demo-beacon-correction", {
                "relationship": "worked_on", "description": "Eli Chen helped at the Beacon kickoff.",
            })
            reopened = Diary(database)
            self.assertEqual(seed_demo(reopened, self.graph), first)
            corrected, = memory.search_claims("Eli Chen Beacon", mode="lexical")
            self.assertEqual(corrected, replacement)
            self.assertFalse(self.graph.get_claim(mistaken["id"])["eligible"])
            for source in [orchard["evidence"][0], current["evidence"][0], corrected["evidence"][0]]:
                passage = reopened.get_passage(source["note_id"], source["paragraph_id"])
                self.assertEqual(passage["text"], source["text"])
            self.assertEqual(corrected["evidence"][0]["text"], "Eli Chen was on the Beacon kickoff.")
