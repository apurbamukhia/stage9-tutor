"""Content packs delivered through Google Drive without the Drive app (v0.13.0, decision 2B of 29 Nov 2026).

The Studio encrypts each content pack and uploads it to its own Drive folder ("Stage 9 Library/Delivery"),
shared as "anyone with the link". A small encrypted *channel* file in the same folder keeps the same link for
good and always lists the newest packs. A *connection file* made on the Studio carries the channel's link and
the key. Stage 9 Tutor loads it once; from then on it downloads with no Google account, no sign-in and no
Drive app. Without the key the files in Drive are unreadable.

This module is in both apps: encryption, the connection file, the channel, and the public download.
It never touches the database or Qt, so the window can run every slow part on a background thread.
The Studio's upload side is app/cloud/delivery.py.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

MAGIC = b"S9E1"
CONNECTION_KIND = "stage9-connection"
FORMAT = 1
TIMEOUT = 60
CHUNK = 1 << 20
DOWNLOAD_URLS = (
    "https://drive.usercontent.google.com/download?id={id}&export=download&confirm=t",
    "https://drive.google.com/uc?export=download&id={id}",
)
PACK_NAME = "stage9-content-v{version:04d}.s9p"
CHANNEL_NAME = "channel.s9c"
FOLDER = "Delivery"
ID_RE = re.compile(r"^[A-Za-z0-9_-]{10,200}$")


class DeliveryError(Exception):
    pass


# ------------------------------------------------------------------ encryption (AES-256-GCM)
def new_key() -> bytes:
    return secrets.token_bytes(32)


def _aes(key: bytes):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    if len(key) != 32:
        raise DeliveryError("The content key is not valid.")
    return AESGCM(key)


def encrypt(key: bytes, data: bytes, kind: str) -> bytes:
    """kind ('pack' or 'channel') is bound to the data, so one can never be passed off as the other."""
    nonce = secrets.token_bytes(12)
    return MAGIC + nonce + _aes(key).encrypt(nonce, data, MAGIC + kind.encode())


def decrypt(key: bytes, blob: bytes, kind: str) -> bytes:
    from cryptography.exceptions import InvalidTag
    if not blob.startswith(MAGIC) or len(blob) < len(MAGIC) + 12 + 16:
        raise DeliveryError("This is not a Stage 9 content file.")
    nonce = blob[4:16]
    try:
        return _aes(key).decrypt(nonce, blob[16:], MAGIC + kind.encode())
    except InvalidTag:
        raise DeliveryError("The content could not be opened: the connection file does not match, or the "
                            "download is damaged.")


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii")


def unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text.encode("ascii"))


# ------------------------------------------------------------------ connection file
def make_connection(channel_id: str, key: bytes, name: str) -> dict:
    return {"kind": CONNECTION_KIND, "format": FORMAT, "name": name.strip() or "Stage 9 Library",
            "channel": channel_id, "key": b64(key), "created_at": datetime.now().isoformat(timespec="seconds")}


def parse_connection(text: str) -> dict:
    """Check a connection file. Returns {"name", "channel", "key" (bytes), "created_at"}."""
    try:
        d = json.loads(text)
    except (ValueError, TypeError):
        raise DeliveryError("This is not a Stage 9 connection file.")
    if not isinstance(d, dict) or d.get("kind") != CONNECTION_KIND:
        raise DeliveryError("This is not a Stage 9 connection file.")
    if int(d.get("format") or 0) > FORMAT:
        raise DeliveryError("This connection file needs a newer version of the app. Update the app first.")
    channel = str(d.get("channel") or "")
    if not ID_RE.match(channel):
        raise DeliveryError("The connection file is damaged (no valid link).")
    try:
        key = unb64(str(d.get("key") or ""))
    except (ValueError, TypeError):
        key = b""
    if len(key) != 32:
        raise DeliveryError("The connection file is damaged (no valid key).")
    return {"name": str(d.get("name") or "Stage 9 Library"), "channel": channel, "key": key,
            "created_at": d.get("created_at")}


# ------------------------------------------------------------------ channel
def build_channel(packs: list[dict]) -> bytes:
    """packs: newest last; each {"version", "file_id", "sha256", "size", "created_at", "notes", "publisher",
    "app_version", "repo_schema"} - sha256 and size are those of the decrypted zip."""
    return json.dumps({"format": FORMAT, "updated_at": datetime.now().isoformat(timespec="seconds"),
                       "packs": packs[-5:]}, ensure_ascii=False).encode("utf-8")


@dataclass
class RemotePack:
    version: int
    file_id: str
    sha256: str
    size: int
    created_at: str | None = None
    notes: str = ""
    publisher: str = ""
    repo_schema: int = 0


def read_channel(key: bytes, blob: bytes) -> list[RemotePack]:
    data = json.loads(decrypt(key, blob, "channel").decode("utf-8"))
    if int(data.get("format") or 0) > FORMAT:
        raise DeliveryError("The Studio uses a newer version of the app. Update this app first.")
    out = []
    for p in data.get("packs") or []:
        if ID_RE.match(str(p.get("file_id") or "")):
            out.append(RemotePack(int(p["version"]), p["file_id"], str(p["sha256"]), int(p.get("size") or 0),
                                  p.get("created_at"), p.get("notes") or "", p.get("publisher") or "",
                                  int(p.get("repo_schema") or 0)))
    return sorted(out, key=lambda r: r.version)


# ------------------------------------------------------------------ public download (no sign-in)
def _open(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": "Stage9Tutor", "Cache-Control": "no-cache"})
    return urllib.request.urlopen(req, timeout=TIMEOUT)


def _read(resp, progress=None, size_hint: int = 0) -> bytes:
    chunks, got = [], 0
    while True:
        block = resp.read(CHUNK)
        if not block:
            break
        chunks.append(block)
        got += len(block)
        if progress:
            progress(got, size_hint)
    return b"".join(chunks)


def _confirm_url(html: str, file_id: str) -> str | None:
    """Google's 'can't scan this file for viruses' page: follow its download form."""
    action = re.search(r'action="([^"]+)"', html)
    fields = dict(re.findall(r'name="([^"]+)"\s+value="([^"]*)"', html))
    if action and fields:
        return action.group(1).replace("&amp;", "&") + "?" + urllib.parse.urlencode(fields)
    m = re.search(r"confirm=([0-9A-Za-z_-]+)", html)
    if m:
        return f"https://drive.google.com/uc?export=download&confirm={m.group(1)}&id={file_id}"
    return None


def download_public(file_id: str, progress=None, size_hint: int = 0, opener=None) -> bytes:
    """Download a file shared as 'anyone with the link'. Only Stage 9 content files are accepted."""
    if not ID_RE.match(file_id or ""):
        raise DeliveryError("Not a valid Google Drive link.")
    opener = opener or _open
    last = "no answer"
    for template in DOWNLOAD_URLS:
        url = template.format(id=urllib.parse.quote(file_id))
        for _ in range(2):                       # the second round follows a confirmation page
            try:
                with opener(url) as resp:
                    body = _read(resp, progress, size_hint)
            except urllib.error.HTTPError as exc:
                last = f"Google Drive answered {exc.code}"
                if exc.code == 404:
                    last = ("The content is not in Google Drive any more (or the link is no longer shared). "
                            "Ask for a new connection file.")
                break
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                raise DeliveryError(f"Google Drive could not be reached. Check the internet connection "
                                    f"({getattr(exc, 'reason', exc)}).")
            if body.startswith(MAGIC):
                return body
            nxt = _confirm_url(body[:200000].decode("utf-8", "replace"), file_id)
            if not nxt:
                last = "Google Drive returned a web page instead of the file"
                break
            url = nxt
    raise DeliveryError(f"The content could not be downloaded: {last}.")


# ------------------------------------------------------------------ the Student side
def fetch_channel(channel_id: str, key: bytes, opener=None) -> list[RemotePack]:
    return read_channel(key, download_public(channel_id, opener=opener))


def newest_after(packs: list[RemotePack], floor: int) -> RemotePack | None:
    newer = [p for p in packs if p.version > floor]
    return newer[-1] if newer else None


def download_pack(rp: RemotePack, key: bytes, progress=None, opener=None) -> Path:
    """Download, decrypt and check one pack. Returns the folder holding stage9-content-vNNNN.zip and its .sha256,
    laid out like the master folder's releases/ so the normal install reads it. The caller removes the folder."""
    blob = download_public(rp.file_id, (lambda got, total: progress(f"Downloading content v{rp.version}: "
                                                                    f"{got // 1_000_000} MB")) if progress else None,
                           opener=opener)
    if progress:
        progress(f"Opening content v{rp.version}")
    data = decrypt(key, blob, "pack")
    digest = hashlib.sha256(data).hexdigest()
    if digest != rp.sha256:
        raise DeliveryError("The downloaded content does not match what the Studio published. Try again later.")
    folder = Path(tempfile.mkdtemp(prefix="stage9-delivery-"))
    rel = folder / "releases"
    rel.mkdir()
    name = f"stage9-content-v{rp.version:04d}.zip"
    (rel / name).write_bytes(data)
    (rel / (name + ".sha256")).write_text(f"{digest}  {name}\n", encoding="utf-8")
    return folder


def self_check() -> str:
    """For the packaged-app build check: encryption and the Windows key protection both work."""
    from app.core.protect import protect, unprotect
    key = new_key()
    payload = os.urandom(4096)
    if decrypt(key, encrypt(key, payload, "pack"), "pack") != payload:
        return "fail: encryption round trip"
    try:
        decrypt(key, encrypt(key, payload, "pack"), "channel")
        return "fail: kinds are not kept apart"
    except DeliveryError:
        pass
    if unprotect(protect(key)) != key:
        return "fail: key protection round trip"
    conn = parse_connection(json.dumps(make_connection("A" * 33, key, "Check")))
    return "ok" if conn["key"] == key else "fail: connection file"
