"""「衣食住行」素材层离线回归自检 (2026-09)。

覆盖: 数据表 schema/覆盖审计 + 四闸过滤 (科技/州级信号/篮内商品/自给层) +
档位与地域差异 + 数量归段合流 + 确定性。

用法: python tools/test_life_flavor.py
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

import journal  # noqa: E402

PASS = 0
FAIL = 0
SLOTS = ("wear", "feet", "warm", "dwelling", "heat", "light", "furnish",
         "near", "far")
FIELDS = {"d", "b", "w", "tier", "tier_max", "season", "tech", "requires",
          "good", "self", "note"}
SEASONS = {"*", "winter", "spring", "summer", "autumn"}
YEAR_RE = re.compile(r"(18|19|20)\d{2}")


def check(name, got, want):
    global PASS, FAIL
    ok = got == want
    if ok:
        PASS += 1
    else:
        FAIL += 1
    print(f"[{'OK ' if ok else 'FAIL'}] {name}"
          + ("" if ok else f"\n        got={got!r}\n        want={want!r}"))


def _items(v):
    if v is None:
        return []
    return list(v) if isinstance(v, (list, tuple)) else [v]


def _audit_table():
    """数据表 schema 与覆盖审计 (与渲染层同一份 data/life_cuisine.json)。"""
    path = os.path.join(journal.SCRIPT_DIR, "data", "life_cuisine.json")
    d = json.load(open(path, encoding="utf-8"))
    techs = set((d.get("_meta", {}).get("tech_notes") or {}).keys())
    signals = set(d.get("_meta", {}).get("signals") or {})
    good_ok = set(journal._LIFE_GOODS_CATEGORY) | {
        "wood", "coal", "oil", "electricity", "livestock", "food", "fish"}
    errs = []
    n = 0
    for zid, z in (d.get("zones") or {}).items():
        for slot in SLOTS:
            arr = z.get(slot) or []
            if not arr:
                errs.append(f"zones.{zid}.{slot} 空槽位")
            for i, e in enumerate(arr):
                n += 1
                tag = f"zones.{zid}.{slot}[{i}]"
                if set(e) - FIELDS:
                    errs.append(f"{tag} 未知字段 {sorted(set(e) - FIELDS)}")
                if not e.get("d") or YEAR_RE.search(str(e.get("d"))):
                    errs.append(f"{tag} 出文名缺失或含年份")
                for r in _items(e.get("requires")):
                    if r not in signals:
                        errs.append(f"{tag} 非法 requires {r}")
                for t in _items(e.get("tech")):
                    if t not in techs:
                        errs.append(f"{tag} 非法 tech {t}")
                for g in _items(e.get("good")):
                    if g not in good_ok:
                        errs.append(f"{tag} 非法 good {g}")
                if (e.get("season") or "*") not in SEASONS:
                    errs.append(f"{tag} 非法 season {e.get('season')}")
            if arr and not any(x.get("self") or (x.get("tier") or 1) <= 1
                               for x in arr):
                errs.append(f"zones.{zid}.{slot} 无穷户条目")
    nc = 0
    for cid, c in (d.get("cultures") or {}).items():
        if cid == "default":
            continue
        for slot, arr in (c.get("banks") or {}).items():
            if slot not in SLOTS:
                errs.append(f"cultures.{cid} 非法槽位 {slot}")
                continue
            for i, e in enumerate(arr):
                nc += 1
                if set(e) - FIELDS:
                    errs.append(f"cultures.{cid}.{slot}[{i}] 未知字段")
                if not e.get("d"):
                    errs.append(f"cultures.{cid}.{slot}[{i}] 缺 d")
    return d, errs, n, nc


def main():
    print("== 1. 数据表 schema/覆盖审计 ==")
    d, errs, nz, nc = _audit_table()
    check("data/life_cuisine.json 表审计 (0 问题)", errs[:3] or [], [])
    check("zone 条目数 > 400", nz > 400, True)
    check("culture 条目数 > 800", nc > 800, True)
    check("8 个 zone 全部有编目", len(d.get("zones") or {}), 8)
    check("民系数 >= 60", len(d.get("cultures") or {}) >= 60, True)
    check("每个 zone 九槽齐备",
          all(all((z.get(s) or []) for s in SLOTS)
              for z in (d.get("zones") or {}).values()), True)

    print("\n== 2. 开关与可用性 ==")
    check("_life_flavor_on() 默认可用", journal._life_flavor_on(), True)
    check("无篮子商品返回空 (与食物管线同口径)",
          journal._living_flavor_lines([]), [])

    print("\n== 3. 四闸过滤 (科技/信号/篮内/自给层) ==")
    light_pool_tech = journal._life_pool(
        d["zones"]["generic_temperate"], {}, "light", {
            "tier": 3, "season": "winter", "tech": {"electrical_generation"},
            "have": {"electricity"}, "signals": {"urban"}, "self_layer": True,
            "avoid": []})
    check("电灯在有 tech+good+urban 时入池",
          any("电灯" in e["d"] for e in light_pool_tech), True)
    light_pool_no_tech = journal._life_pool(
        d["zones"]["generic_temperate"], {}, "light", {
            "tier": 3, "season": "winter", "tech": set(),
            "have": {"electricity"}, "signals": {"urban"}, "self_layer": True,
            "avoid": []})
    check("电灯在无科技时被拦下",
          any("电灯" in e["d"] for e in light_pool_no_tech), False)
    light_no_good = journal._life_pool(
        d["zones"]["generic_temperate"], {}, "light", {
            "tier": 3, "season": "winter", "tech": {"electrical_generation"},
            "have": set(), "signals": {"urban"}, "self_layer": True,
            "avoid": []})
    check("电灯在篮内无 electricity 时被拦下",
          any("电灯" in e["d"] for e in light_no_good), False)
    warm_off = journal._life_pool(
        d["zones"]["generic_temperate"], {}, "wear", {
            "tier": 1, "season": "winter", "tech": set(), "have": set(),
            "signals": set(), "self_layer": False, "avoid": []})
    check("关自给层后穷户自织衣不入池",
          any(e.get("self") for e in warm_off), False)
    feet_t4 = journal._life_pool(
        d["zones"]["generic_temperate"], {}, "feet", {
            "tier": 4, "season": "summer", "tech": set(), "have": set(),
            "signals": set(), "self_layer": True, "avoid": []})
    check("富户不出现赤脚 (tier_max 生效)",
          any("赤脚" in e["d"] for e in feet_t4), False)

    print("\n== 4. 科技门槛单元判定 ==")
    check("无 tech 字段即放行", journal._life_tech_ok(None, set()), True)
    check("科技缺一即拦",
          journal._life_tech_ok(["railways", "electric_railway"],
                                {"railways"}), False)
    check("科技全含即放行",
          journal._life_tech_ok(["railways"], {"railways", "x"}), True)
    check("无科技数据时门控条目拦下",
          journal._life_tech_ok("railways", None), False)

    print("\n== 5. 州级信号 ==")
    sig_steppe = journal._life_state_signals(
        {"state": {"traits": ["state_trait_western_steppe"],
                   "farms": ["livestock"], "subsistence": "pasture",
                   "fish": False, "lat_band": "temperate"}},
        {"road_key": "road_trail", "rail_key": None, "urban_lv": 0,
         "tram": False})
    check("草原州: 有牧无林无铁路",
          (sorted(sig_steppe & {"pasture", "livestock", "timber", "rail",
                                "urban"})), ["livestock", "pasture"])
    sig_city = journal._life_state_signals(
        {"state": {"traits": ["state_trait_natural_harbors",
                              "state_trait_rhine_river"],
                   "farms": ["wheat", "cotton"], "lat_band": "temperate"}},
        {"road_key": "road_turnpike", "rail_key": "rail_steam", "urban_lv": 12,
         "tram": True})
    check("都会州: 港/河/棉/大道/铁路/都会全开",
          sorted(sig_city & {"harbor", "river", "cotton", "road_big", "rail",
                             "city"}) == ["city", "cotton", "harbor", "rail",
                                          "river", "road_big"], True)

    print("\n== 6. 地域与档位差异 (端到端) ==")
    goods = [{"key": k, "name": n, "weight": 1.0}
             for k, n in (("grain", "谷物"), ("clothes", "衣物"),
                          ("fabric", "织物"), ("wood", "木材"),
                          ("furniture", "家具"), ("coal", "煤炭"),
                          ("transportation", "运力"), ("oil", "煤油"))]
    common = dict(sol=10, month=1, seed_key="t|family|X", grouped={})
    steppe = " ".join(journal._living_flavor_lines(
        goods, year=1900, religion="sunni", culture_key="kazak",
        region_key="STATE_URALSK", tech_keys={"railways", "distillation"},
        **common))
    boral = " ".join(journal._living_flavor_lines(
        goods, year=1900, religion="orthodox", culture_key="russian",
        region_key="STATE_ARKHANGELSK",
        tech_keys={"railways", "distillation"}, **common))
    japan = " ".join(journal._living_flavor_lines(
        goods, year=1900, religion="shinto", culture_key="japanese",
        region_key="STATE_KANTO",
        tech_keys={"railways", "distillation", "urbanization"}, **common))
    check("哈萨克草原样本出行/衣着非空", bool(steppe.strip()), True)
    check("三地输出互不相同", len({steppe, boral, japan}), 3)
    check("草原样本带民系专名 (皮袍/毡房一类)",
          any(t in steppe for t in ("皮袍", "毡", "马靴", "шапан", "тон")), True)
    check("日本样本带和式专名",
          any(t in japan for t in ("和服", "半纏", "下駄", "草鞋", "木屐",
                                   "羽織", "足袋")), True)
    low = " ".join(journal._living_flavor_lines(
        goods, year=1900, sol=3, month=1, seed_key="t|family|Y", grouped={},
        religion="orthodox", culture_key="russian",
        region_key="STATE_URALSK", tech_keys=set()))
    high = " ".join(journal._living_flavor_lines(
        goods, year=1900, sol=25, month=1, seed_key="t|family|Y", grouped={},
        religion="orthodox", culture_key="russian",
        region_key="STATE_URALSK", tech_keys=set()))
    check("同种子下穷户与富户衣着不同", low != high, True)

    print("\n== 7. 数量归段合流 (方案甲) ==")
    prof = {"sol": 8, "children_count": 2, "wife_works": False,
            "engel_coefficient": 60, "budget_rates": {"goods": 0.5},
            "consumption_goods": [
                {"key": "grain", "name": "谷物", "weight": 1.0, "dev_pct": 0.0},
                {"key": "clothes", "name": "衣物", "weight": 0.8, "dev_pct": 0.0},
                {"key": "furniture", "name": "家具", "weight": 0.6, "dev_pct": 0.0},
                {"key": "transportation", "name": "运力", "weight": 0.4,
                 "dev_pct": 0.0}]}
    plain = journal._consumption_breakdown_lines(prof, "里拉", 300.0)
    check("旧口径仍出平铺数量行",
          any("主要消费商品月消费" in ln for ln in plain), True)
    gq = {}
    grouped = journal._consumption_breakdown_lines(prof, "里拉", 300.0,
                                                   regroup=True, grouped_out=gq)
    check("归段后只出金额行", len(grouped), 1)
    check("归段结果无平铺数量行",
          any("主要消费商品月消费" in ln for ln in grouped), False)
    check("品类分组含 wear/home/travel/food",
          all(k in gq for k in ("wear", "home", "travel", "food")), True)
    check("衣物数字归 wear",
          any("衣物" in t for t in gq.get("wear") or []), True)
    check("运力数字归 travel",
          any("运力" in t for t in gq.get("travel") or []), True)
    lines = journal._living_flavor_lines(
        prof["consumption_goods"], year=1900, sol=8, month=1,
        seed_key="t|family|Z", religion="orthodox", culture_key="russian",
        region_key="STATE_URALSK", tech_keys=set(), grouped=gq)
    joined = "\n".join(lines)
    check("数字并入品类行 (衣着行含该品类数量)",
          any(ln.startswith("- 衣着：") and "衣物" in ln for ln in lines), True)
    check("四行结构 (衣着/饭食/居所/出行)",
          all(f"- {k}：" in joined for k in ("衣着", "饭食", "居所", "出行")),
          True)
    with_fuel = [dict(g) for g in prof["consumption_goods"]]
    with_fuel.append({"key": "wood", "name": "木材", "weight": 0.9,
                      "dev_pct": 0.0})
    check("篮内有燃料时另出灶火行",
          any(ln.startswith("- 灶火：") for ln in
              journal._living_flavor_lines(
                  with_fuel, year=1900, sol=8, month=1,
                  seed_key="t|family|Z", religion="orthodox",
                  culture_key="russian", region_key="STATE_URALSK",
                  tech_keys=set(), grouped={})), True)

    print("\n== 8. 确定性 ==")
    a = journal._living_flavor_lines(goods, year=1900, sol=10, month=1,
                                     seed_key="t|family|D", grouped={},
                                     religion="sunni", culture_key="kazak",
                                     region_key="STATE_URALSK",
                                     tech_keys={"railways"})
    b = journal._living_flavor_lines(goods, year=1900, sol=10, month=1,
                                     seed_key="t|family|D", grouped={},
                                     religion="sunni", culture_key="kazak",
                                     region_key="STATE_URALSK",
                                     tech_keys={"railways"})
    check("同种子两次逐字节一致", a, b)

    print(f"\n结果: {PASS} 通过, {FAIL} 失败")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
