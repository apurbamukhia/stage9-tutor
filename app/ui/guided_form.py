"""Guided form for entering a session report without JSON (Spec s8.2, v1.2).

The form is generated from the same field specifications used by the
validator, and produces the same canonical structure, so it cannot bypass
validation or review.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QPlainTextEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget)

from app.config import REPORT_SCHEMA_VERSION
from app.core.reports import ENVELOPE, ITEM_SCHEMAS, VOCAB, WORKFLOWS


class SpecForm(QWidget):
    def __init__(self, specs: list[dict], values: dict | None = None, locked: set[str] | None = None,
                 overrides: dict | None = None):
        super().__init__()
        self.specs = specs
        self.widgets: dict[str, QWidget] = {}
        self.overrides = overrides or {}
        form = QFormLayout(self)
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignTop)
        values = values or {}
        for s in specs:
            name = s["name"]
            if name in self.overrides:
                w = self.overrides[name]
            else:
                w = self._make(s, values.get(name))
            if locked and name in locked:
                w.setEnabled(False)
            self.widgets[name] = w
            lab = s["label"] + ("" if s["required"] else " (optional)")
            if s.get("help"):
                w.setToolTip(s["help"])
            form.addRow(lab, w)

    def _make(self, s, v):
        t = s["type"]
        if t == "text":
            w = QPlainTextEdit("" if v is None else str(v))
            w.setFixedHeight(70)
            return w
        if t in ("str", "num"):
            w = QLineEdit("" if v is None else (f"{v:g}" if isinstance(v, float) else str(v)))
            if t == "num":
                w.setPlaceholderText("number")
            if s.get("help"):
                w.setPlaceholderText(s["help"])
            return w
        if t == "bool":
            w = QCheckBox()
            w.setChecked(bool(v))
            return w
        if t == "tribool":
            w = QComboBox()
            w.addItems(["Not known / not relevant", "Yes", "No"])
            w.setCurrentIndex(0 if v is None else (1 if v else 2))
            return w
        if t == "enum":
            w = QComboBox()
            opts = ([""] if not s["required"] else []) + s["enum"]
            w.addItems(opts)
            if v in opts:
                w.setCurrentText(v)
            return w
        if t == "list_str":
            w = QLineEdit(", ".join(v or []))
            w.setPlaceholderText("comma-separated")
            return w
        if t == "list_obj":
            return ListEditor(s["label"], s["of"] or [], v or [])
        if t == "obj":
            return SpecForm(s["of"], v or {})
        return QLineEdit()

    def value(self) -> dict:
        out = {}
        for s in self.specs:
            w = self.widgets[s["name"]]
            t = s["type"]
            if hasattr(w, "value") and callable(w.value) and not isinstance(w, (QLineEdit, QComboBox, QCheckBox)):
                out[s["name"]] = w.value()
                continue
            if t == "text":
                txt = w.toPlainText()
                out[s["name"]] = txt if (txt.strip() or s["required"]) else None
            elif t == "str":
                txt = w.text().strip()
                out[s["name"]] = txt if (txt or s["required"]) else None
            elif t == "num":
                txt = w.text().strip()
                if not txt:
                    out[s["name"]] = None
                else:
                    try:
                        out[s["name"]] = float(txt)
                    except ValueError:
                        out[s["name"]] = txt  # validator reports the problem
            elif t == "bool":
                out[s["name"]] = w.isChecked()
            elif t == "tribool":
                out[s["name"]] = [None, True, False][w.currentIndex()]
            elif t == "enum":
                out[s["name"]] = w.currentText() or None
            elif t == "list_str":
                out[s["name"]] = [x.strip() for x in w.text().split(",") if x.strip()]
        return out


class ListEditor(QWidget):
    def __init__(self, title: str, specs: list[dict], values: list[dict], summary_keys=("item_id", "activity_id",
                                                                                         "criterion", "term", "lo_code")):
        super().__init__()
        self.title, self.specs, self.items = title, specs, list(values)
        self.summary_keys = summary_keys
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.list = QListWidget()
        self.list.setMinimumHeight(70)
        self.list.itemDoubleClicked.connect(lambda *_: self.edit())
        lay.addWidget(self.list)
        row = QHBoxLayout()
        for text, fn in (("Add", self.add), ("Edit", self.edit), ("Remove", self.remove)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        self._render()

    def _render(self):
        self.list.clear()
        for it in self.items:
            bits = [str(it.get(k)) for k in self.summary_keys if it.get(k)]
            extra = it.get("status") or it.get("purpose") or ""
            self.list.addItem(" | ".join(bits + ([extra] if extra else [])) or "(item)")

    def add(self):
        d = SpecDialog(self, f"Add - {self.title}", self.specs, {})
        if d.exec():
            self.items.append(d.value())
            self._render()

    def edit(self):
        r = self.list.currentRow()
        if r < 0:
            return
        d = SpecDialog(self, f"Edit - {self.title}", self.specs, self.items[r])
        if d.exec():
            self.items[r] = d.value()
            self._render()

    def remove(self):
        r = self.list.currentRow()
        if r >= 0:
            self.items.pop(r)
            self._render()

    def value(self):
        return list(self.items)


class SpecDialog(QDialog):
    def __init__(self, parent, title, specs, values):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(640, 700)
        lay = QVBoxLayout(self)
        sa = QScrollArea()
        sa.setWidgetResizable(True)
        self.form = SpecForm(specs, values)
        sa.setWidget(self.form)
        lay.addWidget(sa)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def value(self):
        return self.form.value()


class GuidedReportDialog(QDialog):
    """Whole-report form, prefilled with the session's identifiers."""

    def __init__(self, parent, session: dict):
        super().__init__(parent)
        self.setWindowTitle(f"Enter session report - {session['session_ref']}")
        self.resize(820, 820)
        subject = session["subject_code"]
        lay = QVBoxLayout(self)
        note = QLabel("Enter what the AI tutor reported. Every field goes through the same checks as a pasted report. "
                      "Use the AI's marks; the app applies its own rules afterwards.")
        note.setWordWrap(True)
        lay.addWidget(note)
        specs = [s for s in ENVELOPE if s["name"] != "items"]
        specs.append(dict(name="items", type="list_obj", required=True, label="Questions / tasks",
                          help="One entry per question or task attempted", enum=None, of=ITEM_SCHEMAS[subject], when=None))
        if subject == "ENG":
            specs.append(dict(name="vocabulary", type="list_obj", required=False, label="Vocabulary", help="", enum=None,
                              of=VOCAB, when=None))
        values = {
            "workflow": WORKFLOWS[session["provider"]]["id"], "report_schema": REPORT_SCHEMA_VERSION,
            "session_ref": session["session_ref"], "subject": subject, "session_type": session["session_type"],
            "objectives_addressed": [o["lo_code"] for o in session["objectives"]],
            "activities": [{"activity_id": a["id"], "status": "skipped" if a.get("skip") else "completed", "note": None}
                           for a in session["plan"]],
            "model": "unknown",
        }
        sa = QScrollArea()
        sa.setWidgetResizable(True)
        self.form = SpecForm(specs, values, locked={"workflow", "report_schema", "session_ref", "subject", "session_type"})
        sa.setWidget(self.form)
        lay.addWidget(sa)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Check and submit")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def value(self) -> dict:
        return self.form.value()
