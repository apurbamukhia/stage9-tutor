"""Settings > Premium tutor (CamJr Studio only; Premium step 1, 30 Nov 2026; 0.16.8 money and learners).

The owner connects the Studio to the credits server once (address + admin key), then can:
  * set the three levels Lite / Standard / Premium - one OpenRouter model per subject in each (owner,
    5 Dec 2026) - how much each may think, what learners pay (OpenRouter's cost × the multiplier),
    rupees per dollar, the starter credit and a test price for free models;
  * see every learner computer's account, balance and spending, add credit and write a note;
  * see the totals: what OpenRouter cost and what learners were charged.
0.16.8 (owner, 5 Dec 2026): the card shows the multiplier and models at a glance; learners can be paused and
their history read; "OpenRouter vs learners" puts what OpenRouter says the key spent next to what the app
recorded and charged, when the OpenRouter credit runs out, and the learners' UPI top-ups (Razorpay).

CamJr is built without this file.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QInputDialog,
                               QLineEdit, QSpinBox, QTableWidget, QTableWidgetItem, QTextBrowser, QVBoxLayout)

from app.config import APP_VERSION
from app.premium import rupees
from app.premium.admin import AdminClient
from app.premium.client import PremiumError
from app.ui.widgets import ask, button, card, hrow, info, label, run_responsive, warn

SETUP_STEPS = """
<h3>Premium credits: one-time setup</h3>
<p>The credits server is a small program in your own Cloudflare account. It holds your OpenRouter key,
keeps every learner computer's balance and charges each tutor message. Learners never see the key.</p>
<ol>
<li>Follow <b>server/README.md</b> in the CamJr repository (about 20 minutes, once). At the end you have
an address like <code>https://api.edtonic.com</code> and an <b>admin key</b> you made.</li>
<li>Type the address and the admin key here and click <b>Save</b>, then <b>Test connection</b>.</li>
<li><b>Levels and prices...</b>: choose the OpenRouter model for each subject in Lite, Standard and Premium
(<b>Fill in suggested models</b> puts in the owner's table), and what learners pay. While you test with free
models, set a <b>test price</b> so the balance still goes down.</li>
<li><b>Learners and credit...</b>: every learner computer appears here the first time its app connects, with
the starter credit. Add credit by hand, write a name, pause an account, read its history.</li>
<li><b>Top-ups with UPI (optional)</b>: open a Razorpay account (KYC), then put its key id and key secret in
the GitHub secrets <code>RAZORPAY_KEY_ID</code> and <code>RAZORPAY_KEY_SECRET</code>, add a webhook in Razorpay
for <code>payment_link.paid</code> pointing at <code>&lt;server address&gt;/v1/razorpay/webhook</code> with a
secret you also save as <code>RAZORPAY_WEBHOOK_SECRET</code>, run <b>Deploy credits server</b>, and tick
<i>Learners can top up</i> in Tutor models and multiplier. Razorpay pays the money into your bank account.</li>
<li><b>OpenRouter balance (optional)</b>: create a <i>management key</i> in OpenRouter and save it as the GitHub
secret <code>OPENROUTER_MGMT_KEY</code>, then run Deploy credits server again.</li>
</ol>
<p>Keep the admin key private and only on Studio computers.</p>
"""


def _client(ctx) -> AdminClient:
    s = (ctx.settings.data.get("premium") or {})
    from app.premium import canonical_server
    # An old saved workers.dev address is the same server as api.edtonic.com (and no longer answers): use the new one.
    return AdminClient(canonical_server(s.get("server")), ctx.paths.root / "premium_admin.json", APP_VERSION)


class PremiumCard:
    def __init__(self, page):
        self.page = page
        self.ctx = page.ctx
        self.frame, lay = card("Premium tutor - models, money and learners")
        self.state = label("")
        lay.addWidget(self.state)
        self.summary = label("", "Small")
        self.summary.setWordWrap(True)
        lay.addWidget(self.summary)
        self.server = QLineEdit()
        self.server.setPlaceholderText("https://api.edtonic.com")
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
        lay.addLayout(hrow(button("Tutor models and multiplier...", "Primary", self._levels),
                           button("Learners and credit...", "Primary", self._accounts),
                           button("OpenRouter vs learners...", "Primary", self._money), None))
        lay.addLayout(hrow(button("Lessons on the server...", "Primary", self._lessons), None))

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
        from app.config import SUBJECT_NAMES
        lines = []
        for lv in s.get("levels", []):
            have = [SUBJECT_NAMES.get(k, k) for k, m in (lv.get("models") or {}).items() if m]
            lines.append(f"{lv.get('name')}: {', '.join(have) or 'no models yet'}")
        self._show_summary(s)
        info(self.page, "Premium credits",
             "The credits server answered and the admin key works.\n\n"
             f"Learners pay OpenRouter's cost × {s.get('margin')}.\n" + "\n".join(lines))

    def _show_summary(self, s: dict):
        """One line: multiplier, how many subject × level boxes have a model, top-ups on or off."""
        levels = s.get("levels") or []
        filled = sum(1 for lv in levels for m in (lv.get("models") or {}).values() if m)
        total = sum(len(lv.get("models") or {}) for lv in levels)
        self.summary.setText(
            f"Learners pay OpenRouter's cost <b>× {s.get('margin')}</b> · tutor models set <b>{filled} of {total}</b> "
            f"(subject × level) · UPI top-ups <b>{'on' if s.get('topup_enabled') else 'off'}</b>")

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
        self._show_summary(d.result_settings())
        info(self.page, "Premium credits", "Saved. Learner computers use the new levels and prices from their next message.")

    def _accounts(self):
        AccountsDialog(self.page, _client(self.ctx)).exec()

    def _money(self):
        MoneyDialog(self.page, _client(self.ctx)).exec()

    def _lessons(self):
        LessonsDialog(self.page, self.ctx, _client(self.ctx)).exec()


class LessonsDialog(QDialog):
    """0.18.0: the lessons the credits server teaches from. Drive stays the master; this sends a copy of the lesson
    content (text only) and the tutor charter to the server. Nothing here touches a learner's computer."""

    def __init__(self, parent, ctx, client: AdminClient):
        super().__init__(parent)
        self.ctx, self.client = ctx, client
        self.setWindowTitle("Lessons on the server")
        self.resize(640, 460)
        v = QVBoxLayout(self)
        intro = label("The tutor in CamJr is taught by the credits server. <b>Publish to server</b> sends it the tutor "
                      "charter (your teaching rules, kept in the Drive master folder as <code>charter.json</code>) and "
                      "the text of each objective's example questions, mark schemes and book pages. Original files, "
                      "page texts and student records are never sent.")
        intro.setWordWrap(True)
        v.addWidget(intro)
        self.state = QTextBrowser()
        self.state.setOpenLinks(False)
        v.addWidget(self.state, 1)
        v.addLayout(hrow(button("Create the charter", None, self._create, "Writes charter.json in the master folder, once, "
                                "from the wording built into this version. Never overwrites your file."),
                         button("Publish to server", "Primary", self._publish),
                         button("Preview a lesson brief...", None, self._preview), None))
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        self.refresh()

    def _folder(self) -> str:
        from app.core import content
        return content.config(self.ctx.settings).get("folder") or ""

    def refresh(self):
        from app.core import charter, content
        lines = []
        folder = self._folder()
        problem = content.folder_problem(folder)
        if problem:
            lines.append(f"<p><b>Master folder:</b> {problem}</p>")
        else:
            try:
                charter.load(folder)
                lines.append(f"<p><b>Charter:</b> <code>{charter.charter_path(folder)}</code> - complete.</p>")
            except charter.CharterError as exc:
                lines.append(f"<p><b>Charter:</b> {exc}</p>")
        try:
            st = run_responsive(self.client.lessons_status, busy_text="Asking the server...", parent=self)
            pub = st.get("published")
            if not st.get("ready"):
                lines.append("<p><b>Server:</b> lessons are not set up yet. Run <i>Deploy credits server</i> in GitHub Actions "
                             "once more (it creates the lessons database).</p>")
            elif not pub:
                lines.append("<p><b>Server:</b> nothing published yet.</p>")
            else:
                from datetime import datetime
                when = datetime.fromtimestamp(int(pub["published_at"])).strftime("%d %b %Y %H:%M")
                c = pub.get("counts") or {}
                lines.append(f"<p><b>Server:</b> lesson set <b>v{pub['version']}</b> published {when}: {pub['objectives']} objectives, "
                             f"{c.get('examples', '?')} example questions, {c.get('scope_items', '?')} book pages "
                             f"(wording {pub.get('template_version') or '-'}).</p>")
            lines.append(f"<p><b>Pictures store (R2):</b> {'ready' if st.get('pictures_store') else 'not switched on (not needed until pictures reach the tutor)'}.</p>")
        except PremiumError as exc:
            lines.append(f"<p><b>Server:</b> {exc}</p>")
        mine = ((self.ctx.settings.data.get("premium") or {}).get("lessons") or {})
        if mine.get("fingerprint") and mine["fingerprint"] != content.fingerprint(self.ctx.db):
            lines.append("<p><b>The repository changed since you last published to the server.</b> Publish again to send the changes.</p>")
        self.state.setHtml("".join(lines))

    def _create(self):
        from app.core import charter
        try:
            p = charter.create_file(self._folder())
        except charter.CharterError as exc:
            warn(self, "Tutor charter", str(exc))
            return
        info(self, "Tutor charter", f"Created {p}.\n\nThis file is yours to edit; the app never overwrites it. Keep it in the "
             "private Drive folder, not in the repository.")
        self.refresh()

    def _publish(self):
        from app.core import charter, content, lesson_export
        try:
            ch = charter.load(self._folder())
        except charter.CharterError as exc:
            warn(self, "Publish to server", str(exc))
            return
        from PySide6.QtWidgets import QApplication
        QApplication.setOverrideCursor(Qt.BusyCursor)
        try:
            exp = lesson_export.build_export(self.ctx.db, self.ctx.settings)
        finally:
            QApplication.restoreOverrideCursor()
        c = exp["counts"]
        gaps = len(c["without_examples"])
        msg = (f"Send {c['objectives']} objectives to the server?\n\n{c['examples']} example questions ({c['mark_scheme_rows']} "
               f"mark-scheme rows), {c['scope_items']} book pages, {c['excerpts']} other excerpts.")
        if gaps:
            msg += f"\n\n{gaps} objectives have no example question yet (the tutor then writes its own in the Checkpoint style)."
        if c["questions_without_mark_scheme"]:
            msg += f"\n{c['questions_without_mark_scheme']} example questions have no mark scheme."
        msg += "\n\nThe new set only goes live when it has all arrived."
        if not ask(self, "Publish to server", msg, "Publish", "Cancel"):
            return
        try:
            done = run_responsive(self.client.publish_lessons, ch, exp["objectives"], lesson_export.short_counts(c),
                                  busy_text="Publishing to the server...", parent=self, with_progress=True)
        except PremiumError as exc:
            warn(self, "Publish to server", f"Nothing was changed on the server. {exc}")
            return
        prem = dict(self.ctx.settings.data.get("premium") or {})
        prem["lessons"] = {"version": done["version"], "fingerprint": content.fingerprint(self.ctx.db)}
        self.ctx.settings.data["premium"] = prem
        self.ctx.settings.save()
        info(self, "Publish to server", f"Done. Lesson set v{done['version']} is live: {done['objectives']} objectives.")
        self.refresh()

    def _preview(self):
        code, ok = QInputDialog.getText(self, "Preview a lesson brief", "Objective code (for example the first one in the list):")
        if not ok or not code.strip():
            return
        from app.core import curriculum
        o = curriculum.objective(self.ctx.db, lo_code=code.strip())
        if not o:
            warn(self, "Preview", f"There is no objective {code.strip()} in this library.")
            return
        body = {"subject": o["subject_code"], "lo_codes": [o["lo_code"]], "session_type": "tutoring", "session_ref": "PREVIEW"}
        try:
            r = run_responsive(self.client.lessons_preview, body, busy_text="Building the brief on the server...", parent=self)
        except PremiumError as exc:
            warn(self, "Preview", str(exc))
            return
        d = QDialog(self)
        d.setWindowTitle(f"Brief for {o['lo_code']} - {r['chars']:,} characters, {r['examples']} examples, {r['scope']} book pages")
        d.resize(820, 620)
        lay = QVBoxLayout(d)
        t = QTextBrowser()
        t.setPlainText(r["text"])
        lay.addWidget(t)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(d.reject)
        lay.addWidget(bb)
        d.exec()


# Owner's table, 5 Dec 2026 (model IDs checked on OpenRouter that day). Capability first, with a clear step up
# from Lite to Standard to Premium in every subject. All nine can see pictures.
SUGGESTED_MODELS = {
    "lite": {"MATH": "deepseek/deepseek-v4.1-flash", "SCI": "google/gemini-3.8-flash", "ENG": "anthropic/claude-haiku-5.5"},
    "standard": {"MATH": "openai/gpt-6.2-sol", "SCI": "google/gemini-4-neon", "ENG": "google/gemini-4-neon"},
    "premium": {"MATH": "openai/gpt-6.2-astra", "SCI": "openai/gpt-6.2-astra", "ENG": "anthropic/claude-opus-5.5"},
}
THINKING = ["off", "low", "medium", "high"]


class LevelsDialog(QDialog):
    LEVEL_COLS = ["Level", "Sees pictures", "Thinking", "Longest reply incl. thinking (tokens)",
                  "Hold per message (₹)", "Shown estimate (₹)"]

    def __init__(self, parent, settings: dict):
        super().__init__(parent)
        from app.config import SUBJECTS
        self.setWindowTitle("Premium - tutor models, multiplier and top-ups")
        self.resize(980, 820)
        self.src = settings
        self.subjects = [(code, name) for code, name, _ in SUBJECTS]
        self.levels = settings.get("levels") or []
        v = QVBoxLayout(self)

        # What learners pay - first, because the owner changes it most.
        top = QFormLayout()
        self.margin = QDoubleSpinBox(); self.margin.setRange(1, 10); self.margin.setSingleStep(0.1)
        self.margin.setValue(float(settings.get("margin", 2.5)))
        self.margin_note = label("", "Small")
        self.margin.valueChanged.connect(self._margin_note)
        top.addRow("<b>Learners pay OpenRouter's cost ×</b>", self.margin)
        top.addRow("", self.margin_note)
        v.addLayout(top)
        self._margin_note()

        # One model per subject in each level.
        v.addWidget(label("<b>Models</b> - one OpenRouter model for each subject in each level, e.g. "
                          "<code>openai/gpt-6.2-sol</code>. An empty box means that level is not offered for that "
                          "subject.", "Small"))
        self.models = QTableWidget(len(self.subjects), len(self.levels))
        self.models.setHorizontalHeaderLabels([lv.get("name", lv.get("id", "")) for lv in self.levels])
        self.models.setVerticalHeaderLabels([name for _, name in self.subjects])
        for c, lv in enumerate(self.levels):
            m = lv.get("models") or {}
            for r, (code, _) in enumerate(self.subjects):
                self.models.setItem(r, c, QTableWidgetItem(str(m.get(code) or "")))
        for c in range(len(self.levels)):
            self.models.setColumnWidth(c, 280)
        self.models.setMinimumHeight(140)
        v.addWidget(self.models)
        v.addLayout(hrow(None, button("Fill in suggested models", None, self._suggest)))

        # How each level behaves.
        v.addWidget(label("<b>Levels</b> - thinking makes answers better and dearer; the longest reply counts the "
                          "thinking too. The hold is set aside while the tutor answers; the real cost is charged "
                          "afterwards (never more than the balance).", "Small"))
        self.table = QTableWidget(len(self.levels), len(self.LEVEL_COLS))
        self.table.setHorizontalHeaderLabels(self.LEVEL_COLS)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.checks, self.thinking = [], []
        for r, lv in enumerate(self.levels):
            item = QTableWidgetItem(lv.get("name", ""))
            item.setData(Qt.UserRole, lv.get("id"))
            self.table.setItem(r, 0, item)
            cb = QCheckBox()
            cb.setChecked(bool(lv.get("images")))
            self.table.setCellWidget(r, 1, cb)
            self.checks.append(cb)
            th = QComboBox()
            th.addItems(THINKING)
            th.setCurrentText(lv.get("thinking") if lv.get("thinking") in THINKING else "off")
            self.table.setCellWidget(r, 2, th)
            self.thinking.append(th)
            self.table.setItem(r, 3, QTableWidgetItem(str(lv.get("max_tokens", 2000))))
            self.table.setItem(r, 4, QTableWidgetItem(f"{lv.get('reserve_paise', 300) / 100:.2f}"))
            self.table.setItem(r, 5, QTableWidgetItem(f"{lv.get('estimate_paise', 50) / 100:.2f}"))
        self.table.resizeColumnsToContents()
        self.table.setMinimumHeight(130)
        v.addWidget(self.table)

        form = QFormLayout()
        self.fx = QDoubleSpinBox(); self.fx.setRange(10, 1000); self.fx.setValue(float(settings.get("inr_per_usd", 90)))
        self.starter = QDoubleSpinBox(); self.starter.setRange(0, 1000); self.starter.setValue(settings.get("starter_paise", 0) / 100)
        self.test = QDoubleSpinBox(); self.test.setRange(0, 100); self.test.setValue(settings.get("test_price_paise", 0) / 100)
        self.rate = QSpinBox(); self.rate.setRange(1, 120); self.rate.setValue(int(settings.get("rate_per_minute", 20)))
        form.addRow("Rupees per US dollar", self.fx)
        form.addRow("Starter credit for a new computer (₹)", self.starter)
        form.addRow("Test price for a free model's message (₹, 0 = off)", self.test)
        form.addRow("Messages a minute per computer", self.rate)
        v.addLayout(form)

        # 0.16.8: learners top up with UPI through Razorpay (prepaid; owner, 5 Dec 2026).
        v.addWidget(label("<b>Top-ups with UPI</b> - the learner's app shows a QR code to pay with any UPI app. "
                          "Razorpay pays the money into your bank account and keeps about 2% + GST; the learner "
                          "gets the full amount as credit. Needs the Razorpay keys on the server (Setup guide).",
                          "Small"))
        tf = QFormLayout()
        self.topup_on = QCheckBox("Learners can top up their credit in the app")
        self.topup_on.setChecked(bool(settings.get("topup_enabled")))
        self.topup_amounts = QLineEdit(", ".join(f"{a / 100:g}" for a in settings.get("topup_amounts_paise") or [10000, 20000, 50000]))
        self.topup_min = QDoubleSpinBox(); self.topup_min.setRange(1, 10000); self.topup_min.setValue(settings.get("topup_min_paise", 5000) / 100)
        self.topup_max = QDoubleSpinBox(); self.topup_max.setRange(1, 10000); self.topup_max.setValue(settings.get("topup_max_paise", 500000) / 100)
        self.topup_upi = QCheckBox("UPI only (Razorpay \"UPI Payment Link\"; works with live keys only)")
        self.topup_upi.setChecked(bool(settings.get("topup_upi_only")))
        tf.addRow("", self.topup_on)
        tf.addRow("Amount buttons (₹, commas)", self.topup_amounts)
        tf.addRow("Smallest top-up (₹)", self.topup_min)
        tf.addRow("Largest top-up (₹)", self.topup_max)
        tf.addRow("", self.topup_upi)
        v.addLayout(tf)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)

    def _margin_note(self):
        m = self.margin.value()
        self.margin_note.setText(f"A message that costs you ₹1.00 at OpenRouter costs the learner ₹{m:.2f} "
                                 f"(you keep ₹{m - 1:.2f}). Change it whenever you like; it applies from the next message.")

    def _suggest(self):
        for c, lv in enumerate(self.levels):
            sug = SUGGESTED_MODELS.get(lv.get("id")) or {}
            for r, (code, _) in enumerate(self.subjects):
                if sug.get(code):
                    self.models.item(r, c).setText(sug[code])
            if sug:
                self.checks[c].setChecked(True)       # all suggested models can see pictures

    def _num(self, r, c, cast):
        try:
            return cast((self.table.item(r, c).text() or "").replace("₹", "").strip())
        except (ValueError, AttributeError):
            raise ValueError(f"Row {r + 1}, '{self.LEVEL_COLS[c]}' is not a number.") from None

    def result_settings(self) -> dict:
        levels = []
        for r, lv in enumerate(self.levels):
            models = {}
            for sr, (code, _) in enumerate(self.subjects):
                it = self.models.item(sr, r)
                models[code] = (it.text() if it else "").strip()
            levels.append({
                "id": self.table.item(r, 0).data(Qt.UserRole),
                "name": self.table.item(r, 0).text().strip(),
                "models": models,
                "images": self.checks[r].isChecked(),
                "thinking": self.thinking[r].currentText(),
                "max_tokens": self._num(r, 3, int),
                "reserve_paise": round(self._num(r, 4, float) * 100),
                "estimate_paise": round(self._num(r, 5, float) * 100),
            })
        try:
            amounts = [round(float(a.strip().replace("₹", "")) * 100) for a in self.topup_amounts.text().split(",") if a.strip()]
        except ValueError:
            raise ValueError("Amount buttons: write rupee amounts separated by commas, e.g. 100, 200, 500.") from None
        lo, hi = round(self.topup_min.value() * 100), round(self.topup_max.value() * 100)
        if hi < lo:
            raise ValueError("The largest top-up must be at least the smallest.")
        if len(amounts) > 6 or any(a < lo or a > hi for a in amounts):
            raise ValueError("Amount buttons: at most 6, each between the smallest and the largest top-up.")
        out = {k: val for k, val in self.src.items() if k != "levels"}
        return {**out, "topup_enabled": self.topup_on.isChecked(), "topup_amounts_paise": amounts, "topup_min_paise": lo,
                "topup_max_paise": hi, "topup_upi_only": self.topup_upi.isChecked(), "levels": levels, "margin": round(self.margin.value(), 2), "inr_per_usd": round(self.fx.value(), 2),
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
    COLS = ["Account", "Name / note", "Status", "Child", "Parent (Google)", "Consent", "Computers", "Balance",
            "Topped up (UPI)", "Given by you", "Spent", "Messages", "Last seen", "App"]
    CONSENT = {"none": "Not given", "agreed": "Agreed, unpaid", "active": "Given", "withdrawn": "Taken back"}

    def __init__(self, parent, client: AdminClient):
        super().__init__(parent)
        self.client = client
        self.rows: list[dict] = []
        self.setWindowTitle("Premium - learners and credit")
        self.resize(1100, 560)
        v = QVBoxLayout(self)
        self.summary = label("")
        self.summary.setWordWrap(True)
        v.addWidget(self.summary)
        self.find = QLineEdit()
        self.find.setPlaceholderText("Find an account or name...")
        self.find.textChanged.connect(self._fill)
        v.addWidget(self.find)
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.doubleClicked.connect(lambda *_: self._history())
        v.addWidget(self.table)
        v.addLayout(hrow(button("Refresh", None, self.load), None, button("History...", None, self._history),
                         button("Write name / note...", None, self._note), button("Pause / unpause", None, self._pause),
                         button("Remove computers...", None, self._unlink, "Unlink every computer of the chosen child"),
                         button("Switch consent on...", None, self._consent,
                                "For a parent who has agreed but whose payment went through outside the app"),
                         button("Add credit...", "Primary", self._credit)))
        self.load()

    def load(self):
        try:
            self.rows = run_responsive(self.client.accounts, busy_text="Reading accounts...", parent=self)
            u = run_responsive(self.client.usage, parent=self)
        except PremiumError as exc:
            self.summary.setText(f"<b>Could not read the accounts:</b> {exc}")
            return
        self._fill()
        fx = 0.0
        try:
            fx = float(self.client.settings().get("inr_per_usd", 0))
        except PremiumError:
            pass
        cost_inr = round(u.get("cost_usd", 0) * fx * 100)
        text = (f"<b>{u.get('accounts', 0)}</b> computers · <b>{u.get('messages', 0)}</b> tutor messages · "
                f"OpenRouter cost <b>${u.get('cost_usd', 0):.4f}</b> (about {rupees(cost_inr)}) · learners charged "
                f"<b>{rupees(u.get('charged_paise'))}</b> · UPI top-ups <b>{rupees(u.get('topup_paise'))}</b> · "
                f"given by you {rupees((u.get('admin_paise') or 0) + (u.get('starter_paise') or 0))} · "
                f"balances held {rupees(u.get('balances_paise'))}")
        if u.get("stuck_holds"):
            text += f"<br><span style='color:#c0392b'>{u['stuck_holds']} message(s) still on hold - tell Claude.</span>"
        self.summary.setText(text)

    def _fill(self):
        import datetime as dt
        q = self.find.text().strip().lower()
        rows = [a for a in self.rows if not q or q in a["id"].lower() or q in (a.get("note") or "").lower()
                or q in (a.get("student_name") or "").lower() or q in (a.get("parent_email") or "").lower()]
        self.table.setRowCount(len(rows))
        for r, a in enumerate(rows):
            seen = dt.datetime.fromtimestamp(a["last_seen"]).strftime("%d %b %Y %H:%M") if a.get("last_seen") else ""
            if a.get("withdrawn_at"):
                consent = self.CONSENT["withdrawn"]
            else:
                consent = self.CONSENT.get(a.get("consent") or "", "Old computer, no parent" if not a.get("parent_email") else "Not given")
            vals = [a["id"], a.get("note") or "", "Paused" if a.get("blocked") else "Active", a.get("student_name") or "",
                    a.get("parent_email") or "", consent, str(a.get("computers") or 0), rupees(a["balance"]),
                    rupees(a.get("topups")), rupees(a.get("given")), rupees(a.get("spent")), str(a.get("messages", 0)),
                    seen, a.get("app_version") or ""]
            for c, val in enumerate(vals):
                it = QTableWidgetItem(val)
                if c == 2 and a.get("blocked"):
                    it.setForeground(Qt.red)
                self.table.setItem(r, c, it)
        self.table.resizeColumnsToContents()

    def _selected(self) -> dict | None:
        r = self.table.currentRow()
        if r < 0:
            info(self, "Learners", "Choose an account first.")
            return None
        acc = self.table.item(r, 0).text()
        return next((a for a in self.rows if a["id"] == acc), {"id": acc})

    def _unlink(self):
        a = self._selected()
        if not a:
            return
        if not a.get("computers"):
            info(self, "Learners", f"{a['id']} has no linked computers.")
            return
        if not ask(self, "Remove computers", f"Unlink all {a['computers']} computer(s) of {a.get('student_name') or a['id']}? CamJr on "
                   "them will ask for a parent's sign-in again.", yes="Remove them", no="Cancel"):
            return
        try:
            n = run_responsive(self.client.unlink, a["id"], None, parent=self)
        except PremiumError as exc:
            warn(self, "Remove computers", str(exc))
            return
        info(self, "Remove computers", f"{n} computer(s) unlinked.")
        self.load()

    def _consent(self):
        a = self._selected()
        if not a:
            return
        if a.get("consent") != "agreed":
            info(self, "Consent", "Consent can be switched on by hand only after the parent has agreed to the notice "
                 "and before the payment has gone through.")
            return
        if not ask(self, "Switch consent on", f"The parent of {a.get('student_name') or a['id']} ({a.get('parent_email')}) agreed to the notice but "
                   "the payment is not recorded. Switch consent on anyway?", yes="Switch on", no="Cancel"):
            return
        try:
            run_responsive(self.client.activate_consent, a["id"], parent=self)
        except PremiumError as exc:
            warn(self, "Consent", str(exc))
            return
        self.load()

    def _credit(self):
        a = self._selected()
        if not a:
            return
        acc = a["id"]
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
        a = self._selected()
        if not a:
            return
        note, ok = QInputDialog.getText(self, "Name / note", f"Your note for {a['id']} (e.g. the family's name):",
                                        text=a.get("note") or "")
        if not ok:
            return
        try:
            run_responsive(self.client.note, a["id"], note, parent=self)
        except PremiumError as exc:
            warn(self, "Note", str(exc))
            return
        self.load()

    def _pause(self):
        a = self._selected()
        if not a:
            return
        pause = not a.get("blocked")
        reason = ""
        if pause:
            reason, ok = QInputDialog.getText(self, "Pause account",
                                              f"Pause {a['id']}? It can't use the tutor or top up until you unpause it.\n"
                                              "Reason (only you see it):")
            if not ok:
                return
        try:
            run_responsive(self.client.block, a["id"], pause, reason, parent=self)
        except PremiumError as exc:
            warn(self, "Pause", str(exc))
            return
        self.load()

    def _history(self):
        a = self._selected()
        if not a:
            return
        try:
            rows = run_responsive(self.client.ledger, a["id"], busy_text="Reading history...", parent=self)
        except PremiumError as exc:
            warn(self, "History", str(exc))
            return
        HistoryDialog(self, a, rows).exec()


KINDS = {"chat": "Tutor message", "topup": "UPI top-up", "admin": "Added by you", "starter": "Welcome credit"}


class HistoryDialog(QDialog):
    COLS = ["When", "What", "Amount", "Level / subject", "Model", "OpenRouter cost", "Note"]

    def __init__(self, parent, account: dict, rows: list[dict]):
        super().__init__(parent)
        import datetime as dt
        self.setWindowTitle(f"History - {account['id']} {account.get('note') or ''}".strip())
        self.resize(980, 520)
        v = QVBoxLayout(self)
        v.addWidget(label(f"Last {len(rows)} changes to the balance (newest first). Balance now "
                          f"<b>{rupees(account.get('balance'))}</b>.", "Small"))
        t = QTableWidget(len(rows), len(self.COLS))
        t.setHorizontalHeaderLabels(self.COLS)
        t.setEditTriggers(QTableWidget.NoEditTriggers)
        t.horizontalHeader().setStretchLastSection(True)
        for r, x in enumerate(rows):
            what = KINDS.get(x.get("kind"), x.get("kind") or "")
            if x.get("status") == "held":
                what += " (on hold)"
            vals = [dt.datetime.fromtimestamp(x["at"]).strftime("%d %b %Y %H:%M"), what, rupees(x.get("amount")),
                    x.get("level") or "", x.get("model") or "",
                    f"${x['cost_usd']:.5f}" if x.get("cost_usd") else "", x.get("reason") or ""]
            for c, val in enumerate(vals):
                t.setItem(r, c, QTableWidgetItem(val))
        t.resizeColumnsToContents()
        v.addWidget(t)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)


