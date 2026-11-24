# Backtest, Three-Bound S1 Sensitivity, and S2 Validation Report (WP6)

Generated automatically by `scripts/backtest.py` from bundled replay fixtures and Geofabrik Bulgaria OSM extracts.
All P10–P90 bands are **assumption-sensitivity ranges** from seeded Monte Carlo (non-statistical), shown alongside the unperturbed **Base** estimate.

## 1. S1 Crossing Evidence & Ahtopol → Nearest Tier 1 Path (`X045` + `X027`)

- **`X045` (`Road 9901 bridge near Tsarevo`):** `road=9901`, `lat=42.15725`, `lon=27.85759`, `length_m=41` (OSM way `670137442` on `III-9901`). Not in `roadworks_r02.xml` (full closures are in `roadworks_r01`); evidenced by CEMS `EMSR693` reason text (*"The main road Tsarevo - Sinemoretz is closed"*) and RIA/BNT/BTA primary reports on the destroyed III-9901 Izgrevsko dere bridge between Tsarevo and Ahtopol.
- **`X027` (`Road 99 bridge near Kiten`):** `road=99`, `lat=42.22516`, `lon=27.77685`, `length_m=94` (OSM way `226292502` on `II-99`). Matched in archived RIA DATEX II `data/fixtures/datex_20230915_roadworks_r02.xml` (`e112dbae67649aedcb8982d3edb95e95`, `2023-09-04` to `2023-10-06`, >12 t restriction; `['X027']`).

### Three-Bound S1 Headline (`X045` + `X027` closed, bbox extended to `41.97–42.52 N, 27.35–28.05 E` incl. Rezovo)

| Network bound | Ahtopol → Tier 1 (before → after) | Rezovo → Tier 1 (after) | Isolated settlements (standard vehicles vs bound) | C1 OD (β=0.05; band 0.02–0.10) | C1 proxy (Base) | C3 isolation 48 h scenario (Base / P50, P10–P90) |
|---|---|---|---|---|---|---|
| Upper bound (`unclassified`+, standard vehicles & buses) | 15.4 min (РСПБЗН Царево) → Cut off (no path) | Cut off (no path) | 2,485: Rezovo, Sinemorets, Varvara, Brodilovo, Ahtopol | 471 (312–740) | 14,200 | 119,280 / 120,113 (90,220–152,148) |
| Passability-weighted (`unclassified`+ & `track` @ 10 km/h, 4x4 only) | 15.4 min (РСПБЗН Царево) → 33.6 min (РСПБЗН Царево) | 54.0 min | 0 in bound (C2 T1 lost=1,829; 2,485 remain isolated for standard buses/sedans) | 439 (202–847) | 5,512 | 0 / 0 (0–0) |
| Lower bound (all drivable roads incl. `residential`/`service`/`track`) | 17.2 min (РСПБЗН Царево) → 19.1 min (РСПБЗН Царево) | 37.5 min | 0 in bound (C2 T1 lost=0; 2,485 remain isolated for standard buses/sedans) | 295 (124–586) | 4,538 | 0 / 0 (0–0) |

> **C1 OD validation boundary:** Modelled; validated for internal consistency only; external validation requires AADT counts or mobile/ANPR OD from API Bulgaria / municipal sources (data gap). Gravity decay `β = 0.05 /min` (band `0.02–0.10`) is **Assumed**; through-traffic is not modelled (data gap).

## 2. S1 Duration Scenarios (Labelled Scenario, Not Reported) & Primary Sources

- **2-day scenario (`48 h`):** BNT (`https://bnt.bg/news/bulgaria-39s-southern-black-sea-coast-is-recovering-from-the-flooding-320880news.html`, 7 Sept 2023 15:33) reported verbatim: *"The road from Sinemorets to Ahtopol is open. Construction of the temporary bridge between Tsarevo and Ahtopol is expected to start today, September 7. ... Within two days, metal bridge will be built on the main road between Tsarevo and Ahtopol"*.
- **22-day scenario (`528 h`):** Official BTA / Road Infrastructure Agency bulletin (`https://www.bta.bg/bg/news/bulgaria/oficial-messages/529197-api-izgraden-e-obhoden-pat-pri-razrusheniya-ot-navodneniyata-most-na-pat-iii-99`) stated verbatim: *"...разрушения от наводненията в началото на септември мост на третокласния път III-9901 Царево – Ахтопол. Движението по него ще бъде пуснато на 27 септември т. г. до обяд. ... Трафикът ще преминава по новоизградения временен път – брод над река Изгревско дере."*
- **Historical boundary:** The 26 Sept BTA/RIA release explicitly says transit towards Ahtopol would *no longer pass through Tsarevo* after the 27 Sept opening. An interim route therefore existed; its precise start time, geometry and vehicle restrictions are not established here. The modelled forestry tracks are a sensitivity bound, not that verified route. Neither 48 h nor 528 h establishes continuous historical isolation. Both are hypothetical fixed-closure stress tests, not observed loss estimates.

