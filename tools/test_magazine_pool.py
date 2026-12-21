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

    print(f"\n结果: {PASS} 通过, {FAIL} 失败")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
