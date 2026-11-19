"""Deterministic tool layer for the AI Analyst Agent (WP5, Section 6.2).

All numbers are produced here via network.py, costs.py, assumptions.py, and hazard_adapters.
"""
from __future__ import annotations

import json
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .. import assumptions, config, costs, network
from ..hazard_adapters import fire, flood
from ..hazard_adapters.base import DurationEstimate, EdgeRef, HazardFootprint

REPLAY_DIR = config.ROOT / "data" / "replay"
_SAFE_EVENT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_REPLAY_FIRE_CACHE: dict[tuple[int, int, int, str | None, str, float | None], HazardFootprint] = {}
_REPLAY_FIRE_LOCK = threading.Lock()


def load_replay_fire(net, event_id: str, buffer_m: float | None = None) -> HazardFootprint | None:
    """Load and spatially match a replay fire footprint once per (network, event, buffer)."""
    if not isinstance(event_id, str) or not _SAFE_EVENT_ID_RE.fullmatch(event_id):
        return None
    key_id = event_id.lower()
    base_dir = REPLAY_DIR.resolve()
    path = (base_dir / f"{key_id}_fire.json").resolve()
    if not path.is_relative_to(base_dir) or not path.is_file():
        return None
    eff_buf = None if buffer_m is None else float(buffer_m)
    key = (id(net), len(net.nodes), len(net.edges), net.data.get("region"), key_id, eff_buf)
    with _REPLAY_FIRE_LOCK:
        cached = _REPLAY_FIRE_CACHE.get(key)
        if cached is not None:
            return cached
        payload = json.loads(path.read_text(encoding="utf-8"))
        fp = fire.from_replay(net, payload, buffer_m=eff_buf)
        _REPLAY_FIRE_CACHE[key] = fp
        return fp


def _load_replay_fire(net, event_id: str) -> HazardFootprint | None:
    return load_replay_fire(net, event_id)


