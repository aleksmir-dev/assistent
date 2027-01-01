# module-billing

Модуль **neurocad-dev**: billing — ядро учёта: кошелёк, журнал проводок (начисления/списания), промокоды (пополнение 500 ₽), прайс-данные. Ассистент-специфика (цены DeepSeek, лимиты чата) — в модуле `assistent-billing`.

## Установка в проект

Папка модуля живёт в `app/core/billing_reg`. В проекте подключён как git submodule:

```bash
git submodule add https://github.com/neurocad-dev/module-billing.git app/core/billing_reg
```

Требуется библиотека `neurocad-dev` и пакет `billing_core` (neurocad-dev/neurocad-aai-core).

## Версия

Версия — `version` в `package.json` (и `VERSION` в `module.py`, синхронизируется
`neurocad-dev module version billing --set X.Y.Z`). Релиз — git-тег `vX.Y.Z`.
