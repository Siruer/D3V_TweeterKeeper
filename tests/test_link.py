# -*- coding: utf-8 -*-
"""联动曲线计算（阶梯 / 平滑 / 静音阈值 / 回退）。"""

from app import compute_linked_volume

POINTS = [
    {"x": 40, "y": 10},
    {"x": 50, "y": 6},
    {"x": 60, "y": 3},
]


def test_step_mode():
    assert compute_linked_volume(30, POINTS, 80, "step", 5) == (False, 10.0)
    assert compute_linked_volume(40, POINTS, 80, "step", 5) == (False, 10.0)
    assert compute_linked_volume(45, POINTS, 80, "step", 5) == (False, 6.0)
    assert compute_linked_volume(60, POINTS, 80, "step", 5) == (False, 3.0)
    assert compute_linked_volume(70, POINTS, 80, "step", 5) == (False, 3.0)


def test_smooth_mode():
    assert compute_linked_volume(30, POINTS, 80, "smooth", 5) == (False, 10.0)
    assert compute_linked_volume(45, POINTS, 80, "smooth", 5) == (False, 8.0)
    assert compute_linked_volume(55, POINTS, 80, "smooth", 5) == (False, 4.5)
    assert compute_linked_volume(65, POINTS, 80, "smooth", 5) == (False, 3.0)


def test_mute_above():
    assert compute_linked_volume(81, POINTS, 80, "smooth", 5) == (True, 0.0)
    assert compute_linked_volume(80, POINTS, 80, "smooth", 5) == (False, 3.0)


def test_unknown_system_volume_falls_back_to_manual():
    assert compute_linked_volume(None, POINTS, 80, "smooth", 12) == (False, 12.0)
