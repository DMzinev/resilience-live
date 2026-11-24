"""Multi-hazard indirect-cost engine (WP2, WP3, WP4 — Technical Proposal Section 4).

Computes C1-C5 (and optional C6) from a HazardFootprint (or explicit closed edges),
with service-access tiers, seasonal demand scaling, and seeded Monte Carlo P10/P50/P90 ranges.
C1 (detour person-hours) and C3 (wall-clock isolation people x hours) are reported separately
and never summed. Missing data is always reported as unknown, never as safe or zero.
"""
from __future__ import annotations

import hashlib
import json
import math
import random
import re
from datetime import datetime, timezone
from typing import Any

from . import assumptions, config, network, od_demand
from .geo import percentile
from .i18n_bg import gaps_bg
from .hazard_adapters.base import CLOSURE_CLASS, DurationEstimate, EdgeRef, HazardFootprint


def _build_run_manifest(
    *,
    kind: str,
    inputs: dict[str, Any],
    network_version: str,
    hazard_sources: list[dict[str, Any]],
    assumption_profile: str = "team_default",
    assumption_profile_version: str = "1.0",
) -> dict[str, Any]:
    """Build deterministic audit run manifest; generated_at is excluded from run_id."""
    canonical = json.dumps(
        {
            "kind": kind,
            "inputs": inputs,
            "network_version": network_version,
            "assumption_profile": assumption_profile,
            "assumption_profile_version": assumption_profile_version,
        },
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    run_id = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return {
        "run_id": run_id,
        "code_version": config.code_version(),
        "network_version": network_version,
        "assumption_profile": assumption_profile,
        "assumption_profile_version": assumption_profile_version,
        "hazard_source_ids": [h["id"] for h in hazard_sources],
        "hazard_sources": hazard_sources,
        "generated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }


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


def _road_class_crossing_traffic(net, edge_set: frozenset[int], closed_cids: list[str]) -> dict[str, float]:
    """Road-class default vehicles/day through each closed crossing, from that crossing's closed edges."""
    crossings = getattr(net, "crossings", None) or {}
    return {
        cid: float(_default_traffic_for_edges(net, frozenset(set(crossings[cid].get("edges") or ()) & edge_set)))
        for cid in closed_cids
    }


def _validate_evaluate_args(
    seasonal_multiplier: float,
    occupancy: float | None,
    journeys: float | None,
    hours: float | None,
    value_of_time: float | None,
    traffic_mode: str,
    crossing_traffic: dict[str, float] | None = None,
    net=None,
) -> None:
    assumptions.check_bound("seasonal_multiplier", seasonal_multiplier)
    assumptions.check_bound("occupancy", occupancy)
    assumptions.check_bound("journeys", journeys)
    if crossing_traffic is not None:
        if not isinstance(crossing_traffic, dict):
            raise ValueError("crossing_traffic must be a mapping of crossing_id -> veh/day")
        j_bound = assumptions.INPUT_BOUNDS["journeys"]
        for cid, val in crossing_traffic.items():
            if net is not None and cid not in (getattr(net, "crossings", None) or {}):
                raise ValueError(f"Unknown crossing id in crossing_traffic: {cid}")
            try:
                assumptions.check_bound("journeys", val, max_override=j_bound["max"])
            except ValueError as exc:
                raise ValueError(str(exc).replace("journeys", f"crossing_traffic[{cid!r}]", 1)) from exc
    assumptions.check_bound("hours", hours)
    assumptions.check_bound("value_of_time", value_of_time)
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
    settlement_impacts: list[dict[str, Any]],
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
            "unknown_population_settlements": [],
            "unknown_access_population_settlements": [],
            "sensitivity_unknown_population_settlements": [],
            "threshold_crossings": None,
            "note": f"No {spec['label']} facilities in bundled network extract.",
        }

    base_nodes = sorted({f["node"] for f in facs})
    open_facs = [f for f in facs if _facility_key(f) not in closed_fac_keys]
    open_nodes = sorted({f["node"] for f in open_facs})
    base_times = net.times(base_nodes)
    scen_times, scen_origins, scen_via = net.tree(open_nodes, edge_set)
    facility_names = {f["node"]: f.get("name") for f in open_facs}

    lost = isolated = 0.0
    cut_names: list[str] = []
    unknown_iso_places: list[str] = []
    unknown_access_places: list[str] = []
    sensitivity_unknown_places: list[str] = []
    crossings: list[dict[str, Any]] = []
    for p in net.data["places"]:
        raw_pop = p.get("population")
        pop = (raw_pop or 0) * seasonal_multiplier
        tb = base_times.get(p["node"])
        ts = scen_times.get(p["node"])
        if tier_key == "life_critical":
            t1_place_times.append((pop, tb, ts))
            loses_access = tb is not None and tb <= threshold and (ts is None or ts > threshold)
            if tb is not None and (ts is None or ts - tb >= 1.0 or loses_access):
                before = round(tb, 1)
                after = round(ts, 1) if ts is not None else None
                row = {
                    "name": p["name"],
                    "population": round(pop) if raw_pop is not None else None,
                    "status": "isolated" if ts is None else "detour",
                    "hours": round(dur_hours, 1) if dur_hours is not None else None,
                    "service_tier": tier_key,
                    "loses_access": loses_access,
                    "service_before_min": before,
                    "service_after_min": after,
                    "hospital_before_min": before,
                    "hospital_after_min": after,
                    "delta_min": round(ts - tb, 1) if ts is not None else None,
                }
                if ts is not None:
                    name = facility_names.get(scen_origins.get(p["node"]))
                    row.update(
                        service_after_name=name,
                        hospital_after_name=name,
                        route_after=net.roads(p["node"], scen_via),
                    )
                settlement_impacts.append(row)
        if tb is not None and tb <= threshold and (ts is None or ts > threshold):
            lost += pop
            if raw_pop is None:
                unknown_access_places.append(p["name"])
            crossings.append({
                "name": p["name"],
                "population": round(pop) if raw_pop is not None else None,
                "status": "isolated" if ts is None else "detour",
                "before_min": round(tb, 1),
                "after_min": round(ts, 1) if ts is not None else None,
                "delta_min": round(ts - tb, 1) if ts is not None else None,
                "after_facility": facility_names.get(scen_origins.get(p["node"])) if ts is not None else None,
            })
        if raw_pop is None and tb is not None:
            min_speed, max_speed = assumptions.SPEED_FACTOR_BOUNDS
            if threshold > 0:
                first_eligible_speed = max(min_speed, tb / threshold)
                could_lose_access = (
                    first_eligible_speed <= max_speed
                    and (ts is None or first_eligible_speed < ts / threshold)
                )
            else:
                could_lose_access = tb <= threshold and (ts is None or ts > threshold)
            if could_lose_access:
                sensitivity_unknown_places.append(p["name"])
        if tb is not None and ts is None:
            isolated += pop
            cut_names.append(p["name"])
            if raw_pop is None:
                unknown_iso_places.append(p["name"])

    if tier_key == "life_critical" and unknown_iso_places:
        data_gaps.append(
            f"{len(unknown_iso_places)} isolated settlement(s) lack OSM population tags "
            f"({', '.join(unknown_iso_places)}): C3 excludes their population."
        )
    if unknown_access_places:
        data_gaps.append(
            f"Service tier '{tier_key}' excludes population for {len(unknown_access_places)} affected "
            f"settlement(s) without population tags ({', '.join(unknown_access_places)})."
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
        "unknown_access_population_settlements": unknown_access_places,
        "sensitivity_unknown_population_settlements": sensitivity_unknown_places,
        "threshold_crossings": sorted(crossings, key=lambda r: (
            r["status"] == "isolated",
            r["delta_min"] if r["delta_min"] is not None else 0.0,
            -(r["population"] or 0),
            r["name"],
        )),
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
    c1_known: bool,
    c2_known: bool,
) -> tuple[list[float], list[float], list[float], list[float], list[float], list[float]]:
    c1_s: list[float] = []
    c2_s: list[float] = []
    c3_pop_s: list[float] = []
    c3_ph_s: list[float] = []
    c4_s: list[float] = []
    c5_s: list[float] = []
    if draws <= 0:
        return c1_s, c2_s, c3_pop_s, c3_ph_s, c4_s, c5_s

    use_tri = p10_h is not None and p90_h is not None and p90_h >= p10_h > 0
    for _ in range(draws):
        d_h = None if dur_hours is None else (
            rng.triangular(p10_h, p90_h, dur_hours) if use_tri
            else dur_hours * rng.uniform(*assumptions.DURATION_FACTOR_BOUNDS)
        )
        pop_factor = rng.uniform(*assumptions.POPULATION_FACTOR_BOUNDS)
        spd = rng.uniform(*assumptions.SPEED_FACTOR_BOUNDS)

        if c3_people is not None:
            iso_pop_draw = float(c3_people) * pop_factor
            c3_pop_s.append(iso_pop_draw)
            if d_h is not None:
                c3_ph_s.append(iso_pop_draw * d_h)
        if c2_known:
            c2_s.append(sum(
                pop * pop_factor for pop, tb, ts in t1_place_times
                if tb is not None and (tb / spd) <= t1_thresh and (ts is None or (ts / spd) > t1_thresh)
            ))
        if d_h is not None:
            c4_s.append(float(c4_count) * d_h)
            c5_s.append(displaced_pop * pop_factor * d_h / 24.0)

        if not c1_known or d_h is None:
            continue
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


_CLOSURE_NOTES = {
    "closure_record": (
        "A closure record or operator confirmation says these crossings are closed.",
        "Запис за затваряне или потвърждение от оператор сочи, че тези преходи са затворени.",
    ),
    "observed_hazard": (
        "Flooding, road damage, a restriction or a report was observed at these crossings; the closure itself is inferred.",
        "При тези преходи е наблюдавано наводнение, щета по пътя, ограничение или сигнал; самото затваряне е изведено.",
    ),
    "early_warning": (
        "Only an early warning or context points to these crossings; the closure is assumed, not observed.",
        "За тези преходи има само ранно предупреждение или контекст; затварянето е допускане, а не наблюдение.",
    ),
    "hazard_footprint": (
        "Closures follow from the mapped hazard extent: roads inside it are derived, roads closed only by the safety buffer are assumed.",
        "Затварянията следват от картирания обхват на бедствието: пътищата в него са изведени, а затворените само заради буферната зона са допускане.",
    ),
    "analyst_selected": (
        "The analyst chose these closures (what-if or historical reconstruction); no feed record in the input confirms them.",
        "Анализаторът е избрал тези затваряния (хипотеза или историческа реконструкция); нито един запис в данните не ги потвърждава.",
    ),
    "unspecified": (
        "The closure list carries no provenance, so it is treated as assumed.",
        "Списъкът със затваряния няма посочен източник и се третира като допускане.",
    ),
}


def _closure_evidence(net, footprint: HazardFootprint, edge_set: frozenset[int], closed_cids: list[str]) -> dict[str, Any]:
    """Classify each closed crossing as observed, derived or assumed from the footprint's closure basis."""
    cb = footprint.closure_basis or {}
    basis = cb.get("basis")
    if basis not in CLOSURE_CLASS:
        basis = "hazard_footprint" if any(r.distance_m is not None for r in footprint.closed_edges) else "unspecified"
    crossings_map = getattr(net, "crossings", None) or {}
    dists: dict[str, list[float]] = {}
    edges_inside = edges_buffer = 0
    for ref in footprint.closed_edges:
        if ref.edge_index not in edge_set:
            continue
        if ref.distance_m is not None:
            if ref.distance_m <= 0:
                edges_inside += 1
            else:
                edges_buffer += 1
        if ref.crossing_id and ref.distance_m is not None:
            dists.setdefault(ref.crossing_id, []).append(float(ref.distance_m))
    rows = []
    confirmations = {str(r.get("crossing")): r for r in cb.get("confirmations") or [] if isinstance(r, dict)}
    for cid in sorted(set(closed_cids) | {c for c in footprint.affected_crossings if c in crossings_map}):
        c = crossings_map.get(cid) or {}
        row: dict[str, Any] = {"id": cid, "name": c.get("name"), "road": c.get("road")}
        conf = confirmations.get(cid)
        added = bool(conf and conf.get("effect") == "added")
        if basis == "hazard_footprint":
            d = min(dists[cid]) if dists.get(cid) else None
            row["distance_m"] = d
            row["position"] = "outside" if added else ("unknown" if d is None else ("inside" if d <= 0 else "buffer"))
            row["class"] = "derived" if d is not None and d <= 0 else "assumed"
        else:
            row["class"] = CLOSURE_CLASS[basis]
        if conf and conf.get("status") == "closed":
            # An operator report is an observation of the closure itself, whatever the footprint said.
            row["class_without_confirmation"] = "not_closed" if added else row["class"]
            row["class"] = "observed"
            row["confirmation"] = {k: conf.get(k) for k in ("source", "owner", "observed_at")}
        rows.append(row)
    counts = {k: sum(1 for r in rows if r["class"] == k) for k in ("observed", "derived", "assumed")}
    note, note_bg = _CLOSURE_NOTES[basis]
    out: dict[str, Any] = {
        "basis": basis,
        "class": CLOSURE_CLASS[basis],
        "source": footprint.source,
        "confidence": footprint.confidence,
        "event_id": footprint.event_id,
        "crossings": rows,
        "counts": counts,
        "assumed_crossings": [r["id"] for r in rows if r["class"] == "assumed"],
        "note": note,
        "note_bg": note_bg,
    }
    if basis == "hazard_footprint":
        out.update({
            "buffer_m": footprint.buffer_m,
            "edges_inside": edges_inside,
            "edges_buffer_only": edges_buffer,
            "facilities_closed": len(footprint.closed_facilities),
            "settlements_in_footprint": len(footprint.displaced_places),
        })
    if isinstance(cb.get("incident"), dict):
        out["incident"] = cb["incident"]
    if confirmations:
        out["confirmations"] = list(confirmations.values())
        out["reopened"] = [
            {"id": r["crossing"], "name": r.get("name"), "road": r.get("road"),
             "confirmation": {k: r.get(k) for k in ("source", "owner", "observed_at")}}
            for r in confirmations.values() if r.get("effect") == "reopened"
        ]
    return out


_EVIDENCE_METRICS = (
    ("c1_person_hours", ("headline", "detour_delay", "base"),
     "C1 detour delay, person-hours", "C1 закъснение от обиколка, човекочасове"),
    ("isolated_people", ("headline", "isolation_exposure", "people_base"),
     "C3 isolated residents", "C3 изолирани жители"),
    ("isolation_person_hours", ("headline", "isolation_exposure", "person_hours_base"),
     "C3 isolation, people × hours", "C3 изолация, души × часове"),
    ("life_critical_people", ("components", "C2_access_loss", "life_critical_people"),
     "C2 residents losing life-critical access", "C2 жители без достъп до жизненоважни услуги"),
    ("facilities_closed", ("components", "C4_service_outage", "facilities_closed"),
     "C4 facilities closed", "C4 затворени обекти"),
    ("service_hours", ("components", "C4_service_outage", "service_hours"),
     "C4 service outage, facility-hours", "C4 прекъсване на услуги, обект-часове"),
    ("residents_in_footprint", ("components", "C5_displacement", "population_displaced"),
     "C5 residents in the footprint", "C5 жители в полигона"),
)

_EVIDENCE_ONLY_NOTES = {
    "zero_buffer": (
        "Evidence-only rerun: the same mapped extent with no safety buffer, so only roads, facilities and "
        "settlements inside or touching it are closed. Base values, no Monte Carlo draws.",
        "Повторно изчисление само по доказателства: същият картиран обхват без буферна зона, затова са затворени "
        "само пътищата, обектите и селищата в него или по границата му. Базови стойности, без тегления Монте Карло.",
    ),
    "no_closure": (
        "No closure in this scenario is observed or derived, so without the assumed closures every value is zero.",
        "Нито едно затваряне в сценария не е наблюдавано или изведено, затова без допуснатите затваряния всички "
        "стойности са нула.",
    ),
    "assumed_open": (
        "Evidence-only rerun: the assumed closures are reopened and the observed or derived closures stay closed. "
        "Base values, no Monte Carlo draws.",
        "Повторно изчисление само по доказателства: допуснатите затваряния са отворени, а наблюдаваните или "
        "изведените остават затворени. Базови стойности, без тегления Монте Карло.",
    ),
}
_CONFIRMED_NOTE = (
    " Operator reports apply in both runs: crossings reported closed stay closed and crossings reported open stay open.",
    " Докладите от оператора важат и в двете изчисления: преходите, докладвани като затворени, остават затворени, "
    "а докладваните като отворени остават отворени.",
)


def _dig(obj: Any, path: tuple[str, ...]) -> Any:
    for key in path:
        obj = obj.get(key) if isinstance(obj, dict) else None
    return obj


def evidence_only_comparison(full: dict[str, Any], evidence: dict[str, Any] | None, method: str,
                             buffer_m: float | None = None, confirmed: bool = False) -> dict[str, Any]:
    """Compare base values with an evidence-only rerun; the difference rests on assumed closures.

    A share is reported only when the evidence-only value does not exceed the full value: removing
    closures can turn isolation into detour delay, so C1 may rise instead of fall.
    """
    rows = []
    for key, path, label, label_bg in _EVIDENCE_METRICS:
        f = _dig(full, path)
        e = 0 if evidence is None else _dig(evidence, path)
        share = None
        if isinstance(f, (int, float)) and isinstance(e, (int, float)) and f > 0 and e <= f:
            share = round(1 - e / f, 3)
        rows.append({"key": key, "label": label, "label_bg": label_bg, "full": f, "evidence_only": e,
                     "assumed_share": share, "comparable": share is not None or (f == 0 and e == 0)})
    note, note_bg = _EVIDENCE_ONLY_NOTES[method]
    if confirmed:
        note, note_bg = note + _CONFIRMED_NOTE[0], note_bg + _CONFIRMED_NOTE[1]
    out: dict[str, Any] = {"method": method, "metrics": rows, "note": note, "note_bg": note_bg}
    if buffer_m is not None:
        out["buffer_m_removed"] = buffer_m
    return out


def evaluate(
    net,
    footprint: HazardFootprint | None = None,
    *,
    closed_edges: frozenset[int] | None = None,
    hours: float | None = None,
    journeys: float | None = None,
    crossing_traffic: dict[str, float] | None = None,
    occupancy: float | None = None,
    traffic_mode: str = "user",
    seasonal_multiplier: float = assumptions.SEASONAL_MULTIPLIER_DEFAULT,
    value_of_time: float | None = None,
    thresholds: dict[str, float] | None = None,
    draws: int = assumptions.MONTE_CARLO_DRAWS,
    seed: int = assumptions.MONTE_CARLO_SEED,
    calibrate_counts: bool = False,
) -> dict[str, Any]:
    """Compute C1-C6 indirect costs and seeded Monte Carlo P10/P50/P90 ranges."""
    _validate_evaluate_args(
        seasonal_multiplier, occupancy, journeys, hours, value_of_time, traffic_mode,
        crossing_traffic=crossing_traffic, net=net,
    )
    norm_ct: dict[str, float] | None = (
        {str(k): float(v) for k, v in crossing_traffic.items()} if crossing_traffic else None
    )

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
            closure_basis={"basis": "analyst_selected"},
        )

    edge_set = closed_edges if closed_edges is not None else footprint.closed_edge_indices()
    dur_hours = hours if hours is not None else footprint.duration_hours.hours
    p10_h = footprint.duration_hours.p10_hours if hours is None else None
    p90_h = footprint.duration_hours.p90_hours if hours is None else None

    data_gaps = list(footprint.data_gaps)
    if dur_hours is None:
        data_gaps.append("Duration is unknown; time-integrated C1, C3, C4, and C5 cannot be computed.")

    closed_cids = sorted({
        cid
        for cid, c in (getattr(net, "crossings", None) or {}).items()
        if edge_set & set(c.get("edges") or ())
    })
    closure_evidence = _closure_evidence(net, footprint, edge_set, closed_cids)
    if closure_evidence["basis"] != "analyst_selected" and closure_evidence["assumed_crossings"]:
        assumed_rows = [r for r in closure_evidence["crossings"] if r["class"] == "assumed"]
        named = ", ".join(f"{r.get('name') or r['id']} ({r['id']})" for r in assumed_rows[:5])
        data_gaps.append(
            f"{len(assumed_rows)} of {len(closure_evidence['crossings'])} closed crossing(s) rest on an assumption, "
            f"not an observation at the road: {named}."
        )

    traffic_input_source = "unknown"
    traffic_source = "unknown"
    eff_journeys: float | None = None
    proxy_journeys: float | None = None
    road_class_ct: dict[str, float] | None = None
    if norm_ct:
        traffic_input_source = "crossing_traffic"
        traffic_source = "crossing_traffic"
        if not edge_set:
            proxy_journeys = sum(norm_ct.values())
        else:
            known_closed_vols = [norm_ct[cid] for cid in closed_cids if cid in norm_ct]
            if closed_cids and len(known_closed_vols) == len(closed_cids):
                proxy_journeys = sum(known_closed_vols)
            elif not closed_cids:
                proxy_journeys = sum(norm_ct.values())
    elif journeys is not None:
        traffic_input_source = "journeys"
        traffic_source = "user"
        eff_journeys = float(journeys)
        proxy_journeys = float(journeys)
    elif traffic_mode == "road_class_default" and edge_set:
        traffic_input_source = "road_class_default"
        traffic_source = "road_class_default"
        proxy_journeys = float(_default_traffic_for_edges(net, edge_set))
        # A road-class default is traffic on the closed road, so it anchors flow through each
        # closed crossing; spreading it over every OD pair would leave only a sliver at the closure.
        road_class_ct = _road_class_crossing_traffic(net, edge_set, closed_cids) or None
        if road_class_ct is None:
            eff_journeys = proxy_journeys
            data_gaps.append(
                "No closed crossing can anchor the road-class default traffic, so it is spread over all "
                "place-to-place OD pairs; flow through the closed roads is likely understated."
            )
    od_ct = norm_ct or road_class_ct
    od_anchor = "supplied counts" if norm_ct else "road-class default traffic"

    eff_occupancy = occupancy
    if traffic_input_source != "unknown" and eff_occupancy is None:
        eff_occupancy = assumptions.DEFAULT_OCCUPANCY
    if traffic_input_source == "unknown" and edge_set:
        data_gaps.append("Daily traffic volume (journeys/day) not supplied; detour delay C1 is unknown.")

    detour_info = net.detour_metrics(edge_set)
    if detour_info.get("truncated"):
        data_gaps.append("detour_search_truncated_at_40_pairs")
    tiers_map = _facilities_by_tier(net)
    closed_fac_keys = {_facility_key(f) for f in footprint.closed_facilities}
    t1_place_times: list[tuple[float, float | None, float | None]] = []
    settlement_impacts: list[dict[str, Any]] = []
    tier_results = {
        tier_key: _evaluate_single_tier(
            net, tier_key, spec, tiers_map.get(tier_key) or [], closed_fac_keys, edge_set,
            float((thresholds or {}).get(tier_key, spec["threshold_min"])),
            seasonal_multiplier, dur_hours, data_gaps, t1_place_times, settlement_impacts,
        )
        for tier_key, spec in assumptions.SERVICE_TIERS.items()
    }
    settlement_impacts.sort(key=lambda row: (
        row["status"] != "isolated", -(row["population"] or 0), -(row["delta_min"] or 0)
    ))

    max_detour = detour_info["max_detour_min"]
    proxy_ph: float | None = None
    c1_status = "unknown"
    if not edge_set:
        if traffic_input_source != "unknown" and dur_hours is not None:
            proxy_ph, c1_status = 0.0, "modelled"
    elif proxy_journeys is not None and eff_occupancy is not None and dur_hours is not None:
        if max_detour is not None:
            proxy_ph = round(proxy_journeys * (dur_hours / 24.0) * eff_occupancy * max_detour / 60.0)
            c1_status = "assumed_fallback" if traffic_source == "road_class_default" else "modelled"
        else:
            proxy_ph, c1_status = 0.0, "severed_no_detour"
    elif norm_ct and any(cid not in norm_ct for cid in closed_cids):
        c1_status = "unknown"

    pop_places = [p for p in (net.data.get("places") or []) if (p.get("population") or 0) > 0]
    od_res: dict[str, Any] | None = None
    c1_method = "worst_detour_proxy"
    if len(pop_places) >= 2:
        od_model = od_demand.build_od(net)
        if od_model.unknown_population_places:
            data_gaps.append(
                f"OD population weighting excludes unknown population for {len(od_model.unknown_population_places)} "
                "mapped settlement(s); trip allocation is assumed, not observed."
            )
        if od_model.excluded_population_nodes:
            data_gaps.append(
                f"OD model excludes {od_model.excluded_population_nodes} populated graph node(s) "
                "beyond its 50-node limit; trip allocation is assumed, not observed."
            )
        rc_off_od: list[str] = []
        if road_class_ct:
            on_od = {cid for *_rest, cs in od_model.all_pairs for cid in cs}
            rc_off_od = sorted(cid for cid in road_class_ct if cid not in on_od)
            if rc_off_od and len(rc_off_od) < len(road_class_ct):
                od_ct = {cid: v for cid, v in road_class_ct.items() if cid not in rc_off_od}
            else:
                rc_off_od = []
        od_res = od_demand.evaluate_od(
            od_model,
            net,
            edge_set,
            journeys=eff_journeys,
            crossing_traffic=od_ct,
            occupancy=eff_occupancy if eff_occupancy is not None else assumptions.DEFAULT_OCCUPANCY,
            hours=dur_hours if dur_hours is not None else 24.0,
            calibrate_counts=calibrate_counts,
        )
        od_res["traffic_input_source"] = traffic_input_source
        if rc_off_od:
            od_res["road_class_off_od_crossings"] = rc_off_od
        cov = od_res.get("coverage") or {}
        if cov.get("excluded_places_affected"):
            data_gaps.append(
                f"{len(cov['excluded_places_affected'])} settlement(s) outside the OD model's "
                f"{cov['node_limit']}-place limit (population {cov['excluded_population_affected']}) are cut off "
                "from or delayed to the nearest modelled place; their trips are not in C1."
            )
        c1_method = "od_gravity"
        data_gaps.append("through-traffic not modelled")
        data_gaps.append(
            "OD shares are assumed, not observed (fixed no-closure baseline gravity assignment; "
            "external validation requires observed AADT or OD counts)."
        )

    unk_crossings: list[str] = list((od_res or {}).get("unknown_traffic_crossings") or [])
    if not unk_crossings and norm_ct and closed_cids:
        unk_crossings = [cid for cid in closed_cids if cid not in norm_ct]
        if od_res is not None:
            od_res["unknown_traffic_crossings"] = unk_crossings
    if unk_crossings and road_class_ct and set(unk_crossings) <= set((od_res or {}).get("road_class_off_od_crossings") or ()):
        data_gaps.append(
            f"Road-class default traffic at closed crossing(s) {', '.join(unk_crossings)} is on no modelled "
            "place-to-place trip (through-traffic not modelled); it is left out, so C1 and missed trips are "
            "partial and not valued in EUR."
        )
    elif unk_crossings:
        data_gaps.append(
            f"Unknown traffic volume for closed crossing(s): {', '.join(unk_crossings)}; "
            "unanchored flows excluded and not valued in EUR."
        )

    residuals = (od_res or {}).get("crossing_traffic_residuals") or {}
    mismatch_crossings = [cid for cid, row in residuals.items() if row["mismatch"]]
    no_path_crossings = [cid for cid, row in residuals.items() if row.get("note")]
    unsupported_closed_traffic = [
        cid for cid in no_path_crossings if cid in closed_cids and od_ct and od_ct[cid] > 0
    ]
    unknown_affected_pairs = (od_res or {}).get("unknown_traffic_affected_pairs") or 0
    no_baseline_estimate = bool(
        edge_set and od_res is not None and od_res.get("no_baseline_paths")
        and od_res["c1_person_hours"] is None
    )
    if no_baseline_estimate:
        data_gaps.append(
            "No connected place-to-place baseline OD paths are available; "
            "detour delay and missed trips cannot be estimated from the available inputs."
        )
    if mismatch_crossings:
        data_gaps.append(
            f"OD-assigned traffic does not match {od_anchor} at: {', '.join(mismatch_crossings)}; "
            "estimates are not calibrated to each crossing."
        )
    if no_path_crossings:
        data_gaps.append(
            f"No baseline place-to-place OD path uses crossing(s): {', '.join(no_path_crossings)}; "
            f"{'supplied traffic' if norm_ct else od_anchor} there is not represented by the OD model."
        )
    if unknown_affected_pairs and od_ct:
        data_gaps.append(
            f"Traffic is unanchored for {unknown_affected_pairs} affected OD pair(s); "
            "any numerical OD estimate excludes those flows."
        )

    c1_ph: float | None = proxy_ph
    if c1_method == "od_gravity" and od_res is not None:
        if dur_hours is None or traffic_input_source == "unknown":
            c1_ph = None
        else:
            c1_ph = float(od_res["c1_person_hours"]) if od_res["c1_person_hours"] is not None else None
        if c1_status == "severed_no_detour" and c1_ph:
            c1_status = "assumed_fallback" if traffic_source == "road_class_default" else "modelled"
    if unk_crossings and c1_ph is None:
        c1_status = "unknown"
    elif not edge_set and traffic_input_source != "unknown" and dur_hours is not None:
        c1_ph = 0.0
        c1_status = "modelled"

    blocked_journeys_per_day: float | None = None
    blocked_journeys_basis: str | None = None
    unserved_demand = "unknown"
    sev_edges = int(detour_info.get("severed_edges") or 0)
    rer_edges = int(detour_info.get("reroutable_edges") or 0)
    if not edge_set:
        unserved_demand = "none"
        blocked_journeys_per_day = 0.0 if traffic_input_source != "unknown" else None
    elif (
        od_res is not None and od_res["affected_pairs"] > 0
        and (od_res["unserved_pairs"] > 0 or sev_edges == 0)
        and not detour_info.get("truncated")
    ):
        blocked_journeys_per_day = od_res["unserved_trips_per_day"]
        blocked_journeys_basis = (
            "Fixed baseline OD assignment anchored to per-crossing traffic (OD shares assumed, not observed)"
            if traffic_input_source == "crossing_traffic"
            else "Fixed baseline OD assignment anchored to road-class default traffic per closed crossing (assumed, not observed)"
            if road_class_ct
            else "Fixed no-closure baseline OD share of supplied traffic (not observed)"
        )
        if od_res["unserved_pairs"] == 0:
            unserved_demand = "none"
        elif od_res["unserved_pairs"] == od_res["affected_pairs"]:
            unserved_demand = "total"
        else:
            unserved_demand = "partial"
        if unserved_demand == "total" and c1_ph == 0:
            c1_status = "severed_no_detour"
    elif (
        od_res is not None and od_res["affected_pairs"] > 0 and od_res["unserved_pairs"] == 0
        and not detour_info.get("truncated")
    ):
        unserved_demand = "partial"
        blocked_journeys_per_day = None
        blocked_journeys_basis = "every modelled place-to-place trip reroutes; trips near the severed segment not modelled"
        data_gaps.append(
            f"No open detour was found around {sev_edges} closed segment(s), but every modelled place-to-place trip "
            "through the closure reroutes; trips starting or ending near the closure are not in the OD model, "
            "so missed trips are unknown, not 0."
        )
    elif detour_info.get("truncated"):
        unserved_demand = "unknown"
        blocked_journeys_per_day = None
        data_gaps.append("unserved_demand_unknown_due_to_detour_truncation")
    elif sev_edges == 0:
        unserved_demand = "none"
        blocked_journeys_per_day = 0.0 if traffic_input_source != "unknown" else None
    elif rer_edges == 0 and sev_edges > 0:
        unserved_demand = "total"
        blocked_journeys_per_day = proxy_journeys
        if proxy_journeys is not None:
            blocked_journeys_basis = "all supplied journeys (proxy)"
    else:
        unserved_demand = "partial"
        if (
            c1_method == "od_gravity"
            and od_res is not None
            and od_res.get("unserved_trips_per_day") is not None
            and od_res["unserved_trips_per_day"] > 0.0
        ):
            blocked_journeys_per_day = od_res["unserved_trips_per_day"]
            blocked_journeys_basis = f"OD gravity model (beta={od_res['beta']} assumed)"
        else:
            blocked_journeys_per_day = None
            blocked_journeys_basis = "share of journeys crossing the severed link not modelled"
            data_gaps.append("Mixed severed and reroutable closures: share of journeys crossing the severed link not modelled.")

    if unsupported_closed_traffic or no_baseline_estimate:
        c1_status = "unknown"
        blocked_journeys_per_day = None
        blocked_journeys_basis = None
        unserved_demand = "unknown"
    elif c1_ph is not None and (unk_crossings or unknown_affected_pairs):
        c1_status = "partial_traffic"

    c1_proxy_note = (
        "Origin-destination (OD) gravity model (fixed no-closure baseline assignment; place-to-place trips only; through-traffic not modelled)."
        if c1_method == "od_gravity"
        else "Worst-detour proxy: applies the maximum detour across evaluated closed edges to all supplied traffic, "
             "not the baseline Section 4.2 origin-destination sum."
    )
    if c1_status == "severed_no_detour":
        c1_note = (
            "C1 = 0 under a severed route means no detours were taken because all routes are blocked "
            "(trips are unserved, not free of loss). " + c1_proxy_note
        )
    elif unserved_demand == "partial" and blocked_journeys_per_day is None:
        c1_note = (
            "Mixed closure: share of journeys crossing the severed link not modelled "
            "(blocked journeys are unknown, not 0). " + c1_proxy_note
        )
    else:
        c1_note = c1_proxy_note

    method_values = [v for v in (
        [c1_ph, proxy_ph] + list((od_res or {}).get("beta_band", {}).values())
        if dur_hours is not None else []
    ) if v is not None]
    method_range = {
        "low": min(method_values),
        "high": max(method_values),
        "proxy_method": "worst_detour_proxy (sensitivity)",
        "upper_bound_sensitivity_person_hours": round(proxy_ph) if proxy_ph is not None else None,
        "basis": "Method sensitivity: gravity beta band and worst_detour_proxy (sensitivity) upper bound; not a confidence interval",
    } if method_values else None

    t1 = tier_results["life_critical"]
    c2_people, c3_people, c3_ph, t1_thresh = t1["people_losing_access"], t1["people_isolated"], t1["isolation_person_hours"], t1["threshold_min"]
    if draws > 0 and t1["sensitivity_unknown_population_settlements"]:
        data_gaps.append(
            "C2 sensitivity excludes population for settlements that could lose access within the speed "
            "assumption range: " + ", ".join(t1["sensitivity_unknown_population_settlements"]) + "."
        )

    unique_closed_facs = list({_facility_key(f): f for f in footprint.closed_facilities}.values())
    c4_count = len(unique_closed_facs)
    c4_service_hours = round(c4_count * dur_hours) if dur_hours is not None else None

    displaced_pop = sum((p.get("population") or 0) * seasonal_multiplier for p in footprint.displaced_places)
    unknown_disp_places = [p["name"] for p in footprint.displaced_places if p.get("population") is None]
    if unknown_disp_places:
        data_gaps.append(
            f"{len(unknown_disp_places)} displaced settlement(s) lack OSM population tags "
            f"({', '.join(unknown_disp_places)}): C5 excludes their population."
        )
    c5_person_days = round(displaced_pop * dur_hours / 24.0, 1) if dur_hours is not None else None

    mc_journeys = (
        od_res["rerouted_trips_per_day"]
        if (c1_method == "od_gravity" and od_res is not None and od_res.get("rerouted_trips_per_day") is not None)
        else proxy_journeys
    )
    mc_detour = (
        od_res["mean_detour_min"]
        if (c1_method == "od_gravity" and od_res is not None)
        else max_detour
    )
    c1_samples, c2_samples, c3_pop_samples, c3_ph_samples, c4_samples, c5_samples = _run_monte_carlo_draws(
        random.Random(seed), draws, dur_hours, p10_h, p90_h, c3_people, t1_place_times,
        t1_thresh, c4_count, displaced_pop, edge_set, mc_journeys, eff_occupancy, mc_detour,
        c1_ph is not None, c2_people is not None,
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
    if value_of_time is not None and c1_range["p50"] is not None and not unk_crossings and not unknown_affected_pairs and not unsupported_closed_traffic:
        c6 = {
            "value_of_time_eur_per_hour": value_of_time,
            "eur_p10": round(c1_range["p10"] * value_of_time),
            "eur_p50": round(c1_range["p50"] * value_of_time),
            "eur_p90": round(c1_range["p90"] * value_of_time),
            "basis": "C1 active detour person-hours only (C3 wall-clock isolation is not monetized)",
            "label": "Assumed",
        }

    known_tiers = [row for row in tier_results.values() if row["people_losing_access"] is not None]
    weighted_access_loss = sum(
        row["people_losing_access"] * row["weight"]
        for row in known_tiers
    ) if known_tiers else None

    duration_cost_band: dict[str, Any] | None = None
    if p10_h is not None and p90_h is not None and dur_hours is not None and dur_hours > 0:
        f10 = p10_h / dur_hours
        f90 = p90_h / dur_hours
        duration_cost_band = {
            "p10_hours": p10_h,
            "p50_hours": dur_hours,
            "p90_hours": p90_h,
            "c1_person_hours": (
                {"p10": round(c1_ph * f10), "p50": round(c1_ph), "p90": round(c1_ph * f90)}
                if c1_ph is not None else None
            ),
            "c3_person_hours": (
                {"p10": round(c3_ph * f10), "p50": round(c3_ph), "p90": round(c3_ph * f90)}
                if c3_ph is not None else None
            ),
        }

    obs_iso = (
        footprint.observed_at.isoformat().replace("+00:00", "Z")
        if hasattr(footprint.observed_at, "isoformat")
        else str(footprint.observed_at)
    )
    run_manifest = _build_run_manifest(
        kind="scenario",
        inputs={
            "region": net.data.get("region"),
            "hazard": footprint.hazard,
            "event_id": footprint.event_id,
            "closed_edges": sorted(edge_set),
            "affected_crossings": sorted(footprint.affected_crossings),
            "hours": dur_hours,
            "duration_p10_hours": p10_h,
            "duration_p90_hours": p90_h,
            "journeys": journeys,
            "crossing_traffic": dict(sorted(norm_ct.items())) if norm_ct else None,
            **({"road_class_crossing_traffic": dict(sorted(road_class_ct.items()))} if road_class_ct else {}),
            "occupancy": eff_occupancy,
            "traffic_mode": traffic_mode,
            "seasonal_multiplier": seasonal_multiplier,
            "value_of_time": value_of_time,
            "thresholds": dict(sorted(thresholds.items())) if thresholds else None,
            "draws": draws,
            "seed": seed,
            **({"calibrate_counts": True} if calibrate_counts else {}),
            "footprint": {
                "source": footprint.source,
                "confidence": footprint.confidence,
                "closure_basis": closure_evidence["basis"],
                "geometry": footprint.geometry,
                "buffer_m": footprint.buffer_m,
                "closed_facilities": footprint.closed_facilities,
                "displaced_places": footprint.displaced_places,
                "notes": footprint.notes,
                "data_gaps": footprint.data_gaps,
                **({"closure_confirmations": (footprint.closure_basis or {})["confirmations"]}
                   if (footprint.closure_basis or {}).get("confirmations") else {}),
            },
        },
        network_version=str(getattr(net, "version", "unknown")),
        hazard_sources=[
            {"id": footprint.event_id, "source": footprint.source, "retrieved_at": obs_iso},
        ],
    )

    out = {
        "run": run_manifest,
        "hazard": footprint.hazard,
        "event_id": footprint.event_id,
        "has_overlap": bool(edge_set or unique_closed_facs or footprint.displaced_places),
        "closed_edge_count": len(edge_set),
        "affected_crossings": list(footprint.affected_crossings),
        "closure_evidence": closure_evidence,
        "top_settlements": settlement_impacts[:10],
        "duration_cost_band": duration_cost_band,
        "headline": {
            "detour_delay": {
                "base": round(c1_ph) if c1_ph is not None else None,
                "p10": c1_range["p10"],
                "p50": c1_range["p50"],
                "p90": c1_range["p90"],
                "unit": "person-hours (active detour travel time)",
                "status": c1_status,
                "c1_method": c1_method,
                "traffic_input_source": traffic_input_source,
                "blocked_journeys_per_day": blocked_journeys_per_day,
                "blocked_journeys_basis": blocked_journeys_basis,
                "unserved_demand": unserved_demand,
                "note": c1_note,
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
                "proxy_person_hours": round(proxy_ph) if proxy_ph is not None else None,
                "proxy_method": "worst_detour_proxy (sensitivity)",
                "method_range_person_hours": method_range,
                "c1_method": c1_method,
                "od": od_res,
                "p10": c1_range["p10"],
                "p50": c1_range["p50"],
                "p90": c1_range["p90"],
                "max_detour_min": max_detour,
                "max_detour_km": detour_info.get("max_detour_km"),
                "routing_algorithm": detour_info.get("algorithm", "A*"),
                "reroutable_edges": detour_info["reroutable_edges"],
                "severed_edges": detour_info["severed_edges"],
                "corridor_bypasses": detour_info.get("corridor_bypasses", 0),
                "evaluated_edge_pairs": detour_info.get("evaluated_edge_pairs"),
                "truncated": bool(detour_info.get("truncated")),
                "traffic_source": traffic_source,
                "traffic_input_source": traffic_input_source,
                "daily_journeys": eff_journeys if eff_journeys is not None else (
                    proxy_journeys if traffic_input_source == "road_class_default" else None
                ),
                "crossing_traffic": norm_ct,
                "road_class_crossing_traffic": road_class_ct,
                "occupancy": eff_occupancy,
                "blocked_journeys_per_day": blocked_journeys_per_day,
                "blocked_journeys_basis": blocked_journeys_basis,
                "unserved_demand": unserved_demand,
                "note": c1_note,
                "status": c1_status,
                "label": (
                    "Assumed" if traffic_source == "road_class_default"
                    else "Partial (modelled)" if c1_status == "partial_traffic"
                    else "Modelled" if c1_ph is not None else "Unknown"
                ),
            },
            "C2_access_loss": {
                "life_critical_people": c2_people,
                "p10": c2_range["p10"],
                "p50": c2_range["p50"],
                "p90": c2_range["p90"],
                "weighted_people": round(weighted_access_loss) if weighted_access_loss is not None else None,
                "tiers": tier_results,
                "label": "Unknown" if not known_tiers else (
                    "Partial (modelled)" if len(known_tiers) < len(tier_results)
                    or any(row["unknown_access_population_settlements"] for row in known_tiers)
                    else "Modelled"
                ),
                "life_critical_partial": bool(t1["unknown_access_population_settlements"]),
                "sensitivity_partial": bool(draws > 0 and t1["sensitivity_unknown_population_settlements"]),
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
                "label": "Unknown" if c3_people is None else (
                    "Partial (modelled)" if t1["unknown_population_settlements"] else "Modelled"
                ),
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
                "label": (
                    "Partial (modelled)" if unknown_disp_places
                    else "Assumed" if seasonal_multiplier != 1.0 else "Modelled"
                ),
                "note": "Population at settlement points within the buffered footprint; not verified displacement or evacuation.",
            },
            "C6_economic_activity": c6,
        },
        "assumptions": {
            "duration_hours": dur_hours,
            "duration_p10_hours": p10_h,
            "duration_p90_hours": p90_h,
            "seasonal_multiplier": seasonal_multiplier,
            "traffic_mode": traffic_mode,
            "traffic_input_source": traffic_input_source,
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
                **assumptions.supplied_overrides(
                    seasonal_multiplier=(seasonal_multiplier, assumptions.SEASONAL_MULTIPLIER_DEFAULT),
                    occupancy=(occupancy, assumptions.DEFAULT_OCCUPANCY),
                    value_of_time=(value_of_time, assumptions.DEFAULT_VALUE_OF_TIME_EUR),
                ),
                "draws": draws,
                "seed": seed,
            }),
        },
        "data_gaps": list(dict.fromkeys(data_gaps)),
        "data_gaps_bg": gaps_bg(list(dict.fromkeys(data_gaps))),
        "attribution": [assumptions.CEMS_ATTRIBUTION, assumptions.OSM_ATTRIBUTION],
    }
    out["evidence_ledger"] = build_evidence_ledger(out, kind="scenario")
    return out


