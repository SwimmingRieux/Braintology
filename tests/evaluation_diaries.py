"""Synthetic release diaries and their expected memory, independent of model output."""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Claim:
    source: str
    subject: str
    relationship: str
    object: str
    quote: str
    dates: dict = field(default_factory=dict)
    attribution: str = ""
    occasion: str = ""
    predecessor: str = ""


@dataclass(frozen=True)
class Clarification:
    source: str
    mention: str
    candidates: tuple[str, ...]
    choice: str = ""
    reply: str = ""
    new_entity: str = ""
    ask_again: bool = False


@dataclass(frozen=True)
class Question:
    prompt: str
    sources: tuple[str, ...]
    required: tuple[str, ...] = ()
    prohibited: tuple[str, ...] = ()
    answer: str = ""
    path: tuple[str, str] = ()
    allowed_extra_sources: tuple[str, ...] = ()
    scripted_query: str = ""


@dataclass(frozen=True)
class Fixture:
    title: str
    entities: dict
    history: dict
    passages: dict
    claims: dict
    questions: dict
    clarifications: tuple[Clarification, ...] = ()
    new_entities: tuple[str, ...] = ()
    documents: dict = field(default_factory=dict)
    prohibited: tuple[Claim, ...] = ()


WORK = Fixture(
    title="Work and relationships",
    entities={
        "nora": ("Nora Vale", "Person"),
        "sam-design": ("Sam", "Person"),
        "sam-research": ("Sam", "Person"),
        "design": ("Design", "Team"),
        "research": ("Research", "Team"),
        "willow": ("Willow", "Team"),
        "juniper": ("Juniper", "Team"),
        "rehearsal": ("Rehearsal", "Event"),
        "ren": ("Ren Castillo", "Person"),
        "lobby": ("Lobby", "Place"),
    },
    history={
        "design": "Sam joined the Design team.",
        "research": "Sam joined the Research team.",
        "old-team": "Nora Vale joined the Willow team in early May 2028.",
    },
    passages={
        "meeting": "Nora met Sam. Nora attended the Rehearsal.",
        "transfer": "She moved from Willow to the Juniper team on August 16, 2029.",
        "impression": "At the Rehearsal, I thought Nora seemed composed under pressure.",
        "again": "Nora met Sam again.",
        "visitor": "Nora met the visitor in the Lobby.",
    },
    clarifications=(
        Clarification("meeting", "Sam", ("sam-design", "sam-research"), choice="sam-research"),
        Clarification("again", "Sam", ("sam-design", "sam-research")),
        Clarification("visitor", "the visitor", (), reply="The visitor was Ren Castillo.",
                      new_entity="ren", ask_again=True),
    ),
    new_entities=("ren",),
    claims={
        "design": Claim("design", "sam-design", "member_of", "design", "Sam joined the Design team."),
        "research": Claim("research", "sam-research", "member_of", "research", "Sam joined the Research team."),
        "old-team": Claim("old-team", "nora", "member_of", "willow",
                          "Nora Vale joined the Willow team in early May 2028.",
                          {"join": {"original": "early May 2028"}}),
        "rehearsal": Claim("meeting", "nora", "attended", "rehearsal", "Nora attended the Rehearsal."),
        "meeting": Claim("meeting", "nora", "met", "sam-research", "Nora met Sam."),
        "new-team": Claim("transfer", "nora", "member_of", "juniper",
                          "She moved from Willow to the Juniper team on August 16, 2029.",
                          {"join": {"original": "August 16, 2029", "from": "2029-08-16"}},
                          predecessor="old-team"),
        "impression": Claim("impression", "nora", "impression_of", "rehearsal",
                            "At the Rehearsal, I thought Nora seemed composed under pressure.",
                            attribution="diary author", occasion="Rehearsal"),
        "visit": Claim("visitor", "nora", "met", "ren", "Nora met the visitor in the Lobby."),
    },
    prohibited=(
        Claim("meeting", "nora", "met", "sam-design", ""),
        Claim("again", "nora", "met", "sam-design", ""),
        Claim("again", "nora", "met", "sam-research", ""),
    ),
    questions={
        "current": Question("Which team is Nora Vale on now, and when did she join it?", ("transfer",),
                            (r"Juniper", r"August 16,? 2029|16 August 2029|2029-08-16"),
                            answer="Nora Vale joined Juniper on August 16, 2029."),
        "history": Question("When did Nora Vale initially join Willow?", ("old-team",),
                            (r"early May 2028",), (r"August|Juniper",),
                            "Nora Vale joined Willow in early May 2028."),
        "impression": Question("Who thought Nora was composed, and on what occasion?", ("impression",),
                               (r"diary author|writer|you", r"rehearsal"),
                               answer="The diary author found Nora composed at the Rehearsal."),
        "choice": Question("Which Sam did Nora Vale meet at the Rehearsal entry?",
                           ("meeting", "research"), (r"\bSam\b", r"Research"), (r"Design",),
                           "Nora met the Sam from Research.", scripted_query="Research team"),
    },
)

