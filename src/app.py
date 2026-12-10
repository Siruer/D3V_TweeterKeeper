# -*- coding: utf-8 -*-
"""核心状态机：联动计算（阶梯 DC / 平滑 PWM）、系统音量监控、热键、静默模式。"""

import ctypes
import ctypes.wintypes
import re
import threading
import time

from audio import (
    SYSTEM_VOLUME_API_AVAILABLE,
    AudioEngine,
    CoInitialize,
    CoUninitialize,
    SystemVolumeReader,
)
from config import load_config, normalize_points, save_config
from constants import (
    DEFAULT_FREQUENCY,
    DEFAULT_LINK_MUTE_ABOVE,
    LINK_MODE_SMOOTH,
    LINK_MODES,
    REVIVE_HOTKEY_MOD,
    REVIVE_HOTKEY_VK,
    SUPPORTED_FREQUENCIES,
    SUPPORTED_LANGUAGES,
    VERSION,
)
from winutil import debug_log, get_autostart, get_autostart_command, set_autostart, autostart_command


def compute_linked_volume(system_volume, points, mute_above, mode, fallback_volume):
    """纯函数：返回 (auto_muted, volume)。与前端 computeEffective 保持同一语义。"""
    if system_volume is None:
        return False, float(fallback_volume)
    if system_volume > mute_above:
        return True, 0.0

    pts = normalize_points(points)
    if not pts:
        return False, float(fallback_volume)

    if mode == LINK_MODE_SMOOTH:
        if system_volume <= pts[0]["x"]:
            return False, float(pts[0]["y"])
        if system_volume >= pts[-1]["x"]:
            return False, float(pts[-1]["y"])
        for a, b in zip(pts, pts[1:]):
            if a["x"] <= system_volume <= b["x"]:
                span = b["x"] - a["x"] or 1
                t = (system_volume - a["x"]) / span
                return False, a["y"] + (b["y"] - a["y"]) * t
        return False, float(pts[-1]["y"])

    for p in pts:
        if system_volume <= p["x"]:
            return False, float(p["y"])
    return False, float(pts[-1]["y"])


