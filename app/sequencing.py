"""Generalized repair sequencing and Value-of-Information (VOI) inspection ranking.

Implements Section 4 bitmask DP (exact for n <= 10) + insertion local search (for n > 10)
to minimize time-integrated indirect economic & isolation losses under optional hard hospital
travel-time caps and opt-in Phase 3 stock-depletion thresholds (`праг на запасите`), plus
Section 3.8 EVPI ranking for selecting which unverified crossing to inspect first.
"""
from __future__ import annotations

from typing import Any

from . import assumptions, costs

_PRIOR_DEFAULTS: dict[str, float] = {
    "confirmed": 1.0,
    "reported": 0.70,
    "suspected": 0.35,
}
_DP_EXACT_LIMIT = 10
_MAX_REPAIR_ITEMS = 25
_MAX_VOI_ITEMS = 15


class _SubsetEvaluator:
    """Memoized per-subset graph evaluator (isolation, hospital-cap violations, and active detours)."""

    def __init__(
        self,
        net,
        items: list[str],
        repair_days: dict[str, float],
        journeys: dict[str, float],
        *,
        occupancy: float,
        seasonal_multiplier: float,
        value_of_time_eur: float,
        daily_isolation_eur_per_person: float,
        voc_eur_per_km: float,
        co2_g_per_km: float,
        carbon_eur_per_tonne: float,
        emergency_logistics_eur_per_person_day: float,
        unserved_trip_eur: float | None,
        max_hospital_min_cap: float | None,
        stock_depletion_threshold_days: float | None,
        stock_depletion_multiplier: float,
    ) -> None:
        self.net = net
        self.items = items
        self.repair_days = repair_days
        self.journeys = journeys
        self.occupancy = occupancy
        self.seasonal_multiplier = seasonal_multiplier
        self.vot = value_of_time_eur
        self.iso_eur = daily_isolation_eur_per_person
        self.voc = voc_eur_per_km
        self.co2_g = co2_g_per_km
        self.carbon = carbon_eur_per_tonne
        self.logistics = emergency_logistics_eur_per_person_day
        self.unserved_eur = unserved_trip_eur
        self.cap_min = max_hospital_min_cap
        self.stock_thresh = stock_depletion_threshold_days
        self.stock_mult = stock_depletion_multiplier

        self.c_edges = {cid: net.closed_edges([cid]) for cid in items}
        t1_facs = costs._facilities_by_tier(net).get("life_critical") or []
        self.t1_nodes = list({f["node"] for f in t1_facs})
        self.base_h = net.times(self.t1_nodes) if self.t1_nodes else {}
        self.places = [
            (p["node"], float(p.get("population") or 0.0) * seasonal_multiplier, self.base_h.get(p["node"]))
            for p in net.data["places"]
        ]
        self._state_cache: dict[frozenset[str], dict[str, Any]] = {}
        self._edge_detour_cache: dict[tuple[str, frozenset[str]], tuple[float | None, float | None]] = {}

    def _crossing_detour(self, cid: str, closed_set: frozenset[str], closed_edges: frozenset[int]) -> tuple[float | None, float | None]:
        key = (cid, closed_set)
        if key in self._edge_detour_cache:
            return self._edge_detour_cache[key]
        worst_min: float | None = 0.0
        worst_km = 0.0
        for ei in self.c_edges[cid]:
            e = self.net.edges[ei]
            for a, b in self.net._edge_directions(ei):
                route = self.net.astar_route(a, {b}, closed_edges)
                if route is None:
                    self._edge_detour_cache[key] = (None, None)
                    return None, None
                worst_min = max(worst_min or 0.0, max(0.0, route["minutes"] - e["min"]))
                worst_km = max(worst_km, max(0.0, route["km"] - float(e.get("km") or 0.0)))
        res = (worst_min, worst_km)
        self._edge_detour_cache[key] = res
        return res

    def evaluate_subset(self, closed_set: frozenset[str]) -> dict[str, Any]:
        if closed_set in self._state_cache:
            return self._state_cache[closed_set]
        if not closed_set:
            zero = {
                "isolated_pop": 0.0, "cap_violation_pop": 0.0, "blocked_journeys_per_day": 0.0,
                "daily_detour_eur": 0.0, "daily_iso_eur": 0.0, "daily_unserved_eur": 0.0, "daily_total_eur": 0.0,
            }
            self._state_cache[closed_set] = zero
            return zero

        closed_edges = frozenset(ei for cid in closed_set for ei in self.c_edges[cid])
        scen_h = self.net.times(self.t1_nodes, closed_edges) if self.t1_nodes else {}
        iso_pop = 0.0
        cap_viol_pop = 0.0
        for node, pop, tb in self.places:
            if tb is None or pop <= 0:
                continue
            ts = scen_h.get(node)
            if ts is None:
                iso_pop += pop
                if self.cap_min is not None and tb <= self.cap_min:
                    cap_viol_pop += pop
            elif self.cap_min is not None and tb <= self.cap_min < ts:
                cap_viol_pop += pop

        daily_detour_eur = 0.0
        daily_unserved_eur = 0.0
        blocked_journeys = 0.0
        for cid in closed_set:
            j = self.journeys[cid]
            d_min, d_km = self._crossing_detour(cid, closed_set, closed_edges)
            if d_min is None:
                blocked_journeys += j
                if self.unserved_eur is not None:
                    daily_unserved_eur += j * self.unserved_eur
            else:
                ph_day = j * self.occupancy * (d_min / 60.0)
                vkm_day = j * (d_km or 0.0)
                co2_t_day = (vkm_day * self.co2_g) / 1_000_000.0
                daily_detour_eur += ph_day * self.vot + vkm_day * self.voc + co2_t_day * self.carbon

        daily_iso_eur = iso_pop * (self.iso_eur + self.logistics)
        out = {
            "isolated_pop": iso_pop,
            "cap_violation_pop": cap_viol_pop,
            "blocked_journeys_per_day": blocked_journeys,
            "daily_detour_eur": daily_detour_eur,
            "daily_iso_eur": daily_iso_eur,
            "daily_unserved_eur": daily_unserved_eur,
            "daily_total_eur": daily_detour_eur + daily_iso_eur + daily_unserved_eur,
        }
        self._state_cache[closed_set] = out
        return out

    def step_cost(self, state: dict[str, Any], start_day: float, dur_days: float) -> tuple[float, float, float]:
        """Return (total_eur, cap_violation_person_days, stock_surcharge_eur) over [start_day, start_day + dur_days]."""
        base = state["daily_total_eur"] * dur_days
        surcharge = 0.0
        if self.stock_thresh is not None and self.stock_mult > 1.0 and state["daily_iso_eur"] > 0:
            end_day = start_day + dur_days
            excess_days = max(0.0, end_day - max(start_day, self.stock_thresh))
            surcharge = state["daily_iso_eur"] * excess_days * (self.stock_mult - 1.0)
        return base + surcharge, state["cap_violation_pop"] * dur_days, surcharge

    def order_cost(self, order: list[str]) -> tuple[tuple[float, float], list[dict[str, Any]]]:
        """Simulate executing `order` sequentially with one crew; return ((cap_pd, total_eur), steps)."""
        remaining = set(self.items)
        t = 0.0
        cum_eur = 0.0
        cum_cap_pd = 0.0
        cum_stock = 0.0
        steps: list[dict[str, Any]] = []
        for idx, cid in enumerate(order, 1):
            st = self.evaluate_subset(frozenset(remaining))
            dur = self.repair_days[cid]
            step_eur, cap_pd, stock_eur = self.step_cost(st, t, dur)
            cum_eur += step_eur
            cum_cap_pd += cap_pd
            cum_stock += stock_eur
            steps.append({
                "step": idx,
                "crossing": cid,
                "name": self.net.crossings[cid]["name"],
                "start_day": round(t, 2),
                "end_day": round(t + dur, 2),
                "step_duration_days": round(dur, 2),
                "daily_loss_during_step_eur": round(st["daily_total_eur"]),
                "step_loss_eur": round(step_eur),
                "stock_depletion_surcharge_eur": round(stock_eur),
                "isolated_pop": round(st["isolated_pop"]),
                "cap_violation_pop": round(st["cap_violation_pop"]),
                "blocked_journeys_per_day": round(st["blocked_journeys_per_day"], 1),
                "cum_loss_eur": round(cum_eur),
            })
            remaining.remove(cid)
            t += dur
        return (cum_cap_pd, cum_eur), steps


