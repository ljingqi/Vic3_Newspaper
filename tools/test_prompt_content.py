#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""问题回归: 提示词内容去重/去空、条约 19 世纪化、移民接入、眷属收入。

用法: python tools/test_prompt_content.py
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import journal
import style

FAIL = []


def check(cond, msg):
    if not cond:
        FAIL.append(msg)
        print(f"  FAIL  {msg}")
    return cond


def _style():
    cfg = {"style_system": "legacy", "newspaper_style": journal.DEFAULT_STYLE}
    return journal.resolve_style(cfg)


def _base_data(**kw):
    d = {
        "player": "教宗国", "capital": "罗马", "year": 1839,
        "govt": "theocracy", "currency": "里拉", "date": "1839.2.27",
        "gdp": 1130724529, "pop": 2747406, "sol": 9.58, "literacy": 34.81,
        "infamy": 0, "rivals": [], "treaties": [], "subjects": [], "pacts": [],
        "powers": [], "events": [], "states": [],
    }
    d.update(kw)
    return d


def test_empty_diplo():
    txt = journal.render_diplo(_base_data())
    for bad in ("宿敌：(无)", "本国条约：(无数据)", "附庸国：(无)", "其他外交行动：(无)"):
        check(bad not in txt, f"空外交数据仍输出 {bad}")


def test_section_header_once():
    d = _base_data()
    mast = "# 《罗马教廷公报》\n国名：教宗国｜都城：罗马｜年份：1839年"
    msgs = journal.build_section_messages("comment", d, {"style_system": "legacy",
                                                        "newspaper_style": journal.DEFAULT_STYLE},
                                          [], mast)
    u = msgs[1]["content"]
    check(u.startswith("抬头如下"), "板块 user 消息仍以重复的「本期报纸」变量行开头")
    check(u.count("# 《罗马教廷公报》") == 1, "抬头标题出现多次")
    check(u.count("国名：教宗国｜都城：罗马｜年份：1839年") == 1,
          "抬头信息行出现多次")


def test_full_name_dedup():
    st = _style()
    d = _base_data()
    msgs = journal.build_masthead_messages(d, st)
    check("合并政体后的正式国名" not in msgs[1]["content"],
          "国名与正式国名相同时仍输出括注")
    check("【国名】教宗国" in msgs[1]["content"], "国名行未写正式全名")
    d2 = _base_data(player="普鲁士", capital="柏林", govt="monarchy")
    full = journal.full_country_name(
        "普鲁士", journal.GOVT_NAMES.get(d2["govt"], d2["govt"]),
        d2.get("govt_law"))
    msgs2 = journal.build_masthead_messages(d2, st)
    check("合并政体后的正式国名" not in msgs2[1]["content"],
          "正式国名与通称不同时仍保留括注")
    check(f"【国名】{full}" in msgs2[1]["content"],
          f"国名行未直接给正式全名: {msgs2[1]['content']}")


def test_history_table():
    d = _base_data()
    d["pop_cultures"] = [{"name": "南意大利", "pct": 68.9}]
    d["pop_religions"] = [{"name": "catholic", "pct": 99.8}]
    hist = [dict(d, year=1838)]
    lines = journal.render_history_table(d, hist).splitlines()
    check(lines[1].startswith("| 年份 |"), "历史表首行不是表头")
    check(lines[2].startswith("| --- |"), "历史表缺少 Markdown 分隔行")
    for ln in lines[3:]:
        check(bool(ln.strip()), "历史表存在空数据行")


def test_ownership_skip():
    s = ("教宗视察了位于罗马涅省的金融区"
         "（该建筑物完全由本楼从业者所有（从业者以资本家、店主为主））")
    out = journal._strip_redundant_ruler_ownership(s)
    check("本楼从业者" not in out, "金融区活动仍保留冗余所有权说明")
    check(journal._ownership_lines_for_workplace({"summary": "x"}, "金融区") == [],
          "金融区采访仍输出所有权行")


