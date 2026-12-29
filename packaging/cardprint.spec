# PyInstaller spec for the Card printing app.
#
#   uv run --group build pyinstaller --noconfirm packaging/cardprint.spec
#
# Output: dist/CardPrint/ (Windows: CardPrint.exe plus its _internal folder;
# macOS: also dist/CardPrint.app). PyInstaller does not cross-compile, so
# .github/workflows/build.yml builds each release on its own OS.

import importlib.util
import platform
import struct
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, copy_metadata

ROOT = Path(SPECPATH).parent  # noqa: F821 (set by PyInstaller)

# The Evolis SDK loads lib/<platform>/<library> from its own package folder.
# Ship only the library for this platform (they are 7-28 MB each).
evolis_dir = Path(importlib.util.find_spec("evolis").origin).parent
if sys.platform == "win32":
    evolis_lib = ("windows-x86_64" if struct.calcsize("P") == 8 else "windows-x86", "evolis.dll")
elif sys.platform == "darwin":
    evolis_lib = ("macos", "libevolis.dylib")
else:
    machine = platform.machine()
    evolis_lib = ("linux-armv7-lts" if "arm" in machine else f"linux-{machine}", "libevolis.so")
evolis_binaries = [(str(evolis_dir / "lib" / evolis_lib[0] / evolis_lib[1]), f"evolis/lib/{evolis_lib[0]}")]

datas = (
    collect_data_files("cardprint", excludes=["**/*.py", "**/*.pyc"])  # fonts and card templates
    + copy_metadata("cardprint")  # version shown by --version
    + copy_metadata("keyring")  # keyring finds its backends through its entry points
)

from importlib.metadata import version as _pkg_version

VERSION = _pkg_version("cardprint")


def windows_version_info():
    """File properties shown in Explorer (Details tab)."""
    from PyInstaller.utils.win32 import versioninfo as vi

    nums = tuple(int(p) for p in (VERSION.split("+")[0].split(".") + ["0", "0", "0"])[:4] if p.isdigit())
    nums = (nums + (0, 0, 0, 0))[:4]
    strings = [vi.StringStruct(k, v) for k, v in [
        ("FileDescription", "Card printing"), ("ProductName", "Card printing"),
        ("FileVersion", VERSION), ("ProductVersion", VERSION),
        ("OriginalFilename", "CardPrint.exe"), ("InternalName", "CardPrint"),
    ]]
    return vi.VSVersionInfo(
        ffi=vi.FixedFileInfo(filevers=nums, prodvers=nums),
        kids=[vi.StringFileInfo([vi.StringTable("040904B0", strings)]),
              vi.VarFileInfo([vi.VarStruct("Translation", [1033, 1200])])],
    )


a = Analysis(  # noqa: F821
    [str(ROOT / "packaging" / "launch.py")],
    pathex=[str(ROOT / "src")],
    binaries=evolis_binaries,
    datas=datas,
    hiddenimports=["cardprint.selftest", "cardprint.printer.evolis_backend", "evolis",
                   "keyring.backends.Windows" if sys.platform == "win32" else "keyring.backends.macOS"],
    excludes=["tkinter", "unittest", "pytest", "numpy", "PySide6.QtNetwork", "PySide6.QtQml",
              "PySide6.QtQuick", "PySide6.QtSql", "PySide6.QtTest", "PySide6.QtMultimedia"],
    noarchive=False,
)
pyz = PYZ(a.pure)  # noqa: F821

exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="CardPrint",
    console=False,  # windowed app; use --self-test REPORT.json for diagnostics
    upx=False,  # UPX-packed exes trip antivirus scanners
    version=windows_version_info() if sys.platform == "win32" else None,
)
coll = COLLECT(exe, a.binaries, a.datas, name="CardPrint", upx=False)  # noqa: F821

if sys.platform == "darwin":
    app = BUNDLE(  # noqa: F821
        coll,
        name="CardPrint.app",
        bundle_identifier="app.gustavsen.cardprint",
        version=VERSION,
        info_plist={"CFBundleDisplayName": "Card printing", "NSHighResolutionCapable": True,
                    "LSMinimumSystemVersion": "15.0"},
    )
