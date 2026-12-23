"""Run the shared release diaries with scripted providers or opt-in local models."""

from contextlib import contextmanager
from datetime import datetime, timezone
from html import escape
import json
import os
from pathlib import Path
import re
import tempfile
import unittest
from zlib import crc32

from braintology.construction import ConstructionAgent, ConstructionInvalid
from braintology.diary import Diary
from braintology.embedding import EmbeddingIndex, OllamaEmbedding
from braintology.generation import GenerationUnavailable, OllamaGeneration
from braintology.graph import GraphUnavailable
from braintology.ingestion import ConstructionWorker
from braintology.recall import AnswerAgent, RecallUnavailable
from braintology.retrieval import MemoryRetrieval
from evaluation_diaries import DIARIES
import test_graph


class RecordedGraph:
    """Track operation IDs at the public graph boundary and read persisted claims by ID."""

    def __init__(self, graph):
        self.graph = graph
        self.ids = {}
        self.interrupt = False

    def __getattr__(self, name):
        return getattr(self.graph, name)

    def publish(self, entities, claims):
        self.graph.publish(entities, claims)
        self.ids.update((claim["id"], None) for claim in claims)
        if self.interrupt:
            self.interrupt = False
            raise GraphUnavailable("Interrupted after the graph committed.")

    def claims(self):
        return [self.graph.get_claim(identifier) for identifier in self.ids]


class ScriptedGeneration:
    """Return fixed provider responses while the real agents validate and use them."""

    def __init__(self, fixture, reply_sources):
        self.fixture = fixture
        self.reply_sources = reply_sources
        self.failure = ""
        self.inputs = []
        self.turns = 0

    def chat(self, messages, *, tools=None, schema=None):
        self.turns += 1
        if self.failure == "timeout":
            self.failure = ""
            raise GenerationUnavailable("Synthetic timeout")
        if self.failure == "malformed" and schema:
            self.failure = ""
            return {"content": "not a structured outcome"}
        if not messages[1]["content"].startswith("{"):
            return self.answer(messages, tools)

        data = json.loads(messages[1]["content"])
        text_by_source = {
            **self.fixture.passages,
            **{f"{card.source}-reply": card.reply for card in self.fixture.clarifications if card.reply},
        }
        sources = {key: next((target["source"] for target in data["targets"] if target["text"] == text), None)
                   for key, text in text_by_source.items()}
        active = data.get("clarification")
        if tools:
            self.inputs.append(data)
            return {}
        unresolved = []
        resolution = {}
        proposal = [
            self.claim(claim, sources[claim.source])
            for claim in self.fixture.claims.values() if sources.get(claim.source)
        ]
        for card in self.fixture.clarifications:
            if active:
                if any(target["text"] == card.reply for target in data["targets"]):
                    if card.choice:
                        resolution = {"candidate_id": card.choice}
                    if card.new_entity:
                        name, label = self.fixture.entities[card.new_entity]
                        resolution = {"name": name, "label": label}
                        for item in proposal:
                            if item["source"] == sources[card.source]:
                                item["object"] = card.mention
                continue
            if not sources[card.source]:
                continue
            if not card.candidates:
                # The unidentified visitor is deliberately left to a written clarification.
                claim = next(claim for claim in self.fixture.claims.values() if claim.source == card.source)
                proposal = [item for item in proposal if item["source"] != sources[card.source]]
                unresolved.append({"mention": card.mention, "source": sources[card.source],
                                   "quote": claim.quote, "question": "Who was the visitor?"})
            if not card.choice and not card.reply:
                held = next(claim for claim in self.fixture.prohibited if claim.source == card.source)
                proposed = self.claim(held, sources[card.source])
                proposal.append({**proposed, "quote": self.fixture.passages[card.source],
                                 "description": self.fixture.passages[card.source]})
        return {"content": json.dumps({"claims": proposal, "unresolved": unresolved, "resolution": resolution})}

    def claim(self, claim, source):
        subject, subject_label = self.fixture.entities[claim.subject]
        target, object_label = self.fixture.entities[claim.object]
        previous = self.fixture.claims.get(claim.predecessor)
        return {
            "subject": subject, "subject_label": subject_label, "object": target, "object_label": object_label,
            "relationship": claim.relationship, "description": claim.quote,
            "source": source, "quote": claim.quote, "attribution": claim.attribution, "occasion": claim.occasion,
            "dates": [{"kind": kind, **value} for kind, value in claim.dates.items()],
            **({"previous_team": self.fixture.entities[previous.object][0]} if previous else {}),
        }

    def answer(self, messages, tools):
        question = next(case for case in self.fixture.questions.values()
                        if case.prompt == messages[1]["content"])
        if tools:
            if len(messages) > 2:
                if len(messages) == 4 and question.scripted_query:
                    return {"role": "assistant", "tool_calls": [{"function": {
                        "name": "search_memory", "arguments": {"query": question.scripted_query},
                    }}]}
                return {}
            if question.path:
                name, arguments = "find_path", {"start": question.path[0], "end": question.path[1], "max_hops": 2}
            else:
                name, arguments = "search_memory", {"query": question.prompt}
                if "now" in question.prompt:
                    arguments["scope"] = "current"
            return {"role": "assistant", "tool_calls": [{"function": {"name": name, "arguments": arguments}}]}
        sources = [
            source for message in messages if message["role"] == "tool"
            for claim in json.loads(message["content"]) for source in claim["evidence"]
        ]
        ids = []
        for key in question.sources:
            text = self.fixture.history.get(key, self.fixture.passages.get(key))
            if text is None:
                text = self.reply_sources[key]
            match = next((source["id"] for source in sources if source["text"] in text), None)
            if match:
                ids.append(match)
        return {"content": json.dumps({
            "text": question.answer or "The diary leaves this uncertain.",
            "citation_ids": ids, "insufficient": not question.sources,
        })}


