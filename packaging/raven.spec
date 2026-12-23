# PyInstaller: однаковий опис для macOS, Windows і Linux.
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
archive = PYZ(analysis.pure)
icon = {"darwin": "raven.icns", "win32": "raven.ico"}.get(sys.platform)
icon = str(ROOT / "build" / "icons" / icon) if icon else None
program = EXE(archive, analysis.scripts, exclude_binaries=True, name="Raven" if sys.platform != "linux" else "raven",
              console=False, icon=icon, upx=False)
folder = COLLECT(program, analysis.binaries, analysis.datas, name="Raven", upx=False)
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
