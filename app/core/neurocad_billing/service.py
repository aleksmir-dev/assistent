# app/core/neurocad_billing/service.py — тарифы neurocad.ru: выбор, расчёт, списание
#
# Модель (neurocad.ru):
#   base    «Базовый»     — тариф не активирован → запрос к LLM ЗАПРЕЩЁН
#   payg    «Фактический» — системный ключ: платишь за токены + наценку (без абонплаты)
#   daily   «Дневной»     — свой ключ: 50 ₽/день
#   month   «Месячный»    — свой ключ: 500 ₽/мес
#   partner «Партнёр»     — бесплатно (напр. Елена)
#
# Цены токенов и тарифы — версионные (effective_from): расчёт на дату ответа.
# Списание — через billing_core.ledger (billing_core.spend/credit/balance).

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from billing_core import ledger
from billing_core.models import ClientProfile, UsageLog

from .models import ModelPrice, Tariff

#: код тарифа по умолчанию (тариф не активирован)
DEFAULT_TARIFF = "base"

#: период списания для каждого тарифа: (единица, ref-ключ)
_PERIOD = {
    "month": ("month", "sub:%Y-%m"),
    "daily": ("day", "sub:%Y-%m-%d"),
}


def _now(now: datetime | None = None) -> datetime:
    return now or datetime.now(UTC)


def _days_in_month(year: int, month: int) -> int:
    """Число дней в месяце (календарь, вкл. високосные)."""
    import calendar as _cal

    return _cal.monthrange(year, month)[1]


def _add_period(dt: datetime, code: str, anchor_day: int | None = None) -> datetime:
    """Окончание периода подписки ``code`` от ``dt`` (UTC, до минут).

    * ``daily`` — +1 день;
    * ``month`` — +1 календарный месяц с «клиппингом» дня: если якорный день
      (``anchor_day``, по умолчанию день ``dt``) больше числа дней в месяце —
      берётся последний день (31 окт → 30 ноя → 30 дек → 30 янв → 28 фев →
      28 мар → 28 апр; день «не перепрыгивает»).
    """
    base = dt.astimezone(UTC) if dt.tzinfo else dt.replace(tzinfo=UTC)
    if code == "daily":
        return (base + timedelta(days=1)).replace(second=0, microsecond=0)
    # month: день = min(текущий день, число дней в следующем месяце) —
    # «не перепрыгивает»: 31 окт → 30 ноя → 30 дек → 30 янв → 28 фев →
    # 28 мар → 28 апр (после 28 дня так и остаётся 28, вверх не возвращается).
    y, m = base.year, base.month + 1
    if m > 12:
        y, m = y + 1, 1
    day = min(base.day, _days_in_month(y, m))
    return base.replace(year=y, month=m, day=day, second=0, microsecond=0)


def _naive(dt: datetime) -> datetime:
    return dt.astimezone(UTC).replace(tzinfo=None) if dt.tzinfo else dt


# ---------------------------------------------------------------------------
# Тарифы (версии по дате)
# ---------------------------------------------------------------------------

async def _tariff_version(session: AsyncSession, code: str, on: datetime) -> Tariff | None:
    """Версия тарифа ``code``, действующая на дату ``on`` (последняя с effective_from <= on)."""
    t = _naive(on)
    row = (
        await session.execute(
            select(Tariff)
            .where(Tariff.code == code, Tariff.effective_from <= t, Tariff.is_active.is_(True))
            .order_by(Tariff.effective_from.desc())
            .limit(1)
        )
    ).scalars().first()
    if row is not None:
        return row
    # нет версии на дату — берём самую раннюю (действует с начала)
    return (
        await session.execute(
            select(Tariff).where(Tariff.code == code).order_by(Tariff.effective_from.asc()).limit(1)
        )
    ).scalars().first()


#: коды тарифов neurocad.ru
_TARIFF_CODES = ("base", "payg", "daily", "month", "partner")


async def tariff_code(session: AsyncSession, user_id: int) -> str:
    """Код тарифа пользователя (billing_profiles.plan) — по умолчанию ``base``.

    Легаси/неизвестные значения (``free``, пусто, …) → ``base`` («Базовый»):
    по умолчанию у всех «Базовый», пока пользователь сам не сменит тариф
    (или система не сменит лениво: свой ключ → «Дневной»).
    """
    prof = (
        await session.execute(select(ClientProfile).where(ClientProfile.user_id == int(user_id)))
    ).scalars().first()
    code = str(getattr(prof, "plan", "") or "").strip().lower() if prof is not None else ""
    return code if code in _TARIFF_CODES else DEFAULT_TARIFF


