"""Shared UI building blocks and the application context."""
from __future__ import annotations

import sys
import traceback
from datetime import datetime

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QDialogButtonBox, QFrame, QHBoxLayout, QHeaderView, QLabel,
                               QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from app.config import Paths, Settings
from app.db.connection import Database
from app.logging_setup import log_error
from app.ui import theme


class AppContext(QObject):
    """Shared state for all pages. `changed` fires after any data change."""
    changed = Signal(str)
    navigate = Signal(str, object)

    def __init__(self, paths: Paths, settings: Settings, db: Database):
        super().__init__()
        self.paths = paths
        self.settings = settings
        self.db = db
        self.closing = False     # set while the app shuts down: no dialogs, no database work

    @property
    def hc(self) -> bool:
        return bool(self.settings.get("high_contrast"))

    def fmt_date(self, iso: str | None, with_time: bool = False) -> str:
        if not iso:
            return "-"
        try:
            dt = datetime.fromisoformat(str(iso))
        except ValueError:
            return str(iso)
        return dt.strftime(self.settings.get("datetime_format" if with_time else "date_format"))

    def notify(self, what: str = "data") -> None:
        self.changed.emit(what)


# ------------------------------------------------------------------ layout
class Page(QWidget):
    """Scrollable page with a title and subtitle."""

    def __init__(self, ctx: AppContext, title: str, subtitle: str = "", scroll: bool = True):
        super().__init__()
        self.ctx = ctx
        self.setObjectName("Page")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        body = QWidget()
        body.setObjectName("Page")
        self.body = QVBoxLayout(body)
        self.body.setContentsMargins(28, 22, 28, 22)
        self.body.setSpacing(14)
        head = QVBoxLayout()
        head.setSpacing(2)
        self.title_label = QLabel(title)
        self.title_label.setObjectName("PageTitle")
        head.addWidget(self.title_label)
        if subtitle:
            sub = QLabel(subtitle)
            sub.setObjectName("PageSub")
            sub.setWordWrap(True)
            head.addWidget(sub)
        self.body.addLayout(head)
        if scroll:
            sa = QScrollArea()
            sa.setWidgetResizable(True)
            sa.setFrameShape(QFrame.NoFrame)
            sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            sa.setWidget(body)
            outer.addWidget(sa)
        else:
            outer.addWidget(body)

    def refresh(self) -> None:  # pages override
        pass


def card(title: str | None = None) -> tuple[QFrame, QVBoxLayout]:
    f = QFrame()
    f.setObjectName("Card")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(16, 14, 16, 14)
    lay.setSpacing(8)
    if title:
        t = QLabel(title)
        t.setObjectName("H2")
        lay.addWidget(t)
    return f, lay


def banner(text: str, kind: str = "info", button: QPushButton | None = None) -> QFrame:
    f = QFrame()
    f.setObjectName(f"Banner_{kind}")
    lay = QHBoxLayout(f)
    lay.setContentsMargins(12, 9, 12, 9)
    lab = QLabel(text)
    lab.setWordWrap(True)
    lab.setTextFormat(Qt.RichText)
    lab.setOpenExternalLinks(False)
    lay.addWidget(lab, 1)
    if button:
        lay.addWidget(button, 0, Qt.AlignVCenter)
    return f


def label(text: str, name: str | None = None, wrap: bool = True) -> QLabel:
    lab = QLabel(text)
    if name:
        lab.setObjectName(name)
    lab.setWordWrap(wrap)
    lab.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return lab


def button(text: str, kind: str | None = None, slot=None, tip: str | None = None) -> QPushButton:
    b = QPushButton(text)
    if kind:
        b.setObjectName(kind)
    if slot:
        b.clicked.connect(slot)
    if tip:
        b.setToolTip(tip)
    b.setCursor(Qt.PointingHandCursor)
    return b


class SegmentBar(QWidget):
    """Horizontal bar split into coloured segments: [(count, colour), ...] (v0.3.0 Home)."""

    def __init__(self, segments: list[tuple[int, str]], height: int = 14):
        super().__init__()
        self.segments = segments
        self.setFixedHeight(height)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def paintEvent(self, _event):
        from PySide6.QtGui import QColor, QPainter, QPainterPath
        total = sum(n for n, _ in self.segments) or 1
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self.rect()
        clip = QPainterPath()
        clip.addRoundedRect(r, r.height() / 2, r.height() / 2)
        p.setClipPath(clip)
        x = 0.0
        for n, colour in self.segments:
            if n <= 0:
                continue
            w = r.width() * n / total
            p.fillRect(int(round(x)), 0, int(round(x + w)) - int(round(x)), r.height(), QColor(colour))
            x += w
        p.end()


def legend_dot(colour: str, text: str) -> QLabel:
    lab = QLabel(f"<span style='color:{colour}; font-size:14pt'>&#9679;</span>&nbsp;{text}")
    lab.setObjectName("Small")
    return lab


