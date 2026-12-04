"""v0.16.3: data for Kagay Jr Studio's command center (app/web/studio.js).

Cockpit, Triage, Vault and Curriculum read everything from the Studio's own repository: the syllabus-point
coverage (app.core.coverage), the per-document steps (app.core.workflow), the verification queue, duplicate
pairs and the knowledge layer. Nothing here uses AI. Results are plain dicts for the page.
"""
from __future__ import annotations

from app.config import SUBJECTS
from app.core import coverage, curriculum, repository

SUBJECT_NAMES = {c: n for c, n, _ in SUBJECTS}
TRIAGE_LIMIT = 300                 # the queue shows the most important first; enough for a sitting


def _steps(db) -> dict:
    from app.core import workflow
    return workflow.all_steps(db)


def _active_sources(db) -> list[dict]:
    return repository.list_sources(db, None, None, None, "active", None)


_PAIRS_CACHE: dict = {}


def _pairs_key(db) -> tuple:
    """Changes whenever anything find_pairs looks at changes (documents, files, fingerprints, work, decisions)."""
    q = db.repo.execute
    return (id(db.repo),
            tuple(q("SELECT COUNT(*), MAX(updated_at) FROM sources").fetchone()),
            tuple(q("SELECT COUNT(*), MAX(revision_id), SUM(is_current) FROM source_revisions").fetchone()),
            tuple(q("SELECT COUNT(*), MAX(created_at) FROM doc_fingerprints").fetchone()),
            tuple(q("SELECT COUNT(*), MAX(item_id) FROM content_items").fetchone()),
            tuple(q("SELECT COUNT(*) FROM import_runs").fetchone()),
            tuple(q("SELECT COUNT(*), MAX(decision_id) FROM decisions").fetchone()))


def _pairs(db) -> list:
    """v0.16.4: duplicate pairs are worked out once and reused until the library changes (opening the Cockpit
    or Triage used to compare every document with every other one each time)."""
    from app.core import duplicates
    try:
        key = _pairs_key(db)
        if _PAIRS_CACHE.get("key") != key:
            _PAIRS_CACHE.update(key=key, pairs=duplicates.find_pairs(db))
        return _PAIRS_CACHE["pairs"]
    except Exception:  # noqa: BLE001 - a broken pair must not hide the whole screen
        return []


def _knowledge(db) -> dict:
    from app.knowledge import pipeline
    try:
        return pipeline.summary(db)
    except Exception:  # noqa: BLE001
        return {"documents": 0, "searchable": 0, "pages": 0, "pages_text": 0, "pages_ocr": 0, "pages_empty": 0}


def pipeline(ctx) -> dict:
    db = ctx.db
    srcs = _active_sources(db)
    steps = _steps(db)
    ai = [steps.get(s["source_id"], {}).get("ai", {}).get("state") for s in srcs]
    q = db.repo.execute                     # v0.16.4: counted in SQL; the full queue is only built for Triage
    items = q("SELECT COUNT(*), COALESCE(SUM(extraction_uncertain != 0), 0) FROM content_items WHERE is_current=1 "
              "AND review_status IN ('unverified','usable') AND item_type != 'passage'").fetchone()
    maps = q("SELECT COUNT(*), COALESCE(SUM(m.confidence IS NOT 'high'), 0) FROM item_mappings m LEFT JOIN content_items i "
             "ON i.item_key=m.item_key AND i.is_current=1 WHERE m.status='proposed'").fetchone()
    pre = q("SELECT COUNT(*), COALESCE(SUM(source_evidence IS NULL OR source_evidence=''), 0) FROM lo_prerequisites "
            "WHERE status='proposed'").fetchone()
    return {
        "docs": len(srcs),
        "ai_pending": sum(1 for a in ai if a in ("pending", "partly")),
        "ai_done": sum(1 for a in ai if a == "done"),
        "ai_total": sum(1 for a in ai if a != "no_text"),
        "no_text": sum(1 for a in ai if a == "no_text"),
        "verify": items[0] + maps[0] + pre[0],
        "low_confidence": items[1] + maps[1] + pre[1],
        "duplicates": len(_pairs(db)),
        "knowledge": _knowledge(db),
    }


