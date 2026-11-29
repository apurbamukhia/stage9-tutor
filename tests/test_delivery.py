"""v0.13.0: content reaches Student computers through Google Drive with a connection file - no Drive app,
no Google account. A stand-in Drive serves a file publicly only once it has been shared by link."""
import io
import json
import urllib.error
from pathlib import Path

import pytest

from app.cloud import delivery as sd
from app.config import Paths, Settings
from app.core import content, curriculum, delivery, repository, sessions
from app.core.demo import DEMO_CURRICULUM
from app.core.prompts import default_plan
from app.db.connection import Database


class FakeDrive:
    """What app/cloud/delivery needs from GoogleDriveStorage, plus the public download side."""

    def __init__(self):
        self.files: dict[str, dict] = {}       # id -> {"path", "data", "shared"}
        self.n = 0
        self.fail_upload = False

    def _put(self, data: bytes, path: str):
        if self.fail_upload:
            from app.cloud.storage import StorageError
            raise StorageError("Google Drive could not be reached.")
        for fid, f in self.files.items():
            if f["path"] == path:               # updating keeps the same id (and its sharing), like Drive
                f["data"] = data
                return
        self.n += 1
        self.files[f"FILEID{self.n:08d}xyz"] = {"path": path, "data": data, "shared": False}

    def put_file(self, local, path, progress=None):
        self._put(Path(local).read_bytes(), path)

    def put_bytes(self, data, path):
        self._put(data, path)

    def file_id(self, path):
        return next((fid for fid, f in self.files.items() if f["path"] == path), None)

    def share_anyone(self, fid):
        self.files[fid]["shared"] = True

    # the anonymous side: what a computer with no Google account gets from a public link
    def opener(self, url):
        fid = url.split("id=")[1].split("&")[0]
        f = self.files.get(fid)
        if not f or not f["shared"]:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        return io.BytesIO(f["data"])


def _computer(root):
    paths = Paths(root)
    paths.ensure()
    settings = Settings(paths.settings)
    db = Database(paths, demo=False)
    db.open()
    return db, paths, settings


@pytest.fixture
def setup(tmp_path):
    master = tmp_path / "master"
    master.mkdir()
    studio = _computer(tmp_path / "jane")
    mary = _computer(tmp_path / "mary")
    content.save(studio[2], role="studio", folder=str(master))
    content.save(mary[2], role="student")                  # no master folder on Mary
    curriculum.load_curriculum(studio[0], DEMO_CURRICULUM)
    yield master, studio, mary, FakeDrive()
    studio[0].close()
    mary[0].close()


def _book(db, paths, settings, tmp_path, name):
    f = tmp_path / name
    f.write_text(f"Questions in {name}\n" * 3)
    out = repository.import_file(db, paths, settings, f, {"title": name, "subject_code": "MATH"})
    return repository.add_manual_item(db, {"item_type": "question", "subject_code": "MATH", "source_id": out["source_id"],
                                           "body_text": f"Question from {name}", "max_marks": 2},
                                      [{"lo_code": "DEMO-M1.1", "bloom_level": "apply", "rationale": "test"}])


def _publish_and_send(studio, drive):
    db, paths, settings = studio
    job = content.prepare_publish(db, paths, settings, "notes")
    content.run_publish(job)
    content.finish_publish(db, settings, job)
    key = sd.ensure_key(paths.root)
    st = sd.upload(drive, key, sd.load_state(paths.root), Path(job.result["path"]), job.manifest)
    st.pop("channel_changed", None)
    sd.save_state(paths.root, st)
    return job, st


def _install_remote(mary, rp, opener):
    db, paths, settings = mary
    r = content.remote(settings)
    folder = delivery.download_pack(rp, r["key"], opener=opener)
    job = content.InstallJob(content.Pack(rp.version, folder / "releases" / f"stage9-content-v{rp.version:04d}.zip"),
                             None, paths.root)
    content.run_install_files(job)
    return content.apply_install(db, paths, settings, job)


# ------------------------------------------------------------------ building blocks
def test_encryption_detects_tampering_wrong_key_and_kind():
    key = delivery.new_key()
    blob = delivery.encrypt(key, b"repository bytes", "pack")
    assert b"repository bytes" not in blob
    assert delivery.decrypt(key, blob, "pack") == b"repository bytes"
    bad = bytearray(blob)
    bad[-1] ^= 1
    for args in ((key, bytes(bad), "pack"), (delivery.new_key(), blob, "pack"), (key, blob, "channel"),
                 (key, b"<html>", "pack")):
        with pytest.raises(delivery.DeliveryError):
            delivery.decrypt(*args)
    assert delivery.self_check() == "ok"


