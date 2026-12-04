"""Review section: evidence review, report issues, repository verification,
repository management, curriculum register and the improvement log."""
from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
                               QFileDialog, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit, QListView, QListWidget,
                               QListWidgetItem, QMenu, QPlainTextEdit, QSpinBox, QSplitter, QTabWidget, QTextBrowser,
                               QVBoxLayout, QWidget)

from app.config import CURRICULUM_EDITION, SUBJECT_NAMES, SUBJECTS
from app.core import curriculum, repository, sessions
from app.core.repository import BLOOM_LEVELS, ROLES, SOURCE_TYPES
from app.ui.pages_progress import SessionDialog, subject_combo
from app.ui.widgets import (AppContext, Page, Table, TextDialog, ask, banner, button, card, clear_layout, panel,
                            background_extractor, copy_to_clipboard, hrow, info, label, run_responsive, show_error,
                            warn)


def reviewer_box(ctx) -> QLineEdit:
    e = QLineEdit(ctx.settings.get("display_name") or "")
    e.setPlaceholderText("Reviewer name")
    e.setMaximumWidth(220)
    return e


def esc(s) -> str:
    from html import escape
    return escape(str(s or "")).replace("\n", "<br>")


# ======================================================== EVIDENCE REVIEW
class EvidenceReviewPage(Page):
    def __init__(self, ctx: AppContext):
        super().__init__(ctx, "Evidence to check",
                         "Answers the app was not sure about. Nothing here counts towards mastery until you decide; "
                         "every decision is kept as a new version.", scroll=False)
        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        self.table = Table(["Subject", "Objective", "Item", "Why it is here", "AI marks"], stretch=3)
        self.table.set_empty_text("Nothing to check.\nEvidence the app is unsure about waits here.")
        self.table.itemSelectionChanged.connect(self._show)
        split.addWidget(self.table)
        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(12, 0, 0, 0)
        rv.setSpacing(12)
        self.detail = QTextBrowser()
        rv.addWidget(self.detail, 1)
        self.decision, dl = panel("Your decision")
        self.reviewer = reviewer_box(ctx)
        self.reviewer.setPlaceholderText("Your name")
        self.reason = QLineEdit()
        self.reason.setPlaceholderText("Reason (needed to correct or reject)")
        self.marks = QDoubleSpinBox()
        self.marks.setDecimals(1)
        self.marks.setPrefix("Corrected marks: ")
        self.approve_item = QCheckBox("Also approve this question for mastery")
        self.bloom = QComboBox()
        self.bloom.addItem("Bloom's level: keep", None)
        for b in BLOOM_LEVELS:
            self.bloom.addItem(b.capitalize(), b)
        dl.addLayout(hrow(self.reviewer, self.reason))
        dl.addLayout(hrow(self.bloom, self.approve_item, None))
        dl.addLayout(hrow(button("Reject", "Danger", self._reject), None, self.marks,
                          button("Accept corrected", None, self._correct, "Accept with the corrected marks"),
                          button("Accept", "Primary", self._accept)))
        rv.addWidget(self.decision)
        split.addWidget(right)
        split.setSizes([620, 560])
        self.body.addWidget(split, 1)

    def refresh(self):
        rows = sessions.pending_evidence(self.ctx.db)
        self.table.fill([[SUBJECT_NAMES[r["subject"]], r["lo_code"], r["report_item_id"],
                          "; ".join(r["flags"]) or r.get("uncertainty_reason") or "",
                          f"{r['ai_marks_awarded'] or 0:g}/{r['ai_marks_available'] or 0:g}"] for r in rows], rows)
        self.decision.setEnabled(False)
        self.detail.setHtml("<p style='color:#8a93a5'>Choose an item on the left to see the question, the answer "
                            "and the tutor's marking.</p>" if rows else
                            "<p style='color:#8a93a5'>All evidence has been checked.</p>")
        if rows:
            self.table.selectRow(0)

    def _show(self):
        r = self.table.selected_payload()
        if not r:
            return
        d = sessions.evidence_detail(self.ctx.db, r["subject"], r["evidence_id"])
        self.cur = d
        self.decision.setEnabled(True)
        self.marks.setRange(0, d["accepted_marks_available"] or 0)
        self.marks.setValue(d["accepted_marks_awarded"] or 0)
        self.approve_item.setChecked(r["queue"] == "authority")
        h = [f"<h3>{esc(d['lo_code'])} - item {esc(d['report_item_id'])} ({esc(d['purpose'])}, {esc(d['support_level'])})</h3>",
             f"<p><i>{esc(d.get('lo_text'))}</i></p>",
             f"<p><b>Why it is here:</b> {esc('; '.join(r['flags']))} {esc(d.get('uncertainty_reason'))}</p>"]
        q = d.get("question_text") or d.get("task_instructions")
        if d.get("generated_text"):
            h.append(f"<p><b>Generated passage/task (AI-written):</b><br>{esc(d['generated_text'])}</p>")
        h.append(f"<p><b>Question / task:</b><br>{esc(q)}</p>")
        h.append(f"<p><b>Origin:</b> {esc(d.get('origin') or 'AI-generated task')} "
                 f"{('- repository ' + esc(d['question_key'])) if d.get('question_key') else ''}</p>")
        resp = d.get("student_answer") or d.get("student_response")
        h.append(f"<p><b>Student response:</b><br>{esc(resp)}</p>")
        if d.get("student_working"):
            h.append(f"<p><b>Working:</b><br>{esc(d['student_working'])}</p>")
        if r["subject"] == "MATH":
            h.append(f"<p>Answer correct: {d['answer_correct']}, working valid: {d['working_valid']}, units correct: "
                     f"{d['units_correct']}. Method {d['method_marks_awarded']}/{d['method_marks_available']}, answer "
                     f"{d['answer_marks_awarded']}/{d['answer_marks_available']}.</p>")
            if d.get("product_rules_applied"):
                h.append(f"<p><b>App rules applied:</b> {esc('; '.join(json.loads(d['product_rules_applied'])))}</p>")
        for c in d.get("criteria") or []:
            h.append(f"<p>&bull; <b>{esc(c['criterion'])}</b> {c['marks_awarded']}/{c['marks_available']} - "
                     f"{esc(c['evidence_text'])}{' <i>(interpretive)</i>' if c.get('interpretive') else ''}"
                     f"{' <i>(uncertain)</i>' if c.get('uncertain') else ''}</p>")
        if d.get("claim") or d.get("reasoning_evidence"):
            h.append(f"<p><b>Claim:</b> {esc(d.get('claim'))}<br><b>Reasoning/evidence:</b> {esc(d.get('reasoning_evidence'))}</p>")
        if d.get("alignment_explanation"):
            h.append(f"<p><b>Alignment (tutor's explanation):</b> {esc(d['alignment_explanation'])}</p>")
        h.append(f"<p><b>Tutor's marking rationale:</b> {esc(d.get('marking_rationale'))}</p>")
        h.append(f"<p><b>Marks:</b> AI proposed {d['ai_marks_awarded']:g}/{d['ai_marks_available']:g}; app accepted "
                 f"{d['accepted_marks_awarded']:g}/{d['accepted_marks_available']:g}.</p>")
        if d.get("mark_scheme"):
            h.append(f"<p><b>Repository mark scheme ({esc(d['mark_scheme']['review_status'])}):</b><br>"
                     f"{esc(d['mark_scheme']['body_text'])}</p>")
        elif d.get("repo_item") and d["repo_item"].get("answer_text"):
            h.append(f"<p><b>Repository answer:</b> {esc(d['repo_item']['answer_text'])}</p>")
        if d.get("proposed_bloom"):
            h.append(f"<p>AI-proposed Bloom's level: {esc(d['proposed_bloom'])} (not used unless you set it).</p>")
        for x in d["history"]:
            h.append(f"<p><small>History: {esc(x['created_at'])} {esc(x['reviewer'])} - {esc(x['decision'])}: "
                     f"{esc(x['reason'])}</small></p>")
        self.detail.setHtml("".join(h))

    def _decide(self, decision, **kw):
        r = self.table.selected_payload()
        if not r:
            return
        try:
            sessions.review_evidence(self.ctx.db, r["subject"], r["evidence_id"], decision, self.reviewer.text().strip(),
                                     self.reason.text().strip(), approve_item=self.approve_item.isChecked(),
                                     bloom=self.bloom.currentData(), **kw)
        except sessions.SessionError as exc:
            warn(self, "Review", str(exc))
            return
        except Exception as exc:
            show_error(self, "The review decision could not be saved.", exc)
            return
        self.reason.clear()
        self.ctx.notify("evidence")

    def _accept(self):
        self._decide("accept")

    def _reject(self):
        self._decide("reject")

    def _correct(self):
        self._decide("correct", corrected_awarded=self.marks.value())


