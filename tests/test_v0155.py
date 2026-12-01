"""v0.15.5: sessions use the linked mark scheme; high/medium confidence accepted automatically (low waits);
Review > All items finds and fixes anything at any time."""
import json
import os

import pytest

from app.config import Paths, Settings
from app.core import classify, curriculum, repository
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


def _src(env, name, text, **meta):
    db, paths, settings, tmp = env
    f = tmp / name
    f.write_text(text)
    return repository.import_file(db, paths, settings, f, {"title": name, "subject_code": "MATH", **meta})


ANSWER = {
    "new_items": [
        {"ref": "N1", "item_type": "question", "question_label": "1", "body_text": "Solve 2x = 10.", "max_marks": 1,
         "confidence": "high"},
        {"ref": "N2", "item_type": "question", "question_label": "2", "body_text": "Simplify 3x + 2x.",
         "confidence": "medium"},
        {"ref": "N3", "item_type": "question", "question_label": "3", "body_text": "Garbled ?? text from a scan",
         "confidence": "low"}],
    "mappings": [{"item": "N1", "lo_code": "DEMO-M1.1", "bloom_level": "apply", "confidence": "high"},
                 {"item": "N3", "lo_code": "DEMO-M1.1", "bloom_level": "apply", "confidence": "low"}]}


def test_confident_items_are_accepted_low_ones_wait(env):
    db = env[0]
    src = _src(env, "paper.txt", "Questions 1 2 3\n" * 3)
    res = classify.apply(db, classify.plan(db, src["source_id"], (1, 1), json.dumps(ANSWER), {"DEMO-M1.1"}))
    assert (res["auto_items"], res["auto_mappings"], res["needs_you"]) == (2, 1, 2)
    st = {r["question_label"]: (r["review_status"], r["auto"]) for r in repository.search_items(db, "", status="any")}
    assert st == {"1": ("verified", True), "2": ("verified", True), "3": ("unverified", False)}
    q = repository.verification_queue(db)
    assert {r["kind"] for r in q} == {"item", "mapping"} and len(q) == 2, "only the low-confidence item and link"
    assert [r["question_label"] for r in repository.search_items(db, "", status="needs_you")] == ["3"]
    assert {r["question_label"] for r in repository.search_items(db, "", status="auto")} == {"1", "2"}


def test_switched_off_keeps_everything_for_review_and_older_items_can_be_accepted(env):
    db = env[0]
    src = _src(env, "paper.txt", "Questions\n" * 3)
    classify.apply(db, classify.plan(db, src["source_id"], (1, 1), json.dumps(ANSWER), {"DEMO-M1.1"}), auto=False)
    assert repository.pending_confident(db) == 3
    res = repository.auto_accept(db)
    assert res == {"items": 2, "mappings": 1} and repository.pending_confident(db) == 0
    ev = db.repo.execute("SELECT route, reviewer, comment FROM verification_events WHERE route='auto'").fetchall()
    assert len(ev) == 3 and all("Accepted automatically" in e["comment"] for e in ev)


def test_session_gets_the_mark_scheme_from_the_separate_document(env):
    db, paths, settings, tmp = env
    paper = _src(env, "paper.txt", "1 Solve 2x = 10 [1]\n" * 3)
    scheme = _src(env, "ms.txt", "1 x = 5 [1]\n" * 3)
    q = repository.add_manual_item(db, {"item_type": "question", "source_id": paper["source_id"], "subject_code": "MATH",
                                        "body_text": "Solve 2x = 10.", "question_label": "1", "max_marks": 1},
                                   [{"lo_code": "DEMO-M1.1", "bloom_level": "apply", "rationale": "t"}])
    m = repository.add_manual_item(db, {"item_type": "mark_scheme", "source_id": scheme["source_id"],
                                        "subject_code": "MATH", "body_text": "Answer: x = 5", "question_label": "1"}, [])
    item = repository.get_item(db, item_key=q)
    assert repository.bundle_mark_scheme(db, item) is None
    repository.link_items(db, q, m, "mark_scheme", set_by="system")
    assert repository.bundle_mark_scheme(db, item)["item_key"] == m
    # through a real session: the tutor's prompt carries the linked mark scheme
    from app.core import sessions
    from app.core.prompts import default_plan
    o = curriculum.objective(db, lo_code="DEMO-M1.1")
    sid = sessions.create_session(db, "MATH", "tutoring", [o["lo_id"]], "chatgpt", default_plan("MATH", "tutoring"))
    inp = sessions.gather_prompt_inputs(db, settings, sid)
    qs = [x for x in inp.questions if x["item_key"] == q]
    assert qs and qs[0]["mark_scheme"]["item_key"] == m


