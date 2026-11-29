"""0.6.0: one master repository in a shared folder - Studio publishes, Student installs."""
import json
import zipfile

import pytest

from app.config import Paths, Settings
from app.core import content, curriculum, repository, sessions
from app.core.demo import DEMO_CURRICULUM
from app.core.prompts import default_plan
from app.db.connection import Database


def _computer(root):
    paths = Paths(root)
    paths.ensure()
    settings = Settings(paths.settings)
    db = Database(paths, demo=False)
    db.open()
    return db, paths, settings


@pytest.fixture
def two(tmp_path):
    master = tmp_path / "Stage9 Master"
    master.mkdir()
    studio = _computer(tmp_path / "studio")
    student = _computer(tmp_path / "student")
    content.save(studio[2], role="studio", folder=str(master))
    content.save(student[2], role="student", folder=str(master))
    curriculum.load_curriculum(studio[0], DEMO_CURRICULUM)
    yield master, studio, student
    studio[0].close()
    student[0].close()


def _add_book(db, paths, settings, tmp_path, name, text):
    f = tmp_path / name
    f.write_text(text)
    out = repository.import_file(db, paths, settings, f, {
        "title": name, "subject_code": "MATH", "resource_role": "question", "source_type": "worksheet",
        "retain_original": True})
    sid = out["source_id"]
    key = repository.add_manual_item(db, {"item_type": "question", "subject_code": "MATH", "source_id": sid,
                                          "body_text": f"Question from {name}", "max_marks": 2},
                                     [{"lo_code": "DEMO-M1.1", "bloom_level": "apply", "rationale": "test"}])
    return key


def _publish(db, paths, settings, notes=""):
    job = content.prepare_publish(db, paths, settings, notes)
    content.run_publish(job)
    content.finish_publish(db, settings, job)
    return job


def _install(db, paths, settings, pack):
    job = content.InstallJob(pack, content.Path(content.config(settings)["folder"]), paths.root)
    content.run_install_files(job)
    return content.apply_install(db, paths, settings, job)


def test_publish_then_install_keeps_learning_records(two, tmp_path):
    master, (sdb, spaths, sset), (tdb, tpaths, tset) = two
    key = _add_book(sdb, spaths, sset, tmp_path, "book1.txt", "1. First question\n2. Second question\n")
    job = _publish(sdb, spaths, sset, "first pack")
    assert job.version == 1
    p = content.latest(master)
    assert p and p.version == 1 and p.sha_path.exists()
    with zipfile.ZipFile(p.path) as z:
        assert {"repository.db", "curriculum.json", "manifest.json"} <= set(z.namelist())
        man = json.loads(z.read("manifest.json"))
    assert man["counts"]["questions"] >= 1 and man["notes"] == "first pack"
    assert all((master / s["stored_path"]).exists() for s in man["sources"])

    # the student computer had its own repository row and a session before installing
    tdb.repo.execute("INSERT INTO retrieval_log(session_ref, lo_code, query, created_at) VALUES "
                     "('S-LOCAL', 'DEMO-M1.1', 'local query', '2026-11-01 10:00:00')")
    assert content.check(tset).version == 1
    res = _install(tdb, tpaths, tset, p)
    assert res["version"] == 1 and res["carried"] == 1
    assert repository.get_item(tdb, item_key=key)["body_text"] == "Question from book1.txt"
    assert curriculum.curriculum_loaded(tdb)
    assert all((tpaths.root / s["stored_path"]).exists() for s in man["sources"])
    assert tdb.repo.execute("SELECT COUNT(*) FROM retrieval_log WHERE session_ref='S-LOCAL'").fetchone()[0] == 1
    lo = curriculum.objective(tdb, lo_code="DEMO-M1.1")
    sid = sessions.create_session(tdb, "MATH", "tutoring", [lo["lo_id"]], "chatgpt", default_plan("MATH", "tutoring"))
    assert content.check(tset) is None                      # nothing newer
    assert any(tpaths.backups.glob("*pre-content*"))        # backed up first

    # studio adds another book and publishes v2; the student's session survives the install
    assert not content.unpublished_changes(sdb, sset)
    key2 = _add_book(sdb, spaths, sset, tmp_path, "book2.txt", "1. Another question\n")
    assert content.unpublished_changes(sdb, sset)
    assert _publish(sdb, spaths, sset).version == 2
    p2 = content.check(tset)
    assert p2 and p2.version == 2
    _install(tdb, tpaths, tset, p2)
    assert repository.get_item(tdb, item_key=key2)
    assert sessions.get_session(tdb, sid)["session_id"] == sid
    lo_after = curriculum.objective(tdb, lo_code="DEMO-M1.1")
    assert lo_after["lo_id"] == lo["lo_id"]                  # objective ids stay, so evidence stays linked
    assert tdb.repo.execute("SELECT COUNT(*) FROM retrieval_log WHERE session_ref='S-LOCAL'").fetchone()[0] == 1


