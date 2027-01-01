# module-admin

Модуль **neurocad-dev**: Администрирование — Пользователи, промокоды, расходы токенов.

## Установка в проект

Папка модуля живёт в `app/core/admin`. В проекте подключён как git submodule:

```bash
git submodule add https://github.com/neurocad-dev/module-admin.git app/core/admin
```

Требуется библиотека `neurocad-dev` и пакет `aai_core` (neurocad-dev/neurocad-aai-core).

## Версия

Версия — `version` в `package.json` (и `VERSION` в `module.py`, синхронизируется
`neurocad-dev module version admin --set X.Y.Z`). Релиз — git-тег `vX.Y.Z`.
