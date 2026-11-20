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
| `GET /v1/network` | road network by `?region=` (supports ETag) |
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
| `POST /v1/costs/scenario` | C1–C6 indirect-cost engine + map overlay with P10–P90 sensitivity range |
| `POST /v1/costs/compare` | Conditional Road A vs Road B indirect-cost comparison (Tsarevo fixture or dynamic `region`/`crossing_a`/`crossing_b` + opt-in stock depletion) |
| `POST /v1/costs/sequence` | Generalized repair sequencing (exact bitmask DP / insertion local search) + Value-of-Information (`VOI`) scout ranking |
| `GET /v1/costs/proof` | Runtime verification proofs for tight A* admissibility/parity (`minutes` & `GC`), flow conservation, scaling, and diamond ground truth |
| `POST /v1/analyst/explain` | validated rule-based analyst brief grounded in tool outputs |
| `GET /v1/priority` | precomputed hybrid-F repair order by `?region=` (e.g. `gabrovo`) |
| `GET /v1/galileo/cap/{crossing}` | mock CAP 1.2 alert prototype for Galileo EWSS (non-operational) |

## Multi-hazard engine, rule-based analyst, and limitations

- **Canonical repository:** `DMzinev/resilience-live` (FastAPI + pytest + `/v1/` routes).
- **`app/assumptions.py`**: holds every assumed threshold, buffer (`300 m` flood, `500 m` fire), demand multiplier, road-class traffic fallback, and Monte Carlo seed/draw count with provenance status, returned by `assumptions_report()`.
- **`app/hazard_adapters/`** (`base.py`, `flood.py`, `fire.py`): normalises closure-based floods, GeoJSON flood polygons, and wildfire burnt-area polygons (`data/replay/emsr738_fire.json` from CEMS `EMSR738`) into `HazardFootprint` with exact 2D segment-segment intersection and local equirectangular degree-to-metre padding. Missing inputs are reported as `unknown`; non-overlapping footprints report `no_overlap`.
- **`app/costs.py`**: computes `C1` detour delay (person-hours), `C2` service-tier access loss, `C3` wall-clock isolation (`people × hours`, reported separately from `C1` and never summed with it), `C4` service outage, `C5` displacement, and optional `C6` EUR valuation with seeded Monte Carlo `P10`/`P50`/`P90` assumption-sensitivity ranges varying duration, population factor, speed factor, traffic, and occupancy.
- **Bundled OSM extracts (from Geofabrik `bulgaria-latest.osm.pbf` via `scripts/build_from_pbf.py`):**
  - `data/burgas_south.json`: `unclassified` and above roads (original `1,854` nodes / `2,219` edges / `74` crossings unchanged) + `397` Tier 1/2/3 OSM services.
  - `data/burgas_south_rezovo.json`, `data/burgas_south_4x4_tracks.json`, `data/burgas_south_all_roads.json`: extended south/east to include Rezovo (`41.97–42.52 N, 27.35–28.05 E`) for the three-bound S1 road-completeness comparison (standard vehicles `2,485` isolated vs 4x4 tracks `@ 10 km/h` vs all drivable roads).
  - `data/emsr738_yambol_burgas.json`: Yambol–Bolyarovo–Burgas extract (`2,794` nodes, `3,280` edges, `517` Tier 1/2/3 services) running `EMSR738` end-to-end with `72 h` (`24–192 h`) duration from CEMS monitoring acquisitions and official NSI 2021 Bolyarovo census village populations (`bolyarovo.bg PREBROYaVANE_2021.pdf`).
- **`app/agent/`** (`tools.py`, `validator.py`, `analyst.py`): deterministic **Rule-based analyst** tool contract and adversarial guardrail validator (rejects ungrounded digits/scaled numbers/word-numbers/comparative approximations, unsupported percentages/units/dates/causes, ungrounded village/facility names, unconditional safety claims, unknown `evidence_ids`, inverted P10–P90 ranges, and injection leaks). The demo runs strictly deterministically without any live LLM API calls.
- **`app/galileo.py`**: design prototype generating non-operational mock CAP 1.2 payloads for Galileo EWSS (`status=Test`). In `GET /v1/eu/space-resilience`, Galileo HAS/OSNMA authentication and EU CER Directive 2022/2557 alignment are explicitly listed as **future design targets** rather than active layers; A* is a shortest-path routing algorithm only (equivalent in travel times to Dijkstra).
- **`scripts/backtest.py` & `docs/backtest.md`**: three-bound S1 Tsarevo flood backtest, `2 day / 22 day` duration scenarios with primary BNT/BTA sources, `1,000/2,500/5,000` veh/day tornado, and `EMSR738` CEMS/EFFIS validation.
- **Gabrovo repair-order extension (`Repair order` tab, `GET /v1/priority?region=gabrovo`):** integrates `data/gabrovo.json` (`12,424` nodes, `376` crossings), Space Syntax NACH (`scripts/nach.py`), JRC/EFAS RP100 modelled flood scenario (`data/replay/gabrovo_flood_rp100.json`), and hybrid score `F = (0.4·B + 0.4·C + 0.2·A) / effort` repair ordering (`scripts/repair_priority.py`, optional offline deps in `scripts/requirements-gabrovo.txt`). Full Bulgarian user guide & methodology: [docs/README.bg.md](docs/README.bg.md), [docs/gabrovo-nach-repair.md](docs/gabrovo-nach-repair.md), [docs/glossary.md](docs/glossary.md).
- **Proposal traceability:** baseline [docs/technical-proposal-baseline.md](docs/technical-proposal-baseline.md) (cited as "Technical Proposal Section x.y" in code) and the independent [execution assessment](docs/proposal-assessment.md).
- **License & Attribution:** MIT ([LICENSE](LICENSE)). © European Union, Copernicus Emergency Management Service; © OpenStreetMap contributors (ODbL).

