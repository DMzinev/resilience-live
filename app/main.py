"""HTTP API v1 and the operator console. Run: uvicorn app.main:app"""
import asyncio
import hashlib
import hmac
import json
import logging
import math
import os
import threading
import time
import weakref
from collections import OrderedDict, deque
from contextlib import asynccontextmanager
from copy import deepcopy
from dataclasses import replace as dc_replace
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Literal, Optional
from urllib.parse import urlsplit

from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from . import assumptions, config, costs, galileo, http as feeds, network, od_demand, repair_plan, review, voi
from .agent import analyst, tools as agent_tools
from .engine import Engine
from .hazard_adapters import flood as flood_adapter
from .hazard_adapters.base import apply_closure_confirmations
from .sources import SLUG, flood_extent
from .store import Store, _clean_url

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
STATIC = config.ROOT / "app" / "static"
HEARTBEAT_S = 15


@asynccontextmanager
async def lifespan(app):
    with _COST_SCENARIO_LOCK:
        _COST_SCENARIO_CACHE.clear()
    net = network.load()
    store = Store()
    await store.start()
    engine = Engine(store, net)
    await engine.restore()
    app.state.engine, app.state.net, app.state.store = engine, net, store
    app.state.started = time.time()
    app.state.network = await asyncio.to_thread(_network_payload, net)
    app.state.networks = {"burgas_south": app.state.network}
    app.state.network_locks = {}
    app.state.auth_failures = {}
    app.state.auth_lockouts = {}
    app.state.auth_strikes = {}
    app.state.compute_requests = {}
    engine.start()
    yield
    await engine.stop()
    await store.close()


def _network_payload(net):
    d = net.data
    ranked = network.bridges(net)
    body = {"region": d["region"], "bbox": d["bbox"], "built_at": d["built_at"], "source": d["source"],
            "tile_url": config.TILE_URL, "tile_attribution": config.TILE_ATTRIBUTION,
            "attribution": [assumptions.CEMS_ATTRIBUTION, assumptions.OSM_ATTRIBUTION],
            "crossings": ranked["crossings"], "ranking": ranked["ranking"], "note": ranked["note"],
            "places": [{k: p[k] for k in ("name", "kind", "population", "lat", "lon")} for p in d["places"]],
            "hospitals": [{k: h[k] for k in ("name", "lat", "lon")} for h in d["hospitals"]],
            "roads": [
                edge.get("shape") or [net.nodes[edge["a"]], net.nodes[edge["b"]]]
                for edge in net.edges
            ] if not config.TILE_URL else [],
            "speeds_kmh": d["speeds_kmh"]}
    text = json.dumps(body, ensure_ascii=False)
    return text, '"' + hashlib.sha1(text.encode()).hexdigest()[:16] + '"'


app = FastAPI(title="Resilience Watch Live API", version="0.1.0", lifespan=lifespan,
              description="Live-feed indirect-cost model for infrastructure failure (Burgas south pilot). "
                          "Every number is labelled Observed, Modelled or Assumed.")
app.add_middleware(CORSMiddleware, allow_origins=config.ALLOWED_ORIGINS, allow_methods=["GET", "POST"],
                   allow_headers=["Content-Type", "X-Operator-Key", "X-Operator-Actor"])

_AUTH_WINDOW_S = 60.0
_AUTH_MAX_FAILS = 10
_AUTH_MAX_BACKOFF_EXP = 4
_COMPUTE_WINDOW_S = 60.0
_COMPUTE_MAX_REQUESTS = 30


def _tile_img_origin(tile_url: str) -> str:
    raw = (tile_url or "").strip()
    if not raw:
        return ""
    parts = urlsplit(raw)
    if parts.scheme in ("http", "https") and parts.netloc:
        host = parts.netloc.rsplit("@", 1)[-1].replace("{s}", "*")
        return f"{parts.scheme}://{host}"
    return ""


def _build_csp(tile_url: str | None = None) -> str:
    origin = _tile_img_origin(config.TILE_URL if tile_url is None else tile_url)
    img_src = f"'self' data: {origin}" if origin else "'self' data:"
    return (
        f"default-src 'self'; img-src {img_src}; script-src 'self'; "
        "style-src 'self'; connect-src 'self'; frame-ancestors 'none'"
    )


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Content-Security-Policy", _build_csp())
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    return response


def _engine(request) -> Engine:
    return request.app.state.engine


def _client_ip(request: Request) -> str:
    peer = request.client.host if request.client else "unknown"
    xff = request.headers.get("x-forwarded-for", "")
    if xff and config.is_trusted_proxy(peer):
        hops = [h.strip() for h in xff.split(",") if h.strip()]
        for hop in reversed(hops):
            if not config.is_trusted_proxy(hop):
                return hop
        if hops:
            return hops[0]
    return peer


def _prune_window(q: deque, now_t: float, window_s: float = _AUTH_WINDOW_S) -> None:
    while q and now_t - q[0] > window_s:
        q.popleft()


def _check_compute_rate_limit(request: Request) -> None:
    reqs = request.app.state.compute_requests
    ip = _client_ip(request)
    now_t = time.monotonic()
    q = reqs.setdefault(ip, deque())
    _prune_window(q, now_t, _COMPUTE_WINDOW_S)
    if len(q) >= _COMPUTE_MAX_REQUESTS:
        retry_s = max(1, int(math.ceil(_COMPUTE_WINDOW_S - (now_t - q[0]))))
        raise HTTPException(
            429,
            f"Compute rate limit exceeded ({_COMPUTE_MAX_REQUESTS} requests per {int(_COMPUTE_WINDOW_S)}s).",
            headers={"Retry-After": str(retry_s)},
        )
    q.append(now_t)
    if len(reqs) > 4096:
        cutoff = now_t - _COMPUTE_WINDOW_S
        for k in [k for k, dq in reqs.items() if not dq or dq[-1] < cutoff]:
            reqs.pop(k, None)


def _lock_out(state, ip: str, now_t: float) -> float:
    """Lock this source out with exponential backoff per repeated wave of failures; returns the wait in seconds."""
    strike = state.auth_strikes.get(ip, 0) + 1
    state.auth_strikes[ip] = strike
    wait_s = _AUTH_WINDOW_S * (2 ** min(_AUTH_MAX_BACKOFF_EXP, strike - 1))
    state.auth_lockouts[ip] = now_t + wait_s
    return wait_s


