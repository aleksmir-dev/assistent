# app/core/mail/imap_sync.py
#
# IMAP-клиент для модуля «Почта» (порт app/mail_sync.py assistent-ai.ru).
# Настройки IMAP хранятся в aai_integrations (service="imap") — основной и
# резервный ящик, пароли зашифрованы.
#
# Модуль внешний (не трогает таблицы библиотеки): чтение/список/отправленные.

from __future__ import annotations

import email
import imaplib
import json
import re
from datetime import UTC, datetime
from email.header import decode_header, make_header
from email.utils import parseaddr
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from aai_core.helpers import decrypt_secret, encrypt_secret
from aai_core.models import IntegrationSettings

SENT_CANDIDATES = ("Sent", "Отправленные", "Sent Items", "INBOX.Sent")


async def _values(session: AsyncSession, secret_key: str | None = None) -> dict:
    """Настройки IMAP: блок настроек модуля (SETTINGS в module.py, nc_settings).

    Раньше хранились в aai_integrations (service="imap") — при пустых значениях
    падаем на старую строку, чтобы существующие настройки не потерялись.
    """
    from neurocad_dev.back.module_settings import get_module_settings

    # секретный ключ библиотеки — из настроек приложения (SECRET_KEY)
    from neurocad_dev.back.settings import AuthSettings

    key = secret_key or AuthSettings().secret_key
    values = await get_module_settings(session, "mail", key)
    if str(values.get("imap_host") or "").strip() or str(values.get("imap2_host") or "").strip():
        return values
    # fallback на старое хранилище
    row = (
        await session.execute(select(IntegrationSettings).where(IntegrationSettings.service == "imap"))
    ).scalars().first()
    if row is None:
        return values
    try:
        cfg = json.loads(row.config_json or "{}")
    except ValueError:
        cfg = {}
    secret: dict = {}
    if row.secret_enc:
        try:
            secret = json.loads(decrypt_secret(row.secret_enc))
        except ValueError:
            secret = {}
    merged = dict(values)
    for k in ("imap_host", "imap_user", "sent_folder", "imap2_host", "imap2_user", "imap2_sent_folder"):
        if cfg.get(k):
            merged[k] = cfg[k]
    for k in ("imap_port", "imap2_port"):
        if cfg.get(k):
            merged[k] = cfg[k]
    for k in ("password", "password2"):
        if secret.get(k):
            merged[k] = secret[k]
    return merged


async def cfg_for(session: AsyncSession, account: str = "primary", secret_key: str | None = None) -> dict | None:
    values = await _values(session, secret_key)
    if account == "backup":
        host = str(values.get("imap2_host") or "").strip()
        if not host:
            return None
        return {
            "host": host,
            "port": int(values.get("imap2_port") or 993),
            "user": str(values.get("imap2_user") or ""),
            "password": str(values.get("password2") or ""),
            "sent_folder": str(values.get("imap2_sent_folder") or "Sent"),
        }
    host = str(values.get("imap_host") or "").strip()
    if not host:
        return None
    return {
        "host": host,
        "port": int(values.get("imap_port") or 993),
        "user": str(values.get("imap_user") or ""),
        "password": str(values.get("password") or ""),
        "sent_folder": str(values.get("sent_folder") or "Sent"),
    }


def _connect(cfg: dict) -> imaplib.IMAP4_SSL:
    box = imaplib.IMAP4_SSL(cfg["host"], cfg["port"])
    box.login(cfg["user"], cfg["password"])
    return box


def _decode(value: Any) -> str:
    try:
        return str(make_header(decode_header(value or "")))
    except Exception:  # noqa: BLE001
        return str(value or "")


def _quote(folder: str) -> str:
    return '"' + folder.replace('\\', '\\\\').replace('"', '\\"') + '"'


def test_connection(cfg: dict) -> dict:
    """→ {ok, folders:[...], error?}."""
    box = None
    try:
        box = _connect(cfg)
        status, rows = box.list()
        if status != "OK":
            return {"ok": False, "error": "не удалось получить список папок"}
        folders = []
        for row in rows or []:
            if isinstance(row, bytes):
                row = row.decode("utf-8", "ignore")
            parts = str(row).split('" ')
            name = parts[-1].strip('"') if parts else str(row)
            folders.append(name)
        return {"ok": True, "folders": folders}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}
    finally:
        if box is not None:
            try:
                box.logout()
            except Exception:  # noqa: BLE001
                pass


def list_folders(cfg: dict) -> list[dict]:
    box = None
    try:
        box = _connect(cfg)
        status, rows = box.list()
        out = []
        if status != "OK":
            return out
        for row in rows or []:
            if isinstance(row, bytes):
                row = row.decode("utf-8", "ignore")
            parts = str(row).split('" ')
            name = parts[-1].strip('"') if parts else str(row)
            out.append({"name": name, "title": name.split("/")[-1]})
        return out
    finally:
        if box is not None:
            try:
                box.logout()
            except Exception:  # noqa: BLE001
                pass


