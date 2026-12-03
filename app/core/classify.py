"""AI classification and extraction (v0.14.0 pilot; decisions of 29 Nov 2026, points 2, 5, 7, 8).

The AI reads a source part by part (text plus the original pages as a PDF, through the copy-paste queue) and
answers with one JSON object: what the document is, what each stored item really is, missing items, Bloom
levels with Cambridge objectives, and diagrams / tables / equations. Nothing is applied straight away:

  prompt(...)       the task for one part, listing the items already stored for those pages
  plan(...)         checks the answer strictly and turns it into a list of proposed changes, each with a reason
  apply(...)        applies only the changes the person ticked: corrections and re-classifications become new
                    revisions of the same item (permanent ID, history kept), nothing is ever deleted, and every
                    change is written to the change log
  link_pair(...)    links mark-scheme entries (and examiner guidance) to the questions of the matching paper
"""
from __future__ import annotations

import json
import re
import secrets
from dataclasses import dataclass, field

from app.config import SUBJECT_NAMES
from app.core import repository
from app.core.repository import BLOOM_LEVELS, ORIGINS, RepositoryError
from app.db.connection import Database, now_iso

TASK = "classify_v1"
RUN_PREFIX = "classify:v1:"
DOC_TYPES = {
    "question_paper": ("question", "past_paper"),
    "mark_scheme": ("mark_scheme", "official_mark_scheme"),
    "examiner_report": ("teaching_material", "other"),
    "textbook": ("teaching_material", "textbook"),
    "workbook": ("question", "workbook"),        # v0.16.1: kept apart from worksheets (Studio overview)
    "worksheet": ("question", "worksheet"),
    "scheme_of_work": ("teaching_material", "scheme_of_work"),
    "framework": ("curriculum", "official_framework"),
    "other": ("other", "other"),
}
ITEM_TYPES = {"question": "question", "mark_scheme": "mark_scheme", "examiner_guidance": "explanation",
              "explanation": "explanation", "solution": "solution"}
# v0.15.1: what chat AIs sometimes write instead of the asked-for names
TYPE_ALIASES = {"question_part": "question", "sub_question": "question", "subquestion": "question", "part": "question",
                "multiple_choice": "question", "mcq": "question", "short_answer": "question", "structured": "question",
                "item": "question", "task": "question", "exercise": "question",
                "answer": "mark_scheme", "markscheme": "mark_scheme", "mark scheme": "mark_scheme",
                "marking_point": "mark_scheme", "ms": "mark_scheme", "answer_key": "mark_scheme",
                "guidance": "examiner_guidance", "examiner_comment": "examiner_guidance", "examiner_note": "examiner_guidance",
                "examiner guidance": "examiner_guidance", "worked_solution": "solution", "working": "solution"}
FIELD_ALIASES = {
    "item_type": ("item_type", "type", "kind", "item_kind", "category", "itemType"),
    "body_text": ("body_text", "text", "wording", "question_text", "body", "content", "stem", "prompt",
                  "bodyText", "exact_text", "statement"),
    "answer_text": ("answer_text", "answer", "correct_answer", "answerText", "solution_text"),
    "question_label": ("question_label", "question_number", "number", "label", "q", "question_no", "questionLabel",
                       "question"),
    "subpart_label": ("subpart_label", "subpart", "sub_part", "part_label", "subpartLabel"),
    "max_marks": ("max_marks", "marks", "mark", "maxMarks", "total_marks"),
    "page_ref": ("page_ref", "page", "page_number", "pageRef"),
    "part_marks": ("part_marks", "partial_marks", "method_marks", "partMarks", "part_mark"),
    "guidance": ("guidance", "examiner_guidance", "marking_guidance", "notes", "comments", "accept"),
    "item": ("item", "item_key", "ref", "item_ref", "for", "item_id", "key"),
    "item_key": ("item_key", "key", "id", "item"),
    "lo_code": ("lo_code", "code", "objective", "objective_code", "lo"),
    "bloom_level": ("bloom_level", "bloom", "blooms", "bloom_taxonomy"),
    "kind": ("kind", "type", "asset_type"),
}