OPENROUTER_CREDITS_PAGE = "https://openrouter.ai/settings/credits"


class MoneyDialog(QDialog):
    """OpenRouter vs learners (0.16.8): does OpenRouter's own figure match what the app recorded, what learners
    paid, when the OpenRouter credit runs out, and the learners' UPI top-ups."""

    def __init__(self, parent, client: AdminClient):
        super().__init__(parent)
        from PySide6.QtWidgets import QTabWidget, QWidget
        self.client = client
        self.setWindowTitle("Premium - OpenRouter vs learners")
        self.resize(1040, 640)
        v = QVBoxLayout(self)
        self.tabs = QTabWidget()
        v.addWidget(self.tabs)

        w = QWidget(); lay = QVBoxLayout(w)
        self.or_head = label("")
        self.or_head.setWordWrap(True)
        lay.addWidget(self.or_head)
        self.or_table = self._table(["", "OpenRouter says", "App recorded", "Difference", "Messages",
                                     "Learners charged", "You keep (about)"])
        lay.addWidget(self.or_table)
        self.or_note = label("", "Small")
        self.or_note.setWordWrap(True)
        lay.addWidget(self.or_note)
        lay.addLayout(hrow(None, button("Top up OpenRouter (opens the website)", "Primary", self._open_openrouter)))
        self.tabs.addTab(w, "OpenRouter check")

        w = QWidget(); lay = QVBoxLayout(w)
        self.month = QComboBox()
        self.month.currentIndexChanged.connect(self._load_month)
        lay.addLayout(hrow(label("Month"), self.month, None))
        self.months_table = self._table(["Month", "Messages", "OpenRouter cost", "Learners charged", "UPI top-ups",
                                         "Given by you", "You keep (about)"])
        self.months_table.setMaximumHeight(220)
        lay.addWidget(self.months_table)
        self.acc_table = self._table(["Account", "Name / note", "Messages", "OpenRouter cost", "Charged", "UPI top-ups",
                                      "Given by you", "Balance now"])
        lay.addWidget(self.acc_table)
        self.tabs.addTab(w, "By month and learner")

        w = QWidget(); lay = QVBoxLayout(w)
        self.top_head = label("")
        self.top_head.setWordWrap(True)
        lay.addWidget(self.top_head)
        self.top_table = self._table(["When", "Account", "Name / note", "Amount", "Status", "Paid at", "Razorpay payment"])
        lay.addWidget(self.top_table)
        self.tabs.addTab(w, "UPI top-ups")

        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        v.addLayout(hrow(button("Refresh", None, self.load), None))
        v.addWidget(bb)
        self.fx = 90.0
        self.load()

    @staticmethod
    def _table(cols):
        t = QTableWidget(0, len(cols))
        t.setHorizontalHeaderLabels(cols)
        t.setEditTriggers(QTableWidget.NoEditTriggers)
        t.horizontalHeader().setStretchLastSection(True)
        t.verticalHeader().setVisible(False)
        return t

    @staticmethod
    def _put(t, rows):
        t.setRowCount(len(rows))
        for r, vals in enumerate(rows):
            for c, val in enumerate(vals):
                t.setItem(r, c, QTableWidgetItem(str(val)))
        t.resizeColumnsToContents()

    def _inr(self, usd) -> str:
        return rupees(round((usd or 0) * self.fx * 100))

    def load(self):
        try:
            o = run_responsive(self.client.openrouter, busy_text="Asking OpenRouter...", parent=self)
            rep = run_responsive(self.client.report, parent=self)
            tops = run_responsive(self.client.topups, parent=self)
        except PremiumError as exc:
            self.or_head.setText(f"<b>Could not read the figures:</b> {exc}")
            return
        self.fx = float(o.get("inr_per_usd") or 90)
        self._show_openrouter(o)
        self._show_months(rep)
        self._show_topups(tops)

    def _show_openrouter(self, o: dict):
        import datetime as dt
        key = o.get("key") or {}
        rec = o.get("recorded") or {}
        rows = []
        for label_, kk, rk in (("Today (UTC)", "usage_daily", "today"), ("This month (UTC)", "usage_monthly", "month"),
                               ("All time", "usage", "all")):
            r = rec.get(rk) or {}
            says = key.get(kk) if not key.get("error") else None
            diff = (says - (r.get("cost_usd") or 0)) if isinstance(says, (int, float)) else None
            keep = (r.get("charged_paise") or 0) - round((r.get("cost_usd") or 0) * self.fx * 100)
            rows.append([label_, f"${says:.4f}" if isinstance(says, (int, float)) else "-", f"${r.get('cost_usd', 0):.4f}",
                         (f"${diff:+.4f}" if diff is not None else "-"), r.get("messages", 0),
                         rupees(r.get("charged_paise")), rupees(keep)])
        self._put(self.or_table, rows)
        parts = []
        if key.get("error"):
            parts.append(f"<span style='color:#c0392b'>OpenRouter did not answer: {key['error']}</span>")
        rem = o.get("remaining_usd")
        if rem is not None:
            txt = f"OpenRouter credit left: <b>${rem:.2f}</b> (about {self._inr(rem)})"
            if o.get("runs_out_at"):
                when = dt.datetime.fromtimestamp(o["runs_out_at"]).strftime("%d %b %Y")
                days = o.get("days_left") or 0
                colour = "#c0392b" if days < 7 else "inherit"
                txt += (f" · spending about ${o.get('per_day_usd', 0):.2f} a day · <span style='color:{colour}'>"
                        f"<b>runs out around {when}</b> ({days:.0f} days) - top up before then</span>")
            else:
                txt += " · no spending in the last 7 days"
            parts.append(txt)
        elif not o.get("has_mgmt_key"):
            parts.append("To see the OpenRouter credit left and when it runs out, add an OpenRouter <i>management key</i> "
                         "(Setup guide). OpenRouter is prepaid: there is no bill, it just stops when the credit is used up.")
        self.or_head.setText("<br>".join(parts))
        self.or_note.setText(
            f"Learners pay OpenRouter's cost × {o.get('margin')}. 'Difference' should be close to $0: OpenRouter counts "
            "every use of the server's key (including any testing outside the app), and its days and months are UTC. "
            f"Rupees use your rate of ₹{self.fx:g} per dollar. UPI top-ups this month: "
            f"{rupees((o.get('topups_paise') or {}).get('month'))}, all time {rupees((o.get('topups_paise') or {}).get('all_time'))}.")

    def _show_months(self, rep: dict):
        rows = []
        for m in rep.get("months") or []:
            keep = (m.get("charged_paise") or 0) - round((m.get("cost_usd") or 0) * self.fx * 100)
            rows.append([m["month"], m.get("messages", 0), f"${m.get('cost_usd', 0):.4f} ({self._inr(m.get('cost_usd'))})",
                         rupees(m.get("charged_paise")), rupees(m.get("topup_paise")), rupees(m.get("given_paise")),
                         rupees(keep)])
        self._put(self.months_table, rows)
        self.month.blockSignals(True)
        self.month.clear()
        for m in reversed(rep.get("months") or []):
            self.month.addItem(m["month"])
        self.month.setCurrentText(rep.get("month") or "")
        self.month.blockSignals(False)
        self._show_accounts(rep)

    def _show_accounts(self, rep: dict):
        self._put(self.acc_table, [[a["account"], a.get("note") or "", a.get("messages", 0),
                                    f"${a.get('cost_usd', 0):.4f}", rupees(a.get("charged_paise")),
                                    rupees(a.get("topup_paise")), rupees(a.get("given_paise")),
                                    rupees(a.get("balance_paise"))] for a in rep.get("accounts") or []])

    def _load_month(self):
        m = self.month.currentText()
        if not m:
            return
        try:
            rep = run_responsive(self.client.report, m, busy_text="Reading the month...", parent=self)
        except PremiumError as exc:
            warn(self, "OpenRouter vs learners", str(exc))
            return
        self._show_accounts(rep)

    def _show_topups(self, t: dict):
        import datetime as dt
        fmt = lambda ts: dt.datetime.fromtimestamp(ts).strftime("%d %b %Y %H:%M") if ts else ""  # noqa: E731
        state = ("<b>on</b>" if t.get("enabled") else "<b>off</b>")
        extra = []
        if not t.get("razorpay"):
            extra.append("the Razorpay keys are not on the server yet (Setup guide)")
        elif not t.get("webhook"):
            extra.append("no webhook secret: payments are confirmed when the learner's app checks (every few seconds "
                         "while its QR window is open), not instantly")
        self.top_head.setText(f"UPI top-ups in the learner's app are {state}."
                              + (" Note: " + "; ".join(extra) + "." if extra else ""))
        names = {"created": "Waiting", "paid": "Paid", "expired": "Expired", "cancelled": "Cancelled"}
        self._put(self.top_table, [[fmt(x.get("created_at")), x["account_id"], x.get("note") or "", rupees(x.get("amount")),
                                    names.get(x.get("status"), x.get("status")), fmt(x.get("paid_at")),
                                    x.get("payment_id") or ""] for x in t.get("topups") or []])

    def _open_openrouter(self):
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl(OPENROUTER_CREDITS_PAGE))
