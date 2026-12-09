@echo off
setlocal
cd /d "%~dp0"

echo ==================================================
echo   Building Standalone Openscan.exe (PyInstaller)
echo ==================================================

if not exist "frontend\dist\index.html" (
    echo [ERROR] frontend\dist\index.html not found. Run "npm run build" in frontend\ first.
    pause
    exit /b 1
)

if not exist "backend\.venv\Scripts\python.exe" (
    echo [Openscan] Creating Python virtual environment...
    python -m venv backend\.venv
    if errorlevel 1 exit /b 1
)

set PY=backend\.venv\Scripts\python.exe
"%PY%" -m pip install --upgrade pip
"%PY%" -m pip install -e backend pyinstaller
if errorlevel 1 exit /b 1

echo [Openscan] Compiling standalone dist\Openscan.exe ...
"%PY%" -m PyInstaller --clean --noconfirm packaging\openscan.spec
if errorlevel 1 exit /b 1

echo.
echo [Openscan] Build complete: %CD%\dist\Openscan.exe
pause
