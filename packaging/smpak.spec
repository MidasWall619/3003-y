# PyInstaller spec for the smpak desktop app (macOS .app, Windows/Linux folder build).
# Build from the repo root:  pyinstaller packaging/smpak.spec --noconfirm
import os
import sys

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
sys.path.insert(0, ROOT)
from smpak import __version__  # noqa: E402

ICON = os.path.join(SPECPATH, "icons", "smpak.icns" if sys.platform == "darwin" else "smpak.ico")

a = Analysis(
    [os.path.join(SPECPATH, "smpak_entry.py")],
    pathex=[ROOT],
    datas=[(os.path.join(ROOT, "smpak", "gui", "assets"), "smpak/gui/assets")],
    # mido picks its backend by name at runtime, so PyInstaller can't see it.
    hiddenimports=["mido.backends.rtmidi", "rtmidi", "PySide6.QtMultimedia"],
    excludes=["scipy", "tkinter", "matplotlib", "IPython", "pytest",
              "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.Qt3DCore",
              "PySide6.QtQuick", "PySide6.QtQml", "PySide6.QtPdf", "PySide6.QtCharts",
              "PySide6.QtDataVisualization", "PySide6.QtBluetooth", "PySide6.QtLocation"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="smpak",
    console=False,
    icon=ICON,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="smpak", upx=False)

if sys.platform == "darwin":
    doc = lambda name, exts, role="Editor": {  # noqa: E731
        "CFBundleTypeName": name, "CFBundleTypeExtensions": exts, "CFBundleTypeRole": role,
        "LSHandlerRank": "Alternate"}
    app = BUNDLE(
        coll,
        name="smpak.app",
        icon=ICON,
        bundle_identifier="io.github.midaswall619.smpak",
        version=__version__,
        info_plist={
            "CFBundleName": "smpak",
            "CFBundleDisplayName": "smpak",
            "CFBundleShortVersionString": __version__,
            "CFBundleVersion": __version__,
            "LSMinimumSystemVersion": "12.0",
            "NSHighResolutionCapable": True,
            "NSRequiresAquaSystemAppearance": False,
            "CFBundleDocumentTypes": [
                doc("smpak session", ["json"]),
                doc("SNES SPC music file", ["spc"], "Viewer"),
                doc("WAV audio", ["wav", "wave"], "Viewer"),
            ],
        },
    )
