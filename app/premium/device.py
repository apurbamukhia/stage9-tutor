"""The two IDs that tell the credits server it is the same computer (Premium, step 1).

  win    Windows' own install ID (MachineGuid). Survives reinstalling the app; changes if Windows is reinstalled.
  board  the motherboard's ID (SMBIOS UUID). Survives reinstalling Windows.

Both are hashed here, with a fixed prefix (never changed: it keeps every computer's ID the same), before anything leaves the computer; the server hashes them
again with its own secret. So the server can recognise the computer (one ₹100 starter per computer, and the
same account after a reinstall) but never learns the real IDs.

Some boards report a dummy ID (all zeros, all F, 03000200-0400-...); those are ignored.
Outside Windows (the tests, development) the IDs come from CAMJR_DEVICE_WIN / CAMJR_DEVICE_BOARD.
"""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys

PREFIX = "stage9-device-v1"
_DUMMY = {
    "00000000-0000-0000-0000-000000000000",
    "FFFFFFFF-FFFF-FFFF-FFFF-FFFFFFFFFFFF",
    "03000200-0400-0500-0006-000700080009",
    "00020003-0004-0005-0006-000700080009",
}
_UUID = re.compile(r"^[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}$")
_cache: dict | None = None


def clean_id(value: str | None) -> str | None:
    """A usable ID in one standard form, or None for missing and dummy values."""
    if not value:
        return None
    v = str(value).strip().strip("{}").upper()
    if not _UUID.match(v) or v in _DUMMY:
        return None
    if len(set(v.replace("-", ""))) <= 2:        # e.g. 11111111-1111-...
        return None
    return v


def windows_id() -> str | None:
    if sys.platform != "win32":
        return clean_id(os.environ.get("CAMJR_DEVICE_WIN"))
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0,
                            winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            return clean_id(winreg.QueryValueEx(key, "MachineGuid")[0])
    except OSError:
        return None


def board_id() -> str | None:
    if sys.platform != "win32":
        return clean_id(os.environ.get("CAMJR_DEVICE_BOARD"))
    try:   # wmic is gone from new Windows 11; PowerShell's CIM works everywhere and needs no admin rights
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             "(Get-CimInstance -ClassName Win32_ComputerSystemProduct).UUID"],
            capture_output=True, text=True, timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return clean_id(out.stdout.strip().splitlines()[-1] if out.stdout.strip() else None)
    except (OSError, subprocess.SubprocessError, IndexError):
        return None


def hashed(kind: str, value: str) -> str:
    return hashlib.sha256(f"{PREFIX}|{kind}|{value.lower()}".encode("utf-8")).hexdigest()


def device_hashes(refresh: bool = False) -> dict:
    """{'win': <64 hex>, 'board': <64 hex>} - only the IDs that could be read. Worked out once per run."""
    global _cache
    if _cache is None or refresh:
        out = {}
        for kind, value in (("win", windows_id()), ("board", board_id())):
            if value:
                out[kind] = hashed(kind, value)
        _cache = out
    return dict(_cache)
