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


def _pairs(db) -> list:
    from app.core import duplicates
    try:
        return duplicates.find_pairs(db)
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
    queue = repository.verification_queue(db)
    return {
        "docs": len(srcs),
        "ai_pending": sum(1 for a in ai if a in ("pending", "partly")),
        "ai_done": sum(1 for a in ai if a == "done"),
        "ai_total": sum(1 for a in ai if a != "no_text"),
        "no_text": sum(1 for a in ai if a == "no_text"),
        "verify": len(queue),
        "low_confidence": sum(1 for q in queue if q.get("uncertain")),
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
