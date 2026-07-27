# -*- coding: utf-8 -*-
"""TweeterKeeper 入口：单实例、DPI、组装 App/托盘/WebUI 并启动。"""

import sys

from winutil import acquire_single_instance, enable_high_dpi


def main():
    enable_high_dpi()
    if not acquire_single_instance():
        sys.exit(0)

    from app import TweeterKeeperApp
    from webui import WebUI

    app = TweeterKeeperApp()
    ui = WebUI(app)
    app.ui = ui
    ui.create()

    # webview.start 阻塞主线程；音频/监控/托盘在 GUI 就绪后启动
    ui.start(on_ready=app.start_background)

    # 窗口销毁（退出）后收尾
    app.quit()


if __name__ == "__main__":
    main()
