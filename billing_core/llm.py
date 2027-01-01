# billing_core/llm.py
#
# Серверный клиент DeepSeek для внешних модулей (статьи, аналитика, агенты).
#
# Ключ берётся из настроек приложения (SettingsStore «llm.api_key») или из
# .env (DEEPSEEK_API_KEY) — тот же ключ, что у чата. Ответ НЕ стримится:
# модули ждут полный результат, умеют JSON-режим и пишут расход в журнал.
#
# Порт app/llm_client.py assistent-ai.ru, адаптированный на нейрокад-настройки.

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

DEEPSEEK_BASE = "https://api.deepseek.com"
DEEPSEEK_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)
MAX_INPUT_CHARS = 38_000
MAX_OUTPUT_TOKENS = 8192
DEFAULT_MODEL = "deepseek-flash"


class LLMError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


@dataclass
class LLMResult:
    text: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0


async def resolve_api_key(session: AsyncSession, settings=None) -> tuple[str, str, str]:
    """→ (api_key, model, base_url): SettingsStore → .env → дефолты."""
    api_key = ""
    model = DEFAULT_MODEL
    base_url = DEEPSEEK_BASE
    if settings is not None:
        try:
            from neurocad_dev.back.settings_store import SettingsStore
            from neurocad_dev.utils.llm import resolve_llm

            llm = await resolve_llm(settings, session)
            api_key = llm.api_key or ""
            model = llm.model or DEFAULT_MODEL
            base_url = llm.base_url or DEEPSEEK_BASE
            if api_key:
                return api_key, model, base_url
        except Exception:  # noqa: BLE001
            pass
    try:
        if settings is not None:
            api_key = getattr(settings, "deepseek_api_key", "") or ""
            model = getattr(settings, "deepseek_model", "") or DEFAULT_MODEL
            base_url = getattr(settings, "deepseek_base_url", "") or DEEPSEEK_BASE
    except Exception:  # noqa: BLE001
        pass
    if not api_key:
        from .helpers import env

        api_key = env("DEEPSEEK_API_KEY")
    return api_key, model, base_url


def clip(text: str, limit: int = MAX_INPUT_CHARS) -> str:
    if len(text) <= limit:
        return text
    head = limit // 4
    tail = limit - head - 80
    return text[:head] + f"\n\n… [пропущено {len(text) - head - tail} знаков] …\n\n" + text[-tail:]


async def chat(
    session: AsyncSession,
    system: str,
    user: str,
    *,
    settings=None,
    json_mode: bool = False,
    temperature: float = 0.7,
    max_tokens: int = MAX_OUTPUT_TOKENS,
    model: str | None = None,
    timeout: float = 180.0,
    retries: int = 2,
    user_id: int | None = None,
    usage_kind: str = "module",
) -> LLMResult:
    api_key, default_model, base_url = await resolve_api_key(session, settings)
    if not api_key:
        raise LLMError("API-ключ DeepSeek не настроен")
    model = model or default_model

    if len(user) + len(system) > MAX_INPUT_CHARS:
        user = clip(user, MAX_INPUT_CHARS - len(system) - 200)

    payload: dict = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": False,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "User-Agent": DEEPSEEK_USER_AGENT,
    }
    url = f"{base_url.rstrip('/')}/chat/completions"

    last_err: Exception | None = None
    for attempt in range(retries + 1):
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                r = await client.post(url, headers=headers, json=payload)
            if r.status_code == 429:
                await asyncio.sleep(3 * (attempt + 1))
                last_err = LLMError("DeepSeek: превышена суточная квота (429)", 429)
                continue
            if r.status_code >= 400:
                raise LLMError(f"DeepSeek {r.status_code}: {r.text[:600]}", r.status_code)
            data = r.json()
            choice = (data.get("choices") or [{}])[0]
            text = (choice.get("message") or {}).get("content") or ""
            usage = data.get("usage") or {}
            result = LLMResult(
                text=text,
                model=data.get("model", model),
                prompt_tokens=int(usage.get("prompt_tokens") or 0),
                completion_tokens=int(usage.get("completion_tokens") or 0),
            )
            # журнал расхода (если есть пользователь-владелец)
            if user_id:
                try:
                    from datetime import UTC, datetime

                    from .models import UsageLog

                    session.add(UsageLog(
                        user_id=user_id,
                        ts=datetime.now(UTC),
                        model=result.model,
                        input_tokens=result.prompt_tokens,
                        output_tokens=result.completion_tokens,
                        cost_kopecks=int(round(
                            result.prompt_tokens / 1_000_000 * 0.28 * 95 * 10000
                            + result.completion_tokens / 1_000_000 * 0.42 * 95 * 10000
                        )),
                        plan=usage_kind,
                    ))
                    await session.commit()
                except Exception:  # noqa: BLE001
                    pass
            return result
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            last_err = exc
            await asyncio.sleep(2 * (attempt + 1))

    raise LLMError(f"Не удалось получить ответ DeepSeek: {last_err}")


def parse_json(text: str) -> dict | list:
    """Достаём JSON из ответа модели (в т.ч. обёрнутого в ```json … ```)."""
    raw = (text or "").strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", raw)
    candidates = []
    if fence:
        candidates.append(fence.group(1).strip())
    candidates.append(raw)
    for cand in candidates:
        try:
            return json.loads(cand)
        except json.JSONDecodeError:
            pass
        for ch, close in (("{", "}"), ("[", "]")):
            start = cand.find(ch)
            if start < 0:
                continue
            depth, in_str, esc = 0, False, False
            for i in range(start, len(cand)):
                c = cand[i]
                if in_str:
                    if esc:
                        esc = False
                    elif c == "\\":
                        esc = True
                    elif c == '"':
                        in_str = False
                    continue
                if c == '"':
                    in_str = True
                elif c == ch:
                    depth += 1
                elif c == close:
                    depth -= 1
                    if depth == 0:
                        snippet = cand[start: i + 1]
                        try:
                            return json.loads(snippet)
                        except json.JSONDecodeError:
                            try:
                                return json.loads(_clean_json(snippet))
                            except json.JSONDecodeError:
                                pass
                        break
    raise ValueError("в ответе модели не найден корректный JSON")


def _clean_json(s: str) -> str:
    out = []
    i, n, in_str, esc = 0, len(s), False, False
    while i < n:
        c = s[i]
        if in_str:
            out.append(c)
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
            i += 1
            continue
        if c == '"':
            in_str = True
            out.append(c)
            i += 1
            continue
        if c == "/" and i + 1 < n and s[i + 1] == "/":
            while i < n and s[i] != "\n":
                i += 1
            continue
        if c == "/" and i + 1 < n and s[i + 1] == "*":
            i += 2
            while i + 1 < n and not (s[i] == "*" and s[i + 1] == "/"):
                i += 1
            i += 2
            continue
        out.append(c)
        i += 1
    return re.sub(r",\s*([}\]])", r"\1", "".join(out))
