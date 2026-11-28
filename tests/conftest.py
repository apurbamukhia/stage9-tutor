import sys
from pathlib import Path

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
