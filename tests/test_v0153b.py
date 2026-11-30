"""v0.15.3: empty cards (no text, no work done) - sorted by what can be done, removed only when ticked;
scanned pages read by Windows reach the AI step."""
import json

import pytest

from app.config import Paths, Settings
from app.core import classify, cleanup, repository
from app.db.connection import Database, now_iso


@pytest.fixture
def env(tmp_path):
    paths = Paths(tmp_path)
    paths.ensure()
    settings = Settings(paths.settings)
    db = Database(paths)
    db.open()
    yield db, paths, settings, tmp_path
    db.close()


def _empty(env, name, keep=True):
    db, paths, settings, tmp = env
    f = tmp / name
    f.write_text(" " * (len(name) % 7 + 1) + "\n" * (len(name) % 5 + 3))   # like a scan: no text; unique bytes
    return repository.import_file(db, paths, settings, f, {"title": name, "retain_original": keep})


def _ocr(db, src, pages):
    for n, text in pages.items():
        db.repo.execute("INSERT OR REPLACE INTO page_texts(revision_id, page_no, text, method, chars, created_at) "
                        "VALUES (?,?,?,?,?,?)", (src["revision_id"], n, text, "ocr", len(text), now_iso()))


def test_sorted_and_removed_only_when_asked(env):
    db, paths, settings, tmp = env
    gone = _empty(env, "names only.txt", keep=False)
    scan = _empty(env, "Interpreting Data Mark Scheme.txt")
    read = _empty(env, "Read scan.txt")
    _ocr(db, read, {1: "Question 1 Answer: 24 [1] " * 3})
    full = tmp / "real.txt"
    full.write_text("Question 1 Simplify 3x + 2x [1]\n" * 3)
    repository.import_file(db, paths, settings, full, {"title": "Real paper"})
    docs = {d["title"]: d["kind"] for d in cleanup.empty_documents(db, paths, settings)}
    assert docs == {"names only.txt": "no_file", "Interpreting Data Mark Scheme.txt": "scan", "Read scan.txt": "read"}
    n = cleanup.remove(db, paths, [gone["source_id"]], "backup.zip", "Apurba")
    assert n == 1
    titles = {s["title"] for s in repository.list_sources(db)}
    assert titles == {"Interpreting Data Mark Scheme.txt", "Read scan.txt", "Real paper"}
    assert "Empty card removed" in repository.change_history(db, gone["source_key"])[0]["reason"]
    # a card that gets work in the meantime is never removed
    repository.add_manual_item(db, {"item_type": "question", "source_id": scan["source_id"], "body_text": "Q",
                                    "max_marks": 1}, [])
    assert cleanup.remove(db, paths, [scan["source_id"]], None) == 0


def test_scan_text_reaches_the_ai_step(env):
    db, paths, settings, tmp = env
    src = _empty(env, "scan.txt")
    _ocr(db, src, {1: "Question 1 Answer: the median is 24 [1]"})
    text = classify.prompt(db, src["source_id"], 1, 3, [])
    assert "the median is 24" in text and "read from a scan" in text
    ans = json.dumps({"new_items": [{"ref": "N1", "item_type": "mark_scheme", "question_label": "1",
                                     "answer": "24", "marks": 1}]})
    assert classify.plan(db, src["source_id"], (1, 3), ans, set()).counts() == {"new": 1}


def test_empty_cards_button_and_dialog(env, monkeypatch):
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    import app.ui.cleanup_ui as cu
    from app.ui.widgets import AppContext
    db, paths, settings, tmp = env
    _empty(env, "names only.txt", keep=False)
    _empty(env, "scan.txt")
    monkeypatch.setattr(cu, "ask", lambda *a, **k: True)
    monkeypatch.setattr(cu, "info", lambda *a, **k: None)
    d = cu.EmptyCardsDialog(None, AppContext(paths, settings, db))
    assert d.tree.topLevelItemCount() == 2
    assert len(d.ticked()) == 1, "only the card with nothing usable is ticked"
    assert d.read_btn.isEnabled()
    d.remove_btn.click()
    assert [s["title"] for s in repository.list_sources(db)] == ["scan.txt"]
    assert d.tree.topLevelItemCount() == 1
    g = d.tree.topLevelItem(0)
    assert g.child(0).checkState(0) == Qt.Unchecked
