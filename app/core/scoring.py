"""Deterministic scoring and progress states (Spec s6, rule version mastery-rule/1).

Rule summary (product rules, not official Cambridge thresholds):
  * Only accepted evidence counts. Pending-review, rejected and superseded
    evidence never enters a confirmed score.
  * Objective % = accepted marks earned / accepted marks available over
    independent (unhinted) attempts. Hinted or worked-solution successes are
    instructional progress, not independent evidence.
  * A "qualifying assessment" is a session's set of accepted, independent,
    authoritative, certain items with purpose 'assessment' for the objective.
      < 60%  -> needs_review (revisit identified gaps)
      60-79% -> practising (targeted practice)
      >= 80% -> demonstrated_understanding, mastery provisional
  * Mastery is confirmed by a second qualifying assessment >= 80% on a later
    calendar day, with no questions shared with the first, that includes at
    least one item in an unfamiliar context.
  * After confirmation, retrieval probes are scheduled at 7, 14, 30, 60, 90
    days. A failed probe keeps the historical confirmation but flags decline.
  * Bloom's-level percentages are computed separately from verified mappings;
    a level with no valid evidence is 'Not assessed', never 0%.
  * Time spent is descriptive only.
"""
from __future__ import annotations

import hashlib
import re
from collections import OrderedDict
from datetime import datetime, timedelta

from app.config import MASTERY_RULE_VERSION
from app.db.connection import Database, now_iso

TABLES = {"MATH": "math_evidence", "ENG": "english_evidence", "SCI": "science_evidence"}
RETENTION_STEPS = [7, 14, 30, 60, 90]
BLOOM_ORDER = ["remember", "understand", "apply", "analyse", "evaluate", "create"]


def _qid(row: dict) -> str:
    key = row.get("question_key")
    if key:
        return "key:" + key
    text = row.get("question_text") or row.get("generated_text") or row.get("task_instructions") or ""
    norm = re.sub(r"\W+", " ", text.lower()).strip()
    return "txt:" + hashlib.sha1(norm.encode()).hexdigest()[:16]


def _date(s: str | None) -> datetime:
    return datetime.fromisoformat(s) if s else datetime.min


def evidence_rows(db: Database, subject: str, lo_id: int | None = None, session_id: int | None = None,
                  include_all: bool = False) -> list[dict]:
    """Normalised view over a subject's evidence table (subject models stay separate in storage)."""
    t = TABLES[subject]
    sql = (f"SELECT e.*, s.session_ref, s.session_type, s.provider, COALESCE(s.started_at, s.created_at) AS session_date "
           f"FROM {t} e JOIN learning_sessions s ON s.session_id=e.session_id WHERE 1=1")
    args: list = []
    if not include_all:
        sql += " AND e.is_current=1"
    if lo_id is not None:
        sql += " AND e.lo_id=?"
        args.append(lo_id)
    if session_id is not None:
        sql += " AND e.session_id=?"
        args.append(session_id)
    sql += " ORDER BY session_date, e.evidence_id"
    out = []
    for r in db.student.execute(sql, args):
        d = dict(r)
        d["subject"] = subject
        d["awarded"] = d.get("accepted_marks_awarded")
        d["available"] = d.get("accepted_marks_available")
        d["qid"] = _qid(d)
        d["eligible"] = (d["review_status"] == "accepted" and d["support_level"] == "independent"
                         and bool(d["item_authoritative"]) and not d["uncertain"] and (d["available"] or 0) > 0)
        out.append(d)
    return out


def _pct(rows) -> float | None:
    avail = sum(r["available"] or 0 for r in rows)
    if avail <= 0:
        return None
    return 100.0 * sum(r["awarded"] or 0 for r in rows) / avail


def _group_sessions(rows) -> list[dict]:
    groups: "OrderedDict[int, dict]" = OrderedDict()
    for r in rows:
        g = groups.setdefault(r["session_id"], {"session_id": r["session_id"], "session_ref": r["session_ref"],
                                                "date": _date(r["session_date"]), "rows": []})
        g["rows"].append(r)
    out = []
    for g in groups.values():
        g["pct"] = _pct(g["rows"])
        g["qids"] = {r["qid"] for r in g["rows"]}
        g["unfamiliar"] = any(r["unfamiliar_context"] for r in g["rows"])
        if g["pct"] is not None:
            out.append(g)
    out.sort(key=lambda g: g["date"])
    return out


def lo_subject(db: Database, lo_id: int) -> str:
    return db.student.execute(
        "SELECT s.subject_code FROM learning_objectives lo JOIN curriculum_topics t ON t.topic_id=lo.topic_id "
        "JOIN subjects s ON s.subject_id=t.subject_id WHERE lo.lo_id=?", (lo_id,)).fetchone()[0]


def bloom_breakdown(rows: list[dict]) -> dict[str, float | None]:
    out: dict[str, float | None] = {}
    for level in BLOOM_ORDER:
        lv = [r for r in rows if r["review_status"] == "accepted" and r["support_level"] == "independent"
              and r.get("bloom_level") == level and (r["available"] or 0) > 0]
        out[level] = _pct(lv) if lv else None
    return out


