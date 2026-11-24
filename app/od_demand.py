"""Population-weighted origin-destination (OD) gravity model for C1 detour delay (§4.2, A1).

Computes no-closure baseline shortest paths and crossing traversal sets once per network extract,
weights OD pairs by
    w_ij = pop_i * pop_j * exp(-beta * t0_ij)
and anchors baseline flows once on the no-closure graph from either per-crossing traffic counts
(`crossing_traffic`, veh/day per crossing) or scenario-wide scalar `journeys`.
Closures only partition fixed baseline flows into unaffected, reroutable (delta_T -> C1), and
severed (unserved missed trips, reported separately and never merged into C1); flows traversing
multiple closed crossings are counted once.
"""
from __future__ import annotations

import math
import weakref
from dataclasses import dataclass, replace
from typing import Any

from . import assumptions


@dataclass(frozen=True)
class ODModel:
    region: str
    beta: float
    nodes: tuple[int, ...]
    pops: dict[int, float]
    names: dict[int, str]
    base: dict[int, dict[int, float]]
    pair_crossings: dict[tuple[int, int], frozenset[str]]
    edge_to_crossings: dict[int, frozenset[str]]
    all_pairs: tuple[tuple[int, int, float, frozenset[str]], ...]
    unknown_population_places: tuple[str, ...]
    excluded_population_nodes: int
    excluded_places: tuple[tuple[int, str, float], ...] = ()
    known_population: float = 0.0
    max_places: int = 50


_OD_CACHE: dict[tuple[int, float, int], tuple[weakref.ReferenceType, ODModel]] = {}
_OD_BASE_CACHE: dict[tuple[int, int], tuple[weakref.ReferenceType, ODModel]] = {}
_COVERAGE_BASE: dict[int, tuple[weakref.ReferenceType, dict[int, float]]] = {}


def _baseline_to_modelled(od: ODModel, net) -> dict[int, float]:
    cached = _COVERAGE_BASE.get(id(od))
    if cached is not None and cached[0]() is od:
        return cached[1]
    times = net.times(od.nodes, frozenset(), reverse=True)
    if len(_COVERAGE_BASE) >= 32:
        _COVERAGE_BASE.clear()
    _COVERAGE_BASE[id(od)] = (weakref.ref(od), times)
    return times


def build_od(net, *, beta: float = assumptions.OD_GRAVITY_BETA, max_places: int = 50) -> ODModel:
    """Build (and cache per network instance) baseline place-to-place travel times and crossing paths."""
    key = (id(net), float(beta), int(max_places))
    cached = _OD_CACHE.get(key)
    if cached is not None and cached[0]() is net:
        return cached[1]

    base_key = (id(net), int(max_places))
    base_cached = _OD_BASE_CACHE.get(base_key)
    if base_cached is not None and base_cached[0]() is net:
        model = replace(base_cached[1], beta=float(beta))
        if len(_OD_CACHE) >= 32:
            _OD_CACHE.clear()
        _OD_CACHE[key] = (weakref.ref(net), model)
        return model

    raw_e2c: dict[int, set[str]] = {}
    for cid, crossing in (getattr(net, "crossings", None) or {}).items():
        for ei in crossing.get("edges") or ():
            raw_e2c.setdefault(int(ei), set()).add(str(cid))
    edge_to_crossings = {ei: frozenset(cids) for ei, cids in raw_e2c.items()}

    # Merge places sharing the same snapped graph node (sum population, keep largest place name)
    by_node: dict[int, list[tuple[float, str]]] = {}
    unknown_population_places: list[str] = []
    for p in net.data.get("places") or []:
        if p.get("population") is None:
            unknown_population_places.append(str(p.get("name") or p["node"]))
        pop = float(p.get("population") or 0.0)
        if pop <= 0:
            continue
        nd = int(p["node"])
        by_node.setdefault(nd, []).append((pop, str(p.get("name") or nd)))

    all_ranked = sorted(
        (
            (sum(pop for pop, _ in rows), max(rows, key=lambda r: r[0])[1], nd)
            for nd, rows in by_node.items()
        ),
        key=lambda item: (-item[0], item[2]),
    )
    ranked = all_ranked[:max_places]
    excluded_places = tuple((nd, name, pop) for pop, name, nd in all_ranked[max_places:])

    nodes = tuple(nd for _, _, nd in ranked)
    pops = {nd: pop for pop, _, nd in ranked}
    names = {nd: name for _, name, nd in ranked}
    node_set = set(nodes)

    base: dict[int, dict[int, float]] = {}
    pair_crossings: dict[tuple[int, int], frozenset[str]] = {}
    all_pairs_list: list[tuple[int, int, float, frozenset[str]]] = []

    for origin in nodes:
        tmap, _orig, via = net.tree([origin], frozenset(), reverse=False)
        origin_base: dict[int, float] = {}
        for dst in node_set:
            if dst == origin or dst not in tmap:
                continue
            t0 = float(tmap[dst])
            origin_base[dst] = t0
            used_cids: set[str] = set()
            cur = dst
            while cur != origin and cur in via:
                ei, prev_node = via[cur]
                if ei in edge_to_crossings:
                    used_cids.update(edge_to_crossings[ei])
                cur = prev_node
            cs = frozenset(used_cids)
            pair_crossings[(origin, dst)] = cs
            all_pairs_list.append((origin, dst, t0, cs))
        base[origin] = origin_base

    model = ODModel(
        region=str(net.data.get("region") or "unknown"),
        beta=float(beta),
        nodes=nodes,
        pops=pops,
        names=names,
        base=base,
        pair_crossings=pair_crossings,
        edge_to_crossings=edge_to_crossings,
        all_pairs=tuple(all_pairs_list),
        unknown_population_places=tuple(unknown_population_places),
        excluded_population_nodes=len(by_node) - len(ranked),
        excluded_places=excluded_places,
        known_population=float(sum(pop for pop, _, _ in all_ranked)),
        max_places=int(max_places),
    )
    if len(_OD_BASE_CACHE) >= 32:
        _OD_BASE_CACHE.clear()
    _OD_BASE_CACHE[base_key] = (weakref.ref(net), model)
    if len(_OD_CACHE) >= 32:
        _OD_CACHE.clear()
    _OD_CACHE[key] = (weakref.ref(net), model)
    return model


