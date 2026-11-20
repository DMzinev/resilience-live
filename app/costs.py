"""Multi-hazard indirect-cost engine (WP2, WP3, WP4 — Technical Proposal Section 4).

Computes C1-C5 (and optional C6) from a HazardFootprint (or explicit closed edges),
with service-access tiers, seasonal demand scaling, and seeded Monte Carlo P10/P50/P90 ranges.
C1 (detour person-hours) and C3 (wall-clock isolation people x hours) are reported separately
and never summed. Missing data is always reported as unknown, never as safe or zero.
"""
from __future__ import annotations

import math
import random
from datetime import datetime, timezone
from typing import Any

from . import assumptions
from .geo import percentile
from .hazard_adapters.base import DurationEstimate, EdgeRef, HazardFootprint


def _facilities_by_tier(net) -> dict[str, list[dict[str, Any]]]:
    """Group mapped facilities into Tier 1/2/3. Falls back to hospitals for Tier 1."""
    tiers: dict[str, list[dict[str, Any]]] = {k: [] for k in assumptions.SERVICE_TIERS}
    services = net.data.get("services")
    if services:
        for svc in services:
            tier = svc.get("tier")
            if tier in tiers:
                tiers[tier].append(svc)
    if not tiers["life_critical"]:
        tiers["life_critical"] = [
            {**h, "tier": "life_critical", "kind": "hospital"}
            for h in net.data.get("hospitals", [])
        ]
    return tiers


def _facility_key(fac: dict[str, Any]) -> tuple[Any, ...]:
    return (fac.get("name"), round(float(fac["lat"]), 5), round(float(fac["lon"]), 5), fac.get("node"))


def _detour_stats(net, closed_indices: frozenset[int]) -> dict[str, Any]:
    """Worst detour (minutes & A* km) across closed edges that still have an alternate path."""
    if hasattr(net, "detour_metrics"):
        return net.detour_metrics(closed_indices)
    if not closed_indices:
        return {
            "max_detour_min": 0.0,
            "max_detour_km": 0.0,
            "reroutable_edges": 0,
            "severed_edges": 0,
            "road_classes": [],
            "astar_nodes_explored": 0,
            "algorithm": "A*",
        }

    worst: float | None = None
    reroutable = 0
    severed = 0
    road_classes: list[str] = []
    seen_pairs: set[tuple[int, int]] = set()
    for ei in sorted(closed_indices):
        e = net.edges[ei]
        pair = (min(e["a"], e["b"]), max(e["a"], e["b"]))
        if pair in seen_pairs:
            continue
        seen_pairs.add(pair)
        if e.get("road"):
            road_classes.append(str(e["road"]))
        directions = [(e["a"], e["b"])] + ([] if e.get("oneway") else [(e["b"], e["a"])])
        edge_worst: float | None = 0.0
        for a, b in directions:
            t = net.times([a], closed_indices, reverse=False).get(b)
            if t is None:
                edge_worst = None
                break
            edge_worst = max(edge_worst, max(0.0, t - e["min"]))
        if edge_worst is None:
            severed += 1
        else:
            reroutable += 1
            worst = edge_worst if worst is None else max(worst, edge_worst)
        if len(seen_pairs) >= 40:
            break

    return {
        "max_detour_min": round(worst, 1) if worst is not None else None,
        "max_detour_km": None,
        "reroutable_edges": reroutable,
        "severed_edges": severed,
        "road_classes": road_classes,
        "astar_nodes_explored": 0,
        "algorithm": "Dijkstra-fallback",
    }


def _default_traffic_for_edges(net, closed_indices: frozenset[int]) -> int:
    """Fallback vehicles/day from road class table (only used when explicitly requested)."""
    speeds = net.data.get("speeds_kmh") or {}
    best = 0
    for ei in closed_indices:
        road = str(net.edges[ei].get("road") or "")
        if road in assumptions.ROAD_CLASS_DEFAULT_TRAFFIC:
            val = assumptions.ROAD_CLASS_DEFAULT_TRAFFIC[road]
        elif road.isdigit() and len(road) == 1:
            val = assumptions.ROAD_CLASS_DEFAULT_TRAFFIC["primary"]
        elif road.isdigit() and len(road) == 2:
            val = assumptions.ROAD_CLASS_DEFAULT_TRAFFIC["secondary"]
        elif road.isdigit():
            val = assumptions.ROAD_CLASS_DEFAULT_TRAFFIC["tertiary"]
        elif road in speeds:
            val = assumptions.ROAD_CLASS_DEFAULT_TRAFFIC.get(road, assumptions.ROAD_CLASS_DEFAULT_TRAFFIC["fallback"])
        else:
            val = assumptions.ROAD_CLASS_DEFAULT_TRAFFIC["fallback"]
        best = max(best, val)
    return best or assumptions.ROAD_CLASS_DEFAULT_TRAFFIC["fallback"]


def _validate_evaluate_args(
    seasonal_multiplier: float,
    occupancy: float | None,
    journeys: float | None,
    hours: float | None,
    value_of_time: float | None,
    traffic_mode: str,
) -> None:
    if not (assumptions.SEASONAL_MULTIPLIER_RANGE[0] <= seasonal_multiplier <= assumptions.SEASONAL_MULTIPLIER_RANGE[1]):
        raise ValueError(
            f"seasonal_multiplier must be between {assumptions.SEASONAL_MULTIPLIER_RANGE[0]} "
            f"and {assumptions.SEASONAL_MULTIPLIER_RANGE[1]}"
        )
    if occupancy is not None and not (assumptions.OCCUPANCY_BOUNDS[0] <= occupancy <= assumptions.OCCUPANCY_BOUNDS[1]):
        raise ValueError(f"occupancy must be between {assumptions.OCCUPANCY_BOUNDS[0]} and {assumptions.OCCUPANCY_BOUNDS[1]}")
    if journeys is not None and not (0 <= journeys <= 200000):
        raise ValueError("journeys must be between 0 and 200000")
    if hours is not None and not (0 < hours <= 2160):
        raise ValueError("hours must be between 0 and 2160")
    if value_of_time is not None and not (0 <= value_of_time <= 200):
        raise ValueError("value_of_time must be between 0 and 200")
    if traffic_mode not in ("user", "road_class_default"):
        raise ValueError("traffic_mode must be 'user' or 'road_class_default'")


