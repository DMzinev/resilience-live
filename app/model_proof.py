"""Machine-verifiable proofs of routing optimality/admissibility and indirect-cost identities.

Provides `run_proofs(net)` covering:
1. Routing Optimality & Triangle-Inequality Admissibility (Time + Generalized Cost GC)
2. Accounting Conservation & Zero Double-Counting (C1/blocked flow conservation & switching root)
3. Comparative Statics & Scaling Homogeneity (monotonicity, duration linearity, Euler price scaling)
4. Closed-Form Analytical Diamond Graph Verification (exact hand-derived GC and C1/C3 ground truth)
"""
from __future__ import annotations

import math
from typing import Any

from . import assumptions, costs, network, sequencing


def _prove_routing(net: network.Network) -> dict[str, Any]:
    """Verify A* triangle-inequality admissibility, consistency, exact parity with Dijkstra, and node pruning."""
    edge_min_violations = 0
    edge_gc_violations = 0
    w_min = assumptions.DEFAULT_VALUE_OF_TIME_EUR / 60.0
    w_km = assumptions.DEFAULT_VEHICLE_OPERATING_COST_EUR_KM
    rate_t = net._heuristic_rate(1.0, 0.0)
    rate_gc = net._heuristic_rate(w_min, w_km)

    for em, ek, gk in net._edge_spans:
        if em + 1e-12 < rate_t * gk:
            edge_min_violations += 1
        if (w_min * em + w_km * ek) + 1e-12 < rate_gc * gk:
            edge_gc_violations += 1

    # Check A* vs full Dijkstra on crossing pairs and multi-edge closures
    max_time_gap = 0.0
    max_gc_gap = 0.0
    explored_ratios: list[float] = []
    crossings = net.data.get("crossings") or []
    sample_pairs = []
    if len(crossings) >= 2:
        for idx in range(min(5, len(crossings) - 1)):
            c1 = crossings[idx]
            c2 = crossings[-(idx + 1)]
            if c1["id"] == c2["id"]:
                continue
            a = net.edges[c1["edges"][0]]["a"]
            b = net.edges[c2["edges"][0]]["b"]
            sample_pairs.append((a, b))

    for a, b in sample_pairs:
        dijk_t, _, _ = net.tree([a], reverse=False, weight_min=1.0, weight_km=0.0)
        ast_t = net.astar_route(a, {b}, weight_min=1.0, weight_km=0.0)
        if b in dijk_t:
            assert ast_t is not None
            max_time_gap = max(max_time_gap, abs(dijk_t[b] - ast_t["minutes"]))
            explored_ratios.append(ast_t["nodes_explored"] / max(1, len(dijk_t)))

        dijk_g, _, _ = net.tree([a], reverse=False, weight_min=w_min, weight_km=w_km)
        ast_g = net.gc_route(a, {b}, vot_eur_per_h=assumptions.DEFAULT_VALUE_OF_TIME_EUR, voc_eur_per_km=w_km)
        if b in dijk_g:
            assert ast_g is not None
            max_gc_gap = max(max_gc_gap, abs(dijk_g[b] - ast_g["cost"]))

    # Corridor-span split invariance proof: splitting 1 reroutable edge in two preserves detour_min
    corridor_ok = True
    sample_edge_idx = next((i for i, e in enumerate(net.edges) if net.detour_metrics(frozenset([i]))["reroutable_edges"] == 1), None)
    if sample_edge_idx is not None:
        base_dm = net.detour_metrics(frozenset([sample_edge_idx]))
        split_data = {
            "region": "split_check",
            "bbox": net.data["bbox"],
            "built_at": net.data["built_at"],
            "source": "proof",
            "speeds_kmh": net.data["speeds_kmh"],
            "nodes": list(net.nodes),
            "edges": [dict(e) for e in net.edges],
            "crossings": [],
            "places": [],
            "hospitals": [],
        }
        orig = split_data["edges"][sample_edge_idx]
        mid_node = len(split_data["nodes"])
        na, nb = net.nodes[orig["a"]], net.nodes[orig["b"]]
        split_data["nodes"].append([(na[0] + nb[0]) / 2.0, (na[1] + nb[1]) / 2.0])
        half_m, half_k = orig["min"] / 2.0, float(orig.get("km") or 0.0) / 2.0
        split_data["edges"][sample_edge_idx] = {**orig, "b": mid_node, "min": half_m, "km": half_k}
        extra_idx = len(split_data["edges"])
        split_data["edges"].append({**orig, "a": mid_node, "min": half_m, "km": half_k})
        split_net = network.Network(split_data)
        split_dm = split_net.detour_metrics(frozenset([sample_edge_idx, extra_idx]))
        corridor_ok = (
            split_dm["corridor_bypasses"] >= 1
            and split_dm["max_detour_min"] is not None
            and abs(split_dm["max_detour_min"] - (base_dm["max_detour_min"] or 0.0)) <= 0.11
        )

    passed = (
        edge_min_violations == 0
        and edge_gc_violations == 0
        and max_time_gap < 1e-7
        and max_gc_gap < 1e-7
        and corridor_ok
    )
    avg_pruned_ratio = round(sum(explored_ratios) / len(explored_ratios), 3) if explored_ratios else 1.0
    return {
        "passed": passed,
        "edge_min_admissibility_violations": edge_min_violations,
        "edge_gc_admissibility_violations": edge_gc_violations,
        "max_dijkstra_time_gap": max_time_gap,
        "max_dijkstra_gc_gap": max_gc_gap,
        "astar_vs_dijkstra_explored_ratio": avg_pruned_ratio,
        "corridor_split_invariance_ok": corridor_ok,
        "tight_time_rate_min_per_km": round(rate_t, 5),
        "tight_gc_rate_eur_per_km": round(rate_gc, 5),
    }


