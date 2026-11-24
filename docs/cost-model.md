# Модел на непреките разходи (`app/costs.py`)

## Компоненти

| Код | Какво мери | Единица |
|---|---|---|
| **C1** | закъснение от обиколка | човекочасове |
| **C2** | загуба на достъп до услуги по нива | хора под праг |
| **C3** | изолация | хора × часове |
| **C4** | прекъсване на услуга | по обект |
| **C5** | разселване | хора |
| **C6** | парична оценка (по избор) | EUR, само от C1 |

### C1 — закъснение от обиколка (C1 OD method)

Когато мрежовото извлечение съдържа поне две населени места с население (`population > 0`), заглавната стойност **C1** се изчислява по гравитационен матричен модел произход–назначение (`app/od_demand.py`, §4.2 от базовата спецификация):

```
w_ij = pop_i × pop_j × exp(-β × t0_ij)        (i ≠ j, β = 0.05 /min, Assumed)
Базов поток f_ij без затваряния (изчислява се веднъж, не се пренормира при затваряне):
  - при crossing_traffic[c]: k_c = traffic[c] / Σ_{c ∈ path0(i,j)} w_ij; f_ij = avg_{c ∈ path0(i,j) ∩ dom}(k_c) × w_ij
  - при скаларен journeys: k = journeys / Σ_{all (i,j)} w_ij; f_ij = k × w_ij
C1   = Σ_{rerouted} (f_ij × occupancy × ΔT_ij / 60) × (hours / 24)
unserved_trips_per_day = Σ_{unserved} f_ij
```

- **Чувствителност по β (Assumed band):** докладва се диапазон при `β = 0.02 /min` и `β = 0.10 /min` (`od.beta_band`). Параметърът `β` е **допускане на екипа (`Assumed`)**, не е калибриран с емпирични преброявания.
- **Транзитен трафик (`through-traffic not modelled`):** матрицата обхваща само пътувания между населени места вътре в извлечението; външният транзитен трафик не е моделиран и се добавя в `data_gaps`.
- **Необслужени пътувания (`unserved_trips_per_day`):** никога не се монетизират или добавят тихо към C1. При смесено затваряне (`unserved_demand = "partial"`) те попълват `blocked_journeys_per_day`. Допълнителният `unserved_person_hours_equiv` (480 мин наказание) е отделен еквивалент.
- **Прокси за обратна съвместимост (`worst_detour_proxy (sensitivity)`):** старата оценка `пътувания × (часове / 24) × запълване × макс_обиколка_мин / 60` се запазва в `proxy_person_hours` като горна граница на чувствителност. Когато маршрутът е напълно прекъснат (`severed_no_detour`), `C1 = 0` означава, че не се извършват обходи — пътуванията са блокирани (`blocked_journeys_per_day`), а не без загуби. Търсенето на обходи спира след 40 уникални двойки възли и добавя `detour_search_truncated_at_40_pairs` в `data_gaps`.

Нужни са данни за трафик от оператора; при липса резултатът е „нужни са данни за трафик“ (`null`), а не измислена стойност. Има резервни стойности по клас път, означени като допускания. При `traffic_mode = road_class_default` стойността по клас път се закотвя на всеки затворен преход като `crossing_traffic` (поле `road_class_crossing_traffic`), а не се разпределя върху всички двойки места. Затворени преходи, през които не минава нито едно моделирано пътуване, се изключват и се посочват в `data_gaps`; тогава C1 е частичен (`partial_traffic`) и не се остойностява в EUR.

**Operator report on a live incident.** A scenario for a live incident `event_id`
(`/v1/costs/scenario`, `/v1/analyst/explain`, review packages) now reads the same
operator report as the situation cost clock (`POST /v1/reports`, action `traffic`).
Each value fills only what the request leaves unset; request values always win:

| Operator value | Used as | Condition |
|---|---|---|
| `expected_hours` | closure duration, source `operator report (expected_hours)` | request `hours` is unset |
| `vehicles_per_day` | `crossing_traffic` for the incident crossing | no `journeys` or `crossing_traffic`, `traffic_mode` = `user`, exactly one closed crossing |
| `occupancy` | vehicle occupancy | request `occupancy` is unset and the traffic is known |

The response lists every value applied in `operator_inputs.used`, with an
English and Bulgarian note. Before this change the same incident could show a
running cost on the situation view and "duration unknown, traffic needed" in
the cost scenario. The inputs now agree, but the two numbers still differ by
method: the clock multiplies by one detour time for the crossing, while C1 spreads
the traffic over the OD matrix (a single worst-detour estimate of the same kind
is kept in `proxy_person_hours`).
Values are bounds-checked again when they come from a pinned review-package
record (vehicles 0–200000, occupancy 1–5, hours 1–2160).

