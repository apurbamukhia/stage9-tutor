"""Signing in to Google once on a Studio computer (OAuth 2.0 for installed apps).

The owner creates a free Google Cloud project in their own Google account and downloads its sign-in key
(the "Desktop app" OAuth client JSON). The app keeps a copy in its data folder. Connecting opens Google's
sign-in page in the browser; Google sends the answer back to a one-off local address on this computer
(127.0.0.1 with a random port), protected with PKCE. The refresh token is stored encrypted with Windows'
data protection (DPAPI), so it only works for this Windows user on this computer.

Scope: drive.file only - the app sees the files and folders it created, nothing else in the Drive.
"""
from __future__ import annotations

import base64
import hashlib
import http.server
import json
import secrets
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from dataclasses import dataclass
from pathlib import Path

SCOPE = "https://www.googleapis.com/auth/drive.file"
AUTH_URI = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URI = "https://oauth2.googleapis.com/token"
REVOKE_URI = "https://oauth2.googleapis.com/revoke"
CLIENT_FILE = "google_client.json"
TOKEN_FILE = "google_token.bin"
TIMEOUT = 30


class AuthError(Exception):
    pass


# ------------------------------------------------------------- client key
@dataclass
class Client:
    client_id: str
    client_secret: str
    auth_uri: str = AUTH_URI
    token_uri: str = TOKEN_URI


def parse_client(text: str) -> Client:
    """Read the JSON downloaded from Google Cloud (OAuth client of type 'Desktop app')."""
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise AuthError("This file is not a Google sign-in key (it is not JSON).") from exc
    if "web" in data and "installed" not in data:
        raise AuthError("This key is for a web application. In Google Cloud, create an OAuth client of type "
                        "'Desktop app' and download that one.")
    d = data.get("installed")
    if not isinstance(d, dict) or not d.get("client_id") or not d.get("client_secret"):
        raise AuthError("This file is not a Google 'Desktop app' sign-in key.")
    return Client(d["client_id"], d["client_secret"], d.get("auth_uri") or AUTH_URI, d.get("token_uri") or TOKEN_URI)


def save_client(root: Path, source: Path) -> Client:
    text = Path(source).read_text(encoding="utf-8")
    client = parse_client(text)
    (Path(root) / CLIENT_FILE).write_text(text, encoding="utf-8")
    return client


def load_client(root: Path) -> Client | None:
    p = Path(root) / CLIENT_FILE
    if not p.exists():
        return None
    try:
        return parse_client(p.read_text(encoding="utf-8"))
    except AuthError:
        return None


# ------------------------------------------------- protected token storage
def _protect(data: bytes) -> bytes:
    if sys.platform != "win32":
        return b"PLAIN" + data                  # only used when running tests on other systems
    import ctypes
    from ctypes import wintypes

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]
    src = ctypes.create_string_buffer(data, len(data))
    inp = BLOB(len(data), ctypes.cast(src, ctypes.POINTER(ctypes.c_char)))
    out = BLOB()
    if not ctypes.windll.crypt32.CryptProtectData(ctypes.byref(inp), "Stage 9 Tutor", None, None, None, 0,
                                                  ctypes.byref(out)):
        raise AuthError("Windows could not protect the Google sign-in.")
    try:
        return b"DPAPI" + ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)


def _unprotect(blob: bytes) -> bytes:
    if blob.startswith(b"PLAIN"):
        return blob[5:]
    if not blob.startswith(b"DPAPI") or sys.platform != "win32":
        raise AuthError("The saved Google sign-in cannot be read on this computer. Connect again.")
    import ctypes
    from ctypes import wintypes

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]
    data = blob[5:]
    src = ctypes.create_string_buffer(data, len(data))
    inp = BLOB(len(data), ctypes.cast(src, ctypes.POINTER(ctypes.c_char)))
    out = BLOB()
    if not ctypes.windll.crypt32.CryptUnprotectData(ctypes.byref(inp), None, None, None, None, 0, ctypes.byref(out)):
        raise AuthError("The saved Google sign-in belongs to another Windows user or computer. Connect again.")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)


def save_token(root: Path, token: dict) -> None:
    p = Path(root) / TOKEN_FILE
    tmp = p.with_suffix(".tmp")
    tmp.write_bytes(_protect(json.dumps(token).encode("utf-8")))
    tmp.replace(p)


def load_token(root: Path) -> dict | None:
    p = Path(root) / TOKEN_FILE
    if not p.exists():
        return None
    return json.loads(_unprotect(p.read_bytes()).decode("utf-8"))


def forget(root: Path) -> None:
    """Disconnect: revoke the sign-in at Google (best effort) and delete it here."""
    try:
        tok = load_token(root)
        if tok and tok.get("refresh_token"):
            req = urllib.request.Request(REVOKE_URI, data=urllib.parse.urlencode(
                {"token": tok["refresh_token"]}).encode(), method="POST")
            urllib.request.urlopen(req, timeout=10).close()
    except Exception:  # noqa: BLE001 - deleting it here is what matters
        pass
    (Path(root) / TOKEN_FILE).unlink(missing_ok=True)


