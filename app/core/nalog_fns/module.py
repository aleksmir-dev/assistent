# app/core/nalog_fns/module.py
#
# ``/api/nalog-fns/*`` — чеки самозанятого «Мой налог» (ФНС).
#
#   POST /api/nalog-fns/check      — проверить настройки/авторизацию
#   POST /api/nalog-fns/income     — зарегистрировать доход вручную {amount, description, email}
#   GET  /api/nalog-fns/settings   — текущие настройки (без пароля)

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from neurocad_dev.back.auth.models import User

from billing_core.deps import current_admin, session_dep
from . import client as nalog

TITLE = "Чеки «Мой налог»"
VERSION = "0.1.0"
DESCRIPTION = "Регистрация доходов самозанятого и чеки ФНС"
ICON = "receipt"
UI_PATH = "/nalog"
MENU_SCREEN = True

# Блок настроек модуля (общий API библиотеки: GET/PATCH /api/nalog-fns/settings,
# DELETE /api/nalog-fns/settings/<key>; шестерёнка «Настройки» в сайдбаре).
SETTINGS = [
    {"key": "inn", "group": "nalog", "label": "ИНН", "type": "str", "default": "", "hint": "12 цифр"},
    {"key": "password", "group": "nalog", "label": "Пароль «Мой налог»", "type": "str", "secret": True},
    {"key": "service_name", "group": "nalog", "label": "Назначение чека", "type": "str",
     "default": "Пополнение счёта на сайте neurocad.ru"},
    {"key": "device_id", "group": "nalog", "label": "Идентификатор устройства", "type": "str", "default": ""},
]

router = APIRouter(prefix="/api/nalog-fns", tags=["nalog"])


@router.post("/check")
async def check(
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    cfg = await nalog.creds(session)
    if not cfg.get("inn") or not cfg.get("password"):
        return JSONResponse({"ok": False, "error": "Не настроены ИНН и пароль «Мой налог»"}, status_code=400)
    ok, info = await nalog.create_income(session, 1.0, "Проверка интеграции", cfg.get("inn", ""))
    return {"ok": ok, "info": info}


@router.get("/history")
async def history(
    limit: int = 100,
    offset: int = 0,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    """Журнал действий ФНС: кто/когда/сумма/статус/чек/письмо."""
    from . import journal as _journal

    rows = await _journal.history(session, limit=limit, offset=offset)
    return {"items": rows}


@router.post("/income")
async def income(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    try:
        data = await request.json()
    except Exception:  # noqa: BLE001
        data = {}
    try:
        amount = float(data.get("amount") or 0)
    except (TypeError, ValueError):
        amount = 0
    if amount <= 0:
        return JSONResponse({"detail": "Укажите сумму"}, status_code=400)
    description = str(data.get("description") or "Оплата услуги")
    email = str(data.get("email") or "").strip()
    ok, info = await nalog.create_income(session, amount, description, email)
    # журнал ФНС: фиксируем каждую попытку выписать чек
    from . import journal as _journal

    if not ok:
        await _journal.log(
            session, action="income", amount_rub=int(amount), email=email,
            description=description, status="error", error=str(info)[:500],
        )
        return JSONResponse({"detail": info}, status_code=502)

    sent = False
    if email:
        try:
            sent = await nalog.send_receipt_email(
                session, to=email, amount_rub=amount, receipt_url=str(info), is_topup=True,
                inn=str((await nalog.creds(session)).get("inn") or ""),
            )
        except Exception:  # noqa: BLE001 — письмо не должно ронять выписку чека
            sent = False

    await _journal.log(
        session, action="income", amount_rub=int(amount), email=email,
        description=description, status="ok", receipt_url=str(info), email_sent=sent,
    )
    return {"status": "ok", "receipt_url": info, "email_sent": sent}
