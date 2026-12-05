"""Settings > Premium tutor on a learner's computer (Kagay Jr; 5 Dec 2026).

Shows whether this computer is connected to the credits server, its account and balance, and which
subjects each level (Lite / Standard / Premium) is ready for. "Connect / check credits" connects the
computer the first time (the server gives the starter credit once per computer) and reads the balance.
Nothing here holds a key: the learner's app only ever has its own account token.
"""
from __future__ import annotations

from app.premium import rupees
from app.premium.client import PremiumError, client_for
from app.ui.widgets import button, card, hrow, label, run_responsive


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
        lay.addWidget(label("The tutor inside the app, paid with credits. Copy-paste with your own AI stays free.",
                            "Small"))
        self.state = label("")
        self.state.setWordWrap(True)
        lay.addWidget(self.state)
        self.levels = label("", "Small")
        self.levels.setWordWrap(True)
        lay.addWidget(self.levels)
        self.btn = button("Connect / check credits", "Primary", self.check)
        lay.addLayout(hrow(None, self.btn))

    def refresh(self):
        from app.core import content
        learner = content.role(self.ctx.settings) != "studio"
        self.frame.setVisible(learner)
        if not learner:
            return
        c = client_for(self.ctx)
        acc = c.saved_account()
        if acc:
            self.state.setText(f"Connected as <b>{acc}</b>. Click <b>Connect / check credits</b> to see the balance.")
        else:
            self.state.setText("Not connected yet. Click <b>Connect / check credits</b> (needs the internet).")
        self.levels.setText("")

    def check(self):
        c = client_for(self.ctx)
        try:
            a = run_responsive(c.account, busy_text="Checking credits...", parent=self.page)
        except PremiumError as exc:
            self.state.setText(f"<b>Could not connect:</b> {exc}")
            self.levels.setText("")
            return None
        if a.premium:
            self.state.setText(f"Connected as <b>{a.account}</b>. Balance <b>{rupees(a.balance_paise)}</b> - "
                               "the Premium tutor is on.")
        else:
            self.state.setText(f"Connected as <b>{a.account}</b>. Balance <b>{rupees(a.balance_paise)}</b> - "
                               "no credit yet, so the free copy-paste tutor is used.")
        self.levels.setText(levels_text(a.levels))
        return a
