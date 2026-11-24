# Independent Assessment: Execution vs. Technical Proposal

Assessor role: independent code and concept reviewer. Date: 20 Nov 2026. Commit assessed: `be18f81`.

> Later changes (21 Nov 2026): the restoration sequencing prototype (section 5), `/v1/costs/sequence`, `/v1/costs/proof` and `/v1/eu/space-resilience` were removed; the Road A/B Option 3 bypass now runs until Road B is repaired, which moves the isolation switching value from about 8.6 to 9.6 EUR/person/day. Figures below are as assessed at `be18f81`.

### Later follow-up: population coverage (23 Nov 2026)

The original §4.2 sums settlement populations for C2/C3 and §4.1 describes C5
as displacement. The current model retains the known-population sums but now
identifies excluded affected settlements, labels incomplete results and C2's
speed sensitivity, and warns in the briefing and UI. C5 remains the legacy API
name for a buffered settlement-point exposure proxy, not verified displacement.
This improves the proposal's transparency; it does not supply missing census
data, establish real evacuation, or validate the resulting economic losses.
OD weighting also reports omitted population and the 50-node cap; its cache now
checks network identity and retains the exact beta parameter instead of treating
distinct inputs as equivalent. When no baseline OD paths exist, positive traffic
in a closure scenario no longer produces a false zero detour or missed-trip
estimate.
The scenario API now exposes the existing seeded Monte Carlo draw count and seed
instead of silently ignoring those request fields; zero draws retains base
estimates and disables sensitivity ranges.
The next consistency pass moves settlement explanations into the C2/C3 routing
calculation, so facility closures and alternative life-critical facilities no
longer produce contradictory narratives. Replay content changes invalidate
dependent caches; cached outputs are isolated from caller mutation and analyst
cache entries account for the selected provider configuration.
The scenario map excludes closed facilities and preserves zero-minute local
access. Its 4x4 reference route is not extrapolated to unsupported polygon or
facility-closure cases; those now have an explicit limitation.
See `app/costs.py`, `tests/test_multihazard_costs.py` and
[`cost-model.md`](cost-model.md).

The [startup execution plan](startup-execution-plan.md) sets a proposed 24-month
commercial and validation path. It is not part of the unchanged historical
proposal and makes no claim of achieved product-market fit or valuation.
The three additional planning documents supplied on 23 November reinforce the
flood/road-recovery focus, cost-of-delay comparison, separate emergency-access
criterion and distinction between satellite exposure and confirmed closure.
They are design inputs, not validation of modelled loss estimates, and do not
replace the scored historical baseline.

### Later follow-up: separate access criterion (23 Nov 2026)

Finding 3.3 showed the Road A/B verdict flips on one assumed isolation value.
The comparison now also returns `comparison.decision_criteria`, which ranks
options on non-isolation euros and isolated person-days separately, lists the
Pareto-efficient options and states the break-even isolation value for each
trade-off (Tsarevo default: bypass costs +190,383 EUR versus A first and avoids
19,880 isolated person-days; monetary break-even at 9.58 EUR/person-day). This
implements the supplied documents' request to keep emergency access as a
non-monetary criterion. The monetised `comprehensive_indirect_eur` objective is
unchanged for compatibility; neither value is a validated welfare estimate.

Follow-through preserved that separation when the isolation price is unknown:
the non-isolation subtotal is computed from its own components rather than
subtracting from an unavailable comprehensive total. Unknown duration/population
now produces an unknown any-isolation warning, not false reassurance. The warning
intentionally remains true for every default option with isolation; no arbitrary
restoration deadline was invented. The existing CSV now retains decision criteria,
assumptions, provenance and actual selected repair durations instead of fixed
9/6/1-day settlement labels. Monetary break-even language does not override
emergency-access requirements.

The cumulative cost-of-delay curve now follows the same one-crew schedule as the
totals: bypass detours start only after the bypass opens, and the bypass option
runs until permanent Road B repair completes (default day 10, not day 9). Totals
and rankings are unchanged; previously the chart front-loaded one bypass day into
the isolation period. Each option reports `permanent_repairs_complete_day`, and the
CSV exports the schedule and daily cumulative values.

Dynamic corridor comparisons (`region` + `crossing_a` + `crossing_b`) previously
said Option 3 was omitted but still returned a modelled bypass: for Burgas South
`X005`/`X045`, 1 isolation day, EUR 155,892 and a zero-cost bypass delay. No
interim track is evaluated there, so Option 3 is now marked unavailable with
null values and an empty timeline. Options 1–2, rankings and criteria are
unchanged, and the Tsarevo fixture bypass is unaffected.

### Later follow-up: bilingual comparison evidence (24 Nov 2026)

The comparison now supplies aligned Bulgarian data-gap and bypass-access caveat
lists alongside the canonical English fields. The Bulgarian UI uses these lists
and Bulgarian digit grouping; numerical results and the CSV's canonical English
data gaps remain unchanged. Non-lowest verdicts no longer put the selected
option's isolation days next to the lowest-cost comparator, where they could be
misread as that comparator's duration. S1 history also translates its explicit
unknown geometry, timing and vehicle-restriction labels without changing sources.

