"""The lesson screen inside CamJr (0.18.0): chat with the tutor, paid with credits (learner's app).

The teaching brief is built on the credits server. This screen only shows the chat, sends the student's messages
(with the student's own records for the objective, see app/premium/lesson.py) and, at the end, asks the tutor for the
session report, which the app's own checker then accepts or rejects as before.

When the server says this computer is not linked, or consent is missing, the sign-in gate opens (a parent signs in with
Google) and the message is sent again afterwards.
"""
from __future__ import annotations

import html

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QPlainTextEdit, QTextBrowser, QVBoxLayout, QWidget

from app.core import sessions
from app.premium import rupees
from app.premium.client import PremiumError, client_for
from app.premium.lesson import GATE_CODES, LessonChat, LessonError, friendly
from app.ui.widgets import ask, banner, button, clear_layout, hrow, info, label, run_responsive, show_error, warn


def bubble(role: str, text: str) -> str:
    """One chat message as HTML: plain text only (nothing the tutor writes is treated as markup)."""
    body = html.escape(text).replace("\n", "<br>")
    if role == "user":
        return (f'<table width="100%"><tr><td width="18%"></td><td style="background:#e8f0fe; padding:8px;">'
                f'<b>You</b><br>{body}</td></tr></table><br>')
    return (f'<table width="100%"><tr><td style="background:#f4f4f2; padding:8px;"><b>Tutor</b><br>{body}</td>'
            f'<td width="18%"></td></tr></table><br>')


