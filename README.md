# Resilience Watch Live

Decision support for civil protection and road authorities when floods or fires cut roads. The pilot area is Burgas south and Tsarevo in Bulgaria; Gabrovo and the EMSR738 fire area are bundled as extra regions.

The service reads official feeds, fuses them into a status per bridge or crossing, and estimates the **indirect cost** of each closure: extra travel time on detours, people cut off from hospitals, closed services and displaced residents. Feeds take minutes to hours to report a closure; recalculating the cost takes about a second.

Built for CASSINI Hackathon 12. The specification is [docs/technical-proposal-baseline.md](docs/technical-proposal-baseline.md); code comments cite it as "Technical Proposal Section x.y".

## Live sources

| Source | What it gives | Poll |
|---|---|---|
| Bulgarian road agency DATEX II (official) | closures, restrictions, hazards on road | 5 min |
| Meteoalarm BG341 (national met service) | orange or red rain and flood warnings | 10 min |
| Copernicus EMS rapid mapping | open activations in Bulgaria (area of interest) | 30 min |
| GloFAS through Open-Meteo | river discharge above the cell's p99 | 6 h |
| Flood extent (optional, `FLOOD_EXTENT_URL`) | Sentinel-derived flood polygons, comma-separated URLs | 30 min |
| Operator reports (`X-Operator-Key`) | close, report, open, clear, traffic | instant |

## Rules

Fusion (`app/fusion.py`, F7 in `app/sources/datex.py`):

- **F1:** an official or operator closure → **confirmed**.
- **F2:** strong evidence (inundation or hazard on road) plus support from at least 2 sources → **confirmed**.
- **F3:** strong evidence, a restriction or a report → **reported**.
- **F4:** any other evidence (warning, area of interest, discharge, chronic) → **suspected**.
- **F5:** no active evidence → **normal**. Expired records and sources silent past their staleness limit drop out.
- **F6:** after an operator reopens a crossing, feed evidence observed before the reopen is ignored.
- **F7:** a hazard-worded restriction planned for more than 60 days is **chronic**: suspected only.

Matching:

- **M1:** a DATEX record naming a road matches crossings on that road within 400 m.
- **M2:** a DATEX record naming no road matches crossings within 150 m.
- **M3:** a flood polygon within 300 m matches. Record points are never interpolated.

## Cost model

`app/costs.py` computes C1 detour delay (person-hours, origin–destination gravity model), C2 loss of access per service tier, C3 isolation (people × hours), C4 service outage, C5 displacement and an optional C6 in euros, with seeded Monte Carlo P10–P90 ranges. C1 and C3 measure different things and are never added together. Details: [docs/cost-model.md](docs/cost-model.md).

## Limits

- Every number is labelled **Observed**, **Modelled** or **Assumed**; assumed constants are listed at `GET /v1/assumptions`.
- Detour cost needs traffic figures. Without them the console says so instead of inventing a value; the road-class default is used only when asked for.
- Population comes from OpenStreetMap tags; NSI 2021 census figures are used for the Bolyarovo villages in the EMSR738 extract only.
- The service consumes Sentinel-derived products. It does not process imagery.
- Galileo: `GET /v1/galileo/cap/{crossing}` returns a test-status mock CAP 1.2 message for a what-if closure. Nothing else uses Galileo.
- The analyst brief is rule-based by default. Setting `ANALYST_LLM_ENABLED=1` with `GEMINI_API_KEY`, or with `EU_LLM_BASE_URL` (any OpenAI-compatible endpoint), adds an LLM-written narrative that the validator in `app/agent/validator.py` checks against the tool outputs.
- `X-Operator-Actor` is self-declared by the key holder, and the hash chain in `operator_audit_chain` does not cover the `operator_actions` table the engine replays on start. Neither identifies an operator.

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

```bash
python -m venv .venv
.venv/bin/pip install -r requirements.txt -r requirements-dev.txt
POLLING=0 OPERATOR_KEY=local-key .venv/bin/uvicorn app.main:app --port 8090
.venv/bin/python -m pytest tests
```

On Windows (PowerShell): `.venv\Scripts\pip ...`, then `$env:POLLING="0"; $env:OPERATOR_KEY="local-key"` before `uvicorn`.

