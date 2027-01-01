# app/core/integrations/social_sync.py
#
# Мост: настройки OAuth-провайдеров из aai_integrations (админка -> «Интеграции»)
# дублируются в настройки модуля «Вход через партнёров» (partner_login),
# чтобы кнопки «Войти через Яндекс/VK/...» появлялись на /login.

from __future__ import annotations

import json

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from aai_core.helpers import decrypt_secret
from aai_core.models import IntegrationSettings

#: провайдеры, которые модуль partner_login ведёт как способы входа
SOCIAL_NAMES = {"yandex", "vk", "mail", "sber", "max"}


async def _row(session: AsyncSession, service: str) -> IntegrationSettings | None:
    return (
        await session.execute(
            select(IntegrationSettings).where(IntegrationSettings.service == service)
        )
    ).scalars().first()


async def sync_to_library(session: AsyncSession, settings, service: str) -> None:
    """Перенести настройки провайдера в модульные настройки partner_login."""
    if service not in SOCIAL_NAMES:
        return
    row = await _row(session, service)
    if row is None:
        return
    try:
        public = json.loads(row.config_json or "{}")
    except ValueError:
        public = {}
    secret: dict = {}
    if row.secret_enc:
        try:
            secret = json.loads(decrypt_secret(row.secret_enc))
        except ValueError:
            secret = {}

    try:
        from app.core.partner_login.module import write_settings
    except Exception:  # noqa: BLE001 — модуль мог быть не установлен
        return

    values: dict = {
        f"{service}_enabled": bool(row.is_enabled),
        f"{service}_client_id": str(public.get("client_id") or ""),
        f"{service}_scope": str(public.get("scope") or ""),
    }
    if secret.get("client_secret"):
        values[f"{service}_client_secret"] = str(secret["client_secret"])
    await write_settings(session, values)


async def sync_all(session: AsyncSession, settings) -> None:
    for name in SOCIAL_NAMES:
        await sync_to_library(session, settings, name)
