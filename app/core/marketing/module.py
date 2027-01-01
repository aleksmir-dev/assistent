# app/core/marketing/module.py
#
# ``/api/marketing/*`` — план маркетинга и чек-лист (порт app/marketing.py).
#
#   GET    /api/marketing/plan        — план по фазам + прогресс
#   POST   /api/marketing/tasks       — добавить свою задачу
#   PATCH  /api/marketing/tasks/{id}  — отметка выполнения / лиды / затраты
#   DELETE /api/marketing/tasks/{id}
#   GET    /api/marketing/calendar    — что сделано по дням
#
# План «Первые 10 платящих» создаётся лениво при первом обращении к /plan.

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from neurocad_dev.back.auth.models import User

from aai_core.deps import current_admin, session_dep
from aai_core.models import BlogPost, MarketingPlan, MarketingTask

TITLE = "Маркетинг"
VERSION = "0.1.0"
DESCRIPTION = "План запуска, чек-лист задач, лиды и затраты"
ICON = "megaphone"
UI_PATH = "/marketing"
MENU_SCREEN = True

router = APIRouter(prefix="/api/marketing", tags=["marketing"])

DEFAULT_PLAN = {
    "title": "Первые 10 платящих — запуск с бюджетом 3 000 ₽",
    "goal": "Получить 10 оплативших подписку Pro (5 000 ₽ выручки) за 60 дней на рекламном бюджете не более 3 000 ₽ и собственном контенте.",
    "budget": 3000,
    "template": "first-10-paid",
    "phases": [
        ("День 1–3 · Подготовка", [
            ("seo", 1, 60, "Проверить заголовок и оффер лендинга",
             "Заголовок должен отвечать на боль «DeepSeek ввёл лимиты», а не просто «AI-чат». Проверить: H1, подзаголовок, буллеты, CTA «Попробовать бесплатно»."),
            ("seo", 1, 45, "Настроить Яндекс.Метрику и цели",
             "Установить счётчик, создать цели: регистрация, подтверждение email, активация промокода. Без целей реклама вслепую."),
            ("content", 1, 40, "Проверить скорость загрузки и мобильную вёрстку",
             "PageSpeed Insights: LCP < 2.5 c. Проверить на телефоне экран входа и чат. Мобилка — 70%+ трафика."),
            ("crm", 2, 30, "Включить автоответ на email при регистрации",
             "Письмо-подтверждение + короткий абзац «что делать дальше». Проверить, что письма не падают в спам (SPF/DKIM)."),
        ]),
        ("Неделя 1 · Быстрые победы", [
            ("crm", 1, 120, "Написать лично 50 «тёплым» знакомым",
             "Не спам: коллегам, чатам, где вы уже общаетесь. Личное сообщение с просьбой протестировать и честным оффером. Ожидание: 5–10 регистраций, 1–2 оплаты."),
            ("seo", 1, 90, "Составить семантику по узким фразам",
             "Фразы вида «deepseek без лимита», «chatgpt без лимита в россии», «ai чат 500 рублей», «deepseek альтернатива». Только низкочастотные."),
            ("content", 1, 150, "Написать статьи №1–3 (личный опыт)",
             "Темы: «DeepSeek ввёл лимиты — что делать», «Как я обошёл лимиты DeepSeek», «Один месяц DeepSeek за 500 ₽: честный отчёт»."),
            ("vk", 2, 60, "Подготовить базу ретаргетинга ВК",
             "Сегмент «посетители сайта 30 дней» + «не завершили регистрацию». Бюджет на тест — 500 ₽. Пока не запускать."),
        ]),
        ("Неделя 2–3 · Платный поток", [
            ("seo", 1, 120, "Запустить Яндекс.Директ на 10 узких фраз",
             "Бюджет 1500 ₽ на 10 дней, только «Поиск», фразовое соответствие, минус-слова: бесплатно, скачать, торрент, взлом. Объявления ведут на лендинг с UTM-метками."),
            ("vk", 2, 90, "Запустить ретаргетинг ВК на 500 ₽",
             "Кружок на тех, кто был на сайте. Креатив: «Лимиты DeepSeek? У нас без лимита». Цель — регистрация."),
            ("content", 1, 240, "Написать статьи №4–8",
             "Расширять темы: сравнения, инструкции, кейсы. Каждая — внутренняя ссылка на главную с CTA. Публиковать в блоге на сайте."),
            ("content", 2, 90, "Дублировать статьи в Дзен и Telegram",
             "Один и тот же материал — в свою площадку со ссылкой на сайт. Дзен индексируется Яндексом и даёт бесплатный трафик."),
        ]),
        ("Неделя 4–6 · Конверсия", [
            ("growth", 1, 90, "A/B-тест оффера на лендинге",
             "Вариант A: «DeepSeek без лимитов». Вариант B: «DeepSeek и ChatGPT в одном окне за 500 ₽». Сравнить конверсию в регистрацию за 7 дней."),
            ("crm", 1, 60, "Догнать тех, кто зарегистрировался, но не купил",
             "Писать тем, у кого кончился бесплатный лимит 5 сообщений. Личное письмо с промокодом на 7 дней — не скидкой, а пробным периодом."),
            ("growth", 1, 120, "Настроить страницу «Тарифы» и оплату",
             "Проверить путь: захотели → нажали → оплатили → получили ключ → активировали. Каждый шаг — без звонков и писем в поддержку."),
            ("content", 1, 300, "Написать статьи №9–15",
             "Закрыть вопросы из поиска: «как отключить лимиты DeepSeek», «DeepSeek API в России», «где купить доступ к AI»."),
        ]),
        ("Неделя 7–8 · Масштабирование", [
            ("content", 1, 600, "Написать статьи №16–30",
             "Довести до 30 статей — именно экспертных, с опытом, а не пересказов. Это долгий SEO-актив, который начнёт давать трафик через 2–3 месяца."),
            ("growth", 2, 60, "Свести цифры: CPL, CAC, конверсия",
             "Посчитать, какая статья/кампания принесла платящих. Отключить всё, что дороже 700 ₽ за клиента. Оставить лучшее."),
            ("crm", 2, 60, "Собрать отзывы у первых платящих",
             "Попросить короткий отзыв в обмен на месяц бесплатно. Разместить на лендинге. Социальное доказательство повышает конверсию на 20–30%."),
        ]),
    ],
}


