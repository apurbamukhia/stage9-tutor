"""v0.15.0: duplicates kept and compared; AI / Verify steps on every card; the AI window guides and picks up answers."""
import json
import os

import pytest

from app.config import Paths, Settings
from app.core import classify, curriculum, duplicates, repository, workflow
from app.core.demo import DEMO_CURRICULUM
from app.db.connection import Database


@pytest.fixture
def env(tmp_path):
    paths = Paths(tmp_path)
    paths.ensure()
    settings = Settings(paths.settings)
    db = Database(paths)
    db.open()
    curriculum.load_curriculum(db, DEMO_CURRICULUM)
    yield db, paths, settings, tmp_path
    db.close()


def _imp(env, name, text, title=None, subject="MATH"):
    db, paths, settings, tmp = env
    f = tmp / name
    f.write_text(text)
    return repository.import_file(db, paths, settings, f, {"title": title or name, "subject_code": subject})


def _add_question(env, src):
    db, paths, settings, _ = env
    return repository.add_manual_item(db, {"item_type": "question", "subject_code": "MATH", "source_id": src["source_id"],
                                           "body_text": "Solve 2x = 10.", "max_marks": 1},
                                      [{"lo_code": "DEMO-M1.1", "bloom_level": "apply", "rationale": "t"}])


def test_identical_files_are_kept_and_the_unprocessed_copy_goes(env):
    db, paths, settings, tmp = env
    a = _imp(env, "paper.txt", "April 2024 paper one\n" * 9, "April 2024")
    b = _imp(env, "MATHEMATICS_0862_01_Paper_1_April_2024.txt", "April 2024 paper one\n" * 9)
    assert b["outcome"] == "new" and "'April 2024'" in b["duplicate_of"]
    pairs = duplicates.find_pairs(db)
    assert len(pairs) == 1 and pairs[0].reasons == ["identical file"]
    _add_question(env, b)                                  # only the second copy is processed
    p = duplicates.find_pairs(db)[0]
    assert p.keeper().source_id == b["source_id"] and p.to_delete().source_id == a["source_id"]
    gone = duplicates.resolve_same(db, paths, p, "backup.zip", "Apurba")
    assert gone.source_id == a["source_id"]
    assert [s["source_id"] for s in repository.list_sources(db)] == [b["source_id"]]
    h = repository.change_history(db, a["source_key"])[0]
    assert "Duplicate of" in h["reason"] and h["backup_file"] == "backup.zip"
    assert duplicates.find_pairs(db) == []


def test_processed_documents_always_stay(env):
    db, paths, settings, tmp = env
    a = _imp(env, "x1.txt", "same words here\n" * 9, "Workbook")
    b = _imp(env, "x2.txt", "same words here\n" * 9, "Workbook")
    _add_question(env, a)
    _add_question(env, b)
    p = duplicates.find_pairs(db)[0]
    assert p.keeper() is None and p.to_delete() is None
    with pytest.raises(repository.RepositoryError, match="both stay"):
        duplicates.resolve_same(db, paths, p, None)
    assert len(repository.list_sources(db)) == 2


def test_neither_processed_keeps_the_first_import(env):
    db, paths, settings, tmp = env
    a = _imp(env, "y1.txt", "words\n" * 9, "Same Title")
    _imp(env, "y2.txt", "other words\n" * 9, "same title!")
    p = duplicates.find_pairs(db)[0]
    assert p.reasons == ["same name"] and p.keeper().source_id == a["source_id"]


def test_not_the_same_is_remembered_and_rename_works(env):
    db, paths, settings, tmp = env
    _imp(env, "z1.txt", "first paper\n" * 9, "April 2024")
    b = _imp(env, "z2.txt", "the mark scheme\n" * 9, "April 2024")
    p = duplicates.find_pairs(db)[0]
    duplicates.mark_not_same(db, p, "Apurba")
    assert duplicates.find_pairs(db) == []
    repository.rename_source(db, b["source_id"], "Maths mark scheme April 2024")


def test_near_identical_text(env):
    db, paths, settings, tmp = env
    from app.knowledge import fingerprint as fp
    text = " ".join(f"word{i}" for i in range(400))
    a = _imp(env, "t1.txt", text, "Scan of paper")
    b = _imp(env, "t2.txt", text + " extra", "Paper typed")
    for s, t in ((a, text), (b, text + " extra")):
        db.repo.execute("INSERT INTO doc_fingerprints(revision_id, method, signature, text_chars, created_at) "
                        "VALUES (?,?,?,?,'now')", (s["revision_id"], "minhash", fp.encode(fp.sketch(t)), len(t)))
    p = duplicates.find_pairs(db)[0]
    assert "same text" in p.reasons and p.similarity >= 0.9


