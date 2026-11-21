"""Repair-option comparison, detour search and live situation build."""
from __future__ import annotations

import time
from datetime import datetime, timezone

from app import costs, network, situation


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


def test_situation_build_stays_fast_with_many_incidents():
    # situation.build runs on the event loop on every tick; it must not block it for seconds
    net = network.load_region("burgas_south")
    now = datetime(2026, 11, 20, 12, tzinfo=timezone.utc)
    ids = [c["id"] for c in network.bridges(net)["crossings"][:25]]

    def item(cid, status, rule):
        return {"id": cid, "crossing": cid, "name": net.crossings[cid]["name"], "status": status, "rule": rule,
                "opened_at": now.isoformat(), "failed_at": now.isoformat() if status == "confirmed" else None,
                "evidence": [{"source": "meteoalarm", "kind": "warning"}], "params": {}}

    items = [item(c, "confirmed", "F1") for c in ids[:10]] + [item(c, "suspected", "F4") for c in ids[10:]]
    started = time.perf_counter()
    built = situation.build(items, [], net, now)
    assert time.perf_counter() - started < 1.5
    assert len(built["repair_priority"]) == 10
    assert "inspection_voi" not in built


def test_bypass_setup_cost_and_exact_total_differences(client):
    base = costs.compare_repair_options()
    opts = {o["option"]: o for o in base["options"]}
    lowest = base["comparison"]["lowest_comprehensive_indirect_eur"]
    for n in (1, 2, 3):
        comp = opts[n]["science_indirect_breakdown"]["comprehensive_indirect_eur"]
        assert opts[n]["difference_from_lowest_eur"] == comp - lowest

    ceiling = base["comparison"]["bypass_max_affordable_eur"]
    assert ceiling == opts[1]["science_indirect_breakdown"]["comprehensive_indirect_eur"] - opts[3]["science_indirect_breakdown"]["comprehensive_indirect_eur"]
    assert ceiling > 0

    # Adding a bypass setup cost above the break-even ceiling flips the lower-cost option from 3 to 1
    expensive = costs.compare_repair_options(bypass_setup_eur=ceiling + 10_000)
    assert expensive["comparison"]["lower_cost_option"] == 1
    assert expensive["options"][3]["science_indirect_breakdown"]["bypass_setup_eur"] == ceiling + 10_000
    assert expensive["options"][1]["science_indirect_breakdown"]["bypass_setup_eur"] == 0

    # API route accepts valid bypass_setup_eur and rejects negative values
    ok = client.post("/v1/costs/compare", json={"bypass_setup_eur": 120000})
    assert ok.status_code == 200
    assert ok.json()["parameters"]["bypass_setup_eur"] == 120000
    bad = client.post("/v1/costs/compare", json={"bypass_setup_eur": -1})
    assert bad.status_code == 422


def test_compare_timeline_uncertainty_transport_and_stock_depletion():
    base = costs.compare_repair_options()
    o0_comp = base["options"][0]["science_indirect_breakdown"]["comprehensive_indirect_eur"]
    for opt in base["options"]:
        sb = opt["science_indirect_breakdown"]
        comp = sb["comprehensive_indirect_eur"]
        tl = opt["timeline"]
        assert len(tl) == 10  # Day 0..9
        assert tl[0]["day"] == 0
        assert tl[-1]["day"] == 9
        assert tl[-1]["cumulative_eur"] == comp
        assert all(tl[i]["cumulative_eur"] <= tl[i + 1]["cumulative_eur"] for i in range(len(tl) - 1))

        rng = sb["uncertainty_range_eur"]
        assert rng["low"] <= rng["base"] == comp <= rng["high"]
        assert opt["transport_only_eur"] <= comp
        assert opt["comprehensive_saved_vs_no_action_eur"] == o0_comp - comp
        assert opt["hospital_constraint_breached"] is True

    # Stock-depletion threshold increases daily slope after the threshold day
    dep = costs.compare_repair_options(stock_depletion_threshold_days=3.0, stock_depletion_multiplier=2.0)
    tl0 = dep["options"][0]["timeline"]
    assert (tl0[6]["cumulative_eur"] - tl0[5]["cumulative_eur"]) > (tl0[3]["cumulative_eur"] - tl0[2]["cumulative_eur"])
    base_tl1 = base["options"][1]["timeline"]
    dep_tl1 = dep["options"][1]["timeline"]
    assert (dep_tl1[6]["cumulative_eur"] - dep_tl1[5]["cumulative_eur"]) > (base_tl1[6]["cumulative_eur"] - base_tl1[5]["cumulative_eur"])
    assert dep_tl1[-1]["cumulative_eur"] == dep["options"][1]["science_indirect_breakdown"]["comprehensive_indirect_eur"]

    # Missing inputs leave timeline empty and uncertainty_range_eur as None
    missing = costs.compare_repair_options(journeys_a=None)
    assert missing["options"][1]["timeline"] == []
    assert missing["options"][1]["science_indirect_breakdown"]["uncertainty_range_eur"] is None
    assert missing["options"][1]["transport_only_eur"] is None


def test_switching_isolation_rate_accounts_for_stock_depletion():
    dep = costs.compare_repair_options(stock_depletion_threshold_days=3.0, stock_depletion_multiplier=2.0)
    sw = dep["comparison"]["switching_isolation_eur_per_person_day_opt1_vs_opt3"]
    assert sw is not None and 0 < sw < 10.0
    at_sw = costs.compare_repair_options(
        daily_isolation_eur_per_person=sw,
        stock_depletion_threshold_days=3.0,
        stock_depletion_multiplier=2.0,
    )
    o1 = at_sw["options"][1]["science_indirect_breakdown"]["comprehensive_indirect_eur"]
    o3 = at_sw["options"][3]["science_indirect_breakdown"]["comprehensive_indirect_eur"]
    assert abs(o1 - o3) <= 500
