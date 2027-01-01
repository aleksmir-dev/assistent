# app/core/autodev/module.py
#
# ``/api/autodev/*`` — «Авторазвитие»: задачи для AI-модуля
# (порт app/auto_dev.py assistent-ai.ru, упрощённый).
#
#   GET    /api/autodev/status
#   GET    /api/autodev/tasks
#   POST   /api/autodev/tasks                    {title, description, category, priority}
#   POST   /api/autodev/tasks/{id}/run          — поставить в очередь
#   POST   /api/autodev/tasks/{id}/approve      — подтвердить (review→done)
#   POST   /api/autodev/tasks/{id}/reject
#   DELETE /api/autodev/tasks/{id}

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from neurocad_dev.back.auth.models import User

from aai_core.deps import current_admin, session_dep
from aai_core.models import AutoTask

TITLE = "Авторазвитие"
VERSION = "0.1.0"
DESCRIPTION = "Задачи для AI-модуля: генерация, ревью, внедрение"
ICON = "robot"
UI_PATH = "/autodev"
MENU_SCREEN = True

router = APIRouter(prefix="/api/autodev", tags=["autodev"])


def _task_dict(t: AutoTask) -> dict:
    return {
        "id": t.id,
        "title": t.title,
        "description": t.description,
        "category": t.category,
        "status": t.status,
        "priority": t.priority,
        "source": t.source,
        "branch": t.branch,
        "summary": t.summary,
        "diff_stat": t.diff_stat,
        "log": t.log,
        "created_at": t.created_at.isoformat() if t.created_at else None,
        "started_at": t.started_at.isoformat() if t.started_at else None,
        "finished_at": t.finished_at.isoformat() if t.finished_at else None,
        "running": t.status == "running",
    }


@router.get("/status")
async def status(_admin: User = Depends(current_admin)):  # noqa: B008
    return {
        "git": False,
        "root": None,
        "deepcode_cli": False,
        "method": "manual",
        "sandbox": "",
    }


@router.get("/tasks")
async def tasks(
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    rows = (
        await session.execute(select(AutoTask).order_by(AutoTask.created_at.desc()))
    ).scalars().all()
    return [_task_dict(t) for t in rows]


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
    title = str(data.get("title") or "").strip()
    if not title:
        return JSONResponse({"detail": "Нужно название задачи"}, status_code=400)
    t = AutoTask(
        title=title[:300],
        description=str(data.get("description") or "")[:8000],
        category=str(data.get("category") or "ui"),
        priority=int(data.get("priority") or 2),
        source="manual",
    )
    session.add(t)
    await session.commit()
    await session.refresh(t)
    return {"status": "ok", "task": _task_dict(t)}


@router.post("/tasks/{task_id}/run")
async def run_task(
    task_id: int,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    t = await session.get(AutoTask, task_id)
    if t is None:
        return JSONResponse({"detail": "Not found"}, status_code=404)
    if t.status == "running":
        return JSONResponse({"detail": "Задача уже выполняется"}, status_code=409)
    t.status = "queued"
    await session.commit()
    return {"status": "queued"}


@router.post("/tasks/{task_id}/approve")
async def approve(
    task_id: int,
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    t = await session.get(AutoTask, task_id)
    if t is None or t.status != "review":
        return JSONResponse({"detail": "Задача не готова к подтверждению"}, status_code=400)
    t.status = "done"
    t.finished_at = datetime.now(UTC)
    await session.commit()
    return {"status": "ok", "deployed": False, "deploy_log": ""}


@router.post("/tasks/{task_id}/reject")
async def reject(
    task_id: int,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    t = await session.get(AutoTask, task_id)
    if t is None:
        return JSONResponse({"detail": "Not found"}, status_code=404)
    t.status = "rejected"
    await session.commit()
    return {"status": "ok"}


@router.delete("/tasks/{task_id}")
async def delete_task(
    task_id: int,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    t = await session.get(AutoTask, task_id)
    if t is None:
        return JSONResponse({"detail": "Not found"}, status_code=404)
    await session.delete(t)
    await session.commit()
    return {"status": "ok"}
