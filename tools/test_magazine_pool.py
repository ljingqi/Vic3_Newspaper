#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""杂志文章池加权抽选、冷却、高动乱锁定与资格校验单测 (tools/test_magazine_pool.py)。

用法: python tools/test_magazine_pool.py
"""
import json
import os
import random
import sys
import tempfile
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import journal_save as S  # noqa: E402

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    ok = bool(cond)
    PASS += ok
    FAIL += not ok
    suffix = f" ({detail})" if detail else ""
    print(f"[{'PASS' if ok else 'FAIL'}] {name}{suffix}")


def _simulate_campaign(player_key, years_spec):
    """按逐年规格 (year, candidates, signals) 仿真多期抽池，返回每期结果与汇总统计。"""
    hist_picks = {}   # year -> set(keys)
    hist_eligs = {}   # year -> dict
    per_year = []
    counts = Counter()
    consec = Counter()
    prev_set = set()
    for spec in years_spec:
        yr = spec["year"]
        cands = list(spec["candidates"])
        signals = dict(spec.get("signals") or {})
        recent_by_gap = {}
        for gap in (1, 2, 3):
            if (yr - gap) in hist_picks:
                recent_by_gap[gap] = set(hist_picks[yr - gap])
        history = {
            "recent_by_gap": recent_by_gap,
            "prev_elig": dict(hist_eligs.get(yr - 1) or {}),
        }
        seed_str = f"pool|{player_key}|{yr}"
        picked, weights = S._select_pool_keys_weighted(
            cands, 3, seed_str, signals=signals, history=history
        )
        cur_set = set(picked)
        for k in cur_set:
            counts[k] += 1
            if k in prev_set:
                consec[k] += 1
        hist_picks[yr] = cur_set
        hist_eligs[yr] = {k: True for k in cands}
        prev_set = cur_set
        per_year.append((yr, picked, weights))
    return per_year, counts, consec


def main():
    print("[1] 严重动乱 (>=50%) 优先锁定与冷却机制")
    cands_11 = [
        "railway", "turmoil", "shelf", "service", "price",
        "letters", "crime", "war_family", "court_household", "migration_change",
    ]
    # 首年出现 >=50% 动乱 (阿尔萨斯-洛林 52.3%): 跨 20 个不同种子均 100% 锁定 turmoil
    all_hit_50 = True
    for yr in range(1840, 1860):
        picked, _w = S._select_pool_keys_weighted(
            cands_11, 3, f"pool|PRU|{yr}",
            signals={"max_turmoil_pct": 52.3},
            history={"recent_by_gap": {1: {"crime", "railway", "shelf"}}, "prev_elig": {"turmoil": False}},
        )
        if "turmoil" not in picked or picked[0] != "turmoil":
            all_hit_50 = False
            break
    check("动乱>=50%且上年未发时 20/20 必锁 turmoil", all_hit_50)

    # 上年刚发过 turmoil -> 即使仍 >=50%, 也不再强锁 (冷却生效)
    locked_when_recent = 0
    for yr in range(1840, 1860):
        picked, _w = S._select_pool_keys_weighted(
            cands_11, 3, f"pool|PRU|{yr}",
            signals={"max_turmoil_pct": 55.0},
            history={"recent_by_gap": {1: {"turmoil", "railway", "price"}}, "prev_elig": {"turmoil": True}},
        )
        if "turmoil" in picked:
            locked_when_recent += 1
    check("上年刚发 turmoil 时冷却压制连庄", locked_when_recent <= 3, f"20次仅命中{locked_when_recent}次")

    # 动乱 48% (<50%): 走常规加权而非 100% 硬锁
    hits_48 = 0
    for yr in range(1840, 1870):
        picked, _w = S._select_pool_keys_weighted(
            cands_11, 3, f"pool|PRU|{yr}",
            signals={"max_turmoil_pct": 48.0},
            history={"recent_by_gap": {1: {"crime", "railway", "shelf"}}, "prev_elig": {"turmoil": True}},
        )
        if "turmoil" in picked:
            hits_48 += 1
    check("动乱48% (<50%) 走加权抽选而非强锁", 0 < hits_48 < 30, f"30次命中{hits_48}次")

    print("\n[2] 动乱州内部按烈度选州 (_pick_turmoil_state)")
    rows = [
        {"sid": 444, "pct": 52.3, "tot": 100000, "rad": 52300, "ps": {}, "unincorporated": True, "has_suppression": True},
        {"sid": 101, "pct": 27.0, "tot": 200000, "rad": 54000, "ps": {}, "unincorporated": False, "has_suppression": False},
        {"sid": 102, "pct": 31.0, "tot": 150000, "rad": 46500, "ps": {}, "unincorporated": False, "has_suppression": False},
    ]
    picked_sids = {S._pick_turmoil_state(rows, random.Random(i))["sid"] for i in range(30)}
    check("存在>=50%州(444)时 100% 选中严重动乱州", picked_sids == {444}, f"sids={picked_sids}")

    rows_two_sev = [
        {"sid": 444, "pct": 52.3, "unincorporated": True, "has_suppression": True},
        {"sid": 555, "pct": 60.0, "unincorporated": False, "has_suppression": False},
    ]
    rotated = {S._pick_turmoil_state(rows_two_sev, random.Random(i), prev_sids=[555])["sid"] for i in range(20)}
    check("两严重动乱州时避开上年已报道州(555)轮换至444", rotated == {444}, f"rotated={rotated}")

    print("\n[3] 普鲁士 10 年 (1836-1845) 实景仿真")
    pru_base = ["railway", "shelf", "service", "price", "crime", "war_family", "court_household", "migration_change"]
    pru_spec = []
    for yr in range(1836, 1846):
        cands = list(pru_base)
        sig = {"player_at_war": yr in (1840, 1841, 1842), "service_law_changed": yr in (1838, 1839, 1841)}
        if yr >= 1843:
            cands.extend(["turmoil", "letters"])
            sig["max_turmoil_pct"] = {1843: 52.3, 1844: 50.6, 1845: 44.5}[yr]
        pru_spec.append({"year": yr, "candidates": cands, "signals": sig})
    pru_years, pru_cnt, pru_consec = _simulate_campaign("PRU", pru_spec)
    yr_map = {yr: picked for yr, picked, _ in pru_years}
    print(f"    普鲁士10年计数: {pru_cnt.most_common()}")
    print(f"    普鲁士10年连庄: {pru_consec.most_common()}")
    print(f"    1843-1845 抽选: 1843={yr_map[1843]}, 1844={yr_map[1844]}, 1845={yr_map[1845]}")
    check("普鲁士 1843 吞并阿尔萨斯-洛林(52.3%)必触发 turmoil", "turmoil" in yr_map[1843])
    check("普鲁士 10 年 service 频次显著下降 (<=3)", pru_cnt["service"] <= 3, f"got={pru_cnt['service']}")
    check("普鲁士 10 年 service 零连庄", pru_consec["service"] == 0, f"got={pru_consec['service']}")
    check("普鲁士 10 年总连庄显著压低 (<=3)", sum(pru_consec.values()) <= 3, f"total_consec={sum(pru_consec.values())}")

    print("\n[4] 索科托 49 年 (1836-1884) 长周期平衡仿真")
    sok_spec = []
    for yr in range(1836, 1885):
        cands = ["service", "price", "crime", "war_family", "court_household", "migration_change"]
        sig = {"player_at_war": yr % 7 in (0, 1), "service_law_changed": yr in (1848, 1862, 1875)}
        if yr >= 1838:
            cands.append("turmoil")
            sig["max_turmoil_pct"] = 55.0 if yr in (1838, 1842, 1845, 1850, 1858, 1865, 1875, 1882) else 35.0
        if yr >= 1838 and yr not in (1859, 1860, 1861, 1862, 1863, 1864, 1865, 1866, 1867):
            cands.append("letters")
        if yr >= 1844:
            cands.append("shelf")
        if yr >= 1850:
            cands.append("railway")
        if yr >= 1863:
            cands.append("multinational")
        if yr >= 1873:
            cands.append("voting")
        sok_spec.append({"year": yr, "candidates": cands, "signals": sig})
    sok_years, sok_cnt, sok_consec = _simulate_campaign("SOK", sok_spec)
    print(f"    索科托49年计数: {sok_cnt.most_common()}")
    print(f"    索科托49年连庄: {sok_consec.most_common()}")
    twin_clash = [yr for yr, pk, _ in sok_years if "shelf" in pk and "multinational" in pk]
    check("索科托 49 年货架与跨国企业零同框", not twin_clash, f"clash={twin_clash}")
    check("索科托 49 年 service 频次合理 (<=11)", sok_cnt["service"] <= 11, f"got={sok_cnt['service']}")
    check("索科托 49 年 turmoil 无霸版 (<=22)", sok_cnt["turmoil"] <= 22, f"got={sok_cnt['turmoil']}")
    check("索科托 49 年总连庄数大幅压低 (<=10)", sum(sok_consec.values()) <= 10, f"got={sum(sok_consec.values())}")

    print("\n[5] 国家盐与确定性复现")
    pru_a, _, _ = _simulate_campaign("PRU", pru_spec)
    pru_b, _, _ = _simulate_campaign("PRU", pru_spec)
    fra_a, _, _ = _simulate_campaign("FRA", pru_spec)
    check("同国同条件两次仿真 100% 确定性一致",
          [p for _, p, _ in pru_a] == [p for _, p, _ in pru_b])
    check("不同国家盐(PRU vs FRA)不会生成完全相同序列",
          [p for _, p, _ in pru_a] != [p for _, p, _ in fra_a])

    print("\n[6] 跨年历史读取 (_prev_magazine_pool_history) 与跨国资产资格判定")
    with tempfile.TemporaryDirectory() as td:
        dd = os.path.join(td, "data")
        os.makedirs(dd, exist_ok=True)
        with open(os.path.join(dd, "magazine_1842.json"), "w", encoding="utf-8") as f:
            json.dump({
                "magazine": {
                    "pool": {
                        "picked": ["crime_big", "crime_small_a", "crime_small_b"],
                        "fallback": [],
                        "eligibility": {"turmoil": False, "letters": False},
                    },
                    "turmoil": {"state_id": 444},
                }
            }, f, ensure_ascii=False)
        with open(os.path.join(dd, "magazine_1841.json"), "w", encoding="utf-8") as f:
            json.dump({
                "magazine": {
                    "pool": {"picked": ["service", "railway"], "fallback": ["court_household"]},
                }
            }, f, ensure_ascii=False)
        with open(os.path.join(dd, "snapshot_1842.json"), "w", encoding="utf-8") as f:
            json.dump({"active_laws": ["law_public_schools", "law_no_health_system"]}, f)
        h = S._prev_magazine_pool_history(td, 1843, lookback=3)
        check("gap=1 社会与法专版折算为 crime", h["recent_by_gap"].get(1) == {"crime"}, str(h["recent_by_gap"]))
        check("gap=2 同时记录 picked 与 fallback",
              h["recent_by_gap"].get(2) == {"service", "railway", "court_household"}, str(h["recent_by_gap"]))
        check("上年 eligibility 正确读取", h["prev_elig"].get("turmoil") is False)
        check("上年动乱州 state_id 正确读取", h["prev_turmoil_sids"] == [444])
        check("上年法律集合正确读取", "law_public_schools" in (h["prev_laws"] or set()))

    # 跨国资产资格判定: 仅国内资产 -> False; 含外国产出建筑 -> True
    orig_comps = S._companies_database
    orig_bobj = S._building_object
    orig_assets = S._company_asset_buildings

    class _FakeCtx:
        def __init__(self, st_map):
            self._m = st_map

        def state_object(self, sid):
            return self._m.get(sid)

    try:
        S._companies_database = lambda _m: {1: {"country": 10, "building": 100}}
        S._building_object = lambda _m, bid: {
            100: {"state": 1},
            200: {"state": 2, "output_goods": {"goods": {"0": {"value": 5.0}}}},
            300: {"state": 9, "output_goods": {"goods": {"0": {"value": 5.0}}}},
        }.get(bid)
        S._company_asset_buildings = lambda _m, _hq, _bid: [(1, 200, {})]
        ctx_dom = _FakeCtx({1: {"country": 10}, 2: {"country": 10}, 9: {"country": 20}})
        check("仅有国内工厂时 multinational 资格为 False",
              S._has_multinational_assets({}, ctx_dom, 10, [1, 2]) is False)
        S._company_asset_buildings = lambda _m, _hq, _bid: [(1, 200, {}), (2, 300, {})]
        check("拥有外国产出建筑时 multinational 资格为 True",
              S._has_multinational_assets({}, ctx_dom, 10, [1, 2]) is True)
    finally:
        S._companies_database = orig_comps
        S._building_object = orig_bobj
        S._company_asset_buildings = orig_assets

    print("\n[7] 货架文 (shelf) 真实出口、非自给工厂与默认 PM 原料口径")
    order_t = ["grain", "fabric", "clothes", "tea", "tobacco", "electricity", "copper", "dye"]
    zh_t = {
        "grain": "谷物", "fabric": "织物", "clothes": "衣物", "tea": "茶叶",
        "tobacco": "烟草", "electricity": "电力", "copper": "铜", "dye": "染料",
    }
    cost_t = {k: 20.0 for k in order_t}
    tq_t = {k: 1.0 for k in order_t}
    prices_t = {i: 20.0 for i in range(len(order_t))}

    # 7.1 出口方向过滤: 仅 value > 0 的净出口商品进入候选, 进口商品(value < 0)被剔除
    st_mixed = {
        "traded_goods": ["tobacco", "tea", "clothes"],
        "trade": {"goods": {"4": {"value": -5.0}, "3": {"value": 2.0}, "2": {"value": 8.0}}},
    }
    exps = S._pool_shelf_state_exports(st_mixed, order_t, cost_t, tq_t, prices_t)
    check("净出口提取剔除进口商品(烟草)", [x[0] for x in exps] == ["clothes", "tea"], str(exps))

    # 7.2 本地生产者过滤: 排除自给农场、停工与零产出建筑
    objs_sub_only = {
        1: {"building": "building_trade_center", "state": 10, "staffing": 0.2},
        2: {"building": "building_subsistence_farm", "state": 10, "staffing": 12.0,
            "input_goods": {"goods": {}},
            "output_goods": {"goods": {"2": {"value": 3.0}}}},
        3: {"building": "building_textile_mill", "state": 10, "staffing": 0.0,
            "output_goods": {"goods": {"2": {"value": 5.0}}}},
        4: {"building": "building_textile_mill", "state": 10, "staffing": 1.0,
            "output_goods": {"goods": {"2": {"value": 0.0}}}},
    }
    check("自给农场/零在职/零产出不计为本地工厂",
          S._pool_shelf_local_producers(objs_sub_only, 2) == [])
    objs_real_mill = dict(objs_sub_only)
    objs_real_mill[5] = {
        "building": "building_textile_mill", "state": 10, "staffing": 1.0,
        "input_goods": {"goods": {"1": {"value": 10.0}}},
        "output_goods": {"goods": {"2": {"value": 12.0}}},
    }
    check("在职有产出纺织厂计为本地工厂",
          [b for b, _ in S._pool_shelf_local_producers(objs_real_mill, 2)] == [5])

    # 7.3 _has_shelf_export_candidate & _pool_shelf_data 端到端隔离测试
    orig_gm = S.build_goods_map
    orig_chain = S._load_goods_chain
    orig_cons = S._load_consumer_goods
    orig_wp = S._pool_world_prices
    orig_mp = S._market_price_map
    orig_loc = S._load_loc_all
    orig_cur = S.currency_unit
    orig_btxt = S._pool_building_text
    orig_fl = S._pool_flavor_lines
    orig_imp = S._pool_shelf_importer
    orig_all_laws = S._pool_all_laws
    orig_c_objs = S._pool_country_objects
    orig_lab = S._labor_union_line
    orig_pnb = S.person_names_block
    orig_hub = S._pool_shelf_hub_zh

    class _ShelfCtx:
        def __init__(self, st_map, b_objs):
            self._st = st_map
            self._objs = b_objs

        def state_object(self, sid):
            return self._st.get(sid)

        def state_zh(self, sid):
            return f"州{sid}"

        def buildings_index(self, sids):
            btype = {b: o["building"] for b, o in self._objs.items()}
            by_s = {}
            for b, o in self._objs.items():
                by_s.setdefault(o["state"], []).append(b)
            return by_s, btype, self._objs

        def player_pops(self, sids):
            return {}

    try:
        fake_gm = {"order": order_t, "zh": zh_t, "cost": cost_t, "tq": tq_t}
        fake_chain = {
            "clothes": {
                "producers": {"building_textile_mill"},
                "inputs": {"copper", "dye", "electricity", "fabric"},
                "base_inputs": {"fabric"},
            }
        }
        S.build_goods_map = lambda: fake_gm
        S._load_goods_chain = lambda: (fake_chain, {"clothes"})
        S._load_consumer_goods = lambda: {"clothes", "tea", "tobacco", "grain"}
        S._pool_world_prices = lambda _m: {i: 20.0 for i in range(len(order_t))}
        S._market_price_map = lambda _m, _c: prices_t
        S._load_loc_all = lambda: {"building_textile_mill": "纺织厂"}
        S.currency_unit = lambda **kw: "英镑"
        S._pool_building_text = lambda *a, **kw: "建筑描述"
        S._pool_flavor_lines = lambda *a, **kw: []
        S._pool_shelf_importer = lambda *a, **kw: None
        S._pool_all_laws = lambda _m: {}
        S._pool_country_objects = lambda _m: ({}, {})
        S._labor_union_line = lambda *a, **kw: None
        S.person_names_block = lambda *a, **kw: ""
        S._pool_shelf_hub_zh = lambda *a, **kw: "港城"

        # 祖鲁型: 仅出口茶叶、进口烟草、衣物仅自给农场 → 资格为 False, _pool_shelf_data 返回 None
        ctx_zulu = _ShelfCtx(
            {10: {"traded_goods": ["tea", "tobacco"],
                  "trade": {"goods": {"3": {"value": 1.0}, "4": {"value": -1.0}}}}},
            objs_sub_only,
        )
        bmap_z = {b: o["building"] for b, o in objs_sub_only.items()}
        check("纯农矿出口+自给农场时 shelf 资格为 False",
              S._has_shelf_export_candidate({}, ctx_zulu, {"id": 1}, bmap_z, objs_sub_only) is False)
        snap_t = {"year": 1838, "states": [{"id": 10, "name": "州10"}], "currency": "英镑"}
        check("无合格出口制成品时 _pool_shelf_data 返回 None",
              S._pool_shelf_data({}, snap_t, ctx_zulu, random.Random(1838), {"id": 1}, 1, {}) is None)

        # 有纺织厂但仅进口衣物 (value < 0) → 资格仍为 False
        ctx_imp_only = _ShelfCtx(
            {10: {"traded_goods": ["clothes"], "trade": {"goods": {"2": {"value": -5.0}}}}},
            objs_real_mill,
        )
        bmap_m = {b: o["building"] for b, o in objs_real_mill.items()}
        check("仅进口衣物(value<0)时 shelf 资格为 False",
              S._has_shelf_export_candidate({}, ctx_imp_only, {"id": 1}, bmap_m, objs_real_mill) is False)

        # 有手工纺织厂 (input_goods 仅织物) 且真实出口衣物, 本地无织物上游 → mine 段仅报织物, 不泄露电力/铜
        ctx_exp = _ShelfCtx(
            {10: {"traded_goods": ["clothes"], "trade": {"goods": {"2": {"value": 6.0}}}}},
            objs_real_mill,
        )
        check("真实出口衣物+在职纺织厂时 shelf 资格为 True",
              S._has_shelf_export_candidate({}, ctx_exp, {"id": 1}, bmap_m, objs_real_mill) is True)
        sf = S._pool_shelf_data({}, snap_t, ctx_exp, random.Random(1838), {"id": 1}, 1, {})
        check("真实出口衣物时 _pool_shelf_data 正常生成", isinstance(sf, dict))
        lead_txt = (sf or {}).get("sections", {}).get("lead", "")
        mine_txt = (sf or {}).get("sections", {}).get("mine", "")
        check("lead 段原料反映在用 PM 仅含织物且不含电力/铜",
              "织物" in lead_txt and "电力" not in lead_txt and "铜" not in lead_txt, lead_txt)
        check("mine 兜底段优先使用在用 PM 原料不含电力/铜",
              "织物" in mine_txt and "电力" not in mine_txt and "铜" not in mine_txt, mine_txt)

        # 实时 input_goods 为空时回落 base_inputs (默认 PM), 仍不泄露电力/铜
        objs_empty_in = dict(objs_real_mill)
        objs_empty_in[5] = dict(objs_real_mill[5], input_goods={"goods": {}})
        ctx_empty_in = _ShelfCtx(
            {10: {"traded_goods": ["clothes"], "trade": {"goods": {"2": {"value": 6.0}}}}},
            objs_empty_in,
        )
        sf_base = S._pool_shelf_data({}, snap_t, ctx_empty_in, random.Random(1838), {"id": 1}, 1, {})
        mine_base = (sf_base or {}).get("sections", {}).get("mine", "")
        check("无实时投入时回落 base_inputs 仅含织物不含电力/铜",
              "织物" in mine_base and "电力" not in mine_base and "铜" not in mine_base, mine_base)

        # 审计加固边界: base_inputs=set() (空集) 不回落全 PM 并集 inputs; bool/NaN/staffing=None 安全过滤
        fake_chain_empty_base = {
            "clothes": {
                "producers": {"building_textile_mill"},
                "inputs": {"copper", "electricity", "fabric"},
                "base_inputs": set(),
            }
        }
        S._load_goods_chain = lambda: (fake_chain_empty_base, {"clothes"})
        sf_eb = S._pool_shelf_data({}, snap_t, ctx_empty_in, random.Random(1838), {"id": 1}, 1, {})
        mine_eb = (sf_eb or {}).get("sections", {}).get("mine", "")
        check("base_inputs 为空集时不回落全 PM 并集泄露电力/铜",
              "电力" not in mine_eb and "铜" not in mine_eb, mine_eb)
        S._load_goods_chain = lambda: (fake_chain, {"clothes"})

        st_bad = {
            "trade": {"goods": {
                "2": {"value": True},
                "3": {"value": float("nan")},
                "4": {"value": float("inf")},
            }}
        }
        check("出口提取拒绝 bool/NaN/Inf 脏值",
              S._pool_shelf_state_exports(st_bad, order_t, cost_t, tq_t, prices_t) == [])
        objs_null_staff = {
            1: {"building": "building_trade_center", "state": 10, "staffing": None},
        }
        check("贸易中心 staffing=None 时资格校验不抛异常返回 False",
              S._has_shelf_export_candidate({}, _ShelfCtx({10: st_mixed}, objs_null_staff),
                                            {"id": 1}, {1: "building_trade_center"}, objs_null_staff) is False)
    finally:
        S.build_goods_map = orig_gm
        S._load_goods_chain = orig_chain
        S._load_consumer_goods = orig_cons
        S._pool_world_prices = orig_wp
        S._market_price_map = orig_mp
        S._load_loc_all = orig_loc
        S.currency_unit = orig_cur
        S._pool_building_text = orig_btxt
        S._pool_flavor_lines = orig_fl
        S._pool_shelf_importer = orig_imp
        S._pool_all_laws = orig_all_laws
        S._pool_country_objects = orig_c_objs
        S._labor_union_line = orig_lab
        S.person_names_block = orig_pnb
        S._pool_shelf_hub_zh = orig_hub

    # 7.4 _load_goods_chain() 真实解析测试: base_inputs 仅取默认/无科技 PM, 不混入电动/mod 原料
    with tempfile.TemporaryDirectory() as td:
        b_dir = os.path.join(td, "buildings")
        pmg_dir = os.path.join(td, "pmg")
        pm_dir = os.path.join(td, "pm")
        os.makedirs(b_dir)
        os.makedirs(pmg_dir)
        os.makedirs(pm_dir)
        with open(os.path.join(b_dir, "01.txt"), "w", encoding="utf-8") as f:
            f.write("""
