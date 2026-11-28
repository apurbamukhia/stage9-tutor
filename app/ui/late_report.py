"""Attach a session report after the session was ended (v0.2.0).

Opened for a known session (from Home or Session history), or without one, in which
case the session is identified from the session reference inside the pasted report.
Reports that name a different session, or sessions that already have a report, are
refused, so a report can only ever be attached to the session it was written for.
"""
from __future__ import annotations

from PySide6.QtWidgets import QDialog, QHBoxLayout, QPlainTextEdit, QVBoxLayout, QWidget

from app.config import PROVIDERS
from app.core import sessions
from app.ui.guided_form import GuidedReportDialog
from app.ui.widgets import (AppContext, ask, banner, button, card, clear_layout, copy_to_clipboard, info, label,
                            show_error, warn)


class LateReportDialog(QDialog):
    def __init__(self, parent, ctx: AppContext, session_id: int | None = None):
        super().__init__(parent)
        self.ctx = ctx
        self.session_id = session_id
        self.attached = False
        self.resize(900, 760)
        v = QVBoxLayout(self)
        self.head = QVBoxLayout()
        v.addLayout(self.head)
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText("Paste the whole report the AI tutor wrote at the end of the session...")
        self.text.setMinimumHeight(220)
        v.addWidget(self.text, 1)
        row = QHBoxLayout()
        self.guided_btn = button("Use guided form", None, self._guided)
        row.addWidget(self.guided_btn)
        row.addStretch(1)
        row.addWidget(button("Close", None, self.reject))
        row.addWidget(button("Check and attach", "Primary", self._submit))
        v.addLayout(row)
        self.results = QVBoxLayout()
        holder = QWidget()
        holder.setLayout(self.results)
        v.addWidget(holder)
        self._render_head()
        if session_id:
            d = sessions.get_draft(ctx.db, session_id)
            if d and d.get("report_text"):
                self.text.setPlainText(d["report_text"])

    # ---------------------------------------------------------------- header
    def _render_head(self):
        clear_layout(self.head)
        if not self.session_id:
            self.setWindowTitle("Upload a session report")
            self.head.addWidget(label("Upload a report", "H2"))
            self.head.addWidget(label("Paste a report for any session that was ended without one. The app reads the "
                                      "session reference inside the report and attaches it only to that session.", "Muted"))
            self.guided_btn.setEnabled(False)
            return
        s = sessions.get_session(self.ctx.db, self.session_id)
        self.setWindowTitle(f"Upload report - {s['session_ref']}")
        when = self.ctx.fmt_date(s.get("started_at") or s["created_at"], True)
        ended = self.ctx.fmt_date(s.get("ended_at"), True)
        lo = ", ".join(f"{o['lo_code']}" for o in s["objectives"])
        f, lay = card(f"Session {s['session_ref']}")
        lay.addWidget(label(f"<b>{s['subject_name']}</b> - {lo} - {s['session_type']} with "
                            f"{PROVIDERS.get(s['provider'], {}).get('name', s['provider'])}<br>"
                            f"Started {when}; ended {ended}. Status: {s['status'].replace('_', ' ')}."))
        lay.addWidget(label("The report must come from the same AI chat and contain this session reference. Its evidence is "
                            "dated to when the session took place, not to today.", "Small"))
        self.head.addWidget(f)
        if s["status"] == "abandoned":
            self.head.addWidget(banner("This session was abandoned. You can still attach its report if you are sure it "
                                       "belongs to it; the session will then count as completed.", "warn"))
        self.guided_btn.setEnabled(True)

    # ---------------------------------------------------------------- submit
    def _choose_session_from_text(self, txt: str) -> bool:
        s = sessions.find_session_for_report(self.ctx.db, txt)
        if not s:
            warn(self, "Session not found", "The report does not contain a session reference that matches a session in "
                                            "this app. Check you copied the whole report, including the session_ref line.")
            return False
        lo = ", ".join(o["lo_code"] for o in s["objectives"])
        when = (s.get("started_at") or s["created_at"])[:16]
        if not ask(self, "Attach to this session?", f"This report is for session {s['session_ref']}\n{s['subject_name']}, {lo}\n"
                                                     f"Started {when}\n\nAttach it to that session?", "Attach"):
            return False
        self.session_id = s["session_id"]
        self._render_head()
        return True

    def _check_target(self) -> tuple[bool, bool]:
        """Returns (ok, allow_abandoned)."""
        ok, why = sessions.can_attach_report(self.ctx.db, self.session_id)
        if not ok:
            warn(self, "Cannot attach", why + " A report can only be attached once.")
            return False, False
        s = sessions.get_session(self.ctx.db, self.session_id)
        if s["status"] == "abandoned":
            if not ask(self, "Abandoned session", f"{s['session_ref']} was abandoned. Attach this report to it anyway?",
                       "Attach"):
                return False, False
            return True, True
        return True, False

    def _submit(self):
        txt = self.text.toPlainText()
        if not txt.strip():
            warn(self, "Nothing pasted", "Paste the report first.")
            return
        if not self.session_id and not self._choose_session_from_text(txt):
            return
        ok, allow = self._check_target()
        if not ok:
            return
        sessions.save_draft(self.ctx.db, self.session_id, None, txt)
        self._run(lambda: sessions.submit_report(self.ctx.db, self.ctx.settings, self.session_id, txt,
                                                 allow_abandoned=allow))

    def _guided(self):
        if not self.session_id:
            return
        ok, allow = self._check_target()
        if not ok:
            return
        d = GuidedReportDialog(self, sessions.get_session(self.ctx.db, self.session_id))
        if d.exec():
            val = d.value()
            self._run(lambda: sessions.submit_report(self.ctx.db, self.ctx.settings, self.session_id, "", "guided_form",
                                                     val, allow_abandoned=allow))

    def _run(self, fn):
        try:
            res = fn()
        except Exception as exc:  # noqa: BLE001
            show_error(self, "The report could not be processed. Your paste is saved.", exc)
            return
        self._show(res)

    def _show(self, res):
        clear_layout(self.results)
        if res.accepted:
            self.attached = True
            self.ctx.notify("evidence")
            s = res.session_summary or {}
            lines = []
            for o in s.get("objectives", []):
                pct = "no accepted marks" if o["pct"] is None else f"{o['awarded']:g}/{o['available']:g} ({o['pct']:.0f}%)"
                lines.append(f"{o['lo_code']}: {pct}" + (f", {o['pending']} item(s) under review" if o["pending"] else ""))
            info(self, "Report attached", f"{res.message}\n\nAttached to session {s.get('session_ref')}.\n" + "\n".join(lines))
            self.accept()
            return
        if res.belongs_to:
            o = res.belongs_to
            ok, _ = sessions.can_attach_report(self.ctx.db, o["session_id"])
            btn = button(f"Attach to {o['session_ref']} instead", "Primary", lambda: self._switch(o["session_id"])) if ok else None
            self.results.addWidget(banner(f"<b>Wrong session.</b> {res.message}", "err", btn))
            return
        self.results.addWidget(banner(f"<b>Not attached yet.</b> {res.message}", "info" if res.already else "err"))
        if res.validation:
            f, lay = card("What needs fixing")
            for i in res.validation.issues[:20]:
                mark = {"error": "Must fix", "flag": "Will need review", "warning": "Note"}[i.severity]
                lay.addWidget(label(f"<b>{mark}</b> - {i.path or 'report'}: {i.message}"))
            self.results.addWidget(f)
        if res.correction_prompt:
            f, lay = card("Correction request for the AI tutor")
            lay.addWidget(label(f"Copy this into the same AI chat, then paste its corrected report above. Attempts left: "
                                f"{res.retries_left}.", "Muted"))
            ed = QPlainTextEdit(res.correction_prompt)
            ed.setReadOnly(True)
            ed.setMaximumHeight(120)
            lay.addWidget(ed)
            lay.addWidget(button("Copy correction request", None, lambda: copy_to_clipboard(res.correction_prompt)))
            self.results.addWidget(f)
        if res.retries_left == 0 and res.submission_id:
            self.results.addWidget(banner("The correction limit has been reached. Save the usable parts as provisional "
                                          "evidence (it won't count until reviewed) and send the report to Report issues.",
                                          "warn", button("Save usable parts", "Primary", self._provisional)))

    def _switch(self, session_id: int):
        self.session_id = session_id
        self._render_head()
        self._submit()

    def _provisional(self):
        try:
            sessions.accept_provisional(self.ctx.db, self.session_id)
        except Exception as exc:  # noqa: BLE001
            show_error(self, "The provisional evidence could not be saved.", exc)
            return
        self.attached = True
        self.ctx.notify("evidence")
        info(self, "Saved", "Usable parts were saved as provisional evidence and the report was added to Report issues.")
        self.accept()