async def set_tariff_code(session: AsyncSession, user_id: int, code: str) -> None:
    """Установить тариф пользователю (billing_profiles.plan)."""
    prof = (
        await session.execute(select(ClientProfile).where(ClientProfile.user_id == int(user_id)))
    ).scalars().first()
    if prof is None:
        prof = ClientProfile(user_id=int(user_id), plan=code, pro_until=None, pro_period_start=None)
        session.add(prof)
    else:
        old_plan = str(prof.plan or "").strip().lower()
        prof.plan = code
        if old_plan != code:
            # смена тарифа → прежняя подписка (until/start) больше не действует
            prof.pro_until = None
            prof.pro_period_start = None
    await session.commit()


async def tariff_for_user(session: AsyncSession, user_id: int, on: datetime | None = None) -> dict[str, Any]:
    """Тариф пользователя на дату: код + версия (цена, период, наценка).

    Для daily/month отдаём ``until`` — дату-время окончания действия подписки
    (UTC, до минут) и ``active`` (действует ли сейчас); ``started_at`` — начало
    текущего периода.
    """
    code = await tariff_code(session, user_id)
    when = _now(on)
    ver = await _tariff_version(session, code, when)
    out: dict[str, Any] = {"code": code, "tariff": _tariff_dict(ver) if ver is not None else None}
    if code in _PERIOD:
        try:
            prof = (
                await session.execute(select(ClientProfile).where(ClientProfile.user_id == int(user_id)))
            ).scalars().first()
            until = getattr(prof, "pro_until", None) if prof is not None else None
            start = getattr(prof, "pro_period_start", None) if prof is not None else None
            out["until"] = _iso_minute(until) if until is not None else None
            out["started_at"] = _iso_minute(start) if start is not None else None
            out["active"] = bool(until is not None and _aware(until) > when)
        except Exception:  # noqa: BLE001
            out["until"] = None
            out["started_at"] = None
            out["active"] = False
    else:
        out["until"] = None
        out["active"] = True
    return out


def _aware(dt: datetime) -> datetime:
    """Дату из БД (naive UTC) → aware UTC."""
    if dt is None:
        return datetime.min.replace(tzinfo=UTC)
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _iso_minute(dt: datetime) -> str:
    """ISO-строка до минут (YYYY-MM-DDTHH:MM)."""
    d = _aware(dt).astimezone(UTC)
    return d.strftime("%Y-%m-%dT%H:%M")


def _tariff_dict(t: Tariff | None) -> dict[str, Any] | None:
    if t is None:
        return None
    return {
        "code": t.code,
        "title": t.title,
        "period": t.period,
        "price_rub": int(t.price_rub or 0),
        # markup_pct — внутреннее (коммерческая тайна), в публичный ответ не отдаём
        "effective_from": _naive(t.effective_from).isoformat(),
    }


# ---------------------------------------------------------------------------
# Цены токенов (версии по дате)
# ---------------------------------------------------------------------------

async def token_prices_public(session: AsyncSession) -> list[dict[str, Any]]:
    """Цены токенов для СИСТЕМНОГО ключа (тариф «Фактический»), ₽ за 1 млн токенов.

    Публично, без раскрытия провайдера/модели: один столбец. Берём цены
    модели системного ключа (по умолчанию deepseek-flash) и применяем наценку
    тарифа payg — итоговая цена для пользователя (сама наценка не раскрывается).
    """
    when = _now()
    model = ""
    try:
        from sqlalchemy import text as _text

        row = (
            await session.execute(
                _text("SELECT value FROM nc_settings WHERE nav_id=0 AND key='llm.model'")
            )
        ).first()
        model = str(row[0] or "").strip() if row is not None else ""
    except Exception:  # noqa: BLE001
        model = ""
    if not model:
        model = "deepseek-flash"
    prices = await model_prices(session, "deepseek", model, when)
    if not prices:
        prices = await model_prices(session, "deepseek", "deepseek-flash", when)
    if not prices:
        prices = await model_prices(session, "deepseek", "deepseek-chat", when)
    ver = await _tariff_version(session, "payg", when)
    markup = float(ver.markup_pct or 0) if ver is not None else 0.0
    rate = await _usd_rate(session)
    k = (1.0 + markup / 100.0) * rate  # себестоимость ($/1M) → цена пользователю (₽/1M)
    labels = {
        "input": "Входные токены",
        "output": "Выходные токены",
        "cache_read": "Выходные токены (кэш)",
    }
    out: list[dict[str, Any]] = []
    for kind in ("input", "output", "cache_read"):
        usd = float(prices.get(kind) or 0.0)
        if usd <= 0 and kind not in ("input", "output"):
            continue
        out.append(
            {
                "kind": kind,
                "label": labels[kind],
                "rub_per_1m": round(usd * k, 2),
            }
        )
    return out


