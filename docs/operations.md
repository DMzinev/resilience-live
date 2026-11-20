# Експлоатация

## Локално стартиране

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt pytest
POLLING=0 OPERATOR_KEY=local-key .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8090
```

На Windows (PowerShell):

```powershell
py -m venv .venv
.venv\Scripts\pip install -r requirements.txt pytest
$env:POLLING = "0"; $env:OPERATOR_KEY = "local-key"
.venv\Scripts\uvicorn app.main:app --port 8090
```

Стъпка по стъпка за начинаещи, с разходка в интерфейса и често срещани проблеми: [README.md](../README.md). Ако портът е зает, сменете `--port`.

Сървърът **не изисква** пакетите от `scripts/requirements-gabrovo.txt`: те са само за преизчисляване на данните за Габрово.

## Тестове

```bash
.venv/bin/python -m pytest tests
```

Очаквани: 36 успешни теста (21 оригинални + 15 за Габрово). Последните изискват `pip install -r scripts/requirements-gabrovo.txt` и пакетираните файлове в `data/`; иначе се пропускат.

## Внедряване в Render

1. **New → Blueprint** и избор на хранилището; `render.yaml` създава безплатна уеб услуга и безплатен Postgres (Франкфурт).
2. Оставете включен **Auto-Deploy** за `main`. `.github/workflows/deploy.yml` пуска `pytest` при всеки push и вика `RENDER_DEPLOY_HOOK`, ако е зададен като secret.
3. `OPERATOR_KEY` се генерира автоматично — копира се от таба **Environment**.
4. Услугата сама се заявява на всеки 10 мин; резервно — променлива `PUBLIC_URL` за workflow `keep-alive`.
5. Безплатната Postgres база изтича 30 дни след създаване; ако е недостъпна, услугата работи в паметта.

## Бързо обновяване

`scripts/update_online.py` пуска тестове, изпраща `main` и задейства hook (от променлива или от `.render_hook`, който не се качва в git).

## Сигурност, хостинг и съхранение на данни

- **Проверено в конфигурацията:** `render.yaml` задава `region: frankfurt` за уеб услугата и безплатната база Postgres; външният LLM (`ANALYST_LLM_ENABLED`) е изключен по подразбиране.
- **Не е проверено (без твърдения за суверенитет или GDPR съответствие):** юрисдикцията на доставчика, подизпълнителите (subprocessors), местоположението на архивите (backups), трансферите на данни и трайността на безплатния Postgres не са проверени. Изборът на `region: frankfurt` не гарантира автоматично суверенитет на данните в ЕС или нормативно съответствие; безплатната база изтича след 30 дни и услугата преминава в нетрайна памет.
- **Записи, които могат да съдържат лични данни:**
  - `operator_actions`, `events` и `incidents.evidence` съхраняват свободен текст от полето `note` на оператори и описания от външни емисии;
  - `raw_payloads` пази изтеглените сурови отговори (`GET /v1/raw` е без автентикация; `_clean_url` премахва query параметрите от URL адреса);
  - временни речници в паметта за ограничаване на заявките пазят IP адреса на клиента за срока на прозореца/блокировката.
- **Обхват на `RAW_RETENTION_DAYS`:** `RAW_RETENTION_DAYS` (по подразбиране `30` дни чрез `Store.prune()`) изтрива стари записи от `raw_payloads` (и стари записи в `events` / приключени `incidents` след `max(RAW_RETENTION_DAYS, 30)` дни); не изтрива и не анонимизира записи в `operator_actions`, `operator_audit_chain`, `source_state` или `kv`.
- **Обратен прокси и ограничаване по IP (`FORWARDED_ALLOW_IPS`, `TRUSTED_PROXIES`):** `render.yaml` задава RFC1918/CGNAT CIDR диапазони (`127.0.0.1,10.0.0.0/8,100.64.0.0/10,172.16.0.0/12`). `TRUSTED_PROXIES` поддържа точни IP адреси и CIDR мрежи и избира най-десния недоверен хоп в `X-Forwarded-For`. Ако Render промени вътрешните си прокси диапазони извън тези CIDR мрежи, всички клиенти ще споделят един общ прокси IP (глобален лимит/блокировка) докато променливите не се обновят.
- Не качвайте `OPERATOR_KEY`, `GEMINI_API_KEY`, `EU_LLM_API_KEY` и `.render_hook` в git.
- `live.db` е в `.gitignore`.

## Самостоятелно внедряване в ЕС (Docker / EU VPS)

1. Използвайте [Dockerfile](../Dockerfile) и [compose.eu.yml](../compose.eu.yml) за стартиране с устойчив `postgres:16-alpine` том (без 30-дневно изтичане) и конфигурирани `ALLOWED_ORIGINS`, `TRUSTED_PROXIES`, `TILE_URL` и по избор `EU_LLM_BASE_URL`.
2. Статичният Leaflet 1.9.4 е пакетиран локално в `app/static/vendor/leaflet/` (без заявки към външен CDN); всяко операторско действие в `operator_audit_chain` се свързва с SHA-256 верига и може да се проверява чрез `Store.verify_audit_chain()` (`database.audit_chain_ok` в `/v1/health`).
