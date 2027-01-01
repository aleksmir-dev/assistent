# background.py — общие фоновые задачи модулей (billing_core)
#
# Фоновые обслуживающие задачи нового assistent-ai.ru (порт housekeeping
# из assistent-ai.ru main.py):
#   • скрытие «заброшенных» гостей (email guest_..., без визитов 30 дней);
#   • автосписание Pro с личного счёта при исчерпании лимита не делаем
#     автоматически — предупреждение в логе.
#
# Задачи стартуют в lifespan и отменяются при остановке. Включение:
# ASSISTENT_BACKGROUND=1 (по умолчанию 0 — не мешает тестам).

from __future__ import annotations

import asyncio
import logging
import os
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from .models import ClientProfile as Profile, ClientEvent, Visit

logger = logging.getLogger("new.assistent-ai.ru.background")


async def cleanup_stale_guests(manager) -> int:
    """Скрыть гостей (email guest_*) без визитов 30 дней и без заметки."""
    cutoff = datetime.now(UTC) - timedelta(days=30)
    hidden = 0
    async with manager.database.session() as session:
        from neurocad_dev.back.auth.models import User

        guests = (
            await session.execute(
                select(User).where(User.email.like("guest_%"))
            )
        ).scalars().all()
        profiles = {
            p.user_id: p for p in (await session.execute(select(Profile))).scalars().all()
        }
        for user in guests:
            prof = profiles.get(user.id)
            if prof is not None and (prof.is_deleted or prof.note):
                continue
            created = user.created_at
            if created is not None and created.tzinfo is None:
                created = created.replace(tzinfo=UTC)
            if created is None or created >= cutoff:
                continue
            last = (
                await session.execute(
                    select(Visit.ts).where(Visit.user_id == user.id).order_by(Visit.ts.desc()).limit(1)
                )
            ).scalar()
            if last is not None and datetime.fromtimestamp(int(last), UTC) >= cutoff:
                continue
            if prof is None:
                prof = Profile(user_id=user.id)
                session.add(prof)
            prof.is_deleted = True
            prof.deleted_at = datetime.now(UTC)
            hidden += 1
        if hidden:
            await session.commit()
    return hidden


async def _housekeeping_loop(manager) -> None:
    while True:
        try:
            hidden = await cleanup_stale_guests(manager)
            if hidden:
                logger.info("скрыто гостей без визитов: %s", hidden)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.warning("housekeeping error: %s", exc)
        await asyncio.sleep(24 * 3600)


async def _ensure_schema(manager) -> None:
    """Лёгкие миграции таблиц billing_* (добавить новые колонки) при старте."""
    from .schema import ensure_columns

    try:
        async with manager.database.session() as session:
            added = await ensure_columns(session)
        if added:
            logger.info("схема billing_*: %s", ", ".join(added))
    except Exception as exc:  # noqa: BLE001 — схема не должна валить старт
        logger.warning("ensure_columns failed: %s", exc)


def start_background(manager, modules_package: str = "app.core") -> list[asyncio.Task]:
    """Запустить фоновые задачи. Возвращает список запущенных задач.

    ASSISTENT_BACKGROUND=1 — периодическая уборка (скрытие заброшенных гостей);
    CONTENT_AUTO=1 — автономный конвейер статей (модуль blog, если подключён);
    MAIL_AGENT=1 — почтовый агент (модуль mail, если подключён).

    ``modules_package`` — пакет модулей проекта (по умолчанию ``app.core``);
    модули необязательны: если их нет — просто не запускаем задачу.
    """
    from importlib import import_module

    from . import events

    events.set_manager(manager)  # эмитенты без request (billing_core.llm и т.п.)
    tasks: list[asyncio.Task] = [asyncio.create_task(_ensure_schema(manager))]
    if os.environ.get("ASSISTENT_BACKGROUND", "0") == "1":
        tasks.append(asyncio.create_task(_housekeeping_loop(manager)))
    if os.environ.get("CONTENT_AUTO", "0") == "1":
        try:
            autogen = import_module(f"{modules_package}.blog.autogen")
            task = autogen.start_content_auto(manager)
            if task is not None:
                tasks.append(task)
        except Exception as exc:  # noqa: BLE001 — модуль blog необязателен
            logger.warning("конвейер статей не запущен: %s", exc)
    if os.environ.get("MAIL_AGENT", "0") == "1":
        try:
            loop = import_module(f"{modules_package}.mail.loop")
            task = loop.start_mail_agent(manager)
            if task is not None:
                tasks.append(task)
        except Exception as exc:  # noqa: BLE001 — модуль mail необязателен
            logger.warning("почтовый агент не запущен: %s", exc)
    # Агентная система (директор/конструктор/планировщик): AGENTS_LOOP=0 выключает
    if os.environ.get("AGENTS_LOOP", "1") != "0":
        try:
            runner = import_module(f"{modules_package}.agents.runner")
            task = runner.start_agents_loop(manager)
            if task is not None:
                tasks.append(task)
        except Exception as exc:  # noqa: BLE001 — модуль agents необязателен
            logger.warning("цикл агентов не запущен: %s", exc)
    return tasks
