# API v1

Интерактивна документация при работещ сървър: `/docs`. Изчислителните заявки (`/v1/scenario`, `/v1/costs/*`, `/v1/calibrate/traffic`, `/v1/analyst/explain`, `/v1/hazards/{id}/footprint`, `/v1/galileo/cap/*`) са ограничени до 30 на минута от един адрес.

| Метод и път | Предназначение |
|---|---|
| `GET /v1/health` | проверка на състоянието |
| `GET /v1/network` | пътна мрежа по `?region=` (`burgas_south`, `burgas_south_rezovo`, `burgas_south_4x4_tracks`, `burgas_south_all_roads`, `emsr738`, `gabrovo`); поддържа ETag; 404 за непознат регион; първата заявка за `gabrovo` отнема няколко секунди |
| `GET /v1/priority` | ред на ремонтите и оценка F по `?region=gabrovo`; 404 за непознат регион или без `data/<регион>_priority.json` |
| `GET /v1/situation` | текуща моментна картина |
| `GET /v1/stream` | SSE поток от промени |
| `GET /v1/sources` | състояние на източниците |
| `GET /v1/incidents` | инциденти |
| `GET /v1/signals` | сигнали (доказателства) |
| `GET /v1/events` | журнал на събитията |
| `GET /v1/raw`, `GET /v1/raw/{payload_id}` | архив на суровите отговори |
| `POST /v1/reports` | доклад на оператор; изисква `X-Operator-Key`; `persisted: false` означава, че базата е недостъпна и действието е само в паметта |
| `POST /v1/scenario` | „какво ако“ за 1–20 преминавания в `burgas_south`, напр. `{"crossings":["X045"]}` |
| `POST /v1/admin/poll/{slug}` | принудително запитване; изисква ключ |
| `GET /v1/assumptions` | регистър на допусканията с произход |
| `GET /v1/hazards` | живи инциденти и пакетирани реплей събития |
| `GET /v1/hazards/{event_id}/footprint` | `HazardFootprint` (затворени ребра, обекти, пропуски) |
| `POST /v1/costs/scenario` | разходи C1–C6 + картов слой с диапазон P10–P90; `crossings` са ID от `burgas_south` за вариантите `burgas_south_*` и собствени ID за `gabrovo` и `emsr738` |
| `POST /v1/calibrate/traffic` | калибриране на гравитационния параметър `beta` по leave-one-out крос-валидация и IPF напасване за 2–20 прехода с броене |
| `POST /v1/hazards/upload` | сечение на качен GeoJSON полигон с пътната мрежа + C1–C6, `closure_confirmations` и по избор `include_brief` |
| `POST /v1/costs/compare` | условно сравнение Път А / Път Б (казус Царево по подразбиране или `region` + `crossing_a` + `crossing_b`); `comparison.decision_criteria` дава отделно евро без изолация и човеко-дни изолация, Парето набор и праг на стойността на изолацията |
| `POST /v1/repair/plan` | много-екипен и бюджетен план за ремонти по регион (вкл. болничен филтър и тегла B/C/A) |
| `POST /v1/voi/rank` | подреждане на до 20 прехода по очаквана стойност на пълната информация (VOI / EVPI) за теренна инспекция |
| `POST /v1/review/package` | детерминиран пакет за независима проверка (входове, резултат, SHA-256, списък за проверка и HMAC печат при `REVIEW_SEAL_KEY`) |
| `POST /v1/review/verify` | повторно изпълнение и проверка на `review/package` (валидност на SHA-256, решенията и печата) |
| `POST /v1/analyst/explain` | валидирана справка на аналитика |
| `GET /v1/galileo/cap/{crossing}` | макет на CAP 1.2 за сценарий „какво ако“ (`status=Test`, `certainty=Possible`) |
| `GET /` | конзола; `GET /robots.txt` |

`POST /v1/costs/compare` keeps the monetary and non-monetary criteria independent:
`science_indirect_breakdown.non_isolation_eur` sums time, fuel/VOC, CO2, relief logistics and bypass
setup without requiring an isolation price. Sending `daily_isolation_eur_per_person: null` therefore
leaves `comparison.decision_criteria` usable when its own inputs are known, while the comprehensive
objective remains `insufficient_data`. A trade-off's `preferred_at_assumed_rate` is null when no rate
was provided. Legacy `hospital_constraint_breached` is an any-isolation warning, not a filter:
true/false when population and duration are known, null otherwise.
The S1 CSV includes these criteria, actual settlement schedules, full cost components, run manifest,
parameters and limitations; unknown values are exported as `Unknown`, not zero.
Each option's `timeline` is the daily cumulative comprehensive cost under its one-crew schedule, and
`permanent_repairs_complete_day` is when both permanent repairs finish (null for no action, which stops
at the model horizon). The bypass option's bypass carries Road B traffic from `hospital_cut_days` until
that day, so its timeline is longer than A+B. CSV Table 6 exports these schedules and daily values.
Every option has `available`. Dynamic `region` comparisons have no evaluated interim bypass track, so
Option 3 keeps its position with `available: false`, null schedule/cost/warning/Monte Carlo fields,
empty `timeline`, and null `cost_of_delay.road_b_bypass_24h` values; it is excluded from rankings and
decision criteria. A zero there would wrongly imply a free bypass.