This supports the baseline's evidence and explanation principles, not a new
economic method or additional historical evidence. Release verification caught
an outdated renderer assertion requiring English "unknown" in the Bulgarian
history. It now checks each translated field and retains source-link checks;
comparison checks execute the application's actual list-localization helper.
The scenario model-details drawer still contains English briefing and data-gap
text; this batch does not claim complete Bulgarian localization.

### Later follow-up: Bulgarian briefing and numeric guardrail (24 Nov 2026)

The deterministic briefing now carries a Bulgarian narrative and Bulgarian
priority actions next to the validated English text, and every scenario data
gap from the cost model and the fire/flood adapters has a Bulgarian template
(`app/i18n_bg.py`). The Bulgarian text is dropped (falling back to English) if
its numbers differ from the English narrative's numbers. The LLM paths remain
English-only. Settlement names stay in Latin script because the bundled OSM
extracts contain no Bulgarian names and reverse transliteration is ambiguous.

While testing this, the numeric guardrail was found to skip any number placed
directly before a sentence-ending period ("isolated: 987654."), so an
ungrounded figure in that position would have passed validation. The number
pattern now extracts it, with a regression test. A later pass closed the
remaining gap: numeric ranges ("5-7 days", "1,200–1,500") and compound
adjectives ("30-minute", "30-минутен") are now checked, and thousands groups no
longer split into spurious tokens. The same tokenizer builds the allowed set
from tool outputs, so quoted ranges stay grounded.

A follow-up scan of the Bulgarian rendering found further English labels:
service tiers, result labels, parameter units and owners, traffic-source codes,
hour/minute units, interim-route labels, feed statuses and incident/evidence
captions. These now render in Bulgarian from stable API codes; API payloads and
CSV exports remain canonical English. Settlement names, OSM road-class keys and
the licence attribution stay as published.

The live operations panels are now localized as well. Each recommended action
carries a Bulgarian `text_bg` alongside its unchanged English `text`.
Evidence kinds, fusion rules F1–F5, confidence levels, priorities and
audit-log actors render in Bulgarian. A drift test checks that the rule codes in
`fusion.py`, the labels in `i18n_bg.py`, the adapters' evidence kinds and the
frontend map stay in sync.

The A/B repair comparison now carries a ranking stress test (startup plan §4.D,
"show conditions that reverse the ranking"). Each of up to ten assumptions is
moved alone to the edges of its team uncertainty band (the same bands as the
Monte Carlo), clamped to the input bounds, and the comparison is re-run. Every
endpoint is reported as holding, tying or reversing, with the new leader and
its margin. Endpoints are not probabilities and the bands are not calibrated.
Bypass inputs are only stressed when a bypass is evaluated. The result appears
under the decision criteria in both languages and is exported as CSV Table 4b.

### Later follow-up: reproducible review package (24 Nov 2026)

Startup plan §4.E now has a first version. The comparison card exports a
review package: the full request with defaults filled in, the full response, a
decision summary and a SHA-256 checksum of the output. Only the two run
timestamps are excluded from the checksum. `scripts/rerun_review.py` reruns the
package offline, without caches, and reports one of four verdicts:

- `match`
- `mismatch`, listing the differing field paths and whether the decision changed
- `tampered`
- `not_reproducible_offline`, for live-incident scenarios

Repeated runs of the comparison and of the stored scenarios were byte-identical
apart from the timestamps. The checksum detects edits but is not a signature.
Reviewer sign-off and source snapshots for live incidents remain open.

### Later follow-up: reviewer checklist and provenance labels (24 Nov 2026)

Scenario reports (S1, S2 and single crossings) now export review packages too.
Each package adds a bilingual checklist derived from the stored output: rerun
and confirm `match`, check inputs, unverified and user-supplied assumptions,
data gaps, and either the ranking stress test and caveats (compare) or the
Monte Carlo draws and seed (scenario). The checklist has its own checksum, so
removing an inconvenient item makes the package `tampered`. Reviewer sign-off
fields are included but not authenticated.

Building the checklist exposed a provenance error. The comparison labelled all
eight economic rates as `user_supplied` even when the user changed none of
them, and every scenario labelled the seasonal multiplier the same way. The API
fills defaults before the engine runs, so these labels hid unverified team
assumptions. A value is now user-supplied only when it differs from the
documented default. This strengthens proposal §4.7 (assumption registry); the
numbers are unchanged. Signed packages and live-incident source snapshots
remain open.

### Later follow-up: switching values (24 Nov 2026)

