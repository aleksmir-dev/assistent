# app/core/neurocad_billing/models.py — экономика neurocad.ru: тарифы и цены токенов
#
# Версии по дате (effective_from): строка действует с указанной даты до
# следующей версии с большей датой. История = все версии (отдельного
# журнального «как было» не нужно: старая версия — её запись).
#
# Таблицы:
#   nc_billing_tariffs        — тарифы: base / payg / daily / month / partner
#   nc_billing_model_prices   — цены токенов моделей LLM (вход/выход/кэш/…)

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import DateTime, Float, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from neurocad_dev.db.base import Base

__all__ = ["Tariff", "ModelPrice", "TARIFFS"]


def _utcnow() -> datetime:
    return datetime.now(UTC)


#: Коды тарифов (фиксированный набор)
TARIFFS = ("base", "payg", "daily", "month", "partner")


class Tariff(Base):
    """Версия тарифа: период действия, стоимость за период, наценка."""

    __tablename__ = "nc_billing_tariffs"
    __table_args__ = (UniqueConstraint("code", "effective_from", name="uq_tariff_code_from"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    #: код: base | payg | daily | month | partner
    code: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    #: название: «Базовый», «Фактический», «Дневной», «Месячный», «Партнёр»
    title: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    #: период: none | usage | day | month
    period: Mapped[str] = mapped_column(String(16), nullable=False, default="none")
    #: стоимость за период, ₽ (0 — без абонплаты/бесплатно)
    price_rub: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    #: наценка к себестоимости токенов, % (100 = ×2); для payg
    markup_pct: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    #: дата начала действия версии
    effective_from: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)
    #: «сейчас» — активная версия (последняя по effective_from)
    is_active: Mapped[bool] = mapped_column(Integer, nullable=False, default=1)
    description: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)


class ModelPrice(Base):
    """Версия цены токенов модели: провайдер/модель/тип токенов, $ за 1M."""

    __tablename__ = "nc_billing_model_prices"
    __table_args__ = (
        UniqueConstraint(
            "provider", "model", "token_kind", "effective_from", name="uq_model_price_from"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    provider: Mapped[str] = mapped_column(String(32), nullable=False, default="deepseek")
    model: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    #: тип токенов: input | output | cache_read | cache_write
    token_kind: Mapped[str] = mapped_column(String(16), nullable=False, default="input")
    #: цена за 1M токенов, USD
    usd_per_1m: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    #: дата начала действия версии
    effective_from: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)