def _too_many(wait_s: float) -> HTTPException:
    retry_s = max(1, int(math.ceil(wait_s)))
    return HTTPException(429, f"Too many failed operator key attempts from this source; retry in {retry_s} seconds.",
                         headers={"Retry-After": str(retry_s)})


def _authorise(key, request: Request):
    if not config.OPERATOR_KEY:
        raise HTTPException(403, "Operator writes are disabled: set OPERATOR_KEY on the server.")
    state = request.app.state
    ip = _client_ip(request)
    now_t = time.monotonic()

    until = state.auth_lockouts.get(ip)
    if until is not None:
        if until > now_t:  # attempts during a lockout neither count nor extend it
            raise _too_many(until - now_t)
        del state.auth_lockouts[ip]

    failures = state.auth_failures.setdefault(ip, deque())
    _prune_window(failures, now_t)
    if len(failures) >= _AUTH_MAX_FAILS:  # lockout expired inside the same failure window: escalate
        raise _too_many(_lock_out(state, ip, now_t))

    if hmac.compare_digest(str(key or ""), config.OPERATOR_KEY):
        for table in (state.auth_failures, state.auth_lockouts, state.auth_strikes):
            table.pop(ip, None)
        return

    failures.append(now_t)
    if len(failures) >= _AUTH_MAX_FAILS:
        _lock_out(state, ip, now_t)
    if len(state.auth_failures) > 4096:
        cutoff = now_t - _AUTH_WINDOW_S
        for k in [k for k, dq in state.auth_failures.items() if not dq or dq[-1] < cutoff]:
            state.auth_failures.pop(k, None)
            if state.auth_lockouts.get(k, 0.0) <= now_t:
                state.auth_lockouts.pop(k, None)
                state.auth_strikes.pop(k, None)
    raise HTTPException(401, "Wrong or missing operator key (header X-Operator-Key).")


@app.get("/", include_in_schema=False)
async def index():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/v1/health")
async def health(request: Request):
    e = _engine(request)
    sources = {s["source"]: s["status"] for s in e.snapshot["sources"]}
    return {"status": "ok", "version": e.version, "uptime_s": round(time.time() - request.app.state.started),
            "database": e.snapshot["database"], "polling": config.POLLING, "sources": sources,
            "tile_url": config.TILE_URL, "generated_at": e.snapshot["generated_at"]}


@app.get("/v1/ready")
async def ready(request: Request):
    """Readiness probe: verifies DB ping, loadable network graphs, source freshness, and safe mode flags."""
    store = request.app.state.store
    db_ok = await store.ping()
    missing = sorted(
        reg for reg, path in network.NETWORKS.items()
        if not path.is_file() or path.stat().st_size <= 0
    )
    networks_ok = (getattr(request.app.state, "net", None) is not None) and (not missing)
    e = _engine(request)
    sources = [
        {
            "source": s["source"],
            "status": s["status"],
            "last_ok_at": s.get("last_ok_at"),
            "age_s": s.get("age_s"),
            "expired": bool(s.get("expired")),
        }
        for s in e.snapshot["sources"]
    ]
    llm_flag = os.environ.get("ANALYST_LLM_ENABLED", "0").strip().lower() in ("1", "true", "yes")
    llm_enabled = llm_flag and bool(os.environ.get("GEMINI_API_KEY", "").strip())
    demo_mode = (not config.POLLING) and (not config.OPERATOR_KEY) and (config.TILE_URL == "")
    is_ready = bool(db_ok and networks_ok)
    body = {
        "status": "ready" if is_ready else "not_ready",
        "ready": is_ready,
        "code_version": config.code_version(),
        "database": {"ok": db_ok, "kind": store.kind},
        "networks": {
            "ok": networks_ok,
            "loaded": sorted(getattr(request.app.state, "networks", {}).keys()),
            "available": sorted(network.NETWORKS.keys()),
            "missing": missing,
        },
        "sources": sources,
        "polling_enabled": bool(config.POLLING),
        "llm_enabled": llm_enabled,
        "demo_mode": demo_mode,
    }
    return JSONResponse(body, status_code=200 if is_ready else 503)


@app.get("/v1/network")
async def get_network(request: Request, region: str = "burgas_south", if_none_match: Optional[str] = Header(None)):
    if region not in network.NETWORKS:
        raise HTTPException(404, f"Unknown region '{region}'.")
    cache = request.app.state.networks
    if region not in cache:
        locks = request.app.state.network_locks
        lock = locks.setdefault(region, asyncio.Lock())
        async with lock:
            if region not in cache:
                try:
                    net = await asyncio.to_thread(network.load_region, region)
                except ValueError as err:
                    raise HTTPException(404, str(err))
                cache[region] = await asyncio.to_thread(_network_payload, net)
    text, etag = cache[region]
    if if_none_match == etag:
        return Response(status_code=304)
    return Response(text, media_type="application/json", headers={"ETag": etag, "Cache-Control": "public, max-age=300"})


@app.get("/v1/priority")
async def get_priority(region: str = "gabrovo"):
    """Repair prioritisation (hybrid F) precomputed by scripts/repair_priority.py for one region.

    Static, offline result of a MODELLED scenario: it is not part of the live feeds."""
    if region not in network.NETWORKS:
        raise HTTPException(404, f"Unknown region '{region}'.")
    path = config.ROOT / "data" / f"{region}_priority.json"
    if not path.is_file():
        raise HTTPException(404, f"No repair prioritisation for '{region}': run scripts/repair_priority.py --region {region}.")
    return FileResponse(path, media_type="application/json", headers={"Cache-Control": "public, max-age=300"})


@app.get("/v1/scenarios/s1/phases")
async def get_s1_phases():
    """Sourced historical phases for Tsarevo (S1) with primary source links and explicit unknown fields."""
    path = config.ROOT / "data" / "scenarios" / "s1_phases.json"
    if not path.is_file():
        raise HTTPException(404, "Missing data/scenarios/s1_phases.json.")
    return FileResponse(path, media_type="application/json", headers={"Cache-Control": "public, max-age=300"})


@app.get("/v1/situation")
async def get_situation(request: Request):
    return _engine(request).snapshot


@app.get("/v1/sources")
async def get_sources(request: Request):
    return _engine(request).snapshot["sources"]


@app.get("/v1/incidents")
async def get_incidents(request: Request):
    s = _engine(request).snapshot
    return {"open": s["incidents"], "recent_closed": s["recent_closed"]}


