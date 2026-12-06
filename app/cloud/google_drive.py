"""Google Drive through Google's API (Drive v3, plain HTTPS - no extra libraries).

The library lives in a folder the app creates in the owner's My Drive ("CamJr Library" by default).
With the drive.file permission the app only ever sees what it created itself. Folder ids are found by
name under their parent and cached for the session."""
from __future__ import annotations

import json
import threading
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

from app.cloud.google_auth import AuthError, Session
from app.cloud.storage import Entry, StorageError, split

API = "https://www.googleapis.com/drive/v3"
UPLOAD = "https://www.googleapis.com/upload/drive/v3"
FOLDER = "application/vnd.google-apps.folder"
CHUNK = 8 * 1024 * 1024
SIMPLE_LIMIT = 5 * 1024 * 1024
TIMEOUT = 60
ROOT_NAME = "CamJr Library"
LEGACY_ROOT_NAME = "Stage 9 Library"       # the folder's name before release R (found by its saved id, or by this name)


def _q(s: str) -> str:
    return s.replace("\\", "\\\\").replace("'", "\\'")


class GoogleDriveStorage:
    kind = "google"

    def __init__(self, session: Session, root_name: str = ROOT_NAME, root_id: str | None = None):
        self.session = session
        self.root_name = root_name
        self.root_id = root_id
        self._ids: dict[tuple[str, ...], str] = {}
        self._lock = threading.Lock()
        self.account: str | None = None

    # ---------------------------------------------------------------- http
    def _request(self, method: str, url: str, data: bytes | None = None, headers: dict | None = None,
                 raw: bool = False, retry: bool = True):
        h = {"Authorization": f"Bearer {self.session.access_token()}"}
        h.update(headers or {})
        req = urllib.request.Request(url, data=data, headers=h, method=method)
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                body = r.read()
                if raw:
                    return body, dict(r.headers)
                return json.loads(body.decode("utf-8")) if body else {}
        except urllib.error.HTTPError as exc:
            if exc.code == 401 and retry:
                self.session.access_token(force=True)
                return self._request(method, url, data, headers, raw, retry=False)
            try:
                msg = json.loads(exc.read().decode("utf-8")).get("error", {}).get("message", "")
            except Exception:  # noqa: BLE001
                msg = ""
            if exc.code == 404:
                raise StorageError("Not found in Google Drive." + (f" ({msg})" if msg else ""))
            if exc.code == 403 and "storage" in msg.lower():
                raise StorageError("Your Google Drive is full.")
            raise StorageError(f"Google Drive refused the request ({exc.code}{': ' + msg if msg else ''}).")
        except urllib.error.URLError as exc:
            raise StorageError(f"Google Drive could not be reached. Check the internet connection ({exc.reason}).")
        except AuthError as exc:
            raise StorageError(str(exc))

    def _find(self, name: str, parent: str, folder: bool | None = None) -> dict | None:
        q = f"name='{_q(name)}' and '{parent}' in parents and trashed=false"
        if folder is True:
            q += f" and mimeType='{FOLDER}'"
        elif folder is False:
            q += f" and mimeType!='{FOLDER}'"
        res = self._request("GET", f"{API}/files?" + urllib.parse.urlencode(
            {"q": q, "fields": "files(id,name,mimeType,size,modifiedTime)", "spaces": "drive", "pageSize": 10}))
        files = res.get("files") or []
        return files[0] if files else None

    def _mkdir(self, name: str, parent: str) -> str:
        meta = json.dumps({"name": name, "mimeType": FOLDER, "parents": [parent]}).encode()
        return self._request("POST", f"{API}/files?fields=id", meta, {"Content-Type": "application/json"})["id"]

    # --------------------------------------------------------------- folders
    def root(self) -> str:
        with self._lock:
            if self.root_id:
                return self.root_id
            found = self._find(self.root_name, "root", folder=True)
            if not found and self.root_name == ROOT_NAME:
                found = self._find(LEGACY_ROOT_NAME, "root", folder=True)     # not renamed in Drive yet
            self.root_id = found["id"] if found else self._mkdir(self.root_name, "root")
            return self.root_id

    def _folder_id(self, parts: list[str], create: bool) -> str | None:
        cur = self.root()
        for i in range(len(parts)):
            key = tuple(parts[: i + 1])
            if key in self._ids:
                cur = self._ids[key]
                continue
            found = self._find(parts[i], cur, folder=True)
            if found:
                cur = found["id"]
            elif create:
                cur = self._mkdir(parts[i], cur)
            else:
                return None
            self._ids[key] = cur
        return cur

    def _file(self, path: str) -> tuple[str | None, dict | None, list[str]]:
        parts = split(path)
        if not parts:
            raise StorageError("A file name is needed.")
        parent = self._folder_id(parts[:-1], create=False)
        if parent is None:
            return None, None, parts
        return parent, self._find(parts[-1], parent, folder=False), parts

    # ------------------------------------------------------------- interface
    def describe(self) -> str:
        return f"Google Drive{' (' + self.account + ')' if self.account else ''}: {self.root_name}"

    def about(self) -> str:
        res = self._request("GET", f"{API}/about?fields=user(emailAddress,displayName)")
        self.account = (res.get("user") or {}).get("emailAddress")
        return self.account or "your Google account"

    def ensure_folder(self, path: str) -> None:
        self._folder_id(split(path), create=True)

    def list(self, path: str = "") -> list[Entry]:
        fid = self._folder_id(split(path), create=False)
        if fid is None:
            return []
        out, token = [], None
        while True:
            params = {"q": f"'{fid}' in parents and trashed=false", "spaces": "drive", "pageSize": 200,
                      "fields": "nextPageToken,files(name,mimeType,size,modifiedTime)", "orderBy": "name"}
            if token:
                params["pageToken"] = token
            res = self._request("GET", f"{API}/files?" + urllib.parse.urlencode(params))
            for f in res.get("files") or []:
                out.append(Entry(f["name"], f["mimeType"] == FOLDER, int(f["size"]) if f.get("size") else None,
                                 f.get("modifiedTime")))
            token = res.get("nextPageToken")
            if not token:
                return out

    def exists(self, path: str) -> bool:
        parts = split(path)
        parent = self._folder_id(parts[:-1], create=False)
        return parent is not None and self._find(parts[-1], parent) is not None

    def put_bytes(self, data: bytes, path: str) -> None:
        parts = split(path)
        parent = self._folder_id(parts[:-1], create=True)
        existing = self._find(parts[-1], parent, folder=False)
        self._upload_small(data, parts[-1], parent, existing["id"] if existing else None)

    def _upload_small(self, data: bytes, name: str, parent: str, file_id: str | None) -> str:
        boundary = "camjr-" + uuid.uuid4().hex
        meta = {"name": name} if file_id else {"name": name, "parents": [parent]}
        body = (f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n{json.dumps(meta)}\r\n"
                f"--{boundary}\r\nContent-Type: application/octet-stream\r\n\r\n").encode() + data + \
            f"\r\n--{boundary}--\r\n".encode()
        url = (f"{UPLOAD}/files/{file_id}?uploadType=multipart&fields=id" if file_id
               else f"{UPLOAD}/files?uploadType=multipart&fields=id")
        return self._request("PATCH" if file_id else "POST", url, body,
                             {"Content-Type": f"multipart/related; boundary={boundary}"})["id"]

    def put_file(self, local: Path, path: str, progress=None) -> None:
        local = Path(local)
        size = local.stat().st_size
        parts = split(path)
        parent = self._folder_id(parts[:-1], create=True)
        existing = self._find(parts[-1], parent, folder=False)
        if size <= SIMPLE_LIMIT:
            self._upload_small(local.read_bytes(), parts[-1], parent, existing["id"] if existing else None)
            if progress:
                progress(size, size)
            return
        # resumable upload in chunks
        meta = {"name": parts[-1]} if existing else {"name": parts[-1], "parents": [parent]}
        url = (f"{UPLOAD}/files/{existing['id']}?uploadType=resumable" if existing
               else f"{UPLOAD}/files?uploadType=resumable")
        _, headers = self._request("PATCH" if existing else "POST", url, json.dumps(meta).encode(),
                                   {"Content-Type": "application/json; charset=UTF-8",
                                    "X-Upload-Content-Length": str(size)}, raw=True)
        session_url = headers.get("Location") or headers.get("location")
        if not session_url:
            raise StorageError("Google Drive did not start the upload.")
        sent = 0
        with open(local, "rb") as f:
            while sent < size:
                chunk = f.read(CHUNK)
                end = sent + len(chunk) - 1
                req = urllib.request.Request(session_url, data=chunk, method="PUT", headers={
                    "Content-Length": str(len(chunk)), "Content-Range": f"bytes {sent}-{end}/{size}"})
                try:
                    urllib.request.urlopen(req, timeout=TIMEOUT).close()
                except urllib.error.HTTPError as exc:
                    if exc.code != 308:          # 308 = "resume incomplete": send the next chunk
                        raise StorageError(f"Uploading {parts[-1]} failed ({exc.code}).")
                except urllib.error.URLError as exc:
                    raise StorageError(f"Uploading {parts[-1]} was interrupted ({exc.reason}).")
                sent = end + 1
                if progress:
                    progress(sent, size)

    def get_bytes(self, path: str) -> bytes:
        _, f, _ = self._file(path)
        if not f:
            raise StorageError(f"{path} is not in Google Drive.")
        body, _ = self._request("GET", f"{API}/files/{f['id']}?alt=media", raw=True)
        return body

    def get_file(self, path: str, local: Path, progress=None) -> None:
        data = self.get_bytes(path)
        local = Path(local)
        local.parent.mkdir(parents=True, exist_ok=True)
        tmp = local.with_name(local.name + ".partial")
        tmp.write_bytes(data)
        tmp.replace(local)
        if progress:
            progress(len(data), len(data))

    # ------------------------------------------------- v0.13.0: delivery to Student computers
    def file_id(self, path: str) -> str | None:
        _, f, _ = self._file(path)
        return f["id"] if f else None

    def share_anyone(self, file_id: str) -> None:
        """Anyone with the link can download this file (it is encrypted; only the app's key opens it).
        drive.file allows this for files the app created itself."""
        meta = json.dumps({"role": "reader", "type": "anyone", "allowFileDiscovery": False}).encode()
        self._request("POST", f"{API}/files/{file_id}/permissions?fields=id", meta,
                      {"Content-Type": "application/json"})

    def delete(self, path: str) -> None:
        parts = split(path)
        parent = self._folder_id(parts[:-1], create=False)
        if parent is None:
            return
        f = self._find(parts[-1], parent)
        if f:
            self._request("DELETE", f"{API}/files/{f['id']}")
            self._ids = {k: v for k, v in self._ids.items() if v != f["id"]}