def cockpit(ctx) -> dict:
    db = ctx.db
    subjects, gaps = [], []
    for t in coverage.overview(db):
        cells = [{"code": p.lo_code, "short": p.short, "state": p.state, "strand": p.strand} for p in t.points]
        subjects.append({"code": t.code, "name": t.name, "total": t.total, "pct": t.covered_pct,
                         "ready": t.n("ready"), "thin": t.n("thin"), "empty": t.n("empty"),
                         "docs": t.documents, "to_check": t.to_check, "cells": cells})
        gaps += [{"subject": t.code, "code": p.lo_code, "short": p.short} for p in t.points if p.state == "empty"]
    return {"subjects": subjects, "gaps": gaps[:6], "empty_total": len(gaps), "pipeline": pipeline(ctx)}


# ---------------------------------------------------------------------------------------------- triage
def triage(ctx) -> dict:
    """The decisions waiting: verification (most important first), duplicate pairs, documents without text."""
    db = ctx.db
    out = []
    queue = repository.verification_queue(db)
    for q in queue[:TRIAGE_LIMIT]:
        out.append({"id": f"v:{q['kind']}:{q['id']}", "type": "verify", "kind": q["kind"], "title": q["title"],
                    "subtitle": (q.get("detail") or "")[:120], "source": q.get("source") or "",
                    "priority": q["priority"], "confidence": q.get("confidence") or "",
                    "uncertain": bool(q.get("uncertain"))})
    for p in _pairs(db):
        out.append({"id": f"d:{p.key}", "type": "duplicates", "title": p.a.title,
                    "subtitle": f"{', '.join(p.reasons)} · {p.a.items} items vs {p.b.items} items",
                    "match": round(100 * p.similarity) if p.similarity is not None else None})
    steps = _steps(db)
    for s in _active_sources(db):
        if steps.get(s["source_id"], {}).get("ai", {}).get("state") == "no_text":
            out.append({"id": f"e:{s['source_id']}", "type": "errors", "title": s["title"],
                        "subtitle": f"No readable text · {s.get('page_count') or '?'} pages · {s['source_key']}"})
    return {"items": out, "counts": {"verify": len(queue), "duplicates": sum(1 for x in out if x["type"] == "duplicates"),
                                     "errors": sum(1 for x in out if x["type"] == "errors")},
            "shown_verify": min(len(queue), TRIAGE_LIMIT)}


def _objective(db, code: str | None) -> dict:
    o = curriculum.objective(db, lo_code=code) if code else None
    return {"code": code or "", "text": (o or {}).get("lo_text") or "Not in the curriculum",
            "strand": (o or {}).get("topic_name") or ""}


def triage_detail(ctx, tid: str) -> dict:
    db = ctx.db
    typ, _, rest = tid.partition(":")
    if typ == "v":
        kind, _, sid = rest.partition(":")
        i = int(sid)
        if kind == "item":
            it = repository.get_item(db, item_id=i) or {}
            src = db.repo.execute("SELECT title, source_key FROM sources WHERE source_id=?",
                                  (it.get("source_id"),)).fetchone() if it else None
            maps = repository.item_mappings(db, it["item_key"]) if it else []
            return {"type": "verify", "kind": "item", "id": tid, "key": it.get("item_key"),
                    "item_type": (it.get("item_type") or "").replace("_", " "),
                    "label": f"{it.get('question_label') or ''}{it.get('subpart_label') or ''}",
                    "text": it.get("body_text") or "", "answer": it.get("answer_text") or "",
                    "marks": it.get("max_marks"), "page": it.get("page_ref") or "",
                    "source": src["title"] if src else "", "confidence": it.get("extraction_confidence") or "",
                    "uncertain": bool(it.get("extraction_uncertain")),
                    "objectives": [dict(_objective(db, m["lo_code"]), bloom=m.get("bloom_level") or "",
                                        status=m["status"]) for m in maps]}
        if kind == "mapping":
            m = db.repo.execute("SELECT * FROM item_mappings WHERE mapping_id=?", (i,)).fetchone()
            m = dict(m) if m else {}
            it = repository.get_item(db, item_key=m.get("item_key")) if m else None
            return {"type": "verify", "kind": "mapping", "id": tid, "key": m.get("item_key"),
                    "text": (it or {}).get("body_text") or "", "item_type": ((it or {}).get("item_type") or "").replace("_", " "),
                    "objective": _objective(db, m.get("lo_code")), "bloom": m.get("bloom_level") or "",
                    "rationale": m.get("rationale") or "", "evidence": m.get("source_evidence") or "",
                    "confidence": m.get("confidence") or ""}
        p = db.repo.execute("SELECT * FROM lo_prerequisites WHERE prereq_id=?", (i,)).fetchone()
        p = dict(p) if p else {}
        return {"type": "verify", "kind": "prerequisite", "id": tid,
                "before": _objective(db, p.get("prerequisite_lo_code")), "after": _objective(db, p.get("lo_code")),
                "rationale": p.get("rationale") or "", "evidence": p.get("source_evidence") or "",
                "confidence": p.get("confidence") or ""}
    if typ == "d":
        pair = _find_pair(db, rest)
        if not pair:
            return {"type": "gone", "id": tid}

        def doc(d):
            return {"title": d.title, "key": d.source_key, "subject": SUBJECT_NAMES.get(d.subject or "", d.subject or ""),
                    "items": d.items, "ai_runs": d.ai_runs, "imported": (d.imported_at or "")[:10],
                    "file": d.filename or ""}
        keeper = pair.keeper()
        return {"type": "duplicates", "id": tid, "reasons": pair.reasons,
                "match": round(100 * pair.similarity) if pair.similarity is not None else None,
                "a": doc(pair.a), "b": doc(pair.b), "keeper": keeper.source_key if keeper else None}
    if typ == "e":
        s = db.repo.execute("SELECT s.*, r.page_count, r.pages_with_text, r.original_filename FROM sources s "
                            "LEFT JOIN source_revisions r ON r.source_id=s.source_id AND r.is_current=1 "
                            "WHERE s.source_id=?", (int(rest),)).fetchone()
        if not s:
            return {"type": "gone", "id": tid}
        return {"type": "errors", "id": tid, "source_id": s["source_id"], "title": s["title"], "key": s["source_key"],
                "subject": SUBJECT_NAMES.get(s["subject_code"] or "", s["subject_code"] or ""),
                "pages": s["page_count"], "pages_text": s["pages_with_text"], "file": s["original_filename"] or ""}
    return {"type": "gone", "id": tid}


