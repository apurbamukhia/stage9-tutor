"""Progress section: Progress report, Session history and Parent/teacher overview."""
from __future__ import annotations

import json
from datetime import date, timedelta

from PySide6.QtCore import QMarginsF, QSizeF
from PySide6.QtGui import QPageSize, QPdfWriter, QTextDocument
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFrame, QGridLayout,
                               QHBoxLayout, QLineEdit, QMenu, QPlainTextEdit, QSizePolicy, QTabWidget, QVBoxLayout,
                               QWidget)

from app.config import PROVIDERS, SUBJECT_NAMES, SUBJECTS
from app.core import curriculum, export, pathway, scoring, sessions
from app.ui import theme
from app.ui.pages_learn import HomePage, ObjectiveDialog, SessionPage
from app.ui.widgets import (AppContext, Page, SegmentBar, Segmented, Table, TextDialog, banner, button, card, chip,
                            clear_layout, empty_state, hrow, info, label, legend_dot, panel, show_error, stat,
                            status_text, subject_dot)


def subject_combo(all_label="All subjects") -> QComboBox:
    c = QComboBox()
    c.addItem(all_label, None)
    for code, name, _ in SUBJECTS:
        c.addItem(name, code)
    return c


def html_to_pdf(html: str, path: str) -> None:
    doc = QTextDocument()
    doc.setHtml(html)
    w = QPdfWriter(path)
    w.setPageSize(QPageSize(QPageSize.A4))
    w.setResolution(110)
    w.setPageMargins(QMarginsF(15, 15, 15, 15))
    doc.setPageSize(QSizeF(w.width(), w.height()))
    doc.print_(w)


def measure_card(title: str, big: str, lines: list[str]) -> QWidget:
    f, lay = card()
    lay.addWidget(label(title, "Muted"))
    lay.addWidget(label(big, "BigNum"))
    for ln in lines:
        lay.addWidget(label(ln, "Small"))
    f.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
    return f


# ================================================================ PROGRESS
SUBJECT_SEG = [("All subjects", None)] + [(n, c) for c, n, _ in SUBJECTS]


