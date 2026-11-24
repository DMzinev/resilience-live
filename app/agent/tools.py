"""Deterministic tool layer for the AI Analyst Agent (WP5, Section 6.2).

All numbers are produced here via network.py, costs.py, assumptions.py, and hazard_adapters.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import weakref
from collections import OrderedDict
from copy import deepcopy
from pathlib import Path
from typing import Any

from .. import assumptions, config, costs, network
from ..hazard_adapters import fire, flood
from ..hazard_adapters.base import HazardFootprint

REPLAY_DIR = config.ROOT / "data" / "replay"
_SAFE_EVENT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_REPLAY_FIRE_CACHE: OrderedDict[tuple, HazardFootprint] = OrderedDict()
_REPLAY_FIRE_CACHE_MAX = 16  # keyed on a client-supplied buffer_m, so it must stay bounded
_REPLAY_FIRE_LOCK = threading.Lock()


def replay_file_version(event_id: str) -> tuple[str, str] | None:
    """Identify a validated replay file for cache invalidation across analysis layers."""
    if not isinstance(event_id, str) or not _SAFE_EVENT_ID_RE.fullmatch(event_id):
        return None
    key_id = event_id.lower()
    base_dir = REPLAY_DIR.resolve()
    path = (base_dir / f"{key_id}_fire.json").resolve()
    if not path.is_relative_to(base_dir) or not path.is_file():
        return None
    return str(path), hashlib.sha256(path.read_bytes()).hexdigest()


def load_replay_fire(net, event_id: str, buffer_m: float | None = None) -> HazardFootprint | None:
    """Load and spatially match a replay fire footprint once per (network, file version, buffer)."""
    file_version = replay_file_version(event_id)
    if file_version is None:
        return None
    path = Path(file_version[0])
    eff_buf = None if buffer_m is None else float(buffer_m)
    key = (weakref.ref(net), file_version, eff_buf)
    with _REPLAY_FIRE_LOCK:
        cached = _REPLAY_FIRE_CACHE.get(key)
        if cached is not None:
            _REPLAY_FIRE_CACHE.move_to_end(key)
            return deepcopy(cached)
        payload = json.loads(path.read_text(encoding="utf-8"))
        fp = fire.from_replay(net, payload, buffer_m=eff_buf)
        _REPLAY_FIRE_CACHE[key] = deepcopy(fp)
        while len(_REPLAY_FIRE_CACHE) > _REPLAY_FIRE_CACHE_MAX:
            _REPLAY_FIRE_CACHE.popitem(last=False)
        return fp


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
        fp = flood.analyst_closures(
            net,
            crossing_ids,
            event_id=event_id,
            duration_hours=hours if hours is not None else 24.0,
        )
        return fp.to_dict()

    if engine is not None and engine.snapshot:
        for inc in engine.snapshot.get("incidents") or []:
            if inc["id"] == event_id or inc["crossing"] == event_id:
                fp = flood.incident_closures(
                    net,
                    [inc["crossing"]],
                    inc,
                    event_id=inc["id"],
                    duration_hours=hours if hours is not None else (inc.get("params") or {}).get("expected_hours") or 24.0,
                    notes=[f"Live incident status={inc['status']} ({inc.get('rule')})"],
                )
                return fp.to_dict()

    replay_fp = load_replay_fire(net, event_id, buffer_m=buffer_m)
    if replay_fp is not None:
        return replay_fp.to_dict()

    raise ValueError(f"Unknown event_id: {event_id}")


OPERATOR_PARAM_BOUNDS = (("vehicles_per_day", 0.0, 200000.0), ("occupancy", 1.0, 5.0), ("expected_hours", 1.0, 2160.0))


def operator_inputs(incident: dict[str, Any] | None) -> dict[str, float]:
    """Return the operator-reported traffic and expected duration stored on a live incident record.

    Values are bounds-checked again because a pinned record can come from an edited review package.
    """
    params = (incident or {}).get("params") or {}
    if not isinstance(params, dict):
        raise ValueError("Incident params must be a mapping")
    out: dict[str, float] = {}
    for field, low, high in OPERATOR_PARAM_BOUNDS:
        value = params.get(field)
        if value in (None, ""):
            continue
        try:
            value = float(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Incident params.{field} must be a number") from exc
        if not low <= value <= high:
            raise ValueError(f"Incident params.{field} must be between {low:g} and {high:g}")
        out[field] = value
    return out


def apply_operator_inputs(
    net,
    footprint: HazardFootprint,
    operator: dict[str, float],
    *,
    hours: float | None,
    journeys: float | None,
    crossing_traffic: dict[str, float] | None,
    occupancy: float | None,
    traffic_mode: str,
) -> tuple[dict[str, float] | None, float | None, dict[str, float]]:
    """Fill traffic and occupancy a request left unset from the operator report on a live incident.

    Request values always win. Traffic is taken only for a single closed crossing, because the
    operator reports vehicles per day for that crossing, and only in 'user' traffic mode.
    Returns (crossing_traffic, occupancy, used) where used lists every operator value applied.
    """
    used: dict[str, float] = {}
    if hours is None and footprint.duration_hours.hours is not None and operator.get("expected_hours") is not None:
        used["expected_hours"] = operator["expected_hours"]
    traffic_known = journeys is not None or bool(crossing_traffic) or traffic_mode == "road_class_default"
    closed = [c for c in footprint.affected_crossings if c in net.crossings]
    vpd = operator.get("vehicles_per_day")
    if not traffic_known and vpd is not None and len(closed) == 1:
        crossing_traffic = {closed[0]: vpd}
        used["vehicles_per_day"] = vpd
        traffic_known = True
    if traffic_known and occupancy is None and operator.get("occupancy") is not None:
        occupancy = operator["occupancy"]
        used["occupancy"] = occupancy
    return crossing_traffic, occupancy, used


def operator_provenance(event_id: str | None, used: dict[str, float]) -> dict[str, Any]:
    """Response block naming every operator-reported value a scenario used."""
    return {
        "event_id": event_id,
        "used": dict(used),
        "note": "Values the request left unset were taken from the operator report on this incident, "
                "the same figures the live cost clock uses. Request values always take precedence.",
        "note_bg": "Стойностите, които заявката не задава, са взети от доклада на оператора за този "
                   "инцидент – същите данни, които използва часовникът на разходите. Стойностите в "
                   "заявката винаги имат предимство.",
    }


def operator_footprint(net, crossing_ids: list[str], event_id: str, hours: float | None,
                       operator: dict[str, float], incident: dict[str, Any] | None = None) -> HazardFootprint:
    """Closure footprint for a live incident; the operator's expected_hours fills a missing duration.

    The closure basis comes from the incident's fused evidence (closure record, observed hazard or
    early warning only).
    """
    if hours is None and operator.get("expected_hours") is not None:
        return flood.incident_closures(net, crossing_ids, incident, event_id=event_id,
                                       duration_hours=operator["expected_hours"],
                                       duration_source="operator report (expected_hours)")
    return flood.incident_closures(net, crossing_ids, incident, event_id=event_id, duration_hours=hours)


def run_scenario(
    *,
    net=None,
    crossings: list[str] | None = None,
    closed_edges: list[int] | None = None,
    footprint: HazardFootprint | None = None,
    hours: float | None = 24.0,
    journeys: float | None = None,
    crossing_traffic: dict[str, float] | None = None,
    occupancy: float | None = None,
    traffic_mode: str = "user",
    seasonal_multiplier: float = assumptions.SEASONAL_MULTIPLIER_DEFAULT,
    value_of_time: float | None = None,
    draws: int = assumptions.MONTE_CARLO_DRAWS,
    seed: int = assumptions.MONTE_CARLO_SEED,
    calibrate_counts: bool = False,
) -> dict[str, Any]:
    """Run deterministic indirect-cost evaluation (C1-C6 + Monte Carlo P10/P50/P90)."""
    net = net or network.load()
    if footprint is None and crossings:
        footprint = flood.analyst_closures(
            net,
            crossings,
            event_id=",".join(crossings),
            duration_hours=hours,
            duration_source="user",
        )
    edge_set = frozenset(closed_edges) if closed_edges is not None else None
    return costs.evaluate(
        net,
        footprint=footprint,
        closed_edges=edge_set,
        hours=hours,
        journeys=journeys,
        crossing_traffic=crossing_traffic,
        occupancy=occupancy,
        traffic_mode=traffic_mode,
        seasonal_multiplier=seasonal_multiplier,
        value_of_time=value_of_time,
        draws=draws,
        seed=seed,
        calibrate_counts=calibrate_counts,
    )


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
