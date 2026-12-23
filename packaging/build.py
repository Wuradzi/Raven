"""Збирає програму й інсталятор для поточної системи: python packaging/build.py

macOS — DMG, Windows — Setup.exe (потрібен Inno Setup), Linux — .deb і AppImage.
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))
from raven import __version__  # noqa: E402

DIST, BUILD = ROOT / "dist", ROOT / "build"
MACHINE = {"x86_64": "x64", "AMD64": "x64", "arm64": "arm64", "aarch64": "arm64"}[platform.machine()]


def run(*command, **options) -> None:
    print("+", *command, flush=True)
    subprocess.run([str(part) for part in command], check=True, **options)


def macos() -> Path:
    result = DIST / f"Raven-{__version__}-macos-{MACHINE}.dmg"
    # Хмарна синхронізація Documents додає файлам мітки, з якими codesign не працює, тому збираємо збоку.
    with tempfile.TemporaryDirectory() as folder:
        stage = Path(folder) / "dmg"
        app = stage / "Raven.app"
        stage.mkdir()
        run("ditto", "--noextattr", "--norsrc", DIST / "Raven.app", app)
        # Підпис без сертифіката розробника: потрібен Apple Silicon, але Gatekeeper усе одно попередить.
        run("codesign", "--force", "--deep", "--sign", "-", app)
        run("codesign", "--verify", "--deep", "--strict", app)
        (stage / "Applications").symlink_to("/Applications")
        shutil.copy(ROOT / "packaging" / "macos-readme.txt", stage / "Прочитай перед запуском.txt")
        run("hdiutil", "create", "-volname", "Raven", "-srcfolder", stage, "-ov", "-format", "UDZO", result)
    return result


def windows() -> Path:
    compiler = shutil.which("iscc") or r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
    run(compiler, f"/DVersion={__version__}", ROOT / "packaging" / "windows.iss")
    return DIST / f"Raven-{__version__}-windows-{MACHINE}-setup.exe"


def linux() -> Path:
    desktop = (ROOT / "packaging" / "raven.desktop").read_text(encoding="utf-8")
    icons = BUILD / "icons"
    # --- deb ---
    package = BUILD / "deb"
    shutil.rmtree(package, ignore_errors=True)
    shutil.copytree(DIST / "Raven", package / "opt" / "raven", symlinks=True)
    for folder in ("DEBIAN", "usr/bin", "usr/share/applications", "usr/share/icons/hicolor/256x256/apps"):
        (package / folder).mkdir(parents=True)
    (package / "usr/bin/raven").symlink_to("/opt/raven/raven")
    (package / "usr/share/applications/raven.desktop").write_text(desktop, encoding="utf-8")
    shutil.copy(icons / "raven-256.png", package / "usr/share/icons/hicolor/256x256/apps/raven.png")
    size = sum(item.stat().st_size for item in package.rglob("*") if item.is_file()) // 1024
    debian = {"x64": "amd64", "arm64": "arm64"}[MACHINE]
    (package / "DEBIAN/control").write_text(
        f"Package: raven\nVersion: {__version__}\nArchitecture: {debian}\nInstalled-Size: {size}\n"
        "Maintainer: Raven <noreply@users.noreply.github.com>\nSection: utils\nPriority: optional\n"
        "Depends: libc6 (>= 2.35), libportaudio2, libegl1, libgl1, libfontconfig1, libdbus-1-3, libxkbcommon-x11-0, "
        "libxcb-cursor0, libxcb-icccm4, libxcb-keysyms1, libxcb-shape0, libxcb-xinerama0\n"
        "Recommends: playerctl, wmctrl, gnome-keyring\n"
        "Description: Ukrainian voice assistant\n Voice assistant that speaks and understands Ukrainian.\n",
        encoding="utf-8")
    run("dpkg-deb", "--root-owner-group", "--build", package, DIST / f"Raven-{__version__}-linux-{MACHINE}.deb")
    # --- AppImage ---
    image = BUILD / "Raven.AppDir"
    shutil.rmtree(image, ignore_errors=True)
    shutil.copytree(DIST / "Raven", image / "usr" / "raven", symlinks=True)
    (image / "raven.desktop").write_text(desktop, encoding="utf-8")
    shutil.copy(icons / "raven-256.png", image / "raven.png")
    launcher = image / "AppRun"
    launcher.write_text('#!/bin/sh\nexec "$(dirname "$(readlink -f "$0")")/usr/raven/raven" "$@"\n', encoding="utf-8")
    launcher.chmod(0o755)
    result = DIST / f"Raven-{__version__}-linux-{MACHINE}.AppImage"
    tool = os.environ.get("APPIMAGETOOL") or shutil.which("appimagetool")
    if not tool:
        raise SystemExit("Немає appimagetool: https://github.com/AppImage/appimagetool")
    run(tool, "--no-appstream", image, result, env={**os.environ, "APPIMAGE_EXTRACT_AND_RUN": "1"})
    return result


if __name__ == "__main__":
    run(sys.executable, ROOT / "packaging" / "icons.py")
    run(sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--log-level", "WARN", "--distpath", DIST,
        "--workpath", BUILD / "pyinstaller", ROOT / "packaging" / "raven.spec")
    print({"darwin": macos, "win32": windows}.get(sys.platform, linux)())
