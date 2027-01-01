# app/core/assistent/module.py
#
# Модуль «Ассистент» (assistent-ai.ru): полноэкранный чат assistent-ai.ru —
# сайдбар со списком диалогов, приветствие, поле ввода, история, стрим.
#
#   GET /api/assistent/info — кто я: название, версия, домашняя страница чата
#
# Экран модуля — /assistent: его рисует front/entry.tsx через FullChatScreen
# из библиотеки (@neurocad/module-entry). Чат — общий стор оболочки
# (порт assistent-ai.ru), поэтому сообщение, отправленное в чате посадочной
# (док справа), сразу видно и здесь.
#
# Бизнес-логика проекта (тарифы/лимиты, подарок, чек, письмо) живёт в
# модулях billing / payments / nalog; этот модуль — экран-приложение чата.

from __future__ import annotations

from fastapi import APIRouter

MODULE_NAME = "assistent"
TITLE = "Ассистент"
VERSION = "0.1.0"
DESCRIPTION = "Полноэкранный чат assistent-ai.ru: история диалогов, приветствие, потоковый ответ"
ICON = "message"
UI_PATH = "/assistent"
#: пункт в боковом меню (модуль-экран, не карточка)
MENU_SCREEN = True

router = APIRouter(prefix="/api/assistent", tags=["assistent"])


@router.get("/info")
async def info() -> dict[str, object]:
    """Кто такой модуль (для шапки/диагностики)."""
    return {
        "module": MODULE_NAME,
        "title": TITLE,
        "version": VERSION,
        "ui_path": UI_PATH,
        "description": DESCRIPTION,
    }
