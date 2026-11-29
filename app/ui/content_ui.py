"""Screens for content packs (v0.6.0): the Settings card, Publish and Install."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
                               QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget)

from app.core import content
from app.logging_setup import get_logger, log_error
from app.ui.widgets import ask, button, card, hrow, info, label, run_responsive, show_error, warn


def _kb(n: int) -> str:
    return f"{n / 1e6:.1f} MB" if n >= 1e6 else f"{max(1, n // 1000)} KB"


def choose_folder(parent, start: str) -> str:
    """The folder picker (a function so tests can answer it)."""
    return QFileDialog.getExistingDirectory(parent, "Choose the shared master folder (in Google Drive)", start)


ROLE_CHOICES = {"standalone": ("Standalone", "This computer only"),
                "studio": ("Studio", "Builds and publishes the library"),
                "student": ("Student", "Receives the library")}


class RoleChooser(QWidget):
    """v0.9.2: the three modes as buttons you click, instead of a drop-down list (on some screens the
    list could snap back to the first choice). Keeps the QComboBox calls the rest of the app uses."""
    changed = Signal(str)

    def __init__(self, current: str):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.keys = list(content.ROLES)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.buttons: list[QPushButton] = []
        for i, key in enumerate(self.keys):
            title, desc = ROLE_CHOICES.get(key, (key, ""))
            b = QPushButton(f"{title}\n{desc}")
            b.setObjectName("Choice")
            b.setCheckable(True)
            b.setToolTip(content.ROLE_NAMES.get(key, title))
            self.group.addButton(b, i)
            self.buttons.append(b)
            lay.addWidget(b, 1)
        self.group.idClicked.connect(lambda i: self.changed.emit(self.keys[i]))
        self.setCurrentIndex(max(0, self.findData(current)))

    def currentData(self) -> str:
        i = self.group.checkedId()
        return self.keys[i] if 0 <= i < len(self.keys) else "standalone"

    def findData(self, key: str) -> int:
        return self.keys.index(key) if key in self.keys else -1

    def setCurrentIndex(self, i: int) -> None:
        if 0 <= i < len(self.buttons):
            self.buttons[i].setChecked(True)


class ContentCard:
    """The 'Shared content (Google Drive)' card on the Settings page."""

    def __init__(self, page):
        self.page = page
        self.ctx = page.ctx
        c = content.config(self.ctx.settings)
        self.frame, lay = card("Shared content (Google Drive)")
        lay.addWidget(label(
            "Keep one master copy of the books, questions and mark schemes in a Google Drive folder. The <b>Studio</b> "
            "computer adds and processes books and <b>publishes</b> a content pack; <b>Student</b> computers install it "
            "with one click. Learning records always stay on their own computer. The Studio uses <i>Google Drive for "
            "desktop</i>; Student computers either use it too, or simply load a <b>connection file</b> from the "
            "Studio and need no Drive app and no Google account.",
            "Small"))
        self.role = RoleChooser(c["role"])
        self.folder = QLineEdit(c["folder"])
        self.folder.setPlaceholderText(r"for example G:\My Drive\Stage9 Master")
        form = QFormLayout()
        self.form = form
        form.addRow("This computer is", self.role)
        self.folder_row = hrow(self.folder, button("Choose...", None, self._choose))
        form.addRow("Master folder", self.folder_row)
        lay.addLayout(form)
        self.auto = QCheckBox("Studio: update Google Drive by itself - after processing with AI and when the app closes")
        self.auto.setChecked(bool(c.get("auto_publish", True)))
        self.auto.toggled.connect(lambda on: content.save(self.ctx.settings, auto_publish=bool(on)))
        self.save_btn = button("Save folder", "Primary", self._save)
        lay.addLayout(hrow(self.auto, None, self.save_btn))
        # v0.9.3: a mode applies as soon as it is clicked (a Drive folder is asked for first when one is needed)
        self.role.changed.connect(self.pick)
        from app import edition
        if edition.fixed_role():       # v0.11.0: the mode comes with the app
            form.setRowVisible(self.role, False)
            title = ROLE_CHOICES[edition.fixed_role()][0]
            lay.insertWidget(1, label(f"This computer is the <b>{title}</b>: that comes with this app.", "Small"))
        self.saved = label("", "Small")
        self.saved.setVisible(False)
        lay.addWidget(self.saved)
        self.status = label("")
        lay.addWidget(self.status)
        self.btn_get = button("Get latest content", None, self._get_latest,
                              "Replace this computer's repository with the newest pack from the master folder")
        self.btn_publish = button("Publish content...", "Primary", self._publish,
                                  "Put this computer's repository in the master folder as the next content pack")
        self.btn_install = button("Install new content", "Primary", self._get_latest)
        self.btn_check = button("Check now", None, self._check_now)
        # v0.13.0: Student computers can get content through a connection file instead of the Drive app
        self.btn_connect = button("Load connection file...", None, self._load_connection,
                                  "The file made on the Studio: content then comes through Google Drive with no "
                                  "Drive app and no Google account")
        self.btn_earlier = button("Install an earlier version...", None, self._earlier,
                                  "Go back to an earlier content pack - learning records are kept")
        lay.addLayout(hrow(self.btn_check, self.btn_get, self.btn_install, self.btn_earlier, self.btn_connect, None,
                           self.btn_publish))

    # ------------------------------------------------------------------
    def _choose(self):
        d = choose_folder(self.page, self.folder.text() or str(Path.home()))
        if d:
            self.folder.setText(d)

    def pick(self, key: str) -> None:
        """A mode was clicked (here or in the sidebar menu): apply it now. Studio and Student need the Drive
        folder, so the folder chooser opens first when none is set; cancelling it keeps the current mode."""
        self.role.setCurrentIndex(max(0, self.role.findData(key)))
        self._show_rows(key)
        if key == content.role(self.ctx.settings) and key != "standalone" and not content.folder_problem(
                self.folder.text().strip()):
            return
        if key != "standalone" and content.folder_problem(self.folder.text().strip()):
            self.saved.setText(f"Choose the Google Drive folder for <b>{ROLE_CHOICES[key][0]}</b>.")
            self.saved.setVisible(True)
            self._choose()
            if content.folder_problem(self.folder.text().strip()):
                self._revert("No folder chosen, so nothing changed.")
                return
        if not self._apply(key, self.folder.text().strip()):
            self._revert()

    def _revert(self, note: str | None = None) -> None:
        cur = content.role(self.ctx.settings)
        self.role.setCurrentIndex(max(0, self.role.findData(cur)))
        self._show_rows(cur)
        if note:
            self.saved.setText(note)
            self.saved.setVisible(True)

    def _show_rows(self, key: str) -> None:
        shared = key != "standalone"
        self.form.setRowVisible(self.folder_row, shared)
        self.save_btn.setVisible(shared)
        self.auto.setVisible(key == "studio")

    def _save(self):
        self._apply(self.role.currentData(), self.folder.text().strip())

    def _apply(self, new_role: str, folder: str) -> bool:
        old = content.config(self.ctx.settings)
        if new_role != "standalone" and content.folder_problem(folder):
            warn(self.page, "Shared content", content.folder_problem(folder))
            return False
        if new_role == "student" and old["role"] != "student" and not old["installed_version"]:
            if not ask(self.page, "Make this a Student computer?",
                       "On a Student computer the books, questions and mark schemes come from the Studio and cannot "
                       "be changed here.\n\nWhen you install the first content pack, this computer's current "
                       "repository is replaced by the master copy (a backup is made first). Learning records are "
                       "kept.\n\nContinue?", "Make it a Student computer"):
                return False
        if new_role == "studio" and folder:
            try:
                (Path(folder) / "releases").mkdir(parents=True, exist_ok=True)
                (Path(folder) / "sources").mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                warn(self.page, "Shared content", f"The master folder cannot be written to: {exc}")
                return False
        self.page._audit("content", {"role": old["role"], "folder": old["folder"]},
                         {"role": new_role, "folder": folder})
        content.set_role(self.ctx.settings, new_role, folder=folder)
        get_logger().info("Shared content saved: %s -> %s, folder %s", old["role"], new_role, folder or "-")
        saved = content.role(self.ctx.settings)
        title = ROLE_CHOICES.get(saved, (saved,))[0]
        self.saved.setText(f"Saved. This computer is now <b>{title}</b>" + (f", using {folder}." if folder and saved != "standalone" else "."))
        self.saved.setVisible(True)
        self.ctx.notify("content")
        self.refresh()
        return True

    def refresh(self):
        s = self.ctx.settings
        db = self.ctx.db
        c = content.config(s)
        r = c["role"]
        self.role.setCurrentIndex(max(0, self.role.findData(r)))     # always show the saved mode
        self._show_rows(r)
        self.btn_connect.setVisible(r == "student")
        if r == "student" and c.get("remote"):
            self._refresh_remote(c)
            return
        self.btn_connect.setText("Load connection file...")
        newest = None
        problem = content.folder_problem(c["folder"]) if r != "standalone" else None
        if r != "standalone" and not problem:
            try:
                newest = content.latest(c["folder"])
            except OSError as exc:
                problem = str(exc)
        lines = []
        if r == "standalone":
            lines.append("The repository is managed on this computer only. Choose Studio or Student to share it.")
        elif problem:
            lines.append(f"<span style='color:#c0392b'>{problem}</span>")
        else:
            here = c["installed_version"]
            lines.append(f"Master folder: newest content <b>v{newest.version}</b>" if newest
                         else "Master folder: no content published yet.")
            lines.append(f"This computer has content <b>v{here}</b>"
                         f" (installed {self.ctx.fmt_date(c['installed_at'], True)})." if here
                         else "This computer has not installed any content pack yet.")
            if r == "studio" and not db.demo:
                if c["fingerprint"] is None or content.unpublished_changes(db, s):
                    lines.append("<b>This computer has changes that are not published yet.</b>")
                if newest and newest.version > int(c["based_on"] or 0):
                    lines.append("<b>Newer content is in the master folder - get it before making changes here.</b>")
            if newest and r == "student" and newest.version > int(here or 0):
                lines.append(f"<b>New content v{newest.version} is ready to install.</b>")
        if db.demo and r != "standalone":
            lines.append("Switch to your real data to publish or install content.")
        self.status.setText("<br>".join(lines))
        ok = r != "standalone" and not problem and not db.demo
        self.btn_check.setVisible(r != "standalone")
        self.btn_publish.setVisible(r == "studio")
        self.btn_publish.setEnabled(ok)
        self.btn_get.setVisible(r == "studio")
        self.btn_get.setEnabled(ok and bool(newest) and newest.version > int(c["installed_version"] or 0))
        floor = max(int(c["installed_version"] or 0), int(c["skipped"] or 0))
        self.btn_install.setVisible(r == "student")
        self.btn_install.setEnabled(ok and bool(newest) and newest.version > floor)
        self.btn_earlier.setVisible(r != "standalone")
        self.btn_earlier.setEnabled(ok and bool(newest))
        self.auto.setVisible(r == "studio")
        if r == "student" and int(c["skipped"] or 0) > int(c["installed_version"] or 0):
            lines.append(f"Went back to v{c['installed_version']}: versions up to v{c['skipped']} are not offered again; "
                         "newer content will be.")
            self.status.setText("<br>".join(lines))

    def _refresh_remote(self, c: dict) -> None:
        """v0.13.0: a Student computer that uses a connection file (no master folder needed)."""
        rem, db = c["remote"], self.ctx.db
        self.form.setRowVisible(self.folder_row, False)
        self.save_btn.setVisible(False)
        here, newest = int(c["installed_version"] or 0), rem.get("newest")
        lines = [f"Gets its content from <b>{rem.get('name') or 'your Studio'}</b> through Google Drive - no Drive "
                 "app and no Google account needed. New content is installed by itself."]
        lines.append(f"Newest content: <b>v{newest}</b>." if newest else "No content published yet.")
        lines.append(f"This computer has content <b>v{here}</b> (installed {self.ctx.fmt_date(c['installed_at'], True)})."
                     if here else "This computer has not installed any content yet.")
        if rem.get("last_check"):
            lines.append(f"Last checked {self.ctx.fmt_date(rem['last_check'], True)}.")
        if rem.get("last_error"):
            lines.append(f"<span style='color:#c0392b'>{rem['last_error']}</span>")
        if db.demo:
            lines.append("Switch to your real data to install content.")
        self.status.setText("<br>".join(lines))
        self.btn_check.setVisible(True)
        self.btn_install.setVisible(True)
        self.btn_install.setEnabled(not db.demo and bool(newest) and int(newest) > content.floor(self.ctx.settings))
        for b in (self.btn_publish, self.btn_get, self.btn_earlier):
            b.setVisible(False)
        self.btn_connect.setText("Load another connection file...")

    def _load_connection(self):
        load_connection_file(self.page, self.ctx)
        self.refresh()

    def _fetch_remote(self):
        """Read the connection's channel now (the person clicked). Returns the packs, or None."""
        from app.core import delivery
        r = content.remote(self.ctx.settings)
        if not r:
            return None
        try:
            packs = run_responsive(delivery.fetch_channel, r["channel"], r["key"], parent=self.page,
                                   busy_text="Checking for new content...")
        except Exception as exc:  # noqa: BLE001
            content.note_remote(self.ctx.settings, last_check=content.now_iso(), last_error=str(exc))
            return None
        content.note_remote(self.ctx.settings, last_check=content.now_iso(), last_error=None,
                            newest=packs[-1].version if packs else None)
        return packs

    def _check_now(self):
        if content.role(self.ctx.settings) == "student" and content.remote(self.ctx.settings):
            self._fetch_remote()
        self.refresh()

    def _publish(self):
        publish_flow(self.page, self.ctx)
        self.refresh()

    def _earlier(self):
        earlier_flow(self.page, self.ctx)
        self.refresh()

    def _get_latest(self):
        if content.role(self.ctx.settings) == "student" and content.remote(self.ctx.settings):
            from app.core import delivery
            packs = self._fetch_remote()
            rp = delivery.newest_after(packs or [], content.floor(self.ctx.settings))
            if rp:
                remote_install_flow(self.page, self.ctx, rp)
            self.refresh()
            return
        p = content.latest(content.config(self.ctx.settings)["folder"])
        if p:
            install_flow(self.page, self.ctx, p)
        self.refresh()


