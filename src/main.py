# -*- coding: utf-8 -*-
"""TweeterKeeper 入口：单实例、DPI、组装 App/托盘/WebUI 并启动。"""

import sys
import time

from winutil import acquire_single_instance, debug_log, enable_high_dpi, signal_existing_instance


def main():
    enable_high_dpi()
    if not acquire_single_instance():
        # 双击第二个实例时唤出已运行的面板，而不是静默退出
        signal_existing_instance()
        sys.exit(0)

    from app import TweeterKeeperApp
    from webui import WebUI

    app = TweeterKeeperApp()
    ui = WebUI(app)
    app.ui = ui

    # webview.start 阻塞主线程。睡眠唤醒后 WebView2 可能崩溃让主循环提前返回，
    # 此时绝不能退出进程：托盘、音频、热键都在 daemon 线程里，丢了就整机失效。
    # 策略：重建界面重试；连续失败多次后退化为"无界面模式"，托盘和音频继续工作。
    started = False
    attempts = 0
    while not app.is_quitting():
        try:
            if ui.window is None:
                ui.create()
            ui.start(on_ready=None if started else app.start_background)
            started = True
            debug_log("webview loop exited")
        except Exception as exc:
            debug_log(f"webview loop error: {exc!r}")

        if app.is_quitting():
            break

        attempts += 1
        debug_log(f"webview restarted unexpectedly; rebuilding UI (attempt {attempts})")
        ui.prepare_restart()
        if attempts >= 6:
            debug_log("webview restarts exhausted; running headless (tray + audio)")
            while not app.is_quitting():
                time.sleep(1.0)
            break
        time.sleep(min(2.0 * attempts, 30.0))

    app.quit()


if __name__ == "__main__":
    main()
