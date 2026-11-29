"""Shared UI building blocks and the application context."""
from __future__ import annotations

import sys
import traceback
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QFont, QFontMetrics, QGuiApplication, QPainter
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QDialog, QDialogButtonBox, QFrame, QHBoxLayout, QHeaderView, QLabel,
                               QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QTableWidget,
                               QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTableWidgetItem, QVBoxLayout,
                               QWidget)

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
        self.body.setContentsMargins(32, 26, 32, 26)
        self.body.setSpacing(16)
        # v0.7.0 header: title and one short line on the left, the page's main actions on the right.
        top = QHBoxLayout()
        top.setSpacing(10)
        head = QVBoxLayout()
        head.setSpacing(3)
        self.title_label = QLabel(title)
        self.title_label.setObjectName("PageTitle")
        head.addWidget(self.title_label)
        self.subtitle_label = QLabel(subtitle)
        self.subtitle_label.setObjectName("PageSub")
        self.subtitle_label.setWordWrap(True)
        if not subtitle:        # v0.9.3: only ever hide here - showing a widget before it has a parent flashes a window
            self.subtitle_label.hide()
        head.addWidget(self.subtitle_label)
        top.addLayout(head, 1)
        self.header_actions = QHBoxLayout()
        self.header_actions.setSpacing(8)
        top.addLayout(self.header_actions)
        self.body.addLayout(top)
        self.body.addSpacing(4)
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
    lay.setContentsMargins(18, 16, 18, 16)
    lay.setSpacing(9)
    if title:
        t = QLabel(title)
        t.setObjectName("SectionTitle")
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


# ------------------------------------------------------------ v0.7.0 building blocks
def panel(title: str | None = None, action: QWidget | None = None, margins=(18, 16, 18, 16)) -> tuple[QFrame, QVBoxLayout]:
    """A white panel with an optional heading row (title left, one action right)."""
    f = QFrame()
    f.setObjectName("Panel")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(*margins)
    lay.setSpacing(10)
    if title or action:
        row = QHBoxLayout()
        if title:
            t = QLabel(title)
            t.setObjectName("SectionTitle")
            row.addWidget(t)
        row.addStretch(1)
        if action:
            row.addWidget(action)
        lay.addLayout(row)
    return f, lay


def stat(value: str, caption: str, tip: str = "") -> QWidget:
    """A number with a plain caption underneath (no box of its own - it sits inside a panel)."""
    w = QWidget()
    lay = QVBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(1)
    v = QLabel(value)
    v.setObjectName("StatValue")
    c = QLabel(caption)
    c.setObjectName("StatLabel")
    c.setWordWrap(True)
    lay.addWidget(v)
    lay.addWidget(c)
    if tip:
        w.setToolTip(tip)
    return w


class ProgressRing(QWidget):
    """A ring showing a percentage, with the number in the middle (v0.7.0 subject progress)."""

    def __init__(self, pct: int, colour: str, size: int = 64, track: str = "#e3e6ec", text: str | None = None):
        super().__init__()
        self.pct, self.colour, self.track, self.text = max(0, min(100, pct)), colour, track, text
        self.setFixedSize(size, size)

    def paintEvent(self, _ev):
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QColor, QPen
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w = max(5.0, self.width() / 10)
        r = QRectF(w / 2 + 1, w / 2 + 1, self.width() - w - 2, self.height() - w - 2)
        pen = QPen(QColor(self.track), w)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.drawEllipse(r)
        if self.pct:
            pen.setColor(QColor(self.colour))
            p.setPen(pen)
            p.drawArc(r, 90 * 16, int(-self.pct / 100 * 360 * 16))
        f = QFont(self.font())
        f.setPointSizeF(max(8.0, self.width() / 6.2))
        f.setWeight(QFont.DemiBold)
        p.setFont(f)
        p.setPen(QColor(self.palette().color(self.foregroundRole())))
        p.drawText(self.rect(), Qt.AlignCenter, self.text if self.text is not None else f"{self.pct}%")
        p.end()


