#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""1.15 测试集四问题回归单测。

用法: python tools/test_115_four_fixes.py
覆盖: 统治者世次、政党 triggered_desc、州情速写单段/去重、POP 阶层推断。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import journal
import journal_save as js

PASS = 0
FAIL = 0


def check(name, got, want):
    global PASS, FAIL
    ok = got == want
    PASS += ok
    FAIL += not ok
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: got={got!r}"
          + ("" if ok else f" want={want!r}"))


def _char(regnal=16, first="Gregorius"):
    return {
        "name": "额我略·卡佩拉里",
        "first_name": first,
        "last_name": "Cappellari",
        "regnal_number": regnal,
        "culture_id": 18,
        "ideology": "ideology_theocrat",
        "template": "PAP_gregorius_cappellari",
        "culture": "北意大利",
        "religion": "天主教",
        "home_region": "威尼西亚",
    }


def test_regnal():
    check("中文世次 16", js._zh_regnal_number(16), "十六")
    check("中文世次 21", js._zh_regnal_number(21), "二十一")
    check("中文世次 101", js._zh_regnal_number(101), "一百零一")
    check("中文世次 111", js._zh_regnal_number(111), "一百一十一")
    ri = js._ruler_info(None, 1, 1, "gov_papacy", {1: _char()})
    check("教宗世次显示名", ri.get("display_name"), "额我略十六世")
    check("教宗世次标记", ri.get("regnal"), True)
    check("教宗全名保留", ri.get("name"), "额我略·卡佩拉里")
    first = js._ruler_info(None, 1, 1, "gov_papacy", {1: _char(regnal=1)})
    check("首任不显示世次", first.get("display_name"), "额我略·卡佩拉里")
    republic = js._ruler_info(
        None, 1, 1, "gov_presidential_democracy", {1: _char()})
    check("非世次政体保持全名",
          republic.get("display_name"), "额我略·卡佩拉里")
    check("报纸优先显示名",
          journal._ruler_name({"ruler": "额我略·卡佩拉里",
                               "ruler_display": "额我略十六世"}),
          "额我略十六世")


def _ctx(tag="PAP", cultures=("north_italian", "south_italian"),
         religion="catholic", laws=("law_theocracy",), date=(1848, 1, 1)):
    return {"tag": tag, "cultures": set(cultures), "religion": religion,
            "laws": set(laws), "date": date}


def test_party():
    ast = js._pdx_parse(
        "c:PAP ?= THIS OR = { country_has_primary_culture = cu:south_italian "
        "country_has_primary_culture = cu:north_italian } "
        "NOR = { c:AUS ?= this c:KUK ?= this c:HRE ?= this }")
    check("政党触发器三层求值", js._party_and_value(ast, _ctx()), True)
    check("政党触发器错国", js._party_and_value(ast, _ctx(tag="AUS",
                                                     cultures=("german",))), False)
    law = js._pdx_parse("has_law_or_variant = law_type:law_free_trade")
    check("政党法律谓词", js._party_and_value(law, _ctx(laws=("law_free_trade",))), True)
    date = js._pdx_parse("game_date > 1840.1.1")
    check("政党日期谓词", js._party_and_value(date, _ctx()), True)
    branches = js._party_triggered_branches("liberal_party")
    check("自由党模板含意大利分支",
          "party_the_left" in [d for d, _ in branches], True)
    melt = os.path.join(ROOT, "tools", "melt.json")
    if os.path.isfile(melt):
        data = open(melt, "rb").read()
        check("PAP 自由党→左派", js._party_name_zh(414, data), "左派")
        check("PAP 宗教党→保守天主教派",
              js._party_name_zh(417, data), "保守天主教派")
        check("PAP 自由贸易党保持基础名",
              js._party_name_zh(413, data), "自由贸易党")


def test_flavor():
    import magazine
    data = {"magazine": {"service": {
        "sections": {"lead": "样本州：拉齐奥。"},
        "state_flavor": {"lead": [
            "- 省情·路网：拉齐奥通衢大道，车马畅行。",
            "- 省情·识字：省识字率63%。",
        ]},
    }}}
    facts = magazine.render_facts("service", "lead", data)
    check("州情速写不再输出列表", "- " not in facts, True)
    check("州情速写不再输出类别标签", "省情·" not in facts, True)
    check("州情速写保留为单段", "【州情速写】\n拉齐奥通衢大道，车马畅行。省识字率63%。"
          in facts, True)
    check("有州情的节返回 True",
          magazine._article_has_flavor(data, "service", "lead"), True)
    check("无州情的节返回 False",
          magazine._article_has_flavor(data, "service", "classroom"), False)


def test_pop_class():
    check("默认体系 劳工→下层", js._profession_social_class(
        "laborers", "default_social_hierarchy"), "lower_class")
    check("默认体系 店主→中层", js._profession_social_class(
        "shopkeepers", "default_social_hierarchy"), "middle_class")
    check("默认体系 资本家→上层", js._profession_social_class(
        "capitalists", "default_social_hierarchy"), "upper_class")
    if js._load_tag_hierarchies():
        check("PAP 使用默认体系", js._country_social_hierarchy("PAP"),
              "default_social_hierarchy")
        check("JAP 使用江户体系", js._country_social_hierarchy("JAP"),
              "edo_system")
        check("MUG 使用印度种姓体系", js._country_social_hierarchy("MUG"),
              "british_indian_caste_system")
        check("江户 农民→下层", js._profession_social_class(
            "farmers", "edo_system"), "lower_class")
        check("江户 武士文官→上层", js._profession_social_class(
            "academics", "edo_system"), "upper_class")
        check("种姓 祭司学者→上层", js._profession_social_class(
            "academics", "british_indian_caste_system"), "upper_class")
        check("种姓 贵族→中层", js._profession_social_class(
            "aristocrats", "british_indian_caste_system"), "middle_class")
    check("1.15 缺 social_class 按职业推断",
          js._infer_pop_social_class({"type": "clerks"}), "lower_class")
    check("显式 social_class 优先",
          js._infer_pop_social_class(
              {"type": "clerks", "social_class": "upper_class"}),
          "upper_class")
    check("旧 strata_* 归一化",
          js._pool_pop_class({"social_class": "strata_samurai_high"}),
          "upper_class")


def main():
    test_regnal()
    test_party()
    test_flavor()
    test_pop_class()
    print(f"\n结果: {PASS} 通过, {FAIL} 失败")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
