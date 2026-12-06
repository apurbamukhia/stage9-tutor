"""v0.9.2: the start-up splash. Shown as soon as the settings are read, it covers everything that happens
while the app opens (data checks, the window being built, the new screens loading), so nothing flashes on
screen. It uses the "Night study" design: the yellow 9 badge, the serif title and the app's colours, in
dark or light to match the chosen theme."""
from __future__ import annotations

import time

from PySide6.QtCore import QPropertyAnimation, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontDatabase, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

DARK = {"card": "#11182A", "border": "#1F2840", "text": "#E9EDF5", "muted": "#95A0B8", "badge": "#FFD95A",
        "ink": "#1A1500", "track": "#1F2840", "bar": "#FFD95A"}
LIGHT = {"card": "#FFFFFF", "border": "#E3E6EC", "text": "#141A2B", "muted": "#5D6678", "badge": "#FFD24A",
         "ink": "#8A6100", "track": "#EEF1F8", "bar": "#3B5BDB"}

_serif: str | None = None


def _serif_family() -> str:
    """The app's display serif if Qt can load it here, else a close system serif."""
    global _serif
    if _serif is None:
        _serif = "Georgia"
        try:
            from app.config import resource_path
            fid = QFontDatabase.addApplicationFont(str(resource_path("web/fonts/instrument-serif-latin-400-normal.woff2")))
            fams = QFontDatabase.applicationFontFamilies(fid) if fid >= 0 else []
            if fams:
                _serif = fams[0]
        except Exception:  # noqa: BLE001 - a font is never worth failing over
            pass
    return _serif


class Splash(QWidget):
    W, H = 460, 270

    def __init__(self, dark: bool = True, version: str = ""):
        super().__init__(None, Qt.SplashScreen | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.c = DARK if dark else LIGHT
        self.version = version
        self.status = "Starting..."
        from app.config import APP_NAME
        self.title = APP_NAME
        self.subtitle = "Library and publishing" if APP_NAME.endswith("Studio") else "Checkpoint preparation"
        self.setFixedSize(self.W, self.H)
        self._t0 = time.monotonic()
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self.update)
        self._timer.start()
        self._closing = False
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            g = screen.availableGeometry()
            self.move(g.center().x() - self.W // 2, g.center().y() - self.H // 2)

    def set_status(self, text: str) -> None:
        self.status = text
        self.update()
        QGuiApplication.processEvents()

    def finish(self) -> None:
        """Fade out and close."""
        if self._closing:
            return
        self._closing = True
        self._anim = QPropertyAnimation(self, b"windowOpacity", self)
        self._anim.setDuration(220)
        self._anim.setStartValue(self.windowOpacity())
        self._anim.setEndValue(0.0)
        self._anim.finished.connect(self.close)
        self._anim.start()

    def paintEvent(self, _event):
        c = self.c
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        card = QRectF(6, 6, self.W - 12, self.H - 12)
        path = QPainterPath()
        path.addRoundedRect(card, 18, 18)
        p.fillPath(path, QColor(c["card"]))
        p.setPen(QPen(QColor(c["border"]), 1))
        p.drawPath(path)

        # the 9 badge
        badge = QRectF(card.left() + 36, card.top() + 44, 56, 56)
        bp = QPainterPath()
        bp.addRoundedRect(badge, 14, 14)
        p.fillPath(bp, QColor(c["badge"]))
        f = QFont()
        f.setPixelSize(30)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor(c["ink"]))
        p.drawText(badge, Qt.AlignCenter, "C")

        # title and subtitle
        f = QFont(_serif_family())
        f.setPixelSize(34)
        p.setFont(f)
        p.setPen(QColor(c["text"]))
        x = badge.right() + 20
        p.drawText(QRectF(x, badge.top() - 4, card.right() - x - 24, 40), Qt.AlignLeft | Qt.AlignVCenter,
                   self.title)
        f = QFont()
        f.setPixelSize(14)
        p.setFont(f)
        p.setPen(QColor(c["muted"]))
        p.drawText(QRectF(x, badge.top() + 34, card.right() - x - 24, 22), Qt.AlignLeft | Qt.AlignVCenter,
                   self.subtitle)

        # status line and an indeterminate bar
        p.setPen(QColor(c["muted"]))
        f.setPixelSize(13)
        p.setFont(f)
        p.drawText(QRectF(card.left() + 36, card.bottom() - 82, card.width() - 72, 22), Qt.AlignLeft | Qt.AlignVCenter,
                   self.status)
        track = QRectF(card.left() + 36, card.bottom() - 52, card.width() - 72, 4)
        tp = QPainterPath()
        tp.addRoundedRect(track, 2, 2)
        p.fillPath(tp, QColor(c["track"]))
        seg = track.width() * 0.28
        phase = ((time.monotonic() - self._t0) * 0.6) % 1.0
        sx = track.left() - seg + (track.width() + seg) * phase
        bar = QRectF(max(track.left(), sx), track.top(), min(sx + seg, track.right()) - max(track.left(), sx), 4)
        if bar.width() > 0:
            bpth = QPainterPath()
            bpth.addRoundedRect(bar, 2, 2)
            p.fillPath(bpth, QColor(c["bar"]))
        if self.version:
            f.setPixelSize(11)
            p.setFont(f)
            p.drawText(QRectF(card.left() + 36, card.bottom() - 36, card.width() - 72, 18), Qt.AlignRight | Qt.AlignVCenter,
                       f"Version {self.version}")
        p.end()
