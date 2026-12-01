"""v0.15.4: import a whole folder (and subfolders) and put missing originals back - matched by contents."""
import os

import pytest
from pypdf import PdfWriter

from app.config import Paths, Settings
from app.core import folder_import, repository
from app.db.connection import Database


def _pdf(path, tag, pages=2):
    w = PdfWriter()
    for _ in range(pages):
        w.add_blank_page(width=200, height=200)
    w.add_metadata({"/Title": tag})                 # different bytes per file
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as fh:
        w.write(fh)
    return path


@pytest.fixture
def env(tmp_path):
    paths = Paths(tmp_path / "jane")
    paths.ensure()
    settings = Settings(paths.settings)
    db = Database(paths)
    db.open()
    yield db, paths, settings, tmp_path
    db.close()


def _library(env):
    db, paths, settings, tmp = env
    a = repository.import_file(db, paths, settings, _pdf(tmp / "in" / "A.pdf", "A"), {"title": "Paper A"})
    b = repository.import_file(db, paths, settings, _pdf(tmp / "in" / "B.pdf", "B"), {"title": "Paper B",
                                                                                         "retain_original": False})
    c = repository.import_file(db, paths, settings, _pdf(tmp / "in" / "C.pdf", "C"), {"title": "Paper C"})
    sa = db.repo.execute("SELECT stored_path FROM source_revisions WHERE source_id=?", (a["source_id"],)).fetchone()[0]
    (paths.root / sa).unlink()                     # A's original went missing on this computer
    drive = tmp / "My Drive" / "Stage 9"
    (drive / "Maths" / "past papers").mkdir(parents=True)
    (drive / "Maths" / "past papers" / "renamed A.pdf").write_bytes((tmp / "in" / "A.pdf").read_bytes())
    (drive / "B copy.pdf").write_bytes((tmp / "in" / "B.pdf").read_bytes())
    (drive / "C.pdf").write_bytes((tmp / "in" / "C.pdf").read_bytes())
    _pdf(drive / "Maths" / "0862 Mathematics Checkpoint Mark Scheme April 2025.pdf", "D")
    (drive / "Maths" / "old" / "twin.pdf").parent.mkdir(parents=True)
    (drive / "Maths" / "old" / "twin.pdf").write_bytes((drive / "Maths" / "0862 Mathematics Checkpoint Mark Scheme April 2025.pdf").read_bytes())
    (drive / "notes.txt").write_text("not a pdf")
    return a, b, c, drive, sa


def test_plan_restore_and_import(env):
    db, paths, settings, tmp = env
    a, b, c, drive, sa = _library(env)
    found, bad = folder_import.scan(drive)
    assert len(found) == 5 and not bad
    pl = folder_import.plan(db, paths, drive, found, bad)
    assert sorted(r.title for r in pl.restore) == ["Paper A", "Paper B"]
    assert [t for _, t in pl.skipped] == ["Paper C"]
    assert [f.path.name for f in pl.imports] == ["0862 Mathematics Checkpoint Mark Scheme April 2025.pdf"]
    assert len(pl.twins) == 1
    assert folder_import.restore(db, paths, pl, "Apurba") == 2
    assert (paths.root / sa).exists()
    sb = db.repo.execute("SELECT stored_path, original_retained FROM source_revisions WHERE source_id=?",
                         (b["source_id"],)).fetchone()
    assert sb[1] == 1 and (paths.root / sb[0]).exists(), "a card whose original was never kept gets it now"
    assert repository.change_history(db, a["source_key"])[0]["action"] == "restore_original"
    items = folder_import.import_list(pl)
    assert items[0][1]["subject_code"] == "MATH" and items[0][1]["resource_role"] == "mark_scheme"
    from app.core import batch
    res = batch.import_many(db, paths, settings, items)
    assert res[0]["outcome"] == "new"
    # running the same folder again does nothing
    again = folder_import.plan(db, paths, drive, *folder_import.scan(drive))
    assert not again.restore and not again.imports and len(again.skipped) == 4


def test_screen_flow(env, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    import app.ui.folder_import_ui as fu
    from app.ui.widgets import AppContext
    db, paths, settings, tmp = env
    a, b, c, drive, sa = _library(env)
    said = []
    monkeypatch.setattr(fu, "ask", lambda p, t, m, *a: said.append(m) or True)
    monkeypatch.setattr(fu, "info", lambda p, t, m: said.append(m))
    ctx = AppContext(paths, settings, db)
    assert fu.run(None, ctx, restore_only=True, folder=str(drive))
    assert "2 missing original(s) will be put back" in said[0] and "will be imported" not in said[0]
    assert len(repository.list_sources(db)) == 3, "Find missing files never imports"
    said.clear()
    assert fu.run(None, ctx, folder=str(drive))
    assert "1 new file(s) will be imported" in said[0] and "1 file(s) imported" in said[-1]
    assert len(repository.list_sources(db)) == 4
