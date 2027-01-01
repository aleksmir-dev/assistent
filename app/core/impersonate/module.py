# app/core/impersonate/module.py
#
# ``/api/impersonate/*`` — вход администратора под клиентом (порт
# app/impersonate.py assistent-ai.ru).
#
#   POST /api/impersonate/{user_id}  — войти под клиентом
#   POST /api/impersonate/stop       — вернуться в админскую сессию
#   GET  /api/impersonate/whoami     — под кем я сейчас
#
# Реализация через собственную серверную сессию библиотеки
# (AuthService.start_session) + claim ``imp_by`` в токене: возврат — по
# отдельному «возвратному» токену админа, сохранённому в cookie.

from __future__ import annotations

import json
import time
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from neurocad_dev.back.auth.models import User
from neurocad_dev.utils.security import decode_access_token

from aai_core.deps import current_admin, manager_of, session_dep

TITLE = "Просмотр под клиентом"
VERSION = "0.1.0"
DESCRIPTION = "Вход администратора под клиентом для чтения переписки"
ICON = "eye"

router = APIRouter(prefix="/api/impersonate", tags=["impersonate"])

#: cookie с токеном администратора, чтобы вернуться к своей сессии
ADMIN_BACKUP_COOKIE = "nc_imp_admin_token"


def _token_of(request: Request, manager) -> str | None:
    return manager.token_from_request(request)


@router.post("/stop")
async def stop(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
):
    """Вернуться в свою админскую сессию (токен админа лежит в cookie)."""
    manager = manager_of(request)
    backup = request.cookies.get(ADMIN_BACKUP_COOKIE) or ""
    if not backup:
        return JSONResponse({"detail": "Не в режиме просмотра"}, status_code=400)
    try:
        payload = decode_access_token(backup, manager.settings.secret_key)
    except Exception:  # noqa: BLE001
        return JSONResponse({"detail": "Недействительный токен"}, status_code=401)
    sub = payload.get("sub")
    admin = await session.get(User, int(sub)) if sub and str(sub).isdigit() else None
    if admin is None or (admin.role or "") != "admin":
        return JSONResponse({"detail": "Администратор не найден"}, status_code=404)
    # проверяем, что сессия админа ещё жива
    user = await manager.auth_service(session).resolve_token(backup)
    if user is None:
        return JSONResponse({"detail": "Сессия администратора истекла"}, status_code=401)

    resp = JSONResponse({"ok": True, "admin": admin.email})
    manager.set_session_cookie(resp, backup, 60 * 60 * 24 * 30)
    resp.delete_cookie(ADMIN_BACKUP_COOKIE, path="/")
    return resp


@router.get("/whoami")
async def whoami(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
):
    manager = manager_of(request)
    token = _token_of(request, manager)
    if not token:
        return {"impersonated_by": None}
    try:
        payload = decode_access_token(token, manager.settings.secret_key)
    except Exception:  # noqa: BLE001
        return {"impersonated_by": None}
    imp_by = payload.get("imp_by")
    if not imp_by:
        return {"impersonated_by": None}
    admin = await session.get(User, int(imp_by))
    sub = payload.get("sub")
    me = await session.get(User, int(sub)) if sub and str(sub).isdigit() else None
    return {
        "impersonated_by": admin.email if admin else "неизвестно",
        "user_email": me.email if me else "",
    }


@router.post("/{user_id}")
async def start(
    user_id: int,
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    admin: User = Depends(current_admin),  # noqa: B008
):
    """Войти под клиентом, чтобы прочитать его переписку и чувствовать себя им."""
    if user_id == admin.id:
        return JSONResponse({"detail": "Это ваш собственный аккаунт"}, status_code=400)
    target = await session.get(User, user_id)
    if target is None:
        return JSONResponse({"detail": "Клиент не найден"}, status_code=404)
    if (target.role or "") == "admin":
        return JSONResponse({"detail": "Нельзя войти под администратором"}, status_code=400)

    manager = manager_of(request)
    current_token = _token_of(request, manager)
    if not current_token:
        return JSONResponse({"detail": "Нет сессии"}, status_code=401)

    # Сессия под клиентом с пометкой, кто именно вошёл
    auth = manager.auth_service(session)
    info = await auth.start_session(
        target,
        remember=True,
        user_agent=request.headers.get("user-agent"),
        ip=(request.headers.get("x-forwarded-for", "").split(",")[0].strip() or None),
        provider="impersonate",
    )
    # Переписываем токен: добавляем claim imp_by (сессия та же — sid)
    from neurocad_dev.utils.security import create_access_token

    token_with_imp = create_access_token(
        str(target.id), manager.settings.secret_key,
        expires_in=info.max_age, sid=info.sid, imp_by=admin.id,
    )
    # сохраняем токен администратора в отдельной cookie для возврата
    resp = JSONResponse({
        "ok": True,
        "user_id": target.id,
        "email": target.email,
        "impersonated_by": admin.email,
    })
    manager.set_session_cookie(resp, token_with_imp, info.max_age)
    resp.set_cookie(ADMIN_BACKUP_COOKIE, current_token, max_age=60 * 60 * 24 * 30,
                    httponly=True, samesite="lax", path="/")

    # аудит: кто под кем зашёл
    try:
        from aai_core.models import AuditLog

        session.add(AuditLog(
            actor_email=admin.email, action="impersonate", target=target.email,
            detail=f"вход под клиентом #{target.id}", ts=int(time.time()),
        ))
        await session.commit()
    except Exception:  # noqa: BLE001
        pass
    return resp
