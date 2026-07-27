@echo off
setlocal
cd /d "%~dp0"

echo ========================================
echo   TweeterKeeper
echo ========================================
echo.

if exist "dist\TweeterKeeper.exe" del /f /q "dist\TweeterKeeper.exe" >nul 2>&1

set SPEC=TweeterKeeper.spec

if not exist "%SPEC%" (
    echo FAILED: %SPEC% not found
    pause
    exit /b 1
)

where pyinstaller >nul 2>&1
if errorlevel 1 (
    pip install pyinstaller pillow sounddevice numpy pycaw comtypes pywin32 pywebview
) else (
    pip install pillow sounddevice numpy pycaw comtypes pywin32 pywebview >nul
)

echo building %SPEC% ...
pyinstaller --clean "%SPEC%"

echo.
if exist "dist\TweeterKeeper.exe" (
    echo done: dist\TweeterKeeper.exe
) else (
    echo FAILED
)
pause
