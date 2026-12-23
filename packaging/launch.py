import sys

if sys.platform.startswith("linux") and getattr(sys, "frozen", False):
    # sounddevice шукає PortAudio в системі, а ми веземо її із собою.
    import ctypes.util
    from pathlib import Path

    _find, _bundled = ctypes.util.find_library, Path(sys._MEIPASS) / "libportaudio.so.2"
    ctypes.util.find_library = lambda name: str(_bundled) if name == "portaudio" and _bundled.exists() else _find(name)

from raven.__main__ import main  # noqa: E402

sys.exit(main())
