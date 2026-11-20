> Archived reviewer brief (committed copy of a local hand-off file). Implemented on `main`; kept for traceability against `docs/technical-proposal-baseline.md`. Priority tag P1 = highest-priority next item.

# Resilience Watch — Coding-agent brief, ROUND 2

Reviewer: independent assessor (checking role). Implementer: coding agent (you).
Reviewed: `origin/main` @ `7a36f4e` (round-1 tasks T1–T9 commits `03ee6ca`..`bbcd19b`).
Baseline at review: `python -m pytest -q` → **49 passed, 8 skipped**. Every task below must keep this green and add its own tests.

Ground rules (unchanged from round 1):
- The source of truth is `docs/technical-proposal-baseline.md` (§4.1–4.5 cost model, §6 data, §7 security/EU, §9 validation).
- C1 (detour delay, person-hours) and C3 (isolation, € assumed) stay **separate**. Never add them up silently.
- Unknown ≠ zero. Every number carries a provenance label: Observed / Reported / Modelled / Assumed.
- Do not add heavy dependencies (no torch, geopandas, OR-tools, or new DBs). Stdlib, numpy and networkx (tests only) are fine.
- BG + EN for every user-visible string.
- "P1" marks the single highest-priority item. It is a review priority tag only.

---

## 0. Round-1 verification (what you did — reviewer verdict)

| Task | Verdict | Note |
|---|---|---|
| T1 verdict from data | ✅ | `lowest_comprehensive_indirect_eur`, tie/insufficient_data, case_study block. Correct. |
| T2 per-source backoff + auth hardening | ✅ | strikes, exp. backoff ≤960 s, `hmac.compare_digest`. |
| T3 input bounds + compute rate limit | ✅ | Probed: NaN/inf/neg/huge → 422; 21 crossings → 422; 31st call/60 s → 429. |
| T4 severed vs reroutable | ⚠️ **partial** | Bug B1 below — mixed scenarios still report "none". |
| T5 Gemini key in header | ✅ | `x-goog-api-key`, redacted in logs. |
| T6 isolation renamed/labelled | ✅ | `isolation_cost_eur_assumed` + deprecated alias. |
| T7 Galileo wording | ✅ | |
| T8 backtest + independent networkx test | ✅ | S1 P=1.00 R=0.50 (FN X045) documented honestly. |
| T9 ops/data docs | ✅ | Missing proxy config → B4. |

Overall: the work follows the proposal and does not overcomplicate it. Input validation is solid. The remaining weaknesses are in **how C1 is estimated** (and how it is shown), not in security or structure.

---

## 1. Bugs to fix first (all verified by probe on `7a36f4e`)

### B1 — Mixed severed + reroutable closures report `unserved_demand: "none"` (HIGH; this is the real case study)
Where: `app/costs.py` `evaluate()` ~lines 355–362.
Cause: if *any* closed edge has a detour (`max_detour is not None`), the code sets `unserved_demand="none"` and `blocked_journeys_per_day=0`, even if other closed edges are severed.
Repro (Burgas South, hours=24, journeys=2500, occupancy=1.5, draws=0):

| crossings | severed | reroutable | current output | expected |
|---|---|---|---|---|
| X027 + X045 (**S1 case study**) | 1 | 1 | C1 7,100 ph, unserved "none" | unserved "partial", blocked > 0 |
| X024 + X055 + X027 | 2 | 1 | C1 7,100, "none", blocked 0 | "partial", blocked > 0 |
| X045 | 1 | 0 | blocked_route_no_detour, blocked 2,500 | OK |

Fix:
- `unserved_demand`: `"none"` if severed_edges == 0 and not truncated; `"total"` if reroutable == 0 and severed > 0; otherwise `"partial"`. If `truncated` → `"unknown"`, plus a data-gap string.
- `blocked_journeys_per_day`: until task P1 lands, set it to `None` for "partial" (unknown, **not 0**) with a note *"share of journeys crossing the severed link not modelled"*. Once P1 lands, fill it from the OD model.
- When "total", label `blocked_journeys_per_day` as `"basis": "all supplied journeys (proxy)"`.