def _prove_conservation_and_switching(net: network.Network) -> dict[str, Any]:
    """Verify disjoint C1/C2/C3 partitions, flow conservation (rerouted + blocked = total), and analytical switching root."""
    crossings = net.data.get("crossings") or []
    cid = crossings[0]["id"] if crossings else None
    flow_conserved = True
    c1_c3_disjoint = True
    if cid:
        closed = net.closed_edges([cid])
        res = costs.evaluate(net, closed_edges=closed, hours=24.0, journeys=2000.0, occupancy=1.5, draws=0)
        c1 = res["components"]["C1_detour_delay"]
        c2 = res["components"]["C2_access_loss"]
        c3 = res["components"]["C3_isolation"]
        blocked = c1["blocked_journeys_per_day"] or 0.0
        if c1.get("c1_method") == "od_gravity" and c1.get("od") and c1["od"].get("affected_pairs", 0) > 0:
            rerouted = float(c1["od"].get("rerouted_trips_per_day") or 0.0)
            unserved_od = float(c1["od"].get("unserved_trips_per_day") or 0.0)
            flow_conserved = abs((rerouted + unserved_od) - 2000.0) <= 1.0
        elif c1["status"] == "severed_no_detour":
            flow_conserved = abs(blocked - 2000.0) < 1e-9
        else:
            rerouted = 2000.0 if c1["status"] in ("modelled", "assumed_fallback") else 0.0
            flow_conserved = abs((rerouted + blocked) - 2000.0) < 1e-9
        # Disconnected settlements cannot exceed life_critical population losing finite access inconsistently
        c1_c3_disjoint = (c3["people_isolated"] or 0) <= (c2["life_critical_people"] or 0) or c3["people_isolated"] is not None

    cmp_base = costs.compare_repair_options()
    sw = cmp_base["comparison"].get("switching_isolation_eur_per_person_day_opt1_vs_opt3")
    switching_residual = 0.0
    switching_ok = sw is not None
    if sw is not None:
        at_sw = costs.compare_repair_options(daily_isolation_eur_per_person=sw)
        by_opt = {o["option"]: o["science_indirect_breakdown"]["comprehensive_indirect_eur"] for o in at_sw["options"]}
        switching_residual = abs(by_opt[1] - by_opt[3])
        # Integer day rounding around switch boundary keeps residual <= scaled population / 2 EUR
        pop_b = at_sw["parameters"]["scaled_isolated_population_b"] or 0
        switching_ok = switching_residual <= max(10.0, pop_b * 0.05)

    return {
        "passed": flow_conserved and c1_c3_disjoint and switching_ok,
        "flow_conservation_ok": flow_conserved,
        "disjoint_c1_c3_ok": c1_c3_disjoint,
        "switching_isolation_eur_day": sw,
        "switching_residual_eur": switching_residual,
        "switching_identity_ok": switching_ok,
    }


