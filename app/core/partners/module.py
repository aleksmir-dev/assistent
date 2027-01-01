# app/core/partners/module.py
#
# ``/api/partners/*`` — партнёрская программа (порт app/partners.py +
# app/api_partners.py assistent-ai.ru).
#
#   GET  /api/partners/me                 — кабинет партнёра (код, ссылка, статистика)
#   POST /api/partners/payout             — заявка на вывод {details}
#   GET  /api/partners/summary            — публичные условия программы
#   GET  /api/partners/admin              — список партнёров и выплат (админ)
#   POST /api/partners/admin/payout/{id}  — подтвердить/отклонить выплату
#
# Два уровня: L1 — 20%, L2 — 10%; начисления — с реальных платежей Pro.
# Реферал клиента хранится в aai_profiles.referrer (код партнёра).

from __future__ import annotations

import secrets
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from neurocad_dev.back.auth.models import User

from aai_core.deps import current_admin, current_user_required, ensure_profile, session_dep
from aai_core.models import Partner, PartnerEarning, PartnerPayout, ClientProfile as Profile

TITLE = "Партнёрская программа"
VERSION = "0.1.0"
DESCRIPTION = "Реферальные коды, два уровня начислений, выплаты"
ICON = "handshake"
UI_PATH = "/partners"
MENU_SCREEN = True

SITE = "https://new.assistent-ai.ru"
L1_PERCENT = 20
L2_PERCENT = 10
MIN_PAYOUT_KOPECKS = 100_000

router = APIRouter(tags=["partners"])


def _new_code() -> str:
    alphabet = "abcdefghjkmnpqrstuvwxyz23456789"
    return "".join(secrets.choice(alphabet) for _ in range(8))  # noqa: S311


async def get_partner(session: AsyncSession, user_id: int) -> Partner | None:
    return (
        await session.execute(select(Partner).where(Partner.user_id == user_id))
    ).scalars().first()


async def by_code(session: AsyncSession, code: str) -> Partner | None:
    code = (code or "").strip().lower()
    if not code:
        return None
    return (
        await session.execute(select(Partner).where(Partner.code == code))
    ).scalars().first()


async def ensure_partner(session: AsyncSession, user: User) -> Partner:
    p = await get_partner(session, user.id)
    if p is not None:
        return p
    for _ in range(10):
        code = _new_code()
        if await by_code(session, code) is None:
            break
    else:
        code = secrets.token_hex(6)
    p = Partner(user_id=user.id, code=code)
    session.add(p)
    await session.commit()
    await session.refresh(p)
    return p


async def credits_for_payment(session: AsyncSession, client: User, payment_id: int, amount_kopecks: int) -> list[dict]:
    """Начислить партнёрам за оплату клиента (L1 20%, L2 10%)."""
    prof = (
        await session.execute(select(Profile).where(Profile.user_id == client.id))
    ).scalars().first()
    ref = (prof.referrer if prof else "") or ""
    ref = ref.strip().lower()
    if not ref or amount_kopecks <= 0:
        return []
    l1 = await by_code(session, ref)
    if l1 is None or not l1.is_active:
        return []
    out: list[dict] = []
    now = datetime.now(UTC)
    amt1 = amount_kopecks * L1_PERCENT // 100
    if amt1 > 0:
        session.add(PartnerEarning(
            partner_id=l1.id, client_user_id=client.id, payment_id=payment_id,
            level=1, amount_kopecks=amt1, base_kopecks=amount_kopecks,
            percent=L1_PERCENT, created_at=now,
        ))
        l1.balance_kopecks = int(l1.balance_kopecks or 0) + amt1
        out.append({"partner": l1.code, "level": 1, "amount": amt1})
    l1_user = await session.get(User, l1.user_id)
    l1_prof = (
        await session.execute(select(Profile).where(Profile.user_id == l1.user_id))
    ).scalars().first()
    up_ref = ((l1_prof.referrer if l1_prof else "") or "").strip().lower() if l1_user else ""
    if up_ref:
        l2 = await by_code(session, up_ref)
        if l2 is not None and l2.is_active and l2.id != l1.id:
            amt2 = amount_kopecks * L2_PERCENT // 100
            if amt2 > 0:
                session.add(PartnerEarning(
                    partner_id=l2.id, client_user_id=client.id, payment_id=payment_id,
                    level=2, amount_kopecks=amt2, base_kopecks=amount_kopecks,
                    percent=L2_PERCENT, created_at=now,
                ))
                l2.balance_kopecks = int(l2.balance_kopecks or 0) + amt2
                l2.l2_count = int(l2.l2_count or 0) + 1
                out.append({"partner": l2.code, "level": 2, "amount": amt2})
    await session.commit()
    return out


async def bind_referrer(session: AsyncSession, user: User, code: str) -> bool:
    """Закрепить партнёра за новым клиентом."""
    code = (code or "").strip().lower()
    if not code:
        return False
    p = await by_code(session, code)
    if p is None or not p.is_active or p.user_id == user.id:
        return False
    prof = await ensure_profile(session, user)
    if prof.referrer:
        return False
    prof.referrer = code
    p.l1_count = int(p.l1_count or 0) + 1
    await session.commit()
    return True


