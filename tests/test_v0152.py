"""v0.15.2: a pages file still open in a PDF viewer (locked on Windows) no longer stops Copy prompt."""
from pathlib import Path

from pypdf import PdfWriter

from app.core import attachments


def _writer():
    w = PdfWriter()
    w.add_blank_page(width=200, height=200)
    return w


def test_locked_file_gets_the_next_free_name(tmp_path, monkeypatch):
    out = tmp_path / "SRC-14CD2199-p1-10.pdf"
    assert attachments.write_pdf(_writer(), out) == out
    real_replace = Path.replace

    def locked(self, target):                       # what Windows does while a viewer has the file open
        if Path(target) == out:
            raise PermissionError(13, "Permission denied", str(out))
        return real_replace(self, target)
    monkeypatch.setattr(Path, "replace", locked)
    got = attachments.write_pdf(_writer(), out)
    assert got == tmp_path / "SRC-14CD2199-p1-10-2.pdf" and got.exists()
    assert not list(tmp_path.glob("*.tmp")), "no half-written files left behind"


def test_duplicates_open_and_rename_buttons(tmp_path, monkeypatch):
    """The Open/Rename buttons got the button's checked state (False) instead of the document."""
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    import app.ui.duplicates_ui as du
    from app.config import Paths, Settings
    from app.core import repository
    from app.db.connection import Database
    from app.ui.widgets import AppContext
    paths = Paths(tmp_path)
    paths.ensure()
    settings = Settings(paths.settings)
    db = Database(paths)
    db.open()
    f = tmp_path / "ms.txt"
    f.write_text("same\n" * 9)
    a = repository.import_file(db, paths, settings, f, {"title": "MS 1"})
    repository.import_file(db, paths, settings, f, {"title": "Cambridge copy", "retain_original": False})
    opened, renamed = [], []
    monkeypatch.setattr(du.QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile()) or True)
    page = du.DuplicatesPage(AppContext(paths, settings, db))
    monkeypatch.setattr(page, "rename", lambda d: renamed.append(d.title))
    page.refresh()
    card = page.list.itemWidget(page.list.item(0))
    from PySide6.QtWidgets import QPushButton
    btns = [x for x in card.findChildren(QPushButton) if x.text() == "Open"]
    assert len(btns) == 2 and all(x.isEnabled() for x in btns)
    for x in btns:
        x.click()
    stored = db.repo.execute("SELECT stored_path FROM source_revisions WHERE source_id=?", (a["source_id"],)).fetchone()[0]
    # compare as paths: on Windows the opened URL gives C:/... while str(Path) gives C:\\...
    assert [Path(p) for p in opened] == [paths.root / stored] * 2, \
        "the copy without a kept original opens its identical twin"
    [x for x in card.findChildren(QPushButton) if x.text() == "Rename..."][1].click()
    assert renamed == ["Cambridge copy"]
    db.close()


def test_no_button_lambda_can_lose_its_argument():
    """Guard: a button's clicked(bool) replaces the first default argument of a lambda, so every lambda with
    default arguments connected to a button must start with `_=False` or `*_`."""
    import re
    from pathlib import Path as P
    bad = []
    for f in P(__file__).resolve().parents[1].joinpath("app", "ui").glob("*.py"):
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if ("button(" in line or "clicked.connect" in line) and re.search(r"lambda (?!_=False|\*_)[A-Za-z]\w* ?=", line):
                bad.append(f"{f.name}:{n}: {line.strip()}")
    assert not bad, "\n".join(bad)
