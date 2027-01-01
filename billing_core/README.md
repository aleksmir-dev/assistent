# neurocad-aai-core (billing_core)

Общий фундамент внешних модулей нейрокад-проектов: то, что нужно нескольким
модулям, но не входит в библиотеку `neurocad-dev`.

Что внутри:
- `models.py` — таблицы `aai_*` (профиль клиента, платежи, кошелёк, промокоды,
  события, визиты, блог, рассылка и т.д.);
- `deps.py` — зависимости FastAPI: сессия БД, текущий пользователь/админ, профиль;
- `helpers.py` — время, JSON, шифрование секретов (Fernet над SECRET_KEY);
- `llm.py` — клиент DeepSeek (chat / parse_json), ключ из SettingsStore;
- `gifts.py` — подарочный Pro и автопродление с личного счёта;
- `background.py` — фоновые задачи (уборка гостей, конвейер статей, почта);
- `health.py` — `/api/health` (версия, uptime, БД).

Подключение в проект (без pip): папка `billing_core/` в корне проекта или путь
в `PYTHONPATH`; модули импортируют `from billing_core.models import ...`.

```python
# main.py проекта
from app.core._aai_health import ...
from billing_core.background import start_background
```