async def _stats(session: AsyncSession, partner: Partner) -> dict:
    rows = (
        await session.execute(
            select(PartnerEarning.level, func.count(), func.sum(PartnerEarning.amount_kopecks))
            .where(PartnerEarning.partner_id == partner.id)
            .group_by(PartnerEarning.level)
        )
    ).all()
    by_level = {int(lv): {"count": int(c or 0), "sum": int(s or 0)} for lv, c, s in rows}
    earned = sum(v["sum"] for v in by_level.values())
    clients = (
        await session.execute(select(func.count()).select_from(Profile).where(Profile.referrer == partner.code))
    ).scalar() or 0
    return {
        "code": partner.code,
        "link": f"{SITE}/?ref={partner.code}",
        "l1": {
            "clients": int(clients),
            "paid": by_level.get(1, {}).get("count", 0),
            "earned_kopecks": by_level.get(1, {}).get("sum", 0),
            "percent": L1_PERCENT,
        },
        "l2": {
            "clients": int(partner.l2_count or 0),
            "paid": by_level.get(2, {}).get("count", 0),
            "earned_kopecks": by_level.get(2, {}).get("sum", 0),
            "percent": L2_PERCENT,
        },
        "earned_kopecks": earned,
        "balance_kopecks": int(partner.balance_kopecks or 0),
        "paid_kopecks": int(partner.paid_kopecks or 0),
        "min_payout_kopecks": MIN_PAYOUT_KOPECKS,
        "can_withdraw": int(partner.balance_kopecks or 0) >= MIN_PAYOUT_KOPECKS,
    }


@router.get("/api/partners/me")
async def my_partner(
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    user: User = Depends(current_user_required),  # noqa: B008
):
    p = await ensure_partner(session, user)
    data = await _stats(session, p)
    payouts = (
        await session.execute(
            select(PartnerPayout).where(PartnerPayout.partner_id == p.id).order_by(PartnerPayout.id.desc()).limit(20)
        )
    ).scalars().all()
    data["payouts"] = [
        {
            "id": x.id,
            "amount": int(x.amount_kopecks or 0) / 100,
            "status": x.status,
            "created_at": x.created_at.strftime("%d.%m.%Y") if x.created_at else "",
        }
        for x in payouts
    ]
    return data


@router.post("/api/partners/payout")
async def request_payout(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    user: User = Depends(current_user_required),  # noqa: B008
):
    p = await get_partner(session, user.id)
    if p is None:
        return JSONResponse({"detail": "Вы ещё не партнёр"}, status_code=400)
    try:
        data = await request.json()
    except Exception:  # noqa: BLE001
        data = {}
    details = str(data.get("details") or "").strip()
    if len(details) < 5:
        return JSONResponse({"detail": "Укажите карту или телефон для СБП"}, status_code=400)
    balance = int(p.balance_kopecks or 0)
    if balance < MIN_PAYOUT_KOPECKS:
        return JSONResponse({"detail": f"Минимум для вывода — {MIN_PAYOUT_KOPECKS // 100} ₽"}, status_code=400)
    p.payout_details = details[:200]
    p.balance_kopecks = 0
    session.add(PartnerPayout(
        partner_id=p.id, amount_kopecks=balance, details=details[:200], status="pending",
    ))
    await session.commit()
    return {"ok": True, "amount": balance / 100}


@router.get("/api/partners/summary")
async def public_summary(session: AsyncSession = Depends(session_dep)):  # noqa: B008
    total = (await session.execute(select(func.count()).select_from(Partner))).scalar() or 0
    paid = (
        await session.execute(
            select(func.coalesce(func.sum(PartnerPayout.amount_kopecks), 0))
            .where(PartnerPayout.status == "done")
        )
    ).scalar() or 0
    return {
        "l1_percent": L1_PERCENT,
        "l2_percent": L2_PERCENT,
        "min_payout_rub": MIN_PAYOUT_KOPECKS // 100,
        "partners": int(total),
        "paid_rub": int(paid) / 100,
        "price_rub": 500,
    }


@router.get("/api/partners/admin")
async def admin_list(
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    rows = (
        await session.execute(
            select(Partner, User.email)
            .join(User, User.id == Partner.user_id, isouter=True)
            .order_by(Partner.balance_kopecks.desc())
        )
    ).all()
    items = [
        {
            "id": p.id,
            "email": email or "",
            "code": p.code,
            "link": f"{SITE}/?ref={p.code}",
            "clients": int(p.l1_count or 0),
            "l2": int(p.l2_count or 0),
            "balance": int(p.balance_kopecks or 0) / 100,
            "paid": int(p.paid_kopecks or 0) / 100,
            "active": bool(p.is_active),
        }
        for p, email in rows
    ]
    pending = (
        await session.execute(
            select(PartnerPayout).where(PartnerPayout.status == "pending").order_by(PartnerPayout.id.desc())
        )
    ).scalars().all()
    return {
        "partners": items,
        "payouts": [
            {
                "id": x.id,
                "partner_id": x.partner_id,
                "amount": int(x.amount_kopecks or 0) / 100,
                "details": x.details,
                "created_at": x.created_at.strftime("%d.%m %H:%M") if x.created_at else "",
            }
            for x in pending
        ],
    }


@router.post("/api/partners/admin/payout/{payout_id}")
async def admin_decide_payout(
    payout_id: int,
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    try:
        data = await request.json()
    except Exception:  # noqa: BLE001
        data = {}
    action = str(data.get("action") or "done")
    x = await session.get(PartnerPayout, payout_id)
    if x is None:
        return JSONResponse({"detail": "not found"}, status_code=404)
    p = await session.get(Partner, x.partner_id)
    if action == "done":
        x.status = "done"
        x.paid_at = datetime.now(UTC)
        if p is not None:
            p.paid_kopecks = int(p.paid_kopecks or 0) + int(x.amount_kopecks or 0)
    else:
        x.status = "rejected"
        x.comment = str(data.get("comment") or "")[:200]
        if p is not None:
            p.balance_kopecks = int(p.balance_kopecks or 0) + int(x.amount_kopecks or 0)
    await session.commit()
    return {"ok": True, "status": x.status}