def _find_pair(db, key: str):
    return next((p for p in _pairs(db) if p.key == key), None)


def triage_decide(ctx, tid: str, action: str, note: str = "") -> dict:
    """approve / reject for verification; not_same for duplicates. Correct and Same document need a dialog,
    which the window opens (see webshell)."""
    db = ctx.db
    who = ctx.settings.get("display_name") or "Studio"
    typ, _, rest = tid.partition(":")
    if typ == "v" and action in ("approve", "reject"):
        kind, _, sid = rest.partition(":")
        fn = {"item": repository.review_item, "mapping": repository.review_mapping,
              "prerequisite": repository.review_prerequisite}[kind]
        fn(db, int(sid), action, who, note.strip())
        return {"done": True}
    if typ == "d" and action == "not_same":
        from app.core import duplicates
        pair = _find_pair(db, rest)
        if pair:
            duplicates.mark_not_same(db, pair, who)
        return {"done": True}
    raise repository.RepositoryError(f"'{action}' can't be done here.")


# ---------------------------------------------------------------------------------------------- vault
def vault_files(ctx, subject: str | None = None, query: str = "") -> dict:
    db = ctx.db
    steps = _steps(db)
    rows = []
    for s in repository.list_sources(db, subject or None, None, None, "active", (query or "").strip() or None):
        st = steps.get(s["source_id"], {})
        ai, ver = st.get("ai", {}), st.get("verify", {})
        rows.append({"source_id": s["source_id"], "key": s["source_key"], "title": s["title"],
                     "subject": s["subject_code"] or "", "kind": coverage.KIND_NAMES[coverage.kind_of(
                         s["source_type"], s["resource_role"])], "type": (s["source_type"] or "").replace("_", " "),
                     "pages": s.get("page_count") or 0, "pages_text": s.get("pages_with_text") or 0,
                     "items": s.get("item_count") or 0, "ai": ai.get("state", ""), "ai_label": ai.get("label", ""),
                     "verify": ver.get("state", ""), "verify_label": ver.get("label", "")})
    k = _knowledge(db)
    return {"rows": rows, "knowledge": k}


def vault_items(ctx, subject: str | None = None, query: str = "") -> dict:
    rows = repository.search_items(ctx.db, query or "", subject or None, "any", None, 200)
    return {"rows": [{"key": r["item_key"], "type": (r["item_type"] or "").replace("_", " "),
                      "q": f"{r.get('question_label') or ''}{r.get('subpart_label') or ''}",
                      "status": r.get("review_status") or "", "confidence": r.get("extraction_confidence") or "",
                      "doc": r.get("source_title") or r.get("title") or "", "text": (r.get("body_text") or "")[:220],
                      "subject": r.get("subject_code") or ""} for r in rows]}


