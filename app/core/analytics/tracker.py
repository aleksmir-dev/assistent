# app/core/analytics/tracker.py
#
# Middleware веб-аналитики (порт app/analytics.py assistent-ai.ru).
#
# Собираем на каждый GET-просмотр: путь, referrer/host, UTM, yclid/gclid,
# устройство/браузер/ОС, город (офлайн-справочник), хеш IP (сам IP не храним),
# длительность ответа, привязку к пользователю и визиту (cookie sid, 30 мин).
#
# События кладутся в очередь и пишутся батчами в фоном воркере — не тормозим
# ответы пользователю. Таблицы: aai_visits / aai_visit_sessions.

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import re
import time
from urllib.parse import parse_qs, urlparse

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware
from sqlalchemy import select

from aai_core.models import Visit, VisitSession

__all__ = ["AnalyticsMiddleware", "parse_ua", "classify_source", "should_track", "hash_ip"]

# --- классификация устройства / браузера / ОС ------------------------------

_BOTS = re.compile(
    r"bot|crawler|spider|crawling|slurp|bingpreview|yandex|googlebot|"
    r"facebookexternalhit|telegrambot|whatsapp|headless|python-requests|"
    r"curl/|wget/|httpx/|go-http-client|ahrefs|semrush|petalbot|applebot",
    re.I,
)
_MOBILE = re.compile(r"iphone|ipod|android.*mobile|windows phone|blackberry|opera mini", re.I)
_TABLET = re.compile(r"ipad|tablet|android(?!.*mobile)|kindle|silk", re.I)

_BROWSERS = [
    ("Yandex", re.compile(r"YaBrowser/([\d.]+)", re.I)),
    ("Edge", re.compile(r"Edg(?:e|A|iOS)?/([\d.]+)", re.I)),
    ("Samsung", re.compile(r"SamsungBrowser/([\d.]+)", re.I)),
    ("Opera", re.compile(r"(?:OPR|Opera)/([\d.]+)", re.I)),
    ("Firefox", re.compile(r"Firefox/([\d.]+)", re.I)),
    ("Chrome", re.compile(r"Chrome/([\d.]+)", re.I)),
    ("Safari", re.compile(r"Version/[\d.]+.*Safari", re.I)),
    ("Safari", re.compile(r"Safari/[\d.]+", re.I)),
]

_OS = [
    ("Android", re.compile(r"Android\s?([\d.]+)?", re.I)),
    ("iOS", re.compile(r"(?:iPhone|iPad|iPod).*?OS ([\d_]+)", re.I)),
    ("Windows", re.compile(r"Windows NT ([\d.]+)", re.I)),
    ("macOS", re.compile(r"Mac OS X ([\d_.]+)", re.I)),
    ("Linux", re.compile(r"Linux", re.I)),
]


def parse_ua(ua: str) -> tuple[str, str, str]:
    """User-Agent → (device, browser, os)."""
    if not ua:
        return "unknown", "unknown", "unknown"
    if _BOTS.search(ua):
        return "bot", "bot", "bot"
    if _TABLET.search(ua):
        device = "tablet"
    elif _MOBILE.search(ua):
        device = "mobile"
    else:
        device = "desktop"

    browser = "other"
    for name, rx in _BROWSERS:
        if rx.search(ua):
            browser = name
            break
    os_name = "other"
    for name, rx in _OS:
        if rx.search(ua):
            os_name = name
            break
    return device, browser, os_name


# --- источник трафика --------------------------------------------------------

_INTERNAL_HOSTS = {"new.assistent-ai.ru", "assistent-ai.ru", "www.assistent-ai.ru", "localhost", "127.0.0.1"}

_SOURCE_MAP = [
    (re.compile(r"^yandex\.(ru|com|by|kz|ua)$", re.I), "Яндекс"),
    (re.compile(r"^google\.[a-z.]+$", re.I), "Google"),
    (re.compile(r"^mail\.ru$", re.I), "Mail.ru"),
    (re.compile(r"^vk\.(com|ru)$|^vkontakte\.ru$|^m\.vk\.com$", re.I), "ВКонтакте"),
    (re.compile(r"^t\.me$|^telegram\.org$", re.I), "Telegram"),
    (re.compile(r"^instagram\.com$", re.I), "Instagram"),
    (re.compile(r"^tiktok\.com$", re.I), "TikTok"),
    (re.compile(r"^dzen\.ru$|^zen\.yandex\.ru$", re.I), "Дзен"),
    (re.compile(r"^pikabu\.ru$", re.I), "Pikabu"),
    (re.compile(r"^habr\.com$", re.I), "Хабр"),
    (re.compile(r"^avito\.ru$", re.I), "Avito"),
    (re.compile(r"^rutube\.ru$|^youtube\.com$|^youtu\.be$", re.I), "Видео"),
    (re.compile(r"^ok\.ru$", re.I), "Одноклассники"),
]


