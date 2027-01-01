"""Инструмент «нарисуй картинку» для чата.

Как устроено
------------
Когда человек просит картинку, чат сначала вызывает модель с коротким
служебным промптом: она описывает картинку в JSON. Потом этот JSON
превращается в PNG обычной функцией из image_gen.

Почему так, а не «пусть LLM сгенерирует скрипт»
-----------------------------------------------
Чужой код мы не исполняем вообще. Модель отдаёт только данные:
тип картинки, цвета, подписи, числа. Всё остальное рисует наш код,
поэтому нет ни subprocess, ни песочницы — и незачем.

Нагрузка
--------
Рисование — синхронная C-библиотека, поэтому вызываем её в пуле
потоков: пока картинка строится, остальные запросы обслуживаются.
Семафор на несколько слотов бережёт память: каждый поток держит
около 30 МБ, а на сервере их не бесконечно.
"""

from __future__ import annotations

import asyncio
import json
import re

from starlette.concurrency import run_in_threadpool

from .image_gen import build_png

#: Сколько картинок рисуем одновременно. Больше — риск съесть память.
_SLOTS = 6

#: Очередь на рисование, общая на процесс
semaphore = asyncio.Semaphore(_SLOTS)

#: Слова, по которым понимаем, что просят картинку.
#: Намеренно узко: обычный вопрос про «нарисуй план» не должен
#: превращаться в картинку.
TRIGGERS = (
    "нарисуй", "нарисуйте", "сгенерир", "сделай картинку", "сделай скин",
    "создай скин", "создай картинку", "сделай постер", "сделай обложку",
    "сделай схему", "сделай график", "сделай диаграмму", "сделай иконку",
    "покажи как выглядит скин", "draw", "generate image",
    # векторная графика: так просят иллюстрацию (см. чат «Векторная анимация»)
    "векторн", "иллюстрац", "скетч", "эскиз", "сделай рисунок",
    "создай рисунок", "нарисуй рисунок", "нарисуй девочку", "нарисуй мальчика",
    "нарисуй девушку", "нарисуй парня", "нарисуй человека",
    # аватарка, иллюстрация, «сделай новогодней» — тоже просьба картинки
    "аватарк", "аватар", "нарисуй мне", "сделай новогодн", "сделай красивее",
    "переделай картинк", "поправь картинк", "перерисуй",
)

#: Типы, которые умеет рисовать image_gen
KINDS = ("poster", "diagram", "chart", "skin", "icon")

SPEC_SYSTEM = """Ты — дизайнер. Описываешь картинку в JSON, а не словами.

Отвечай ТОЛЬКО JSON без пояснений и без markdown. Формат:
{
  "kind": "poster" | "diagram" | "chart" | "skin" | "icon",
  "title": "короткий заголовок до 60 знаков",
  "subtitle": "подзаголовок до 90 знаков, можно пустым",
  "palette": ["#RRGGBB", "#RRGGBB", "#RRGGBB", "#RRGGBB", "#RRGGBB"],
  "accent": "#RRGGBB",
  "elements": ["шаг 1", "шаг 2", "..."],
  "labels": ["подпись 1", "..."],
  "values": [3, 7, 5]
}

Какой тип выбирать:
- skin   — скин Minecraft или пиксель-арт;
- chart  — график, статистика, сравнение чисел (нужны values и labels);
- diagram — схема, алгоритм, блок-схема, последовательность шагов;
- poster — обложка, постер, титульный лист, открытка;
- icon   — иконка, аватар, логотип-плитка.

Правила:
- palette: ровно 5 цветов в HEX. Первый — основной, второй — тёмный,
  третий — фон, четвёртый — текст, пятый — светлая подложка.
- Все цвета строго #RRGGBB, без слов вроде red или blue.
- elements и labels — не больше 8 пунктов.
- values — только числа, не больше 12.
- Пиши по-русски, если человек писал по-русски.
"""


def looks_like_image_request(text: str) -> bool:
    """Просит ли человек картинку."""
    low = (text or "").lower()
    return any(t in low for t in TRIGGERS)


def _extract_json(raw: str) -> dict | None:
    """Достать JSON из ответа модели, даже если он в ```json```."""
    if not raw:
        return None
    text = raw.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    if fence:
        text = fence.group(1)
    else:
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            text = text[start:end + 1]
    try:
        data = json.loads(text)
    except Exception:  # noqa: BLE001
        return None
    return data if isinstance(data, dict) else None