def evaluate(rows: list[dict], activity_count: int, now: datetime | None = None) -> dict:
    """Pure function: derive status fields for one objective from its evidence."""
    now = now or datetime.now()
    accepted = [r for r in rows if r["review_status"] == "accepted"]
    pending = sum(1 for r in rows if r["review_status"] == "pending_review")
    indep = [r for r in accepted if r["support_level"] == "independent" and (r["available"] or 0) > 0]
    overall = _pct(indep)
    assess = _group_sessions([r for r in accepted if r["eligible"] and r["purpose"] == "assessment"])
    res = {"status": "not_started", "mastery_stage": "none", "overall_score_pct": overall,
           "latest_score_pct": None, "provisional_at": None, "confirmed_at": None, "ever_confirmed": 0,
           "retention_status": "n/a", "retention_interval_days": None, "next_review_at": None,
           "consecutive_low": 0, "conflict_flag": 0, "pending_review_count": pending, "status_reason": "",
           "evidence_count": len(accepted), "last_evidence_at": max((r["session_date"] for r in accepted), default=None)}

    latest = assess[-1] if assess else None
    if latest:
        res["latest_score_pct"] = latest["pct"]
    low = 0
    for g in reversed(assess):
        if g["pct"] < 60:
            low += 1
        else:
            break
    res["consecutive_low"] = low
    if len(assess) >= 2:
        a, b = assess[-2], assess[-1]
        if abs(a["pct"] - b["pct"]) >= 40 and (b["date"] - a["date"]).days <= 14:
            res["conflict_flag"] = 1

    # Mastery confirmation pair search.
    confirmed_at = None
    for i, a in enumerate(assess):
        if a["pct"] < 80:
            continue
        for b in assess[i + 1:]:
            if b["pct"] >= 80 and b["date"].date() > a["date"].date() and not (a["qids"] & b["qids"]) and b["unfamiliar"]:
                confirmed_at = b["date"]
                break
        if confirmed_at:
            break
    first_prov = next((g["date"] for g in assess if g["pct"] >= 80), None)

    # Status from the latest qualifying assessment.
    if res["conflict_flag"]:
        res["status"] = "needs_review"
        res["status_reason"] = "Conflicting recent results: a short diagnostic is recommended before any status change."
    elif latest:
        if latest["pct"] < 60:
            res["status"] = "needs_review"
            res["status_reason"] = f"Latest assessment {latest['pct']:.0f}% (below 60%): revisit the identified gaps."
        elif latest["pct"] < 80:
            res["status"] = "practising"
            res["status_reason"] = f"Latest assessment {latest['pct']:.0f}% (60-79%): continue targeted practice."
        else:
            res["status"] = "demonstrated_understanding"
            res["status_reason"] = f"Latest assessment {latest['pct']:.0f}% (80% or above)."
    elif indep:
        res["status"] = "practising"
        res["status_reason"] = "Independent practice recorded; no qualifying assessment yet."
    elif accepted or activity_count or pending:
        res["status"] = "introduced"
        res["status_reason"] = "Introduced; no independent evidence yet." + (
            f" {pending} item(s) awaiting review." if pending else "")
    else:
        res["status_reason"] = "No activity recorded yet."

    if latest and latest["pct"] >= 80:
        res["mastery_stage"] = "provisional"
        res["provisional_at"] = (first_prov or latest["date"]).isoformat(sep=" ")
    if confirmed_at:
        res["ever_confirmed"] = 1
        res["confirmed_at"] = confirmed_at.isoformat(sep=" ")
        if latest and latest["pct"] >= 80 and not res["conflict_flag"]:
            res["mastery_stage"] = "confirmed"
            res["status_reason"] = "Mastery confirmed by a second, fresh assessment on a later day."
        elif res["mastery_stage"] != "provisional":
            res["status_reason"] += " Mastery was confirmed earlier; the latest result is weaker, so targeted review is scheduled."

    # Retention schedule after confirmation.
    if confirmed_at:
        retr = _group_sessions([r for r in accepted if r["eligible"] and r["purpose"] == "retrieval"
                                and _date(r["session_date"]) > confirmed_at])
        step = 0
        next_at = confirmed_at + timedelta(days=RETENTION_STEPS[0])
        state = "scheduled"
        for g in retr:
            if g["pct"] >= 80:
                state = "retained"
                step = min(step + 1, len(RETENTION_STEPS) - 1)
                next_at = g["date"] + timedelta(days=RETENTION_STEPS[step])
            else:
                state = "declined"
                step = 0
                next_at = g["date"] + timedelta(days=3)
        if state == "declined":
            res["status"] = "needs_review"
            res["mastery_stage"] = "provisional" if res["mastery_stage"] == "confirmed" else res["mastery_stage"]
            res["status_reason"] = ("Retention check below 80%. Historical mastery is kept on record; "
                                    "targeted review is recommended.")
        elif next_at <= now:
            state = "due"
        res["retention_status"] = state
        res["retention_interval_days"] = RETENTION_STEPS[step]
        res["next_review_at"] = next_at.replace(microsecond=0).isoformat(sep=" ")
    return res


