# app/core/agents/core.py
#
# Ядро агентной системы (порт app/agents.py assistent-ai.ru).
#
# Агенты:
#   • ДИРЕКТОР (раз в сутки) — смотрит статистику, находит узкое место,
#     ставит задачи, пишет план на день;
#   • КОНСТРУКТОР — берёт задачу директора и выполняет её (см. runner.py);
#   • ПЛАНИРОВЩИК — раз в час проверяет, не встал ли процесс, будит директора;
#   • АГЕНТ-ЧАТ — консультирует пользователей (support/agent.py).
#
# Защита: дневной лимит трат, стоп-кран (файл-флаг + печать), лимит «пустых»
# кругов директора (после MAX_IDLE_TICKS — вопрос владельцу).
#
# Отличия от старого кода: даты — UTC-aware (datetime.now(UTC)), LLM — через
# aai_core.llm (общий клиент DeepSeek), модели — aai_core.models.

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import func, select

from aai_core.models import (
    AgentMessage, AgentState, AutoTask, Chat as ChatSession, DailyPlan,
    KnowledgeChunk, OwnerRequest, Payment, UsageLog, Visit,
)

GOAL_RUB_PER_MONTH = int(os.getenv("AGENTS_GOAL_RUB", "100000"))
DAILY_LIMIT_RUB = float(os.getenv("AGENTS_DAILY_LIMIT_RUB", "300"))
ENABLED = os.getenv("AGENTS_ENABLED", "1") == "1"
MAX_IDLE_TICKS = 3

_stopped = False  # кэш в памяти; источник правды — файл флага


def _flag_path() -> Path:
    root = Path(__file__).resolve().parents[3]
    return root / "log" / "agents.stopped"


def _seal_path() -> Path:
    root = Path(__file__).resolve().parents[3]
    return root / "log" / "agents.stopped.sealed"


def is_sealed() -> bool:
    """Запечатанная остановка: снять может только владелец вручную."""
    return _seal_path().exists()


def seal_reason() -> str:
    try:
        for line in _seal_path().read_text(encoding="utf-8").splitlines():
            if line.startswith("REASON="):
                return line.split("=", 1)[1].strip()
    except Exception:  # noqa: BLE001
        pass
    return ""


def is_stopped() -> bool:
    """Стоп-кран (файл-флаг, чтобы пережить перезапуск)."""
    if is_sealed():
        return True
    if _flag_path().exists():
        return True
    return _stopped or not ENABLED


def stop_all() -> None:
    global _stopped
    _stopped = True
    try:
        p = _flag_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(datetime.now(UTC).isoformat(), encoding="utf-8")
    except Exception as e:  # noqa: BLE001
        print(f"[agents] не удалось записать флаг стопа: {e}")


def resume_all() -> bool:
    """Снять обычный стоп. Если стоит печать — отказ (False)."""
    if is_sealed():
        return False
    global _stopped
    _stopped = False
    try:
        _flag_path().unlink(missing_ok=True)
    except Exception:  # noqa: BLE001
        pass
    return True


def _today() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d")


def _naive(value: datetime | None) -> datetime | None:
    """Даты из БД могут быть наивными — приводим к naive UTC для сравнений."""
    if value is None:
        return None
    if value.tzinfo is not None:
        return value.astimezone(UTC).replace(tzinfo=None)
    return value


# ---------------------------------------------------------------------------
# Состояние агентов и лимиты
# ---------------------------------------------------------------------------


async def get_state(db, name: str) -> AgentState:
    row = (await db.execute(select(AgentState).where(AgentState.name == name))).scalars().first()
    if not row:
        row = AgentState(name=name, spend_day=_today())
        db.add(row)
        await db.commit()
    if row.spend_day != _today():
        row.spend_day = _today()
        row.spent_today = 0
        await db.commit()
    return row


async def add_spend(db, name: str, micro_rubles: int) -> None:
    """Учитывает трату агента (micro_rubles — единицы 0.0001 ₽, как UsageLog)."""
    st = await get_state(db, name)
    st.spent_today = (st.spent_today or 0) + micro_rubles
    st.spent_total = (st.spent_total or 0) + micro_rubles
    st.updated_at = datetime.now(UTC)
    await db.commit()


async def budget_left(db, name: str) -> float:
    st = await get_state(db, name)
    spent_rub = (st.spent_today or 0) / 10000
    return max(0.0, DAILY_LIMIT_RUB - spent_rub)


# ---------------------------------------------------------------------------
# Лента сообщений и запросы к владельцу
# ---------------------------------------------------------------------------


async def say(db, agent: str, kind: str, text: str, task_id: int | None = None) -> None:
    db.add(AgentMessage(agent=agent, kind=kind, text=text[:4000], task_id=task_id))
    await db.commit()