# ---------------------------------------------------------------- flows
def publish_flow(parent, ctx, default_notes: str = "") -> bool:
    db, s = ctx.db, ctx.settings
    counts = content.summary_counts(db)
    d = QDialog(parent)
    d.setWindowTitle("Publish content")
    v = QVBoxLayout(d)
    newest = content.latest(content.config(s)["folder"])
    v.addWidget(label(
        f"This puts this computer's repository in the master folder as <b>content v{(newest.version if newest else 0) + 1}"
        f"</b>: {counts['sources']} book(s) and test(s), {counts['questions']} question(s) "
        f"({counts['verified']} verified), {counts['mappings']} objective link(s), plus the curriculum. New original "
        "files are copied once. Student computers will be offered it."))
    notes = QPlainTextEdit()
    notes.setPlaceholderText("What changed? (optional - shown on the student computer, e.g. 'Added 2023 Maths paper 1')")
    notes.setFixedHeight(80)
    notes.setPlainText(default_notes)
    v.addWidget(notes)
    bb = QDialogButtonBox()
    bb.addButton("Publish", QDialogButtonBox.AcceptRole)
    bb.addButton("Cancel", QDialogButtonBox.RejectRole)
    bb.accepted.connect(d.accept)
    bb.rejected.connect(d.reject)
    v.addWidget(bb)
    if not d.exec():
        return False
    try:
        job = content.prepare_publish(db, ctx.paths, s, notes.toPlainText())
        run_responsive(content.run_publish, job, busy_text="Publishing content...", parent=parent, with_progress=True)
        content.finish_publish(db, s, job)
    except content.ContentError as exc:
        warn(parent, "Publish content", str(exc))
        return False
    except Exception as exc:  # noqa: BLE001
        show_error(parent, "The content could not be published. Nothing on the student computers has changed.", exc)
        return False
    r = job.result
    msg = (f"Content v{r['version']} is published ({_kb(r['size'])}). {r['copied']} new original file(s) were copied to "
           "the master folder.\n\nGoogle Drive will now upload it; student computers are offered it once it has "
           "synced.")
    if r["missing"]:
        msg += (f"\n\n{len(r['missing'])} original file(s) are missing on this computer and were not copied - "
                "their questions are included, but pages from them cannot be attached or viewed.")
    sent = deliver_after_publish(parent, ctx, job)        # v0.13.0
    if sent:
        msg += "\n\n" + sent
    info(parent, "Published", msg)
    ctx.notify("content")
    return True


