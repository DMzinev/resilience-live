# Stabilization and next-agent runbook

This is the current handoff. Older briefs in `docs/review/` are historical task
lists, not proof of completion. Do not introduce new scores or features to make
the demo look more complete. Keep fixes small and record actual results.

## What this stabilization changes

| Problem | Change / remaining boundary |
|---|---|
| Table price differs from banner/verdict | All three show `comprehensive_indirect_eur`. Core time + isolation remains separately labelled in CSV/breakdown. |
| Slow S2 / repeated calculations | UI requests one scenario with `include_brief: true`; its validated local brief uses exactly those results, not a second calculation or LLM call. Hazard distance annotation prunes distant boundary segments. Cold S2 still takes seconds; cached repeats should be faster. |
| S2 shown as future work | Removed Roadmap badges; still explicitly labels polygon-derived road closures as modelled, not observed. |
| C3 has no unit / Base differs from P50 | Base is labelled separately from assumption sensitivity; isolation exposure has units `people x hours`. Never add it to active travel time. |
| Offline sources look broken or safe | Snapshot exposes polling state; UI says local replay / polling disabled and unverified road status. Zero feed records do not mean safe roads. |
| Offline map is blank | Bundled road polylines replace remote tiles in the demo; overlays, crossings and services remain visible. Simulated Galileo traces are opt-in. |
| S1 overstates historical isolation | Visible history caveat separates phases and the hypothetical repair ledger. The generated backtest no longer claims the forestry tracks were the historical interim route. |
| OD results look measured | Cards show method sensitivity and assumed missed trips; API explains normalization limitations. Existing OD totals are NOT fixed demand across closure sets. See priority 1 below. |
| Eight skipped tests | Dev requirements now include NumPy, SciPy and Shapely. Runtime remains independent of these offline script dependencies. |
| Proxy isolation unproven | Regression covers two clients behind a trusted proxy for both compute limits and auth lockouts. Real Render ingress remains a deployment check, not proved by spoofing headers locally. |

No claim of a live LLM integration being externally validated, Galileo operation,
EU sovereignty, or measured economic accuracy is justified by these changes.

## 1. Establish one reproducible checkout

1. Use `DMzinev/resilience-live`. Start from the branch/commit containing this
   runbook; do not assume a worktree branch has been merged to `main`.
2. Record `git rev-parse HEAD`, `git status --short --branch` and
   `git log -5 --oneline`. Preserve other people's uncommitted changes.
3. Use Python 3.12 and Node.js 22. In PowerShell, from the repository root:

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-dev.txt
   .\.venv\Scripts\python.exe -m pytest -q -rs
   node --check app\static\app.js
   .\.venv\Scripts\python.exe scripts\verify_demo.py --launch --url http://127.0.0.1:8767
   git diff --check
   ```

4. The launch check starts a separate read-only SQLite demo, waits for health,
   checks API contracts, executes the real cost-card/comparison render functions
   in BG and EN with Node, and stops its child process even on failure. A nonzero
   exit means stop and fix; do not paste a success summary from an older run.
5. No tests should skip with the dev dependencies installed and `CI_SLOW` unset.
   The former eight skips are the repair-priority math tests in
   `tests/test_gabrovo_priority.py`, whose helper imports SciPy/Shapely.
   They were not database-dependent tests. Do not install the PBF/raster build
   toolchain just to run these tests.
6. CI runs both pytest and the self-contained API/renderer check. This does not
   replace a real-browser visual review.

## 2. Browser proof, not just HTTP 200

1. Start `python scripts\run_demo.py` in a terminal and keep it open.
   Open `http://127.0.0.1:8766`; use a fresh browser session.
2. In browser developer tools, capture `error` and `unhandledrejection` events,
   and inspect failed requests. Never accept a screen stuck on "Computing".
3. Live view must say local replay / polling disabled, with unverified status;
   road lines should be visible without any tile requests.
4. Select S2. Verify burnt polygons, red closed roads, 552 modelled isolated
   residents, a C1 severed/missed-trip explanation, units and the Analyst tab.
   Confirm the API response's `brief.headline` equals its `headline`.
5. Select S1. Read the history warning. The default is the standard-road
   extended extract INCLUDING Rezovo, not an already-open 4x4 assumption.
   For each option, compare the visible comprehensive total, banner, CSV
   comprehensive column and difference-from-lowest. All must use the same basis.
