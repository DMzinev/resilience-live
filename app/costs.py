"""Multi-hazard indirect-cost engine (WP2, WP3, WP4 — Technical Proposal Section 4).

Computes C1-C5 (and optional C6) from a HazardFootprint (or explicit closed edges),
with service-access tiers, seasonal demand scaling, and seeded Monte Carlo P10/P50/P90 ranges.
C1 (detour person-hours) and C3 (wall-clock isolation people x hours) are reported separately
and never summed. Missing data is always reported as unknown, never as safe or zero.
"""
from __future__ import annotations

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
    """Worst detour (minutes) across closed edges that still have an alternate path, plus edge road classes."""
    if not closed_indices:
        return {"max_detour_min": 0.0, "reroutable_edges": 0, "severed_edges": 0, "road_classes": []}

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
        "reroutable_edges": reroutable,
        "severed_edges": severed,
        "road_classes": road_classes,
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
