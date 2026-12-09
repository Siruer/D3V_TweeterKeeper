# -*- coding: utf-8 -*-
"""Win32 杂项：DPI、开机自启注册表、工作区、单实例互斥。"""

import ctypes
import ctypes.wintypes
import os
import sys
import time
import winreg
from pathlib import Path

from constants import APP_NAME, CONFIG_DIR, REG_KEY

SYSTEM_AWARE_CONTEXT = ctypes.c_void_p(-2)

LOG_MAX_BYTES = 1024 * 1024


def debug_log(msg):
    """追加写入 %APPDATA%/TweeterKeeper/debug.log，用于排查打包后的问题。"""
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        log_path = CONFIG_DIR / "debug.log"
        try:
            if log_path.stat().st_size > LOG_MAX_BYTES:
                os.replace(log_path, CONFIG_DIR / "debug.log.1")
        except OSError:
            pass
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%m-%d %H:%M:%S')}] {msg}\n")
    except Exception:
        pass


def enable_high_dpi():
    """优先使用 System DPI Aware，兼顾清晰度与原生窗口尺寸。"""
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(SYSTEM_AWARE_CONTEXT)
        return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def get_system_dpi_scale():
    try:
        dpi = int(ctypes.windll.user32.GetDpiForSystem())
        if dpi > 0:
            return max(1.0, dpi / 96.0)
    except Exception:
        pass
    try:
        scale = ctypes.c_uint()
        if ctypes.windll.shcore.GetScaleFactorForDevice(0, ctypes.byref(scale)) == 0 and scale.value > 0:
            return max(1.0, scale.value / 100.0)
    except Exception:
        pass
    return 1.0


def get_work_area():
    """任务栏以外的桌面工作区 (left, top, right, bottom)，物理像素。"""
    try:
        rect = ctypes.wintypes.RECT()
        if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
            return rect.left, rect.top, rect.right, rect.bottom
    except Exception:
        pass
    return 0, 0, 1920, 1080


def acquire_single_instance():
    """已有实例在运行时返回 False。"""
    ctypes.windll.kernel32.CreateMutexW(None, False, f"Global\\{APP_NAME}_Mutex")
    return ctypes.windll.kernel32.GetLastError() != 183


def signal_existing_instance():
    """让已运行的实例弹出面板（双击 exe 也能唤回）；找不到窗口返回 False。"""
    try:
        import win32gui

        msg = win32gui.RegisterWindowMessage(f"{APP_NAME}_ShowPanel")
        hwnd = win32gui.FindWindow(f"{APP_NAME}_TrayWindow", None)
        if hwnd:
            win32gui.PostMessage(hwnd, msg, 0, 0)
            return True
    except Exception:
        pass
    return False


def _autostart_command():
    if getattr(sys, "frozen", False):
        return sys.executable
    entry = Path(__file__).resolve().parent / "main.py"
    return f'"{sys.executable}" "{entry}"'


def set_autostart(enable):
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_KEY, 0, winreg.KEY_SET_VALUE)
        if enable:
            winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, _autostart_command())
        else:
            try:
                winreg.DeleteValue(key, APP_NAME)
            except FileNotFoundError:
                pass
        winreg.CloseKey(key)
        return True
    except Exception:
        return False


def get_autostart():
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_KEY, 0, winreg.KEY_READ)
        winreg.QueryValueEx(key, APP_NAME)
        winreg.CloseKey(key)
        return True
    except Exception:
        return False
