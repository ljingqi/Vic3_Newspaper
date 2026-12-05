# -*- coding: utf-8 -*-
"""本轮四问题回归: 采访来源/富户档位/贸易差额/约数清理。"""
import io
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import journal  # noqa: E402
import journal_save  # noqa: E402
import magazine  # noqa: E402
import style  # noqa: E402

PASS = 0
FAIL = 0


def check(name, got, want):
    global PASS, FAIL
    ok = got == want
    PASS += ok
    FAIL += not ok
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: got={got!r}"
          + ("" if ok else f" want={want!r}"))


DATA = {
    "player": "比利时", "capital": "布鲁塞尔", "year": 1855,
    "govt_key": "monarchy", "player_tag": "BEL",
    "top_sol_peer": {
        "region_name": "瓦隆尼亚", "division": "省", "hub_name": "列日",
        "workplace": "炼钢厂", "culture": "瓦隆", "religion": "天主教",
        "pop_type": "capitalists", "sol": 47,
    },
    "trade": {
        "status": "入超", "balance_value": 1248131.04,
        "exports": [{"name": "纸张", "share": 22.6}],
        "imports": [{"name": "艺术品", "share": 19.2}],
    },
    "currency": "法郎",
    "exchange_rates": {"rates": {"法郎": {"rate": 307.3092},
                                 "英镑": {"rate": 16.0}}},
}


