"""Adding many books and tests at once (v0.4.0): batch import and the AI processing queue."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEvent, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout,
                               QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem, QProgressBar,
                               QProgressDialog, QTableWidget, QVBoxLayout)

from app.config import PROVIDERS, SUBJECTS
from app.core import batch, curriculum, repository
from app.ui.widgets import background_extractor, banner, button, copy_to_clipboard, hrow, label, show_error


class BatchImportDialog(QDialog):
    """Check the guessed details for several files, then import them all."""

    COLS = ["File", "Title", "Subject", "Role", "Source type", "Year"]

    def __init__(self, parent, ctx, files: list[Path]):
        super().__init__(parent)
        self.ctx = ctx
        self.files = [Path(f) for f in files if Path(f).suffix.lower() in batch.SUPPORTED]
        skipped = [Path(f).name for f in files if Path(f).suffix.lower() not in batch.SUPPORTED]
        self.setWindowTitle(f"Import {len(self.files)} file(s)")
        self.resize(1100, 560)
        lay = QVBoxLayout(self)
        lay.addWidget(banner("Import only learning materials. Avoid files with personal or sensitive information unrelated "
                             "to learning. Importing a file does not grant rights to reproduce it - follow its licence and "
                             "copyright.", "warn"))
        lay.addWidget(label("Titles come from the file names; subject, role, type and year are <b>guesses</b> from the "
                            "names - check each row and change anything that's wrong.", "Muted"))
        if skipped:
            lay.addWidget(banner("Not supported, so left out: " + ", ".join(skipped), "info"))
        self.table = QTableWidget(len(self.files), len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionMode(QAbstractItemView.NoSelection)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(QHeaderView.ResizeToContents)
        h.setSectionResizeMode(1, QHeaderView.Stretch)
        self.rows = []
        for r, f in enumerate(self.files):
            g = batch.guess_meta(f.name)
            title = QLineEdit(g["title"])
            subj = QComboBox()
            subj.addItem("No specific subject", None)
            for code, name, _ in SUBJECTS:
                subj.addItem(name, code)
            subj.setCurrentIndex(max(0, subj.findData(g["subject_code"])))
            role = QComboBox()
            role.addItems(repository.ROLES)
            role.setCurrentText(g["resource_role"])
            stype = QComboBox()
            stype.addItems(repository.SOURCE_TYPES)
            stype.setCurrentText(g["source_type"])
            year = QLineEdit(str(g["year"]) if g["year"] else "")
            year.setPlaceholderText("unknown")
            year.setMaximumWidth(80)
            name = QLabel(f.name)
            name.setToolTip(str(f))
            for c, w in enumerate((name, title, subj, role, stype, year)):
                self.table.setCellWidget(r, c, w)
            self.table.setRowHeight(r, 40)
            self.rows.append((f, title, subj, role, stype, year))
        lay.addWidget(self.table, 1)
        self.edition = QLineEdit()
        self.edition.setPlaceholderText("Edition / version for all files - leave blank if unknown")
        self.retain = QCheckBox("Keep a copy of each original file (needed for attaching pages and re-checking)")
        self.retain.setChecked(ctx.settings.get("source_retention", "keep") == "keep")
        lay.addLayout(hrow(self.edition, self.retain))
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText(f"Import {len(self.files)} file(s)")
        bb.button(QDialogButtonBox.Ok).setEnabled(bool(self.files))
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def items(self) -> list[tuple[Path, dict]]:
        out = []
        for f, title, subj, role, stype, year in self.rows:
            y = year.text().strip()
            out.append((f, {"title": title.text().strip() or f.stem, "subject_code": subj.currentData(),
                            "resource_role": role.currentText(), "source_type": stype.currentText(),
                            "edition": self.edition.text().strip(), "publication_date": "",
                            "year": int(y) if y.isdigit() else None, "paper": "",
                            "origin": batch.guess_meta(f.name)["origin"],      # v0.12.0
                            "retain_original": self.retain.isChecked()}))
        return out


def run_batch_import(parent, ctx, files: list[Path]) -> bool:
    """Show the dialog, import with a progress bar, report per file. True if anything new was imported."""
    d = BatchImportDialog(parent, ctx, files)
    if not d.files or not d.exec():
        return False
    items = d.items()
    prog = QProgressDialog("Importing...", None, 0, len(items), parent)
    prog.setWindowTitle("Importing files")
    prog.setWindowModality(Qt.ApplicationModal)   # v0.5.1: nothing else can start mid-import
    prog.setMinimumDuration(0)

    def step(i, n, name):
        prog.setLabelText(f"Importing {i} of {n}: {name}")
        prog.setValue(i - 1)
        QGuiApplication.processEvents()

    results = batch.import_many(ctx.db, ctx.paths, ctx.settings, items, step,
                               extractor=background_extractor(prog))
    prog.setValue(len(items))
    ctx.notify("repository")
    new = [r for r in results if r["outcome"] not in ("duplicate", "failed")]
    dup = [r for r in results if r["outcome"] == "duplicate"]
    bad = [r for r in results if r["outcome"] == "failed"]
    lines = [f"Imported {len(new)} file(s)."]
    same = [r for r in new if r.get("duplicate_of")]
    if same:      # v0.15.0: kept, and listed in Library > Duplicates for you to compare
        lines.append(f"{len(same)} of them are identical to a file already in the library - both are kept. Compare "
                     "them in Library > Duplicates:\n" + "\n".join(f"- {r['file']} = {r['duplicate_of']}" for r in same))
    if dup:
        # v0.14.2: say where each identical file already is (it may be hidden by the Library's filters)
        lines.append(f"{len(dup)} already in the repository - the identical file is stored, so no copy was made:\n"
                     + "\n".join(f"- {r['file']} is already in {r['detail'] or repr(r['title'])}" for r in dup))
    if bad:
        lines.append("Could not be imported:\n" + "\n".join(f"- {r['file']}: {r['detail']}" for r in bad))
    box = QDialog(parent)
    box.setWindowTitle("Import finished")
    v = QVBoxLayout(box)
    v.addWidget(label("<br>".join(line.replace("\n", "<br>") for line in lines)))
    pending = batch.pending_parts(ctx.db)
    from app.core import content
    if new and pending and not dup and not bad and content.role(ctx.settings) == "studio":
        # v0.6.1 Studio: straight on to the AI processing - no extra step.
        ProcessQueueDialog(parent, ctx).exec()
        return True
    go = None
    if new and pending:
        v.addWidget(label(f"Next: let an AI propose the questions and objective links. {len(pending)} part(s) are "
                          "waiting in <b>Process with AI</b>.", "Muted"))
        go = button("Process with AI now", "Primary", lambda: (box.accept(), ProcessQueueDialog(parent, ctx).exec()))
    close = button("Close", None, box.reject)
    v.addLayout(hrow(None, close, go) if go else hrow(None, close))
    box.exec()
    return bool(new)


class ProcessQueueDialog(QDialog):
    """Walk through every part waiting for AI extraction: copy prompt -> AI -> paste answer -> next."""

    def __init__(self, parent, ctx, include_processed: bool = False):
        super().__init__(parent)
        self.ctx = ctx
        self.setWindowTitle("Process with AI")
        self.resize(1000, 640)
        self.parts = batch.pending_parts(ctx.db, include_processed)
        self.total = len(self.parts)
        self.stored_count = 0
        self.index = 0
        self.pdf: Path | None = None
        lay = QVBoxLayout(self)
        lay.addWidget(label("For each part: <b>1</b> Copy the prompt and open the AI (attach the pages PDF if offered). "
                            "<b>2</b> When the AI has replied with JSON, copy its whole answer. <b>3</b> Press <b>Paste AI "
                            "answer &amp; store</b>. The next part opens by itself. Everything stays unverified until you "
                            "check it in Review &gt; Verification.", "Muted"))
        self.bar = QProgressBar()
        self.bar.setRange(0, max(1, self.total))
        self.progress_label = label("", None, False)
        lay.addLayout(hrow(self.progress_label, self.bar))
        body = QHBoxLayout()
        self.list = QListWidget()
        self.list.setMaximumWidth(360)
        self.list.setWordWrap(True)
        for p in self.parts:
            self.list.addItem(QListWidgetItem(p.label))
        self.list.currentRowChanged.connect(self._select)
        body.addWidget(self.list)
        right = QVBoxLayout()
        self.head = label("", "H2")
        right.addWidget(self.head)
        self.provider = QComboBox()
        for key, pv in PROVIDERS.items():
            self.provider.addItem(pv["name"], key)
        self.attach = QCheckBox("Attach the original pages as a PDF (recommended for diagrams and scans)")
        self.attach.setChecked(True)
        right.addLayout(hrow(QLabel("AI:"), self.provider, self.attach, None))
        # v0.6.1 hands-free: an answer copied in the AI chat is stored at once and the next prompt is put on
        # the clipboard, so the loop is just paste - wait - copy.
        self.hands_free = QCheckBox("Hands-free: store each answer as soon as you copy it, then put the next "
                                    "prompt on the clipboard")
        self.hands_free.setChecked(bool(ctx.settings.get("hands_free_queue", True)))
        self.hands_free.toggled.connect(lambda on: ctx.settings.set("hands_free_queue", bool(on)))
        right.addWidget(self.hands_free)
        self.waiting = False            # a prompt for the current part is out; its answer is expected
        self._own_clip = ""             # text the app itself put on the clipboard
        self.titles: list[str] = []
        QGuiApplication.clipboard().dataChanged.connect(self._clipboard_changed)
        self.copy_btn = button("Copy prompt && open AI", "Primary", lambda: self._copy_open(True))
        self.pdf_btn = button("Show pages PDF", None, self._show_pdf, "Opens the folder with the PDF selected")
        right.addLayout(hrow(self.copy_btn, self.pdf_btn, None))
        self.clip_hint = banner("An AI answer is on the clipboard.", "ok")
        self.clip_hint.setVisible(False)
        right.addWidget(self.clip_hint)
        self.paste_btn = button("Paste AI answer && store", "Primary", lambda: self._paste_store(False))
        self.skip_btn = button("Skip this part", None, self._skip)
        right.addLayout(hrow(self.paste_btn, self.skip_btn, None))
        self.result = label("", None)
        right.addWidget(self.result)
        right.addStretch(1)
        body.addLayout(right, 1)
        lay.addLayout(body, 1)
        lay.addLayout(hrow(None, button("Close", None, self.reject)))
        if self.parts:
            self.list.setCurrentRow(0)
        else:
            self.head.setText("Nothing is waiting")
            self.result.setText("Every imported source has been processed. Sources you processed by hand before are "
                                "not asked again.")
            for b in (self.copy_btn, self.pdf_btn, self.paste_btn, self.skip_btn):
                b.setEnabled(False)
        self._update_progress()

    # ------------------------------------------------------------ helpers
    def current(self):
        return self.parts[self.index] if 0 <= self.index < len(self.parts) else None

    def _update_progress(self):
        self.bar.setValue(self.stored_count)
        left = sum(1 for i in range(self.list.count()) if not self.list.item(i).data(Qt.UserRole))
        self.progress_label.setText(f"{self.stored_count} stored this time - {left} part(s) left")

    def _select(self, row: int):
        if row < 0 or row >= len(self.parts):
            return
        self.index = row
        p = self.parts[row]
        self.head.setText(p.label)
        self.pdf = None
        is_pdf = bool(p.stored_path and p.stored_path.lower().endswith(".pdf"))
        self.attach.setEnabled(is_pdf)
        self.pdf_btn.setEnabled(False)
        prov = (self.ctx.settings.get("providers") or {}).get(p.subject_code or "", "chatgpt")
        self.provider.setCurrentIndex(max(0, self.provider.findData(prov)))
        done = self.list.item(row).data(Qt.UserRole)
        self.paste_btn.setEnabled(not done)
        self.copy_btn.setEnabled(not done)
        self.result.setText("Stored." if done else "")
        self.clip_hint.setVisible(False)

    def changeEvent(self, ev):
        if ev.type() == QEvent.ActivationChange and self.isActiveWindow():
            text = QGuiApplication.clipboard().text() or ""
            self.clip_hint.setVisible('"items"' in text and "{" in text and self.paste_btn.isEnabled())
        super().changeEvent(ev)

    def _clipboard_changed(self):
        if not (self.waiting and self.hands_free.isChecked() and self.isVisible()):
            return
        text = QGuiApplication.clipboard().text() or ""
        if text == self._own_clip or '"items"' not in text or "{" not in text:
            return
        self.waiting = False
        self._paste_store(auto=True)

    def done(self, r):
        try:
            QGuiApplication.clipboard().dataChanged.disconnect(self._clipboard_changed)
        except (RuntimeError, TypeError):
            pass
        super().done(r)
        if self.stored_count:
            # v0.6.1: the Studio updates Google Drive as soon as processing stops (finished or not).
            from app.ui.content_ui import auto_publish
            names = sorted(set(self.titles))
            auto_publish(self.parent(), self.ctx, "Processed with AI: " + ", ".join(names[:6])
                         + (f" and {len(names) - 6} more" if len(names) > 6 else ""))

    # ------------------------------------------------------------ actions
    def _copy_open(self, open_browser: bool = True):
        p = self.current()
        if not p:
            return
        try:
            codes = [(o["lo_code"], o["lo_text"]) for o in curriculum.objectives(self.ctx.db, p.subject_code)]
            text = batch.part_prompt(self.ctx.db, p, codes)
            if self.attach.isChecked() and self.attach.isEnabled():
                self.pdf = batch.part_pdf(self.ctx.paths, p, self.ctx.db, self.ctx.settings)
        except Exception as exc:  # noqa: BLE001
            show_error(self, "The prompt could not be prepared.", exc)
            return
        if self.pdf:
            text += (f"\n\nATTACHED: \"{self.pdf.name}\" contains the original pages {p.page_from}-{p.page_to}. Use it for "
                     "diagrams and anything the extracted text above is missing; keep page numbers as in the text.")
        self._own_clip = text
        copy_to_clipboard(text)
        if open_browser:
            QDesktopServices.openUrl(QUrl(PROVIDERS[self.provider.currentData()]["url"]))
        self.pdf_btn.setEnabled(bool(self.pdf))
        self.waiting = True
        if self.hands_free.isChecked():
            self.result.setText("Prompt copied - paste it into a <b>new chat</b> with <b>Ctrl+V</b>"
                                + (" and drag in the pages PDF (<i>Show pages PDF</i>)" if self.pdf else "")
                                + ". When the AI replies, just press its <b>Copy</b> button - the answer is stored "
                                  "here by itself and the next prompt is put on the clipboard.")
        else:
            self.result.setText("Prompt copied - paste it into a new chat with <b>Ctrl+V</b>"
                                + (" and drag in the pages PDF (<i>Show pages PDF</i>)" if self.pdf else "")
                                + ". When the AI replies, copy its whole answer and press <b>Paste AI answer &amp; "
                                  "store</b>.")

    def _show_pdf(self):
        if self.pdf and self.pdf.exists():
            import subprocess
            import sys
            if sys.platform == "win32":
                subprocess.Popen(f'explorer /select,"{self.pdf}"')  # noqa: S602,S607
            else:
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.pdf.parent)))

    def _paste_store(self, auto: bool = False):
        p = self.current()
        if not p:
            return
        text = QGuiApplication.clipboard().text() or ""
        if not text.strip():
            self.result.setText("<span style='color:#b42318'>The clipboard is empty - copy the AI's whole answer "
                                "first.</span>")
            return
        if text == self._own_clip or "SOURCE TEXT" in text:
            # v0.6.1: the prompt itself contains an example answer - never store it as questions.
            self.result.setText("<span style='color:#b42318'>The clipboard still holds the <b>prompt</b>, not the "
                                "AI's answer. Paste the prompt into the AI chat, then copy the AI's reply.</span>")
            return
        codes = {o["lo_code"] for o in curriculum.objectives(self.ctx.db)}
        try:
            st = batch.store_part(self.ctx.db, self.ctx.settings, p, text, codes)
        except repository.RepositoryError as exc:
            self.waiting = True          # still expecting a usable answer for this part
            self.result.setText(f"<span style='color:#b42318'><b>Not stored:</b> {exc}</span><br>Tip: ask the AI "
                                "\"Please send the result again as one JSON object only\", then copy "
                                + ("it again." if auto else "and press again."))
            if auto:
                QApplication.beep()
            return
        except Exception as exc:  # noqa: BLE001
            show_error(self, "The answer could not be stored.", exc)
            return
        msg = (f"<b>Stored</b> {st['items']} item(s), {st['mappings']} objective link(s), {st['prerequisites']} "
               "prerequisite proposal(s) - unverified until reviewed.")
        if st["rejected_codes"]:
            msg += f"<br>Unknown objective codes left out: {', '.join(st['rejected_codes'][:8])}"
        if st["skipped"]:
            msg += f"<br>Skipped: {'; '.join(st['skipped'][:5])}"
        item = self.list.item(self.index)
        item.setData(Qt.UserRole, True)
        item.setText("Done - " + p.label)
        self.stored_count += 1
        self.titles.append(p.title)
        self.waiting = False
        self.clip_hint.setVisible(False)
        if not (auto and self.hands_free.isChecked()):
            QGuiApplication.clipboard().clear()
        self.ctx.notify("repository")
        self._update_progress()
        nxt = next((i for i in range(self.index + 1, self.list.count()) if not self.list.item(i).data(Qt.UserRole)),
                   next((i for i in range(self.list.count()) if not self.list.item(i).data(Qt.UserRole)), None))
        if nxt is None:
            self.head.setText("All parts are done")
            self.result.setText(msg + "<br><br>Next: check the proposals in <b>Review &gt; Verification</b>.")
            for b in (self.copy_btn, self.pdf_btn, self.paste_btn, self.skip_btn):
                b.setEnabled(False)
            return
        self.list.setCurrentRow(nxt)
        if auto and self.hands_free.isChecked():
            self._copy_open(open_browser=False)
            self.setWindowTitle(f"Process with AI - stored, next prompt copied ({self.stored_count} done)")
            QApplication.beep()
            self.result.setText(msg + "<br><br><b>The next prompt is already on the clipboard</b> - paste it into a "
                                "new chat with Ctrl+V" + (" and drag in its pages PDF" if self.pdf else "") + ".")
            return
        self.result.setText(msg + "<br><br>Next part is ready - press <b>Copy prompt &amp; open AI</b>.")

    def _skip(self):
        nxt = next((i for i in range(self.index + 1, self.list.count()) if not self.list.item(i).data(Qt.UserRole)), None)
        if nxt is not None:
            self.list.setCurrentRow(nxt)


__all__ = ["BatchImportDialog", "ProcessQueueDialog", "run_batch_import"]
