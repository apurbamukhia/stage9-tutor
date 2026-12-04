"""v0.16.4: scanned PDFs no longer stay at "0/3 pages" after text recognition, and documents whose AI answer was
pasted (whole document or a page range) count as done in the AI step."""
import json

import pytest
from pypdf import PdfWriter

from app.config import Paths, Settings
from app.core import curriculum, repository, workflow
from app.core.demo import DEMO_CURRICULUM
from app.db.connection import Database, now_iso


@pytest.fixture
def env(tmp_path):
    paths = Paths(tmp_path / "jane")
    paths.ensure()
    settings = Settings(paths.settings)
    db = Database(paths)
    db.open()
    curriculum.load_curriculum(db, DEMO_CURRICULUM)
    yield db, paths, settings, tmp_path
    db.close()


def _scan(env, name="scan.pdf", pages=3):
    db, paths, settings, tmp = env
    w = PdfWriter()
    for _ in range(pages):
        w.add_blank_page(width=200, height=200)       # blank pages = a scan without a text layer
    f = tmp / name
    with open(f, "wb") as fh:
        w.write(fh)
    return repository.import_file(db, paths, settings, f, {"title": name, "subject_code": "MATH"})


def _row(db, sid):
    return next(r for r in repository.list_sources(db, None, None, None, None, None) if r["source_id"] == sid)


def _items(env, sid, part=None):
    db, paths, settings, tmp = env
    codes = {o["lo_code"] for o in curriculum.objectives(db)}
    items = [{"item_type": "question", "body_text": "Work out 3 + 4.", "question_label": "1", "page_ref": "1",
              "confidence": "high"}]
    repository.apply_proposals(db, settings, sid, json.dumps({"items": items}), codes, part)


def test_pages_read_by_text_recognition_count(env):
    db = env[0]
    src = _scan(env)
    r = _row(db, src["source_id"])
    assert (r["pages_with_text"], r["page_count"]) == (0, 3)
    rev = db.repo.execute("SELECT revision_id FROM source_revisions WHERE source_id=? AND is_current=1",
                          (src["source_id"],)).fetchone()[0]
    db.repo.executemany("INSERT INTO page_texts(revision_id, page_no, text, method, chars, created_at) "
                        "VALUES (?,?,?,?,?,?)",
                        [(rev, 1, "Question one", "ocr", 12, now_iso()), (rev, 2, "Question two", "ocr", 12, now_iso()),
                         (rev, 3, "", "none", 0, now_iso())])
    assert _row(db, src["source_id"])["pages_with_text"] == 2


def test_pasted_answer_for_a_scan_counts_as_done(env):
    db = env[0]
    src = _scan(env)
    assert not workflow.all_steps(db)[src["source_id"]]["ai"]["done"]
    _items(env, src["source_id"])
    ai = workflow.all_steps(db)[src["source_id"]]["ai"]
    assert ai["state"] == "done" and ai["done"]


def test_pasted_answer_for_a_text_document_counts_as_done(env):
    db, paths, settings, tmp = env
    f = tmp / "paper.txt"
    f.write_text("Question 1. Work out 3 + 4.\n" * 40)
    src = repository.import_file(db, paths, settings, f, {"title": "Paper", "subject_code": "MATH",
                                                          "source_type": "other"})
    sid = src["source_id"]
    assert workflow.all_steps(db)[sid]["ai"]["state"] == "pending"
    _items(env, sid)                                   # older whole-document paste
    assert workflow.all_steps(db)[sid]["ai"]["state"] == "done"


def test_pasted_page_range_counts_as_that_part(env):
    db, paths, settings, tmp = env
    f = tmp / "paper.txt"
    f.write_text("Question 1. Work out 3 + 4.\n" * 40)
    src = repository.import_file(db, paths, settings, f, {"title": "Paper", "subject_code": "MATH",
                                                          "source_type": "other"})
    sid = src["source_id"]
    from app.core import batch
    parts = batch.plan_parts(db, sid)
    _items(env, sid, parts[0])
    ai = workflow.all_steps(db)[sid]["ai"]
    assert ai["parts_done"] == 1
    assert ai["state"] == ("done" if len(parts) == 1 else "partly")


def test_viewer_shows_only_the_item_pages(env):
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from app.ui import studio_api
    db, paths, settings, tmp = env
    src = _scan(env, "book.pdf", pages=5)
    codes = sorted(o["lo_code"] for o in curriculum.objectives(db))
    items = [{"item_type": "explanation", "body_text": "Adding fractions with the same denominator.", "page_ref": "3-4",
              "confidence": "high", "objective_mappings": [{"lo_code": codes[0], "rationale": "teaches it"}]}]
    repository.apply_proposals(db, settings, src["source_id"], json.dumps({"items": items}), set(codes))
    key = db.repo.execute("SELECT item_key FROM content_items WHERE source_id=? AND item_type='explanation'",
                          (src["source_id"],)).fetchone()[0]

    class Ctx:
        pass
    ctx = Ctx()
    ctx.db, ctx.paths, ctx.settings = db, paths, settings
    v = studio_api.link_view(ctx, key, codes[0])
    assert v["pages"] == [3, 4] and not v["why"] and "fractions" in v["text"]
    img = studio_api.page_image(ctx, key, 3)
    assert img["src"].startswith("data:image/jpeg;base64,") and img["of"] == 5
    assert "beyond the end" in studio_api.page_image(ctx, key, 9)["error"]


def _ctx(env):
    class Ctx:
        pass
    c = Ctx()
    c.db, c.paths, c.settings = env[0], env[1], env[2]
    return c


def _chapter(env, body, page_ref):
    """A 5-page chapter whose pages are printed 19-23 in the book; one item on printed page 21."""
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    db, paths, settings, tmp = env
    src = _scan(env, "chapter.pdf", pages=5)
    rev = db.repo.execute("SELECT revision_id FROM source_revisions WHERE source_id=?", (src["source_id"],)).fetchone()[0]
    texts = {1: "Sentences\nIntroduction to the chapter\n19", 2: "Reading the extract carefully\n20",
             3: "Activity\nFind one example of each of the four main types of sentences in the extract.\n21",
             4: "More practice with commas\n22", 5: "Review questions\n23"}
    db.repo.executemany("INSERT INTO page_texts(revision_id, page_no, text, method, chars, created_at) VALUES (?,?,?,?,?,?)",
                        [(rev, n, t, "text", len(t), now_iso()) for n, t in texts.items()])
    items = [{"item_type": "question", "body_text": body, "question_label": "2a", "page_ref": page_ref,
              "confidence": "high"}]
    repository.apply_proposals(db, settings, src["source_id"], json.dumps({"items": items}),
                               {o["lo_code"] for o in curriculum.objectives(db)})
    return db.repo.execute("SELECT item_key FROM content_items WHERE source_id=? AND item_type='question'",
                           (src["source_id"],)).fetchone()[0]


def test_book_page_number_is_found_by_the_item_text(env):
    from app.ui import studio_api
    key = _chapter(env, "Find one example of each of the four main types of sentences in the extract. simple sentence", "21")
    v = studio_api.link_view(_ctx(env), key)
    assert v["pages"] == [3] and "text" in v["how"]


def test_book_page_number_is_found_by_the_printed_number(env):
    from app.ui import studio_api
    key = _chapter(env, "Underline the verbs.", "21")          # too short to match by text
    v = studio_api.link_view(_ctx(env), key)
    assert v["pages"] == [3] and "printed" in v["how"]
