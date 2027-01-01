# app/core/neurocad_billing/module.py — «Тарифы Нейрокад» (экономика neurocad.ru)
#
# Тарифы: base (Базовый, не активирован → LLM запрещён), payg (Фактический —
# системный ключ, токены + наценка), daily (Дневной — свой ключ, 50 ₽/день),
# month (Месячный — свой ключ, 500 ₽/мес), partner (Партнёр — бесплатно).
# Цены токенов моделей (input/output/cache) — версионные (effective_from).
#
#   GET  /api/neurocad-billing/tariffs        — все тарифы (версии на сегодня)
#   GET  /api/neurocad-billing/me             — тариф пользователя + стоимость
#   POST /api/neurocad-billing/tariff         — выбрать тариф {code}
#   GET  /api/neurocad-billing/prices         — цены токенов моделей
#   POST /api/neurocad-billing/tariffs        — новая версия тарифа (админ)
#   POST /api/neurocad-billing/prices         — новая версия цены токенов (админ)
#   POST /api/neurocad-billing/quote          — посчитать списание за usage
#   POST /api/neurocad-billing/charge         — списать за usage (payg)
#   GET  /api/neurocad-billing/can-use        — можно ли пользователю к LLM

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from neurocad_dev.back.auth.models import User

from billing_core.deps import current_admin, current_user_required, session_dep
from . import service
from .models import ModelPrice, Tariff

MODULE_NAME = "neurocad_billing"
TITLE = "Тарифы Нейрокад"
VERSION = "0.1.0"
DESCRIPTION = "Тарифы neurocad.ru (base/payg/daily/month/partner), цены токенов моделей, списание и доступ к LLM"
ICON = "card"
UI_PATH = "/neurocad-billing"
MENU_SCREEN = False

#: вкладка «Тариф» в «Профиле пользователя» (слот profile.tabs)
EXTENDS = [
    {
        "slot": "profile.tabs",
        "key": "neurocad_billing",
        "title": "Тариф",
        "icon": "card",
        "order": 10,
        "screen": "neurocad_billing",
    },
    {
        "slot": "overview.widgets",
        "key": "neurocad_billing",
        "title": "Мой тариф",
        "icon": "card",
        "order": 20,
        "screen": "tariff_widget",
    },
]

router = APIRouter(prefix="/api/neurocad-billing", tags=["neurocad_billing"])


def _now() -> datetime:
    return datetime.now(UTC)


@router.get("/tariffs")
async def tariffs(
    session: AsyncSession = Depends(session_dep),  # noqa: B008
) -> dict[str, Any]:
    """Действующие (на сегодня) версии всех тарифов."""
    codes = ["base", "payg", "daily", "month"]  # «Партнёр» исключён из выбора
    out: list[dict[str, Any]] = []
    now = _now()
    for code in codes:
        ver = await service._tariff_version(session, code, now)
        if ver is not None:
            out.append(service._tariff_dict(ver))
    return {"items": out}


@router.get("/token-prices")
async def token_prices(
    session: AsyncSession = Depends(session_dep),  # noqa: B008
) -> dict[str, Any]:
    """Публично: стоимость токенов системного ключа (₽ за 1 млн), один столбец.

    Без провайдера/модели. Для своего ключа цены не показываем (зависят от модели).
    """
    items = await service.token_prices_public(session)
    return {"items": items, "currency": "RUB", "unit": "1M"}


@router.get("/me")
async def my_tariff(
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    user: User = Depends(current_user_required),  # noqa: B008
) -> dict[str, Any]:
    """Тариф пользователя + его стоимость на сегодня."""
    t = await service.tariff_for_user(session, int(user.id))
    return t


@router.post("/tariff")
async def choose_tariff(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    user: User = Depends(current_user_required),  # noqa: B008
) -> dict[str, Any]:
    """Выбрать тариф {code}. Доступно base/payg/daily/month (partner — админ)."""
    try:
        data = await request.json()
    except Exception:  # noqa: BLE001
        data = {}
    code = str(data.get("code") or "").strip().lower()
    if code not in ("base", "payg", "daily", "month"):
        return {"ok": False, "detail": "Неизвестный тариф"}
    await service.set_tariff_code(session, int(user.id), code)
    return {"ok": True, "code": code}


