# app/core/satellites/module.py
#
# ``/api/satellites/admin/*`` + ``POST /api/satellites/report`` — сайты-спутники
# (порт app/api_satellites.py + app/satellites.py assistent-ai.ru).
#
#   GET  /api/satellites/admin          — список доменов и сводка
#   POST /api/satellites/admin/check    — проверить сейчас (HTTP, sitemap, robots)
#   GET  /api/satellites/admin/orders   — ожидающие заказы статей (заглушка)
#   POST /api/satellites/report          — отчёт от внешнего сайта (X-Api-Key)

from __future__ import annotations

import asyncio
import re
from datetime import UTC, datetime

import httpx
from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from neurocad_dev.back.auth.models import User

from aai_core.deps import current_admin, session_dep
from aai_core.helpers import env
from aai_core.models import ClientEvent, SatelliteSite

TITLE = "Сайты-спутники"
VERSION = "0.1.0"
DESCRIPTION = "Доступность, sitemap, статьи, посещения доменов-спутников"
ICON = "globe"
UI_PATH = "/satellites"
MENU_SCREEN = True

SATELLITES: list[tuple[str, str]] = [
    ("aleksmir.ru", "Персональный сайт Смирнова А.В."),
    ("aident.ru", "Продуктивность и планировщики"),
    ("alnat.ru", "Наука и космос"),
    ("atou.ru", "Работа и подработка"),
    ("chat-gpt-ai.ru", "AI-сервисы и чат-боты"),
    ("comanda-ai.ru", "Мессенджеры и команды"),
    ("command-ai.ru", "Программирование с ИИ"),
    ("ecoevery.ru", "Экология"),
    ("ecopiros.ru", "Природа России"),
    ("filicia.club", "Домашние питомцы"),
    ("filicia.ru", "Кошки"),
    ("firmasoft.ru", "Бизнес-софт"),
    ("gainway.ru", "Онлайн-курсы"),
    ("glass-doc.ru", "Здоровье и привычки"),
    ("goldrune.ru", "Веб-студии"),
    ("goldrunes.com", "Руны и эзотерика"),
    ("iks-ai.ru", "IKS AI"),
    ("im-dating.ru", "Сайты знакомств"),
    ("krasa74.ru", "Места Челябинска"),
    ("mind-ai.ru", "Нейросети для учёбы"),
    ("photosmarket.ru", "Фотостоки"),
    ("pytexpert.ru", "Python и хостинг"),
    ("rodunit.ru", "Семья и традиции"),
    ("status-ai.ru", "Новости ИИ"),
    ("thaiyoga.ru", "Йога и здоровье"),
    ("union-ai.ru", "Объединения в ИИ"),
    ("volnotok.ru", "Здоровый образ жизни"),
    ("neurocad-dev.ru", "Разработка и тесты движка"),
    ("neurocad.ru", "Движок сайтов-спутников"),
    ("assistent-ai.ru", "Основной сайт сервиса"),
]

TIMEOUT = 15
router = APIRouter(tags=["satellites"])


async def _check_site(domain: str) -> dict:
    result = {
        "domain": domain, "http": 0, "title": "", "has_sitemap": False,
        "has_robots": False, "articles": 0, "broken": 0, "broken_list": [],
    }
    base = f"https://{domain}"
    try:
        async with httpx.AsyncClient(
            timeout=TIMEOUT, follow_redirects=True,
            headers={"User-Agent": "Mozilla/5.0 (compatible; AssistentBot/1.0)"},
        ) as c:
            r = await c.get(base)
            result["http"] = r.status_code
            html = r.text if r.status_code == 200 else ""
            m = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
            if m:
                result["title"] = m.group(1).strip()[:120]
            bad = re.findall(r"href=['\"](page:[a-z0-9_-]+)['\"]", html, re.I)
            if bad:
                result["broken"] = len(set(bad))
                result["broken_list"] = sorted(set(bad))[:10]
            try:
                sm = await c.get(f"{base}/sitemap.xml")
                if sm.status_code == 200:
                    result["has_sitemap"] = True
                    result["articles"] = len(re.findall(r"<loc>", sm.text))
            except Exception:  # noqa: BLE001
                pass
            try:
                rb = await c.get(f"{base}/robots.txt")
                result["has_robots"] = rb.status_code == 200
            except Exception:  # noqa: BLE001
                pass
    except Exception:  # noqa: BLE001
        pass
    return result