### Method sensitivity and fixed-demand baseline assignment (A1)

`components.C1_detour_delay.method_range_person_hours` exposes the minimum and
maximum across the base OD result, its beta variants and `proxy_person_hours`
(`worst_detour_proxy (sensitivity)`). This is a method-sensitivity envelope,
not a confidence interval or proof that either method is accurate. Missing
duration leaves the range unknown.

Baseline OD flows $f_{ij}$ are anchored **once** on the no-closure graph from
either per-crossing `crossing_traffic` (which takes precedence) or scalar
`journeys` over all network OD paths (`W_base`), never renormalized per closure
set. Closures only partition fixed flows into `unaffected`, `reroutable` (time
delay enters C1), and `severed` (missed trips, reported separately and never
valued into C1), counting multi-crossing paths at most once and reporting
per-crossing assignment residuals under `crossing_traffic`. Unsupplied crossing
traffic remains `unknown` and produces no EUR valuation. Missed trips remain
an unvalued loss; excluding them from C1 does not make them zero-cost.

**Road-class default traffic.** With `traffic_mode = road_class_default`, the
default for each closed crossing's road class is that crossing's own count
(`C1_detour_delay.road_class_crossing_traffic`) and anchors the baseline in the
same way as supplied `crossing_traffic`. Before 24 Nov 2026 the default was
passed as scenario-wide `journeys` and spread over every place pair, so only a
small share passed through the closed road, while the worst-detour proxy
treated the same number as traffic on that road. On `burgas_south`, 24 h, the
earlier road-class figures were understated:

| Closure (default veh/day) | Before: rerouted veh/day, C1 p-h | Now |
|---|---|---|
| X027 (1,200) | 118, 142 | 1,200, 1,438 |
| X005 (2,500) | 305, 31 | 2,500, 255 |
| X010 (600) | 2.8, 0 | 600, 51 |
| X045 (600) | 11 missed trips/day, C1 0 | 600 missed trips/day, C1 0 |

A closed crossing that no modelled place-to-place trip uses (through-traffic,
for example X059 and X060 on EMSR738) cannot anchor a flow. It is left out and
named in `data_gaps` (`od.road_class_off_od_crossings`), and C1 and missed trips
become `partial_traffic` with no EUR value. If every closed crossing is like
this, C1 is unknown. Without any closed crossing (an edge-only closure), the
default is still spread over all pairs and a data gap says the flow through the
closed road is likely understated. Road-class values remain assumptions
(`Assumed` label), not counts. Scalar `journeys` and supplied `crossing_traffic`
are unchanged.

For paths shared by supplied crossings, averaging scaling factors can make the
assigned count differ from each supplied count, even when differences cancel in
aggregate. The API and scenario details report supplied, assigned and residual
counts per crossing; a mismatch or a crossing with no baseline OD path is
flagged as a limitation. Values are rounded to 0.1 vehicles/day for display;
the mismatch flag uses unrounded values with numerical tolerance. Counts and
OD shares are inputs and model outputs, not proof of observed or calibrated
flows. These diagnostics do not adjust the estimated flows or their valuation.

The OD model weights only settlements with known positive population and caps
the graph at the 50 largest populated nodes. The scenario's `data_gaps` reports
missing population and nodes excluded by that cap. Traffic is allocated among
the remaining modelled paths, so omissions can change the allocation in either
direction; the resulting C1 is not necessarily a lower bound. If a closure is
present but no connected baseline OD paths exist, C1 and missed trips are
unknown unless the applicable supplied traffic is explicitly zero.

`od.coverage` states what the OD model covers: modelled and populated places,
modelled and known population and their share, places without population data,
and place pairs with a baseline path. It also lists each omitted settlement
(outside the 50-place cap) that the closure cuts off from, or delays to, its
nearest modelled place, with before/after minutes, isolated rows first, then
larger population. Only the nearest modelled place is checked, so the list is a
lower bound on omitted places whose trips change; their trips are never in C1.
When the list is non-empty, a data gap and a review-checklist item name these
settlements. On the EMSR738 extract the cap leaves out 62 of 112 populated
places (2.3% of known population, plus 26 places without population data), and
46 of 151 single-crossing closures affect at least one omitted settlement; for
example X042 cuts off Asparuhovo and Sarnevo, which C3 also counts as isolated.
The bundled Burgas South extract is fully covered.

