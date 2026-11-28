"""Next-objective recommendation (Decisions v1.14, v1.15, 19B, 112B, 141B).

Hybrid order, each candidate carrying a plain explanation:
  1. Repeated failure on an objective -> diagnose the lowest verified
     prerequisite gap supported by evidence (or a diagnostic on the
     objective itself if no verified prerequisite explains it), with a
     change of teaching approach.
  2. Conflicting evidence -> short diagnostic before any status change.
  3. Retention check due on a mastered objective.
  4. Latest assessment below 60% -> targeted tutoring on identified gaps.
  5. Provisional understanding -> fresh reassessment in a later session.
  6. Practising -> continued practice.
  7. Introduced -> tutoring.
  8. Next not-started objective in curriculum order.
Unverified prerequisites never block or reorder the pathway.
"""
from __future__ import annotations

from datetime import date, datetime

from app.core import curriculum, repository
from app.db.connection import Database, now_iso

WEAK = {"needs_review", "not_started", "introduced"}


def _lowest_gap(db: Database, by_code: dict, code: str, seen=None) -> str | None:
    """Walk verified prerequisites downwards; return the lowest weak one."""
    seen = seen or set()
    if code in seen:
        return None
    seen.add(code)
    for p in repository.prerequisites_for(db, code, verified_only=True):
        pc = p["prerequisite_lo_code"]
        info = by_code.get(pc)
        if not info:
            continue
        deeper = _lowest_gap(db, by_code, pc, seen)
        if deeper:
            return deeper
        if info["status"] in WEAK or (info["latest_score_pct"] is not None and info["latest_score_pct"] < 60):
            return pc
    return None


def recommend(db: Database, subject: str, limit: int = 6) -> list[dict]:
    los = curriculum.objectives(db, subject)
    if not los:
        return []
    by_code = {o["lo_code"]: o for o in los}
    today = date.today()
    last_assess: dict[int, date] = {}
    for r in db.student.execute(
            "SELECT so.lo_id, MAX(COALESCE(s.started_at, s.created_at)) FROM session_objectives so "
            "JOIN learning_sessions s ON s.session_id=so.session_id WHERE s.status IN ('completed','partial') "
            "GROUP BY so.lo_id"):
        if r[1]:
            last_assess[r[0]] = datetime.fromisoformat(r[1]).date()
    cands: list[dict] = []

    def add(o, action, session_type, reason, priority, approach=None, target=None):
        cands.append({"lo_id": o["lo_id"], "lo_code": o["lo_code"], "lo_text": o["lo_text"], "action": action,
                      "session_type": session_type, "reason": reason, "priority": priority,
                      "approach_change": approach, "for_lo_code": target})

    for o in los:
        st = o["status"] or "not_started"
        if st == "needs_review" and (o["consecutive_low"] or 0) >= 2:
            gap = _lowest_gap(db, by_code, o["lo_code"])
            approach = ("Earlier attempts on this objective were below 60% more than once. Use a different explanation, "
                        "simpler and more concrete examples, and check prerequisite skills before returning to it.")
            if gap:
                g = by_code[gap]
                add(g, "Diagnose prerequisite", "diagnosis",
                    f"Repeated difficulty on {o['lo_code']}. Verified prerequisite {gap} is also weak "
                    f"({(g['status'] or 'not_started').replace('_', ' ')}); fix it first, then return to {o['lo_code']}.",
                    10, approach, o["lo_code"])
            else:
                add(o, "Short diagnostic", "diagnosis",
                    f"Repeated results below 60% on {o['lo_code']}. No verified prerequisite explains it, so a short "
                    "diagnostic with a changed approach comes before more teaching.", 11, approach)
        elif o["conflict_flag"]:
            add(o, "Short diagnostic", "diagnosis",
                "Recent results conflict, so a short diagnostic is needed before the status changes.", 20)
        elif o["retention_status"] == "due":
            add(o, "Retention check", "retrieval",
                f"Mastery was confirmed; a retrieval check was due on {str(o['next_review_at'])[:10]}.", 30)
        elif o["retention_status"] == "declined":
            add(o, "Targeted review", "tutoring",
                "The last retention check was below 80%; historical mastery is kept, and a targeted review is recommended.", 32)
        elif st == "needs_review":
            add(o, "Targeted tutoring", "tutoring", o["status_reason"] or "Latest assessment below 60%.", 40)
        elif o["mastery_stage"] == "provisional":
            last = last_assess.get(o["lo_id"])
            if last and last >= today:
                add(o, "Reassess on a later day", "reassessment",
                    "Provisional understanding (80%+). Confirmation needs fresh questions in a session on a later day.", 75)
            else:
                add(o, "Reassessment", "reassessment",
                    "Provisional understanding (80%+). A fresh assessment with an unfamiliar-context item can confirm mastery.", 50)
        elif st == "practising":
            add(o, "Practice", "practice", o["status_reason"] or "Continue targeted practice.", 60)
        elif st == "introduced":
            add(o, "Tutoring", "tutoring", "Introduced but not yet independently demonstrated.", 65)
    nxt = [o for o in los if (o["status"] or "not_started") == "not_started"]
    for i, o in enumerate(nxt[:3]):
        add(o, "Start new objective", "tutoring", "Next objective in curriculum order that has not been started.", 70 + i)
    # Balance gaps with progression (112B): keep at least one new objective visible.
    cands.sort(key=lambda c: c["priority"])
    seen, out = set(), []
    for c in cands:
        if c["lo_id"] in seen:
            continue
        seen.add(c["lo_id"])
        out.append(c)
    if out and nxt and not any(c["action"] == "Start new objective" for c in out[:limit]):
        new = next(c for c in out if c["action"] == "Start new objective")
        out = out[:limit - 1] + [new]
    return out[:limit]


def record_choice(db: Database, student_id: str, subject: str, rec: dict | None, chosen_lo_id: int,
                  skip_reason: str | None) -> None:
    """Record whether the recommendation was followed (Decision 5C: skips are recorded with a reason)."""
    if not rec:
        return
    outcome = "accepted" if rec["lo_id"] == chosen_lo_id else "skipped"
    db.student.execute(
        "INSERT INTO recommendations(student_id, subject_code, lo_id, action, reason, outcome, chosen_lo_id, skip_reason, "
        "created_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (student_id, subject, rec["lo_id"], rec["action"], rec["reason"], outcome, chosen_lo_id,
         skip_reason if outcome == "skipped" else None, now_iso()))


def skipped_objectives(db: Database, student_id: str) -> list[dict]:
    return [dict(r) for r in db.student.execute(
        "SELECT r.*, lo.lo_code FROM recommendations r JOIN learning_objectives lo ON lo.lo_id=r.lo_id "
        "WHERE r.student_id=? AND r.outcome='skipped' ORDER BY r.created_at DESC LIMIT 50", (student_id,))]