@router.get("/prices")
async def prices(
    provider: str = "deepseek",
    model: str = "",
    session: AsyncSession = Depends(session_dep),  # noqa: B008
) -> dict[str, Any]:
    """Цены токенов модели (на сегодня)."""
    now = _now()
    rows = (
        await session.execute(
            select(ModelPrice)
            .where(ModelPrice.provider == provider, ModelPrice.model == model)
            .order_by(ModelPrice.token_kind, ModelPrice.effective_from.asc())
        )
    ).scalars().all()
    out: dict[str, float] = {}
    for r in rows:
        out[r.token_kind] = float(r.usd_per_1m or 0)
    return {"provider": provider, "model": model, "prices_usd_per_1m": out}


@router.post("/tariffs")
async def save_tariff(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
) -> dict[str, Any]:
    """Новая версия тарифа (админ): {code, title, period, price_rub, markup_pct, effective_from}."""
    try:
        d = await request.json()
    except Exception:  # noqa: BLE001
        d = {}
    code = str(d.get("code") or "").strip().lower()
    if code not in ("base", "payg", "daily", "month", "partner"):
        return {"ok": False, "detail": "Неизвестный тариф"}
    eff = d.get("effective_from")
    when = _parse_dt(eff) or _now()
    row = Tariff(
        code=code,
        title=str(d.get("title") or ""),
        period=str(d.get("period") or "none"),
        price_rub=int(d.get("price_rub") or 0),
        markup_pct=int(d.get("markup_pct") or 0),
        effective_from=when,
        is_active=True,
        description=str(d.get("description") or ""),
        updated_at=_now(),
    )
    session.add(row)
    await session.commit()
    return {"ok": True, "id": row.id}


@router.post("/prices")
async def save_price(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
) -> dict[str, Any]:
    """Новая версия цены токенов (админ): {provider, model, token_kind, usd_per_1m, effective_from}."""
    try:
        d = await request.json()
    except Exception:  # noqa: BLE001
        d = {}
    when = _parse_dt(d.get("effective_from")) or _now()
    row = ModelPrice(
        provider=str(d.get("provider") or "deepseek"),
        model=str(d.get("model") or ""),
        token_kind=str(d.get("token_kind") or "input"),
        usd_per_1m=float(d.get("usd_per_1m") or 0),
        effective_from=when,
        updated_at=_now(),
    )
    session.add(row)
    await session.commit()
    return {"ok": True, "id": row.id}


@router.post("/quote")
async def quote(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    user: User = Depends(current_user_required),  # noqa: B008
) -> dict[str, Any]:
    """Посчитать стоимость ответа LLM по тарифу пользователя (без списания)."""
    d = await _json(request)
    return await service.usage_price_rub(
        session,
        user_id=int(user.id),
        provider=str(d.get("provider") or "deepseek"),
        model=str(d.get("model") or ""),
        usage=d.get("usage") or {},
    )


@router.post("/charge")
async def charge(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    user: User = Depends(current_user_required),  # noqa: B008
) -> dict[str, Any]:
    """Списать за usage по тарифу (payg — токены с наценкой)."""
    d = await _json(request)
    return await service.charge_usage(
        session,
        user_id=int(user.id),
        provider=str(d.get("provider") or "deepseek"),
        model=str(d.get("model") or ""),
        usage=d.get("usage") or {},
        ref_id=str(d.get("ref_id") or ""),
    )


@router.get("/can-use")
async def can_use(
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    user: User = Depends(current_user_required),  # noqa: B008
) -> dict[str, Any]:
    """Можно ли пользователю обращаться к LLM (тариф активирован?)."""
    ok, reason = await service.can_use_llm(session, int(user.id))
    return {"allowed": ok, "reason": reason}


def _parse_dt(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        s = str(value).replace("Z", "+00:00")
        dt = datetime.fromisoformat(s)
        return dt.astimezone(UTC) if dt.tzinfo else dt.replace(tzinfo=UTC)
    except Exception:  # noqa: BLE001
        return None


async def _json(request: Request) -> dict[str, Any]:
    try:
        d = await request.json()
        return d if isinstance(d, dict) else {}
    except Exception:  # noqa: BLE001
        return {}
