"""Preparing documents for the knowledge layer, stage by stage.

The stages that need no AI (v0.9.0):
  pages        page-by-page text, taken from what the import already extracted (no file reading)
  ocr          pages without a text layer are read with Windows' built-in text recognition
  fingerprint  a sketch of the whole text, for spotting duplicates and revised editions
  chunks       search-sized passages with page ranges, indexed for search

Work is split three ways so the window never freezes and the database is only touched on the
main thread:
  plan()     main thread  - which revisions need which stages, with everything compute() needs
  compute()  background   - reading pages, recognition, fingerprints, chunks (no database)
  store()    main thread  - one transaction per document, plus a pipeline_runs row per stage

Each stage records its version. Raising a stage's version later re-runs it (and the stages after
it) for every document, without touching anything else.
"""
from __future__ import annotations

import platform
from dataclasses import dataclass, field
from pathlib import Path

from app.config import Paths
from app.db.connection import Database
from app.knowledge import fingerprint, index, pages

STAGES: list[tuple[str, int]] = [("pages", 1), ("ocr", 1), ("fingerprint", 1), ("chunks", 1)]
STAGE_VERSION = dict(STAGES)
STAGE_NAMES = {"pages": "Page text", "ocr": "Text recognition", "fingerprint": "Fingerprint", "chunks": "Search index"}
DONE = ("complete", "skipped", "partial")


def now_iso() -> str:
    from datetime import datetime
    return datetime.now().isoformat(timespec="seconds")


@dataclass
class Job:
    revision_id: int
    source_id: int
    source_key: str
    title: str
    path: Path | None            # the stored original, when it is still on this computer
    ext: str
    stages: list[str]
    passages: list[str]          # text per page/section from the import, in order
    use_ocr: bool


@dataclass
class Result:
    job: Job
    pages: list[tuple[int, str, str]] = field(default_factory=list)     # (page_no, text, method)
    runs: dict[str, tuple[str, str]] = field(default_factory=dict)      # stage -> (status, details)
    signature: str | None = None
    text_chars: int = 0
    chunks: list[dict] = field(default_factory=list)
    cancelled: bool = False


# ----------------------------------------------------------------- planning
def _last_status(db: Database, revision_id: int, stage: str) -> tuple[str | None, int | None]:
    r = db.repo.execute("SELECT status, stage_version FROM pipeline_runs WHERE revision_id=? AND stage=? "
                        "ORDER BY run_id DESC LIMIT 1", (revision_id, stage)).fetchone()
    return (r["status"], r["stage_version"]) if r else (None, None)


def stages_needed(db: Database, revision_id: int, ocr_available: bool) -> list[str]:
    """Stages still to run for one revision. Once a stage needs running, every later stage does too."""
    names = [s for s, _ in STAGES]
    for i, (stage, version) in enumerate(STAGES):
        status, ver = _last_status(db, revision_id, stage)
        if status is None or ver != version or status in ("failed", "running"):
            return names[i:]
        if status == "waiting":
            if stage == "ocr" and not ocr_available:
                continue          # nothing to do until text recognition is available
            return names[i:]
    return []


def revisions(db: Database) -> list:
    """Current revisions of every source that is not excluded."""
    return db.repo.execute(
        "SELECT r.revision_id, r.source_id, r.stored_path, r.original_retained, r.file_ext, s.source_key, s.title "
        "FROM source_revisions r JOIN sources s ON s.source_id=r.source_id "
        "WHERE r.is_current=1 AND s.lifecycle_status != 'excluded' ORDER BY s.source_id").fetchall()


