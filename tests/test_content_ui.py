"""0.6.0: publishing and installing content through the real screens (Settings card, status-bar button)."""
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.config import Paths, Settings  # noqa: E402
from app.core import content, curriculum, repository  # noqa: E402
from app.core.demo import DEMO_CURRICULUM  # noqa: E402
from app.db.connection import Database  # noqa: E402


def _window(root):
    from app.ui.main_window import MainWindow, apply_theme
    from app.ui.widgets import AppContext
    paths = Paths(root)
    paths.ensure()
    settings = Settings(paths.settings)
    settings.set("wellbeing", {"enabled": False})
    settings.set("updates", {"auto_check": False})
    apply_theme(QApplication.instance(), settings)
    db = Database(paths, demo=False)
    db.open()
    win = MainWindow(AppContext(paths, settings, db))
    win.resize(1440, 920)
    win.show()
    return win


def _shot(win, name):
    out = os.environ.get("STAGE9_SHOTS")
    if out:
        page = win.pages.get(win.current)
        if win.current == "settings":
            from PySide6.QtWidgets import QScrollArea
            area = page.findChild(QScrollArea)
            if area:
                area.verticalScrollBar().setValue(page.content_card.frame.y() - 20)
        QApplication.processEvents()
        Path(out).mkdir(parents=True, exist_ok=True)
        win.grab().save(str(Path(out) / f"{name}.png"))


@pytest.fixture
def quiet(monkeypatch):
    """Answer every question with yes and record messages instead of showing them."""
    said = []
    import app.ui.content_ui as cu
    monkeypatch.setattr(cu, "ask", lambda *a, **k: True)
    monkeypatch.setattr(cu, "info", lambda p, t, m: said.append(("info", t, m)))
    monkeypatch.setattr(cu, "warn", lambda p, t, m: said.append(("warn", t, m)))
    monkeypatch.setattr(cu, "show_error", lambda p, m, e=None: said.append(("error", m, str(e))))
    monkeypatch.setattr(cu.QDialog, "exec", lambda self: 1)
    import app.ui.pages_settings as ps
    monkeypatch.setattr(ps, "info", lambda *a, **k: None)
    return said


def test_studio_publishes_and_student_installs_through_the_screens(tmp_path, quiet):
    app = QApplication.instance() or QApplication([])
    master = tmp_path / "Stage9 Master"
    master.mkdir()
    studio = _window(tmp_path / "studio")
    sdb = studio.ctx.db
    curriculum.load_curriculum(sdb, DEMO_CURRICULUM)
    book = tmp_path / "Maths 2023 Paper 1.txt"
    book.write_text("1. Simplify 3^4 x 3^5\n2. Solve 5x - 3 = 2x + 9\n")
    out = repository.import_file(sdb, studio.ctx.paths, studio.ctx.settings, book, {
        "title": "Maths 2023 Paper 1", "subject_code": "MATH", "resource_role": "question",
        "source_type": "past_paper", "retain_original": True})
    key = repository.add_manual_item(sdb, {"item_type": "question", "subject_code": "MATH",
                                           "source_id": out["source_id"], "body_text": "Simplify 3^4 x 3^5",
                                           "max_marks": 1}, [{"lo_code": "DEMO-M1.1", "bloom_level": "apply"}])

    # Studio: choose the role and folder on the Settings card, then publish
    studio.show_page("settings")
    card = studio.pages["settings"].content_card
    card.role.setCurrentIndex(card.role.findData("studio"))
    card.folder.setText(str(master))
    card._save()
    assert content.role(studio.ctx.settings) == "studio"
    assert card.btn_publish.isVisible() and card.btn_publish.isEnabled()
    _shot(studio, "content_studio_before")
    card._publish()
    assert [m for m in quiet if m[0] != "info"] == [], quiet
    assert content.latest(master).version == 1
    _shot(studio, "content_studio_published")

    # Student: set up, the status bar offers the content, install it
    student = _window(tmp_path / "student")
    student.show_page("settings")
    scard = student.pages["settings"].content_card
    scard.role.setCurrentIndex(scard.role.findData("student"))
    scard.folder.setText(str(master))
    scard._save()
    student.maybe_check_content()
    assert student.content_btn.isVisibleTo(student) and "v1" in student.content_btn.text()
    _shot(student, "content_student_offered")
    student._open_content()
    assert [m for m in quiet if m[0] != "info"] == [], quiet
    tdb = student.ctx.db
    assert repository.get_item(tdb, item_key=key)
    assert curriculum.curriculum_loaded(tdb)
    assert not student.content_btn.isVisibleTo(student)

    # v0.11.1: Student computers have no Library at all; asking for it opens Settings (shared content)
    assert not student.navs["library"].isVisibleTo(student)
    student.show_page("repository")
    assert student.current == "settings"
    # the page itself still refuses changes if it is ever shown on a Student computer
    rp = student.pages["repository"]
    rp.refresh()
    assert rp.import_btn.isHidden() and not rp.locked_note.isHidden()
    assert rp.cards.count() == 1
    student.show_page("verification")
    assert not student.pages["verification"].actions.isVisibleTo(student)
    assert student._review_counts()["verification"] == 0
    student.show_page("settings")
    _shot(student, "content_student_settings")
    for w in (studio, student):
        w.ctx.closing = True
        w.ctx.db.close()
        w.hide()
    app.processEvents()