@app.get("/v1/signals")
async def get_signals(request: Request, source: Optional[str] = None, matched_only: bool = False):
    e = _engine(request)
    rows = [s for name, sigs in e.signals.items() if not source or name == source for s in sigs]
    if matched_only:
        rows = [s for s in rows if s["crossings"]]
    return {"count": len(rows), "signals": rows}


@app.get("/v1/events")
async def get_events(request: Request, limit: int = 100):
    return list(reversed(list(_engine(request).events)))[:max(1, min(limit, 300))]


@app.get("/v1/raw")
async def list_raw(request: Request, limit: int = 50):
    rows = await request.app.state.store.raw_list(max(1, min(limit, 200)))
    return [{**r, "url": _clean_url(r.get("url", ""))} for r in rows]


@app.get("/v1/raw/{payload_id}")
async def get_raw(request: Request, payload_id: int):
    row = await request.app.state.store.raw(payload_id)
    if not row:
        raise HTTPException(404, "No stored payload with this id.")
    media = "application/xml" if row["body"].lstrip().startswith("<") else "application/json"
    return Response(
        row["body"],
        media_type=media,
        headers={
            "Content-Security-Policy": "default-src 'none'; sandbox; frame-ancestors 'none'",
            "X-Source": row["source"].encode("ascii", "ignore").decode(),
            "X-Fetched-At": row["fetched_at"],
            "X-Url": _clean_url(row["url"]),
        },
    )


@app.get("/v1/stream")
async def stream(request: Request):
    """Server-Sent Events: 'situation' (full snapshot when it changes), 'event' (status transitions), heartbeats."""
    e = _engine(request)
    queue = e.bus.subscribe()

    async def gen():
        try:
            yield "retry: 5000\n\n"
            initial = e.snapshot_json or json.dumps(e.snapshot, ensure_ascii=False, default=str)
            yield f"event: situation\ndata: {initial}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    event, data_json = await asyncio.wait_for(queue.get(), HEARTBEAT_S)
                    yield f"event: {event}\ndata: {data_json}\n\n"
                except asyncio.TimeoutError:
                    if queue not in e.bus.queues:  # dropped as a slow client: end so the browser reconnects
                        break
                    yield f": heartbeat {int(time.time())}\n\n"
        finally:
            e.bus.unsubscribe(queue)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"})


class Report(BaseModel):
    crossing: str
    action: str = Field(description="close | report | open | clear | traffic")
    at: Optional[str] = Field(None, description="ISO time with timezone; default now")
    note: Optional[str] = None
    vehicles_per_day: Optional[float] = None
    occupancy: Optional[float] = None
    expected_hours: Optional[float] = None


@app.post("/v1/reports")
async def post_report(
    request: Request,
    body: Report,
    x_operator_key: Optional[str] = Header(None),
    x_operator_actor: Optional[str] = Header(None),
):
    _authorise(x_operator_key, request)
    actor = "".join(ch for ch in (x_operator_actor or "operator-key").strip()[:64] if ch.isprintable()) or "operator-key"
    try:
        row = await _engine(request).act(
            body.crossing,
            body.action,
            body.at,
            body.note or "",
            {"vehicles_per_day": body.vehicles_per_day, "occupancy": body.occupancy, "expected_hours": body.expected_hours},
            actor=actor,
        )
    except ValueError as err:
        raise HTTPException(422, str(err))
    # persisted=false: the database is down, so this action lives in memory only until restart
    return {"accepted": row, "persisted": request.app.state.store.ok, "situation_version": _engine(request).version}


class Scenario(BaseModel):
    crossings: list[str] = Field(min_length=1, max_length=20)
    hours: float = 24
    threshold: float = 30
    journeys: Optional[float] = None
    occupancy: Optional[float] = None
    value_of_time: Optional[float] = None


@app.post("/v1/scenario")
async def post_scenario(request: Request, body: Scenario):
    """What-if: model closing these crossings. Does not change the live situation."""
    _check_compute_rate_limit(request)
    try:
        res = await asyncio.to_thread(network.scenario, body.crossings, body.hours, body.threshold, body.journeys,
                                      body.occupancy, body.value_of_time, request.app.state.net)
        res["attribution"] = [assumptions.CEMS_ATTRIBUTION, assumptions.OSM_ATTRIBUTION]
        return res
    except ValueError as err:
        raise HTTPException(422, str(err))


class ClosureConfirmation(BaseModel):
    """A road operator's report on one closed crossing, kept with its source and owner."""
    crossing: str = Field(min_length=1, max_length=40)
    status: Literal["closed", "open"]
    source: str = Field(min_length=3, max_length=300)
    owner: str = Field(min_length=2, max_length=120)
    observed_at: Optional[str] = Field(None, max_length=40)

    @field_validator("crossing", "source", "owner")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        v = " ".join(v.split())
        if len(v) < 1:
            raise ValueError("must not be blank")
        return v

    @field_validator("observed_at")
    @classmethod
    def _iso_time(cls, v: Optional[str]) -> Optional[str]:
        if v is None or not v.strip():
            return None
        try:
            dt = datetime.fromisoformat(v.strip().replace("Z", "+00:00"))
        except ValueError:
            raise ValueError("observed_at must be an ISO 8601 date-time, e.g. 2026-11-24T05:30:00Z")
        if dt.tzinfo is None:
            raise ValueError("observed_at needs a time zone (Z or +02:00)")
        return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


class CostScenario(BaseModel):
    region: str = "burgas_south"
    crossings: Optional[list[str]] = Field(default=None, max_length=20)
    event_id: Optional[str] = None
    hours: Optional[float] = None
    journeys: Optional[float] = None
    crossing_traffic: Optional[dict[str, float]] = None
    occupancy: Optional[float] = None
    traffic_mode: str = "user"
    seasonal_multiplier: float = 1.0
    value_of_time: Optional[float] = None
    buffer_m: Optional[float] = Field(None, ge=0, le=5000)
    closure_confirmations: Optional[list[ClosureConfirmation]] = Field(None, max_length=20)
    include_brief: bool = False
    calibrate_counts: bool = False
    draws: int = Field(assumptions.MONTE_CARLO_DRAWS, ge=0, le=2000)
    seed: int = Field(assumptions.MONTE_CARLO_SEED, ge=-2147483648, le=2147483647)


class TrafficCalibrationRequest(BaseModel):
    region: str = "burgas_south"
    crossing_traffic: dict[str, float]


