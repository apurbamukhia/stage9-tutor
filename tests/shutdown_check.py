"""Starts the real app, closes it after a moment, and lets the caller time the exit.
Usage: python tests/shutdown_check.py normal|error|lock   (STAGE9_DATA_DIR must be set)"""
import os
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

import app.main as m  # noqa: E402

scenario = sys.argv[1]
keep = []
# No real message boxes in this test: each one is printed instead. A box during closing would block a
# real user, so the test fails if one appears after CLOSING.
def _box(kind):
    return staticmethod(lambda *a, **k: print(f"DIALOG ({kind}):", a[1] if len(a) > 1 else "?", flush=True)
                        or QMessageBox.Ok)


for _kind in ("warning", "information", "critical", "question"):
    setattr(QMessageBox, _kind, _box(_kind))
QMessageBox.exec = lambda self: print("DIALOG (exec):", self.windowTitle(), flush=True) or 0
print("STARTED", flush=True)


def act():
    try:
        _act()
    except Exception:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        sys.stdout.flush()
        os._exit(3)


def _act():
    print("WINDOW READY", flush=True)
    win = next(x for x in QApplication.topLevelWidgets() if x.__class__.__name__ == "MainWindow")
    for key in list(win.pages):          # visit every screen first, like a real session
        win.show_page(key)
    if scenario == "lock":               # another program holding the database open
        other = sqlite3.connect(os.path.join(os.environ["STAGE9_DATA_DIR"], "demo_student.db"))
        other.execute("BEGIN")
        other.execute("SELECT count(*) FROM learning_sessions").fetchone()
        keep.append(other)
    print("CLOSING", flush=True)
    win.close()
    if scenario == "error":              # a late query after the data is closed
        try:
            win.ctx.db.repo.execute("select 1")
        except Exception as exc:  # noqa: BLE001
            sys.excepthook(type(exc), exc, exc.__traceback__)


orig = QApplication.exec
QApplication.exec = lambda *a: (QTimer.singleShot(2500, act), orig())[1]
m.main()
print("NOT EXITED", flush=True)
