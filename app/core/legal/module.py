# app/core/legal/module.py
#
# Юридические документы: политика, правила, реквизиты (порт app/legal_texts.py).
# Тексты хранятся в коде модуля (content.py), а также могут переопределяться
# через настройки библиотеки (legal.* в SettingsStore — их отдаёт /auth/config).

from __future__ import annotations

from fastapi import APIRouter

from .content import REQUISITES_TEXT, POLICY_TEXT, RULES_TEXT

TITLE = "Документы"
VERSION = "0.1.0"
DESCRIPTION = "Политика конфиденциальности, правила использования, реквизиты"
ICON = "file-text"

router = APIRouter(tags=["legal"])

_DOCS = {
    "policy": ("Политика конфиденциальности", POLICY_TEXT),
    "rules": ("Пользовательское соглашение и правила использования", RULES_TEXT),
    "requisites": ("Реквизиты, тарифы, оплата и возврат", REQUISITES_TEXT),
}


@router.get("/api/legal")
async def list_documents():
    return [
        {"doc": key, "title": title, "url": f"/legal/{key}"}
        for key, (title, _text) in _DOCS.items()
    ]


@router.get("/api/legal/{doc}")
async def get_document(doc: str):
    if doc not in _DOCS:
        return {"doc": doc, "title": "", "text": ""}
    title, text = _DOCS[doc]
    return {"doc": doc, "title": title, "text": text}
