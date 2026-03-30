# -*- coding: utf-8 -*-
"""
TweeterKeeper - D3V高音单元保活程序
使用 sounddevice (WASAPI) 输出，EarTrumpet/音量合成器可见
双缓冲回调模式，无缝循环，零啵声
支持 20kHz 正弦波 / 20kHz+ 白噪音 两种模式
"""

import os, sys, json, threading, winreg, ctypes, ctypes.wintypes
import math, random, struct
from pathlib import Path

import numpy as np
import sounddevice as sd
import pystray
from pystray import MenuItem as item
from PIL import Image, ImageDraw
import tkinter as tk

# ── 常量 ──────────────────────────────────────────────────────────────────────
APP_NAME    = "TweeterKeeper"
REG_KEY     = r"Software\Microsoft\Windows\CurrentVersion\Run"
CONFIG_DIR  = Path(os.environ.get("APPDATA", ".")) / APP_NAME
CONFIG_FILE = CONFIG_DIR / "config.json"

REVIVE_HOTKEY_MOD = 0x0007
REVIVE_HOTKEY_VK  = 0x54    # Ctrl+Alt+Shift+T

SAMPLE_RATE    = 48000
CHANNELS       = 2
BLOCKSIZE      = 4800        # 100ms per callback，低CPU，足够响应
SIGNAL_SINE    = "sine"
SIGNAL_NOISE   = "noise"

DEFAULT_CONFIG = {
    "volume":      10,
    "autostart":   False,
    "silent_mode": False,
    "muted":       False,
    "signal":      SIGNAL_SINE,
}

# ── 配置 ──────────────────────────────────────────────────────────────────────
def load_config():
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        if CONFIG_FILE.exists():
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            for k, v in DEFAULT_CONFIG.items():
                cfg.setdefault(k, v)
            return cfg
    except Exception:
        pass
    return DEFAULT_CONFIG.copy()

def save_config(cfg):
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2, ensure_ascii=False)
    except Exception:
        pass

# ── 自启动 ────────────────────────────────────────────────────────────────────
def set_autostart(enable):
    exe = (sys.executable if getattr(sys, "frozen", False)
           else f'"{sys.executable}" "{Path(__file__).resolve()}"')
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
#
# sounddevice 使用 WASAPI（Windows）底层，应用会话在 EarTrumpet / 音量合成器
# 中正常可见，且音量完全由 PCM 幅值控制，与系统其他音频完全隔离。
#
# 回调函数在独立的实时线程中被调用，每次填充 BLOCKSIZE 帧：
#   - 正弦波：跨回调保持连续相位，数学上无缝
#   - 白噪音：跨回调保持高通滤波器状态，无缝
#   - 静音：填零，不产生任何信号
# ══════════════════════════════════════════════════════════════════════════════
class AudioEngine:
    def __init__(self):
        self._lock    = threading.Lock()
        self._volume  = 0.10     # 线性幅值 0.0-1.0
        self._muted   = False
        self._signal  = SIGNAL_SINE
        self._stream  = None

        # 正弦波连续相位
        self._phase   = 0.0
        self._phase_inc = 2.0 * math.pi * 20000.0 / SAMPLE_RATE

        # 高通滤波器状态（白噪音用）
        _fc           = 15000.0
        self._hp_alpha = math.exp(-2.0 * math.pi * _fc / SAMPLE_RATE)
        self._hp_k     = (1.0 + self._hp_alpha) / 2.0
        self._hp_prev_in  = 0.0
        self._hp_prev_out = 0.0

    # ── 回调（实时线程，不能有锁竞争，只读原子值）────────────────────────────
    def _callback(self, outdata: np.ndarray, frames: int,
                  time_info, status):
        # 快速读取状态（GIL保护，足够安全）
        muted  = self._muted
        vol    = self._volume
        sig    = self._signal

        if muted or vol == 0.0:
            outdata[:] = 0
            return

        amp = vol * 0.7071   # -3dB

        if sig == SIGNAL_SINE:
            # 向量化正弦，比逐帧快20倍
            phases = self._phase + self._phase_inc * np.arange(frames)
            mono   = (amp * np.sin(phases)).astype(np.float32)
            # 推进相位，归一化防止精度漂移
            self._phase = math.fmod(
                self._phase + self._phase_inc * frames,
                2.0 * math.pi)
        else:
            # 高通白噪音：必须逐帧（滤波器有状态），用numpy加速随机生成
            raw    = np.random.uniform(-1.0, 1.0, frames).astype(np.float64)
            mono   = np.empty(frames, dtype=np.float64)
            k      = self._hp_k
            alpha  = self._hp_alpha
            prev_in  = self._hp_prev_in
            prev_out = self._hp_prev_out
            for i in range(frames):
                out_val       = k * (raw[i] - prev_in) + alpha * prev_out
                prev_in       = raw[i]
                prev_out      = out_val
                mono[i]       = out_val
            self._hp_prev_in  = prev_in
            self._hp_prev_out = prev_out
            mono = (amp * np.clip(mono, -1.0, 1.0)).astype(np.float32)

        # 立体声
        outdata[:, 0] = mono
        outdata[:, 1] = mono

    # ── 控制接口 ──────────────────────────────────────────────────────────────
    def start(self):
        self._stream = sd.OutputStream(
            samplerate = SAMPLE_RATE,
            channels   = CHANNELS,
            dtype      = "float32",
            blocksize  = BLOCKSIZE,
            callback   = self._callback,
        )
        self._stream.start()

    def stop(self):
        if self._stream:
            self._stream.stop()
            self._stream.close()
            self._stream = None

    def set_volume(self, vol_pct: int):
        """vol_pct: 0-100"""
        self._volume = max(0, min(100, int(vol_pct))) / 100.0

    def set_muted(self, muted: bool):
        self._muted = muted

    def set_signal(self, sig: str):
        # 切换时重置滤波器，避免切换瞬间的噼啪
        self._signal       = sig
        self._phase        = 0.0
        self._hp_prev_in   = 0.0
        self._hp_prev_out  = 0.0


