"""v0.15.3: the AI step's pages file is found in more places, and when it cannot be made the app says why."""
import shutil

import pytest
from pypdf import PdfWriter

from app.config import Paths, Settings
from app.core import batch, content, repository
from app.db.connection import Database


@pytest.fixture
def env(tmp_path):
    paths = Paths(tmp_path / "jane")
    paths.ensure()
    settings = Settings(paths.settings)
    db = Database(paths)
    db.open()
    yield db, paths, settings, tmp_path
    db.close()


def _pdf(path, pages=3):
    w = PdfWriter()
    for _ in range(pages):
        w.add_blank_page(width=200, height=200)
    with open(path, "wb") as fh:
        w.write(fh)
    return path


def _part(db, src, a=1, b=2):
    r = db.repo.execute("SELECT stored_path FROM source_revisions WHERE source_id=?", (src["source_id"],)).fetchone()
    return batch.Part(src["source_id"], src["source_key"], "T", "MATH", a, b, 1, 1, r[0] if r else None)


def test_found_here_in_the_shared_folder_or_in_an_identical_copy(env, monkeypatch):
    db, paths, settings, tmp = env
    from app.core import repository as repo
    monkeypatch.setattr(repo, "extract", lambda *a, **k: repo.Extraction([(1, "x" * 200), (2, "y" * 200)], 2, "ok"),
                        raising=False)
    f = _pdf(tmp / "ms.pdf")
    src = repository.import_file(db, paths, settings, f, {"title": "MS", "subject_code": "MATH"})
    part = _part(db, src)
    got, why = batch.part_pdf_why(paths, part, db, settings)
    assert got and got.exists() and why == ""
    # the original is gone from this computer but is in the shared Drive folder
    stored = paths.root / part.stored_path
    master = tmp / "master"
    (master / part.stored_path).parent.mkdir(parents=True)
    shutil.move(stored, master / part.stored_path)
    content.save(settings, folder=str(master))
    assert batch.part_pdf_why(paths, part, db, settings)[0] is not None
    # ... or only as an identical copy of another document
    content.save(settings, folder="")
    copy = repository.import_file(db, paths, settings, f, {"title": "MS copy", "subject_code": "MATH"})
    assert copy["duplicate_of"]
    assert batch.part_pdf_why(paths, part, db, settings)[0] is not None


def test_reasons(env):
    db, paths, settings, tmp = env
    f = _pdf(tmp / "kept-not.pdf")
    src = repository.import_file(db, paths, settings, f, {"title": "Not kept", "retain_original": False})
    got, why = batch.part_pdf_why(paths, _part(db, src), db, settings)
    assert got is None and "not kept" in why
    w = tmp / "notes.txt"
    w.write_text("hello\n" * 5)
    src2 = repository.import_file(db, paths, settings, w, {"title": "Notes"})
    got, why = batch.part_pdf_why(paths, _part(db, src2), db, settings)
    assert got is None and "only PDF pages" in why
    f3 = _pdf(tmp / "gone.pdf")
    src3 = repository.import_file(db, paths, settings, f3, {"title": "Gone"})
    part3 = _part(db, src3)
    (paths.root / part3.stored_path).unlink()
    got, why = batch.part_pdf_why(paths, part3, db, settings)
    assert got is None and "not on this computer" in why
