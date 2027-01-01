# billing_core/helpers.py
#
# Мелкие утилиты, общие для внешних модулей: время, JSON, аудит, события,
# чтение .env, шифрование секретов интеграций.

from __future__ import annotations

import base64
import hashlib
import json
import os
from datetime import UTC, datetime, timedelta
from typing import Any

__all__ = [
    "utcnow", "ts_now", "iso", "day_key", "json_loads", "json_dumps",
    "sha256_hex", "env", "encrypt_secret", "decrypt_secret", "mask_secret",
    "days_ago", "start_of_day_utc", "parse_date_range", "as_utc",
]


def utcnow() -> datetime:
    return datetime.now(UTC)


def as_utc(value: datetime | None) -> datetime | None:
    """Привести datetime к UTC: SQLite возвращает naive-значения."""
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def ts_now() -> int:
    return int(utcnow().timestamp())


def iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.isoformat()


def day_key(moment: datetime | None = None) -> str:
    return (moment or utcnow()).strftime("%Y-%m-%d")


def json_loads(text: str | None, default: Any = None) -> Any:
    if not text:
        return default
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        return default


def json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def env(name: str, default: str = "") -> str:
    """Значение из окружения (.env загружает pydantic-settings в AuthSettings)."""
    return os.environ.get(name, default).strip()


def _secret_key() -> bytes:
    """Ключ шифрования секретов: SECRET_KEY из окружения/.env."""
    raw = env("SECRET_KEY")
    if not raw:
        try:
            from neurocad_dev.back.settings import AuthSettings

            raw = AuthSettings().secret_key
        except Exception:  # noqa: BLE001
            raw = ""
    return hashlib.sha256((raw or "new-assistent-ai-ru").encode("utf-8")).digest()


def encrypt_secret(value: str) -> str:
    """Зашифровать строку (Fernet) — для секретов интеграций в БД."""
    if not value:
        return ""
    try:
        from cryptography.fernet import Fernet

        return Fernet(base64.urlsafe_b64encode(_secret_key())).encrypt(value.encode("utf-8")).decode("ascii")
    except Exception:  # noqa: BLE001
        return value


def decrypt_secret(value: str) -> str:
    if not value:
        return ""
    try:
        from cryptography.fernet import Fernet

        return Fernet(base64.urlsafe_b64encode(_secret_key())).decrypt(value.encode("ascii")).decode("utf-8")
    except Exception:  # noqa: BLE001
        return value


def mask_secret(value: str) -> str:
    if not value:
        return ""
    if len(value) <= 6:
        return "•" * len(value)
    return f"{value[:3]}…{value[-2:]}"


def days_ago(days: int) -> datetime:
    return utcnow() - timedelta(days=days)


def start_of_day_utc(moment: datetime | None = None) -> datetime:
    m = moment or utcnow()
    return m.replace(hour=0, minute=0, second=0, microsecond=0)


def parse_date_range(request: Any, default_days: int = 30) -> tuple[int, int, int]:
    """→ (ts_from, ts_to, days) из ?days= или ?from=&to= (YYYY-MM-DD)."""
    from neurocad_dev.back.auth.utils import client_ip  # noqa: F401 - noop to keep import style

    days_raw = (request.query_params.get("days") or str(default_days))
    try:
        days = max(1, min(730, int(days_raw)))
    except (TypeError, ValueError):
        days = default_days

    now = utcnow()
    frm = request.query_params.get("from")
    to = request.query_params.get("to")
    if frm and to:
        try:
            start = datetime.strptime(frm, "%Y-%m-%d").replace(tzinfo=UTC)
            end = datetime.strptime(to, "%Y-%m-%d").replace(tzinfo=UTC) + timedelta(days=1)
            return int(start.timestamp()), int(end.timestamp()), max(1, (end - start).days)
        except ValueError:
            pass
    end = now
    start = (now - timedelta(days=days - 1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return int(start.timestamp()), int(end.timestamp()), days
