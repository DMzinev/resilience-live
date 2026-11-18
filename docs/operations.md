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

## Сигурност

- Не качвайте `OPERATOR_KEY`, `GEMINI_API_KEY` и `.render_hook` в git.
- `live.db` е в `.gitignore`.
