@echo off
REM Build the Windows installer on a Windows 10/11 PC.
REM Needs: Python 3.12 (python.org, tick "Add to PATH") and Inno Setup 7 or 6 (jrsoftware.org).
REM Double-click it. The window stays open at the end, and everything is saved in build_log.txt.
setlocal
cd /d "%~dp0"
if /i "%~1"=="--inner" goto :inner

echo Building Stage 9 Tutor. This takes several minutes - please wait.
echo Progress is being written to build_log.txt; the full result is shown here when it finishes.
echo.
call "%~f0" --inner > build_log.txt 2>&1
set "RESULT=%ERRORLEVEL%"
type build_log.txt
echo.
echo ------------------------------------------------------------
if "%RESULT%"=="0" goto :ok
echo BUILD FAILED. The messages above say why. If you need help, send the file build_log.txt.
goto :done
:ok
echo BUILD FINISHED. If an installer was made it is in dist\installer\
:done
echo ------------------------------------------------------------
pause
exit /b %RESULT%

:inner

echo === 1/5 Creating a virtual environment ===
if not exist .venv (
    py -3.12 -m venv .venv 2>nul || python -m venv .venv
)
call .venv\Scripts\activate.bat || goto :fail

echo === 2/5 Installing dependencies ===
python -m pip install --upgrade pip
pip install -r requirements-dev.txt || goto :fail

echo === Checking that the Qt interface library loads on this computer ===
python tools\check_qt.py || goto :fail

echo === 3/5 Running tests (a critical failure blocks the release) ===
python -m pytest -q || goto :fail
set QT_QPA_PLATFORM=offscreen
python tests\ui_smoke.py build\ui_shots || goto :fail
set QT_QPA_PLATFORM=

echo === 4/5 Building the app folder with PyInstaller ===
pyinstaller packaging\stage9_tutor.spec --noconfirm --clean || goto :fail

echo === 5/5 Building the installer with Inno Setup ===
set "ISCC="
for %%D in ("%ProgramFiles%\Inno Setup 7" "%ProgramFiles(x86)%\Inno Setup 7" "%LOCALAPPDATA%\Programs\Inno Setup 7" "%ProgramFiles(x86)%\Inno Setup 6" "%ProgramFiles%\Inno Setup 6" "%LOCALAPPDATA%\Programs\Inno Setup 6") do (
    if not defined ISCC if exist "%%~D\ISCC.exe" set "ISCC=%%~D\ISCC.exe"
)
if not defined ISCC for /f "delims=" %%I in ('where iscc 2^>nul') do if not defined ISCC set "ISCC=%%I"
if not defined ISCC (
    echo Inno Setup was not found. The app itself is ready in dist\Stage9Tutor\Stage9Tutor.exe
    echo Install Inno Setup 7 or 6 from https://jrsoftware.org/isdl.php and run this script again for the installer.
    goto :end
)
echo Using %ISCC%
"%ISCC%" packaging\installer.iss || goto :fail
echo.
echo Done. The installer is in dist\installer\ (Stage9Tutor-Setup-^<version^>.exe).
echo To upgrade a computer that already has the app, just run the new installer there - no uninstall needed.
goto :end

:fail
echo.
echo BUILD FAILED - see the messages above.
exit /b 1

:end
endlocal
exit /b 0
