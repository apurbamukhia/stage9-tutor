"""Content packs: one master repository in a shared folder (v0.6.0).

The master lives in a folder that Google Drive for desktop keeps in sync (any shared folder works):

    <master>/releases/stage9-content-v0001.zip   (+ .sha256)   one complete processed repository
    <master>/sources/...                                        every original file, copied once

Each computer has a role:
  * standalone - as before: the repository is managed here and nothing is shared;
  * studio     - books are added and processed here, then *published* as the next pack;
  * student    - packs are *installed* here; the repository is read-only, learning records stay local.

Learning records (student.db) are never part of a pack and are never replaced: they refer to questions by
item_key and to objectives by lo_code, which stay the same from one pack to the next.

Slow file work (hashing, copying, zipping) is kept free of database access so the window can run it on
a background thread; the database steps are separate functions that run on the main thread.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import sqlite3
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from app.config import APP_VERSION, Paths, Settings
from app.db.connection import Database, integrity_check, now_iso, schema_version

FORMAT = 1
ROLES = ("standalone", "studio", "student")
ROLE_NAMES = {"standalone": "Standalone (this computer only)", "studio": "Studio (publishes content)",
              "student": "Student (receives content)"}
DEFAULTS = {"role": "standalone", "folder": "", "installed_version": 0, "installed_at": None, "based_on": 0,
            "fingerprint": None, "last_check": None, "skipped": 0, "auto_publish": True,
            "remote": None, "auto_install": True}     # v0.13.0: delivery through a connection file
PACK_RE = re.compile(r"^stage9-content-v(\d{4,})\.zip$")
# Rows written on a student computer that must survive installing a new pack.
LOCAL_TABLES = ("retrieval_log", "error_log", "config_audit", "change_log")   # change_log: v0.12.0


class ContentError(Exception):
    pass


def config(settings: Settings) -> dict:
    c = {**DEFAULTS, **(settings.get("content") or {})}
    from app import edition
    if edition.fixed_role():            # v0.11.0: CamJr is always Student, CamJr Studio always Studio
        c["role"] = edition.fixed_role()
    # v0.10.1: a Studio's library is at least the pack it installed. Packs installed as a Student were not
    # recorded as the starting point, which left a computer turned Studio looking "behind" for good.
    if c["role"] == "studio" and int(c["installed_version"] or 0) > int(c["based_on"] or 0):
        c["based_on"] = int(c["installed_version"])
    return c


def save(settings: Settings, **changes) -> dict:
    c = config(settings)
    c.update(changes)
    settings.set("content", c)
    return c


def set_role(settings: Settings, new_role: str, **changes) -> dict:
    """Change this computer's mode (v0.10.1). A Student computer's library is exactly the pack it installed
    (it cannot change books there), so when it becomes the Studio that pack is its starting point: without
    this it looked "behind" the master folder and could neither get nor publish content."""
    from app import edition
    new_role = edition.fixed_role() or new_role
    c = config(settings)
    if new_role == "studio" and c["role"] == "student" and int(c["installed_version"] or 0) > int(c["based_on"] or 0):
        changes["based_on"] = int(c["installed_version"])
    return save(settings, role=new_role, **changes)


def role(settings: Settings) -> str:
    r = config(settings)["role"]
    return r if r in ROLES else "standalone"


# ------------------------------------------------------------------ v0.13.0: connection file (no Drive app)
def set_remote(settings: Settings, conn: dict) -> dict:
    """Keep a loaded connection file: its link, name and key (protected for this Windows user)."""
    from app.core import delivery
    from app.core.protect import protect
    return save(settings, remote={"name": conn["name"], "channel": conn["channel"],
                                  "key": delivery.b64(protect(conn["key"])), "loaded_at": now_iso(),
                                  "last_check": None, "last_error": None, "newest": None})


def remote(settings: Settings) -> dict | None:
    """The loaded connection, with its key, or None."""
    r = config(settings).get("remote")
    if not r or not r.get("channel") or not r.get("key"):
        return None
    from app.core import delivery
    from app.core.protect import ProtectError, unprotect
    try:
        key = unprotect(delivery.unb64(r["key"]))
    except (ProtectError, ValueError):
        return None
    return {**r, "key": key}


def note_remote(settings: Settings, **changes) -> None:
    r = dict(config(settings).get("remote") or {})
    if r:
        r.update(changes)
        save(settings, remote=r)


def floor(settings: Settings) -> int:
    c = config(settings)
    return max(int(c["installed_version"] or 0), int(c["skipped"] or 0))


def repository_locked(settings: Settings, db: Database | None = None) -> bool:
    """Student computers do not change books, questions or mappings (demo data is never locked)."""
    return role(settings) == "student" and not (db is not None and db.demo)


# ------------------------------------------------------------------ folder
def releases_dir(folder: Path) -> Path:
    return Path(folder) / "releases"


def _sha256(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


def _norm(stored_path: str) -> str:
    return stored_path.replace("\\", "/")


@dataclass
class Pack:
    version: int
    path: Path

    @property
    def sha_path(self) -> Path:
        return self.path.with_name(self.path.name + ".sha256")

    def manifest(self) -> dict:
        with zipfile.ZipFile(self.path) as z:
            return json.loads(z.read("manifest.json").decode("utf-8"))


def packs(folder: str | Path) -> list[Pack]:
    """Complete packs in the folder, oldest first. A pack counts only once its .sha256 is there,
    so a pack that is still being written or synced is never picked up."""
    rel = releases_dir(Path(folder))
    if not folder or not rel.is_dir():
        return []
    out = []
    for p in rel.iterdir():
        m = PACK_RE.match(p.name)
        if m and p.with_name(p.name + ".sha256").exists():
            out.append(Pack(int(m.group(1)), p))
    return sorted(out, key=lambda x: x.version)


def latest(folder: str | Path) -> Pack | None:
    found = packs(folder)
    return found[-1] if found else None


def check(settings: Settings) -> Pack | None:
    """The newest pack this computer has not installed, or None."""
    c = config(settings)
    if not c["folder"]:
        return None
    try:
        p = latest(c["folder"])
    except OSError:
        return None
    save(settings, last_check=now_iso())
    # "skipped": after going back to an earlier version, the versions that were newer then are not offered
    # again - only content published after that (v0.6.1).
    floor = max(int(c["installed_version"] or 0), int(c["skipped"] or 0))
    return p if p and p.version > floor else None


def auto_publish_due(db: Database, settings: Settings) -> tuple[bool, str]:
    """Should the Studio publish by itself now? Returns (yes, reason when not)."""
    c = config(settings)
    if role(settings) != "studio" or db.demo or not c.get("auto_publish", True):
        return False, "off"
    problem = folder_problem(c["folder"])
    if problem:
        return False, problem
    if c["fingerprint"] is not None and not unpublished_changes(db, settings):
        return False, "nothing new"
    newest = latest(c["folder"])
    if newest and newest.version > int(c["based_on"] or 0):
        return False, (f"content v{newest.version} was published from another computer - get it first "
                       "(Settings > Shared content)")
    return True, ""


def folder_problem(folder: str) -> str | None:
    if not folder:
        return "Choose the shared master folder first (for example G:\\My Drive\\CamJr Master)."
    if not Path(folder).is_dir():
        return f"The folder {folder} is not available. Is Google Drive running and signed in?"
    return None


# ------------------------------------------------------------ fingerprint
def fingerprint(db: Database) -> str:
    """Changes whenever books, items, mappings, prerequisites or verification decisions change."""
    q = db.repo.execute
    parts = [
        q("SELECT COUNT(*), COALESCE(MAX(updated_at),'') FROM sources").fetchone(),
        q("SELECT COUNT(*), COALESCE(MAX(updated_at),''), COALESCE(MAX(item_id),0) FROM content_items").fetchone(),
        q("SELECT COUNT(*), COALESCE(MAX(mapping_id),0), COALESCE(MAX(reviewed_at),'') FROM item_mappings").fetchone(),
        q("SELECT COUNT(*) FROM source_revisions").fetchone(),
        q("SELECT COUNT(*) FROM lo_prerequisites").fetchone(),
        q("SELECT COUNT(*) FROM verification_events").fetchone(),
    ]
    # v0.9.0: prepared knowledge (search index) counts too, but only once there is some, so the
    # fingerprint of a library without it stays exactly what earlier versions computed.
    try:
        k = q("SELECT COUNT(*), COALESCE(MAX(run_id),0) FROM pipeline_runs").fetchone()
        if k[0]:
            parts.append(k)
    except sqlite3.OperationalError:
        pass
    return hashlib.sha1(json.dumps([list(p) for p in parts]).encode()).hexdigest()[:16]


def unpublished_changes(db: Database, settings: Settings) -> bool:
    fp = config(settings)["fingerprint"]
    return fp is not None and fp != fingerprint(db)


def summary_counts(db: Database) -> dict:
    q = db.repo.execute
    return {
        "sources": q("SELECT COUNT(*) FROM sources WHERE lifecycle_status='active'").fetchone()[0],
        "questions": q("SELECT COUNT(*) FROM content_items WHERE is_current=1 AND item_type='question'").fetchone()[0],
        "verified": q("SELECT COUNT(*) FROM content_items WHERE is_current=1 AND item_type='question' "
                      "AND review_status='verified'").fetchone()[0],
        "mappings": q("SELECT COUNT(*) FROM item_mappings WHERE status IN ('proposed','verified')").fetchone()[0],
    }


# ---------------------------------------------------------------- publish
def curriculum_export(db: Database) -> dict:
    """The curriculum register in the format curriculum.load_curriculum reads."""
    s = db.student
    ed = s.execute("SELECT * FROM curriculum_editions WHERE is_demo=0 ORDER BY loaded_at DESC LIMIT 1").fetchone()
    subjects = []
    for sub in s.execute("SELECT subject_id, subject_code FROM subjects ORDER BY subject_id"):
        topics = []
        for t in s.execute("SELECT * FROM curriculum_topics WHERE subject_id=? AND active=1 ORDER BY display_order, "
                           "topic_id", (sub["subject_id"],)):
            objs = [{"lo_code": o["lo_code"], "lo_text": o["lo_text"], "plain_language": o["plain_language"],
                     "page": o["source_page"], "required": bool(o["required"]),
                     "checkpoint_assessed": o["checkpoint_assessed"]}
                    for o in s.execute("SELECT * FROM learning_objectives WHERE topic_id=? AND active=1 "
                                       "ORDER BY display_order, lo_id", (t["topic_id"],))]
            if objs:
                topics.append({"topic_name": t["topic_name"], "topic_code": t["topic_code"], "objectives": objs})
        if topics:
            subjects.append({"subject_code": sub["subject_code"], "topics": topics})
    edition = dict(ed) if ed else None
    return {"source_ref": (edition or {}).get("source_ref") or "Content pack", "subjects": subjects,
            "edition": {k: edition[k] for k in ("edition_key", "title", "version_label")} if edition else None}


@dataclass
class PublishJob:
    """Everything the background part of publishing needs - no database connections."""
    folder: Path
    version: int
    snapshot: Path              # repository snapshot (temp file)
    curriculum: dict
    sources: list[dict]         # {"stored_path", "file_hash", "size", "local"}
    manifest: dict
    tmpdir: str
    result: dict = field(default_factory=dict)


def prepare_publish(db: Database, paths: Paths, settings: Settings, notes: str = "") -> PublishJob:
    """Main-thread part: checks, a consistent repository snapshot and the list of files to copy."""
    if db.demo:
        raise ContentError("Demo data cannot be published. Switch to your real data in Settings first.")
    if role(settings) != "studio":
        raise ContentError("Only a computer set to Studio can publish content.")
    c = config(settings)
    problem = folder_problem(c["folder"])
    if problem:
        raise ContentError(problem)
    newest = latest(c["folder"])
    based_on = int(c["based_on"] or 0)
    if newest and newest.version > based_on:
        raise ContentError(
            f"Content v{newest.version} was published after this computer last got the content "
            f"(v{based_on or 'none'}). Get the latest content first, then add your changes, so nothing is "
            "overwritten.")
    version = (newest.version if newest else 0) + 1
    tmpdir = tempfile.mkdtemp(prefix="camjr-publish-")
    snap = Path(tmpdir) / "repository.db"
    out = sqlite3.connect(str(snap))
    try:
        db.repo.backup(out)
    finally:
        out.close()
    ok, msg = integrity_check(snap)
    if not ok:
        shutil.rmtree(tmpdir, ignore_errors=True)
        raise ContentError(f"The repository snapshot failed its check: {msg}")
    srcs = []
    missing = []
    for r in db.repo.execute("SELECT stored_path, file_hash, file_size FROM source_revisions "
                             "WHERE stored_path IS NOT NULL AND original_retained=1"):
        local = paths.root / Path(_norm(r["stored_path"]))
        if local.exists():
            srcs.append({"stored_path": _norm(r["stored_path"]), "file_hash": r["file_hash"],
                         "size": local.stat().st_size, "local": str(local)})
        else:
            missing.append(_norm(r["stored_path"]))
    cur = curriculum_export(db)
    manifest = {
        "format": FORMAT, "version": version, "created_at": now_iso(), "app_version": APP_VERSION,
        "publisher": platform.node() or "studio", "notes": notes.strip(), "based_on": based_on,
        "repo_schema": schema_version(snap), "counts": summary_counts(db),
        "sources": [{k: s[k] for k in ("stored_path", "file_hash", "size")} for s in srcs],
        "missing_originals": missing,
    }
    from app.premium import canonical_server
    server = canonical_server((settings.data.get("premium") or {}).get("server"))
    if server.startswith("https://"):
        manifest["premium_server"] = server      # 5 Dec 2026: learners' computers use the Studio's credits server
    return PublishJob(Path(c["folder"]), version, snap, cur, srcs, manifest, tmpdir)


def run_publish(job: PublishJob, progress=None) -> dict:
    """Background part: copy new originals to the master folder, then write the pack and its checksum."""
    try:
        copied = 0
        for i, s in enumerate(job.sources, start=1):
            if progress:
                progress(f"Copying originals {i} of {len(job.sources)}")
            dest = job.folder / Path(s["stored_path"])
            if dest.exists() and dest.stat().st_size == s["size"]:
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_name(dest.name + ".partial")
            shutil.copy2(s["local"], tmp)
            os.replace(tmp, dest)
            copied += 1
        if progress:
            progress("Writing the content pack")
        cur = json.dumps(job.curriculum, ensure_ascii=False, indent=1).encode("utf-8")
        job.manifest["files"] = {"repository.db": _sha256(job.snapshot),
                                 "curriculum.json": hashlib.sha256(cur).hexdigest()}
        rel = releases_dir(job.folder)
        rel.mkdir(parents=True, exist_ok=True)
        name = f"stage9-content-v{job.version:04d}.zip"
        tmp_zip = Path(job.tmpdir) / name
        with zipfile.ZipFile(tmp_zip, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(job.snapshot, "repository.db")
            z.writestr("curriculum.json", cur)
            z.writestr("manifest.json", json.dumps(job.manifest, indent=1, ensure_ascii=False))
        final = rel / name
        if final.exists():
            raise ContentError(f"{name} already exists in the master folder. Someone may be publishing at the "
                               "same time - get the latest content and try again.")
        shutil.copy2(tmp_zip, rel / (name + ".partial"))
        os.replace(rel / (name + ".partial"), final)
        sha = _sha256(final)
        (rel / (name + ".sha256")).write_text(f"{sha}  {name}\n", encoding="utf-8")   # makes the pack visible
        job.result = {"version": job.version, "path": str(final), "copied": copied, "size": final.stat().st_size,
                      "missing": job.manifest["missing_originals"]}
        return job.result
    finally:
        shutil.rmtree(job.tmpdir, ignore_errors=True)


def finish_publish(db: Database, settings: Settings, job: PublishJob) -> None:
    save(settings, based_on=job.version, installed_version=job.version, installed_at=now_iso(),
         fingerprint=fingerprint(db))
    db.log_app_event("content_published", f"v{job.version}: {job.result.get('copied', 0)} new original(s)")


# ---------------------------------------------------------------- install
@dataclass
class InstallJob:
    pack: Pack
    folder: Path | None          # None: downloaded through a connection file, no master folder
    data_root: Path
    tmpdir: str = ""
    repo_file: Path | None = None
    curriculum: dict | None = None
    manifest: dict = field(default_factory=dict)
    copied: int = 0
    unavailable: list = field(default_factory=list)


def run_install_files(job: InstallJob, progress=None) -> InstallJob:
    """Background part: check the pack, unpack it and copy any originals this computer does not have."""
    if progress:
        progress("Checking the content pack")
    expected = job.pack.sha_path.read_text(encoding="utf-8").split()[0].strip().lower()
    if _sha256(job.pack.path) != expected:
        raise ContentError("The content pack is damaged or still syncing (its checksum does not match). "
                           "Wait for Google Drive to finish and try again.")
    job.tmpdir = tempfile.mkdtemp(prefix="camjr-install-")
    with zipfile.ZipFile(job.pack.path) as z:
        job.manifest = json.loads(z.read("manifest.json").decode("utf-8"))
        if int(job.manifest.get("format", 0)) > FORMAT:
            raise ContentError("This content pack needs a newer version of the app. Update the app first "
                               "(Settings > About > Check for updates now).")
        if int(job.manifest.get("repo_schema", 0)) > Database.REPO_TARGET:
            raise ContentError("This content pack was made by a newer version of the app. Update the app first "
                               "(Settings > About > Check for updates now).")
        z.extract("repository.db", job.tmpdir)
        cur = z.read("curriculum.json")
    job.repo_file = Path(job.tmpdir) / "repository.db"
    files = job.manifest.get("files") or {}
    if files.get("repository.db") and _sha256(job.repo_file) != files["repository.db"]:
        raise ContentError("The repository inside the content pack is damaged.")
    if files.get("curriculum.json") and hashlib.sha256(cur).hexdigest() != files["curriculum.json"]:
        raise ContentError("The curriculum inside the content pack is damaged.")
    ok, msg = integrity_check(job.repo_file)
    if not ok:
        raise ContentError(f"The repository inside the content pack failed its check: {msg}")
    job.curriculum = json.loads(cur.decode("utf-8"))
    # v0.13.0: a pack downloaded through a connection file comes without original files (Student
    # computers get the learning content only); anything already on this computer stays.
    srcs = (job.manifest.get("sources") or []) if job.folder is not None else []
    for i, s in enumerate(srcs, start=1):
        if progress:
            progress(f"Copying originals {i} of {len(srcs)}")
        local = job.data_root / Path(s["stored_path"])
        if local.exists() and local.stat().st_size == s.get("size"):
            continue
        remote = job.folder / Path(s["stored_path"])
        if not remote.exists():
            job.unavailable.append(s["stored_path"])
            continue
        local.parent.mkdir(parents=True, exist_ok=True)
        tmp = local.with_name(local.name + ".partial")
        shutil.copy2(remote, tmp)
        os.replace(tmp, local)
        job.copied += 1
    return job


def _carry_over(old: sqlite3.Connection, new_path: Path, leftovers: dict | None = None) -> int:
    """Copy rows of LOCAL_TABLES that are not in the new repository (matched on every column but the id).
    Tables the new file does not have yet (an older pack) go into leftovers, to add after it is upgraded."""
    new = sqlite3.connect(str(new_path))
    moved = 0
    try:
        for table in LOCAL_TABLES:
            cols = [r[1] for r in old.execute(f"PRAGMA table_info({table})")][1:]
            if not cols:
                continue
            if not new.execute(f"PRAGMA table_info({table})").fetchall():
                if leftovers is not None:
                    leftovers[table] = (cols, [tuple(r) for r in old.execute(f"SELECT {','.join(cols)} FROM {table}")])
                continue
            have = {tuple(r) for r in new.execute(f"SELECT {','.join(cols)} FROM {table}")}
            rows = [tuple(r) for r in old.execute(f"SELECT {','.join(cols)} FROM {table}")]
            add = [r for r in rows if r not in have]
            new.executemany(f"INSERT INTO {table}({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", add)
            moved += len(add)
        new.commit()
    finally:
        new.close()
    return moved


def adopt_premium_server(settings: Settings, manifest: dict) -> bool:
    """A learner's computer takes the credits server address the Studio published with the content."""
    from app.premium import canonical_server
    server = canonical_server(manifest.get("premium_server"))     # packs made before release R carry the old address
    if role(settings) == "studio" or not server.startswith("https://"):
        return False
    prem = dict(settings.data.get("premium") or {})
    if prem.get("server") == server:
        return False
    prem["server"] = server
    settings.data["premium"] = prem
    settings.save()
    return True


