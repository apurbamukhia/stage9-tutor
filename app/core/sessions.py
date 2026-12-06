"""Session lifecycle: prepare -> prompt -> external AI -> report -> accept.

All evidence changes happen in a single transaction; success is reported
only after commit. Drafts are saved automatically so an interrupted session
can be resumed or abandoned (v1.23, v1.24, 21B, 128B, 189B).
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from app.config import (CURRICULUM_EDITION, PARSER_VERSION, PROMPT_TEMPLATE_VERSION, REPORT_SCHEMA_VERSION,
                        Settings)
from app.core import curriculum, repository, scoring
from app.core.prompts import APPROACH_CHANGE_TEXT, PromptBuild, PromptInputs, build_prompt
from app.core.reports import (ReportParseError, SessionContext, ValidationResult, correction_prompt, extract_json,
                              validate)
from app.db.connection import Database, now_iso

OPEN_STATUSES = ("prepared", "in_progress", "awaiting_report")


class SessionError(ValueError):
    pass


def new_session_ref(subject: str) -> str:
    return f"S9-{subject}-{datetime.now():%y%m%d}-{secrets.token_hex(2).upper()}"


def get_session(db: Database, session_id: int) -> dict:
    r = db.student.execute(
        "SELECT s.*, sub.subject_code, sub.subject_name FROM learning_sessions s JOIN subjects sub ON sub.subject_id=s.subject_id "
        "WHERE s.session_id=?", (session_id,)).fetchone()
    if not r:
        raise SessionError("Session not found.")
    d = dict(r)
    d["objectives"] = [dict(x) for x in db.student.execute(
        "SELECT so.role, lo.* FROM session_objectives so JOIN learning_objectives lo ON lo.lo_id=so.lo_id "
        "WHERE so.session_id=? ORDER BY so.role, lo.display_order", (session_id,))]
    d["plan"] = json.loads(d["plan_json"] or "[]")
    return d


def create_session(db: Database, subject: str, session_type: str, lo_ids: list[int], provider: str,
                   plan: list[dict], english_spec: dict | None = None, selection_reason: str = "",
                   recommended: bool = False) -> int:
    if not lo_ids:
        raise SessionError("Choose at least one learning objective.")
    student = curriculum.get_student(db)
    ts = now_iso()
    ref = new_session_ref(subject)
    with db.tx(db.student):
        sid = db.student.execute(
            "INSERT INTO learning_sessions(session_ref, student_id, subject_id, provider, session_type, status, "
            "selection_reason, recommended, plan_json, english_spec_json, prompt_template_version, report_schema_version, "
            "curriculum_edition_key, created_at, updated_at) VALUES (?,?,?,?,?,'prepared',?,?,?,?,?,?,?,?,?)",
            (ref, student["student_id"], db.subject_id(subject), provider, session_type, selection_reason, int(recommended),
             json.dumps(plan), json.dumps(english_spec) if english_spec else None, PROMPT_TEMPLATE_VERSION,
             REPORT_SCHEMA_VERSION, CURRICULUM_EDITION["edition_key"], ts, ts)).lastrowid
        for i, lo in enumerate(lo_ids):
            db.student.execute("INSERT INTO session_objectives(session_id, lo_id, role) VALUES (?,?,?)",
                               (sid, lo, "primary" if i == 0 else "prerequisite"))
    return sid


def update_plan(db: Database, session_id: int, plan: list[dict], english_spec: dict | None = None) -> None:
    db.student.execute("UPDATE learning_sessions SET plan_json=?, english_spec_json=COALESCE(?, english_spec_json), "
                       "updated_at=? WHERE session_id=?",
                       (json.dumps(plan), json.dumps(english_spec) if english_spec else None, now_iso(), session_id))


# --------------------------------------------------------------------- prompt
def evidence_summary(db: Database, lo: dict) -> dict:
    subject = scoring.lo_subject(db, lo["lo_id"])
    rows = scoring.evidence_rows(db, subject, lo_id=lo["lo_id"])
    acc = [r for r in rows if r["review_status"] == "accepted"]
    prog = curriculum.objective(db, lo_id=lo["lo_id"]) or {}
    supports = [r["support_level"] for r in acc]
    common = max(set(supports), key=supports.count) if supports else None
    bloom = {k: f"{v:.0f}%" for k, v in scoring.bloom_breakdown(acc).items() if v is not None}
    return {"status": prog.get("status") or "not_started", "score": prog.get("latest_score_pct"),
            "attempts": len(acc), "support": common, "bloom": bloom}


def used_question_keys(db: Database, lo_id: int) -> list[str]:
    keys = []
    for t in ("math_evidence", "science_evidence"):
        keys += [r[0] for r in db.student.execute(
            f"SELECT DISTINCT question_key FROM {t} WHERE lo_id=? AND question_key IS NOT NULL", (lo_id,))]
    return keys


BOOK_TYPES = ("textbook", "workbook", "worksheet")
MAX_EXAMPLES = 6          # example questions per objective (8 for reassessment): enough to show the style
MAX_SCOPE = 6             # textbook/workbook entries per objective


def _strand_position(db: Database, o: dict) -> dict:
    """The objectives just before and after this one in its strand (layer 1: curriculum position)."""
    try:
        prog = curriculum.objective(db, lo_id=o["lo_id"]) or {}
        tid = prog.get("topic_id")
        if tid is None:
            r = db.student.execute("SELECT topic_id FROM learning_objectives WHERE lo_id=?", (o["lo_id"],)).fetchone()
            tid = r[0] if r else None
        if tid is None:
            return {}
        objs = curriculum.objectives(db, topic_id=tid)
        codes = [x["lo_code"] for x in objs]
        i = codes.index(o["lo_code"])
    except Exception:  # noqa: BLE001 - the position is a nice-to-have
        return {}
    def short(x):
        t = x["lo_text"] or ""
        if len(t) > 110:
            t = t[:110].rsplit(" ", 1)[0] + " ..."
        return f"{x['lo_code']} {t}"
    return {"before": [short(x) for x in objs[max(0, i - 2):i]], "after": [short(x) for x in objs[i + 1:i + 3]]}


def _last_session(db: Database, lo_id: int) -> dict:
    """Gaps and next step from the last finished session on this objective (layer 6)."""
    r = db.student.execute(
        "SELECT s.summary_json FROM learning_sessions s JOIN session_objectives so ON so.session_id=s.session_id "
        "WHERE so.lo_id=? AND s.status='completed' AND s.summary_json IS NOT NULL ORDER BY s.updated_at DESC LIMIT 1",
        (lo_id,)).fetchone()
    try:
        rep = json.loads(r[0]) if r and r[0] else {}
    except (TypeError, ValueError):
        rep = {}
    return {k: rep.get(k) for k in ("gaps", "next_step") if rep.get(k)}


def open_errors_for(db: Database, lo_id: int) -> list[dict]:
    """The student's open or monitored difficulties on an objective (most repeated first, at most 5)."""
    return [dict(e) for e in db.student.execute(
        "SELECT e.*, lo.lo_code FROM student_error_log e JOIN learning_objectives lo ON lo.lo_id=e.lo_id "
        "WHERE e.lo_id=? AND e.status IN ('open','monitoring') ORDER BY e.recurrence_count DESC LIMIT 5", (lo_id,))]