def _alias(d: dict, field: str, skip: tuple = ()):
    """The value of field, also under the names AIs use instead. A dict/list value (not text) is ignored."""
    for name in FIELD_ALIASES.get(field, (field,)):
        if name in skip or name not in d:
            continue
        v = d[name]
        if isinstance(v, (dict, list)):
            continue
        if v is not None and v != "":
            return v
    return None


def _item_type(v) -> str | None:
    t = str(v or "").strip().lower().replace("-", "_")
    t = TYPE_ALIASES.get(t, TYPE_ALIASES.get(t.replace("_", " "), t))
    return t if t in ITEM_TYPES else None
SESSIONS = {"february": "02", "march": "03", "april": "04", "may": "05", "june": "06", "october": "10",
            "november": "11"}
REVISABLE = ("item_type", "question_label", "subpart_label", "max_marks", "page_ref", "body_text", "answer_text")
ASSET_KINDS = ("diagram", "graph", "table", "equation", "image")

EXAMPLE = {
    "document": {"subject": "MATH|ENG|SCI", "document_type": "|".join(DOC_TYPES), "origin": "|".join(ORIGINS),
                 "series": "May 2024", "paper": "1", "confidence": "high|medium|low"},
    "existing": [{"item_key": "<key from the list>", "action": "keep|revise|not_an_item",
                  "item_type": "question|mark_scheme|examiner_guidance|solution", "question_label": "3",
                  "subpart_label": "b", "max_marks": 2, "page_ref": "4",
                  "body_text": "<exact corrected wording, or null to leave it>",
                  "answer_text": "<exact answer, or null>", "reason": "<why this change>",
                  "confidence": "high|medium|low"}],
    "new_items": [{"ref": "N1", "item_type": "question|mark_scheme|examiner_guidance|solution",
                   "question_label": "5", "subpart_label": None, "page_ref": "6", "max_marks": 1,
                   "body_text": "<exact wording as printed>", "answer_text": None, "confidence": "high"}],
    "mappings": [{"item": "<item_key or ref>", "lo_code": "<code from the list>",
                  "bloom_level": "|".join(BLOOM_LEVELS), "rationale": "<why>", "confidence": "high|medium|low"}],
    "assets": [{"item": "<item_key or ref>", "kind": "|".join(ASSET_KINDS), "page_ref": "4",
                "description": "<what it shows>", "content": "<LaTeX for equations, a Markdown table for tables, "
                                                            "else null>", "content_format": "latex|markdown|text"}],
}


# ------------------------------------------------------------------ the task
def _has_words(text: str | None) -> bool:
    return bool(re.search(r"[A-Za-z]{2}", text or ""))


def source_text(db: Database, source_id: int, page_from: int, page_to: int, max_chars: int = 35000) -> str:
    """v0.15.3: the pages' text for the AI. A page with no text of its own (a scan) uses what Windows read from it
    (Library > Knowledge reads scans); such pages are marked, so the AI checks them against the attached PDF."""
    passages = db.repo.execute(
        "SELECT page_ref, body_text FROM content_items WHERE source_id=? AND item_type='passage' AND is_current=1 "
        "ORDER BY item_id", (source_id,)).fetchall()
    rev = db.repo.execute("SELECT revision_id FROM source_revisions WHERE source_id=? AND is_current=1",
                          (source_id,)).fetchone()
    ocr = {}
    if rev:
        try:
            ocr = {r["page_no"]: r["text"] for r in db.repo.execute(
                "SELECT page_no, text FROM page_texts WHERE revision_id=? AND method='ocr' AND chars > 0", (rev[0],))}
        except Exception:  # noqa: BLE001 - older database without page_texts
            ocr = {}
    chosen = []
    pages = [(i, p["page_ref"], p["body_text"]) for i, p in enumerate(passages, start=1)] or \
        [(n, str(n), "") for n in sorted(ocr)]
    for i, ref, body in pages:
        if i < page_from or i > page_to:
            continue
        if _has_words(body):
            chosen.append(f"--- page/section {ref} ---\n{body}")
        elif _has_words(ocr.get(i)):
            chosen.append(f"--- page {ref} (read from a scan - check it against the attached PDF) ---\n{ocr[i]}")
        else:
            chosen.append(f"--- page {ref} (no text could be read - use the attached PDF) ---")
    return "\n".join(chosen)[:max_chars]


