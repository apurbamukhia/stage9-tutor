"""Which storage the shared library uses on this computer, and the Google connection's state.

Settings key "google": {"account", "root_id", "root_name", "last_test", "last_test_ok", "last_test_note"}.
Until the switch-over (decided 29 Nov: test the Google connection first), publishing keeps using the
Drive-for-desktop folder; the Google connection can be set up and tested alongside it."""
from __future__ import annotations

from datetime import datetime

from app.cloud import google_auth
from app.cloud.google_drive import LEGACY_ROOT_NAME, ROOT_NAME, GoogleDriveStorage
from app.cloud.storage import FolderStorage, StorageError, connection_test


def config(settings) -> dict:
    c = {"account": None, "root_id": None, "root_name": ROOT_NAME, "last_test": None, "last_test_ok": None,
         "last_test_note": None, **(settings.get("google") or {})}
    if c["root_name"] == LEGACY_ROOT_NAME:        # release R: the folder is called CamJr Library now; it is found by id
        c["root_name"] = ROOT_NAME
    return c


def save(settings, **changes) -> dict:
    c = config(settings)
    c.update(changes)
    settings.set("google", c)
    return c


def status(paths, settings) -> dict:
    client = google_auth.load_client(paths.root)
    session = google_auth.Session(paths.root, client) if client else None
    c = config(settings)
    return {"key_loaded": client is not None, "connected": bool(session and session.connected()),
            "account": c["account"], "root_name": c["root_name"], "last_test": c["last_test"],
            "last_test_ok": c["last_test_ok"], "last_test_note": c["last_test_note"]}


def google_storage(paths, settings) -> GoogleDriveStorage:
    client = google_auth.load_client(paths.root)
    if client is None:
        raise StorageError("Load the Google sign-in key first.")
    c = config(settings)
    store = GoogleDriveStorage(google_auth.Session(paths.root, client), c["root_name"], c["root_id"])
    store.account = c["account"]
    return store


def folder_storage(settings) -> FolderStorage:
    from app.core import content
    return FolderStorage(content.config(settings)["folder"])


# The slow parts below never touch Qt or the database: the window runs them on a background thread.
def connect(paths, settings_snapshot: dict, open_browser=None) -> dict:
    """Browser sign-in, then find or create the library folder. Returns what to save in settings."""
    client = google_auth.load_client(paths.root)
    if client is None:
        raise StorageError("Load the Google sign-in key first.")
    kwargs = {"open_browser": open_browser} if open_browser else {}
    tok = google_auth.sign_in(client, **kwargs)
    google_auth.save_token(paths.root, tok)
    store = GoogleDriveStorage(google_auth.Session(paths.root, client), settings_snapshot.get("root_name") or ROOT_NAME,
                               settings_snapshot.get("root_id"))
    account = store.about()
    root_id = store.root()
    return {"account": account, "root_id": root_id}


def test(store) -> dict:
    """Connection test: account, library folder, write/read/delete. Returns what to save in settings."""
    when = datetime.now().isoformat(timespec="seconds")
    try:
        account = store.about() if hasattr(store, "about") else None
        if hasattr(store, "root"):
            store.root()
        note = connection_test(store)
        return {"last_test": when, "last_test_ok": True, "last_test_note": note,
                **({"account": account} if account else {}), **({"root_id": store.root_id} if hasattr(store, "root_id") else {})}
    except StorageError as exc:
        return {"last_test": when, "last_test_ok": False, "last_test_note": str(exc)}
