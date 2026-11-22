"""Pre-event reliability and auditability regression tests (B1, C1, A3)."""
from __future__ import annotations

import hashlib
from pathlib import Path

from app import costs, network
from app.hazard_adapters import flood

ROOT = Path(__file__).resolve().parent.parent


def test_b1_run_manifest_determinism_and_fields(client, monkeypatch):
    monkeypatch.setenv("GIT_SHA", "abc1234")
    monkeypatch.delenv("RENDER_GIT_COMMIT", raising=False)

    net = network.load_region("burgas_south_rezovo")
    expected_net_ver = hashlib.sha256((ROOT / "data" / "burgas_south_rezovo.json").read_bytes()).hexdigest()
    assert net.version == expected_net_ver

    fp = flood.from_closures(net, ["X027"], event_id="X027", duration_hours=24.0)
    r1 = costs.evaluate(net, fp, hours=24.0, journeys=2500.0, occupancy=1.5, draws=10)
    r2 = costs.evaluate(net, fp, hours=24.0, journeys=2500.0, occupancy=1.5, draws=10)

    run1 = r1["run"]
    run2 = r2["run"]
    assert run1["run_id"] == run2["run_id"]
    assert run1["code_version"] == "abc1234"
    assert run1["network_version"] == expected_net_ver
    assert run1["assumption_profile"] == "team_default"
    assert run1["assumption_profile_version"] == "1.0"
    assert run1["hazard_source_ids"] == ["X027"]
    assert run1["generated_at"]
    assert r1["components"] == r2["components"]

    monkeypatch.delenv("GIT_SHA", raising=False)
    monkeypatch.delenv("RENDER_GIT_COMMIT", raising=False)
    r_dev = costs.evaluate(net, fp, hours=24.0, journeys=2500.0, occupancy=1.5, draws=10)
    assert r_dev["run"]["code_version"] == "dev"
    assert r_dev["run"]["run_id"] == run1["run_id"]

    # Changing any input must change run_id
    r_hours = costs.evaluate(net, fp, hours=48.0, journeys=2500.0, occupancy=1.5, draws=10)
    r_j = costs.evaluate(net, fp, hours=24.0, journeys=2501.0, occupancy=1.5, draws=10)
    r_ct = costs.evaluate(net, fp, hours=24.0, crossing_traffic={"X027": 2500.0}, occupancy=1.5, draws=10)
    r_sea = costs.evaluate(net, fp, hours=24.0, journeys=2500.0, occupancy=1.5, seasonal_multiplier=1.5, draws=10)
    fp_b = flood.from_closures(net, ["X027", "X046"], event_id="X027,X046", duration_hours=24.0)
    r_cr = costs.evaluate(net, fp_b, hours=24.0, journeys=2500.0, occupancy=1.5, draws=10)
    ids = {r["run"]["run_id"] for r in (r_hours, r_j, r_ct, r_sea, r_cr)}
    assert len(ids) == 5 and run1["run_id"] not in ids

    # Scenario and compare endpoints expose complete run manifests
    sc = client.post("/v1/costs/scenario", json={
        "region": "burgas_south_rezovo", "crossings": ["X027"], "hours": 24, "journeys": 2500, "occupancy": 1.5,
    })
    assert sc.status_code == 200
    assert sc.json()["run"]["network_version"] == expected_net_ver

    cmp1 = client.post("/v1/costs/compare", json={})
    cmp2 = client.post("/v1/costs/compare", json={})
    assert cmp1.status_code == 200 and cmp2.status_code == 200
    assert cmp1.json()["run"]["run_id"] == cmp2.json()["run"]["run_id"]
    assert cmp1.json()["run"]["assumption_profile"] == "team_default"
    assert cmp1.json()["run"]["hazard_source_ids"] == ["tsarevo_s1_x027_x045"]
    cmp_chg = client.post("/v1/costs/compare", json={"bypass_setup_eur": 12000})
    assert cmp_chg.status_code == 200
    assert cmp_chg.json()["run"]["run_id"] != cmp1.json()["run"]["run_id"]
