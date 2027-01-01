# module-autodev

Модуль **neurocad-dev**: Авторазвитие — Задачи для AI-модуля: генерация, ревью, внедрение.

## Установка в проект

Папка модуля живёт в `app/core/autodev`. В проекте подключён как git submodule:

```bash
git submodule add https://github.com/neurocad-dev/module-autodev.git app/core/autodev
```

Требуется библиотека `neurocad-dev` и пакет `aai_core` (neurocad-dev/neurocad-aai-core).

## Версия

Версия — `version` в `package.json` (и `VERSION` в `module.py`, синхронизируется
`neurocad-dev module version autodev --set X.Y.Z`). Релиз — git-тег `vX.Y.Z`.