def list_hazards(
    engine=None,
    net=None,
    *,
    region: str | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    """List active/recent incidents from the live engine plus bundled replay events."""
    net = net or (engine.net if engine else network.load())
    items: list[dict[str, Any]] = []

    if engine is not None and engine.snapshot:
        for inc in engine.snapshot.get("incidents") or []:
            if status and inc.get("status") != status:
                continue
            ev_ids = [e["signal"] for e in inc.get("evidence") or [] if e.get("signal")]
            items.append({
                "event_id": inc["id"],
                "crossing": inc["crossing"],
                "name": inc["name"],
                "hazard": "flood",
                "status": inc["status"],
                "rule": inc.get("rule"),
                "opened_at": inc.get("opened_at"),
                "evidence_ids": ev_ids or [inc["id"]],
                "evidence": inc.get("evidence") or [],
            })

    # Also advertise bundled replay fixtures if not filtering strictly for 'confirmed' live incidents
    if status in (None, "replay"):
        emsr738 = REPLAY_DIR / "emsr738_fire.json"
        if emsr738.exists():
            meta = json.loads(emsr738.read_text(encoding="utf-8"))
            items.append({
                "event_id": meta["event_id"],
                "name": meta["name"],
                "aoi": meta.get("aoi"),
                "hazard": "fire",
                "status": "replay",
                "observed_at": meta.get("observed_at"),
                "evidence_ids": [meta["event_id"], "CEMS-EMSR738-GRA"],
                "ref": meta.get("ref"),
            })

    return {
        "region": region or net.data.get("region"),
        "count": len(items),
        "hazards": items,
        "attribution": [assumptions.CEMS_ATTRIBUTION, assumptions.OSM_ATTRIBUTION],
    }


def get_footprint(
    event_id: str,
    *,
    engine=None,
    net=None,
    crossing_ids: list[str] | None = None,
    hours: float | None = None,
    buffer_m: float | None = None,
) -> dict[str, Any]:
    """Return a HazardFootprint dict for a live incident, replay event, or crossing list."""
    net = net or (engine.net if engine else network.load())
    if crossing_ids:
        fp = flood.from_closures(
            net,
            crossing_ids,
            event_id=event_id,
            duration_hours=hours if hours is not None else 24.0,
        )
        return fp.to_dict()

    if engine is not None and engine.snapshot:
        for inc in engine.snapshot.get("incidents") or []:
            if inc["id"] == event_id or inc["crossing"] == event_id:
                fp = flood.from_closures(
                    net,
                    [inc["crossing"]],
                    event_id=inc["id"],
                    duration_hours=hours if hours is not None else (inc.get("params") or {}).get("expected_hours") or 24.0,
                    confidence="reported" if inc["status"] != "confirmed" else "reported",
                    notes=[f"Live incident status={inc['status']} ({inc.get('rule')})"],
                )
                return fp.to_dict()

    replay_fp = load_replay_fire(net, event_id, buffer_m=buffer_m)
    if replay_fp is not None:
        return replay_fp.to_dict()

    raise ValueError(f"Unknown event_id: {event_id}")


def run_scenario(
    *,
    net=None,
    crossings: list[str] | None = None,
    closed_edges: list[int] | None = None,
    footprint: HazardFootprint | None = None,
    hours: float | None = 24.0,
    journeys: float | None = None,
    occupancy: float | None = None,
    traffic_mode: str = "user",
    seasonal_multiplier: float = assumptions.SEASONAL_MULTIPLIER_DEFAULT,
    value_of_time: float | None = None,
    seed: int = assumptions.MONTE_CARLO_SEED,
) -> dict[str, Any]:
    """Run deterministic indirect-cost evaluation (C1-C6 + Monte Carlo P10/P50/P90)."""
    net = net or network.load()
    if footprint is None and crossings:
        footprint = flood.from_closures(
            net,
            crossings,
            event_id=",".join(crossings),
            duration_hours=hours,
            duration_source="user",
        )
    edge_set = frozenset(closed_edges) if closed_edges is not None else None
    cost_out = costs.evaluate(
        net,
        footprint=footprint,
        closed_edges=edge_set,
        hours=hours,
        journeys=journeys,
        occupancy=occupancy,
        traffic_mode=traffic_mode,
        seasonal_multiplier=seasonal_multiplier,
        value_of_time=value_of_time,
        seed=seed,
    )

    # Also compute affected settlements with hospital travel-time deltas for narrative grounding
    eff_edges = edge_set if edge_set is not None else (footprint.closed_edge_indices() if footprint else frozenset())
    hospitals = [h["node"] for h in net.data["hospitals"]]
    base_h = net.times(hospitals)
    scen_h, scen_origin, scen_via = net.tree(hospitals, eff_edges)
    hosp_names = {h["node"]: h["name"] for h in net.data["hospitals"]}

    eff_hours = float(cost_out["assumptions"].get("duration_hours") or 0)
    top_settlements: list[dict[str, Any]] = []
    for p in net.data["places"]:
        tb = base_h.get(p["node"])
        ts = scen_h.get(p["node"])
        pop = round((p.get("population") or 0) * seasonal_multiplier)
        if tb is not None and ts is None:
            top_settlements.append({
                "name": p["name"],
                "population": pop,
                "status": "isolated",
                "hours": round(eff_hours, 1),
                "hospital_before_min": round(tb, 1),
                "hospital_after_min": None,
                "delta_min": None,
            })
        elif tb is not None and ts is not None and (ts - tb) >= 1.0:
            top_settlements.append({
                "name": p["name"],
                "population": pop,
                "status": "detour",
                "hours": round(eff_hours, 1),
                "hospital_before_min": round(tb, 1),
                "hospital_after_min": round(ts, 1),
                "delta_min": round(ts - tb, 1),
                "hospital_after_name": hosp_names.get(scen_origin.get(p["node"])),
                "route_after": net.roads(p["node"], scen_via),
            })
    top_settlements.sort(key=lambda r: (r["status"] != "isolated", -(r["population"] or 0), -(r["delta_min"] or 0)))
    cost_out["top_settlements"] = top_settlements[:10]
    return cost_out


def rank_crossings(hazard: str = "flood", top_n: int = 5, *, net=None) -> dict[str, Any]:
    """Return top_n crossings ranked by modelled single-crossing closure consequence."""
    net = net or network.load()
    ranked = network.bridges(net)["crossings"][:max(1, min(top_n, len(net.crossings)))]
    return {
        "hazard": hazard,
        "top_n": len(ranked),
        "crossings": ranked,
        "attribution": [assumptions.OSM_ATTRIBUTION],
    }


def compare(
    scenario_a: dict[str, Any],
    scenario_b: dict[str, Any],
    *,
    net=None,
) -> dict[str, Any]:
    """Compare two scenarios (e.g., restoring bridge X first vs bridge Y first)."""
    net = net or network.load()
    res_a = run_scenario(net=net, **scenario_a)
    res_b = run_scenario(net=net, **scenario_b)

    def _diff(va: float | None, vb: float | None) -> float | None:
        if va is None or vb is None:
            return None
        return round(va - vb, 1)

    p50_a = res_a["headline"]["person_hours_p50"]
    p50_b = res_b["headline"]["person_hours_p50"]
    iso_a = res_a["components"]["C3_isolation"]["people_isolated"]
    iso_b = res_b["components"]["C3_isolation"]["people_isolated"]
    acc_a = res_a["components"]["C2_access_loss"]["life_critical_people"]
    acc_b = res_b["components"]["C2_access_loss"]["life_critical_people"]

    return {
        "scenario_a": res_a["headline"] | {"people_isolated": iso_a, "people_losing_access": acc_a},
        "scenario_b": res_b["headline"] | {"people_isolated": iso_b, "people_losing_access": acc_b},
        "delta_a_minus_b": {
            "person_hours_p50": _diff(p50_a, p50_b),
            "people_isolated": _diff(iso_a, iso_b),
            "people_losing_access": _diff(acc_a, acc_b),
        },
        "lower_consequence": (
            "scenario_a" if (p50_a is not None and p50_b is not None and p50_a < p50_b)
            else "scenario_b" if (p50_a is not None and p50_b is not None and p50_b < p50_a)
            else "equal_or_unknown"
        ),
    }


def assumptions_report(overrides: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Return every assumed constant with owner and provenance."""
    return assumptions.assumptions_report(overrides)
