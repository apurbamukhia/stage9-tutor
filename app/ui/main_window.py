"""Main window: sidebar navigation (Learn / Progress / Review / Settings - Decision 16B).

v0.3.0: the 13 pages are grouped under 6 sidebar entries; related pages are tabs
inside a group. Every page keeps its key, so links between pages still work."""
from __future__ import annotations

import faulthandler
import time

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QApplication, QButtonGroup, QHBoxLayout, QLabel, QMainWindow, QMenu, QMessageBox,
                               QPushButton,
                               QStackedWidget, QTabBar, QVBoxLayout, QWidget)

from app.config import APP_NAME, APP_VERSION
from app.core import backup, curriculum, demo, repository, scoring, sessions
from app.db.connection import Database, now_iso
from app.logging_setup import get_logger
from app.ui import theme
from app.ui.pages_learn import HomePage, ObjectivesPage, SessionPage
from app.ui.pages_progress import HistoryPage, ParentPage, ProgressPage
from app.ui.pages_review import (CurriculumPage, ErrorLogPage, EvidenceReviewPage, RepositoryPage, ReportIssuesPage,
                                 VerificationPage)
from app.ui.pages_settings import SettingsPage
from app.ui.widgets import AppContext, NavButton, show_error

# Sidebar groups: (group key, sidebar label, [(page key, tab label), ...]). One page = no tabs.
GROUPS = [
    ("home", "Home", [("home", "Home")]),
    ("learn", "Learn", [("session", "Session"), ("objectives", "Objectives")]),
    ("progress", "Progress", [("progress", "Progress report"), ("history", "Session history"),
                              ("parent", "Parent / teacher")]),
    ("review", "Review", [("evidence", "Evidence"), ("issues", "Report issues")]),
    # v0.16.1: checking content (Verification, All items) lives with the content, in Library; Overview first
    ("library", "Library", [("overview", "Overview"), ("repository", "Repository"), ("verification", "Verification"),
                            ("allitems", "All items"), ("duplicates", "Duplicates"), ("knowledge", "Knowledge"),
                            ("curriculum", "Curriculum"), ("errorlog", "Improvement log")]),
    ("settings", "Settings", [("settings", "Settings")]),
]
PAGE_GROUP = {page: g for g, _, pages in GROUPS for page, _ in pages}
# v0.16.1: Kagay Jr Studio is for content only - no learning screens
LEARNER_GROUPS = ("home", "learn", "progress", "review")


class GroupPage(QWidget):
    """Tabs across the top, the existing pages underneath."""

    def __init__(self, window, key: str, tabs: list[tuple[str, str]], pages: dict):
        super().__init__()
        self.window_ = window
        self.keys = [k for k, _ in tabs]
        self.base_labels = dict(tabs)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.tabs = QTabBar()
        self.tabs.setObjectName("GroupTabs")
        self.tabs.setExpanding(False)
        self.tabs.setDrawBase(False)
        for _, label in tabs:
            self.tabs.addTab(label)
        if len(tabs) <= 1:      # v0.9.3: hide only - see Page; showing it here flashed a window at start-up
            self.tabs.hide()
        bar = QWidget()
        bar.setObjectName("GroupTabBar")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(32, 8, 32, 0)
        bl.addWidget(self.tabs)
        bl.addStretch(1)
        if len(tabs) <= 1:
            bar.hide()
        lay.addWidget(bar)
        self.stack = QStackedWidget()
        for k in self.keys:
            self.stack.addWidget(pages[k])
        lay.addWidget(self.stack, 1)
        self._switching = False
        self.tabs.currentChanged.connect(self._tab_clicked)

    def _tab_clicked(self, i: int):
        if not self._switching and 0 <= i < len(self.keys):
            self.window_.show_page(self.keys[i])

    def set_tab_visible(self, page_key: str, visible: bool) -> None:
        """v0.9.3: hide tabs that do not apply in this computer's mode."""
        if page_key in self.keys:
            self.tabs.setTabVisible(self.keys.index(page_key), visible)

    def tab_visible(self, page_key: str) -> bool:
        return page_key in self.keys and self.tabs.isTabVisible(self.keys.index(page_key))

    def select(self, page_key: str):
        i = self.keys.index(page_key)
        self._switching = True
        self.tabs.setCurrentIndex(i)
        self._switching = False
        self.stack.setCurrentIndex(i)

    def set_count(self, page_key: str, n: int):
        i = self.keys.index(page_key)
        base = self.base_labels[page_key]
        self.tabs.setTabText(i, f"{base} ({n})" if n else base)


