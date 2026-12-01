"""v0.14.0 pilot: Library > Repository > More actions > Classify with AI (Studio only).

One document at a time, part by part: copy the prompt (with the original pages as a PDF) into the AI chat, paste
the AI's answer back, then see every proposed change with its reason and tick what to apply. Nothing changes
before Apply; corrections become new revisions of the same item, nothing is deleted, and all of it is written
to the change log."""
from __future__ import annotations

from html import escape
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout)

from app.config import PROVIDERS
from app.core import batch, classify, curriculum, repository
from app.ui.widgets import button, copy_to_clipboard, hrow, label, show_error

KIND_NAMES = {"document": "What the document is", "revise": "Corrections and re-classifications",
              "retire": "Not real items (set aside, kept)", "new": "Missing items to add",
              "mapping": "Objectives and Bloom levels", "asset": "Diagrams, tables and equations"}


def change_tooltip(c) -> str:
    """v0.14.2: hovering shows the wording itself - old and new side by side for corrections."""
    def block(title, text):
        return (f"<b>{title}</b><p style='white-space:pre-wrap; margin:2px 0 8px 0'>{escape(str(text or '-'))[:1500]}</p>")
    if c.kind == "revise":
        before, fields = c.data.get("before", {}), c.data.get("fields", {})
        out = []
        for f, name in (("body_text", "wording"), ("answer_text", "answer")):
            if f in fields:
                out.append(block(f"Now ({name}):", before.get(f)) + block(f"Proposed ({name}):", fields[f]))
        others = [f"{f.replace('_', ' ')}: {before.get(f) if before.get(f) is not None else '-'} -> {fields[f]}"
                  for f in fields if f not in ("body_text", "answer_text")]
        if others:
            out.append(block("Other changes:", "\n".join(others)))
        return "".join(out) or escape(c.summary)
    if c.kind == "retire":
        return block("Stored wording:", c.data.get("before")) + "<i>Unticked: tick it only if you agree.</i>"
    if c.kind == "new":
        d = c.data
        return block("Wording:", d.get("body_text")) + (block("Answer:", d.get("answer_text")) if d.get("answer_text") else "")
    if c.kind == "asset":
        return block(c.data.get("kind", "").capitalize() + ":", c.data.get("content") or c.data.get("description"))
    return escape(c.summary)