def vault_search(ctx, subject: str | None = None, query: str = "") -> dict:
    from app.knowledge import index
    q = (query or "").strip()
    if not q:
        return {"rows": [], "empty": True}
    hits = index.search(ctx.db, q, 40, subject or None)
    return {"rows": [{"source_id": h.source_id, "title": h.title, "subject": h.subject_code or "",
                      "pages": (f"p. {h.page_from}" + (f"-{h.page_to}" if h.page_to and h.page_to != h.page_from else ""))
                      if h.page_from else "", "snippet": highlight(h.snippet, q)} for h in hits]}


def highlight(text: str, query: str) -> str:
    """Escaped snippet with the searched words marked (safe to put into the page as HTML)."""
    import html
    import re
    out = html.escape(text or "")
    words = sorted({w for w in re.findall(r"\w{2,}", query or "")}, key=len, reverse=True)
    if words:
        pat = re.compile("((?:" + "|".join(re.escape(html.escape(w)) for w in words) + r")\w*)", re.IGNORECASE)
        out = pat.sub(r"<mark>\1</mark>", out)
    return out


def inspector(ctx, source_id: int) -> dict:
    db = ctx.db
    s = next((r for r in repository.list_sources(db, None, None, None, None, None) if r["source_id"] == source_id), None)
    if not s:
        return {"gone": True}
    st = _steps(db).get(source_id, {})
    counts = dict(db.repo.execute("SELECT item_type, COUNT(*) FROM content_items WHERE source_id=? AND is_current=1 "
                                  "AND item_type!='passage' AND review_status NOT IN ('rejected','retired') "
                                  "GROUP BY item_type", (source_id,)).fetchall())
    return {"source_id": source_id, "key": s["source_key"], "title": s["title"],
            "subject": SUBJECT_NAMES.get(s["subject_code"] or "", s["subject_code"] or ""),
            "type": (s["source_type"] or "").replace("_", " "), "series": s.get("series") or "",
            "file": s.get("original_filename") or "", "pages": s.get("page_count") or 0,
            "pages_text": s.get("pages_with_text") or 0, "items": s.get("item_count") or 0,
            "by_type": {k.replace("_", " "): v for k, v in counts.items()},
            "ai": st.get("ai", {}).get("label", ""), "verify": st.get("verify", {}).get("label", ""),
            "ai_state": st.get("ai", {}).get("state", "")}


# ---------------------------------------------------------------------------------------------- curriculum
def curriculum_matrix(ctx, subject: str | None = None) -> dict:
    groups = []
    for t in coverage.overview(ctx.db):
        if subject and subject != t.code:
            continue
        cur = None
        for p in t.points:
            if cur is None or cur["strand"] != p.strand:
                cur = {"subject": t.code, "subject_name": t.name, "strand": p.strand or "Other", "items": []}
                groups.append(cur)
            cur["items"].append({"code": p.lo_code, "text": p.lo_text, "state": p.state,
                                 "textbook": p.count("textbook"), "workbook": p.count("workbook"),
                                 "papers": len(p.paper_questions), "ms": p.with_mark_scheme,
                                 "to_check": p.to_check, "gaps": p.gaps})
    total = sum(len(g["items"]) for g in groups)
    return {"groups": groups, "total": total}


def point(ctx, code: str) -> dict:
    found = next(((t.code, p) for t in coverage.overview(ctx.db) for p in t.points if p.lo_code == code), None)
    if found is None:
        return {"gone": True}
    subj, card = found
    return {"code": code, "text": card.lo_text, "strand": card.strand, "state": card.state, "gaps": card.gaps,
            "links": [{"kind": coverage.KIND_NAMES[x.kind], "doc": x.source_title, "page": x.page_ref or "",
                       "what": x.label, "checked": x.checked, "key": x.item_key,
                       "ms": (x.has_mark_scheme if (x.kind == "paper" and x.item_type == "question") else None)}
                      for x in card.links], "subject": subj}


# ------------------------------------------------------------------------------------------ viewer
VIEW_MAX_PAGES = 4                 # pages shown for one item; the AI's page reference rarely spans more