def test_migration_lines():
    txt = "\n".join(journal._migration_fact_lines({
        "states": [
            {"name": "拉齐奥", "emigration": {
                "weekly": 0.0128,
                "to_states": [{"state": 1082, "name": "翁布里亚"}]}},
            {"name": "翁布里亚", "immigration": {
                "weekly": 0.02,
                "from_states": [{"state": 261, "name": "拉齐奥"}]}},
        ]}))
    check("移民动向" in txt and "拉齐奥" in txt and "翁布里亚" in txt,
          "州级迁移数据未接入社会板块")
    check("\n".join(journal._migration_fact_lines({})) == "",
          "无迁移数据时仍输出移民行动")


def test_treaty_period_text():
    d = _base_data(treaties=[{
        "name": "测试条约", "first_name": "甲国", "second_name": "乙国",
        "date": "1840.1.2.3",
        "articles": [
            {"article": "trade_privilege", "from": "甲国", "to": "乙国",
             "natural": "乙国从甲国获得贸易特权"},
            {"article": "trade_privilege", "from": "乙国", "to": "甲国",
             "natural": "甲国从乙国获得贸易特权"},
        ]}])
    txt = journal.render_diplo(d)
    check(txt.count("最惠国待遇") == 1, "双向贸易特权未合并为一行")
    check("贸易特权" not in txt, "条约仍使用游戏词「贸易特权」")
    check("互相给予最惠国待遇" in txt, "双向贸易特权未写成互相给予")


def test_dependent_income_label():
    lines = journal._family_budget_lines(
        {"children_count": 1, "wife_works": False,
         "budget_rates": {"wage": 1.0, "dependent": 2.0}}, "里拉")
    txt = "\n".join(lines)
    check("受抚养收入" not in txt, "账本仍使用「受抚养收入」")
    check("眷属收入" in txt, "账本未使用「眷属收入」")


def test_ad_report_date():
    d = _base_data(year=1851, date="1851.10.12",
                   techs=["蒸汽机"], tech_keys=["steam_engine"])
    facts = journal.render_ads(d, [])
    check("本期出版日期：1851年10月12日" in facts,
          f"广告资料未给出本期出版日期: {facts}")
    cfg = {"style_system": "legacy", "newspaper_style": journal.DEFAULT_STYLE}
    msgs = journal.build_section_messages("ads", d, cfg, [], "# 《测试报》")
    check("本期出版日期：1851年10月12日" in msgs[1]["content"],
          "广告提示词未给出本期出版日期")
    check("1836年7月1日" not in repr(style.NEWSPAPER_STYLES),
          "文风提示词仍写死 1836 年示例")


def test_war_goal_merge():
    goals = [
        {"type": "annex_country", "holder": 1, "holder_zh": "太平天国",
         "target": 2, "target_zh": "大清", "state": 911,
         "nl": "太平天国要求吞并大清"},
        {"type": "annex_country", "holder": 2, "holder_zh": "大清",
         "target": 1, "target_zh": "太平天国", "state": 934,
         "nl": "大清要求吞并太平天国"},
        {"type": "humiliation", "holder": 1, "holder_zh": "太平天国",
         "target": 3, "target_zh": "英国", "nl": "太平天国要求羞辱英国"},
    ]
    lines = journal.war_goal_lines(goals)
    check(len(lines) == 2, f"镜像吞并未合并: {lines}")
    check("太平天国与大清互求吞并" in lines, f"合并句缺失: {lines}")
    check("大清要求吞并太平天国" not in lines, f"镜像行仍在: {lines}")


def main():
    for fn in (test_empty_diplo, test_section_header_once, test_full_name_dedup,
               test_history_table, test_ownership_skip, test_migration_lines,
               test_treaty_period_text, test_dependent_income_label,
               test_ad_report_date, test_war_goal_merge):
        print(f"[{fn.__name__}]")
        fn()
    if FAIL:
        print(f"共 {len(FAIL)} 项失败")
        return 1
    print("全部通过 (去空/抬头/国名/历史表/所有权/迁移/条约/眷属收入)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