def install_flow(parent, ctx, pack, earlier: bool = False) -> bool:
    db, s = ctx.db, ctx.settings
    try:
        man = pack.manifest()
    except Exception as exc:  # noqa: BLE001
        warn(parent, "Install content", f"The content pack cannot be read yet (is Google Drive still syncing?).\n\n{exc}")
        return False
    counts = man.get("counts") or {}
    text = (("Go back to" if earlier else "Install") + f" content v{pack.version} from {man.get('publisher', 'the Studio')}, published "
            f"{ctx.fmt_date(man.get('created_at'), True)}?\n\n"
            f"{counts.get('sources', '?')} book(s) and test(s), {counts.get('questions', '?')} question(s) "
            f"({counts.get('verified', '?')} verified).")
    if man.get("notes"):
        text += f"\n\nWhat changed: {man['notes']}"
    studio = content.role(s) == "studio"
    if studio and content.unpublished_changes(db, s):
        text += ("\n\nWARNING: this computer has changes that are not published. Installing replaces them "
                 "(they stay in the backup made first).")
    text += ("\n\nA backup is made first. Learning records are not changed." if not studio else
             "\n\nA backup is made first.")
    if not ask(parent, "Install content", text, "Install"):
        return False
    reason = ""
    if studio and content.unpublished_changes(db, s):
        # v0.12.0: replacing unpublished library work needs a reason, kept in the change log
        from PySide6.QtWidgets import QInputDialog
        reason, ok = QInputDialog.getMultiLineText(
            parent, "Why replace the unpublished changes?",
            "These library changes were never published. They stay in the backup made first.\n"
            "Why should they be replaced? (required - kept in the change log)")
        if not ok or not reason.strip():
            return False
    session = getattr(parent.window(), "pages", {}).get("session") if parent else None
    try:
        if session is not None and session.has_open_session():
            session.save_now()
    except Exception:  # noqa: BLE001
        pass
    try:
        job = content.InstallJob(pack, Path(content.config(s)["folder"]), ctx.paths.root)
        run_responsive(content.run_install_files, job, busy_text=f"Installing content v{pack.version}...",
                       parent=parent, with_progress=True)
        res = content.apply_install(db, ctx.paths, s, job, earlier=earlier, reason=reason,
                                    confirmed_by=s.get("display_name") or "")
    except content.ContentError as exc:
        warn(parent, "Install content", str(exc))
        return False
    except Exception as exc:  # noqa: BLE001
        show_error(parent, "The content could not be installed. This computer's repository was not changed - "
                           "or, if it was, the backup made first can be restored in Settings.", exc)
        return False
    msg = f"Content v{res['version']} is installed. {res['copied']} original file(s) were copied."
    if res["unavailable"]:
        msg += (f"\n\n{len(res['unavailable'])} original file(s) are not in the master folder yet (Google Drive may "
                "still be syncing). Install again later to fetch them; everything else works now.")
    if earlier and studio:
        if ask(parent, "Content restored",
               msg + "\n\nThis computer now has the earlier content. Publish it now as the newest version, so the "
                     "student computers go back too?", "Publish now", "Later"):
            ctx.notify("content")
            return publish_flow(parent, ctx, f"Went back to the content of v{res['version']}") or True
    else:
        info(parent, "Content installed", msg)
    ctx.notify("content")
    return True