The band-edge stress test said whether the ranking survives the team bands,
not how far an assumption must move to change it. Each stressed assumption now
also reports its switching value (EU cost-benefit appraisal practice): the
value at which another option becomes cheapest, searched over the full valid
input range. The smallest is named as the critical switch in the comparison
statement, the UI, CSV Table 4b and the reviewer checklist. Two checks confirm
the search: for the default it reproduces the analytic isolation break-even
(9.58 EUR, −68 %), and for a priced bypass the setup switch equals base plus
margin exactly. With isolation at 10 EUR the critical switch is Road A traffic
+2 %, which shows how fragile that ranking is. The checklist also missed tying
parameters because it filtered on `"ties"` while the engine emits `"tie"`;
this is fixed. The 10 EUR case is a sensitivity input, not an estimate.

### Later follow-up: joint stress test and regret (24 Nov 2026)

One-at-a-time tests miss combinations. The existing comparison Monte Carlo
looked like a joint test, but it rescales stored results with shared factors:
one factor multiplies both value of time and the isolation rate, and one scales
every repair duration. Their ratio, which drives the 9.58 EUR switch, therefore
never varies, and at isolation 10 EUR it reports a near 50/50 split. A new joint
stress test draws every stressed assumption independently inside its band and
re-runs the full comparison for each draw (up to 200 draws, seed 42, about
0.15 s). At 10 EUR the bypass is cheapest in 64 % of draws, not about 50 %, and
choosing it has the lower 90th-percentile regret (51,110 against 93,841 EUR for
A first). Regret (cost above the best option in the same draw) is the decision
measure: it asks how much a choice could cost if the assumptions are wrong,
which a share of wins does not. Where the central-value leader and the
lowest-regret option differ, the statement, UI, CSV Table 4c and reviewer
checklist say so and quote both figures. Shares still describe the team bands,
not probabilities, and draws are independent; correlated assumptions remain
open.

### Later follow-up: live-incident source snapshots (24 Nov 2026)

Review packages for scenarios that follow a live incident used to be marked
"not reproducible offline", because the rerun would read whatever the feed
said later. That left out the case an auditor most needs: a cost estimate made
during an event. The package now pins the incident record when it is built
(status, rule, evidence, situation version, closed crossings) in a
`source_snapshot` with its own SHA-256. The scenario is computed from that one
record, and the verifier reruns against it, so a package still verifies after
the incident has closed; editing or removing the snapshot gives `tampered`.
A checklist item tells the reviewer to confirm the record against the road
authority's own log: the rerun shows the model reproduces given the record, not
that the record was true. The snapshot holds the incident record the
situation view already shows; operator notes are free text, so the docs ask
for a personal-data check before a package leaves the organisation (EU data
handling, §4). Signed packages remain open.

### Later follow-up: operator report in live-incident scenarios (24 Nov 2026)

The Bulgarian technical proposal's cost clock is `PH = V/24·k·Δt·h`, with V,
k and h entered by the operator. The situation view used those figures, but a
cost scenario or analyst briefing for the same live incident ignored them and
reported "duration unknown, traffic needed". One incident therefore showed a
running cost on one screen and no cost on another. Both now read the same
operator report: `expected_hours` fills a missing duration, `vehicles_per_day`
becomes the incident crossing's traffic and `occupancy` the vehicle
occupancy, only where the request leaves them unset. Every value used is
listed in `operator_inputs` with an English and Bulgarian note, pinned review
packages carry the values they were built with, and a checklist item asks the
reviewer to confirm them with the operator. The two figures still differ by
method (one detour time versus the OD matrix); this aligns the inputs, it does
not validate the operator's traffic estimate.

### Later follow-up: linked assumptions in the joint stress test (24 Nov 2026)

§3.5 asked to examine the joint seasonal assumptions for traffic and population.
The joint stress test drew every assumption independently. It now also reports
a linked run in which three groups share one band position: valuation rates,
seasonal traffic and population, and works durations. Both runs use the same
random numbers, so any difference comes from the linking. On the Tsarevo case
no tested point changed the conclusion; linking made the leader more stable
(bypass lowest in 82 % of linked draws versus 64 % independent at isolation
10 EUR) because seasonal traffic and population pull in opposite directions.
Independence was therefore the more cautious reading here, which supports the
existing statements. Full linkage and independence are two extremes; the actual
dependence is not estimated from data.

### Later follow-up: threshold crossings for every service tier (24 Nov 2026)

§4.3 defines access loss by service-tier thresholds (30/45/60 minutes). Only
life-critical crossings had settlement-level rows, inside a ten-row list ranked
by population, so essential and community crossings and small changes could not
be traced to a settlement. Each modelled tier now lists every crossing with
before/after minutes and the new nearest facility, smallest change first; the
scenario report and C2 explanation show it in English and Bulgarian, and the
review checklist names the smallest crossing. This explains the existing totals;
the thresholds themselves remain uncalibrated team assumptions.

### Later follow-up: OD model coverage and omitted settlements (24 Nov 2026)

