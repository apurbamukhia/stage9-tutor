"""Curriculum Repository: import, extraction, proposals, verification, search.

Built for imperfect extraction (Repository DB design v1): the original file
is kept traceable, uncertain fields stay blank, corrections create new
revisions, and nothing is guessed to fill a gap.
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import shutil
import sqlite3
from datetime import datetime
from dataclasses import dataclass, field
from pathlib import Path

from app.config import EXTRACTOR_VERSION, SUBJECT_NAMES, Paths, Settings
from app.db.connection import Database, now_iso

SUPPORTED_EXTS = {".pdf", ".docx", ".pptx", ".xlsx", ".txt", ".md", ".csv"}
ROLES = ["curriculum", "teaching_material", "question", "mark_scheme", "other"]
SOURCE_TYPES = ["official_framework", "official_mark_scheme", "past_paper", "scheme_of_work",
                "textbook", "workbook", "worksheet", "other"]
BLOOM_LEVELS = ["remember", "understand", "apply", "analyse", "evaluate", "create"]
# v0.12.0: who wrote a source or item (decision 29 Nov 2026, point 7)
ORIGINS = {"official": "Official Cambridge", "school": "School-created", "ai_generated": "AI-generated practice",
           "unknown": "Not known yet"}
LINK_TYPES = ("mark_scheme", "examiner_guidance", "solution", "derived_from")


class RepositoryError(ValueError):
    pass


# ----------------------------------------------------------------- extraction
@dataclass
class Extraction:
    pages: list[str] = field(default_factory=list)
    status: str = "complete"          # complete | partial | failed
    quality: str = ""
    warnings: list[str] = field(default_factory=list)

    @property
    def page_count(self) -> int:
        return len(self.pages)

    @property
    def pages_with_text(self) -> int:
        return sum(1 for p in self.pages if len(p.strip()) >= 40)


def duplicate_where(d: dict) -> str:
    """v0.14.2: where the identical file already is, in words - including places the Library's filters hide
    (another subject, archived or excluded documents, an older version)."""
    from app.config import SUBJECT_NAMES
    parts = [f"'{d['title']}'", SUBJECT_NAMES.get(d.get("subject_code") or "", "no subject")]
    status = {"retired": "archived", "excluded": "deactivated"}.get(d.get("lifecycle_status") or "")
    if status:
        parts.append(status)
    if not d.get("is_current", 1):
        parts.append(f"as its older version {d.get('revision_no')}")
    text = ", ".join(parts)
    if d.get("original_filename"):
        text += f" (stored from the file {d['original_filename']})"
    return text


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _chunk(text: str, size: int = 3500) -> list[str]:
    paras, chunks, buf = text.split("\n"), [], ""
    for p in paras:
        if len(buf) + len(p) > size and buf:
            chunks.append(buf)
            buf = ""
        buf += p + "\n"
    if buf.strip():
        chunks.append(buf)
    return chunks or [""]


def extract_text(path: Path) -> Extraction:
    ext = path.suffix.lower()
    ex = Extraction()
    try:
        if ext == ".pdf":
            from pypdf import PdfReader
            reader = PdfReader(str(path))
            for page in reader.pages:
                try:
                    ex.pages.append(page.extract_text() or "")
                except Exception as exc:  # one bad page must not lose the rest
                    ex.pages.append("")
                    ex.warnings.append(f"Page {len(ex.pages)} could not be read ({exc}).")
        elif ext == ".docx":
            import docx
            d = docx.Document(str(path))
            parts = [p.text for p in d.paragraphs]
            for t in d.tables:
                for r in t.rows:
                    parts.append(" | ".join(c.text.strip() for c in r.cells))
            ex.pages = _chunk("\n".join(parts))
        elif ext == ".pptx":
            from pptx import Presentation
            prs = Presentation(str(path))
            for slide in prs.slides:
                texts = []
                for shape in slide.shapes:
                    if shape.has_text_frame:
                        texts.append(shape.text_frame.text)
                    if getattr(shape, "has_table", False) and shape.has_table:
                        for r in shape.table.rows:
                            texts.append(" | ".join(c.text for c in r.cells))
                ex.pages.append("\n".join(texts))
        elif ext == ".xlsx":
            import openpyxl
            wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
            for ws in wb.worksheets:
                rows = []
                for r in ws.iter_rows(values_only=True):
                    if any(v is not None for v in r):
                        rows.append(" | ".join("" if v is None else str(v) for v in r))
                ex.pages.append(f"[Sheet: {ws.title}]\n" + "\n".join(rows))
        elif ext in (".txt", ".md", ".csv"):
            raw = path.read_bytes()
            for enc in ("utf-8-sig", "cp1252", "latin-1"):
                try:
                    ex.pages = _chunk(raw.decode(enc))
                    break
                except UnicodeDecodeError:
                    continue
        else:
            raise RepositoryError(f"Unsupported file type {ext}. Supported: PDF, DOCX, PPTX, XLSX, TXT.")
    except RepositoryError:
        raise
    except Exception as exc:
        ex.status = "failed"
        ex.quality = f"Extraction failed: {exc}"
        return ex
    total, good = ex.page_count, ex.pages_with_text
    if total == 0 or good == 0:
        ex.status = "failed" if total == 0 else "partial"
        ex.quality = "No readable text found. The file may be scanned images; keep the original and review manually."
    elif good < total:
        ex.status = "partial"
        ex.quality = f"{good} of {total} pages/sections have readable text; the rest are flagged as uncertain."
    else:
        ex.quality = f"All {total} pages/sections have readable text."
    return ex


# ---------------------------------------------------------------------- import
def _new_key(prefix: str) -> str:
    return f"{prefix}-{secrets.token_hex(4).upper()}"


def import_file(db: Database, paths: Paths, settings: Settings, file_path: Path, meta: dict,
                extractor=None, allow_duplicate: bool = True) -> dict:
    """Register a source file, keep the original, extract text.

    extractor: optional replacement for extract_text (v0.5.1: the window passes one that reads the file
    on a background thread so the app keeps responding during long PDFs). It must return an Extraction.

    meta: title, subject_code, resource_role, source_type, edition, publication_date,
          year, paper, new_revision_of (source_id), retain_original (bool)
    """
    file_path = Path(file_path)
    if file_path.suffix.lower() not in SUPPORTED_EXTS:
        raise RepositoryError(f"Unsupported file type {file_path.suffix}. Supported: PDF, DOCX, PPTX, XLSX, TXT.")
    digest = sha256_file(file_path)
    conn = db.repo
    dup = conn.execute(
        "SELECT r.revision_id, r.source_id, r.revision_no, r.is_current, r.original_filename, s.title, s.source_key, "
        "s.subject_code, s.lifecycle_status FROM source_revisions r JOIN sources s ON s.source_id=r.source_id "
        "WHERE r.file_hash=?", (digest,)).fetchone()
    # v0.15.0: identical files are kept too (the person decides in Library > Duplicates); allow_duplicate=False
    # keeps the old refusal for callers that want it.
    dup_where = duplicate_where(dict(dup)) if dup else None
    if dup and not allow_duplicate:
        conn.execute("INSERT INTO upload_records(file_hash, original_filename, uploaded_at, outcome, revision_id) "
                     "VALUES (?,?,?,?,?)", (digest, file_path.name, now_iso(), "duplicate", dup["revision_id"]))
        return {"outcome": "duplicate", "source_id": dup["source_id"], "title": dup["title"], "where": dup_where}

    ex = (extractor or extract_text)(file_path)
    retain = meta.get("retain_original")
    if retain is None:
        retain = settings.get("source_retention", "keep") == "keep"
    ts = now_iso()
    with db.tx(conn):
        prev_rev_id = None
        if meta.get("new_revision_of"):
            source_id = int(meta["new_revision_of"])
            src = conn.execute("SELECT * FROM sources WHERE source_id=?", (source_id,)).fetchone()
            if not src:
                raise RepositoryError("The source to revise was not found.")
            source_key = src["source_key"]
            last = conn.execute("SELECT revision_id, revision_no FROM source_revisions WHERE source_id=? "
                                "ORDER BY revision_no DESC LIMIT 1", (source_id,)).fetchone()
            rev_no = (last["revision_no"] if last else 0) + 1
            prev_rev_id = last["revision_id"] if last else None
            conn.execute("UPDATE source_revisions SET is_current=0 WHERE source_id=?", (source_id,))
            conn.execute("UPDATE sources SET updated_at=? WHERE source_id=?", (ts, source_id))
            outcome = "new_revision"
        else:
            source_key = _new_key("SRC")
            source_id = conn.execute(
                "INSERT INTO sources(source_key, title, subject_code, resource_role, source_type, edition, "
                "publication_date, year, paper, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (source_key, meta.get("title") or file_path.stem, meta.get("subject_code") or None,
                 meta.get("resource_role") or "teaching_material", meta.get("source_type") or "other",
                 meta.get("edition") or None, meta.get("publication_date") or None,
                 meta.get("year") or None, meta.get("paper") or None, ts, ts)).lastrowid
            if meta.get("origin") in ORIGINS and _has_v3(db):        # v0.12.0
                conn.execute("UPDATE sources SET origin=? WHERE source_id=?", (meta["origin"], source_id))
            rev_no = 1
            outcome = "new"
        dest_dir = paths.sources / source_key
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / f"r{rev_no}_{file_path.name}"
        shutil.copy2(file_path, dest)
        stored = str(dest.relative_to(paths.root))
        rev_id = conn.execute(
            "INSERT INTO source_revisions(source_id, revision_no, original_filename, stored_path, original_retained, "
            "file_hash, file_size, file_ext, imported_at, extraction_status, extraction_quality, page_count, "
            "pages_with_text, is_current) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,1)",
            (source_id, rev_no, file_path.name, stored, 1, digest, file_path.stat().st_size,
             file_path.suffix.lower(), ts, ex.status, ex.quality, ex.page_count, ex.pages_with_text)).lastrowid
        run_id = conn.execute("INSERT INTO import_runs(revision_id, kind, started_at, extractor_version) VALUES (?,?,?,?)",
                              (rev_id, "file", ts, EXTRACTOR_VERSION)).lastrowid
        subject = meta.get("subject_code") or (conn.execute("SELECT subject_code FROM sources WHERE source_id=?",
                                                              (source_id,)).fetchone()[0])
        created = 0
        for i, text in enumerate(ex.pages, start=1):
            uncertain = len(text.strip()) < 40
            conn.execute(
                "INSERT INTO content_items(item_key, source_id, revision_id, item_type, subject_code, page_ref, "
                "body_text, provenance, extraction_confidence, extraction_uncertain, review_status, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (_new_key("PSG"), source_id, rev_id, "passage", subject,
                 str(i) if file_path.suffix.lower() in (".pdf", ".pptx") else f"section {i}",
                 text, "source_extracted", "low" if uncertain else "high", int(uncertain), "unverified", ts, ts))
            created += 1
        conn.execute("UPDATE import_runs SET finished_at=?, status=?, items_created=?, error_details=? WHERE run_id=?",
                     (now_iso(), "complete" if ex.status == "complete" else ex.status, created,
                      "\n".join(ex.warnings) or None, run_id))
        conn.execute("INSERT INTO upload_records(file_hash, original_filename, uploaded_at, outcome, revision_id) "
                     "VALUES (?,?,?,?,?)", (digest, file_path.name, ts, outcome, rev_id))
        if prev_rev_id:
            # Changed file: keep old references, flag affected verified items/mappings for review.
            affected = conn.execute(
                "SELECT item_key FROM content_items WHERE revision_id=? AND is_current=1 AND review_status='verified'",
                (prev_rev_id,)).fetchall()
            for a in affected:
                flag(db, "content_flag", "item", a["item_key"], None,
                     f"Source {source_key} has a new revision (r{rev_no}); check this verified item still matches.",
                     "medium", in_tx=True)
        if ex.status != "complete":
            flag(db, "bad_extraction", "source", source_key, None, ex.quality, "medium", in_tx=True)
    if not retain:
        try:
            dest.unlink()
            conn.execute("UPDATE source_revisions SET stored_path=NULL, original_retained=0 WHERE revision_id=?", (rev_id,))
        except OSError:
            pass
    return {"outcome": outcome, "source_id": source_id, "source_key": source_key, "revision_id": rev_id,
            "extraction": ex, "duplicate_of": dup_where}


# --------------------------------------------------------------- AI proposals
PROPOSAL_EXAMPLE = {
    "items": [
        {"ref": "Q1a", "item_type": "question", "question_label": "1", "subpart_label": "a", "page_ref": "3",
         "body_text": "<question wording exactly as printed>", "max_marks": 2,
         "answer_text": "<answer if printed in the source, else null>",
         "bundle_ref": "Q1", "difficulty": None,
         "confidence": "high|medium|low", "uncertain_reason": None,
         "mappings": [{"lo_code": "<code from the list>", "bloom_level": "apply",
                       "rationale": "<why>", "source_evidence": "<quote or page>", "confidence": "medium"}]},
        {"ref": "MS1a", "item_type": "mark_scheme", "question_label": "1", "subpart_label": "a",
         "body_text": "<mark scheme text exactly as printed>", "max_marks": 2, "bundle_ref": "Q1",
         "confidence": "high", "mappings": []},
    ],
    "prerequisites": [
        {"lo_code": "<code>", "prerequisite_lo_code": "<code>", "rationale": "<why>",
         "source_evidence": "<framework text supporting it, or null>", "confidence": "low"}
    ],
}


def item_extraction_prompt(db: Database, source_id: int, objective_codes: list[tuple[str, str]],
                           page_from: int | None = None, page_to: int | None = None, max_chars: int = 40000) -> str:
    src = db.repo.execute("SELECT * FROM sources WHERE source_id=?", (source_id,)).fetchone()
    passages = db.repo.execute(
        "SELECT page_ref, body_text FROM content_items WHERE source_id=? AND item_type='passage' AND is_current=1 "
        "ORDER BY item_id", (source_id,)).fetchall()
    chosen = []
    for i, p in enumerate(passages, start=1):
        if page_from and i < page_from:
            continue
        if page_to and i > page_to:
            continue
        chosen.append(f"--- page/section {p['page_ref']} ---\n{p['body_text']}")
    text = "\n".join(chosen)
    truncated = len(text) > max_chars
    text = text[:max_chars]
    codes = "\n".join(f"{c}: {t}" for c, t in objective_codes) or "(No objectives loaded for this subject yet.)"
    subject = SUBJECT_NAMES.get(src["subject_code"] or "", src["subject_code"] or "unspecified subject")
    return f"""You are helping build a verified question bank for Cambridge Lower Secondary Stage 9 {subject}.