def gather_prompt_inputs(db: Database, settings: Settings, session_id: int,
                         excluded_refs: set[str] | None = None, char_limit: int | None = None) -> PromptInputs:
    """v0.16.6 (Engine v2): the repository is CONTEXT for the tutor - example questions with their complete mark
    schemes and pictures, textbook/workbook content as the scope - and the tutor writes every question new. Only
    the student's records for the session's objective(s) and their direct prerequisites are included."""
    s = get_session(db, session_id)
    excluded_refs = excluded_refs or set()
    objs, evidence, errors, prereqs, questions, excerpts, scope, used = [], {}, [], [], [], [], [], []
    strand, last = {}, {}
    approach = None
    for o in s["objectives"]:
        prog = curriculum.objective(db, lo_id=o["lo_id"]) or {}
        objs.append({"lo_code": o["lo_code"], "lo_text": o["lo_text"], "plain_language": o.get("plain_language"),
                     "source_ref": o.get("source_ref"), "source_page": o.get("source_page"),
                     "topic_name": prog.get("topic_name")})
        evidence[o["lo_code"]] = evidence_summary(db, o)
        strand[o["lo_code"]] = _strand_position(db, o)
        ls = _last_session(db, o["lo_id"])
        if ls:
            last[o["lo_code"]] = ls
        if (prog.get("consecutive_low") or 0) >= 2:
            approach = APPROACH_CHANGE_TEXT
        for p in repository.prerequisites_for(db, o["lo_code"], verified_only=True):
            po = curriculum.objective(db, lo_code=p["prerequisite_lo_code"])
            if po:
                prereqs.append({"lo_code": po["lo_code"], "lo_text": po["lo_text"], "status": po.get("status") or "not_started"})
        errors += open_errors_for(db, o["lo_id"])
        if s["session_type"] in ("reassessment", "retrieval"):
            used += used_question_keys(db, o["lo_id"])
        # example questions: how Cambridge asks and marks this objective (never asked as they are)
        max_q = (8 if s["session_type"] == "reassessment" else MAX_EXAMPLES) * len(s["objectives"])
        for q in repository.items_for_lo(db, settings, o["lo_code"], ("question",)):
            if q["item_key"] in excluded_refs or len(questions) >= max_q:
                continue
            q["mark_schemes"] = repository.bundle_mark_schemes(db, q)
            q["mark_scheme"] = q["mark_schemes"][0] if q["mark_schemes"] else None
            q["assets"] = repository.item_assets_for(db, q["item_key"])
            questions.append(q)
        # scope: textbook and workbook content for the objective; other teaching text as excerpts
        n_scope = 0
        for e in repository.items_for_lo(db, settings, o["lo_code"], ("explanation", "solution", "passage",
                                                                       "objective_text")):
            if e["item_key"] in excluded_refs:
                continue
            if (e.get("source_type") or "") in BOOK_TYPES and e.get("item_type") != "passage":
                if n_scope < MAX_SCOPE:
                    scope.append(e)
                    n_scope += 1
            elif s["subject_code"] != "ENG" or e.get("item_type") == "passage":
                excerpts.append(e)
    if s["subject_code"] == "ENG":          # original passages show the kind of text only; the tutor writes new ones
        excerpts = [e for e in excerpts if e.get("item_type") == "passage"][:2]
    return PromptInputs(
        provider=s["provider"], subject=s["subject_code"], session_ref=s["session_ref"],
        session_type=s["session_type"], objectives=objs, prerequisites=prereqs, evidence=evidence,
        open_errors=errors, plan=s["plan"], questions=questions, excerpts=excerpts,
        english_spec=json.loads(s["english_spec_json"]) if s.get("english_spec_json") else None,
        approach_change=approach, exclude_question_keys=sorted(set(used)),
        char_limit=char_limit or int(settings.get("prompt_char_limit", 30000)),
        scope=scope, strand=strand, last_session=last)


def generate_prompt(db: Database, settings: Settings, session_id: int, excluded_refs: set[str] | None = None,
                    char_limit: int | None = None, paths=None, with_pages: bool = False) -> PromptBuild:
    """Build the session prompt. With with_pages (v0.3.2), the original pages behind the included repository
    questions and excerpts are cut into a PDF to attach, and the prompt says so. The pack is on build.pack."""
    inp = gather_prompt_inputs(db, settings, session_id, excluded_refs, char_limit)
    build = build_prompt(inp)
    build.pack = None
    if with_pages and paths is not None:
        from app.core import attachments
        keys = [i["ref"] for i in build.included if i.get("kind") in attachments.ATTACH_KINDS and i.get("ref")]
        pack = attachments.build_pack(db, paths, inp.session_ref, keys)
        if pack.path:
            inp.attachment = attachments.prompt_lines(pack)
            build = build_prompt(inp)
            build.included.append({"ref": pack.path.name, "kind": "attachment", "status": f"{pack.page_count} page(s)"})
            build.template_version = f"{build.template_version}+pages"
        build.pack = pack
    return build


def save_prompt(db: Database, session_id: int, build: PromptBuild, kind: str = "session") -> None:
    """Retain the exact prompt, its references and template version (Decision 69B)."""
    s = get_session(db, session_id)
    db.student.execute(
        "INSERT INTO session_prompts(session_id, kind, prompt_text, prompt_hash, template_version, included_refs_json, "
        "omitted_json, created_at) VALUES (?,?,?,?,?,?,?,?)",
        (session_id, kind, build.text, hashlib.sha256(build.text.encode()).hexdigest(), build.template_version,
         json.dumps(build.included), json.dumps(build.omitted), now_iso()))
    if kind == "session":
        for o in s["objectives"]:
            repository.log_retrieval(db, s["session_ref"], o["lo_code"], f"items_for_lo:{s['session_type']}",
                                     [i["ref"] for i in build.included if i["kind"] == "repository question"])


def latest_prompt(db: Database, session_id: int) -> dict | None:
    r = db.student.execute("SELECT * FROM session_prompts WHERE session_id=? AND kind='session' ORDER BY prompt_id DESC "
                           "LIMIT 1", (session_id,)).fetchone()
    return dict(r) if r else None


