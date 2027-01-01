# app/core/partner_login/service.py
#
# Настройки провайдеров входа через партнёров (модульные настройки
# ``module.partner_login.*``) и временное состояние OAuth-входа.
#
# Провайдеры читают свои настройки из SETTINGS модуля через
# ``get_module_settings(session, "partner_login", secret_key)``; включён ли
# провайдер — проверяет ``enabled_in(session)`` (асинхронно, с сессией БД).

from __future__ import annotations

import hashlib
import hmac
import json
import logging
from typing import Any
from urllib.parse import parse_qsl

from sqlalchemy.ext.asyncio import AsyncSession

from neurocad_dev.back.auth.utils import utcnow
from neurocad_dev.back.errors import AuthError

from .providers import PROVIDERS, SocialProvider, provider_spec

__all__ = [
    "MODULE_NAME",
    "ProviderSettings",
    "verify_max_init_data",
    "MAXError",
]

logger = logging.getLogger("partner_login")

MODULE_NAME = "partner_login"


class MAXError(AuthError):
    code = "max_login_failed"
    status_code = 400


def verify_max_init_data(init_data: str, bot_token: str, *, max_age_seconds: int = 3600) -> dict[str, Any]:
    """Validate MAX mini app ``initData``.

    MAX signs the payload the same way Telegram WebApp does: drop ``hash``,
    sort the remaining pairs, join with ``\\n`` as ``key=value``, then
    HMAC-SHA256 with ``HMAC_SHA256("WebAppData", bot_token)`` as the key.
    """
    if not init_data or not bot_token:
        raise MAXError("MAX: пустые данные авторизации", code="max_no_init_data")

    pairs = dict(parse_qsl(init_data, keep_blank_values=True, strict_parsing=False))
    received = pairs.pop("hash", "")
    if not received:
        raise MAXError("MAX: нет подписи initData", code="max_bad_signature")

    check_string = "\n".join(f"{key}={pairs[key]}" for key in sorted(pairs))
    secret = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    expected = hmac.new(secret, check_string.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, received.lower()):
        raise MAXError("MAX: подпись не совпала", code="max_bad_signature")

    auth_date = pairs.get("auth_date") or pairs.get("authDate")
    if auth_date:
        try:
            fresh_enough = utcnow().timestamp() - int(auth_date) < max_age_seconds
        except ValueError:
            fresh_enough = False
        if not fresh_enough:
            raise MAXError("MAX: данные устарели, откройте приложение заново", code="max_stale")

    user = pairs.get("user")
    if user:
        try:
            payload = json.loads(user)
        except json.JSONDecodeError as exc:
            raise MAXError("MAX: некорректный user", code="max_bad_user") from exc
        if isinstance(payload, dict):
            return payload
    raise MAXError("MAX: нет данных пользователя", code="max_no_user")


class ProviderSettings:
    """Чтение настроек провайдеров из модульных настроек.

    Объявление SETTINGS в ``module.py`` — источник ключей и значений по
    умолчанию; здесь — разбор в :class:`SocialProvider` и проверка
    «включён и настроен».
    """

    @staticmethod
    def keys(name: str) -> tuple[str, ...]:
        return (
            f"{name}_enabled",
            f"{name}_client_id",
            f"{name}_client_secret",
            f"{name}_scope",
            f"{name}_allowed_emails",
            f"{name}_allowed_domains",
        )

    @staticmethod
    async def values(session: AsyncSession, settings: Any = None) -> dict[str, Any]:
        """Все значения SETTINGS модуля (секреты расшифрованы)."""
        from neurocad_dev.back.module_settings import get_module_settings

        secret = getattr(settings, "secret_key", None) or ""
        if not secret:
            from neurocad_dev.back.settings import AuthSettings

            secret = AuthSettings().secret_key
        return await get_module_settings(session, MODULE_NAME, secret)

    @classmethod
    async def provider(cls, session: AsyncSession, name: str, settings: Any = None) -> SocialProvider:
        spec = provider_spec(name)
        v = await cls.values(session, settings)
        extra: dict[str, Any] = {
            "client_id": str(v.get(f"{name}_client_id") or ""),
            "client_secret": str(v.get(f"{name}_client_secret") or ""),
            "scope": str(v.get(f"{name}_scope") or spec.scope),
        }
        for field_name in ("authorize_url", "token_url", "userinfo_url", "discovery_url"):
            key = f"{name}_{field_name}"
            if key in v:
                extra[field_name] = str(v.get(key) or "")
        if not extra.get("authorize_url"):
            extra["authorize_url"] = spec.authorize_url
        if not extra.get("token_url"):
            extra["token_url"] = spec.token_url
        if not extra.get("userinfo_url"):
            extra["userinfo_url"] = spec.userinfo_url
        if not extra.get("discovery_url"):
            extra["discovery_url"] = spec.oidc_discovery
        emails = [e.strip().lower() for e in str(v.get(f"{name}_allowed_emails") or "").split(",") if e.strip()]
        domains = [
            d.strip().lower().lstrip("@")
            for d in str(v.get(f"{name}_allowed_domains") or "").split(",")
            if d.strip()
        ]
        return SocialProvider(spec, allowed_emails=emails, allowed_domains=domains, **extra)

    @classmethod
    async def is_enabled(cls, session: AsyncSession, name: str, settings: Any = None) -> bool:
        if name not in PROVIDERS:
            return False
        v = await cls.values(session, settings)
        if not (v.get(f"{name}_enabled") is True or str(v.get(f"{name}_enabled")).lower() == "true"):
            return False
        instance = await cls.provider(session, name, settings)
        return instance.configured
