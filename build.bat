@echo off
setlocal
cd /d "%~dp0"

echo ========================================
echo   TweeterKeeper build
echo ========================================
echo.

set PY=py -3.13
%PY% --version >nul 2>&1
if errorlevel 1 (
    echo FAILED: Python 3.13 not found ^(py -3.13^)
    pause
    exit /b 1
)

if exist "dist\TweeterKeeper.exe" del /f /q "dist\TweeterKeeper.exe" >nul 2>&1

echo installing dependencies ...
%PY% -m pip install --disable-pip-version-check --no-input pillow sounddevice numpy pycaw comtypes pywin32 pywebview pythonnet pyinstaller >nul 2>&1
if errorlevel 1 (
    echo pip install failed; retry with Tsinghua mirror ...
    %PY% -m pip install --disable-pip-version-check --no-input -i https://pypi.tuna.tsinghua.edu.cn/simple pillow sounddevice numpy pycaw comtypes pywin32 pywebview pythonnet pyinstaller
    if errorlevel 1 (
        echo FAILED: dependency install
        pause
        exit /b 1
    )
)

echo building TweeterKeeper.spec ...
%PY% -m PyInstaller --clean --noconfirm TweeterKeeper.spec

echo.
if exist "dist\TweeterKeeper.exe" (
    echo done: dist\TweeterKeeper.exe
) else (
    echo FAILED
)
pause
