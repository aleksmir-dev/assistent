# app/core/max/module.py
#
# ``/api/max/*`` — бот в мессенджере MAX (порт app/api_max.py + max_client.py).
#
#   POST /api/max/webhook      — событие от MAX (вебхук, секрет в заголовке)
#   GET  /api/max/status       — настройки бота (админ)
#   POST /api/max/subscribe    — подписать бота на события (админ)
#   POST /api/max/login-token  — одноразовый код входа через MAX (клиент)
#   POST /api/max/login-start  — начать вход через MAX
#   GET  /api/max/login-check  — проверить статус входа
#
# Токен бота и секрет вебхука хранятся в .env (MAX_BOT_TOKEN / MAX_WEBHOOK_SECRET)
# или в настройках интеграции «max». Обработка сообщений бота — простая:
# фиксируем событие в aai_client_events и отвечаем 200 (MAX ждёт 30 с).

from __future__ import annotations

import json
import secrets
import time
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from neurocad_dev.back.auth.models import User

from aai_core.deps import current_admin, current_user_optional, manager_of, session_dep
from aai_core.helpers import decrypt_secret, env
from aai_core.models import ClientEvent, IntegrationSettings, MaxLoginCode

TITLE = "Бот MAX"
VERSION = "0.1.0"
DESCRIPTION = "Вебхук бота MAX, вход через MAX, статус и рассылка"
ICON = "message-circle"
UI_PATH = "/max"
MENU_SCREEN = True

router = APIRouter(prefix="/api/max", tags=["max"])


async def _bot_settings(session: AsyncSession) -> tuple[str, str]:
    """→ (token, webhook_secret): интеграция в БД, иначе .env."""
    token = env("MAX_BOT_TOKEN")
    secret = env("MAX_WEBHOOK_SECRET")
    row = (
        await session.execute(select(IntegrationSettings).where(IntegrationSettings.service == "max"))
    ).scalars().first()
    if row is not None:
        try:
            cfg = json.loads(row.config_json or "{}")
            token = str(cfg.get("bot_token") or token or "").strip()
            if row.secret_enc:
                sec = json.loads(decrypt_secret(row.secret_enc))
                token = str(sec.get("bot_token") or token or "").strip()
                secret = str(sec.get("webhook_secret") or secret or "").strip()
        except (ValueError, TypeError):
            pass
    return token, secret


async def _bot_info(token: str) -> dict:
    if not token:
        return {"ok": False, "error": "нет токена"}
    try:
        import httpx

        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.get("https://botapi.max.ru/me", params={"access_token": token})
        if r.status_code == 200:
            return {"ok": True, **(r.json() or {})}
        return {"ok": False, "error": f"HTTP {r.status_code}"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


@router.post("/webhook")
async def webhook(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
):
    token, secret = await _bot_settings(session)
    if not token:
        return JSONResponse({"ok": False}, status_code=200)
    if secret:
        got = request.headers.get("X-Max-Bot-Api-Secret", "")
        if got != secret:
            return JSONResponse({"ok": False}, status_code=403)
    try:
        update = json.loads((await request.body()).decode("utf-8") or "{}")
    except Exception:  # noqa: BLE001
        return JSONResponse({"ok": False}, status_code=200)

    upd_type = str(update.get("update_type") or "")
    msg = (update.get("message") or {}).get("body") or {}
    text = str(msg.get("text") or "")[:500]
    session.add(ClientEvent(
        user_id=None, email="max_bot", kind="max_update",
        detail=f"{upd_type}: {text}"[:500], ts=int(time.time()),
    ))
    await session.commit()
    # MAX ждёт 200 за 30 секунд — всегда отвечаем 200
    return JSONResponse({"ok": True}, status_code=200)


@router.get("/status")
async def status(
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    token, secret = await _bot_settings(session)
    info = await _bot_info(token) if token else {"ok": False, "error": "нет токена"}
    return {"has_token": bool(token), "has_secret": bool(secret), "bot": info}


@router.post("/subscribe")
async def subscribe(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    token, secret = await _bot_settings(session)
    if not token:
        return JSONResponse({"detail": "Не задан токен бота"}, status_code=400)
    base = env("BASE_URL") or "https://new.assistent-ai.ru"
    url = f"{base.rstrip('/')}/api/max/webhook"
    try:
        import httpx

        params: dict = {"access_token": token, "url": url}
        if secret:
            params["secret"] = secret
        async with httpx.AsyncClient(timeout=20) as client:
            r = await client.post("https://botapi.max.ru/subscriptions", params=params)
        return {"ok": r.status_code < 300, "status": r.status_code, "url": url}
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"detail": f"Не удалось подписать: {exc}"}, status_code=502)


@router.post("/login-token")
async def login_token(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    user: User | None = Depends(current_user_optional),  # noqa: B008
):
    token, _ = await _bot_settings(session)
    if user is None:
        return JSONResponse({"detail": "Unauthorized"}, status_code=401)
    if not token:
        return JSONResponse({"detail": "Бот MAX не настроен"}, status_code=400)
    code = secrets.token_urlsafe(16)
    session.add(MaxLoginCode(code=code, user_id=user.id, expires_at=datetime.now(UTC) + timedelta(minutes=10)))
    await session.commit()
    return {"code": code, "expires_in": 600}


@router.post("/login-start")
async def login_start(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
):
    """Старт входа через MAX: код для бота, клиент ждёт подтверждения."""
    token, _ = await _bot_settings(session)
    if not token:
        return JSONResponse({"detail": "Бот MAX не настроен"}, status_code=400)
    code = secrets.token_urlsafe(16)
    session.add(MaxLoginCode(code=code, user_id=None, expires_at=datetime.now(UTC) + timedelta(minutes=10)))
    await session.commit()
    return {"code": code, "bot_link": "https://max.ru/se14703896_bot", "expires_in": 600}


@router.get("/login-check")
async def login_check(
    request: Request,
    code: str = "",
    session: AsyncSession = Depends(session_dep),  # noqa: B008
):
    row = (
        await session.execute(select(MaxLoginCode).where(MaxLoginCode.code == code))
    ).scalars().first()
    if row is None:
        return {"status": "not_found"}
    return {"status": "bound" if row.user_id else "waiting", "user_id": row.user_id}
