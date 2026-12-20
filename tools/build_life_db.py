#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""衣食住行素材库分片拆分与合并编译器。

用法:
  python -X utf8 tools/build_life_db.py --split   # 一次性将 data/life_cuisine.json 拆到 data/life_src/
  python -X utf8 tools/build_life_db.py           # 校验并合并 data/life_src/*.json → data/life_cuisine.json
"""
import argparse
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

SRC_DIR = os.path.join(ROOT, "data", "life_src")
OUT_PATH = os.path.join(ROOT, "data", "life_cuisine.json")
CRISIS_SRC_PATH = os.path.join(SRC_DIR, "crisis_life.json")
CRISIS_OUT_PATH = os.path.join(ROOT, "data", "life_crisis.json")

SLOTS = ("wear", "feet", "warm", "dwelling", "heat", "light", "furnish", "near", "far")
ALLOWED_FIELDS = {
    "d", "b", "w", "tier", "tier_max", "season", "tech",
    "requires", "forbids", "good", "good_any", "self", "note",
}
SEASONS = {"*", "winter", "spring", "summer", "autumn"}
YEAR_RE = re.compile(r"(18|19|20)\d{2}")

ZONES_TEMPERATE_BOREAL = {"generic_temperate", "generic_boreal", "volga_rye_wheat"}

EUROPE_CULTURES = {
    "default", "british", "french", "north_german", "south_german", "russian",
    "spanish", "portuguese", "south_italian", "north_italian", "dutch", "flemish",
    "wallonian", "danish", "swedish", "norwegian", "finnish", "karelian", "sami",
    "polish", "ukrainian", "greek", "irish", "scottish", "francoprovencal",
    "occitan", "corsican", "slovene", "albanian", "bosniak", "czech", "slovak",
    "hungarian", "romanian", "serb", "croat", "bulgarian", "swiss", "catalan",
    "basque", "galician", "belarusian", "lithuanian", "latvian", "estonian",
    "icelandic", "maltese", "breton", "welsh",
}

ASIA_MENA_CULTURES = {
    "han", "yue", "hakka", "manchu", "japanese", "korean", "vietnamese",
    "thai", "khmer", "burmese", "malay", "filipino", "tibetan", "mongol",
    "buryat", "kalmyk", "yakut", "kazak", "uzbek", "tatar", "turkish",
    "kurdish", "persian", "pashtun", "arabic", "bedouin", "misri", "maghrebi",
    "berber", "georgian", "teda", "bengali", "rajput", "tamil", "sinhala",
    "marathi", "punjabi", "gujarati", "avadh", "bihari", "assamese", "odia",
    "kannada", "telegu", "malayalam", "baluchi", "tajik", "turkmen", "kyrgyz",
    "uyghur", "azerbaijani", "armenian", "circassian", "mashriqi", "yemenite",
    "javanese", "sumatran", "bornean", "moluccan",
}

EXTRA_SIGNALS = {
    "rural": "非城镇州 (urban_lv < 5)",
    "tram": "州内已设公共马车/有轨电车",
    "rail_electric": "州内已通电气化铁路",
    "elec_grid": "电网可用 (已研发发电且城镇/电铁/篮含电力)",
    "modern_era": "现代工业时代 (钢架建筑/发电/内燃机至少研发其二)",
    "devastated": "州荒废度超过 25 (devastation > 25): 战乱/焦土/废墟状态",
    "devastated_heavy": "州荒废度达 50 以上 (devastation >= 50): 近乎废墟重度荒废",
    "food_starving": "人群处于饥饿状态 (starvation / severe_starvation)",
    "food_severe_starvation": "人群处于最严重饥饿状态 (severe_starvation)",
}

EXTRA_TECH_NOTES = {
    "steel_frame_buildings": "钢架建筑（现代电梯公寓与高层商厦）",
    "electrical_generation": "发电（城市电网与白炽电灯）",
    "combustion_engine": "内燃机（汽车与现代公路客运）",
    "telephone": "电话（家用座机与商行直拨）",
    "radio": "无线电（家用收音机）",
    "electric_railway": "电气化铁路（电车与电气干线）",
    "modern_sewerage": "现代下水道（自来水与卫生间）",
    "urban_planning": "城市规划（近代宽阔林荫道与公寓街区）",
    "urbanization": "城市化（城镇砖石排屋与煤气街灯）",
    "railways": "铁路（蒸汽干线客运）",
    "sewing_machine": "缝纫机（机制成衣与细密针脚）",
    "rubber_mastication": "橡胶硫化（胶底鞋与防水雨衣）",
    "aniline": "苯胺染料（色泽鲜亮的机制花布与呢料）",
    "military_aviation": "航空技术（民航定期客运与洲际航线）",
    "zeppelins": "飞艇技术（硬式客运飞艇远洋与洲际航线）",
}


def _items(v):
    if v is None:
        return []
    return list(v) if isinstance(v, (list, tuple)) else [v]


def split_db():
    os.makedirs(SRC_DIR, exist_ok=True)
    with open(OUT_PATH, encoding="utf-8") as fp:
        db = json.load(fp)

    meta = dict(db.get("_meta") or {})
    sigs = dict(meta.get("signals") or {})
    for k, v in EXTRA_SIGNALS.items():
        sigs.setdefault(k, v)
    meta["signals"] = sigs
    tnotes = dict(meta.get("tech_notes") or {})
    for k, v in EXTRA_TECH_NOTES.items():
        tnotes.setdefault(k, v)
    meta["tech_notes"] = tnotes

    meta_obj = {"_meta": meta, "slots": db.get("slots") or {}}
    z_tb, z_ta = {}, {}
    for zid, z in (db.get("zones") or {}).items():
        if zid in ZONES_TEMPERATE_BOREAL:
            z_tb[zid] = z
        else:
            z_ta[zid] = z

    c_eu, c_am, c_aa = {}, {}, {}
    for cid, c in (db.get("cultures") or {}).items():
        if cid in EUROPE_CULTURES:
            c_eu[cid] = c
        elif cid in ASIA_MENA_CULTURES:
            c_am[cid] = c
        else:
            c_aa[cid] = c

    outputs = {
        "_meta.json": meta_obj,
        "zones_temperate_boreal.json": {"zones": z_tb},
        "zones_tropical_arid.json": {"zones": z_ta},
        "cultures_europe.json": {"cultures": c_eu},
        "cultures_asia_mena.json": {"cultures": c_am},
        "cultures_americas_africa.json": {"cultures": c_aa},
    }
    for fn, obj in outputs.items():
        p = os.path.join(SRC_DIR, fn)
        with open(p, "w", encoding="utf-8") as fp:
            json.dump(obj, fp, ensure_ascii=False, indent=2)
            fp.write("\n")
        print(f"wrote {fn} ({os.path.getsize(p):,} bytes)")
    print(f"Split complete: {len(z_tb)}+{len(z_ta)} zones, "
          f"{len(c_eu)}+{len(c_am)}+{len(c_aa)} cultures.")


def validate_entry(tag, e, signals, techs, good_ok):
    errs = []
    if not isinstance(e, dict):
        return [f"{tag}: 条目非 dict"]
    unknown = set(e) - ALLOWED_FIELDS
    if unknown:
        errs.append(f"{tag}: 未知字段 {sorted(unknown)}")
    d = e.get("d")
    if not d or not isinstance(d, str):
        errs.append(f"{tag}: 缺 d")
    elif YEAR_RE.search(d):
        errs.append(f"{tag}: d 含四位年份 ({d})")
    t = e.get("tier")
    if t is not None and (not isinstance(t, int) or not (1 <= t <= 6)):
        errs.append(f"{tag}: 非法 tier={t}")
    tm = e.get("tier_max")
    if tm is not None:
        if not isinstance(tm, int) or not (1 <= tm <= 6):
            errs.append(f"{tag}: 非法 tier_max={tm}")
        elif t is not None and tm < t:
            errs.append(f"{tag}: tier_max({tm}) < tier({t})")
    if (e.get("season") or "*") not in SEASONS:
        errs.append(f"{tag}: 非法 season={e.get('season')}")
    for r in _items(e.get("requires")):
        if r not in signals:
            errs.append(f"{tag}: 非法 requires={r}")
    for f in _items(e.get("forbids")):
        if f not in signals:
            errs.append(f"{tag}: 非法 forbids={f}")
    for tk in _items(e.get("tech")):
        if tk not in techs:
            errs.append(f"{tag}: 非法 tech={tk}")
    for g in _items(e.get("good")) + _items(e.get("good_any")):
        if g not in good_ok:
            errs.append(f"{tag}: 非法 good={g}")
    return errs


def build_db():
    import journal
    meta_path = os.path.join(SRC_DIR, "_meta.json")
    with open(meta_path, encoding="utf-8") as fp:
        meta_doc = json.load(fp)
    meta = meta_doc.get("_meta") or {}
    slots = meta_doc.get("slots") or {}
    signals = set((meta.get("signals") or {}).keys())
    techs = set((meta.get("tech_notes") or {}).keys())
    good_ok = set(journal._LIFE_GOODS_CATEGORY) | {
        "wood", "coal", "oil", "electricity", "livestock", "food", "fish",
        "grain", "meat", "groceries", "fruit", "tea", "coffee", "wine", "liquor",
    }

    zones = {}
    cultures = {}
    errs = []
    for fn in sorted(os.listdir(SRC_DIR)):
        if not fn.endswith(".json") or fn in ("_meta.json", "crisis_life.json"):
            continue
        p = os.path.join(SRC_DIR, fn)
        with open(p, encoding="utf-8") as fp:
            part = json.load(fp)
        for zid, z in (part.get("zones") or {}).items():
            if zid in zones:
                errs.append(f"重复 zone: {zid} ({fn})")
            zones[zid] = z
            for slot in SLOTS:
                arr = z.get(slot) or []
                if not arr:
                    errs.append(f"{fn}: zones.{zid}.{slot} 为空")
                for i, e in enumerate(arr):
                    errs.extend(validate_entry(f"{fn}:zones.{zid}.{slot}[{i}]", e, signals, techs, good_ok))
        for cid, c in (part.get("cultures") or {}).items():
            if cid in cultures:
                errs.append(f"重复 culture: {cid} ({fn})")
            cultures[cid] = c
            if cid == "default":
                continue
            for slot, arr in (c.get("banks") or {}).items():
                if slot not in SLOTS:
                    errs.append(f"{fn}: cultures.{cid} 非法槽位 {slot}")
                    continue
                for i, e in enumerate(arr):
                    errs.extend(validate_entry(f"{fn}:cultures.{cid}.{slot}[{i}]", e, signals, techs, good_ok))

    if errs:
        print(f"构建失败，共 {len(errs)} 项校验错误:")
        for e in errs[:40]:
            print("  -", e)
        if len(errs) > 40:
            print(f"  ... 其余 {len(errs) - 40} 项省略")
        return 1

    merged = {
        "_meta": meta,
        "slots": slots,
        "zones": {k: zones[k] for k in sorted(zones)},
        "cultures": {k: cultures[k] for k in sorted(cultures)},
    }
    with open(OUT_PATH, "w", encoding="utf-8") as fp:
        json.dump(merged, fp, ensure_ascii=False, indent=2)
        fp.write("\n")
    z_cnt = sum(len(z.get(s) or []) for z in zones.values() for s in SLOTS)
    c_cnt = sum(len(arr) for cid, c in cultures.items() if cid != "default"
                for arr in (c.get("banks") or {}).values())
    print(f"Build OK → {OUT_PATH} ({os.path.getsize(OUT_PATH):,} bytes): "
          f"{len(zones)} zones ({z_cnt} entries), {len(cultures)} cultures ({c_cnt} entries).")

    # 同步校验并输出荒废期衣住行危机库 (crisis_life.json → data/life_crisis.json)
    if os.path.isfile(CRISIS_SRC_PATH):
        with open(CRISIS_SRC_PATH, encoding="utf-8") as fp:
            csrc = json.load(fp)
        cerrs = []
        c_cnt_tot = 0
        gen = csrc.get("generic") or {}
        for slot in SLOTS:
            arr = gen.get(slot) or []
            if not arr:
                cerrs.append(f"crisis_life.json: generic.{slot} 为空")
            for i, e in enumerate(arr):
                c_cnt_tot += 1
                cerrs.extend(validate_entry(f"crisis_life.json:generic.{slot}[{i}]", e, signals, techs, good_ok))
                # 额外检查: T4+ 富户危机条目不得含赤贫禁用词
                d_txt = str((e or {}).get("d") or "")
                if (e.get("tier") or 1) >= 4:
                    for bad in journal._LIFE_HIGH_TIER_FORBID:
                        if bad in d_txt:
                            cerrs.append(f"crisis_life.json:generic.{slot}[{i}]: T4+含高档禁用词 {bad}")
                # 额外检查: 名词短语若含逗号但未带完整小句谓语会裸出，提示作者核查
                if slot in journal._LIFE_SLOT_TAILS and ("，" in d_txt or "," in d_txt):
                    if not (d_txt.startswith(journal._LIFE_CLAUSE_HEADS)
                            or d_txt.startswith(journal._LIFE_PRED_HEADS)
                            or any(m in d_txt for m in journal._LIFE_CLAUSE_MARKERS)
                            or any(v in d_txt for v in ("住在", "挤在", "借宿", "躲进", "退守", "退居", "缩居", "栖身",
                                                        "拆了", "封死", "点起", "摸黑", "断绝", "断电", "断供",
                                                        "坍塌", "崩塌", "掀去", "掀翻", "掀毁", "尽毁", "尽碎",
                                                        "早已", "轮换", "典当", "堆着", "满是", "留作", "停业",
                                                        "停摆", "震碎", "灌屋", "并进", "封住", "披着", "裹在",
                                                        "添穿", "绑在", "穿着", "绝不", "赶回", "落栓",
                                                        "缝补", "全靠", "仅靠", "取暖", "视物", "煨火", "烧火"))):
                        cerrs.append(f"crisis_life.json:generic.{slot}[{i}]: 含逗号但疑似缺少谓语 ({d_txt})")
        for zid, zb in (csrc.get("zones") or {}).items():
            for slot, arr in (zb or {}).items():
                if slot not in SLOTS:
                    cerrs.append(f"crisis_life.json: zones.{zid} 非法槽位 {slot}")
                    continue
                for i, e in enumerate(arr):
                    c_cnt_tot += 1
                    cerrs.extend(validate_entry(f"crisis_life.json:zones.{zid}.{slot}[{i}]", e, signals, techs, good_ok))
                    d_txt = str((e or {}).get("d") or "")
                    if (e.get("tier") or 1) >= 4:
                        for bad in journal._LIFE_HIGH_TIER_FORBID:
                            if bad in d_txt:
                                cerrs.append(f"crisis_life.json:zones.{zid}.{slot}[{i}]: T4+含高档禁用词 {bad}")
        if cerrs:
            print(f"危机衣住行库构建失败，共 {len(cerrs)} 项错误:")
            for e in cerrs[:30]:
                print("  -", e)
            return 1
        with open(CRISIS_OUT_PATH, "w", encoding="utf-8") as fp:
            json.dump(csrc, fp, ensure_ascii=False, indent=2)
            fp.write("\n")
        print(f"Build OK → {CRISIS_OUT_PATH} ({os.path.getsize(CRISIS_OUT_PATH):,} bytes): "
              f"generic + {len(csrc.get('zones') or {})} zones ({c_cnt_tot} crisis entries).")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", action="store_true", help="将现有 data/life_cuisine.json 拆到 data/life_src/")
    args = ap.parse_args()
    if args.split:
        split_db()
        return 0
    return build_db()


if __name__ == "__main__":
    sys.exit(main())
