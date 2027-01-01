# billing_core/deps.py
#
# Общие зависимости и утилиты для внешних модулей new.assistent-ai.ru.
#
# Сервис-слой библиотеки neurocad-dev (AuthManager) доступен через
# ``request.app.state.auth``: сессия БД, текущий пользователь, проверка роли.
# Модули используют эти helpers вместо собственной аутентификации.

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from neurocad_dev.back.auth.models import User
from neurocad_dev.back.manager import AuthManager

from .models import ClientProfile as Profile, Chat

__all__ = [
    "manager_of", "session_dep", "current_user_optional", "current_user_required",
    "current_admin", "ensure_profile", "is_pro", "is_superuser", "chat_user",
    "now_ts", "get_user_by_id",
]


def manager_of(request: Request) -> AuthManager:
    return request.app.state.auth


async def session_dep(request: Request):
    """Зависимость FastAPI: сессия БД приложения (закрывается после запроса)."""
    gen = manager_of(request).get_session().__aiter__()
    session: AsyncSession = await gen.__anext__()
    try:
        yield session
    finally:
        await gen.aclose()


async def current_user_optional(
    request: Request, session: AsyncSession = Depends(session_dep)  # noqa: B008
) -> User | None:
    return await manager_of(request).resolve_user(session, request)


async def current_user_required(
    request: Request, session: AsyncSession = Depends(session_dep)  # noqa: B008
) -> User:
    from neurocad_dev.back.errors import NotAuthenticated

    user = await manager_of(request).resolve_user(session, request)
    if user is None:
        raise NotAuthenticated("Требуется вход в систему", code="not_authenticated")
    return user


async def current_admin(
    request: Request, session: AsyncSession = Depends(session_dep)  # noqa: B008
) -> User:
    from neurocad_dev.back.errors import ForbiddenAction

    user = await manager_of(request).resolve_user(session, request)
    if user is None:
        raise ForbiddenAction("Нужен вход администратора", code="not_authenticated")
    if (user.role or "") != "admin":
        raise ForbiddenAction("Раздел только для администратора", code="admin_only")
    return user


def is_superuser(user: User | None) -> bool:
    return bool(user is not None and (user.role or "") == "admin")


def is_pro(profile: Profile | None) -> bool:
    """Действует ли Pro: дата pro_until в будущем (сравнение в UTC)."""
    if profile is None or profile.pro_until is None:
        return False
    until = profile.pro_until
    if until.tzinfo is None:
        until = until.replace(tzinfo=UTC)
    return until > datetime.now(UTC)


async def ensure_profile(session: AsyncSession, user: User) -> Profile:
    """Вернуть профиль клиента, создав его при первом обращении."""
    row = (await session.execute(select(Profile).where(Profile.user_id == user.id))).scalars().first()
    if row is not None:
        return row
    row = Profile(user_id=user.id)
    session.add(row)
    try:
        await session.commit()
    except Exception:  # noqa: BLE001 - параллельный запрос успел создать
        await session.rollback()
        row = (await session.execute(select(Profile).where(Profile.user_id == user.id))).scalars().first()
        if row is None:
            raise
        return row
    await session.refresh(row)
    return row


def now_ts() -> int:
    return int(datetime.now(UTC).timestamp())


async def get_user_by_id(session: AsyncSession, user_id: int) -> User | None:
    return await session.get(User, user_id)


async def chat_user(request: Request, session: AsyncSession) -> User | None:
    """Текущий пользователь для чат-эндпоинтов (может быть None у гостя)."""
    return await manager_of(request).resolve_user(session, request)


async def get_or_create_chat(session: AsyncSession, chat_id: str) -> Chat | None:
    return await session.get(Chat, chat_id)