# Tsarevo S1 case study (Road A = X027 on II-99, Road B = X045 on III-9901): values frozen from graph runs on
# burgas_south / burgas_south_4x4_tracks. Pass region + crossing_a + crossing_b to compute them from a graph instead.
_ROAD_A_DETOUR_MIN = 113.6
_ROAD_A_DETOUR_KM = 106.3
_BYPASS_B_DETOUR_MIN = 21.1
_BYPASS_B_DETOUR_KM = 7.54
_BYPASS_B_BASE_PH_DAY = 1381.0  # measured at the reference traffic and occupancy below
_BYPASS_B_DAILY_VEHICLES = 1309.0
_REFERENCE_JOURNEYS_A = 2500.0
_REFERENCE_OCCUPANCY = 1.5
_BASE_ISOLATED_POP_B = 2485
_COMPARE_SETTLEMENTS = (
    {"id": "ahtopol", "name": "Ahtopol", "name_bg": "Ахтопол", "pop": 1419, "base_min": 16.8, "bypass_min": 35.1, "lat": 42.09959, "lon": 27.94341, "dir": "right"},
    {"id": "sinemorets", "name": "Sinemorets", "name_bg": "Синеморец", "pop": 410, "base_min": 22.9, "bypass_min": 42.2, "lat": 42.06105, "lon": 27.97615, "dir": "right"},
    {"id": "varvara", "name": "Varvara", "name_bg": "Варвара", "pop": 302, "base_min": 10.5, "bypass_min": 28.8, "lat": 42.12065, "lon": 27.90074, "dir": "left"},
    {"id": "brodilovo", "name": "Brodilovo", "name_bg": "Бродилово", "pop": 284, "base_min": 19.9, "bypass_min": 30.2, "lat": 42.08820, "lon": 27.85703, "dir": "left"},
    {"id": "rezovo", "name": "Rezovo", "name_bg": "Резово", "pop": 70, "base_min": 37.2, "bypass_min": 55.5, "lat": 41.98556, "lon": 28.02962, "dir": "left"},
)


