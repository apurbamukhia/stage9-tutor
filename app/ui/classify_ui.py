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
        self.setWindowTitle(f"Classify with AI - {source['title']}")
        self.resize(1100, 720)
        self.parts = batch.plan_parts(ctx.db, source["source_id"])
        done = classify.done_parts(ctx.db, source["source_id"])
        self.applied = 0
        self.plan: classify.Plan | None = None
        self.pdf: Path | None = None
        self._own_clip = ""
        lay = QVBoxLayout(self)
        lay.addWidget(label("<b>1</b> Copy the prompt and open the AI; drag in the pages PDF. <b>2</b> Copy the AI's whole "
                            "answer and press <b>Paste AI answer</b>. <b>3</b> Read the proposed changes, untick anything "
                            "you disagree with, and press <b>Apply ticked changes</b>. Nothing changes before that; "
                            "corrections are kept as new versions and nothing is deleted.", "Muted"))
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
        # lambda: a button passes its checked state (False), which must never be taken for the pasted text
        self.paste_btn = button("Paste AI answer", "Primary", lambda: self._paste())
        right.addLayout(hrow(self.copy_btn, self.pdf_btn, None, self.paste_btn))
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
        lay.addLayout(hrow(None, button("Close", None, self.accept)))
        if self.parts:
            first = next((i for i in range(self.list.count()) if not self.list.item(i).data(Qt.UserRole)), 0)
            self.list.setCurrentRow(first)
        else:
            self.result.setText("This document has no extracted text to classify.")
            for b in (self.copy_btn, self.paste_btn):
                b.setEnabled(False)

    # ------------------------------------------------------------------
    def part(self) -> tuple[int, int] | None:
        row = self.list.currentRow()
        return self.parts[row] if 0 <= row < len(self.parts) else None

    def _select(self, row: int):
        self.plan = None
        self.tree.clear()
        self.apply_btn.setEnabled(False)
        self.pdf = None
        self.pdf_btn.setEnabled(False)
        done = bool(self.list.item(row).data(Qt.UserRole)) if row >= 0 else False
        self.result.setText("Already classified. You can run it again: unchanged items are simply kept." if done else "")

    def _codes(self):
        return [(o["lo_code"], o["lo_text"]) for o in curriculum.objectives(self.ctx.db, self.source.get("subject_code"))]

    def _copy(self):
        p = self.part()
        if not p:
            return
        n = self.list.currentRow() + 1
        try:
            text = classify.prompt(self.ctx.db, self.source["source_id"], p[0], p[1], self._codes(),
                                   f"part {n} of {len(self.parts)}, pages {p[0]}-{p[1]}")
            if self.attach.isChecked():
                bp = batch.Part(self.source["source_id"], self.source["source_key"], self.source["title"],
                                self.source.get("subject_code"), p[0], p[1], n, len(self.parts),
                                self._stored_path())
                self.pdf = batch.part_pdf(self.ctx.paths, bp)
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
        self.result.setText("Prompt copied - paste it into a <b>new chat</b> with Ctrl+V"
                            + (" and drag in the pages PDF (<i>Show pages PDF</i>)" if self.pdf else "")
                            + ". When the AI replies, copy its whole answer and press <b>Paste AI answer</b>.")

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
            return
        codes = {o["lo_code"] for o in curriculum.objectives(self.ctx.db)}
        try:
            self.plan = classify.plan(self.ctx.db, self.source["source_id"], p, text, codes)
        except repository.RepositoryError as exc:
            self.result.setText(f"<span style='color:#b42318'><b>Not usable:</b> {exc}</span><br>Tip: ask the AI "
                                "\"Please send the result again as one JSON object only\".")
            return
        self._show_plan()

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
            res = classify.apply(self.ctx.db, self.plan, self.ctx.settings.get("display_name") or "")
        except Exception as exc:  # noqa: BLE001
            show_error(self, "The changes could not be applied. Nothing was changed.", exc)
            return
        self.applied += 1
        parts = [f"{n} {name}" for name, n in (("document change", res["document"]), ("correction", res["revise"]),
                                                ("set aside", res["retire"]), ("new item", res["new"]),
                                                ("objective link", res["mapping"]), ("diagram/table/equation", res["asset"]),
                                                ("question-to-mark-scheme link", res["links"])) if n]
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
            self.result.setText(msg + "<br><br><b>Every part of this document is classified.</b>")
            return
        self.list.setCurrentRow(nxt)
        self.result.setText(msg + "<br><br>Next part is ready - press <b>Copy prompt &amp; open AI</b>.")

    def done(self, r):
        super().done(r)
        if self.applied:
            from app.ui.content_ui import auto_publish
            auto_publish(self.parent(), self.ctx, f"Classified with AI: {self.source['title']}")