def chip(text: str, key: str, hc: bool) -> QLabel:
    bg, fg = theme.status_colors(hc).get(key, ("#eee", "#333"))
    lab = QLabel(text)
    border = "border: 1px solid #fff;" if hc else ""
    lab.setStyleSheet(f"background:{bg}; color:{fg}; border-radius:9px; padding:2px 9px; font-weight:600; {border}")
    lab.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
    return lab


def status_text(row: dict) -> str:
    s = theme.STATUS_LABELS.get(row.get("status") or "not_started", row.get("status") or "")
    if row.get("mastery_stage") == "confirmed":
        s = "Mastery confirmed"
    elif row.get("mastery_stage") == "provisional":
        s = "Demonstrated (provisional)"
    return s


def status_key(row: dict) -> str:
    if row.get("mastery_stage") == "confirmed":
        return "confirmed"
    return row.get("status") or "not_started"


class Table(QTableWidget):
    def __init__(self, headers: list[str], stretch: int | None = None):
        super().__init__(0, len(headers))
        self.setHorizontalHeaderLabels(headers)
        self.verticalHeader().setVisible(False)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setAlternatingRowColors(True)
        self.setWordWrap(True)
        self.setShowGrid(False)
        h = self.horizontalHeader()
        h.setSectionResizeMode(QHeaderView.ResizeToContents)
        if stretch is not None:
            h.setSectionResizeMode(stretch, QHeaderView.Stretch)
        h.setHighlightSections(False)
        self.payloads: list = []

    def fill(self, rows: list[list], payloads: list | None = None) -> None:
        self.setSortingEnabled(False)
        self.setRowCount(len(rows))
        for r, row in enumerate(rows):
            for c, v in enumerate(row):
                it = QTableWidgetItem("" if v is None else str(v))
                it.setToolTip("" if v is None else str(v)[:500])
                self.setItem(r, c, it)
        self.payloads = payloads or []
        self.resizeRowsToContents()

    def selected_payload(self):
        r = self.currentRow()
        if r < 0 or r >= len(self.payloads):
            return None
        return self.payloads[r]


# ----------------------------------------------------------------- dialogs
def copy_to_clipboard(text: str) -> None:
    QGuiApplication.clipboard().setText(text)


def info(parent, title: str, text: str) -> None:
    QMessageBox.information(parent, title, text)


def warn(parent, title: str, text: str) -> None:
    QMessageBox.warning(parent, title, text)


def ask(parent, title: str, text: str, yes: str = "Yes", no: str = "Cancel") -> bool:
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Question)
    box.setWindowTitle(title)
    box.setText(text)
    y = box.addButton(yes, QMessageBox.AcceptRole)
    box.addButton(no, QMessageBox.RejectRole)
    box.exec()
    return box.clickedButton() is y


def show_error(parent, what: str, exc: BaseException | None = None) -> None:
    """Plain-language error with a local diagnostic reference (Decision 184B)."""
    ref = log_error(what, exc)
    detail = str(exc) if exc else ""
    QMessageBox.warning(parent, "Something went wrong",
                        f"{what}\n\n{detail}\n\nNothing has been lost: unfinished work is saved automatically.\n"
                        f"Diagnostic reference: {ref}\n(Technical details are in the local log file.)")


def guarded(parent, what: str):
    """Decorator for slots: shows a friendly error instead of crashing."""
    def deco(fn):
        def wrapper(*a, **k):
            try:
                return fn(*a, **k)
            except Exception as exc:  # noqa: BLE001
                if sys.stderr:              # a packaged windowed app has no console
                    traceback.print_exc()
                show_error(parent() if callable(parent) else parent, what, exc)
        return wrapper
    return deco


class TextDialog(QDialog):
    def __init__(self, parent, title: str, text: str, copy: bool = True, html: bool = False):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(820, 620)
        lay = QVBoxLayout(self)
        if html:
            from PySide6.QtWidgets import QTextBrowser
            ed = QTextBrowser()
            ed.setHtml(text)
        else:
            ed = QPlainTextEdit(text)
            ed.setReadOnly(True)
        lay.addWidget(ed)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        if copy:
            b = bb.addButton("Copy", QDialogButtonBox.ActionRole)
            b.clicked.connect(lambda: copy_to_clipboard(text))
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)


def hrow(*widgets, stretch_last: bool = False, spacing: int = 8) -> QHBoxLayout:
    lay = QHBoxLayout()
    lay.setSpacing(spacing)
    for w in widgets:
        if w is None:
            lay.addStretch(1)
        elif isinstance(w, QWidget):
            lay.addWidget(w)
        else:
            lay.addLayout(w)
    if stretch_last:
        lay.addStretch(1)
    return lay


def clear_layout(lay) -> None:
    while lay.count():
        it = lay.takeAt(0)
        w = it.widget()
        if w is not None:
            w.hide()
            w.setParent(None)
            w.deleteLater()
        elif it.layout() is not None:
            clear_layout(it.layout())