def earlier_flow(parent, ctx) -> bool:
    """Pick any published content pack and install it (v0.6.1 rollback)."""
    c = content.config(ctx.settings)
    found = list(reversed(content.packs(c["folder"])))
    if not found:
        info(parent, "Earlier versions", "No content has been published to the master folder yet.")
        return False
    d = QDialog(parent)
    d.setWindowTitle("Install an earlier content version")
    d.resize(640, 420)
    v = QVBoxLayout(d)
    v.addWidget(label("Choose the version to go back to. A backup is made first; learning records are not changed. "
                      "Old versions are never deleted, so you can always come forward again."))
    lst = QListWidget()
    for p in found:
        try:
            m = p.manifest()
            cnt = m.get("counts") or {}
            text = (f"v{p.version} - {ctx.fmt_date(m.get('created_at'), True)} - {cnt.get('sources', '?')} book(s), "
                    f"{cnt.get('questions', '?')} question(s)" + (f"\n     {m['notes']}" if m.get("notes") else ""))
        except Exception:  # noqa: BLE001
            text = f"v{p.version} - (cannot be read yet - still syncing?)"
        if p.version == int(c["installed_version"] or 0):
            text += "   (installed now)"
        it = QListWidgetItem(text)
        it.setData(256, p.version)
        lst.addItem(it)
    lst.setCurrentRow(min(1, lst.count() - 1))
    v.addWidget(lst, 1)
    bb = QDialogButtonBox()
    bb.addButton("Install this version", QDialogButtonBox.AcceptRole)
    bb.addButton("Cancel", QDialogButtonBox.RejectRole)
    bb.accepted.connect(d.accept)
    bb.rejected.connect(d.reject)
    v.addWidget(bb)
    if not d.exec() or not lst.currentItem():
        return False
    ver = lst.currentItem().data(256)
    pack = next(p for p in found if p.version == ver)
    newest = found[0]
    return install_flow(parent, ctx, pack, earlier=pack.version < newest.version)


