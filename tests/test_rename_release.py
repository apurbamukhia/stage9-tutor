"""Release R (0.16.9): the rename to Edtonic / CamJr / CamJr Studio must not lose or strand anything.

 - the data folder (Stage9Tutor / Stage9Studio) is copied to the new name safely, on realistic data
 - saved Premium logins survive the move from the workers.dev address to api.edtonic.com
 - computers that still run the old app can still find the update (installers also attached under the old names)
 - the identifiers that must NOT change did not change
"""
import base64
import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app import edition  # noqa: E402
from app.config import Paths, Settings  # noqa: E402
from app.core import backup, curriculum, demo, rename_migration as rm, repository, sessions  # noqa: E402
from app.core.prompts import default_plan  # noqa: E402
from app.db.connection import Database  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
OLD, NEW = "Stage9Tutor", "CamJr"


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A fake user profile, with no data-folder override, so the default folders are the ones used."""
    monkeypatch.delenv("CAMJR_DATA_DIR", raising=False)
    monkeypatch.delenv("STAGE9_DATA_DIR", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    return tmp_path


def make_old_folder(folder: Path) -> dict:
    """A realistic 0.16.8 data folder: both databases with the sample library and a session, an imported source
    file, backups, settings, a saved Premium login and a Google token."""
    paths = Paths(folder)
    paths.ensure()
    settings = Settings(paths.settings)
    settings.data.update({"display_name": "Aarav", "premium": {"server": "https://stage9-credits.kagay.workers.dev"}})
    settings.save()
    db = Database(paths, demo=False)
    db.open()
    demo.load_demo(db, settings)
    o = curriculum.objective(db, lo_code="DEMO-M1.1")
    sid = sessions.create_session(db, "MATH", "tutoring", [o["lo_id"]], "chatgpt", default_plan("MATH", "tutoring"))
    sessions.save_prompt(db, sid, sessions.generate_prompt(db, settings, sid))
    sessions.mark_started(db, sid)
    assert sessions.submit_report(db, settings, sid, demo.sample_report(db, sid)).accepted
    f = folder.parent / "worksheet.txt"
    f.write_text("Worksheet: forces and motion questions for practice.\n" * 40)
    repository.import_file(db, paths, settings, f, {"title": "Forces worksheet", "subject_code": "SCI"})
    backup.create_backup(db, paths, settings, "manual")
    fp = fingerprint(db)
    db.close()
    (folder / "premium.json").write_text(json.dumps({"server": "https://stage9-credits.kagay.workers.dev",
                                                     "account": "S9-AAAA-AAAA", "token": "x"}))
    (folder / "google_token.bin").write_bytes(b"PLAINsecret-token")
    (folder / "app.lock").write_text("12345")            # an open-copy lock: must never be carried over
    (paths.sources / "Maths").mkdir(parents=True, exist_ok=True)
    (paths.sources / "Maths" / "book.pdf").write_bytes(os.urandom(200_000))
    return fp


def fingerprint(db) -> dict:
    out = {}
    for name, con in (("student", db.student), ("repo", db.repo)):
        tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
                                            "ORDER BY name")]
        out[name] = {t: con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in tables}
    out["progress"] = [list(r) for r in db.student.execute(
        "SELECT lo_id, status, mastery_stage, latest_score_pct FROM student_lo_progress ORDER BY lo_id")]
    return out


def tree_hash(folder: Path, skip=("-wal", "-shm")) -> dict:
    out = {}
    for p in sorted(folder.rglob("*")):
        if p.is_file() and not p.name.endswith(skip):
            out[str(p.relative_to(folder))] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


# ---------------------------------------------------------------- the data folder
def test_plan_does_nothing_on_a_fresh_computer(home):
    assert rm.plan(NEW, OLD)[0] == "none"
    assert rm.migrate(NEW, OLD).status == "none"


def test_copy_is_complete_verified_and_leaves_the_old_folder_alone(home):
    old = home / "Local" / OLD if sys.platform.startswith("win") else home / ".local" / "share" / OLD
    fp = make_old_folder(old)
    before = tree_hash(old)
    assert rm.plan(NEW, OLD)[0] == "copy"
    seen = []
    res = rm.migrate(NEW, OLD, progress=seen.append)
    new = rm.default_root_for(NEW)
    assert res.status == "copied" and res.new == new and res.old == old and res.files > 5
    assert seen, "the progress text is shown while copying"
    assert tree_hash(old) == before, "the old folder must be exactly as it was"
    assert (new / rm.MARKER).exists() and json.loads((new / rm.MARKER).read_text())["from"] == str(old)
    assert not (new / "app.lock").exists(), "the lock of the old copy is not carried over"
    assert not list(new.parent.glob("*.copying")), "no temporary folder is left behind"
    # everything that was there is here, byte for byte (the databases are checked by content below)
    for rel, digest in before.items():
        if rel.endswith(".db") or rel == "app.lock":
            continue
        assert tree_hash(new)[rel] == digest, rel
    # the app opens the copy through its normal start-up path and finds the same data
    from app.main import open_database
    p = Paths(new)
    st = Settings(p.settings)
    db = open_database(p, st)
    assert db is not None
    assert fingerprint(db) == fp
    db.close()
    # a second start does nothing
    assert rm.migrate(NEW, OLD).status == "none"


def test_studio_folder_is_copied_to_its_own_new_name(home):
    old = rm.default_root_for("Stage9Studio")
    make_old_folder(old)
    res = rm.migrate("CamJrStudio", "Stage9Studio")
    assert res.status == "copied" and res.new == rm.default_root_for("CamJrStudio")
    assert not rm.default_root_for(NEW).exists(), "the learner app's folder is not created by the Studio's move"


def test_failed_verification_leaves_no_trace_and_keeps_the_old_folder(home, monkeypatch):
    old = rm.default_root_for(OLD)
    make_old_folder(old)
    before = tree_hash(old)

    def boom(src, copy):
        raise rm.MigrationError("simulated: the copy differs")
    real_verify = rm.verify_database
    monkeypatch.setattr(rm, "verify_database", boom)
    res = rm.migrate(NEW, OLD)
    assert res.status == "failed" and res.old == old and "simulated" in res.error
    assert not rm.default_root_for(NEW).exists() and not list(old.parent.glob("*.copying"))
    assert tree_hash(old) == before
    monkeypatch.setattr(rm, "verify_database", real_verify)
    assert rm.migrate(NEW, OLD).status == "copied", "the next start tries again and succeeds"


def test_a_database_copy_with_missing_rows_is_caught(home, monkeypatch):
    old = rm.default_root_for(OLD)
    make_old_folder(old)
    real = rm._copy_database

    def lossy(src, dest):
        real(src, dest)
        if src.name == "student.db":
            con = sqlite3.connect(str(dest))
            con.execute("DELETE FROM student_lo_progress")
            con.commit()
            con.close()
    monkeypatch.setattr(rm, "_copy_database", lossy)
    res = rm.migrate(NEW, OLD)
    assert res.status == "failed" and "different number of rows" in res.error
    assert not rm.default_root_for(NEW).exists()


def test_not_enough_disk_space_fails_before_copying_anything(home, monkeypatch):
    old = rm.default_root_for(OLD)
    make_old_folder(old)
    monkeypatch.setattr(shutil, "disk_usage", lambda p: shutil._ntuple_diskusage(100, 99, 1))
    res = rm.migrate(NEW, OLD)
    assert res.status == "failed" and "not enough free space" in res.error
    assert not rm.default_root_for(NEW).exists()


def test_an_interrupted_earlier_copy_is_cleaned_up_and_redone(home):
    old = rm.default_root_for(OLD)
    make_old_folder(old)
    partial = rm.default_root_for(NEW).with_name(NEW + ".copying")
    partial.mkdir(parents=True)
    (partial / "repository.db").write_bytes(b"half a database")
    res = rm.migrate(NEW, OLD)
    assert res.status == "copied" and (rm.default_root_for(NEW) / "repository.db").stat().st_size > 1000


def test_an_empty_new_folder_from_an_earlier_start_is_set_aside_not_deleted(home):
    old = rm.default_root_for(OLD)
    make_old_folder(old)
    new = rm.default_root_for(NEW)
    (new / "logs").mkdir(parents=True)
    (new / "logs" / "camjr.log").write_text("an early start")
    res = rm.migrate(NEW, OLD)
    assert res.status == "copied" and has_both_dbs(new)
    aside = list(new.parent.glob(NEW + ".unused-*"))
    assert len(aside) == 1 and (aside[0] / "logs" / "camjr.log").exists()


def has_both_dbs(folder: Path) -> bool:
    return (folder / "repository.db").exists() and (folder / "student.db").exists()


def test_new_data_is_never_overwritten(home):
    old = rm.default_root_for(OLD)
    make_old_folder(old)
    new = rm.default_root_for(NEW)
    make_old_folder(new)
    (new / "settings.json").write_text(json.dumps({"display_name": "Already on the new name"}))
    assert rm.plan(NEW, OLD)[0] == "none"
    assert rm.migrate(NEW, OLD).status == "none"
    assert "Already on the new name" in (new / "settings.json").read_text()


def test_a_chosen_data_folder_is_not_copied_only_its_pointer_is(home):
    chosen = home / "Documents" / "CamJr data"
    make_old_folder(chosen)
    old_ptr, new_ptr = rm.pointer_file_for(OLD), rm.pointer_file_for(NEW)
    old_ptr.parent.mkdir(parents=True)
    old_ptr.write_text(json.dumps({"data_dir": str(chosen)}))
    assert rm.plan(NEW, OLD)[0] == "pointer"
    before = tree_hash(chosen)
    res = rm.migrate(NEW, OLD)
    assert res.status == "pointer_copied" and res.old == chosen
    assert json.loads(new_ptr.read_text())["data_dir"] == str(chosen)
    assert old_ptr.exists(), "the old pointer is left alone"
    assert tree_hash(chosen) == before
    from app.config import configured_data_dir
    assert configured_data_dir()[0] == chosen if edition.app_id() == NEW else True
    assert rm.migrate(NEW, OLD).status == "none"


def test_an_environment_override_is_never_migrated(home, monkeypatch):
    make_old_folder(rm.default_root_for(OLD))
    monkeypatch.setenv("CAMJR_DATA_DIR", str(home / "elsewhere"))
    assert rm.migrate(NEW, OLD).status == "none"
    monkeypatch.delenv("CAMJR_DATA_DIR")
    monkeypatch.setenv("STAGE9_DATA_DIR", str(home / "elsewhere"))      # the name used before release R
    assert rm.migrate(NEW, OLD).status == "none"


def test_handover_finds_the_learner_app_under_the_new_or_the_old_name(home):
    from app.core import handover
    assert handover.tutor_data_dir() is None
    old = rm.default_root_for("Stage9Tutor")
    make_old_folder(old)
    assert handover.tutor_data_dir() == old
    rm.migrate(NEW, OLD)
    assert handover.tutor_data_dir() == rm.default_root_for("CamJr"), "the new folder is preferred"


# ---------------------------------------------------------------- the server address
def test_old_and_new_server_address_are_the_same_server():
    from app.premium import DEFAULT_SERVER, canonical_server
    assert DEFAULT_SERVER == "https://api.edtonic.com"
    assert canonical_server("https://stage9-credits.kagay.workers.dev") == DEFAULT_SERVER
    assert canonical_server("https://stage9-credits.kagay.workers.dev/") == DEFAULT_SERVER
    assert canonical_server("https://api.edtonic.com/") == DEFAULT_SERVER
    assert canonical_server("") == "" and canonical_server(None) == ""
    assert canonical_server("https://credits.example.dev/") == "https://credits.example.dev", "another server stays"
    assert canonical_server("https://other.workers.dev") == "https://other.workers.dev"


def test_a_learner_signed_in_under_the_old_address_stays_signed_in(tmp_path):
    from app.core import protect
    from app.premium.client import PremiumClient, server_url
    state = tmp_path / "premium.json"
    token = protect.protect(b"S9-AAAA-AAAA.signature")
    state.write_text(json.dumps({"server": "https://stage9-credits.kagay.workers.dev", "account": "S9-AAAA-AAAA",
                                 "token": base64.b64encode(token).decode("ascii"), "linked": True}))
    # Settings that still hold the old address are read as the new one ...
    new = server_url({"premium": {"server": "https://stage9-credits.kagay.workers.dev"}})
    assert new == "https://api.edtonic.com"
    # ... and the saved login (made under the old address) is still found
    c = PremiumClient(new, state)
    assert c.saved_account() == "S9-AAAA-AAAA"
    # an unrelated server does not inherit it
    assert PremiumClient("https://credits.example.dev", state).saved_account() is None
    # 0.17.0: a login saved before accounts existed (no "linked" flag) is not a link - a parent has to link the computer
    state.write_text(json.dumps({"server": "https://api.edtonic.com", "account": "S9-AAAA-AAAA",
                                 "token": base64.b64encode(token).decode("ascii")}))
    assert PremiumClient(new, state).saved_account() is None and not PremiumClient(new, state).is_linked()


def test_packs_carry_and_adopt_the_new_address(tmp_path):
    from app.core import content
    st = Settings(tmp_path / "settings.json")
    content.save(st, role="student")
    assert content.adopt_premium_server(st, {"premium_server": "https://stage9-credits.kagay.workers.dev"})
    assert st.data["premium"]["server"] == "https://api.edtonic.com"
    assert not content.adopt_premium_server(st, {"premium_server": "https://api.edtonic.com/"})


# ---------------------------------------------------------------- backups, Drive folder
def test_backups_are_written_with_the_new_name_and_old_ones_are_still_listed(empty_env):
    db, paths, settings = empty_env
    new = backup.create_backup(db, paths, settings, "manual")
    assert new.name.startswith("camjr-backup-")
    legacy = paths.backups / "stage9-backup-20261201-101010-manual.zip"
    shutil.copy2(new, legacy)
    names = {b.path.name for b in backup.list_backups(paths, settings)}
    assert new.name in names and legacy.name in names


def test_drive_folder_is_found_by_id_or_by_either_name():
    from app.cloud import manager
    from app.cloud.google_drive import LEGACY_ROOT_NAME, ROOT_NAME
    assert ROOT_NAME == "CamJr Library" and LEGACY_ROOT_NAME == "Stage 9 Library"
    s = Settings(Path(os.devnull + ".none"))
    s.data["google"] = {"root_id": "abc", "root_name": "Stage 9 Library"}
    c = manager.config(s)
    assert c["root_name"] == "CamJr Library" and c["root_id"] == "abc"


# ---------------------------------------------------------------- names that changed, and ones that must not
def test_names():
    assert edition.NAMES["student"] == ("CamJr", "CamJr")
    assert edition.NAMES["studio"] == ("CamJr Studio", "CamJrStudio")
    assert edition.LEGACY_IDS["student"] == "Stage9Tutor" and edition.LEGACY_IDS["studio"] == "Stage9Studio"


def test_installer_app_ids_did_not_change():
    iss = (ROOT / "packaging" / "installer.iss").read_text(encoding="utf-8")
    assert "6B0E3B8C-2E1F-4A34-9C5D-7A1D3E9F5B21" in iss, "the learner app's installer AppId must never change"
    assert "EC358712-8909-40D8-9142-9FD0612F008B" in iss, "the Studio's installer AppId must never change"
    assert "AppPublisher=Edtonic" in iss
    assert re.search(r'#define AppKey "CamJr"', iss) and re.search(r'#define AppKey "CamJrStudio"', iss)


def test_wire_formats_and_identifiers_that_must_not_change():
    from app.core import delivery
    from app.premium import device
    assert device.PREFIX == "stage9-device-v1", "changing it would give every computer a new ID on the server"
    assert delivery.CONNECTION_KIND == "stage9-connection" and delivery.PACK_NAME.startswith("stage9-content-v")


def test_old_installed_apps_can_still_update(monkeypatch):
    """0.16.x apps only accept assets named Stage9Tutor-Setup-x.exe / Stage9Studio-Setup-x.exe (+ .sha256). The release
    workflow must attach copies under those names, and the new apps must accept only their own names."""
    wf = (ROOT / ".github" / "workflows" / "build-windows.yml").read_text(encoding="utf-8")
    for old in ("Stage9Tutor", "Stage9Studio"):
        assert f"dist/installer/{old}-Setup-$ver.exe" in wf and f"dist/installer/{old}-Setup-$ver.exe.sha256" in wf, old
    old_regex = {"student": re.compile(r"^Stage9Tutor-Setup-(\d+(?:\.\d+)*)\.exe$"),
                 "studio": re.compile(r"^Stage9Studio-Setup-(\d+(?:\.\d+)*)\.exe$")}
    assets = [f"{n}-Setup-0.16.9.exe{x}" for n in ("CamJr", "CamJrStudio", "Stage9Tutor", "Stage9Studio") for x in ("", ".sha256")]
    for ed, rx in old_regex.items():
        assert [a for a in assets if rx.match(a)] == [f"{'Stage9Tutor' if ed == 'student' else 'Stage9Studio'}-Setup-0.16.9.exe"]
    monkeypatch.setattr(edition, "EDITION", "student")
    import importlib
    from app.core import updater
    importlib.reload(updater)
    release = {"tag_name": "v0.16.9", "html_url": "u", "body": "n",
               "assets": [{"name": a, "browser_download_url": "http://x/" + a, "size": 1} for a in assets]}
    r = updater.parse_release(release)
    assert r and r.installer_name == "CamJr-Setup-0.16.9.exe" and r.sha256_url.endswith("CamJr-Setup-0.16.9.exe.sha256")
    # a release that only has the old names (nothing built for the new apps) is not offered to the new app
    assert updater.parse_release({**release, "assets": [a for a in release["assets"] if a["name"].startswith("Stage9")]}) is None
    monkeypatch.undo()
    importlib.reload(updater)


def test_no_old_names_left_in_the_user_facing_code():
    """The old product name and the owner's personal name must not appear in the repository (the rename's rule)."""
    bad = re.compile(r"kagay|apurba|mukhia|Kagay Jr", re.I)
    allowed_files = {"tests/test_rename_release.py"}          # these tests have to spell the old addresses
    # Two lines must still hold an old name: the installer deletes the old Start menu entries by their old names.
    allowed_lines = ('#define PrevName "Kagay Jr',)
    hits = []
    for p in ROOT.rglob("*"):
        if not p.is_file() or ".git" in p.parts or "node_modules" in p.parts or p.suffix in (".png", ".ico", ".woff2", ".lock"):
            continue
        rel = p.relative_to(ROOT).as_posix()
        if rel in allowed_files or rel.endswith("package-lock.json") or "/__pycache__/" in rel or "__pycache__" in p.parts:
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for n, line in enumerate(text.splitlines(), 1):
            if bad.search(line) and not line.strip().startswith(allowed_lines):
                hits.append(f"{rel}:{n}: {line.strip()[:100]}")
    assert not hits, "\n".join(hits[:20])
