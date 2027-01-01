# app/core/billing_reg/hooks.py
#
# Хуки проекта в библиотеку (временно, до модуля ``assistent-billing``):
#   • status_providers — поля баланса для ``GET /api/me/status``;
#   • chat_hooks — лимиты и списание за встроенный чат (``/chat/anthropic/*``).
#
# Концепция: подписки/Pro нет. Пользователь пополняет личный счёт; каждый
# запрос списывает со счёта стоимость токенов по факту (себестоимость × 2).
# Списание идёт через журнал ``billing_core.ledger`` (не уходит в минус: баланс
# «в ноль»), идемпотентно по ``usage:<id>``.
#
# При создании модуля ``assistent-billing`` чат-хуки и прайс DeepSeek
# переезжают туда (это ассистент-специфика), а ``billing`` остаётся ядром.

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from billing_core import pricing as pricing_mod
from billing_core import ledger as ledger
from billing_core.models import ClientProfile, UsageLog

FREE_MESSAGES_PER_DAY = 5

#: Прайс DeepSeek (ассистент-специфика; будет в assistent-billing).
#: Себестоимость USD за 1M токенов, курс, наценка ×2.
DEEPSEEK_PRICING: dict = {
    "currency": "RUB",
    "lines": {
        "input": {"usd_per_1m": 0.28},
        "output": {"usd_per_1m": 0.42},
        "cache_read": {"usd_per_1m": 0.028},
        "cache_write": {"usd_per_1m": 0.28},
    },
    "usd_to_rub": 95.0,
    "markup": 2.0,
}


async def _profile(session: AsyncSession, user) -> ClientProfile | None:
    return (
        await session.execute(select(ClientProfile).where(ClientProfile.user_id == user.id))
    ).scalars().first()


# ---------------------------------------------------------------------------
# /api/me/status: баланс
# ---------------------------------------------------------------------------


async def user_plan_fields(session: AsyncSession, user) -> dict:
    """Доп. поля баланса для /api/me/status (без оценки «токенов»)."""
    bal = await ledger.balance(session, user.id)
    return {
        "plan": "balance" if bal > 0 else "free",
        "pro_until": None,
        "gift": False,
        "days_left": None,
        "balance_rub": round(bal / 100, 2),
    }


# ---------------------------------------------------------------------------
# хуки чата (встроенный чат библиотеки /chat/anthropic/*)
# ---------------------------------------------------------------------------


async def before_message(session: AsyncSession, user, path: str, body: dict):
    """Проверка перед запросом к модели (ответ dict → клиенту вместо модели).

    • на счёте есть деньги → пропускаем, после ответа спишем стоимость токенов;
    • счёта нет → 5 бесплатных сообщений в день (сброс в новый день);
    • бесплатные кончились → 402 «Пополните счёт».
    """
    if not path.endswith("/messages"):
        return None
    prof = await _profile(session, user)
    if prof is None:
        prof = ClientProfile(user_id=user.id)
        session.add(prof)
        await session.commit()

    bal = await ledger.balance(session, user.id)
    if bal > 0:
        return None

    now = datetime.now(UTC)
    today = now.strftime("%Y-%m-%d")
    if prof.last_message_date != today:
        prof.messages_today = 0
        prof.last_message_date = today

    if int(prof.messages_today or 0) >= FREE_MESSAGES_PER_DAY:
        price_in = pricing_mod.cost_kopecks({"input_tokens": 1_000_000}, DEEPSEEK_PRICING) / 100
        price_out = pricing_mod.cost_kopecks({"output_tokens": 1_000_000}, DEEPSEEK_PRICING) / 100
        return {
            "status": 402,
            "body": {
                "detail": (
                    "Бесплатные 5 сообщений на сегодня израсходованы. "
                    "Пополните счёт — оплата по факту расхода токенов "
                    f"(от {price_in:.2f} ₽ за 1 млн входных и {price_out:.2f} ₽ "
                    "за 1 млн выходных токенов)."
                ),
                "need_topup": True,
                "balance_rub": 0,
            },
        }

    prof.messages_today = int(prof.messages_today or 0) + 1
    await session.commit()
    return None


async def after_usage(session: AsyncSession, user, usage: dict) -> None:
    """Учёт токенов ответа: запись UsageLog и списание со счёта (себестоимость × 2)."""
    if user is None:
        return
    inp = int(usage.get("input_tokens") or 0)
    out = int(usage.get("output_tokens") or 0)
    if inp + out <= 0:
        return
    cost = pricing_mod.cost_units(usage, DEEPSEEK_PRICING)
    log = UsageLog(
        user_id=user.id, ts=datetime.now(UTC), model=str(usage.get("model") or "deepseek-flash"),
        input_tokens=inp, output_tokens=out,
        cache_read_tokens=int(usage.get("cache_read_tokens") or 0),
        cache_write_tokens=int(usage.get("cache_write_tokens") or 0),
        cost_kopecks=cost, plan="balance",
    )
    session.add(log)
    await session.flush()

    price = pricing_mod.cost_kopecks(usage, DEEPSEEK_PRICING)
    if price > 0:
        await ledger.spend(
            session, user.id, price, kind="charge", service="tokens",
            description=f"Токены: {inp} вх + {out} вых",
            ref_type="usage", ref_id=str(log.id),
            meta={
                "usage_id": log.id, "model": log.model,
                "input_tokens": inp, "output_tokens": out,
                "cache_read_tokens": log.cache_read_tokens,
                "cache_write_tokens": log.cache_write_tokens,
                "cost_kopecks": cost, "price_kopecks": price,
            },
            cost_kopecks=cost,
        )
    await session.commit()


# ---------------------------------------------------------------------------
# установка в приложение
# ---------------------------------------------------------------------------


def install(app) -> None:
    """Зарегистрировать провайдер баланса и хуки чата."""
    manager = getattr(app.state, "auth", None)
    if manager is None:
        return
    providers = getattr(manager, "status_providers", None)
    if providers is not None and user_plan_fields not in providers:
        providers.append(user_plan_fields)

    chat_hooks = getattr(manager, "chat_hooks", None)
    if isinstance(chat_hooks, dict):
        if before_message not in chat_hooks.setdefault("before_message", []):
            chat_hooks["before_message"].append(before_message)
        if after_usage not in chat_hooks.setdefault("after_usage", []):
            chat_hooks["after_usage"].append(after_usage)
