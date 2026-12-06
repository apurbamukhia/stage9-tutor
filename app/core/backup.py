"""Backups and restore (Decisions v1.8-v1.10, 22B, 23A, 170B, 191B).

* A backup is an ordinary (unencrypted) .zip holding consistent copies of both
  databases, settings and a manifest of SHA-256 hashes.
* Automatic backups run daily when the app is open; the last 14 successful
  automatic backups are kept. Manual backups are kept until deleted.
* Retention never deletes the only valid recovery point; newer backups are
  verified as readable before older ones are removed.
* Restore verifies the chosen backup, takes a safety backup of the current
  data, then replaces it; the result is integrity-checked.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import tempfile
import zipfile
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from app.config import APP_VERSION, Paths, Settings
from app.db.connection import Database, integrity_check, now_iso
from app.logging_setup import get_logger

KINDS = ("auto", "manual", "pre-restore", "pre-migration", "pre-delete", "pre-update", "pre-content")


# Release R renamed the backup files from stage9-backup-... to camjr-backup-...; older ones are still listed and kept.
PREFIX = "camjr-backup-"
LEGACY_PREFIX = "stage9-backup-"

class BackupError(Exception):
    pass


@dataclass
class BackupInfo:
    path: Path
    kind: str
    created_at: str
    demo: bool
    valid: bool | None = None
    message: str = ""


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _copy_db(src_conn: sqlite3.Connection | None, src_path: Path, dest: Path) -> None:
    """Consistent snapshot using the SQLite online backup API."""
    if src_conn is not None:
        out = sqlite3.connect(str(dest))
        try:
            src_conn.backup(out)
        finally:
            out.close()
    else:
        conn = sqlite3.connect(str(src_path))
        out = sqlite3.connect(str(dest))
        try:
            conn.backup(out)
        finally:
            out.close()
            conn.close()


def create_backup(db: Database, paths: Paths, settings: Settings, kind: str = "manual",
                  dest_dir: Path | None = None, include_sources: bool = False) -> Path:
    if kind not in KINDS:
        raise BackupError(f"Unknown backup kind {kind}")
    dest_dir = Path(dest_dir) if dest_dir else paths.backups
    try:
        dest_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise BackupError(f"The backup folder {dest_dir} is not available ({exc.strerror or exc}).")
    if not dest_dir.exists():
        raise BackupError(f"The backup folder {dest_dir} is not available.")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    name = f"{PREFIX}{stamp}-{kind}{'-demo' if db.demo else ''}.zip"
    target = dest_dir / name
    n = 1
    while target.exists():
        target = dest_dir / name.replace(".zip", f"-{n}.zip")
        n += 1
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        files = {}
        for label, conn, p in (("repository.db", db.repo, db.repo_path), ("student.db", db.student, db.student_path)):
            if conn is None and not p.exists():
                continue
            out = td / label
            _copy_db(conn, p, out)
            ok, msg = integrity_check(out)
            if not ok:
                raise BackupError(f"The {label} snapshot failed its integrity check: {msg}")
            files[label] = out
        if paths.settings.exists():
            shutil.copy2(paths.settings, td / "settings.json")
            files["settings.json"] = td / "settings.json"
        manifest = {
            "app_version": APP_VERSION, "created_at": now_iso(), "kind": kind, "demo": db.demo,
            "schema": {"repository": _uv(files.get("repository.db")), "student": _uv(files.get("student.db"))},
            "files": {k: _sha(v) for k, v in files.items()}, "includes_sources": include_sources,
        }
        tmp_zip = td / "out.zip"
        with zipfile.ZipFile(tmp_zip, "w", zipfile.ZIP_DEFLATED) as z:
            for k, v in files.items():
                z.write(v, k)
            if include_sources and paths.sources.exists():
                for f in paths.sources.rglob("*"):
                    if f.is_file():
                        z.write(f, "sources/" + str(f.relative_to(paths.sources)).replace("\\", "/"))
            z.writestr("manifest.json", json.dumps(manifest, indent=2))
        shutil.move(str(tmp_zip), str(target))
    ok, msg = verify_backup(target)
    if not ok:
        target.unlink(missing_ok=True)
        raise BackupError(f"The new backup could not be verified: {msg}")
    get_logger().info("Backup created: %s", target)
    return target


def _uv(p: Path | None) -> int | None:
    if not p:
        return None
    c = sqlite3.connect(str(p))
    try:
        return c.execute("PRAGMA user_version").fetchone()[0]
    finally:
        c.close()


def read_manifest(path: Path) -> dict:
    with zipfile.ZipFile(path) as z:
        return json.loads(z.read("manifest.json"))


def verify_backup(path: Path) -> tuple[bool, str]:
    """Readable zip, manifest present, hashes match, databases pass integrity checks."""
    try:
        with zipfile.ZipFile(path) as z:
            manifest = json.loads(z.read("manifest.json"))
            if "student.db" not in manifest.get("files", {}):
                return False, "The backup does not contain student data."
            with tempfile.TemporaryDirectory() as td:
                for name, digest in manifest["files"].items():
                    z.extract(name, td)
                    p = Path(td) / name
                    if _sha(p) != digest:
                        return False, f"{name} does not match its recorded checksum."
                    if name.endswith(".db"):
                        ok, msg = integrity_check(p)
                        if not ok:
                            return False, f"{name}: {msg}"
    except (zipfile.BadZipFile, KeyError, OSError, ValueError) as exc:
        return False, f"The file is not a readable backup ({exc})."
    return True, "Backup is readable and complete."


def list_backups(paths: Paths, settings: Settings, verify: bool = False) -> list[BackupInfo]:
    dirs = [paths.backups]
    ext = (settings.get("backup") or {}).get("external_dir")
    if ext:
        dirs.append(Path(ext))
    out = []
    for d in dirs:
        if not d.exists():
            continue
        for f in sorted([*d.glob(PREFIX + "*.zip"), *d.glob(LEGACY_PREFIX + "*.zip")], reverse=True):
            try:
                m = read_manifest(f)
                info = BackupInfo(f, m.get("kind", "?"), m.get("created_at", ""), bool(m.get("demo")))
            except Exception:
                info = BackupInfo(f, "?", "", False, False, "Unreadable")
            if verify and info.valid is None:
                info.valid, info.message = verify_backup(f)
            out.append(info)
    out.sort(key=lambda b: b.created_at, reverse=True)
    return out


def apply_retention(paths: Paths, settings: Settings, demo: bool, dest_dir: Path | None = None) -> list[Path]:
    keep = int((settings.get("backup") or {}).get("retain_auto", 14))
    d = dest_dir or paths.backups
    autos = []
    for f in [*d.glob(PREFIX + "*-auto*.zip"), *d.glob(LEGACY_PREFIX + "*-auto*.zip")]:
        try:
            m = read_manifest(f)
        except Exception:
            continue
        if bool(m.get("demo")) == demo and m.get("kind") == "auto":
            autos.append((m.get("created_at", ""), f))
    autos.sort(reverse=True)
    if len(autos) <= keep:
        return []
    newer_valid = [f for _, f in autos[:keep] if verify_backup(f)[0]]
    if not newer_valid:
        return []  # never delete the only known valid recovery points
    removed = []
    for _, f in autos[keep:]:
        try:
            f.unlink()
            removed.append(f)
        except OSError:
            pass
    return removed


def auto_backup_due(settings: Settings) -> bool:
    b = settings.get("backup") or {}
    if not b.get("auto_enabled", True):
        return False
    last = b.get("last_success")
    if not last:
        return True
    try:
        return datetime.now() - datetime.fromisoformat(last) >= timedelta(hours=24)
    except ValueError:
        return True


def run_auto_backup(db: Database, paths: Paths, settings: Settings) -> list[str]:
    """Local backup always; also to the external folder when configured. Returns messages."""
    msgs = []
    b = dict(settings.get("backup") or {})
    try:
        p = create_backup(db, paths, settings, "auto")
        apply_retention(paths, settings, db.demo)
        b["last_success"] = now_iso()
        msgs.append(f"Automatic backup saved: {p.name}")
    except BackupError as exc:
        b["last_failure"] = now_iso()
        b["last_failure_reason"] = str(exc)
        msgs.append(f"Automatic backup FAILED: {exc}")
    ext = b.get("external_dir")
    if ext:
        try:
            if not Path(ext).exists():
                raise BackupError(f"The external backup folder {ext} is not available (drive disconnected?).")
            create_backup(db, paths, settings, "auto", Path(ext))
            apply_retention(paths, settings, db.demo, Path(ext))
        except BackupError as exc:
            b["last_failure"] = now_iso()
            b["last_failure_reason"] = str(exc)
            msgs.append(f"External backup FAILED: {exc}")
    settings.set("backup", b)
    try:
        db.log_app_event("backup_auto", "; ".join(msgs))
    except Exception:
        pass
    return msgs


def restore_backup(db: Database, paths: Paths, settings: Settings, backup_path: Path) -> tuple[Path, str]:
    """Verify, take a safety backup, replace, re-check. Returns (safety_backup, message).
    The caller must reopen the database afterwards (db is reopened here on success)."""
    ok, msg = verify_backup(backup_path)
    if not ok:
        raise BackupError(f"This backup cannot be restored: {msg}")
    manifest = read_manifest(backup_path)
    if bool(manifest.get("demo")) != db.demo:
        raise BackupError("This backup belongs to the " + ("demo" if manifest.get("demo") else "real") +
                          " data set. Switch data mode before restoring it.")
    from app.db.connection import Database as _D
    if (manifest["schema"].get("student") or 0) > _D.STUDENT_TARGET or (manifest["schema"].get("repository") or 0) > _D.REPO_TARGET:
        raise BackupError("This backup was made by a newer version of the app.")
    safety = create_backup(db, paths, settings, "pre-restore")
    db.close()
    try:
        with zipfile.ZipFile(backup_path) as z, tempfile.TemporaryDirectory() as td:
            for name in ("repository.db", "student.db"):
                if name in manifest["files"]:
                    z.extract(name, td)
            for name, target in (("repository.db", db.repo_path), ("student.db", db.student_path)):
                src = Path(td) / name
                if src.exists():
                    for ext in ("-wal", "-shm"):
                        Path(str(target) + ext).unlink(missing_ok=True)
                    shutil.copy2(src, target)
            if manifest.get("includes_sources"):
                for n in z.namelist():
                    if n.startswith("sources/") and not n.endswith("/"):
                        out = paths.sources / n[len("sources/"):]
                        out.parent.mkdir(parents=True, exist_ok=True)
                        with z.open(n) as src, open(out, "wb") as dst:
                            shutil.copyfileobj(src, dst)
        for p in (db.repo_path, db.student_path):
            ok, m = integrity_check(p)
            if not ok:
                raise BackupError(f"Restored data failed its integrity check ({m}).")
    except Exception as exc:
        # Put the safety copy back so the user is never left with nothing.
        with zipfile.ZipFile(safety) as z, tempfile.TemporaryDirectory() as td:
            z.extractall(td)
            for name, target in (("repository.db", db.repo_path), ("student.db", db.student_path)):
                if (Path(td) / name).exists():
                    shutil.copy2(Path(td) / name, target)
        db.open()
        raise BackupError(f"Restore failed and your previous data was put back: {exc}")
    db.open()
    db.log_app_event("restore", f"from {backup_path.name}; safety backup {safety.name}")
    return safety, f"Restored from {backup_path.name}. A safety backup of the previous data was saved as {safety.name}."