def _weighted_quantile(pairs: list[tuple[float, float]], q: float) -> float:
    """Weighted quantile q in [0, 1] over list of (value, weight)."""
    if not pairs:
        return 0.0
    ordered = sorted(pairs, key=lambda x: x[0])
    total_w = sum(w for _, w in ordered)
    if total_w <= 0:
        return 0.0
    cutoff = q * total_w
    acc = 0.0
    for val, w in ordered:
        acc += w
        if acc >= cutoff:
            return val
    return ordered[-1][0]


def _baseline_flows(
    od: ODModel,
    beta_val: float,
    *,
    journeys: float | None,
    crossing_traffic: dict[str, float] | None,
) -> tuple[str, list[float], list[float | None], float | None, dict[str, dict[str, Any]] | None]:
    """Compute fixed no-closure baseline pair flows once without closure-set renormalization."""
    weights = [
        od.pops[origin] * od.pops[dst] * math.exp(-beta_val * t0)
        for origin, dst, t0, _cs in od.all_pairs
    ]

    if crossing_traffic:
        ct_keys = set(crossing_traffic.keys())
        w_by_crossing: dict[str, float] = {cid: 0.0 for cid in crossing_traffic}
        for (_origin, _dst, _t0, cs), w in zip(od.all_pairs, weights):
            for cid in cs:
                if cid in ct_keys:
                    w_by_crossing[cid] += w

        k_c = {
            cid: (float(vol) / w_by_crossing[cid] if w_by_crossing[cid] > 0.0 else 0.0)
            for cid, vol in crossing_traffic.items()
        }
        flows: list[float | None] = []
        for (_origin, _dst, _t0, cs), w in zip(od.all_pairs, weights):
            matched = [cid for cid in cs if cid in k_c]
            if matched:
                flows.append((sum(k_c[c] for c in matched) / len(matched)) * w)
            else:
                flows.append(None)

        baseline_total = sum(f for f in flows if f is not None)
        residuals: dict[str, dict[str, Any]] = {}
        for cid, vol in sorted(crossing_traffic.items()):
            assigned = sum(
                f for (_o, _d, _t0, cs), f in zip(od.all_pairs, flows)
                if f is not None and cid in cs
            )
            entry: dict[str, Any] = {
                "entered": round(float(vol), 1),
                "assigned": round(assigned, 1),
                "residual": round(assigned - float(vol), 1),
                "mismatch": not math.isclose(assigned, float(vol), rel_tol=1e-9, abs_tol=1e-6),
            }
            if w_by_crossing.get(cid, 0.0) <= 0.0:
                entry["note"] = "no place-to-place baseline OD path uses this crossing"
            residuals[cid] = entry
        return "crossing_traffic", weights, flows, baseline_total, residuals

    if journeys is not None:
        w_base = sum(weights)
        scale = float(journeys) / w_base if w_base > 0.0 else 0.0
        flows = [scale * w for w in weights]
        return "journeys", weights, flows, sum(flows), None

    return "unknown", weights, [None] * len(od.all_pairs), None, None