def _greedy_order(ev: _SubsetEvaluator) -> list[str]:
    remaining = set(ev.items)
    t = 0.0
    order: list[str] = []
    while remaining:
        cur_state = ev.evaluate_subset(frozenset(remaining))
        best_score = None
        best_cid = None
        for cid in sorted(remaining):
            after = ev.evaluate_subset(frozenset(remaining - {cid}))
            dur = ev.repair_days[cid]
            cap_drop = (cur_state["cap_violation_pop"] - after["cap_violation_pop"]) / dur
            loss_drop = (cur_state["daily_total_eur"] - after["daily_total_eur"]) / dur
            score = (cap_drop, loss_drop)
            if best_score is None or score > best_score:
                best_score = score
                best_cid = cid
        assert best_cid is not None
        order.append(best_cid)
        remaining.remove(best_cid)
        t += ev.repair_days[best_cid]
    return order


def _dp_exact(ev: _SubsetEvaluator) -> list[str]:
    items = ev.items
    m = len(items)
    all_mask = (1 << m) - 1
    durs = [ev.repair_days[cid] for cid in items]
    best: dict[int, tuple[tuple[float, float], list[int]]] = {0: ((0.0, 0.0), [])}

    for mask in range(1 << m):
        if mask not in best:
            continue
        (cap_so_far, eur_so_far), path = best[mask]
        t_start = sum(durs[i] for i in range(m) if mask & (1 << i))
        closed_set = frozenset(items[i] for i in range(m) if not (mask & (1 << i)))
        st = ev.evaluate_subset(closed_set)
        for i in range(m):
            if mask & (1 << i):
                continue
            step_eur, cap_pd, _ = ev.step_cost(st, t_start, durs[i])
            cand_val = (cap_so_far + cap_pd, eur_so_far + step_eur)
            nxt = mask | (1 << i)
            if nxt not in best or cand_val < best[nxt][0]:
                best[nxt] = (cand_val, path + [i])
    _, opt_idx = best[all_mask]
    return [items[i] for i in opt_idx]