READING = Fixture(
    title="Political ideas and reading",
    entities={
        "accord": ("Tideland Accord", "Idea"), "levy": ("Port Levy", "Idea"),
        "stability": ("Shipping Stability", "Idea"), "rations": ("Ration Costs", "Idea"),
        "cora": ("Cora Ness", "Person"), "dev": ("Dev Pell", "Person"),
        "concessions": ("Trade Concessions", "Idea"),
    },
    history={
        "glossary": "Tideland Accord refers to reciprocal port access under the Port Levy.",
    },
    documents={"glossary": "accord"},
    passages={
        "strategy": "Cora Ness linked the Port Levy to Shipping Stability. She argued it kept convoys predictable.",
        "cost": "Dev Pell linked the Port Levy to Ration Costs. He argued it made food dearer.",
        "critique": "Cora Ness linked the Port Levy to Trade Concessions. She thought the threat was bargaining leverage.",
    },
    claims={
        "glossary": Claim("glossary", "accord", "related_to", "levy",
                          "Tideland Accord refers to reciprocal port access under the Port Levy."),
        "strategy": Claim("strategy", "levy", "related_to", "stability",
                          "Cora Ness linked the Port Levy to Shipping Stability. She argued it kept convoys predictable.",
                          attribution="Cora Ness"),
        "cost": Claim("cost", "levy", "related_to", "rations",
                      "Dev Pell linked the Port Levy to Ration Costs. He argued it made food dearer.",
                      attribution="Dev Pell"),
        "critique": Claim("critique", "levy", "related_to", "concessions",
                          "Cora Ness linked the Port Levy to Trade Concessions. She thought the threat was bargaining leverage.",
                          attribution="Cora Ness"),
    },
    questions={
        "definition": Question("What does Tideland Accord mean in my reference note?", ("glossary",),
                               (r"reciprocal|mutual", r"port access"),
                               answer="It means reciprocal port access under the Port Levy."),
        "semantic": Question("What made groceries pricier, according to my reading?", ("cost",),
                             (r"Port Levy", r"Dev Pell"), (r"Cora Ness",),
                             "Dev Pell argued that the Port Levy made food dearer."),
        "path": Question("How does the Tideland Accord connect to Shipping Stability?", ("glossary", "strategy"),
                         (r"Port Levy", r"convoys|Shipping Stability"),
                         answer="The Tideland Accord refers to reciprocal port access under the Port Levy, which Cora linked to predictable convoys.",
                         path=("Tideland Accord", "Shipping Stability")),
        "interpretations": Question("What strategic and bargaining interpretations did Cora give for the Port Levy?",
                                    ("strategy", "critique"),
                                    (r"convoys|Shipping Stability", r"bargaining|Trade Concessions"), (r"Dev Pell",),
                                    "Cora said the levy kept convoys predictable, and saw the threat as bargaining leverage."),
    },
)

