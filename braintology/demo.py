"""Synthetic notes with evidence for the first-release walkthrough."""

FOLDER = "Diary/Synthetic"
TITLE = "Orchard handoff"
PARAGRAPH_ID = "demo-orchard-handoff"
PASSAGE = "Ellis joined the Orchard team in early May 2026. We met for the handoff the following week."
DEMO_QUESTION = "Which team did Ellis join?"

NOTES = {
    TITLE: {PARAGRAPH_ID: PASSAGE},
    "Cedar Studio": {},
    "Cedar Studio contacts": {
        "demo-design-context": "Ari works on the Design team.",
        "demo-research-context": "Ari works on the Research team.",
    },
    "Team transfer": {
        "demo-transfer-before": "Nadia Voss joined the Cedar Lab team in early May 2026.",
        "demo-transfer-after": "Nadia Voss moved from Cedar Lab to the Lantern team on September 12, 2026.",
    },
    "Beacon kickoff": {"demo-beacon-kickoff": "Eli Chen was on the Beacon kickoff."},
}

ENTITIES = (
    ("demo-ellis", "Ellis", ["Person", "Coworker"]),
    ("demo-orchard", "Orchard", ["Team"]),
    ("demo-ari-design", "Ari", ["Person"]),
    ("demo-ari-research", "Ari", ["Person"]),
    ("demo-design", "Design", ["Team"]),
    ("demo-research", "Research", ["Team"]),
    ("demo-nadia", "Nadia Voss", ["Person"]),
    ("demo-cedar-lab", "Cedar Lab", ["Team"]),
    ("demo-lantern", "Lantern", ["Team"]),
    ("demo-eli", "Eli Chen", ["Person"]),
    ("demo-beacon", "Beacon", ["Project"]),
)


def seed_demo(diary, graph):
    existing = {note["title"]: note["id"] for note in diary.list_notes() if note["folder"] == FOLDER}
    evidence = {}
    for title, paragraphs in NOTES.items():
        note_id = existing.get(title) or diary.create_note(title, FOLDER)["id"]
        for paragraph_id, text in paragraphs.items():
            passage = diary.get_passage(note_id, paragraph_id)
            if passage is None:
                passage = diary.append_paragraph(note_id, text, paragraph_id=paragraph_id, enqueue_construction=False)
            evidence[paragraph_id] = {"id": paragraph_id, "note_id": note_id,
                                      "paragraph_id": paragraph_id, "text": passage["text"]}

    def membership(identifier, subject, team, source, **metadata):
        return {"id": identifier, "subject_id": subject, "object_id": team, "relationship": "member_of",
                "description": evidence[source]["text"], "evidence": [evidence[source]], **metadata}

    graph.publish([
        {"id": identifier, "name": name, "labels": labels} for identifier, name, labels in ENTITIES
    ], [
        membership("demo-orchard-membership", "demo-ellis", "demo-orchard", PARAGRAPH_ID,
                   description="Ellis joined the Orchard team in early May 2026.",
                   attribution="diary author", occasion="Orchard handoff",
                   dates={"join": {"original": "early May 2026", "precision": "approximate"}}),
        membership("demo-ari-design-membership", "demo-ari-design", "demo-design", "demo-design-context"),
        membership("demo-ari-research-membership", "demo-ari-research", "demo-research", "demo-research-context"),
        membership("demo-cedar-lab-membership", "demo-nadia", "demo-cedar-lab", "demo-transfer-before",
                   dates={"join": {"original": "early May 2026", "precision": "approximate"}}),
        membership("demo-lantern-membership", "demo-nadia", "demo-lantern", "demo-transfer-after",
                   dates={"join": {"original": "September 12, 2026", "from": "2026-09-12"}},
                   supersedes="demo-cedar-lab-membership"),
        # The walkthrough corrects this deliberate interpretation while keeping the original passage.
        membership("demo-beacon-membership", "demo-eli", "demo-beacon", "demo-beacon-kickoff",
                   description="Eli Chen joined the Beacon project."),
    ])
    return {"note_id": evidence[PARAGRAPH_ID]["note_id"], "paragraph_id": PARAGRAPH_ID, "question": DEMO_QUESTION}