def _insertion_local_search(ev: _SubsetEvaluator, seed_order: list[str]) -> list[str]:
    order = list(seed_order)
    best_score, _ = ev.order_cost(order)
    improved = True
    while improved:
        improved = False
        for i in range(len(order)):
            cand_base = order[:i] + order[i + 1:]
            item = order[i]
            for j in range(len(order)):
                if j == i:
                    continue
                trial = cand_base[:j] + [item] + cand_base[j:]
                score, _ = ev.order_cost(trial)
                if score < (best_score[0] - 1e-6, best_score[1] - 1e-6):
                    order, best_score, improved = trial, score, True
                    break
            if improved:
                break
    return order


def _build_evaluator(
    net,
    crossings: list[str],
    repair_days: dict[str, float] | None,
    journeys_per_crossing: dict[str, float] | None,
    *,
    occupancy: float,
    seasonal_multiplier: float,
    value_of_time_eur: float,
    daily_isolation_eur_per_person: float,
    voc_eur_per_km: float,
    co2_g_per_km: float,
    carbon_eur_per_tonne: float,
    emergency_logistics_eur_per_person_day: float,
    unserved_trip_eur: float | None,
    max_hospital_min_cap: float | None,
    stock_depletion_threshold_days: float | None,
    stock_depletion_multiplier: float,
) -> tuple[_SubsetEvaluator, list[str]]:
    items = list(dict.fromkeys(crossings))
    if not items:
        raise ValueError("Provide at least 1 crossing for sequencing.")
    if len(items) > _MAX_REPAIR_ITEMS:
        raise ValueError(f"At most {_MAX_REPAIR_ITEMS} crossings allowed per sequence request.")
    unknown = [c for c in items if c not in net.crossings]
    if unknown:
        raise ValueError(f"Unknown crossing id(s): {', '.join(unknown)}")

    days_map: dict[str, float] = {}
    j_map: dict[str, float] = {}
    for cid in items:
        d = float((repair_days or {}).get(cid, 1.0))
        if not (0 < d <= 90):
            raise ValueError(f"repair_days[{cid}] must be between 0 and 90")
        days_map[cid] = d
        if journeys_per_crossing and cid in journeys_per_crossing:
            jv = float(journeys_per_crossing[cid])
            if not (0 <= jv <= 200000):
                raise ValueError(f"journeys_per_crossing[{cid}] must be between 0 and 200000")
            j_map[cid] = jv
        else:
            j_map[cid] = float(costs._default_traffic_for_edges(net, net.closed_edges([cid])))

    ev = _SubsetEvaluator(
        net, items, days_map, j_map,
        occupancy=occupancy, seasonal_multiplier=seasonal_multiplier, value_of_time_eur=value_of_time_eur,
        daily_isolation_eur_per_person=daily_isolation_eur_per_person, voc_eur_per_km=voc_eur_per_km,
        co2_g_per_km=co2_g_per_km, carbon_eur_per_tonne=carbon_eur_per_tonne,
        emergency_logistics_eur_per_person_day=emergency_logistics_eur_per_person_day,
        unserved_trip_eur=unserved_trip_eur, max_hospital_min_cap=max_hospital_min_cap,
        stock_depletion_threshold_days=stock_depletion_threshold_days,
        stock_depletion_multiplier=stock_depletion_multiplier,
    )
    return ev, items


