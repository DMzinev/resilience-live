# Independent Assessment: Execution vs. Technical Proposal

Assessor role: independent code and concept reviewer. Date: 20 Nov 2026. Commit assessed: `be18f81`.

## 0. Baseline and lineage

| Version | Date | Location | Role in this assessment |
|---|---|---|---|
| Proposal v2 (EN) | 5 Nov 2026 | `colibri-main/resilience/PROPOSAL.md` (local) | Origin of pitch, F1–F4 fusion, "satellite flags, human confirms" |
| Техническо предложение (BG) | 6 Nov 2026 | `Resilience Watch – техническо предложение.docx` (local) | Origin of GFM-first detection, `PH = V/24·k·Δt·h`, EU hosting (Frankfurt), GHSL |
| **Technical Proposal (baseline)** | **14 Nov 2026** | [`technical-proposal-baseline.md`](technical-proposal-baseline.md) | **Scored baseline.** The code cites its sections (e.g. `app/costs.py:1`, `app/assumptions.py:22`) |

The baseline was not in the repository before this assessment, so the "Technical Proposal Section x.y" references in the code could not be checked by readers. It is now committed unchanged.

Method: read every module against the proposal, ran the test suite (`40 passed, 8 skipped`), and ran independent probes against the bundled `burgas_south` graph (results quoted below are reproducible with the scripts described in Appendix B).

---

## 1. Score

**Overall fidelity to the original vision: 80 / 100.** The core idea is delivered and, in honesty and guardrails, exceeds the proposal. Points are lost on demand data, validation completeness, and a late economics layer that departs from the proposal's "every number from a deterministic tool on the graph" principle.

| Area (proposal section) | Weight | Score | Why |
|---|---:|---:|---|
| WP1 Hazard adapters (§5) | 15 | 85 | `HazardFootprint` matches §5.1 field for field; flood + fire (EMSR738) end-to-end; `no_overlap` and `unknown` honoured. Earthquake (stretch) only exists as a type and a buffer constant. |
| WP2 Cost engine C1–C6 + Monte Carlo (§4.1, §4.2, §4.5) | 20 | 80 | All components, seeded P10/P50/P90, C1 and C3 never summed. Deviation: C1 uses one worst-case detour for all traffic, not Σ over OD classes (§4.2), so it is an upper bound (see 3.1). |
| WP3 Service tiers (§4.3) | 10 | 90 | 397 tiered OSM services, thresholds and weights in one registry, labelled non-empirical. |
| WP4 Demand layer (§4.4) | 10 | 60 | Seasonal slider and road-class fallback done. GHSL/WorldPop not done; NSI 2021 only for Bolyarovo; README still says the Burgas census cross-check is pending. |
| WP5 AI analyst (§6) | 15 | 90 | Tool contract and validator go beyond §6.4 (word-numbers, dates, places, injection). Deterministic by default. Optional LLM is Gemini (non-EU processor, key in URL query). |
| WP6 Backtest and validation (§9) | 15 | 70 | Three-bound S1, sourced 48 h / 528 h durations, EMSR738 reconciliation: strong. Missing: closed-edge precision/recall (Appendix A task 6), independent `networkx` recomputation (acceptance test 1), multi-assumption tornado (only traffic is varied). |
| WP7 Galileo (§7) | 5 | 80 | Mock CAP 1.2, `status=Test`, OSNMA marked unverified. The new `/v1/eu/space-resilience` text leans toward the claims §7 warns against. |
| Cross-cutting principles (§6.1, Appendix A rules 1–7) | 10 | 80 | Labels, assumption registry, attribution, unknown≠safe: excellent. Broken by hard-coded economics constants (3.2) and the verdict resting on one unverified number (3.3). |
| **Weighted total** | 100 | **80** | |

Acceptance tests (§9.3): 1 partial (no independent `networkx` check), 2 ✅, 3 ✅, 4 ✅, 5 ✅.

---

## 2. Change log against the baseline

Legend: ✅ delivered as proposed · ➕ beyond proposal · ⚠️ deviation · ❌ not delivered

