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
STUDIO_HEADER = 88                      # v0.16.3: --head + --pipe in app/web/studio.css
BG = {"dark": "#0B1020", "light": "#F5F6FA", "hc": "#000000"}


class Notice(Exception):
    """Raised by a bridge action to tell the person something (shown as a toast), not logged as an error."""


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
        import time
        started = time.perf_counter()
        try:
            data = fn(**(json.loads(args or "{}") or {}))
            took = time.perf_counter() - started
            if took > 1.0:   # v0.16.4: slow screen actions go to the log, so a slow computer can be traced
                from app.logging_setup import get_logger
                get_logger().warning("Slow screen action: %s took %.1f s", method, took)
            return json.dumps({"ok": True, "data": data}, default=str)
        except Notice as exc:                    # a message for the person, not a fault
            return json.dumps({"ok": False, "error": str(exc)})
        except Exception as exc:  # noqa: BLE001 - a screen must never take the app down
            from app.core.repository import RepositoryError
            if isinstance(exc, RepositoryError):
                return json.dumps({"ok": False, "error": str(exc)})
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

    # ------------------------------------------------- v0.16.3: Kagay Jr Studio command center (studio.html)
    def api_studio_link(self, key, code=None):
        from app.ui import studio_api
        return studio_api.link_view(self.ctx, key, code)

    def api_studio_page(self, key, page):
        from app.ui import studio_api
        return studio_api.page_image(self.ctx, key, page)

    def api_studio_home(self):
        self.window.studio_home()
        return True

    def api_studio_cockpit(self):
        from app.ui import studio_api
        return studio_api.cockpit(self.ctx)

    def api_studio_triage(self):
        from app.ui import studio_api
        return studio_api.triage(self.ctx)

    def api_studio_detail(self, id):  # noqa: A002 - name used by the page
        from app.ui import studio_api
        return studio_api.triage_detail(self.ctx, id)

    def api_studio_decide(self, id, action, note=""):  # noqa: A002
        from app.ui import studio_api
        out = studio_api.triage_decide(self.ctx, id, action, note)
        self.ctx.notify("repository")
        return out

    def api_studio_correct(self, id, note=""):  # noqa: A002
        """Correct opens the same dialogs as the classic Verification page; a reason is required."""
        from PySide6.QtWidgets import QInputDialog
        from app.core import repository
        from app.ui.pages_review import ItemEditDialog, MappingEditDialog
        typ, _, rest = id.partition(":")
        kind, _, sid = rest.partition(":")
        if typ != "v" or kind not in ("item", "mapping"):
            return {"done": False}
        reason = (note or "").strip()
        if not reason:
            reason, ok = QInputDialog.getText(self.window, "Reason for the correction", "Why is this being corrected?")
            reason = (reason or "").strip()
            if not ok or not reason:
                return {"done": False}
        who = self.ctx.settings.get("display_name") or "Studio"
        if kind == "item":
            d = ItemEditDialog(self.window, repository.get_item(self.ctx.db, item_id=int(sid)))
            if not d.exec():
                return {"done": False}
            repository.review_item(self.ctx.db, int(sid), "correct", who, reason, d.value())
        else:
            d = MappingEditDialog(self.window, self.ctx)
            if not d.exec():
                return {"done": False}
            code, bloom = d.value()
            repository.review_mapping(self.ctx.db, int(sid), "correct", who, reason, code, bloom)
        self.ctx.notify("repository")
        return {"done": True}

    def api_studio_same(self, id):  # noqa: A002
        """Same document: the Duplicates page's own flow (confirmation, backup, keeps the processed copy)."""
        from app.ui import studio_api
        pair = studio_api._find_pair(self.ctx.db, id.partition(":")[2])
        if pair is None:
            return {"done": True}
        if pair.to_delete() is None:                 # both processed: decide on the Duplicates page
            self.window.open_legacy("duplicates")
            return {"done": False}
        self.window.pages["duplicates"].same(pair)
        return {"done": studio_api._find_pair(self.ctx.db, pair.key) is None}

    def api_studio_files(self, subject="", query=""):
        from app.ui import studio_api
        return studio_api.vault_files(self.ctx, subject or None, query)

    def api_studio_items(self, subject="", query=""):
        from app.ui import studio_api
        return studio_api.vault_items(self.ctx, subject or None, query)

    def api_studio_search(self, subject="", query=""):
        from app.ui import studio_api
        return studio_api.vault_search(self.ctx, subject or None, query)

    def api_studio_inspector(self, source_id):
        from app.ui import studio_api
        return studio_api.inspector(self.ctx, int(source_id))

    def api_studio_curriculum(self, subject=""):
        from app.ui import studio_api
        return studio_api.curriculum_matrix(self.ctx, subject or None)

    def api_studio_point(self, code):
        from app.ui import studio_api
        return studio_api.point(self.ctx, code)

    def api_studio_open_original(self, source_id=None, source_key=None):
        from app.core import duplicates
        from app.ui.duplicates_ui import open_original
        doc = next((d for d in duplicates.documents(self.ctx.db)
                    if (source_id is not None and d.source_id == int(source_id)) or (source_key and d.source_key == source_key)),
                   None)
        if doc is None or not open_original(self.ctx.paths, doc, self.ctx.db, self.ctx.settings):
            raise Notice("The original file isn't on this computer. Use Documents > Find missing files.")
        return {"done": True}

    def api_studio_run_ai(self, source_id=None):
        """The AI step goes through the copy-paste window, as before (Jane has no AI key)."""
        from app.core import repository
        page = self.window.pages["repository"]
        if source_id is None:
            page._next_ai()
            return {"done": True}
        row = next((r for r in repository.list_sources(self.ctx.db, None, None, None, None, None)
                    if r["source_id"] == int(source_id)), None)
        if row:
            page.open_ai(row)
        return {"done": True}

    def api_studio_read_text(self, source_id=None):
        k = getattr(self.ctx, "knowledge", None)
        ok, why = k.allowed() if k else (False, "Text reading isn't available here.")
        if not ok:
            raise Notice(why)
        k.start(manual=True)
        return {"done": True}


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
    def __init__(self, window, theme: str = "dark", page_file: str = "index.html"):
        super().__init__()
        self.bridge = Bridge(window)
        page = _Page(self)
        page.setBackgroundColor(QColor(BG.get(theme, BG["dark"])))
        self.setPage(page)
        self.channel = QWebChannel(page)
        self.channel.registerObject("bridge", self.bridge)
        page.setWebChannel(self.channel)
        self.setContextMenuPolicy(Qt.NoContextMenu)
        self.load(QUrl.fromLocalFile(str(resource_path(f"web/{page_file}"))))

    def set_background(self, theme: str) -> None:
        self.page().setBackgroundColor(QColor(BG.get(theme, BG["dark"])))