def classify_source(ref_host: str) -> str:
    if not ref_host:
        return "direct"
    for rx, label in _SOURCE_MAP:
        if rx.match(ref_host):
            return label
    return ref_host


def host_of(ref: str) -> str:
    if not ref:
        return ""
    try:
        return (urlparse(ref).hostname or "").lower()
    except ValueError:
        return ""


def strip_www(host: str) -> str:
    return host[4:] if host.startswith("www.") else host


# --- гео по IP (офлайн-справочник; онлайн — необязательно) -------------------

_RU_NET_CITY = [
    ("5.8.", "Москва"), ("5.16.", "Москва"), ("31.13.", "Москва"), ("37.9.", "Москва"),
    ("37.110.", "Москва"), ("46.4.", "Москва"), ("77.88.", "Москва"), ("78.107.", "Москва"),
    ("85.140.", "Москва"), ("87.250.", "Москва"), ("95.108.", "Москва"), ("185.250.", "Москва"),
    ("109.252.", "Москва"), ("2.56.", "Екатеринбург"), ("85.113.", "Екатеринбург"),
    ("195.218.", "Екатеринбург"), ("81.19.", "Санкт-Петербург"), ("95.161.", "Санкт-Петербург"),
    ("78.36.", "Санкт-Петербург"), ("176.59.", "Санкт-Петербург"), ("2.60.", "Новосибирск"),
    ("217.74.", "Новосибирск"), ("84.204.", "Новосибирск"), ("92.242.", "Казань"),
    ("213.191.", "Казань"), ("95.188.", "Ростов-на-Дону"), ("178.176.", "Самара"),
    ("91.214.", "Краснодар"), ("62.109.", "Челябинск"), ("213.87.", "Нижний Новгород"),
    ("80.234.", "Пермь"), ("188.128.", "Уфа"),
]


def query_ip_city(ip: str) -> tuple[str, str]:
    """→ (country, city) по офлайн-справочнику; приватные — LOCAL/localhost."""
    try:
        obj = ipaddress.ip_address(ip)
    except ValueError:
        return "", ""
    if obj.is_private or obj.is_loopback:
        return "LOCAL", "localhost"
    if obj.version == 4:
        s = ip + "."
        for prefix, city in _RU_NET_CITY:
            if s.startswith(prefix):
                return "RU", city
    return "", ""


def client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "")
    if fwd:
        return fwd.split(",")[0].strip()
    real = request.headers.get("x-real-ip", "")
    if real:
        return real.strip()
    return request.client.host if request.client else ""


def hash_ip(ip: str) -> str:
    if not ip:
        return ""
    return hashlib.sha256(("assistent:" + ip).encode()).hexdigest()[:24]


# --- что считаем «страницей» -------------------------------------------------

_SKIP_PREFIXES = (
    "/api/", "/static/", "/assets/", "/favicon", "/robots.txt", "/sitemap",
    "/openapi.json", "/anthropic/", "/v1/", "/auth/", "/models", "/docs",
    "/health", "/chat/config", "/chat/models", "/ui/",
)
_SKIP_EXT = re.compile(r"\.(js|css|map|png|jpe?g|gif|svg|ico|woff2?|ttf|webp)$", re.I)


def should_track(path: str, method: str) -> bool:
    if method != "GET":
        return False
    if path.startswith(_SKIP_PREFIXES):
        return False
    if _SKIP_EXT.search(path):
        return False
    return True


def build_event(
    request: Request, status: int, duration_ms: int, user_id: int | None, new_sid: str = ""
) -> dict:
    qs = parse_qs(request.url.query)

    def q(name: str) -> str:
        return (qs.get(name) or [""])[0][:255]

    ip = client_ip(request)
    ua = request.headers.get("user-agent", "")
    device, browser, os_name = parse_ua(ua)

    ref = request.headers.get("referer", "")[:1000]
    ref_host_full = host_of(ref)
    ref_host = strip_www(ref_host_full)
    internal = ref_host in _INTERNAL_HOSTS or not ref_host

    utm_source = q("utm_source")
    yclid = q("yclid")
    gclid = q("gclid")

    if yclid:
        source = "Яндекс.Директ"
    elif gclid:
        source = "Google Ads"
    elif utm_source:
        source = utm_source[:100]
    elif internal:
        source = "direct" if request.cookies.get("sid") is None else "internal"
    else:
        source = classify_source(ref_host)

    country, city = query_ip_city(ip)
    sid = new_sid or request.cookies.get("sid") or ""
    if not sid:
        sid = hashlib.sha256(f"{ip}{time.time():.0f}{ua}".encode()).hexdigest()[:16]

    return dict(
        ts=int(time.time()),
        session_id=sid,
        user_id=user_id,
        path=request.url.path[:500],
        referrer=ref,
        ref_host=ref_host if not internal else "",
        utm_source=source,
        utm_medium=q("utm_medium"),
        utm_campaign=q("utm_campaign"),
        utm_term=q("utm_term"),
        utm_content=q("utm_content"),
        yclid=yclid,
        gclid=gclid,
        device=device,
        browser=browser,
        os=os_name,
        country=country,
        city=city,
        ip_hash=hash_ip(ip),
        status=status,
        duration_ms=duration_ms,
    )


