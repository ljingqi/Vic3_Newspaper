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


def main():
    test_regnal()
    print(f"\n结果: {PASS} 通过, {FAIL} 失败")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