SOURCE
Title: {src['title']}
Source reference: {src['source_key']} | type: {src['source_type']} | edition: {src['edition'] or 'unknown'}

TASK
From the source text below, extract questions, sub-questions, mark-scheme entries, worked solutions and explanations,
and PROPOSE mappings to the learning objectives listed. Everything you return is a draft for human verification.

STRICT RULES
1. Copy question and mark-scheme wording exactly. Do not reword, improve or complete it.
2. Never invent a page number, question number, objective code, mark or answer. Use null when unknown.
3. Only use objective codes from the list below. If none fits, return an empty "mappings" list.
4. If text is garbled, incomplete or depends on a diagram you cannot see, set "confidence": "low" and explain in "uncertain_reason".
5. Link a question and its mark scheme with the same "bundle_ref".
6. Prerequisite proposals must cite supporting framework evidence if any; otherwise confidence "low".
7. Return only one JSON object, no commentary.

OBJECTIVE CODES (code: wording)
{codes}

OUTPUT SHAPE
{json.dumps(PROPOSAL_EXAMPLE, indent=2)}

SOURCE TEXT{' (truncated - process the rest in another run)' if truncated else ''}
{text}
"""


PLACEHOLDER_RE = re.compile(r"^<[^<>]{3,80}>$")


def _is_placeholder(body: str) -> bool:
    return bool(PLACEHOLDER_RE.match((body or "").strip()))


def clean_placeholder_items(db: Database) -> int:
    """v0.6.1: reject items that are only the prompt's example text (stored by mistake in 0.4.0-0.6.0 when the
    prompt itself was pasted back). Nothing is deleted; they are marked rejected with a reason."""
    rows = [r["item_id"] for r in db.repo.execute(
        "SELECT item_id, body_text FROM content_items WHERE is_current=1 AND review_status!='rejected' "
        "AND provenance='ai_proposed' AND body_text LIKE '<%>'") if _is_placeholder(r["body_text"])]
    if rows:
        with db.tx(db.repo):
            db.repo.executemany(
                "UPDATE content_items SET review_status='rejected', correction_reason=?, updated_at=? WHERE item_id=?",
                [("Example text from the AI prompt, stored by mistake - rejected automatically (0.6.1)", now_iso(), i)
                 for i in rows])
    return len(rows)


def _json_repairs(t: str):
    """v0.14.2: gentle repairs for what chat AIs sometimes send instead of strict JSON. Each is tried only if the
    text as given cannot be read; none can change the meaning of valid JSON."""
    yield t
    t = t.replace("\u201c", '"').replace("\u201d", '"').replace("\u201e", '"').replace("\u00ab", '"') \
         .replace("\u00bb", '"').replace("\u2018", "'").replace("\u2019", "'")    # curly quotes
    yield t
    if '\\"' in t[:200]:                                      # the whole object sent as an escaped string
        t = t.replace('\\"', '"').replace("\\n", "\n")
        yield t
    yield re.sub(r",\s*([}\]])", r"\1", t)                    # trailing commas


def _python_like(t: str):
    """Last resort: single-quoted keys/strings (Python style) read safely, never executed."""
    import ast
    py = re.sub(r"\btrue\b", "True", re.sub(r"\bfalse\b", "False", re.sub(r"\bnull\b", "None", t)))
    try:
        v = ast.literal_eval(py)
    except (ValueError, SyntaxError, MemoryError, RecursionError):
        return None
    return v if isinstance(v, dict) else None


def _parse_json_blob(text: str) -> dict:
    t = text.strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", t, re.S)
    if m:
        t = m.group(1)
    start, end = t.find("{"), t.rfind("}")
    if start < 0 or end < 0:
        raise RepositoryError("No JSON object was found in the pasted text.")
    t = t[start:end + 1]
    first = None
    for cand in _json_repairs(t):
        try:
            v = json.loads(cand)
        except json.JSONDecodeError as exc:
            first = first or exc
            continue
        if isinstance(v, dict):
            return v
    v = _python_like(t)
    if v is not None:
        return v
    raise RepositoryError(f"The JSON could not be read (line {first.lineno}, column {first.colno}): {first.msg}")


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "")).strip().lower()


def apply_proposals(db: Database, settings: Settings, source_id: int, text: str, valid_lo_codes: set[str],
                    part: tuple[int, int] | None = None) -> dict:
    """Store AI-proposed items/mappings/prerequisites as unverified drafts.

    Confidence-based auto-approval (v1.7) only applies to categories enabled in
    settings, only for high-confidence items, only when the item text is found
    in the cited source and its mapping codes exist."""
    data = _parse_json_blob(text)
    items = data.get("items") or []
    if not isinstance(items, list):
        raise RepositoryError("'items' must be a list.")
    auto = settings.get("auto_approve", {})
    src = db.repo.execute("SELECT * FROM sources WHERE source_id=?", (source_id,)).fetchone()
    source_text = _norm(" ".join(r[0] or "" for r in db.repo.execute(
        "SELECT body_text FROM content_items WHERE source_id=? AND item_type='passage'", (source_id,))))
    rev = db.repo.execute("SELECT revision_id FROM source_revisions WHERE source_id=? AND is_current=1",
                          (source_id,)).fetchone()
    stats = {"items": 0, "mappings": 0, "prerequisites": 0, "auto_approved": 0, "rejected_codes": [], "skipped": []}
    bundles: dict[str, str] = {}
    ts = now_iso()
    with db.tx(db.repo):
        run_id = db.repo.execute("INSERT INTO import_runs(revision_id, kind, started_at, extractor_version) "
                                 "VALUES (?,?,?,?)", (rev[0] if rev else None, "ai_proposals", ts,
                                                      f"paste:p{part[0]}-{part[1]}" if part else "paste")).lastrowid
        for it in items:
            itype = it.get("item_type")
            if itype not in ("question", "mark_scheme", "solution", "explanation", "objective_text", "other"):
                stats["skipped"].append(f"{it.get('ref')}: unknown item_type '{itype}'")
                continue
            body = (it.get("body_text") or "").strip()
            if not body:
                stats["skipped"].append(f"{it.get('ref')}: empty body_text")
                continue
            if _is_placeholder(body):
                # v0.6.1: the example answer inside the prompt - never a real question.
                stats["skipped"].append(f"{it.get('ref')}: example text from the prompt, not a real item")
                continue
            bref = it.get("bundle_ref")
            bundle_key = bundles.setdefault(bref, _new_key("BND")) if bref else None
            conf = it.get("confidence") if it.get("confidence") in ("high", "medium", "low") else "unknown"
            in_source = _norm(body)[:120] in source_text if source_text else False
            uncertain = conf in ("low", "unknown") or bool(it.get("uncertain_reason")) or not in_source
            category = "mark_scheme" if itype == "mark_scheme" else "question_extraction"
            auto_ok = bool(auto.get(category)) and conf == "high" and in_source and not it.get("uncertain_reason")
            max_marks = it.get("max_marks")
            if max_marks is not None:
                try:
                    max_marks = float(max_marks)
                    if max_marks < 0:
                        raise ValueError
                except (TypeError, ValueError):
                    max_marks = None
                    uncertain = True
                    auto_ok = False
            item_key = _new_key({"question": "QST", "mark_scheme": "MSK"}.get(itype, "ITM"))
            db.repo.execute(
                "INSERT INTO content_items(item_key, source_id, revision_id, item_type, bundle_key, subject_code, "
                "question_label, subpart_label, page_ref, body_text, answer_text, max_marks, difficulty, difficulty_basis, "
                "provenance, extraction_confidence, extraction_uncertain, review_status, teaching_notes, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (item_key, source_id, rev[0] if rev else None, itype, bundle_key, src["subject_code"],
                 it.get("question_label"), it.get("subpart_label"), it.get("page_ref"), body, it.get("answer_text"),
                 max_marks, it.get("difficulty"), "ai_estimated" if it.get("difficulty") else "unknown",
                 "ai_proposed", conf, int(uncertain), "verified" if auto_ok else "unverified",
                 it.get("uncertain_reason"), ts, ts))
            stats["items"] += 1
            if auto_ok:
                stats["auto_approved"] += 1
                _ver_event(db, "item", item_key, "auto_approved", "auto", None,
                           f"confidence=high; text found in source {src['source_key']}")
            for mp in it.get("mappings") or []:
                code = mp.get("lo_code")
                if code not in valid_lo_codes:
                    stats["rejected_codes"].append(str(code))
                    continue
                bloom = mp.get("bloom_level") if mp.get("bloom_level") in BLOOM_LEVELS else None
                mconf = mp.get("confidence")
                m_auto = bool(auto.get("lo_mapping")) and mconf == "high" and bool(mp.get("source_evidence"))
                db.repo.execute(
                    "INSERT INTO item_mappings(item_key, lo_code, bloom_level, rationale, source_evidence, confidence, "
                    "status, proposed_by, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                    (item_key, code, bloom, mp.get("rationale"), mp.get("source_evidence"), mconf,
                     "verified" if m_auto else "proposed", "ai", ts))
                stats["mappings"] += 1
        for pr in data.get("prerequisites") or []:
            a, b = pr.get("lo_code"), pr.get("prerequisite_lo_code")
            if a not in valid_lo_codes or b not in valid_lo_codes or a == b:
                stats["rejected_codes"].append(f"{a}->{b}")
                continue
            db.repo.execute(
                "INSERT OR IGNORE INTO lo_prerequisites(lo_code, prerequisite_lo_code, origin, rationale, source_evidence, "
                "confidence, status, created_at) VALUES (?,?,?,?,?,?,?,?)",
                (a, b, "ai_proposed", pr.get("rationale"), pr.get("source_evidence"), pr.get("confidence"), "proposed", ts))
            stats["prerequisites"] += 1
        db.repo.execute("UPDATE import_runs SET finished_at=?, status=?, items_created=?, error_details=? WHERE run_id=?",
                        (now_iso(), "partial" if stats["skipped"] or stats["rejected_codes"] else "complete",
                         stats["items"], json.dumps({"skipped": stats["skipped"], "rejected_codes": stats["rejected_codes"]}),
                         run_id))
    return stats


def add_manual_item(db: Database, fields: dict, mappings: list[dict]) -> str:
    ts = now_iso()
    item_key = _new_key("QST" if fields.get("item_type") == "question" else "ITM")
    with db.tx(db.repo):
        db.repo.execute(
            "INSERT INTO content_items(item_key, source_id, item_type, bundle_key, subject_code, question_label, "
            "subpart_label, page_ref, body_text, answer_text, max_marks, provenance, extraction_confidence, review_status, "
            "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (item_key, fields.get("source_id"), fields.get("item_type", "question"), fields.get("bundle_key"),
             fields.get("subject_code"), fields.get("question_label"), fields.get("subpart_label"), fields.get("page_ref"),
             fields["body_text"], fields.get("answer_text"), fields.get("max_marks"), "human_entered", "unknown",
             "unverified", ts, ts))
        for mp in mappings:
            db.repo.execute("INSERT INTO item_mappings(item_key, lo_code, bloom_level, rationale, status, proposed_by, "
                            "created_at) VALUES (?,?,?,?,?,?,?)",
                            (item_key, mp["lo_code"], mp.get("bloom_level"), mp.get("rationale"), "proposed", "human", ts))
    return item_key


# ---------------------------------------------------------------- verification
def _ver_event(db, entity_type, entity_id, decision, route, reviewer, comment, prior=None, new=None):
    db.repo.execute(
        "INSERT INTO verification_events(entity_type, entity_id, decision, route, reviewer, comment, prior_value, "
        "new_value, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (entity_type, str(entity_id), decision, route, reviewer, comment,
         json.dumps(prior, default=str) if prior is not None else None,
         json.dumps(new, default=str) if new is not None else None, now_iso()))


def verification_queue(db: Database, source_id: int | None = None) -> list[dict]:
    """Pending items, mappings and prerequisites, prioritised by assessment-validity
    impact, mapping issues, frequency of use and unresolved flags (Decision 180B).
    v0.15.0: source_id = only that document's items and their objective links."""
    use_counts: dict[str, int] = {}
    for r in db.repo.execute("SELECT selected_item_keys FROM retrieval_log"):
        for k in json.loads(r[0] or "[]"):
            use_counts[k] = use_counts.get(k, 0) + 1
    flags: dict[str, int] = {}
    for r in db.repo.execute("SELECT entity_ref, COUNT(*) FROM error_log WHERE status='open' GROUP BY entity_ref"):
        flags[r[0]] = r[1]
    out = []
    for r in db.repo.execute(
            "SELECT i.*, s.title AS source_title, s.source_key FROM content_items i LEFT JOIN sources s ON s.source_id=i.source_id "
            "WHERE i.is_current=1 AND i.review_status IN ('unverified','usable') AND i.item_type != 'passage'"
            + (" AND i.source_id=?" if source_id else ""), (source_id,) if source_id else ()):
        impact = {"mark_scheme": 50, "question": 40, "solution": 25}.get(r["item_type"], 10)
        score = impact + 10 * r["extraction_uncertain"] + 5 * use_counts.get(r["item_key"], 0) + 15 * flags.get(r["item_key"], 0)
        out.append({"kind": "item", "id": r["item_id"], "key": r["item_key"], "title": f"{r['item_type']} {r['question_label'] or ''}{r['subpart_label'] or ''}".strip(),
                    "detail": (r["body_text"] or "")[:200], "source": r["source_title"], "priority": score,
                    "confidence": r["extraction_confidence"], "uncertain": bool(r["extraction_uncertain"]),
                    "uses": use_counts.get(r["item_key"], 0), "flags": flags.get(r["item_key"], 0)})
    for r in db.repo.execute(
            "SELECT m.*, i.item_type, i.body_text FROM item_mappings m LEFT JOIN content_items i "
            "ON i.item_key=m.item_key AND i.is_current=1 WHERE m.status='proposed'"
            + (" AND i.source_id=?" if source_id else ""), (source_id,) if source_id else ()):
        score = 30 + 5 * use_counts.get(r["item_key"], 0) + 15 * flags.get(r["item_key"], 0)
        out.append({"kind": "mapping", "id": r["mapping_id"], "key": r["item_key"],
                    "title": f"Mapping {r['item_key']} -> {r['lo_code']} ({r['bloom_level'] or 'Bloom not set'})",
                    "detail": f"{r['rationale'] or ''} | evidence: {r['source_evidence'] or 'none cited'}",
                    "source": (r["body_text"] or "")[:80], "priority": score, "confidence": r["confidence"],
                    "uncertain": r["confidence"] != "high", "uses": use_counts.get(r["item_key"], 0),
                    "flags": flags.get(r["item_key"], 0)})
    for r in ([] if source_id else db.repo.execute("SELECT * FROM lo_prerequisites WHERE status='proposed'")):
        out.append({"kind": "prerequisite", "id": r["prereq_id"], "key": f"{r['prerequisite_lo_code']}->{r['lo_code']}",
                    "title": f"Prerequisite: {r['prerequisite_lo_code']} before {r['lo_code']}",
                    "detail": f"{r['rationale'] or ''} | evidence: {r['source_evidence'] or 'none cited'}",
                    "source": r["origin"], "priority": 20 + (10 if r["source_evidence"] else 0),
                    "confidence": r["confidence"], "uncertain": not r["source_evidence"], "uses": 0, "flags": 0})
    out.sort(key=lambda x: -x["priority"])
    return out


