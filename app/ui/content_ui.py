"""Screens for content packs (v0.6.0): the Settings card, Publish and Install."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QLineEdit,
                               QPlainTextEdit, QVBoxLayout)

from app.core import content
from app.ui.widgets import ask, button, card, hrow, info, label, run_responsive, show_error, warn


def _kb(n: int) -> str:
    return f"{n / 1e6:.1f} MB" if n >= 1e6 else f"{max(1, n // 1000)} KB"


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
        self.role = QComboBox()
        for r in content.ROLES:
            self.role.addItem(content.ROLE_NAMES[r], r)
        self.role.setCurrentIndex(max(0, self.role.findData(c["role"])))
        self.folder = QLineEdit(c["folder"])
        self.folder.setPlaceholderText(r"for example G:\My Drive\Stage9 Master")
        form = QFormLayout()
        form.addRow("This computer is", self.role)
        form.addRow("Master folder", hrow(self.folder, button("Choose...", None, self._choose)))
        lay.addLayout(form)
        lay.addLayout(hrow(None, button("Save", None, self._save)))
        self.status = label("")
        lay.addWidget(self.status)
        self.btn_get = button("Get latest content", None, self._get_latest,
                              "Replace this computer's repository with the newest pack from the master folder")
        self.btn_publish = button("Publish content...", "Primary", self._publish,
                                  "Put this computer's repository in the master folder as the next content pack")
        self.btn_install = button("Install new content", "Primary", self._get_latest)
        self.btn_check = button("Check now", None, self.refresh)
        lay.addLayout(hrow(self.btn_check, self.btn_get, self.btn_install, None, self.btn_publish))

    # ------------------------------------------------------------------
    def _choose(self):
        d = QFileDialog.getExistingDirectory(self.page, "Choose the shared master folder (in Google Drive)",
                                             self.folder.text() or str(Path.home()))
        if d:
            self.folder.setText(d)

    def _save(self):
        new_role = self.role.currentData()
        folder = self.folder.text().strip()
        old = content.config(self.ctx.settings)
        if new_role != "standalone" and content.folder_problem(folder):
            warn(self.page, "Shared content", content.folder_problem(folder))
            return
        if new_role == "student" and old["role"] != "student" and not old["installed_version"]:
            if not ask(self.page, "Make this a Student computer?",
                       "On a Student computer the books, questions and mark schemes come from the Studio and cannot "
                       "be changed here.\n\nWhen you install the first content pack, this computer's current "
                       "repository is replaced by the master copy (a backup is made first). Learning records are "
                       "kept.\n\nContinue?", "Make it a Student computer"):
                return
        if new_role == "studio" and folder:
            try:
                (Path(folder) / "releases").mkdir(parents=True, exist_ok=True)
                (Path(folder) / "sources").mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                warn(self.page, "Shared content", f"The master folder cannot be written to: {exc}")
                return
        self.page._audit("content", {"role": old["role"], "folder": old["folder"]},
                         {"role": new_role, "folder": folder})
        content.save(self.ctx.settings, role=new_role, folder=folder)
        self.ctx.notify("content")
        self.refresh()

    def refresh(self):
        s = self.ctx.settings
        db = self.ctx.db
        c = content.config(s)
        r = c["role"]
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
        self.btn_install.setVisible(r == "student")
        self.btn_install.setEnabled(ok and bool(newest) and newest.version > int(c["installed_version"] or 0))

    def _publish(self):
        publish_flow(self.page, self.ctx)
        self.refresh()

    def _get_latest(self):
        p = content.latest(content.config(self.ctx.settings)["folder"])
        if p:
            install_flow(self.page, self.ctx, p)
        self.refresh()


# ---------------------------------------------------------------- flows
def publish_flow(parent, ctx) -> bool:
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


def install_flow(parent, ctx, pack) -> bool:
    db, s = ctx.db, ctx.settings
    try:
        man = pack.manifest()
    except Exception as exc:  # noqa: BLE001
        warn(parent, "Install content", f"The content pack cannot be read yet (is Google Drive still syncing?).\n\n{exc}")
        return False
    counts = man.get("counts") or {}
    text = (f"Install content v{pack.version} from {man.get('publisher', 'the Studio')}, published "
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
        res = content.apply_install(db, ctx.paths, s, job)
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
    info(parent, "Content installed", msg)
    ctx.notify("content")
    return True
