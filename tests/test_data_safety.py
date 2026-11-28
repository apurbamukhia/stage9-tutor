import sqlite3
import zipfile

import pytest

from app.config import Settings
from app.core import backup, curriculum, demo, export, sessions
from app.core.prompts import default_plan
from app.db.connection import Database, integrity_check


def test_backup_verify_restore_roundtrip(env):
    db, paths, settings = env
    o = curriculum.objective(db, lo_code="DEMO-M1.1")
    sid = sessions.create_session(db, "MATH", "tutoring", [o["lo_id"]], "chatgpt", default_plan("MATH", "tutoring"))
    sessions.save_prompt(db, sid, sessions.generate_prompt(db, settings, sid))
    sessions.submit_report(db, settings, sid, demo.sample_report(db, sid))
    b = backup.create_backup(db, paths, settings, "manual")
    assert backup.verify_backup(b)[0]
    # change data, then restore
    sessions.delete_session(db, sid)
    assert db.student.execute("SELECT COUNT(*) FROM learning_sessions").fetchone()[0] == 0
    safety, msg = backup.restore_backup(db, paths, settings, b)
    assert safety.exists()
    assert db.student.execute("SELECT COUNT(*) FROM learning_sessions").fetchone()[0] == 1


def test_corrupt_backup_rejected(env, tmp_path):
    db, paths, settings = env
    b = backup.create_backup(db, paths, settings, "manual")
    bad = tmp_path / "stage9-backup-bad.zip"
    with zipfile.ZipFile(b) as zin, zipfile.ZipFile(bad, "w") as zout:
        for n in zin.namelist():
            data = zin.read(n)
            if n == "student.db":
                data = data[:2000] + b"\x00garbage" + data[2010:]
            zout.writestr(n, data)
    ok, msg = backup.verify_backup(bad)
    assert not ok
    with pytest.raises(backup.BackupError):
        backup.restore_backup(db, paths, settings, bad)
    assert db.student.execute("SELECT COUNT(*) FROM learning_objectives").fetchone()[0] == 11


def test_retention_keeps_latest_14(env):
    db, paths, settings = env
    for _ in range(16):
        backup.create_backup(db, paths, settings, "auto")
    backup.create_backup(db, paths, settings, "manual")
    removed = backup.apply_retention(paths, settings, demo=True)
    assert len(removed) == 2
    left = list(paths.backups.glob("*auto*.zip"))
    assert len(left) == 14
    assert list(paths.backups.glob("*manual*.zip"))


def test_auto_backup_external_unavailable_reported(env, tmp_path):
    db, paths, settings = env
    b = dict(settings.get("backup"))
    b["external_dir"] = str(tmp_path / "missing_drive")
    settings.set("backup", b)
    msgs = backup.run_auto_backup(db, paths, settings)
    assert any("FAILED" in m for m in msgs)
    assert settings.get("backup")["last_success"]
    assert settings.get("backup")["last_failure_reason"]


def test_integrity_check_detects_corruption(tmp_path):
    p = tmp_path / "x.db"
    c = sqlite3.connect(p)
    c.execute("create table t(a)")
    c.executemany("insert into t values (?)", [("x" * 500,)] * 200)
    c.commit()
    c.close()
    raw = bytearray(p.read_bytes())
    raw[4096:4200] = b"\xff" * 104
    p.write_bytes(bytes(raw))
    ok, _ = integrity_check(p)
    assert not ok


def test_exports(env, tmp_path):
    db, paths, settings = env
    for level in ("summary", "detailed", "full"):
        out = export.export(db, level, tmp_path)
        assert out.exists() and out.stat().st_size > 0
    html = export.progress_report_html(db)
    assert "Not assessed" in html and "not official Cambridge" in html


def test_demo_and_real_files_are_separate(tmp_path):
    from app.config import Paths
    paths = Paths(tmp_path)
    paths.ensure()
    real = Database(paths, demo=False)
    real.open()
    d = Database(paths, demo=True)
    d.open()
    demo.load_demo(d, Settings(paths.settings))
    assert real.student.execute("SELECT COUNT(*) FROM learning_objectives").fetchone()[0] == 0
    assert d.repo_path != real.repo_path and d.student_path != real.student_path
    real.close()
    d.close()


def test_reopen_is_idempotent(env):
    db, paths, _ = env
    db.close()
    db2 = Database(paths, demo=True)
    assert db2.preflight() == []
    db2.open()
    assert db2.migration_notes == []
    assert db2.student.execute("PRAGMA user_version").fetchone()[0] == Database.STUDENT_TARGET
    db2.close()
    db.open()
