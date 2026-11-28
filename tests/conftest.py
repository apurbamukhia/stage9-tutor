import os
import sys
from pathlib import Path

os.environ.setdefault("STAGE9_CLASSIC_UI", "1")   # the web screens have their own test (tests/test_web.py)

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import Paths, Settings  # noqa: E402
from app.core import demo  # noqa: E402
from app.db.connection import Database  # noqa: E402


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("STAGE9_DATA_DIR", str(tmp_path))
    paths = Paths(tmp_path)
    paths.ensure()
    settings = Settings(paths.settings)
    db = Database(paths, demo=True)
    db.open()
    demo.load_demo(db, settings)
    yield db, paths, settings
    db.close()


@pytest.fixture
def empty_env(tmp_path):
    paths = Paths(tmp_path)
    paths.ensure()
    settings = Settings(paths.settings)
    db = Database(paths, demo=False)
    db.open()
    yield db, paths, settings
    db.close()
