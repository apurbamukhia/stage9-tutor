"""0.2.1: closing must never hang."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("scenario", ["normal", "error", "lock"])
def test_close_exits_promptly(tmp_path, scenario):
    data = tmp_path / "data"
    data.mkdir()
    from app.config import APP_VERSION
    # Mark the folder as already used by this version, so no "updated" message appears.
    (data / "settings.json").write_text(json.dumps({"demo_mode": True, "wellbeing": {"enabled": False},
                                                    "last_run_version": APP_VERSION}))
    env = dict(os.environ, STAGE9_DATA_DIR=str(data), QT_QPA_PLATFORM="offscreen")
    proc = subprocess.Popen([sys.executable, str(ROOT / "tests" / "shutdown_check.py"), scenario], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                            errors="replace")
    closed_at = None
    lines = []
    deadline = time.time() + 60
    for line in proc.stdout:
        lines.append(line)
        if line.startswith("CLOSING"):
            closed_at = time.time()
        if time.time() > deadline:
            break
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        pytest.fail("the app did not exit after closing:\n" + "".join(lines[-20:]))
    out = "".join(lines)
    if closed_at is None:
        log = data / "logs" / "app.log"
        pytest.fail(f"the test copy of the app stopped (exit code {proc.returncode}) before it reached the close "
                    f"step.\n--- its output ---\n{out[-4000:]}\n--- its log ---\n"
                    f"{log.read_text(encoding='utf-8', errors='replace')[-3000:] if log.exists() else '(no log)'}")
    elapsed = time.time() - closed_at
    assert proc.returncode == 0, out
    assert elapsed < 5, f"closing took {elapsed:.1f}s"
    assert "NOT EXITED" not in out
    assert "DIALOG" not in out.split("CLOSING", 1)[1], "a message box opened while closing"
    log = (data / "logs" / "app.log").read_text(encoding="utf-8", errors="replace")
    assert "Closing: databases closed" in log and "App closed (exit code 0)" in log
    # the data is intact and complete after the fast exit
    import sqlite3
    c = sqlite3.connect(data / "demo_student.db")
    assert c.execute("PRAGMA quick_check").fetchone()[0] == "ok"
    assert c.execute("SELECT COUNT(*) FROM learning_objectives").fetchone()[0] == 11
    c.close()


def test_upgrade_notice_from_020(tmp_path):
    from app.config import APP_VERSION, Paths, Settings
    from app.core import upgrade
    from app.db.connection import Database
    paths = Paths(tmp_path)
    paths.ensure()
    s = Settings(paths.settings)
    s.set("last_run_version", "0.2.0")
    db = Database(paths)
    db.open()
    try:
        info = upgrade.detect_and_record(db, s, True, None)
        assert info["from"] == "0.2.0" and info["to"] == APP_VERSION
        assert upgrade.detect_and_record(db, s, True, None) is None
    finally:
        db.close()


def test_studio_publishes_on_close_and_still_exits_promptly(tmp_path):
    """0.6.1: closing a Studio computer with new work updates the master folder first, without hanging."""
    data = tmp_path / "data"
    data.mkdir()
    master = tmp_path / "Stage9 Master"
    (master / "releases").mkdir(parents=True)
    from app.config import APP_VERSION
    (data / "settings.json").write_text(json.dumps({
        "demo_mode": False, "wellbeing": {"enabled": False}, "last_run_version": APP_VERSION,
        "updates": {"auto_check": False},
        "content": {"role": "studio", "folder": str(master), "auto_publish": True}}))
    env = dict(os.environ, STAGE9_DATA_DIR=str(data), QT_QPA_PLATFORM="offscreen")
    proc = subprocess.run([sys.executable, str(ROOT / "tests" / "shutdown_check.py"), "normal"], env=env,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90)
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out
    assert "NOT EXITED" not in out
    assert "DIALOG" not in out.split("CLOSING", 1)[-1], "a message box opened while closing"
    assert (master / "releases" / "stage9-content-v0001.zip.sha256").exists(), out
    log = (data / "logs" / "app.log").read_text(encoding="utf-8", errors="replace")
    assert "Automatic publish: content v1" in log and "App closed (exit code 0)" in log