§4.2 values C1 from place-to-place OD flows. The implementation caps the OD
graph at the 50 most populous places and only said so as a count in the data
gaps. On EMSR738 and Gabrovo, 62 and 257 populated places fall outside the cap,
and 46 of 151 and 103 of 376 single-crossing closures cut off or delay at least
one of them, so C1 omitted their trips silently. The
response now carries `od.coverage` (modelled share of places and population,
place pairs with a baseline path) and names each omitted settlement the closure
affects; the scenario report, C1 explanation, data gaps and review checklist
show it in English and Bulgarian. C1 values are unchanged; this discloses the
scope of the existing estimate rather than extending it.

### Later follow-up: observed, derived and assumed closures (24 Nov 2026)

The "satellite flags, human confirms" principle (Proposal v2) requires the cost to
say whether a closure was observed or assumed. The implementation costed
analyst crossing lists and suspected live incidents with the source "Road agency
(DATEX II) / Operator confirmation" and confidence `reported`, so a what-if
looked like a reported closure. Each scenario now carries `closure_evidence`,
which classes every closed crossing as observed, derived or assumed from the
fusion evidence, the mapped hazard extent (inside versus buffer only) or the
analyst's selection. On EMSR738, 2 of 3 closed crossings are closed only by the
500 m buffer. Assumed closures raise a data gap and a review-checklist item; the
scenario report shows the split in English and Bulgarian. Cost values are
unchanged.

### Later follow-up: share of the estimate resting on assumed closures (24 Nov 2026)

Labelling closures does not tell a buyer how much of the number the
assumptions carry. Scenarios with assumed closures are now rerun on the
evidence alone (the mapped extent with no buffer, or nothing closed for an
early-warning-only incident). Each base value is reported next to its
evidence-only value and the share that rests on the assumed closures. On
EMSR738, the 500 m buffer carries 49.5% of C3 isolation (552 → 279 residents),
68.2% of C2 life-critical access loss (400 → 127) and all 3 closed facilities.
No share is given when fewer closures raise a value, as can happen to C1. The
brief, review checklist and scenario report state this in English and
Bulgarian. This goes beyond the baseline proposal, which reported a single
estimate; base values are unchanged.

### Later follow-up: review packages survive browser saving; deployment seal (24 Nov 2026)

A real Node `JSON.stringify` round-trip, which is how the UI saves a review
package, showed that every compare package downloaded from the UI verified as
`tampered`, because whole-valued floats lose their `.0`. The indented EMSR738
scenario package (5.3 MB) was rejected outright by the 4 MB limit. Digests now
hash whole-valued numbers as integers (`canonical_version` 2; older packages
are checked as before) and the limit is 16 MB; both browser-saved packages now
`match`. Deployments with `REVIEW_SEAL_KEY` also seal each package with
HMAC-SHA256, using only the standard library and no outside service. A
verifier with the key detects an edited request as `tampered`, and
`--require-seal` refuses unsealed packages. The seal proves which deployment
key built a package, not which person reviewed it.

### Later follow-up: operator reports confirm or reopen closures (24 Nov 2026)

The proposal's "satellite flags, human confirms" step had no way for the human
to answer. An analyst can now record, per crossing, what the road operator
reports: closed or open, with the report's source, owner and observation time
(ISO 8601 with a time zone, stored in UTC). A confirmed closure becomes
observed; a reopened crossing leaves the closure set and the map, and traffic
uses it again. The evidence-only rerun keeps the reports, so on EMSR738 with
X059 confirmed and X061 reopened the assumption data gap disappears. Analyst
lists that are only partly confirmed are rerun with just the unconfirmed
crossings open. The reports enter the cache key, the run ID and review packages;
the brief names them by crossing ID in English and Bulgarian, and the review
checklist lists owner and source and asks for the time of undated reports. A
report remains a statement, not an independent observation. Reports are not
yet accepted on uploaded footprints.

### Correction: road-class default traffic understated C1 (24 Nov 2026)

The proposal allows a labelled "road class default" when no count exists. The
implementation passed that default as scenario-wide journeys, spread over every
place pair, so only a small share crossed the closed road. Earlier road-class
C1 and missed-trip figures were therefore understated, by about 10× for X027
(C1 142 → 1,438 person-hours in 24 h) and about 55× for missed trips at X045
(11 → 600 a day). The default now anchors at each closed crossing, like a
supplied count. On EMSR738 the closed crossings X059 and X060 lie on no modelled
place-to-place trip, so they are left out and named. The C1 result is partial
(0 person-hours, 600 assumed missed trips a day at X061) and not valued in
EUR. The values are still assumptions, not counts. The generated
[`backtest.md`](backtest.md) had not been regenerated since the 22 November
switch to fixed baseline assignment and still showed the earlier, higher
S1 OD figures (4,927 instead of 471 person-hours for 48 h); it is now current.

## 0. Baseline and lineage

