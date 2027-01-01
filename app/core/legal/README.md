# module-legal

Модуль **neurocad-dev**: Документы — Политика конфиденциальности, правила использования, реквизиты.

## Установка в проект

Папка модуля живёт в `app/core/legal`. В проекте подключён как git submodule:

```bash
git submodule add https://github.com/neurocad-dev/module-legal.git app/core/legal
```

Требуется библиотека `neurocad-dev` и пакет `aai_core` (neurocad-dev/neurocad-aai-core).

## Версия

Версия — `version` в `package.json` (и `VERSION` в `module.py`, синхронизируется
`neurocad-dev module version legal --set X.Y.Z`). Релиз — git-тег `vX.Y.Z`.
