"""v0.15.1: AI answers that use their own field names are understood; anything left out says exactly why."""
import json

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
    f = tmp_path / "paper.txt"
    f.write_text("1 Youssef thinks of a number, n. He adds 3 ......\n2 200^-3 = 1/200^w Write the value of w. [1]\n" * 2)
    src = repository.import_file(db, paths, settings, f, {"title": "April 2024", "subject_code": "MATH"})
    yield db, src
    db.close()


CHATGPT_STYLE = {
    "document": {"subject": "MATH", "document_type": "question_paper", "origin": "official", "series": "April 2024",
                 "paper": "1"},
    "existing": [],
    "new_items": [
        {"ref": "N1", "type": "Question", "question": "1", "text": "Youssef thinks of a number, n. He adds 3. "
         "Write the correct inequality signs to complete the inequality. -5 ...... n + 3 ...... 17", "marks": "1",
         "page": 2},
        {"ref": "N2", "kind": "question_part", "question_number": "2", "wording": "Write the value of w.",
         "max_marks": 1, "page_ref": "2"},
        {"ref": "N3", "notes": "the AI forgot the wording"},
    ],
    "mappings": [{"ref": "N1", "objective": "DEMO-M1.1", "bloom": "Apply"}],
    "assets": [
        {"for": "N1", "type": "diagram", "page": 2, "description": "Number line with blanks"},
        {"item_ref": "N2", "kind": "equation", "content": "200^{-3} = \\frac{1}{200^{w}}", "content_format": "latex"},
        {"item": "N3", "kind": "table", "description": "belongs to the item that was left out"},
    ],
}


def test_chatgpt_field_names_are_understood(env):
    db, src = env
    pl = classify.plan(db, src["source_id"], (1, 1), json.dumps(CHATGPT_STYLE), {"DEMO-M1.1"})
    new = [c for c in pl.changes if c.kind == "new"]
    assert [(c.data["item_type"], c.data["question_label"], c.data["max_marks"], c.data["page_ref"]) for c in new] == \
        [("question", "1", 1.0, "2"), ("question", "2", 1, "2")]
    assert new[0].data["body_text"].startswith("Youssef thinks")
    assert pl.counts()["mapping"] == 1 and pl.counts()["asset"] == 2
    msg = next(p for p in pl.problems if "N3" in p and "New item" in p)
    assert "no wording" in msg and "fields received: notes, ref" in msg
    assert any("that item was left out above" in p for p in pl.problems)
    res = classify.apply(db, pl)
    assert res["new"] == 2 and res["asset"] == 2 and res["mapping"] == 1
    eq = db.repo.execute("SELECT content, content_format FROM item_assets WHERE kind='equation'").fetchone()
    assert eq[:] == ("200^{-3} = \\frac{1}{200^{w}}", "latex")


def test_question_number_is_never_taken_for_wording(env):
    db, src = env
    ans = {"new_items": [{"ref": "N1", "item_type": "question", "question": "3(a)"}]}
    pl = classify.plan(db, src["source_id"], (1, 1), json.dumps(ans), set())
    assert not [c for c in pl.changes if c.kind == "new"]
    assert "no wording" in pl.problems[0]


def test_window_warns_when_most_items_are_unusable(env, tmp_path, monkeypatch):
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    import app.ui.classify_ui as cu
    from app.config import Paths, Settings
    from app.ui.widgets import AppContext
    db, src = env
    paths = Paths(tmp_path)
    monkeypatch.setattr(cu.QDesktopServices, "openUrl", lambda *a: True)
    row = next(r for r in repository.list_sources(db) if r["source_id"] == src["source_id"])
    d = cu.ClassifyDialog(None, AppContext(paths, Settings(paths.settings), db), dict(row))
    d.copy_btn.click()
    bad = {"new_items": [{"ref": f"N{i}", "foo": "bar"} for i in range(5)]}
    d._paste(json.dumps(bad))
    assert "don't apply yet" in d.next.text() and d.waiting, "keeps watching for the AI's corrected answer"
    d._paste(json.dumps(CHATGPT_STYLE))
    assert "Apply ticked changes" in d.next.text()
    d.reject()


def test_mark_scheme_rows_without_wording_are_kept(env):
    """The real case: Maths 0862/01 April 2024 mark scheme, 29 rows, each with an answer but no question wording."""
    db, src = env
    rows = [{"ref": "N1", "item_type": "mark_scheme", "question_label": "1", "answer": "(-5) <= (n + 3) < (17)",
             "marks": 1, "guidance": "Both signs in the correct order for the mark.", "page": 3},
            {"ref": "N2", "type": "mark_scheme", "question_number": "3", "answer_text": "(x =) 10, (y =) 4", "marks": 2,
             "part_marks": "Award 1 mark for x = 10 or y = 4", "page_ref": "3"},
            {"ref": "N3", "item_type": "mark_scheme", "question_label": "9", "subpart_label": None,
             "answer": "Number line: open circle at -2, filled circle at 4, joined", "marks": 1}]
    ans = {"new_items": rows, "assets": [{"item": "N3", "kind": "diagram", "page_ref": "4",
                                          "description": "Number line from -5 to 6"}]}
    pl = classify.plan(db, src["source_id"], (1, 1), json.dumps(ans), set())
    new = {c.ref: c.data for c in pl.changes if c.kind == "new"}
    assert set(new) == {"N1", "N2", "N3"}, pl.problems
    assert new["N1"]["body_text"] == "Answer: (-5) <= (n + 3) < (17)\nGuidance: Both signs in the correct order for the mark."
    assert new["N1"]["answer_text"] == "(-5) <= (n + 3) < (17)"
    assert "Part marks: Award 1 mark" in new["N2"]["body_text"] and new["N2"]["max_marks"] == 2
    assert pl.counts()["asset"] == 1 and not pl.problems