def test_search_and_bring_back(env):
    db = env[0]
    src = _src(env, "April 2024 paper.txt", "Questions\n" * 3)
    classify.apply(db, classify.plan(db, src["source_id"], (1, 1), json.dumps(ANSWER), {"DEMO-M1.1"}))
    rows = repository.search_items(db, "")
    k1 = next(r for r in rows if r["question_label"] == "1")
    assert [r["item_key"] for r in repository.search_items(db, k1["item_key"].lower())] == [k1["item_key"]]
    assert [r["question_label"] for r in repository.search_items(db, "Simplify")] == ["2"]
    assert len(repository.search_items(db, "April 2024")) == 3, "by document title"
    assert [r["question_label"] for r in repository.search_items(db, "3")] == ["3"]
    repository.review_item(db, k1["item_id"], "reject", "me", "wrong answer reported by a parent")
    assert [r["question_label"] for r in repository.search_items(db, "", status="rejected")] == ["1"]
    repository.bring_back(db, k1["item_id"], "me")
    assert repository.get_item(db, item_key=k1["item_key"])["review_status"] == "unverified"
    h = repository.item_history(db, k1["item_key"])
    assert [e["decision"] for e in h["events"]] == ["approved", "rejected", "restored"]


def test_all_items_screen(env, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QInputDialog
    QApplication.instance() or QApplication([])
    import app.ui.items_ui as iu
    import app.ui.pages_review as pr
    from app.ui.widgets import AppContext
    db, paths, settings, tmp = env
    src = _src(env, "paper.txt", "Questions\n" * 3)
    classify.apply(db, classify.plan(db, src["source_id"], (1, 1), json.dumps(ANSWER), {"DEMO-M1.1"}))
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: ("complaint: typo", True)))
    page = iu.AllItemsPage(AppContext(paths, settings, db))
    page.refresh()
    assert page.table.rowCount() == 3
    page.status.setCurrentIndex(page.status.findData("auto"))
    assert page.table.rowCount() == 2
    page.status.setCurrentIndex(page.status.findData("any"))
    page.q.setText("Simplify")
    page.refresh()
    page.table.selectRow(0)
    assert "Simplify 3x + 2x" in page.detail.toPlainText() and "automatically" in page.detail.toPlainText().lower()

    class FakeEdit:
        def __init__(self, parent, it):
            self.it = it

        def exec(self):
            return 1

        def value(self):
            return {"body_text": "Simplify 3x + 2x fully.", "answer_text": "5x", "max_marks": 1.0, "page_ref": None,
                    "question_label": "2", "subpart_label": None, "difficulty": None}
    monkeypatch.setattr(pr, "ItemEditDialog", FakeEdit)
    page.correct_btn.click()
    r = repository.search_items(db, "fully")[0]
    assert r["revision_no"] == 2 and r["review_status"] == "verified" and not r["auto"]
    page.table.selectRow(0)
    page.aside_btn.click()
    assert repository.search_items(db, "fully")[0]["review_status"] == "retired"
    page.table.selectRow(0)
    page.back_btn.click()
    assert repository.search_items(db, "fully")[0]["review_status"] == "unverified"


def test_verification_page_switch_and_button(env, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    import app.ui.pages_review as pr
    from app.ui.widgets import AppContext
    db, paths, settings, tmp = env
    src = _src(env, "paper.txt", "Questions\n" * 3)
    classify.apply(db, classify.plan(db, src["source_id"], (1, 1), json.dumps(ANSWER), {"DEMO-M1.1"}), auto=False)
    monkeypatch.setattr(pr, "ask", lambda *a, **k: True)
    monkeypatch.setattr(pr, "info", lambda *a, **k: None)
    vp = pr.VerificationPage(AppContext(paths, settings, db))
    vp.refresh()
    assert vp.auto_box.isChecked() and not vp.auto_row.isHidden() and "3" in vp.auto_note.text()
    vp.auto_btn.click()
    assert vp.auto_row.isHidden() and vp.table.rowCount() == 2
    vp.auto_box.setChecked(False)
    assert settings.get("auto_accept") is False