async def ask_owner(db, from_agent: str, kind: str, title: str, body: str) -> OwnerRequest:
    req = OwnerRequest(from_agent=from_agent, kind=kind, title=title[:250], body=body[:4000])
    db.add(req)
    await db.commit()
    await say(db, from_agent, "question", f"Вопрос владельцу: {title}")
    return req


# ---------------------------------------------------------------------------
# Сбор статистики для директора
# ---------------------------------------------------------------------------


async def collect_stats(db, days: int = 30) -> dict:
    """Реальная картина проекта: деньги, клиенты, трафик, контент."""
    since = datetime.now(UTC).replace(tzinfo=None) - timedelta(days=days)
    since_ts = int(since.replace(tzinfo=UTC).timestamp())

    # User — таблица библиотеки neurocad-dev
    from neurocad_dev.back.auth.models import User

    users_total = (await db.execute(select(func.count(User.id)))).scalar() or 0
    new_users = (
        await db.execute(select(func.count(User.id)).where(User.created_at >= since))
    ).scalar() or 0

    paid = (
        await db.execute(
            select(func.coalesce(func.sum(Payment.amount), 0)).where(
                Payment.status == "paid", Payment.paid_at >= since
            )
        )
    ).scalar() or 0

    visits = (await db.execute(select(func.count(Visit.id)).where(Visit.ts >= since_ts))).scalar() or 0
    uniq = (
        await db.execute(
            select(func.count(func.distinct(Visit.session_id))).where(Visit.ts >= since_ts)
        )
    ).scalar() or 0

    chats = (
        await db.execute(
            select(func.count(ChatSession.id)).where(ChatSession.is_deleted == False)  # noqa: E712
        )
    ).scalar() or 0

    token_cost_raw = (
        await db.execute(
            select(func.coalesce(func.sum(UsageLog.cost_kopecks), 0)).where(UsageLog.ts >= since)
        )
    ).scalar() or 0

    open_tasks = (
        await db.execute(
            select(func.count(AutoTask.id)).where(
                AutoTask.status.in_(["backlog", "queued", "running", "review"])
            )
        )
    ).scalar() or 0

    kb = (await db.execute(select(func.count(KnowledgeChunk.id)))).scalar() or 0

    revenue_rub = round(paid / 100, 2)
    return {
        "period_days": days,
        "users_total": users_total,
        "users_new": new_users,
        "revenue_rub": revenue_rub,
        "visits": visits,
        "visitors_unique": uniq,
        "chats": chats,
        "token_cost_rub": round(token_cost_raw / 10000, 2),
        "open_tasks": open_tasks,
        "kb_chunks": kb,
        "goal_rub": GOAL_RUB_PER_MONTH,
        "progress_pct": round(revenue_rub / GOAL_RUB_PER_MONTH * 100, 1) if GOAL_RUB_PER_MONTH else 0,
    }


def stats_to_text(stats: dict) -> str:
    """Короткая сводка для промпта директора."""
    return (
        f"Цель: {stats['goal_rub']} ₽/мес.\n"
        f"Период: последние {stats['period_days']} дней.\n"
        f"Выручка за период: {stats['revenue_rub']} ₽ "
        f"(прогресс к цели {stats['progress_pct']}%).\n"
        f"Пользователей всего: {stats['users_total']}, новых: {stats['users_new']}.\n"
        f"Просмотров: {stats['visits']}, уникальных посетителей: {stats['visitors_unique']}.\n"
        f"Чатов создано: {stats['chats']}.\n"
        f"Расход на токены: {stats['token_cost_rub']} ₽.\n"
        f"Открытых задач у конструктора: {stats['open_tasks']}.\n"
        f"Фрагментов базы знаний (статьи): {stats['kb_chunks']}."
    )


# ---------------------------------------------------------------------------
# ДИРЕКТОР
# ---------------------------------------------------------------------------

DIRECTOR_SYSTEM = """Ты — директор продукта Ассистент (new.assistent-ai.ru).
Это российский AI-чат на модели DeepSeek: оплата по факту токенов со счёта
(баланс пополняется картой), без суточной подписки.

ТВОЯ ЦЕЛЬ: вывести проект на прибыль 100 000 ₽/месяц.

Правила мышления:
1. Ты ищешь САМЫЙ КОРОТКИЙ путь к деньгам, а не самый интересный.
2. Сначала найди узкое место воронки: трафик → регистрация → активация
   (первое сообщение) → пополнение счёта. Работай с тем, что даёт максимум денег.
3. Ставь задачи, которые конструктор может выполнить САМ за один прогон:
   изменить страницу, добавить функцию, написать статью, поправить текст,
   улучшить конверсию. Не ставь задачи «сделать рекламу» — реклама стоит
   денег и требует решений владельца.
4. Задач на день — не больше 3. Каждая должна давать измеримый результат.
5. Если для задачи нужны ключи/доступы/решение — создай запрос владельцу,
   а не пытайся обойти.

Отвечай СТРОГО в формате JSON:
{
  "diagnosis": "3-5 предложений: где сейчас узкое место и почему",
  "tasks": [
    {
      "title": "короткое название задачи",
      "description": "подробное ТЗ для исполнителя: что сделать, где, какой результат ожидается",
      "category": "ui|seo|backend|growth|bug|content",
      "priority": 1,
      "impact": "как это приблизит к деньгам"
    }
  ],
  "owner_request": "если нужны ключи/согласование — текст запроса, иначе пустая строка"
}"""


