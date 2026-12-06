"""Entry point: data-folder checks, integrity checks, migrations, then the window."""
from __future__ import annotations

import logging
import os
import sys
import traceback
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from app.config import (APP_ID, APP_NAME, APP_VERSION, DataLocationError, Paths, Settings, check_writable,
                        configured_data_dir, default_data_dir, set_data_dir)
from app.core import backup, demo
from app.db.connection import Database
from app.logging_setup import get_logger, log_error, setup_logging


def _ask(title, text, buttons, icon=QMessageBox.Warning):
    box = QMessageBox()
    box.setIcon(icon)
    box.setWindowTitle(title)
    box.setText(text)
    btns = [box.addButton(b, QMessageBox.ActionRole) for b in buttons]
    box.exec()
    return btns.index(box.clickedButton()) if box.clickedButton() in btns else len(buttons) - 1


def run_rename_migration() -> Path | None:
    """Release R: the data folders were renamed (Stage9Tutor -> CamJr, Stage9Studio -> CamJrStudio). On the first
    start the data is copied to the new name and checked; the old folder is left alone. Returns the folder to use
    THIS time when the copy could not be made (the old one), else None (normal start)."""
    from app import edition
    from app.core import rename_migration as rm
    what, old, new = rm.plan(APP_ID, edition.legacy_app_id())
    if what == "none":
        return None
    if what == "copy":
        from PySide6.QtCore import QLockFile
        lock = QLockFile(str(old / "app.lock"))
        lock.setStaleLockTime(0)
        while not lock.tryLock(200):
            if _ask(f"Close {APP_NAME} first", f"{APP_NAME} is open on this computer under its old name. Close it, "
                    "then click Try again, so your data is copied in a consistent state.",
                    ["Try again", "Quit"]) != 0:
                raise SystemExit(0)
        try:
            from app.ui.widgets import run_responsive
            res = run_responsive(rm.migrate, APP_ID, edition.legacy_app_id(),
                                 busy_text=f"{APP_NAME} is moving your data to its new folder.\nThis can take a minute...",
                                 with_progress=True)
        finally:
            lock.unlock()
    else:
        res = rm.migrate(APP_ID, edition.legacy_app_id())
    if res.status == "copied":
        QMessageBox.information(None, APP_NAME,
                                f"{APP_NAME} now keeps your data in\n{res.new}\n\n{res.files} files were copied and "
                                f"checked. Your old folder\n{res.old}\nwas left exactly as it was. Once you have seen that "
                                "everything is here, you can delete the old folder to free the space.")
        return None
    if res.status == "failed":
        ref = log_error("Moving the data to the new folder failed", RuntimeError(res.error))
        if res.old and Path(res.old).exists():
            QMessageBox.warning(None, APP_NAME,
                                f"{APP_NAME} could not copy your data to its new folder:\n{res.error}\n\nNothing was "
                                f"changed or lost. This time {APP_NAME} opens your data in the old folder\n{res.old}\n"
                                f"and will try again next time. Diagnostic reference: {ref}")
            return Path(res.old)
    return None


def resolve_data_dir() -> Path | None:
    """Decisions 174A/175B/193B: per-user folder; explain missing/unwritable folders."""
    path, explicit = configured_data_dir()
    while True:
        if explicit and not path.exists():
            choice = _ask("Data folder not found",
                          f"The data folder\n{path}\nis missing or unavailable (for example, a disconnected drive).\n\n"
                          "The app will not create an empty replacement that could hide your existing records.",
                          ["Try again", "Choose the folder...", "Start a new data folder in the default place", "Quit"])
            if choice == 0:
                continue
            if choice == 1:
                d = QFileDialog.getExistingDirectory(None, "Locate your CamJr data folder")
                if d:
                    path = Path(d)
                    set_data_dir(path)
                continue
            if choice == 2:
                path, explicit = default_data_dir(), False
                if (path / "student.db").exists():
                    set_data_dir(path)
                continue
            return None
        try:
            check_writable(path)
            return path
        except DataLocationError as exc:
            choice = _ask("Cannot write to the data folder",
                          f"{exc.reason}\n\nFolder: {exc.path}\n\nChoose a folder you can write to (for example inside "
                          "Documents), or ask the computer's administrator for access.", ["Choose another folder...", "Quit"])
            if choice == 0:
                d = QFileDialog.getExistingDirectory(None, "Choose a writable data folder")
                if d:
                    path, explicit = Path(d), True
                    set_data_dir(path)
                continue
            return None