def empty_state(title: str, text: str = "", action: QWidget | None = None, icon_name: str = "check") -> QWidget:
    """Shown instead of an empty table: what this means and what to do next."""
    from app.ui import icons
    w = QFrame()
    w.setObjectName("Panel")
    lay = QVBoxLayout(w)
    lay.setContentsMargins(24, 40, 24, 40)
    lay.setSpacing(8)
    ic = QLabel()
    ic.setPixmap(icons.pixmap(icon_name, "#8a93a5", 34))
    ic.setAlignment(Qt.AlignCenter)
    lay.addWidget(ic)
    t = QLabel(title)
    t.setObjectName("EmptyTitle")
    t.setAlignment(Qt.AlignCenter)
    lay.addWidget(t)
    if text:
        d = QLabel(text)
        d.setObjectName("Muted")
        d.setWordWrap(True)
        d.setAlignment(Qt.AlignCenter)
        lay.addWidget(d)
    if action:
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(action)
        row.addStretch(1)
        lay.addSpacing(6)
        lay.addLayout(row)
    return w


class Segmented(QFrame):
    """A row of mutually exclusive options (v0.7.0: subject filters)."""
    changed = Signal(object)

    def __init__(self, options: list[tuple[str, object]], current=None):
        super().__init__()
        self.setObjectName("SegBar")
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(3, 3, 3, 3)
        lay.setSpacing(2)
        self.buttons = {}
        self._value = current if current is not None else options[0][1]
        for text, value in options:
            b = QPushButton(text)
            b.setObjectName("Seg")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setChecked(value == self._value)
            b.clicked.connect(lambda _=False, v=value: self.set_value(v, emit=True))
            self.buttons[value] = b
            lay.addWidget(b)

    def value(self):
        return self._value

    def set_value(self, value, emit: bool = False):
        self._value = value
        for v, b in self.buttons.items():
            b.setChecked(v == value)
        if emit:
            self.changed.emit(value)


class NavButton(QPushButton):
    """Sidebar entry with an icon and a count badge on the right."""

    def __init__(self, text: str, icon_name: str, colours: dict):
        super().__init__(text)
        from PySide6.QtCore import QSize
        from app.ui import icons
        self.setObjectName("Nav")
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setIcon(icons.icon(icon_name, colours["side_text"], colours["side_active_text"]))
        self.setIconSize(QSize(19, 19))
        self.count = 0

    def set_count(self, n: int):
        self.count = n
        self.update()

    def paintEvent(self, ev):
        super().paintEvent(ev)
        if not self.count:
            return
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QColor
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        f = QFont(self.font())
        f.setPointSizeF(max(7.5, f.pointSizeF() - 2))
        f.setWeight(QFont.DemiBold)
        p.setFont(f)
        txt = str(self.count) if self.count < 100 else "99+"
        tw = QFontMetrics(f).horizontalAdvance(txt) + 14
        h = QFontMetrics(f).height() + 4
        r = QRectF(self.width() - tw - 12, (self.height() - h) / 2, tw, h)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(theme.palette(False)["highlight"]))
        p.drawRoundedRect(r, h / 2, h / 2)
        p.setPen(QColor(theme.palette(False)["highlight_text"]))
        p.drawText(r, Qt.AlignCenter, txt)
        p.end()


def subject_dot(code: str, hc: bool = False, size: int = 10) -> QLabel:
    lab = QLabel()
    lab.setFixedSize(size, size)
    lab.setStyleSheet(f"background:{theme.subject_colour(code, hc)}; border-radius:{size // 2}px;")
    return lab


class ChoiceCard(QFrame):
    """A clickable card that can be selected (v0.6.2: strands, chapters and objectives on the Session page)."""
    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("SourceCard")
        self.setCursor(Qt.PointingHandCursor)
        self.setProperty("selected", False)

    def set_selected(self, on: bool) -> None:
        self.setProperty("selected", bool(on))
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, ev):
        if ev.button() == Qt.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(ev)


