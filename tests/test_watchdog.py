# -*- coding: utf-8 -*-
"""音频看门狗决策与回调心跳。"""

import numpy as np

import audio


class FakeStream:
    def __init__(self, active=True):
        self.active = active


def make_engine(monkeypatch, sig="Speakers|0", active=True):
    engine = audio.AudioEngine()
    engine._running = True
    engine._stream = FakeStream(active)
    engine._device_sig = sig
    monkeypatch.setattr(audio, "default_output_signature", lambda: sig)
    return engine


def test_callback_counts_success():
    engine = audio.AudioEngine()
    engine.set_volume(10)
    out = np.zeros((4800, 2), dtype=np.float32)
    engine._callback(out, 4800, None, None)
    assert engine._cb_count == 1
    assert float(np.abs(out).max()) > 0


def test_callback_exception_not_counted():
    engine = audio.AudioEngine()
    engine.set_volume(10)
    bad = np.zeros(10, dtype=np.float32)  # 一维数组，写 [:,0] 会抛异常
    engine._callback(bad, 10, None, None)
    assert engine._cb_count == 0  # 异常不计入心跳 → 看门狗可判停摆


def test_tick_inactive(monkeypatch):
    engine = make_engine(monkeypatch, active=False)
    _, reason = engine._tick(None)
    assert reason == "inactive"


def test_tick_stalled(monkeypatch):
    engine = make_engine(monkeypatch)
    engine._cb_count = 7
    last, reason = engine._tick(7)
    assert reason == "stalled"
    last, reason = engine._tick(3)  # 心跳推进 → 正常，返回新基准
    assert reason is None
    assert last == 7


def test_tick_device_changed(monkeypatch):
    engine = make_engine(monkeypatch, sig="Speakers|0")
    engine._cb_count = 9
    monkeypatch.setattr(audio, "default_output_signature", lambda: "Headset|0")
    _, reason = engine._tick(8)
    assert reason == "device-changed"


def test_tick_not_running(monkeypatch):
    engine = make_engine(monkeypatch)
    engine._running = False
    assert engine._tick(42) == (42, None)
