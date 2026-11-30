# PyInstaller build recipe. Run from the project root:
#   pyinstaller packaging/stage9_tutor.spec --noconfirm
# Produces dist/Stage9Tutor/Stage9Tutor.exe (a folder build; the installer wraps it).
from PyInstaller.utils.hooks import collect_data_files
import os

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))

# v0.11.0: two products from one code base. STAGE9_EDITION=student (default) builds Stage 9 Tutor,
# STAGE9_EDITION=studio builds Stage 9 Studio. The edition is baked into app/_edition_build.py for the build.
EDITION = os.environ.get("STAGE9_EDITION", "student")
assert EDITION in ("student", "studio"), EDITION
NAME = "Stage9Studio" if EDITION == "studio" else "Stage9Tutor"
_edition_file = os.path.join(ROOT, "app", "_edition_build.py")
with open(_edition_file, "w", encoding="utf-8") as f:
    f.write(f'EDITION = "{EDITION}"\n')
_version_file = os.path.join(ROOT, "packaging", "version_info.txt")
if EDITION == "studio":
    os.makedirs(os.path.join(ROOT, "build"), exist_ok=True)
    _studio_version = os.path.join(ROOT, "build", "version_info_studio.txt")
    with open(_version_file, encoding="utf-8") as f:
        text = f.read().replace("Stage9Tutor", "Stage9Studio").replace("Stage 9 Tutor", "Stage 9 Studio")
    with open(_studio_version, "w", encoding="utf-8") as f:
        f.write(text)
    _version_file = _studio_version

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
if EDITION == "student":
    # Stage 9 Tutor is built without the Studio's parts: the Google connection, importing and the AI queue.
    excludes += ["app.cloud", "app.ui.google_ui", "app.ui.batch_dialogs", "app.ui.classify_ui",
                 "app.premium.admin", "app.ui.premium_ui"]   # v0.16.0: the Premium admin key stays in the Studio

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
    name=NAME,
    icon=os.path.join(ROOT, "packaging", "icon.ico"),
    console=False,
    version=_version_file,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name=NAME)
os.remove(_edition_file)          # running from source stays "dev"
