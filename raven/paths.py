"""Де Raven зберігає дані. Тека програми лише для читання: після встановлення в неї писати не можна."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def data_dir() -> Path:
    """Тека даних користувача; `RAVEN_HOME` перевизначає її для тестів і портативного запуску."""
    override = os.environ.get("RAVEN_HOME")
    if override:
        base = Path(override).expanduser()
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / "Raven"
    elif sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Raven"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "raven"
    base.mkdir(parents=True, exist_ok=True)
    return base


def sub(*parts: str) -> Path:
    path = data_dir().joinpath(*parts)
    path.mkdir(parents=True, exist_ok=True)
    return path


def models_dir() -> Path:
    override = os.environ.get("RAVEN_MODELS")  # спільні моделі для перевірок
    return Path(override) if override else sub("models")


def knowledge_dir() -> Path:
    return sub("knowledge")


def logs_dir() -> Path:
    return sub("logs")


def database_path() -> Path:
    return data_dir() / "raven.sqlite3"


def user_folder(kind: str) -> Path:
    """Documents, Desktop, Downloads або Pictures з урахуванням перенесених тек Windows і Linux."""
    fallback = Path.home() / kind
    if sys.platform == "win32":
        import winreg

        names = {"Documents": "Personal", "Desktop": "Desktop", "Pictures": "My Pictures",
                 "Downloads": "{374DE290-123F-4565-9164-39C4925E467B}"}
        key = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as handle:
                return Path(os.path.expandvars(winreg.QueryValueEx(handle, names[kind])[0]))
        except OSError:
            return fallback
    if sys.platform.startswith("linux"):
        config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "user-dirs.dirs"
        names = {"Documents": "XDG_DOCUMENTS_DIR", "Desktop": "XDG_DESKTOP_DIR", "Pictures": "XDG_PICTURES_DIR",
                 "Downloads": "XDG_DOWNLOAD_DIR"}
        try:
            for line in config.read_text(encoding="utf-8").splitlines():
                if line.startswith(names[kind] + "="):
                    return Path(line.split("=", 1)[1].strip('"').replace("$HOME", str(Path.home())))
        except OSError:
            pass
    return fallback