def auto_publish(parent, ctx, notes: str = "", on_close: bool = False) -> bool:
    """Studio: publish by itself when there is something new (v0.6.1). Never blocks or bothers on failure -
    the changes stay on this computer and are published next time."""
    try:
        due, why = content.auto_publish_due(ctx.db, ctx.settings)
    except Exception as exc:  # noqa: BLE001
        log_error("Automatic publish check failed", exc)
        return False
    if not due:
        if why not in ("off", "nothing new"):
            get_logger().info("Automatic publish skipped: %s", why)
            if not on_close and parent is not None and hasattr(parent.window(), "statusBar"):
                parent.window().statusBar().showMessage(f"Google Drive not updated: {why}", 15000)
        return False
    try:
        job = content.prepare_publish(ctx.db, ctx.paths, ctx.settings, notes or "Automatic update from the Studio")
        run_responsive(content.run_publish, job, parent=parent, with_progress=True,
                       busy_text="Updating Google Drive..." + (" (then the app closes)" if on_close else ""))
        content.finish_publish(ctx.db, ctx.settings, job)
    except Exception as exc:  # noqa: BLE001
        log_error("Automatic publish failed", exc)
        if not on_close and parent is not None and hasattr(parent.window(), "statusBar"):
            parent.window().statusBar().showMessage(f"Google Drive could not be updated ({exc}). Your work is safe on "
                                                    "this computer and will be published next time.", 20000)
        return False
    get_logger().info("Automatic publish: content v%s", job.version)
    sent = deliver_after_publish(parent, ctx, job)        # v0.13.0
    if sent and not on_close and parent is not None and hasattr(parent.window(), "statusBar"):
        parent.window().statusBar().showMessage(sent, 20000)
    if not on_close and parent is not None and hasattr(parent.window(), "statusBar"):
        parent.window().statusBar().showMessage(f"Google Drive updated: content v{job.version} published.", 15000)
        ctx.notify("content")
    return True


