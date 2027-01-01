# module-assistent

Модуль **neurocad-dev**: «Ассистент» — полноэкранный чат assistent-ai.ru
(сайдбар со списком диалогов, приветствие «Здравствуйте! Я ваш персональный
ассистент. Чем займёмся сегодня?», поле ввода, история, потоковый ответ).

## Экран

`/assistent` — `front/entry.tsx` регистрирует экран модуля через
`defineModule` и рисует `FullChatScreen` из библиотеки (`@neurocad/module-entry`):
порт чата assistent-ai.ru, общий стор с правым доком оболочки. Поэтому
сообщение, отправленное в чате посадочной (док справа), и ответ модели сразу
видны в полноэкранном чате.

Пока экран открыт, правый док (`ChatDock`) скрыт, кнопка «Чат» в шапке не
показывается: чат уже занимает экран.

## API

```
GET /api/assistent/info — {module, title, version, ui_path, description}
```

## Установка в проект

Папка модуля живёт в `app/core/assistent`. В проекте подключён как git submodule:

```bash
git submodule add https://github.com/neurocad-dev/module-assistent.git app/core/assistent
```

Требуется библиотека `neurocad-dev` (с `FullChatScreen` в `@neurocad/module-entry`).

## Версия

Версия — `version` в `package.json` (и `VERSION` в `module.py`, синхронизируется
`neurocad-dev module version assistent --set X.Y.Z`). Релиз — git-тег `vX.Y.Z`.
