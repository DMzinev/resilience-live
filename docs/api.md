# API v1

Интерактивна документация при работещ сървър: `/docs`. Изчислителните заявки (`/v1/scenario`, `/v1/costs/*`, `/v1/analyst/explain`, `/v1/hazards/{id}/footprint`, `/v1/galileo/cap/*`) са ограничени до 30 на минута от един адрес.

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
| `POST /v1/costs/compare` | условно сравнение Път А / Път Б (казус Царево по подразбиране или `region` + `crossing_a` + `crossing_b`) |
| `POST /v1/analyst/explain` | валидирана справка на аналитика |
| `GET /v1/galileo/cap/{crossing}` | макет на CAP 1.2 за сценарий „какво ако“ (`status=Test`, `certainty=Possible`) |
| `GET /` | конзола; `GET /robots.txt` |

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