def _crossing_pair_index(
    od: ODModel, weights: list[float], ct_keys: set[str] | dict[str, float]
) -> tuple[dict[str, float], dict[str, list[int]]]:
    w_by_crossing: dict[str, float] = {cid: 0.0 for cid in ct_keys}
    pairs_by_crossing: dict[str, list[int]] = {cid: [] for cid in ct_keys}
    for idx, ((_o, _d, _t0, cs), w) in enumerate(zip(od.all_pairs, weights)):
        for cid in cs:
            if cid in w_by_crossing:
                w_by_crossing[cid] += w
                pairs_by_crossing[cid].append(idx)
    return w_by_crossing, pairs_by_crossing


def ipf_calibrate_flows(
    od: ODModel,
    crossing_traffic: dict[str, float],
    *,
    beta: float | None = None,
    max_iter: int = 60,
    tol: float = 1e-6,
) -> dict[str, Any]:
    """Multiplicative Iterative Proportional Fitting (Furness projection) over OD pairs traversing counted crossings."""
    eff_beta = od.beta if beta is None else float(beta)
    ct = {str(k): float(v) for k, v in crossing_traffic.items()}
    if not ct:
        weights = [
            od.pops[origin] * od.pops[dst] * math.exp(-eff_beta * t0)
            for origin, dst, t0, _cs in od.all_pairs
        ]
        return {
            "weights": weights,
            "flows": [None] * len(od.all_pairs),
            "residuals": {},
            "converged": True,
            "feasible": True,
            "iterations": 0,
            "max_abs_residual": 0.0,
            "max_rel_residual": 0.0,
            "baseline_total": 0.0,
        }

    _, weights, init_flows, _, _ = _baseline_flows(
        od, eff_beta, journeys=None, crossing_traffic=ct
    )
    flows = list(init_flows)
    w_by_crossing, pairs_by_crossing = _crossing_pair_index(od, weights, ct)
    active = [cid for cid in sorted(ct) if w_by_crossing[cid] > 0.0]

    iterations = 0
    converged = not active
    for it in range(1, max(0, max_iter) + 1):
        iterations = it
        max_step_change = 0.0
        for cid in active:
            target = ct[cid]
            idxs = pairs_by_crossing[cid]
            if target == 0.0:
                for i in idxs:
                    f = flows[i]
                    if f is not None and f != 0.0:
                        max_step_change = max(max_step_change, abs(f))
                        flows[i] = 0.0
                continue
            current = sum(flows[i] for i in idxs if flows[i] is not None)
            if current <= 0.0:
                continue
            scale = target / current
            for i in idxs:
                f = flows[i]
                if f is not None:
                    nf = f * scale
                    max_step_change = max(max_step_change, abs(nf - f))
                    flows[i] = nf
        if max_step_change <= tol:
            converged = True
            break

    residuals: dict[str, dict[str, Any]] = {}
    max_abs_residual = 0.0
    max_rel_residual = 0.0
    for cid, vol in sorted(ct.items()):
        assigned = sum(flows[i] for i in pairs_by_crossing[cid] if flows[i] is not None)
        diff = assigned - vol
        entry: dict[str, Any] = {
            "entered": round(vol, 1),
            "assigned": round(assigned, 1),
            "residual": round(diff, 1),
            "mismatch": not math.isclose(assigned, vol, rel_tol=1e-9, abs_tol=1e-6),
        }
        if w_by_crossing[cid] <= 0.0:
            entry["note"] = "no place-to-place baseline OD path uses this crossing"
        else:
            abs_res = abs(diff)
            rel_res = abs_res / vol if vol > 0.0 else (0.0 if abs_res <= 1e-9 else 1.0)
            max_abs_residual = max(max_abs_residual, abs_res)
            max_rel_residual = max(max_rel_residual, rel_res)
        residuals[cid] = entry

    feasible = (max_abs_residual <= 1e-2) or (max_rel_residual <= 1e-3)
    baseline_total = sum(f for f in flows if f is not None)
    return {
        "weights": weights,
        "flows": flows,
        "residuals": residuals,
        "converged": converged,
        "feasible": feasible,
        "iterations": iterations,
        "max_abs_residual": round(max_abs_residual, 6),
        "max_rel_residual": round(max_rel_residual, 6),
        "baseline_total": baseline_total,
    }