def plan(db: Database, paths: Paths, ocr_available: bool, limit: int | None = None) -> list[Job]:
    jobs: list[Job] = []
    for r in revisions(db):
        need = stages_needed(db, r["revision_id"], ocr_available)
        if not need:
            continue
        path = None
        if r["stored_path"] and r["original_retained"]:
            p = paths.root / Path(str(r["stored_path"]).replace("\\", "/"))
            path = p if p.exists() else None
        passages = [row[0] or "" for row in db.repo.execute(
            "SELECT body_text FROM content_items WHERE revision_id=? AND item_type='passage' "
            "AND provenance='source_extracted' ORDER BY item_id", (r["revision_id"],))]
        jobs.append(Job(r["revision_id"], r["source_id"], r["source_key"], r["title"], path,
                        (r["file_ext"] or "").lower(), need, passages, ocr_available))
        if limit and len(jobs) >= limit:
            break
    return jobs


# ---------------------------------------------------------------- computing
def compute(job: Job, progress=None, cancel=None) -> Result:
    """Background part. progress(text) reports; cancel() returning True stops between pages."""
    res = Result(job)
    say = progress or (lambda _t: None)
    stop = cancel or (lambda: False)

    # pages: the import's text, one entry per page; a PDF may have more pages than the import found text for
    texts = list(job.passages)
    renderer = None
    if job.ext == ".pdf" and job.path is not None:
        renderer = pages.PdfRenderer(job.path)
        if renderer.ok and renderer.page_count > len(texts):
            texts += [""] * (renderer.page_count - len(texts))
    res.pages = [(i, t, "text" if pages.has_text(t) else "none") for i, t in enumerate(texts, start=1)]
    res.runs["pages"] = ("complete" if res.pages else "skipped",
                         f"{sum(1 for p in res.pages if p[2] == 'text')} of {len(res.pages)} pages have text")

    # ocr
    empty = [p[0] for p in res.pages if p[2] == "none"]
    try:
        if not empty:
            res.runs["ocr"] = ("skipped", "Every page has text")
        elif job.ext != ".pdf":
            res.runs["ocr"] = ("skipped", "Only PDF pages can be read by text recognition")
        elif renderer is None or not renderer.ok:
            res.runs["ocr"] = ("skipped", "The original PDF is not on this computer")
        elif not job.use_ocr:
            from app.knowledge import ocr
            res.runs["ocr"] = ("waiting", f"{len(empty)} page(s) without text. {ocr.status()}")
        else:
            from app.knowledge import ocr
            side = min(pages.RENDER_MAX_SIDE, ocr.max_side())
            read = failed = 0
            by_no = {p[0]: i for i, p in enumerate(res.pages)}
            for n, page_no in enumerate(empty, start=1):
                if stop():
                    res.cancelled = True
                    return res
                say(f"{job.title}: reading page {page_no} ({n} of {len(empty)} without text)")
                try:
                    img = renderer.render(page_no - 1, max_side=side)
                    text = ocr.recognise(img) if img is not None else ""
                except Exception:  # noqa: BLE001 - one bad page must not lose the rest
                    text, failed = "", failed + 1
                if text.strip():
                    res.pages[by_no[page_no]] = (page_no, text, "ocr")
                    read += 1
            status = "complete" if not failed else "partial"
            res.runs["ocr"] = (status, f"{read} of {len(empty)} page(s) read by text recognition"
                                       + (f", {failed} failed" if failed else ""))
    finally:
        if renderer is not None:
            renderer.close()

    if stop():
        res.cancelled = True
        return res
    # fingerprint
    full = "\n".join(p[1] for p in res.pages if p[1])
    res.text_chars = len(full)
    sk = fingerprint.sketch(full)
    res.signature = fingerprint.encode(sk) if sk else None
    res.runs["fingerprint"] = ("complete", f"{len(sk)} hashes") if sk else ("skipped", "No text")

    # chunks
    res.chunks = index.build_chunks(res.pages)
    res.runs["chunks"] = ("complete", f"{len(res.chunks)} passages") if res.chunks else ("skipped", "No text")
    return res


