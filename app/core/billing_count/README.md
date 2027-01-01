# module-billing-count

Модуль **neurocad-dev**: Личный счёт — Баланс, история операций, пополнения, списания за услуги.

## Установка в проект

Папка модуля живёт в `app/core/billing_count`. В проекте подключён как git submodule:

```bash
git submodule add https://github.com/neurocad-dev/module-billing-count.git app/core/billing_count
```

Требуется библиотека `neurocad-dev` и пакет `billing_core` (neurocad-dev/neurocad-aai-core).

## Версия

Версия — `version` в `package.json` (и `VERSION` в `module.py`, синхронизируется
`neurocad-dev module version count --set X.Y.Z`). Релиз — git-тег `vX.Y.Z`.