def leave_one_out_traffic_validation(
    od: ODModel,
    crossing_traffic: dict[str, float],
    *,
    beta: float | None = None,
    crossing_names: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Leave-one-out validation predicting each crossing's count from remaining fitted crossings."""
    eff_beta = od.beta if beta is None else float(beta)
    ct = {str(k): float(v) for k, v in crossing_traffic.items()}
    weights = [
        od.pops[origin] * od.pops[dst] * math.exp(-eff_beta * t0)
        for origin, dst, t0, _cs in od.all_pairs
    ]
    w_by_crossing, pairs_by_crossing = _crossing_pair_index(od, weights, ct)
    supported = [cid for cid in sorted(ct) if w_by_crossing[cid] > 0.0]

    rows: list[dict[str, Any]] = []
    raw_abs_errors: list[float] = []
    raw_pct_errors: list[float] = []

    for h in supported:
        others = {k: v for k, v in ct.items() if k != h}
        ipf = ipf_calibrate_flows(od, others, beta=eff_beta)
        flows = ipf["flows"]
        fitted_flow_sum = sum(f for f in flows if f is not None)
        fitted_w_sum = sum(w for w, f in zip(weights, flows) if f is not None)
        global_scale = (fitted_flow_sum / fitted_w_sum) if fitted_w_sum > 0.0 else None

        observed = ct[h]
        predicted_val: float | None = None
        abs_err_val: float | None = None
        pct_err_val: float | None = None

        if global_scale is not None:
            pred = 0.0
            has_pos = False
            for idx in pairs_by_crossing[h]:
                w = weights[idx]
                if w > 0.0:
                    has_pos = True
                f = flows[idx]
                pred += f if f is not None else w * global_scale
            if has_pos:
                err = abs(pred - observed)
                raw_abs_errors.append(err)
                predicted_val = round(pred, 1)
                abs_err_val = round(err, 1)
                if observed > 0.0:
                    pct = (err / observed) * 100.0
                    raw_pct_errors.append(pct)
                    pct_err_val = round(pct, 2)

        rows.append({
            "crossing": h,
            "name": (crossing_names or {}).get(h) or h,
            "observed": round(observed, 1),
            "predicted": predicted_val,
            "abs_error": abs_err_val,
            "pct_error": pct_err_val,
        })

    return {
        "rows": rows,
        "evaluated_crossings": len(raw_abs_errors),
        "mape_pct": round(sum(raw_pct_errors) / len(raw_pct_errors), 2) if raw_pct_errors else None,
        "mae_veh_day": round(sum(raw_abs_errors) / len(raw_abs_errors), 1) if raw_abs_errors else None,
        "max_abs_error": round(max(raw_abs_errors), 1) if raw_abs_errors else None,
    }


def calibrate_gravity_beta(
    net,
    crossing_traffic: dict[str, float],
    *,
    beta_grid: list[float] | None = None,
) -> dict[str, Any]:
    """Select gravity impedance beta minimizing leave-one-out traffic error over a bounded grid."""
    if not isinstance(crossing_traffic, dict) or not crossing_traffic:
        raise ValueError("crossing_traffic must be a non-empty mapping of crossing_id -> veh/day")
    ct: dict[str, float] = {}
    for k, v in crossing_traffic.items():
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)) or float(v) < 0.0:
            raise ValueError(f"crossing_traffic[{k!r}] must be a finite non-negative number")
        ct[str(k)] = float(v)

    default_beta = float(assumptions.OD_GRAVITY_BETA)
    if beta_grid is None:
        lo, hi = assumptions.OD_GRAVITY_BETA_BAND
        grid_betas = [round(lo + i * (hi - lo) / 16.0, 6) for i in range(17)]
    else:
        if not beta_grid:
            raise ValueError("beta_grid must not be empty")
        cleaned: list[float] = []
        for b in beta_grid:
            if isinstance(b, bool) or not isinstance(b, (int, float)) or not math.isfinite(float(b)):
                raise ValueError("beta_grid values must be finite numbers within (0.0, 1.0]")
            bf = float(b)
            if not (0.0 < bf <= 1.0):
                raise ValueError(f"beta_grid value {bf} must be within (0.0, 1.0]")
            cleaned.append(bf)
        grid_betas = sorted(dict.fromkeys(cleaned))

    crossings_map = getattr(net, "crossings", None) or {}
    crossing_names = {str(cid): str((c or {}).get("name") or cid) for cid, c in crossings_map.items()}

    loo_by_beta: dict[float, dict[str, Any]] = {}
    grid_rows: list[dict[str, Any]] = []
    for b in grid_betas:
        od_b = build_od(net, beta=b)
        loo_b = leave_one_out_traffic_validation(od_b, ct, beta=b, crossing_names=crossing_names)
        loo_by_beta[b] = loo_b
        grid_rows.append({
            "beta": b,
            "mape_pct": loo_b["mape_pct"],
            "mae_veh_day": loo_b["mae_veh_day"],
        })

    default_loo = loo_by_beta.get(default_beta)
    if default_loo is None:
        od_def = build_od(net, beta=default_beta)
        default_loo = leave_one_out_traffic_validation(od_def, ct, beta=default_beta, crossing_names=crossing_names)

    best_entry = min(
        grid_rows,
        key=lambda g: (
            g["mape_pct"] if g["mape_pct"] is not None else math.inf,
            g["mae_veh_day"] if g["mae_veh_day"] is not None else math.inf,
            abs(g["beta"] - default_beta),
            g["beta"],
        ),
    )
    best_beta = float(best_entry["beta"])
    best_loo = loo_by_beta[best_beta]
    best_ipf = ipf_calibrate_flows(build_od(net, beta=best_beta), ct, beta=best_beta)

    eval_n = int(best_loo["evaluated_crossings"])
    low_power = eval_n < 3
    if low_power:
        caveat_en = (
            f"Low-power warning: only {eval_n} crossing(s) with baseline OD paths were evaluated (< 3); "
            "leave-one-out gravity calibration fits spatial impedance within the modelled OD graph rather than "
            "observing true origin-destination surveys or through-traffic."
        )
        caveat_bg = (
            f"Предупреждение за ниска мощност: оценени са само {eval_n} прехода с базови OD маршрути (< 3); "
            "крос-валидацията с изключване на един участък настройва пространственото съпротивление в моделирания "
            "OD граф, вместо да наблюдава действителни анкети произход–назначение или транзитен трафик."
        )
    else:
        caveat_en = (
            f"Leave-one-out gravity calibration across {eval_n} crossing(s) fits spatial impedance within the "
            "modelled OD graph; it does not observe true origin-destination surveys or through-traffic."
        )
        caveat_bg = (
            f"Крос-валидацията с изключване на един участък върху {eval_n} прехода настройва пространственото "
            "съпротивление в моделирания OD граф; тя не наблюдава действителни анкети произход–назначение или транзитен трафик."
        )

    def_mape = default_loo["mape_pct"]
    best_mape = best_loo["mape_pct"]
    improvement = round(def_mape - best_mape, 2) if (def_mape is not None and best_mape is not None) else None

    loo_rows = [
        {
            "crossing": b_row["crossing"],
            "name": (crossings_map.get(b_row["crossing"]) or {}).get("name", b_row["crossing"]) or b_row["crossing"],
            "observed": b_row["observed"],
            "predicted_default": d_row["predicted"],
            "predicted_best": b_row["predicted"],
            "pct_error_best": b_row["pct_error"],
        }
        for d_row, b_row in zip(default_loo["rows"], best_loo["rows"])
    ]

    return {
        "region": str(net.data.get("region") or "unknown"),
        "evaluated_crossings": eval_n,
        "default_beta": default_beta,
        "default_beta_mape_pct": def_mape,
        "best_beta": best_beta,
        "best_beta_mape_pct": best_mape,
        "improvement_pct_points": improvement,
        "ipf_feasible": best_ipf["feasible"],
        "ipf_converged": best_ipf["converged"],
        "ipf_max_abs_residual": best_ipf["max_abs_residual"],
        "low_power_warning": low_power,
        "caveat_en": caveat_en,
        "caveat_bg": caveat_bg,
        "loo_rows": loo_rows,
        "ipf_residuals": best_ipf["residuals"],
        "grid": grid_rows,
    }