### Closure evidence: observed, derived and assumed closures

Every scenario labels each closed crossing by the evidence behind it
(`closure_evidence`):

| Basis | How the closure is known | Class |
|---|---|---|
| `closure_record` | Closure record or operator confirmation in the live incident (fusion F1) | observed |
| `observed_hazard` | Flooding, road damage, a restriction or a report at the crossing (F2/F3); the closure is inferred | derived |
| `hazard_footprint`, inside | Road inside or touching the mapped hazard extent | derived |
| `hazard_footprint`, buffer only | Road closed only by the safety buffer around the extent | assumed |
| `early_warning` | Early warning or context only (F4) | assumed |
| `analyst_selected` | Crossing list chosen by the analyst (what-if or historical reconstruction) | assumed |
| `unspecified` | No provenance supplied | assumed |

Before this change, analyst crossing lists and live incidents were costed as
"Road agency (DATEX II) / Operator confirmation" with confidence `reported`
whatever the evidence. Analyst lists now carry confidence `assumed` and a
what-if source; live incidents name their rule and evidence sources. When any
closure outside an analyst list is assumed, a data gap and a review-checklist
item name the crossings to confirm with the road operator. On EMSR738, X060 is
inside the burnt area while X059 (111 m) and X061 (163 m) are closed only by
the 500 m buffer, so 2 of 3 closed crossings and 6 of 18 closed edges rest on
the buffer assumption. Cost values are unchanged; this labels the basis of the
existing estimate.

**How much rests on assumed closures.** Labels alone do not say how much of
the estimate the assumed closures carry. When some closures are assumed, the
scenario is rerun on the evidence alone (`closure_evidence.evidence_only`):

- mapped extent with a buffer: the same extent with a 0 m buffer, base values
  only (no Monte Carlo draws);
- a live incident resting only on an early warning: nothing is closed, so
  every value is zero.

The assumed share is `1 − evidence-only / full`. On EMSR738 (S2, 72 h,
road-class traffic):

| Measure | Full (500 m buffer) | Evidence only (0 m) | Rests on assumed closures |
|---|---|---|---|
| C3 isolated residents | 552 | 279 | 49.5% |
| C3 isolation, people × hours | 39,744 | 20,088 | 49.5% |
| C2 residents losing life-critical access | 400 | 127 | 68.2% |
| C4 facilities closed | 3 | 0 | 100% |
| C4 facility-hours | 216 | 0 | 100% |
| C5 residents in the footprint | 344 | 50 | 85.5% |

C1 is 0 in the full run, with 600 assumed missed trips a day at X061, and
unknown in the evidence-only run, whose only closed crossing (X060) carries no
modelled place-to-place trip. No share is given when the full value is zero or
unknown, or when the evidence-only value is higher: removing closures can turn
isolation into detour delay, so C1 may rise rather than fall. On a test
upload (a box around X027 with a 1,500 m buffer), C1 is 1,330 person-hours with
the buffer and 1,438 without it, because the buffer isolates 1,113 residents
whose trips then drop out of C1. Blocked
journeys are left out for the same reason. The base values themselves are
unchanged; the brief, the review checklist and the scenario report state the
shares in English and Bulgarian. Analyst crossing lists get no rerun, because
every closure in them is a choice rather than evidence. Uploaded footprints
with a buffer get the same rerun. The rerun adds about
1 s to a cold S2 request.

**Operator reports.** An analyst can record what the road operator reports for
each crossing (closed or open, with the report's source, owner and, when known,
observation time). A crossing reported closed becomes observed; one reported
open is removed from the closure set and listed as reopened, and its trips are
routed through it again. The evidence-only rerun keeps the reports: on EMSR738,
with X059 reported closed and X061 reported open, C3 isolation without the
buffer still falls from 552 to 279 residents, and no assumption data gap
remains. On an analyst list with some crossings confirmed, the rerun reopens
only the unconfirmed ones (`assumed_open`). A report is a statement, not an
independent observation: the review checklist lists each report with its owner
and source, asks the reviewer to keep the original, and asks for the time of any
undated report. Reports are not yet accepted on uploaded footprints.

When supplied traffic includes a closed crossing that no baseline OD path
uses, the model cannot estimate its disruption: C1 and missed trips are unknown,
not zero, and no C6 amount is reported. Where other affected flows lack an
anchor, any remaining numeric result is explicitly partial, excludes those
flows, and is not monetized as a complete estimate.