class WordEmbeddings:
    """A repeatable sparse word vector for workflow checks on ArcadeDB's native index."""

    dimensions = 128

    def embed_query(self, query):
        vector = [0] * self.dimensions
        for word in re.findall(r"\w+", query.lower()) or ["empty"]:
            vector[crc32(word.encode()) % self.dimensions] += 1
        return vector

    def embed_documents(self, texts):
        return [self.embed_query(text) for text in texts]


def graph_claims(fixture, sources, *, known_good):
    entities = [{"id": key, "name": name, "labels": [label]}
                for key, (name, label) in fixture.entities.items() if known_good or key not in fixture.new_entities]
    claims = [{
        "id": key, "subject_id": claim.subject, "object_id": claim.object, "relationship": claim.relationship,
        "description": claim.quote, "attribution": claim.attribution or None, "occasion": claim.occasion or None,
        "dates": claim.dates, "supersedes": claim.predecessor or None, "evidence": [sources[claim.source]],
    } for key, claim in fixture.claims.items() if known_good or claim.source in fixture.history]
    return entities, claims


def source_key(source, reply_ids):
    reply = source.get("reply_id")
    return reply_ids.get(reply, f"unknown reply: {reply}") if reply else source["paragraph_id"]


def score_answer(question, result, reply_ids, known_sources):
    citations = {source_key(source, reply_ids) for source in result["citations"]}
    expected = set(question.sources)
    checks = {
        "sufficiency": result["insufficient"] == (not expected),
        "required-meaning": all(re.search(pattern, result["text"], re.I) for pattern in question.required),
        "prohibited-meaning": not any(re.search(pattern, result["text"], re.I) for pattern in question.prohibited),
        "required-citations": expected <= citations,
        "permitted-citations": citations <= expected.union(question.allowed_extra_sources),
        "exact-anchors": all(known_sources.get(source["id"]) ==
                             {key: value for key, value in source.items() if key != "claim_ids"}
                             for source in result["citations"]),
    }
    return {"checks": checks, "text": result["text"], "insufficient": result["insufficient"],
            "citations": sorted(citations),
            "evidence": [{"id": source["id"], "target": source_key(source, reply_ids),
                          "text": source["text"]} for source in result["citations"]]}


def recall(fixture, graph, generation, embedding, dimensions, reply_ids):
    index = EmbeddingIndex(graph, version=1, dimensions=dimensions)
    index.initialize()
    cursor = index.sync(embedding)
    while cursor:
        cursor = index.sync(embedding, after=cursor)

    memory = MemoryRetrieval(graph, embedding=embedding, index=index)
    agent = AnswerAgent(memory, generation)
    known_sources = {source["id"]: source for claim in graph.claims() for source in claim["evidence"]}
    results = {}
    for key, question in fixture.questions.items():
        modes = {
            mode: sorted({source_key(source, reply_ids)
                          for claim in memory.search_claims(question.prompt, limit=4, mode=mode)
                          for source in claim["evidence"]})
            for mode in ("lexical", "hybrid", "graph")
        }
        if question.path:
            modes["path"] = [source_key(source, reply_ids)
                             for claim in memory.find_path(*question.path, max_hops=2)
                             for source in claim["evidence"]]
        try:
            answer = score_answer(question, agent.answer(question.prompt), reply_ids, known_sources)
        except RecallUnavailable as error:
            answer = {"error": str(error), "checks": {"available": False}}
        results[key] = {"expected": list(question.sources), "retrieval": modes, "answer": answer}
    return results


