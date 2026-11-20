> Archived reviewer brief (committed copy of a local hand-off file). Implemented on `main`; kept for traceability against `docs/technical-proposal-baseline.md`. Priority tag P1 = highest-priority next item.

# Coding-agent brief: Resilience Watch refinement

Local-only working file. It is excluded from git and must not be committed or pushed.

- Prepared by: independent reviewer (checks work; does not implement).
- Repository: `DMzinev/resilience-live`.
- Code assessed: commit `be18f81` (application code unchanged through `fd0fac1`).
- Baseline: `docs/technical-proposal-baseline.md` (Technical Proposal, 14 Nov 2026). Committed on branch `dimmiz1-independent-proposal-assessment`.
- Full assessment: `docs/proposal-assessment.md` on the same branch. The latest corrections are uncommitted in the reviewer worktree:
  `C:\Users\dimmiz\.copilot\repos\copilot-worktrees\resilience-live\dimmiz1-legendary-garbanzo\docs\proposal-assessment.md`
- Test baseline at `be18f81`: `python -m pytest tests -q` → 40 passed, 8 skipped.

Everything below was verified by reading the code or by running probes on the bundled data. Items marked **Not verified** are not established facts.

---

## 0. Rules for the coding agent

1. Implement the tasks in section 2 in priority order, one task per commit.
2. Before each task, read the cited code. If the code differs from this brief, stop and report the difference rather than guessing.
3. Do not add features outside this brief. Section 4 lists ideas that must not be implemented yet.
4. Preserve existing behaviour unless the task explicitly changes it. Keep BG and EN UI text in sync.
5. Never present model output as operational certainty. Comparisons are conditional on stated assumptions.
6. Never replace unknown or missing values with zero. Report them as unknown or as a `data_gaps` entry.
7. Add a few focused tests for each change: cases that fail before the fix and pass after it. Run `python -m pytest tests -q` after each task. Do not reduce the pass count.
8. For every commit, record in its message: the task ID, the finding ID, the baseline section it relates to, and how it was verified.
9. When finished, write a short report listing for each task: changed files, tests added, test result, and any deviation from this brief. The reviewer will check the diff against this file.

---

## 1. Verified findings (facts)

### F1. Unconditional "Recommended" on the A/B repair comparison (highest priority)

- `app/costs.py:791` sets `"verdict": "Recommended"` for the `bypass_b_then_a` option unconditionally.
- `app/static/app.js:175` also hard-codes `Recommended` in the UI and performs its own separate calculations.
- Probe: call `costs.compare_repair_options(daily_isolation_eur_per_person=0)` with all other defaults. The comprehensive ledger gives `first_a` = **€681,953** and `bypass_b_then_a` = **€852,142**. The more expensive option is still labelled "Recommended".
- Switching points found by scanning with all other defaults fixed (approximate, not universal break-even values):
  - isolation cost ≈ **€8.6 / person / day** (default 30; this value is a team assumption);
  - Road A traffic ≈ **5,800 vehicles/day** (default 2,500).

### F2. The A/B ledger uses frozen literals

- `app/costs.py:524` `_ROAD_A_DETOUR_MIN = 113.6`, `_ROAD_A_DETOUR_KM = 106.3`, `app/costs.py:529` `_BASE_ISOLATED_POP_B = 2485`, plus fixed settlement travel times (around lines 524–537).
- 113.6 min matches a graph run for closure `X027` on `burgas_south`, but these values do not update when the network or closure set changes. The endpoint is a Tsarevo-specific case study, not a general model.
- `app/costs.py:565` names a flat €/person/day assumption `isolation_gdp_eur`. It is not derived from GDP.

### F3. C1 is a worst-detour proxy, not the baseline formula

- Baseline §4.2: `C1 = Σ_k trips_k × occupancy × days × ΔT_k`.
- Code (`app/costs.py` around line 342): the maximum detour across closed edges is applied to all supplied traffic.
- This is not a proven upper bound when there are multiple closures, truncated searches or severed routes.
- The baseline headline proposed adding C1 and C3; the code reports them separately. That separation is a deliberate deviation and should be kept.

### F4. Blocked trips can produce zero C1

Probe on `burgas_south`, 24 h, 2,500 journeys/day, occupancy 1.5, Monte Carlo off:

| Closed crossings | C1 person-hours | C3 people | Detour status |
|---|---:|---:|---|
| X024 | 1,894 | 0 | detour found |
| X024 + X055 | **0** | 0 | `severed_no_detour` |

C1 = 0 is correct for "no detour taken", but the trips are blocked, not free. Any objective or summary that treats this state as zero loss is wrong.

### F5. Detour search truncates silently

- `app/network.py:198`: the search stops after 40 edge pairs with no warning to the caller.

### F6. Global operator-key lockout

