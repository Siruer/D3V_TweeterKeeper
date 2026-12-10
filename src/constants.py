# -*- coding: utf-8 -*-
"""TweeterKeeper 常量与默认配置。"""

import os
from pathlib import Path

APP_NAME = "TweeterKeeper"
VERSION = "2.3.8"
REG_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
CONFIG_DIR = Path(os.environ.get("APPDATA", ".")) / APP_NAME
CONFIG_FILE = CONFIG_DIR / "config.json"
TRAY_ICON_ACTIVE_FILE = CONFIG_DIR / "tray_icon_active.ico"
TRAY_ICON_INACTIVE_FILE = CONFIG_DIR / "tray_icon_inactive.ico"

REVIVE_HOTKEY_MOD = 0x0007  # Ctrl+Alt+Shift
REVIVE_HOTKEY_VK = 0x54     # T

SAMPLE_RATE = 48000
CHANNELS = 2
BLOCKSIZE = 4800
SUPPORTED_FREQUENCIES = [16000, 17000, 18000, 19000, 20000, 21000, 22000, 23000]
DEFAULT_FREQUENCY = 20000

LINK_MODE_STEP = "step"      # 阶梯 DC：跳变式
LINK_MODE_SMOOTH = "smooth"  # 平滑 PWM：节点间线性插值
LINK_MODES = (LINK_MODE_STEP, LINK_MODE_SMOOTH)

SUPPORTED_LANGUAGES = ("zh", "en")

# 联动曲线节点：x=系统音量阈值，y=正弦波输出音量
DEFAULT_LINK_POINTS = [
    {"x": 40, "y": 10},
    {"x": 45, "y": 8},
    {"x": 50, "y": 6},
    {"x": 55, "y": 4},
    {"x": 60, "y": 3},
    {"x": 65, "y": 2},
    {"x": 80, "y": 1},
]
DEFAULT_LINK_MUTE_ABOVE = 80

DEFAULT_CONFIG = {
    "volume": 10,
    "autostart": False,
    "silent_mode": False,
    "muted": False,
    "frequency": DEFAULT_FREQUENCY,
    "smart_link_enabled": False,
    "link_mode": LINK_MODE_STEP,
    "link_mute_above": DEFAULT_LINK_MUTE_ABOVE,
    "link_points": DEFAULT_LINK_POINTS,
    "language": "zh",
    "skin": "",
    "style": "classic",
}