# ---------------------------------------------------------------- v0.13.0: delivery without the Drive app
def deliver_after_publish(parent, ctx, job) -> str | None:
    """Studio: after a publish, also send the pack (encrypted) to Google Drive for computers that use a
    connection file. Returns a line for the message, or None when the Google connection is not set up.
    A failure never undoes the publish; it is tried again next time."""
    try:
        from app.cloud import manager
    except ImportError:               # Stage 9 Tutor has no Google connection
        return None
    try:
        if not manager.status(ctx.paths, ctx.settings)["connected"]:
            return None
    except Exception:  # noqa: BLE001
        return None
    return send_pack(parent, ctx, Path(job.result["path"]), job.manifest)


def send_pack(parent, ctx, pack_path: Path, manifest: dict) -> str:
    from app.cloud import delivery as sd
    from app.cloud import manager
    root = ctx.paths.root
    try:
        key = sd.ensure_key(root)
        state = sd.load_state(root)
        store = manager.google_storage(ctx.paths, ctx.settings)
        new = run_responsive(sd.upload, store, key, state, pack_path, manifest, parent=parent, with_progress=True,
                             busy_text=f"Sending content v{manifest['version']} to Google Drive...")
        changed = new.pop("channel_changed", False)
        sd.save_state(root, new)
        get_logger().info("Content v%s sent to Google Drive for connection files", manifest["version"])
        line = f"Content v{manifest['version']} was also sent to Google Drive for the Student computers."
        if share_connection_in_folder(ctx, new):
            line += (" Student computers that still use the master folder switch over by themselves - after "
                     "that they no longer need the Drive app.")
        if changed:
            line += (" The link changed, so make a new connection file (Settings > Google Drive) and load it on "
                     "each Student computer.")
        return line
    except Exception as exc:  # noqa: BLE001
        log_error("Sending content to Google Drive failed", exc)
        try:
            st = sd.load_state(root)
            st["last_error"] = str(exc)
            sd.save_state(root, st)
        except Exception:  # noqa: BLE001
            pass
        return (f"Sending it to Google Drive for the Student computers did not work ({exc}). It is tried again at "
                "the next publish, or use Settings > Google Drive > Send newest content now.")


