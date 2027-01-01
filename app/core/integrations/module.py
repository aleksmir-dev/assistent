# app/core/integrations/module.py
#
# ``/api/integrations/*`` + публичные ``/api/auth/providers``,
# ``/api/payments/methods`` — каталог и настройки интеграций
# (порт app/api_integrations.py + app/integrations.py assistent-ai.ru).
#
# Секреты (client_secret, пароли, токены) хранятся только зашифрованными
# в ``aai_integrations.secret_enc`` и никогда не отдаются клиенту — только
# признак «задан» (has_secret).
#
#   GET  /api/integrations/catalog
#   GET  /api/integrations/state
#   POST /api/integrations/{service}                 — сохранить настройки
#   POST /api/integrations/{service}/toggle          — вкл/выкл
#   POST /api/integrations/{service}/clear-secret
#   POST /api/integrations/{service}/disable
#   GET  /api/integrations/payments                  — журнал платежей
#   GET  /api/integrations/receipts                  — журнал чеков
#   GET  /api/integrations/subscriptions             — подписки
#   GET  /api/auth/providers                               — публично: способы входа
#   GET  /api/payments/methods                             — публично: способы оплаты

from __future__ import annotations

import json
import time
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from neurocad_dev.back.auth.models import User

from aai_core.deps import current_admin, session_dep
from aai_core.helpers import decrypt_secret, encrypt_secret
from aai_core.models import AuditLog, IntegrationSettings, Payment, Receipt, Subscription
from .catalog import all_services

TITLE = "Интеграции"
VERSION = "0.1.0"
DESCRIPTION = "OAuth, платёжные провайдеры, чеки — настройки и журналы"
ICON = "lock"
UI_PATH = "/integrations"
MENU_SCREEN = True

router = APIRouter(tags=["integrations"])

SECRET_FIELDS = {
    "client_secret", "secret_key", "password", "password1", "password2",
    "bot_token", "token", "terminal_password",
}


def _service_meta(service: str) -> dict | None:
    for s in all_services():
        if s["service"] == service:
            return s
    return None


@router.get("/api/integrations/catalog")
async def catalog(_admin: User = Depends(current_admin)):  # noqa: B008
    return all_services()


