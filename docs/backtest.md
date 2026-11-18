# Backtest, Validation, and Sensitivity Report (WP6)

Generated automatically by `scripts/backtest.py` from bundled replay fixtures and Geofabrik Bulgaria OSM extracts.

## 1. S1 Modelled vs Reported Facts (Tsarevo Flood, Sept 2023)

**Evidence for closed crossings in S1:**
- **`X027` (Road 99 bridge over Kitenska river):** Observed in archived RIA DATEX II fixture `data/fixtures/datex_20230915_roadworks_r02.xml` (record `e112dbae67649aedcb8982d3edb95e95`, `2023-09-04` to `2023-10-06`, >12 t restriction after rain/flood damage; matched `['X027']`).
- **`X045` (Road III-9901 bridge near Tsarevo / Nestinarka / Izgrevsko dere):** NOT in `roadworks_r02.xml` (full closures are published in `roadworks_r01` / emergency bulletins); evidenced by CEMS EMSR693 activation reason text (*"The main road Tsarevo - Sinemoretz is closed"*) and public RIA / BNT / BGonAir / Za Istinata reports confirming collapse on 5 Sept 2023.

| Dimension | Modelled (unclassified+ extract) | Modelled (+tracks & local roads) | Reported (EMSR693 / RIA / BNT / BGonAir) |
|---|---|---|---|
| Cut-off settlements | 4: Sinemorets, Varvara, Brodilovo, Ahtopol (2,415 residents) | 0 isolated | Ahtopol, Varvara, Sinemorets, Rezovo cut off (Rezovo lies south of extract bbox `42.0 N`); Brodilovo also hit with flood/access disruptions; interior forestry dirt tracks used for 4x4/emergency transit |
| C1 detour delay (48 h, 2,500 veh/day assumed) | 14,200 person-h (P10–P90: 10,461–19,004; max detour 113.6 min on X027, X045 severed) | 4,538 person-h (P10–P90: 3,343–6,073; max detour 36.3 min) | Heavy (>12 t) traffic banned at Kitenska bridge (`X027`); light traffic diverted onto forest/local tracks where passable |
| C3 wall-clock isolation (48 h vs 22 days) | 48 h: 115,920 people×h (P10–P90: 94,956–165,774)<br>528 h: 1,275,120 people×h | 0 people×h (if tracks are passable) | Temporary metal bridge plans announced ~7 Sept (~48 h); temporary two-way bypass ford (`временен обходен път – брод`) opened ~27 Sept 2023 (~22 days / 528 h) |
| Direct vs indirect cost | Indirect person-hours only (not EUR/BGN) | Indirect person-hours only | Eco-ministry ~BGN 38M direct damage (different quantity; never compared directly) |

## 2. S1 Service-Access Tiers (Tier 1 / 2 / 3 on `burgas_south.json`, 48 h)

| Tier | Threshold | Mapped facilities | Open facilities | People losing access | Isolated people |
|---|---:|---:|---:|---:|---:|
| Life-critical | 30 min | 34 | 34 | 2,415 | 2,415 |
| Essential | 45 min | 241 | 241 | 0 | 0 |
| Community / economic | 60 min | 122 | 122 | 0 | 0 |

## 3. S1 Sensitivity Analysis (Split C1 Detour vs C3 Isolation)

C1 (active vehicle detour person-hours) and C3 (wall-clock isolation people × hours, including nights) are reported separately and never summed.

