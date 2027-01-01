# app/core/agents/agent_chat.py
#
# Агент-чат (порт app/api_agent_chat.py assistent-ai.ru): переписка владельца
# с агентами, команды словами и замечания клиентов.
#
#   GET  /api/agent-chat/thread           — лента сообщений + открытые вопросы
#   POST /api/agent-chat/send             — владелец пишет агенту (директору);
#        распознаются команды «запусти/останови всех агентов», постановка
#        задачи словами («сделай …», «надо …») и просьба «план/статус»
#   POST /api/agent-chat/feedback         — замечание клиента → лента агентов
#
# Права: thread/send — только суперадмин (роль admin); feedback — любой
# вошедший пользователь.

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from neurocad_dev.back.auth.models import User

from aai_core.deps import current_admin, current_user_required, session_dep
from aai_core.models import AgentMessage, AutoTask, OwnerRequest
from . import core as agents

router = APIRouter(prefix="/api/agent-chat", tags=["agent-chat"])


def _extract_task_request(text: str) -> str:
    """Выделяет поручение владельца: «сделай X», «надо X», «добавь X»."""
    t = (text or "").strip()
    if len(t) < 6 or len(t) > 600:
        return ""
    low = t.lower().replace("ё", "е")
    triggers = (
        "сделай ", "сделайте ", "надо ", "нужно ", "добавь ", "добавьте ",
        "поставь задачу", "задача:", "разработай ", "исправь ", "поправь ",
        "создай ", "реализуй ",
    )
    for trig in triggers:
        idx = low.find(trig)
        if idx >= 0:
            body = t[idx + len(trig):].strip(" :—-,.")
            return body[:400]
    return ""


def parse_command(text: str) -> str | None:
    """Команды управления агентами словами: «запусти/останови всех агентов»."""
    t = text.lower().replace("ё", "е")
    start_words = ("запуст", "запуск", "включи", "включ", "стартуй", "поехали", "работай", "работать")
    stop_words = ("останов", "останови", "стоп", "выключ", "пауза", "приостанов", "замри")
    agent_words = ("агент", "всех", "всё", "работ", "процесс")

    has_agent = any(w in t for w in agent_words)
    if not has_agent and len(t.split()) > 4:
        return None
    if any(t.startswith(w) or f" {w}" in f" {t}" for w in stop_words):
        return "stop"
    if any(t.startswith(w) or f" {w}" in f" {t}" for w in start_words):
        return "start"
    return None


def _fmt(ts: datetime | None, fmt: str) -> str:
    return ts.strftime(fmt) if ts else ""


@router.get("/thread")
async def thread(
    request: Request,
    limit: int = 80,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
) -> dict[str, Any]:
    """Переписка с агентами (видит только владелец)."""
    msgs = (
        await session.execute(select(AgentMessage).order_by(AgentMessage.ts.desc()).limit(min(limit, 300)))
    ).scalars().all()
    open_reqs = (
        await session.execute(
            select(OwnerRequest).where(OwnerRequest.status == "open").order_by(OwnerRequest.ts.desc())
        )
    ).scalars().all()
    return {
        "messages": [
            {
                "id": m.id, "agent": m.agent, "kind": m.kind, "text": m.text,
                "ts": _fmt(m.ts, "%H:%M"), "date": _fmt(m.ts, "%d.%m.%Y"),
            }
            for m in reversed(msgs)
        ],
        "requests": [
            {"id": r.id, "title": r.title, "body": r.body, "from": r.from_agent}
            for r in open_reqs
        ],
    }