def _round_half_up(value: float) -> int:
    return int(math.floor(value + 0.5))


_BG_THOUSANDS = re.compile(r"(?<=\d),(?=\d{3}(?!\d))")


def _bg_number_grouping(obj: Any, bg: bool = False) -> Any:
    """Use Bulgarian thousands grouping (no-break space) in *_bg text, leaving English/numeric fields untouched."""
    if isinstance(obj, dict):
        return {k: _bg_number_grouping(v, bg or (isinstance(k, str) and k.endswith("_bg"))) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_bg_number_grouping(v, bg) for v in obj]
    if bg and isinstance(obj, str):
        return _BG_THOUSANDS.sub("\u00a0", obj)
    return obj


def _science_breakdown(
    c1_eur: int | None,
    iso_eur: int | None,
    cut_days: float | None,
    scaled_pop_b: int | None,
    extra_veh_km: int | None,
    voc_eur_per_km: float | None,
    co2_g_per_km: float | None,
    carbon_eur_per_tonne: float | None,
    emergency_logistics_eur_per_person_day: float | None,
    stock_depletion_surcharge_eur: int | None = 0,
    bypass_setup_eur: float = 0.0,
) -> dict[str, Any]:
    fuel_voc_eur = _round_half_up(extra_veh_km * voc_eur_per_km) if (extra_veh_km is not None and voc_eur_per_km is not None) else None
    co2_tonnes = round((extra_veh_km * co2_g_per_km) / 1_000_000.0, 2) if (extra_veh_km is not None and co2_g_per_km is not None) else None
    co2_eur = _round_half_up((extra_veh_km * co2_g_per_km / 1_000_000.0) * carbon_eur_per_tonne) if (
        extra_veh_km is not None and co2_g_per_km is not None and carbon_eur_per_tonne is not None
    ) else None
    logistics_eur = _round_half_up(cut_days * scaled_pop_b * emergency_logistics_eur_per_person_day) if (
        cut_days is not None and scaled_pop_b is not None and emergency_logistics_eur_per_person_day is not None
    ) else None
    surcharge = int(stock_depletion_surcharge_eur or 0) if (iso_eur is not None) else None
    setup_eur = _round_half_up(bypass_setup_eur)
    non_iso_parts = (c1_eur, fuel_voc_eur, co2_eur, logistics_eur, setup_eur)
    non_iso_eur = sum(non_iso_parts) if all(v is not None for v in non_iso_parts) else None
    var_parts = (c1_eur, fuel_voc_eur, co2_eur, iso_eur, logistics_eur, surcharge)
    parts = (*var_parts, setup_eur)
    comp_eur = sum(parts) if all(v is not None for v in parts) else None
    if comp_eur is not None:
        var_sum = sum(var_parts)  # type: ignore[arg-type]
        low_eur = min(comp_eur, _round_half_up(var_sum * 0.75) + setup_eur)
        high_eur = max(comp_eur, _round_half_up(var_sum * 1.30) + setup_eur)
        uncertainty_range = {
            "low": low_eur,
            "base": comp_eur,
            "high": high_eur,
            "basis": "±25%/-25%..+30% traffic, VOT, isolation & logistics band",
        }
    else:
        uncertainty_range = None
    return {
        "c1_time_eur": c1_eur,
        "astar_extra_vehicle_km": extra_veh_km,
        "astar_fuel_voc_eur": fuel_voc_eur,
        "astar_co2_tonnes": co2_tonnes,
        "astar_co2_eur": co2_eur,
        "isolation_cost_eur_assumed": iso_eur,
        "emergency_logistics_eur": logistics_eur,
        "stock_depletion_surcharge_eur": surcharge,
        "bypass_setup_eur": setup_eur,
        "non_isolation_eur": non_iso_eur,
        "comprehensive_indirect_eur": comp_eur,
        "uncertainty_range_eur": uncertainty_range,
    }


def _validate_compare_args(
    journeys_a: float | None,
    occupancy: float | None,
    seasonal_multiplier: float | None,
    value_of_time_eur: float | None,
    daily_isolation_eur_per_person: float | None,
    repair_days_a: float | None,
    repair_days_b: float | None,
    bypass_days_b: float | None,
    voc_eur_per_km: float | None,
    co2_g_per_km: float | None,
    carbon_eur_per_tonne: float | None,
    emergency_logistics_eur_per_person_day: float | None,
) -> None:
    assumptions.check_bound("seasonal_multiplier", seasonal_multiplier)
    assumptions.check_bound("occupancy", occupancy)
    assumptions.check_bound("journeys_a", journeys_a)
    assumptions.check_bound("value_of_time_eur", value_of_time_eur)
    assumptions.check_bound("daily_isolation_eur_per_person", daily_isolation_eur_per_person)
    assumptions.check_bound("repair_days_a", repair_days_a)
    assumptions.check_bound("repair_days_b", repair_days_b)
    if bypass_days_b is not None:
        max_byp = repair_days_b if repair_days_b is not None else assumptions.INPUT_BOUNDS["bypass_days_b"]["max"]
        assumptions.check_bound("bypass_days_b", bypass_days_b, max_override=max_byp)
    assumptions.check_bound("voc_eur_per_km", voc_eur_per_km)
    assumptions.check_bound("co2_g_per_km", co2_g_per_km)
    assumptions.check_bound("carbon_eur_per_tonne", carbon_eur_per_tonne)
    assumptions.check_bound("emergency_logistics_eur_per_person_day", emergency_logistics_eur_per_person_day)


def _effective_iso_days(cut_days: float | None, threshold_days: float | None, mult: float) -> float | None:
    if cut_days is None:
        return None
    if threshold_days is not None and mult > 1.0:
        return cut_days + max(0.0, cut_days - threshold_days) * (mult - 1.0)
    return cut_days


def _rank_compare_options(
    options: list[dict[str, Any]],
    bypass_available: bool,
    tie_tolerance_eur: float = 1.0,
) -> tuple[str, int | None, str | None, int | None, int | None, str, str, dict[str, int | None], dict[str, int | None]]:
    eligible_opts = (1, 2, 3) if bypass_available else (1, 2)
    candidates = [o for o in options if o["option"] in eligible_opts]
    cand_vals = {
        o["code"]: o["science_indirect_breakdown"]["comprehensive_indirect_eur"]
        for o in candidates
    }
    if any(v is None for v in cand_vals.values()):
        label_en = "Insufficient data for cost comparison under these assumptions"
        label_bg = "Недостатъчни данни за сравнение на разходите при тези допускания"
        for o in options:
            o["is_lower_cost"] = False
            o["difference_from_lowest_eur"] = None
            if o["option"] == 0:
                o["verdict_en"], o["verdict_bg"] = "No-action baseline", "База без действие"
            elif o["option"] == 3 and not bypass_available:
                o["verdict_en"], o["verdict_bg"] = "Bypass unavailable in extract", "Липсва временен обход в извлечението"
            else:
                o["verdict_en"], o["verdict_bg"] = "Insufficient data", "Недостатъчни данни"
            o["verdict"] = o["verdict_en"]
        return "insufficient_data", None, None, None, None, label_en, label_bg, cand_vals, {k: None for k in cand_vals}

    sorted_vals = sorted(cand_vals.values())  # type: ignore[type-var]
    min_val = int(sorted_vals[0])
    winners = [o for o in candidates if abs(o["science_indirect_breakdown"]["comprehensive_indirect_eur"] - min_val) <= tie_tolerance_eur]
    diffs_by_code: dict[str, int | None] = {k: int(v - min_val) for k, v in cand_vals.items() if v is not None}
    runner_diff = int(sorted_vals[1] - min_val) if len(sorted_vals) > 1 else 0

    if len(winners) > 1:
        label_en = "Tie: equal modelled cost under these assumptions"
        label_bg = "Равенство: еднакъв моделиран разход при тези допускания"
        for o in options:
            o["is_lower_cost"] = False
            if o["option"] == 0:
                o["difference_from_lowest_eur"] = None
                o["verdict_en"], o["verdict_bg"] = "No-action baseline", "База без действие"
            elif o["option"] == 3 and not bypass_available:
                o["difference_from_lowest_eur"] = None
                o["verdict_en"], o["verdict_bg"] = "Bypass unavailable in extract", "Липсва временен обход в извлечението"
            else:
                d_low = int(o["science_indirect_breakdown"]["comprehensive_indirect_eur"] - min_val)
                o["difference_from_lowest_eur"] = d_low
                if d_low <= tie_tolerance_eur:
                    o["verdict_en"], o["verdict_bg"] = "Tie under these assumptions", "Равенство при тези допускания"
                else:
                    o["verdict_en"] = f"+{d_low:,} EUR vs lowest under these assumptions"
                    o["verdict_bg"] = f"+{d_low:,} € спрямо най-ниския при тези допускания"
            o["verdict"] = o["verdict_en"]
        return "tie", None, None, min_val, runner_diff, label_en, label_bg, cand_vals, diffs_by_code

    winner = winners[0]
    lower_opt = winner["option"]
    lower_code = winner["code"]
    label_en = "Lower modelled cost under these assumptions"
    label_bg = "По-нисък моделиран разход при тези допускания"
    for o in options:
        if o["option"] == 0:
            o["is_lower_cost"] = False
            o["difference_from_lowest_eur"] = None
            o["verdict_en"], o["verdict_bg"] = "No-action baseline", "База без действие"
        elif o["option"] == 3 and not bypass_available:
            o["is_lower_cost"] = False
            o["difference_from_lowest_eur"] = None
            o["verdict_en"], o["verdict_bg"] = "Bypass unavailable in extract", "Липсва временен обход в извлечението"
        elif o["option"] == lower_opt:
            o["is_lower_cost"] = True
            o["difference_from_lowest_eur"] = 0
            o["verdict_en"], o["verdict_bg"] = label_en, label_bg
        else:
            o["is_lower_cost"] = False
            d_low = int(o["science_indirect_breakdown"]["comprehensive_indirect_eur"] - min_val)
            o["difference_from_lowest_eur"] = d_low
            o["verdict_en"] = f"+{d_low:,} EUR vs lowest under these assumptions"
            o["verdict_bg"] = f"+{d_low:,} € спрямо най-ниския при тези допускания"
        o["verdict"] = o["verdict_en"]
    return "conditional_comparison", lower_opt, lower_code, min_val, runner_diff, label_en, label_bg, cand_vals, diffs_by_code


_DECISION_LABELS = {
    "first_a": ("A first", "Първо А"),
    "first_b": ("B first", "Първо Б"),
    "bypass_b_then_a": ("Interim bypass for B, then A", "Временен обход за Б, после А"),
}


def _decision_criteria(
    options: list[dict[str, Any]],
    bypass_available: bool,
    scaled_pop_b: int | None,
    assumed_isolation_eur: float | None,
    threshold_days: float | None,
    depletion_mult: float,
    tie_tolerance_eur: float,
) -> dict[str, Any]:
    """Rank options on two separate criteria instead of one monetised total.

    Money excludes the assumed isolation valuation (and its stock-depletion surcharge); access loss is
    isolated person-days, never converted to euros. Break-even values state the isolation valuation at
    which a frontier trade-off would flip, so a reviewer can decide without accepting the default rate.
    """
    eligible = (1, 2, 3) if bypass_available else (1, 2)
    rows: list[dict[str, Any]] = []
    for o in options:
        if o["option"] not in eligible:
            continue
        sb = o["science_indirect_breakdown"]
        cut = o["hospital_cut_days"]
        label_en, label_bg = _DECISION_LABELS.get(o["code"], (o["code"], o["code"]))
        rows.append({
            "option": o["option"],
            "code": o["code"],
            "label_en": label_en,
            "label_bg": label_bg,
            "non_isolation_eur": sb["non_isolation_eur"],
            "isolated_days": cut,
            "isolated_person_days": _round_half_up(scaled_pop_b * cut) if (scaled_pop_b is not None and cut is not None) else None,
            "access_mode": "interim_4x4_bypass" if o["option"] == 3 else "permanent_repair",
        })

    result: dict[str, Any] = {
        "money_basis": "C1 detour time + fuel/VOC + CO2 + relief logistics + bypass setup; excludes assumed isolation valuation",
        "access_basis": "isolated person-days (scaled population cut off x days); non-monetary",
        "assumed_isolation_eur_per_person_day": assumed_isolation_eur,
        "options": rows,
        "status": "insufficient_data",
        "lowest_money_code": None,
        "lowest_access_loss_code": None,
        "pareto_codes": [],
        "trade_offs": [],
        "statement_en": "Insufficient data to compare money and access loss separately.",
        "statement_bg": "Недостатъчни данни за отделно сравнение на разходи и загуба на достъп.",
        "caveats": [],
        "caveats_bg": [],
    }
    if bypass_available:
        result["caveats"].append(
            "Interim bypass access assumes the 4x4 track is passable and suitable high-clearance vehicles are available."
        )
        result["caveats_bg"].append(
            "Временният достъп по обхода предполага, че 4×4 трасето е проходимо и има подходящи високопроходими превозни средства."
        )
    if not rows or any(r["non_isolation_eur"] is None or r["isolated_person_days"] is None for r in rows):
        return result

    def _dominates(a: dict[str, Any], b: dict[str, Any]) -> bool:
        no_worse = a["non_isolation_eur"] <= b["non_isolation_eur"] + tie_tolerance_eur and a["isolated_person_days"] <= b["isolated_person_days"]
        better = a["non_isolation_eur"] < b["non_isolation_eur"] - tie_tolerance_eur or a["isolated_person_days"] < b["isolated_person_days"]
        return no_worse and better

    frontier = [r for r in rows if not any(_dominates(other, r) for other in rows if other is not r)]
    frontier.sort(key=lambda r: (r["non_isolation_eur"], r["isolated_person_days"], r["option"]))
    for r in rows:
        r["pareto_efficient"] = r in frontier
    by_money = min(rows, key=lambda r: (r["non_isolation_eur"], r["isolated_person_days"], r["option"]))
    by_access = min(rows, key=lambda r: (r["isolated_person_days"], r["non_isolation_eur"], r["option"]))

    trade_offs: list[dict[str, Any]] = []
    for cheaper, safer in zip(frontier, frontier[1:]):
        extra = int(safer["non_isolation_eur"] - cheaper["non_isolation_eur"])
        avoided = int(cheaper["isolated_person_days"] - safer["isolated_person_days"])
        eff_c = _effective_iso_days(cheaper["isolated_days"], threshold_days, depletion_mult)
        eff_s = _effective_iso_days(safer["isolated_days"], threshold_days, depletion_mult)
        break_even = None
        if scaled_pop_b and eff_c is not None and eff_s is not None and (eff_c - eff_s) > 1e-9:
            break_even = round(extra / ((eff_c - eff_s) * scaled_pop_b), 2)
        trade_offs.append({
            "from_code": cheaper["code"],
            "to_code": safer["code"],
            "extra_non_isolation_eur": extra,
            "avoided_isolated_person_days": avoided,
            "break_even_isolation_eur_per_person_day": break_even,
            "preferred_at_assumed_rate": (
                safer["code"] if (break_even is not None and assumed_isolation_eur is not None and assumed_isolation_eur > break_even)
                else cheaper["code"] if (break_even is not None and assumed_isolation_eur is not None and assumed_isolation_eur < break_even)
                else None
            ),
        })

    result.update({
        "status": "dominant_option" if len(frontier) == 1 else "trade_off",
        "lowest_money_code": by_money["code"],
        "lowest_access_loss_code": by_access["code"],
        "pareto_codes": [r["code"] for r in frontier],
        "trade_offs": trade_offs,
    })
    if len(frontier) == 1:
        only = frontier[0]
        result["statement_en"] = (
            f"{only['label_en']} has the lowest non-isolation cost ({only['non_isolation_eur']:,} EUR) and the fewest "
            f"isolated person-days ({only['isolated_person_days']:,}); no isolation valuation is needed to rank it first."
        )
        result["statement_bg"] = (
            f"{only['label_bg']} има най-нисък разход без изолация ({only['non_isolation_eur']:,} €) и най-малко "
            f"човеко-дни изолация ({only['isolated_person_days']:,}); не е нужна парична оценка на изолацията."
        )
        return result

    parts_en = [
        f"Lowest non-isolation cost: {by_money['label_en']} ({by_money['non_isolation_eur']:,} EUR, "
        f"{by_money['isolated_person_days']:,} isolated person-days)."
    ]
    parts_bg = [
        f"Най-нисък разход без изолация: {by_money['label_bg']} ({by_money['non_isolation_eur']:,} €, "
        f"{by_money['isolated_person_days']:,} човеко-дни изолация)."
    ]
    labels = {r["code"]: r for r in rows}
    for t in trade_offs:
        to = labels[t["to_code"]]
        frm = labels[t["from_code"]]
        rate = t["break_even_isolation_eur_per_person_day"]
        rate_en = f"{rate:,.2f} EUR" if rate is not None else "an undetermined value"
        rate_bg = f"{rate:,.2f} €" if rate is not None else "неопределена стойност"
        parts_en.append(
            f"{to['label_en']} avoids {t['avoided_isolated_person_days']:,} isolated person-days for "
            f"+{t['extra_non_isolation_eur']:,} EUR versus {frm['label_en']}; monetary break-even isolation rate: {rate_en} per person-day."
        )
        parts_bg.append(
            f"{to['label_bg']} избягва {t['avoided_isolated_person_days']:,} човеко-дни изолация срещу "
            f"+{t['extra_non_isolation_eur']:,} € спрямо {frm['label_bg']}; паричен праг на равностойност: {rate_bg} на човеко-ден."
        )
    parts_en.append("Access requirements remain a separate decision; this monetary threshold is not a safety recommendation.")
    parts_bg.append("Изискванията за достъп остават отделно решение; паричният праг не е препоръка за безопасност.")
    if assumed_isolation_eur is not None:
        parts_en.append(f"Current assumption: {assumed_isolation_eur:,.2f} EUR per person-day.")
        parts_bg.append(f"Текущо допускане: {assumed_isolation_eur:,.2f} € на човеко-ден.")
    if threshold_days is not None and depletion_mult > 1.0:
        parts_en.append(f"Break-even values are base rates before the x{depletion_mult:g} uplift after day {threshold_days:g}.")
        parts_bg.append(f"Праговете са базови ставки преди увеличението x{depletion_mult:g} след ден {threshold_days:g}.")
    result["statement_en"] = " ".join(parts_en)
    result["statement_bg"] = " ".join(parts_bg)
    return result


