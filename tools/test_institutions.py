#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""机构名录与板块消息来源 (2026-09, 问题1)
==========================================
覆盖:
  · data/sphere_institutions.json 的四文化圈 × 八政体类别 × 十三板块 schema;
  · 短语结尾合规 (「据〈短语〉，」成句)、无数字/拉丁字母;
  · 1 档官报体文风带 source_cap 标记 (2 档不带);
  · section_source_label: 逐板块取到来源、结果确定、跨年有变化、未知圈回退空串;
  · build_section_messages: 资料区下发「本板块消息来源」行, econ 的 {SOURCE}
    被替换为同一来源, 提示词里不留占位符。

用法: python tools/test_institutions.py
"""
import io
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import journal  # noqa: E402
import style  # noqa: E402

sys.path.insert(0, os.path.join(ROOT, "tools"))
import merge_institutions as MI  # noqa: E402

PASS = 0
FAIL = 0
SECTIONS = ("headline", "war", "diplo", "econ", "stock", "politics",
            "society", "epidemic", "family", "peer", "unemployed")


def check(name, got, want):
    global PASS, FAIL
    ok = got == want
    PASS += ok
    FAIL += not ok
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: got={got!r}"
          + ("" if ok else f" want={want!r}"))


def _islam_style():
    st = dict(style._ISLAM_TIERS[1])
    st["sphere"] = "islam"
    st["govt_category"] = "monarchy"
    return st


def main():
    # ---- 1. 合并产物 schema ----
    path = os.path.join(ROOT, "data", "sphere_institutions.json")
    check("合并产物存在", os.path.isfile(path), True)
    if not os.path.isfile(path):
        print(f"\n结果: {PASS} 通过, {FAIL} 失败")
        return 1
    doc = json.load(io.open(path, encoding="utf-8"))
    spheres = doc.get("spheres") or {}
    check("四文化圈齐备", sorted(spheres), sorted(MI.SPHERES))
    errs = []
    total = 0
    for sp in MI.SPHERES:
        block = {"categories": (spheres.get(sp) or {}).get("categories") or {}}
        errs.extend(MI.validate(sp, block))
        total += sum(len(v) for c in block["categories"].values()
                     for v in c.values())
    check("schema 校验 0 问题", errs[:3], [])
    check("短语总量 >= 1000", total >= 1000, True)

    # ---- 2. 分圈源文件与合并产物一致 ----
    for sp in MI.SPHERES:
        src = json.load(io.open(os.path.join(ROOT, "data",
                                             f"institutions_{sp}.json"),
                                encoding="utf-8"))
        check(f"{sp} 源文件与合并产物一致",
              src.get("categories") == (spheres.get(sp) or {}).get("categories"),
              True)

    # ---- 3. source_cap 标记: 1 档官报体有, 2 档没有 ----
    for name, tbl in (("west", style._WEST_TIERS), ("islam", style._ISLAM_TIERS),
                      ("other", style._OTHER_TIERS)):
        check(f"{name} 1 档带 source_cap", tbl[1].get("source_cap"), True)
        check(f"{name} 1 档有 source_fallback",
              bool(tbl[1].get("source_fallback")), True)
        check(f"{name} 2 档不带 source_cap", tbl[2].get("source_cap"), None)
    check("sinic 基础 1 档不带 source_cap",
          style.MODERNITY_TIERS[1].get("source_cap"), None)

    # ---- 4. section_source_label: 取值/确定性/变化 ----
    st = _islam_style()
    data = {"player": "奥斯曼帝国", "player_tag": "TUR", "year": 1839}
    labels = {k: journal.section_source_label(data, st, k, 1839) for k in SECTIONS}
    check("11 个板块都取到来源", all(labels.values()), True)
    check("comment 无来源", journal.section_source_label(data, st, "comment", 1839), "")
    check("ads 无来源", journal.section_source_label(data, st, "ads", 1839), "")
    for k, v in labels.items():
        check(f"{k} 结尾合规", v.endswith(MI.ENDINGS), True)
    check("同输入结果确定",
          journal.section_source_label(data, st, "diplo", 1839), labels["diplo"])
    # 跨年变化: 至少一半板块在不同年份取到不同来源
    varied = 0
    for k in SECTIONS:
        seen = {journal.section_source_label({**data, "year": y}, st, k, y)
                for y in range(1836, 1846)}
        if len(seen) >= 2:
            varied += 1
    check("跨年来源有变化 (>=6 个板块)", varied >= 6, True)
    # 未编目文化圈 → 空串 (不误发来源行)
    check("未知文化圈回退空串",
          journal.section_source_label(data, {"sphere": "nope"}, "diplo", 1839), "")

    # ---- 5. build_section_messages: 来源行 + {SOURCE} 替换 ----
    msg = journal.build_section_messages("econ", data, {}, None, "# 《测试报》",
                                         style=st)
    sys_msg, user_msg = msg[0]["content"], msg[1]["content"]
    src = journal.section_source_label(data, st, "econ", 1839)
    check("资料区含来源行", f"- 本板块消息来源：{src}" in user_msg, True)
    check("econ 指南替换 {SOURCE}", "{SOURCE}" in user_msg, False)
    check("econ 指南用同一来源", f"据{src}，" in user_msg, True)
    check("文风句要求首段点明一次", "板块首段点明一次" in sys_msg, True)
    check("旧逐段起句要求已移除", "起句，来源一律取资料给出的机构名" in sys_msg, False)

    print(f"\n结果: {PASS} 通过, {FAIL} 失败")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
