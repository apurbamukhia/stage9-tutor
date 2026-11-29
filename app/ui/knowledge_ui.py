"""v0.9.0: the knowledge layer in the window.

KnowledgeRunner prepares documents in the background (page text, text recognition, fingerprints,
search index). It starts by itself a little after the app opens and after books are added, and can
be started from Library > Knowledge. Reading and recognition happen on one background thread; the
database is only written on the main thread, one document at a time.

KnowledgePage (Library > Knowledge): how much is ready, and search across everything.
"""
from __future__ import annotations

import os
import queue
import threading
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QComboBox, QFrame, QGridLayout, QLabel, QLineEdit, QTextBrowser

from app.config import SUBJECT_NAMES
from app.knowledge import index, pipeline
from app.logging_setup import get_logger, log_error
from app.ui.widgets import AppContext, Page, Table, button, card, hrow, label, stat


class _Worker:
    """One long-lived background thread. Text recognition must always run on the same thread."""

    def __init__(self):
        self.inbox: queue.Queue = queue.Queue()
        self.outbox: queue.Queue = queue.Queue()
        self.thread = threading.Thread(target=self._loop, name="knowledge", daemon=True)
        self.thread.start()

    def _loop(self):
        while True:
            tag, fn, args = self.inbox.get()
            try:
                self.outbox.put((tag, True, fn(*args)))
            except BaseException as exc:  # noqa: BLE001 - reported to the main thread
                self.outbox.put((tag, False, exc))

    def submit(self, tag, fn, *args):
        self.inbox.put((tag, fn, args))


