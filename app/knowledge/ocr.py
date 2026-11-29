"""Windows' built-in text recognition (Windows.Media.Ocr) for pages that have no text layer.

Nothing is installed for this: it is part of Windows 10 and 11 and uses the recognition languages
Windows already has. On other systems, or when Windows has no recognition language, status() says
why and the pipeline leaves those pages waiting.

All calls must come from the same background thread (the knowledge runner's): the engine is created
on first use in that thread, which also puts the thread in the multi-threaded COM apartment that
WinRT needs. The Qt main thread is never used for recognition.
"""
from __future__ import annotations

import sys
import threading

_lock = threading.Lock()
_engine = None
_status: str | None = None          # None = not tried yet; "available" or the reason it is not


def _start() -> None:
    global _engine, _status
    if _status is not None:
        return
    if sys.platform != "win32":
        _status = "Text recognition uses Windows and is not available on this system."
        return
    try:
        from winrt.windows.media.ocr import OcrEngine
        engine = OcrEngine.try_create_from_user_profile_languages()
        if engine is None:
            from winrt.windows.globalization import Language
            for tag in ("en-GB", "en-US", "en"):
                try:
                    engine = OcrEngine.try_create_from_language(Language(tag))
                except Exception:  # noqa: BLE001
                    engine = None
                if engine is not None:
                    break
        if engine is None:
            _status = ("Windows has no text-recognition language installed. Add one in Windows Settings > "
                       "Time & language > Language & region (for example English, with its optional features).")
            return
        _engine = engine
        _status = "available"
    except Exception as exc:  # noqa: BLE001 - any failure just means "not available here"
        _status = f"Windows text recognition could not start ({type(exc).__name__}: {exc})."


def status() -> str:
    """'available', or one sentence saying why text recognition cannot be used."""
    with _lock:
        _start()
        return _status or "unknown"


def available() -> bool:
    return status() == "available"


def max_side() -> int:
    """Largest image side the engine accepts (falls back to a safe value)."""
    try:
        from winrt.windows.media.ocr import OcrEngine
        return int(OcrEngine.max_image_dimension) or 2400
    except Exception:  # noqa: BLE001
        return 2400


def _bitmap(image):
    """SoftwareBitmap from a QImage."""
    from PySide6.QtGui import QImage
    from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
    img = image.convertToFormat(QImage.Format_RGBA8888)
    data = bytes(img.constBits())[: img.sizeInBytes()]
    try:
        return SoftwareBitmap.create_copy_from_buffer(data, BitmapPixelFormat.RGBA8, img.width(), img.height())
    except TypeError:
        from winrt.windows.storage.streams import DataWriter
        w = DataWriter()
        w.write_bytes(data)
        return SoftwareBitmap.create_copy_from_buffer(w.detach_buffer(), BitmapPixelFormat.RGBA8,
                                                      img.width(), img.height())


def recognise(image) -> str:
    """Text found in a QImage, line by line. Raises RuntimeError when recognition is unavailable."""
    with _lock:
        _start()
        if _engine is None:
            raise RuntimeError(_status or "Text recognition is not available.")
        bmp = _bitmap(image)
        result = _engine.recognize_async(bmp).get()
        lines = [ln.text for ln in result.lines] if result is not None else []
        return "\n".join(t for t in lines if t and t.strip())


def self_check() -> str:
    """Used by the build check of the packaged app: draws text into a PDF page with no text layer,
    renders it back and reads it. Returns 'ok: ...' (including 'ok: unavailable - <reason>') or 'fail: ...'."""
    import tempfile
    from pathlib import Path
    try:
        path = Path(tempfile.mkdtemp(prefix="stage9-ocr-")) / "scan.pdf"
        make_scanned_pdf(path, ["STAGE NINE TEXT CHECK 2026"])
        from app.knowledge.pages import PdfRenderer
        r = PdfRenderer(path)
        if not r.ok:
            return "fail: the PDF reader could not open a test page"
        img = r.render(0)
        r.close()
        if img is None:
            return "fail: the PDF reader could not draw a test page"
    except Exception as exc:  # noqa: BLE001
        return f"fail: page drawing ({type(exc).__name__}: {exc})"
    st = status()
    if st != "available":
        if "could not start" in st:
            return f"fail: {st}"
        return f"ok: unavailable - {st}"
    try:
        text = recognise(img)
    except Exception as exc:  # noqa: BLE001
        return f"fail: recognition ({type(exc).__name__}: {exc})"
    return f"ok: read '{' '.join(text.split())[:60]}'"


def make_scanned_pdf(path, lines_per_page: list[str]) -> None:
    """A PDF whose pages are pictures of text (no text layer), like a scanned paper. Used by checks and tests."""
    from PySide6.QtCore import QRect, Qt
    from PySide6.QtGui import QFont, QImage, QPageSize, QPainter, QPdfWriter
    w = QPdfWriter(str(path))
    w.setPageSize(QPageSize(QPageSize.A4))
    w.setResolution(150)
    painter = QPainter(w)
    for i, words in enumerate(lines_per_page):
        if i:
            w.newPage()
        img = QImage(1200, 400, QImage.Format_RGB32)
        img.fill(Qt.white)
        ip = QPainter(img)
        f = QFont("Arial")
        f.setPixelSize(64)
        ip.setFont(f)
        ip.setPen(Qt.black)
        ip.drawText(QRect(20, 20, 1160, 360), Qt.AlignLeft | Qt.TextWordWrap, words)
        ip.end()
        painter.drawImage(QRect(60, 60, 1200, 400), img)
    painter.end()
