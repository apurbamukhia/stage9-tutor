"""Library > Duplicates (v0.15.0, Studio only): compare suspected duplicate documents and decide.

Each pair shows both documents with an Open button, why they look alike, and whether each one has processed
work. "Same document" deletes the copy without processed work (backup first, original kept in preserved\\,
reason in the change log); a processed document is never deleted here - if both are processed, both stay.
"Not the same" is remembered, and either document can be renamed right there."""
from __future__ import annotations

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFrame, QInputDialog, QLabel, QListWidget, QListWidgetItem, QVBoxLayout

from app.config import SUBJECT_NAMES
from app.core import duplicates, repository
from app.ui.widgets import AppContext, Page, ask, button, hrow, info, label, show_error, warn

REASONS = {"identical file": "Identical file", "same text": "Same text", "same name": "Same name"}


def open_original(paths, doc, db=None, settings=None) -> bool:
    f = duplicates.original(paths, doc, db, settings)
    if not f:
        return False
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(f)))
    return True


class PairCard(QFrame):
    def __init__(self, page, pair: duplicates.Pair):
        super().__init__()
        self.page, self.pair = page, pair
        self.setObjectName("SourceCard")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        why = ", ".join(REASONS[r] for r in pair.reasons)
        if pair.similarity:
            why += f" ({pair.similarity:.0%} of the text in common)"
        lay.addWidget(label(f"<b>{why}</b>", "Small"))
        for doc in (pair.a, pair.b):
            state = (f"processed - {doc.items} question(s)/mark scheme(s)" if doc.items else
                     "AI step done" if doc.ai_runs else "not processed")
            status = {"retired": ", archived", "excluded": ", deactivated"}.get(doc.lifecycle, "")
            t = QLabel(f"<b>{doc.title}</b><br><span style='color:gray'>"
                       f"{SUBJECT_NAMES.get(doc.subject or '', 'no subject')}{status} · {doc.filename or 'no file'} · "
                       f"{state}</span>")
            t.setWordWrap(True)
            # *_ : a button passes its checked state (False) first - it must never replace the document
            open_btn = button("Open", None, lambda *_, d=doc: self._open(d), "Open the original to compare")
            ren = button("Rename...", None, lambda *_, d=doc: self.page.rename(d))
            lay.addLayout(hrow(t, None, open_btn, ren))
        victim = pair.to_delete()
        if victim is None:
            note = "Both have processed work, so both stay even if they are the same."
            same = button("Same document", None, lambda: None)
            same.setEnabled(False)
        else:
            note = f"If they are the same, '{victim.title}' is deleted ({'not processed' if not victim.processed else ''})" \
                   f" and '{pair.keeper().title}' stays."
            same = button("Same document - delete the unprocessed copy", "Danger", lambda: self.page.same(pair))
        lay.addWidget(label(note, "Small"))
        lay.addLayout(hrow(None, button("Not the same", None, lambda: self.page.not_same(pair)), same))

    def _open(self, doc):
        ctx = self.page.ctx
        if not open_original(ctx.paths, doc, ctx.db, ctx.settings):
            warn(self, "Open", f"The original file of '{doc.title}' is not on this computer and not in the shared "
                               "Drive folder, so it cannot be shown.")


class DuplicatesPage(Page):
    def __init__(self, ctx: AppContext):
        super().__init__(ctx, "Duplicates", "Documents that may be the same. Open both to compare, then decide. "
                                            "A document with processed work is never deleted here.", scroll=False)
        self.note = label("", "Small")
        self.body.addWidget(self.note)
        self.list = QListWidget()
        self.list.setSpacing(4)
        self.body.addWidget(self.list, 1)
        self.body.addLayout(hrow(None, button("Look again", None, self.refresh)))

    def refresh(self):
        self.list.clear()
        try:
            self.pairs = duplicates.find_pairs(self.ctx.db)
        except Exception as exc:  # noqa: BLE001
            self.note.setText(f"The list could not be made: {exc}")
            return
        self.note.setText(f"{len(self.pairs)} pair(s) to look at." if self.pairs else
                          "No suspected duplicates. (Near-identical text is found once Library > Knowledge has "
                          "prepared the documents.)")
        for p in self.pairs:
            it = QListWidgetItem()
            card = PairCard(self, p)
            it.setSizeHint(card.sizeHint())
            self.list.addItem(it)
            self.list.setItemWidget(it, card)

    def same(self, pair):
        victim, keeper = pair.to_delete(), pair.keeper()
        if not victim or not ask(self, "Same document",
                                 f"Delete '{victim.title}' and keep '{keeper.title}'?\n\nA backup is made first, the "
                                 "deleted file is kept in the preserved folder, and the reason is recorded.", "Delete"):
            return
        from app.core import backup
        try:
            bfile = backup.create_backup(self.ctx.db, self.ctx.paths, self.ctx.settings, "pre-delete")
            duplicates.resolve_same(self.ctx.db, self.ctx.paths, pair, str(bfile),
                                    self.ctx.settings.get("display_name") or "")
        except repository.RepositoryError as exc:
            warn(self, "Same document", str(exc))
            return
        except Exception as exc:  # noqa: BLE001
            show_error(self, "Nothing was deleted.", exc)
            return
        info(self, "Done", f"'{victim.title}' was removed; '{keeper.title}' stays.")
        self.ctx.notify("repository")
        self.refresh()

    def not_same(self, pair):
        duplicates.mark_not_same(self.ctx.db, pair, self.ctx.settings.get("display_name") or "")
        self.refresh()

    def rename(self, doc):
        name, ok = QInputDialog.getText(self, "Rename", "New title for this document:", text=doc.title)
        name = (name or "").strip()
        if not ok or not name or name == doc.title:
            return
        try:
            repository.rename_source(self.ctx.db, doc.source_id, name, self.ctx.settings.get("display_name") or "")
        except Exception as exc:  # noqa: BLE001
            show_error(self, "The title could not be changed.", exc)
            return
        self.ctx.notify("repository")
        self.refresh()
