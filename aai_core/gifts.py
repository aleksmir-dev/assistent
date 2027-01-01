# aai_core/gifts.py
#
# Подарок при регистрации и автопродление Pro с личного счёта
# (порт app/signup_gift.py и app/auto_renew.py assistent-ai.ru).
# Используется модулями: биллинг, подарки, платежи.

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from neurocad_dev.back.auth.models import User

from .models import ClientProfile as Profile, Wallet, WalletTransaction

GIFT_PRO_DAYS = 3
GIFT_TOKENS = 1_000_000
LEGACY_GIFT_TOKENS = 10_000_000
LEGACY_GIFT_UNTIL = "2026-12-14"
PRO_PRICE_KOPECKS = 50_000

__all__ = [
    "GIFT_PRO_DAYS", "GIFT_TOKENS", "PRO_PRICE_KOPECKS",
    "grant_signup_gift", "is_gift_pro", "gift_limit", "try_renew",
]


async def _profile(session: AsyncSession, user_id: int) -> Profile | None:
    return (
        await session.execute(select(Profile).where(Profile.user_id == user_id))
    ).scalars().first()


async def grant_signup_gift(session: AsyncSession, user: User) -> bool:
    """Выдать новому пользователю пробный Pro (3 дня). Идемпотентно."""
    from .models import ClientEvent

    prof = await _profile(session, user.id)
    if prof is None:
        prof = Profile(user_id=user.id)
        session.add(prof)
        await session.flush()
    now = datetime.now(UTC)
    if prof.pro_until is not None:
        until = prof.pro_until if prof.pro_until.tzinfo else prof.pro_until.replace(tzinfo=UTC)
        if until > now:
            return False
    prof.pro_until = now + timedelta(days=GIFT_PRO_DAYS)
    prof.pro_period_start = now
    prof.plan = "pro"
    session.add(ClientEvent(
        user_id=user.id, email=user.email, kind="gift",
        detail=f"Подарок: PRO на {GIFT_PRO_DAYS} дня", ts=int(now.timestamp()),
    ))
    await session.commit()
    return True


async def is_gift_pro(session: AsyncSession, user: User) -> bool:
    """Активен ли у пользователя именно подарок (а не оплаченный Pro)."""
    from .models import ClientEvent

    prof = await _profile(session, user.id)
    if prof is None or prof.pro_until is None:
        return False
    now = datetime.now(UTC)
    until = prof.pro_until if prof.pro_until.tzinfo else prof.pro_until.replace(tzinfo=UTC)
    if until <= now:
        return False
    row = (
        await session.execute(
            select(ClientEvent).where(ClientEvent.user_id == user.id, ClientEvent.kind == "gift")
            .order_by(ClientEvent.ts.desc()).limit(1)
        )
    ).scalars().first()
    if row is None:
        return False
    return (now.timestamp() - int(row.ts or 0)) < 31 * 86400


async def gift_limit(session: AsyncSession, user: User) -> int:
    if not await is_gift_pro(session, user):
        return 0
    try:
        cut = datetime.fromisoformat(LEGACY_GIFT_UNTIL).replace(tzinfo=UTC)
        created = user.created_at
        if created is not None:
            if created.tzinfo is None:
                created = created.replace(tzinfo=UTC)
            if created < cut:
                return LEGACY_GIFT_TOKENS
    except Exception:  # noqa: BLE001
        pass
    return GIFT_TOKENS


async def try_renew(session: AsyncSession, user: User) -> bool:
    """Автопродление PRO с личного счёта (500 ₽ → +30 дней). True — продлили."""
    prof = await _profile(session, user.id)
    if prof is None or not int(prof.auto_renew or 0):
        return False
    wallet = (
        await session.execute(select(Wallet).where(Wallet.user_id == user.id))
    ).scalars().first()
    if wallet is None or int(wallet.balance_kopecks or 0) < PRO_PRICE_KOPECKS:
        return False
    now = datetime.now(UTC)
    until = prof.pro_until
    if until is not None and until.tzinfo is None:
        until = until.replace(tzinfo=UTC)
    base = until if (until and until > now) else now
    wallet.balance_kopecks = int(wallet.balance_kopecks or 0) - PRO_PRICE_KOPECKS
    wallet.spent_kopecks = int(wallet.spent_kopecks or 0) + PRO_PRICE_KOPECKS
    prof.pro_until = base + timedelta(days=30)
    prof.plan = "pro"
    prof.pro_period_start = now
    session.add(WalletTransaction(
        user_id=user.id, kind="charge", service="pro_renew",
        amount_kopecks=-PRO_PRICE_KOPECKS, balance_after=wallet.balance_kopecks,
        description="Автопродление тарифа PRO на 30 дней",
    ))
    await session.commit()
    return True