`POST /v1/costs/scenario` reports population coverage alongside its existing
C2/C3/C5 values. C2's `life_critical_partial` marks missing populations in the
base access estimate; `sensitivity_partial` marks missing populations that may
affect the assumed-speed sensitivity range. Each service tier lists excluded
settlements in `unknown_access_population_settlements` (access) and
`unknown_population_settlements` (isolation). C5's
`unknown_population_places` identifies exclusions. Its legacy
`population_displaced` field is modelled population at settlement points in or
near the buffered footprint, **not verified evacuation or displacement**.
Partial figures and their ranges cover only the known subset.
Optional `draws` (0–2000, default 250) and `seed` (signed 32-bit integer, default
42) control the existing assumption-sensitivity simulation. Zero draws leaves
base estimates available without sensitivity ranges. Both values are included in
the scenario cache key and run fingerprint.

`top_settlements` now uses the same life-critical facilities, facility closures
and road closures as C2/C3. Each row identifies `service_tier`,
`service_before_min`, `service_after_min` and `loses_access`; reachable destinations
also have `service_after_name`. Legacy `hospital_*` time/name keys remain aliases
for compatibility and can refer to a non-hospital facility in the life-critical
tier. These are modelled routes, not a guarantee of medical capability or capacity.
Missing population and duration remain null. The list is capped at ten; it is not
a complete count of affected settlements.

Each modelled tier in `components.C2_access_loss.tiers` also lists every
settlement that crosses that tier's access threshold in `threshold_crossings`:
`name`, `population` (null when unknown), `status` (`detour` or `isolated`),
`before_min`, `after_min`, `delta_min` and `after_facility`. Rows are ordered
smallest travel-time change first, isolated rows last. A tier without mapped
facilities reports `threshold_crossings: null` (unknown), not an empty list.

When C1 uses the OD model, `components.C1_detour_delay.od.coverage` reports
`node_limit`, `modelled_places`, `populated_places`, `modelled_population`,
`known_population`, `population_share`, `unknown_population_places`,
`place_pairs`, `place_pairs_with_baseline_path`, `excluded_places_unconnected`,
`excluded_places_affected` (rows: `name`, `population`, `status`,
`before_min`, `after_min`, `delta_min` to the nearest modelled place) and
`excluded_population_affected`. Omitted settlements' trips are not in C1.

With `traffic_mode: "road_class_default"`, `components.C1_detour_delay.road_class_crossing_traffic`
maps each closed crossing to the assumed vehicles/day for its road class; these
anchor the OD baseline like supplied `crossing_traffic`. Closed crossings that
no modelled place-to-place trip uses are listed in
`od.road_class_off_od_crossings`, left out, and make C1 `partial_traffic`.
`daily_journeys` keeps the largest default among the closed roads.

Every scenario response carries a top-level `closure_evidence` object:
`basis` (`closure_record`, `observed_hazard`, `early_warning`,
`hazard_footprint`, `analyst_selected` or `unspecified`), overall `class`,
`source`, `confidence`, `event_id`, `crossings` (rows: `id`, `name`, `road`,
`class`, plus `position` and `distance_m` for a mapped hazard extent), `counts`
per class (`observed`, `derived`, `assumed`), `assumed_crossings` and an
English/Bulgarian `note`. A mapped extent also reports `buffer_m`,
`edges_inside`, `edges_buffer_only`, `facilities_closed` and
`settlements_in_footprint`; a live incident adds `incident` with its rule and up
to 10 evidence entries. The run manifest records the basis in
`inputs.footprint.closure_basis`.

When some closures are assumed, `closure_evidence.evidence_only` compares the
base values with the same scenario restricted to the evidence: `method`
(`zero_buffer`: the mapped extent rerun with no safety buffer, with
`buffer_m_removed`; `no_closure`: no closure is observed or derived, so every
value is zero), an English/Bulgarian `note`, and `metrics` rows (`key`,
`label`, `label_bg`, `full`, `evidence_only`, `assumed_share`, `comparable`)
for C1 person-hours, C3 isolated residents and people × hours, C2 residents
losing life-critical access, C4 facilities closed and facility-hours, and C5
residents in the footprint. `assumed_share` is `1 − evidence_only / full`, and
is `null` when the full value is zero or unknown, or when the evidence-only
value is higher (fewer closures can turn isolation into detour delay). Analyst
crossing lists and scenarios with no assumed closures carry no
`evidence_only`. Uploaded footprints (`/v1/hazards/upload`) with a buffer get
the same zero-buffer rerun.

