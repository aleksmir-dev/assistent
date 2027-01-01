# module-crm

Модуль **neurocad-dev**: CRM — Клиенты: тариф Pro, блокировка, заметки, события, чаты.

## Установка в проект

Папка модуля живёт в `app/core/crm`. В проекте подключён как git submodule:

```bash
git submodule add https://github.com/neurocad-dev/module-crm.git app/core/crm
```

Требуется библиотека `neurocad-dev` и пакет `aai_core` (neurocad-dev/neurocad-aai-core).

## Версия

Версия — `version` в `package.json` (и `VERSION` в `module.py`, синхронизируется
`neurocad-dev module version crm --set X.Y.Z`). Релиз — git-тег `vX.Y.Z`.
