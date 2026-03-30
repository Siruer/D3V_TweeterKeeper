@echo off
echo ========================================
echo   TweeterKeeper
echo ========================================
echo.

where pyinstaller >nul 2>&1
if errorlevel 1 (
    pip install pyinstaller pystray pillow sounddevice numpy
)

echo building...
pyinstaller --onefile --windowed --noconsole --name TweeterKeeper --hidden-import sounddevice --hidden-import numpy --clean tweeter_keeper.py

echo.
if exist "dist\TweeterKeeper.exe" (
    echo done: dist\TweeterKeeper.exe
) else (
    echo FAILED
)
pause
