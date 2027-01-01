# app/integrations.py
"""
Реестр внешних интеграций: вход через соцсети и приём оплаты.

Здесь описан ТОЛЬКО состав полей и ссылки на документацию — сами ключи
вводятся в админке и хранятся в таблице `integration_settings`
(секреты — зашифрованными, см. app/crypto.py).

Смысл файла: чтобы в интерфейсе автоматически появились нужные поля,
а не пришлось хардкодить формы под каждого провайдера.
"""

from __future__ import annotations

# Поле: (имя, подпись, тип, обязательное, подсказка)
Field = tuple[str, str, str, bool, str]


def f(name, label, kind="text", required=True, hint=""):
    return (name, label, kind, required, hint)


OAUTH_PROVIDERS: dict[str, dict] = {
    "yandex": {
        "title": "Яндекс",
        "docs": "https://yandex.ru/dev/id/doc/ru/register-client",
        "fields": [
            f("client_id", "Client ID", hint="Из Яндекс OAuth: ID приложения"),
            f("client_secret", "Client secret", "password", True, "Секрет приложения"),
            f("redirect_uri", "Redirect URI", "url", False,
              "https://new.assistent-ai.ru/auth/oauth/yandex/callback"),
        ],
        "scopes": "login:email login:info",
    },
    "vk": {
        "title": "ВКонтакте (VK ID)",
        "docs": "https://id.vk.com/about/business/go/docs",
        "fields": [
            f("client_id", "ID приложения"),
            f("client_secret", "Защищённый ключ", "password"),
            f("redirect_uri", "Redirect URI", "url", False,
              "https://new.assistent-ai.ru/auth/oauth/vk/callback"),
        ],
        "scopes": "email",
    },
    "mail": {
        "title": "Mail.ru",
        "docs": "https://oauth.mail.ru/",
        "fields": [
            f("client_id", "Client ID"),
            f("client_secret", "Client secret", "password"),
            f("redirect_uri", "Redirect URI", "url", False,
              "https://new.assistent-ai.ru/auth/oauth/mail/callback"),
        ],
        "scopes": "userinfo",
    },
    "ok": {
        "title": "Одноклассники",
        "docs": "https://apiok.ru/dev/app/create",
        "fields": [
            f("client_id", "ID приложения"),
            f("client_secret", "Секретный ключ", "password"),
            f("redirect_uri", "Redirect URI", "url", False,
              "https://new.assistent-ai.ru/auth/oauth/ok/callback"),
        ],
        "scopes": "VALUABLE_ACCESS;GET_EMAIL",
    },
    "max": {
        "title": "MAX",
        "docs": "https://dev.max.ru/",
        "fields": [
            f("client_id", "Client ID"),
            f("client_secret", "Client secret", "password"),
            f("bot_token", "Токен бота", "password", False,
              "Если планируется вход через бота MAX"),
            f("redirect_uri", "Redirect URI", "url", False,
              "https://new.assistent-ai.ru/auth/oauth/max/callback"),
        ],
        "scopes": "",
    },
}


PAYMENT_PROVIDERS: dict[str, dict] = {
    "yookassa": {
        "title": "ЮKassa (подходит самозанятым)",
        "docs": "https://yookassa.ru/developers/using-api/interaction-format",
        "fields": [
            f("shop_id", "shopId"),
            f("secret_key", "Секретный ключ", "password"),
            f("return_url", "URL возврата после оплаты", "url", False,
              "https://new.assistent-ai.ru/?paid=1"),
            f("vat_code", "Ставка НДС", "select", False, "Для самозанятого — без НДС (1)"),
        ],
        "supports": ["pay_link", "webhook", "recurring", "sbp", "receipt"],
    },
    "sber": {
        "title": "Сбербанк — оплата по QR (СБП)",
        "docs": "https://developer.sberbank.ru/doc/v1/acquiring/qr-api",
        "fields": [
            f("username", "Логин API"),
            f("password", "Пароль API", "password"),
            f("merchant_id", "ID мерчанта", "text", False, ""),
            f("terminal_key", "Terminal key (если есть)", "text", False, ""),
            f("return_url", "URL возврата", "url", False, ""),
        ],
        "supports": ["qr", "webhook", "status_poll"],
    },
    "tbank": {
        "title": "Т-Банк — интернет-эквайринг",
        "docs": "https://developer.tbank.ru/eacq/scenarios/init",
        "fields": [
            f("terminal_key", "TerminalKey"),
            f("password", "Пароль терминала", "password"),
            f("token", "Секрет для сверки подписи", "password", False, ""),
        ],
        "supports": ["pay_link", "webhook", "recurring", "receipt"],
    },
    "robokassa": {
        "title": "Robokassa",
        "docs": "https://docs.robokassa.ru/",
        "fields": [
            f("merchant_login", "Merchant login"),
            f("password1", "Пароль №1", "password"),
            f("password2", "Пароль №2", "password"),
            f("is_test", "Тестовый режим", "bool", False, ""),
        ],
        "supports": ["pay_link", "webhook"],
    },
    "sbp_bank": {
        "title": "QR банка напрямую (СБП по токену)",
        "docs": "",
        "fields": [
            f("bank_name", "Название банка", "text", False, ""),
            f("token", "Токен API", "password"),
            f("qr_ttl_minutes", "Время жизни QR (мин)", "number", False, "15"),
        ],
        "supports": ["qr", "status_poll"],
    },
    "manual": {
        "title": "Вручную (промокоды, перевод)",
        "docs": "",
        "fields": [
            f("instructions", "Инструкция для клиента", "textarea", False, ""),
            f("support_email", "Email поддержки", "email", False, "admin@new.assistent-ai.ru"),
        ],
        "supports": ["promo"],
    },
}


RECEIPT_PROVIDERS: dict[str, dict] = {
    "moy_nalog": {
        "title": "Мой налог (самозанятый) — авточеки",
        "docs": "",  # официальная страница ФНС не открывается
        "fields": [
            f("inn", "ИНН самозанятого"),
            f("password", "Пароль приложения «Мой налог»", "password", False,
              "Нужен для API; без него чеки отправляются вручную"),
            f("device_id", "ID устройства (если требуется)", "text", False, ""),
            f("service_name", "Название услуги", "text", False,
              "Пополнение счёта на сайте new.assistent-ai.ru"),
            f("send_email", "Отправлять чек клиенту на email", "bool", False, "да"),
        ],
        "supports": ["auto_receipt", "email"],
    },
    "email_only": {
        "title": "Только e-mail (квитанция-уведомление)",
        "docs": "",
        "fields": [
            f("text_template", "Текст квитанции", "textarea", False, ""),
        ],
        "supports": ["email"],
    },
}


def all_services() -> list[dict]:
    """Готовый список для админки: что настраивать и какие поля."""
    out = []
    for group, providers, kind in (
        ("Вход через соцсети", OAUTH_PROVIDERS, "oauth"),
        ("Приём платежей", PAYMENT_PROVIDERS, "payment"),
        ("Чеки самозанятого", RECEIPT_PROVIDERS, "receipt"),
    ):
        for key, meta in providers.items():
            out.append({
                "service": key,
                "group": group,
                "kind": kind,
                "title": meta["title"],
                "docs": meta.get("docs", ""),
                "scopes": meta.get("scopes", ""),
                "supports": meta.get("supports", []),
                "fields": [
                    {"name": n, "label": l, "type": t, "required": r, "hint": h}
                    for (n, l, t, r, h) in meta["fields"]
                ],
            })
    return out