def _score_beta(
    od: ODModel,
    statuses: list[tuple[str, float]],
    beta_val: float,
    *,
    journeys: float | None,
    crossing_traffic: dict[str, float] | None,
    closed_crossings: list[str],
    occupancy: float,
    hours: float,
    calibrate_counts: bool = False,
) -> dict[str, Any]:
    ipf_cal: dict[str, Any] | None = None
    if calibrate_counts and crossing_traffic:
        ipf = ipf_calibrate_flows(od, crossing_traffic, beta=beta_val)
        input_source = "crossing_traffic"
        weights = ipf["weights"]
        flows = ipf["flows"]
        baseline_total = ipf["baseline_total"]
        residuals = ipf["residuals"]
        ipf_cal = {
            "converged": ipf["converged"],
            "feasible": ipf["feasible"],
            "iterations": ipf["iterations"],
            "max_abs_residual": ipf["max_abs_residual"],
        }
    else:
        input_source, weights, flows, baseline_total, residuals = _baseline_flows(
            od,
            beta_val,
            journeys=journeys,
            crossing_traffic=crossing_traffic,
        )
    unknown_crossings = (
        [cid for cid in closed_crossings if cid not in crossing_traffic]
        if crossing_traffic
        else []
    )

    day_factor = float(hours) / 24.0
    c1_ph = 0.0
    rer_trips = 0.0
    uns_trips = 0.0
    unaf_trips = 0.0
    affected_pairs = 0
    unserved_pairs = 0
    known_affected_pairs = 0
    unknown_affected_pairs = 0
    per_origin_ph: dict[int, float] = {}
    per_origin_uns: dict[int, float] = {}
    rer_flow_dt: list[tuple[float, float]] = []
    rer_weight_dt: list[tuple[float, float]] = []

    for (origin, _dst, _t0, _cs), (st, dt), w, flow in zip(od.all_pairs, statuses, weights, flows):
        if st == "unaffected":
            if flow is not None:
                unaf_trips += flow
            continue
        affected_pairs += 1
        if st == "unserved":
            unserved_pairs += 1
            if flow is None:
                unknown_affected_pairs += 1
            else:
                known_affected_pairs += 1
                uns_trips += flow
                per_origin_uns[origin] = per_origin_uns.get(origin, 0.0) + flow
        else:
            rer_weight_dt.append((dt, w))
            if flow is None:
                unknown_affected_pairs += 1
            else:
                known_affected_pairs += 1
                rer_trips += flow
                rer_flow_dt.append((dt, flow))
                ph = flow * occupancy * (dt / 60.0) * day_factor
                c1_ph += ph
                per_origin_ph[origin] = per_origin_ph.get(origin, 0.0) + ph

    dt_pairs = rer_flow_dt if sum(f for _, f in rer_flow_dt) > 0 else rer_weight_dt
    dt_weight_sum = sum(w for _, w in dt_pairs)
    mean_dt = (sum(dt * w for dt, w in dt_pairs) / dt_weight_sum) if dt_weight_sum > 0 else 0.0
    p90_dt = _weighted_quantile(dt_pairs, 0.90) if dt_weight_sum > 0 else 0.0

    # When traffic is unknown overall, OR crossing_traffic covers none of the closed crossings / no known affected flow
    no_known_closed_crossing = bool(closed_crossings) and not any(cid in (crossing_traffic or {}) for cid in closed_crossings)
    unsupported_closed_traffic = any(
        cid in closed_crossings and crossing_traffic[cid] > 0 and row.get("note")
        for cid, row in (residuals or {}).items()
    ) if crossing_traffic else False
    traffic_missing = (
        input_source == "unknown"
        or unsupported_closed_traffic
        or (
            input_source == "crossing_traffic"
            and bool(unknown_crossings)
            and (known_affected_pairs == 0 or no_known_closed_crossing)
        )
    )

    if traffic_missing:
        out_missing: dict[str, Any] = {
            "input_source": input_source,
            "c1_ph": None,
            "rerouted_trips": None,
            "unserved_trips": None,
            "unaffected_trips": round(baseline_total, 8) if baseline_total is not None else None,
            "baseline_trips": round(baseline_total, 8) if baseline_total is not None else None,
            "mean_detour_min": mean_dt,
            "p90_detour_min": p90_dt,
            "affected_pairs": affected_pairs,
            "unserved_pairs": unserved_pairs,
            "unknown_traffic_crossings": unknown_crossings,
            "unknown_traffic_affected_pairs": unknown_affected_pairs,
            "residuals": residuals,
            "per_origin_ph": {},
            "per_origin_uns": {},
        }
        if ipf_cal is not None:
            out_missing["ipf_calibration"] = ipf_cal
        return out_missing

    out_ok: dict[str, Any] = {
        "input_source": input_source,
        "c1_ph": c1_ph,
        "rerouted_trips": round(rer_trips, 8),
        "unserved_trips": round(uns_trips, 8),
        "unaffected_trips": round(unaf_trips, 8),
        "baseline_trips": round(baseline_total, 8) if baseline_total is not None else 0.0,
        "mean_detour_min": mean_dt,
        "p90_detour_min": p90_dt,
        "affected_pairs": affected_pairs,
        "unserved_pairs": unserved_pairs,
        "unknown_traffic_crossings": unknown_crossings,
        "unknown_traffic_affected_pairs": unknown_affected_pairs,
        "residuals": residuals,
        "per_origin_ph": per_origin_ph,
        "per_origin_uns": per_origin_uns,
    }
    if ipf_cal is not None:
        out_ok["ipf_calibration"] = ipf_cal
    return out_ok