def mark_started(db: Database, session_id: int) -> None:
    db.student.execute("UPDATE learning_sessions SET status='in_progress', started_at=COALESCE(started_at, ?), updated_at=? "
                       "WHERE session_id=? AND status IN ('prepared','in_progress','awaiting_report')",
                       (now_iso(), now_iso(), session_id))


def save_draft(db: Database, session_id: int, state: dict | None = None, report_text: str | None = None) -> None:
    if state is not None:        # 0.18.0: keys are merged, so the step being saved never wipes a lesson's saved chat
        old = db.student.execute("SELECT state_json FROM session_drafts WHERE session_id=?", (session_id,)).fetchone()
        try:
            prior = json.loads(old[0]) if old and old[0] else {}
        except (TypeError, ValueError):
            prior = {}
        state = {**(prior if isinstance(prior, dict) else {}), **state}
    db.student.execute(
        "INSERT INTO session_drafts(session_id, state_json, report_text, updated_at) VALUES (?,?,?,?) "
        "ON CONFLICT(session_id) DO UPDATE SET state_json=COALESCE(excluded.state_json, state_json), "
        "report_text=COALESCE(excluded.report_text, report_text), updated_at=excluded.updated_at",
        (session_id, json.dumps(state) if state is not None else None, report_text, now_iso()))


def get_draft(db: Database, session_id: int) -> dict | None:
    r = db.student.execute("SELECT * FROM session_drafts WHERE session_id=?", (session_id,)).fetchone()
    return dict(r) if r else None


def unfinished_sessions(db: Database) -> list[dict]:
    return [dict(r) for r in db.student.execute(
        "SELECT s.*, sub.subject_code, sub.subject_name, "
        "(SELECT group_concat(lo.lo_code, ', ') FROM session_objectives so JOIN learning_objectives lo ON lo.lo_id=so.lo_id "
        " WHERE so.session_id=s.session_id) AS lo_codes "
        "FROM learning_sessions s JOIN subjects sub ON sub.subject_id=s.subject_id "
        f"WHERE s.status IN {OPEN_STATUSES} AND s.ended_without_report=0 ORDER BY s.updated_at DESC")]


def end_without_report(db: Database, session_id: int) -> None:
    """End a session now and upload its report later. Nothing counts until the report
    is attached; the session keeps its reference, objectives, plan and saved prompt."""
    s = get_session(db, session_id)
    if s["status"] not in OPEN_STATUSES:
        raise SessionError("Only an open session can be ended without its report.")
    ts = now_iso()
    db.student.execute(
        "UPDATE learning_sessions SET status='awaiting_report', ended_without_report=1, ended_at=?, "
        "started_at=COALESCE(started_at, ?), updated_at=? WHERE session_id=?", (ts, ts, ts, session_id))
    db.log_app_event("session_ended_without_report", s["session_ref"])


def missing_reports(db: Database) -> list[dict]:
    """Sessions that were ended without a report and still have none attached."""
    return [dict(r) for r in db.student.execute(
        "SELECT s.*, sub.subject_code, sub.subject_name, "
        "(SELECT group_concat(lo.lo_code, ', ') FROM session_objectives so JOIN learning_objectives lo ON lo.lo_id=so.lo_id "
        " WHERE so.session_id=s.session_id) AS lo_codes "
        "FROM learning_sessions s JOIN subjects sub ON sub.subject_id=s.subject_id "
        "WHERE s.ended_without_report=1 AND s.status='awaiting_report' "
        "AND NOT EXISTS (SELECT 1 FROM accepted_reports a WHERE a.session_id=s.session_id) ORDER BY s.ended_at DESC")]


def has_accepted_report(db: Database, session_id: int) -> bool:
    return db.student.execute("SELECT 1 FROM accepted_reports WHERE session_id=?", (session_id,)).fetchone() is not None


def can_attach_report(db: Database, session_id: int) -> tuple[bool, str]:
    """Whether a report can still be attached to this session, with a reason if not."""
    s = get_session(db, session_id)
    if has_accepted_report(db, session_id):
        return False, f"Session {s['session_ref']} already has an accepted report."
    if s["status"] in ("completed", "partial"):
        return False, f"Session {s['session_ref']} is already closed."
    return True, ""


SESSION_REF_RE = re.compile(r'"session_ref"\s*:\s*"([^"]+)"')


def find_session_for_report(db: Database, text: str) -> dict | None:
    """Identify which session a pasted report belongs to, from its session reference."""
    m = SESSION_REF_RE.search(text or "")
    if not m:
        return None
    r = db.student.execute("SELECT session_id FROM learning_sessions WHERE session_ref=?", (m.group(1).strip(),)).fetchone()
    return get_session(db, r[0]) if r else None


def abandon_session(db: Database, session_id: int) -> None:
    """Abandoning never erases accepted evidence; the draft stays as draft history."""
    db.student.execute("UPDATE learning_sessions SET status='abandoned', ended_at=?, updated_at=? WHERE session_id=? "
                       f"AND status IN {OPEN_STATUSES}", (now_iso(), now_iso(), session_id))


def delete_session(db: Database, session_id: int) -> list[int]:
    """Decision 168A: delete immediately without warning, then recalculate the
    affected objectives. Returns affected lo_ids."""
    student = curriculum.get_student(db)
    affected = set()
    for t in scoring.TABLES.values():
        affected |= {r[0] for r in db.student.execute(f"SELECT DISTINCT lo_id FROM {t} WHERE session_id=? AND lo_id IS NOT NULL",
                                                      (session_id,))}
    affected |= {r[0] for r in db.student.execute("SELECT lo_id FROM session_objectives WHERE session_id=?", (session_id,))}
    with db.tx(db.student):
        s = db.student.execute("SELECT total_time_seconds FROM learning_sessions WHERE session_id=?", (session_id,)).fetchone()
        had_report = db.student.execute("SELECT 1 FROM accepted_reports WHERE session_id=?", (session_id,)).fetchone()
        if had_report:
            share = (s[0] or 0) // max(1, len(affected))
            for lo in affected:
                db.student.execute("UPDATE student_lo_progress SET total_time_seconds=MAX(0,total_time_seconds-?), "
                                   "activity_count=MAX(0,activity_count-1) WHERE student_id=? AND lo_id=?",
                                   (share, student["student_id"], lo))
        for subj, t in scoring.TABLES.items():
            db.student.execute(f"DELETE FROM evidence_reviews WHERE subject_code=? AND evidence_id IN "
                               f"(SELECT evidence_id FROM {t} WHERE session_id=?)", (subj, session_id))
        db.student.execute("DELETE FROM student_error_log WHERE session_id=?", (session_id,))
        db.student.execute("DELETE FROM learning_sessions WHERE session_id=?", (session_id,))
        for lo in affected:
            scoring.recompute_lo(db, student["student_id"], lo)
    db.log_app_event("session_deleted", f"session_id={session_id}")
    return sorted(affected)