# ============================================================ REPORT ISSUES
class ReportIssuesPage(Page):
    def __init__(self, ctx: AppContext):
        super().__init__(ctx, "Report issues", "Session reports that stayed incomplete after corrections. Usable parts "
                                               "were kept as provisional evidence.",
                         scroll=False)
        self.show_all = QCheckBox("Show resolved")
        self.show_all.toggled.connect(self.refresh)
        self.body.addLayout(hrow(self.show_all, None))
        self.table = Table(["Session", "Subject", "Problem", "Status", "Raised"], stretch=2)
        self.table.set_empty_text("No report issues.\nEvery session report so far was complete.")
        self.body.addWidget(self.table, 1)
        self.note = QLineEdit()
        self.note.setPlaceholderText("Resolution note")
        self.body.addLayout(hrow(button("Open session", None, self._open), None, self.note,
                                 button("Dismiss", None, lambda: self._set("dismissed")),
                                 button("Mark resolved", "Primary", lambda: self._set("resolved"))))

    def refresh(self):
        rows = sessions.report_issues(self.ctx.db, None if self.show_all.isChecked() else "open")
        self.table.fill([[r["session_ref"], SUBJECT_NAMES[r["subject_code"]], r["description"], r["status"],
                          self.ctx.fmt_date(r["created_at"], True)] for r in rows], rows)

    def _open(self):
        r = self.table.selected_payload()
        if r:
            SessionDialog(self, self.ctx, r["session_id"]).exec()

    def _set(self, status):
        r = self.table.selected_payload()
        if r:
            sessions.resolve_issue(self.ctx.db, r["issue_id"], status, self.note.text().strip())
            self.note.clear()
            self.ctx.notify("issues")


# ============================================================ VERIFICATION
class VerificationPage(Page):
    SHOW = 200

    def __init__(self, ctx: AppContext):
        super().__init__(ctx, "Verify repository",
                         "AI proposals for questions, mark schemes and objective links, most important first. They can "
                         "be used for practice meanwhile, labelled as unverified.", scroll=False)
        self.source_filter: tuple[int, str] | None = None        # v0.15.0: one document only
        self.filter_label = label("", "Small")
        self.show_all_btn = button("Show everything", None, self.clear_source)
        self.filter_row = QWidget()
        self.filter_row.setLayout(hrow(self.filter_label, None, self.show_all_btn))
        self.filter_row.layout().setContentsMargins(0, 0, 0, 0)
        self.filter_row.setVisible(False)
        self.body.addWidget(self.filter_row)
        # v0.15.5: only low confidence needs a person
        from PySide6.QtWidgets import QCheckBox
        self.auto_box = QCheckBox("Accept what the AI rates high or medium confidence automatically - only low "
                                  "confidence waits here")
        self.auto_box.setChecked(bool(ctx.settings.get("auto_accept", True)))
        self.auto_box.toggled.connect(lambda on: (self.ctx.settings.set("auto_accept", bool(on)), self.refresh()))
        self.auto_btn = button("Accept them now", "Primary", self._accept_confident,
                               "Accept the high/medium-confidence items and objective links still waiting (made "
                               "before automatic acceptance). Recorded as accepted automatically.")
        self.auto_row = QWidget()
        self.auto_note = label("", "Small")
        self.auto_row.setLayout(hrow(self.auto_note, None, self.auto_btn))
        self.auto_row.layout().setContentsMargins(0, 0, 0, 0)
        self.body.addWidget(self.auto_box)
        self.body.addWidget(self.auto_row)
        self.count_note = label("", "Small")
        self.body.addWidget(self.count_note)
        split = QSplitter(Qt.Vertical)
        self.table = Table(["Priority", "Kind", "What", "Detail", "Confidence", "Used", "Flags"], stretch=3)
        self.table.set_empty_text("Nothing to verify.\nAI proposals from your books wait here until you check them.")
        self.table.itemSelectionChanged.connect(self._show)
        split.addWidget(self.table)
        lower = QWidget()
        lv = QVBoxLayout(lower)
        lv.setContentsMargins(0, 6, 0, 0)
        self.detail = QTextBrowser()
        lv.addWidget(self.detail, 1)
        self.reviewer = reviewer_box(ctx)
        self.comment = QLineEdit()
        self.comment.setPlaceholderText("Comment / reason")
        self.actions = QWidget()
        self.actions.setLayout(hrow(self.reviewer, self.comment, None, button("Correct...", None, self._correct),
                                    button("Flag questionable", None, self._flagq),
                                    button("Reject", "Danger", self._reject), button("Approve", "Primary", self._approve)))
        self.actions.layout().setContentsMargins(0, 0, 0, 0)
        lv.addWidget(self.actions)
        split.addWidget(lower)
        split.setSizes([320, 380])
        self.body.addWidget(split, 1)

    def refresh(self):
        from app.core import content
        locked = content.repository_locked(self.ctx.settings, self.ctx.db)
        self.actions.setVisible(not locked)
        if locked:
            self.count_note.setText("Verification is done on the Studio computer; approved content arrives here with "
                                    "the next content pack.")
            self.table.fill([], [])
            self.detail.setHtml("")
            return
        n_conf = repository.pending_confident(self.ctx.db) if self.auto_box.isChecked() else 0
        self.auto_row.setVisible(bool(n_conf))
        self.auto_note.setText(f"<b>{n_conf}</b> high/medium-confidence item(s) and link(s) from before are still "
                               "waiting here.")
        sf = self.source_filter
        self.filter_row.setVisible(bool(sf))
        if sf:
            self.filter_label.setText(f"Showing only <b>{esc(sf[1])}</b>.")
        allrows = repository.verification_queue(self.ctx.db, sf[0] if sf else None)
        # v0.5.1: show the highest-priority part of the queue only. Thousands of rows made this page (and every
        # Approve / Reject, which refreshes it) freeze for seconds. The next ones move up as you work.
        rows = allrows[:self.SHOW]
        self.count_note.setText(f"Showing the {len(rows)} highest-priority of {len(allrows):,} waiting. The next ones "
                                "move up as you approve or reject." if len(allrows) > len(rows) else
                                (f"{len(allrows)} waiting." if allrows else ""))
        self.table.fill([[r["priority"], r["kind"], r["title"], r["detail"][:160], r["confidence"] or "-", r["uses"],
                          r["flags"]] for r in rows], rows)
        self.detail.setHtml("" if rows else "<p>Nothing is waiting for verification.</p>")

    def _accept_confident(self):
        n = repository.pending_confident(self.ctx.db)
        if not n or not ask(self, "Accept automatically", f"Accept {n} high/medium-confidence item(s) and link(s)? "
                                                        "They stay findable in Review > All items (status \"Accepted "
                                                        "automatically\") to check later.", "Accept"):
            return
        res = repository.auto_accept(self.ctx.db)
        info(self, "Accepted", f"{res['items']} item(s) and {res['mappings']} objective link(s) accepted automatically. "
                               "What is left here is low confidence.")
        self.ctx.notify("repository")
        self.refresh()

    def set_source(self, source_id: int, title: str):
        self.source_filter = (source_id, title)

    def clear_source(self):
        self.source_filter = None
        self.refresh()

    def _show(self):
        r = self.table.selected_payload()
        if not r:
            return
        db = self.ctx.db
        h = []
        if r["kind"] == "item":
            it = repository.get_item(db, item_id=r["id"])
            h.append(f"<h3>{esc(it['item_type'])} {esc(it['item_key'])} (revision {it['revision_no']})</h3>")
            h.append(f"<p><b>Proposed text:</b><br>{esc(it['body_text'])}</p>")
            if it.get("answer_text"):
                h.append(f"<p><b>Answer:</b> {esc(it['answer_text'])}</p>")
            h.append(f"<p>Marks: {it['max_marks'] if it['max_marks'] is not None else 'unknown'} - page "
                     f"{esc(it['page_ref'] or 'unknown')} - confidence {esc(it['extraction_confidence'])}"
                     f"{' - <b>uncertain</b>: ' + esc(it.get('teaching_notes')) if it['extraction_uncertain'] else ''}</p>")
            maps = repository.item_mappings(db, it["item_key"])
            if maps:
                h.append("<p><b>Mappings:</b> " + ", ".join(f"{esc(m['lo_code'])} ({esc(m['bloom_level'])}, {m['status']})"
                                                             for m in maps) + "</p>")
            if it.get("source_id") and it.get("page_ref"):
                src = db.repo.execute("SELECT body_text FROM content_items WHERE source_id=? AND item_type='passage' "
                                      "AND page_ref=? AND is_current=1", (it["source_id"], str(it["page_ref"]))).fetchone()
                if src:
                    h.append(f"<hr><p><b>Original source, page {esc(it['page_ref'])} (for comparison):</b><br>"
                             f"<small>{esc(src[0][:4000])}</small></p>")
        else:
            h.append(f"<h3>{esc(r['title'])}</h3><p>{esc(r['detail'])}</p>")
            if r["kind"] == "mapping":
                it = repository.get_item(db, item_key=r["key"])
                if it:
                    h.append(f"<p><b>Item:</b> {esc(it['body_text'])}</p>")
                lo_code = r["title"].split("-> ")[1].split(" ")[0]
                o = curriculum.objective(db, lo_code=lo_code)
                if o:
                    h.append(f"<p><b>Objective {esc(lo_code)}:</b> {esc(o['lo_text'])}</p>")
        self.detail.setHtml("".join(h))

    def _run(self, fn):
        r = self.table.selected_payload()
        if not r:
            return
        try:
            fn(r)
        except repository.RepositoryError as exc:
            warn(self, "Verification", str(exc))
            return
        except Exception as exc:
            show_error(self, "The decision could not be saved.", exc)
            return
        self.comment.clear()
        self.ctx.notify("repository")

    def _approve(self):
        def f(r):
            who, c = self.reviewer.text().strip(), self.comment.text().strip()
            if r["kind"] == "item":
                repository.review_item(self.ctx.db, r["id"], "approve", who, c)
            elif r["kind"] == "mapping":
                repository.review_mapping(self.ctx.db, r["id"], "approve", who, c)
            else:
                repository.review_prerequisite(self.ctx.db, r["id"], "approve", who, c)
        self._run(f)

    def _reject(self):
        def f(r):
            who, c = self.reviewer.text().strip(), self.comment.text().strip()
            if r["kind"] == "item":
                repository.review_item(self.ctx.db, r["id"], "reject", who, c)
            elif r["kind"] == "mapping":
                repository.review_mapping(self.ctx.db, r["id"], "reject", who, c)
            else:
                repository.review_prerequisite(self.ctx.db, r["id"], "reject", who, c)
        self._run(f)

    def _flagq(self):
        def f(r):
            if r["kind"] != "item":
                raise repository.RepositoryError("Only content items can be flagged as questionable.")
            repository.review_item(self.ctx.db, r["id"], "flag_quality", self.reviewer.text(), self.comment.text())
        self._run(f)

    def _correct(self):
        r = self.table.selected_payload()
        if not r:
            return
        if r["kind"] == "prerequisite":
            warn(self, "Correct", "Reject this prerequisite and propose the right one from the objective's page instead.")
            return
        if not self.comment.text().strip():
            warn(self, "Reason needed", "Type the reason for the correction in the comment box first.")
            return
        if r["kind"] == "item":
            it = repository.get_item(self.ctx.db, item_id=r["id"])
            d = ItemEditDialog(self, it)
            if d.exec():
                self._run(lambda r: repository.review_item(self.ctx.db, r["id"], "correct", self.reviewer.text(),
                                                           self.comment.text(), d.value()))
        else:
            d = MappingEditDialog(self, self.ctx)
            if d.exec():
                code, bloom = d.value()
                self._run(lambda r: repository.review_mapping(self.ctx.db, r["id"], "correct", self.reviewer.text(),
                                                              self.comment.text(), code, bloom))