def _decode_imap_utf7(value: str) -> str:
    try:
        return value.encode("utf-8").decode("utf-7")
    except Exception:  # noqa: BLE001
        return value


def _extract_text(msg) -> str:
    """Падение HTML/текста письма в простой текст."""
    if msg.is_multipart():
        for part in msg.walk():
            ctype = part.get_content_type()
            if ctype in ("text/plain", "text/html"):
                try:
                    payload = part.get_payload(decode=True) or b""
                    return payload.decode(part.get_content_charset() or "utf-8", "ignore")[:20000]
                except Exception:  # noqa: BLE001
                    continue
        return ""
    try:
        payload = msg.get_payload(decode=True) or b""
        return payload.decode(msg.get_content_charset() or "utf-8", "ignore")[:20000]
    except Exception:  # noqa: BLE001
        return ""


def fetch_unseen(cfg: dict, limit: int = 10) -> list[dict]:
    box = None
    out: list[dict] = []
    try:
        box = _connect(cfg)
        box.select("INBOX")
        status, rows = box.search(None, "UNSEEN")
        if status != "OK":
            return out
        ids = (rows[0] or b"").split()
        for num in ids[-limit:]:
            status, data = box.fetch(num, "(RFC822)")
            if status != "OK" or not data:
                continue
            raw = None
            for item in data:
                if isinstance(item, tuple) and len(item) >= 2:
                    raw = item[1]
                    break
            if not raw:
                continue
            msg = email.message_from_bytes(raw)
            out.append({
                "imap_id": num.decode() if isinstance(num, bytes) else str(num),
                "from": _decode(msg.get("From")),
                "subject": _decode(msg.get("Subject")),
                "date": msg.get("Date") or "",
                "text": _extract_text(msg),
            })
    except Exception:  # noqa: BLE001
        pass
    finally:
        if box is not None:
            try:
                box.logout()
            except Exception:  # noqa: BLE001
                pass
    return out


def mark_seen(cfg: dict, imap_ids: list[str]) -> None:
    box = None
    try:
        box = _connect(cfg)
        box.select("INBOX")
        for imap_id in imap_ids:
            box.store(imap_id.encode() if isinstance(imap_id, str) else imap_id, "+FLAGS", "\\Seen")
    except Exception:  # noqa: BLE001
        pass
    finally:
        if box is not None:
            try:
                box.logout()
            except Exception:  # noqa: BLE001
                pass


def list_messages(cfg: dict, folder: str = "INBOX", limit: int = 30, page: int = 1,
                  query: str = "", unseen_only: bool = False) -> dict:
    box = None
    out: dict = {"items": [], "total": 0, "page": page}
    try:
        box = _connect(cfg)
        box.select(_quote(folder))
        criteria = "UNSEEN" if unseen_only else "ALL"
        status, rows = box.search(None, criteria)
        if status != "OK":
            return out
        ids = (rows[0] or b"").split()
        ids = list(reversed(ids))
        if query:
            q = query.lower()
        matched: list[dict] = []
        start = (page - 1) * limit
        # читаем заголовки пачкой
        for num in ids[max(0, start - limit * 2): start + limit * 3]:
            status, data = box.fetch(num, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])")
            if status != "OK" or not data:
                continue
            raw = None
            for item in data:
                if isinstance(item, tuple) and len(item) >= 2:
                    raw = item[1]
                    break
            if not raw:
                continue
            msg = email.message_from_bytes(raw)
            subj = _decode(msg.get("Subject"))
            frm = _decode(msg.get("From"))
            if query and q not in subj.lower() and q not in frm.lower():
                continue
            matched.append({
                "imap_id": num.decode() if isinstance(num, bytes) else str(num),
                "from": frm,
                "subject": subj,
                "date": msg.get("Date") or "",
            })
        out["total"] = len(matched)
        out["items"] = matched[start: start + limit]
        return out
    except Exception:  # noqa: BLE001
        return out
    finally:
        if box is not None:
            try:
                box.logout()
            except Exception:  # noqa: BLE001
                pass


def read_message(cfg: dict, folder: str, imap_id: str) -> dict | None:
    box = None
    try:
        box = _connect(cfg)
        box.select(_quote(folder))
        status, data = box.fetch(imap_id.encode(), "(RFC822)")
        if status != "OK" or not data:
            return None
        raw = None
        for item in data:
            if isinstance(item, tuple) and len(item) >= 2:
                raw = item[1]
                break
        if not raw:
            return None
        msg = email.message_from_bytes(raw)
        return {
            "imap_id": imap_id,
            "from": _decode(msg.get("From")),
            "to": _decode(msg.get("To")),
            "subject": _decode(msg.get("Subject")),
            "date": msg.get("Date") or "",
            "text": _extract_text(msg),
        }
    except Exception:  # noqa: BLE001
        return None
    finally:
        if box is not None:
            try:
                box.logout()
            except Exception:  # noqa: BLE001
                pass