| # | Proposal item | Status | What changed | Evidence |
|---|---|---|---|---|
| 1 | Stdlib Python server (§6.5, App. A) | ⚠️ | Replaced by FastAPI + SQLAlchemy + Postgres. Reasonable; makes the "minimal dependencies" rule moot. | `requirements.txt`, `docs/architecture.md` |
| 2 | `HazardFootprint` interface (§5.1) | ✅ | Identical fields, plus `data_gaps`, `displaced_places`. | `app/hazard_adapters/base.py:42` |
| 3 | Flood adapter refactor (§5.3) | ✅ | Closures + GeoJSON polygons, 300 m buffer (M3). | `app/hazard_adapters/flood.py` |
| 4 | Fire adapter, EMSR738/740 choice (§5.4, D4) | ✅ | EMSR738 chosen; duration derived from CEMS acquisitions (24/72/192 h), not a placeholder. Network extended (`emsr738_yambol_burgas.json`). | `docs/backtest.md` §3 |
| 5 | Earthquake adapter (§5.5, stretch) | ❌ | Only `HazardKind` literal and `EARTHQUAKE_BUFFER_M`. Acceptable as stretch. | `app/assumptions.py:54` |
| 6 | C1–C6 + MC (§4) | ✅ / ⚠️ | Delivered; C1 aggregation simplified (3.1). | `app/costs.py:342` |
| 7 | Service tiers (§4.3) | ✅ | | `app/assumptions.py:11` |
| 8 | Gridded population GHSL/WorldPop (§4.4, BG draft) | ❌ | Not started; partial NSI 2021 fill. | `README.md` honesty rules |
| 9 | Traffic counts (§4.4) | ⚠️ | Still user-entered / road-class default, as the proposal allowed. | `app/assumptions.py:80` |
| 10 | Agent tools + validator (§6) | ✅ ➕ | Validator stronger than specified. | `app/agent/validator.py` |
| 11 | LLM server-side, off by default (§6.5) | ✅ / ⚠️ | Provider is Gemini (US); API key sent as URL query parameter. | `app/agent/analyst.py:184` |
| 12 | Backtest S1 + precision/recall + tornado (§9, App. A task 6) | ⚠️ | Three-bound S1 ➕; precision/recall and full tornado missing. | `scripts/backtest.py` |
| 13 | Acceptance test 1 with `networkx` (§9.3) | ❌ | No independent graph library check. | `tests/` |
| 14 | Galileo mock CAP (§7) | ✅ | | `app/galileo.py:44` |
| 15 | "Do not say the app uses Galileo" (§7) | ⚠️ | `/v1/eu/space-resilience` lists "Galileo High Accuracy / OSNMA" and "A* economics aligned with CER Directive 2022/2557" as layers. Labelled design target, but reads as a capability. | `app/galileo.py:97` |
| 16 | GFM as primary flood detector (BG draft §3–4) | ⚠️ | Dropped to an optional `FLOOD_EXTENT_URL`. Consistent with the EMSR693 lesson in baseline §2. | `app/sources/flood_extent.py:50` |
| 17 | EU hosting, Frankfurt (BG draft §5) | ✅ / ⚠️ | Render Frankfurt. Render is a US-owned provider; free Postgres expires after 30 days. | `render.yaml:5` |
| 18 | Gabrovo NACH / hybrid F repair order | ➕ | Not in proposal. Offline precomputed, cleanly isolated. Adds a second region and a second ranking method. | `docs/gabrovo-nach-repair.md` |
| 19 | Road A vs B opportunity-cost ledger (VOC, CO₂, logistics) | ➕ ⚠️ | Not in proposal (§4.1 limits money to C6 = time × VOT). Hard-coded to one Tsarevo case. | `app/costs.py:524` |
| 20 | A* routing | ➕ ⚠️ | Not in proposal. Correct (admissible) but slower than the existing Dijkstra on these graphs (3.4). | `app/network.py:96` |
| 21 | BG/EN UI, Operator Mode, security headers, rate limits | ➕ | Good engineering hygiene beyond scope. | `app/main.py:77` |

---

