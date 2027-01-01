# aai_core/wallet.py
#
# Кошелёк и журнал проводок (ядро учёта, универсально для любых модулей).
#
# Владелец кошелька — модуль billing. Здесь только механика:
#   • ``credit()`` — начисление (topup/promo/bonus/refund): баланс растёт;
#   • ``spend()``  — списание (charge): баланс уменьшается, но НЕ ниже нуля
#     (списываем min(баланс, сумма) — «в ноль», долг не копим);
#   • ``balance()`` / ``history()`` — чтение;
#   • идемпотентность по ``ref`` (``(ref_type, ref_id)``): повторное
#     начисление/списание с тем же ref не создаёт вторую проводку.
#
# Каждая операция — одна строка ``WalletTransaction`` (журнал) плюс кэш
# баланса в ``Wallet``. Функции работают в переданной сессии и не коммитят
# (коммит — на вызывающем).

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import Wallet, WalletTransaction

__all__ = [
    "KINDS",
    "get_wallet",
    "balance",
    "find_ref",
    "credit",
    "spend",
    "history",
    "daily_summary",
]

#: Виды проводок: начисление / списание.
KINDS = ("topup", "promo", "bonus", "refund", "charge")


def _naive(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.astimezone(UTC).replace(tzinfo=None) if value.tzinfo else value


async def get_wallet(session: AsyncSession, user_id: int, create: bool = False) -> Wallet | None:
    """Кошелёк пользователя (создаётся при create=True)."""
    wal = (
        await session.execute(select(Wallet).where(Wallet.user_id == user_id))
    ).scalars().first()
    if wal is None and create:
        wal = Wallet(user_id=user_id, balance_kopecks=0)
        session.add(wal)
        await session.flush()
    return wal


async def balance(session: AsyncSession, user_id: int) -> int:
    """Баланс пользователя в копейках (0, если кошелька нет)."""
    wal = await get_wallet(session, user_id)
    return int(wal.balance_kopecks or 0) if wal is not None else 0


async def find_ref(
    session: AsyncSession, ref_type: str, ref_id: str
) -> WalletTransaction | None:
    """Найти проводку по ссылке на источник (для идемпотентности)."""
    if not ref_type or not ref_id:
        return None
    return (
        await session.execute(
            select(WalletTransaction)
            .where(WalletTransaction.ref_type == ref_type, WalletTransaction.ref_id == str(ref_id))
            .order_by(WalletTransaction.id)
            .limit(1)
        )
    ).scalars().first()


async def _apply(
    session: AsyncSession,
    user_id: int,
    amount_kopecks: int,
    *,
    kind: str,
    service: str = "",
    description: str = "",
    ref_type: str = "",
    ref_id: str = "",
    meta: dict[str, Any] | None = None,
    cost_kopecks: int = 0,
    payment_id: int | None = None,
) -> WalletTransaction | None:
    """Записать проводку и обновить баланс. Возвращает проводку или None."""
    if amount_kopecks == 0:
        return None
    if ref_type and ref_id:
        if await find_ref(session, ref_type, str(ref_id)) is not None:
            return None  # уже было — идемпотентно

    wal = await get_wallet(session, user_id, create=True)
    assert wal is not None
    now = datetime.now(UTC)

    if amount_kopecks > 0:
        new_balance = int(wal.balance_kopecks or 0) + amount_kopecks
        wal.balance_kopecks = new_balance
        if kind in ("topup", "promo", "bonus"):
            wal.topped_up_kopecks = int(wal.topped_up_kopecks or 0) + amount_kopecks
    else:
        # списание: не уходим в минус — «в ноль»
        available = int(wal.balance_kopecks or 0)
        debited = min(-amount_kopecks, max(0, available))
        amount_kopecks = -debited
        new_balance = available - debited
        wal.balance_kopecks = new_balance
        wal.spent_kopecks = int(wal.spent_kopecks or 0) + debited
        if debited == 0:
            return None

    wal.updated_at = now

    tx = WalletTransaction(
        user_id=user_id,
        ts=now,
        kind=kind,
        service=service[:64],
        amount_kopecks=amount_kopecks,
        balance_after=new_balance,
        cost_kopecks=int(cost_kopecks or 0),
        description=(description or "")[:255],
        payment_id=payment_id,
        ref_type=ref_type[:16],
        ref_id=str(ref_id)[:64],
        meta=_json(meta),
    )
    session.add(tx)
    await session.flush()
    return tx


def _json(meta: dict[str, Any] | None) -> str:
    if not meta:
        return ""
    import json

    try:
        return json.dumps(meta, ensure_ascii=False)[:4000]
    except Exception:  # noqa: BLE001
        return ""


async def credit(
    session: AsyncSession,
    user_id: int,
    amount_kopecks: int,
    *,
    kind: str = "topup",
    service: str = "",
    description: str = "",
    ref_type: str = "",
    ref_id: str = "",
    meta: dict[str, Any] | None = None,
    payment_id: int | None = None,
) -> WalletTransaction | None:
    """Начислить на счёт (topup/promo/bonus/refund). Идемпотентно по ref."""
    if amount_kopecks <= 0:
        return None
    return await _apply(
        session, user_id, int(amount_kopecks), kind=kind, service=service,
        description=description, ref_type=ref_type, ref_id=ref_id, meta=meta,
        payment_id=payment_id,
    )


async def spend(
    session: AsyncSession,
    user_id: int,
    amount_kopecks: int,
    *,
    kind: str = "charge",
    service: str = "",
    description: str = "",
    ref_type: str = "",
    ref_id: str = "",
    meta: dict[str, Any] | None = None,
    cost_kopecks: int = 0,
) -> WalletTransaction | None:
    """Списать со счёта (charge). Не уходит в минус: списывается min(баланс, сумма).

    Возвращает проводку (в ней ``amount_kopecks`` — фактически списанное
    со знаком минус) или None, если списывать нечего / повтор по ref.
    """
    if amount_kopecks <= 0:
        return None
    return await _apply(
        session, user_id, -int(amount_kopecks), kind=kind, service=service,
        description=description, ref_type=ref_type, ref_id=ref_id, meta=meta,
        cost_kopecks=cost_kopecks,
    )


async def history(
    session: AsyncSession,
    user_id: int,
    *,
    limit: int = 100,
    offset: int = 0,
    kind: str | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
) -> list[WalletTransaction]:
    """Проводки пользователя (новые первыми)."""
    q = select(WalletTransaction).where(WalletTransaction.user_id == user_id)
    if kind:
        q = q.where(WalletTransaction.kind == kind)
    if since is not None:
        q = q.where(WalletTransaction.ts >= _naive(since))
    if until is not None:
        q = q.where(WalletTransaction.ts < _naive(until))
    q = q.order_by(WalletTransaction.ts.desc(), WalletTransaction.id.desc())
    q = q.limit(max(1, min(limit, 500))).offset(max(0, offset))
    return list((await session.execute(q)).scalars().all())


async def daily_summary(
    session: AsyncSession,
    user_id: int,
    *,
    days: int = 30,
) -> list[dict[str, Any]]:
    """Сводка проводок по дням (для экрана «Баланс»): списания — одной строкой.

    Возвращает список ``{day, charged_kopecks, credited_kopecks, count}``
    (новые дни первыми), где ``charged_kopecks`` > 0 — сумма списаний за день.
    """
    since = datetime.now(UTC).replace(tzinfo=None) - _timedelta(days)
    rows = (
        await session.execute(
            select(WalletTransaction).where(
                WalletTransaction.user_id == user_id, WalletTransaction.ts >= since
            )
        )
    ).scalars().all()
    days_map: dict[str, dict[str, Any]] = {}
    for tx in rows:
        day = _naive(tx.ts).strftime("%Y-%m-%d") if tx.ts else ""
        item = days_map.setdefault(day, {"day": day, "charged_kopecks": 0, "credited_kopecks": 0, "count": 0})
        if tx.amount_kopecks < 0:
            item["charged_kopecks"] += -tx.amount_kopecks
        else:
            item["credited_kopecks"] += tx.amount_kopecks
        item["count"] += 1
    out = sorted(days_map.values(), key=lambda x: x["day"], reverse=True)
    return out


def _timedelta(days: int):
    from datetime import timedelta

    return timedelta(days=days)