- `app/main.py:74` `_AUTH_GLOBAL_MAX_FAILS = 25`; enforcement around lines 121–125.
- After 25 failures from any sources, every operator, including valid ones, is locked out for 60 s.

### F7. Unbounded cost scenario input

- `app/main.py:287` `Scenario.crossings` has `max_length=20`.
- `app/main.py:309` `CostScenario.crossings: Optional[list[str]] = None` has no limit.

### F8. LLM API key in the URL

- `app/agent/analyst.py:184` builds `...:generateContent?key={api_key}`. URLs may be written to logs.
- The LLM is optional and off by default; the provider is Google Gemini.

### F9. Hosting and data durability

- `render.yaml` uses the Frankfurt region and free Postgres. The README states that free Postgres expires after 30 days and the application can fall back to non-durable memory.
- **Not verified:** provider jurisdiction, subprocessors, backups and actual data transfers. "Hosted in Frankfurt" does not by itself establish EU sovereignty or compliance.

### F10. Claims that exceed what is implemented

- `app/galileo.py` around line 97 (`/v1/eu/space-resilience`) lists "Galileo High Accuracy / OSNMA" and "A* economics aligned with CER Directive 2022/2557" as layers. Baseline §7 says not to claim the app uses Galileo. The mock CAP output (`status=Test`, OSNMA unverified) is fine.
- A* (`app/network.py` around line 96): in one measurement for `X027`, A* took 4.2 ms and explored 2,160 nodes; Dijkstra took 1.1 ms. Same result. A* is not an economic feature and is not shown to be faster here.

### F11. Validation gaps against baseline §9

- No closed-edge precision/recall (baseline Appendix A task 6).
- No independent `networkx` recomputation (acceptance test 1, §9.3).
- Sensitivity varies only traffic, not several assumptions.

### F12. Missing features (for information only)

- Earthquake adapter: stretch goal, not implemented. Do not start it.
- GHSL/WorldPop: an unverified upgrade candidate, not a baseline requirement. Do not start it.

---

## 2. Tasks (implement in this order)

### T1. Remove the unconditional recommendation (F1, F2)

Files: `app/costs.py`, `app/static/app.js`, related tests (`tests/test_multihazard_costs.py`, `tests/test_agent_and_api.py`).

Requirements:
- Compute the verdict from one explicitly named objective: the lowest `comprehensive_indirect_eur`, using the same inputs the API received.
- Return the objective name, each option's value and the difference in the API response.
- Ties (equal within a stated tolerance) → no winner; return a neutral status such as `"tie"`.
- Any required input unknown or missing → no winner; return a status such as `"insufficient_data"`.
- Label the result as a conditional model comparison, e.g. "Lower modelled cost under these assumptions", not "Recommended". Provide BG and EN wording.
- Remove the duplicate calculation and fixed label from `app.js`; the UI must display the API's verdict.
- Keep the frozen literals for now, but expose them in the response as clearly labelled case-study inputs (for example `case_study: "Tsarevo, X027"`).
- Optionally return the isolation-cost switching value if it can be computed reliably; otherwise omit it. Do not hard-code €8.6.

Acceptance tests:
- `daily_isolation_eur_per_person=0` → `first_a` is the lower-cost option, and the bypass is not marked as the winner.
- Default inputs → `bypass_b_then_a` is lower-cost.
- An equal-cost case → `"tie"`.
- A missing required input → `"insufficient_data"`, not a winner.
- The UI contains no hard-coded verdict (inspect `app.js`).

### T2. Replace the global auth lockout (F6)

File: `app/main.py`; tests in `tests/test_security.py`.

Requirements:
- Remove the global lockout that blocks valid operators.
- Keep abuse protection per client source, with backoff.
- Trust `X-Forwarded-For` only when the request comes from a configured trusted proxy. If the deployment needs it, add a configuration setting; otherwise use the direct client address.
- Use a constant-time comparison for the key if one is not already used.

Acceptance tests:
- Many failures from source A do not block a valid key from source B.
- Repeated failures from source A still block source A.
- A spoofed `X-Forwarded-For` from an untrusted client does not evade or redirect the limit.

### T3. Bound compute endpoints (F7)

File: `app/main.py`; tests in `tests/test_security.py`.

Requirements:
- `CostScenario.crossings`: `Field(default=None, max_length=20)`, matching `Scenario`.
- Ensure `/v1/costs/*` and `/v1/analyst/*` have a per-client rate limit. Reuse the existing rate-limiting mechanism (added in `be18f81`) if present; do not add a new dependency without need.

Acceptance tests:
- 21 crossings → HTTP 422.
- Exceeding the rate limit → HTTP 429.

### T4. Report blocked trips and truncation honestly (F3, F4, F5)

Files: `app/costs.py`, `app/network.py`, related tests.

