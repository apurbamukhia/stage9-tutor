"""Keep a secret readable only by this Windows user on this computer (Windows DPAPI).

v0.13.0: shared by both apps - the Studio's Google sign-in and the content key, and the Student app's
content key from its connection file. (Moved here from app/cloud/google_auth, which Stage 9 Tutor does
not contain.) On other systems the data is only marked, never protected: that is for the tests."""
from __future__ import annotations

import sys


class ProtectError(Exception):
    pass


def protect(data: bytes, description: str = "Stage 9 Tutor") -> bytes:
    if sys.platform != "win32":
        return b"PLAIN" + data
    import ctypes
    from ctypes import wintypes

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]
    src = ctypes.create_string_buffer(data, len(data))
    inp = BLOB(len(data), ctypes.cast(src, ctypes.POINTER(ctypes.c_char)))
    out = BLOB()
    if not ctypes.windll.crypt32.CryptProtectData(ctypes.byref(inp), description, None, None, None, 0,
                                                  ctypes.byref(out)):
        raise ProtectError("Windows could not protect the secret.")
    try:
        return b"DPAPI" + ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)


def unprotect(blob: bytes) -> bytes:
    if blob.startswith(b"PLAIN"):
        return blob[5:]
    if not blob.startswith(b"DPAPI") or sys.platform != "win32":
        raise ProtectError("The saved secret cannot be read on this computer.")
    import ctypes
    from ctypes import wintypes

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]
    data = blob[5:]
    src = ctypes.create_string_buffer(data, len(data))
    inp = BLOB(len(data), ctypes.cast(src, ctypes.POINTER(ctypes.c_char)))
    out = BLOB()
    if not ctypes.windll.crypt32.CryptUnprotectData(ctypes.byref(inp), None, None, None, None, 0, ctypes.byref(out)):
        raise ProtectError("The saved secret belongs to another Windows user or computer.")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)