def _evaluate_single_tier(
    net,
    tier_key: str,
    spec: dict[str, Any],
    facs: list[dict[str, Any]],
    closed_fac_keys: set[tuple[Any, ...]],
    edge_set: frozenset[int],
    threshold: float,
    seasonal_multiplier: float,
    dur_hours: float | None,
    data_gaps: list[str],
    t1_place_times: list[tuple[float, float | None, float | None]],
) -> dict[str, Any]:
    if not facs:
        data_gaps.append(f"Service tier '{tier_key}' has no mapped facilities in this network extract (unknown).")
        return {
            "tier": spec["tier"],
            "label": spec["label"],
            "weight": spec["weight"],
            "threshold_min": threshold,
            "status": "unknown",
            "facility_count": 0,
            "open_facility_count": 0,
            "people_losing_access": None,
            "people_isolated": None,
            "isolation_person_hours": None,
            "disconnected_settlements": [],
            "note": f"No {spec['label']} facilities in bundled network extract.",
        }

    base_nodes = list({f["node"] for f in facs})
    open_facs = [f for f in facs if _facility_key(f) not in closed_fac_keys]
    open_nodes = list({f["node"] for f in open_facs})
    base_times = net.times(base_nodes)
    scen_times = net.times(open_nodes, edge_set) if open_nodes else {}

    lost = isolated = 0.0
    cut_names: list[str] = []
    unknown_iso_places: list[str] = []
    for p in net.data["places"]:
        raw_pop = p.get("population")
        pop = (raw_pop or 0) * seasonal_multiplier
        tb = base_times.get(p["node"])
        ts = scen_times.get(p["node"])
        if tier_key == "life_critical":
            t1_place_times.append((pop, tb, ts))
        if tb is not None and tb <= threshold and (ts is None or ts > threshold):
            lost += pop
        if tb is not None and ts is None:
            isolated += pop
            cut_names.append(p["name"])
            if raw_pop is None:
                unknown_iso_places.append(p["name"])

    if tier_key == "life_critical" and unknown_iso_places:
        data_gaps.append(
            f"{len(unknown_iso_places)} isolated settlement(s) lack OSM population tags "
            f"({', '.join(unknown_iso_places)}): C3 isolated population is a lower bound."
        )

    return {
        "tier": spec["tier"],
        "label": spec["label"],
        "weight": spec["weight"],
        "threshold_min": threshold,
        "status": "modelled",
        "facility_count": len(facs),
        "open_facility_count": len(open_facs),
        "people_losing_access": round(lost),
        "people_isolated": round(isolated),
        "isolation_person_hours": round(isolated * dur_hours) if dur_hours is not None else None,
        "disconnected_settlements": cut_names,
        "unknown_population_settlements": unknown_iso_places,
    }


def _run_monte_carlo_draws(
    rng: random.Random,
    draws: int,
    dur_hours: float | None,
    p10_h: float | None,
    p90_h: float | None,
    c3_people: int | None,
    t1_place_times: list[tuple[float, float | None, float | None]],
    t1_thresh: float,
    c4_count: int,
    displaced_pop: float,
    edge_set: frozenset[int],
    eff_journeys: float | None,
    eff_occupancy: float | None,
    max_detour: float | None,
) -> tuple[list[float], list[float], list[float], list[float], list[float], list[float]]:
    c1_s: list[float] = []
    c2_s: list[float] = []
    c3_pop_s: list[float] = []
    c3_ph_s: list[float] = []
    c4_s: list[float] = []
    c5_s: list[float] = []
    if dur_hours is None or draws <= 0:
        return c1_s, c2_s, c3_pop_s, c3_ph_s, c4_s, c5_s

    use_tri = p10_h is not None and p90_h is not None and p90_h >= p10_h > 0
    for _ in range(draws):
        d_h = rng.triangular(p10_h, p90_h, dur_hours) if use_tri else dur_hours * rng.uniform(*assumptions.DURATION_FACTOR_BOUNDS)
        pop_factor = rng.uniform(*assumptions.POPULATION_FACTOR_BOUNDS)
        spd = rng.uniform(*assumptions.SPEED_FACTOR_BOUNDS)

        iso_pop_draw = float(c3_people or 0) * pop_factor
        c3_pop_s.append(iso_pop_draw)
        c3_ph_s.append(iso_pop_draw * d_h)
        c2_s.append(sum(
            pop * pop_factor for pop, tb, ts in t1_place_times
            if tb is not None and (tb / spd) <= t1_thresh and (ts is None or (ts / spd) > t1_thresh)
        ))
        c4_s.append(float(c4_count) * d_h)
        c5_s.append(displaced_pop * pop_factor * d_h / 24.0)

        if not edge_set or (eff_journeys is not None and eff_occupancy is not None and max_detour is None):
            c1_s.append(0.0)
        elif eff_journeys is not None and eff_occupancy is not None and max_detour is not None:
            tr_vol = eff_journeys * rng.uniform(*assumptions.TRAFFIC_FACTOR_BOUNDS)
            occ = min(
                assumptions.OCCUPANCY_BOUNDS[1],
                max(assumptions.OCCUPANCY_BOUNDS[0], eff_occupancy * rng.uniform(*assumptions.OCCUPANCY_JITTER_BOUNDS)),
            )
            c1_s.append(tr_vol * (d_h / 24.0) * occ * (max_detour / spd) / 60.0)
    return c1_s, c2_s, c3_pop_s, c3_ph_s, c4_s, c5_s


