# -*- coding: utf-8 -*-
"""
TweeterKeeper - D3V高音单元保活程序
使用 sounddevice (WASAPI) 输出，EarTrumpet/音量合成器可见
双缓冲回调模式，无缝循环，零啵声
支持 16kHz / 17kHz / 18kHz / 19kHz / 20kHz / 21kHz / 22kHz / 23kHz 正弦波
"""

import os
import sys
import json
import math
import queue
import threading
import winreg
import ctypes
import ctypes.wintypes
from pathlib import Path

import numpy as np
import sounddevice as sd
import pystray
from pystray import MenuItem as item
from PIL import Image, ImageDraw
import tkinter as tk

# ── 常量 ──────────────────────────────────────────────────────────────────────
APP_NAME = "TweeterKeeper"
REG_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
CONFIG_DIR = Path(os.environ.get("APPDATA", ".")) / APP_NAME
CONFIG_FILE = CONFIG_DIR / "config.json"

REVIVE_HOTKEY_MOD = 0x0007
REVIVE_HOTKEY_VK = 0x54  # Ctrl+Alt+Shift+T

SAMPLE_RATE = 48000
CHANNELS = 2
BLOCKSIZE = 4800  # 100ms per callback，低CPU，足够响应
SUPPORTED_FREQUENCIES = [16000, 17000, 18000, 19000, 20000, 21000, 22000, 23000,24000,25000]
DEFAULT_FREQUENCY = 20000

DEFAULT_CONFIG = {
    "volume": 10,
    "autostart": False,
    "silent_mode": False,
    "muted": False,
    "frequency": DEFAULT_FREQUENCY,
}


# ── 配置 ──────────────────────────────────────────────────────────────────────
def _normalize_config(cfg):
    normalized = DEFAULT_CONFIG.copy()
    normalized.update(cfg or {})

    # 兼容旧版本的 signal 配置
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
    return normalized


def load_config():
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        if CONFIG_FILE.exists():
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                return _normalize_config(json.load(f))
    except Exception:
        pass
    return DEFAULT_CONFIG.copy()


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
# 音频引擎：sounddevice 回调模式
# ══════════════════════════════════════════════════════════════════════════════
class AudioEngine:
    def __init__(self):
        self._volume = 0.10  # 线性幅值 0.0-1.0
        self._muted = False
        self._stream = None
        self._phase = 0.0
        self._frequency = float(DEFAULT_FREQUENCY)
        self._phase_inc = 2.0 * math.pi * self._frequency / SAMPLE_RATE

    def _callback(self, outdata: np.ndarray, frames: int, time_info, status):
        if self._muted or self._volume == 0.0:
            outdata[:] = 0
            return

        amp = self._volume * 0.7071  # -3dB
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