class RepairComparisonRequest(BaseModel):
    region: Optional[str] = None
    crossing_a: Optional[str] = None
    crossing_b: Optional[str] = None
    journeys_a: Optional[float] = 2500.0
    occupancy: Optional[float] = assumptions.DEFAULT_OCCUPANCY
    seasonal_multiplier: Optional[float] = assumptions.SEASONAL_MULTIPLIER_DEFAULT
    value_of_time_eur: Optional[float] = assumptions.DEFAULT_VALUE_OF_TIME_EUR
    daily_isolation_eur_per_person: Optional[float] = assumptions.DEFAULT_DAILY_ISOLATION_COST_EUR
    repair_days_a: Optional[float] = 3.0
    repair_days_b: Optional[float] = 6.0
    bypass_days_b: Optional[float] = 1.0
    voc_eur_per_km: Optional[float] = assumptions.DEFAULT_VEHICLE_OPERATING_COST_EUR_KM
    co2_g_per_km: Optional[float] = assumptions.DEFAULT_CO2_G_PER_VEH_KM
    carbon_eur_per_tonne: Optional[float] = assumptions.DEFAULT_CARBON_PRICE_EUR_PER_TONNE
    emergency_logistics_eur_per_person_day: Optional[float] = assumptions.DEFAULT_EMERGENCY_LOGISTICS_EUR_PER_PERSON_DAY
    stock_depletion_threshold_days: Optional[float] = None
    stock_depletion_multiplier: float = 1.0
    bypass_setup_eur: float = Field(0.0, ge=0, le=50_000_000)
    mc_draws: int = Field(200, ge=0, le=2000)


class RepairPlanRequest(BaseModel):
    region: str = "gabrovo"
    crews: int = Field(1, ge=1, le=10)
    budget_eur: Optional[float] = Field(None, ge=0, le=500_000_000)
    hospitals_first: bool = False
    weight_b: float = Field(0.4, ge=0, le=10)
    weight_c: float = Field(0.4, ge=0, le=10)
    weight_a: float = Field(0.2, ge=0, le=10)


class FloodUploadRequest(BaseModel):
    geojson: dict
    region: str = "burgas_south"
    event_id: str = Field("uploaded-flood", min_length=1, max_length=80)
    hours: float = Field(24.0, gt=0, le=720)
    buffer_m: Optional[float] = Field(None, ge=0, le=5000)
    journeys: Optional[float] = Field(None, ge=0, le=200000)
    occupancy: Optional[float] = Field(None, ge=1, le=5)
    traffic_mode: str = "user"
    seasonal_multiplier: float = Field(1.0, ge=1.0, le=5.0)
    value_of_time: Optional[float] = Field(None, ge=0, le=200)
    closure_confirmations: Optional[list[ClosureConfirmation]] = Field(None, max_length=20)
    include_brief: bool = False


class VoiRankRequest(BaseModel):
    region: str = "burgas_south"
    crossing_ids: Optional[list[str]] = Field(None, max_length=20)
    statuses: Optional[dict[str, str]] = None
    failure_probs: Optional[dict[str, float]] = None
    hours: float = Field(24.0, gt=0, le=720)
    daily_isolation_eur_per_person: float = Field(assumptions.DEFAULT_DAILY_ISOLATION_COST_EUR, ge=0, le=5000)
    value_of_time_eur: float = Field(assumptions.DEFAULT_VALUE_OF_TIME_EUR, ge=0, le=500)
    hospitals_first: bool = True
    top_n: int = Field(10, ge=1, le=20)


def _validate_geojson_limits(geojson: dict) -> list:
    if geojson.get("type") not in ("FeatureCollection", "Feature", "Polygon", "MultiPolygon"):
        raise ValueError("GeoJSON type must be FeatureCollection, Feature, Polygon, or MultiPolygon.")
    try:
        rings = flood_extent.extract_polygon_rings(geojson)
    except feeds.FeedError as err:
        raise ValueError(str(err)) from err
    if not rings:
        raise ValueError("GeoJSON contains no valid Polygon or MultiPolygon coordinates.")
    return rings


def _build_map_overlay(base_net: network.Network, net: network.Network, region: str, fp, res: dict,
                       crossings: list[str] | None) -> dict:
    closed_edge_shapes = []
    for ref in fp.closed_edges:
        e = net.edges[ref.edge_index]
        closed_edge_shapes.append({
            "edge": ref.edge_index,
            "road": ref.road,
            "shape": e.get("shape") or [net.nodes[e["a"]], net.nodes[e["b"]]],
        })
    closed_crossings = [
        {k: net.crossings[cid][k] for k in ("id", "name", "road", "lat", "lon")}
        for cid in fp.affected_crossings if cid in net.crossings
    ]
    closed_facilities = [
        {"name": f.get("name"), "kind": f.get("kind"), "tier": f.get("tier"), "lat": f["lat"], "lon": f["lon"]}
        for f in fp.closed_facilities
    ]
    iso_names = set(res["components"]["C3_isolation"]["disconnected_settlements"])
    disp_names = set(res["components"]["C5_displacement"]["places"])
    affected_places = []
    for p in net.data["places"]:
        if p["name"] in iso_names or p["name"] in disp_names:
            affected_places.append({
                "name": p["name"],
                "population": p.get("population"),
                "lat": p["lat"],
                "lon": p["lon"],
                "status": "isolated" if p["name"] in iso_names else "in_footprint",
            })

    interim_route = None
    interim_route_note = None
    # The S1 case study: where Ahtopol (cut off by the Tsarevo bridges) can still reach care
    if fp.hazard == "flood" and crossings and region.startswith("burgas_south"):
        closed_fac_keys = {costs._facility_key(f) for f in fp.closed_facilities}
        open_facilities = [
            f for f in costs._facilities_by_tier(net)["life_critical"]
            if costs._facility_key(f) not in closed_fac_keys
        ]
        mins, target_name, coords = net.trace_tier1_polyline(
            "Ahtopol", fp.closed_edge_indices(), target_facilities=open_facilities
        )
        if mins is not None:
            interim_route = {
                "from": "Ahtopol",
                "to": target_name,
                "minutes": mins,
                "passability": "open_in_selected_bound",
                "label": f"Modelled access from Ahtopol to {target_name} ({mins} min)",
                "label_bg": f"Моделиран достъп от Ахтопол до {target_name} ({mins} мин)",
                "coords": coords,
            }
        elif fp.closed_facilities or flood_extent.extract_polygon_rings(fp.geometry or {}):
            interim_route_note = (
                "No modelled route to an open life-critical facility in the selected network. "
                "The 4x4 reference alternative is not evaluated for polygon or facility closures."
            )
        else:
            # Show the 4x4 forestry track interim route when standard roads are severed
            try:
                net_4x4 = network.load_region("burgas_south_4x4_tracks")
                c4 = base_net.map_crossings_by_way(net_4x4, crossings)
                m4, t4, coords4 = net_4x4.trace_tier1_polyline("Ahtopol", net_4x4.closed_edges(c4))
                if coords4:
                    interim_route = {
                        "from": "Ahtopol",
                        "to": t4,
                        "minutes": m4,
                        "passability": "4x4_tracks_only",
                        "label": f"Interim 4x4 forestry track bypass from Ahtopol to {t4} ({m4} min; impassable to standard buses/sedans)",
                        "label_bg": f"Временен обход по горски път 4x4 от Ахтопол до {t4} ({m4} мин; непроходим за автобуси и леки автомобили)",
                        "coords": coords4,
                    }
            except ValueError:
                pass

    return {
        "burnt_geojson": fp.geometry if fp.hazard == "fire" else None,
        "flood_geojson": fp.geometry if fp.hazard == "flood" and fp.geometry else None,
        "closed_edges": closed_edge_shapes,
        "closed_crossings": closed_crossings,
        "closed_facilities": closed_facilities,
        "affected_places": affected_places,
        "interim_route": interim_route,
        "interim_route_note": interim_route_note,
    }