## 3. Findings: algorithms and economics

### 3.1 C1 is an upper bound, not the §4.2 formula

The proposal defines `C1 = Σ_k trips_k × occupancy × days × ΔT_k`. The code uses one value: the **worst** detour across closed edges, applied to **all** daily traffic (`app/costs.py:342`). In S1 that is 2,500 veh/day × 113.6 min (106 km) for every vehicle. Two problems:

- Local trips that never cross the bridge are charged the full detour.
- At 106 km, many trips are cancelled rather than detoured. Charging time for cancelled trips overstates the loss. Standard transport appraisal caps the loss per trip at the trip's value (the "rule of a half" for suppressed demand).

**Refinement:** compute ΔT per settlement-pair OD class from the existing shortest-path trees, and cap each trip's loss at a stated trip value. Report the current number as "upper bound".

### 3.2 The Road A/B ledger is frozen, not modelled

`compare_repair_options` uses literals: `_ROAD_A_DETOUR_MIN = 113.6`, `_ROAD_A_DETOUR_KM = 106.3`, `_BASE_ISOLATED_POP_B = 2485`, five settlement travel times (`app/costs.py:524-537`). The 113.6 min does match a live graph run for `X027`, so they are honest snapshots, but they do not update when the network, region or closure set changes, and the endpoint returns the Tsarevo answer for any request. This breaks baseline §6.1 ("all numbers from deterministic tools") in spirit.

### 3.3 The headline verdict depends on one unverified number

Probe of `compare_repair_options` with all other defaults fixed:

| Assumption | Switching value | Below | Above |
|---|---|---|---|
| Isolation cost (€/person/day, team assumption, default 30) | **€8.6** | "Repair A first" wins | "Bypass B, then A" wins |
| Daily traffic on Road A (default 2,500) | **5,800 veh/day** | "Bypass B, then A" wins | "Repair A first" wins |

The UI shows "Recommended" / "Critical" without these thresholds. **Refinement:** always publish the switching values. "Bypass first is optimal whenever isolation is valued above €8.6 per person per day" is a far stronger and more defensible statement than a verdict built on a €30 guess.

### 3.4 A* is slower here, not faster

On `burgas_south`, the `X027` detour: A* 4.2 ms, exploring 2,160 node expansions (two directions, 1,854-node graph) vs single-source Dijkstra 1.1 ms. The geodesic/v_max heuristic (v_max = 105 km/h, `app/network.py:48`) is too weak on winding rural roads to prune anything. Results are identical, so this is a performance and messaging issue, not a correctness issue. **Refinement:** keep Dijkstra (or bidirectional Dijkstra) for detours; reserve A* with landmark (ALT) heuristics for much larger graphs. Do not present "A*" as an economic feature.

### 3.5 Other economics points

- `isolation_gdp_eur` (`app/costs.py:565`) is a flat €/person/day assumption, not GDP. Rename, or derive from NSI regional GDP per capita with source.
- Isolation € and emergency logistics € may double count if the isolation rate already includes relief costs. State the boundary.
- Source parameters by country: value of time and vehicle operating cost from the EU *Handbook on the External Costs of Transport* (Bulgaria-specific values), carbon from the EIB shadow cost of carbon. Today they are generic constants.
- Monte Carlo draws traffic and population independently, but both are driven by the seasonal multiplier. Correlate them, or the P10–P90 band is too narrow in summer.
- Detour search silently stops after 40 edge pairs (`app/network.py:198`). Add a `data_gaps` entry when this happens.

---

## 4. Findings: secure, fast, EU-based data handling

