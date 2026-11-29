"""In-app updates from GitHub Releases (v0.2.2).

Spec decision 15C / 191B: tell the user an update is available, show what changed,
let them choose when to install, back up the data first, then run the installer.

Flow: check (background) -> dialog with release notes -> user clicks Install ->
verified data backup ("pre-update") -> download installer -> verify SHA-256 ->
run the installer silently for this user -> the app closes -> the installer
replaces the program files and starts the new version.

The installer only replaces program files. Student data in the data folder is never
touched, and the new version backs up the databases again before any migration.
This module has no Qt dependency so it can be tested directly.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from app.config import APP_VERSION, GITHUB_REPO

API_LATEST = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{GITHUB_REPO}/releases"
from app.edition import app_id as _app_id

# v0.11.0: each product updates from its own installer (Stage9Tutor-Setup-x.exe / Stage9Studio-Setup-x.exe)
USER_AGENT = f"{_app_id()}/{APP_VERSION}"
INSTALLER_RE = re.compile(rf"^{_app_id()}-Setup-(\d+(?:\.\d+)*)\.exe$")
CHECK_INTERVAL = timedelta(hours=20)


def parse_version(v: str) -> tuple[int, ...]:
    m = re.match(r"^v?(\d+(?:\.\d+)*)", (v or "").strip())
    if not m:
        return (0,)
    parts = tuple(int(x) for x in m.group(1).split("."))
    return parts + (0,) * (3 - len(parts))


def is_newer(remote: str, local: str = APP_VERSION) -> bool:
    return parse_version(remote) > parse_version(local)


@dataclass
class Release:
    version: str
    notes: str
    page_url: str
    installer_name: str
    installer_url: str
    installer_size: int
    sha256_url: str


def parse_release(data: dict) -> Release | None:
    """A usable release has the installer and its .sha256 file attached."""
    if not isinstance(data, dict) or data.get("draft") or data.get("prerelease"):
        return None
    assets = data.get("assets") or []
    exe = next((a for a in assets if INSTALLER_RE.match(a.get("name", ""))), None)
    if not exe:
        return None
    sha = next((a for a in assets if a.get("name") == exe["name"] + ".sha256"), None)
    if not sha:
        return None
    return Release(
        version=INSTALLER_RE.match(exe["name"]).group(1),
        notes=(data.get("body") or "").strip(),
        page_url=data.get("html_url") or RELEASES_PAGE,
        installer_name=exe["name"],
        installer_url=exe["browser_download_url"],
        installer_size=int(exe.get("size") or 0),
        sha256_url=sha["browser_download_url"],
    )


def _get(url: str, timeout: float = 20) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - fixed https URLs
        return r.read()


def check_due(settings) -> bool:
    u = settings.get("updates") or {}
    if not u.get("auto_check", True):
        return False
    last = u.get("last_check")
    if not last:
        return True
    try:
        return datetime.now() - datetime.fromisoformat(last) >= CHECK_INTERVAL
    except ValueError:
        return True


def record_check(settings, error: str | None = None) -> None:
    u = dict(settings.get("updates") or {})
    u["last_check"] = datetime.now().isoformat(timespec="seconds")
    u["last_error"] = error
    settings.set("updates", u)


def check_for_update(current: str = APP_VERSION) -> Release | None:
    """Newer published release, or None. Raises OSError/ValueError on network or data problems."""
    rel = parse_release(json.loads(_get(API_LATEST)))
    if rel and is_newer(rel.version, current):
        return rel
    return None


def download(rel: Release, progress: Callable[[int, int], None] | None = None,
             cancelled: Callable[[], bool] | None = None) -> Path:
    """Download the installer to the temp folder and verify its SHA-256 checksum."""
    expected = _get(rel.sha256_url).decode("ascii", "ignore").split()[0].strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise ValueError("the release's checksum file is not valid")
    folder = Path(tempfile.gettempdir()) / f"{_app_id()}-update"
    folder.mkdir(exist_ok=True)
    out = folder / rel.installer_name
    part = out.with_suffix(".part")
    h = hashlib.sha256()
    req = urllib.request.Request(rel.installer_url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=60) as r, open(part, "wb") as f:  # noqa: S310
        total = int(r.headers.get("Content-Length") or rel.installer_size or 0)
        done = 0
        while True:
            if cancelled and cancelled():
                f.close()
                part.unlink(missing_ok=True)
                raise InterruptedError("download cancelled")
            chunk = r.read(1 << 16)
            if not chunk:
                break
            f.write(chunk)
            h.update(chunk)
            done += len(chunk)
            if progress:
                progress(done, total)
    if h.hexdigest() != expected:
        part.unlink(missing_ok=True)
        raise ValueError("the downloaded installer failed its checksum and was deleted - please try again")
    os.replace(part, out)
    return out


def installer_command(installer: Path) -> list[str]:
    log = Path(tempfile.gettempdir()) / f"{_app_id()}-update" / "install.log"
    # /CURRENTUSER keeps the per-user install (no administrator prompt).
    return [str(installer), "/SP-", "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS",
            "/CURRENTUSER", f"/LOG={log}"]


def launch_installer(installer: Path) -> None:
    """Start the installer detached from this process; the caller then closes the app."""
    cmd = installer_command(installer)
    if sys.platform == "win32":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
        subprocess.Popen(cmd, creationflags=flags, close_fds=True)  # noqa: S603
    else:  # pragma: no cover - development only
        subprocess.Popen(cmd)  # noqa: S603