# ------------------------------------------------------------------- reports
def session_context(db: Database, session_id: int) -> SessionContext:
    s = get_session(db, session_id)
    known = {r[0] for r in db.student.execute("SELECT lo_code FROM learning_objectives")}
    p = latest_prompt(db, session_id)
    offered = {i["ref"] for i in json.loads(p["included_refs_json"] or "[]")} if p else set()
    return SessionContext(
        session_ref=s["session_ref"], provider=s["provider"], subject=s["subject_code"],
        session_type=s["session_type"], session_lo_codes={o["lo_code"] for o in s["objectives"]},
        known_lo_codes=known, offered_item_keys=offered,
        repo_item_lookup=lambda k: repository.get_item(db, item_key=k),
        activity_ids={a["id"] for a in s["plan"]}, new_questions_only=_template_no(p) >= 2)


def _template_no(prompt: dict | None) -> int:
    """'prompt-templates/2+pages' -> 2; 0 when unknown (older sessions keep the old report rules)."""
    import re
    m = re.search(r"prompt-templates/(\d+)", (prompt or {}).get("template_version") or "")
    return int(m.group(1)) if m else 0


@dataclass
class SubmitResult:
    accepted: bool
    validation: ValidationResult | None
    message: str
    submission_id: int | None = None
    attempt_no: int = 0
    retries_left: int = 0
    correction_prompt: str | None = None
    session_summary: dict | None = None
    parse_error: str | None = None
    already: bool = False
    issues_extra: list = field(default_factory=list)
    belongs_to: dict | None = None      # the session this report actually names, when it is a different one


def submit_report(db: Database, settings: Settings, session_id: int, raw_text: str, input_method: str = "json",
                  data: dict | None = None, allow_abandoned: bool = False) -> SubmitResult:
    s = get_session(db, session_id)
    limit = int(settings.get("report_retry_limit", 3))
    raw_hash = hashlib.sha256((raw_text or json.dumps(data or {}, sort_keys=True)).encode()).hexdigest()
    acc = db.student.execute("SELECT a.*, r.raw_hash FROM accepted_reports a LEFT JOIN report_submissions r "
                             "ON r.submission_id=a.submission_id WHERE a.session_id=?", (session_id,)).fetchone()
    if acc:
        same = acc["raw_hash"] == raw_hash
        return SubmitResult(False, None, "This report has already been accepted; it was not counted again." if same else
                            "This session already has an accepted report. Start a new session for new work.",
                            already=True)
    if s["status"] == "abandoned" and not allow_abandoned:
        return SubmitResult(False, None, "This session was abandoned. Start a new session instead, or attach the report "
                                         "from Session history if this really is its report.")
    if s["status"] in ("completed", "partial"):
        return SubmitResult(False, None, "This session is already closed.", already=True)
    # Never attach a report that names a different session: say where it belongs instead (nothing is stored).
    named_ref = None
    if data is not None:
        named_ref = str(data.get("session_ref") or "").strip() or None
    else:
        m = SESSION_REF_RE.search(raw_text or "")
        named_ref = m.group(1).strip() if m else None
    if named_ref and named_ref != s["session_ref"]:
        other = db.student.execute("SELECT session_id FROM learning_sessions WHERE session_ref=?", (named_ref,)).fetchone()
        if other:
            o = get_session(db, other[0])
            when = (o.get("started_at") or o["created_at"])[:10]
            lo = ", ".join(x["lo_code"] for x in o["objectives"])
            extra = " That session already has an accepted report." if has_accepted_report(db, o["session_id"]) else ""
            return SubmitResult(False, None,
                                f"This report belongs to session {o['session_ref']} ({o['subject_name']}, {lo}, {when}), "
                                f"not {s['session_ref']}. It was not attached here.{extra}", belongs_to=o)
    attempts = db.student.execute("SELECT COUNT(*) FROM report_submissions WHERE session_id=?", (session_id,)).fetchone()[0]
    attempt_no = attempts + 1
    ctx = session_context(db, session_id)
    notes: list[str] = []
    try:
        if data is None:
            data, notes = extract_json(raw_text, s["provider"])
    except ReportParseError as exc:
        sub_id = db.student.execute(
            "INSERT INTO report_submissions(session_id, attempt_no, input_method, raw_text, raw_hash, parser_version, "
            "validation_status, validation_json, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (session_id, attempt_no, input_method, raw_text, raw_hash, PARSER_VERSION, "invalid",
             json.dumps({"parse_error": str(exc)}), now_iso())).lastrowid
        _set_awaiting(db, session_id)
        return SubmitResult(False, None, str(exc), sub_id, attempt_no, max(0, limit - attempt_no), parse_error=str(exc),
                            correction_prompt=_parse_correction(s["provider"], s["session_ref"], str(exc)))
    res = validate(data, ctx, notes)
    corr = correction_prompt(s["provider"], s["session_ref"], res) if res.status == "invalid" else None
    stored_raw = raw_text if input_method == "json" else json.dumps(data, indent=2)
    sub_id = db.student.execute(
        "INSERT INTO report_submissions(session_id, attempt_no, input_method, raw_text, raw_hash, parser_version, "
        "validation_status, validation_json, correction_prompt, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (session_id, attempt_no, input_method, stored_raw, raw_hash, PARSER_VERSION, res.status, res.to_json(), corr,
         now_iso())).lastrowid
    if res.status == "invalid":
        _set_awaiting(db, session_id)
        left = max(0, limit - attempt_no)
        msg = (f"The report has {len(res.errors)} problem(s) to fix before it can be accepted. "
               + ("Copy the correction request into the same AI chat and paste the new report here."
                  if left else "The retry limit has been reached: you can save the usable parts as provisional evidence "
                               "and send the report to the Report Issues queue."))
        return SubmitResult(False, res, msg, sub_id, attempt_no, left, corr)
    summary = accept(db, session_id, res, sub_id, "validated")
    flagged = sum(1 for _ in res.item_flags)
    msg = "Report accepted." + (f" {flagged} item(s) need review before they can count." if flagged else "")
    return SubmitResult(True, res, msg, sub_id, attempt_no, 0, session_summary=summary)


def _set_awaiting(db, session_id):
    db.student.execute("UPDATE learning_sessions SET status='awaiting_report', updated_at=? WHERE session_id=? "
                       f"AND status IN {OPEN_STATUSES}", (now_iso(), session_id))


def _parse_correction(provider, ref, err):
    from app.core.reports import Issue
    vr = ValidationResult(status="invalid", issues=[Issue("error", "", err)])
    return correction_prompt(provider, ref, vr)


