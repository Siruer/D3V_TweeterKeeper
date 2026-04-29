@echo off
setlocal

echo ========================================
echo   TweeterKeeper
echo ========================================
echo.

if exist "dist\TweeterKeeper.exe" del /f /q "dist\TweeterKeeper.exe" >nul 2>&1

set SCRIPT=tweeter_keeper_modified_v10.py
set MANIFEST=tweeter_keeper_dpi_v2.manifest
set ICON=assets\TweeterKeeper.ico

if not exist "%SCRIPT%" (
    echo FAILED: %SCRIPT% not found
    pause
    exit /b 1
)

if not exist "%MANIFEST%" (
    echo FAILED: %MANIFEST% not found
    pause
    exit /b 1
)

if not exist "%ICON%" (
    echo FAILED: %ICON% not found
    pause
    exit /b 1
)

where pyinstaller >nul 2>&1
if errorlevel 1 (
    pip install pyinstaller pillow sounddevice numpy pycaw comtypes pywin32
) else (
    pip install pillow sounddevice numpy pycaw comtypes pywin32 >nul
)

echo building %SCRIPT% ...
pyinstaller --onefile --windowed --name TweeterKeeper ^
  --icon "%ICON%" ^
  --manifest "%MANIFEST%" ^
  --hidden-import sounddevice ^
  --hidden-import numpy ^
  --hidden-import pycaw ^
  --hidden-import pycaw.pycaw ^
  --hidden-import comtypes ^
  --hidden-import comtypes.client ^
  --hidden-import comtypes.stream ^
  --hidden-import win32api ^
  --hidden-import win32con ^
  --hidden-import win32gui ^
  --hidden-import pywintypes ^
  --collect-submodules pycaw ^
  --collect-submodules comtypes ^
  --collect-data comtypes ^
  --collect-binaries comtypes ^
  --clean "%SCRIPT%"

echo.
if exist "dist\TweeterKeeper.exe" (
    echo done: dist\TweeterKeeper.exe
) else (
    echo FAILED
)
pause