class SlideArea(QWidget):
    """Content that slides sideways when it changes (v0.6.3): forward = the old view leaves to the left and the
    new one comes in from the right; back = the other way. Pictures of both views are animated on top, so the
    real widgets never move inside their layouts. The pictures live inside this widget, so they move with it
    and are clipped to it."""
    DURATION = 280
    animate = True

    def __init__(self, parent=None):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.inner = QWidget(self)
        outer.addWidget(self.inner)
        self.body = QVBoxLayout(self.inner)
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(10)
        self._overlay = None
        self._group = None

    def change(self, rebuild, direction: int = 0) -> None:
        """Run rebuild() (which refills self.body) and slide: direction 1 forward, -1 back, 0 no animation."""
        from PySide6.QtCore import QEasingCurve, QEvent, QParallelAnimationGroup, QPoint, QPropertyAnimation
        from PySide6.QtWidgets import QGraphicsOpacityEffect
        self._finish()
        if not (direction and self.animate and self.isVisible() and self.width() > 0 and self.height() > 0):
            rebuild()
            return
        w = self.width()
        old = self._snap()
        rebuild()
        # New widgets in a visible window are only shown on the next turn of the event loop; show them now
        # and lay the new view out completely (nested grids and cards included) before taking its picture.
        for child in self.inner.findChildren(QWidget):
            if child.isHidden() and not child.testAttribute(Qt.WA_WState_ExplicitShowHide):
                child.setVisible(True)
        for _ in range(4):
            QApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
            self.body.activate()
            h_new = self.body.totalHeightForWidth(w) if self.body.hasHeightForWidth() else 0
            self.inner.resize(w, max(h_new, self.body.sizeHint().height(), 1))
        new = self._snap()
        height = max(old.height(), new.height())
        self.setMinimumHeight(height)
        hide = QGraphicsOpacityEffect(self.inner)
        hide.setOpacity(0.0)
        self.inner.setGraphicsEffect(hide)
        ov = QWidget(self)
        ov.setGeometry(0, 0, w, height)
        ov.setAttribute(Qt.WA_TransparentForMouseEvents)
        a, b = QLabel(ov), QLabel(ov)
        a.setPixmap(old)
        b.setPixmap(new)
        a.setGeometry(0, 0, w, old.height())
        b.setGeometry(direction * w, 0, w, new.height())
        fade = QGraphicsOpacityEffect(a)
        a.setGraphicsEffect(fade)
        ov.show()
        ov.raise_()
        group = QParallelAnimationGroup(self)
        for target, prop, start, end in ((a, b"pos", QPoint(0, 0), QPoint(-direction * w, 0)),
                                         (b, b"pos", QPoint(direction * w, 0), QPoint(0, 0)),
                                         (fade, b"opacity", 1.0, 0.2)):
            anim = QPropertyAnimation(target, prop, group)
            anim.setDuration(self.DURATION)
            anim.setStartValue(start)
            anim.setEndValue(end)
            anim.setEasingCurve(QEasingCurve.OutCubic)
            group.addAnimation(anim)
        group.finished.connect(self._finish)
        self._overlay, self._group = ov, group
        group.start()

    def _snap(self):
        """A picture of the content without the window background, so the card's own colour shows through."""
        from PySide6.QtCore import QPoint
        from PySide6.QtGui import QPixmap, QRegion
        dpr = self.devicePixelRatioF()
        pm = QPixmap(int(self.inner.width() * dpr), int(self.inner.height() * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.transparent)
        self.inner.render(pm, QPoint(), QRegion(), QWidget.RenderFlag.DrawChildren)
        return pm

    def _finish(self):
        if self._group is not None:
            g, self._group = self._group, None
            try:
                g.finished.disconnect(self._finish)
            except (RuntimeError, TypeError):
                pass
            g.stop()
            g.deleteLater()
        if self._overlay is not None:
            self._overlay.deleteLater()
            self._overlay = None
            self.inner.setGraphicsEffect(None)
            self.setMinimumHeight(0)


def fade_in(widget: QWidget, duration: int = 350) -> None:
    """Fade a freshly shown widget in (v0.6.3: the newest breadcrumb)."""
    from PySide6.QtCore import QPropertyAnimation
    from PySide6.QtWidgets import QGraphicsOpacityEffect
    if not SlideArea.animate:
        return
    eff = QGraphicsOpacityEffect(widget)
    widget.setGraphicsEffect(eff)
    anim = QPropertyAnimation(eff, b"opacity", widget)
    anim.setDuration(duration)
    anim.setStartValue(0.0)
    anim.setEndValue(1.0)
    anim.finished.connect(lambda: widget.setGraphicsEffect(None))
    anim.start()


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


BADGE_ROLE = Qt.UserRole + 41


class BadgeDelegate(QStyledItemDelegate):
    """Draws cells that carry BADGE_ROLE=(background, foreground) as rounded badges (v0.3.1)."""

    # v0.5.1: sizeHint is called for every cell whenever Qt re-measures a table, so measurements are
    # cached by (font, width, text). Before this, a table of a few hundred rows could freeze the app.
    def __init__(self, parent=None):
        super().__init__(parent)
        self._cache: dict = {}

    def sizeHint(self, option, index):
        from PySide6.QtCore import QRect, QSize
        text = str(index.data(Qt.DisplayRole) or "")
        badge = bool(index.data(BADGE_ROLE))
        table = self.parent()
        wrap = (not badge and bool(text) and isinstance(table, QTableWidget) and table.wordWrap())
        width = max(40, table.columnWidth(index.column()) - 22) if wrap else 0
        key = (option.font.key(), badge, width, text)
        hit = self._cache.get(key)
        if hit is not None:
            return hit
        base = super().sizeHint(option, index)
        if badge:
            f = QFont(option.font)
            f.setBold(True)
            fm = QFontMetrics(f)
            size = QSize(max(base.width(), fm.horizontalAdvance(text) + 34), max(base.height(), fm.height() + 14))
        elif wrap:
            # Account for the cell padding from the stylesheet so wrapped text is never cut off.
            fm = QFontMetrics(option.font)
            h = fm.boundingRect(QRect(0, 0, width, 100000), int(Qt.TextWordWrap), text).height() + 16
            size = QSize(base.width(), max(base.height(), h))
        else:
            size = base
        if len(self._cache) > 20000:
            self._cache.clear()
        self._cache[key] = size
        return size

    def paint(self, painter, option, index):
        badge = index.data(BADGE_ROLE)
        if not badge:
            return super().paint(painter, option, index)
        from PySide6.QtCore import QRect
        from PySide6.QtGui import QColor
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text = opt.text
        opt.text = ""
        widget = opt.widget
        (widget.style() if widget else QApplication.style()).drawControl(QStyle.CE_ItemViewItem, opt, painter, widget)
        bg, fg = badge
        f = QFont(opt.font)
        f.setBold(True)
        fm = QFontMetrics(f)
        avail = opt.rect.width() - 12
        shown = fm.elidedText(text, Qt.ElideRight, max(20, avail - 16))
        w = min(fm.horizontalAdvance(shown) + 18, avail)
        h = fm.height() + 6
        centered = bool(index.data(Qt.TextAlignmentRole) and (index.data(Qt.TextAlignmentRole) & Qt.AlignHCenter))
        x = opt.rect.left() + (opt.rect.width() - w) // 2 if centered else opt.rect.left() + 6
        r = QRect(x, opt.rect.center().y() - h // 2 + 1, w, h)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(bg))
        painter.drawRoundedRect(r, h / 2, h / 2)
        painter.setPen(QColor(fg))
        painter.setFont(f)
        painter.drawText(r, Qt.AlignCenter, shown)
        painter.restore()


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
        self.verticalHeader().setMinimumSectionSize(38)
        self.setItemDelegate(BadgeDelegate(self))
        h = self.horizontalHeader()
        h.setSectionResizeMode(QHeaderView.ResizeToContents)
        if stretch is not None:
            h.setSectionResizeMode(stretch, QHeaderView.Stretch)
        h.setHighlightSections(False)
        self.payloads: list = []
        # Re-measure row heights once column widths settle, so wrapped text is never cut off.
        from PySide6.QtCore import QTimer
        self._rows_timer = QTimer(self)
        self._rows_timer.setSingleShot(True)
        self._rows_timer.setInterval(60)
        self._rows_timer.timeout.connect(self.resizeRowsToContents)
        h.sectionResized.connect(lambda *_: self._rows_timer.start())

    # v0.3.0: easier-to-read tables. Empty markers fade, statuses become coloured badges and
    # percentages are coloured by band. Presentation only - the values themselves are unchanged.
    hc = False                       # set by apply_theme
    EMPTY = {"n/a", "-", "", "not assessed", "none", "unknown"}
    STATUS_WORDS = {
        "not started": "not_started", "introduced": "introduced", "practising": "practising",
        "demonstrated": "demonstrated_understanding", "needs review": "needs_review", "mastery confirmed": "confirmed",
        "provisional": "provisional", "verified": "confirmed", "usable": "provisional", "unverified": "not_started",
        "rejected": "needs_review", "retention check due": "due", "open": "practising", "fixed": "confirmed",
        "completed": "confirmed", "awaiting report": "due", "in progress": "introduced", "prepared": "introduced",
        "partial": "practising", "abandoned": "not_started", "report missing": "needs_review",
    }

    def _decorate(self, it: QTableWidgetItem, text: str) -> None:
        from PySide6.QtGui import QBrush, QColor
        low = text.strip().lower()
        colours = theme.status_colors(self.hc)
        if low in self.EMPTY:
            it.setForeground(QBrush(QColor("#ffffff" if self.hc else "#9aa1ad")))
            it.setTextAlignment(Qt.AlignCenter)
            return
        key = self.STATUS_WORDS.get(low) or next((v for k, v in self.STATUS_WORDS.items()
                                                  if low.startswith(k + " ") or low.startswith(k + " (")), None)
        if key and key in colours and len(text) <= 40:
            it.setData(BADGE_ROLE, colours[key])
            return
        if low.endswith("%") and low[:-1].replace(".", "", 1).isdigit() and len(low) <= 6:
            pct = float(low[:-1])
            k = "confirmed" if pct >= 80 else ("practising" if pct >= 60 else "needs_review")
            it.setTextAlignment(Qt.AlignCenter)
            it.setData(BADGE_ROLE, colours[k])

    def fill(self, rows: list[list], payloads: list | None = None) -> None:
        # v0.5.1: with "resize to contents" columns, Qt re-measured the whole table after every single
        # cell was added (hundreds of thousands of measurements for a big table - the app looked hung).
        # Columns are now frozen while filling and measured once at the end.
        h = self.horizontalHeader()
        modes = [h.sectionResizeMode(c) for c in range(self.columnCount())]
        self.setUpdatesEnabled(False)
        h.blockSignals(True)
        try:
            for c in range(self.columnCount()):
                h.setSectionResizeMode(c, QHeaderView.Interactive)
            self.setSortingEnabled(False)
            self.setRowCount(0)
            self.setRowCount(len(rows))
            for r, row in enumerate(rows):
                for c, v in enumerate(row):
                    text = "" if v is None else str(v)
                    it = QTableWidgetItem(text)
                    it.setToolTip(text[:500])
                    self._decorate(it, text)
                    self.setItem(r, c, it)
            self.payloads = payloads or []
        finally:
            for c, m in enumerate(modes):
                h.setSectionResizeMode(c, m)
            h.blockSignals(False)
            self.resizeRowsToContents()
            self.setUpdatesEnabled(True)

    empty_text = ""                 # v0.7.0: shown in the middle when the table has no rows

    def set_empty_text(self, text: str) -> None:
        self.empty_text = text
        self.viewport().update()

    def paintEvent(self, ev):
        super().paintEvent(ev)
        if self.rowCount() == 0 and self.empty_text:
            from PySide6.QtGui import QColor
            p = QPainter(self.viewport())
            p.setPen(QColor("#ffffff" if self.hc else "#8a93a5"))
            r = self.viewport().rect().adjusted(24, 24, -24, -24)
            p.drawText(r, int(Qt.AlignCenter | Qt.TextWordWrap), self.empty_text)
            p.end()

    def selected_payload(self):
        r = self.currentRow()
        if r < 0 or r >= len(self.payloads):
            return None
        return self.payloads[r]


# ----------------------------------------------------------------- slow work
def run_responsive(fn, *args, busy_text: str | None = None, parent=None, with_progress: bool = False):
    """Run a slow, self-contained job (reading a file - never database work) on a background thread
    while the window keeps redrawing. Returns the job's result or raises its error (v0.5.1).

    With busy_text, a small window-blocking "please wait" box is shown, so nothing else can be
    started meanwhile and the app cannot be closed half-way. With with_progress, the job gets a
    progress=callable(text) keyword whose latest text is shown in that box (v0.6.0).
    """
    status = [None]
    kwargs = {"progress": lambda text: status.__setitem__(0, text)} if with_progress else {}
    from concurrent.futures import ThreadPoolExecutor, wait
    from PySide6.QtCore import QEventLoop
    from PySide6.QtWidgets import QProgressDialog
    dlg = None
    if busy_text:
        dlg = QProgressDialog(busy_text, None, 0, 0, parent)
        dlg.setWindowTitle("Please wait")
        dlg.setWindowModality(Qt.ApplicationModal)
        dlg.setMinimumDuration(300)
    QApplication.setOverrideCursor(Qt.BusyCursor)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            fut = pool.submit(fn, *args, **kwargs)
            shown = None
            while not wait([fut], timeout=0.03).done:
                if dlg and status[0] and status[0] != shown:
                    shown = status[0]
                    dlg.setLabelText(f"{busy_text}\n{shown}")
                QApplication.processEvents(QEventLoop.AllEvents, 30)
            return fut.result()
    finally:
        QApplication.restoreOverrideCursor()
        if dlg:
            dlg.close()
            dlg.deleteLater()


def background_extractor(parent=None, busy: bool = False):
    """An extractor for repository.import_file that reads the file without freezing the window."""
    from app.core import repository

    def run(path):
        return run_responsive(repository.extract_text, path, parent=parent,
                              busy_text=f"Reading {Path(path).name}...\nLong books can take a minute." if busy else None)
    return run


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