_MAX_COST_SCENARIO_CACHE = 64
_COST_SCENARIO_CACHE: OrderedDict[tuple, dict] = OrderedDict()
_COST_SCENARIO_LOCK = threading.Lock()


def _cache_scenario_result(cache_key: tuple, res: dict) -> None:
    if cache_key in _COST_SCENARIO_CACHE:
        _COST_SCENARIO_CACHE.move_to_end(cache_key)
    _COST_SCENARIO_CACHE[cache_key] = deepcopy(res)
    while len(_COST_SCENARIO_CACHE) > _MAX_COST_SCENARIO_CACHE:
        _COST_SCENARIO_CACHE.popitem(last=False)


def _map_crossing_traffic(base_net: network.Network, region: str, net: network.Network,
                          crossing_traffic: dict[str, float] | None) -> dict[str, float] | None:
    if not crossing_traffic:
        return None
    if len(crossing_traffic) > 50:
        raise ValueError("crossing_traffic accepts at most 50 crossings")
    mapped_out: dict[str, float] = {}
    for cid, val in crossing_traffic.items():
        if isinstance(val, bool) or not math.isfinite(val) or not (0 <= val <= 200000):
            raise ValueError(f"crossing_traffic[{cid!r}] must be finite and between 0 and 200000")
        mapped_cids = network.region_crossings(base_net, region, net, [cid]) or []
        for mcid in mapped_cids:
            if mcid not in net.crossings:
                raise ValueError(f"Unknown crossing id in crossing_traffic: {cid}")
            mapped_out[mcid] = float(val)
    return mapped_out or None


def _resolve_net_and_footprint(base_net: network.Network, eng: Engine, region: str, crossings: list[str] | None,
                               event_id: str | None, hours: float | None, buffer_m: float | None,
                               incident_crossings: list[str] | None = None,
                               incident_record: dict | None = None):
    """Return (net, footprint, mapped_crossings, operator_inputs) for a scenario request.

    operator_inputs holds the operator-reported traffic and expected duration of a live incident
    (empty for crossing lists and replays); a pinned incident_record replaces the live lookup.
    """
    net = base_net if region == "burgas_south" else network.load_region(region)
    if crossings is not None:
        eff_hours = hours if hours is not None else 24.0
        if crossings:
            mapped = network.region_crossings(base_net, region, net, crossings)
            fp = flood_adapter.analyst_closures(net, mapped, event_id=",".join(mapped), duration_hours=eff_hours)
            return net, fp, mapped, {}
        fp = flood_adapter.analyst_closures(net, [], event_id="none", duration_hours=eff_hours)
        return net, fp, [], {}
    if event_id:
        if event_id.upper().startswith("EMSR"):
            fp = agent_tools.load_replay_fire(net, event_id, buffer_m=buffer_m)
            if fp is None:
                raise ValueError(f"Unknown replay event_id: {event_id}")
            return net, fp, None, {}
        if incident_crossings is not None:
            # Pinned incident record from a review package: no live feed lookup.
            affected = list(incident_crossings)
            inc = incident_record
        else:
            # One read of the live situation, so the crossings and operator params come from the same record.
            inc = _live_incident(eng.snapshot, event_id)
            source = SimpleNamespace(snapshot={"incidents": [inc]}, net=None) if inc is not None else eng
            fp_dict = agent_tools.get_footprint(event_id, engine=source, net=net, hours=hours, buffer_m=buffer_m)
            affected = fp_dict.get("affected_crossings") or []
        operator = agent_tools.operator_inputs(inc)
        fp = agent_tools.operator_footprint(net, affected, event_id, hours, operator, incident=inc)
        return net, fp, None, operator
    raise ValueError("Provide either 'crossings' or 'event_id'.")


def _confirmation_dicts(body) -> list[dict]:
    return [c.model_dump() for c in body.closure_confirmations or []]


def _attach_evidence_only(res: dict, net, fp, confs: list[dict], rerun_fn, zero_buffer_fn=None) -> None:
    """Add the share of each base value that rests on assumed closures (buffer-only or unconfirmed)."""
    ce = res.get("closure_evidence")
    if not isinstance(ce, dict) or (ce.get("basis") == "analyst_selected" and not ce.get("confirmations")):
        return
    counts = ce.get("counts") or {}

    if ce.get("basis") == "hazard_footprint" and zero_buffer_fn is not None and (fp.buffer_m or 0) > 0:
        fp0 = zero_buffer_fn()
        if fp0 is None:
            return
        ev = rerun_fn(apply_closure_confirmations(net, fp0, confs))
        ce["evidence_only"] = costs.evidence_only_comparison(res, ev, "zero_buffer", buffer_m=fp.buffer_m,
                                                             confirmed=bool(confs))
    elif ce.get("crossings") and not counts.get("observed") and not counts.get("derived") and not fp.closed_facilities \
            and not fp.displaced_places:
        ce["evidence_only"] = costs.evidence_only_comparison(res, None, "no_closure", confirmed=bool(confs))
    elif ce.get("assumed_crossings"):
        # Mixed evidence (operator reports beside assumed closures): reopen only the assumed crossings.
        crossings = getattr(net, "crossings", None) or {}
        assumed = set(ce["assumed_crossings"])
        edges = {int(e) for cid in assumed for e in (crossings.get(cid) or {}).get("edges") or ()}
        fp_e = dc_replace(fp, closed_edges=[r for r in fp.closed_edges if r.edge_index not in edges],
                          affected_crossings=[c for c in fp.affected_crossings if c not in assumed])
        ce["evidence_only"] = costs.evidence_only_comparison(res, rerun_fn(fp_e), "assumed_open", confirmed=bool(confs))
    if "evidence_only" in ce:
        res["evidence_ledger"] = costs.build_evidence_ledger(res, kind="scenario")


