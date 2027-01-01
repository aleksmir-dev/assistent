# module-impersonate

Модуль **neurocad-dev**: Просмотр под клиентом — Вход администратора под клиентом для чтения переписки.

## Установка в проект

Папка модуля живёт в `app/core/impersonate`. В проекте подключён как git submodule:

```bash
git submodule add https://github.com/neurocad-dev/module-impersonate.git app/core/impersonate
```

Требуется библиотека `neurocad-dev` и пакет `aai_core` (neurocad-dev/neurocad-aai-core).

## Версия

Версия — `version` в `package.json` (и `VERSION` в `module.py`, синхронизируется
`neurocad-dev module version impersonate --set X.Y.Z`). Релиз — git-тег `vX.Y.Z`.
