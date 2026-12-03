"""v0.16.1: Kagay Jr Studio's overview - content per subject and per syllabus point."""
from __future__ import annotations

from app.core import coverage
from app.db.connection import now_iso


def _source(db, key, title, stype, role, subject="MATH"):
    ts = now_iso()
    return db.repo.execute(
        "INSERT INTO sources(source_key, title, subject_code, resource_role, source_type, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?,?)", (key, title, subject, role, stype, ts, ts)).lastrowid


def _item(db, key, source_id, itype, lo, label=None, verified=False, bundle=None, page="12"):
    ts = now_iso()
    db.repo.execute(
        "INSERT INTO content_items(item_key, source_id, item_type, subject_code, question_label, page_ref, body_text, "
        "bundle_key, provenance, review_status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (key, source_id, itype, "MATH", label, page, "text", bundle, "ai_proposed",
         "verified" if verified else "unverified", ts, ts))
    if lo:
        db.repo.execute("INSERT INTO item_mappings(item_key, lo_code, bloom_level, rationale, confidence, status, "
                        "proposed_by, created_at) VALUES (?,?,?,?,?,?,?,?)",
                        (key, lo, "apply", "test", "high", "verified" if verified else "proposed", "ai", ts))


def test_point_cards_count_textbook_workbook_and_papers(env):
    db, paths, settings = env
    lo = next(p.lo_code for p in coverage.subject(db, "MATH").points if not p.links)
    tb = _source(db, "SRC-TB1", "Coursebook 9", "textbook", "teaching_material")
    wb = _source(db, "SRC-WB1", "Workbook 9", "workbook", "question")
    pp = _source(db, "SRC-PP1", "April 2024 Paper 1", "past_paper", "question")
    _item(db, "ITM-T1", tb, "explanation", lo, verified=True)
    _item(db, "QST-W1", wb, "question", lo, "3")
    _item(db, "QST-P1", pp, "question", lo, "7", verified=True, bundle="B7")
    _item(db, "MSK-P1", pp, "mark_scheme", None, "7", verified=True, bundle="B7")
    _item(db, "QST-P2", pp, "question", lo, "8")
    tile = coverage.subject(db, "MATH")
    card = next(p for p in tile.points if p.lo_code == lo)
    assert (card.count("textbook"), card.count("workbook"), len(card.paper_questions)) == (1, 1, 2)
    assert card.with_mark_scheme == 1
    assert card.state == "thin" and "1 without mark scheme" in card.gaps
    assert card.to_check == 2                    # the workbook question and Q8 are not checked yet
    assert tile.documents["textbook"] >= 1 and tile.documents["workbook"] >= 1 and tile.documents["paper"] >= 1
    # Q8 gets its mark scheme: the point becomes ready
    _item(db, "MSK-P2", pp, "mark_scheme", None, "8", bundle="B8")
    db.repo.execute("UPDATE content_items SET bundle_key='B8' WHERE item_key='QST-P2'")
    card = next(p for p in coverage.subject(db, "MATH").points if p.lo_code == lo)
    assert card.state == "ready" and card.gaps == []
    # an objective with nothing linked is empty
    others = [p for p in coverage.subject(db, "MATH").points if not p.links]
    assert all(p.state == "empty" for p in others)


def test_kinds():
    assert coverage.kind_of("textbook", "teaching_material") == "textbook"
    assert coverage.kind_of("worksheet", "question") == coverage.kind_of("workbook", "question") == "workbook"
    assert coverage.kind_of("past_paper", "question") == "paper"
    assert coverage.kind_of("official_mark_scheme", "mark_scheme") == "paper"
    assert coverage.kind_of("scheme_of_work", "teaching_material") == "other"