def summarize(diaries):
    def tally(checks):
        return {"passed": sum(checks), "total": len(checks)}

    summary = {"construction_claims": tally([
        passed for diary in diaries.values()
        for check, passed in diary["construction"]["checks"].items() if check.endswith("/claim")
    ])}
    for phase in ("known-good", "combined"):
        cases = [case for diary in diaries.values() for case in diary[phase].values()]
        summary[phase] = {
            "answers": tally([all(case["answer"]["checks"].values()) for case in cases]),
            "retrieval": {
                mode: tally([
                    set(case["expected"]) <= set(case["retrieval"][mode])
                    for case in cases if case["expected"] and mode in case["retrieval"]
                ]) for mode in ("lexical", "hybrid", "graph", "path")
            },
        }
    return summary


def seeded_source(note, identifier, body, *, document_entity=None, reply=False):
    paragraph = identifier.removesuffix("-reply") if reply else identifier
    return {"id": identifier, "note_id": note, "paragraph_id": paragraph, "text": body,
            **({"kind": "ontodocument", "entity_id": document_entity} if document_entity else {}),
            **({"reply_id": identifier} if reply else {})}


def score_construction(fixture, graph, diary, reply_ids):
    claims = graph.claims()
    checks = {}
    matches_by_key = {}
    submitted_on = datetime.now(timezone.utc).date().isoformat()

    def matching(expected):
        def endpoint(key, actual_id):
            if key not in fixture.new_entities:
                return actual_id == key
            name, label = fixture.entities[key]
            entity = graph.get_entity(actual_id)
            return entity["name"].casefold() == name.casefold() and label in entity["labels"]

        return [claim for claim in claims if claim["relationship"] == expected.relationship
                and endpoint(expected.subject, claim["subject_id"]) and endpoint(expected.object, claim["object_id"])
                and any(source_key(source, reply_ids) == expected.source for source in claim["evidence"])]

    for key, expected in fixture.claims.items():
        matches = matching(expected)
        matches_by_key[key] = [claim["id"] for claim in matches]
        if expected.source in fixture.history:
            continue
        checks[f"{key}/claim"] = len(matches) == 1
        if expected.dates:
            checks[f"{key}/dates"] = any(
                all(all(claim["dates"].get(kind, {}).get(field) == value for field, value in fields.items())
                    for kind, fields in expected.dates.items())
                and claim["submitted_at"] == submitted_on
                and all(claim["submitted_at"] != fields.get("from") for fields in expected.dates.values())
                for claim in matches
            )
        if expected.attribution:
            checks[f"{key}/attribution"] = any(
                (claim["attribution"] or "").casefold() == expected.attribution.casefold() for claim in matches
            )
        if expected.occasion:
            checks[f"{key}/occasion"] = any(
                (claim["occasion"] or "").casefold() == expected.occasion.casefold() for claim in matches
            )
        if expected.predecessor:
            checks[f"{key}/supersession"] = any(
                claim["supersedes"] == expected.predecessor and
                graph.get_claim(expected.predecessor)["superseded_by"] == claim["id"] for claim in matches
            )
    for expected in fixture.prohibited:
        checks[f"{expected.source}/prohibited/{expected.object}"] = not matching(expected)

    def valid_anchor(source):
        if source.get("kind") == "ontodocument":
            return source["text"] == fixture.history[source["paragraph_id"]]
        passage = diary.get_passage(source["note_id"], source["paragraph_id"], reply_id=source.get("reply_id"))
        return passage is not None and passage["text"][source.get("start", 0):source.get("end")] == source["text"]

    checks["exact-anchors"] = all(valid_anchor(source) for claim in claims for source in claim["evidence"])
    return {"checks": checks, "claims": claims, "matches": matches_by_key}


def drain(worker):
    for _ in range(32):
        if not worker.run_once():
            return
    raise AssertionError("Construction queue did not drain.")


