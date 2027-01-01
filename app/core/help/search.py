# app/core/help/search.py
#
# Полнотекстовый индекс статей блога (порт app/help_search.py assistent-ai.ru).
#
# FTS5-таблица ``aai_blog_fts``: быстрый поиск по заголовку/описанию/ключевым
# словам/тексту с ранжированием bm25. Индекс пересобирается по требованию
# (ensure_index) и обновляется при публикации статьи.

from __future__ import annotations

import re

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

MAX_ARTICLES = 2
MAX_EXCERPT = 1200

_STOP = {
    "как", "что", "это", "мне", "мой", "мои", "моя", "есть", "был", "была",
    "для", "про", "при", "или", "если", "ещё", "еще", "так", "вот", "где",
    "чем", "когда", "почему", "нужно", "можно", "надо", "вас", "ваш", "тебе",
    "без", "над", "под", "тоже", "очень", "сейчас", "пожалуйста", "расскажи",
    "подробнее", "скажи", "можешь", "хочу", "знаю", "делать",
}

SITE = "https://new.assistent-ai.ru"


def _terms(query: str) -> list[str]:
    words = re.findall(r"[0-9A-Za-zА-Яа-яЁё]{3,}", (query or "").lower())
    return [w for w in words if w not in _STOP][:8]


def _fts_query(terms: list[str]) -> str:
    safe = []
    for t in terms:
        clean = re.sub(r"[^0-9A-Za-zА-Яа-яЁё]", "", t)
        if len(clean) >= 3:
            safe.append(f'"{clean}"*')
    return " OR ".join(safe)


async def ensure_index(session: AsyncSession) -> None:
    """Создать FTS-индекс и наполнить его, если пуст или отстал."""
    await session.execute(text(
        "create virtual table if not exists aai_blog_fts using fts5("
        " slug unindexed, title, description, keywords, body_md, "
        " tokenize='unicode61 remove_diacritics 2' )"
    ))
    await session.commit()
    published = (await session.execute(text(
        "select count(*) from aai_blog_posts where status = 'published'"
    ))).scalar() or 0
    indexed = (await session.execute(text("select count(*) from aai_blog_fts"))).scalar() or 0
    if indexed < published:
        await reindex(session)


async def reindex(session: AsyncSession) -> int:
    """Полностью пересобрать индекс по опубликованным статьям."""
    await session.execute(text("delete from aai_blog_fts"))
    rows = (await session.execute(text(
        "select slug, title, description, keywords, body_md "
        "from aai_blog_posts where status = 'published'"
    ))).all()
    for row in rows:
        await session.execute(
            text(
                "insert into aai_blog_fts (slug, title, description, keywords, body_md) "
                "values (:slug, :title, :description, :keywords, :body)"
            ),
            {
                "slug": row[0], "title": row[1] or "", "description": row[2] or "",
                "keywords": row[3] or "", "body": row[4] or "",
            },
        )
    await session.commit()
    return len(rows)


async def index_article(session: AsyncSession, slug: str) -> None:
    """Добавить или обновить одну статью в индексе (после публикации)."""
    row = (await session.execute(
        text(
            "select slug, title, description, keywords, body_md, status "
            "from aai_blog_posts where slug = :s"
        ),
        {"s": slug},
    )).first()
    if not row:
        return
    await session.execute(text("delete from aai_blog_fts where slug = :s"), {"s": slug})
    if row[5] == "published":
        await session.execute(
            text(
                "insert into aai_blog_fts (slug, title, description, keywords, body_md) "
                "values (:slug, :title, :description, :keywords, :body)"
            ),
            {
                "slug": row[0], "title": row[1] or "", "description": row[2] or "",
                "keywords": row[3] or "", "body": row[4] or "",
            },
        )
    await session.commit()


def _excerpt(body: str, terms: list[str], limit: int = MAX_EXCERPT) -> str:
    clean = re.sub(r"[#*`>\[\]()]|https?://\S+", " ", body or "")
    clean = re.sub(r"\s+", " ", clean).strip()
    low = clean.lower()
    pos = -1
    for t in terms:
        pos = low.find(t)
        if pos >= 0:
            break
    if pos < 0:
        return clean[:limit]
    start = max(0, pos - 250)
    return ("…" if start else "") + clean[start:start + limit].strip()


async def search_articles(session: AsyncSession, query: str) -> list[dict]:
    """Статьи, подходящие под вопрос — из индекса, с ранжированием bm25."""
    terms = _terms(query)
    if not terms:
        return []
    match = _fts_query(terms)
    if not match:
        return []
    try:
        rows = (await session.execute(
            text(
                "select slug, title, body_md, bm25(aai_blog_fts, 0.0, 6.0, 2.0, 4.0, 1.0) as rank "
                "from aai_blog_fts where aai_blog_fts match :q "
                "order by rank limit :lim"
            ),
            {"q": match, "lim": MAX_ARTICLES},
        )).all()
    except Exception as exc:  # noqa: BLE001 - индекс не должен ломать чат
        print(f"[help] поиск в индексе: {exc}")
        return []
    # bm25 в SQLite — отрицательный (меньше = релевантнее); на малом корпусе
    # значение может быть близко к нулю, поэтому берём всё, что реально совпало.
    out: list[dict] = []
    for slug, title, body, rank in rows:
        out.append({
            "title": title,
            "url": f"{SITE}/blog/{slug}",
            "excerpt": _excerpt(body, terms),
        })
    return out


def articles_note(articles: list[dict]) -> str:
    if not articles:
        return ""
    parts = [
        "\n\nМатериалы нашего сайта new.assistent-ai.ru по этому вопросу. "
        "Опирайся на них, а не на догадки; если в статье сказано иначе — "
        "верь статье и можешь дать ссылку:"
    ]
    for a in articles:
        parts.append(f"\n\n— «{a['title']}» ({a['url']})\n{a['excerpt']}")
    return "".join(parts)
