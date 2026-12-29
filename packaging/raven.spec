# PyInstaller: однаковий опис для macOS, Windows і Linux.
import importlib.util
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules, copy_metadata

ROOT = Path(SPECPATH).parent
sys.path.insert(0, str(ROOT))
from raven import __version__  # noqa: E402

datas, binaries, hidden = [], [], []
for package in ("sherpa_onnx", "ddgs", "primp", "_sounddevice_data"):
    try:
        found = collect_all(package)
    except Exception:
        continue
    datas += found[0]
    binaries += found[1]
    hidden += found[2]
hidden += collect_submodules("keyring.backends") + collect_submodules("raven")
if sys.platform == "win32":
    hidden += collect_submodules("comtypes") + ["pycaw.pycaw"]
if sys.platform.startswith("linux"):
    hidden += ["secretstorage", "jeepney"]
    import glob

    for library in glob.glob("/usr/lib/*/libportaudio.so.2"):
        binaries.append((library, "."))
datas += copy_metadata("keyring")
datas += [(str(ROOT / "raven" / "resources"), "raven/resources")]
datas += [(str(ROOT / "LICENSE"), "."), (str(ROOT / "THIRD_PARTY.md"), ".")]

analysis = Analysis([str(ROOT / "packaging" / "launch.py")], pathex=[str(ROOT)], binaries=binaries, datas=datas,
                    hiddenimports=hidden, excludes=["tkinter", "matplotlib", "PIL", "pytest", "IPython"])
# Окремий Python для програм, які пише користувач: уся стандартна бібліотека й нічого від Raven.
SKIP = {"antigravity", "this", "idlelib", "lib2to3", "ensurepip", "turtledemo", "test", "pydoc_data", "distutils"}
library = []
for name in sorted(sys.stdlib_module_names - SKIP):
    if name.startswith("_"):
        continue
    try:
        found = importlib.util.find_spec(name)
    except (ImportError, ValueError):
        continue
    if found is None:
        continue
    library.append(name)
    if found.submodule_search_locations:
        library += collect_submodules(name, filter=lambda item: ".test" not in item and ".idle_test" not in item)
runner = Analysis([str(ROOT / "raven" / "runner.py")], hiddenimports=library, excludes=["raven", "PySide6", "numpy"])
archive = PYZ(analysis.pure)
icon = {"darwin": "raven.icns", "win32": "raven.ico"}.get(sys.platform)
icon = str(ROOT / "build" / "icons" / icon) if icon else None
program = EXE(archive, analysis.scripts, exclude_binaries=True, name="Raven" if sys.platform != "linux" else "raven",
              console=False, icon=icon, upx=False)
python = EXE(PYZ(runner.pure), runner.scripts, [("X utf8_mode=1", None, "OPTION")], exclude_binaries=True,
             name="raven-python", console=True, icon=icon, upx=False)
folder = COLLECT(program, python, analysis.binaries, analysis.datas, runner.binaries, runner.datas, name="Raven",
                 upx=False)
if sys.platform == "darwin":
    BUNDLE(folder, name="Raven.app", icon=icon, bundle_identifier="ua.raven.assistant", version=__version__,
           info_plist={
               "CFBundleDisplayName": "Raven", "CFBundleShortVersionString": __version__,
               "LSMinimumSystemVersion": "15.0", "NSHighResolutionCapable": True,
               "LSApplicationCategoryType": "public.app-category.productivity",
               "CFBundleDevelopmentRegion": "uk", "NSRequiresAquaSystemAppearance": False,
               "NSMicrophoneUsageDescription": "Raven слухає мікрофон, щоб розпізнавати слово «Рейвен» і твої прохання.",
               "NSAppleEventsUsageDescription": "Raven керує програмами й музикою, коли ти про це просиш.",
               "NSDocumentsFolderUsageDescription": "Raven шукає й читає документи, які ти назвеш.",
               "NSDesktopFolderUsageDescription": "Raven шукає й читає файли, які ти назвеш.",
               "NSDownloadsFolderUsageDescription": "Raven шукає й читає файли, які ти назвеш."})
