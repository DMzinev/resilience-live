import importlib
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

KEY = "test-key"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("POLLING", "0")
    monkeypatch.setenv("OPERATOR_KEY", KEY)
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 't.db'}")
    from app import config, main
    importlib.reload(config)
    importlib.reload(main)
    with TestClient(main.app) as c:
        yield c


def post(c, body, key=KEY):
    return c.post("/v1/reports", json=body, headers={"X-Operator-Key": key} if key else {})


def test_read_endpoints(client):
    assert client.get("/v1/health").json()["status"] == "ok"
    r = client.get("/v1/network")
    assert r.status_code == 200 and r.json()["crossings"]
    assert client.get("/v1/network", headers={"If-None-Match": r.headers["etag"]}).status_code == 304
    assert "counts" in client.get("/v1/situation").json()


def test_auth(client):
    assert post(client, {"crossing": "X045", "action": "close"}, key=None).status_code == 401
    assert post(client, {"crossing": "X045", "action": "close"}, key="wrong").status_code == 401


def test_operator_close_then_open(client):
    at = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    assert post(client, {"crossing": "X045", "action": "close", "at": at}).status_code == 200
    s = client.get("/v1/situation").json()
    assert s["counts"]["confirmed"] == 1
    assert s["situation"]["isolation"]["people_now"] > 0
    assert post(client, {"crossing": "X045", "action": "open"}).status_code == 200
    assert client.get("/v1/situation").json()["counts"]["confirmed"] == 0
    assert len(client.get("/v1/events").json()) >= 2


def test_bad_input(client):
    assert post(client, {"crossing": "NOPE", "action": "close"}).status_code in (400, 404, 422)
    future = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    assert post(client, {"crossing": "X045", "action": "close", "at": future}).status_code in (400, 422)


def test_scenario(client):
    r = client.post("/v1/scenario", json={"crossings": ["X045"]})
    assert r.status_code == 200