# (input, factor band, label EN, label BG, unit EN, unit BG); bands match the Monte Carlo team bands.
_STRESS_PARAMS: tuple[tuple[str, tuple[float, float], str, str, str, str], ...] = (
    ("value_of_time_eur", (0.80, 1.20), "Value of time", "Стойност на времето", "EUR/person-hour", "€/човекочас"),
    ("daily_isolation_eur_per_person", (0.80, 1.20), "Isolation cost", "Разход за изолация", "EUR/person-day", "€/човеко-ден"),
    ("emergency_logistics_eur_per_person_day", (0.80, 1.20), "Relief logistics cost", "Разход за спешна логистика", "EUR/person-day", "€/човеко-ден"),
    ("journeys_a", assumptions.TRAFFIC_FACTOR_BOUNDS, "Road A daily traffic", "Дневен трафик по Път А", "vehicles/day", "автомобила/ден"),
    ("occupancy", assumptions.OCCUPANCY_JITTER_BOUNDS, "Vehicle occupancy", "Заетост на автомобилите", "people/vehicle", "души/автомобил"),
    ("seasonal_multiplier", assumptions.POPULATION_FACTOR_BOUNDS, "Seasonal population multiplier", "Сезонен множител на населението", "x", "x"),
    ("repair_days_a", assumptions.DURATION_FACTOR_BOUNDS, "Road A repair duration", "Продължителност на ремонта на Път А", "days", "дни"),
    ("repair_days_b", assumptions.DURATION_FACTOR_BOUNDS, "Road B repair duration", "Продължителност на ремонта на Път Б", "days", "дни"),
    ("bypass_days_b", assumptions.DURATION_FACTOR_BOUNDS, "Days until the 4x4 bypass opens", "Дни до отваряне на 4×4 обхода", "days", "дни"),
    ("bypass_setup_eur", (0.85, 1.25), "Bypass setup cost", "Разход за изграждане на обхода", "EUR", "€"),
)


# Assumptions that plausibly move together: one appraisal price level, one tourist season, one set of
# weather and contractor conditions. Linked draws give every member of a group the same band quantile.
_STRESS_LINK_GROUPS: tuple[tuple[str, tuple[str, ...], str, str], ...] = (
    ("valuation", ("value_of_time_eur", "daily_isolation_eur_per_person", "emergency_logistics_eur_per_person_day"),
     "valuation rates at one price level", "ставки за оценка при едно ценово равнище"),
    ("season", ("journeys_a", "seasonal_multiplier"),
     "seasonal traffic and population", "сезонен трафик и население"),
    ("works", ("repair_days_a", "repair_days_b", "bypass_days_b"),
     "works durations under the same weather and contractors", "срокове на работите при едно и също време и изпълнители"),
)


def _triangular_at(u: float, low: float, high: float, mode: float) -> float:
    """Inverse CDF of the triangular distribution, so linked inputs can share one quantile."""
    if high <= low:
        return low
    split = (mode - low) / (high - low)
    if u < split:
        return low + math.sqrt(u * (high - low) * (mode - low))
    return high - math.sqrt((1.0 - u) * (high - low) * (high - mode))


def _stress_value_text(v: float) -> str:
    return f"{v:,.0f}" if abs(v - round(v)) < 1e-9 else f"{v:,.2f}"


_SWITCH_MAX_ITER = 10


def _switch_round(v: float) -> float:
    """Three significant digits, but never coarser than whole units."""
    if v == 0:
        return 0.0
    return round(v, max(0, 2 - int(math.floor(math.log10(abs(v))))))


def _option_advantage(res: dict[str, Any], base_code: str) -> tuple[float | None, str | None]:
    """Cheapest rival's comprehensive EUR minus the base option's, and that rival; positive means the base still wins."""
    vals: dict[str, float] = {}
    for o in res.get("options") or []:
        if o.get("option") in (1, 2, 3) and o.get("available"):
            v = (o.get("science_indirect_breakdown") or {}).get("comprehensive_indirect_eur")
            if v is not None:
                vals[o["code"]] = float(v)
    if base_code not in vals or len(vals) < 2:
        return None, None
    rival = min((c for c in vals if c != base_code), key=lambda c: (vals[c], c))
    return vals[rival] - vals[base_code], rival


def _locate_switch(
    probe: Any, base_val: float, g_base: float, points: list[tuple[float, float | None, str | None]], tol: float,
) -> dict[str, Any]:
    """Find where the base option stops being cheapest, moving from the base value through the given points.

    `points` are evaluated (value, advantage, rival) tuples ordered outward from the base. The first point with a
    non-positive advantage brackets the switch, which is then located by Illinois false-position search.
    """
    prev_v, prev_g = base_val, g_base
    for v, g, rival in points:
        if g is None:
            return {"status": "not_tested"}
        if g > 0:
            prev_v, prev_g = v, g
            continue
        a, ga, b, gb, rb = prev_v, prev_g, v, g, rival
        last = 0
        for _ in range(_SWITCH_MAX_ITER):
            if abs(b - a) <= tol or gb == ga:
                break
            c = b - gb * (b - a) / (gb - ga)
            gc, rc = probe(c)
            if gc is None:
                break
            if gc > 0:
                a, ga = c, gc
                if last == 1:
                    gb /= 2
                last = 1
            else:
                b, gb, rb = c, gc, rc
                if last == -1:
                    ga /= 2
                last = -1
        x = b if gb == ga else b - gb * (b - a) / (gb - ga)
        lo_x, hi_x = min(a, b), max(a, b)
        x = min(hi_x, max(lo_x, x))
        return {"status": "found", "value": _switch_round(x), "winner_code": rb}
    return {"status": "none_to_limit"}


def _ranking_stress_test(
    base_args: dict[str, Any],
    base_code: str | None,
    base_status: str,
    bypass_available: bool,
    corridor: dict[str, Any] | None,
    tie_tolerance_eur: float,
) -> dict[str, Any]:
    """Screen which single assumption, moved to the edge of its uncertainty band, reverses the ranking.

    Inputs move one at a time to the low/high edge of the same team bands the Monte Carlo samples, clamped to
    validated input ranges, while every other input stays at its base value. Joint variation is covered by
    _joint_stress_test; this test names reversing conditions and is not a probability.
    """
    result: dict[str, Any] = {
        "method": "one_at_a_time_band_endpoints",
        "method_en": (
            "Each assumption is moved alone to the low and high edge of its team uncertainty band (the bands used by the "
            "Monte Carlo), clamped to valid input ranges; this screens for reversing conditions and is not a probability."
        ),
        "method_bg": (
            "Всяко допускане се премества самостоятелно до долната и горната граница на диапазона си на несигурност "
            "(същите диапазони като в Монте Карло), в рамките на валидните входни стойности; това открива условия за "
            "обръщане на класирането и не е вероятност."
        ),
        "base_winner_code": base_code,
        "switching_method_en": (
            "Switching value: with all other inputs at base, the value at which the base option stops being lowest, "
            "located by bracketing between the base, the band edge and the valid input limit, then false-position "
            "search. 'None in valid range' means the ranking held at the band edge and at the limit; it does not prove "
            "that no change occurs in between."
        ),
        "switching_method_bg": (
            "Праг на обръщане: при всички останали входни данни на базово ниво, стойността, при която базовият вариант "
            "престава да е с най-нисък разход; намира се чрез ограждане между базата, границата на диапазона и "
            "валидната входна граница, след което с метода на хордите. „Няма във валидния диапазон“ означава, че "
            "класирането се запазва на границата на диапазона и на валидната граница; това не доказва, че няма промяна "
            "между тях."
        ),
        "switching_values": [],
        "critical_switch": None,
        "status": "not_applicable",
        "tested_endpoints": 0,
        "held_endpoints": 0,
        "tie_endpoints": 0,
        "reversals": [],
        "closest_margin": None,
        "rows": [],
        "statement_en": "Stress test not run: the base comparison has no single lower-cost option.",
        "statement_bg": "Стрес тестът не е изпълнен: базовото сравнение няма единствен вариант с по-нисък разход.",
    }
    if base_status != "conditional_comparison" or base_code is None:
        return result

    reversals: list[dict[str, Any]] = []
    ties: list[dict[str, Any]] = []
    switches: list[dict[str, Any]] = []
    closest: dict[str, Any] | None = None
    tested = held = 0

    def _probe(name: str, v: float) -> tuple[float | None, str | None]:
        try:
            res = compare_repair_options(**{**base_args, name: v}, mc_draws=0, _stress=False, _corridor=corridor)
        except ValueError:
            return None, None
        if res["comparison"]["status"] not in ("conditional_comparison", "tie"):
            return None, None
        return _option_advantage(res, base_code)

    try:
        g_base, _ = _option_advantage(
            compare_repair_options(**base_args, mc_draws=0, _stress=False, _corridor=corridor), base_code,
        )
    except ValueError:
        g_base = None
    if g_base is not None and g_base <= 0:
        g_base = None

    for name, band, label_en, label_bg, unit_en, unit_bg in _STRESS_PARAMS:
        base_val = base_args.get(name)
        if base_val is None:
            continue
        if name in ("bypass_days_b", "bypass_setup_eur") and not bypass_available:
            continue
        if name == "bypass_setup_eur" and base_val <= 0:
            continue
        spec = assumptions.INPUT_BOUNDS[name]
        lo, hi = float(spec["min"]), float(spec["max"])
        if name == "bypass_days_b" and base_args.get("repair_days_b") is not None:
            hi = min(hi, float(base_args["repair_days_b"]))
        if name == "repair_days_b" and base_args.get("bypass_days_b") is not None:
            lo = max(lo, float(base_args["bypass_days_b"]))
        row: dict[str, Any] = {
            "parameter": name, "label_en": label_en, "label_bg": label_bg, "unit_en": unit_en, "unit_bg": unit_bg,
            "base_value": base_val, "factor_band": list(band),
        }
        band_pts: dict[str, tuple[float, float | None, str | None]] = {}
        for side, factor in (("low", band[0]), ("high", band[1])):
            val = round(min(hi, max(lo, float(base_val) * factor)), 4)
            end: dict[str, Any] = {"value": val, "winner_code": None, "margin_eur": None, "outcome": "not_tested"}
            row[side] = end
            if abs(val - float(base_val)) < 1e-9:
                continue
            band_pts[side] = (val, None, None)
            try:
                res = compare_repair_options(**{**base_args, name: val}, mc_draws=0, _stress=False, _corridor=corridor)
            except ValueError:
                continue
            comp = res["comparison"]
            if comp["status"] not in ("conditional_comparison", "tie"):
                continue
            band_pts[side] = (val, *_option_advantage(res, base_code))
            tested += 1
            end["margin_eur"] = comp["difference_vs_runner_up_eur"]
            hit = {
                "parameter": name, "side": side, "value": val, "label_en": label_en, "label_bg": label_bg,
                "unit_en": unit_en, "unit_bg": unit_bg, "margin_eur": end["margin_eur"],
            }
            if comp["status"] == "tie":
                end["outcome"] = "tie"
                ties.append(hit)
            elif comp["lower_cost_code"] == base_code:
                end["outcome"] = "holds"
                end["winner_code"] = base_code
                held += 1
                if end["margin_eur"] is not None and (closest is None or end["margin_eur"] < closest["margin_eur"]):
                    closest = hit
            else:
                end["outcome"] = "reverses"
                end["winner_code"] = comp["lower_cost_code"]
                reversals.append({**hit, "winner_code": comp["lower_cost_code"]})
        row["switching"] = {}
        lo_limit = lo + 0.01 if spec.get("exclusive_min") and lo <= float(spec["min"]) else lo
        for side, limit in (("low", lo_limit), ("high", hi)):
            if g_base is None:
                row["switching"][side] = {"status": "not_tested", "limit": limit}
                continue
            if abs(limit - float(base_val)) < 1e-9:
                row["switching"][side] = {"status": "at_limit", "limit": limit}
                continue
            points = [band_pts[side]] if side in band_pts else []
            if not points or (points[0][1] is not None and points[0][1] > 0 and abs(points[0][0] - limit) > 1e-9):
                points.append((limit, *_probe(name, limit)))
            sw = _locate_switch(
                lambda v, _n=name: _probe(_n, v), float(base_val), g_base, points, max(abs(float(base_val)), 1.0) * 1e-3,
            )
            sw["limit"] = limit
            if sw["status"] == "found":
                sw["change_pct"] = round((sw["value"] - float(base_val)) / float(base_val) * 100, 1) if base_val else None
                edge = row[side]["value"]
                sw["within_band"] = sw["value"] >= edge if side == "low" else sw["value"] <= edge
                switches.append({
                    "parameter": name, "side": side, "label_en": label_en, "label_bg": label_bg,
                    "unit_en": unit_en, "unit_bg": unit_bg, "base_value": base_val, **sw,
                })
            row["switching"][side] = sw
        result["rows"].append(row)

    switches.sort(key=lambda s: (abs(s["change_pct"]) if s["change_pct"] is not None else math.inf, s["parameter"], s["side"]))
    result["switching_values"] = switches
    result["critical_switch"] = switches[0] if switches else None
    result.update({
        "tested_endpoints": tested, "held_endpoints": held, "tie_endpoints": len(ties),
        "reversals": reversals, "closest_margin": closest,
        "status": "reverses" if reversals else "near_tie" if ties else "stable" if tested else "not_applicable",
    })
    if not tested:
        result["statement_en"] = "Stress test not run: no assumption could be moved within its valid range."
        result["statement_bg"] = "Стрес тестът не е изпълнен: нито едно допускане не може да се промени във валидния диапазон."
        return result
    w_en, w_bg = _DECISION_LABELS.get(base_code, (base_code, base_code))
    side_en = {"low": "low edge", "high": "high edge"}
    side_bg = {"low": "долна граница", "high": "горна граница"}
    if reversals:
        en_items = []
        bg_items = []
        for r in reversals:
            n_en, n_bg = _DECISION_LABELS.get(r["winner_code"], (r["winner_code"], r["winner_code"]))
            v = _stress_value_text(r["value"])
            en_items.append(f"{r['label_en']} {v} {r['unit_en']} → {n_en}")
            bg_items.append(f"{r['label_bg']} {v} {r['unit_bg']} → {n_bg}")
        result["statement_en"] = (
            f"{w_en} stays lowest at {held} of {tested} tested endpoints. The ranking reverses at: " + "; ".join(en_items) + "."
        )
        result["statement_bg"] = (
            f"{w_bg} остава с най-нисък разход в {held} от {tested} тествани крайни точки. Класирането се обръща при: "
            + "; ".join(bg_items) + "."
        )
    elif ties:
        en_items = [f"{t['label_en']} {_stress_value_text(t['value'])} {t['unit_en']}" for t in ties]
        bg_items = [f"{t['label_bg']} {_stress_value_text(t['value'])} {t['unit_bg']}" for t in ties]
        result["statement_en"] = (
            f"{w_en} is not beaten at any of {tested} tested endpoints, but the leading options tie within "
            f"{tie_tolerance_eur:g} EUR at: " + "; ".join(en_items) + "."
        )
        result["statement_bg"] = (
            f"{w_bg} не е изпреварен в нито една от {tested} тествани крайни точки, но водещите варианти са равни "
            f"(разлика до {tie_tolerance_eur:g} €) при: " + "; ".join(bg_items) + "."
        )
    else:
        result["statement_en"] = (
            f"{w_en} stays lowest at all {tested} tested endpoints when one assumption at a time moves to the edge of its "
            "uncertainty band."
        )
        result["statement_bg"] = (
            f"{w_bg} остава с най-нисък разход във всички {tested} тествани крайни точки при промяна на по едно "
            "допускане до границата на диапазона му на несигурност."
        )
    if closest is not None:
        v = _stress_value_text(closest["value"])
        result["statement_en"] += (
            f" Smallest remaining margin: {closest['margin_eur']:,} EUR ({closest['label_en']}, "
            f"{side_en[closest['side']]}: {v} {closest['unit_en']})."
        )
        result["statement_bg"] += (
            f" Най-малка запазена разлика: {closest['margin_eur']:,} € ({closest['label_bg']}, "
            f"{side_bg[closest['side']]}: {v} {closest['unit_bg']})."
        )
    crit = result["critical_switch"]
    if crit is not None:
        n_en, n_bg = _DECISION_LABELS.get(crit["winner_code"], (crit["winner_code"], crit["winner_code"]))
        v = _stress_value_text(crit["value"])
        pct = f" ({crit['change_pct']:+.0f}%)" if crit["change_pct"] is not None else ""
        dir_en, dir_bg = ("below", "под") if crit["side"] == "low" else ("above", "над")
        result["statement_en"] += (
            f" Smallest single change that alters the ranking: {crit['label_en']} {dir_en} {v} {crit['unit_en']}{pct} "
            f"makes {n_en} lowest."
        )
        result["statement_bg"] += (
            f" Най-малката самостоятелна промяна, която променя класирането: {crit['label_bg']} {dir_bg} {v} "
            f"{crit['unit_bg']}{pct} прави „{n_bg}“ с най-нисък разход."
        )
    elif g_base is not None:
        result["statement_en"] += " No single assumption changes the ranking at the tested points of its valid input range."
        result["statement_bg"] += (
            " Нито едно допускане самостоятелно не променя класирането в тестваните точки на валидния си входен диапазон."
        )
    return result


_JOINT_STRESS_MAX_DRAWS = 200


def _spearman(xs: list[float], ys: list[float]) -> float | None:
    """Spearman rank correlation with average ranks for ties; None when either series is constant."""
    n = len(xs)
    if n < 3:
        return None

    def _ranks(v: list[float]) -> list[float]:
        order = sorted(range(n), key=lambda i: v[i])
        r = [0.0] * n
        i = 0
        while i < n:
            j = i
            while j + 1 < n and v[order[j + 1]] == v[order[i]]:
                j += 1
            for k in range(i, j + 1):
                r[order[k]] = (i + j) / 2 + 1
            i = j + 1
        return r

    rx, ry = _ranks(xs), _ranks(ys)
    mx, my = sum(rx) / n, sum(ry) / n
    sxx = sum((a - mx) ** 2 for a in rx)
    syy = sum((b - my) ** 2 for b in ry)
    if sxx <= 0 or syy <= 0:
        return None
    return sum((a - mx) * (b - my) for a, b in zip(rx, ry)) / math.sqrt(sxx * syy)


