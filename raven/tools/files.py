"""Файли: пошук, відкриття, читання й створення нотаток. Нічого не видаляє й не перезаписує."""

from __future__ import annotations

import os
import re
import time
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from raven import paths
from raven.tools.base import Context, Result, Risk, Tool, ToolError
from raven.tools.computer import guarded, text

READABLE = {".txt", ".md", ".csv", ".log", ".json", ".xml", ".html", ".htm", ".py", ".ini", ".yaml", ".yml", ".docx",
            ".pdf", ".rtf"}
# Відкриття такого файла запускає код, тому голосом це недоступно.
EXECUTABLE = {".app", ".bat", ".bin", ".cmd", ".com", ".command", ".cpl", ".desktop", ".dmg", ".exe", ".hta", ".jar",
              ".js", ".jse", ".lnk", ".msc", ".msi", ".msix", ".pif", ".pkg", ".ps1", ".py", ".pyw", ".reg", ".run",
              ".scpt", ".scr", ".sh", ".tool", ".url", ".vb", ".vbe", ".vbs", ".webloc", ".workflow", ".ws", ".wsf",
              ".wsh", ".zsh", ".appimage", ".deb", ".rpm", ".terminal", ".inetloc", ".fileloc", ".appref-ms"}
SKIP = {"node_modules", "__pycache__", "venv", "Library", "AppData"}
MAX_BYTES = 25_000_000
MAX_TEXT = 14_000


def stem_words(value: str) -> list[str]:
    return [word[:max(4, len(word) - 2)] if len(word) > 5 else word for word in re.findall(r"\w+", value.lower())]


class Files:
    def __init__(self, folders: list[Path], knowledge: Path):
        self.folders, self.knowledge = folders, knowledge

    def search(self, query: str, readable_only: bool = False, limit: int = 8, budget: float = 6) -> list[Path]:
        """Назва збігається з розширенням або без нього: «тест», «тест.docx» і «тест docx» — той самий файл."""
        wanted = " ".join(re.findall(r"\w+", query.lower()))
        words = stem_words(query)
        if not words:
            return []
        deadline = time.monotonic() + budget
        scored: list[tuple[int, float, Path]] = []
        seen: set[Path] = set()
        for folder in [self.knowledge, *self.folders]:
            for current, directories, names in os.walk(folder):
                directories[:] = [item for item in directories if not item.startswith(".") and item not in SKIP
                                  and not item.endswith((".app", ".photoslibrary"))]
                if time.monotonic() > deadline:
                    break
                for name in names:
                    path = Path(current, name)
                    suffix = path.suffix.lower()
                    if name.startswith((".", "~$")) or (readable_only and suffix not in READABLE) or path in seen:
                        continue
                    seen.add(path)
                    full = " ".join(re.findall(r"\w+", name.lower()))
                    bare = " ".join(re.findall(r"\w+", path.stem.lower()))
                    if wanted in (full, bare):
                        rank = 0
                    elif all(any(part.startswith(word) for part in full.split()) for word in words):
                        rank = 1
                    else:
                        continue
                    try:
                        scored.append((rank, -path.stat().st_mtime, path))
                    except OSError:
                        continue
        return [item[2] for item in sorted(scored, key=lambda item: item[:2])[:limit]]

    def one(self, query: str, readable_only: bool = False) -> Path:
        path = Path(query).expanduser()
        if path.is_absolute():
            resolved = path.resolve()
            if not any(resolved.is_relative_to(folder.resolve()) for folder in [self.knowledge, *self.folders]):
                raise ToolError("Працюю лише з Документами, Робочим столом, Завантаженнями, Зображеннями й текою знань.")
            if not resolved.is_file():
                raise ToolError("Такого файла вже немає.")
            return resolved
        found = self.search(query, readable_only)
        if not found:
            raise ToolError(f"Не знайшов файла «{query}» у Документах, на Робочому столі та в Завантаженнях.")
        exact = [item for item in found if item.stem.lower() == Path(query).stem.lower()]
        if len(exact) == 1 or len(found) == 1:
            return (exact or found)[0]
        raise ToolError("Підходить кілька файлів, уточни в користувача, який саме:\n" + "\n".join(map(str, found)))


def read_text(path: Path) -> str:
    """Текст документа. Кидає ToolError з причиною, а не повертає порожнечу."""
    if path.suffix.lower() not in READABLE:
        raise ToolError(f"Формат {path.suffix or 'без розширення'} я не читаю.")
    try:
        if path.stat().st_size > MAX_BYTES:
            raise ToolError("Файл завеликий, понад 25 МБ.")
        suffix = path.suffix.lower()
        if suffix == ".docx":
            value = _docx(path)
        elif suffix == ".pdf":
            value = _pdf(path)
        else:
            raw = path.read_bytes()
            for encoding in ("utf-8-sig", "cp1251"):
                try:
                    value = raw.decode(encoding)
                    break
                except UnicodeDecodeError:
                    continue
            else:
                raise ToolError("Не вдалося розпізнати кодування файла.")
            if suffix in (".html", ".htm"):
                from raven.tools.web import page_text

                value = page_text(value)[1]
            elif suffix == ".rtf":
                value = re.sub(r"\\'[0-9a-f]{2}|\\[a-z]+-?\d* ?|[{}]", "", value)
    except OSError as error:
        raise ToolError("Немає доступу до файла.") from error
    if not value.strip():
        raise ToolError("У файлі немає тексту; можливо, це скан.")
    return value