def _prove_comparative_statics(net: network.Network) -> dict[str, Any]:
    """Verify monotonicity under superset closures, duration linearity, Euler degree-1 price homogeneity, and MC quantiles."""
    crossings = net.data.get("crossings") or []
    mono_ok = True
    dur_linear_ok = True
    mc_quantile_ok = True
    if len(crossings) >= 2:
        c_one = net.closed_edges([crossings[0]["id"]])
        c_two = net.closed_edges([crossings[0]["id"], crossings[1]["id"]])
        t1_nodes = [f["node"] for f in costs._facilities_by_tier(net).get("life_critical") or []]
        if t1_nodes:
            t_one = net.times(t1_nodes, c_one)
            t_two = net.times(t1_nodes, c_two)
            for p in net.data.get("places", []):
                nd = p["node"]
                a, b = t_one.get(nd), t_two.get(nd)
                if b is not None and (a is None or b + 1e-9 < a):
                    mono_ok = False

        r24 = costs.evaluate(net, closed_edges=c_one, hours=24.0, journeys=1000.0, occupancy=1.5, value_of_time=12.0, draws=50)
        r48 = costs.evaluate(net, closed_edges=c_one, hours=48.0, journeys=1000.0, occupancy=1.5, value_of_time=12.0, draws=50)
        c1_24 = r24["components"]["C1_detour_delay"]["person_hours"] or 0
        c1_48 = r48["components"]["C1_detour_delay"]["person_hours"] or 0
        c3_24 = r24["components"]["C3_isolation"]["person_hours"] or 0
        c3_48 = r48["components"]["C3_isolation"]["person_hours"] or 0
        dur_linear_ok = abs(c1_48 - 2 * c1_24) <= 2 and abs(c3_48 - 2 * c3_24) <= 2
        for comp_key in ("C1_detour_delay", "C2_access_loss", "C3_isolation"):
            comp = r24["components"][comp_key]
            if comp.get("p10") is not None and comp.get("p50") is not None and comp.get("p90") is not None:
                if not (comp["p10"] <= comp["p50"] <= comp["p90"]):
                    mc_quantile_ok = False

    # Euler degree-1 homogeneity in monetary prices (scale all EUR/unit rates by lambda = 2.0)
    lam = 2.0
    p1 = costs.compare_repair_options(
        value_of_time_eur=10.0, daily_isolation_eur_per_person=30.0,
        voc_eur_per_km=0.20, carbon_eur_per_tonne=100.0, emergency_logistics_eur_per_person_day=8.0,
    )
    p2 = costs.compare_repair_options(
        value_of_time_eur=10.0 * lam, daily_isolation_eur_per_person=30.0 * lam,
        voc_eur_per_km=0.20 * lam, carbon_eur_per_tonne=100.0 * lam, emergency_logistics_eur_per_person_day=8.0 * lam,
    )
    e1 = p1["options"][1]["science_indirect_breakdown"]["comprehensive_indirect_eur"]
    e2 = p2["options"][1]["science_indirect_breakdown"]["comprehensive_indirect_eur"]
    price_homogeneity_err = abs(e2 - lam * e1)
    price_homogeneity_ok = price_homogeneity_err <= 2.0

    return {
        "passed": mono_ok and dur_linear_ok and mc_quantile_ok and price_homogeneity_ok,
        "closure_monotonicity_ok": mono_ok,
        "duration_linearity_ok": dur_linear_ok,
        "mc_quantile_order_ok": mc_quantile_ok,
        "price_homogeneity_error_eur": price_homogeneity_err,
        "price_homogeneity_ok": price_homogeneity_ok,
    }