def _stress_draw_run(
    params: list[dict[str, Any]],
    base_args: dict[str, Any],
    base_code: str,
    corridor: dict[str, Any] | None,
    n_draws: int,
    linked: bool,
) -> dict[str, Any]:
    """Draw every stressed input, re-run the comparison and tally winners, regret and the base option's margin.

    Both runs consume one uniform per input in the same order (common random numbers); a linked group reuses its
    first member's uniform, so differences between the runs come from the linking, not from different samples.
    """
    rng = random.Random(assumptions.MONTE_CARLO_SEED)
    group_of = {name: g for g, members, _, _ in _STRESS_LINK_GROUPS for name in members} if linked else {}
    drawn: dict[str, list[float]] = {p["parameter"]: [] for p in params}
    advantage: list[float] = []
    costs_by_code: dict[str, list[float]] = {}
    winners: dict[str, int] = {}
    held = tied = evaluated = 0
    for _ in range(n_draws):
        kw = dict(base_args)
        quantiles: dict[str, float] = {}
        for p in params:
            lo_f, hi_f = p["factor_band"]
            if not linked:
                factor = rng.triangular(lo_f, hi_f, 1.0)
            else:
                u = rng.random()
                group = group_of.get(p["parameter"])
                if group is not None:
                    u = quantiles.setdefault(group, u)
                factor = _triangular_at(u, lo_f, hi_f, 1.0)
            kw[p["parameter"]] = round(min(p["hi"], max(p["lo"], float(p["base_value"]) * factor)), 4)
        if kw.get("bypass_days_b") is not None and kw.get("repair_days_b") is not None:
            kw["bypass_days_b"] = min(kw["bypass_days_b"], kw["repair_days_b"])
        try:
            res = compare_repair_options(**kw, mc_draws=0, _stress=False, _corridor=corridor)
        except ValueError:
            continue
        comp = res["comparison"]
        if comp["status"] not in ("conditional_comparison", "tie"):
            continue
        vals: dict[str, float] = {}
        for o in res.get("options") or []:
            if o.get("option") in (1, 2, 3) and o.get("available"):
                v = (o.get("science_indirect_breakdown") or {}).get("comprehensive_indirect_eur")
                if v is not None:
                    vals[o["code"]] = float(v)
        if base_code not in vals or len(vals) < 2:
            continue
        evaluated += 1
        best = min(vals.values())
        for code, v in vals.items():
            costs_by_code.setdefault(code, []).append(v - best)
        advantage.append(min(v for c, v in vals.items() if c != base_code) - vals[base_code])
        for p in params:
            drawn[p["parameter"]].append(kw[p["parameter"]])
        if comp["status"] == "tie":
            tied += 1
        else:
            winners[comp["lower_cost_code"]] = winners.get(comp["lower_cost_code"], 0) + 1
            if comp["lower_cost_code"] == base_code:
                held += 1
    regret_rows = []
    for code, regrets in costs_by_code.items():
        if len(regrets) != evaluated:
            continue
        regret_rows.append({
            "code": code,
            "lowest_share": round(winners.get(code, 0) / evaluated, 3),
            "mean_regret_eur": _round_half_up(sum(regrets) / evaluated),
            "p50_regret_eur": _round_half_up(percentile(regrets, 50)),
            "p90_regret_eur": _round_half_up(percentile(regrets, 90)),
            "max_regret_eur": _round_half_up(max(regrets)),
        })
    regret_rows.sort(key=lambda r: (r["p90_regret_eur"], r["mean_regret_eur"], r["code"]))
    held_share = round(held / evaluated, 3) if evaluated else None
    return {
        "evaluated": evaluated, "held": held, "tied": tied, "winners": winners, "drawn": drawn,
        "advantage": advantage, "regret_rows": regret_rows, "held_share": held_share,
        "robust": regret_rows[0]["code"] if regret_rows else None,
        "status": None if not evaluated else "holds_in_all_draws" if held == evaluated
        else "changes_in_most_draws" if held_share < 0.5 else "changes_in_some_draws",
    }


def _joint_stress_test(
    base_args: dict[str, Any],
    base_code: str | None,
    base_status: str,
    bypass_available: bool,
    corridor: dict[str, Any] | None,
    draws: int,
) -> dict[str, Any]:
    """Re-run the full comparison with every stressed assumption drawn together inside its team band.

    Unlike win_probabilities, which rescales stored cost components with shared factors (value of time and the
    isolation rate move together, and both repair durations scale together), each draw here re-runs the engine with
    independent triangular draws, so trade-offs between those inputs can change the ranking. The draws describe the
    team bands; they are not calibrated probabilities. Regret is each option's comprehensive EUR minus the lowest
    option's in the same draw: the extra cost of having chosen that option if those inputs turn out to be true.
    """
    result: dict[str, Any] = {
        "method": "joint_band_draws_full_rerun",
        "method_en": (
            "All stressed assumptions are drawn together, independently and triangularly inside their team bands "
            "(mode at the base value, clamped to valid input ranges), and the full comparison is re-run for each draw. "
            "Regret is an option's cost minus the lowest cost in the same draw. Shares describe the uncalibrated team "
            "bands, not probabilities. The main draws assume the inputs are independent; 'linked' repeats them with "
            "related assumptions (valuation rates, season, works durations) sharing one position in their bands."
        ),
        "method_bg": (
            "Всички изследвани допускания се изтеглят едновременно, независимо и по триъгълно разпределение в рамките "
            "на диапазоните на екипа (с връх в базовата стойност и в границите на валидните входни стойности), като "
            "цялото сравнение се изчислява наново за всяко теглене. Съжалението е разходът на даден вариант минус "
            "най-ниският разход в същото теглене. Дяловете описват некалибрираните диапазони на екипа, а не "
            "вероятности. Основните тегления приемат, че входните данни са независими; „linked“ ги повтаря, като "
            "свързаните допускания (ставки за оценка, сезон, срокове на работите) заемат едно и също място в "
            "диапазоните си."
        ),
        "base_winner_code": base_code,
        "status": "not_applicable",
        "draws": 0,
        "evaluated": 0,
        "seed": assumptions.MONTE_CARLO_SEED,
        "parameters": [],
        "held_share": None,
        "tie_share": None,
        "winner_shares": {},
        "regret_by_option": [],
        "robust_code": None,
        "robust_matches_base": None,
        "drivers": [],
        "min_margin_eur": None,
        "linked": None,
        "statement_en": "Joint stress test not run: it needs a single lower-cost option and Monte Carlo draws.",
        "statement_bg": "Съвместният стрес тест не е изпълнен: нужни са единствен вариант с по-нисък разход и тегления Монте Карло.",
    }
    n_draws = min(int(draws or 0), _JOINT_STRESS_MAX_DRAWS)
    if base_status != "conditional_comparison" or base_code is None or n_draws <= 0:
        return result

    params: list[dict[str, Any]] = []
    for name, band, label_en, label_bg, unit_en, unit_bg in _STRESS_PARAMS:
        base_val = base_args.get(name)
        if base_val is None:
            continue
        if name in ("bypass_days_b", "bypass_setup_eur") and not bypass_available:
            continue
        if name == "bypass_setup_eur" and base_val <= 0:
            continue
        spec = assumptions.INPUT_BOUNDS[name]
        lo, hi = float(spec["min"]), float(spec["max"])
        if spec.get("exclusive_min"):
            lo += 0.01
        params.append({
            "parameter": name, "label_en": label_en, "label_bg": label_bg, "unit_en": unit_en, "unit_bg": unit_bg,
            "base_value": base_val, "factor_band": list(band), "lo": lo, "hi": hi,
        })
    if not params:
        return result

    run = _stress_draw_run(params, base_args, base_code, corridor, n_draws, linked=False)
    evaluated, held, tied, winners = run["evaluated"], run["held"], run["tied"], run["winners"]
    drawn, advantage, regret_rows = run["drawn"], run["advantage"], run["regret_rows"]
    result["draws"] = n_draws
    result["evaluated"] = evaluated
    result["parameters"] = [{k: p[k] for k in ("parameter", "label_en", "label_bg", "factor_band")} for p in params]
    if evaluated == 0:
        result["statement_en"] = "Joint stress test not run: no draw produced a valid comparison."
        result["statement_bg"] = "??????????? ????? ???? ?? ? ????????: ???? ???? ??????? ?? ???? ??????? ?????????."
        return result

    drivers = []
    for p in params:
        rho = _spearman(drawn[p["parameter"]], advantage)
        if rho is not None:
            drivers.append({
                "parameter": p["parameter"], "label_en": p["label_en"], "label_bg": p["label_bg"],
                "spearman_rho": round(rho, 2), "favours_base_when": "higher" if rho > 0 else "lower",
            })
    drivers.sort(key=lambda d: (-abs(d["spearman_rho"]), d["parameter"]))
    held_share = run["held_share"]
    robust = run["robust"]
    result.update({
        "held_share": held_share,
        "tie_share": round(tied / evaluated, 3),
        "winner_shares": {c: round(n / evaluated, 3) for c, n in sorted(winners.items())},
        "regret_by_option": regret_rows,
        "robust_code": robust,
        "robust_matches_base": robust == base_code if robust is not None else None,
        "drivers": drivers,
        "status": run["status"],
    })

    names = {p["parameter"] for p in params}
    groups = [
        {"group": g, "label_en": le, "label_bg": lb, "parameters": [m for m in members if m in names]}
        for g, members, le, lb in _STRESS_LINK_GROUPS
    ]
    groups = [g for g in groups if len(g["parameters"]) >= 2]
    lrun = _stress_draw_run(params, base_args, base_code, corridor, n_draws, linked=True) if groups else None
    linked: dict[str, Any] | None = None
    if lrun and lrun["evaluated"]:
        l_eval = lrun["evaluated"]
        linked = {
            "method": "comonotonic_groups",
            "groups": groups,
            "evaluated": l_eval,
            "held_share": lrun["held_share"],
            "tie_share": round(lrun["tied"] / l_eval, 3),
            "winner_shares": {c: round(n / l_eval, 3) for c, n in sorted(lrun["winners"].items())},
            "regret_by_option": lrun["regret_rows"],
            "robust_code": lrun["robust"],
            "robust_matches_base": lrun["robust"] == base_code if lrun["robust"] is not None else None,
            "min_margin_eur": _round_half_up(min(lrun["advantage"])),
            "status": lrun["status"],
        }
        linked["changes_conclusion"] = bool(
            lrun["robust"] != robust or (lrun["held_share"] >= 0.5) != (held_share >= 0.5)
        )
    result["linked"] = linked

    w_en, w_bg = _DECISION_LABELS.get(base_code, (base_code, base_code))
    pct = lambda s: f"{s * 100:.0f}%"  # noqa: E731
    k = len(params)
    en = (
        f"Joint stress test ({evaluated} draws, all {k} assumptions varied together inside their team bands): "
        f"{w_en} is lowest in {pct(held_share)} of draws"
    )
    bg = (
        f"Съвместен стрес тест ({evaluated} тегления, всички {k} допускания се променят едновременно в диапазоните "
        f"на екипа): „{w_bg}“ е с най-нисък разход в {pct(held_share)} от тегленията"
    )
    others = [(c, s) for c, s in result["winner_shares"].items() if c != base_code and s > 0]
    if others:
        en += "; otherwise " + ", ".join(f"{_DECISION_LABELS.get(c, (c, c))[0]} {pct(s)}" for c, s in others)
        bg += "; в останалите — " + ", ".join(f"„{_DECISION_LABELS.get(c, (c, c))[1]}“ {pct(s)}" for c, s in others)
    if tied:
        en += f"; tied in {pct(result['tie_share'])}"
        bg += f"; равенство в {pct(result['tie_share'])}"
    base_row = next((r for r in regret_rows if r["code"] == base_code), None)
    min_margin = _round_half_up(min(advantage))
    result["min_margin_eur"] = min_margin
    en += "."
    bg += "."
    if held == evaluated:
        en += f" Its smallest margin over the next option in any draw is {min_margin:,} EUR."
        bg += f" Най-малката му разлика спрямо следващия вариант в което и да е теглене е {min_margin:,} €."
    elif base_row is not None:
        en += (
            f" Choosing {w_en} costs at most {base_row['p90_regret_eur']:,} EUR more than the best option in 90% of draws "
            f"(mean {base_row['mean_regret_eur']:,} EUR)."
        )
        bg += (
            f" Изборът на „{w_bg}“ струва най-много {base_row['p90_regret_eur']:,} € повече от най-добрия вариант в 90% "
            f"от тегленията (средно {base_row['mean_regret_eur']:,} €)."
        )
    if robust is not None and robust != base_code:
        r_en, r_bg = _DECISION_LABELS.get(robust, (robust, robust))
        r_p90 = regret_rows[0]["p90_regret_eur"]
        en += f" {r_en} has a lower 90th-percentile regret ({r_p90:,} EUR) than the central-value leader."
        bg += (
            f" „{r_bg}“ има по-ниско съжаление при 90-ия процентил ({r_p90:,} €) от водещия вариант при "
            "базовите стойности."
        )
    elif robust is not None and held < evaluated:
        en += f" {w_en} also has the lowest 90th-percentile regret."
        bg += f" „{w_bg}“ има и най-ниското съжаление при 90-ия процентил."
    top = [d for d in drivers if abs(d["spearman_rho"]) >= 0.1][:2]
    if top and held < evaluated:
        en += " Most influential on the margin: " + ", ".join(f"{d['label_en']} (ρ {d['spearman_rho']:+.2f})" for d in top) + "."
        bg += " Най-голямо влияние върху разликата: " + ", ".join(f"{d['label_bg']} (ρ {d['spearman_rho']:+.2f})" for d in top) + "."
    if linked is not None:
        rl_en, rl_bg = _DECISION_LABELS.get(linked["robust_code"], (linked["robust_code"], linked["robust_code"]))
        same = linked["robust_code"] == base_code
        en += (
            f" When related assumptions move together ({'; '.join(g['label_en'] for g in groups)}), {w_en} is lowest "
            f"in {pct(linked['held_share'])} of draws and "
            + ("also has the lowest 90th-percentile regret." if same else f"{rl_en} has the lowest 90th-percentile regret.")
        )
        bg += (
            f" Когато свързаните допускания се променят заедно ({'; '.join(g['label_bg'] for g in groups)}), „{w_bg}“ е "
            f"с най-нисък разход в {pct(linked['held_share'])} от тегленията и "
            + ("има и най-ниското съжаление при 90-ия процентил." if same
               else f"„{rl_bg}“ има най-ниското съжаление при 90-ия процентил.")
        )
        if linked["changes_conclusion"]:
            en += " The conclusion depends on whether these assumptions move together; agree how they are related before relying on it."
            bg += " Изводът зависи от това дали тези допускания се променят заедно; съгласувайте връзката им, преди да разчитате на него."
        else:
            en += " Linking them does not change the conclusion."
            bg += " Свързването им не променя извода."
    en += " Shares describe the team bands, not calibrated probabilities."
    bg += " Дяловете описват диапазоните на екипа, а не калибрирани вероятности."
    result["statement_en"] = en
    result["statement_bg"] = bg
    return result


def _dynamic_corridor_inputs(region: str, crossing_a: str, crossing_b: str) -> dict[str, Any]:
    if crossing_a == crossing_b:
        raise ValueError("crossing_a and crossing_b must be distinct crossings.")
    net = network.load_region(region)
    if crossing_a not in net.crossings:
        raise ValueError(f"Unknown crossing_a '{crossing_a}' in region '{region}'.")
    if crossing_b not in net.crossings:
        raise ValueError(f"Unknown crossing_b '{crossing_b}' in region '{region}'.")
    dm_a = net.detour_metrics(net.closed_edges([crossing_a]))
    t1_nodes = [f["node"] for f in _facilities_by_tier(net).get("life_critical") or []]
    base_h = net.times(t1_nodes) if t1_nodes else {}
    edges_a = net.closed_edges([crossing_a])
    edges_b = net.closed_edges([crossing_b])
    edges_ab = net.closed_edges([crossing_a, crossing_b])
    scen_a = net.times(t1_nodes, edges_a) if t1_nodes else {}
    scen_b = net.times(t1_nodes, edges_b) if t1_nodes else {}
    scen_ab = net.times(t1_nodes, edges_ab) if t1_nodes else {}
    setts = []
    iso_pop_a = iso_pop_b = iso_pop_ab = 0
    extra_joint_names = []
    for p in net.data["places"]:
        tb = base_h.get(p["node"])
        if tb is None:
            continue
        pop = int(p.get("population") or 0)
        ta = scen_a.get(p["node"])
        ts = scen_b.get(p["node"])
        tab = scen_ab.get(p["node"])
        if ta is None:
            iso_pop_a += pop
        if ts is None:
            iso_pop_b += pop
            setts.append({
                "id": str(p["name"]).lower().replace(" ", "_"),
                "name": p["name"],
                "name_bg": p["name"],
                "pop": pop,
                "base_min": round(tb, 1),
                "bypass_min": None,
                "lat": p["lat"],
                "lon": p["lon"],
                "dir": "right",
            })
        if tab is None:
            iso_pop_ab += pop
            if ta is not None and ts is not None:
                extra_joint_names.append(p["name"])
    detour_a_with_b = net.detour(crossing_a, edges_ab)
    joint_interaction = {
        "isolated_pop_a": iso_pop_a,
        "isolated_pop_b": iso_pop_b,
        "isolated_pop_joint_ab": iso_pop_ab,
        "synergy_extra_isolated_pop": max(0, iso_pop_ab - (iso_pop_a + iso_pop_b)),
        "additional_settlements_joint_ab": extra_joint_names,
        "detour_a_with_b_closed_min": round(detour_a_with_b, 1) if detour_a_with_b is not None else None,
    }
    return {
        "case_study": {
            "id": f"dynamic_{region}_{crossing_a}_{crossing_b}",
            "name": f"{region}: {crossing_a} vs {crossing_b}",
            "name_bg": f"{region}: {crossing_a} срещу {crossing_b}",
            "dynamic_from_network": True,
            "scope_note": f"Computed dynamically on '{region}' graph via shortest-path and A* detours.",
            "frozen_inputs": {
                "road_a_crossing": crossing_a,
                "road_b_crossing": crossing_b,
                "road_a_detour_min": dm_a["max_detour_min"],
                "road_a_detour_km": dm_a["max_detour_km"],
                "bypass_b_available": False,
                "base_isolated_population_b": iso_pop_b,
                "settlements": setts,
                "joint_closure_interaction": joint_interaction,
            },
        },
        "detour_min_a": dm_a["max_detour_min"],
        "detour_km_a": dm_a["max_detour_km"],
        "base_iso_pop_b": iso_pop_b,
        "settlements_raw": setts,
        "bypass_available": False,
        "joint_closure_interaction": joint_interaction,
    }