`POLLING=0` turns off outbound feed calls; drop it to poll the live sources. Without `DATABASE_URL` the service uses SQLite (`live.db`). Open http://127.0.0.1:8090 for the console and `/docs` for the interactive API. The endpoint list is in [docs/api.md](docs/api.md).

## Working across checkouts

Copilot and Antigravity can use separate checkouts. Committed changes do not
appear in the other checkout automatically. Publish reviewed work to GitHub,
then in the receiving checkout check `git status --short --branch` and preserve
any local work before fetching. On a clean checkout, use `git fetch origin`,
inspect `git log --oneline HEAD..origin/main`, and update with
`git merge --ff-only origin/main`. If the update is refused, stop and reconcile
the branches without discarding changes. A push to `main` can trigger deployment.
Git-ignored files (including local databases and credentials) are not transferred;
back up needed local data separately and never commit credentials.

## Deploy

- **Render:** New → Blueprint on this repository. `render.yaml` creates a free web service and a free Postgres database in Frankfurt and generates `OPERATOR_KEY` and `REVIEW_SEAL_KEY`, which seals review packages (see the service's Environment tab and `docs/cost-model.md`, "Deployment seal").
- **CI:** [.github/workflows/deploy.yml](.github/workflows/deploy.yml) runs the tests on every push and pull request. On `main` it calls the `RENDER_DEPLOY_HOOK` secret if set. Use either that hook or Render's own auto-deploy, not both, or each push deploys twice.
- **Keep-alive:** the service pings its own `/v1/health` every 10 minutes; [keepalive.yml](.github/workflows/keepalive.yml) does the same every 14 minutes when the repository variable `PUBLIC_URL` is set.
- **Self-hosted:** [Dockerfile](Dockerfile) and [compose.eu.yml](compose.eu.yml) run the app with a persistent `postgres:16-alpine` volume. Leaflet is vendored, so the console loads no CDN code; set `TILE_URL` and `TILE_ATTRIBUTION` for your own tile server and `ALLOWED_ORIGINS` for CORS.

Render's free Postgres expires 30 days after creation; the service then keeps running from memory and loses its state on restart.

## Data handling

`render.yaml` places the service and database in Frankfurt. That says nothing about the provider's jurisdiction, subprocessors, backups or transfers, none of which is verified here, so no sovereignty or GDPR claim is made.

Records that may hold personal data: operator notes in `operator_actions`, `events` and `incidents.evidence`; upstream feed bodies in `raw_payloads`, readable without a key at `GET /v1/raw` (query strings are stripped); client IP addresses in the in-memory rate-limit maps for the length of the window.

`RAW_RETENTION_DAYS` (default 30) deletes old `raw_payloads`, and `events` and closed `incidents` older than `max(RAW_RETENTION_DAYS, 30)` days. It does not touch `operator_actions`, `operator_audit_chain`, `source_state` or `kv`. More in [docs/operations.md](docs/operations.md).

## Documentation

| | |
|---|---|
| [docs/api.md](docs/api.md) | endpoints |
| [docs/architecture.md](docs/architecture.md) | modules and data flow |
| [docs/cost-model.md](docs/cost-model.md) | C1–C6, assumptions, uncertainty |
| [docs/fusion-rules.md](docs/fusion-rules.md) | status rules in detail |
| [docs/data.md](docs/data.md) | bundled extracts and how to rebuild them |
| [docs/backtest.md](docs/backtest.md) | S1 Tsarevo flood and S2 EMSR738 fire backtests |
| [docs/gabrovo-nach-repair.md](docs/gabrovo-nach-repair.md) | Gabrovo repair order (NACH, hybrid F) |
| [docs/README.bg.md](docs/README.bg.md) | Bulgarian user guide |
| [docs/proposal-assessment.md](docs/proposal-assessment.md) | independent assessment against the baseline |
| [docs/startup-execution-plan.md](docs/startup-execution-plan.md) | 24-month product and business plan, first 12 weeks, validation and commercial gates |
| [docs/stabilization-runbook.md](docs/stabilization-runbook.md) | ordered stabilization tasks, evidence boundaries and 2-minute rehearsal |
| [docs/changes-2026-11-21.md](docs/changes-2026-11-21.md) | clean-up pass: what changed and why ([agent version](docs/changes-2026-11-21.ai.md)) |

## License

MIT ([LICENSE](LICENSE)). © European Union, Copernicus Emergency Management Service; © OpenStreetMap contributors (ODbL).
