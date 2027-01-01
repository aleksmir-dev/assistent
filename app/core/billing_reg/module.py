# app/core/billing_reg/module.py
#
# Модуль ``billing_reg`` — ЯДРО учёта: кошелёк, журнал проводок, прайс-данные,
# промокоды. Универсально для любого модуля-потребителя; ассистент-специфика
# (цены DeepSeek, лимиты чата, экран «Баланс») — в модуле ``assistent-billing``.
#
# Все маршруты — под собственным префиксом ``/api/billing/*``.
#
#   GET  /api/billing/balance         — баланс пользователя (₽)
#   GET  /api/billing/history         — журнал проводок (начисления/списания)
#   GET  /api/billing/days?days=30    — сводка по дням (списания одной строкой)
#   GET  /api/billing/days/{day}      — детализация дня: проводки + расходы usage
#   GET  /api/billing/pricing         — прайс (админ)
#   PUT  /api/billing/pricing         — сохранить прайс (админ)
#   GET  /api/billing/status          — статус для адаптера форм (совместимость)
#
# Сервисный слой (для других модулей): ``billing.credit/spend/balance``
# из ``billing_core.ledger``; событие ``usage`` (billing_core.events) слушает
# подписчик, который считает цену по прайсу (в ассистенте — assistent-billing).
#
# Данные: billing_counts + billing_count_transactions (журнал)
#          + billing_usage_log (детализация расхода) + nc_settings (прайс).

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from neurocad_dev.back.auth.models import User
from neurocad_dev.back.settings_store import SettingsStore

from billing_core import pricing as pricing_mod
from billing_core import ledger as ledger
from billing_core.deps import (
    current_admin, current_user_required, ensure_profile, manager_of, session_dep,
)
from billing_core.helpers import as_utc, iso
from billing_core.models import ClientEvent, UsageLog, CountTransaction

TITLE = "Биллинг"
VERSION = "0.3.0"
DESCRIPTION = "Кошелёк, журнал проводок, промокоды, прайс"
ICON = "billing_count"
UI_PATH = "/billing"
MENU_SCREEN = True

#: точки расширения, в которые вписываемся (core.slots): вкладка в «Профиле»
EXTENDS = [
    {
        "slot": "profile.tabs",
        "key": "billing_reg",
        "title": "Тариф и списания",
        "icon": "card",
        "order": 30,
        "screen": "billing_reg",
    },
]


router = APIRouter(tags=["billing"])

#: Номинал промокода по умолчанию (1 код = 500 ₽).
#: ключ прайса в nc_settings (данные, не код)
PRICING_SETTING_KEY = "billing.pricing"


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


async def get_pricing(session: AsyncSession, settings=None) -> dict:
    """Прайс из nc_settings (billing.pricing) — или пустой DEFAULT."""
    try:
        store = SettingsStore(session, settings) if settings is not None else SettingsStore(session)
        raw = await store.get(PRICING_SETTING_KEY)
    except Exception:  # noqa: BLE001 — настроек может не быть
        raw = None
    if not raw:
        return pricing_mod.normalise(None)
    if isinstance(raw, (dict, list)):
        return pricing_mod.normalise(raw if isinstance(raw, dict) else None)
    return pricing_mod.from_json(str(raw))


async def _save_pricing(session: AsyncSession, settings, cfg: dict) -> None:
    store = SettingsStore(session, settings) if settings is not None else SettingsStore(session)
    await store.set(PRICING_SETTING_KEY, json.dumps(cfg, ensure_ascii=False))


def _tx_dict(tx: CountTransaction) -> dict:
    return {
        "id": tx.id,
        "ts": iso(as_utc(tx.ts)),
        "day": (as_utc(tx.ts).strftime("%Y-%m-%d") if tx.ts else ""),
        "kind": tx.kind,
        "service": tx.service,
        "amount_rub": round((tx.amount_kopecks or 0) / 100, 2),
        "amount_kopecks": int(tx.amount_kopecks or 0),
        "balance_after_rub": round((tx.balance_after or 0) / 100, 2),
        "cost_rub": round((tx.cost_kopecks or 0) / 10000, 4),
        "description": tx.description,
        "ref_type": tx.ref_type,
        "ref_id": tx.ref_id,
        "payment_id": tx.payment_id,
        "meta": _loads(tx.meta),
    }


def _loads(raw: str | None):
    if not raw:
        return None
    try:
        return json.loads(raw)
    except Exception:  # noqa: BLE001
        return None


