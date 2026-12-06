"""Learn section: Home, Objectives, Objective detail and the Session workflow."""
from __future__ import annotations

import json
from datetime import datetime

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QPlainTextEdit, QProgressBar, QSpinBox, QStackedWidget, QTabWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from app.config import PROVIDERS, SUBJECT_NAMES, SUBJECTS
from app.core import chapters, curriculum, demo, pathway, planner, repository, scoring, sessions
from app.core.prompts import ENGLISH_SPEC_DEFAULT, SESSION_TYPES, default_plan
from app.premium.lesson import LESSON_PROVIDER, lesson_mode
from app.ui import theme
from app.ui.guided_form import GuidedReportDialog
from app.ui.widgets import (AppContext, ChoiceCard, Page, ProgressRing, SegmentBar, SlideArea, Table, empty_state,
                            fade_in, panel, subject_dot, ask, banner, button, card, chip, clear_layout,
                            copy_to_clipboard, hrow, info, label, legend_dot, show_error, status_key, status_text, warn)


def greeting() -> str:
    h = datetime.now().hour
    return "Good morning" if h < 12 else ("Good afternoon" if h < 18 else "Good evening")


# =================================================================== HOME
class HomePage(Page):
    """v0.7.0: today first. Left: today's plan and the week. Right: one row per subject with a progress ring."""

    def __init__(self, ctx: AppContext):
        super().__init__(ctx, "Home")
        self.start_btn = button("Start a session", "Primary", lambda: self.ctx.navigate.emit("session", {}),
                                "Choose a subject, strand and objective")
        from app.ui import icons
        self.start_btn.setIcon(icons.icon("play", theme.palette(bool(ctx.settings.get("high_contrast")))["accent_text"]))
        self.header_actions.addWidget(self.start_btn)
        self.dyn = QVBoxLayout()
        self.dyn.setSpacing(16)
        self.body.addLayout(self.dyn)
        self.body.addStretch(1)

    SHORT = {"MATH": "Maths", "ENG": "English", "SCI": "Science"}
    KIND_COLOURS = {"Revise": "provisional", "Fix a gap": "needs_review", "Confirm mastery": "confirmed",
                    "Practise": "practising", "New": "introduced", "Done": "confirmed"}
    BAR = {"confirmed": "#2e9e5b", "provisional": "#9fd8b1", "learning": "#f0b429", "review": "#e5604d",
           "not_started": "#e3e6ec"}
    BAR_HC = {"confirmed": "#ffffff", "provisional": "#ffff00", "learning": "#00ffff", "review": "#ff6666",
              "not_started": "#444444"}

    def refresh(self):
        clear_layout(self.dyn)
        db = self.ctx.db
        student = curriculum.get_student(db)
        name = student.get("display_name") or self.ctx.settings.get("display_name") or ""
        self.title_label.setText(f"{greeting()}{', ' + name if name else ''}")
        if not curriculum.curriculum_loaded(db):
            self.subtitle_label.setText(f"{datetime.now():%A %d %B}")
            self.subtitle_label.setVisible(True)
            self.start_btn.setVisible(False)
            from app.core import content
            if content.role(self.ctx.settings) == "student":   # v0.11.1: the curriculum comes with the content
                self.dyn.addWidget(empty_state(
                    "Get the content to begin",
                    "The objectives, questions and curriculum come from the Studio as a content pack. "
                    "To look around first, switch to demo data in Settings > Data.",
                    button("Get content", "Primary", lambda: self.ctx.navigate.emit("settings", None)), "learn"))
                return
            self.dyn.addWidget(empty_state(
                "Load the curriculum to begin",
                "The app needs the official Stage 9 framework objectives before the first session - codes are never "
                "invented. To look around first, switch to demo data in Settings > Data.",
                button("Load curriculum", "Primary", lambda: self.ctx.navigate.emit("curriculum", None)), "learn"))
            return
        self.start_btn.setVisible(True)
        days = []
        today = None
        if planner.config(self.ctx.settings).get("enabled", True):
            try:
                days = planner.week_plan(db, self.ctx.settings)
                today = next(d for d in days if d.is_today)
            except Exception as exc:  # noqa: BLE001 - the plan must never stop Home from showing
                from app.logging_setup import log_error
                log_error("Week plan could not be shown", exc)
        sub = f"{datetime.now():%A %d %B}"
        if today and today.items and not today.rest:
            done = sum(1 for i in today.items if i.done)
            sub += (f". {done} of {len(today.items)} planned sessions done today." if done < len(today.items)
                    else ". Today's plan is done.")
        elif today and today.rest:
            sub += ". Rest day."
        self.subtitle_label.setText(sub)
        self.subtitle_label.setVisible(True)
        for s in sessions.unfinished_sessions(db):
            row = QWidget()
            rl = QHBoxLayout(row)
            rl.setContentsMargins(0, 0, 0, 0)
            rl.addWidget(button("Resume", "Primary",
                                lambda _=False, sid=s["session_id"]: self.ctx.navigate.emit("session", {"resume": sid})))
            rl.addWidget(button("End, report later", None, lambda _=False, sid=s["session_id"]: self._end_later(sid),
                                "End the session now and upload its report afterwards"))
            rl.addWidget(button("Abandon", None, lambda _=False, sid=s["session_id"]: self._abandon(sid)))
            self.dyn.addWidget(banner(
                f"<b>Unfinished {s['subject_name']} session</b> on {s['lo_codes'] or ''}, last saved "
                f"{self.ctx.fmt_date(s['updated_at'], True)}.", "warn", row))
        missing = sessions.missing_reports(db)
        if missing:
            f, lay = panel(f"{len(missing)} session(s) waiting for their report",
                           button("Find a report's session...", "Ghost", lambda: self._upload(None)))
            lay.addWidget(label("Nothing from these counts until the report is uploaded.", "Muted"))
            for s in missing[:4]:
                row = QHBoxLayout()
                row.addWidget(subject_dot(s.get("subject_code") or "", self.ctx.hc))
                row.addWidget(label(f"<b>{s['subject_name']}</b> {s['lo_codes'] or ''}, ended "
                                    f"{self.ctx.fmt_date(s['ended_at'], True)}"), 1)
                row.addWidget(button("Upload report...", None, lambda _=False, sid=s["session_id"]: self._upload(sid)))
                lay.addLayout(row)
            self.dyn.addWidget(f)
        cols = QHBoxLayout()
        cols.setSpacing(16)
        left = QVBoxLayout()
        left.setSpacing(16)
        if days:
            left.addWidget(self._today_panel(today, days))
        right = QVBoxLayout()
        right.setSpacing(16)
        right.addWidget(self._subjects_panel(student["student_id"]))
        rv = self._review_panel()
        if rv:
            right.addWidget(rv)
        right.addStretch(1)
        left.addStretch(1)
        cols.addLayout(left, 3)
        cols.addLayout(right, 2)
        self.dyn.addLayout(cols)

    # ------------------------------------------------------------- today
    def _kind_chip(self, kind: str) -> QLabel:
        return chip(kind, self.KIND_COLOURS.get(kind, "not_started"), self.ctx.hc)

    def _today_panel(self, today, days):
        cfg = planner.config(self.ctx.settings)
        f, lay = panel("Today", button("Plan settings", "Ghost", lambda: self.ctx.navigate.emit("settings", None),
                                       f"{cfg['sessions_per_day']} session(s) a day. Change the number and the rest "
                                       "day in Settings."))
        if today.rest:
            lay.addWidget(label("Rest day. Nothing planned - rest is part of learning.", "Muted"))
        elif not today.items:
            lay.addWidget(label("Nothing planned for today.", "Muted"))
        for it in today.items:
            row = QFrame()
            row.setObjectName("Row")
            rl = QHBoxLayout(row)
            rl.setContentsMargins(0, 10, 0, 2)
            rl.setSpacing(10)
            rl.addWidget(subject_dot(it.subject, self.ctx.hc), 0, Qt.AlignTop)
            text = it.lo_text if len(it.lo_text) <= 120 else it.lo_text[:117].rsplit(" ", 1)[0] + "..."
            col = QVBoxLayout()
            col.setSpacing(2)
            head = QHBoxLayout()
            head.setSpacing(8)
            head.addWidget(label(f"<b>{SUBJECT_NAMES.get(it.subject, it.subject)}</b>", None, False))
            head.addWidget(self._kind_chip("Done" if it.done else it.kind))
            head.addWidget(label(it.lo_code, "Faint", False))
            head.addStretch(1)
            col.addLayout(head)
            body = label(text, "Muted")
            body.setToolTip(it.reason)
            col.addWidget(body)
            rl.addLayout(col, 1)
            if not it.done:
                rl.addWidget(button("Start", "Primary", lambda _=False, i=it: self.ctx.navigate.emit(
                    "session", {"subject": i.subject, "lo_id": i.lo_id, "session_type": i.session_type}), it.reason),
                    0, Qt.AlignVCenter)
            lay.addWidget(row)
        if today.items and all(i.done for i in today.items):
            lay.addWidget(label("All done for today. Anything more is optional.", "Muted"))
        lay.addSpacing(6)
        lay.addWidget(label("This week", "CardTitle", False))
        strip = QHBoxLayout()
        strip.setSpacing(6)
        for d in days:
            box = QFrame()
            box.setObjectName("DayToday" if d.is_today else "Day")
            bl = QVBoxLayout(box)
            bl.setContentsMargins(8, 6, 8, 7)
            bl.setSpacing(3)
            bl.addWidget(label(f"<b>{d.day:%a}</b> <span style='color:#8a93a5'>{d.day:%d}</span>", None, False))
            dots = QHBoxLayout()
            dots.setSpacing(3)
            if d.past:
                bl.addWidget(label(f"{d.sessions_done} done" if d.sessions_done else "-", "Faint", False))
            elif d.rest:
                bl.addWidget(label("Rest", "Faint", False))
            else:
                for it in d.items:
                    dot = subject_dot(it.subject, self.ctx.hc, 9)
                    dot.setToolTip(f"{SUBJECT_NAMES.get(it.subject, it.subject)}: {'done' if it.done else it.kind}, "
                                   f"{it.lo_code}")
                    dots.addWidget(dot)
                dots.addStretch(1)
                bl.addLayout(dots)
            strip.addWidget(box, 1)
        lay.addLayout(strip)
        return f

    # ---------------------------------------------------------- subjects
    def _subjects_panel(self, student_id):
        from app.core import chapters
        db = self.ctx.db
        f, lay = panel("Subjects")
        track = "#444444" if self.ctx.hc else "#e3e6ec"
        for code, name, ccode in SUBJECTS:
            objs = curriculum.objectives(db, code)
            row = QFrame()
            row.setObjectName("Row")
            rl = QHBoxLayout(row)
            rl.setContentsMargins(0, 12, 0, 4)
            rl.setSpacing(14)
            counts = {b: 0 for b in chapters.BUCKETS}
            due = 0
            for o in objs:
                counts[chapters.bucket(o)] += 1
                due += 1 if o.get("retention_status") == "due" else 0
            total = sum(counts.values())
            started = total - counts["not_started"]
            pct = round(100 * started / total) if total else 0
            ring = ProgressRing(pct, theme.subject_colour(code, self.ctx.hc), 58, track)
            ring.setToolTip(f"{pct}% of {name} objectives started")
            rl.addWidget(ring)
            col = QVBoxLayout()
            col.setSpacing(2)
            head = QHBoxLayout()
            head.setSpacing(8)
            head.addWidget(label(name, "CardTitle", False))
            word = chapters.level(counts)[1]
            head.addWidget(chip(word, SessionPage.LEVEL_KEY.get(word, "not_started"), self.ctx.hc))
            head.addStretch(1)
            col.addLayout(head)
            if not total:
                col.addWidget(label("No objectives loaded.", "Faint"))
            else:
                bits = [f"{started} of {total} objectives started"]
                if counts["mastered"]:
                    bits.append(f"{counts['mastered']} mastered")
                if due:
                    bits.append(f"{due} revision due")
                col.addWidget(label(", ".join(bits), "Small"))
                recs = pathway.recommend(db, code, limit=1)
                if recs:
                    nxt = label(f"Next: {recs[0]['action'].lower()} {recs[0]['lo_code']}", "Faint", False)
                    nxt.setToolTip(recs[0]["reason"])
                    col.addWidget(nxt)
            rl.addLayout(col, 1)
            rl.addWidget(button("Open", "Ghost", lambda _=False, c=code: self.ctx.navigate.emit("session", {"subject": c}),
                                f"Choose a {name} strand and objective"), 0, Qt.AlignVCenter)
            lay.addWidget(row)
        return f

    def _review_panel(self):
        db = self.ctx.db
        counts = {"evidence": len(sessions.pending_evidence(db)), "issues": len(sessions.report_issues(db))}
        from app.core import content
        if not content.repository_locked(self.ctx.settings, db):
            counts["verification"] = len(repository.verification_queue(db))
        total = sum(counts.values())
        if not total:
            return None
        first = next(k for k in ("evidence", "issues", "verification") if counts.get(k))
        f, lay = panel("Waiting for a parent or teacher",
                       button("Open Review", "Ghost", lambda _=False, k=first: self.ctx.navigate.emit(k, None)))
        parts = [(counts.get("evidence"), "evidence item(s) to check"), (counts.get("issues"), "report issue(s)"),
                 (counts.get("verification"), "repository item(s) to verify")]
        lay.addWidget(label("<br>".join(f"<b>{n}</b> {t}" for n, t in parts if n), None))
        lay.addWidget(label("Learning carries on meanwhile; unchecked evidence simply doesn't count yet.", "Small"))
        return f

    def _upload(self, sid):
        from app.ui.late_report import LateReportDialog
        LateReportDialog(self, self.ctx, sid).exec()
        self.ctx.notify()

    def _end_later(self, sid):
        if ask(self, "End session", "End this session now and upload its report later? Nothing from it counts until the "
                                    "report is uploaded. You'll find it on Home and in Session history.", "End session"):
            try:
                sessions.end_without_report(self.ctx.db, sid)
            except Exception as exc:
                show_error(self, "The session could not be ended.", exc)
                return
            self.ctx.notify()

    def _abandon(self, sid):
        if ask(self, "Abandon session", "Abandon this unfinished session? Previously accepted evidence is kept. "
                                        "Anything that happened only in the AI chat and was never pasted here cannot be recovered.",
               "Abandon session"):
            sessions.abandon_session(self.ctx.db, sid)
            self.ctx.notify()


