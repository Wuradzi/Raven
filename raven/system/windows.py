"""Windows 10/11: Win32 через ctypes, каталог програм через Get-StartApps."""

from __future__ import annotations

import ctypes
import json
import os
import re
import subprocess
import time
from pathlib import Path

from raven.system.base import ActionError, App, System, run

KEYS = {"play_pause": 0xB3, "next": 0xB0, "previous": 0xB1}
WM_CLOSE = 0x0010


def powershell(code: str, argument: str = "", timeout: float = 25) -> str:
    """Дані йдуть через змінну середовища дочірнього процесу ($env:RAVEN_ARGUMENT), а не в текст команди."""
    prefix = "[Console]::OutputEncoding=[Text.Encoding]::UTF8;$ErrorActionPreference='Stop';"
    return run("powershell", "-NoProfile", "-NonInteractive", "-Command", prefix + code, timeout=timeout,
               extra_environment={"RAVEN_ARGUMENT": argument})


class Windows(System):
    title = "Windows"
    features = frozenset({"apps", "volume", "media", "desktop", "lock", "screenshot"})

    def scan_apps(self) -> list[App]:
        raw = powershell("ConvertTo-Json -Compress @(Get-StartApps | Select-Object Name, AppID)")
        items = json.loads(raw or "[]")
        return [App(item["Name"], item["AppID"]) for item in items if item.get("Name") and item.get("AppID")]

    @staticmethod
    def _windows(app: App) -> list[int]:
        """Видимі вікна верхнього рівня цієї програми."""
        found: list[int] = []
        user32 = ctypes.windll.user32
        # Лише власний заголовок програми: вкладка «Telegram Web» у браузері не є програмою Telegram.
        title = re.compile(rf"(?:.* [-–—] )?{re.escape(app.name)}(?: \(\d+\))?", re.IGNORECASE | re.DOTALL)

        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def visit(handle, _):
            if user32.IsWindowVisible(ctypes.c_void_p(handle)):
                buffer = ctypes.create_unicode_buffer(512)
                user32.GetWindowTextW(ctypes.c_void_p(handle), buffer, 512)
                if title.fullmatch(buffer.value.strip()):
                    found.append(handle)
            return True

        user32.EnumWindows(visit, None)
        return found

    def _wait(self, app: App, present: bool, seconds: float) -> bool:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if bool(self._windows(app)) == present:
                return True
            time.sleep(0.2)
        return False

    def launch(self, app: App) -> bool:
        os.startfile(f"shell:AppsFolder\\{app.target}")  # noqa: S606 — ідентифікатор лише з каталогу системи
        return self._wait(app, True, 5)

    def quit(self, app: App) -> bool:
        windows = self._windows(app)
        if not windows:
            raise ActionError(f"Не бачу відкритого вікна «{app.name}».")
        for handle in windows:
            ctypes.windll.user32.PostMessageW(ctypes.c_void_p(handle), WM_CLOSE, None, None)
        return self._wait(app, False, 5)

    @staticmethod
    def _endpoint():
        import comtypes
        from pycaw.pycaw import AudioUtilities

        comtypes.CoInitialize()
        return AudioUtilities.GetSpeakers().EndpointVolume

    def volume(self) -> int:
        return round(self._endpoint().GetMasterVolumeLevelScalar() * 100)

    def set_volume(self, percent: int) -> int:
        self._endpoint().SetMasterVolumeLevelScalar(percent / 100, None)
        return self.volume()

    def set_muted(self, muted: bool) -> None:
        self._endpoint().SetMute(int(muted), None)

    def media(self, action: str) -> None:
        for flags in (0, 2):
            ctypes.windll.user32.keybd_event(KEYS[action], 0, flags, 0)

    def show_desktop(self) -> None:
        powershell("(New-Object -ComObject Shell.Application).MinimizeAll()")

    def lock(self) -> None:
        if not ctypes.windll.user32.LockWorkStation():
            raise ActionError("Windows відхилила блокування.")

    def screenshot(self, path: Path) -> None:
        powershell(
            "Add-Type -AssemblyName System.Windows.Forms,System.Drawing;"
            "$b=[Windows.Forms.SystemInformation]::VirtualScreen;"
            "$i=New-Object Drawing.Bitmap $b.Width,$b.Height;$g=[Drawing.Graphics]::FromImage($i);"
            "$g.CopyFromScreen($b.Location,[Drawing.Point]::Empty,$b.Size);$i.Save($env:RAVEN_ARGUMENT);$g.Dispose();$i.Dispose()",
            str(path))
        if not path.is_file():
            raise ActionError("Windows не дала знімка екрана.")

    def open_path(self, path: Path) -> None:
        os.startfile(path)  # noqa: S606 — тип файла перевірено в інструменті

    def edit_text(self, path: Path) -> None:
        subprocess.Popen(["notepad.exe", str(path)])
