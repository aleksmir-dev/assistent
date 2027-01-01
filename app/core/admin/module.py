# app/core/admin/module.py
#
# ``/api/admin/users``, ``/api/admin/promos*``, ``/api/admin/usage/*``,
# ``/api/admin/api-key`` — административные отчёты и промокоды
# (порт app/api_admin.py + app/api_usage.py assistent-ai.ru).
#
#   GET  /api/admin/users                 — список пользователей (id, email, план)
#   GET  /api/admin/promos                — промокоды и кто их использовал
#   POST /api/admin/promos/generate       — сгенерировать промокоды {count, days}
#   GET  /api/admin/usage/summary         — расходы по клиентам (токены, рубли)
#   GET  /api/admin/usage/user/{user_id}  — детализация по одному клиенту
#   POST /api/admin/api-key               — сохранить ключ модели (через settings)

from __future__ import annotations

import random
import string
from typing import Any
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from neurocad_dev.back.auth.models import User

from aai_core.deps import current_admin, ensure_profile, session_dep
from aai_core.helpers import as_utc, encrypt_secret
from aai_core.models import ClientProfile as Profile, PromoCode, UsageLog, WalletTransaction

TITLE = "Администрирование"
VERSION = "0.1.0"
DESCRIPTION = "Пользователи, промокоды, расходы токенов"
ICON = "shield"

router = APIRouter(tags=["admin"])

PRICE_INPUT_USD = 0.27
PRICE_OUTPUT_USD = 1.10
USD_TO_RUB = 80.0


