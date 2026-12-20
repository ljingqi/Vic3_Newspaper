#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""粮食危机求生食物库校验与编译器。

用法:
  python -X utf8 tools/build_food_crisis.py   # 校验 data/food_src/crisis_food.json → data/food_crisis.json
"""
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

SRC_PATH = os.path.join(ROOT, "data", "food_src", "crisis_food.json")
OUT_PATH = os.path.join(ROOT, "data", "food_crisis.json")
META_PATH = os.path.join(ROOT, "data", "life_src", "_meta.json")

ALLOWED_FIELDS = {
    "d", "b", "w", "tier", "tier_max", "season", "tech",
    "requires", "forbids", "good", "good_any", "ban", "note",
}
LEVEL_SLOTS = {
    "starvation": ("staple", "forage", "protein"),
    "severe_starvation": ("staple", "protein"),
    "extreme": ("taboo",),
}
SEASONS = {"*", "winter", "spring", "summer", "autumn"}
BANS = {"pork", "beef", "alcohol"}
YEAR_RE = re.compile(r"(18|19|20)\d{2}")
# 宗教高危词检查: 危机食物库里的皮革/骨胶/通用肉食严禁夹带牛/猪/酒字眼
FORBIDDEN_BEEF_PORK = ("牛肉", "牛骨", "牛皮", "猪肉", "猪皮", "猪油", "白酒", "烈酒", "葡萄酒")


def _items(v):
    if v is None:
        return []
    return list(v) if isinstance(v, (list, tuple)) else [v]


def build_food_crisis():
    with open(SRC_PATH, encoding="utf-8") as fp:
        src = json.load(fp)
    with open(META_PATH, encoding="utf-8") as fp:
        life_meta = (json.load(fp).get("_meta") or {})
    signals = set((life_meta.get("signals") or {}).keys())
    techs = set((life_meta.get("tech_notes") or {}).keys())

    groups = src.get("groups") or {}
    meta = src.get("_meta") or {}
    aliases = meta.get("zone_aliases") or {}
    errs = []
    total = 0

    for gname, gobj in groups.items():
        for lv, req_slots in LEVEL_SLOTS.items():
            lv_obj = gobj.get(lv)
            if not isinstance(lv_obj, dict):
                errs.append(f"groups.{gname}: 缺 level {lv}")
                continue
            for slot in req_slots:
                arr = lv_obj.get(slot)
                if not isinstance(arr, list) or not arr:
                    errs.append(f"groups.{gname}.{lv}.{slot}: 为空")
                    continue
                for i, e in enumerate(arr):
                    tag = f"groups.{gname}.{lv}.{slot}[{i}]"
                    if not isinstance(e, dict):
                        errs.append(f"{tag}: 非 dict")
                        continue
                    unk = set(e) - ALLOWED_FIELDS
                    if unk:
                        errs.append(f"{tag}: 未知字段 {sorted(unk)}")
                    d = e.get("d")
                    if not d or not isinstance(d, str):
                        errs.append(f"{tag}: 缺 d")
                        continue
                    total += 1
                    if YEAR_RE.search(d):
                        errs.append(f"{tag}: 含四位年份 ({d})")
                    if (e.get("season") or "*") not in SEASONS:
                        errs.append(f"{tag}: 非法 season={e.get('season')}")
                    t = e.get("tier")
                    tm = e.get("tier_max")
                    if t is not None and (not isinstance(t, int) or not (1 <= t <= 6)):
                        errs.append(f"{tag}: 非法 tier={t}")
                    if tm is not None and (not isinstance(tm, int) or not (1 <= tm <= 6)):
                        errs.append(f"{tag}: 非法 tier_max={tm}")
                    if t is not None and tm is not None and tm < t:
                        errs.append(f"{tag}: tier_max < tier")
                    ban = e.get("ban")
                    if ban is not None and ban not in BANS:
                        errs.append(f"{tag}: 非法 ban={ban}")
                    reqs = _items(e.get("requires"))
                    for r in reqs:
                        if r not in signals:
                            errs.append(f"{tag}: 非法 requires={r}")
                    for f in _items(e.get("forbids")):
                        if f not in signals:
                            errs.append(f"{tag}: 非法 forbids={f}")
                    tks = _items(e.get("tech"))
                    for tk in tks:
                        if tk not in techs:
                            errs.append(f"{tag}: 非法 tech={tk}")
                    # 史实安全闸校验
                    if "动物园" in d:
                        if "city" not in reqs or "urbanization" not in tks:
                            errs.append(f"{tag}: 动物园条目须同时要求 city 与 urbanization ({d})")
                    if "壁纸" in d or "浆糊" in d:
                        if "urban" not in reqs or "urbanization" not in tks:
                            errs.append(f"{tag}: 壁纸/浆糊条目须同时要求 urban 与 urbanization ({d})")
                    if any(tok in d for tok in FORBIDDEN_BEEF_PORK) and not ban:
                        errs.append(f"{tag}: 含宗教忌口词却未标 ban ({d})")

    if errs:
        print(f"构建失败，共 {len(errs)} 项错误:")
        for e in errs[:40]:
            print("  -", e)
        return 1

    # 展开到 11 个标准 zone + _universal，供运行时 O(1) 查表
    zones_out = {}
    for gname, gobj in groups.items():
        if gname == "_universal":
            continue
        zones_out[gname] = gobj
    for zid, target in aliases.items():
        if target not in groups:
            print(f"构建失败: zone_aliases.{zid} 指向不存在的组 {target}")
            return 1
        zones_out[zid] = groups[target]

    out = {
        "_meta": meta,
        "universal": groups.get("_universal") or {},
        "zones": {k: zones_out[k] for k in sorted(zones_out)},
    }
    with open(OUT_PATH, "w", encoding="utf-8") as fp:
        json.dump(out, fp, ensure_ascii=False, indent=2)
        fp.write("\n")
    print(f"Build OK → {OUT_PATH} ({os.path.getsize(OUT_PATH):,} bytes): "
          f"{len(groups)} groups ({total} unique entries), {len(zones_out)} zone keys.")
    return 0


if __name__ == "__main__":
    sys.exit(build_food_crisis())