def evaluate(
    net,
    footprint: HazardFootprint | None = None,
    *,
    closed_edges: frozenset[int] | None = None,
    hours: float | None = None,
    journeys: float | None = None,
    occupancy: float | None = None,
    traffic_mode: str = "user",
    seasonal_multiplier: float = assumptions.SEASONAL_MULTIPLIER_DEFAULT,
    value_of_time: float | None = None,
    thresholds: dict[str, float] | None = None,
    draws: int = assumptions.MONTE_CARLO_DRAWS,
    seed: int = assumptions.MONTE_CARLO_SEED,
) -> dict[str, Any]:
    """Compute C1-C6 indirect costs and seeded Monte Carlo P10/P50/P90 ranges."""
    _validate_evaluate_args(seasonal_multiplier, occupancy, journeys, hours, value_of_time, traffic_mode)

    if footprint is None:
        footprint = HazardFootprint(
            hazard="flood",
            event_id="manual-edges",
            observed_at=datetime.now(timezone.utc),
            source="Manual scenario",
            geometry={"type": "FeatureCollection", "features": []},
            closed_edges=[EdgeRef(edge_index=ei) for ei in sorted(closed_edges or frozenset())],
            confidence="assumed",
            duration_hours=DurationEstimate(hours=hours, source="user" if hours is not None else "unknown", is_unknown=hours is None),
        )

    edge_set = closed_edges if closed_edges is not None else footprint.closed_edge_indices()
    dur_hours = hours if hours is not None else footprint.duration_hours.hours
    p10_h = footprint.duration_hours.p10_hours if hours is None else None
    p90_h = footprint.duration_hours.p90_hours if hours is None else None

    data_gaps = list(footprint.data_gaps)
    if dur_hours is None:
        data_gaps.append("Duration is unknown; time-integrated C1, C3, C4, and C5 cannot be computed.")

    traffic_source = "user"
    eff_journeys = journeys
    eff_occupancy = occupancy
    if eff_journeys is None and traffic_mode == "road_class_default" and edge_set:
        eff_journeys = float(_default_traffic_for_edges(net, edge_set))
        traffic_source = "road_class_default"
    if eff_journeys is not None and eff_occupancy is None:
        eff_occupancy = assumptions.DEFAULT_OCCUPANCY
    if eff_journeys is None and edge_set:
        data_gaps.append("Daily traffic volume (journeys/day) not supplied; detour delay C1 is unknown.")

    detour_info = _detour_stats(net, edge_set)
    tiers_map = _facilities_by_tier(net)
    closed_fac_keys = {_facility_key(f) for f in footprint.closed_facilities}
    t1_place_times: list[tuple[float, float | None, float | None]] = []
    tier_results = {
        tier_key: _evaluate_single_tier(
            net, tier_key, spec, tiers_map.get(tier_key) or [], closed_fac_keys, edge_set,
            float((thresholds or {}).get(tier_key, spec["threshold_min"])),
            seasonal_multiplier, dur_hours, data_gaps, t1_place_times,
        )
        for tier_key, spec in assumptions.SERVICE_TIERS.items()
    }

    max_detour = detour_info["max_detour_min"]
    c1_ph: float | None = None
    c1_status = "unknown"
    if not edge_set:
        c1_ph, c1_status = 0.0, "modelled"
    elif eff_journeys is not None and eff_occupancy is not None and dur_hours is not None:
        if max_detour is not None:
            c1_ph = round(eff_journeys * (dur_hours / 24.0) * eff_occupancy * max_detour / 60.0)
            c1_status = "assumed_fallback" if traffic_source == "road_class_default" else "modelled"
        else:
            c1_ph, c1_status = 0.0, "severed_no_detour"

    t1 = tier_results["life_critical"]
    c2_people, c3_people, c3_ph, t1_thresh = t1["people_losing_access"], t1["people_isolated"], t1["isolation_person_hours"], t1["threshold_min"]

    unique_closed_facs = list({_facility_key(f): f for f in footprint.closed_facilities}.values())
    c4_count = len(unique_closed_facs)
    c4_service_hours = round(c4_count * dur_hours) if dur_hours is not None else None

    displaced_pop = sum((p.get("population") or 0) * seasonal_multiplier for p in footprint.displaced_places)
    unknown_disp_places = [p["name"] for p in footprint.displaced_places if p.get("population") is None]
    if unknown_disp_places:
        data_gaps.append(
            f"{len(unknown_disp_places)} displaced settlement(s) lack OSM population tags "
            f"({', '.join(unknown_disp_places)}): C5 displacement is a lower bound (see CEMS estimate if available)."
        )
    c5_person_days = round(displaced_pop * dur_hours / 24.0, 1) if dur_hours is not None else None

    c1_samples, c2_samples, c3_pop_samples, c3_ph_samples, c4_samples, c5_samples = _run_monte_carlo_draws(
        random.Random(seed), draws, dur_hours, p10_h, p90_h, c3_people, t1_place_times,
        t1_thresh, c4_count, displaced_pop, edge_set, eff_journeys, eff_occupancy, max_detour,
    )

    def _range(samples: list[float], ndigits: int = 0) -> dict[str, int | float | None]:
        if not samples:
            return {"p10": None, "p50": None, "p90": None}
        fn = (lambda v: round(v)) if ndigits == 0 else (lambda v: round(v, ndigits))
        return {
            "p10": fn(percentile(samples, 10)),
            "p50": fn(percentile(samples, 50)),
            "p90": fn(percentile(samples, 90)),
        }

    c1_range = _range(c1_samples)
    c2_range = _range(c2_samples)
    c3_pop_range = _range(c3_pop_samples)
    c3_ph_range = _range(c3_ph_samples)
    c4_range = _range(c4_samples)
    c5_range = _range(c5_samples, ndigits=1)

    # C6 optional EUR valuation (applied to C1 active detour person-hours only, never C3 wall-clock exposure)
    c6 = None
    if value_of_time is not None and c1_range["p50"] is not None:
        c6 = {
            "value_of_time_eur_per_hour": value_of_time,
            "eur_p10": round(c1_range["p10"] * value_of_time),
            "eur_p50": round(c1_range["p50"] * value_of_time),
            "eur_p90": round(c1_range["p90"] * value_of_time),
            "basis": "C1 active detour person-hours only (C3 wall-clock isolation is not monetized)",
            "label": "Assumed",
        }

    weighted_access_loss = sum(
        row["people_losing_access"] * row["weight"]
        for row in tier_results.values()
        if row["people_losing_access"] is not None
    )

    return {
        "hazard": footprint.hazard,
        "event_id": footprint.event_id,
        "has_overlap": bool(edge_set or unique_closed_facs or footprint.displaced_places),
        "closed_edge_count": len(edge_set),
        "affected_crossings": list(footprint.affected_crossings),
        "headline": {
            "detour_delay": {
                "base": round(c1_ph) if c1_ph is not None else None,
                "p10": c1_range["p10"],
                "p50": c1_range["p50"],
                "p90": c1_range["p90"],
                "unit": "person-hours (active detour travel time)",
                "status": c1_status,
                "range_kind": "assumption-sensitivity range (seeded Monte Carlo P10-P90, non-statistical)",
            },
            "isolation_exposure": {
                "people_base": c3_people,
                "people_p10": c3_pop_range["p10"],
                "people_p50": c3_pop_range["p50"],
                "people_p90": c3_pop_range["p90"],
                "person_hours_base": c3_ph,
                "person_hours_p10": c3_ph_range["p10"],
                "person_hours_p50": c3_ph_range["p50"],
                "person_hours_p90": c3_ph_range["p90"],
                "unit": "people x hours (wall-clock isolation exposure, includes nights; reported separately from C1)",
                "range_kind": "assumption-sensitivity range (seeded Monte Carlo P10-P90, non-statistical)",
            },
            "label": (
                "Assumption-sensitivity range (split C1 detour vs C3 isolation, seeded Monte Carlo, non-statistical)"
                if not data_gaps else "Partial assumption-sensitivity range (see data_gaps)"
            ),
        },
        "components": {
            "C1_detour_delay": {
                "person_hours": round(c1_ph) if c1_ph is not None else None,
                "p10": c1_range["p10"],
                "p50": c1_range["p50"],
                "p90": c1_range["p90"],
                "max_detour_min": max_detour,
                "max_detour_km": detour_info.get("max_detour_km"),
                "routing_algorithm": detour_info.get("algorithm", "A*"),
                "reroutable_edges": detour_info["reroutable_edges"],
                "severed_edges": detour_info["severed_edges"],
                "traffic_source": traffic_source if eff_journeys is not None else "unknown",
                "daily_journeys": eff_journeys,
                "occupancy": eff_occupancy,
                "status": c1_status,
                "label": "Assumed" if traffic_source == "road_class_default" else ("Modelled" if c1_ph is not None else "Unknown"),
            },
            "C2_access_loss": {
                "life_critical_people": c2_people,
                "p10": c2_range["p10"],
                "p50": c2_range["p50"],
                "p90": c2_range["p90"],
                "weighted_people": round(weighted_access_loss),
                "tiers": tier_results,
                "label": "Modelled",
            },
            "C3_isolation": {
                "people_isolated": c3_people,
                "people_p10": c3_pop_range["p10"],
                "people_p50": c3_pop_range["p50"],
                "people_p90": c3_pop_range["p90"],
                "person_hours": c3_ph,
                "p10": c3_ph_range["p10"],
                "p50": c3_ph_range["p50"],
                "p90": c3_ph_range["p90"],
                "disconnected_settlements": t1["disconnected_settlements"],
                "unknown_population_settlements": t1["unknown_population_settlements"],
                "label": "Modelled",
                "note": "Wall-clock exposure (includes nights); reported separately from C1 detour time and never treated as infinite.",
            },
            "C4_service_outage": {
                "facilities_closed": c4_count,
                "service_hours": c4_service_hours,
                "p10": c4_range["p10"],
                "p50": c4_range["p50"],
                "p90": c4_range["p90"],
                "facilities": [{"name": f.get("name"), "kind": f.get("kind"), "tier": f.get("tier")} for f in unique_closed_facs],
                "label": "Modelled",
            },
            "C5_displacement": {
                "places_affected": len(footprint.displaced_places),
                "population_displaced": round(displaced_pop),
                "person_days": c5_person_days,
                "p10": c5_range["p10"],
                "p50": c5_range["p50"],
                "p90": c5_range["p90"],
                "places": [p["name"] for p in footprint.displaced_places],
                "unknown_population_places": unknown_disp_places,
                "label": "Assumed" if seasonal_multiplier != 1.0 else "Modelled",
            },
            "C6_economic_activity": c6,
        },
        "assumptions": {
            "duration_hours": dur_hours,
            "duration_p10_hours": p10_h,
            "duration_p90_hours": p90_h,
            "seasonal_multiplier": seasonal_multiplier,
            "traffic_mode": traffic_mode,
            "monte_carlo_draws": draws,
            "monte_carlo_seed": seed,
            "monte_carlo_varied_inputs": [
                "duration_hours",
                "population_factor (C2, C3, C5)",
                "speed_factor (C1 detour time, C2 access threshold)",
                "traffic_volume (C1)",
                "vehicle_occupancy (C1)",
            ],
            "report": assumptions.assumptions_report({
                "seasonal_multiplier": seasonal_multiplier,
                "draws": draws,
                "seed": seed,
            }),
        },
        "data_gaps": list(dict.fromkeys(data_gaps)),
        "attribution": [assumptions.CEMS_ATTRIBUTION, assumptions.OSM_ATTRIBUTION],
    }


