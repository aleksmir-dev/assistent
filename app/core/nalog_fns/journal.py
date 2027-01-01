# app/core/nalog_fns/journal.py — журнал действий ФНС (чеки «Мой налог»)
#
# Каждая операция с ФНС (выписка чека, ошибка, отправка письма) пишется в
# таблицу ``nalog_fns_log``: кто/когда/сумма/email/статус/ссылка на чек.
# Нужна для разбора спорных ситуаций и истории.

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from billing_core.models import Base

from sqlalchemy import Column, DateTime, Integer, String, Text


class NalogFnsLog(Base):
    """Журнал действий ФНС: выписка чека, ошибка, отправка письма."""

    __tablename__ = "nalog_fns_log"

    id = Column(Integer, primary_key=True, autoincrement=True)
    ts = Column(DateTime, default=lambda: datetime.now(UTC).replace(tzinfo=None), nullable=False)
    user_id = Column(Integer, nullable=False, default=0)
    action = Column(String(32), nullable=False, default="income")  # income | check | email
    amount_rub = Column(Integer, nullable=False, default=0)
    email = Column(String(128), nullable=False, default="")
    description = Column(String(255), nullable=False, default="")
    status = Column(String(16), nullable=False, default="ok")  # ok | error
    receipt_url = Column(Text, nullable=False, default="")
    error = Column(Text, nullable=False, default="")
    receipt_uuid = Column(String(64), nullable=False, default="")
    email_sent = Column(Integer, nullable=False, default=0)


_TABLE = "nalog_fns_log"


async def ensure_table(session: AsyncSession) -> None:
    """Создать таблицу журнала, если её нет (idempotent)."""
    try:
        await session.execute(
            text(
                f"""
                CREATE TABLE IF NOT EXISTS {_TABLE} (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts DATETIME NOT NULL,
                    user_id INTEGER NOT NULL DEFAULT 0,
                    action VARCHAR(32) NOT NULL DEFAULT 'income',
                    amount_rub INTEGER NOT NULL DEFAULT 0,
                    email VARCHAR(128) NOT NULL DEFAULT '',
                    description VARCHAR(255) NOT NULL DEFAULT '',
                    status VARCHAR(16) NOT NULL DEFAULT 'ok',
                    receipt_url TEXT NOT NULL DEFAULT '',
                    error TEXT NOT NULL DEFAULT '',
                    receipt_uuid VARCHAR(64) NOT NULL DEFAULT '',
                    email_sent INTEGER NOT NULL DEFAULT 0
                )
                """
            )
        )
        await session.commit()
    except Exception:  # noqa: BLE001
        pass


async def log(
    session: AsyncSession,
    *,
    action: str,
    user_id: int = 0,
    amount_rub: int = 0,
    email: str = "",
    description: str = "",
    status: str = "ok",
    receipt_url: str = "",
    error: str = "",
    receipt_uuid: str = "",
    email_sent: bool = False,
) -> int:
    """Записать событие в журнал ФНС; вернуть id записи."""
    await ensure_table(session)
    now = datetime.now(UTC).replace(tzinfo=None)
    res = await session.execute(
        text(
            f"""
            INSERT INTO {_TABLE}
                (ts, user_id, action, amount_rub, email, description, status,
                 receipt_url, error, receipt_uuid, email_sent)
            VALUES (:ts, :uid, :action, :amount, :email, :desc, :status,
                    :url, :err, :uuid, :sent)
            """
        ),
        {
            "ts": now,
            "uid": int(user_id),
            "action": action[:32],
            "amount": int(amount_rub),
            "email": email[:128],
            "desc": description[:255],
            "status": status[:16],
            "url": receipt_url or "",
            "err": error or "",
            "uuid": receipt_uuid[:64],
            "sent": 1 if email_sent else 0,
        },
    )
    await session.commit()
    return int(res.lastrowid or 0)


async def history(session: AsyncSession, *, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
    """Последние записи журнала (новые первыми)."""
    await ensure_table(session)
    rows = (
        await session.execute(
            text(f"SELECT * FROM {_TABLE} ORDER BY id DESC LIMIT :l OFFSET :o"),
            {"l": max(1, min(int(limit), 500)), "o": max(0, int(offset))},
        )
    ).mappings().all()
    return [dict(r) for r in rows]
