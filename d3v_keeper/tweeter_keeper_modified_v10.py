# -*- coding: utf-8 -*-
"""
TweeterKeeper - D3V高音单元保活程序
使用 sounddevice (WASAPI) 输出，EarTrumpet/音量合成器可见
支持 16kHz / 17kHz / 18kHz / 19kHz / 20kHz / 21kHz / 22kHz / 23kHz 正弦波
支持根据 Windows 主音量做反向联动的阶梯调节
托盘左键打开主控制面板，右键打开自定义 Tk 菜单面板
"""

import os
import sys
import json
import math
import queue
import time
import threading
import winreg
import ctypes
import ctypes.wintypes
from pathlib import Path

import numpy as np
import sounddevice as sd
from PIL import Image, ImageDraw
import tkinter as tk
from tkinter import messagebox

try:
    from ctypes import POINTER, cast
    from comtypes import CLSCTX_ALL, CoInitialize, CoUninitialize
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
    SYSTEM_VOLUME_API_AVAILABLE = True
except Exception:
    POINTER = None
    cast = None
    CLSCTX_ALL = None
    CoInitialize = None
    CoUninitialize = None
    AudioUtilities = None
    IAudioEndpointVolume = None
    SYSTEM_VOLUME_API_AVAILABLE = False

try:
    import win32api
    import win32con
    import win32gui
    WIN32_TRAY_AVAILABLE = True
except Exception:
    win32api = None
    win32con = None
    win32gui = None
    WIN32_TRAY_AVAILABLE = False


# ── 常量 ──────────────────────────────────────────────────────────────────────
APP_NAME = "TweeterKeeper"
REG_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
CONFIG_DIR = Path(os.environ.get("APPDATA", ".")) / APP_NAME
CONFIG_FILE = CONFIG_DIR / "config.json"
TRAY_ICON_ACTIVE_FILE = CONFIG_DIR / "tray_icon_active.ico"
TRAY_ICON_INACTIVE_FILE = CONFIG_DIR / "tray_icon_inactive.ico"

REVIVE_HOTKEY_MOD = 0x0007
REVIVE_HOTKEY_VK = 0x54  # Ctrl+Alt+Shift+T

SAMPLE_RATE = 48000
CHANNELS = 2
BLOCKSIZE = 4800
SUPPORTED_FREQUENCIES = [16000, 17000, 18000, 19000, 20000, 21000, 22000, 23000]
DEFAULT_FREQUENCY = 20000
DEFAULT_LINK_RULES = [
    {"max_pc": 40, "sine_volume": 10},
    {"max_pc": 45, "sine_volume": 8},
    {"max_pc": 50, "sine_volume": 6},
    {"max_pc": 55, "sine_volume": 4},
    {"max_pc": 60, "sine_volume": 3},
    {"max_pc": 65, "sine_volume": 2},
    {"max_pc": 80, "sine_volume": 1},
]
DEFAULT_LINK_MUTE_ABOVE = 80

DEFAULT_CONFIG = {
    "volume": 10,
    "autostart": False,
    "silent_mode": False,
    "muted": False,
    "frequency": DEFAULT_FREQUENCY,
    "smart_link_enabled": False,
    "smart_link_mute_above": DEFAULT_LINK_MUTE_ABOVE,
    "smart_link_rules": DEFAULT_LINK_RULES,
}

SYSTEM_AWARE_CONTEXT = ctypes.c_void_p(-2)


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


# ── 配置 ──────────────────────────────────────────────────────────────────────
def _normalize_rules(raw_rules):
    cleaned = []
    for row in raw_rules or []:
        if not isinstance(row, dict):
            continue
        try:
            threshold = int(row.get("max_pc", 0))
            sine_volume = int(row.get("sine_volume", 0))
        except Exception:
            continue
        threshold = max(0, min(100, threshold))
        sine_volume = max(0, min(100, sine_volume))
        cleaned.append({"max_pc": threshold, "sine_volume": sine_volume})

    if not cleaned:
        cleaned = [dict(x) for x in DEFAULT_LINK_RULES]

    deduped = {}
    for row in cleaned:
        deduped[row["max_pc"]] = row["sine_volume"]
    ordered = [{"max_pc": k, "sine_volume": deduped[k]} for k in sorted(deduped.keys())]
    return ordered


def _normalize_config(cfg):
    normalized = DEFAULT_CONFIG.copy()
    normalized.update(cfg or {})

    legacy_signal = normalized.pop("signal", None)
    if legacy_signal in ("noise", "sine") and "frequency" not in (cfg or {}):
        normalized["frequency"] = DEFAULT_FREQUENCY

    try:
        freq = int(normalized.get("frequency", DEFAULT_FREQUENCY))
    except Exception:
        freq = DEFAULT_FREQUENCY
    if freq not in SUPPORTED_FREQUENCIES:
        freq = DEFAULT_FREQUENCY
    normalized["frequency"] = freq

    try:
        vol = int(normalized.get("volume", DEFAULT_CONFIG["volume"]))
    except Exception:
        vol = DEFAULT_CONFIG["volume"]
    normalized["volume"] = max(0, min(100, vol))

    normalized["autostart"] = bool(normalized.get("autostart", False))
    normalized["silent_mode"] = bool(normalized.get("silent_mode", False))
    normalized["muted"] = bool(normalized.get("muted", False))
    normalized["smart_link_enabled"] = bool(normalized.get("smart_link_enabled", False))

    try:
        mute_above = int(normalized.get("smart_link_mute_above", DEFAULT_LINK_MUTE_ABOVE))
    except Exception:
        mute_above = DEFAULT_LINK_MUTE_ABOVE
    normalized["smart_link_mute_above"] = max(0, min(100, mute_above))
    normalized["smart_link_rules"] = _normalize_rules(normalized.get("smart_link_rules"))
    return normalized


def load_config():
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        if CONFIG_FILE.exists():
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                return _normalize_config(json.load(f))
    except Exception:
        pass
    return _normalize_config(DEFAULT_CONFIG)


def save_config(cfg):
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        cleaned = _normalize_config(cfg)
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(cleaned, f, indent=2, ensure_ascii=False)
    except Exception:
        pass


# ── 自启动 ────────────────────────────────────────────────────────────────────
def set_autostart(enable):
    exe = (
        sys.executable
        if getattr(sys, "frozen", False)
        else f'"{sys.executable}" "{Path(__file__).resolve()}"'
    )
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_KEY, 0, winreg.KEY_SET_VALUE)
        if enable:
            winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, exe)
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


