#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""宪法数据与右侧悬浮窗 (2026-09, 问题2)
=======================================
覆盖:
  · constitution_sections / constitution_payload: 章节结构、修正案按 law_key 精确
    挂钩、挂不上的进 other_amendments;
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
    "govt_law": "law_monarchy",
    "dop_law": "law_autocracy",
    "women_law": "law_no_womens_rights",
    "ruler_title": "苏丹",
    "active_laws": ["law_monarchy", "law_autocracy", "law_censorship"],
    "active_amendments": [
        {"type": "a1", "name": "审查附则", "kind": "amendment",
         "law_key": "law_censorship", "law_zh": "出版物审查",
         "desc": "增设书报检查之常设官署", "added_date": "1842.3.1"},
        {"type": "a2", "name": "政治让步", "kind": "concession",
         "law_key": "law_legacy_slavery", "law_zh": "遗留奴隶制",
         "desc": "以国家行政权威为代价让渡政治权力", "added_date": None},
        {"type": "a3", "name": "王位继承附则", "kind": "amendment",
         "law_key": "law_monarchy", "law_zh": "君主制",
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
    check("三章 (现行法律所覆盖者·王廷敕令体)", [c["title"] for c in chapters],
          ["国体与王权", "政务与权力分配", "言论与集会"])
    check("奥斯曼专制主体称谓为臣民", "臣民" in chapters[2]["clause"], True)
    check("修正案中文日期格式化", chapters[2]["amendments"][0]["added_date_zh"], "1842年3月1日")
    check("章号连续重编", [c["no"] for c in chapters], [1, 2, 3])
    check("law_key 精确挂钩", chapters[2]["amendments"][0]["name"], "审查附则")
    check("同法条附则按 law_key 精确挂钩", chapters[0]["amendments"][0]["name"], "王位继承附则")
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

    # ---- 7. 多文体、动态词槽、修正案正文融合与跨法条联动 ----
    import constitution
    import re as _re
    lex_cfg = constitution.load_lexicon_config()
    wl = set(lex_cfg["slot_whitelist"])
    slot_re = _re.compile(r"\{([A-Z0-9_]+)\}")
    check("7 大宪政文体齐全", len(constitution.STYLE_IDS), 7)
    bad_style_entries = []
    for sid in constitution.STYLE_IDS:
        sc = constitution.load_style_clauses(sid)
        if len(sc) != 152:
            bad_style_entries.append(f"{sid}:len={len(sc)}")
        for k, v in sc.items():
            if any(c.isdigit() for c in v) or not v.rstrip().endswith("。"):
                bad_style_entries.append(f"{sid}.{k}:fmt")
            if any(s not in wl for s in slot_re.findall(v)):
                bad_style_entries.append(f"{sid}.{k}:slot")
    check("7 套文体 152 条全量格式与槽位合法", bad_style_entries, [])

    am_cat = constitution.load_amendment_catalog()
    check("83 条官方修正案全量收录", len(am_cat), 83)

    # 法兰西 1836 七月王朝 vs 1847 第二帝国 vs 女性选举权联动
    fra_1836 = {
        "year": 1836, "player": "法兰西", "player_tag": "FRA",
        "govt": "立宪君主国", "govt_key": "gov_fra_constitutional_monarchy_orleanist",
        "govt_law": "law_monarchy", "dop_law": "law_wealth_voting",
        "women_law": "law_women_own_property",
        "ruler_title": "国王", "state_religion": "天主教",
        "tech_keys": ["rationalism", "democracy", "mass_communication", "egalitarianism"],
        "active_laws": ["law_monarchy", "law_wealth_voting", "law_cultural_exclusion",
                        "law_freedom_of_conscience", "law_censorship", "law_women_own_property"],
        "active_amendments": [
            {"type": "amendment_200_franc_suffrage", "name": "200法郎选举权",
             "law_key": "law_wealth_voting", "law_zh": "财产投票",
             "desc": "仅年满25岁，每年缴纳至少200法郎赋税的男性拥有选举权。", "added_date": "1836.1.1"},
            {"type": "amendment_tradition_of_free_elections", "name": "自由选举传统",
             "law_key": "law_wealth_voting", "law_zh": "财产投票",
             "desc": "该国家拥有自由公正选举的传统，以及使全国选举难以干预的制度。", "added_date": "1836.1.1"},
        ],
    }
    pl_fra36 = journal.constitution_payload(fra_1836)
    check("法兰西1836总题", pl_fra36["doc_title"], "法兰西王国宪章")
    check("法兰西1836文体", pl_fra36["style_id"], "modern_statute")
    check("法兰西1836主体称谓=公民", pl_fra36["lexicon"]["subject"], "公民")
    check("法兰西1836政体含国王与贵族院/众议院",
          "国王" in pl_fra36["chapters"][0]["clause"] and "贵族院、众议院" in pl_fra36["chapters"][0]["clause"], True)
    vote_36 = pl_fra36["chapters"][1]
    check("200法郎修正案熔入正文(成年男性公民)",
          "200法郎" in vote_36["clause"] and "成年男性公民" in vote_36["clause"] and "众议院" in vote_36["clause"], True)
    check("自由选举传统熔入正文且无该国家",
          "自由、公正" in vote_36["clause"] and "该国家" not in vote_36["clause"], True)
    check("两条选举修正案均标记 merged=True",
          all(a["merged"] for a in vote_36["amendments"]), True)
    check("中文施行日期 1836年1月1日",
          vote_36["amendments"][0]["added_date_zh"], "1836年1月1日")

    fra_1847_ws = dict(fra_1836)
    fra_1847_ws["year"] = 1847
    fra_1847_ws["govt"] = "立宪帝国"
    fra_1847_ws["govt_key"] = "gov_constitutional_empire"
    fra_1847_ws["ruler_title"] = "皇帝"
    fra_1847_ws["women_law"] = "law_womens_suffrage"
    fra_1847_ws["active_laws"] = [
        "law_monarchy", "law_wealth_voting", "law_cultural_exclusion",
        "law_freedom_of_conscience", "law_censorship", "law_womens_suffrage",
    ]
    pl_fra47 = journal.constitution_payload(fra_1847_ws)
    check("法兰西1847总题随政体升级", pl_fra47["doc_title"], "法兰西帝国宪法")
    check("法兰西1847含皇帝与参议院/立法团",
          "皇帝" in pl_fra47["chapters"][0]["clause"] and "参议院、立法团" in pl_fra47["chapters"][0]["clause"], True)
    check("女性选举权联动200法郎条文(男女平等)",
          "成年公民（男女平等）" in pl_fra47["chapters"][1]["clause"] and "男性" not in pl_fra47["chapters"][1]["clause"], True)

    # 其余 6 大文体与动态主体称谓抽验
    for lbl, sample, want_style, want_subj in (
        ("大清", {"year": 1838, "player": "大清", "player_tag": "CHI", "govt": "专制帝国",
                  "govt_law": "law_monarchy", "dop_law": "law_autocracy",
                  "women_law": "law_no_womens_rights", "ruler_title": "皇帝",
                  "active_laws": ["law_monarchy", "law_autocracy", "law_subjecthood"]},
         "classical_imperial", "臣民"),
        ("教宗国", {"year": 1839, "player": "教宗国", "player_tag": "PAP", "govt": "教廷",
                    "govt_law": "law_theocracy", "dop_law": "law_oligarchy",
                    "women_law": "law_no_womens_rights", "ruler_title": "教宗", "state_religion": "天主教",
                    "active_laws": ["law_theocracy", "law_oligarchy", "law_state_religion"]},
         "theocratic_canon", "教民"),
        ("委员会共和", {"year": 1922, "player": "俄罗斯", "player_tag": "RUS", "govt": "苏维埃共和国",
                        "govt_law": "law_council_republic", "dop_law": "law_labour_suffrage",
                        "women_law": "law_no_womens_rights", "ruler_title": "主席",
                        "active_laws": ["law_council_republic", "law_labour_suffrage", "law_multicultural"]},
         "revolutionary_charter", "人民"),
        ("法团国家", {"year": 1930, "player": "意大利", "player_tag": "ITA", "govt": "法西斯法团国家",
                      "govt_law": "law_corporate_state", "dop_law": "law_single_party_state",
                      "women_law": "law_no_womens_rights", "ruler_title": "领袖",
                      "active_laws": ["law_corporate_state", "law_single_party_state"]},
         "organic_state", "国民"),
        ("酋邦", {"year": 1836, "player": "祖鲁", "player_tag": "ZUL", "govt": "酋邦",
                  "govt_law": "law_chiefdom", "dop_law": "law_elder_council",
                  "women_law": "law_no_womens_rights", "ruler_title": "大酋长",
                  "active_laws": ["law_chiefdom", "law_elder_council", "law_subjecthood"]},
         "tribal_custom", "部众"),
    ):
        pl_s = journal.constitution_payload(sample)
        check(f"{lbl}文体路由", pl_s["style_id"], want_style)
        check(f"{lbl}主体称谓", pl_s["lexicon"]["subject"], want_subj)

    # Tier 3 独立增修条款 (美国第二修正案) 保持不合并
    usa_2a = {
        "year": 1840, "player": "美利坚合众国", "player_tag": "USA", "govt": "共和国",
        "govt_law": "law_presidential_republic", "dop_law": "law_census_voting",
        "women_law": "law_no_womens_rights", "ruler_title": "总统",
        "active_laws": ["law_presidential_republic", "law_census_voting"],
        "active_amendments": [
            {"type": "amendment_american_second_amendment", "name": "宪法第二修正案",
             "law_key": "law_presidential_republic", "law_zh": "总统共和制", "added_date": "1791.12.15"},
        ],
    }
    pl_usa = journal.constitution_payload(usa_2a)
    am_2a = pl_usa["chapters"][0]["amendments"][0]
    check("第二修正案走独立增修款不硬塞总统制正文", am_2a["merged"], False)
    check("第二修正案 display_kind=article", am_2a["display_kind"], "article")
    check("第二修正案中文日期", am_2a["added_date_zh"], "1791年12月15日")

    # ---- 8. 端到端 (测试集存在时) ----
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
