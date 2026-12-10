# -*- coding: utf-8 -*-
"""配置归一化、旧版迁移与原子读写。"""

import json

import config


def test_points_clamp_dedupe_sort():
    raw = [
        {"x": 50, "y": 6},
        {"x": 40, "y": 10},
        {"x": 50, "y": 7},   # 同 x 后者覆盖
        {"x": -5, "y": 200}, # 越界裁剪
        "junk",
        {"x": "bad", "y": 1},
    ]
    pts = config.normalize_points(raw)
    assert [p["x"] for p in pts] == [0, 40, 50]
    assert pts[0]["y"] == 100
    assert pts[2]["y"] == 7


def test_points_empty_falls_back_to_defaults():
    pts = config.normalize_points([])
    assert len(pts) == len(config.DEFAULT_LINK_POINTS)
    assert pts == sorted(pts, key=lambda p: p["x"])


def test_config_clamps_and_migrates():
    legacy = {
        "frequency": 12345,          # 不支持 → 默认 20000
        "volume": 250,               # 裁剪到 100
        "link_mode": "weird",        # → step
        "smart_link_rules": [        # v10 旧格式迁移
            {"max_pc": 40, "sine_volume": 10},
            {"max_pc": 60, "sine_volume": 3},
        ],
        "smart_link_mute_above": 75,
    }
    cfg = config.normalize_config(legacy)
    assert cfg["frequency"] == 20000
    assert cfg["volume"] == 100
    assert cfg["link_mode"] == "step"
    assert cfg["link_mute_above"] == 75
    assert [p["x"] for p in cfg["link_points"]] == [40, 60]
    assert "smart_link_rules" not in cfg


def test_save_load_roundtrip_atomic(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "config.json")

    config.save_config({"volume": 33, "frequency": 19000})
    loaded = config.load_config()
    assert loaded["volume"] == 33
    assert loaded["frequency"] == 19000

    # 写坏的文件不能把程序带崩，应回退默认
    (tmp_path / "config.json").write_text("{broken", encoding="utf-8")
    fallback = config.load_config()
    assert fallback["volume"] == config.DEFAULT_CONFIG["volume"]

    # 原子写不留临时文件
    leftovers = [p for p in tmp_path.iterdir() if p.suffix == ".tmp"]
    assert leftovers == []


def test_load_accepts_bom(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "config.json")
    payload = json.dumps({"volume": 42}, ensure_ascii=False)
    (tmp_path / "config.json").write_text(payload, encoding="utf-8-sig")
    assert config.load_config()["volume"] == 42


def test_skin_normalize(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'CONFIG_DIR', tmp_path)
    monkeypatch.setattr(config, 'CONFIG_FILE', tmp_path / 'config.json')
    assert config.normalize_config({'skin': 'nord'})['skin'] == 'nord'
    assert config.normalize_config({'skin': 'Bad Slug!'})['skin'] == ''
    assert config.normalize_config({})['skin'] == ''


def test_style_normalize():
    import config
    assert config.normalize_config({'style': 'refined'})['style'] == 'refined'
    assert config.normalize_config({'style': 'soft'})['style'] == 'soft'
    assert config.normalize_config({'style': 'nope'})['style'] == 'classic'
    assert config.normalize_config({})['style'] == 'classic'
