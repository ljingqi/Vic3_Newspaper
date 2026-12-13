#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""合并 data/food_src/heritages_*.json -> data/food_heritages.json 并执行静态与蒙特卡洛审计。

用法:
  python -X utf8 tools/build_food_heritages.py
"""
import glob
import json
import os
import random
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

import journal  # noqa: E402
from tools.audit_life_db import audit_shard  # noqa: E402

SRC_DIR = os.path.join(ROOT, "data", "food_src")
OUT_PATH = os.path.join(ROOT, "data", "food_heritages.json")
TRAITS_PATH = os.path.join(ROOT, "data", "culture_traits.json")
FOOD_SLOTS = ("grain", "meat", "fish", "veg", "fruit", "dairy", "tea", "drink_fest")


def build():
    shards = sorted(glob.glob(os.path.join(SRC_DIR, "heritages_*.json")))
    if not shards:
        print(f"No shard files found in {SRC_DIR}")
        return 1

    merged = {}
    dup_keys = []
    for sp in shards:
        errs, warns = audit_shard(sp)
        print(f"Shard {os.path.basename(sp)}: {len(errs)} errors, {len(warns)} warnings")
        for e in errs[:20]:
            print("  ERR ", e)
        if errs:
            return 1
        with open(sp, encoding="utf-8") as fp:
            doc = json.load(fp)
        hmap = doc.get("heritages") or {}
        for hk, hv in hmap.items():
            if hk in merged:
                dup_keys.append((hk, os.path.basename(sp)))
            merged[hk] = hv

    if dup_keys:
        print("Duplicate heritage keys:", dup_keys)
        return 1

    # Check coverage against data/culture_traits.json (all active real-world heritages)
    with open(TRAITS_PATH, encoding="utf-8") as fp:
        ct = json.load(fp)
    active_h = sorted({
        v["heritage"] for v in (ct.get("cultures") or {}).values()
        if isinstance(v, dict) and v.get("heritage") and v["heritage"] != "heritage_promethean"
    })
    missing = [h for h in active_h if h not in merged]
    if missing:
        print(f"Missing {len(missing)} heritages: {missing}")
        return 1

    # Count entries and check slot health
    total_entries = 0
    slot_issues = []
    for hk, hv in sorted(merged.items()):
        banks = hv.get("banks") or {}
        dairy_ok = hv.get("dairy_ok", True)
        for s in FOOD_SLOTS:
            arr = banks.get(s) or []
            total_entries += len(arr)
            if not arr and not (s == "dairy" and not dairy_ok):
                slot_issues.append(f"{hk}.{s}: empty")
    if slot_issues:
        print(f"Empty slot issues ({len(slot_issues)}):", slot_issues[:20])

    out_doc = {
        "schema": 1,
        "note": "Victoria 3 文化遗产共享菜品池 (heritage_*); 由 tools/build_food_heritages.py 合并生成",
        "heritages": dict(sorted(merged.items())),
    }
    with open(OUT_PATH, "w", encoding="utf-8") as fp:
        json.dump(out_doc, fp, ensure_ascii=False, indent=2)

    e_out, w_out = audit_shard(OUT_PATH)
    print(f"Merged {len(merged)} heritages ({total_entries} dishes) -> {OUT_PATH}")
    print(f"Final static audit: {len(e_out)} errors, {len(w_out)} warnings")
    if e_out:
        for e in e_out[:30]:
            print("  ERR ", e)
        return 1

    # Monte Carlo probe: every active heritage x 6 tiers x 4 seasons = 2,400 samples
    journal._FOOD_JSON_CACHE = None
    journal._CULTURE_TRAITS_JSON_CACHE = None
    rep_culture = {}
    for ck, rec in (ct.get("cultures") or {}).items():
        h = rec.get("heritage")
        if h and h not in rep_culture:
            rep_culture[h] = ck

    sample_goods = [
        {"key": k, "name": k, "weight": 0.15}
        for k in ("grain", "meat", "fish", "groceries", "fruit", "tea", "wine", "liquor", "sugar")
    ]
    empty_food = 0
    total_samples = 0
    for h in active_h:
        ck = rep_culture[h]
        for sol in (4, 8, 12, 17, 22, 32):
            for month in (1, 4, 7, 10):
                total_samples += 1
                lines = journal._food_flavor_lines(
                    sample_goods, year=1875, religion="catholic",
                    seed_key=f"mc|{h}|{sol}|{month}", sol=sol,
                    culture_key=ck, region_key="STATE_ILE_DE_FRANCE", month=month,
                )
                if not any(ln.startswith("- 饭食：") for ln in (lines or [])):
                    empty_food += 1
    print(f"Monte Carlo probe: {total_samples} samples, empty_food={empty_food}")
    return 0 if empty_food == 0 else 1


if __name__ == "__main__":
    sys.exit(build())
