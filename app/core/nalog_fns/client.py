# app/core/nalog_fns/client.py
#
# Клиент API ФНС «Мой налог» (порт app/moy_nalog.py neurocad.ru).
#
# Самозанятый обязан выдавать чек на каждую оплату (54-ФЗ). После успешной
# оплаты создаём чек: авторизация по ИНН и паролю приложения → POST /income.
# Учётные данные — интеграция service="moy_nalog" (inn, password, service_name).

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from billing_core.helpers import decrypt_secret
from billing_core.models import IntegrationSettings

BASE = "https://lknpd.nalog.ru/api/v1"
TIMEOUT = 30
REFERRER = "https://lknpd.nalog.ru/auth/login"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 11_2_2) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/88.0.4324.192 Safari/537.36"
)

#: файл с токеном — не логинимся при каждой оплате
TOKEN_FILE = Path(__file__).resolve().parents[3] / "log" / "nalog_token.json"


def _device_info(device_id: str = "new-neurocad-web") -> dict:
    return {
        "appVersion": "1.0.0",
        "metaDetails": {"userAgent": USER_AGENT},
        "sourceDeviceId": device_id,
        "sourceType": "WEB",
    }


def _saved_token() -> str:
    try:
        return json.loads(TOKEN_FILE.read_text(encoding="utf-8")).get("token", "")
    except Exception:  # noqa: BLE001
        return ""


