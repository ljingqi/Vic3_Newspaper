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
          "forbids", "good", "good_any", "self", "note"}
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
                for f in _items(e.get("forbids")):
                    if f not in signals:
                        errs.append(f"{tag} 非法 forbids {f}")
                for t in _items(e.get("tech")):
                    if t not in techs:
                        errs.append(f"{tag} 非法 tech {t}")
                for g in _items(e.get("good")) + _items(e.get("good_any")):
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


def _food_zones():
    """data/food_zones.json (州 → 食物圈) 与 data/food_cuisine.json (圈池)。"""
    fd = journal._load_food_json()
    return (fd.get("zones") or {}).get("zones") or {}, fd.get("cuisine") or {}


def test_food_zones_and_diet(goods):
    """== 9. 食物圈 × 宗教忌口 (2026-09 奥斯曼帝国问题③) ==
    · 伊斯兰世界三圈已编目且州映射生效;
    · 穆斯林家庭的饭食行不含猪/燕麦与「0家」;
    · 忌口两层过滤: 数据表 ban 与关键词硬闸; 非穆斯林对照组仍可出猪肉。"""
    print("\n== 9. 食物圈 × 宗教忌口 ==")
    zm, cuisine = _food_zones()
    zones = cuisine.get("zones") or {}
    for zid in ("rumelia_anatolia", "levant_arabia", "nile_valley"):
        check(f"zone「{zid}」已编目", zid in zones, True)
    check("STATE_SKOPIA → rumelia_anatolia",
          zm.get("STATE_SKOPIA"), "rumelia_anatolia")
    check("STATE_KARS → rumelia_anatolia",
          zm.get("STATE_KARS"), "rumelia_anatolia")
    check("STATE_ALEPPO → levant_arabia",
          zm.get("STATE_ALEPPO"), "levant_arabia")
    check("STATE_LOWER_EGYPT → nile_valley",
          zm.get("STATE_LOWER_EGYPT"), "nile_valley")

    # 忌口两层: ban 字段与关键词硬闸
    check("_diet_banned: 标注 ban 的猪肉条目不放过逊尼派",
          journal._diet_banned("炖猪肉（家常荤）", "pork", "sunni"), True)
    check("_diet_banned: 未标 ban 但含「猪」也不放过 (关键词硬闸)",
          journal._diet_banned("某种猪肉菜", None, "sunni"), True)
    check("_diet_banned: 犹太教同样不放过猪肉",
          journal._diet_banned("香肠", None, "jewish"), True)
    check("_diet_banned: 印度教不放过牛肉",
          journal._diet_banned("炖牛肉（逢节待客）", None, "hindu"), True)
    check("_diet_banned: 牛奶不属牛肉忌口",
          journal._diet_banned("鲜牛奶（煮奶）", None, "hindu"), False)
    check("_diet_banned: 基督徒可用猪肉",
          journal._diet_banned("炖猪肉（家常荤）", "pork", "protestant"), False)

    # 端到端: 奥斯曼样本州 × 逊尼派, 六期种子全扫
    meat_goods = [{"key": k, "name": n, "weight": w} for k, n, w in
                  (("grain", "谷物", 1.0), ("meat", "肉类", 0.6),
                   ("fish", "鱼类", 0.4), ("groceries", "加工食品", 0.3),
                   ("fruit", "水果", 0.2), ("tea", "茶叶", 0.3),
                   ("coffee", "咖啡", 0.2), ("wood", "木材", 1.8))]
    bad = ("猪", "豕", "豚", "火腿", "培根", "腊肉", "腊肠", "香肠",
           "咸肉", "腌肉", "熏肉", "燕麦")
    seen_zones = set()
    hits = []
    for seed in ("1836|food|family|于斯屈普", "1837|food|family|东特拉基亚",
                 "1838|food|family|于斯屈普", "1839|food|family|东特拉基亚",
                 "1840|food|family|卡尔斯", "1841|food|family|东特拉基亚"):
        region = seed.rsplit("|", 1)[-1]
        rk = {"于斯屈普": "STATE_SKOPIA", "东特拉基亚": "STATE_EASTERN_THRACE",
              "卡尔斯": "STATE_KARS"}[region]
        zf = journal._food_state_facts(rk, region)
        seen_zones.add((zf or {}).get("zone"))
        lines = journal._living_flavor_lines(
            meat_goods, year=int(seed[:4]), sol=7, month=7, seed_key=seed,
            grouped={}, religion="sunni", culture_key="turkish",
            region_key=rk, region_name=region, tech_keys=set())
        for ln in lines:
            for b in bad:
                if b in ln:
                    hits.append(f"{seed}: {ln}")
    check("六期种子内 zone 全部落在新圈", seen_zones,
          {"rumelia_anatolia"})
    check("穆斯林饭食行不含猪/燕麦 (6 期 × 全行)", hits[:2] or [], [])
    lines_m = journal._living_flavor_lines(
        meat_goods, year=1841, sol=7, month=7, seed_key="1841|food|family|东特拉基亚",
        grouped={}, religion="sunni", culture_key="turkish",
        region_key="STATE_EASTERN_THRACE", region_name="东特拉基亚",
        tech_keys=set())
    joined = "\n".join(lines_m)
    check("饭食行落在安纳托利亚/奥斯曼风味新编目上",
          any(t in joined for t in ("薄麦饼", "发面饼", "圆麦面包", "碎麦饭",
                                    "抓饭", "酸麦汤", "芝麻圈", "酸面包",
                                    "羊碎肉", "烤肉", "白奶酪", "扁豆", "皮德")), True)
    # 同一张表同一篮子: 穆斯林不含猪, 基督徒含猪 (忌口只对相应宗教生效)
    gt = ((cuisine.get("zones") or {}).get("generic_temperate") or {}).get("banks") or {}
    pork_entry = next((e for e in (gt.get("meat") or [])
                       if "猪" in str(e.get("d"))), None)
    check("对照组: generic_temperate 确有猪类条目", bool(pork_entry), True)
    if pork_entry:
        check("对照组: 该猪类条目对基督徒放行",
              journal._bank_entry_ok(pork_entry, 1841, 2, "*", "protestant"), True)
        check("对照组: 该猪类条目对穆斯林拦下",
              journal._bank_entry_ok(pork_entry, 1841, 2, "*", "sunni"), False)
    lines_c = journal._living_flavor_lines(
        meat_goods, year=1841, sol=7, month=7, seed_key="1841|food|family|东特拉基亚",
        grouped={}, religion="protestant", culture_key="greek",
        region_key="STATE_EASTERN_THRACE", region_name="东特拉基亚",
        tech_keys=set())
    check("对照组: 基督徒饭食行非空 (忌口不误伤同州其他信仰)",
          bool([l for l in lines_c if l.startswith("- 饭食")]), True)