def _sanitize(spec: dict) -> dict:
    """Довести спецификацию до вида, который не сломает рисование."""
    kind = str(spec.get("kind") or "poster").lower()
    if kind not in KINDS:
        kind = "poster"

    palette = spec.get("palette")
    if not isinstance(palette, list):
        palette = []

    elements = spec.get("elements")
    if not isinstance(elements, list):
        elements = []
    labels = spec.get("labels")
    if not isinstance(labels, list):
        labels = []
    values = spec.get("values")
    if not isinstance(values, list):
        values = []

    return {
        "kind": kind,
        "title": str(spec.get("title") or "")[:60],
        "subtitle": str(spec.get("subtitle") or "")[:90],
        "palette": [str(c)[:9] for c in palette[:5]],
        "accent": str(spec.get("accent") or "")[:9],
        "elements": [str(e)[:40] for e in elements[:8]],
        "labels": [str(x)[:12] for x in labels[:12]],
        "values": [v for v in values[:12] if isinstance(v, (int, float))],
    }


async def make_image(spec: dict) -> bytes:
    """Нарисовать картинку, не блокируя остальные запросы."""
    clean = _sanitize(spec)
    async with semaphore:
        return await run_in_threadpool(build_png, clean)


async def spec_from_prompt(db, prompt: str, user_id: int, settings=None) -> dict | None:
    """Попросить модель описать картинку в JSON.

    Отдельный короткий вызов: основной чат не трогаем, чтобы не
    ломать его поток и лимиты.
    """
    from aai_core.llm import chat

    try:
        res = await chat(
            db,
            SPEC_SYSTEM,
            f"Запрос человека: {prompt[:800]}",
            settings=settings,
            json_mode=True,
            temperature=0.6,
            max_tokens=700,
            user_id=user_id,
        )
        return _extract_json(res.text)
    except Exception as e:  # noqa: BLE001
        print(f"[draw] модель не описала картинку: {e}")
        return None


#: Слова, после которых нужен настоящий рисунок, а не постер с текстом.
_FIGURE_WORDS = (
    "девушк", "парн", "человек", "люди", "он ", "она ", "себя", "персонаж",
    "мальчик", "девочк", "мужчин", "женщин", "фигур", "портрет", "лицо",
    "зеркал", "сцен", "пейзаж", "природ", "комнат", "город", "пёс", "кот",
    # обложки и предметные сюжеты: постер их не соберёт, нужен рисунок
    "обложк", "слайд", "клетк", "лист", "листь", "цвет", "растен",
    "дерев", "микроскоп", "молекул", "атом", "схем", "скелет", "сердц",
    "космос", "планет", "звезд", "звёзд",
)


def needs_figure(prompt: str) -> bool:
    """Нужен ли рисунок живого объекта, который постером не сделать."""
    low = (prompt or "").lower()
    return any(w in low for w in _FIGURE_WORDS)


async def svg_from_prompt(db, prompt: str, user_id: int, settings=None) -> bytes | None:
    """Попросить модель нарисовать SVG и перевести его в PNG.

    Это второй путь рисования: генератор постеров умеет только схемы
    и надписи, а человека или сцену можно нарисовать SVG-фигурами.
    """
    from aai_core.llm import chat
    from .svg_render import extract_svg, svg_to_png, SVG_SYSTEM

    # Модель иногда отвечает текстом вместо SVG или присылает битую
    # разметку. Пробуем ещё раз: без картинки лучше не отдавать ссылку
    # вовсе, чем показать «Картинка» на пустом месте.
    for attempt in range(1, 3):
        try:
            res = await chat(
                db,
                SVG_SYSTEM,
                f"Нарисуй: {prompt[:800]}",
                settings=settings,
                temperature=0.7,
                max_tokens=3000,
                user_id=user_id,
            )
            svg = extract_svg(res.text or "")
            if not svg:
                print(f"[svg] попытка {attempt}: модель не прислала SVG")
                continue
            # cairosvg грузит процессор: в потоке, иначе сервер
            # замирает и health-check падает с «сайт висит».
            async with semaphore:
                png = await run_in_threadpool(svg_to_png, svg)
            # пустой холст не считается картинкой
            if png and len(png) > 2000:
                print(f"[svg] нарисовано, {len(png)} байт (попытка {attempt})")
                return png
            print(f"[svg] попытка {attempt}: рендер пустой")
        except Exception as e:  # noqa: BLE001
            print(f"[svg] попытка {attempt}: {e}")
    return None