def sequence_repairs(
    net,
    crossings: list[str],
    *,
    repair_days: dict[str, float] | None = None,
    journeys_per_crossing: dict[str, float] | None = None,
    occupancy: float = assumptions.DEFAULT_OCCUPANCY,
    seasonal_multiplier: float = assumptions.SEASONAL_MULTIPLIER_DEFAULT,
    value_of_time_eur: float = assumptions.DEFAULT_VALUE_OF_TIME_EUR,
    daily_isolation_eur_per_person: float = assumptions.DEFAULT_DAILY_ISOLATION_COST_EUR,
    voc_eur_per_km: float = assumptions.DEFAULT_VEHICLE_OPERATING_COST_EUR_KM,
    co2_g_per_km: float = assumptions.DEFAULT_CO2_G_PER_VEH_KM,
    carbon_eur_per_tonne: float = assumptions.DEFAULT_CARBON_PRICE_EUR_PER_TONNE,
    emergency_logistics_eur_per_person_day: float = assumptions.DEFAULT_EMERGENCY_LOGISTICS_EUR_PER_PERSON_DAY,
    unserved_trip_eur: float | None = None,
    max_hospital_min_cap: float | None = None,
    stock_depletion_threshold_days: float | None = None,
    stock_depletion_multiplier: float = 1.0,
) -> dict[str, Any]:
    """Optimize single-crew repair sequence minimizing time-integrated loss under optional hospital caps."""
    ev, items = _build_evaluator(
        net, crossings, repair_days, journeys_per_crossing,
        occupancy=occupancy, seasonal_multiplier=seasonal_multiplier, value_of_time_eur=value_of_time_eur,
        daily_isolation_eur_per_person=daily_isolation_eur_per_person, voc_eur_per_km=voc_eur_per_km,
        co2_g_per_km=co2_g_per_km, carbon_eur_per_tonne=carbon_eur_per_tonne,
        emergency_logistics_eur_per_person_day=emergency_logistics_eur_per_person_day,
        unserved_trip_eur=unserved_trip_eur, max_hospital_min_cap=max_hospital_min_cap,
        stock_depletion_threshold_days=stock_depletion_threshold_days,
        stock_depletion_multiplier=stock_depletion_multiplier,
    )
    greedy_order = _greedy_order(ev)
    (g_cap_pd, g_eur), _ = ev.order_cost(greedy_order)

    if len(items) <= _DP_EXACT_LIMIT:
        method = "exact_bitmask_dp"
        opt_order = _dp_exact(ev)
    else:
        method = "insertion_local_search"
        opt_order = _insertion_local_search(ev, greedy_order)

    (opt_cap_pd, opt_eur), steps = ev.order_cost(opt_order)
    stock_total = sum(s["stock_depletion_surcharge_eur"] for s in steps)
    gap_pct = round((g_eur / opt_eur - 1.0) * 100.0, 2) if opt_eur > 0 else 0.0

    return {
        "conditional": True,
        "method": method,
        "crossings": items,
        "optimal_order": opt_order,
        "greedy_order": greedy_order,
        "cumulative_loss_eur": round(opt_eur),
        "greedy_loss_eur": round(g_eur),
        "greedy_gap_pct": gap_pct,
        "cap_violation_person_days": round(opt_cap_pd),
        "stock_depletion_surcharge_eur": stock_total,
        "steps": steps,
        "traffic_defaults_applied": [c for c in items if not (journeys_per_crossing and c in journeys_per_crossing)],
    }