| Version | Date | Location | Role in this assessment |
|---|---|---|---|
| Proposal v2 (EN) | 5 Nov 2026 | `colibri-main/resilience/PROPOSAL.md` (local) | Origin of pitch, F1–F4 fusion, "satellite flags, human confirms" |
| Техническо предложение (BG) | 6 Nov 2026 | `Resilience Watch – техническо предложение.docx` (local) | Origin of GFM-first detection, `PH = V/24·k·Δt·h`, EU hosting (Frankfurt), GHSL |
| **Technical Proposal (baseline)** | **14 Nov 2026** | [`technical-proposal-baseline.md`](technical-proposal-baseline.md) | **Scored baseline.** The code cites its sections (e.g. `app/costs.py:1`, `app/assumptions.py:22`) |

The baseline was not in the repository before this assessment, so the "Technical Proposal Section x.y" references in the code could not be checked by readers. It is now committed unchanged.

Method: read every module against the proposal, ran the test suite (`40 passed, 8 skipped`), and ran independent probes against the bundled `burgas_south` graph. Appendix B records the probe inputs and reproducibility limitations.

---

## 1. Score (withdrawn)

**The 80/100 figure previously given here is withdrawn and should not be quoted.** The weights did not change the result (the weighted total, 79.75, is close to the unweighted mean), and several area scores were inflated: WP2 scored 80 while the headline C1 overstated X027 detour delay about 2.4× (7,100 vs 2,995 person-hours/day under the OD method); WP5 scored 90 with no live LLM call ever run; WP6 scored 70 while S1 still ignored the interim route through Tsarevo; WP7 scored 80 for a mock. The table below is kept as a list of gaps per area, without scores.

| Area (proposal section) | Gaps and evidence |
|---|---|
| WP1 Hazard adapters (§5) | `HazardFootprint` matches §5.1 field for field; flood + fire (EMSR738) end-to-end; `no_overlap` and `unknown` honoured. Earthquake (stretch) only exists as a type and a buffer constant. |
| WP2 Cost engine C1–C6 + Monte Carlo (§4.1, §4.2, §4.5) | All components and seeded P10/P50/P90. C1 uses one worst-case detour for all traffic, not the OD-class sum (§4.2). C1 and C3 are reported separately, unlike the proposed headline; see 3.1. |
| WP3 Service tiers (§4.3) | 397 tiered OSM services, thresholds and weights in one registry, labelled non-empirical. |
| WP4 Demand layer (§4.4) | Seasonal slider and road-class fallback done. NSI 2021 coverage is partial; README still says the Burgas census cross-check is pending. GHSL/WorldPop was an unverified upgrade candidate, not a core baseline requirement. |
| WP5 AI analyst (§6) | Tool contract and validator go beyond §6.4 (word-numbers, dates, places, injection). Deterministic by default. Optional LLM is Gemini (non-EU processor, key in URL query). |
| WP6 Backtest and validation (§9) | Three-bound S1, sourced 48 h / 528 h durations, EMSR738 reconciliation: strong. Missing: closed-edge precision/recall (Appendix A task 6), independent `networkx` recomputation (acceptance test 1), multi-assumption tornado (only traffic is varied). |
| WP7 Galileo (§7) | Mock CAP 1.2, `status=Test`, OSNMA marked unverified. The new `/v1/eu/space-resilience` text leans toward the claims §7 warns against. |
| Cross-cutting principles (§6.1, Appendix A rules 1–7) | Labels, assumption registry and attribution provide useful transparency. Hard-coded economics and unconditional recommendations weaken it; unserved trips are not fully represented (3.1–3.3). |

Acceptance tests (§9.3): 1 is partial (no independent `networkx` check); existing tests exercise 2–5. This is not a full independent validation of all their possible inputs.

---

## 2. Change log against the baseline

This is a feature-level snapshot at the assessed commit, not an exhaustive history of every commit. Subsequent changes need their own baseline reference, rationale and evidence.

Legend: ✅ delivered as proposed · ➕ beyond proposal · ⚠️ deviation · ❌ not delivered

| # | Proposal item | Status | What changed | Evidence |
|---|---|---|---|---|
| 1 | Stdlib Python server (§6.5, App. A) | ⚠️ | Replaced by FastAPI + SQLAlchemy + Postgres. Reasonable; makes the "minimal dependencies" rule moot. | `requirements.txt`, `docs/architecture.md` |
| 2 | `HazardFootprint` interface (§5.1) | ✅ | Identical fields, plus `data_gaps`, `displaced_places`. | `app/hazard_adapters/base.py:42` |
| 3 | Flood adapter refactor (§5.3) | ✅ | Closures + GeoJSON polygons, 300 m buffer (M3). | `app/hazard_adapters/flood.py` |
| 4 | Fire adapter, EMSR738/740 choice (§5.4, D4) | ✅ | EMSR738 chosen; duration derived from CEMS acquisitions (24/72/192 h), not a placeholder. Network extended (`emsr738_yambol_burgas.json`). | `docs/backtest.md` §3 |
| 5 | Earthquake adapter (§5.5, stretch) | ❌ | Only `HazardKind` literal and `EARTHQUAKE_BUFFER_M`. Acceptable as stretch. | `app/assumptions.py:54` |
| 6 | C1–C6 + MC (§4) | ✅ / ⚠️ | Delivered; C1 aggregation is simplified, and C1 and C3 are reported separately rather than added as the baseline headline proposed (3.1). | `app/costs.py:342` |
| 7 | Service tiers (§4.3) | ✅ | | `app/assumptions.py:11` |
| 8 | Gridded population GHSL/WorldPop (§4.4, BG draft) | ❌ | Upgrade candidate not started; partial NSI 2021 fill. The 14 Nov baseline describes gridded population as optional and unverified. | `README.md` honesty rules |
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
| 20 | A* routing | ➕ ⚠️ | Not in proposal. One measured detour matched Dijkstra and was slower; broader comparisons remain to be done (3.4). | `app/network.py:96` |
| 21 | BG/EN UI, Operator Mode, security headers, rate limits | ➕ | Good engineering hygiene beyond scope. | `app/main.py:77` |

