# billing_core/events.py
#
# Шина событий проекта: любой модуль эмитит событие, любой — подписывается.
#
# Сейчас основное событие — ``usage`` (расход токенов модели):
#
#   emit("usage", {
#       "user_id": 1,             # чей расход (0/None — служебный, без списания)
#       "kind": "chat",           # кто эмитит: chat / writer / agents / …
#       "model": "deepseek-chat",
#       "input_tokens": 123, "output_tokens": 456,
#       "cache_read_tokens": 0, "cache_write_tokens": 0,
#       "ref": "chat:abc",        # необязательно: идемпотентность
#       "meta": {...},            # необязательно: любые подробности
#   })
#
# Подписчики регистрируются в ``manager.event_hooks`` (см. AuthManager) или
# через ``subscribe(manager, "usage", fn)``. Подписчик — async fn(event) -> None;
# ошибки подписчика не ломают эмитента.
#
# Событие ``usage`` само по себе только уведомляет: запись UsageLog делает
# эмитент (billing_core.llm) или billing-модуль; кто платит — решает подписчик
# (например, модуль «Биллинг» начисляет/списывает по своему прайсу).

from __future__ import annotations

from typing import Any, Awaitable, Callable

__all__ = ["emit", "subscribe", "EVENTS"]

#: Известные события проекта (для документации и типов).
EVENTS = ("usage",)

Hook = Callable[[dict[str, Any]], Awaitable[Any]]


def subscribe(manager: Any, event: str, hook: Hook) -> None:
    """Подписать ``hook`` на событие ``event`` (идемпотентно)."""
    hooks = getattr(manager, "event_hooks", None)
    if not isinstance(hooks, dict):
        return
    lst = hooks.setdefault(event, [])
    if hook not in lst:
        lst.append(hook)


async def emit(manager: Any, event: str, payload: dict[str, Any]) -> None:
    """Разослать событие подписчикам. Ошибки подписчиков — в лог, не наружу."""
    hooks = getattr(manager, "event_hooks", None)
    if not isinstance(hooks, dict):
        return
    for hook in list(hooks.get(event, [])):
        try:
            await hook(payload)
        except Exception as exc:  # noqa: BLE001 — подписчик не должен ломать эмитента
            import logging

            logging.getLogger("billing_core.events").warning("event %s hook failed: %s", event, exc)


#: Глобальный менеджер (ставить приложением при старте) — чтобы эмитенты, у
#: которых нет доступа к request.app.state, могли позвать ``emit_global``.
_manager: Any = None


def set_manager(manager: Any) -> None:
    """Запомнить менеджер для эмитентов без request (billing_core.llm и т.п.)."""
    global _manager
    _manager = manager


def get_manager() -> Any:
    return _manager


async def emit_global(event: str, payload: dict[str, Any]) -> None:
    """Эмитить событие в глобальный менеджер (если он установлен)."""
    if _manager is not None:
        await emit(_manager, event, payload)