async def ensure_default_plan(session: AsyncSession) -> MarketingPlan:
    plan = (
        await session.execute(select(MarketingPlan).where(MarketingPlan.template == "first-10-paid").limit(1))
    ).scalars().first()
    if plan:
        return plan
    now = datetime.now(UTC)
    plan = MarketingPlan(
        title=DEFAULT_PLAN["title"],
        goal=DEFAULT_PLAN["goal"],
        budget=DEFAULT_PLAN["budget"],
        starts_at=now,
        ends_at=now + timedelta(days=60),
        is_active=True,
        template=DEFAULT_PLAN["template"],
    )
    session.add(plan)
    await session.flush()
    idx = 0
    for phase, tasks in DEFAULT_PLAN["phases"]:
        for channel, priority, minutes, title, desc in tasks:
            session.add(MarketingTask(
                plan_id=plan.id, phase=phase, order=idx, title=title,
                description=desc, channel=channel, priority=priority,
                est_minutes=minutes, result_note="",
            ))
            idx += 1
    await session.commit()
    return plan


def _task_dict(t: MarketingTask) -> dict:
    return {
        "id": t.id,
        "plan_id": t.plan_id,
        "phase": t.phase,
        "order": t.order,
        "title": t.title,
        "description": t.description,
        "channel": t.channel,
        "priority": t.priority,
        "est_minutes": t.est_minutes,
        "source": "manual" if (t.phase or "").startswith("Мои") else "plan",
        "done": bool(t.done),
        "done_at": t.done_at.strftime("%d.%m.%Y %H:%M") if t.done_at else None,
        "result_note": t.result_note or "",
        "metric_leads": t.metric_leads or 0,
        "metric_cost": t.metric_cost or 0,
    }