# ══════════════════════════════════════════════════════════════════════════════
# UI 层
# ══════════════════════════════════════════════════════════════════════════════
class VolumePopup:
    _instance = None
    _lock = threading.Lock()

    @classmethod
    def show(cls, app):
        with cls._lock:
            if cls._instance and cls._instance.alive:
                cls._instance.close()
                return
            p = cls(app)
            cls._instance = p
            p.open()

    def __init__(self, app):
        self.app   = app
        self.alive = False
        self.root  = None

    def open(self):
        self.alive = True
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        root = tk.Tk()
        self.root = root
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        root.attributes("-alpha", 0.96)
        root.configure(bg="#1e1e2e")

        W, H = 260, 110
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        root.geometry(f"{W}x{H}+{sw-W-12}+{sh-H-52}")

        header = tk.Frame(root, bg="#1e1e2e")
        header.pack(fill="x", padx=14, pady=(10, 0))
        tk.Label(header, text="TweeterKeeper",
                 font=("Segoe UI", 9, "bold"),
                 fg="#7c7caa", bg="#1e1e2e").pack(side="left")

        self._mute_var = tk.StringVar()
        self._refresh_mute_label()
        tk.Button(header, textvariable=self._mute_var,
                  font=("Segoe UI", 8), fg="#cdd6f4", bg="#313244",
                  activeforeground="#cdd6f4", activebackground="#45475a",
                  relief="flat", bd=0, padx=6, pady=2, cursor="hand2",
                  command=self._toggle_mute).pack(side="right")

        self._vol_var = tk.StringVar(value=f"{self.app.config['volume']}%")
        tk.Label(root, textvariable=self._vol_var,
                 font=("Segoe UI", 22, "bold"),
                 fg="#cdd6f4", bg="#1e1e2e").pack()

        row = tk.Frame(root, bg="#1e1e2e")
        row.pack(fill="x", padx=14, pady=(0, 8))
        tk.Label(row, text="0", font=("Segoe UI", 8),
                 fg="#585b70", bg="#1e1e2e").pack(side="left")
        self._slider = tk.Scale(row, from_=0, to=100, orient="horizontal",
                                showvalue=False, bg="#1e1e2e", fg="#cdd6f4",
                                troughcolor="#313244", activebackground="#89b4fa",
                                highlightthickness=0, bd=0, sliderlength=18,
                                command=self._on_slide)
        self._slider.set(self.app.config["volume"])
        self._slider.pack(side="left", fill="x", expand=True, padx=6)
        tk.Label(row, text="100", font=("Segoe UI", 8),
                 fg="#585b70", bg="#1e1e2e").pack(side="right")

        root.bind("<FocusOut>", lambda e: root.after(150, self._check_focus))
        root.focus_force()
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.mainloop()
        self.alive = False

    def _on_slide(self, val):
        vol = int(float(val))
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
        self._mute_var.set("  取消静音  " if self.app.config["muted"] else "  静音  ")

    def _check_focus(self):
        if self.root:
            try:
                if self.root.focus_get() is None:
                    self.close()
            except Exception:
                self.close()

    def close(self):
        self.alive = False
        if self.root:
            try:
                self.root.quit(); self.root.destroy()
            except Exception:
                pass
            self.root = None