FOLDER_CONNECTION = "connection.s9connect"


def share_connection_in_folder(ctx, state: dict) -> bool:
    """v0.13.0: put the family connection file in the shared master folder, so Student computers that still
    use the folder pick it up by themselves - nobody carries a file around. Returns True when written."""
    from app.cloud import delivery as sd
    folder = content.config(ctx.settings)["folder"]
    if content.folder_problem(folder):
        return False
    target = Path(folder) / FOLDER_CONNECTION
    try:
        text = sd.connection_text(state, "Family")
        if target.exists():
            from app.core import delivery
            old = delivery.parse_connection(target.read_text(encoding="utf-8"))
            if old["channel"] == state["channel_id"] and old["key"] == sd.key_of(state):
                return True
        tmp = target.with_name(target.name + ".partial")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(target)
        return True
    except Exception as exc:  # noqa: BLE001
        log_error("The connection file could not be put in the master folder", exc)
        return False


def adopt_folder_connection(settings) -> bool:
    """Stage 9 Tutor: a Student computer that uses the master folder finds the Studio's connection file there
    and switches to it by itself (no file to carry, no question). Returns True when it switched."""
    from app.core import delivery
    c = content.config(settings)
    if c["role"] != "student" or content.remote(settings) or content.folder_problem(c["folder"]):
        return False
    f = Path(c["folder"]) / FOLDER_CONNECTION
    try:
        conn = delivery.parse_connection(f.read_text(encoding="utf-8"))
    except (OSError, delivery.DeliveryError):
        return False
    content.set_remote(settings, conn)
    get_logger().info("Connection file found in the master folder: now getting content through Google Drive (%s)",
                      conn["name"])
    return True


def load_connection_file(parent, ctx, path: str | None = None) -> bool:
    """Stage 9 Tutor: load the connection file made on the Studio, then check it works."""
    from app.core import delivery
    if path is None:
        path, _ = QFileDialog.getOpenFileName(parent, "Choose the connection file from your Studio",
                                              str(Path.home() / "Downloads"), "Stage 9 connection (*.s9connect)")
        if not path:
            return False
    try:
        conn = delivery.parse_connection(Path(path).read_text(encoding="utf-8"))
        packs = run_responsive(delivery.fetch_channel, conn["channel"], conn["key"], parent=parent,
                               busy_text="Checking the connection...")
    except (delivery.DeliveryError, OSError) as exc:
        warn(parent, "Connection file", str(exc))
        return False
    content.set_remote(ctx.settings, conn)
    newest = packs[-1].version if packs else None
    content.note_remote(ctx.settings, last_check=content.now_iso(), newest=newest)
    get_logger().info("Connection file loaded: %s (newest content v%s)", conn["name"], newest)
    info(parent, "Connected", f"This computer now gets its content from <b>{conn['name']}</b> through Google Drive, "
         "with no Drive app and no Google account. New content is installed by itself."
         + (f"\n\nNewest content: v{newest}." if newest else ""))
    ctx.notify("content")
    return True


