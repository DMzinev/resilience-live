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