## Run locally

For a reproducible **offline, read-only demonstration** (bundled roads and overlays,
SQLite, no feed requests, API key, external database or map tiles):

```powershell
python -m pip install -r requirements.txt -r requirements-dev.txt
python scripts\run_demo.py
```

Open `http://127.0.0.1:8766`. For automated API and actual BG/EN renderer checks
that start and stop their own demo, run
`python scripts\verify_demo.py --launch --url http://127.0.0.1:8767` (Node.js 22 required).
The [stabilization runbook](docs/stabilization-runbook.md) gives the next agent
ordered tasks, evidence boundaries, exact commands and a two-minute rehearsal.

For **live monitoring**:

```
pip install -r requirements.txt
set OPERATOR_KEY=local-key
uvicorn app.main:app --port 8090
python -m pytest tests
```

Without `DATABASE_URL`, the service uses SQLite (`live.db`).

## Deploy (Render)

1. **Autonomous GitHub → Render pipeline:** Render is configured with **Auto-Deploy: After CI Checks Pass** on `DMzinev/resilience-live` (`main`). Pushing any commit runs [.github/workflows/deploy.yml](.github/workflows/deploy.yml) (`pytest tests -v`), and once CI passes Render automatically builds and updates the live service from [render.yaml](render.yaml).
2. **One-command update:** Locally, run `py -3 scripts/update_online.py -m "describe change"` to run all tests, commit, and push `main`.
3. **Blueprint setup:** In Render, **New → Blueprint** on `DMzinev/resilience-live` (`main`) provisions the free Python web service and Postgres DB in Frankfurt (`OPERATOR_KEY` is generated in **Environment**).
4. **Keep-alive:** The service pings `RENDER_EXTERNAL_URL/v1/health` every 10 minutes, and [.github/workflows/keepalive.yml](.github/workflows/keepalive.yml) pings `${{ vars.PUBLIC_URL }}/v1/health` every 14 minutes when repository variable `PUBLIC_URL` is set.

Render's free Postgres expires 30 days after it is created. If the database is unavailable, the service keeps running in memory.

## Hosting, Data Handling, Retention, and Verification Boundaries

- **Verified in repository config:** `render.yaml` configures `region: frankfurt` for both the web service and the managed PostgreSQL database; the optional external Gemini explainer in `app/agent/analyst.py` is disabled by default (`ANALYST_LLM_ENABLED=0`).
- **Not verified (do not assume sovereignty or compliance):** provider corporate jurisdiction, subprocessors, backup storage locations, cross-border transfers, and data durability are not verified in this repository. Setting `region: frankfurt` in `render.yaml` **does not establish EU data sovereignty or GDPR compliance**; free Render PostgreSQL expires 30 days after creation and the app falls back to non-durable in-memory state. No compliance or sovereignty claims are made.
- **Records that may contain personal data:**
  - `operator_actions`, `events`, and `incidents.evidence` store free-text operator `note` inputs and upstream feed descriptions.
  - `raw_payloads` stores fetched upstream feed bodies (exposed via unauthenticated `GET /v1/raw`), with URL query parameters stripped by `_clean_url`.
  - Transient in-memory rate-limit maps (`auth_failures`, `auth_lockouts`, `compute_requests`) hold client IP addresses for up to the lockout/rate-limit window.
- **What `RAW_RETENTION_DAYS` does and does not cover:** `RAW_RETENTION_DAYS` (default `30`, enforced by `Store.prune()`) deletes aged rows from `raw_payloads` (and prunes aged `events` / closed `incidents` past `max(RAW_RETENTION_DAYS, 30)` days). It does **not** delete or anonymise records in `operator_actions`, `operator_audit_chain`, `source_state`, or `kv`.

## Self-Hosted EU Container Blueprint (Sovereign Path)

To run outside Render's free tier on EU-jurisdiction infrastructure without external JS CDN dependencies or third-party tile/LLM calls:

1. **Container stack:** Build and run [Dockerfile](Dockerfile) + [compose.eu.yml](compose.eu.yml) (`postgres:16-alpine` persistent volume + non-root Uvicorn app).
2. **Zero external CDN & configurable EU tiles:** Leaflet 1.9.4 is vendored locally with matching SHA-256 SRI digests under `app/static/vendor/leaflet/`; set `TILE_URL` and `TILE_ATTRIBUTION` to point to a self-hosted EU PMTiles/OSM tile proxy and restrict cross-origin access via `ALLOWED_ORIGINS`.
3. **Optional EU LLM explainer & tamper-evident operator chain:** Keep `ANALYST_LLM_ENABLED=0` for offline deterministic briefings, or point `EU_LLM_BASE_URL` at an EU OpenAI-compatible model endpoint (Mistral/vLLM). Operator actions sent via `POST /v1/reports` (with optional authenticated `X-Operator-Actor`) are hash-chained into `operator_audit_chain` and verified via `Store.verify_audit_chain()` (`/v1/health` reports `database.audit_chain_ok`).
4. **Multi-feed flood extent:** `FLOOD_EXTENT_URL` accepts comma-separated Copernicus GFM / CEMS delineation GeoJSON endpoints bounded by `MAX_HTTP_BYTES`, `MAX_GEOJSON_FEATURES`, and `MAX_GEOJSON_VERTICES`.