def test_hands_free_queue_stores_copied_answers_and_publishes(tmp_path, quiet, monkeypatch):
    import json
    from PySide6.QtGui import QDesktopServices, QGuiApplication
    from app.core import batch
    from app.ui.batch_dialogs import ProcessQueueDialog
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda *a: True)
    app = QApplication.instance() or QApplication([])
    master = tmp_path / "Stage9 Master"
    master.mkdir()
    win = _window(tmp_path / "studio")
    db, paths, settings = win.ctx.db, win.ctx.paths, win.ctx.settings
    curriculum.load_curriculum(db, DEMO_CURRICULUM)
    content.save(settings, role="studio", folder=str(master))
    for n in (1, 2):
        f = tmp_path / f"paper{n}.txt"
        f.write_text(f"1. Question {n} in this paper about index laws\n2. Another question {n}\n")
        repository.import_file(db, paths, settings, f, {"title": f"Paper {n}", "subject_code": "MATH",
                                                        "resource_role": "question", "source_type": "past_paper",
                                                        "retain_original": True})
    assert len(batch.pending_parts(db)) == 2
    dlg = ProcessQueueDialog(win, win.ctx)
    dlg.show()
    dlg.hands_free.setChecked(True)
    dlg._copy_open(True)
    clip = QGuiApplication.clipboard()
    first_prompt = clip.text()
    assert "SOURCE TEXT" in first_prompt
    answer = json.dumps({"items": [{"ref": "Q1", "item_type": "question", "body_text": "Question 1 in this paper",
                                    "page_ref": "1", "confidence": "medium", "mappings": []}]})
    clip.setText(answer)                      # the user presses Copy in the AI chat
    app.processEvents()
    assert dlg.stored_count == 1
    second_prompt = clip.text()
    assert second_prompt != answer and "SOURCE TEXT" in second_prompt and second_prompt != first_prompt
    clip.setText("not an answer at all")      # unrelated copying is ignored
    app.processEvents()
    assert dlg.stored_count == 1
    clip.setText(answer.replace("Question 1", "Question 2"))
    app.processEvents()
    assert dlg.stored_count == 2
    assert batch.pending_parts(db) == []
    dlg.done(0)                               # closing the queue publishes to the master folder
    app.processEvents()
    assert content.latest(master) and content.latest(master).version == 1
    assert not content.unpublished_changes(db, settings)
    win.ctx.closing = True
    db.close()
    win.hide()


def test_manual_paste_refuses_the_prompt_itself(tmp_path, quiet, monkeypatch):
    from PySide6.QtGui import QDesktopServices
    from app.core import batch
    from app.ui.batch_dialogs import ProcessQueueDialog
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda *a: True)
    win = _window(tmp_path / "studio")
    db, paths, settings = win.ctx.db, win.ctx.paths, win.ctx.settings
    curriculum.load_curriculum(db, DEMO_CURRICULUM)
    f = tmp_path / "paper.txt"
    f.write_text("1. A question about index laws\n")
    repository.import_file(db, paths, settings, f, {"title": "Paper", "subject_code": "MATH",
                                                    "resource_role": "question", "source_type": "past_paper",
                                                    "retain_original": True})
    dlg = ProcessQueueDialog(win, win.ctx)
    dlg.show()
    dlg.hands_free.setChecked(False)
    dlg._copy_open(True)
    dlg._paste_store(False)
    assert dlg.stored_count == 0 and "prompt" in dlg.result.text()
    assert len(batch.pending_parts(db)) == 1
    dlg.done(0)
    win.ctx.closing = True
    db.close()
    win.hide()


