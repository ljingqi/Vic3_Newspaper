#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""宪法数据与右侧悬浮窗 (2026-09, 问题2)
=======================================
覆盖:
  · constitution_sections / constitution_payload: 章节结构、修正案按 law_key 精确
    挂钩、挂不上的进 other_amendments;
  · write_constitution_json 落盘 data/constitution_<年份>.json;
  · constitution_annex_text 仍可按开关渲染;
  · htmlview: _collect_constitution_data 读取年度文件 (groups 结构)。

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

    # ---- 4. 宪法附刊开关（默认关闭，可按配置启用）----
    annex = journal.constitution_annex_text(DATA)
    check("附刊含五章式标题", "附：现行宪法要览（节选）" in annex, True)
    check("附刊含附则段", "附则（现行修正案）" in annex, True)
    check("默认配置关闭正文附刊",
          journal.DEFAULT_CONFIG.get("constitution_annex_enabled"), False)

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
        check("收集内容含 groups", len(got["1842"]["groups"]) >= 3, True)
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

    # 8. 社会与经济演变单行小法律库 (minor_laws.json v2) 与去线性化跨法联动回归
    ml_cat = constitution.load_minor_laws_catalog()
    check("单行小法律 9 大领域齐全", len(ml_cat.get("categories") or []), 9)
    ml_chains = ml_cat.get("chains") or []
    check("单行小法律法系>=42", len(ml_chains) >= 42, True)
    slot_wl = set(lex_cfg.get("slot_whitelist") or ())
    valid_law_keys = {k.split("@")[0] for k in constitution.load_style_clauses("modern_statute").keys()}
    loc_path = os.path.join(ROOT, "data", "localization_zh.json")
    valid_tech_keys = set()
    if os.path.isfile(loc_path):
        with open(loc_path, encoding="utf-8") as _lf:
            _lt = (json.load(_lf) or {}).get("table") or {}
        valid_tech_keys = {k[:-5] for k in _lt.keys() if k.endswith("_desc")}
    bad_ml = []
    for ch in ml_chains:
        for st in ch.get("stages") or []:
            w = st.get("when") or {}
            for lk_f in ("all_laws", "any_laws", "exclude_laws"):
                for lk in (w.get(lk_f) or []):
                    if lk not in valid_law_keys:
                        bad_ml.append((ch.get("id"), st.get("stage"), lk_f, f"bad-law:{lk}"))
            for grp in (w.get("any_law_sets") or []):
                for lk in (grp or []):
                    if lk not in valid_law_keys:
                        bad_ml.append((ch.get("id"), st.get("stage"), "any_law_sets", f"bad-law:{lk}"))
            if valid_tech_keys:
                for tk_f in ("all_techs", "any_techs", "exclude_techs"):
                    for tk in (w.get(tk_f) or []):
                        if tk not in valid_tech_keys:
                            bad_ml.append((ch.get("id"), st.get("stage"), tk_f, f"bad-tech:{tk}"))
            for reg in ("modern", "classical", "solemn", "mobilized"):
                t_txt = (st.get("titles") or {}).get(reg, "")
                c_txt = (st.get("clauses") or {}).get(reg, "")
                if not t_txt or not c_txt or not c_txt.endswith("。"):
                    bad_ml.append((ch.get("id"), st.get("stage"), reg, "empty/no-period"))
                for s in _re.findall(r"\{([A-Z_]+)\}", t_txt + " " + c_txt):
                    if s not in slot_wl:
                        bad_ml.append((ch.get("id"), st.get("stage"), reg, f"bad-slot:{s}"))
    check("单行小法律全部阶段/4语域槽位/法律键/科技键合法", bad_ml, [])

    # 去线性化校验：同一批现代科技下，专制审查/秘密警察/反结社国 vs 自由宪政国应触发对立分支
    shared_techs = [
        "academia", "mass_communication", "law_enforcement", "central_archives",
        "labor_movement", "electric_telegraph", "dynamite",
    ]
    auth_sample = {
        "year": 1885, "player": "专制帝国", "player_tag": "RUS", "govt": "专制帝国",
        "govt_law": "law_monarchy", "dop_law": "law_autocracy", "women_law": "law_no_womens_rights",
        "gdp": 50_000_000, "pop": 40_000_000, "literacy": "45%", "max_urban_lv": 6,
        "institution_levels": {"institution_police": 2},
        "tech_keys": shared_techs,
        "active_laws": ["law_monarchy", "law_autocracy", "law_censorship", "law_secret_police",
                        "law_anti_strike_laws", "law_closed_borders", "law_serfdom"],
    }
    lib_sample = dict(
        auth_sample, player="立宪共和国", player_tag="FRA", govt="议会共和国",
        govt_law="law_parliamentary_republic", dop_law="law_universal_suffrage",
        women_law="law_womens_suffrage", literacy="75%",
        active_laws=["law_parliamentary_republic", "law_universal_suffrage", "law_protected_speech",
                     "law_guaranteed_liberties", "law_worker_protections", "law_no_migration_controls",
                     "law_homesteading"],
    )
    auth_map = {ml["id"]: ml for g in journal.constitution_payload(auth_sample)["minor_law_groups"] for ml in g["laws"]}
    lib_map = {ml["id"]: ml for g in journal.constitution_payload(lib_sample)["minor_law_groups"] for ml in g["laws"]}
    check("审查国报刊小法律走审查分支", auth_map["press_publication_regime"].get("branch"), "censorship")
    check("自由国报刊小法律走自由分支", lib_map["press_publication_regime"].get("branch"), "free_press")
    check("秘密警察国刑侦走政保特察分支", auth_map["police_order_registry"].get("branch"), "secret_police")
    check("自由保障国刑侦走宪政令状分支", lib_map["police_order_registry"].get("branch"), "due_process")
    check("反罢工国劳工走弹压分支", auth_map["labor_arbitration_compensation"].get("branch"), "anti_strike")
    check("劳权保护国劳工走保护分支", lib_map["labor_arbitration_compensation"].get("branch"), "labor_rights")
    check("封关锁国走海禁路引分支", auth_map["passport_border_migration"].get("branch"), "closed_borders")
    check("秘密警察国炸药走反暗杀紧急令", auth_map["anti_anarchist_explosives_control"].get("branch"), "anti_anarchist")
    check("自由保障国炸药走民用安全监管", lib_map["anti_anarchist_explosives_control"].get("branch"), "civil_explosives")

    tok_1836 = {
        "year": 1836, "player": "德川幕府", "player_tag": "JAP", "govt": "幕府",
        "govt_law": "law_monarchy", "dop_law": "law_bakufu", "women_law": "law_legal_guardianship",
        "gdp": 11443247, "pop": 32308296, "literacy": "51.55%", "max_urban_lv": 3,
        "institution_levels": {"institution_police": 1},
        "tech_keys": ["urban_planning", "law_enforcement", "navigation", "manufacturies", "academia"],
        "active_laws": ["law_monarchy", "law_bakufu", "law_serfdom", "law_traditionalism", "law_sakoku", "law_censorship"],
    }
    tok_1846 = dict(
        tok_1836, year=1846, gdp=19343792, pop=35860222, literacy="63.28%", max_urban_lv=6,
        tech_keys=tok_1836["tech_keys"] + [
            "currency_standards", "stock_exchange", "cotton_gin",
            "lathe", "paddle_steamer", "romanticism", "international_trade",
        ],
        active_laws=[
            "law_monarchy", "law_bakufu", "law_tenant_farmers", "law_interventionism",
            "law_free_trade", "law_migration_controls", "law_censorship",
        ],
    )
    pl_tok36 = journal.constitution_payload(tok_1836)
    pl_tok46 = journal.constitution_payload(tok_1846)
    check("德川1836开局生效单行法>0", pl_tok36["minor_law_count"] > 0, True)
    check("德川1846单行法随科技与经济发展显著增多",
          pl_tok46["minor_law_count"] > pl_tok36["minor_law_count"], True)

    # 9. 选举门槛法条化矩阵、本国币种年入换算、宗教礼仪与被选举权回归
    zul_1859 = {
        "year": 1859, "player": "祖鲁", "player_tag": "ZUL",
        "govt": "立宪君主国", "govt_key": "gov_constitutional_monarchy",
        "govt_law": "law_monarchy", "dop_law": "law_wealth_voting",
        "women_law": "law_no_womens_rights", "ruler_title": "国王",
        "religion": "animist", "state_religion": "泛灵信仰",
        "primary_cultures": ["祖鲁"], "official_languages": [{"zh": "恩古尼语"}],
        "currency": "英镑",
        "tech_keys": ["rationalism", "democracy", "mass_communication", "egalitarianism"],
        "active_laws": [
            "law_monarchy", "law_wealth_voting", "law_racial_segregation",
            "law_state_religion", "law_no_womens_rights", "law_slave_trade", "law_censorship",
        ],
    }
    pl_zul = journal.constitution_payload(zul_1859)
    el_zul = pl_zul.get("electoral_law") or {}
    check("祖鲁1859财产投票年入门槛=350镑", el_zul.get("income_threshold_text"), "350镑")
    check("祖鲁1859财产投票直接税门槛=35镑", el_zul.get("tax_threshold_text"), "35镑")
    check("祖鲁1859被选举权年入门槛=700镑", el_zul.get("candidate_income_text"), "700镑")
    zul_ch2 = pl_zul["chapters"][1]["clause"]
    zul_ch4 = pl_zul["chapters"][3]["clause"]
    check("祖鲁选举法条含年入/税额/品行/籍贯/祭祀/被选举权",
          all(t in zul_ch2 for t in ("350镑", "35镑", "700镑", "品行端正", "祖鲁人", "非洲血统", "部族祖灵祭祀", "被选举权", "自由身")), True)
    check("祖鲁选举法条零游戏数值词",
          all(t not in zul_ch2 for t in ("SOL", "财富达到", "接纳度", "受排斥群体")), True)
    check("祖鲁国教条文修复泛灵信仰误称国教教会",
          "传统祭祀与祖灵崇拜体系" in zul_ch4 and "国教教会" not in zul_ch4, True)

    # 多币种静态基准换算与妇女选举权/年龄修正案兼容
    th_fra = constitution.compute_electoral_thresholds({"player_tag": "FRA", "currency": "法郎"})
    th_chi = constitution.compute_electoral_thresholds({"player_tag": "CHI", "currency": "银两"})
    th_usa = constitution.compute_electoral_thresholds({"player_tag": "USA", "currency": "美元"})
    check("多币种静态门槛(法郎/银两/美元)",
          (th_fra["w15_income_text"], th_fra["w25_income_text"],
           th_chi["w15_income_text"], th_chi["w25_income_text"],
           th_usa["w15_income_text"], th_usa["w25_income_text"]),
          ("3,000法郎", "9,000法郎", "350两", "1,100两", "600美元", "1,700美元"))

    age18_ws = {
        "year": 1890, "player": "美利坚合众国", "player_tag": "USA",
        "govt": "总统共和国", "govt_law": "law_presidential_republic",
        "dop_law": "law_census_voting", "women_law": "law_womens_suffrage",
        "religion": "protestant", "state_religion": "新教",
        "primary_cultures": ["扬基"], "official_languages": [{"zh": "英语"}],
        "currency": "美元",
        "active_laws": ["law_presidential_republic", "law_census_voting",
                        "law_multicultural", "law_total_separation", "law_womens_suffrage"],
        "active_amendments": [
            {"type": "amendment_voting_age_18", "name": "18岁投票权",
             "law_key": "law_census_voting", "law_zh": "资格性选举制", "added_date": "1890.1.1"},
        ],
    }
    pl_age18 = journal.constitution_payload(age18_ws)
    ch2_a18 = pl_age18["chapters"][1]["clause"]
    check("18岁投票年龄修正案无重复拼接且含被选举权",
          ch2_a18.count("年满18周岁") == 1 and "600美元" in ch2_a18 and "被选举权" in ch2_a18, True)
    check("妇女选举权下选举权与被选举权条文均零「男性」字样",
          "男性" not in ch2_a18, True)

    print(f"\n结果: {PASS} 通过, {FAIL} 失败")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