def test_a_second_studio_cannot_overwrite_newer_content(two, tmp_path):
    master, (sdb, spaths, sset), _ = two
    _add_book(sdb, spaths, sset, tmp_path, "book1.txt", "1. Q\n")
    _publish(sdb, spaths, sset)
    other = _computer(tmp_path / "studio2")
    content.save(other[2], role="studio", folder=str(master))
    with pytest.raises(content.ContentError, match="Get the latest content first"):
        content.prepare_publish(*other)
    other[0].close()


def test_damaged_or_half_synced_pack_is_refused(two, tmp_path):
    master, (sdb, spaths, sset), (tdb, tpaths, tset) = two
    _add_book(sdb, spaths, sset, tmp_path, "book1.txt", "1. Q\n")
    _publish(sdb, spaths, sset)
    p = content.latest(master)
    p.sha_path.write_text("0" * 64 + "  x\n")
    with pytest.raises(content.ContentError, match="checksum"):
        _install(tdb, tpaths, tset, p)
    # a pack without its checksum file (still being written / synced) is not offered at all
    p.sha_path.unlink()
    assert content.latest(master) is None


def test_only_studio_can_publish_and_demo_never(two):
    _, (sdb, spaths, sset), (tdb, tpaths, tset) = two
    with pytest.raises(content.ContentError, match="Studio"):
        content.prepare_publish(tdb, tpaths, tset)
    assert content.repository_locked(tset, tdb)
    assert not content.repository_locked(sset, sdb)


def test_going_back_to_an_earlier_version(two, tmp_path):
    master, (sdb, spaths, sset), (tdb, tpaths, tset) = two
    k1 = _add_book(sdb, spaths, sset, tmp_path, "book1.txt", "1. Q one\n")
    _publish(sdb, spaths, sset)
    k2 = _add_book(sdb, spaths, sset, tmp_path, "book2.txt", "1. Q two\n")
    _publish(sdb, spaths, sset)
    _install(tdb, tpaths, tset, content.latest(master))
    assert repository.get_item(tdb, item_key=k2)
    # the student goes back to v1: book 2 disappears, v2 is not offered again, learning records stay
    v1 = content.packs(master)[0]
    job = content.InstallJob(v1, master, tpaths.root)
    content.run_install_files(job)
    content.apply_install(tdb, tpaths, tset, job, earlier=True)
    assert repository.get_item(tdb, item_key=k1) and not repository.get_item(tdb, item_key=k2)
    assert content.check(tset) is None
    # the studio goes back to v1 as well and publishes it as v3, which students are offered again
    job = content.InstallJob(v1, master, spaths.root)
    content.run_install_files(job)
    content.apply_install(sdb, spaths, sset, job, earlier=True)
    assert content.auto_publish_due(sdb, sset)[0]          # differs from the newest pack: publish again
    assert _publish(sdb, spaths, sset).version == 3
    p3 = content.check(tset)
    assert p3 and p3.version == 3


def test_auto_publish_only_when_there_is_something_new(two, tmp_path):
    master, (sdb, spaths, sset), (tdb, tpaths, tset) = two
    _add_book(sdb, spaths, sset, tmp_path, "book1.txt", "1. Q\n")
    assert content.auto_publish_due(sdb, sset) == (True, "")          # never published yet
    _publish(sdb, spaths, sset)
    assert content.auto_publish_due(sdb, sset) == (False, "nothing new")
    _add_book(sdb, spaths, sset, tmp_path, "book2.txt", "1. Q2\n")
    assert content.auto_publish_due(sdb, sset)[0]
    content.save(sset, auto_publish=False)
    assert content.auto_publish_due(sdb, sset) == (False, "off")
    content.save(sset, auto_publish=True)
    assert content.auto_publish_due(tdb, tset) == (False, "off")      # student computers never publish
    # newer content from another studio: never overwritten automatically (here: a Studio that has never
    # received the content in the master folder; 0.10.1 treats an installed pack as the starting point)
    content.save(sset, based_on=0, installed_version=0)
    due, why = content.auto_publish_due(sdb, sset)
    assert not due and "another computer" in why