class _WebCentral(QWidget):
    """The web view fills the window; a classic page, when shown, covers the area right of the web sidebar."""

    def __init__(self, web, legacy, sidebar: int, parent=None, top: int = 0):
        # v0.9.3: created inside the main window. Without a parent, showing the web view here made this holder
        # appear for a moment as a separate, empty "Kagay Jr" window during start-up.
        # v0.16.3: top = height of the Studio command center's header; classic pages open below it.
        super().__init__(parent)
        self.web, self.legacy, self.sidebar, self.zoom, self.top = web, legacy, sidebar, 1.0, top
        web.setParent(self)
        legacy.setParent(self)

    def relayout(self):
        r = self.rect()
        self.web.setGeometry(r)
        x = int(round(self.sidebar * self.zoom))
        y = int(round(self.top * self.zoom))
        self.legacy.setGeometry(x, y, max(0, r.width() - x), max(0, r.height() - y))

    def resizeEvent(self, ev):  # noqa: N802 - Qt name
        super().resizeEvent(ev)
        self.relayout()


def apply_theme(app: QApplication, settings, dark: bool | None = None) -> None:
    """dark: the new screens' dark theme for the classic pages shown beside them (None = keep the last choice)."""
    if dark is None:
        dark = getattr(app, "_s9_dark", False)
    app._s9_dark = dark
    pt = int(settings.get("font_size", 11))
    f = QFont()
    f.setFamilies(["Segoe UI Variable Text", "Segoe UI", "Inter", "Noto Sans", "sans-serif"])
    f.setPointSize(pt)
    app.setFont(f)
    app.setStyleSheet(theme.stylesheet(pt, bool(settings.get("high_contrast")), dark=dark))
    from app.ui.widgets import Table
    Table.hc = bool(settings.get("high_contrast"))


