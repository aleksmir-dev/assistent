"""Сборка презентаций PPTX из JSON.

Чат не пишет XML и не работает с файлами напрямую: он присылает
описание слайдов словами, а файл собирает этот модуль.

Картинок нет — на их месте рамка с подсказкой, что на ней должно быть.
Так же на слайдах с диаграммой: подсказка вместо пустоты. Это честно:
человек видит, что дорисовать самому, и презентация уже готова по тексту.

Ожидаемый JSON:

    {
      "title": "Заголовок презентации",
      "subtitle": "подзаголовок (необязательно)",
      "author": "Автор (необязательно)",
      "slides": [
        {
          "title": "Как называется слайд",
          "bullets": ["пункт", "пункт"],
          "image_hint": "что изобразить на картинке"
        }
      ]
    }
"""

from __future__ import annotations

import io
import re
from typing import Any

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN
from pptx.util import Emu, Inches, Pt

#: Ограничения, чтобы огромный JSON не убил память
MAX_SLIDES = 40
MAX_BULLETS = 8
MAX_TEXT = 300

#: Цвета оформления
INK = RGBColor(0x1A, 0x22, 0x33)
MUTED = RGBColor(0x5A, 0x64, 0x78)
ACCENT = RGBColor(0x3B, 0x5B, 0xDB)
HINT_BG = RGBColor(0xEE, 0xF2, 0xFB)
HINT_LINE = RGBColor(0x9D, 0xB4, 0xE8)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)