# ============================================================== OBJECTIVES
class ObjectivesPage(Page):
    STATUS_FILTERS = [("All statuses", None), ("Not started", "not_started"), ("Introduced", "introduced"),
                      ("Practising", "practising"), ("Demonstrated", "demonstrated_understanding"),
                      ("Needs review", "needs_review"), ("Mastery confirmed", "mastery_confirmed"),
                      ("Retention check due", "retrieval_due"), ("Evidence under review", "under_review")]

    def __init__(self, ctx: AppContext):
        super().__init__(ctx, "Learning objectives", "Every Stage 9 objective. Double-click one for its evidence, "
                                                     "prerequisites and resources.",
                         scroll=False)
        self.subject = QComboBox()
        self.subject.addItem("All subjects", None)
        for c, n, _ in SUBJECTS:
            self.subject.addItem(n, c)
        self.topic = QComboBox()
        self.status = QComboBox()
        for t, v in self.STATUS_FILTERS:
            self.status.addItem(t, v)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search code, wording or topic")
        self.subject.currentIndexChanged.connect(self._subject_changed)
        for w in (self.topic, self.status):
            w.currentIndexChanged.connect(self.refresh)
        self.search.textChanged.connect(self.refresh)
        self.body.addLayout(hrow(self.subject, self.topic, self.status, self.search))
        self.body.addWidget(label(f"Curriculum edition: {curriculum.CURRICULUM_EDITION['title']}", "Small"))
        self.table = Table(["Code", "Objective", "Topic", "Status", "Latest", "Retention", "Review"], stretch=1)
        self.table.doubleClicked.connect(self.open_selected)
        self.body.addWidget(self.table, 1)
        self.body.addLayout(hrow(None, button("Open", None, self.open_selected),
                                 button("Start a session on this objective", "Primary", self.start_selected)))
        self._subject_changed()

    def _subject_changed(self):
        self.topic.blockSignals(True)
        self.topic.clear()
        self.topic.addItem("All topics", None)
        code = self.subject.currentData()
        if code:
            for t in curriculum.topics(self.ctx.db, code):
                self.topic.addItem(t["topic_name"], t["topic_id"])
        self.topic.blockSignals(False)
        self.refresh()

    def refresh(self):
        rows = curriculum.objectives(self.ctx.db, self.subject.currentData(), self.topic.currentData(),
                                     self.status.currentData(), self.search.text().strip() or None)
        data = []
        for r in rows:
            latest = "Not assessed" if r["latest_score_pct"] is None else f"{r['latest_score_pct']:.0f}%"
            review = (f"{r['pending_review_count']} pending" if r["pending_review_count"] else "") + \
                     (" conflict" if r["conflict_flag"] else "")
            data.append([r["lo_code"], r["lo_text"], r["topic_name"], status_text(r), latest,
                         theme.RETENTION_LABELS.get(r["retention_status"] or "n/a", ""), review.strip()])
        self.table.fill(data, rows)

    def open_selected(self, *_):
        r = self.table.selected_payload()
        if r:
            ObjectiveDialog(self, self.ctx, r["lo_id"]).exec()
            self.refresh()

    def start_selected(self):
        r = self.table.selected_payload()
        if not r:
            info(self, "Choose an objective", "Select an objective in the table first.")
            return
        self.ctx.navigate.emit("session", {"subject": r["subject_code"], "lo_id": r["lo_id"]})


