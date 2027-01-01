# app/core/help/module.py
#
# ``/api/help/*`` — база знаний поддержки.
#
#   GET  /api/help/search?q=...     — найти статьи (FTS5, bm25)
#   POST /api/help/ask              — ответ по статьям + LLM (публичный API
#                                     для установок библиотеки без ключа;
#                                     лимит 20/час по IP, суточный бюджет)
#   POST /api/help/reindex          — пересобрать индекс (админ)

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from neurocad_dev.back.auth.models import User

from aai_core.deps import current_admin, manager_of, session_dep
from . import ask as help_ask
from . import search as help_search

TITLE = "База знаний"
VERSION = "0.2.0"
DESCRIPTION = "Поиск и ответы по статьям (FTS5-индекс + публичный API)"
ICON = "book"
UI_PATH = "/help"
MENU_SCREEN = True

# Блок настроек модуля (GET/PATCH /api/help/settings, шестерёнка в сайдбаре).
SETTINGS = [
    {"key": "daily_budget_tokens", "group": "api", "label": "Суточный бюджет токенов API",
     "type": "int", "default": 3_000_000,
     "hint": "Суммарно вход+выход LLM в день на все установки (0 — выключить ответы моделью)"},
    {"key": "cache_ttl", "group": "api", "label": "Кэш ответов, сек",
     "type": "int", "default": 900, "hint": "Одинаковые вопросы не идут в модель повторно"},
    {"key": "site_url", "group": "api", "label": "Адрес сайта для ссылок на статьи",
     "type": "str", "default": "https://new.assistent-ai.ru"},
]

router = APIRouter(prefix="/api/help", tags=["help"])


@router.get("/search")
async def help_search_endpoint(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
):
    query = (request.query_params.get("q") or "").strip()
    if not query:
        return {"query": "", "articles": []}
    await help_search.ensure_index(session)
    articles = await help_search.search_articles(session, query)
    return {"query": query, "articles": articles}


@router.post("/ask")
async def help_ask_endpoint(
    body: help_ask.AskRequest,
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
):
    """Публичный вопрос базе знаний: ответ + источники + заголовки лимитов."""
    return await help_ask.ask(
        session, request, body.question,
        settings=manager_of(request).settings,
    )


@router.post("/reindex")
async def help_reindex(
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    count = await help_search.reindex(session)
    return {"status": "ok", "indexed": count}
