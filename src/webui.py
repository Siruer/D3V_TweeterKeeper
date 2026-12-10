# -*- coding: utf-8 -*-
"""pywebview 窗口管理与 JS↔Python 桥。"""

import ctypes
import json
import os
import queue
import sys
import threading
from pathlib import Path

import webview

try:
    import win32con
    import win32gui
except Exception:
    win32con = None
    win32gui = None

from constants import APP_NAME
from winutil import debug_log, get_monitor_at_cursor, get_system_dpi_scale

# CSS 逻辑像素尺寸。注意：pywebview 的坐标/尺寸参数都是逻辑像素，
# 它内部会自行乘 DPI 缩放，绝对不能再手动乘 scale（否则窗口会飞到屏幕外）
PANEL_WIDTH = 396
PANEL_HEIGHT = 488   # 实测内容高度 486 + 上下边框 2（模拟滑条仅浏览器预览显示，不计入）
MARGIN = 12


def _html_path():
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / "ui" / "index.html"


class JsApi:
    """暴露给前端 window.pywebview.api 的接口；每个动作都回传最新快照。"""

    def __init__(self, app, ui):
        self._app = app
        self._ui = ui

    def get_state(self):
        return self._app.get_runtime_snapshot()

    def set_volume(self, vol):
        self._app.set_manual_volume(vol)
        return self._app.get_runtime_snapshot()

    def toggle_mute(self):
        self._app.toggle_manual_mute()
        return self._app.get_runtime_snapshot()

    def set_frequency(self, hz):
        self._app.set_frequency(hz)
        return self._app.get_runtime_snapshot()

    def set_link_enabled(self, enabled):
        self._app.set_link_enabled(enabled)
        return self._app.get_runtime_snapshot()

    def set_link_mode(self, mode):
        debug_log(f"js set_link_mode({mode!r})")
        self._app.set_link_mode(mode)
        snap = self._app.get_runtime_snapshot()
        debug_log(f"set_link_mode done, eff={snap['effective_volume']}")
        return snap

    def log_js_error(self, msg):
        debug_log(f"JS ERROR: {msg}")

    def set_link_curve(self, points, mute_above):
        self._app.update_link_curve(points, mute_above)
        return self._app.get_runtime_snapshot()

    def toggle_autostart(self):
        self._app.toggle_autostart()
        return self._app.get_runtime_snapshot()

    def set_language(self, lang):
        self._app.set_language(lang)
        return self._app.get_runtime_snapshot()

    def set_skin(self, slug):
        self._app.set_skin(slug)
        return self._app.get_runtime_snapshot()

    def set_style(self, style):
        self._app.set_style(style)
        return self._app.get_runtime_snapshot()

    def enter_silent(self):
        ok = self._app.enter_silent_mode()
        if ok:
            self._ui.hide()
        snap = self._app.get_runtime_snapshot()
        snap["silent_entered"] = ok
        return snap

    def hide_window(self):
        debug_log("hide_window via js")
        self._ui.hide()

    def quit_app(self):
        self._app.quit()