def accept_provisional(db: Database, session_id: int) -> dict:
    """After the retry limit: keep usable items as provisional (pending review)
    and add the report to the Report Issues queue (Grand Design step 5)."""
    sub = db.student.execute("SELECT * FROM report_submissions WHERE session_id=? ORDER BY attempt_no DESC LIMIT 1",
                             (session_id,)).fetchone()
    if not sub:
        raise SessionError("No submission to save.")
    s = get_session(db, session_id)
    ctx = session_context(db, session_id)
    try:
        data, notes = extract_json(sub["raw_text"], s["provider"]) if sub["input_method"] == "json" else \
            (json.loads(sub["raw_text"]), [])
        res = validate(data, ctx, notes)
    except ReportParseError as exc:
        res = None
        with db.tx(db.student):
            db.student.execute("INSERT INTO report_issues(session_id, submission_id, description, created_at) VALUES (?,?,?,?)",
                               (session_id, sub["submission_id"], f"Report could not be read: {exc}", now_iso()))
            db.student.execute("UPDATE learning_sessions SET status='partial', ended_at=?, updated_at=? WHERE session_id=?",
                               (now_iso(), now_iso(), session_id))
        return {"items_saved": 0, "issue": str(exc)}
    return accept(db, session_id, res, sub["submission_id"], "provisional_after_retries")


def _product_rules_math(it: dict) -> tuple[float, list[str]]:
    awarded = (it.get("method_marks_awarded") or 0) + (it.get("answer_marks_awarded") or 0)
    rules = []
    working = (it.get("student_working") or "").strip()
    if it.get("answer_correct") is True and (not working or it.get("working_valid") is False):
        rules.append("Correct answer with missing or invalid working scores 0 (product rule 89C).")
    if it.get("units_correct") is False:
        rules.append("Unit error scores 0 (product rule 97C).")
    return (0.0 if rules else awarded), rules


def generated_counts(it: dict, flags: list[str]) -> bool:
    """v0.16.6 (Engine v2; user's requirement 9: AI-made questions pass automated checks, no mandatory approval).
    Every lesson question is now written by the tutor, so a generated question counts towards progress when the
    automatic checks pass: the tutor recorded the mark scheme it marked against, the question is not a copy of an
    example (that is a flag), the marking is not uncertain and nothing about the item was flagged."""
    return (it.get("origin") == "ai_generated" and bool((it.get("tutor_mark_scheme") or "").strip())
            and (it.get("question_text") or it.get("task_instructions") or it.get("generated_text"))
            and not it.get("uncertain") and not flags)