def _cost_micro(prompt_tokens: int, completion_tokens: int) -> int:
    """Стоимость в единицах 0.0001 ₽ (как UsageLog.cost_kopecks) по прайсу DeepSeek."""
    try:
        from aai_core.pricing import cost_units

        return cost_units(
            {"input_tokens": prompt_tokens, "output_tokens": completion_tokens},
            _AGENT_PRICING,
        )
    except Exception:  # noqa: BLE001
        return 0


#: прайс DeepSeek для расчёта трат агентов (будет в assistent-billing)
_AGENT_PRICING = {
    "currency": "RUB",
    "lines": {
        "input": {"usd_per_1m": 0.28},
        "output": {"usd_per_1m": 0.42},
    },
    "usd_to_rub": 95.0,
    "markup": 2.0,
}


async def director_think(db, force: bool = False, settings=None) -> dict:
    """Один цикл мышления директора: собрать данные → план → задачи."""
    if is_stopped():
        return {"status": "stopped"}

    st = await get_state(db, "director")
    last = _naive(st.last_thought_at) if hasattr(st, "last_thought_at") else None
    if not force and st.last_thought_at and last and (datetime.now(UTC).replace(tzinfo=None) - last) < timedelta(hours=20):
        return {"status": "skipped", "reason": "уже думал сегодня"}

    left = await budget_left(db, "director")
    if left <= 1.0:
        await say(db, "system", "note", f"Директор остановлен: дневной лимит трат исчерпан ({DAILY_LIMIT_RUB} ₽)")
        return {"status": "budget_exhausted"}

    st.status = "thinking"
    await db.commit()

    stats = await collect_stats(db)
    text = stats_to_text(stats)

    recent_msgs = (
        await db.execute(select(AgentMessage).order_by(AgentMessage.ts.desc()).limit(12))
    ).scalars().all()
    history = "\n".join(f"[{m.agent}] {m.text[:300]}" for m in reversed(recent_msgs))

    answers = (
        await db.execute(
            select(OwnerRequest)
            .where(OwnerRequest.status == "answered")
            .order_by(OwnerRequest.answered_at.desc())
            .limit(5)
        )
    ).scalars().all()
    owner_answers = (
        "\n".join(f"Вопрос: {a.title}\nОтвет владельца: {a.answer[:400]}" for a in answers) or "нет"
    )

    from aai_core.llm import chat as llm_chat, parse_json

    user_prompt = (
        f"СОСТОЯНИЕ ПРОЕКТА СЕГОДНЯ:\n{text}\n\n"
        f"ПОСЛЕДНИЕ СОБЫТИЯ И РЕШЕНИЯ:\n{history or 'нет'}\n\n"
        f"ОТВЕТЫ ВЛАДЕЛЬЦА НА ТВОИ ВОПРОСЫ:\n{owner_answers}\n\n"
        f"Составь план на сегодня."
    )

    try:
        res = await llm_chat(
            db, DIRECTOR_SYSTEM, user_prompt, settings=settings,
            json_mode=True, temperature=0.5, max_tokens=3000, usage_kind="agents-director",
        )
    except Exception as e:  # noqa: BLE001
        st.status = "blocked"
        st.idle_ticks = (st.idle_ticks or 0) + 1
        st.last_action = f"Ошибка модели: {e}"
        await db.commit()
        await say(db, "director", "note", f"Не смог подумать: {e}")
        return {"status": "llm_error", "error": str(e)}

    cost = _cost_micro(res.prompt_tokens, res.completion_tokens)
    await add_spend(db, "director", cost)

    try:
        data = parse_json(res.text or "")
    except Exception as e:  # noqa: BLE001
        st.status = "blocked"
        st.idle_ticks = (st.idle_ticks or 0) + 1
        await db.commit()
        await say(db, "director", "note", f"Не смог разобрать свой ответ: {e}")
        return {"status": "parse_error", "raw": (res.text or "")[:500]}

    if not isinstance(data, dict):
        data = {}
    diagnosis = str(data.get("diagnosis") or "").strip()
    tasks = data.get("tasks") or []
    owner_req = str(data.get("owner_request") or "").strip()

    day = _today()
    plan = (await db.execute(select(DailyPlan).where(DailyPlan.day == day))).scalars().first()
    if not plan:
        plan = DailyPlan(day=day)
        db.add(plan)
    plan.diagnosis = diagnosis
    plan.goal_md = json.dumps(tasks, ensure_ascii=False, indent=2)
    plan.tasks_total = len(tasks)
    plan.status = "active"
    await db.commit()

    created: list[AutoTask] = []
    for t in tasks[:3]:
        if not isinstance(t, dict):
            continue
        title = str(t.get("title") or "").strip()
        if not title:
            continue
        desc = str(t.get("description") or "").strip()
        impact = str(t.get("impact") or "").strip()
        if impact:
            desc += f"\n\nОжидаемый эффект: {impact}"
        task = AutoTask(
            title=title[:250],
            description=desc,
            category=str(t.get("category") or "growth")[:20],
            status="backlog",
            priority=int(t.get("priority") or 2),
            source="director",
        )
        db.add(task)
        created.append(task)
    await db.commit()

    st.status = "idle"
    st.last_thought_at = datetime.now(UTC)
    st.last_action = f"План на {day}: задач {len(created)}"
    st.idle_ticks = 0 if created else (st.idle_ticks or 0) + 1
    await db.commit()

    await say(db, "director", "decision", f"Диагноз: {diagnosis}\n\nПоставил задач: {len(created)}")

    if owner_req:
        await ask_owner(
            db, "director", "key" if "ключ" in owner_req.lower() else "approve",
            "Директору нужна помощь", owner_req,
        )

    if not created:
        await _handle_idle(db, st)

    return {
        "status": "ok",
        "diagnosis": diagnosis,
        "tasks_created": len(created),
        "cost_rub": round(cost / 10000, 4),
    }