def test_connection_file_is_checked():
    key = delivery.new_key()
    good = json.dumps(delivery.make_connection("FILEID00000001xyz", key, "Family"))
    c = delivery.parse_connection(good)
    assert c["key"] == key and c["name"] == "Family"
    for text in ("not json", json.dumps({"kind": "other"}),
                 good.replace("FILEID00000001xyz", "bad id!"),
                 json.dumps({**json.loads(good), "key": "short"}),
                 json.dumps({**json.loads(good), "format": 99})):
        with pytest.raises(delivery.DeliveryError):
            delivery.parse_connection(text)


def test_public_download_follows_the_virus_scan_page_and_rejects_other_pages():
    payload = delivery.MAGIC + b"x" * 40
    page = (b'<html><form id="download-form" action="https://drive.usercontent.google.com/download">'
            b'<input type="hidden" name="id" value="FILEID00000001xyz"><input type="hidden" name="confirm" value="t">'
            b'<input type="hidden" name="uuid" value="abc"></form></html>')
    seen = []

    def opener(url):
        seen.append(url)
        return io.BytesIO(payload if "uuid=abc" in url else page)
    assert delivery.download_public("FILEID00000001xyz", opener=opener) == payload
    assert len(seen) == 2
    with pytest.raises(delivery.DeliveryError, match="web page"):
        delivery.download_public("FILEID00000001xyz", opener=lambda url: io.BytesIO(b"<html>sign in</html>"))

    def gone(url):
        raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
    with pytest.raises(delivery.DeliveryError, match="new connection file"):
        delivery.download_public("FILEID00000001xyz", opener=gone)

    def offline(url):
        raise urllib.error.URLError("no network")
    with pytest.raises(delivery.DeliveryError, match="internet"):
        delivery.download_public("FILEID00000001xyz", opener=offline)


# ------------------------------------------------------------------ Jane to Mary, end to end
def test_jane_sends_mary_installs_without_drive_app(setup, tmp_path):
    master, studio, mary, drive = setup
    key1 = _book(*studio, tmp_path, "Paper 1.txt")
    job, st = _publish_and_send(studio, drive)
    # what sits in Drive is unreadable without the key, and shared only by link
    assert all(f["shared"] for f in drive.files.values())
    assert all(b"Paper 1" not in f["data"] and b"SQLite" not in f["data"] for f in drive.files.values())
    conn_text = sd.connection_text(st, "Family")
    assert sd.verify_public(st, opener=drive.opener)[-1].version == 1

    # Mary: some learning history before the content arrives
    mdb, mpaths, mset = mary
    curriculum.load_curriculum(mdb, DEMO_CURRICULUM)
    o = curriculum.objective(mdb, lo_code="DEMO-M1.1")
    sessions.create_session(mdb, "MATH", "tutoring", [o["lo_id"]], "chatgpt", default_plan("MATH", "tutoring"))
    before = mdb.student.execute("SELECT COUNT(*) FROM learning_sessions").fetchone()[0]

    content.set_remote(mset, delivery.parse_connection(conn_text))
    r = content.remote(mset)
    assert r["key"] == sd.key_of(st) and r["name"] == "Family"
    stored = delivery.unb64(mset.get("content")["remote"]["key"])
    assert stored[:5] in (b"PLAIN", b"DPAPI") and delivery.b64(r["key"]) not in json.dumps(mset.get("content")), \
        "the key is kept protected (Windows DPAPI), never as given in the file"
    packs = delivery.fetch_channel(r["channel"], r["key"], opener=drive.opener)
    rp = delivery.newest_after(packs, content.floor(mset))
    assert rp.version == 1 and rp.notes == "notes"
    res = _install_remote(mary, rp, drive.opener)
    assert res["version"] == 1 and res["copied"] == 0 and res["unavailable"] == []
    assert repository.get_item(mdb, item_key=key1)
    assert curriculum.curriculum_loaded(mdb)
    assert mdb.student.execute("SELECT COUNT(*) FROM learning_sessions").fetchone()[0] == before
    assert not list((mpaths.sources).rglob("*.txt")), "no original files go to Student computers"
    assert content.floor(mset) == 1
    assert delivery.newest_after(packs, content.floor(mset)) is None

    # Jane adds a paper and publishes again: same link, Mary is offered v2 only
    key2 = _book(*studio, tmp_path, "Paper 2.txt")
    channel_before = st["channel_id"]
    _, st2 = _publish_and_send(studio, drive)
    assert st2["channel_id"] == channel_before, "old connection files keep working"
    packs = delivery.fetch_channel(r["channel"], r["key"], opener=drive.opener)
    assert [p.version for p in packs] == [1, 2]
    rp = delivery.newest_after(packs, content.floor(mset))
    _install_remote(mary, rp, drive.opener)
    assert repository.get_item(mdb, item_key=key2) and content.floor(mset) == 2


