# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec: one folder "EPUBLibrarian" containing
#   EPUBLibrarian.exe   graphical application (no console window)
#   epub-librarian.exe  command line (same engine)
# Build:  python build/build.py   (or: pyinstaller build/epub_librarian.spec)
import os

from PyInstaller.utils.hooks import collect_submodules

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
ICON = os.path.join(ROOT, "resources", "icon.ico")
DATAS = [(os.path.join(ROOT, "resources"), "resources")]
HIDDEN = collect_submodules("epub_librarian") + collect_submodules("pypdf") + ["jsonschema_specifications"]
EXCLUDES = [
    "tkinter", "unittest", "pytest", "PIL",
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebChannel", "PySide6.Qt3DCore",
    "PySide6.QtQuick", "PySide6.QtQml", "PySide6.QtMultimedia", "PySide6.QtCharts", "PySide6.QtDataVisualization",
    "PySide6.QtPdf", "PySide6.QtBluetooth", "PySide6.QtPositioning", "PySide6.QtSensors", "PySide6.QtSql",
]

a_gui = Analysis(
    [os.path.join(SPECPATH, "gui_entry.py")],
    pathex=[ROOT],
    datas=DATAS,
    hiddenimports=HIDDEN,
    excludes=EXCLUDES,
    noarchive=False,
)
a_cli = Analysis(
    [os.path.join(SPECPATH, "cli_entry.py")],
    pathex=[ROOT],
    datas=DATAS,
    hiddenimports=[m for m in HIDDEN if ".gui" not in m],
    excludes=EXCLUDES + ["PySide6", "shiboken6"],
    noarchive=False,
)
pyz_gui = PYZ(a_gui.pure)
pyz_cli = PYZ(a_cli.pure)

exe_gui = EXE(
    pyz_gui,
    a_gui.scripts,
    [],
    exclude_binaries=True,
    name="EPUBLibrarian",
    icon=ICON,
    console=False,
    upx=False,
)
exe_cli = EXE(
    pyz_cli,
    a_cli.scripts,
    [],
    exclude_binaries=True,
    name="epub-librarian",
    icon=ICON,
    console=True,
    upx=False,
)
coll = COLLECT(
    exe_gui, a_gui.binaries, a_gui.datas,
    exe_cli, a_cli.binaries, a_cli.datas,
    upx=False,
    name="EPUBLibrarian",
)