def link_view(ctx, key: str, code: str | None = None) -> dict:
    """v0.16.4: exactly what is linked - the item's own text, its answer / linked mark scheme, how it is linked
    to the syllabus point, and which pages of the original it comes from (the page pictures are fetched one by
    one with page_image, so the drawer opens at once)."""
    from app.core.attachments import parse_pages
    db = ctx.db
    it = repository.get_item(db, item_key=key)
    if not it:
        return {"gone": True}
    src = db.repo.execute(
        "SELECT s.title, s.source_key, s.subject_code, s.source_type, s.resource_role, v.stored_path, v.file_hash, "
        "v.original_filename, v.page_count FROM sources s LEFT JOIN source_revisions v ON v.source_id=s.source_id "
        "AND v.is_current=1 WHERE s.source_id=?", (it["source_id"],)).fetchone()
    src = dict(src) if src else {}
    link = None
    if code:
        r = db.repo.execute("SELECT status, bloom_level, rationale, source_evidence, confidence FROM item_mappings "
                            "WHERE item_key=? AND lo_code=? ORDER BY mapping_id DESC LIMIT 1", (key, code)).fetchone()
        link = dict(r) if r else None
    ms = None
    if it.get("item_type") == "question":
        try:
            m = repository.linked_mark_scheme(db, it)
        except Exception:  # noqa: BLE001
            m = None
        if m:
            ms = {"key": m.get("item_key"), "text": m.get("body_text") or "", "answer": m.get("answer_text") or "",
                  "page": m.get("page_ref") or ""}
    printed = parse_pages(it.get("page_ref"))[:VIEW_MAX_PAGES]
    why, pages, how = "", [], ""
    f = _item_file(ctx, it)
    if f is None:
        why = "The original file is not on this computer (or in the shared folder)."
    elif f.suffix.lower() != ".pdf":
        why = f"The original is a {f.suffix.lstrip('.').upper()} file, so pages cannot be shown."
    else:
        pages, how = find_pages(db, it, printed, _pdf_page_count(f))
        if not pages:
            why = ("The AI did not record a page for this item, and its text was not found on any page."
                   if not printed else
                   f"The AI wrote page {it.get('page_ref')} (the number printed in the book). That page could not be "
                   "found in this file - it may be a different part of the book.")
    return {"key": key, "type": (it.get("item_type") or "").replace("_", " "),
            "label": f"{it.get('question_label') or ''}{it.get('subpart_label') or ''}",
            "text": it.get("body_text") or "", "answer": it.get("answer_text") or "",
            "marks": it.get("marks_available"), "status": it.get("review_status") or "",
            "confidence": it.get("extraction_confidence") or "", "page_ref": it.get("page_ref") or "",
            "doc": src.get("title") or "", "doc_key": src.get("source_key") or "",
            "kind": coverage.KIND_NAMES[coverage.kind_of(src.get("source_type"), src.get("resource_role"))]
            if src else "", "source_id": it["source_id"],
            "link": link, "ms": ms, "pages": [] if why else pages, "how": how, "why": why}


def _pdf_page_count(f) -> int:
    from app.knowledge import pages as pdfpages
    rd = pdfpages.PdfRenderer(f)
    try:
        return rd.page_count if rd.ok else 0
    finally:
        rd.close()


def _page_texts(db, it: dict) -> list[tuple[int, str]]:
    """(page in the file, text) for the item's document: text recognition / page text first, else the import's
    passages (one per page, in order)."""
    rev = it.get("revision_id")
    if rev is None:
        r = db.repo.execute("SELECT revision_id FROM source_revisions WHERE source_id=? AND is_current=1",
                            (it.get("source_id"),)).fetchone()
        rev = r[0] if r else None
    out: list[tuple[int, str]] = []
    if rev is not None:
        try:
            out = [(r[0], r[1] or "") for r in db.repo.execute(
                "SELECT page_no, text FROM page_texts WHERE revision_id=? ORDER BY page_no", (rev,))]
        except Exception:  # noqa: BLE001 - older database
            out = []
    if not any(t.strip() for _, t in out):
        rows = db.repo.execute("SELECT body_text FROM content_items WHERE source_id=? AND item_type='passage' "
                               "AND is_current=1 ORDER BY item_id", (it.get("source_id"),)).fetchall()
        out = [(i, r[0] or "") for i, r in enumerate(rows, start=1)]
    return out


def _words(text: str) -> list[str]:
    import re
    return re.findall(r"[a-z0-9]+", (text or "").lower())