def recompute_lo(db: Database, student_id: str, lo_id: int) -> dict:
    subject = lo_subject(db, lo_id)
    rows = evidence_rows(db, subject, lo_id=lo_id)
    prog = db.student.execute("SELECT activity_count FROM student_lo_progress WHERE student_id=? AND lo_id=?",
                              (student_id, lo_id)).fetchone()
    res = evaluate(rows, prog[0] if prog else 0)
    db.student.execute(
        "UPDATE student_lo_progress SET status=?, mastery_stage=?, latest_score_pct=?, overall_score_pct=?, "
        "provisional_at=?, confirmed_at=?, ever_confirmed=?, retention_status=?, retention_interval_days=?, "
        "next_review_at=?, consecutive_low=?, conflict_flag=?, pending_review_count=?, status_reason=?, "
        "evidence_count=?, last_evidence_at=?, rule_version=?, updated_at=? WHERE student_id=? AND lo_id=?",
        (res["status"], res["mastery_stage"], res["latest_score_pct"], res["overall_score_pct"], res["provisional_at"],
         res["confirmed_at"], res["ever_confirmed"], res["retention_status"], res["retention_interval_days"],
         res["next_review_at"], res["consecutive_low"], res["conflict_flag"], res["pending_review_count"],
         res["status_reason"], res["evidence_count"], res["last_evidence_at"], MASTERY_RULE_VERSION, now_iso(),
         student_id, lo_id))
    return res


def recompute_all(db: Database, student_id: str) -> None:
    for (lo_id,) in db.student.execute("SELECT lo_id FROM student_lo_progress WHERE student_id=?", (student_id,)).fetchall():
        recompute_lo(db, student_id, lo_id)


def refresh_due(db: Database, student_id: str) -> None:
    """Flip scheduled retention checks to 'due' when their date passes."""
    db.student.execute("UPDATE student_lo_progress SET retention_status='due' WHERE student_id=? AND "
                       "retention_status IN ('scheduled','retained') AND next_review_at <= ?", (student_id, now_iso()))


def summary(db: Database, student_id: str, subject: str | None = None, since: str | None = None,
            until: str | None = None) -> dict:
    """Separate measures - coverage, mastery, retention, weaknesses (v1.21).
    Never collapsed into one percentage."""
    sql = ("SELECT p.*, lo.required, s.subject_code FROM student_lo_progress p JOIN learning_objectives lo ON lo.lo_id=p.lo_id "
           "JOIN curriculum_topics t ON t.topic_id=lo.topic_id JOIN subjects s ON s.subject_id=t.subject_id "
           "WHERE p.student_id=? AND lo.active=1")
    args: list = [student_id]
    if subject:
        sql += " AND s.subject_code=?"
        args.append(subject)
    rows = [dict(r) for r in db.student.execute(sql, args)]
    req = [r for r in rows if r["required"]]
    by_status = {k: 0 for k in ("not_started", "introduced", "practising", "demonstrated_understanding", "needs_review")}
    for r in req:
        by_status[r["status"]] += 1
    out = {
        "required_total": len(req),
        "by_status": by_status,
        "started": len(req) - by_status["not_started"],
        "assessed": sum(1 for r in req if r["latest_score_pct"] is not None),
        "provisional": sum(1 for r in req if r["mastery_stage"] == "provisional"),
        "confirmed": sum(1 for r in req if r["mastery_stage"] == "confirmed"),
        "ever_confirmed": sum(1 for r in req if r["ever_confirmed"]),
        "retention_due": sum(1 for r in req if r["retention_status"] == "due"),
        "retained": sum(1 for r in req if r["retention_status"] == "retained"),
        "declined": sum(1 for r in req if r["retention_status"] == "declined"),
        "under_review": sum(1 for r in req if r["pending_review_count"] or r["conflict_flag"]),
        "time_seconds": sum(r["total_time_seconds"] or 0 for r in req),
    }
    esql = ("SELECT e.*, lo.lo_code FROM student_error_log e LEFT JOIN learning_objectives lo ON lo.lo_id=e.lo_id "
            "LEFT JOIN curriculum_topics t ON t.topic_id=lo.topic_id LEFT JOIN subjects s ON s.subject_id=t.subject_id "
            "WHERE e.student_id=? AND e.status IN ('open','monitoring')")
    eargs: list = [student_id]
    if subject:
        esql += " AND s.subject_code=?"
        eargs.append(subject)
    if since:
        esql += " AND e.last_seen_at >= ?"
        eargs.append(since)
    if until:
        esql += " AND e.first_seen_at <= ?"
        eargs.append(until)
    esql += " ORDER BY e.recurrence_count DESC, e.last_seen_at DESC"
    out["weaknesses"] = [dict(r) for r in db.student.execute(esql, eargs)]
    return out