@router.post("/send")
async def send(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    admin: User = Depends(current_admin),  # noqa: B008
) -> Any:
    """Владелец пишет агенту — сообщение сразу видит директор."""
    try:
        data = await request.json()
    except Exception:  # noqa: BLE001
        data = {}
    text = str((data or {}).get("text") or "").strip()
    if not text:
        return JSONResponse({"detail": "Пустое сообщение"}, status_code=400)

    await agents.say(session, "owner", "answer", text)

    # --- Команды управления ---
    cmd = parse_command(text)
    if cmd == "stop":
        agents.stop_all()
        await agents.say(session, "system", "note", "Владелец остановил всех агентов")
        return {
            "status": "ok", "action": "stop",
            "reply": "Остановил всех агентов. Работа не публикуется, траты прекращены. "
                     "Скажите «запусти всех агентов» — продолжу.",
        }
    if cmd == "start":
        if not agents.resume_all():
            return {
                "status": "ok", "action": "sealed",
                "reply": "Запуск невозможен: стоит запечатанная остановка. Причина: "
                         + (agents.seal_reason() or "решение владельца")
                         + ". Снять: удалите файл log/agents.stopped.sealed.",
            }
        await agents.say(session, "system", "note", "Владелец запустил всех агентов")
        return {
            "status": "ok", "action": "start",
            "reply": "Запустил всех агентов. Директор пересмотрит план, "
                     "конструктор возьмётся за задачи. Лимит трат 300 ₽ в сутки.",
        }

    # --- Владелец ставит задачу словами ---
    task_req = _extract_task_request(text)
    if task_req:
        cur = (
            await session.execute(select(AutoTask).where(AutoTask.status == "running"))
        ).scalars().first()
        if cur:
            cur.status = "cancelled_by_owner"
            cur.finished_at = datetime.now(UTC)
            cur.log = (cur.log or "") + "\n[владелец] прервано: новая задача в приоритете"

        new_task = AutoTask(
            title=task_req[:250], description=text, category="owner",
            priority=0, status="backlog", source="owner",
        )
        session.add(new_task)
        await session.commit()
        await agents.say(session, "director", "decision",
                         f"Владелец поставил задачу в приоритет: {task_req[:200]}")
        return {
            "status": "ok", "action": "task_queued",
            "reply": f"Принял задачу в приоритет: «{task_req[:120]}».\n"
                     + ("Текущая задача остановлена — конструктор перейдёт к вашей."
                        if cur else "Свободен — берусь сразу."),
        }

    # --- Просьба «план / статус / думай» ---
    lowered = text.lower()
    wants_plan = any(w in lowered for w in ("план", "что делаешь", "статус", "думай"))
    reply = ""
    if wants_plan:
        res = await agents.director_think(session, force=True, settings=getattr(request.app.state, "settings", None))
        if res.get("status") == "ok":
            reply = (f"План обновлён. Диагноз: {res.get('diagnosis', '')}\n"
                     f"Поставил задач: {res.get('tasks_created', 0)}.")
        elif res.get("status") == "stopped":
            reply = "Агенты остановлены. Нажмите «Запустить» на экране «Агенты»."
        elif res.get("status") == "budget_exhausted":
            reply = "Дневной лимит трат исчерпан — план составлю завтра."
        else:
            reply = f"Статус: {res.get('status')}"
        if reply:
            await agents.say(session, "director", "decision", reply)

    # вопросы владельцу закрываем, если он ответил текстом
    open_reqs = (
        await session.execute(select(OwnerRequest).where(OwnerRequest.status == "open"))
    ).scalars().all()
    for req in open_reqs:
        req.answer = text
        req.status = "answered"
        req.answered_at = datetime.now(UTC)
    await session.commit()

    return {"status": "ok", "reply": reply, "answered_requests": len(open_reqs)}


@router.post("/feedback")
async def client_feedback(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    user: User = Depends(current_user_required),  # noqa: B008
) -> Any:
    """Замечание от клиента — уходит директору в ленту."""
    try:
        data = await request.json()
    except Exception:  # noqa: BLE001
        data = {}
    text = str((data or {}).get("text") or "").strip()
    if len(text) < 3:
        return JSONResponse({"detail": "Опишите замечание подробнее"}, status_code=400)

    role = "ВЛАДЕЛЕЦ" if getattr(user, "role", "") == "admin" else "КЛИЕНТ"
    await agents.say(session, "chat", "feedback", f"[{role}] {user.email}: {text[:2000]}")
    return {"status": "ok", "message": "Спасибо! Замечание передано команде — учтём в работе."}