class ItemEditDialog(QDialog):
    def __init__(self, parent, it):
        super().__init__(parent)
        self.setWindowTitle(f"Correct {it['item_key']} (creates revision {it['revision_no'] + 1})")
        self.resize(700, 560)
        form = QFormLayout(self)
        self.body = QPlainTextEdit(it["body_text"] or "")
        self.answer = QPlainTextEdit(it["answer_text"] or "")
        self.answer.setMaximumHeight(90)
        self.marks = QLineEdit("" if it["max_marks"] is None else f"{it['max_marks']:g}")
        self.page = QLineEdit(it["page_ref"] or "")
        self.qlabel = QLineEdit(it["question_label"] or "")
        self.sub = QLineEdit(it["subpart_label"] or "")
        self.diff = QLineEdit(it["difficulty"] or "")
        self.diff.setPlaceholderText("leave blank if unknown - never guessed")
        for k, w in (("Text", self.body), ("Answer", self.answer), ("Max marks", self.marks), ("Page", self.page),
                     ("Question", self.qlabel), ("Sub-part", self.sub), ("Difficulty", self.diff)):
            form.addRow(k, w)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        form.addRow(bb)

    def value(self):
        m = self.marks.text().strip()
        return {"body_text": self.body.toPlainText(), "answer_text": self.answer.toPlainText() or None,
                "max_marks": float(m) if m else None, "page_ref": self.page.text() or None,
                "question_label": self.qlabel.text() or None, "subpart_label": self.sub.text() or None,
                "difficulty": self.diff.text() or None}


class MappingEditDialog(QDialog):
    def __init__(self, parent, ctx):
        super().__init__(parent)
        self.setWindowTitle("Correct mapping")
        form = QFormLayout(self)
        self.lo = QComboBox()
        for o in curriculum.objectives(ctx.db):
            self.lo.addItem(f"{o['lo_code']} - {o['lo_text'][:70]}", o["lo_code"])
        self.bloom = QComboBox()
        self.bloom.addItem("not set", None)
        for b in BLOOM_LEVELS:
            self.bloom.addItem(b, b)
        form.addRow("Objective", self.lo)
        form.addRow("Bloom's level", self.bloom)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        form.addRow(bb)

    def value(self):
        return self.lo.currentData(), self.bloom.currentData()


# ============================================================= REPOSITORY
class ImportDialog(QDialog):
    def __init__(self, parent, ctx, path: Path, revision_of: dict | None = None):
        super().__init__(parent)
        self.setWindowTitle("Import resource" if not revision_of else f"New revision of {revision_of['title']}")
        self.resize(620, 520)
        lay = QVBoxLayout(self)
        lay.addWidget(banner("Import only learning materials. Avoid files with personal or sensitive information unrelated to "
                             "learning (names, reports, addresses); you can exclude a resource from future use later. "
                             "Importing a file does not grant rights to reproduce it - follow its licence and copyright.",
                             "warn"))
        form = QFormLayout()
        self.title = QLineEdit(revision_of["title"] if revision_of else path.stem)
        self.subject = subject_combo("No specific subject")
        self.role = QComboBox()
        self.role.addItems(ROLES)
        self.stype = QComboBox()
        self.stype.addItems(SOURCE_TYPES)
        self.origin = QComboBox()            # v0.12.0: official Cambridge, school or AI-generated
        for k, t in repository.ORIGINS.items():
            self.origin.addItem(t, k)
        self.origin.setCurrentIndex(self.origin.findData("unknown"))
        self.edition = QLineEdit()
        self.edition.setPlaceholderText("e.g. 2nd edition / v2.0 - leave blank if unknown")
        self.pub = QLineEdit()
        self.pub.setPlaceholderText("YYYY or YYYY-MM-DD - leave blank if unknown (never guessed)")
        self.year = QLineEdit()
        self.paper = QLineEdit()
        self.retain = QCheckBox("Keep a copy of the original file (needed to re-check or re-extract later)")
        self.retain.setChecked(ctx.settings.get("source_retention", "keep") == "keep")
        form.addRow("File", label(str(path)))
        if not revision_of:
            for k, w in (("Title", self.title), ("Subject", self.subject), ("Role", self.role), ("Source type", self.stype),
                         ("Written by", self.origin), ("Edition / version", self.edition), ("Publication date", self.pub), ("Exam year", self.year),
                         ("Paper", self.paper)):
                form.addRow(k, w)
        form.addRow("", self.retain)
        lay.addLayout(form)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Import")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def meta(self) -> dict:
        y = self.year.text().strip()
        return {"title": self.title.text().strip(), "subject_code": self.subject.currentData(),
                "resource_role": self.role.currentText(), "source_type": self.stype.currentText(),
                "edition": self.edition.text().strip(), "publication_date": self.pub.text().strip(),
                "year": int(y) if y.isdigit() else None, "paper": self.paper.text().strip(),
                "origin": self.origin.currentData(), "retain_original": self.retain.isChecked()}


VER_CHIP = {"verified": "confirmed", "usable": "provisional", "unverified": "not_started", "rejected": "needs_review"}
LIFE_LABEL = {"retired": "Archived", "excluded": "Deactivated"}


class SourceCard(QFrame):
    """One repository source as a card (v0.3.1)."""

    def __init__(self, r: dict, hc: bool, steps: dict | None = None, on_ai=None, on_verify=None):
        super().__init__()
        from app.ui import theme
        self.setObjectName("SourceCard")
        self.setProperty("selected", False)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(6)
        t = QLabel(r["title"] or "(untitled)")
        t.setObjectName("CardTitle")
        t.setWordWrap(True)
        t.setMaximumHeight(48)
        lay.addWidget(t)
        bits = [SUBJECT_NAMES.get(r["subject_code"] or "", "No subject"),
                (r["resource_role"] or "").replace("_", " "), (r["source_type"] or "").replace("_", " ")]
        if r.get("edition"):
            bits.append(f"edition {r['edition']}")
        meta = QLabel(" · ".join(b for b in bits if b))
        meta.setObjectName("Small")
        meta.setWordWrap(True)
        lay.addWidget(meta)
        if r["revision_no"]:
            ext = f"Text found on {r['pages_with_text']} of {r['page_count']} pages ({r['extraction_status']})"
        else:
            ext = "No file attached"
        e = QLabel(ext)
        e.setObjectName("Small")
        lay.addWidget(e)
        lay.addStretch(1)
        chips = QHBoxLayout()
        chips.setSpacing(6)
        colours = theme.status_colors(hc)

        def chip_(text, key):
            c = QLabel(text)
            c.setObjectName("Chip")
            bg, fg = colours.get(key, colours["not_started"])
            c.setStyleSheet(f"background:{bg}; color:{fg};")
            chips.addWidget(c)

        chip_((r["verification_status"] or "unverified").capitalize(), VER_CHIP.get(r["verification_status"], "not_started"))
        chip_(f"{r['item_count'] or 0} item(s)", "introduced")
        if r.get("lifecycle_status") in LIFE_LABEL:
            chip_(LIFE_LABEL[r["lifecycle_status"]], "due")
        chips.addStretch(1)
        lay.addLayout(chips)
        if steps:      # v0.15.0: the two steps, always clickable (also to run them again)
            row = QHBoxLayout()
            row.setSpacing(6)
            self.ai_btn = self._step(steps["ai"], on_ai, "Take the questions out and classify them with AI"
                                     + (" - done; click to run it again" if steps["ai"]["done"] else ""))
            self.verify_btn = self._step(steps["verify"], on_verify, "Check what the AI proposed"
                                         + (" - all checked; click to look again" if steps["verify"]["done"] else ""))
            row.addWidget(self.ai_btn)
            row.addWidget(self.verify_btn)
            row.addStretch(1)
            lay.addLayout(row)

    @staticmethod
    def _step(st: dict, fn, tip: str):
        from PySide6.QtWidgets import QPushButton
        b = QPushButton(("\u2713 " if st["done"] else "") + st["label"])
        b.setObjectName("StepDone" if st["done"] else "StepPending")
        b.setToolTip(tip)
        b.setCursor(Qt.PointingHandCursor)
        b.setStyleSheet("QPushButton{padding:3px 10px; border-radius:10px; font-size:12px;"
                        + ("background:#e6f4ea; color:#1e7a3c; border:1px solid #b7dfc3;}" if st["done"] else
                           "background:#fff4d6; color:#8a6100; border:1px solid #f0d58a;}"))
        if fn:
            b.clicked.connect(lambda: fn())
        return b

    def set_selected(self, on: bool):
        self.setProperty("selected", on)
        self.style().unpolish(self)
        self.style().polish(self)


