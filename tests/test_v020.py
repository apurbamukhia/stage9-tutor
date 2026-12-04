"""Acceptance tests for version 0.2.0: repository delete, delayed reports, upgrade."""
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app.config import APP_VERSION, Paths, Settings
from app.core import backup, curriculum, demo, repository, sessions, upgrade
from app.core.prompts import default_plan
from app.db import connection as dbconn
from app.db.connection import Database

ROOT = Path(__file__).resolve().parents[1]


def _import(db, paths, settings, tmp_path, name, text, subject="MATH"):
    f = tmp_path / name
    f.write_text(text)
    return repository.import_file(db, paths, settings, f, {"title": name, "subject_code": subject,
                                                            "resource_role": "question", "source_type": "worksheet"})


def _session(db, settings, code="DEMO-M1.1", subject="MATH", provider="chatgpt"):
    o = curriculum.objective(db, lo_code=code)
    sid = sessions.create_session(db, subject, "tutoring", [o["lo_id"]], provider, default_plan(subject, "tutoring"))
    sessions.save_prompt(db, sid, sessions.generate_prompt(db, settings, sid))
    sessions.mark_started(db, sid)
    return sid


# ---------------------------------------------------- 1. upload and permanently delete
def test_1_upload_then_delete_permanently(env, tmp_path):
    db, paths, settings = env
    keep = _import(db, paths, settings, tmp_path, "keep.txt", "Question 1. Simplify 2^3 x 2^4 fully please. [2]\n" * 3)
    gone = _import(db, paths, settings, tmp_path, "accident.txt", "Wrong file uploaded by mistake, nothing useful here.\n" * 3)
    codes = {o["lo_code"] for o in curriculum.objectives(db)}
    for out, body in ((keep, "Simplify 2^3 x 2^4 fully please."), (gone, "Wrong file uploaded by mistake")):
        repository.apply_proposals(db, settings, out["source_id"], json.dumps({"items": [
            {"item_type": "question", "body_text": body, "confidence": "high",
             "mappings": [{"lo_code": "DEMO-M1.1", "bloom_level": "apply"}]}]}), codes)
    repository.add_note(db, "source", gone["source_key"], "uploaded by accident")
    # the kept source names the deleted one as its replacement - that link must just be cleared
    repository.set_source_status(db, keep["source_id"], lifecycle="retired", superseded_by=gone["source_id"])
    before_keep = repository.source_items(db, keep["source_id"], True)
    folder = paths.sources / gone["source_key"]
    assert folder.exists()

    usage = repository.source_usage(db, gone["source_id"])
    assert usage["items"] == 1 and usage["mappings"] == 1 and usage["replaces_others"] == 1
    repository.delete_source(db, paths, gone["source_id"], reason="test")

    assert not db.repo.execute("SELECT 1 FROM sources WHERE source_id=?", (gone["source_id"],)).fetchone()
    for table in ("content_items", "source_revisions"):
        assert db.repo.execute(f"SELECT COUNT(*) FROM {table} WHERE source_id=?", (gone["source_id"],)).fetchone()[0] == 0
    assert not db.repo.execute("SELECT 1 FROM notes WHERE entity_ref=?", (gone["source_key"],)).fetchone()
    assert not folder.exists()
    assert not repository.search(db, "uploaded by mistake")
    assert db.repo.execute("PRAGMA foreign_key_check").fetchall() == []
    # the other source is unchanged apart from the cleared replacement link
    assert repository.source_items(db, keep["source_id"], True) == before_keep
    k = db.repo.execute("SELECT * FROM sources WHERE source_id=?", (keep["source_id"],)).fetchone()
    assert k["lifecycle_status"] == "retired" and k["superseded_by"] is None
    assert (paths.sources / keep["source_key"]).exists()
    # the same file can be uploaded again afterwards (the duplicate check no longer matches it)
    again = _import(db, paths, settings, tmp_path, "accident.txt", "Wrong file uploaded by mistake, nothing useful here.\n" * 3)
    assert again["outcome"] == "new"


