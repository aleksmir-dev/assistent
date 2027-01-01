# app/core/partner_login/module.py
#
# «Вход через партнёров» — внешний модуль neurocad-dev: вход на сайт через
# Яндекс, VK ID, Сбер ID, Mail.ru, MAX. Вынесен из библиотеки neurocad-dev
# (раньше был neurocad_dev/back/social).
#
#   GET  /api/partner_login/start/{provider}?next=/...   — начать OAuth-вход
#   GET  /api/partner_login/callback/{provider}          — вернуться от провайдера
#   POST /api/partner_login/max/token                    — MAX mini app: initData → сессия
#
# Провайдеры регистрируются в реестре методов входа библиотеки
# (neurocad_dev.back.auth.providers.register_provider) с ``kind="oauth"``
# (MAX — ``kind="miniapp"``). /auth/config отдаёт их как providers — кнопки
# на /login и /register рисует общий компонент AuthMethods. Настройки
# (client_id/secret/…) — SETTINGS модуля: страница «Настройки» модуля
# (/module/partner_login/settings), ключи в nc_settings: module.partner_login.*

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from neurocad_dev.back.auth.models import OAuthState
from neurocad_dev.back.auth.providers import AuthIdentity, AuthProvider, register_provider
from neurocad_dev.back.auth.utils import as_utc, utcnow
from neurocad_dev.back.errors import AuthError
from neurocad_dev.back.settings import AuthSettings

from .oauth import OAuthClient, OAuthError
from .providers import PROVIDERS, PROVIDER_TITLES, SocialProvider, provider_spec
from .service import MODULE_NAME, MAXError, ProviderSettings, verify_max_init_data

TITLE = "Вход через партнёров"
VERSION = "0.1.0"
DESCRIPTION = "Вход на сайт через Яндекс, VK ID, Сбер ID, Mail.ru, MAX"
ICON = "key"

logger = logging.getLogger("partner_login")

STATE_TTL_MIN = 10

#: провайдеры, у которых нет OAuth-сервера (вход внутри мини-приложения)
_MINIAPP = {"max"}


# ---------------------------------------------------------------- SETTINGS


def _provider_settings_defs() -> list[dict[str, Any]]:
    """Объявления SETTINGS модуля: по группе на провайдера."""
    out: list[dict[str, Any]] = []
    for name, spec in PROVIDERS.items():
        g, gt = name, spec.title
        out.append(
            {
                "key": f"{name}_enabled",
                "group": g,
                "group_title": gt,
                "label": "Включить вход",
                "type": "bool",
                "default": False,
            }
        )
        if spec.oidc_discovery:
            out.append(
                {
                    "key": f"{name}_discovery_url",
                    "group": g,
                    "group_title": gt,
                    "label": "URL OIDC-конфигурации",
                    "type": "str",
                    "default": spec.oidc_discovery,
                }
            )
        elif name != "max":
            out.append(
                {
                    "key": f"{name}_authorize_url",
                    "group": g,
                    "group_title": gt,
                    "label": "URL авторизации",
                    "type": "str",
                    "default": spec.authorize_url,
                }
            )
            out.append(
                {
                    "key": f"{name}_token_url",
                    "group": g,
                    "group_title": gt,
                    "label": "URL получения токена",
                    "type": "str",
                    "default": spec.token_url,
                }
            )
            out.append(
                {
                    "key": f"{name}_userinfo_url",
                    "group": g,
                    "group_title": gt,
                    "label": "URL профиля",
                    "type": "str",
                    "default": spec.userinfo_url,
                }
            )
        if name == "max":
            out.append(
                {
                    "key": f"{name}_client_id",
                    "group": g,
                    "group_title": gt,
                    "label": "@username бота",
                    "type": "str",
                    "default": "",
                    "hint": "username бота MAX (без @) для входа в мини-приложении",
                }
            )
            out.append(
                {
                    "key": f"{name}_client_secret",
                    "group": g,
                    "group_title": gt,
                    "label": "Токен бота",
                    "type": "str",
                    "secret": True,
                    "hint": "токен бота MAX: им проверяется подпись initData",
                }
            )
        else:
            out.append(
                {
                    "key": f"{name}_client_id",
                    "group": g,
                    "group_title": gt,
                    "label": "Client ID",
                    "type": "str",
                    "default": "",
                }
            )
            out.append(
                {
                    "key": f"{name}_client_secret",
                    "group": g,
                    "group_title": gt,
                    "label": "Client Secret",
                    "type": "str",
                    "secret": True,
                }
            )
            out.append(
                {
                    "key": f"{name}_scope",
                    "group": g,
                    "group_title": gt,
                    "label": "Scope",
                    "type": "str",
                    "default": spec.scope,
                }
            )
        out.append(
            {
                "key": f"{name}_allowed_emails",
                "group": g,
                "group_title": gt,
                "label": "Разрешённые email (через запятую)",
                "type": "str",
                "default": "",
                "hint": "пусто — любой; список — только эти адреса",
            }
        )
        out.append(
            {
                "key": f"{name}_allowed_domains",
                "group": g,
                "group_title": gt,
                "label": "Разрешённые домены (через запятую)",
                "type": "str",
                "default": "",
                "hint": "пусто — любой домен; company.ru — только свои",
            }
        )
    return out