# ══════════════════════════════════════════════════════════════════════════════
# 音频引擎
# ══════════════════════════════════════════════════════════════════════════════
class AudioEngine:
    def __init__(self):
        self._volume = 0.10
        self._muted = False
        self._stream = None
        self._phase = 0.0
        self._frequency = float(DEFAULT_FREQUENCY)
        self._phase_inc = 2.0 * math.pi * self._frequency / SAMPLE_RATE

    def _callback(self, outdata: np.ndarray, frames: int, time_info, status):
        if self._muted or self._volume == 0.0:
            outdata[:] = 0
            return

        amp = self._volume * 0.7071
        phases = self._phase + self._phase_inc * np.arange(frames)
        mono = (amp * np.sin(phases)).astype(np.float32)
        self._phase = math.fmod(self._phase + self._phase_inc * frames, 2.0 * math.pi)

        outdata[:, 0] = mono
        outdata[:, 1] = mono

    def start(self):
        self._stream = sd.OutputStream(
            samplerate=SAMPLE_RATE,
            channels=CHANNELS,
            dtype="float32",
            blocksize=BLOCKSIZE,
            callback=self._callback,
        )
        self._stream.start()

    def stop(self):
        if self._stream:
            self._stream.stop()
            self._stream.close()
            self._stream = None

    def set_volume(self, vol_pct: int):
        self._volume = max(0, min(100, int(vol_pct))) / 100.0

    def set_muted(self, muted: bool):
        self._muted = bool(muted)

    def set_frequency(self, hz: int):
        hz = int(hz)
        if hz not in SUPPORTED_FREQUENCIES:
            hz = DEFAULT_FREQUENCY
        self._frequency = float(hz)
        self._phase_inc = 2.0 * math.pi * self._frequency / SAMPLE_RATE
        self._phase = 0.0


class SystemVolumeReader:
    def __init__(self):
        self._endpoint = None

    def reset(self):
        self._endpoint = None

    def _resolve_endpoint(self):
        device = AudioUtilities.GetSpeakers()
        endpoint = getattr(device, "EndpointVolume", None)
        if endpoint is not None:
            return endpoint

        activate_target = getattr(device, "Activate", None)
        if activate_target is None:
            activate_target = getattr(getattr(device, "dev", None), "Activate", None)
        if activate_target is None:
            raise RuntimeError(f"不支持的扬声器对象类型: {type(device).__name__}")

        interface = activate_target(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
        return cast(interface, POINTER(IAudioEndpointVolume))

    def _ensure_endpoint(self):
        if self._endpoint is None:
            self._endpoint = self._resolve_endpoint()

    def get_percent(self):
        last_error = None
        for _ in range(2):
            try:
                self._ensure_endpoint()
                scalar = float(self._endpoint.GetMasterVolumeLevelScalar())
                return max(0, min(100, int(round(scalar * 100.0))))
            except Exception as exc:
                last_error = exc
                self.reset()
        raise RuntimeError(str(last_error) if last_error else "unknown")


# ══════════════════════════════════════════════════════════════════════════════
# Win32 托盘图标
# ══════════════════════════════════════════════════════════════════════════════
class Win32TrayIcon:
    WM_TRAY = 0x8001
    WM_UPDATE_ICON = 0x8002

    def __init__(self, app, image: Image.Image, title=APP_NAME, active=True):
        if not WIN32_TRAY_AVAILABLE:
            raise RuntimeError("当前环境缺少 pywin32，无法创建托盘图标。")
        self.app = app
        self.image = image
        self.title = title
        self.hwnd = None
        self._class_name = f"{APP_NAME}_TrayWindow"
        self._visible = False
        self._taskbar_restart = None
        self._desired_active = bool(active)
        self._current_active = None
        self._active_hicon = None
        self._inactive_hicon = None

    @property
    def visible(self):
        return self._visible

    @visible.setter
    def visible(self, value):
        if value:
            self.show()
        else:
            self.hide()

    def _write_icon_file(self, path, image):
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        try:
            image.save(str(path), format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (64, 64)])
        except Exception:
            image.save(str(path), format="ICO")

    def _load_hicon_from_path(self, path):
        flags = win32con.LR_LOADFROMFILE | win32con.LR_DEFAULTSIZE
        return win32gui.LoadImage(0, str(path), win32con.IMAGE_ICON, 0, 0, flags)

    def _ensure_icons_loaded(self):
        if self._active_hicon is not None and self._inactive_hicon is not None:
            return
        self._write_icon_file(TRAY_ICON_ACTIVE_FILE, make_icon(active=True))
        self._write_icon_file(TRAY_ICON_INACTIVE_FILE, make_icon(active=False))
        self._active_hicon = self._load_hicon_from_path(TRAY_ICON_ACTIVE_FILE)
        self._inactive_hicon = self._load_hicon_from_path(TRAY_ICON_INACTIVE_FILE)

    def _make_nid(self, hicon):
        flags = win32gui.NIF_ICON | win32gui.NIF_MESSAGE | win32gui.NIF_TIP
        return (self.hwnd, 0, flags, self.WM_TRAY, hicon, self.title)

    def _icon_handle_for_state(self, active):
        self._ensure_icons_loaded()
        return self._active_hicon if active else self._inactive_hicon

    def _apply_icon_state(self, active):
        active = bool(active)
        self._desired_active = active
        if self.hwnd is None or not self._visible:
            return
        if self._current_active is active:
            return
        hicon = self._icon_handle_for_state(active)
        win32gui.Shell_NotifyIcon(win32gui.NIM_MODIFY, self._make_nid(hicon))
        self._current_active = active

    def _add_icon(self):
        if self.hwnd is None:
            return
        active = bool(self._desired_active)
        hicon = self._icon_handle_for_state(active)
        win32gui.Shell_NotifyIcon(win32gui.NIM_ADD, self._make_nid(hicon))
        self._current_active = active
        self._visible = True

    def update_icon(self, active=True):
        active = bool(active)
        self._desired_active = active
        if self.hwnd is None or not self._visible:
            return
        if self._current_active is active:
            return
        win32gui.PostMessage(self.hwnd, self.WM_UPDATE_ICON, 1 if active else 0, 0)

    def show(self):
        if self.hwnd is None:
            return
        if not self._visible:
            self._add_icon()

    def hide(self):
        if self.hwnd is None:
            return
        if self._visible:
            try:
                win32gui.Shell_NotifyIcon(win32gui.NIM_DELETE, (self.hwnd, 0))
            except Exception:
                pass
            self._visible = False

    def stop(self):
        if self.hwnd is not None:
            win32gui.PostMessage(self.hwnd, win32con.WM_CLOSE, 0, 0)

    def _on_taskbar_restart(self, hwnd, msg, wparam, lparam):
        if self._visible:
            self._add_icon()
        return 0

    def _on_notify(self, hwnd, msg, wparam, lparam):
        if lparam == win32con.WM_LBUTTONUP:
            self.app.on_tray_left_click()
        elif lparam in (win32con.WM_RBUTTONUP, win32con.WM_CONTEXTMENU):
            x, y = win32gui.GetCursorPos()
            self.app.on_tray_right_click(x, y)
        return 0

    def _on_update_icon(self, hwnd, msg, wparam, lparam):
        self._apply_icon_state(bool(wparam))
        return 0

    def _on_destroy(self, hwnd, msg, wparam, lparam):
        try:
            self.hide()
        except Exception:
            pass
        win32gui.PostQuitMessage(0)
        return 0

    def run(self, setup=None):
        self._taskbar_restart = win32gui.RegisterWindowMessage("TaskbarCreated")
        message_map = {
            self.WM_TRAY: self._on_notify,
            self.WM_UPDATE_ICON: self._on_update_icon,
            win32con.WM_DESTROY: self._on_destroy,
            self._taskbar_restart: self._on_taskbar_restart,
        }

        hinst = win32api.GetModuleHandle(None)
        wc = win32gui.WNDCLASS()
        wc.hInstance = hinst
        wc.lpszClassName = self._class_name
        wc.lpfnWndProc = message_map
        try:
            win32gui.RegisterClass(wc)
        except Exception:
            pass

        self.hwnd = win32gui.CreateWindow(
            self._class_name,
            self._class_name,
            0,
            0,
            0,
            0,
            0,
            0,
            0,
            hinst,
            None,
        )
        self._add_icon()
        if callable(setup):
            setup(self)
        win32gui.PumpMessages()


