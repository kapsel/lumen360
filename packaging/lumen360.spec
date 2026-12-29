# PyInstaller spec for the Lumen360 desktop app (one folder; a .app bundle on macOS).
# Build from the repository root:   uv run --group build pyinstaller --noconfirm packaging/lumen360.spec
import os
import sys

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

repo = os.path.abspath(os.path.join(SPECPATH, ".."))
sys.path.insert(0, os.path.join(repo, "src"))
from lumen360 import __version__  # noqa: E402

hiddenimports = (collect_submodules("lumen360") + collect_submodules("blk360tool")
                 + collect_submodules("pyqtgraph") + collect_submodules("imagecodecs")
                 + ["OpenGL.platform.darwin", "OpenGL.platform.win32", "OpenGL.platform.glx",
                    "OpenGL.platform.egl", "pye57"])
datas = collect_data_files("blk360tool") + collect_data_files("pyqtgraph")
binaries = collect_dynamic_libs("imagecodecs") + collect_dynamic_libs("pye57")

a = Analysis(
    [os.path.join(SPECPATH, "entry.py")],
    pathex=[os.path.join(repo, "src")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["pytest", "tkinter", "matplotlib", "IPython", "PyQt5", "PyQt6", "PySide2"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="lumen360" if sys.platform == "win32" else "Lumen360",
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, upx=False, name="Lumen360")

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="Lumen360.app",
        bundle_identifier="io.github.kapsel.lumen360",
        version=__version__,
        info_plist={
            "CFBundleShortVersionString": __version__,
            "CFBundleVersion": __version__,
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "12.0",
            # macOS asks before an app may talk to devices on the local network (the scanner).
            "NSLocalNetworkUsageDescription":
                "Lumen360 connects to your BLK360 scanner on the local network to list and "
                "download scans.",
        },
    )