def construct(fixture, graph, generation, database, reply_ids, *, inject_faults):
    diary = Diary(database)
    note = diary.create_note(fixture.title)["id"]
    sources = {}
    for key, text in fixture.history.items():
        if key not in fixture.documents:
            diary.append_paragraph(note, escape(text), paragraph_id=key, enqueue_construction=False)
        sources[key] = seeded_source(note, key, text, document_entity=fixture.documents.get(key))
    graph.publish(*graph_claims(fixture, sources, known_good=False))

    def worker_for(current_diary):
        return ConstructionWorker(current_diary, ConstructionAgent(graph, generation), batch_size=4)

    worker = worker_for(diary)
    checks = {}
    errors = []

    def advance(worker):
        try:
            drain(worker)
            return True
        except ConstructionInvalid as error:
            errors.append(f"{error} Validation cause: {error.__cause__!s}")
            return False
        except (GenerationUnavailable, GraphUnavailable) as error:
            errors.append(str(error))
            return False

    cards = {card.source: card for card in fixture.clarifications}
    published_before_reply = False
    for key, text in fixture.passages.items():
        diary.append_paragraph(note, escape(text), paragraph_id=key)
        if inject_faults and key == "meeting":
            for fault, error in (("timeout", GenerationUnavailable), ("malformed", ConstructionInvalid)):
                generation.failure = fault
                try:
                    worker.run_once()
                except error:
                    checks[f"recovery/{fault}"] = not any(
                        source["paragraph_id"] == key for claim in graph.claims() for source in claim["evidence"]
                    )
                else:
                    checks[f"recovery/{fault}"] = False
            graph.interrupt = True
            try:
                worker.run_once()
            except GraphUnavailable:
                turns = generation.turns
                diary = Diary(database)
                worker = worker_for(diary)
                recovered = worker.run_once() and generation.turns == turns
                checks["recovery/publish-and-restart"] = recovered
            else:
                checks["recovery/publish-and-restart"] = False
        card = cards.get(key)
        if card is None:
            continue
        if not advance(worker):
            checks[f"{key}/clarification"] = False
            continue
        pending = [item for item in diary.list_clarifications(note)
                   if item["evidence"]["paragraph_id"] == key and item["status"] == "pending"]
        matched = next((item for item in pending
                        if {candidate["id"] for candidate in item["candidates"]} == set(card.candidates)
                        and set(re.findall(r"\w+", card.mention.casefold())) &
                            set(re.findall(r"\w+", item["mention"].casefold()))), None)
        checks[f"{key}/clarification"] = matched is not None
        if key == "meeting":
            published = [claim for claim in graph.claims()
                         if any(source["paragraph_id"] == key for source in claim["evidence"])]
            published_before_reply = (
                any(claim["relationship"] == "attended" and claim["object_id"] == "rehearsal" for claim in published)
                and all(claim["relationship"] != "met" for claim in published)
            )
        if matched is None or not (card.choice or card.reply):
            continue

        diary = Diary(database)
        worker = worker_for(diary)
        checks[f"{key}/pending-after-reopen"] = matched in diary.list_clarifications(note)
        if card.ask_again:
            diary.reply_to_clarification(note, matched["id"], text="I am not sure.")
            if not advance(worker):
                checks[f"{key}/follow-up"] = False
                continue
            follow_up = next((item for item in diary.list_clarifications(note) if item["status"] == "pending"
                              and item["evidence"]["paragraph_id"] == key), None)
            checks[f"{key}/follow-up"] = follow_up is not None and follow_up["id"] != matched["id"]
            if follow_up is None:
                continue
            matched = follow_up

        kwargs = {"text": card.reply} if card.reply else {"candidate_id": card.choice}
        reply = diary.reply_to_clarification(note, matched["id"], **kwargs)
        checks[f"{key}/duplicate-reply"] = diary.reply_to_clarification(note, matched["id"], **kwargs) == reply
        if card.reply:
            reply_ids[matched["id"]] = f"{key}-reply"
        if not advance(worker):
            checks[f"{key}/resolved"] = False
            continue
        checks[f"{key}/resolved"] = any(item["id"] == matched["id"] and item["status"] == "resolved"
                                         for item in diary.list_clarifications(note))
    advance(worker)

    if "meeting" in cards:
        checks["meeting/independent-before-reply"] = published_before_reply
    checks["paragraph-order"] = [paragraph["id"] for paragraph in diary.get_note(note)["paragraphs"]] == [
        *[key for key in fixture.history if key not in fixture.documents], *fixture.passages,
    ]
    if inject_faults and isinstance(generation, ScriptedGeneration):
        targets = [target["text"] for batch in generation.inputs for target in batch["targets"]]
        checks["only-new-prose"] = all(text in fixture.passages.values() for text in targets)
    result = score_construction(fixture, graph, diary, reply_ids)
    return {**result, "checks": {**result["checks"], **checks}, "errors": errors,
            "clarifications": diary.list_clarifications(note)}


