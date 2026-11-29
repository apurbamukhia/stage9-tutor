"""Opening the two SQLite databases, migrations and integrity checks."""
from __future__ import annotations

import shutil
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from app.config import SUBJECTS, Paths
from app.db.schema import KNOWLEDGE_FTS, REPO_FTS, REPO_MIGRATIONS, STUDENT_MIGRATIONS
from app.logging_setup import get_logger


def now_iso() -> str:
    return datetime.now().replace(microsecond=0).isoformat(sep=" ")


def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), timeout=10, isolation_level=None)  # autocommit; explicit transactions
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    return conn


def integrity_check(path: Path) -> tuple[bool, str]:
    """Basic integrity check (Decision 22B). Returns (ok, message)."""
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            rows = conn.execute("PRAGMA quick_check").fetchall()
            fk = conn.execute("PRAGMA foreign_key_check").fetchall()
        finally:
            conn.close()
    except sqlite3.DatabaseError as exc:
        return False, f"Database could not be read: {exc}"
    msgs = [r[0] for r in rows]
    if msgs != ["ok"]:
        return False, "; ".join(msgs[:5])
    if fk:
        return False, f"{len(fk)} broken record link(s) found"
    return True, "ok"


def schema_version(path: Path) -> int:
    conn = sqlite3.connect(str(path))
    try:
        return conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()


