# billing_core/pricing.py
#
# Прайс — данные, не код (универсально для любых модулей).
#
# Прайс описывает, сколько стоит единица расхода:
#
#   {
#     "currency": "RUB",
#     "lines": {
#       "input":   {"usd_per_1m": 0.28},   # цена за 1M входных токенов
#       "output":  {"usd_per_1m": 0.42},
#       "cache_read":  {"usd_per_1m": 0.028},
#       "cache_write": {"usd_per_1m": 0.28}
#     },
#     "usd_to_rub": 95.0,
#     "markup": 2.0                       # наценка к себестоимости (100% → ×2)
#   }
#
# Модуль-потребитель кладёт свой прайс в настройку ``pricing.json`` (или
# передаёт dict). ``cost_kopecks(usage, pricing)`` считает стоимость расхода
# в копейках; ``cost_units(usage, pricing)`` — себестоимость в единицах
# UsageLog (0.0001 ₽) без наценки. Никакой привязки к DeepSeek здесь нет —
# это делают настройки конкретного модуля (например, assistent-billing).

from __future__ import annotations

import json
from typing import Any

__all__ = ["DEFAULT", "normalise", "cost_units", "cost_kopecks", "from_json"]

#: Пустой прайс по умолчанию (все цены 0 — пока не настроено).
DEFAULT: dict[str, Any] = {
    "currency": "RUB",
    "lines": {},
    "usd_to_rub": 95.0,
    "markup": 1.0,
}


def normalise(raw: dict[str, Any] | None) -> dict[str, Any]:
    """Привести прайс к каноническому виду (цены — числа, линии — dict)."""
    cfg = json.loads(json.dumps(DEFAULT))
    if not isinstance(raw, dict):
        return cfg
    for key in ("currency", "usd_to_rub", "markup"):
        if key in raw and raw[key] is not None:
            cfg[key] = raw[key]
    try:
        cfg["usd_to_rub"] = float(cfg["usd_to_rub"] or 0)
    except (TypeError, ValueError):
        cfg["usd_to_rub"] = 0.0
    try:
        cfg["markup"] = float(cfg["markup"] or 1.0)
    except (TypeError, ValueError):
        cfg["markup"] = 1.0
    lines = raw.get("lines")
    if isinstance(lines, dict):
        out: dict[str, dict[str, float]] = {}
        for name, line in lines.items():
            if not isinstance(line, dict):
                continue
            price = line.get("usd_per_1m")
            if price is None:
                price = line.get("rub_per_1m")
            try:
                out[str(name)] = {"usd_per_1m": max(0.0, float(price or 0))}
            except (TypeError, ValueError):
                out[str(name)] = {"usd_per_1m": 0.0}
        cfg["lines"] = out
    return cfg


def from_json(text: str | None) -> dict[str, Any]:
    """Прайс из JSON-строки настройки (пустая/битая → DEFAULT)."""
    if not text:
        return normalise(None)
    try:
        return normalise(json.loads(text))
    except Exception:  # noqa: BLE001
        return normalise(None)


def _rate(pricing: dict[str, Any], line: str) -> float:
    lines = pricing.get("lines") or {}
    item = lines.get(line) or {}
    try:
        return float(item.get("usd_per_1m") or 0.0)
    except (TypeError, ValueError):
        return 0.0


def cost_units(usage: dict[str, Any], pricing: dict[str, Any] | None = None) -> int:
    """Себестоимость расхода в единицах 0.0001 ₽ (UsageLog.cost_kopecks).

    Цены линий — USD за 1M токенов, перевод по ``usd_to_rub``; наценка НЕ
    применяется.
    """
    cfg = normalise(pricing)
    usd_to_rub = float(cfg.get("usd_to_rub") or 0)
    tokens = {
        "input": int(usage.get("input_tokens") or 0),
        "output": int(usage.get("output_tokens") or 0),
        "cache_read": int(usage.get("cache_read_tokens") or 0),
        "cache_write": int(usage.get("cache_write_tokens") or 0),
    }
    usd = 0.0
    for line, count in tokens.items():
        if count > 0:
            usd += count / 1_000_000 * _rate(cfg, line)
    return int(round(usd * usd_to_rub * 10000))


def cost_kopecks(usage: dict[str, Any], pricing: dict[str, Any] | None = None) -> int:
    """Цена расхода для пользователя в копейках: себестоимость × наценка."""
    cfg = normalise(pricing)
    units = cost_units(usage, cfg)
    markup = float(cfg.get("markup") or 1.0)
    return int(round(units / 10000.0 * markup * 100.0))
