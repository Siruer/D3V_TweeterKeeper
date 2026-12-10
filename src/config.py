# -*- coding: utf-8 -*-
"""配置读写、归一化与旧版本迁移。"""

import json
import os
import re
import tempfile

from constants import (
    CONFIG_DIR,
    CONFIG_FILE,
    DEFAULT_CONFIG,
    DEFAULT_FREQUENCY,
    DEFAULT_LINK_MUTE_ABOVE,
    DEFAULT_LINK_POINTS,
    LINK_MODE_STEP,
    LINK_MODES,
    SUPPORTED_FREQUENCIES,
    SUPPORTED_LANGUAGES,
)


def _clamp(value, lo, hi, default):
    try:
        value = int(value)
    except Exception:
        return default
    return max(lo, min(hi, value))


def normalize_points(raw_points):
    """清洗联动节点：裁剪范围、按 x 去重排序，空则回退默认。"""
    cleaned = []
    for row in raw_points or []:
        if not isinstance(row, dict):
            continue
        try:
            x = int(row["x"])
            y = int(row["y"])
        except Exception:
            continue
        cleaned.append({"x": max(0, min(100, x)), "y": max(0, min(100, y))})

    if not cleaned:
        cleaned = [dict(p) for p in DEFAULT_LINK_POINTS]

    deduped = {}
    for row in cleaned:
        deduped[row["x"]] = row["y"]
    return [{"x": x, "y": deduped[x]} for x in sorted(deduped)]


def _migrate_legacy(cfg):
    """v10 及更早版本：smart_link_rules[{max_pc,sine_volume}] → link_points[{x,y}]。"""
    if "link_points" not in cfg and isinstance(cfg.get("smart_link_rules"), list):
        cfg["link_points"] = [
            {"x": row.get("max_pc", 0), "y": row.get("sine_volume", 0)}
            for row in cfg["smart_link_rules"]
            if isinstance(row, dict)
        ]
    if "link_mute_above" not in cfg and "smart_link_mute_above" in cfg:
        cfg["link_mute_above"] = cfg["smart_link_mute_above"]
    cfg.pop("smart_link_rules", None)
    cfg.pop("smart_link_mute_above", None)
    cfg.pop("signal", None)
    return cfg


def normalize_config(cfg):
    normalized = DEFAULT_CONFIG.copy()
    normalized.update(_migrate_legacy(dict(cfg or {})))

    freq = _clamp(normalized.get("frequency"), 0, 100000, DEFAULT_FREQUENCY)
    if freq not in SUPPORTED_FREQUENCIES:
        freq = DEFAULT_FREQUENCY
    normalized["frequency"] = freq

    normalized["volume"] = _clamp(normalized.get("volume"), 0, 100, DEFAULT_CONFIG["volume"])
    normalized["autostart"] = bool(normalized.get("autostart", False))
    normalized["silent_mode"] = bool(normalized.get("silent_mode", False))
    normalized["muted"] = bool(normalized.get("muted", False))
    normalized["smart_link_enabled"] = bool(normalized.get("smart_link_enabled", False))

    if normalized.get("link_mode") not in LINK_MODES:
        normalized["link_mode"] = LINK_MODE_STEP
    if normalized.get("language") not in SUPPORTED_LANGUAGES:
        normalized["language"] = DEFAULT_CONFIG["language"]

    normalized["link_mute_above"] = _clamp(
        normalized.get("link_mute_above"), 0, 100, DEFAULT_LINK_MUTE_ABOVE
    )
    normalized["link_points"] = normalize_points(normalized.get("link_points"))
    skin = str(normalized.get("skin") or "")
    if not re.fullmatch(r"[a-z0-9-]*", skin):
        skin = ""
    normalized["skin"] = skin
    style = str(normalized.get("style") or "classic")
    if style not in ("classic", "refined", "soft"):
        style = "classic"
    normalized["style"] = style
    return normalized


def load_config():
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        if CONFIG_FILE.exists():
            # utf-8-sig：兼容外部工具写出的带 BOM 文件，避免静默回退默认配置
            with open(CONFIG_FILE, "r", encoding="utf-8-sig") as f:
                return normalize_config(json.load(f))
    except Exception:
        pass
    return normalize_config(DEFAULT_CONFIG)


def save_config(cfg):
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        data = json.dumps(normalize_config(cfg), indent=2, ensure_ascii=False)
        # 原子写：先写临时文件再替换，避免写一半崩溃/断电把配置写坏
        fd, tmp_path = tempfile.mkstemp(prefix="config.", suffix=".tmp", dir=str(CONFIG_DIR))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(data)
            os.replace(tmp_path, CONFIG_FILE)
        finally:
            try:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
            except OSError:
                pass
    except Exception:
        pass
