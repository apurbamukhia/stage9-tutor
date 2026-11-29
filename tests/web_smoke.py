"""Headless check of the new screens (v0.8.0): starts the real window with the web engine, waits for the
page, exercises Today and Learn through the bridge, and saves screenshots in both themes.
Run: python tests/web_smoke.py OUTDIR   (exit code 0 = passed; skipped if the web engine is missing)"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.pop("STAGE9_CLASSIC_UI", None)
os.environ["STAGE9_WEB_FLAGS"] = os.environ.get("STAGE9_WEB_FLAGS", "--disable-gpu" + (" --no-sandbox" if sys.platform != "win32" else ""))
tmp = tempfile.mkdtemp()
os.environ["STAGE9_DATA_DIR"] = tmp

from app.main import _prepare_web_engine  # noqa: E402

_prepare_web_engine()
from PySide6.QtCore import QEventLoop, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox  # noqa: E402

from app.config import Paths, Settings  # noqa: E402
from app.core import demo  # noqa: E402
from app.db.connection import Database  # noqa: E402
from app.ui import webshell  # noqa: E402

if not webshell.AVAILABLE:
    print("SKIP: Qt WebEngine is not installed")
    sys.exit(0)

out = Path(sys.argv[1] if len(sys.argv) > 1 else "web_shots")
out.mkdir(parents=True, exist_ok=True)
QMessageBox.information = staticmethod(lambda *a, **k: QMessageBox.Ok)
QMessageBox.warning = staticmethod(lambda *a, **k: QMessageBox.Ok)
QMessageBox.exec = lambda self: 0
QDialog.exec = lambda self: 0

app = QApplication(sys.argv)
app.setStyle("Fusion")
paths = Paths(Path(tmp))
paths.ensure()
settings = Settings(paths.settings)
settings.set("demo_mode", True)
settings.set("display_name", "Aarav")
settings.set("wellbeing", {"enabled": False, "rest_day": 6, "curfew": "21:00", "break_minutes": 15})
db = Database(paths, demo=True)
db.open()
demo.load_demo(db, settings)

from app.ui.main_window import MainWindow, apply_theme  # noqa: E402
from app.ui.widgets import AppContext  # noqa: E402

apply_theme(app, settings)
ctx = AppContext(paths, settings, db)
# v0.9.3: building the window must not put anything on screen (a parentless holder used to flash up as an
# empty "Stage 9 Tutor" window during start-up). Watch every window that is shown while it is built.
from PySide6.QtCore import QEvent, QObject  # noqa: E402
from PySide6.QtWidgets import QWidget  # noqa: E402


class _ShowWatch(QObject):
    seen: list = []

    def eventFilter(self, obj, ev):  # noqa: N802 - Qt name
        if ev.type() == QEvent.Show and isinstance(obj, QWidget) and obj.isWindow():
            self.seen.append(type(obj).__name__)
        return False


_watch = _ShowWatch()
app.installEventFilter(_watch)
win = MainWindow(ctx)
app.removeEventFilter(_watch)
early = _watch.seen
win.resize(1440, 920)
win.show()
failures = []
if early:
    print("FAIL windows shown while the main window was being built: " + ", ".join(early))
    failures.append("no windows flash during start-up")
else:
    print("ok   no windows flash during start-up")


def wait(ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def until(cond, secs=30):
    end = time.monotonic() + secs
    while time.monotonic() < end:
        if cond():
            return True
        wait(100)
    return False


def js(code):
    box = {}
    win.web.page().runJavaScript(code, 0, lambda v: box.setdefault("v", v))
    until(lambda: "v" in box, 10)
    return box.get("v")


def check(ok, what):
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        failures.append(what)


def shot(name):
    wait(700)                                 # let the entrance animation finish
    win.grab().save(str(out / f"{name}.png"))


check(win.web is not None, "web screens are in use")
if win.web is None:
    sys.exit(1)
check(until(lambda: win.web_ready, 45), "page loaded and bridge connected")
check(js("document.querySelectorAll('#side .nav').length") >= 5, "sidebar has the main sections")
check(until(lambda: js("!!document.querySelector('.rings')")), "Today shows the subject rings")
shot("01-today-dark")

js("document.querySelector('[data-nav=learn]').click()")
check(until(lambda: js("!!document.querySelector('.strands .strand')")), "Learn shows strand cards")
shot("02-learn-dark")
js("document.querySelector('.strands .strand').click()")
check(until(lambda: js("document.querySelectorAll('.cpill').length > 0")), "a strand opens its chapters")
js("var p=document.querySelector('.cpill'); p && p.click()")
check(until(lambda: js("document.querySelectorAll('.node').length > 0")), "a chapter shows its objectives")
js("var n=document.querySelector('.node'); n && n.click()")
check(until(lambda: js("!!document.querySelector('.detail .stats3')")), "an objective shows its detail")
shot("03-objective-dark")

# Switching to a classic page and back
js("document.querySelector('[data-nav=progress]').click()")
check(until(lambda: win._right.isVisible() and win.current == "progress"), "Progress opens beside the new sidebar")
shot("04-progress-dark")
js("document.querySelector('[data-nav=today]').click()")
check(until(lambda: not win._right.isVisible()), "back to Today hides the classic page")

# Light theme
js("document.querySelector('[data-act=theme]').click()")
check(until(lambda: settings.get("ui_theme") == "light"), "theme switch is saved")
check(until(lambda: js("document.body.classList.contains('t-light')")), "page switched to light")
shot("05-today-light")
js("document.querySelector('[data-nav=learn]').click()")
until(lambda: js("!!document.querySelector('.strands .strand')"))
js("document.querySelector('.strands .strand').click()")
until(lambda: js("document.querySelectorAll('.node').length > 0"))
js("var n=document.querySelector('.node'); n && n.click()")
until(lambda: js("!!document.querySelector('.detail .stats3')"))
shot("06-learn-light")

# Starting a session goes straight to the plan in the session page
js("var b=document.querySelector('.detail [data-start]'); b && b.click()")
check(until(lambda: win.current == "session" and win._right.isVisible()), "Start opens the session")
sp = win.pages["session"]
check(getattr(sp, "session_id", None) is not None, "the session was created")
shot("07-session-light")

errs = getattr(win.web.page(), "errors", [])
check(not errs, "no script errors" + (": " + "; ".join(errs[:3]) if errs else ""))
print(json.dumps({"failures": failures}))
win.shutdown()
db.close()
os._exit(1 if failures else 0)