class MainWindow(QMainWindow):
    def __init__(self, ctx: AppContext):
        super().__init__()
        self.ctx = ctx
        self.setWindowTitle(APP_NAME)
        self.resize(1360, 880)
        self.setMinimumSize(1000, 680)
        central = QWidget()
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.setCentralWidget(central)

        side = QWidget()
        side.setObjectName("Sidebar")
        side.setFixedWidth(236)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(0, 0, 0, 10)
        sl.setSpacing(0)
        brand = QWidget()
        bl = QHBoxLayout(brand)
        bl.setContentsMargins(20, 20, 16, 18)
        bl.setSpacing(10)
        mark = QLabel("K")
        mark.setFixedSize(32, 32)
        mark.setAlignment(Qt.AlignCenter)
        pal = theme.palette(bool(ctx.settings.get("high_contrast")))
        mark.setStyleSheet(f"background:{pal['highlight']}; color:{pal['highlight_text']}; border-radius:9px; "
                           "font-weight:700; font-size:13pt;")
        bl.addWidget(mark)
        names = QVBoxLayout()
        names.setSpacing(0)
        b = QLabel(APP_NAME)
        b.setObjectName("Brand")
        names.addWidget(b)
        s = QLabel("Library and publishing" if APP_NAME.endswith("Studio") else "Checkpoint preparation")
        s.setObjectName("BrandSub")
        names.addWidget(s)
        bl.addLayout(names, 1)
        sl.addWidget(brand)
        self.navs: dict[str, QPushButton] = {}
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        icons_ = {"home": "home", "learn": "learn", "progress": "progress", "review": "review", "library": "library",
                  "settings": "settings"}
        for gkey, text, _ in GROUPS:
            if gkey == "settings":
                sl.addStretch(1)
                self.mode_btn = QPushButton()
                self.mode_btn.setObjectName("ModeSwitch")
                self.mode_btn.setCursor(Qt.PointingHandCursor)
                self.mode_btn.setToolTip("Which data you are using, and how this computer shares content")
                self.mode_btn.setMinimumHeight(54)
                ml = QVBoxLayout(self.mode_btn)
                ml.setContentsMargins(14, 8, 30, 8)
                ml.setSpacing(1)
                self.mode_data = QLabel()
                self.mode_role = QLabel()
                for w_, st in ((self.mode_data, f"color:{pal['side_active_text']}; font-weight:600;"),
                               (self.mode_role, f"color:{pal['side_head']};")):
                    w_.setStyleSheet(st + " background:transparent; padding-left:6px;")
                    w_.setAttribute(Qt.WA_TransparentForMouseEvents)
                    ml.addWidget(w_)
                caret = QLabel("\u25be", self.mode_btn)
                caret.setStyleSheet(f"color:{pal['side_head']}; background:transparent;")
                caret.setAttribute(Qt.WA_TransparentForMouseEvents)
                caret.move(188, 18)
                self.mode_btn.clicked.connect(lambda: self.mode_menu.exec(
                    self.mode_btn.mapToGlobal(self.mode_btn.rect().topLeft()) - QPoint(0, self.mode_menu.sizeHint().height() + 4)))
                sl.addWidget(self.mode_btn)
            btn = NavButton(text, icons_[gkey], pal)
            btn.clicked.connect(lambda _=False, g=gkey: self.show_group(g))
            self.group.addButton(btn)
            self.navs[gkey] = btn
            sl.addWidget(btn)
        root.addWidget(side)

        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(0)
        self.demo_bar = QLabel("You are looking at demo data: invented practice records kept apart from your real ones. "
                               "Switch back in Settings > Data.")
        self.demo_bar.setObjectName("DemoBar")
        rl.addWidget(self.demo_bar)
        self.stack = QStackedWidget()
        rl.addWidget(self.stack, 1)
        root.addWidget(right, 1)

        # v0.9.0: documents are prepared for search in the background (Library > Knowledge)
        from app.ui.duplicates_ui import DuplicatesPage
        from app.ui.items_ui import AllItemsPage
        from app.ui.overview_ui import OverviewPage
        from app.ui.knowledge_ui import KnowledgePage, KnowledgeRunner
        ctx.knowledge = KnowledgeRunner(ctx, self)
        self.pages = {
            "home": HomePage(ctx), "objectives": ObjectivesPage(ctx), "session": SessionPage(ctx),
            "progress": ProgressPage(ctx), "history": HistoryPage(ctx), "parent": ParentPage(ctx),
            "evidence": EvidenceReviewPage(ctx), "issues": ReportIssuesPage(ctx), "verification": VerificationPage(ctx),
            "repository": RepositoryPage(ctx), "curriculum": CurriculumPage(ctx), "errorlog": ErrorLogPage(ctx),
            "knowledge": KnowledgePage(ctx), "settings": SettingsPage(ctx),
            "duplicates": DuplicatesPage(ctx),          # v0.15.0
            "allitems": AllItemsPage(ctx),              # v0.15.5
            "overview": OverviewPage(ctx),              # v0.16.1: Studio start screen
        }
        self.groups: dict[str, GroupPage] = {}
        self.group_last: dict[str, str] = {}
        for gkey, _, tabs in GROUPS:
            gp = GroupPage(self, gkey, tabs, self.pages)
            self.groups[gkey] = gp
            self.group_last[gkey] = tabs[0][0]
            self.stack.addWidget(gp)
        self.status_label = QLabel()
        self.statusBar().addPermanentWidget(self.status_label, 1)
        ctx.navigate.connect(self._navigate)
        ctx.changed.connect(self._changed)
        self.backup_timer = QTimer(self)
        self.backup_timer.setInterval(60 * 60 * 1000)
        self.backup_timer.timeout.connect(self.maybe_backup)
        self.backup_timer.start()
        from app.ui.update_dialog import UpdateController
        self.updates = UpdateController(self)
        self.pending_update = None
        self.update_btn = QPushButton("Update available")
        self.update_btn.setObjectName("Primary")
        self.update_btn.setVisible(False)
        self.update_btn.clicked.connect(self._open_update)
        self.statusBar().addPermanentWidget(self.update_btn)
        # v0.6.0: new content from the Studio (Student computers)
        self.content_btn = QPushButton("New content")
        self.content_btn.setObjectName("Primary")
        self.content_btn.setVisible(False)
        self.content_btn.clicked.connect(lambda: self._open_content())
        self.statusBar().addPermanentWidget(self.content_btn)
        self.content_timer = QTimer(self)
        self.content_timer.setInterval(3 * 60 * 60 * 1000)
        self.content_timer.timeout.connect(self.maybe_check_content)
        self.content_timer.start()
        self.pending_content = None
        QApplication.instance().applicationStateChanged.connect(self._app_state)
        self.current = "home"
        QTimer.singleShot(20000, lambda: self.ctx.knowledge.schedule(0))
        # v0.8.0: the new screens. Without the web engine (or with Settings > classic layout) the classic
        # sidebar and pages are used exactly as before.
        self.web = None
        self.web_ready = False
        self._side, self._right = side, right
        from app.ui import webshell
        if webshell.usable() and not ctx.settings.get("classic_ui"):
            try:
                self._setup_web()
            except Exception as exc:  # noqa: BLE001
                from app.logging_setup import log_error
                log_error("The new screens could not start; using the classic layout", exc)
                self.web = None
        self._update_chrome()
        self.show_page("home")

    # ----------------------------------------------------------- new screens (v0.8.0)
    WEB_GROUP = {"home": "today", "learn": "learn", "progress": "progress", "review": "review", "library": "library",
                 "settings": "settings"}

    def _setup_web(self):
        from app.ui.webshell import SIDEBAR_WIDTH, STUDIO_HEADER, WebShell
        theme = self.ui_theme()
        if self.studio_web:              # v0.16.3: Kagay Jr Studio's command center fills the window
            self.web = WebShell(self, "dark", "studio.html")
            theme = "dark"
        else:
            self.web = WebShell(self, theme)
        self._right.setObjectName("LegacyArea")
        self._right.setAttribute(Qt.WA_StyledBackground, True)
        holder = (_WebCentral(self.web, self._right, 0, parent=self, top=STUDIO_HEADER) if self.studio_web
                  else _WebCentral(self.web, self._right, SIDEBAR_WIDTH, parent=self))
        self._side.setParent(holder)
        self._side.hide()
        self.setCentralWidget(holder)
        self._right.hide()
        self.statusBar().hide()
        self._web_zoom()
        apply_theme(QApplication.instance(), self.ctx.settings, dark=(theme == "dark"))

    @property
    def studio_web(self) -> bool:
        """v0.16.3: Kagay Jr Studio shows the command center (app/web/studio.html) instead of the learner screens."""
        from app import edition
        return edition.is_studio()

    def studio_home(self):
        """Back to the command center from a classic page (the page asked for it)."""
        self._right.hide()
        self.current = "overview"

    def ui_theme(self) -> str:
        return "light" if self.ctx.settings.get("ui_theme") == "light" else "dark"

    def _web_zoom(self):
        z = max(0.8, min(1.6, int(self.ctx.settings.get("font_size", 11)) / 11))
        self.web.setZoomFactor(z)
        self.centralWidget().zoom = z
        self.centralWidget().relayout()

    def set_ui_theme(self, theme: str):
        self.ctx.settings.set("ui_theme", theme)
        apply_theme(QApplication.instance(), self.ctx.settings, dark=(theme == "dark" and self.web is not None))
        if self.web:
            self.web.set_background("hc" if self.ctx.settings.get("high_contrast") else theme)
            self.web.bridge.send("shell", self.web.bridge.api_shell())

    def show_web(self, screen: str = "today", notify_web: bool = True, **args):
        if not self.web:
            self.show_page("home" if screen == "today" else "session")
            return
        self._right.hide()
        self.current = "home" if screen == "today" else "objectives"
        if notify_web:
            self.web.bridge.send("go", {"screen": screen, "args": args})

    def open_legacy(self, page: str, card: str | None = None):
        if page in ("progress", "review", "library"):
            self.show_group(page)
        else:
            self.show_page(page)
        if page == "settings" and card == "content":
            self._open_settings_card()

    def start_session(self, subject: str, lo_id: int, session_type: str | None):
        self.show_page("session", {"subject": subject, "lo_id": lo_id, "session_type": session_type,
                                   "auto_create": True})

    # ----------------------------------------------------------- navigation
    def show_group(self, gkey: str):
        """Sidebar click: open the group on the tab used last."""
        key = self.group_last.get(gkey, gkey)
        if gkey == "review":
            # Open the first review tab that has something waiting.
            counts = self._review_counts()
            key = next((k for k in ("evidence", "issues") if counts.get(k)), key)
        self.show_page(key)

    def show_page(self, key: str, args=None):
        if self.learning_hidden() and PAGE_GROUP.get(key) in LEARNER_GROUPS:
            key, args = "overview", None             # v0.16.1: Kagay Jr Studio has no learning screens
        if PAGE_GROUP.get(key) == "library" and self.library_hidden():
            # v0.11.1: the curriculum comes with the content pack on a Student computer
            self._open_settings_card()
            return
        if self.web is not None and self.studio_web:
            if key == "overview":                # the command center's Cockpit replaces Overview
                self._right.hide()
                self.current = key
                self.web.bridge.send("go", {"view": "cockpit"})
                return
            self._right.show()
            self._right.raise_()
            self.web.bridge.send("legacy", {"page": key})
        elif self.web is not None:
            page = self.pages["session"]
            if key == "home":
                self.show_web("today")
                return
            if key == "objectives" or (key == "session" and args is None and not page.has_open_session()):
                self.show_web("learn")
                return
            self._right.show()
            self._right.raise_()
            self.web.bridge.send("active", {"group": self.WEB_GROUP.get(PAGE_GROUP[key], "today")})
        self.current = key
        gkey = PAGE_GROUP[key]
        self.group_last[gkey] = key
        self.navs[gkey].setChecked(True)
        page = self.pages[key]
        self.groups[gkey].select(key)
        self.stack.setCurrentWidget(self.groups[gkey])
        import time
        started = time.perf_counter()
        try:
            if key == "session":
                if args is not None:
                    page.open_with(args)
                else:
                    page.refresh()
            else:
                page.refresh()
        except Exception as exc:  # noqa: BLE001
            show_error(self, f"The {key} page could not be shown.", exc)
        self._update_chrome()
        took = time.perf_counter() - started
        if took > 1.0:   # v0.5.1: slow screens are written to the log, so any future hang can be traced
            from app.logging_setup import get_logger
            get_logger().warning("Slow screen: %s took %.1f s", key, took)

    def _navigate(self, key, args):
        self.show_page(key, args if args is not None else ({} if key == "session" else None))

    def _changed(self, what: str):
        if what == "theme":
            apply_theme(QApplication.instance(), self.ctx.settings)
        elif what == "mode":
            self.switch_mode(bool(self.ctx.settings.get("demo_mode")))
            return
        elif what == "reset_demo":
            self.reset_demo()
            return
        elif what == "restored":
            self.show_page("home")
            return
        elif what == "content":
            self.maybe_check_content()
        if what in ("repository", "content", "restored"):
            self.ctx.knowledge.schedule()
        if self.web is not None:
            self.web.bridge.send("data")
            if what == "theme":
                self._web_zoom()
        hidden = self.web is not None and self.studio_web and self.current == "overview"   # v0.16.4: Cockpit shows
        if self.current != "session" and self.current in self.pages and not hidden:
            try:
                self.pages[self.current].refresh()
            except Exception as exc:  # noqa: BLE001
                show_error(self, "The page could not be refreshed.", exc)
        self._update_chrome()

    # Tabs that only make sense where the library is managed (Standalone and Studio). On a Student computer
    # books, questions and their checking come from the Studio, so these stay out of the way.
    STUDIO_ONLY_TABS = (("library", "verification"), ("library", "errorlog"), ("library", "duplicates"),
                        ("library", "allitems"))

    def _apply_mode_tabs(self):
        from app.core import content
        student = content.repository_locked(self.ctx.settings, self.ctx.db)
        for gkey, page in self.STUDIO_ONLY_TABS:
            self.groups[gkey].set_tab_visible(page, not student)
            if student and self.current == page:
                self.show_page(self.groups[gkey].keys[0])
        # v0.11.1: no Library at all on a Student computer (books and sources stay on the Studio)
        no_library = self.library_hidden()
        self.navs["library"].setVisible(not no_library)
        for gkey in LEARNER_GROUPS:                  # v0.16.1: none in Kagay Jr Studio
            self.navs[gkey].setVisible(not self.learning_hidden())
        if no_library and self.current in PAGE_GROUP and PAGE_GROUP[self.current] == "library":
            self.show_page("home")

    def learning_hidden(self) -> bool:
        from app import edition
        return edition.is_studio()

    def library_hidden(self) -> bool:
        from app.core import content
        return content.role(self.ctx.settings) == "student"

    def _update_chrome(self):
        db = self.ctx.db
        self.demo_bar.setVisible(db.demo)
        counts = self._review_counts()
        for key, n in counts.items():
            self.groups[PAGE_GROUP[key]].set_count(key, n)
        self.navs["review"].set_count(counts["evidence"] + counts["issues"])
        self.navs["library"].set_count(counts["verification"])
        self._update_mode_button()
        self._apply_mode_tabs()
        b = self.ctx.settings.get("backup") or {}
        last = self.ctx.fmt_date(b.get("last_success"), True)
        fail = " - LAST BACKUP FAILED, see Settings" if b.get("last_failure") and (b.get("last_failure") or "") > (b.get("last_success") or "") else ""
        # v0.7.0: only what matters day to day; the data folder is shown in Settings > Data.
        self.status_label.setText((f"Backed up {last}" if b.get("last_success") else "Not backed up yet") + fail
                                  + f"   Version {APP_VERSION}")
        self.status_label.setToolTip(f"Data folder: {self.ctx.paths.root}\nWorks offline; AI tutoring needs internet "
                                     "in your browser.")
        if self.web is not None:
            try:
                self.web.bridge.send("shell", self.web.bridge.api_shell())
            except Exception:  # noqa: BLE001
                pass

    def _review_counts(self) -> dict[str, int]:
        db = self.ctx.db
        try:
            from app.core import content
            locked = content.repository_locked(self.ctx.settings, db)   # verification happens on the Studio
            return {"evidence": len(sessions.pending_evidence(db)), "issues": len(sessions.report_issues(db)),
                    "verification": 0 if locked else len(repository.verification_queue(db))}
        except Exception:
            return {"evidence": 0, "issues": 0, "verification": 0}

    # ---------------------------------------------------------------- data
    def maybe_backup(self):
        if backup.auto_backup_due(self.ctx.settings):
            msgs = backup.run_auto_backup(self.ctx.db, self.ctx.paths, self.ctx.settings)
            failed = [m for m in msgs if "FAILED" in m]
            if failed:
                self.statusBar().showMessage(" ".join(failed), 15000)
            self._update_chrome()
        try:
            scoring.refresh_due(self.ctx.db, curriculum.get_student(self.ctx.db)["student_id"])
        except Exception:
            pass

    def switch_mode(self, demo_mode: bool):
        page = self.pages["session"]
        if page.has_open_session():
            page.save_now()
        old = self.ctx.db
        try:
            old.close()
            db = Database(self.ctx.paths, demo=demo_mode)
            # The other data set may still need migrating after an upgrade: back it up first.
            db.open(pre_migration_backup=lambda: backup.create_backup(db, self.ctx.paths, self.ctx.settings,
                                                                     "pre-migration"))
            if db.migration_notes:
                db.log_app_event("migration", "; ".join(db.migration_notes))
            if demo_mode:
                demo.load_demo(db, self.ctx.settings)
            self.ctx.db = db
        except Exception as exc:  # noqa: BLE001
            self.ctx.settings.set("demo_mode", old.demo)
            try:
                old.open()
            except Exception:
                pass
            show_error(self, "The data set could not be opened. The previous data is still in use.", exc)
            return
        page.session_id = None
        self.show_page("home")
        self.ctx.knowledge.schedule()

    def reset_demo(self):
        if not self.ctx.db.demo:
            return
        self.ctx.db.close()
        for p in (self.ctx.db.repo_path, self.ctx.db.student_path):
            for ext in ("", "-wal", "-shm"):
                f = type(p)(str(p) + ext)
                if f.exists():
                    f.unlink()
        self.switch_mode(True)

    def _app_state(self, state):
        """Coming back from the AI website: offer to paste a report that is already on the clipboard."""
        if state == Qt.ApplicationActive and not self.ctx.closing and self.current == "session":
            try:
                self.pages["session"].check_clipboard()
            except Exception:
                pass

    # ----------------------------------------------------------- mode switch (v0.7.0)
    def _update_mode_button(self):
        from app.core import content
        data = "Demo data" if self.ctx.db.demo else "Real data"
        role = {"standalone": "Standalone", "studio": "Studio computer",
                "student": "Student computer"}[content.role(self.ctx.settings)]
        from app.ui import icons
        pal = theme.palette(bool(self.ctx.settings.get("high_contrast")))
        self.mode_data.setText(data)
        self.mode_role.setText(role)
        menu = QMenu(self)
        menu.addSection("Data")
        for text, demo_ in (("Real data", False), ("Demo data (practice)", True)):
            a = menu.addAction(text, lambda d=demo_: self._switch_data(d))
            a.setCheckable(True)
            a.setChecked(self.ctx.db.demo == demo_)
        from app import edition
        if not edition.fixed_role():      # v0.11.0: the two apps each have their own mode
            menu.addSection("This computer")
            for key, text in (("standalone", "Standalone - this computer only"), ("studio", "Studio - publishes content"),
                              ("student", "Student - receives content")):
                a = menu.addAction(text, lambda k=key: self._switch_role(k))
                a.setCheckable(True)
                a.setChecked(content.role(self.ctx.settings) == key)
        menu.addSeparator()
        menu.addAction("Shared content settings...", lambda: self._open_settings_card())
        old = getattr(self, "mode_menu", None)
        if old is not None:
            old.deleteLater()
        self.mode_menu = menu
        # v0.11.1: Kagay Jr and Kagay Jr Studio each have a fixed mode - no mode/data button
        # (demo data stays in Settings > Data).
        self.mode_btn.setVisible(not edition.fixed_role())

    def _switch_data(self, demo_: bool):
        if bool(self.ctx.db.demo) == demo_:
            return
        self.ctx.settings.set("demo_mode", demo_)
        self.ctx.notify("mode")

    def _switch_role(self, key: str):
        from app.core import content
        cur = content.config(self.ctx.settings)
        if key == cur["role"]:
            return
        if key != "standalone" and content.folder_problem(cur["folder"]):
            # a master folder is needed first: open the card with the new role selected
            self._open_settings_card(key)
            return
        if key == "student" and not cur["installed_version"]:
            if QMessageBox.question(self, "Make this a Student computer?",
                                    "On a Student computer the books, questions and mark schemes come from your Studio "
                                    "and cannot be changed here. When the first content pack is installed, this "
                                    "computer's repository is replaced by the master copy (a backup is made first). "
                                    "Learning records are kept.\n\nContinue?") != QMessageBox.Yes:
                self._update_mode_button()
                return
        content.set_role(self.ctx.settings, key)
        self.ctx.notify("content")
        self.show_page(self.current)

    def _open_settings_card(self, role: str | None = None):
        self.show_page("settings")
        page = self.pages["settings"]
        card_ = page.content_card
        if role:
            card_.pick(role)            # v0.9.3: asks for the Drive folder, then applies the mode at once
        from PySide6.QtWidgets import QScrollArea
        area = page.findChild(QScrollArea)
        if area:
            QTimer.singleShot(50, lambda: area.ensureWidgetVisible(card_.frame, 0, 40))

    # ----------------------------------------------------------- shared content (v0.6.0)
    def maybe_check_content(self):
        from app.core import content
        if self.ctx.closing or self.ctx.db.demo or content.role(self.ctx.settings) != "student":
            self.content_btn.setVisible(False)
            return
        try:
            from app.ui.content_ui import adopt_folder_connection
            adopt_folder_connection(self.ctx.settings)      # v0.13.0: switch over by itself, no file to carry
        except Exception as exc:  # noqa: BLE001
            get_logger().warning("Connection file in the master folder could not be used: %s", exc)
        if content.remote(self.ctx.settings):
            # v0.13.0: through the connection file - checked on a background thread
            if getattr(self, "remote_checker", None) is None:
                from app.ui.content_ui import RemoteChecker
                self.remote_checker = RemoteChecker(self)
                self.remote_checker.done.connect(self._remote_checked)
            self.remote_checker.start(self.ctx.settings)
            return
        try:
            p = content.check(self.ctx.settings)
        except Exception:  # noqa: BLE001 - a missing drive must never disturb the student
            p = None
        self.pending_content = p
        self.content_btn.setText(f"New content v{p.version}" if p else "New content")
        self.content_btn.setVisible(bool(p))

    def _remote_checked(self, packs, error):
        """v0.13.0: the background check through the connection file has finished (main thread)."""
        from app.core import content, delivery
        if self.ctx.closing:
            return
        if error:
            content.note_remote(self.ctx.settings, last_check=now_iso(), last_error=error)
            get_logger().info("Content check through the connection: %s", error)
            return
        content.note_remote(self.ctx.settings, last_check=now_iso(), last_error=None,
                            newest=packs[-1].version if packs else None)
        rp = delivery.newest_after(packs, content.floor(self.ctx.settings))
        self.pending_content = rp
        self.content_btn.setText(f"New content v{rp.version}" if rp else "New content")
        self.content_btn.setVisible(bool(rp))
        self._update_chrome()
        session = self.pages.get("session")
        busy = bool(session is not None and session.has_open_session())
        if rp and content.config(self.ctx.settings).get("auto_install", True) and not busy and not self.ctx.db.demo:
            QTimer.singleShot(0, lambda: self._open_content(auto=True))

    def _open_content(self, auto: bool = False):
        from app.ui.content_ui import install_flow, remote_install_flow
        p = self.pending_content
        if not p:
            return
        done = (remote_install_flow(self, self.ctx, p, auto=auto) if not hasattr(p, "path")
                else install_flow(self, self.ctx, p))
        if done:
            self.content_btn.setVisible(False)
            self.pending_content = None

    # ----------------------------------------------------------- updates (v0.2.2)
    def maybe_check_updates(self):
        from app.core import updater
        if not self.ctx.db.demo and updater.check_due(self.ctx.settings):
            self.updates.check(manual=False)

    def update_available(self, rel):
        first = self.pending_update is None or self.pending_update.version != rel.version
        self.pending_update = rel
        self.update_btn.setText(f"Update to {rel.version} available")
        self.update_btn.setVisible(True)
        if first:
            self._open_update()

    def _open_update(self):
        if self.pending_update is not None:
            from app.ui.update_dialog import UpdateDialog
            UpdateDialog(self, self.pending_update).exec()

    def close_for_update(self) -> None:
        """Close without the 'unfinished session' prompt so the installer can replace the program files.
        An open session is saved as a draft first and can be resumed from Home after the update."""
        get_logger().info("Closing for update")
        self.shutdown()
        QApplication.instance().quit()

    def closeEvent(self, event):
        page = self.pages["session"]
        if page.has_open_session():
            page.save_now()
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Warning)
            box.setWindowTitle("Unfinished session")
            box.setText("A session is still open. Your work in this app is saved as a draft and you can resume it from Home.\n\n"
                        "Remember: anything that happened only in the AI chat must be pasted back here to count.")
            stay = box.addButton("Stay", QMessageBox.RejectRole)
            box.addButton("Close app", QMessageBox.AcceptRole)
            box.exec()
            if box.clickedButton() is stay:
                event.ignore()
                return
        # v0.6.1: the Studio updates Google Drive with today's changes before closing (never blocks closing).
        if not self.ctx.closing:
            try:
                from app.ui.content_ui import auto_publish
                auto_publish(self, self.ctx, f"Changes made on {self.ctx.fmt_date(now_iso(), True)}", on_close=True)
            except Exception as exc:  # noqa: BLE001
                get_logger().warning("Closing: automatic publish skipped: %s", exc)
        self.shutdown()
        event.accept()

    def shutdown(self) -> None:
        """Stop everything that could touch the database, save, close the data cleanly.
        Safe to call more than once. Every step is logged with its timing."""
        if self.ctx.closing:
            return
        log = get_logger()
        start = time.perf_counter()
        self.ctx.closing = True
        log.info("Closing: started")
        try:
            self.ctx.knowledge.cancel()
        except Exception:
            pass
        # Safety net: if shutdown ever takes longer than 20 s, write where it is stuck to
        # logs/shutdown_trace.log and end the process, so the app can never hang on close.
        try:
            self._trace_file = open(self.ctx.paths.logs / "shutdown_trace.log", "w", encoding="utf-8")
            faulthandler.dump_traceback_later(20, exit=True, file=self._trace_file)
        except Exception:
            pass
        for timer in self.findChildren(QTimer):
            timer.stop()
        try:
            self.ctx.changed.disconnect()
            self.ctx.navigate.disconnect()
        except Exception:
            pass
        page = self.pages["session"]
        try:
            if page.has_open_session():
                page.save_now()
        except Exception as exc:  # noqa: BLE001
            log.warning("Closing: draft not saved: %s", exc)
        log.info("Closing: timers stopped, draft saved (%.0f ms)", (time.perf_counter() - start) * 1000)
        try:
            self.ctx.db.close()
        except Exception as exc:  # noqa: BLE001
            log.warning("Closing: database close problem: %s", exc)
        log.info("Closing: databases closed (%.0f ms total)", (time.perf_counter() - start) * 1000)
