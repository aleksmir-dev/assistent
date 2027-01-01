# billing_core/schema.py
#
# Лёгкие миграции таблиц ``billing_*`` (SQLite): ``Base.metadata.create_all``
# создаёт только новые таблицы и не добавляет колонки в уже существующие.
# Здесь — ``ensure_columns``: добирает недостающие колонки и бэкфиллит
# значения по умолчанию. Идемпотентно, вызывается из фоновой задачи при
# старте (``billing_core.background``).
#
# Пока только то, что нужно ядру billing:
#   • billing_count_transactions.ref_type / ref_id / meta — ссылка на источник
#     и подробности проводки;

from __future__ import annotations

import logging

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger("billing_core.schema")

#: колонки, которые должны быть у таблиц (имя → SQL-тип для ALTER TABLE)
_COLUMNS: dict[str, list[tuple[str, str]]] = {
    "billing_count_transactions": [
        ("ref_type", "VARCHAR(16) NOT NULL DEFAULT ''"),
        ("ref_id", "VARCHAR(64) NOT NULL DEFAULT ''"),
        ("meta", "TEXT NOT NULL DEFAULT ''"),
    ],
}


async def ensure_columns(session: AsyncSession) -> list[str]:
    """Добавить недостающие колонки в таблицы billing_* (SQLite). Возвращает список ADD COLUMN."""
    added: list[str] = []
    for table, columns in _COLUMNS.items():
        try:
            rows = (await session.execute(text(f"PRAGMA table_info({table})"))).fetchall()
        except Exception:  # noqa: BLE001
            continue
        if not rows:
            continue  # таблицы ещё нет — создаст create_all
        have = {str(r[1]) for r in rows}
        for name, ddl in columns:
            if name in have:
                continue
            try:
                await session.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))
                added.append(f"{table}.{name}")
            except Exception as exc:  # noqa: BLE001
                logger.warning("не добавилась колонка %s.%s: %s", table, name, exc)
    if added:
        await session.commit()
        logger.info("billing_core.schema: добавлены колонки: %s", ", ".join(added))
    return added