Tests (add to `tests/test_multihazard_costs.py`): the three rows above. Assert `unserved_demand == "partial"` and `blocked_journeys_per_day != 0` for both mixed cases.

### B2 — Option 3 label hard-codes "−89% iso" (MEDIUM)
Where: `app/costs.py` `compare_repair_options`, Option 3 `short_en`/`short_bg`. The UI shows it at `app/static/app.js:167`.
Repro: `bypass_days_b=4` → actual `avoided_c3_pct` = 56, but the label still says −89%.
Fix: build the label from the computed `avoided_c3_pct` (rounded integer). If it is not computable, omit the percentage.
Test: with bypass_days_b=4, `"56" in short_en` and `"89" not in short_en`.

### B3 — UI hides unserved demand and data gaps (MEDIUM)
Where: `app/static/app.js` `costCardsHtml` (~1143–1200).
Problem: a severed route shows C1 = plain "0". `unserved_demand`, `blocked_journeys_per_day`, `note`, `data_gaps` and `truncated` are never shown. Some "Unknown" strings are not translated to BG.
Fix:
- When `unserved_demand != "none"`, show a badge under C1: EN "Route severed — N journeys/day cannot complete (not included in C1)"; BG "Маршрутът е прекъснат — N пътувания/ден не могат да се осъществят (не са включени в C1)". If N is null: "number unknown" / "броят е неизвестен".
- Show `data_gaps` as a collapsible list.
- Never render 0 for a severed C1. Render "— (severed)" / "— (прекъснат)".
- Build UI strings with `textContent`, not `innerHTML`, wherever server text is shown. See B5 for the banner.
- Bump the static cache version (currently v9 → v10).
Check: manual screenshot for X045 and X027+X045, in BG and EN.

### B4 — Render proxy IP config: rate limit and lockout are probably global (MEDIUM, security)
Where: `render.yaml` startCommand uses `--proxy-headers` but sets no `FORWARDED_ALLOW_IPS`. `TRUSTED_PROXIES` (`app/config.py:22`) is not set and only does exact matches.
Effect: uvicorn trusts `X-Forwarded-For` only from 127.0.0.1 by default. On Render every client then probably appears as the proxy IP, so the per-IP compute limit (30/min) and the auth lockout become shared by **all users** (one user can lock everyone out).
Fix:
1. First verify: temporarily log `request.client.host` and `X-Forwarded-For` on Render (one deploy), then remove the log.
2. Support CIDR in `TRUSTED_PROXIES` with `ipaddress.ip_network(..., strict=False)`.
3. Set `FORWARDED_ALLOW_IPS` and `TRUSTED_PROXIES` in `render.yaml` as env vars, with values documented in `docs/operations.md` (Render publishes its proxy range; if it is unknown, document the risk and use the right-most untrusted XFF hop).
4. Test: `tests/test_security.py` — a request from a trusted CIDR proxy with XFF=1.2.3.4 is rate-limited as 1.2.3.4; an untrusted peer's XFF is ignored.

### B5 — Minor correctness and hygiene (LOW)
- Switching value `switching_isolation_eur_per_person_day_opt1_vs_opt3` ignores Option 2 even when Option 2 wins (e.g. A=10, B=2, bypass=2 → first_b wins, yet the value refers to 1 vs 3). Fix: also return `switching_vs_winner` (winner vs best alternative), or rename the UI text to make "Opt1 vs Opt3" explicit. Do not silently change the existing field.
- `banner_en`/`banner_bg` contain `<b>` HTML that is rendered via `innerHTML`. Return plain text plus structured numbers; let the UI apply bold.
- Auth lockout: attempts during an active lockout keep escalating it. Don't count attempts while the account is already locked (prevents a permanent lockout by an attacker).

---

## 2. P1 — Population-weighted OD C1 (the single highest-value next step)

### Why (facts, not opinion)
Baseline §4.2 defines **C1 = Σ_k trips_k × occupancy × ΔT_k** over OD pairs k. The current code uses a **proxy**: worst single-edge detour × *all* supplied journeys. Probes show this is wrong in both directions:

| closure | current proxy C1 (ph) | OD-gravity C1 (ph) | OD unserved trips/day | comment |
|---|---|---|---|---|
| X027 (Kiten, road 99) | 7,100 | **2,995** | 0 | proxy charges everyone the worst 113.6 min detour; the weighted mean detour is 47.9 min |
| X024 (road 7908) | 1,894 | **0** | 0 | no populated place-to-place shortest path uses it → proxy overestimates |
| X045 (Tsarevo, 9901) | 0 (blocked) | 0 | **2,500** (all affected) | OK, but now quantified per pair |
| X027 + X045 (S1) | 7,100, "none" | **2,478** | **439** | proxy hides the 439 cut-off trips (B1) |

(Prototype: 35 places, gravity weight w_ij = pop_i·pop_j·exp(−β·t0_ij), β=0.05 /min, scaled so Σ affected trips = journeys input; total evaluation time ≈ 50 ms, 35 single-source Dijkstras on the existing `net.times`.)
β sensitivity for X027: β=0.02 → 2,588; 0.05 → 2,995; 0.10 → 4,292. That spread is the Assumed band and must be shown as such.

This is the move that improves the project most because:
- It implements the **proposal's own formula** (§4.2) rather than a shortcut, so it is not scope creep.
- It turns "indirect cost of a road closure" into **who loses how much**: trips rerouted, trips cut off, and which places. This is the core value of the product.
- It fixes B1 at its root: unserved trips become a measured quantity instead of a flag.
- It reuses code that already exists in the repo (`scripts/repair_priority.py` lines ~66–69 and ~301–329: OD among places, demand ∝ pop_i·pop_j, a penalty for disconnected pairs). No new dependency is needed. It runs in about 50 ms.