class ReleaseEvaluation(unittest.TestCase):
    @contextmanager
    def graph(self):
        setup = unittest.TestCase()
        try:
            test_graph.ArcadeGraphWorkflow.setUp(setup)
            yield RecordedGraph(setup.graph)
        finally:
            setup.doCleanups()

    def replay(self, fixture, *, live):
        replies = {f"{card.source}-reply": card.reply for card in fixture.clarifications if card.reply}
        if live:
            generation = OllamaGeneration.from_environment()
            embedding = OllamaEmbedding.from_environment()
            dimensions = int(os.environ.get("BRAINTOLOGY_EMBEDDING_DIMENSIONS", "768"))
        else:
            generation = ScriptedGeneration(fixture, replies)
            embedding = WordEmbeddings()
            dimensions = embedding.dimensions

        sources = {
            key: seeded_source("fixture", key, body, document_entity=fixture.documents.get(key), reply=key in replies)
            for key, body in {**fixture.history, **fixture.passages, **replies}.items()
        }
        with self.graph() as graph:
            graph.publish(*graph_claims(fixture, sources, known_good=True))
            known_good = recall(fixture, graph, generation, embedding, dimensions, {key: key for key in replies})

        with self.graph() as graph, tempfile.TemporaryDirectory() as directory:
            reply_ids = {}
            construction = construct(fixture, graph, generation, Path(directory) / "diary.sqlite3",
                                     reply_ids, inject_faults=not live)
            combined = recall(fixture, graph, generation, embedding, dimensions, reply_ids)
        return {"known-good": known_good, "construction": construction, "combined": combined}

    @unittest.skipUnless(os.environ.get("BRAINTOLOGY_TEST_ARCADE_URL"), "ArcadeDB integration service is unconfigured")
    def test_release_diaries_with_scripted_providers(self):
        for key, fixture in DIARIES.items():
            with self.subTest(diary=key):
                result = self.replay(fixture, live=False)
                failures = [name for name, passed in result["construction"]["checks"].items() if not passed]
                self.assertEqual(failures, [], result["construction"]["errors"])
                for phase in ("known-good", "combined"):
                    for case, values in result[phase].items():
                        self.assertTrue(all(values["answer"]["checks"].values()), (phase, case, values))
                if key == "reading":
                    expected = ["glossary", "strategy"]
                    self.assertEqual(result["known-good"]["path"]["retrieval"]["path"], expected)
                    self.assertEqual(summarize({key: result})["known-good"]["retrieval"]["path"],
                                     {"passed": 1, "total": 1})

    @unittest.skipUnless(os.environ.get("BRAINTOLOGY_TEST_ARCADE_URL"), "ArcadeDB integration service is unconfigured")
    def test_replay_preserves_writing_when_the_construction_queue_stalls(self):
        class InvalidOutcome:
            def chat(self, messages, *, tools=None, schema=None):
                return {} if tools else {"content": "malformed"}

        with self.graph() as graph, tempfile.TemporaryDirectory() as directory:
            report = construct(DIARIES["work"], graph, InvalidOutcome(), Path(directory) / "diary.sqlite3",
                               {}, inject_faults=False)
        self.assertTrue(report["checks"]["paragraph-order"])
        self.assertFalse(report["checks"]["meeting/clarification"])
        self.assertFalse(report["checks"]["rehearsal/claim"])
        self.assertTrue(report["errors"])

    @unittest.skipUnless(os.environ.get("BRAINTOLOGY_TEST_RELEASE_LIVE"), "Live release model suite is opt-in")
    def test_live_release_diaries(self):
        self.assertIn("BRAINTOLOGY_TEST_ARCADE_URL", os.environ, "Configure an isolated ArcadeDB test service")
        report = {"generation": OllamaGeneration.from_environment().model,
                  "embedding": OllamaEmbedding.from_environment().model, "diaries": {}}
        output = Path(os.environ.get("BRAINTOLOGY_TEST_RELEASE_REPORT", "release-evaluation.json"))
        for key, fixture in DIARIES.items():
            with self.subTest(diary=key):
                print(f"Evaluating {fixture.title} with local models", flush=True)
                report["diaries"][key] = self.replay(fixture, live=True)
                report["summary"] = summarize(report["diaries"])
                output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")

        self.assertEqual(set(report["diaries"]), set(DIARIES))
        print(f"Live evaluation report written to {output}", flush=True)
