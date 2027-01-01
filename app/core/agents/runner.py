# app/core/agents/runner.py
#
# Цикл жизни агентов (порт app/agents_runner.py assistent-ai.ru):
# конструктор выполняет задачи директора, планировщик раз в час будит
# директора, вечером — разбор дня.
#
# Исполнитель задач (конструктор):
#   • если доступен внешний модуль-исполнитель кода (CLI и папка черновика) —
#     задача выполняется в черновике через его задания;
#   • иначе — модель составляет пошаговый разбор задачи (summary) и задача
#     уходит на подтверждение владельцу (review).
#
# Все шаги пишутся и в лог задачи (AutoTask.log), и в ленту агентов
# (AgentMessage, agent='builder').

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime, timedelta

from sqlalchemy import case, func, select

from aai_core.models import AgentMessage, AgentState, AutoTask, DailyPlan
from .core import (
    add_spend, budget_left, daily_review, director_think, get_state, is_stopped,
    say, scheduler_tick,
)

#: как часто конструктор проверяет, есть ли работа
BUILDER_INTERVAL_S = 10 * 60
#: как часто планировщик проверяет, не встал ли процесс
SCHEDULER_INTERVAL_S = 60 * 60
#: сколько ждём выполнение задачи, прежде чем считать её зависшей
TASK_TIMEOUT_S = 25 * 60

_running_task: int | None = None


def _now() -> datetime:
    return datetime.now(UTC)


