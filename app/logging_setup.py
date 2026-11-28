"""Local diagnostic logs with plain error references (Decisions 25B, 184B, 194B).

Logs stay on this computer. They are never sent anywhere automatically; the
user can deliberately export them for support.
"""
from __future__ import annotations

import logging
import random
import string
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOGGER_NAME = "stage9"
_configured = False


def setup_logging(log_dir: Path) -> logging.Logger:
    global _configured
    logger = logging.getLogger(LOGGER_NAME)
    if _configured:
        return logger
    log_dir.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(log_dir / "app.log", maxBytes=1_000_000, backupCount=5, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    _configured = True
    return logger


def get_logger() -> logging.Logger:
    return logging.getLogger(LOGGER_NAME)


def new_error_ref() -> str:
    suffix = "".join(random.choices(string.ascii_uppercase + string.digits, k=4))
    return f"E-{datetime.now():%y%m%d-%H%M%S}-{suffix}"


def log_error(message: str, exc: BaseException | None = None) -> str:
    ref = new_error_ref()
    get_logger().error("[%s] %s", ref, message, exc_info=exc)
    return ref
