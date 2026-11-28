"""Version tracking across upgrades (v0.2.0).

Remembers which app version last ran, so the first start after an upgrade can be
recorded and announced. Version 0.1.0 did not store this, so an upgrade from it is
recognised by the database migrating from schema v1 to v2, or by existing settings.
"""
from __future__ import annotations

from pathlib import Path

from app.config import APP_VERSION, WHATS_NEW, Settings
from app.db.connection import Database, now_iso
from app.logging_setup import get_logger


def detect_and_record(db: Database, settings: Settings, had_settings: bool,
                      pre_migration_backup: Path | None) -> dict | None:
    """Returns {'from', 'to', 'backup', 'notes'} on the first run after an upgrade, else None."""
    prev = settings.get("last_run_version")
    notes = " ".join(db.migration_notes)
    upgraded_from = None
    if prev and prev != APP_VERSION:
        upgraded_from = prev
    elif not prev:
        migrated_existing = "migrated to v2" in notes and "student schema migrated to v1" not in notes
        if migrated_existing:
            upgraded_from = "0.1.0"
        elif had_settings:
            upgraded_from = "an earlier version"
    if prev != APP_VERSION:
        settings.data["last_run_version"] = APP_VERSION
        if upgraded_from:
            hist = list(settings.data.get("upgrade_history") or [])
            hist.append({"from": upgraded_from, "to": APP_VERSION, "at": now_iso(),
                         "backup": str(pre_migration_backup) if pre_migration_backup else None})
            settings.data["upgrade_history"] = hist[-20:]
        settings.save()
    if not upgraded_from:
        return None
    detail = f"from {upgraded_from} to {APP_VERSION}" + (f"; pre-update backup {pre_migration_backup}" if pre_migration_backup else "")
    get_logger().info("Upgrade detected %s", detail)
    try:
        db.log_app_event("upgrade", detail)
    except Exception:
        pass
    return {"from": upgraded_from, "to": APP_VERSION, "backup": pre_migration_backup,
            "notes": WHATS_NEW.get(APP_VERSION, [])}


def schema_versions(db: Database) -> dict:
    return {"repository": db.repo.execute("PRAGMA user_version").fetchone()[0],
            "student": db.student.execute("PRAGMA user_version").fetchone()[0]}
