"""Adding many books and tests at once (v0.4.0).

1. Several files are imported in one go, with titles taken from the file names and
   subject / role guessed from them (always shown for checking before import).
2. Every source is split into parts small enough for one AI chat. A queue walks
   through the parts: copy the extraction prompt, paste the AI's JSON back, next.
   Each stored part is recorded in import_runs (extractor_version 'paste:pA-B'), so
   the queue remembers what is done - including sources processed by hand before.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from app.config import Paths, Settings
from app.core import repository
from app.db.connection import Database

PART_CHARS = 30000                 # extraction-prompt text per part (the prompt adds ~4k of instructions)
SUPPORTED = (".pdf", ".docx", ".pptx", ".xlsx", ".txt", ".md", ".csv")


# ----------------------------------------------------------------- import
def guess_meta(filename: str) -> dict:
    """Best guesses from a file name; the user checks them before importing.
    Returns title, subject_code, resource_role (from repository.ROLES), source_type (from SOURCE_TYPES), year."""
    n = filename.lower()
    subject = None
    if re.search(r"0862|math|algebra|geometr|number|statistic", n):
        subject = "MATH"
    elif re.search(r"0861|english|reading|writing|grammar|poem|poetry|novel", n):
        subject = "ENG"
    elif re.search(r"0893|science|biolog|chemist|physic|forces|cells", n):
        subject = "SCI"
    official = bool(re.search(r"cambridge|checkpoint|progression|0862|0861|0893", n))
    if re.search(r"mark[\s_-]*scheme|\bms\b|_ms[_.]|answers?\b|solutions?", n):
        role, stype = "mark_scheme", "official_mark_scheme" if official else "other"
    elif re.search(r"framework|curriculum|syllabus", n):
        role, stype = "curriculum", "official_framework"
    elif re.search(r"scheme[\s_-]*of[\s_-]*work", n):
        role, stype = "teaching_material", "scheme_of_work"
    elif re.search(r"question[\s_-]*paper|\bqp\b|_qp[_.]|paper[\s_-]*\d|exam|checkpoint|progression|\btest", n):
        role, stype = "question", "past_paper"
    elif re.search(r"worksheet|practice|revision|exercise", n):
        role, stype = "question", "worksheet"
    elif re.search(r"workbook|textbook|coursebook|student[\s_-]*book|chapter|unit", n):
        role, stype = "teaching_material", "textbook"
    else:
        role, stype = "teaching_material", "other"
    year = re.search(r"(20[0-3]\d)", n)
    title = re.sub(r"[_]+", " ", Path(filename).stem)
    title = re.sub(r"\s+", " ", title).strip()
    return {"title": title, "subject_code": subject, "resource_role": role, "source_type": stype,
            "year": int(year.group(1)) if year else None,
            "origin": "official" if official else "unknown"}     # v0.12.0: AI confirms later (0.14)


def import_many(db: Database, paths: Paths, settings: Settings, files: list[tuple[Path, dict]],
                progress=None, extractor=None) -> list[dict]:
    """Import each (path, meta). One failure never stops the others. Returns one result per file."""
    results = []
    for i, (path, meta) in enumerate(files, start=1):
        if progress:
            progress(i, len(files), path.name)
        try:
            out = repository.import_file(db, paths, settings, Path(path), meta, extractor=extractor)
            results.append({"file": path.name, "outcome": out["outcome"], "title": out.get("title") or meta["title"],
                            "detail": out["extraction"].quality if out.get("extraction") else out.get("where", ""),
                            "duplicate_of": out.get("duplicate_of")})
        except Exception as exc:  # noqa: BLE001 - reported per file
            results.append({"file": path.name, "outcome": "failed", "title": meta.get("title"), "detail": str(exc)})
    return results


# ------------------------------------------------------------------ queue
@dataclass
class Part:
    source_id: int
    source_key: str
    title: str
    subject_code: str | None
    page_from: int
    page_to: int
    number: int
    total: int
    stored_path: str | None

    @property
    def label(self) -> str:
        unit = "page" if (self.stored_path or "").lower().endswith((".pdf", ".pptx")) else "section"
        span = (f"{unit} {self.page_from}" if self.page_from == self.page_to
                else f"{unit}s {self.page_from}-{self.page_to}")
        return f"{self.title} - {span}" + (f" (part {self.number} of {self.total})" if self.total > 1 else "")

    @property
    def key(self) -> tuple[int, int]:
        return (self.page_from, self.page_to)


def plan_parts(db: Database, source_id: int, part_chars: int = PART_CHARS) -> list[tuple[int, int]]:
    """Split a source's extracted pages into consecutive ranges of about part_chars characters."""
    lengths = [len(r[0] or "") + 40 for r in db.repo.execute(
        "SELECT body_text FROM content_items WHERE source_id=? AND item_type='passage' AND is_current=1 "
        "ORDER BY item_id", (source_id,))]
    parts, start, size = [], 1, 0
    for i, n in enumerate(lengths, start=1):
        if size and size + n > part_chars:
            parts.append((start, i - 1))
            start, size = i, 0
        size += n
    if lengths:
        parts.append((start, len(lengths)))
    return parts