def _save_token(token: str) -> None:
    try:
        TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
        TOKEN_FILE.write_text(json.dumps({"token": token}), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        print(f"[nalog_fns] токен не сохранён: {exc}")


async def creds(session: AsyncSession) -> dict:
    """Учётные данные «Мой налог»: блок настроек модуля (SETTINGS в module.py),
    с откатом на старое хранилище aai_integrations (service="moy_nalog")."""
    from neurocad_dev.back.module_settings import get_module_settings
    from neurocad_dev.back.settings import AuthSettings

    values = await get_module_settings(session, "nalog_fns", AuthSettings().secret_key)
    if str(values.get("inn") or "").strip():
        return {
            "inn": str(values.get("inn") or "").strip(),
            "password": str(values.get("password") or ""),
            "device_id": str(values.get("device_id") or "").strip(),
            "service_name": str(values.get("service_name") or "Пополнение счёта на сайте neurocad.ru"),
            "enabled": True,
        }
    row = (
        await session.execute(
            select(IntegrationSettings).where(IntegrationSettings.service == "moy_nalog")
        )
    ).scalars().first()
    if row is None or not row.config_json:
        return {}
    try:
        data = json.loads(row.config_json or "{}")
    except ValueError:
        data = {}
    pwd = data.get("password") or ""
    if row.secret_enc:
        try:
            secrets = json.loads(decrypt_secret(row.secret_enc))
            pwd = str(secrets.get("password") or pwd)
        except (ValueError, TypeError):
            pass
    return {
        "inn": str(data.get("inn") or "").strip(),
        "password": pwd,
        "device_id": str(data.get("device_id") or "").strip(),
        "service_name": str(data.get("service_name") or "Пополнение счёта на сайте neurocad.ru"),
        "enabled": bool(row.is_enabled),
    }


async def _login(client: httpx.AsyncClient, inn: str, password: str) -> str:
    r = await client.post(
        f"{BASE}/auth/lkfl",
        json={"username": inn, "password": password, "deviceInfo": _device_info()},
        headers={
            "Referrer": REFERRER,
            "User-Agent": USER_AGENT,
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    if r.status_code >= 400:
        print(f"[nalog_fns] вход отклонён {r.status_code}: {r.text[:200]}")
        return ""
    text = (r.text or "").strip()
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    if isinstance(data, dict):
        tok = str(data.get("token") or "")
    elif isinstance(data, str):
        tok = data
    else:
        tok = text.strip('"')
    if not tok or not tok.isascii():
        print(f"[nalog_fns] странный ответ авторизации: {text[:120]}")
        return ""
    return tok


async def create_income(
    session: AsyncSession,
    amount_rub: float,
    description: str,
    client_email: str = "",
) -> tuple[bool, str]:
    """Зарегистрировать доход и получить чек. → (успех, ссылка_на_чек_или_ошибка)."""
    cfg = await creds(session)
    if not cfg.get("inn") or not cfg.get("password"):
        return False, "не настроены ИНН и пароль «Мой налог»"
    if not cfg.get("enabled"):
        return False, "интеграция «Мой налог» выключена"

    operation_time = datetime.now().astimezone().isoformat(timespec="seconds")
    amount = float(Decimal(str(round(float(amount_rub), 2))))
    body = {
        "operationTime": operation_time,
        "requestTime": operation_time,
        "services": [{
            "name": (cfg.get("service_name") or description)[:100],
            "amount": amount,
            "quantity": 1,
        }],
        "totalAmount": amount,
        "client": {
            "contactPhone": "",
            "contactEmail": client_email or "",
            "displayName": client_email or "",
            "incomeType": "FROM_INDIVIDUAL",
            "inn": "",
        },
        "paymentType": "CASH",
        "ignoreMaxTotalIncomeRestriction": False,
    }
    base_headers = {
        "Referrer": REFERRER,
        "User-Agent": USER_AGENT,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as c:
            token = _saved_token()
            if not token:
                token = await _login(c, cfg["inn"], cfg["password"])
                if not token:
                    return False, "не удалось войти (ИНН или пароль)"
                _save_token(token)
            r = await c.post(
                f"{BASE}/income", json=body,
                headers={**base_headers, "Authorization": f"Bearer {token}"},
            )
            if r.status_code >= 400:
                token = await _login(c, cfg["inn"], cfg["password"])
                if token:
                    _save_token(token)
                    r = await c.post(
                        f"{BASE}/income", json=body,
                        headers={**base_headers, "Authorization": f"Bearer {token}"},
                    )
            if r.status_code >= 400:
                return False, f"ФНС ответила {r.status_code}: {r.text[:200]}"
            d = r.json() if r.text else {}
            uuid = str(d.get("approvedReceiptUuid") or "")
            link = f"{BASE}/receipt/{cfg['inn']}/{uuid}/print" if uuid else ""
            print(f"[nalog_fns] чек создан: {uuid or 'без uuid'} на {amount} ₽")
            return True, link or "чек создан"
    except Exception as exc:  # noqa: BLE001
        print(f"[nalog_fns] ошибка: {exc}")
        return False, f"ошибка запроса: {exc}"
    finally:
        await asyncio.sleep(0)


async def download_receipt_png(session: AsyncSession, inn: str, receipt_uuid: str) -> bytes:
    """Скачать печатную форму чека картинкой (PNG)."""
    if not receipt_uuid:
        return b""
    url = f"{BASE}/receipt/{inn}/{receipt_uuid}/print"
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as c:
            r = await c.get(url)
            if r.status_code == 200 and r.content:
                return r.content
            token = _saved_token()
            if not token:
                cfg = await creds(session)
                if cfg.get("inn") and cfg.get("password"):
                    token = await _login(c, cfg["inn"], cfg["password"])
                    if token:
                        _save_token(token)
            if token:
                r2 = await c.get(url, headers={
                    "Referrer": REFERRER,
                    "User-Agent": USER_AGENT,
                    "Authorization": f"Bearer {token}",
                })
                if r2.status_code == 200 and r2.content:
                    return r2.content
    except Exception as exc:  # noqa: BLE001
        print(f"[nalog_fns] ошибка скачивания чека: {exc}")
    return b""


async def send_receipt_email(
    session: AsyncSession,
    *,
    to: str,
    amount_rub: float,
    receipt_url: str,
    is_topup: bool = True,
    days: int = 0,
    inn: str = "",
    settings=None,
) -> bool:
    """Письмо клиенту об оплате с чеком (порт send_receipt_email_when_ready).

    Ссылка на чек в письме, а PNG-чек прикладываем, если его удалось скачать
    (ФНС готовит печатную форму несколько секунд). Отправка — через SMTP
    библиотеки (настройки из «Почты» / .env).
    """
    from neurocad_dev.back.mail.mailer import Mailer
    from neurocad_dev.back.settings import AuthSettings

    link = receipt_url if receipt_url.startswith("http") else ""
    png = b""
    if receipt_url and inn:
        rr = receipt_url.rstrip("/").split("/")
        uuid = rr[-2] if len(rr) >= 2 and rr[-1] == "print" else rr[-1]
        try:
            png = await download_receipt_png(session, inn, uuid)
        except Exception as exc:  # noqa: BLE001
            print(f"[nalog_fns] чек PNG не скачан: {exc}")

    if is_topup:
        subject = f"Оплата получена — чек на {amount_rub:,.0f} ₽"
        headline = "Оплата получена"
        detail = "Средства зачислены на личный счёт в Нейрокад. Чек сформирован в приложении «Мой налог»."
    else:
        subject = f"Оплата {amount_rub:,.0f} ₽ — чек ФНС"
        headline = "Оплата получена"
        detail = "Чек сформирован в приложении «Мой налог»."

    html = f"""<div style="font-family:system-ui,Segoe UI,Roboto,sans-serif;max-width:560px;line-height:1.6">
      <h2 style="margin:0 0 12px">{headline}</h2>
      <p>Сумма: <b>{amount_rub:,.0f} ₽</b></p>
      <p>{detail}</p>
      <h3 style="margin:20px 0 8px;font-size:17px">Чек</h3>
      <p>Чек сформирован в приложении «Мой налог» (НПД). {'Копия приложена к письму.' if png else 'Откройте чек по ссылке ниже.'}</p>
      {f'<p><a href="{link}">Открыть чек на сайте ФНС</a></p>' if link else ''}
      <p style="color:#888;font-size:13px">Вопросы — admin@neurocad.ru</p>
    </div>"""
    text = f"{headline}. Сумма: {amount_rub:.0f} ₽. {detail}"
    if link:
        text += f"\nЧек: {link}"

    att = [("чек.png", png, "png")] if png else None
    try:
        mailer = Mailer(settings or AuthSettings())
        res = await mailer.send(to, subject, text, html, attachments=att)
        ok = bool(getattr(res, "delivered", False))
        print(f"[nalog_fns] письмо с чеком на {to}: {ok} (вложение: {bool(png)})")
        return ok
    except Exception as exc:  # noqa: BLE001
        print(f"[nalog_fns] письмо не ушло: {exc}")
        return False