@router.get("/plan")
async def get_plan(
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    plan = await ensure_default_plan(session)
    tasks = (
        await session.execute(
            select(MarketingTask).where(MarketingTask.plan_id == plan.id).order_by(MarketingTask.order)
        )
    ).scalars().all()
    phases: dict[str, list] = {}
    for t in tasks:
        phases.setdefault(t.phase, []).append(_task_dict(t))
    done = sum(1 for t in tasks if t.done)
    total_min = sum(t.est_minutes for t in tasks if not t.done)
    spent = sum(t.metric_cost for t in tasks if t.done)
    leads = sum(t.metric_leads for t in tasks if t.done)
    published = (
        await session.execute(select(func.count()).select_from(BlogPost).where(BlogPost.status == "published"))
    ).scalar() or 0
    return {
        "plan": {
            "id": plan.id, "title": plan.title, "goal": plan.goal, "budget": plan.budget,
            "starts_at": plan.starts_at.isoformat() if plan.starts_at else None,
            "ends_at": plan.ends_at.isoformat() if plan.ends_at else None,
            "is_active": bool(plan.is_active),
        },
        "phases": [{"name": k, "tasks": v} for k, v in phases.items()],
        "progress": {
            "done": done,
            "total": len(tasks),
            "percent": round(done / len(tasks) * 100) if tasks else 0,
            "remaining_minutes": total_min,
            "remaining_hours": round(total_min / 60, 1),
            "spent": spent,
            "budget_left": plan.budget - spent,
            "leads": leads,
            "cost_per_lead": round(spent / leads) if leads else None,
            "published_posts": published,
        },
    }


@router.post("/tasks")
async def create_task(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    try:
        data = await request.json()
    except Exception:  # noqa: BLE001
        data = {}
    plan = await ensure_default_plan(session)
    max_order = (
        await session.execute(
            select(func.max(MarketingTask.order)).where(MarketingTask.plan_id == plan.id)
        )
    ).scalar() or 0
    t = MarketingTask(
        plan_id=plan.id,
        phase=(data.get("phase") or "Мои задачи").strip()[:80],
        order=int(max_order) + 1,
        title=(data.get("title") or "").strip()[:300],
        description=(data.get("description") or "")[:4000],
        channel=data.get("channel") or "growth",
        priority=int(data.get("priority") or 2),
        est_minutes=int(data.get("est_minutes") or 30),
    )
    if not t.title:
        return JSONResponse({"detail": "Название задачи обязательно"}, status_code=400)
    session.add(t)
    await session.commit()
    await session.refresh(t)
    return {"status": "ok", "task": _task_dict(t)}


@router.patch("/tasks/{task_id}")
async def update_task(
    task_id: int,
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    t = await session.get(MarketingTask, task_id)
    if t is None:
        return JSONResponse({"detail": "Not found"}, status_code=404)
    try:
        data = await request.json()
    except Exception:  # noqa: BLE001
        data = {}
    if "done" in data:
        t.done = bool(data["done"])
        t.done_at = datetime.now(UTC) if t.done else None
    if "result_note" in data:
        t.result_note = str(data["result_note"] or "")[:4000]
    if "metric_leads" in data:
        try:
            t.metric_leads = max(0, int(data["metric_leads"]))
        except (TypeError, ValueError):
            pass
    if "metric_cost" in data:
        try:
            t.metric_cost = max(0, int(data["metric_cost"]))
        except (TypeError, ValueError):
            pass
    if "title" in data and data["title"]:
        t.title = str(data["title"])[:300]
    await session.commit()
    return {"status": "ok", "task": _task_dict(t)}


@router.delete("/tasks/{task_id}")
async def delete_task(
    task_id: int,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    t = await session.get(MarketingTask, task_id)
    if t is None:
        return JSONResponse({"detail": "Not found"}, status_code=404)
    await session.delete(t)
    await session.commit()
    return {"status": "ok"}


@router.get("/calendar")
async def calendar(
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    rows = (
        await session.execute(
            select(func.strftime("%Y-%m-%d", MarketingTask.done_at), func.count())
            .where(MarketingTask.done.is_(True), MarketingTask.done_at.is_not(None))
            .group_by(func.strftime("%Y-%m-%d", MarketingTask.done_at))
            .order_by(func.strftime("%Y-%m-%d", MarketingTask.done_at))
        )
    ).all()
    return [{"date": r[0], "done": r[1]} for r in rows if r[0]]
