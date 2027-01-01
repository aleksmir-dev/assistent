# app/core/mail/loop.py
#
# Фоновый цикл агента почты: раз в 10 минут проверяет входящие
# (порт app/mail_loop.py assistent-ai.ru).
#
# Включается MAIL_AGENT=1 (по умолчанию 0). Работает только если IMAP
# настроен (интеграция service="imap"); ошибки не роняют приложение.

from __future__ import annotations

import asyncio
import os

from sqlalchemy import select

from aai_core.models import MailMessage
from . import agent, imap_sync

INTERVAL = 10 * 60  # 10 минут


async def check_inbox(manager, limit: int = 10) -> dict:
    """Прочитать непрочитанные письма и прогнать через агента."""
    async with manager.database.session() as session:
        cfg = await imap_sync.cfg_for(session, "primary", manager.settings.secret_key)
        if cfg is None:
            return {"ok": False, "checked": 0, "error": "IMAP не настроен"}
        letters = await asyncio.to_thread(imap_sync.fetch_unseen, cfg, limit)
        if not letters:
            return {"ok": True, "checked": 0, "results": []}

        # уже обработанные не дублируем
        seen_ids = {
            str(x)
            for x in (
                await session.execute(select(MailMessage.imap_id).where(MailMessage.imap_id != ""))
            ).scalars().all()
        }
        results = []
        for letter in letters:
            imap_id = str(letter.get("imap_id", ""))
            if imap_id and imap_id in seen_ids:
                continue
            try:
                res = await agent.process_incoming(
                    session,
                    {"imap_id": imap_id, "from": letter.get("from", ""),
                     "subject": letter.get("subject", ""), "date": letter.get("date", ""),
                     "body": letter.get("text", "")},
                    settings=manager.settings,
                )
                results.append(res)
            except Exception as exc:  # noqa: BLE001
                results.append({"kind": "error", "summary": str(exc)[:200]})

        if letters:
            await asyncio.to_thread(imap_sync.mark_seen, cfg, [str(x.get("imap_id", "")) for x in letters])
        return {"ok": True, "checked": len(letters), "results": results}


async def mail_loop(manager) -> None:
    await asyncio.sleep(120)  # даём приложению подняться
    while True:
        try:
            res = await check_inbox(manager, limit=10)
            if res.get("checked"):
                print(f"[mail] обработано писем: {res['checked']}")
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            print(f"[mail] ошибка проверки: {exc}")
        await asyncio.sleep(INTERVAL)


def start_mail_agent(manager) -> asyncio.Task | None:
    """Запустить цикл почтового агента (если MAIL_AGENT=1)."""
    if os.environ.get("MAIL_AGENT", "0") != "1":
        return None
    return asyncio.create_task(mail_loop(manager))
