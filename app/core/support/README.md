# module-support

Модуль **neurocad-dev**: Техподдержка — Чат поддержки для клиентов и гостей, лента обращений для владельца.

## Установка в проект

Папка модуля живёт в `app/core/support`. В проекте подключён как git submodule:

```bash
git submodule add https://github.com/neurocad-dev/module-support.git app/core/support
```

Требуется библиотека `neurocad-dev` и пакет `aai_core` (neurocad-dev/neurocad-aai-core).

## Версия

Версия — `version` в `package.json` (и `VERSION` в `module.py`, синхронизируется
`neurocad-dev module version support --set X.Y.Z`). Релиз — git-тег `vX.Y.Z`.
