# app/core/agents/module.py
#
# ``/api/agents/*`` — сводка агентной системы + управление (порт
# app/api_agents.py assistent-ai.ru, без внешнего «директора» — данные из БД).
#
#   GET  /api/agents/overview              — цель, состояние, план, задачи, лента
#   POST /api/agents/think                 — «подумать сейчас» (заглушка: ставит план)
#   POST /api/agents/stop                  — стоп-кран
#   POST /api/agents/resume                — снять стоп-кран
#   POST /api/agents/tasks/{id}/delete     — удалить задачу
#   POST /api/agents/cancel-task           — отменить выполняемую задачу
#   POST /api/agents/requests/{id}/answer  — ответ на вопрос агента
#   POST /api/agents/requests/{id}/close   — закрыть вопрос

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from neurocad_dev.back.auth.models import User

from aai_core.deps import current_admin, session_dep
from aai_core.models import AgentMessage, AgentState, AutoTask, DailyPlan, OwnerRequest
from . import core as agents_core
from .agent_chat import router as agent_chat_router

TITLE = "Агенты"
VERSION = "0.1.0"
DESCRIPTION = "Сводка агентной системы: задачи, план, лента событий"
ICON = "robot"
UI_PATH = "/agents"
MENU_SCREEN = True

router = APIRouter(tags=["agents"])
router.include_router(agent_chat_router)

GOAL_RUB_PER_MONTH = agents_core.GOAL_RUB_PER_MONTH
DAILY_LIMIT_RUB = agents_core.DAILY_LIMIT_RUB


async def _say(session: AsyncSession, agent: str, kind: str, text: str) -> None:
    session.add(AgentMessage(agent=agent, kind=kind, text=text[:4000]))


def _ts(value: datetime | None) -> str:
    return value.strftime("%d.%m %H:%M") if value else ""