def open_database(paths: Paths, settings: Settings) -> Database | None:
    demo_mode = bool(settings.get("demo_mode"))
    db = Database(paths, demo=demo_mode)
    problems = db.preflight()
    if problems:
        names = "\n".join(f"- {label}: {msg}" for label, _, msg in problems)
        for _, p, _ in problems:
            try:
                db.preserve_copy(p)
            except OSError:
                pass
        good = [b for b in backup.list_backups(paths, settings, verify=True) if b.valid and b.demo == demo_mode]
        opts = (["Restore the latest good backup"] if good else []) + ["Continue anyway", "Quit"]
        choice = _ask("Data check found a problem",
                      f"The startup integrity check found problems:\n{names}\n\nA copy of the affected file(s) was kept in "
                      f"{paths.preserved}. Nothing has been repaired or deleted." +
                      (f"\n\nLatest good backup: {good[0].path.name}" if good else "\n\nNo valid backup was found."), opts)
        if opts[choice] == "Quit":
            return None
        if opts[choice].startswith("Restore"):
            try:
                import shutil
                import tempfile
                import zipfile
                with zipfile.ZipFile(good[0].path) as z, tempfile.TemporaryDirectory() as td:
                    z.extractall(td)
                    for name, target in (("repository.db", db.repo_path), ("student.db", db.student_path)):
                        if (Path(td) / name).exists():
                            for ext in ("-wal", "-shm"):
                                Path(str(target) + ext).unlink(missing_ok=True)
                            shutil.copy2(Path(td) / name, target)
            except Exception as exc:
                ref = log_error("Startup restore failed", exc)
                QMessageBox.critical(None, APP_NAME, f"The backup could not be restored ({exc}). Reference {ref}.")
                return None
    try:
        def pre_migration():
            # Upgrades: back up the existing data before any schema change.
            db.pre_migration_backup_path = backup.create_backup(db, paths, settings, "pre-migration")
        db.pre_migration_backup_path = None
        db.open(pre_migration_backup=pre_migration)
    except Exception as exc:
        ref = log_error("Database open/migration failed", exc)
        QMessageBox.critical(None, APP_NAME, f"The data could not be opened:\n{exc}\n\nYour files were not changed. "
                                             f"Backups are in {paths.backups}.\nDiagnostic reference: {ref}")
        return None
    if db.migration_notes:
        db.log_app_event("migration", "; ".join(db.migration_notes))
    if demo_mode:
        demo.load_demo(db, settings)
    return db


def show_upgrade_notice(parent, info: dict) -> None:
    notes = "\n".join(f"\u2022 {n}" for n in info["notes"])
    backup_line = (f"A backup of your data was saved before the update:\n{info['backup'].name}\n\n"
                   if info.get("backup") else "")
    QMessageBox.information(parent, f"{APP_NAME} updated to {info['to']}",
                            f"{APP_NAME} was updated from {info['from']} to version {info['to']}.\n\n"
                            "Your learning records, repositories, sessions and settings were kept.\n\n"
                            f"{backup_line}What's new:\n{notes}\n\nYou can see the version any time in Settings > About.")


def _prepare_web_engine() -> None:
    """v0.8.0: Qt WebEngine must be imported, and GL contexts shared, before the QApplication exists.
    If it is missing or broken the app simply uses the classic screens."""
    try:
        from PySide6.QtCore import QCoreApplication, Qt
        QCoreApplication.setAttribute(Qt.AA_ShareOpenGLContexts, True)
        import PySide6.QtWebEngineWidgets  # noqa: F401
    except Exception:  # noqa: BLE001
        pass
    extra = os.environ.get("CAMJR_WEB_FLAGS")
    if extra:   # used by the automatic build check, e.g. "--no-sandbox --disable-gpu"
        os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = (os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "") + " " + extra).strip()


def _web_self_test(win, out: str) -> None:
    """CAMJR_SELFTEST_WEB=<file>: the build check starts the packaged app, waits for the new screens to
    finish loading, writes ok/fail to <file> and quits. Never used by students."""
    import time
    from PySide6.QtWidgets import QApplication as _A
    start = time.monotonic()

    def poll():
        ready = bool(getattr(win, "web_ready", False))
        if ready or time.monotonic() - start > 45:
            web = getattr(win, "web", None)
            status = "ok" if ready else ("fail: web screens did not load" if web is not None
                                         else "fail: web engine unavailable")
            Path(out).write_text(status, encoding="utf-8")
            _A.instance().quit()
            return
        QTimer.singleShot(250, poll)
    QTimer.singleShot(250, poll)


