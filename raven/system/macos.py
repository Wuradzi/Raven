"""macOS: лише штатні програми системи, без додаткових бібліотек."""

from __future__ import annotations

import plistlib
import time
from pathlib import Path

from raven.system.base import ActionError, App, System, run

FOLDERS = ("/Applications", "/Applications/Utilities", "/System/Applications", "/System/Applications/Utilities",
           "/System/Volumes/Preboot/Cryptexes/App/System/Applications", "~/Applications")
MEDIA_KEYS = {"play_pause": 16, "next": 17, "previous": 18}
# Натискання медіаклавіші через міст JavaScript for Automation; -10 — помилка доступу.
MEDIA_SCRIPT = """
ObjC.import('AppKit'); ObjC.import('ApplicationServices');
function run(argv) {
  if (!$.AXIsProcessTrusted()) return 'denied';
  const key = Number(argv[0]);
  for (const state of [0xa, 0xb]) {
    const event = $.NSEvent.otherEventWithTypeLocationModifierFlagsTimestampWindowNumberContextSubtypeData1Data2(
      14, {x: 0, y: 0}, state << 8, 0, 0, $(), 8, (key << 16) | (state << 8), -1);
    $.CGEventPost(0, event.CGEvent);
  }
  return 'ok';
}"""


def script(*lines: str, arguments: tuple[str, ...] = ()) -> str:
    """Дані користувача йдуть аргументами, а не вклеюються в текст сценарію."""
    command = ["osascript"]
    for line in lines:
        command += ["-e", line]
    return run(*command, *arguments)


class MacOS(System):
    title = "macOS"
    features = frozenset({"apps", "volume", "media", "desktop", "lock", "screenshot"})

    def scan_apps(self) -> list[App]:
        found: list[App] = []
        for folder in FOLDERS:
            for bundle in sorted(Path(folder).expanduser().glob("*.app")):
                found.append(App(bundle.stem, str(bundle)))
                found.extend(App(title, str(bundle)) for title in self._titles(bundle) if title != bundle.stem)
        found.append(App("Finder", "/System/Library/CoreServices/Finder.app"))
        return found

    @staticmethod
    def _titles(bundle: Path) -> list[str]:
        """Українська назва з ресурсів програми, якщо виробник її додав."""
        for language in ("uk.lproj",):
            try:
                with open(bundle / "Contents" / "Resources" / language / "InfoPlist.strings", "rb") as handle:
                    data = plistlib.load(handle)
                return [str(data[key]) for key in ("CFBundleDisplayName", "CFBundleName") if data.get(key)]
            except (OSError, ValueError, plistlib.InvalidFileException):
                continue
        return []

    def _running(self, app: App) -> bool:
        return script("on run argv", "return application (item 1 of argv) is running", "end run",
                      arguments=(app.target,)) == "true"

    def _wait(self, app: App, running: bool, seconds: float) -> bool:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if self._running(app) == running:
                return True
            time.sleep(0.2)
        return False

    def launch(self, app: App) -> bool:
        run("open", app.target)
        return self._wait(app, True, 4)

    def quit(self, app: App) -> bool:
        if not self._running(app):
            raise ActionError(f"{app.name} і так не запущено.")
        script("on run argv", "ignoring application responses", "tell application (item 1 of argv) to quit",
               "end ignoring", "end run", arguments=(app.target,))
        return self._wait(app, False, 5)

    def volume(self) -> int:
        value = script("output volume of (get volume settings)")
        if not value.isdigit():
            raise ActionError("Цей пристрій виводу не дозволяє керувати гучністю.")
        return int(value)

    def set_volume(self, percent: int) -> int:
        script("on run argv", "set volume output volume (item 1 of argv as integer)", "end run",
               arguments=(str(percent),))
        return self.volume()

    def set_muted(self, muted: bool) -> None:
        script(f"set volume output muted {'true' if muted else 'false'}")

    def media(self, action: str) -> None:
        verb = {"play_pause": "playpause", "next": "next track", "previous": "previous track"}[action]
        for player in ("Spotify", "Music"):
            if script(f'application "{player}" is running') == "true":
                script(f'tell application "{player}" to {verb}')
                return
        if run("osascript", "-l", "JavaScript", "-e", MEDIA_SCRIPT, str(MEDIA_KEYS[action])) == "denied":
            raise ActionError("Дозволь Raven керування в «Системні параметри → Приватність і безпека → "
                               "Спеціальні можливості», тоді я зможу натискати медіаклавіші.")

    def show_desktop(self) -> None:
        run("/System/Applications/Mission Control.app/Contents/MacOS/Mission Control", "1")

    def lock(self) -> None:
        run("pmset", "displaysleepnow")

    def screenshot(self, path: Path) -> None:
        run("screencapture", "-x", str(path))
        if not path.is_file():
            raise ActionError("macOS не дала знімка: перевір дозвіл «Запис екрана» для Raven.")

    def edit_text(self, path: Path) -> None:
        run("open", "-t", str(path))

    def open_path(self, path: Path) -> None:
        run("open", str(path))

    def say_command(self, text: str) -> list[str] | None:
        return ["say", "-v", "Lesya", text]