| # | Finding | Risk | Recommendation |
|---|---|---|---|
| S1 | Global auth-failure lockout (`_AUTH_GLOBAL_MAX_FAILS = 25`, `app/main.py:74`) | Anyone sending 25 wrong keys locks **all** operators out for 60 s, which is a denial-of-service on incident confirmation during a crisis | Per-source limits only, with exponential backoff; or per-operator keys so one attacker cannot lock others |
| S2 | One shared `OPERATOR_KEY` | No individual accountability for "confirmed closure" decisions | Per-operator identities (self-hosted Keycloak in the EU; EUDI Wallet later) |
| S3 | No tamper evidence on the event log | An authority cannot prove after the fact who confirmed what, and when | Hash-chain events: each row stores SHA-256 of the previous row. Cheap, fast, auditable (fits CER Directive / NIS2 expectations) |
| S4 | `CostScenario.crossings` has no length limit (`app/main.py:309`); compute endpoints are unauthenticated and unrated | CPU exhaustion on a free instance | `max_length=20` as in `Scenario`; a simple per-IP token bucket on `/v1/costs/*` and `/v1/analyst/*` |
| S5 | Gemini key in URL; US processor (`app/agent/analyst.py:184`) | Key leaks into proxy logs; scenario data leaves the EU | Header-based auth; switch to an EU provider (e.g. Mistral) or a self-hosted open-weight model in the EU. Keep off by default |
| S6 | Render (US-owned) + free Postgres that expires after 30 days | US CLOUD Act exposure; silent data loss | For authority pilots: EU-owned hosting (Hetzner DE, OVHcloud FR, Scaleway FR, IONOS DE) with managed Postgres and backups |
| S7 | Operator reports and raw payloads may contain personal data | GDPR | Data-minimisation note, 30-day retention already exists (`RAW_RETENTION_DAYS`); add a short DPIA and a processor list |

Speed is not a problem: a full C1–C6 evaluation with Monte Carlo takes ~17–19 ms on the Burgas graph. Most gains come from caching base shortest-path trees per region (they do not change between requests).

---

## 5. The "!!" move: optimal restoration sequencing (exact where affordable, bounded beyond)

### 5.1 What it is

The single most important question in the proposal is *"which crossing matters most to restore first"* (baseline §1, §6.2 `rank_crossings`, `compare`). Today the code answers it two ways: an impact ranking (`network.bridges`) and a hand-built two-road ledger. Neither is optimal once **several** crossings are closed and crews are limited.

The move: treat restoration as a scheduling problem. Solve it **exactly** with dynamic programming over subsets of closed crossings while the set is small. Above that, use a measured, labelled heuristic (§5.4).

```
Let S  = set of crossings still closed
    c(S) = indirect cost per day while S is closed   (from costs.evaluate on the graph, in € or person-hours)
    p_j  = repair days for crossing j                (operator input or assumption)

V(∅) = 0
V(S) = min over j in S of [ c(S) · p_j + V(S \ {j}) ]
```

`V(S)` is the minimum total indirect cost until every crossing is reopened. The arg-min chain is the optimal repair order.

### 5.2 Why this is brilliant and not just "more code"

1. **It is exact for small n and bounded beyond.** It needs one graph evaluation per subset (2ⁿ − 1), not one per ordering (n!). For 10 closed crossings that is 1,023 evaluations instead of 3,628,800 orderings. It is still exponential, so §5.4 sets a hard size limit and a measured fallback for larger sets.
2. **It captures network interaction**, which is exactly where the simple rules fail. Two bridges on the same corridor (for example X045 and X059 on road 9901) give no benefit alone and a lot together. Myopic rules such as Smith's rule (highest marginal benefit per repair-day first) assume benefits add up. On our graph they produced plans up to **12.6 %** (n = 6) and up to **122 %** (n = 14) more expensive than the optimum.
3. **It reuses everything already built.** `c(S)` is `costs.evaluate` with Monte Carlo off. No new data, no new dependencies, every number still comes from the deterministic graph.
4. **It turns the frozen A/B ledger into a general tool** for any region, hazard and number of closures, which fixes findings 3.2 and 3.3 at the same time.
5. **It gives authorities an auditable answer**: "this order minimises cost-of-delay; here is the area under the curve for every alternative; the answer changes only if isolation is valued below €X".

### 5.3 Evidence from the prototype (bundled `burgas_south` graph)

Setup: the top-n crossings from `network.bridges`, single-threaded, Monte Carlo off, 50 random repair-duration sets (1–30 days) per n. Scripts are listed in Appendix B, probes 3–4.