def test_choose_by_strand_chapter_and_objective_cards(tmp_path, quiet):
    """0.6.2: Session > Choose works from cards and shows coverage and level on each."""
    from app.ui.widgets import ChoiceCard
    app = QApplication.instance() or QApplication([])
    win = _window(tmp_path / "pc")
    db = win.ctx.db
    curriculum.load_curriculum(db, {"source_ref": "t", "subjects": [{"subject_code": "SCI", "topics": [
        {"topic_name": "Biology: Structure and function", "objectives": [
            {"lo_code": "9Bs.01", "lo_text": "Cells and tissues"}, {"lo_code": "9Bs.02", "lo_text": "Organs"}]},
        {"topic_name": "Chemistry: Changes to materials", "objectives": [
            {"lo_code": "9Cc.01", "lo_text": "Word equations"}]},
        {"topic_name": "Earth and Space: Planet Earth", "objectives": [
            {"lo_code": "9ESp.01", "lo_text": "Tectonic plates"}]}]}]})
    st = curriculum.get_student(db)["student_id"]
    lo = curriculum.objective(db, lo_code="9Bs.01")
    db.student.execute("UPDATE student_lo_progress SET status='practising' WHERE lo_id=? AND student_id=?",
                       (lo["lo_id"], st))
    win.ctx.navigate.emit("session", {"subject": "SCI"})
    app.processEvents()
    sp = win.pages["session"]
    assert [s.name for s in sp.ov] == ["Biology", "Chemistry", "Earth and space"]
    bio = sp.ov[0]
    assert bio.coverage == 50 and bio.level[1] == "Getting started"
    def visible_cards():
        app.processEvents()
        return [c for c in sp.drill.findChildren(ChoiceCard) if c.isVisibleTo(sp)]
    # level 0: only the strand cards
    assert sp.level == 0 and len(visible_cards()) == 3
    # click Biology: only Biology's chapter(s), under a "Science > Biology" trail
    sp._pick_strand("Biology")
    assert sp.level == 1 and len(visible_cards()) == 1
    trail = [sp.crumbs.itemAt(i).widget() for i in range(sp.crumbs.count()) if sp.crumbs.itemAt(i).widget()]
    texts = [w.text() for w in trail]
    assert "\u2039 Back" in texts and "Science" in texts and any("Biology" in x for x in texts)
    # click its chapter: only that chapter's objectives
    sp._pick_chapter(bio.chapters[0].topic_id)
    assert sp.level == 2 and len(visible_cards()) == 2
    # back goes up one level; the subject crumb goes to the top
    sp._go_level(1)
    assert sp.level == 1
    sp._go_level(0)
    assert sp.level == 0 and len(visible_cards()) == 3
    # choosing Earth and space then its chapter sets the objective
    sp._pick_strand("Earth and space")
    sp._pick_chapter(sp.ov[2].chapters[0].topic_id)
    cards = visible_cards()
    assert len(cards) == 1
    cards[0].clicked.emit()
    app.processEvents()
    assert sp.lo_combo.currentData() == curriculum.objective(db, lo_code="9ESp.01")["lo_id"]
    # picking from the Session box list opens that objective's chapter
    sp.lo_combo.setCurrentIndex(sp.lo_combo.findData(lo["lo_id"]))
    app.processEvents()
    assert sp.level == 2 and sp.sel_strand == "Biology" and sp.type_combo.currentData() == "practice"
    # a suggestion opens its chapter too
    sp._go_level(0)
    r = sp.recs[0]
    sp._select_lo(r["lo_id"], set_type=True, open_level=True)
    assert sp.level == 2
    win.ctx.closing = True
    db.close()
    win.hide()