# ======================================================== OBJECTIVE DETAIL
class ObjectiveDialog(QDialog):
    def __init__(self, parent, ctx: AppContext, lo_id: int):
        super().__init__(parent)
        self.ctx, self.lo_id = ctx, lo_id
        self.resize(980, 720)
        lay = QVBoxLayout(self)
        self.tabs = QTabWidget()
        lay.addWidget(self.tabs)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        start = bb.addButton("Start a session", QDialogButtonBox.ActionRole)
        start.clicked.connect(self._start)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.build()

    def build(self):
        db = self.ctx.db
        o = curriculum.objective(db, lo_id=self.lo_id)
        self.o = o
        self.setWindowTitle(f"{o['lo_code']} - {o['subject_name']}")
        self.tabs.clear()
        subj = o["subject_code"]
        rows = scoring.evidence_rows(db, subj, lo_id=self.lo_id)

        # Overview
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(label(f"<b>{o['lo_code']}</b> &middot; {o['topic_name']}"))
        t = label(o["lo_text"])
        t.setStyleSheet("font-size: 120%;")
        v.addWidget(t)
        if o.get("plain_language"):
            v.addWidget(label("In plain words: " + o["plain_language"], "Muted"))
        v.addWidget(label(f"Source: {o.get('source_ref') or 'not recorded'}"
                          + (f", page {o['source_page']}" if o.get("source_page") else ""), "Small"))
        v.addLayout(hrow(chip(status_text(o), status_key(o), self.ctx.hc),
                         chip(theme.RETENTION_LABELS.get(o.get("retention_status") or "n/a", ""), "due", self.ctx.hc)
                         if o.get("retention_status") not in (None, "n/a") else None, None))
        v.addWidget(label(o.get("status_reason") or "", "Muted"))
        latest = "Not assessed" if o.get("latest_score_pct") is None else f"{o['latest_score_pct']:.0f}%"
        overall = "Not assessed" if o.get("overall_score_pct") is None else f"{o['overall_score_pct']:.0f}%"
        f, cl = card("What the numbers mean")
        cl.addWidget(label(
            f"<b>Latest qualifying assessment:</b> {latest}. Below 60% means revisit the gaps; 60-79% means more targeted "
            f"practice; 80% or more is provisional understanding. Mastery is confirmed only by a second, fresh assessment "
            f"of 80%+ on a later day that includes an unfamiliar-context question.<br>"
            f"<b>Independent accuracy across all accepted attempts:</b> {overall}.<br>"
            f"<b>Accepted evidence items:</b> {o.get('evidence_count') or 0}; <b>under review:</b> {o.get('pending_review_count') or 0} "
            f"(not counted until reviewed).<br><b>Time recorded:</b> {round((o.get('total_time_seconds') or 0) / 60)} min "
            "(descriptive only - time is not evidence of mastery).<br>"
            "<i>These are learning indicators, not official Cambridge marks or grades.</i>"))
        v.addWidget(f)
        f, cl = card("By Bloom's level")
        bt = Table(["Level", "Result"])
        bloom = scoring.bloom_breakdown(rows)
        bt.fill([[k.capitalize(), "Not assessed" if val is None else f"{val:.0f}%"] for k, val in bloom.items()])
        bt.setMinimumHeight(bt.verticalHeader().length() + bt.horizontalHeader().height() + 8)
        cl.addWidget(bt)
        cl.addWidget(label("Levels come from verified question mappings only; a level with no valid evidence shows "
                           "'Not assessed', never 0%.", "Small"))
        v.addWidget(f)
        v.addStretch(1)
        self.tabs.addTab(w, "Overview")

        # Evidence
        w = QWidget()
        v = QVBoxLayout(w)
        et = Table(["Session", "Item", "Purpose", "Support", "Marks (accepted)", "Status", "Authoritative"], stretch=None)
        et.fill([[r["session_ref"], r["report_item_id"], r["purpose"], r["support_level"],
                  f"{r['awarded'] or 0:g}/{r['available'] or 0:g}", r["review_status"].replace("_", " "),
                  "yes" if r["item_authoritative"] else "no"] for r in rows])
        v.addWidget(et)
        v.addWidget(label("Practice and formal assessment are labelled by purpose. Hinted or worked-solution successes are "
                          "recorded but do not count as independent evidence.", "Small"))
        self.tabs.addTab(w, f"Evidence ({len(rows)})")

        # Prerequisites
        w = QWidget()
        v = QVBoxLayout(w)
        pr = repository.prerequisites_for(db, o["lo_code"])
        ptab = Table(["Prerequisite", "Wording", "Status", "Origin", "Evidence cited"], stretch=1)
        prow = []
        for p in pr:
            po = curriculum.objective(db, lo_code=p["prerequisite_lo_code"]) or {}
            prow.append([p["prerequisite_lo_code"], po.get("lo_text", ""), p["status"], p["origin"], p["source_evidence"] or "-"])
        ptab.fill(prow)
        v.addWidget(ptab)
        v.addWidget(label("Only verified prerequisites influence the recommended pathway. Proposed ones are shown for "
                          "information and wait in the verification queue; they are not official Cambridge requirements.", "Small"))
        self.pre_code = QComboBox()
        for x in curriculum.objectives(db, subj):
            if x["lo_code"] != o["lo_code"]:
                self.pre_code.addItem(f"{x['lo_code']} - {x['lo_text'][:70]}", x["lo_code"])
        self.pre_why = QLineEdit()
        self.pre_why.setPlaceholderText("Why it is needed")
        self.pre_ev = QLineEdit()
        self.pre_ev.setPlaceholderText("Curriculum evidence (optional)")
        v.addLayout(hrow(self.pre_code, self.pre_why, self.pre_ev, button("Propose prerequisite", None, self._add_pre)))
        self.tabs.addTab(w, f"Prerequisites ({len(pr)})")

        # Resources
        w = QWidget()
        v = QVBoxLayout(w)
        items = repository.items_for_lo(db, self.ctx.settings, o["lo_code"])
        qs = [i for i in items if i["item_type"] == "question"]
        if not qs:
            v.addWidget(banner("<b>Resource gap:</b> no example questions are linked to this objective. The AI tutor "
                               "writes new questions in every lesson; examples show it the Cambridge style and marking.",
                               "warn",
                               button("Flag for repository review", None, self._flag_gap)))
        rt = Table(["Key", "Type", "Text", "Item status", "Mapping", "Source"], stretch=2)
        rt.fill([[i["item_key"], i["item_type"], (i["body_text"] or "")[:160], i["review_status"], i["mapping_status"],
                  f"{i.get('source_title') or '-'} p.{i.get('page_ref') or '?'}"] for i in items], items)
        v.addWidget(rt)
        v.addLayout(hrow(None, button("Flag selected resource", None, lambda: self._flag_item(rt))))
        self.tabs.addTab(w, f"Resources ({len(items)})")

        # Difficulties
        w = QWidget()
        v = QVBoxLayout(w)
        errs = [dict(r) for r in db.student.execute("SELECT * FROM student_error_log WHERE lo_id=? ORDER BY last_seen_at DESC",
                                                    (self.lo_id,))]
        dt = Table(["Type", "Description", "Diagnosis", "Status", "Seen", "Last seen"], stretch=1)
        dt.fill([[e["error_type"], e["description"], e["diagnosis_status"], e["status"], e["recurrence_count"],
                  self.ctx.fmt_date(e["last_seen_at"])] for e in errs], errs)
        v.addWidget(dt)
        v.addWidget(label("'Observed' comes from the student's work; 'inferred' and 'uncertain' are explanations that "
                          "still need evidence.", "Small"))
        self.err_status = QComboBox()
        self.err_status.addItems(["open", "monitoring", "improved", "resolved"])
        self.err_note = QLineEdit()
        self.err_note.setPlaceholderText("What helped / reviewer conclusion")
        v.addLayout(hrow(self.err_status, self.err_note, button("Update selected", None, lambda: self._upd_err(dt))))
        self.tabs.addTab(w, f"Difficulties ({len(errs)})")

        # Notes and teacher decisions
        w = QWidget()
        v = QVBoxLayout(w)
        notes = repository.notes_for(db, "objective", o["lo_code"])
        nl = QListWidget()
        for n in notes:
            nl.addItem(f"{self.ctx.fmt_date(n['created_at'], True)} - {n['author'] or 'note'} ({n['note_kind']}): {n['note_text']}")
        v.addWidget(label("Notes are personal annotations, kept separate from verified curriculum content.", "Small"))
        v.addWidget(nl)
        self.note = QLineEdit()
        self.note.setPlaceholderText("Add a dated note")
        v.addLayout(hrow(self.note, button("Add note", None, self._add_note)))
        v.addSpacing(10)
        v.addWidget(label("<b>Teacher/parent decision</b> - recorded separately from the calculated status; neither erases the other."))
        decs = sessions.teacher_decisions(db, self.lo_id)
        dl = QListWidget()
        for d in decs:
            dl.addItem(f"{self.ctx.fmt_date(d['created_at'], True)} {d['reviewer'] or ''}: {d['decided_status']} "
                       f"(calculated: {d['calculated_status']}) - {d['reason'] or ''}{'' if d['active'] else ' [superseded]'}")
        dl.setMaximumHeight(110)
        v.addWidget(dl)
        self.dec_status = QComboBox()
        self.dec_status.addItems(["ready to move on", "needs more practice", "needs reteaching", "out of scope"])
        self.dec_reason = QLineEdit()
        self.dec_reason.setPlaceholderText("Reason")
        self.dec_who = QLineEdit()
        self.dec_who.setPlaceholderText("Your name")
        v.addLayout(hrow(self.dec_status, self.dec_reason, self.dec_who, button("Record decision", None, self._decide)))
        self.tabs.addTab(w, "Notes && decisions")

    def _add_pre(self):
        try:
            repository.add_prerequisite(self.ctx.db, self.o["lo_code"], self.pre_code.currentData(),
                                        self.pre_why.text().strip(), self.pre_ev.text().strip() or None)
            info(self, "Proposed", "The prerequisite was added to the verification queue. It will not affect the pathway until verified.")
            self.build()
        except Exception as exc:
            show_error(self, "The prerequisite could not be added.", exc)

    def _flag_gap(self):
        repository.flag(self.ctx.db, "missing_source", "objective", self.o["lo_code"], None,
                        f"No example questions linked to {self.o['lo_code']}.", "medium")
        info(self, "Flagged", "Added to the repository error log for review.")

    def _flag_item(self, table):
        it = table.selected_payload()
        if not it:
            return
        repository.flag(self.ctx.db, "content_flag", "item", it["item_key"], None,
                        f"Flagged from objective {self.o['lo_code']}", "medium")
        info(self, "Flagged", f"{it['item_key']} was added to the repository error log.")

    def _upd_err(self, table):
        e = table.selected_payload()
        if not e:
            return
        self.ctx.db.student.execute("UPDATE student_error_log SET status=?, resolution_notes=COALESCE(NULLIF(?, ''), "
                                    "resolution_notes), reviewer_conclusion=COALESCE(NULLIF(?, ''), reviewer_conclusion) "
                                    "WHERE error_id=?", (self.err_status.currentText(), self.err_note.text(),
                                                         self.err_note.text(), e["error_id"]))
        self.build()
        self.ctx.notify()

    def _add_note(self):
        if self.note.text().strip():
            repository.add_note(self.ctx.db, "objective", self.o["lo_code"], self.note.text().strip(),
                                self.ctx.settings.get("display_name") or "")
            self.build()

    def _decide(self):
        sessions.record_teacher_decision(self.ctx.db, self.lo_id, self.dec_status.currentText(), self.dec_reason.text(),
                                         self.dec_who.text())
        self.build()
        self.ctx.notify()

    def _start(self):
        self.accept()
        self.ctx.navigate.emit("session", {"subject": self.o["subject_code"], "lo_id": self.lo_id})


