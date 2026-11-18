# Backtest and Sensitivity Report (WP6)

Generated automatically by `scripts/backtest.py` from bundled replay fixtures and `data/burgas_south.json`.

## 1. S1 Physical Layer: Tsarevo Flood (Sept 2023)

- **DATEX II fixture (`datex_20230915_roadworks_r02.xml`):**
  - Non-planned matched crossings: `['X027']` (expected `['X027']`, Road 99 bridge near Kiten)
  - Closed-edge matching precision: **1.00**, recall: **1.00**
- **CEMS EMSR693 gap:** Rapid Mapping DEL product was not produced due to remote-sensing limitations; operational DATEX II and road-agency closure text (`Tsarevo - Sinemoretz`, `X045`) fill the gap.

## 2. S1 Indirect-Cost Baseline (`X045` + `X027`, 48 h, 2,500 veh/day assumed)

- **Note:** No empirical ground-truth indirect cost was published for the 2023 Tsarevo flood; these figures are modelled outputs under explicit assumptions and are **not** comparable to the BGN 38M direct-damage estimate.
- **Headline (C1 + C3):** **137,445** person-hours (P10–P90: 104,835 – 167,950)
- **C1 Detour delay:** 14,200 person-hours (max detour 113.6 min)
- **C2 Access loss (Tier 1, 30 min):** 2,415 people
- **C3 Isolation (Tier 1):** 2,415 people (115,920 person-hours) — disconnected settlements: Sinemorets, Varvara, Brodilovo, Ahtopol

## 3. Sensitivity Analysis (One-at-a-Time Tornado Table)

| Case | P10 (person-h) | P50 (person-h) | P90 (person-h) | Isolated people |
|---|---:|---:|---:|---:|
| Duration 24 h (low) | 52,418 | 68,722 | 83,975 | 2,415 |
| Duration 48 h (base) | 104,835 | 137,445 | 167,950 | 2,415 |
| Duration 96 h (high) | 209,671 | 274,889 | 335,901 | 2,415 |
| Traffic 1,000 veh/day | 98,050 | 129,649 | 156,285 | 2,415 |
| Traffic 5,000 veh/day | 115,452 | 153,067 | 187,968 | 2,415 |
| Seasonal multiplier 2.5x (summer peak) | 245,143 | 324,147 | 390,743 | 6,038 |
| Occupancy 1.2 (low) | 102,696 | 134,500 | 164,268 | 2,415 |
| Occupancy 2.5 (high) | 111,960 | 147,789 | 180,913 | 2,415 |

## 4. S2 Fire Adapter Check (`EMSR738`, Gorska Polyana, Yambol Region, July 2024)

- **Fixture:** `data/replay/emsr738_fire.json` (7709.57 ha across 40 CEMS GRA polygons).
- **Overlap with `burgas_south.json`:** `False` (closed edges: 0, notes: `EMSR738 (Gorska Polyana, Yambol Region): 40 burnt-area polygons (7709.6 ha). | CEMS activation centroid in list metadata lies east of the actual Gorska Polyana AOI polygon. | no_overlap: fire perimeter does not overlap any mapped road edge, facility, or settlement in this network.`).
- **Interpretation:** CEMS list metadata puts the activation centroid east of the actual Gorska Polyana AOI (~26.80–27.03 E), so it falls ~35 km west of the `burgas_south.json` extract (`27.35–28.00 E`). The fire adapter correctly reports `no_overlap` instead of fabricating closures.

## Attribution
- © European Union, Copernicus Emergency Management Service
- © OpenStreetMap contributors (ODbL)
