"""Where each document stands in its two steps (v0.15.0, user's choice of 30 Nov 2026):

  AI      the AI takes the questions out and classifies them, part by part (app/core/classify.py)
  Verify  the person checks what the AI proposed (Review > Verification, filtered to the document)

Both steps can be opened at any time, also when done, to run them again."""
from __future__ import annotations

from app.core.batch import PART_CHARS
from app.db.connection import Database


def _parts(lengths: list[int], part_chars: int = PART_CHARS) -> list[tuple[int, int]]:
    """Same split as batch.plan_parts, from the page lengths."""
    parts, start, size = [], 1, 0
    for i, n in enumerate(lengths, start=1):
        if size and size + n > part_chars:
            parts.append((start, i - 1))
            start, size = i, 0
        size += n
    if lengths:
        parts.append((start, len(lengths)))
    return parts


def all_steps(db: Database) -> dict[int, dict]:
    """source_id -> {"ai": {...}, "verify": {...}} for every document, in a few queries."""
    import re
    lengths: dict[int, list[int]] = {}
    for sid, n in db.repo.execute("SELECT source_id, length(coalesce(body_text,'')) + 40 FROM content_items "
                                  "WHERE item_type='passage' AND is_current=1 ORDER BY source_id, item_id"):
        lengths.setdefault(sid, []).append(n)
    done: dict[int, set] = {}
    for sid, ver in db.repo.execute(
            "SELECT sr.source_id, ir.extractor_version FROM import_runs ir JOIN source_revisions sr "
            "ON sr.revision_id=ir.revision_id WHERE sr.is_current=1 AND ir.kind='ai_classify'"):
        m = re.fullmatch(r"classify:v1:p(\d+)-(\d+)", ver or "")
        if m:
            done.setdefault(sid, set()).add((int(m.group(1)), int(m.group(2))))
    # v0.16.4: AI answers pasted with the older paste tools (whole document "paste", or "paste:pA-B") count too;
    # before, such documents showed "AI: pending" / "no text" for ever, however often the JSON was pasted.
    pasted_all: set[int] = set()
    for sid, ver in db.repo.execute(
            "SELECT sr.source_id, ir.extractor_version FROM import_runs ir JOIN source_revisions sr "
            "ON sr.revision_id=ir.revision_id WHERE sr.is_current=1 AND ir.kind='ai_proposals' "
            "AND ir.status IN ('complete','partial')"):
        m = re.fullmatch(r"paste:p(\d+)-(\d+)", ver or "")
        if m:
            done.setdefault(sid, set()).add((int(m.group(1)), int(m.group(2))))
        else:
            pasted_all.add(sid)
    items = dict(db.repo.execute("SELECT source_id, COUNT(*) FROM content_items WHERE is_current=1 "
                                 "AND item_type != 'passage' AND review_status NOT IN ('rejected','retired') "
                                 "GROUP BY source_id").fetchall())
    waiting = dict(db.repo.execute("SELECT source_id, COUNT(*) FROM content_items WHERE is_current=1 "
                                   "AND item_type != 'passage' AND review_status IN ('unverified','usable') "
                                   "GROUP BY source_id").fetchall())
    for sid, n in db.repo.execute(
            "SELECT i.source_id, COUNT(*) FROM item_mappings m JOIN content_items i ON i.item_key=m.item_key "
            "AND i.is_current=1 WHERE m.status='proposed' GROUP BY i.source_id"):
        waiting[sid] = waiting.get(sid, 0) + n
    out = {}
    for (sid,) in db.repo.execute("SELECT source_id FROM sources"):
        parts = _parts(lengths.get(sid, []))
        got = len([p for p in parts if p in done.get(sid, set())])
        if sid in pasted_all or (not parts and (done.get(sid) or items.get(sid))):
            got = len(parts)
            ai = {"state": "done", "label": "AI: done (answer pasted)", "done": True}
        elif not parts:
            ai = {"state": "no_text", "label": "AI: no text", "done": False}
        elif got == len(parts):
            ai = {"state": "done", "label": "AI: done", "done": True}
        elif got:
            ai = {"state": "partly", "label": f"AI: {got} of {len(parts)} parts", "done": False}
        else:
            ai = {"state": "pending", "label": "AI: pending", "done": False}
        n_items, n_wait = int(items.get(sid, 0)), int(waiting.get(sid, 0))
        if not n_items:
            ver = {"state": "nothing", "label": "Verify: nothing yet", "done": False, "waiting": 0}
        elif n_wait:
            ver = {"state": "pending", "label": f"Verify: {n_wait} waiting", "done": False, "waiting": n_wait}
        else:
            ver = {"state": "done", "label": "Verify: done", "done": True, "waiting": 0}
        out[sid] = {"ai": ai | {"parts": len(parts), "parts_done": got}, "verify": ver}
    return out
