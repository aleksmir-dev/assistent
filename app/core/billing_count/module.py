# app/core/billing_count/module.py
#
# ``/api/billing-count/*`` — личный счёт пользователя (порт app/api_count.py).
#
# Счёт нужен для функций вне тарифа Pro (транскрибация, картинки и т.п.):
# списание — по фактической себестоимости с наценкой 100%.
#
#   GET  /api/billing-count/me             — баланс и последние операции
#   GET  /api/billing-count/history        — сводная история (события, платежи, кошелёк)
#   POST /api/billing-count/receipt        — выслать чек по пополнению
#   POST /api/billing-count/resend-email   — отправить письмо из истории заново
#   POST /api/billing-count/topup/create   — создать платёж на пополнение
#   POST /api/billing-count/charge         — списать за услугу (себестоимость × 2)
#   GET  /api/billing-count/settings       — автопродление и баланс
#   POST /api/billing-count/settings       — включить/выключить автопродление

from __future__ import annotations

import time
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from neurocad_dev.back.auth.models import User

from billing_core.deps import current_user_required, ensure_profile, session_dep
from billing_core.models import ClientEvent, Payment, Count, CountTransaction

TITLE = "Личный счёт"
VERSION = "0.1.0"
DESCRIPTION = "Баланс, история операций, пополнения, списания за услуги"
ICON = "card"
UI_PATH = "/billing-count"
MENU_SCREEN = True

#: точки расширения, в которые вписываемся (core.slots): вкладка в «Профиле»
EXTENDS = [
    {
        "slot": "profile.tabs",
        "key": "billing_count",
        "title": "Баланс и тариф",
        "icon": "card",
        "order": 20,
        "screen": "billing_count",
    },
    {
        "slot": "overview.widgets",
        "key": "billing_count",
        "title": "Личный счёт",
        "icon": "card",
        "order": 10,
        "screen": "balance_widget",
    },
]


MARKUP = 2.0

router = APIRouter(prefix="/api/billing-count", tags=["billing_count"])


async def get_count(session: AsyncSession, user_id: int) -> Count:
    wal = (
        await session.execute(select(Count).where(Count.user_id == user_id))
    ).scalars().first()
    if wal is None:
        wal = Count(user_id=user_id, balance_kopecks=0)
        session.add(wal)
        await session.commit()
        await session.refresh(wal)
    return wal


def price_kopecks(cost_kopecks: int) -> int:
    return int(round(cost_kopecks * MARKUP))


def _kind_title(kind: str) -> str:
    return {
        "register": "Регистрация",
        "login": "Вход в аккаунт",
        "pro_on": "Активация Pro",
        "pro_off": "Окончание Pro",
        "gift": "Подарок Pro",
        "payment": "Платёж",
        "verify": "Подтверждение email",
        "verify_resend": "Повторное письмо",
        "email": "Письмо от сервиса",
        "email_sent": "Письмо клиенту",
        "receipt": "Чек по оплате",
    }.get(kind, kind)


def _to_ts(value) -> int:
    if not value:
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    try:
        return int(value.timestamp())
    except Exception:  # noqa: BLE001
        return 0


@router.get("/me")
async def my_count(
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    user: User = Depends(current_user_required),  # noqa: B008
):
    wal = await get_count(session, user.id)
    ops = (
        await session.execute(
            select(CountTransaction).where(CountTransaction.user_id == user.id)
            .order_by(CountTransaction.ts.desc()).limit(50)
        )
    ).scalars().all()
    return {
        "balance_rub": round((wal.balance_kopecks or 0) / 100, 2),
        "topped_up_rub": round((wal.topped_up_kopecks or 0) / 100, 2),
        "spent_rub": round((wal.spent_kopecks or 0) / 100, 2),
        "operations": [
            {
                "id": t.id,
                "ts": t.ts.strftime("%d.%m.%Y %H:%M") if t.ts else "",
                "kind": t.kind,
                "service": t.service,
                "amount_rub": round((t.amount_kopecks or 0) / 100, 2),
                "balance_rub": round((t.balance_after or 0) / 100, 2),
                "description": t.description,
            }
            for t in ops
        ],
    }