---

## 3. Findings: algorithms and economics

### 3.1 C1 is a worst-detour proxy, not the §4.2 formula

The proposal defines `C1 = Σ_k trips_k × occupancy × days × ΔT_k`. The code uses one value: the **worst** detour across closed edges, applied to **all** daily traffic (`app/costs.py:342`). In S1 that is 2,500 veh/day × 113.6 min (106 km) for every vehicle. Two problems:

- The aggregate cannot distinguish unaffected local trips from trips that use a closed crossing.
- Long detours can suppress trips, but the model has no observed demand response. The assumption that every vehicle takes the detour may overstate travel-time losses.

**Refinement:** compute ΔT for defensible origin–destination classes and explicitly model or flag unserved demand. A maximum detour applied to all traffic is not a proven upper bound across multiple closures, truncated searches, and severed routes. Do not apply a "rule of a half" without a justified demand-response model and valuation.

The original §4.1 proposed a headline adding C1 and C3 person-hours. The current implementation deliberately reports active travel time and wall-clock isolation separately; this is a material deviation and avoids presenting the two different exposures as one undifferentiated loss.

**Counterexample to treating the proposed sequencing objective as total cost:** on `burgas_south`, 24 hours, 2,500 journeys/day, occupancy 1.5 and no Monte Carlo, X024 alone gives C1 = 1,894 person-hours and C3 = 0 people. Closing X024 and X055 together gives C1 = 0, `severed_no_detour`, and C3 = 0. C1 is zero because no alternate route is available, not because the blocked trips have no loss; C3 only measures isolation from the life-critical tier. The reported sequencing prototype assigns the combined state zero cost and therefore cannot be treated as a complete welfare-loss model.

### 3.2 The Road A/B ledger is frozen, not modelled

`compare_repair_options` uses literals: `_ROAD_A_DETOUR_MIN = 113.6`, `_ROAD_A_DETOUR_KM = 106.3`, `_BASE_ISOLATED_POP_B = 2485`, five settlement travel times (`app/costs.py:524-537`). The 113.6 min matches a graph run for `X027`, but these snapshots do not update when the network or closure set changes; the endpoint exposes a Tsarevo-specific comparison rather than a general regional model. This breaks baseline §6.1 ("all numbers from deterministic tools") in spirit.

### 3.3 The headline verdict depends on one unverified number

Probe of `compare_repair_options` with all other defaults fixed:

| Assumption | Switching value | Below | Above |
|---|---|---|---|
| Isolation cost (€/person/day, team assumption, default 30) | **€8.6** | "Repair A first" wins | "Bypass B, then A" wins |
| Daily traffic on Road A (default 2,500) | **5,800 veh/day** | "Bypass B, then A" wins | "Repair A first" wins |

The thresholds are approximate scan results with all other defaults fixed, not universal break-even values.

The API and UI also hard-code the bypass as "Recommended" (`app/costs.py:791`, `app/static/app.js:172-175`). With isolation valued at €0/person/day and the other defaults unchanged, the comprehensive ledger gives `first_a` €681,953 and `bypass_b_then_a` €852,142, yet the bypass remains labelled recommended. **Refinement:** use one explicitly identified objective to derive any conditional recommendation in both API and UI; handle ties and unknown inputs without inventing a winner, and show the assumptions and relevant switching values.

### 3.4 A* is slower here, not faster

In one `burgas_south` measurement for the `X027` detour, A* took 4.2 ms and explored 2,160 nodes (two directions, 1,854-node graph), vs 1.1 ms for single-source Dijkstra. Both produced the same result for this case; the timing does not establish a general performance or correctness guarantee. **Refinement:** benchmark alternatives on representative graphs and do not present "A*" as an economic feature.

### 3.5 Other economics points

- `isolation_gdp_eur` (`app/costs.py:565`) is a flat €/person/day assumption, not GDP. Rename, or derive from NSI regional GDP per capita with source.
- Isolation € and emergency logistics € may double count if the isolation rate already includes relief costs. State the boundary.
- Source parameters by country and appraisal purpose; verify the applicability of transport, carbon and value-of-time guidance before adopting a figure. Today these are generic constants.
- Examine the joint seasonal assumptions for traffic and population and their effect on sensitivity results; independence alone does not establish the size or direction of the error.
- Detour search silently stops after 40 edge pairs (`app/network.py:198`). Add a `data_gaps` entry when this happens.

