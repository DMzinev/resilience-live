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