### Specification
New module `app/od_demand.py` (≤ ~200 lines):
```python
def build_od(net, *, beta: float = 0.05, max_places: int = 50) -> OD
    # nodes = place nodes with population>0 (merge places sharing a node), top max_places by population
    # base[i][j] = net.times([i], frozenset(), reverse=False)[j]   (cache per network/region, compute once at load)
    # w[i][j] = pop_i * pop_j * exp(-beta * base[i][j]), i != j, j reachable
def evaluate_od(od, net, closed: frozenset[int], *, journeys: float | None, occupancy: float, hours: float) -> dict
    # recompute times for origins only (35 Dijkstras); for each pair:
    #   unaffected (t == t0) | rerouted (t > t0, dT = t - t0) | unserved (unreachable)
    # scale k = journeys / sum(w over affected pairs)   <- journeys = affected trips/day (same meaning as today)
    #   if journeys is None -> scale from AADT/road-class default in assumptions.py and label "Assumed"
    # C1_ph = sum(k*w*occ*dT/60 over rerouted) * hours/24
    # unserved_trips_per_day = sum(k*w over unserved)
    # return: c1_person_hours, rerouted_trips_per_day, unserved_trips_per_day,
    #         mean_detour_min (weighted), p90_detour_min, affected_pairs, unserved_pairs,
    #         top_places_losing: [{place, unserved_trips, extra_person_hours}] (top 5),
    #         beta, beta_band: {0.02: c1, 0.10: c1}, method: "od_gravity", provenance: "Modelled (gravity, β assumed)"
```
Integration (keep it small):
- In `costs.evaluate()`, add `components.C1_detour_delay.od` = the dict above, and `c1_method` = `"od_gravity"` when places are available, else `"worst_detour_proxy"`. **Keep the proxy value** in `proxy_person_hours` for comparison for one release.
- The headline C1 switches to the OD value only when `c1_method == "od_gravity"`. Document this in `docs/cost-model.md` (a new §"C1 OD method", with a formula block and the β assumption).
- Fill B1's `blocked_journeys_per_day` from `unserved_trips_per_day`.
- Unserved trips are **not** monetised into C1. Report them next to C3 (isolation) as "trips/day cut off". Optionally compute `unserved_person_hours_equiv` with a clearly labelled penalty (e.g. reuse repair_priority's 480 min). It must never be added to C1 silently.
- `compare_repair_options`: run OD for each option's closure set. The verdict logic (T1) is unchanged; it just receives better C1 inputs.
- UI: one extra line under C1: "X trips rerouted (avg +Y min), Z trips cut off; most affected: Place A, Place B" (BG + EN). No new map layers in this task.

### Through-traffic caveat (must be documented, optional to implement)
The OD covers place↔place trips inside the extract only. Through traffic (e.g. tourists entering Burgas South from outside on E87/I-9) is missing. Minimal fix, if you implement it: add "gateway" pseudo-places at the nodes where motorway/trunk/primary edges leave the extract bbox, with weight = an assumed share of `journeys` (default 0.3, in `assumptions.py`, labelled Assumed). If not implemented, add it to `data_gaps` as "through-traffic not modelled".

### Acceptance tests (`tests/test_od_demand.py`)
1. X024 alone → `od.c1_person_hours == 0` and `affected_pairs == 0` (the proxy would say 1,894).
2. X027 alone → `unserved_trips_per_day == 0`, `0 < c1 < proxy_person_hours`, and the weighted mean detour is below `max_detour_min` (113.6).
3. X045 alone → `c1 == 0`, `unserved_trips_per_day ≈ journeys` (within 1%).
4. X027+X045 → `unserved_trips_per_day > 0` and `< journeys`; `unserved_demand == "partial"`.
5. **Independent check:** rebuild the place-node graph in networkx (as in `tests/test_multihazard_costs.py:378-440`), compute the same weighted sums, and assert agreement within 0.5%.
6. Monotonicity: adding a closed edge never decreases `c1 + unserved-equivalent`; a higher β never decreases the mean detour for X027 (sanity property).
7. Performance: `evaluate_od` on burgas_south takes < 300 ms on CI (simple timer and assert; skip if CI is flagged slow).
8. Gabrovo region: runs without error and returns `c1_method` (whichever applies).

### Backtest update
Re-run `scripts/backtest.py` and add a column "C1 OD" next to "C1 proxy" in `docs/backtest.md`, plus the β band. Do not claim accuracy: there is no observed OD data. Say "Modelled; validated for internal consistency only; external validation requires AADT counts or mobile/ANPR OD from API Bulgaria / municipal sources (data gap)".

---

## 3. Smaller improvements (do only after B1–B4 and P1)

- **S1 Duration uncertainty → cost band.** `DurationEstimate` already carries p10/p90. Where both are present, report C1/C3 at p10/p50/p90 hours (linear in hours, so this is cheap). Where they are absent, keep `is_unknown` and do not invent a band.
- **S2 Flood polygon → closure confidence.** `hazard_adapters/flood.py` uses a flat 300 m buffer (rule M3). Add `distance_m` per matched edge (already computable in `match_network_to_geometry`) and expose it, so the UI can show "within 50 m" vs "within 300 m". No model change.
- **S3 Refactor `compare_repair_options` (~580 lines)** into option builders + a comparison step, **only** if you touch it for P1 anyway. Pure move; tests must stay identical.

## 4. Do NOT do (yet)
- Exact DP repair sequencing (benchmarked: 14 crossings → ~300 s; not worth it now). The greedy + top-8 exact approach in the Gabrovo hybrid is enough.
- New endpoints, new map layers, or an ML traffic model.
- Merging C1 and C3 into one euro total without labels.
- Any change to the Gemini default (it stays off).

## 5. Order of work and commits
1. B1 (+ tests) → 2. B2 → 3. B4 (verify on Render first) → 4. P1 (`od_demand.py`, integration, tests, docs) → 5. B3 UI (now that OD fields exist, show them together) → 6. B5 → 7. S1/S2 if time allows.
Use one commit per item, with messages like `fix(costs): partial unserved demand for mixed closures (B1)`. Run `python -m pytest -q` before each push.

## 6. What the reviewer will check
- Re-run the B1 probe table and the OD table in §2. The numbers should match within ±2% (β=0.05, journeys=2500, occupancy=1.5, hours=24).
- The independent networkx test exists and passes.
- No "0" is shown for a severed C1 anywhere in API or UI.
- `docs/cost-model.md` and `docs/backtest.md` list β and through-traffic as Assumed/data gap.
- Test count rises from 49 and nothing is newly skipped.