@router.get("/api/agents/overview")
async def overview(
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    states = (await session.execute(select(AgentState))).scalars().all()
    feed_rows = (
        await session.execute(select(AgentMessage).order_by(AgentMessage.id.desc()).limit(200))
    ).scalars().all()
    last_by_agent: dict[str, dict] = {}
    for m in feed_rows:
        if m.agent in ("director", "builder") and m.agent not in last_by_agent:
            last_by_agent[m.agent] = {"text": m.text, "ts": _ts(m.ts), "kind": m.kind}

    tasks = (
        await session.execute(select(AutoTask).order_by(AutoTask.id.desc()).limit(30))
    ).scalars().all()
    open_reqs = (
        await session.execute(
            select(OwnerRequest).where(OwnerRequest.status == "open").order_by(OwnerRequest.ts.desc())
        )
    ).scalars().all()
    recent = (
        await session.execute(select(AgentMessage).order_by(AgentMessage.ts.desc()).limit(60))
    ).scalars().all()
    counts = dict(
        (await session.execute(select(AutoTask.status, func.count(AutoTask.id)).group_by(AutoTask.status))).all()
    )
    by_source = dict(
        (await session.execute(select(AutoTask.source, func.count(AutoTask.id)).group_by(AutoTask.source))).all()
    )
    total = sum(int(v) for v in counts.values())
    plan_row = (
        await session.execute(select(DailyPlan).order_by(DailyPlan.day.desc()).limit(1))
    ).scalars().first()
    try:
        stats = await agents_core.collect_stats(session)
    except Exception:  # noqa: BLE001
        stats = {}
    return {
        "goal_rub": GOAL_RUB_PER_MONTH,
        "task_counts": {
            "total": total,
            "by_status": {k: int(v) for k, v in counts.items()},
            "by_source": {k: int(v) for k, v in by_source.items()},
            "open": int(counts.get("backlog", 0) + counts.get("queued", 0) + counts.get("running", 0)),
            "done": int(counts.get("done", 0)),
            "review": int(counts.get("review", 0)),
            "failed": int(counts.get("failed", 0)),
        },
        "progress": {
            "goal_rub": GOAL_RUB_PER_MONTH,
            "revenue_rub": stats.get("revenue_rub", 0),
            "users_total": stats.get("users_total", 0),
            "users_new": stats.get("users_new", 0),
            "visitors_unique": stats.get("visitors_unique", 0),
            "progress_pct": stats.get("progress_pct", 0),
            "stats": stats,
        },
        "stopped": agents_core.is_stopped(),
        "sealed": agents_core.is_sealed(),
        "seal_reason": agents_core.seal_reason(),
        "daily_limit_rub": DAILY_LIMIT_RUB,
        "agents": [
            {
                "name": s.name,
                "status": s.status,
                "last_action": (last_by_agent.get(s.name) or {}).get("text") or s.last_action,
                "last_action_ts": (last_by_agent.get(s.name) or {}).get("ts") or "",
                "last_thought_at": _ts(s.last_thought_at) or None,
                "spent_today_rub": round((s.spent_today or 0) / 10000, 4),
                "spent_total_rub": round((s.spent_total or 0) / 10000, 2),
                "idle_ticks": s.idle_ticks or 0,
            }
            for s in states
        ],
        "plan": {
            "day": plan_row.day, "diagnosis": plan_row.diagnosis, "status": plan_row.status,
            "tasks_total": plan_row.tasks_total, "tasks_done": plan_row.tasks_done,
            "result": plan_row.result_md,
        } if plan_row else None,
        "tasks": [
            {
                "id": t.id, "title": t.title, "status": t.status, "category": t.category,
                "source": t.source, "created_at": _ts(t.created_at), "finished_at": _ts(t.finished_at) or None,
                "summary": (t.summary or "")[:400],
            }
            for t in tasks
        ],
        "requests": [
            {
                "id": r.id, "kind": r.kind, "title": r.title, "body": r.body,
                "from": r.from_agent, "ts": _ts(r.ts),
            }
            for r in open_reqs
        ],
        "feed": [
            {"id": m.id, "agent": m.agent, "kind": m.kind, "text": m.text, "ts": _ts(m.ts)}
            for m in recent
        ],
    }


@router.post("/api/agents/think")
async def think(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    """Заставить директора подумать прямо сейчас (не ждать суток)."""
    settings = getattr(request.app.state, "settings", None)
    return await agents_core.director_think(session, force=True, settings=settings)


@router.post("/api/agents/stop")
async def stop(
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    """Стоп-кран: агенты прекращают работу (флаг переживает перезапуск)."""
    agents_core.stop_all()
    await agents_core.say(session, "system", "note", "Владелец остановил агентов")
    return {"status": "stopped"}


@router.post("/api/agents/resume")
async def resume(
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    """Снять стоп-кран (если стоит печать — 423)."""
    if not agents_core.resume_all():
        return JSONResponse(
            {"status": "sealed", "detail": "Агенты остановлены запечатанной остановкой.",
             "reason": agents_core.seal_reason()},
            status_code=423,
        )
    await agents_core.say(session, "system", "note", "Владелец возобновил работу агентов")
    return {"status": "running"}


@router.post("/api/agents/tasks/{task_id}/delete")
async def delete_task(
    task_id: int,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    task = await session.get(AutoTask, task_id)
    if task is None:
        return JSONResponse({"detail": "Задача не найдена"}, status_code=404)
    if task.status in ("running", "queued"):
        return JSONResponse({"detail": "Сначала остановите выполнение задачи"}, status_code=400)
    title = task.title
    await session.delete(task)
    await session.commit()
    await _say(session, "system", "note", f"Задача {task_id} удалена владельцем: {title[:100]}")
    await session.commit()
    return {"status": "deleted", "task_id": task_id}


@router.post("/api/agents/tasks/{task_id}/approve")
async def approve_task(
    task_id: int,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    """Принять задачу на проверке (review → done)."""
    task = await session.get(AutoTask, task_id)
    if task is None:
        return JSONResponse({"detail": "Задача не найдена"}, status_code=404)
    if task.status not in ("review", "backlog", "failed", "rejected"):
        return JSONResponse({"detail": "Задача не готова к принятию"}, status_code=400)
    task.status = "done"
    task.finished_at = datetime.now(UTC)
    await session.commit()
    await agents_core.say(session, "owner", "note", f"Задача #{task_id} принята владельцем: {task.title[:120]}")
    # отметка выполнения в плане дня
    day = datetime.now(UTC).strftime("%Y-%m-%d")
    plan = (await session.execute(select(DailyPlan).where(DailyPlan.day == day))).scalars().first()
    if plan:
        plan.tasks_done = (plan.tasks_done or 0) + 1
        await session.commit()
    return {"status": "ok", "task_id": task_id}


@router.post("/api/agents/tasks/{task_id}/reject")
async def reject_task(
    task_id: int,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    """Отклонить задачу на проверке (review → rejected)."""
    task = await session.get(AutoTask, task_id)
    if task is None:
        return JSONResponse({"detail": "Задача не найдена"}, status_code=404)
    task.status = "rejected"
    task.finished_at = datetime.now(UTC)
    await session.commit()
    await agents_core.say(session, "owner", "note", f"Задача #{task_id} отклонена владельцем: {task.title[:120]}")
    return {"status": "ok", "task_id": task_id}


@router.post("/api/agents/cancel-task")
async def cancel_task(
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    task = (
        await session.execute(
            select(AutoTask).where(AutoTask.status.in_(["running", "queued"]))
        )
    ).scalars().first()
    if task is None:
        return JSONResponse({"detail": "Нет выполняемой задачи"}, status_code=404)
    task.status = "cancelled_by_owner"
    task.finished_at = datetime.now(UTC)
    task.log = (task.log or "") + "\n[владелец] выполнение отменено вручную"
    await session.commit()
    await _say(session, "system", "note", f"Владелец отменил выполнение задачи #{task.id}: {task.title[:120]}")
    await session.commit()
    return {"status": "cancelled", "task_id": task.id, "title": task.title}


@router.post("/api/agents/requests/{req_id}/answer")
async def answer_request(
    req_id: int,
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    try:
        data = await request.json()
    except Exception:  # noqa: BLE001
        data = {}
    answer = str(data.get("answer") or "").strip()
    if not answer:
        return JSONResponse({"detail": "Пустой ответ"}, status_code=400)
    req = await session.get(OwnerRequest, req_id)
    if req is None:
        return JSONResponse({"detail": "Не найдено"}, status_code=404)
    req.answer = answer
    req.status = "answered"
    req.answered_at = datetime.now(UTC)
    await session.commit()
    await _say(session, "owner", "answer", f"Ответ на «{req.title}»: {answer[:300]}")
    await session.commit()
    return {"status": "ok"}


@router.post("/api/agents/requests/{req_id}/close")
async def close_request(
    req_id: int,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    req = await session.get(OwnerRequest, req_id)
    if req is not None:
        req.status = "closed"
        await session.commit()
    return {"status": "ok"}


# ---------------------------------------------------------------------------
# Инструменты чата: презентация .pptx и картинка по описанию (порт старого
# main.py: render_presentation / render_for_chat / serve_image)
# ---------------------------------------------------------------------------

import os
import re
import secrets
from pathlib import Path

from fastapi.responses import FileResponse, Response

#: куда складываем сгенерированные файлы (отдаются по /api/agents/files/<name>)
IMG_DIR = Path(__file__).resolve().parents[3] / "data" / "img"


def _save_file(blob: bytes, ext: str) -> str:
    IMG_DIR.mkdir(parents=True, exist_ok=True)
    name = f"{secrets.token_urlsafe(12)}.{ext}"
    (IMG_DIR / name).write_bytes(blob)
    return name


@router.get("/api/agents/files/{name}", include_in_schema=False)
async def agent_file(name: str) -> Any:
    """Отдать сгенерированный файл (png/gif/pptx) по короткой ссылке."""
    if not re.match(r"^[A-Za-z0-9_-]+(\.png|\.gif|\.pptx)$", name):
        return JSONResponse({"detail": "Not Found"}, status_code=404)
    path = IMG_DIR / name
    if not path.is_file():
        return JSONResponse({"detail": "Not Found"}, status_code=404)
    if name.lower().endswith(".pptx"):
        return FileResponse(
            path,
            media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
            filename=name,
            headers={"Cache-Control": "public, max-age=604800"},
        )
    media = "image/gif" if name.lower().endswith(".gif") else "image/png"
    return FileResponse(path, media_type=media, headers={"Cache-Control": "public, max-age=604800"})


@router.post("/api/agents/pptx")
async def make_pptx(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    admin: User = Depends(current_admin),  # noqa: B008
) -> Any:
    """Собрать простую презентацию .pptx по текстовому запросу."""
    try:
        data = await request.json()
    except Exception:  # noqa: BLE001
        data = {}
    prompt = str((data or {}).get("prompt") or "").strip()
    if not prompt:
        return JSONResponse({"detail": "Опишите тему презентации"}, status_code=400)
    from .tools.pptx_builder import presentation_from_prompt
    from .tools.pptx_builder import wants_presentation  # noqa: F401

    blob = await presentation_from_prompt(session, prompt, admin.id, settings=getattr(request.app.state, "settings", None))
    if not blob:
        return JSONResponse({"detail": "Не получилось собрать презентацию — попробуйте описать тему точнее."}, status_code=422)
    name = _save_file(blob, "pptx")
    return {"status": "ok", "url": f"/api/agents/files/{name}", "name": name, "bytes": len(blob)}


@router.post("/api/agents/draw")
async def make_draw(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    admin: User = Depends(current_admin),  # noqa: B008
) -> Any:
    """Нарисовать картинку по текстовому запросу (SVG/постер → PNG)."""
    try:
        data = await request.json()
    except Exception:  # noqa: BLE001
        data = {}
    prompt = str((data or {}).get("prompt") or "").strip()
    if not prompt:
        return JSONResponse({"detail": "Опишите, что нарисовать"}, status_code=400)
    from .tools.draw_tool import make_image, needs_figure, spec_from_prompt, svg_from_prompt

    st_settings = getattr(request.app.state, "settings", None)
    png = None
    if needs_figure(prompt):
        png = await svg_from_prompt(session, prompt, admin.id, settings=st_settings)
    if png is None:
        spec = await spec_from_prompt(session, prompt, admin.id, settings=st_settings)
        if not spec:
            return JSONResponse({"detail": "Не удалось понять, что нарисовать. Опишите подробнее."}, status_code=422)
        try:
            png = await make_image(spec)
        except Exception as exc:  # noqa: BLE001
            return JSONResponse({"detail": f"Не получилось нарисовать: {exc}"}, status_code=500)
    name = _save_file(png, "png")
    return {"status": "ok", "url": f"/api/agents/files/{name}", "name": name, "bytes": len(png)}


# ---------------------------------------------------------------------------
# WebSocket-канал: работы агентов в реальном времени (порт app/api_ws.py)
# ---------------------------------------------------------------------------

import asyncio
import json

from fastapi import WebSocket, WebSocketDisconnect


async def _ws_snapshot(request_app) -> dict:
    manager = request_app.state.auth
    async with manager.database.session() as session:
        states = (await session.execute(select(AgentState))).scalars().all()
        tasks = (
            await session.execute(select(AutoTask).order_by(AutoTask.id.desc()).limit(20))
        ).scalars().all()
        feed = (
            await session.execute(select(AgentMessage).order_by(AgentMessage.ts.desc()).limit(40))
        ).scalars().all()
    return {
        "type": "snapshot",
        "ts": datetime.now(UTC).strftime("%H:%M:%S"),
        "stopped": False,
        "daily_limit_rub": DAILY_LIMIT_RUB,
        "progress": {"goal_rub": GOAL_RUB_PER_MONTH, "revenue_rub": 0},
        "agents": [
            {
                "name": s.name, "status": s.status, "last_action": s.last_action,
                "spent_today_rub": round((s.spent_today or 0) / 10000, 4),
                "spent_total_rub": round((s.spent_total or 0) / 10000, 2),
                "idle_ticks": s.idle_ticks or 0,
                "last_thought_at": s.last_thought_at.strftime("%H:%M") if s.last_thought_at else None,
            }
            for s in states
        ],
        "tasks": [
            {"id": t.id, "title": t.title, "status": t.status, "source": t.source, "category": t.category}
            for t in tasks
        ],
        "plan": None,
        "feed": [
            {
                "id": m.id, "agent": m.agent, "kind": m.kind, "text": m.text,
                "ts": m.ts.strftime("%H:%M:%S") if m.ts else "",
            }
            for m in reversed(feed)
        ],
    }


def _ws_signature(snap: dict) -> dict:
    feed = snap.get("feed") or []
    return {
        "last_msg_id": feed[-1]["id"] if feed else 0,
        "feed_len": len(feed),
        "stopped": snap.get("stopped"),
        "agents": {a["name"]: a["status"] for a in snap.get("agents") or []},
        "tasks": {t["id"]: t["status"] for t in snap.get("tasks") or []},
    }


async def _ws_diff(old: dict, new: dict) -> dict:
    changes: list[str] = []
    if old.get("stopped") != new.get("stopped"):
        changes.append("stop_toggled")
    if old.get("tasks") != new.get("tasks"):
        changes.append("tasks_changed")
    if old.get("agents") != new.get("agents"):
        changes.append("agents_changed")
    if old.get("last_msg_id") != new.get("last_msg_id"):
        changes.append("new_messages")
    return {"changes": changes}


@router.websocket("/api/agents/ws")
async def agents_ws(websocket: WebSocket):
    """Живой канал работы агентов: snapshot + updates каждые 2 секунды."""
    await websocket.accept()
    try:
        snap = await _ws_snapshot(websocket.app)
        await websocket.send_text(json.dumps(snap, ensure_ascii=False))
        last_sig = _ws_signature(snap)
        while True:
            await asyncio.sleep(2)
            fresh = await _ws_snapshot(websocket.app)
            sig = _ws_signature(fresh)
            if sig == last_sig:
                await websocket.send_text(json.dumps({"type": "ping"}))
                continue
            events = await _ws_diff(last_sig, sig)
            last_sig = sig
            await websocket.send_text(json.dumps(
                {"type": "update", **events, "snapshot": fresh}, ensure_ascii=False
            ))
    except WebSocketDisconnect:
        return
    except Exception:  # noqa: BLE001
        try:
            await websocket.close()
        except Exception:  # noqa: BLE001
            pass
