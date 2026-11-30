"""v0.14.2: duplicates say where they are; forgiving JSON; pilot keeps question wording; wording on hover; Rename."""
import json

import pytest

from app.config import Paths, Settings
from app.core import batch, classify, curriculum, repository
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


def test_duplicate_says_where_even_when_filters_hide_it(env):
    db, paths, settings, tmp = env
    f = tmp / "MATHEMATICS_0862_01_Paper_1_April_2024.pdf.txt"
    f.write_text("Paper 1 April 2024\n" * 5)
    src = repository.import_file(db, paths, settings, f, {"title": "Old upload", "subject_code": "SCI"})
    repository.set_source_status(db, src["source_id"], lifecycle="retired")
    copy = tmp / "copy.txt"
    copy.write_bytes(f.read_bytes())
    res = batch.import_many(db, paths, settings, [(copy, {"title": "copy"})])
    assert res[0]["outcome"] == "new", "v0.15.0: identical files are kept"
    d = res[0]["duplicate_of"]
    assert "'Old upload'" in d and "Science" in d and "archived" in d and f.name in d
    # an older version of a document
    g = tmp / "v1.txt"
    g.write_text("first edition\n" * 5)
    s2 = repository.import_file(db, paths, settings, g, {"title": "Workbook", "subject_code": "MATH"})
    h = tmp / "v2.txt"
    h.write_text("second edition\n" * 5)
    repository.import_file(db, paths, settings, h, {"title": "Workbook", "new_revision_of": s2["source_id"]})
    again = repository.import_file(db, paths, settings, g, {"title": "x"}, allow_duplicate=False)
    assert again["outcome"] == "duplicate" and "older version 1" in again["where"]


@pytest.mark.parametrize("text", [
    '{“existing”: [], “document”: {“paper”: “1”}}',
    "{'existing': [], 'document': {'paper': '1', 'ok': true}}",
    '{\\"existing\\": [], \\"document\\": {\\"paper\\": \\"1\\"},}',
    'Sure!\n```json\n{"existing": [], "document": {"paper": "1"},}\n```\nHope this helps.',
])
def test_forgiving_json(env, text):
    db, paths, settings, tmp = env
    f = tmp / "p.txt"
    f.write_text("Question 1 [1]\n" * 3)
    src = repository.import_file(db, paths, settings, f, {"title": "P", "subject_code": "MATH"})
    pl = classify.plan(db, src["source_id"], (1, 1), text, set())
    assert [c.data["new"] for c in pl.changes if c.kind == "document"] == [{"paper": "1"}]


def test_pilot_protects_question_wording_and_shows_it(env):
    db, paths, settings, tmp = env
    f = tmp / "ms.txt"
    f.write_text("Question 1 Who gives the key? Answer: grandmother [1]\n" * 3)
    src = repository.import_file(db, paths, settings, f, {"title": "MS", "subject_code": "ENG"})
    codes = {o["lo_code"] for o in curriculum.objectives(db)}
    repository.apply_proposals(db, settings, src["source_id"], json.dumps({"items": [
        {"item_type": "question", "body_text": "Who gives the key?", "question_label": "1", "page_ref": "1"},
        {"item_type": "question", "body_text": "grandmother", "question_label": "1", "page_ref": "1"}]}), codes)
    k = [r[0] for r in db.repo.execute("SELECT item_key FROM content_items WHERE item_type='question' ORDER BY item_id")]
    text = classify.prompt(db, src["source_id"], 1, 1, [])
    assert "QUESTION WORDING" in text and "Never" in text and "general instructions to examiners" in text
    answer = json.dumps({
        "existing": [{"item_key": k[0], "action": "not_an_item", "reason": "Question-paper wording"},
                     {"item_key": k[1], "action": "revise", "item_type": "mark_scheme", "body_text": "the grandmother",
                      "reason": "Answer"}],
        "new_items": [{"ref": "N1", "item_type": "examiner_guidance", "body_text": "Instructions to Examiners: annotate"},
                      {"ref": "N2", "item_type": "examiner_guidance", "question_label": "1",
                       "body_text": "Accept 'gran'."}]})
    pl = classify.plan(db, src["source_id"], (1, 1), answer, codes)
    retire = next(c for c in pl.changes if c.kind == "retire")
    assert retire.selected is False, "setting a stored item aside needs the person's tick"
    assert any("General instructions to examiners" in p for p in pl.problems)
    assert [c.data["body_text"] for c in pl.changes if c.kind == "new"] == ["Accept 'gran'."]
    from app.ui.classify_ui import change_tooltip
    rev = next(c for c in pl.changes if c.kind == "revise")
    tip = change_tooltip(rev)
    assert "Now (wording)" in tip and "grandmother" in tip and "Proposed (wording)" in tip and "the grandmother" in tip
    assert "Who gives the key?" in change_tooltip(retire)
    res = classify.apply(db, pl)
    assert res["retire"] == 0 and repository.get_item(db, item_key=k[0])["review_status"] != "retired"


def test_rename_keeps_the_old_title(env):
    db, paths, settings, tmp = env
    f = tmp / "a.txt"
    f.write_text("x\n" * 3)
    src = repository.import_file(db, paths, settings, f, {"title": "April 2024", "subject_code": "MATH"})
    repository.rename_source(db, src["source_id"], "Maths Paper 1 April 2024", "Apurba")
    assert db.repo.execute("SELECT title FROM sources WHERE source_id=?", (src["source_id"],)).fetchone()[0] == \
        "Maths Paper 1 April 2024"
    h = repository.change_history(db, src["source_key"])[0]
    assert h["action"] == "rename" and json.loads(h["details_json"])["before"] == "April 2024"
    with pytest.raises(repository.RepositoryError):
        repository.rename_source(db, src["source_id"], "  ")