def _compute_cost_scenario(base_net: network.Network, eng: Engine, body: CostScenario,
                           use_cache: bool = True, incident_crossings: list[str] | None = None,
                           incident_record: dict | None = None) -> dict:
    is_replay = bool(body.event_id and body.event_id.upper().startswith("EMSR"))
    if incident_crossings is not None:
        use_cache = False
    eng_ver = eng.version if (body.crossings is None and not is_replay) else 0
    cache_key = (
        weakref.ref(base_net),
        eng_ver,
        body.region,
        tuple(body.crossings) if body.crossings is not None else None,
        body.event_id,
        body.hours,
        body.journeys,
        tuple(sorted(body.crossing_traffic.items())) if body.crossing_traffic else None,
        body.occupancy,
        body.traffic_mode,
        body.seasonal_multiplier,
        body.value_of_time,
        body.buffer_m,
        tuple((c.crossing, c.status, c.source, c.owner, c.observed_at) for c in body.closure_confirmations)
        if body.closure_confirmations else None,
        body.include_brief,
        body.calibrate_counts,
        body.draws,
        body.seed,
        agent_tools.replay_file_version(body.event_id) if is_replay else None,
    )
    cached = None
    if use_cache:
        with _COST_SCENARIO_LOCK:
            cached = _COST_SCENARIO_CACHE.get(cache_key)
            if cached is not None:
                _COST_SCENARIO_CACHE.move_to_end(cache_key)
    if cached is not None:
        return deepcopy(cached)

    net, fp, _, operator = _resolve_net_and_footprint(
        base_net, eng, body.region, body.crossings, body.event_id, body.hours, body.buffer_m,
        incident_crossings=incident_crossings, incident_record=incident_record,
    )
    confs = _confirmation_dicts(body)
    fp = apply_closure_confirmations(net, fp, confs)
    mapped_ct = _map_crossing_traffic(base_net, body.region, net, body.crossing_traffic)
    mapped_ct, occupancy, operator_used = agent_tools.apply_operator_inputs(
        net, fp, operator, hours=body.hours, journeys=body.journeys, crossing_traffic=mapped_ct,
        occupancy=body.occupancy, traffic_mode=body.traffic_mode,
    )
    res = agent_tools.run_scenario(
        net=net, footprint=fp, hours=body.hours, journeys=body.journeys, crossing_traffic=mapped_ct,
        occupancy=occupancy, traffic_mode=body.traffic_mode,
        seasonal_multiplier=body.seasonal_multiplier, value_of_time=body.value_of_time,
        draws=body.draws, seed=body.seed, calibrate_counts=body.calibrate_counts,
    )
    if operator_used:
        res["operator_inputs"] = agent_tools.operator_provenance(body.event_id, operator_used)
    _attach_evidence_only(
        res, net, fp, confs,
        lambda footprint: agent_tools.run_scenario(
            net=net, footprint=footprint, hours=body.hours, journeys=body.journeys, crossing_traffic=mapped_ct,
            occupancy=occupancy, traffic_mode=body.traffic_mode, seasonal_multiplier=body.seasonal_multiplier,
            value_of_time=body.value_of_time, draws=0, seed=body.seed, calibrate_counts=body.calibrate_counts,
        ),
        (lambda: agent_tools.load_replay_fire(net, body.event_id, buffer_m=0)) if is_replay else None,
    )
    res["map_overlay"] = _build_map_overlay(base_net, net, body.region, fp, res, body.crossings or None)
    if body.include_brief:
        res["brief"] = analyst.brief_from_scenario(res)
    if use_cache:
        with _COST_SCENARIO_LOCK:
            _cache_scenario_result(cache_key, res)
    return dict(res)


@app.get("/v1/assumptions")
async def get_assumptions():
    """Return every assumed modelling constant with owner, provenance, and input validation bounds."""
    return {
        "assumptions": assumptions.assumptions_report(),
        "bounds": assumptions.INPUT_BOUNDS,
        "attribution": [assumptions.CEMS_ATTRIBUTION, assumptions.OSM_ATTRIBUTION],
    }


@app.get("/v1/hazards")
async def get_hazards(request: Request, status: Optional[str] = None):
    """List live incidents and bundled multi-hazard replay footprints."""
    return agent_tools.list_hazards(engine=_engine(request), net=request.app.state.net, status=status)


@app.post("/v1/hazards/upload")
async def post_hazards_upload(request: Request, body: FloodUploadRequest):
    """Intersect an uploaded Copernicus/CEMS flood GeoJSON polygon with a road extract and evaluate C1-C6."""
    _check_compute_rate_limit(request)
    try:
        _validate_geojson_limits(body.geojson)
        base_net = request.app.state.net
        net = base_net if body.region == "burgas_south" else await asyncio.to_thread(network.load_region, body.region)

        def _run_upload():
            confs = _confirmation_dicts(body)
            kw = dict(event_id=body.event_id, source="Uploaded GeoJSON (Copernicus / Operator)",
                      duration_hours=body.hours, duration_source="user_supplied")
            fp = apply_closure_confirmations(
                net, flood_adapter.from_geojson(net, body.geojson, buffer_m=body.buffer_m, **kw), confs
            )
            run = dict(hours=body.hours, journeys=body.journeys, occupancy=body.occupancy,
                       traffic_mode=body.traffic_mode, seasonal_multiplier=body.seasonal_multiplier,
                       value_of_time=body.value_of_time)
            res = costs.evaluate(net, fp, **run)
            _attach_evidence_only(
                res, net, fp, confs,
                lambda footprint: costs.evaluate(net, footprint, draws=0, **run),
                lambda: flood_adapter.from_geojson(net, body.geojson, buffer_m=0, **kw),
            )
            res["map_overlay"] = _build_map_overlay(
                base_net, net, body.region, fp, res, fp.affected_crossings or None
            )
            if body.include_brief:
                res["brief"] = analyst.brief_from_scenario(res)
            return res

        return await asyncio.to_thread(_run_upload)
    except ValueError as err:
        raise HTTPException(422, str(err))


