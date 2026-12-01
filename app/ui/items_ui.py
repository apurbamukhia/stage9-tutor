"""Review > All items (v0.15.5, Studio): find any question, mark scheme or guidance at any time - also accepted
ones - by ID, words, question number or document; see its history; correct, accept, reject, set aside or bring
it back. Meant for when a learner or parent reports a problem (session reports carry the question ID)."""
from __future__ import annotations

from html import escape

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QInputDialog, QLineEdit, QSplitter, QTextBrowser, QVBoxLayout, QWidget

from app.config import SUBJECT_NAMES
from app.core import repository
from app.ui.widgets import AppContext, Page, Table, button, hrow, label, show_error, warn

STATUS_WORDS = {"verified": "Accepted", "unverified": "Not checked", "usable": "Not checked", "rejected": "Rejected",
                "retired": "Set aside"}
TYPES = {"": "Any type", "question": "Questions", "mark_scheme": "Mark schemes", "explanation": "Guidance / explanations",
         "solution": "Worked solutions"}


class AllItemsPage(Page):
    def __init__(self, ctx: AppContext):
        super().__init__(ctx, "All items", "Find any question or mark scheme - by its ID (from a report), words, "
                                           "question number or document - and fix it, whatever its status.",
                         scroll=False)
        self.q = QLineEdit()
        self.q.setPlaceholderText("ID (e.g. QST-1A2B3C4D), words, question number (7a) or document title")
        self.q.returnPressed.connect(self.refresh)
        self.subject = QComboBox()
        self.subject.addItem("Any subject", None)
        for code, name in SUBJECT_NAMES.items():
            self.subject.addItem(name, code)
        self.status = QComboBox()
        for k, t in repository.SEARCH_STATUS.items():
            self.status.addItem(t, k)
        self.type = QComboBox()
        for k, t in TYPES.items():
            self.type.addItem(t, k)
        for w in (self.subject, self.status, self.type):
            w.currentIndexChanged.connect(self.refresh)
        self.body.addLayout(hrow(self.q, self.subject, self.status, self.type, button("Search", "Primary", self.refresh)))
        self.note = label("", "Small")
        self.body.addWidget(self.note)
        split = QSplitter(Qt.Vertical)
        self.table = Table(["ID", "Type", "Q", "Document", "Status", "Confidence", "Text"], stretch=6)
        self.table.itemSelectionChanged.connect(self._show)
        split.addWidget(self.table)
        lower = QWidget()
        lv = QVBoxLayout(lower)
        lv.setContentsMargins(0, 6, 0, 0)
        self.detail = QTextBrowser()
        lv.addWidget(self.detail, 1)
        self.correct_btn = button("Correct...", None, self._correct, "Edit the wording, answer, marks... - kept as a "
                                                                      "new version; the old one stays in the history")
        self.accept_btn = button("Accept", "Primary", lambda: self._decide("approve"))
        self.reject_btn = button("Reject", "Danger", lambda: self._decide("reject"))
        self.aside_btn = button("Set aside", None, lambda: self._decide("retire"))
        self.back_btn = button("Bring back", None, self._bring_back, "Rejected or set aside -> not checked again")
        lv.addLayout(hrow(self.correct_btn, None, self.back_btn, self.aside_btn, self.reject_btn, self.accept_btn))
        split.addWidget(lower)
        split.setSizes([330, 330])
        self.body.addWidget(split, 1)
        self._sync_buttons(None)

    def refresh(self):
        try:
            rows = repository.search_items(self.ctx.db, self.q.text(), self.subject.currentData(),
                                           self.status.currentData(), self.type.currentData() or None)
        except Exception as exc:  # noqa: BLE001
            self.note.setText(f"Search failed: {exc}")
            return
        self.rows = rows
        data = []
        for r in rows:
            st = STATUS_WORDS.get(r["review_status"], r["review_status"])
            if r["review_status"] == "verified" and r["auto"]:
                st = "Accepted automatically"
            data.append([r["item_key"], r["item_type"].replace("_", " "),
                         f"{r['question_label'] or ''}{r['subpart_label'] or ''}", r["source_title"] or "-", st,
                         r["extraction_confidence"] or "-", (r["body_text"] or "").replace("\n", " ")[:140]])
        self.table.fill(data, rows)
        self.note.setText(f"{len(rows)} item(s)" + (" (first 300 shown - narrow the search)" if len(rows) >= 300 else "")
                          + ".")
        self._sync_buttons(None)
        self.detail.setHtml("")

    def _sync_buttons(self, r):
        st = r["review_status"] if r else None
        self.correct_btn.setEnabled(bool(r))
        self.accept_btn.setEnabled(bool(r) and (st != "verified" or r.get("auto")))
        self.reject_btn.setEnabled(bool(r) and st not in ("rejected",))
        self.aside_btn.setEnabled(bool(r) and st not in ("retired",))
        self.back_btn.setEnabled(bool(r) and st in ("rejected", "retired"))

    def _show(self):
        r = self.table.selected_payload()
        self._sync_buttons(r)
        if not r:
            return
        db = self.ctx.db
        h = repository.item_history(db, r["item_key"])
        ms = repository.bundle_mark_scheme(db, r) if r["item_type"] == "question" else None
        html = [f"<h3>{escape(r['item_key'])} - {escape(r['item_type'].replace('_', ' '))}"
                f"{(' Q' + escape(r['question_label'] or '') + escape(r['subpart_label'] or '')) if r['question_label'] else ''}</h3>",
                f"<p><b>Document:</b> {escape(r['source_title'] or '-')} ({escape(r['source_key'] or '-')}), page "
                f"{escape(str(r['page_ref'] or '-'))} · <b>Marks:</b> {r['max_marks'] if r['max_marks'] is not None else '-'}"
                f" · <b>Confidence:</b> {escape(r['extraction_confidence'] or '-')}</p>",
                f"<p style='white-space:pre-wrap'>{escape(r['body_text'] or '')}</p>"]
        if r["answer_text"]:
            html.append(f"<p><b>Answer:</b> {escape(r['answer_text'])}</p>")
        if ms:
            html.append(f"<p><b>Mark scheme ({escape(ms['item_key'])}):</b></p>"
                        f"<p style='white-space:pre-wrap'>{escape(ms['body_text'] or '')}</p>")
        if h["mappings"]:
            html.append("<p><b>Objectives:</b> " + ", ".join(
                f"{escape(m['lo_code'])} ({escape(m['bloom_level'] or '-')}, {escape(m['status'])}"
                + (", automatically" if m["reviewed_by"] == repository.AUTO_WHO else "") + ")" for m in h["mappings"])
                + "</p>")
        hist = [f"version {v['revision_no']} ({escape(v['created_at'][:16])}): {escape(v['review_status'])}"
                + (f" - {escape(v['correction_reason'])}" if v["correction_reason"] else "") for v in h["revisions"]]
        hist += [f"{escape(e['created_at'][:16])}: {escape(e['decision'])} by {escape(e['reviewer'] or e['route'])}"
                 + (f" - {escape(e['comment'])}" if e["comment"] else "") for e in h["events"]]
        hist += [f"{escape(c['created_at'][:16])}: {escape(c['action'])} - {escape(c['reason'])}" for c in h["changes"]]
        if hist:
            html.append("<p><b>History</b><br>" + "<br>".join(hist) + "</p>")
        self.detail.setHtml("".join(html))

    def _who(self) -> str:
        return self.ctx.settings.get("display_name") or ""

    def _reason(self, title: str, required: bool) -> str | None:
        text, ok = QInputDialog.getText(self, title, "Reason" + (" (required):" if required else " (optional):"))
        if not ok or (required and not text.strip()):
            return None
        return text.strip()

    def _after(self, key: str):
        self.ctx.notify("repository")
        self.refresh()
        for i, r in enumerate(self.rows):
            if r["item_key"] == key:
                self.table.selectRow(i)
                break

    def _decide(self, decision: str):
        r = self.table.selected_payload()
        if not r:
            return
        reason = self._reason({"approve": "Accept", "reject": "Reject", "retire": "Set aside"}[decision],
                              required=decision != "approve")
        if reason is None:
            return
        try:
            repository.review_item(self.ctx.db, r["item_id"], decision, self._who(), reason)
        except Exception as exc:  # noqa: BLE001
            show_error(self, "Not changed.", exc)
            return
        self._after(r["item_key"])

    def _bring_back(self):
        r = self.table.selected_payload()
        if not r:
            return
        reason = self._reason("Bring back", required=False)
        if reason is None:
            return
        repository.bring_back(self.ctx.db, r["item_id"], self._who(), reason)
        self._after(r["item_key"])

    def _correct(self):
        from app.ui.pages_review import ItemEditDialog
        r = self.table.selected_payload()
        if not r:
            return
        it = repository.get_item(self.ctx.db, item_id=r["item_id"])
        d = ItemEditDialog(self, it)
        if not d.exec():
            return
        reason = self._reason("Correct", required=True)
        if reason is None:
            warn(self, "Correct", "A reason is needed for a correction; nothing was changed.")
            return
        try:
            repository.review_item(self.ctx.db, r["item_id"], "correct", self._who(), reason, d.value())
        except Exception as exc:  # noqa: BLE001
            show_error(self, "Not changed.", exc)
            return
        self._after(r["item_key"])