async def check_all(session: AsyncSession, save: bool = True) -> list[dict]:
    sem = asyncio.Semaphore(6)

    async def one(domain: str, topic: str) -> dict:
        async with sem:
            res = await _check_site(domain)
        res["topic"] = topic
        res.setdefault("visits", 0)
        res.setdefault("pageviews", 0)
        return res

    rows = await asyncio.gather(*[one(d, t) for d, t in SATELLITES])
    if save:
        now = datetime.now(UTC)
        for res in rows:
            row = (
                await session.execute(select(SatelliteSite).where(SatelliteSite.domain == res["domain"]))
            ).scalars().first()
            if row is None:
                row = SatelliteSite(domain=res["domain"])
                session.add(row)
            row.topic = res.get("topic", "")
            row.title = res.get("title", "")
            row.http = int(res.get("http") or 0)
            row.articles = int(res.get("articles") or 0)
            row.has_sitemap = bool(res.get("has_sitemap"))
            row.has_robots = bool(res.get("has_robots"))
            row.broken = int(res.get("broken") or 0)
            row.visits = int(res.get("visits") or 0)
            row.pageviews = int(res.get("pageviews") or 0)
            row.checked_at = now
        await session.commit()
    return rows


@router.get("/api/satellites/admin")
async def list_sites(
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    rows = (
        await session.execute(select(SatelliteSite).order_by(SatelliteSite.domain))
    ).scalars().all()
    if not rows:
        return {
            "sites": [
                {"domain": d, "topic": t, "http": 0, "articles": 0, "visits": 0, "broken": 0, "checked_at": None}
                for d, t in SATELLITES
            ],
            "summary": {"total": len(SATELLITES), "ok": 0, "visits": 0, "articles": 0, "broken": 0},
        }
    sites = [
        {
            "domain": r.domain, "topic": r.topic, "title": r.title, "http": r.http,
            "articles": r.articles, "visits": r.visits, "pageviews": r.pageviews,
            "broken": r.broken, "has_sitemap": r.has_sitemap,
            "checked_at": r.checked_at.strftime("%d.%m %H:%M") if r.checked_at else None,
        }
        for r in rows
    ]
    ok = sum(1 for s in sites if s["http"] == 200)
    return {
        "sites": sites,
        "summary": {
            "total": len(sites), "ok": ok,
            "visits": sum(s["visits"] for s in sites),
            "articles": sum(s["articles"] for s in sites),
            "broken": sum(s["broken"] for s in sites),
        },
    }


@router.post("/api/satellites/admin/check")
async def check_now(
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    rows = await check_all(session, save=True)
    ok = sum(1 for r in rows if r["http"] == 200)
    return {
        "status": "ok",
        "checked": len(rows),
        "alive": ok,
        "dead": len(rows) - ok,
        "broken": sum(1 for r in rows if r["broken"] > 0),
        "visits": sum(r["visits"] for r in rows),
    }


@router.get("/api/satellites/admin/orders")
async def list_orders(_admin: User = Depends(current_admin)):  # noqa: B008
    from . import orders as sat_orders

    items = await sat_orders.pending()
    return {"count": len(items), "items": items, "key_configured": bool(sat_orders.key())}


@router.post("/api/satellites/report")
async def accept_report(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    x_api_key: str | None = Header(default=None, alias="X-Api-Key"),  # noqa: B008
):
    key = env("SATELLITE_API_KEY")
    if not key or (x_api_key or "") != key:
        return JSONResponse({"detail": "Forbidden"}, status_code=403)
    try:
        data = await request.json()
    except Exception:  # noqa: BLE001
        data = {}
    import time as _t

    kind = str(data.get("kind") or "bug")

    # сводка состояния всех сайтов
    if kind == "health":
        updated = 0
        from aai_core.models import SatelliteSite

        for s in (data.get("sites") or []):
            dom = str(s.get("domain") or "").strip()
            if not dom:
                continue
            row = (
                await session.execute(select(SatelliteSite).where(SatelliteSite.domain == dom))
            ).scalars().first()
            if row is None:
                row = SatelliteSite(domain=dom)
                session.add(row)
            row.http = int(s.get("http") or 0)
            row.articles = int(s.get("articles") or 0)
            updated += 1
        await session.commit()
        return {"status": "logged", "updated": updated}

    # сообщение о баге
    domain = str(data.get("domain") or "?")
    message = str(data.get("message") or "").strip()
    severity = str(data.get("severity") or "error")
    component = str(data.get("component") or "site")
    details = str(data.get("details") or "")
    if not message:
        return JSONResponse({"detail": "message required"}, status_code=400)
    text = f"[сателлит {domain}] {message}"
    if details:
        text += f" — {details[:300]}"

    from aai_core.models import AgentMessage

    session.add(AgentMessage(agent="system", kind="report", text=text[:900]))
    session.add(ClientEvent(
        user_id=None, email="satellite", kind=f"satellite_{severity}",
        detail=f"{text} ({component})"[:500], ts=int(_t.time()),
    ))
    await session.commit()
    return {"status": "ok"}