class RepositoryPage(Page):
    def __init__(self, ctx: AppContext):
        super().__init__(ctx, "Repository", "Books, papers and worksheets, and the questions taken from them. PDF, Word, "
                                            "PowerPoint, Excel and text files. Identical files are kept and listed under "
                                            "Library > Duplicates for you to compare.",
                         scroll=False)
        tabs = QTabWidget()
        self.body.addWidget(tabs, 1)
        # Sources tab
        w = QWidget()
        v = QVBoxLayout(w)
        self.subject = subject_combo()
        self.role = QComboBox()
        self.role.addItem("Any role", None)
        for r in ROLES:
            self.role.addItem(r.replace("_", " "), r)
        self.vstatus = QComboBox()
        self.vstatus.addItem("Any verification", None)
        for s in ("unverified", "usable", "verified", "rejected"):
            self.vstatus.addItem(s, s)
        self.life = QComboBox()
        for t, val in (("Active", "active"), ("Archived (retired)", "retired"), ("Deactivated (excluded)", "excluded"),
                       ("All", None)):
            self.life.addItem(t, val)
        self.q = QLineEdit()
        self.q.setPlaceholderText("Title, filename, edition")
        for c in (self.subject, self.role, self.vstatus, self.life):
            c.currentIndexChanged.connect(self.refresh)
        self.q.textChanged.connect(self.refresh)
        v.addLayout(hrow(self.subject, self.role, self.vstatus, self.life, self.q))
        # v0.3.1: sources as cards (default) or the original list. Both stay in step; actions use the selection.
        self.view_cards = button("Cards", None, lambda: self._set_view("cards"))
        self.view_list = button("List", None, lambda: self._set_view("list"))
        for b in (self.view_cards, self.view_list):
            b.setCheckable(True)
        self.count_label = label("", "Muted", False)
        v.addLayout(hrow(self.count_label, None, QLabel("View:"), self.view_cards, self.view_list))
        self.table = Table(["Title", "Subject", "Role", "Type", "Edition", "Rev", "Extraction", "Items", "Verification",
                            "Original"], stretch=0)
        self.table.doubleClicked.connect(self._items)
        self.table.currentCellChanged.connect(lambda r, *_: self._sync_cards(r))
        v.addWidget(self.table, 1)
        self.cards = QListWidget()
        self.cards.setObjectName("Cards")
        self.cards.setViewMode(QListView.IconMode)
        self.cards.setResizeMode(QListView.Adjust)
        self.cards.setMovement(QListView.Static)
        self.cards.setWrapping(True)
        self.cards.setSpacing(8)
        self.cards.setUniformItemSizes(True)
        self.cards.setSelectionMode(QAbstractItemView.SingleSelection)
        self.cards.currentRowChanged.connect(self._card_changed)
        self.cards.itemDoubleClicked.connect(lambda *_: self._items())
        v.addWidget(self.cards, 1)
        self.vset = QComboBox()
        self.vset.addItems(["unverified", "usable", "verified", "rejected"])
        self.vset.setVisible(False)
        more = button("More actions", None, None, "Revisions, notes, verification, archive and delete")
        menu = QMenu(more)
        # v0.15.0: the AI and Verify steps are buttons on each card; the older tools stay available here
        menu.addAction("Find missing files...", lambda: self._import_folder(restore_only=True))   # v0.15.4
        menu.addAction("AI step for this document...", self._classify)
        menu.addAction("Verify this document...", self._verify_selected)
        older = menu.addMenu("Older AI tools")
        older.addAction("Extraction prompt for this source...", self._prompt)
        older.addAction("Paste AI proposals for this source...", self._proposals)
        older.addAction("Process with AI (older queue)...", lambda: self._process(False))
        older.addAction("Process with AI, including sources done before...", lambda: self._process(True))
        menu.addSeparator()
        menu.addAction("Rename...", self._rename)                               # v0.14.2
        menu.addAction("New revision...", self._revision)
        menu.addAction("Open original file", self._open_file)
        menu.addAction("Notes...", self._notes)
        menu.addAction("Add question...", self._add_q)
        menu.addSeparator()
        org = menu.addMenu("Written by")       # v0.12.0
        for k, t in repository.ORIGINS.items():
            org.addAction(t, lambda o=k: self._set_origin(o))
        ver = menu.addMenu("Set verification")
        for status in ("verified", "usable", "unverified", "rejected"):
            ver.addAction(status.capitalize(), lambda st=status: self._set_ver_to(st))
        menu.addSeparator()
        menu.addAction("Archive (retire)...", self._retire)
        menu.addAction("Deactivate (exclude)", self._exclude)
        menu.addAction("Reactivate", self._reactivate)
        menu.addSeparator()
        menu.addAction("Delete permanently...", self._delete)
        menu.addSeparator()
        menu.addAction("Check library against Drive...", lambda: self._check_drive())   # v0.12.0, read-only
        more.setMenu(menu)
        # v0.4.0: several files at once (or drag files onto this page), then one queue for the AI work.
        self.process_btn = button("Next AI step", "Primary", self._next_ai,
                                  "Open the AI step of the next document that still needs it")
        # v0.15.4: a whole folder (and subfolders), and putting missing originals back
        self.folder_btn = button("Import a folder...", None, self._import_folder,
                                 "Import every PDF in a folder and its subfolders (for Google Drive: the Drive "
                                 "folder on this computer). Files already in the library are skipped; missing "
                                 "originals are put back on their cards.")
        # v0.15.3: cards with no text and no work done
        self.empty_btn = button("Empty cards", None, self._empty_cards,
                                "Cards with no text and no work done: remove them, or have Windows read the scans")
        self.empty_btn.setVisible(False)
        self.import_btn = button("Import files...", "Primary", self._import,
                                 "Choose one or more files - or drag files onto this page")
        self.more_btn = more
        self.locked_note = banner("This is a <b>Student</b> computer: books, questions and mark schemes come from your Studio as content packs and are managed there (Settings &gt; Shared content).", "info")
        v.insertWidget(0, self.locked_note)
        v.addLayout(hrow(self.import_btn, self.folder_btn, self.process_btn,
                         button("Items...", None, self._items, "Questions and passages extracted from this source"),
                         self.empty_btn, None, more))
        self.setAcceptDrops(True)
        tabs.addTab(w, "Sources")
        # Search tab
        w = QWidget()
        v = QVBoxLayout(w)
        self.sq = QLineEdit()
        self.sq.setPlaceholderText("Search text, objective codes, filenames, item keys, editions...")
        self.ssub = subject_combo()
        self.sstat = QComboBox()
        self.sstat.addItem("Any status", None)
        for s in ("unverified", "usable", "verified", "rejected", "retired"):
            self.sstat.addItem(s, s)
        v.addLayout(hrow(self.sq, self.ssub, self.sstat, button("Search", "Primary", self._search)))
        self.sq.returnPressed.connect(self._search)
        self.results = Table(["Key", "Type", "Snippet", "Status", "Rev", "Source", "File", "Page"], stretch=2)
        self.results.doubleClicked.connect(lambda *_: self._show_item(self.results.selected_payload()))
        v.addWidget(self.results, 1)
        tabs.addTab(w, "Search")

    def _set_view(self, mode: str):
        self.ctx.settings.set("repository_view", mode)
        self._apply_view()

    def _apply_view(self):
        mode = self.ctx.settings.get("repository_view") or "cards"
        self.view_cards.setChecked(mode == "cards")
        self.view_list.setChecked(mode == "list")
        self.cards.setVisible(mode == "cards")
        self.table.setVisible(mode == "list")

    def _card_changed(self, row: int):
        for i in range(self.cards.count()):
            w = self.cards.itemWidget(self.cards.item(i))
            if w:
                w.set_selected(i == row)
        if 0 <= row < self.table.rowCount() and self.table.currentRow() != row:
            self.table.setCurrentCell(row, 0)

    def _sync_cards(self, row: int):
        if 0 <= row < self.cards.count() and self.cards.currentRow() != row:
            self.cards.setCurrentRow(row)

    CARD_BATCH = 36      # v0.16.4: cards are built in small batches so the window stays responsive

    def _fill_cards(self, rows):
        from app.core import workflow
        self.cards.clear()
        self._card_gen = getattr(self, "_card_gen", 0) + 1
        try:
            steps = workflow.all_steps(self.ctx.db)
        except Exception:  # noqa: BLE001
            steps = {}
        locked = self._locked()
        self._card_batch(self._card_gen, list(rows), 0, steps, locked)
        if not rows:
            it = QListWidgetItem("No sources match. Use 'Import file...' to add a book, test or worksheet.")
            it.setFlags(Qt.NoItemFlags)
            self.cards.addItem(it)

    def _card_batch(self, gen: int, rows: list, start: int, steps: dict, locked: bool):
        if gen != self._card_gen:          # a newer refresh started; drop the rest of this one
            return
        size = QSize(330, 196)
        try:
            self.cards.setUpdatesEnabled(False)
            for r in rows[start:start + self.CARD_BATCH]:
                it = QListWidgetItem()
                it.setSizeHint(size)
                self.cards.addItem(it)
                w = SourceCard(r, self.ctx.hc, None if locked else steps.get(r["source_id"]),
                               lambda rr=dict(r): self.open_ai(rr), lambda rr=dict(r): self.open_verify(rr))
                w.setFixedSize(size - QSize(8, 8))
                self.cards.setItemWidget(it, w)
        except RuntimeError:               # the page was closed meanwhile
            return
        finally:
            try:
                self.cards.setUpdatesEnabled(True)
            except RuntimeError:
                pass
        nxt = start + self.CARD_BATCH
        if nxt < len(rows):
            from PySide6.QtCore import QTimer
            QTimer.singleShot(0, lambda: self._card_batch(gen, rows, nxt, steps, locked))

    def _set_ver_to(self, status: str):
        self.vset.setCurrentText(status)
        self._set_ver()

    def _locked(self) -> bool:
        from app.core import content
        return content.repository_locked(self.ctx.settings, self.ctx.db)

    def refresh(self):
        locked = self._locked()          # v0.6.0: Student computers only look
        self.locked_note.setVisible(locked)
        for w in (self.import_btn, self.folder_btn, self.process_btn, self.more_btn):
            w.setVisible(not locked)
        rows = repository.list_sources(self.ctx.db, self.subject.currentData(), self.role.currentData(),
                                       self.vstatus.currentData(), self.life.currentData(), self.q.text().strip() or None)
        self._apply_view()
        self._fill_cards(rows)
        self.count_label.setText(f"{len(rows)} source(s)" + ("" if locked else " - drag files here to import them"))
        try:      # v0.15.0: documents whose AI step is not finished
            from app.core import workflow
            active = {r["source_id"] for r in repository.list_sources(self.ctx.db, None, None, None, "active", None)}
            n = sum(1 for sid, st in workflow.all_steps(self.ctx.db).items()
                    if sid in active and st["ai"]["state"] in ("pending", "partly"))
        except Exception:  # noqa: BLE001
            n = 0
        self.process_btn.setText(f"Next AI step ({n} to do)" if n else "Next AI step")
        try:
            from app.core import cleanup
            e = 0 if self._locked() else len(cleanup.empty_documents(self.ctx.db, self.ctx.paths, self.ctx.settings))
        except Exception:  # noqa: BLE001
            e = 0
        self.empty_btn.setText(f"Empty cards ({e})")
        self.empty_btn.setVisible(bool(e))
        self.table.fill([[r["title"], SUBJECT_NAMES.get(r["subject_code"] or "", "-"), r["resource_role"], r["source_type"],
                          r["edition"] or "unknown", r["revision_no"] or "-",
                          f"{r['extraction_status']} ({r['pages_with_text']}/{r['page_count']} pages)"
                          if r["revision_no"] else "no file", r["item_count"], r["verification_status"],
                          ("kept" if r["original_retained"] else "not kept") if r["revision_no"] else "-"]
                         for r in rows], rows)

    def _sel(self):
        r = self.table.selected_payload()
        if not r:
            info(self, "Choose a source", "Select a source first (click its card or row).")
        return r

    def _import(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Import books, tests and worksheets", "",
                                                "Supported (*.pdf *.docx *.pptx *.xlsx *.txt *.md *.csv)")
        if paths:
            from app.ui.batch_dialogs import run_batch_import
            run_batch_import(self, self.ctx, [Path(p) for p in paths])

    # ---------------------------------------------------------------- v0.15.0: the two steps
    def open_ai(self, r: dict):
        from app.ui.classify_ui import ClassifyDialog
        ClassifyDialog(self, self.ctx, dict(r)).exec()
        self.ctx.notify("repository")

    def open_verify(self, r: dict):
        win = self.window()
        page = getattr(win, "pages", {}).get("verification")
        if page is None:
            return
        page.set_source(r["source_id"], r["title"])
        win.show_page("verification")

    def _verify_selected(self):
        r = self._sel()
        if r:
            self.open_verify(dict(r))

    def _import_folder(self, restore_only: bool = False):
        from app.ui import folder_import_ui
        folder_import_ui.run(self, self.ctx, restore_only=restore_only)
        self.ctx.notify("repository")

    def _empty_cards(self):
        from app.ui.cleanup_ui import EmptyCardsDialog
        EmptyCardsDialog(self, self.ctx).exec()
        self.ctx.notify("repository")

    def _next_ai(self):
        from app.core import workflow
        steps = workflow.all_steps(self.ctx.db)
        for r in repository.list_sources(self.ctx.db, None, None, None, "active", None):
            st = steps.get(r["source_id"], {}).get("ai", {})
            if st.get("state") in ("pending", "partly"):
                self.open_ai(dict(r))
                return
        info(self, "Next AI step", "Every active document has had its AI step. You can still open any document's "
                                   "AI button to run it again.")

    def _process(self, include_processed: bool):
        from app.ui.batch_dialogs import ProcessQueueDialog
        ProcessQueueDialog(self, self.ctx, include_processed).exec()
        self.ctx.notify("repository")

    def dragEnterEvent(self, ev):
        if ev.mimeData().hasUrls() and any(u.isLocalFile() for u in ev.mimeData().urls()):
            ev.acceptProposedAction()

    def dropEvent(self, ev):
        if self._locked():
            return
        files = [Path(u.toLocalFile()) for u in ev.mimeData().urls() if u.isLocalFile()]
        files = [f for f in files if f.is_file()]
        if files:
            ev.acceptProposedAction()
            from app.ui.batch_dialogs import run_batch_import
            run_batch_import(self, self.ctx, files)

    def _do_import(self, path, meta):
        try:
            out = repository.import_file(self.ctx.db, self.ctx.paths, self.ctx.settings, path, meta,
                                         extractor=background_extractor(self, busy=True))
        except repository.RepositoryError as exc:
            warn(self, "Import", str(exc))
            return
        except Exception as exc:
            show_error(self, "The file could not be imported.", exc)
            return
        if out["outcome"] == "duplicate":
            info(self, "Already imported", f"This exact file is already in the repository: {out.get('where') or out['title']}. "
                                           "No copy was stored. If you cannot see it, set the Library's filters to "
                                           "any subject and any status.")
        else:
            ex = out["extraction"]
            msg = f"Imported. {ex.quality}"
            if out.get("duplicate_of"):       # v0.15.0
                msg += (f"\n\nThis file is identical to {out['duplicate_of']}. Both are kept - compare them in "
                        "Library > Duplicates.")
            if ex.warnings:
                msg += "\n\n" + "\n".join(ex.warnings[:5])
            msg += ("\n\nNext: use 'Extraction prompt...' to have an AI propose questions and objective mappings, then "
                    "'Paste AI proposals...' to bring them back for verification.")
            info(self, "Imported", msg)
        self.ctx.notify("repository")

    def _revision(self):
        r = self._sel()
        if not r:
            return
        path, _ = QFileDialog.getOpenFileName(self, "New revision", "", "Supported (*.pdf *.docx *.pptx *.xlsx *.txt *.md *.csv)")
        if not path:
            return
        d = ImportDialog(self, self.ctx, Path(path), r)
        if d.exec():
            m = d.meta()
            m["new_revision_of"] = r["source_id"]
            self._do_import(Path(path), m)

    def _items(self, *_):
        r = self._sel()
        if r:
            SourceItemsDialog(self, self.ctx, r).exec()
            self.refresh()

    def _prompt(self):
        r = self._sel()
        if not r:
            return
        d = QDialog(self)
        d.setWindowTitle("AI extraction prompt")
        d.resize(860, 680)
        v = QVBoxLayout(d)
        v.addWidget(label("Paste this into an AI chat (attach the original PDF too if the text is incomplete). It will "
                          "propose questions, mark schemes and mappings as JSON. Bring the answer back with "
                          "'Paste AI proposals...'. Nothing becomes verified automatically.", "Muted"))
        p_from, p_to = QSpinBox(), QSpinBox()
        p_from.setRange(0, 9999)
        p_to.setRange(0, 9999)
        p_from.setPrefix("from page ")
        p_to.setPrefix("to page ")
        p_from.setSpecialValueText("from start")
        p_to.setSpecialValueText("to end")
        ed = QPlainTextEdit()
        ed.setReadOnly(True)

        def gen():
            codes = [(o["lo_code"], o["lo_text"]) for o in curriculum.objectives(self.ctx.db, r["subject_code"])]
            ed.setPlainText(repository.item_extraction_prompt(self.ctx.db, r["source_id"], codes,
                                                              p_from.value() or None, p_to.value() or None))
        v.addLayout(hrow(p_from, p_to, button("Generate", None, gen), None,
                         button("Copy", "Primary", lambda: copy_to_clipboard(ed.toPlainText()))))
        v.addWidget(ed, 1)
        gen()
        d.exec()

    def _proposals(self):
        r = self._sel()
        if not r:
            return
        d = QDialog(self)
        d.setWindowTitle(f"Paste AI proposals - {r['title']}")
        d.resize(760, 560)
        v = QVBoxLayout(d)
        v.addWidget(label("Paste the JSON the AI returned. Items are stored as unverified drafts with their provenance; codes "
                          "that are not in the curriculum register are rejected, never substituted.", "Muted"))
        ed = QPlainTextEdit()
        v.addWidget(ed, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Store proposals")
        bb.accepted.connect(d.accept)
        bb.rejected.connect(d.reject)
        v.addWidget(bb)
        if not d.exec():
            return
        codes = {o["lo_code"] for o in curriculum.objectives(self.ctx.db)}
        try:
            st = repository.apply_proposals(self.ctx.db, self.ctx.settings, r["source_id"], ed.toPlainText(), codes)
        except repository.RepositoryError as exc:
            warn(self, "Proposals", str(exc))
            return
        except Exception as exc:
            show_error(self, "The proposals could not be stored.", exc)
            return
        msg = (f"Stored {st['items']} item(s), {st['mappings']} mapping(s) and {st['prerequisites']} prerequisite "
               f"proposal(s). {st['auto_approved']} auto-approved under your confidence rules.")
        if st["rejected_codes"]:
            msg += f"\n\nRejected unknown objective codes: {', '.join(st['rejected_codes'][:10])}"
        if st["skipped"]:
            msg += "\n\nSkipped: " + "; ".join(st["skipped"][:8])
        info(self, "Proposals stored", msg + "\n\nThey are now in the Verification queue.")
        self.ctx.notify("repository")

    def _open_file(self):
        r = self._sel()
        if not r:
            return
        if not r.get("stored_path"):
            warn(self, "Original not kept", "The original file was not retained for this source.")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.ctx.paths.root / r["stored_path"])))

    def _notes(self):
        r = self._sel()
        if r:
            NotesDialog(self, self.ctx, "source", r["source_key"]).exec()

    def _set_ver(self):
        r = self._sel()
        if r:
            repository.set_source_status(self.ctx.db, r["source_id"], verification=self.vset.currentText(),
                                         reviewer=self.ctx.settings.get("display_name") or "")
            self.ctx.notify("repository")

    def _retire(self):
        r = self._sel()
        if not r:
            return
        d = QDialog(self)
        d.setWindowTitle("Retire source")
        form = QFormLayout(d)
        rep = QComboBox()
        rep.addItem("No known replacement", None)
        for s in repository.list_sources(self.ctx.db):
            if s["source_id"] != r["source_id"]:
                rep.addItem(s["title"], s["source_id"])
        why = QLineEdit()
        form.addRow(label("Retired sources are left out of future sessions but kept for historical sessions.", "Muted"))
        form.addRow("Replaced by", rep)
        form.addRow("Reason", why)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(d.accept)
        bb.rejected.connect(d.reject)
        form.addRow(bb)
        if d.exec():
            repository.set_source_status(self.ctx.db, r["source_id"], lifecycle="retired", superseded_by=rep.currentData(),
                                         reviewer=self.ctx.settings.get("display_name") or "", comment=why.text())
            self.ctx.notify("repository")

    def _exclude(self):
        r = self._sel()
        if r and ask(self, "Exclude", f"Exclude '{r['title']}' from all future use? Historical sessions that used it keep "
                                      "their references.", "Exclude"):
            repository.set_source_status(self.ctx.db, r["source_id"], lifecycle="excluded",
                                         reviewer=self.ctx.settings.get("display_name") or "",
                                         comment="excluded by user")
            self.ctx.notify("repository")

    def _reactivate(self):
        r = self._sel()
        if not r:
            return
        if r["lifecycle_status"] == "active":
            info(self, "Already active", f"'{r['title']}' is already active.")
            return
        repository.set_source_status(self.ctx.db, r["source_id"], lifecycle="active",
                                     reviewer=self.ctx.settings.get("display_name") or "", comment="reactivated by user")
        self.ctx.notify("repository")

    def _delete(self):
        r = self._sel()
        if not r:
            return
        try:
            usage = repository.source_usage(self.ctx.db, r["source_id"])
        except Exception as exc:
            show_error(self, "The source could not be checked.", exc)
            return
        d = DeleteSourceDialog(self, usage)
        if not d.exec():
            return
        # v0.12.0: a safety backup is always made first, and the reason is recorded in the change log
        from app.core import backup
        try:
            bfile = backup.create_backup(self.ctx.db, self.ctx.paths, self.ctx.settings, "pre-delete")
        except Exception as exc:
            show_error(self, "The safety backup failed, so nothing was deleted.", exc)
            return
        try:
            repository.delete_source(self.ctx.db, self.ctx.paths, r["source_id"], reason=d.reason(),
                                     confirmed_by=self.ctx.settings.get("display_name") or "",
                                     backup_file=str(bfile))
        except Exception as exc:
            show_error(self, "The source could not be deleted. Nothing was changed.", exc)
            return
        info(self, "Deleted", f"'{usage['title']}' was removed from the library. A backup was made first "
             f"({bfile.name}), the original file was kept in the preserved folder, and your reason was "
             "recorded. Other sources were not changed.")
        self.ctx.notify("repository")

    def _rename(self):
        r = self._sel()
        if not r:
            return
        from PySide6.QtWidgets import QInputDialog
        name, ok = QInputDialog.getText(self, "Rename", "New title for this document:", text=r["title"])
        name = (name or "").strip()
        if not ok or not name or name == r["title"]:
            return
        try:
            repository.rename_source(self.ctx.db, r["source_id"], name, self.ctx.settings.get("display_name") or "")
        except Exception as exc:  # noqa: BLE001
            show_error(self, "The title could not be changed.", exc)
            return
        self.ctx.notify("repository")

    def _classify(self):
        r = self._sel()
        if r:
            self.open_ai(dict(r))

    def _set_origin(self, origin: str):
        r = self._sel()
        if not r:
            return
        try:
            repository.update_source_meta(self.ctx.db, r["source_id"], {"origin": origin})
        except Exception as exc:  # noqa: BLE001
            show_error(self, "Could not be saved.", exc)
            return
        self.ctx.notify("repository")

    def _check_drive(self, deep: bool = False):
        """v0.12.0: read-only check of every original against the Drive master folder."""
        from app.core import content, reconcile
        folder = content.config(self.ctx.settings)["folder"]
        problem = content.folder_problem(folder)
        if problem:
            warn(self, "Check library against Drive", problem)
            return
        try:
            chk = reconcile.plan(self.ctx.db, self.ctx.paths.root, folder, deep=deep)
            run_responsive(reconcile.scan, chk, busy_text="Checking the library against Drive...", parent=self,
                           with_progress=True)
            report = reconcile.write_report(chk, self.ctx.paths.exports)
        except Exception as exc:  # noqa: BLE001
            show_error(self, "The check could not be finished. Nothing was changed.", exc)
            return
        DriveCheckDialog(self, chk, report).exec()

    def _add_q(self):
        r = self.table.selected_payload()
        d = AddQuestionDialog(self, self.ctx, r)
        if d.exec():
            try:
                fields, maps = d.value()
                repository.add_manual_item(self.ctx.db, fields, maps)
                info(self, "Added", "The question was added as unverified and is in the verification queue.")
                self.ctx.notify("repository")
            except Exception as exc:
                show_error(self, "The question could not be added.", exc)

    def _search(self):
        rows = repository.search(self.ctx.db, self.sq.text(), self.ssub.currentData(), None, self.sstat.currentData())
        self.results.fill([[r["item_key"], r["item_type"], (r["snippet"] or "").replace("\n", " "), r["review_status"],
                            r["revision_no"], r["title"] or "-", r["original_filename"] or "-", r["page_ref"] or ""]
                           for r in rows], rows)

    def _show_item(self, r):
        if r:
            it = repository.get_item(self.ctx.db, item_id=r["item_id"])
            TextDialog(self, it["item_key"], "\n".join(f"{k}: {v}" for k, v in it.items() if v not in (None, ""))).exec()


