"""Chunks (search-sized passages with page ranges) and searching them.

Search works on words: the text itself, the document's heading and, once the AI has processed a
document, its summary, keywords and tags. Keywords written by the AI cover other wordings, so no
embedding model is needed (none may be installed on these computers)."""
from __future__ import annotations

import re
from dataclasses import dataclass

from app.db.connection import Database

TARGET_CHARS = 1800
MAX_CHARS = 3000


def build_chunks(pages: list[tuple[int, str, str]], target: int = TARGET_CHARS, limit: int = MAX_CHARS) -> list[dict]:
    """pages: (page_no, text, method). Consecutive pages are joined until about `target` characters;
    a page longer than `limit` is split at paragraph or sentence breaks. Pages without text are skipped."""
    out: list[dict] = []
    buf: list[str] = []
    start = end = None
    ocr = False

    def flush():
        nonlocal buf, start, end, ocr
        if buf:
            out.append({"page_from": start, "page_to": end, "text": "\n\n".join(buf).strip(), "has_ocr": int(ocr)})
        buf, start, end, ocr = [], None, None, False

    for no, text, method in pages:
        text = (text or "").strip()
        if not text:
            continue
        pieces = _split(text, limit) if len(text) > limit else [text]
        for piece in pieces:
            size = sum(len(b) for b in buf)
            if buf and (size + len(piece) > limit or size >= target):
                flush()
            if start is None:
                start = no
            end = no
            buf.append(piece)
            ocr = ocr or method == "ocr"
            if len(piece) >= target:
                flush()
    flush()
    for i, c in enumerate(out, start=1):
        c["seq"] = i
    return out


def _split(text: str, limit: int) -> list[str]:
    parts = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    out: list[str] = []
    cur = ""
    for p in parts:
        while len(p) > limit:                       # one huge paragraph: cut at a sentence end
            cut = max(p.rfind(". ", 0, limit), p.rfind("\n", 0, limit))
            cut = cut + 1 if cut > limit // 3 else limit
            if cur:
                out.append(cur)
                cur = ""
            out.append(p[:cut].strip())
            p = p[cut:].strip()
        if cur and len(cur) + len(p) + 2 > limit:
            out.append(cur)
            cur = p
        else:
            cur = f"{cur}\n\n{p}" if cur else p
    if cur:
        out.append(cur)
    return out


@dataclass
class Hit:
    chunk_id: int
    source_id: int
    source_key: str
    title: str
    subject_code: str | None
    resource_role: str
    page_from: int | None
    page_to: int | None
    snippet: str
    stored_path: str | None

    @property
    def pages(self) -> str:
        if self.page_from is None:
            return ""
        paged = (self.stored_path or "").lower().endswith((".pdf", ".pptx"))
        one, many = ("p.", "pp.") if paged else ("section", "sections")
        return f"{one} {self.page_from}" if self.page_from == self.page_to else f"{many} {self.page_from}-{self.page_to}"


_TOKEN = re.compile(r"[\w][\w'-]*", re.UNICODE)


def _terms(query: str) -> list[str]:
    return [t.replace('"', "") for t in _TOKEN.findall(query or "") if len(t) > 1 or t.isdigit()][:12]


def search(db: Database, query: str, limit: int = 40, subject: str | None = None) -> list[Hit]:
    """Chunks matching all the words (falling back to any of them), best first."""
    terms = _terms(query)
    if not terms:
        return []
    base = ("SELECT c.chunk_id, c.source_id, s.source_key, s.title, s.subject_code, s.resource_role, c.page_from, "
            "c.page_to, r.stored_path, {snip} AS snip FROM {frm} JOIN sources s ON s.source_id=c.source_id "
            "JOIN source_revisions r ON r.revision_id=c.revision_id "
            "WHERE r.is_current=1 AND s.lifecycle_status != 'excluded' {where} {subj} ORDER BY {order} LIMIT ?")
    subj = "AND s.subject_code=?" if subject else ""
    rows = []
    if db.knowledge_fts:
        for joiner in (" ", " OR "):
            match = joiner.join(f'"{t}"*' if len(t) >= 4 else f'"{t}"' for t in terms)
            sql = base.format(snip="snippet(chunk_fts, 1, '', '', ' ... ', 16)",
                              frm="chunk_fts JOIN chunks c ON c.chunk_id = chunk_fts.rowid",
                              where="AND chunk_fts MATCH ?", subj=subj,
                              order="bm25(chunk_fts, 4.0, 1.0, 2.0, 3.0, 3.0)")
            args = [match] + ([subject] if subject else []) + [limit]
            try:
                rows = db.repo.execute(sql, args).fetchall()
            except Exception:  # noqa: BLE001 - an odd query must never break the page
                rows = []
            if rows or len(terms) == 1:
                break
    else:
        like = " AND ".join("(c.text LIKE ? OR c.heading LIKE ? OR c.keywords LIKE ?)" for _ in terms)
        sql = base.format(snip="substr(c.text, 1, 220)", frm="chunks c", where=f"AND {like}", subj=subj,
                          order="c.source_id, c.seq")
        args = [v for t in terms for v in (f"%{t}%",) * 3] + ([subject] if subject else []) + [limit]
        rows = db.repo.execute(sql, args).fetchall()
    return [Hit(r["chunk_id"], r["source_id"], r["source_key"], r["title"], r["subject_code"], r["resource_role"],
                r["page_from"], r["page_to"], " ".join((r["snip"] or "").split()), r["stored_path"]) for r in rows]


def chunk_text(db: Database, chunk_id: int) -> str:
    row = db.repo.execute("SELECT text FROM chunks WHERE chunk_id=?", (chunk_id,)).fetchone()
    return row[0] if row else ""
