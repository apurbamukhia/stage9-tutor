"""Headless check of Kagay Jr Studio's command center (v0.16.3): starts the real Studio window with the web engine
on demo data, exercises Cockpit, Triage, Vault and Curriculum through the bridge, and saves screenshots.
Run: python tests/studio_smoke.py OUTDIR   (exit code 0 = passed; skipped if the web engine is missing)"""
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

from app import edition  # noqa: E402
from app.config import Paths, Settings  # noqa: E402
from app.core import demo  # noqa: E402
from app.db.connection import Database  # noqa: E402
from app.ui import webshell  # noqa: E402

if not webshell.AVAILABLE:
    print("SKIP: Qt WebEngine is not installed")
    sys.exit(0)

edition.EDITION = "studio"
out = Path(sys.argv[1] if len(sys.argv) > 1 else "studio_shots")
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
settings.set("display_name", "Owner")
db = Database(paths, demo=True)
db.open()
demo.load_demo(db, settings)

from app.ui.main_window import MainWindow, apply_theme  # noqa: E402
from app.ui.widgets import AppContext  # noqa: E402

apply_theme(app, settings)
ctx = AppContext(paths, settings, db)
win = MainWindow(ctx)
win.resize(1440, 900)
win.show()
failures = []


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
    wait(600)
    win.grab().save(str(out / f"{name}.png"))


check(win.web is not None and win.studio_web, "Studio uses the command center")
if win.web is None:
    sys.exit(1)
check(until(lambda: win.web_ready, 45), "page loaded and bridge connected")
check(until(lambda: js("document.querySelectorAll('.subj').length") == 3), "Cockpit shows three subject cards")
check(js("document.querySelectorAll('.cell').length") == 11, "one waffle square per syllabus point (demo: 11)")
check("Docs" in (js("document.querySelector('#pipe').innerText") or ""), "pipeline strip is filled")
check(not win._right.isVisible(), "no classic page over the command center")
shot("01-cockpit")

js("document.querySelector('.tab[data-view=triage]').click()")
check(until(lambda: js("document.querySelectorAll('.qi').length") >= 1), "Triage lists decisions")
check(until(lambda: js("!!document.querySelector('#sfoot .btn')")), "Triage shows the decision buttons")
shot("02-triage")
n_before = js("document.querySelectorAll('.qi').length")
js("document.querySelector('.pill[data-tfilter=verify]').click()")
until(lambda: js("!!document.querySelector('#sfoot [data-dec=approve]')"))
js("document.dispatchEvent(new KeyboardEvent('keydown', {key: 'a'}))")       # keyboard: Approve
check(until(lambda: js("document.querySelectorAll('.qi.verify').length") == 0, 10), "A approves the item")
check(db.repo.execute("SELECT COUNT(*) FROM lo_prerequisites WHERE status='proposed'").fetchone()[0] == 0,
      "the approval reached the repository")

js("document.querySelector('.tab[data-view=vault]').click()")
check(until(lambda: js("document.querySelectorAll('#vp tr.click').length") >= 1), "Vault lists the documents")
js("document.querySelector('#vp tr.click').click()")
check(until(lambda: js("!document.querySelector('#drawer').classList.contains('hidden')")), "a row opens the inspector")
shot("03-vault")
js("document.querySelector('[data-vmode=items]').click()")
check(until(lambda: js("document.querySelectorAll('#vp tbody tr').length") >= 1), "Items mode lists questions and mark schemes")

js("document.querySelector('.tab[data-view=curriculum]').click()")
check(until(lambda: js("document.querySelectorAll('.grp').length") >= 3), "Curriculum groups by strand")
js("document.querySelector('[data-point]').click()")
check(until(lambda: js("!document.querySelector('#pdrawer').classList.contains('hidden')")), "a syllabus point opens its links")
shot("04-curriculum")

from app.ui import studio_api  # noqa: E402
linked = next((p.lo_code for t in __import__("app.core.coverage", fromlist=["x"]).overview(db) for p in t.points if p.links), None)
check(linked is not None, "demo has a syllabus point with linked content")
js(f"openPoint({linked!r})")
check(until(lambda: js("document.querySelectorAll('#pdrawer [data-link]').length") > 0), "linked content can be clicked")
js("document.querySelector('#pdrawer [data-link]').click()")
check(until(lambda: js("!!document.querySelector('#viewer') && !document.querySelector('#viewer').classList.contains('hidden')")),
      "the viewer opens")
check(until(lambda: js("document.querySelector('#viewer .vtext') && document.querySelector('#viewer .vtext').textContent.length") > 0),
      "the viewer shows the item's own text")
shot("04b-viewer")
js("document.querySelector('[data-act=close-viewer]').click()")
check(until(lambda: js("document.querySelector('#viewer').classList.contains('hidden')")), "the viewer closes")

js("document.querySelector('#settings-btn').click()")
check(until(lambda: win._right.isVisible() and win.current == "settings"), "Settings opens under the header")
check(win._right.geometry().top() >= webshell.STUDIO_HEADER - 1, "classic pages sit below the header")
shot("05-settings")
js("document.querySelector('.tab[data-view=cockpit]').click()")
check(until(lambda: not win._right.isVisible()), "a tab brings the command center back")
win.show_page("home")
check(win.current == "overview" and not win._right.isVisible(), "learner pages still lead to the Cockpit")

errors = getattr(win.web.page(), "errors", [])
check(not errors, "no script errors" + (f": {errors[:3]}" if errors else ""))
win.shutdown()
import faulthandler  # noqa: E402
faulthandler.cancel_dump_traceback_later()
print("PASSED" if not failures else f"FAILED: {len(failures)}")
sys.exit(1 if failures else 0)