def apply_install(db: Database, paths: Paths, settings: Settings, job: InstallJob, earlier: bool = False,
                  reason: str = "", confirmed_by: str = "") -> dict:
    """Main-thread part: back up, keep this computer's own log rows, swap the repository, update the curriculum.

    v0.12.0: on the Studio, replacing changes that were never published needs a reason (decision 29 Nov 2026,
    point 1); it is written to the change log together with the backup that still holds those changes."""
    from app.core import backup, curriculum
    if db.demo:
        raise ContentError("Switch to your real data in Settings before installing content.")
    overwrites = role(settings) == "studio" and unpublished_changes(db, settings)
    if overwrites and not (reason or "").strip():
        raise ContentError("This computer has library changes that were never published. Installing would replace "
                           "them, so a reason is required first.")
    try:
        bk = backup.create_backup(db, paths, settings, "pre-content")
        leftovers: dict = {}
        carried = _carry_over(db.repo, job.repo_file, leftovers)
        db.replace_repository(job.repo_file)
        for table, (cols, rows) in leftovers.items():
            have = [r[1] for r in db.repo.execute(f"PRAGMA table_info({table})")]
            if have and rows and set(cols) <= set(have):
                db.repo.executemany(f"INSERT INTO {table}({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", rows)
                carried += len(rows)
        if overwrites:
            from app.core import repository
            repository.log_change(db, "replace_library", "content_pack", f"v{job.pack.version}", reason, confirmed_by,
                                  str(bk), {"earlier": earlier})
        stats = {}
        cur = job.curriculum or {}
        if cur.get("subjects"):
            stats = curriculum.load_curriculum(db, cur, edition=cur.get("edition") or None)
    finally:
        shutil.rmtree(job.tmpdir, ignore_errors=True)
    v = job.pack.version
    changes = {"installed_version": v, "installed_at": now_iso(), "fingerprint": fingerprint(db)}
    newest = None
    if earlier:
        # Going back (v0.6.1): don't offer the newer versions again. On the Studio the next publish then
        # supersedes them, so student computers go back too.
        try:
            newest = latest(config(settings)["folder"])
        except OSError:
            newest = None
        top = max(v, newest.version if newest else v)
        changes["skipped"] = top
        if role(settings) == "studio":
            changes["based_on"] = top
            changes["fingerprint"] = None        # differs from the newest pack: publish it again
    elif role(settings) == "studio":
        changes["based_on"] = v
    save(settings, **changes)
    adopt_premium_server(settings, job.manifest)
    db.log_app_event("content_installed", f"v{v}{' (earlier version)' if earlier else ''}: {job.copied} original(s) "
                                          f"copied, {carried} local log row(s) kept")
    return {"version": v, "backup": bk.name, "copied": job.copied, "unavailable": job.unavailable,
            "carried": carried, "curriculum": stats, "counts": job.manifest.get("counts") or {},
            "notes": job.manifest.get("notes") or ""}
