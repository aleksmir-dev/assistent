# billing_core/health.py
#
# ``/api/health`` — статус сервиса (как в assistent-ai.ru).
# Регистрируется в main.py после create_app().
#
# ВАЖНО: catch-all SPA-маршрут ``/{full_path:path}`` (из mount_frontend) уже
# добавлен раньше, поэтому обычный include_router после него не сработает
# (SPA перехватит GET). Маршрут ставим в начало списка app.router.routes.

from __future__ import annotations

import time

from fastapi import APIRouter, Depends, Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from .deps import session_dep

__all__ = ["router", "install"]

APP_VERSION = "0.2.0"
STARTED_AT = time.time()

router = APIRouter(tags=["health"])


@router.get("/api/health", include_in_schema=False)
async def health(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
):
    db_ok = True
    try:
        await session.execute(text("select 1"))
    except Exception:  # noqa: BLE001
        db_ok = False
    # версии подключённых модулей (если библиотека neurocad-dev умеет читать
    # package.json модуля) — удобно для проверки деплоя
    modules: dict[str, str] = {}
    try:
        from neurocad_dev.core.versioning import module_dir, read_package_version

        for name in getattr(request.app, "modules", {}) or {}:
            folder = module_dir(name)
            version = read_package_version(folder) if folder is not None else ""
            if version:
                modules[name] = version
    except Exception:  # noqa: BLE001
        modules = {}
    return {
        "status": "ok" if db_ok else "degraded",
        "version": APP_VERSION,
        "uptime": int(time.time() - STARTED_AT),
        "db": db_ok,
        "app": getattr(request.app.state.settings, "app_title", ""),
        "modules": modules,
    }


def install(app) -> None:
    """Подключить /api/health В НАЧАЛО маршрутов (до SPA catch-all)."""
    if any(getattr(r, "path", None) == "/api/health" for r in app.router.routes):
        return
    from fastapi.routing import APIRoute

    route = APIRoute("/api/health", health, methods=["GET"], include_in_schema=False)
    app.router.routes.insert(0, route)