# ══════════════════════════════════════════════════════════════════════════════
# UI 层
# ══════════════════════════════════════════════════════════════════════════════
class VolumePopup:
    _instance = None
    _lock = threading.Lock()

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
        self._queue = queue.Queue()
        self._ready = threading.Event()
        self._thread = None
        self._mute_var = None
        self._vol_var = None
        self._mode_var = None
        self._slider = None

    def open(self):
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        self._ready.wait(timeout=2.0)

    def show_window(self):
        self._queue.put(("show", None))

    def close_forever(self):
        self._queue.put(("shutdown", None))

    def _run(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.window = tk.Toplevel(self.root)
        self.window.withdraw()
        self.window.overrideredirect(True)
        self.window.attributes("-topmost", True)
        self.window.attributes("-alpha", 0.96)
        self.window.configure(bg="#1e1e2e")
        self.window.protocol("WM_DELETE_WINDOW", self._hide_window)

        width, height = 300, 142
        sw, sh = self.window.winfo_screenwidth(), self.window.winfo_screenheight()
        self.window.geometry(f"{width}x{height}+{sw-width-12}+{sh-height-52}")

        header = tk.Frame(self.window, bg="#1e1e2e")
        header.pack(fill="x", padx=14, pady=(10, 0))
        tk.Label(
            header,
            text="TweeterKeeper",
            font=("Segoe UI", 9, "bold"),
            fg="#7c7caa",
            bg="#1e1e2e",
        ).pack(side="left")

        self._mute_var = tk.StringVar()
        self._vol_var = tk.StringVar()
        self._mode_var = tk.StringVar()

        tk.Button(
            header,
            textvariable=self._mute_var,
            font=("Segoe UI", 8),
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
            font=("Segoe UI", 9),
            fg="#a6adc8",
            bg="#1e1e2e",
        ).pack(pady=(6, 0))

        tk.Label(
            self.window,
            textvariable=self._vol_var,
            font=("Segoe UI", 22, "bold"),
            fg="#cdd6f4",
            bg="#1e1e2e",
        ).pack()

        row = tk.Frame(self.window, bg="#1e1e2e")
        row.pack(fill="x", padx=14, pady=(0, 8))
        tk.Label(
            row,
            text="0",
            font=("Segoe UI", 8),
            fg="#585b70",
            bg="#1e1e2e",
        ).pack(side="left")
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
            sliderlength=18,
            command=self._on_slide,
        )
        self._slider.pack(side="left", fill="x", expand=True, padx=6)
        tk.Label(
            row,
            text="100",
            font=("Segoe UI", 8),
            fg="#585b70",
            bg="#1e1e2e",
        ).pack(side="right")

        self.window.bind("<FocusOut>", lambda e: self.window.after(150, self._check_focus))

        self.running = True
        self._ready.set()
        self._sync_from_config()
        self.root.after(50, self._pump_queue)
        self.root.mainloop()
        self.running = False
        self.visible = False
        self.window = None
        self.root = None

    def _pump_queue(self):
        if not self.root:
            return
        try:
            while True:
                cmd, _payload = self._queue.get_nowait()
                if cmd == "show":
                    self._show_window()
                elif cmd == "shutdown":
                    self._shutdown_ui()
                    return
        except queue.Empty:
            pass
        self.root.after(50, self._pump_queue)

    def _sync_from_config(self):
        vol = int(self.app.config.get("volume", 0))
        freq = int(self.app.config.get("frequency", DEFAULT_FREQUENCY))
        if self._slider is not None:
            self._slider.set(vol)
        if self._vol_var is not None:
            self._vol_var.set(f"{vol}%")
        if self._mode_var is not None:
            self._mode_var.set(f"当前输出：{freq // 1000}kHz 正弦波")
        self._refresh_mute_label()

    def _show_window(self):
        if not self.window:
            return
        self._sync_from_config()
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

    def _shutdown_ui(self):
        self.visible = False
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
        vol = int(float(val))
        if self._vol_var is not None:
            self._vol_var.set(f"{vol}%")
        self.app.config["volume"] = vol
        self.app.player.set_volume(vol)
        if self.app.config["muted"] and vol > 0:
            self.app.config["muted"] = False
            self.app.player.set_muted(False)
            self._refresh_mute_label()
        save_config(self.app.config)
        self.app._rebuild_menu()

    def _toggle_mute(self):
        self.app.config["muted"] = not self.app.config["muted"]
        self.app.player.set_muted(self.app.config["muted"])
        save_config(self.app.config)
        self.app._rebuild_menu()
        self._refresh_mute_label()

    def _refresh_mute_label(self):
        if self._mute_var is not None:
            self._mute_var.set("  取消静音  " if self.app.config["muted"] else "  静音  ")

    def _check_focus(self):
        if self.window and self.visible:
            try:
                if self.window.focus_get() is None:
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
        self._hotkey_registered = False
        self._hotkey_lock = threading.Lock()
        self._hotkey_thread_started = False

        self.player = AudioEngine()
        self.player.set_volume(self.config["volume"])
        self.player.set_muted(self.config["muted"])
        self.player.set_frequency(self.config.get("frequency", DEFAULT_FREQUENCY))

    def _freq_label(self):
        freq = int(self.config.get("frequency", DEFAULT_FREQUENCY))
        return f"{freq // 1000}kHz 正弦波"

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
    def _enter_silent_mode(self, icon=None, mi=None):
        self.config["silent_mode"] = True
        save_config(self.config)
        if self.tray:
            self.tray.visible = False
        self._start_hotkey_listener()

    def _exit_silent_mode(self):
        self.config["silent_mode"] = False
        save_config(self.config)
        self._unregister_hotkey()
        if self.tray:
            self.tray.visible = True

    # ── 频率切换 ──────────────────────────────────────────────────────────────
    def _set_frequency(self, hz):
        def handler(icon, mi):
            self.config["frequency"] = hz
            self.player.set_frequency(hz)
            save_config(self.config)
            self._rebuild_menu()
            VolumePopup.show(self)
        return handler

    # ── 自启动 ────────────────────────────────────────────────────────────────
    def _toggle_autostart(self, icon, mi):
        new_val = not self.config["autostart"]
        if set_autostart(new_val):
            self.config["autostart"] = new_val
            save_config(self.config)
        self._rebuild_menu()

    # ── 菜单 ──────────────────────────────────────────────────────────────────
    def _build_frequency_menu(self, current_freq):
        menu_items = []
        for freq in SUPPORTED_FREQUENCIES:
            prefix = "✓ " if current_freq == freq else "   "
            menu_items.append(item(f"{prefix}{freq // 1000}kHz 正弦波", self._set_frequency(freq)))
        return pystray.Menu(*menu_items)

    def _build_menu(self):
        vol = self.config["volume"]
        muted = self.config["muted"]
        autostart = self.config["autostart"]
        freq = self.config.get("frequency", DEFAULT_FREQUENCY)
        status = f"{'已静音' if muted else f'音量: {vol}%'}  ·  {self._freq_label()} 播放中"

        return pystray.Menu(
            item(status, None, enabled=False),
            pystray.Menu.SEPARATOR,
            item("静音" if not muted else "取消静音", self._toggle_mute_menu),
            item("音量调节  (左键点击图标)", self._open_volume_popup),
            pystray.Menu.SEPARATOR,
            item("输出频率", self._build_frequency_menu(freq)),
            pystray.Menu.SEPARATOR,
            item(f"{'✓ ' if autostart else '   '}开机自启动", self._toggle_autostart),
            pystray.Menu.SEPARATOR,
            item("完全静默运行  (Ctrl+Alt+Shift+T 唤回)", self._enter_silent_mode),
            pystray.Menu.SEPARATOR,
            item("退出", self._quit),
        )

    def _rebuild_menu(self):
        if self.tray:
            self.tray.menu = self._build_menu()
            self.tray.icon = make_icon(active=not self.config["muted"])

    def _toggle_mute_menu(self, icon, mi):
        self.config["muted"] = not self.config["muted"]
        self.player.set_muted(self.config["muted"])
        save_config(self.config)
        self._rebuild_menu()
        VolumePopup.show(self)

    def _open_volume_popup(self, icon=None, mi=None):
        VolumePopup.show(self)

    # ── 退出 ──────────────────────────────────────────────────────────────────
    def _quit(self, icon, mi):
        VolumePopup.shutdown()
        self.player.stop()
        self._unregister_hotkey()
        save_config(self.config)
        if self.tray:
            self.tray.stop()

    # ── 启动 ──────────────────────────────────────────────────────────────────
    def run(self):
        self.config["autostart"] = get_autostart()
        self.player.start()

        icon_img = make_icon(active=not self.config["muted"])
        self.tray = pystray.Icon(
            APP_NAME,
            icon_img,
            title=APP_NAME,
            menu=self._build_menu(),
        )
        self.tray.default_action = lambda icon, mi: VolumePopup.show(self)

        if self.config.get("silent_mode", False):
            def on_setup(icon):
                icon.visible = False
                self._start_hotkey_listener()
            self.tray.run(setup=on_setup)
        else:
            self.tray.run()


# ── 入口 ──────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    mutex = ctypes.windll.kernel32.CreateMutexW(None, False, f"Global\\{APP_NAME}_Mutex")
    if ctypes.windll.kernel32.GetLastError() == 183:
        sys.exit(0)
    app = TweeterKeeperApp()
    app.run()