SETTINGS = _provider_settings_defs()


# ---------------------------------------------------- pending identity (callback → authenticate)

#: state -> identity, подготовленный callback-роутом для AuthProvider.authenticate
#: (живёт считанные секунды, пока /auth/providers/{name}/login вызывает провайдера)
_PENDING: dict[str, AuthIdentity] = {}


def _identity_from_profile(provider: SocialProvider, data: dict[str, Any]) -> AuthIdentity:
    subject, email, name = provider.reader.read(data)
    return AuthIdentity(subject=str(subject), email=email, display_name=name)


# ---------------------------------------------------------------- AuthProvider


class PartnerAuthProvider(AuthProvider):
    """Провайдер входа через партнёра (Яндекс, VK ID, Сбер ID, Mail.ru).

    ``kind="oauth"``: на странице входа — кнопка «Войти через …», уводящая
    на наш ``start_url`` (``/api/partner_login/start/<name>?next={next}``).
    После обмена кода на профиль callback редиректит на
    ``/auth/providers/<name>/login`` с одноразовым ``ticket`` — ``authenticate``
    отдаёт подготовленную личность Identity (аккаунт/сессию ведёт AuthService).
    """

    kind = "oauth"
    priority = 60

    def __init__(self, name: str) -> None:
        spec = provider_spec(name)
        self.name = name
        self.title = spec.title
        self.description = ""
        self.start_url = f"/api/partner_login/start/{name}?next={{next}}"

    def enabled(self) -> bool:
        # синхронную проверку не можем (настройки в БД) — только enabled_in
        return False

    async def enabled_in(self, session: Any) -> bool:
        return await ProviderSettings.is_enabled(session, self.name)

    async def authenticate(self, context: Any, payload: dict[str, Any]) -> AuthIdentity | None:
        ticket = str(payload.get("ticket") or payload.get("state") or "")
        if not ticket:
            return None
        return _PENDING.pop(ticket, None)


class MaxMiniAppProvider(AuthProvider):
    """Вход через MAX: мини-приложение передаёт подписанный initData."""

    kind = "miniapp"
    priority = 60
    name = "max"
    title = "MAX"
    start_url = None

    def enabled(self) -> bool:
        return False

    async def enabled_in(self, session: Any) -> bool:
        return await ProviderSettings.is_enabled(session, "max")

    async def authenticate(self, context: Any, payload: dict[str, Any]) -> AuthIdentity | None:
        init_data = str(payload.get("initData") or payload.get("init_data") or "")
        if not init_data:
            return None
        # токен бота читаем из настроек модуля (нужна сессия) — кладёт callback-роут
        payload_identity = _PENDING.pop(init_data, None)
        if payload_identity is not None:
            return payload_identity
        return None


for _name in PROVIDERS:
    register_provider(PartnerAuthProvider(_name) if _name not in _MINIAPP else MaxMiniAppProvider())
    # при импорте модуля всё зарегистрировано: /auth/config покажет включённые


# ---------------------------------------------------------------- router

router = APIRouter(prefix="/api/partner_login", tags=["partner_login"])


async def _session(request: Request):
    gen = request.app.state.auth.get_session().__aiter__()
    session: AsyncSession = await gen.__anext__()
    try:
        yield session
    finally:
        await gen.aclose()


def _manager(request: Request):
    return request.app.state.auth


async def _public_base(request: Request, manager: Any, session: AsyncSession) -> str:
    from neurocad_dev.back.settings_store import SettingsStore

    store = SettingsStore(session, manager.settings)
    base = str(await store.get("app.base_url") or "").rstrip("/")
    return base or str(request.base_url).rstrip("/")


async def _redirect_uri(request: Request, manager: Any, session: AsyncSession, provider: str) -> str:
    return f"{await _public_base(request, manager, session)}/api/partner_login/callback/{provider}"


