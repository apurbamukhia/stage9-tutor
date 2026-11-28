"""Weekly revision planner (v0.5.0).

A simple, explainable week plan: what to do each day, mixing new objectives with
revision that falls due. It is computed from the same evidence-based
recommendations the app already uses (pathway.recommend) - nothing is invented:

  * Past days show what was actually done (completed or partial sessions).
  * Today and the coming days get `sessions_per_day` slots (none on the rest day).
  * Revision checks are placed on the day they fall due (or today if overdue).
  * Remaining slots rotate through the subjects, taking each subject's next
    recommendation in priority order (repairs, confirmations, practice, new).
  * A mastery confirmation must happen on a later day than the provisional result.
  * An objective appears at most once in the week's plan.

The plan is recalculated whenever it is shown, so it adapts to new results.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from app.config import SUBJECTS, Settings
from app.core import curriculum, pathway
from app.db.connection import Database

DEFAULTS = {"enabled": True, "sessions_per_day": 2}

KIND = {  # recommendation action -> short label shown in the plan
    "Retention check": "Revise", "Targeted review": "Revise", "Diagnose prerequisite": "Fix a gap",
    "Short diagnostic": "Fix a gap", "Targeted tutoring": "Fix a gap", "Reassessment": "Confirm mastery",
    "Reassess on a later day": "Confirm mastery", "Practice": "Practise", "Tutoring": "Practise",
    "Start new objective": "New",
}


@dataclass
class PlanItem:
    day: date
    subject: str
    lo_id: int
    lo_code: str
    lo_text: str
    kind: str
    session_type: str
    reason: str
    done: bool = False


@dataclass
class DayPlan:
    day: date
    rest: bool = False
    past: bool = False
    items: list[PlanItem] = field(default_factory=list)
    sessions_done: int = 0

    @property
    def is_today(self) -> bool:
        return self.day == date.today()


def config(settings: Settings) -> dict:
    return {**DEFAULTS, **(settings.get("planner") or {})}


def _rest_day(settings: Settings) -> int | None:
    wb = settings.get("wellbeing") or {}
    return int(wb.get("rest_day", 6)) if wb.get("enabled", True) else None


def _sessions_by_day(db: Database, start: date, end: date) -> dict[date, list[dict]]:
    out: dict[date, list[dict]] = {}
    for r in db.student.execute(
            "SELECT s.session_id, sub.subject_code, s.session_type, COALESCE(s.started_at, s.created_at) AS at, "
            "GROUP_CONCAT(so.lo_id) AS lo_ids FROM learning_sessions s "
            "JOIN subjects sub ON sub.subject_id=s.subject_id "
            "LEFT JOIN session_objectives so ON so.session_id=s.session_id AND so.role='primary' "
            "WHERE s.status IN ('completed','partial') AND date(COALESCE(s.started_at, s.created_at)) BETWEEN ? AND ? "
            "GROUP BY s.session_id", (start.isoformat(), end.isoformat())):
        d = datetime.fromisoformat(r["at"]).date()
        out.setdefault(d, []).append(dict(r))
    return out


def _revision_due(db: Database, subject: str, until: date) -> list[tuple[date, dict]]:
    """Mastered objectives whose retrieval check is due now or falls due by `until`."""
    out = []
    for o in curriculum.objectives(db, subject):
        if o.get("retention_status") not in ("due", "scheduled") or not o.get("next_review_at"):
            continue
        try:
            due = datetime.fromisoformat(str(o["next_review_at"])).date()
        except ValueError:
            continue
        if o["retention_status"] == "due" or due <= until:
            out.append((due, o))
    return out


def week_plan(db: Database, settings: Settings, today: date | None = None) -> list[DayPlan]:
    today = today or date.today()
    cfg = config(settings)
    per_day = max(1, min(6, int(cfg.get("sessions_per_day", 2))))
    start = today - timedelta(days=today.weekday())          # Monday
    end = start + timedelta(days=6)
    rest = _rest_day(settings)
    done = _sessions_by_day(db, start, end)
    days = [DayPlan(start + timedelta(days=i)) for i in range(7)]
    for d in days:
        d.rest = rest is not None and d.day.weekday() == rest
        d.past = d.day < today
        d.sessions_done = len(done.get(d.day, []))
    if not curriculum.curriculum_loaded(db):
        return days

    used: set[int] = set()
    # Objectives worked on today count as done items and are not planned again this week.
    for s in done.get(today, []):
        for lo in (s["lo_ids"] or "").split(","):
            if lo:
                used.add(int(lo))
    today_plan = next(d for d in days if d.day == today)
    shown: set[int] = set()
    for s in done.get(today, []):
        lo_id = int((s["lo_ids"] or "0").split(",")[0] or 0)
        o = curriculum.objective(db, lo_id=lo_id) if lo_id and lo_id not in shown else None
        if o:
            shown.add(lo_id)
            today_plan.items.append(PlanItem(today, s["subject_code"], lo_id, o["lo_code"], o["lo_text"], "Done",
                                             s["session_type"], "Completed today.", done=True))

    subjects = [c for c, _, _ in SUBJECTS if curriculum.objectives(db, c)]
    revision: list[tuple[date, str, dict]] = []
    queues: dict[str, list[dict]] = {}
    for code in subjects:
        for due, o in _revision_due(db, code, end):
            revision.append((max(due, today), code, o))
        queues[code] = [r for r in pathway.recommend(db, code, limit=12) if r["action"] != "Retention check"]
    revision.sort(key=lambda t: (t[0], t[2]["lo_code"]))

    open_days = [d for d in days if not d.past and not d.rest]
    for n, d in enumerate(open_days):
        slots = per_day - (d.sessions_done if d.day == today else 0)
        # 1) revision that is due by this day
        for item in list(revision):
            if slots <= 0:
                break
            due, code, o = item
            if due <= d.day and o["lo_id"] not in used:
                d.items.append(PlanItem(d.day, code, o["lo_id"], o["lo_code"], o["lo_text"], "Revise", "retrieval",
                                        f"Mastered earlier; a quick retrieval check is due {due:%d %b}."))
                used.add(o["lo_id"])
                revision.remove(item)
                slots -= 1
        # 2) rotate through subjects, starting with a different subject each day
        order = subjects[n % len(subjects):] + subjects[:n % len(subjects)] if subjects else []
        stalled = 0
        while slots > 0 and order and stalled < len(order):
            code = order.pop(0)
            order.append(code)
            q = queues.get(code) or []
            pick = None
            for r in q:
                if r["lo_id"] in used:
                    continue
                if r["action"] == "Reassess on a later day" and d.day <= today:
                    continue          # confirmation must be on a later day than the provisional result
                pick = r
                break
            if pick is None:
                stalled += 1
                continue
            stalled = 0
            q.remove(pick)
            used.add(pick["lo_id"])
            d.items.append(PlanItem(d.day, code, pick["lo_id"], pick["lo_code"], pick["lo_text"],
                                    KIND.get(pick["action"], pick["action"]), pick["session_type"], pick["reason"]))
            slots -= 1
    return days


def today_items(db: Database, settings: Settings) -> list[PlanItem]:
    return next((d.items for d in week_plan(db, settings) if d.is_today), [])
