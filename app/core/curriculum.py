"""Curriculum register: loading the Stage 9 framework and enrolling the student.

The register is prepopulated before learning starts (Student DB design). The
app never invents objective codes: objectives come from a curriculum file the
user loads (CSV or JSON), typically produced by pasting the official framework
text into an AI chat with the extraction prompt below and pasting the JSON
back. Loaded objectives are shown with their source reference.
"""
from __future__ import annotations

import csv
import io
import json
import re
import secrets

from app.config import CURRICULUM_EDITION, SUBJECT_NAMES
from app.db.connection import Database, now_iso


class CurriculumError(ValueError):
    pass


CURRICULUM_JSON_EXAMPLE = {
    "source_ref": "Cambridge Lower Secondary Mathematics curriculum framework (0862), v2.0, pages 30-37",
    "subjects": [
        {
            "subject_code": "MATH",
            "topics": [
                {
                    "topic_name": "Number - Integers, powers and roots",
                    "topic_code": "Ni",
                    "objectives": [
                        {"lo_code": "<exact code from the framework>",
                         "lo_text": "<exact wording from the framework>",
                         "page": "31", "required": True, "checkpoint_assessed": None}
                    ],
                }
            ],
        }
    ],
}


def curriculum_extraction_prompt(subject_code: str, framework_text: str = "") -> str:
    name = SUBJECT_NAMES.get(subject_code, subject_code)
    return f"""You are helping build a learning-objective register from an official Cambridge Lower Secondary curriculum framework.

TASK
Extract every Stage 9 learning objective for {name} from the framework text I provide below (or that I attach).

STRICT RULES
1. Copy each objective code and its wording EXACTLY as printed. Do not paraphrase, merge, split or renumber.
2. Never guess or invent a code. If a code is unreadable, set "lo_code" to null and add "uncertain": true.
3. Only include Stage 9 objectives. Group them by strand / sub-strand exactly as the framework does.
4. Record the page number where each objective appears if it is visible; otherwise null.
5. Do not add commentary outside the JSON.

OUTPUT
Return one JSON object in this exact shape (subject_code must be "{subject_code}"):
{json.dumps({"source_ref": "<framework title, version and pages>", "subjects": [{"subject_code": subject_code, "topics": [{"topic_name": "<strand - sub-strand>", "topic_code": "<code or null>", "objectives": [{"lo_code": "<code>", "lo_text": "<exact wording>", "page": "<page or null>", "required": True, "checkpoint_assessed": None}]}]}]}, indent=2)}

FRAMEWORK TEXT
{framework_text.strip() or "[Paste the Stage 9 section of the framework here, or attach the PDF.]"}
"""


def parse_curriculum_text(text: str) -> dict:
    """Accept JSON (optionally inside a code fence) or CSV."""
    t = text.strip()
    if not t:
        raise CurriculumError("The curriculum file is empty.")
    if t.startswith("```"):
        t = t.strip("`")
        t = t[t.find("{"):] if "{" in t else t
    if t.lstrip().startswith("{"):
        end = t.rfind("}")
        try:
            return json.loads(t[: end + 1])
        except json.JSONDecodeError as exc:
            raise CurriculumError(f"The JSON could not be read (line {exc.lineno}, column {exc.colno}): {exc.msg}")
    return _csv_to_json(t)