# --- батч-запись через сессии приложения ------------------------------------

_batch_queue: asyncio.Queue | None = None
_writer: asyncio.Task | None = None
GET_SESSIONS = None  # callable: () -> context manager AsyncSession


def configure_session_factory(factory) -> None:
    """Приложение передаёт сюда фабрику сессий (AuthManager.database.session)."""
    global GET_SESSIONS
    GET_SESSIONS = factory


async def _write_batch(rows: list[dict]) -> None:
    if not rows or GET_SESSIONS is None:
        return
    async with GET_SESSIONS() as db:
        for r in rows:
            db.add(Visit(**r))
        by_session: dict[str, dict] = {}
        for r in rows:
            sid = r.get("session_id") or ""
            if sid:
                by_session.setdefault(sid, r)
        for sid, r in by_session.items():
            existing = (
                await db.execute(select(VisitSession).where(VisitSession.id == sid))
            ).scalars().first()
            if existing:
                existing.pageviews = (existing.pageviews or 0) + 1
            else:
                db.add(
                    VisitSession(
                        id=sid,
                        started_at=r["ts"],
                        landing=r.get("path", ""),
                        ref_host=r.get("ref_host", ""),
                        utm_source=r.get("utm_source", ""),
                        utm_campaign=r.get("utm_campaign", ""),
                        device=r.get("device", ""),
                        city=r.get("city", ""),
                    )
                )
        await db.commit()


async def _writer_loop() -> None:
    assert _batch_queue is not None
    q = _batch_queue
    while True:
        try:
            batch: list[dict] = []
            first = await q.get()
            batch.append(first)
            deadline = time.monotonic() + 0.5
            while len(batch) < 200 and time.monotonic() < deadline:
                try:
                    batch.append(q.get_nowait())
                except asyncio.QueueEmpty:
                    await asyncio.sleep(0.05)
            await _write_batch(batch)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            print(f"[analytics] writer error: {exc}")
            await asyncio.sleep(1)


def enqueue(row: dict) -> None:
    global _batch_queue, _writer
    if _batch_queue is None:
        _batch_queue = asyncio.Queue(maxsize=5000)
    if _writer is None or _writer.done():
        _writer = asyncio.create_task(_writer_loop())
    try:
        _batch_queue.put_nowait(row)
    except asyncio.QueueFull:
        pass


def _user_id_from_request(request: Request, manager) -> int | None:
    """id пользователя без запроса в БД: JWT из cookie и разбор токена."""
    try:
        token = manager.token_from_request(request) if manager is not None else None
        if not token:
            return None
        user = manager.token_verifier  # placeholder; см. ниже
        _ = user
    except Exception:  # noqa: BLE001
        pass
    return None


class AnalyticsMiddleware(BaseHTTPMiddleware):
    """Middleware: после ответа кладёт событие визита в очередь записи."""

    def __init__(self, app, manager=None) -> None:
        super().__init__(app)
        self._manager = manager

    async def dispatch(self, request: Request, call_next):
        start = time.perf_counter()
        response = await call_next(request)
        duration_ms = int((time.perf_counter() - start) * 1000)

        if not should_track(request.url.path, request.method):
            return response

        new_sid = ""
        if not request.cookies.get("sid"):
            try:
                new_sid = hashlib.sha256(
                    f"{client_ip(request)}{time.time():.0f}{request.headers.get('user-agent', '')}".encode()
                ).hexdigest()[:16]
                response.set_cookie(
                    "sid", new_sid, max_age=60 * 30, httponly=True, samesite="lax", path="/"
                )
            except Exception:  # noqa: BLE001
                new_sid = ""

        user_id = None
        manager = self._manager or getattr(request.app.state, "auth", None)
        if manager is not None:
            try:
                # Разбор токена без обращения к БД через пул сессий (если доступен):
                # auth_manager хранит user_id в JWT sub.
                import jwt

                token = manager.token_from_request(request)
                if token:
                    payload = jwt.decode(token, manager.settings.secret_key, algorithms=["HS256"], options={"verify_aud": False})
                    sub = payload.get("sub")
                    if sub and str(sub).isdigit():
                        user_id = int(sub)
            except Exception:  # noqa: BLE001
                user_id = None

        try:
            enqueue(build_event(request, response.status_code, duration_ms, user_id, new_sid))
        except Exception as exc:  # noqa: BLE001
            print(f"[analytics] build error: {exc}")

        return response