class TweeterKeeperApp:
    def __init__(self):
        self.config = load_config()
        self.tray = None
        self.ui = None  # webui.WebUI，由 main 注入
        self._hotkey_registered = False
        self._hotkey_lock = threading.Lock()
        self._hotkey_thread_started = False
        self._config_lock = threading.RLock()
        self._stop_event = threading.Event()
        self._quitting = False
        self._save_timer = None
        self._save_lock = threading.Lock()
        self._system_volume = None
        self._system_volume_error = None
        self._effective_volume = float(self.config["volume"])
        self._effective_muted = bool(self.config["muted"])
        self._auto_link_muted = False
        self._last_tray_active = None
        self._system_reader_reset = False
        self._audio_error = None

        self.player = AudioEngine()
        self.player.on_restart = self._on_audio_restart
        self.player.set_frequency(self.config.get("frequency", DEFAULT_FREQUENCY))
        self._apply_audio_state(rebuild_tray=False)

    def _on_audio_restart(self, ok, was_active, stalled, reason="unknown"):
        self._audio_error = None if ok else f"音频流重建失败 ({reason})"
        debug_log(f"audio stream restarted: ok={ok} was_active={was_active} stalled={stalled} reason={reason}")

    def on_system_resume(self):
        """睡眠唤醒：默认设备、COM 端点、音频流都可能失效，全部强制重建。"""
        debug_log("system resume detected")
        with self._config_lock:
            self._system_volume = None
            self._system_volume_error = None
        self._system_reader_reset = True
        try:
            ok = self.player.restart()
            self._audio_error = None if ok else "音频流重建失败 (resume)"
        except Exception as exc:
            self._audio_error = f"音频流重建异常: {exc}"
            debug_log(f"player.restart on resume failed: {exc!r}")
        self._apply_audio_state()

    def is_quitting(self):
        return self._quitting

    # ── 配置存盘（防抖，避免拖动滑条时高频写盘） ──────────────────────────────
    def _schedule_save(self, delay=0.4):
        with self._save_lock:
            if self._save_timer is not None:
                self._save_timer.cancel()
            self._save_timer = threading.Timer(delay, self._flush_save)
            self._save_timer.daemon = True
            self._save_timer.start()

    def _flush_save(self):
        with self._config_lock:
            save_config(self.config)

    def _cancel_pending_save(self):
        with self._save_lock:
            if self._save_timer is not None:
                self._save_timer.cancel()
                self._save_timer = None

    # ── 联动计算 ──────────────────────────────────────────────────────────────
    def _compute_linked_volume(self, system_volume, points, mute_above, mode):
        """返回 (auto_muted, volume)；纯函数实现见 compute_linked_volume。"""
        return compute_linked_volume(
            system_volume, points, mute_above, mode, self.config.get("volume", 0)
        )

    def _apply_audio_state(self, rebuild_tray=True):
        with self._config_lock:
            manual_volume = float(self.config.get("volume", 0))
            manual_muted = bool(self.config.get("muted", False))
            smart_enabled = bool(self.config.get("smart_link_enabled", False)) and SYSTEM_VOLUME_API_AVAILABLE
            points = self.config.get("link_points", [])
            mute_above = int(self.config.get("link_mute_above", DEFAULT_LINK_MUTE_ABOVE))
            mode = self.config.get("link_mode")
            system_volume = self._system_volume
            prev_effective_muted = self._effective_muted

            if smart_enabled:
                auto_muted, effective_volume = self._compute_linked_volume(
                    system_volume, points, mute_above, mode
                )
            else:
                auto_muted, effective_volume = False, manual_volume

            effective_muted = manual_muted or auto_muted
            self._auto_link_muted = auto_muted
            self._effective_volume = float(effective_volume)
            self._effective_muted = bool(effective_muted)

        self.player.set_volume(effective_volume)
        self.player.set_muted(effective_muted)

        if rebuild_tray or prev_effective_muted != effective_muted:
            self._rebuild_tray()

    # ── 快照（供前端） ────────────────────────────────────────────────────────
    def get_runtime_snapshot(self):
        with self._config_lock:
            return {
                "manual_volume": int(self.config.get("volume", 0)),
                "manual_muted": bool(self.config.get("muted", False)),
                "frequency": int(self.config.get("frequency", DEFAULT_FREQUENCY)),
                "frequencies": list(SUPPORTED_FREQUENCIES),
                "link_enabled": bool(self.config.get("smart_link_enabled", False)) and SYSTEM_VOLUME_API_AVAILABLE,
                "link_available": SYSTEM_VOLUME_API_AVAILABLE,
                "link_mode": self.config.get("link_mode"),
                "link_points": [dict(p) for p in self.config.get("link_points", [])],
                "link_mute_above": int(self.config.get("link_mute_above", DEFAULT_LINK_MUTE_ABOVE)),
                "language": self.config.get("language", "zh"),
                "autostart": bool(self.config.get("autostart", False)),
                "system_volume": self._system_volume,
                "system_volume_error": self._system_volume_error,
                "effective_volume": round(self._effective_volume, 2),
                "effective_muted": self._effective_muted,
                "auto_muted": self._auto_link_muted,
                "skin": self.config.get("skin", ""),
                "style": self.config.get("style", "classic"),
                "audio_error": self._audio_error,
                "version": VERSION,
            }

    # ── 前端动作 ──────────────────────────────────────────────────────────────
    def set_manual_volume(self, vol):
        with self._config_lock:
            self.config["volume"] = max(0, min(100, int(vol)))
            if self.config["muted"] and self.config["volume"] > 0:
                self.config["muted"] = False
        # 音量立即应用到音频引擎；磁盘写入防抖合并，避免拖动时高频写盘
        self._apply_audio_state()
        self._schedule_save()

    def toggle_manual_mute(self):
        with self._config_lock:
            self.config["muted"] = not self.config.get("muted", False)
            save_config(self.config)
        self._apply_audio_state()

    def set_frequency(self, hz):
        hz = int(hz)
        if hz not in SUPPORTED_FREQUENCIES:
            return
        with self._config_lock:
            self.config["frequency"] = hz
            save_config(self.config)
        self.player.set_frequency(hz)
        self._apply_audio_state()

    def set_link_enabled(self, enabled):
        if not SYSTEM_VOLUME_API_AVAILABLE:
            return False
        with self._config_lock:
            self.config["smart_link_enabled"] = bool(enabled)
            save_config(self.config)
        self._apply_audio_state()
        return True

    def set_link_mode(self, mode):
        if mode not in LINK_MODES:
            return
        with self._config_lock:
            self.config["link_mode"] = mode
            save_config(self.config)
        self._apply_audio_state()

    def update_link_curve(self, points, mute_above):
        with self._config_lock:
            self.config["link_points"] = normalize_points(points)
            self.config["link_mute_above"] = max(0, min(100, int(mute_above)))
            save_config(self.config)
        self._apply_audio_state()

    def toggle_autostart(self):
        new_val = not self.config["autostart"]
        if set_autostart(new_val):
            with self._config_lock:
                self.config["autostart"] = new_val
                save_config(self.config)
            return True
        return False

    def set_language(self, lang):
        if lang not in SUPPORTED_LANGUAGES:
            return
        with self._config_lock:
            self.config["language"] = lang
            save_config(self.config)

    def set_skin(self, slug):
        value = str(slug or "")
        if not re.fullmatch(r"[a-z0-9-]*", value):
            return
        with self._config_lock:
            self.config["skin"] = value
            save_config(self.config)

    def set_style(self, style):
        if style not in ("classic", "refined", "soft"):
            return
        with self._config_lock:
            self.config["style"] = style
            save_config(self.config)

    # ── 系统音量监控线程 ──────────────────────────────────────────────────────
    def _volume_monitor_loop(self):
        if not SYSTEM_VOLUME_API_AVAILABLE:
            return

        try:
            CoInitialize()
        except Exception:
            pass

        try:
            reader = SystemVolumeReader()
            ticks = 0
            while not self._stop_event.is_set():
                extra_sleep = 0.0
                if self._system_reader_reset:
                    self._system_reader_reset = False
                    reader = SystemVolumeReader()
                ticks += 1
                if ticks % 20 == 0:
                    # 静默模式下热键是唯一唤回途径，线程退出后必须自动补回
                    with self._hotkey_lock:
                        started = self._hotkey_thread_started
                    if self.config.get("silent_mode") and not started:
                        self._start_hotkey_listener()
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
                    try:
                        self._apply_audio_state(rebuild_tray=False)
                    except Exception as exc:
                        debug_log(f"_apply_audio_state failed in monitor: {exc!r}")
                    if changed:
                        self._rebuild_tray()
                        self._notify_ui_refresh()

                try:
                    panel_open = bool(self.ui and self.ui.is_visible())
                except Exception:
                    panel_open = False
                # 面板关闭且没开联动时，没必要每 0.5 秒读一次系统音量
                interval = 0.5 if (smart_enabled or panel_open) else 2.0
                self._stop_event.wait(interval + extra_sleep)
        finally:
            try:
                CoUninitialize()
            except Exception:
                pass

    # ── 热键 ──────────────────────────────────────────────────────────────────
    def _register_hotkey(self):
        if ctypes.windll.user32.RegisterHotKey(None, 1, REVIVE_HOTKEY_MOD, REVIVE_HOTKEY_VK):
            self._hotkey_registered = True
        else:
            debug_log("RegisterHotKey failed (revive hotkey may be occupied)")

    def _unregister_hotkey(self):
        if self._hotkey_registered:
            ctypes.windll.user32.UnregisterHotKey(None, 1)
            self._hotkey_registered = False

    def _hotkey_listener(self):
        self._register_hotkey()
        msg = ctypes.wintypes.MSG()
        try:
            while True:
                ret = ctypes.windll.user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret == 0 or ret == -1:
                    break
                if msg.message == 0x0312 and msg.wParam == 1:
                    self._exit_silent_mode()
                    break  # 唤回后结束本监听线程，下次进入静默会重新注册热键
        finally:
            # 在注册热键的同一线程注销（线程亲和性要求），并复位启动标志
            self._unregister_hotkey()
            with self._hotkey_lock:
                self._hotkey_thread_started = False

    def _start_hotkey_listener(self):
        with self._hotkey_lock:
            if self._hotkey_thread_started:
                return
            self._hotkey_thread_started = True
        threading.Thread(target=self._hotkey_listener, daemon=True).start()

    # ── 静默模式 ──────────────────────────────────────────────────────────────
    def enter_silent_mode(self):
        with self._config_lock:
            self.config["silent_mode"] = True
            save_config(self.config)
        self._start_hotkey_listener()
        # 先确认热键真的注册成功，否则托盘一藏就永久不可达
        deadline = time.time() + 0.6
        while time.time() < deadline and not self._hotkey_registered:
            time.sleep(0.02)
        if not self._hotkey_registered:
            debug_log("enter_silent_mode aborted: revive hotkey unavailable")
            with self._config_lock:
                self.config["silent_mode"] = False
                save_config(self.config)
            return False
        if self.tray:
            self.tray.visible = False
        return True

    def _exit_silent_mode(self):
        with self._config_lock:
            self.config["silent_mode"] = False
            save_config(self.config)
        self._unregister_hotkey()
        if self.tray:
            self.tray.visible = True

    # ── 托盘与 UI 协作 ────────────────────────────────────────────────────────
    def _notify_ui_refresh(self):
        if self.ui:
            self.ui.push_state(self.get_runtime_snapshot())

    def _rebuild_tray(self):
        active = not self._effective_muted
        if self.tray and self._last_tray_active != active:
            self._last_tray_active = active
            self.tray.update_icon(active=active)

    def on_tray_left_click(self):
        # 托盘消息泵线程绝不能被 webview 调用阻塞，全部异步派发
        threading.Thread(target=self._ui_toggle_safe, daemon=True).start()

    def on_tray_open_panel(self):
        threading.Thread(target=self._ui_show_safe, daemon=True).start()

    def on_tray_quit(self):
        threading.Thread(target=self.quit, daemon=True).start()

    def tray_menu_labels(self):
        if self.config.get("language") == "en":
            return {"open": "Open panel", "quit": "Quit"}
        return {"open": "打开面板", "quit": "退出"}

    def _ui_toggle_safe(self):
        try:
            if self.ui:
                self.ui.toggle()
        except Exception as exc:
            debug_log(f"ui.toggle failed: {exc!r}")

    def _ui_show_safe(self):
        try:
            if self.ui:
                self.ui.show()
        except Exception as exc:
            debug_log(f"ui.show failed: {exc!r}")

    # ── 生命周期 ──────────────────────────────────────────────────────────────
    def start_background(self):
        """在 webview 主循环启动后调用：音频、监控线程、托盘线程。"""
        try:
            with self._config_lock:
                self.config["autostart"] = get_autostart()
            # exe 挪过位置后自启指向会失效，启动时自检并修正
            if self.config.get("autostart"):
                stored = get_autostart_command() or ""
                if stored and stored != autostart_command():
                    set_autostart(True)
                    debug_log("autostart path repaired")

            self.player.start()
            threading.Thread(target=self._volume_monitor_loop, daemon=True).start()
            threading.Thread(target=self._run_tray, daemon=True).start()
            debug_log("background started")

            # 启动时展示一次面板：既是入口反馈，也确保 WebView2 完成初始化。
            # 页面未加载完先不显示，避免首次出现白色闪角。
            if not self.config.get("silent_mode", False):
                if self.ui:
                    self.ui.request_show()
        except Exception as exc:
            debug_log(f"start_background failed: {exc!r}")

    def _run_tray(self):
        from tray import Win32TrayIcon

        self.tray = Win32TrayIcon(self, active=not self._effective_muted)
        if self.config.get("silent_mode", False):
            def on_setup(tray):
                tray.visible = False
                self._start_hotkey_listener()
            self.tray.run(setup=on_setup)
        else:
            self.tray.run()

    def quit(self):
        with self._save_lock:
            if self._quitting:
                return
            self._quitting = True
        debug_log("quit requested")
        self._cancel_pending_save()
        self._stop_event.set()
        try:
            self.player.stop()
        except Exception as exc:
            debug_log(f"player.stop failed: {exc!r}")
        self._unregister_hotkey()
        with self._config_lock:
            save_config(self.config)
        if self.tray:
            self.tray.stop()
        if self.ui:
            self.ui.destroy()
