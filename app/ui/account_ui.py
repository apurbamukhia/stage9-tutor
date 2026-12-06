"""Sign-in, consent and linked computers (item G, 0.17.0; owner 6 Dec 2026).

A learner's computer has no account of its own. A parent or guardian signs in with Google (in the browser), adds
the child, reads and agrees to the consent notice, pays a small UPI amount (it becomes the child's credit) and links
this computer to the child. The law (India's DPDP Act) needs a parent's consent for anyone under 18.

  AccountDialog(gate=True)   the first start, or after a computer was removed: CamJr stays closed until a computer is
                             linked. The only other way out is Quit.
  AccountDialog(gate=False)  Settings > Account: add a child, link this computer, remove computers, take consent back.
  ensure_linked(win, ctx)    called once after the window opens (learner edition only).

The parent's sign-in (a token that lasts an hour) is kept in memory in this dialog and nowhere else: the child's
computer never holds the parent's keys.
"""
from __future__ import annotations

import platform
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QCheckBox, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QScrollArea, QSpinBox,
                               QStackedWidget, QVBoxLayout, QWidget)

from app.premium import rupees
from app.premium.client import PremiumError, client_for
from app.ui.premium_learner_ui import qr_pixmap
from app.ui.widgets import ask, button, hrow, info, label, run_responsive, warn

POLL_MS = 2000
SIGN_IN_GIVE_UP = 10 * 60 * 1000 // POLL_MS         # the server forgets a sign-in after ten minutes
PAY_POLL_MS = 5000
PAY_GIVE_UP = 12 * 60                               # an hour of 5-second checks (the link lasts an hour)

_CONSENT_TEXT = {
    "none": "Consent not given yet",
    "agreed": "Agreed - waiting for the payment",
    "active": "Consent given",
}


def _ago(ts) -> str:
    if not ts:
        return "never"
    secs = max(0, int(datetime.now(timezone.utc).timestamp()) - int(ts))
    if secs < 120:
        return "just now"
    if secs < 7200:
        return f"{secs // 60} minutes ago"
    if secs < 172800:
        return f"{secs // 3600} hours ago"
    return f"{secs // 86400} days ago"


