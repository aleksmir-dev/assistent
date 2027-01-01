# app/core/mail/agent.py
#
# LLM-агент обработки входящих писем (порт app/mail_agent.py assistent-ai.ru).
#
# Тип письма: user_question / user_issue / delivery_error / spam / other.
# Быстрая проверка bounce-маркеров без модели, затем классификация DeepSeek;
# результат пишется в aai_mail_messages, заметки — в ленту агентов.

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from aai_core.llm import parse_json, chat as llm_chat
from aai_core.models import AgentMessage, MailMessage, OwnerRequest

CLASSIFY_SYSTEM = """Ты — агент обработки входящей почты сервиса Ассистент
(российский AI-чат на DeepSeek, new.assistent-ai.ru).

Тебе дают письмо. Определи его тип и ОЧЕНЬ КРАТКО перескажи суть.

Типы:
  "user_question"  — человек задаёт вопрос о сервисе (тарифы, вход, функция).
  "user_issue"     — жалоба или замечание: что-то не работает, не пришло, неудобно.
  "delivery_error" — автоматический отчёт о недоставке (Mail Delivery System,
                     Mailer-Daemon, «delivery failed», «550», «bounce», «undelivered»).
  "spam"           — реклама, рассылки, посторонние темы, не про наш сервис.
  "other"          — всё остальное.

Ответь СТРОГО JSON:
{
  "type": "user_question|user_issue|delivery_error|spam|other",
  "summary": "1-2 предложения: в чём суть письма",
  "priority": 1,
  "reply_needed": true,
  "reply_hint": "если нужен ответ — о чём ответить (кратко), иначе пустая строка"
}"""


def looks_like_bounce(subject: str, sender: str, body: str) -> bool:
    hay = f"{subject} {sender} {body[:1500]}".lower()
    markers = (
        "mail delivery", "mailer-daemon", "delivery failed", "undelivered",
        "returned message", "message not delivered", "550 spam",
        "permanent error", "не доставлено", "недоставлен",
    )
    return any(m in hay for m in markers)


async def _say(session: AsyncSession, agent: str, kind: str, text: str) -> None:
    session.add(AgentMessage(agent=agent, kind=kind, text=text[:4000]))


async def classify(session: AsyncSession, mail: dict, *, settings=None) -> dict:
    if looks_like_bounce(mail.get("subject", ""), mail.get("from", ""), mail.get("body", "")):
        return {
            "type": "delivery_error",
            "summary": f"Письмо не доставлено: {mail.get('subject', '')[:120]}",
            "priority": 1,
            "reply_needed": False,
            "reply_hint": "",
        }
    prompt = (
        f"ОТ: {mail.get('from', '')}\n"
        f"ТЕМА: {mail.get('subject', '')}\n"
        f"ДАТА: {mail.get('date', '')}\n\n"
        f"ТЕКСТ:\n{(mail.get('body') or '')[:3000]}"
    )
    try:
        res = await llm_chat(
            session, CLASSIFY_SYSTEM, prompt, settings=settings,
            json_mode=True, temperature=0.1, max_tokens=500, usage_kind="mail_agent",
        )
        data = parse_json(res.text or "")
        if isinstance(data, dict) and data.get("type"):
            return {
                "type": str(data.get("type")),
                "summary": str(data.get("summary") or "")[:500],
                "priority": int(data.get("priority") or 2),
                "reply_needed": bool(data.get("reply_needed")),
                "reply_hint": str(data.get("reply_hint") or "")[:300],
            }
    except Exception as exc:  # noqa: BLE001
        print(f"[mail_agent] классификация не удалась: {exc}")
    return {
        "type": "other",
        "summary": mail.get("subject", "")[:200],
        "priority": 3,
        "reply_needed": False,
        "reply_hint": "",
    }


async def _handle_bounce(session: AsyncSession, sender: str, subject: str, summary: str) -> None:
    now = datetime.now(UTC)
    since = now - timedelta(hours=24)
    count = (
        await session.execute(
            select(MailMessage).where(
                MailMessage.kind == "delivery_error",
                MailMessage.processed_at >= since,
            )
        )
    ).scalars().all()
    await _say(session, "chat", "report", f"НЕ ДОСТАВЛЕНО письмо ({sender}): {summary}")
    if len(count) >= 3:
        exists = (
            await session.execute(
                select(OwnerRequest).where(
                    OwnerRequest.title == "Письма не доставляются",
                    OwnerRequest.status == "open",
                )
            )
        ).scalars().first()
        if exists is None:
            session.add(OwnerRequest(
                from_agent="chat", kind="info", title="Письма не доставляются",
                body=f"За сутки {len(count)} отчётов о недоставке. Последний: {summary}. "
                     "Нужно проверить почтовый сервер и DKIM.",
                status="open",
            ))


async def process_incoming(session: AsyncSession, mail: dict, *, settings=None) -> dict:
    """Обработать одно письмо: классифицировать и разложить по местам."""
    info = await classify(session, mail, settings=settings)
    kind = info["type"]
    subject = mail.get("subject", "")
    sender = mail.get("from", "")
    summary = info["summary"]

    session.add(MailMessage(
        imap_id=str(mail.get("imap_id", ""))[:64],
        from_addr=str(sender)[:255],
        subject=str(subject)[:255],
        body=str(mail.get("body") or "")[:6000],
        kind=kind,
        summary=summary,
        processed_at=datetime.now(UTC),
    ))
    await session.commit()

    if kind == "delivery_error":
        await _handle_bounce(session, sender, subject, summary)
    elif kind == "user_issue":
        await _say(session, "chat", "feedback", f"ПИСЬМО (жалоба) от {sender}: {summary}")
        await _say(session, "director", "feedback", f"Жалоба клиента по почте: {summary}")
    elif kind == "user_question":
        await _say(session, "chat", "feedback", f"Вопрос по почте от {sender}: {summary}")
    await session.commit()

    return {
        "kind": kind, "summary": summary, "reply_needed": info["reply_needed"],
        "reply_hint": info["reply_hint"], "from": sender, "subject": subject,
    }