| Case | C1 P10 | C1 P50 | C1 P90 | C3 P10 | C3 P50 | C3 P90 | Isolated people |
|---|---:|---:|---:|---:|---:|---:|---:|
| Duration 24 h (1 day) | 5,230 | 7,723 | 9,502 | 47,478 | 64,319 | 82,887 | 2,415 |
| Duration 48 h (base, announcement) | 10,461 | 15,446 | 19,004 | 94,956 | 128,639 | 165,774 | 2,415 |
| Duration 528 h (22 days to 27 Sept bypass) | 115,068 | 169,904 | 209,041 | 1,044,520 | 1,415,027 | 1,823,514 | 2,415 |
| Traffic 1,000 veh/day (48 h) | 4,184 | 6,178 | 7,602 | 94,956 | 128,639 | 165,774 | 2,415 |
| Traffic 5,000 veh/day (48 h) | 20,921 | 30,892 | 38,008 | 94,956 | 128,639 | 165,774 | 2,415 |
| Seasonal multiplier 2.5x (48 h) | 10,461 | 15,446 | 19,004 | 237,411 | 321,624 | 414,469 | 6,038 |
| Occupancy 1.2 (48 h) | 8,369 | 12,357 | 15,203 | 94,956 | 128,639 | 165,774 | 2,415 |
| Occupancy 2.5 (48 h) | 17,435 | 25,743 | 31,673 | 94,956 | 128,639 | 165,774 | 2,415 |

## 4. S2 Fire Scenario End-to-End (`EMSR738`, Gorska Polyana, Yambol Region, July 2024)

- **Extent & area reconciliation:**
  - CEMS list `centroid` metadata reads `POINT (27.794037 42.024048)` (erroneous coastal point), whereas `EMSR738` `record.extent` / `AOI01` spans `26.801212–27.032978 E, 41.974487–42.161941 N`.
  - Polygon `area` attribute sum in `GRA_PRODUCT` (`data/replay/emsr738_fire.json`): **7709.57 ha** (40 polygons).
  - CEMS `GRA_PRODUCT` & `DEL_MONIT02` published stats (`Burnt area`): **7,703.4 ha** (`-6.2 ha` / `-0.08%`, matching sum of affected land-use classes; `record.stats.max_extent` = `8,585.9 ha`).
  - EFFIS NRT burnt-area API (`id=234291`, `Ямбол / Болярово`, `firedate 2024-07-16`): **7,793 ha** (`+1.16%` vs CEMS `7,703.4 ha`).
- **Against `data/burgas_south.json` (`27.35–28.00 E`):** `has_overlap = False` (`no_overlap`).
- **End-to-end against `data/emsr738_yambol_burgas.json` (Geofabrik extract `41.90–42.54 N, 26.68–28.02 E`):**
  - **Closed road edges:** 18 edges (`affected_crossings`: `['X059', 'X060', 'X061']`)
  - **C1 Detour delay (`road_class_default` assumed, 600 veh/day):** 0 person-h (`status=severed_no_detour`, all 18 matched edges severed in `unclassified+` graph)
  - **C3 Isolation (Tier 1):** 104 known residents (`4,992` people×h; P10–P90 `4,049`–`8,735`; disconnected: Sharkovo, Gorska Polyana, Golyam Dervent, Kraynovo, Strandzha, Voden, Iglika)
  - **C4 Service outage:** 3 facilities (144 service-h, P10–P90 `113`–`233`)
  - **C5 Displacement:** 3 settlements inside footprint (Gorska Polyana, Kraynovo, Voden); OSM population = 0 (`data_gaps` flag missing OSM population tags; CEMS GRA stats estimate `100` affected)

| S2 Tier | Threshold | Mapped facilities | Open facilities | People losing access | Isolated people |
|---|---:|---:|---:|---:|---:|
| Life-critical | 30 min | 45 | 45 | 0 | 104 |
| Essential | 45 min | 313 | 313 | 104 | 104 |
| Community / economic | 60 min | 159 | 156 | 104 | 104 |

**S2 Data Gaps:**
- 6 isolated settlement(s) lack OSM population tags (Sharkovo, Gorska Polyana, Kraynovo, Strandzha, Voden, Iglika): C3 isolated population is a lower bound.
- 3 displaced settlement(s) lack OSM population tags (Gorska Polyana, Kraynovo, Voden): C5 displacement is a lower bound (see CEMS estimate if available).

## Attribution
- © European Union, Copernicus Emergency Management Service
- © OpenStreetMap contributors (ODbL)
