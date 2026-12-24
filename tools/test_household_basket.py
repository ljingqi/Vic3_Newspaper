#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""家庭消费基准篮子 (data/household_basket_by_sol.json) 回归测试 (2026-09)。

用法: python tools/test_household_basket.py
覆盖:
  1) 表可读 (无 BOM / 结构完整), 锚点覆盖 SoL 1~20;
  2) 生活水平梯度: 肉类/煤炭随 SoL 单调不减, 谷物先升后降 (最贫困者缺粮);
  3) 硬边界: SoL 1~20 × 子女 0~8 的全部实物量落在 check_measure_consistency
     的 _QTY_BOUND 之内 (与 max_month 相互独立的回归护栏);
  4) 封顶为饱和曲线: 单调递增、渐近上限、不同原始值不再压成同一读数;
  5) 实物量与金额脱钩: 同一 profile 把商品支出放大 20 倍, 表内商品读数不变;
  6) 表外商品仍走金额换算 (回退路径可用)。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import journal  # noqa: E402

PASS = 0
FAIL = 0

# 与 tools/check_measure_consistency.py 的 _QTY_BOUND 同一口径 (每户每月硬边界)
BOUND = {"谷物": 80, "肉类": 18, "鱼类": 30, "水果": 25, "加工食品": 45,
         "煤炭": 600, "木材": 3, "衣物": 3, "高档衣物": 2, "织物": 20,
         "家具": 2, "葡萄酒": 40, "烈酒": 12, "纸张": 120, "煤油": 25,
         "烟草": 3, "咖啡": 3, "茶叶": 2, "瓷器": 3, "糖": 10,
         "电力": 450, "运力": 70}
ZH = {"grain": "谷物", "food": "食品", "groceries": "加工食品", "meat": "肉类",
      "fish": "鱼类", "fruit": "水果", "coal": "煤炭", "wood": "木材",
      "fabric": "织物", "clothes": "衣物", "furniture": "家具", "sugar": "糖",
      "wine": "葡萄酒", "liquor": "烈酒", "coffee": "咖啡", "tea": "茶叶",
      "tobacco": "烟草", "opium": "鸦片", "paper": "纸张", "oil": "煤油",
      "porcelain": "瓷器", "glass": "玻璃", "luxury_clothes": "高档衣物",
      "luxury_furniture": "高档家具", "services": "服务", "electricity": "电力",
      "transportation": "运力"}


def check(name, got, want):
    global PASS, FAIL
    ok = got == want
    PASS += ok
    FAIL += not ok
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: got={got!r}"
          + ("" if ok else f" want={want!r}"))


def ae(kids):
    return journal._basket_adult_equivalents({"children_count": kids})


def main():
    tbl = journal._basket_table()
    check("基准篮子表可读", bool(tbl), True)
    if not tbl:
        print(f"\n结果: {PASS} 通过, {FAIL} 失败")
        return 1
    check("锚点覆盖 4~20", tbl["anchors"], [4.0, 8.0, 12.0, 16.0, 20.0])
    check("每锚点商品齐全",
          len({len(v) for v in tbl["per_ae"].values()}), 1)
    check("含成年当量系数", tbl["adult_weight"], 1.0)
    check("含子女当量系数", tbl["child_weight"], 0.6)

    # ---- 2) 生活水平梯度 ----
    a32 = ae(2)
    meat = [journal._basket_sol_qty("meat", s, a32) for s in range(1, 21)]
    coal = [journal._basket_sol_qty("coal", s, a32) for s in range(1, 21)]
    grain = [journal._basket_sol_qty("grain", s, a32) for s in range(1, 21)]
    clothes = [journal._basket_sol_qty("clothes", s, a32) for s in range(1, 21)]
    elec = [journal._basket_sol_qty("electricity", s, a32) for s in range(1, 21)]
    trans = [journal._basket_sol_qty("transportation", s, a32) for s in range(1, 21)]
    check("肉类随 SoL 单调不减",
          all(meat[i] <= meat[i + 1] + 1e-9 for i in range(19)), True)
    check("煤炭随 SoL 单调不减",
          all(coal[i] <= coal[i + 1] + 1e-9 for i in range(19)), True)
    check("成衣随 SoL 单调不减",
          all(clothes[i] <= clothes[i + 1] + 1e-9 for i in range(19)), True)
    check("电力随 SoL 单调不减",
          all(elec[i] <= elec[i + 1] + 1e-9 for i in range(19)), True)
    check("SoL20 家庭月用电在 50~400 度",
          50 <= elec[-1] <= 400, True)
    check("运力随 SoL 单调不减",
          all(trans[i] <= trans[i + 1] + 1e-9 for i in range(19)), True)
    check("SoL20 家庭月运力在 10~60 车次",
          10 <= trans[-1] <= 60, True)
    check("谷物自 SoL8 起随 SoL 递减",
          all(grain[i] >= grain[i + 1] - 1e-9 for i in range(7, 19)), True)
    check("最贫困者谷物低于温饱者 (缺粮)", grain[0] < grain[7], True)

    # ---- 3) 硬边界 ----
    viol = []
    for sol in range(1, 21):
        for kids in range(0, 9):
            a = ae(kids)
            for key, zh in ZH.items():
                q = journal._basket_sol_qty(key, sol, a)
                if q is None:
                    continue
                cap = journal._home_measure(key)[6]
                if cap:
                    q = journal._saturate(q, cap)
                if zh in BOUND and q > BOUND[zh]:
                    viol.append((sol, kids, zh, round(q, 1)))
    check("SoL×人口全组合不越 _QTY_BOUND", viol, [])

    # ---- 4) 封顶饱和 ----
    seq = [journal._saturate(v, 500) for v in (50, 100, 250, 400, 500, 800, 2000)]
    check("饱和曲线单调递增",
          all(seq[i] < seq[i + 1] for i in range(len(seq) - 1)), True)
    check("饱和值恒低于上限", all(v < 500 for v in seq), True)
    check("封顶不再产生同值 (500 vs 800 不等)", seq[4] != seq[5], True)
    check("远离上限时近似原值", round(journal._saturate(50, 500), 1), 49.8)
    check("上限缺失时原样返回", journal._saturate(1234.5, None), 1234.5)

    # ---- 5) 实物量与金额脱钩 ----
    base = {"sol": 12, "children_count": 2, "wife_works": False,
            "engel_coefficient": 50, "budget_rates": {"goods": 0.5},
            "consumption_goods": [
                {"key": "grain", "name": "谷物", "weight": 1.0, "dev_pct": 0.0},
                {"key": "meat", "name": "肉类", "weight": 0.6, "dev_pct": 0.0}]}
    rich = dict(base, budget_rates={"goods": 10.0})
    l1 = [ln for ln in journal._consumption_breakdown_lines(base, "里拉", 300.0)
          if "主要消费商品" in ln]
    l2 = [ln for ln in journal._consumption_breakdown_lines(rich, "里拉", 300.0)
          if "主要消费商品" in ln]
    check("收入放大 20 倍后表内读数不变", l1, l2)

    # ---- 6) 表外商品回退金额换算 ----
    d = {"sol": 12, "children_count": 2, "wife_works": False,
         "engel_coefficient": 50, "budget_rates": {"goods": 0.5},
         "consumption_goods": [
             {"key": "engines", "name": "发动机", "weight": 1.0, "dev_pct": 0.0}]}
    out = journal._consumption_breakdown_lines(d, "里拉", 300.0)
    check("表外商品仍有数量行",
          any("主要消费商品" in ln for ln in out), True)

    print(f"\n结果: {PASS} 通过, {FAIL} 失败")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
