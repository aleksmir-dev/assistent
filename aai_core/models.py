# aai_core/models.py
#
# Таблицы внешних модулей new.assistent-ai.ru.
#
# Префикс ``aai_`` — чтобы не пересекаться с таблицами библиотеки neurocad-dev
# (``nc_*``). Это обычные таблицы проекта: их создаёт ``Base.metadata.create_all``
# при старте (create_app) — модули регистрируют модели в общем Base.
#
# Модели повторяют предметную область assistent-ai.ru: пользовательские
# атрибуты (тариф, лимиты, заметки) живут не в ``nc_users``, а в отдельной
# таблице профиля ``aai_profiles``, привязанной к ``nc_users.id``.

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from neurocad_dev.db.base import Base
from neurocad_dev.db.types import BIGINT_COMPAT

__all__ = [
    "ClientProfile", "PromoCode", "Chat", "Visit", "VisitSession", "ClientEvent",
    "AuditLog", "BlogPost", "MarketingPlan", "MarketingTask", "IntegrationSettings",
    "Payment", "Subscription", "Receipt", "UsageLog", "AgentState", "AgentMessage",
    "SupportTicket", "Wallet", "WalletTransaction", "GuestUsage", "SatelliteSite",
    "Partner", "PartnerEarning", "PartnerPayout", "AutoTask", "MaxLoginCode", "MailMessage", "OwnerRequest", "DailyPlan", "KnowledgeChunk",
]


def _utcnow() -> datetime:
    return datetime.now(UTC)


class ClientProfile(Base):
    """Профиль клиента в терминах assistent-ai.ru (поверх nc_users).

    Тариф, лимиты, CRM-поля. ``user_id`` — id из ``nc_users``.
    """

    __tablename__ = "aai_profiles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BIGINT_COMPAT, ForeignKey("nc_users.id", ondelete="CASCADE"), unique=True, index=True, nullable=False
    )
    plan: Mapped[str] = mapped_column(String(16), default="free", nullable=False)  # free / pro
    pro_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    pro_period_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    auto_renew: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    messages_today: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_message_date: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    signup_source: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    signup_utm: Mapped[str] = mapped_column(Text, default="", nullable=False)
    referrer: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, index=True, nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (Index("ix_aai_profiles_referrer", "referrer"),)  # один индекс, без index=True выше


