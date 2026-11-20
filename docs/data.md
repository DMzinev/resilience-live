# Данни

Термините (OSM, PBF, растер, EPSG, буфер и др.) са обяснени в [glossary.md](glossary.md). Всички файлове в `data/` са текстов JSON.

## Пакетирани извадки (`data/`)

Изградени от Geofabrik `bulgaria-latest.osm.pbf` със `scripts/build_from_pbf.py`.

| Файл | Съдържание |
|---|---|
| `burgas_south.json` | пътища `unclassified` и нагоре; 1854 възела, 2219 ребра, 74 преминавания, 35 места, 17 болници, 397 услуги |
| `burgas_south_rezovo.json` | разширение към Резово (41,97–42,52 N; 27,35–28,05 E) |
| `burgas_south_4x4_tracks.json` | вариант с черни пътища за 4×4 (10 км/ч) |
| `burgas_south_all_roads.json` | всички проходими пътища |
| `emsr738_yambol_burgas.json` | Ямбол–Болярово–Бургас: 2794 възела, 3280 ребра, 517 услуги; EMSR738 с продължителност 72 ч (24–192 ч); население по преброяване 2021 (НСИ) за Болярово |
| `replay/emsr738_fire.json` | изгорена площ от CEMS EMSR738 |
| `gabrovo.json` | Габрово (вкл. Трявна, Дряново; 42,62–43,10 N; 25,00–25,65 E): 12 424 възела, 15 951 ребра, 376 преминавания, 364 места, 17 болници, 542 услуги; население от OSM/Wikidata (за 34 места липсва) |
| `gabrovo_nach.json` | NACH по сегменти (15 939 сегмента) — изход на `scripts/nach.py` |
| `replay/gabrovo_flood_rp100.json` | JRC/EFAS RP100, 840 полигона по дълбочина — **моделиран сценарий, не наблюдение** |
| `gabrovo_priority.json` | ред на ремонтите, оценка F, крива на вредата, чувствителност |

Три варианта на пътната пълнота (стандартни превозни средства, 4×4 писти, всички пътища) позволяват сравнение на горна/долна граница при изолацията (напр. 2485 изолирани при стандартни превозни средства).

## Структура на ребро

`a`, `b` (възли), `km`, `min`, `oneway`, `road`, `bridge`, `shape`.

## Скриптове (`scripts/`)

- `build_from_pbf.py` — изгражда извадките от OSM;
- `backtest.py` — обратен тест на наводнение при Царево и EMSR738 (виж [backtest.md](backtest.md));
- `update_online.py` — пуска тестове, изпраща `main` и задейства Render hook;
- Габрово (зависимости: `requirements-gabrovo.txt`; големите входове — `bulgaria-latest.osm.pbf` и растера JRC — остават извън хранилището): `build_gabrovo.py` → `nach.py` → `build_gabrovo_flood.py` → `repair_priority.py`. Подробно: [gabrovo-nach-repair.md](gabrovo-nach-repair.md).

## Лицензи

- OpenStreetMap — ODbL, © сътрудници на OpenStreetMap;
- Copernicus EMS — © Европейски съюз;
- JRC/EFAS European river flood hazard map RP100 — CC BY 4.0;
- код — MIT.

## Съхранение на живите записи и граници на проверка

- В базата данни (`app/store.py`) `raw_payloads` съхранява сурови отговори от външни източници (`_clean_url` премахва query параметрите). Таблиците `operator_actions`, `events` и `incidents` съдържат операторски бележки (`note`), в които не бива да се въвеждат лични данни.
- `RAW_RETENTION_DAYS` (по подразбиране `30` дни) премахва записи **само** от `raw_payloads` и **не** обхваща `operator_actions`, `events`, `incidents`, `source_state` или `kv`.
- `render.yaml` посочва регион Франкфурт (`region: frankfurt`), но юрисдикцията на доставчика, подизпълнителите, резервните копия, трансферите и трайността на безплатния Postgres **не са проверени**; не се правят твърдения за суверенитет в ЕС или GDPR съответствие. Подробно в [operations.md](operations.md).
