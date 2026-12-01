"""Library > Repository > Empty cards (v0.15.3, Studio): remove cards with no text and no work done, or have
Windows read the scanned ones. Nothing processed is ever listed; removing makes one backup first."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QTreeWidget, QTreeWidgetItem, QVBoxLayout

from app.core import cleanup
from app.ui.widgets import ask, button, hrow, info, label, show_error

TITLES = {"no_file": "Nothing usable - remove", "scan": "Scanned PDFs - can still be read",
          "read": "Scans already read - ready for their AI step"}


class EmptyCardsDialog(QDialog):
    def __init__(self, page, ctx):
        super().__init__(page)
        self.page, self.ctx = page, ctx
        self.setWindowTitle("Empty cards")
        self.resize(900, 560)
        lay = QVBoxLayout(self)
        lay.addWidget(label("Cards with no text and no work done. Only those with nothing usable are ticked. Scanned "
                            "PDFs are real documents: Windows can read them, then they get their AI step like any "
                            "other. Removing makes a backup first and keeps each file in the preserved folder.", "Muted"))
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Card", "Why"])
        self.tree.setColumnWidth(0, 380)
        lay.addWidget(self.tree, 1)
        self.note = label("", "Small")
        lay.addWidget(self.note)
        self.read_btn = button("Read scans now", None, self._read,
                               "Windows reads the scanned pages in the background (Library > Knowledge)")
        self.remove_btn = button("Remove ticked", "Danger", self._remove)
        self.find_btn = button("Find missing files...", None, self._find,
                               "Choose a folder with your PDFs; files that belong to these cards are put back")
        lay.addLayout(hrow(self.read_btn, self.find_btn, None, self.remove_btn, button("Close", None, self.accept)))
        self.refresh()

    def refresh(self):
        self.tree.clear()
        self.docs = cleanup.empty_documents(self.ctx.db, self.ctx.paths, self.ctx.settings)
        groups = {}
        for d in self.docs:
            g = groups.get(d["kind"])
            if g is None:
                g = groups[d["kind"]] = QTreeWidgetItem([TITLES[d["kind"]], ""])
                g.setFlags(g.flags() | Qt.ItemIsAutoTristate | Qt.ItemIsUserCheckable)
                self.tree.addTopLevelItem(g)
            it = QTreeWidgetItem([d["title"], d["why"]])
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(0, Qt.Checked if d["kind"] == "no_file" else Qt.Unchecked)
            it.setData(0, Qt.UserRole, d["source_id"])
            it.setToolTip(0, f"{d['title']}\n{d['original_filename'] or 'no file'}")
            it.setToolTip(1, d["why"])
            g.addChild(it)
        for g in groups.values():
            g.setText(0, f"{g.text(0)} ({g.childCount()})")
            g.setExpanded(True)
        scans = sum(1 for d in self.docs if d["kind"] == "scan")
        self.read_btn.setEnabled(bool(scans))
        self.note.setText(f"{len(self.docs)} empty card(s)." if self.docs else "No empty cards.")

    def ticked(self) -> list[int]:
        out = []
        for i in range(self.tree.topLevelItemCount()):
            g = self.tree.topLevelItem(i)
            for j in range(g.childCount()):
                if g.child(j).checkState(0) == Qt.Checked:
                    out.append(g.child(j).data(0, Qt.UserRole))
        return out

    def _remove(self):
        ids = self.ticked()
        if not ids or not ask(self, "Remove empty cards", f"Remove {len(ids)} card(s)? A backup is made first and "
                                                          "each file is kept in the preserved folder.", "Remove"):
            return
        from app.core import backup
        try:
            bfile = backup.create_backup(self.ctx.db, self.ctx.paths, self.ctx.settings, "pre-delete")
            n = cleanup.remove(self.ctx.db, self.ctx.paths, ids, str(bfile), self.ctx.settings.get("display_name") or "")
        except Exception as exc:  # noqa: BLE001
            show_error(self, "Nothing was removed.", exc)
            return
        info(self, "Removed", f"{n} empty card(s) removed (backup: {bfile.name}).")
        self.ctx.notify("repository")
        self.refresh()

    def _find(self):
        from app.ui import folder_import_ui
        folder_import_ui.run(self, self.ctx, restore_only=True)
        self.refresh()

    def _read(self):
        runner = getattr(self.ctx, "knowledge", None)
        if runner is None:
            info(self, "Read scans", "Open Library > Knowledge and press Prepare now.")
            return
        ok, why = runner.allowed()
        if not ok:
            info(self, "Read scans", why)
            return
        runner.start(manual=True)
        info(self, "Read scans", "Windows is reading the scanned pages in the background - see Library > Knowledge "
                                 "for progress. When it is done, those cards move to \"ready for their AI step\".")