@router.get("/history")
async def my_history(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    user: User = Depends(current_user_required),  # noqa: B008
):
    limit = int(request.query_params.get("limit", "100"))
    page = max(1, int(request.query_params.get("page", "1")))
    per_page = max(5, min(int(request.query_params.get("per_page", "20")), 100))
    items: list[dict] = []

    evs = (
        await session.execute(
            select(ClientEvent).where(
                ClientEvent.user_id == user.id,
                ClientEvent.kind.not_in(["login", "impersonate", "email"]),
            ).order_by(ClientEvent.ts.desc()).limit(limit)
        )
    ).scalars().all()
    for e in evs:
        item = {
            "type": "event",
            "ts": int(e.ts or 0),
            "kind": e.kind or "event",
            "title": _kind_title(e.kind or ""),
            "detail": e.detail or "",
        }
        items.append(item)

    pays = (
        await session.execute(
            select(Payment).where(Payment.user_id == user.id, Payment.status == "paid")
            .order_by(Payment.id.desc()).limit(limit)
        )
    ).scalars().all()
    for p in pays:
        items.append({
            "type": "payment",
            "ts": _to_ts(p.created_at),
            "kind": "payment",
            "title": "Пополнение счёта",
            "detail": f"{round((p.amount or 0) / 100, 2)} ₽ · оплачено",
            "receipt_available": True,
            "payment_id": p.id,
            "amount_rub": round((p.amount or 0) / 100, 2),
        })

    ops = (
        await session.execute(
            select(CountTransaction).where(CountTransaction.user_id == user.id)
            .order_by(CountTransaction.ts.desc()).limit(limit)
        )
    ).scalars().all()
    for t in ops:
        amt = round((t.amount_kopecks or 0) / 100, 2)
        items.append({
            "type": "billing_count",
            "ts": int(t.ts.timestamp()) if t.ts else 0,
            "kind": t.kind,
            "title": "Пополнение" if t.kind == "topup" else ("Списание" if t.kind == "charge" else t.kind),
            "detail": f"{amt} ₽ · остаток {round((t.balance_after or 0) / 100, 2)} ₽"
                      + (f" · {t.service}" if t.service else ""),
            "amount_rub": amt,
            "receipt_available": t.kind == "topup",
            "payment_id": t.payment_id,
        })

    items.sort(key=lambda x: x["ts"], reverse=True)
    total = len(items)
    start = (page - 1) * per_page
    return {
        "items": items[start: start + per_page],
        "total": total,
        "page": page,
        "per_page": per_page,
        "pages": max(1, (total + per_page - 1) // per_page),
    }


@router.post("/receipt")
async def request_receipt(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    user: User = Depends(current_user_required),  # noqa: B008
):
    try:
        data = await request.json()
    except Exception:  # noqa: BLE001
        data = {}
    payment_id = data.get("payment_id")
    channel = (data.get("channel") or "email").lower()
    if not payment_id:
        return JSONResponse({"detail": "Не указан платёж"}, status_code=400)

    tries = (
        await session.execute(
            select(ClientEvent).where(
                ClientEvent.user_id == user.id, ClientEvent.kind == "receipt",
                ClientEvent.detail.like(f"%#{payment_id}%"),
            )
        )
    ).scalars().all()
    tries_count = len(tries)
    ok = False
    try:
        from neurocad_dev.back.mail.mailer import Mailer

        mailer = Mailer(request.app.state.settings)
        text_body = (
            f"<p>Чек по пополнению №{payment_id}.</p>"
            f"<p>Канал: {channel}.</p>"
        )
        result = await mailer.send(user.email, "Чек по пополнению — Нейрокад", text_body, text_body)
        ok = bool(getattr(result, "ok", False)) if hasattr(result, "ok") else bool(result)
    except Exception as exc:  # noqa: BLE001
        print(f"[receipt] ошибка отправки: {exc}")

    session.add(ClientEvent(
        user_id=user.id, email=user.email, kind="receipt",
        detail=f"#{payment_id} канал: {channel} · сервер: {'резервный' if tries_count >= 1 else 'основной'}",
        ts=int(time.time()),
    ))
    await session.commit()
    return {"status": "ok" if ok else "failed", "server": "backup" if tries_count >= 1 else "primary"}


@router.post("/resend-email")
async def resend_email(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    user: User = Depends(current_user_required),  # noqa: B008
):
    try:
        data = await request.json()
    except Exception:  # noqa: BLE001
        data = {}
    subject = str(data.get("subject") or "").strip()
    text = str(data.get("text") or "").strip()
    if not subject:
        return JSONResponse({"detail": "Не указана тема"}, status_code=400)
    ok = False
    server = "primary"
    try:
        from neurocad_dev.back.mail.mailer import Mailer

        count = len(
            (
                await session.execute(
                    select(ClientEvent).where(
                        ClientEvent.user_id == user.id, ClientEvent.kind == "email_resend",
                        ClientEvent.detail.like(f"%{subject[:40]}%"),
                    )
                )
            ).scalars().all()
        )
        server = "backup" if count >= 1 else "primary"
        mailer = Mailer(request.app.state.settings)
        result = await mailer.send(user.email, subject, text or "—", text or "<p>—</p>")
        ok = bool(getattr(result, "ok", False)) if hasattr(result, "ok") else bool(result)
    except Exception as exc:  # noqa: BLE001
        print(f"[resend] ошибка: {exc}")

    session.add(ClientEvent(
        user_id=user.id, email=user.email, kind="email_resend",
        detail=f"{subject[:60]} · сервер: {server}", ts=int(time.time()),
    ))
    await session.commit()
    if not ok:
        return JSONResponse({"detail": "Не удалось отправить"}, status_code=500)
    return {"status": "ok", "server": server}


@router.post("/topup/create")
async def create_topup(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    user: User = Depends(current_user_required),  # noqa: B008
):
    try:
        data = await request.json()
    except Exception:  # noqa: BLE001
        data = {}
    try:
        amount_rub = int(data.get("amount_rub") or 0)
    except (TypeError, ValueError):
        amount_rub = 0
    if amount_rub < 100 or amount_rub > 50000:
        return JSONResponse({"detail": "Сумма пополнения: от 100 до 50 000 ₽"}, status_code=400)
    provider = str(data.get("provider") or "manual").strip()
    payment = Payment(
        user_id=user.id, email=user.email, provider=provider,
        amount=amount_rub * 100, status="pending", purpose="balance_topup",
        external_id=f"topup-{int(time.time())}-{user.id}",
        created_at=datetime.now(UTC),
    )
    session.add(payment)
    await session.commit()
    await session.refresh(payment)
    return {"status": "pending", "payment_id": payment.id, "amount_rub": amount_rub, "provider": provider}


@router.post("/charge")
async def charge(
    body: dict,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    user: User = Depends(current_user_required),  # noqa: B008
):
    service = str(body.get("service") or "").strip() or "other"
    try:
        cost_kopecks = int(body.get("cost_kopecks") or 0)
    except (TypeError, ValueError):
        cost_kopecks = 0
    if cost_kopecks <= 0:
        return JSONResponse({"detail": "Не указана себестоимость"}, status_code=400)
    price = price_kopecks(cost_kopecks)
    wal = await get_count(session, user.id)
    if (wal.balance_kopecks or 0) < price:
        return JSONResponse({
            "detail": "Недостаточно средств на счёте",
            "need_rub": round(price / 100, 2),
            "balance_rub": round((wal.balance_kopecks or 0) / 100, 2),
        }, status_code=402)
    wal.balance_kopecks = (wal.balance_kopecks or 0) - price
    wal.spent_kopecks = (wal.spent_kopecks or 0) + price
    wal.updated_at = datetime.now(UTC)
    session.add(CountTransaction(
        user_id=user.id, kind="charge", service=service, amount_kopecks=-price,
        balance_after=wal.balance_kopecks, cost_kopecks=cost_kopecks,
        description=str(body.get("description") or service)[:200],
    ))
    await session.commit()
    return {
        "status": "ok",
        "charged_rub": round(price / 100, 2),
        "cost_rub": round(cost_kopecks / 100, 2),
        "margin_rub": round((price - cost_kopecks) / 100, 2),
        "balance_rub": round(wal.balance_kopecks / 100, 2),
    }


@router.get("/settings")
async def count_settings(
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    user: User = Depends(current_user_required),  # noqa: B008
):
    prof = await ensure_profile(session, user)
    wal = (
        await session.execute(select(Count).where(Count.user_id == user.id))
    ).scalars().first()
    return {
        "balance_rub": (int(wal.balance_kopecks or 0) / 100) if wal else 0,
        "auto_renew": bool(int(prof.auto_renew or 0)),
    }


@router.post("/settings")
async def save_count_settings(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    user: User = Depends(current_user_required),  # noqa: B008
):
    try:
        data = await request.json()
    except Exception:  # noqa: BLE001
        data = {}
    prof = await ensure_profile(session, user)
    prof.auto_renew = 1 if data.get("auto_renew") else 0
    await session.commit()
    return {"ok": True, "auto_renew": bool(prof.auto_renew)}
