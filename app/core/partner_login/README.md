# module-partner-login

Модуль **neurocad-dev**: Вход через партнёров — вход на сайт через Яндекс, VK ID, Сбер ID, Mail.ru, MAX.

Вынесен из библиотеки neurocad-dev (раньше — `neurocad_dev/back/social`): библиотека
оставила себе только реестр методов входа (`neurocad_dev.back.auth.providers`),
а провайдеры и их настройки живут здесь.

- `/api/partner_login/start/{provider}?next=…` — начать OAuth-вход
- `/api/partner_login/callback/{provider}` — возврат от провайдера
- `/api/partner_login/max/token` — MAX mini app: `initData` → сессия
- Настройки — `SETTINGS` модуля: «Настройки» модуля (`/module/partner_login/settings`),
  ключи в `nc_settings`: `module.partner_login.<provider>_<field>`.

## Установка в проект

```bash
git submodule add https://github.com/neurocad-dev/module-partner-login.git app/core/partner_login
```

Требуется библиотека `neurocad-dev`.