def make_icon(active=True):
    size = 64
    img  = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    bg   = (41, 182, 246, 220) if active else (120, 120, 120, 180)
    draw.ellipse([2, 2, size-2, size-2], fill=bg)
    wc = (255, 255, 255, 230)
    cx = cy = size // 2
    draw.ellipse([cx-4, cy-4, cx+4, cy+4], fill=wc)
    draw.arc([cx-12, cy-12, cx+12, cy+12], start=315, end=225, fill=wc, width=3)
    draw.arc([cx-20, cy-20, cx+20, cy+20], start=315, end=225, fill=wc, width=3)
    return img


class TweeterKeeperApp:
    def __init__(self):
        self.config = load_config()
        self.tray   = None
        self._hotkey_registered = False

        self.player = AudioEngine()
        self.player.set_volume(self.config["volume"])
        self.player.set_muted(self.config["muted"])
        self.player.set_signal(self.config.get("signal", SIGNAL_SINE))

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

    def _start_hotkey_listener(self):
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

    # ── 信号切换 ──────────────────────────────────────────────────────────────
    def _set_signal(self, sig):
        def handler(icon, mi):
            self.config["signal"] = sig
            self.player.set_signal(sig)
            save_config(self.config)
            self._rebuild_menu()
        return handler

    # ── 自启动 ────────────────────────────────────────────────────────────────
    def _toggle_autostart(self, icon, mi):
        new_val = not self.config["autostart"]
        if set_autostart(new_val):
            self.config["autostart"] = new_val
            save_config(self.config)
        self._rebuild_menu()

    # ── 菜单 ──────────────────────────────────────────────────────────────────
    def _build_menu(self):
        vol       = self.config["volume"]
        muted     = self.config["muted"]
        autostart = self.config["autostart"]
        sig       = self.config.get("signal", SIGNAL_SINE)
        status    = f"{'已静音' if muted else f'音量: {vol}%'}  ·  20kHz 保活中"
        s_sine    = "✓ " if sig == SIGNAL_SINE  else "   "
        s_noise   = "✓ " if sig == SIGNAL_NOISE else "   "

        return pystray.Menu(
            item(status, None, enabled=False),
            pystray.Menu.SEPARATOR,
            item("静音" if not muted else "取消静音", self._toggle_mute_menu),
            item("音量调节  (左键点击图标)", self._open_volume_popup),
            pystray.Menu.SEPARATOR,
            item("信号模式", pystray.Menu(
                item(f"{s_sine}20kHz 正弦波",   self._set_signal(SIGNAL_SINE)),
                item(f"{s_noise}20kHz+ 白噪音", self._set_signal(SIGNAL_NOISE)),
            )),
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

    def _open_volume_popup(self, icon=None, mi=None):
        VolumePopup.show(self)

    # ── 退出 ──────────────────────────────────────────────────────────────────
    def _quit(self, icon, mi):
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
            APP_NAME, icon_img, title=APP_NAME,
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
    mutex = ctypes.windll.kernel32.CreateMutexW(
        None, False, f"Global\\{APP_NAME}_Mutex")
    if ctypes.windll.kernel32.GetLastError() == 183:
        sys.exit(0)
    app = TweeterKeeperApp()
    app.run()
