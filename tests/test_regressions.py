"""One test per verified bug fixed during the clean-up pass."""
import asyncio
import importlib
import json
import os
import time
from collections import OrderedDict, deque
from datetime import datetime, timedelta, timezone

import pytest

from app import costs, galileo, network
from app.agent import tools
from conftest import OPERATOR_KEY


def test_burgas_crossing_ids_are_not_reused_in_other_regions():
    base, gabrovo = network.load(), network.load_region("gabrovo")
    # X045 exists in both extracts but names different bridges; only burgas_south variants are mapped
    assert network.region_crossings(base, "gabrovo", gabrovo, ["X045"]) == ["X045"]
    with pytest.raises(ValueError):
        base.map_crossings_by_way(gabrovo, ["X045"])
    assert network.region_crossings(base, "burgas_south_rezovo", network.load_region("burgas_south_rezovo"), ["X027"])


def test_replay_fire_cache_is_bounded(monkeypatch):
    net = network.load_region("emsr738")
    monkeypatch.setattr(tools.fire, "from_replay", lambda net, payload, buffer_m=None: object())  # skip ~2.6 s match
    tools._REPLAY_FIRE_CACHE.clear()
    for i in range(tools._REPLAY_FIRE_CACHE_MAX + 4):
        tools.load_replay_fire(net, "EMSR738", buffer_m=float(i))
    assert len(tools._REPLAY_FIRE_CACHE) == tools._REPLAY_FIRE_CACHE_MAX
    tools._REPLAY_FIRE_CACHE.clear()  # do not leak stub footprints into other tests


def test_replay_cache_tracks_network_and_file_and_copies_footprints(monkeypatch, tmp_path):
    from app.hazard_adapters import flood

    monkeypatch.setattr(tools, "_REPLAY_FIRE_CACHE", OrderedDict())
    monkeypatch.setattr(tools, "REPLAY_DIR", tmp_path)
    monkeypatch.setattr(tools, "id", lambda _: 1, raising=False)
    path = tmp_path / "sample_fire.json"
    path.write_text(json.dumps({"marker": "first"}), encoding="utf-8")
    original_stat = path.stat()
    base = network.load()
    first_net = network.Network({**base.data, "marker": "network-a"})
    second_net = network.Network({**base.data, "marker": "network-b"})

    def match(net, payload, buffer_m=None):
        return flood.from_closures(net, ["X027"], notes=[net.data["marker"], payload["marker"]])

    monkeypatch.setattr(tools.fire, "from_replay", match)
    first = tools.load_replay_fire(first_net, "sample")
    first.notes.append("caller mutation")
    assert tools.load_replay_fire(first_net, "sample").notes == ["network-a", "first"]
    assert tools.load_replay_fire(second_net, "sample").notes == ["network-b", "first"]
    path.write_text(json.dumps({"marker": "other"}), encoding="utf-8")
    os.utime(path, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))
    assert tools.load_replay_fire(second_net, "sample").notes == ["network-b", "other"]


def test_unknown_region_creates_no_lock(client):
    assert client.get("/v1/network", params={"region": "nowhere"}).status_code == 404
    assert "nowhere" not in client.app.state.network_locks


def test_one_cached_copy_of_burgas_south():
    assert network.load() is network.load_region("burgas_south")


def test_restore_skips_incidents_on_crossings_missing_from_the_extract(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'restore.db'}")
    from app import config
    importlib.reload(config)
    from app.engine import Engine
    from app.store import Store

    async def run():
        store = Store()
        await store.start()
        t = datetime.now(timezone.utc).isoformat()
        await store.save_incident({"id": "gone", "crossing": "X999", "status": "confirmed", "peak": "confirmed",
                                   "rule": "F1", "opened_at": t, "failed_at": t, "closed_at": None})
        engine = Engine(store, network.load(), sources=[])
        await engine.restore()  # used to raise "Unknown crossing id: X999"
        assert "X999" not in engine.open
        await store.close()

    asyncio.run(run())