def _naive(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.astimezone(UTC).replace(tzinfo=None) if value.tzinfo else value


async def _emit(manager, agent: str, kind: str, text: str, task_id: int | None = None) -> None:
    """Записать сообщение в ленту агентов (короткая своя сессия)."""
    try:
        async with manager.database.session() as session:
            await say(session, agent, kind, text, task_id=task_id)
    except Exception as exc:  # noqa: BLE001
        print(f"[agents] не записать в ленту: {exc}")


async def _coder_available(manager) -> bool:
    """Доступен ли исполнитель через модуль «Генератор кода» (Deep Code CLI)."""
    try:
        from app.core.coder import deepcode, workspace

        return deepcode.CLI.is_file() and workspace.DRAFT_DIR.is_dir()
    except Exception:  # noqa: BLE001
        return False


async def _run_via_coder(manager, task_id: int, prompt: str) -> tuple[str, str]:
    """Выполнить задачу в черновике через задание «Генератора кода».

    Возвращает (статус, summary): 'done' — если задание завершилось успешно.
    """
    from app.core.coder import keypool, runner, storage

    board = storage.JobBoard(manager)
    pool = keypool.KeyPool(manager)
    job_id = await board.create(
        "deep_code", user_id=None, title=prompt[:200], payload={"task": prompt, "source": "agents"},
    )
    await runner.start_job(board, pool, job_id, prompt)

    deadline = asyncio.get_running_loop().time() + TASK_TIMEOUT_S
    last_status = "running"
    while asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(5)
        data = await board.get(job_id)
        if not data:
            continue
        last_status = str(data.get("status") or "")
        if last_status in ("done", "failed", "cancelled", "error"):
            steps = data.get("log") or []
            tail = ""
            try:
                tail = "\n".join(str(s.get("text") or s.get("summary") or "") for s in steps[-5:])
            except Exception:  # noqa: BLE001
                tail = str(steps)[-1000:]
            summary = f"Deep Code job {job_id}: {last_status}"
            if tail.strip():
                summary += "\n" + tail.strip()[:1500]
            return ("done" if last_status == "done" else "failed"), summary
    return "failed", f"Deep Code job {job_id}: превышено время ({TASK_TIMEOUT_S // 60} мин)"


async def _run_via_llm(manager, title: str, description: str) -> tuple[str, str]:
    """Без исполнителя кода: модель делает пошаговый разбор задачи."""
    from aai_core.llm import chat as llm_chat

    system = (
        "Ты — конструктор проекта Ассистент. Тебе дали задачу. "
        "Составь короткий план выполнения: 3–6 шагов, какие файлы/экраны/экшены "
        "затронуть, критерий готовности. Без воды."
    )
    user = f"Задача: {title}\n\nОписание:\n{description[:4000]}"
    try:
        async with manager.database.session() as session:
            res = await llm_chat(session, system, user, settings=getattr(manager, "settings", None),
                                 temperature=0.3, max_tokens=1200, usage_kind="agents-builder")
            # трату конструктора тоже учитываем
            st = await get_state(session, "builder")
            units = int(round((res.prompt_tokens * 0.28 / 1_000_000 + res.completion_tokens * 0.42 / 1_000_000) * 95 * 10000 * 2))
            st.spent_today = (st.spent_today or 0) + units
            st.spent_total = (st.spent_total or 0) + units
            await session.commit()
        return "review", (res.text or "").strip()[:3000]
    except Exception as exc:  # noqa: BLE001
        return "failed", f"Ошибка модели: {exc}"


async def execute_task(manager, task_id: int) -> None:
    """Полный цикл исполнения одной задачи конструктором."""
    async with manager.database.session() as session:
        task = await session.get(AutoTask, task_id)
        if task is None:
            return
        task.status = "running"
        task.started_at = _now()
        await session.commit()
        title = task.title
        description = task.description
        log = task.log or ""

    def _log(msg: str) -> str:
        return f"\n[{_now().strftime('%H:%M:%S')}] {msg}"

    log += _log(f"Взял задачу #{task_id}: {title}")
    prompt = f"{title}\n\n{description}".strip()

    try:
        if await _coder_available(manager):
            log += _log("Исполнитель: черновик (Deep Code CLI)")
            status, summary = await _run_via_coder(manager, task_id, prompt)
        else:
            log += _log("Исполнитель кода недоступен — делаю разбор задачи моделью")
            status, summary = await _run_via_llm(manager, title, description)
    except Exception as exc:  # noqa: BLE001
        status, summary = "failed", f"Ошибка выполнения: {exc}"

    async with manager.database.session() as session:
        task = await session.get(AutoTask, task_id)
        if task is not None:
            if status in ("done", "review"):
                task.status = "review" if status == "done" else "review"
            else:
                task.status = "failed"
                task.finished_at = _now()
            task.summary = summary[:4000]
            task.log = (log + _log(f"Итог: {task.status}"))[-20000:]
            await session.commit()

    await _emit(manager, "builder", "report",
                f"Задача #{task_id} «{title}»: {status}. {summary[:300]}", task_id=task_id)


async def builder_step(manager) -> dict:
    """Взять одну задачу директора и выполнить её."""
    global _running_task
    if is_stopped():
        return {"status": "stopped"}

    async with manager.database.session() as session:
        st = await get_state(session, "builder")
        if st.status == "working" or _running_task is not None:
            return {"status": "busy"}

        left = await budget_left(session, "builder")
        if left <= 1.0:
            await say(session, "system", "note", "Конструктор остановлен: дневной лимит трат исчерпан")
            return {"status": "budget_exhausted"}

        busy = (
            await session.execute(
                select(func.count(AutoTask.id)).where(AutoTask.status.in_(["running", "queued"]))
            )
        ).scalar() or 0
        if busy:
            return {"status": "busy", "reason": "другая задача ещё выполняется"}

        source_order = case(
            (AutoTask.source == "director", 0),
            (AutoTask.source == "owner", 1),
            else_=2,
        )
        task = (
            await session.execute(
                select(AutoTask)
                .where(AutoTask.status == "backlog")
                .order_by(source_order, AutoTask.priority.asc(), AutoTask.id.asc())
                .limit(1)
            )
        ).scalars().first()
        if not task:
            return {"status": "no_tasks"}

        task.status = "queued"
        st.status = "working"
        st.last_action = f"Взял задачу #{task.id}: {task.title}"
        await session.commit()
        task_id, title = task.id, task.title

    _running_task = task_id
    await _emit(manager, "builder", "note", f"Взял задачу #{task_id}: {title}", task_id=task_id)
    try:
        await asyncio.wait_for(execute_task(manager, task_id), timeout=TASK_TIMEOUT_S + 60)
    except asyncio.TimeoutError:
        async with manager.database.session() as session:
            t = await session.get(AutoTask, task_id)
            if t is not None and t.status in ("running", "queued"):
                t.status = "failed"
                t.finished_at = _now()
                t.log = (t.log or "") + f"\n[{_now():%H:%M}] Прервано: превышено время"
                await session.commit()
            await say(session, "builder", "report", f"Задача #{task_id} зависла и прервана по таймауту.")
    except Exception as exc:  # noqa: BLE001
        async with manager.database.session() as session:
            t = await session.get(AutoTask, task_id)
            if t is not None:
                t.status = "failed"
                t.finished_at = _now()
                t.log = (t.log or "") + f"\nОшибка: {exc}"
                await session.commit()
            await say(session, "builder", "report", f"Задача #{task_id} упала с ошибкой: {exc}")
    finally:
        async with manager.database.session() as session:
            st = await get_state(session, "builder")
            st.status = "idle"
            t = await session.get(AutoTask, task_id)
            st.last_action = f"Задача #{task_id}: {t.status if t else 'unknown'}"
            await session.commit()
        _running_task = None
    return {"status": "done", "task_id": task_id}


async def cleanup_stale(manager) -> None:
    """При старте снимаем «зависшие» задачи после перезапуска сервиса."""
    async with manager.database.session() as session:
        tasks = (
            await session.execute(
                select(AutoTask).where(AutoTask.status.in_(["running", "queued"]))
            )
        ).scalars().all()
        for t in tasks:
            t.status = "failed"
            t.finished_at = _now()
            t.log = (t.log or "") + "\nПрервано перезапуском сервиса"
        states = (await session.execute(select(AgentState))).scalars().all()
        for st in states:
            if st.status in ("working", "thinking"):
                st.status = "idle"
                st.last_action = "Сброшено после перезапуска"
        await session.commit()


async def agents_loop(manager) -> None:
    """Главный цикл: планировщик будит директора, конструктор работает."""
    await asyncio.sleep(60)
    try:
        await cleanup_stale(manager)
    except Exception as exc:  # noqa: BLE001
        print(f"[agents] cleanup error: {exc}")

    next_scheduler = _now().replace(tzinfo=None)
    next_review: datetime | None = None
    settings = getattr(manager, "settings", None)

    while True:
        try:
            now = _now().replace(tzinfo=None)

            # 1. Планировщик: раз в час проверяет, не встал ли процесс
            if now >= next_scheduler:
                async with manager.database.session() as session:
                    res = await scheduler_tick(session, settings=settings)
                print(f"[agents] scheduler: {res.get('status')}")
                next_scheduler = now + timedelta(seconds=SCHEDULER_INTERVAL_S)

            # 2. Вечерний разбор (после 20:00)
            if now.hour >= 20 and (next_review is None or now >= next_review):
                async with manager.database.session() as session:
                    await daily_review(session)
                next_review = now + timedelta(seconds=20 * 3600)

            # 3. Конструктор: берёт задачу, если есть
            res = await builder_step(manager)
            if res.get("status") not in ("no_tasks", "busy", "stopped"):
                print(f"[agents] builder: {res}")

        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            print(f"[agents] loop error: {exc}")

        await asyncio.sleep(BUILDER_INTERVAL_S)


def start_agents_loop(manager) -> asyncio.Task | None:
    """Запустить цикл агентов (если AGENTS_LOOP не выключен)."""
    if os.environ.get("AGENTS_LOOP", "1") == "0":
        return None
    return asyncio.create_task(agents_loop(manager))
