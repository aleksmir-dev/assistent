# app/core/crm/module.py
#
# ``/api/crm/*`` — CRM: управление клиентами (порт app/api_crm.py).
#
# Все эндпоинты — только суперадмин. Профиль клиента (тариф/лимиты/CRM)
# живёт в ``aai_profiles`` (1:1 к ``nc_users``), события — в
# ``aai_client_events``, аудит — в ``aai_audit_log``.
#
#   GET    /api/crm/clients?q=&plan=&status=&source=&limit=&offset=
#   GET    /api/crm/clients/{user_id}
#   POST   /api/crm/clients/{user_id}/pro        {days}
#   POST   /api/crm/clients/{user_id}/block      {block}
#   POST   /api/crm/clients/{user_id}/verify
#   POST   /api/crm/clients/{user_id}/note       {note}
#   DELETE /api/crm/clients/{user_id}
#   POST   /api/crm/clients/{user_id}/restore
#   GET    /api/crm/chats?page=&per_page=&filter=&q=
#   GET    /api/crm/clients/{user_id}/chats/{chat_id}
#   POST   /api/crm/clients/{user_id}/chats/{chat_id}/edit
#   GET    /api/crm/events?limit=
#   GET    /api/crm/audit
#   GET    /api/crm/sources-breakdown
#   POST   /api/crm/clients/{user_id}/email

from __future__ import annotations

import json
import time
from datetime import UTC, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from neurocad_dev.back.auth.models import User

from aai_core.deps import current_admin, ensure_profile, session_dep
from aai_core.helpers import iso
from aai_core.models import AuditLog, Chat, ClientEvent, ClientProfile as Profile, PromoCode, Visit

TITLE = "CRM"
VERSION = "0.1.0"
DESCRIPTION = "Клиенты: тариф Pro, блокировка, заметки, события, чаты"
ICON = "users"
UI_PATH = "/crm"
MENU_SCREEN = True

router = APIRouter(prefix="/api/crm", tags=["crm"])


def _now() -> datetime:
    return datetime.now(UTC)


def _event(session: AsyncSession, user: User, kind: str, detail: str = "") -> None:
    session.add(ClientEvent(user_id=user.id, email=user.email, kind=kind, detail=detail[:500], ts=int(time.time())))


def _audit(session: AsyncSession, actor: User, action: str, target: str, detail: str = "") -> None:
    session.add(AuditLog(actor_email=actor.email, action=action, target=target, detail=detail, ts=int(time.time())))


_SOURCE_LABELS = {
    "direct": "Прямой заход",
    "internal": "Внутренняя навигация",
    "yandex_direct": "Яндекс.Директ",
    "organic": "Поиск",
    "vk": "ВКонтакте",
    "telegram": "Telegram",
}


def _source_display(src: str) -> str:
    if not src:
        return "—"
    return _SOURCE_LABELS.get(src, src)


def _pro_active(profile: Profile | None) -> bool:
    if profile is None or profile.pro_until is None:
        return False
    until = profile.pro_until
    if until.tzinfo is None:
        until = until.replace(tzinfo=UTC)
    return until > _now()


def _client_row(user: User, profile: Profile | None, chats_count: int = 0, last_chat_ts: int | None = None,
                messages_count: int = 0, geo: dict | None = None) -> dict:
    now = _now()
    is_pro = _pro_active(profile)
    until = profile.pro_until if profile else None
    if until is not None and until.tzinfo is None:
        until = until.replace(tzinfo=UTC)
    return {
        "id": user.id,
        "is_deleted": bool(profile.is_deleted) if profile else False,
        "email": user.email,
        "plan": "pro" if is_pro else "free",
        "pro_until": iso(until),
        "pro_days_left": max(0, (until - now).days) if is_pro and until else 0,
        "is_active": bool(user.is_active),
        "is_verified": bool(user.is_verified),
        "is_superuser": (user.role or "") == "admin",
        "messages_today": profile.messages_today if profile else 0,
        "messages": messages_count,
        "created_at": iso(user.created_at),
        "last_login_at": iso(user.last_login_at),
        "note": profile.note if profile else "",
        "signup_source": profile.signup_source if profile else "",
        "source_display": _source_display(profile.signup_source if profile else ""),
        "chats": chats_count,
        "last_chat_ts": last_chat_ts,
        "country": (geo or {}).get("country", ""),
        "city": (geo or {}).get("city", ""),
        "device": (geo or {}).get("device", ""),
        "first_path": (geo or {}).get("first_path", ""),
        "click_cost": (geo or {}).get("click_cost"),
        "click_cost_source": (geo or {}).get("click_cost_source", ""),
        "last_seen": (geo or {}).get("last_seen"),
    }