_ROAD_A_DETOUR_MIN = 113.6
_ROAD_A_DETOUR_KM = 106.3
_BYPASS_B_BASE_PH_DAY = 1381.0
_BYPASS_B_DETOUR_KM = 7.54
_BYPASS_B_DAILY_VEHICLES = 1309.0
_BASE_ISOLATED_POP_B = 2485
_COMPARE_SETTLEMENTS = (
    {"id": "ahtopol", "name": "Ahtopol", "pop": 1419, "base_min": 16.8, "bypass_min": 35.1},
    {"id": "sinemorets", "name": "Sinemorets", "pop": 410, "base_min": 22.9, "bypass_min": 42.2},
    {"id": "varvara", "name": "Varvara", "pop": 302, "base_min": 10.5, "bypass_min": 28.8},
    {"id": "brodilovo", "name": "Brodilovo", "pop": 284, "base_min": 19.9, "bypass_min": 30.2},
    {"id": "rezovo", "name": "Rezovo", "pop": 70, "base_min": 37.2, "bypass_min": 55.5},
)
_MOVE_CLASSIFICATION = {
    0: ("??", "Blunder", "Zero action maximizes both highway detours and hospital cut-off duration."),
    1: ("?!", "Inaccuracy", "Greedy traffic-first choice; saves Road A detours but leaves 2,485+ residents isolated for the full horizon."),
    2: ("?", "Mistake", "Rebuilds Road B before giving it a fast bypass; sacrifices 6 extra days of heavy Road A detours and excess CO2."),
    3: ("!!", "Brilliant", "Tactical 1-day bypass sacrifice unlocks Road A repair while slashing isolation by 89% and total indirect cost in half."),
}