# ---------------------------------------------------------------- sign-in
def _post(url: str, fields: dict) -> dict:
    req = urllib.request.Request(url, data=urllib.parse.urlencode(fields).encode(),
                                 headers={"Content-Type": "application/x-www-form-urlencoded"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            detail = json.loads(exc.read().decode("utf-8"))
        except Exception:  # noqa: BLE001
            detail = {}
        if detail.get("error") == "invalid_grant":
            raise AuthError("Google no longer accepts this computer's sign-in. Connect the Google account again.")
        raise AuthError(f"Google refused the request ({exc.code}: {detail.get('error_description') or detail.get('error') or exc.reason}).")
    except urllib.error.URLError as exc:
        raise AuthError(f"Google could not be reached. Check the internet connection ({exc.reason}).")


_PAGE = ("<!doctype html><html><head><meta charset='utf-8'><title>Stage 9 Tutor</title></head>"
         "<body style='font-family:Segoe UI,sans-serif;background:#0B1020;color:#E9EDF5;display:flex;"
         "align-items:center;justify-content:center;height:100vh;margin:0'><div style='text-align:center'>"
         "<div style='display:inline-block;background:#FFD95A;color:#1A1500;font-weight:700;font-size:28px;"
         "width:56px;height:56px;line-height:56px;border-radius:14px'>9</div><h2>{title}</h2><p>{text}</p>"
         "</div></body></html>")


def sign_in(client: Client, open_browser=webbrowser.open, timeout: float = 300, cancelled=lambda: False) -> dict:
    """Run the browser sign-in and return the token dict (with refresh_token). Blocks until done; run it
    on a background thread. open_browser(url) is replaceable for tests."""
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(24)
    result: dict = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - http.server name
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if "code" not in q and "error" not in q:
                self.send_response(404)
                self.end_headers()
                return
            ok = q.get("state", [""])[0] == state and "code" in q
            result.update({"code": q.get("code", [None])[0], "error": q.get("error", [None])[0],
                           "state_ok": q.get("state", [""])[0] == state})
            body = _PAGE.format(title="Connected" if ok else "Not connected",
                                text="You can close this tab and go back to Stage 9 Tutor." if ok else
                                "Google did not give permission. Go back to Stage 9 Tutor and try again.")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body.encode("utf-8"))

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    server.timeout = 0.5
    redirect = f"http://127.0.0.1:{server.server_address[1]}"
    url = client.auth_uri + "?" + urllib.parse.urlencode({
        "client_id": client.client_id, "redirect_uri": redirect, "response_type": "code", "scope": SCOPE,
        "code_challenge": challenge, "code_challenge_method": "S256", "state": state,
        "access_type": "offline", "prompt": "consent"})
    try:
        open_browser(url)
        end = time.monotonic() + timeout
        while not result and time.monotonic() < end and not cancelled():
            server.handle_request()
    finally:
        server.server_close()
    if not result:
        raise AuthError("Sign-in was cancelled or took too long. Try again.")
    if not result.get("state_ok"):
        raise AuthError("The sign-in answer did not match this request, so it was ignored. Try again.")
    if result.get("error") or not result.get("code"):
        raise AuthError("Google did not give permission (" + (result.get("error") or "no code") + ").")
    tok = _post(client.token_uri, {"code": result["code"], "client_id": client.client_id,
                                   "client_secret": client.client_secret, "redirect_uri": redirect,
                                   "grant_type": "authorization_code", "code_verifier": verifier})
    if not tok.get("refresh_token"):
        raise AuthError("Google did not return a lasting sign-in. Remove Stage 9 Tutor from your Google "
                        "account's third-party access and connect again.")
    tok["obtained_at"] = time.time()
    return tok


class Session:
    """Gives valid access tokens, refreshing them when they expire. Thread-safe."""

    def __init__(self, root: Path, client: Client):
        self.root, self.client = Path(root), client
        self._lock = threading.Lock()
        self._access: str | None = None
        self._expires = 0.0

    def connected(self) -> bool:
        try:
            return bool((load_token(self.root) or {}).get("refresh_token"))
        except AuthError:
            return False

    def access_token(self, force: bool = False) -> str:
        with self._lock:
            if self._access and not force and time.time() < self._expires - 60:
                return self._access
            tok = load_token(self.root)
            if not tok or not tok.get("refresh_token"):
                raise AuthError("This computer is not connected to Google yet.")
            new = _post(self.client.token_uri, {"refresh_token": tok["refresh_token"],
                                                "client_id": self.client.client_id,
                                                "client_secret": self.client.client_secret,
                                                "grant_type": "refresh_token"})
            self._access = new["access_token"]
            self._expires = time.time() + float(new.get("expires_in", 3600))
            if new.get("refresh_token") and new["refresh_token"] != tok["refresh_token"]:
                tok["refresh_token"] = new["refresh_token"]
                save_token(self.root, tok)
            return self._access