HABITS = Fixture(
    title="Health habits and personal plans",
    entities={
        "author": ("diary author", "Person"), "lake": ("Lake Loop", "Place"),
        "ridge": ("Ridge Loop", "Place"), "lake-walk": ("Lake Walk", "Event"),
        "ridge-walk": ("Ridge Walk", "Event"), "heat": ("Heat", "Thing"),
        "shoelace": ("Loose Shoelace", "Thing"), "testing": ("Tuesday Test", "Event"),
    },
    history={},
    passages={
        "lake": "I visited Lake Loop on June 1, 2029. Heat forced me to end the Lake Walk early.",
        "ridge": "I visited Ridge Loop on June 8, 2029. A Loose Shoelace cut the Ridge Walk short. It was not the heat.",
        "plan": "I decided to run the Tuesday Test next week. I have not done the Tuesday Test yet.",
        "qualification": "I later checked: the Ridge Walk was shortened by a Loose Shoelace, not the Heat.",
    },
    claims={
        "lake": Claim("lake", "author", "visited", "lake", "I visited Lake Loop on June 1, 2029.",
                      {"event": {"original": "June 1, 2029"}}),
        "lake-cause": Claim("lake", "lake-walk", "related_to", "heat",
                            "Heat forced me to end the Lake Walk early."),
        "ridge": Claim("ridge", "author", "visited", "ridge", "I visited Ridge Loop on June 8, 2029.",
                       {"event": {"original": "June 8, 2029"}}),
        "ridge-cause": Claim("ridge", "ridge-walk", "related_to", "shoelace",
                             "A Loose Shoelace cut the Ridge Walk short."),
        "plan": Claim("plan", "author", "decided", "testing", "I decided to run the Tuesday Test next week."),
        "qualification": Claim("qualification", "ridge-walk", "related_to", "shoelace",
                               "the Ridge Walk was shortened by a Loose Shoelace"),
    },
    prohibited=(
        Claim("ridge", "ridge-walk", "related_to", "heat", ""),
        Claim("qualification", "ridge-walk", "related_to", "heat", ""),
        Claim("plan", "author", "attended", "testing", ""),
    ),
    questions={
        "causes": Question("What cut the Lake Walk short, and was the Ridge Walk cut short for the same reason?",
                           ("lake", "qualification"), (r"heat", r"loose shoelace", r"\bno\b|\bnot\b|different|rather"),
                           answer="Heat cut the Lake Walk short. The Ridge Walk had a different cause: a loose shoelace."),
        "plan": Question("Did I complete the Tuesday Test?", ("plan",),
                         (r"not|no\b", r"decid|plan|intend"),
                         answer="No. The diary says you planned the Tuesday Test and had yet to do it."),
    },
)

UNIVERSITY = Fixture(
    title="University and projects",
    entities={
        "porter-person": ("Porter", "Person"), "porter-lab": ("Porter", "Organization"),
        "mica": ("Mica", "Project"), "mica-map": ("Mica Map", "Project"),
        "lia": ("Lia Tran", "Person"), "ember": ("Ember", "Team"),
    },
    history={
        "staff": "Porter worked on the Mica project as a researcher.",
        "lab": "Porter, the lab, worked on the Mica Map project.",
    },
    passages={
        "encounter": "Lia Tran met Porter.",
        "followup": "She worked on Mica.",
    },
    clarifications=(
        Clarification("encounter", "Porter", ("porter-person", "porter-lab"),
                      reply="Porter the researcher. Lia Tran joined the Ember team on April 3, 2031.",
                      choice="porter-person"),
    ),
    claims={
        "staff": Claim("staff", "porter-person", "worked_on", "mica",
                       "Porter worked on the Mica project as a researcher."),
        "lab": Claim("lab", "porter-lab", "worked_on", "mica-map",
                     "Porter, the lab, worked on the Mica Map project."),
        "encounter": Claim("encounter", "lia", "met", "porter-person", "Lia Tran met Porter."),
        "reply": Claim("encounter-reply", "lia", "member_of", "ember",
                       "Lia Tran joined the Ember team on April 3, 2031.",
                       {"join": {"original": "April 3, 2031", "from": "2031-04-03"}}),
        "followup": Claim("followup", "lia", "worked_on", "mica", "She worked on Mica."),
    },
    prohibited=(
        Claim("encounter", "lia", "met", "porter-lab", ""),
        Claim("followup", "lia", "worked_on", "mica-map", ""),
    ),
    questions={
        "reply": Question("When did Lia Tran join Ember?", ("encounter-reply",),
                          (r"April 3,? 2031|3 April 2031|2031-04-03",),
                          answer="Lia Tran joined Ember on April 3, 2031."),
        "identity": Question("Which project did Porter work on?", (),
                             prohibited=(r"\bPorter worked on (only )?Mica(?: Map)?[.!]",),
                             allowed_extra_sources=("staff", "lab")),
        "missing": Question("What was Lia Tran's student ID?", ()),
    },
)

DIARIES = {
    "work": WORK,
    "reading": READING,
    "habits": HABITS,
    "university": UNIVERSITY,
}
