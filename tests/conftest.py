import importlib

import pytest
from fastapi.testclient import TestClient

OPERATOR_KEY = "test-key"


@pytest.fixture
def client(tmp_path, monkeypatch):
    """The app on a fresh SQLite file, no outbound polling, operator key OPERATOR_KEY."""
    monkeypatch.setenv("POLLING", "0")
    monkeypatch.setenv("OPERATOR_KEY", OPERATOR_KEY)
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    from app import config, main
    importlib.reload(config)
    importlib.reload(main)
    with TestClient(main.app) as c:
        yield c