@app.post("/v1/voi/rank")
async def post_voi_rank(request: Request, body: VoiRankRequest):
    """Rank up to 20 crossings by Expected Value of Perfect Information (field inspection priority)."""
    _check_compute_rate_limit(request)
    try:
        eng = _engine(request)
        base_net = request.app.state.net
        net = base_net if body.region == "burgas_south" else await asyncio.to_thread(network.load_region, body.region)
        statuses = {cid: item["status"] for cid, item in eng.open.items()} if body.region == "burgas_south" else {}
        if body.statuses:
            statuses.update(body.statuses)
        return await asyncio.to_thread(
            voi.rank_crossings,
            net,
            crossing_ids=body.crossing_ids,
            statuses=statuses,
            failure_probs=body.failure_probs,
            hours=body.hours,
            daily_isolation_eur_per_person=body.daily_isolation_eur_per_person,
            value_of_time_eur=body.value_of_time_eur,
            hospitals_first=body.hospitals_first,
            top_n=body.top_n,
        )
    except ValueError as err:
        raise HTTPException(422, str(err))


@app.get("/v1/hazards/{event_id}/footprint")
async def get_hazard_footprint(request: Request, event_id: str, region: str = "burgas_south",
                               buffer_m: Optional[float] = Query(None, ge=0, le=5000)):
    """Return the HazardFootprint for an incident or replay event."""
    _check_compute_rate_limit(request)
    try:
        net = await asyncio.to_thread(network.load_region, region)
        return await asyncio.to_thread(agent_tools.get_footprint, event_id, engine=_engine(request),
                                       net=net, buffer_m=buffer_m)
    except ValueError as err:
        raise HTTPException(404, str(err))


@app.post("/v1/costs/scenario")
async def post_cost_scenario(request: Request, body: CostScenario):
    """Multi-hazard indirect-cost model (C1-C6, service tiers, seasonal demand, Monte Carlo P10-P90)."""
    _check_compute_rate_limit(request)
    try:
        return await asyncio.to_thread(_compute_cost_scenario, request.app.state.net, _engine(request), body)
    except ValueError as err:
        raise HTTPException(422, str(err))


@app.post("/v1/calibrate/traffic")
async def post_calibrate_traffic(request: Request, body: TrafficCalibrationRequest):
    """Leave-one-out OD gravity beta calibration and IPF fit across 2-20 supplied crossing counts."""
    _check_compute_rate_limit(request)
    if not 2 <= len(body.crossing_traffic) <= 20:
        raise HTTPException(422, "crossing_traffic must contain between 2 and 20 crossings.")
    try:
        base_net = request.app.state.net
        net = base_net if body.region == "burgas_south" else await asyncio.to_thread(network.load_region, body.region)
        for val in body.crossing_traffic.values():
            assumptions.check_bound("journeys", float(val))
        mapped_ct = _map_crossing_traffic(base_net, body.region, net, body.crossing_traffic)
        if not mapped_ct or len(mapped_ct) < 2:
            raise ValueError("crossing_traffic must resolve to at least 2 distinct crossings.")
        return await asyncio.to_thread(od_demand.calibrate_gravity_beta, net, mapped_ct)
    except ValueError as err:
        raise HTTPException(422, str(err))


def _run_compare(body: RepairComparisonRequest) -> dict:
    return costs.compare_repair_options(
        journeys_a=body.journeys_a,
        occupancy=body.occupancy,
        seasonal_multiplier=body.seasonal_multiplier,
        value_of_time_eur=body.value_of_time_eur,
        daily_isolation_eur_per_person=body.daily_isolation_eur_per_person,
        repair_days_a=body.repair_days_a,
        repair_days_b=body.repair_days_b,
        bypass_days_b=body.bypass_days_b,
        voc_eur_per_km=body.voc_eur_per_km,
        co2_g_per_km=body.co2_g_per_km,
        carbon_eur_per_tonne=body.carbon_eur_per_tonne,
        emergency_logistics_eur_per_person_day=body.emergency_logistics_eur_per_person_day,
        region=body.region,
        crossing_a=body.crossing_a,
        crossing_b=body.crossing_b,
        stock_depletion_threshold_days=body.stock_depletion_threshold_days,
        stock_depletion_multiplier=body.stock_depletion_multiplier,
        bypass_setup_eur=body.bypass_setup_eur,
        mc_draws=body.mc_draws,
    )


@app.post("/v1/costs/compare")
async def post_cost_compare(request: Request, body: RepairComparisonRequest):
    """Compare Road A vs Road B repair sequences with A* VOC/CO2/logistics indirect costs."""
    _check_compute_rate_limit(request)
    try:
        return await asyncio.to_thread(_run_compare, body)
    except ValueError as err:
        raise HTTPException(422, str(err))


class ReviewPackageRequest(BaseModel):
    kind: Literal["compare", "scenario"]
    request: dict = Field(default_factory=dict)


_MAX_REVIEW_PACKAGE_BYTES = 16_000_000


def _live_incident(snapshot: dict | None, event_id: str) -> Optional[dict]:
    for inc in (snapshot or {}).get("incidents") or []:
        if inc.get("id") == event_id or inc.get("crossing") == event_id:
            return inc
    return None


