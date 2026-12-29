"""Програми, які пише Raven: зберігання, попередні версії, запуск в окремому процесі.

Справжньої ізоляції немає: запущена програма має права користувача. Тому запуск завжди
підтверджується, запитання перелічує помічені небезпечні можливості, а дозвіл діє лише
для того самого вмісту файла.
"""

from __future__ import annotations

import ast
import hashlib
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path

from raven import paths
from raven.memory import same_word
from raven.settings import write_private
from raven.system.base import child_environment

SUFFIXES = {"python": ".py", "html": ".html"}
KEEP_VERSIONS = 30
MAX_CODE = 200_000
WAIT_SECONDS = 15
OUTPUT_LIMIT = 6000
WINDOWED = {"tkinter", "turtle"}
NETWORK = {"socket", "urllib", "http", "ftplib", "smtplib", "imaplib", "poplib", "ssl", "xmlrpc",
           "webbrowser"}
PROCESSES = {"subprocess", "multiprocessing", "ctypes", "winreg", "pty"}
DELETING = {"remove", "unlink", "rmtree", "rmdir", "removedirs"}
WRITING = {"write_text", "write_bytes", "rename", "copy", "copyfile", "copytree", "move", "makedirs", "mkdir"}


class ProgramError(Exception):
    """Пояснення для користувача й моделі."""


@dataclass
class Run:
    text: str
    output: str = ""
    failed: bool = False