# ══════════════════════════════════════════════════════════════════════════════
# UI 层
# ══════════════════════════════════════════════════════════════════════════════
class VolumePopup:
    _instance = None
    _lock = threading.Lock()

    @classmethod
    def request_refresh(cls):
        with cls._lock:
            inst = cls._instance
        if inst and inst.running:
            inst._queue.put(("refresh", None))

    @classmethod
    def show(cls, app):
        with cls._lock:
            if cls._instance is None or not cls._instance.running:
                cls._instance = cls(app)
                cls._instance.open()
            else:
                cls._instance.app = app
        cls._instance.show_window()

    @classmethod
    def show_tray_menu(cls, app, x, y):
        with cls._lock:
            if cls._instance is None or not cls._instance.running:
                cls._instance = cls(app)
                cls._instance.open()
            else:
                cls._instance.app = app
        cls._instance.show_tray_menu_window(x, y)

    @classmethod
    def shutdown(cls):
        with cls._lock:
            inst = cls._instance
            cls._instance = None
        if inst:
            inst.close_forever()

    def __init__(self, app):
        self.app = app
        self.running = False
        self.visible = False
        self.root = None
        self.window = None
        self.settings_window = None
        self.tray_menu_window = None
        self._queue = queue.Queue()
        self._ready = threading.Event()
        self._thread = None

        self._mute_var = None
        self._vol_var = None
        self._mode_var = None
        self._status_var = None
        self._link_btn_var = None
        self._slider = None
        self._rule_threshold_vars = []
        self._rule_volume_vars = []
        self._mute_above_var = None
        self._autostart_btn_var = None
        self._freq_buttons = {}

        self._tray_status_var = None
        self._tray_link_var = None
        self._tray_mute_var = None
        self._tray_autostart_var = None
        self._tray_freq_buttons = {}
        self._suppress_slider_callback = False

        self._main_size = (440, 280)

    def open(self):
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        self._ready.wait(timeout=2.0)

    def show_window(self):
        self._queue.put(("show", None))

    def show_tray_menu_window(self, x, y):
        self._queue.put(("show_tray_menu", (x, y)))

    def close_forever(self):
        self._queue.put(("shutdown", None))

    def open_link_settings_async(self):
        self._queue.put(("open_settings", None))

    def _get_work_area(self, win):
        try:
            rect = ctypes.wintypes.RECT()
            if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
                return rect.left, rect.top, rect.right, rect.bottom
        except Exception:
            pass
        return 0, 0, win.winfo_screenwidth(), win.winfo_screenheight()

    def _position_bottom_right(self, win, width, height, margin_x=12, margin_y=24):
        try:
            win.update_idletasks()
            left, top, right, bottom = self._get_work_area(win)
            x = max(left, right - width - margin_x)
            y = max(top, bottom - height - margin_y)
            win.geometry(f"{width}x{height}+{x}+{y}")
        except Exception:
            pass

    def _position_near_cursor(self, win, cursor_x, cursor_y, margin=8):
        try:
            win.update_idletasks()
            width = win.winfo_reqwidth()
            height = win.winfo_reqheight()
            sw = win.winfo_screenwidth()
            sh = win.winfo_screenheight()
            x = cursor_x
            y = cursor_y - 4
            if x + width > sw - margin:
                x = sw - width - margin
            if y + height > sh - margin:
                y = sh - height - margin
            x = max(margin, x)
            y = max(margin, y)
            win.geometry(f"{width}x{height}+{x}+{y}")
        except Exception:
            pass

    def _make_hover_label_button(self, parent, text=None, textvariable=None, command=None, danger=False):
        normal_bg = "#181825"
        hover_bg = "#313244" if not danger else "#f38ba8"
        normal_fg = "#cdd6f4" if not danger else "#f38ba8"
        hover_fg = "#cdd6f4" if not danger else "#11111b"

        btn = tk.Label(
            parent,
            text=text,
            textvariable=textvariable,
            anchor="w",
            justify="left",
            font=self.app.ui_font(10),
            fg=normal_fg,
            bg=normal_bg,
            padx=self.app.scale_px(12),
            pady=self.app.scale_px(8),
            cursor="hand2",
        )
        btn.pack(fill="x", pady=(0, 1))

        def on_enter(_event):
            btn.configure(bg=hover_bg, fg=hover_fg)

        def on_leave(_event):
            btn.configure(bg=normal_bg, fg=normal_fg)

        def on_click(_event):
            if callable(command):
                command()

        btn.bind("<Enter>", on_enter)
        btn.bind("<Leave>", on_leave)
        btn.bind("<Button-1>", on_click)
        return btn

    def _make_separator(self, parent):
        tk.Frame(parent, bg="#313244", height=1).pack(fill="x", pady=(4, 4))

    def _run(self):
        self.root = tk.Tk()
        try:
            self.root.tk.call("tk", "scaling", self.app.tk_scaling())
            self.root.option_add("*Font", self.app.ui_font(9))
        except Exception:
            pass
        self.root.withdraw()

        self._build_main_window()
        self.running = True
        self._ready.set()
        self._sync_from_app()
        self.root.after(50, self._pump_queue)
        self.root.after(750, self._refresh_live_status)
        self.root.mainloop()

        self.running = False
        self.visible = False
        self.window = None
        self.settings_window = None
        self.tray_menu_window = None
        self.root = None

    def _build_main_window(self):
        self.window = tk.Toplevel(self.root)
        self.window.withdraw()
        self.window.overrideredirect(True)
        self.window.attributes("-topmost", True)
        self.window.attributes("-alpha", 0.96)
        self.window.configure(bg="#1e1e2e")
        self.window.protocol("WM_DELETE_WINDOW", self._hide_window)

        width, height = self.app.scale_size(self._main_size)
        self._position_bottom_right(self.window, width, height)

        header = tk.Frame(self.window, bg="#1e1e2e")
        header.pack(fill="x", padx=14, pady=(10, 0))
        tk.Label(
            header,
            text="TweeterKeeper",
            font=self.app.ui_font(10, "bold"),
            fg="#7c7caa",
            bg="#1e1e2e",
        ).pack(side="left")

        self._mute_var = tk.StringVar()
        self._vol_var = tk.StringVar()
        self._mode_var = tk.StringVar()
        self._status_var = tk.StringVar()
        self._link_btn_var = tk.StringVar()
        self._autostart_btn_var = tk.StringVar()

        tk.Button(
            header,
            textvariable=self._mute_var,
            font=self.app.ui_font(9),
            fg="#cdd6f4",
            bg="#313244",
            activeforeground="#cdd6f4",
            activebackground="#45475a",
            relief="flat",
            bd=0,
            padx=6,
            pady=2,
            cursor="hand2",
            command=self._toggle_mute,
        ).pack(side="right")

        tk.Label(
            self.window,
            textvariable=self._mode_var,
            font=self.app.ui_font(10),
            fg="#a6adc8",
            bg="#1e1e2e",
        ).pack(pady=(6, 0))

        tk.Label(
            self.window,
            textvariable=self._vol_var,
            font=self.app.ui_font(24, "bold"),
            fg="#cdd6f4",
            bg="#1e1e2e",
        ).pack()

        tk.Label(
            self.window,
            textvariable=self._status_var,
            font=self.app.ui_font(10),
            fg="#94e2d5",
            bg="#1e1e2e",
        ).pack(pady=(0, 4))

        quick_head = tk.Frame(self.window, bg="#1e1e2e")
        quick_head.pack(fill="x", padx=14, pady=(0, 4))
        tk.Label(
            quick_head,
            text="频率快捷",
            font=self.app.ui_font(9),
            fg="#7f849c",
            bg="#1e1e2e",
        ).pack(anchor="w")

        quick_grid = tk.Frame(self.window, bg="#1e1e2e")
        quick_grid.pack(fill="x", padx=14, pady=(0, 8))
        for idx, freq in enumerate(SUPPORTED_FREQUENCIES):
            btn = tk.Button(
                quick_grid,
                text=f"{freq // 1000}k",
                font=self.app.ui_font(8),
                fg="#cdd6f4",
                bg="#313244",
                activeforeground="#11111b",
                activebackground="#89b4fa",
                relief="flat",
                bd=0,
                padx=8,
                pady=4,
                cursor="hand2",
                command=lambda f=freq: self._set_frequency_from_ui(f),
            )
            btn.grid(row=idx // 4, column=idx % 4, padx=4, pady=3, sticky="ew")
            quick_grid.grid_columnconfigure(idx % 4, weight=1)
            self._freq_buttons[freq] = btn

        slider_head = tk.Frame(self.window, bg="#1e1e2e")
        slider_head.pack(fill="x", padx=14)
        tk.Label(
            slider_head,
            text="手动基准音量（联动关闭时直接生效）",
            font=self.app.ui_font(10),
            fg="#7f849c",
            bg="#1e1e2e",
        ).pack(anchor="w")

        row = tk.Frame(self.window, bg="#1e1e2e")
        row.pack(fill="x", padx=14, pady=(0, 6))
        tk.Label(row, text="0", font=self.app.ui_font(9), fg="#585b70", bg="#1e1e2e").pack(side="left")
        self._slider = tk.Scale(
            row,
            from_=0,
            to=100,
            orient="horizontal",
            showvalue=False,
            bg="#1e1e2e",
            fg="#cdd6f4",
            troughcolor="#313244",
            activebackground="#89b4fa",
            highlightthickness=0,
            bd=0,
            sliderlength=self.app.scale_px(22),
            command=self._on_slide,
        )
        self._slider.pack(side="left", fill="x", expand=True, padx=6)
        tk.Label(row, text="100", font=self.app.ui_font(9), fg="#585b70", bg="#1e1e2e").pack(side="right")

        action_row = tk.Frame(self.window, bg="#1e1e2e")
        action_row.pack(fill="x", padx=14, pady=(0, 10))
        tk.Button(
            action_row,
            textvariable=self._link_btn_var,
            font=self.app.ui_font(9),
            fg="#cdd6f4",
            bg="#313244",
            activeforeground="#cdd6f4",
            activebackground="#45475a",
            relief="flat",
            bd=0,
            padx=6,
            pady=4,
            cursor="hand2",
            command=self._toggle_smart_link,
        ).pack(side="left")
        tk.Button(
            action_row,
            text="联动设置",
            font=self.app.ui_font(9),
            fg="#cdd6f4",
            bg="#313244",
            activeforeground="#cdd6f4",
            activebackground="#45475a",
            relief="flat",
            bd=0,
            padx=6,
            pady=4,
            cursor="hand2",
            command=self._open_link_settings,
        ).pack(side="left", padx=(8, 0))
        tk.Button(
            action_row,
            textvariable=self._autostart_btn_var,
            font=self.app.ui_font(9),
            fg="#cdd6f4",
            bg="#313244",
            activeforeground="#cdd6f4",
            activebackground="#45475a",
            relief="flat",
            bd=0,
            padx=6,
            pady=4,
            cursor="hand2",
            command=self._toggle_autostart_ui,
        ).pack(side="left", padx=(8, 0))
        tk.Button(
            action_row,
            text="完全静默",
            font=self.app.ui_font(9),
            fg="#cdd6f4",
            bg="#313244",
            activeforeground="#cdd6f4",
            activebackground="#45475a",
            relief="flat",
            bd=0,
            padx=6,
            pady=4,
            cursor="hand2",
            command=self._enter_silent_mode_ui,
        ).pack(side="left", padx=(8, 0))
        tk.Button(
            action_row,
            text="退出",
            font=self.app.ui_font(9),
            fg="#11111b",
            bg="#f38ba8",
            activeforeground="#11111b",
            activebackground="#eba0ac",
            relief="flat",
            bd=0,
            padx=10,
            pady=4,
            cursor="hand2",
            command=self._quit_from_ui,
        ).pack(side="right")

        self.window.bind("<FocusOut>", lambda e: self.window.after(150, self._check_focus))
        self.window.bind("<Escape>", lambda e: self._hide_window())

    def _ensure_tray_menu(self):
        if self.tray_menu_window is not None and self.tray_menu_window.winfo_exists():
            return

        self.tray_menu_window = tk.Toplevel(self.root)
        self.tray_menu_window.withdraw()
        self.tray_menu_window.overrideredirect(True)
        self.tray_menu_window.attributes("-topmost", True)
        self.tray_menu_window.configure(bg="#11111b")
        self.tray_menu_window.bind("<FocusOut>", lambda e: self.tray_menu_window.after(120, self._check_tray_menu_focus))
        self.tray_menu_window.bind("<Escape>", lambda e: self._hide_tray_menu())

        outer = tk.Frame(self.tray_menu_window, bg="#313244", bd=0)
        outer.pack(fill="both", expand=True)
        inner = tk.Frame(outer, bg="#181825", bd=0)
        inner.pack(fill="both", expand=True, padx=1, pady=1)

        self._tray_status_var = tk.StringVar()
        self._tray_link_var = tk.StringVar()
        self._tray_mute_var = tk.StringVar()
        self._tray_autostart_var = tk.StringVar()

        header = tk.Frame(inner, bg="#181825")
        header.pack(fill="x", padx=0, pady=0)
        tk.Label(
            header,
            text=APP_NAME,
            font=self.app.ui_font(10, "bold"),
            fg="#cdd6f4",
            bg="#181825",
            padx=self.app.scale_px(12),
            pady=self.app.scale_px(10),
            anchor="w",
        ).pack(fill="x")

        tk.Label(
            inner,
            textvariable=self._tray_status_var,
            font=self.app.ui_font(9),
            fg="#94e2d5",
            bg="#181825",
            justify="left",
            anchor="w",
            padx=self.app.scale_px(12),
            pady=self.app.scale_px(4),
        ).pack(fill="x")

        self._make_separator(inner)
        self._make_hover_label_button(inner, text="打开控制面板", command=self._tray_menu_open_panel)
        self._make_hover_label_button(inner, textvariable=self._tray_mute_var, command=self._tray_menu_toggle_mute)
        self._make_hover_label_button(inner, textvariable=self._tray_autostart_var, command=self._tray_menu_toggle_autostart)
        self._make_hover_label_button(inner, textvariable=self._tray_link_var, command=self._tray_menu_toggle_link)
        self._make_hover_label_button(inner, text="联动设置", command=self._tray_menu_open_link_settings)

        self._make_separator(inner)
        freq_box = tk.Frame(inner, bg="#181825")
        freq_box.pack(fill="x", padx=self.app.scale_px(10), pady=(2, 8))
        tk.Label(
            freq_box,
            text="频率快捷",
            font=self.app.ui_font(9),
            fg="#7f849c",
            bg="#181825",
            anchor="w",
        ).pack(fill="x", pady=(0, 6))
        freq_grid = tk.Frame(freq_box, bg="#181825")
        freq_grid.pack(fill="x")
        for idx, freq in enumerate(SUPPORTED_FREQUENCIES):
            btn = tk.Button(
                freq_grid,
                text=f"{freq // 1000}k",
                font=self.app.ui_font(8),
                fg="#cdd6f4",
                bg="#313244",
                activeforeground="#11111b",
                activebackground="#89b4fa",
                relief="flat",
                bd=0,
                padx=8,
                pady=4,
                cursor="hand2",
                command=lambda f=freq: self._tray_menu_set_frequency(f),
            )
            btn.grid(row=idx // 4, column=idx % 4, padx=3, pady=3, sticky="ew")
            freq_grid.grid_columnconfigure(idx % 4, weight=1)
            self._tray_freq_buttons[freq] = btn

        self._make_separator(inner)
        self._make_hover_label_button(inner, text="完全静默运行", command=self._tray_menu_enter_silent_mode)
        self._make_hover_label_button(inner, text="退出", command=self._tray_menu_quit, danger=True)

    def _pump_queue(self):
        if not self.root:
            return
        try:
            while True:
                cmd, payload = self._queue.get_nowait()
                if cmd == "show":
                    self._show_window()
                elif cmd == "show_tray_menu":
                    x, y = payload
                    self._show_tray_menu(x, y)
                elif cmd == "open_settings":
                    self._show_window()
                    self._open_link_settings()
                elif cmd == "refresh":
                    self._sync_from_app()
                elif cmd == "shutdown":
                    self._shutdown_ui()
                    return
        except queue.Empty:
            pass
        self.root.after(50, self._pump_queue)

    def _sync_from_app(self):
        snapshot = self.app.get_runtime_snapshot()
        manual_vol = int(snapshot["manual_volume"])
        actual_vol = int(snapshot["effective_volume"])
        system_vol = snapshot["system_volume"]
        smart_enabled = snapshot["smart_link_enabled"]
        effective_muted = snapshot["effective_muted"]
        auto_muted = snapshot["auto_link_muted"]

        if self._slider is not None:
            try:
                current_slider = int(float(self._slider.get()))
            except Exception:
                current_slider = None
            if current_slider != manual_vol:
                self._suppress_slider_callback = True
                try:
                    self._slider.set(manual_vol)
                finally:
                    self._suppress_slider_callback = False
        if self._mode_var is not None:
            self._mode_var.set(f"当前输出：{snapshot['frequency'] // 1000}kHz 正弦波")
        if self._vol_var is not None:
            self._vol_var.set("静音" if effective_muted else f"{actual_vol}%")
        if self._status_var is not None:
            if smart_enabled:
                if system_vol is None:
                    err = snapshot.get("system_volume_error") or "未获取到系统音量"
                    tail = f"当前联动：系统音量读取失败（{err}）"
                elif auto_muted:
                    tail = f"当前联动：系统 {system_vol}% → 正弦波静音"
                else:
                    tail = f"当前联动：系统 {system_vol}% → 正弦波 {actual_vol}%"
                self._status_var.set(tail)
            else:
                self._status_var.set(f"当前手动：正弦波 {manual_vol}%")
        if self._link_btn_var is not None:
            self._link_btn_var.set("联动：开" if smart_enabled else "联动：关")
        if self._autostart_btn_var is not None:
            self._autostart_btn_var.set("自启：开" if self.app.config.get("autostart", False) else "自启：关")
        for freq, btn in self._freq_buttons.items():
            self._style_freq_button(btn, snapshot["frequency"] == freq)

        if self._tray_status_var is not None:
            left = "已静音" if effective_muted else f"实际音量 {actual_vol}%"
            if smart_enabled:
                if system_vol is None:
                    right = "系统音量读取失败"
                elif auto_muted:
                    right = f"系统 {system_vol}% → 静音"
                else:
                    right = f"系统 {system_vol}% → 正弦波 {actual_vol}%"
            else:
                right = f"{snapshot['frequency'] // 1000}kHz 正弦波"
            self._tray_status_var.set(f"{left}\n{right}")
        if self._tray_link_var is not None:
            self._tray_link_var.set("联动：开" if smart_enabled else "联动：关")
        if self._tray_mute_var is not None:
            self._tray_mute_var.set("取消静音" if snapshot["manual_muted"] else "静音")
        if self._tray_autostart_var is not None:
            self._tray_autostart_var.set("开机自启：开" if self.app.config.get("autostart", False) else "开机自启：关")
        for freq, btn in self._tray_freq_buttons.items():
            self._style_freq_button(btn, snapshot["frequency"] == freq)

        self._refresh_mute_label()

    def _style_freq_button(self, btn, active):
        try:
            if active:
                btn.configure(bg="#89b4fa", fg="#11111b", activebackground="#74c7ec", activeforeground="#11111b")
            else:
                btn.configure(bg="#313244", fg="#cdd6f4", activebackground="#89b4fa", activeforeground="#11111b")
        except Exception:
            pass

    def _refresh_live_status(self):
        if self.root is None:
            return
        settings_alive = self.settings_window is not None and self.settings_window.winfo_exists() and self.settings_window.state() == "normal"
        tray_alive = self.tray_menu_window is not None and self.tray_menu_window.winfo_exists() and self.tray_menu_window.state() == "normal"
        if self.visible or settings_alive or tray_alive:
            self._sync_from_app()
            delay = 750
        else:
            delay = 1500
        self.root.after(delay, self._refresh_live_status)

    def _show_window(self):
        if not self.window:
            return
        self._hide_tray_menu()
        self._sync_from_app()
        self._position_bottom_right(self.window, *self.app.scale_size(self._main_size))
        self.window.deiconify()
        self.window.lift()
        self.window.attributes("-topmost", True)
        try:
            self.window.focus_force()
        except Exception:
            pass
        self.visible = True

    def _hide_window(self):
        if not self.window:
            return
        try:
            self.window.withdraw()
        except Exception:
            pass
        self.visible = False

    def _show_tray_menu(self, cursor_x, cursor_y):
        self._hide_window()
        self._ensure_tray_menu()
        self._sync_from_app()
        self._position_near_cursor(self.tray_menu_window, cursor_x, cursor_y)
        self.tray_menu_window.deiconify()
        self.tray_menu_window.lift()
        try:
            self.tray_menu_window.focus_force()
        except Exception:
            pass

    def _hide_tray_menu(self):
        if self.tray_menu_window is None:
            return
        try:
            self.tray_menu_window.withdraw()
        except Exception:
            pass

    def _check_tray_menu_focus(self):
        if self.tray_menu_window is None or not self.tray_menu_window.winfo_exists():
            return
        try:
            if self.tray_menu_window.focus_get() is None:
                self._hide_tray_menu()
        except Exception:
            self._hide_tray_menu()

    def _shutdown_ui(self):
        self.visible = False
        try:
            if self.settings_window is not None:
                self.settings_window.destroy()
        except Exception:
            pass
        try:
            if self.tray_menu_window is not None:
                self.tray_menu_window.destroy()
        except Exception:
            pass
        try:
            if self.window is not None:
                self.window.destroy()
        except Exception:
            pass
        try:
            if self.root is not None:
                self.root.quit()
                self.root.destroy()
        except Exception:
            pass

    def _on_slide(self, val):
        if self._suppress_slider_callback:
            return
        vol = int(float(val))
        self.app.set_manual_volume(vol)
        self._sync_from_app()

    def _toggle_mute(self):
        self.app.toggle_manual_mute()
        self._sync_from_app()

    def _toggle_smart_link(self):
        ok, message = self.app.toggle_smart_link()
        if not ok and self.window is not None:
            messagebox.showwarning("TweeterKeeper", message, parent=self.window)
        self._sync_from_app()

    def _set_frequency_from_ui(self, freq):
        self.app.set_frequency_direct(freq)
        self._sync_from_app()

    def _toggle_autostart_ui(self):
        self.app.toggle_autostart_direct()
        self._sync_from_app()

    def _enter_silent_mode_ui(self):
        self._hide_window()
        self.app.enter_silent_mode_direct()

    def _quit_from_ui(self):
        self.app.quit_from_ui()

    def _tray_menu_open_panel(self):
        self._hide_tray_menu()
        self._show_window()

    def _tray_menu_toggle_mute(self):
        self.app.toggle_manual_mute()
        self._sync_from_app()

    def _tray_menu_toggle_autostart(self):
        self.app.toggle_autostart_direct()
        self._sync_from_app()

    def _tray_menu_toggle_link(self):
        ok, message = self.app.toggle_smart_link()
        if not ok and self.tray_menu_window is not None:
            messagebox.showwarning("TweeterKeeper", message, parent=self.tray_menu_window)
        self._sync_from_app()

    def _tray_menu_open_link_settings(self):
        self._hide_tray_menu()
        self._open_link_settings()

    def _tray_menu_set_frequency(self, freq):
        self.app.set_frequency_direct(freq)
        self._sync_from_app()

    def _tray_menu_enter_silent_mode(self):
        self._hide_tray_menu()
        self.app.enter_silent_mode_direct()

    def _tray_menu_quit(self):
        self.app.quit_from_ui()

    def _open_link_settings(self):
        if not SYSTEM_VOLUME_API_AVAILABLE:
            parent = self.window if self.window is not None else None
            messagebox.showwarning("TweeterKeeper", "当前环境缺少 pycaw/comtypes，无法启用系统音量联动。", parent=parent)
            return

        if self.settings_window is not None and self.settings_window.winfo_exists():
            self._sync_from_app()
            self.settings_window.deiconify()
            self.settings_window.lift()
            try:
                self.settings_window.focus_force()
            except Exception:
                pass
            return

        snapshot = self.app.get_runtime_snapshot()
        settings = snapshot["smart_link_rules"]
        self._hide_tray_menu()

        self.settings_window = tk.Toplevel(self.window)
        self.settings_window.title("联动设置")
        self.settings_window.configure(bg="#1e1e2e")
        self.settings_window.attributes("-topmost", True)
        self.settings_window.resizable(False, False)
        self.settings_window.transient(self.window)

        wrapper = tk.Frame(self.settings_window, bg="#1e1e2e")
        wrapper.pack(fill="both", expand=True, padx=14, pady=12)

        title = tk.Label(
            wrapper,
            text="系统音量反向联动（阶梯方式）",
            font=self.app.ui_font(11, "bold"),
            fg="#cdd6f4",
            bg="#1e1e2e",
        )
        title.pack(anchor="w")

        tip = tk.Label(
            wrapper,
            text="规则含义：系统音量 <= 阈值时，正弦波切到对应音量；高于“静音阈值”时静音。",
            font=self.app.ui_font(9),
            fg="#7f849c",
            bg="#1e1e2e",
            justify="left",
            wraplength=self.app.scale_px(360),
        )
        tip.pack(anchor="w", pady=(4, 10))

        switch_text = tk.StringVar(value="已启用" if snapshot["smart_link_enabled"] else "未启用")
        tk.Label(wrapper, text="功能状态", font=self.app.ui_font(9), fg="#a6adc8", bg="#1e1e2e").pack(anchor="w")
        tk.Label(wrapper, textvariable=switch_text, font=self.app.ui_font(10, "bold"), fg="#94e2d5", bg="#1e1e2e").pack(anchor="w")
        current_sys = snapshot.get("system_volume")
        current_err = snapshot.get("system_volume_error")
        current_text = f"当前系统音量：{current_sys}%" if current_sys is not None else f"当前系统音量：读取失败（{current_err or '未知原因'}）"
        tk.Label(wrapper, text=current_text, font=self.app.ui_font(9), fg="#7f849c", bg="#1e1e2e").pack(anchor="w", pady=(0, 8))

        mute_row = tk.Frame(wrapper, bg="#1e1e2e")
        mute_row.pack(fill="x", pady=(0, 8))
        tk.Label(mute_row, text="系统音量 >", width=12, anchor="w", font=self.app.ui_font(9), fg="#cdd6f4", bg="#1e1e2e").pack(side="left")
        self._mute_above_var = tk.IntVar(value=int(snapshot["smart_link_mute_above"]))
        tk.Spinbox(mute_row, from_=0, to=100, width=6, textvariable=self._mute_above_var).pack(side="left")
        tk.Label(mute_row, text="时，正弦波静音", font=self.app.ui_font(9), fg="#cdd6f4", bg="#1e1e2e").pack(side="left", padx=(8, 0))

        header = tk.Frame(wrapper, bg="#1e1e2e")
        header.pack(fill="x", pady=(2, 4))
        tk.Label(header, text="系统音量 <=", width=14, anchor="w", font=self.app.ui_font(9, "bold"), fg="#cdd6f4", bg="#1e1e2e").pack(side="left")
        tk.Label(header, text="正弦波音量", width=12, anchor="w", font=self.app.ui_font(9, "bold"), fg="#cdd6f4", bg="#1e1e2e").pack(side="left")

        self._rule_threshold_vars = []
        self._rule_volume_vars = []
        for row in settings:
            line = tk.Frame(wrapper, bg="#1e1e2e")
            line.pack(fill="x", pady=2)
            threshold_var = tk.IntVar(value=int(row["max_pc"]))
            volume_var = tk.IntVar(value=int(row["sine_volume"]))
            self._rule_threshold_vars.append(threshold_var)
            self._rule_volume_vars.append(volume_var)
            tk.Spinbox(line, from_=0, to=100, width=8, textvariable=threshold_var).pack(side="left")
            tk.Label(line, text="→", font=self.app.ui_font(10), fg="#cdd6f4", bg="#1e1e2e").pack(side="left", padx=8)
            tk.Spinbox(line, from_=0, to=100, width=8, textvariable=volume_var).pack(side="left")

        footer = tk.Frame(wrapper, bg="#1e1e2e")
        footer.pack(fill="x", pady=(14, 0))

        tk.Button(
            footer,
            text="恢复默认",
            font=self.app.ui_font(9),
            fg="#cdd6f4",
            bg="#313244",
            activeforeground="#cdd6f4",
            activebackground="#45475a",
            relief="flat",
            bd=0,
            padx=8,
            pady=4,
            cursor="hand2",
            command=self._reset_link_defaults,
        ).pack(side="left")

        tk.Button(
            footer,
            text="保存并应用",
            font=self.app.ui_font(9),
            fg="#11111b",
            bg="#94e2d5",
            activeforeground="#11111b",
            activebackground="#89dceb",
            relief="flat",
            bd=0,
            padx=10,
            pady=4,
            cursor="hand2",
            command=lambda: self._save_link_settings(switch_text),
        ).pack(side="right")

        self.settings_window.update_idletasks()
        self._position_bottom_right(
            self.settings_window,
            self.settings_window.winfo_reqwidth(),
            self.settings_window.winfo_reqheight(),
        )
        try:
            self.settings_window.focus_force()
        except Exception:
            pass

    def _reset_link_defaults(self):
        if self._mute_above_var is not None:
            self._mute_above_var.set(DEFAULT_LINK_MUTE_ABOVE)
        for idx, row in enumerate(DEFAULT_LINK_RULES):
            if idx < len(self._rule_threshold_vars):
                self._rule_threshold_vars[idx].set(row["max_pc"])
                self._rule_volume_vars[idx].set(row["sine_volume"])

    def _save_link_settings(self, switch_text):
        try:
            mute_above = int(self._mute_above_var.get()) if self._mute_above_var is not None else DEFAULT_LINK_MUTE_ABOVE
            rules = []
            for threshold_var, volume_var in zip(self._rule_threshold_vars, self._rule_volume_vars):
                rules.append({
                    "max_pc": int(threshold_var.get()),
                    "sine_volume": int(volume_var.get()),
                })
        except Exception:
            messagebox.showwarning("TweeterKeeper", "请输入 0 到 100 的整数。", parent=self.settings_window)
            return

        ok, message = self.app.update_smart_link_settings(mute_above, rules, enable_after_save=True)
        if not ok:
            messagebox.showwarning("TweeterKeeper", message, parent=self.settings_window)
            return

        switch_text.set("已启用")
        self._sync_from_app()
        messagebox.showinfo("TweeterKeeper", "联动设置已保存并生效。", parent=self.settings_window)

    def _refresh_mute_label(self):
        snapshot = self.app.get_runtime_snapshot()
        if self._mute_var is not None:
            self._mute_var.set("  取消静音  " if snapshot["manual_muted"] else "  静音  ")

    def _check_focus(self):
        if self.window and self.visible:
            try:
                focus = self.window.focus_get()
                settings_alive = self.settings_window and self.settings_window.winfo_exists()
                menu_alive = self.tray_menu_window and self.tray_menu_window.winfo_exists() and self.tray_menu_window.state() == "normal"
                if focus is None and not settings_alive and not menu_alive:
                    self._hide_window()
            except Exception:
                self._hide_window()


def make_icon(active=True):
    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    bg = (41, 182, 246, 220) if active else (120, 120, 120, 180)
    draw.ellipse([2, 2, size - 2, size - 2], fill=bg)
    wc = (255, 255, 255, 230)
    cx = cy = size // 2
    draw.ellipse([cx - 4, cy - 4, cx + 4, cy + 4], fill=wc)
    draw.arc([cx - 12, cy - 12, cx + 12, cy + 12], start=315, end=225, fill=wc, width=3)
    draw.arc([cx - 20, cy - 20, cx + 20, cy + 20], start=315, end=225, fill=wc, width=3)
    return img


class TweeterKeeperApp:
    def __init__(self):
        self.config = load_config()
        self.tray = None
        self.ui_scale = get_system_dpi_scale()
        self._hotkey_registered = False
        self._hotkey_lock = threading.Lock()
        self._hotkey_thread_started = False
        self._config_lock = threading.RLock()
        self._stop_event = threading.Event()
        self._system_volume = None
        self._system_volume_error = None
        self._effective_volume = int(self.config["volume"])
        self._effective_muted = bool(self.config["muted"])
        self._auto_link_muted = False
        self._last_tray_active = None

        self.player = AudioEngine()
        self.player.set_frequency(self.config.get("frequency", DEFAULT_FREQUENCY))
        self._apply_audio_state(rebuild_tray=False)

    def scale_px(self, value):
        return max(1, int(round(float(value) * self.ui_scale)))

    def scale_size(self, size):
        return self.scale_px(size[0]), self.scale_px(size[1])

    def tk_scaling(self):
        return (96.0 / 72.0) * self.ui_scale

    def ui_font(self, size, weight=None):
        scaled = max(8, int(round(float(size))))
        if weight:
            return ("Segoe UI", scaled, weight)
        return ("Segoe UI", scaled)

    def _freq_label(self):
        freq = int(self.config.get("frequency", DEFAULT_FREQUENCY))
        return f"{freq // 1000}kHz 正弦波"

    def _compute_linked_volume(self, system_volume, rules, mute_above):
        if system_volume is None:
            return False, int(self.config.get("volume", 0))
        if system_volume > mute_above:
            return True, 0
        ordered = _normalize_rules(rules)
        for row in ordered:
            if system_volume <= row["max_pc"]:
                return False, row["sine_volume"]
        return False, ordered[-1]["sine_volume"] if ordered else int(self.config.get("volume", 0))

    def _apply_audio_state(self, rebuild_tray=True):
        with self._config_lock:
            manual_volume = int(self.config.get("volume", 0))
            manual_muted = bool(self.config.get("muted", False))
            smart_enabled = bool(self.config.get("smart_link_enabled", False)) and SYSTEM_VOLUME_API_AVAILABLE
            rules = self.config.get("smart_link_rules", DEFAULT_LINK_RULES)
            mute_above = int(self.config.get("smart_link_mute_above", DEFAULT_LINK_MUTE_ABOVE))
            system_volume = self._system_volume
            prev_effective_muted = self._effective_muted

            if smart_enabled:
                auto_muted, effective_volume = self._compute_linked_volume(system_volume, rules, mute_above)
            else:
                auto_muted, effective_volume = False, manual_volume

            effective_muted = manual_muted or auto_muted
            self._auto_link_muted = auto_muted
            self._effective_volume = int(effective_volume)
            self._effective_muted = bool(effective_muted)

        self.player.set_volume(effective_volume)
        self.player.set_muted(effective_muted)

        if rebuild_tray or prev_effective_muted != effective_muted:
            self._rebuild_tray()

    def get_runtime_snapshot(self):
        with self._config_lock:
            return {
                "manual_volume": int(self.config.get("volume", 0)),
                "manual_muted": bool(self.config.get("muted", False)),
                "frequency": int(self.config.get("frequency", DEFAULT_FREQUENCY)),
                "smart_link_enabled": bool(self.config.get("smart_link_enabled", False)) and SYSTEM_VOLUME_API_AVAILABLE,
                "smart_link_rules": [dict(x) for x in self.config.get("smart_link_rules", DEFAULT_LINK_RULES)],
                "smart_link_mute_above": int(self.config.get("smart_link_mute_above", DEFAULT_LINK_MUTE_ABOVE)),
                "system_volume": self._system_volume,
                "system_volume_error": self._system_volume_error,
                "effective_volume": self._effective_volume,
                "effective_muted": self._effective_muted,
                "auto_link_muted": self._auto_link_muted,
            }

    def set_manual_volume(self, vol):
        with self._config_lock:
            self.config["volume"] = max(0, min(100, int(vol)))
            if self.config["muted"] and self.config["volume"] > 0:
                self.config["muted"] = False
            save_config(self.config)
        self._apply_audio_state()

    def toggle_manual_mute(self):
        with self._config_lock:
            self.config["muted"] = not self.config.get("muted", False)
            save_config(self.config)
        self._apply_audio_state()

    def toggle_smart_link(self):
        if not SYSTEM_VOLUME_API_AVAILABLE:
            return False, "当前环境缺少 pycaw/comtypes，打包时请先安装依赖。"
        with self._config_lock:
            self.config["smart_link_enabled"] = not self.config.get("smart_link_enabled", False)
            save_config(self.config)
        self._apply_audio_state()
        return True, "OK"

    def update_smart_link_settings(self, mute_above, rules, enable_after_save=False):
        if not SYSTEM_VOLUME_API_AVAILABLE:
            return False, "当前环境缺少 pycaw/comtypes，无法启用系统音量联动。"
        try:
            mute_above = max(0, min(100, int(mute_above)))
        except Exception:
            return False, "静音阈值必须是 0 到 100 的整数。"

        cleaned_rules = _normalize_rules(rules)
        with self._config_lock:
            self.config["smart_link_mute_above"] = mute_above
            self.config["smart_link_rules"] = cleaned_rules
            if enable_after_save:
                self.config["smart_link_enabled"] = True
            save_config(self.config)
        self._apply_audio_state()
        return True, "OK"

    def _volume_monitor_loop(self):
        if not SYSTEM_VOLUME_API_AVAILABLE:
            return

        try:
            CoInitialize()
        except Exception:
            pass

        try:
            reader = SystemVolumeReader()
            while not self._stop_event.is_set():
                extra_sleep = 0.0
                try:
                    current = reader.get_percent()
                    error_text = None
                except Exception as exc:
                    current = None
                    error_text = str(exc) or exc.__class__.__name__
                    reader = SystemVolumeReader()
                    extra_sleep = 1.0

                with self._config_lock:
                    changed = current != self._system_volume or error_text != self._system_volume_error
                    self._system_volume = current
                    self._system_volume_error = error_text
                    smart_enabled = bool(self.config.get("smart_link_enabled", False))

                if changed or smart_enabled:
                    self._apply_audio_state(rebuild_tray=False)
                    if changed:
                        self._rebuild_tray()
                        self._notify_ui_refresh()

                sleep_total = 0.5 + extra_sleep
                end_at = time.time() + sleep_total
                while not self._stop_event.is_set() and time.time() < end_at:
                    time.sleep(0.05)
        finally:
            try:
                CoUninitialize()
            except Exception:
                pass

    # ── 热键 ──────────────────────────────────────────────────────────────────
    def _register_hotkey(self):
        if ctypes.windll.user32.RegisterHotKey(None, 1, REVIVE_HOTKEY_MOD, REVIVE_HOTKEY_VK):
            self._hotkey_registered = True

    def _unregister_hotkey(self):
        if self._hotkey_registered:
            ctypes.windll.user32.UnregisterHotKey(None, 1)
            self._hotkey_registered = False

    def _hotkey_listener(self):
        self._register_hotkey()
        msg = ctypes.wintypes.MSG()
        while True:
            ret = ctypes.windll.user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if ret == 0 or ret == -1:
                break
            if msg.message == 0x0312 and msg.wParam == 1:
                self._exit_silent_mode()
        with self._hotkey_lock:
            self._hotkey_thread_started = False

    def _start_hotkey_listener(self):
        with self._hotkey_lock:
            if self._hotkey_thread_started:
                return
            self._hotkey_thread_started = True
        threading.Thread(target=self._hotkey_listener, daemon=True).start()

    # ── 静默模式 ──────────────────────────────────────────────────────────────
    def _enter_silent_mode(self):
        with self._config_lock:
            self.config["silent_mode"] = True
            save_config(self.config)
        if self.tray:
            self.tray.visible = False
        self._start_hotkey_listener()

    def _exit_silent_mode(self):
        with self._config_lock:
            self.config["silent_mode"] = False
            save_config(self.config)
        self._unregister_hotkey()
        if self.tray:
            self.tray.visible = True

    # ── 频率切换 ──────────────────────────────────────────────────────────────
    def set_frequency_direct(self, hz):
        with self._config_lock:
            self.config["frequency"] = hz
            save_config(self.config)
        self.player.set_frequency(hz)
        self._apply_audio_state()

    def toggle_autostart_direct(self):
        new_val = not self.config["autostart"]
        if set_autostart(new_val):
            with self._config_lock:
                self.config["autostart"] = new_val
                save_config(self.config)
            self._rebuild_tray()
            return True
        return False

    def enter_silent_mode_direct(self):
        self._enter_silent_mode()

    def quit_from_ui(self):
        self._quit()

    def _notify_ui_refresh(self):
        VolumePopup.request_refresh()

    def _rebuild_tray(self):
        active = not self._effective_muted
        if self.tray and self._last_tray_active != active:
            self._last_tray_active = active
            self.tray.update_icon(active=active)

    def on_tray_left_click(self):
        VolumePopup.show(self)

    def on_tray_right_click(self, x, y):
        VolumePopup.show_tray_menu(self, x, y)

    def _quit(self):
        self._stop_event.set()
        VolumePopup.shutdown()
        self.player.stop()
        self._unregister_hotkey()
        with self._config_lock:
            save_config(self.config)
        if self.tray:
            self.tray.stop()

    def run(self):
        if not WIN32_TRAY_AVAILABLE:
            raise RuntimeError("当前环境缺少 pywin32，无法启动自定义托盘菜单。")

        with self._config_lock:
            self.config["autostart"] = get_autostart()

        self.player.start()
        threading.Thread(target=self._volume_monitor_loop, daemon=True).start()

        self.tray = Win32TrayIcon(self, make_icon(active=not self._effective_muted), APP_NAME, active=not self._effective_muted)

        if self.config.get("silent_mode", False):
            def on_setup(tray):
                tray.visible = False
                self._start_hotkey_listener()
            self.tray.run(setup=on_setup)
        else:
            self.tray.run()


# ── 入口 ──────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    enable_high_dpi()
    mutex = ctypes.windll.kernel32.CreateMutexW(None, False, f"Global\\{APP_NAME}_Mutex")
    if ctypes.windll.kernel32.GetLastError() == 183:
        sys.exit(0)
    app = TweeterKeeperApp()
    app.run()
