import json
import unittest

from braintology.recall import AnswerAgent


class Archive:
    def search_claims(self, query, limit=8):
        if query != "Ellis Orchard":
            return []
        return [{
            "id": "orchard-membership", "relationship": "member_of",
            "description": "Ellis joined the Orchard team.",
            "evidence": [{
                "id": "orchard-entry", "note_id": "handoff-log", "paragraph_id": "paragraph-7",
                "text": "Ellis joined the Orchard team in early May.",
            }],
        }][:limit]


class Model:
    def __init__(self):
        self.tool_questions = []

    def chat(self, messages, *, tools=None, schema=None):
        if tools:
            self.tool_questions.append(messages[1]["content"])
            return {"role": "assistant", "tool_calls": [{"function": {
                "name": "search_memory", "arguments": {"query": "Ellis Orchard"},
            }}]} if len(messages) == 2 else {"role": "assistant"}
        result = json.loads(next(message["content"] for message in messages if message["role"] == "tool"))
        evidence_id = "unseen-passage" if "invent" in messages[1]["content"] else result[0]["evidence"][0]["id"]
        return {"role": "assistant", "content": json.dumps({
            "text": "Ellis joined the Orchard team.", "citation_ids": [evidence_id], "insufficient": False,
        })}


class AnswerAgentWorkflow(unittest.TestCase):
    def test_questions_are_standalone_and_only_tool_seen_evidence_is_citable(self):
        agent = AnswerAgent(Archive(), Model())
        recalled = agent.answer("Which team did Ellis join?")
        unsupported = agent.answer("Please invent another citation.")

        self.assertEqual(recalled["text"], "Ellis joined the Orchard team.")
        self.assertEqual([(source["id"], source["note_id"], source["paragraph_id"])
                          for source in recalled["citations"]], [("orchard-entry", "handoff-log", "paragraph-7")])
        self.assertFalse(recalled["insufficient"])
        self.assertTrue(unsupported["insufficient"])
        self.assertEqual(unsupported["citations"], [])
        self.assertEqual(agent.generation.tool_questions[::2],
                         ["Which team did Ellis join?", "Please invent another citation."])