def _printed_number(text: str) -> int | None:
    """The page number printed on a page: a line that is only a number, near the top or bottom."""
    import re
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    for ln in lines[:3] + lines[-3:]:
        if re.fullmatch(r"(?:page\s*)?\d{1,4}", ln, re.IGNORECASE):
            return int(re.findall(r"\d+", ln)[0])
    return None


def find_pages(db, it: dict, printed: list[int], page_count: int) -> tuple[list[int], str]:
    """v0.16.4: which pages of THIS file show the item. The AI usually writes the number printed in the book
    ("p. 21"), which is not the page's place in the file when the file is a chapter or starts with covers.
    1) the page whose text holds the item's own words; 2) the page whose printed number matches; 3) the AI's
    number as a position in the file, only if nothing on the pages says otherwise."""
    texts = _page_texts(db, it)
    # 1) the item's words
    words = _words(it.get("body_text"))
    if len(words) >= 4:
        n = 5 if len(words) >= 8 else len(words)
        grams = {" ".join(words[i:i + n]) for i in range(len(words) - n + 1)}
        scores = []
        for page, text in texts:
            w = _words(text)
            have = {" ".join(w[i:i + n]) for i in range(len(w) - n + 1)}
            hit = len(grams & have)
            if hit:
                scores.append((hit, page))
        if scores:
            best = max(scores)[0]
            if best >= max(1, len(grams) // 4):
                found = sorted(p for h, p in scores if h * 2 >= best)[:VIEW_MAX_PAGES]
                return [p for p in found if 1 <= p <= page_count] or found, "found by its text"
    if not printed:
        return [], ""
    # 2) printed page numbers on the pages
    nums = {}
    for page, text in texts:
        k = _printed_number(text)
        if k is not None:
            nums.setdefault(k, page)
    hit = [nums[p] for p in printed if p in nums]
    if hit:
        return hit, "found by the page number printed on it"
    if nums:
        from collections import Counter
        offset, votes = Counter(k - page for k, page in nums.items()).most_common(1)[0]
        if votes >= 2:
            got = [p - offset for p in printed if 1 <= p - offset <= page_count]
            if got:
                return got, "worked out from the page numbers printed in this file"
    # 3) the AI's number as a position in the file
    got = [p for p in printed if 1 <= p <= page_count]
    return got, ("page number as written by the AI" if got else "")


def _item_file(ctx, it: dict):
    """The original file an item was taken from: its own revision's file, else the document's current one."""
    from app.core.attachments import locate_original
    for sql, arg in (("SELECT stored_path, file_hash FROM source_revisions WHERE revision_id=?", it.get("revision_id")),
                     ("SELECT stored_path, file_hash FROM source_revisions WHERE source_id=? AND is_current=1",
                      it.get("source_id"))):
        if arg is None:
            continue
        r = ctx.db.repo.execute(sql, (arg,)).fetchone()
        if r:
            f = locate_original(ctx.paths, r["stored_path"], r["file_hash"], ctx.db, getattr(ctx, "settings", None))
            if f is not None:
                return f
    return None


def page_image(ctx, key: str, page: int, max_side: int = 1500) -> dict:
    """One page of an item's original PDF as a JPEG data URL (only that page, never the whole file)."""
    import base64
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from app.knowledge import pages as pdfpages
    it = repository.get_item(ctx.db, item_key=key)
    if not it:
        return {"error": "Item not found."}
    f = _item_file(ctx, it)
    if f is None or f.suffix.lower() != ".pdf":
        return {"error": "The original PDF is not on this computer."}
    rd = pdfpages.PdfRenderer(f)
    try:
        if not rd.ok:
            return {"error": "The original PDF could not be opened."}
        if not 1 <= int(page) <= rd.page_count:
            return {"error": f"Page {page} is beyond the end of the file ({rd.page_count} pages)."}
        img = rd.render(int(page) - 1, max_side=max_side)
        if img is None:
            return {"error": f"Page {page} could not be drawn."}
        buf = QByteArray()
        dev = QBuffer(buf)
        dev.open(QIODevice.WriteOnly)
        img.convertToFormat(img.Format.Format_RGB888).save(dev, "JPG", 82)
        dev.close()
        return {"page": int(page), "of": rd.page_count,
                "src": "data:image/jpeg;base64," + base64.b64encode(bytes(buf.data())).decode("ascii")}
    finally:
        rd.close()