def _items_for(db: Database, source_id: int, page_from: int, page_to: int, first: bool) -> list[dict]:
    rows = db.repo.execute(
        "SELECT item_key, item_type, question_label, subpart_label, max_marks, page_ref, body_text, answer_text "
        "FROM content_items WHERE source_id=? AND is_current=1 AND item_type != 'passage' "
        "AND review_status NOT IN ('rejected','retired') ORDER BY item_id", (source_id,)).fetchall()
    out = []
    for r in rows:
        try:
            page = int(str(r["page_ref"]).split("-")[0])
        except (TypeError, ValueError):
            page = None
        if (page is None and first) or (page is not None and page_from <= page <= page_to):
            out.append(dict(r))
    return out


def prompt(db: Database, source_id: int, page_from: int, page_to: int, objective_codes: list[tuple[str, str]],
           part_label: str = "") -> str:
    src = db.repo.execute("SELECT * FROM sources WHERE source_id=?", (source_id,)).fetchone()
    pages_text = source_text(db, source_id, page_from, page_to)
    items = _items_for(db, source_id, page_from, page_to, first=page_from == 1)
    listed = "\n".join(
        f"- {i['item_key']} | {i['item_type']} | Q{i['question_label'] or '?'}{i['subpart_label'] or ''} | "
        f"marks {i['max_marks'] if i['max_marks'] is not None else '?'} | page {i['page_ref'] or '?'} | "
        f"{(i['body_text'] or '').strip()[:300]!r}" + (f" | answer {(i['answer_text'] or '')[:150]!r}"
                                                       if i['answer_text'] else "")
        for i in items) or "(none stored for these pages yet)"
    codes = "\n".join(f"{c}: {t}" for c, t in objective_codes) or "(no objectives loaded)"
    subject = SUBJECT_NAMES.get(src["subject_code"] or "", src["subject_code"] or "unknown subject")
    return f"""You are checking and completing a question bank for Cambridge Lower Secondary Checkpoint Stage 9
(Maths 0862, English 0861, Science 0893). Task id: {TASK}.

DOCUMENT
Title: {src['title']}  |  currently filed as: {subject}, {src['source_type']}
{('Part: ' + part_label) if part_label else ''}

WHAT TO DO
1. "document": say what this document is (subject, document_type, origin = official Cambridge / school / AI-generated,
   series such as "May 2024", paper number).
2. "existing": for EVERY item listed under STORED ITEMS, say "keep", "revise" (give only the fields that must change,
   with a reason) or "not_an_item".
   - Mark schemes often print the QUESTION WORDING next to each answer. That wording is a question of the paper and
     is valuable: keep it as item_type question (revise it to question if it was stored as something else). Never
     use not_an_item for question wording.
   - An ANSWER or marking point stored as a question is revised to item_type mark_scheme.
   - Use not_an_item only for page headings, copyright lines, instructions to candidates and blank fragments.
3. "new_items": anything on these pages that is missing from STORED ITEMS. Examiner guidance only when it belongs
   to a specific question (give its question_label); leave out general instructions to examiners or markers.
4. "mappings": for every QUESTION (not for mark-scheme entries), the best objective code(s) from the list and the
   Bloom level (remember, understand, apply, analyse, evaluate, create).
5. "assets": diagrams, graphs, tables and equations, attached to the item they belong to. Tables as a Markdown
   table, equations as LaTeX, pictures described in words.

STRICT RULES
- Use EXACTLY the field names shown under OUTPUT SHAPE (item_type, body_text, question_label, ...).
- For a mark-scheme entry, body_text is what the row says to award - the answer with its part marks and
  guidance (e.g. "Answer: (x =) 10, (y =) 4. Part marks: Award 1 mark for x = 10 or y = 4 ... Guidance: ...");
  put the answer alone in answer_text too. Answers drawn as ticks, graphs, number lines or diagrams: describe
  them in words in body_text and add an asset for them.
- Copy wording exactly as printed. Never reword, complete or invent questions, answers, marks, pages or codes;
  use null when unknown.
- Only objective codes from the list. Only item_keys from STORED ITEMS.
- If the text depends on something you cannot see, use the attached PDF; if still unclear, say so in "reason".
- Give every entry and objective link a "confidence": high = certain it is exactly right, medium = very likely
  right, low = unsure (garbled text, unclear picture, guessed objective). High and medium are accepted without a
  person checking them, so use low whenever you are not sure.
- Return ONE JSON object only, no commentary.

OBJECTIVE CODES
{codes}

STORED ITEMS (item_key | type | question | marks | page | text)
{listed}

OUTPUT SHAPE
{json.dumps(EXAMPLE, indent=1)}

SOURCE TEXT
{pages_text}"""