class DeleteSourceDialog(QDialog):
    """Confirmation before permanently deleting one uploaded source."""

    def __init__(self, parent, usage: dict):
        super().__init__(parent)
        self.setWindowTitle("Delete source permanently")
        self.resize(680, 520)
        v = QVBoxLayout(self)
        lines = [f"<b>Permanently delete '{esc(usage['title'])}'?</b> This cannot be undone.<br><br>"
                 f"This removes: {usage['revisions']} uploaded file version(s) and the stored original(s), "
                 f"{usage['passages']} extracted page(s)/section(s), {usage['items']} question / mark-scheme item(s), "
                 f"{usage['mappings']} objective mapping(s), and this source's notes, flags and verification history.<br><br>"
                 "<b>Not affected:</b> every other source in the repository, the curriculum register, and student "
                 "progress."]
        if usage["evidence_uses"]:
            lines.append(f"<br><br>Its questions were used in {usage['sessions']} past session(s) "
                         f"({usage['evidence_uses']} answer(s)). Those records keep their own copy of the question and marks, "
                         "so scores and history stay the same, but they will no longer link back to this source.")
        if usage["replaces_others"]:
            lines.append(f"<br><br>{usage['replaces_others']} archived source(s) name this one as their replacement; that "
                         "link will be cleared.")
        lines.append("<br><br>To keep it but stop using it, choose <i>Archive</i> or <i>Deactivate</i> instead.")
        lines.append("<br><br>A safety backup is always made first, and the original file is kept in the "
                     "preserved folder.")
        v.addWidget(banner("".join(lines), "err"))
        v.addWidget(QLabel("<b>Why must it be deleted?</b> (required - kept in the change log)"))
        self.why = QPlainTextEdit()
        self.why.setPlaceholderText("For example: the same book was uploaded twice; keep the newer copy.")
        self.why.setMaximumHeight(90)
        v.addWidget(self.why)
        self.confirm = QLineEdit()
        self.confirm.setPlaceholderText("Type DELETE to confirm")
        v.addWidget(self.confirm)
        bb = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.ok = bb.addButton("Delete permanently", QDialogButtonBox.AcceptRole)
        self.ok.setEnabled(False)
        check = lambda: self.ok.setEnabled(self.confirm.text().strip() == "DELETE" and bool(self.reason()))  # noqa: E731
        self.confirm.textChanged.connect(check)
        self.why.textChanged.connect(check)
        self.ok.clicked.connect(self.accept)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        v.addStretch(1)

    def reason(self) -> str:
        return self.why.toPlainText().strip()


