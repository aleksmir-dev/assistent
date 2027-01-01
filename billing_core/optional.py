# optional.py — опциональные межмодульные связи.

"""Соседние модули необязательны: если модуль не установлен в проекте,
его интеграция просто отключается, а модуль-потребитель работает дальше.

    from billing_core.optional import optional
    satellites = optional("satellites")      # модуль или None
    if satellites is not None:
        await satellites.orders.pending()

Имена — это имена модулей в ``app/core`` (из реестра имён neurocad-dev).
Пакет модулей можно переопределить переменной ``AAI_MODULES_PACKAGE``
(по умолчанию ``app.core``).
"""

from __future__ import annotations

import importlib
import os
from types import ModuleType

__all__ = ["optional", "modules_package"]


def modules_package() -> str:
    return os.environ.get("AAI_MODULES_PACKAGE", "app.core").strip() or "app.core"


def optional(name: str) -> ModuleType | None:
    """Модуль ``<package>.<name>`` (или его ``module``), если он подключён.

    Возвращает сам пакет-модуль, если он импортируется; иначе None.
    Пример: ``optional("satellites")`` → модуль ``app.core.satellites``.
    """
    package = modules_package()
    for candidate in (f"{package}.{name}",):
        try:
            return importlib.import_module(candidate)
        except Exception:  # noqa: BLE001 — модуль не подключён или сломан
            continue
    return None


def optional_attr(name: str, attr: str) -> object | None:
    """Атрибут модуля ``name`` (например ``orders``), если модуль подключён."""
    mod = optional(name)
    return getattr(mod, attr, None) if mod is not None else None
