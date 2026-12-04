"""Suspected duplicate documents and what to do about them (v0.15.0, user's request of 30 Nov 2026).

Imports never refuse a file any more; instead this module finds pairs that may be the same document:
  identical file   the same bytes (any version)
  same text        near-identical extracted text (the Knowledge fingerprints, >= 90 % shared)
  same name        the same title or original file name, ignoring case, spaces and punctuation

The person compares the two originals and decides:
  same      one copy is deleted - always the one with no processed work. RULE (not an option): a processed
            document (questions taken out or AI step done) is never deleted here. If both are processed,
            both stay. Deleting goes through repository.delete_source: backup first, original kept in
            preserved\\, reason in the change log.
  not same  remembered (decisions table), so the pair is not shown again; the person can rename either.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from app.config import Paths
from app.core import repository
from app.db.connection import Database, now_iso

SIMILAR = 0.90
KIND = "duplicate_pair"


@dataclass
class Doc:
    source_id: int
    source_key: str
    title: str
    subject: str | None
    filename: str | None
    stored_path: str | None
    file_hash: str | None
    imported_at: str | None
    items: int
    ai_runs: int
    lifecycle: str

    @property
    def processed(self) -> bool:
        return self.items > 0 or self.ai_runs > 0


@dataclass
class Pair:
    a: Doc
    b: Doc
    reasons: list[str]
    similarity: float | None = None

    @property
    def key(self) -> str:
        return pair_key(self.a.source_key, self.b.source_key)

    def keeper(self) -> Doc | None:
        """Which copy stays if they are the same: the processed one; if neither is processed, the first imported.
        None when both are processed (both stay)."""
        if self.a.processed and self.b.processed:
            return None
        if self.a.processed != self.b.processed:
            return self.a if self.a.processed else self.b
        return self.a if (self.a.source_id < self.b.source_id) else self.b

    def to_delete(self) -> Doc | None:
        k = self.keeper()
        return None if k is None else (self.b if k is self.a else self.a)


def pair_key(k1: str, k2: str) -> str:
    return "|".join(sorted((k1, k2)))


def _norm(s: str | None) -> str:
    s = re.sub(r"\.[a-z0-9]{2,4}$", "", (s or "").lower())        # file extension
    return re.sub(r"[^a-z0-9]+", "", s)


def documents(db: Database) -> list[Doc]:
    items = dict(db.repo.execute("SELECT source_id, COUNT(DISTINCT item_key) FROM content_items "
                                 "WHERE item_type != 'passage' GROUP BY source_id").fetchall())
    runs = dict(db.repo.execute(
        "SELECT sr.source_id, COUNT(*) FROM import_runs ir JOIN source_revisions sr ON sr.revision_id=ir.revision_id "
        "WHERE ir.kind IN ('ai_proposals','ai_classify') GROUP BY sr.source_id").fetchall())
    out = []
    for r in db.repo.execute(
            "SELECT s.source_id, s.source_key, s.title, s.subject_code, s.lifecycle_status, v.original_filename, "
            "v.stored_path, v.file_hash, v.imported_at FROM sources s LEFT JOIN source_revisions v "
            "ON v.source_id=s.source_id AND v.is_current=1 ORDER BY s.source_id"):
        out.append(Doc(r["source_id"], r["source_key"], r["title"] or "(untitled)", r["subject_code"],
                       r["original_filename"], r["stored_path"], r["file_hash"], r["imported_at"],
                       int(items.get(r["source_id"], 0)), int(runs.get(r["source_id"], 0)), r["lifecycle_status"]))
    return out


def _dismissed(db: Database) -> set[str]:
    return {r[0] for r in db.repo.execute("SELECT entity_ref FROM decisions WHERE kind=? AND status='decided'", (KIND,))}


def similar_pairs(sigs: list[tuple[int, list[int]]], threshold: float = SIMILAR) -> list[tuple[int, int, float]]:
    """v0.16.4: documents whose fingerprints say "same text". Comparing every document with every other took
    seconds with a few hundred documents (and ran each time Studio's Cockpit opened), so only pairs that share
    enough fingerprint hashes are compared. The filter cannot drop a real match: similarity >= threshold needs
    at least threshold x min(K, larger sketch) shared hashes."""
    from app.knowledge import fingerprint as fp
    sets = [(sid, set(sig)) for sid, sig in sigs if sig]
    postings: dict[int, list[int]] = {}
    for i, (_sid, hs) in enumerate(sets):
        for h in hs:
            postings.setdefault(h, []).append(i)
    out = []
    for i, (x, sx) in enumerate(sets):
        shared: dict[int, int] = {}
        for h in sx:
            for j in postings[h]:
                if j > i:
                    shared[j] = shared.get(j, 0) + 1
        for j, n in shared.items():
            y, sy = sets[j]
            if n < threshold * min(fp.K, max(len(sx), len(sy))):
                continue
            sim = fp.similarity(sigs_by_set(sx), sigs_by_set(sy))
            if sim >= threshold:
                out.append((x, y, sim))
    return out


def sigs_by_set(s: set[int]) -> list[int]:
    return sorted(s)


def find_pairs(db: Database) -> list[Pair]:
    docs = documents(db)
    by_id = {d.source_id: d for d in docs}
    found: dict[tuple[int, int], Pair] = {}

    def add(x: Doc, y: Doc, reason: str, sim: float | None = None):
        a, b = (x, y) if x.source_id < y.source_id else (y, x)
        p = found.setdefault((a.source_id, b.source_id), Pair(a, b, []))
        if reason not in p.reasons:
            p.reasons.append(reason)
        if sim is not None:
            p.similarity = max(p.similarity or 0, sim)

    # identical bytes, in any version
    hashes: dict[str, set[int]] = {}
    for h, sid in db.repo.execute("SELECT file_hash, source_id FROM source_revisions"):
        hashes.setdefault(h, set()).add(sid)
    for ids in hashes.values():
        ids = sorted(i for i in ids if i in by_id)
        for i, x in enumerate(ids):
            for y in ids[i + 1:]:
                add(by_id[x], by_id[y], "identical file")
    # same title or file name
    names: dict[str, set[int]] = {}
    for d in docs:
        for n in {_norm(d.title), _norm(d.filename)}:
            if len(n) >= 6:
                names.setdefault(n, set()).add(d.source_id)
    for ids in names.values():
        ids = sorted(ids)
        for i, x in enumerate(ids):
            for y in ids[i + 1:]:
                add(by_id[x], by_id[y], "same name")
    # near-identical text (fingerprints are made by Library > Knowledge's preparation)
    try:
        from app.knowledge import fingerprint as fp
        sigs = [(r["source_id"], fp.decode(r["signature"])) for r in db.repo.execute(
            "SELECT v.source_id, f.signature FROM doc_fingerprints f JOIN source_revisions v "
            "ON v.revision_id=f.revision_id WHERE v.is_current=1 AND f.text_chars > 200")]
    except Exception:  # noqa: BLE001 - no fingerprints yet
        sigs = []
    for x, y, s in similar_pairs(sigs):
        if x in by_id and y in by_id:
            add(by_id[x], by_id[y], "same text", s)
    gone = _dismissed(db)
    pairs = [p for p in found.values() if p.key not in gone]
    order = {"identical file": 0, "same text": 1, "same name": 2}
    return sorted(pairs, key=lambda p: (min(order[r] for r in p.reasons), p.a.title.lower()))


def resolve_same(db: Database, paths: Paths, pair: Pair, backup_file: str | None, by: str = "") -> Doc:
    """They are the same document: delete the copy with no processed work. Returns the deleted Doc."""
    victim = pair.to_delete()
    if victim is None:
        raise repository.RepositoryError("Both copies have processed work, so both stay.")
    current = {d.source_id: d for d in documents(db)}
    if victim.source_id not in current or current[victim.source_id].processed:
        raise repository.RepositoryError("That copy has processed work now, so it stays. Refresh the list.")
    keeper = pair.a if victim is pair.b else pair.b
    repository.delete_source(db, paths, victim.source_id,
                             reason=f"Duplicate of '{keeper.title}' ({keeper.source_key}) - confirmed by comparing "
                                    "both in Library > Duplicates; the copy without processed work was removed",
                             confirmed_by=by, backup_file=backup_file)
    return victim


def mark_not_same(db: Database, pair: Pair, by: str = "") -> None:
    db.repo.execute(
        "INSERT INTO decisions(kind, entity_type, entity_ref, question, analysis, status, choice, decided_by, decided_at, "
        "created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (KIND, "source_pair", pair.key, f"Are '{pair.a.title}' and '{pair.b.title}' the same document?",
         json.dumps({"reasons": pair.reasons, "similarity": pair.similarity}), "decided", "not_same", by or None,
         now_iso(), now_iso()))


def original(paths: Paths, doc: Doc, db: Database | None = None, settings=None) -> Path | None:
    """The file to show for a document (v0.15.2): this computer's copy; else the shared Drive folder's copy;
    else any identical copy (same bytes) of another document in the library."""
    from app.core.attachments import locate_original
    return locate_original(paths, doc.stored_path, doc.file_hash, db, settings)
