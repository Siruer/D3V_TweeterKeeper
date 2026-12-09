# -*- coding: utf-8 -*-
"""Win32 托盘图标：左键/右键回调交由 App 处理。"""

import threading
import time

from PIL import Image, ImageDraw

from constants import APP_NAME, CONFIG_DIR, TRAY_ICON_ACTIVE_FILE, TRAY_ICON_INACTIVE_FILE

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


class Win32TrayIcon:
    WM_TRAY = 0x8001
    WM_UPDATE_ICON = 0x8002
    WM_POWERBROADCAST = 0x0218
    PBT_APMRESUMEAUTOMATIC = 0x0012
    PBT_APMRESUMESUSPEND = 0x0007
    SHOW_MESSAGE_NAME = f"{APP_NAME}_ShowPanel"

    def __init__(self, app, title=APP_NAME, active=True):
        if not WIN32_TRAY_AVAILABLE:
            raise RuntimeError("当前环境缺少 pywin32，无法创建托盘图标。")
        self.app = app
        self.title = title
        self.hwnd = None
        self._class_name = f"{APP_NAME}_TrayWindow"
        self._visible = False
        self._taskbar_restart = None
        self._desired_active = bool(active)
        self._current_active = None
        self._active_hicon = None
        self._inactive_hicon = None
        self._last_click = 0.0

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
            # 双击会产生两次 LBUTTONUP，去抖避免面板开了又立刻关
            now = time.time()
            if now - self._last_click >= 0.35:
                self._last_click = now
                self.app.on_tray_left_click()
        elif lparam in (win32con.WM_RBUTTONUP, win32con.WM_CONTEXTMENU):
            self._show_menu()
        return 0

    def _show_menu(self):
        """原生右键菜单：不依赖 webview，保证任何情况下都能退出。"""
        try:
            labels = self.app.tray_menu_labels()
            menu = win32gui.CreatePopupMenu()
            win32gui.AppendMenu(menu, win32con.MF_STRING, 1, labels["open"])
            win32gui.AppendMenu(menu, win32con.MF_SEPARATOR, 0, "")
            win32gui.AppendMenu(menu, win32con.MF_STRING, 2, labels["quit"])
            pos = win32gui.GetCursorPos()
            win32gui.SetForegroundWindow(self.hwnd)
            cmd = win32gui.TrackPopupMenu(
                menu,
                win32con.TPM_RETURNCMD | win32con.TPM_NONOTIFY | win32con.TPM_RIGHTBUTTON,
                pos[0], pos[1], 0, self.hwnd, None,
            )
            win32gui.PostMessage(self.hwnd, win32con.WM_NULL, 0, 0)
            win32gui.DestroyMenu(menu)
            if cmd == 1:
                self.app.on_tray_open_panel()
            elif cmd == 2:
                self.app.on_tray_quit()
        except Exception:
            pass
        return 0

    def _on_update_icon(self, hwnd, msg, wparam, lparam):
        self._apply_icon_state(bool(wparam))
        return 0

    def _on_power_broadcast(self, hwnd, msg, wparam, lparam):
        if wparam in (self.PBT_APMRESUMEAUTOMATIC, self.PBT_APMRESUMESUSPEND):
            # 重建音频流可能耗时，不能在托盘消息泵线程里同步做
            threading.Thread(target=self._safe_resume, daemon=True).start()
        return True

    def _safe_resume(self):
        try:
            self.app.on_system_resume()
        except Exception:
            pass

    def _on_show_panel(self, hwnd, msg, wparam, lparam):
        try:
            self.app.on_tray_open_panel()
        except Exception:
            pass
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
        self._show_message = win32gui.RegisterWindowMessage(self.SHOW_MESSAGE_NAME)
        message_map = {
            self.WM_TRAY: self._on_notify,
            self.WM_UPDATE_ICON: self._on_update_icon,
            win32con.WM_DESTROY: self._on_destroy,
            self._taskbar_restart: self._on_taskbar_restart,
            self.WM_POWERBROADCAST: self._on_power_broadcast,
            self._show_message: self._on_show_panel,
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
            self._class_name, self._class_name, 0, 0, 0, 0, 0, 0, 0, hinst, None
        )
        self._add_icon()
        if callable(setup):
            setup(self)
        win32gui.PumpMessages()