# ------------------------------------------------------------------ the plan
@dataclass
class Change:
    kind: str                     # document | revise | retire | new | mapping | asset
    ref: str                      # item_key, new ref, or source key
    summary: str
    reason: str = ""
    data: dict = field(default_factory=dict)
    selected: bool = True


@dataclass
class Plan:
    source_id: int
    part: tuple[int, int]
    changes: list[Change] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    kept: int = 0

    def counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for c in self.changes:
            out[c.kind] = out.get(c.kind, 0) + 1
        return out


def _series(text: str | None) -> tuple[int | None, str | None]:
    if not text:
        return None, None
    year = re.search(r"(20\d\d)", text)
    month = next((m for name, m in SESSIONS.items() if name in text.lower()), None)
    y = int(year.group(1)) if year else None
    return y, (f"{y}-{month}" if y and month else None)


def _confidence(d: dict, default: str = "medium") -> str:
    c = str(d.get("confidence") or "").strip().lower()
    return c if c in ("high", "medium", "low") else default


def _clean(v):
    if isinstance(v, str):
        v = v.strip()
        return v or None
    return v


def plan(db: Database, source_id: int, part: tuple[int, int], answer: str, valid_codes: set[str]) -> Plan:
    if "SOURCE TEXT" in answer and TASK in answer:
        raise RepositoryError("That is the prompt, not the AI's answer. Copy the AI's reply instead.")
    data = repository._parse_json_blob(answer)
    if not any(k in data for k in ("document", "existing", "new_items", "mappings", "assets")):
        raise RepositoryError("This answer is not for the classification task (no document/existing/new_items).")
    src = db.repo.execute("SELECT * FROM sources WHERE source_id=?", (source_id,)).fetchone()
    pl = Plan(source_id, part)
    current = {r["item_key"]: dict(r) for r in db.repo.execute(
        "SELECT * FROM content_items WHERE source_id=? AND is_current=1 AND item_type != 'passage'", (source_id,))}

    # what the document is
    doc = data.get("document") or {}
    if isinstance(doc, dict) and doc:
        new = {}
        subj = str(doc.get("subject") or "").upper()
        if subj in SUBJECT_NAMES and subj != src["subject_code"]:
            new["subject_code"] = subj
        dt = str(doc.get("document_type") or "").lower()
        origin = str(doc.get("origin") or "").lower()
        origin = origin if origin in ORIGINS else None
        if dt in DOC_TYPES:
            role, stype = DOC_TYPES[dt]
            if dt == "mark_scheme" and origin not in (None, "official"):
                stype = "other"
            if role != src["resource_role"]:
                new["resource_role"] = role
            if stype != src["source_type"]:
                new["source_type"] = stype
        elif dt:
            pl.problems.append(f"Unknown document type '{dt}' - left as it is.")
        if origin and origin != (src["origin"] or "unknown"):
            new["origin"] = origin
        year, pub = _series(doc.get("series"))
        if year and year != src["year"]:
            new["year"] = year
        if pub and pub != src["publication_date"]:
            new["publication_date"] = pub
        paper = _clean(str(doc.get("paper"))) if doc.get("paper") is not None else None
        if paper and paper != src["paper"]:
            new["paper"] = paper
        if new:
            before = {k: src[k] for k in new}
            pl.changes.append(Change("document", src["source_key"],
                                     "Document: " + ", ".join(f"{k.replace('_', ' ')} {before[k] or '-'} -> {v}"
                                                               for k, v in new.items()),
                                     f"AI classification ({doc.get('confidence') or 'confidence not given'})",
                                     {"new": new, "before": before}))

    # what each stored item really is
    for e in data.get("existing") or []:
        if not isinstance(e, dict):
            continue
        key = str(_alias(e, "item_key") or "")
        if key not in current:
            pl.problems.append(f"{key or 'An entry'} is not an item of this document - ignored.")
            continue
        cur = current[key]
        action = str(e.get("action") or "keep").lower()
        reason = _clean(e.get("reason")) or "AI classification"
        if action == "not_an_item":
            # v0.14.2: unticked unless the person agrees - stored items are valuable (29 Nov, point 1)
            pl.changes.append(Change("retire", key, f"{key}: not a question or mark-scheme entry - set aside "
                                     f"(kept, can be brought back): {(cur['body_text'] or '')[:80]!r}", reason,
                                     {"before": cur["body_text"]}, selected=False))
            continue
        if action not in ("keep", "revise"):
            pl.problems.append(f"{key}: unknown action '{action}' - ignored.")
            continue
        diff = {}
        for f in REVISABLE:
            raw = _alias(e, f, skip=("item", "key", "id")) if f != "item_type" else _alias(e, f)
            if raw is None:
                continue
            v = _clean(raw)
            if f == "item_type":
                v = ITEM_TYPES.get(_item_type(v) or "")
                if not v:
                    pl.problems.append(f"{key}: unknown item type '{raw}' - ignored.")
                    continue
            if f == "max_marks":
                try:
                    v = float(v)
                except (TypeError, ValueError):
                    continue
            if v is not None and f in ("question_label", "subpart_label", "page_ref"):
                v = str(v)
            if v is not None and v != cur[f]:
                diff[f] = v
        if not diff:
            pl.kept += 1
            continue
        parts = []
        if "item_type" in diff:
            parts.append(f"{cur['item_type']} -> {diff['item_type']}")
        if "body_text" in diff:
            parts.append("wording corrected")
        parts += [f"{f.replace('_', ' ')} {cur[f] if cur[f] is not None else '-'} -> {diff[f]}"
                  for f in diff if f not in ("item_type", "body_text", "answer_text")]
        if "answer_text" in diff:
            parts.append("answer " + ("added" if not cur["answer_text"] else "corrected"))
        conf = _confidence(e)
        pl.changes.append(Change("revise", key, f"{key}: " + "; ".join(parts) + ("  [low confidence]" if conf == "low" else ""),
                                 reason, {"fields": diff, "before": {f: cur[f] for f in diff}, "confidence": conf}))

    # missing items
    refs: dict[str, str] = {}
    seen = {(c["item_type"], c["question_label"], c["subpart_label"], repository._norm(c["body_text"] or ""))
            for c in current.values()}
    for i, n in enumerate(data.get("new_items") or [], start=1):
        if not isinstance(n, dict):
            continue
        ref = str(n.get("ref") or n.get("id") or f"N{i}")
        raw_type = _alias(n, "item_type")
        named = _item_type(raw_type)
        itype = ITEM_TYPES.get(named or "")
        body = _clean(_alias(n, "body_text"))
        if not isinstance(body, str):
            body = str(body) if body is not None else None
        if itype == "mark_scheme" and not body:
            # v0.15.1: a mark-scheme row has no question wording - its answer, part marks and guidance ARE its text
            # (Cambridge tables: Question | Answer | Marks | Part marks | Guidance).
            rows = [(label, _clean(str(v)) if v is not None else None) for label, v in (
                ("Answer", _alias(n, "answer_text")), ("Part marks", _alias(n, "part_marks")),
                ("Guidance", _alias(n, "guidance")))]
            body = "\n".join(f"{label}: {v}" for label, v in rows if v) or None
        if not itype or not body or repository._is_placeholder(body):
            why = ("no wording" if not body else "only the prompt's example text" if itype else
                   f"type '{raw_type}' is not one the app knows" if raw_type else "no type")
            pl.problems.append(f"New item {ref}: {why} (fields received: {', '.join(sorted(n)) or 'none'}) - left out.")
            continue
        n = {**n, "item_type": named, "question_label": _alias(n, "question_label"),
             "subpart_label": _alias(n, "subpart_label"), "page_ref": _alias(n, "page_ref"),
             "max_marks": _alias(n, "max_marks"), "answer_text": _alias(n, "answer_text")}
        if isinstance(n["max_marks"], str):
            try:
                n["max_marks"] = float(n["max_marks"].strip("[] marks"))
            except ValueError:
                n["max_marks"] = None
        if named == "examiner_guidance" and n.get("question_label") in (None, ""):
            pl.problems.append(f"General instructions to examiners ({body[:50]!r}...) are not for a particular "
                               "question - left out.")
            continue
        sig = (itype, _clean(str(n["question_label"])) if n.get("question_label") is not None else None,
               _clean(str(n["subpart_label"])) if n.get("subpart_label") is not None else None, repository._norm(body))
        if sig in seen:
            continue
        seen.add(sig)
        refs[ref] = ref
        kind = "examiner guidance" if (n.get("item_type") or "") == "examiner_guidance" else itype.replace("_", " ")
        pl.changes.append(Change("new", ref, f"New {kind} Q{sig[1] or '?'}{sig[2] or ''}: {body[:90]!r}",
                                 "Missing from the stored items", {
                                     "item_type": itype, "guidance": (n.get("item_type") or "") == "examiner_guidance",
                                     "question_label": sig[1], "subpart_label": sig[2],
                                     "page_ref": str(n["page_ref"]) if n.get("page_ref") is not None else None,
                                     "max_marks": n.get("max_marks") if isinstance(n.get("max_marks"), (int, float)) else None,
                                     "body_text": body, "answer_text": _clean(n.get("answer_text")),
                                     "confidence": n.get("confidence") if n.get("confidence") in ("high", "medium", "low")
                                     else "medium"}))

    # objectives and Bloom
    have = {(r["item_key"], r["lo_code"]) for r in db.repo.execute(
        "SELECT item_key, lo_code FROM item_mappings WHERE status != 'rejected'")}
    for m in data.get("mappings") or []:
        if not isinstance(m, dict):
            continue
        it, code = str(_alias(m, "item") or ""), str(_alias(m, "lo_code") or "")
        bloom = str(_alias(m, "bloom_level") or "").lower()
        if it not in current and it not in refs:
            pl.problems.append(f"Objective link for unknown item {it or '?'} - left out.")
            continue
        if code not in valid_codes:
            pl.problems.append(f"Unknown objective code {code or '?'} - left out.")
            continue
        if bloom not in BLOOM_LEVELS:
            bloom = None
        if (it, code) in have:
            continue
        have.add((it, code))
        conf = _confidence(m)
        pl.changes.append(Change("mapping", it, f"{it} -> objective {code}" + (f" ({bloom})" if bloom else "")
                                 + ("  [low confidence]" if conf == "low" else ""),
                                 _clean(m.get("rationale")) or "AI classification",
                                 {"lo_code": code, "bloom_level": bloom, "confidence": conf}))

    # diagrams, graphs, tables, equations
    for a in data.get("assets") or []:
        if not isinstance(a, dict):
            continue
        it, kind = str(_alias(a, "item") or ""), str(_alias(a, "kind") or "").lower()
        if kind not in ASSET_KINDS:
            pl.problems.append(f"A {kind or 'picture'} for {it or '?'}: unknown kind - left out.")
            continue
        if it not in current and it not in refs:
            pl.problems.append(f"A {kind} for {it or '?'} could not be placed: "
                               + ("that item was left out above." if it.startswith("N") else "no such item.")
                               + " - left out.")
            continue
        fmt = str(a.get("content_format") or "").lower() or None
        fmt = fmt if fmt in ("latex", "markdown", "text") else ("text" if a.get("content") else None)
        pl.changes.append(Change("asset", it, f"{kind.capitalize()} for {it}: {(_clean(a.get('description')) or '')[:80]}",
                                 "Taken from the page", {
                                     "kind": kind, "page_ref": str(a["page_ref"]) if a.get("page_ref") is not None else None,
                                     "description": _clean(a.get("description")), "content": _clean(a.get("content")),
                                     "content_format": fmt}))
    return pl