def get_item(db: Database, item_id: int | None = None, item_key: str | None = None, current: bool = True) -> dict | None:
    if item_id is not None:
        r = db.repo.execute("SELECT * FROM content_items WHERE item_id=?", (item_id,)).fetchone()
    else:
        sql = "SELECT * FROM content_items WHERE item_key=?" + (" AND is_current=1" if current else "") + \
              " ORDER BY revision_no DESC LIMIT 1"
        r = db.repo.execute(sql, (item_key,)).fetchone()
    return dict(r) if r else None


def review_item(db: Database, item_id: int, decision: str, reviewer: str, comment: str = "",
                corrections: dict | None = None) -> int:
    """decision: approve | correct | reject | retire | flag_quality. Returns current item_id."""
    item = get_item(db, item_id=item_id)
    if not item:
        raise RepositoryError("Item not found.")
    ts = now_iso()
    with db.tx(db.repo):
        if decision == "approve":
            db.repo.execute("UPDATE content_items SET review_status='verified', updated_at=? WHERE item_id=?", (ts, item_id))
            _ver_event(db, "item", item["item_key"], "approved", "human", reviewer, comment)
            return item_id
        if decision == "reject":
            db.repo.execute("UPDATE content_items SET review_status='rejected', updated_at=? WHERE item_id=?", (ts, item_id))
            _ver_event(db, "item", item["item_key"], "rejected", "human", reviewer, comment)
            return item_id
        if decision == "retire":
            db.repo.execute("UPDATE content_items SET review_status='retired', updated_at=? WHERE item_id=?", (ts, item_id))
            _ver_event(db, "item", item["item_key"], "retired", "human", reviewer, comment)
            return item_id
        if decision == "flag_quality":
            db.repo.execute("UPDATE content_items SET content_quality_flag=1, updated_at=? WHERE item_id=?", (ts, item_id))
            flag(db, "incorrect_explanation", "item", item["item_key"], None, comment or "Questionable content", "high",
                 in_tx=True)
            _ver_event(db, "item", item["item_key"], "flagged", "human", reviewer, comment)
            return item_id
        if decision == "correct":
            if not corrections:
                raise RepositoryError("No corrections supplied.")
            if not comment:
                raise RepositoryError("A reason is required for a correction.")
            allowed = {"body_text", "answer_text", "max_marks", "question_label", "subpart_label", "page_ref",
                       "difficulty", "teaching_notes"}
            new = {k: v for k, v in item.items() if k not in ("item_id",)}
            for k, v in corrections.items():
                if k in allowed:
                    new[k] = v
            if "difficulty" in corrections:
                new["difficulty_basis"] = "expert_judged" if corrections["difficulty"] else "unknown"
            db.repo.execute("UPDATE content_items SET is_current=0, updated_at=? WHERE item_id=?", (ts, item_id))
            new_id = db.repo.execute(
                "INSERT INTO content_items(item_key, revision_no, is_current, previous_item_id, source_id, revision_id, "
                "item_type, bundle_key, subject_code, question_label, subpart_label, page_ref, section_ref, body_text, "
                "answer_text, teaching_notes, max_marks, difficulty, difficulty_basis, provenance, extraction_confidence, "
                "extraction_uncertain, review_status, content_quality_flag, correction_reason, created_at, updated_at) "
                "VALUES (?,?,1,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,'verified',0,?,?,?)",
                (item["item_key"], item["revision_no"] + 1, item_id, item["source_id"], item["revision_id"],
                 item["item_type"], item["bundle_key"], item["subject_code"], new["question_label"], new["subpart_label"],
                 new["page_ref"], item["section_ref"], new["body_text"], new["answer_text"], new["teaching_notes"],
                 new["max_marks"], new["difficulty"], new.get("difficulty_basis", item["difficulty_basis"]),
                 item["provenance"], item["extraction_confidence"], comment, ts, ts)).lastrowid
            _ver_event(db, "item", item["item_key"], "corrected", "human", reviewer, comment,
                       {k: item.get(k) for k in corrections}, corrections)
            return new_id
    raise RepositoryError(f"Unknown decision {decision}")


