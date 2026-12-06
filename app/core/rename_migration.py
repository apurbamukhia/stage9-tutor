"""Release R (6 Dec 2026): the data folders were renamed with the products.

  before                      after
  %LOCALAPPDATA%\\Stage9Tutor   %LOCALAPPDATA%\\CamJr          (learner app)
  %LOCALAPPDATA%\\Stage9Studio  %LOCALAPPDATA%\\CamJrStudio    (Studio)
  %APPDATA%\\<old>\\location.json  -> %APPDATA%\\<new>\\location.json   (a folder the owner chose)

On the first start the data is COPIED to the new name; the old folder is only ever read, never changed or
deleted, so the owner can go back and delete it after checking. The copy is built in a temporary sibling folder
("CamJr.copying"), checked (every database passes SQLite's integrity check and has the same number of rows in
every table; every other file has the same size), and only then renamed into place. A copy that was interrupted
or failed never looks like real data, and when anything goes wrong the app keeps using the old folder this time.

A data folder the owner chose themselves (a pointer file exists) is not copied at all: it stays where it is and
only the small pointer file is carried over. This module has no Qt dependency so it can be tested directly."""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

from app.config import default_root_for, pointer_file_for

MARKER = "migrated_from.json"
SKIP_NAMES = {"app.lock"}                 # the open-copy lock is never carried over
SKIP_SUFFIXES = ("-wal", "-shm", ".partial")
SPACE_MARGIN = 200 * 1024 * 1024


class MigrationError(Exception):
    pass


@dataclass
class Result:
    status: str                 # none | pointer_copied | copied | failed
    old: Path | None = None     # the folder the data came from (or still is in, when failed)
    new: Path | None = None
    error: str = ""
    files: int = 0
    size: int = 0


def has_data(folder: Path) -> bool:
    return (folder / "repository.db").exists() or (folder / "student.db").exists()


def _skipped(path: Path) -> bool:
    return path.name in SKIP_NAMES or path.name.endswith(SKIP_SUFFIXES)


def _is_top_database(path: Path, root: Path) -> bool:
    return path.suffix == ".db" and path.parent == root


def plan(app_id: str, legacy_id: str) -> tuple[str, Path | None, Path | None]:
    """What release R must do on this computer: ("none"|"pointer"|"copy", old folder, new folder)."""
    if os.environ.get("CAMJR_DATA_DIR") or os.environ.get("STAGE9_DATA_DIR"):
        return "none", None, None                      # tests and the build checks choose their own folder
    new_pointer, old_pointer = pointer_file_for(app_id), pointer_file_for(legacy_id)
    if new_pointer.exists():
        return "none", None, None                      # already moved, or set up fresh under the new name
    if old_pointer.exists():
        return "pointer", old_pointer, new_pointer
    old, new = default_root_for(legacy_id), default_root_for(app_id)
    if has_data(old) and not has_data(new):
        return "copy", old, new
    return "none", None, None


def total_size(folder: Path) -> int:
    n = 0
    for p in folder.rglob("*"):
        if p.is_file() and not _skipped(p):
            try:
                n += p.stat().st_size
            except OSError:
                pass
    return n


def _copy_database(src: Path, dest: Path) -> None:
    s = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    d = sqlite3.connect(str(dest))
    try:
        s.backup(d)
    finally:
        d.close()
        s.close()


def _tables(con: sqlite3.Connection) -> list[str]:
    return [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
                                      "ORDER BY name")]


def verify_database(src: Path, copy: Path) -> None:
    s = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    c = sqlite3.connect(f"file:{copy}?mode=ro", uri=True)
    try:
        if c.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise MigrationError(f"{copy.name}: the copy failed SQLite's integrity check")
        ts, tc = _tables(s), _tables(c)
        if ts != tc:
            raise MigrationError(f"{copy.name}: the copy has different tables")
        for t in ts:
            q = f'SELECT COUNT(*) FROM "{t}"'
            if s.execute(q).fetchone()[0] != c.execute(q).fetchone()[0]:
                raise MigrationError(f"{copy.name}: table {t} has a different number of rows in the copy")
    finally:
        c.close()
        s.close()


def copy_data_folder(src: Path, dest: Path, progress: Callable[[str], None] | None = None) -> Result:
    """Copy src into a new folder dest (which must not hold data), verified. Never writes to src."""
    src, dest = Path(src), Path(dest)
    say = progress or (lambda _t: None)
    need = total_size(src)
    dest.parent.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(dest.parent).free
    if free < need + SPACE_MARGIN:
        raise MigrationError(f"There is not enough free space on this drive: {need / 1e9:.1f} GB are needed to copy "
                             f"the data, {free / 1e9:.1f} GB are free.")
    tmp = dest.with_name(dest.name + ".copying")
    if tmp.exists():
        shutil.rmtree(tmp)                             # only ever our own unfinished copy
    tmp.mkdir()
    files = 0
    try:
        for p in sorted(src.rglob("*")):
            if _skipped(p):
                continue
            rel = p.relative_to(src)
            target = tmp / rel
            if p.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            if files % 25 == 0:
                say(f"Copying {rel.parts[0]} ({files} files so far)")
            if _is_top_database(p, src):
                say(f"Copying {p.name}")
                _copy_database(p, target)
            else:
                shutil.copy2(p, target)
            files += 1
        say("Checking the copy")
        for p in sorted(src.rglob("*")):
            if _skipped(p) or p.is_dir():
                continue
            rel = p.relative_to(src)
            c = tmp / rel
            if not c.exists():
                raise MigrationError(f"{rel} is missing from the copy")
            if _is_top_database(p, src):
                verify_database(p, c)
            elif c.stat().st_size != p.stat().st_size:
                raise MigrationError(f"{rel} has a different size in the copy")
        (tmp / MARKER).write_text(json.dumps({"from": str(src), "at": datetime.now().isoformat(timespec="seconds"),
                                              "files": files, "size": need}, indent=1), encoding="utf-8")
        if dest.exists():                              # an empty folder left by an earlier start: keep it, aside
            dest.rename(dest.with_name(f"{dest.name}.unused-{time.strftime('%Y%m%d-%H%M%S')}"))
        os.replace(tmp, dest)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return Result("copied", src, dest, files=files, size=need)


def pointer_target(pointer: Path) -> Path | None:
    try:
        d = json.loads(pointer.read_text(encoding="utf-8")).get("data_dir")
        return Path(d) if d else None
    except (OSError, ValueError):
        return None


def carry_pointer(old_pointer: Path, new_pointer: Path) -> Result:
    """A folder the owner chose stays where it is; only the pointer to it gets the new name."""
    new_pointer.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(old_pointer, new_pointer)
    where = pointer_target(new_pointer)
    return Result("pointer_copied", where, where)


def migrate(app_id: str, legacy_id: str, progress: Callable[[str], None] | None = None) -> Result:
    """Do whatever release R needs on this computer. Safe to call on every start (a no-op once done)."""
    what, old, new = plan(app_id, legacy_id)
    if what == "none":
        return Result("none")
    try:
        if what == "pointer":
            return carry_pointer(old, new)
        return copy_data_folder(old, new, progress)
    except Exception as exc:  # noqa: BLE001 - whatever the reason, the old folder stays in use
        if what == "pointer":
            where = pointer_target(old)
            return Result("failed", where, where, error=str(exc))
        return Result("failed", old, new, error=str(exc))