| Scenario (2,500 veh/day assumed, occupancy 1.5) | C1 Base | C1 P10–P90 (P50) | C3 Base (people×h) | C3 P10–P90 (P50) | Isolated (standard vehicles) |
|---|---:|---|---:|---|---:|
| Scenario A: 48 h (2 days; 7 Sept temporary-bridge announcement window) | 471 | 339–595 (482) | 119,280 | 90,220–152,148 (120,113) | 2,485 |
| Scenario B: 528 h (22 days; 5 Sept collapse to 27 Sept two-way bypass opening) | 5,177 | 3,724–6,545 (5,303) | 1,312,080 | 992,422–1,673,632 (1,321,238) | 2,485 |

### S1 Traffic Tornado (`1,000 / 2,500 / 5,000` veh/day assumed, standard-vehicle bound)

| Traffic (veh/day) | C1 48 h Base (P10–P90) | C1 528 h Base (P10–P90) |
|---:|---|---|
| 1,000 | 188 (135–238) | 2,071 (1,490–2,618) |
| 2,500 | 471 (339–595) | 5,177 (3,724–6,545) |
| 5,000 | 941 (677–1,190) | 10,353 (7,448–13,089) |

## 3. S2 Fire Scenario (`EMSR738`, CEMS-Derived 72 h Duration + NSI 2021 Bolyarovo Populations)

- **Duration derived from CEMS Rapid Mapping image acquisitions (not a placeholder):**
  - `DEL_PRODUCT` (Sentinel-2 `2024-07-18T09:05Z`, `4,846.6 ha`) → `DEL_MONIT01` (GeoEye-1 `2024-07-19T09:02Z`, `6,821.3 ha`, `24.0 h` = `P10`) → `DEL_MONIT02` (WorldView-3 `2024-07-21T09:11Z`, final `7,703.4 ha`, **`72.1 h` = active spread duration**) → `GRA_PRODUCT` (WorldView-3 `2024-07-26T08:50Z`, `7,703.4 ha`, `191.8 h` = `P90`). Context: EFFIS `#234291` started `2024-07-16T09:02Z`; Bolyarovo partial state of emergency declared `2024-07-17` (BTA). RIA DATEX II has no public July 2024 archive.
- **Burnt-area reconciliation:** `7,709.57 ha` (`GRA_PRODUCT` polygon `area` sum) vs `7,703.4 ha` (CEMS `GRA 0` & `DEL 2` stats) vs `7,793 ha` (EFFIS `#234291`).
- **Missing OSM village populations filled from official NSI 2021 Census PDF (`https://www.bolyarovo.bg/wp-content/uploads/2025/08/PREBROYaVANE_2021.pdf_.pdf`, matched by EKATTE + settlement name inside Bolyarovo municipality):** Voden (`11658`: `273`), Sharkovo (`83051`: `77`), Gorska Polyana (`17097`: `50`), Kraynovo (`39356`: `21`), Strandzha (`69674`: `17`), Iglika (`32264`: `10`), plus OSM `Golyam Dervent` (`104`).
- **Against `data/burgas_south.json` (`27.35–28.00 E`):** `has_overlap = False` (`no_overlap`).
- **End-to-end on `data/emsr738_yambol_burgas.json`:**
  - **Closed road edges:** 18 edges (`affected_crossings`: `['X059', 'X060', 'X061']`)
  - **C1 Detour delay:** `0` person-h (`partial_traffic`)
  - **C3 Isolation (`72 h` base, `24–192 h` CEMS sensitivity):** 552 people (Sharkovo, Gorska Polyana, Golyam Dervent, Kraynovo, Strandzha, Voden, Iglika); Base `39,744` people×h, Median `P50 = 54,833`, P10–P90 `30,021–85,227` (P50 > Base reflects the right-skewed `24 / 72 / 192 h` CEMS window).
  - **C4 Service outage:** 3 facilities (Base `216` service-h, `P50 = 308`, P10–P90 `163–442`)
  - **C5 Displacement (inside footprint + 500 m buffer):** 3 settlements (Gorska Polyana, Kraynovo, Voden) = **344 residents**, Base `1032.0` person-days (`P50 = 1423.8`, P10–P90 `779.5–2213.0`).
  - **Data gaps:** `['2 of 3 closed crossing(s) rest on an assumption, not an observation at the road: Road 7904 bridge near Strandzha (X059), Road 7904 bridge near Voden (X061).', 'OD population weighting excludes unknown population for 26 mapped settlement(s); trip allocation is assumed, not observed.', 'OD model excludes 62 populated graph node(s) beyond its 50-node limit; trip allocation is assumed, not observed.', "5 settlement(s) outside the OD model's 50-place limit (population 469) are cut off from or delayed to the nearest modelled place; their trips are not in C1.", 'through-traffic not modelled', 'OD shares are assumed, not observed (fixed no-closure baseline gravity assignment; external validation requires observed AADT or OD counts).', 'Road-class default traffic at closed crossing(s) X059, X060 is on no modelled place-to-place trip (through-traffic not modelled); it is left out, so C1 and missed trips are partial and not valued in EUR.']`

