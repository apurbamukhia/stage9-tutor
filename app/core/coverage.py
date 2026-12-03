"""v0.16.1: what content Kagay Jr Studio has for each syllabus point (the Studio's start screen).

For every syllabus point (learning objective): which textbook, workbook / worksheet and past / sample paper
content the AI step has linked to it, whether paper questions have their mark scheme, and how much still waits
for checking. Everything is counted from the links the AI step already makes; nothing here uses AI.

Kinds of document (from the source type the AI step records):
  textbook   textbooks                     paper      past and specimen papers
  workbook   workbooks and worksheets      other      everything else (schemes of work, examiner reports...)
"""
from __future__ import annotations

from dataclasses import dataclass, field

from app.config import SUBJECTS
from app.core import curriculum, repository

KINDS = ("textbook", "workbook", "paper", "other")
KIND_NAMES = {"textbook": "Textbook", "workbook": "Workbook / worksheet", "paper": "Past / sample papers",
              "other": "Other"}


def kind_of(source_type: str | None, resource_role: str | None) -> str:
    st = (source_type or "").lower()
    if st == "textbook":
        return "textbook"
    if st in ("workbook", "worksheet"):
        return "workbook"
    if st in ("past_paper", "specimen_paper", "official_mark_scheme") or (resource_role or "") == "mark_scheme":
        return "paper"
    return "other"


@dataclass
class Link:
    item_key: str
    item_type: str
    kind: str
    source_title: str
    source_key: str | None
    page_ref: str | None
    label: str
    checked: bool                 # item and its link to the objective are both verified
    has_mark_scheme: bool = False


@dataclass
class PointCard:
    lo_code: str
    lo_text: str
    short: str
    strand: str
    links: list[Link] = field(default_factory=list)

    def count(self, kind: str) -> int:
        return sum(1 for x in self.links if x.kind == kind)

    @property
    def paper_questions(self) -> list[Link]:
        return [x for x in self.links if x.kind == "paper" and x.item_type == "question"]

    @property
    def with_mark_scheme(self) -> int:
        return sum(1 for x in self.paper_questions if x.has_mark_scheme)

    @property
    def to_check(self) -> int:
        return sum(1 for x in self.links if not x.checked)

    @property
    def gaps(self) -> list[str]:
        g = []
        if not self.count("textbook"):
            g.append("No textbook")
        if not self.count("workbook"):
            g.append("No workbook")
        if not self.paper_questions:
            g.append("No paper questions")
        elif self.with_mark_scheme < len(self.paper_questions):
            g.append(f"{len(self.paper_questions) - self.with_mark_scheme} without mark scheme")
        return g

    @property
    def state(self) -> str:
        """ready: textbook or workbook content, and paper questions that all have mark schemes;
        empty: nothing linked; thin: anything in between."""
        if not self.links:
            return "empty"
        teach = self.count("textbook") or self.count("workbook")
        papers = self.paper_questions
        if teach and papers and self.with_mark_scheme == len(papers):
            return "ready"
        return "thin"


@dataclass
class SubjectTile:
    code: str
    name: str
    points: list[PointCard]
    documents: dict[str, int]

    @property
    def total(self) -> int:
        return len(self.points)

    def n(self, state: str) -> int:
        return sum(1 for p in self.points if p.state == state)

    @property
    def covered_pct(self) -> int:
        return round(100 * (self.total - self.n("empty")) / self.total) if self.total else 0

    @property
    def to_check(self) -> int:
        return sum(p.to_check for p in self.points)


def _short(o: dict) -> str:
    t = (o.get("plain_language") or o.get("lo_text") or "").strip()
    return t if len(t) <= 80 else t[:77].rstrip() + "..."


def subject(db, code: str) -> SubjectTile:
    objs = curriculum.objectives(db, code)
    cards = {o["lo_code"]: PointCard(o["lo_code"], o["lo_text"], _short(o), o.get("topic_name") or "") for o in objs}
    if cards:
        marks = ",".join("?" * len(cards))
        rows = db.repo.execute(
            "SELECT m.lo_code, m.status AS map_status, i.item_key, i.item_type, i.review_status, i.page_ref, "
            "i.question_label, i.subpart_label, i.bundle_key, s.title, s.source_key, s.source_type, s.resource_role "
            "FROM item_mappings m JOIN content_items i ON i.item_key=m.item_key AND i.is_current=1 "
            "LEFT JOIN sources s ON s.source_id=i.source_id "
            f"WHERE m.lo_code IN ({marks}) AND m.status != 'rejected' "
            "AND i.review_status NOT IN ('rejected','retired') "
            "AND (s.source_id IS NULL OR s.lifecycle_status='active') ORDER BY s.title, i.item_id",
            list(cards)).fetchall()
        for r in rows:
            r = dict(r)
            kind = kind_of(r["source_type"], r["resource_role"])
            label = (f"Q{r['question_label']}{r['subpart_label'] or ''}" if r["question_label"]
                     else r["item_type"].replace("_", " "))
            has_ms = False
            if kind == "paper" and r["item_type"] == "question":
                has_ms = repository.bundle_mark_scheme(db, r) is not None
            cards[r["lo_code"]].links.append(Link(
                r["item_key"], r["item_type"], kind, r["title"] or "Repository", r["source_key"], r["page_ref"], label,
                r["review_status"] == "verified" and r["map_status"] == "verified", has_ms))
    docs = {k: 0 for k in KINDS}
    for r in db.repo.execute("SELECT source_type, resource_role, COUNT(*) FROM sources WHERE subject_code=? "
                             "AND lifecycle_status='active' GROUP BY source_type, resource_role", (code,)):
        docs[kind_of(r[0], r[1])] += r[2]
    name = next((n for c, n, _ in SUBJECTS if c == code), code)
    return SubjectTile(code, name, list(cards.values()), docs)


def overview(db) -> list[SubjectTile]:
    return [subject(db, code) for code, _, _ in SUBJECTS]
