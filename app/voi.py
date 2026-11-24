"""On-demand Value of Information (EVPI) field-scout ranking (WP3).

Computes expected value of resolving epistemic uncertainty (flood/closure status) across up to
20 candidate crossings without ever running during background `situation.build` ticks.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any

from . import assumptions, network

MAX_CROSSINGS = 20

STATUS_PRIOR_P = {
    "confirmed": 1.0,
    "closed": 1.0,
    "reported": 0.75,
    "suspected": 0.50,
    "flooded": 0.65,
    "restricted": 0.35,
    "exposed": 0.35,
    "unknown": 0.25,
    "normal": 0.10,
    "open": 0.10,
}


def _crossing_road_class_traffic(net: network.Network, cid: str) -> int:
    """Resolve daily vehicle count from ASSUMPTIONS road-class defaults for a crossing's edges."""
    edges = (net.crossings.get(cid) or {}).get("edges") or ()
    tbl = assumptions.ROAD_CLASS_DEFAULT_TRAFFIC
    vols: list[int] = []
    for ei in edges:
        if 0 <= int(ei) < len(net.edges):
            edge = net.edges[int(ei)]
            hw = str(edge.get("highway") or "").lower()
            if hw:
                if hw.endswith("_link"):
                    hw = hw[:-5]
                vols.append(int(tbl.get(hw, tbl["fallback"])))
            else:
                # Older extracts (e.g. burgas_south) omit OSM highway=* and carry road ref/class in edge['road'].
                road = str(edge.get("road") or "").lower()
                if road in tbl:
                    vols.append(int(tbl[road]))
                elif road.isdigit() and len(road) == 1:
                    vols.append(int(tbl["primary"]))
                elif road.isdigit() and len(road) == 2:
                    vols.append(int(tbl["secondary"]))
                elif road.isdigit():
                    vols.append(int(tbl["tertiary"]))
                else:
                    vols.append(int(tbl["fallback"]))
    return max(vols) if vols else int(tbl["fallback"])


def _prior_failure_prob(
    cid: str,
    statuses: dict[str, str],
    failure_probs: dict[str, float] | None,
) -> tuple[float, str]:
    if failure_probs and cid in failure_probs:
        p = max(0.0, min(1.0, float(failure_probs[cid])))
        return p, "assumed_prior"
    st = str(statuses.get(cid, "open")).lower()
    return STATUS_PRIOR_P.get(st, 0.15), st


def _score_selected(net: network.Network, candidates: list[str]) -> dict[str, dict[str, int]]:
    """Score closure hospital/isolation impacts strictly over the selected <=20 candidates."""
    hospitals = [h["node"] for h in net.data["hospitals"]]
    base_h = net.times(hospitals) if hospitals else {}
    places = net.data["places"]
    out: dict[str, dict[str, int]] = {}
    for cid in candidates:
        closed = net.closed_edges([cid])
        scen_h = net.times(hospitals, closed) if hospitals else {}
        iso_pop = hosp_lost = affected = 0
        for p in places:
            node = p["node"]
            pop = int(p.get("population") or 0)
            a = base_h.get(node)
            b = scen_h.get(node)
            if b is None and a is not None:
                iso_pop += pop
            if a is not None and a <= 30.0 and (b is None or b > 30.0):
                hosp_lost += pop
            if (b is None and a is not None) or (b is not None and a is not None and (b - a) >= 1.0):
                affected += 1
        out[cid] = {
            "population_disconnected": iso_pop,
            "population_losing_access": hosp_lost,
            "settlements_affected": affected,
        }
    return out


def _select_candidates(net: network.Network, status_map: dict[str, str]) -> list[str]:
    """Select <=20 candidate crossings in O(|places|) time on large extracts, avoiding full bridges() sweep."""
    if len(net.crossings) <= 200:
        rows = network.bridges(net)["crossings"]
        scored = sorted(
            rows,
            key=lambda r: (
                status_map.get(r["id"], "open") in ("open", "normal"),
                -r["population_disconnected"],
                -r["population_losing_access"],
                -r["settlements_affected"],
                r["id"],
            ),
        )
        return [r["id"] for r in scored[:MAX_CROSSINGS]]

    hospitals = [h["node"] for h in net.data["hospitals"]]
    _, _, via_h = net.tree(hospitals) if hospitals else ({}, {}, {})
    edge_pop: dict[int, int] = defaultdict(int)
    for p in net.data["places"]:
        pop = max(1, int(p.get("population") or 0))
        node = p["node"]
        while node in via_h:
            ei, node = via_h[node]
            edge_pop[ei] += pop

    scored_ids = sorted(
        net.crossings.keys(),
        key=lambda cid: (
            status_map.get(cid, "open") in ("open", "normal"),
            -sum(edge_pop.get(ei, 0) for ei in net.crossings[cid]["edges"]),
            cid,
        ),
    )
    return scored_ids[:MAX_CROSSINGS]