def _csv_to_json(text: str) -> dict:
    reader = csv.DictReader(io.StringIO(text))
    need = {"subject_code", "topic_name", "lo_code", "lo_text"}
    if not reader.fieldnames or not need.issubset({f.strip() for f in reader.fieldnames}):
        raise CurriculumError("CSV needs the columns: subject_code, topic_name, lo_code, lo_text "
                              "(optional: topic_code, page, required, checkpoint_assessed, source_ref).")
    subjects: dict[str, dict] = {}
    source_ref = None
    for row in reader:
        row = {k.strip(): (v or "").strip() for k, v in row.items() if k}
        source_ref = source_ref or row.get("source_ref") or None
        subj = subjects.setdefault(row["subject_code"].upper(), {"subject_code": row["subject_code"].upper(), "topics": []})
        topic = next((t for t in subj["topics"] if t["topic_name"] == row["topic_name"]), None)
        if topic is None:
            topic = {"topic_name": row["topic_name"], "topic_code": row.get("topic_code") or None, "objectives": []}
            subj["topics"].append(topic)
        topic["objectives"].append({
            "lo_code": row["lo_code"] or None,
            "lo_text": row["lo_text"],
            "page": row.get("page") or None,
            "required": row.get("required", "1").lower() not in ("0", "false", "no", "n"),
            "checkpoint_assessed": _tri(row.get("checkpoint_assessed")),
        })
    return {"source_ref": source_ref, "subjects": list(subjects.values())}


def _tri(v):
    if v is None or v == "":
        return None
    return 1 if str(v).lower() in ("1", "true", "yes", "y") else 0


def validate_curriculum(data: dict) -> list[str]:
    problems = []
    seen = set()
    if not isinstance(data.get("subjects"), list) or not data["subjects"]:
        return ["No subjects found. Expected a 'subjects' list."]
    for s in data["subjects"]:
        code = str(s.get("subject_code", "")).upper()
        if code not in SUBJECT_NAMES:
            problems.append(f"Unknown subject_code '{code}'. Use MATH, ENG or SCI.")
            continue
        for t in s.get("topics") or []:
            if not t.get("topic_name"):
                problems.append(f"{code}: a topic has no name.")
            for o in t.get("objectives") or []:
                lc = o.get("lo_code")
                if not lc:
                    problems.append(f"{code}/{t.get('topic_name')}: an objective has no code - "
                                    "codes are never guessed; fix it against the framework.")
                    continue
                if lc in seen:
                    problems.append(f"Duplicate objective code {lc}.")
                seen.add(lc)
                if not (o.get("lo_text") or "").strip():
                    problems.append(f"{lc}: objective wording is missing.")
                if o.get("uncertain"):
                    problems.append(f"{lc}: marked uncertain by the extractor - check it against the framework.")
    return problems


def load_curriculum(db: Database, data: dict, is_demo: bool = False, edition: dict | None = None) -> dict:
    """Insert/update the curriculum register. Existing objectives keep their ids
    so historical evidence stays linked; changed wording is reported."""
    problems = validate_curriculum(data)
    if problems:
        raise CurriculumError("\n".join(problems))
    edition = edition or CURRICULUM_EDITION
    conn = db.student
    stats = {"objectives_added": 0, "objectives_updated": 0, "topics_added": 0, "wording_changed": []}
    with db.tx(conn):
        conn.execute(
            "INSERT INTO curriculum_editions(edition_key, title, version_label, source_ref, is_demo, loaded_at) "
            "VALUES (?,?,?,?,?,?) ON CONFLICT(edition_key) DO UPDATE SET source_ref=excluded.source_ref, loaded_at=excluded.loaded_at",
            (edition["edition_key"], edition["title"], edition.get("version_label"), data.get("source_ref"),
             int(is_demo), now_iso()))
        for s in data["subjects"]:
            sid = db.subject_id(s["subject_code"].upper())
            for t_order, t in enumerate(s.get("topics") or []):
                row = conn.execute("SELECT topic_id FROM curriculum_topics WHERE subject_id=? AND topic_name=?",
                                   (sid, t["topic_name"])).fetchone()
                if row:
                    topic_id = row[0]
                else:
                    topic_id = conn.execute(
                        "INSERT INTO curriculum_topics(subject_id, topic_code, topic_name, curriculum_ref, display_order) "
                        "VALUES (?,?,?,?,?)",
                        (sid, t.get("topic_code"), t["topic_name"], data.get("source_ref"), t_order)).lastrowid
                    stats["topics_added"] += 1
                for o_order, o in enumerate(t.get("objectives") or []):
                    existing = conn.execute("SELECT lo_id, lo_text FROM learning_objectives WHERE lo_code=?",
                                            (o["lo_code"],)).fetchone()
                    order = t_order * 1000 + o_order
                    if existing:
                        if existing["lo_text"] != o["lo_text"]:
                            stats["wording_changed"].append(o["lo_code"])
                        conn.execute(
                            "UPDATE learning_objectives SET topic_id=?, lo_text=?, source_ref=?, source_page=?, required=?, "
                            "checkpoint_assessed=?, display_order=?, active=1, "
                            "plain_language=COALESCE(?, plain_language) WHERE lo_id=?",
                            (topic_id, o["lo_text"], data.get("source_ref"), o.get("page"), int(o.get("required", True)),
                             o.get("checkpoint_assessed"), order, o.get("plain_language") or None, existing["lo_id"]))
                        stats["objectives_updated"] += 1
                    else:
                        conn.execute(
                            "INSERT INTO learning_objectives(topic_id, lo_code, lo_text, plain_language, edition_key, "
                            "curriculum_ref, source_ref, source_page, required, checkpoint_assessed, display_order) "
                            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                            (topic_id, o["lo_code"], o["lo_text"], o.get("plain_language"), edition["edition_key"],
                             edition["title"], data.get("source_ref"), o.get("page"), int(o.get("required", True)),
                             o.get("checkpoint_assessed"), order))
                        stats["objectives_added"] += 1
        enrol(db)
    return stats