def rank_inspection_voi(
    net,
    confirmed_crossings: list[str],
    unverified_crossings: dict[str, float | str],
    *,
    repair_days: dict[str, float] | None = None,
    journeys_per_crossing: dict[str, float] | None = None,
    occupancy: float = assumptions.DEFAULT_OCCUPANCY,
    seasonal_multiplier: float = assumptions.SEASONAL_MULTIPLIER_DEFAULT,
    value_of_time_eur: float = assumptions.DEFAULT_VALUE_OF_TIME_EUR,
    daily_isolation_eur_per_person: float = assumptions.DEFAULT_DAILY_ISOLATION_COST_EUR,
    voc_eur_per_km: float = assumptions.DEFAULT_VEHICLE_OPERATING_COST_EUR_KM,
    co2_g_per_km: float = assumptions.DEFAULT_CO2_G_PER_VEH_KM,
    carbon_eur_per_tonne: float = assumptions.DEFAULT_CARBON_PRICE_EUR_PER_TONNE,
    emergency_logistics_eur_per_person_day: float = assumptions.DEFAULT_EMERGENCY_LOGISTICS_EUR_PER_PERSON_DAY,
    unserved_trip_eur: float | None = None,
    max_hospital_min_cap: float | None = None,
    stock_depletion_threshold_days: float | None = None,
    stock_depletion_multiplier: float = 1.0,
) -> dict[str, Any]:
    """Rank unverified crossings by Expected Value of Perfect Information (Section 3.8 scout priority)."""
    if len(unverified_crossings) > _MAX_VOI_ITEMS:
        raise ValueError(f"At most {_MAX_VOI_ITEMS} unverified crossings supported for VOI ranking.")
    confirmed = [c for c in dict.fromkeys(confirmed_crossings) if c in net.crossings]
    common_kw = dict(
        repair_days=repair_days,
        journeys_per_crossing=journeys_per_crossing,
        occupancy=occupancy,
        seasonal_multiplier=seasonal_multiplier,
        value_of_time_eur=value_of_time_eur,
        daily_isolation_eur_per_person=daily_isolation_eur_per_person,
        voc_eur_per_km=voc_eur_per_km,
        co2_g_per_km=co2_g_per_km,
        carbon_eur_per_tonne=carbon_eur_per_tonne,
        emergency_logistics_eur_per_person_day=emergency_logistics_eur_per_person_day,
        unserved_trip_eur=unserved_trip_eur,
        max_hospital_min_cap=max_hospital_min_cap,
        stock_depletion_threshold_days=stock_depletion_threshold_days,
        stock_depletion_multiplier=stock_depletion_multiplier,
    )
    base_order = sequence_repairs(net, confirmed, **common_kw)["optimal_order"] if confirmed else []

    candidates: list[dict[str, Any]] = []
    for cid, spec in unverified_crossings.items():
        if cid in confirmed:
            continue
        if cid not in net.crossings:
            raise ValueError(f"Unknown crossing id: {cid}")
        if isinstance(spec, str):
            p_fail = _PRIOR_DEFAULTS.get(spec.lower(), 0.5)
            prior_src = f"assumed_{spec.lower()}_prior"
        else:
            p_fail = float(spec)
            if not (0.0 <= p_fail <= 1.0):
                raise ValueError(f"Failure probability for {cid} must be between 0 and 1")
            prior_src = "caller_supplied_prior"

        seq_closed = sequence_repairs(net, confirmed + [cid], **common_kw)
        ev, _ = _build_evaluator(
            net, confirmed + [cid], repair_days, journeys_per_crossing,
            occupancy=occupancy, seasonal_multiplier=seasonal_multiplier, value_of_time_eur=value_of_time_eur,
            daily_isolation_eur_per_person=daily_isolation_eur_per_person, voc_eur_per_km=voc_eur_per_km,
            co2_g_per_km=co2_g_per_km, carbon_eur_per_tonne=carbon_eur_per_tonne,
            emergency_logistics_eur_per_person_day=emergency_logistics_eur_per_person_day,
            unserved_trip_eur=unserved_trip_eur, max_hospital_min_cap=max_hospital_min_cap,
            stock_depletion_threshold_days=stock_depletion_threshold_days,
            stock_depletion_multiplier=stock_depletion_multiplier,
        )
        all_closed_state = ev.evaluate_subset(frozenset(confirmed + [cid]))
        if confirmed:
            (naive_cap_pd, naive_eur), _ = ev.order_cost(base_order + [cid])
            evpi_eur = round(p_fail * max(0.0, naive_eur - seq_closed["cumulative_loss_eur"]))
            evpi_cap_pd = round(p_fail * max(0.0, naive_cap_pd - seq_closed["cap_violation_person_days"]))
        else:
            evpi_eur = 0
            evpi_cap_pd = 0
        expected_consequence_eur = round(p_fail * all_closed_state["daily_total_eur"])
        plan_flipped = bool(confirmed) and (seq_closed["optimal_order"] != (base_order + [cid]))
        candidates.append({
            "crossing": cid,
            "name": net.crossings[cid]["name"],
            "prior_failure_prob": round(p_fail, 2),
            "prior_source": prior_src,
            "evpi_eur": evpi_eur,
            "evpi_cap_person_days": evpi_cap_pd,
            "expected_daily_consequence_eur": expected_consequence_eur,
            "isolated_pop_if_closed": round(all_closed_state["isolated_pop"]),
            "plan_flipped_if_closed": plan_flipped,
            "new_first_crossing": seq_closed["optimal_order"][0],
        })

    candidates.sort(
        key=lambda r: (
            -r["evpi_cap_person_days"],
            -r["evpi_eur"],
            -int(r["plan_flipped_if_closed"]),
            -r["expected_daily_consequence_eur"],
            -r["isolated_pop_if_closed"] * r["prior_failure_prob"],
            r["crossing"],
        )
    )
    return {
        "conditional": True,
        "confirmed_crossings": confirmed,
        "top_to_inspect": candidates[0]["crossing"] if candidates else None,
        "candidates": candidates,
        "prior_defaults": dict(_PRIOR_DEFAULTS),
        "note": (
            "EVPI measures expected avoidable indirect-cost regret if confirming this unverified crossing "
            "changes the optimal repair schedule. When zero confirmed closures exist, ranks by expected daily consequence."
        ),
    }