def rank_crossings(
    net: network.Network,
    *,
    crossing_ids: list[str] | None = None,
    statuses: dict[str, str] | None = None,
    failure_probs: dict[str, float] | None = None,
    hours: float = 24.0,
    daily_isolation_eur_per_person: float = assumptions.DEFAULT_DAILY_ISOLATION_COST_EUR,
    value_of_time_eur: float = assumptions.DEFAULT_VALUE_OF_TIME_EUR,
    hospitals_first: bool = True,
    top_n: int = 10,
) -> dict[str, Any]:
    """Rank crossings by Expected Value of Perfect Information (EVPI = p * (1 - p) * harm_eur)."""
    if crossing_ids is not None and len(crossing_ids) > MAX_CROSSINGS:
        raise ValueError(f"At most {MAX_CROSSINGS} crossing_ids may be ranked per request.")
    if hours <= 0 or hours > 720:
        raise ValueError("hours must be between 0 and 720.")

    status_map = statuses or {}
    if crossing_ids is not None:
        unknown = [cid for cid in crossing_ids if cid not in net.crossings]
        if unknown:
            raise ValueError(f"Unknown crossing id: {unknown[0]}")
        candidates = list(dict.fromkeys(crossing_ids))
    else:
        candidates = _select_candidates(net, status_map)

    if len(net.crossings) <= 200 and crossing_ids is None:
        bridge_rows = {r["id"]: r for r in network.bridges(net)["crossings"]}
    else:
        bridge_rows = _score_selected(net, candidates)

    days = hours / 24.0
    ranked: list[dict[str, Any]] = []
    for cid in candidates:
        meta = net.crossings[cid]
        row = bridge_rows.get(cid, {})
        iso_pop = int(row.get("population_disconnected") or 0)
        hosp_lost = int(row.get("population_losing_access") or 0)
        affected_places = int(row.get("settlements_affected") or 0)
        detour_min = net.detour(cid, net.closed_edges([cid]))

        p_fail, basis = _prior_failure_prob(cid, status_map, failure_probs)
        iso_harm_eur = iso_pop * days * daily_isolation_eur_per_person
        if detour_min is not None and affected_places > 0:
            road_class_veh = _crossing_road_class_traffic(net, cid)
            detour_harm_eur = road_class_veh * days * assumptions.DEFAULT_OCCUPANCY * (detour_min / 60.0) * value_of_time_eur
            traffic_assumed_veh_day: int | None = road_class_veh
            traffic_basis = "road_class_default_assumed"
        else:
            detour_harm_eur = 0.0
            traffic_assumed_veh_day = None
            traffic_basis = "not_applicable_severed"

        hospital_impact = hosp_lost + iso_pop
        harm_eur = iso_harm_eur + detour_harm_eur
        evpi_eur = round(p_fail * (1.0 - p_fail) * harm_eur)
        evpi_symmetric_action_eur = round(0.5 * min(p_fail, 1.0 - p_fail) * harm_eur)

        ranked.append({
            "id": cid,
            "name": meta["name"],
            "road": meta.get("road"),
            "lat": meta["lat"],
            "lon": meta["lon"],
            "status": status_map.get(cid, "open"),
            "prior_failure_prob": round(p_fail, 3),
            "prior_basis": basis,
            "population_disconnected": iso_pop,
            "population_losing_access": hosp_lost,
            "hospital_access_loss_only_people": max(0, hosp_lost - iso_pop),
            "settlements_affected": affected_places,
            "detour_min": round(detour_min, 1) if detour_min is not None else None,
            "traffic_assumed_veh_day": traffic_assumed_veh_day,
            "traffic_basis": traffic_basis,
            "closure_harm_eur": round(harm_eur),
            "evpi_eur": evpi_eur,
            "evpi_symmetric_action_eur": evpi_symmetric_action_eur,
            "hospital_priority": hospital_impact > 0,
        })

    if hospitals_first:
        ranked.sort(
            key=lambda r: (
                not r["hospital_priority"],
                -r["evpi_eur"],
                -(r["population_disconnected"] + r["population_losing_access"]),
                r["id"],
            )
        )
    else:
        ranked.sort(key=lambda r: (-r["evpi_eur"], -r["closure_harm_eur"], r["id"]))

    return {
        "region": net.data["region"],
        "candidate_count": len(candidates),
        "hours": hours,
        "hospitals_first": hospitals_first,
        "method": "Bernoulli epistemic uncertainty (p * (1 - p) * closure_harm_eur) bounded to <=20 crossings.",
        "uncertainty_proxy_basis": (
            "Bernoulli variance-weighted harm proxy p*(1-p)*H (max 0.25*H at p=0.5); "
            "evpi_symmetric_action_eur gives exact binary-action EVPI at action cost c=0.5*H."
        ),
        "prior_basis_note": (
            "Default status priors (confirmed=1.0, reported=0.75, suspected=0.50, open=0.10) "
            "are uncalibrated engineering priors unless failure_probs are supplied."
        ),
        "caveat_en": (
            "EVPI ranking uses assumed road-class traffic defaults and uncalibrated status priors "
            "when observations are missing; treat as field-inspection triage, not empirical loss."
        ),
        "caveat_bg": (
            "Класирането по VOI / EVPI използва допускания за трафик по клас път и некалибрирани "
            "априорни вероятности при липса на измервания; служи за приоритизиране на огледи, не като измерена щета."
        ),
        "recommendations": ranked[: max(1, min(top_n, MAX_CROSSINGS))],
    }