| S2 Tier | Threshold | Mapped facilities | Open facilities | People losing access | Isolated people |
|---|---:|---:|---:|---:|---:|
| Life-critical | 30 min | 45 | 45 | 400 | 552 |
| Essential | 45 min | 314 | 314 | 552 | 552 |
| Community / economic | 60 min | 161 | 158 | 552 | 552 |

## 4. Closed-Edge Precision / Recall & Ground-Truth Data Gaps

- **S1 (`Tsarevo 2023`):** Bundled fixture `data/fixtures/datex_20230915_roadworks_r02.xml` (`roadworks_r02`) matches `['X027']` against primary-source reported closures `['X027', 'X045']` → Precision = `1.00`, Recall = `0.50` (`FN = ['X045']`). Data gaps: `['missing_datex_r01_full_closure_archive', 'emsr693_del_not_produced']`.
- **S2 (`EMSR738`):** Modelled `18` closed road edges (`['X059', 'X060', 'X061']`). Closed-edge precision/recall is **Unknown** (`data_gaps = ['ground_truth_closures_unavailable_for_emsr738']`): no public July 2024 RIA DATEX II archive exists in the repository; no ground truth is fabricated.

## 5. Multi-Assumption One-at-a-Time Sensitivity

### A/B Repair Sequence Ledger (one assumption varied at a time, all others at defaults)

| Parameter | Value | Lower-cost code | Opt 1 (EUR) | Opt 2 (EUR) | Opt 3 (EUR) |
|---|---:|---|---:|---:|---:|
| `journeys_a` | 1000 | `bypass_b_then_a` | 1,051,083 | 1,170,220 | 435,367 |
| `journeys_a` | 2500 | `bypass_b_then_a` | 1,352,903 | 2,075,680 | 946,886 |
| `journeys_a` | 5000 | `bypass_b_then_a` | 1,855,937 | 3,584,780 | 1,799,341 |
| `journeys_a` | 6000 | `first_a` | 2,057,150 | 4,188,419 | 2,140,279 |
| `occupancy` | 1.1 | `bypass_b_then_a` | 1,281,916 | 1,862,718 | 810,836 |
| `occupancy` | 1.5 | `bypass_b_then_a` | 1,352,903 | 2,075,680 | 946,886 |
| `occupancy` | 2 | `bypass_b_then_a` | 1,441,666 | 2,341,968 | 1,116,986 |
| `daily_isolation_eur_per_person` | 0 | `first_a` | 681,953 | 1,628,380 | 872,336 |
| `daily_isolation_eur_per_person` | 8.5 | `first_a` | 872,060 | 1,755,118 | 893,459 |
| `daily_isolation_eur_per_person` | 15 | `bypass_b_then_a` | 1,017,428 | 1,852,030 | 909,611 |
| `daily_isolation_eur_per_person` | 30 | `bypass_b_then_a` | 1,352,903 | 2,075,680 | 946,886 |
| `daily_isolation_eur_per_person` | 60 | `bypass_b_then_a` | 2,023,853 | 2,522,980 | 1,021,436 |
| `value_of_time_eur` | 6 | `bypass_b_then_a` | 1,214,453 | 1,660,330 | 681,497 |
| `value_of_time_eur` | 12.5 | `bypass_b_then_a` | 1,352,903 | 2,075,680 | 946,886 |
| `value_of_time_eur` | 25 | `bypass_b_then_a` | 1,619,153 | 2,874,430 | 1,457,248 |

### S1 `costs.evaluate()` 48 h Standard-Vehicle Bound (one assumption varied at a time)

| Parameter | Value | C1 (person-h) | C3 isolated (people) | C3 (people×h) |
|---|---:|---:|---:|---:|
| `journeys` | 1000 | 188 | 2,485 | 119,280 |
| `journeys` | 2500 | 471 | 2,485 | 119,280 |
| `journeys` | 5000 | 941 | 2,485 | 119,280 |
| `occupancy` | 1.1 | 345 | 2,485 | 119,280 |
| `occupancy` | 1.5 | 471 | 2,485 | 119,280 |
| `occupancy` | 2 | 627 | 2,485 | 119,280 |
| `seasonal_multiplier` | 1 | 471 | 2,485 | 119,280 |
| `seasonal_multiplier` | 2 | 471 | 4,970 | 238,560 |
| `seasonal_multiplier` | 3 | 471 | 7,455 | 357,840 |

## Attribution
- © European Union, Copernicus Emergency Management Service
- © OpenStreetMap contributors (ODbL)