def _clean(value: Any, limit: int = MAX_TEXT) -> str:
    """Текст из JSON: убрать markdown-звёздочки и лишние пробелы."""
    text = str(value or "")
    text = re.sub(r"[*_`#]+", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def _lines(value: Any) -> list[str]:
    """Список пунктов: строка или массив строк."""
    if isinstance(value, str):
        parts = [p for p in re.split(r"[\n;•]+", value)]
    elif isinstance(value, list):
        parts = [str(p) for p in value]
    else:
        parts = []
    out = [_clean(p) for p in parts]
    return [p for p in out if p][:MAX_BULLETS]


def _hint_box(slide, left, top, width, height, hint: str) -> None:
    """Рамка-заглушка: место под картинку с подсказкой."""
    box = slide.shapes.add_shape(1, left, top, width, height)  # 1 = прямоугольник
    box.fill.solid()
    box.fill.fore_color.rgb = HINT_BG
    box.line.color.rgb = HINT_LINE
    box.line.width = Pt(1.25)

    tf = box.text_frame
    tf.word_wrap = True
    tf.margin_left = Inches(0.15)
    tf.margin_right = Inches(0.15)
    para = tf.paragraphs[0]
    para.alignment = PP_ALIGN.CENTER
    run = para.add_run()
    run.text = "Иллюстрация: " + _clean(hint, 160)
    run.font.size = Pt(12)
    run.font.color.rgb = MUTED
    run.font.italic = True


def _title_slide(prs: Presentation, data: dict) -> None:
    slide = prs.slides.add_slide(prs.slide_layouts[6])  # пустой макет
    background = slide.background
    background.fill.solid()
    background.fill.fore_color.rgb = ACCENT

    title = _clean(data.get("title") or "Презентация", 120)
    subtitle = _clean(data.get("subtitle"), 160)
    author = _clean(data.get("author"), 80)

    box = slide.shapes.add_textbox(Inches(0.9), Inches(2.1), Inches(8.4), Inches(1.6))
    tf = box.text_frame
    tf.word_wrap = True
    p = tf.paragraphs[0]
    r = p.add_run()
    r.text = title
    r.font.size = Pt(40)
    r.font.bold = True
    r.font.color.rgb = WHITE

    if subtitle:
        p2 = tf.add_paragraph()
        p2.space_before = Pt(10)
        r2 = p2.add_run()
        r2.text = subtitle
        r2.font.size = Pt(20)
        r2.font.color.rgb = RGBColor(0xDF, 0xE6, 0xFF)

    if author:
        p3 = tf.add_paragraph()
        p3.space_before = Pt(22)
        r3 = p3.add_run()
        r3.text = author
        r3.font.size = Pt(13)
        r3.font.color.rgb = RGBColor(0xC8, 0xD4, 0xFF)


def _content_slide(prs: Presentation, item: dict, number: int) -> None:
    slide = prs.slides.add_slide(prs.slide_layouts[6])

    title = _clean(item.get("title") or f"Слайд {number}", 120)
    bullets = _lines(item.get("bullets") or item.get("text") or item.get("content"))
    hint = _clean(item.get("image_hint") or item.get("image") or item.get("picture"), 160)

    # Заголовок
    head = slide.shapes.add_textbox(Inches(0.6), Inches(0.42), Inches(8.8), Inches(0.9))
    htf = head.text_frame
    htf.word_wrap = True
    hp = htf.paragraphs[0]
    hr = hp.add_run()
    hr.text = title
    hr.font.size = Pt(26)
    hr.font.bold = True
    hr.font.color.rgb = INK

    # Полоса-акцент под заголовком
    line = slide.shapes.add_shape(1, Inches(0.62), Inches(1.26), Inches(1.1), Emu(45720))
    line.fill.solid()
    line.fill.fore_color.rgb = ACCENT
    line.line.fill.background()

    has_hint = bool(hint)
    body_width = Inches(4.7) if has_hint else Inches(8.8)

    if bullets:
        body = slide.shapes.add_textbox(Inches(0.65), Inches(1.65), body_width, Inches(4.4))
        btf = body.text_frame
        btf.word_wrap = True
        for i, text in enumerate(bullets):
            p = btf.paragraphs[0] if i == 0 else btf.add_paragraph()
            p.space_after = Pt(8)
            run = p.add_run()
            run.text = "• " + text
            run.font.size = Pt(16)
            run.font.color.rgb = INK

    if has_hint:
        _hint_box(
            slide, Inches(5.55), Inches(1.65), Inches(3.85), Inches(4.2), hint,
        )


def build_pptx(data: dict) -> bytes:
    """Собрать .pptx из описания слайдов и вернуть байты файла."""
    prs = Presentation()
    prs.slide_width = Inches(10)
    prs.slide_height = Inches(5.63)

    _title_slide(prs, data)

    slides = data.get("slides")
    if not isinstance(slides, list):
        slides = []
    for i, item in enumerate(slides[:MAX_SLIDES], start=1):
        if isinstance(item, dict):
            _content_slide(prs, item, i)

    out = io.BytesIO()
    prs.save(out)
    return out.getvalue()


def slides_from_text(text: str) -> dict | None:
    """Разобрать JSON из ответа модели: с ```-ограждением или без."""
    import json

    if not text:
        return None
    match = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    raw = match.group(1) if match else None
    if raw is None:
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            return None
        raw = text[start:end + 1]
    try:
        data = json.loads(raw)
    except Exception:  # noqa: BLE001 - модель прислала битый JSON
        return None
    return data if isinstance(data, dict) else None


#: Инструкция модели: как описать презентацию.
PPTX_SYSTEM = """Ты собираешь структуру презентации. Отвечай ТОЛЬКО JSON без пояснений.

Формат:
{"title": "Название", "subtitle": "подзаголовок", "author": "",
 "slides": [{"title": "Заголовок слайда",
             "bullets": ["пункт", "пункт"],
             "image_hint": "что изобразить на картинке"}]}

Правила:
- 6–12 слайдов, в каждом 3–6 пунктов, пункт до 120 знаков.
- Пункты — короткие фразы по делу, без воды и без markdown.
- image_hint — одно предложение, что здесь уместно нарисовать;
  для слайдов без картинки оставь пустую строку.
- Никаких картинок и ссылок: только текст.
"""

#: Слова, после которых человеку нужна презентация.
_PPT_WORDS = ("презентац", "pptx", "слайд", "пауэрпоинт", "powerpoint")


def wants_presentation(text: str) -> bool:
    """Просят сделать презентацию?"""
    low = (text or "").lower()
    return any(w in low for w in _PPT_WORDS)


async def presentation_from_prompt(db, prompt: str, user_id: int, settings=None) -> bytes | None:
    """Попросить модель описать слайды и собрать .pptx."""
    from aai_core.llm import chat

    try:
        res = await chat(
            db, PPTX_SYSTEM, f"Сделай презентацию: {prompt[:900]}", settings=settings,
            temperature=0.5, max_tokens=3000, user_id=user_id, usage_kind="pptx",
        )
        data = slides_from_text(res.text or "")
        if not data or not data.get("slides"):
            print("[pptx] модель не описала слайды")
            return None
        from fastapi.concurrency import run_in_threadpool

        # python-pptx — синхронный и тяжёлый: собираем в потоке,
        # иначе сервер замирает на время сборки файла.
        blob = await run_in_threadpool(build_pptx, data)
        print(f"[pptx] собрано слайдов: {len(data.get('slides', []))}, {len(blob)} байт")
        return blob
    except Exception as e:  # noqa: BLE001
        print(f"[pptx] ошибка сборки: {e}")
        return None
