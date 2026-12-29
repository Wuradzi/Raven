"""Пам'ять: звичайний текстовий файл info.txt, який користувач може відкрити й виправити сам."""

from __future__ import annotations

import difflib
import re
import threading
from os.path import commonprefix
from pathlib import Path

from raven import paths
from raven.settings import write_private

SECRET = re.compile(r"парол|password|api.?ключ|api.?key|секретн\w+ ключ|пін.?код|\bpin\b|\bcvv\b|"
                    r"\b(?:sk|gsk|AIza|ghp)[-_A-Za-z0-9]{16,}|\b(?:\d[ -]?){15,18}\d\b", re.IGNORECASE)
LIMIT = 8000


def _words(text: str) -> list[str]:
    return [word for word in re.findall(r"[\w']+", text.lower().replace("’", "'")) if len(word) > 2]


def same_word(first: str, second: str) -> bool:
    """Форми одного слова: «кава» і «каву», «університет» і «університеті»."""
    shared = len(commonprefix([first, second]))
    return first == second or shared >= max(3, min(len(first), len(second)) - 2) and abs(len(first) - len(second)) <= 3


class Memory:
    def __init__(self, folder: Path | None = None):
        self.folder = folder or paths.knowledge_dir()
        self.path = self.folder / "info.txt"
        self._lock = threading.Lock()

    def facts(self) -> list[str]:
        try:
            text = self.path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError):
            return []
        return [line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]

    def _write(self, facts: list[str]) -> None:
        write_private(self.path, "\n".join(facts) + ("\n" if facts else ""))

    def remember(self, fact: str) -> str:
        fact = " ".join(fact.split()).strip()
        if not fact:
            raise ValueError("Немає що запам'ятовувати.")
        if len(fact) > 500:
            raise ValueError("Це задовго для одного факту.")
        if SECRET.search(fact):
            raise ValueError("Паролі, ключі та номери карток я не запам'ятовую.")
        with self._lock:
            facts = self.facts()
            if any(difflib.SequenceMatcher(None, fact.lower(), old.lower()).ratio() > 0.95 for old in facts):
                return "Я це вже пам'ятаю."
            self._write([*facts, fact])
        return "Запам'ятав."

    def matching(self, query: str) -> list[str]:
        """Рядки, де є всі змістовні слова запиту; без змістовних слів — нічого."""
        wanted = _words(query)
        return [fact for fact in self.facts()
                if wanted and all(any(same_word(word, other) for other in _words(fact)) for word in wanted)]

    def forget(self, exact: list[str]) -> int:
        """Видаляє лише ті самі рядки, які користувач бачив у запитанні."""
        with self._lock:
            facts = self.facts()
            kept = [fact for fact in facts if fact not in set(exact)]
            if len(kept) != len(facts):
                self._write(kept)
            return len(facts) - len(kept)

    def context(self) -> str:
        text = "\n".join(self.facts())
        return text if len(text) <= LIMIT else text[:LIMIT] + "\n(далі скорочено)"

    def files(self) -> list[str]:
        return sorted(item.name for item in self.folder.glob("*")
                      if item.is_file() and item.name != "info.txt" and not item.name.startswith("."))[:40]
