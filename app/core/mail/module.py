# app/core/mail/module.py
#
# ``/api/mail/*`` — почтовый клиент (порт app/api_mail.py assistent-ai.ru).
#
# Настройки IMAP хранятся в aai_integrations (service="imap"), пароли —
# зашифрованы. Чтение/поиск писем идёт в потоке (imaplib синхронный).
#
#   GET  /api/mail/settings   — текущие настройки IMAP (без пароля)
#   POST /api/mail/settings   — сохранить настройки
#   POST /api/mail/test       — проверить соединение (список папок)
#   POST /api/mail/check      — проверить входящие сейчас
#   GET  /api/mail/messages   — журнал обработанных писем
#   GET  /api/mail/folders    — папки ящика
#   GET  /api/mail/list       — письма в папке (поиск, страницы)
#   GET  /api/mail/read       — письмо целиком
#   POST /api/mail/reply      — ответить на письмо

from __future__ import annotations

import time

from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from neurocad_dev.back.auth.models import User

from aai_core.deps import current_admin, session_dep
from aai_core.models import ClientEvent, MailMessage
from . import imap_sync

TITLE = "Почта"
VERSION = "0.1.0"
DESCRIPTION = "IMAP-клиент: папки, письма, поиск, ответы"
ICON = "mail"
UI_PATH = "/mail"
MENU_SCREEN = True

# Блок настроек модуля (общий API библиотеки: GET/PATCH /api/mail/settings,
# DELETE /api/mail/settings/<key>; шестерёнка «Настройки» в сайдбаре).
SETTINGS = [
    {"key": "imap_host", "group": "imap", "label": "IMAP-сервер", "type": "str", "default": "", "hint": "Например, imap.yandex.ru"},
    {"key": "imap_port", "group": "imap", "label": "Порт IMAP", "type": "int", "default": 993},
    {"key": "imap_user", "group": "imap", "label": "Логин", "type": "str", "default": ""},
    {"key": "password", "group": "imap", "label": "Пароль", "type": "str", "secret": True},
    {"key": "sent_folder", "group": "imap", "label": "Папка «Отправленные»", "type": "str", "default": "Sent"},
    {"key": "imap2_host", "group": "imap2", "label": "Второй ящик — IMAP-сервер", "type": "str", "default": ""},
    {"key": "imap2_port", "group": "imap2", "label": "Порт IMAP", "type": "int", "default": 993},
    {"key": "imap2_user", "group": "imap2", "label": "Логин", "type": "str", "default": ""},
    {"key": "password2", "group": "imap2", "label": "Пароль", "type": "str", "secret": True},
    {"key": "imap2_sent_folder", "group": "imap2", "label": "Папка «Отправленные»", "type": "str", "default": "Sent"},
]

router = APIRouter(prefix="/api/mail", tags=["mail"])


@router.post("/test")
async def test_connection(
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    cfg = await imap_sync.cfg_for(session, "primary")
    if cfg is None:
        return JSONResponse({"detail": "IMAP не настроен"}, status_code=400)
    result = await run_in_threadpool(imap_sync.test_connection, cfg)
    return result


@router.post("/check")
async def check_now(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    cfg = await imap_sync.cfg_for(session, "primary")
    if cfg is None:
        return JSONResponse({"detail": "IMAP не настроен"}, status_code=400)
    letters = await run_in_threadpool(imap_sync.fetch_unseen, cfg, 20)
    from . import agent

    results = []
    for letter in letters:
        try:
            res = await agent.process_incoming(
                session,
                {"imap_id": letter.get("imap_id", ""), "from": letter.get("from", ""),
                 "subject": letter.get("subject", ""), "date": letter.get("date", ""),
                 "body": letter.get("text", "")},
                settings=request.app.state.settings,
            )
            results.append(res)
        except Exception as exc:  # noqa: BLE001
            results.append({"kind": "error", "summary": str(exc)[:200]})
    if letters:
        await run_in_threadpool(imap_sync.mark_seen, cfg, [x.get("imap_id", "") for x in letters])
    return {"ok": True, "checked": len(letters), "results": results}


@router.get("/messages")
async def messages(
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    rows = (
        await session.execute(select(MailMessage).order_by(MailMessage.id.desc()).limit(100))
    ).scalars().all()
    return [
        {
            "id": r.id,
            "from": r.from_addr,
            "subject": r.subject,
            "kind": r.kind,
            "summary": r.summary,
            "ts": r.processed_at.strftime("%d.%m %H:%M") if r.processed_at else "",
        }
        for r in rows
    ]


@router.get("/folders")
async def folders(
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    cfg = await imap_sync.cfg_for(session, "primary")
    if cfg is None:
        return JSONResponse({"detail": "IMAP не настроен"}, status_code=400)
    try:
        rows = await run_in_threadpool(imap_sync.list_folders, cfg)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"detail": f"IMAP: {exc}"}, status_code=400)
    return {"folders": rows}


@router.get("/list")
async def list_letters(
    folder: str = "INBOX",
    limit: int = 30,
    page: int = 1,
    q: str = "",
    unseen: bool = False,
    account: str = "primary",
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    cfg = await imap_sync.cfg_for(session, account)
    if cfg is None:
        return JSONResponse({"detail": "IMAP не настроен"}, status_code=400)
    res = await run_in_threadpool(imap_sync.list_messages, cfg, folder, limit, page, q, unseen)
    return {
        "folder": folder,
        "letters": res.get("items", []),
        "total": res.get("total", 0),
        "page": res.get("page", page),
        "limit": limit,
    }


@router.get("/read")
async def read_letter(
    folder: str = "INBOX",
    imap_id: str = "",
    account: str = "primary",
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    if not imap_id:
        return JSONResponse({"detail": "Не указан id письма"}, status_code=400)
    cfg = await imap_sync.cfg_for(session, account)
    if cfg is None:
        return JSONResponse({"detail": "IMAP не настроен"}, status_code=400)
    letter = await run_in_threadpool(imap_sync.read_message, cfg, folder, imap_id)
    if letter is None:
        return JSONResponse({"detail": "Письмо не найдено"}, status_code=404)
    return letter


@router.post("/reply")
async def reply_letter(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    try:
        data = await request.json()
    except Exception:  # noqa: BLE001
        data = {}
    to_addr = str(data.get("to") or "").strip()
    subject = str(data.get("subject") or "").strip()
    body = str(data.get("text") or "").strip()
    if not to_addr or not body:
        return JSONResponse({"detail": "Нужны адрес и текст"}, status_code=400)
    # достаём чистый email из «Имя <адрес>»
    if "<" in to_addr and ">" in to_addr:
        to_addr = to_addr.split("<", 1)[1].split(">", 1)[0].strip()
    try:
        from neurocad_dev.back.mail.mailer import Mailer

        mailer = Mailer(request.app.state.settings)
        result = await mailer.send(to_addr, subject or "Ответ", body, body)
        ok = bool(getattr(result, "ok", False)) if hasattr(result, "ok") else bool(result)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"detail": f"Не удалось отправить: {exc}"}, status_code=500)
    session.add(ClientEvent(
        user_id=None, email=to_addr, kind="email_sent",
        detail=f"Тема: {subject}", ts=int(time.time()),
    ))
    await session.commit()
    if not ok:
        return JSONResponse({"detail": "Письмо не отправилось. Проверьте SMTP."}, status_code=500)
    return {"status": "ok", "to": to_addr}