class PromoCode(Base):
    """Промокод = пополнение баланса на ``bonus_kopecks`` (1 код = 500 ₽).

    ``days`` оставлено для старых записей (не используется): сумму бонуса
    задаёт ``bonus_kopecks``.
    """

    __tablename__ = "aai_promo_codes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    days: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    bonus_kopecks: Mapped[int] = mapped_column(Integer, default=50000, nullable=False)
    is_used: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    used_by_user_id: Mapped[int | None] = mapped_column(BIGINT_COMPAT, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class Chat(Base):
    """Зеркало чатов из nc_chats для админ-панели (CRM/лента).

    Основной источник чатов — ``nc_chats`` (starter). Эта таблица позволяет
    показывать названия/время/принадлежность и метаданные без прямого SQL
    по таблице библиотеки.
    """

    __tablename__ = "aai_chats"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(BIGINT_COMPAT, index=True, nullable=False)
    title: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    created_at: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    updated_at: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    data: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, index=True, nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    viewed_by_admin_at: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class Visit(Base):
    __tablename__ = "aai_visits"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    session_id: Mapped[str] = mapped_column(String(64), index=True, default="", nullable=False)
    user_id: Mapped[int | None] = mapped_column(BIGINT_COMPAT, nullable=True, index=True)
    path: Mapped[str] = mapped_column(String(255), index=True, default="", nullable=False)
    referrer: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    ref_host: Mapped[str] = mapped_column(String(128), index=True, default="", nullable=False)
    utm_source: Mapped[str] = mapped_column(String(128), index=True, default="", nullable=False)
    utm_medium: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    utm_campaign: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    utm_term: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    utm_content: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    yclid: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    gclid: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    device: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    browser: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    os: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    country: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    city: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    ip_hash: Mapped[str] = mapped_column(String(64), index=True, default="", nullable=False)
    status: Mapped[int] = mapped_column(Integer, default=200, nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    __table_args__ = (
        Index("ix_aai_visits_ts_path", "ts", "path"),
        Index("ix_aai_visits_ts_ref", "ts", "ref_host"),
    )


class VisitSession(Base):
    __tablename__ = "aai_visit_sessions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    started_at: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    landing: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    ref_host: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    utm_source: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    utm_campaign: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    device: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    city: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    pageviews: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    registered: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    login: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    pro: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class ClientEvent(Base):
    __tablename__ = "aai_client_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(BIGINT_COMPAT, index=True, nullable=True)
    email: Mapped[str] = mapped_column(String(320), index=True, default="", nullable=False)
    kind: Mapped[str] = mapped_column(String(32), index=True, default="", nullable=False)
    detail: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    ts: Mapped[int] = mapped_column(Integer, index=True, nullable=False)


class AuditLog(Base):
    __tablename__ = "aai_audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    actor_email: Mapped[str] = mapped_column(String(320), default="", nullable=False)
    action: Mapped[str] = mapped_column(String(64), index=True, default="", nullable=False)
    target: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    detail: Mapped[str] = mapped_column(Text, default="", nullable=False)
    ts: Mapped[int] = mapped_column(Integer, index=True, nullable=False)


class BlogPost(Base):
    __tablename__ = "aai_blog_posts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    slug: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    title: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    keywords: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    body_md: Mapped[str] = mapped_column(Text, default="", nullable=False)
    status: Mapped[str] = mapped_column(String(16), index=True, default="draft", nullable=False)
    source: Mapped[str] = mapped_column(String(32), default="llm", nullable=False)
    topic: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    cover_emoji: Mapped[str] = mapped_column(String(16), default="📘", nullable=False)
    views: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MarketingPlan(Base):
    __tablename__ = "aai_marketing_plans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    goal: Mapped[str] = mapped_column(Text, default="", nullable=False)
    budget: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    template: Mapped[str] = mapped_column(String(64), default="", nullable=False)


class MarketingTask(Base):
    __tablename__ = "aai_marketing_tasks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    plan_id: Mapped[int] = mapped_column(Integer, ForeignKey("aai_marketing_plans.id", ondelete="CASCADE"), index=True, nullable=False)
    phase: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    title: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    channel: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    priority: Mapped[int] = mapped_column(Integer, default=2, nullable=False)
    est_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    done: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    result_note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    metric_leads: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    metric_cost: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    source: Mapped[str] = mapped_column(String(32), default="manual", nullable=False)


class IntegrationSettings(Base):
    __tablename__ = "aai_integrations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    service: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    config_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    secret_enc: Mapped[str] = mapped_column(Text, default="", nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_test_mode: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)


class Payment(Base):
    __tablename__ = "aai_payments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(BIGINT_COMPAT, index=True, nullable=True)
    email: Mapped[str] = mapped_column(String(320), index=True, default="", nullable=False)
    provider: Mapped[str] = mapped_column(String(32), index=True, default="", nullable=False)
    external_id: Mapped[str | None] = mapped_column(String(128), unique=True, index=True, nullable=True)
    amount: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    currency: Mapped[str] = mapped_column(String(8), default="RUB", nullable=False)
    status: Mapped[str] = mapped_column(String(16), index=True, default="pending", nullable=False)
    purpose: Mapped[str] = mapped_column(String(32), default="pro_subscription", nullable=False)
    days: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    is_test: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    raw_payload: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True, nullable=False)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Subscription(Base):
    __tablename__ = "aai_subscriptions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BIGINT_COMPAT, index=True, nullable=False)
    provider: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    payment_method_id: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(16), index=True, default="active", nullable=False)
    price: Mapped[int] = mapped_column(Integer, default=50000, nullable=False)
    period_days: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    next_charge_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    canceled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class Receipt(Base):
    __tablename__ = "aai_receipts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    payment_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("aai_payments.id", ondelete="SET NULL"), index=True, nullable=True)
    user_id: Mapped[int | None] = mapped_column(BIGINT_COMPAT, index=True, nullable=True)
    email: Mapped[str] = mapped_column(String(320), index=True, default="", nullable=False)
    amount: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    description: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    receipt_id: Mapped[str] = mapped_column(String(128), index=True, default="", nullable=False)
    receipt_url: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(16), index=True, default="pending", nullable=False)
    error: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class UsageLog(Base):
    __tablename__ = "aai_usage_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BIGINT_COMPAT, index=True, nullable=False)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True, nullable=False)
    model: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cache_read_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cache_write_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cost_kopecks: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    plan: Mapped[str] = mapped_column(String(16), default="free", nullable=False)


class AgentState(Base):
    __tablename__ = "aai_agent_state"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="idle", nullable=False)
    last_thought_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_action: Mapped[str] = mapped_column(Text, default="", nullable=False)
    spent_today: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    spent_total: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    spend_day: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    idle_ticks: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)


class AgentMessage(Base):
    __tablename__ = "aai_agent_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True, nullable=False)
    agent: Mapped[str] = mapped_column(String(32), index=True, default="director", nullable=False)
    kind: Mapped[str] = mapped_column(String(32), default="note", nullable=False)
    text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    task_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_read: Mapped[bool] = mapped_column(Boolean, default=False, index=True, nullable=False)


class SupportTicket(Base):
    __tablename__ = "aai_support_tickets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    from_user: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    author_label: Mapped[str] = mapped_column(String(320), default="", nullable=False)
    ts: Mapped[int] = mapped_column(Integer, index=True, nullable=False)


class Wallet(Base):
    __tablename__ = "aai_wallets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BIGINT_COMPAT, unique=True, index=True, nullable=False)
    balance_kopecks: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    topped_up_kopecks: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    spent_kopecks: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)