@router.get("/api/integrations/state")
async def state(
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    rows = (await session.execute(select(IntegrationSettings))).scalars().all()
    by_service = {r.service: r for r in rows}
    out = []
    for svc in all_services():
        row = by_service.get(svc["service"])
        config = {}
        if row and row.config_json:
            try:
                config = json.loads(row.config_json)
            except ValueError:
                config = {}
        out.append({
            "service": svc["service"],
            "title": svc["title"],
            "group": svc["group"],
            "kind": svc["kind"],
            "docs": svc["docs"],
            "fields": svc["fields"],
            "supports": svc["supports"],
            "is_enabled": bool(row.is_enabled) if row else False,
            "is_test_mode": bool(row.is_test_mode) if row else True,
            "config": config,
            "has_secret": bool(row and row.secret_enc),
            "updated_at": row.updated_at.strftime("%d.%m.%Y %H:%M") if row and row.updated_at else None,
        })
    return out


@router.post("/api/integrations/{service}")
async def save_service(
    service: str,
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    meta = _service_meta(service)
    if meta is None:
        return JSONResponse({"detail": "Неизвестный сервис"}, status_code=404)
    try:
        data = await request.json()
    except Exception:  # noqa: BLE001
        data = {}
    values = data.get("values") or {}
    is_enabled = bool(data.get("is_enabled", False))
    is_test_mode = bool(data.get("is_test_mode", True))

    row = (
        await session.execute(select(IntegrationSettings).where(IntegrationSettings.service == service))
    ).scalars().first()
    if row is None:
        row = IntegrationSettings(service=service)
        session.add(row)

    public_cfg: dict[str, str] = {}
    secrets: dict[str, str] = {}
    for fld in meta["fields"]:
        name = fld["name"]
        if name not in values:
            continue
        val = str(values[name] or "").strip()
        if not val and fld.get("type") != "bool":
            continue
        if name in SECRET_FIELDS or fld["type"] == "password":
            secrets[name] = val
        else:
            public_cfg[name] = val

    if secrets:
        # пустой секрет = «оставить прежний»
        existing: dict[str, str] = {}
        if row.secret_enc:
            try:
                existing = json.loads(decrypt_secret(row.secret_enc))
            except ValueError:
                existing = {}
        existing.update({k: v for k, v in secrets.items() if v})
        row.secret_enc = encrypt_secret(json.dumps(existing))
    row.config_json = json.dumps(public_cfg, ensure_ascii=False)
    row.is_enabled = is_enabled
    row.is_test_mode = is_test_mode
    row.updated_at = datetime.now(UTC)
    await session.commit()
    # OAuth-провайдеры: продублировать настройки в social.<name>.* библиотеки
    try:
        from .social_sync import sync_to_library

        await sync_to_library(session, request.app.state.settings, service)
    except Exception as exc:  # noqa: BLE001
        print(f"[integrations] social_sync({service}): {exc}")
    return {"status": "ok", "message": "Настройки сохранены"}


@router.post("/api/integrations/{service}/toggle")
async def toggle_service(
    service: str,
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    meta = _service_meta(service)
    if meta is None:
        return JSONResponse({"detail": "Неизвестный сервис"}, status_code=404)
    try:
        data = await request.json()
    except Exception:  # noqa: BLE001
        data = {}
    enabled = bool(data.get("is_enabled", False))
    row = (
        await session.execute(select(IntegrationSettings).where(IntegrationSettings.service == service))
    ).scalars().first()
    if row is None:
        row = IntegrationSettings(service=service, config_json="{}")
        session.add(row)
    if enabled:
        config = {}
        try:
            config = json.loads(row.config_json or "{}")
        except ValueError:
            config = {}
        missing = [
            fld["label"] for fld in meta["fields"]
            if fld["required"] and not config.get(fld["name"])
            and not (not row.secret_enc and fld["type"] == "password")
        ]
        if missing and not row.secret_enc:
            return JSONResponse(
                {"detail": "Сначала заполните обязательные поля: " + ", ".join(missing)},
                status_code=400,
            )
    row.is_enabled = enabled
    row.updated_at = datetime.now(UTC)
    await session.commit()
    try:
        from .social_sync import sync_to_library

        await sync_to_library(session, request.app.state.settings, service)
    except Exception as exc:  # noqa: BLE001
        print(f"[integrations] social_sync({service}): {exc}")
    return {"status": "ok", "is_enabled": enabled}


@router.post("/api/integrations/{service}/clear-secret")
async def clear_secret(
    service: str,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    admin: User = Depends(current_admin),  # noqa: B008
):
    row = (
        await session.execute(select(IntegrationSettings).where(IntegrationSettings.service == service))
    ).scalars().first()
    if row is not None:
        row.secret_enc = ""
    session.add(AuditLog(actor_email=admin.email, action="integration_secret_clear",
                         target=service, detail="секрет удалён", ts=int(time.time())))
    await session.commit()
    return {"status": "ok"}


@router.post("/api/integrations/{service}/disable")
async def disable_service(
    service: str,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    row = (
        await session.execute(select(IntegrationSettings).where(IntegrationSettings.service == service))
    ).scalars().first()
    if row is not None:
        row.is_enabled = False
        await session.commit()
    return {"status": "ok"}


@router.get("/api/integrations/payments")
async def payments(
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    rows = (
        await session.execute(select(Payment).order_by(Payment.created_at.desc()).limit(200))
    ).scalars().all()
    return [
        {
            "id": p.id,
            "email": p.email,
            "provider": p.provider,
            "amount": (p.amount or 0) / 100,
            "status": p.status,
            "purpose": p.purpose,
            "is_test": bool(p.is_test),
            "created_at": p.created_at.strftime("%d.%m.%Y %H:%M") if p.created_at else "",
            "paid_at": p.paid_at.strftime("%d.%m.%Y %H:%M") if p.paid_at else None,
        }
        for p in rows
    ]


@router.get("/api/integrations/receipts")
async def receipts(
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    rows = (
        await session.execute(select(Receipt).order_by(Receipt.created_at.desc()).limit(200))
    ).scalars().all()
    return [
        {
            "id": r.id,
            "email": r.email,
            "amount": (r.amount or 0) / 100,
            "status": r.status,
            "receipt_id": r.receipt_id,
            "error": r.error,
            "created_at": r.created_at.strftime("%d.%m.%Y %H:%M") if r.created_at else "",
            "sent_at": r.sent_at.strftime("%d.%m.%Y %H:%M") if r.sent_at else None,
        }
        for r in rows
    ]


@router.get("/api/integrations/subscriptions")
async def subscriptions(
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    rows = (
        await session.execute(select(Subscription).order_by(Subscription.created_at.desc()).limit(200))
    ).scalars().all()
    return [
        {
            "id": s.id,
            "user_id": s.user_id,
            "provider": s.provider,
            "status": s.status,
            "price": (s.price or 0) / 100,
            "next_charge_at": s.next_charge_at.strftime("%d.%m.%Y") if s.next_charge_at else None,
        }
        for s in rows
    ]


@router.get("/api/auth/providers")
async def auth_providers(session: AsyncSession = Depends(session_dep)):  # noqa: B008
    rows = (
        await session.execute(
            select(IntegrationSettings).where(IntegrationSettings.is_enabled.is_(True))
        )
    ).scalars().all()
    enabled = {r.service for r in rows}
    return [
        {"provider": s["service"], "title": s["title"]}
        for s in all_services()
        if s["kind"] == "oauth" and s["service"] in enabled
    ]


@router.get("/api/payments/methods")
async def payment_methods(session: AsyncSession = Depends(session_dep)):  # noqa: B008
    rows = (
        await session.execute(
            select(IntegrationSettings).where(IntegrationSettings.is_enabled.is_(True))
        )
    ).scalars().all()
    enabled = {r.service for r in rows}
    out = []
    for s in all_services():
        if s["kind"] != "payment" or s["service"] not in enabled:
            continue
        out.append({"provider": s["service"], "title": s["title"], "supports": s["supports"]})
    return out
