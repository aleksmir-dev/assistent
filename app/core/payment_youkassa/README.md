# module-payments

Модуль **neurocad-dev**: Платежи — Приём оплаты Pro, вебхуки, ручное подтверждение.

## Установка в проект

Папка модуля живёт в `app/core/payments`. В проекте подключён как git submodule:

```bash
git submodule add https://github.com/neurocad-dev/module-payments.git app/core/payments
```

Требуется библиотека `neurocad-dev` и пакет `billing_core` (neurocad-dev/neurocad-aai-core).

## Версия

Версия — `version` в `package.json` (и `VERSION` в `module.py`, синхронизируется
`neurocad-dev module version payments --set X.Y.Z`). Релиз — git-тег `vX.Y.Z`.