def test_mode_switch_in_the_sidebar(tmp_path, quiet, monkeypatch):
    """0.7.0: data and computer role can be changed from the sidebar."""
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    app = QApplication.instance() or QApplication([])
    master = tmp_path / "Stage9 Master"
    master.mkdir()
    win = _window(tmp_path / "pc")
    assert win.mode_data.text() == "Real data" and win.mode_role.text() == "Standalone"
    labels = [a.text() for a in win.mode_menu.actions() if a.text()]
    assert "Demo data (practice)" in labels and "Studio - publishes content" in labels
    # no master folder yet: choosing Studio opens Settings and asks for the folder; cancelling changes nothing
    from app.ui import content_ui
    monkeypatch.setattr(content_ui, "choose_folder", lambda *a: "")
    win._switch_role("studio")
    app.processEvents()
    assert win.current == "settings"
    assert content.role(win.ctx.settings) == "standalone"
    assert win.pages["settings"].content_card.role.currentData() == "standalone"
    # 0.9.3: choosing a folder applies the mode at once - no separate Save
    monkeypatch.setattr(content_ui, "choose_folder", lambda *a: str(master))
    win._switch_role("studio")
    app.processEvents()
    assert content.role(win.ctx.settings) == "studio" and win.mode_role.text() == "Studio computer"
    assert win.pages["settings"].content_card.role.currentData() == "studio"
    assert win.groups["library"].tab_visible("verification") and win.groups["library"].tab_visible("errorlog")
    win._switch_role("student")
    app.processEvents()
    assert content.role(win.ctx.settings) == "student" and win.mode_role.text() == "Student computer"
    # 0.9.3: tabs for managing the library are hidden on a Student computer
    assert not win.groups["library"].tab_visible("verification")
    assert not win.groups["library"].tab_visible("errorlog")
    assert win.groups["library"].tab_visible("knowledge")
    win._switch_data(True)
    app.processEvents()
    assert win.ctx.db.demo and win.mode_data.text() == "Demo data"
    win.ctx.closing = True
    win.ctx.db.close()
    win.hide()


def test_student_turned_studio_starts_from_its_installed_pack(tmp_path):
    """0.10.1: a computer that installed v1 as a Student and then became the Studio is not 'behind'."""
    from app.config import Settings
    s = Settings(tmp_path / "settings.json")
    content.save(s, role="student", folder=str(tmp_path), installed_version=1, based_on=0)
    content.set_role(s, "studio")
    c = content.config(s)
    assert c["role"] == "studio" and c["based_on"] == 1
    # a computer already switched with an older version (Jane, 29 Nov) is repaired when settings are read
    content.save(s, role="studio", installed_version=1, based_on=0)
    assert content.config(s)["based_on"] == 1


def test_v012_library_check_and_delete_dialogs(tmp_path, monkeypatch):
    """v0.12.0 screens: the read-only Drive check, and Delete needing a reason (backup always made)."""
    app = QApplication.instance() or QApplication([])  # noqa: F841
    import app.ui.pages_review as pr
    master = tmp_path / "master"
    master.mkdir()
    win = _window(tmp_path / "studio")
    shown = {}
    try:
        content.save(win.ctx.settings, role="studio", folder=str(master))
        f = tmp_path / "Worksheet 1.txt"
        f.write_text("Question 1 simplify 3x + 2x [1]\n" * 3)
        repository.import_file(win.ctx.db, win.ctx.paths, win.ctx.settings, f, {"title": "Worksheet 1"})
        win.show_page("repository")
        rp = win.pages["repository"]
        rp.refresh()
        labels = [a.text() for a in rp.more_btn.menu().actions()]
        assert "Check library against Drive..." in labels

        def fake_exec(dlg):
            shown["dlg"] = dlg
            shown["rows"] = [dlg.table.item(r, 0).text() for r in range(dlg.table.rowCount())]
            if os.environ.get("STAGE9_SHOTS"):
                dlg.show()
                QApplication.processEvents()
                dlg.grab().save(str(Path(os.environ["STAGE9_SHOTS"]) / "v012_drive_check.png"))
            return 1
        monkeypatch.setattr(pr.DriveCheckDialog, "exec", fake_exec)
        rp._check_drive()
        assert shown["rows"] == ["Not in Drive yet"]
        assert shown["dlg"].report.exists()

        # Delete: the button stays off until a reason AND the word DELETE are given
        usage = repository.source_usage(win.ctx.db, repository.list_sources(win.ctx.db)[0]["source_id"])
        d = pr.DeleteSourceDialog(rp, usage)
        d.confirm.setText("DELETE")
        assert not d.ok.isEnabled()
        d.why.setPlainText("Uploaded twice by mistake")
        assert d.ok.isEnabled()
        d.confirm.setText("")
        assert not d.ok.isEnabled()
        monkeypatch.setattr(pr.DeleteSourceDialog, "exec", lambda self: (self.why.setPlainText("Uploaded twice"), 1)[1])
        monkeypatch.setattr(pr, "info", lambda *a, **k: None)
        rp.table.selectRow(0)
        rp._sync_cards(0)
        rp._delete()
        hist = repository.change_history(win.ctx.db)
        assert hist and hist[0]["reason"] == "Uploaded twice" and Path(hist[0]["backup_file"]).exists()
    finally:
        win.shutdown()
        import faulthandler
        faulthandler.cancel_dump_traceback_later()
