"""Student-data exports (Decisions 54B, 159B, 186B) and log export (25B).

Three levels, each explained before the file is created:
  summary  - objective progress and separate measures (CSV), readable report (HTML/PDF via the UI)
  detailed - plus every session and evidence item with verification labels (CSV files in a zip)
  full     - complete archive of both databases' student-related content as JSON,
             including exact prompts and raw pasted reports
"""
from __future__ import annotations

import csv
import io
import json
import zipfile
from datetime import datetime
from html import escape
from pathlib import Path

from app.config import APP_NAME, APP_VERSION, SUBJECT_NAMES
from app.core import curriculum, scoring
from app.db.connection import Database

LEVELS = {
    "summary": ("Summary", "Objective-level progress, mastery stage, retention and open weaknesses. "
                           "Contains the display name and learning results; no answers or prompts."),
    "detailed": ("Detailed evidence", "Everything in the summary plus every session and evidence item: questions, the "
                                      "student's answers and working, marks, feedback, verification and uncertainty labels."),
    "full": ("Full archive", "All student records as JSON, including the exact prompts copied to AI websites and the raw "
                             "reports pasted back. This is the most sensitive export - store it somewhere protected."),
}

LABELS = {"accepted": "accepted (counts)", "pending_review": "under review (does not count yet)",
          "rejected": "rejected (does not count)"}


def _csv(rows: list[dict], cols: list[str] | None = None) -> str:
    buf = io.StringIO()
    if not rows:
        return ""
    cols = cols or list(rows[0].keys())
    w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    w.writeheader()
    for r in rows:
        w.writerow({k: r.get(k) for k in cols})
    return buf.getvalue()


def preview_counts(db: Database) -> dict:
    c = {"objectives": db.student.execute("SELECT COUNT(*) FROM learning_objectives").fetchone()[0],
         "sessions": db.student.execute("SELECT COUNT(*) FROM learning_sessions").fetchone()[0],
         "prompts": db.student.execute("SELECT COUNT(*) FROM session_prompts").fetchone()[0],
         "submissions": db.student.execute("SELECT COUNT(*) FROM report_submissions").fetchone()[0]}
    c["evidence"] = sum(db.student.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in scoring.TABLES.values())
    return c


def progress_rows(db: Database, subject: str | None = None) -> list[dict]:
    out = []
    for o in curriculum.objectives(db, subject):
        rows = scoring.evidence_rows(db, o["subject_code"], lo_id=o["lo_id"])
        bloom = scoring.bloom_breakdown(rows)
        d = {"subject": o["subject_name"], "topic": o["topic_name"], "lo_code": o["lo_code"], "objective": o["lo_text"],
             "status": (o["status"] or "not_started").replace("_", " "), "mastery_stage": o["mastery_stage"],
             "latest_assessment_pct": _r(o["latest_score_pct"]), "independent_accuracy_pct": _r(o["overall_score_pct"]),
             "retention": o["retention_status"], "next_retrieval": o["next_review_at"],
             "items_under_review": o["pending_review_count"], "accepted_items": o["evidence_count"],
             "time_minutes": round((o["total_time_seconds"] or 0) / 60)}
        for k, v in bloom.items():
            d[f"bloom_{k}"] = "Not assessed" if v is None else f"{v:.0f}%"
        out.append(d)
    return out


def _r(v):
    return None if v is None else round(v, 1)


def evidence_export_rows(db: Database) -> list[dict]:
    out = []
    for subj in scoring.TABLES:
        for r in scoring.evidence_rows(db, subj, include_all=True):
            out.append({"subject": SUBJECT_NAMES[subj], "session_ref": r["session_ref"], "date": r["session_date"],
                        "lo_code": r.get("lo_code_reported"), "item_id": r["report_item_id"], "purpose": r["purpose"],
                        "support": r["support_level"],
                        "question": r.get("question_text") or r.get("task_instructions"),
                        "response": r.get("student_answer") or r.get("student_response"),
                        "working": r.get("student_working"),
                        "ai_marks": f"{r['ai_marks_awarded'] or 0:g}/{r['ai_marks_available'] or 0:g}",
                        "accepted_marks": f"{r['accepted_marks_awarded'] or 0:g}/{r['accepted_marks_available'] or 0:g}",
                        "verification": LABELS.get(r["review_status"], r["review_status"]),
                        "authoritative_item": "yes" if r["item_authoritative"] else "no",
                        "uncertain": "yes" if r["uncertain"] else "no",
                        "version": r["version_no"], "current": "yes" if r["is_current"] else "superseded",
                        "flags": "; ".join(json.loads(r.get("flags_json") or "[]"))})
    return out


