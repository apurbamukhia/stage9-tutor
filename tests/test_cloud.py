"""v0.10.0: storage interface, Google sign-in (OAuth with PKCE + loopback) and Google Drive storage,
tested against small local stand-ins for Google's servers."""
import base64
import hashlib
import json
import re
import sys
import threading
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.cloud import google_auth, google_drive, manager
from app.cloud.storage import FolderStorage, StorageError, connection_test

KEY = {"installed": {"client_id": "abc.apps.googleusercontent.com", "client_secret": "s3cret",
                     "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                     "token_uri": "https://oauth2.googleapis.com/token", "redirect_uris": ["http://localhost"]}}


# ----------------------------------------------------------- stand-in Google
class FakeGoogle:
    """Token endpoint + the parts of Drive v3 the app uses."""

    def __init__(self):
        self.files = {}           # id -> {name, mimeType, parents, data}
        self.n = 0
        self.uploads = {}
        self.codes = {}
        self.refresh_calls = 0
        self.expect_verifier = None
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, obj=None, raw=None, headers=None):
                body = raw if raw is not None else (json.dumps(obj).encode() if obj is not None else b"")
                self.send_response(code)
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _body(self):
                return self.rfile.read(int(self.headers.get("Content-Length") or 0))

            def _auth(self):
                return self.headers.get("Authorization") == "Bearer ACCESS"

            def do_POST(self):  # noqa: N802
                u = urllib.parse.urlparse(self.path)
                q = urllib.parse.parse_qs(u.query)
                body = self._body()
                if u.path == "/token":
                    f = urllib.parse.parse_qs(body.decode())
                    if f["grant_type"][0] == "authorization_code":
                        ch = fake.codes.get(f["code"][0])
                        ok = ch and base64.urlsafe_b64encode(hashlib.sha256(f["code_verifier"][0].encode()).digest()
                                                             ).rstrip(b"=").decode() == ch
                        return self._send(200, {"access_token": "ACCESS", "expires_in": 3600,
                                                "refresh_token": "REFRESH"}) if ok else self._send(400, {"error": "invalid_grant"})
                    fake.refresh_calls += 1
                    if f["refresh_token"][0] != "REFRESH":
                        return self._send(400, {"error": "invalid_grant"})
                    return self._send(200, {"access_token": "ACCESS", "expires_in": 3600})
                if not self._auth():
                    return self._send(401, {"error": {"message": "bad token"}})
                if u.path == "/drive/v3/files":
                    meta = json.loads(body)
                    return self._send(200, {"id": fake.add(meta["name"], meta["mimeType"], meta["parents"][0])})
                if u.path == "/upload/drive/v3/files" and q["uploadType"][0] == "multipart":
                    meta, data = fake.multipart(body, self.headers["Content-Type"])
                    return self._send(200, {"id": fake.add(meta["name"], "application/octet-stream", meta["parents"][0], data)})
                if u.path == "/upload/drive/v3/files" and q["uploadType"][0] == "resumable":
                    meta = json.loads(body)
                    sid = f"up{len(fake.uploads)}"
                    fake.uploads[sid] = {"meta": meta, "data": b"", "size": int(self.headers["X-Upload-Content-Length"])}
                    return self._send(200, {}, headers={"Location": f"{fake.base}/session/{sid}"})
                self._send(404, {"error": {"message": "no route"}})

            def do_PATCH(self):  # noqa: N802
                u = urllib.parse.urlparse(self.path)
                body = self._body()
                if not self._auth():
                    return self._send(401, {})
                fid = u.path.rsplit("/", 1)[1]
                meta, data = fake.multipart(body, self.headers["Content-Type"])
                fake.files[fid]["data"] = data
                return self._send(200, {"id": fid})

            def do_PUT(self):  # noqa: N802
                sid = self.path.rsplit("/", 1)[1]
                up = fake.uploads[sid]
                up["data"] += self._body()
                if len(up["data"]) < up["size"]:
                    return self._send(308, raw=b"", headers={"Range": f"bytes=0-{len(up['data']) - 1}"})
                fid = fake.add(up["meta"]["name"], "application/octet-stream", up["meta"]["parents"][0], up["data"])
                return self._send(200, {"id": fid})

            def do_GET(self):  # noqa: N802
                u = urllib.parse.urlparse(self.path)
                q = urllib.parse.parse_qs(u.query)
                if not self._auth():
                    return self._send(401, {})
                if u.path == "/drive/v3/about":
                    return self._send(200, {"user": {"emailAddress": "owner@example.com", "displayName": "Owner"}})
                if u.path == "/drive/v3/files":
                    return self._send(200, {"files": fake.query(q["q"][0])})
                m = re.fullmatch(r"/drive/v3/files/([^/]+)", u.path)
                if m and q.get("alt") == ["media"]:
                    return self._send(200, raw=fake.files[m.group(1)]["data"])
                self._send(404, {"error": {"message": "no route"}})

            def do_DELETE(self):  # noqa: N802
                if not self._auth():
                    return self._send(401, {})
                fake.files.pop(self.path.rsplit("/", 1)[1], None)
                self._send(204)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def add(self, name, mime, parent, data=b""):
        self.n += 1
        fid = f"f{self.n}"
        self.files[fid] = {"name": name, "mimeType": mime, "parents": [parent], "data": data}
        return fid

    @staticmethod
    def multipart(body, ctype):
        boundary = ctype.split("boundary=")[1].encode()
        parts = [p for p in body.split(b"--" + boundary) if p.strip(b"\r\n-")]
        meta = json.loads(parts[0].split(b"\r\n\r\n", 1)[1].strip())
        data = parts[1].split(b"\r\n\r\n", 1)[1][:-2]
        return meta, data

    def query(self, q):
        name = re.search(r"name='((?:[^'\\]|\\.)*)'", q)
        parent = re.search(r"'([^']+)' in parents", q).group(1)
        out = []
        for fid, f in self.files.items():
            if parent not in f["parents"]:
                continue
            if name and f["name"] != name.group(1).replace("\\'", "'"):
                continue
            if "mimeType='application/vnd.google-apps.folder'" in q and f["mimeType"] != google_drive.FOLDER:
                continue
            if "mimeType!='application/vnd.google-apps.folder'" in q and f["mimeType"] == google_drive.FOLDER:
                continue
            out.append({"id": fid, "name": f["name"], "mimeType": f["mimeType"], "size": str(len(f["data"]))})
        return out


@pytest.fixture
def fake(monkeypatch):
    g = FakeGoogle()
    monkeypatch.setattr(google_drive, "API", g.base + "/drive/v3")
    monkeypatch.setattr(google_drive, "UPLOAD", g.base + "/upload/drive/v3")
    monkeypatch.setattr(google_auth, "REVOKE_URI", g.base + "/revoke")      # tests never reach Google
    yield g
    g.server.shutdown()


def _client(fake):
    return google_auth.Client("abc", "s3cret", fake.base + "/auth", fake.base + "/token")


def _browser(fake):
    """Plays the part of the person clicking Allow: Google redirects back to the app with a code."""
    def open_browser(url):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        assert q["scope"] == [google_auth.SCOPE] and q["code_challenge_method"] == ["S256"]
        fake.codes["CODE1"] = q["code_challenge"][0]
        back = q["redirect_uri"][0] + "/?" + urllib.parse.urlencode({"code": "CODE1", "state": q["state"][0]})
        threading.Thread(target=lambda: urllib.request.urlopen(back, timeout=10).read(), daemon=True).start()
    return open_browser


# ----------------------------------------------------------------- tests
def test_sign_in_key_must_be_a_desktop_client(tmp_path):
    good = tmp_path / "client.json"
    good.write_text(json.dumps(KEY))
    c = google_auth.save_client(tmp_path, good)
    assert c.client_id.startswith("abc") and google_auth.load_client(tmp_path).client_secret == "s3cret"
    web = tmp_path / "web.json"
    web.write_text(json.dumps({"web": KEY["installed"]}))
    with pytest.raises(google_auth.AuthError, match="Desktop app"):
        google_auth.save_client(tmp_path, web)
    with pytest.raises(google_auth.AuthError):
        google_auth.parse_client("not json")


def test_token_is_stored_protected_and_round_trips(tmp_path):
    # A long, distinctive token: a 2-letter one ("R1") could turn up by chance in the encrypted bytes
    # (it did once on the build machine), which made this test fail now and then.
    token = "refresh-token-Stage9-7f3a9c1e5b2d4086"
    google_auth.save_token(tmp_path, {"refresh_token": token})
    raw = (tmp_path / google_auth.TOKEN_FILE).read_bytes()
    assert raw.startswith(b"DPAPI" if sys.platform == "win32" else b"PLAIN")
    if sys.platform == "win32":
        assert token.encode() not in raw and b"refresh_token" not in raw, \
            "the refresh token must not be readable in the file"
    assert google_auth.load_token(tmp_path) == {"refresh_token": token}


def test_browser_sign_in_with_pkce(fake, tmp_path):
    tok = google_auth.sign_in(_client(fake), open_browser=_browser(fake), timeout=20)
    assert tok["refresh_token"] == "REFRESH"


def test_sign_in_rejects_a_wrong_state(fake):
    def evil(url):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        back = q["redirect_uri"][0] + "/?code=X&state=forged"
        threading.Thread(target=lambda: urllib.request.urlopen(back, timeout=10).read(), daemon=True).start()
    with pytest.raises(google_auth.AuthError, match="did not match"):
        google_auth.sign_in(_client(fake), open_browser=evil, timeout=20)


def test_session_refreshes_access_tokens(fake, tmp_path):
    google_auth.save_token(tmp_path, {"refresh_token": "REFRESH"})
    s = google_auth.Session(tmp_path, _client(fake))
    assert s.connected() and s.access_token() == "ACCESS" and s.access_token() == "ACCESS"
    assert fake.refresh_calls == 1, "a valid access token is reused"
    google_auth.save_token(tmp_path, {"refresh_token": "OLD"})
    with pytest.raises(google_auth.AuthError, match="Connect the Google account again"):
        s.access_token(force=True)


def test_drive_storage_full_cycle(fake, tmp_path, monkeypatch):
    google_auth.save_token(tmp_path, {"refresh_token": "REFRESH"})
    store = google_drive.GoogleDriveStorage(google_auth.Session(tmp_path, _client(fake)))
    assert store.about() == "owner@example.com"
    root = store.root()
    assert fake.files[root]["name"] == "Stage 9 Library" and fake.files[root]["parents"] == ["root"]
    # the same library folder is found again, not created twice
    assert google_drive.GoogleDriveStorage(google_auth.Session(tmp_path, _client(fake))).root() == root
    store.put_bytes(b"hello", "Originals/Maths/O'Brien notes.txt")
    assert store.get_bytes("Originals/Maths/O'Brien notes.txt") == b"hello"
    store.put_bytes(b"hello again", "Originals/Maths/O'Brien notes.txt")       # replaces, not a second copy
    assert [e.name for e in store.list("Originals/Maths")] == ["O'Brien notes.txt"]
    assert store.get_bytes("Originals/Maths/O'Brien notes.txt") == b"hello again"
    assert store.exists("Originals/Maths/O'Brien notes.txt") and not store.exists("Originals/Maths/none.txt")
    # a big file goes up in chunks (resumable upload)
    monkeypatch.setattr(google_drive, "SIMPLE_LIMIT", 10)
    monkeypatch.setattr(google_drive, "CHUNK", 7)
    big = tmp_path / "big.pdf"
    big.write_bytes(bytes(range(256)) * 3)
    seen = []
    store.put_file(big, "releases/big.pdf", progress=lambda a, b: seen.append(a))
    assert store.get_bytes("releases/big.pdf") == big.read_bytes() and seen[-1] == big.stat().st_size
    out = tmp_path / "back" / "big.pdf"
    store.get_file("releases/big.pdf", out)
    assert out.read_bytes() == big.read_bytes()
    store.delete("releases/big.pdf")
    assert not store.exists("releases/big.pdf")
    assert "Write, read back and delete" in connection_test(store)
    with pytest.raises(StorageError):
        store.get_bytes("nowhere/file.txt")


def test_connect_and_test_through_the_manager(fake, tmp_path, monkeypatch):
    from app.config import Paths, Settings
    paths = Paths(tmp_path)
    paths.ensure()
    settings = Settings(paths.settings)
    key = tmp_path / "key.json"
    key.write_text(json.dumps({"installed": {"client_id": "abc", "client_secret": "s3cret",
                                             "auth_uri": fake.base + "/auth", "token_uri": fake.base + "/token"}}))
    google_auth.save_client(paths.root, key)
    assert manager.status(paths, settings) == {**manager.status(paths, settings), "key_loaded": True, "connected": False}
    res = manager.connect(paths, manager.config(settings), open_browser=_browser(fake))
    assert res["account"] == "owner@example.com" and res["root_id"]
    manager.save(settings, **res)
    st = manager.status(paths, settings)
    assert st["connected"] and st["account"] == "owner@example.com"
    t = manager.test(manager.google_storage(paths, settings))
    assert t["last_test_ok"] is True and "Write, read back" in t["last_test_note"]
    google_auth.forget(paths.root)
    assert not manager.status(paths, settings)["connected"]


def test_folder_storage_and_its_test(tmp_path):
    store = FolderStorage(tmp_path)
    store.put_bytes(b"x", "a/b/c.txt")
    assert store.get_bytes("a/b/c.txt") == b"x" and [e.name for e in store.list("a/b")] == ["c.txt"]
    assert "worked" in connection_test(store)
    with pytest.raises(StorageError):
        store.get_bytes("../outside.txt")
    with pytest.raises(StorageError, match="not available"):
        FolderStorage(tmp_path / "missing").list()


def test_settings_card_only_on_studio(tmp_path, monkeypatch):
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from app.config import Paths, Settings
    from app.core import content
    from app.db.connection import Database
    from app.ui.pages_settings import SettingsPage
    from app.ui.widgets import AppContext
    paths = Paths(tmp_path)
    paths.ensure()
    settings = Settings(paths.settings)
    db = Database(paths)
    db.open()
    try:
        page = SettingsPage(AppContext(paths, settings, db))
        page.refresh()
        assert page.google_card.frame.isHidden()
        content.save(settings, role="studio", folder=str(tmp_path))
        page.refresh()
        assert not page.google_card.frame.isHidden()
        assert "Setup guide" in page.google_card.state.text() or "Not set up" in page.google_card.state.text()
    finally:
        db.close()