def _front(path: str, **params: str) -> RedirectResponse:
    query = f"?{urlencode(params)}" if params else ""
    return RedirectResponse(f"{path}{query}", status_code=303)


def _safe_next(value: str | None) -> str:
    value = (value or "").strip()
    if not value.startswith("/") or value.startswith("//"):
        return "/"
    return value[:512]


async def _active_provider(session: AsyncSession, manager: Any, name: str) -> SocialProvider:
    from neurocad_dev.back.errors import NotFound

    if name not in PROVIDERS:
        raise NotFound("Этот способ входа не подключён", code="provider_disabled")
    if not await ProviderSettings.is_enabled(session, name, manager.settings):
        raise NotFound("Этот способ входа не подключён", code="provider_disabled")
    return await ProviderSettings.provider(session, name, manager.settings)


async def _remember(session: AsyncSession, provider: SocialProvider, *, state: str,
                    code_verifier: str | None, nonce: str | None, next_path: str) -> None:
    now = utcnow()
    from datetime import timedelta

    session.add(
        OAuthState(
            state=state,
            provider=provider.name,
            code_verifier=code_verifier,
            code_challenge=None,
            nonce=nonce,
            next_path=_safe_next(next_path),
            created_at=now,
            expires_at=now + timedelta(minutes=STATE_TTL_MIN),
        )
    )
    await session.commit()


async def _consume_state(session: AsyncSession, provider: str, state: str) -> OAuthState:
    if not state:
        raise OAuthError("Отсутствует параметр state", code="oauth_no_state")
    row = await session.get(OAuthState, state)
    if row is None or row.provider != provider:
        raise OAuthError("Сессия входа не найдена — начните заново", code="oauth_bad_state")
    if as_utc(row.expires_at) < utcnow():
        raise OAuthError("Истекло время входа — начните заново", code="oauth_state_expired")
    await session.delete(row)
    await session.commit()
    return row


@router.get("/start/{provider}")
async def start(
    provider: str,
    request: Request,
    next: str = Query("/", max_length=512),
    session: AsyncSession = Depends(_session),  # noqa: B008
) -> Response:
    """Начать OAuth-вход: запомнить state и увести браузер к провайдеру."""
    from neurocad_dev.back.errors import NotFound

    manager = _manager(request)
    try:
        active = await _active_provider(session, manager, provider)
    except NotFound as exc:
        return _front("/login", login_error=exc.message)
    if not active.authorize_url:
        return _front("/login", login_error="Этот способ входа не подключён")
    redirect_uri = await _redirect_uri(request, manager, session, provider)
    client = OAuthClient(active, redirect_uri=redirect_uri)
    url, pending = client.start()
    await _remember(
        session,
        active,
        state=pending.state,
        code_verifier=pending.code_verifier,
        nonce=pending.nonce,
        next_path=_safe_next(next),
    )
    return RedirectResponse(url, status_code=303)


@router.get("/callback/{provider}")
async def callback(
    provider: str,
    request: Request,
    code: str = Query(""),
    state: str = Query(""),
    device_id: str = Query(""),
    error: str = Query(""),
    error_description: str = Query(""),
    session: AsyncSession = Depends(_session),  # noqa: B008
) -> Response:
    """Провайдер вернул код: обменять его на профиль и войти через AuthService."""
    manager = _manager(request)
    if error:
        logger.info("partner %s cancelled: %s %s", provider, error, error_description)
        return _front("/login", login_error="Вход отменён")

    try:
        active = await _active_provider(session, manager, provider)
        pending = await _consume_state(session, provider, state)
        client = OAuthClient(active, redirect_uri=await _redirect_uri(request, manager, session, provider))
        token = await client.exchange(
            code,
            code_verifier=pending.code_verifier,
            device_id=device_id or pending.device_id,
            nonce=pending.nonce,
        )
        identity = _identity_from_profile(active, await client.profile(token))
        if not active.email_allowed(identity.email or ""):
            raise OAuthError("Вход через этого провайдера доступен только для сотрудников",
                             code="email_not_allowed")
    except AuthError as exc:
        logger.info("partner %s failed: %s (%s)", provider, exc.message, exc.code)
        return _front("/login", login_error=exc.message)

    # сессию заводит AuthService (аккаунт, линк identity, кука) — через тем же
    # провайдером registered auth method; личность передаём одноразовым ticket
    ticket = state
    _PENDING[ticket] = identity
    from neurocad_dev.back.auth.providers import get_registry

    method = get_registry().get(provider)
    if method is None:
        _PENDING.pop(ticket, None)
        return _front("/login", login_error="Этот способ входа не подключён")
    try:
        info = await manager.auth_service(session).login_with_provider(
            method,
            {"ticket": ticket},
            remember=True,
            user_agent=request.headers.get("user-agent"),
            ip=request.client.host if request.client else None,
        )
    except AuthError as exc:
        _PENDING.pop(ticket, None)
        logger.info("partner %s sign-in failed: %s (%s)", provider, exc.message, exc.code)
        return _front("/login", login_error=exc.message)

    response = _front(_safe_next(pending.next_path))
    manager.set_session_cookie(response, info.token, info.max_age)
    return response