class DriveCheckDialog(QDialog):
    """v0.12.0: the result of the read-only library check. Problems first; nothing can be changed from here."""

    def __init__(self, page, chk, report: Path):
        super().__init__(page)
        from app.core import reconcile
        self.page, self.report = page, report
        self.setWindowTitle("Library check against Drive")
        self.resize(1000, 620)
        v = QVBoxLayout(self)
        bad = sum(chk.counts()[k] for k in reconcile.PROBLEMS)
        v.addWidget(banner(esc(reconcile.summary_text(chk)).replace("\n", "<br>"), "warn" if bad else "ok"))
        self.table = Table(["Status", "Title", "Rev", "Questions", "Mark schemes", "What it means"], stretch=5)
        rows = sorted(chk.rows, key=lambda r: (r.status not in reconcile.PROBLEMS, r.status != "only_here",
                                               r.title.lower()))
        data = [[reconcile.STATUS[r.status][0], r.title, r.revision_no or "-", r.questions, r.mark_schemes,
                 reconcile.STATUS[r.status][1] + (f" ({r.note})" if r.note else "")] for r in rows]
        data += [[reconcile.STATUS["unknown_in_drive"][0], Path(x).name, "-", "", "",
                  reconcile.STATUS["unknown_in_drive"][1]] for x in chk.extra]
        self.table.fill(data, rows + chk.extra)
        v.addWidget(self.table, 1)
        deep = button("Check byte for byte (slower)", None, self._deep,
                      "Also compares the contents of every file, not only its size. Drive may download files.")
        deep.setVisible(not chk.deep)
        v.addLayout(hrow(button("Open report", None, self._open, str(report)), deep, None,
                         button("Close", "Primary", self.accept)))

    def _open(self):
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.report)))

    def _deep(self):
        self.accept()
        self.page._check_drive(deep=True)


