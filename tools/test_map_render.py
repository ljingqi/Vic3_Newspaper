# -*- coding: utf-8 -*-
"""疆域图渲染（全分辨率区块栅格 + 平滑多边形 + 分裂州精度）与股市图 CSS 隔离离线回归自检。

用法：
  python tools/test_map_render.py
"""
from __future__ import annotations

import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import htmlview


def test_stock_chart_css_isolation() -> None:
    css = htmlview.CSS if hasattr(htmlview, "CSS") else ""
    if not css:
        with open(os.path.join(ROOT, "htmlview.py"), encoding="utf-8") as f:
            css = f.read()
    assert ".lw-host table{margin:0;" in css, "缺少 .lw-host table 样式隔离"
    assert ".lw-host th,.lw-host td{border:none;padding:0;" in css, "缺少 .lw-host th/td 样式隔离"
    print("[PASS] stock chart .lw-host table/td CSS isolation")


def test_province_grid_and_split_state() -> None:
    shapes = htmlview._map_shapes()
    assert shapes is not None, "_map_shapes() 返回 None"
    assert shapes.get("mode") == "grid", f"期望 grid 模式，实际 {shapes.get('mode')}"
    assert shapes["width"] == 8192 and shapes["height"] == 3616

    # 构造包含完整州 (皮埃蒙特) 与单区块分裂州 (普罗旺斯仅含尼斯 pid=19077) 的最小地图数据
    base_md = {
        "year": 1896,
        "player": "意大利",
        "capital_region": "STATE_PIEDMONT",
        "main": ["STATE_PIEDMONT", "STATE_PROVENCE"],
        "overseas": [],
        "colors": {"STATE_PIEDMONT": 0, "STATE_PROVENCE": 1},
        "foreign_capitals": [],
        "railways": ["STATE_PIEDMONT", "STATE_PROVENCE"],
        "rail_links": [["STATE_PIEDMONT", "STATE_PROVENCE"]],
        "states": {
            "STATE_PIEDMONT": {"name": "皮埃蒙特", "hub": "都灵"},
            "STATE_PROVENCE": {"name": "意大利属普罗旺斯", "hub": None, "provs": [19077, 0]},
        },
    }
    svg_split = htmlview.render_map_svg(base_md, shapes, fmt="svg")
    assert svg_split and svg_split.startswith("<svg") and svg_split.endswith("</svg>")
    assert svg_split.count('id="STATE_PROVENCE"') == 1, "分裂州应合并为单个 <g id='STATE_PROVENCE'>"
    assert svg_split.count('id="STATE_PIEDMONT"') == 1

    # 对比完整普罗旺斯（不传 provs）：尼斯单区块的路径长度应明显短于整州普罗旺斯
    full_md = dict(base_md)
    full_md["states"] = {
        "STATE_PIEDMONT": {"name": "皮埃蒙特", "hub": "都灵"},
        "STATE_PROVENCE": {"name": "普罗旺斯", "hub": "马赛"},
    }
    svg_full = htmlview.render_map_svg(full_md, shapes, fmt="svg")
    assert svg_full

    def _gid_block_len(svg: str, gid: str) -> int:
        m = re.search(rf'<g id="{gid}">(.*?)</g>', svg, re.S)
        assert m, f"SVG 中未找到 {gid}"
        return len(m.group(1))

    split_len = _gid_block_len(svg_split, "STATE_PROVENCE")
    full_len = _gid_block_len(svg_full, "STATE_PROVENCE")
    assert split_len < full_len, f"单区块尼斯路径({split_len}) 应小于整州普罗旺斯({full_len})"
    print(f"[PASS] grid smooth map & split state (Nice path={split_len}B vs full Provence={full_len}B)")


def main() -> int:
    test_stock_chart_css_isolation()
    test_province_grid_and_split_state()
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