building_textile_mill = {
    building_group = bg_light_industry
    production_method_groups = {
        pmg_base_building_textile_mill
        pmg_luxury_clothes
    }
}
""")
        with open(os.path.join(pmg_dir, "01.txt"), "w", encoding="utf-8") as f:
            f.write("""
pmg_base_building_textile_mill = {
    production_methods = {
        pm_handsewn_clothes
        pm_electric_sewing_machines
    }
}
pmg_luxury_clothes = {
    production_methods = {
        pm_no_luxury_clothes
        pm_craftsman_sewing
    }
}
""")
        with open(os.path.join(pm_dir, "01.txt"), "w", encoding="utf-8") as f:
            f.write("""
pm_handsewn_clothes = {
    building_modifiers = {
        workforce_scaled = {
            goods_input_fabric_add = 20
            goods_output_clothes_add = 25
        }
    }
}
pm_electric_sewing_machines = {
    unlocking_technologies = { electrical_generation }
    building_modifiers = {
        workforce_scaled = {
            goods_input_fabric_add = 40
            goods_input_dye_add = 10
            goods_input_electricity_add = 15
            goods_input_copper_add = 5
            goods_output_clothes_add = 80
        }
    }
}
pm_no_luxury_clothes = {
}
pm_craftsman_sewing = {
    building_modifiers = {
        workforce_scaled = {
            goods_input_silk_add = 10
            goods_output_luxury_clothes_add = 15
        }
    }
}
""")
        orig_gdirs = S._game_dirs
        orig_cache = S._GOODS_CHAIN_CACHE
        try:
            S._GOODS_CHAIN_CACHE = None
            S._game_dirs = lambda _base, sub: {
                "common/buildings": [b_dir],
                "common/production_method_groups": [pmg_dir],
                "common/production_methods": [pm_dir],
            }.get(sub, [])
            ch, ind = S._load_goods_chain()
            check("_load_goods_chain 识别衣物与高档衣物为工业品",
                  {"clothes", "luxury_clothes"} <= ind, str(ind))
            check("_load_goods_chain 衣物 base_inputs 仅含 fabric 不含电力/铜/染料",
                  ch["clothes"]["base_inputs"] == {"fabric"}, str(ch["clothes"]))
            check("_load_goods_chain 高档衣物 base_inputs 仅含 fabric 与 silk",
                  ch["luxury_clothes"]["base_inputs"] == {"fabric", "silk"}, str(ch["luxury_clothes"]))
        finally:
            S._game_dirs = orig_gdirs
            S._GOODS_CHAIN_CACHE = orig_cache

    print(f"\n结果: {PASS} 通过, {FAIL} 失败")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
