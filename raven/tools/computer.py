"""Програми, звук, екран, стан комп'ютера."""

from __future__ import annotations

from datetime import datetime

import psutil

from raven import paths
from raven.system import ActionError
from raven.tools.base import Context, Risk, Tool, ToolError


def text(description: str, **extra) -> dict:
    return {"type": "string", "description": description, **extra}


def integer(description: str, low: int, high: int) -> dict:
    return {"type": "integer", "description": description, "minimum": low, "maximum": high}


def guarded(function):
    """Відмова системи — це відповідь користувачу, а не збій асистента."""
    def call(**arguments):
        try:
            return function(**arguments)
        except ActionError as error:
            raise ToolError(str(error)) from error
    return call


def computer_tools(context: Context) -> list[Tool]:
    system = context.system
    features = system.features

    def open_app(name: str) -> str:
        app = system.resolve(name)
        return f"Відкрив {app.name}." if system.launch(app) else (
            f"Запит на запуск {app.name} передано, але появу програми не підтверджено.")

    def close_question(arguments: dict) -> str:
        try:
            app = system.resolve(arguments["name"])
        except ActionError as error:
            raise ToolError(str(error)) from error
        arguments["name"] = app.name
        return f"Закрити {app.name}?"

    def close_app(name: str) -> str:
        app = system.resolve(name)
        return f"Закрив {app.name}." if system.quit(app) else (
            f"{app.name} ще не закрилася: можливо, питає про збереження.")

    def set_volume(percent: int | None = None, change: int | None = None, muted: bool | None = None) -> str:
        if muted is not None:
            system.set_muted(muted)
            return "Вимкнув звук." if muted else "Увімкнув звук."
        if percent is None and change is None:
            return f"Гучність {system.volume()}%."
        target = percent if percent is not None else system.volume() + change
        if target > 0 and (change is None or change > 0):  # «тихіше» не вмикає вимкнений звук
            system.set_muted(False)
        return f"Гучність тепер {system.set_volume(min(100, max(0, target)))}%."

    def media(action: str) -> str:
        system.media(action)
        return "Надіслав команду плеєру. Чи він її виконав, я не бачу."

    def desktop() -> str:
        system.show_desktop()
        return "Показав робочий стіл."

    def lock() -> str:
        system.lock()
        return ("Вимкнув екран. Чи потрібен буде пароль, залежить від налаштувань macOS."
                if system.title == "macOS" else "Заблокував комп'ютер.")

    def screenshot() -> str:
        folder = paths.user_folder("Pictures") / "Raven"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"Знімок {datetime.now():%Y-%m-%d %H-%M-%S}.png"
        system.screenshot(path)
        return f"Знімок збережено: {path}"

    def status() -> str:
        parts = [f"Процесор {psutil.cpu_percent(0.4):.0f}%", f"пам'ять {psutil.virtual_memory().percent:.0f}%"]
        disk = psutil.disk_usage(str(paths.data_dir()))
        parts.append(f"вільно на диску {disk.free / 1e9:.0f} ГБ з {disk.total / 1e9:.0f} ГБ")
        battery = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
        if battery:
            parts.append(f"батарея {battery.percent:.0f}%{', заряджається' if battery.power_plugged else ''}")
        return ", ".join(parts) + "."

    tools = [Tool("computer_status", "Стан комп'ютера: процесор, пам'ять, диск, батарея.", status)]
    if "apps" in features:
        tools += [
            Tool("open_app", "Відкрити встановлену програму. Для сайтів є open_website.", guarded(open_app),
                 {"name": text("Назва програми, бажано офіційна англійська, наприклад Calculator")}, ("name",), Risk.ACT),
            Tool("close_app", "Закрити програму.", guarded(close_app),
                 {"name": text("Назва програми")}, ("name",), Risk.CONFIRM, close_question)]
    if "volume" in features:
        tools.append(Tool(
            "volume", "Дізнатися або змінити гучність. Без аргументів лише повідомляє поточну.", guarded(set_volume),
            {"percent": integer("Точна гучність", 0, 100),
             "change": integer("Змінити на стільки відсотків; «гучніше» — 10, «тихіше» — мінус 10", -100, 100),
             "muted": {"type": "boolean", "description": "Вимкнути (true) чи ввімкнути (false) звук"}}, (), Risk.ACT))
    if "media" in features:
        tools.append(Tool("media", "Керувати відтворенням музики чи відео.", guarded(media),
                          {"action": text("play_pause — пауза або продовження",
                                          enum=["play_pause", "next", "previous"])}, ("action",), Risk.ACT))
    if "desktop" in features:
        tools.append(Tool("show_desktop", "Показати робочий стіл.", guarded(desktop), risk=Risk.ACT))
    if "lock" in features:
        tools.append(Tool("lock_computer", "Заблокувати комп'ютер.", guarded(lock), risk=Risk.ACT))
    if "screenshot" in features:
        tools.append(Tool("screenshot", "Зберегти знімок екрана в теку Pictures/Raven.", guarded(screenshot),
                          risk=Risk.ACT))
    return tools