def _docx(path: Path) -> str:
    space = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    try:
        with zipfile.ZipFile(path) as archive:
            if archive.getinfo("word/document.xml").file_size > 4 * MAX_BYTES:
                raise ToolError("Документ завеликий.")
            root = ElementTree.fromstring(archive.read("word/document.xml"))
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError) as error:
        raise ToolError("Документ Word пошкоджено.") from error
    lines = []
    for paragraph in root.iter(space + "p"):
        parts = {space + "t": lambda item: item.text or "", space + "tab": lambda _: "\t", space + "br": lambda _: "\n"}
        lines.append("".join(parts[item.tag](item) for item in paragraph.iter() if item.tag in parts))
    return "\n".join(lines)


def _pdf(path: Path) -> str:
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError

    try:
        pieces, size = [], 0
        for page in PdfReader(path).pages:
            pieces.append(page.extract_text() or "")
            size += len(pieces[-1])
            if size > 20 * MAX_TEXT:
                break
        return "\n".join(pieces)
    except (PyPdfError, ValueError, KeyError) as error:
        raise ToolError("PDF пошкоджено або захищено паролем.") from error


def excerpt(value: str, question: str) -> tuple[str, bool]:
    """Для довгого документа — початок і абзаци, найближчі до запитання."""
    value = re.sub(r"\n{3,}", "\n\n", value).strip()
    if len(value) <= MAX_TEXT:
        return value, False
    words = set(stem_words(question))
    chunks = [value[start:start + 1500] for start in range(0, len(value), 1500)]
    ranked = sorted(range(1, len(chunks)), key=lambda number: (
        -sum(chunks[number].lower().count(word) for word in words), number))
    chosen = sorted([0, *ranked[:MAX_TEXT // 1500 - 1]])
    return "\n[…]\n".join(chunks[number] for number in chosen), True


def file_tools(context: Context) -> list[Tool]:
    files = Files([paths.user_folder(kind) for kind in ("Documents", "Desktop", "Downloads", "Pictures")],
                  context.memory.folder)

    def find_files(query: str) -> Result:
        found = files.search(query)
        return Result("\n".join(map(str, found)) or "Нічого не знайшов.", untrusted=bool(found))

    def open_file(name: str) -> str:
        path = files.one(name)
        if path.suffix.lower() in EXECUTABLE or (not path.suffix and os.access(path, os.X_OK)):
            raise ToolError("Це програма або сценарій. Такі файли запускай сам.")
        context.system.open_path(path)
        return f"Відкриваю файл {path.name}."

    def read_document(name: str, question: str = "") -> Result:
        path = files.one(name, readable_only=True)
        value, shortened = excerpt(read_text(path), question)
        note = "Документ довгий, нижче лише початок і найближчі до запитання уривки.\n" if shortened else ""
        return Result(f"Файл {path.name}.\n{note}{value}", untrusted=True)

    def create_note(title: str, content: str) -> str:
        folder = paths.user_folder("Documents") / "Raven"
        folder.mkdir(parents=True, exist_ok=True)
        base = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", title).strip(" .")[:80] or "Нотатка"
        for number in range(1, 1000):
            path = folder / f"{base}{'' if number == 1 else f' {number}'}.txt"
            try:
                with open(path, "x", encoding="utf-8") as handle:  # «x» не дає перезаписати наявне
                    handle.write(content.rstrip() + "\n")
                return f"Створив файл {path}"
            except FileExistsError:
                continue
        raise ToolError("Забагато нотаток з такою назвою.")

    return [
        Tool("find_files", "Знайти файли за назвою в Документах, на Робочому столі, у Завантаженнях і Зображеннях.",
             find_files, {"query": text("Назва або її частина")}, ("query",), status="Шукаю файл"),
        Tool("open_file", "Відкрити файл у його звичайній програмі.", guarded(open_file),
             {"name": text("Назва файла або повний шлях із find_files")}, ("name",), Risk.ACT),
        Tool("read_document", "Прочитати вміст документа (Word, PDF, текст), щоб відповісти за ним.", read_document,
             {"name": text("Назва файла або повний шлях"), "question": text("Що саме цікавить користувача")},
             ("name",), status="Читаю документ"),
        Tool("create_note", "Створити новий текстовий файл у Документах, тека Raven.", create_note,
             {"title": text("Назва"), "content": text("Повний текст")}, ("title", "content"), Risk.ACT),
    ]