`POST /v1/costs/scenario` (and `POST /v1/hazards/upload`, which also accepts `include_brief`) accept up to 20 `closure_confirmations` (rows:
`crossing`, `status` `closed` or `open`, `source` 3–300 characters, `owner`
2–120 characters, optional `observed_at` ISO 8601 with a time zone, stored in
UTC). IDs are the scenario region's own crossing IDs. `closed` makes the
crossing observed (and closes it if the scenario did not); `open` removes its
closure. Confirmed rows gain `confirmation` (`source`, `owner`, `observed_at`)
and, if the class changed, `class_without_confirmation`; `closure_evidence`
gains `confirmations` and `reopened`. With confirmations, an analyst list with
remaining assumed crossings gets `evidence_only.method = assumed_open` (only
the assumed crossings reopened), and the zero-buffer rerun keeps the reported
closures. An unknown or repeated crossing, a blank source or owner, or a time
without a time zone returns 422. The confirmations are part of the cache key,
the run fingerprint and review packages.

The S1 `map_overlay.interim_route` also excludes closed life-critical facilities.
A destination at the settlement's graph node has zero travel time and may have
no polyline coordinates. The alternative 4x4 reference network is evaluated only
for crossing-only scenarios: polygon and facility closures cannot be transferred
by crossing IDs alone. `interim_route_note` explains when that alternative was
not evaluated; absence of a route is not evidence that every network variant is
disconnected.

Replay caches track the SHA-256 digest of the source file, so content changes
invalidate results even when its size and modification time are unchanged.
Cached nested outputs are copied on storage and retrieval. Analyst cache keys
also include the selected provider configuration; external LLM processing
remains opt-in.

`POST /v1/costs/scenario` accepts an optional boolean `calibrate_counts`
(default `false`). When `true` alongside `crossing_traffic` (or
`traffic_mode: "road_class_default"`), OD pair flows traversing counted
crossings are scaled via multiplicative Iterative Proportional Fitting (Furness
projection) on the fixed no-closure baseline, surfacing convergence and residual
diagnostics in `components.C1_detour_delay.od.ipf_calibration`. Existing default
(`calibrate_counts: false`) flows and `run_id` hashes are unchanged.

`POST /v1/calibrate/traffic` accepts `{"region": "burgas_south", "crossing_traffic": {...}}`
with 2 to 20 crossing counts (each in `0..200000` vehicles/day; `burgas_south`
IDs are mapped automatically onto `burgas_south_*` variants). It evaluates
leave-one-out traffic validation over the 17-point grid `[0.02, ..., 0.10]` and
returns `default_beta`, `best_beta`, `default_beta_mape_pct`,
`best_beta_mape_pct`, `improvement_pct_points`, `ipf_feasible`,
`ipf_converged`, `ipf_max_abs_residual`, `loo_rows`, `ipf_residuals`, `grid`,
`low_power_warning` (`true` when fewer than 3 crossings have baseline OD paths),
and bilingual caveats (`caveat_en`, `caveat_bg`).

Both `POST /v1/costs/scenario` and `POST /v1/costs/compare` return a top-level
`evidence_ledger` summarizing `counts` (`observed`, `derived`, `assumed`,
`unknown`), `closure_shares`, and up to three sensitivity-ranked bilingual
`top_leverage_actions` (`priority`, `title_en`, `title_bg`, `detail_en`,
`detail_bg`).

`POST /v1/repair/plan` schedules funded units across `crews` (`1..10`) with
optional `budget_eur`, `hospitals_first`, and `(weight_b, weight_c, weight_a)`.
Alongside `sequence` and `harm_curve`, `totals` reports the Bruneau (2003)
step-function resilience-loss integral `integrated_harm_days`, the single-crew
baseline `single_crew_integrated_harm_days` over the funded subset,
`resilience_gain_pct`, and `residual_unfunded_harm_share`.

`POST /v1/voi/rank` returns up to 20 ranked crossings (`recommendations`) plus
top-level `uncertainty_proxy_basis`, `prior_basis_note`, `caveat_en`, and
`caveat_bg`. Each recommendation row includes `evpi_eur` (`p*(1-p)*H`),
`evpi_symmetric_action_eur` (`0.5*min(p, 1-p)*H` at action cost `c=0.5*H`),
`traffic_assumed_veh_day`, `traffic_basis` (`road_class_default_assumed` or
`not_applicable_severed`), and `hospital_access_loss_only_people`.

## Пример

```bash
curl -s -X POST http://127.0.0.1:8090/v1/scenario \
  -H 'Content-Type: application/json' -d '{"crossings":["X045"]}'
```

При проверка с `POLLING=0` отговорът за `X045` показва 2415 откъснати и `detour_min: null` (липсват данни за трафик).

### Ред на ремонтите за Габрово

```bash
curl -s "http://127.0.0.1:8090/v1/priority?region=gabrovo" | head -c 600
```

Главни ключове в отговора: `totals` (обобщение), `sequence` (редът на ремонтите), `units` (участъци с геометрия), `curve` (остатъчна вреда по дни), `exact_check` (сравнение на greedy с точния ред за топ 8), `hazard` (слой на наводнението с етикет „Modelled“), `assumptions` и `limitations`. Файлът е предизчислен офлайн; сървърът само го връща. За `burgas_south` отговорът е `404`.

## Операторски достъп

```bash
curl -X POST http://127.0.0.1:8090/v1/reports \
  -H 'X-Operator-Key: local-key' -H 'Content-Type: application/json' \
  -d '{...}'   # схемата е в /docs
```
