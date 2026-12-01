"""v0.14.0 pilot: AI classification and extraction - proposals reviewed first, nothing deleted, history kept."""
import json
import os

import pytest

from app.config import Paths, Settings
from app.core import classify, curriculum, repository
from app.core.demo import DEMO_CURRICULUM
from app.db.connection import Database

SCHEME = """Cambridge Lower Secondary Checkpoint English 0861 Paper 1 Mark Scheme May 2024
Question 1 Answer: the narrator's grandmother [1]
Question 2 Answer: any two of: dark, cold, silent [2]
Question 3 Award 1 mark for each valid point up to 3 [3]
"""
PAPER = """Cambridge Lower Secondary Checkpoint English 0861 Paper 1 May 2024
1 Who gives the narrator the key? [1]
2 Give two words that describe the cellar. [2]
3 Explain how the writer builds tension. [3]
"""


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


def _source(env, name, text, items):
    db, paths, settings, tmp = env
    f = tmp / name
    f.write_text(text)
    src = repository.import_file(db, paths, settings, f, {"title": name, "subject_code": "MATH",
                                                          "source_type": "other"})
    codes = {o["lo_code"] for o in curriculum.objectives(db)}
    repository.apply_proposals(db, settings, src["source_id"], json.dumps({"items": items}), codes)
    keys = [r[0] for r in db.repo.execute("SELECT item_key FROM content_items WHERE source_id=? AND item_type!='passage' "
                                          "ORDER BY item_id", (src["source_id"],))]
    return src, keys


def _scheme(env):
    # what the library looks like today: mark-scheme entries stored as "questions", plus a heading stored as one
    return _source(env, "0861-English-May-2024-Checkpoint-Mark-Scheme-1.txt", SCHEME, [
        {"item_type": "question", "body_text": "the narrator's grandmother", "question_label": "1", "page_ref": "1",
         "confidence": "medium"},
        {"item_type": "question", "body_text": "any two of: dark, cold, silent", "question_label": "2", "page_ref": "1",
         "confidence": "medium"},
        {"item_type": "question", "body_text": "Cambridge Lower Secondary Checkpoint English Mark Scheme",
         "page_ref": "1", "confidence": "low"}])


def _answer(keys):
    return json.dumps({
        "document": {"subject": "ENG", "document_type": "mark_scheme", "origin": "official", "series": "May 2024",
                     "paper": "1", "confidence": "high"},
        "existing": [
            {"item_key": keys[0], "action": "revise", "item_type": "mark_scheme", "max_marks": 1,
             "reason": "This is the answer from the mark scheme, not a question"},
            {"item_key": keys[1], "action": "revise", "item_type": "mark_scheme", "max_marks": 2,
             "reason": "Mark-scheme entry"},
            {"item_key": keys[2], "action": "not_an_item", "reason": "Page heading"},
            {"item_key": "QST-NOTHERE", "action": "keep"}],
        "new_items": [
            {"ref": "N1", "item_type": "mark_scheme", "question_label": "3", "page_ref": "1", "max_marks": 3,
             "body_text": "Award 1 mark for each valid point up to 3", "confidence": "high"},
            {"ref": "N2", "item_type": "examiner_guidance", "question_label": "3", "page_ref": "1",
             "body_text": "Credit references to short sentences and the dark setting.", "confidence": "medium"},
            {"ref": "N3", "item_type": "question", "body_text": "<question wording exactly as printed>"}],
        "mappings": [{"item": keys[0], "lo_code": "DEMO-M1.1", "bloom_level": "remember", "rationale": "recall"},
                     {"item": "N1", "lo_code": "NOT-A-CODE", "bloom_level": "analyse"}],
        "assets": [{"item": "N1", "kind": "table", "page_ref": "1", "description": "Marking grid",
                    "content": "| Points | Marks |\n|---|---|\n| 3 | 3 |", "content_format": "markdown"}],
    })


def test_prompt_lists_stored_items_and_rules(env):
    db = env[0]
    src, keys = _scheme(env)
    text = classify.prompt(db, src["source_id"], 1, 1, [("DEMO-M1.1", "Example objective")], "part 1 of 1")
    assert classify.TASK in text and all(k in text for k in keys)
    assert "Copy wording exactly" in text and "DEMO-M1.1" in text and "grandmother" in text
    with pytest.raises(repository.RepositoryError, match="prompt"):
        classify.plan(db, src["source_id"], (1, 1), text, {"DEMO-M1.1"})
    with pytest.raises(repository.RepositoryError):
        classify.plan(db, src["source_id"], (1, 1), json.dumps({"items": []}), {"DEMO-M1.1"})


