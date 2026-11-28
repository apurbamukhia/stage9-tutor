"""Update check and install dialog (v0.2.2). Network work runs in background threads."""
from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QProgressBar, QPushButton, QTextBrowser, QVBoxLayout)

from app.config import APP_NAME, APP_VERSION
from app.core import backup, updater
from app.logging_setup import get_logger, log_error


class CheckThread(QThread):
    done = Signal(object, str)          # Release | None, error text ("" if fine)

    def run(self):
        try:
            self.done.emit(updater.check_for_update(), "")
        except Exception as exc:  # noqa: BLE001 - reported to the user in plain language
            self.done.emit(None, f"{type(exc).__name__}: {exc}")


class DownloadThread(QThread):
    progress = Signal(int, int)
    ok = Signal(str)
    failed = Signal(str)

    def __init__(self, rel: updater.Release, parent=None):
        super().__init__(parent)
        self.rel = rel
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        try:
            path = updater.download(self.rel, lambda d, t: self.progress.emit(d, t), lambda: self._cancel)
            self.ok.emit(str(path))
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))


class UpdateDialog(QDialog):
    """Shows what's new and installs when the user chooses (spec decision 15C)."""

    def __init__(self, window, rel: updater.Release):
        super().__init__(window)
        self.win = window
        self.ctx = window.ctx
        self.rel = rel
        self.thread: DownloadThread | None = None
        self.setWindowTitle(f"{APP_NAME} {rel.version} is available")
        self.resize(640, 520)
        lay = QVBoxLayout(self)
        head = QLabel(f"<h3>Version {rel.version} is available</h3>"
                      f"You have version {APP_VERSION}. Install it now or whenever suits you.<br>"
                      "Your learning records, repositories, sessions and settings are kept. A backup of your data is "
                      "made before installing, and the app restarts by itself when the update is done.")
        head.setWordWrap(True)
        lay.addWidget(head)
        notes = QTextBrowser()
        notes.setOpenExternalLinks(True)
        notes.setMarkdown(rel.notes or "No release notes.")
        lay.addWidget(notes, 1)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        self.bar = QProgressBar()
        self.bar.setVisible(False)
        lay.addWidget(self.bar)
        row = QHBoxLayout()
        self.skip_btn = QPushButton("Skip this version")
        self.skip_btn.clicked.connect(self.skip)
        row.addWidget(self.skip_btn)
        row.addStretch(1)
        self.later_btn = QPushButton("Later")
        self.later_btn.clicked.connect(self.later)
        row.addWidget(self.later_btn)
        self.install_btn = QPushButton("Install now")
        self.install_btn.setObjectName("Primary")
        self.install_btn.setDefault(True)
        self.install_btn.clicked.connect(self.install)
        row.addWidget(self.install_btn)
        lay.addLayout(row)

    def skip(self):
        u = dict(self.ctx.settings.get("updates") or {})
        u["skipped"] = self.rel.version
        self.ctx.settings.set("updates", u)
        self.reject()

    def later(self):
        if self.thread is not None:
            self.thread.cancel()
        self.reject()

    def install(self):
        if not getattr(sys, "frozen", False):
            # Running from source: there is no installed program to replace.
            QDesktopServices.openUrl(QUrl(self.rel.page_url))
            self.status.setText("Running from source - opened the release page in your browser instead.")
            return
        self.install_btn.setEnabled(False)
        self.skip_btn.setEnabled(False)
        self.status.setText("Backing up your data first...")
        self.repaint()
        try:
            path = backup.create_backup(self.ctx.db, self.ctx.paths, self.ctx.settings, "pre-update")
            get_logger().info("Update %s -> %s: pre-update backup %s", APP_VERSION, self.rel.version, path.name)
        except Exception as exc:  # noqa: BLE001
            ref = log_error("Pre-update backup failed", exc)
            self.status.setText(f"<span style='color:#b42318'>Your data could not be backed up ({exc}), so the update "
                                f"was not started. Nothing was changed. Reference {ref}.</span>")
            self.install_btn.setEnabled(True)
            return
        self.status.setText(f"Backup saved ({path.name}). Downloading the update...")
        self.bar.setVisible(True)
        self.thread = DownloadThread(self.rel, self)
        self.thread.progress.connect(self._progress)
        self.thread.ok.connect(self._downloaded)
        self.thread.failed.connect(self._failed)
        self.thread.start()

    def _progress(self, done: int, total: int):
        if total:
            self.bar.setMaximum(total)
            self.bar.setValue(done)
            self.status.setText(f"Downloading... {done / 1_000_000:.1f} of {total / 1_000_000:.1f} MB")

    def _failed(self, msg: str):
        ref = log_error("Update download failed", RuntimeError(msg))
        self.bar.setVisible(False)
        self.status.setText(f"<span style='color:#b42318'>The update could not be downloaded ({msg}). Nothing was "
                            f"changed - try again later. Reference {ref}.</span>")
        self.install_btn.setEnabled(True)

    def _downloaded(self, path: str):
        self.status.setText("Starting the installer. The app will close and reopen by itself in a moment...")
        self.repaint()
        try:
            updater.launch_installer(Path(path))
        except Exception as exc:  # noqa: BLE001
            ref = log_error("Could not start the installer", exc)
            self.status.setText(f"<span style='color:#b42318'>The installer could not be started ({exc}). "
                                f"Reference {ref}. You can run it yourself: {path}</span>")
            return
        get_logger().info("Installer started for %s; closing for update", self.rel.version)
        self.accept()
        self.win.close_for_update()


class UpdateController:
    """Owns the background check so results reach the window safely."""

    def __init__(self, window):
        self.win = window
        self.thread: CheckThread | None = None
        self.manual = False
        self.on_status = None          # optional callback(str) for the Settings page

    def check(self, manual: bool = False, on_status=None):
        if self.thread is not None and self.thread.isRunning():
            return
        self.manual = manual
        self.on_status = on_status
        if on_status:
            on_status("Checking for updates...")
        self.thread = CheckThread(self.win)
        self.thread.done.connect(self._done)
        self.thread.start()

    def _done(self, rel, error: str):
        settings = self.win.ctx.settings
        updater.record_check(settings, error or None)
        if self.win.ctx.closing:
            return
        if error:
            get_logger().info("Update check failed: %s", error)
            msg = "Couldn't reach GitHub to check for updates. Check the internet connection and try again."
            if self.on_status:
                self.on_status(msg)
            if self.manual:
                from app.ui.widgets import warn
                warn(self.win, "Check for updates", msg)
            return
        if rel is None:
            msg = f"You have the latest version ({APP_VERSION})."
            if self.on_status:
                self.on_status(msg)
            if self.manual:
                from app.ui.widgets import info
                info(self.win, "Check for updates", msg)
            return
        if self.on_status:
            self.on_status(f"Version {rel.version} is available.")
        skipped = (settings.get("updates") or {}).get("skipped")
        if not self.manual and skipped == rel.version:
            return
        self.win.update_available(rel)

    @staticmethod
    def open_releases_page():
        QDesktopServices.openUrl(QUrl(updater.RELEASES_PAGE))
