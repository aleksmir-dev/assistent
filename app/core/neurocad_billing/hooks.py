"""Хуки чата → учёт расхода токенов/поиска/голоса (neurocad_billing).

`manager.chat_hooks["after_usage"]` вызывается прокси чата библиотеки после
ответа модели (usage из SSE). Для OpenAI-провайдера (llm_provider) —
аналогично вызывается нами.

Политика:
* свой ключ (модуль «LLM», use_system=1) — только учёт (UsageLog), без списания;
* системный ключ на тарифе payg — списание с личного счёта (токены + поиск + голос);
* остальные тарифы — учёт без списания (абонплата списывается отдельно).
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession


async def after_usage(session: AsyncSession, user: Any, usage: dict[str, Any]) -> None:
    """Учесть расход после ответа модели (токены, поиск, голос)."""
    if user is None or not isinstance(usage, dict):
        return
    try:
        from app.core.neurocad_billing import service as nb

        provider = str(usage.get("provider") or "deepseek")
        model = str(usage.get("model") or "deepseek-flash")
        await nb.charge_usage(
            session,
            user_id=int(getattr(user, "id", 0) or 0),
            provider=provider,
            model=model,
            usage=usage,
            ref_id=str(usage.get("ref_id") or ""),
        )
    except Exception:  # noqa: BLE001 — учёт не должен ломать чат
        pass


async def before_message(session: AsyncSession, user: Any, path: str, body: dict[str, Any]) -> dict[str, Any] | None:
    """Хук чата (лексия поддержки): ЛЕНИВАЯ активация подписки при запросе.

    Для daily/month: запрос → ensure_subscription (списывает период от now,
    если истекла); не хватает баланса → 402. Гость — пропускаем (гостевой чат).
    """
    if user is None:
        return None
    p = str(path or "").strip("/")
    if not (p == "messages" or p.endswith("/messages")):
        return None
    try:
        from app.core.neurocad_billing import service as nb

        ok, reason = await nb.can_use_llm(session, int(getattr(user, "id", 0) or 0))
        if not ok:
            return {"status": 402, "body": {"detail": reason or "Тариф не активен", "code": "tariff_blocked"}}
    except Exception:  # noqa: BLE001 — хук не должен ломать чат
        pass
    return None


def install(app: Any) -> None:
    """Зарегистрировать хуки чата (before_message → ленивая подписка, after_usage → учёт)."""
    manager = getattr(getattr(app, "state", None), "auth", None)
    if manager is None:
        return
    hooks = getattr(manager, "chat_hooks", None)
    if isinstance(hooks, dict):
        lst = hooks.setdefault("after_usage", [])
        if after_usage not in lst:
            lst.append(after_usage)
        bl = hooks.setdefault("before_message", [])
        if before_message not in bl:
            bl.append(before_message)
