# module-analytics

Модуль **neurocad-dev**: Веб-аналитика — сбор визитов (UTM, источники, устройства, гео) и дашборд для админ-панели.

## Установка в проект

Папка модуля живёт в `app/core/analytics`. В проекте подключён как git submodule:

```bash
git submodule add https://github.com/neurocad-dev/module-analytics.git app/core/analytics
```

Требуется библиотека `neurocad-dev` и пакет `aai_core` (neurocad-dev/neurocad-aai-core).

## Версия

Версия модуля — `version` в `package.json` (и `VERSION` в `module.py`, синхронизируется
`neurocad-dev module version analytics --set X.Y.Z`). Релиз — git-тег `vX.Y.Z`.
