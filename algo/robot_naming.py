"""Общая генерация идентификаторов роботов и шаблонов.

Раньше логика лежала в `web/instances_api.py`; Библиотеке нужен тот же
алгоритм, поэтому вынесли его в слой `algo`, чтобы не дублировать транслит
и проверку уникальности.
"""

from __future__ import annotations

import re
from typing import Callable

TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}


def slug(value: str) -> str:
    """Имя → латинский идентификатор, пригодный для журналов."""
    text = "".join(TRANSLIT.get(ch, ch) for ch in str(value).strip().lower())
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:40]


def generated_id(name: str, fallback: str, exists: Callable[[str], bool]) -> str:
    """Внутренний генератор id: по имени, с уникальным суффиксом."""
    base = slug(name) or slug(fallback)
    candidate, suffix = base, 2
    while exists(candidate):
        candidate, suffix = f"{base}-{suffix}", suffix + 1
    return candidate
