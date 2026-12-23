"""Перенесення ключів і пам'яті з Raven 0.1. Лише читає стару теку, нічого в ній не змінює."""

from __future__ import annotations

import shutil
from pathlib import Path

from raven.memory import Memory
from raven.settings import KEY_NAMES, Secrets


def import_from(folder: Path, secrets: Secrets, memory: Memory) -> str:
    """Повертає підсумок для користувача; самих ключів у ньому немає."""
    keys = facts = files = 0
    try:
        lines = (folder / ".env").read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeDecodeError):
        lines = []
    providers = {variable: provider for provider, variable in KEY_NAMES.items()}
    for line in lines:
        name, separator, value = line.strip().removeprefix("export ").partition("=")
        value = value.strip().strip("\"'")
        provider = providers.get(name.strip())
        if separator and provider and value and not secrets.get(provider):
            secrets.set(provider, value)
            keys += 1
    old = folder / "data" / "knowledge"
    for fact in Memory(old).facts() if old.is_dir() else []:
        try:
            facts += memory.remember(fact) == "Запам'ятав."
        except ValueError:
            continue
    for item in sorted(old.iterdir()) if old.is_dir() else []:
        target = memory.folder / item.name
        if item.is_file() and item.name != "info.txt" and not item.name.startswith(".") and not target.exists():
            shutil.copy2(item, target)
            files += 1
    if not (keys or facts or files):
        return "Нового для перенесення не знайдено."
    return f"Перенесено: ключів — {keys}, фактів — {facts}, документів — {files}."