def review_mapping(db: Database, mapping_id: int, decision: str, reviewer: str, comment: str = "",
                   new_lo_code: str | None = None, new_bloom: str | None = None) -> None:
    m = db.repo.execute("SELECT * FROM item_mappings WHERE mapping_id=?", (mapping_id,)).fetchone()
    if not m:
        raise RepositoryError("Mapping not found.")
    ts = now_iso()
    with db.tx(db.repo):
        if decision == "approve":
            db.repo.execute("UPDATE item_mappings SET status='verified', reviewed_by=?, reviewed_at=? WHERE mapping_id=?",
                            (reviewer, ts, mapping_id))
            _ver_event(db, "mapping", mapping_id, "approved", "human", reviewer, comment)
        elif decision == "reject":
            db.repo.execute("UPDATE item_mappings SET status='rejected', reviewed_by=?, reviewed_at=? WHERE mapping_id=?",
                            (reviewer, ts, mapping_id))
            _ver_event(db, "mapping", mapping_id, "rejected", "human", reviewer, comment)
        elif decision == "correct":
            db.repo.execute("UPDATE item_mappings SET status='retired', reviewed_by=?, reviewed_at=? WHERE mapping_id=?",
                            (reviewer, ts, mapping_id))
            new_id = db.repo.execute(
                "INSERT INTO item_mappings(item_key, lo_code, bloom_level, rationale, source_evidence, confidence, status, "
                "proposed_by, reviewed_by, reviewed_at, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (m["item_key"], new_lo_code or m["lo_code"], new_bloom if new_bloom is not None else m["bloom_level"],
                 comment or m["rationale"], m["source_evidence"], "reviewed", "verified", "human", reviewer, ts, ts)).lastrowid
            _ver_event(db, "mapping", mapping_id, "corrected", "human", reviewer, comment,
                       {"lo_code": m["lo_code"], "bloom": m["bloom_level"]},
                       {"lo_code": new_lo_code or m["lo_code"], "bloom": new_bloom, "new_mapping_id": new_id})
        else:
            raise RepositoryError(f"Unknown decision {decision}")


def _creates_cycle(db: Database, lo_code: str, prereq: str) -> bool:
    """Would verifying prereq -> lo_code create a cycle among verified edges?"""
    edges: dict[str, list[str]] = {}
    for r in db.repo.execute("SELECT lo_code, prerequisite_lo_code FROM lo_prerequisites WHERE status='verified'"):
        edges.setdefault(r[0], []).append(r[1])
    stack, seen = [prereq], set()
    while stack:
        cur = stack.pop()
        if cur == lo_code:
            return True
        if cur in seen:
            continue
        seen.add(cur)
        stack.extend(edges.get(cur, []))
    return False