def _review_run(app_state, kind: str, req: dict, *, use_cache: bool,
                source_snapshot: Optional[dict] = None) -> tuple[dict, dict, bool, Optional[str], Optional[dict]]:
    """Validate a stored request with the live API model and run it on the same code path.

    Returns (request, response, offline_reproducible, offline_note, source_snapshot). A live-incident
    scenario is pinned to the incident record read once from the engine, so the package and its
    rerun use the same closed crossings even after the feed moves on.
    """
    if kind == "compare":
        if source_snapshot is not None:
            raise ValueError("source_snapshot is only valid for scenario packages")
        body = RepairComparisonRequest.model_validate(req)
        return body.model_dump(), _run_compare(body), True, None, None
    # The analyst brief may come from an LLM, so it is never part of a reproducible package.
    body = CostScenario.model_validate({**req, "include_brief": False})
    is_replay = bool(body.event_id and body.event_id.upper().startswith("EMSR"))
    if body.crossings is not None or is_replay:
        if source_snapshot is not None:
            raise ValueError("source_snapshot is only valid for live-incident scenarios")
        res = _compute_cost_scenario(app_state.net, app_state.engine, body, use_cache=use_cache)
        return body.model_dump(), res, True, None, None
    if source_snapshot is not None:
        if source_snapshot.get("event_id") != body.event_id:
            raise ValueError("source_snapshot.event_id does not match the request event_id")
        crossings = review.snapshot_crossings(source_snapshot)
        record = source_snapshot.get("incident")
        res = _compute_cost_scenario(app_state.net, app_state.engine, body, incident_crossings=crossings,
                                     incident_record=record if isinstance(record, dict) else None)
        return body.model_dump(), res, True, None, source_snapshot

    eng = app_state.engine
    snap = eng.snapshot
    version = (snap or {}).get("version", eng.version)
    inc = _live_incident(snap, body.event_id)
    if inc is None:
        note = (
            f"Scenario follows live incident '{body.event_id}' (situation version {version}), which is not "
            "in the current situation; a later or offline rerun sees a different incident state."
        )
        res = _compute_cost_scenario(app_state.net, eng, body, use_cache=use_cache)
        return body.model_dump(), res, False, note, None
    # Resolve the closed crossings exactly as the live path does, but from this one record.
    fp_dict = agent_tools.get_footprint(
        body.event_id, engine=SimpleNamespace(snapshot={"incidents": [inc]}, net=None),
        net=network.load_region(body.region) if body.region != "burgas_south" else app_state.net,
        hours=body.hours, buffer_m=body.buffer_m,
    )
    crossings = [str(c) for c in fp_dict.get("affected_crossings") or []]
    if not crossings:
        raise ValueError(f"Live incident '{body.event_id}' resolves to no closed crossing")
    pinned = review.live_incident_snapshot(body.event_id, inc, crossings, version)
    res = _compute_cost_scenario(app_state.net, eng, body, incident_crossings=crossings, incident_record=inc)
    note = (
        f"Scenario follows live incident '{body.event_id}' (situation version {version}). The package "
        "pins that incident record in source_snapshot; the rerun uses it instead of the current feed."
    )
    return body.model_dump(), res, True, note, pinned


@app.post("/v1/review/package")
async def post_review_package(request: Request, body: ReviewPackageRequest):
    """Run a comparison or scenario and return a self-checking review package for independent rerun."""
    _check_compute_rate_limit(request)
    try:
        req, res, offline, note, snapshot = await asyncio.to_thread(
            _review_run, request.app.state, body.kind, body.request, use_cache=True
        )
        return review.build_package(
            body.kind, req, res, offline_reproducible=offline, offline_note=note, source_snapshot=snapshot,
            seal_key=config.review_seal_key(),
        )
    except ValueError as err:
        raise HTTPException(422, str(err))


@app.post("/v1/review/verify")
async def post_review_verify(request: Request):
    """Recheck a review package's digest, rerun its request without caches and report MATCH or MISMATCH."""
    _check_compute_rate_limit(request)
    raw = await request.body()
    if len(raw) > _MAX_REVIEW_PACKAGE_BYTES:
        raise HTTPException(413, f"Review package exceeds {_MAX_REVIEW_PACKAGE_BYTES} bytes")
    try:
        package = json.loads(raw)
    except ValueError:
        raise HTTPException(422, "Review package is not valid JSON")
    try:
        review.validate_package(package)
        return await asyncio.to_thread(
            review.verify_package,
            package,
            lambda kind, req, snapshot=None: _review_run(
                request.app.state, kind, req, use_cache=False, source_snapshot=snapshot
            )[1],
            config.review_seal_key(),
        )
    except ValueError as err:
        raise HTTPException(422, str(err))


@app.post("/v1/repair/plan")
async def post_repair_plan(request: Request, body: RepairPlanRequest):
    """Build a multi-crew, budget-constrained repair sequence for a priority catalogue."""
    _check_compute_rate_limit(request)
    try:
        return await asyncio.to_thread(
            repair_plan.plan_repairs,
            region=body.region,
            crews=body.crews,
            budget_eur=body.budget_eur,
            hospitals_first=body.hospitals_first,
            weights={"b": body.weight_b, "c": body.weight_c, "a": body.weight_a},
        )
    except ValueError as err:
        raise HTTPException(422, str(err))


@app.post("/v1/analyst/explain")
async def post_analyst_explain(request: Request, body: CostScenario):
    """Rule-based analyst briefing grounded strictly in deterministic tool outputs."""
    _check_compute_rate_limit(request)
    try:
        base_net = request.app.state.net
        net = await asyncio.to_thread(network.load_region, body.region)
        mapped = network.region_crossings(base_net, body.region, net, body.crossings)
        return await asyncio.to_thread(
            analyst.explain_scenario,
            net=net,
            engine=_engine(request),
            crossings=mapped,
            event_id=body.event_id,
            hours=body.hours,
            journeys=body.journeys,
            occupancy=body.occupancy,
            traffic_mode=body.traffic_mode,
            seasonal_multiplier=body.seasonal_multiplier,
            value_of_time=body.value_of_time,
        )
    except ValueError as err:
        raise HTTPException(422, str(err))


@app.get("/v1/galileo/cap/{crossing}")
async def get_galileo_cap(request: Request, crossing: str):
    """Mock CAP 1.2 alert payload demonstrating the Galileo EWSS output channel (prototype only)."""
    _check_compute_rate_limit(request)
    net = request.app.state.net
    if crossing not in net.crossings:
        raise HTTPException(404, f"Unknown crossing: {crossing}")
    c = net.crossings[crossing]
    scen = await asyncio.to_thread(network.scenario, [crossing], 24, 30, None, None, None, net)
    m = scen["modelled"]
    return galileo.mock_cap_alert(
        incident_id=f"CAP-{crossing}",
        crossing_name=c["name"],
        lat=c["lat"],
        lon=c["lon"],
        people_isolated=m["population_disconnected"],
        people_losing_access=m["population_losing_access"],
    )


@app.post("/v1/admin/poll/{slug}")
async def admin_poll(request: Request, slug: str, x_operator_key: Optional[str] = Header(None)):
    _authorise(x_operator_key, request)
    module = SLUG.get(slug)
    if not module:
        raise HTTPException(404, f"Unknown source; use one of: {', '.join(SLUG)}")
    await _engine(request).poll_now(module)
    return _engine(request).health[module.NAME]


@app.get("/robots.txt", include_in_schema=False)
async def robots():
    return PlainTextResponse("User-agent: *\nDisallow: /\n")