class Database:
    """Holds the repository and student connections for the active data mode."""

    REPO_TARGET = max(v for v, _ in REPO_MIGRATIONS)
    STUDENT_TARGET = max(v for v, _ in STUDENT_MIGRATIONS)

    def __init__(self, paths: Paths, demo: bool = False):
        self.paths = paths
        self.demo = demo
        self.repo_path = paths.db_file("repository", demo)
        self.student_path = paths.db_file("student", demo)
        self.repo: sqlite3.Connection | None = None
        self.student: sqlite3.Connection | None = None
        self.fts_available = False
        self.knowledge_fts = False      # v0.9.0: chunk_fts exists
        self.migration_notes: list[str] = []

    # ------------------------------------------------------------------ open
    def preflight(self) -> list[tuple[str, Path, str]]:
        """Integrity-check existing files before opening. Returns problems."""
        problems = []
        for label, p in (("repository", self.repo_path), ("student", self.student_path)):
            if p.exists():
                ok, msg = integrity_check(p)
                if not ok:
                    problems.append((label, p, msg))
        return problems

    def preserve_copy(self, path: Path) -> Path:
        """Keep a copy of a problem database before any recovery attempt."""
        self.paths.preserved.mkdir(parents=True, exist_ok=True)
        dest = self.paths.preserved / f"{path.stem}-{datetime.now():%Y%m%d-%H%M%S}{path.suffix}"
        shutil.copy2(path, dest)
        for ext in ("-wal", "-shm"):
            side = Path(str(path) + ext)
            if side.exists():
                shutil.copy2(side, Path(str(dest) + ext))
        return dest

    def open(self, pre_migration_backup=None) -> None:
        """Open both DBs and apply migrations.

        pre_migration_backup: callable invoked before migrating a DB that already
        holds data (Decision 191B/192B: back up before migrations).
        """
        needs = []
        for path, target in ((self.repo_path, self.REPO_TARGET), (self.student_path, self.STUDENT_TARGET)):
            if path.exists() and 0 < schema_version(path) < target:
                needs.append(path)
            if path.exists() and schema_version(path) > target:
                raise RuntimeError(
                    f"{path.name} was created by a newer version of the app (schema {schema_version(path)}). "
                    "Install the newer version or restore a compatible backup.")
        if needs and pre_migration_backup:
            pre_migration_backup()
        self.repo = _connect(self.repo_path)
        self.student = _connect(self.student_path)
        self._migrate(self.repo, REPO_MIGRATIONS, "repository")
        self._migrate(self.student, STUDENT_MIGRATIONS, "student")
        try:
            self.repo.executescript(REPO_FTS)
            self.fts_available = True
        except sqlite3.OperationalError:
            self.fts_available = False
        self._knowledge_fts()
        self._seed_subjects()

    def _migrate(self, conn: sqlite3.Connection, migrations, label: str) -> None:
        current = conn.execute("PRAGMA user_version").fetchone()[0]
        for version, sql in migrations:
            if version <= current:
                continue
            try:
                conn.execute("BEGIN")
                for stmt in _split_sql(sql):
                    conn.execute(stmt)
                conn.execute(f"PRAGMA user_version = {int(version)}")
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
            self.migration_notes.append(f"{label} schema migrated to v{version}")
            get_logger().info("%s schema migrated to v%s", label, version)
        ok = conn.execute("PRAGMA quick_check").fetchone()[0]
        if ok != "ok":
            raise RuntimeError(f"{label} database failed validation after migration: {ok}")

    def _seed_subjects(self) -> None:
        for code, name, ccode in SUBJECTS:
            self.student.execute(
                "INSERT OR IGNORE INTO subjects(subject_code, subject_name, curriculum_code) VALUES (?,?,?)",
                (code, name, ccode))

    def close(self) -> None:
        """Close both databases without ever waiting on a lock.

        A PASSIVE checkpoint copies what it can and returns immediately even if another
        program (antivirus, a sync tool) has the file open; anything left in the -wal file is
        safe and is applied automatically the next time the database is opened."""
        for c in (self.repo, self.student):
            if c is None:
                continue
            try:
                c.execute("PRAGMA busy_timeout = 0")
                c.execute("PRAGMA wal_checkpoint(PASSIVE)")
            except sqlite3.Error:
                pass
            try:
                c.close()
            except sqlite3.Error:
                pass
        self.repo = self.student = None

    def replace_repository(self, new_file: Path) -> None:
        """Swap in another repository file (v0.6.0 content packs). The student database is untouched.
        The caller has already backed up and checked the new file."""
        if self.repo is not None:
            try:
                self.repo.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except sqlite3.Error:
                pass
            self.repo.close()
            self.repo = None
        try:
            for ext in ("-wal", "-shm"):
                side = Path(str(self.repo_path) + ext)
                if side.exists():
                    side.unlink()
            staged = Path(str(self.repo_path) + ".new")
            shutil.copy2(new_file, staged)
            staged.replace(self.repo_path)
        finally:
            self.repo = _connect(self.repo_path)
        self._migrate(self.repo, REPO_MIGRATIONS, "repository")
        try:
            self.repo.executescript(REPO_FTS)
            self.fts_available = True
        except sqlite3.OperationalError:
            self.fts_available = False
        self._knowledge_fts()

    def _knowledge_fts(self) -> None:
        try:
            self.repo.executescript(KNOWLEDGE_FTS)
            self.knowledge_fts = True
        except sqlite3.OperationalError:
            self.knowledge_fts = False

    @property
    def is_open(self) -> bool:
        return self.repo is not None and self.student is not None

    # --------------------------------------------------------------- helpers
    @contextmanager
    def tx(self, conn: sqlite3.Connection):
        """Explicit transaction; never report success before commit (Spec s9)."""
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        else:
            conn.execute("COMMIT")

    def subject_id(self, code: str) -> int:
        return self.student.execute("SELECT subject_id FROM subjects WHERE subject_code=?", (code,)).fetchone()[0]

    def log_app_event(self, kind: str, detail: str = "") -> None:
        self.student.execute("INSERT INTO app_events(kind, detail, created_at) VALUES (?,?,?)",
                             (kind, detail, now_iso()))


def _split_sql(script: str) -> list[str]:
    """Split a schema script into statements (no semicolons inside our literals)."""
    parts, buf = [], []
    depth = 0
    for line in script.splitlines():
        stripped = line.strip()
        if stripped.startswith("--"):
            continue
        buf.append(line)
        up = stripped.upper()
        if up.startswith("CREATE TRIGGER"):
            depth += 1
        if depth and up.startswith("END;"):
            depth -= 1
        if not depth and stripped.endswith(";"):
            stmt = "\n".join(buf).strip().rstrip(";")
            if stmt:
                parts.append(stmt)
            buf = []
    tail = "\n".join(buf).strip()
    if tail:
        parts.append(tail)
    return parts