def review_prerequisite(db: Database, prereq_id: int, decision: str, reviewer: str, comment: str = "") -> None:
    p = db.repo.execute("SELECT * FROM lo_prerequisites WHERE prereq_id=?", (prereq_id,)).fetchone()
    if not p:
        raise RepositoryError("Prerequisite not found.")
    if decision == "approve" and _creates_cycle(db, p["lo_code"], p["prerequisite_lo_code"]):
        raise RepositoryError("Approving this would create a circular prerequisite chain. Reject or correct another edge first.")
    status = {"approve": "verified", "reject": "rejected"}[decision]
    with db.tx(db.repo):
        db.repo.execute("UPDATE lo_prerequisites SET status=?, reviewed_by=?, reviewed_at=? WHERE prereq_id=?",
                        (status, reviewer, now_iso(), prereq_id))
        _ver_event(db, "prerequisite", prereq_id, decision + "d" if decision == "approve" else "rejected",
                   "human", reviewer, comment)


def add_prerequisite(db: Database, lo_code: str, prereq_code: str, rationale: str, evidence: str | None) -> None:
    if lo_code == prereq_code:
        raise RepositoryError("An objective cannot be its own prerequisite.")
    db.repo.execute(
        "INSERT OR IGNORE INTO lo_prerequisites(lo_code, prerequisite_lo_code, origin, rationale, source_evidence, "
        "confidence, status, created_at) VALUES (?,?,?,?,?,?,?,?)",
        (lo_code, prereq_code, "human", rationale, evidence, None, "proposed", now_iso()))


def prerequisites_for(db: Database, lo_code: str, verified_only: bool = False) -> list[dict]:
    sql = "SELECT * FROM lo_prerequisites WHERE lo_code=? AND status != 'rejected'"
    if verified_only:
        sql += " AND status='verified'"
    return [dict(r) for r in db.repo.execute(sql, (lo_code,))]


# --------------------------------------------------------------- sources, notes
def list_sources(db: Database, subject: str | None = None, role: str | None = None, status: str | None = None,
                 lifecycle: str | None = "active", search: str | None = None) -> list[dict]:
    sql = ("SELECT s.*, r.original_filename, r.revision_no, r.extraction_status, r.extraction_quality, r.page_count, "
           "r.pages_with_text, r.original_retained, r.stored_path, "
           "(SELECT COUNT(*) FROM content_items i WHERE i.source_id=s.source_id AND i.is_current=1 AND i.item_type!='passage') AS item_count "
           "FROM sources s LEFT JOIN source_revisions r ON r.source_id=s.source_id AND r.is_current=1 WHERE 1=1")
    args: list = []
    if subject:
        sql += " AND s.subject_code=?"
        args.append(subject)
    if role:
        sql += " AND s.resource_role=?"
        args.append(role)
    if status:
        sql += " AND s.verification_status=?"
        args.append(status)
    if lifecycle:
        sql += " AND s.lifecycle_status=?"
        args.append(lifecycle)
    if search:
        sql += " AND (s.title LIKE ? OR r.original_filename LIKE ? OR s.edition LIKE ? OR s.source_key LIKE ?)"
        args += [f"%{search}%"] * 4
    sql += " ORDER BY s.updated_at DESC"
    rows = [dict(r) for r in db.repo.execute(sql, args)]
    _add_read_pages(db, rows)
    return rows


def _add_read_pages(db: Database, rows: list[dict]) -> None:
    """v0.16.4: pages_with_text was only the import's count, so a scanned PDF stayed at "0/3 pages" even after
    text recognition (Library > Knowledge) had read every page. Count those pages too."""
    try:
        read = dict(db.repo.execute(
            "SELECT v.source_id, COUNT(*) FROM page_texts t JOIN source_revisions v ON v.revision_id=t.revision_id "
            "AND v.is_current=1 WHERE t.chars > 0 AND t.method IN ('text','ocr') GROUP BY v.source_id").fetchall())
    except Exception:  # noqa: BLE001 - older database without page_texts
        return
    for r in rows:
        n = read.get(r.get("source_id"))
        if n and n > (r.get("pages_with_text") or 0):
            r["pages_with_text"] = min(n, r.get("page_count") or n)


def set_source_status(db: Database, source_id: int, *, verification: str | None = None, lifecycle: str | None = None,
                      superseded_by: int | None = None, reviewer: str = "", comment: str = "") -> None:
    src = db.repo.execute("SELECT * FROM sources WHERE source_id=?", (source_id,)).fetchone()
    with db.tx(db.repo):
        if verification:
            db.repo.execute("UPDATE sources SET verification_status=?, updated_at=? WHERE source_id=?",
                            (verification, now_iso(), source_id))
        if lifecycle:
            db.repo.execute("UPDATE sources SET lifecycle_status=?, superseded_by=?, updated_at=? WHERE source_id=?",
                            (lifecycle, superseded_by, now_iso(), source_id))
        _ver_event(db, "source", src["source_key"], verification or lifecycle, "human", reviewer, comment,
                   {"verification": src["verification_status"], "lifecycle": src["lifecycle_status"]},
                   {"verification": verification, "lifecycle": lifecycle, "superseded_by": superseded_by})


def update_source_meta(db: Database, source_id: int, meta: dict) -> None:
    allowed = ["title", "subject_code", "resource_role", "source_type", "edition", "publication_date", "year", "paper"]
    sets = [(k, meta[k] or None) for k in allowed if k in meta]
    if "origin" in meta and _has_v3(db):
        if (meta["origin"] or "unknown") not in ORIGINS:
            raise RepositoryError(f"Unknown origin {meta['origin']}")
        sets.append(("origin", meta["origin"] or "unknown"))
    if not sets:
        return
    db.repo.execute(f"UPDATE sources SET {', '.join(k + '=?' for k, _ in sets)}, updated_at=? WHERE source_id=?",
                    [v for _, v in sets] + [now_iso(), source_id])


def rename_source(db: Database, source_id: int, title: str, confirmed_by: str = "") -> None:
    """v0.14.2: a clearer title. The old title is kept in the change log."""
    title = (title or "").strip()
    if not title:
        raise RepositoryError("A title is required.")
    r = db.repo.execute("SELECT source_key, title FROM sources WHERE source_id=?", (source_id,)).fetchone()
    if not r:
        raise RepositoryError("Source not found.")
    with db.tx(db.repo):
        db.repo.execute("UPDATE sources SET title=?, updated_at=? WHERE source_id=?", (title, now_iso(), source_id))
        if _has_v3(db):
            log_change(db, "rename", "source", r["source_key"], "Renamed", confirmed_by,
                       details={"before": r["title"], "after": title})