@router.get("/api/admin/users")
async def all_users(
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    users = (await session.execute(select(User).order_by(User.id.desc()))).scalars().all()
    profiles = {p.user_id: p for p in (await session.execute(select(Profile))).scalars().all()}
    now = datetime.now(UTC)
    out = []
    for u in users:
        p = profiles.get(u.id)
        until = p.pro_until if p else None
        if until is not None and until.tzinfo is None:
            until = until.replace(tzinfo=UTC)
        is_pro = bool(until and until > now)
        out.append({
            "id": u.id,
            "email": u.email,
            "plan": "pro" if is_pro else "free",
            "pro_until": until.strftime("%d.%m.%Y") if until else None,
            "messages_today": p.messages_today if p else 0,
        })
    return out


@router.get("/api/admin/promos")
async def promos(
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    rows = (
        await session.execute(
            select(PromoCode, User.email)
            .outerjoin(User, PromoCode.used_by_user_id == User.id)
            .order_by(PromoCode.created_at.desc())
        )
    ).all()
    return [
        {
            "id": p.PromoCode.id,
            "code": p.PromoCode.code,
            "days": p.PromoCode.days,
            "is_used": p.PromoCode.is_used,
            "used_by": p.email if p.email else None,
            "created_at": p.PromoCode.created_at.strftime("%d.%m.%Y") if p.PromoCode.created_at else "—",
        }
        for p in rows
    ]


@router.post("/api/admin/promos/generate")
async def generate_promos(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    try:
        data = await request.json()
    except Exception:  # noqa: BLE001
        data = {}
    try:
        count = max(1, min(200, int(data.get("count", 10))))
    except (TypeError, ValueError):
        count = 10
    try:
        days = max(1, min(3650, int(data.get("days", 30))))
    except (TypeError, ValueError):
        days = 30

    codes = []
    for _ in range(count):
        part1 = "".join(random.choices(string.ascii_uppercase + string.digits, k=4))
        part2 = "".join(random.choices(string.ascii_uppercase + string.digits, k=4))
        code = f"PRO-{part1}-{part2}"
        session.add(PromoCode(code=code, days=days, is_used=False, created_at=datetime.now(UTC)))
        codes.append(code)
    await session.commit()
    return {"status": "ok", "codes": codes}


@router.get("/api/admin/usage/summary")
async def usage_summary(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    days = max(1, min(365, int(request.query_params.get("days", "30"))))
    who = request.query_params.get("who", "all")
    q_low = (request.query_params.get("q") or "").strip().lower()
    page = max(1, int(request.query_params.get("page", "1")))
    per_page = max(10, min(int(request.query_params.get("per_page", "50")), 200))
    since = datetime.now(UTC) - timedelta(days=days)

    rows = (
        await session.execute(
            select(
                UsageLog.user_id,
                func.count(UsageLog.id).label("requests"),
                func.coalesce(func.sum(UsageLog.input_tokens), 0).label("tin"),
                func.coalesce(func.sum(UsageLog.output_tokens), 0).label("tout"),
                func.coalesce(func.sum(UsageLog.cost_kopecks), 0).label("cost"),
                func.min(UsageLog.ts).label("first_use"),
                func.max(UsageLog.ts).label("last_use"),
            )
            .where(UsageLog.ts >= since)
            .group_by(UsageLog.user_id)
        )
    ).all()

    users = {u.id: u for u in (await session.execute(select(User))).scalars().all()}
    profiles = {p.user_id: p for p in (await session.execute(select(Profile))).scalars().all()}
    now = datetime.now(UTC)

    out = []
    for r in rows:
        u = users.get(r.user_id)
        if u is None:
            continue
        p = profiles.get(u.id)
        is_pro = bool(p and p.pro_until and as_utc(p.pro_until) > now)
        is_guest = (u.email or "").startswith("guest_")
        is_deleted = bool(p.is_deleted) if p else False
        if who == "guests" and not is_guest:
            continue
        if who == "paying" and (is_guest or not is_pro):
            continue
        if who == "deleted" and not is_deleted:
            continue
        if q_low and q_low not in (u.email or "").lower() and q_low not in (p.note if p else "").lower():
            continue
        cost = int(r.cost)
        out.append({
            "user_id": r.user_id,
            "email": u.email,
            "is_guest": is_guest,
            "is_deleted": is_deleted,
            "note": p.note if p else "",
            "registered_at": u.created_at.strftime("%Y-%m-%d") if u.created_at else None,
            "plan": "pro" if is_pro else "free",
            "pro_until": p.pro_until.strftime("%d.%m.%Y") if (p and p.pro_until) else None,
            "requests": int(r.requests),
            "tokens_in": int(r.tin),
            "tokens_out": int(r.tout),
            "tokens_total": int(r.tin) + int(r.tout),
            "cost_rub": round(cost / 10000, 4),
            "revenue_rub": 0,
            "margin_rub": round(0 - cost / 10000, 2),
        })

    total_cost = sum(x["cost_rub"] for x in out)
    total_tokens = sum(x["tokens_total"] for x in out)
    total_requests = sum(x["requests"] for x in out)
    pro_count = sum(1 for x in out if x["plan"] == "pro")
    out.sort(key=lambda x: (x["cost_rub"], x["requests"]), reverse=True)
    total_rows = len(out)
    start = (page - 1) * per_page
    return {
        "days": days,
        "mode": "period",
        "period_from": since.strftime("%d.%m.%Y"),
        "period_to": None,
        "users": out[start: start + per_page],
        "totals": {
            "users_active": total_rows,
            "page": page,
            "per_page": per_page,
            "pages": max(1, (total_rows + per_page - 1) // per_page),
            "users_pro": pro_count,
            "requests": total_requests,
            "tokens_total": total_tokens,
            "cost_rub": round(total_cost, 4),
            "revenue_rub": 0,
            "margin_rub": round(0 - total_cost, 2),
            "avg_cost_per_pro_rub": round(total_cost / pro_count, 4) if pro_count else 0,
            "avg_tokens_per_request": round(total_tokens / total_requests) if total_requests else 0,
        },
        "prices": {"input_usd_per_1m": PRICE_INPUT_USD, "output_usd_per_1m": PRICE_OUTPUT_USD, "usd_to_rub": USD_TO_RUB},
    }


@router.get("/api/admin/usage/user/{user_id}")
async def usage_user(
    user_id: int,
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    days = max(1, min(365, int(request.query_params.get("days", "30"))))
    since = datetime.now(UTC) - timedelta(days=days)
    logs = (
        await session.execute(
            select(UsageLog).where(UsageLog.user_id == user_id, UsageLog.ts >= since)
            .order_by(UsageLog.ts.desc()).limit(200)
        )
    ).scalars().all()
    by_day: dict[str, dict] = {}
    for l in logs:
        d = l.ts.strftime("%d.%m")
        cur = by_day.setdefault(d, {"date": d, "requests": 0, "tokens": 0, "cost_rub": 0.0})
        cur["requests"] += 1
        cur["tokens"] += (l.input_tokens or 0) + (l.output_tokens or 0)
        cur["cost_rub"] = round(cur["cost_rub"] + (l.cost_kopecks or 0) / 10000, 4)
    return {
        "user_id": user_id,
        "requests": [
            {
                "ts": l.ts.strftime("%d.%m.%Y %H:%M"),
                "tokens_in": l.input_tokens,
                "tokens_out": l.output_tokens,
                "cost_rub": round((l.cost_kopecks or 0) / 10000, 4),
                "plan": l.plan,
                "model": l.model,
            }
            for l in logs
        ],
        "by_day": sorted(by_day.values(), key=lambda x: x["date"]),
    }


@router.post("/api/admin/api-key")
async def store_llm_key(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    """Сохранить ключ модели в настройках библиотеки (llm.api_key)."""
    try:
        data = await request.json()
    except Exception:  # noqa: BLE001
        data = {}
    key = str(data.get("api_key") or data.get("key") or "").strip()
    if not key:
        return JSONResponse({"detail": "Ключ не указан"}, status_code=400)
    try:
        from neurocad_dev.back.settings_store import SettingsStore

        manager = request.app.state.auth
        store = SettingsStore(session, manager.settings)
        await store.set_many({"llm.api_key": key})
        await session.commit()
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"detail": f"Не удалось сохранить ключ: {exc}"}, status_code=500)
    return {"status": "ok", "fingerprint": encrypt_secret(key)[:8] + "…"}


@router.get("/api/settings/smtp")
async def get_smtp_settings(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    """Настройки SMTP (без пароля): из SettingsStore библиотеки."""
    try:
        from neurocad_dev.back.settings_store import SettingsStore

        store = SettingsStore(session, request.app.state.settings)
        smtp = await store.smtp()
        return {
            "smtp_host": smtp.host or "",
            "smtp_port": smtp.port or 587,
            "smtp_user": smtp.user or "",
            "smtp_from": smtp.from_email or "",
            "smtp2_proto": "",
            "smtp2_host": "",
            "smtp2_port": 465,
            "smtp2_user": "",
            "smtp2_from": "",
            "has_password": bool(smtp.password),
        }
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"detail": str(exc)}, status_code=500)


@router.post("/api/settings/smtp")
async def save_smtp_settings(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    """Сохранить SMTP в SettingsStore (секрет шифруется библиотекой)."""
    try:
        data = await request.json()
    except Exception:  # noqa: BLE001
        data = {}
    values: dict[str, Any] = {}
    if "smtp_host" in data:
        values["smtp.host"] = str(data.get("smtp_host") or "")
    if "smtp_port" in data:
        try:
            values["smtp.port"] = int(data.get("smtp_port") or 587)
        except (TypeError, ValueError):
            pass
    if "smtp_user" in data:
        values["smtp.user"] = str(data.get("smtp_user") or "")
    if data.get("smtp_pass"):
        values["smtp.password"] = str(data.get("smtp_pass") or "")
    if "smtp_from" in data:
        values["smtp.from_email"] = str(data.get("smtp_from") or "")
    try:
        from neurocad_dev.back.settings_store import SettingsStore

        store = SettingsStore(session, request.app.state.settings)
        await store.set_many(values)
        await session.commit()
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"detail": f"Не удалось сохранить: {exc}"}, status_code=500)
    return {"status": "ok"}


@router.post("/api/settings/smtp/test")
async def test_smtp(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    admin: User = Depends(current_admin),  # noqa: B008
):
    """Отправить тестовое письмо (проверка SMTP)."""
    try:
        from neurocad_dev.back.mail.mailer import Mailer

        mailer = Mailer(request.app.state.settings)
        if not mailer.configured:
            return JSONResponse({"ok": False, "error": "SMTP не настроен"}, status_code=400)
        to = admin.email
        result = await mailer.send(
            to, "Тест SMTP — new.assistent-ai.ru",
            "Это тестовое письмо. Если вы его видите — SMTP работает.",
        )
        ok = bool(getattr(result, "ok", False)) if hasattr(result, "ok") else bool(result)
        if not ok:
            return JSONResponse({"ok": False, "error": "Письмо не отправилось"}, status_code=500)
        return {"ok": True, "message": f"Письмо отправлено на {to}"}
    except Exception as exc:  # noqa: B001
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)