async def model_prices(session: AsyncSession, provider: str, model: str, on: datetime) -> dict[str, float]:
    """Цены токенов модели на дату: ``{token_kind: usd_per_1m}``.

    Берём последнюю версию каждого ``token_kind`` с effective_from <= on.
    """
    t = _naive(on)
    rows = (
        await session.execute(
            select(ModelPrice)
            .where(ModelPrice.provider == provider, ModelPrice.model == model, ModelPrice.effective_from <= t)
            .order_by(ModelPrice.token_kind, ModelPrice.effective_from.asc())
        )
    ).scalars().all()
    out: dict[str, float] = {}
    for r in rows:
        out[r.token_kind] = float(r.usd_per_1m or 0)
    return out


def _tokens(usage: dict[str, Any]) -> dict[str, int]:
    """Достать токены (и юниты поиска/голоса) из usage (Anthropic/OpenAI-подобного).

    Помимо токенов:
    * ``search_calls`` — число вызовов веб-поиска (OpenAI web_search / DeepSeek web);
    * ``asr_seconds`` — длительность распознавания речи (сек, голос ASR);
    * ``tts_chars`` — символы синтеза речи (голос TTS).
    """
    inp = int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
    out = int(usage.get("output_tokens") or usage.get("completion_tokens") or 0)
    cache_read = int(usage.get("cache_read_input_tokens") or usage.get("cache_read") or 0)
    cache_write = int(usage.get("cache_creation_input_tokens") or usage.get("cache_write") or 0)
    res = {"input": inp, "output": out, "cache_read": cache_read, "cache_write": cache_write}
    thinking_tokens = int(usage.get("thinking_tokens") or 0)
    if thinking_tokens > 0:
        # разбивка output_tokens («Думать») — в лог, отдельно НЕ тарифицируется
        res["thinking"] = thinking_tokens
    search_calls = int(usage.get("search_calls") or 0)
    asr_seconds = int(round(float(usage.get("asr_seconds") or 0)))
    tts_chars = int(usage.get("tts_chars") or 0)
    if search_calls > 0:
        res["search_call"] = search_calls
    if asr_seconds > 0:
        res["asr_second"] = asr_seconds
    if tts_chars > 0:
        res["tts_char"] = tts_chars
    return res


# ---------------------------------------------------------------------------
# Право на LLM и списание
# ---------------------------------------------------------------------------

#: «Юнитные» строки цен (не токены): цена за 1 единицу (вызов/сек/символ), НЕ за 1M.
_UNIT_KINDS = ("search_call", "asr_second", "tts_char")


def _usage_cost_usd(tokens: dict[str, int], prices: dict[str, float]) -> float:
    """Стоимость расхода в USD по ценам на дату.

    Токены — ``usd_per_1m`` за 1M; юниты поиска/голоса хранятся так же в
    ``usd_per_1m``, но как «цена × 1M за 1 единицу» — деление на 1e6 даёт цену
    единицы (напр. ``search_call = 0.01`` → 10000.0 в таблице → 0.01 USD/вызов).
    """
    total = 0.0
    for kind, count in tokens.items():
        if not count:
            continue
        if kind == "thinking":
            # thinking-токены входят в output_tokens — не дублируем
            continue
        if kind in _UNIT_KINDS:
            price = prices.get(kind) or 0.0
            total += count * price / 1_000_000.0
            continue
        price = prices.get(kind) or prices.get("input") or 0.0
        total += count * price / 1_000_000.0
    return total