def accept(db: Database, session_id: int, res: ValidationResult, submission_id: int, route: str) -> dict:
    s = get_session(db, session_id)
    rep = res.canonical
    subject = s["subject_code"]
    student = curriculum.get_student(db)
    ts = now_iso()
    lo_by_code = {r["lo_code"]: r["lo_id"] for r in db.student.execute("SELECT lo_id, lo_code FROM learning_objectives")}
    session_los = {o["lo_id"] for o in s["objectives"]}
    provisional = route != "validated"
    stored, pending, skipped_err = 0, 0, []
    affected = set(session_los)
    new_brief = _template_no(latest_prompt(db, session_id)) >= 2
    with db.tx(db.student):
        db.student.execute(
            "INSERT INTO accepted_reports(session_id, submission_id, canonical_json, provider, model, acceptance_route, accepted_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (session_id, submission_id, json.dumps(rep, default=str), s["provider"], rep.get("model") or "unknown",
             route, ts))
        for it in rep.get("items") or []:
            if it.get("_had_errors"):
                skipped_err.append(it.get("item_id"))
                continue
            lo_id = lo_by_code.get(it.get("lo_code"))
            if lo_id is None:
                skipped_err.append(it.get("item_id"))
                continue
            affected.add(lo_id)
            flags = list(res.item_flags.get(it.get("item_id"), []))
            if provisional:
                flags.append("saved provisionally after the correction limit")
            authoritative, bloom, basis = False, None, "none"
            if it.get("origin") == "repository" and it.get("question_key"):
                authoritative, why = repository.is_authoritative(db, it["question_key"], it["lo_code"])
                bloom = repository.verified_bloom(db, it["question_key"], it["lo_code"])
                basis = "verified_mapping" if bloom else "none"
            elif new_brief and generated_counts(it, flags):
                authoritative = True
            common = dict(session_id=session_id, lo_id=lo_id, lo_code_reported=it.get("lo_code"),
                          report_item_id=it.get("item_id"), purpose=it.get("purpose"), fresh=_b(it.get("fresh")),
                          unfamiliar_context=int(bool(it.get("unfamiliar_context"))), support_level=it.get("support_level"),
                          bloom_level=bloom, bloom_basis=basis, proposed_bloom=it.get("proposed_bloom"),
                          item_authoritative=int(authoritative), uncertain=int(bool(it.get("uncertain"))),
                          uncertainty_reason=it.get("uncertainty_reason"), created_at=ts)
            if subject == "MATH":
                ai_aw = (it.get("method_marks_awarded") or 0) + (it.get("answer_marks_awarded") or 0)
                ai_av = (it.get("method_marks_available") or 0) + (it.get("answer_marks_available") or 0)
                acc_aw, rules = _product_rules_math(it)
                if rules and authoritative:
                    flags.append("product rule applied to a question with a verified mark scheme - check for conflict")
                row = dict(common, question_key=it.get("question_key"), origin=it.get("origin"),
                           question_text=it.get("question_text"), student_answer=it.get("student_answer"),
                           student_working=it.get("student_working"), answer_correct=_b(it.get("answer_correct")),
                           working_valid=_b(it.get("working_valid")),
                           method_marks_awarded=it.get("method_marks_awarded"),
                           method_marks_available=it.get("method_marks_available"),
                           answer_marks_awarded=it.get("answer_marks_awarded"),
                           answer_marks_available=it.get("answer_marks_available"),
                           units_correct=_b(it.get("units_correct")), calculator_used=_b(it.get("calculator_used")),
                           error_classification=it.get("error_classification"),
                           marking_rationale=it.get("marking_rationale"),
                           product_rules_applied=json.dumps(rules) if rules else None,
                           ai_marks_awarded=ai_aw, ai_marks_available=ai_av,
                           accepted_marks_awarded=acc_aw, accepted_marks_available=ai_av)
            elif subject == "ENG":
                crit = it.get("criteria") or []
                ai_aw = sum(c.get("marks_awarded") or 0 for c in crit if c)
                ai_av = sum(c.get("marks_available") or 0 for c in crit if c)
                row = dict(common, task_type=it.get("task_type"), generated_text=it.get("generated_text"),
                           passage_reused=int(bool(it.get("passage_reused"))), task_instructions=it.get("task_instructions"),
                           student_response=it.get("student_response"), alignment_explanation=it.get("alignment_explanation"),
                           ai_marks_awarded=ai_aw, ai_marks_available=ai_av,
                           accepted_marks_awarded=ai_aw, accepted_marks_available=ai_av)
            else:
                crit = it.get("criteria") or []
                ai_aw = sum(c.get("marks_awarded") or 0 for c in crit if c)
                ai_av = sum(c.get("marks_available") or 0 for c in crit if c)
                row = dict(common, question_key=it.get("question_key"), origin=it.get("origin"),
                           question_text=it.get("question_text"), student_response=it.get("student_response"),
                           claim=it.get("claim"), reasoning_evidence=it.get("reasoning_evidence"),
                           method_elements=it.get("method_elements"), units_correct=_b(it.get("units_correct")),
                           marking_rationale=it.get("marking_rationale"),
                           ai_marks_awarded=ai_aw, ai_marks_available=ai_av,
                           accepted_marks_awarded=ai_aw, accepted_marks_available=ai_av)
            row["review_status"] = "pending_review" if flags else "accepted"
            row["flags_json"] = json.dumps(flags) if flags else None
            ev_id = _insert(db, scoring.TABLES[subject], row)
            if subject in ("ENG", "SCI"):
                for c in it.get("criteria") or []:
                    if not c:
                        continue
                    if subject == "ENG":
                        db.student.execute(
                            "INSERT INTO english_criteria(evidence_id, criterion, marks_awarded, marks_available, evidence_text, "
                            "interpretive, uncertain) VALUES (?,?,?,?,?,?,?)",
                            (ev_id, c.get("criterion"), c.get("marks_awarded"), c.get("marks_available"), c.get("evidence"),
                             int(bool(c.get("interpretive"))), int(bool(c.get("uncertain")))))
                    else:
                        db.student.execute(
                            "INSERT INTO science_criteria(evidence_id, criterion, marks_awarded, marks_available, evidence_text, "
                            "uncertain) VALUES (?,?,?,?,?,?)",
                            (ev_id, c.get("criterion"), c.get("marks_awarded"), c.get("marks_available"), c.get("evidence"),
                             int(bool(c.get("uncertain")))))
            stored += 1
            pending += int(bool(flags))
            db.student.execute(
                "INSERT INTO learning_events(session_id, student_id, lo_id, repository_item_key, event_type, outcome, "
                "hints_used, occurred_at, metadata_json) VALUES (?,?,?,?,?,?,?,?,?)",
                (session_id, student["student_id"], lo_id, it.get("question_key"), "question_attempt",
                 f"{row['accepted_marks_awarded']:g}/{row['accepted_marks_available']:g}" if row["accepted_marks_available"] else None,
                 it.get("support_level"), ts, json.dumps({"item_id": it.get("item_id"), "purpose": it.get("purpose")})))
        if subject == "ENG":
            for v in rep.get("vocabulary") or []:
                if v and v.get("term"):
                    db.student.execute(
                        "INSERT INTO english_vocabulary(session_id, lo_id, term, evidence_text, status, created_at) "
                        "VALUES (?,?,?,?,?,?)", (session_id, lo_by_code.get(v.get("lo_code")), v["term"], v.get("evidence"),
                                                 v.get("status") or "introduced", ts))
        for e in rep.get("errors_observed") or []:
            if not e or not e.get("lo_code") or e["lo_code"] not in lo_by_code:
                continue
            _merge_error(db, student["student_id"], lo_by_code[e["lo_code"]], session_id, e, ts)
        # A report attached later belongs to the time the session actually happened, not the upload time.
        late = bool(s.get("ended_without_report")) or s["status"] == "abandoned"
        end_ts = s["ended_at"] if (late and s.get("ended_at")) else ts
        # Time: reported active minutes preferred; otherwise capped wall clock, labelled as an estimate.
        if rep.get("duration_minutes") is not None:
            secs, basis = int(rep["duration_minutes"] * 60), "reported"
        elif s.get("started_at"):
            secs = int(min(max(0, (datetime.fromisoformat(end_ts) - datetime.fromisoformat(s["started_at"])).total_seconds()),
                           3 * 3600))
            basis = "estimated_wall_clock"
        else:
            secs, basis = 0, "unknown"
        share = secs // max(1, len(affected))
        for lo in affected:
            db.student.execute(
                "UPDATE student_lo_progress SET activity_count=activity_count+1, total_time_seconds=total_time_seconds+?, "
                "last_activity_at=MAX(COALESCE(last_activity_at, ''), ?) WHERE student_id=? AND lo_id=?",
                (share, end_ts, student["student_id"], lo))
        acts = rep.get("activities") or []
        planned = [a for a in s["plan"]]
        unfinished = [a for a in acts if a and a.get("status") in ("partial", "not_started")]
        deviations = {
            "skipped_in_app": [a["id"] for a in planned if a.get("skip")],
            "reported_status": {a.get("activity_id"): a.get("status") for a in acts if a},
            "reported_order": [a.get("activity_id") for a in acts if a],
            "planned_order": [a["id"] for a in planned if not a.get("skip")],
        }
        status = "partial" if (unfinished or provisional) else "completed"
        db.student.execute(
            "UPDATE learning_sessions SET status=?, ended_at=?, total_time_seconds=?, time_basis=?, summary_json=?, "
            "deviations_json=?, started_at=COALESCE(started_at, ?), report_attached_at=?, report_attached_late=?, "
            "updated_at=? WHERE session_id=?",
            (status, end_ts, secs, basis, json.dumps(rep.get("summary") or {}), json.dumps(deviations), ts, ts, int(late),
             ts, session_id))
        if provisional or skipped_err:
            desc = ("Report still failed validation after the correction limit; usable items were saved as provisional "
                    "evidence awaiting review." if provisional else "Some report items could not be linked and were not saved.")
            if skipped_err:
                desc += f" Items not saved: {', '.join(str(x) for x in skipped_err)}."
            db.student.execute("INSERT INTO report_issues(session_id, submission_id, description, created_at) VALUES (?,?,?,?)",
                               (session_id, submission_id, desc, ts))
        db.student.execute("DELETE FROM session_drafts WHERE session_id=?", (session_id,))
        for lo in affected:
            scoring.recompute_lo(db, student["student_id"], lo)
    return session_summary(db, session_id)


def _b(v):
    return None if v is None else int(bool(v))


def _insert(db: Database, table: str, row: dict) -> int:
    cols = list(row.keys())
    return db.student.execute(f"INSERT INTO {table}({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                              [row[c] for c in cols]).lastrowid


def _merge_error(db: Database, student_id: str, lo_id: int, session_id: int, e: dict, ts: str) -> None:
    etype = (e.get("error_type") or "unspecified").strip().lower()
    existing = db.student.execute(
        "SELECT error_id, recurrence_count FROM student_error_log WHERE student_id=? AND lo_id=? AND lower(error_type)=? "
        "AND status IN ('open','monitoring') ORDER BY error_id DESC LIMIT 1", (student_id, lo_id, etype)).fetchone()
    if existing:
        db.student.execute("UPDATE student_error_log SET recurrence_count=recurrence_count+1, last_seen_at=?, "
                           "description=?, status='open' WHERE error_id=?",
                           (ts, e.get("description") or "", existing["error_id"]))
    else:
        db.student.execute(
            "INSERT INTO student_error_log(student_id, lo_id, session_id, report_item_id, error_type, description, "
            "diagnosis_status, first_seen_at, last_seen_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (student_id, lo_id, session_id, e.get("item_id"), etype, e.get("description") or "",
             e.get("diagnosis_status") or "uncertain", ts, ts))