Requirements:
- When a route is severed (`severed_no_detour`), return an explicit unserved-demand indicator, such as `blocked_journeys_per_day` or `unserved_demand: "unknown"`. Never report it as zero loss.
- In any summary or text output, state that C1 = 0 under a severed route means no detours were taken, not that there was no loss.
- When the detour search stops at 40 pairs (`app/network.py:198`), add a `data_gaps` entry, e.g. `"detour_search_truncated_at_40_pairs"`.
- Add a short note to the C1 output and documentation: the value is the worst detour applied to all supplied traffic, not the baseline §4.2 origin–destination sum.
- Do not change the C1 formula in this task. Keep C1 and C3 separate.

Acceptance tests:
- `burgas_south`, X024 + X055, 24 h, 2,500 journeys/day, occupancy 1.5, draws=0 → response contains the blocked-demand indicator and is not summarised as zero loss.
- X024 alone → C1 ≈ 1,894 person-hours (existing behaviour unchanged).
- A constructed case that reaches 40 pairs → the truncation `data_gaps` entry is present.

### T5. Move the LLM key out of the URL (F8)

File: `app/agent/analyst.py`.

Requirements:
- Send the key in the `x-goog-api-key` header instead of the query string. Confirm the endpoint in use accepts this header.
- Ensure the key is not logged in errors or exceptions.
- Keep the LLM off by default.

Acceptance test:
- A mocked HTTP call shows the key in the header and absent from the URL.

### T6. Rename and document the isolation valuation (F2)

Files: `app/costs.py`, `app/static/app.js`, documentation.

Requirements:
- Rename `isolation_gdp_eur` to a truthful name, e.g. `isolation_cost_eur_assumed`. If an API consumer may depend on the old key, return both for one release and mark the old key as deprecated.
- In documentation, state the boundary between isolation cost and emergency logistics cost, to prevent double counting. If the boundary is not known, say so.

### T7. Align claims with the baseline (F10)

Files: `app/galileo.py`, and README or documentation that repeats the claims.

Requirements:
- In `/v1/eu/space-resilience`, list Galileo HAS/OSNMA and CER Directive alignment as **future design targets**, not current layers.
- Remove "A* economics" wording. A* is a routing algorithm, not an economic method.
- Keep the mock CAP (`status=Test`) unchanged.

### T8. Add the missing validation (F11)

Files: `tests/`, `scripts/backtest.py`. Add `networkx` only as a test/dev dependency.

Requirements:
- Acceptance test 1: recompute shortest paths and detours for a sample of closures on `burgas_south` with `networkx` and compare them with `app.network`.
- Closed-edge precision/recall for the EMSR backtest if ground-truth closures are available in the repository. If they are not, report this as a data gap; do not invent ground truth.
- Extend sensitivity to more than one assumption (at least traffic, occupancy and isolation cost), one assumption at a time with the others fixed.

### T9. Hosting and data-handling documentation (F9)

Documentation only; no code change unless trivial.

Requirements:
- Add a section listing what is verified (Frankfurt region in `render.yaml`) and what is not verified (provider jurisdiction, subprocessors, backups, transfers, durability of free Postgres).
- Document which records may contain personal data (operator reports, raw payloads), and what `RAW_RETENTION_DAYS` does and does not cover.
- Make no compliance or sovereignty claims.

---

## 3. Do not change

- The `HazardFootprint` interface (`app/hazard_adapters/base.py`).
- Service tiers and thresholds (`app/assumptions.py`).
- Agent validator behaviour (`app/agent/validator.py`), except text required by T1/T4.
- The separate reporting of C1 and C3.
- Gabrovo NACH work (`docs/gabrovo-nach-repair.md` and related code).
- Deterministic default behaviour with the LLM off.

---

## 4. Do not implement yet (research only)

### Restoration sequencing (subset dynamic programming)

The reviewer's prototype found an optimal single-crew repair order for a defined model. It is **not ready** because:
- its objective treated blocked routes as zero cost (F4);
- it assumed one crew, fixed durations and time-independent costs;
- it does not model a temporary bypass or the A/B ledger's cost categories;
- evidence comes from four nested closure sets in one region.

Measured on one development machine (Monte Carlo off), exact DP: 6 closures 0.8 s; 8 3.6 s; 10 17.7 s; 12 75.8 s; 14 301.6 s. These are not latency guarantees.

Reconsider only after T1 and T4 are complete, the objective includes unserved demand, and tests cover other regions and closure sets.

### Other deferred work

- Per-operator identities and tamper-evident audit records (design work first).
- Origin–destination C1 (needs defensible demand data).
- GHSL/WorldPop population, earthquake adapter.

---

## 5. Reviewer check after implementation

The reviewer will verify:
- each task's acceptance tests exist, fail on the old code and pass on the new;
- API and UI show the same verdict for the same inputs;
- no unknown is turned into zero;
- BG and EN text are equivalent;
- the full test suite passes with no reduction from 40 passed / 8 skipped;
- each change is traceable to a finding (F1–F12) and a baseline section.
