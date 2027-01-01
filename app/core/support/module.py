# app/core/support/module.py
#
# ``/api/support/*`` — чат техподдержки (порт app/api_support.py).
#
# Доступен и без регистрации: гость идентифицируется cookie ``support_guest``.
# Владелец (суперадмин) видит общую ленту обращений.
#
#   GET  /api/support/me
#   GET  /api/support/thread
#   POST /api/support/send   {text}

from __future__ import annotations

import secrets
import time

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from neurocad_dev.back.auth.models import User

from aai_core.deps import current_admin, current_user_optional, session_dep
from aai_core.models import SupportTicket

TITLE = "Техподдержка"
VERSION = "0.1.0"
DESCRIPTION = "Чат поддержки для клиентов и гостей, лента обращений для владельца"
ICON = "message"
UI_PATH = "/support"
MENU_SCREEN = True

router = APIRouter(prefix="/api/support", tags=["support"])

GUEST_COOKIE = "support_guest"


def _guest_id(request: Request) -> str:
    return request.cookies.get(GUEST_COOKIE) or ""


def _who(user: User | None, guest_id: str) -> str:
    if user is not None and (user.role or "") == "admin":
        return "owner"
    if user is not None:
        return "client"
    return "guest"


@router.get("/me")
async def whoami(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    user: User | None = Depends(current_user_optional),  # noqa: B008
):
    role = _who(user, _guest_id(request))
    return {
        "role": role,
        "email": user.email if user else "",
        "label": {"owner": "Владелец", "client": "Клиент", "guest": "Гость"}[role],
    }


@router.get("/thread")
async def thread(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    user: User | None = Depends(current_user_optional),  # noqa: B008
):
    guest_id = _guest_id(request)
    role = _who(user, guest_id)
    if role == "owner":
        rows = (
            await session.execute(select(SupportTicket).order_by(SupportTicket.ts.desc()).limit(100))
        ).scalars().all()
        return {
            "role": role,
            "messages": [
                {
                    "id": r.id,
                    "from": "user" if r.from_user else "support",
                    "text": r.text,
                    "ts": time.strftime("%H:%M", time.localtime(r.ts)),
                    "author": r.author_label or "гость",
                }
                for r in reversed(rows)
            ],
        }
    session_id = str(user.id) if user else guest_id
    if not session_id:
        return {"role": role, "messages": []}
    rows = (
        await session.execute(
            select(SupportTicket).where(SupportTicket.session_id == session_id)
            .order_by(SupportTicket.ts.asc()).limit(100)
        )
    ).scalars().all()
    return {
        "role": role,
        "messages": [
            {
                "id": r.id,
                "from": "user" if r.from_user else "support",
                "text": r.text,
                "ts": time.strftime("%H:%M", time.localtime(r.ts)),
            }
            for r in rows
        ],
    }


@router.post("/send")
async def send(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    user: User | None = Depends(current_user_optional),  # noqa: B008
):
    guest_id = _guest_id(request)
    role = _who(user, guest_id)
    try:
        data = await request.json()
    except Exception:  # noqa: BLE001
        data = {}
    text = str(data.get("text") or "").strip()
    if len(text) < 2:
        return JSONResponse({"detail": "Опишите проблему чуть подробнее"}, status_code=400)
    session_id = str(user.id) if user else guest_id
    new_guest = False
    if not session_id:
        session_id = guest_id = "g_" + secrets.token_urlsafe(16)
        new_guest = True
    author = user.email if user else "гость"
    session.add(SupportTicket(
        session_id=session_id, from_user=True, text=text[:4000],
        author_label=author, ts=int(time.time()),
    ))
    await session.commit()
    reply_text = ""
    try:
        from . import agent

        res = await agent.answer(session, user, text, settings=request.app.state.settings)
        reply_text = (res.get("text") or "").strip()
    except Exception as exc:  # noqa: BLE001
        print(f"[support] агент-чат не ответил: {exc}")
    if not reply_text:
        reply_text = (
            "Принято, владелец. Сообщение получено."
            if role == "owner"
            else "Спасибо! Мы получили ваше сообщение и передали в работу."
        )
    session.add(SupportTicket(
        session_id=session_id, from_user=False, text=reply_text,
        author_label="поддержка", ts=int(time.time()),
    ))
    await session.commit()
    response = JSONResponse({"status": "ok", "session_id": session_id})
    if new_guest:
        response.set_cookie(
            GUEST_COOKIE, session_id, max_age=60 * 60 * 24 * 180,
            httponly=True, samesite="lax", path="/",
        )
    return response


@router.post("/reindex")
async def reindex(
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    """Пересобрать индекс базы знаний из статей блога (админ)."""
    from . import agent

    return await agent.rebuild_index(session)
