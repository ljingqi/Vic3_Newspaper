#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""衣食住行素材库自动化门禁与万次蒙特卡洛压力审计。

用法:
  python -X utf8 tools/audit_life_db.py --shard data/life_src/zones_temperate_boreal.json
  python -X utf8 tools/audit_life_db.py --shard data/food_cuisine.json
  python -X utf8 tools/audit_life_db.py            # 全量静态审计 + R1..R5 万次抽样
"""
import argparse
import json
import os
import random
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

import journal  # noqa: E402
from tools.build_life_db import (  # noqa: E402
    SLOTS, YEAR_RE, SRC_DIR, validate_entry, _items,
)

# 严禁进入中高档 (tier >= 3 / SoL >= 14) 的赤贫词根
POVERTY_RE = re.compile(
    r"泥屋|泥墙|编笆抹泥|土屋|土坯|茅草|草顶|地窨子|冬窝子|草棚|竹泥|"
    r"松明|火把|赤脚|赤足|草鞋|旧木箱|条凳木床|打短工|乞讨|拾荒"
)
# 过渡期低中档词根 (允许 tier_max <= 3, 不得无上限)
LOW_TRANS_RE = re.compile(r"统舱|牛车|牵驴|赶驴|驮菜|棚屋|木板棚|大杂院|半地下室|粗麻|补丁")
# 乡村农舍词根: 必须带 forbids: ["city"]
RURAL_HUT_RE = re.compile(r"茅草|草顶|编笆抹泥|泥墙|泥屋|土屋|草棚|竹泥|地窨子|冬窝子|牛车下地|放牧")
# 食物赤贫词根
POVERTY_FOOD_RE = re.compile(r"粗粮粥|杂粮粥|稀粥|糠|野菜|腌萝卜|咸菜|玉米糊|黑麦粥|燕麦糊")
# 模板占位符拦截（防子代理生成未展开的槽位名/空洞形容）
PLACEHOLDER_RE = re.compile(
    r"\b(meat|veg|grain|fish|fruit|wear|feet|warm|dwelling|heat|light|furnish|near|far)\b"
    r"|高档佳肴|顶级奢华|宫廷御膳|独立发电机组"
)
# 现代交通科技门禁静态审计 (防无铁路/轮船/内燃机/航空科技时跨时代穿越)
RAIL_KW_RE = re.compile(r"火车|铁路|列车|专列|卧铺车厢")
STEAMSHIP_KW_RE = re.compile(r"邮轮|客轮|轮船|汽船")
AUTO_KW_RE = re.compile(r"内燃机汽车|汽车|轿车")
TRAM_KW_RE = re.compile(r"电车")
AIR_KW_RE = re.compile(r"飞机|客机|飞艇")
RAIL_TECHS = {"railways", "steel_railway_cars", "electric_railway"}
STEAMSHIP_TECHS = {
    "paddle_steamer", "steam_ships", "ironclads", "screw_frigate",
    "gantry_cranes", "steam_turbine",
}

# 存量高频缺失文化 (R5)
REQUIRED_CULTURES = {
    "north_italian", "south_italian", "south_german", "north_german",
    "flemish", "wallonian", "central_american", "sulista", "platinean",
    "edo", "equatorial_bantu", "tiv", "ibo", "berber", "georgian", "teda",
    "british", "french", "russian", "han", "japanese", "turkish",
}


def _load_meta():
    meta_p = os.path.join(SRC_DIR, "_meta.json")
    if os.path.exists(meta_p):
        m = json.load(open(meta_p, encoding="utf-8")).get("_meta") or {}
    else:
        m = json.load(open(os.path.join(ROOT, "data", "life_cuisine.json"), encoding="utf-8")).get("_meta") or {}
    signals = set((m.get("signals") or {}).keys())
    techs = set((m.get("tech_notes") or {}).keys())
    good_ok = set(journal._LIFE_GOODS_CATEGORY) | {
        "wood", "coal", "oil", "electricity", "livestock", "food", "fish",
        "grain", "meat", "groceries", "fruit", "tea", "coffee", "wine", "liquor",
    }
    return signals, techs, good_ok


def audit_shard(path):
    errs = []
    warns = []
    with open(path, encoding="utf-8") as fp:
        doc = json.load(fp)

    # 食物表专项审计 (支持 food_cuisine.json / food_heritages.json / food_src/heritages_*.json)
    bn = os.path.basename(path)
    is_food = (
        bn in ("food_cuisine.json", "food_heritages.json")
        or bn.startswith("heritages_")
        or (isinstance(doc.get("heritages"), dict))
        or (
            isinstance(doc.get("zones"), dict)
            and any(isinstance(v, dict) and "banks" in v for v in doc["zones"].values())
        )
    )
    if is_food:
        _VALID_BANS = {"pork", "alcohol", "beef", None, ""}
        _FOOD_SLOTS = {"grain", "meat", "fish", "veg", "fruit", "dairy", "tea", "drink_fest"}

        def _audit_food_bank_map(prefix, bank_map):
            for gid, g in (bank_map or {}).items():
                if not isinstance(g, dict) or "banks" not in g:
                    continue
                for slot, arr in (g.get("banks") or {}).items():
                    if slot not in _FOOD_SLOTS:
                        errs.append(f"food.{prefix}.{gid}: 非法槽位 {slot}")
                        continue
                    tiers_hi = 0
                    for i, e in enumerate(arr or []):
                        d = str(e.get("d") or "")
                        tag = f"food.{prefix}.{gid}.{slot}[{i}]"
                        if not d or YEAR_RE.search(d):
                            errs.append(f"{tag}: 缺 d 或含四位年份 ({d})")
                        if PLACEHOLDER_RE.search(d):
                            errs.append(f"{tag}: 含模板占位词 ({d})")
                        t = e.get("tier") or 1
                        tm = e.get("tier_max")
                        if tm is not None and tm < t:
                            errs.append(f"{tag}: tier_max({tm}) < tier({t})")
                        if POVERTY_FOOD_RE.search(d) and (tm is None or tm > 2):
                            errs.append(f"{tag}: 赤贫食物缺 tier_max<=2 ({d})")
                        ban = e.get("ban")
                        if not isinstance(ban, (str, type(None))) or ban not in _VALID_BANS:
                            errs.append(f"{tag}: 非法 ban 值 ({ban!r})")
                        if t >= 4:
                            tiers_hi += 1
                    if slot in ("grain", "meat", "veg") and tiers_hi == 0:
                        warns.append(f"food.{prefix}.{gid}.{slot}: 缺 T4+ 高档菜品")

        _audit_food_bank_map("zones", doc.get("zones"))
        _audit_food_bank_map("heritages", doc.get("heritages"))
        _audit_food_bank_map("cultures", doc.get("cultures"))
        return errs, warns

    signals, techs, good_ok = _load_meta()

    def check_entries(prefix, slot, arr, is_zone):
        covered = set()
        hi_count = 0
        for i, e in enumerate(arr):
            tag = f"{prefix}.{slot}[{i}]"
            errs.extend(validate_entry(tag, e, signals, techs, good_ok))
            d = str(e.get("d") or "")
            if PLACEHOLDER_RE.search(d):
                errs.append(f"{tag}: 含模板占位词 ({d})")
            t = e.get("tier") or 1
            tm = e.get("tier_max")
            eff_max = tm if isinstance(tm, int) else 6
            for lv in range(t, eff_max + 1):
                covered.add(lv)
            if t >= 5:
                hi_count += 1
            if POVERTY_RE.search(d):
                if tm is None or tm > 2:
                    errs.append(f"{tag}: 赤贫/泥草词条必须标 tier_max<=2 (现 {tm}): {d}")
            elif LOW_TRANS_RE.search(d):
                if tm is None or tm > 3:
                    errs.append(f"{tag}: 底层过渡词条必须标 tier_max<=3 (现 {tm}): {d}")
            if slot == "dwelling" and RURAL_HUT_RE.search(d):
                forbs = set(_items(e.get("forbids")))
                if "city" not in forbs:
                    errs.append(f"{tag}: 乡村泥草屋必须标 forbids: ['city']: {d}")
            # 现代交通科技/基建门禁硬检
            etechs = set(_items(e.get("tech")))
            ereqs = set(_items(e.get("requires")))
            egoods = set(_items(e.get("good"))) | set(_items(e.get("good_any")))
            if RAIL_KW_RE.search(d) and not (etechs & RAIL_TECHS) and not (ereqs & {"rail", "rail_electric"}):
                errs.append(f"{tag}: 铁路/火车条目缺 tech(railways)/requires(rail) 门禁: {d}")
            if STEAMSHIP_KW_RE.search(d):
                ship_ok = bool(etechs & STEAMSHIP_TECHS)
                if not ship_ok and (RAIL_KW_RE.search(d) or AUTO_KW_RE.search(d)):
                    ship_ok = bool(etechs & (RAIL_TECHS | {"combustion_engine"}))
                if not ship_ok:
                    errs.append(f"{tag}: 轮船/邮轮/汽船条目缺 paddle_steamer 等科技门禁: {d}")
            if AUTO_KW_RE.search(d) and ("combustion_engine" not in etechs) and ("automobiles" not in egoods):
                errs.append(f"{tag}: 汽车/轿车条目缺 combustion_engine/automobiles 门禁: {d}")
            if TRAM_KW_RE.search(d) and ("tram" not in ereqs) and not (etechs & {"electric_railway", "electrical_generation"}):
                errs.append(f"{tag}: 电车条目缺 tram/electric_railway 门禁: {d}")
            if AIR_KW_RE.search(d) and not (etechs & {"military_aviation", "zeppelins"}):
                errs.append(f"{tag}: 航空/飞艇条目缺 military_aviation/zeppelins 门禁: {d}")
        if is_zone:
            missing = [lv for lv in range(1, 7) if lv not in covered]
            if missing:
                errs.append(f"{prefix}.{slot}: 缺失档位覆盖 {missing}")
            if slot in ("wear", "feet", "dwelling", "light", "furnish", "near", "far") and hi_count == 0:
                errs.append(f"{prefix}.{slot}: 缺 T5/T6 专属高档条目")

    for zid, z in (doc.get("zones") or {}).items():
        for slot in SLOTS:
            arr = z.get(slot) or []
            if not arr:
                errs.append(f"zones.{zid}.{slot}: 空槽位")
            else:
                check_entries(f"zones.{zid}", slot, arr, is_zone=True)

    for cid, c in (doc.get("cultures") or {}).items():
        if cid == "default":
            continue
        for slot, arr in (c.get("banks") or {}).items():
            if slot not in SLOTS:
                errs.append(f"cultures.{cid}: 非法槽位 {slot}")
            else:
                check_entries(f"cultures.{cid}", slot, arr, is_zone=False)

    return errs, warns


def monte_carlo_audit():
    journal._LIFE_JSON_CACHE = None
    journal._FOOD_JSON_CACHE = None
    lc = journal._load_life_json()
    zones = sorted((lc.get("zones") or {}).keys())
    cultures = sorted(c for c in (lc.get("cultures") or {}) if c != "default")

    # 按 zone 找一个代表州
    fd = journal._load_food_json()
    zmap = (fd.get("zones") or {}).get("zones") or {}
    zone_rep = {}
    for rk, zid in zmap.items():
        if zid not in zone_rep:
            zone_rep[zid] = rk

    modern_techs = [
        "urbanization", "urban_planning", "railways", "electric_railway",
        "electrical_generation", "steel_frame_buildings", "combustion_engine",
        "telephone", "radio", "sewing_machine", "rubber_mastication", "aniline",
        "modern_sewerage",
    ]
    full_goods = [
        {"key": k, "name": k, "weight": 0.15}
        for k in ("grain", "meat", "fish", "groceries", "fruit", "clothes",
                  "luxury_clothes", "furniture", "luxury_furniture", "coal",
                  "oil", "electricity", "transportation", "services",
                  "automobiles", "radios", "telephones", "wine", "coffee")
    ]
    basic_goods = [
        {"key": k, "name": k, "weight": 0.3}
        for k in ("grain", "clothes", "furniture", "wood", "groceries")
    ]

    rnd = random.Random(20261204)
    results = {}

    # R1: SoL >= 14, 10,000 次抽样, 赤贫词根 0%
    r1_hits = []
    for i in range(10000):
        zid = zones[i % len(zones)]
        cid = cultures[i % len(cultures)]
        sol = rnd.choice([14.0, 16.0, 19.0, 21.0, 26.0, 32.0])
        month = rnd.choice([1, 4, 7, 10])
        sf = {"urban_lv": rnd.choice([2, 6, 12]), "road_key": "road_highway", "rail_key": "rail_steam"}
        lines = journal._living_flavor_lines(
            full_goods, year=1910, sol=sol, month=month,
            seed_key=f"r1|{i}", culture_key=cid,
            region_key=zone_rep.get(zid, "STATE_LAZIO"),
            tech_keys=modern_techs, state_facts=sf, grouped={},
        )
        txt = "\n".join(lines)
        m = POVERTY_RE.search(txt)
        if m:
            r1_hits.append((zid, cid, sol, m.group(0), txt))
    results["R1"] = (len(r1_hits) == 0, f"{len(r1_hits)}/10000 hits", r1_hits[:5])

    # R2: urban_lv >= 10 (city), 含低 SoL, 2,000 次抽样, 乡村茅草泥屋 0%
    r2_hits = []
    for i in range(2000):
        zid = zones[i % len(zones)]
        cid = cultures[i % len(cultures)]
        sol = rnd.choice([4.5, 7.0, 9.0, 12.0])
        sf = {"urban_lv": 12, "road_key": "road_highway", "rail_key": "rail_steam"}
        lines = journal._living_flavor_lines(
            basic_goods, year=1895, sol=sol, month=1,
            seed_key=f"r2|{i}", culture_key=cid,
            region_key=zone_rep.get(zid, "STATE_LAZIO"),
            tech_keys=["urbanization", "railways"], state_facts=sf, grouped={},
        )
        dwell = [l for l in lines if l.startswith("- 居所：")]
        txt = dwell[0] if dwell else ""
        m = RURAL_HUT_RE.search(txt)
        if m:
            r2_hits.append((zid, cid, sol, m.group(0), txt))
    results["R2"] = (len(r2_hits) == 0, f"{len(r2_hits)}/2000 hits", r2_hits[:5])

    # R3: SoL >= 20 + 现代科技 + 城镇, 2,000 次抽样: 现代居所 >= 95%, 电灯/煤气灯 >= 90%
    r3_modern_home = 0
    r3_modern_light = 0
    r3_bad_light = []
    r3_bad_home = []
    home_ok_re = re.compile(r"公寓|洋房|洋馆|别墅|公馆|宅邸|邸宅|石砌|砖石|小楼|花园|套间|大院|府|楼|豪宅|町家|书院|商宅|庭院")
    light_ok_re = re.compile(r"电灯|白炽|吊灯|壁灯|台灯|煤气灯|汽灯|水晶")
    for i in range(2000):
        zid = zones[i % len(zones)]
        cid = cultures[i % len(cultures)]
        sol = rnd.choice([20.5, 23.0, 26.0, 32.0])
        sf = {"urban_lv": 10, "road_key": "road_highway", "rail_key": "rail_electric", "tram": True}
        # 故意不包含 electricity 在篮子中，检验 elec_grid 信号是否生效
        g_no_elec = [g for g in full_goods if g["key"] != "electricity"]
        lines = journal._living_flavor_lines(
            g_no_elec, year=1915, sol=sol, month=7,
            seed_key=f"r3|{i}", culture_key=cid,
            region_key=zone_rep.get(zid, "STATE_LAZIO"),
            tech_keys=modern_techs, state_facts=sf, grouped={},
        )
        dwell = next((l for l in lines if l.startswith("- 居所：")), "")
        if home_ok_re.search(dwell):
            r3_modern_home += 1
        elif len(r3_bad_home) < 5:
            r3_bad_home.append((zid, cid, sol, dwell))
        if light_ok_re.search(dwell):
            r3_modern_light += 1
        elif len(r3_bad_light) < 5:
            r3_bad_light.append((zid, cid, sol, dwell))
    home_pct = r3_modern_home / 2000 * 100
    light_pct = r3_modern_light / 2000 * 100
    results["R3"] = (
        home_pct >= 95.0 and light_pct >= 90.0,
        f"home={home_pct:.1f}% (>=95%), light={light_pct:.1f}% (>=90%)",
        r3_bad_home + r3_bad_light,
    )

    # R4: 含汽车/收音机/电话时，出行绝不出现骑驴/牛车/打短工/统舱
    r4_hits = []
    r4_bad = re.compile(r"打短工|统舱|驮菜|牵驴|赶驴|牛车")
    for i in range(2000):
        zid = zones[i % len(zones)]
        cid = cultures[i % len(cultures)]
        sol = rnd.choice([15.0, 18.0, 22.0, 28.0])
        sf = {"urban_lv": 8, "road_key": "road_highway", "rail_key": "rail_steam"}
        lines = journal._living_flavor_lines(
            full_goods, year=1914, sol=sol, month=4,
            seed_key=f"r4|{i}", culture_key=cid,
            region_key=zone_rep.get(zid, "STATE_LAZIO"),
            tech_keys=modern_techs, state_facts=sf, grouped={},
        )
        txt = "\n".join(lines)
        m = r4_bad.search(txt)
        if m:
            r4_hits.append((zid, cid, sol, m.group(0), txt))
    results["R4"] = (len(r4_hits) == 0, f"{len(r4_hits)}/2000 hits", r4_hits[:5])

    # R5: 高频文化全覆盖
    missing_c = sorted(REQUIRED_CULTURES - set(cultures))
    results["R5"] = (len(missing_c) == 0, f"missing={missing_c}", [])

    # R6: 前现代零现代科技高 SoL (20-32, rail_key=None) 跨全 8 区 2,000 次抽样,
    # 现代交通 (火车/专列/邮轮/客轮/轮船/汽船/汽车/轿车/电车/飞机/飞艇) 0%
    r6_hits = []
    r6_bad = re.compile(r"火车|铁路|列车|专列|邮轮|客轮|轮船|汽船|汽车|轿车|电车|飞机|客机|飞艇")
    pre_goods = [
        {"key": k, "name": k, "weight": 0.2}
        for k in ("grain", "meat", "fish", "groceries", "tea", "clothes",
                  "luxury_clothes", "furniture", "luxury_furniture",
                  "wood", "transportation", "services")
    ]
    pre_techs = {"enclosure", "manufacturies", "steelworking", "navigation", "urbanization"}
    for i in range(2000):
        zid = zones[i % len(zones)]
        cid = cultures[i % len(cultures)]
        sol = rnd.choice([20.5, 22.0, 26.0, 32.0])
        sf = {"urban_lv": 2, "road_key": "road_highway", "rail_key": None, "tram": False}
        lines = journal._living_flavor_lines(
            pre_goods, year=1839, sol=sol, month=4,
            seed_key=f"r6|{i}", culture_key=cid,
            region_key=zone_rep.get(zid, "STATE_TOHOKU"),
            tech_keys=pre_techs, state_facts=sf, grouped={},
        )
        txt = "\n".join(lines)
        m = r6_bad.search(txt)
        if m:
            r6_hits.append((zid, cid, sol, m.group(0), txt))
    results["R6"] = (len(r6_hits) == 0, f"{len(r6_hits)}/2000 hits", r6_hits[:5])

    # R7: dev <= 25 时荒废危机衣住行词根 0% 泄露 (2,000 次)
    r7_bad = re.compile(r"弹孔|避炮火|溃兵|焦土街巷|摸黑不敢点灯|断电断气|武装马车|毁铁步行|末班轮船")
    r7_hits = []
    for i in range(2000):
        zid = zones[i % len(zones)]
        cid = cultures[i % len(cultures)]
        lines = journal._living_flavor_lines(
            basic_goods, year=1880, sol=rnd.choice([5.0, 10.0, 20.0]), month=1,
            seed_key=f"r7|{i}", culture_key=cid,
            region_key=zone_rep.get(zid, "STATE_LAZIO"),
            tech_keys=["urbanization"], state_facts={"urban_lv": 6},
            devastation=rnd.choice([0.0, 10.0, 25.0]), grouped={},
        )
        m = r7_bad.search("\n".join(lines))
        if m:
            r7_hits.append((zid, cid, m.group(0)))
    results["R7"] = (len(r7_hits) == 0, f"{len(r7_hits)}/2000 hits", r7_hits[:5])

    # R8: secured / moderate 时危机食物 0% 泄露 (2,000 次)
    r8_bad = re.compile(r"观音土|壁纸|灰鼠|动物园|饿殍|易子|菜人|煮皮带|木屑面包|树皮饼")
    r8_hits = []
    for i in range(2000):
        zid = zones[i % len(zones)]
        cid = cultures[i % len(cultures)]
        fl = journal._food_flavor_lines(
            basic_goods, year=1880, sol=rnd.choice([5.0, 8.0, 15.0]), month=1,
            seed_key=f"r8|{i}", culture_key=cid,
            region_key=zone_rep.get(zid, "STATE_LAZIO"),
            tech_keys=["urbanization"], state_facts={"urban_lv": 10},
            food_security=rnd.choice(["secured", "moderate", None]),
        )
        m = r8_bad.search("\n".join(fl))
        if m:
            r8_hits.append((zid, cid, m.group(0)))
    results["R8"] = (len(r8_hits) == 0, f"{len(r8_hits)}/2000 hits", r8_hits[:5])

    # R9: starvation (非 severe) 时同类相食 & 鼠肉/动物园/壁纸 0% 泄露 (2,000 次)
    r9_bad = re.compile(r"饿殍|易子|菜人|食人|割食|灰鼠|田鼠|沟鼠|壁纸|浆糊|动物园|观音土|煮皮带")
    r9_hits = []
    for i in range(2000):
        zid = zones[i % len(zones)]
        cid = cultures[i % len(cultures)]
        fl = journal._food_flavor_lines(
            basic_goods, year=1880, sol=rnd.choice([3.0, 6.0, 12.0]), month=1,
            seed_key=f"r9|{i}", culture_key=cid,
            region_key=zone_rep.get(zid, "STATE_LAZIO"),
            tech_keys=["urbanization"], state_facts={"urban_lv": 12},
            devastation=35.0, food_security="starvation",
        )
        m = r9_bad.search("\n".join(fl))
        if m:
            r9_hits.append((zid, cid, m.group(0)))
    results["R9"] = (len(r9_hits) == 0, f"{len(r9_hits)}/2000 hits", r9_hits[:5])

    # R10: 农村前现代 severe_starvation 零动物园/壁纸 + 宗教三闸 0% 破戒 (2,000 次)
    r10_hits = []
    for i in range(2000):
        zid = zones[i % len(zones)]
        rel = rnd.choice(["sunni", "hindu", "jewish"])
        fl = journal._food_flavor_lines(
            [{"key": "wood", "name": "木材", "weight": 1.0}],
            year=1840, sol=rnd.choice([3.0, 12.0]), month=1,
            seed_key=f"r10|{i}", religion=rel,
            region_key=zone_rep.get(zid, "STATE_HAUSALAND"),
            tech_keys=set(), state_facts={"urban_lv": 1},
            devastation=30.0, food_security="severe_starvation",
        )
        txt = "\n".join(fl)
        if "动物园" in txt or "壁纸" in txt:
            r10_hits.append((zid, rel, "zoo/wallpaper", txt))
        if rel in ("sunni", "jewish") and any(t in txt for t in ("猪肉", "猪皮", "猪油", "白酒", "烈酒", "红酒")):
            r10_hits.append((zid, rel, "pork/alcohol", txt))
        if rel == "hindu" and any(t in txt for t in ("牛肉", "牛骨", "牛皮")):
            r10_hits.append((zid, rel, "beef", txt))
    results["R10"] = (len(r10_hits) == 0, f"{len(r10_hits)}/2000 hits", r10_hits[:5])

    return results


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--shard", help="仅对单个分片文件做静态审计")
    args = ap.parse_args()

    if args.shard:
        errs, warns = audit_shard(args.shard)
        print(f"Shard audit [{args.shard}]: {len(errs)} errors, {len(warns)} warnings")
        for e in errs[:40]:
            print("  ERR ", e)
        if len(errs) > 40:
            print(f"  ... ({len(errs) - 40} more errors)")
        for w in warns[:20]:
            print("  WARN", w)
        return 1 if errs else 0

    # 全量审计
    life_p = os.path.join(ROOT, "data", "life_cuisine.json")
    food_p = os.path.join(ROOT, "data", "food_cuisine.json")
    e1, w1 = audit_shard(life_p)
    e2, w2 = audit_shard(food_p)
    print(f"Static life_cuisine.json: {len(e1)} errors, {len(w1)} warnings")
    for e in e1[:30]:
        print("  ERR ", e)
    print(f"Static food_cuisine.json: {len(e2)} errors, {len(w2)} warnings")
    for e in e2[:30]:
        print("  ERR ", e)

    mc = monte_carlo_audit()
    all_ok = (len(e1) == 0 and len(e2) == 0)
    print("\nMonte Carlo R1-R10:")
    for k in ("R1", "R2", "R3", "R4", "R5", "R6", "R7", "R8", "R9", "R10"):
        ok, summary, samples = mc[k]
        if not ok:
            all_ok = False
        print(f"  [{'PASS' if ok else 'FAIL'}] {k}: {summary}")
        for s in samples[:3]:
            print(f"         sample: {s}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
