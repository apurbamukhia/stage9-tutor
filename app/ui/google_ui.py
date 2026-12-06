"""v0.10.0: Settings > Google Drive (Studio computers only).

Connect the owner's Google account once, then test the connection. Publishing keeps using the
Drive-for-desktop folder until the switch-over, so nothing changes for the library yet."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QDialog, QDialogButtonBox, QFileDialog, QTextBrowser, QVBoxLayout

from app.cloud import google_auth, manager
from app.cloud.storage import StorageError
from app.logging_setup import get_logger
from app.ui.widgets import ask, button, card, hrow, info, label, run_responsive, show_error, warn

SETUP_STEPS = """
<h3>One-time setup in your Google account (about 15 minutes)</h3>
<p>This gives CamJr its own sign-in key. It is free, and it lives in your Google account.</p>
<ol>
<li>Open <b>console.cloud.google.com</b> signed in with your Google account. Create a project called
<b>CamJr</b>.</li>
<li>Go to <b>APIs &amp; Services &gt; Library</b>, search for <b>Google Drive API</b> and click <b>Enable</b>.</li>
<li>Go to <b>Google Auth Platform</b> (called <i>OAuth consent screen</i> on older screens):
  <ul><li><b>Branding</b>: app name <i>CamJr</i>, your email as support and developer contact. App home page
  <code>https://edtonic.com</code>, privacy policy <code>https://edtonic.com/privacy</code>, terms of service
  <code>https://edtonic.com/terms</code>, authorised domain <code>edtonic.com</code>.</li>
  <li><b>Audience</b>: choose <b>External</b>, then click <b>Publish app</b> so the status is
  <b>In production</b>. (In <i>Testing</i>, Google signs you out every 7 days.)</li>
  <li><b>Data access</b>: add the scope <code>.../auth/drive.file</code> (it is marked non-sensitive).</li></ul></li>
