"""CamJr Studio only: the lesson-content export for "Publish to server" (0.18.0).

Drive stays the master: this reads the Studio's own repository and curriculum and makes, per objective, a small
JSON file the credits server builds the tutor's brief from (server/src/brief.js). Same selection and order as the
copy-paste prompt of earlier releases (sessions.gather_prompt_inputs), so nothing a learner gets gets worse:

  per objective  wording, plain words, source, strand, 2 objectives before and after, verified prerequisites,
                 example questions (<= 8) with EVERY mark-scheme row and their figure descriptions,
                 textbook/workbook scope (<= 6), other excerpts.

Never exported: original files, page texts, chunks, fingerprints, rules, decisions, notes, student records, file paths.
Item keys ARE exported (the tutor's report names the examples it modelled a question on).
"""
from __future__ import annotations

from app.config import Settings
from app.core import curriculum, repository, scoring
from app.core.sessions import BOOK_TYPES, MAX_SCOPE, _strand_position
from app.db.connection import Database

MAX_EXAMPLES = 8            # the server uses 6, or 8 for reassessment
MAX_EXCERPTS = 10
MAX_ENG_PASSAGES = 2


def _text(v) -> str:
    return (v or "").strip() if isinstance(v, str) else ""


def export_objective(db: Database, settings: Settings, o: dict) -> dict:
    """One objective (a row of curriculum.objectives) as the server stores it."""
    code = o["lo_code"]
    subject = o.get("subject_code") or scoring.lo_subject(db, o["lo_id"])
    pos = _strand_position(db, o)
    prereqs = []
    for p in repository.prerequisites_for(db, code, verified_only=True):
        po = curriculum.objective(db, lo_code=p["prerequisite_lo_code"])
        if po:
            prereqs.append({"lo_code": po["lo_code"], "lo_text": po["lo_text"]})
    examples = []
    for q in repository.items_for_lo(db, settings, code, ("question",)):
        if len(examples) >= MAX_EXAMPLES:
            break
        rows = repository.bundle_mark_schemes(db, q)
        examples.append({
            "item_key": q["item_key"], "checked": q.get("review_status") == "verified",
            "source_title": q.get("source_title") or "", "edition": q.get("edition") or "", "page_ref": q.get("page_ref") or "",
            "question_label": q.get("question_label") or "", "subpart_label": q.get("subpart_label") or "",
            "max_marks": q.get("max_marks"), "bloom_level": q.get("bloom_level") or "",
            "body_text": q.get("body_text") or "", "answer_text": q.get("answer_text") or "",
            "mark_schemes": [m.get("body_text") or "" for m in rows if m],
            "assets": [{"kind": a.get("kind") or "", "page_ref": a.get("page_ref") or "",
                        "description": a.get("description") or "", "content": a.get("content") or ""}
                       for a in repository.item_assets_for(db, q["item_key"])],
        })
    scope, excerpts = [], []
    for e in repository.items_for_lo(db, settings, code, ("explanation", "solution", "passage", "objective_text")):
        if (e.get("source_type") or "") in BOOK_TYPES and e.get("item_type") != "passage":
            if len(scope) < MAX_SCOPE:
                scope.append({"item_key": e["item_key"], "source_title": e.get("source_title") or "",
                              "source_type": e.get("source_type") or "", "page_ref": e.get("page_ref") or "",
                              "body_text": e.get("body_text") or ""})
        elif subject != "ENG" or e.get("item_type") == "passage":
            excerpts.append({"item_key": e["item_key"], "source_key": e.get("source_key") or "",
                             "source_title": e.get("source_title") or "", "edition": e.get("edition") or "",
                             "page_ref": e.get("page_ref") or "", "checked": e.get("review_status") == "verified",
                             "item_type": e.get("item_type") or "", "body_text": e.get("body_text") or ""})
    if subject == "ENG":
        excerpts = [e for e in excerpts if e["item_type"] == "passage"][:MAX_ENG_PASSAGES]
    else:
        excerpts = excerpts[:MAX_EXCERPTS]
    return {"lo_code": code, "subject": subject, "lo_text": o["lo_text"], "plain_language": o.get("plain_language") or "",
            "source_ref": o.get("source_ref") or "", "source_page": o.get("source_page") or "",
            "topic_name": o.get("topic_name") or "", "before": pos.get("before") or [], "after": pos.get("after") or [],
            "prerequisites": prereqs, "examples": examples, "scope": scope, "excerpts": excerpts}


def build_export(db: Database, settings: Settings, progress=None) -> dict:
    """Every active objective with its lesson content, and counts for the Studio to show. Main thread (database)."""
    objs = curriculum.objectives(db)
    out, n = [], len(objs)
    for i, o in enumerate(objs, start=1):
        if progress and i % 10 == 0:
            progress(f"Reading objective {i} of {n}")
        out.append(export_objective(db, settings, o))
    counts = {
        "objectives": len(out),
        "examples": sum(len(x["examples"]) for x in out),
        "mark_scheme_rows": sum(len(e["mark_schemes"]) for x in out for e in x["examples"]),
        "scope_items": sum(len(x["scope"]) for x in out),
        "excerpts": sum(len(x["excerpts"]) for x in out),
        "without_examples": [x["lo_code"] for x in out if not x["examples"]],
        "without_scope": [x["lo_code"] for x in out if not x["scope"]],
        "questions_without_mark_scheme": sum(1 for x in out for e in x["examples"] if not e["mark_schemes"] and not e["answer_text"]),
    }
    return {"objectives": out, "counts": counts}


def short_counts(counts: dict) -> dict:
    """What the server stores about a publish (no lists of codes)."""
    return {k: v for k, v in counts.items() if isinstance(v, int)} | {
        "without_examples": len(counts.get("without_examples") or []), "without_scope": len(counts.get("without_scope") or [])}