def main():
    # ---- 1. 约数清理: 只删约数, 保留词义 ----
    cases = [
        ("约47", "47"), ("约 47", "47"), ("约每4个月", "每4个月"),
        ("折合约0.7吨", "折合0.7吨"), ("约有", "有"), ("约达", "达"),
        ("约在1850年", "在1850年"), ("约一百", "一百"), ("约两万", "两万"),
        ("约半", "半"), ("约3.5%", "3.5%"), ("大约", ""),
        ("条约", "条约"), ("公约", "公约"), ("和约", "和约"),
        ("节约20%", "节约20%"), ("纽约", "纽约"), ("约克", "约克"),
        ("约束", "约束"), ("违约", "违约"), ("合约", "合约"),
        ("生计约处在富足安乐之境", "生计处在富足安乐之境"),
        ("衣物每月约添1件", "衣物每月添1件"),
        ("纽约市20万人", "纽约市20万人"),
        ("约克郡20万人", "约克郡20万人"),
    ]
    for src, want in cases:
        check(f"strip_approx {src!r}", journal.strip_approx(src), want)

    # ---- 2. 富户追踪对象: 档位独立一行, 无数字/约 ----
    peer = journal.render_peer(DATA)
    check("富户档位独立行", "- 生活水平富足安乐" in peer, True)
    check("富户追踪无数字", "47" in peer.split("\n")[0], False)
    check("富户无旧展示串", "【生活水平约" in peer, False)

    check("州情民生只留档位",
          journal._flavor_sol_band_only("- 省情·民生：当地民众生活水平约18.6（小康殷实）。"),
          "- 省情·民生：当地民众生活水平小康殷实。")

    # ---- 3. 贸易差额: 本币 + 英镑, 不写倍数 ----
    trade_line = journal._trade_lines(DATA)[0]
    check("贸易差额为逆差额", "逆差额" in trade_line, True)
    check("贸易差额本币", "383,562,151法郎" in trade_line, True)
    check("贸易差额英镑", "19,970,096英镑" in trade_line, True)
    check("贸易不写倍数", "倍" in trade_line, False)
    fallback = journal._trade_lines({"trade": {"status": "出超"}})[0]
    check("无金额只写状态", fallback, "- 对外贸易：出超")
    check("无金额不写倍数", "倍" in fallback, False)

    # ---- 4. 采访板块无来源行, 文风改为现场采访 ----
    st = dict(style._WEST_TIERS[1])
    st["sphere"] = "west"
    st["govt_category"] = "monarchy"
    for key in ("family", "peer", "unemployed"):
        msg = journal.build_section_messages(key, DATA, {}, None, "# 《测试报》",
                                             style=st)
        sys_msg, user_msg = msg[0]["content"], msg[1]["content"]
        check(f"{key} 无来源行", "- 本板块消息来源：" in user_msg, False)
        check(f"{key} 文风为现场采访", "记者亲赴现场采访" in sys_msg, True)
        check(f"{key} 无官源归属句", "消息归属在板块首段点明一次" in sys_msg, False)
    econ = journal.build_section_messages("econ", DATA, {}, None, "# 《测试报》",
                                          style=st)
    check("econ 仍有来源行", "- 本板块消息来源：" in econ[1]["content"], True)

    # ---- 5. 裸署名行剔除 ----
    check("裸署名行识别", journal._is_byline_line("本报记者 尤勒斯·德·赫林克"), True)
    check("正文记者叙述不误删", journal._is_byline_line("本报记者在街头采访了三人"), False)

    # ---- 6. 货架文与跨国企业文互斥 ----
    check("跨国企业已入池", "multinational" in journal_save.MAGAZINE_POOL_KEYS, True)
    check("跨国企业有构建器", "multinational" in journal_save._POOL_BUILDERS, True)
    check("跨国企业三板块", len(magazine.POOL["multinational"]["sections"]), 3)
    cands = ["shelf", "multinational", "railway", "service"]
    for year in (1848, 1855):
        picked = journal_save._drop_trade_twin(
            ["shelf", "multinational", "railway"], cands, 3, year)
        twins = [k for k in picked if k in ("shelf", "multinational")]
        check(f"{year} 互斥只剩一篇", len(twins), 1)
        check(f"{year} 互斥后仍三篇", len(picked), 3)
    only_twins = journal_save._drop_trade_twin(
        ["shelf", "multinational"], ["shelf", "multinational"], 3, 1855)
    check("无替补时只留一篇", len(only_twins), 1)
    check("无替补时确为货架文", only_twins[0] in ("shelf", "multinational"), True)

    # ---- 7. 出口货物按 POP 直接消费 / 生产设施消耗分流 ----
    check("衣物属POP直接消费", journal_save._pool_is_consumer_good("clothes"), True)
    check("工具不属POP直接消费", journal_save._pool_is_consumer_good("tools"), False)
    check("紧凑身份写法", journal_save._pool_pop_identity(
        "瓦隆", "天主教", "贵族", compact=True), "瓦隆天主教贵族")
    check("默认身份写法去括号统一为紧凑写法", journal_save._pool_pop_identity(
        "瓦隆", "天主教", "贵族"), "瓦隆天主教贵族")

    hq_req = next(s["req"] for s in magazine.POOL["multinational"]["sections"]
                  if s["key"] == "hq")
    check("总部提示词含家庭身份", "家庭身份" in hq_req, True)
    art_m = dict(magazine.POOL["multinational"], key="multinational")
    sec_cargo = next(s for s in art_m["sections"] if s["key"] == "cargo")
    d_con = dict(DATA, magazine={"multinational": {"sections": {
        "cargo": "出口商品：衣物；外国消费者：张三（居民消费）。"}}})
    u_con = magazine.build_section_messages(art_m, sec_cargo, d_con, "导言", "开篇")[1]["content"]
    check("消费品动态分流含外国消费者", "外国消费者" in u_con, True)
    check("消费品动态分流不含收货工厂", "收货工厂" in u_con, False)
    d_fac = dict(DATA, magazine={"multinational": {"sections": {
        "cargo": "出口商品：钢铁；收货工厂：甲厂（全部作为生产投入）；货运批次：一批。"}}})
    u_fac = magazine.build_section_messages(art_m, sec_cargo, d_fac, "导言", "开篇")[1]["content"]
    check("原料动态分流含收货工厂", "收货工厂" in u_fac, True)
    check("原料动态分流不含外国消费者", "外国消费者" in u_fac, False)
    check("货运提示词不再指定买主", "买主" in u_con and "买主" in u_fac, False)

    # ---- 8. 公司 assets 是所有权条目 id, 须解析到实际建筑 ----
    orig_entry = journal_save._ownership_entry
    ledger = {
        900: {"levels": 5, "identity": {"building": 437}, "building": 441},
        901: {"levels": 2, "identity": {"building": 437}, "building": 441},
        902: {"levels": 1, "identity": {"building": 11}, "building": 7864},
    }
    journal_save._ownership_entry = lambda _melted, oid: ledger.get(oid)
    try:
        rows = journal_save._company_asset_buildings(
            None, {"assets": [900, 901, 902, 903]}, 437)
    finally:
        journal_save._ownership_entry = orig_entry
    check("资产条目解析为实际建筑", [r[1] for r in rows], [441, 902, 903])
    check("资产按实际建筑去重", len(rows), 3)

    class _FacCtx:
        def __init__(self):
            self.country = {1: 10, 2: 11, 3: 10}

        def buildings_index(self, state_ids):
            objs = {
                1: {"state": 1, "staffing": 5, "goods_sales": 20,
                    "input_goods": {"goods": {"9": {"value": 2}}}},
                2: {"state": 2, "staffing": 5, "goods_sales": 30,
                    "input_goods": {"goods": {"9": {"value": 2}}}},
                3: {"state": 3, "staffing": 9, "goods_sales": 100,
                    "input_goods": {"goods": {"8": {"value": 2}}}},
            }
            return {}, {}, objs

        def state_object(self, sid):
            return {"country": self.country.get(sid)}

    got_fac = journal_save._pool_input_facility(
        _FacCtx(), {10: {"states": [1, 3]}, 11: {"states": [2]}},
        {10, 11}, 9, 25)
    check("只选消耗目标商品的工厂", got_fac[0] if got_fac else None, 2)
    got_fac2 = journal_save._pool_input_facility(
        _FacCtx(), {10: {"states": [1, 3]}, 11: {"states": [2]}},
        {10, 11}, 9, 25, exclude_cids=(11,))
    check("排除生产国后仍取目标设施", got_fac2[0] if got_fac2 else None, 1)

    print(f"\n结果: {PASS} 通过, {FAIL} 失败")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