class SourceItemsDialog(QDialog):
    def __init__(self, parent, ctx, src):
        super().__init__(parent)
        self.setWindowTitle(f"Items - {src['title']}")
        self.resize(980, 640)
        v = QVBoxLayout(self)
        inc = QCheckBox("Show extracted pages/sections")
        t = Table(["Key", "Type", "Label", "Page", "Text", "Marks", "Status", "Conf.", "Rev"], stretch=4)

        def fill():
            items = repository.source_items(ctx.db, src["source_id"], inc.isChecked())
            t.fill([[i["item_key"], i["item_type"], f"{i['question_label'] or ''}{i['subpart_label'] or ''}",
                     i["page_ref"] or "", (i["body_text"] or "")[:200].replace("\n", " "),
                     "" if i["max_marks"] is None else f"{i['max_marks']:g}", i["review_status"],
                     i["extraction_confidence"] + (" (uncertain)" if i["extraction_uncertain"] else ""), i["revision_no"]]
                    for i in items], items)
        inc.toggled.connect(fill)
        t.doubleClicked.connect(lambda *_: t.selected_payload() and TextDialog(
            self, t.selected_payload()["item_key"], t.selected_payload()["body_text"] or "").exec())
        revs = [dict(r) for r in ctx.db.repo.execute("SELECT * FROM source_revisions WHERE source_id=? ORDER BY revision_no",
                                                     (src["source_id"],))]
        v.addWidget(label("Revisions: " + "; ".join(f"r{r['revision_no']} {r['original_filename']} ({r['extraction_status']}, "
                                                    f"{ctx.fmt_date(r['imported_at'])}){' current' if r['is_current'] else ''}"
                                                    for r in revs), "Small"))
        v.addWidget(inc)
        v.addWidget(t, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        fill()


class NotesDialog(QDialog):
    def __init__(self, parent, ctx, etype, ref):
        super().__init__(parent)
        self.setWindowTitle(f"Notes - {ref}")
        self.resize(640, 460)
        v = QVBoxLayout(self)
        v.addWidget(label("Dated notes, kept separate from verified curriculum content.", "Muted"))
        lst = QTextBrowser()
        v.addWidget(lst, 1)
        ed = QLineEdit()
        kind = QComboBox()
        kind.addItems(["personal", "reviewer"])

        def fill():
            lst.setHtml("".join(f"<p><b>{esc(n['created_at'])}</b> {esc(n['author'])} ({n['note_kind']}): {esc(n['note_text'])}</p>"
                                for n in repository.notes_for(ctx.db, etype, ref)) or "<p>No notes yet.</p>")

        def add():
            if ed.text().strip():
                repository.add_note(ctx.db, etype, ref, ed.text().strip(), ctx.settings.get("display_name") or "",
                                    kind.currentText())
                ed.clear()
                fill()
        v.addLayout(hrow(ed, kind, button("Add", "Primary", add)))
        fill()


class AddQuestionDialog(QDialog):
    def __init__(self, parent, ctx, src):
        super().__init__(parent)
        self.setWindowTitle("Add a question")
        self.resize(640, 560)
        self.src = src
        form = QFormLayout(self)
        self.subject = subject_combo("Choose subject")
        if src and src.get("subject_code"):
            self.subject.setCurrentIndex(self.subject.findData(src["subject_code"]))
        self.body = QPlainTextEdit()
        self.answer = QPlainTextEdit()
        self.answer.setMaximumHeight(80)
        self.marks = QLineEdit()
        self.page = QLineEdit()
        self.lo = QComboBox()
        for o in curriculum.objectives(ctx.db):
            self.lo.addItem(f"{o['lo_code']} - {o['lo_text'][:70]}", o["lo_code"])
        self.bloom = QComboBox()
        self.bloom.addItem("not set", None)
        for b in BLOOM_LEVELS:
            self.bloom.addItem(b, b)
        form.addRow("Source", label(src["title"] if src else "None (entered by hand)"))
        for k, w in (("Subject", self.subject), ("Question", self.body), ("Answer / mark scheme", self.answer),
                     ("Max marks", self.marks), ("Page", self.page), ("Objective", self.lo), ("Bloom's level", self.bloom)):
            form.addRow(k, w)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        form.addRow(bb)

    def value(self):
        m = self.marks.text().strip()
        return ({"item_type": "question", "subject_code": self.subject.currentData(), "body_text": self.body.toPlainText(),
                 "answer_text": self.answer.toPlainText() or None, "max_marks": float(m) if m else None,
                 "page_ref": self.page.text() or None, "source_id": self.src["source_id"] if self.src else None},
                [{"lo_code": self.lo.currentData(), "bloom_level": self.bloom.currentData(), "rationale": "entered by hand"}])


# ============================================================= CURRICULUM
class CurriculumPage(Page):
    def __init__(self, ctx: AppContext):
        super().__init__(ctx, "Curriculum register", "The Stage 9 learning objectives every report and score refers to. "
                                                     "Objective codes and wording must come from the official framework.")
        self.dyn = QVBoxLayout()
        self.body.addLayout(self.dyn)
        f, lay = card("Load or update objectives")
        lay.addWidget(label(
            "<b>Recommended route:</b> 1) Choose a subject and click <i>Extraction prompt</i>. 2) Paste the prompt into an AI "
            "chat together with the official framework PDF (or its Stage 9 pages). 3) Paste the JSON it returns with "
            "<i>Paste curriculum JSON</i>. The app rejects missing codes and duplicates. You can also load a CSV with the "
            "columns subject_code, topic_name, lo_code, lo_text (optional: topic_code, page, required, checkpoint_assessed, "
            "source_ref). Reloading keeps existing objective IDs, so historical evidence stays linked."))
        self.subj = QComboBox()
        for c, n, _ in SUBJECTS:
            self.subj.addItem(n, c)
        lay.addLayout(hrow(self.subj, button("Extraction prompt...", None, self._prompt),
                           button("Paste curriculum JSON...", "Primary", self._paste),
                           button("Load CSV / JSON file...", None, self._file), button("Save CSV template...", None, self._tmpl),
                           None, button("Short names with AI...", None, self._short_names)))
        self.load_card = f
        self.body.addWidget(f)
        self.table = Table(["Subject", "Topic", "Code", "Objective", "Required", "Checkpoint-sampled", "Page"], stretch=3)
        self.table.setMinimumHeight(360)
        self.body.addWidget(self.table)

    def refresh(self):
        clear_layout(self.dyn)
        db = self.ctx.db
        from app.core import content
        locked = content.repository_locked(self.ctx.settings, db)    # v0.6.0: the curriculum comes with content packs
        self.load_card.setVisible(not locked)
        if locked:
            self.dyn.addWidget(banner("The curriculum on this Student computer comes with each content pack from your "
                                      "Studio.", "info"))
        ed = db.student.execute("SELECT * FROM curriculum_editions ORDER BY loaded_at DESC LIMIT 1").fetchone()
        counts = {c: len(curriculum.objectives(db, c)) for c, _, _ in SUBJECTS}
        if ed:
            self.dyn.addWidget(banner(f"<b>{ed['title']}</b> ({ed['version_label'] or ''})<br>Source: {ed['source_ref'] or '-'}"
                                      f" &middot; loaded {self.ctx.fmt_date(ed['loaded_at'], True)}<br>"
                                      + " &middot; ".join(f"{SUBJECT_NAMES[c]}: {n} objectives" for c, n in counts.items()),
                                      "warn" if ed["is_demo"] else "ok"))
        else:
            self.dyn.addWidget(banner(f"No objectives loaded. This app accepts the edition: <b>{CURRICULUM_EDITION['title']}</b> "
                                      f"- {CURRICULUM_EDITION['version_label']}.", "err"))
        rows = curriculum.objectives(db)
        self.table.fill([[r["subject_name"], r["topic_name"], r["lo_code"], r["lo_text"], "yes" if r["required"] else "no",
                          {None: "unknown", 1: "yes", 0: "no"}[r["checkpoint_assessed"]], r["source_page"] or ""]
                         for r in rows], rows)

    def _short_names(self):
        """v0.8.0: the new screens show a few plain words per objective; the AI writes them once."""
        d = QDialog(self)
        d.setWindowTitle("Short names for objectives")
        d.resize(820, 640)
        v = QVBoxLayout(d)
        v.addWidget(label("1) Copy this prompt into an AI chat. 2) Paste its answer below. The official wording is not "
                          "changed; the short names only label objectives on the Today and Learn screens.", "Muted"))
        prompt = QPlainTextEdit()
        prompt.setReadOnly(True)
        only_missing = QCheckBox("Only objectives without a short name")
        only_missing.setChecked(True)

        def gen():
            prompt.setPlainText(curriculum.short_names_prompt(self.ctx.db, only_missing.isChecked()))
        only_missing.toggled.connect(gen)
        v.addLayout(hrow(only_missing, None, button("Copy prompt", "Primary",
                                                    lambda: copy_to_clipboard(prompt.toPlainText()))))
        v.addWidget(prompt, 1)
        answer = QPlainTextEdit()
        answer.setPlaceholderText("Paste the AI's answer here")
        v.addWidget(answer, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Save names")
        bb.accepted.connect(d.accept)
        bb.rejected.connect(d.reject)
        v.addWidget(bb)
        gen()
        if d.exec() != QDialog.Accepted or not answer.toPlainText().strip():
            return
        try:
            res = curriculum.apply_short_names(self.ctx.db, answer.toPlainText())
        except Exception as exc:  # noqa: BLE001
            warn(self, "Names not saved", f"Nothing was changed. The answer could not be read:\n\n{exc}")
            return
        info(self, "Short names saved", f"Saved {res['saved']} short name(s)."
             + (f" Skipped {len(res['skipped'])} that were unknown codes or too long." if res["skipped"] else ""))
        self.ctx.notify("curriculum")

    def _prompt(self):
        code = self.subj.currentData()
        srcs = [s for s in repository.list_sources(self.ctx.db) if s["resource_role"] == "curriculum"]
        text = ""
        if srcs and ask(self, "Include source text?", f"Include the extracted text of '{srcs[0]['title']}' in the prompt? "
                                                      "(Choose No to attach the PDF in the AI chat instead.)", "Include", "No"):
            text = "\n".join((i["body_text"] or "") for i in repository.source_items(self.ctx.db, srcs[0]["source_id"], True)
                             if i["item_type"] == "passage")
        TextDialog(self, "Curriculum extraction prompt", curriculum.curriculum_extraction_prompt(code, text[:60000])).exec()

    def _load_text(self, text: str):
        try:
            data = curriculum.parse_curriculum_text(text)
            stats = curriculum.load_curriculum(self.ctx.db, data, is_demo=self.ctx.db.demo)
        except curriculum.CurriculumError as exc:
            warn(self, "Curriculum not loaded", f"Nothing was changed. Please fix these problems:\n\n{exc}")
            return
        except Exception as exc:
            show_error(self, "The curriculum could not be loaded.", exc)
            return
        msg = (f"Added {stats['objectives_added']} objective(s), updated {stats['objectives_updated']}, "
               f"{stats['topics_added']} new topic(s).")
        if stats["wording_changed"]:
            msg += ("\n\nWording changed for: " + ", ".join(stats["wording_changed"][:20]) +
                    "\nEarlier evidence for these objectives should be reviewed against the new wording.")
            for c in stats["wording_changed"]:
                repository.flag(self.ctx.db, "content_flag", "objective", c, None,
                                "Objective wording changed on curriculum reload; review earlier evidence.", "medium")
        info(self, "Curriculum loaded", msg)
        self.ctx.notify("curriculum")

    def _paste(self):
        d = QDialog(self)
        d.setWindowTitle("Paste curriculum JSON")
        d.resize(760, 560)
        v = QVBoxLayout(d)
        ed = QPlainTextEdit()
        ed.setPlaceholderText(json.dumps(curriculum.CURRICULUM_JSON_EXAMPLE, indent=2))
        v.addWidget(ed, 1)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Check and load")
        bb.accepted.connect(d.accept)
        bb.rejected.connect(d.reject)
        v.addWidget(bb)
        if d.exec():
            self._load_text(ed.toPlainText())

    def _file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Curriculum file", "", "Curriculum (*.csv *.json *.txt)")
        if path:
            raw = Path(path).read_bytes()
            for enc in ("utf-8-sig", "cp1252"):
                try:
                    self._load_text(raw.decode(enc))
                    return
                except UnicodeDecodeError:
                    continue

    def _tmpl(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save template", "stage9_curriculum_template.csv", "CSV (*.csv)")
        if path:
            Path(path).write_text("subject_code,topic_name,topic_code,lo_code,lo_text,page,required,checkpoint_assessed,source_ref\n"
                                  "MATH,<strand - sub-strand>,,<exact code>,<exact wording>,,1,,<framework title and version>\n",
                                  encoding="utf-8")


# ========================================================= IMPROVEMENT LOG
class ErrorLogPage(Page):
    def __init__(self, ctx: AppContext):
        super().__init__(ctx, "Improvement log", "Repository and system problems - bad extraction, wrong topic, missing "
                                                 "sources, poor retrieval, questionable content. Review the highest-impact "
                                                 "items weekly; they are kept separate from the student's learning errors.",
                         scroll=False)
        self.status = QComboBox()
        for t, v in (("Open", "open"), ("Fixed", "fixed"), ("Tolerated", "accepted_tolerated"), ("Unresolved", "unresolved"),
                     ("All", None)):
            self.status.addItem(t, v)
        self.status.currentIndexChanged.connect(self.refresh)
        self.body.addLayout(hrow(self.status, None))
        self.table = Table(["Impact", "Category", "About", "Description", "Session", "Raised", "Status"], stretch=3)
        self.body.addWidget(self.table, 1)
        self.new_status = QComboBox()
        self.new_status.addItems(["fixed", "accepted_tolerated", "unresolved", "open"])
        self.note = QLineEdit()
        self.note.setPlaceholderText("What was done")
        self.body.addLayout(hrow(None, self.note, self.new_status, button("Update", "Primary", self._upd)))

    def refresh(self):
        rows = repository.error_log(self.ctx.db, self.status.currentData())
        self.table.fill([[r["impact"], r["category"].replace("_", " "), f"{r['entity_type'] or ''} {r['entity_ref'] or ''}",
                          r["description"], r["session_ref"] or "", self.ctx.fmt_date(r["created_at"]), r["status"]]
                         for r in rows], rows)

    def _upd(self):
        r = self.table.selected_payload()
        if r:
            repository.resolve_error(self.ctx.db, r["error_id"], self.new_status.currentText(), self.note.text())
            self.note.clear()
            self.refresh()