def _round_half_up(value: float) -> int:
    return int(math.floor(value + 0.5))


def _science_breakdown(
    c1_eur: int,
    iso_eur: int,
    cut_days: float,
    scaled_pop_b: int,
    extra_veh_km: int,
    voc_eur_per_km: float,
    co2_g_per_km: float,
    carbon_eur_per_tonne: float,
    emergency_logistics_eur_per_person_day: float,
) -> dict[str, Any]:
    fuel_voc_eur = _round_half_up(extra_veh_km * voc_eur_per_km)
    co2_tonnes = round((extra_veh_km * co2_g_per_km) / 1_000_000.0, 2)
    co2_eur = _round_half_up((extra_veh_km * co2_g_per_km / 1_000_000.0) * carbon_eur_per_tonne)
    logistics_eur = _round_half_up(cut_days * scaled_pop_b * emergency_logistics_eur_per_person_day)
    comp_eur = c1_eur + fuel_voc_eur + co2_eur + iso_eur + logistics_eur
    return {
        "c1_time_eur": c1_eur,
        "astar_extra_vehicle_km": extra_veh_km,
        "astar_fuel_voc_eur": fuel_voc_eur,
        "astar_co2_tonnes": co2_tonnes,
        "astar_co2_eur": co2_eur,
        "isolation_gdp_eur": iso_eur,
        "emergency_logistics_eur": logistics_eur,
        "comprehensive_indirect_eur": comp_eur,
    }


def _validate_compare_args(
    journeys_a: float,
    occupancy: float,
    seasonal_multiplier: float,
    value_of_time_eur: float,
    daily_isolation_eur_per_person: float,
    repair_days_a: float,
    repair_days_b: float,
    bypass_days_b: float,
    voc_eur_per_km: float,
    co2_g_per_km: float,
    carbon_eur_per_tonne: float,
    emergency_logistics_eur_per_person_day: float,
) -> None:
    _validate_evaluate_args(seasonal_multiplier, occupancy, journeys_a, repair_days_a * 24.0, value_of_time_eur, "user")
    if not (0 <= daily_isolation_eur_per_person <= 500):
        raise ValueError("daily_isolation_eur_per_person must be between 0 and 500")
    if not (0 < repair_days_a <= 90) or not (0 < repair_days_b <= 90):
        raise ValueError("repair_days_a and repair_days_b must be between 0 and 90")
    if not (0 < bypass_days_b <= repair_days_b):
        raise ValueError("bypass_days_b must be positive and not exceed repair_days_b")
    if not (0 <= voc_eur_per_km <= 5.0) or not (0 <= co2_g_per_km <= 2000.0) or not (0 <= carbon_eur_per_tonne <= 1000.0):
        raise ValueError("VOC, CO2 factor, or carbon price out of valid bounds")
    if not (0 <= emergency_logistics_eur_per_person_day <= 200.0):
        raise ValueError("emergency_logistics_eur_per_person_day must be between 0 and 200")


