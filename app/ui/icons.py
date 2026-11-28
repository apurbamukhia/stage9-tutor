"""Line icons drawn for this app (v0.7.0). 24x24 strokes, coloured at paint time, rendered with QtSvg
(no image-format plugin needed in the packaged app)."""
from __future__ import annotations

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap

_P = {
    "home": '<path d="M4 11.5 12 5l8 6.5"/><path d="M6.5 10v9h11v-9"/><path d="M10 19v-5h4v5"/>',
    "learn": '<path d="M4 6.5c2.6-1.2 5.3-1.2 8 0v12c-2.7-1.2-5.4-1.2-8 0z"/><path d="M12 6.5c2.7-1.2 5.4-1.2 8 0v12'
             'c-2.6-1.2-5.3-1.2-8 0"/>',
    "progress": '<path d="M5 19V5"/><path d="M5 19h14"/><path d="M9 16v-4"/><path d="M13 16V9"/><path d="M17 16v-6"/>',
    "review": '<rect x="5" y="4.5" width="14" height="15" rx="2.5"/><path d="M9 12.2l2.2 2.2L15.5 10"/>',
    "library": '<rect x="4.5" y="5" width="4" height="14" rx="1"/><rect x="10" y="5" width="4" height="14" rx="1"/>'
               '<path d="M15.2 6.1l3.4-.9 2.9 13.2-3.4.9z"/>',
    "settings": '<circle cx="12" cy="12" r="3"/><path d="M12 3.5v2.2M12 18.3v2.2M3.5 12h2.2M18.3 12h2.2M6 6l1.6 1.6'
                'M16.4 16.4 18 18M6 18l1.6-1.6M16.4 7.6 18 6"/>',
    "data": '<ellipse cx="12" cy="6.5" rx="6.5" ry="2.5"/><path d="M5.5 6.5v11c0 1.4 2.9 2.5 6.5 2.5s6.5-1.1 6.5-2.5v-11"/>'
            '<path d="M5.5 12c0 1.4 2.9 2.5 6.5 2.5s6.5-1.1 6.5-2.5"/>',
    "export": '<path d="M12 4v11"/><path d="M8 8l4-4 4 4"/><path d="M5 14v5h14v-5"/>',
    "play": '<path d="M8 5.5v13l10-6.5z"/>',
    "check": '<path d="M5.5 12.5l4 4 9-9"/>',
    "inbox": '<path d="M4 13l2.5-7.5h11L20 13v5.5H4z"/><path d="M4 13h4.5l1.2 2h4.6l1.2-2H20"/>',
    "calendar": '<rect x="4.5" y="6" width="15" height="13.5" rx="2"/><path d="M4.5 10h15M9 4v4M15 4v4"/>',
    "spark": '<path d="M12 4l1.8 5.2L19 11l-5.2 1.8L12 18l-1.8-5.2L5 11l5.2-1.8z"/>',
}


def svg(name: str, colour: str, width: float = 1.8) -> str:
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="' + colour +
            f'" stroke-width="{width}" stroke-linecap="round" stroke-linejoin="round">' + _P[name] + "</svg>")


def pixmap(name: str, colour: str, size: int = 20, ratio: float = 2.0) -> QPixmap:
    from PySide6.QtSvg import QSvgRenderer
    pm = QPixmap(int(size * ratio), int(size * ratio))
    pm.fill(Qt.transparent)
    r = QSvgRenderer(QByteArray(svg(name, colour).encode()))
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    r.render(p, QRectF(0, 0, pm.width(), pm.height()))
    p.end()
    pm.setDevicePixelRatio(ratio)
    return pm


def icon(name: str, colour: str, active: str | None = None, size: int = 20) -> QIcon:
    ic = QIcon(pixmap(name, colour, size))
    if active:
        on = pixmap(name, active, size)
        ic.addPixmap(on, QIcon.Normal, QIcon.On)
        ic.addPixmap(on, QIcon.Active, QIcon.Off)
    return ic
