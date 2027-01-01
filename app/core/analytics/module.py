# app/core/analytics/module.py
#
# ``/api/analytics/*`` — веб-аналитика для админ-панели
# (порт app/api_analytics.py assistent-ai.ru).
#
# Эндпоинты (все — только суперадмин):
#   GET /api/analytics/summary?days=30
#   GET /api/analytics/timeseries?days=30
#   GET /api/analytics/sources?days=30
#   GET /api/analytics/campaigns?days=30
#   GET /api/analytics/pages?days=30
#   GET /api/analytics/landing?days=30
#   GET /api/analytics/geo?days=30
#   GET /api/analytics/tech?days=30
#   GET /api/analytics/live
#   GET /api/analytics/conversion?days=30
#   GET /api/analytics/export.csv?days=30
#
# Источники: aai_visits, aai_visit_sessions (пишет AnalyticsMiddleware),
# nc_users (регистрации/подтверждения), aai_profiles (Pro), aai_blog_posts,
# aai_promo_codes.

from __future__ import annotations

import csv
import io
import time
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy import distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from neurocad_dev.back.auth.models import User

from aai_core.deps import current_admin, session_dep
from aai_core.helpers import parse_date_range, ts_now
from aai_core.models import (
    BlogPost, ClientEvent, ClientProfile as Profile, PromoCode, Visit, VisitSession,
)

TITLE = "Веб-аналитика"
VERSION = "0.1.0"
DESCRIPTION = "Сбор визитов (UTM, источники, устройства, гео) и дашборд для админ-панели"
ICON = "chart"
UI_PATH = "/analytics"
MENU_SCREEN = True

router = APIRouter(prefix="/api/analytics", tags=["analytics"])


def _day_key(ts: int) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")


