# app/core/agents/hooks.py
#
# Хук чата: автоматическая генерация картинки и презентации .pptx по
# запросу пользователя (порт старого llm.py: render_for_chat /
# render_presentation + SSE-блок со ссылкой).
#
# Работает через хук библиотеки ``chat_hooks["after_stream"]``
# (neurocad_dev/starter/chat.py): после ответа модели сервер смотрит
# последнее сообщение пользователя и, если это просьба нарисовать картинку
# или сделать презентацию, создаёт файл и дописывает в ответ ссылку:
#   • «сделай презентацию про …» → [Скачать презентацию (PPTX)](…)
#   • «нарисуй …» / «картинка …» → ![Картинка](…)

from __future__ import annotations

import logging
import secrets
from pathlib import Path
from typing import Any

logger = logging.getLogger("new.assistent-ai.ru.agents.hooks")

#: куда складываем сгенерированные файлы (те же, что у /api/agents/files)
IMG_DIR = Path(__file__).resolve().parents[3] / "data" / "img"


def _save(blob: bytes, ext: str) -> str:
    IMG_DIR.mkdir(parents=True, exist_ok=True)
    name = f"{secrets.token_urlsafe(12)}.{ext}"
    (IMG_DIR / name).write_bytes(blob)
    return f"/api/agents/files/{name}"


def _last_user_text(body: dict[str, Any]) -> str:
    """Текст последнего сообщения пользователя из тела запроса /messages."""
    for msg in reversed(body.get("messages") or []):
        if not isinstance(msg, dict) or msg.get("role") != "user":
            continue
        content = msg.get("content")
        if isinstance(content, list):
            text = " ".join(
                str(part.get("text") or "")
                for part in content
                if isinstance(part, dict) and part.get("type") == "text"
            )
        else:
            text = str(content or "")
        return text.strip()
    return ""


async def _generate(text: str, session, user, settings) -> str:
    """Собрать картинку или презентацию по тексту запроса → текст ссылки."""
    from .tools.draw_tool import looks_like_image_request
    from .tools.pptx_builder import wants_presentation

    user_id = getattr(user, "id", None)

    if wants_presentation(text) and len(text) > 12:
        from .tools.pptx_builder import presentation_from_prompt

        blob = await presentation_from_prompt(session, text, user_id or 0, settings=settings)
        if blob:
            url = _save(blob, "pptx")
            return f"[Скачать презентацию (PPTX)]({url})"
        return ""

    if looks_like_image_request(text):
        from .tools.draw_tool import make_image, needs_figure, spec_from_prompt, svg_from_prompt

        png = None
        if needs_figure(text):
            png = await svg_from_prompt(session, text, user_id or 0, settings=settings)
        if png is None:
            spec = await spec_from_prompt(session, text, user_id or 0, settings=settings)
            if spec:
                try:
                    png = await make_image(spec)
                except Exception:  # noqa: BLE001
                    png = None
        if png:
            url = _save(png, "png")
            return f"![Картинка]({url})"
    return ""


def install(app) -> None:
    """Зарегистрировать хук чата (картинка/презентация по запросу)."""
    manager = getattr(app.state, "auth", None)
    if manager is None:
        return
    chat_hooks = getattr(manager, "chat_hooks", None)
    if not isinstance(chat_hooks, dict):
        return

    async def after_stream(session, user, path: str, body: dict[str, Any]) -> str | None:
        """После ответа модели: если просили картинку/презентацию — собрать и вернуть ссылку."""
        if not path.endswith("/messages") or not isinstance(body, dict):
            return None
        try:
            text = _last_user_text(body)
            if not text or len(text) > 2000:
                return None
            link = await _generate(text, session, user, getattr(manager, "settings", None))
            return link or None
        except Exception as exc:  # noqa: BLE001 — хук не должен ломать чат
            logger.warning("agents after_stream hook failed: %s", exc)
            return None

    hooks = chat_hooks.setdefault("after_stream", [])
    if after_stream not in hooks:
        hooks.append(after_stream)