def test_damaged_or_wrong_download_changes_nothing(setup, tmp_path):
    master, studio, mary, drive = setup
    _book(*studio, tmp_path, "Paper 1.txt")
    _, st = _publish_and_send(studio, drive)
    content.set_remote(mary[2], delivery.parse_connection(sd.connection_text(st, "Family")))
    rp = delivery.fetch_channel(st["channel_id"], sd.key_of(st), opener=drive.opener)[-1]
    fid = rp.file_id
    drive.files[fid]["data"] = drive.files[fid]["data"][:-5] + b"xxxxx"
    with pytest.raises(delivery.DeliveryError):
        _install_remote(mary, rp, drive.opener)
    assert content.floor(mary[2]) == 0
    # a connection file from another Studio (another key) cannot read this channel
    with pytest.raises(delivery.DeliveryError):
        delivery.fetch_channel(st["channel_id"], delivery.new_key(), opener=drive.opener)


def test_upload_failure_keeps_the_state(setup, tmp_path):
    master, studio, mary, drive = setup
    _book(*studio, tmp_path, "Paper 1.txt")
    _, st = _publish_and_send(studio, drive)
    drive.fail_upload = True
    db, paths, settings = studio
    _book(db, paths, settings, tmp_path, "Paper 2.txt")
    job = content.prepare_publish(db, paths, settings)
    content.run_publish(job)
    content.finish_publish(db, settings, job)
    from app.cloud.storage import StorageError
    with pytest.raises(StorageError):
        sd.upload(drive, sd.ensure_key(paths.root), sd.load_state(paths.root), Path(job.result["path"]), job.manifest)
    assert sd.load_state(paths.root)["packs"] == st["packs"], "nothing changes unless the upload worked"
    assert sd.ensure_key(paths.root) == sd.key_of(st), "the key is made once and kept"


# ------------------------------------------------------------------ through the real screens
def _win(tmp_path, monkeypatch, name):
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from app import edition
    from app.ui.main_window import MainWindow
    from app.ui.widgets import AppContext
    monkeypatch.setenv("STAGE9_CLASSIC_UI", "1")
    monkeypatch.setattr(edition, "EDITION", name)
    paths = Paths(tmp_path)
    paths.ensure()
    settings = Settings(paths.settings)
    settings.set("wellbeing", {"enabled": False})
    settings.set("updates", {"auto_check": False})
    db = Database(paths)
    db.open()
    return MainWindow(AppContext(paths, settings, db))


def _close(win):
    import faulthandler
    win.shutdown()
    faulthandler.cancel_dump_traceback_later()