# ------------------------------------------------------- v0.12.0: question bank
def _has_v3(db: Database) -> bool:
    return bool(db.repo.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='change_log'").fetchone())


def item_origin(db: Database, item_key: str) -> str:
    """Who wrote the item: its own origin, else its source's."""
    r = db.repo.execute("SELECT i.origin, s.origin AS source_origin FROM content_items i "
                        "LEFT JOIN sources s ON s.source_id=i.source_id WHERE i.item_key=? AND i.is_current=1",
                        (item_key,)).fetchone()
    if not r:
        raise RepositoryError("Item not found.")
    return r["origin"] or r["source_origin"] or "unknown"


def set_item_origin(db: Database, item_key: str, origin: str | None) -> None:
    """Set the origin on every revision of an item (None = same as its source)."""
    if origin is not None and origin not in ORIGINS:
        raise RepositoryError(f"Unknown origin {origin}")
    db.repo.execute("UPDATE content_items SET origin=?, updated_at=? WHERE item_key=?", (origin, now_iso(), item_key))


def link_items(db: Database, from_key: str, to_key: str, link_type: str, set_by: str = "human",
               status: str | None = None, evidence: str | None = None) -> None:
    """Link a question to its mark scheme / examiner guidance / solution, or AI practice to what it was made from.
    Linking again only upgrades the status; links are never silently replaced."""
    if link_type not in LINK_TYPES:
        raise RepositoryError(f"Unknown link type {link_type}")
    if from_key == to_key:
        raise RepositoryError("An item cannot be linked to itself.")
    for k in (from_key, to_key):
        if not db.repo.execute("SELECT 1 FROM content_items WHERE item_key=? LIMIT 1", (k,)).fetchone():
            raise RepositoryError(f"Item {k} not found.")
    status = status or ("verified" if set_by == "human" else "proposed")
    db.repo.execute(
        "INSERT INTO item_links(from_item_key, to_item_key, link_type, status, set_by, evidence, created_at) "
        "VALUES (?,?,?,?,?,?,?) ON CONFLICT(from_item_key, to_item_key, link_type) DO UPDATE SET "
        "status=CASE WHEN excluded.status='verified' THEN 'verified' ELSE item_links.status END",
        (from_key, to_key, link_type, status, set_by, evidence, now_iso()))


def links_for(db: Database, item_key: str) -> list[dict]:
    """Every link from or to an item (rejected ones left out), with the other item's type and label."""
    rows = db.repo.execute(
        "SELECT l.*, CASE WHEN l.from_item_key=? THEN l.to_item_key ELSE l.from_item_key END AS other_key, "
        "CASE WHEN l.from_item_key=? THEN 'out' ELSE 'in' END AS direction FROM item_links l "
        "WHERE (l.from_item_key=? OR l.to_item_key=?) AND l.status!='rejected' ORDER BY l.link_type, l.link_id",
        (item_key, item_key, item_key, item_key)).fetchall()
    return [dict(r) for r in rows]


def log_change(db: Database, action: str, entity_type: str, entity_ref: str, reason: str,
               confirmed_by: str = "", backup_file: str | None = None, details: dict | None = None) -> None:
    """Record a deletion or overwrite. A reason is always required (decision 29 Nov 2026, point 1)."""
    if not (reason or "").strip():
        raise RepositoryError("A reason is required before anything is deleted or overwritten.")
    db.repo.execute(
        "INSERT INTO change_log(action, entity_type, entity_ref, reason, confirmed_by, backup_file, details_json, "
        "created_at) VALUES (?,?,?,?,?,?,?,?)",
        (action, entity_type, entity_ref, reason.strip(), confirmed_by or None, backup_file,
         json.dumps(details, ensure_ascii=False, default=str) if details else None, now_iso()))


def change_history(db: Database, entity_ref: str | None = None) -> list[dict]:
    q = "SELECT * FROM change_log" + (" WHERE entity_ref=?" if entity_ref else "") + " ORDER BY change_id DESC"
    return [dict(r) for r in db.repo.execute(q, (entity_ref,) if entity_ref else ())]


def source_usage(db: Database, source_id: int) -> dict:
    """What a permanent delete would remove, and whether past sessions used it."""
    src = db.repo.execute("SELECT * FROM sources WHERE source_id=?", (source_id,)).fetchone()
    if not src:
        raise RepositoryError("Source not found.")
    keys = [r[0] for r in db.repo.execute("SELECT DISTINCT item_key FROM content_items WHERE source_id=?", (source_id,))]
    out = {"title": src["title"], "source_key": src["source_key"],
           "revisions": db.repo.execute("SELECT COUNT(*) FROM source_revisions WHERE source_id=?", (source_id,)).fetchone()[0],
           "items": db.repo.execute("SELECT COUNT(*) FROM content_items WHERE source_id=? AND item_type!='passage'",
                                    (source_id,)).fetchone()[0],
           "passages": db.repo.execute("SELECT COUNT(*) FROM content_items WHERE source_id=? AND item_type='passage'",
                                       (source_id,)).fetchone()[0],
           "mappings": 0, "evidence_uses": 0, "sessions": 0,
           "replaces_others": db.repo.execute("SELECT COUNT(*) FROM sources WHERE superseded_by=?",
                                              (source_id,)).fetchone()[0]}
    if keys:
        q = ",".join("?" * len(keys))
        out["mappings"] = db.repo.execute(f"SELECT COUNT(*) FROM item_mappings WHERE item_key IN ({q})", keys).fetchone()[0]
        sess = set()
        for t in ("math_evidence", "science_evidence"):
            for r in db.student.execute(f"SELECT e.session_id, s.session_ref FROM {t} e LEFT JOIN learning_sessions s "
                                        f"ON s.session_id=e.session_id WHERE e.question_key IN ({q})", keys):
                out["evidence_uses"] += 1
                sess.add(r[1] or r[0])
        # v0.16.6: lessons use the repository as context (examples, book pages), recorded in the retrieval log
        kset = set(keys)
        for ref, sel in db.repo.execute("SELECT session_ref, selected_item_keys FROM retrieval_log"):
            try:
                if kset & set(json.loads(sel or "[]")):
                    sess.add(ref)
            except (TypeError, ValueError):
                continue
        out["sessions"] = len(sess)
    return out


def delete_source(db: Database, paths: Paths, source_id: int, reason: str = "", confirmed_by: str = "",
                  backup_file: str | None = None) -> dict:
    """Permanently delete one uploaded source and everything that belongs only to it:
    its file revisions and stored originals, extracted passages, questions, mark schemes,
    objective mappings, notes, verification history, import runs and flags.

    Other sources are untouched (a source that named this one as its replacement just
    loses that link). Student evidence is kept: each evidence record already holds its own
    copy of the question text and marks, so scores and history do not change."""
    v3 = _has_v3(db)
    if v3 and not (reason or "").strip():
        # v0.12.0: nothing in the master library is removed without a confirmed reason (29 Nov 2026, point 1)
        raise RepositoryError("A reason is required before a source is deleted.")
    usage = source_usage(db, source_id)
    skey = usage["source_key"]
    keys = [r[0] for r in db.repo.execute("SELECT DISTINCT item_key FROM content_items WHERE source_id=?", (source_id,))]
    revs = [r[0] for r in db.repo.execute("SELECT revision_id FROM source_revisions WHERE source_id=?", (source_id,))]
    folder = paths.sources / skey
    kept = None
    if folder.exists():
        # v0.12.0: the original file is kept, not erased: it moves to preserved\deleted-sources
        kept = paths.preserved / "deleted-sources" / f"{skey}-{datetime.now():%Y%m%d-%H%M%S}"
    with db.tx(db.repo):
        if v3:
            log_change(db, "delete_source", "source", skey, reason, confirmed_by, backup_file,
                       {"title": usage["title"], "usage": usage, "item_keys": keys,
                        "original_kept_at": str(kept) if kept else None})
            if keys:
                kq = ",".join("?" * len(keys))
                db.repo.execute(f"DELETE FROM item_links WHERE from_item_key IN ({kq}) OR to_item_key IN ({kq})",
                                keys + keys)
        db.repo.execute("UPDATE sources SET superseded_by=NULL WHERE superseded_by=?", (source_id,))
        if keys:
            q = ",".join("?" * len(keys))
            map_ids = [str(r[0]) for r in db.repo.execute(f"SELECT mapping_id FROM item_mappings WHERE item_key IN ({q})", keys)]
            db.repo.execute(f"DELETE FROM item_mappings WHERE item_key IN ({q})", keys)
            db.repo.execute(f"DELETE FROM notes WHERE entity_type='item' AND entity_ref IN ({q})", keys)
            db.repo.execute(f"DELETE FROM verification_events WHERE entity_type='item' AND entity_id IN ({q})", keys)
            if map_ids:
                mq = ",".join("?" * len(map_ids))
                db.repo.execute(f"DELETE FROM verification_events WHERE entity_type='mapping' AND entity_id IN ({mq})", map_ids)
            db.repo.execute(f"DELETE FROM error_log WHERE entity_ref IN ({q})", keys)
        db.repo.execute("DELETE FROM notes WHERE entity_type='source' AND entity_ref=?", (skey,))
        db.repo.execute("DELETE FROM verification_events WHERE entity_type='source' AND entity_id=?", (skey,))
        db.repo.execute("DELETE FROM error_log WHERE entity_ref=?", (skey,))
        db.repo.execute("DELETE FROM content_items WHERE source_id=?", (source_id,))
        # v0.9.0 knowledge layer: per-revision rows go with the revision (ON DELETE CASCADE);
        # tags and links name things by key, so remove those here.
        _forget_knowledge(db, skey, keys, revs)
        if revs:
            rq = ",".join("?" * len(revs))
            db.repo.execute(f"DELETE FROM import_runs WHERE revision_id IN ({rq})", revs)
            db.repo.execute(f"DELETE FROM upload_records WHERE revision_id IN ({rq})", revs)
        db.repo.execute("DELETE FROM source_revisions WHERE source_id=?", (source_id,))
        db.repo.execute("DELETE FROM sources WHERE source_id=?", (source_id,))
    if kept is not None:
        try:
            kept.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(folder), str(kept))
        except OSError:
            pass
    try:
        db.log_app_event("repository_source_deleted",
                         f"{skey} '{usage['title']}': {usage['items']} items, {usage['passages']} passages, "
                         f"{usage['mappings']} mappings, {usage['revisions']} file revision(s)")
    except Exception:
        pass
    return usage


def _forget_knowledge(db: Database, source_key: str, item_keys: list[str], revision_ids: list[int]) -> None:
    try:
        db.repo.execute("SELECT 1 FROM entity_tags LIMIT 1")
    except sqlite3.OperationalError:
        return                      # repository older than schema v2
    refs = [("source", source_key)] + [("item", k) for k in item_keys] + [("revision", str(r)) for r in revision_ids]
    for etype, ref in refs:
        db.repo.execute("DELETE FROM entity_tags WHERE entity_type=? AND entity_ref=?", (etype, ref))
        db.repo.execute("DELETE FROM kg_edges WHERE (from_type=? AND from_ref=?) OR (to_type=? AND to_ref=?)",
                        (etype, ref, etype, ref))


def add_note(db: Database, entity_type: str, entity_ref: str, text: str, author: str = "", kind: str = "personal") -> None:
    db.repo.execute("INSERT INTO notes(entity_type, entity_ref, author, note_kind, note_text, created_at) VALUES (?,?,?,?,?,?)",
                    (entity_type, entity_ref, author, kind, text, now_iso()))


