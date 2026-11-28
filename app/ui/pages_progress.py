"""Progress section: Progress report, Session history and Parent/teacher overview."""
from __future__ import annotations

import json
from datetime import date, timedelta

from PySide6.QtCore import QMarginsF, QSizeF
from PySide6.QtGui import QPageSize, QPdfWriter, QTextDocument
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog, QGridLayout, QLineEdit,
                               QPlainTextEdit, QSizePolicy, QTabWidget, QVBoxLayout, QWidget)

from app.config import PROVIDERS, SUBJECT_NAMES, SUBJECTS
from app.core import curriculum, export, pathway, scoring, sessions
from app.ui import theme
from app.ui.pages_learn import ObjectiveDialog
from app.ui.widgets import (AppContext, Page, Table, TextDialog, banner, button, card, clear_layout, hrow, info, label,
                            show_error, status_text)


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
class ProgressPage(Page):
    def __init__(self, ctx: AppContext):
        super().__init__(ctx, "Progress", "Coverage, mastery, retention and weaknesses are shown separately - they are "
                                          "never merged into one percentage. Figures use accepted evidence only.")
        self.subject = subject_combo()
        self.subject.currentIndexChanged.connect(self.refresh)
        self.body.addLayout(hrow(self.subject, None, button("View printable report", None, self._view),
                                 button("Export PDF", None, self._pdf), button("Export CSV", None, self._csv)))
        self.dyn = QVBoxLayout()
        self.dyn.setSpacing(14)
        self.body.addLayout(self.dyn)
        self.table = Table(["Code", "Objective", "Status", "Latest", "Rem.", "Und.", "App.", "Ana.", "Eval.", "Cre."], stretch=1)
        self.table.setMinimumHeight(360)
        self.table.doubleClicked.connect(self._open)
        self.body.addWidget(label("Objectives (double-click for evidence). Bloom's columns: Remember, Understand, Apply, "
                                  "Analyse, Evaluate, Create - 'n/a' means not assessed, not zero.", "Small"))
        self.body.addWidget(self.table)

    def refresh(self):
        clear_layout(self.dyn)
        db = self.ctx.db
        st = curriculum.get_student(db)
        code = self.subject.currentData()
        s = scoring.summary(db, st["student_id"], code)
        if not s["required_total"]:
            self.dyn.addWidget(banner("No objectives are loaded yet.", "warn"))
            self.table.fill([])
            return
        bs = s["by_status"]
        grid = QGridLayout()
        grid.setSpacing(12)
        grid.addWidget(measure_card("Curriculum coverage", f"{s['started']} / {s['required_total']}", [
            f"Not started {bs['not_started']} - Introduced {bs['introduced']}",
            f"Practising {bs['practising']} - Demonstrated {bs['demonstrated_understanding']}",
            f"Needs review {bs['needs_review']}"]), 0, 0)
        grid.addWidget(measure_card("Demonstrated mastery", f"{s['confirmed']} confirmed", [
            f"{s['provisional']} provisional (80%+ once)", f"{s['assessed']} objectives assessed so far",
            f"{s['required_total'] - s['assessed']} not yet assessed"]), 0, 1)
        grid.addWidget(measure_card("Retention", f"{s['retention_due']} due", [
            f"{s['retained']} retained after a later check", f"{s['declined']} declined (review planned)",
            f"{s['ever_confirmed']} ever confirmed"]), 0, 2)
        grid.addWidget(measure_card("Unresolved weaknesses", f"{len(s['weaknesses'])} open", [
            f"{sum(1 for w in s['weaknesses'] if w['diagnosis_status'] == 'observed')} observed, "
            f"{sum(1 for w in s['weaknesses'] if w['diagnosis_status'] != 'observed')} inferred/uncertain",
            f"{s['under_review']} objectives have evidence under review"]), 0, 3)
        self.dyn.addLayout(grid)
        if s["weaknesses"]:
            f, lay = card("Open difficulties")
            for w in s["weaknesses"][:8]:
                lay.addWidget(label(f"<b>{w.get('lo_code') or ''}</b> {w['description']} "
                                    f"<i>({w['diagnosis_status']}, seen {w['recurrence_count']}x)</i>"))
            self.dyn.addWidget(f)
        rows = export.progress_rows(db, code)
        objs = curriculum.objectives(db, code)
        data = []
        for r, o in zip(rows, objs):
            b = [r["bloom_" + k].replace("Not assessed", "n/a") for k in scoring.BLOOM_ORDER]
            latest = "Not assessed" if r["latest_assessment_pct"] is None else f"{r['latest_assessment_pct']:.0f}%"
            data.append([r["lo_code"], r["objective"], status_text(o), latest] + b)
        self.table.fill(data, objs)

    def _open(self, *_):
        o = self.table.selected_payload()
        if o:
            ObjectiveDialog(self, self.ctx, o["lo_id"]).exec()

    def _html(self):
        return export.progress_report_html(self.ctx.db, self.subject.currentData())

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
            export.export(self.ctx.db, "summary", path if path.endswith(".csv") else path + ".csv",
                          self.subject.currentData())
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
        super().__init__(ctx, "Session history", "Search past sessions. Open one to review questions, answers, feedback "
                                                 "and the exact prompt that was used.", scroll=False)
        self.subject = subject_combo()
        self.status = QComboBox()
        self.status.addItem("Any status", None)
        self.status.addItem("Report missing (ended without report)", "missing_report")
        for s in ["completed", "partial", "awaiting_report", "in_progress", "prepared", "abandoned"]:
            self.status.addItem(s.replace("_", " "), s)
        self.lo = QLineEdit()
        self.lo.setPlaceholderText("Objective code")
        self.since = QLineEdit()
        self.since.setPlaceholderText("From YYYY-MM-DD")
        self.until = QLineEdit()
        self.until.setPlaceholderText("To YYYY-MM-DD")
        self.ref = QLineEdit()
        self.ref.setPlaceholderText("Session reference")
        for w in (self.subject, self.status):
            w.currentIndexChanged.connect(self.refresh)
        for w in (self.lo, self.since, self.until, self.ref):
            w.textChanged.connect(self.refresh)
        self.body.addLayout(hrow(self.subject, self.status, self.lo, self.since, self.until, self.ref))
        self.table = Table(["Reference", "Date", "Subject", "Objectives", "Type", "Tutor", "Status", "Minutes"], stretch=3)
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
        super().__init__(ctx, "Parent / teacher overview",
                         "A concise summary of progress, strengths, gaps and recommended support, with the evidence "
                         "behind each objective available on demand. This view reads the same shared records as the "
                         "student's view - it is not a separate secure account.")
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
            l1.addWidget(label(f"<b>{o['lo_code']}</b> {theme.MASTERY_LABELS[o['mastery_stage']]} - {o['lo_text'][:90]}"))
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
