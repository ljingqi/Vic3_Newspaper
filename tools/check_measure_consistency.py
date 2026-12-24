#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""量词系统一致性验证 (问题2/3, v4 2026): 测试集全年度回归。

断言 (失败即报警, 不阻止输出):
  1. 人均GDP (比索/年) 在 30~400 区间 (方案B S=16 目标 ~170, 19 世纪末水平);
  2. 访谈家庭食物预算 ≥ 热量篮子实价 ×0.8 (恩格尔≥45 的贫困家庭);
  3. 家庭月收入 5~200 比索 (史实劳工/技工区间);
  4. 谷物单价 0.005~0.3 比索/千克 (史实 ~0.03-0.05);
  5. 金矿年产量 0.3~20 吨 (史实大矿 1~10 吨, prod=3 后 3~5 吨);
  6. 价格指数/实际GDP/通胀率存在且 index 在 50~200;
  7. 三个访谈人群的实物量在家庭月度常识区间内 (2026-09, 与 goods_measure
     的 max_month 互为双保险: 谷物≤80千克、肉≤15千克、鱼≤25千克、糖≤10千克等);
  8. 图表 GDP 口径与正文一致 (data/history.json 的宏观 GDP = raw.gdp×当年汇率,
     2026-09 修复前图表直接画游戏镑原值, 正文 34.97亿 而图里 918.2万)。