async def usage_price_rub(
    session: AsyncSession,
    *,
    user_id: int,
    provider: str,
    model: str,
    usage: dict[str, Any],
    on: datetime | None = None,
) -> dict[str, Any]:
    """Посчитать стоимость ответа LLM в ₽ по тарифу пользователя (на дату).

    Возвращает: ``{"tariff", "usd", "rub", "markup_pct", "tokens"}``.
    """
    when = _now(on)
    code = await tariff_code(session, user_id)
    ver = await _tariff_version(session, code, when)
    markup = int(ver.markup_pct or 0) if ver is not None else 0
    tokens = _tokens(usage)
    prices = await model_prices(session, provider, model, when)
    # юнит-цены поиска/голоса (хранятся с model == token_kind)
    for _uk in ("search_call", "asr_second", "tts_char"):
        if tokens.get(_uk):
            _up = await model_prices(session, provider or "openai", _uk, when)
            if _up.get(_uk):
                prices[_uk] = _up[_uk]
    usd = _usage_cost_usd(tokens, prices)
    # курс: из настройки usd_to_rub (или дефолт 95)
    rate = await _usd_rate(session)
    rub = usd * rate * (1 + markup / 100.0)
    return {
        "tariff": code,
        "tokens": tokens,
        "usd": round(usd, 6),
        "rub": round(rub, 2),
        "markup_pct": markup,
    }


async def _usd_rate(session: AsyncSession) -> float:
    """Курс USD→₽ (настройка ``usd_to_rub``); по умолчанию 95."""
    try:
        from sqlalchemy import text as _text

        row = (
            await session.execute(
                _text("SELECT value FROM nc_settings WHERE nav_id=0 AND key='module.billing.usd_to_rub'")
            )
        ).first()
        if row and str(row[0]).strip():
            return float(str(row[0]).replace(",", "."))
    except Exception:  # noqa: BLE001
        pass
    return 95.0


def _rub_text(kopecks: int) -> str:
    """Сумма в рублях без лишних нулей: 50 ₽, 12.5 ₽, 0.35 ₽."""
    return f"{kopecks / 100:g} ₽"


async def _paid_for(session: AsyncSession, user_id: int, code: str, when: datetime) -> tuple[bool, int]:
    """Оплачен ли период тарифа ``code`` ПОЛНОСТЬЮ. → (оплачено, цена_кп)."""
    ver = await _tariff_version(session, code, when)
    price_kop = int(ver.price_rub or 0) * 100 if ver is not None else 0
    ref = when.strftime(_PERIOD[code][1])
    if price_kop <= 0:
        return False, 0
    try:
        from sqlalchemy import text as _text

        row = (
            await session.execute(
                _text(
                    "SELECT amount_kopecks FROM billing_count_transactions "
                    "WHERE user_id = :u AND ref_type = 'sub' AND ref_id = :r "
                    "ORDER BY id DESC LIMIT 1"
                ),
                {"u": int(user_id), "r": ref},
            )
        ).first()
    except Exception:  # noqa: BLE001
        row = None
    if row is None:
        return False, price_kop
    paid_kop = abs(int(row[0] or 0))
    return paid_kop >= price_kop, price_kop


async def ensure_subscription(
    session: AsyncSession, user_id: int, code: str, *, on: datetime | None = None
) -> tuple[bool, str, datetime | None]:
    """ЛЕНИВАЯ активация подписки daily/month при запросе.

    * подписка ещё действует (``pro_until`` > now) → не списываем, (True, "", until);
    * истекла/не активирована → списываем ОДИН период ОТ NOW (момент запроса):
      ``pro_period_start = now``, ``pro_until = _add_period(now, code)`` (для month
      — календарный месяц с клиппингом дня: 31 → 30/28);
    * не хватает баланса → (False, причина, None).

    Никакого фонового списания: нет запросов — нет снятия.
    """
    when = _now(on)
    if code not in _PERIOD:
        return True, "", None
    ver = await _tariff_version(session, code, when)
    price_kop = int(ver.price_rub or 0) * 100 if ver is not None else 0
    if price_kop <= 0:
        return False, "Тариф недоступен.", None
    prof = (
        await session.execute(select(ClientProfile).where(ClientProfile.user_id == int(user_id)))
    ).scalars().first()
    until = getattr(prof, "pro_until", None) if prof is not None else None
    if until is not None and _aware(until) > when:
        return True, "", _aware(until)
    # истекла / не активна → лениво списываем период от now
    bal = await ledger.balance(session, int(user_id))
    if bal < price_kop:
        period_word = "в день" if code == "daily" else "в месяц"
        need = max(0, price_kop - bal)
        return False, (
            f"На личном счёте не хватает денег для активации тарифа «{_tariff_title(code)}» "
            f"({_rub_text(price_kop)} {period_word}, не хватает {_rub_text(need)}) — пополните счёт."
        ), None
    new_until = _add_period(when, code)
    ref_id = f"sub:lazy:{int(when.timestamp())}"
    tx = await ledger.spend(
        session,
        int(user_id),
        price_kop,
        kind="charge",
        service="subscription",
        description=f"Абонплата «{_tariff_title(code)}» до {new_until.strftime('%d.%m.%Y %H:%M')}",
        ref_type="sub",
        ref_id=ref_id,
    )
    if prof is None:
        prof = ClientProfile(user_id=int(user_id), plan=code)
        session.add(prof)
    prof.pro_period_start = when
    prof.pro_until = new_until
    await session.commit()
    _ = tx
    return True, "", new_until


