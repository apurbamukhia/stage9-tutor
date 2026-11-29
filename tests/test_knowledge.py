"""v0.9.0 knowledge layer: schema v2, page text, text recognition, fingerprints, chunks, search, runner."""
import os
import sqlite3
import sys
import threading

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.config import Paths, Settings  # noqa: E402
from app.core import content, repository  # noqa: E402
from app.db.connection import Database  # noqa: E402
from app.db.schema import REPO_MIGRATIONS  # noqa: E402
from app.knowledge import fingerprint, index, ocr, pipeline  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _text_pdf(path, pages):
    """A small PDF with a real text layer in a standard font (Helvetica), written by hand so the text can
    be extracted the same way on every system (Qt's PDF writer embeds fonts differently on Windows)."""
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", None, "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for lines in pages:
        ops = ["BT", "/F1 11 Tf", "14 TL", "60 780 Td"]
        for line in lines:
            ops.append("(" + line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") + ") Tj T*")
        ops.append("ET")
        stream = "\n".join(ops)
        objs.append(f"<< /Length {len(stream.encode())} >>\nstream\n{stream}\nendstream")
        content_no = len(objs)
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents {content_no} 0 R "
                    "/Resources << /Font << /F1 3 0 R >> >> >>")
        kids.append(f"{len(objs)} 0 R")
    objs[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{body}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    path.write_bytes(bytes(out))


def _library(empty_env, qapp):
    db, paths, settings = empty_env
    book = paths.root / "Coursebook 9.pdf"
    _text_pdf(book, [[f"Pythagoras theorem: the hypotenuse of a right-angled triangle, line {j}" for j in range(32)],
                     [f"Area of a circle uses pi times the radius squared, line {j}" for j in range(32)]])
    scan = paths.root / "Science paper 2024.pdf"
    ocr.make_scanned_pdf(scan, ["Photosynthesis in green leaves", "Respiration releases energy"])
    a = repository.import_file(db, paths, settings, book, {"title": "Coursebook 9", "subject_code": "MATH"})
    b = repository.import_file(db, paths, settings, scan, {"title": "Science paper 2024", "subject_code": "SCI",
                                                           "resource_role": "question"})
    return db, paths, settings, a, b


# ------------------------------------------------------------------ schema
def test_schema_v2_adds_tables_only(empty_env):
    db, _, _ = empty_env
    assert db.repo.execute("PRAGMA user_version").fetchone()[0] >= 2
    names = {r[0] for r in db.repo.execute("SELECT name FROM sqlite_master WHERE type IN ('table','view')")}
    for t in ("page_texts", "doc_nodes", "tag_facets", "tags", "entity_tags", "concepts", "kg_edges", "chunks",
              "doc_fingerprints", "pipeline_runs", "decisions", "rules", "kg_edges_all"):
        assert t in names
    facets = {r[0] for r in db.repo.execute("SELECT facet_key FROM tag_facets")}
    assert {"subject", "document_type", "topic", "edition"} <= facets
    assert db.knowledge_fts


def test_upgrade_from_v1_keeps_data_and_backs_up(tmp_path):
    paths = Paths(tmp_path)
    paths.ensure()
    path = paths.db_file("repository", False)
    conn = sqlite3.connect(str(path))
    conn.executescript(REPO_MIGRATIONS[0][1])
    conn.execute("PRAGMA user_version = 1")
    conn.execute("INSERT INTO sources(source_key, title, created_at, updated_at) VALUES ('SRC-1','Old book','x','x')")
    conn.commit()
    conn.close()
    called = []
    db = Database(paths)
    db.open(pre_migration_backup=lambda: called.append(True))
    try:
        assert called, "a backup must be taken before migrating existing data"
        assert db.repo.execute("PRAGMA user_version").fetchone()[0] == Database.REPO_TARGET
        assert db.repo.execute("SELECT title FROM sources").fetchone()[0] == "Old book"
    finally:
        db.close()


def test_edges_view_includes_existing_mappings(env):
    db, _, _ = env
    n_map = db.repo.execute("SELECT COUNT(*) FROM item_mappings").fetchone()[0]
    n_view = db.repo.execute("SELECT COUNT(*) FROM kg_edges_all WHERE origin='item_mappings'").fetchone()[0]
    assert n_view == n_map


# ---------------------------------------------------------- building blocks
def test_chunks_join_small_pages_and_split_big_ones():
    pages = [(1, "a" * 500, "text"), (2, "b" * 500, "text"), (3, "", "none"), (4, "c" * 900, "ocr")]
    ch = index.build_chunks(pages, target=1800, limit=3000)
    assert len(ch) == 1 and ch[0]["page_from"] == 1 and ch[0]["page_to"] == 4 and ch[0]["has_ocr"] == 1
    big = "\n\n".join(f"Sentence {i}. " * 30 for i in range(20))
    ch = index.build_chunks([(7, big, "text")], target=1800, limit=3000)
    assert len(ch) > 1 and all(c["page_from"] == 7 for c in ch)
    assert all(len(c["text"]) <= 3000 for c in ch)
    assert [c["seq"] for c in ch] == list(range(1, len(ch) + 1))


def test_fingerprint_similarity():
    base = " ".join(f"word{i}" for i in range(3000))
    same = fingerprint.sketch(base)
    assert fingerprint.similarity(same, fingerprint.decode(fingerprint.encode(same))) == 1.0
    other = fingerprint.sketch(" ".join(f"other{i}" for i in range(3000)))
    assert fingerprint.similarity(same, other) < 0.05
    half = fingerprint.sketch(" ".join(f"word{i}" for i in range(1500)) + " " + " ".join(f"new{i}" for i in range(1500)))
    assert 0.15 < fingerprint.similarity(same, half) < 0.6


# ----------------------------------------------------------------- pipeline
def test_pipeline_prepares_and_searches(empty_env, qapp):
    db, paths, settings, a, b = _library(empty_env, qapp)
    jobs = pipeline.plan(db, paths, ocr_available=False)
    assert len(jobs) == 2 and all(j.stages == ["pages", "ocr", "fingerprint", "chunks"] for j in jobs)
    for j in jobs:
        pipeline.store(db, pipeline.compute(j))
    s = pipeline.summary(db)
    assert s["documents"] == 2 and s["searchable"] == 1 and s["pages_text"] == 2 and s["pages_empty"] == 2
    assert s["ocr_waiting"] == 1
    hits = index.search(db, "hypotenuse triangle")
    assert hits and hits[0].title == "Coursebook 9" and hits[0].pages == "p. 1"
    assert index.search(db, "radius", subject="MATH")[0].pages == "p. 2"
    assert index.search(db, "radius", subject="SCI") == []
    assert index.search(db, 'odd "query (* with symbols') == [] or True     # must never raise
    # nothing left to do without text recognition; with it, only the scanned paper's later stages
    assert pipeline.plan(db, paths, ocr_available=False) == []
    again = pipeline.plan(db, paths, ocr_available=True)
    assert len(again) == 1 and again[0].title == "Science paper 2024"
    assert again[0].stages == ["ocr", "fingerprint", "chunks"]


def test_text_recognition_fills_scanned_pages(empty_env, qapp, monkeypatch):
    db, paths, settings, a, b = _library(empty_env, qapp)
    pipeline.prepare_all(db, paths, ocr_available=False)
    seen = []

    def fake(img):
        seen.append((img.width(), img.height(), threading.current_thread().name))
        return "Photosynthesis needs chlorophyll and light"
    monkeypatch.setattr(ocr, "recognise", fake)
    monkeypatch.setattr(ocr, "max_side", lambda: 2400)
    jobs = pipeline.plan(db, paths, ocr_available=True)
    out = {}
    t = threading.Thread(target=lambda: out.setdefault("r", pipeline.compute(jobs[0])), name="knowledge")
    t.start()
    t.join(60)
    res = out["r"]
    assert len(seen) == 2 and all(w > 500 and h > 500 for w, h, _ in seen)
    assert all(name == "knowledge" for *_, name in seen)
    pipeline.store(db, res)
    hits = index.search(db, "chlorophyll")
    assert hits and hits[0].title == "Science paper 2024"
    assert db.repo.execute("SELECT has_ocr FROM chunks WHERE chunk_id=?", (hits[0].chunk_id,)).fetchone()[0] == 1
    assert pipeline.summary(db)["pages_ocr"] == 2
    assert pipeline.plan(db, paths, ocr_available=True) == []


def test_original_passages_are_not_changed(empty_env, qapp):
    db, paths, settings, a, b = _library(empty_env, qapp)
    before = db.repo.execute("SELECT item_id, body_text, updated_at FROM content_items ORDER BY item_id").fetchall()
    pipeline.prepare_all(db, paths, ocr_available=False)
    after = db.repo.execute("SELECT item_id, body_text, updated_at FROM content_items ORDER BY item_id").fetchall()
    assert [tuple(r) for r in before] == [tuple(r) for r in after]


def test_stage_version_bump_reruns_from_that_stage(empty_env, qapp, monkeypatch):
    db, paths, settings, a, b = _library(empty_env, qapp)
    pipeline.prepare_all(db, paths, ocr_available=False)
    monkeypatch.setitem(pipeline.STAGE_VERSION, "chunks", 2)
    monkeypatch.setattr(pipeline, "STAGES", [("pages", 1), ("ocr", 1), ("fingerprint", 1), ("chunks", 2)])
    jobs = pipeline.plan(db, paths, ocr_available=False)
    assert {j.title for j in jobs} == {"Coursebook 9", "Science paper 2024"}
    assert all(j.stages == ["chunks"] for j in jobs)


def test_delete_source_removes_its_knowledge(empty_env, qapp):
    db, paths, settings, a, b = _library(empty_env, qapp)
    pipeline.prepare_all(db, paths, ocr_available=False)
    db.repo.execute("INSERT INTO kg_edges(from_type, from_ref, relation, to_type, to_ref, created_at, updated_at) "
                    "VALUES ('source', ?, 'mark_scheme_for', 'source', 'SRC-X', 'x', 'x')", (a["source_key"],))
    repository.delete_source(db, paths, a["source_id"], reason="test")
    rev = a["revision_id"]
    for t in ("page_texts", "chunks", "doc_fingerprints", "pipeline_runs"):
        assert db.repo.execute(f"SELECT COUNT(*) FROM {t} WHERE revision_id=?", (rev,)).fetchone()[0] == 0
    assert db.repo.execute("SELECT COUNT(*) FROM kg_edges").fetchone()[0] == 0
    assert index.search(db, "hypotenuse") == []
    assert db.repo.execute("PRAGMA foreign_key_check").fetchall() == []


def test_publish_fingerprint_unchanged_until_knowledge_exists(empty_env, qapp):
    db, paths, settings, a, b = _library(empty_env, qapp)
    before = content.fingerprint(db)
    assert content.fingerprint(db) == before
    pipeline.prepare_all(db, paths, ocr_available=False)
    assert content.fingerprint(db) != before


# ------------------------------------------------------- Windows recognition
@pytest.mark.skipif(sys.platform != "win32", reason="Windows' built-in text recognition")
def test_windows_text_recognition_self_check(qapp):
    result = ocr.self_check()
    print("OCR self-check:", result)
    assert not result.startswith("fail"), result


def test_recognition_reports_why_it_is_unavailable():
    st = ocr.status()
    assert st == "available" or len(st) > 20


# ------------------------------------------------------------------- runner
def test_runner_prepares_in_background(empty_env, qapp):
    from PySide6.QtCore import QEventLoop, QTimer
    from app.ui.knowledge_ui import KnowledgeRunner
    from app.ui.widgets import AppContext
    db, paths, settings, a, b = _library(empty_env, qapp)
    ctx = AppContext(paths, settings, db)
    runner = KnowledgeRunner(ctx)
    done = []
    loop = QEventLoop()
    runner.finished.connect(lambda r: (done.append(r), loop.quit()))
    QTimer.singleShot(60000, loop.quit)
    assert runner.start()
    assert not runner.start(), "a second start while busy must be refused"
    loop.exec()
    assert done and done[0]["documents"] == 2
    assert index.search(db, "hypotenuse")


def test_runner_refuses_on_student_computer(empty_env, qapp):
    from app.ui.knowledge_ui import KnowledgeRunner
    from app.ui.widgets import AppContext
    db, paths, settings = empty_env
    content.save(settings, role="student")
    runner = KnowledgeRunner(AppContext(paths, settings, db))
    ok, why = runner.allowed()
    assert not ok and "Student" in why
    assert not runner.start()