class AccountDialog(QDialog):
    def __init__(self, parent, ctx, gate: bool = False):
        super().__init__(parent)
        self.ctx = ctx
        self.gate = gate
        self.client = client_for(ctx)
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.ptoken: str | None = None
        self.email = ""
        self.me: dict = {}
        self.legacy_paise = 0
        self.notice: dict | None = None
        self.signin = None
        self.pending = None
        self.ticks = 0
        self.child: dict | None = None          # the child being set up (consent page)
        self.pay: dict | None = None
        self.quit_requested = False
        self.setWindowTitle("Welcome to CamJr" if gate else "Account")
        self.resize(640, 640)
        self.setModal(True)
        v = QVBoxLayout(self)
        self.stack = QStackedWidget()
        v.addWidget(self.stack)
        self.p_sign = self._build_sign()
        self.p_kids = self._build_kids()
        self.p_add = self._build_add()
        self.p_consent = self._build_consent()
        self.p_pay = self._build_pay()
        for w in (self.p_sign, self.p_kids, self.p_add, self.p_consent, self.p_pay):
            self.stack.addWidget(w)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.mode = ""                            # which poll is running: "signin" or "pay"
        self.show_sign()

    # ------------------------------------------------------------ helpers
    def _call(self, fn, *args, busy="Please wait..."):
        """Run a server call with a small waiting box. Returns the result, or None after showing the problem."""
        try:
            return run_responsive(fn, *args, busy_text=busy, parent=self)
        except PremiumError as exc:
            if exc.code == "parent_signed_out":
                self.ptoken = None
                self.show_sign("Your sign-in has run out. Please sign in with Google again.")
            else:
                warn(self, "CamJr", str(exc))
            return None

    def _page(self, title: str, intro: str = "") -> tuple[QWidget, QVBoxLayout]:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(10)
        lay.addWidget(label(title, "H2"))
        if intro:
            lay.addWidget(label(intro, "Small"))
        return w, lay

    def _quit_or_close(self) -> None:
        if self.gate:
            self.reject()
        else:
            self.accept()

    # ------------------------------------------------------------ page 1: sign in with Google
    def _build_sign(self) -> QWidget:
        w, lay = self._page("Welcome to CamJr" if self.gate else "Parent sign-in")
        self.sign_intro = label("", "Small")
        lay.addWidget(self.sign_intro)
        self.sign_status = label("")
        lay.addWidget(self.sign_status)
        self.sign_btn = button("Sign in with Google", "Primary", self.start_sign_in)
        self.sign_again = button("Open the sign-in page again", None, self._open_again)
        self.sign_cancel = button("Cancel", None, self._cancel_sign_in)
        self.quit_btn = button("Quit CamJr" if self.gate else "Close", None, self._quit_or_close)
        lay.addStretch(1)
        lay.addLayout(hrow(self.quit_btn, None, self.sign_again, self.sign_cancel, self.sign_btn))
        return w

    def show_sign(self, note: str = "") -> None:
        self.timer.stop()
        self.signin = None
        self.sign_intro.setText(
            "CamJr is a study app for school children. A <b>parent or guardian</b> needs to set it up once: sign in with "
            "Google, agree to how CamJr looks after your child's information, and link this computer to your child. "
            "Your child does not need a Google account." if self.gate else
            "Sign in with Google to add a child, link or remove computers, or take your consent back.")
        self.sign_status.setText(note)
        for b in (self.sign_again, self.sign_cancel):
            b.setVisible(False)
        self.sign_btn.setVisible(True)
        self.sign_btn.setEnabled(True)
        self.stack.setCurrentWidget(self.p_sign)

    def start_sign_in(self) -> None:
        si = self._call(self.client.sign_in_start, busy="Starting the sign-in...")
        if si is None:
            return
        self.signin = si
        self._open_again()
        self.sign_status.setText("Finish signing in with Google in your browser. This window carries on by itself.")
        self.sign_btn.setVisible(False)
        self.sign_again.setVisible(True)
        self.sign_cancel.setVisible(True)
        self.ticks = 0
        self.mode = "signin"
        self.timer.start(POLL_MS)

    def _open_again(self) -> None:
        if self.signin:
            QDesktopServices.openUrl(QUrl(self.signin.url))

    def _cancel_sign_in(self) -> None:
        self.show_sign()

    def _signin_poll(self) -> None:
        if self.pending is not None:
            if not self.pending.done():
                return
            fut, self.pending = self.pending, None
            try:
                d = fut.result()
            except PremiumError:
                return                                  # offline for a moment: try again
            st = d.get("status")
            if st == "done":
                self.timer.stop()
                self.ptoken, self.email = d["parent_token"], d.get("email", "")
                self.signin = None
                self.load_kids()
            elif st in ("failed", "expired", "used"):
                self.show_sign("The sign-in did not work. Please try again.")
            return
        if self.signin is not None:
            self.pending = self.pool.submit(self.client.sign_in_poll, self.signin)

    # ------------------------------------------------------------ page 2: the children
    def _build_kids(self) -> QWidget:
        w, lay = self._page("Your children")
        self.kids_head = label("", "Small")
        lay.addWidget(self.kids_head)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        self.kids_host = QWidget()
        self.kids_lay = QVBoxLayout(self.kids_host)
        self.kids_lay.setSpacing(10)
        scroll.setWidget(self.kids_host)
        lay.addWidget(scroll, 1)
        self.kids_note = label("", "Small")
        lay.addWidget(self.kids_note)
        self.add_btn = button("Add a child", "Primary", self.show_add)
        self.signout_btn = button("Sign out", None, lambda: self._sign_out())
        self.kids_quit = button("Quit CamJr" if self.gate else "Close", None, self._quit_or_close)
        lay.addLayout(hrow(self.kids_quit, self.signout_btn, None, self.add_btn))
        return w

    def _sign_out(self) -> None:
        self.ptoken, self.me = None, {}
        self.show_sign()

    def load_kids(self) -> None:
        me = self._call(self.client.parent_me, self.ptoken, busy="Loading your account...")
        if me is None:
            return
        self.me = me
        try:      # old credit this computer had before accounts existed (the server tells only when not yet linked)
            if not self.client.is_linked():
                self.legacy_paise = run_responsive(lambda: self.client.hello().legacy_balance_paise, parent=self)
        except PremiumError:
            pass
        self.render_kids()

    def render_kids(self) -> None:
        while self.kids_lay.count():
            item = self.kids_lay.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        kids = self.me.get("students") or []
        self.kids_head.setText(f"Signed in as <b>{self.email}</b>." + (
            "" if kids else " Add your child to get started."))
        linked = self.client.saved_account() if self.client.is_linked() else None
        for k in kids:
            self.kids_lay.addWidget(self._kid_card(k, linked))
        self.kids_lay.addStretch(1)
        note = ""
        if self.legacy_paise > 0 and not linked:
            note = (f"This computer has {rupees(self.legacy_paise)} of credit from before accounts. It moves to the child "
                    "you link this computer to.")
        self.kids_note.setText(note)
        self.stack.setCurrentWidget(self.p_kids)

    def _kid_card(self, k: dict, linked_account: str | None) -> QFrame:
        f = QFrame()
        f.setObjectName("Card")
        lay = QVBoxLayout(f)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(6)
        title = f"<b>{k['first_name']}</b> · born {k['birth_year']}" + (" · own guardian" if k.get("adult") else "")
        lay.addWidget(label(title))
        consent = k.get("consent") or "none"
        lay.addWidget(label(f"{_CONSENT_TEXT.get(consent, consent)} · credit {rupees(k.get('balance_paise'))}", "Small"))
        if consent != "active":
            lay.addLayout(hrow(None, button(f"Agree and pay {rupees(self.me.get('consent_paise'))}...", "Primary",
                                            lambda _=False, kid=k: self.show_consent(kid))))
        else:
            comps = k.get("computers") or []
            here = linked_account == k["account"]
            for c in comps:
                row = QHBoxLayout()
                used = f"last used {_ago(c.get('last_seen'))}" if c.get("last_seen") else "not used yet"
                row.addWidget(label(f"• {c.get('label') or 'A computer'} — {used}", "Small"), 1)
                row.addWidget(button("Remove", None, lambda _=False, c=c, kid=k: self.unlink(kid, c)))
                lay.addLayout(row)
            if not comps:
                lay.addWidget(label("No computer is linked yet.", "Small"))
            if here:
                lay.addWidget(label("<b>This computer is linked to " + k["first_name"] + ".</b>", "Small"))
            elif len(comps) < int(self.me.get("max_computers") or 3):
                lay.addLayout(hrow(None, button(f"Use this computer for {k['first_name']}", "Primary",
                                                lambda _=False, kid=k: self.link_here(kid))))
            else:
                lay.addWidget(label(f"{k['first_name']} already has {len(comps)} computers. Remove one to add this one.", "Small"))
        lay.addLayout(hrow(None, button("Take back consent and delete...", None, lambda _=False, kid=k: self.withdraw(kid))))
        return f

    def link_here(self, k: dict) -> None:
        name = (platform.node() or "").strip()[:40] or "A computer"
        claim = self.legacy_paise > 0
        h = self._call(self.client.parent_link, self.ptoken, k["account"], name, claim, busy="Linking this computer...")
        if h is None:
            return
        msg = f"This computer is now linked to {k['first_name']}."
        if h.moved_paise:
            msg += f"\n\nThe {rupees(h.moved_paise)} of credit this computer had moved to {k['first_name']}'s account."
        info(self, "CamJr", msg)
        self.legacy_paise = 0
        if self.gate:
            self.accept()
        else:
            self.load_kids()

    def unlink(self, k: dict, comp: dict) -> None:
        if not ask(self, "Remove this computer?", f"Remove \"{comp.get('label') or 'this computer'}\" from {k['first_name']}'s "
                   "account? CamJr on that computer will ask for a parent's sign-in again.", yes="Remove", no="Cancel"):
            return
        if self._call(self.client.parent_unlink, self.ptoken, comp["id"], busy="Removing...") is None:
            return
        self._after_change()

    def withdraw(self, k: dict) -> None:
        left = rupees(k.get("balance_paise"))
        if not ask(self, "Take back consent?",
                   f"This deletes {k['first_name']}'s profile and removes all of their computers. CamJr will stop working for them.\n\n"
                   f"Credit left ({left}) cannot be cashed out. Payment and credit records are kept, as the law and our accounts "
                   "need them, with a note that consent was given and taken back.\n\nTake back consent and delete?",
                   yes="Take back consent and delete", no="Cancel"):
            return
        if self._call(self.client.parent_withdraw, self.ptoken, k["account"], busy="Deleting...") is None:
            return
        self._after_change()

    def _after_change(self) -> None:
        """A computer was removed or consent withdrawn: is THIS computer still linked? If not, CamJr must lock."""
        try:
            if self.client.is_linked():
                run_responsive(self.client.hello, parent=self)      # asks the server; drops the link if it is gone
        except PremiumError:
            pass
        if not self.client.is_linked() and not self.gate:
            info(self, "CamJr", "This computer is no longer linked, so CamJr will ask for a parent's sign-in again.")
            self.accept()
            return
        self.load_kids()

    # ------------------------------------------------------------ page 3: add a child
    def _build_add(self) -> QWidget:
        w, lay = self._page("Add your child", "Only a first name and the year of birth. We use them to look after the account, nothing else.")
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("First name")
        self.name_edit.setMaxLength(30)
        lay.addWidget(label("First name"))
        lay.addWidget(self.name_edit)
        year = datetime.now().year
        self.year_spin = QSpinBox()
        self.year_spin.setRange(year - 60, year - 8)
        self.year_spin.setValue(year - 14)
        lay.addWidget(label("Year of birth"))
        lay.addWidget(self.year_spin)
        self.adult_box = QCheckBox("This learner is 18 or older and is their own guardian")
        lay.addWidget(self.adult_box)
        lay.addStretch(1)
        lay.addLayout(hrow(button("Back", None, self.render_kids), None, button("Continue", "Primary", self.add_child)))
        return w

    def show_add(self) -> None:
        self.name_edit.clear()
        self.adult_box.setChecked(False)
        self.stack.setCurrentWidget(self.p_add)
        self.name_edit.setFocus()

    def add_child(self) -> None:
        name = self.name_edit.text().strip()
        if not name:
            warn(self, "CamJr", "Please type your child's first name.")
            return
        d = self._call(self.client.parent_add_child, self.ptoken, name, self.year_spin.value(), self.adult_box.isChecked(),
                       busy="Adding...")
        if d is None:
            return
        self.me = d
        kid = (d.get("students") or [])[-1]
        self.show_consent(kid)

    # ------------------------------------------------------------ page 4: the notice and agreeing
    def _build_consent(self) -> QWidget:
        w, lay = self._page("Parent or guardian consent")
        self.consent_title = lay.itemAt(0).widget()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        host = QWidget()
        self.notice_lay = QVBoxLayout(host)
        self.notice_lay.setSpacing(8)
        scroll.setWidget(host)
        lay.addWidget(scroll, 1)
        self.agree_box = QCheckBox("I am this child's parent or legal guardian. I have read this and I agree.")
        self.agree_box.toggled.connect(lambda on: self.agree_btn.setEnabled(on))
        lay.addWidget(self.agree_box)
        self.agree_btn = button("Agree and pay", "Primary", self.agree)
        self.agree_btn.setEnabled(False)
        lay.addLayout(hrow(button("Back", None, self.render_kids), None, self.agree_btn))
        return w

    def show_consent(self, kid: dict) -> None:
        if self.notice is None:
            self.notice = self._call(self.client.notice, busy="Loading...")
            if self.notice is None:
                return
        n = self.notice
        self.child = kid
        self.consent_title.setText(n.get("title") or "Parent or guardian consent")
        while self.notice_lay.count():
            item = self.notice_lay.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.notice_lay.addWidget(label(f"<b>For {kid['first_name']}.</b> " + str(n.get("intro") or "")))
        for p in n.get("points") or []:
            self.notice_lay.addWidget(label("• " + str(p)))
        self.notice_lay.addStretch(1)
        self.agree_box.setChecked(False)
        self.agree_btn.setText(f"Agree and pay {rupees(n.get('consent_paise'))}")
        self.stack.setCurrentWidget(self.p_consent)

    def agree(self) -> None:
        if not self.child or not self.notice:
            return
        d = self._call(self.client.parent_consent, self.ptoken, self.child["account"], self.notice["version"],
                       busy="Making the payment link...")
        if d is None:
            return
        if d.get("status") == "active":
            self.load_kids()
            return
        self.pay = d
        self.show_pay()

    # ------------------------------------------------------------ page 5: paying
    def _build_pay(self) -> QWidget:
        w, lay = self._page("Pay to confirm", "")
        self.pay_title = lay.itemAt(0).widget()
        self.qr = QLabel()
        self.qr.setAlignment(Qt.AlignCenter)
        self.qr.setMinimumHeight(260)
        lay.addWidget(self.qr)
        self.pay_how = label("", "Small")
        lay.addWidget(self.pay_how)
        self.pay_status = label("")
        lay.addWidget(self.pay_status)
        self.pay_open = button("Open payment page", "Primary", self._open_pay)
        self.pay_check = button("I've paid - check now", None, self._pay_check_now)
        lay.addStretch(1)
        lay.addLayout(hrow(button("Back", None, self._pay_back), None, self.pay_check, self.pay_open))
        return w

    def show_pay(self) -> None:
        d = self.pay or {}
        name = (self.child or {}).get("first_name", "")
        self.pay_title.setText("Pay to confirm")
        pm = qr_pixmap(d.get("url", ""))
        if pm is not None:
            self.qr.setPixmap(pm)
        else:
            self.qr.setText(f"<a href='{d.get('url', '')}'>{d.get('url', '')}</a>")
            self.qr.setOpenExternalLinks(True)
        self.pay_how.setText(
            f"Pay <b>{rupees(d.get('amount_paise'))}</b> to confirm that a parent or guardian is giving consent for {name}. "
            "Scan the code with your phone's camera, or click <b>Open payment page</b> - it shows a UPI QR code for GPay, "
            f"PhonePe, Paytm or BHIM. The amount is added to {name}'s credit for the tutor. The link works for one hour.")
        self.pay_status.setText("Waiting for the payment...")
        self.ticks = 0
        self.mode = "pay"
        self.timer.start(PAY_POLL_MS)
        self.stack.setCurrentWidget(self.p_pay)

    def _open_pay(self) -> None:
        if self.pay:
            QDesktopServices.openUrl(QUrl(self.pay["url"]))

    def _pay_back(self) -> None:
        self.timer.stop()
        self.load_kids()

    def _pay_check_now(self) -> None:
        if self.pending is None and self.child:
            self.pending = self.pool.submit(self.client.parent_consent_status, self.ptoken, self.child["account"])

    def _pay_poll(self) -> None:
        if self.pending is not None:
            if not self.pending.done():
                return
            fut, self.pending = self.pending, None
            try:
                st = fut.result()
            except PremiumError as exc:
                if exc.code == "parent_signed_out":
                    self.timer.stop()
                    self.ptoken = None
                    self.show_sign("Your sign-in has run out. Please sign in with Google again.")
                else:
                    self.pay_status.setText(f"Could not check yet ({exc}). Trying again...")
                return
            if st.get("status") == "active":
                self.timer.stop()
                self.pay_status.setText("<b>Paid - thank you.</b> Consent is recorded.")
                QTimer.singleShot(900, self.load_kids)
            elif st.get("payment") in ("expired", "cancelled"):
                self.timer.stop()
                self.pay_status.setText("This payment link has expired. Go back and choose Agree and pay again for a new one.")
            return
        self._pay_check_now()

    # ------------------------------------------------------------ timers and closing
    def _tick(self) -> None:
        self.ticks += 1
        if self.mode == "signin":
            self._signin_poll()
            if self.ticks > SIGN_IN_GIVE_UP:
                self.show_sign("The sign-in took too long. Please try again.")
        elif self.mode == "pay":
            self._pay_poll()
            if self.ticks > PAY_GIVE_UP:
                self.timer.stop()
                self.pay_status.setText("Stopped waiting. If you paid, click <b>I've paid - check now</b>.")

    def reject(self) -> None:
        if self.gate and not self.client.is_linked():
            if not ask(self, "Quit CamJr?", "CamJr needs a parent or guardian to set it up before it can be used. Quit for now?",
                       yes="Quit CamJr", no="Stay"):
                return
            self.quit_requested = True
        super().reject()

    def done(self, r):
        self.timer.stop()
        self.pool.shutdown(wait=False, cancel_futures=True)
        super().done(r)