async def can_use_llm(session: AsyncSession, user_id: int, *, on: datetime | None = None) -> tuple[bool, str]:
    """Можно ли пользователю обращаться к LLM на его тарифе.

    * ``base`` — тариф не активирован → нельзя: выберите тариф и пополните счёт;
    * ``payg`` (системный ключ, оплата по факту) — нельзя при нулевом балансе;
    * ``daily`` / ``month`` (свой ключ, абонплата) — только если абонплата за
      текущий период уплачена полностью; иначе — сколько не хватает;
    * ``partner`` — можно (бесплатно, выдаёт админ).
    """
    when = _now(on)
    # суперадмин (и админ) не блокируется тарифом — у него доступ всегда
    try:
        from neurocad_dev.back.auth.models import User as _User
        u = await session.get(_User, int(user_id))
        if u is not None and (str(getattr(u, "role", "") or "") == "admin" or getattr(u, "is_superadmin", False)):
            return True, ""
    except Exception:  # noqa: BLE001
        pass
    code = await tariff_code(session, user_id)
    bal = await ledger.balance(session, int(user_id))
    if code == "base":
        return False, "Тариф не активирован. Выберите тариф в «Личном счёте» и пополните счёт."
    if code == "payg":
        # «Фактический» — оплата токенов системного ключа по факту: нужен баланс.
        # Но если пользователь выбрал СВОЙ ключ (модуль «LLM») — с него ничего не
        # списывается, и баланс для payg не требуется.
        try:
            if await _user_has_own_llm_key(session, int(user_id)):
                return True, ""
        except Exception:  # noqa: BLE001
            pass
        if bal <= 0:
            return False, "На тарифе «Фактический» нужен положительный баланс — пополните личный счёт."
        return True, ""
    if code in _PERIOD:
        ok, reason, _until = await ensure_subscription(session, int(user_id), code, on=when)
        return ok, reason
    return True, ""


def _tariff_title(code: str) -> str:
    return {"base": "Базовый", "payg": "Фактический", "daily": "Дневной", "month": "Месячный", "partner": "Партнёр"}.get(
        code, code
    )


async def _has_tx(session: AsyncSession, user_id: int, ref_id: str) -> bool:
    try:
        from sqlalchemy import text as _text

        row = (
            await session.execute(
                _text("SELECT 1 FROM billing_count_transactions WHERE user_id = :u AND ref_id = :r LIMIT 1"),
                {"u": int(user_id), "r": ref_id},
            )
        ).first()
        return row is not None
    except Exception:  # noqa: BLE001
        return False


async def _user_has_own_llm_key(session: AsyncSession, user_id: int) -> bool:
    """Есть ли у пользователя свой ключ LLM (экземпляр модуля «LLM» с api_key)."""
    try:
        from sqlalchemy import text as _text

        row = (
            await session.execute(
                _text(
                    "SELECT 1 FROM nc_llm_settings WHERE user_id = :u AND nav_id > 0 "
                    "AND api_key_enc <> '' AND COALESCE(use_system, 0) = 1 LIMIT 1"
                ),
                {"u": int(user_id)},
            )
        ).first()
        return row is not None
    except Exception:  # noqa: BLE001 — таблицы нет → системный ключ
        return False