# ---------------------------------------------------------------- summaries
def session_summary(db: Database, session_id: int) -> dict:
    """End-of-session summary (Decision 20B): practised, evidence, gaps, next action."""
    s = get_session(db, session_id)
    rows = scoring.evidence_rows(db, s["subject_code"], session_id=session_id)
    rep = json.loads(s["summary_json"] or "{}")
    per_lo = []
    for o in s["objectives"]:
        lr = [r for r in rows if r["lo_id"] == o["lo_id"]]
        acc = [r for r in lr if r["review_status"] == "accepted" and (r["available"] or 0) > 0]
        aw = sum(r["awarded"] or 0 for r in acc)
        av = sum(r["available"] or 0 for r in acc)
        prog = curriculum.objective(db, lo_id=o["lo_id"]) or {}
        per_lo.append({"lo_code": o["lo_code"], "lo_text": o["lo_text"], "awarded": aw, "available": av,
                       "pct": (100 * aw / av) if av else None, "pending": sum(1 for r in lr if r["review_status"] == "pending_review"),
                       "independent": sum(1 for r in acc if r["support_level"] == "independent"),
                       "status": prog.get("status"), "mastery": prog.get("mastery_stage"),
                       "status_reason": prog.get("status_reason")})
    issues = [dict(r) for r in db.student.execute("SELECT * FROM report_issues WHERE session_id=?", (session_id,))]
    return {"session_ref": s["session_ref"], "status": s["status"], "practised": rep.get("practised"),
            "strengths": rep.get("strengths"), "gaps": rep.get("gaps"), "next_step_ai": rep.get("next_step"),
            "objectives": per_lo, "items": len(rows), "issues": issues,
            "minutes": round((s["total_time_seconds"] or 0) / 60), "time_basis": s["time_basis"]}


def list_sessions(db: Database, subject: str | None = None, status: str | None = None, lo_code: str | None = None,
                  since: str | None = None, until: str | None = None, ref: str | None = None) -> list[dict]:
    """Search prior sessions by date, subject, objective, status and reference (190B)."""
    sql = ("SELECT s.*, sub.subject_code, sub.subject_name, "
           "(SELECT group_concat(lo.lo_code, ', ') FROM session_objectives so JOIN learning_objectives lo ON lo.lo_id=so.lo_id "
           " WHERE so.session_id=s.session_id) AS lo_codes FROM learning_sessions s JOIN subjects sub ON sub.subject_id=s.subject_id "
           "WHERE 1=1")
    args: list = []
    if subject:
        sql += " AND sub.subject_code=?"
        args.append(subject)
    if status == "missing_report":
        sql += (" AND s.ended_without_report=1 AND s.status='awaiting_report' "
                "AND NOT EXISTS (SELECT 1 FROM accepted_reports a WHERE a.session_id=s.session_id)")
    elif status:
        sql += " AND s.status=?"
        args.append(status)
    if lo_code:
        sql += (" AND EXISTS (SELECT 1 FROM session_objectives so JOIN learning_objectives lo ON lo.lo_id=so.lo_id "
                "WHERE so.session_id=s.session_id AND lo.lo_code LIKE ?)")
        args.append(f"%{lo_code}%")
    if since:
        sql += " AND s.created_at >= ?"
        args.append(since)
    if until:
        sql += " AND s.created_at <= ?"
        args.append(until + " 23:59:59" if len(until) == 10 else until)
    if ref:
        sql += " AND s.session_ref LIKE ?"
        args.append(f"%{ref}%")
    sql += " ORDER BY s.created_at DESC"
    return [dict(r) for r in db.student.execute(sql, args)]


# ------------------------------------------------------------ evidence review
def pending_evidence(db: Database) -> list[dict]:
    out = []
    for subj, t in scoring.TABLES.items():
        for r in db.student.execute(
                f"SELECT e.*, s.session_ref, lo.lo_code FROM {t} e JOIN learning_sessions s ON s.session_id=e.session_id "
                f"LEFT JOIN learning_objectives lo ON lo.lo_id=e.lo_id WHERE e.is_current=1 AND "
                f"(e.review_status='pending_review' OR (e.item_authoritative=0 AND e.review_status='accepted' "
                f"AND e.purpose='assessment' AND e.support_level='independent'))"
                f" ORDER BY e.created_at"):
            d = dict(r)
            d["subject"] = subj
            d["flags"] = json.loads(d.get("flags_json") or "[]")
            if d["review_status"] == "accepted":
                d["flags"] = ["assessment item is not authoritative yet - approve it to let it count towards mastery"]
                d["queue"] = "authority"
            else:
                d["queue"] = "pending"
            out.append(d)
    out.sort(key=lambda d: (d["queue"] != "pending", d["created_at"]))
    return out


def evidence_detail(db: Database, subject: str, evidence_id: int) -> dict:
    t = scoring.TABLES[subject]
    r = db.student.execute(f"SELECT e.*, s.session_ref, lo.lo_code, lo.lo_text FROM {t} e JOIN learning_sessions s "
                           f"ON s.session_id=e.session_id LEFT JOIN learning_objectives lo ON lo.lo_id=e.lo_id "
                           f"WHERE e.evidence_id=?", (evidence_id,)).fetchone()
    d = dict(r)
    d["subject"] = subject
    if subject == "ENG":
        d["criteria"] = [dict(c) for c in db.student.execute("SELECT * FROM english_criteria WHERE evidence_id=?", (evidence_id,))]
    elif subject == "SCI":
        d["criteria"] = [dict(c) for c in db.student.execute("SELECT * FROM science_criteria WHERE evidence_id=?", (evidence_id,))]
    if d.get("question_key"):
        item = repository.get_item(db, item_key=d["question_key"], current=False)
        d["repo_item"] = item
        d["mark_scheme"] = repository.bundle_mark_scheme(db, item) if item else None
    d["history"] = [dict(h) for h in db.student.execute(
        "SELECT * FROM evidence_reviews WHERE subject_code=? AND (evidence_id=? OR new_evidence_id=?) ORDER BY review_id",
        (subject, evidence_id, evidence_id))]
    return d