def _usage_dict(u: UsageLog) -> dict:
    return {
        "id": u.id,
        "ts": iso(as_utc(u.ts)),
        "model": u.model,
        "input_tokens": int(u.input_tokens or 0),
        "output_tokens": int(u.output_tokens or 0),
        "cache_read_tokens": int(u.cache_read_tokens or 0),
        "cache_write_tokens": int(u.cache_write_tokens or 0),
        "cost_rub": round((u.cost_kopecks or 0) / 10000, 4),
        "kind": u.plan,
    }


# ---------------------------------------------------------------------------
# balance / history / days
# ---------------------------------------------------------------------------


@router.get("/api/billing/balance")
async def my_balance(
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    user: User = Depends(current_user_required),  # noqa: B008
):
    """Баланс пользователя. Без оценки «токенов» — только рубли."""
    wal = await ledger.get_count(session, user.id)
    bal = int(wal.balance_kopecks or 0) if wal is not None else 0
    return {
        "balance_rub": round(bal / 100, 2),
        "balance_kopecks": bal,
        "has_balance": bal > 0,
        "topped_up_rub": round((wal.topped_up_kopecks or 0) / 100, 2) if wal else 0.0,
        "spent_rub": round((wal.spent_kopecks or 0) / 100, 2) if wal else 0.0,
        "currency": "RUB",
    }


@router.get("/api/billing/history")
async def my_history(
    limit: int = 100,
    offset: int = 0,
    kind: str | None = None,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    user: User = Depends(current_user_required),  # noqa: B008
):
    """Журнал проводок: все начисления и списания пользователя (новые первыми)."""
    rows = await ledger.history(session, user.id, limit=limit, offset=offset, kind=kind)
    bal = await ledger.balance(session, user.id)
    return {
        "balance_rub": round(bal / 100, 2),
        "items": [_tx_dict(t) for t in rows],
        "limit": limit,
        "offset": offset,
    }


@router.get("/api/billing/days")
async def my_days(
    days: int = 30,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    user: User = Depends(current_user_required),  # noqa: B008
):
    """Сводка по дням: списания за день — одной строкой (для экрана «Баланс»)."""
    days = max(1, min(int(days or 30), 365))
    rows = await ledger.daily_summary(session, user.id, days=days)
    items = []
    for item in rows:
        charged = int(item["charged_kopecks"])
        credited = int(item["credited_kopecks"])
        items.append({
            "day": item["day"],
            "spent_rub": round(charged / 100, 2),
            "topped_up_rub": round(credited / 100, 2),
            "ops": int(item["count"]),
            "has_spending": charged > 0,
        })
    return {"days": days, "items": items}


@router.get("/api/billing/days/{day}")
async def my_day(
    day: str,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    user: User = Depends(current_user_required),  # noqa: B008
):
    """Детализация дня: проводки (списания/начисления) и расход по каждому запросу к модели."""
    try:
        start = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=UTC)
    except ValueError:
        return JSONResponse({"detail": "Формат даты: YYYY-MM-DD"}, status_code=400)
    end = start + timedelta(days=1)

    txs = (
        await session.execute(
            select(CountTransaction)
            .where(
                CountTransaction.user_id == user.id,
                CountTransaction.ts >= start.replace(tzinfo=None),
                CountTransaction.ts < end.replace(tzinfo=None),
            )
            .order_by(CountTransaction.ts.desc(), CountTransaction.id.desc())
        )
    ).scalars().all()
    usage = (
        await session.execute(
            select(UsageLog)
            .where(
                UsageLog.user_id == user.id,
                UsageLog.ts >= start, UsageLog.ts < end,
            )
            .order_by(UsageLog.ts.desc(), UsageLog.id.desc())
        )
    ).scalars().all()
    charged = sum(-t.amount_kopecks for t in txs if t.amount_kopecks < 0)
    credited = sum(t.amount_kopecks for t in txs if t.amount_kopecks > 0)
    return {
        "day": day,
        "spent_rub": round(charged / 100, 2),
        "topped_up_rub": round(credited / 100, 2),
        "transactions": [_tx_dict(t) for t in txs],
        "usage": [_usage_dict(u) for u in usage],
    }


