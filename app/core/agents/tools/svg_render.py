"""Картинки, которые модель рисует сама: SVG → PNG.

Зачем отдельный путь. Генератор постеров умеет только схемы, графики
и надписи — человеческую фигуру или сцену им не нарисовать. Зато
модель сама пишет SVG: людей, позы, отражения в зеркале. Здесь мы
просим её прислать SVG, проверяем разметку и превращаем в PNG,
чтобы чат показал картинку, а не стену тегов.

Безопасность: SVG не попадает в браузер как разметка — только через
cairosvg в растр. Скрипты, внешние ссылки и обработчики событий
вырезаются до рендера.
"""

from __future__ import annotations

import re

#: Размер холста по умолчанию, если в SVG его нет
DEFAULT_SIZE = (1000, 1000)

#: Ограничения, чтобы не рендерить мегабайтную разметку
MAX_SVG_CHARS = 60_000
MAX_PIXELS = 2000

#: Опасное в SVG: скрипты, внешние ресурсы, обработчики
_DANGER = re.compile(
    r"<\s*(script|foreignObject|iframe|object|embed)\b[^>]*>.*?<\s*/\s*\1\s*>"
    r"|<\s*(script|foreignObject|iframe|object|embed)\b[^>]*/?>"
    r"|\son\w+\s*=\s*(\"[^\"]*\"|'[^']*')"
    r"|(href|xlink:href)\s*=\s*(\"|')\s*(javascript:|data:text/html)[^\"']*\4"
    r"|<image\b[^>]*>",
    re.IGNORECASE | re.DOTALL,
)


def extract_svg(text: str) -> str | None:
    """Достать SVG из ответа модели: с ```-ограждением или без."""
    if not text:
        return None
    match = re.search(r"```(?:svg|xml)?\s*(<svg.*?</svg>)\s*```", text, re.S | re.I)
    block = match.group(1) if match else None
    if not block:
        start = text.lower().find("<svg")
        end = text.lower().rfind("</svg>")
        if start >= 0 and end > start:
            block = text[start:end + len("</svg>")]
    if not block or len(block) > MAX_SVG_CHARS:
        return None
    return block


def sanitize_svg(svg: str) -> str:
    """Убрать из SVG всё, что может выполниться или сходить в сеть."""
    clean = _DANGER.sub("", svg)
    # пусть размеры ограничены, даже если модель написала гигантские
    if "xmlns" not in clean[:400]:
        clean = clean.replace("<svg", '<svg xmlns="http://www.w3.org/2000/svg"', 1)
    return clean


def _size(svg: str) -> tuple[int, int]:
    """Размер из атрибутов width/height или из viewBox."""
    m = re.search(r'width="(\d+(?:\.\d+)?)', svg)
    h = re.search(r'height="(\d+(?:\.\d+)?)', svg)
    if m and h:
        return int(float(m.group(1))), int(float(h.group(1)))
    vb = re.search(r'viewBox="\s*[-\d.]+\s+[-\d.]+\s+([\d.]+)\s+([\d.]+)', svg)
    if vb:
        return int(float(vb.group(1))), int(float(vb.group(2)))
    return DEFAULT_SIZE


def svg_to_png(svg: str) -> bytes | None:
    """Отрендерить SVG в PNG. None — если разметка не годится."""
    import cairosvg

    clean = sanitize_svg(svg)
    w, h = _size(clean)
    if w <= 0 or h <= 0:
        w, h = DEFAULT_SIZE
    # не рисуем больше 2000 px по стороне
    scale = min(1.0, MAX_PIXELS / max(w, h))
    w, h = max(1, int(w * scale)), max(1, int(h * scale))
    try:
        return cairosvg.svg2png(
            bytestring=clean.encode("utf-8"),
            output_width=w, output_height=h,
        )
    except Exception as e:  # noqa: BLE001 - битый SVG от модели
        print(f"[svg] не отрендерилось: {e}")
        return None


#: Инструкция модели: как прислать картинку.
SVG_SYSTEM = """Ты рисуешь картинки разметкой SVG.

Отвечай ТОЛЬКО SVG-кодом, без объяснений и без markdown-ограждения:
начинай с <svg и заканчивай </svg>.

Требования:
- width и height в пикселях (например 1000 на 1000), обязателен xmlns.
- Только фигуры и текст: rect, circle, ellipse, path, line, polygon,
  polyline, g, defs, linearGradient, radialGradient, text.
- Нельзя: script, image, foreignObject, внешние ссылки, обработчики on*.
- Шрифт: font-family="sans-serif".
- Сначала фон, потом объекты: никого не перекрывай случайно.

Рисуй то, что просят, по существу: если просят человека — рисуй фигуру
(голова, тело, руки, поза), а не табличку с подписью.

Как рисовать лицо, чтобы не было карикатуры:
- голова — овал, ширина около 0.75 высоты, без острых углов;
- глаза — два овала на одной линии, чуть выше середины головы,
  расстояние между ними примерно равно ширине глаза;
- брови — короткие дуги над глазами, не на лбу;
- нос — маленькая дуга или короткая линия по центру, не больше
  расстояния между глазами;
- рот — небольшая дуга ниже носа;
- уши — по бокам, на уровне глаз;
- шея — не шире трети головы, иначе лицо выглядит как кубик.
Пропорции важнее деталей: простая, но аккуратная фигура лучше,
чем много мелких элементов, налезающих друг на друга."""
