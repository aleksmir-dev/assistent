# module-nalog

Модуль **neurocad-dev**: Чеки «Мой налог» — Регистрация доходов самозанятого и чеки ФНС.

## Установка в проект

Папка модуля живёт в `app/core/nalog`. В проекте подключён как git submodule:

```bash
git submodule add https://github.com/neurocad-dev/module-nalog.git app/core/nalog
```

Требуется библиотека `neurocad-dev` и пакет `billing_core` (neurocad-dev/neurocad-aai-core).

## Версия

Версия — `version` в `package.json` (и `VERSION` в `module.py`, синхронизируется
`neurocad-dev module version nalog --set X.Y.Z`). Релиз — git-тег `vX.Y.Z`.