def test_1b_delete_keeps_student_history(env):
    db, paths, settings = env
    sid = _session(db, settings)
    assert sessions.submit_report(db, settings, sid, demo.sample_report(db, sid)).accepted
    before = curriculum.objective(db, lo_code="DEMO-M1.1")
    src = repository.list_sources(db)[0]       # demo question set used in the session
    usage = repository.source_usage(db, src["source_id"])
    # v0.16.6: the session used the source as context (examples), not as questions
    assert usage["evidence_uses"] == 0 and usage["sessions"] >= 1
    repository.delete_source(db, paths, src["source_id"], reason="test")
    from app.core import scoring
    scoring.recompute_all(db, curriculum.get_student(db)["student_id"])
    after = curriculum.objective(db, lo_code="DEMO-M1.1")
    assert db.student.execute("SELECT COUNT(*) FROM math_evidence WHERE session_id=?", (sid,)).fetchone()[0] == 3
    assert (after["status"], after["mastery_stage"], after["latest_score_pct"]) == \
           (before["status"], before["mastery_stage"], before["latest_score_pct"])
    assert sessions.evidence_detail(db, "MATH", db.student.execute(
        "SELECT evidence_id FROM math_evidence LIMIT 1").fetchone()[0])["question_text"]


# ------------------------------------------------- 2. archive and deactivate as before
def test_2_archive_deactivate_reactivate(env, tmp_path):
    db, paths, settings = env
    a = _import(db, paths, settings, tmp_path, "a.txt", "Alpha resource text for archiving checks.\n" * 3)
    b = _import(db, paths, settings, tmp_path, "b.txt", "Beta resource text for deactivation checks.\n" * 3)
    repository.set_source_status(db, a["source_id"], lifecycle="retired", superseded_by=b["source_id"])
    repository.set_source_status(db, b["source_id"], lifecycle="excluded")
    assert {s["source_id"] for s in repository.list_sources(db, lifecycle="retired")} == {a["source_id"]}
    assert {s["source_id"] for s in repository.list_sources(db, lifecycle="excluded")} == {b["source_id"]}
    assert a["source_id"] not in {s["source_id"] for s in repository.list_sources(db)}
    # archived/deactivated sources keep their data
    assert repository.source_items(db, a["source_id"], True)
    repository.set_source_status(db, b["source_id"], lifecycle="active")
    assert b["source_id"] in {s["source_id"] for s in repository.list_sources(db)}


# ---------------------------------------- 3-6. end without report, reopen, upload later
def test_3_to_6_delayed_report(env):
    db, paths, settings = env
    sid = _session(db, settings)
    other = _session(db, settings, "DEMO-S1.1", "SCI", "gemini")
    started = (datetime.now() - timedelta(days=2)).replace(microsecond=0).isoformat(sep=" ")
    db.student.execute("UPDATE learning_sessions SET started_at=? WHERE session_id=?", (started, sid))
    sessions.save_draft(db, sid, {"step": 3}, "partial paste")

    # 3. end without uploading the report
    sessions.end_without_report(db, sid)
    s = sessions.get_session(db, sid)
    assert s["status"] == "awaiting_report" and s["ended_without_report"] == 1 and s["ended_at"]
    ended_at = s["ended_at"]
    assert sid not in [x["session_id"] for x in sessions.unfinished_sessions(db)]
    assert sid in [x["session_id"] for x in sessions.missing_reports(db)]
    assert db.student.execute("SELECT COUNT(*) FROM math_evidence").fetchone()[0] == 0

    # 4. close the app and come back later
    db.close()
    db2 = Database(paths, demo=True)
    db2.open()
    try:
        # 5. locate the session and upload the missing report
        found = sessions.list_sessions(db2, status="missing_report")
        assert [x["session_id"] for x in found] == [sid]
        assert sessions.get_draft(db2, sid)["report_text"] == "partial paste"
        report = demo.sample_report(db2, sid)
        assert sessions.find_session_for_report(db2, report)["session_id"] == sid

        # a report for this session pasted into another session is refused and nothing is stored there
        wrong = sessions.submit_report(db2, settings, other, report)
        assert not wrong.accepted and wrong.belongs_to["session_id"] == sid
        assert db2.student.execute("SELECT COUNT(*) FROM report_submissions WHERE session_id=?", (other,)).fetchone()[0] == 0

        ok, _ = sessions.can_attach_report(db2, sid)
        assert ok
        res = sessions.submit_report(db2, settings, sid, report)
        assert res.accepted

        # 6. associated with the original session, dated to when it happened
        s = sessions.get_session(db2, sid)
        assert s["status"] == "completed" and s["report_attached_late"] == 1 and s["report_attached_at"]
        assert s["ended_at"] == ended_at and s["started_at"] == started
        rows = db2.student.execute("SELECT session_id FROM math_evidence").fetchall()
        assert rows and all(r[0] == sid for r in rows)
        acc = db2.student.execute("SELECT canonical_json FROM accepted_reports WHERE session_id=?", (sid,)).fetchone()
        assert json.loads(acc[0])["session_ref"] == s["session_ref"]
        assert sid not in [x["session_id"] for x in sessions.missing_reports(db2)]

        # duplicates: the same or a different report cannot be attached again
        again = sessions.submit_report(db2, settings, sid, report)
        assert again.already and not again.accepted
        assert not sessions.can_attach_report(db2, sid)[0]
        assert db2.student.execute("SELECT COUNT(*) FROM math_evidence WHERE session_id=?", (sid,)).fetchone()[0] == 3
    finally:
        db2.close()
        db.open()


