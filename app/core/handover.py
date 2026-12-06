"""v0.11.0: CamJr Studio's first start - take over the library from CamJr on the same computer.

CamJr Studio keeps its data in its own folder (CamJrStudio; Stage9Studio before release R). The first time it starts with an empty
folder, it looks for CamJr's data on this computer and offers to copy it: both databases, the
stored originals, the settings and the Google connection. The Tutor folder is only read, never changed.
Databases are copied with SQLite's backup function, so the copy is consistent."""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import sys
from pathlib import Path

from app.edition import LEGACY_TUTOR_ID, TUTOR_ID

COPY_FILES = ("settings.json", "google_client.json", "google_token.bin")
COPY_DIRS = ("sources",)
DATABASES = ("repository.db", "student.db")


def tutor_data_dir() -> Path | None:
    """CamJr's data folder on this computer (its chosen location, else the default), if it has data. Since release R
    the folder is called CamJr; a learner app that has not been started since the rename still has Stage9Tutor."""
    candidates = []
    for app_id in (TUTOR_ID, LEGACY_TUTOR_ID):
        if sys.platform.startswith("win"):
            roaming = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
            local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
            pointer = Path(roaming) / app_id / "location.json"
            default = Path(local) / app_id
        else:
            pointer = Path.home() / ".config" / app_id / "location.json"
            default = Path.home() / ".local" / "share" / app_id
        try:
            if pointer.exists():
                d = json.loads(pointer.read_text(encoding="utf-8")).get("data_dir")
                if d:
                    candidates.append(Path(d))
        except (OSError, ValueError):
            pass
        candidates.append(default)
    for c in candidates:
        if (c / "repository.db").exists() and (c / "student.db").exists():
            return c
    return None


def summary(src: Path) -> dict:
    """What would be copied: number of sources and their size, for the question shown to the owner."""
    out = {"sources": 0, "items": 0, "size": 0}
    try:
        con = sqlite3.connect(f"file:{src / 'repository.db'}?mode=ro", uri=True)
        try:
            out["sources"] = con.execute("SELECT COUNT(*) FROM sources").fetchone()[0]
            out["items"] = con.execute("SELECT COUNT(*) FROM content_items WHERE item_type != 'passage'").fetchone()[0]
        finally:
            con.close()
    except sqlite3.Error:
        pass
    for p in (src / "sources").rglob("*") if (src / "sources").exists() else []:
        if p.is_file():
            out["size"] += p.stat().st_size
    return out


def copy_library(src: Path, dest: Path, progress=None) -> dict:
    """Copy CamJr's library into CamJr Studio's (empty) data folder. Never writes to src."""
    src, dest = Path(src), Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    say = progress or (lambda _t: None)
    for name in DATABASES:
        say(f"Copying {name}")
        s = sqlite3.connect(f"file:{src / name}?mode=ro", uri=True)
        tmp = dest / (name + ".partial")
        if tmp.exists():
            tmp.unlink()
        d = sqlite3.connect(str(tmp))
        try:
            s.backup(d)
        finally:
            d.close()
            s.close()
        os.replace(tmp, dest / name)
    for name in COPY_DIRS:
        if (src / name).exists():
            say(f"Copying {name}")
            shutil.copytree(src / name, dest / name, dirs_exist_ok=True)
    for name in COPY_FILES:
        if (src / name).exists():
            shutil.copy2(src / name, dest / name)
    files = sum(1 for p in (dest / "sources").rglob("*") if p.is_file()) if (dest / "sources").exists() else 0
    (dest / "handover.json").write_text(json.dumps({"from": str(src), "files": files}), encoding="utf-8")
    return {"files": files}
