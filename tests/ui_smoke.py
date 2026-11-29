"""Offscreen UI smoke test: opens every page, runs a session end-to-end through
the widgets, and saves screenshots. Run: QT_QPA_PLATFORM=offscreen python tests/ui_smoke.py OUTDIR"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("STAGE9_CLASSIC_UI", "1")   # the classic pages; tests/web_smoke.py covers the new screens
tmp = tempfile.mkdtemp()
os.environ["STAGE9_DATA_DIR"] = tmp

from PySide6.QtWidgets import QApplication, QDialog, QMessageBox  # noqa: E402

from app.config import Paths, Settings  # noqa: E402
from app.core import demo  # noqa: E402
from app.db.connection import Database  # noqa: E402

out = Path(sys.argv[1] if len(sys.argv) > 1 else "shots")
out.mkdir(parents=True, exist_ok=True)

# Never block on modal dialogs during the smoke test.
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

import app.ui.pages_learn as _pl  # noqa: E402
_pl.ask = lambda *a, **k: True  # answer "yes" to confirmations in the smoke test
from app.ui.main_window import MainWindow, apply_theme  # noqa: E402
from app.ui.widgets import AppContext  # noqa: E402

apply_theme(app, settings)
ctx = AppContext(paths, settings, db)
win = MainWindow(ctx)
win.resize(1440, 920)
win.show()
app.processEvents()

errors = []


def shot(name):
    app.processEvents()
    win.grab().save(str(out / f"{name}.png"))


def visit(key, args=None):
    try:
        win.show_page(key, args)
        app.processEvents()
    except Exception as exc:  # noqa: BLE001
        errors.append(f"{key}: {exc}")


for key in win.pages:
    visit(key)
    shot(f"page_{key}")

# --- full session through the widgets
sp = win.pages["session"]
visit("session", {"subject": "MATH"})
shot("session_1_choose")
sp._create()
app.processEvents()
shot("session_2_plan")
sp._to_prompt()
shot("session_3_prompt")
sp._to_report()
sp._sample()
shot("session_4_report")
sp._submit()
app.processEvents()
shot("session_5_summary")
assert sp.stack.currentIndex() == 4, "summary step not reached"

# --- v0.3.0 one-click hand-off: copy & open the AI, then paste the report from the clipboard
from PySide6.QtGui import QDesktopServices, QGuiApplication  # noqa: E402
_opened = []
QDesktopServices.openUrl = staticmethod(lambda url: _opened.append(url.toString()) or True)
visit("session", {"subject": "MATH"})
sp._create()
sp._to_prompt()
sp._copy_and_open()
app.processEvents()
if not (sp.stack.currentIndex() == 3 and _opened and
        QGuiApplication.clipboard().text() == sp.prompt_text.toPlainText()):
    errors.append("copy & open did not copy the prompt, open the AI and move to the report step")
shot("handoff_1_after_copy_open")
QGuiApplication.clipboard().setText("Great work today!\n" + demo.sample_report(db, sp.session_id, "good"))
sp.check_clipboard()
app.processEvents()
if not sp.clip_bar.isVisible():
    errors.append("report on the clipboard was not offered")
shot("handoff_2_clipboard_offer")
sp._paste_and_check()
app.processEvents()
if sp.stack.currentIndex() != 4:
    errors.append("paste report & check did not reach the summary")
shot("handoff_3_summary")
QGuiApplication.clipboard().setText("")

# --- v0.4.0 batch import + Process with AI queue
import json as _json  # noqa: E402
from app.core import batch as _batch, curriculum as _cur  # noqa: E402
from app.ui.batch_dialogs import BatchImportDialog, ProcessQueueDialog  # noqa: E402
_files = []
for _n in ("Checkpoint_Maths_2024_Paper1.txt", "0862_MS_2024.txt", "Science Workbook Unit 3.txt"):
    _f = Path(tmp) / _n
    _f.write_text("".join(f"{i}. Sample text from {_n} for the batch test.\n" * 40 for i in range(4)))
    _files.append(_f)
_bd = BatchImportDialog(win, ctx, _files)
_bd.show()
app.processEvents()
_bd.grab().save(str(out / "batch_1_import.png"))
_items = _bd.items()
if [m["resource_role"] for _, m in _items][:2] != ["question", "mark_scheme"]:
    errors.append(f"batch import guesses wrong: {[m['resource_role'] for _, m in _items]}")
_bd.close()
_res = _batch.import_many(db, paths, settings, _items)
if any(r["outcome"] == "failed" for r in _res):
    errors.append(f"batch import failed: {_res}")
ctx.notify("repository")
visit("repository")
shot("batch_2_repository")
# v0.9.0: Library > Knowledge - prepare in the background, then search
from app.knowledge import pipeline as _kp  # noqa: E402
_kp.prepare_all(ctx.db, paths, ocr_available=False)
visit("knowledge")
_kn = win.pages["knowledge"]
_kn.refresh()
_kn.query.setText("sample text")
_kn._search()
app.processEvents()
if _kn.table.rowCount() == 0:
    errors.append("knowledge search found nothing in the imported files")
shot("knowledge_1_search")
QDesktopServices.openUrl = staticmethod(lambda url: True)
_qd = ProcessQueueDialog(win, ctx)
_qd.show()
app.processEvents()
if _qd.total < 3:
    errors.append(f"queue should hold the 3 new files, has {_qd.total}")
_qd.hands_free.setChecked(False)          # this step checks the manual paste button
_qd._copy_open()
app.processEvents()
_qd.grab().save(str(out / "batch_3_queue.png"))
_qd._paste_store()                        # the prompt is still on the clipboard: must be refused
if _qd.stored_count != 0:
    errors.append("queue stored the prompt itself as an answer")
_p = _qd.current()
QGuiApplication.clipboard().setText(_json.dumps({"items": [{"ref": "Q1", "item_type": "question",
    "body_text": f"0. Sample text from {Path(_p.stored_path or 'x').name} for the batch test.", "page_ref": "1",
    "confidence": "medium", "mappings": []}]}))
_qd._paste_store()
app.processEvents()
_qd.grab().save(str(out / "batch_4_after_store.png"))
if _qd.stored_count != 1 or _p.key not in _batch.done_parts(db, _p.source_id):
    errors.append(f"queue did not store the pasted answer: stored {_qd.stored_count}, result {_qd.result.text()[:300]}")
_qd.close()

# invalid report path
visit("session", {"subject": "SCI"})
sp._create()
sp._to_prompt()
sp._to_report()
sp.report_text.setPlainText('=== S9 REPORT START ===\n{"workflow": "gemini-s9/1", "session_ref": "WRONG", "items": []}\n=== S9 REPORT END ===')
sp._submit()
app.processEvents()
shot("session_4_invalid")

# English session through the Claude workflow, with a flagged item
visit("session", {"subject": "ENG"})
sp._create()
sp._to_prompt()
sp._to_report()
sp._sample()
sp.report_text.setPlainText(sp.report_text.toPlainText().replace('"interpretive": false', '"interpretive": true', 1))
sp._submit()
app.processEvents()

for key in ("home", "progress", "parent", "evidence", "history", "objectives"):
    visit(key)
    shot(f"after_{key}")
visit("evidence")
ev = win.pages["evidence"]
assert ev.table.rowCount() >= 1, "flagged English item should be waiting for review"
if ev.table.rowCount():
    ev.table.selectRow(0)
    app.processEvents()
    shot("after_evidence_selected")

# --- 0.2.0: end a session without its report, then upload it later
import app.ui.late_report as _lr  # noqa: E402
_lr.ask = lambda *a, **k: True
visit("session", {"subject": "MATH"})
sp._create()
sp._to_prompt()
sp._to_report()
late_sid = sp.session_id
sp._end_later()
app.processEvents()
assert sp.session_id is None
visit("home")
shot("v020_home_missing_report")
visit("history")
hp = win.pages["history"]
hp.status.setCurrentIndex(hp.status.findData("missing_report"))
app.processEvents()
assert hp.table.rowCount() == 1, "the ended session should be listed as missing its report"
shot("v020_history_missing_filter")
from app.core import demo as _demo, sessions as _s2  # noqa: E402
d = _lr.LateReportDialog(win, ctx, None)
d.text.setPlainText(_demo.sample_report(ctx.db, late_sid))
d.show()
app.processEvents()
d.grab().save(str(out / "v020_upload_dialog.png"))
d._submit()
assert d.attached, "late report should attach"
assert _s2.get_session(ctx.db, late_sid)["status"] == "completed"
hp.status.setCurrentIndex(0)
visit("history")
shot("v020_history_after_upload")
# repository: new lifecycle buttons and the delete confirmation
visit("repository")
shot("v020_repository")
from app.core import repository as _repo  # noqa: E402
from app.ui.pages_review import DeleteSourceDialog  # noqa: E402
dd = DeleteSourceDialog(win, _repo.source_usage(ctx.db, _repo.list_sources(ctx.db)[0]["source_id"]))
dd.show()
app.processEvents()
assert not dd.ok.isEnabled()
dd.confirm.setText("DELETE")
assert not dd.ok.isEnabled()          # v0.12.0: a reason is required as well
dd.why.setPlainText("Uploaded twice by mistake")
assert dd.ok.isEnabled()
dd.grab().save(str(out / "v020_delete_dialog.png"))
dd.close()
visit("settings")
shot("v020_settings_about")

# --- dialogs: construct each one to catch errors
from app.core import curriculum as _cur, sessions as _ses  # noqa: E402
from app.ui.guided_form import GuidedReportDialog  # noqa: E402
from app.ui.pages_learn import ObjectiveDialog  # noqa: E402
from app.ui.pages_progress import SessionDialog  # noqa: E402
from app.ui.pages_review import AddQuestionDialog, ImportDialog, MappingEditDialog, NotesDialog, SourceItemsDialog  # noqa: E402
from app.ui.pages_settings import DeleteDialog, RestoreDialog  # noqa: E402
from app.core import backup as _bk  # noqa: E402
try:
    lo = _cur.objective(ctx.db, lo_code="DEMO-M1.1")
    d = ObjectiveDialog(win, ctx, lo["lo_id"])
    for i in range(d.tabs.count()):
        d.tabs.setCurrentIndex(i)
        app.processEvents()
        d.grab().save(str(out / f"dialog_objective_tab{i}.png"))
    sid = _ses.list_sessions(ctx.db, "MATH")[0]["session_id"]
    d = SessionDialog(win, ctx, sid)
    d.grab().save(str(out / "dialog_session.png"))
    g = GuidedReportDialog(win, _ses.get_session(ctx.db, sid))
    g.grab().save(str(out / "dialog_guided.png"))
    val = g.value()
    assert val["session_ref"] and isinstance(val["activities"], list)
    _bk.create_backup(ctx.db, paths, settings, "manual")
    RestoreDialog(win, ctx).grab().save(str(out / "dialog_restore.png"))
    ImportDialog(win, ctx, Path("example.pdf")).grab()
    src = __import__("app.core.repository", fromlist=["x"]).list_sources(ctx.db)[0]
    SourceItemsDialog(win, ctx, src).grab()
    NotesDialog(win, ctx, "source", src["source_key"]).grab()
    AddQuestionDialog(win, ctx, src).grab()
    MappingEditDialog(win, ctx).grab()
    DeleteDialog(win).grab()
except Exception as exc:  # noqa: BLE001
    import traceback
    traceback.print_exc()
    errors.append(f"dialogs: {exc}")

# --- 0.5.0: revision planner on Home; Start opens the session with objective and type chosen
try:
    from app.core import planner as _planner
    from PySide6.QtWidgets import QPushButton as _QPB
    visit("home")
    shot("v050_home_week_plan")
    settings.set("planner", {"enabled": True, "sessions_per_day": 6})   # earlier steps used up today's slots
    visit("home")
    today = _planner.today_items(db, settings)
    starts = [b for b in win.pages["home"].findChildren(_QPB) if b.text() == "Start"]
    if not today:
        errors.append("planner: no items planned for today in demo data")
    elif len(starts) != sum(1 for i in today if not i.done):
        errors.append(f"planner: {len(starts)} Start buttons for {len(today)} items")
    else:
        first = next(i for i in today if not i.done)
        starts[0].click()
        app.processEvents()
        sp = win.pages["session"]
        if sp.type_combo.currentData() != first.session_type:
            errors.append(f"planner: session type {sp.type_combo.currentData()} != {first.session_type}")
        shot("v050_start_from_plan")
    settings.set("planner", {"enabled": True, "sessions_per_day": 3})
    visit("home")
    shot("v050_home_three_a_day")
    visit("settings")
    sp_set = win.pages["settings"]
    sp_set.pl_on.setChecked(False)
    import app.ui.pages_settings as _ps
    _ps.info = lambda *a, **k: None
    sp_set._save_planner()
    visit("home")
    if any(b.text() == "Start" for b in win.pages["home"].findChildren(_QPB)):
        errors.append("planner: still shown after turning it off")
    settings.set("planner", {"enabled": True, "sessions_per_day": 2})
except Exception as exc:  # noqa: BLE001
    import traceback
    errors.append(f"planner: {exc} {traceback.format_exc()}")

# --- switch to real (empty) data and back
win.switch_mode(False)
visit("home")
shot("real_mode_no_curriculum")
visit("curriculum")
shot("real_mode_curriculum")
win.switch_mode(True)

settings.set("high_contrast", True)
settings.set("font_size", 13)
ctx.notify("theme")
visit("home")
shot("home_high_contrast")

print("ERRORS:", errors)
print("screens saved to", out)
win.ctx.db.close()
sys.exit(1 if errors else 0)