# ================================================================= SESSION
STEPS = ["1  Choose", "2  Plan", "3  Prompt", "4  Report", "5  Summary"]
STEPS_LESSON = ["1  Choose", "2  Plan", "3  Lesson", "4  Check", "5  Summary"]      # 0.18.0: the tutor is inside CamJr
LESSON_PAGE = 5                                                                    # stack index of the lesson screen


class SessionPage(Page):
    def __init__(self, ctx: AppContext):
        super().__init__(ctx, "Session", ("Choose what to learn, then work through it with your tutor." if lesson_mode() else
                                          "Choose what to learn, work with your AI tutor, then paste the report back here."),
                         scroll=True)
        self.lessons = lesson_mode()
        self.session_id: int | None = None
        self.recs: list[dict] = []
        self.build: object = None
        self.excluded: set[str] = set()
        self.steps = QHBoxLayout()
        self.step_labels = []
        for s in (STEPS_LESSON if self.lessons else STEPS):
            lab = QLabel(s)
            lab.setObjectName("Muted")
            self.step_labels.append(lab)
            self.steps.addWidget(lab)
            self.steps.addSpacing(18)
        self.steps.addStretch(1)
        self.body.addLayout(self.steps)
        self.stack = QStackedWidget()
        self.body.addWidget(self.stack, 1)
        self._build_choose()
        self._build_plan()
        self._build_prompt()
        self._build_report()
        self._build_summary()
        if self.lessons:                       # 0.18.0: the lesson screen is the 6th stacked page (index LESSON_PAGE)
            from app.ui.lesson_ui import LessonPanel
            self.lesson = LessonPanel(self)
            self.lesson.finished.connect(self._lesson_finished)
            self.stack.addWidget(self.lesson)
        self.autosave = QTimer(self)
        self.autosave.setInterval(4000)
        self.autosave.timeout.connect(self._autosave)
        self.autosave.start()
        self.go(0)

    # ----------------------------------------------------------- navigation
    def go(self, i: int):
        self.stack.setCurrentIndex(i)
        shown = 2 if i == LESSON_PAGE else i            # the lesson screen is step 3
        for n, lab in enumerate(self.step_labels):
            lab.setStyleSheet("font-weight:700;" if n == shown else "")
            lab.setObjectName("H2" if n == shown else "Muted")
            lab.style().unpolish(lab)
            lab.style().polish(lab)

    def open_with(self, args: dict | None):
        args = args or {}
        if args.get("resume"):
            self.resume(args["resume"])
            return
        if self.session_id and sessions.get_session(self.ctx.db, self.session_id)["status"] in sessions.OPEN_STATUSES:
            if not ask(self, "Session in progress", "A session is already open here. Leave it unfinished (it stays in "
                                                    "'Unfinished sessions' on Home) and start a new one?", "Start new"):
                return
        self.session_id = None
        self.excluded = set()
        if args.get("subject"):
            i = self.subj.findData(args["subject"])
            if i >= 0:
                self.subj.setCurrentIndex(i)
        self._load_choices(args.get("lo_id"))
        if args.get("session_type"):
            self.type_combo.setCurrentIndex(max(0, self.type_combo.findData(args["session_type"])))
        self.go(0)
        if args.get("auto_create"):      # v0.8.0: chosen on the new Learn screen - go straight to the plan
            self._create()

    def refresh(self):
        if self.stack.currentIndex() == 0:
            self._load_choices(self.lo_combo.currentData())

    # ------------------------------------------------------------- step 1
    def _build_choose(self):
        w = QWidget()
        v = QVBoxLayout(w)
        v.setSpacing(12)
        # v0.6.2: choose by subject -> strand -> chapter -> objective, with coverage and level on every card.
        self.subj = QComboBox()                      # kept as the single source of the chosen subject
        for c, n, _ in SUBJECTS:
            self.subj.addItem(n, c)
        self.subj.currentIndexChanged.connect(lambda: self._load_choices())
        self.subj.setVisible(False)
        f, lay = card("What do you want to learn?")
        self.subj_btns = {}
        row = QHBoxLayout()
        for c, n, _ in SUBJECTS:
            b = button(n, None, lambda _=False, code=c: self.subj.setCurrentIndex(self.subj.findData(code)))
            b.setCheckable(True)
            b.setMinimumWidth(140)
            self.subj_btns[c] = b
            row.addWidget(b)
        row.addStretch(1)
        row.addWidget(self.subj)
        lay.addLayout(row)
        self.suggest_row = QHBoxLayout()
        lay.addLayout(self.suggest_row)
        # v0.6.3: one level at a time - strands, then the chapters of one strand, then the objectives of one
        # chapter - with a breadcrumb trail and a sideways slide, so it is always clear where you are.
        self.crumbs = QHBoxLayout()
        self.crumbs.setSpacing(4)
        lay.addLayout(self.crumbs)
        self.drill = SlideArea()
        lay.addWidget(self.drill)
        self.level = 0
        lay.addWidget(label("Suggestions come from your accepted evidence, verified prerequisites and the curriculum "
                            "order. You can choose anything - your choice and reason are recorded.", "Small"))
        v.addWidget(f)
        f, lay = card("Session")
        form = QFormLayout()
        self.lo_combo = QComboBox()
        self.lo_combo.currentIndexChanged.connect(self._lo_changed)
        self.type_combo = QComboBox()
        for k, t in SESSION_TYPES.items():
            self.type_combo.addItem(t, k)
        self.provider = QComboBox()
        for k, p in PROVIDERS.items():
            self.provider.addItem(p["name"], k)
        self.skip_reason = QLineEdit()
        self.skip_reason.setPlaceholderText("Why choose a different objective? (optional, recorded)")
        form.addRow("Objective", self.lo_combo)
        form.addRow("Session type", self.type_combo)
        form.addRow("AI tutor", self.provider)
        if lesson_mode():
            form.setRowVisible(self.provider, False)       # CamJr's own tutor: nothing to choose
        form.addRow("Reason for change", self.skip_reason)
        lay.addLayout(form)
        self.gap_box = QVBoxLayout()
        lay.addLayout(self.gap_box)
        v.addWidget(f)
        self.wb_box = QVBoxLayout()
        v.addLayout(self.wb_box)
        v.addLayout(hrow(None, button("Next: plan the session", "Primary", self._create)))
        v.addStretch(1)
        self.stack.addWidget(w)
        self.ov: list = []
        self.sel_strand: str | None = None
        self.sel_topic: int | None = None

    LEVEL_KEY = {"Not started": "not_started", "Getting started": "introduced", "Developing": "practising",
                 "Secure": "provisional", "Mastered": "confirmed", "No objectives": "not_started"}

    def _bar(self, g) -> SegmentBar:
        col = HomePage.BAR_HC if self.ctx.hc else HomePage.BAR
        c = g.counts
        return SegmentBar([(c["mastered"], col["confirmed"]), (c["provisional"], col["provisional"]),
                           (c["learning"], col["learning"]), (c["review"], col["review"]),
                           (c["not_started"], col["not_started"])], height=10)

    def _group_card(self, g, selected: bool, on_click) -> ChoiceCard:
        cc = ChoiceCard()
        cc.set_selected(selected)
        cc.clicked.connect(on_click)
        lay = QVBoxLayout(cc)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(5)
        top = QHBoxLayout()
        t = label(g.name, "CardTitle")
        top.addWidget(t, 1)
        score, word = g.level
        top.addWidget(chip(word, self.LEVEL_KEY.get(word, "not_started"), self.ctx.hc), 0, Qt.AlignTop)
        lay.addLayout(top)
        lay.addWidget(self._bar(g))
        extra = []
        if g.counts["mastered"]:
            extra.append(f"{g.counts['mastered']} mastered")
        if g.counts["review"]:
            extra.append(f"{g.counts['review']} to review")
        if g.due:
            extra.append(f"<b>{g.due} revision due</b>")
        if g.suggested:
            extra.append("<b>&#9733; suggested</b>")
        lay.addWidget(label(f"<b>{g.coverage}%</b> covered - {g.started} of {g.total} objectives started"
                            + ("<br>" + " &middot; ".join(extra) if extra else ""), "Small"))
        for child in cc.findChildren(QLabel):
            child.setTextInteractionFlags(Qt.NoTextInteraction)   # clicks go to the card
        return cc

    def _lo_card(self, o: dict, selected: bool) -> ChoiceCard:
        cc = ChoiceCard()
        cc.set_selected(selected)
        cc.clicked.connect(lambda *_, oid=o["lo_id"]: self._select_lo(oid, set_type=True))
        lay = QHBoxLayout(cc)
        lay.setContentsMargins(12, 8, 12, 8)
        text = label(f"<b>{o['lo_code']}</b> &nbsp; {o['lo_text']}", None)
        lay.addWidget(text, 1)
        right = QVBoxLayout()
        right.setSpacing(3)
        right.addWidget(chip(status_text(o), status_key(o), self.ctx.hc), 0, Qt.AlignRight)
        if o.get("rec"):
            tag = ("\u2605 " if o.get("suggested") else "") + o["rec"]["action"]
            right.addWidget(label(tag, "Small", False), 0, Qt.AlignRight)
            cc.setToolTip(o["rec"]["reason"])
        elif o.get("retention_status") == "due":
            right.addWidget(label("Revision due", "Small", False), 0, Qt.AlignRight)
        lay.addLayout(right)
        for child in cc.findChildren(QLabel):
            child.setTextInteractionFlags(Qt.NoTextInteraction)
        return cc

    @staticmethod
    def _grid(widgets: list, cols: int = 3) -> QGridLayout:
        grid = QGridLayout()
        grid.setSpacing(10)
        for i, wdg in enumerate(widgets):
            grid.addWidget(wdg, i // cols, i % cols)
        for c in range(cols):
            grid.setColumnStretch(c, 1)
        return grid

    def _find(self, lo_id):
        for s in self.ov:
            for ch in s.chapters:
                for o in ch.objectives:
                    if o["lo_id"] == lo_id:
                        return s, ch, o
        return None, None, None

    def _current(self):
        strand = next((s for s in self.ov if s.name == self.sel_strand), None)
        chapter = next((c for c in (strand.chapters if strand else []) if c.topic_id == self.sel_topic), None)
        return strand, chapter

    def _header(self, g, kind: str) -> QWidget:
        """The big heading of the level you are on: the strand or chapter with its coverage and level."""
        f = QFrame()
        f.setObjectName("SourceCard")
        f.setProperty("selected", True)
        lay = QVBoxLayout(f)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(6)
        top = QHBoxLayout()
        top.addWidget(label(kind, "Small", False))
        top.addStretch(1)
        score, word = g.level
        top.addWidget(chip(word, self.LEVEL_KEY.get(word, "not_started"), self.ctx.hc))
        lay.addLayout(top)
        t = label(g.name, "H2", False)
        lay.addWidget(t)
        lay.addWidget(self._bar(g))
        extra = [f"{g.counts['mastered']} mastered" if g.counts["mastered"] else "",
                 f"{g.counts['review']} to review" if g.counts["review"] else "",
                 f"{g.due} revision due" if g.due else ""]
        lay.addWidget(label(f"<b>{g.coverage}%</b> covered - {g.started} of {g.total} objectives started"
                            + "".join(f" &middot; {x}" for x in extra if x), "Small"))
        return f

    def _set_crumbs(self, new_crumb: bool):
        clear_layout(self.crumbs)
        strand, chapter = self._current()
        subject = SUBJECT_NAMES.get(self.subj.currentData(), "")
        trail = [(subject, 0)] + ([(strand.name, 1)] if strand and self.level >= 1 else []) \
            + ([(chapter.name, 2)] if chapter and self.level >= 2 else [])
        if self.level > 0:
            self.crumbs.addWidget(button("\u2039 Back", None, lambda: self._go_level(self.level - 1),
                                         "One level up"))
            self.crumbs.addSpacing(8)
        last = None
        for i, (text, lvl) in enumerate(trail):
            if i:
                self.crumbs.addWidget(label("\u203a", "Muted", False))
            if lvl == self.level:
                last = label(f"<b>{text}</b>", "CardTitle", False)
                self.crumbs.addWidget(last)
            else:
                b = button(text, None, lambda _=False, lv=lvl: self._go_level(lv))
                b.setFlat(True)
                self.crumbs.addWidget(b)
        self.crumbs.addStretch(1)
        if new_crumb and last is not None:
            fade_in(last)

    def _fill_level(self):
        clear_layout(self.drill.body)
        strand, chapter = self._current()
        lo_id = self.lo_combo.currentData()
        if self.level == 0 or not strand:
            self.level = 0
            self.drill.body.addWidget(label("Choose a strand to see its chapters.", "Muted"))
            self.drill.body.addLayout(self._grid(
                [self._group_card(s, False, lambda n=s.name: self._pick_strand(n)) for s in self.ov]))
        elif self.level == 1 or not chapter:
            self.level = 1
            self.drill.body.addWidget(self._header(strand, "Strand"))
            self.drill.body.addWidget(label(f"Chapters in {strand.name} - choose one to see its objectives.", "Muted"))
            self.drill.body.addLayout(self._grid(
                [self._group_card(c, False, lambda t=c.topic_id: self._pick_chapter(t)) for c in strand.chapters]))
        else:
            self.drill.body.addWidget(self._header(chapter, f"Chapter in {strand.name}"))
            self.drill.body.addWidget(label("Choose an objective - it is then set in the Session box below.", "Muted"))
            for o in chapter.objectives:
                self.drill.body.addWidget(self._lo_card(o, o["lo_id"] == lo_id))

    def _render_cards(self, direction: int = 0):
        self._set_crumbs(new_crumb=direction > 0)
        self.drill.change(self._fill_level, direction)
        clear_layout(self.suggest_row)
        if self.recs:
            self.suggest_row.addWidget(label("<b>Suggested next:</b>", None, False))
            for r in self.recs[:3]:
                b = button(f"{r['action']} - {r['lo_code']}", None,
                           lambda _=False, oid=r["lo_id"]: self._select_lo(oid, set_type=True, open_level=True),
                           r["reason"])
                self.suggest_row.addWidget(b)
            self.suggest_row.addStretch(1)

    def _go_level(self, level: int):
        old = self.level
        self.level = max(0, min(level, 2))
        self._render_cards(direction=(1 if self.level > old else -1 if self.level < old else 0))

    def _pick_strand(self, name: str):
        self.sel_strand = name
        self.sel_topic = None
        self._go_level(1)

    def _pick_chapter(self, topic_id: int):
        self.sel_topic = topic_id
        self._go_level(2)

    def _select_lo(self, lo_id, set_type: bool = False, open_level: bool = False):
        s, ch, o = self._find(lo_id)
        if not o:
            return
        self.lo_combo.blockSignals(True)
        self.lo_combo.setCurrentIndex(max(0, self.lo_combo.findData(lo_id)))
        self.lo_combo.blockSignals(False)
        if set_type:
            self.type_combo.setCurrentIndex(max(0, self.type_combo.findData(o["session_type"])))
        moved = (s.name, ch.topic_id) != (self.sel_strand, self.sel_topic)
        self.sel_strand, self.sel_topic = s.name, ch.topic_id
        if open_level or (self.level == 2 and moved):
            old = self.level
            self.level = 2
            self._render_cards(direction=1 if old < 2 or moved else 0)
        elif self.level == 2:
            self._render_cards()             # just re-mark the chosen objective
        self._lo_changed(render=False)

    def _load_choices(self, lo_id: int | None = None):
        db = self.ctx.db
        code = self.subj.currentData()
        for c, b in self.subj_btns.items():
            b.setChecked(c == code)
        self.recs = pathway.recommend(db, code)
        self.ov = chapters.overview(db, code)
        self.lo_combo.blockSignals(True)
        self.lo_combo.clear()
        for s in self.ov:
            for ch in s.chapters:
                for o in ch.objectives:
                    self.lo_combo.addItem(f"{o['lo_code']} - {o['lo_text'][:80]}  [{status_text(o)}]", o["lo_id"])
        self.lo_combo.blockSignals(False)
        prov = (self.ctx.settings.get("providers") or {}).get(code, "chatgpt")
        self.provider.setCurrentIndex(max(0, self.provider.findData(prov)))
        # Start at the strands (nothing else shown) with the top suggestion ready in the Session box; an
        # objective asked for (Home plan, Objectives tab) opens straight at its chapter.
        target = lo_id or (self.recs[0]["lo_id"] if self.recs else None)
        if target is None and self.ov:
            target = self.ov[0].objectives[0]["lo_id"]
        self.level = 0
        self.sel_strand = self.sel_topic = None
        if target is not None:
            self._select_lo(target, set_type=True, open_level=bool(lo_id))
        if not lo_id:
            self._render_cards()
            self._lo_changed(render=False)
        clear_layout(self.wb_box)
        warns = sessions.wellbeing_warnings(db, self.ctx.settings)
        if warns:
            self.wb_box.addWidget(banner("<b>Wellbeing check:</b> " + " ".join(warns) +
                                         " Rest and breaks are part of the plan; you can still continue if you choose.", "warn"))

    def _lo_changed(self, *_, render: bool = True):
        clear_layout(self.gap_box)
        lo_id = self.lo_combo.currentData()
        if lo_id is None:
            return
        if render and self.ov:
            # chosen from the list: open its chapter, so the cards show where it belongs
            self._select_lo(lo_id, set_type=True, open_level=True)
            return
        o = curriculum.objective(self.ctx.db, lo_id=lo_id)
        qs = repository.items_for_lo(self.ctx.db, self.ctx.settings, o["lo_code"], ("question",))
        if not qs:
            self.gap_box.addWidget(banner(
                f"No example questions are linked to {o['lo_code']} yet. The AI tutor still writes new questions, but "
                "without examples it has less to go on for the Cambridge style.", "info"))
        prereqs = repository.prerequisites_for(self.ctx.db, o["lo_code"], verified_only=True)
        weak = []
        for p in prereqs:
            po = curriculum.objective(self.ctx.db, lo_code=p["prerequisite_lo_code"])
            if po and (po.get("status") in ("not_started", "needs_review", "introduced")):
                weak.append(po["lo_code"])
        if weak:
            self.gap_box.addWidget(banner(f"Known prerequisite gaps: {', '.join(weak)}. You can still continue.", "warn"))

    def _top_rec(self):
        return self.recs[0] if self.recs else None

    def _create(self):
        db = self.ctx.db
        lo_id = self.lo_combo.currentData()
        if lo_id is None:
            warn(self, "No objective", "There are no objectives for this subject yet.")
            return
        warns = sessions.wellbeing_warnings(db, self.ctx.settings)
        if warns and not ask(self, "Wellbeing check", "\n".join(warns) + "\n\nStart a session anyway?", "Start anyway",
                             "Not now"):
            return
        stype = self.type_combo.currentData()
        rec = next((r for r in self.recs if r["lo_id"] == lo_id), None)
        top = self._top_rec()
        subject = self.subj.currentData()
        plan = default_plan(subject, stype)
        spec = dict(ENGLISH_SPEC_DEFAULT) if subject == "ENG" else None
        reason = rec["reason"] if rec else "Chosen by the student."
        try:
            self.session_id = sessions.create_session(db, subject, stype, [lo_id],
                                                      LESSON_PROVIDER if self.lessons else self.provider.currentData(), plan,
                                                      spec, reason, recommended=bool(top and top["lo_id"] == lo_id))
            pathway.record_choice(db, curriculum.get_student(db)["student_id"], subject, top, lo_id,
                                  self.skip_reason.text().strip() or "No reason given")
        except Exception as exc:
            show_error(self, "The session could not be created.", exc)
            return
        self.skip_reason.clear()
        self._fill_plan()
        self.go(1)
        self.ctx.notify("session")

    # ------------------------------------------------------------- step 2
    def _build_plan(self):
        w = QWidget()
        v = QVBoxLayout(w)
        self.plan_head = label("", "H2")
        v.addWidget(self.plan_head)
        v.addWidget(label("A short plan of about 45 minutes. Untick an activity to skip it, change minutes, or move it up and "
                          "down. Changes are recorded as deviations; the session can finish earlier or run longer.", "Muted"))
        self.plan_table = Table(["Do", "Activity", "Minutes", "Purpose"], stretch=3)
        self.plan_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.plan_table.setMinimumHeight(280)
        v.addWidget(self.plan_table)
        self.plan_total = label("", "Muted")
        v.addLayout(hrow(button("Move up", None, lambda: self._move(-1)), button("Move down", None, lambda: self._move(1)),
                         None, self.plan_total))
        self.eng_box = QWidget()
        ev = QVBoxLayout(self.eng_box)
        ev.setContentsMargins(0, 0, 0, 0)
        f, lay = card("Text specification for original English passages")
        lay.addWidget(label("The tutor will write new texts for this session rather than reproduce textbook passages.", "Small"))
        self.eng_form = QFormLayout()
        self.eng_fields = {}
        for k in ENGLISH_SPEC_DEFAULT:
            e = QLineEdit()
            self.eng_fields[k] = e
            self.eng_form.addRow(k.replace("_", " ").capitalize(), e)
        lay.addLayout(self.eng_form)
        ev.addWidget(f)
        v.addWidget(self.eng_box)
        v.addLayout(hrow(button("Back", None, self._back_to_choose), None,
                         button("Next: generate the prompt", "Primary", self._to_prompt)))
        v.addStretch(1)
        self.stack.addWidget(w)

    def _fill_plan(self):
        s = sessions.get_session(self.ctx.db, self.session_id)
        self.plan_head.setText(f"{s['session_ref']} - {s['subject_name']}: "
                               f"{', '.join(o['lo_code'] for o in s['objectives'])} ({SESSION_TYPES[s['session_type']].split(' - ')[0]})")
        self.plan = s["plan"]
        self._render_plan()
        is_eng = s["subject_code"] == "ENG"
        self.eng_box.setVisible(is_eng)
        if is_eng:
            spec = json.loads(s.get("english_spec_json") or "{}") or ENGLISH_SPEC_DEFAULT
            for k, e in self.eng_fields.items():
                e.setText(spec.get(k, ""))

    def _render_plan(self):
        t = self.plan_table
        t.setRowCount(len(self.plan))
        for r, a in enumerate(self.plan):
            cb = QCheckBox()
            cb.setChecked(not a.get("skip"))
            cb.toggled.connect(lambda on, i=r: self._set(i, "skip", not on))
            t.setCellWidget(r, 0, cb)
            t.setItem(r, 1, QTableWidgetItem(f"{a['id']}  {a['title']}"))
            sp = QSpinBox()
            sp.setRange(1, 90)
            sp.setValue(int(a["minutes"]))
            sp.valueChanged.connect(lambda val, i=r: self._set(i, "minutes", val))
            t.setCellWidget(r, 2, sp)
            t.setItem(r, 3, QTableWidgetItem(a["purpose"]))
        t.resizeRowsToContents()
        self._update_total()

    def _set(self, i, k, v):
        self.plan[i][k] = v
        self._update_total()

    def _update_total(self):
        total = sum(a["minutes"] for a in self.plan if not a.get("skip"))
        self.plan_total.setText(f"Planned: about {total} minutes")

    def _move(self, d):
        r = self.plan_table.currentRow()
        j = r + d
        if r < 0 or j < 0 or j >= len(self.plan):
            return
        self.plan[r], self.plan[j] = self.plan[j], self.plan[r]
        self._render_plan()
        self.plan_table.selectRow(j)

    def _back_to_choose(self):
        if ask(self, "Go back", "Going back to change the objective, subject or tutor leaves this prepared session "
                                "unfinished and starts a new one. Continue?", "Go back"):
            sessions.abandon_session(self.ctx.db, self.session_id)
            self.session_id = None
            self._load_choices()
            self.go(0)
            self.ctx.notify()

    def _to_prompt(self):
        spec = {k: e.text() for k, e in self.eng_fields.items()} if self.eng_box.isVisible() else None
        sessions.update_plan(self.ctx.db, self.session_id, self.plan, spec)
        if self.lessons:
            self._open_lesson()
            return
        self._regen()
        self.go(2)

    # ---------------------------------------------------------- 0.18.0: the lesson screen (CamJr, paid)
    def _open_lesson(self):
        sessions.mark_started(self.ctx.db, self.session_id)
        self.go(LESSON_PAGE)
        self.lesson.open(self.session_id)
        self.ctx.notify("session")

    def _lesson_finished(self, res):
        """The tutor wrote the report and the app's checker has answered: summary when accepted, otherwise the report
        step shows what needs fixing (and the provisional route once the retries are used up)."""
        draft = sessions.get_draft(self.ctx.db, self.session_id)        # an accepted report clears its draft
        self.report_text.setPlainText((draft or {}).get("report_text") or "")
        self._handle(res)
        if not res.accepted and not res.already:
            self._prep_report()
            self.go(3)

    # ------------------------------------------------------------- step 3
    def _build_prompt(self):
        w = QWidget()
        v = QVBoxLayout(w)
        self.prompt_head = label("", "H2")
        v.addWidget(self.prompt_head)
        v.addWidget(banner("<b>How this works:</b> 1) Copy the prompt. 2) Open your AI tutor and paste it into a <i>new</i> chat. "
                           "3) Work through the session there. 4) When you finish (or type END SESSION), the tutor writes a "
                           "report - copy all of it and paste it in the next step. The app never sends anything itself; "
                           "whatever you paste into an AI website is covered by that provider's terms and privacy settings.",
                           "info"))
        self.prompt_meta = label("", "Muted")
        v.addWidget(self.prompt_meta)
        # v0.3.2: original pages (with their diagrams) cut into a PDF to attach to the AI chat.
        self.attach_box = QCheckBox("Attach original pages (diagrams, graphs, tables) as a PDF")
        self.attach_box.setChecked(bool(self.ctx.settings.get("attach_pages", True)))
        self.attach_box.toggled.connect(self._attach_toggled)
        self.attach_frame = banner("", "ok", button("Show file", None, self._show_pack,
                                                    "Opens the folder with the PDF selected - drag it into the AI chat"))
        self.attach_label = self.attach_frame.findChild(QLabel)
        self.attach_frame.setVisible(False)
        v.addWidget(self.attach_box)
        v.addWidget(self.attach_frame)
        row = QHBoxLayout()
        self.included = QListWidget()
        self.included.setMaximumHeight(120)
        self.omitted = QListWidget()
        self.omitted.setMaximumHeight(120)
        c1 = QVBoxLayout()
        c1.addWidget(label("<b>Included</b> - select one and click 'Leave out selected' to remove it"))
        c1.addWidget(self.included)
        c2 = QVBoxLayout()
        c2.addWidget(label("<b>Left out</b> and why"))
        c2.addWidget(self.omitted)
        row.addLayout(c1, 1)
        row.addLayout(c2, 1)
        v.addLayout(row)
        self.limit = QSpinBox()
        self.limit.setRange(4000, 200000)
        self.limit.setSingleStep(5000)
        self.limit.setValue(int(self.ctx.settings.get("prompt_char_limit", 30000)))
        v.addLayout(hrow(button("Leave out selected", None, self._exclude), button("Put everything back", None, self._include_all),
                         QLabel("Length limit (characters):"), self.limit, button("Regenerate", None, self._regen), None))
        self.prompt_text = QPlainTextEdit()
        self.prompt_text.setReadOnly(True)
        self.prompt_text.setMinimumHeight(300)
        v.addWidget(self.prompt_text, 1)
        # v0.3.0: one click copies the prompt, opens the AI website and moves on to the report step.
        self.open_btn = button("Copy prompt && open AI", "Primary", self._copy_and_open,
                               "Copies the prompt, opens the AI website in your browser and moves to the report step. "
                               "Paste with Ctrl+V into a new chat.")
        v.addLayout(hrow(button("Back", None, lambda: self.go(1)), None,
                         button("Copy prompt only", None, self._copy_prompt),
                         button("Skip to report", None, self._to_report), self.open_btn))
        self.stack.addWidget(w)

    def _regen(self):
        try:
            self.build = sessions.generate_prompt(self.ctx.db, self.ctx.settings, self.session_id, self.excluded,
                                                  self.limit.value(), paths=self.ctx.paths,
                                                  with_pages=self.attach_box.isChecked())
            sessions.save_prompt(self.ctx.db, self.session_id, self.build)
        except Exception as exc:
            show_error(self, "The prompt could not be generated.", exc)
            return
        s = sessions.get_session(self.ctx.db, self.session_id)
        pname = PROVIDERS[s["provider"]]["name"]
        self.prompt_head.setText(f"Prompt for {pname} - {s['session_ref']}")
        self.open_btn.setText(f"Copy prompt && open {pname}")
        self.prompt_text.setPlainText(self.build.text)
        nq = sum(1 for i in self.build.included if i["kind"] == "repository question")
        self.prompt_meta.setText(f"{self.build.chars:,} characters - {nq} example question(s) as context - template "
                                 f"{self.build.template_version}. The exact prompt is saved with the session.")
        self._show_pack_status()
        self.included.clear()
        for i in self.build.included:
            it = QListWidgetItem(f"{i['kind']}: {i['ref']} ({i.get('status') or ''})")
            it.setData(Qt.UserRole, i["ref"])
            self.included.addItem(it)
        self.omitted.clear()
        for o in self.build.omitted:
            self.omitted.addItem(f"{o['kind']}: {o['ref']} - {o['reason']}")
        for ref in sorted(self.excluded):
            self.omitted.addItem(f"{ref} - left out by you")

    def _attach_toggled(self, on: bool):
        self.ctx.settings.set("attach_pages", bool(on))
        if self.session_id:
            self._regen()

    def _pack(self):
        return getattr(getattr(self, "build", None), "pack", None)

    def _show_pack_status(self):
        pack = self._pack()
        if pack is not None and pack.path:
            extra = ("<br>" + "<br>".join(pack.notes)) if pack.notes else ""
            self.attach_label.setText(f"<b>Attach this file to the chat:</b> {pack.path.name} - {pack.page_count} original "
                                      f"page(s): {pack.summary}. The prompt tells the tutor to expect it.{extra}")
            self.attach_frame.setVisible(True)
        else:
            self.attach_frame.setVisible(False)
            if self.attach_box.isChecked() and pack is not None and pack.notes:
                self.prompt_meta.setText(self.prompt_meta.text() + "<br>" + "<br>".join(pack.notes))

    def _show_pack(self):
        pack = self._pack()
        if pack is None or not pack.path or not pack.path.exists():
            return
        import subprocess
        import sys
        if sys.platform == "win32":
            subprocess.Popen(f'explorer /select,"{pack.path}"')  # noqa: S602,S607 - opens the folder, file selected
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(pack.path.parent)))

    def _exclude(self):
        it = self.included.currentItem()
        if it:
            self.excluded.add(it.data(Qt.UserRole))
            self._regen()

    def _include_all(self):
        self.excluded.clear()
        self._regen()

    def _copy_prompt(self):
        copy_to_clipboard(self.prompt_text.toPlainText())
        sessions.mark_started(self.ctx.db, self.session_id)
        self.ctx.notify("session")
        self.prompt_meta.setText(self.prompt_meta.text().split(" Copied")[0] + " Copied to the clipboard.")

    def _open_provider(self):
        s = sessions.get_session(self.ctx.db, self.session_id)
        QDesktopServices.openUrl(QUrl(PROVIDERS[s["provider"]]["url"]))
        sessions.mark_started(self.ctx.db, self.session_id)

    def _copy_and_open(self):
        self._copy_prompt()
        self._open_provider()
        self._to_report()
        s = sessions.get_session(self.ctx.db, self.session_id)
        pname = PROVIDERS[s["provider"]]["name"]
        pack = self._pack()
        attach = (f" Then drag <b>{pack.path.name}</b> (the original pages) into the chat - press <i>Show file</i>."
                  if pack is not None and pack.path else "")
        self.report_hint.setText(f"The prompt is copied and {pname} is opening in your browser - paste it into a new chat "
                                 f"with <b>Ctrl+V</b>.{attach} When the session is finished, copy the tutor's whole report "
                                 "and press <b>Paste report &amp; check</b> below.")
        self.report_show_file.setVisible(bool(attach))
        self.report_hint_frame.setVisible(True)

    def _to_report(self):
        sessions.mark_started(self.ctx.db, self.session_id)
        self._prep_report()
        self.go(3)

    # ------------------------------------------------------------- step 4
    def _build_report(self):
        w = QWidget()
        v = QVBoxLayout(w)
        self.report_head = label("", "H2")
        v.addWidget(self.report_head)
        self.report_show_file = button("Show file", None, self._show_pack)
        self.report_hint_frame = banner("", "info", self.report_show_file)
        self.report_hint = self.report_hint_frame.findChild(QLabel)
        self.report_hint_frame.setVisible(False)
        v.addWidget(self.report_hint_frame)
        # Shown when the clipboard already holds this session's report (checked when the app is reactivated).
        self.clip_bar = banner("A report for this session is on the clipboard.", "ok",
                               button("Paste report && check", "Primary", self._paste_and_check))
        self.clip_bar.setVisible(False)
        v.addWidget(self.clip_bar)
        v.addWidget(label("Copy the tutor's whole final message (everything it wrote is fine - the app finds the report "
                          "inside) and press <b>Paste report &amp; check</b>. You can also paste into the box yourself, or "
                          "use the guided form. Your paste is saved automatically.", "Muted"))
        v.addLayout(hrow(button("Paste report && check", "Primary", self._paste_and_check,
                                "Takes the report from the clipboard, puts it in the box and checks it straight away."),
                         None, button("Copy prompt again", None, self._copy_prompt),
                         button("Open AI website", None, self._open_provider)))
        self.report_text = QPlainTextEdit()
        self.report_text.setPlaceholderText("...or paste the session report here yourself (Ctrl+V)")
        self.report_text.setMinimumHeight(220)
        v.addWidget(self.report_text)
        self.demo_btn = button("Insert sample report (demo)", None, self._sample)
        v.addLayout(hrow(button("Back to prompt", None, lambda: self.go(2)), self.demo_btn, None,
                         button("Use guided form", None, self._guided),
                         button("Check and submit", None, self._submit)))
        v.addLayout(hrow(label("No report yet? You can end the session now and upload its report later from Home or "
                               "Session history.", "Small"), None,
                         button("End session - upload report later", None, self._end_later)))
        self.result_box = QVBoxLayout()
        v.addLayout(self.result_box)
        v.addStretch(1)
        self.stack.addWidget(w)

    def _prep_report(self):
        s = sessions.get_session(self.ctx.db, self.session_id)
        self.report_head.setText(f"Report for {s['session_ref']} ({PROVIDERS[s['provider']]['name']})")
        d = sessions.get_draft(self.ctx.db, self.session_id)
        if d and d.get("report_text") and not self.report_text.toPlainText().strip():
            self.report_text.setPlainText(d["report_text"])
        self.demo_btn.setVisible(self.ctx.db.demo)
        self.report_hint_frame.setVisible(False)
        clear_layout(self.result_box)
        self.check_clipboard()

    def _paste_and_check(self):
        text = QGuiApplication.clipboard().text() or ""
        if not text.strip():
            warn(self, "Nothing to paste", "The clipboard is empty. In the AI chat, copy the tutor's whole report first "
                                           "(it contains the session reference), then press this button again.")
            return
        self.clip_bar.setVisible(False)
        self.report_text.setPlainText(text)
        self._submit()

    def clipboard_has_report(self) -> bool:
        """True if we're waiting for a report and the clipboard holds one for this session."""
        if not self.session_id or self.stack.currentIndex() != 3 or self.report_text.toPlainText().strip():
            return False
        try:
            ref = sessions.get_session(self.ctx.db, self.session_id)["session_ref"]
        except Exception:
            return False
        text = QGuiApplication.clipboard().text() or ""
        return bool(ref) and ref in text and "{" in text

    def check_clipboard(self):
        self.clip_bar.setVisible(self.clipboard_has_report())

    def _autosave(self):
        if self.session_id and self.stack.currentIndex() == 3:
            txt = self.report_text.toPlainText()
            if txt.strip():
                try:
                    sessions.save_draft(self.ctx.db, self.session_id, {"step": 3}, txt)
                except Exception:
                    pass

    def _end_later(self):
        if not self.session_id:
            return
        if not ask(self, "End session without report", "End this session now and upload its report later?\n\n"
                                                        "Nothing from it counts until the report is uploaded. Keep the AI "
                                                        "chat open or saved so you can copy the report from it later. The "
                                                        "session will be listed on Home and in Session history.",
                   "End session"):
            return
        try:
            sessions.save_draft(self.ctx.db, self.session_id, {"step": 3}, self.report_text.toPlainText() or None)
            sessions.end_without_report(self.ctx.db, self.session_id)
        except Exception as exc:
            show_error(self, "The session could not be ended.", exc)
            return
        ref = sessions.get_session(self.ctx.db, self.session_id)["session_ref"]
        self.session_id = None
        self.report_text.clear()
        info(self, "Session ended", f"Session {ref} was ended without a report. Upload the report later from Home or "
                                    "Session history.")
        self.ctx.notify("session")
        self.ctx.navigate.emit("home", None)

    def _sample(self):
        self.report_text.setPlainText(demo.sample_report(self.ctx.db, self.session_id, "good"))

    def _guided(self):
        s = sessions.get_session(self.ctx.db, self.session_id)
        d = GuidedReportDialog(self, s)
        if d.exec():
            self._handle(sessions.submit_report(self.ctx.db, self.ctx.settings, self.session_id, "", "guided_form", d.value()))

    def _submit(self):
        txt = self.report_text.toPlainText()
        sessions.save_draft(self.ctx.db, self.session_id, {"step": 3}, txt)
        try:
            res = sessions.submit_report(self.ctx.db, self.ctx.settings, self.session_id, txt)
        except Exception as exc:
            show_error(self, "The report could not be processed. Your paste is saved.", exc)
            return
        self._handle(res)

    def _handle(self, res):
        clear_layout(self.result_box)
        if res.accepted:
            self.ctx.notify("evidence")
            self._show_summary(res.session_summary)
            return
        if res.already:
            self.result_box.addWidget(banner(res.message, "info"))
            return
        self.result_box.addWidget(banner(f"<b>Not accepted yet.</b> {res.message}", "err"))
        if res.validation:
            f, lay = card("What needs fixing")
            for i in res.validation.issues:
                if i.severity == "warning" and len(res.validation.issues) > 12:
                    continue
                mark = {"error": "Must fix", "flag": "Will need review", "warning": "Note"}[i.severity]
                lay.addWidget(label(f"<b>{mark}</b> - {i.path or 'report'}: {i.message}"))
            self.result_box.addWidget(f)
        if res.correction_prompt:
            f, lay = card("Correction request for the AI tutor")
            lay.addWidget(label("Copy this into the same AI chat. It will reply with a corrected report - paste that above "
                                f"and submit again. Attempts left: {res.retries_left}.", "Muted"))
            ed = QPlainTextEdit(res.correction_prompt)
            ed.setReadOnly(True)
            ed.setMaximumHeight(160)
            lay.addWidget(ed)
            lay.addLayout(hrow(None, button("Copy correction request", "Primary",
                                            lambda: copy_to_clipboard(res.correction_prompt))))
            self.result_box.addWidget(f)
        if res.retries_left == 0:
            self.result_box.addWidget(banner(
                "The correction limit has been reached. You can save the usable parts as provisional evidence (it won't "
                "count until reviewed) and send the report to the Report Issues queue, so learning can continue.", "warn",
                button("Save usable parts as provisional", "Primary", self._provisional)))

    def _provisional(self):
        try:
            summary = sessions.accept_provisional(self.ctx.db, self.session_id)
        except Exception as exc:
            show_error(self, "The provisional evidence could not be saved.", exc)
            return
        self.ctx.notify("evidence")
        if "objectives" in summary:
            self._show_summary(summary)
        else:
            info(self, "Sent for review", "The report could not be read at all; it has been added to the Report Issues queue.")
            self.go(4)

    # ------------------------------------------------------------- step 5
    def _build_summary(self):
        w = QWidget()
        self.sum_v = QVBoxLayout(w)
        self.sum_dyn = QVBoxLayout()
        self.sum_v.addLayout(self.sum_dyn)
        self.sum_v.addLayout(hrow(None, button("Back to Home", None, lambda: self.ctx.navigate.emit("home", None)),
                                  button("Start another session", "Primary",
                                         lambda: self.open_with({"subject": self.subj.currentData()}))))
        self.sum_v.addStretch(1)
        self.stack.addWidget(w)

    def _show_summary(self, s: dict):
        clear_layout(self.sum_dyn)
        self.sum_dyn.addWidget(label(f"Session {s['session_ref']} - {s['status']}", "H2"))
        if s["status"] == "partial":
            self.sum_dyn.addWidget(banner("Some planned activities were not finished, or evidence was saved provisionally. "
                                          "The session is marked partial; valid evidence is kept.", "warn"))
        f, lay = card("What was practised")
        lay.addWidget(label(s.get("practised") or "-"))
        lay.addWidget(label(f"<b>Strengths:</b> {s.get('strengths') or '-'}"))
        lay.addWidget(label(f"<b>Remaining gaps:</b> {s.get('gaps') or '-'}"))
        lay.addWidget(label(f"Time: {s['minutes']} min ({(s.get('time_basis') or '').replace('_', ' ')})", "Small"))
        self.sum_dyn.addWidget(f)
        for o in s["objectives"]:
            f, lay = card(o["lo_code"])
            lay.addWidget(label(o["lo_text"], "Muted"))
            if o["pct"] is None:
                lay.addWidget(label("No accepted marks for this objective in this session."))
            else:
                band = ("below 60%: the app will plan a revisit of the gaps" if o["pct"] < 60 else
                        "60-79%: targeted practice is next" if o["pct"] < 80 else
                        "80% or above: provisional understanding")
                lay.addWidget(label(f"<b>{o['awarded']:g} / {o['available']:g} marks = {o['pct']:.0f}%</b> ({band}). "
                                    f"{o['independent']} independent item(s)."))
            if o["pending"]:
                lay.addWidget(label(f"{o['pending']} item(s) are waiting for review and are not counted yet.", "Muted"))
            lay.addWidget(label(f"Status now: <b>{status_text({'status': o['status'], 'mastery_stage': o['mastery']})}</b>. "
                                f"{o.get('status_reason') or ''}"))
            lay.addWidget(label("These are learning indicators, not official Cambridge grades.", "Small"))
            self.sum_dyn.addWidget(f)
        subj = sessions.get_session(self.ctx.db, self.session_id)["subject_code"]
        recs = pathway.recommend(self.ctx.db, subj, limit=1)
        if recs:
            self.sum_dyn.addWidget(banner(f"<b>Recommended next:</b> {recs[0]['action']} - {recs[0]['lo_code']}. "
                                          f"{recs[0]['reason']}", "info"))
        for i in s["issues"]:
            self.sum_dyn.addWidget(banner(i["description"], "warn"))
        self.report_text.clear()
        self.go(4)

    # --------------------------------------------------------------- resume
    def resume(self, session_id: int):
        s = sessions.get_session(self.ctx.db, session_id)
        if s["status"] not in sessions.OPEN_STATUSES:
            info(self, "Session closed", "This session is no longer open.")
            return
        self.session_id = session_id
        self.excluded = set()
        self.subj.blockSignals(True)
        self.subj.setCurrentIndex(max(0, self.subj.findData(s["subject_code"])))
        self.subj.blockSignals(False)
        self._fill_plan()
        if self.lessons:
            if sessions.get_draft(self.ctx.db, session_id) and s["status"] != "prepared":
                self._open_lesson()
            else:
                self.go(1)
            return
        p = sessions.latest_prompt(self.ctx.db, session_id)
        if not p:
            self.go(1)
            return
        self.build = None
        self.prompt_text.setPlainText(p["prompt_text"])
        self.prompt_head.setText(f"Prompt for {PROVIDERS[s['provider']]['name']} - {s['session_ref']} (saved)")
        self.open_btn.setText(f"Open {PROVIDERS[s['provider']]['name']}")
        self.report_text.clear()
        self._prep_report()
        self.go(3 if s["status"] in ("in_progress", "awaiting_report") else 2)

    def has_open_session(self) -> bool:
        if not self.session_id:
            return False
        try:
            return sessions.get_session(self.ctx.db, self.session_id)["status"] in sessions.OPEN_STATUSES
        except Exception:
            return False

    def save_now(self):
        if self.session_id:
            sessions.save_draft(self.ctx.db, self.session_id, {"step": self.stack.currentIndex()},
                                self.report_text.toPlainText() or None)
