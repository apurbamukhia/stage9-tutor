"""Which product this build is (v0.11.0: the split decided on 29 Nov 2026).

  student  Stage 9 Tutor - the learner's app. Always a Student computer. Built without the Studio code
           (Google connection, importing, the AI queue, publishing).
  studio   Stage 9 Studio - the owner's app, on the Studio computer only. Always the Studio.
  dev      running from source and in the tests: every mode can be chosen, as before the split.

The packaged apps get their edition from app/_edition_build.py, written by the build recipe
(packaging/stage9_tutor.spec) and never committed. Running from source, STAGE9_EDITION can choose one.
"""
from __future__ import annotations

import os

try:
    from app._edition_build import EDITION as _BUILT  # type: ignore[import-not-found]
except ImportError:
    _BUILT = None

EDITION = _BUILT or os.environ.get("STAGE9_EDITION", "dev")
if EDITION not in ("student", "studio", "dev"):
    EDITION = "dev"

NAMES = {"student": ("Stage 9 Tutor", "Stage9Tutor"), "studio": ("Stage 9 Studio", "Stage9Studio"),
         "dev": ("Stage 9 Tutor", "Stage9Tutor")}
TUTOR_ID = "Stage9Tutor"


def is_student() -> bool:
    return EDITION == "student"


def is_studio() -> bool:
    return EDITION == "studio"


def fixed_role() -> str | None:
    """The mode this app always has, or None when every mode can be chosen (dev)."""
    return {"student": "student", "studio": "studio"}.get(EDITION)


def app_name() -> str:
    return NAMES[EDITION][0]


def app_id() -> str:
    """Data folder name and installer prefix: Stage9Tutor or Stage9Studio."""
    return NAMES[EDITION][1]
