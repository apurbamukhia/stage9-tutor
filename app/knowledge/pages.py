"""Page text and page images. No database work here, so everything can run on a background thread."""
from __future__ import annotations

from pathlib import Path

MIN_TEXT_CHARS = 40          # a page with less readable text than this is treated as having none
RENDER_DPI = 200
RENDER_MAX_SIDE = 2400       # Windows text recognition rejects very large images


def has_text(text: str | None) -> bool:
    return len((text or "").strip()) >= MIN_TEXT_CHARS


def pdf_page_count(path: Path) -> int | None:
    """Number of pages, or None when the file cannot be opened."""
    doc = _open(path)
    if doc is None:
        return None
    try:
        return doc.pageCount()
    finally:
        doc.close()


def _open(path: Path):
    try:
        from PySide6.QtPdf import QPdfDocument
    except ImportError:
        return None
    doc = QPdfDocument(None)
    err = doc.load(str(path))
    if err != QPdfDocument.Error.None_ or doc.pageCount() <= 0:
        doc.close()
        return None
    return doc


class PdfRenderer:
    """Renders pages of one PDF as images. Open once, render many pages, then close()."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.doc = _open(self.path)

    @property
    def ok(self) -> bool:
        return self.doc is not None

    @property
    def page_count(self) -> int:
        return self.doc.pageCount() if self.doc is not None else 0

    def render(self, page_index: int, dpi: int = RENDER_DPI, max_side: int = RENDER_MAX_SIDE):
        """QImage of one page (0-based index), or None."""
        if self.doc is None or not 0 <= page_index < self.doc.pageCount():
            return None
        from PySide6.QtCore import QSize
        from PySide6.QtGui import QImage
        pts = self.doc.pagePointSize(page_index)
        w, h = pts.width() * dpi / 72.0, pts.height() * dpi / 72.0
        if w <= 0 or h <= 0:
            return None
        scale = min(1.0, max_side / max(w, h))
        size = QSize(max(1, int(w * scale)), max(1, int(h * scale)))
        img = self.doc.render(page_index, size)
        if img.isNull():
            return None
        # Scanned pages are often transparent where nothing is printed: put them on white paper.
        out = QImage(img.size(), QImage.Format_RGBA8888)
        out.fill(0xFFFFFFFF)
        from PySide6.QtGui import QPainter
        p = QPainter(out)
        p.drawImage(0, 0, img)
        p.end()
        return out

    def close(self) -> None:
        if self.doc is not None:
            self.doc.close()
            self.doc = None
