"""0.4.0: importing many books/tests and processing them with the AI part by part."""
import json

from pypdf import PdfReader, PdfWriter

from app.core import batch, curriculum, repository


def _meta(title, subject="MATH"):
    return {"title": title, "subject_code": subject, "resource_role": "question", "source_type": "worksheet",
            "edition": "", "publication_date": "", "year": None, "paper": "", "retain_original": True}


def _text_file(tmp_path, name, pages=3, chars=500):
    # Plain-text sources are split into ~3,500-character sections at line breaks. Each file gets
    # unique text (identical files are rightly treated as duplicates).
    f = tmp_path / name
    line = f"Question text for testing in {name}. "
    f.write_text("".join(f"{i}. " + line * max(1, chars // len(line)) + "\n" for i in range(pages)))
    return f


def _source_id(db, title):
    return db.repo.execute("SELECT source_id FROM sources WHERE title=?", (title,)).fetchone()[0]


def test_import_many_continues_after_a_failure(env, tmp_path):
    db, paths, settings = env
    good = _text_file(tmp_path, "good.txt")
    missing = tmp_path / "missing.pdf"
    res = batch.import_many(db, paths, settings, [(missing, _meta("Missing")), (good, _meta("Good"))])
    assert [r["outcome"] for r in res][0] == "failed"
    assert res[1]["outcome"] in ("new", "imported", "new_revision") or res[1]["outcome"] != "failed"
    assert _source_id(db, "Good")


def test_plan_parts_splits_long_sources(env, tmp_path):
    db, paths, settings = env
    batch.import_many(db, paths, settings, [(_text_file(tmp_path, "long.txt", pages=60, chars=1600), _meta("Long"))])
    sid = _source_id(db, "Long")
    n = db.repo.execute("SELECT COUNT(*) FROM content_items WHERE source_id=? AND item_type='passage'", (sid,)).fetchone()[0]
    parts = batch.plan_parts(db, sid, part_chars=30000)
    assert len(parts) >= 3 and parts[0][0] == 1 and parts[-1][1] == n
    assert all(parts[i][1] + 1 == parts[i + 1][0] for i in range(len(parts) - 1))     # contiguous, no gaps


def test_queue_remembers_parts_and_skips_hand_processed_sources(env, tmp_path):
    db, paths, settings = env
    batch.import_many(db, paths, settings, [(_text_file(tmp_path, "a.txt"), _meta("Source A")),
                                            (_text_file(tmp_path, "b.txt"), _meta("Source B"))])
    a, b = _source_id(db, "Source A"), _source_id(db, "Source B")
    codes = {o["lo_code"] for o in curriculum.objectives(db)}
    answer = json.dumps({"items": [{"ref": "Q1", "item_type": "question", "body_text": "Question text for testing in a.txt.",
                                    "page_ref": "1", "confidence": "medium", "mappings": []}]})
    # B was processed by hand before the queue existed (a whole-source paste).
    repository.apply_proposals(db, settings, b, answer, codes)
    pending = batch.pending_parts(db)
    assert {p.source_id for p in pending} == {a}
    assert {p.source_id for p in batch.pending_parts(db, include_processed=True)} >= {a, b}
    part = pending[0]
    prompt = batch.part_prompt(db, part, [(c, "x") for c in sorted(codes)])
    assert part.title in prompt
    st = batch.store_part(db, settings, part, answer, codes)
    assert st["items"] == 1
    assert part.key in batch.done_parts(db, a)
    assert all(p.key != part.key or p.source_id != a for p in batch.pending_parts(db))


def test_demo_source_without_file_is_not_queued(env):
    db, _, _ = env
    assert batch.pending_parts(db) == []


def test_part_pdf_cuts_the_part_pages(env, tmp_path):
    db, paths, settings = env
    w = PdfWriter()
    for _ in range(6):
        w.add_blank_page(width=595, height=842)
    pdf = tmp_path / "book.pdf"
    with open(pdf, "wb") as fh:
        w.write(fh)
    batch.import_many(db, paths, settings, [(pdf, _meta("Book PDF"))])
    sid = _source_id(db, "Book PDF")
    rev = db.repo.execute("SELECT stored_path, source_key FROM sources s JOIN source_revisions r ON r.source_id=s.source_id "
                          "WHERE s.source_id=?", (sid,)).fetchone()
    part = batch.Part(sid, rev["source_key"], "Book PDF", "MATH", 2, 4, 1, 2, rev["stored_path"])
    out = batch.part_pdf(paths, part)
    assert out and len(PdfReader(str(out)).pages) == 3 and "p2-4" in out.name


def test_guess_meta_uses_app_vocabulary():
    for name in ("Checkpoint_Maths_2024_Paper1.pdf", "0862_MS_2023.pdf", "Science Workbook Unit 3.pdf",
                 "English curriculum framework.docx", "notes.txt"):
        g = batch.guess_meta(name)
        assert g["resource_role"] in repository.ROLES and g["source_type"] in repository.SOURCE_TYPES
    assert batch.guess_meta("0862_MS_2023.pdf")["resource_role"] == "mark_scheme"
    assert batch.guess_meta("Checkpoint_Maths_2024_Paper1.pdf")["subject_code"] == "MATH"
    assert batch.guess_meta("Checkpoint_Maths_2024_Paper1.pdf")["year"] == 2024


def test_prompt_example_is_never_stored_and_old_ones_are_cleaned(env, tmp_path):
    """0.6.1: pasting the prompt back (it contains an example answer) must not create questions."""
    db, paths, settings = env
    batch.import_many(db, paths, settings, [(_text_file(tmp_path, "p.txt"), _meta("P"))])
    sid = _source_id(db, "P")
    codes = {o["lo_code"] for o in curriculum.objectives(db)}
    prompt = repository.item_extraction_prompt(db, sid, [(c, "x") for c in sorted(codes)])
    st = repository.apply_proposals(db, settings, sid, prompt, codes)
    assert st["items"] == 0 and any("example text" in s for s in st["skipped"])
    # one stored by an older version is rejected (not deleted) by the clean-up
    db.repo.execute("INSERT INTO content_items(item_key, source_id, item_type, body_text, provenance, created_at, "
                    "updated_at) VALUES ('ITM-OLD', ?, 'question', '<question wording exactly as printed>', "
                    "'ai_proposed', datetime('now'), datetime('now'))", (sid,))
    assert repository.clean_placeholder_items(db) == 1
    row = db.repo.execute("SELECT review_status FROM content_items WHERE item_key='ITM-OLD'").fetchone()
    assert row[0] == "rejected"
    assert repository.clean_placeholder_items(db) == 0
