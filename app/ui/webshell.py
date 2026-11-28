"""The new screens (v0.8.0): a web view inside the app window, talking to Python through a QWebChannel bridge.

The web page (app/web) draws the sidebar, Today and Learn. Screens not rebuilt yet are the existing Qt pages,
shown over the content area to the right of the web sidebar, so the app stays complete during the move.
Nothing here touches the database directly: the bridge calls app.ui.web_api and the window's own methods.
"""
from __future__ import annotations

import json

from PySide6.QtCore import QObject, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QColor, QDesktopServices

from app.config import resource_path
from app.logging_setup import log_error

try:  # the web engine is optional: without it the classic screens are used
    from PySide6.QtWebChannel import QWebChannel
    from PySide6.QtWebEngineCore import QWebEnginePage
    from PySide6.QtWebEngineWidgets import QWebEngineView
    AVAILABLE = True
except Exception:  # noqa: BLE001
    AVAILABLE = False
    QWebEngineView = object  # type: ignore[assignment,misc]
    QWebEnginePage = object  # type: ignore[assignment,misc]

def usable() -> bool:
    """The new screens need the web engine, prepared before the QApplication was made (app.main does that).
    STAGE9_CLASSIC_UI=1 forces the classic screens (the unit tests use it)."""
    import os
    from PySide6.QtCore import QCoreApplication
    if not AVAILABLE or os.environ.get("STAGE9_CLASSIC_UI") == "1":
        return False
    return QCoreApplication.testAttribute(Qt.AA_ShareOpenGLContexts)


SIDEBAR_WIDTH = 224                     # must match #side in app/web/styles.css
BG = {"dark": "#0B1020", "light": "#F5F6FA", "hc": "#000000"}


class Bridge(QObject):
    """One entry point: call(method, json_args) -> json {ok, data | error}. Events go the other way."""
    event = Signal(str, str)

    def __init__(self, window):
        super().__init__()
        self.window = window

    @Slot(str, str, result=str)
    def call(self, method: str, args: str) -> str:
        fn = getattr(self, "api_" + method, None)
        if fn is None:
            return json.dumps({"ok": False, "error": f"Unknown action {method}"})
        try:
            data = fn(**(json.loads(args or "{}") or {}))
            return json.dumps({"ok": True, "data": data}, default=str)
        except Exception as exc:  # noqa: BLE001 - a screen must never take the app down
            ref = log_error(f"Screen action {method} failed", exc)
            return json.dumps({"ok": False, "error": f"Something went wrong ({ref}). Details are in the log."})

    def send(self, name: str, payload=None) -> None:
        self.event.emit(name, json.dumps(payload, default=str) if payload is not None else "")

    # ---------------------------------------------------------------- data
    @property
    def ctx(self):
        return self.window.ctx

    def api_shell(self):
        from app.ui import web_api
        w = self.window
        upd = w.pending_update.version if getattr(w, "pending_update", None) else None
        cnt = w.pending_content.version if getattr(w, "pending_content", None) else None
        return web_api.shell(self.ctx, upd, cnt)

    def api_today(self):
        from app.ui import web_api
        return web_api.today(self.ctx)

    def api_learn(self, subject=None):
        from app.ui import web_api
        return web_api.learn(self.ctx, subject)

    def api_objective(self, lo_id):
        from app.ui import web_api
        return web_api.objective(self.ctx, int(lo_id))

    def api_ready(self):
        self.window.web_ready = True
        return True

    # ------------------------------------------------------------- actions
    def api_show_web(self, screen="today"):
        self.window.show_web(screen, notify_web=False)
        return True

    def api_open_legacy(self, page, card=None):
        self.window.open_legacy(page, card)
        return True

    def api_start(self, subject, lo_id, session_type=None):
        self.window.start_session(subject, int(lo_id), session_type)
        return True

    def api_resume(self, session_id):
        self.window.show_page("session", {"resume": int(session_id)})
        return True

    def api_end_later(self, session_id):
        from app.core import sessions
        sessions.end_without_report(self.ctx.db, int(session_id))
        self.ctx.notify()
        return True

    def api_abandon(self, session_id):
        from app.core import sessions
        sessions.abandon_session(self.ctx.db, int(session_id))
        self.ctx.notify()
        return True

    def api_set_theme(self, theme):
        self.window.set_ui_theme("light" if theme == "light" else "dark")
        return True

    def api_set_data(self, demo):
        self.window._switch_data(bool(demo))
        return True

    def api_set_role(self, role):
        self.window._switch_role(role)
        return True

    def api_open_update(self):
        self.window._open_update()
        return True

    def api_open_content(self):
        self.window._open_content()
        return True


class _Page(QWebEnginePage):  # type: ignore[misc]
    """Links to websites open in the browser; the app's own pages stay inside. Script errors go to the log."""
    errors: list

    def javaScriptConsoleMessage(self, level, message, line, source):  # noqa: N802 - Qt name
        if level == QWebEnginePage.JavaScriptConsoleMessageLevel.ErrorMessageLevel:
            if not hasattr(self, "errors"):
                self.errors = []
            self.errors.append(f"{message} (line {line})")
            from app.logging_setup import get_logger
            get_logger().warning("Screen script error: %s (%s:%s)", message, source.rsplit("/", 1)[-1], line)

    def acceptNavigationRequest(self, url, nav_type, is_main_frame):  # noqa: N802 - Qt name
        if url.scheme() in ("http", "https", "mailto"):
            QDesktopServices.openUrl(url)
            return False
        return super().acceptNavigationRequest(url, nav_type, is_main_frame)


class WebShell(QWebEngineView):  # type: ignore[misc]
    def __init__(self, window, theme: str = "dark"):
        super().__init__()
        self.bridge = Bridge(window)
        page = _Page(self)
        page.setBackgroundColor(QColor(BG.get(theme, BG["dark"])))
        self.setPage(page)
        self.channel = QWebChannel(page)
        self.channel.registerObject("bridge", self.bridge)
        page.setWebChannel(self.channel)
        self.setContextMenuPolicy(Qt.NoContextMenu)
        self.load(QUrl.fromLocalFile(str(resource_path("web/index.html"))))

    def set_background(self, theme: str) -> None:
        self.page().setBackgroundColor(QColor(BG.get(theme, BG["dark"])))
