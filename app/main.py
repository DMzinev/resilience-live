"""HTTP API v1 and the operator console. Run: uvicorn app.main:app"""
import asyncio
import hashlib
import hmac
import json
import logging
import time
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import config, network
from .engine import Engine
from .sources import SLUG
from .store import Store

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
STATIC = config.ROOT / "app" / "static"
HEARTBEAT_S = 15


@asynccontextmanager
async def lifespan(app):
    net = network.load()
    store = Store()
    await store.start()
    engine = Engine(store, net)
    await engine.restore()
    app.state.engine, app.state.net, app.state.store = engine, net, store
    app.state.started = time.time()
    app.state.network = await asyncio.to_thread(_network_payload, net)
    engine.start()
    yield
    await engine.stop()
    await store.close()


def _network_payload(net):
    d = net.data
    ranked = network.bridges(net)
    body = {"region": d["region"], "bbox": d["bbox"], "built_at": d["built_at"], "source": d["source"],
            "crossings": ranked["crossings"], "ranking": ranked["ranking"], "note": ranked["note"],
            "places": [{k: p[k] for k in ("name", "kind", "population", "lat", "lon")} for p in d["places"]],
            "hospitals": [{k: h[k] for k in ("name", "lat", "lon")} for h in d["hospitals"]],
            "speeds_kmh": d["speeds_kmh"]}
    text = json.dumps(body, ensure_ascii=False)
    return text, '"' + hashlib.sha1(text.encode()).hexdigest()[:16] + '"'


app = FastAPI(title="Resilience Watch Live API", version="0.1.0", lifespan=lifespan,
              description="Real-time indirect-cost model for infrastructure failure (Burgas south pilot). "
                          "Every number is labelled Observed, Modelled or Assumed.")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["GET", "POST"],
                   allow_headers=["Content-Type", "X-Operator-Key"])


def _engine(request) -> Engine:
    return request.app.state.engine


def _authorise(key):
    if not config.OPERATOR_KEY:
        raise HTTPException(403, "Operator writes are disabled: set OPERATOR_KEY on the server.")
    if not hmac.compare_digest(str(key or ""), config.OPERATOR_KEY):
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
            "generated_at": e.snapshot["generated_at"]}


@app.get("/v1/network")
async def get_network(request: Request, if_none_match: Optional[str] = Header(None)):
    text, etag = request.app.state.network
    if if_none_match == etag:
        return Response(status_code=304)
    return Response(text, media_type="application/json", headers={"ETag": etag, "Cache-Control": "public, max-age=300"})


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
    return await request.app.state.store.raw_list(max(1, min(limit, 200)))


@app.get("/v1/raw/{payload_id}")
async def get_raw(request: Request, payload_id: int):
    row = await request.app.state.store.raw(payload_id)
    if not row:
        raise HTTPException(404, "No stored payload with this id.")
    media = "application/xml" if row["body"].lstrip().startswith("<") else "application/json"
    return Response(row["body"], media_type=media, headers={"X-Source": row["source"].encode("ascii", "ignore").decode(),
                                                            "X-Fetched-At": row["fetched_at"], "X-Url": row["url"]})


@app.get("/v1/stream")
async def stream(request: Request):
    """Server-Sent Events: 'situation' (full snapshot when it changes), 'event' (status transitions), heartbeats."""
    e = _engine(request)
    queue = e.bus.subscribe()

    async def gen():
        try:
            yield "retry: 5000\n\n"
            yield f"event: situation\ndata: {json.dumps(e.snapshot, ensure_ascii=False, default=str)}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    event, data = await asyncio.wait_for(queue.get(), HEARTBEAT_S)
                    yield f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"
                except asyncio.TimeoutError:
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
async def post_report(request: Request, body: Report, x_operator_key: Optional[str] = Header(None)):
    _authorise(x_operator_key)
    try:
        row = await _engine(request).act(body.crossing, body.action, body.at, body.note or "",
                                         {"vehicles_per_day": body.vehicles_per_day, "occupancy": body.occupancy,
                                          "expected_hours": body.expected_hours})
    except ValueError as err:
        raise HTTPException(422, str(err))
    return {"accepted": row, "situation_version": _engine(request).version}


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
    try:
        return await asyncio.to_thread(network.scenario, body.crossings, body.hours, body.threshold, body.journeys,
                                       body.occupancy, body.value_of_time, request.app.state.net)
    except ValueError as err:
        raise HTTPException(422, str(err))


@app.post("/v1/admin/poll/{slug}")
async def admin_poll(request: Request, slug: str, x_operator_key: Optional[str] = Header(None)):
    _authorise(x_operator_key)
    module = SLUG.get(slug)
    if not module:
        raise HTTPException(404, f"Unknown source; use one of: {', '.join(SLUG)}")
    await _engine(request).poll_now(module)
    return _engine(request).health[module.NAME]


@app.get("/robots.txt", include_in_schema=False)
async def robots():
    return PlainTextResponse("User-agent: *\nDisallow: /\n")