async def _handle_idle(db, st: AgentState) -> None:
    """Агент несколько кругов ничего не сделал — зовём владельца."""
    if (st.idle_ticks or 0) >= MAX_IDLE_TICKS:
        st.status = "blocked"
        await db.commit()
        await ask_owner(
            db, "director", "info", "Директор не может двигаться дальше",
            f"Последние {st.idle_ticks} попыток подряд не дали задач. "
            f"Последнее действие: {st.last_action or '—'}. "
            "Нужно ваше решение: сменить направление или дать доступы.",
        )


# ---------------------------------------------------------------------------
# ПЛАНИРОВЩИК
# ---------------------------------------------------------------------------


async def scheduler_tick(db, settings=None) -> dict:
    """Проверка раз в час: процесс не встал? Если встал — пнуть директора."""
    if is_stopped():
        return {"status": "stopped"}

    st = await get_state(db, "director")
    now = datetime.now(UTC).replace(tzinfo=None)

    active = (
        await db.execute(
            select(func.count(AutoTask.id)).where(
                AutoTask.status.in_(["backlog", "queued", "running"])
            )
        )
    ).scalar() or 0

    last = _naive(st.last_thought_at) if st.last_thought_at else None
    hours_since = (now - last).total_seconds() / 3600 if last else None

    needs_think = active == 0 or hours_since is None or hours_since >= 24

    if needs_think:
        await say(
            db, "system", "note",
            f"Планировщик: активных задач {active}, "
            f"часов с последнего плана {round(hours_since or 0)}. Будят директора.",
        )
        result = await director_think(db, force=True, settings=settings)
        return {"status": "woke_director", "result": result}

    return {"status": "ok", "active_tasks": active}


async def daily_review(db) -> dict:
    """Вечерний разбор: директор смотрит, что получилось, и делает вывод."""
    if is_stopped():
        return {"status": "stopped"}
    day = _today()
    plan = (await db.execute(select(DailyPlan).where(DailyPlan.day == day))).scalars().first()
    if not plan:
        return {"status": "no_plan"}

    done = (
        await db.execute(
            select(func.count(AutoTask.id)).where(
                AutoTask.status == "done", AutoTask.finished_at >= plan.created_at
            )
        )
    ).scalar() or 0
    failed = (
        await db.execute(
            select(func.count(AutoTask.id)).where(
                AutoTask.status == "failed", AutoTask.finished_at >= plan.created_at
            )
        )
    ).scalar() or 0

    plan.tasks_done = done
    plan.status = "reviewed"
    plan.reviewed_at = datetime.now(UTC)
    plan.result_md = f"Выполнено: {done} из {plan.tasks_total}. Провалено: {failed}."
    await db.commit()

    await say(
        db, "director", "report",
        f"Разбор дня {plan.day}: выполнено {done} из {plan.tasks_total}, провалено {failed}.",
    )
    return {"status": "ok", "done": done, "failed": failed}