class LessonPanel(QWidget):
    finished = Signal(object)          # the SubmitResult of the report

    def __init__(self, page):
        super().__init__()
        self.page = page
        self.ctx = page.ctx
        self.chat: LessonChat | None = None
        self.account = None
        self.busy = False
        v = QVBoxLayout(self)
        self.head = label("", "H2")
        v.addWidget(self.head)
        top = QHBoxLayout()
        top.addWidget(QLabel("Level:"))
        self.level = QComboBox()
        self.level.currentIndexChanged.connect(self._level_changed)
        top.addWidget(self.level)
        self.balance = label("", "Muted")
        top.addWidget(self.balance, 1)
        self.topup_btn = button("Add credit...", None, self._topup)
        self.topup_btn.setVisible(False)
        top.addWidget(self.topup_btn)
        v.addLayout(top)
        self.note_box = QVBoxLayout()
        v.addLayout(self.note_box)
        self.view = QTextBrowser()
        self.view.setOpenLinks(False)
        self.view.setMinimumHeight(320)
        v.addWidget(self.view, 1)
        self.input = QPlainTextEdit()
        self.input.setPlaceholderText("Type your answer or question here. Ctrl+Enter sends.")
        self.input.setFixedHeight(84)
        v.addWidget(self.input)
        self.send_btn = button("Send", "Primary", self._send_clicked)
        self.end_btn = button("End session && save", None, self._end,
                              "The tutor writes the report of this session and the app records your progress.")
        self.later_btn = button("Leave for later", None, self._later,
                                "Your chat is saved on this computer. Open it again from Home > Unfinished sessions.")
        v.addLayout(hrow(self.later_btn, None, self.end_btn, self.send_btn))
        self.input.installEventFilter(self)

    # ------------------------------------------------------------ events
    def eventFilter(self, obj, ev):
        from PySide6.QtCore import QEvent
        if obj is self.input and ev.type() == QEvent.KeyPress and ev.key() in (Qt.Key_Return, Qt.Key_Enter) \
                and ev.modifiers() & Qt.ControlModifier:
            self._send_clicked()
            return True
        return super().eventFilter(obj, ev)

    # ------------------------------------------------------------ opening
    def open(self, session_id: int) -> None:
        db = self.ctx.db
        s = sessions.get_session(db, session_id)
        self.session = s
        self.head.setText(f"{s['subject_name']} - {', '.join(o['lo_code'] for o in s['objectives'])}  ({s['session_ref']})")
        self.chat = LessonChat(db, self.ctx.settings, client_for(self.ctx), session_id)
        self._note("")
        self._render()
        if not self._load_account():
            return
        if not self.chat.started and not self.busy:
            self._exchange(lambda: self.chat.begin(self._net()), "Your tutor is getting ready...")

    def _net(self, busy_text: str | None = None):
        """How the chat reaches the server: the network call runs on a background thread (the window keeps drawing);
        everything that touches the database stays on this thread."""
        return lambda body: run_responsive(self.chat.deliver, body, busy_text=busy_text, parent=self.page)

    def _load_account(self) -> bool:
        """Credits and levels. False when the lesson cannot go on yet (and says why on screen)."""
        c = client_for(self.ctx)
        try:
            self.account = run_responsive(c.account, busy_text="Checking your credits...", parent=self.page)
        except PremiumError as exc:
            if exc.code in GATE_CODES:
                return self._through_gate()
            self._note(f"<b>Could not connect:</b> {friendly(exc)} Your lesson is saved; try again in a moment.", "warn")
            self._enable(False)
            return False
        a = self.account
        subject = self.session["subject_code"]
        self.level.blockSignals(True)
        self.level.clear()
        for lv in a.levels:
            if lv.ready and lv.serves(subject):
                self.level.addItem(f"{lv.name} (about {rupees(lv.estimate_paise)} a message)", lv.id)
        want = self.chat.level if self.chat else "standard"
        self.level.setCurrentIndex(max(0, self.level.findData(want)))
        self.level.blockSignals(False)
        self._level_changed()
        self._show_balance()
        if a.blocked:
            self._note("This account is paused. Please tell the person who runs CamJr.", "warn")
            self._enable(False)
            return False
        if self.level.count() == 0:
            self._note("No tutor level is ready for this subject yet. Please tell the person who runs CamJr.", "warn")
            self._enable(False)
            return False
        if a.balance_paise <= 0:
            self._note("<b>You have no credit.</b> Add credit to start or carry on with the lesson. Your chat is saved.", "warn")
            self.topup_btn.setVisible(a.topup.enabled)
            self._enable(False)
            return False
        self._note("")
        self._enable(True)
        return True

    def _through_gate(self) -> bool:
        """The server says a parent has to link this computer or finish consent: open the sign-in gate."""
        from app.ui.account_ui import open_gate
        open_gate(self.page.window(), self.ctx)
        if client_for(self.ctx).is_linked():
            return self._load_account()
        self._note("This computer is not linked yet. A parent or guardian signs in with Google to link it.", "warn")
        self._enable(False)
        return False

    # ------------------------------------------------------------ the screen
    def _note(self, text: str, kind: str = "info") -> None:
        clear_layout(self.note_box)
        if text:
            self.note_box.addWidget(banner(text, kind))

    def _enable(self, on: bool) -> None:
        for w in (self.input, self.send_btn, self.level):
            w.setEnabled(on)
        self.end_btn.setEnabled(bool(self.chat and self.chat.started) and not self.busy)

    def _show_balance(self, charge: int | None = None) -> None:
        if not self.account:
            return
        text = f"Credit left: <b>{rupees(self.account.balance_paise)}</b>"
        if charge:
            text += f" (that message cost {rupees(charge)})"
        self.balance.setText(text)

    def _render(self) -> None:
        parts = [bubble(m["role"], m["content"]) for m in (self.chat.shown() if self.chat else [])]
        self.view.setHtml("".join(parts) or "<p style='color:#777'>Your lesson starts here.</p>")
        bar = self.view.verticalScrollBar()
        bar.setValue(bar.maximum())

    def _level_changed(self, *_):
        if self.chat and self.level.currentData():
            self.chat.level = self.level.currentData()

    def _topup(self) -> None:
        from app.ui.premium_learner_ui import TopupDialog
        if self.account is None:
            return
        TopupDialog(self.page, client_for(self.ctx), self.account).exec()
        self._load_account()
        if self.chat and not self.chat.started and self.input.isEnabled():
            self._exchange(lambda: self.chat.begin(self._net()), "Your tutor is getting ready...")

    # ------------------------------------------------------------ sending
    def _send_clicked(self) -> None:
        text = self.input.toPlainText().strip()
        if not text or self.busy:
            return
        if self._exchange(lambda: self.chat.send(text, self._net()), "Your tutor is thinking..."):
            self.input.clear()
        else:
            self.input.setPlainText(text)                  # kept, so nothing typed is lost

    def _exchange(self, fn, busy_text: str) -> bool:
        """One message to the tutor and its reply. True when it worked. Handles the sign-in gate, no credit and offline."""
        self.busy = True
        self._enable(False)
        try:
            for attempt in (1, 2):
                try:
                    r = fn()
                except PremiumError as exc:
                    if exc.code in GATE_CODES and attempt == 1:
                        if self._through_gate():
                            continue
                        return False
                    if exc.code == "no_credits":
                        self._load_account()
                        return False
                    self._note(f"<b>The tutor did not answer.</b> {friendly(exc)} Your message is kept.", "warn")
                    return False
                except LessonError as exc:
                    self._note(str(exc), "warn")
                    return False
                if self.account:
                    self.account.balance_paise = r.balance_paise
                self._show_balance(r.charge_paise)
                self._render()
                if r.finish == "length":
                    self._note("The tutor's last reply was cut short. You can ask it to carry on.", "info")
                else:
                    self._note("")
                return True
            return False
        finally:
            self.busy = False
            on = bool(self.account and self.account.balance_paise > 0 and not self.account.blocked and self.level.count())
            self._enable(on)
            self.end_btn.setEnabled(bool(self.chat and self.chat.started))
            self.input.setFocus()

    # ------------------------------------------------------------ ending
    def _end(self) -> None:
        if not self.chat or not self.chat.started or self.busy:
            return
        if not ask(self, "End the session", "The tutor will now write the report of this session and the app will record "
                   "your progress. You can't go back to this chat afterwards. End the session?", "End session", "Not yet"):
            return
        self.busy = True
        self._enable(False)
        try:
            for attempt in (1, 2):
                try:
                    res = self.chat.finish(self._net("Your tutor is writing the report..."))
                except PremiumError as exc:
                    if exc.code in GATE_CODES and attempt == 1 and self._through_gate():
                        continue
                    warn(self, "Session not ended", f"{friendly(exc)}\n\nNothing was lost: the chat is saved. Try again, or "
                         "use 'Leave for later'.")
                    return
                except Exception as exc:  # noqa: BLE001 - shown to the person, chat stays saved
                    show_error(self, "The session could not be ended. Your chat is saved.", exc)
                    return
                break
        finally:
            self.busy = False
            self._enable(bool(self.account and self.account.balance_paise > 0))
        self._render()
        self.finished.emit(res)

    def _later(self) -> None:
        if self.chat:
            self.chat.save()                  # the session stays open: Home > Unfinished sessions brings the chat back
        info(self, "Saved", "Your lesson is saved on this computer. Open it again from Home when you are ready.")
        self.ctx.notify("session")
        self.ctx.navigate.emit("home", None)
