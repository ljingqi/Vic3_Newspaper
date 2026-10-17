#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""宪法数据与右侧悬浮窗 (2026-09, 问题2)
=======================================
覆盖:
  · constitution_sections / constitution_payload: 章节结构、修正案按 law_key 精确
    挂钩、law_key 缺失时按中文法名挂钩、挂不上的进 other_amendments;
  · write_constitution_json 落盘 data/constitution_<年份>.json;
  · constitution_annex_text 仍可按开关渲染 (旧路径不破);
  · htmlview: 存量 md 里的《现行宪法要览》附刊块被确定性剔除,
    _collect_constitution_data 读取年度文件;
  · 端到端 (output/奥斯曼帝国 存在时): 年度数据 5 章、index.html 无附刊且含悬浮窗数据。

用法: python tools/test_constitution_panel.py
"""
import io
import json
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import htmlview  # noqa: E402
import journal  # noqa: E402

PASS = 0
FAIL = 0

DATA = {
    "year": 1842,
    "player": "奥斯曼帝国",
    "govt": "苏丹国",
    "active_laws": ["law_monarchy", "law_autocracy", "law_censorship"],
    "active_amendments": [
        {"type": "a1", "name": "审查附则", "kind": "amendment",
         "law_key": "law_censorship", "law_zh": "出版物审查",
         "desc": "增设书报检查之常设官署", "added_date": "1842.3.1"},
        {"type": "a2", "name": "政治让步", "kind": "concession",
         "law_key": None, "law_zh": "遗留奴隶制",
         "desc": "以国家行政权威为代价让渡政治权力", "added_date": None},
        {"type": "a3", "name": "王位继承附则", "kind": "amendment",
         "law_key": None, "law_zh": "君主制",
         "desc": "继承顺位以长幼为序", "added_date": "1840.1.1"},
    ],
}


def check(name, got, want):
    global PASS, FAIL
    ok = got == want
    PASS += ok
    FAIL += not ok
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: got={got!r}"
          + ("" if ok else f" want={want!r}"))


def main():
    # ---- 1. 章节与修正案挂钩 ----
    chapters, others = journal._constitution_parts(DATA)
    check("三章 (现行法律所覆盖者)", [c["title"] for c in chapters],
          ["政体", "选举与权力分配", "言论与集会"])
    check("章号连续重编", [c["no"] for c in chapters], [1, 2, 3])
    check("law_key 精确挂钩", chapters[2]["amendments"][0]["name"], "审查附则")
    check("law_zh 兜底挂钩", chapters[0]["amendments"][0]["name"], "王位继承附则")
    check("选举章无附则", chapters[1]["amendments"], [])
    check("挂不上的进 other", [a["name"] for a in others], ["政治让步"])
    check("other 保留被修正法名", others[0]["law_zh"], "遗留奴隶制")
    check("条文语料已带出", bool(chapters[0]["clause"]), True)
    check("章标题含现行法名", chapters[2]["law_zh"], "出版物审查")

    # ---- 2. payload ----
    pl = journal.constitution_payload(DATA)
    check("payload 年份", pl["year"], 1842)
    check("payload 国名", pl["country"], "奥斯曼帝国")
    check("payload 政体中文", pl["govt"],
          journal.GOVT_NAMES.get("苏丹国", "苏丹国"))
    check("payload 章节数", len(pl["chapters"]), 3)
    check("payload 其他附则数", len(pl["other_amendments"]), 1)
    check("constitution_sections 同源",
          journal.constitution_sections(DATA), pl["chapters"])

    # ---- 2b. 全部现行法条按法律组归集 (不只是五章) ----
    check("payload 法条总数 = 现行法律数", pl["law_count"], len(DATA["active_laws"]))
    laws = [law for g in pl["groups"] for law in g["laws"]]
    check("groups 覆盖全部现行法律",
          sorted(l["key"] for l in laws), sorted(DATA["active_laws"]))
    check("宪法五章在前且带章号",
          [g["chapter"] for g in pl["groups"][:3]], ["一", "二", "三"])
    check("五章之外的组不带章号",
          all(g["chapter"] is None for g in pl["groups"][3:]), True)
    check("每组都带中文组名",
          all(g["title"] for g in pl["groups"]), True)
    check("法名非键名", all(l["zh"] and not l["zh"].startswith("law_")
                             for l in laws), True)
    check("group 已挂上所属法条",
          all(l["amendments"] for g in pl["groups"] for l in g["laws"]
              if l["key"] == "law_monarchy"), True)

    # ---- 2c. 条文语料: 全部法律键都有语料 ----
    corpus = journal._load_constitution_corpus()
    try:
        import journal_save
        all_laws = set(journal_save._load_law_groups())
    except Exception:
        all_laws = set()
    if all_laws:
        check("条文语料覆盖全部法律键", sorted(all_laws - set(corpus)), [])
    check("条文语料无数字且以句号收尾",
          [k for k, v in corpus.items()
           if any(c.isdigit() for c in v) or not v.rstrip().endswith("。")], [])

    # ---- 3. 落盘 ----
    # 临时目录用固定名建在 _scratch 下: 系统 temp 与 tempfile.mkdtemp 的随机
    # 目录在本沙箱内会被拒写, 固定名目录正常。
    scratch = os.path.join(ROOT, "_scratch")
    tmp = os.path.join(scratch, "_test_constitution")
    os.makedirs(tmp, exist_ok=True)
    try:
        path = journal.write_constitution_json(DATA, tmp)
        check("落盘文件名", os.path.basename(path or ""), "constitution_1842.json")
        saved = json.load(io.open(path, encoding="utf-8"))
        check("落盘章节数", len(saved["chapters"]), 3)
        check("无现行法律时不落盘",
              journal.write_constitution_json({"year": 1900}, tmp), None)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    # ---- 4. 旧附刊路径仍可用 ----
    annex = journal.constitution_annex_text(DATA)
    check("附刊含五章式标题", "附：现行宪法要览（节选）" in annex, True)
    check("附刊含附则段", "附则（现行修正案）" in annex, True)
    check("默认配置关闭正文附刊",
          journal.DEFAULT_CONFIG.get("constitution_annex_enabled"), False)

    # ---- 5. htmlview: 存量附刊剔除 ----
    legacy = ('<p>政界正文。</p><hr>\n'
              '<p><strong>附：现行宪法要览（节选）</strong></p>\n'
              '<ul><li><strong>第一章 政体（现行君主制）</strong>　王室世系。</li></ul>\n'
              '<p><strong>附则（现行修正案）</strong></p>\n'
              '<p>现行政治让步（附于《遗留奴隶制》）：以国家行政权威为代价。</p>\n'
              '<hr>\n<h2>教团与社会</h2><p>下一板块。</p>')
    stripped = htmlview._strip_constitution_annex(legacy)
    check("附刊块被剔除", "现行宪法要览" in stripped, False)
    check("附则段一并剔除", "政治让步" in stripped, False)
    check("前后正文保留", "政界正文。" in stripped and "下一板块。" in stripped, True)
    check("无附刊时原样返回", htmlview._strip_constitution_annex("<p>a</p>"),
          "<p>a</p>")

    # ---- 6. htmlview: 年度数据收集 ----
    tmp2 = os.path.join(scratch, "_test_session")
    os.makedirs(tmp2, exist_ok=True)
    try:
        base = os.path.join(tmp2, "报纸")
        os.makedirs(os.path.join(tmp2, "data"))
        os.makedirs(base)
        journal.write_constitution_json(DATA, os.path.join(tmp2, "data"))
        got = htmlview._collect_constitution_data(tmp2)
        check("收集到 1842 年", list(got), ["1842"])
        check("收集内容含章节", len(got["1842"]["chapters"]), 3)
        check("空目录返回空表",
              htmlview._collect_constitution_data(os.path.join(tmp2, "报纸")), {})
    finally:
        shutil.rmtree(tmp2, ignore_errors=True)

    # ---- 7. 端到端 (测试集存在时) ----
    ottoman = os.path.join(ROOT, "output", "奥斯曼帝国")
    if os.path.isdir(os.path.join(ottoman, "data")):
        got = htmlview._collect_constitution_data(ottoman)
        check("测试集 10 年宪法数据齐备", sorted(got), [str(y) for y in range(1836, 1846)])
        check("1842 年 5 章", len((got.get("1842") or {}).get("chapters") or []), 5)
        check("1842 年列出全部 24 条现行法律",
              (got.get("1842") or {}).get("law_count"), 24)
        idx = os.path.join(ottoman, "index.html")
        if os.path.isfile(idx):
            page = io.open(idx, encoding="utf-8").read()
            check("阅读页无附刊残块", "附：现行宪法要览" in page, False)
            check("阅读页含悬浮窗数据", "const CONSTITUTIONS" in page, True)
            check("阅读页含悬浮窗容器", 'id="constitution"' in page, True)
        else:
            print("[SKIP] 未生成 index.html (先跑 python htmlview.py rebuild 奥斯曼帝国)")
    else:
        print("[SKIP] 无 output/奥斯曼帝国 测试集")

    print(f"\n结果: {PASS} 通过, {FAIL} 失败")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
