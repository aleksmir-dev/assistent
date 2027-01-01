# app/core/support/agent.py
#
# Агент-чат поддержки (порт app/chat_agent.py assistent-ai.ru).
#
# Консультирует по функциям сервиса, опираясь на статьи блога и статус
# пользователя (тариф, окончание Pro, токены, платежи). На посторонние
# темы — вежливый отказ. Поиск по базе знаний — по чанкам aai_kb_chunks.

from __future__ import annotations

import re
from datetime import UTC, datetime

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from neurocad_dev.back.auth.models import User

from aai_core.llm import chat as llm_chat, parse_json
from aai_core.models import (
    ClientProfile as Profile, KnowledgeChunk, Payment, UsageLog,
)

FREE_MESSAGES_PER_DAY = 5
PRO_MONTHLY_TOKENS = 30_000_000

_STOP = {
    "и", "в", "на", "что", "как", "это", "не", "с", "по", "для", "или", "а",
    "если", "то", "же", "бы", "есть", "у", "к", "от", "до", "за", "из", "о",
    "мне", "я", "мы", "вы", "он", "она", "они", "ли", "ну", "да", "нет",
}


def _norm(text: str) -> str:
    t = (text or "").lower().replace("ё", "е")
    t = re.sub(r"[^\w\s]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def _stem(word: str) -> str:
    w = word.strip()
    for suf in ("ами", "ями", "ов", "ев", "ах", "ях", "ий", "ый", "ая", "ое",
                "ые", "ым", "ом", "ем", "ой", "ей", "ия", "ию", "ть", "ся",
                "а", "я", "ы", "и", "о", "е", "у", "ю"):
        if len(w) - len(suf) >= 4 and w.endswith(suf):
            return w[: -len(suf)]
    return w


def _terms(text: str) -> list[str]:
    out = []
    for w in _norm(text).split():
        if len(w) < 3 or w in _STOP:
            continue
        out.append(_stem(w))
    return out


def _chunk_text(body: str, max_len: int = 900) -> list[str]:
    parts = [p.strip() for p in re.split(r"\n{2,}", body or "") if p.strip()]
    chunks: list[str] = []
    buf = ""
    for p in parts:
        if len(buf) + len(p) > max_len and buf:
            chunks.append(buf)
            buf = p
        else:
            buf = (buf + "\n\n" + p) if buf else p
    if buf:
        chunks.append(buf)
    return chunks[:40]


def _html_to_text(html: str) -> str:
    """HTML статьи (nc_blog_pages) → плоский текст для индекса."""
    t = re.sub(r"<(style|script)[\s\S]*?</\1>", " ", html or "", flags=re.IGNORECASE)
    t = re.sub(r"<[^>]+>", " ", t)
    t = t.replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
    t = re.sub(r"&[a-z]+;|&#\d+;", " ", t)
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


async def rebuild_index(session: AsyncSession) -> dict:
    """Пересобрать индекс статей в aai_kb_chunks.

    Источники: ``aai_blog_posts`` (статьи блога) и ``nc_blog_pages`` —
    HTML-страницы карточек блога (статьи и посадочные сайта).
    """
    from aai_core.models import BlogPost

    posts = (await session.execute(select(BlogPost))).scalars().all()
    old = (await session.execute(select(KnowledgeChunk))).scalars().all()
    for row in old:
        await session.delete(row)
    await session.commit()

    total = 0

    def add_chunk(source: str, ref_id: int, ref_slug: str, title: str, body: str) -> None:
        nonlocal total
        pieces = [title] + _chunk_text(body)
        for i, piece in enumerate(pieces):
            terms = " ".join(dict.fromkeys(_terms(piece)))
            session.add(KnowledgeChunk(
                source=source, ref_id=ref_id, ref_slug=ref_slug,
                title=title, chunk_index=i, text=piece, terms=terms[:4000],
            ))
            total += 1

    for post in posts:
        add_chunk("blog", post.id, post.slug or "", post.title or "",
                  f"{post.title or ''}\n{post.description or ''}\n{post.body_md or ''}")

    # HTML-страницы карточек (nc_blog_pages + nc_nav): статьи каталога и
    # посадочные. Адрес: /blog/<slug> или /core/catalog/<id>/page/<nav_id>.
    try:
        rows = (await session.execute(text(
            "SELECT p.nav_id, n.name, p.title, p.html, n.slug, "
            "  (SELECT c.id FROM nc_nav c WHERE c.parent_id = n.parent_id "
            "   AND c.module = 'catalog' AND c.is_delete = 0 LIMIT 1) AS catalog_id "
            "FROM nc_blog_pages p JOIN nc_nav n ON n.id = p.nav_id "
            "WHERE n.is_delete = 0 AND p.id = 'index' AND n.module = 'blog'"
        ))).all()
        for nav_id, name, page_title, html, slug, catalog_id in rows:
            title = (name or page_title or "").strip()
            if not title:
                continue
            ref_slug = slug or (
                f"core/catalog/{catalog_id}/page/{nav_id}" if catalog_id else f"core/blog/{nav_id}"
            )
            add_chunk("page", int(nav_id), str(ref_slug), title, _html_to_text(html or ""))
    except Exception as exc:  # noqa: BLE001 - таблиц блога может не быть
        print(f"[support] nc_blog_pages не проиндексированы: {exc}")

    await session.commit()
    return {"chunks": total, "articles": len(posts)}


async def search(session: AsyncSession, query: str, limit: int = 4) -> list[dict]:
    q_terms = set(_terms(query))
    if not q_terms:
        return []
    rows = (await session.execute(select(KnowledgeChunk))).scalars().all()
    scored: list[tuple[float, KnowledgeChunk]] = []
    for r in rows:
        r_terms = set((r.terms or "").split())
        if not r_terms:
            continue
        hits = q_terms & r_terms
        if not hits:
            continue
        score = len(hits) + 0.15 * len(hits) / max(1, len(r_terms)) * 10
        if r.chunk_index == 0:
            score += 1.5
        scored.append((score, r))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [
        {"title": r.title, "slug": r.ref_slug, "text": r.text, "score": round(s, 2)}
        for s, r in scored[:limit]
    ]


async def user_context(session: AsyncSession, user: User | None) -> dict:
    if user is None:
        return {
            "role": "guest", "label": "гость (не зарегистрирован)", "plan": "нет аккаунта",
            "pro_until": None, "messages_left": None, "payments": [],
        }
    now = datetime.now(UTC)
    prof = (
        await session.execute(select(Profile).where(Profile.user_id == user.id))
    ).scalars().first()
    until = None
    if prof is not None and prof.pro_until is not None:
        until = prof.pro_until if prof.pro_until.tzinfo else prof.pro_until.replace(tzinfo=UTC)
    is_pro = bool(until and until > now)
    used_tokens = 0
    if is_pro:
        from datetime import timedelta

        since = now - timedelta(days=30)
        from sqlalchemy import func

        used_tokens = int(
            (
                await session.execute(
                    select(func.coalesce(func.sum(UsageLog.input_tokens + UsageLog.output_tokens), 0))
                    .where(UsageLog.user_id == user.id, UsageLog.ts >= since)
                )
            ).scalar()
            or 0
        )
    pays = (
        await session.execute(
            select(Payment).where(Payment.user_id == user.id)
            .order_by(Payment.created_at.desc()).limit(3)
        )
    ).scalars().all()
    left = None
    if not is_pro and prof is not None:
        today = now.strftime("%Y-%m-%d")
        used = prof.messages_today if prof.last_message_date == today else 0
        left = max(0, FREE_MESSAGES_PER_DAY - used)
    return {
        "role": "owner" if (user.role or "") == "admin" else "client",
        "label": user.email,
        "plan": "Pro" if is_pro else "Бесплатный",
        "pro_until": until.strftime("%d.%m.%Y") if until else None,
        "messages_left": left,
        "used_tokens": used_tokens,
        "payments": [
            {
                "amount": (p.amount or 0) / 100,
                "status": p.status,
                "date": p.created_at.strftime("%d.%m.%Y") if p.created_at else "",
            }
            for p in pays
        ],
    }


def context_to_text(ctx: dict) -> str:
    lines = [
        f"СОБЕСЕДНИК: {ctx['label']} ({ctx['role']})",
        f"Тариф: {ctx['plan']}",
    ]
    if ctx.get("pro_until"):
        lines.append(f"Pro активен до: {ctx['pro_until']}")
    used = ctx.get("used_tokens")
    if used is not None:
        lines.append(f"Израсходовано токенов в этом месяце: {used:,}")
    if ctx.get("messages_left") is not None:
        lines.append(f"Бесплатных сообщений осталось сегодня: {ctx['messages_left']}")
    if ctx.get("payments"):
        lines.append("Последние платежи: " + "; ".join(
            f"{p['amount']} ₽ ({p['status']}, {p['date']})" for p in ctx["payments"]
        ))
    else:
        lines.append("Платежей не было")
    return "\n".join(lines)


CHAT_AGENT_SYSTEM = """Ты — агент-чат сервиса Ассистент (new.assistent-ai.ru).
Это российский AI-чат на модели DeepSeek без суточных лимитов.

ЖЁСТКОЕ ОГРАНИЧЕНИЕ ТЕМЫ:
Ты консультируешь ТОЛЬКО по продукту new.assistent-ai.ru: тарифы, оплата,
промокоды, регистрация, вход и пароль, лимиты, загрузка файлов, картинки,
голосовой ввод, работа в интерфейсе, счёт и списания.
На ЛЮБЫЕ другие темы (стихи, код, переводы, философия, погода, «поболтаем»,
новости, личные советы) — вежливо откажись ОДНОЙ фразой и предложи задать
вопрос по сервису.

ТВОЯ ЗАДАЧА — помогать пользователю:
1. Отвечай на вопросы о работе сервиса, опираясь на контекст ниже (статьи блога
   и статус собеседника).
2. Используй данные о собеседнике: тариф, дата окончания PRO, остаток токенов
   и бесплатных сообщений, платежи.
3. Будь конкретным и коротким. Если пользователь спрашивает о тарифе — сразу
   говори ЕГО статус, а не общее описание.
4. Только если ответа нет — скажи честно и предложи написать на admin@new.assistent-ai.ru.
5. НЕ выдумывай функции, которых нет в статьях.

Факты о сервисе:
- Бесплатно: 5 сообщений в день.
- Pro: 500 ₽/мес, 30 млн токенов в месяц без суточных лимитов.
- Все дополнительные функции входят в этот лимит.
- Когда 30 млн токенов израсходованы, PRO прекращает действие — бесплатный тариф.
- Pro активируется КОДОМ (ключом активации) в интерфейсе сервиса.
- Возврат: 7 дней с даты оплаты, если услуга не использована, заявление
  на admin@new.assistent-ai.ru, деньги возвращаются до 10 рабочих дней.
"""

_PRODUCT_WORDS = {
    "тариф", "тарифах", "тарифы", "pro", "про", "подписк", "оплат", "платеж",
    "промокод", "ключ", "актив", "регистрац", "войти", "вход", "парол",
    "восстанов", "лимит", "сообщен", "бесплат", "файл", "картинк", "изображен",
    "голос", "микрофон", "аккаунт", "профил", "админ", "личн", "счет", "счёт",
    "баланс", "возврат", "чек", "поддержк", "услуг", "сервис", "сайт",
}


def is_product_question(text: str) -> bool:
    low = _norm(text)
    if any(w in low for w in _PRODUCT_WORDS):
        return True
    return False


async def _maybe_product(session: AsyncSession, question: str, settings=None) -> bool:
    check_system = (
        "Ты — фильтр вопросов в поддержку сервиса Ассистент "
        "(российский AI-чат, new.assistent-ai.ru). Ответь СТРОГО JSON: "
        '{"ours": true} — если вопрос может быть про НАШ сервис '
        "(вход, аккаунт, оплата, тарифы, функции, ошибки, лимиты); "
        '{"ours": false} — если это посторонний вопрос.'
    )
    try:
        res = await llm_chat(
            session, check_system, question[:1000], settings=settings,
            json_mode=True, temperature=0, max_tokens=60, usage_kind="support",
        )
        data = parse_json(res.text or "")
        if isinstance(data, dict) and "ours" in data:
            return bool(data["ours"])
    except Exception as exc:  # noqa: BLE001
        print(f"[support] проверка темы не удалась: {exc}")
        return True
    return True


async def answer(session: AsyncSession, user: User | None, question: str, *, settings=None) -> dict:
    """Ответить пользователю, опираясь на статьи и его статус."""
    if not question.strip():
        return {"text": "", "sources": []}
    if not is_product_question(question) and not await _maybe_product(session, question, settings):
        return {
            "text": (
                "Я консультирую только по сервису Ассистент — тарифы, оплата, "
                "промокоды, лимиты, загрузка файлов и работа в интерфейсе. "
                "Спросите что-нибудь по этому."
            ),
            "sources": [],
            "off_topic": True,
        }
    ctx = await user_context(session, user)
    found = await search(session, question)
    kb = ""
    if found:
        kb = "\n\n".join(
            f"### Статья «{f['title']}» (/{f['slug']})\n{f['text'][:1200]}"
            for f in found
        )
    prompt = (
        f"СТАТУС СОБЕСЕДНИКА:\n{context_to_text(ctx)}\n\n"
        f"СТАТЬИ САЙТА (наиболее релевантные):\n{kb or 'подходящих статей не найдено'}\n\n"
        f"ВОПРОС ПОЛЬЗОВАТЕЛЯ:\n{question[:2000]}\n\n"
        "Ответь коротко и по делу, как человек поддержки."
    )
    res = await llm_chat(
        session, CHAT_AGENT_SYSTEM, prompt, settings=settings,
        temperature=0.4, max_tokens=900, usage_kind="support",
    )
    return {
        "text": (res.text or "").strip(),
        "sources": [{"title": f["title"], "slug": f["slug"]} for f in found],
        "context": ctx,
        "tokens": {"in": res.prompt_tokens, "out": res.completion_tokens},
    }
