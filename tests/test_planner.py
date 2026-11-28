"""0.5.0: weekly revision planner."""
from datetime import date, datetime, timedelta

from app.core import curriculum, planner, sessions
from app.core.prompts import default_plan


def _wed():
    t = date.today()
    return t - timedelta(days=t.weekday()) + timedelta(days=2)      # Wednesday of this week


def test_week_has_seven_days_with_rest_day_and_slots(env):
    db, _, settings = env
    settings.set("wellbeing", {"enabled": True, "rest_day": 6, "curfew": "21:00", "break_minutes": 15})
    settings.set("planner", {"enabled": True, "sessions_per_day": 2})
    days = planner.week_plan(db, settings, today=_wed())
    assert len(days) == 7 and days[0].day.weekday() == 0
    assert days[6].rest and not days[6].items                      # Sunday rest day: nothing planned
    assert all(d.past and not d.items for d in days[:2])           # Mon/Tue already past
    for d in days[2:6]:
        assert 0 < len(d.items) <= 2


def test_no_objective_twice_and_subjects_mixed(env):
    db, _, settings = env
    days = planner.week_plan(db, settings, today=_wed())
    items = [i for d in days for i in d.items]
    assert len({i.lo_id for i in items}) == len(items)
    assert len({i.subject for i in items}) >= 2


def test_due_revision_is_placed_on_its_day(env):
    db, _, settings = env
    o = curriculum.objective(db, lo_code="DEMO-M1.2")
    friday = _wed() + timedelta(days=2)
    db.student.execute("UPDATE student_lo_progress SET retention_status='scheduled', mastery_stage='confirmed', "
                       "next_review_at=? WHERE lo_id=?", (friday.isoformat(), o["lo_id"]))
    days = planner.week_plan(db, settings, today=_wed())
    fri = next(d for d in days if d.day == friday)
    assert any(i.lo_code == "DEMO-M1.2" and i.kind == "Revise" for i in fri.items)
    assert not any(i.lo_code == "DEMO-M1.2" for d in days if d.day < friday for i in d.items)


def test_session_done_today_counts_and_is_not_replanned(env):
    db, _, settings = env
    o = curriculum.objective(db, lo_code="DEMO-M1.1")
    sid = sessions.create_session(db, "MATH", "tutoring", [o["lo_id"]], "chatgpt", default_plan("MATH", "tutoring"))
    db.student.execute("UPDATE learning_sessions SET status='completed', started_at=? WHERE session_id=?",
                       (datetime.now().isoformat(timespec="seconds"), sid))
    settings.set("planner", {"enabled": True, "sessions_per_day": 2})
    today = next(d for d in planner.week_plan(db, settings) if d.is_today)
    done = [i for i in today.items if i.done]
    assert len(done) == 1 and done[0].lo_code == "DEMO-M1.1"
    if not today.rest:
        assert len([i for i in today.items if not i.done]) <= 1
    later = [i for d in planner.week_plan(db, settings) if d.day > date.today() for i in d.items]
    assert all(i.lo_code != "DEMO-M1.1" for i in later)


def test_empty_curriculum_gives_empty_plan(empty_env):
    db, _, settings = empty_env
    days = planner.week_plan(db, settings)
    assert len(days) == 7 and not any(d.items for d in days)
