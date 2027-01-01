# app/core/analytics/hooks.py
#
# Подключение middleware аналитики к приложению.
#
# Модуль отдаёт ``install(app)``: main.py вызывает его после create_app().
# Здесь же настраивается фабрика сессий для фонового воркера (пишет батчи
# визитов в БД, не блокируя ответы).

from __future__ import annotations

from . import tracker


def install(app) -> None:
    """Добавить AnalyticsMiddleware в приложение (один раз)."""
    manager = getattr(app.state, "auth", None)
    if manager is not None:
        tracker.configure_session_factory(manager.database.session)
    # Middleware добавляем в конец: оно смотрит на итоговый ответ
    app.add_middleware(tracker.AnalyticsMiddleware, manager=manager)