class WalletTransaction(Base):
    """Проводка журнала счёта (леdger ядра billing).

    ``amount_kopecks`` — сумма изменения баланса (плюс — начисление,
    минус — списание). ``ref_type`` / ``ref_id`` — ссылка на источник
    (``usage:123``, ``promo:CODE``, ``payment:45``): по ней начисление и
    списание идемпотентны. ``meta`` — JSON с подробностями проводки.
    """

    __tablename__ = "aai_wallet_transactions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BIGINT_COMPAT, index=True, nullable=False)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True, nullable=False)
    kind: Mapped[str] = mapped_column(String(16), index=True, default="topup", nullable=False)
    service: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    amount_kopecks: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    balance_after: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cost_kopecks: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    description: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    payment_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ref_type: Mapped[str] = mapped_column(String(16), index=True, default="", nullable=False)
    ref_id: Mapped[str] = mapped_column(String(64), index=True, default="", nullable=False)
    meta: Mapped[str] = mapped_column(Text, default="", nullable=False)


class GuestUsage(Base):
    """Учёт сообщений гостя в день (без регистрации)."""

    __tablename__ = "aai_guest_usage"

    guest_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    used: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    updated_at: Mapped[str] = mapped_column(String(32), default="", nullable=False)


class SatelliteSite(Base):
    __tablename__ = "aai_satellite_sites"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    domain: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    topic: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    title: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    http: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    articles: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    has_sitemap: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    has_robots: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    broken: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    visits: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    pageviews: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Partner(Base):
    __tablename__ = "aai_partners"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BIGINT_COMPAT, unique=True, index=True, nullable=False)
    code: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False)
    l1_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    l2_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    paid_kopecks: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    balance_kopecks: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    payout_details: Mapped[str] = mapped_column(Text, default="", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class PartnerEarning(Base):
    __tablename__ = "aai_partner_earnings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    partner_id: Mapped[int] = mapped_column(Integer, ForeignKey("aai_partners.id", ondelete="CASCADE"), index=True, nullable=False)
    client_user_id: Mapped[int | None] = mapped_column(BIGINT_COMPAT, index=True, nullable=True)
    payment_id: Mapped[int | None] = mapped_column(Integer, index=True, nullable=True)
    level: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    amount_kopecks: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    base_kopecks: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    percent: Mapped[int] = mapped_column(Integer, default=10, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="paid", nullable=False)


class PartnerPayout(Base):
    __tablename__ = "aai_partner_payouts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    partner_id: Mapped[int] = mapped_column(Integer, ForeignKey("aai_partners.id", ondelete="CASCADE"), index=True, nullable=False)
    amount_kopecks: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    details: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    comment: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AutoTask(Base):
    """Задача «Авторазвития» (AI-модуль): что и когда сделать с кодом."""

    __tablename__ = "aai_auto_tasks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    category: Mapped[str] = mapped_column(String(32), default="general", nullable=False)
    status: Mapped[str] = mapped_column(String(16), index=True, default="backlog", nullable=False)
    priority: Mapped[int] = mapped_column(Integer, default=2, nullable=False)
    source: Mapped[str] = mapped_column(String(32), default="admin", nullable=False)
    branch: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    diff_stat: Mapped[str] = mapped_column(Text, default="", nullable=False)
    log: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MaxLoginCode(Base):
    """Одноразовый код входа через MAX (привязка чата бота к аккаунту)."""

    __tablename__ = "aai_max_login_codes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    user_id: Mapped[int | None] = mapped_column(BIGINT_COMPAT, nullable=True)
    used: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class MailMessage(Base):
    """Входящее письмо, обработанное почтовым агентом."""

    __tablename__ = "aai_mail_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    imap_id: Mapped[str] = mapped_column(String(64), index=True, default="", nullable=False)
    from_addr: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    subject: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    body: Mapped[str] = mapped_column(Text, default="", nullable=False)
    kind: Mapped[str] = mapped_column(String(32), index=True, default="other", nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    processed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True, nullable=False)


class OwnerRequest(Base):
    """Запрос к владельцу от агента (ключи, согласование, проверка работы)."""

    __tablename__ = "aai_owner_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True, nullable=False)
    from_agent: Mapped[str] = mapped_column(String(32), default="director", nullable=False)
    kind: Mapped[str] = mapped_column(String(32), default="info", nullable=False)
    title: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    body: Mapped[str] = mapped_column(Text, default="", nullable=False)
    answer: Mapped[str] = mapped_column(Text, default="", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="open", nullable=False)
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class DailyPlan(Base):
    """План директора на день: гипотеза → задачи → проверка результата."""

    __tablename__ = "aai_daily_plans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    day: Mapped[str] = mapped_column(String(16), index=True, nullable=False)
    diagnosis: Mapped[str] = mapped_column(Text, default="", nullable=False)
    goal_md: Mapped[str] = mapped_column(Text, default="", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    result_md: Mapped[str] = mapped_column(Text, default="", nullable=False)
    tasks_total: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    tasks_done: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class KnowledgeChunk(Base):
    """Фрагмент базы знаний агента-чата (индекс статей блога)."""

    __tablename__ = "aai_kb_chunks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String(32), index=True, default="blog", nullable=False)
    ref_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ref_slug: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    title: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    chunk_index: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    terms: Mapped[str] = mapped_column(Text, default="", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)
