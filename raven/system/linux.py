"""Linux: freedesktop-каталог програм і лише ті можливості, для яких є системні утиліти."""

from __future__ import annotations

import configparser
import os
import shlex
import shutil
import subprocess
import time
from pathlib import Path

import psutil

from raven.system.base import ActionError, App, System, child_environment, run

SHOOTERS = (("spectacle", "-bno"), ("gnome-screenshot", "-f"), ("grim",), ("scrot",))


class Linux(System):
    title = "Linux"

    def __init__(self) -> None:
        super().__init__()
        features = {"apps"}
        self._mixer = next((name for name in ("wpctl", "pactl") if shutil.which(name)), "")
        self._shooter = next((item for item in SHOOTERS if shutil.which(item[0])), None)
        if self._mixer:
            features.add("volume")
        if shutil.which("playerctl"):
            features.add("media")
        if shutil.which("wmctrl") and os.environ.get("XDG_SESSION_TYPE") != "wayland":
            features.add("desktop")
        if shutil.which("loginctl"):
            features.add("lock")
        if self._shooter:
            features.add("screenshot")
        self.features = frozenset(features)

    @staticmethod
    def _folders() -> list[Path]:
        home = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local/share")
        shared = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
        extra = ["/var/lib/flatpak/exports/share", str(Path.home() / ".local/share/flatpak/exports/share"),
                 "/var/lib/snapd/desktop"]
        return [Path(item) / "applications" for item in dict.fromkeys([home, *shared.split(":"), *extra]) if item]

    @staticmethod
    def _entry(path: Path):
        parser = configparser.ConfigParser(interpolation=None, strict=False, delimiters=("=",))
        parser.optionxform = str
        try:
            parser.read(path, encoding="utf-8")
            return parser["Desktop Entry"]
        except (configparser.Error, KeyError, UnicodeDecodeError, OSError):
            return None

    def scan_apps(self) -> list[App]:
        found = []
        for folder in self._folders():
            for path in sorted(folder.glob("*.desktop")):
                entry = self._entry(path)
                if entry is None or entry.get("NoDisplay", "").lower() == "true" or not entry.get("Exec"):
                    continue
                found += [App(entry[key], str(path)) for key in ("Name", "Name[uk]", "GenericName[uk]") if entry.get(key)]
        return found

    def _command(self, app: App) -> list[str]:
        entry = self._entry(Path(app.target))
        if entry is None:
            raise ActionError(f"Не вдалося прочитати ярлик «{app.name}».")
        command = [part for part in shlex.split(entry["Exec"]) if not (len(part) == 2 and part[0] == "%")]
        return ["x-terminal-emulator", "-e", *command] if entry.get("Terminal", "").lower() == "true" else command

    def _processes(self, app: App) -> list[psutil.Process]:
        command = [part for part in self._command(app) if part != "env" and "=" not in part]
        name = Path(command[0]).name if command else ""
        mine = os.getuid()
        found = []
        for process in psutil.process_iter(["name", "uids"]):
            uids = process.info["uids"]
            if name and process.info["name"] == name[:15] and uids and uids.real == mine:
                found.append(process)
        return found

    def launch(self, app: App) -> bool:
        try:
            subprocess.Popen(self._command(app), start_new_session=True, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=child_environment())
        except OSError as error:
            raise ActionError(f"Не вдалося запустити «{app.name}».") from error
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            if self._processes(app):
                return True
            time.sleep(0.2)
        return False

    def quit(self, app: App) -> bool:
        processes = self._processes(app)
        if not processes:
            raise ActionError(f"{app.name} і так не запущено.")
        for process in processes:
            try:
                process.terminate()
            except psutil.NoSuchProcess:
                pass
        return not psutil.wait_procs(processes, timeout=5)[1]

    def volume(self) -> int:
        if self._mixer == "wpctl":
            return round(float(run("wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@").split()[1]) * 100)
        text = run("pactl", "get-sink-volume", "@DEFAULT_SINK@")
        return int(text.split("%")[0].split()[-1])

    def set_volume(self, percent: int) -> int:
        if self._mixer == "wpctl":
            run("wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{percent}%")
        else:
            run("pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{percent}%")
        return self.volume()

    def set_muted(self, muted: bool) -> None:
        if self._mixer == "wpctl":
            run("wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", str(int(muted)))
        else:
            run("pactl", "set-sink-mute", "@DEFAULT_SINK@", str(int(muted)))

    def media(self, action: str) -> None:
        run("playerctl", {"play_pause": "play-pause"}.get(action, action))

    def show_desktop(self) -> None:
        run("wmctrl", "-k", "on")

    def lock(self) -> None:
        run("loginctl", "lock-session")

    def screenshot(self, path: Path) -> None:
        assert self._shooter
        run(*self._shooter, str(path))
        if not path.is_file():
            raise ActionError("Система не дала знімка екрана.")

    def open_path(self, path: Path) -> None:
        subprocess.Popen(["xdg-open", str(path)], start_new_session=True, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=child_environment())

    def say_command(self, text: str) -> list[str] | None:
        return ["espeak-ng", "-v", "uk", text] if shutil.which("espeak-ng") else None