class ClassifyDialog(QDialog):
    def __init__(self, parent, ctx, source: dict):
        super().__init__(parent)
        self.ctx, self.source = ctx, source
        self.setWindowTitle(f"AI step - {source['title']}")
        self.resize(1100, 720)
        self.parts = batch.plan_parts(ctx.db, source["source_id"])
        done = classify.done_parts(ctx.db, source["source_id"])
        self.applied = 0
        self.plan: classify.Plan | None = None
        self.pdf: Path | None = None
        self._own_clip = ""
        self.waiting = False        # v0.15.0: watching the clipboard for the AI's answer
        lay = QVBoxLayout(self)
        # v0.15.0: one line that always says what to do next
        self.next = QLabel("")
        self.next.setWordWrap(True)
        self.next.setStyleSheet("QLabel{background:#fff4d6; color:#5c4100; border:1px solid #f0d58a; "
                                "border-radius:8px; padding:8px 12px; font-size:14px;}")
        lay.addWidget(self.next)
        lay.addWidget(label("The AI takes the questions out and classifies them, part by part. Nothing changes until "
                            "you press Apply; corrections are kept as new versions and nothing is deleted.", "Muted"))
        self.verify_btn = button("Verify now", "Primary", self._verify)
        self.verify_btn.setVisible(False)
        body = QHBoxLayout()
        self.list = QListWidget()
        self.list.setMaximumWidth(260)
        for n, (a, b) in enumerate(self.parts, start=1):
            it = QListWidgetItem(("Done - " if (a, b) in done else "") + f"Part {n}: pages {a}-{b}")
            it.setData(Qt.UserRole, (a, b) in done)
            self.list.addItem(it)
        self.list.currentRowChanged.connect(self._select)
        body.addWidget(self.list)
        right = QVBoxLayout()
        self.provider = QComboBox()
        for key, pv in PROVIDERS.items():
            self.provider.addItem(pv["name"], key)
        prov = (ctx.settings.get("providers") or {}).get(source.get("subject_code") or "", "chatgpt")
        self.provider.setCurrentIndex(max(0, self.provider.findData(prov)))
        self.attach = QCheckBox("Attach the original pages as a PDF (needed for diagrams, tables and scans)")
        self.attach.setChecked(True)
        right.addLayout(hrow(QLabel("AI:"), self.provider, self.attach, None))
        self.copy_btn = button("Copy prompt && open AI", "Primary", self._copy)
        self.pdf_btn = button("Show pages PDF", None, self._show_pdf)
        self.pdf_btn.setEnabled(False)
        self.find_btn = button("Find missing files...", None, self._find_missing,
                               "Choose a folder with your PDFs; the missing original is put back on this card")
        self.find_btn.setVisible(False)
        # lambda: a button passes its checked state (False), which must never be taken for the pasted text
        self.paste_btn = button("Paste AI answer", "Primary", lambda: self._paste())
        right.addLayout(hrow(self.copy_btn, self.pdf_btn, self.find_btn, None, self.paste_btn))
        self.result = label("")
        right.addWidget(self.result)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Proposed change", "Reason"])
        self.tree.setColumnWidth(0, 560)
        right.addWidget(self.tree, 1)
        self.apply_btn = button("Apply ticked changes", "Primary", self._apply)
        self.apply_btn.setEnabled(False)
        right.addLayout(hrow(None, self.apply_btn))
        body.addLayout(right, 1)
        lay.addLayout(body, 1)
        lay.addLayout(hrow(None, self.verify_btn, button("Close", None, self.accept)))
        QGuiApplication.clipboard().dataChanged.connect(self._clip_changed)
        if self.parts:
            first = next((i for i in range(self.list.count()) if not self.list.item(i).data(Qt.UserRole)), 0)
            self.list.setCurrentRow(first)
        else:
            self.result.setText("This document has no extracted text to classify.")
            self._set_next("This document has no text the AI could read (for example a scan that has not been read "
                           "yet). Library > Knowledge > Prepare now reads scanned pages.")
            for b in (self.copy_btn, self.paste_btn):
                b.setEnabled(False)

    # ------------------------------------------------------------------
    def part(self) -> tuple[int, int] | None:
        row = self.list.currentRow()
        return self.parts[row] if 0 <= row < len(self.parts) else None

    def _set_next(self, text: str):
        self.next.setText("<b>Next:</b> " + text)

    def _select(self, row: int):
        self.plan = None
        self.tree.clear()
        self.apply_btn.setEnabled(False)
        self.pdf = None
        self.pdf_btn.setEnabled(False)
        self.waiting = False
        done = bool(self.list.item(row).data(Qt.UserRole)) if row >= 0 else False
        self.result.setText("Already done. You can run it again: unchanged items are simply kept." if done else "")
        self._set_next(f"press <b>Copy prompt &amp; open AI</b> for part {row + 1} of {len(self.parts)}.")

    def _clip_changed(self):
        """v0.15.0: the AI's answer was copied - pick it up by itself."""
        if not self.waiting:
            return
        text = QGuiApplication.clipboard().text() or ""
        if text and text != self._own_clip and "{" in text and any(
                k in text for k in ('"existing"', '"new_items"', '"document"', "existing", "new_items")):
            self._paste(text)

    def _verify(self):
        page = self.parent()
        self.accept()
        if page is not None and hasattr(page, "open_verify"):
            page.open_verify(self.source)

    def _codes(self):
        return [(o["lo_code"], o["lo_text"]) for o in curriculum.objectives(self.ctx.db, self.source.get("subject_code"))]

    def _copy(self):
        p = self.part()
        if not p:
            return
        n = self.list.currentRow() + 1
        why = ""
        try:
            text = classify.prompt(self.ctx.db, self.source["source_id"], p[0], p[1], self._codes(),
                                   f"part {n} of {len(self.parts)}, pages {p[0]}-{p[1]}")
            if self.attach.isChecked():
                bp = batch.Part(self.source["source_id"], self.source["source_key"], self.source["title"],
                                self.source.get("subject_code"), p[0], p[1], n, len(self.parts),
                                self._stored_path())
                self.pdf, why = batch.part_pdf_why(self.ctx.paths, bp, self.ctx.db, self.ctx.settings)
        except Exception as exc:  # noqa: BLE001
            show_error(self, "The prompt could not be prepared.", exc)
            return
        if self.pdf:
            text += (f"\n\nATTACHED: \"{self.pdf.name}\" holds the original pages {p[0]}-{p[1]}. Use it for diagrams, "
                     "tables, equations and anything the text above is missing.")
        self._own_clip = text
        copy_to_clipboard(text)
        QDesktopServices.openUrl(QUrl(PROVIDERS[self.provider.currentData()]["url"]))
        self.pdf_btn.setEnabled(bool(self.pdf))
        self.find_btn.setVisible(bool(why) and "not on this computer" in why)
        self.result.setText("Prompt copied." + (
            f" <span style='color:#b42318'><b>No pages file:</b> {why}. The AI works from the text alone - diagrams, "
            "tables and stacked fractions may be missed."
            + (" Press <b>Find missing files</b> and choose the folder with your PDFs." if "not on this computer" in why
               else " Give this document its PDF with More actions &gt; New revision.") + "</span>" if why else ""))
        self.waiting = True
        self._set_next("in the AI chat, start a <b>new chat</b> and press <b>Ctrl+V</b>"
                       + (", then drag in the pages file (<i>Show pages PDF</i> opens its folder)" if self.pdf else "")
                       + ". When the AI has answered, <b>copy its whole answer</b> - it appears here by itself.")

    def _find_missing(self):
        from app.ui import folder_import_ui
        if folder_import_ui.run(self, self.ctx, restore_only=True):
            self.find_btn.setVisible(False)
            self.result.setText("Missing files put back. Press <b>Copy prompt &amp; open AI</b> again - the pages "
                                "PDF is attached now.")
            self._set_next("press <b>Copy prompt &amp; open AI</b> again.")

    def _stored_path(self) -> str | None:
        r = self.ctx.db.repo.execute("SELECT stored_path FROM source_revisions WHERE source_id=? AND is_current=1",
                                     (self.source["source_id"],)).fetchone()
        return r[0] if r else None

    def _show_pdf(self):
        if self.pdf and self.pdf.exists():
            import subprocess
            import sys
            if sys.platform == "win32":
                subprocess.Popen(f'explorer /select,"{self.pdf}"')  # noqa: S602,S607
            else:
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.pdf.parent)))

    def _paste(self, text: str | None = None):
        p = self.part()
        if not p:
            return
        text = text if isinstance(text, str) else (QGuiApplication.clipboard().text() or "")
        if not text.strip() or text == self._own_clip:
            self.result.setText("<span style='color:#b42318'>Copy the AI's whole answer first (the clipboard holds "
                                + ("the prompt" if text.strip() else "nothing") + ").</span>")
            self.waiting = True
            return
        codes = {o["lo_code"] for o in curriculum.objectives(self.ctx.db)}
        try:
            self.plan = classify.plan(self.ctx.db, self.source["source_id"], p, text, codes)
        except repository.RepositoryError as exc:
            self.result.setText(f"<span style='color:#b42318'><b>Not usable:</b> {exc}</span>")
            self.waiting = True
            self._set_next("ask the AI <i>\"Please send the complete result again as one JSON object in a code "
                           "block\"</i>, then copy its answer - it is picked up by itself.")
            return
        self.waiting = False
        self._show_plan()
        lost = [p for p in self.plan.problems if p.startswith("New item")]
        kept = len([c for c in self.plan.changes if c.kind == "new"])
        if len(lost) >= 3 and len(lost) > kept:
            # v0.15.1: most of the AI's new items are unusable - applying would mark this part done without them
            self.waiting = True
            self.next.setStyleSheet(self.next.styleSheet().replace("#fff4d6", "#fde7e7").replace("#f0d58a", "#f2b8b5"))
            self._set_next(f"<b>don't apply yet</b> - {len(lost)} of the AI's new items could not be used (see "
                           "<i>Left out</i>). In the AI chat, ask: <i>\"Please send the complete result again as one "
                           "JSON object, using exactly the field names from OUTPUT SHAPE (item_type, body_text, "
                           "question_label ...)\"</i>, then copy its answer - it is picked up by itself.")
            return
        self.next.setStyleSheet(self.next.styleSheet().replace("#fde7e7", "#fff4d6").replace("#f2b8b5", "#f0d58a"))
        self._set_next("check the changes (hover over a row to see the wording), untick anything you disagree "
                       "with, then press <b>Apply ticked changes</b>.")

    def _show_plan(self):
        pl = self.plan
        self.tree.clear()
        groups = {}
        for c in pl.changes:
            g = groups.get(c.kind)
            if g is None:
                g = groups[c.kind] = QTreeWidgetItem([KIND_NAMES[c.kind], ""])
                g.setFlags(g.flags() | Qt.ItemIsAutoTristate | Qt.ItemIsUserCheckable)
                self.tree.addTopLevelItem(g)
            it = QTreeWidgetItem([c.summary, c.reason])
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(0, Qt.Checked if c.selected else Qt.Unchecked)
            it.setData(0, Qt.UserRole, id(c))
            it.setToolTip(0, change_tooltip(c))
            it.setToolTip(1, f"<p style='white-space:pre-wrap'>{escape(c.reason)}</p>")
            g.addChild(it)
        for g in groups.values():
            g.setText(0, f"{g.text(0)} ({g.childCount()})")
            g.setExpanded(g.childCount() <= 25)
        if pl.problems:
            g = QTreeWidgetItem([f"Left out ({len(pl.problems)})", ""])
            self.tree.addTopLevelItem(g)
            for msg in pl.problems:
                g.addChild(QTreeWidgetItem([msg, ""]))
        self.result.setText(f"<b>{len(pl.changes)}</b> proposed change(s), {pl.kept} item(s) confirmed as they are. "
                            "Hover over a row to see the wording. Untick anything you disagree with, then press "
                            "<b>Apply ticked changes</b>. (Setting items aside starts unticked.)"
                            if pl.changes else f"No changes needed: {pl.kept} item(s) confirmed as they are.")
        self.apply_btn.setEnabled(True)

    def _ticked(self):
        by_id = {id(c): c for c in self.plan.changes}
        for i in range(self.tree.topLevelItemCount()):
            g = self.tree.topLevelItem(i)
            for j in range(g.childCount()):
                it = g.child(j)
                c = by_id.get(it.data(0, Qt.UserRole))
                if c is not None:
                    c.selected = it.checkState(0) == Qt.Checked

    def _apply(self):
        if not self.plan:
            return
        self._ticked()
        try:
            res = classify.apply(self.ctx.db, self.plan, self.ctx.settings.get("display_name") or "",
                                 auto=bool(self.ctx.settings.get("auto_accept", True)))
        except Exception as exc:  # noqa: BLE001
            show_error(self, "The changes could not be applied. Nothing was changed.", exc)
            return
        self.applied += 1
        parts = [f"{n} {name}" for name, n in (("document change", res["document"]), ("correction", res["revise"]),
                                                ("set aside", res["retire"]), ("new item", res["new"]),
                                                ("objective link", res["mapping"]), ("diagram/table/equation", res["asset"]),
                                                ("question-to-mark-scheme link", res["links"])) if n]
        if res.get("auto_items") or res.get("auto_mappings"):
            parts.append(f"{res['auto_items'] + res['auto_mappings']} accepted automatically (high/medium confidence)")
        if res.get("needs_you"):
            parts.append(f"{res['needs_you']} low-confidence one(s) wait for you in Verify")
        item = self.list.currentItem()
        item.setData(Qt.UserRole, True)
        if not item.text().startswith("Done - "):
            item.setText("Done - " + item.text())
        self.plan = None
        self.tree.clear()
        self.apply_btn.setEnabled(False)
        QGuiApplication.clipboard().clear()
        self.ctx.notify("repository")
        nxt = next((i for i in range(self.list.count()) if not self.list.item(i).data(Qt.UserRole)), None)
        msg = "<b>Applied:</b> " + (", ".join(parts) if parts else "nothing to change") + "."
        if nxt is None:
            self.result.setText(msg + "<br><br><b>Every part of this document has had its AI step.</b>")
            self._set_next("press <b>Verify now</b> to check what the AI proposed - or Close and verify later "
                           "(the document's Verify button).")
            self.verify_btn.setVisible(True)
            return
        self.list.setCurrentRow(nxt)
        self.result.setText(msg)

    def done(self, r):
        self.waiting = False
        try:
            QGuiApplication.clipboard().dataChanged.disconnect(self._clip_changed)
        except (RuntimeError, TypeError):
            pass
        super().done(r)
        if self.applied:
            from app.ui.content_ui import auto_publish
            auto_publish(self.parent(), self.ctx, f"Classified with AI: {self.source['title']}")