**Exact DP scaling (measured):**

| n closed crossings | Graph evaluations | Wall time | ms / evaluation |
|---|---|---|---|
| 6 | 63 | 0.8 s | 12.6 |
| 8 | 255 | 3.6 s | 13.9 |
| 10 | 1,023 | 17.7 s | 17.3 |
| 12 | 4,095 | 75.8 s | 18.5 |
| 14 | 16,383 | 301.6 s | 18.4 |

Each extra crossing roughly doubles the cost, plus slightly slower evaluations as more edges close. Extrapolated: n = 16 ≈ 20 min, n = 20 ≈ 5 h. The DP matched brute force at n = 6.

**Quality against the exact optimum (gap = extra cost-of-delay area; 50 duration sets per n):**

| Method | n = 8 | n = 10 | n = 12 | n = 14 |
|---|---|---|---|---|
| Current impact ranking | worse in 18/50, max 9.5 % | 20/50, max 10.1 % | 16/50, max 10.4 % | 19/50, max 10.1 % |
| Myopic greedy (dynamic Smith's rule) | 49/50, max 42.9 % | 50/50, max 92.4 % | 50/50, max 94.8 % | 50/50, max 122 % |
| Beam search (width 8) + swaps | 40/50, max 17.6 % | 50/50, max 34.1 % | 50/50, max 63.5 % | 50/50, max 85.2 % |
| Rollout on impact ranking | 1/50, max 1.6 % | 1/50, max 1.3 % | 0/50 | 0/50 |
| **Impact ranking + swap/insertion local search** | **0/50** | **0/50** | **0/50** | **0/50** |

**Bounded heuristic cost (fresh cache, one duration set):**

| n | Impact + local search | Evaluations |
|---|---|---|
| 10 | 4.0 s | 91 |
| 14 | 8.3 s | 183 |
| 20 | 13.3 s | 397 |
| 30 | 105.6 s | 4,997 |

Interpretation:
- The existing impact ranking is a good seed. It is optimal in about 60 % of cases and never more than about 10 % worse.
- The value of the move is in closing that 10 %, and in *proving* optimality where it can.
- Generic shortcuts are the wrong fallback on this graph. Greedy and beam search are myopic about paired crossings and do much worse than the current ranking.
- The right fallback is the impact ranking improved by local search, which matched the optimum in all 200 trials. That is evidence, not a guarantee, so its output must be labelled "heuristic" unless the DP certified it.

### 5.4 Scope, size limits and fast-path design

The move must not break the fast-data-handling goal, so the tool uses tiers with hard limits. Times below are measured on the development machine used for this assessment; a free-tier host will be slower.

| Closed crossings n | Mode | Latency | Label |
|---|---|---|---|
| n ≤ 8 | Exact DP, synchronous | ≤ 4 s | "optimal" |
| 9 ≤ n ≤ 12 | Return impact ranking + local search at once (≤ 6 s); run the exact DP as a background job (≤ ~80 s), then certify or replace the answer | fast answer, then certified | "heuristic", then "optimal" |
| 13 ≤ n ≤ 20 | Impact ranking + local search only | ≤ ~15 s | "heuristic, not certified" |
| n > 20 | Rejected (HTTP 422), consistent with S4 `max_length=20` | — | — |

Speed and pruning measures, all compatible with the deterministic-tools rule:
- **Cache `c(S)` per (region, closure set, input assumptions).** `c(S)` does not depend on repair durations, so changing repair-day estimates, or re-ranking as crews report progress, costs no new graph evaluations. In the benchmark, 50 duration sets on n = 14 reused one set of 16,383 evaluations.
- **Prune by interaction groups.** Crossings whose closures never share an affected settlement or route can be handled as separate groups. Only interacting crossings (such as the paired bridges on road 9901) need joint enumeration. This step is proposed, not yet measured.
- **Lean evaluator.** The DP only needs C1 person-hours and C3 people. A `c(S)` path that skips C2/C4/C5 tiers, together with the cached base shortest-path trees from §4, should cut the 12–18 ms per evaluation substantially. This is unmeasured and is an implementation task.
- **Parallelism.** Subsets of equal size are independent, so the DP layers can be split across workers if the host allows.
- **Uncertainty.** Run the chosen order at P10 and P90 inputs (2 × n extra evaluations for a fixed order) and report whether the order would change.

Other limits:
- One crew is assumed. Multiple crews extend the state to (S, crew finish times), which raises the cost further; for crews > 1 use the local-search tier only.
- `c(S)` inherits every assumption of `costs.evaluate`, including the C1 upper-bound issue in 3.1.
- Output must carry the switching values from 3.3.
- Evidence covers one region (`burgas_south`) and random 1–30-day durations; repeat the benchmark for `gabrovo` before relying on the tier limits there.

### 5.5 Proposed addition to the technical proposal

> **§6.2a `optimise_restoration(closed_crossings, repair_days, crews=1)`** returns the cost-minimising repair order. It runs subset dynamic programming over `costs.evaluate` for n ≤ 8 (synchronous) and 9–12 (background certification), and impact ranking plus swap/insertion local search for 13–20, labelled "heuristic". Requests with n > 20 are rejected. The output includes the cost-of-delay area for the chosen order and for the plain impact ranking, the optimality label, and the switching values of the dominant assumptions. It replaces the hard-coded Road A/B ledger. Acceptance tests:
> - DP equals brute force for n ≤ 7.
> - Local search equals the DP on a fixed seed set at n = 10.
> - n = 20 completes in ≤ 20 s on the reference host.

---

## 6. Prioritised refinement plan

| Priority | Item | Effort | Closes finding |
|---|---|---|---|
| 1 | Fix global auth lockout; limit `crossings` length; rate-limit compute endpoints | 1–2 h | S1, S4 |
| 2 | Publish switching values in the A/B comparison | 2 h | 3.3 |
| 3 | `optimise_restoration` (tiered: exact DP ≤ 12, local search ≤ 20, `c(S)` cache) replacing hard-coded ledger | 8–10 h | 3.2, §5 |
| 4 | C1 per-OD with trip-value cap; label current value "upper bound" until then | 4–6 h | 3.1 |
| 5 | Backtest: closed-edge precision/recall, `networkx` check, multi-assumption tornado | 4 h | WP6 gaps |
| 6 | Hash-chained event log; per-operator keys | 4 h | S2, S3 |
| 7 | EU-sovereign profile: EU host + EU LLM provider option, header-based key | 3 h config | S5, S6 |
| 8 | Tone down `/v1/eu/space-resilience` to proposal §7 wording; drop "A*" from economic labels | 1 h | Change log 15, 20 |
| 9 | NSI 2021 for all Burgas settlements; GHSL as stretch | 4 h | WP4 |

## Appendix A. Test run

`python -m pytest tests -q` → 40 passed, 8 skipped (commit `be18f81`).

## Appendix B. Probes used

All probes import `app.network` and `app.costs` and use only bundled data:

1. Routing: `net.detour_metrics(net.closed_edges(["X027"]))` vs `net.times([a], closed, reverse=False)` on `burgas_south`, timed with `time.perf_counter`.
2. Switching values: scan `costs.compare_repair_options(daily_isolation_eur_per_person=x)` for x in 0–40 step 0.1, and `journeys_a` in 100–10,000 step 100; record where the lowest `comprehensive_indirect_eur` option changes.
3. Sequencing: `c(S)` = `costs.evaluate(net, closed_edges=..., hours=24, journeys=2500, occupancy=1.5, draws=0)`, with C1 × €12.5/h + C3 people × €30/day; top crossings by `network.bridges` impact; DP as in §5.1 compared with brute-force permutations and the impact order.
4. Scaling and heuristics: exact DP timed for n = 6, 8, 10, 12, 14 with a fresh cache. Heuristics were compared with the optimum on 50 seeded duration sets per n (`random.Random(1000 + n)`, 1–30 days): myopic greedy, beam width 8, rollout on the impact order, and the impact order with swap/insertion first-improvement descent. Heuristic timings were taken with a fresh cache for n = 10, 14, 20, 30.