def test_plan_then_apply_only_ticked_changes_keeping_history(env):
    db = env[0]
    src, keys = _scheme(env)
    rows_before = db.repo.execute("SELECT COUNT(*) FROM content_items").fetchone()[0]
    codes = {o["lo_code"] for o in curriculum.objectives(db)}
    pl = classify.plan(db, src["source_id"], (1, 1), _answer(keys), codes)
    assert pl.counts() == {"document": 1, "revise": 2, "retire": 1, "new": 2, "mapping": 1, "asset": 1}
    assert any("QST-NOTHERE" in p for p in pl.problems)
    assert any("NOT-A-CODE" in p for p in pl.problems)
    assert any("N3" in p for p in pl.problems), "the prompt's placeholder text is never stored"
    # planning alone changes nothing
    assert db.repo.execute("SELECT COUNT(*) FROM content_items").fetchone()[0] == rows_before
    # the person disagrees with setting the heading aside
    next(c for c in pl.changes if c.kind == "retire").selected = False
    res = classify.apply(db, pl, "Apurba")
    assert res["revise"] == 2 and res["retire"] == 0 and res["new"] == 2 and res["asset"] == 1

    # same permanent key, new revision, old revision kept
    item = repository.get_item(db, item_key=keys[0])
    assert item["item_type"] == "mark_scheme" and item["revision_no"] == 2 and item["max_marks"] == 1
    old = db.repo.execute("SELECT * FROM content_items WHERE item_key=? AND revision_no=1", (keys[0],)).fetchone()
    assert old["is_current"] == 0 and old["item_type"] == "question"
    assert item["correction_reason"].startswith("This is the answer")
    assert repository.get_item(db, item_key=keys[2])["review_status"] != "retired"
    assert db.repo.execute("SELECT COUNT(*) FROM content_items").fetchone()[0] == rows_before + 2 + 2, \
        "nothing deleted: two new revisions and two new items"
    hist = repository.change_history(db, keys[0])
    assert hist and hist[0]["action"] == "ai_revise" and hist[0]["confirmed_by"] == "Apurba"

    s = db.repo.execute("SELECT * FROM sources WHERE source_id=?", (src["source_id"],)).fetchone()
    assert (s["subject_code"], s["resource_role"], s["source_type"], s["origin"], s["year"], s["publication_date"],
            s["paper"]) == ("ENG", "mark_scheme", "official_mark_scheme", "official", 2024, "2024-05", "1")
    assert repository.change_history(db, src["source_key"])[0]["action"] == "classify_document"
    assert db.repo.execute("SELECT kind, content_format FROM item_assets").fetchone()[:] == ("table", "markdown")
    m = db.repo.execute("SELECT bloom_level, status FROM item_mappings WHERE item_key=? AND lo_code='DEMO-M1.1'",
                        (keys[0],)).fetchone()
    assert m[:] == ("remember", "verified"), "v0.15.5: medium confidence (the default) is accepted automatically"
    assert classify.done_parts(db, src["source_id"]) == {(1, 1)}
    # running the same answer again proposes nothing new for what is already done
    again = classify.plan(db, src["source_id"], (1, 1), _answer(keys), codes)
    assert again.counts().get("revise", 0) == 0 and again.counts().get("new", 0) == 0


def test_mark_scheme_links_to_its_question_paper(env):
    db = env[0]
    scheme, skeys = _scheme(env)
    codes = {o["lo_code"] for o in curriculum.objectives(db)}
    classify.apply(db, classify.plan(db, scheme["source_id"], (1, 1), _answer(skeys), codes))
    paper, pkeys = _source(env, "0861-English-May-2024-Checkpoint-Paper-1.txt", PAPER, [
        {"item_type": "question", "body_text": "Who gives the narrator the key?", "question_label": "1", "page_ref": "1"},
        {"item_type": "question", "body_text": "Give two words that describe the cellar.", "question_label": "2",
         "page_ref": "1"},
        {"item_type": "question", "body_text": "Explain how the writer builds tension.", "question_label": "3",
         "page_ref": "1"}])
    answer = json.dumps({"document": {"subject": "ENG", "document_type": "question_paper", "origin": "official",
                                      "series": "May 2024", "paper": "1"},
                         "existing": [{"item_key": k, "action": "keep"} for k in pkeys]})
    pl = classify.plan(db, paper["source_id"], (1, 1), answer, codes)
    assert pl.kept == 3 and pl.counts() == {"document": 1}
    res = classify.apply(db, pl)
    assert classify.partner(db, paper["source_id"]) == scheme["source_id"]
    assert res["links"] == 4, "questions 1-3 to their mark-scheme entries, question 3 to its examiner guidance"
    links = repository.links_for(db, pkeys[2])
    assert sorted(l["link_type"] for l in links) == ["examiner_guidance", "mark_scheme"]
    assert classify.link_pair(db, paper["source_id"]) == 0, "linking again adds nothing"


def test_pilot_screen(env, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from app.ui import classify_ui
    from app.ui.widgets import AppContext
    db, paths, settings, _ = env
    src, keys = _scheme(env)
    monkeypatch.setattr(classify_ui.QDesktopServices, "openUrl", lambda *a: True)
    published = []
    import app.ui.content_ui as cu
    monkeypatch.setattr(cu, "auto_publish", lambda *a, **k: published.append(a[2]))
    ctx = AppContext(paths, settings, db)
    row = next(r for r in repository.list_sources(db) if r["source_id"] == src["source_id"])
    d = classify_ui.ClassifyDialog(None, ctx, dict(row))
    d.copy_btn.click()                                   # the real buttons, as on Jane
    assert classify.TASK in QApplication.clipboard().text()
    d.paste_btn.click()
    assert "prompt" in d.result.text() and d.plan is None
    QApplication.clipboard().setText("Here you go:\n```json\n" + _answer(keys) + "\n```")
    d.paste_btn.click()
    assert d.plan and d.apply_btn.isEnabled(), d.result.text()
    # untick the "set aside" group in the tree
    for i in range(d.tree.topLevelItemCount()):
        g = d.tree.topLevelItem(i)
        if g.text(0).startswith("Not real items"):
            g.child(0).setCheckState(0, Qt.Unchecked)
    d.apply_btn.click()
    assert "Applied" in d.result.text() and "Every part" in d.result.text()
    assert repository.get_item(db, item_key=keys[0])["item_type"] == "mark_scheme"
    assert repository.get_item(db, item_key=keys[2])["review_status"] != "retired"
    d.accept()
    assert published and "Classified with AI" in published[0]