def offer_handover(paths) -> bool:
    """v0.11.0: CamJr Studio's first start on a computer that has CamJr's library: offer to copy it.
    Returns True when the library was copied."""
    from app import edition
    from app.core import handover
    if not edition.is_studio() or (paths.root / "student.db").exists() or os.environ.get("CAMJR_DATA_DIR") or os.environ.get("STAGE9_DATA_DIR"):
        return False
    src = handover.tutor_data_dir()
    if src is None:
        return False
    info = handover.summary(src)
    size = f"{info['size'] / 1e6:.0f} MB" if info["size"] >= 1e6 else "a few MB"
    choice = _ask("Use your library from CamJr?",
                  f"CamJr Studio found the library you built in CamJr on this computer:\n\n"
                  f"  {info['sources']} books and papers, {info['items']} questions and mark schemes, "
                  f"originals {size}\n  ({src})\n\n"
                  "Copy it into CamJr Studio? CamJr's own folder is only read, never changed.",
                  ["Copy my library", "Start empty"], icon=QMessageBox.Question)
    if choice != 0:
        return False
    from PySide6.QtCore import QLockFile
    lock = QLockFile(str(src / "app.lock"))
    lock.setStaleLockTime(0)
    while not lock.tryLock(200):
        if _ask("Close CamJr first", "CamJr is open on this computer. Close it, then click Try "
                "again, so its library is copied in a consistent state.", ["Try again", "Start empty"]) != 0:
            return False
    try:
        from app.ui.widgets import run_responsive
        res = run_responsive(handover.copy_library, src, paths.root, busy_text="Copying your library into "
                             "CamJr Studio...", with_progress=True)
    except Exception as exc:  # noqa: BLE001
        log_error("Copying the library from CamJr failed", exc)
        QMessageBox.warning(None, APP_NAME, f"The library could not be copied ({exc}). CamJr Studio starts "
                                            "empty; CamJr's library is unchanged.")
        for name in ("repository.db", "student.db", "settings.json"):
            (paths.root / name).unlink(missing_ok=True)
        return False
    finally:
        lock.unlock()
    get_logger().info("Library copied from CamJr (%s): %s original file(s)", src, res.get("files"))
    return True


def reveal(win, splash, then=None, timeout: float = 12.0) -> None:
    """Show the main window only once it is ready to look at (v0.9.2). With the new screens, the window is
    shown fully transparent so the web engine loads, and becomes visible when the screens are ready (or
    after `timeout` seconds at most). The classic window is ready at once."""
    import time
    if getattr(win, "web", None) is None:
        win.show()
        splash.finish()
        if then:
            then()
        return
    splash.set_status("Preparing your screens...")
    win.setWindowOpacity(0.0)
    win.show()
    splash.raise_()
    start = time.monotonic()

    def poll():
        if getattr(win, "web_ready", False) or time.monotonic() - start > timeout:
            QTimer.singleShot(150, finish)          # let the first screen paint
            return
        QTimer.singleShot(80, poll)

    def finish():
        win.setWindowOpacity(1.0)
        win.raise_()
        win.activateWindow()
        splash.finish()
        if then:
            then()
    QTimer.singleShot(80, poll)


def _ocr_self_test(out: str) -> int:
    """CAMJR_SELFTEST_OCR=<file>: the build check starts the packaged app, which draws a scanned test page,
    reads it with Windows text recognition on a background thread (as the knowledge runner does), writes the
    result to <file> and quits. Never used by students."""
    import threading
    from app.knowledge import ocr
    result = ["fail: the check did not finish in 90 seconds"]

    def run():
        try:
            result[0] = ocr.self_check()
        except Exception as exc:  # noqa: BLE001
            result[0] = f"fail: {type(exc).__name__}: {exc}"
    t = threading.Thread(target=run, name="knowledge", daemon=True)
    t.start()
    t.join(90)
    Path(out).write_text(result[0], encoding="utf-8")
    return 0


def _delivery_self_test(out: str) -> int:
    """CAMJR_SELFTEST_DELIVERY=<file>: the build check proves encryption and key protection work inside the
    packaged app (v0.13.0). Never used by students."""
    try:
        from app.core import delivery
        res = delivery.self_check()
    except Exception as exc:  # noqa: BLE001
        res = f"fail: {type(exc).__name__}: {exc}"
    Path(out).write_text(res, encoding="utf-8")
    return 0


