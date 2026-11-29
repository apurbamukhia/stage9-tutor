# PyInstaller build recipe. Run from the project root:
#   pyinstaller packaging/stage9_tutor.spec --noconfirm
# Produces dist/Stage9Tutor/Stage9Tutor.exe (a folder build; the installer wraps it).
from PyInstaller.utils.hooks import collect_data_files
import os

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))

datas = [(os.path.join(ROOT, "app", "data"), "app/data"),
         (os.path.join(ROOT, "app", "web"), "app/web")]          # v0.8.0: the new screens
datas += collect_data_files("docx")
datas += collect_data_files("pptx")

# Qt modules the app does not use - keeps the install small.
# v0.8.0: the new screens run in Qt WebEngine (which itself needs QtQml/QtQuick), so those stay in.
# v0.9.0: QtPdf stays in too - it draws PDF pages for Windows text recognition.
# Windows text recognition (winrt) brings its own PyInstaller hook, found automatically.
excludes = [
    "PySide6.QtWebEngineQuick", "PySide6.Qt3DCore", "PySide6.QtMultimedia", "PySide6.QtCharts", "PySide6.QtDataVisualization",
    "PySide6.QtBluetooth", "PySide6.QtNetworkAuth", "PySide6.QtSql", "PySide6.QtTest",
    "tkinter", "matplotlib", "numpy", "pandas", "pytest",
]

a = Analysis(
    [os.path.join(ROOT, "run_app.py")],
    pathex=[ROOT],
    binaries=[],
    datas=datas,
    hiddenimports=["app.ui.main_window", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineCore",
                   "PySide6.QtWebChannel", "PySide6.QtPdf", "lxml._elementpath", "openpyxl.cell._writer"],
    hookspath=[],
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Stage9Tutor",
    icon=os.path.join(ROOT, "packaging", "icon.ico"),
    console=False,
    version=os.path.join(ROOT, "packaging", "version_info.txt"),
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="Stage9Tutor")