def test_failed_at_tolerates_missing_observation_time():
    from app.engine import Engine
    t = datetime(2026, 11, 20, tzinfo=timezone.utc)
    ev = [{"kind": "inundation", "observed_at": None}, {"kind": "hazard", "observed_at": (t - timedelta(hours=1)).isoformat()}]
    assert Engine._failed_at(ev, "F2", t) == t - timedelta(hours=1)
    assert Engine._failed_at([{"kind": "closure", "observed_at": None}], "F1", t) == t


def test_option3_bypass_runs_until_road_b_is_repaired():
    opt3 = costs.compare_repair_options(repair_days_a=3, repair_days_b=6, bypass_days_b=1)["options"][3]
    # bypass 1 d, then A 3 d, then B 6 d: the bypass carries B's traffic from day 1 to day 10
    assert opt3["road_a_closed_days"] == 4
    assert opt3["bypass_b_active_days"] == 9


def test_cap_mock_is_not_labelled_as_observed():
    cap = galileo.mock_cap_alert(incident_id="CAP-X045", crossing_name="Bridge", lat=42.1, lon=27.8)
    assert "<certainty>Observed</certainty>" not in cap["cap_xml"]
    assert "Confirmed" not in cap["headline"]


def test_report_says_whether_it_was_persisted(client):
    r = client.post("/v1/reports", json={"crossing": "X045", "action": "report"}, headers={"X-Operator-Key": OPERATOR_KEY})
    assert r.status_code == 200 and r.json()["persisted"] is True
    client.app.state.store.ok = False  # database down: the action only lives in memory
    r = client.post("/v1/reports", json={"crossing": "X045", "action": "clear"}, headers={"X-Operator-Key": OPERATOR_KEY})
    assert r.status_code == 200 and r.json()["persisted"] is False


def test_footprint_and_cap_endpoints_are_rate_limited(client):
    from app import main
    client.app.state.compute_requests["testclient"] = deque([time.monotonic()] * main._COMPUTE_MAX_REQUESTS)
    assert client.get("/v1/hazards/EMSR738/footprint", params={"region": "emsr738"}).status_code == 429
    assert client.get("/v1/galileo/cap/X045").status_code == 429
    assert client.post("/v1/scenario", json={"crossings": ["X045"]}).status_code == 429


def test_datex_falls_back_two_days(monkeypatch):
    from app import http as feeds
    from app.sources import datex

    net = network.load()
    now = datetime(2026, 11, 21, 12, tzinfo=timezone.utc)
    seen = []
    sample = "<d2LogicalModel xmlns='http://datex2.eu/schema/2/2_0'></d2LogicalModel>"

    async def fake_get(_http, url, **_kw):
        seen.append(url)
        if "20261119_" in url:
            return sample
        raise feeds.FeedError("HTTP 404")

    monkeypatch.setattr(datex.feeds, "get", fake_get)
    sigs, raws, errs = asyncio.run(datex.poll(None, net, now, None))
    assert errs == [] and len(raws) == len(datex.CATEGORIES)
    assert any("20261119_roadworks_r01.xml" in u for u in seen)


def test_glofas_retries_on_429(monkeypatch):
    from app import http as feeds
    from app.sources import glofas

    calls = {"n": 0}

    async def fake_get_json(_http, _url, params=None):
        calls["n"] += 1
        if calls["n"] == 1:
            raise feeds.FeedError("HTTP 429 Too Many Requests")
        return {"daily": {"time": [], "river_discharge": []}}

    async def fast_sleep(_s):
        return None

    monkeypatch.setattr(glofas.feeds, "get_json", fake_get_json)
    monkeypatch.setattr(glofas.asyncio, "sleep", fast_sleep)
    res = asyncio.run(glofas._get_json_paced(None, glofas.URL, {}))
    assert calls["n"] == 2 and "daily" in res