def notes_for(db: Database, entity_type: str, entity_ref: str) -> list[dict]:
    return [dict(r) for r in db.repo.execute(
        "SELECT * FROM notes WHERE entity_type=? AND entity_ref=? ORDER BY created_at DESC", (entity_type, entity_ref))]


def flag(db: Database, category: str, entity_type: str | None, entity_ref: str | None, session_ref: str | None,
         description: str, impact: str = "low", in_tx: bool = False) -> None:
    db.repo.execute(
        "INSERT INTO error_log(category, entity_type, entity_ref, session_ref, description, impact, created_at) "
        "VALUES (?,?,?,?,?,?,?)", (category, entity_type, entity_ref, session_ref, description, impact, now_iso()))


def error_log(db: Database, status: str | None = "open") -> list[dict]:
    sql = "SELECT * FROM error_log"
    args = []
    if status:
        sql += " WHERE status=?"
        args.append(status)
    sql += " ORDER BY CASE impact WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END, created_at DESC"
    return [dict(r) for r in db.repo.execute(sql, args)]


def resolve_error(db: Database, error_id: int, status: str, notes: str) -> None:
    db.repo.execute("UPDATE error_log SET status=?, resolution_notes=?, resolved_at=? WHERE error_id=?",
                    (status, notes, now_iso(), error_id))


def source_items(db: Database, source_id: int, include_passages: bool = False) -> list[dict]:
    sql = "SELECT * FROM content_items WHERE source_id=? AND is_current=1"
    if not include_passages:
        sql += " AND item_type != 'passage'"
    return [dict(r) for r in db.repo.execute(sql + " ORDER BY item_id", (source_id,))]


def item_mappings(db: Database, item_key: str) -> list[dict]:
    return [dict(r) for r in db.repo.execute(
        "SELECT * FROM item_mappings WHERE item_key=? AND status IN ('proposed','verified') ORDER BY mapping_id",
        (item_key,))]


# ------------------------------------------------------ retrieval for tutoring
def _rank(settings: Settings, source_type: str | None) -> int:
    h = settings.get("source_hierarchy") or []
    return h.index(source_type) if source_type in h else len(h)


def items_for_lo(db: Database, settings: Settings, lo_code: str, item_types=("question", "mark_scheme", "solution",
                                                                            "explanation")) -> list[dict]:
    """Current, non-rejected items mapped to an objective; verified first, then by
    source hierarchy (Decision 28B/51B). Retired/excluded sources are left out."""
    qmarks = ",".join("?" * len(item_types))
    rows = db.repo.execute(
        f"SELECT i.*, m.bloom_level, m.status AS mapping_status, s.title AS source_title, s.source_key, s.edition, "
        f"s.source_type, s.verification_status AS source_verification FROM item_mappings m "
        f"JOIN content_items i ON i.item_key=m.item_key AND i.is_current=1 "
        f"LEFT JOIN sources s ON s.source_id=i.source_id "
        f"WHERE m.lo_code=? AND m.status IN ('proposed','verified') AND i.review_status NOT IN ('rejected','retired') "
        f"AND i.item_type IN ({qmarks}) AND (s.source_id IS NULL OR s.lifecycle_status='active')",
        (lo_code, *item_types)).fetchall()
    items = [dict(r) for r in rows]
    items.sort(key=lambda r: (0 if r["review_status"] == "verified" and r["mapping_status"] == "verified" else 1,
                              _rank(settings, r.get("source_type")), r["item_id"]))
    return items


def linked_mark_scheme(db: Database, item: dict) -> dict | None:
    """v0.15.5: the mark-scheme entry linked to this question (a paper and its separate mark scheme, linked by the
    AI step). Checked links first. None if there is no link or no table for links (older database)."""
    if not item.get("item_key") or not _has_v3(db):
        return None
    r = db.repo.execute(
        "SELECT i.* FROM item_links l JOIN content_items i ON i.item_key=l.to_item_key AND i.is_current=1 "
        "WHERE l.from_item_key=? AND l.link_type='mark_scheme' AND l.status != 'rejected' "
        "AND i.review_status NOT IN ('rejected','retired') "
        "ORDER BY (l.status='verified') DESC, (i.review_status='verified') DESC, i.item_id LIMIT 1",
        (item["item_key"],)).fetchone()
    return dict(r) if r else None


# ------------------------------------------------------- v0.15.5: automatic acceptance and search
AUTO_LEVELS = ("high", "medium")
AUTO_WHO = "auto"


def auto_accept(db: Database, item_keys=None, mapping_ids=None) -> dict:
    """Accept what the AI was confident about (high or medium): items become verified and objective links
    verified - recorded as accepted automatically (route 'auto'), so they can be found and checked again later.
    Low confidence stays in Verify. item_keys / mapping_ids limit it to those; None = everything pending."""
    out = {"items": 0, "mappings": 0}
    q = ("SELECT item_id, item_key, extraction_confidence FROM content_items WHERE is_current=1 "
         "AND review_status='unverified' AND item_type != 'passage' AND extraction_confidence IN ('high','medium')")
    args: list = []
    if item_keys is not None:
        keys = list(item_keys)
        if not keys:
            q += " AND 0"
        else:
            q += f" AND item_key IN ({','.join('?' * len(keys))})"
            args += keys
    ts = now_iso()
    with db.tx(db.repo):
        for r in db.repo.execute(q, args).fetchall():
            db.repo.execute("UPDATE content_items SET review_status='verified', updated_at=? WHERE item_id=?",
                            (ts, r["item_id"]))
            _ver_event(db, "item", r["item_key"], "approved", "auto", AUTO_WHO,
                       f"Accepted automatically: AI confidence {r['extraction_confidence']}")
            out["items"] += 1
        mq = "SELECT mapping_id, confidence FROM item_mappings WHERE status='proposed' AND confidence IN ('high','medium')"
        margs: list = []
        if mapping_ids is not None:
            ids = list(mapping_ids)
            mq += f" AND mapping_id IN ({','.join('?' * len(ids))})" if ids else " AND 0"
            margs += ids
        for m in db.repo.execute(mq, margs).fetchall():
            db.repo.execute("UPDATE item_mappings SET status='verified', reviewed_by=?, reviewed_at=? WHERE mapping_id=?",
                            (AUTO_WHO, ts, m["mapping_id"]))
            _ver_event(db, "mapping", m["mapping_id"], "approved", "auto", AUTO_WHO,
                       f"Accepted automatically: AI confidence {m['confidence']}")
            out["mappings"] += 1
    return out


def pending_confident(db: Database) -> int:
    """Items and links still waiting although the AI was confident (made before automatic acceptance)."""
    a = db.repo.execute("SELECT COUNT(*) FROM content_items WHERE is_current=1 AND review_status='unverified' "
                        "AND item_type != 'passage' AND extraction_confidence IN ('high','medium')").fetchone()[0]
    b = db.repo.execute("SELECT COUNT(*) FROM item_mappings WHERE status='proposed' "
                        "AND confidence IN ('high','medium')").fetchone()[0]
    return a + b


def accepted_automatically(db: Database) -> set[str]:
    """Item keys accepted automatically and not looked at by a person since."""
    rows = db.repo.execute("SELECT entity_id, route FROM verification_events WHERE entity_type='item' "
                           "ORDER BY event_id").fetchall()
    last = {}
    for r in rows:
        last[r["entity_id"]] = r["route"]
    return {k for k, route in last.items() if route == "auto"}


SEARCH_STATUS = {"any": "Any status", "needs_you": "Needs you (low confidence)", "auto": "Accepted automatically",
                 "verified": "Accepted / checked", "unverified": "Not checked", "rejected": "Rejected",
                 "retired": "Set aside"}


def search_items(db: Database, text: str = "", subject: str | None = None, status: str = "any",
                 item_type: str | None = None, limit: int = 300) -> list[dict]:
    """v0.15.5: find any question / mark scheme / guidance, whatever its status - by its ID, words in its text or
    answer, its question number, or its document's title."""
    where = ["i.is_current=1", "i.item_type != 'passage'"]
    args: list = []
    t = (text or "").strip()
    qnum = re.fullmatch(r"(?:q|question\s*)?(\d{1,2})\s*\(?([a-z]{0,4})\)?", t.lower()) if t else None
    if qnum:            # "3", "7a", "7(b)", "Q12": a question number
        where.append("i.question_label = ? AND (? = '' OR lower(coalesce(i.subpart_label,'')) = ?)")
        args += [qnum.group(1), qnum.group(2), qnum.group(2)]
        t = ""
    if t:
        like = f"%{t}%"
        where.append("(i.item_key = ? OR i.item_key LIKE ? OR i.body_text LIKE ? OR i.answer_text LIKE ? "
                     "OR s.title LIKE ? OR s.source_key = ?)")
        args += [t.upper(), like, like, like, like, t.upper()]
    if subject:
        where.append("coalesce(i.subject_code, s.subject_code) = ?")
        args.append(subject)
    if item_type:
        where.append("i.item_type = ?")
        args.append(item_type)
    if status in ("verified", "unverified", "rejected", "retired"):
        where.append("i.review_status = ?")
        args.append(status)
    elif status == "needs_you":
        where.append("i.review_status IN ('unverified','usable') AND coalesce(i.extraction_confidence,'low') "
                     "NOT IN ('high','medium')")
    rows = db.repo.execute(
        "SELECT i.*, s.title AS source_title, s.source_key, (SELECT COUNT(*) FROM item_mappings m WHERE "
        "m.item_key=i.item_key AND m.status IN ('proposed','verified')) AS objectives FROM content_items i "
        "LEFT JOIN sources s ON s.source_id=i.source_id WHERE " + " AND ".join(where)
        + " ORDER BY s.title COLLATE NOCASE, i.item_id LIMIT ?", args + [limit * 4 if status == "auto" else limit]).fetchall()
    out = [dict(r) for r in rows]
    autos = accepted_automatically(db)
    for r in out:
        r["auto"] = r["item_key"] in autos
    if status == "auto":
        out = [r for r in out if r["auto"] and r["review_status"] == "verified"][:limit]
    return out


