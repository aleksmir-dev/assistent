# module-agents

Модуль **neurocad-dev**: Агенты — Сводка агентной системы: задачи, план, лента событий.

## Установка в проект

Папка модуля живёт в `app/core/agents`. В проекте подключён как git submodule:

```bash
git submodule add https://github.com/neurocad-dev/module-agents.git app/core/agents
```

Требуется библиотека `neurocad-dev` и пакет `aai_core` (neurocad-dev/neurocad-aai-core).

## Версия

Версия — `version` в `package.json` (и `VERSION` в `module.py`, синхронизируется
`neurocad-dev module version agents --set X.Y.Z`). Релиз — git-тег `vX.Y.Z`.
