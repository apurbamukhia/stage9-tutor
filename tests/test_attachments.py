"""0.3.2: original source pages attached to the AI chat."""
from pypdf import PdfReader, PdfWriter

from app.core import attachments, curriculum, repository, sessions
from app.core.prompts import default_plan


def test_parse_pages():
    assert attachments.parse_pages("3") == [3]
    assert attachments.parse_pages("3-5") == [3, 4, 5]
    assert attachments.parse_pages("pp. 3–4") == [3, 4]
    assert attachments.parse_pages("12, 14; 12") == [12, 14]
    assert attachments.parse_pages("p.7 and 9") == [7, 9]
    assert attachments.parse_pages("section 2") == []
    assert attachments.parse_pages(None) == []
    assert attachments.parse_pages("1-900") == [1]          # absurd ranges are not expanded


def _pdf(path, pages=5):
    w = PdfWriter()
    for _ in range(pages):
        w.add_blank_page(width=595, height=842)
    with open(path, "wb") as f:
        w.write(f)
    return path


def _import(db, paths, settings, f, title="Workbook"):
    out = repository.import_file(db, paths, settings, f, {
        "title": title, "subject_code": "MATH", "resource_role": repository.ROLES[0],
        "source_type": repository.SOURCE_TYPES[0], "edition": "2024", "publication_date": "", "year": 2024,
        "paper": "", "retain_original": True})
    src = db.repo.execute("SELECT source_id FROM sources WHERE title=?", (title,)).fetchone()[0]
    rev = db.repo.execute("SELECT revision_id FROM source_revisions WHERE source_id=? AND is_current=1", (src,)).fetchone()[0]
    return out, src, rev


def _session_build(db, settings, paths, provider="chatgpt", with_pages=True):
    o = curriculum.objective(db, lo_code="DEMO-M1.1")
    sid = sessions.create_session(db, "MATH", "tutoring", [o["lo_id"]], provider, default_plan("MATH", "tutoring"))
    return sid, sessions.generate_prompt(db, settings, sid, paths=paths, with_pages=with_pages)


def test_pack_contains_exactly_the_question_pages(env, tmp_path):
    db, paths, settings = env
    _, src, rev = _import(db, paths, settings, _pdf(tmp_path / "book.pdf"))
    _, plain = _session_build(db, settings, paths, with_pages=False)
    qkey = next(i["ref"] for i in plain.included if i["kind"] == "repository question")
    db.repo.execute("UPDATE content_items SET source_id=?, revision_id=?, page_ref='2-3' WHERE item_key=? AND is_current=1",
                    (src, rev, qkey))
    for provider, marker in (("chatgpt", "## Attached original pages"), ("claude", "<attachment>"),
                             ("gemini", "ATTACHED ORIGINAL PAGES")):
        _, build = _session_build(db, settings, paths, provider)
        pack = build.pack
        assert pack.path and pack.path.exists() and pack.page_count == 2
        assert len(PdfReader(str(pack.path)).pages) == 2
        assert pack.path.parent == paths.exports / "attachments"
        assert marker in build.text and pack.path.name in build.text
        assert build.template_version.endswith("+pages")
        assert any(i["kind"] == "attachment" for i in build.included)


def test_no_pack_without_original_pages(env):
    db, paths, settings = env
    _, build = _session_build(db, settings, paths)        # demo questions have no stored file
    assert build.pack is not None and build.pack.path is None
    assert "Attached original pages" not in build.text and not build.template_version.endswith("+pages")


def test_pages_beyond_the_end_are_reported(env, tmp_path):
    db, paths, settings = env
    _, src, rev = _import(db, paths, settings, _pdf(tmp_path / "short.pdf", pages=2), "Short book")
    db.repo.execute("INSERT INTO content_items(item_key, source_id, revision_id, item_type, page_ref, body_text, provenance, "
                    "created_at, updated_at) VALUES ('QST-T1', ?, ?, 'question', '2, 7', 'q', 'human_entered', 'x', 'x')",
                    (src, rev))
    pack = attachments.build_pack(db, paths, "S9-T", ["QST-T1"])
    assert pack.page_count == 1 and any("beyond the end" in n for n in pack.notes)


def test_non_pdf_sources_are_listed(env, tmp_path):
    db, paths, settings = env
    f = tmp_path / "notes.txt"
    f.write_text("Question one\n" * 5)
    _, src, rev = _import(db, paths, settings, f, "Text notes")
    db.repo.execute("INSERT INTO content_items(item_key, source_id, revision_id, item_type, page_ref, body_text, provenance, "
                    "created_at, updated_at) VALUES ('QST-T2', ?, ?, 'question', '1', 'q', 'human_entered', 'x', 'x')",
                    (src, rev))
    pack = attachments.build_pack(db, paths, "S9-T", ["QST-T2"])
    assert pack.path is None and any("Not a PDF" in n for n in pack.notes)


def test_page_limit(env, tmp_path):
    db, paths, settings = env
    _, src, rev = _import(db, paths, settings, _pdf(tmp_path / "big.pdf", pages=30), "Big book")
    db.repo.execute("INSERT INTO content_items(item_key, source_id, revision_id, item_type, page_ref, body_text, provenance, "
                    "created_at, updated_at) VALUES ('QST-T3', ?, ?, 'question', '1-10, 11-20, 21-25', 'q', "
                    "'human_entered', 'x', 'x')", (src, rev))
    pack = attachments.build_pack(db, paths, "S9-T", ["QST-T3"], max_pages=20)
    assert pack.page_count == 20 and any("Limited to 20" in n for n in pack.notes)