def coverage(od: ODModel, net, closed: frozenset[int]) -> dict[str, Any]:
    """What the OD model covers, and omitted populated places this closure cuts off or delays.

    Omitted places are checked against their nearest modelled place only, so the list is a lower
    bound on omitted places with changed trips; their trips are never part of C1.
    """
    n = len(od.nodes)
    modelled_population = float(sum(od.pops.values()))
    affected: list[dict[str, Any]] = []
    unconnected = 0
    if od.excluded_places and od.nodes:
        before = _baseline_to_modelled(od, net)
        after = net.times(od.nodes, closed, reverse=True) if closed else before
        for nd, name, pop in od.excluded_places:
            tb = before.get(nd)
            if tb is None:
                unconnected += 1
                continue
            ta = after.get(nd)
            if ta is not None and float(ta) <= float(tb) + 1e-6:
                continue
            affected.append({
                "name": name,
                "population": round(pop),
                "status": "isolated" if ta is None else "detour",
                "before_min": round(float(tb), 1),
                "after_min": round(float(ta), 1) if ta is not None else None,
                "delta_min": round(float(ta) - float(tb), 1) if ta is not None else None,
            })
    affected.sort(key=lambda r: (r["status"] != "isolated", -r["population"], r["name"]))
    return {
        "node_limit": od.max_places,
        "modelled_places": n,
        "populated_places": n + len(od.excluded_places),
        "modelled_population": round(modelled_population),
        "known_population": round(od.known_population),
        "population_share": (
            round(modelled_population / od.known_population, 4) if od.known_population > 0 else None
        ),
        "unknown_population_places": len(od.unknown_population_places),
        "place_pairs": n * (n - 1),
        "place_pairs_with_baseline_path": len(od.all_pairs),
        "excluded_places_unconnected": unconnected,
        "excluded_places_affected": affected,
        "excluded_population_affected": sum(r["population"] for r in affected),
    }


