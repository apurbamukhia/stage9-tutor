"""Which product this build is (v0.11.0: the split decided on 29 Nov 2026).

  student  CamJr - the learner's app. Always a Student computer. Built without the Studio code
           (Google connection, importing, the AI queue, publishing).
  studio   CamJr Studio - the owner's app, on the Studio computer only. Always the Studio.
  dev      running from source and in the tests: every mode can be chosen, as before the split.

The packaged apps get their edition from app/_edition_build.py, written by the build recipe
(packaging/camjr.spec) and never committed. Running from source, CAMJR_EDITION can choose one.
"""
from __future__ import annotations

import os

try:
    from app._edition_build import EDITION as _BUILT  # type: ignore[import-not-found]
except ImportError:
    _BUILT = None

EDITION = _BUILT or os.environ.get("CAMJR_EDITION", "dev")
if EDITION not in ("student", "studio", "dev"):
    EDITION = "dev"

NAMES = {"student": ("CamJr", "CamJr"), "studio": ("CamJr Studio", "CamJrStudio"),
         "dev": ("CamJr", "CamJr")}
TUTOR_ID = "CamJr"
# Release R (6 Dec 2026, rename to Edtonic / CamJr / CamJr Studio): the data folders, installer file names and
# executables used to be called Stage9Tutor and Stage9Studio. The installer AppIds did NOT change (that would break
# updates), and the first start copies the old data folder to the new name (app/core/rename_migration.py).
LEGACY_IDS = {"student": "Stage9Tutor", "studio": "Stage9Studio", "dev": "Stage9Tutor"}
LEGACY_TUTOR_ID = "Stage9Tutor"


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
    """Data folder name and installer prefix: CamJr or CamJrStudio."""
    return NAMES[EDITION][1]


def legacy_app_id() -> str:
    """The data folder name before release R: Stage9Tutor or Stage9Studio."""
    return LEGACY_IDS[EDITION]