def test_abandoned_session_needs_explicit_permission(env):
    db, _, settings = env
    sid = _session(db, settings)
    sessions.abandon_session(db, sid)
    rep = demo.sample_report(db, sid)
    assert not sessions.submit_report(db, settings, sid, rep).accepted
    assert sessions.submit_report(db, settings, sid, rep, allow_abandoned=True).accepted


# ------------------------------------------------------------------ 7. upgrade
def _v1_database(paths, monkeypatch):
    """Create databases exactly at schema v1 (what version 0.1.0 created)."""
    monkeypatch.setattr(dbconn, "STUDENT_MIGRATIONS", dbconn.STUDENT_MIGRATIONS[:1])
    monkeypatch.setattr(Database, "STUDENT_TARGET", 1)
    db = Database(paths, demo=False)
    db.open()
    return db


def test_7_upgrade_preserves_data_and_settings(tmp_path, monkeypatch):
    paths = Paths(tmp_path)
    paths.ensure()
    settings = Settings(paths.settings)
    settings.data.update({"display_name": "Aarav", "font_size": 14, "providers": {"MATH": "claude", "ENG": "claude",
                                                                                  "SCI": "chatgpt"}})
    settings.save()
    db = _v1_database(paths, monkeypatch)
    curriculum.load_curriculum(db, demo.DEMO_CURRICULUM)
    o = curriculum.objective(db, lo_code="DEMO-M1.1")
    sid = sessions.create_session(db, "MATH", "tutoring", [o["lo_id"]], "chatgpt", default_plan("MATH", "tutoring"))
    src = tmp_path / "w.txt"
    src.write_text("Worksheet text that must survive the upgrade unchanged.\n" * 3)
    repository.import_file(db, paths, settings, src, {"title": "Worksheet"})
    assert db.student.execute("PRAGMA user_version").fetchone()[0] == 1
    db.close()
    monkeypatch.undo()

    # first start of the new version
    db = Database(paths, demo=False)
    holder = {}
    db.open(pre_migration_backup=lambda: holder.setdefault(
        "b", backup.create_backup(db, paths, Settings(paths.settings), "pre-migration")))
    settings2 = Settings(paths.settings)
    info = upgrade.detect_and_record(db, settings2, True, holder.get("b"))
    try:
        assert db.student.execute("PRAGMA user_version").fetchone()[0] == Database.STUDENT_TARGET == 2
        assert info and info["from"] == "0.1.0" and info["to"] == APP_VERSION
        assert holder["b"].exists() and backup.verify_backup(holder["b"])[0]
        assert backup.read_manifest(holder["b"])["schema"]["student"] == 1
        assert sessions.get_session(db, sid)["ended_without_report"] == 0
        assert repository.list_sources(db)[0]["title"] == "Worksheet"
        assert len(curriculum.objectives(db)) == 11
        assert settings2.get("display_name") == "Aarav" and settings2.get("font_size") == 14
        assert settings2.get("providers")["MATH"] == "claude"
        assert settings2.get("last_run_version") == APP_VERSION
        # second start: no upgrade notice, no further migration
        db.close()
        db = Database(paths, demo=False)
        db.open()
        assert db.migration_notes == []
        assert upgrade.detect_and_record(db, Settings(paths.settings), True, None) is None
    finally:
        db.close()


@pytest.mark.skipif(not os.environ.get("STAGE9_BASELINE"), reason="set STAGE9_BASELINE to a 0.1.0 source folder")
def test_7b_upgrade_from_real_010_code(tmp_path):
    """Creates data with the actual 0.1.0 code, then opens it with this version."""
    data = tmp_path / "data"
    script = ROOT / "tests" / "upgrade_check.py"
    env = dict(os.environ, STAGE9_DATA_DIR=str(data), PYTHONPATH=os.environ["STAGE9_BASELINE"])
    subprocess.run([sys.executable, str(script), "create"], check=True, env=env, cwd=tmp_path)
    env["PYTHONPATH"] = str(ROOT)
    out = subprocess.run([sys.executable, str(script), "verify"], check=True, env=env, cwd=tmp_path,
                         capture_output=True, text=True)
    assert "UPGRADE OK" in out.stdout, out.stdout + out.stderr