def main() -> int:
    if os.environ.get("CAMJR_SELFTEST_DELIVERY"):
        return _delivery_self_test(os.environ["CAMJR_SELFTEST_DELIVERY"])
    _prepare_web_engine()
    app = QApplication(sys.argv)
    if os.environ.get("CAMJR_SELFTEST_OCR"):
        return _ocr_self_test(os.environ["CAMJR_SELFTEST_OCR"])
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(APP_ID)
    app.setApplicationVersion(APP_VERSION)
    app.setStyle("Fusion")
    from PySide6.QtGui import QIcon
    from app.config import resource_path
    icon = resource_path("data/icon.png")
    if icon.exists():
        app.setWindowIcon(QIcon(str(icon)))
    root = run_rename_migration() or resolve_data_dir()
    if root is None:
        return 1
    paths = Paths(root)
    had_settings = paths.settings.exists()
    paths.ensure()
    setup_logging(paths.logs)
    # Only one copy of the app may use a data folder at a time.
    from PySide6.QtCore import QLockFile
    global _instance_lock
    _instance_lock = QLockFile(str(paths.root / "app.lock"))
    _instance_lock.setStaleLockTime(0)      # a lock left by a crash is detected by its process id
    if not _instance_lock.tryLock(200):
        get_logger().info("Second copy started while the app is already open; exiting")
        QMessageBox.information(None, APP_NAME, f"{APP_NAME} is already open.\n\nLook for its window on the taskbar. "
                                                "Only one copy can use the learning records at a time.")
        return 0
    get_logger().info("Starting %s %s, data folder %s", APP_NAME, APP_VERSION, root)
    if offer_handover(paths):
        had_settings = True
    settings = Settings(paths.settings)
    # v0.9.2: a splash covers everything that happens while the app opens, so nothing flashes on screen
    from app.ui.splash import Splash
    splash = Splash(dark=settings.get("ui_theme", "dark") != "light", version=APP_VERSION)
    splash.show()
    splash.set_status("Checking your data...")

    from app.ui.main_window import MainWindow, apply_theme
    from app.ui.widgets import AppContext, show_error
    apply_theme(app, settings)
    db = open_database(paths, settings)
    if db is None:
        splash.close()
        return 1
    splash.set_status("Opening your library...")
    from app.core import upgrade
    upgraded = upgrade.detect_and_record(db, settings, had_settings, getattr(db, "pre_migration_backup_path", None))
    try:   # v0.6.1: example text from the AI prompt that 0.4.0-0.6.0 could store by mistake
        from app.core import content, repository
        if not content.repository_locked(settings, db):
            n = repository.clean_placeholder_items(db)
            if n:
                get_logger().info("Rejected %s placeholder item(s) stored by mistake", n)
    except Exception as exc:  # noqa: BLE001
        get_logger().warning("Placeholder clean-up skipped: %s", exc)
    ctx = AppContext(paths, settings, db)
    win = MainWindow(ctx)

    def excepthook(et, ev, tb):
        if sys.stderr:                      # a packaged windowed app has no console
            traceback.print_exception(et, ev, tb)
        if ctx.closing or not win.isVisible():
            # Never open a dialog while closing: with the window gone it would be invisible and the
            # app would wait for it forever. Log the problem instead.
            log_error("Unexpected problem while closing (ignored)", ev)
            return
        show_error(win, "An unexpected problem occurred.", ev)
    sys.excepthook = excepthook
    def after_start():
        # The update notice first (if any), then item G's gate: CamJr stays closed until a parent has linked this computer.
        if upgraded:
            show_upgrade_notice(win, upgraded)
        from app.ui.account_ui import ensure_linked
        ensure_linked(win, ctx)
    reveal(win, splash, lambda: QTimer.singleShot(400, after_start))
    if os.environ.get("CAMJR_SELFTEST_WEB"):
        _web_self_test(win, os.environ["CAMJR_SELFTEST_WEB"])
    QTimer.singleShot(1500, win.maybe_backup)
    QTimer.singleShot(5000, win.maybe_check_updates)
    QTimer.singleShot(8000, win.maybe_check_content)
    rc = app.exec()
    return finish(win, rc)


_instance_lock = None


def finish(win, rc: int) -> int:
    """End the process promptly once the data is safely closed.

    The window's shutdown has already stopped timers, saved the draft and closed both
    databases. Tearing down hundreds of Qt widgets through Python's garbage collector can
    stall on some Windows setups, and there is nothing left to save, so the process ends
    here directly after flushing the log."""
    log = get_logger()
    try:
        win.shutdown()                      # no-op if the window already shut down
    except Exception as exc:  # noqa: BLE001
        log.warning("Shutdown problem: %s", exc)
    log.info("App closed (exit code %s)", rc)
    logging.shutdown()
    if _instance_lock is not None:
        _instance_lock.unlock()
    try:
        sys.stdout and sys.stdout.flush()
        sys.stderr and sys.stderr.flush()
    except Exception:
        pass
    if sys.platform == "win32":
        # v0.8.0: with Qt WebEngine loaded, the normal Windows exit runs every DLL's teardown, and Chromium's
        # can crash there. Everything is saved and closed by now, so end the process directly instead.
        try:
            import ctypes
            k32 = ctypes.windll.kernel32
            k32.GetCurrentProcess.restype = ctypes.c_void_p
            k32.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint]
            k32.TerminateProcess(k32.GetCurrentProcess(), rc & 0xFFFFFFFF)
        except Exception:  # noqa: BLE001
            pass
    os._exit(rc)


if __name__ == "__main__":
    sys.exit(main())
