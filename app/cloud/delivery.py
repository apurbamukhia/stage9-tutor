"""The Studio's side of delivering content without the Drive app (v0.13.0). See app/core/delivery.py.

State lives in <data>/delivery.json: the content key (protected for this Windows user), the channel file's
id and the packs listed in it. The key is made once and kept: a new key would make every connection file
already handed out useless. Only the main thread reads or writes the state; upload() runs in the background
and returns the new state for the main thread to save."""
from __future__ import annotations

import hashlib
import json
import platform
import tempfile
from datetime import datetime
from pathlib import Path

from app.core import delivery as d
from app.core.protect import protect, unprotect

STATE = "delivery.json"


def load_state(root: Path) -> dict:
    p = Path(root) / STATE
    try:
        st = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        st = {}
    return {"key": None, "channel_id": None, "packs": [], "last_upload": None, "last_error": None,
            "connection_files": [], **st}


def save_state(root: Path, st: dict) -> None:
    p = Path(root) / STATE
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(st, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


def ensure_key(root: Path) -> bytes:
    st = load_state(root)
    if st["key"]:
        return unprotect(d.unb64(st["key"]))
    key = d.new_key()
    st["key"] = d.b64(protect(key))
    save_state(root, st)
    return key


def key_of(st: dict) -> bytes:
    return unprotect(d.unb64(st["key"]))


def upload(store, key: bytes, st: dict, pack_path: Path, manifest: dict, progress=None) -> dict:
    """Background: encrypt one published pack, upload it, share it by link, and update the channel.
    Returns the new state (the caller saves it). Raises StorageError / DeliveryError on failure."""
    st = json.loads(json.dumps(st))          # a copy: nothing changes unless everything worked
    version = int(manifest["version"])
    data = Path(pack_path).read_bytes()
    if progress:
        progress(f"Encrypting content v{version}")
    blob = d.encrypt(key, data, "pack")
    path = f"{d.FOLDER}/{d.PACK_NAME.format(version=version)}"
    with tempfile.TemporaryDirectory(prefix="stage9-upload-") as tmp:
        f = Path(tmp) / "pack.s9p"
        f.write_bytes(blob)
        if progress:
            progress(f"Uploading content v{version} to Google Drive")
        store.put_file(f, path, (lambda sent, total: progress(
            f"Uploading content v{version}: {sent * 100 // max(total, 1)}%")) if progress else None)
    fid = store.file_id(path)
    if not fid:
        raise d.DeliveryError("Google Drive did not keep the uploaded content.")
    store.share_anyone(fid)
    entry = {"version": version, "file_id": fid, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data),
             "created_at": manifest.get("created_at"), "notes": manifest.get("notes") or "",
             "publisher": manifest.get("publisher") or platform.node(), "app_version": manifest.get("app_version"),
             "repo_schema": manifest.get("repo_schema") or 0}
    packs = sorted([p for p in st["packs"] if int(p["version"]) != version] + [entry], key=lambda p: p["version"])
    if progress:
        progress("Updating the link the student computers check")
    cpath = f"{d.FOLDER}/{d.CHANNEL_NAME}"
    store.put_bytes(d.encrypt(key, d.build_channel(packs), "channel"), cpath)
    cid = store.file_id(cpath)
    if not cid:
        raise d.DeliveryError("Google Drive did not keep the channel file.")
    if cid != st.get("channel_id"):
        store.share_anyone(cid)
        st["channel_changed"] = bool(st.get("channel_id"))       # old connection files stop working
        st["channel_id"] = cid
    st["packs"] = packs[-5:]
    st["last_upload"] = datetime.now().isoformat(timespec="seconds")
    st["last_error"] = None
    return st


def connection_text(st: dict, name: str) -> str:
    if not st.get("channel_id"):
        raise d.DeliveryError("Upload content to Google Drive once first.")
    return json.dumps(d.make_connection(st["channel_id"], key_of(st), name), indent=1)


def verify_public(st: dict, opener=None) -> list:
    """Background: read the channel exactly as a Student computer does - no sign-in, no Drive app."""
    return d.fetch_channel(st["channel_id"], key_of(st), opener=opener)
