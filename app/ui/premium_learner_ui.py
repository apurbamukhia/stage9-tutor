"""Settings > Premium tutor on a learner's computer (CamJr; 5 Dec 2026).

Shows which child this computer is linked to, the balance, and which subjects each level (Lite / Standard /
Premium) is ready for. 0.17.0 (item G): a computer has no account of its own - a parent signs in with Google and
links it to their child (app/ui/account_ui.py); "Account..." opens that, for adding a child, removing computers or
taking consent back. Nothing here holds a key: the learner's app only ever has its own account token.

0.16.8 (owner, 5 Dec 2026): "Top up with UPI" when the owner has switched top-ups on. The server makes a
Razorpay payment link for the chosen amount; this window shows it as a QR code (scan with the phone's camera)
and opens the payment page, where Razorpay shows its own UPI QR code for GPay, PhonePe, Paytm or BHIM. The
window asks the server every few seconds until Razorpay says it was paid, then shows the new balance.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QDoubleSpinBox, QLabel, QVBoxLayout

from app.premium import rupees
from app.premium.client import PremiumError, client_for
from app.ui.widgets import button, card, hrow, label, run_responsive, warn


def levels_text(levels) -> str:
    """'Lite: Mathematics, English · Standard: not ready yet · ...' for the card."""
    from app.config import SUBJECT_NAMES
    parts = []
    for lv in levels:
        subs = [SUBJECT_NAMES.get(s, s) for s in lv.subjects]
        parts.append(f"<b>{lv.name}</b>: {', '.join(subs) if subs else 'not ready yet'}")
    return " · ".join(parts)


class LearnerPremiumCard:
    def __init__(self, page):
        self.page = page
        self.ctx = page.ctx
        self.frame, lay = card("Premium tutor")
        from app.premium.lesson import lesson_mode
        lay.addWidget(label("The tutor inside the app, paid with credits." if lesson_mode() else
                            "The tutor inside the app, paid with credits. Copy-paste with your own AI stays free.", "Small"))
        self.state = label("")
        self.state.setWordWrap(True)
        lay.addWidget(self.state)
        self.levels = label("", "Small")
        self.levels.setWordWrap(True)
        lay.addWidget(self.levels)
        self.btn = button("Check credits", "Primary", self.check)
        self.topup_btn = button("Top up with UPI...", None, self.topup)
        self.topup_btn.setVisible(False)
        self.account_btn = button("Account...", None, self.open_account, "Add a child, remove a computer, or take consent back (a parent signs in with Google)")
        self.account = None
        lay.addLayout(hrow(self.account_btn, None, self.topup_btn, self.btn))

    def refresh(self):
        from app.core import content
        learner = content.role(self.ctx.settings) != "studio"
        self.frame.setVisible(learner)
        if not learner:
            return
        c = client_for(self.ctx)
        acc = c.saved_account()
        if acc:
            who = c.student_name()
            self.state.setText(f"Linked to <b>{who or acc}</b>. Click <b>Check credits</b> to see the balance.")
        else:
            self.state.setText("This computer is not linked to a CamJr account yet. Click <b>Account...</b> - a parent or "
                               "guardian signs in with Google to set it up.")
        self.levels.setText("")

    def open_account(self):
        from app.ui.account_ui import AccountDialog, open_gate
        AccountDialog(self.page, self.ctx, gate=False).exec()
        if not client_for(self.ctx).is_linked():
            open_gate(self.page.window(), self.ctx)          # this computer was removed: CamJr locks until it is linked again
        self.refresh()

    def check(self):
        from app.premium.lesson import lesson_mode
        c = client_for(self.ctx)
        try:
            a = run_responsive(c.account, busy_text="Checking credits...", parent=self.page)
        except PremiumError as exc:
            if exc.code in ("needs_sign_in", "consent_needed"):
                self.state.setText(f"<b>{exc}</b> Click <b>Account...</b>.")
            else:
                self.state.setText(f"<b>Could not connect:</b> {exc}")
            self.levels.setText("")
            return None
        who = a.student or a.account
        if a.blocked:
            self.state.setText(f"Linked to <b>{who}</b>. Balance <b>{rupees(a.balance_paise)}</b> - this account "
                               "is paused. Ask the person who runs CamJr.")
        elif a.premium:
            self.state.setText(f"Linked to <b>{who}</b>. Balance <b>{rupees(a.balance_paise)}</b> - "
                               "the Premium tutor is on.")
        else:
            self.state.setText(f"Linked to <b>{who}</b>. Balance <b>{rupees(a.balance_paise)}</b> - "
                               "no credit yet." + (" Add credit to start a lesson." if lesson_mode() else
                                                    " The free copy-paste tutor is used."))
        self.levels.setText(levels_text(a.levels))
        self.account = a
        self.topup_btn.setVisible(a.topup.enabled and not a.blocked)
        return a

    def topup(self):
        a = self.account or self.check()
        if not a or not a.topup.enabled:
            return
        TopupDialog(self.page, client_for(self.ctx), a).exec()
        self.check()


def qr_pixmap(text: str, scale: int = 6) -> QPixmap | None:
    """A QR code of text, or None if the QR library is missing."""
    try:
        import io

        import segno
    except ImportError:
        return None
    buf = io.BytesIO()
    segno.make(text, error="m").save(buf, kind="png", scale=scale, border=2)
    pm = QPixmap()
    pm.loadFromData(buf.getvalue(), "PNG")
    return pm


class TopupDialog(QDialog):
    POLL_MS = 5000
    GIVE_UP_TICKS = 12 * 60          # one hour of 5-second checks (the link expires after an hour)

    def __init__(self, parent, client, account):
        super().__init__(parent)
        self.client = client
        self.acc = account
        self.link = None
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.pending = None
        self.ticks = 0
        self.setWindowTitle("Top up with UPI")
        self.resize(460, 600)
        v = QVBoxLayout(self)
        v.addWidget(label(f"Account <b>{account.account}</b> · balance now <b>{rupees(account.balance_paise)}</b>"))
        v.addWidget(label("Choose an amount:", "Small"))
        row = []
        for amt in account.topup.amounts_paise:
            row.append(button(rupees(amt).replace(".00", ""), "Primary", lambda _=False, a=amt: self.start(a)))
        if row:
            v.addLayout(hrow(*row, None))
        self.other = QDoubleSpinBox()
        self.other.setRange(account.topup.min_paise / 100, account.topup.max_paise / 100)
        self.other.setPrefix("₹ ")
        self.other.setDecimals(0)
        self.other.setValue(max(account.topup.min_paise / 100, 100))
        v.addLayout(hrow(label("Other amount"), self.other, button("Pay this", None, lambda: self.start(round(self.other.value() * 100))), None))
        self.qr = QLabel()
        self.qr.setAlignment(Qt.AlignCenter)
        self.qr.setMinimumHeight(260)
        v.addWidget(self.qr)
        self.howto = label("", "Small")
        self.howto.setWordWrap(True)
        v.addWidget(self.howto)
        self.status = label("")
        self.status.setWordWrap(True)
        v.addWidget(self.status)
        self.open_btn = button("Open payment page", "Primary", self.open_page)
        self.check_btn = button("I've paid - check now", None, self.poll)
        self.open_btn.setVisible(False)
        self.check_btn.setVisible(False)
        v.addLayout(hrow(None, self.check_btn, self.open_btn))
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        self.timer = QTimer(self)
        self.timer.setInterval(self.POLL_MS)
        self.timer.timeout.connect(self._tick)

    # ------------------------------------------------------------ steps
    def start(self, amount_paise: int):
        try:
            self.link = run_responsive(self.client.start_topup, int(amount_paise), busy_text="Making the payment link...",
                                       parent=self)
        except PremiumError as exc:
            warn(self, "Top up", str(exc))
            return
        pm = qr_pixmap(self.link["url"])
        if pm is not None:
            self.qr.setPixmap(pm)
        else:
            self.qr.setText(f"<a href='{self.link['url']}'>{self.link['url']}</a>")
            self.qr.setOpenExternalLinks(True)
        self.howto.setText(f"Pay <b>{rupees(self.link['amount_paise'])}</b>: scan this code with your phone's camera, or "
                           "click <b>Open payment page</b> - it shows a UPI QR code for GPay, PhonePe, Paytm or BHIM. "
                           "The credit is added as soon as the payment goes through. The link works for one hour.")
        self.status.setText("Waiting for the payment...")
        self.open_btn.setVisible(True)
        self.check_btn.setVisible(True)
        self.ticks = 0
        self.timer.start()

    def open_page(self):
        if self.link:
            QDesktopServices.openUrl(QUrl(self.link["url"]))

    def poll(self):
        if self.link and self.pending is None:
            self.pending = self.pool.submit(self.client.topup_status, self.link["id"])

    def _tick(self):
        self.ticks += 1
        if self.pending is not None and self.pending.done():
            fut, self.pending = self.pending, None
            try:
                self._show(fut.result())
            except PremiumError as exc:
                self.status.setText(f"Could not check yet ({exc}). Trying again...")
        elif self.pending is None:
            self.poll()
        if self.ticks > self.GIVE_UP_TICKS:
            self.timer.stop()
            self.status.setText("Stopped waiting. If you paid, click <b>I've paid - check now</b>.")

    def _show(self, st: dict):
        status = st.get("status")
        if status == "paid":
            self.timer.stop()
            self.status.setText(f"<b>Paid - thank you.</b> New balance <b>{rupees(st.get('balance_paise'))}</b>.")
            self.open_btn.setVisible(False)
            self.check_btn.setVisible(False)
        elif status in ("expired", "cancelled"):
            self.timer.stop()
            self.status.setText("This payment link has expired. Choose an amount again to get a new one.")
        else:
            self.status.setText("Waiting for the payment...")

    def done(self, r):
        self.timer.stop()
        self.pool.shutdown(wait=False, cancel_futures=True)
        super().done(r)