class ProgressPage(Page):
    """v0.7.0: headline numbers, then progress by strand, then every objective."""

    def __init__(self, ctx: AppContext):
        super().__init__(ctx, "Progress", "Based on accepted evidence only. Coverage, mastery and revision are kept "
                                          "separate, never blended into one score.")
        exp = button("Export", None, None, "Printable report, PDF or CSV")
        menu = QMenu(exp)
        menu.addAction("View printable report", self._view)
        menu.addAction("Save as PDF...", self._pdf)
        menu.addAction("Save as CSV...", self._csv)
        exp.setMenu(menu)
        self.header_actions.addWidget(exp)
        self.seg = Segmented(SUBJECT_SEG)
        self.seg.changed.connect(lambda _v: self.refresh())
        self.body.addLayout(hrow(self.seg, None))
        self.dyn = QVBoxLayout()
        self.dyn.setSpacing(16)
        self.body.addLayout(self.dyn)
        self.bloom = QCheckBox("Show Bloom's levels")
        self.bloom.setToolTip("Remember, Understand, Apply, Analyse, Evaluate, Create. A dash means not assessed yet, "
                              "not zero.")
        self.bloom.toggled.connect(self._bloom_cols)
        f, lay = panel("All objectives", self.bloom)
        lay.addWidget(label("Double-click an objective for its evidence.", "Small"))
        self.table = Table(["Code", "Objective", "Strand", "Status", "Latest", "Rem.", "Und.", "App.", "Ana.", "Eval.",
                            "Cre."], stretch=1)
        self.table.setMinimumHeight(380)
        self.table.doubleClicked.connect(self._open)
        lay.addWidget(self.table)
        self.objectives_panel = f
        self.body.addWidget(f)
        self._bloom_cols(False)

    @property
    def subject(self):            # kept for exports and older callers
        class _S:
            def __init__(s, v):
                s.v = v

            def currentData(s):
                return s.v
        return _S(self.seg.value())

    def _bloom_cols(self, on: bool):
        for c in range(5, 11):
            self.table.setColumnHidden(c, not on)

    def refresh(self):
        from app.core import chapters
        clear_layout(self.dyn)
        db = self.ctx.db
        st = curriculum.get_student(db)
        code = self.seg.value()
        s = scoring.summary(db, st["student_id"], code)
        if not s["required_total"]:
            self.dyn.addWidget(empty_state("No objectives yet", "Load the curriculum in Library > Curriculum to see "
                                           "progress here.", None, "progress"))
            self.objectives_panel.setVisible(False)
            return
        self.objectives_panel.setVisible(True)
        bs = s["by_status"]
        f, lay = panel()
        row = QHBoxLayout()
        row.setSpacing(28)
        weak_obs = sum(1 for w in s["weaknesses"] if w["diagnosis_status"] == "observed")
        tiles = [
            stat(f"{s['started']} of {s['required_total']}", "objectives started",
                 f"Not started {bs['not_started']}, introduced {bs['introduced']}, practising {bs['practising']}, "
                 f"demonstrated {bs['demonstrated_understanding']}, needs review {bs['needs_review']}"),
            stat(str(s["confirmed"]), f"mastery confirmed, {s['provisional']} provisional",
                 f"{s['assessed']} objectives assessed so far; {s['required_total'] - s['assessed']} not yet assessed. "
                 "Provisional means 80% or more once; confirmed needs a later check."),
            stat(str(s["retention_due"]), "revision checks due",
                 f"{s['retained']} retained after a later check, {s['declined']} declined (review planned), "
                 f"{s['ever_confirmed']} ever confirmed"),
            stat(str(len(s["weaknesses"])), "open difficulties",
                 f"{weak_obs} observed, {len(s['weaknesses']) - weak_obs} inferred or uncertain. "
                 f"{s['under_review']} objectives have evidence under review."),
        ]
        for i, t in enumerate(tiles):
            if i:
                sep = QFrame()
                sep.setFrameShape(QFrame.VLine)
                sep.setStyleSheet("color:#e3e6ec;")
                row.addWidget(sep)
            row.addWidget(t, 1)
        lay.addLayout(row)
        self.dyn.addWidget(f)
        # progress by strand (the same strands as Learn > Session)
        f, lay = panel("By strand")
        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(8)
        r = 0
        col = HomePage.BAR_HC if self.ctx.hc else HomePage.BAR
        for scode, sname, _ in SUBJECTS:
            if code and scode != code:
                continue
            strands = chapters.overview(db, scode)
            if not strands:
                continue
            if not code:
                head = QHBoxLayout()
                head.setSpacing(8)
                head.addWidget(subject_dot(scode, self.ctx.hc))
                head.addWidget(label(sname, "CardTitle", False))
                head.addStretch(1)
                w = QWidget()
                w.setLayout(head)
                grid.addWidget(w, r, 0, 1, 4)
                r += 1
            for g in strands:
                c = g.counts
                grid.addWidget(label(g.name, None, False), r, 0)
                grid.addWidget(SegmentBar([(c["mastered"], col["confirmed"]), (c["provisional"], col["provisional"]),
                                           (c["learning"], col["learning"]), (c["review"], col["review"]),
                                           (c["not_started"], col["not_started"])], height=8), r, 1)
                grid.addWidget(label(f"{g.started} of {g.total}", "Small", False), r, 2)
                word = g.level[1]
                grid.addWidget(chip(word, SessionPage.LEVEL_KEY.get(word, "not_started"), self.ctx.hc), r, 3)
                r += 1
        grid.setColumnStretch(1, 1)
        grid.setColumnMinimumWidth(0, 220)
        lay.addLayout(grid)
        legend = QHBoxLayout()
        legend.setSpacing(14)
        for k, t in (("confirmed", "mastered"), ("provisional", "provisional"), ("learning", "learning"),
                     ("review", "needs review"), ("not_started", "not started")):
            legend.addWidget(legend_dot(col[k], t))
        legend.addStretch(1)
        lay.addLayout(legend)
        self.dyn.addWidget(f)
        if s["weaknesses"]:
            f, lay = panel("Open difficulties")
            for w in s["weaknesses"][:8]:
                lay.addWidget(label(f"<b>{w.get('lo_code') or ''}</b> {w['description']} "
                                    f"<span style='color:#8a93a5'>({w['diagnosis_status']}, seen "
                                    f"{w['recurrence_count']} times)</span>"))
            self.dyn.addWidget(f)
        rows = export.progress_rows(db, code)
        objs = curriculum.objectives(db, code)
        data = []
        for r_, o in zip(rows, objs):
            b = [r_["bloom_" + k].replace("Not assessed", "-") for k in scoring.BLOOM_ORDER]
            latest = "-" if r_["latest_assessment_pct"] is None else f"{r_['latest_assessment_pct']:.0f}%"
            strand = chapters.strand_of(o["subject_code"], o["lo_code"], o.get("topic_name") or "")
            data.append([r_["lo_code"], r_["objective"], strand, status_text(o), latest] + b)
        self.table.fill(data, objs)
        self._bloom_cols(self.bloom.isChecked())

    def _open(self, *_):
        o = self.table.selected_payload()
        if o:
            ObjectiveDialog(self, self.ctx, o["lo_id"]).exec()

    def _html(self):
        return export.progress_report_html(self.ctx.db, self.seg.value())

    def _view(self):
        TextDialog(self, "Progress report", self._html(), copy=False, html=True).exec()

    def _pdf(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save PDF report", str(self.ctx.paths.exports / "stage9-progress.pdf"),
                                              "PDF (*.pdf)")
        if path:
            try:
                html_to_pdf(self._html(), path)
                info(self, "Saved", f"Report saved to {path}")
            except Exception as exc:
                show_error(self, "The PDF could not be created.", exc)

    def _csv(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save CSV", str(self.ctx.paths.exports / "stage9-progress.csv"), "CSV (*.csv)")
        if path:
            export.export(self.ctx.db, "summary", path if path.endswith(".csv") else path + ".csv", self.seg.value())
            info(self, "Saved", f"Progress table saved to {path}")


def _status_label(r: dict) -> str:
    if r.get("ended_without_report") and r["status"] == "awaiting_report":
        return "ended - report missing"
    label_ = r["status"].replace("_", " ")
    if r.get("report_attached_late") and r["status"] in ("completed", "partial"):
        label_ += " (report added later)"
    return label_


# ================================================================= HISTORY
class HistoryPage(Page):
    def __init__(self, ctx: AppContext):
        super().__init__(ctx, "Session history", "Every session, with its questions, answers, feedback and the exact "
                                                 "prompt used.", scroll=False)
        self.subject = subject_combo()
        self.status = QComboBox()
        self.status.addItem("Any status", None)
        self.status.addItem("Report missing (ended without report)", "missing_report")
        for s in ["completed", "partial", "awaiting_report", "in_progress", "prepared", "abandoned"]:
            self.status.addItem(s.replace("_", " "), s)
        self.lo = QLineEdit()
        self.lo.setPlaceholderText("Objective code")
        self.since = QLineEdit()
        self.since.setPlaceholderText("From (YYYY-MM-DD)")
        self.until = QLineEdit()
        self.until.setPlaceholderText("To (YYYY-MM-DD)")
        self.ref = QLineEdit()
        self.ref.setPlaceholderText("Session reference")
        for w in (self.subject, self.status):
            w.currentIndexChanged.connect(self.refresh)
        for w in (self.lo, self.since, self.until, self.ref):
            w.textChanged.connect(self.refresh)
        self.body.addLayout(hrow(self.subject, self.status, self.lo, self.since, self.until, self.ref))
        self.table = Table(["Reference", "Date", "Subject", "Objectives", "Type", "Tutor", "Status", "Minutes"], stretch=3)
        self.table.set_empty_text("No sessions match these filters.")
        self.table.doubleClicked.connect(self._open)
        self.body.addWidget(self.table, 1)
        self.body.addLayout(hrow(button("Delete session", "Danger", self._delete,
                                        "Deletes immediately and recalculates progress"), None,
                                 button("Upload a report and find its session...", None, lambda: self._upload(None)),
                                 button("Upload missing report...", None, self._upload_selected,
                                        "Attach the end-of-session report to the selected session"),
                                 button("Open", "Primary", self._open)))

    def refresh(self):
        rows = sessions.list_sessions(self.ctx.db, self.subject.currentData(), self.status.currentData(),
                                      self.lo.text().strip() or None, self.since.text().strip() or None,
                                      self.until.text().strip() or None, self.ref.text().strip() or None)
        self.table.fill([[r["session_ref"], self.ctx.fmt_date(r["created_at"], True), r["subject_name"], r["lo_codes"],
                          r["session_type"], PROVIDERS.get(r["provider"], {}).get("name", r["provider"]),
                          _status_label(r),
                          round((r["total_time_seconds"] or 0) / 60) if r["total_time_seconds"] else "-"] for r in rows], rows)

    def _open(self, *_):
        r = self.table.selected_payload()
        if r:
            SessionDialog(self, self.ctx, r["session_id"]).exec()

    def _upload(self, sid):
        from app.ui.late_report import LateReportDialog
        d = LateReportDialog(self, self.ctx, sid)
        d.exec()
        self.refresh()

    def _upload_selected(self):
        r = self.table.selected_payload()
        if not r:
            info(self, "Choose a session", "Select the session in the table first (tip: filter by 'Report missing').")
            return
        ok, why = sessions.can_attach_report(self.ctx.db, r["session_id"])
        if not ok:
            info(self, "Already has a report", why)
            return
        self._upload(r["session_id"])

    def _delete(self):
        r = self.table.selected_payload()
        if not r:
            return
        # Decision 168A: delete immediately without a warning prompt.
        try:
            sessions.delete_session(self.ctx.db, r["session_id"])
        except Exception as exc:
            show_error(self, "The session could not be deleted.", exc)
            return
        self.ctx.notify("evidence")


class SessionDialog(QDialog):
    def __init__(self, parent, ctx: AppContext, session_id: int):
        super().__init__(parent)
        self.ctx = ctx
        db = ctx.db
        s = sessions.get_session(db, session_id)
        self.setWindowTitle(f"{s['session_ref']} - {s['subject_name']}")
        self.resize(1000, 720)
        lay = QVBoxLayout(self)
        tabs = QTabWidget()
        lay.addWidget(tabs)
        # Summary
        w = QWidget()
        v = QVBoxLayout(w)
        summ = sessions.session_summary(db, session_id)
        v.addWidget(label(f"<b>{s['session_ref']}</b> - {s['session_type']} with "
                          f"{PROVIDERS.get(s['provider'], {}).get('name', s['provider'])} - status <b>{s['status']}</b>"))
        v.addWidget(label(f"Created {ctx.fmt_date(s['created_at'], True)}; started {ctx.fmt_date(s['started_at'], True)}; "
                          f"ended {ctx.fmt_date(s['ended_at'], True)}. Time {summ['minutes']} min "
                          f"({(s['time_basis'] or 'unknown').replace('_', ' ')}).", "Muted"))
        if s.get("ended_without_report"):
            if s.get("report_attached_at"):
                v.addWidget(banner(f"Ended without a report; the report was attached later on "
                                   f"{ctx.fmt_date(s['report_attached_at'], True)}. Its evidence is dated to the session.",
                                   "info"))
            else:
                v.addWidget(banner("Ended without a report - nothing from this session counts yet. Use 'Upload missing "
                                   "report...' in Session history.", "warn"))
        v.addWidget(label(f"Why this objective: {s['selection_reason'] or '-'}", "Muted"))
        v.addWidget(label(f"Versions: prompt {s['prompt_template_version']}, report {s['report_schema_version']}, "
                          f"curriculum {s['curriculum_edition_key']}", "Small"))
        for o in summ["objectives"]:
            pct = "no accepted marks" if o["pct"] is None else f"{o['awarded']:g}/{o['available']:g} ({o['pct']:.0f}%)"
            v.addWidget(label(f"<b>{o['lo_code']}</b>: {pct}; {o['pending']} under review"))
        for k in ("practised", "strengths", "gaps", "next_step_ai"):
            if summ.get(k):
                v.addWidget(label(f"<b>{k.replace('_ai', ' (tutor suggestion)').replace('_', ' ').capitalize()}:</b> {summ[k]}"))
        v.addStretch(1)
        tabs.addTab(w, "Summary")
        # Evidence
        w = QWidget()
        v = QVBoxLayout(w)
        rows = scoring.evidence_rows(db, s["subject_code"], session_id=session_id, include_all=True)
        t = Table(["Item", "Objective", "Purpose", "Question / task", "Response", "AI marks", "Accepted", "Status", "Version"],
                  stretch=3)
        t.fill([[r["report_item_id"], r["lo_code_reported"], r["purpose"],
                 (r.get("question_text") or r.get("task_instructions") or "")[:200],
                 (r.get("student_answer") or r.get("student_response") or "")[:200],
                 f"{r['ai_marks_awarded'] or 0:g}/{r['ai_marks_available'] or 0:g}",
                 f"{r['accepted_marks_awarded'] or 0:g}/{r['accepted_marks_available'] or 0:g}",
                 r["review_status"].replace("_", " "), f"v{r['version_no']}{'' if r['is_current'] else ' (superseded)'}"]
                for r in rows], rows)
        t.doubleClicked.connect(lambda *_: self._item(t))
        v.addWidget(t)
        v.addWidget(label("Double-click an item for full details. Superseded versions are kept for the audit trail.", "Small"))
        tabs.addTab(w, f"Evidence ({len(rows)})")
        # Prompt
        p = sessions.latest_prompt(db, session_id)
        w = QWidget()
        v = QVBoxLayout(w)
        if p:
            v.addWidget(label(f"Template {p['template_version']}, saved {ctx.fmt_date(p['created_at'], True)}. "
                              f"Included: {', '.join(i['ref'] for i in json.loads(p['included_refs_json'] or '[]')) or 'none'}",
                              "Small"))
            ed = QPlainTextEdit(p["prompt_text"])
            ed.setReadOnly(True)
            v.addWidget(ed)
        else:
            v.addWidget(label("No prompt was generated for this session.", "Muted"))
        tabs.addTab(w, "Prompt")
        # Submissions
        w = QWidget()
        v = QVBoxLayout(w)
        subs = [dict(r) for r in db.student.execute("SELECT * FROM report_submissions WHERE session_id=? ORDER BY attempt_no",
                                                    (session_id,))]
        st = Table(["Attempt", "Method", "Result", "Submitted"], stretch=None)
        st.fill([[x["attempt_no"], x["input_method"], x["validation_status"], ctx.fmt_date(x["created_at"], True)] for x in subs], subs)
        st.doubleClicked.connect(lambda *_: st.selected_payload() and TextDialog(
            self, "Submission", st.selected_payload()["raw_text"] + "\n\n--- validation ---\n" +
            json.dumps(json.loads(st.selected_payload()["validation_json"] or "{}"), indent=2)).exec())
        v.addWidget(st)
        v.addWidget(label("Original pasted text is preserved for every attempt. Double-click to view.", "Small"))
        tabs.addTab(w, f"Submissions ({len(subs)})")
        # Plan
        w = QWidget()
        v = QVBoxLayout(w)
        pt = Table(["Activity", "Minutes", "Skipped in app", "Purpose"], stretch=3)
        pt.fill([[f"{a['id']} {a['title']}", a["minutes"], "yes" if a.get("skip") else "", a["purpose"]] for a in s["plan"]])
        v.addWidget(pt)
        dev = json.loads(s.get("deviations_json") or "{}")
        if dev:
            v.addWidget(label("Reported activity status: " + ", ".join(f"{k}: {val}" for k, val in
                                                                      (dev.get("reported_status") or {}).items())))
        tabs.addTab(w, "Plan")
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _item(self, t):
        r = t.selected_payload()
        if not r:
            return
        keys = [k for k in r.keys() if k not in ("eligible", "qid", "awarded", "available")]
        TextDialog(self, f"Item {r['report_item_id']}", "\n".join(f"{k}: {r[k]}" for k in keys if r[k] not in (None, ""))).exec()


# ============================================================ PARENT VIEW
class ParentPage(Page):
    def __init__(self, ctx: AppContext):
        super().__init__(ctx, "For parents and teachers",
                         "Strengths, gaps and what to support next. It reads the same records as the student's view; "
                         "it is not a separate account.")
        self.subject = subject_combo()
        self.period = QComboBox()
        for t, d in (("Last 7 days", 7), ("Last 30 days", 30), ("Last 90 days", 90), ("All time", None)):
            self.period.addItem(t, d)
        self.period.setCurrentIndex(1)
        self.subject.currentIndexChanged.connect(self.refresh)
        self.period.currentIndexChanged.connect(self.refresh)
        self.body.addLayout(hrow(self.subject, self.period, None))
        self.dyn = QVBoxLayout()
        self.dyn.setSpacing(14)
        self.body.addLayout(self.dyn)
        self.body.addWidget(label("<b>Readiness to move on</b> - double-click an objective to inspect the evidence, "
                                  "record a decision or see prerequisites."))
        self.table = Table(["Code", "Status", "Latest", "Evidence", "Independent", "Open gaps", "Basis"], stretch=6)
        self.table.setMinimumHeight(320)
        self.table.doubleClicked.connect(self._open)
        self.body.addWidget(self.table)

    def refresh(self):
        clear_layout(self.dyn)
        db = self.ctx.db
        code = self.subject.currentData()
        days = self.period.currentData()
        since = (date.today() - timedelta(days=days)).isoformat() if days else None
        st = curriculum.get_student(db)
        subs = [code] if code else [c for c, _, _ in SUBJECTS]
        sess = sessions.list_sessions(db, code, since=since)
        done = [s for s in sess if s["status"] in ("completed", "partial")]
        mins = {}
        for s in done:
            mins[s["subject_name"]] = mins.get(s["subject_name"], 0) + round((s["total_time_seconds"] or 0) / 60)
        f, lay = card("In this period")
        lay.addWidget(label(f"{len(done)} completed or partial session(s); "
                            + (", ".join(f"{k} {v} min" for k, v in mins.items()) or "no recorded time")
                            + ". Time is descriptive only.", "Muted"))
        recent = []
        for subj in subs:
            for r in scoring.evidence_rows(db, subj):
                if r["eligible"] and r["purpose"] == "assessment" and (not since or (r["session_date"] or "") >= since):
                    recent.append(r)
        by_sess = {}
        for r in recent:
            k = (r["session_ref"], r["lo_code_reported"])
            a, b, d = by_sess.get(k, (0, 0, r["session_date"]))
            by_sess[k] = (a + (r["awarded"] or 0), b + (r["available"] or 0), d)
        if by_sess:
            lay.addWidget(label("<b>Qualifying assessment results (trend):</b> " + "; ".join(
                f"{self.ctx.fmt_date(d)} {lo} {100 * a / b:.0f}%" for (ref, lo), (a, b, d) in
                sorted(by_sess.items(), key=lambda x: x[1][2]) if b)))
        self.dyn.addWidget(f)
        objs = []
        for subj in subs:
            objs += curriculum.objectives(db, subj)
        strengths = [o for o in objs if o["mastery_stage"] in ("confirmed", "provisional")]
        gaps = [o for o in objs if o["status"] == "needs_review"]
        row = QGridLayout()
        row.setSpacing(12)
        f1, l1 = card("Strengths")
        for o in strengths[:8]:
            txt = o["lo_text"] if len(o["lo_text"]) <= 110 else o["lo_text"][:107].rsplit(" ", 1)[0] + "..."
            l1.addWidget(label(f"<b>{o['lo_code']}</b> {theme.MASTERY_LABELS[o['mastery_stage']]}: {txt}"))
        if not strengths:
            l1.addWidget(label("No objective has reached 80% on a qualifying assessment yet.", "Muted"))
        f2, l2 = card("Gaps")
        for o in gaps[:8]:
            l2.addWidget(label(f"<b>{o['lo_code']}</b> {o['status_reason'] or ''}"))
        weak = scoring.summary(db, st["student_id"], code, since)["weaknesses"]
        for w in weak[:5]:
            l2.addWidget(label(f"Difficulty on {w.get('lo_code') or '?'}: {w['description']} ({w['diagnosis_status']})", "Small"))
        if not gaps and not weak:
            l2.addWidget(label("No evidence-supported gaps recorded.", "Muted"))
        f3, l3 = card("Recommended support")
        for subj in subs:
            for r in pathway.recommend(db, subj, limit=1):
                l3.addWidget(label(f"<b>{SUBJECT_NAMES[subj]}:</b> {r['action']} {r['lo_code']} - {r['reason']}"))
        pend = len(sessions.pending_evidence(db))
        iss = len(sessions.report_issues(db))
        l3.addWidget(label(f"Review queue: {pend} evidence item(s), {iss} report issue(s).", "Small"))
        for i, (fr, lay_) in enumerate(((f1, l1), (f2, l2), (f3, l3))):
            lay_.addStretch(1)
            row.addWidget(fr, 0, i)
        self.dyn.addLayout(row)
        skipped = pathway.skipped_objectives(db, st["student_id"])
        if skipped:
            self.dyn.addWidget(banner("Recently skipped recommendations: " + "; ".join(
                f"{s['lo_code']} ({s['skip_reason'] or 'no reason'})" for s in skipped[:5]), "info"))
        data = []
        for o in objs:
            rows = scoring.evidence_rows(db, o["subject_code"], lo_id=o["lo_id"])
            acc = [r for r in rows if r["review_status"] == "accepted"]
            auth = sum(1 for r in acc if r["item_authoritative"])
            indep = [r for r in acc if r["support_level"] == "independent"]
            n_err = db.student.execute("SELECT COUNT(*) FROM student_error_log WHERE lo_id=? AND status IN ('open','monitoring')",
                                       (o["lo_id"],)).fetchone()[0]
            latest = "Not assessed" if o["latest_score_pct"] is None else f"{o['latest_score_pct']:.0f}%"
            data.append([o["lo_code"], status_text(o), latest,
                         f"{len(acc)} accepted ({auth} authoritative), {o['pending_review_count'] or 0} pending",
                         f"{len(indep)} of {len(acc)}", n_err, o["status_reason"] or ""])
        self.table.fill(data, objs)

    def _open(self, *_):
        o = self.table.selected_payload()
        if o:
            ObjectiveDialog(self, self.ctx, o["lo_id"]).exec()
            self.refresh()
