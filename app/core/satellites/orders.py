# app/core/satellites/orders.py
#
# Заказы тем для блога от сайтов-спутников (neurocad.ru) и заказы статей
# на спутники (порт app/satellite_orders.py assistent-ai.ru).
#
# Протокол v1.0:
#   GET  {BASE}/api/satellite/blog-request/pending?limit=50
#   POST {BASE}/api/satellite/blog-request/{id}/taken
#   POST {BASE}/api/satellite/article
#
# Ключ доступа — SATELLITE_API_KEY (X-Api-Key).

from __future__ import annotations

import uuid

import httpx
from sqlalchemy import select

from aai_core.helpers import env
from aai_core.models import BlogPost

BASE = "https://neurocad.ru"
SITE = "https://new.assistent-ai.ru"
TIMEOUT = 25


def key() -> str:
    return env("SATELLITE_API_KEY")


def _headers() -> dict[str, str]:
    return {"X-Api-Key": key(), "Accept": "application/json"}


async def pending(limit: int = 50) -> list[dict]:
    """Забрать ожидающие заказы тем. Пусто без ключа или при ошибке."""
    if not key():
        return []
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            r = await client.get(
                f"{BASE}/api/satellite/blog-request/pending",
                params={"limit": limit},
                headers=_headers(),
            )
        if r.status_code != 200:
            print(f"[orders] pending: {r.status_code} {r.text[:120]}")
            return []
        return list(r.json().get("items") or [])
    except Exception as exc:  # noqa: BLE001
        print(f"[orders] pending недоступен: {exc}")
        return []


async def mark_taken(order_id: int) -> bool:
    """Сообщить сателлиту, что заказ взят в работу."""
    if not key():
        return False
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            r = await client.post(
                f"{BASE}/api/satellite/blog-request/{order_id}/taken", headers=_headers(),
            )
        ok = r.status_code == 200
        if not ok:
            print(f"[orders] taken {order_id}: {r.status_code}")
        return ok
    except Exception as exc:  # noqa: BLE001
        print(f"[orders] taken недоступен: {exc}")
        return False


def as_topics(items: list[dict]) -> list[tuple[str, str, str, str]]:
    """Превратить заказы в темы того же вида, что ARTICLE_TOPICS."""
    out: list[tuple[str, str, str, str]] = []
    for it in items:
        slug = str(it.get("slug") or "").strip()
        title = str(it.get("title") or "").strip()
        if not slug or not title:
            continue
        kws = it.get("keywords") or ""
        if isinstance(kws, list):
            kws = ", ".join(str(k) for k in kws)
        out.append((slug, title, str(kws), "📩"))
    return out


async def take_order_for_slug(slug: str, items: list[dict]) -> None:
    for it in items:
        if str(it.get("slug") or "") == slug:
            await mark_taken(int(it.get("id") or 0))
            return


def site_for_topic(topic: str) -> str:
    """Подобрать сателлит по теме статьи (по ключевым словам)."""
    from .module import SATELLITES

    low = (topic or "").lower()
    rules = [
        ("йог", "thaiyoga.ru"), ("кош", "filicia.ru"), ("питом", "filicia.club"),
        ("рун", "goldrunes.com"), ("космос", "alnat.ru"), ("наук", "alnat.ru"),
        ("экологи", "ecoevery.ru"), ("природ", "ecopiros.ru"), ("курс", "gainway.ru"),
        ("pdf", "iks-ai.ru"), ("документ", "mind-ai.ru"), ("распозна", "iks-ai.ru"),
        ("скан", "mind-ai.ru"), ("учеб", "mind-ai.ru"), ("здоров", "volnotok.ru"),
        ("привыч", "glass-doc.ru"), ("челябинск", "krasa74.ru"), ("знакомств", "im-dating.ru"),
        ("фото", "photosmarket.ru"), ("python", "pytexpert.ru"), ("семь", "rodunit.ru"),
        ("работ", "atou.ru"), ("планер", "aident.ru"), ("программ", "command-ai.ru"),
        ("мессенджер", "comanda-ai.ru"), ("сайт", "neurocad.ru"), ("конструктор", "neurocad.ru"),
        ("бизнес", "firmasoft.ru"), ("ии", "status-ai.ru"),
    ]
    for key_word, domain in rules:
        if key_word in low:
            return domain
    return SATELLITES[0][0] if SATELLITES else ""


async def best_article(session, topic: str, keywords: str = "") -> str:
    """Подобрать статью блога под тему заказа (полный URL)."""
    words = [w for w in (topic + " " + (keywords or "")).lower().split() if len(w) > 3][:8]
    rows = (
        await session.execute(
            select(BlogPost.title, BlogPost.keywords, BlogPost.slug)
            .where(BlogPost.status == "published")
            .order_by(BlogPost.id.desc())
        )
    ).all()
    if not rows:
        return ""
    best_slug, best_score = "", -1
    for title, kws, slug in rows:
        text = ((title or "") + " " + (kws or "")).lower()
        score = sum(1 for w in words if w in text)
        if score < 2:
            score = 0
        if score > best_score:
            best_score, best_slug = score, str(slug)
    if best_score <= 0:
        general = (
            await session.execute(
                select(BlogPost.slug)
                .where(
                    BlogPost.status == "published",
                    BlogPost.slug.in_([
                        "deepseek-limity-2026", "alternativa-deepseek",
                        "deepseek-v-rossii", "ai-chat-za-500",
                    ]),
                )
                .order_by(BlogPost.id.desc()).limit(1)
            )
        ).scalars().first()
        if general:
            best_slug = str(general)
    return f"{SITE}/blog/{best_slug}" if best_slug else ""


async def order_article(
    domain: str, title: str, keywords: str = "", min_words: int = 900, session=None,
) -> dict:
    """Заказать статью на сайте-спутнике (с cta на нашу статью)."""
    if not key() or not domain:
        return {}
    body: dict = {
        "order_id": f"aai-{uuid.uuid4().hex[:16]}",
        "domain": domain,
        "title": title[:180],
        "keywords": [k.strip() for k in (keywords or "").split(",") if k.strip()],
        "min_words": min_words,
    }
    if session is not None:
        try:
            url = await best_article(session, title, keywords)
            if url and url.rstrip("/").lower() not in (SITE, SITE.replace("https://", "http://")):
                body["cta"] = {"text": "Разобраться подробнее", "url": url, "placement": "end"}
        except Exception as exc:  # noqa: BLE001
            print(f"[orders] статью для cta не подобрали: {exc}")
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            r = await client.post(f"{BASE}/api/satellite/article", json=body, headers=_headers())
        if r.status_code != 202:
            print(f"[orders] заказ статьи на {domain}: {r.status_code} {r.text[:120]}")
            return {}
        print(f"[orders] статья заказана на {domain}: {title[:60]}")
        return r.json()
    except Exception as exc:  # noqa: BLE001
        print(f"[orders] заказ статьи не ушёл: {exc}")
        return {}