async def charge_usage(
    session: AsyncSession,
    *,
    user_id: int,
    provider: str,
    model: str,
    usage: dict[str, Any],
    ref_id: str = "",
    on: datetime | None = None,
) -> dict[str, Any]:
    """Списать стоимость ответа LLM с личного счёта (по тарифу).

    Списывает только при ``payg`` (системный ключ, наценка). ``partner`` —
    без списания; ``daily``/``month`` — абонплата списывается отдельно.
    Идемпотентно по ``ref_id`` (``ref_type="llm"``).
    """
    when = _now(on)
    price = await usage_price_rub(session, user_id=user_id, provider=provider, model=model, usage=usage, on=when)
    code = price["tariff"]
    res = {**price, "charged_rub": 0}
    own_key = False
    try:
        own_key = await _user_has_own_llm_key(session, int(user_id))
    except Exception:  # noqa: BLE001
        own_key = False
    if own_key:
        res["own_key"] = True
    # Учёт расхода — ВСЕГДА (даже со своим ключом и на любом тарифе):
    # UsageLog (учёт токенов/поиска/голоса) + запись, себестоимость без наценки.
    try:
        toks = price.get("tokens") or {}
        inp_t = int(toks.get("input") or 0)
        out_t = int(toks.get("output") or 0)
        log = UsageLog(
            user_id=int(user_id), ts=when, model=str(model or ""),
            input_tokens=inp_t, output_tokens=out_t,
            cache_read_tokens=int(toks.get("cache_read") or 0),
            cache_write_tokens=int(toks.get("cache_write") or 0),
            thinking_tokens=int(toks.get("thinking") or 0),
            cost_kopecks=0,
            plan=str(code or "base"),
        )
        # себестоимость в копейках: USD × курс × 100
        log.cost_kopecks = int(round(float(price.get("usd") or 0.0) * (await _usd_rate(session)) * 100))
        session.add(log)
        await session.flush()
        res["usage_id"] = int(log.id)
    except Exception:  # noqa: BLE001 — лог не должен ломать ответ
        pass
    # списываем — только payg и не свой ключ
    if code != "payg" or own_key:
        try:
            await session.commit()
        except Exception:  # noqa: BLE001
            pass
        return res
    kop = int(round(price["rub"] * 100))
    if kop <= 0:
        await session.commit()
        return res
    tx = await ledger.spend(
        session,
        int(user_id),
        kop,
        kind="charge",
        service="llm",
        description=(
            f"Токены {provider}/{model}: {price['tokens'].get('input', 0)} вход / {price['tokens'].get('output', 0)} выход"
            + (f" · поиск: {price['tokens'].get('search_call', 0)}" if price['tokens'].get('search_call') else "")
            + (f" · голос ASR: {price['tokens'].get('asr_second', 0)} с" if price['tokens'].get('asr_second') else "")
            + (f" · голос TTS: {price['tokens'].get('tts_char', 0)} симв" if price['tokens'].get('tts_char') else "")
        ),
        ref_type="llm",
        ref_id=ref_id or f"{provider}:{model}:{when.timestamp()}",
        cost_kopecks=int(round(price["usd"] * (await _usd_rate(session)) * 100)),
    )
    await session.commit()
    res["charged_rub"] = int(abs(tx.amount_kopecks) // 100) if tx is not None else 0
    return res


# ---------------------------------------------------------------------------
# Абонплата (daily/month) — фоновый цикл
# ---------------------------------------------------------------------------

async def charge_subscription(session: AsyncSession, user_id: int, code: str, on: datetime | None = None) -> int:
    """Списать абонплату за период тарифа (daily/month). Возвращает ₽ (0 — нечего/уже)."""
    if code not in _PERIOD:
        return 0
    when = _now(on)
    ver = await _tariff_version(session, code, when)
    if ver is None or int(ver.price_rub or 0) <= 0:
        return 0
    ref = when.strftime(_PERIOD[code][1])
    if await _has_tx(session, int(user_id), ref):
        return 0
    bal = await ledger.balance(session, int(user_id))
    amount = int(ver.price_rub) * 100
    if bal < amount:
        return 0  # не хватает на абонплату — период не оплачен (доступ закрыт)
    tx = await ledger.spend(
        session,
        int(user_id),
        amount,
        kind="charge",
        service="subscription",
        description=f"Абонплата «{ver.title}»",
        ref_type="sub",
        ref_id=ref,
    )
    await session.commit()
    return int(abs(tx.amount_kopecks) // 100) if tx is not None else 0


async def charge_all_subscriptions(manager: Any) -> int:
    """Пройти по пользователям с тарифом daily/month и списать абонплату."""
    total = 0
    async with manager.database.session() as session:
        rows = (await session.execute(select(ClientProfile))).scalars().all()
        for prof in rows:
            code = str(prof.plan or "").lower()
            if code not in _PERIOD:
                continue
            try:
                got = await charge_subscription(session, int(prof.user_id), code)
                if got:
                    total += got
            except Exception:  # noqa: BLE001
                continue
    return total


async def start_billing_loop(manager: Any) -> Any:
    """Отключено: снятие абонплаты — ЛЕНИВОЕ (при запросе, см. ensure_subscription).

    Фонового списания «за тариф» без запросов нет: нет запросов — нет снятия.
    """
    return None
