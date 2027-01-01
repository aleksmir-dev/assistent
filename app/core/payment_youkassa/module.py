# app/core/payment_youkassa/module.py
#
# ``/api/payment-youkassa/*`` — приём оплаты пополнения личного счёта (порт
# app/payments.py neurocad.ru). Подписки нет: пользователь пополняет
# счёт на любую сумму, токены списываются по факту расхода.
#
#   GET  /api/payment-youkassa/config              — способы оплаты и минимальная сумма
#   POST /api/payment-youkassa/create              — создать платёж на пополнение (provider, amount)
#   POST /api/payment-youkassa/webhook/{provider}  — вебхук платёжной системы
#   GET  /api/payment-youkassa/my                  — история платежей клиента
#   POST /api/payment-youkassa/admin/{id}/confirm  — ручное подтверждение (админ)
#
# Провайдеры включаются в админке (модуль integrations). Если ключей нет,
# платёж создаётся pending и админ подтверждает вручную.

from __future__ import annotations

import importlib

import json
import time
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from neurocad_dev.back.auth.models import User

from billing_core.deps import current_admin, current_user_required, ensure_profile, session_dep
from billing_core.helpers import as_utc, decrypt_secret, iso
from billing_core.models import ClientEvent, IntegrationSettings, Payment, Receipt, Subscription

TITLE = "Платежи"
VERSION = "0.1.0"
DESCRIPTION = "Приём оплаты Pro, вебхуки, ручное подтверждение"
ICON = "credit-card"
UI_PATH = "/payments"
MENU_SCREEN = True

# Необязательные соседи: чеки «Мой налог» (nalog) и партнёрские начисления (partners).
OPTIONAL = ["nalog_fns"]

PRO_PRICE_RUB = 500
PRO_DAYS = 30

router = APIRouter(prefix="/api/payment-youkassa", tags=["payments"])


async def _get_settings(session: AsyncSession, service: str) -> tuple[dict, dict, bool]:
    row = (
        await session.execute(select(IntegrationSettings).where(IntegrationSettings.service == service))
    ).scalars().first()
    if row is None:
        return {}, {}, False
    try:
        public = json.loads(row.config_json or "{}")
    except ValueError:
        public = {}
    secrets: dict = {}
    if row.secret_enc:
        try:
            secrets = json.loads(decrypt_secret(row.secret_enc))
        except ValueError:
            secrets = {}
    return public, secrets, bool(row.is_enabled)


async def _enabled_providers(session: AsyncSession) -> list[str]:
    rows = (
        await session.execute(
            select(IntegrationSettings).where(IntegrationSettings.is_enabled.is_(True))
        )
    ).scalars().all()
    return [r.service for r in rows]


def _activate_pro(profile, days: int) -> None:
    now = datetime.now(UTC)
    until = profile.pro_until
    if until is not None and until.tzinfo is None:
        until = until.replace(tzinfo=UTC)
    base = until if (until and until > now) else now
    if not profile.pro_period_start or not until or until <= now:
        profile.pro_period_start = now
    profile.pro_until = base + timedelta(days=days)
    profile.plan = "pro"


async def _issue_receipt(session: AsyncSession, user: User, payment: Payment) -> None:
    """Выписать чек самозанятого (Мой налог) после успешной оплаты.

    Работает, если интеграция «Мой налог» включена (service=moy_nalog);
    иначе ничего не делает. Чеки — для любой оплаты (подписка или счёт).
    """
    try:
        # модуль «Мой налог» — app/core/nalog_fns (client: create_income и др.)
        nalog = None
        try:
            from billing_core.optional import modules_package

            nalog = importlib.import_module(f"{modules_package()}.nalog_fns.client")
        except Exception:  # noqa: BLE001 — пробуем старое имя
            try:
                from billing_core.optional import modules_package

                _m = importlib.import_module(f"{modules_package()}.nalog")
                nalog = getattr(_m, "client", None)
            except Exception:  # noqa: BLE001
                nalog = None
        if nalog is None:
            raise RuntimeError("модуль nalog_fns не подключён")

        receipt = Receipt(
            payment_id=payment.id, user_id=user.id, email=user.email, amount=payment.amount,
            description="Пополнение счёта на сайте neurocad.ru",
            status="pending", created_at=datetime.now(UTC),
        )
        session.add(receipt)
        await session.commit()

        ok, info = await nalog.create_income(
            session, round((payment.amount or 0) / 100, 2),
            receipt.description, user.email,
        )
        receipt.status = "sent" if ok else "failed"
        if ok:
            receipt.receipt_url = (info or "")[:500]
            receipt.sent_at = datetime.now(UTC)
        else:
            receipt.error = (info or "")[:300]
        await session.commit()
        if ok:
            # письмо клиенту: оплата + чек (ссылка и PNG-вложение)
            try:
                cfg = await nalog.creds(session)
                await nalog.send_receipt_email(
                    session, to=user.email,
                    amount_rub=round((payment.amount or 0) / 100, 2),
                    receipt_url=receipt.receipt_url or "",
                    is_topup=(payment.purpose == "balance_topup"),
                    days=payment.days or 0,
                    inn=str(cfg.get("inn") or ""),
                )
            except Exception as exc:  # noqa: BLE001
                print(f"[receipt] письмо с чеком не отправлено: {exc}")
    except Exception as exc:  # noqa: BLE001
        print(f"[receipt] ошибка выписки: {exc}")