def digest(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


def check(code: str, language: str) -> None:
    if not code.strip():
        raise ProgramError("Код порожній.")
    if len(code) > MAX_CODE:
        raise ProgramError("Програма завелика.")
    if language == "python":
        try:
            compile(code, "program", "exec")
        except (SyntaxError, ValueError) as error:
            line = getattr(error, "lineno", None)
            raise ProgramError(f"Синтаксична помилка{f' у рядку {line}' if line else ''}: {error}. "
                               "Виправ код і збережи ще раз.") from error


def _modules(tree: ast.AST) -> set[str]:
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found |= {item.name.split(".")[0] for item in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            found.add(node.module.split(".")[0])
    return found


def _calls(tree: ast.AST) -> list[tuple[str, str, ast.Call]]:
    result = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Attribute):
                owner = node.func.value.id if isinstance(node.func.value, ast.Name) else ""
                result.append((owner, node.func.attr, node))
            elif isinstance(node.func, ast.Name):
                result.append(("", node.func.id, node))
    return result


def _opens_for_writing(call: ast.Call) -> bool:
    values = [*call.args[1:2], *(item.value for item in call.keywords if item.arg == "mode")]
    return any(isinstance(value, ast.Constant) and isinstance(value.value, str) and set(value.value) & set("wax+")
               for value in values)


def warnings(code: str) -> list[str]:
    """Що програма може зробити поза собою. Підказка людині, а не гарантія: код можна замаскувати."""
    tree = ast.parse(code)
    modules, calls = _modules(tree), _calls(tree)
    found = []
    if any(name in DELETING and owner not in ("set", "list") and (owner in ("os", "shutil") or name in ("unlink", "rmtree"))
           for owner, name, _ in calls):
        found.append("видаляє файли")
    if any((name == "open" and _opens_for_writing(call)) or name in WRITING and owner != "copy"
           for owner, name, call in calls):
        found.append("записує файли")
    if modules & NETWORK:
        found.append("звертається до інтернету")
    if modules & PROCESSES or any(owner == "os" and name in ("system", "popen", "startfile", "execv", "kill")
                                  for owner, name, _ in calls):
        found.append("запускає інші програми")
    if any(name in ("eval", "exec", "__import__") and not owner for owner, name, _ in calls):
        found.append("може виконувати довільний код")
    return found


def missing_modules(code: str) -> list[str]:
    """Сторонні бібліотеки, яких у вбудованому Python немає."""
    return sorted(name for name in _modules(ast.parse(code)) if name not in sys.stdlib_module_names)


def mode(code: str) -> str:
    """terminal — питає користувача, window — має власне вікно, capture — лише друкує результат."""
    tree = ast.parse(code)
    if _modules(tree) & WINDOWED:
        return "window"
    if "curses" in _modules(tree) or any(name == "input" and not owner for owner, name, _ in _calls(tree)):
        return "terminal"
    return "capture"


def interpreter() -> list[str]:
    if getattr(sys, "frozen", False):
        name = "raven-python.exe" if sys.platform == "win32" else "raven-python"
        return [str(Path(sys.executable).with_name(name))]
    return [sys.executable, "-I", str(Path(__file__).with_name("runner.py"))]


def _environment() -> dict[str, str]:
    """Ключі API та службові змінні Raven програмі не передаються."""
    return {name: value for name, value in child_environment().items()
            if not name.upper().endswith(("_API_KEY", "_TOKEN", "_SECRET")) and not name.startswith(("RAVEN_", "PYTHON"))}


class Programs:
    def __init__(self, folder: Path | None = None):
        self.folder = folder or paths.user_folder("Documents") / "Raven" / "Програми"
        self._running: dict[str, subprocess.Popen] = {}
        self._outputs: dict[str, str] = {}  # останній вивід: щоб модель бачила помилку, яку виправляє
        self._lock = threading.Lock()
        self._has_windows: bool | None = None

    # --- файли ---
    def list(self) -> list[Path]:
        if not self.folder.is_dir():
            return []
        found = [item for item in self.folder.iterdir() if item.suffix in SUFFIXES.values() and item.is_file()]
        return sorted(found, key=lambda item: item.stat().st_mtime, reverse=True)

    def find(self, name: str = "") -> Path:
        """Без назви — остання змінена: «запусти» одразу після створення."""
        programs = self.list()
        if not programs:
            raise ProgramError("Програм ще немає.")
        if not name:
            return programs[0]
        wanted = Path(name).stem.casefold() if Path(name).suffix in SUFFIXES.values() else name.casefold()
        exact = [item for item in programs if wanted in (item.stem.casefold(), item.name.casefold())]
        if exact:
            return exact[0]
        words = re.findall(r"\w+", wanted)
        close = [item for item in programs if words and all(
            any(same_word(word, other) for other in re.findall(r"\w+", item.stem.casefold())) for word in words)]
        if len(close) == 1:
            return close[0]
        names = ", ".join(item.stem for item in (close or programs)[:10])
        raise ProgramError(f"Не визначив, яка програма потрібна. Є: {names}.")

    def read(self, name: str = "") -> tuple[Path, str, str]:
        path = self.find(name)
        try:
            return path, path.read_text(encoding="utf-8-sig"), self._outputs.get(path.name, "")
        except (OSError, UnicodeDecodeError) as error:
            raise ProgramError("Не вдалося прочитати програму.") from error

    def create(self, name: str, code: str, language: str) -> Path:
        check(code, language)
        base = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", name).strip(" .")
        base = re.sub(r"\.(py|html)$", "", base, flags=re.IGNORECASE).strip()[:60] or "програма"
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self.folder / (base + SUFFIXES[language])
        if path.exists():
            raise ProgramError(f"Програма «{path.stem}» уже є. Щоб змінити її, скористайся edit_program; "
                               "для нової вибери іншу назву.")
        write_private(path, code.rstrip() + "\n")
        return path

    def _versions(self, path: Path) -> Path:
        return self.folder / ".версії" / path.name

    def _save(self, path: Path, code: str) -> None:
        versions = self._versions(path)
        versions.mkdir(parents=True, exist_ok=True)
        # Номер, а не час: на Windows дві швидкі зміни мають однаковий час, і одна версія затерла б іншу.
        number = max((int(item.name) for item in versions.iterdir() if item.name.isdigit()), default=0) + 1
        shutil.copy2(path, versions / f"{number:020d}")
        for old in sorted(versions.iterdir())[:-KEEP_VERSIONS]:
            old.unlink()
        write_private(path, code.rstrip() + "\n")

    def edit(self, name: str, old: str | None, new: str | None, code: str | None) -> tuple[Path, str]:
        """Заміна точного уривка або весь новий код. Попередня версія зберігається."""
        path, current, _ = self.read(name)
        if code is None:
            if not old or new is None:
                raise ProgramError("Передай old_text і new_text або весь новий code.")
            count = current.count(old)
            if count != 1:
                raise ProgramError("Уривка old_text у програмі немає: прочитай її через read_program." if not count else
                                   f"Уривок old_text трапляється {count} рази; візьми довший, щоб він був один.")
            code = current.replace(old, new)
        check(code, "python" if path.suffix == ".py" else "html")
        if code.rstrip() == current.rstrip():
            raise ProgramError("Код не змінився.")
        self._save(path, code)
        return path, code

    def undo(self, name: str = "") -> tuple[Path, str]:
        path = self.find(name)
        versions = sorted(self._versions(path).iterdir()) if self._versions(path).is_dir() else []
        if not versions:
            raise ProgramError("Попередньої версії немає.")
        code = versions[-1].read_text(encoding="utf-8")
        write_private(path, code)
        versions[-1].unlink()
        return path, code

    # --- запуск ---
    def unavailable(self, code: str) -> list[str]:
        missing = missing_modules(code)
        if _modules(ast.parse(code)) & WINDOWED and not self._windows():
            missing.append("tkinter")
        return missing

    def _windows(self) -> bool:
        """Чи є у вбудованому Python бібліотека вікон: не кожна збірка Python її має."""
        if self._has_windows is None:
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
                probe = Path(folder) / "probe.py"
                probe.write_text("import tkinter", encoding="utf-8")
                flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
                try:
                    self._has_windows = subprocess.run([*interpreter(), str(probe)], capture_output=True, timeout=15,
                                                       env=_environment(), **flags).returncode == 0
                except (OSError, subprocess.TimeoutExpired):
                    self._has_windows = False
        return self._has_windows

    def run(self, path: Path, expected: str) -> Run:
        code = path.read_text(encoding="utf-8-sig")
        if digest(code) != expected:
            raise ProgramError("Після запитання програма змінилася. Попроси запустити її ще раз.")
        kind = mode(code)
        if kind == "terminal":
            self._terminal(path)
            return Run(f"Відкрив «{path.stem}» у вікні термінала: вона чекає, що ти введеш.")
        return self._start(path, kind)

    def _start(self, path: Path, kind: str) -> Run:
        self.stop(path)
        options = {"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP} \
            if sys.platform == "win32" else {"start_new_session": True}
        with tempfile.TemporaryFile() as output:
            try:
                process = subprocess.Popen([*interpreter(), str(path)], cwd=self.folder, stdin=subprocess.DEVNULL,
                                           stdout=output, stderr=subprocess.STDOUT, env=_environment(), **options)
            except OSError as error:
                raise ProgramError("Не вдалося запустити вбудований Python.") from error
            with self._lock:
                self._running[path.name] = process
            try:
                process.wait(4 if kind == "window" else WAIT_SECONDS)
            except subprocess.TimeoutExpired:
                return Run(f"«{path.stem}» запущено, її вікно відкрито." if kind == "window" else
                           f"«{path.stem}» ще працює. Скажи «зупини програму», коли буде досить.", self._tail(output))
            text = self._tail(output)
        with self._lock:
            self._running.pop(path.name, None)
        self._outputs[path.name] = text
        if process.returncode:
            reason = text.strip().splitlines()[-1] if text.strip() else f"код {process.returncode}"
            return Run(f"Програма «{path.stem}» зупинилася з помилкою: {reason[:200]}. Виправити?", text, True)
        return Run(f"Програма «{path.stem}» виконалася." + ("" if text.strip() else " Вона нічого не вивела."), text)

    @staticmethod
    def _tail(output) -> str:
        size = output.seek(0, os.SEEK_END)
        output.seek(max(0, size - 4 * OUTPUT_LIMIT))
        return output.read().decode("utf-8", "replace").replace("\r\n", "\n")[-OUTPUT_LIMIT:]

    def _terminal(self, path: Path) -> None:
        command = [*interpreter(), "--pause", str(path)]
        if sys.platform == "win32":
            subprocess.Popen(command, cwd=self.folder, env=_environment(), creationflags=subprocess.CREATE_NEW_CONSOLE)
            return
        if sys.platform == "darwin":
            script = paths.sub("run") / "Програма.command"
            script.write_text(f"#!/bin/sh\ncd {shlex.quote(str(self.folder))}\nclear\n"
                              "exec env -i HOME=\"$HOME\" TERM=\"$TERM\" LANG=uk_UA.UTF-8 PATH=/usr/bin:/bin "
                              f"{shlex.join(command)}\n",
                              encoding="utf-8")
            script.chmod(0o700)
            subprocess.run(["open", "-a", "Terminal", str(script)], check=True, timeout=15)
            return
        for name, prefix in (("x-terminal-emulator", ["-e"]), ("gnome-terminal", ["--"]), ("konsole", ["-e"]),
                             ("xfce4-terminal", ["-x"]), ("xterm", ["-e"])):
            if shutil.which(name):
                subprocess.Popen([name, *prefix, *command], cwd=self.folder, env=_environment(), start_new_session=True)
                return
        raise ProgramError("Програмі потрібне вікно термінала, а його в системі не знайдено.")

    def stop(self, path: Path | None = None) -> list[str]:
        with self._lock:
            names = [name for name, process in self._running.items()
                     if process.poll() is None and (path is None or name == path.name)]
            processes = [self._running.pop(name) for name in names]
        for process in processes:
            try:
                if sys.platform == "win32":
                    process.terminate()
                else:
                    os.killpg(process.pid, signal.SIGTERM)
                process.wait(3)
            except subprocess.TimeoutExpired:
                process.kill()
            except ProcessLookupError:
                pass
        return [Path(name).stem for name in names]