def test_screens_jane_makes_the_file_mary_installs_by_itself(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    import app.ui.content_ui as cu
    import app.ui.google_ui as gu
    from app.cloud import manager
    drive = FakeDrive()
    said = []
    monkeypatch.setattr(delivery, "_open", drive.opener)          # the public download goes to the stand-in
    for mod in (cu, gu):
        monkeypatch.setattr(mod, "info", lambda p, t, m: said.append(("info", t, m)))
        monkeypatch.setattr(mod, "warn", lambda p, t, m: said.append(("warn", t, m)))
    monkeypatch.setattr(cu, "ask", lambda *a, **k: True)
    monkeypatch.setattr(manager, "status", lambda paths, settings: {"connected": True, "key_loaded": True,
                        "account": "me@example.com", "root_name": "Stage 9 Library", "last_test": None,
                        "last_test_ok": None, "last_test_note": None})
    monkeypatch.setattr(manager, "google_storage", lambda paths, settings: drive)
    conn_file = tmp_path / "Stage 9 connection - Family.s9connect"
    monkeypatch.setattr(gu, "save_connection_path", lambda parent, name: str(conn_file))
    from PySide6.QtWidgets import QInputDialog
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: ("Family", True)))

    # Jane (Stage 9 Studio): publish - the pack is also sent to Google Drive - then make the connection file
    master = tmp_path / "master"
    master.mkdir()
    jane = _win(tmp_path / "jane", monkeypatch, "studio")
    try:
        content.save(jane.ctx.settings, folder=str(master))
        curriculum.load_curriculum(jane.ctx.db, DEMO_CURRICULUM)
        key = _book(jane.ctx.db, jane.ctx.paths, jane.ctx.settings, tmp_path, "Paper 1.txt")
        monkeypatch.setattr(cu.QDialog, "exec", lambda self: 1)
        assert cu.publish_flow(jane, jane.ctx)
        assert any("also sent to Google Drive" in m[2] for m in said), said
        card = jane.pages["settings"].google_card
        card.refresh()
        assert not card.btn_conn.isHidden() and not card.btn_send.isHidden()
        assert "v1" in card.delivery.text()
        card._make_connection()
        assert conn_file.exists()
        assert said[-1][1] == "Connection file ready", said[-1]
    finally:
        _close(jane)

    # Mary (Stage 9 Tutor, no Drive app): load the file once; content then installs by itself
    said.clear()
    mary = _win(tmp_path / "mary", monkeypatch, "student")
    try:
        assert cu.load_connection_file(mary, mary.ctx, str(conn_file))
        mcard = mary.pages["settings"].content_card
        mcard.refresh()
        assert "Family" in mcard.status.text() and "v1" in mcard.status.text()
        assert not mcard.form.isRowVisible(mcard.folder_row), "no Drive folder needed"
        mary.maybe_check_content()
        for _ in range(200):                                   # background check, then automatic install
            QApplication.processEvents()
            if content.floor(mary.ctx.settings) == 1:
                break
            import time
            time.sleep(0.02)
        assert content.floor(mary.ctx.settings) == 1, said
        assert repository.get_item(mary.ctx.db, item_key=key)
        assert not mary.content_btn.isVisible()
        assert not [m for m in said if m[0] == "warn"], said
    finally:
        _close(mary)


def test_mary_switches_over_by_herself_through_the_shared_folder(tmp_path, monkeypatch):
    """No file to carry: Jane's publish leaves the connection in the master folder; Mary's Tutor, still set to
    that folder, switches to Google Drive delivery and installs the content without anyone doing anything."""
    from PySide6.QtWidgets import QApplication
    import app.ui.content_ui as cu
    from app.cloud import manager
    drive = FakeDrive()
    said = []
    monkeypatch.setattr(delivery, "_open", drive.opener)
    monkeypatch.setattr(cu, "info", lambda p, t, m: said.append(("info", t, m)))
    monkeypatch.setattr(cu, "warn", lambda p, t, m: said.append(("warn", t, m)))
    monkeypatch.setattr(manager, "status", lambda paths, settings: {"connected": True})
    monkeypatch.setattr(manager, "google_storage", lambda paths, settings: drive)
    master = tmp_path / "master"
    master.mkdir()
    jane = _win(tmp_path / "jane", monkeypatch, "studio")
    try:
        content.save(jane.ctx.settings, folder=str(master))
        curriculum.load_curriculum(jane.ctx.db, DEMO_CURRICULUM)
        key = _book(jane.ctx.db, jane.ctx.paths, jane.ctx.settings, tmp_path, "Paper 1.txt")
        monkeypatch.setattr(cu.QDialog, "exec", lambda self: 1)
        assert cu.publish_flow(jane, jane.ctx)
        assert (master / cu.FOLDER_CONNECTION).exists()
        assert any("switch over by themselves" in m[2] for m in said), said
    finally:
        _close(jane)
    mary = _win(tmp_path / "mary", monkeypatch, "student")
    try:
        content.save(mary.ctx.settings, folder=str(master))      # Mary as she is today: on the shared folder
        assert not content.remote(mary.ctx.settings)
        mary.maybe_check_content()
        for _ in range(200):
            QApplication.processEvents()
            if content.floor(mary.ctx.settings) == 1:
                break
            import time
            time.sleep(0.02)
        assert content.remote(mary.ctx.settings)["name"] == "Family"
        assert content.floor(mary.ctx.settings) == 1
        assert repository.get_item(mary.ctx.db, item_key=key)
        assert not [m for m in said if m[0] == "warn"], said
        # from now on the folder is not needed: content keeps coming through the connection
        content.save(mary.ctx.settings, folder="")
        mcard = mary.pages["settings"].content_card
        mcard.refresh()
        assert "Family" in mcard.status.text()
    finally:
        _close(mary)
