"""v0.11.0: one code base, two products - Kagay Jr (Student) and Kagay Jr Studio."""
import hashlib
import importlib
import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app import edition  # noqa: E402
from app.config import Paths, Settings  # noqa: E402
from app.core import content, handover  # noqa: E402
from app.db.connection import Database  # noqa: E402


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def as_edition(monkeypatch):
    def set_(name):
        monkeypatch.setattr(edition, "EDITION", name)
    return set_


def test_names_and_fixed_modes(as_edition):
    as_edition("student")
    assert edition.app_name() == "Kagay Jr" and edition.app_id() == "Stage9Tutor"
    assert edition.fixed_role() == "student"
    as_edition("studio")
    assert edition.app_name() == "Kagay Jr Studio" and edition.app_id() == "Stage9Studio"
    assert edition.fixed_role() == "studio"
    as_edition("dev")
    assert edition.fixed_role() is None


def test_mode_comes_with_the_app(as_edition, tmp_path):
    s = Settings(tmp_path / "settings.json")
    content.save(s, role="standalone")
    as_edition("student")
    assert content.role(s) == "student"
    content.set_role(s, "studio")
    assert content.role(s) == "student", "Kagay Jr can never become the Studio"
    as_edition("studio")
    assert content.role(s) == "studio"
    as_edition("dev")
    content.set_role(s, "standalone")
    assert content.role(s) == "standalone"


def test_each_app_updates_from_its_own_installer(as_edition):
    from app.core import updater
    rel = {"assets": [
        {"name": "Stage9Tutor-Setup-0.11.0.exe", "browser_download_url": "t", "size": 1},
        {"name": "Stage9Tutor-Setup-0.11.0.exe.sha256", "browser_download_url": "t.sha"},
        {"name": "Stage9Studio-Setup-0.11.0.exe", "browser_download_url": "s", "size": 2},
        {"name": "Stage9Studio-Setup-0.11.0.exe.sha256", "browser_download_url": "s.sha"}]}
    try:
        as_edition("studio")
        importlib.reload(updater)
        assert updater.parse_release(rel).installer_name == "Stage9Studio-Setup-0.11.0.exe"
        as_edition("student")
        importlib.reload(updater)
        assert updater.parse_release(rel).installer_name == "Stage9Tutor-Setup-0.11.0.exe"
    finally:
        as_edition("dev")
        importlib.reload(updater)


def _window(qapp, tmp_path):
    from app.ui.main_window import MainWindow
    from app.ui.widgets import AppContext
    paths = Paths(tmp_path)
    paths.ensure()
    settings = Settings(paths.settings)
    db = Database(paths)
    db.open()
    return MainWindow(AppContext(paths, settings, db))


def _close(win):
    """Close a test window. shutdown() arms the app's 20-second exit safety net, meant for the real app
    closing: cancel it here, or it ends the whole test run."""
    import faulthandler
    win.shutdown()
    faulthandler.cancel_dump_traceback_later()


