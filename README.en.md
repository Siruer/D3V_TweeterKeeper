# TweeterKeeper

[中文](README.md) | **English**

> A **tweeter keep-alive tool** for D3V / Genelec and other active speakers — it continuously plays an inaudible high-frequency tone (≥20 kHz) so the tweeter never goes to sleep / disconnects during silence.

![platform](https://img.shields.io/badge/platform-Windows%2010%2F11-blue) ![python](https://img.shields.io/badge/python-3.11-green) ![ui](https://img.shields.io/badge/UI-pywebview%20%C2%B7%20Fluent%202-60CDFF)

<p align="center">
  <img src="docs/screenshots/panel-v2-en.png" width="396" alt="TweeterKeeper control panel">
</p>

## Background

Some active speakers put their tweeter to sleep when no high-frequency signal is detected, causing latency or a lost transient when sound resumes. The fix is to always feed the speaker an inaudible high-frequency sine wave so the tweeter stays awake.

## Features

- **8 frequency presets, 16–23 kHz**, with a live waveform animation to confirm output
- **Smart link**: adjusts the sine volume inversely to the Windows master volume
  - **Step DC**: discrete, jump-style scheduling
  - **Smooth PWM**: linear interpolation between nodes for continuous transitions
  - Edit the link curve **directly on the chart** (drag nodes / double-click to add / right-click to delete / drag the red line to change the mute threshold)
- **Bilingual UI (English / 中文)**, switchable from the settings gear
- Fluent 2 dark theme, frameless tray flyout anchored to the bottom-right corner
- Left-click the tray to toggle the panel, right-click for a native menu; autostart; fully silent mode (hotkey `Ctrl+Alt+Shift+T` to bring it back)
- Single-file exe based on the built-in WebView2 — no runtime to install

## Install & Use

Download the latest `TweeterKeeper.exe` from [Releases](https://github.com/Siruer/D3V_TweeterKeeper/releases) and double-click to run (on first launch a tray icon appears and the control panel pops up).

> Requires the WebView2 runtime bundled with Windows (usually preinstalled on Win10/11; if missing, install the Evergreen build from Microsoft).

## Run from Source

```bash
pip install pillow sounddevice numpy pycaw comtypes pywin32 pywebview
python src\main.py
```

Front-end can be debugged standalone: open `src\ui\index.html` directly in a browser and it falls back to mock mode (fake data + a simulated system-volume slider).

## Build

```bash
build.bat        # or: pyinstaller --clean TweeterKeeper.spec
```

The output is `dist\TweeterKeeper.exe`.

## Project Structure

```
src/
├── main.py          # entry: single instance, DPI, wiring & startup
├── constants.py     # constants & default config
├── config.py        # config load/save + legacy migration
├── audio.py         # sine engine + system volume reader
├── app.py           # core state machine: DC/PWM link, monitor, hotkey, silent
├── tray.py          # Win32 tray icon + native context menu
├── winutil.py       # DPI / autostart registry / work area / single instance
├── webui.py         # pywebview window + JS↔Python bridge
└── ui/index.html    # Fluent 2 front-end (en/zh)
vbs/                 # simple alternative: VBS loop-playing a high-freq audio file
docs/                # docs & screenshots
```

## Simple Alternative

`vbs/start_20khz.vbs` uses Windows Media Player to loop `20khz.wav` in the same folder; drop it into the startup folder. Handy when you don't want to install the exe.

## Tech Stack

Python · sounddevice (WASAPI) · pycaw/comtypes · pywin32 · pywebview (WebView2) · PyInstaller

## License

MIT
