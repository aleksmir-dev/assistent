"""Рисование картинок по описанию из чата — SVG → PNG.

Как работает
------------
Модель НЕ пишет код. Она возвращает JSON со схемой картинки:

    {"kind": "diagram", "title": "...", "palette": [...], "elements": [...]}

Сервер сам собирает из этого SVG и переводит в PNG. Код модели
никогда не исполняется, поэтому здесь нет ни subprocess, ни
песочницы: риск сводится к «некрасиво», а не «украли данные».

Что умеем
---------
* diagram — блок-схема алгоритма
* chart   — столбцы / линия по числам
* poster  — обложка с крупным заголовком
* skin    — скин Minecraft 64×64
* icon    — иконка-плитка

Почему SVG
----------
Он рисуется за миллисекунды и почти не занимает памяти. На сервере
с 668 МБ свободной RAM это единственный способ давать картинки
всем сразу.
"""

from __future__ import annotations

import io
import math
from xml.sax.saxutils import escape

#: Размеры вывода по типу картинки
SIZES = {
    "diagram": (1200, 800),
    "chart": (1200, 800),
    "poster": (1200, 900),
    "skin": (64, 64),
    "icon": (512, 512),
}

#: Сколько элементов максимум — защита от «нарисуй миллион линий»
MAX_ELEMENTS = 40

#: Безопасная палитра по умолчанию
DEFAULT_PALETTE = ["#3b5bdb", "#2a41a8", "#f4f7ff", "#17202e", "#e5ecff"]

#: Разрешённые символы в цвете — не даём вставить что-то кроме HEX
_HEX = set("0123456789abcdefABCDEF#")


def _color(value: str, fallback: str = "#3b5bdb") -> str:
    """Проверить цвет: принимаем только #RRGGBB."""
    v = (value or "").strip()
    if len(v) in (4, 7) and v.startswith("#") and set(v) <= _HEX:
        return v
    return fallback


def _num(value, default: float = 0, lo: float = -1e6, hi: float = 1e6) -> float:
    try:
        n = float(value)
    except (TypeError, ValueError):
        return default
    if math.isnan(n) or math.isinf(n):
        return default
    return max(lo, min(hi, n))



def _wrap(value, max_chars: int) -> list[str]:
    """Разбить подпись на строки по словам — иначе текст уезжает за край."""
    text = str(value or "").strip()
    if not text:
        return []
    words = text.split()
    lines: list[str] = []
    cur = ""
    for word in words:
        candidate = f"{cur} {word}".strip()
        if len(candidate) <= max_chars or not cur:
            cur = candidate
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines


def _fit_size(base: int, lines: int, floor: int = 18) -> int:
    """Чем больше строк, тем мельче шрифт — чтобы всё поместилось."""
    if lines <= 1:
        return base
    return max(floor, int(base / (1 + 0.35 * (lines - 1))))


def _text(value, limit: int = 120) -> str:
    return escape(str(value or "")[:limit])