# ------------------------------------------------------------------ applying what was ticked
def _new_key(prefix: str) -> str:
    return f"{prefix}-{secrets.token_hex(4).upper()}"


def revise_item(db: Database, item_key: str, fields: dict, reason: str, by: str = "ai",
                status: str | None = None, confidence: str | None = None) -> int:
    """A new revision of the item with the same permanent key; the old revision stays in the history.
    Call inside a transaction."""
    cur = db.repo.execute("SELECT * FROM content_items WHERE item_key=? AND is_current=1", (item_key,)).fetchone()
    if not cur:
        raise RepositoryError(f"Item {item_key} not found.")
    new = dict(cur)
    for f, v in fields.items():
        if f in REVISABLE:
            new[f] = v
    ts = now_iso()
    db.repo.execute("UPDATE content_items SET is_current=0, updated_at=? WHERE item_id=?", (ts, cur["item_id"]))
    cols = [c for c in new if c not in ("item_id",)]
    if confidence:
        new["extraction_confidence"] = confidence
    new.update({"revision_no": cur["revision_no"] + 1, "is_current": 1, "previous_item_id": cur["item_id"],
                "review_status": status or ("unverified" if by == "ai" else cur["review_status"]),
                "correction_reason": reason, "created_at": ts, "updated_at": ts})
    return db.repo.execute(f"INSERT INTO content_items({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                           [new[c] for c in cols]).lastrowid


def apply(db: Database, pl: Plan, confirmed_by: str = "", auto: bool = True) -> dict:
    """Apply the ticked changes in one transaction. Returns counts.
    v0.15.5 auto: what the AI rated high or medium confidence is accepted automatically; low waits in Verify."""
    chosen = [c for c in pl.changes if c.selected]
    src = db.repo.execute("SELECT * FROM sources WHERE source_id=?", (pl.source_id,)).fetchone()
    rev = db.repo.execute("SELECT revision_id FROM source_revisions WHERE source_id=? AND is_current=1",
                          (pl.source_id,)).fetchone()
    counts = {k: 0 for k in ("document", "revise", "retire", "new", "mapping", "asset")}
    keys: dict[str, str] = {}
    touched: set[str] = set()
    new_maps: list[int] = []
    ts = now_iso()
    with db.tx(db.repo):
        for c in chosen:
            if c.kind == "document":
                new = c.data["new"]
                db.repo.execute(f"UPDATE sources SET {', '.join(k + '=?' for k in new)}, updated_at=? WHERE source_id=?",
                                list(new.values()) + [ts, pl.source_id])
                repository.log_change(db, "classify_document", "source", src["source_key"], c.reason, confirmed_by,
                                      details={"before": c.data["before"], "after": new})
            elif c.kind in ("revise", "retire"):
                fields = c.data.get("fields", {})
                revise_item(db, c.ref, fields, c.reason, status="retired" if c.kind == "retire" else None,
                            confidence=c.data.get("confidence") if c.kind == "revise" else None)
                touched.add(c.ref)
                repository.log_change(db, "ai_" + c.kind, "item", c.ref, c.reason, confirmed_by,
                                      details={"fields": fields})
            elif c.kind == "new":
                d = c.data
                key = _new_key({"question": "QST", "mark_scheme": "MSK"}.get(d["item_type"], "ITM"))
                db.repo.execute(
                    "INSERT INTO content_items(item_key, source_id, revision_id, item_type, subject_code, question_label, "
                    "subpart_label, page_ref, body_text, answer_text, max_marks, provenance, extraction_confidence, "
                    "review_status, teaching_notes, created_at, updated_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,'ai_proposed',?,'unverified',?,?,?)",
                    (key, pl.source_id, rev[0] if rev else None, d["item_type"], src["subject_code"],
                     d["question_label"], d["subpart_label"], d["page_ref"], d["body_text"], d["answer_text"],
                     d["max_marks"], d["confidence"], "examiner guidance" if d.get("guidance") else None, ts, ts))
                keys[c.ref] = key
                touched.add(key)
            else:
                continue                     # objective links and assets come next, once new items have keys
            counts[c.kind] += 1
        for c in chosen:
            key = keys.get(c.ref, c.ref)
            if c.kind == "mapping":
                new_maps.append(db.repo.execute(
                    "INSERT INTO item_mappings(item_key, lo_code, bloom_level, rationale, confidence, status, "
                    "proposed_by, created_at) VALUES (?,?,?,?,?,'proposed','ai',?)",
                    (key, c.data["lo_code"], c.data["bloom_level"], c.reason, c.data.get("confidence", "medium"),
                     ts)).lastrowid)
                counts["mapping"] += 1
            elif c.kind == "asset":
                d = c.data
                db.repo.execute("INSERT INTO item_assets(asset_key, item_key, source_id, revision_id, kind, page_ref, content, "
                                "content_format, description, provenance, created_at) VALUES (?,?,?,?,?,?,?,?,?,'ai_proposed',?)",
                                (_new_key("AST"), key, pl.source_id, rev[0] if rev else None, d["kind"], d["page_ref"],
                                 d["content"], d["content_format"], d["description"], ts))
                counts["asset"] += 1
        db.repo.execute("INSERT INTO import_runs(revision_id, kind, started_at, finished_at, status, items_created, "
                        "extractor_version) VALUES (?,?,?,?,?,?,?)",
                        (rev[0] if rev else None, "ai_classify", ts, ts, "complete", counts["new"],
                         f"{RUN_PREFIX}p{pl.part[0]}-{pl.part[1]}"))
    counts["links"] = link_pair(db, pl.source_id)
    counts["auto_items"] = counts["auto_mappings"] = 0
    if auto:
        acc = repository.auto_accept(db, item_keys=touched, mapping_ids=new_maps)
        counts["auto_items"], counts["auto_mappings"] = acc["items"], acc["mappings"]
    counts["needs_you"] = len(touched) - counts["auto_items"] + len(new_maps) - counts["auto_mappings"]
    return counts


def done_parts(db: Database, source_id: int) -> set[tuple[int, int]]:
    out = set()
    for r in db.repo.execute(
            "SELECT ir.extractor_version FROM import_runs ir JOIN source_revisions sr ON sr.revision_id=ir.revision_id "
            "WHERE sr.source_id=? AND sr.is_current=1 AND ir.kind='ai_classify'", (source_id,)):
        m = re.fullmatch(r"classify:v1:p(\d+)-(\d+)", r[0] or "")
        if m:
            out.add((int(m.group(1)), int(m.group(2))))
    return out


# ------------------------------------------------------------------ linking a paper with its mark scheme
def partner(db: Database, source_id: int) -> int | None:
    """The matching question paper / mark scheme: same subject, series and paper, the other role."""
    s = db.repo.execute("SELECT * FROM sources WHERE source_id=?", (source_id,)).fetchone()
    if not s or not s["publication_date"] or not s["paper"] or s["resource_role"] not in ("question", "mark_scheme"):
        return None
    other = "mark_scheme" if s["resource_role"] == "question" else "question"
    r = db.repo.execute("SELECT source_id FROM sources WHERE source_id != ? AND subject_code IS ? AND publication_date=? "
                        "AND paper=? AND resource_role=? AND lifecycle_status='active' ORDER BY source_id LIMIT 1",
                        (source_id, s["subject_code"], s["publication_date"], s["paper"], other)).fetchone()
    return r[0] if r else None


def link_pair(db: Database, source_id: int) -> int:
    """Propose links from questions to the mark-scheme entries and examiner guidance with the same question
    number (and part) - within the document and with its partner document. Returns links added."""
    other = partner(db, source_id)
    ids = [source_id] + ([other] if other else [])
    q = ",".join("?" * len(ids))
    rows = db.repo.execute(
        f"SELECT item_key, item_type, question_label, subpart_label, teaching_notes FROM content_items "
        f"WHERE source_id IN ({q}) AND is_current=1 AND review_status NOT IN ('rejected','retired') "
        f"AND question_label IS NOT NULL", ids).fetchall()
    norm = lambda v: re.sub(r"[\s().]", "", str(v or "")).lower()   # noqa: E731
    questions: dict[tuple, list[str]] = {}
    for r in rows:
        if r["item_type"] == "question":
            questions.setdefault((norm(r["question_label"]), norm(r["subpart_label"])), []).append(r["item_key"])
    added = 0
    for r in rows:
        if r["item_type"] == "mark_scheme":
            ltype = "mark_scheme"
        elif r["item_type"] == "explanation" and (r["teaching_notes"] or "") == "examiner guidance":
            ltype = "examiner_guidance"
        else:
            continue
        targets = questions.get((norm(r["question_label"]), norm(r["subpart_label"]))) or \
            questions.get((norm(r["question_label"]), ""), [])
        for qk in targets:
            cur = db.repo.execute("SELECT 1 FROM item_links WHERE from_item_key=? AND to_item_key=? AND link_type=?",
                                  (qk, r["item_key"], ltype)).fetchone()
            if not cur:
                repository.link_items(db, qk, r["item_key"], ltype, set_by="system",
                                      evidence="Same question number in the paper and its mark scheme")
                added += 1
    return added