<li><b>Clients &gt; Create client</b>: application type <b>Desktop app</b>, name <i>CamJr Studio</i>.
Click <b>Create</b>, then <b>Download JSON</b>.</li>
<li>Back here: <b>Load sign-in key...</b> and choose that file, then <b>Connect Google account</b> and click
<b>Allow</b> in the browser. If Google says the app is not verified, choose <i>Advanced &gt; Go to CamJr</i> - it is your own project.</li>
<li>Click <b>Test connection</b>. The app creates the folder <b>CamJr Library</b> in your My Drive and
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
        lay.addWidget(label("Studio computers connect to your Google account once. Every publish then also "
                            "sends the content, encrypted, to Google Drive, where Student computers with a "
                            "connection file download it - they need no Drive app and no Google account.", "Small"))
        self.state = label("")
        lay.addWidget(self.state)
        self.btn_guide = button("Setup guide", None, self._guide, "The one-time steps in Google Cloud")
        self.btn_key = button("Load sign-in key...", None, self._load_key, "The JSON file downloaded from Google Cloud")
        self.btn_connect = button("Connect Google account", "Primary", self._connect)
        self.btn_test = button("Test connection", "Primary", self._test)
        self.btn_disconnect = button("Disconnect", None, self._disconnect)
        lay.addLayout(hrow(self.btn_guide, self.btn_key, None, self.btn_disconnect, self.btn_connect, self.btn_test))
        # v0.13.0: Student computers get content through Google Drive with a connection file (no Drive app)
        self.delivery = label("")
        lay.addWidget(self.delivery)
        self.btn_send = button("Send newest content now", None, self._send,
                               "Encrypt the newest published content and put it in Google Drive for the Student "
                               "computers (done by itself after every publish)")
        self.btn_conn = button("Make connection file...", "Primary", self._make_connection,
                               "The file a Student computer loads once to get content with no Drive app")
        lay.addLayout(hrow(None, self.btn_send, self.btn_conn))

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
        self._refresh_delivery(st["connected"])

    def _refresh_delivery(self, connected: bool):
        from app.cloud import delivery as sd
        for w in (self.delivery, self.btn_send, self.btn_conn):
            w.setVisible(connected)
        if not connected:
            return
        ds = sd.load_state(self.ctx.paths.root)
        if ds["packs"]:
            last = ds["packs"][-1]
            text = (f"<b>Student computers:</b> content <b>v{last['version']}</b> is in Google Drive for them "
                    f"(sent {self.ctx.fmt_date(ds['last_upload'], True)}). New content is sent after every publish. "
                    "Student computers that use the master folder switch to it by themselves; others need a "
                    "connection file once.")
        else:
            text = ("<b>Student computers:</b> nothing sent yet. It is sent after the next publish, or click "
                    "<b>Send newest content now</b>.")
        if ds.get("connection_files"):
            names = ", ".join(sorted({c["name"] for c in ds["connection_files"]}))
            text += f"<br>Connection files made for: {names}."
        if ds.get("last_error"):
            text += f"<br><span style='color:#c0392b'>Last attempt failed: {ds['last_error']}</span>"
        self.delivery.setText(text)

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

    # ------------------------------------------------- v0.13.0: Student computers without the Drive app
    def _send(self) -> bool:
        from app.core import content
        from app.ui.content_ui import send_pack
        pack = content.latest(content.config(self.ctx.settings)["folder"])
        if not pack:
            warn(self.page, "Send content", "Nothing has been published yet. Publish content first.")
            return False
        try:
            manifest = pack.manifest()
        except Exception as exc:  # noqa: BLE001
            warn(self.page, "Send content", f"The newest content pack cannot be read: {exc}")
            return False
        line = send_pack(self.page, self.ctx, pack.path, manifest)
        from app.cloud import delivery as sd
        ok = not sd.load_state(self.ctx.paths.root).get("last_error")
        (info if ok else warn)(self.page, "Send content", line)
        self.refresh()
        return ok

    def _make_connection(self):
        from PySide6.QtWidgets import QInputDialog
        from app.cloud import delivery as sd
        ds = sd.load_state(self.ctx.paths.root)
        if not ds.get("channel_id") and not self._send():
            return
        name, ok = QInputDialog.getText(self.page, "Make connection file",
                                        "Who is it for? (shown on that computer, e.g. Family or a school's name)",
                                        text="Family")
        if not ok:
            return
        name = name.strip() or "Family"
        path = save_connection_path(self.page, name)
        if not path:
            return
        ds = sd.load_state(self.ctx.paths.root)
        try:
            Path(path).write_text(sd.connection_text(ds, name), encoding="utf-8")
        except Exception as exc:  # noqa: BLE001
            show_error(self.page, "The connection file could not be saved.", exc)
            return
        from datetime import datetime
        ds.setdefault("connection_files", []).append({"name": name, "made_at": datetime.now().isoformat(timespec="seconds")})
        sd.save_state(self.ctx.paths.root, ds)
        get_logger().info("Connection file made for %s", name)
        # Check it the way a Student computer will use it: no sign-in, no Drive app.
        try:
            packs = run_responsive(sd.verify_public, ds, parent=self.page,
                                   busy_text="Checking the file works without signing in...")
            newest = packs[-1].version if packs else "?"
            info(self.page, "Connection file ready",
                 f"Saved: {path}\n\nChecked: a computer with this file can download content v{newest} with no "
                 "Google account and no Drive app.\n\nCopy the file to the Student computer (USB stick, email...) "
                 "and open CamJr > Settings > Shared content > Load connection file. Keep it private: "
                 "whoever has it can read the content.")
        except Exception as exc:  # noqa: BLE001
            warn(self.page, "Connection file saved, but the check failed",
                 f"Saved: {path}\n\nDownloading without signing in did not work yet: {exc}\n\nGoogle can take a "
                 "minute after sharing; try Make connection file again shortly. If it keeps failing, tell me what "
                 "this message says.")
        self.refresh()


def save_connection_path(parent, name: str) -> str:
    """The save dialog (a function so tests can answer it)."""
    safe = "".join(ch for ch in name if ch.isalnum() or ch in " -_").strip() or "Family"
    f, _ = QFileDialog.getSaveFileName(parent, "Save the connection file",
                                       str(Path.home() / "Desktop" / f"CamJr connection - {safe}.s9connect"),
                                       "CamJr connection (*.s9connect)")
    return f