class WebUI:
    def __init__(self, app):
        self.app = app
        self.window = None
        self._visible = False
        self._loaded = False
        self._hwnd = None
        self._scale = get_system_dpi_scale()
        self._work = None  # 当前面板所在显示器的物理工作区
        self._pending_show = False
        # 推送走独立队列：evaluate_js 一旦被卡死的 WebView2 挂住，也只堵这一个
        # 线程，不会拖死音量监控/联动线程。
        self._push_queue = queue.Queue(maxsize=1)
        threading.Thread(target=self._push_loop, daemon=True).start()

    def create(self):
        self.window = webview.create_window(
            APP_NAME,
            str(_html_path()),
            js_api=JsApi(self.app, self),
            width=PANEL_WIDTH,
            height=PANEL_HEIGHT,
            x=-3000,
            y=-3000,
            frameless=True,
            on_top=True,
            hidden=True,
            resizable=False,
            easy_drag=False,
            background_color="#1e1f22",
        )
        self.window.events.loaded += self._on_loaded
        return self.window

    def _on_loaded(self):
        self._loaded = True
        debug_log("webview page loaded")
        self._send_active(self._visible)
        # pywebview 在「导航开始」时就会自己 Show 透明窗体（第一帧白底），
        # 此时窗口还在创建坐标 (-3000,-3000)，白帧不可见。
        # 页面 loaded 后走「隐藏→移入→再显示」——这是实测唯一稳定的干净路径。
        if self._pending_show:
            self._pending_show = False
            threading.Timer(0.40, self._first_present).start()

    def request_show(self):
        """启动时的首次展示：页面未就绪则挂起，loaded 回调后再走呈现流程。"""
        if self._loaded:
            self.show()
        else:
            self._pending_show = True

    def _first_present(self):
        # 先在屏外把窗口 Show 出来（首帧若是白底也只发生在屏外），
        # 250ms 后再移入位置。
        try:
            debug_log("first present: show offscreen")
            self.window.show()
        except Exception as exc:
            debug_log(f"first show offscreen failed: {exc!r}")
        # 还在屏外就把帧属性设好：移入屏幕时第一帧就是最终样式
        self._ensure_frame()
        threading.Timer(0.25, self._second_present).start()

    def _second_present(self):
        try:
            debug_log("first present: move+show")
            self._move_bottom_right()
            self.window.show()
            self._force_place_and_focus()
            threading.Timer(0.35, self._ensure_frame).start()
            self._visible = True
            if self._loaded:
                self.window.evaluate_js("window.tkShown && tkShown()")
        except Exception as exc:
            debug_log(f"second show failed: {exc!r}")

    def _move_bottom_right(self):
        try:
            # 跟随光标所在显示器（支持多屏/异 DPI），工作区是物理像素，
            # 换算成 pywebview 需要的逻辑像素
            left, top, right, bottom, scale = get_monitor_at_cursor()
            self._scale = scale
            self._work = (left, top, right, bottom)
            lx = int(right / self._scale) - PANEL_WIDTH - MARGIN
            ly = int(bottom / self._scale) - PANEL_HEIGHT - MARGIN
            self.window.move(lx, ly)
        except Exception:
            pass

    def _find_hwnd(self):
        if win32gui is None:
            return None
        if self._hwnd and win32gui.IsWindow(self._hwnd):
            return self._hwnd
        # 只认本进程的窗口：防止把区域/属性打到别的同名窗口上
        try:
            pid = os.getpid()
            found = []

            def _cb(h, _):
                try:
                    if win32gui.GetWindowText(h) == APP_NAME and \
                            win32gui.GetWindowThreadProcessId(h)[1] == pid:
                        found.append(h)
                except Exception:
                    pass
                return True

            win32gui.EnumWindows(_cb, None)
            self._hwnd = found[0] if found else (win32gui.FindWindow(None, APP_NAME) or None)
        except Exception:
            self._hwnd = win32gui.FindWindow(None, APP_NAME) or None
        return self._hwnd

    def _apply_clean_frame(self, hwnd):
        """方角卡片模式（用户最终决定：去掉角部描边，圆角机制整体退役）：
        窗口不做任何区域裁剪，也不让系统画圆角/边框——DONOTROUND 让 DWM
        按方形渲染（之前"区域裁剪被无视"的坑正是它引起的，但现在我们
        不再依赖区域裁剪，反而需要它保证方角）+ 系统边框线染成面板底色。
        视觉结果：一个方正的纯色卡片，四角不含任何线条/弧/烟雾。"""
        try:
            dwm = ctypes.windll.dwmapi
            donotround = ctypes.c_uint(1)  # DWMWCP_DONOTROUND
            dwm.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(donotround), 4)
            border_bg = ctypes.c_uint(0x00202020)  # COLORREF(BGR) = #202020，与默认面板底色一致
            dwm.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(border_bg), 4)
        except Exception as exc:
            debug_log(f"dwm attrs failed: {exc!r}")

    def _ensure_frame(self):
        """显示后再断言一次帧属性（幂等，成本可忽略）。"""
        hwnd = self._find_hwnd()
        if not hwnd:
            return
        try:
            self._apply_clean_frame(hwnd)
        except Exception as exc:
            debug_log(f"ensure frame failed: {exc!r}")

    def _force_place_and_focus(self):
        """用 Win32（物理像素）二次校正位置/尺寸，并把窗口抢到前台。"""
        try:
            hwnd = self._find_hwnd()
            if not hwnd:
                debug_log("panel hwnd not found")
                return
            if self._work is None:
                left, top, right, bottom, self._scale = get_monitor_at_cursor()
                self._work = (left, top, right, bottom)
            else:
                left, top, right, bottom = self._work
            w = int(PANEL_WIDTH * self._scale)
            h = int(PANEL_HEIGHT * self._scale)
            x = right - w - int(MARGIN * self._scale)
            y = bottom - h - int(MARGIN * self._scale)
            win32gui.SetWindowPos(hwnd, win32con.HWND_TOPMOST, x, y, w, h, win32con.SWP_SHOWWINDOW)
            self._apply_clean_frame(hwnd)
            try:
                # 非前台进程直接 SetForegroundWindow 会被系统拒绝，用 Alt 键技巧解锁
                ctypes.windll.user32.keybd_event(0x12, 0, 0, 0)
                win32gui.SetForegroundWindow(hwnd)
                ctypes.windll.user32.keybd_event(0x12, 0, 2, 0)
            except Exception:
                pass
            debug_log(f"panel placed at ({x},{y}) {w}x{h}")
        except Exception as exc:
            debug_log(f"_force_place_and_focus failed: {exc!r}")

    def show(self):
        if not self.window:
            return
        try:
            # 唤醒与冷启动走同一条稳定路径：先在屏外显示、把帧属性设好，再移入。
            # show() 的显示过渡会让窗口短暂以默认样式出现，屏外显示可避免过渡帧被看到。
            left, top, right, bottom, scale = get_monitor_at_cursor()
            self._scale = scale
            self._work = (left, top, right, bottom)
            self.window.move(-3000, -3000)
            self.window.show()
            self._ensure_frame()
            self._visible = True
            threading.Timer(0.2, self._wake_present).start()
        except Exception as exc:
            debug_log(f"WebUI.show failed: {exc!r}")

    def _wake_present(self):
        try:
            self._ensure_frame()          # 移入前再断言一次帧属性
            self._move_bottom_right()      # 移入屏幕
            self._force_place_and_focus()  # 位置校正 + 再断言
            threading.Timer(0.35, self._ensure_frame).start()
            self._visible = True
            if self._loaded:
                self.window.evaluate_js("window.tkShown && tkShown()")
        except Exception as exc:
            debug_log(f"wake present failed: {exc!r}")

    def hide(self):
        if not self.window:
            return
        self._send_active(False)
        try:
            self.window.hide()
        except Exception as exc:
            debug_log(f"WebUI.hide failed: {exc!r}")
        self._visible = False

    def toggle(self):
        if self._visible:
            self.hide()
        else:
            self.show()

    def is_visible(self):
        return self._visible

    def push_state(self, snapshot):
        if not self.window or not self._visible or not self._loaded:
            return
        try:
            try:
                self._push_queue.get_nowait()  # 丢掉过期快照，只送最新一份
            except queue.Empty:
                pass
            self._push_queue.put_nowait(snapshot)
        except Exception:
            pass

    def _send_active(self, active):
        """经推送队列通知前端启停绘制；避免在 JS 回调线程里同步 evaluate。"""
        if not self.window:
            return
        try:
            while True:
                self._push_queue.get_nowait()
        except queue.Empty:
            pass
        try:
            self._push_queue.put_nowait(("active", bool(active)))
        except Exception:
            pass

    def _push_loop(self):
        while True:
            item = self._push_queue.get()
            window = self.window
            if not window:
                continue
            try:
                if isinstance(item, tuple) and item and item[0] == "active":
                    if self._loaded:
                        window.evaluate_js(
                            "window.tkActive && window.tkActive(%s)" % ("true" if item[1] else "false")
                        )
                    continue
                if not self._visible or not self._loaded:
                    continue
                payload = json.dumps(item, ensure_ascii=False)
                window.evaluate_js(f"window.tkPush && tkPush({payload})")
            except Exception:
                pass

    def prepare_restart(self):
        """webview 崩溃后重建前清状态。"""
        self.destroy()
        self._loaded = False
        self._visible = False
        self._hwnd = None

    def destroy(self):
        if self.window:
            try:
                self.window.destroy()
            except Exception:
                pass
            self.window = None

    def start(self, on_ready):
        """阻塞运行 webview 主循环（必须在主线程）。"""
        webview.start(on_ready, private_mode=False)