class KnowledgeRunner(QObject):
    progress = Signal(str)
    finished = Signal(dict)

    AUTO_SETTING = "knowledge_auto_prepare"

    def __init__(self, ctx: AppContext, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self._worker: _Worker | None = None
        self._busy = False
        self._cancel = False
        self._jobs: list[pipeline.Job] = []
        self._total = 0
        self._done = 0
        self._ocr_pages = 0
        self._db = None
        self._conn = None
        self.status_text = ""
        self.ocr_status: str | None = None
        self._timer = QTimer(self)
        self._timer.setInterval(150)
        self._timer.timeout.connect(self._poll)
        self._auto = QTimer(self)
        self._auto.setSingleShot(True)
        self._auto.setInterval(4000)
        self._auto.timeout.connect(lambda: self.start(manual=False))

    # --------------------------------------------------------------- state
    @property
    def busy(self) -> bool:
        return self._busy

    def allowed(self) -> tuple[bool, str]:
        from app.core import content
        if self.ctx.closing or self.ctx.db is None or not self.ctx.db.is_open:
            return False, "The app is closing."
        if content.repository_locked(self.ctx.settings, self.ctx.db):
            return False, "This is a Student computer: documents are prepared on the Studio and arrive with new content."
        return True, ""

    def auto_enabled(self) -> bool:
        return bool(self.ctx.settings.get(self.AUTO_SETTING, True))

    def schedule(self, delay_ms: int = 4000) -> None:
        """Start soon by itself (after the app opens, after books are added)."""
        if self.auto_enabled() and not self._busy and not self.ctx.closing:
            self._auto.start(delay_ms)

    # -------------------------------------------------------------- running
    def start(self, manual: bool = True) -> bool:
        ok, _why = self.allowed()
        if self._busy or not ok:
            return False
        if self._worker is None:
            self._worker = _Worker()
        self._busy, self._cancel = True, False
        self._db, self._conn = self.ctx.db, self.ctx.db.repo
        self._done = self._ocr_pages = 0
        self._say("Checking what needs preparing...")
        from app.knowledge import ocr
        self._worker.submit("ocr", ocr.status)          # creates the recognition engine on the worker thread
        self._timer.start()
        return True

    def cancel(self) -> None:
        self._cancel = True
        self._auto.stop()

    def _stale(self) -> bool:
        db = self.ctx.db
        return self._cancel or self.ctx.closing or db is not self._db or db is None or db.repo is not self._conn

    def _say(self, text: str) -> None:
        self.status_text = text
        self.progress.emit(text)

    def _next(self) -> None:
        if not self._jobs or self._stale():
            self._finish()
            return
        job = self._jobs.pop(0)
        n = self._total - len(self._jobs)
        self._say(f"Preparing {n} of {self._total}: {job.title}")
        self._worker.submit("job", pipeline.compute, job, self._say_from_thread, lambda: self._stale_flag)

    # progress from the worker thread: only store the text; the timer shows it
    def _say_from_thread(self, text: str) -> None:
        self._pending_text = text

    _pending_text: str | None = None
    _stale_flag = False

    def _poll(self) -> None:
        self._stale_flag = self._stale()
        if self._pending_text:
            self._say(self._pending_text)
            self._pending_text = None
        try:
            tag, ok, value = self._worker.outbox.get_nowait()
        except queue.Empty:
            return
        if tag == "ocr":
            self.ocr_status = value if ok else f"Text recognition could not be checked ({value})."
            if self._stale():
                self._finish()
                return
            try:
                self._jobs = pipeline.plan(self.ctx.db, self.ctx.paths, self.ocr_status == "available")
            except Exception as exc:  # noqa: BLE001
                log_error("Knowledge: planning failed", exc)
                self._jobs = []
            self._total = len(self._jobs)
            self._next()
            return
        if not ok:
            log_error("Knowledge: preparing a document failed", value)
        elif not self._stale():
            try:
                r = pipeline.store(self.ctx.db, value)
                if r.get("stored"):
                    self._done += 1
                    self._ocr_pages += r.get("ocr", 0)
            except Exception as exc:  # noqa: BLE001
                log_error("Knowledge: storing a document failed", exc)
        self._next()

    def _finish(self) -> None:
        self._timer.stop()
        self._busy = False
        result = {"documents": self._done, "ocr_pages": self._ocr_pages, "cancelled": self._cancel}
        if self._done:
            get_logger().info("Knowledge: prepared %s document(s), %s page(s) by text recognition",
                              self._done, self._ocr_pages)
            self._say(f"Prepared {self._done} document(s)" +
                      (f", {self._ocr_pages} page(s) read by text recognition" if self._ocr_pages else ""))
        else:
            self._say("Everything is prepared" if not self._cancel else "Stopped")
        self.finished.emit(result)


# ---------------------------------------------------------------- the page
ROLE_NAMES = {"teaching_material": "Book", "question": "Questions", "mark_scheme": "Mark scheme",
              "curriculum": "Curriculum", "other": "Other"}


class KnowledgePage(Page):
    def __init__(self, ctx: AppContext):
        super().__init__(ctx, "Knowledge", "Search everything in your books and papers. Documents are prepared by "
                                           "themselves; nothing here needs AI.", scroll=False)
        self.runner: KnowledgeRunner = ctx.knowledge
        self.prepare_btn = button("Prepare now", "Primary", self._prepare,
                                  "Read new documents, recognise text in scanned pages and update the search index")
        self.header_actions.addWidget(self.prepare_btn)

        panel, pl = card()
        grid = QGridLayout()
        grid.setHorizontalSpacing(28)
        self.tiles = {}
        for col, (key, caption, tip) in enumerate((
                ("docs", "documents searchable", "Current versions of your sources with text in the search index"),
                ("pages", "pages with text", "Pages that had text, plus pages read by text recognition"),
                ("ocr", "read by text recognition", "Scanned pages read with Windows' built-in text recognition"),
                ("empty", "pages still without text", "Usually pictures, blank pages, or scans waiting for text "
                                                      "recognition"))):
            w = stat("-", caption, tip)
            self.tiles[key] = w
            grid.addWidget(w, 0, col)
        pl.addLayout(grid)
        self.state = QLabel("")
        self.state.setObjectName("Small")
        self.state.setWordWrap(True)
        pl.addWidget(self.state)
        self.body.addWidget(panel)

        self.query = QLineEdit()
        self.query.setPlaceholderText("Search books, papers and mark schemes, for example: hypotenuse")
        self.query.returnPressed.connect(self._search)
        self.subject = QComboBox()
        self.subject.addItem("All subjects", None)
        for code, name in SUBJECT_NAMES.items():
            self.subject.addItem(name, code)
        self.subject.currentIndexChanged.connect(lambda *_: self._search() if self.query.text().strip() else None)
        self.body.addLayout(hrow(self.query, self.subject, button("Search", None, self._search), stretch_last=False))
        self.count = label("", "Small")
        self.body.addWidget(self.count)
        self.table = Table(["Document", "Pages", "Match"], stretch=2)
        self.table.cellDoubleClicked.connect(lambda *_: self._open())
        self.table.currentCellChanged.connect(lambda *_: self._preview())
        self.body.addWidget(self.table, 3)
        self.preview = QTextBrowser()
        self.preview.setOpenLinks(False)
        self.preview.setFrameShape(QFrame.NoFrame)
        self.preview.setMaximumHeight(190)
        self.preview.setVisible(False)
        self.body.addWidget(self.preview)
        self.body.addLayout(hrow(None, button("Open the original", None, self._open)))
        self.runner.progress.connect(self._progress)
        self.runner.finished.connect(lambda _r: self.refresh())

    def _set_tile(self, key: str, value) -> None:
        self.tiles[key].findChild(QLabel, "StatValue").setText(str(value))

    def refresh(self):
        try:
            s = pipeline.summary(self.ctx.db)
        except Exception as exc:  # noqa: BLE001
            log_error("Knowledge summary could not be shown", exc)
            return
        self._set_tile("docs", f"{s['searchable']} / {s['documents']}")
        self._set_tile("pages", s["pages_text"] + s["pages_ocr"])
        self._set_tile("ocr", s["pages_ocr"])
        self._set_tile("empty", s["pages_empty"])
        ok, why = self.runner.allowed()
        self.prepare_btn.setEnabled(ok and not self.runner.busy)
        lines = []
        if self.runner.busy:
            lines.append(self.runner.status_text)
        elif not ok:
            lines.append(why)
        elif s["prepared"] < s["documents"]:
            lines.append(f"{s['documents'] - s['prepared']} document(s) waiting to be prepared.")
        if s["ocr_waiting"] and self.runner.ocr_status and self.runner.ocr_status != "available":
            lines.append(f"{s['ocr_waiting']} scanned document(s) wait for text recognition: {self.runner.ocr_status}")
        self.state.setText("  ".join(lines))

    def _progress(self, text: str):
        self.state.setText(text)
        self.prepare_btn.setEnabled(not self.runner.busy)

    def _prepare(self):
        if self.runner.start(manual=True):
            self.prepare_btn.setEnabled(False)

    def _search(self):
        q = self.query.text().strip()
        hits = index.search(self.ctx.db, q, subject=self.subject.currentData()) if q else []
        self.table.fill([[f"{h.title}  ·  {ROLE_NAMES.get(h.resource_role, '')}", h.pages, h.snippet] for h in hits],
                        hits)
        self.count.setText((f"{len(hits)} match(es)" if hits else "No matches. Try fewer or different words.")
                           if q else "")
        self.preview.clear()
        self.preview.setVisible(bool(hits))
        if hits:
            self.table.selectRow(0)

    def _preview(self):
        h = self.table.selected_payload()
        if not h:
            self.preview.clear()
            return
        text = index.chunk_text(self.ctx.db, h.chunk_id)
        self.preview.setHtml(f"<b>{_esc(h.title)}</b> &nbsp;{h.pages}<br>{_mark(_esc(text), self.query.text())}")

    def _open(self):
        h = self.table.selected_payload()
        if not h or not h.stored_path:
            return
        path = self.ctx.paths.root / Path(str(h.stored_path).replace("\\", "/"))
        if path.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(os.fspath(path)))


def _mark(html: str, query: str) -> str:
    """Bold the searched words in the preview."""
    import re
    for t in sorted(set(index._terms(query)), key=len, reverse=True):
        html = re.sub(rf"(?i)\b({re.escape(t)}\w*)", r"<b>\1</b>", html)
    return html


def _esc(s: str) -> str:
    return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\n", "<br>")
