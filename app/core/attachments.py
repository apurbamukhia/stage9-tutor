"""Original source pages to attach to the AI chat (v0.3.2).

Prompts carry the extracted TEXT of repository questions, so diagrams, graphs, tables
and layout are lost. This builds a small PDF with exactly the original pages those
questions (and excerpts) come from, so the student can attach it to the AI chat
alongside the prompt.

Page numbers are the PDF's own page numbers, the same numbering the app uses when
it extracts text ("--- page/section N ---"). Only PDFs whose original file was kept
can be used; other files are listed so the student can attach them whole if needed.
The pack is written to the data folder's exports\\attachments, never to the sources.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from app.config import Paths
from app.db.connection import Database

MAX_PAGES = 20
ATTACH_KINDS = ("repository question", "source excerpt")


def parse_pages(page_ref: str | None) -> list[int]:
    """'3' -> [3]; '3-4' / 'pp. 3–5' -> [3, 4, 5]; '12, 14' -> [12, 14]; 'section 2' -> []."""
    if not page_ref or "section" in str(page_ref).lower():
        return []
    out: list[int] = []
    for part in re.split(r"[,;/]| and ", str(page_ref)):
        nums = [int(n) for n in re.findall(r"\d+", part)]
        if not nums:
            continue
        if len(nums) >= 2 and re.search(r"[-–—]|to", part) and 0 <= nums[1] - nums[0] <= 10:
            out.extend(range(nums[0], nums[1] + 1))
        else:
            out.append(nums[0])
    seen: set[int] = set()
    return [p for p in out if p > 0 and not (p in seen or seen.add(p))]


@dataclass
class Pack:
    path: Path | None = None
    page_count: int = 0
    entries: list[dict] = field(default_factory=list)    # {"title", "file", "pages": [..]}
    notes: list[str] = field(default_factory=list)

    @property
    def summary(self) -> str:
        return "; ".join(f"{e['title']} p. {', '.join(map(str, e['pages']))}" for e in self.entries)


def _locate(db: Database, item_key: str) -> dict | None:
    r = db.repo.execute(
        "SELECT i.item_key, i.item_type, i.page_ref, i.source_id, s.title, "
        "COALESCE(ri.stored_path, rc.stored_path) AS stored_path, "
        "COALESCE(ri.original_filename, rc.original_filename) AS original_filename "
        "FROM content_items i LEFT JOIN sources s ON s.source_id=i.source_id "
        "LEFT JOIN source_revisions ri ON ri.revision_id=i.revision_id "
        "LEFT JOIN source_revisions rc ON rc.source_id=i.source_id AND rc.is_current=1 "
        "WHERE i.item_key=? AND i.is_current=1 ORDER BY i.item_id DESC LIMIT 1", (item_key,)).fetchone()
    return dict(r) if r else None


def locate_original(paths: Paths, stored_path: str | None, file_hash: str | None = None, db: Database | None = None,
                    settings=None) -> Path | None:
    """v0.15.3: find an original file - on this computer, else in the shared Drive folder, else any identical copy
    (same bytes) of another document in the library."""
    rels = [stored_path] if stored_path else []
    if db is not None and file_hash:
        rels += [r[0] for r in db.repo.execute("SELECT stored_path FROM source_revisions WHERE file_hash=? AND "
                                               "stored_path IS NOT NULL", (file_hash,)) if r[0] not in rels]
    folder = None
    if settings is not None:
        try:
            from app.core import content
            folder = content.config(settings).get("folder") or None
        except Exception:  # noqa: BLE001
            folder = None
    for rel in rels:
        for base in [paths.root] + ([Path(folder)] if folder else []):
            f = base / Path(str(rel).replace("\\", "/"))
            if f.exists():
                return f
    return None


def write_pdf(writer, out: Path) -> Path:
    """v0.15.2: write the PDF, also when an earlier copy is still open in a PDF viewer. Windows locks an open
    file, so overwriting it fails ("Permission denied"); then the next free name is used (name-2.pdf, ...)."""
    candidates = [out] + [out.with_name(f"{out.stem}-{n}{out.suffix}") for n in range(2, 30)]
    last: Exception | None = None
    for target in candidates:
        tmp = target.with_name(target.name + ".tmp")
        try:
            with open(tmp, "wb") as fh:
                writer.write(fh)
            tmp.replace(target)
            return target
        except OSError as exc:            # PermissionError (file open elsewhere), IsADirectoryError, ...
            last = exc
            try:
                tmp.unlink()
            except OSError:
                pass
    raise OSError(f"The pages file could not be written: {last}. Close any window showing an earlier pages file "
                  "and try again.")


def plan_pages(db: Database, paths: Paths, item_keys: list[str]) -> tuple[list[dict], list[str]]:
    """Which pages of which files cover these items. Returns (groups, notes)."""
    groups: dict[str, dict] = {}
    notes: list[str] = []
    other_files: set[str] = set()
    for key in item_keys:
        it = _locate(db, key)
        if not it:
            continue
        pages = parse_pages(it.get("page_ref"))
        stored = it.get("stored_path")
        if not stored:
            continue
        f = paths.root / stored
        if f.suffix.lower() != ".pdf":
            other_files.add(f"{it['title'] or it['original_filename']} ({f.suffix.lstrip('.').upper()})")
            continue
        if not pages or not f.exists():
            continue
        g = groups.setdefault(str(f), {"title": it["title"] or it["original_filename"] or f.name, "file": f, "pages": []})
        for p in pages:
            if p not in g["pages"]:
                g["pages"].append(p)
    for g in groups.values():
        g["pages"].sort()
    if other_files:
        notes.append("Not a PDF, so pages can't be cut out - attach the whole file if a figure is needed: "
                     + ", ".join(sorted(other_files)))
    return list(groups.values()), notes


def build_pack(db: Database, paths: Paths, session_ref: str, item_keys: list[str],
               max_pages: int = MAX_PAGES) -> Pack:
    """Write <exports>/attachments/<session_ref>-pages.pdf. Returns an empty Pack if there is nothing to attach."""
    groups, notes = plan_pages(db, paths, item_keys)
    pack = Pack(notes=notes)
    if not groups:
        return pack
    from pypdf import PdfReader, PdfWriter
    writer = PdfWriter()
    total = 0
    for g in groups:
        try:
            reader = PdfReader(str(g["file"]))
        except Exception as exc:  # noqa: BLE001 - a damaged source must not stop the session
            pack.notes.append(f"{g['title']}: the original PDF could not be read ({type(exc).__name__}).")
            continue
        used: list[int] = []
        first_index = None
        for p in g["pages"]:
            if total >= max_pages:
                pack.notes.append(f"Limited to {max_pages} pages; some pages were left out.")
                break
            if 1 <= p <= len(reader.pages):
                writer.add_page(reader.pages[p - 1])
                if first_index is None:
                    first_index = total
                total += 1
                used.append(p)
        missing = [p for p in g["pages"] if p not in used and p > len(reader.pages)]
        if missing:
            pack.notes.append(f"{g['title']}: page(s) {', '.join(map(str, missing))} are beyond the end of the file.")
        if used:
            writer.add_outline_item(f"{g['title']} - p. {', '.join(map(str, used))}", first_index)
            pack.entries.append({"title": g["title"], "file": g["file"], "pages": used})
        if total >= max_pages:
            break
    if not total:
        return pack
    out_dir = paths.exports / "attachments"
    out_dir.mkdir(parents=True, exist_ok=True)
    _tidy(out_dir)
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", session_ref or "session")
    out = out_dir / f"{safe}-pages.pdf"
    writer.add_metadata({"/Title": f"Stage 9 Tutor - original pages for {session_ref}"})
    out = write_pdf(writer, out)
    pack.path, pack.page_count = out, total
    return pack


def _tidy(folder: Path, days: int = 60) -> None:
    """Attachment PDFs are copies cut from the sources; remove ones older than `days`."""
    import time
    cutoff = time.time() - days * 86400
    for f in folder.glob("*-pages.pdf"):
        try:
            if f.stat().st_mtime < cutoff:
                f.unlink()
        except OSError:
            pass


def prompt_lines(pack: Pack) -> list[str]:
    n = pack.page_count
    return [f"The student will attach a PDF named \"{pack.path.name}\" with the original pages the questions above come "
            f"from ({n} page{'s' if n != 1 else ''}): {pack.summary}.",
            "Use it for diagrams, graphs, tables and layout - the question text above was extracted automatically and "
            "may be missing figures. If no file arrives, ask the student to describe any figure you need.",
            "Do not show the student mark schemes or answers from these pages before they have answered."]
