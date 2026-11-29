"""Check the library against the Drive master folder (v0.12.0, decisions of 29 Nov 2026).

Read-only: nothing in the database, on this computer or in Drive is changed, moved or deleted. Every source
and every question / mark scheme stays exactly where it is; the check only reports how each original file
stands next to the master folder's sources/ copy, so nothing is lost before Drive becomes the master (0.13).

Three parts, like publishing: plan() reads the database (main thread), scan() touches only files (a
background thread - Drive for desktop may have to download files to measure or hash them), and
write_report() saves the result as a CSV file in the exports folder.
"""
from __future__ import annotations

import csv
import hashlib
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from app.db.connection import Database

# status -> (short label, what it means for the user). Nothing here is ever deleted.
STATUS = {
    "matched": ("In Drive", "The original in Drive is the same file."),
    "differs": ("Different in Drive", "Drive holds a different file under the same name. Nothing was changed; "
                                       "check which one is right before anything replaces the other."),
    "only_here": ("Not in Drive yet", "The original is only on this computer. Publishing copies it to Drive."),
    "only_drive": ("Only in Drive", "The original is in Drive but not on this computer. Get content copies it back."),
    "missing": ("Original missing", "The original file is neither here nor in Drive. Its questions and mark "
                                    "schemes are kept; add the file again as a new revision when you find it."),
    "not_kept": ("Original not kept", "The original was not kept when it was imported. Its questions and mark "
                                      "schemes are kept."),
    "no_file": ("No file", "Entered by hand; there is no original file."),
    "unknown_in_drive": ("In Drive, not in library", "A file in Drive's sources/ folder that the library does "
                                                      "not know. It will be offered for import when Drive becomes "
                                                      "the master (0.13)."),
}
PROBLEMS = ("differs", "only_here", "only_drive", "missing")


@dataclass
class Row:
    source_key: str
    title: str
    subject: str | None
    revision_no: int | None
    stored_path: str | None
    file_hash: str | None
    size: int | None
    retained: bool
    questions: int = 0
    mark_schemes: int = 0
    other_items: int = 0
    status: str = ""
    note: str = ""


@dataclass
class Check:
    data_root: Path
    folder: Path
    deep: bool
    rows: list[Row] = field(default_factory=list)
    extra: list[str] = field(default_factory=list)      # files in Drive that no revision names

    def counts(self) -> dict[str, int]:
        out = {k: 0 for k in STATUS}
        for r in self.rows:
            out[r.status] += 1
        out["unknown_in_drive"] = len(self.extra)
        return out

    def items_total(self) -> dict[str, int]:
        return {"questions": sum(r.questions for r in self.rows),
                "mark_schemes": sum(r.mark_schemes for r in self.rows),
                "other": sum(r.other_items for r in self.rows)}


def _norm(p: str) -> str:
    return p.replace("\\", "/")


def plan(db: Database, data_root: Path, folder: str | Path, deep: bool = False) -> Check:
    """Main thread: every source and file revision (all of them - archived and deactivated ones too)."""
    if not folder:
        raise ValueError("Choose the shared master folder first (Settings > Shared content).")
    chk = Check(Path(data_root), Path(folder), deep)
    counts = {}
    for r in db.repo.execute(
            "SELECT source_id, item_type, COUNT(DISTINCT item_key) AS n FROM content_items "
            "WHERE item_type != 'passage' GROUP BY source_id, item_type"):
        counts.setdefault(r["source_id"], {})[r["item_type"]] = r["n"]
    for r in db.repo.execute(
            "SELECT s.source_id, s.source_key, s.title, s.subject_code, v.revision_no, v.stored_path, v.file_hash, "
            "v.file_size, v.original_retained FROM sources s LEFT JOIN source_revisions v ON v.source_id = s.source_id "
            "ORDER BY s.title COLLATE NOCASE, v.revision_no"):
        c = counts.get(r["source_id"], {})
        chk.rows.append(Row(r["source_key"], r["title"], r["subject_code"], r["revision_no"],
                            _norm(r["stored_path"]) if r["stored_path"] else None, r["file_hash"], r["file_size"],
                            bool(r["original_retained"]), c.get("question", 0), c.get("mark_scheme", 0),
                            sum(n for t, n in c.items() if t not in ("question", "mark_scheme"))))
    return chk


def _sha256(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


def scan(chk: Check, progress=None) -> Check:
    """Background: compare files. Reads only; never writes, moves or deletes anything."""
    known: set[str] = set()
    n = len(chk.rows)
    for i, r in enumerate(chk.rows, start=1):
        if progress and (i == 1 or i % 5 == 0 or i == n):
            progress(f"Checking file {i} of {n}")
        if r.revision_no is None:
            r.status = "no_file"
            continue
        if not r.stored_path:
            r.status = "not_kept"
            continue
        known.add(r.stored_path.lower())
        local = chk.data_root / Path(r.stored_path)
        remote = chk.folder / Path(r.stored_path)
        here, there = local.is_file(), remote.is_file()
        if here and there:
            same = remote.stat().st_size == local.stat().st_size
            if same and chk.deep and r.file_hash:
                same = _sha256(remote) == r.file_hash
            r.status = "matched" if same else "differs"
            if same and chk.deep:
                r.note = "identical (checked byte for byte)"
        elif here:
            r.status = "only_here"
        elif there:
            r.status = "only_drive"
            if chk.deep and r.file_hash and _sha256(remote) != r.file_hash:
                r.status, r.note = "differs", "the Drive copy is not the file that was imported"
        else:
            r.status = "missing"
    src = chk.folder / "sources"
    if src.is_dir():
        for p in sorted(src.rglob("*")):
            if p.is_file() and not p.name.endswith(".partial"):
                rel = _norm(str(p.relative_to(chk.folder)))
                if rel.lower() not in known:
                    chk.extra.append(rel)
    return chk


def write_report(chk: Check, exports: Path) -> Path:
    exports.mkdir(parents=True, exist_ok=True)
    path = exports / f"library-check-{datetime.now():%Y%m%d-%H%M%S}.csv"
    with open(path, "w", newline="", encoding="utf-8-sig") as f:      # utf-8-sig: Excel opens it correctly
        w = csv.writer(f)
        w.writerow(["Status", "Title", "Source key", "Subject", "File revision", "File", "Questions",
                    "Mark schemes", "Other items", "What it means", "Note"])
        for r in sorted(chk.rows, key=lambda r: (r.status not in PROBLEMS, r.title.lower())):
            w.writerow([STATUS[r.status][0], r.title, r.source_key, r.subject or "", r.revision_no or "",
                        r.stored_path or "", r.questions, r.mark_schemes, r.other_items, STATUS[r.status][1], r.note])
        for rel in chk.extra:
            w.writerow([STATUS["unknown_in_drive"][0], Path(rel).name, "", "", "", rel, "", "", "",
                        STATUS["unknown_in_drive"][1], ""])
    return path


def summary_text(chk: Check) -> str:
    c, t = chk.counts(), chk.items_total()
    lines = [f"{len({r.source_key for r in chk.rows})} source(s), {t['questions']} question(s) and "
             f"{t['mark_schemes']} mark scheme(s) checked. Nothing was changed."]
    for k in ("matched", "differs", "only_here", "only_drive", "missing", "not_kept", "no_file", "unknown_in_drive"):
        if c[k]:
            lines.append(f"{STATUS[k][0]}: {c[k]}")
    return "\n".join(lines)
