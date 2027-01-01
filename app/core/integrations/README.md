# module-integrations

Модуль **neurocad-dev**: Интеграции — OAuth, платёжные провайдеры, чеки — настройки и журналы.

## Установка в проект

Папка модуля живёт в `app/core/integrations`. В проекте подключён как git submodule:

```bash
git submodule add https://github.com/neurocad-dev/module-integrations.git app/core/integrations
```

Требуется библиотека `neurocad-dev` и пакет `aai_core` (neurocad-dev/neurocad-aai-core).

## Версия

Версия — `version` в `package.json` (и `VERSION` в `module.py`, синхронизируется
`neurocad-dev module version integrations --set X.Y.Z`). Релиз — git-тег `vX.Y.Z`.
