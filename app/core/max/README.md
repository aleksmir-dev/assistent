# module-max

Модуль **neurocad-dev**: Бот MAX — Вебхук бота MAX, вход через MAX, статус и рассылка.

## Установка в проект

Папка модуля живёт в `app/core/max`. В проекте подключён как git submodule:

```bash
git submodule add https://github.com/neurocad-dev/module-max.git app/core/max
```

Требуется библиотека `neurocad-dev` и пакет `aai_core` (neurocad-dev/neurocad-aai-core).

## Версия

Версия — `version` в `package.json` (и `VERSION` в `module.py`, синхронизируется
`neurocad-dev module version max --set X.Y.Z`). Релиз — git-тег `vX.Y.Z`.