def item_history(db: Database, item_key: str) -> dict:
    revs = [dict(r) for r in db.repo.execute(
        "SELECT revision_no, item_type, body_text, answer_text, review_status, correction_reason, created_at "
        "FROM content_items WHERE item_key=? ORDER BY revision_no", (item_key,))]
    events = [dict(r) for r in db.repo.execute(
        "SELECT decision, route, reviewer, comment, created_at FROM verification_events WHERE entity_type='item' "
        "AND entity_id=? ORDER BY event_id", (item_key,))]
    changes = change_history(db, item_key) if _has_v3(db) else []
    maps = [dict(r) for r in db.repo.execute(
        "SELECT mapping_id, lo_code, bloom_level, status, confidence, reviewed_by FROM item_mappings WHERE item_key=? "
        "AND status != 'retired' ORDER BY mapping_id", (item_key,))]
    return {"revisions": revs, "events": events, "changes": changes, "mappings": maps}


def bring_back(db: Database, item_id: int, reviewer: str, comment: str = "") -> None:
    """A rejected or set-aside item goes back to 'not checked' (it can be used and checked again)."""
    item = get_item(db, item_id=item_id)
    if not item:
        raise RepositoryError("Item not found.")
    with db.tx(db.repo):
        db.repo.execute("UPDATE content_items SET review_status='unverified', updated_at=? WHERE item_id=?",
                        (now_iso(), item_id))
        _ver_event(db, "item", item["item_key"], "restored", "human", reviewer, comment or "Brought back")


def bundle_mark_scheme(db: Database, item: dict) -> dict | None:
    if not item.get("bundle_key"):
        return linked_mark_scheme(db, item)
    r = db.repo.execute("SELECT * FROM content_items WHERE bundle_key=? AND item_type='mark_scheme' AND is_current=1 "
                        "AND review_status NOT IN ('rejected','retired') ORDER BY item_id LIMIT 1",
                        (item["bundle_key"],)).fetchone()
    return dict(r) if r else linked_mark_scheme(db, item)


def bundle_mark_schemes(db: Database, item: dict) -> list[dict]:
    """v0.16.6: EVERY mark-scheme row for a question (finding 5: only the first row was sent, so multi-part
    questions lost marks). The question's own bundle first, else the separate mark-scheme document's linked rows."""
    rows: list[dict] = []
    if item.get("bundle_key"):
        rows = [dict(r) for r in db.repo.execute(
            "SELECT * FROM content_items WHERE bundle_key=? AND item_type='mark_scheme' AND is_current=1 "
            "AND review_status NOT IN ('rejected','retired') ORDER BY item_id", (item["bundle_key"],))]
    if not rows and item.get("item_key") and _has_v3(db):
        rows = [dict(r) for r in db.repo.execute(
            "SELECT i.* FROM item_links l JOIN content_items i ON i.item_key=l.to_item_key AND i.is_current=1 "
            "WHERE l.from_item_key=? AND l.link_type='mark_scheme' AND l.status != 'rejected' "
            "AND i.review_status NOT IN ('rejected','retired') "
            "ORDER BY (l.status='verified') DESC, i.item_id", (item["item_key"],))]
    return rows


def item_assets_for(db: Database, item_key: str) -> list[dict]:
    """v0.16.6: the diagrams, graphs, tables and equations extracted for an item (finding 1/4: never sent)."""
    try:
        return [dict(r) for r in db.repo.execute(
            "SELECT kind, page_ref, content, content_format, description FROM item_assets WHERE item_key=? "
            "ORDER BY asset_id", (item_key,))]
    except Exception:  # noqa: BLE001 - older database without the table
        return []


def is_authoritative(db: Database, item_key: str, lo_code: str) -> tuple[bool, list[str]]:
    """Decision 60B/142B: verified question, verified mapping to this objective,
    adequate verified rubric/mark scheme, and no open content-quality flag."""
    reasons = []
    item = get_item(db, item_key=item_key)
    if not item:
        return False, ["Item not found in the repository."]
    if item["review_status"] != "verified":
        reasons.append("question not verified")
    if item["content_quality_flag"]:
        reasons.append("content flagged as questionable")
    m = db.repo.execute("SELECT 1 FROM item_mappings WHERE item_key=? AND lo_code=? AND status='verified'",
                        (item_key, lo_code)).fetchone()
    if not m:
        reasons.append("objective mapping not verified")
    ms = bundle_mark_scheme(db, item)
    has_answer = bool(item.get("answer_text")) and item["review_status"] == "verified"
    if not ((ms and ms["review_status"] == "verified") or has_answer):
        reasons.append("no verified mark scheme or answer")
    if item.get("source_id"):
        s = db.repo.execute("SELECT lifecycle_status FROM sources WHERE source_id=?", (item["source_id"],)).fetchone()
        if s and s[0] != "active":
            reasons.append("source retired or excluded")
    return not reasons, reasons


def verified_bloom(db: Database, item_key: str, lo_code: str) -> str | None:
    r = db.repo.execute("SELECT bloom_level FROM item_mappings WHERE item_key=? AND lo_code=? AND status='verified' "
                        "ORDER BY mapping_id DESC LIMIT 1", (item_key, lo_code)).fetchone()
    return r[0] if r else None


def search(db: Database, text: str, subject: str | None = None, role: str | None = None,
           status: str | None = None, limit: int = 200) -> list[dict]:
    """Search filenames, extracted text, objective codes, subject, resource type,
    verification status and version metadata (Decision 31)."""
    text = (text or "").strip()
    args: list = []
    base = ("SELECT i.item_id, i.item_key, i.item_type, i.page_ref, i.question_label, i.subpart_label, i.review_status, "
            "i.revision_no, substr(i.body_text,1,300) AS snippet, s.title, s.source_key, s.subject_code, s.resource_role, "
            "s.edition, s.verification_status AS source_status, r.original_filename "
            "FROM content_items i LEFT JOIN sources s ON s.source_id=i.source_id "
            "LEFT JOIN source_revisions r ON r.revision_id=i.revision_id WHERE i.is_current=1")
    if text:
        ids: set[int] = set()
        if db.fts_available:
            try:
                q = " ".join(f'"{w}"' for w in re.findall(r"\w+", text))
                if q:
                    ids |= {r[0] for r in db.repo.execute("SELECT rowid FROM content_fts WHERE content_fts MATCH ? LIMIT 500", (q,))}
            except Exception:
                pass
        like = f"%{text}%"
        ids |= {r[0] for r in db.repo.execute(
            "SELECT i.item_id FROM content_items i LEFT JOIN sources s ON s.source_id=i.source_id "
            "LEFT JOIN source_revisions r ON r.revision_id=i.revision_id WHERE i.is_current=1 AND "
            "(s.title LIKE ? OR r.original_filename LIKE ? OR s.edition LIKE ? OR i.item_key LIKE ? OR i.body_text LIKE ?)",
            (like, like, like, like, like))}
        ids |= {r[0] for r in db.repo.execute(
            "SELECT i.item_id FROM item_mappings m JOIN content_items i ON i.item_key=m.item_key AND i.is_current=1 "
            "WHERE m.lo_code LIKE ? AND m.status IN ('proposed','verified')", (like,))}
        if not ids:
            return []
        base += f" AND i.item_id IN ({','.join(str(i) for i in ids)})"
    if subject:
        base += " AND (s.subject_code=? OR i.subject_code=?)"
        args += [subject, subject]
    if role:
        base += " AND s.resource_role=?"
        args.append(role)
    if status:
        base += " AND i.review_status=?"
        args.append(status)
    base += f" ORDER BY i.item_type != 'question', i.item_id DESC LIMIT {int(limit)}"
    return [dict(r) for r in db.repo.execute(base, args)]


def log_retrieval(db: Database, session_ref: str, lo_code: str, query: str, keys: list[str]) -> None:
    db.repo.execute("INSERT INTO retrieval_log(session_ref, lo_code, query, selected_item_keys, created_at) "
                    "VALUES (?,?,?,?,?)", (session_ref, lo_code, query, json.dumps(keys), now_iso()))


def record_config_change(db: Database, key: str, prior, new) -> None:
    db.repo.execute("INSERT INTO config_audit(setting_key, prior_value, new_value, changed_at) VALUES (?,?,?,?)",
                    (key, json.dumps(prior, default=str), json.dumps(new, default=str), now_iso()))
