#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""读者来信板块与上一期报纸联动回归测试 (tools/test_letters_section.py)。"""
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import journal  # noqa: E402
import prompt_engine as PE  # noqa: E402
import style as ST  # noqa: E402

FAIL = []


def check(cond, msg):
    if cond:
        print(f"  PASS  {msg}")
    else:
        FAIL.append(msg)
        print(f"  FAIL  {msg}")
    return cond


def main():
    cfg = journal.load_config()
    print("[1] 风格与板块定义覆盖")
    keys = [s[0] for s in journal.SECTION_DEFS]
    check("letters" in keys, "SECTION_DEFS 包含 letters")
    check(keys.index("comment") < keys.index("letters") < keys.index("ads"),
          "letters 位于 comment 与 ads 之间")
    check("letters" not in journal._BYLINE_SECTIONS, "letters 不强制附记者署名")
    for tid in (1, 2, 3, 4):
        check(bool(ST.NEWSPAPER_STYLES[tid]["section_titles"].get("letters")),
              f"legacy style {tid} 含 letters 标题")
    for tid in (1, 2, 3, 4, 5):
        check(bool(ST.MODERNITY_TIERS[tid]["section_titles"].get("letters")),
              f"dynamic tier {tid} 含 letters 标题")
    check("letters" in ST.SECTION_MATERIAL_GUIDES, "SECTION_MATERIAL_GUIDES 含 letters")

    print("[2] 法兰西 1879 实测上一期报纸(1878)摘要提取与跨年对照")
    r78_p = os.path.join(ROOT, "output", "法兰西", "data", "raw_1878.json")
    r79_p = os.path.join(ROOT, "output", "法兰西", "data", "raw_1879.json")
    if os.path.isfile(r78_p) and os.path.isfile(r79_p):
        r78 = json.load(open(r78_p, encoding="utf-8"))
        r79 = json.load(open(r79_p, encoding="utf-8"))
        r79["output_dir"] = "法兰西"
        dig = journal.extract_prev_newspaper_digest(r79, cfg=cfg, history=[r78])
        check(dig is not None, "成功读取 output/法兰西/报纸/报纸_1878.md")
        check("1878年第51期" in dig["issue_str"], f"上期期号精准计算为日历周: {dig['issue_str']}")
        check(dig["paper_name"] == "巴黎共和思潮", f"上期报名提取正确: {dig['paper_name']}")
        check(len(dig["lead_excerpt"]) >= 40, f"上期头版摘录非空 ({len(dig['lead_excerpt'])}字)")
        check(any("秘密警察" in c for c in dig["contrasts"]), f"捕捉 1878→1879 秘密警察落地对比: {dig['contrasts']}")

        facts79 = journal.render_letters(r79, history=[r78], cfg=cfg)
        check("呼应本报上期《巴黎共和思潮》1878年第51期" in facts79, "L1 跨期联动素材完整注入")
        check("【本封附编者简复】" in facts79, "L6 编者简复标记注入")
        check("1. 来信主题" in facts79 and "3. 来信主题" in facts79, "每期稳定编选 3 封异质来信")

        # 验证 build_section_messages("letters", ...) 全链路与零负向词
        st79 = journal.resolve_style(cfg, r79)
        msgs = journal.build_section_messages("letters", r79, cfg, [r78], "# 《巴黎共和思潮》", style=st79)
        sys_txt, usr_txt = msgs[0]["content"], msgs[1]["content"]
        forbid = re.compile(r"不要|请勿|禁止|避免|切勿|不得|严禁|不可|勿|不另")
        check(not forbid.search(sys_txt), "letters system 消息零负向词")
        check(not forbid.search(usr_txt.split("本期采写材料：")[0]), "letters user 约稿单零负向词")
        check("读者来信" in usr_txt or "来函" in usr_txt, "letters 约稿单带入风格标题")

    print("[3] 首年无上期报纸优雅降级（法兰西 1836）")
    r36_p = os.path.join(ROOT, "output", "法兰西", "data", "raw_1836.json")
    if os.path.isfile(r36_p):
        r36 = json.load(open(r36_p, encoding="utf-8"))
        r36["output_dir"] = "法兰西"
        dig36 = journal.extract_prev_newspaper_digest(r36, cfg=cfg, history=[])
        check(dig36 is None, "1836 首年无上期报纸返回 None")
        facts36 = journal.render_letters(r36, history=[], cfg=cfg)
        check("呼应本报上期" not in facts36 and "时局初评" in facts36, "首年自动切换时局初评、不空指上期")

    print("[4] 5 档言论自由法律对来信立场基调控制")
    d_base = {"year": 1879, "player": "测试国", "capital": "京都", "sol": 12.0, "literacy": "50%",
              "states": [{"name": "州甲"}, {"name": "州乙"}, {"name": "州丙"}, {"name": "州丁"}]}
    for fs, kw in [
        ("law_outlawed_dissent", "拥护朝政"),
        ("law_censorship", "恭谨委婉"),
        ("law_right_of_assembly", "两派观点并列"),
        ("law_free_speech", "锋芒犀利"),
    ]:
        d = dict(d_base, free_speech_law=fs)
        f_txt = journal.render_letters(d, history=[], cfg=cfg)
        check(kw in f_txt, f"{fs} → 命中基调关键词「{kw}」")

    print("[5] 写信人职业州级设施门控（无铁路/无电厂零生成，有设施可正常命中）")
    no_fac_states = [
        {"name": "东豪萨兰", "region": "STATE_EAST_HAUSALAND", "facilities": []},
        {"name": "外豪萨兰", "region": "STATE_OUTER_HAUSALAND", "facilities": []},
        {"name": "豪萨兰", "region": "STATE_HAUSALAND", "facilities": []},
        {"name": "博尔努", "region": "STATE_BORNU", "facilities": []},
    ]
    leaked_no_fac = []
    for yr in range(1836, 1936):
        d = {
            "year": yr, "player": "索科托", "capital": "索科托", "sol": 7.5,
            "literacy": "15%", "fiscal": {"balance_pct_gdp": -12.0},
            "political_movements": [{"name": "传统运动", "support_pct": 20.0}],
            "trade": {"status": "顺差"}, "states": no_fac_states,
            "map": {"railways": []},
        }
        txt = journal.render_letters(d, history=[], cfg=cfg)
        for bad in ("铁路站务员", "铁路工务段职工", "电厂值班技工", "电厂老技师",
                    "电厂检修工", "码头领班", "航运代理", "厂区老技工", "小股东"):
            if bad in txt:
                leaked_no_fac.append((yr, bad))
    check(not leaked_no_fac, f"无设施州 100 年零生成铁路/电厂/码头/厂区/股东职业（泄露={leaked_no_fac[:5]}）")

    full_fac_states = [
        {"name": "勃兰登堡", "region": "STATE_BRANDENBURG",
         "facilities": ["railway", "power_plant", "port", "factory"]},
        {"name": "莱茵兰", "region": "STATE_RHINELAND",
         "facilities": ["railway", "power_plant", "port", "factory"]},
        {"name": "西里西亚", "region": "STATE_SILESIA",
         "facilities": ["railway", "power_plant", "port", "factory"]},
        {"name": "波美拉尼亚", "region": "STATE_POMERANIA",
         "facilities": ["railway", "power_plant", "port", "factory"]},
    ]
    hit_rail = hit_power = hit_port = False
    for yr in range(1860, 1930):
        d = {
            "year": yr, "player": "普鲁士", "capital": "柏林", "sol": 14.0,
            "literacy": "75%", "fiscal": {"balance_pct_gdp": -3.0},
            "political_movements": [{"name": "自由运动", "support_pct": 18.0}],
            "stock_market": {"exchange_index": 120.0, "companies": [{"name": "克虏伯"}]},
            "states": full_fac_states,
        }
        txt = journal.render_letters(d, history=[], cfg=cfg)
        if "铁路站务员" in txt or "铁路工务段职工" in txt:
            hit_rail = True
        if "电厂值班技工" in txt or "电厂老技师" in txt or "电厂检修工" in txt:
            hit_power = True
        if "码头领班" in txt or "航运代理" in txt:
            hit_port = True
    check(hit_rail and hit_power and hit_port,
          f"有设施州可自然命中铁路({hit_rail})/电厂({hit_power})/港口({hit_port})职工")

    for yr in (1842, 1845):
        rp = os.path.join(ROOT, "output", "索科托", "data", f"raw_{yr}.json")
        if os.path.isfile(rp):
            rd = json.load(open(rp, encoding="utf-8"))
            txt = journal.render_letters(rd, history=[], cfg=cfg)
            check("铁路站务员" not in txt and "电厂" not in txt,
                  f"索科托实测 raw_{yr}.json 零铁路站务员与电厂职工")

    print(f"\n汇总: 失败 {len(FAIL)} 项")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