# ------------------------------------------------------------------ storing
def store(db: Database, res: Result) -> dict:
    """Main-thread part: write one document's results in one transaction."""
    job = res.job
    if res.cancelled:
        return {"stored": False}
    ts = now_iso()
    conn = db.repo
    computer = platform.node() or None
    exists = conn.execute("SELECT 1 FROM source_revisions WHERE revision_id=?", (job.revision_id,)).fetchone()
    if not exists:                      # deleted while it was being prepared
        return {"stored": False}
    heading = job.title
    with db.tx(conn):
        conn.execute("DELETE FROM page_texts WHERE revision_id=?", (job.revision_id,))
        conn.executemany(
            "INSERT INTO page_texts(revision_id, page_no, text, method, chars, created_at) VALUES (?,?,?,?,?,?)",
            [(job.revision_id, no, text or "", method, len((text or "").strip()), ts) for no, text, method in res.pages])
        conn.execute("DELETE FROM doc_fingerprints WHERE revision_id=?", (job.revision_id,))
        if res.signature:
            conn.execute("INSERT INTO doc_fingerprints(revision_id, method, signature, text_chars, created_at) "
                         "VALUES (?,?,?,?,?)", (job.revision_id, fingerprint.METHOD, res.signature, res.text_chars, ts))
        conn.execute("DELETE FROM chunks WHERE revision_id=?", (job.revision_id,))
        conn.executemany(
            "INSERT INTO chunks(revision_id, source_id, seq, page_from, page_to, heading, text, has_ocr, created_at, "
            "updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            [(job.revision_id, job.source_id, c["seq"], c["page_from"], c["page_to"], heading, c["text"], c["has_ocr"],
              ts, ts) for c in res.chunks])
        for stage in job.stages:
            status, details = res.runs.get(stage, ("skipped", None))
            conn.execute("INSERT INTO pipeline_runs(revision_id, stage, stage_version, status, computer, worker, "
                         "details, started_at, finished_at) VALUES (?,?,?,?,?,?,?,?,?)",
                         (job.revision_id, stage, STAGE_VERSION[stage], status, computer, "app", details, ts, ts))
    return {"stored": True, "pages": len(res.pages), "ocr": sum(1 for p in res.pages if p[2] == "ocr"),
            "chunks": len(res.chunks)}


def prepare_all(db: Database, paths: Paths, ocr_available: bool | None = None, progress=None) -> dict:
    """Run every pending document now, on this thread (used by tests and checks; the window uses the runner)."""
    if ocr_available is None:
        from app.knowledge import ocr
        ocr_available = ocr.available()
    done = 0
    for job in plan(db, paths, ocr_available):
        store(db, compute(job, progress))
        done += 1
    return {"documents": done}


# ------------------------------------------------------------------ summary
def summary(db: Database) -> dict:
    q = db.repo.execute
    total = len(revisions(db))
    ready = q("SELECT COUNT(DISTINCT c.revision_id) FROM chunks c JOIN source_revisions r ON r.revision_id=c.revision_id "
              "WHERE r.is_current=1").fetchone()[0]
    prepared = q("SELECT COUNT(DISTINCT p.revision_id) FROM pipeline_runs p JOIN source_revisions r "
                 "ON r.revision_id=p.revision_id WHERE r.is_current=1 AND p.stage='chunks'").fetchone()[0]
    pg = q("SELECT COUNT(*) AS n, SUM(method='text') AS t, SUM(method='ocr') AS o, SUM(method='none') AS e "
           "FROM page_texts p JOIN source_revisions r ON r.revision_id=p.revision_id WHERE r.is_current=1").fetchone()
    waiting = q("SELECT COUNT(*) FROM (SELECT revision_id, status, MAX(run_id) FROM pipeline_runs WHERE stage='ocr' "
                "GROUP BY revision_id) WHERE status='waiting'").fetchone()[0]
    return {"documents": total, "prepared": prepared, "searchable": ready, "pages": pg["n"] or 0,
            "pages_text": pg["t"] or 0, "pages_ocr": pg["o"] or 0, "pages_empty": pg["e"] or 0,
            "ocr_waiting": waiting, "chunks": q("SELECT COUNT(*) FROM chunks").fetchone()[0]}