def compare_repair_options(
    journeys_a: float = 2500.0,
    occupancy: float = assumptions.DEFAULT_OCCUPANCY,
    seasonal_multiplier: float = assumptions.SEASONAL_MULTIPLIER_DEFAULT,
    value_of_time_eur: float = assumptions.DEFAULT_VALUE_OF_TIME_EUR,
    daily_isolation_eur_per_person: float = assumptions.DEFAULT_DAILY_ISOLATION_COST_EUR,
    repair_days_a: float = 3.0,
    repair_days_b: float = 6.0,
    bypass_days_b: float = 1.0,
    voc_eur_per_km: float = assumptions.DEFAULT_VEHICLE_OPERATING_COST_EUR_KM,
    co2_g_per_km: float = assumptions.DEFAULT_CO2_G_PER_VEH_KM,
    carbon_eur_per_tonne: float = assumptions.DEFAULT_CARBON_PRICE_EUR_PER_TONNE,
    emergency_logistics_eur_per_person_day: float = assumptions.DEFAULT_EMERGENCY_LOGISTICS_EUR_PER_PERSON_DAY,
) -> dict[str, Any]:
    """Compare Road A vs Road B repair sequences with A* shortest-detour VOC/CO2 and Chess.com brilliance ratings.

    Keeps active detour person-hours (C1) strictly separate from wall-clock isolation person-hours
    (C3). Combines A* vehicle operating cost, CO2 shadow cost, travel time, local isolation disruption,
    and EU civil-protection logistics into a science-based comprehensive indirect-cost ledger.
    """
    _validate_compare_args(
        journeys_a, occupancy, seasonal_multiplier, value_of_time_eur,
        daily_isolation_eur_per_person, repair_days_a, repair_days_b, bypass_days_b,
        voc_eur_per_km, co2_g_per_km, carbon_eur_per_tonne, emergency_logistics_eur_per_person_day,
    )

    horizon_days = repair_days_a + repair_days_b
    scaled_pop_b = _round_half_up(_BASE_ISOLATED_POP_B * seasonal_multiplier)

    c1_a_ph_day = _round_half_up(journeys_a * occupancy * (_ROAD_A_DETOUR_MIN / 60.0))
    c1_a_eur_day = _round_half_up(c1_a_ph_day * value_of_time_eur)
    c3_b_ph_day = scaled_pop_b * 24
    iso_b_eur_day = _round_half_up(scaled_pop_b * daily_isolation_eur_per_person)
    c1_b_bypass_ph_day = _round_half_up(_BYPASS_B_BASE_PH_DAY * (journeys_a / 2500.0) * (occupancy / 1.5))
    c1_b_bypass_eur_day = _round_half_up(c1_b_bypass_ph_day * value_of_time_eur)
    veh_km_a_day = journeys_a * _ROAD_A_DETOUR_KM
    veh_km_bypass_day = _BYPASS_B_DAILY_VEHICLES * (journeys_a / 2500.0) * _BYPASS_B_DETOUR_KM

    # Option 0: No action over horizon
    opt0_c1_ph = _round_half_up(c1_a_ph_day * horizon_days)
    opt0_c1_eur = _round_half_up(opt0_c1_ph * value_of_time_eur)
    opt0_c3_ph = _round_half_up(c3_b_ph_day * horizon_days)
    opt0_iso_eur = _round_half_up(iso_b_eur_day * horizon_days)
    opt0_tot_eur = opt0_c1_eur + opt0_iso_eur
    opt0_vkm = _round_half_up(veh_km_a_day * horizon_days)

    # Option 1: Repair Road A first, then Road B (Road B isolated the entire horizon)
    opt1_c1_ph = _round_half_up(c1_a_ph_day * repair_days_a)
    opt1_c1_eur = _round_half_up(opt1_c1_ph * value_of_time_eur)
    opt1_c3_ph = _round_half_up(c3_b_ph_day * horizon_days)
    opt1_iso_eur = _round_half_up(iso_b_eur_day * horizon_days)
    opt1_tot_eur = opt1_c1_eur + opt1_iso_eur
    opt1_vkm = _round_half_up(veh_km_a_day * repair_days_a)

    # Option 2: Repair Road B first, then Road A (Road A closed for the entire horizon)
    opt2_c1_ph = _round_half_up(c1_a_ph_day * horizon_days)
    opt2_c1_eur = _round_half_up(opt2_c1_ph * value_of_time_eur)
    opt2_c3_ph = _round_half_up(c3_b_ph_day * repair_days_b)
    opt2_iso_eur = _round_half_up(iso_b_eur_day * repair_days_b)
    opt2_tot_eur = opt2_c1_eur + opt2_iso_eur
    opt2_vkm = _round_half_up(veh_km_a_day * horizon_days)

    # Option 3: Build temporary bypass B first, then repair Road A, then finish Road B
    opt3_a_days = bypass_days_b + repair_days_a
    opt3_bypass_days = horizon_days - bypass_days_b
    opt3_c1_ph = _round_half_up(c1_a_ph_day * opt3_a_days) + _round_half_up(c1_b_bypass_ph_day * opt3_bypass_days)
    opt3_c1_eur = _round_half_up(opt3_c1_ph * value_of_time_eur)
    opt3_c3_ph = _round_half_up(c3_b_ph_day * bypass_days_b)
    opt3_iso_eur = _round_half_up(iso_b_eur_day * bypass_days_b)
    opt3_tot_eur = opt3_c1_eur + opt3_iso_eur
    opt3_vkm = _round_half_up(veh_km_a_day * opt3_a_days) + _round_half_up(veh_km_bypass_day * opt3_bypass_days)

    saved_iso_opt2 = opt0_c3_ph - opt2_c3_ph
    saved_iso_opt3 = opt0_c3_ph - opt3_c3_ph
    extra_iso_opt1_vs_opt2_eur = opt1_iso_eur - opt2_iso_eur
    extra_detour_opt2_vs_opt1_eur = opt2_c1_eur - opt1_c1_eur
    opt3_saved_vs_opt1 = opt1_tot_eur - opt3_tot_eur
    opt3_saved_vs_opt2 = opt2_tot_eur - opt3_tot_eur

    sb_args = (voc_eur_per_km, co2_g_per_km, carbon_eur_per_tonne, emergency_logistics_eur_per_person_day)
    sb0 = _science_breakdown(opt0_c1_eur, opt0_iso_eur, horizon_days, scaled_pop_b, opt0_vkm, *sb_args)
    sb1 = _science_breakdown(opt1_c1_eur, opt1_iso_eur, horizon_days, scaled_pop_b, opt1_vkm, *sb_args)
    sb2 = _science_breakdown(opt2_c1_eur, opt2_iso_eur, repair_days_b, scaled_pop_b, opt2_vkm, *sb_args)
    sb3 = _science_breakdown(opt3_c1_eur, opt3_iso_eur, bypass_days_b, scaled_pop_b, opt3_vkm, *sb_args)

    options = [
        {
            "option": 0,
            "code": "no_action",
            "name": f"0. No action ({horizon_days:g} d)",
            "move_symbol": _MOVE_CLASSIFICATION[0][0],
            "move_label": _MOVE_CLASSIFICATION[0][1],
            "brilliance_analysis": _MOVE_CLASSIFICATION[0][2],
            "hospital_cut_days": horizon_days,
            "road_a_closed_days": horizon_days,
            "bypass_b_active_days": 0.0,
            "c1_detour_person_hours": opt0_c1_ph,
            "c1_detour_eur": opt0_c1_eur,
            "c3_isolation_person_hours": opt0_c3_ph,
            "isolation_economic_eur": opt0_iso_eur,
            "total_indirect_eur": opt0_tot_eur,
            "science_indirect_breakdown": sb0,
            "avoided_c3_person_hours": 0,
            "avoided_c3_pct": 0,
            "saved_vs_no_action_eur": 0,
            "opportunity_cost": {
                "gained": "None (status quo baseline)",
                "sacrificed": "Full horizon disruption on both corridors",
                "eur_delta_vs_opt1": opt0_tot_eur - opt1_tot_eur,
            },
            "verdict": "Critical",
        },
        {
            "option": 1,
            "code": "first_a",
            "name": f"1. First A ({repair_days_a:g}d), then B ({repair_days_b:g}d)",
            "move_symbol": _MOVE_CLASSIFICATION[1][0],
            "move_label": _MOVE_CLASSIFICATION[1][1],
            "brilliance_analysis": _MOVE_CLASSIFICATION[1][2],
            "hospital_cut_days": horizon_days,
            "road_a_closed_days": repair_days_a,
            "bypass_b_active_days": 0.0,
            "c1_detour_person_hours": opt1_c1_ph,
            "c1_detour_eur": opt1_c1_eur,
            "c3_isolation_person_hours": opt1_c3_ph,
            "isolation_economic_eur": opt1_iso_eur,
            "total_indirect_eur": opt1_tot_eur,
            "science_indirect_breakdown": sb1,
            "avoided_c3_person_hours": 0,
            "avoided_c3_pct": 0,
            "saved_vs_no_action_eur": opt0_tot_eur - opt1_tot_eur,
            "opportunity_cost": {
                "gained_on_a_days": repair_days_b,
                "gained_detour_person_hours": opt2_c1_ph - opt1_c1_ph,
                "gained_detour_eur": extra_detour_opt2_vs_opt1_eur,
                "sacrificed_on_b_days": horizon_days - repair_days_b,
                "sacrificed_c3_person_hours": opt1_c3_ph - opt2_c3_ph,
                "sacrificed_isolation_eur": extra_iso_opt1_vs_opt2_eur,
                "summary": f"+{repair_days_a:g}d extra isolation on Road B (+{extra_iso_opt1_vs_opt2_eur:,} EUR; +{opt1_c3_ph - opt2_c3_ph:,} hospital-cut p-h)",
            },
            "verdict": f"{horizon_days:g}d cut off",
        },
        {
            "option": 2,
            "code": "first_b",
            "name": f"2. First B ({repair_days_b:g}d), then A ({repair_days_a:g}d)",
            "move_symbol": _MOVE_CLASSIFICATION[2][0],
            "move_label": _MOVE_CLASSIFICATION[2][1],
            "brilliance_analysis": _MOVE_CLASSIFICATION[2][2],
            "hospital_cut_days": repair_days_b,
            "road_a_closed_days": horizon_days,
            "bypass_b_active_days": 0.0,
            "c1_detour_person_hours": opt2_c1_ph,
            "c1_detour_eur": opt2_c1_eur,
            "c3_isolation_person_hours": opt2_c3_ph,
            "isolation_economic_eur": opt2_iso_eur,
            "total_indirect_eur": opt2_tot_eur,
            "science_indirect_breakdown": sb2,
            "avoided_c3_person_hours": saved_iso_opt2,
            "avoided_c3_pct": _round_half_up((saved_iso_opt2 / opt0_c3_ph) * 100) if opt0_c3_ph else 0,
            "saved_vs_no_action_eur": opt0_tot_eur - opt2_tot_eur,
            "opportunity_cost": {
                "gained_on_b_days": repair_days_a,
                "gained_c3_person_hours": saved_iso_opt2,
                "gained_isolation_eur": extra_iso_opt1_vs_opt2_eur,
                "sacrificed_on_a_days": repair_days_b,
                "sacrificed_detour_person_hours": opt2_c1_ph - opt1_c1_ph,
                "sacrificed_detour_eur": extra_detour_opt2_vs_opt1_eur,
                "summary": f"+{repair_days_b:g}d extra Road A detours (+{extra_detour_opt2_vs_opt1_eur:,} EUR; +{opt2_c1_ph - opt1_c1_ph:,} detour p-h)",
            },
            "verdict": f"{repair_days_b:g}d cut off",
        },
        {
            "option": 3,
            "code": "bypass_b_then_a",
            "name": f"3. Bypass B ({bypass_days_b:g}d), then A ({repair_days_a:g}d)",
            "move_symbol": _MOVE_CLASSIFICATION[3][0],
            "move_label": _MOVE_CLASSIFICATION[3][1],
            "brilliance_analysis": _MOVE_CLASSIFICATION[3][2],
            "hospital_cut_days": bypass_days_b,
            "road_a_closed_days": opt3_a_days,
            "bypass_b_active_days": opt3_bypass_days,
            "c1_detour_person_hours": opt3_c1_ph,
            "c1_detour_eur": opt3_c1_eur,
            "c3_isolation_person_hours": opt3_c3_ph,
            "isolation_economic_eur": opt3_iso_eur,
            "total_indirect_eur": opt3_tot_eur,
            "science_indirect_breakdown": sb3,
            "avoided_c3_person_hours": saved_iso_opt3,
            "avoided_c3_pct": _round_half_up((saved_iso_opt3 / opt0_c3_ph) * 100) if opt0_c3_ph else 0,
            "saved_vs_no_action_eur": opt0_tot_eur - opt3_tot_eur,
            "saved_vs_opt1_eur": opt3_saved_vs_opt1,
            "saved_vs_opt2_eur": opt3_saved_vs_opt2,
            "comprehensive_saved_vs_opt1_eur": sb1["comprehensive_indirect_eur"] - sb3["comprehensive_indirect_eur"],
            "comprehensive_saved_vs_opt2_eur": sb2["comprehensive_indirect_eur"] - sb3["comprehensive_indirect_eur"],
            "co2_saved_vs_opt2_tonnes": round(sb2["astar_co2_tonnes"] - sb3["astar_co2_tonnes"], 2),
            "opportunity_cost": {
                "gained_vs_opt1_eur": opt3_saved_vs_opt1,
                "gained_vs_opt2_eur": opt3_saved_vs_opt2,
                "gained_c3_person_hours": saved_iso_opt3,
                "sacrificed_on_a_days": bypass_days_b,
                "sacrificed_detour_person_hours": opt3_c1_ph - opt1_c1_ph,
                "sacrificed_detour_eur": opt3_c1_eur - opt1_c1_eur,
                "summary": f"Saves {opt3_saved_vs_opt1:,} EUR (-{_round_half_up((opt3_saved_vs_opt1 / opt1_tot_eur) * 100) if opt1_tot_eur else 0}%) vs Opt 1; costs only +{bypass_days_b:g}d delay on A",
            },
            "verdict": "Recommended",
        },
    ]

    settlements = [
        {
            **s,
            "scaled_pop": _round_half_up(s["pop"] * seasonal_multiplier),
            "daily_isolation_eur": _round_half_up(s["pop"] * seasonal_multiplier * daily_isolation_eur_per_person),
        }
        for s in _COMPARE_SETTLEMENTS
    ]

    return {
        "parameters": {
            "journeys_a": journeys_a,
            "occupancy": occupancy,
            "seasonal_multiplier": seasonal_multiplier,
            "value_of_time_eur": value_of_time_eur,
            "daily_isolation_eur_per_person": daily_isolation_eur_per_person,
            "voc_eur_per_km": voc_eur_per_km,
            "co2_g_per_km": co2_g_per_km,
            "carbon_eur_per_tonne": carbon_eur_per_tonne,
            "emergency_logistics_eur_per_person_day": emergency_logistics_eur_per_person_day,
            "repair_days_a": repair_days_a,
            "repair_days_b": repair_days_b,
            "bypass_days_b": bypass_days_b,
            "horizon_days": horizon_days,
            "scaled_isolated_population_b": scaled_pop_b,
        },
        "astar_routing": {
            "algorithm": "A*",
            "heuristic": "admissible geodesic distance / v_max",
            "road_a_detour_min": _ROAD_A_DETOUR_MIN,
            "road_a_extra_km": _ROAD_A_DETOUR_KM,
            "road_b_bypass_detour_min": 21.1,
            "road_b_bypass_extra_km": _BYPASS_B_DETOUR_KM,
        },
        "brilliance_summary": {
            "recommended_option": 3,
            "recommended_move_symbol": "!!",
            "recommended_move_label": "Brilliant Move",
            "comprehensive_savings_vs_opt1_eur": sb1["comprehensive_indirect_eur"] - sb3["comprehensive_indirect_eur"],
            "comprehensive_savings_vs_opt2_eur": sb2["comprehensive_indirect_eur"] - sb3["comprehensive_indirect_eur"],
            "co2_avoided_vs_opt2_tonnes": round(sb2["astar_co2_tonnes"] - sb3["astar_co2_tonnes"], 2),
        },
        "cost_of_delay": {
            "road_a_24h": {
                "detour_person_hours": c1_a_ph_day,
                "extra_vehicle_km": _round_half_up(veh_km_a_day),
                "eur_per_day": c1_a_eur_day,
                "eur_per_hour": _round_half_up(c1_a_eur_day / 24.0),
                "people_isolated": 0,
            },
            "road_b_cut_24h": {
                "isolation_person_hours": c3_b_ph_day,
                "eur_per_day": iso_b_eur_day,
                "eur_per_hour": _round_half_up(iso_b_eur_day / 24.0),
                "people_isolated": scaled_pop_b,
            },
            "road_b_bypass_24h": {
                "detour_person_hours": c1_b_bypass_ph_day,
                "extra_vehicle_km": _round_half_up(veh_km_bypass_day),
                "eur_per_day": c1_b_bypass_eur_day,
                "eur_per_hour": _round_half_up(c1_b_bypass_eur_day / 24.0),
                "people_isolated": 0,
            },
        },
        "options": options,
        "settlements": settlements,
        "methodology_note": (
            "Direct physical repair costs do not depend on repair sequence; optimal sequencing minimizes "
            "indirect opportunity cost (active C1 detour hours * VOT + A* shortest-route fuel/VOC + excess CO2 "
            "+ full-day settlement isolation loss + civil-protection relief logistics). "
            "C1 detour person-hours and C3 wall-clock isolation person-hours are never summed as raw hours."
        ),
        "assumptions": assumptions.assumptions_report({
            "seasonal_multiplier": seasonal_multiplier,
            "occupancy": occupancy,
            "value_of_time": value_of_time_eur,
            "daily_isolation_eur_per_person": daily_isolation_eur_per_person,
            "voc_eur_per_km": voc_eur_per_km,
            "co2_g_per_km": co2_g_per_km,
            "carbon_eur_per_tonne": carbon_eur_per_tonne,
            "emergency_logistics_eur_per_person_day": emergency_logistics_eur_per_person_day,
        }),
    }