# ---------------------------------------------------------------- постер
def _poster(spec: dict, w: int, h: int) -> str:
    p = [_color(c) for c in (spec.get("palette") or DEFAULT_PALETTE)][:5]
    while len(p) < 5:
        p.append(DEFAULT_PALETTE[len(p)])
    raw_title = str(spec.get("title") or "Заголовок")
    raw_sub = str(spec.get("subtitle") or "")
    # Ширина плашки — 84% холста; символов в строке считаем по ширине,
    # чтобы длинный заголовок переносился, а не уезжал за правый край.
    inner_w = int(w * 0.84) - int(w * 0.04) * 2
    title_lines = _wrap(raw_title[:120], max(10, inner_w // int(h * 0.055)))
    sub_lines = _wrap(raw_sub[:200], max(14, inner_w // int(h * 0.026)))

    t_size = _fit_size(int(h * 0.10), len(title_lines), floor=int(h * 0.045))
    t_line_h = int(t_size * 1.22)
    s_size = _fit_size(int(h * 0.045), len(sub_lines), floor=int(h * 0.026))
    s_line_h = int(s_size * 1.35)

    box_top = int(h * 0.28)
    box_h = int(h * 0.44)
    block_h = len(title_lines) * t_line_h + (16 if sub_lines else 0) + len(sub_lines) * s_line_h
    # вертикально центруем весь блок текста внутри плашки
    y = box_top + (box_h - block_h) // 2 + t_size

    parts = [
        f'<rect width="{w}" height="{h}" fill="{p[2]}"/>',
        f'<rect x="0" y="0" width="{w}" height="{int(h * 0.12)}" fill="{p[0]}"/>',
        f'<rect x="{int(w * 0.08)}" y="{box_top}" width="{int(w * 0.84)}" '
        f'height="{box_h}" rx="28" fill="{p[4]}"/>',
    ]
    for line in title_lines:
        parts.append(
            f'<text x="{int(w * 0.12)}" y="{y}" font-family="sans-serif" '
            f'font-size="{t_size}" font-weight="700" fill="{p[3]}">'
            f'{_text(line, 200)}</text>'
        )
        y += t_line_h
    if sub_lines:
        # заголовок закончился на y - t_line_h, отступаем и ставим подзаголовок
        y = y - t_line_h + int(t_size * 0.55) + s_size
        for line in sub_lines:
            parts.append(
                f'<text x="{int(w * 0.12)}" y="{y}" font-family="sans-serif" '
                f'font-size="{s_size}" fill="{p[1]}">{_text(line, 200)}</text>'
            )
            y += s_line_h
    parts.append(
        f'<rect x="{int(w * 0.12)}" y="{int(h * 0.82)}" width="{int(w * 0.24)}" '
        f'height="10" rx="5" fill="{p[0]}"/>'
    )
    return "".join(parts)


# ---------------------------------------------------------------- схема
def _diagram(spec: dict, w: int, h: int) -> str:
    p = [_color(c) for c in (spec.get("palette") or DEFAULT_PALETTE)]
    while len(p) < 5:
        p.append(DEFAULT_PALETTE[len(p)])
    items = [str(x)[:40] for x in (spec.get("elements") or [])][:8]
    if not items:
        items = ["Начало", "Шаг", "Условие", "Действие", "Конец"]
    n = len(items)
    bw, bh = int(w * 0.6), 74
    gap = max(28, (h - 80 - n * bh) // max(1, n - 1) if n > 1 else 40)
    top = (h - (n * bh + (n - 1) * gap)) // 2
    x = (w - bw) // 2
    parts = [f'<rect width="{w}" height="{h}" fill="{p[2]}"/>']
    for i, label in enumerate(items):
        y = top + i * (bh + gap)
        fill = p[4] if i % 2 == 0 else "#ffffff"
        stroke = p[0] if i not in (0, n - 1) else p[1]
        parts.append(
            f'<rect x="{x}" y="{y}" width="{bw}" height="{bh}" rx="14" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="2"/>'
        )
        parts.append(
            f'<text x="{x + bw // 2}" y="{y + bh // 2 + 7}" text-anchor="middle" '
            f'font-family="sans-serif" font-size="26" fill="{p[3]}">{_text(label)}</text>'
        )
        if i < n - 1:
            y2 = y + bh
            parts.append(
                f'<line x1="{x + bw // 2}" y1="{y2}" x2="{x + bw // 2}" '
                f'y2="{y2 + gap}" stroke="{p[0]}" stroke-width="3"/>'
            )
            parts.append(
                f'<polygon points="{x + bw // 2 - 8},{y2 + gap - 10} '
                f'{x + bw // 2 + 8},{y2 + gap - 10} '
                f'{x + bw // 2},{y2 + gap}" fill="{p[0]}"/>'
            )
    return "".join(parts)


# ---------------------------------------------------------------- график
def _chart(spec: dict, w: int, h: int) -> str:
    p = [_color(c) for c in (spec.get("palette") or DEFAULT_PALETTE)]
    while len(p) < 5:
        p.append(DEFAULT_PALETTE[len(p)])
    series = [v for v in (spec.get("values") or []) if v is not None][:12]
    labels = [str(x)[:12] for x in (spec.get("labels") or [])][:12]
    if not series:
        series = [3, 7, 5, 9, 6]
    nums = [_num(v, 0, -1e6, 1e6) for v in series]
    hi = max(nums + [1])
    lo = min(nums + [0])
    span = (hi - lo) or 1
    pad_l, pad_r, pad_t, pad_b = 90, 40, 60, 90
    cw, ch = w - pad_l - pad_r, h - pad_t - pad_b
    parts = [f'<rect width="{w}" height="{h}" fill="#ffffff"/>']
    title = spec.get("title")
    if title:
        parts.append(
            f'<text x="{pad_l}" y="42" font-family="sans-serif" font-size="26" '
            f'font-weight="700" fill="{p[3]}">{_text(title, 60)}</text>'
        )
    parts.append(
        f'<line x1="{pad_l}" y1="{pad_t + ch}" x2="{pad_l + cw}" '
        f'y2="{pad_t + ch}" stroke="#c9d2e3" stroke-width="2"/>'
    )
    n = len(nums)
    step = cw / max(1, n)
    bar_w = min(80, step * 0.6)
    for i, v in enumerate(nums):
        bh = max(2, int((v - lo) / span * ch))
        x = pad_l + i * step + (step - bar_w) / 2
        y = pad_t + ch - bh
        parts.append(
            f'<rect x="{int(x)}" y="{int(y)}" width="{int(bar_w)}" '
            f'height="{int(bh)}" rx="6" fill="{p[0] if i % 2 == 0 else p[1]}"/>'
        )
        parts.append(
            f'<text x="{int(x + bar_w / 2)}" y="{int(y - 10)}" text-anchor="middle" '
            f'font-family="sans-serif" font-size="18" fill="{p[3]}">{v:g}</text>'
        )
        if i < len(labels):
            parts.append(
                f'<text x="{int(x + bar_w / 2)}" y="{pad_t + ch + 28}" '
                f'text-anchor="middle" font-family="sans-serif" font-size="16" '
                f'fill="#6b7280">{_text(labels[i])}</text>'
            )
    return "".join(parts)


# ---------------------------------------------------------------- скин
def _skin(spec: dict, w: int, h: int) -> str:
    """Скин Minecraft 64×64 в правильной раскладке.

    В формате скина развёртка человека: голова, тело, руки и ноги
    нарисованы прямоугольниками в строго заданных координатах.
    Если рисовать «человечка», игра не примет файл, поэтому здесь
    именно развёртка.
    """
    p = [_color(c) for c in (spec.get("palette") or DEFAULT_PALETTE)]
    while len(p) < 5:
        p.append(DEFAULT_PALETTE[len(p)])
    head_c, body_c, arm_c, leg_c = p[0], p[1], p[2], p[3]
    acc = _color(spec.get("accent") or p[4], p[4])

    parts = [f'<rect width="64" height="64" fill="none"/>']

    def box(x, y, ww, hh, fill):
        parts.append(
            f'<rect x="{x}" y="{y}" width="{ww}" height="{hh}" fill="{fill}"/>'
        )

    # --- Голова: перед 8×8 (8,8), бок (0,8), верх (8,0) ---
    box(8, 8, 8, 8, head_c)      # лицо
    box(0, 8, 8, 8, head_c)      # бок головы
    box(8, 0, 8, 8, head_c)      # макушка
    # глаза на лице
    box(10, 12, 1, 1, acc)
    box(13, 12, 1, 1, acc)

    # --- Тело: перед 8×12 (20,20) ---
    box(20, 20, 8, 12, body_c)
    box(16, 20, 4, 12, body_c)   # бок тела

    # --- Руки: правая (44,20) 4×12, левая (36,52) 4×12 ---
    box(44, 20, 4, 12, arm_c)
    box(36, 52, 4, 12, arm_c)

    # --- Ноги: правая (4,20) 4×12, левая (20,52) 4×12 ---
    box(4, 20, 4, 12, leg_c)
    box(20, 52, 4, 12, leg_c)

    return "".join(parts)


# ---------------------------------------------------------------- иконка
def _icon(spec: dict, w: int, h: int) -> str:
    p = [_color(c) for c in (spec.get("palette") or DEFAULT_PALETTE)]
    while len(p) < 5:
        p.append(DEFAULT_PALETTE[len(p)])
    parts = [
        f'<rect width="{w}" height="{h}" rx="{w // 5}" fill="{p[0]}"/>',
        f'<circle cx="{w // 2}" cy="{h // 2}" r="{w // 4}" fill="{p[4]}"/>',
    ]
    letter = str(spec.get("title") or "A")[:2].upper()
    parts.append(
        f'<text x="{w // 2}" y="{h // 2 + w // 12}" text-anchor="middle" '
        f'font-family="sans-serif" font-size="{w // 3}" font-weight="800" '
        f'fill="{p[1]}">{_text(letter, 2)}</text>'
    )
    return "".join(parts)


_BUILDERS = {
    "poster": _poster,
    "diagram": _diagram,
    "chart": _chart,
    "skin": _skin,
    "icon": _icon,
}


def build_png(spec: dict, max_px: int = 1600) -> bytes:
    """Собрать PNG из описания. Бросает ValueError на пустом описании."""
    kind = str(spec.get("kind") or "poster").lower()
    if kind not in _BUILDERS:
        kind = "poster"
    w, h = SIZES[kind]
    # длинную сторону ограничиваем — не отдаём гигантские файлы
    scale = min(1.0, max_px / max(w, h))
    if scale < 1.0:
        w, h = int(w * scale), int(h * scale)

    elements = spec.get("elements") or []
    if isinstance(elements, list):
        spec["elements"] = elements[:MAX_ELEMENTS]

    body = _BUILDERS[kind](spec, w, h)
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
        f'viewBox="0 0 {w} {h}">{body}</svg>'
    )

    import cairosvg

    return cairosvg.svg2png(bytestring=svg.encode("utf-8"))
