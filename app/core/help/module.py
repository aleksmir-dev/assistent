# app/core/help/module.py
#
# ``/api/help/*`` — поиск по статьям блога (база знаний поддержки).
#
#   GET  /api/help/search?q=...     — найти статьи (FTS5, bm25)
#   POST /api/help/reindex          — пересобрать индекс (админ)

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from neurocad_dev.back.auth.models import User

from aai_core.deps import current_admin, session_dep
from . import search as help_search

TITLE = "База знаний"
VERSION = "0.1.0"
DESCRIPTION = "Поиск ответов по статьям блога (FTS5-индекс)"
ICON = "book"
UI_PATH = "/help"
MENU_SCREEN = True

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


@router.post("/reindex")
async def help_reindex(
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    count = await help_search.reindex(session)
    return {"status": "ok", "indexed": count}