@router.get("/summary")
async def summary(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    ts_from, ts_to, days = parse_date_range(request)
    prev_from = ts_from - (ts_to - ts_from)

    base = (Visit.ts >= ts_from, Visit.ts < ts_to, Visit.device != "bot")
    prev_base = (Visit.ts >= prev_from, Visit.ts < ts_from, Visit.device != "bot")

    views = (await session.execute(select(func.count()).select_from(Visit).where(*base))).scalar() or 0
    views_prev = (await session.execute(select(func.count()).select_from(Visit).where(*prev_base))).scalar() or 0
    uniques = (await session.execute(select(func.count(distinct(Visit.ip_hash))).where(*base))).scalar() or 0
    sessions = (
        await session.execute(
            select(func.count()).select_from(VisitSession).where(
                VisitSession.started_at >= ts_from, VisitSession.started_at < ts_to
            )
        )
    ).scalar() or 0

    from_dt = datetime.fromtimestamp(ts_from, timezone.utc)
    to_dt = datetime.fromtimestamp(ts_to, timezone.utc)
    prev_dt = datetime.fromtimestamp(prev_from, timezone.utc)

    regs = (
        await session.execute(
            select(func.count()).select_from(User).where(User.created_at >= from_dt, User.created_at < to_dt)
        )
    ).scalar() or 0
    regs_prev = (
        await session.execute(
            select(func.count()).select_from(User).where(User.created_at >= prev_dt, User.created_at < from_dt)
        )
    ).scalar() or 0

    total_users = (await session.execute(select(func.count()).select_from(User))).scalar() or 0
    now = datetime.now(timezone.utc)
    pro_users = (
        await session.execute(
            select(func.count()).select_from(Profile).where(Profile.pro_until > now)
        )
    ).scalar() or 0
    active_7d = (
        await session.execute(
            select(func.count()).select_from(User).where(User.last_login_at > now - timedelta(days=7))
        )
    ).scalar() or 0
    verified = (
        await session.execute(select(func.count()).select_from(User).where(User.is_verified.is_(True)))
    ).scalar() or 0
    published_posts = (
        await session.execute(select(func.count()).select_from(BlogPost).where(BlogPost.status == "published"))
    ).scalar() or 0
    promos_left = (
        await session.execute(select(func.count()).select_from(PromoCode).where(PromoCode.is_used.is_(False)))
    ).scalar() or 0
    total_chats = (await session.execute(select(func.count()).select_from(ClientEvent))).scalar() or 0

    def growth(cur: int, prev: int) -> float | None:
        if prev <= 0:
            return None if cur == 0 else 100.0
        return round((cur - prev) / prev * 100, 1)

    conv = round(regs / uniques * 100, 2) if uniques else 0
    return {
        "range": {"days": days, "from": _day_key(ts_from), "to": _day_key(ts_to - 1)},
        "views": views,
        "views_prev": views_prev,
        "views_growth": growth(views, views_prev),
        "uniques": uniques,
        "sessions": sessions,
        "registrations": regs,
        "guests": 0,
        "registrations_prev": regs_prev,
        "regs_growth": growth(regs, regs_prev),
        "reg_conversion": conv,
        "cost_per_registration": None,
        "users": {
            "total": total_users,
            "pro": pro_users,
            "active_7d": active_7d,
            "verified": verified,
            "pro_share": round(pro_users / total_users * 100, 1) if total_users else 0,
        },
        "content": {"published_posts": published_posts, "chats": total_chats},
        "promos_left": promos_left,
    }


@router.get("/timeseries")
async def timeseries(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    ts_from, ts_to, _days = parse_date_range(request)
    day_bucket = func.strftime("%Y-%m-%d", Visit.ts, "unixepoch")
    rows = (
        await session.execute(
            select(day_bucket, func.count(), func.count(distinct(Visit.ip_hash)))
            .where(Visit.ts >= ts_from, Visit.ts < ts_to, Visit.device != "bot")
            .group_by(day_bucket)
        )
    ).all()
    by_day = {r[0]: (r[1], r[2]) for r in rows}

    reg_bucket = func.strftime("%Y-%m-%d", User.created_at)
    reg_rows = (
        await session.execute(
            select(reg_bucket, func.count())
            .where(
                User.created_at >= datetime.fromtimestamp(ts_from, timezone.utc),
                User.created_at < datetime.fromtimestamp(ts_to, timezone.utc),
            )
            .group_by(reg_bucket)
        )
    ).all()
    regs_by_day = {r[0]: r[1] for r in reg_rows}

    out = []
    cur = ts_from
    while cur < ts_to:
        key = _day_key(cur)
        v, u = by_day.get(key, (0, 0))
        out.append({"date": key, "views": v, "uniques": u, "registrations": regs_by_day.get(key, 0)})
        cur += 86400
    return out


@router.get("/sources")
async def sources(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    ts_from, ts_to, _ = parse_date_range(request)
    rows = (
        await session.execute(
            select(Visit.utm_source, func.count(), func.count(distinct(Visit.ip_hash)))
            .where(Visit.ts >= ts_from, Visit.ts < ts_to, Visit.device != "bot")
            .group_by(Visit.utm_source)
            .order_by(func.count().desc())
        )
    ).all()
    total = sum(r[1] for r in rows) or 1
    return [
        {"source": r[0] or "direct", "views": r[1], "uniques": r[2], "share": round(r[1] / total * 100, 1)}
        for r in rows
    ]


@router.get("/campaigns")
async def campaigns(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    ts_from, ts_to, _ = parse_date_range(request)
    rows = (
        await session.execute(
            select(Visit.utm_campaign, Visit.utm_source, func.count(), func.count(distinct(Visit.ip_hash)))
            .where(
                Visit.ts >= ts_from, Visit.ts < ts_to,
                Visit.utm_campaign != "", Visit.device != "bot",
            )
            .group_by(Visit.utm_campaign, Visit.utm_source)
            .order_by(func.count().desc())
            .limit(50)
        )
    ).all()
    return [{"campaign": r[0], "source": r[1], "views": r[2], "uniques": r[3]} for r in rows]


@router.get("/pages")
async def pages(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    ts_from, ts_to, _ = parse_date_range(request)
    rows = (
        await session.execute(
            select(
                Visit.path, func.count(), func.count(distinct(Visit.ip_hash)),
                func.avg(Visit.duration_ms),
            )
            .where(Visit.ts >= ts_from, Visit.ts < ts_to, Visit.device != "bot")
            .group_by(Visit.path)
            .order_by(func.count().desc())
            .limit(50)
        )
    ).all()
    return [{"path": r[0], "views": r[1], "uniques": r[2], "avg_ms": int(r[3] or 0)} for r in rows]


@router.get("/landing")
async def landing(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    ts_from, ts_to, _ = parse_date_range(request)
    rows = (
        await session.execute(
            select(VisitSession.landing, func.count(), func.sum(VisitSession.registered))
            .where(VisitSession.started_at >= ts_from, VisitSession.started_at < ts_to)
            .group_by(VisitSession.landing)
            .order_by(func.count().desc())
            .limit(30)
        )
    ).all()
    return [
        {
            "landing": r[0] or "/",
            "sessions": r[1],
            "registrations": r[2] or 0,
            "conversion": round((r[2] or 0) / r[1] * 100, 1) if r[1] else 0,
        }
        for r in rows
    ]


@router.get("/geo")
async def geo(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    ts_from, ts_to, _ = parse_date_range(request)
    country = (
        await session.execute(
            select(Visit.country, func.count())
            .where(Visit.ts >= ts_from, Visit.ts < ts_to, Visit.device != "bot")
            .group_by(Visit.country).order_by(func.count().desc()).limit(20)
        )
    ).all()
    city = (
        await session.execute(
            select(Visit.city, func.count())
            .where(
                Visit.ts >= ts_from, Visit.ts < ts_to,
                Visit.device != "bot", Visit.city != "",
            )
            .group_by(Visit.city).order_by(func.count().desc()).limit(20)
        )
    ).all()
    return {
        "countries": [{"name": r[0] or "неизвестно", "views": r[1]} for r in country],
        "cities": [{"name": r[0], "views": r[1]} for r in city],
    }


@router.get("/tech")
async def tech(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    ts_from, ts_to, _ = parse_date_range(request)
    base = (Visit.ts >= ts_from, Visit.ts < ts_to, Visit.device != "bot")

    async def group(col):
        rows = (
            await session.execute(
                select(col, func.count()).where(*base).group_by(col).order_by(func.count().desc()).limit(10)
            )
        ).all()
        return [{"name": r[0] or "?", "views": r[1]} for r in rows]

    return {
        "devices": await group(Visit.device),
        "browsers": await group(Visit.browser),
        "os": await group(Visit.os),
    }


@router.get("/live")
async def live(
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    since = ts_now() - 3600
    rows = (
        await session.execute(
            select(Visit).where(Visit.ts >= since, Visit.device != "bot").order_by(Visit.ts.desc()).limit(100)
        )
    ).scalars().all()
    sessions = {r.session_id for r in rows}
    return {
        "visitors": len(sessions),
        "events": [
            {"path": r.path, "source": r.utm_source, "city": r.city, "device": r.device, "ts": r.ts}
            for r in rows[:30]
        ],
    }


@router.get("/conversion")
async def conversion(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    ts_from, ts_to, _ = parse_date_range(request)
    from_dt = datetime.fromtimestamp(ts_from, timezone.utc)
    to_dt = datetime.fromtimestamp(ts_to, timezone.utc)
    sessions = (
        await session.execute(
            select(func.count()).select_from(VisitSession).where(
                VisitSession.started_at >= ts_from, VisitSession.started_at < ts_to
            )
        )
    ).scalar() or 0
    regs = (
        await session.execute(
            select(func.count()).select_from(User).where(User.created_at >= from_dt, User.created_at < to_dt)
        )
    ).scalar() or 0
    verified = (
        await session.execute(
            select(func.count()).select_from(User).where(
                User.is_verified.is_(True), User.created_at >= from_dt, User.created_at < to_dt
            )
        )
    ).scalar() or 0
    paid = (
        await session.execute(
            select(func.count(distinct(ClientEvent.user_id))).where(
                ClientEvent.ts >= ts_from, ClientEvent.ts < ts_to,
                ClientEvent.kind.in_(["promo", "pro"]),
            )
        )
    ).scalar() or 0
    steps = [
        {"key": "sessions", "label": "Визиты", "value": sessions},
        {"key": "registrations", "label": "Регистрации", "value": regs},
        {"key": "verified", "label": "Email подтверждён", "value": verified},
        {"key": "paid", "label": "Оплатили Pro", "value": paid},
    ]
    top = steps[0]["value"] or 1
    for s in steps:
        s["rate"] = round(s["value"] / top * 100, 1)
    return steps


@router.get("/export.csv")
async def export_csv(
    request: Request,
    session: AsyncSession = Depends(session_dep),  # noqa: B008
    _admin: User = Depends(current_admin),  # noqa: B008
):
    ts_from, ts_to, _ = parse_date_range(request)
    rows = (
        await session.execute(
            select(Visit).where(Visit.ts >= ts_from, Visit.ts < ts_to).order_by(Visit.ts.desc()).limit(20000)
        )
    ).scalars().all()
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow([
        "datetime", "path", "source", "utm_campaign", "referrer", "device",
        "browser", "os", "country", "city", "user_id", "session",
    ])
    for r in rows:
        w.writerow([
            datetime.fromtimestamp(r.ts, timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
            r.path, r.utm_source, r.utm_campaign, r.ref_host, r.device,
            r.browser, r.os, r.country, r.city, r.user_id or "", r.session_id,
        ])
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="visits.csv"'},
    )