@router.post("/max/token")
async def max_token(
    request: Request,
    session: AsyncSession = Depends(_session),  # noqa: B008
) -> Response:
    """MAX mini app: подписанный initData → сессия (кука)."""
    manager = _manager(request)
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    init_data = str((body or {}).get("initData") or (body or {}).get("init_data") or "")
    remember = bool((body or {}).get("remember", True))

    try:
        v = await ProviderSettings.values(session, manager.settings)
        if not (v.get("max_enabled") is True or str(v.get("max_enabled")).lower() == "true"):
            raise MAXError("Этот способ входа не подключён", code="provider_disabled")
        bot_token = str(v.get("max_client_secret") or "")
        if not bot_token:
            raise MAXError("MAX не настроен: добавьте токен бота в настройках", code="max_not_configured")
        payload = verify_max_init_data(init_data, bot_token)
        subject = str(payload.get("id") or payload.get("user_id") or "")
        if not subject:
            raise MAXError("MAX: нет идентификатора пользователя", code="max_no_user")
        import json

        display_name = " ".join(
            part for part in (payload.get("first_name"), payload.get("last_name")) if part
        ) or payload.get("name")
        identity = AuthIdentity(
            subject=subject,
            email=payload.get("email"),
            display_name=display_name,
        )
        _PENDING[init_data] = identity
        from neurocad_dev.back.auth.providers import get_registry

        method = get_registry().get("max")
        if method is None:
            raise MAXError("Этот способ входа не подключён", code="provider_disabled")
        info = await manager.auth_service(session).login_with_provider(
            method,
            {"initData": init_data},
            remember=remember,
            user_agent=request.headers.get("user-agent"),
            ip=request.client.host if request.client else None,
        )
    except AuthError as exc:
        _PENDING.pop(init_data, None)
        return JSONResponse({"detail": exc.message, "code": getattr(exc, "code", "")}, status_code=400)
    except Exception as exc:  # noqa: BLE001
        _PENDING.pop(init_data, None)
        logger.warning("max token failed: %s", exc)
        return JSONResponse({"detail": str(exc)}, status_code=400)

    response = Response(status_code=204)
    manager.set_session_cookie(response, info.token, info.max_age)
    return response


# ---------------------------------------------------------------- public settings sync


async def write_settings(session: AsyncSession, values: dict[str, Any]) -> None:
    """Записать настройки провайдеров (используется интеграциями проекта)."""
    from neurocad_dev.back.module_settings import _fernet, module_settings_prefix, setting_key  # noqa: PLC2701
    from neurocad_dev.back.auth.models import SettingOverride
    from sqlalchemy import select

    secret_key = AuthSettings().secret_key
    fernet = _fernet(secret_key)
    by_key = {d["key"]: d for d in SETTINGS}
    prefix = module_settings_prefix(MODULE_NAME)
    rows = (await session.execute(select(SettingOverride).where(SettingOverride.key.like(prefix + "%")))).scalars().all()
    existing = {r.key[len(prefix):]: r for r in rows}
    for key, raw_value in values.items():
        spec = by_key.get(key)
        if spec is None:
            continue
        if spec.get("secret") and (raw_value is None or raw_value == ""):
            continue
        full = setting_key(MODULE_NAME, key)
        row = existing.get(key)
        if row is None:
            row = SettingOverride(key=full, is_secret=bool(spec.get("secret")))
            session.add(row)
        if raw_value is None:
            row.value = None
        elif spec.get("secret"):
            row.value = fernet.encrypt(str(raw_value).encode("utf-8")).decode("ascii")
        elif spec.get("type") == "bool":
            row.value = "true" if raw_value else "false"
        else:
            row.value = str(raw_value)
        row.is_secret = bool(spec.get("secret"))
    await session.commit()