The S1 repair ledger remains a separate hypothetical worst-detour reference
model. Its visible table, banner and verdict now use the same comprehensive
objective; the scenario cards use the assumed OD method. Do not imply those are
the same calculation.

### C2 — достъп по нива на услуги

| Ниво | Праг | Тегло |
|---|---|---|
| `life_critical` (болници и др.) | 30 мин | 1,0 |
| `essential` | 45 мин | 0,5 |
| `community` | 60 мин | 0,2 |

> Праговете и теглата са **допускания на екипа**, не са проверени по нормативен източник.

When a service tier has no mapped facilities, its access loss is unknown, not
zero. The weighted total is unknown if no tier is mapped, and is labelled
partial when it includes only mapped tiers. C2's sensitivity range refers to
the life-critical tier, not the weighted total.

When affected settlements lack population figures, C2 and C3 report only the
known-population subset. `unknown_access_population_settlements` and
`unknown_population_settlements` identify excluded settlements per tier;
`life_critical_partial` and the C2/C3 labels mark incomplete base estimates.
`sensitivity_partial` also flags life-critical settlements that could cross the
access threshold within the assumed speed range, even if they do not cross it
at the base speed. Their population is excluded from all C2 sensitivity draws.
These are modelled subsets, not validated lower bounds on actual impacts.

Scenario `top_settlements` is generated during the same life-critical routing
calculation as C2/C3, including closed facilities and alternative open facilities.
It includes access-threshold crossings even when the additional travel time is
less than one minute. Its capped detail list must not be summed as a substitute
for the full component totals. Reachability to the assumed service tier does not
establish a destination's capability, available beds or operational capacity.

Every modelled tier also carries the complete `threshold_crossings` list from
the same routing pass, so essential and community crossings are explained per
settlement, not only life-critical ones. The list is ordered smallest change
first because C2 is a step function: a whole settlement's population enters the
count when its travel time passes the threshold, whether by 0.2 or 40 minutes.
The scenario review checklist names the smallest such change and asks the
reviewer to confirm base travel times near the threshold with local routing or
ambulance records. On the bundled Burgas South graph, closing X063 is the only
single-crossing closure with a detour crossing (Kondolovo, 22.7 to 69.2 minutes,
life-critical); other crossings there arise from isolation.

### C3 — изолация

Хора × часове без достъп до мрежата. **C1 и C3 никога не се събират.**

### C5 — footprint exposure, not verified displacement

C5 uses the population of mapped settlement points in or within the adapter's
buffer of the hazard geometry, multiplied by the assumed duration in days. It does not
establish that residents evacuated, were displaced or were present at the
point. Missing population values are excluded and explicitly labelled partial;
the sensitivity range varies the known subset, not the unknown population.
The existing `C5_displacement` and `population_displaced` API names are retained
for compatibility and must not be interpreted as confirmed displacement.

### C6 — парична оценка

Незадължителна; извежда се само от C1 и е изрично означена като моделирана.

### Условно сравнение на варианти (`compare_repair_options` и `isolation_cost_eur_assumed`)

- **`isolation_cost_eur_assumed` (по подразбиране 30 EUR / човек / ден):** плоска дневна ставка, зададена като **допускане на екипа** (`Assumed`), за да представя загубата на достъп и локални домакински/стопански смущения при отрязани селища. Тя **не произтича от БВП (GDP)** (not derived from GDP). Старият ключ `isolation_gdp_eur` е премахнат.
- **Граница между `isolation_cost_eur_assumed` и `emergency_logistics_eur` (8 EUR / човек / ден):** замисълът е `isolation_cost_eur_assumed` да обхваща локалните загуби на благосъстояние и прекъснатия достъп за изолираните жители, а `emergency_logistics_eur` — разходите на гражданската защита за извънредни доставки до отрязаните селища. Тъй като и двете ставки са некалибрирани плоски допускания на човек на ден, **точната емпирична граница между тях не е установена** — при сумирането им в `comprehensive_indirect_eur` има риск от частично припокриване (double counting), поради което оценките са условни спрямо зададените допускания.
- **`comparison.decision_criteria` — two separate criteria, no monetised access.** Ranking on
  `comprehensive_indirect_eur` depends on the assumed isolation rate. This block therefore ranks each
  eligible option on (1) `non_isolation_eur` = C1 time + fuel/VOC + CO₂ + relief logistics + bypass setup, and
  (2) `isolated_person_days` = scaled cut-off population × isolated days, which is never converted to
  euros. `pareto_codes` lists options not dominated on both; `trade_offs` gives, for each step along
  that frontier, the extra euros, avoided person-days and
  `break_even_isolation_eur_per_person_day` — the flat isolation value at which the step pays off.
  It reconciles with `switching_isolation_eur_per_person_day_opt1_vs_opt3` (Tsarevo default: 9.58 EUR;
  5.47 EUR with a 3-day ×2 stock-depletion uplift, reported as a base rate). Relief logistics stays on
  the money side as an assumed spending rate. Option 3's access is an interim 4×4 track and is
  flagged with `access_mode = "interim_4x4_bypass"`; it assumes passability and suitable vehicles.
  `status` is `dominant_option`, `trade_off` or `insufficient_data` (a missing input to either
  criterion — never a zero). The separate amount is calculated directly from its components, so an
  unknown `daily_isolation_eur_per_person` leaves this comparison available while the comprehensive
  total remains unknown. The same subtotal is in `science_indirect_breakdown.non_isolation_eur`.
  A break-even rate is a monetary comparison, **not** a safety recommendation or a requirement to
  value emergency access in euros.
