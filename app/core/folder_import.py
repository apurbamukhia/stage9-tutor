"""Import a whole folder, and put missing originals back (v0.15.4, user's requests of 1 Dec 2026).

One scan of a folder and all its subfolders (for Google Drive: the Drive app's folder on this computer). Each
PDF is recognised by its contents (SHA-256), never by its name:

  restore   the library has this exact file, but its copy on this computer is missing -> it is put back where
            the card expects it (nothing else changes; the change log records where it was found)
  skip      the library already has this exact file -> nothing to do (running the import again adds nothing)
  import    a file the library does not have yet -> imported like any other, with guessed details
  twin      the same file appears twice in the folder -> only the first one is used

scan() only reads files (background thread); plan() reads the database; restore() and import_list() act.
"""
from __future__ import annotations

import hashlib
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from app.config import Paths
from app.core import repository
from app.db.connection import Database

EXTS = {".pdf"}          # the user asked for PDFs


@dataclass
class Found:
    path: Path
    rel: str
    sha256: str
    size: int


@dataclass
class Restore:
    found: Found
    revision_id: int
    source_id: int
    source_key: str
    title: str
    revision_no: int
    stored_path: str | None


@dataclass
class FolderPlan:
    folder: Path
    restore: list[Restore] = field(default_factory=list)
    imports: list[Found] = field(default_factory=list)
    skipped: list[tuple[Found, str]] = field(default_factory=list)       # (file, title it belongs to)
    twins: list[Found] = field(default_factory=list)
    unreadable: list[tuple[str, str]] = field(default_factory=list)
    still_missing: list[str] = field(default_factory=list)              # cards whose file was not in the folder


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def scan(folder: str | Path, progress=None) -> tuple[list[Found], list[tuple[str, str]]]:
    """Background: every PDF in the folder and its subfolders, with its fingerprint. Reads only."""
    folder = Path(folder)
    files = sorted(p for p in folder.rglob("*") if p.is_file() and p.suffix.lower() in EXTS
                   and not p.name.startswith(("~$", ".")))
    found, bad = [], []
    for i, p in enumerate(files, start=1):
        if progress:
            progress(f"Reading file {i} of {len(files)}: {p.name}")
        try:
            found.append(Found(p, str(p.relative_to(folder)), _sha256(p), p.stat().st_size))
        except OSError as exc:            # e.g. a Drive file that could not be downloaded
            bad.append((str(p.relative_to(folder)), str(exc)))
    return found, bad


def _local(paths: Paths, stored_path: str | None) -> bool:
    return bool(stored_path) and (paths.root / Path(str(stored_path).replace("\\", "/"))).exists()


def plan(db: Database, paths: Paths, folder: str | Path, found: list[Found],
         unreadable: list[tuple[str, str]] | None = None) -> FolderPlan:
    pl = FolderPlan(Path(folder), unreadable=list(unreadable or []))
    revs: dict[str, list] = {}
    for r in db.repo.execute(
            "SELECT v.revision_id, v.source_id, v.revision_no, v.stored_path, v.file_hash, s.source_key, s.title "
            "FROM source_revisions v JOIN sources s ON s.source_id=v.source_id"):
        revs.setdefault(r["file_hash"], []).append(dict(r))
    seen: set[str] = set()
    for f in found:
        if f.sha256 in seen:
            pl.twins.append(f)
            continue
        seen.add(f.sha256)
        mine = revs.get(f.sha256)
        if not mine:
            pl.imports.append(f)
            continue
        missing = [r for r in mine if not _local(paths, r["stored_path"])]
        for r in missing:
            pl.restore.append(Restore(f, r["revision_id"], r["source_id"], r["source_key"], r["title"],
                                      r["revision_no"], r["stored_path"]))
        if not missing:
            pl.skipped.append((f, mine[0]["title"]))
    restored = {r.revision_id for r in pl.restore}
    for r in db.repo.execute(
            "SELECT v.revision_id, v.stored_path, s.title FROM source_revisions v JOIN sources s "
            "ON s.source_id=v.source_id WHERE v.is_current=1 AND s.lifecycle_status='active'"):
        if r["revision_id"] not in restored and not _local(paths, r["stored_path"]):
            pl.still_missing.append(r["title"])
    return pl


def restore(db: Database, paths: Paths, pl: FolderPlan, by: str = "") -> int:
    """Copy each found file back to where its card expects it. Never overwrites an existing file."""
    n = 0
    for r in pl.restore:
        rel = r.stored_path or str(Path("sources") / r.source_key / f"r{r.revision_no}_{r.found.path.name}")
        dest = paths.root / Path(str(rel).replace("\\", "/"))
        if dest.exists():
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(r.found.path, dest)
        with db.tx(db.repo):
            if not r.stored_path:
                db.repo.execute("UPDATE source_revisions SET stored_path=?, original_retained=1 WHERE revision_id=?",
                                (str(dest.relative_to(paths.root)), r.revision_id))
            repository.log_change(db, "restore_original", "source", r.source_key,
                                  f"Missing original found in {pl.folder} ({r.found.rel}) and put back", by,
                                  details={"revision_id": r.revision_id, "file": r.found.rel})
        n += 1
    return n


def import_list(pl: FolderPlan) -> list[tuple[Path, dict]]:
    """(path, meta) for each new file: details guessed from its name and folder names; the original is kept."""
    from app.core.batch import guess_meta
    out = []
    for f in pl.imports:
        meta = guess_meta(f.rel.replace("\\", "/"))
        meta["title"] = f.path.stem
        meta["retain_original"] = True
        out.append((f.path, meta))
    return out