6. Expand the scenario details. Base C3 and Monte Carlo P50 can differ: Base is
   the unperturbed input result; P50 is the midpoint of assumption draws. Neither
   is an observed loss. Check the `people x hours` unit and the method range.
7. Switch BG/EN; repeat S2 and S1. Set traffic to Unknown: no stale old comparison
   or invented winner should survive. Switch S2 -> Live quickly while loading:
   the final active map must be Burgas South, not an out-of-order S2 network.
8. Use a phone-width viewport (390 x 844), then desktop. Check split/map/data
   buttons, scrollable tables, tooltips, overflow and keyboard focus.
9. Save screenshots of the scenario picker, S1 comparison and S2 map/cards in
   review evidence. Record commit, viewport, language and whether tiles were off.
   Node renderer checks do not prove map layout, interactions or absence of all
   browser errors.

## 3. Economic modelling: next priority, one-day time box

The aggregate OD method reallocates the SAME supplied total across whichever OD
pairs a closure set affects. Thus adding a closure can reduce its allocated missed
trips. This is a demand-normalization limitation, not evidence that the extra
closure improved access. It remains unfixed in this stabilization.

1. Preserve `journeys` compatibility but label it affected-trip scenario volume.
   Do not use it to claim monotonic missed trips across closure sets.
2. Add operator-entered daily totals **per crossing**, with explicit Unknown,
   distinct from population and seasonal occupancy. Never infer Road B traffic
   from Road A or the bypass's frozen reference volume.
3. Build a fixed baseline OD assignment before closing roads. Use operator
   crossing counts to constrain scale; OD assumptions split this known total,
   not generate it. Keep the same assigned flows when comparing closure sets.
4. Handle routes crossing BOTH crossings without counting the same trip twice.
   If count constraints cannot identify unique OD demand, expose that uncertainty
   or inconsistent inputs rather than silently summing/renormalizing counts.
5. Route assigned trips after closure into unaffected, rerouted and unserved.
   C1 includes extra time for completed trips only. Missed trips remain a separate
   loss with unknown monetary value unless explicitly valued; they are not free.
6. Keep the old maximum-detour calculation as a labelled proxy alongside the
   assumed OD method. Their spread is method sensitivity, NOT a calibrated
   confidence interval or proof that the OD number is the true correction.
7. Connect S1's repair ledger to the same fixed-demand calculation for each repair
   phase. Do not change only the visible label while leaving its hard-coded C1
   totals and tornado on the old basis. Preserve core/comprehensive distinctions.
8. Tests must include a tiny hand-computable graph, a shared-crossing route,
   one-way/parallel edges, missing traffic, zero traffic, inconsistent counts,
   and an independent NetworkX recomputation. For ONE fixed OD matrix, closing
   more edges must not reduce unserved trips. Test actual conservation identities,
   not a few memorized fixture numbers or a blanket beta-monotonicity assertion.
9. Run the full commands above and regenerate `python scripts\backtest.py`.
   Compare the generated diff; report changed method, inputs and assumptions.
   Stop at the time box: retain explicitly labelled proxies rather than invent
   traffic observations, new optimization frameworks or safety claims.

### S1 consistency check

`scripts\verify_demo.py` prints X027, X045 and both using the SAME region
`burgas_south_rezovo`, 24 h, 2,500 assumed journeys/day and occupancy 1.5.
At this stabilization, illustrative outputs are:

| Closure | C1 person-hours | Missed trips/day (assumed allocation) | Modelled isolated residents |
|---|---:|---:|---:|
| X027 | 2,986 | 0 | 0 |
| X045 | 0 (severed, not no loss) | 2,500 | 2,485 |
| Both | 2,463 | 444.4 | 2,485 |

These are NOT observed traffic data and should not become immutable truth tests.
The base `burgas_south` extract excludes Rezovo's 70 residents and returns 2,415,
not 2,485. Never mix the base graph with the extended graph's frozen settlement
table. C3 counts modelled residents without a Tier 1 route; missed trips count
daily travel demand. They measure different things and must be displayed with
their network, duration and traffic basis.

## 4. S1 historical phases: evidence before integration

1. **5–7 Sept 2023:** separate initial disruption from a claim that every vehicle
   lost every route. X027's archived >12 t restriction does not establish a full
   closure for cars.
