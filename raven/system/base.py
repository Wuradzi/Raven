"""Спільний інтерфейс платформ, пошук програм за назвою та безпечний запуск процесів."""

from __future__ import annotations

import difflib
import os
import re
import subprocess
import sys
import webbrowser
from dataclasses import dataclass
from pathlib import Path


class ActionError(Exception):
    """Пояснення для користувача, чому дія не вдалася."""


@dataclass(frozen=True)
class App:
    name: str
    target: str  # шлях, ідентифікатор або .desktop-файл — залежно від платформи


# Українські назви, яких немає в системних каталогах програм.
ALIASES = {
    "калькулятор": ("calculator", "gnome calculator", "kcalc"), "браузер": ("safari", "google chrome", "firefox",
                                                                           "microsoft edge"),
    "хром": ("google chrome", "chromium"), "гугл хром": ("google chrome",), "едж": ("microsoft edge",),
    "файрфокс": ("firefox",), "сафарі": ("safari",), "телеграм": ("telegram", "telegram desktop"),
    "телега": ("telegram", "telegram desktop"), "вайбер": ("viber",), "ватсап": ("whatsapp",),
    "діскорд": ("discord",), "дискорд": ("discord",), "зум": ("zoom", "zoom.us", "zoom workplace"),
    "спотіфай": ("spotify",), "музика": ("music", "spotify"), "стім": ("steam",), "ворд": ("microsoft word", "word"),
    "ексель": ("microsoft excel", "excel"), "повер поінт": ("microsoft powerpoint", "powerpoint"),
    "нотатки": ("notes", "sticky notes"), "блокнот": ("notepad", "textedit", "text editor", "gedit"),
    "термінал": ("terminal", "windows terminal", "konsole"), "код": ("visual studio code",),
    "вс код": ("visual studio code",), "пошта": ("mail", "outlook", "thunderbird"),
    "календар": ("calendar",), "карти": ("maps",), "камера": ("photo booth", "camera"), "фото": ("photos",),
    "налаштування": ("system settings", "settings"), "параметри": ("settings", "system settings"),
    "фіндер": ("finder",), "провідник": ("file explorer", "finder", "files"), "файли": ("files", "finder"),
    "пейнт": ("paint",), "ютуб": ("youtube",), "магазин": ("app store", "microsoft store"),
}


def normalize(name: str) -> str:
    return re.sub(r"[^\w+.]+", " ", name.lower().replace("’", "'")).strip()


def find_app(query: str, apps: list[App]) -> App | None:
    """Точна назва, псевдонім, початок назви, а потім близька за написанням. Неоднозначне — None."""
    wanted = normalize(query)
    if not wanted:
        return None
    index: dict[str, App] = {}
    for app in apps:
        index.setdefault(normalize(app.name), app)
    for candidate in (wanted, *ALIASES.get(wanted, ())):
        if candidate in index:
            return index[candidate]
    if len(wanted) >= 3:
        partial = [app for name, app in index.items() if f" {wanted} " in f" {name} "]
        if len(partial) == 1:
            return partial[0]
    close = difflib.get_close_matches(wanted, list(index), n=2, cutoff=0.82)
    return index[close[0]] if len(close) == 1 else None


def child_environment() -> dict[str, str]:
    """Зібрана версія підміняє шляхи до бібліотек; чужим програмам потрібні початкові."""
    environment = dict(os.environ)
    for name in ("LD_LIBRARY_PATH", "QT_PLUGIN_PATH"):
        original = environment.pop(name + "_ORIG", None)
        if original:
            environment[name] = original
        elif getattr(sys, "frozen", False):
            environment.pop(name, None)
    return environment


def run(*command: str, timeout: float = 15, extra_environment: dict[str, str] | None = None) -> str:
    """Запуск без оболонки: аргументи не можуть стати командами."""
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=timeout,
                                env={**child_environment(), **(extra_environment or {})},
                                encoding="utf-8", errors="replace", **flags)
    except FileNotFoundError as error:
        raise ActionError(f"Немає системної програми {command[0]}.") from error
    except subprocess.TimeoutExpired as error:
        raise ActionError("Система не відповіла вчасно.") from error
    if result.returncode:
        raise ActionError((result.stderr or result.stdout).strip()[:300] or "Система відхилила команду.")
    return result.stdout.strip()


class System:
    """`features` вирішує, які інструменти побачить мовна модель на цьому комп'ютері."""

    title = ""
    features: frozenset[str] = frozenset()

    def __init__(self) -> None:
        self._apps: list[App] | None = None

    # --- програми ---
    def scan_apps(self) -> list[App]:
        raise NotImplementedError

    def apps(self, refresh: bool = False) -> list[App]:
        if self._apps is None or refresh:
            self._apps = self.scan_apps()
        return self._apps

    def resolve(self, name: str) -> App:
        app = find_app(name, self.apps()) or find_app(name, self.apps(refresh=True))
        if app is None:
            close = difflib.get_close_matches(normalize(name), [normalize(item.name) for item in self.apps()], 3, 0.6)
            hint = f" Схожі: {', '.join(close)}." if close else ""
            raise ActionError(f"Не знайшов програми «{name}».{hint}")
        return app

    def launch(self, app: App) -> bool:
        """True — процес видно, False — запит передано, але появу програми не підтверджено."""
        raise NotImplementedError

    def quit(self, app: App) -> bool:
        raise NotImplementedError

    # --- решта; реалізує платформа, що оголосила відповідну можливість ---
    def volume(self) -> int:
        raise NotImplementedError

    def set_volume(self, percent: int) -> int:
        raise NotImplementedError

    def set_muted(self, muted: bool) -> None:
        raise NotImplementedError

    def media(self, action: str) -> None:
        raise NotImplementedError

    def show_desktop(self) -> None:
        raise NotImplementedError

    def lock(self) -> None:
        raise NotImplementedError

    def screenshot(self, path: Path) -> None:
        raise NotImplementedError

    def open_path(self, path: Path) -> None:
        raise NotImplementedError

    def edit_text(self, path: Path) -> None:
        """Відкрити код для читання й правок, а не запустити його."""
        self.open_path(path)

    def open_url(self, url: str) -> None:
        if not webbrowser.open(url):
            raise ActionError("Не вдалося відкрити браузер.")

    # --- системний голос, коли нейронного ще немає ---
    def say_command(self, text: str) -> list[str] | None:
        return None