def remote_install_flow(parent, ctx, rp, auto: bool = False) -> bool:
    """Stage 9 Tutor: download, open and install one pack from the connection. Learning records are not
    changed; a backup is made first (as for every install). auto: no questions, messages in the status bar."""
    import shutil
    from app.core import delivery
    db, s = ctx.db, ctx.settings
    r = content.remote(s)
    if not r:
        return False
    win = parent.window() if parent is not None else None

    def tell(title, text, bad=False):
        if auto and win is not None and hasattr(win, "statusBar"):
            win.statusBar().showMessage(text.replace("\n\n", " "), 20000)
        elif bad:
            warn(parent, title, text)
        else:
            info(parent, title, text)

    if not auto:
        text = f"Install content v{rp.version}" + (f" from {rp.publisher}" if rp.publisher else "") + \
            (f", published {ctx.fmt_date(rp.created_at, True)}" if rp.created_at else "") + "?"
        if rp.notes:
            text += f"\n\nWhat changed: {rp.notes}"
        text += "\n\nA backup is made first. Learning records are not changed."
        if not ask(parent, "Install content", text, "Install"):
            return False
    session = getattr(win, "pages", {}).get("session") if win is not None else None
    try:
        if session is not None and session.has_open_session():
            session.save_now()
    except Exception:  # noqa: BLE001
        pass
    folder = None
    try:
        folder = run_responsive(delivery.download_pack, rp, r["key"], parent=parent, with_progress=True,
                                busy_text=f"Getting new content v{rp.version}...")
        name = f"stage9-content-v{rp.version:04d}.zip"
        job = content.InstallJob(content.Pack(rp.version, folder / "releases" / name), None, ctx.paths.root)
        run_responsive(content.run_install_files, job, busy_text=f"Installing content v{rp.version}...",
                       parent=parent, with_progress=True)
        res = content.apply_install(db, ctx.paths, s, job)
    except (delivery.DeliveryError, content.ContentError) as exc:
        content.note_remote(s, last_error=str(exc))
        tell("Install content", f"New content v{rp.version} could not be installed: {exc}", bad=True)
        return False
    except Exception as exc:  # noqa: BLE001
        content.note_remote(s, last_error=str(exc))
        log_error("Installing content from the connection failed", exc)
        if auto:
            tell("Install content", f"New content v{rp.version} could not be installed now; it is tried again later.")
        else:
            show_error(parent, "The content could not be installed. This computer's content was not changed - or, "
                               "if it was, the backup made first can be restored in Settings.", exc)
        return False
    finally:
        if folder is not None:
            shutil.rmtree(folder, ignore_errors=True)
    content.note_remote(s, last_error=None)
    get_logger().info("Content v%s installed from the connection%s", res["version"], " (automatic)" if auto else "")
    tell("Content installed", f"Content v{res['version']} is installed. Learning records were not changed.")
    ctx.notify("content")
    return True


class RemoteChecker(QObject):
    """Looks for new content through the connection on a background thread (never blocks the window)."""
    done = Signal(object, object)            # list of RemotePack or None, error text or None

    def __init__(self, parent=None):
        super().__init__(parent)
        self.busy = False

    def start(self, settings) -> bool:
        r = content.remote(settings)
        if not r or self.busy:
            return False
        self.busy = True
        import threading
        from app.core import delivery

        def run():
            try:
                packs, err = delivery.fetch_channel(r["channel"], r["key"]), None
            except Exception as exc:  # noqa: BLE001
                packs, err = None, str(exc)
            self.busy = False
            self.done.emit(packs, err)
        threading.Thread(target=run, name="content-check", daemon=True).start()
        return True
