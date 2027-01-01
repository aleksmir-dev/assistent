# module-help

Модуль **neurocad-dev**: База знаний — Поиск ответов по статьям блога (FTS5-индекс).

## Установка в проект

Папка модуля живёт в `app/core/help`. В проекте подключён как git submodule:

```bash
git submodule add https://github.com/neurocad-dev/module-help.git app/core/help
```

Требуется библиотека `neurocad-dev` и пакет `aai_core` (neurocad-dev/neurocad-aai-core).

## Версия

Версия — `version` в `package.json` (и `VERSION` в `module.py`, синхронизируется
`neurocad-dev module version help --set X.Y.Z`). Релиз — git-тег `vX.Y.Z`.