@router.get("/config")
async def payment_config(session: AsyncSession = Depends(session_dep)):  # noqa: B008
    enabled = await _enabled_providers(session)
    methods = []
    # модуль — только ЮKassa (у каждого банка/кассы свой API)
    if "yookassa" in enabled:
        methods.append({"provider": "yookassa", "title": "Карта, СБП — ЮKassa"})
    # подписки нет — отдаём способы оплаты и диапазон суммы пополнения
    return {"price_rub": 0, "days": 0, "methods": methods, "topup": True,
            "min_amount_rub": 10, "max_amount_rub": 20000}


@router.post("/create")
async def create_payment(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    user: User = Depends(current_user_required),  # noqa: B008
):
    try:
        data = await request.json()
    except Exception:  # noqa: BLE001
        data = {}
    provider = str(data.get("provider") or "yookassa").strip()
    # подписки больше нет — любой платёж это пополнение счёта
    purpose = "balance_topup"
    try:
        amount_rub = int(round(float(data.get("amount") or 500)))
    except (TypeError, ValueError):
        amount_rub = 500
    amount_rub = max(10, min(20000, amount_rub))

    enabled = await _enabled_providers(session)
    if provider not in enabled:
        return JSONResponse({"detail": "Этот способ оплаты сейчас недоступен"}, status_code=400)

    row = (
        await session.execute(select(IntegrationSettings).where(IntegrationSettings.service == provider))
    ).scalars().first()
    is_test_mode = bool(row.is_test_mode) if row else True

    payment = Payment(
        user_id=user.id,
        email=user.email,
        provider=provider,
        external_id=f"local-{uuid.uuid4().hex[:16]}",
        amount=amount_rub * 100,
        status="pending",
        purpose=purpose,
        days=0,
        is_test=is_test_mode,
        created_at=datetime.now(UTC),
    )
    session.add(payment)
    await session.commit()
    await session.refresh(payment)

    result = {
        "payment_id": payment.id,
        "amount": amount_rub,
        "status": "pending",
        "provider": provider,
    }
    public, secrets, _ = await _get_settings(session, provider)
    if provider == "yookassa" and secrets.get("secret_key") and public.get("shop_id"):
        try:
            import base64

            import httpx

            auth = base64.b64encode(f"{public['shop_id']}:{secrets['secret_key']}".encode()).decode()
            payload = {
                "amount": {"value": f"{amount_rub}.00", "currency": "RUB"},
                "capture": True,
                "confirmation": {
                    "type": "redirect",
                    "return_url": public.get("return_url") or "https://neurocad.ru/?paid=1",
                },
                "description": f"Нейрокад — пополнение счёта на {amount_rub} ₽",
                "metadata": {"payment_id": str(payment.id), "user_id": str(user.id)},
            }
            async with httpx.AsyncClient(timeout=30) as client:
                r = await client.post(
                    "https://api.yookassa.ru/v3/payments",
                    headers={
                        "Authorization": f"Basic {auth}",
                        "Idempotence-Key": f"neurocad-{payment.id}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                )
            if r.status_code < 300:
                j = r.json()
                payment.external_id = j.get("id") or payment.external_id
                await session.commit()
                result["pay_url"] = (j.get("confirmation") or {}).get("confirmation_url", "")
                result["external_id"] = payment.external_id
            else:
                result["warning"] = "Провайдер вернул ошибку, попробуйте другой способ"
        except Exception as exc:  # noqa: BLE001
            result["warning"] = f"Не удалось связаться с платёжной системой: {exc}"
    return result


async def _credit_wallet(session: AsyncSession, user_id: int, amount_kopecks: int, payment_id: int):
    """Зачислить платёж на счёт через журнал ядра billing (идемпотентно по payment)."""
    from billing_core import ledger

    await ledger.credit(
        session, user_id, int(amount_kopecks), kind="topup", service="topup",
        description=f"Пополнение на {amount_kopecks / 100:.0f} ₽",
        ref_type="payment", ref_id=str(payment_id), payment_id=payment_id,
    )
    return await ledger.get_count(session, user_id)


@router.post("/webhook/{provider}")
async def webhook(
    provider: str,
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
):
    raw = await request.body()
    try:
        payload = json.loads(raw.decode("utf-8") or "{}")
    except ValueError:
        payload = {}

    payment_id = None
    try:
        payment_id = int(((payload.get("object") or {}).get("metadata") or {}).get("payment_id"))
    except (TypeError, ValueError):
        payment_id = None
    ext_id = (
        payload.get("object", {}).get("id")
        or payload.get("paymentId")
        or payload.get("orderId")
        or ""
    )

    payment = None
    if payment_id:
        payment = await session.get(Payment, payment_id)
    if payment is None and ext_id:
        payment = (
            await session.execute(select(Payment).where(Payment.external_id == str(ext_id)))
        ).scalars().first()
    if payment is None:
        return JSONResponse({"status": "ignored", "reason": "payment not found"})

    event_lc = str(payload.get("event") or "").lower()
    if "refund" in event_lc:
        payment.status = "refunded"
        payment.raw_payload = raw.decode("utf-8", errors="ignore")[:4000]
        await session.commit()
        return {"status": "refunded"}
    if "payment_method" in event_lc:
        return {"status": "payment_method_saved"}
    if payment.status == "paid":
        return {"status": "already_paid"}

    event = str(payload.get("event") or payload.get("status") or "").lower()
    if not any(x in event for x in ("succeeded", "paid", "success")):
        payment.status = "failed"
        payment.raw_payload = raw.decode("utf-8", errors="ignore")[:4000]
        await session.commit()
        return {"status": "not_paid"}

    user = await session.get(User, payment.user_id) if payment.user_id else None
    if user is None:
        return JSONResponse({"status": "ignored", "reason": "user not found"}, status_code=404)

    payment.status = "paid"
    payment.paid_at = datetime.now(UTC)
    payment.raw_payload = raw.decode("utf-8", errors="ignore")[:4000]

    if payment.purpose == "balance_topup":
        wal = await _credit_wallet(session, user.id, payment.amount, payment.id)
        session.add(ClientEvent(user_id=user.id, email=user.email, kind="payment",
                                detail=f"Пополнение счёта на {payment.amount // 100} ₽",
                                ts=int(time.time())))
        await session.commit()
        await _issue_receipt(session, user, payment)
        return {"status": "ok", "purpose": "topup", "balance": wal.balance_kopecks / 100}

    profile = await ensure_profile(session, user)
    _was_pro = bool(profile.pro_until and as_utc(profile.pro_until) > datetime.now(UTC))
    _activate_pro(profile, payment.days or PRO_DAYS)
    session.add(ClientEvent(user_id=user.id, email=user.email, kind="payment",
                            detail=f"Оплата {payment.amount // 100} ₽ через {provider}",
                            ts=int(time.time())))
    session.add(ClientEvent(
        user_id=user.id, email=user.email, kind="pro_on",
        detail=("Продление Pro" if _was_pro else "Активация Pro")
               + f" · +{payment.days or PRO_DAYS} дн. до "
               + (profile.pro_until.strftime("%d.%m.%Y") if profile.pro_until else "—"),
        ts=int(time.time()),
    ))
    session.add(Receipt(
        payment_id=payment.id, user_id=user.id, email=user.email, amount=payment.amount,
        description="Подписка Pro на сайте neurocad.ru", status="pending",
        created_at=datetime.now(UTC),
    ))
    await session.commit()
    try:
        from billing_core.optional import optional

        _partners = optional("partners")
        credits_for_payment = (
            getattr(_partners, "credits_for_payment", None) if _partners is not None else None
        )
        if credits_for_payment is not None:
            await credits_for_payment(session, user, payment.id, int(payment.amount or 0))
    except Exception:  # noqa: BLE001
        pass
    await _issue_receipt(session, user, payment)
    return {"status": "ok"}


@router.get("/my")
async def my_payments(
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    user: User = Depends(current_user_required),  # noqa: B008
):
    rows = (
        await session.execute(
            select(Payment).where(Payment.user_id == user.id).order_by(Payment.created_at.desc()).limit(50)
        )
    ).scalars().all()
    return [
        {
            "id": p.id,
            "amount": (p.amount or 0) / 100,
            "status": p.status,
            "created_at": p.created_at.strftime("%d.%m.%Y %H:%M") if p.created_at else "",
        }
        for p in rows
    ]


@router.post("/admin/{payment_id}/confirm")
async def admin_confirm(
    payment_id: int,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    payment = await session.get(Payment, payment_id)
    if payment is None:
        return JSONResponse({"detail": "Not found"}, status_code=404)
    if payment.status == "paid":
        return {"status": "already_paid"}
    user = await session.get(User, payment.user_id) if payment.user_id else None
    if user is None:
        return JSONResponse({"detail": "Клиент не найден"}, status_code=404)
    payment.status = "paid"
    payment.paid_at = datetime.now(UTC)
    profile = await ensure_profile(session, user)
    if payment.purpose == "balance_topup":
        await _credit_wallet(session, user.id, payment.amount, payment.id)
    else:
        _activate_pro(profile, payment.days or PRO_DAYS)
        session.add(Receipt(
            payment_id=payment.id, user_id=user.id, email=user.email, amount=payment.amount,
            description="Подписка Pro на сайте neurocad.ru", status="pending",
            created_at=datetime.now(UTC),
        ))
    session.add(ClientEvent(user_id=user.id, email=user.email, kind="payment",
                            detail=f"Оплата подтверждена вручную ({payment.amount // 100} ₽)",
                            ts=int(time.time())))
    await session.commit()
    await _issue_receipt(session, user, payment)
    return {"status": "ok", "pro_until": iso(profile.pro_until)}