# ---------------------------------------------------------------------------------------------- start-up
def gate_enabled() -> bool:
    """The learner's app is locked until a computer is linked. Not in the Studio, not when running from source
    (unless asked), and not in the packaged build checks."""
    import os

    from app import edition
    if os.environ.get("CAMJR_NO_ACCOUNT_GATE") or os.environ.get("CAMJR_SELFTEST_WEB"):
        return False
    return edition.is_student() or bool(os.environ.get("CAMJR_REQUIRE_ACCOUNT"))


def ensure_linked(win, ctx) -> None:
    """Called once after the window shows. Linked and online: nothing to see (the server is asked quietly; if a parent
    removed this computer, the gate opens). Linked and offline: carry on. Not linked: ask the server (a reinstalled
    computer is recognised), otherwise open the gate."""
    if not gate_enabled():
        return
    client = client_for(ctx)
    if client.is_linked():
        pool = ThreadPoolExecutor(max_workers=1)
        fut = pool.submit(client.hello)
        timer = QTimer(win)

        def poll():
            if not fut.done():
                return
            timer.stop()
            pool.shutdown(wait=False)
            try:
                h = fut.result()
            except PremiumError:
                return                                   # offline: the saved link keeps working
            if not h.linked:
                open_gate(win, ctx)
        timer.timeout.connect(poll)
        timer.start(300)
        win._link_check_timer = timer
        return
    try:
        h = run_responsive(client.hello, busy_text="Checking this computer...", parent=win)
        if h.linked:
            return
    except PremiumError:
        pass                                             # offline or no server: the gate says what to do
    open_gate(win, ctx)


def open_gate(win, ctx) -> None:
    dlg = AccountDialog(win, ctx, gate=True)
    dlg.exec()
    if dlg.quit_requested or not client_for(ctx).is_linked():
        win.close()
