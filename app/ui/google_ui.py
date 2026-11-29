"""v0.10.0: Settings > Google Drive (Studio computers only).

Connect the owner's Google account once, then test the connection. Publishing keeps using the
Drive-for-desktop folder until the switch-over, so nothing changes for the library yet."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QDialog, QDialogButtonBox, QFileDialog, QTextBrowser, QVBoxLayout

from app.cloud import google_auth, manager
from app.cloud.storage import StorageError
from app.logging_setup import get_logger
from app.ui.widgets import ask, button, card, hrow, label, run_responsive, show_error, warn

SETUP_STEPS = """
<h3>One-time setup in your Google account (about 15 minutes)</h3>
<p>This gives Stage 9 Tutor its own sign-in key. It is free, and it lives in your Google account.</p>
<ol>
<li>Open <b>console.cloud.google.com</b> signed in with your Google account. Create a project called
<b>Stage 9 Tutor</b>.</li>
<li>Go to <b>APIs &amp; Services &gt; Library</b>, search for <b>Google Drive API</b> and click <b>Enable</b>.</li>
<li>Go to <b>Google Auth Platform</b> (called <i>OAuth consent screen</i> on older screens):
  <ul><li><b>Branding</b>: app name <i>Stage 9 Tutor</i>, your email as support and developer contact.</li>
  <li><b>Audience</b>: choose <b>External</b>, then click <b>Publish app</b> so the status is
  <b>In production</b>. (In <i>Testing</i>, Google signs you out every 7 days.)</li>
  <li><b>Data access</b>: add the scope <code>.../auth/drive.file</code> (it is marked non-sensitive).</li></ul></li>
<li><b>Clients &gt; Create client</b>: application type <b>Desktop app</b>, name <i>Stage 9 Tutor Studio</i>.
Click <b>Create</b>, then <b>Download JSON</b>.</li>
<li>Back here: <b>Load sign-in key...</b> and choose that file, then <b>Connect Google account</b> and click
<b>Allow</b> in the browser. If Google says the app is not verified, choose <i>Advanced &gt; Go to Stage 9
Tutor</i> - it is your own project.</li>
<li>Click <b>Test connection</b>. The app creates the folder <b>Stage 9 Library</b> in your My Drive and
checks it can write and read there.</li>
</ol>
<p>Keep the downloaded key private and do this only on your Studio computers. The app can only see the files
it creates, never the rest of your Drive.</p>
"""


class GoogleCard:
    def __init__(self, page):
        self.page = page
        self.ctx = page.ctx
        self.frame, lay = card("Google Drive connection")
        lay.addWidget(label("Studio computers connect to your Google account once, so the app can keep the "
                            "library in Google Drive by itself. Until the switch-over, publishing still uses the "
                            "Drive-for-desktop folder above.", "Small"))
        self.state = label("")
        lay.addWidget(self.state)
        self.btn_guide = button("Setup guide", None, self._guide, "The one-time steps in Google Cloud")
        self.btn_key = button("Load sign-in key...", None, self._load_key, "The JSON file downloaded from Google Cloud")
        self.btn_connect = button("Connect Google account", "Primary", self._connect)
        self.btn_test = button("Test connection", "Primary", self._test)
        self.btn_disconnect = button("Disconnect", None, self._disconnect)
        lay.addLayout(hrow(self.btn_guide, self.btn_key, None, self.btn_disconnect, self.btn_connect, self.btn_test))

    # ---------------------------------------------------------------- state
    def refresh(self):
        from app.core import content
        studio = content.role(self.ctx.settings) == "studio"
        self.frame.setVisible(studio)
        if not studio:
            return
        st = manager.status(self.ctx.paths, self.ctx.settings)
        if not st["key_loaded"]:
            text = "Not set up yet. Follow the <b>Setup guide</b>, then load the sign-in key."
        elif not st["connected"]:
            text = "Sign-in key loaded. Now <b>Connect Google account</b>."
        else:
            text = f"Connected as <b>{st['account'] or 'your Google account'}</b>, folder <b>{st['root_name']}</b>."
            if st["last_test"]:
                ok = st["last_test_ok"]
                text += ("<br>Last test: <b>passed</b> " if ok else "<br>Last test: <b>failed</b> ") + \
                    f"({self.ctx.fmt_date(st['last_test'], True)}). {st['last_test_note'] or ''}"
            else:
                text += " Click <b>Test connection</b>."
        self.state.setText(text)
        self.btn_key.setVisible(not st["connected"])
        self.btn_connect.setVisible(st["key_loaded"] and not st["connected"])
        self.btn_test.setVisible(st["connected"])
        self.btn_disconnect.setVisible(st["connected"])

    # -------------------------------------------------------------- actions
    def _guide(self):
        d = QDialog(self.page)
        d.setWindowTitle("Google Drive - one-time setup")
        d.resize(720, 620)
        v = QVBoxLayout(d)
        t = QTextBrowser()
        t.setOpenExternalLinks(True)
        t.setHtml(SETUP_STEPS)
        v.addWidget(t)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(d.reject)
        v.addWidget(bb)
        d.exec()

    def _load_key(self):
        f, _ = QFileDialog.getOpenFileName(self.page, "Choose the sign-in key downloaded from Google Cloud",
                                           str(Path.home() / "Downloads"), "Google sign-in key (*.json)")
        if not f:
            return
        try:
            google_auth.save_client(self.ctx.paths.root, Path(f))
        except (google_auth.AuthError, OSError) as exc:
            warn(self.page, "Google sign-in key", str(exc))
            return
        get_logger().info("Google sign-in key loaded")
        self.refresh()

    def _connect(self):
        snap = manager.config(self.ctx.settings)
        try:
            res = run_responsive(manager.connect, self.ctx.paths, snap, parent=self.page,
                                 busy_text="Finish signing in to Google in your browser.\n"
                                           "This window closes by itself when you have clicked Allow.")
        except (google_auth.AuthError, StorageError) as exc:
            warn(self.page, "Google Drive", str(exc))
            return
        except Exception as exc:  # noqa: BLE001
            show_error(self.page, "Connecting to Google did not work.", exc)
            return
        manager.save(self.ctx.settings, **res)
        get_logger().info("Google account connected (%s)", res.get("account"))
        self.refresh()
        self._test()

    def _test(self):
        try:
            store = manager.google_storage(self.ctx.paths, self.ctx.settings)
            res = run_responsive(manager.test, store, parent=self.page, busy_text="Testing the Google Drive connection...")
        except StorageError as exc:
            res = {"last_test_ok": False, "last_test_note": str(exc)}
        manager.save(self.ctx.settings, **res)
        get_logger().info("Google Drive test: %s - %s", "passed" if res.get("last_test_ok") else "failed",
                          res.get("last_test_note"))
        self.refresh()

    def _disconnect(self):
        if not ask(self.page, "Disconnect Google Drive?", "This computer will stop using your Google account. Files "
                   "already in Google Drive stay there. You can connect again at any time.", "Disconnect"):
            return
        run_responsive(google_auth.forget, self.ctx.paths.root, parent=self.page)
        manager.save(self.ctx.settings, account=None, last_test=None, last_test_ok=None, last_test_note=None)
        self.refresh()
