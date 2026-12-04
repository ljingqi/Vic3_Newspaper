# -*- coding: utf-8 -*-
"""从 Victoria 3 游戏原生 map_data 构建全分辨率区块栅格与元数据（纯 Python + numpy + PIL，免 QGIS/GDAL）。

输出：
  data/map_province_grid.npz   — uint16 (3616, 8192) 栅格：0=海洋/湖泊，pid+1=陆地区块
  data/map_province_meta.json  — 州键到区块 ID 列表、边界框、代表点的映射

用法：
  python tools/build_province_grid.py
  python tools/build_province_grid.py --game-dir "F:/SteamLibrary/steamapps/common/Victoria 3"
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time

import numpy as np
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_OUT_NPZ = os.path.join(ROOT, "data", "map_province_grid.npz")
DEFAULT_OUT_META = os.path.join(ROOT, "data", "map_province_meta.json")


def _resolve_game_root(cli_dir: str | None) -> str:
    """解析 Victoria 3 的 game/ 目录路径。"""
    base = cli_dir
    if not base:
        cfg_path = os.path.join(ROOT, "config.json")
        if os.path.exists(cfg_path):
            with open(cfg_path, encoding="utf-8") as f:
                cfg = json.load(f)
            base = cfg.get("game_dir") or ""
    if not base:
        raise RuntimeError("未找到 game_dir，请在 config.json 中配置或传入 --game-dir")
    if os.path.isdir(os.path.join(base, "game", "map_data")):
        return os.path.join(base, "game")
    if os.path.isdir(os.path.join(base, "map_data")):
        return base
    raise RuntimeError(f"无法在 {base} 下找到 map_data 目录")


def _extract_brace_block(text: str, open_pos: int) -> str:
    depth = 0
    for idx in range(open_pos, len(text)):
        ch = text[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[open_pos : idx + 1]
    return text[open_pos:]


def _load_color_to_pid(game_root: str) -> dict[int, int]:
    """解析 game/tools/mapeditor/map_editor_status.txt 中的 completed={} 映射。"""
    mes_path = os.path.join(game_root, "tools", "mapeditor", "map_editor_status.txt")
    with open(mes_path, encoding="utf-8-sig") as f:
        txt = f.read()
    pos = txt.find("completed={")
    if pos < 0:
        raise RuntimeError(f"{mes_path} 中未找到 completed={{")
    open_pos = txt.find("{", pos)
    body = _extract_brace_block(txt, open_pos)
    return {int(num): idx for idx, num in enumerate(re.findall(r"\b(\d+)\s*=", body))}


def _load_water_colors(game_root: str) -> set[int]:
    """解析 default.map 中的海洋与湖泊 RGB 集合。"""
    dm_path = os.path.join(game_root, "map_data", "default.map")
    with open(dm_path, encoding="utf-8", errors="replace") as f:
        txt = f.read()
    water: set[int] = set()
    for key in ("sea_starts", "lakes"):
        m = re.search(key + r"\s*=\s*\{([^}]*)\}", txt)
        if m:
            water |= {int(c, 16) for c in re.findall(r"x([0-9A-Fa-f]{6})", m.group(1))}
    return water


def _load_state_regions(
    game_root: str, col_to_pid: dict[int, int], water: set[int]
) -> tuple[dict[str, list[int]], dict[int, str]]:
    """解析 map_data/state_regions/*.txt，提取各陆地州包含的区块 pid 列表。"""
    sr_dir = os.path.join(game_root, "map_data", "state_regions")
    region_to_pids: dict[str, list[int]] = {}
    pid_to_region: dict[int, str] = {}
    for fn in sorted(os.listdir(sr_dir)):
        if not fn.endswith(".txt"):
            continue
        with open(os.path.join(sr_dir, fn), encoding="utf-8-sig", errors="replace") as f:
            txt = f.read()
        for m in re.finditer(r"\b(STATE_[A-Z0-9_]+)\s*=\s*\{", txt):
            rk = m.group(1)
            blk = _extract_brace_block(txt, m.end() - 1)
            pm = re.search(r"provinces\s*=\s*\{([^}]*)\}", blk)
            if not pm:
                continue
            cols = [int(c, 16) for c in re.findall(r"x([0-9A-Fa-f]{6})", pm.group(1))]
            if not cols or all(c in water for c in cols):
                continue
            pids = sorted({col_to_pid[c] for c in cols if c in col_to_pid and c not in water})
            if pids:
                region_to_pids[rk] = pids
                for p in pids:
                    pid_to_region[p] = rk
    return region_to_pids, pid_to_region


def _compute_region_geometry(
    pid_grid: np.ndarray,
    region_to_pids: dict[str, list[int]],
    pid_to_region: dict[int, str],
) -> tuple[dict[str, list[int]], dict[str, list[float]]]:
    """向量化计算每个陆地州的 bbox [x0, y0, x1, y1] 与州内代表点 [cx, cy]。"""
    h, w = pid_grid.shape
    region_names = sorted(region_to_pids.keys())
    rk_to_idx = {rk: i + 1 for i, rk in enumerate(region_names)}
    n_regions = len(region_names)

    max_pid = max(pid_to_region.keys()) + 2
    r_lut = np.zeros(max_pid, dtype=np.uint16)
    for pid, rk in pid_to_region.items():
        r_lut[pid + 1] = rk_to_idx[rk]

    # 使用 2x 步长足够精确且速度极快（~0.1s）
    sub = r_lut[pid_grid[::2, ::2]]
    ys, xs = np.nonzero(sub)
    rids = sub[ys, xs]

    # 按 region id 排序分组一次求 bbox 与质心
    order = np.argsort(rids, kind="mergesort")
    rids_s = rids[order]
    xs_s = xs[order].astype(np.int32) * 2
    ys_s = ys[order].astype(np.int32) * 2

    uniq, starts, counts = np.unique(rids_s, return_index=True, return_counts=True)
    region_bbox: dict[str, list[int]] = {}
    region_point: dict[str, list[float]] = {}

    for rid, st, cnt in zip(uniq.tolist(), starts.tolist(), counts.tolist()):
        rk = region_names[rid - 1]
        rx = xs_s[st : st + cnt]
        ry = ys_s[st : st + cnt]
        x0, x1 = int(rx.min()), int(rx.max()) + 2
        y0, y1 = int(ry.min()), int(ry.max()) + 2

        # 跨国际日期变更线的州（如楚科奇/斐济）：bbox 跨度超过半幅地图时，只取主半边做代表点
        if x1 - x0 > w // 2:
            east = rx >= w // 2
            west = ~east
            main_mask = east if int(east.sum()) >= int(west.sum()) else west
            mx, my = rx[main_mask], ry[main_mask]
            x0, x1 = int(mx.min()), int(mx.max()) + 2
            y0, y1 = int(my.min()), int(my.max()) + 2
            cx, cy = float(mx.mean()), float(my.mean())
            # 取离质心最近的州内像素，确保代表点在陆地上
            d2 = (mx - cx) ** 2 + (my - cy) ** 2
            best = int(np.argmin(d2))
            px, py = float(mx[best]), float(my[best])
        else:
            cx, cy = float(rx.mean()), float(ry.mean())
            d2 = (rx - cx) ** 2 + (ry - cy) ** 2
            best = int(np.argmin(d2))
            px, py = float(rx[best]), float(ry[best])

        region_bbox[rk] = [x0, y0, min(w, x1), min(h, y1)]
        region_point[rk] = [round(px, 1), round(py, 1)]

    return region_bbox, region_point


def build(game_dir: str | None = None, out_npz: str = DEFAULT_OUT_NPZ, out_meta: str = DEFAULT_OUT_META) -> None:
    t0 = time.time()
    game_root = _resolve_game_root(game_dir)
    print(f"[build_province_grid] game_root = {game_root}")

    col_to_pid = _load_color_to_pid(game_root)
    water = _load_water_colors(game_root)
    region_to_pids, pid_to_region = _load_state_regions(game_root, col_to_pid, water)
    print(
        f"[build_province_grid] provinces={len(col_to_pid)}, "
        f"land_states={len(region_to_pids)}, land_provinces={len(pid_to_region)}"
    )

    prov_png = os.path.join(game_root, "map_data", "provinces.png")
    im = Image.open(prov_png).convert("RGB")
    arr = np.asarray(im, dtype=np.uint32)
    rgb24 = (arr[..., 0] << 16) | (arr[..., 1] << 8) | arr[..., 2]

    max_pid = max(pid_to_region.keys())
    if max_pid + 1 >= 65535:
        raise RuntimeError(f"区块 pid={max_pid} 超出 uint16 范围")

    lut = np.zeros(1 << 24, dtype=np.uint16)
    for col, pid in col_to_pid.items():
        if pid in pid_to_region:
            lut[col] = pid + 1
    pid_grid = lut[rgb24]
    h, w = pid_grid.shape

    region_bbox, region_point = _compute_region_geometry(pid_grid, region_to_pids, pid_to_region)

    os.makedirs(os.path.dirname(out_npz), exist_ok=True)
    np.savez_compressed(out_npz, grid=pid_grid)
    meta = {
        "width": int(w),
        "height": int(h),
        "region_to_pids": region_to_pids,
        "region_bbox": region_bbox,
        "region_point": region_point,
    }
    with open(out_meta, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, separators=(",", ":"))

    npz_kb = os.path.getsize(out_npz) / 1024.0
    meta_kb = os.path.getsize(out_meta) / 1024.0
    print(
        f"[build_province_grid] done in {time.time() - t0:.2f}s -> "
        f"{os.path.relpath(out_npz, ROOT)} ({npz_kb:.0f} KB), "
        f"{os.path.relpath(out_meta, ROOT)} ({meta_kb:.0f} KB)"
    )


def main() -> int:
    ap = argparse.ArgumentParser(description="从 Victoria 3 原生 provinces.png 构建区块栅格与州元数据")
    ap.add_argument("--game-dir", default=None, help="Victoria 3 游戏目录（默认读 config.json）")
    ap.add_argument("--out-npz", default=DEFAULT_OUT_NPZ, help="输出栅格 .npz 路径")
    ap.add_argument("--out-meta", default=DEFAULT_OUT_META, help="输出元数据 .json 路径")
    args = ap.parse_args()
    build(args.game_dir, args.out_npz, args.out_meta)
    return 0


if __name__ == "__main__":
    sys.exit(main())
