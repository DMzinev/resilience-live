# Resilience Watch Live

Real-time decision support for authorities in the Burgas south and Tsarevo pilot area in Bulgaria. It reads official feeds, fuses them into a status per bridge or crossing, and keeps a running tally of the **indirect cost** of failed crossings: people cut off from hospitals, person-hours of isolation and person-hours lost to detours.

Detection depends on the publishers and takes minutes to hours. Recalculation takes milliseconds.

## Live sources

| Source | What it gives | Poll |
|---|---|---|
| Bulgarian road agency DATEX II (official) | closures, restrictions, hazards on road | 5 min |
| Meteoalarm BG341 (official national met service) | orange or red rain and flood warnings | 10 min |
| Copernicus EMS rapid mapping | open activations in Bulgaria (area of interest) | 30 min |
| GloFAS through Open-Meteo | river discharge above the cell's p99 | 6 h |
| Flood extent (optional, `FLOOD_EXTENT_URL`) | Sentinel-derived flood polygons | 30 min |
| Operator reports (authenticated) | close, report, open, clear, traffic | instant |

## Status rules (fusion)

- **F1:** an official or operator closure → **confirmed**.
- **F2:** strong evidence (inundation or hazard on road) plus support from at least 2 sources → **confirmed**.
- **F3:** strong evidence, a restriction or a report → **reported**.
- **F4:** any other evidence (warning, area of interest, discharge, chronic) → **suspected**.
- **F5:** no active evidence → **normal**. Expired records, and sources silent longer than their maximum staleness, drop out.
- **F6:** after an operator reopens a crossing, feed evidence observed before the reopen is ignored.
- **F7:** a hazard-worded restriction planned for more than 60 days counts as **chronic**: a known weakness, suspected only.

## Matching rules

- **M1:** a DATEX record point within 400 m of a crossing on the same road matches.
- **M2:** otherwise, a point within 150 m matches.
- **M3:** a flood polygon within 300 m matches. The engine never interpolates between record points.

## Honesty rules

- Every number is labelled **Observed**, **Modelled** or **Assumed**.
- Detour cost needs traffic figures from the operator. Without them, the console says "needs traffic data" and never invents a value.
- Population comes from OpenStreetMap tags. A cross-check against the 2021 NSI census is still pending.
- The service consumes Sentinel-derived *products*. It does not process imagery and makes no Galileo-specific claim.

## API (v1)

| Method and path | Purpose |
|---|---|
| `GET /v1/health` | health check |
| `GET /v1/network` | road network (supports ETag) |
| `GET /v1/situation` | current snapshot |
| `GET /v1/stream` | server-sent events (SSE) |
| `GET /v1/sources` | source status |
| `GET /v1/incidents` | incidents |
| `GET /v1/signals` | evidence signals |
| `GET /v1/events` | event log |
| `GET /v1/raw` | archived raw payloads |
| `POST /v1/reports` | operator report; needs the `X-Operator-Key` header |
| `POST /v1/scenario` | what-if for 1 to 20 crossings, e.g. `{"crossings":["X045"]}` |
| `POST /v1/admin/poll/{source}` | force a poll; needs the key |
| `GET /v1/assumptions` | registry of all assumed constants and provenance |
| `GET /v1/hazards` | live incidents and bundled multi-hazard replay events |
| `GET /v1/hazards/{event_id}/footprint` | `HazardFootprint` (closed edges, facilities, gaps) |
| `POST /v1/costs/scenario` | C1–C6 indirect-cost engine with Monte Carlo P10–P90 |
| `POST /v1/analyst/explain` | validated AI analyst brief grounded in tool outputs |
| `GET /v1/galileo/cap/{crossing}` | mock CAP 1.2 alert prototype for Galileo EWSS (non-operational) |

## Multi-hazard engine, analyst agent, and limitations

- **`app/assumptions.py`**: holds every assumed threshold, buffer (`300 m` flood, `500 m` fire), demand multiplier, road-class traffic fallback, and Monte Carlo seed/draw count, returned by `assumptions_report()`.
- **`app/hazard_adapters/`** (`base.py`, `flood.py`, `fire.py`): normalises closure-based floods, GeoJSON flood polygons, and wildfire burnt-area polygons (`data/replay/emsr738_fire.json` from CEMS `EMSR738`) into `HazardFootprint`. Missing inputs are reported as `unknown` (never safe or zero); non-overlapping footprints explicitly report `no_overlap`.
- **`app/costs.py`**: computes `C1` detour delay, `C2` service-tier access loss, `C3` isolation (reported separately, never infinite), `C4` service outage, `C5` displacement, and optional `C6` EUR valuation with seeded Monte Carlo P10/P50/P90 ranges. **Limitation:** `data/burgas_south.json` currently maps Tier 1 `hospitals` only, so Tier 2 (`essential`) and Tier 3 (`community`) report `unknown` until `scripts/build_network.py --enrich-services` is run against Overpass.
- **`app/agent/`** (`tools.py`, `validator.py`, `analyst.py`): deterministic tool contract and guardrail validator (rejects numbers absent from tool outputs, rejects `"safe"` claims when data gaps exist, requires `evidence_ids` per action). External LLM calls are off by default (`ANALYST_LLM_ENABLED=1` with `GEMINI_API_KEY`); otherwise a deterministic grounded explainer runs.
- **`app/galileo.py`**: design prototype generating mock CAP 1.2 payloads for Galileo EWSS (non-operational, marked `status=Test`). Browser geolocation does not verify OSNMA authentication.
- **`scripts/backtest.py` & `docs/backtest.md`**: S1 Tsarevo flood backtest (DATEX II precision/recall and sensitivity tornado table) and `EMSR738` overlap check.
- **Attribution:** © European Union, Copernicus Emergency Management Service; © OpenStreetMap contributors (ODbL).

## Run locally

```
pip install -r requirements.txt
set OPERATOR_KEY=local-key
uvicorn app.main:app --port 8090
python -m pytest tests
```

Without `DATABASE_URL`, the service uses SQLite (`live.db`).

## Deploy (Render)

1. In Render, choose **New → Blueprint** and pick this repository. `render.yaml` creates a free web service and a free Postgres in Frankfurt.
2. `OPERATOR_KEY` is generated for you. Copy it from the service's **Environment** tab.
3. The service pings itself every 10 minutes to stay awake. As a backup, add a repository variable `PUBLIC_URL`, which the `keep-alive` workflow pings.

Render's free Postgres expires 30 days after it is created. If the database is unavailable, the service keeps running in memory.
