# -*- coding: utf-8 -*-
"""Слово активації: лише фільтр входу мовлення, ніколи не дозвіл на дію.

Вимкнено за замовчуванням. Увімкнене: звичайна фраза без «Рейвен …» відкидається, якщо не
триває розмовне вікно після попередньої репліки. Відповіді на підтвердження сюди не проходять:
їх слухає окремий шлях з власною кореляцією. Прибране слово не змінює решту тексту.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

_NAMES = ("рейвен", "raven")
_MIN_RATIO = 0.72
_WORD = re.compile(r"[\w'’]+", re.UNICODE)


def _is_name(word: str) -> bool:
    word = word.casefold()
    if len(word) < 4:
        return False
    return any(SequenceMatcher(None, word, name).ratio() >= _MIN_RATIO for name in _NAMES)


def split_wake_word(text: str):
    """(знайдено, решта тексту без слова та роздільників) для першого слова фрази."""
    match = _WORD.search(text or "")
    if match is None or text[:match.start()].strip():
        return False, text
    if not _is_name(match.group(0)):
        return False, text
    return True, text[match.end():].lstrip(" ,.:;!?-—").strip()


class WakeWordGate:
    def __init__(self, enabled: bool = False, window_seconds: float = 20.0):
        self.enabled = bool(enabled)
        self.window_seconds = float(window_seconds)
        self._open_until = 0.0

    def touch(self, now: float) -> None:
        """Продовжити розмовне вікно (після прийнятої фрази й після відповіді Raven)."""
        self._open_until = now + self.window_seconds

    def accept(self, text: str, now: float):
        """Текст для обробки, '' (лише слово активації) або None (відкинути)."""
        if not self.enabled:
            return text
        found, rest = split_wake_word(text)
        if found:
            self.touch(now)
            return rest
        if now < self._open_until:
            self.touch(now)
            return text
        return None