def get_student(db: Database) -> dict:
    """MVP supports one student profile (Decision v1.12)."""
    row = db.student.execute("SELECT * FROM students WHERE active=1 ORDER BY created_at LIMIT 1").fetchone()
    if row:
        return dict(row)
    sid = "STU-" + secrets.token_hex(4).upper()
    db.student.execute("INSERT INTO students(student_id, display_name, created_at) VALUES (?,?,?)",
                       (sid, None, now_iso()))
    return dict(db.student.execute("SELECT * FROM students WHERE student_id=?", (sid,)).fetchone())


def enrol(db: Database) -> int:
    """Enrolment helper: one progress row per active LO, status not_started.
    Safe to run again when new objectives are added."""
    student = get_student(db)
    cur = db.student.execute(
        "INSERT OR IGNORE INTO student_lo_progress(student_id, lo_id, status, updated_at) "
        "SELECT ?, lo_id, 'not_started', ? FROM learning_objectives WHERE active=1",
        (student["student_id"], now_iso()))
    return cur.rowcount


def curriculum_loaded(db: Database) -> bool:
    return db.student.execute("SELECT COUNT(*) FROM learning_objectives WHERE active=1").fetchone()[0] > 0


def objectives(db: Database, subject_code: str | None = None, topic_id: int | None = None,
               status: str | None = None, search: str | None = None) -> list[dict]:
    """Objectives with progress for the single student (Decision 177B filters)."""
    student = get_student(db)
    sql = ("SELECT lo.*, t.topic_name, t.topic_id, s.subject_code, s.subject_name, "
           "p.status, p.mastery_stage, p.latest_score_pct, p.overall_score_pct, p.retention_status, "
           "p.next_review_at, p.pending_review_count, p.conflict_flag, p.activity_count, p.evidence_count, "
           "p.total_time_seconds, p.status_reason, p.last_activity_at, p.consecutive_low, p.ever_confirmed "
           "FROM learning_objectives lo JOIN curriculum_topics t ON t.topic_id=lo.topic_id "
           "JOIN subjects s ON s.subject_id=t.subject_id "
           "LEFT JOIN student_lo_progress p ON p.lo_id=lo.lo_id AND p.student_id=? WHERE lo.active=1")
    args: list = [student["student_id"]]
    if subject_code:
        sql += " AND s.subject_code=?"
        args.append(subject_code)
    if topic_id:
        sql += " AND t.topic_id=?"
        args.append(topic_id)
    if status:
        if status == "mastery_confirmed":
            sql += " AND p.mastery_stage='confirmed'"
        elif status == "retrieval_due":
            sql += " AND p.retention_status='due'"
        elif status == "under_review":
            sql += " AND (p.pending_review_count>0 OR p.conflict_flag=1)"
        else:
            sql += " AND p.status=?"
            args.append(status)
    if search:
        sql += " AND (lo.lo_code LIKE ? OR lo.lo_text LIKE ? OR t.topic_name LIKE ?)"
        args += [f"%{search}%"] * 3
    sql += " ORDER BY s.subject_id, t.display_order, lo.display_order"
    return [dict(r) for r in db.student.execute(sql, args)]


