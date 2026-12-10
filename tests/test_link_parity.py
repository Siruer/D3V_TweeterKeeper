# -*- coding: utf-8 -*-
"""Python 与前端 computeEffective 的联动算法一致性。"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from app import compute_linked_volume

HERE = Path(__file__).resolve().parent
CASES = json.loads((HERE / "link_cases.json").read_text(encoding="utf-8"))


def python_results():
    rows = []
    for case in CASES["cases"]:
        points = CASES[case["points"]]
        auto_muted, vol = compute_linked_volume(
            case["system_volume"], points, case["mute_above"], case["mode"], case["fallback"]
        )
        rows.append({"vol": round(float(vol), 6), "auto_muted": bool(auto_muted)})
    return rows


@pytest.mark.skipif(shutil.which("node") is None, reason="node 不可用")
def test_python_matches_javascript():
    proc = subprocess.run(
        ["node", str(HERE / "link_parity.mjs")],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    js_results = json.loads(proc.stdout)
    py_results = python_results()
    assert len(js_results) == len(py_results)
    for index, (js, py) in enumerate(zip(js_results, py_results)):
        assert js["auto_muted"] == py["auto_muted"], f"case {index} auto_muted differs"
        assert abs(js["vol"] - py["vol"]) < 1e-4, f"case {index} vol differs: {js['vol']} vs {py['vol']}"
