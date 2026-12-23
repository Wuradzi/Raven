"""Малює значки програми з того самого коду, що й логотип у вікні."""

import os
import struct
import subprocess
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).parent.parent))

from PySide6.QtWidgets import QApplication  # noqa: E402

from raven.ui.style import app_pixmap  # noqa: E402

target = Path(__file__).parent.parent / "build" / "icons"
target.mkdir(parents=True, exist_ok=True)
application = QApplication([])
for size in (16, 32, 48, 64, 128, 256, 512, 1024):
    app_pixmap(size).save(str(target / f"raven-{size}.png"))
# ICO з PNG усередині: формат підтримує кожна Windows, починаючи з Vista.
images = [(size, (target / f"raven-{size}.png").read_bytes()) for size in (16, 32, 48, 64, 128, 256)]
offset, header, body = 6 + 16 * len(images), struct.pack("<HHH", 0, 1, len(images)), b""
for size, data in images:
    header += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(data), offset + len(body))
    body += data
(target / "raven.ico").write_bytes(header + body)
if sys.platform == "darwin":
    iconset = target / "raven.iconset"
    iconset.mkdir(exist_ok=True)
    for size in (16, 32, 128, 256, 512):
        app_pixmap(size).save(str(iconset / f"icon_{size}x{size}.png"))
        app_pixmap(size * 2).save(str(iconset / f"icon_{size}x{size}@2x.png"))
    subprocess.run(["iconutil", "-c", "icns", "-o", str(target / "raven.icns"), str(iconset)], check=True)