def test_steps_follow_the_work(env):
    db, paths, settings, tmp = env
    src = _imp(env, "ms.txt", "Question 1 Answer: 5x [1]\n" * 3, "MS")
    st = workflow.all_steps(db)[src["source_id"]]
    assert st["ai"]["state"] == "pending" and st["verify"]["state"] == "nothing"
    answer = json.dumps({"new_items": [{"ref": "N1", "item_type": "question", "question_label": "1",
                                        "body_text": "Simplify 3x + 2x.", "page_ref": "1"}],
                         "mappings": [{"item": "N1", "lo_code": "DEMO-M1.1", "bloom_level": "apply"}]})
    classify.apply(db, classify.plan(db, src["source_id"], (1, 1), answer, {"DEMO-M1.1"}), auto=False)
    st = workflow.all_steps(db)[src["source_id"]]
    assert st["ai"]["state"] == "done" and st["verify"]["state"] == "pending" and st["verify"]["waiting"] == 2
    q = repository.verification_queue(db, src["source_id"])
    assert {r["kind"] for r in q} == {"item", "mapping"}
    other = _imp(env, "other.txt", "x\n" * 3)
    _add_question(env, other)
    assert all(r["source"] in ("MS", None) or r["kind"] == "mapping" for r in repository.verification_queue(db, src["source_id"]))
    assert len(repository.verification_queue(db)) > len(q)
    for r in q:
        if r["kind"] == "item":
            repository.review_item(db, r["id"], "approve", "me", "ok")
        else:
            repository.review_mapping(db, r["id"], "approve", "me")
    assert workflow.all_steps(db)[src["source_id"]]["verify"]["state"] == "done"


# ------------------------------------------------------------------ screens
def _qt():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_card_buttons_and_filtered_verification(env, tmp_path, monkeypatch):
    _qt()
    from app import edition
    from app.ui.main_window import MainWindow
    from app.ui.widgets import AppContext
    import app.ui.classify_ui as cu
    monkeypatch.setenv("STAGE9_CLASSIC_UI", "1")
    monkeypatch.setattr(edition, "EDITION", "studio")
    db, paths, settings, _ = env
    settings.set("wellbeing", {"enabled": False})
    settings.set("updates", {"auto_check": False})
    src = _imp(env, "paper.txt", "Question 1 [1]\n" * 3, "Paper 1")
    _add_question(env, src)
    win = MainWindow(AppContext(paths, settings, db))
    opened = []
    monkeypatch.setattr(cu.ClassifyDialog, "exec", lambda self: opened.append(self.source["title"]) or 0)
    try:
        win.show_page("repository")
        rp = win.pages["repository"]
        rp.refresh()
        card = rp.cards.itemWidget(rp.cards.item(0))
        assert card.ai_btn.text() == "AI: pending" and card.verify_btn.text().startswith("Verify: 2 waiting")
        card.ai_btn.click()
        assert opened == ["Paper 1"]
        rp.process_btn.click()                              # "Next AI step"
        assert opened == ["Paper 1", "Paper 1"]
        card.verify_btn.click()
        assert win.current == "verification"
        vp = win.pages["verification"]
        assert not vp.filter_row.isHidden() and "Paper 1" in vp.filter_label.text()
        assert vp.table.rowCount() == 2
        vp.show_all_btn.click()
        assert vp.filter_row.isHidden()
        win.show_page("duplicates")
        assert win.current == "duplicates"
    finally:
        import faulthandler
        win.shutdown()
        faulthandler.cancel_dump_traceback_later()


def test_ai_window_picks_up_the_answer_by_itself(env, monkeypatch):
    app = _qt()
    from PySide6.QtWidgets import QApplication
    import app.ui.classify_ui as cu
    import app.ui.content_ui as cont
    from app.ui.widgets import AppContext
    db, paths, settings, _ = env
    monkeypatch.setattr(cu.QDesktopServices, "openUrl", lambda *a: True)
    monkeypatch.setattr(cont, "auto_publish", lambda *a, **k: None)
    src = _imp(env, "p.txt", "Question 1 Simplify 3x + 2x [1]\n" * 3, "P")
    row = next(r for r in repository.list_sources(db) if r["source_id"] == src["source_id"])
    d = cu.ClassifyDialog(None, AppContext(paths, settings, db), dict(row))
    assert "Copy prompt" in d.next.text()
    d.copy_btn.click()
    assert "Ctrl+V" in d.next.text() and d.waiting
    QApplication.clipboard().setText("Unrelated text")
    app.processEvents()
    assert d.plan is None
    QApplication.clipboard().setText("```json\n" + json.dumps({"new_items": [
        {"ref": "N1", "item_type": "question", "question_label": "1", "body_text": "Simplify 3x + 2x.",
         "page_ref": "1"}]}) + "\n```")
    app.processEvents()
    assert d.plan is not None, d.result.text()
    assert "Apply ticked changes" in d.next.text()
    d.apply_btn.click()
    assert "Verify now" in d.next.text() and not d.verify_btn.isHidden()
    d.reject()


def test_duplicates_page(env, monkeypatch):
    _qt()
    import app.ui.duplicates_ui as du
    from app.ui.widgets import AppContext
    db, paths, settings, _ = env
    monkeypatch.setattr(du, "ask", lambda *a, **k: True)
    monkeypatch.setattr(du, "info", lambda *a, **k: None)
    a = _imp(env, "d1.txt", "same\n" * 9, "Paper")
    _imp(env, "d2.txt", "same\n" * 9, "Paper copy")
    _add_question(env, a)
    page = du.DuplicatesPage(AppContext(paths, settings, db))
    page.refresh()
    assert page.list.count() == 1
    card = page.list.itemWidget(page.list.item(0))
    assert "Paper copy" in [l.text() for l in card.findChildren(du.QLabel) if "delete" in l.text().lower()][0]
    page.same(page.pairs[0])
    assert [s["source_id"] for s in repository.list_sources(db)] == [a["source_id"]]
    assert page.list.count() == 0