- **`comparison.ranking_stress_test` — conditions that reverse the ranking.** Each of up to ten
  assumptions is moved alone to the edges of its team uncertainty band (the Monte Carlo bands,
  clamped to the input bounds) and the comparison is re-run; each endpoint `holds`, `tie`s or
  `reverses`. Each row also carries `switching.low` / `switching.high`: the value at which the
  lowest comprehensive cost first changes when that assumption alone moves from the base to the
  limit of its **valid input range**, not just its band. The search brackets the sign change of
  (cheapest rival − leader) over the band edges and range limits, then refines it by false position
  to three significant digits. Status is `found` (with `value`, `change_pct`, `winner_code` and
  `within_band`), `none_to_limit`, `at_limit` (already at the bound) or `not_tested`.
  `critical_switch` is the smallest relative change; CSV Table 4b exports both sides. For the
  Tsarevo default it is isolation ≤ 9.58 EUR/person/day (−68 %), identical to
  `switching_vs_winner`; with a 45,000 EUR bypass setup the setup switch equals base + margin,
  since setup cost is additive. Only tested points are searched, so a ranking that flips and
  flips back between them can be missed. Switching values describe the model, not probabilities;
  they say how wrong one assumption must be before the advice changes.
- **`comparison.joint_stress_test` — all assumptions moved together, with regret.** The one-at-a-time
  test cannot show combinations. This test draws every stressed assumption at once, each from an
  independent triangular distribution over its team band (mode at the base value, clamped to the
  input bounds, bypass days capped at Road B repair days), and re-runs the full comparison for each
  draw: `min(mc_draws, 200)` draws, seed 42, so results are reproducible and `mc_draws=0` gives
  `not_applicable`. It reports the share of draws in which each option is cheapest (`held_share`
  for the central-value leader, `winner_shares`), each option's **regret** (its cost minus the
  cheapest option's cost in the same draw: mean, P50, P90, max), the option with the lowest P90
  regret (`robust_code`, a minimax-regret style choice) and Spearman rank correlations between each
  assumption and the leader's margin (`drivers`). `min_margin_eur` is the leader's smallest margin
  over any draw; negative means it lost that draw. UI cards prefer this share ("lowest in joint
  test") and CSV Table 4c exports it. The legacy per-option `win_probability` is kept for API
  compatibility but rescales stored components with **shared** factors (one factor for value of time
  and isolation, one for all repair days), so it cannot vary their ratio. At isolation 10 EUR it
  gives about 50/50, while full joint re-runs give 64 % bypass / 36 % A first; the bypass also has
  the lower P90 regret (51,110 vs 93,841 EUR). At isolation 9 EUR with Road A traffic 2,500 the
  central-value leader is A first (52 % of draws), but the bypass has a slightly lower P90 regret
  (69,184 vs 71,552 EUR); the statement quotes both figures so the reader can judge whether the
  difference matters. Shares describe the team bands, not calibrated probabilities.
- **`comparison.joint_stress_test.linked` — related assumptions moved together.** Independence is
  itself an assumption, so the joint test is repeated with three groups that plausibly move
  together sharing one position in their bands (comonotonic draws): valuation rates at one price
  level (value of time, isolation and relief logistics rates), seasonal traffic and population
  (`journeys_a`, `seasonal_multiplier`), and works durations under the same weather and contractors
  (both repair durations and the bypass opening day). Occupancy and the bypass setup cost stay
  independent. Both runs use common random numbers (one uniform per input in the same order; a
  group reuses its first member's), so a difference between them comes from the linking, not from a
  different sample. The block reports the same shares and regret rows plus `changes_conclusion`,
  which is true when the lowest-P90-regret option differs or the leader's share crosses 50 %. On the
  Tsarevo case no tested point changed the conclusion (isolation 6–20 EUR, traffic 1,500–6,500,
  value of time 6–20, Road B repair 20–60 days); linking made the leader more stable, because
  seasonal traffic (favouring A first) and seasonal population (favouring the bypass) offset each
  other: at isolation 10 EUR the bypass is lowest in 82 % of linked draws versus 64 % independent.
  Full correlation is the other extreme from independence; the true dependence lies in between
  and is not estimated from data. UI cards show the linked share, CSV Table 4c exports the linked
  rows, and the review checklist quotes both shares.
- **`hospital_constraint_breached`** is a legacy any-isolation warning, not a restoration deadline
  or an option-eligibility filter. It is true for a positive modelled population isolated for any
  positive duration, false when both inputs are known and either is zero, and null when population or
  duration is unknown. All default Tsarevo options therefore warn; their differing isolated days and
  person-days describe the trade-off. Temporary 4×4 access remains conditional on passability and
  suitable vehicles, not proof of normal ambulance access.

The S1 CSV retains the separate criteria, trade-offs, access caveats, run manifest, effective
parameters and data gaps. Settlement schedules use the selected option's actual repair durations,
including the isolation period **before** a temporary bypass opens. Its settlement EUR/day column is
the assumed rate while cut off, not a claim that isolation continues after reopening. Both the CSV
ledger and on-screen/printable sum include stock-depletion and bypass-setup costs when present.

**Cumulative cost of delay (`timeline`).** Daily cumulative `comprehensive_indirect_eur` under one crew
working sequentially. Bypass setup is charged on day 0; the bypass carries Road B traffic only after it
opens and until permanent Road B repair finishes (`permanent_repairs_complete_day` = setup + A + B; default
day 10). Options 1 and 2 finish at A + B (day 9). No action has no completion day and stops at the
model horizon, so it understates the cost of leaving roads closed longer. Permanent repair costs are
assumed equal across options and excluded. CSV Table 6 exports the schedule and daily values.

## Монте Карло

- Начално число **42**, **250** тегления — резултатите са възпроизводими.
- Варират се продължителност, фактор на населението, фактор на скоростта, трафик и запълване.
- Резултат: **P10 / P50 / P90** — „диапазон на чувствителност към допусканията“, а **не** статистически доверителен интервал.
- Когато продължителността има P10 и P90 (напр. от CEMS), тегленията са триъгълно разпределение с граници P10 и P90 и мода базовата стойност. Затова изходният P10–P90 е по-тесен от входния.
- Unknown traffic suppresses the C1 range, not otherwise available C2–C5
  ranges. An unmapped life-critical tier leaves C2 and C3 ranges unknown.
  Without duration, time-integrated ranges remain unknown, but C2 and the C3
  isolated-population range can still be calculated.

## Run identifiers

The scenario `run_id` fingerprints the network version, assumptions and
effective scenario inputs, including duration bounds, geometry, affected
facilities and displaced places. Generation and observation timestamps are
excluded. `code_version` is reported separately, so a matching `run_id` alone
does not establish identical software or outputs; compare the full manifest.
The identifier is a reproducibility aid, not proof of data accuracy.

## Review packages

`POST /v1/review/package` (`kind`: `compare` or `scenario`) runs the request
without caches and returns one JSON file. The UI button "Review package /
Пакет за проверка" next to the comparison CSV downloads it for the inputs that
are currently on screen. The same button appears under the assumptions table
of the S1, S2 and single-crossing scenario reports; it is not offered for
uploaded flood polygons or live incidents. The file holds:

- the validated request with all defaults filled in
- the full response, including the run manifest, assumptions and data gaps
- a decision summary (for compare: the lower-cost option, the access criterion,
  the ranking stress-test status and the comprehensive EUR per option)
- `output_sha256`, a SHA-256 of the canonical response JSON
- `review_checklist`: bilingual checks derived only from the stored response,
  protected by `checklist_sha256`. It names the unverified and user-supplied
  assumptions and the data gaps. For compare runs it also lists the parameters
  that tie or reverse the ranking inside their stress band, the smallest
  switching value (`critical_switching_value`), the joint stress summary
  (`joint_stress`: status, draws, seed, leader share, lowest-P90-regret option;
  flagged when that option differs from the leader; the linked run's share,
  lowest-P90-regret option and `linked_changes_conclusion`), and the decision caveats.
  The `decision` summary adds `joint_stress_status` and
  `lowest_p90_regret_code`. For
  scenarios it adds the traffic source and the Monte Carlo draws and seed.
- `reviewer_signoff`: blank fields (reviewer, organisation, date, outcome
  `accepted`, `accepted_with_caveats` or `rejected`, notes) for the reviewer to
  complete. No digest covers them, so they record a review but do not prove it.

An assumption counts as user-supplied only when its value differs from the
documented default. The API fills defaults before the engine runs, so a value
equal to the default stays labelled as the unverified team assumption.

The digest excludes only `run.generated_at` and `run.hazard_sources[*].retrieved_at`,
because these timestamps change on every run. The digest is a checksum that
detects edits, not a signature. It does not prove who produced the file.

Digests use canonical number form 2 (`digest.canonical_version`): a
whole-valued number such as `30.0` is hashed as `30`. Browsers and `jq` write
it that way when they re-save JSON, and the UI button saves through
`JSON.stringify`. Before this, every compare package downloaded from the UI
was reported as `tampered`, and the indented EMSR738 scenario package (5.3 MB)
was rejected by the 4 MB upload limit, now 16 MB. Packages without
`canonical_version` are checked in form 1 and still verify if they were saved
unchanged.

### Deployment seal

When the deployment sets `REVIEW_SEAL_KEY` (at least 32 characters;
`render.yaml` generates one), each package also carries `seal`: an
HMAC-SHA256 over the schema, kind, endpoint, creation time, run id, code and
network versions, offline flags, decision summary, digests and request. The
digests already cover the response, checklist and source snapshot. The
package stores only a 16-character `key_id` fingerprint, never the key.

A verifier that holds the same key reports the seal as `valid` or `invalid`.
An invalid seal gives `tampered`, so with a seal an edited request is no
longer a `mismatch`; remove the seal to explore other inputs. A verifier
without the key, or with a different one, reports `unverifiable` and the
verdict is unchanged. `--require-seal` makes the script exit 1 unless the seal
is valid, so an organisation can refuse unsealed packages.

The seal shows that a deployment holding the key built the package and that
nothing it covers changed since. Anyone holding the key can create seals, so
it is not a personal signature and does not prove who reviewed the file. It
does not cover `reviewer_signoff`. It uses only the Python standard library
and needs no outside signing or timestamp service, so the key stays in the
deployment (Frankfurt on Render). Rotating the key leaves older packages
`unverifiable` under the new key.

An independent analyst verifies a package offline, with no server and no
network:

    python scripts/rerun_review.py resilience-review-<run>.json [--json] [--require-seal]

The script posts the package to `POST /v1/review/verify` in-process. Live polling
and the LLM analyst are off, and the database is a temporary SQLite file. The
verifier checks the digest, reruns the stored request without caches and
compares every output field. It reports the first 25 differences, each with its
field path; long strings are shown around the first differing character.

| Verdict | Meaning | Exit code |
|---|---|---|
| `match` | Every stored field is reproduced exactly | 0 |
| `mismatch` | The rerun differs; the report names the fields and whether the decision changed | 1 |
| `tampered` | The stored response no longer matches its own digest, the checklist or the pinned source snapshot was edited or removed, or the seal fails under the verifier's key | 1 |
| `not_reproducible_offline` | The scenario follows a live incident that was not in the situation when the package was built, so nothing could be pinned | 2 |
| invalid input | The file is malformed or its request is no longer valid (HTTP 422) | 2 |

A different `code_version` is reported alongside the verdict and is not treated
as a failure: what matters is whether the outputs reproduce. Comparisons,
explicit crossing scenarios and the stored EMSR cases are offline-reproducible.

Scenarios that use a live incident `event_id` (API only; the UI button is not
offered for them) are pinned instead of being marked unreproducible. When the
package is built, the server reads the incident record once from the current
situation, resolves its closed crossings exactly as the live path does and
runs the scenario on those crossings. The package stores them in
`source_snapshot`: `event_id`, `situation_version`, `captured_at`,
`affected_crossings` and the incident record (status, rule, evidence, opening
time). `digest.source_snapshot_sha256` covers it. The verifier reruns against the
snapshot, not the current feed, so the package still verifies after the incident
has closed. An edited or removed snapshot gives `tampered`. A `source_snapshot`
checklist item asks the reviewer to confirm the pinned record against the road
authority's own log for that time: the rerun proves the model reproduces given
that record, not that the record was correct. The snapshot holds the same
incident record the situation view already shows: source names, signal ids,
times and operator notes cut to 200 characters. Operator notes are free text,
so check them for personal data before sending a package outside the
organisation. The pinned record includes the operator's traffic and duration
parameters, so a rerun uses the figures the package was built with even if the
operator later changes them. When the totals use them, an `operator_inputs`
checklist item asks the reviewer to confirm those values with the operator.

## Етикети

Всяко число е **Observed** (наблюдавано), **Modelled** (моделирано) или **Assumed** (допускане). Регистърът на допусканията е в `app/assumptions.py` и се връща от `GET /v1/assumptions`.

## Приоритет на ремонтите

Оригиналният код (`situation._repair()`) подрежда ремонтите само по `reconnects_people` и `restores_access_people`: без цена, време и последователност.

В това копие има **отделен модел за Габрово** (`scripts/repair_priority.py`), който добавя цена, време, оценка F, greedy последователност и времева ос. Той **не променя** `situation._repair()` и не влияе на разходите C1–C6 за Бургас. Вижте [gabrovo-nach-repair.md](gabrovo-nach-repair.md) и [comparison-hybrid-F.md](comparison-hybrid-F.md).

Връзка с този документ: компонент **C** на оценката F ползва същите нива на услуги, прагове (30/45/60 мин) и тегла (1,0/0,5/0,2) като C2 по-горе (`app/assumptions.py`).

### Multi-crew repair schedule & Bruneau resilience integral (`app/repair_plan.py`)

`POST /v1/repair/plan` schedules the funded repair subset across `crews` (`1..10`) parallel crews up to `budget_eur`, reporting normalized remaining weighted harm along `harm_curve` and the Bruneau (2003) resilience-loss triangle integral:

- `totals.integrated_harm_days`: exact step-function integral $\int_0^{T_{\text{finish}}} h(t)\,dt$ of normalized remaining harm $h(t) \in [0, 1]$ across sorted unit completion times (`end_day`, `step`), in harm-days.
- `totals.single_crew_integrated_harm_days`: the same step integral when the funded subset is executed sequentially on one crew (`t += time_days` in the same step order).
- `totals.resilience_gain_pct`: percentage reduction in integrated harm relative to single-crew execution (`(1 - integrated_harm_days / single_crew_integrated_harm_days) * 100`, or `0.0` when `single_crew_integrated_harm_days == 0`).
- `totals.residual_unfunded_harm_share`: remaining normalized harm `round(harm_curve[-1]["harm"], 4)` left deferred by `budget_eur` (or `0.0` for an empty unit catalogue).

### On-demand VOI / EVPI field-inspection triage (`app/voi.py`)

`POST /v1/voi/rank` ranks up to 20 candidate crossings by epistemic uncertainty over closure state:

- **Detour traffic & dimensional consistency:** when a crossing has a finite detour (`detour_min is not None`) and `settlements_affected > 0`, detour person-hours use `assumptions.ROAD_CLASS_DEFAULT_TRAFFIC` (from OSM `highway` with `_link` stripped, or Bulgarian `road` reference class when `highway` is absent) × `DEFAULT_OCCUPANCY` × `(detour_min / 60)` × `value_of_time_eur` (`traffic_basis: "road_class_default_assumed"`, `traffic_assumed_veh_day`). When the network is severed (`detour_min is None`) or `settlements_affected == 0`, `detour_harm_eur = 0.0`, `traffic_assumed_veh_day = None`, and `traffic_basis = "not_applicable_severed"` (avoiding mixing days with EUR/person-hour).
- **Uncertainty proxies & access decomposition:** `evpi_eur` reports the Bernoulli variance-weighted harm proxy `round(p * (1 - p) * H)` (peaking at `0.25 * H` at `p = 0.5`); `evpi_symmetric_action_eur` gives the exact binary-action EVPI `round(0.5 * min(p, 1 - p) * H)` for mitigation cost `c = 0.5 * H`; `hospital_access_loss_only_people = max(0, population_losing_access - population_disconnected)` separates detour-induced >30 min access loss from complete disconnection.
- Top-level fields `uncertainty_proxy_basis`, `prior_basis_note`, `caveat_en`, and `caveat_bg` mark uncalibrated status priors and road-class traffic assumptions as field-inspection triage rather than empirical loss.
