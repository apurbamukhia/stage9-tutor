"""Screens for content packs (v0.6.0): the Settings card, Publish and Install."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Signal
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
            "with one click. Learning records always stay on their own computer. Install <i>Google Drive for desktop</i> "
            "on each computer and share the folder with each computer's Google account - nothing is made public.",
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
        self.btn_check = button("Check now", None, self.refresh)
        self.btn_earlier = button("Install an earlier version...", None, self._earlier,
                                  "Go back to an earlier content pack - learning records are kept")
        lay.addLayout(hrow(self.btn_check, self.btn_get, self.btn_install, self.btn_earlier, None, self.btn_publish))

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

    def _publish(self):
        publish_flow(self.page, self.ctx)
        self.refresh()

    def _earlier(self):
        earlier_flow(self.page, self.ctx)
        self.refresh()

    def _get_latest(self):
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
    if not on_close and parent is not None and hasattr(parent.window(), "statusBar"):
        parent.window().statusBar().showMessage(f"Google Drive updated: content v{job.version} published.", 15000)
        ctx.notify("content")
    return True
