# module-mail

Модуль **neurocad-dev**: Почта — IMAP-клиент: папки, письма, поиск, ответы.

## Установка в проект

Папка модуля живёт в `app/core/mail`. В проекте подключён как git submodule:

```bash
git submodule add https://github.com/neurocad-dev/module-mail.git app/core/mail
```

Требуется библиотека `neurocad-dev` и пакет `aai_core` (neurocad-dev/neurocad-aai-core).

## Версия

Версия — `version` в `package.json` (и `VERSION` в `module.py`, синхронизируется
`neurocad-dev module version mail --set X.Y.Z`). Релиз — git-тег `vX.Y.Z`.