def evaluate_od(
    od: ODModel,
    net,
    closed: frozenset[int],
    *,
    journeys: float | None = None,
    crossing_traffic: dict[str, float] | None = None,
    occupancy: float,
    hours: float,
    calibrate_counts: bool = False,
) -> dict[str, Any]:
    """Evaluate place-to-place OD detour delay and unserved trips against fixed baseline flows."""
    ct = {str(k): float(v) for k, v in crossing_traffic.items()} if crossing_traffic else None
    closed_crossings = sorted({
        cid for ei in closed for cid in od.edge_to_crossings.get(ei, ())
    })

    if not od.all_pairs:
        has_input = ct is not None or journeys is not None
        input_source = "crossing_traffic" if ct is not None else ("journeys" if journeys is not None else "unknown")
        ipf_cal_empty: dict[str, Any] | None = None
        if calibrate_counts and ct:
            ipf_empty = ipf_calibrate_flows(od, ct, beta=od.beta)
            residuals = ipf_empty["residuals"]
            ipf_cal_empty = {
                "converged": ipf_empty["converged"],
                "feasible": ipf_empty["feasible"],
                "iterations": ipf_empty["iterations"],
                "max_abs_residual": ipf_empty["max_abs_residual"],
            }
        else:
            residuals = _baseline_flows(od, od.beta, journeys=journeys, crossing_traffic=ct)[4] if ct is not None else None
        zero_traffic = (
            journeys == 0 if ct is None else bool(closed_crossings)
            and all(ei in od.edge_to_crossings for ei in closed)
            and all(cid in ct and ct[cid] == 0 for cid in closed_crossings)
        )
        has_estimate = has_input and (not closed or zero_traffic)
        assigned_zero = (journeys == 0) if ct is None else all(vol == 0 for vol in ct.values())
        empty_out: dict[str, Any] = {
            "c1_person_hours": 0 if has_estimate else None,
            "rerouted_trips_per_day": 0.0 if has_estimate else None,
            "unserved_trips_per_day": 0.0 if has_estimate else None,
            "unaffected_trips_per_day": 0.0 if assigned_zero else None,
            "baseline_trips_per_day": 0.0 if assigned_zero else None,
            "unserved_person_hours_equiv": 0 if has_estimate else None,
            "mean_detour_min": 0.0,
            "p90_detour_min": 0.0,
            "affected_pairs": 0,
            "unserved_pairs": 0,
            "top_places_losing": [],
            "traffic_input_source": input_source,
            "crossing_traffic_residuals": residuals,
            "unknown_traffic_crossings": [c for c in closed_crossings if not ct or c not in ct] if ct is not None else [],
            "unknown_traffic_affected_pairs": 0,
            "no_baseline_paths": True,
            "coverage": coverage(od, net, closed),
            "beta": od.beta,
            "beta_band": {b: (0 if has_estimate else None) for b in assumptions.OD_GRAVITY_BETA_BAND},
            "method": "od_gravity",
            "provenance": "Modelled (gravity, fixed no-closure baseline; beta assumed)",
        }
        if ipf_cal_empty is not None:
            empty_out["ipf_calibration"] = ipf_cal_empty
        return empty_out

    statuses: list[tuple[str, float]]
    if not closed:
        statuses = [("unaffected", 0.0)] * len(od.all_pairs)
    else:
        after_by_origin = {
            origin: net.times([origin], closed, reverse=False)
            for origin in od.nodes
            if od.base.get(origin)
        }
        statuses = []
        for origin, dst, t0, _cs in od.all_pairs:
            t1 = after_by_origin[origin].get(dst)
            if t1 is None:
                statuses.append(("unserved", 0.0))
            elif float(t1) > t0 + 1e-6:
                statuses.append(("rerouted", float(t1) - t0))
            else:
                statuses.append(("unaffected", 0.0))

    main = _score_beta(
        od,
        statuses,
        od.beta,
        journeys=journeys,
        crossing_traffic=ct,
        closed_crossings=closed_crossings,
        occupancy=occupancy,
        hours=hours,
        calibrate_counts=calibrate_counts,
    )
    beta_band: dict[float, int | None] = {}
    for b_val in assumptions.OD_GRAVITY_BETA_BAND:
        b_res = _score_beta(
            od,
            statuses,
            b_val,
            journeys=journeys,
            crossing_traffic=ct,
            closed_crossings=closed_crossings,
            occupancy=occupancy,
            hours=hours,
            calibrate_counts=calibrate_counts,
        )
        beta_band[b_val] = round(b_res["c1_ph"]) if b_res["c1_ph"] is not None else None

    all_origins = set(main["per_origin_ph"].keys()) | set(main["per_origin_uns"].keys())
    top_places = sorted(
        (
            {
                "place": od.names[nd],
                "unserved_trips": round(main["per_origin_uns"].get(nd, 0.0), 1),
                "extra_person_hours": round(main["per_origin_ph"].get(nd, 0.0), 1),
            }
            for nd in all_origins
        ),
        key=lambda r: (-r["unserved_trips"], -r["extra_person_hours"], r["place"]),
    )[:5]

    uns_trips = main["unserved_trips"]
    uns_equiv = (
        round(uns_trips * occupancy * (assumptions.OD_UNSERVED_PENALTY_MIN / 60.0) * (hours / 24.0))
        if uns_trips is not None
        else None
    )

    out: dict[str, Any] = {
        "c1_person_hours": round(main["c1_ph"]) if main["c1_ph"] is not None else None,
        "rerouted_trips_per_day": main["rerouted_trips"],
        "unserved_trips_per_day": uns_trips,
        "unaffected_trips_per_day": main["unaffected_trips"],
        "baseline_trips_per_day": main["baseline_trips"],
        "unserved_person_hours_equiv": uns_equiv,
        "mean_detour_min": round(main["mean_detour_min"], 1),
        "p90_detour_min": round(main["p90_detour_min"], 1),
        "affected_pairs": main["affected_pairs"],
        "unserved_pairs": main["unserved_pairs"],
        "top_places_losing": top_places,
        "traffic_input_source": main["input_source"],
        "crossing_traffic_residuals": main["residuals"],
        "unknown_traffic_crossings": main["unknown_traffic_crossings"],
        "unknown_traffic_affected_pairs": main["unknown_traffic_affected_pairs"],
        "coverage": coverage(od, net, closed),
        "beta": od.beta,
        "beta_band": beta_band,
        "method": "od_gravity",
        "provenance": "Modelled (gravity, fixed no-closure baseline; beta assumed)",
    }
    if "ipf_calibration" in main:
        out["ipf_calibration"] = main["ipf_calibration"]
    return out
