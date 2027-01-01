# app/core/help/ask.py
#
# Публичный API базы знаний: POST /api/help/ask.
#
# Отвечает на вопросы по статьям сайта (поиск по aai_kb_chunks + LLM) —
# им пользуются установки библиотеки assistent, у которых нет своего
# ключа модели. Защита от «халявщиков» без регистраций и ключей:
#
#   1. лимит 20 вопросов/час с одного IP (429 + заголовки);
#   2. суточный бюджет токенов на весь сервер (настройка
#      module.help.daily_budget_tokens, по умолчанию 3 000 000);
#   3. заголовки X-RateLimit-Limit/Remaining/Reset в каждом ответе;
#   4. кэш одинаковых вопросов (настройка module.help.cache_ttl).

from __future__ import annotations

import re
import time
from collections import OrderedDict, deque
from datetime import UTC, datetime

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.support import agent as support_agent

#: вопросов с одного IP за окно
LIMIT_PER_IP = 20
#: окно лимита, сек
WINDOW_SECONDS = 3600
#: суточный бюджет токенов (вход + выход), если настройка не задана
DEFAULT_DAILY_BUDGET_TOKENS = 3_000_000
#: время жизни кэша ответа, сек
DEFAULT_CACHE_TTL = 900
#: сколько разных вопросов держать в кэше
CACHE_MAX = 500
#: адрес сайта для ссылок на статьи (можно переопределить настройкой)
DEFAULT_SITE_URL = "https://new.assistent-ai.ru"


class AskRequest(BaseModel):
    question: str = Field(min_length=2, max_length=2000)


class RateLimited(HTTPException):
    """Лимит вопросов с IP исчерпан."""

    def __init__(self, headers: dict[str, str]):
        super().__init__(
            status_code=429,
            detail="Лимит бесплатных вопросов исчерпан (20 в час). Попробуйте позже.",
            headers=headers,
        )


class BudgetExceeded(HTTPException):
    """Суточный бюджет токенов сервера исчерпан."""

    def __init__(self, headers: dict[str, str]):
        super().__init__(
            status_code=429,
            detail="База знаний сегодня исчерпала лимит. Загляните позже.",
            headers=headers,
        )


#: IP → очередь меток времени запросов за последний час
_hits: dict[str, deque[float]] = {}
#: норм. вопрос → (момент протухания, ответ)
_cache: OrderedDict[str, tuple[float, dict]] = OrderedDict()


def _ip(request: Request) -> str:
    return (request.client.host if request.client else "unknown") or "unknown"


def _norm_key(question: str) -> str:
    return re.sub(r"\s+", " ", (question or "").strip().lower())


def _limit_headers(now: float, hits: deque[float]) -> tuple[dict[str, str], int]:
    while hits and hits[0] <= now - WINDOW_SECONDS:
        hits.popleft()
    remaining = LIMIT_PER_IP - len(hits)
    reset = int(WINDOW_SECONDS - (now - hits[0])) if hits else WINDOW_SECONDS
    return {
        "X-RateLimit-Limit": str(LIMIT_PER_IP),
        "X-RateLimit-Remaining": str(max(0, remaining)),
        "X-RateLimit-Reset": str(reset),
    }, max(0, remaining)


async def _setting_int(session: AsyncSession, key: str, default: int) -> int:
    try:
        row = (
            await session.execute(
                text("SELECT value FROM nc_settings WHERE nav_id = 0 AND key = :k"),
                {"k": key},
            )
        ).first()
        if row and str(row[0]).strip():
            return int(float(str(row[0]).replace(",", ".")))
    except Exception:  # noqa: BLE001 - таблица настроек необязательна
        pass
    return default


async def _setting_str(session: AsyncSession, key: str, default: str) -> str:
    try:
        row = (
            await session.execute(
                text("SELECT value FROM nc_settings WHERE nav_id = 0 AND key = :k"),
                {"k": key},
            )
        ).first()
        if row and str(row[0]).strip():
            return str(row[0]).strip()
    except Exception:  # noqa: BLE001
        pass
    return default


async def _ensure_usage_table(session: AsyncSession) -> None:
    await session.execute(text(
        "CREATE TABLE IF NOT EXISTS aai_help_usage ("
        " day TEXT PRIMARY KEY,"
        " requests INTEGER NOT NULL DEFAULT 0,"
        " tokens INTEGER NOT NULL DEFAULT 0)"
    ))
    await session.commit()


async def _day_usage(session: AsyncSession, day: str) -> int:
    row = (
        await session.execute(
            text("SELECT tokens FROM aai_help_usage WHERE day = :d"), {"d": day}
        )
    ).first()
    return int(row[0] or 0) if row else 0


async def _add_usage(session: AsyncSession, day: str, tokens: int) -> None:
    await session.execute(
        text(
            "INSERT INTO aai_help_usage (day, requests, tokens) VALUES (:d, 1, :t) "
            "ON CONFLICT(day) DO UPDATE SET requests = requests + 1, tokens = tokens + :t"
        ),
        {"d": day, "t": tokens},
    )
    await session.commit()


def _source_url(slug: str, site_url: str) -> str:
    slug = str(slug or "").strip("/")
    if not slug:
        return site_url
    if slug.startswith("core/"):
        return f"{site_url}/{slug}"
    return f"{site_url}/blog/{slug}"


async def ask(
    session: AsyncSession,
    request: Request,
    question: str,
    *,
    settings=None,
) -> JSONResponse:
    """Один вопрос → JSON-ответ с лимитами. Вызывается из /api/help/ask."""
    now = time.time()
    ip = _ip(request)
    hits = _hits.setdefault(ip, deque())
    # вопрос засчитываем сразу — до обращения к модели
    hits.append(now)
    headers, remaining = _limit_headers(now, hits)
    if remaining <= 0:
        raise RateLimited(headers)

    key = _norm_key(question)
    cached = _cache.get(key)
    if cached is not None and cached[0] > now:
        return JSONResponse(cached[1], headers=headers)

    cache_ttl = await _setting_int(session, "module.help.cache_ttl", DEFAULT_CACHE_TTL)
    site_url = await _setting_str(session, "module.help.site_url", DEFAULT_SITE_URL)
    budget = await _setting_int(
        session, "module.help.daily_budget_tokens", DEFAULT_DAILY_BUDGET_TOKENS
    )

    await _ensure_usage_table(session)
    day = datetime.now(UTC).date().isoformat()
    used = await _day_usage(session, day)
    if used >= budget:
        raise BudgetExceeded(headers)

    try:
        result = await support_agent.answer(session, None, question, settings=settings)
    except Exception as exc:  # noqa: BLE001 - нет ключа/сети модели
        print(f"[help] ответ базы знаний не получен: {exc}")
        return JSONResponse(
            {"detail": "База знаний временно недоступна. Попробуйте позже."},
            status_code=503,
            headers=headers,
        )

    tokens_in = int((result.get("tokens") or {}).get("in", 0) or 0)
    tokens_out = int((result.get("tokens") or {}).get("out", 0) or 0)
    await _add_usage(session, day, tokens_in + tokens_out)

    sources = [
        {"title": s.get("title", ""), "url": _source_url(s.get("slug", ""), site_url)}
        for s in (result.get("sources") or [])
    ]
    answer = {
        "answer": (result.get("text") or "").strip(),
        "sources": sources,
        "kb_hit": bool(sources),
        "off_topic": bool(result.get("off_topic")),
    }

    _cache[key] = (now + cache_ttl, answer)
    while len(_cache) > CACHE_MAX:
        _cache.popitem(last=False)

    return JSONResponse(answer, headers=headers)
