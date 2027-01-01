# assistent

**assistent** — бесплатная библиотека ИИ-ассистента для Python (MIT).
Содержит модули платформы assistent-ai.ru для фреймворка
[neurocad-dev](https://pypi.org/project/neurocad-dev/).

## Состав

- `assistent/` — пакет библиотеки (версия, API);
- `app/core/*` — модули платформы (ассистент, CRM, биллинг, аналитика,
  поддержка, статьи и др.); подключаются через `create_app(auto_discover="app.core")`;
- `aai_core/`, `billing_core/` — общие ядра (кошелёк, учёт, события, цены).

Модули содержат и бэкенд (Python), и свои экраны (`front/entry.tsx`),
которые собираются в оболочку проекта.

## Установка

```bash
pip install assistent
```

## Использование

```python
import assistent

print(assistent.__version__)
```

Модули подключаются сайтом на neurocad-dev:

```python
from neurocad_dev.back import create_app

app = create_app(auto_discover="app.core", frontend="ui_dist", starter=True)
```

## Лицензия

MIT — см. [LICENSE](LICENSE).