def test_student_app_screens(as_edition, qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("STAGE9_CLASSIC_UI", "1")
    as_edition("student")
    win = _window(qapp, tmp_path)
    try:
        settings = win.pages["settings"]
        assert settings.google_card is None, "Kagay Jr has no Google connection"
        card = settings.content_card
        assert not card.form.isRowVisible(card.role), "no mode choice in Kagay Jr"
        labels = [a.text() for a in win.mode_menu.actions() if a.text()]
        assert "Studio - publishes content" not in labels and "Real data" in labels
        assert not win.groups["library"].tab_visible("verification")
        # v0.11.1: no mode/data button and no Library in Kagay Jr
        assert win.mode_btn.isHidden()
        assert not win.navs["library"].isVisibleTo(win)
        win.show_page("repository")
        assert win.current == "settings"
    finally:
        _close(win)


def test_studio_app_screens(as_edition, qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("STAGE9_CLASSIC_UI", "1")
    as_edition("studio")
    win = _window(qapp, tmp_path)
    try:
        settings = win.pages["settings"]
        assert settings.google_card is not None
        card = settings.content_card
        assert not card.form.isRowVisible(card.role)
        assert content.role(win.ctx.settings) == "studio"
        labels = [a.text() for a in win.mode_menu.actions() if a.text()]
        assert "Student - receives content" not in labels
        # v0.11.1: no mode/data button in Kagay Jr Studio either; the Library stays
        assert win.mode_btn.isHidden()
        assert not win.navs["library"].isHidden()
        # v0.16.1: no learning screens in Kagay Jr Studio; it opens on Library > Overview
        for g in ("home", "learn", "progress", "review"):
            assert win.navs[g].isHidden(), g
        win.show_page("home")
        assert win.current == "overview"
        win.show_page("session")
        assert win.current == "overview"
        win.show_page("verification")
        assert win.current == "verification" and win.groups["library"].tab_visible("verification")
    finally:
        _close(win)


# ---------------------------------------------------------------- hand-over
def _tutor_folder(tmp_path, monkeypatch) -> Path:
    if sys.platform.startswith("win"):
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
        monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))
        src = tmp_path / "local" / "Stage9Tutor"
    else:
        monkeypatch.setenv("HOME", str(tmp_path / "home"))
        src = tmp_path / "home" / ".local" / "share" / "Stage9Tutor"
    paths = Paths(src)
    paths.ensure()
    s = Settings(paths.settings)
    content.save(s, role="studio", folder="G:/My Drive/S9", installed_version=1, based_on=1)
    db = Database(paths)
    db.open()
    book = tmp_path / "Coursebook.txt"
    book.write_text("1. Solve 2x = 6\n2. Expand (x+1)^2\n")
    from app.core import repository
    repository.import_file(db, paths, s, book, {"title": "Coursebook 9", "subject_code": "MATH"})
    db.close()
    (src / "google_client.json").write_text('{"installed": {}}')
    return src


def _digest(folder: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(folder.rglob("*")):
        if p.is_file() and not p.name.endswith(("-wal", "-shm")):
            h.update(p.name.encode() + p.read_bytes())
    return h.hexdigest()


def test_studio_takes_over_the_library_without_changing_tutor(tmp_path, monkeypatch):
    src = _tutor_folder(tmp_path, monkeypatch)
    assert handover.tutor_data_dir() == src
    info = handover.summary(src)
    assert info["sources"] == 1 and info["size"] > 0
    before = _digest(src)
    dest = tmp_path / "Stage9Studio"
    res = handover.copy_library(src, dest)
    assert res["files"] == 1
    assert _digest(src) == before, "Kagay Jr's folder must not change"
    paths = Paths(dest)
    db = Database(paths)
    db.open()
    try:
        assert db.repo.execute("SELECT title FROM sources").fetchone()[0] == "Coursebook 9"
    finally:
        db.close()
    assert (dest / "google_client.json").exists()
    assert content.config(Settings(paths.settings))["folder"] == "G:/My Drive/S9"


def test_studio_first_start_offers_the_hand_over(tmp_path, monkeypatch, qapp, as_edition):
    import app.main as main
    src = _tutor_folder(tmp_path, monkeypatch)
    monkeypatch.delenv("STAGE9_DATA_DIR", raising=False)
    dest = Paths(tmp_path / "studio-data")
    dest.ensure()
    as_edition("student")
    assert main.offer_handover(dest) is False, "only Kagay Jr Studio offers it"
    as_edition("studio")
    asked = []
    monkeypatch.setattr(main, "_ask", lambda title, *a, **k: asked.append(title) or 1)     # "Start empty"
    assert main.offer_handover(dest) is False and asked == ["Use your library from Kagay Jr?"]
    monkeypatch.setattr(main, "_ask", lambda *a, **k: 0)                                    # "Copy my library"
    assert main.offer_handover(dest) is True
    assert (dest.root / "repository.db").exists() and (dest.root / "sources").exists()
    assert main.offer_handover(dest) is False, "never offered again once the Studio has data"
    assert src.exists()