def export(db: Database, level: str, dest: Path, subject: str | None = None) -> Path:
    dest = Path(dest)
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    explain = ("Labels: 'accepted (counts)' evidence is used in scores; 'under review' and 'rejected' evidence is not. "
               "These are learning indicators produced by this app, not official Cambridge grades.\n")
    if level == "summary":
        target = dest if dest.suffix == ".csv" else dest / f"stage9-progress-summary-{stamp}.csv"
        target.write_text(_csv(progress_rows(db, subject)), encoding="utf-8-sig")
        return target
    target = dest if dest.suffix == ".zip" else dest / f"stage9-{level}-export-{stamp}.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("README.txt", f"{APP_NAME} export ({LEVELS[level][0]}), app {APP_VERSION}, created {stamp}.\n"
                                 f"{LEVELS[level][1]}\n{explain}")
        z.writestr("progress.csv", _csv(progress_rows(db, subject)))
        sessions = [dict(r) for r in db.student.execute(
            "SELECT s.session_ref, sub.subject_name, s.session_type, s.provider, s.status, s.started_at, s.ended_at, "
            "s.total_time_seconds, s.time_basis, s.selection_reason FROM learning_sessions s JOIN subjects sub "
            "ON sub.subject_id=s.subject_id ORDER BY s.created_at")]
        z.writestr("sessions.csv", _csv(sessions))
        z.writestr("evidence.csv", _csv(evidence_export_rows(db)))
        errs = [dict(r) for r in db.student.execute(
            "SELECT lo.lo_code, e.error_type, e.description, e.diagnosis_status, e.status, e.recurrence_count, "
            "e.first_seen_at, e.last_seen_at FROM student_error_log e LEFT JOIN learning_objectives lo ON lo.lo_id=e.lo_id")]
        z.writestr("difficulties.csv", _csv(errs))
        if level == "full":
            tables = ["students", "student_lo_progress", "status_overrides", "learning_sessions", "session_objectives",
                      "session_prompts", "report_submissions", "accepted_reports", "report_issues", "learning_events",
                      "math_evidence", "english_evidence", "english_criteria", "english_vocabulary", "science_evidence",
                      "science_criteria", "evidence_reviews", "student_error_log", "recommendations"]
            full = {t: [dict(r) for r in db.student.execute(f"SELECT * FROM {t}")] for t in tables}
            z.writestr("full_archive.json", json.dumps(full, indent=1, default=str))
    return target


def progress_report_html(db: Database, subject: str | None = None, since: str | None = None,
                         until: str | None = None) -> str:
    """Readable report used on screen and for PDF export."""
    student = curriculum.get_student(db)
    subjects = [subject] if subject else list(SUBJECT_NAMES)
    parts = [f"<h1>Stage 9 progress report</h1><p>{escape(student.get('display_name') or 'Student')} &middot; "
             f"generated {datetime.now():%d %b %Y %H:%M}</p>",
             "<p><i>These are learning indicators from accepted evidence, not official Cambridge scores or grades. "
             "Evidence still under review is listed separately and does not change the figures.</i></p>"]
    for subj in subjects:
        s = scoring.summary(db, student["student_id"], subj, since, until)
        if not s["required_total"]:
            continue
        bs = s["by_status"]
        parts.append(f"<h2>{SUBJECT_NAMES[subj]}</h2>")
        parts.append("<table border='1' cellspacing='0' cellpadding='4'>"
                     f"<tr><th align='left'>Coverage</th><td>{s['started']} of {s['required_total']} required objectives started "
                     f"({bs['not_started']} not started, {bs['introduced']} introduced, {bs['practising']} practising, "
                     f"{bs['demonstrated_understanding']} demonstrated, {bs['needs_review']} need review)</td></tr>"
                     f"<tr><th align='left'>Demonstrated mastery</th><td>{s['confirmed']} confirmed, {s['provisional']} provisional "
                     f"(of {s['assessed']} assessed)</td></tr>"
                     f"<tr><th align='left'>Retention</th><td>{s['retained']} retained, {s['retention_due']} due for a check, "
                     f"{s['declined']} declined</td></tr>"
                     f"<tr><th align='left'>Under review</th><td>{s['under_review']} objective(s) have evidence awaiting review</td></tr>"
                     f"<tr><th align='left'>Open difficulties</th><td>{len(s['weaknesses'])}</td></tr></table>")
        rows = progress_rows(db, subj)
        parts.append("<h3>Objectives</h3><table border='1' cellspacing='0' cellpadding='3'><tr><th>Code</th><th>Status</th>"
                     "<th>Mastery</th><th>Latest assessment</th><th>Remember</th><th>Understand</th><th>Apply</th>"
                     "<th>Analyse</th><th>Evaluate</th><th>Create</th></tr>")
        for r in rows:
            pct = "Not assessed" if r["latest_assessment_pct"] is None else f"{r['latest_assessment_pct']:.0f}%"
            parts.append(f"<tr><td>{escape(r['lo_code'])}</td><td>{escape(r['status'])}</td><td>{r['mastery_stage']}</td>"
                         f"<td>{pct}</td>" + "".join(f"<td>{r['bloom_' + b]}</td>" for b in scoring.BLOOM_ORDER) + "</tr>")
        parts.append("</table>")
        if s["weaknesses"]:
            parts.append("<h3>Open difficulties</h3><ul>")
            for w in s["weaknesses"][:15]:
                parts.append(f"<li><b>{escape(w.get('lo_code') or '')}</b> {escape(w['description'])} "
                             f"<i>({w['diagnosis_status']}, seen {w['recurrence_count']}x)</i></li>")
            parts.append("</ul>")
    return "\n".join(parts)


def export_logs(log_dir: Path, dest: Path) -> Path:
    target = dest if dest.suffix == ".zip" else dest / f"stage9-logs-{datetime.now():%Y%m%d-%H%M}.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for f in log_dir.glob("app.log*"):
            z.write(f, f.name)
    return target