@router.get("/api/billing/admin/balance")
async def admin_get_balance(
    user_id: int,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    """Суперадмин: текущий остаток баланса пользователя (руб)."""
    if user_id <= 0:
        return JSONResponse({"detail": "Не указан пользователь"}, status_code=400)
    before = await ledger.balance(session, int(user_id))
    return {"user_id": int(user_id), "balance_rub": round(before / 100, 2)}


@router.post("/api/billing/admin/balance")
async def admin_set_balance(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    admin: User = Depends(current_admin),  # noqa: B008
):
    """Суперадмин: вручную задать остаток баланса пользователю.

    Это НЕ приход и НЕ расход — корректировка остатка (проводка ``adjust``):
    ``topped_up`` и ``spent`` не меняются.
    Тело: ``{user_id: int, balance_rub: float}`` (остаток в рублях, >= 0).
    """
    try:
        data = await request.json()
    except Exception:  # noqa: BLE001
        data = {}
    data = data if isinstance(data, dict) else {}
    try:
        uid = int(data.get("user_id") or data.get("userId") or 0)
    except (TypeError, ValueError):
        uid = 0
    if uid <= 0:
        return JSONResponse({"detail": "Не указан пользователь"}, status_code=400)
    try:
        rub = float(data.get("balance_rub", data.get("balance", 0)) or 0)
    except (TypeError, ValueError):
        return JSONResponse({"detail": "Некорректный остаток"}, status_code=400)
    if rub < 0:
        return JSONResponse({"detail": "Остаток не может быть отрицательным"}, status_code=400)
    # пользователь должен существовать
    target = await session.get(User, uid)
    if target is None:
        return JSONResponse({"detail": "Пользователь не найден"}, status_code=404)
    await ensure_profile(session, target)
    before = await ledger.balance(session, uid)
    target_kop = int(round(rub * 100))
    tx = await ledger.adjust(
        session, uid, target_kop,
        description=f"Корректировка остатка администратором ({getattr(admin, 'username', 'admin')})",
        meta={"by": int(getattr(admin, "id", 0) or 0), "before_kopecks": before, "after_kopecks": target_kop},
    )
    await session.commit()
    after = await ledger.balance(session, uid)
    return {
        "status": "ok",
        "user_id": uid,
        "balance_rub": round(after / 100, 2),
        "before_rub": round(before / 100, 2),
        "tx_id": tx.id if tx else None,
    }


@router.get("/api/billing/pricing")
async def get_pricing_endpoint(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    cfg = await get_pricing(session, getattr(request.app.state, "settings", None))
    return {"pricing": cfg}


@router.put("/api/billing/pricing")
async def put_pricing_endpoint(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    try:
        data = await request.json()
    except Exception:  # noqa: BLE001
        data = {}
    raw = data.get("pricing") if isinstance(data, dict) and "pricing" in data else data
    cfg = pricing_mod.normalise(raw if isinstance(raw, dict) else None)
    await _save_pricing(session, getattr(request.app.state, "settings", None), cfg)
    return {"status": "ok", "pricing": cfg}


# ---------------------------------------------------------------------------
# совместимость: статус/лимиты (использовались адаптером форм и старым экраном)
# ---------------------------------------------------------------------------


@router.get("/api/billing/status")
async def status_compat(
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    user: User = Depends(current_user_required),  # noqa: B008
):
    bal = await ledger.balance(session, user.id)
    return {
        "id": user.id,
        "email": user.email,
        "username": user.username,
        "role": user.role,
        "is_verified": user.is_verified,
        "is_superuser": (user.role or "") == "admin",
        "plan": "balance" if bal > 0 else "free",
        "pro_until": None,
        "gift": False,
        "days_left": None,
        "balance_rub": round(bal / 100, 2),
    }


@router.get("/api/billing/limits")
async def limits_compat(
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    user: User = Depends(current_user_required),  # noqa: B008
):
    """Баланс и расход за 30 дней (старый путь — теперь без «остатка токенов»)."""
    bal = await ledger.balance(session, user.id)
    wal = await ledger.get_count(session, user.id)
    since = datetime.now(UTC) - timedelta(days=30)
    spent = (
        await session.execute(
            text(
                "select coalesce(sum(-amount_kopecks), 0) from billing_count_transactions "
                "where user_id = :u and amount_kopecks < 0 and ts >= :s"
            ),
            {"u": user.id, "s": since.replace(tzinfo=None)},
        )
    ).scalar() or 0
    return {
        "plan": "balance" if bal > 0 else "free",
        "balance_rub": round(bal / 100, 2),
        "spent_30d_rub": round(int(spent) / 100, 2),
        "spent_rub": round((wal.spent_kopecks or 0) / 100, 2) if wal else 0.0,
    }
