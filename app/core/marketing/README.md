# module-marketing

Модуль **neurocad-dev**: Маркетинг — План запуска, чек-лист задач, лиды и затраты.

## Установка в проект

Папка модуля живёт в `app/core/marketing`. В проекте подключён как git submodule:

```bash
git submodule add https://github.com/neurocad-dev/module-marketing.git app/core/marketing
```

Требуется библиотека `neurocad-dev` и пакет `aai_core` (neurocad-dev/neurocad-aai-core).

## Версия

Версия — `version` в `package.json` (и `VERSION` в `module.py`, синхронизируется
`neurocad-dev module version marketing --set X.Y.Z`). Релиз — git-тег `vX.Y.Z`.
