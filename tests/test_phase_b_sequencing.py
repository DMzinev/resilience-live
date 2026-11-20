"""Phase B tests: generalized repair sequencing, hospital cap, stock-depletion opt-in, Value-of-Information (VOI), graph A/B, and live situation integration."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app import config, costs, main, network, situation


def test_sequence_dp_beats_or_matches_greedy_and_enforces_hospital_cap():
    from app.sequencing import sequence_repairs

    net = network.load_region("burgas_south")
    # X045 isolates 2,485 residents; X027 only causes detour on II-99
    res = sequence_repairs(
        net,
        ["X027", "X045"],
        repair_days={"X027": 3.0, "X045": 4.0},
        journeys_per_crossing={"X027": 2500.0, "X045": 1309.0},
        max_hospital_min_cap=45.0,
    )
    assert res["method"] == "exact_bitmask_dp"
    assert res["conditional"] is True
    # Repairing X045 first cuts isolation window sharply compared to X027 first
    assert res["optimal_order"][0] == "X045"
    assert res["cumulative_loss_eur"] <= res["greedy_loss_eur"]
    assert len(res["steps"]) == 2
    assert res["steps"][0]["isolated_pop"] > 0


def test_sequence_stock_depletion_disabled_by_default_and_activates_when_opted_in():
    from app.sequencing import sequence_repairs

    net = network.load_region("burgas_south")
    base = sequence_repairs(net, ["X045"], repair_days={"X045": 5.0})
    assert base["stock_depletion_surcharge_eur"] == 0

    with_stock = sequence_repairs(
        net,
        ["X045"],
        repair_days={"X045": 5.0},
        stock_depletion_threshold_days=2.0,
        stock_depletion_multiplier=1.8,
    )
    assert with_stock["stock_depletion_surcharge_eur"] > 0
    assert with_stock["cumulative_loss_eur"] > base["cumulative_loss_eur"]


def test_voi_ranking_identifies_high_regret_unverified_crossing():
    from app.sequencing import rank_inspection_voi

    net = network.load_region("burgas_south")
    # 1) Pure EUR plan flip (repair_days X027=6d vs X045=2d): inspecting X045 avoids EUR regret
    voi = rank_inspection_voi(
        net,
        confirmed_crossings=["X027"],
        unverified_crossings={"X001": "suspected", "X045": "reported"},
        repair_days={"X027": 6.0, "X045": 2.0, "X001": 2.0},
        journeys_per_crossing={"X027": 2500.0, "X045": 1309.0, "X001": 300.0},
    )
    assert voi["top_to_inspect"] == "X045"
    rows = {r["crossing"]: r for r in voi["candidates"]}
    assert rows["X045"]["evpi_eur"] > rows["X001"]["evpi_eur"]
    assert rows["X045"]["isolated_pop_if_closed"] > 0

    # 2) Hard hospital response cap: inspecting X045 avoids massive hospital-cap person-days
    voi_cap = rank_inspection_voi(
        net,
        confirmed_crossings=["X027"],
        unverified_crossings={"X001": "suspected", "X045": "reported"},
        repair_days={"X027": 3.0, "X045": 4.0, "X001": 2.0},
        journeys_per_crossing={"X027": 2500.0, "X045": 1309.0, "X001": 300.0},
        max_hospital_min_cap=45.0,
    )
    assert voi_cap["top_to_inspect"] == "X045"
    cap_rows = {r["crossing"]: r for r in voi_cap["candidates"]}
    assert cap_rows["X045"]["plan_flipped_if_closed"] is True
    assert cap_rows["X045"]["evpi_cap_person_days"] > cap_rows["X001"]["evpi_cap_person_days"]


def test_compare_repair_options_graph_driven_region_and_stock_depletion():
    # Dynamic graph computation on Gabrovo crossings without Tsarevo frozen literals
    net = network.load_region("gabrovo")
    ranked = network.bridges(net)["crossings"]
    c_a, c_b = ranked[0]["id"], ranked[1]["id"]
    dyn = costs.compare_repair_options(
        region="gabrovo",
        crossing_a=c_a,
        crossing_b=c_b,
        stock_depletion_threshold_days=2.0,
        stock_depletion_multiplier=1.5,
    )
    assert dyn["case_study"]["id"].startswith("dynamic_gabrovo_")
    assert dyn["case_study"]["dynamic_from_network"] is True
    assert dyn["parameters"]["stock_depletion_threshold_days"] == 2.0


def test_detour_metrics_prioritizes_arterial_roads_before_truncation():
    net = network.load_region("burgas_south")
    # Pick 42 unclassified/minor edges at low indices PLUS primary/2-digit arterial edges at higher indices
    minor = [i for i, e in enumerate(net.edges) if str(e.get("road") or "") in ("unclassified", "residential", "")][:42]
    arterial = [i for i, e in enumerate(net.edges) if str(e.get("road") or "") == "99" or e.get("road") == "primary"]
    assert arterial and len(minor) >= 15
    # Fill remaining minor slots with 4-digit tertiary roads (e.g. 9901) at lower priority than 2-digit '99'
    if len(minor) < 42:
        extra_minor = [i for i, e in enumerate(net.edges) if str(e.get("road") or "").isdigit() and len(str(e.get("road"))) >= 4][: 42 - len(minor)]
        minor.extend(extra_minor)
    assert len(minor) >= 40
    dm = net.detour_metrics(frozenset(minor + arterial[:2]))
    assert dm["truncated"] is True
    assert "99" in dm["road_classes"] or "primary" in dm["road_classes"]


def test_situation_and_api_sequence_endpoint(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'phase_b.db'}")
    monkeypatch.setattr(config, "POLLING", False)

    net = network.load_region("burgas_south")
    now = datetime(2026, 11, 20, 12, tzinfo=timezone.utc)
    open_items = [
        {"id": "i1", "crossing": "X027", "name": net.crossings["X027"]["name"], "status": "confirmed",
         "rule": "F1", "opened_at": now.isoformat(), "failed_at": now.isoformat(), "evidence": [], "params": {}},
        {"id": "i2", "crossing": "X045", "name": net.crossings["X045"]["name"], "status": "reported",
         "rule": "F3", "opened_at": now.isoformat(), "failed_at": None,
         "evidence": [{"source": "Road agency", "kind": "restriction"}], "params": {}},
    ]
    built = situation.build(open_items, [], net, now)
    assert built["inspection_voi"]["top_to_inspect"] == "X045"
    assert any(a["kind"] == "inspect_voi" for a in built["actions"])

    with TestClient(main.app) as client:
        r = client.post(
            "/v1/costs/sequence",
            json={
                "confirmed_crossings": ["X027"],
                "unverified_crossings": {"X045": "reported", "X001": "suspected"},
            },
        )
        assert r.status_code == 200
        body = r.json()
        assert body["sequence"]["optimal_order"] == ["X027"]
        assert body["voi"]["top_to_inspect"] == "X045"


def test_sequence_insertion_local_search_for_more_than_ten_crossings():
    from app.sequencing import sequence_repairs

    net = network.load_region("burgas_south")
    eleven = [c["id"] for c in network.bridges(net)["crossings"][:11]]
    res = sequence_repairs(net, eleven)
    assert res["method"] == "insertion_local_search"
    assert len(res["optimal_order"]) == 11
    assert res["cumulative_loss_eur"] <= res["greedy_loss_eur"]