2. **7–27 Sept:** establish the opening time, geometry and vehicle restrictions
   of the interim route through Tsarevo from primary sources. Until then, mark
   those details unknown; do not identify an OSM forestry track as that route.
3. **From 27 Sept:** the BTA/RIA release announces the temporary ford opening to
   all vehicles. This is not proof of zero remaining travel-time costs.
4. Primary source: [BTA/RIA, 26 September 2023](https://www.bta.bg/bg/news/bulgaria/oficial-messages/529197-api-izgraden-e-obhoden-pat-pri-razrusheniya-ot-navodneniyata-most-na-pat-iii-99).
   Its statement that transit would no longer go through Tsarevo contradicts a
   blanket 22-day claim of complete isolation.
5. Only integrate phase-specific costs after the relevant route and traffic
   assumptions are explicit. The current 48 h and 528 h runs are hypothetical
   fixed-closure stress tests, not a reconstruction of historical total losses.

## 5. Deployment and demo independence

1. Do not rely on Render availability or its expiring free database for judging.
   `run_demo.py` overrides DATABASE_URL with local SQLite, disables polling,
   external LLMs, tiles, keepalive and operator writes, and binds only loopback.
   With writes disabled there is no operator-key demo lockout to bypass; production
   authentication remains unchanged. Do not disable auth on a public deployment.
2. Render proxy verification needs the REAL ingress: from separate clients, record
   which address the application rate limiter actually sees. Fabricated XFF
   headers only test parsing; they do not prove a trusted production proxy.
3. Keep proxy trust restricted to verified ingress networks. Shared NAT users can
   still share an IP-based quota even with perfect forwarding. A loopback demo
   avoids the judge-network issue; do not call production globally exempt.
4. Production database expiry and in-memory degradation remain operational risks.
   Verify backup/restore and retention separately; Frankfurt configuration alone
   does not establish EU sovereignty or compliance.
5. Save a two-minute recording and verify playback with networking disconnected.
   There is no automated recording supplied by these scripts.

### Two-minute offline rehearsal

- 0:00–0:15: show local replay / unverified feed status and bundled road map.
- 0:15–0:50: open S1, explain hypothetical vs historical phases; compare options
  using ONE comprehensive total, then show C1 versus C3 and the data gaps.
- 0:50–1:25: open S2; show Copernicus footprint, modelled closed roads, 552
  isolated residents, separate missed trips and assumption sensitivity.
- 1:25–1:50: open Analyst; explain this is a validated deterministic briefing
  based on the same scenario, not an untested live LLM.
- 1:50–2:00: show sources/provenance and explain what data would improve estimates.

## 6. Handoff and freeze

1. Commit code, related docs and regression tests on the session's branch; list
   actual commands/results and remaining evidence gaps. Do not claim deployed
   or merged until verified. The historical review briefs do not override this.
2. Owner action: confirm repository visibility and event eligibility directly
   with organizers. Do not automatically publish a private repository. The public
   Rules PDF previously checked did not resolve the quoted local fresh-code rule.
3. Feature freeze: 22 November 2026. Use 23–26 November for fixes, rehearsal and
   recorded fallback, not more engines, tabs, map layers or AI providers.
4. Do not accept the patch solely because the test count increased. Require a
   clean run, no unexplained skips, API contract checks and the browser proof.

## Verification recorded for this revision

- Full suite: **101 passed, zero skipped**. One upstream Starlette/httpx
  deprecation warning remains; it is not a failed test.
- Self-starting offline verifier: passed SQLite/read-only settings, S1 scenario
  reconciliation, comparison deltas, S2 overlays/brief and both BG/EN production
  renderers. Node syntax check and generated backtest succeeded.
- Real browser: S2 map/polygons/closed roads and cost cards rendered, Analyst
  opened, S1 historical warning and comprehensive table rendered. BG/EN switching,
  Unknown traffic (no winner) and rapid S2 -> Live restoration were checked;
  no captured page errors or rejected promises occurred. Application resources
  came from localhost, including Leaflet; no external tiles were requested.
- Screenshots were captured in the review conversation. A dedicated 390 px
  phone viewport, fresh-clone browser rehearsal, real Render ingress, historical
  interim-route reconstruction and a saved fallback recording still need the
  explicit checks above. An iframe-based phone emulation was blocked by the
  browser's frame security policy and was removed; it is not counted as proof.
- This is a local branch stabilization, not a deployment or completed fixed-demand
  economic redesign.
