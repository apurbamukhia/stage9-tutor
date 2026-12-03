"""v0.16.1: Kagay Jr Studio's start screen - one tile per subject with the state of its content, then one card
per syllabus point showing which textbook, workbook / worksheet and paper content is linked to it.

Filled from the links the AI step makes while it processes the PDFs; nothing to keep up by hand.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QGridLayout, QHBoxLayout, QLabel, QTableWidgetItem,
                               QVBoxLayout)

from app.core import coverage
from app.ui.widgets import (ChoiceCard, Page, SegmentBar, Table, button, chip, clear_layout, hrow, label,
                            show_error)

STATE = {"ready": ("Ready", "confirmed"), "thin": ("Thin", "practising"), "empty": ("Empty", "needs_review")}
FILTERS = (("All syllabus points", "all"), ("Gaps only", "gaps"), ("Ready", "ready"),
           ("Waiting to be checked", "check"))
BAR = {"ready": "#2e9e5b", "thin": "#f0b429", "empty": "#e5604d"}
BAR_HC = {"ready": "#ffffff", "thin": "#ffff00", "empty": "#ff6666"}


class OverviewPage(Page):
    def __init__(self, ctx):
        super().__init__(ctx, "Overview", "What content there is for each subject and syllabus point.")
        self.tiles: list[coverage.SubjectTile] = []
        self.subject: str | None = None
        self.nav = QHBoxLayout()
        self.body.addLayout(self.nav)
        self.area = QVBoxLayout()
        self.body.addLayout(self.area)
        self.body.addStretch(1)
        self.filter_key = "all"       # the filter drop-down is rebuilt with each drawing; its choice is kept here

    def refresh(self):
        try:
            self.tiles = coverage.overview(self.ctx.db)
        except Exception as exc:  # noqa: BLE001
            show_error(self, "The overview could not be built.", exc)
            self.tiles = []
        self._render()

    # ------------------------------------------------------------ drawing
    def _render(self):
        clear_layout(self.nav)
        clear_layout(self.area)
        tile = next((t for t in self.tiles if t.code == self.subject), None)
        if tile is None:
            self.subject = None
            self._subjects()
        else:
            self._points(tile)

    def _bar(self, t: coverage.SubjectTile) -> SegmentBar:
        col = BAR_HC if self.ctx.hc else BAR
        return SegmentBar([(t.n("ready"), col["ready"]), (t.n("thin"), col["thin"]), (t.n("empty"), col["empty"])],
                          height=10)

    def _subjects(self):
        grid = QGridLayout()
        grid.setSpacing(12)
        for i, t in enumerate(self.tiles):
            grid.addWidget(self._subject_tile(t), 0, i)
            grid.setColumnStretch(i, 1)
        self.area.addLayout(grid)
        self.area.addWidget(label("<b>Ready</b>: textbook or workbook content, and paper questions that all have their "
                                  "mark scheme. <b>Thin</b>: something is missing. <b>Empty</b>: nothing linked yet. "
                                  "Cards fill in by themselves as the AI step processes your PDFs.", "Small"))

    def _subject_tile(self, t: coverage.SubjectTile) -> ChoiceCard:
        cc = ChoiceCard()
        cc.clicked.connect(lambda *_, c=t.code: self._open(c))
        lay = QVBoxLayout(cc)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)
        lay.addLayout(hrow(label(t.name, "CardTitle"), None, label(f"<b>{t.covered_pct}%</b>", "H2", False)))
        lay.addWidget(self._bar(t))
        chips = QHBoxLayout()
        for state in ("ready", "thin", "empty"):
            word, key = STATE[state]
            chips.addWidget(chip(f"{t.n(state)} {word}", key, self.ctx.hc))
        chips.addStretch(1)
        lay.addLayout(chips)
        d = t.documents
        lay.addWidget(label(f"{t.total} syllabus points<br>"
                            f"Textbooks {d['textbook']} &middot; Workbooks/worksheets {d['workbook']} &middot; "
                            f"Papers {d['paper']}" + (f" &middot; Other {d['other']}" if d["other"] else ""), "Small"))
        if t.to_check:
            lay.addWidget(label(f"<b>{t.to_check}</b> links waiting to be checked", "Small"))
        for child in cc.findChildren(QLabel):
            child.setTextInteractionFlags(Qt.NoTextInteraction)
        return cc

    def _points(self, t: coverage.SubjectTile):
        self.nav.addWidget(button("‹ All subjects", None, self._back))
        self.nav.addWidget(label(t.name, "H2", False))
        self.nav.addStretch(1)
        filt = QComboBox()
        for text, key in FILTERS:
            filt.addItem(text, key)
        filt.setCurrentIndex(max(0, filt.findData(self.filter_key)))
        filt.currentIndexChanged.connect(lambda *_, f=filt: self._set_filter(f.currentData()))
        self.nav.addWidget(filt)
        self.area.addWidget(self._bar(t))
        want = self.filter_key
        strand = None
        shown = 0
        for p in t.points:
            if want == "gaps" and p.state == "ready":
                continue
            if want == "ready" and p.state != "ready":
                continue
            if want == "check" and not p.to_check:
                continue
            if p.strand != strand:
                strand = p.strand
                self.area.addWidget(label(strand or "Other", "H3"))
            self.area.addWidget(self._point_card(p))
            shown += 1
        if not shown:
            self.area.addWidget(label("Nothing to show for this choice.", "Muted"))

    def _point_card(self, p: coverage.PointCard) -> ChoiceCard:
        cc = ChoiceCard()
        cc.clicked.connect(lambda *_, pc=p: self._detail(pc))
        lay = QHBoxLayout(cc)
        lay.setContentsMargins(12, 8, 12, 8)
        left = QVBoxLayout()
        left.setSpacing(2)
        left.addWidget(label(f"<b>{p.lo_code}</b> &nbsp; {p.short}"))
        papers = p.paper_questions
        counts = (f"Textbook {p.count('textbook')} · Workbook {p.count('workbook')} · "
                  f"Paper questions {len(papers)}" + (f" ({p.with_mark_scheme} with mark scheme)" if papers else ""))
        left.addWidget(label(counts, "Small"))
        if p.gaps and p.state != "empty":
            left.addWidget(label("<span style='color:#e5604d'>" + " &middot; ".join(p.gaps) + "</span>", "Small"))
        lay.addLayout(left, 1)
        right = QVBoxLayout()
        right.setSpacing(3)
        word, key = STATE[p.state]
        right.addWidget(chip(word, key, self.ctx.hc), 0, Qt.AlignRight)
        if p.to_check:
            right.addWidget(label(f"{p.to_check} to check", "Small", False), 0, Qt.AlignRight)
        lay.addLayout(right)
        cc.setToolTip(p.lo_text)
        for child in cc.findChildren(QLabel):
            child.setTextInteractionFlags(Qt.NoTextInteraction)
        return cc

    # ------------------------------------------------------------ actions
    def _set_filter(self, key: str):
        self.filter_key = key or "all"
        self._render()

    def _open(self, code: str):
        self.subject = code
        self.filter_key = "all"
        self._render()

    def _back(self):
        self.subject = None
        self._render()

    def _detail(self, p: coverage.PointCard):
        PointDialog(self, p).exec()


class PointDialog(QDialog):
    """Everything linked to one syllabus point, by kind of document."""

    def __init__(self, parent, p: coverage.PointCard):
        super().__init__(parent)
        self.setWindowTitle(p.lo_code)
        self.resize(820, 520)
        v = QVBoxLayout(self)
        v.addWidget(label(f"<b>{p.lo_code}</b> &nbsp; {p.lo_text}"))
        if p.gaps:
            v.addWidget(label("<span style='color:#e5604d'>" + " &middot; ".join(p.gaps) + "</span>", "Small"))
        t = Table(["Kind", "Document", "Page", "What", "Mark scheme", "Checked"], stretch=1)
        rows = sorted(p.links, key=lambda x: (coverage.KINDS.index(x.kind), x.source_title, x.page_ref or ""))
        t.setRowCount(len(rows))
        for r, x in enumerate(rows):
            vals = [coverage.KIND_NAMES[x.kind], x.source_title, x.page_ref or "", x.label,
                    ("yes" if x.has_mark_scheme else "missing") if (x.kind == "paper" and x.item_type == "question")
                    else "", "yes" if x.checked else "AI only"]
            for c, val in enumerate(vals):
                it = QTableWidgetItem(val)
                it.setToolTip(x.item_key)
                t.setItem(r, c, it)
        v.addWidget(t, 1)
        if not rows:
            v.addWidget(label("Nothing is linked to this syllabus point yet.", "Muted"))
        v.addWidget(label("Find any of these in Library > All items by the ID shown when you hover over a row.", "Small"))
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
