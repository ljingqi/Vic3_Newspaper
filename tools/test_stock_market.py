#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""股市动态离线回归: 国家级公司 + 地方企业 + 跨年价格续算 + ±45% 钳制
+ 东亚/西方命名风格 + 发行定价(州产出×系数÷股数) + 市值加权交易所指数
+ 企业登记簿 + 年度并购/退市/新设事件 + note 修复
+ 月K化 (v11): 12 根月K线聚合年K线 (可控随机数, 末月收=现价, 确定性)。"""
import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import journal  # noqa: E402
import journal_save as js  # noqa: E402

MELT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "melt.json")
TEST_CIDS = (1, 4, 25)  # 存档中持有公司的国家


def _assert_monthly(rec, tag):
    """月K断言: 恰 12 根; 逐月 开=上月收、高≥max(开,收)、低≤min(开,收);
    年K open/close 与首/末月一致 (取整容差), high/low = 月高最大/月低最小。"""
    monthly = rec.get("monthly") or []
    assert len(monthly) == 12, (tag, len(monthly))
    for i, m in enumerate(monthly):
        assert m["m"] == i + 1, (tag, m)
        assert m["open"] > 0 and m["close"] > 0, (tag, m)
        if i > 0:
            assert abs(m["open"] - monthly[i - 1]["close"]) < 0.011, (
                tag, i, m, monthly[i - 1])
        assert m["high"] >= max(m["open"], m["close"]) - 0.011, (tag, m)
        assert m["low"] <= min(m["open"], m["close"]) + 0.011, (tag, m)
    assert abs(rec["open"] - monthly[0]["open"]) < 0.11, (tag, rec, monthly[0])
    assert abs(rec["close"] - monthly[-1]["close"]) < 0.11, (tag, rec, monthly[-1])
    assert rec["high"] == round(max(m["high"] for m in monthly), 1), (tag, rec)
    assert rec["low"] == round(min(m["low"] for m in monthly), 1), (tag, rec)


def main():
    data = io.open(MELT, "rb").read()
    ctx = js.SaveContext(data)
    checked = 0
    for cid in TEST_CIDS:
        country = js._find_country_by_id(data, cid)
        if not country:
            continue
        snap = js.extract_full_snapshot(data, cid=cid, ctx=ctx)
        if "stock_exchange" not in (snap.get("tech_keys") or []):
            snap["tech_keys"] = (snap.get("tech_keys") or []) + ["stock_exchange"]
        sm = js._stock_market_data(data, snap, ctx, country, cid)
        if not sm:
            continue
        checked += 1
        comps = sm.get("companies") or []
        assert comps, "股市板块无公司"
        kinds = {c["kind"] for c in comps}
        assert "national" in kinds, "缺少国家级公司"
        n_local = sum(1 for c in comps if c["kind"] == "local")
        assert n_local <= js._journal.load_config().get("stock_local_enterprise_count", 5), n_local
        names = [c["name"] for c in comps]
        assert len(names) == len(set(names)), "企业名重复"
        style = js._country_enterprise_style(snap.get("player"))
        # 首年: 现价=发行价>0, 涨跌 None, note 新设上市; 地方企业带登记簿
        for c in comps:
            assert (c.get("price") or 0) > 0, c
            assert (c.get("issue_price") or 0) > 0, c
            assert (c.get("shares") or 0) > 0, c
            assert c["price"] == c["issue_price"], c
            assert c["change_pct"] is None, c
            assert c["note"], c
            if c["kind"] == "local":
                assert c.get("enterprise_id"), c
                assert c.get("founded_year") == snap.get("year"), c
                assert c.get("name_history"), c
                assert isinstance(c.get("merges"), list), c
            # 月K: 开市年 12 月平盘路径 (开=收=发行价附近), 聚合与年K一致
            _assert_monthly(c, c.get("name"))
        # 命名风格与国别一致 (东亚国家不得出现西方姓氏模板)
        if style == "east":
            west_sur = set(js._ENTERPRISE_WEST_SURNAMES)
            for c in comps:
                if c["kind"] != "local":
                    continue
                base = c["name"]
                assert not any(base.startswith(s) for s in west_sur), (
                    f"东亚风格混入西方姓氏: {base}")
        # 交易所指数: 首年 100, 无涨跌
        ex = sm.get("exchange_index") or {}
        assert ex.get("close") == 100.0, ex
        assert ex.get("change_pct") is None, ex
        assert all(ex.get(k) is not None for k in ("open", "high", "low")), ex
        _assert_monthly(ex, "exchange_index")
        # 跨年: 价格续算、涨跌 ±45% 内、指数连续、note 不再携带「新设上市」
        fake_prev = {"stock_market": sm, "state_social": snap.get("state_social") or {}}
        sm2 = js._stock_market_data(data, snap, ctx, country, cid, prev_snap=fake_prev)
        assert sm2 and sm2.get("first_year") is False
        prev_by_name = {c["name"]: c for c in comps}
        for c in sm2["companies"]:
            assert c["change_pct"] is not None, c
            assert -45.0 <= c["change_pct"] <= 45.0, c
            assert (c.get("price") or 0) > 0, c
            prev = prev_by_name.get(c["name"]) or {}
            if prev:
                expect = prev["price"] * (1.0 + c["change_pct"] / 100.0)
                # 价格与涨跌幅各自四舍五入 (分 / 0.1%), 反推会有微小漂移
                tol = prev["price"] * 0.0005 + 0.011
                assert abs(c["price"] - expect) <= tol, (
                    c["name"], c["price"], expect, tol)
            if c["kind"] == "local":
                assert c["note"] is None, f"非首年不应再标新设上市: {c}"
            _assert_monthly(c, c.get("name"))
        ex2 = sm2.get("exchange_index") or {}
        assert ex2.get("close") and ex2.get("close") > 0, ex2
        assert ex2.get("change_pct") is not None, ex2
        _assert_monthly(ex2, "exchange_index")
        # 事件为列表
        assert isinstance(sm2.get("events"), list)
        # 月K确定性: 同年同股两次生成逐位一致
        for c in comps[:1]:
            o, cl = c.get("open"), c.get("close")
            if o and cl:
                a1, m1 = js._stock_monthly_ohlc(c["name"], snap.get("year"), o, cl)
                a2, m2 = js._stock_monthly_ohlc(c["name"], snap.get("year"), o, cl)
                assert a1 == a2 and m1 == m2, "月K确定性失败"
        print(f"OK: {snap.get('player')} (style={style}) 国家公司 "
              f"{sum(1 for c in comps if c['kind']=='national')} 家, "
              f"地方企业 {n_local} 家; 首年指数 {ex.get('close')}, "
              f"次年指数 {ex2.get('close')} ({ex2.get('change_pct')}%); "
              f"事件 {len(sm2.get('events') or [])} 条")
    assert checked >= 1, "测试存档中没有可用的股市样本"

    # 大盘概况程序化 (2026-09 问题④): 按盘面择词, 0 家方向不写, 首年不另出概况行
    print("\n[大盘概况分支]")
    cases = [
        ("开市首年", {"first_year": True, "advancers": 0, "decliners": 0,
                      "avg_change": None, "top_gainer": None, "top_loser": None}, None),
        ("全平", {"first_year": False, "advancers": 0, "decliners": 0,
                  "avg_change": 0.0, "top_gainer": None, "top_loser": None}, "持平"),
        ("只涨", {"first_year": False, "advancers": 6, "decliners": 0,
                  "avg_change": 12.1, "top_gainer": "甲公司", "top_loser": None},
         "6家上涨、无一下跌"),
        ("只跌", {"first_year": False, "advancers": 0, "decliners": 4,
                  "avg_change": -3.3, "top_gainer": None, "top_loser": "乙公司"},
         "4家下跌、无一家上涨"),
        ("有涨有跌", {"first_year": False, "advancers": 3, "decliners": 2,
                      "avg_change": 1.2, "top_gainer": "甲", "top_loser": "乙"},
         "3家上涨、2家下跌"),
    ]
    for name, sm, want in cases:
        got = journal._market_summary_text(sm, {"capital": "测试城"})
        if want is None:
            assert got is None, f"{name}: 期望不出概况行, got={got!r}"
        else:
            assert got and want in got, f"{name}: {got!r} 不含 {want!r}"
            assert "0家" not in got and "0 家" not in got, f"{name}: 出现零家数: {got!r}"
        print(f"  OK: {name} -> {got}")

    # render_stock 事实串: 任何盘面都不含「0 家上涨/0 家下跌」
    for sm in ({"first_year": True, "year": 1840, "advancers": 0, "decliners": 0,
                "exchange_index": {"close": 100.0}, "companies": []},
               {"first_year": False, "year": 1841, "advancers": 6, "decliners": 0,
                "avg_change": 12.1, "top_gainer": "甲",
                "exchange_index": {"close": 112.1, "change_pct": 12.1},
                "companies": []}):
        txt = journal.render_stock({"stock_market": sm, "capital": "测试城",
                                    "currency": "里拉"})
        assert "0 家" not in txt and "0家" not in txt, f"事实串含零家数:\n{txt}"
    print("  OK: render_stock 事实串无零家数")

    print("OK: 股市动态回归通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