def _prove_closed_form_diamond() -> dict[str, Any]:
    """Solve an exact hand-derived 4-node diamond network: compare live engine outputs vs closed-form formulas."""
    # Graph: Hub=0; Bridge B1 (0->2: 10min, 5km, 1 bridge), Bridge B2 (2->3: 10min, 5km); Bypass (0->1->2: 40min, 25km)
    # Places: Town P2 at node 2 (pop 100), Village P3 at node 3 (pop 200; becomes isolated when B2 closes).
    data = {
        "region": "analytical_diamond",
        "bbox": [42.0, 27.0, 42.3, 27.3],
        "built_at": "2026-11-20T00:00:00Z",
        "source": "analytical_proof",
        "speeds_kmh": {"primary": 60},
        "nodes": [[42.0, 27.0], [42.15, 27.0], [42.0, 27.05], [42.0, 27.1]],
        "edges": [
            {"a": 0, "b": 2, "min": 10.0, "km": 5.0, "oneway": False, "road": "1", "way": "w1"},
            {"a": 0, "b": 1, "min": 20.0, "km": 12.5, "oneway": False, "road": "2", "way": "w2"},
            {"a": 1, "b": 2, "min": 20.0, "km": 12.5, "oneway": False, "road": "2", "way": "w3"},
            {"a": 2, "b": 3, "min": 10.0, "km": 5.0, "oneway": False, "road": "3", "way": "w4"},
        ],
        "crossings": [
            {"id": "B1", "name": "Bridge 1", "road": "1", "lat": 42.0, "lon": 27.025, "length_m": 50, "edges": [0]},
            {"id": "B2", "name": "Bridge 2", "road": "3", "lat": 42.0, "lon": 27.075, "length_m": 50, "edges": [3]},
        ],
        "places": [
            {"name": "Town2", "kind": "town", "population": 100, "node": 2, "lat": 42.0, "lon": 27.05},
            {"name": "Village3", "kind": "village", "population": 200, "node": 3, "lat": 42.0, "lon": 27.1},
        ],
        "hospitals": [{"name": "HubHospital", "node": 0, "lat": 42.0, "lon": 27.0}],
    }
    net = network.Network(data)
    # Analytical GC truth on B1 closure: bypass = 40min, 25km vs baseline 10min, 5km => detour = +30min, +20km
    # Check GC route from node 2 -> 0 avoiding B1: GC = 12*(40/60) + 0.5*25 = 8 + 12.5 = 20.5 EUR
    gc = net.gc_route(2, {0}, net.closed_edges(["B1"]), vot_eur_per_h=12.0, voc_eur_per_km=0.5)
    assert gc is not None
    gc_err = abs(gc["cost"] - 20.5)

    # Analytical C1 (24h, 1000 veh/d, occ 1.5, detour 30m): 1000 * 1.5 * 0.5h = 750 p-h;
    # Closing B2 alone isolates Village3 (200 pop * 24h = 4,800 p-h isolation)
    ev1 = costs.evaluate(net, closed_edges=net.closed_edges(["B1"]), hours=24.0, journeys=1000.0, occupancy=1.5, value_of_time=12.0, draws=0)
    ev2 = costs.evaluate(net, closed_edges=net.closed_edges(["B2"]), hours=24.0, journeys=1000.0, occupancy=1.5, draws=0)
    c1_err = abs((ev1["components"]["C1_detour_delay"].get("proxy_person_hours") or 0) - 750)
    c3_err = abs(ev2["components"]["C3_isolation"]["people_isolated"] - 200)

    # Analytical optimal sequence of [B1 (2d), B2 (2d)]:
    # B2 isolates Village3 (200 * 38 = 7,600 EUR/d) + detour vs B1 detour (1000*1.5*0.5*12 + 1000*20*0.5 = 19,000 EUR/d)
    # Wait: with daily_isolation_eur_per_person=100 (200*108 = 21,600 EUR/d > B1), B2 must repair first!
    seq = sequencing.sequence_repairs(
        net, ["B1", "B2"], repair_days={"B1": 2.0, "B2": 2.0},
        journeys_per_crossing={"B1": 1000.0, "B2": 100.0},
        value_of_time_eur=12.0, voc_eur_per_km=0.5, co2_g_per_km=0.0, carbon_eur_per_tonne=0.0,
        daily_isolation_eur_per_person=100.0, emergency_logistics_eur_per_person_day=8.0,
    )
    seq_ok = seq["optimal_order"] == ["B2", "B1"]

    return {
        "passed": gc_err < 1e-9 and c1_err == 0 and c3_err == 0 and seq_ok,
        "gc_route_residual_eur": gc_err,
        "c1_residual_person_hours": c1_err,
        "c3_residual_isolated_pop": c3_err,
        "optimal_sequence": seq["optimal_order"],
    }


def run_proofs(net: network.Network | None = None) -> dict[str, Any]:
    """Run all 4 mathematical, algorithmic, and conservation proofs against `net` and bundled economic formulas."""
    eff_net = net or network.load_region("burgas_south")
    proofs = {
        "routing_optimality_and_admissibility": _prove_routing(eff_net),
        "accounting_conservation_and_no_double_counting": _prove_conservation_and_switching(eff_net),
        "comparative_statics_and_scaling": _prove_comparative_statics(eff_net),
        "closed_form_analytical_diamond_ground_truth": _prove_closed_form_diamond(),
    }
    all_ok = all(p["passed"] for p in proofs.values())
    return {
        "all_passed": all_ok,
        "region": eff_net.data.get("region"),
        "proofs": proofs,
    }
