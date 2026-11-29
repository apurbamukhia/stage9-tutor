"""Real upgrade check across versions.

  create  - run with the OLD app on PYTHONPATH: builds realistic data and records a fingerprint.
  verify  - run with the NEW app on PYTHONPATH: opens the same data through the normal
            startup path, checks nothing was lost, then uses the new features on it.
Both use STAGE9_DATA_DIR for the data folder.
"""
import json
import os
import sys
from pathlib import Path

DATA = Path(os.environ["STAGE9_DATA_DIR"])

STUDENT_TABLES = ["subjects", "curriculum_topics", "learning_objectives", "students", "student_lo_progress",
                  "learning_sessions", "session_objectives", "session_prompts", "report_submissions", "accepted_reports",
                  "learning_events", "math_evidence", "english_evidence", "science_evidence", "student_error_log",
                  "recommendations", "session_drafts"]
REPO_TABLES = ["sources", "source_revisions", "content_items", "item_mappings", "lo_prerequisites", "notes",
               "verification_events", "import_runs", "upload_records"]


def fingerprint(db):
    fp = {"student": {t: db.student.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in STUDENT_TABLES},
          "repo": {t: db.repo.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in REPO_TABLES}}
    fp["progress"] = [list(r) for r in db.student.execute(
        "SELECT lo_id, status, mastery_stage, latest_score_pct, activity_count FROM student_lo_progress ORDER BY lo_id")]
    fp["sessions"] = [list(r) for r in db.student.execute(
        "SELECT session_ref, status, started_at, ended_at FROM learning_sessions ORDER BY session_id")]
    fp["evidence"] = [list(r) for r in db.student.execute(
        "SELECT session_id, report_item_id, accepted_marks_awarded, review_status FROM math_evidence ORDER BY evidence_id")]
    return fp


def create():
    from app.config import APP_VERSION, Paths, Settings
    from app.core import demo, sessions
    from app.core.prompts import default_plan
    from app.db.connection import Database
    from app.core import curriculum, repository
    assert APP_VERSION == "0.1.0", f"create must run with the 0.1.0 code, got {APP_VERSION}"
    paths = Paths(DATA)
    paths.ensure()
    settings = Settings(paths.settings)
    settings.data.update({"display_name": "Aarav", "font_size": 15, "high_contrast": True,
                          "providers": {"MATH": "claude", "ENG": "gemini", "SCI": "chatgpt"},
                          "wellbeing": {"enabled": False, "rest_day": 5, "curfew": "20:30", "break_minutes": 10}})
    settings.save()
    db = Database(paths, demo=False)
    db.open()
    demo.load_demo(db, settings)          # real data set, filled with the sample curriculum and questions
    o = curriculum.objective(db, lo_code="DEMO-M1.1")
    done = sessions.create_session(db, "MATH", "tutoring", [o["lo_id"]], "chatgpt", default_plan("MATH", "tutoring"))
    sessions.save_prompt(db, done, sessions.generate_prompt(db, settings, done))
    sessions.mark_started(db, done)
    assert sessions.submit_report(db, settings, done, demo.sample_report(db, done)).accepted
    o2 = curriculum.objective(db, lo_code="DEMO-M2.1")
    openish = sessions.create_session(db, "MATH", "practice", [o2["lo_id"]], "chatgpt", default_plan("MATH", "practice"))
    sessions.save_prompt(db, openish, sessions.generate_prompt(db, settings, openish))
    sessions.mark_started(db, openish)
    sessions.save_draft(db, openish, {"step": 3}, "half-pasted report")
    f = DATA.parent / "worksheet.txt"
    f.write_text("Worksheet: forces and motion questions for practice.\n" * 5)
    repository.import_file(db, paths, settings, f, {"title": "Forces worksheet", "subject_code": "SCI"})
    repository.add_note(db, "objective", "DEMO-M1.1", "check index laws again")
    fp = fingerprint(db)
    db.close()
    (DATA.parent / "fingerprint.json").write_text(json.dumps(fp))
    (DATA.parent / "settings_before.json").write_text(paths.settings.read_text())
    print("created with", APP_VERSION)


def verify():
    from app.config import APP_VERSION, Paths, Settings
    from app.core import backup, demo, repository, sessions, upgrade
    from app.main import open_database
    paths = Paths(DATA)
    had_settings = paths.settings.exists()
    settings = Settings(paths.settings)
    db = open_database(paths, settings)          # the real startup path, including pre-migration backup
    assert db is not None
    info = upgrade.detect_and_record(db, settings, had_settings, getattr(db, "pre_migration_backup_path", None))
    assert info and info["from"] == "0.1.0" and info["to"] == APP_VERSION, info
    b = db.pre_migration_backup_path
    assert b and b.exists() and backup.verify_backup(b)[0], "pre-migration backup missing or invalid"
    assert db.student.execute("PRAGMA user_version").fetchone()[0] == 2
    before = json.loads((DATA.parent / "fingerprint.json").read_text())
    after = fingerprint(db)
    assert after == before, f"data changed by the upgrade:\nbefore={before}\nafter={after}"
    old = json.loads((DATA.parent / "settings_before.json").read_text())
    new = json.loads(paths.settings.read_text())
    for k, v in old.items():
        if k != "backup":
            assert new.get(k) == v, f"setting {k} changed: {v} -> {new.get(k)}"
    assert new["last_run_version"] == APP_VERSION
    # the new features work on upgraded data
    open_sid = db.student.execute("SELECT session_id FROM learning_sessions WHERE status='in_progress'").fetchone()[0]
    assert sessions.get_draft(db, open_sid)["report_text"] == "half-pasted report"
    sessions.end_without_report(db, open_sid)
    assert [s["session_id"] for s in sessions.missing_reports(db)] == [open_sid]
    assert sessions.submit_report(db, settings, open_sid, demo.sample_report(db, open_sid)).accepted
    ws = next(s for s in repository.list_sources(db) if s["title"] == "Forces worksheet")
    repository.delete_source(db, paths, ws["source_id"], reason="upgrade check")
    assert all(s["title"] != "Forces worksheet" for s in repository.list_sources(db))
    db.close()
    print("UPGRADE OK", info["from"], "->", info["to"], "backup", b.name)


if __name__ == "__main__":
    {"create": create, "verify": verify}[sys.argv[1]]()