def review_evidence(db: Database, subject: str, evidence_id: int, decision: str, reviewer: str, reason: str,
                    corrected_awarded: float | None = None, approve_item: bool = False,
                    bloom: str | None = None) -> int:
    """decision: accept | correct | reject. Creates a new version; never overwrites (156B, 115B)."""
    if decision in ("correct", "reject") and not reason.strip():
        raise SessionError("Please give a reason for this decision.")
    t = scoring.TABLES[subject]
    old = db.student.execute(f"SELECT * FROM {t} WHERE evidence_id=?", (evidence_id,)).fetchone()
    if not old:
        raise SessionError("Evidence not found.")
    old = dict(old)
    if not old["is_current"]:
        raise SessionError("This evidence has already been superseded by a newer version.")
    new = {k: v for k, v in old.items() if k != "evidence_id"}
    new.update(version_no=old["version_no"] + 1, previous_evidence_id=evidence_id, is_current=1, created_at=now_iso())
    if decision == "accept":
        new["review_status"] = "accepted"
        new["uncertain"] = 0
    elif decision == "reject":
        new["review_status"] = "rejected"
    elif decision == "correct":
        if corrected_awarded is None or corrected_awarded < 0 or corrected_awarded > (old["accepted_marks_available"] or 0):
            raise SessionError(f"Corrected marks must be between 0 and {old['accepted_marks_available'] or 0:g}.")
        new["accepted_marks_awarded"] = float(corrected_awarded)
        new["review_status"] = "accepted"
        new["uncertain"] = 0
    else:
        raise SessionError(f"Unknown decision {decision}")
    if approve_item:
        new["item_authoritative"] = 1
    if bloom:
        new["bloom_level"] = bloom
        new["bloom_basis"] = "reviewer"
    student = curriculum.get_student(db)
    with db.tx(db.student):
        db.student.execute(f"UPDATE {t} SET is_current=0 WHERE evidence_id=?", (evidence_id,))
        new_id = _insert(db, t, new)
        if subject == "ENG":
            db.student.execute("INSERT INTO english_criteria(evidence_id, criterion, marks_awarded, marks_available, "
                               "evidence_text, interpretive, uncertain) SELECT ?, criterion, marks_awarded, marks_available, "
                               "evidence_text, interpretive, 0 FROM english_criteria WHERE evidence_id=?", (new_id, evidence_id))
        elif subject == "SCI":
            db.student.execute("INSERT INTO science_criteria(evidence_id, criterion, marks_awarded, marks_available, "
                               "evidence_text, uncertain) SELECT ?, criterion, marks_awarded, marks_available, evidence_text, 0 "
                               "FROM science_criteria WHERE evidence_id=?", (new_id, evidence_id))
        db.student.execute(
            "INSERT INTO evidence_reviews(subject_code, evidence_id, new_evidence_id, decision, reviewer, reason, prior_json, "
            "new_json, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (subject, evidence_id, new_id, decision + (" + approved item" if approve_item else ""), reviewer, reason,
             json.dumps({k: old[k] for k in ("review_status", "accepted_marks_awarded", "item_authoritative", "bloom_level")}),
             json.dumps({k: new[k] for k in ("review_status", "accepted_marks_awarded", "item_authoritative", "bloom_level")}),
             now_iso()))
        if old["lo_id"]:
            scoring.recompute_lo(db, student["student_id"], old["lo_id"])
    return new_id


def report_issues(db: Database, status: str | None = "open") -> list[dict]:
    sql = ("SELECT i.*, s.session_ref, sub.subject_code FROM report_issues i JOIN learning_sessions s ON s.session_id=i.session_id "
           "JOIN subjects sub ON sub.subject_id=s.subject_id")
    args = []
    if status:
        sql += " WHERE i.status=?"
        args.append(status)
    return [dict(r) for r in db.student.execute(sql + " ORDER BY i.created_at DESC", args)]


def resolve_issue(db: Database, issue_id: int, status: str, resolution: str) -> None:
    db.student.execute("UPDATE report_issues SET status=?, resolution=?, resolved_at=? WHERE issue_id=?",
                       (status, resolution, now_iso(), issue_id))


def record_teacher_decision(db: Database, lo_id: int, decided_status: str, reason: str, reviewer: str) -> None:
    """148B/145B: stored separately from the calculated status; neither erases the other."""
    student = curriculum.get_student(db)
    calc = db.student.execute("SELECT status FROM student_lo_progress WHERE student_id=? AND lo_id=?",
                              (student["student_id"], lo_id)).fetchone()
    with db.tx(db.student):
        db.student.execute("UPDATE status_overrides SET active=0 WHERE student_id=? AND lo_id=?", (student["student_id"], lo_id))
        db.student.execute(
            "INSERT INTO status_overrides(student_id, lo_id, calculated_status, decided_status, reason, reviewer, created_at) "
            "VALUES (?,?,?,?,?,?,?)", (student["student_id"], lo_id, calc[0] if calc else None, decided_status, reason,
                                       reviewer, now_iso()))


def teacher_decisions(db: Database, lo_id: int) -> list[dict]:
    return [dict(r) for r in db.student.execute("SELECT * FROM status_overrides WHERE lo_id=? ORDER BY created_at DESC", (lo_id,))]


# ------------------------------------------------------------------ wellbeing
def wellbeing_warnings(db: Database, settings: Settings, now: datetime | None = None) -> list[str]:
    """Master Plan s8.1: rest day, curfew and breaks. Warnings only; the student decides."""
    wb = settings.get("wellbeing") or {}
    if not wb.get("enabled", True):
        return []
    now = now or datetime.now()
    out = []
    days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    if now.weekday() == int(wb.get("rest_day", 6)):
        out.append(f"Today ({days[now.weekday()]}) is the planned rest day.")
    try:
        hh, mm = (int(x) for x in str(wb.get("curfew", "21:00")).split(":"))
        if (now.hour, now.minute) >= (hh, mm):
            out.append(f"It is after {hh:02d}:{mm:02d}; sessions are planned to finish before then.")
    except ValueError:
        pass
    last = db.student.execute("SELECT MAX(ended_at) FROM learning_sessions WHERE ended_at IS NOT NULL").fetchone()[0]
    if last:
        gap = now - datetime.fromisoformat(last)
        brk = int(wb.get("break_minutes", 15))
        if timedelta(0) <= gap < timedelta(minutes=brk):
            out.append(f"The last session ended {int(gap.total_seconds() // 60)} minutes ago; a {brk}-minute break is planned between sessions.")
    week_ago = (now - timedelta(days=7)).isoformat(sep=" ")
    n = db.student.execute("SELECT COUNT(*) FROM learning_sessions WHERE created_at>=? AND status IN ('completed','partial')",
                           (week_ago,)).fetchone()[0]
    if n >= 12:
        out.append(f"{n} sessions in the last 7 days: 12 per week is the planned ceiling, not a target.")
    return out
