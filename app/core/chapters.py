"""Strands and chapters for choosing what to learn (v0.6.2).

Cambridge objective codes name their strand: 9Bs.01 is Biology, 9ESp.02 Earth and Space, 9Rv.01 Reading,
9Ww.01 Writing, 9Ni.02 Number ... (checked against the Stage 9 frameworks). Chapters are the curriculum
topics (sub-strands such as "Integers, powers and roots"). Objectives whose code does not follow the pattern
fall back to the topic name ("Biology: Structure and function" -> Biology) and finally to "Other".
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.core import curriculum, pathway
from app.db.connection import Database

# Longest prefixes first, so "ES" wins over "E..." and "SIC"/"SL" over "S".
STRANDS: dict[str, list[tuple[str, str]]] = {
    "MATH": [("TWM", "Thinking and working mathematically"), ("N", "Number"), ("A", "Algebra"),
             ("G", "Geometry and measure"), ("S", "Statistics and probability")],
    "SCI": [("TWS", "Thinking and working scientifically"), ("SIC", "Science in context"), ("ES", "Earth and space"),
            ("B", "Biology"), ("C", "Chemistry"), ("P", "Physics")],
    "ENG": [("SL", "Speaking and listening"), ("R", "Reading"), ("W", "Writing")],
}
# Display order (the order in the frameworks, with the cross-cutting strands last).
ORDER: dict[str, list[str]] = {
    "MATH": ["Number", "Algebra", "Geometry and measure", "Statistics and probability",
             "Thinking and working mathematically"],
    "SCI": ["Biology", "Chemistry", "Physics", "Earth and space", "Thinking and working scientifically",
            "Science in context"],
    "ENG": ["Reading", "Writing", "Speaking and listening"],
}
CODE_RE = re.compile(r"^\*?\s*(?:\d{1,2})?([A-Z][A-Za-z]*)[.\s]?\d")
NAME_ALIASES = {"earth and space": "Earth and space", "earth & space": "Earth and space", "maths": None}

BUCKETS = ("mastered", "provisional", "learning", "review", "not_started")
WEIGHT = {"mastered": 1.0, "provisional": 0.75, "learning": 0.4, "review": 0.25, "not_started": 0.0}


def strand_of(subject: str, lo_code: str, topic_name: str = "") -> str:
    m = CODE_RE.match((lo_code or "").strip())
    if m:
        letters = m.group(1)
        for prefix, name in STRANDS.get(subject, []):
            if letters.startswith(prefix) and (len(letters) == len(prefix) or letters[len(prefix)].islower()
                                               or prefix in ("TWS", "TWM", "SIC")):
                return name
    head = re.split(r"\s*[:\-–]\s*", topic_name or "", maxsplit=1)[0].strip().lower()
    for name in ORDER.get(subject, []):
        if head and (head == name.lower() or head.startswith(name.lower().split(" and ")[0])):
            return name
    return "Other"


def chapter_name(strand: str, topic_name: str) -> str:
    """'Biology: Structure and function' -> 'Structure and function' (the strand is shown already)."""
    t = (topic_name or "").strip()
    m = re.match(rf"^{re.escape(strand)}\s*[:\-–]\s*(.+)$", t, re.I)
    return m.group(1).strip() if m else t


def bucket(o: dict) -> str:
    if o.get("mastery_stage") == "confirmed":
        return "mastered"
    if o.get("mastery_stage") == "provisional":
        return "provisional"
    st = o.get("status") or "not_started"
    if st == "not_started":
        return "not_started"
    if st == "needs_review":
        return "review"
    return "learning"


def level(counts: dict[str, int]) -> tuple[int, str]:
    """(score 0-100, word) for a group of objectives."""
    total = sum(counts.get(b, 0) for b in BUCKETS)
    if not total:
        return 0, "No objectives"
    score = round(100 * sum(WEIGHT[b] * counts.get(b, 0) for b in BUCKETS) / total)
    if counts.get("not_started", 0) == total:
        return 0, "Not started"
    word = ("Getting started" if score < 25 else "Developing" if score < 50 else "Secure" if score < 85
            else "Mastered")
    return score, word


@dataclass
class Group:
    name: str
    counts: dict[str, int] = field(default_factory=lambda: {b: 0 for b in BUCKETS})
    due: int = 0                     # retention checks due
    suggested: int = 0               # objectives among the top recommendations
    objectives: list[dict] = field(default_factory=list)

    @property
    def total(self) -> int:
        return sum(self.counts.values())

    @property
    def started(self) -> int:
        return self.total - self.counts["not_started"]

    @property
    def coverage(self) -> int:
        return round(100 * self.started / self.total) if self.total else 0

    @property
    def level(self) -> tuple[int, str]:
        return level(self.counts)

    def add(self, o: dict) -> None:
        self.counts[bucket(o)] += 1
        self.due += 1 if o.get("retention_status") == "due" else 0
        self.suggested += 1 if o.get("suggested") else 0
        self.objectives.append(o)


@dataclass
class Chapter(Group):
    topic_id: int = 0


@dataclass
class Strand(Group):
    chapters: list[Chapter] = field(default_factory=list)


def suggested_type(o: dict) -> str:
    """A sensible session type for an objective that is not among the recommendations."""
    if o.get("retention_status") == "due":
        return "retrieval"
    b = bucket(o)
    return {"not_started": "tutoring", "learning": "practice", "review": "diagnosis",
            "provisional": "reassessment", "mastered": "retrieval"}[b]


def overview(db: Database, subject: str, top: int = 6) -> list[Strand]:
    """Strands -> chapters -> objectives for one subject, each with progress counts. Every objective carries
    'strand', 'chapter', 'rec' (its recommendation, if any), 'suggested' (among the top ones) and
    'session_type' (from its recommendation, else a sensible default)."""
    los = curriculum.objectives(db, subject)
    recs = pathway.recommend(db, subject, limit=max(top, len(los)))
    by_lo: dict[int, dict] = {}
    for i, r in enumerate(recs):
        if r["lo_id"] not in by_lo:
            by_lo[r["lo_id"]] = {**r, "rank": i}
    strands: dict[str, Strand] = {}
    chapters: dict[tuple[str, int], Chapter] = {}
    for o in los:
        sname = strand_of(subject, o["lo_code"], o.get("topic_name") or "")
        rec = by_lo.get(o["lo_id"])
        o = {**o, "strand": sname, "chapter": chapter_name(sname, o.get("topic_name") or ""), "rec": rec,
             "suggested": bool(rec and rec["rank"] < top)}
        o["session_type"] = rec["session_type"] if rec else suggested_type(o)
        st = strands.setdefault(sname, Strand(sname))
        st.add(o)
        key = (sname, o["topic_id"])
        if key not in chapters:
            chapters[key] = Chapter(o["chapter"] or "Other", topic_id=o["topic_id"])
            st.chapters.append(chapters[key])
        chapters[key].add(o)
    order = ORDER.get(subject, [])
    return sorted(strands.values(), key=lambda s: (order.index(s.name) if s.name in order else len(order), s.name))