def compare_repair_options(
    journeys_a: float | None = 2500.0,
    occupancy: float | None = assumptions.DEFAULT_OCCUPANCY,
    seasonal_multiplier: float | None = assumptions.SEASONAL_MULTIPLIER_DEFAULT,
    value_of_time_eur: float | None = assumptions.DEFAULT_VALUE_OF_TIME_EUR,
    daily_isolation_eur_per_person: float | None = assumptions.DEFAULT_DAILY_ISOLATION_COST_EUR,
    repair_days_a: float | None = 3.0,
    repair_days_b: float | None = 6.0,
    bypass_days_b: float | None = 1.0,
    voc_eur_per_km: float | None = assumptions.DEFAULT_VEHICLE_OPERATING_COST_EUR_KM,
    co2_g_per_km: float | None = assumptions.DEFAULT_CO2_G_PER_VEH_KM,
    carbon_eur_per_tonne: float | None = assumptions.DEFAULT_CARBON_PRICE_EUR_PER_TONNE,
    emergency_logistics_eur_per_person_day: float | None = assumptions.DEFAULT_EMERGENCY_LOGISTICS_EUR_PER_PERSON_DAY,
    *,
    region: str | None = None,
    crossing_a: str | None = None,
    crossing_b: str | None = None,
    stock_depletion_threshold_days: float | None = None,
    stock_depletion_multiplier: float = 1.0,
    bypass_setup_eur: float = 0.0,
    mc_draws: int = 200,
    _stress: bool = True,
    _corridor: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compare Road A vs Road B repair sequences with conditional objective ranking.

    Without region/crossings it uses the frozen Tsarevo case study (X027/X045); with them it computes
    detour and isolation from that region's graph. Optional stock depletion raises the isolation cost
    after a threshold number of days, and bypass_setup_eur accounts for Option 3's extra intervention cost.
    """
    _validate_compare_args(
        journeys_a, occupancy, seasonal_multiplier, value_of_time_eur,
        daily_isolation_eur_per_person, repair_days_a, repair_days_b, bypass_days_b,
        voc_eur_per_km, co2_g_per_km, carbon_eur_per_tonne, emergency_logistics_eur_per_person_day,
    )
    assumptions.check_bound("stock_depletion_threshold_days", stock_depletion_threshold_days)
    assumptions.check_bound("stock_depletion_multiplier", stock_depletion_multiplier)
    assumptions.check_bound("bypass_setup_eur", bypass_setup_eur)
    assumptions.check_bound("mc_draws", mc_draws)

    region_clean = region.strip() if isinstance(region, str) else None
    if region is not None and not region_clean:
        raise ValueError("region must not be blank; provide a valid region with crossing_a and crossing_b, or omit all three for the default Tsarevo case study.")
    dynamic_mode = any(x is not None for x in (region_clean, crossing_a, crossing_b))
    data_gaps: list[str] = []
    data_gaps_bg: list[str] = []

    def _gap(en: str, bg: str) -> None:
        data_gaps.append(en)
        data_gaps_bg.append(bg)

    joint_interaction: dict[str, Any] | None = None
    corridor: dict[str, Any] | None = None
    if dynamic_mode:
        if region_clean and (not crossing_a or not crossing_b):
            raise ValueError(
                f"Region '{region_clean}' requires both crossing_a and crossing_b; "
                "cannot fall back to the frozen Tsarevo case-study fixture."
            )
        if not crossing_a or not crossing_b:
            raise ValueError("Provide both crossing_a and crossing_b for dynamic regional A/B comparison.")
        corridor = _corridor if _corridor is not None else _dynamic_corridor_inputs(region_clean or "burgas_south", crossing_a, crossing_b)
        detour_min_a = corridor["detour_min_a"]
        detour_km_a = corridor["detour_km_a"]
        base_iso_pop_b = corridor["base_iso_pop_b"]
        settlements_src = corridor["settlements_raw"]
        bypass_available = corridor["bypass_available"]
        case_study_meta = corridor["case_study"]
        joint_interaction = corridor["joint_closure_interaction"]
        if joint_interaction["synergy_extra_isolated_pop"] > 0:
            extra = joint_interaction["synergy_extra_isolated_pop"]
            _gap(
                f"Joint A+B closure isolates +{extra:,} extra residents "
                "beyond single-crossing totals; single-corridor comparison treats isolated population on B independently.",
                f"Едновременното затваряне на А+Б изолира още +{extra:,} жители извън сбора за отделните прелези; "
                "сравнението по коридори разглежда изолираното население по Б независимо.",
            )
        if detour_min_a is None:
            _gap(
                f"Crossing {crossing_a} is severed (no alternate route in extract); Road A detour cost is unknown, not zero.",
                f"Прелез {crossing_a} е прекъснат (няма алтернативен маршрут в извлечението); разходът за обход по Път А е неизвестен, не нула.",
            )
        if not bypass_available:
            region_label = region_clean or "burgas_south"
            _gap(
                f"No 4x4 interim bypass track extract evaluated for region '{region_label}'; "
                "Option 3 is not modelled (values withheld and excluded from ranking).",
                f"Няма оценено извлечение на временен 4×4 обход за регион '{region_label}'; "
                "Вариант 3 не е моделиран (стойностите са скрити и изключени от класирането).",
            )
    else:
        detour_min_a = _ROAD_A_DETOUR_MIN
        detour_km_a = _ROAD_A_DETOUR_KM
        base_iso_pop_b = _BASE_ISOLATED_POP_B
        settlements_src = _COMPARE_SETTLEMENTS
        bypass_available = True
        _gap(
            "case-study fixture, not computed from your inputs",
            "казус-образец с фиксирани мрежови входни данни, не е изчислен от вашата мрежа",
        )
        case_study_meta = {
            "id": "tsarevo_s1_x027_x045",
            "name": "Tsarevo, X027 & X045",
            "name_bg": "Царево, X027 и X045",
            "is_fixture": True,
            "dynamic_from_network": False,
            "scope_note": "Case-study inputs frozen from burgas_south_rezovo and burgas_south_4x4_tracks graph runs; supply region + crossing_a + crossing_b to compute dynamically.",
            "frozen_inputs": {
                "road_a_crossing": "X027",
                "road_b_crossing": "X045",
                "road_a_detour_min": _ROAD_A_DETOUR_MIN,
                "road_a_detour_km": _ROAD_A_DETOUR_KM,
                "bypass_b_base_person_hours_per_day": _BYPASS_B_BASE_PH_DAY,
                "bypass_b_detour_min": _BYPASS_B_DETOUR_MIN,
                "bypass_b_detour_km": _BYPASS_B_DETOUR_KM,
                "bypass_b_reference_daily_vehicles": _BYPASS_B_DAILY_VEHICLES,
                "base_isolated_population_b": _BASE_ISOLATED_POP_B,
                "settlements": [dict(s) for s in _COMPARE_SETTLEMENTS],
            },
        }

    required_map = {
        "journeys_a": journeys_a,
        "occupancy": occupancy,
        "seasonal_multiplier": seasonal_multiplier,
        "value_of_time_eur": value_of_time_eur,
        "daily_isolation_eur_per_person": daily_isolation_eur_per_person,
        "repair_days_a": repair_days_a,
        "repair_days_b": repair_days_b,
        "bypass_days_b": bypass_days_b,
        "voc_eur_per_km": voc_eur_per_km,
        "co2_g_per_km": co2_g_per_km,
        "carbon_eur_per_tonne": carbon_eur_per_tonne,
        "emergency_logistics_eur_per_person_day": emergency_logistics_eur_per_person_day,
    }
    missing_fields = [k for k, v in required_map.items() if v is None]
    if missing_fields:
        _gap(
            f"Missing required input(s) for conditional option comparison: {', '.join(missing_fields)}.",
            f"Липсващи задължителни входни данни за условното сравнение: {', '.join(missing_fields)}.",
        )

    horizon_days = (repair_days_a + repair_days_b) if (repair_days_a is not None and repair_days_b is not None) else None
    scaled_pop_b = _round_half_up(base_iso_pop_b * seasonal_multiplier) if seasonal_multiplier is not None else None

    c1_a_ph_day = (
        _round_half_up(journeys_a * occupancy * (detour_min_a / 60.0))
        if (journeys_a is not None and occupancy is not None and detour_min_a is not None)
        else None
    )
    c1_a_eur_day = _round_half_up(c1_a_ph_day * value_of_time_eur) if (c1_a_ph_day is not None and value_of_time_eur is not None) else None
    c3_b_ph_day = (scaled_pop_b * 24) if scaled_pop_b is not None else None
    iso_b_eur_day = _round_half_up(scaled_pop_b * daily_isolation_eur_per_person) if (
        scaled_pop_b is not None and daily_isolation_eur_per_person is not None
    ) else None
    c1_b_bypass_ph_day = (
        _round_half_up(_BYPASS_B_BASE_PH_DAY * (journeys_a / _REFERENCE_JOURNEYS_A) * (occupancy / _REFERENCE_OCCUPANCY))
        if (bypass_available and journeys_a is not None and occupancy is not None)
        else (0 if not bypass_available else None)
    )
    c1_b_bypass_eur_day = (
        _round_half_up(c1_b_bypass_ph_day * value_of_time_eur)
        if (c1_b_bypass_ph_day is not None and value_of_time_eur is not None)
        else None
    )
    veh_km_a_day = (journeys_a * detour_km_a) if (journeys_a is not None and detour_km_a is not None) else None
    veh_km_bypass_day = (_BYPASS_B_DAILY_VEHICLES * (journeys_a / _REFERENCE_JOURNEYS_A) * _BYPASS_B_DETOUR_KM) if (bypass_available and journeys_a is not None) else (0.0 if not bypass_available else None)

    def _calc(a_days: float | None, cut_days: float | None, byp_days: float | None, setup_eur: float = 0.0) -> dict[str, Any]:
        c1_ph = (
            _round_half_up(c1_a_ph_day * a_days) + _round_half_up(c1_b_bypass_ph_day * byp_days)
            if (c1_a_ph_day is not None and c1_b_bypass_ph_day is not None and a_days is not None and byp_days is not None)
            else None
        )
        c1_eur = _round_half_up(c1_ph * value_of_time_eur) if (c1_ph is not None and value_of_time_eur is not None) else None
        c3_ph = _round_half_up(c3_b_ph_day * cut_days) if (c3_b_ph_day is not None and cut_days is not None) else None
        iso_eur = _round_half_up(iso_b_eur_day * cut_days) if (iso_b_eur_day is not None and cut_days is not None) else None
        stock_eur = 0
        if (
            stock_depletion_threshold_days is not None
            and stock_depletion_multiplier > 1.0
            and cut_days is not None
            and iso_b_eur_day is not None
        ):
            excess_d = max(0.0, cut_days - stock_depletion_threshold_days)
            stock_eur = _round_half_up(iso_b_eur_day * excess_d * (stock_depletion_multiplier - 1.0))
        tot_eur = (c1_eur + iso_eur) if (c1_eur is not None and iso_eur is not None) else None
        vkm = (
            _round_half_up(veh_km_a_day * a_days) + _round_half_up(veh_km_bypass_day * byp_days)
            if (veh_km_a_day is not None and veh_km_bypass_day is not None and a_days is not None and byp_days is not None)
            else None
        )
        sb = _science_breakdown(
            c1_eur, iso_eur, cut_days, scaled_pop_b, vkm,
            voc_eur_per_km, co2_g_per_km, carbon_eur_per_tonne, emergency_logistics_eur_per_person_day,
            stock_depletion_surcharge_eur=stock_eur,
            bypass_setup_eur=setup_eur,
        )
        return {"c1_ph": c1_ph, "c1_eur": c1_eur, "c3_ph": c3_ph, "iso_eur": iso_eur, "tot_eur": tot_eur, "vkm": vkm, "sb": sb}

    def _sub(a: int | float | None, b: int | float | None) -> int | float | None:
        return (a - b) if (a is not None and b is not None) else None

    def _daily_cumulative_timeline(
        a_days: float | None,
        cut_days: float | None,
        byp_days: float | None,
        setup_eur: float,
        comp_eur: int | None,
        byp_start: float | None = 0.0,
    ) -> list[dict[str, int]]:
        if (
            comp_eur is None
            or horizon_days is None
            or a_days is None
            or cut_days is None
            or byp_days is None
            or byp_start is None
            or c1_a_ph_day is None
            or c1_b_bypass_ph_day is None
            or veh_km_a_day is None
            or veh_km_bypass_day is None
            or scaled_pop_b is None
            or value_of_time_eur is None
            or voc_eur_per_km is None
            or co2_g_per_km is None
            or carbon_eur_per_tonne is None
            or daily_isolation_eur_per_person is None
            or emergency_logistics_eur_per_person_day is None
            or iso_b_eur_day is None
        ):
            return []
        per_km_eur = voc_eur_per_km + (co2_g_per_km / 1_000_000.0) * carbon_eur_per_tonne
        rate_a = c1_a_ph_day * value_of_time_eur + veh_km_a_day * per_km_eur
        rate_byp = c1_b_bypass_ph_day * value_of_time_eur + veh_km_bypass_day * per_km_eur
        rate_cut = scaled_pop_b * (daily_isolation_eur_per_person + emergency_logistics_eur_per_person_day)
        thresh = stock_depletion_threshold_days
        has_depletion = thresh is not None and stock_depletion_multiplier > 1.0
        # The bypass carries B traffic only after commissioning, so the schedule can outlast A+B.
        byp_end = byp_start + byp_days if byp_days > 0 else 0.0
        total_days = max(1, math.ceil(max(horizon_days, a_days, cut_days, byp_end)))

        def _overlap(start: float, end: float, d: int) -> float:
            return max(0.0, min(float(d), end) - max(float(d - 1), start))

        cum = float(_round_half_up(setup_eur))
        out = [{"day": 0, "cumulative_eur": min(comp_eur, int(cum))}]
        for d in range(1, total_days + 1):
            frac_a = _overlap(0.0, a_days, d)
            frac_cut = _overlap(0.0, cut_days, d)
            frac_byp = _overlap(byp_start, byp_end, d)
            day_loss = frac_a * rate_a + frac_cut * rate_cut + frac_byp * rate_byp
            if has_depletion and thresh is not None:
                excess_frac = max(0.0, min(float(d), cut_days) - max(float(d - 1), thresh))
                day_loss += excess_frac * iso_b_eur_day * (stock_depletion_multiplier - 1.0)
            cum += day_loss
            val = comp_eur if d == total_days else max(out[-1]["cumulative_eur"], min(comp_eur, _round_half_up(cum)))
            out.append({"day": d, "cumulative_eur": val})
        return out

    o0 = _calc(horizon_days, horizon_days, 0.0 if horizon_days is not None else None)
    o1 = _calc(repair_days_a, horizon_days, 0.0 if repair_days_a is not None else None)
    o2 = _calc(horizon_days, repair_days_b, 0.0 if horizon_days is not None else None)
    opt3_a_days = (bypass_days_b + repair_days_a) if (bypass_days_b is not None and repair_days_a is not None) else None
    # one crew: bypass B, then repair A, then repair B; the bypass carries B's traffic until B is repaired
    opt3_bypass_days = horizon_days
    o3 = _calc(opt3_a_days, bypass_days_b, opt3_bypass_days, setup_eur=bypass_setup_eur)

    saved_iso_opt2 = _sub(o0["c3_ph"], o2["c3_ph"])
    saved_iso_opt3 = _sub(o0["c3_ph"], o3["c3_ph"])
    avoided_c3_pct_opt3 = _round_half_up((saved_iso_opt3 / o0["c3_ph"]) * 100) if (saved_iso_opt3 is not None and o0["c3_ph"]) else None
    opt3_pct_en = f"-{avoided_c3_pct_opt3}% iso; " if avoided_c3_pct_opt3 is not None else ""
    opt3_pct_bg = f"-{avoided_c3_pct_opt3}% изол.; " if avoided_c3_pct_opt3 is not None else ""
    extra_iso_opt1_vs_opt2_eur = _sub(o1["iso_eur"], o2["iso_eur"])
    extra_detour_opt2_vs_opt1_eur = _sub(o2["c1_eur"], o1["c1_eur"])
    extra_detour_opt2_vs_opt1_ph = _sub(o2["c1_ph"], o1["c1_ph"])
    extra_iso_opt1_vs_opt2_ph = _sub(o1["c3_ph"], o2["c3_ph"])
    opt3_saved_vs_opt1 = _sub(o1["tot_eur"], o3["tot_eur"])
    opt3_saved_vs_opt2 = _sub(o2["tot_eur"], o3["tot_eur"])
    comp_saved_3_v_1 = _sub(o1["sb"]["comprehensive_indirect_eur"], o3["sb"]["comprehensive_indirect_eur"])
    comp_saved_3_v_2 = _sub(o2["sb"]["comprehensive_indirect_eur"], o3["sb"]["comprehensive_indirect_eur"])
    sac_3_v_1_ph = _sub(o3["c1_ph"], o1["c1_ph"])
    sac_3_v_1_eur = _sub(o3["c1_eur"], o1["c1_eur"])
    co2_diff_2_v_3 = _sub(o2["sb"]["astar_co2_tonnes"], o3["sb"]["astar_co2_tonnes"])
    pop_str = f"{scaled_pop_b:,}" if scaled_pop_b is not None else "unknown"
    h_str = f"{horizon_days:g}" if horizon_days is not None else "?"
    a_str = f"{repair_days_a:g}" if repair_days_a is not None else "?"
    b_str = f"{repair_days_b:g}" if repair_days_b is not None else "?"
    byp_str = f"{bypass_days_b:g}" if bypass_days_b is not None else "?"

    options = [
        {
            "option": 0,
            "code": "no_action",
            "name": f"0. No action ({h_str} d)",
            "name_bg": f"0. Без действие ({h_str}д)",
            "hospital_cut_days": horizon_days,
            "days_bg": f"{h_str} дни" if horizon_days is not None else "неизв.",
            "days_en": f"{h_str} d" if horizon_days is not None else "Unknown",
            "road_a_closed_days": horizon_days,
            "bypass_b_active_days": 0.0,
            "c1_detour_person_hours": o0["c1_ph"],
            "c1_detour_eur": o0["c1_eur"],
            "c3_isolation_person_hours": o0["c3_ph"],
            "isolation_economic_eur": o0["iso_eur"],
            "total_indirect_eur": o0["tot_eur"],
            "science_indirect_breakdown": o0["sb"],
            "avoided_c3_person_hours": 0,
            "avoided_c3_pct": 0,
            "saved_vs_no_action_eur": 0,
            "opportunity_cost": {
                "gained": "None (status quo baseline)",
                "gained_bg": "Няма (пълно спиране на А и Б).",
                "sacrificed": "Full horizon disruption on both corridors",
                "sacrificed_bg": "Максимални загуби по А и Б.",
                "short_en": "Baseline risk",
                "short_bg": "Базов риск",
                "eur_delta_vs_opt1": _sub(o0["tot_eur"], o1["tot_eur"]),
            },
        },
        {
            "option": 1,
            "code": "first_a",
            "name": f"1. First A ({a_str}d), then B ({b_str}d)",
            "name_bg": f"1. Първо А ({a_str}д), после Б ({b_str}д)",
            "hospital_cut_days": horizon_days,
            "days_bg": f"{h_str} дни" if horizon_days is not None else "неизв.",
            "days_en": f"{h_str} d" if horizon_days is not None else "Unknown",
            "road_a_closed_days": repair_days_a,
            "bypass_b_active_days": 0.0,
            "c1_detour_person_hours": o1["c1_ph"],
            "c1_detour_eur": o1["c1_eur"],
            "c3_isolation_person_hours": o1["c3_ph"],
            "isolation_economic_eur": o1["iso_eur"],
            "total_indirect_eur": o1["tot_eur"],
            "science_indirect_breakdown": o1["sb"],
            "avoided_c3_person_hours": 0,
            "avoided_c3_pct": 0,
            "saved_vs_no_action_eur": _sub(o0["tot_eur"], o1["tot_eur"]),
            "opportunity_cost": {
                "gained_on_a_days": repair_days_b,
                "gained_detour_person_hours": extra_detour_opt2_vs_opt1_ph,
                "gained_detour_eur": extra_detour_opt2_vs_opt1_eur,
                "gained": (
                    f"Saves {b_str}d Road A detours (-{extra_detour_opt2_vs_opt1_ph:,} p-h = -{extra_detour_opt2_vs_opt1_eur:,} EUR)."
                    if extra_detour_opt2_vs_opt1_eur is not None else "Reopens Road A earlier (detour EUR unknown)."
                ),
                "gained_bg": (
                    f"Пести {b_str} дни обходи по А (-{extra_detour_opt2_vs_opt1_ph:,} ч.ч. = -{extra_detour_opt2_vs_opt1_eur:,} €)."
                    if extra_detour_opt2_vs_opt1_eur is not None else "Отваря Път А по-рано (обходи неизвестни)."
                ),
                "sacrificed_on_b_days": _sub(horizon_days, repair_days_b),
                "sacrificed_c3_person_hours": extra_iso_opt1_vs_opt2_ph,
                "sacrificed_isolation_eur": extra_iso_opt1_vs_opt2_eur,
                "sacrificed": (
                    f"Loses +{a_str}d isolation on B (+{extra_iso_opt1_vs_opt2_ph:,} hospital-cut p-h & +{extra_iso_opt1_vs_opt2_eur:,} EUR isolation cost)."
                    if extra_iso_opt1_vs_opt2_eur is not None else "Road B remains isolated for the full horizon (isolation cost unknown)."
                ),
                "sacrificed_bg": (
                    f"Губи +{a_str} дни пълна изолация по Б (+{extra_iso_opt1_vs_opt2_ph:,} ч.ч. без болница и +{extra_iso_opt1_vs_opt2_eur:,} €)."
                    if extra_iso_opt1_vs_opt2_eur is not None else "Път Б остава отрязан за целия период (разходът е неизвестен)."
                ),
                "short_en": (
                    f"+{a_str}d cut off (+{extra_iso_opt1_vs_opt2_eur / 1000:.1f}k EUR)"
                    if extra_iso_opt1_vs_opt2_eur is not None else f"+{a_str}d cut off (unknown EUR)"
                ),
                "short_bg": (
                    f"+{a_str}д изолация (+{extra_iso_opt1_vs_opt2_eur / 1000:.1f} хил. €)"
                    if extra_iso_opt1_vs_opt2_eur is not None else f"+{a_str}д изолация (неизв. €)"
                ),
                "summary": (
                    f"+{a_str}d extra isolation on Road B (+{extra_iso_opt1_vs_opt2_eur:,} EUR; +{extra_iso_opt1_vs_opt2_ph:,} hospital-cut p-h)"
                    if extra_iso_opt1_vs_opt2_eur is not None else "Insufficient data for Road B isolation comparison"
                ),
                "banner_en": (
                    f"Option 1 (First A): Conditional comprehensive cost "
                    f"{o1['sb']['comprehensive_indirect_eur']:,} EUR; {pop_str} residents cut off {h_str}d."
                    if o1["sb"]["comprehensive_indirect_eur"] is not None
                    else f"Option 1 (First A): Insufficient data; {pop_str} residents cut off {h_str}d."
                ),
                "banner_bg": (
                    f"Вариант 1 (Първо А): Моделиран пълен разход "
                    f"{o1['sb']['comprehensive_indirect_eur']:,} €; {pop_str} жители без болница {h_str}д."
                    if o1["sb"]["comprehensive_indirect_eur"] is not None
                    else f"Вариант 1 (Първо А): Недостатъчни данни; {pop_str} жители без болница {h_str}д."
                ),
            },
        },
        {
            "option": 2,
            "code": "first_b",
            "name": f"2. First B ({b_str}d), then A ({a_str}d)",
            "name_bg": f"2. Първо Б ({b_str}д), после А ({a_str}д)",
            "hospital_cut_days": repair_days_b,
            "days_bg": f"{b_str} дни" if repair_days_b is not None else "неизв.",
            "days_en": f"{b_str} d" if repair_days_b is not None else "Unknown",
            "road_a_closed_days": horizon_days,
            "bypass_b_active_days": 0.0,
            "c1_detour_person_hours": o2["c1_ph"],
            "c1_detour_eur": o2["c1_eur"],
            "c3_isolation_person_hours": o2["c3_ph"],
            "isolation_economic_eur": o2["iso_eur"],
            "total_indirect_eur": o2["tot_eur"],
            "science_indirect_breakdown": o2["sb"],
            "avoided_c3_person_hours": saved_iso_opt2,
            "avoided_c3_pct": _round_half_up((saved_iso_opt2 / o0["c3_ph"]) * 100) if (saved_iso_opt2 is not None and o0["c3_ph"]) else None,
            "saved_vs_no_action_eur": _sub(o0["tot_eur"], o2["tot_eur"]),
            "opportunity_cost": {
                "gained_on_b_days": repair_days_a,
                "gained_c3_person_hours": saved_iso_opt2,
                "gained_isolation_eur": extra_iso_opt1_vs_opt2_eur,
                "gained": (
                    f"Cuts Road B isolation by {a_str} days (-{extra_iso_opt1_vs_opt2_ph:,} p-h, -{extra_iso_opt1_vs_opt2_eur:,} EUR)."
                    if extra_iso_opt1_vs_opt2_eur is not None else "Cuts Road B isolation (cost unknown)."
                ),
                "gained_bg": (
                    f"Съкращава изолацията по Б с {a_str} дни (-{extra_iso_opt1_vs_opt2_ph:,} ч.ч., -{extra_iso_opt1_vs_opt2_eur:,} €)."
                    if extra_iso_opt1_vs_opt2_eur is not None else "Съкращава изолацията по Б (разходът е неизвестен)."
                ),
                "sacrificed_on_a_days": repair_days_b,
                "sacrificed_detour_person_hours": extra_detour_opt2_vs_opt1_ph,
                "sacrificed_detour_eur": extra_detour_opt2_vs_opt1_eur,
                "sacrificed": (
                    f"Loses +{b_str}d Road A detours (+{extra_detour_opt2_vs_opt1_ph:,} p-h = +{extra_detour_opt2_vs_opt1_eur:,} EUR), while B waits {b_str}d."
                    if extra_detour_opt2_vs_opt1_eur is not None else f"Road A stays closed +{b_str}d (detour EUR unknown)."
                ),
                "sacrificed_bg": (
                    f"Губи +{b_str} дни обходи по Път А (+{extra_detour_opt2_vs_opt1_ph:,} ч.ч. = +{extra_detour_opt2_vs_opt1_eur:,} €), докато Б чака {b_str} дни."
                    if extra_detour_opt2_vs_opt1_eur is not None else f"Път А остава затворен +{b_str} дни (обходи неизвестни)."
                ),
                "short_en": (
                    f"+{b_str}d detours (+{extra_detour_opt2_vs_opt1_eur / 1000:.1f}k EUR)"
                    if extra_detour_opt2_vs_opt1_eur is not None else f"+{b_str}d detours (unknown EUR)"
                ),
                "short_bg": (
                    f"+{b_str}д обходи (+{extra_detour_opt2_vs_opt1_eur / 1000:.1f} хил. €)"
                    if extra_detour_opt2_vs_opt1_eur is not None else f"+{b_str}д обходи (неизв. €)"
                ),
                "summary": (
                    f"+{b_str}d extra Road A detours (+{extra_detour_opt2_vs_opt1_eur:,} EUR; +{extra_detour_opt2_vs_opt1_ph:,} detour p-h)"
                    if extra_detour_opt2_vs_opt1_eur is not None else "Insufficient data for Road A detour comparison"
                ),
                "banner_en": (
                    f"Option 2 (First B): Conditional comprehensive cost "
                    f"{o2['sb']['comprehensive_indirect_eur']:,} EUR; {pop_str} wait {b_str}d."
                    if o2["sb"]["comprehensive_indirect_eur"] is not None
                    else f"Option 2 (First B): Insufficient data; {pop_str} wait {b_str}d."
                ),
                "banner_bg": (
                    f"Вариант 2 (Първо Б): Моделиран пълен разход "
                    f"{o2['sb']['comprehensive_indirect_eur']:,} €; {pop_str} души чакат {b_str}д."
                    if o2["sb"]["comprehensive_indirect_eur"] is not None
                    else f"Вариант 2 (Първо Б): Недостатъчни данни; {pop_str} души чакат {b_str}д."
                ),
            },
        },
        {
            "option": 3,
            "code": "bypass_b_then_a",
            "name": f"3. Bypass B ({byp_str}d), then A ({a_str}d)",
            "name_bg": f"3. Обход Б ({byp_str}д), после А ({a_str}д)",
            "hospital_cut_days": bypass_days_b,
            "days_bg": f"{byp_str} ден" if bypass_days_b == 1 else (f"{byp_str} дни" if bypass_days_b is not None else "неизв."),
            "days_en": f"{byp_str} d" if bypass_days_b is not None else "Unknown",
            "road_a_closed_days": opt3_a_days,
            "bypass_b_active_days": opt3_bypass_days,
            "c1_detour_person_hours": o3["c1_ph"],
            "c1_detour_eur": o3["c1_eur"],
            "c3_isolation_person_hours": o3["c3_ph"],
            "isolation_economic_eur": o3["iso_eur"],
            "total_indirect_eur": o3["tot_eur"],
            "science_indirect_breakdown": o3["sb"],
            "avoided_c3_person_hours": saved_iso_opt3,
            "avoided_c3_pct": avoided_c3_pct_opt3,
            "saved_vs_no_action_eur": _sub(o0["tot_eur"], o3["tot_eur"]),
            "saved_vs_opt1_eur": opt3_saved_vs_opt1,
            "saved_vs_opt2_eur": opt3_saved_vs_opt2,
            "comprehensive_saved_vs_opt1_eur": comp_saved_3_v_1,
            "comprehensive_saved_vs_opt2_eur": comp_saved_3_v_2,
            "co2_saved_vs_opt2_tonnes": round(co2_diff_2_v_3, 2) if co2_diff_2_v_3 is not None else None,
            "opportunity_cost": {
                "gained_vs_opt1_eur": opt3_saved_vs_opt1,
                "gained_vs_opt2_eur": opt3_saved_vs_opt2,
                "gained_c3_person_hours": saved_iso_opt3,
                "gained": (
                    f"Reduces Road B isolation by {(horizon_days - bypass_days_b):g}d (-{saved_iso_opt3:,} p-h); comprehensive diff vs Opt 1: {(-comp_saved_3_v_1):+,} EUR."
                    if (comp_saved_3_v_1 is not None and saved_iso_opt3 is not None and horizon_days is not None and bypass_days_b is not None)
                    else "Reduces Road B isolation duration via interim bypass (cost comparison incomplete)."
                ),
                "gained_bg": (
                    f"Съкращава изолацията по Б с {(horizon_days - bypass_days_b):g}д (-{saved_iso_opt3:,} ч.ч.); разлика в пълния разход спрямо Вар. 1: {(-comp_saved_3_v_1):+,} €."
                    if (comp_saved_3_v_1 is not None and saved_iso_opt3 is not None and horizon_days is not None and bypass_days_b is not None)
                    else "Съкращава изолацията по Б чрез временен обход (непълни данни за разходите)."
                ),
                "sacrificed_on_a_days": bypass_days_b,
                "sacrificed_detour_person_hours": sac_3_v_1_ph,
                "sacrificed_detour_eur": sac_3_v_1_eur,
                "sacrificed": (
                    f"+{byp_str}d delay starting Road A (+{sac_3_v_1_ph:,} p-h across A and bypass B = +{sac_3_v_1_eur:,} EUR travel time)."
                    if sac_3_v_1_eur is not None else f"+{byp_str}d delay starting Road A (detour cost unknown)."
                ),
                "sacrificed_bg": (
                    f"+{byp_str} ден отложен старт по Път А (+{sac_3_v_1_ph:,} ч.ч. по А и обход Б = +{sac_3_v_1_eur:,} €)."
                    if sac_3_v_1_eur is not None else f"+{byp_str} ден забавяне на Път А (разходът е неизвестен)."
                ),
                "short_en": (
                    f"{opt3_pct_en}{(-comp_saved_3_v_1):+,} EUR vs Opt 1"
                    if comp_saved_3_v_1 is not None else "Missing inputs"
                ),
                "short_bg": (
                    f"{opt3_pct_bg}{(-comp_saved_3_v_1):+,} € спрямо Вар. 1"
                    if comp_saved_3_v_1 is not None else "Недостатъчни данни"
                ),
                "summary": (
                    f"Comprehensive delta vs Opt 1: {(-comp_saved_3_v_1):+,} EUR; +{byp_str}d delay on A"
                    if comp_saved_3_v_1 is not None else f"Insufficient data; +{byp_str}d delay on A"
                ),
                "banner_en": (
                    f"Option 3 (Bypass B): {pop_str} residents regain hospital access on Day {byp_str}; "
                    f"conditional comprehensive cost {o3['sb']['comprehensive_indirect_eur']:,} EUR."
                    if o3["sb"]["comprehensive_indirect_eur"] is not None
                    else f"Option 3 (Bypass B): {pop_str} residents regain access on Day {byp_str}; insufficient data for EUR comparison."
                ),
                "banner_bg": (
                    f"Вариант 3 (Обход Б): {pop_str} души имат достъп до болница от Ден {byp_str}; "
                    f"моделиран пълен разход {o3['sb']['comprehensive_indirect_eur']:,} €."
                    if o3["sb"]["comprehensive_indirect_eur"] is not None
                    else f"Вариант 3 (Обход Б): {pop_str} души имат достъп от Ден {byp_str}; недостатъчни данни за € сравнение."
                ),
            },
        },
    ]

    schedules = [
        (horizon_days, horizon_days, 0.0 if horizon_days is not None else None, 0.0, o0, 0.0),
        (repair_days_a, horizon_days, 0.0 if repair_days_a is not None else None, 0.0, o1, 0.0),
        (horizon_days, repair_days_b, 0.0 if horizon_days is not None else None, 0.0, o2, 0.0),
        (opt3_a_days, bypass_days_b, opt3_bypass_days, bypass_setup_eur, o3, bypass_days_b),
    ]
    restored_days = (
        None,
        horizon_days,
        horizon_days,
        (bypass_days_b + horizon_days) if (bypass_days_b is not None and horizon_days is not None) else None,
    )
    for opt, (a_d, c_d, b_d, s_e, calc, b_start), restored in zip(options, schedules, restored_days):
        comp = calc["sb"]["comprehensive_indirect_eur"]
        t_parts = (calc["c1_eur"], calc["sb"]["astar_fuel_voc_eur"], calc["sb"]["astar_co2_eur"], calc["sb"]["bypass_setup_eur"])
        opt["transport_only_eur"] = sum(t_parts) if all(v is not None for v in t_parts) else None
        opt["comprehensive_saved_vs_no_action_eur"] = _sub(o0["sb"]["comprehensive_indirect_eur"], comp)
        opt["hospital_constraint_breached"] = (
            scaled_pop_b > 0 and opt["hospital_cut_days"] > 0
            if scaled_pop_b is not None and opt["hospital_cut_days"] is not None else None
        )
        opt["permanent_repairs_complete_day"] = restored
        opt["timeline"] = _daily_cumulative_timeline(a_d, c_d, b_d, s_e, comp, b_start)
        opt["available"] = True

    if not bypass_available:
        # Without an evaluated bypass track, Option 3's schedule and costs would describe a road that may not exist.
        byp_opt = options[3]
        for key in (
            "hospital_cut_days", "road_a_closed_days", "bypass_b_active_days", "c1_detour_person_hours",
            "c1_detour_eur", "c3_isolation_person_hours", "isolation_economic_eur", "total_indirect_eur",
            "avoided_c3_person_hours", "avoided_c3_pct", "saved_vs_no_action_eur", "saved_vs_opt1_eur",
            "saved_vs_opt2_eur", "comprehensive_saved_vs_opt1_eur", "comprehensive_saved_vs_opt2_eur",
            "co2_saved_vs_opt2_tonnes", "transport_only_eur", "comprehensive_saved_vs_no_action_eur",
            "hospital_constraint_breached", "permanent_repairs_complete_day",
        ):
            byp_opt[key] = None
        byp_opt["available"] = False
        byp_opt["days_en"], byp_opt["days_bg"] = "Not modelled", "Не е моделиран"
        byp_opt["science_indirect_breakdown"] = {k: None for k in byp_opt["science_indirect_breakdown"]}
        byp_opt["timeline"] = []
        unavailable_en = "No interim bypass track was evaluated for this pair; Option 3 is not modelled."
        unavailable_bg = "Не е оценен временен обход за тази двойка; Вариант 3 не е моделиран."
        byp_opt["opportunity_cost"] = {
            **{k: None for k in byp_opt["opportunity_cost"]},
            "gained": unavailable_en, "gained_bg": unavailable_bg,
            "sacrificed": unavailable_en, "sacrificed_bg": unavailable_bg,
            "short_en": "Not modelled", "short_bg": "Не е моделиран",
            "summary": unavailable_en, "banner_en": unavailable_en, "banner_bg": unavailable_bg,
        }

    objective = "lowest_comprehensive_indirect_eur"
    tie_tolerance_eur = 1.0
    eligible_opts = (1, 2, 3) if bypass_available else (1, 2)
    candidates = [o for o in options if o["option"] in eligible_opts]
    (
        comp_status,
        lower_opt,
        lower_code,
        min_val,
        runner_diff,
        label_en,
        label_bg,
        cand_vals,
        diffs_by_code,
    ) = _rank_compare_options(options, bypass_available, tie_tolerance_eur)

    # Analytical break-even isolation rate: Opt 1 vs Opt 3 + winner vs runner-up (accounting for stock depletion)
    def _non_iso(sb: dict[str, Any]) -> int:
        return int(sb["comprehensive_indirect_eur"] - sb["isolation_cost_eur_assumed"] - (sb.get("stock_depletion_surcharge_eur") or 0))

    switching_iso = None
    eff_1 = _effective_iso_days(horizon_days, stock_depletion_threshold_days, stock_depletion_multiplier)
    eff_3 = _effective_iso_days(bypass_days_b, stock_depletion_threshold_days, stock_depletion_multiplier)
    if (
        bypass_available
        and not missing_fields
        and scaled_pop_b is not None
        and scaled_pop_b > 0
        and eff_1 is not None
        and eff_3 is not None
        and (eff_1 - eff_3) > 0
    ):
        sw = (_non_iso(o3["sb"]) - _non_iso(o1["sb"])) / ((eff_1 - eff_3) * scaled_pop_b)
        if sw >= 0:
            switching_iso = round(sw, 2)

    switching_vs_winner = None
    if comp_status == "conditional_comparison" and lower_opt is not None and scaled_pop_b and scaled_pop_b > 0:
        ranked_cands = sorted(candidates, key=lambda x: x["science_indirect_breakdown"]["comprehensive_indirect_eur"])
        w_opt = ranked_cands[0]
        r_opt = ranked_cands[1] if len(ranked_cands) > 1 else None
        if r_opt is not None:
            eff_w = _effective_iso_days(w_opt["hospital_cut_days"], stock_depletion_threshold_days, stock_depletion_multiplier)
            eff_r = _effective_iso_days(r_opt["hospital_cut_days"], stock_depletion_threshold_days, stock_depletion_multiplier)
            sw_rate = None
            if eff_w is not None and eff_r is not None and abs(eff_r - eff_w) > 1e-9:
                val = (_non_iso(w_opt["science_indirect_breakdown"]) - _non_iso(r_opt["science_indirect_breakdown"])) / ((eff_r - eff_w) * scaled_pop_b)
                if val >= 0:
                    sw_rate = round(val, 2)
            switching_vs_winner = {
                "winner_option": w_opt["option"],
                "winner_code": w_opt["code"],
                "runner_up_option": r_opt["option"],
                "runner_up_code": r_opt["code"],
                "isolation_eur_per_person_day": sw_rate,
            }

    decision_criteria = _decision_criteria(
        options, bypass_available, scaled_pop_b, daily_isolation_eur_per_person,
        stock_depletion_threshold_days, stock_depletion_multiplier, tie_tolerance_eur,
    )

    stress_args = {
        "journeys_a": journeys_a, "occupancy": occupancy, "seasonal_multiplier": seasonal_multiplier,
        "value_of_time_eur": value_of_time_eur, "daily_isolation_eur_per_person": daily_isolation_eur_per_person,
        "repair_days_a": repair_days_a, "repair_days_b": repair_days_b, "bypass_days_b": bypass_days_b,
        "voc_eur_per_km": voc_eur_per_km, "co2_g_per_km": co2_g_per_km, "carbon_eur_per_tonne": carbon_eur_per_tonne,
        "emergency_logistics_eur_per_person_day": emergency_logistics_eur_per_person_day,
        "region": region, "crossing_a": crossing_a, "crossing_b": crossing_b,
        "stock_depletion_threshold_days": stock_depletion_threshold_days,
        "stock_depletion_multiplier": stock_depletion_multiplier, "bypass_setup_eur": bypass_setup_eur,
    }
    ranking_stress_test = _ranking_stress_test(
        stress_args, lower_code, comp_status, bypass_available, corridor, tie_tolerance_eur,
    ) if _stress else None
    joint_stress_test = _joint_stress_test(
        stress_args, lower_code, comp_status, bypass_available, corridor, mc_draws,
    ) if _stress else None

    settlements = [
        {
            **s,
            "scaled_pop": _round_half_up(s["pop"] * seasonal_multiplier) if seasonal_multiplier is not None else None,
            "daily_isolation_eur": (
                _round_half_up(s["pop"] * seasonal_multiplier * daily_isolation_eur_per_person)
                if (seasonal_multiplier is not None and daily_isolation_eur_per_person is not None)
                else None
            ),
        }
        for s in settlements_src
    ]

    bypass_max_affordable_eur = (
        max(0, int(o1["sb"]["comprehensive_indirect_eur"] - (o3["sb"]["comprehensive_indirect_eur"] - o3["sb"]["bypass_setup_eur"])))
        if (bypass_available and o1["sb"]["comprehensive_indirect_eur"] is not None and o3["sb"]["comprehensive_indirect_eur"] is not None)
        else None
    )

    eligible_mc = [
        o for o in options
        if o["option"] in eligible_opts and o["science_indirect_breakdown"]["comprehensive_indirect_eur"] is not None
    ]
    win_probabilities: dict[str, float] = {}
    if mc_draws > 0 and not missing_fields and eligible_mc:
        rng = random.Random(assumptions.MONTE_CARLO_SEED)
        parts_by_opt = {}
        for o in options:
            sb = o["science_indirect_breakdown"]
            if sb["comprehensive_indirect_eur"] is not None:
                parts_by_opt[o["option"]] = (
                    float(sb["c1_time_eur"] or 0),
                    float((sb["astar_fuel_voc_eur"] or 0) + (sb["astar_co2_eur"] or 0)),
                    float(
                        (sb["isolation_cost_eur_assumed"] or 0)
                        + (sb.get("stock_depletion_surcharge_eur") or 0)
                        + (sb["emergency_logistics_eur"] or 0)
                    ),
                    float(sb["bypass_setup_eur"] or 0),
                )
        samples: dict[int, list[float]] = {num: [] for num in parts_by_opt}
        wins: dict[int, int] = {num: 0 for num in eligible_opts}
        eligible_nums = [o["option"] for o in eligible_mc]
        for _ in range(mc_draws):
            f_traf = rng.triangular(assumptions.TRAFFIC_FACTOR_BOUNDS[0], assumptions.TRAFFIC_FACTOR_BOUNDS[1], 1.0)
            f_pop = rng.triangular(assumptions.POPULATION_FACTOR_BOUNDS[0], assumptions.POPULATION_FACTOR_BOUNDS[1], 1.0)
            f_spd = rng.triangular(assumptions.SPEED_FACTOR_BOUNDS[0], assumptions.SPEED_FACTOR_BOUNDS[1], 1.0)
            f_dur = rng.triangular(assumptions.DURATION_FACTOR_BOUNDS[0], assumptions.DURATION_FACTOR_BOUNDS[1], 1.0)
            f_val = rng.triangular(0.80, 1.20, 1.0)
            f_byp = rng.triangular(0.85, 1.25, 1.0)
            flow_scale = (f_traf * f_dur) / f_spd
            iso_scale = f_pop * f_val * f_dur
            best_num = None
            best_val = None
            for num, (c1_p, vkm_p, iso_p, byp_p) in parts_by_opt.items():
                draw_val = flow_scale * (c1_p * f_val + vkm_p) + iso_scale * iso_p + f_byp * byp_p
                samples[num].append(draw_val)
                if num in eligible_nums and (best_val is None or draw_val < best_val):
                    best_val = draw_val
                    best_num = num
            if best_num is not None:
                wins[best_num] += 1
        for o in options:
            num = o["option"]
            if num in samples:
                vals = samples[num]
                o["monte_carlo"] = {
                    "p10_eur": _round_half_up(percentile(vals, 10)),
                    "p50_eur": _round_half_up(percentile(vals, 50)),
                    "p90_eur": _round_half_up(percentile(vals, 90)),
                    "draws": mc_draws,
                    "seed": assumptions.MONTE_CARLO_SEED,
                }
                o["win_probability"] = round(wins[num] / mc_draws, 3) if num in eligible_nums else 0.0
            else:
                o["monte_carlo"] = None
                o["win_probability"] = None
        win_probabilities = {o["code"]: o["win_probability"] for o in eligible_mc}
    else:
        for o in options:
            o["monte_carlo"] = None
            o["win_probability"] = None

    comp_net_version = (
        str(getattr(network.load_region(region or "burgas_south"), "version", "unknown"))
        if dynamic_mode
        else str(getattr(network.load_region("burgas_south_rezovo"), "version", "unknown"))
    )
    comp_run_manifest = _build_run_manifest(
        kind="compare",
        inputs={
            "region": region,
            "crossing_a": crossing_a,
            "crossing_b": crossing_b,
            "journeys_a": journeys_a,
            "occupancy": occupancy,
            "seasonal_multiplier": seasonal_multiplier,
            "value_of_time_eur": value_of_time_eur,
            "daily_isolation_eur_per_person": daily_isolation_eur_per_person,
            "repair_days_a": repair_days_a,
            "repair_days_b": repair_days_b,
            "bypass_days_b": bypass_days_b,
            "voc_eur_per_km": voc_eur_per_km,
            "co2_g_per_km": co2_g_per_km,
            "carbon_eur_per_tonne": carbon_eur_per_tonne,
            "emergency_logistics_eur_per_person_day": emergency_logistics_eur_per_person_day,
            "stock_depletion_threshold_days": stock_depletion_threshold_days,
            "stock_depletion_multiplier": stock_depletion_multiplier,
            "bypass_setup_eur": bypass_setup_eur,
            "mc_draws": mc_draws,
        },
        network_version=comp_net_version,
        hazard_sources=[{
            "id": case_study_meta["id"],
            "source": f"region:{region or 'burgas_south'}" if dynamic_mode else "bundled_case_study",
            "retrieved_at": None,
        }],
    )

    out = {
        "run": comp_run_manifest,
        "case_study": case_study_meta,
        "joint_closure_interaction": joint_interaction,
        "comparison": {
            "objective": objective,
            "status": comp_status,
            "conditional": True,
            "tie_tolerance_eur": tie_tolerance_eur,
            "lower_cost_option": lower_opt,
            "lower_cost_code": lower_code,
            "lowest_comprehensive_indirect_eur": min_val,
            "difference_vs_runner_up_eur": runner_diff,
            "values_by_option": cand_vals,
            "differences_from_lowest_eur": diffs_by_code,
            "label_en": label_en,
            "label_bg": label_bg,
            "switching_isolation_eur_per_person_day_opt1_vs_opt3": switching_iso,
            "switching_vs_winner": switching_vs_winner,
            "decision_criteria": decision_criteria,
            "ranking_stress_test": ranking_stress_test,
            "joint_stress_test": joint_stress_test,
            "bypass_max_affordable_eur": bypass_max_affordable_eur,
            "win_probabilities": win_probabilities,
            "mc_draws": mc_draws if win_probabilities else 0,
            "mc_seed": assumptions.MONTE_CARLO_SEED,
        },
        "data_gaps": data_gaps,
        "data_gaps_bg": data_gaps_bg,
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
            "bypass_setup_eur": _round_half_up(bypass_setup_eur),
            "horizon_days": horizon_days,
            "scaled_isolated_population_b": scaled_pop_b,
            "stock_depletion_threshold_days": stock_depletion_threshold_days,
            "stock_depletion_multiplier": stock_depletion_multiplier,
        },
        "astar_routing": {
            "algorithm": "A*",
            "heuristic": "admissible geodesic distance / v_max",
            "road_a_detour_min": detour_min_a,
            "road_a_extra_km": detour_km_a,
            "road_b_bypass_detour_min": _BYPASS_B_DETOUR_MIN if bypass_available else None,
            "road_b_bypass_extra_km": _BYPASS_B_DETOUR_KM if bypass_available else None,
        },
        "cost_of_delay": {
            "road_a_24h": {
                "detour_person_hours": c1_a_ph_day,
                "extra_vehicle_km": _round_half_up(veh_km_a_day) if veh_km_a_day is not None else None,
                "eur_per_day": c1_a_eur_day,
                "eur_per_hour": _round_half_up(c1_a_eur_day / 24.0) if c1_a_eur_day is not None else None,
                "people_isolated": 0,
            },
            "road_b_cut_24h": {
                "isolation_person_hours": c3_b_ph_day,
                "eur_per_day": iso_b_eur_day,
                "eur_per_hour": _round_half_up(iso_b_eur_day / 24.0) if iso_b_eur_day is not None else None,
                "people_isolated": scaled_pop_b,
            },
            "road_b_bypass_24h": {
                "detour_person_hours": c1_b_bypass_ph_day,
                "extra_vehicle_km": _round_half_up(veh_km_bypass_day) if veh_km_bypass_day is not None else None,
                "eur_per_day": c1_b_bypass_eur_day,
                "eur_per_hour": _round_half_up(c1_b_bypass_eur_day / 24.0) if c1_b_bypass_eur_day is not None else None,
                "people_isolated": 0,
            } if bypass_available else {
                "detour_person_hours": None,
                "extra_vehicle_km": None,
                "eur_per_day": None,
                "eur_per_hour": None,
                "people_isolated": None,
            },
        },
        "options": options,
        "settlements": settlements,
        "methodology_note": (
            "Conditional comparison under stated assumptions (direct physical repair costs excluded/invariant): "
            "each option's comprehensive indirect loss combines active C1 detour hours * VOT + shortest-route fuel/VOC "
            "+ excess CO2 + assumed settlement isolation cost + civil-protection relief logistics. "
            "C1 detour person-hours and C3 wall-clock isolation person-hours are never summed as raw hours."
        ),
        "assumptions": assumptions.assumptions_report(assumptions.supplied_overrides(
            seasonal_multiplier=(seasonal_multiplier, assumptions.SEASONAL_MULTIPLIER_DEFAULT),
            occupancy=(occupancy, assumptions.DEFAULT_OCCUPANCY),
            value_of_time=(value_of_time_eur, assumptions.DEFAULT_VALUE_OF_TIME_EUR),
            daily_isolation_eur_per_person=(daily_isolation_eur_per_person, assumptions.DEFAULT_DAILY_ISOLATION_COST_EUR),
            voc_eur_per_km=(voc_eur_per_km, assumptions.DEFAULT_VEHICLE_OPERATING_COST_EUR_KM),
            co2_g_per_km=(co2_g_per_km, assumptions.DEFAULT_CO2_G_PER_VEH_KM),
            carbon_eur_per_tonne=(carbon_eur_per_tonne, assumptions.DEFAULT_CARBON_PRICE_EUR_PER_TONNE),
            emergency_logistics_eur_per_person_day=(
                emergency_logistics_eur_per_person_day, assumptions.DEFAULT_EMERGENCY_LOGISTICS_EUR_PER_PERSON_DAY,
            ),
        )),
    }
    out["evidence_ledger"] = build_evidence_ledger(out, kind="compare")
    return _bg_number_grouping(out)


_PRIORITY_RANK = {"high": 0, "medium": 1, "low": 2}
_TIER_BG_LABELS = {
    "life_critical": "жизненоважни",
    "essential": "основни",
    "community": "общностни / икономически",
}


def _scenario_leverage_actions(result: dict[str, Any]) -> list[tuple[str, float, dict[str, str]]]:
    actions: list[tuple[str, float, dict[str, str]]] = []
    ce = result.get("closure_evidence") or {}
    assumed_cids = [str(c) for c in (ce.get("assumed_crossings") or [])]
    eo_rows = [
        m for m in ((ce.get("evidence_only") or {}).get("metrics") or [])
        if isinstance(m, dict) and isinstance(m.get("assumed_share"), (int, float)) and m["assumed_share"] > 0
    ]
    if eo_rows:
        top_m = max(eo_rows, key=lambda m: (float(m["assumed_share"]), m.get("key") == "c1_person_hours"))
        share = float(top_m["assumed_share"])
        share_pct = round(share * 100.0, 1)
        cids_txt = ", ".join(assumed_cids[:5]) if assumed_cids else "assumed crossings"
        cids_bg = ", ".join(assumed_cids[:5]) if assumed_cids else "допуснатите преходи"
        prio = "high" if share >= 0.25 else "medium"
        actions.append((prio, 1.0 + share, {
            "priority": prio,
            "title_en": f"Confirm {len(assumed_cids)} assumed closure(s) on site" if assumed_cids else "Confirm assumed closures on site",
            "title_bg": f"Потвърдете на терен {len(assumed_cids)} допуснати затваряния" if assumed_cids else "Потвърдете на терен допуснатите затваряния",
            "detail_en": (
                f"{share_pct:g}% of {top_m.get('label', top_m.get('key'))} rests on assumed closures; "
                f"confirm {cids_txt} with the road operator."
            ),
            "detail_bg": (
                f"{share_pct:g}% от „{top_m.get('label_bg', top_m.get('key'))}“ се основава на допуснати затваряния; "
                f"потвърдете {cids_bg} с пътния оператор."
            ),
        }))
    elif assumed_cids:
        is_ev = ce.get("basis") not in ("analyst_selected", None)
        prio = "high" if is_ev else "medium"
        cids_txt = ", ".join(assumed_cids[:5])
        actions.append((prio, 1.1 if is_ev else 0.4, {
            "priority": prio,
            "title_en": f"Verify assumed closure status for {cids_txt}",
            "title_bg": f"Проверете статуса на затваряне за {cids_txt}",
            "detail_en": (
                f"{len(assumed_cids)} closed crossing(s) ({cids_txt}) rest on an assumption "
                f"({ce.get('basis', 'assumed')}); confirm passability on site."
            ),
            "detail_bg": (
                f"{len(assumed_cids)} затворен(и) преход(а) ({cids_txt}) се основават на допускане "
                f"({ce.get('basis', 'assumed')}); потвърдете проходимостта на терен."
            ),
        }))

    comps = result.get("components") or {}
    c1 = comps.get("C1_detour_delay") or {}
    c1_status = c1.get("status")
    od = c1.get("od") or {}
    unk_cids = [str(c) for c in (od.get("unknown_traffic_crossings") or [])]
    if c1_status in ("unknown", "unknown_traffic", "partial_traffic"):
        cids_note = f" ({', '.join(unk_cids[:5])})" if unk_cids else ""
        score = 1.5 if c1_status in ("unknown", "unknown_traffic") else 1.3
        actions.append(("high", score, {
            "priority": "high",
            "title_en": "Supply observed daily traffic counts for C1",
            "title_bg": "Добавете наблюдавани дневни преброявания на трафика за C1",
            "detail_en": (
                f"C1 traffic status is '{c1_status}'{cids_note}; supply per-crossing daily vehicles "
                "(crossing_traffic) so detour delay and C6 valuation are not partial or unknown."
            ),
            "detail_bg": (
                f"Статусът на трафика за C1 е „{c1_status}“{cids_note}; задайте дневен трафик по преходи "
                "(crossing_traffic), за да не остават C1 и C6 частични или неизвестни."
            ),
        }))
    elif c1_status == "assumed_fallback":
        actions.append(("medium", 0.6, {
            "priority": "medium",
            "title_en": "Replace road-class traffic defaults with counts",
            "title_bg": "Заменете допусканията по клас път с реални преброявания",
            "detail_en": (
                "C1 currently uses assumed road-class default volumes; supply observed crossing_traffic "
                "counts to anchor OD flows."
            ),
            "detail_bg": (
                "C1 в момента използва допуснати стойности по клас път; задайте наблюдавани преброявания в "
                "crossing_traffic за закотвяне на OD потоците."
            ),
        }))
    else:
        residuals = od.get("crossing_traffic_residuals") or {}
        mism = [cid for cid, row in sorted(residuals.items()) if isinstance(row, dict) and row.get("mismatch")]
        if mism:
            actions.append(("medium", 0.5, {
                "priority": "medium",
                "title_en": "Reconcile OD flows to supplied crossing counts",
                "title_bg": "Съгласувайте OD потоците със зададените преброявания",
                "detail_en": (
                    f"OD assignment differs from supplied counts at {', '.join(mism[:5])}; "
                    "re-run with calibrate_counts=true or inspect count consistency."
                ),
                "detail_bg": (
                    f"OD разпределението се различава от зададените стойности при {', '.join(mism[:5])}; "
                    "стартирайте с calibrate_counts=true или проверете преброяванията."
                ),
            }))

    if (result.get("assumptions") or {}).get("duration_hours") is None and result.get("closed_edge_count", 0) > 0:
        actions.append(("high", 1.6, {
            "priority": "high",
            "title_en": "Supply closure duration (hours)",
            "title_bg": "Задайте продължителност на затварянето (часове)",
            "detail_en": (
                "Closure duration is unknown; supply expected or observed hours to compute "
                "time-integrated C1, C3, C4, and C5."
            ),
            "detail_bg": (
                "Продължителността на затварянето е неизвестна; задайте очаквани или наблюдавани часове "
                "за изчисляване на C1, C3, C4 и C5."
            ),
        }))

    tiers = (comps.get("C2_access_loss") or {}).get("tiers") or {}
    thresh_candidates: list[tuple[float, float, int, int, str, str, dict[str, Any], dict[str, Any]]] = []
    for tkey, tdict in tiers.items():
        if not isinstance(tdict, dict) or tdict.get("threshold_min") is None:
            continue
        thresh = float(tdict["threshold_min"])
        for row in tdict.get("threshold_crossings") or ():
            if not isinstance(row, dict) or row.get("status") != "detour" or row.get("after_min") is None:
                continue
            margin = abs(float(row["after_min"]) - thresh)
            delta = float(row.get("delta_min") or 0.0)
            thresh_candidates.append((
                margin,
                delta,
                0 if tkey == "life_critical" else 1,
                -(int(row.get("population") or 0)),
                str(row.get("name") or ""),
                tkey,
                tdict,
                row,
            ))
    if thresh_candidates:
        margin, _delta, _, _, _, tkey, tdict, row = min(thresh_candidates)
        thresh = float(tdict["threshold_min"])
        prio = "high" if (tkey == "life_critical" and margin <= 5.0) else "medium"
        tlabel = tdict.get("label") or tkey
        tlabel_bg = _TIER_BG_LABELS.get(tkey, str(tlabel))
        delta_s = f"+{row['delta_min']:g}" if row.get("delta_min") is not None else "?"
        pop_s = f"{row['population']:,}" if row.get("population") is not None else "unknown"
        pop_bg = f"{row['population']:,}" if row.get("population") is not None else "неизвестно"
        actions.append((prio, 1.2 - min(margin, 15.0) / 30.0, {
            "priority": prio,
            "title_en": f"Verify travel time near {thresh:g}-min threshold ({row['name']})",
            "title_bg": f"Проверете времето за пътуване край прага {thresh:g} мин ({row['name']})",
            "detail_en": (
                f"{row['name']} ({pop_s} residents) crosses the {tlabel} {thresh:g}-min threshold from "
                f"{row['before_min']} to {row['after_min']} min ({delta_s} min); confirm road speed and facility access."
            ),
            "detail_bg": (
                f"{row['name']} ({pop_bg} жители) преминава прага от {thresh:g} мин за {tlabel_bg} услуги от "
                f"{row['before_min']} на {row['after_min']} мин ({delta_s} мин); потвърдете скоростта и достъпа."
            ),
        }))

    cov = od.get("coverage") or {}
    excl = cov.get("excluded_places_affected") or []
    if excl:
        names = ", ".join(str(r.get("name")) for r in excl[:4])
        excl_pop = int(cov.get("excluded_population_affected") or sum(r.get("population") or 0 for r in excl))
        actions.append(("medium", 0.7, {
            "priority": "medium",
            "title_en": f"Account for {len(excl)} omitted OD settlement(s)",
            "title_bg": f"Отчетете {len(excl)} изключени селища извън OD модела",
            "detail_en": (
                f"{len(excl)} settlement(s) outside the {cov.get('node_limit', 50)}-place OD limit "
                f"({names}; population {excl_pop:,}) are cut off or delayed; their trips are not in C1."
            ),
            "detail_bg": (
                f"{len(excl)} селища извън лимита от {cov.get('node_limit', 50)} места в OD модела "
                f"({names}; население {excl_pop:,}) губят връзка или се бавят; пътуванията им не са в C1."
            ),
        }))
    return actions


def _compare_leverage_actions(result: dict[str, Any]) -> list[tuple[str, float, dict[str, str]]]:
    actions: list[tuple[str, float, dict[str, str]]] = []
    comp = result.get("comparison") or {}
    rst = comp.get("ranking_stress_test") or {}
    crit = rst.get("critical_switch")
    if isinstance(crit, dict):
        w_en, w_bg = _DECISION_LABELS.get(crit.get("winner_code"), (str(crit.get("winner_code")), str(crit.get("winner_code"))))
        v_txt = _stress_value_text(float(crit["value"]))
        b_txt = _stress_value_text(float(crit["base_value"]))
        pct = f" ({crit['change_pct']:+.1f}%)" if crit.get("change_pct") is not None else ""
        dir_en, dir_bg = ("below", "под") if crit.get("side") == "low" else ("above", "над")
        within = bool(crit.get("within_band"))
        chg = abs(float(crit["change_pct"])) if crit.get("change_pct") is not None else math.inf
        prio = "high" if within or chg <= 25.0 else "medium"
        actions.append((prio, 1.5 if prio == "high" else 0.8, {
            "priority": prio,
            "title_en": f"Verify {crit['label_en']} (critical ranking switch)",
            "title_bg": f"Проверете „{crit['label_bg']}“ (критичен праг за обръщане)",
            "detail_en": (
                f"Smallest single change that flips the ranking: moving {crit['label_en']} from {b_txt} "
                f"{dir_en} {v_txt} {crit['unit_en']}{pct} makes {w_en} lowest."
            ),
            "detail_bg": (
                f"Най-малката самостоятелна промяна, която обръща класирането: промяна на „{crit['label_bg']}“ "
                f"от {b_txt} {dir_bg} {v_txt} {crit['unit_bg']}{pct} прави „{w_bg}“ с най-нисък разход."
            ),
        }))

    jst = comp.get("joint_stress_test") or {}
    drivers = jst.get("drivers") or []
    if jst.get("status") not in (None, "not_applicable") and drivers:
        drv = drivers[0]
        rho = float(drv["spearman_rho"])
        held = jst.get("held_share")
        prio = "high" if (abs(rho) >= 0.4 or (isinstance(held, (int, float)) and held < 0.8)) else "medium"
        held_str = f"{held * 100:.0f}%" if isinstance(held, (int, float)) else "unknown"
        held_bg = f"{held * 100:.0f}%" if isinstance(held, (int, float)) else "неизвестен дял"
        fav_en = drv.get("favours_base_when", "higher")
        fav_bg = "по-висока" if fav_en == "higher" else "по-ниска"
        actions.append((prio, 1.2 if prio == "high" else 0.7, {
            "priority": prio,
            "title_en": f"Narrow uncertainty on {drv['label_en']} (top joint driver)",
            "title_bg": f"Стеснете несигурността за „{drv['label_bg']}“ (водещ фактор)",
            "detail_en": (
                f"Top Spearman driver of ranking margin in joint stress draws (ρ = {rho:+.2f}, "
                f"base leader holds in {held_str} of draws; favours base when {fav_en})."
            ),
            "detail_bg": (
                f"Водещ фактор на Спирман за разликата при съвместните тегления (ρ = {rho:+.2f}, "
                f"базовият лидер води в {held_bg} от тегленията; благоприятства базата при {fav_bg} стойност)."
            ),
        }))

    gaps = [g for g in (result.get("data_gaps") or []) if isinstance(g, str)]
    gaps_bg_list = [g for g in (result.get("data_gaps_bg") or []) if isinstance(g, str)]
    if gaps:
        def _is_missing_gap(text: str) -> bool:
            low = text.lower()
            return ("missing required" in low) or ("unknown" in low)

        best_idx = min(range(len(gaps)), key=lambda i: (0 if _is_missing_gap(gaps[i]) else 1, i))
        gap_en = gaps[best_idx]
        gap_bg = gaps_bg_list[best_idx] if best_idx < len(gaps_bg_list) else gap_en
        is_missing = _is_missing_gap(gap_en)
        prio = "high" if is_missing else "medium"
        actions.append((prio, 1.4 if is_missing else 0.5, {
            "priority": prio,
            "title_en": "Resolve missing or unknown comparison gap" if is_missing else "Review comparison scope limitation",
            "title_bg": "Попълнете липсващи или неизвестни данни" if is_missing else "Прегледайте ограничението на обхвата",
            "detail_en": gap_en,
            "detail_bg": gap_bg,
        }))
    return actions


def build_evidence_ledger(result: dict[str, Any], *, kind: str) -> dict[str, Any]:
    """Summarize observed/derived/assumed/unknown evidence counts and top-3 leverage actions."""
    if kind not in ("scenario", "compare"):
        raise ValueError(f"Unsupported evidence ledger kind: {kind}")

    ce = result.get("closure_evidence")
    if isinstance(ce, dict):
        ce_counts = ce.get("counts") or {}
        counts = {
            "observed": int(ce_counts.get("observed") or 0),
            "derived": int(ce_counts.get("derived") or 0),
            "assumed": int(ce_counts.get("assumed") or 0),
            "unknown": int(ce_counts.get("unknown") or 0),
        }
    elif kind == "compare":
        frozen = ((result.get("case_study") or {}).get("frozen_inputs") or {})
        assumed_n = sum(1 for k in ("road_a_crossing", "road_b_crossing") if frozen.get(k)) or 2
        counts = {
            "observed": 0,
            "derived": 0,
            "assumed": assumed_n,
            "unknown": len(result.get("data_gaps") or []),
        }
    else:
        counts = {"observed": 0, "derived": 0, "assumed": 0, "unknown": 0}

    total_classified = counts["observed"] + counts["derived"] + counts["assumed"]
    if total_classified > 0:
        closure_shares = {
            k: round(counts[k] / total_classified, 3)
            for k in ("observed", "derived", "assumed")
        }
    else:
        closure_shares = {"observed": 0.0, "derived": 0.0, "assumed": 0.0}

    raw_actions = (
        _scenario_leverage_actions(result)
        if kind == "scenario"
        else _compare_leverage_actions(result)
    )
    ranked = sorted(
        enumerate(raw_actions),
        key=lambda item: (_PRIORITY_RANK[item[1][0]], -item[1][1], item[0]),
    )
    return {
        "kind": kind,
        "counts": counts,
        "closure_shares": closure_shares,
        "top_leverage_actions": [item[1][2] for item in ranked[:3]],
    }
