# PyInstaller recipe for the Windows and macOS apps (also works on Linux for testing).
#
#   pip install -r requirements.txt pyinstaller
#   pyinstaller packaging/pymedia.spec --noconfirm
#
# Result: dist/PyMedia/ (Windows: PyMedia.exe inside) or dist/PyMedia.app (macOS).
# One program does both jobs: "PyMedia" opens the desktop app, "PyMedia --server" runs the server.
import glob
import os
import re
import sys

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))  # noqa: F821 (SPECPATH is set by PyInstaller)
VERSION = re.search(r'__version__ = "(.+)"', open(os.path.join(ROOT, "pymedia", "__init__.py")).read())[1]
ICONS = os.path.join(ROOT, "packaging", "icons")

hiddenimports = (
    collect_submodules("uvicorn")
    + collect_submodules("pymedia")
    + ["run", "pymedia_desktop", "multipart", "python_multipart", "charset_normalizer", "mutagen",
       "PySide6.QtSvg", "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets"]
)
datas = [(os.path.join(ROOT, "pymedia", "static"), os.path.join("pymedia", "static"))]
datas += collect_data_files("certifi")

# the ffmpeg program that comes with imageio-ffmpeg (Windows/macOS); listed as binaries so
# PyInstaller treats (and on macOS signs) it like the other executables
binaries = []
try:
    import imageio_ffmpeg

    for f in glob.glob(os.path.join(os.path.dirname(imageio_ffmpeg.__file__), "binaries", "*")):
        if os.path.isfile(f) and not f.endswith((".py", ".md", ".txt")):
            binaries.append((f, os.path.join("imageio_ffmpeg", "binaries")))
except ImportError:
    pass

a = Analysis(  # noqa: F821
    [os.path.join(ROOT, "pymedia_main.py")],
    pathex=[ROOT, os.path.join(ROOT, "desktop")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.Qt3DCore",
              "PySide6.QtQuick3D", "PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.QtPdf"],
    noarchive=False,
)
pyz = PYZ(a.pure)  # noqa: F821

exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="PyMedia",
    console=False,  # no console window; the server logs to pymedia.log in the data folder
    icon=os.path.join(ICONS, "pymedia.ico" if sys.platform == "win32" else "pymedia.icns"),
    argv_emulation=False,
    target_arch=os.environ.get("PYMEDIA_ARCH") or None,  # macOS: arm64 or x86_64
)
coll = COLLECT(exe, a.binaries, a.datas, name="PyMedia")  # noqa: F821

if sys.platform == "darwin":
    app = BUNDLE(  # noqa: F821
        coll,
        name="PyMedia.app",
        icon=os.path.join(ICONS, "pymedia.icns"),
        bundle_identifier="com.pymedia.app",
        version=VERSION,
        info_plist={
            "CFBundleName": "PyMedia",
            "CFBundleDisplayName": "PyMedia",
            "CFBundleShortVersionString": VERSION,
            "CFBundleVersion": VERSION,
            "LSMinimumSystemVersion": "11.0",
            "NSHighResolutionCapable": True,
            "LSApplicationCategoryType": "public.app-category.entertainment",
            "NSLocalNetworkUsageDescription": "PyMedia shares your media with TVs and other devices on your home network.",
            "NSHumanReadableCopyright": "PyMedia",
        },
    )
