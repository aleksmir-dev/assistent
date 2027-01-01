# module-partners

Модуль **neurocad-dev**: Партнёрская программа — Реферальные коды, два уровня начислений, выплаты.

## Установка в проект

Папка модуля живёт в `app/core/partners`. В проекте подключён как git submodule:

```bash
git submodule add https://github.com/neurocad-dev/module-partners.git app/core/partners
```

Требуется библиотека `neurocad-dev` и пакет `aai_core` (neurocad-dev/neurocad-aai-core).

## Версия

Версия — `version` в `package.json` (и `VERSION` в `module.py`, синхронизируется
`neurocad-dev module version partners --set X.Y.Z`). Релиз — git-тег `vX.Y.Z`.