def _runs(db: Database, source_id: int) -> list[str]:
    return [r[0] or "" for r in db.repo.execute(
        "SELECT ir.extractor_version FROM import_runs ir JOIN source_revisions sr ON sr.revision_id=ir.revision_id "
        "WHERE sr.source_id=? AND sr.is_current=1 AND ir.kind='ai_proposals' AND ir.status IN ('complete','partial')",
        (source_id,))]


def processed_before(db: Database, source_id: int) -> bool:
    """Processed outside the queue: a whole-source paste, or extracted items already exist."""
    if any(v == "paste" for v in _runs(db, source_id)):
        return True
    return db.repo.execute("SELECT COUNT(*) FROM content_items WHERE source_id=? AND is_current=1 AND "
                           "item_type != 'passage'", (source_id,)).fetchone()[0] > 0 and not any(
        v.startswith("paste:p") for v in _runs(db, source_id))


def done_parts(db: Database, source_id: int) -> set[tuple[int, int]]:
    out = set()
    for v in _runs(db, source_id):
        m = re.fullmatch(r"paste:p(\d+)-(\d+)", v)
        if m:
            out.add((int(m.group(1)), int(m.group(2))))
    return out


def pending_parts(db: Database, include_processed: bool = False) -> list[Part]:
    """Parts still to process, in source order. Retired/excluded sources and sources without text are skipped."""
    rows = db.repo.execute(
        "SELECT s.source_id, s.source_key, s.title, s.subject_code, r.stored_path FROM sources s "
        "JOIN source_revisions r ON r.source_id=s.source_id AND r.is_current=1 "
        "WHERE s.lifecycle_status='active' ORDER BY s.source_id").fetchall()
    out: list[Part] = []
    for r in rows:
        if not include_processed and processed_before(db, r["source_id"]):
            continue
        parts = plan_parts(db, r["source_id"])
        done = done_parts(db, r["source_id"])
        for n, (a, b) in enumerate(parts, start=1):
            if (a, b) in done:
                continue
            out.append(Part(r["source_id"], r["source_key"], r["title"], r["subject_code"], a, b, n, len(parts),
                            r["stored_path"]))
    return out


def part_prompt(db: Database, part: Part, objective_codes: list[tuple[str, str]]) -> str:
    text = repository.item_extraction_prompt(db, part.source_id, objective_codes, part.page_from, part.page_to,
                                             max_chars=PART_CHARS + 5000)
    if part.total > 1:
        text = text.replace("SOURCE TEXT", f"SOURCE TEXT - {part.label}. Process only this part.", 1)
    return text


def store_part(db: Database, settings: Settings, part: Part, answer: str, valid_codes: set[str]) -> dict:
    return repository.apply_proposals(db, settings, part.source_id, answer, valid_codes, part=part.key)


def part_pdf(paths: Paths, part: Part, db=None, settings=None) -> Path | None:
    """The original pages of this part as a PDF to attach to the AI chat (PDF sources only)."""
    return part_pdf_why(paths, part, db, settings)[0]


def part_pdf_why(paths: Paths, part: Part, db=None, settings=None) -> tuple[Path | None, str]:
    """v0.15.3: the pages file, or None with the reason in plain words. Looks for the original on this computer,
    in the shared Drive folder and in identical copies."""
    from app.core.attachments import locate_original
    file_hash = None
    if db is not None:
        r = db.repo.execute("SELECT stored_path, file_hash, original_retained FROM source_revisions WHERE source_id=? "
                            "AND is_current=1", (part.source_id,)).fetchone()
        if r:
            file_hash = r["file_hash"]
            if not part.stored_path and not r["original_retained"]:
                return None, "its original file was not kept when it was imported"
    rel = part.stored_path
    if rel and Path(str(rel)).suffix.lower() != ".pdf":
        return None, f"its original is a {Path(str(rel)).suffix.lstrip('.').upper()} file - only PDF pages can be attached"
    src = locate_original(paths, rel, file_hash, db, settings)
    if src is None:
        return None, ("its original file is not on this computer, in the shared Drive folder or in an identical "
                      "copy in the library" if rel or file_hash else "it has no original file")
    if src.suffix.lower() != ".pdf":
        return None, "its original is not a PDF - only PDF pages can be attached"
    from pypdf import PdfReader, PdfWriter
    try:
        reader = PdfReader(str(src))
        writer = PdfWriter()
        for p in range(part.page_from, min(part.page_to, len(reader.pages)) + 1):
            writer.add_page(reader.pages[p - 1])
    except Exception as exc:  # noqa: BLE001
        return None, f"the original PDF could not be read ({exc})"
    if not writer.pages:
        return None, f"the original PDF has no pages {part.page_from}-{part.page_to}"
    out_dir = paths.exports / "attachments"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{part.source_key}-p{part.page_from}-{part.page_to}.pdf"
    from app.core.attachments import write_pdf
    return write_pdf(writer, out), ""      # v0.15.2: an earlier copy still open in a viewer no longer blocks this