async def _geo_for(session: AsyncSession, user_id: int) -> dict:
    """Последний визит (устройство/город) и первый (источник/страница)."""
    first = (
        await session.execute(
            select(Visit).where(Visit.user_id == user_id).order_by(Visit.ts.asc()).limit(1)
        )
    ).scalars().first()
    last = (
        await session.execute(
            select(Visit).where(Visit.user_id == user_id).order_by(Visit.ts.desc()).limit(1)
        )
    ).scalars().first()
    out: dict = {}
    if first:
        out["first_path"] = first.path or ""
        out["country"] = first.country or ""
        out["city"] = first.city or ""
        out["device"] = first.device or ""
    if last:
        out["last_seen"] = last.ts
        if not out.get("city"):
            out["city"] = last.city or ""
            out["country"] = last.country or ""
        if not out.get("device"):
            out["device"] = last.device or ""
    return out


@router.get("/clients")
async def list_clients(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    q = (request.query_params.get("q") or "").strip().lower()
    plan = request.query_params.get("plan", "")  # free/pro
    status = request.query_params.get("status", "")  # active/blocked/unverified
    sort = request.query_params.get("sort", "id")
    order = request.query_params.get("order", "desc")
    try:
        limit = max(1, min(500, int(request.query_params.get("limit", "100"))))
        offset = max(0, int(request.query_params.get("offset", "0")))
    except ValueError:
        limit, offset = 100, 0
    show_deleted = request.query_params.get("deleted") == "1"

    users = (await session.execute(select(User).order_by(User.id.desc()))).scalars().all()
    profiles = {
        p.user_id: p for p in (await session.execute(select(Profile))).scalars().all()
    }
    chats_rows = (
        await session.execute(
            select(Chat.user_id, func.count(), func.max(Chat.updated_at)).where(Chat.is_deleted.is_(False)).group_by(Chat.user_id)
        )
    ).all()
    chats_map = {r[0]: (r[1], r[2]) for r in chats_rows}

    rows = []
    for u in users:
        p = profiles.get(u.id)
        is_pro = _pro_active(p)
        is_deleted = bool(p.is_deleted) if p else False
        if is_deleted != show_deleted:
            continue
        if q and q not in (u.email or "").lower() and q not in (p.note if p else "").lower():
            continue
        if plan == "pro" and not is_pro:
            continue
        if plan == "free" and is_pro:
            continue
        if status == "blocked" and u.is_active:
            continue
        if status == "active" and not u.is_active:
            continue
        if status == "unverified" and u.is_verified:
            continue
        cc, lc = chats_map.get(u.id, (0, None))
        rows.append(_client_row(u, p, cc, lc))

    # sorting: по id / created_at / last_login
    reverse = order != "asc"
    if sort in ("created_at", "last_login_at"):
        rows.sort(key=lambda r: r.get(sort) or "", reverse=reverse)
    else:
        rows.sort(key=lambda r: r["id"], reverse=reverse)

    total = len(rows)
    items = rows[offset: offset + limit]
    # stats по всему набору (без фильтров)
    all_pro = sum(1 for u in users if _pro_active(profiles.get(u.id)))
    all_users = len(users)
    all_blocked = sum(1 for u in users if not u.is_active)
    all_unverified = sum(1 for u in users if not u.is_verified)
    return {
        "items": items,
        "total": total,
        "stats": {
            "all": all_users,
            "pro": all_pro,
            "free": all_users - all_pro,
            "blocked": all_blocked,
            "unverified": all_unverified,
        },
    }


@router.get("/clients/{user_id}")
async def client_detail(
    user_id: int,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    u = await session.get(User, user_id)
    if u is None:
        return JSONResponse({"detail": "Not found"}, status_code=404)
    profile = await ensure_profile(session, u)

    chats = (
        await session.execute(select(Chat).where(Chat.user_id == user_id).order_by(Chat.updated_at.desc()).limit(50))
    ).scalars().all()
    events = (
        await session.execute(
            select(ClientEvent).where(ClientEvent.user_id == user_id).order_by(ClientEvent.ts.desc()).limit(100)
        )
    ).scalars().all()
    promos = (
        await session.execute(
            select(PromoCode).where(PromoCode.used_by_user_id == user_id).order_by(PromoCode.created_at.desc())
        )
    ).scalars().all()
    visits_cnt = (
        await session.execute(select(func.count()).select_from(Visit).where(Visit.user_id == user_id))
    ).scalar() or 0
    geo = await _geo_for(session, user_id)
    return {
        "client": _client_row(u, profile, len(chats), chats[0].updated_at if chats else None, geo=geo),
        "chats": [
            {"id": c.id, "title": c.title or "(без названия)", "created_at": c.created_at, "updated_at": c.updated_at}
            for c in chats
        ],
        "events": [
            {
                "kind": e.kind,
                "detail": e.detail,
                "ts": datetime.fromtimestamp(e.ts, timezone.utc).strftime("%d.%m.%Y %H:%M"),
            }
            for e in events
        ],
        "promos": [
            {
                "code": p.code,
                "days": p.days,
                "created_at": p.created_at.strftime("%d.%m.%Y") if p.created_at else "",
            }
            for p in promos
        ],
        "visits": visits_cnt,
        "signup_utm": profile.signup_utm or "",
    }


@router.get("/chats")
async def chats_feed(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    page = max(1, int(request.query_params.get("page", "1")))
    per_page = max(10, min(int(request.query_params.get("per_page", "50")), 200))
    filt = request.query_params.get("filter", "all")
    q_low = (request.query_params.get("q") or "").strip().lower()

    stmt = (
        select(Chat, User)
        .join(User, User.id == Chat.user_id)
        .where(Chat.is_deleted.is_(False))
        .order_by(Chat.updated_at.desc())
    )
    if filt == "unread":
        stmt = stmt.where(or_(Chat.viewed_by_admin_at.is_(None), Chat.viewed_by_admin_at == 0))
    elif filt == "new":
        cut = int((time.time() - 24 * 3600) * 1000)
        stmt = stmt.where(Chat.updated_at >= cut)
    rows = (await session.execute(stmt)).all()
    profiles = {p.user_id: p for p in (await session.execute(select(Profile))).scalars().all()}

    out = []
    for chat, user in rows:
        if q_low and q_low not in (chat.title or "").lower() and q_low not in (user.email or "").lower():
            continue
        msgs = 0
        try:
            d = json.loads(chat.data or "{}")
            msgs = len(d.get("messages") or [])
        except Exception:  # noqa: BLE001
            msgs = 0
        p = profiles.get(user.id)
        out.append({
            "chat_id": chat.id,
            "title": chat.title or "(без названия)",
            "user_id": user.id,
            "email": user.email,
            "is_guest": (user.email or "").startswith("guest_"),
            "plan": "pro" if _pro_active(p) else "free",
            "messages": msgs,
            "updated_at": chat.updated_at,
            "created_at": chat.created_at,
            "viewed": bool(chat.viewed_by_admin_at or 0),
            "note": p.note if p else "",
        })

    total = len(out)
    start = (page - 1) * per_page
    return {
        "items": out[start: start + per_page],
        "total": total,
        "page": page,
        "per_page": per_page,
        "pages": max(1, (total + per_page - 1) // per_page),
    }


@router.get("/clients/{user_id}/chats/{chat_id}")
async def admin_get_chat(
    user_id: int,
    chat_id: str,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    row = (
        await session.execute(select(Chat).where(Chat.id == chat_id, Chat.user_id == user_id))
    ).scalars().first()
    if row is None:
        return JSONResponse({"detail": "Not found"}, status_code=404)
    row.viewed_by_admin_at = int(time.time())
    await session.commit()
    try:
        return json.loads(row.data or "{}")
    except ValueError:
        return {"id": row.id, "title": row.title, "messages": []}


@router.post("/clients/{user_id}/chats/{chat_id}/edit")
async def admin_edit_chat(
    user_id: int,
    chat_id: str,
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    try:
        payload = await request.json()
    except Exception:  # noqa: BLE001
        return JSONResponse({"detail": "Пустой запрос"}, status_code=400)
    row = (
        await session.execute(select(Chat).where(Chat.id == chat_id, Chat.user_id == user_id))
    ).scalars().first()
    if row is None:
        return JSONResponse({"detail": "Not found"}, status_code=404)
    try:
        data = json.loads(row.data or "{}")
    except ValueError:
        data = {}
    if "title" in payload:
        row.title = str(payload["title"])[:255]
    if "messages" in payload and isinstance(payload["messages"], list):
        data["messages"] = payload["messages"]
    row.data = json.dumps(data, ensure_ascii=False, indent=2)
    await session.commit()
    return {"status": "ok"}


@router.post("/clients/{user_id}/pro")
async def grant_pro(
    user_id: int,
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    admin: User = Depends(current_admin),  # noqa: B008
):
    data = {}
    try:
        data = await request.json()
    except Exception:  # noqa: BLE001
        pass
    try:
        days = int(data.get("days", 30))
    except (TypeError, ValueError):
        days = 30
    days = max(-3650, min(3650, days))

    u = await session.get(User, user_id)
    if u is None:
        return JSONResponse({"detail": "Not found"}, status_code=404)
    p = await ensure_profile(session, u)
    now = _now()
    if days == 0:
        p.pro_until = None
        action = "pro_off"
        msg = "Подписка отключена"
    else:
        base = p.pro_until if (p.pro_until and _pro_active(p)) else now
        if base is not None and base.tzinfo is None:
            base = base.replace(tzinfo=UTC)
        p.pro_until = base + timedelta(days=days)
        action = "pro_on"
        msg = f"Pro продлён на {days} дней"
    p.plan = "pro" if p.pro_until else "free"
    _event(session, u, action, msg)
    _audit(session, admin, action, u.email, msg)
    await session.commit()
    return {"status": "ok", "message": msg, "pro_until": iso(p.pro_until)}


@router.post("/clients/{user_id}/block")
async def block_client(
    user_id: int,
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    admin: User = Depends(current_admin),  # noqa: B008
):
    data = {}
    try:
        data = await request.json()
    except Exception:  # noqa: BLE001
        pass
    block = bool(data.get("block", True))
    u = await session.get(User, user_id)
    if u is None:
        return JSONResponse({"detail": "Not found"}, status_code=404)
    if u.id == admin.id:
        return JSONResponse({"detail": "Нельзя заблокировать себя"}, status_code=400)
    if (u.role or "") == "admin":
        return JSONResponse({"detail": "Нельзя заблокировать администратора"}, status_code=400)
    u.is_active = not block
    msg = "Пользователь заблокирован" if block else "Пользователь разблокирован"
    _event(session, u, "block" if block else "unblock", msg)
    _audit(session, admin, "block" if block else "unblock", u.email, msg)
    await session.commit()
    return {"status": "ok", "message": msg}


@router.post("/clients/{user_id}/verify")
async def verify_client(
    user_id: int,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    admin: User = Depends(current_admin),  # noqa: B008
):
    u = await session.get(User, user_id)
    if u is None:
        return JSONResponse({"detail": "Not found"}, status_code=404)
    u.is_verified = True
    _event(session, u, "verify", "Email подтверждён вручную администратором")
    _audit(session, admin, "verify", u.email, "ручное подтверждение email")
    await session.commit()
    return {"status": "ok", "message": "Email подтверждён"}


@router.post("/clients/{user_id}/note")
async def save_note(
    user_id: int,
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    admin: User = Depends(current_admin),  # noqa: B008
):
    data = {}
    try:
        data = await request.json()
    except Exception:  # noqa: BLE001
        pass
    note = str(data.get("note") or "")[:4000]
    u = await session.get(User, user_id)
    if u is None:
        return JSONResponse({"detail": "Not found"}, status_code=404)
    p = await ensure_profile(session, u)
    p.note = note
    _audit(session, admin, "note", u.email, "обновлена заметка")
    await session.commit()
    return {"status": "ok"}


@router.delete("/clients/{user_id}")
async def delete_client(
    user_id: int,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    admin: User = Depends(current_admin),  # noqa: B008
):
    u = await session.get(User, user_id)
    if u is None:
        return JSONResponse({"detail": "Not found"}, status_code=404)
    if (u.role or "") == "admin" or u.id == admin.id:
        return JSONResponse({"detail": "Нельзя удалить администратора"}, status_code=400)
    p = await ensure_profile(session, u)
    p.is_deleted = True
    p.deleted_at = _now()
    u.is_active = False
    from sqlalchemy import update

    await session.execute(
        update(Chat).where(Chat.user_id == user_id).values(is_deleted=True, deleted_at=_now())
    )
    _event(session, u, "delete", "аккаунт скрыт (мягкое удаление)")
    _audit(session, admin, "soft_delete", u.email, "мягкое удаление, данные сохранены")
    await session.commit()
    return {"status": "ok", "message": f"Аккаунт {u.email} скрыт (можно восстановить)"}


@router.post("/clients/{user_id}/restore")
async def restore_client(
    user_id: int,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    admin: User = Depends(current_admin),  # noqa: B008
):
    u = await session.get(User, user_id)
    if u is None:
        return JSONResponse({"detail": "Not found"}, status_code=404)
    p = await ensure_profile(session, u)
    p.is_deleted = False
    p.deleted_at = None
    u.is_active = True
    from sqlalchemy import update

    await session.execute(
        update(Chat).where(Chat.user_id == user_id).values(is_deleted=False, deleted_at=None)
    )
    _event(session, u, "restore", "аккаунт восстановлен")
    _audit(session, admin, "restore", u.email, "восстановление аккаунта")
    await session.commit()
    return {"status": "ok", "message": f"Аккаунт {u.email} восстановлен"}


@router.get("/events")
async def global_events(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    try:
        limit = max(1, min(300, int(request.query_params.get("limit", "80"))))
    except ValueError:
        limit = 80
    rows = (
        await session.execute(select(ClientEvent).order_by(ClientEvent.ts.desc()).limit(limit))
    ).scalars().all()
    return [
        {
            "id": e.id,
            "email": e.email,
            "kind": e.kind,
            "detail": e.detail,
            "ts": e.ts,
            "time": datetime.fromtimestamp(e.ts, timezone.utc).strftime("%d.%m %H:%M"),
        }
        for e in rows
    ]


@router.get("/audit")
async def audit_log(
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    rows = (
        await session.execute(select(AuditLog).order_by(AuditLog.ts.desc()).limit(200))
    ).scalars().all()
    return [
        {
            "actor": a.actor_email,
            "action": a.action,
            "target": a.target,
            "detail": a.detail,
            "time": datetime.fromtimestamp(a.ts, timezone.utc).strftime("%d.%m.%Y %H:%M"),
        }
        for a in rows
    ]


@router.get("/sources-breakdown")
async def sources_breakdown(
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    rows = (
        await session.execute(
            select(Profile.signup_source, func.count())
            .group_by(Profile.signup_source)
            .order_by(func.count().desc())
        )
    ).all()
    return [{"source": _source_display(r[0]), "key": r[0] or "", "count": r[1]} for r in rows]


@router.post("/clients/{user_id}/email")
async def send_email_to_client(
    user_id: int,
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    admin: User = Depends(current_admin),  # noqa: B008
):
    u = await session.get(User, user_id)
    if u is None:
        return JSONResponse({"detail": "Клиент не найден"}, status_code=404)
    data = {}
    try:
        data = await request.json()
    except Exception:  # noqa: BLE001
        pass
    subject = str(data.get("subject") or "").strip()
    body = str(data.get("text") or "").strip()
    if not subject or not body:
        return JSONResponse({"detail": "Нужны тема и текст письма"}, status_code=400)
    if len(subject) > 200 or len(body) > 8000:
        return JSONResponse({"detail": "Слишком длинное письмо"}, status_code=400)

    import html as _html

    safe = _html.escape(body).replace("\n", "<br>")
    html_body = (
        "<!DOCTYPE html><html lang=\"ru\"><head><meta charset=\"utf-8\"></head>"
        "<body style=\"margin:0;padding:24px 12px;background:#f5f6f8;font-family:-apple-system,Segoe UI,Roboto,Arial,sans-serif;\">"
        "<table role=\"presentation\" width=\"100%\" cellpadding=\"0\" cellspacing=\"0\" style=\"max-width:520px;margin:0 auto;background:#fff;border-radius:14px;\">"
        "<tr><td style=\"padding:24px 26px 6px;\"><div style=\"font-size:17px;font-weight:700;color:#1a1a1a;\">Ассистент</div>"
        "<div style=\"font-size:13px;color:#8a8f99;\">new.assistent-ai.ru</div></td></tr>"
        "<tr><td style=\"padding:10px 26px 26px;font-size:15px;line-height:1.62;color:#2b2f36;\">"
        + safe
        + "<div style=\"margin-top:22px;padding-top:14px;border-top:1px solid #eef0f4;font-size:13px;color:#6b7280;\">С уважением,<br>команда Ассистент</div>"
        "</td></tr></table></body></html>"
    )

    # Отправка через SMTP из настроек библиотеки (AuthSettings), если он задан
    try:
        from neurocad_dev.back.mail.mailer import Mailer

        mailer = Mailer(admin_manager_settings(request))
        result = await mailer.send(u.email, subject, body, html_body)
        ok = bool(getattr(result, "ok", False)) if hasattr(result, "ok") else bool(result)
    except Exception as exc:  # noqa: BLE001
        print(f"[crm] письмо не отправлено: {exc}")
        ok = False

    if not ok:
        return JSONResponse({"detail": "Письмо не отправилось. Проверьте настройки SMTP."}, status_code=500)

    payload = json.dumps({"subject": subject[:200], "text": html_body[:8000], "from": "support", "to": u.email}, ensure_ascii=False)
    session.add(ClientEvent(user_id=u.id, email=u.email, kind="email", detail=payload, ts=int(time.time())))
    await session.commit()
    return {"status": "ok", "message": f"Письмо отправлено на {u.email}", "to": u.email}


def admin_manager_settings(request: Request):
    """AuthSettings приложения (для Mailer)."""
    return request.app.state.auth.settings
