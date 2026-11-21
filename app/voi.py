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
        detour_harm_eur = 0.0
        if detour_min is not None and affected_places > 0:
            est_trips = max(200.0, affected_places * 350.0) * days
            detour_harm_eur = est_trips * assumptions.DEFAULT_OCCUPANCY * (detour_min / 60.0) * value_of_time_eur
        elif hosp_lost > 0:
            detour_harm_eur = hosp_lost * days * value_of_time_eur

        hospital_impact = hosp_lost + iso_pop
        harm_eur = iso_harm_eur + detour_harm_eur
        evpi_eur = round(p_fail * (1.0 - p_fail) * harm_eur)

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
            "settlements_affected": affected_places,
            "detour_min": round(detour_min, 1) if detour_min is not None else None,
            "closure_harm_eur": round(harm_eur),
            "evpi_eur": evpi_eur,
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
        "recommendations": ranked[: max(1, min(top_n, MAX_CROSSINGS))],
    }