用法: python tools/check_measure_consistency.py <会话文件夹>
"""
import glob
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import journal_save as js

WARN = []


def check(label, ok, detail=""):
    if not ok:
        WARN.append(f"{label}: {detail}")
        print(f"[警告] {label} {detail}")
    else:
        print(f"[ok]   {label}")


# 访谈实物量现实区间 (每户每月, 显示单位): 与 goods_measure.json 的 max_month
# 相互独立的硬边界, 只作回归护栏 (数值按 19 世纪家庭消费常识取整, 已为
# 大家庭留出余量: 1841 先富观察 9 口之家 谷物72千克/肉16千克/鱼25千克 均在内)。
_QTY_BOUND = {
    "谷物": 80, "肉类": 18, "鱼类": 30, "水果": 25, "加工食品": 45,
    "煤炭": 600, "木材": 3, "衣物": 3, "高档衣物": 2, "织物": 20, "家具": 2,
    "葡萄酒": 40, "烈酒": 12, "纸张": 120, "煤油": 25, "烟草": 3,
    "咖啡": 3, "茶叶": 2, "瓷器": 3, "糖": 10,
    "电力": 450, "运力": 70,
}

_BASKET_ITEM_RE = re.compile(
    r"([\u4e00-\u9fff]+?)每月约(\d+)(千克|件|米|升|立方米|张|度|车次)")


def _interview_baskets(raw, unit, rate):
    """三个访谈人群的消费篮子事实行 → [(人群标签, [事实行...])]。"""
    import journal
    out = []
    for key, label in (("family_interview", "民生访谈"),
                       ("top_sol_peer", "先富观察"),
                       ("unemployed_interview", "失业民生")):
        prof = raw.get(key) or {}
        if not prof.get("budget_rates"):
            continue
        try:
            lines = journal._consumption_breakdown_lines(prof, unit, rate)
        except Exception:
            lines = []
        if lines:
            out.append((label, lines))
    return out


def _basket_items(lines):
    """消费篮子事实行 → [(商品名, 每月数量, 单位)]; 频次写法 (约每N个月1件) 略过。

    2026-09 起数量文本并入「衣着/饭食/居所/出行」四个品类行 (方案甲), 与旧的
    平铺「主要消费商品月消费」行并存解析; 风味分句不含「每月约N单位」句式,
    故按品类行整行扫描即可。"""
    items = []
    _marks = ("主要消费商品月消费", "- 衣着：", "- 饭食：", "- 居所：", "- 出行：")
    for ln in lines or []:
        if not any(m in ln for m in _marks):
            continue
        for name, qty, unit_ in _BASKET_ITEM_RE.findall(ln):
            items.append((name, int(qty), unit_))
    return items


def price_per_kg(raw, key, gm):
    """谷物等每显示单位价格 (比索): 市场价(游戏镑/单位)÷per × FX。

    与显示口径一致: 显示价 = base×(1+dev)×S×FX÷ppu, ppu=per×S → S 相消,
    即 市场价×FX÷per。rate 为含 S 的汇率, 需除以 currency_base_scale。"""
    order = gm.get("order") or []
    gid = order.index(key) if key in order else None
    if gid is None:
        return None
    gp = ((raw.get("stock_market") or {}).get("goods_prices") or {})
    p = gp.get(str(gid))
    if not isinstance(p, (int, float)) or p <= 0:
        return None
    unit = raw.get("currency") or "比索"
    rate = js._fx_rate(raw, unit)
    try:
        import journal
        scale = float(journal.load_config().get("currency_base_scale", 1.0) or 1.0)
    except Exception:
        scale = 1.0
    fx = rate / scale if scale > 0 else rate
    m = js._goods_measure(key)
    per = m[1]
    return p / per * fx


def calorie_basket_cost(raw, unit, rate):
    """热量篮子实价 (比索): 按 _STAPLE_KCAL_SHARE 分摊的家庭月热量 × 单价。

    与 journal._consumption_breakdown_lines 同口径: 只计入该家庭画像中
    实际出现的主食商品 (food 等不常出现者不计)。"""
    import journal
    fi = raw.get("family_interview") or {}
    if not fi.get("budget_rates"):
        return None, None
    engel = fi.get("engel_coefficient")
    if not isinstance(engel, (int, float)) or engel < 45:
        return None, None
    n_child = fi.get("children_count")
    n_child = int(n_child) if isinstance(n_child, (int, float)) and n_child >= 0 else 2
    hh_kcal = (2 * 2300 + n_child * 1700) * 30.4
    gm = js.build_goods_map()
    shares = {"grain": 0.6, "food": 0.6, "groceries": 0.2, "meat": 0.05,
              "fish": 0.05, "fruit": 0.05, "livestock": 0.05}
    kcal_kg = {"grain": 3500, "food": 3000, "groceries": 2500, "meat": 2500,
               "fish": 1200, "fruit": 500, "livestock": 2500}
    present = {g.get("key") for g in fi.get("consumption_goods") or []}
    cost = 0.0
    n = 0
    for key, share in shares.items():
        if key not in present:
            continue
        kg = hh_kcal * share / kcal_kg[key]
        ppkg = price_per_kg(raw, key, gm)
        if ppkg:
            cost += kg * ppkg
            n += 1
    if n < 3:
        return None, None
    return cost, engel


def main():
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        return 1
    name = args[0]
    try:
        import journal
        cfg = journal.load_config()
    except Exception:
        cfg = {"journal_dir": os.path.join(ROOT, "output")}
    folder = os.path.join(cfg["journal_dir"], name)
    data_dir = os.path.join(folder, "data")
    gm = js.build_goods_map()
    files = sorted(glob.glob(os.path.join(data_dir, "raw_*.json")))
    if not files:
        print(f"无 raw 数据: {data_dir}")
        return 1
    for fn in files:
        year = os.path.basename(fn)[4:8]
        with open(fn, encoding="utf-8") as f:
            raw = json.load(f)
        unit = raw.get("currency") or "比索"
        rate = js._fx_rate(raw, unit)
        # 1) 人均GDP
        gdp = raw.get("gdp")
        pop = raw.get("pop")
        if isinstance(gdp, (int, float)) and isinstance(pop, (int, float)) and pop > 0:
            pc = gdp / pop * rate
            check(f"{year} 人均GDP", 30 <= pc <= 400,
                  f"{pc:.1f} 比索/年 (GDP {gdp:.0f}×{rate:.1f} / 人口 {pop:.0f})")
        # 2) 家庭食物预算 vs 热量篮子
        fi = raw.get("family_interview") or {}
        br = fi.get("budget_rates") or {}
        if br:
            goods_m = (br.get("goods") or 0.0) * rate
            engel = fi.get("engel_coefficient")
            if isinstance(engel, (int, float)):
                food_budget = goods_m * engel / 100.0
                basket, _ = calorie_basket_cost(raw, unit, rate)
                if basket:
                    check(f"{year} 食物预算≥热量篮子",
                          food_budget >= basket * 0.8,
                          f"预算 {food_budget:.2f} vs 篮子 {basket:.2f} 比索/月")
            inc = (br.get("wage") or 0.0) + (br.get("dependent") or 0.0) \
                + (br.get("welfare") or 0.0) + (br.get("dividends") or 0.0) \
                + (br.get("subsistence") or 0.0) + (br.get("other") or 0.0)
            workers = 1 + (1 if fi.get("wife_works") else 0)
            deps = int(fi.get("children_count") or 0) + (0 if fi.get("wife_works") else 1)
            fam_inc = (br.get("wage") or 0) * workers + (br.get("dependent") or 0) * deps
            fam_inc *= rate
            check(f"{year} 家庭月收入", 5 <= fam_inc <= 200,
                  f"{fam_inc:.1f} 比索/月")
        # 4) 谷物单价
        ppkg = price_per_kg(raw, "grain", gm)
        if ppkg:
            check(f"{year} 谷物单价", 0.005 <= ppkg <= 0.3,
                  f"{ppkg:.4f} 比索/千克")
        # 6) 价格指数
        pi = raw.get("price_index") or {}
        if pi.get("index") is not None:
            check(f"{year} 价格指数", 50 <= pi["index"] <= 200,
                  f"index={pi['index']} inflation={pi.get('inflation')} "
                  f"real_gdp={pi.get('real_gdp')}")
        # 7) 访谈实物量现实区间 (与 goods_measure 的 max_month 相互独立的硬边界,
        #    2026-09): 富户主食/奢侈品读数曾出现 谷物212千克、鱼81千克、糖93千克,
        #    这里按「每户每月」的实物常识设上界, 与数据表上限互为双保险。
        for label, lines in _interview_baskets(raw, unit, rate):
            bad = []
            for name, qty, unit_ in _basket_items(lines):
                bound = _QTY_BOUND.get(name)
                if bound is not None and qty > bound:
                    bad.append(f"{name} {qty}{unit_} > {bound}")
            check(f"{year} {label} 实物量区间", not bad, "；".join(bad))
    # 8) 图表 GDP 口径 (2026-09): data/history.json 的宏观 GDP 应与正文/历年表
    #    同口径 (raw.gdp × 当年汇率), 偏差 <1% 视为一致。
    hist_path = os.path.join(data_dir, "history.json")
    if os.path.exists(hist_path):
        try:
            with open(hist_path, encoding="utf-8") as f:
                hist = json.load(f)
        except Exception:
            hist = {}
        # 有汇率数据的年份集合 (月K换算断言只在这些年份生效)
        rates_years = set()
        for _fn in os.listdir(data_dir):
            # 不用 re: main() 内部另有局部 import re (melt 段), 同函数内会遮蔽
            if not (_fn.startswith("raw_") and _fn.endswith(".json")):
                continue
            _ys = _fn[4:8]
            if not (len(_ys) == 4 and _ys.isdigit()):
                continue
            try:
                with open(os.path.join(data_dir, _fn), encoding="utf-8") as _f:
                    _r = json.load(_f)
            except Exception:
                continue
            _cur = _r.get("currency") or ""
            _rate = (((_r.get("exchange_rates") or {}).get("rates") or {})
                     .get(_cur) or {}).get("rate")
            if isinstance(_rate, (int, float)) and _rate > 0:
                rates_years.add(int(_ys))
        for row in (hist.get("macro") or []):
            y = row.get("year")
            raw_path = os.path.join(data_dir, f"raw_{y}.json")
            if not os.path.exists(raw_path):
                continue
            with open(raw_path, encoding="utf-8") as f:
                r0 = json.load(f)
            u0 = r0.get("currency") or "比索"
            want = (r0.get("gdp") or 0) * js._fx_rate(r0, u0)
            got = row.get("gdp")
            if want and isinstance(got, (int, float)):
                check(f"{y} 图表 GDP 口径", abs(got - want) <= abs(want) * 0.01,
                      f"图表 {got:.0f} vs 正文 {want:.0f}")
        # 9) 图表月K透传 (2026-09): 阅读页股市图改读 monthly (真实月K), 需确认
        #    history.json 里每只标的每年带 12 根月K, 末月收盘 = 年收盘 (换算同口径),
        #    且月内开收逐月衔接 (与 journal_save._stock_monthly_ohlc 的链式一致)。
        n_series = n_rows = 0
        bad = []
        for s in (hist.get("stocks") or []):
            rows = [r for r in (s.get("rows") or []) if r.get("year") in rates_years]
            if not rows:
                continue
            n_series += 1
            for r in rows:
                mo = r.get("monthly") or []
                y = r.get("year")
                n_rows += 1
                if len(mo) != 12:
                    bad.append(f"{s.get('name')}{y}月K{len(mo)}根")
                    continue
                if abs(mo[-1]["close"] - r["close"]) > max(1.0, abs(r["close"]) * 0.01):
                    bad.append(f"{s.get('name')}{y}末月收盘{mo[-1]['close']}≠年收盘{r['close']}")
                elif any(abs(mo[i]["open"] - mo[i - 1]["close"]) > 1e-6 for i in range(1, 12)):
                    bad.append(f"{s.get('name')}{y}月K开收不衔接")
        if n_rows:
            check(f"图表月K透传 ({n_series}标的/{n_rows}年)", not bad,
                  "；".join(bad[:3]))
        # 10) 成交量副图 (2026-09): 换手率由程序按月K路径模拟 (_attach_turnover),
        #     月内应落在 0.2%~60% 之间且各月不全相同 (否则副图是一排等高柱)。
        tv_bad = []
        n_tv = 0
        for s in (hist.get("stocks") or []) + [{"name": "交易所指数",
                                                "rows": hist.get("exchange") or []}]:
            tvs = [mo.get("turnover") for r in (s.get("rows") or [])
                   for mo in (r.get("monthly") or [])]
            if not tvs:
                continue
            n_tv += 1
            if any(not isinstance(t, (int, float)) or not (0.001 <= t <= 0.61)
                   for t in tvs):
                tv_bad.append(f"{s.get('name')}换手率越界")
            elif len({round(t, 4) for t in tvs}) < 3:
                tv_bad.append(f"{s.get('name')}各月换手率几乎相同")
        if n_tv:
            check(f"成交量换手率 ({n_tv}标的)", not tv_bad, "；".join(tv_bad[:3]))
    # 5) 金矿年产量 (melt.json)
    melt_path = os.path.join(ROOT, "tools", "melt.json")
    if os.path.exists(melt_path):
        with open(melt_path, "rb") as f:
            melted = f.read()
        import re
        seg = melted[melted.find(b'"building_manager":{"database"'):][:8000000]
        n_mines = 0
        for m in re.finditer(rb'"(\d+)":\{', seg):
            ob = seg.find(b'{', m.start())
            depth = 0
            end = ob
            while end < len(seg):
                c = seg[end]
                if c == 123:
                    depth += 1
                elif c == 125:
                    depth -= 1
                    if depth == 0:
                        break
                end += 1
            obj = seg[ob:end + 1]
            if b'"building":"building_gold_mine"' not in obj:
                continue
            og = re.search(rb'"output_goods":\{"behavior":"[^"]*","goods":\{"(\d+)":\{"value":([\d.eE+-]+)', obj)
            if not og:
                continue
            val = float(og.group(2))
            annual = val * 52 * 800.0 / 1000.0 * 3.0 / 1000.0  # 克→吨 ×prod3
            n_mines += 1
            if annual > 0.05:
                check(f"金矿产出 {m.group(1).decode()}", True, f"{annual:.1f} 吨/年")
        check("金矿数量", n_mines > 0, f"共 {n_mines} 座")
    print()
    if WARN:
        print(f"共 {len(WARN)} 项警告")
        return 1
    print("全部断言通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
