"""Cards with no text and no work done (v0.15.3, user's request of 30 Nov 2026).

A card is listed only if nothing has been processed for it (no questions or mark-scheme entries, no AI step) and
no text was found when it was imported. Each one gets a plain reason:

  no_file   no text, no scan reading and no original file anywhere - nothing can be done with it
  scan      a scanned PDF (pictures of pages): the file is here, Windows can still read it
  read      a scanned PDF already read by Windows - ready for its AI step

Removing goes through repository.delete_source (backup first, original kept in preserved\\, reason in the change
log). Processed documents are never listed here."""
from __future__ import annotations

from app.config import Paths
from app.core import repository
from app.core.attachments import locate_original
from app.db.connection import Database

KINDS = {
    "no_file": "No text and no original file anywhere - nothing can be done with it.",
    "scan": "Scanned pages (pictures, no text). The file is here: Windows can read it - press Read scans now.",
    "read": "Scanned pages already read by Windows - ready for its AI step. Keep it.",
}


def empty_documents(db: Database, paths: Paths, settings=None) -> list[dict]:
    items = dict(db.repo.execute("SELECT source_id, COUNT(*) FROM content_items WHERE item_type != 'passage' "
                                 "GROUP BY source_id").fetchall())
    runs = dict(db.repo.execute(
        "SELECT sr.source_id, COUNT(*) FROM import_runs ir JOIN source_revisions sr ON sr.revision_id=ir.revision_id "
        "WHERE ir.kind IN ('ai_proposals','ai_classify') GROUP BY sr.source_id").fetchall())
    text = dict(db.repo.execute("SELECT source_id, SUM(length(trim(coalesce(body_text,'')))) FROM content_items "
                                "WHERE item_type='passage' AND is_current=1 GROUP BY source_id").fetchall())
    try:
        ocr = dict(db.repo.execute("SELECT v.source_id, SUM(t.chars) FROM page_texts t JOIN source_revisions v "
                                   "ON v.revision_id=t.revision_id AND v.is_current=1 WHERE t.method='ocr' "
                                   "GROUP BY v.source_id").fetchall())
    except Exception:  # noqa: BLE001
        ocr = {}
    out = []
    for r in db.repo.execute(
            "SELECT s.source_id, s.source_key, s.title, s.subject_code, v.stored_path, v.file_hash, v.original_filename "
            "FROM sources s LEFT JOIN source_revisions v ON v.source_id=s.source_id AND v.is_current=1 "
            "ORDER BY s.title COLLATE NOCASE"):
        sid = r["source_id"]
        if items.get(sid) or runs.get(sid) or (text.get(sid) or 0) > 20:
            continue
        if (ocr.get(sid) or 0) > 20:
            kind = "read"
        elif locate_original(paths, r["stored_path"], r["file_hash"], db, settings):
            kind = "scan"
        else:
            kind = "no_file"
        out.append({**dict(r), "kind": kind, "why": KINDS[kind]})
    return out


def remove(db: Database, paths: Paths, source_ids: list[int], backup_file: str | None, by: str = "") -> int:
    """Remove the given empty cards. Re-checks each one first: a card that has work by now is skipped."""
    still = {d["source_id"]: d for d in empty_documents(db, paths)}
    n = 0
    for sid in source_ids:
        d = still.get(sid)
        if not d:
            continue
        repository.delete_source(db, paths, sid, reason=f"Empty card removed in Library > Repository > Empty cards: "
                                                        f"{KINDS[d['kind']]}", confirmed_by=by,
                                 backup_file=backup_file)
        n += 1
    return n