def objective(db: Database, lo_id: int | None = None, lo_code: str | None = None) -> dict | None:
    student = get_student(db)
    where, arg = ("lo.lo_id=?", lo_id) if lo_id is not None else ("lo.lo_code=?", lo_code)
    row = db.student.execute(
        "SELECT lo.*, t.topic_name, s.subject_code, s.subject_name, p.* FROM learning_objectives lo "
        "JOIN curriculum_topics t ON t.topic_id=lo.topic_id JOIN subjects s ON s.subject_id=t.subject_id "
        f"LEFT JOIN student_lo_progress p ON p.lo_id=lo.lo_id AND p.student_id=? WHERE {where}",
        (student["student_id"], arg)).fetchone()
    if not row:
        return None
    d = dict(row)
    d["lo_id"] = row["lo_id"] if "lo_id" in row.keys() else lo_id
    return d


def topics(db: Database, subject_code: str) -> list[dict]:
    return [dict(r) for r in db.student.execute(
        "SELECT t.* FROM curriculum_topics t JOIN subjects s ON s.subject_id=t.subject_id "
        "WHERE s.subject_code=? AND t.active=1 ORDER BY t.display_order", (subject_code,))]


# ------------------------------------------------------------ v0.8.0 short names
def short_names_prompt(db: Database, only_missing: bool = True) -> str:
    """A prompt asking an AI for a 2-5 word name for each objective (stored as plain_language)."""
    rows = objectives(db)
    if only_missing:
        rows = [r for r in rows if not (r.get("plain_language") or "").strip()]
    lines = "\n".join(f"{r['lo_code']}: {r['lo_text']}" for r in rows)
    return (
        "Give each Cambridge Lower Secondary Stage 9 learning objective below a short name a 13-year-old would "
        "recognise: 2 to 5 words, sentence case, no full stop, no code, no verb like 'Describe' or 'Know'. "
        "Name the topic, e.g. 'Natural selection', 'Index laws', 'Writer's viewpoint'.\n"
        "Return ONLY one JSON object mapping each code to its name, for example "
        '{"9Bp.04": "Natural selection", "9Ni.02": "Index laws"}.\n\n'
        f"OBJECTIVES ({len(rows)})\n{lines}\n")


def apply_short_names(db: Database, text: str) -> dict:
    """Store names from the AI's answer. Unknown codes and over-long names are skipped. Returns counts."""
    t = (text or "").strip()
    m = re.search(r"\{.*\}", t, re.S)
    if not m:
        raise CurriculumError("No JSON object was found in the pasted text.")
    try:
        data = json.loads(m.group(0))
    except ValueError as exc:
        raise CurriculumError(f"The JSON could not be read: {exc}") from exc
    known = {r["lo_code"] for r in objectives(db)}
    saved, skipped = 0, []
    with db.tx(db.student):
        for code, name in data.items():
            name = re.sub(r"\s+", " ", str(name or "")).strip().rstrip(".")
            if code not in known or not name or len(name) > 48 or len(name.split()) > 7:
                skipped.append(code)
                continue
            db.student.execute("UPDATE learning_objectives SET plain_language=? WHERE lo_code=?", (name, code))
            saved += 1
    return {"saved": saved, "skipped": skipped}
