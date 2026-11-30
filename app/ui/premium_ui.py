"""Settings > Premium credits (Stage 9 Studio only; Premium step 1, 30 Nov 2026).

The owner connects the Studio to the credits server once (address + admin key), then can:
  * set the three levels (which OpenRouter model sits behind Quick / Standard / Best), the margin,
    rupees per dollar, the starter credit and a test price for free models;
  * see every learner computer's account, balance and spending, add credit and write a note;
  * see the totals: what OpenRouter cost and what learners were charged.

Stage 9 Tutor is built without this file.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QInputDialog,
                               QLineEdit, QSpinBox, QTableWidget, QTableWidgetItem, QTextBrowser, QVBoxLayout)

from app.config import APP_VERSION
from app.premium import rupees
from app.premium.admin import AdminClient
from app.premium.client import PremiumError
from app.ui.widgets import button, card, hrow, info, label, run_responsive, warn

SETUP_STEPS = """
<h3>Premium credits: one-time setup</h3>
<p>The credits server is a small program in your own Cloudflare account. It holds your OpenRouter key,
keeps every learner computer's balance and charges each tutor message. Learners never see the key.</p>
<ol>
<li>Follow <b>server/README.md</b> in the Stage 9 repository (about 20 minutes, once). At the end you have
an address like <code>https://stage9-credits.yourname.workers.dev</code> and an <b>admin key</b> you made.</li>
<li>Type the address and the admin key here and click <b>Save</b>, then <b>Test connection</b>.</li>
<li><b>Levels and prices...</b>: choose the OpenRouter model behind Quick, Standard and Best. While you test
with free models, set a <b>test price</b> so the balance still goes down.</li>
<li><b>Accounts...</b>: every learner computer appears here the first time its app connects, with the
starter credit. Add credit to an account by hand until in-app recharge is built.</li>
</ol>
<p>Keep the admin key private and only on Studio computers.</p>
"""


def _client(ctx) -> AdminClient:
    s = (ctx.settings.data.get("premium") or {})
    return AdminClient(str(s.get("server") or ""), ctx.paths.root / "premium_admin.json", APP_VERSION)


class PremiumCard:
    def __init__(self, page):
        self.page = page
        self.ctx = page.ctx
        self.frame, lay = card("Premium credits")
        lay.addWidget(label("The tutor inside the app, paid with credits. Learner computers get an account and the "
                            "starter credit by themselves; here you set the models and prices and look after the "
                            "accounts.", "Small"))
        self.state = label("")
        lay.addWidget(self.state)
        self.server = QLineEdit()
        self.server.setPlaceholderText("https://stage9-credits.yourname.workers.dev")
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.Password)
        self.key.setPlaceholderText("Admin key (kept protected on this computer)")
        form = QFormLayout()
        form.addRow("Server address", self.server)
        form.addRow("Admin key", self.key)
        lay.addLayout(form)
        lay.addLayout(hrow(button("Setup guide", None, self._guide), None,
                           button("Save", None, self._save),
                           button("Test connection", "Primary", self._test)))
        lay.addLayout(hrow(None, button("Levels and prices...", None, self._levels),
                           button("Accounts...", "Primary", self._accounts)))

    def refresh(self):
        from app.core import content
        studio = content.role(self.ctx.settings) == "studio"
        self.frame.setVisible(studio)
        if not studio:
            return
        c = _client(self.ctx)
        self.server.setText(c.server)
        if not c.server:
            self.state.setText("Not set up yet. Follow the <b>Setup guide</b>.")
        elif not c.has_key():
            self.state.setText("Server address saved. Now type the <b>admin key</b> and click <b>Save</b>.")
        else:
            self.state.setText(f"Credits server: <b>{c.server}</b>. Click <b>Test connection</b> to check it.")

    # ------------------------------------------------------------ actions
    def _guide(self):
        d = QDialog(self.page)
        d.setWindowTitle("Premium credits - one-time setup")
        d.resize(680, 520)
        v = QVBoxLayout(d)
        t = QTextBrowser()
        t.setHtml(SETUP_STEPS)
        v.addWidget(t)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(d.reject)
        v.addWidget(bb)
        d.exec()

    def _save(self):
        url = self.server.text().strip().rstrip("/")
        if url and not url.startswith("https://") and not url.startswith("http://127.0.0.1"):
            warn(self.page, "Premium credits", "The server address should start with https://")
            return
        prem = dict(self.ctx.settings.data.get("premium") or {})
        prem["server"] = url
        self.ctx.settings.data["premium"] = prem
        self.ctx.settings.save()
        if self.key.text().strip():
            try:
                _client(self.ctx).save_key(self.key.text())
            except PremiumError as exc:
                warn(self.page, "Premium credits", str(exc))
                return
            self.key.clear()
        self.refresh()

    def _test(self):
        c = _client(self.ctx)
        try:
            run_responsive(c.health, busy_text="Checking the credits server...", parent=self.page)
            s = run_responsive(c.settings, busy_text="Checking the admin key...", parent=self.page)
        except PremiumError as exc:
            warn(self.page, "Premium credits", f"The test failed: {exc}")
            return
        ready = [lv["name"] for lv in s.get("levels", []) if lv.get("model")]
        info(self.page, "Premium credits",
             "The credits server answered and the admin key works.\n\n"
             f"Levels with a model: {', '.join(ready) or 'none yet - open Levels and prices'}.")

    def _levels(self):
        c = _client(self.ctx)
        try:
            s = run_responsive(c.settings, busy_text="Reading the settings...", parent=self.page)
        except PremiumError as exc:
            warn(self.page, "Premium credits", str(exc))
            return
        d = LevelsDialog(self.page, s)
        if d.exec() != QDialog.Accepted:
            return
        try:
            run_responsive(c.save_settings, d.result_settings(), busy_text="Saving...", parent=self.page)
        except PremiumError as exc:
            warn(self.page, "Premium credits", f"Not saved: {exc}")
            return
        info(self.page, "Premium credits", "Saved. Learner computers use the new levels and prices from their next message.")

    def _accounts(self):
        AccountsDialog(self.page, _client(self.ctx)).exec()


class LevelsDialog(QDialog):
    COLS = ["Level", "OpenRouter model", "Sees pictures", "Longest reply (tokens)", "Hold per message (₹)", "Shown estimate (₹)"]

    def __init__(self, parent, settings: dict):
        super().__init__(parent)
        self.setWindowTitle("Premium - levels and prices")
        self.resize(900, 460)
        self.src = settings
        v = QVBoxLayout(self)
        v.addWidget(label("Model names are OpenRouter's, e.g. <code>openai/gpt-4o-mini</code>. A level with no model "
                          "is shown to learners as not available. The hold is the most one message can cost.", "Small"))
        levels = settings.get("levels") or []
        self.table = QTableWidget(len(levels), len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.checks = []
        for r, lv in enumerate(levels):
            item = QTableWidgetItem(lv.get("name", ""))
            item.setData(Qt.UserRole, lv.get("id"))
            self.table.setItem(r, 0, item)
            self.table.setItem(r, 1, QTableWidgetItem(lv.get("model", "")))
            cb = QCheckBox()
            cb.setChecked(bool(lv.get("images")))
            self.table.setCellWidget(r, 2, cb)
            self.checks.append(cb)
            self.table.setItem(r, 3, QTableWidgetItem(str(lv.get("max_tokens", 600))))
            self.table.setItem(r, 4, QTableWidgetItem(f"{lv.get('reserve_paise', 100) / 100:.2f}"))
            self.table.setItem(r, 5, QTableWidgetItem(f"{lv.get('estimate_paise', 10) / 100:.2f}"))
        self.table.resizeColumnsToContents()
        v.addWidget(self.table)
        form = QFormLayout()
        self.margin = QDoubleSpinBox(); self.margin.setRange(1, 10); self.margin.setSingleStep(0.1)
        self.margin.setValue(float(settings.get("margin", 1.5)))
        self.fx = QDoubleSpinBox(); self.fx.setRange(10, 1000); self.fx.setValue(float(settings.get("inr_per_usd", 90)))
        self.starter = QDoubleSpinBox(); self.starter.setRange(0, 1000); self.starter.setValue(settings.get("starter_paise", 10000) / 100)
        self.test = QDoubleSpinBox(); self.test.setRange(0, 100); self.test.setValue(settings.get("test_price_paise", 0) / 100)
        self.rate = QSpinBox(); self.rate.setRange(1, 120); self.rate.setValue(int(settings.get("rate_per_minute", 20)))
        form.addRow("Learners pay OpenRouter's cost ×", self.margin)
        form.addRow("Rupees per US dollar", self.fx)
        form.addRow("Starter credit for a new computer (₹)", self.starter)
        form.addRow("Test price for a free model's message (₹, 0 = off)", self.test)
        form.addRow("Messages a minute per computer", self.rate)
        v.addLayout(form)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)

    def _num(self, r, c, cast):
        try:
            return cast((self.table.item(r, c).text() or "").replace("₹", "").strip())
        except (ValueError, AttributeError):
            raise ValueError(f"Row {r + 1}, '{self.COLS[c]}' is not a number.") from None

    def result_settings(self) -> dict:
        levels = []
        for r in range(self.table.rowCount()):
            levels.append({
                "id": self.table.item(r, 0).data(Qt.UserRole),
                "name": self.table.item(r, 0).text().strip(),
                "model": (self.table.item(r, 1).text() if self.table.item(r, 1) else "").strip(),
                "images": self.checks[r].isChecked(),
                "max_tokens": self._num(r, 3, int),
                "reserve_paise": round(self._num(r, 4, float) * 100),
                "estimate_paise": round(self._num(r, 5, float) * 100),
            })
        return {**self.src, "levels": levels, "margin": round(self.margin.value(), 2), "inr_per_usd": round(self.fx.value(), 2),
                "starter_paise": round(self.starter.value() * 100), "test_price_paise": round(self.test.value() * 100),
                "rate_per_minute": self.rate.value()}

    def _ok(self):
        try:
            self.result_settings()
        except ValueError as exc:
            warn(self, "Levels and prices", str(exc))
            return
        self.accept()


class AccountsDialog(QDialog):
    COLS = ["Account", "Note", "Balance", "Spent", "Messages", "Last seen", "App"]

    def __init__(self, parent, client: AdminClient):
        super().__init__(parent)
        self.client = client
        self.setWindowTitle("Premium - accounts")
        self.resize(900, 520)
        v = QVBoxLayout(self)
        self.summary = label("")
        v.addWidget(self.summary)
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        v.addWidget(self.table)
        v.addLayout(hrow(button("Refresh", None, self.load), None, button("Write note...", None, self._note),
                         button("Add credit...", "Primary", self._credit)))
        self.load()

    def load(self):
        try:
            rows = run_responsive(self.client.accounts, busy_text="Reading accounts...", parent=self)
            u = run_responsive(self.client.usage, parent=self)
        except PremiumError as exc:
            self.summary.setText(f"<b>Could not read the accounts:</b> {exc}")
            return
        import datetime as dt
        self.table.setRowCount(len(rows))
        for r, a in enumerate(rows):
            seen = dt.datetime.fromtimestamp(a["last_seen"]).strftime("%d %b %Y %H:%M") if a.get("last_seen") else ""
            vals = [a["id"], a.get("note") or "", rupees(a["balance"]), rupees(a.get("spent")), str(a.get("messages", 0)),
                    seen, a.get("app_version") or ""]
            for c, val in enumerate(vals):
                self.table.setItem(r, c, QTableWidgetItem(val))
        self.table.resizeColumnsToContents()
        fx = 0.0
        try:
            fx = float(self.client.settings().get("inr_per_usd", 0))
        except PremiumError:
            pass
        cost_inr = round(u.get("cost_usd", 0) * fx * 100)
        text = (f"<b>{u.get('accounts', 0)}</b> computers · <b>{u.get('messages', 0)}</b> tutor messages · "
                f"OpenRouter cost <b>${u.get('cost_usd', 0):.4f}</b> (about {rupees(cost_inr)}) · learners charged "
                f"<b>{rupees(u.get('charged_paise'))}</b> · starter credit given {rupees(u.get('starter_paise'))} · "
                f"balances held {rupees(u.get('balances_paise'))}")
        if u.get("stuck_holds"):
            text += f"<br><span style='color:#c0392b'>{u['stuck_holds']} message(s) still on hold - tell Claude.</span>"
        self.summary.setText(text)

    def _selected(self) -> str | None:
        r = self.table.currentRow()
        if r < 0:
            info(self, "Accounts", "Choose an account first.")
            return None
        return self.table.item(r, 0).text()

    def _credit(self):
        acc = self._selected()
        if not acc:
            return
        amount, ok = QInputDialog.getDouble(self, "Add credit", f"Rupees to add to {acc} (minus to take away):", 100, -10000, 10000, 2)
        if not ok or not amount:
            return
        reason, ok = QInputDialog.getText(self, "Add credit", "Reason (kept with the account):", text="Paid by hand")
        if not ok:
            return
        try:
            bal = run_responsive(self.client.credit, acc, round(amount * 100), reason, busy_text="Adding...", parent=self)
        except PremiumError as exc:
            warn(self, "Add credit", str(exc))
            return
        info(self, "Add credit", f"{acc} now has {rupees(bal)}.")
        self.load()

    def _note(self):
        acc = self._selected()
        if not acc:
            return
        r = self.table.currentRow()
        note, ok = QInputDialog.getText(self, "Note", f"Your note for {acc} (e.g. the family's name):",
                                        text=self.table.item(r, 1).text())
        if not ok:
            return
        try:
            run_responsive(self.client.note, acc, note, parent=self)
        except PremiumError as exc:
            warn(self, "Note", str(exc))
            return
        self.load()