def main():
    print("== 1. 数据表 schema/覆盖审计 ==")
    d, errs, nz, nc = _audit_table()
    check("data/life_cuisine.json 表审计 (0 问题)", errs[:3] or [], [])
    check("zone 条目数 > 400", nz > 400, True)
    check("culture 条目数 > 800", nc > 800, True)
    check("衣食住行表 8 个 zone 全部有编目", len(d.get("zones") or {}), 8)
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
    check("关闭归段（配置回退）仍出平铺数量行",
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

    test_food_zones_and_diet(goods)

    print("\n== 10. 六档位 / forbids:city / elec_grid / 高SoL零泥草屋 ==")
    check("_tier_of 六档边界", [journal._tier_of(s) for s in (4, 6, 10, 15, 20, 26)],
          [1, 2, 3, 4, 5, 6])
    modern_techs = {"urbanization", "railways", "electric_railway",
                    "electrical_generation", "steel_frame_buildings",
                    "combustion_engine", "telephone"}
    # 大都会低 SoL (city) 不出乡村茅草泥屋
    city_bad = 0
    for i in range(60):
        ls = journal._living_flavor_lines(
            goods, year=1905, sol=7, month=1, seed_key=f"city|{i}", grouped={},
            religion="catholic", culture_key="north_italian",
            region_key="STATE_LOMBARDY", tech_keys={"urbanization"},
            state_facts={"urban_lv": 12, "road_key": "road_highway"})
        dwell = next((l for l in ls if l.startswith("- 居所：")), "")
        if any(k in dwell for k in ("茅草", "草顶", "编笆抹泥", "土屋", "泥屋")):
            city_bad += 1
    check("大都会低SoL绝迹乡村泥草屋 (60次)", city_bad, 0)

    # 高 SoL (>=20) + 发电科技 (篮内不含 electricity) 稳定出电灯与体面居所
    hi_mud = 0
    hi_elec = 0
    for i in range(60):
        ls = journal._living_flavor_lines(
            goods, year=1914, sol=24, month=7, seed_key=f"hi|{i}", grouped={},
            religion="catholic", culture_key="south_italian",
            region_key="STATE_LAZIO", tech_keys=modern_techs,
            state_facts={"urban_lv": 12, "road_key": "road_highway",
                         "rail_key": "rail_electric", "tram": True})
        txt = "\n".join(ls)
        if any(k in txt for k in ("茅草", "泥屋", "土屋", "松明", "打短工", "条凳木床", "铜座油灯", "蜂蜡蜡烛")):
            hi_mud += 1
        if any(k in txt for k in ("电灯", "白炽", "吊灯", "台灯", "壁灯")):
            hi_elec += 1
    check("高SoL现代都会零泥草屋/油灯/短工 (60次)", hi_mud, 0)
    check("高SoL通电都会电灯命中率>=90% (60次)", hi_elec >= 54, True)

    print("\n== 11. 穆斯林禁酒 / 1920年代现代出行含航空 / 后期高档菜谱多样性 ==")
    check("_diet_banned: 含红酒菜品对逊尼派拦下",
          journal._diet_banned("红酒慢炖小牛肉", "alcohol", "sunni"), True)
    check("_diet_banned: 含白兰地菜品无ban标记仍由关键词硬闸拦下",
          journal._diet_banned("白兰地渍甜桃与鲜无花果", None, "shiite"), True)
    check("_diet_banned: 含酒菜品对天主教放行",
          journal._diet_banned("红酒慢炖小牛肉", "alcohol", "catholic"), False)
    alc_goods = [
        {"key": "meat", "name": "肉类", "weight": 2.0, "dev_pct": 0.0},
        {"key": "groceries", "name": "加工食品", "weight": 1.5, "dev_pct": 0.0},
        {"key": "wine", "name": "葡萄酒", "weight": 2.0, "dev_pct": 0.0},
        {"key": "liquor", "name": "烈酒", "weight": 1.0, "dev_pct": 0.0},
        {"key": "tea", "name": "茶叶", "weight": 0.5, "dev_pct": 0.0},
        {"key": "automobiles", "name": "汽车", "weight": 1.2, "dev_pct": 0.0},
    ]
    check("_filter_diet_goods: 逊尼派剔除 wine 与 liquor",
          [g["key"] for g in journal._filter_diet_goods(alc_goods, "sunni")],
          ["meat", "groceries", "tea", "automobiles"])
    check("_filter_diet_goods: 天主教保留 wine 与 liquor",
          "wine" in [g["key"] for g in journal._filter_diet_goods(alc_goods, "catholic")],
          True)

    # 端到端: 逊尼派 T5 家庭 (篮含 wine/liquor) 30 次全扫零酒类
    muslim_alc_hits = 0
    muslim_food_ok = 0
    alc_bad = ("酒", "白兰地", "香槟", "朗姆", "威士忌", "伏特加", "雪莉")
    for i in range(30):
        gq_m = {}
        prof_m = {"sol": 22, "religion": "sunni", "children_count": 2,
                  "wife_works": False, "engel_coefficient": 25,
                  "budget_rates": {"goods": 500.0},
                  "consumption_goods": alc_goods}
        journal._consumption_breakdown_lines(prof_m, "里拉", 1.0,
                                             regroup=True, grouped_out=gq_m)
        ls = journal._living_flavor_lines(
            alc_goods, year=1931, sol=22, month=7, seed_key=f"muslim_t5|{i}",
            grouped=gq_m, religion="sunni", culture_key="north_italian",
            region_key="STATE_TUSCANY", tech_keys=modern_techs)
        joined_m = "\n".join(ls)
        if any(ln.startswith("- 饭食：") for ln in ls):
            muslim_food_ok += 1
        if any(t in joined_m for t in alc_bad):
            muslim_alc_hits += 1
    check("逊尼派T5家庭30次端到端零酒类/含酒菜", muslim_alc_hits, 0)
    check("逊尼派T5家庭30次均有正常饭食行", muslim_food_ok, 30)

    # 1920年代现代出行 (无 transportation, 仅有 automobiles + 航空/飞艇科技)
    aviat_techs = modern_techs | {"military_aviation", "zeppelins"}
    carriage_hits = 0
    aviat_hits = 0
    for i in range(60):
        ls = journal._living_flavor_lines(
            alc_goods, year=1928, sol=22 if i < 30 else 26, month=7,
            seed_key=f"mod_travel|{i}", grouped={}, religion="catholic",
            culture_key="north_italian", region_key="STATE_TUSCANY",
            tech_keys=aviat_techs,
            state_facts={"urban_lv": 74, "road_key": "road_turnpike",
                         "rail_key": "rail_electric", "tram": True})
        trav = next((l for l in ls if l.startswith("- 出行：")), "")
        if any(k in trav for k in ("马车", "驿车", "篷车")):
            carriage_hits += 1
        if any(k in trav for k in ("民航", "客机", "飞艇")):
            aviat_hits += 1
    check("1920年代现代都会T5/T6出行零马车/驿车 (60次)", carriage_hits, 0)
    check("1920年代已研发航空/飞艇时远行可命中民航/飞艇 (60次)", aviat_hits >= 5, True)

    # 高档菜谱多样性 (generic_temperate T5 采样 40 次)
    seen_food_lines = set()
    for i in range(40):
        ls = journal._living_flavor_lines(
            alc_goods, year=1928, sol=22, month=7, seed_key=f"div_t5|{i}",
            grouped={}, religion="catholic", culture_key="north_italian",
            region_key="STATE_TUSCANY", tech_keys=aviat_techs)
        fl = next((l for l in ls if l.startswith("- 饭食：")), "")
        if fl:
            seen_food_lines.add(fl)
    check("generic_temperate T5 40次采样饭食组合>=20种", len(seen_food_lines) >= 20, True)

    print("\n== 12. 高 SoL / 现代后期绝迹土灶 ==")
    # 1) 1935 年 SoL=76 资本家 (wood=1.014 因跨需求叠加略高于 oil=1.0) 不出柴灶/土灶
    us_1935_cap_goods = [
        {"key": "clothes", "name": "衣物", "weight": 2.0},
        {"key": "groceries", "name": "加工食品", "weight": 2.0},
        {"key": "automobiles", "name": "汽车", "weight": 1.775},
        {"key": "wood", "name": "木材", "weight": 1.014},
        {"key": "oil", "name": "油", "weight": 1.0},
    ]
    cap_lines = journal._living_flavor_lines(
        us_1935_cap_goods, year=1935, sol=76, month=5, seed_key="us1935|cap",
        grouped={}, religion="atheist", culture_key="afro_american",
        region_key="STATE_ARKANSAS", tech_keys=modern_techs,
        state_facts={"urban_lv": 12, "road_key": "road_highway"})
    cap_stove = next((l for l in cap_lines if l.startswith("- 灶火：")), "")
    check("1935 SoL=76 资本家有灶火行且零土灶/柴灶",
          bool(cap_stove) and ("土灶" not in cap_stove) and ("柴灶" not in cap_stove), True)
    # 2) 1925 年 SoL=42 军官 (top=10 截断仅剩 wood=1.137, 已研发发电科技) 自动升级电炉
    us_1925_off_goods = [
        {"key": "clothes", "name": "衣物", "weight": 2.0},
        {"key": "groceries", "name": "加工食品", "weight": 2.0},
        {"key": "automobiles", "name": "汽车", "weight": 1.378},
        {"key": "wood", "name": "木材", "weight": 1.137},
    ]
    off_lines = journal._living_flavor_lines(
        us_1925_off_goods, year=1925, sol=42, month=6, seed_key="us1925|off",
        grouped={}, religion="atheist", culture_key="yankee",
        region_key="STATE_NEW_YORK", tech_keys=modern_techs,
        state_facts={"urban_lv": 15, "road_key": "road_turnpike"})
    off_stove = next((l for l in off_lines if l.startswith("- 灶火：")), "")
    check("1925 SoL=42 仅剩 wood 但已通电 → 升级现代电炉",
          ("电炉" in off_stove) and ("土灶" not in off_stove), True)
    # 3) T1 农村 1840 烧木柴仍保留「柴灶（土灶）」
    rural_wood = [
        {"key": "grain", "name": "谷物", "weight": 1.0},
        {"key": "wood", "name": "木材", "weight": 0.9},
    ]
    rur_lines = journal._living_flavor_lines(
        rural_wood, year=1840, sol=5, month=1, seed_key="rur1840",
        grouped={}, religion="protestant", culture_key="yankee",
        region_key="STATE_ARKANSAS", tech_keys=set(),
        state_facts={"urban_lv": 1, "road_key": "road_trail"})
    rur_stove = next((l for l in rur_lines if l.startswith("- 灶火：")), "")
    check("1840 T1 农村木柴保留柴灶（土灶）", "柴灶（土灶）" in rur_stove, True)
    # 4) T4 小康即便只有 wood 且无电也不出「土灶」
    t4_lines = journal._living_flavor_lines(
        rural_wood, year=1860, sol=17, month=1, seed_key="t4_1860",
        grouped={}, religion="protestant", culture_key="yankee",
        region_key="STATE_ARKANSAS", tech_keys=set(),
        state_facts={"urban_lv": 2, "road_key": "road_post"})
    t4_stove = next((l for l in t4_lines if l.startswith("- 灶火：")), "")
    check("1860 T4 小康纯木柴使用铸铁炉灶/砖砌大灶而非土灶",
          bool(t4_stove) and ("土灶" not in t4_stove), True)

    print("\n== 13. 前现代高 SoL 防穿越 (1839 德川幕府零火车/邮轮/汽车/西装/沙发) ==")
    tok_goods = [
        {"key": "tea", "name": "茶叶", "weight": 2.0},
        {"key": "transportation", "name": "运力", "weight": 2.0},
        {"key": "services", "name": "服务", "weight": 1.75},
        {"key": "grain", "name": "谷物", "weight": 1.0},
        {"key": "wood", "name": "木材", "weight": 1.0},
        {"key": "furniture", "name": "家具", "weight": 1.0},
        {"key": "clothes", "name": "衣物", "weight": 1.0},
    ]
    tok_techs = {"enclosure", "manufacturies", "steelworking", "navigation", "urbanization"}
    tok_sf = {"urban_lv": 1, "road_key": "road_highway", "rail_key": None, "tram": False}
    anachron_re = re.compile(r"火车|专列|邮轮|客轮|轮船|汽船|汽车|轿车|双轮呢子马车|西装|沙发|路易十四")
    tok_hits = 0
    for i in range(60):
        sol = 22 if i < 30 else 30
        lines = journal._living_flavor_lines(
            tok_goods, year=1839, sol=sol, month=12, seed_key=f"tok1839|{i}",
            grouped={}, religion="mahayana", culture_key="japanese",
            region_key="STATE_TOHOKU", tech_keys=tok_techs, state_facts=tok_sf,
        )
        txt = "\n".join(lines)
        if anachron_re.search(txt):
            tok_hits += 1
    check("1839 德川幕府 T5/T6 60次采样零火车/邮轮/汽车/西装/沙发", tok_hits, 0)

    print("\n== 14. 上游 _food_security_state 数值阈值与兼容性 ==")
    import journal_save as js
    for val, exp in [
        (0.0, "severe_starvation"), (0.19, "severe_starvation"),
        (0.20, "starvation"), (0.39, "starvation"),
        (0.40, "moderate"), (0.59, "moderate"),
        (0.60, "secured"), (1.0, "secured"),
    ]:
        check(f"_food_security_state({val}) == {exp}",
              js._food_security_state({"value": val}), exp)
    check("_food_security_state 兼容 state 键",
          js._food_security_state({"state": "starvation"}), "starvation")
    check("_food_security_state 空字典返回 None",
          js._food_security_state({}), None)
    check("_food_security_state NaN/bool 安全返回 None",
          (js._food_security_state({"value": float("nan")}),
           js._food_security_state({"value": True})), (None, None))
    check("_extract_devastation bool/NaN 安全返回 0.0",
          (journal._extract_devastation(True),
           journal._extract_devastation(float("nan"))), (0.0, 0.0))

    print("\n== 15. 荒废度 (>25 / >=50) 衣住行触发与阶层分化 ==")
    crisis_life_kw = re.compile(
        r"残破|瓦砾|弹孔|焦痕|炮火|溃兵|焦土|逃难|流兵|断电断气|摸黑|破旧|包脚布|麻袋|废油|震碎|地窖|断壁残垣|废墟|武装马车|鸡公车|毡帐"
    )
    # dev=25.0 不触发危机衣住行
    dev25_hits = 0
    for i in range(40):
        ls = journal._living_flavor_lines(
            goods, year=1870, sol=8, month=1, seed_key=f"dev25|{i}",
            grouped={}, religion="catholic", culture_key="french",
            region_key="STATE_ILE_DE_FRANCE", tech_keys={"urbanization"},
            state_facts={"urban_lv": 12, "road_key": "road_highway"},
            devastation=25.0)
        if any(k in "\n".join(ls) for k in ("弹孔", "瓦砾", "避炮火", "溃兵", "焦土街巷", "摸黑不敢点灯")):
            dev25_hits += 1
    check("dev=25.0 (未超过25) 零荒废危机条目 (40次)", dev25_hits, 0)

    # dev=35.0 必命中荒废条目; T5 富户零赤贫泥草屋/草鞋
    dev35_ok = 0
    dev35_rich_bad = 0
    for i in range(40):
        ls = journal._living_flavor_lines(
            goods, year=1870, sol=8, month=1, seed_key=f"dev35|{i}",
            grouped={}, religion="catholic", culture_key="french",
            region_key="STATE_ILE_DE_FRANCE", tech_keys={"urbanization"},
            state_facts={"urban_lv": 12, "road_key": "road_highway"},
            devastation=35.0)
        if crisis_life_kw.search("\n".join(ls)):
            dev35_ok += 1
        ls_r = journal._living_flavor_lines(
            goods, year=1870, sol=22, month=1, seed_key=f"dev35r|{i}",
            grouped={}, religion="catholic", culture_key="french",
            region_key="STATE_ILE_DE_FRANCE", tech_keys={"urbanization"},
            state_facts={"urban_lv": 12, "road_key": "road_highway"},
            devastation=35.0)
        txt_r = "\n".join(ls_r)
        if any(k in txt_r for k in ("茅草", "草鞋", "赤脚", "泥屋", "土屋", "包脚布")):
            dev35_rich_bad += 1
    check("dev=35.0 40次采样 100% 命中荒废危机衣住行", dev35_ok, 40)
    check("dev=35.0 T5富户 40次零赤贫农舍/草鞋词", dev35_rich_bad, 0)

    # dev=55.0 重荒废灶火降级
    ls_h = journal._living_flavor_lines(
        [{"key": "electricity", "name": "电力", "weight": 1.0},
         {"key": "grain", "name": "谷物", "weight": 1.0}],
        year=1910, sol=22, month=1, seed_key="dev55|stove",
        grouped={}, religion="catholic", culture_key="french",
        region_key="STATE_ILE_DE_FRANCE",
        tech_keys={"urbanization", "electrical_generation"},
        state_facts={"urban_lv": 12}, devastation=55.0)
    st_h = next((l for l in ls_h if l.startswith("- 灶火：")), "")
    check("dev=55.0 重荒废灶火降级(不出现现代厨用电炉)",
          bool(st_h) and ("电炉" not in st_h), True)

    print("\n== 16. 食品安全四档隔离与同类相食极端闸口 ==")
    crisis_food_kw = re.compile(r"锯末|木屑|树皮|橡子|麸|糠|观音土|壁纸|浆糊|灰鼠|田鼠|皮带|动物园|饿殍|易子|菜人|食人|黑市暗售")
    extreme_kw = re.compile(r"饿殍|易子|菜人|食人|割食|黑市暗售|冻毙亡者|冻毙旅人")
    severe_only_kw = re.compile(r"灰鼠|田鼠|沟鼠|壁纸|浆糊|动物园|煮皮带|旧皮带|观音土|流浪猫狗|流浪犬")

    mod_leak = 0
    for i in range(60):
        fl = journal._food_flavor_lines(
            goods, year=1870, sol=7, month=1, seed_key=f"mod|{i}",
            religion="catholic", culture_key="french",
            region_key="STATE_ILE_DE_FRANCE", tech_keys={"urbanization"},
            state_facts={"urban_lv": 12}, food_security="moderate")
        if crisis_food_kw.search("\n".join(fl)):
            mod_leak += 1
    check("moderate(适中) 60次零另类求生食物泄露", mod_leak, 0)

    st_hit = st_bad = 0
    for i in range(80):
        fl = journal._food_flavor_lines(
            goods, year=1870, sol=5, month=1, seed_key=f"starv|{i}",
            religion="catholic", culture_key="french",
            region_key="STATE_ILE_DE_FRANCE", tech_keys={"urbanization"},
            state_facts={"urban_lv": 12}, food_security="starvation")
        txt = "\n".join(fl)
        if any(k in txt for k in ("充饥", "果腹", "马肉", "骡", "麸", "糠", "野菜", "芜菁", "马铃薯", "橡子", "羊头", "鱼骨", "牛蒡", "藜草")):
            st_hit += 1
        if extreme_kw.search(txt) or severe_only_kw.search(txt):
            st_bad += 1
    check("starvation(轻微饥饿) 80次稳定出代粮/荒食", st_hit, 80)
    check("starvation 80次零鼠肉/动物园/同类相食越级泄露", st_bad, 0)

    sev_rat_or_zoo = sev_ext = sev_ext_off = 0
    for i in range(250):
        fl = journal._food_flavor_lines(
            goods, year=1870, sol=3, month=1, seed_key=f"sev|{i}",
            religion="catholic", culture_key="french",
            region_key="STATE_ILE_DE_FRANCE", tech_keys={"urbanization"},
            state_facts={"urban_lv": 12}, devastation=30.0,
            food_security="severe_starvation", extreme_enabled=True)
        txt = "\n".join(fl)
        if severe_only_kw.search(txt):
            sev_rat_or_zoo += 1
        if extreme_kw.search(txt):
            sev_ext += 1
        fl_off = journal._food_flavor_lines(
            goods, year=1870, sol=3, month=1, seed_key=f"sev|{i}",
            religion="catholic", culture_key="french",
            region_key="STATE_ILE_DE_FRANCE", tech_keys={"urbanization"},
            state_facts={"urban_lv": 12}, devastation=30.0,
            food_security="severe_starvation", extreme_enabled=False)
        if extreme_kw.search("\n".join(fl_off)):
            sev_ext_off += 1
    check("severe_starvation 250次高频命中鼠/皮带/浆糊/动物园", sev_rat_or_zoo >= 180, True)
    check("severe_starvation 250次低概率命中极端同类相食 (5..90次)", 5 <= sev_ext <= 90, True)
    check("extreme_enabled=False 250次零同类相食泄露", sev_ext_off, 0)

    # 巴黎围城动物园大象专属验证 (T3+ + city + urbanization)
    zoo_hits = 0
    for i in range(150):
        fl = journal._food_flavor_lines(
            goods, year=1870, sol=12, month=12, seed_key=f"paris_zoo|{i}",
            religion="catholic", culture_key="french",
            region_key="STATE_ILE_DE_FRANCE", tech_keys={"urbanization"},
            state_facts={"urban_lv": 12}, food_security="severe_starvation")
        if "动物园" in "\n".join(fl):
            zoo_hits += 1
    check("巴黎围城都会(city+urbanization+T3)可命中动物园象/驼肉", zoo_hits >= 5, True)

    print("\n== 17. 缺篮保底 + 宗教三闸 + 地理/城邑红线 ==")
    # 德川幕府 SoL=2 实测仅含 wood/clothes/groceries (无 grain/meat/fish)
    no_grain_goods = [
        {"key": "wood", "name": "木材", "weight": 1.0},
        {"key": "clothes", "name": "衣物", "weight": 1.0},
        {"key": "groceries", "name": "加工食品", "weight": 1.0},
    ]
    fl_ng = journal._food_flavor_lines(
        no_grain_goods, year=1861, sol=2, month=1, seed_key="ng|1",
        religion="mahayana", culture_key="japanese",
        region_key="STATE_KANTO", tech_keys=set(),
        state_facts={"urban_lv": 2}, food_security="severe_starvation")
    check("缺 grain/meat/fish 消费篮在 severe_starvation 仍出危机饭食行",
          any(l.startswith("- 饭食：") for l in fl_ng), True)

    rural_zoo_leak = rel_leak = 0
    for i in range(100):
        fl_r = journal._food_flavor_lines(
            no_grain_goods, year=1840, sol=12, month=1, seed_key=f"rur_sev|{i}",
            religion="sunni", culture_key="hausa",
            region_key="STATE_HAUSALAND", tech_keys=set(),
            state_facts={"urban_lv": 1}, food_security="severe_starvation")
        txt_r = "\n".join(fl_r)
        if "动物园" in txt_r or "壁纸" in txt_r:
            rural_zoo_leak += 1
        if any(tok in txt_r for tok in ("猪肉", "猪油", "白酒", "烈酒", "红酒")):
            rel_leak += 1
        fl_h = journal._food_flavor_lines(
            no_grain_goods, year=1840, sol=4, month=1, seed_key=f"hindu_sev|{i}",
            religion="hindu", culture_key="bengali",
            region_key="STATE_BENGAL", tech_keys=set(),
            state_facts={"urban_lv": 2}, food_security="severe_starvation")
        txt_h = "\n".join(fl_h)
        if any(tok in txt_h for tok in ("牛肉", "牛骨", "牛皮")):
            rel_leak += 1
    check("非都会前现代索科托 100次零动物园/壁纸浆糊泄露", rural_zoo_leak, 0)
    check("逊尼派/印度教危机食谱 200次零猪/酒/牛破戒", rel_leak, 0)

    print("\n== 18. 危机管线确定性 ==")
    c1 = journal._living_flavor_lines(
        no_grain_goods, year=1870, sol=3, month=1, seed_key="det_cr|1",
        grouped={}, religion="catholic", culture_key="french",
        region_key="STATE_ILE_DE_FRANCE", tech_keys={"urbanization"},
        state_facts={"urban_lv": 12}, devastation=45.0,
        food_security="severe_starvation")
    c2 = journal._living_flavor_lines(
        no_grain_goods, year=1870, sol=3, month=1, seed_key="det_cr|1",
        grouped={}, religion="catholic", culture_key="french",
        region_key="STATE_ILE_DE_FRANCE", tech_keys={"urbanization"},
        state_facts={"urban_lv": 12}, devastation=45.0,
        food_security="severe_starvation")
    check("危机衣食住行同种子两次逐字节一致", c1, c2)

    print("\n== 19. 工业化 groceries 替代 grain 恢复主食 + 非洲 veg 去叶子扎堆 ==")
    groc_only = [{"key": "groceries", "name": "加工食品", "weight": 0.6},
                 {"key": "coal", "name": "煤炭", "weight": 0.2}]
    staple_ok = 0
    leaf_hits = 0
    for i, (ck, rk, sol) in enumerate(
        [("hausa", "STATE_HAUSALAND", 5), ("ibo", "STATE_BENIN", 4),
         ("equatorial_bantu", "STATE_NORTH_CAMEROON", 5),
         ("hausa", "STATE_HAUSALAND", 10), ("yoruba", "STATE_YORUBA_STATES", 12),
         ("equatorial_bantu", "STATE_SOUTH_CAMEROON", 8)] * 10
    ):
        fl = journal._food_flavor_lines(
            groc_only, year=1870 + (i % 15), sol=sol, month=(i % 12) + 1,
            seed_key=f"groc_afr|{i}", religion="sunni", culture_key=ck,
            region_key=rk, tech_keys={"railways"}, food_security="moderate")
        food_ln = next((x for x in fl if x.startswith("- 饭食：")), "")
        if "主食" in food_ln:
            staple_ok += 1
        if "叶" in food_ln:
            leaf_hits += 1
    check("groceries 替代 grain 时 60次采样 100% 输出主食", staple_ok, 60)
    check("非洲三大遗产 T1-T3 60次采样叶类占比 <= 35%", leaf_hits <= 21, True)

    hi_main = 0
    hi_pork = 0
    for i in range(40):
        fl = journal._food_flavor_lines(
            groc_only, year=1882, sol=28, month=5, seed_key=f"groc_hi|{i}",
            religion="sunni", culture_key="hausa", region_key="STATE_HAUSALAND",
            tech_keys={"railways"}, food_security="secured")
        food_ln = next((x for x in fl if x.startswith("- 饭食：")), "")
        if "主菜" in food_ln or "暖胃" in food_ln:
            hi_main += 1
        if "猪" in food_ln or "酒" in food_ln:
            hi_pork += 1
    check("T3+ 仅买 groceries 时中上层可补主菜 (40次命中>=8)", hi_main >= 8, True)
    check("T3+ groceries 补主菜仍严守逊尼派禁猪禁酒 (40次)", hi_pork, 0)

    print("\n== 20. 饥荒持续时长联动同类相食概率阶梯 + 社会绝境传闻 + 饥荒访谈倾斜 ==")
    check("无饥荒无荒废基础概率=0.12", journal._food_crisis_extreme_prob(sol=2, dev_v=0.0, famine_days=0, famine_severe_pct=0.0), 0.12)
    check("重荒废赤贫概率=0.20", journal._food_crisis_extreme_prob(sol=3, dev_v=30.0, famine_days=0, famine_severe_pct=0.0), 0.20)
    check("初发饥荒60天概率=0.22", journal._food_crisis_extreme_prob(sol=5, dev_v=0.0, famine_days=60, famine_severe_pct=20.0), 0.22)
    check("持续半年饥荒概率=0.35", journal._food_crisis_extreme_prob(sol=5, dev_v=0.0, famine_days=169, famine_severe_pct=30.0), 0.35)
    check("长期大饥荒/极重饥饿概率=0.50", journal._food_crisis_extreme_prob(sol=5, dev_v=0.0, famine_days=323, famine_severe_pct=86.3), 0.50)
    check("bool参数防御不越级", journal._food_crisis_extreme_prob(sol=True, dev_v=True, famine_days=True, famine_severe_pct=True), 0.12)

    fam_ext_hits = fam_ext_off = 0
    for i in range(200):
        fl = journal._food_flavor_lines(
            goods, year=1849, sol=2, month=5, seed_key=f"zulu_fam|{i}",
            religion="animist", culture_key="zulu",
            region_key="STATE_ZULULAND", region_name="祖鲁兰",
            state_facts={"urban_lv": 2, "famine_active": True, "famine_days": 323, "famine_severe_pct": 86.3},
            devastation=0.0, food_security="severe_starvation", extreme_enabled=True)
        if extreme_kw.search("\n".join(fl)):
            fam_ext_hits += 1
        fl0 = journal._food_flavor_lines(
            goods, year=1849, sol=2, month=5, seed_key=f"zulu_fam|{i}",
            religion="animist", culture_key="zulu",
            region_key="STATE_ZULULAND", region_name="祖鲁兰",
            state_facts={"urban_lv": 2, "famine_active": True, "famine_days": 323, "famine_severe_pct": 86.3},
            devastation=0.0, food_security="severe_starvation", extreme_enabled=False)
        if extreme_kw.search("\n".join(fl0)):
            fam_ext_off += 1
    check("长期极重饥荒(323天/86%) 200次同类相食显著抬升 (65..135次)", 65 <= fam_ext_hits <= 135, True)
    check("长期极重饥荒 extreme_enabled=False 200次零泄露", fam_ext_off, 0)

    # 社会板块绝境传闻: 最多 1 条, 关闭总闸为 0 条
    soc_hits = 0
    soc_max_per_issue = 0
    soc_off_hits = 0
    for yr in range(1840, 1870):
        fdata = {
            "year": yr, "date": f"{yr}.5.1", "religion": "animist",
            "famines": [
                {"state_id": 776, "name": "祖鲁兰", "region_key": "STATE_ZULULAND",
                 "start_ym": f"{yr-1}年7月", "duration_days": 169, "duration_zh": "约5个半月",
                 "deaths": 5371, "missed_births": 4432, "starving_pct": 97.3, "severe_pct": 86.3},
                {"state_id": 16778326, "name": "伊克瓦", "region_key": "STATE_TRANSVAAL",
                 "start_ym": f"{yr-1}年7月", "duration_days": 169, "duration_zh": "约5个半月",
                 "deaths": 7677, "missed_births": 6648, "starving_pct": 90.0, "severe_pct": 70.5},
            ],
        }
        sl = journal._famine_society_lines(fdata, extreme_enabled=True)
        rn = sum(1 for ln in sl if "绝境传闻" in ln)
        if rn > 0:
            soc_hits += 1
        soc_max_per_issue = max(soc_max_per_issue, rn)
        sl_off = journal._famine_society_lines(fdata, extreme_enabled=False)
        soc_off_hits += sum(1 for ln in sl_off if "绝境传闻" in ln)
    check("社会板块双极重饥荒州 30年中稳定触发绝境传闻 (>=15年)", soc_hits >= 15, True)
    check("社会板块每期绝境传闻封顶 1 条", soc_max_per_issue <= 1, True)
    check("社会板块 extreme_enabled=False 30年零泄露", soc_off_hits, 0)

    # 大饥荒访谈抽样倾斜: 4.6万人重饥饿自给农场显著优先于10人庄园宅邸
    import random as _rnd
    import journal_save as js
    tiny_manor = (428, 1, [(8, 10, {"food_security": {"value": 0.30}}), (30, 10, {"food_security": {"value": 0.90}})])
    huge_farm = (776, 2, [(2, 46000, {"food_security": {"value": 0.05}}), (10, 500, {"food_security": {"value": 0.50}})])
    pick_farm = 0
    rng = _rnd.Random(2026)
    for _ in range(200):
        picked = js._pick_interview_building([tiny_manor, huge_farm], rng, famine_by_state={"428": {}, "776": {}})
        if picked[1] == 2:
            pick_farm += 1
    check("大饥荒访谈采样显著倾斜向大人口重饥饿基层建筑 (200次>=180)", pick_farm >= 180, True)

    print(f"\n结果: {PASS} 通过, {FAIL} 失败")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