---

## 4. Findings: secure, fast, EU-based data handling

| # | Finding | Risk | Recommendation |
|---|---|---|---|
| S1 | Global auth-failure lockout (`_AUTH_GLOBAL_MAX_FAILS = 25`, `app/main.py:74`) | Sufficient failures across sources can lock **all** operators out for 60 s, including unaffected operators | Replace the global lockout with carefully scoped abuse controls; test valid access after unrelated failures and trust forwarded client addresses only from configured proxies |
| S2 | One shared `OPERATOR_KEY` | No individual accountability for "confirmed closure" decisions | Per-operator identities (self-hosted Keycloak in the EU; EUDI Wallet later) |
| S3 | No tamper evidence on the event log | An authority cannot independently verify after the fact who confirmed what, and when | Design an attributable audit trail with independently protected or anchored tamper evidence; a hash chain alone can be rewritten and does not establish identity or compliance |
| S4 | `CostScenario.crossings` has no length limit (`app/main.py:309`); compute endpoints are unauthenticated and unrated | CPU exhaustion on a free instance | `max_length=20` as in `Scenario`; a simple per-IP token bucket on `/v1/costs/*` and `/v1/analyst/*` |
| S5 | Gemini key in URL; optional non-EU provider (`app/agent/analyst.py:184`) | URLs may expose keys in logs; provider processing location and transfers require verification when enabled | Header-based auth; document provider, processing and transfer terms. Keep the LLM off by default |
| S6 | Render Frankfurt + free Postgres that expires after 30 days | Residency, provider jurisdiction and data durability are distinct concerns; in-memory fallback is not durable | Verify the actual host, subprocessors, backups, processing locations and contractual terms before making sovereignty claims |
| S7 | Operator reports and raw payloads may contain personal data | Privacy obligations depend on the data and deployment | Apply data minimisation and document retention, processors and assessment needs; `RAW_RETENTION_DAYS` covers raw payloads, not necessarily every record |

The sequencing benchmarks below used Monte Carlo off on one development machine. They do not establish production latency, throughput, or capacity under concurrent requests.

---

## 5. Candidate: restoration sequencing

### 5.1 What it is

The proposal asks *"which crossing matters most to restore first"* (baseline §1, §6.2 `rank_crossings`, `compare`). Today the code has an impact ranking (`network.bridges`) and a hand-built two-road ledger; neither guarantees an optimal order for an arbitrary set of closures.

The idea is to treat restoration as a scheduling problem and use dynamic programming over subsets of closed crossings. This is exact only for the specified model: one crew, fixed repair durations, one completed repair at a time, and a known, time-independent cost for each remaining closure set. It does not establish that the model captures all real-world costs.

```
Let S  = set of crossings still closed
    c(S) = explicitly defined model cost per day while S is closed
    p_j  = repair days for crossing j                (operator input or assumption)

V(∅) = 0
V(S) = min over j in S of [ c(S) · p_j + V(S \ {j}) ]
```

`V(S)` is the minimum modelled cost until every crossing is reopened under those assumptions. The arg-min chain is optimal for that objective only. Any non-repairable background closures must remain present, and missing costs must not be substituted with zero.

### 5.2 Potential value and prerequisites

1. **It can certify a small, well-defined model.** It needs 2ⁿ − 1 graph evaluations rather than examining all n! orderings, but remains exponential.
2. **It can capture network interaction.** When two crossings on the same corridor are closed, repairing one may not restore access until the other is also repaired. A myopic marginal-benefit-per-day heuristic did poorly on some tested inputs.
3. **Its objective is not yet a complete economic model.** The prototype combined C1 with an assumed €30 per isolated person per day and treated absent values as zero. In particular, it omits the loss of unserved trips in the X024/X055 example in 3.1. It must not be presented as a validated total loss or a real-world optimal recommendation.
4. **It does not replace the Road A/B ledger as written.** The recurrence models completed repairs, not a temporary bypass, and omits the ledger's other cost categories. Those actions and valuations would need an explicitly specified model.

### 5.3 Evidence from the prototype (bundled `burgas_south` graph)

Setup: the top-n crossings from `network.bridges`, single-threaded, Monte Carlo off, 50 random repair-duration sets (1–30 days) per n. These are four nested crossing sets in one region, not 200 independently sampled hazard scenarios. The temporary prototype scripts were not committed; Appendix B records their inputs and method.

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
| Myopic marginal-benefit-per-day greedy | 49/50, max 42.9 % | 50/50, max 92.4 % | 50/50, max 94.8 % | 50/50, max 122 % |
| Beam search (width 8) + swaps | 40/50, max 17.6 % | 50/50, max 34.1 % | 50/50, max 63.5 % | 50/50, max 85.2 % |
| Rollout on impact ranking | 1/50, max 1.6 % | 1/50, max 1.3 % | 0/50 | 0/50 |
| **Impact ranking + insertion local search** | **0/50** | **0/50** | **0/50** | **0/50** |

