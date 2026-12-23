"""Запуск разом із системою. Доступно лише встановленій програмі."""

from __future__ import annotations

import os
import plistlib
import sys
from pathlib import Path

LABEL = "ua.raven.assistant"


def _command() -> list[str]:
    # AppImage щоразу монтується в нове місце, тому потрібен шлях до самого образу.
    return [os.environ.get("APPIMAGE") or sys.executable, "--hidden"]


def available() -> bool:
    return bool(getattr(sys, "frozen", False))


def _file() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library/LaunchAgents" / f"{LABEL}.plist"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "autostart" / "raven.desktop"


def enabled() -> bool:
    if sys.platform != "win32":
        return _file().exists()
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run") as key:
            winreg.QueryValueEx(key, "Raven")
            return True
    except OSError:
        return False


def set_enabled(value: bool) -> None:
    if sys.platform == "win32":
        import winreg

        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run") as key:
            if value:
                program, option = _command()
                winreg.SetValueEx(key, "Raven", 0, winreg.REG_SZ, f'"{program}" {option}')
            elif enabled():
                winreg.DeleteValue(key, "Raven")
        return
    path = _file()
    if not value:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == "darwin":
        path.write_bytes(plistlib.dumps({"Label": LABEL, "ProgramArguments": _command(), "RunAtLoad": True}))
    else:
        program, option = _command()
        path.write_text(f'[Desktop Entry]\nType=Application\nName=Raven\nExec="{program}" {option}\n', encoding="utf-8")
