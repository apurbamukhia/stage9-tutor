"""The storage interface every shared-library backend provides, and the folder backend.

Paths are written with forward slashes and are relative to the library's root folder, for example
"releases/stage9-content-v0003.zip" or "Originals/Maths/Textbook/Coursebook 9.pdf"."""
from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass
class Entry:
    name: str
    is_folder: bool
    size: int | None = None
    modified: str | None = None


class StorageError(Exception):
    """Something the person can act on (not signed in, no internet, folder missing...)."""


class Storage(Protocol):
    kind: str

    def describe(self) -> str: ...                                        # one line for the screen
    def ensure_folder(self, path: str) -> None: ...
    def list(self, path: str = "") -> list[Entry]: ...
    def exists(self, path: str) -> bool: ...
    def put_file(self, local: Path, path: str, progress=None) -> None: ...  # creates or replaces
    def put_bytes(self, data: bytes, path: str) -> None: ...
    def get_file(self, path: str, local: Path, progress=None) -> None: ...
    def get_bytes(self, path: str) -> bytes: ...
    def delete(self, path: str) -> None: ...


def split(path: str) -> list[str]:
    parts = [p for p in str(path).replace("\\", "/").split("/") if p and p != "."]
    if any(p == ".." for p in parts):
        raise StorageError(f"Invalid path: {path}")
    return parts


class FolderStorage:
    """A plain folder - used with Google Drive for desktop (the arrangement since 0.6.0)."""
    kind = "folder"

    def __init__(self, root: str | Path):
        self.root = Path(root)

    def _p(self, path: str) -> Path:
        if not self.root.is_dir():
            raise StorageError(f"The folder {self.root} is not available. Is Google Drive running and signed in?")
        return self.root.joinpath(*split(path))

    def describe(self) -> str:
        return f"Folder {self.root}"

    def ensure_folder(self, path: str) -> None:
        self._p(path).mkdir(parents=True, exist_ok=True)

    def list(self, path: str = "") -> list[Entry]:
        p = self._p(path)
        if not p.is_dir():
            return []
        out = []
        for c in sorted(p.iterdir(), key=lambda x: x.name.lower()):
            st = c.stat()
            out.append(Entry(c.name, c.is_dir(), None if c.is_dir() else st.st_size))
        return out

    def exists(self, path: str) -> bool:
        return self._p(path).exists()

    def put_file(self, local: Path, path: str, progress=None) -> None:
        dest = self._p(path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".partial")
        shutil.copy2(local, tmp)
        os.replace(tmp, dest)

    def put_bytes(self, data: bytes, path: str) -> None:
        dest = self._p(path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".partial")
        tmp.write_bytes(data)
        os.replace(tmp, dest)

    def get_file(self, path: str, local: Path, progress=None) -> None:
        src = self._p(path)
        if not src.is_file():
            raise StorageError(f"{path} is not in the folder.")
        local.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, local)

    def get_bytes(self, path: str) -> bytes:
        src = self._p(path)
        if not src.is_file():
            raise StorageError(f"{path} is not in the folder.")
        return src.read_bytes()

    def delete(self, path: str) -> None:
        p = self._p(path)
        if p.is_dir():
            shutil.rmtree(p)
        elif p.exists():
            p.unlink()


def connection_test(store: Storage) -> str:
    """Write, read back and remove a small file. Returns a short report; raises StorageError on failure."""
    from datetime import datetime
    stamp = datetime.now().isoformat(timespec="seconds")
    data = f"Stage 9 Tutor connection test {stamp}\n".encode()
    name = ".stage9-connection-test.txt"
    store.put_bytes(data, name)
    back = store.get_bytes(name)
    store.delete(name)
    if back != data:
        raise StorageError("The test file came back different from what was written.")
    return f"Write, read back and delete all worked ({stamp})."