**Observed heuristic cost (fresh cache, one duration set; no time budget):**

| n | Impact + local search | Evaluations |
|---|---|---|
| 10 | 4.0 s | 91 |
| 14 | 8.3 s | 183 |
| 20 | 13.3 s | 397 |
| 30 | 105.6 s | 4,997 |

Interpretation:
- These gaps are relative to the prototype's incomplete cost objective, not to measured real-world costs.
- Insertion search matched the model optimum for these 200 duration sets, but this does not establish its accuracy for other closures, regions, or objectives.
- Each heuristic timing is one run with a fresh cache, not a latency bound. The n = 30 run illustrates that local search itself can become expensive.

### 5.4 Scope and performance constraints

- Correct the objective and account for unserved or unknown demand before using the prototype to recommend an order. Its current output is research evidence only.
- Reject unsupported multi-crew requests; the recurrence and the tested local search both assume one sequential crew.
- Set explicit input, evaluation, time and concurrency budgets based on benchmarks on the intended host. The timings above do not prove a particular n will meet a response-time target.
- A bounded cache must include the graph and data version, background closures, and all cost assumptions. Changing durations can reuse state costs only while those costs remain time-independent.
- Do not prune supposedly independent crossing groups without proving cost separability and correct scheduling across groups.
- Evaluating a fixed order under different inputs does not show whether the preferred order changes. To assess that, compare or re-optimise alternatives under each coherent assumption scenario.
- Repeat experiments on different closure sets and at least one other region; retain reproducible scripts and report gaps against the exact model where feasible.

### 5.5 Proposed addition to the technical proposal

> **Potential future addition:** compare single-crew repair orders under an explicit, complete objective and stated assumptions. Label a fully enumerated answer "optimal for this model", and all bounded alternatives "heuristic"; do not claim a real-world optimum. This would be a separate feature until bypasses and the existing ledger's cost categories are explicitly supported.

Before adoption, compare the DP with brute-force enumeration on small graphs; test unknown and severed routes, overlapping closures, ties, invalid durations and resource budgets; and benchmark diverse closure sets and regions against the current ranking. Verify sensitivity by comparing alternatives under changed assumptions.

---

## 6. Prioritised refinement plan

| Priority | Item | Closes finding |
|---|---|---|
| 1 | Remove unconditional A/B recommendations; align API and UI with the stated objective and inputs | 3.3 |
| 2 | Fix the global auth lockout and bound compute endpoints without removing abuse protection | S1, S4 |
| 3 | Represent missing and unserved demand honestly; improve C1 using defensible OD data | 3.1 |
| 4 | Backtest closed-edge precision/recall, independent routes, and multi-assumption sensitivity | WP6 gaps |
| 5 | Document and verify hosting, subprocessors, retention and backups; move the LLM key out of the URL | S5–S7 |
| 6 | Investigate restoration sequencing only after its objective and input coverage are sound | 3.1, §5 |
| 7 | Design attributable, tamper-evident audit records and operator identities | S2, S3 |
| 8 | Align space and routing claims with the proposal; improve population data coverage | Change log 15, 20; WP4 |

## Appendix A. Test run

`python -m pytest tests -q` → 40 passed, 8 skipped (commit `be18f81`).

## Appendix B. Probes used

The exploratory scripts were stored in the assessment session and are not part of this repository. The following descriptions record their inputs, not a committed reproducibility package. All probes import `app.network` and `app.costs` and use only bundled data:

1. Routing: `net.detour_metrics(net.closed_edges(["X027"]))` vs `net.times([a], closed, reverse=False)` on `burgas_south`, timed with `time.perf_counter`.
2. Switching values: scan `costs.compare_repair_options(daily_isolation_eur_per_person=x)` for x in 0–40 step 0.1, and `journeys_a` in 100–10,000 step 100; record where the lowest `comprehensive_indirect_eur` option changes.
3. Sequencing: `c(S)` = `costs.evaluate(net, closed_edges=..., hours=24, journeys=2500, occupancy=1.5, draws=0)`, with C1 × €12.5/h + C3 people × €30/day; top crossings by `network.bridges` impact; DP as in §5.1 compared with brute-force permutations and the impact order.
4. Scaling and heuristics: exact DP timed for n = 6, 8, 10, 12, 14 with a fresh cache. Heuristics were compared with the optimum on 50 seeded duration sets per n (`random.Random(1000 + n)`, 1–30 days): myopic greedy, beam width 8, rollout on the impact order, and the impact order with insertion first-improvement descent. Heuristic timings were taken with a fresh cache for n = 10, 14, 20, 30. The prototype used `(value or 0)` for some missing costs, which is not suitable for production decisions.
