#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""封档总评离线单测 (不调 API)。

覆盖:
  1. 分期: 3 年 1 卷、14 年 2 卷、100 年 ≤6 卷且首尾相接、每卷 ≥3 年;
  2. 逐年指标抽稀: 短会话逐年、长会话逢五抽点, 单卷 ≤8 行;
  3. 事件账本: 战争/立法/疫病/世界战事分类, 我国战事与世界战事分开;
  4. 共用块/单卷材料的必备字段与子目;
  5. 样本人物: 姓名、生卒年、同化与皈依按公民权法/宗教法判定;
  6. 卷题解析与子目标题规范化;
  7. 成稿结构: 导言/分卷/结语/同龄人/三附录齐全;
  8. 阅读页收集: 封档总评目录下的 md 被收进 ARTICLES, 年份标签为起—止年;
  9. 真实会话 (output/两西西里) 冒烟;
 10. 国家财政: 存档抽取 (含官僚/大学/艺术学院与陆军/海军拆分、外交协定)、
     卷材料、报纸经济要闻与杂志导言赤字率。

用法: python tools/test_epilogue.py
"""
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import epilogue as E  # noqa: E402
import htmlview  # noqa: E402
import journal as J  # noqa: E402
import journal_save as S  # noqa: E402
import magazine as M  # noqa: E402

FAIL = []


def check(cond, msg):
    if not cond:
        FAIL.append(msg)
        print(f"  FAIL  {msg}")
    return cond


def _war(y0, y1=None, player=True, dead=1.0, opp=("甲国",), cost=1000.0, gp=True):
    return {
        "id": f"w{y0}{y1 or ''}", "start": f"{y0}.2.1", "start_year": y0,
        "peace": f"{y1}.1.1" if y1 else "1.1.1", "peace_year": y1,
        "player": player, "dead": dead * 100000,
        "player_dead": dead * 50000, "enemy_dead": dead * 50000,
        "cost": cost, "opponents": list(opp), "allies": [],
        "participant_count": len(opp) + 1, "great_power": gp,
    }


def _fact(y, govt="专制君主国", gkey="gov_absolute_kingdom", gdp=None, **kw):
    f = {
        "year": y, "date": f"{y}.6.1", "report_date": f"{y}.6.1",
        "govt": govt, "govt_key": gkey, "govt_law": "law_monarchy",
        "full_name": "测试王国", "capital": "甲城",
        "gdp": gdp if gdp is not None else 1000.0 * (1 + 0.04 * (y - 1836)),
        "pop": 1000000 + 20000 * (y - 1836), "sol": 8.0 + 0.05 * (y - 1836),
        "literacy": 10.0 + 1.5 * (y - 1836), "prestige": 50 + (y - 1836),
        "infamy": 0.0, "radicals": 1.0, "loyalists": 5.0,
        "ruler": "甲世", "ruler_title": "国王", "ruler_ideology": "温和主义者",
        "laws": {"law_monarchy", "law_autocracy", "law_state_religion", "law_subjecthood"},
        "enacted": [], "repealed": [],
        "wars": [], "subjects": [], "rivals": [], "powers": [("大不列颠", 800), ("法兰西", 500)],
        "states": ["甲州", "乙州"], "state_map": {"STATE_A": "甲州", "STATE_B": "乙州"},
        "subject_map": {}, "emigration": [],
        "epidemic": {"active": False, "outbreaks": []},
        "techs": ["圈地", "制造厂"],
        "professions": [("peasants", 50.0), ("laborers", 30.0)],
        "pop_cultures": [("南意大利", 70.0), ("希腊", 30.0)],
        "pop_religions": [("catholic", 70.0), ("sunni", 30.0)],
        "treaties": [], "primary_cultures": ["南意大利"],
        "state_religion": "天主教", "religion_key": "catholic",
        "currency": "镑", "exchange_rates": {},
        "fiscal": {
            "weekly": {"revenue": 2000.0, "expense": 2200.0, "balance": -200.0,
                       "tax_total": 700.0, "tax": {"tariff": 200.0, "poll": 450.0,
                                                   "income": 50.0, "dividend": 0.0},
                       "spending": {"army": 300.0, "navy": 200.0,
                                    "bureaucracy": 500.0, "university": 300.0,
                                    "arts": 50.0, "construction": 500.0,
                                    "subsidies": 100.0, "interest": 100.0,
                                    "pacts": 100.0, "other": 50.0}},
            "annual": {"revenue": 104000.0, "expense": 114400.0, "balance": -10400.0,
                       "tax_total": 36400.0,
                       "tax": {"tariff": 10400.0, "poll": 23400.0,
                               "income": 2600.0, "dividend": 0.0},
                       "spending": {"army": 15600.0, "navy": 10400.0,
                                    "bureaucracy": 26000.0, "university": 15600.0,
                                    "arts": 2600.0, "construction": 26000.0,
                                    "subsidies": 5200.0, "interest": 5200.0,
                                    "pacts": 5200.0, "other": 2600.0}},
            "gdp": 100000.0, "balance_pct_gdp": -10.4,
            "revenue": 2000.0,
            "revenue_items": {"income_tax": 50.0, "poll_tax": 450.0,
                              "consumption_tax": 0.0, "dividend_tax": 0.0,
                              "tariff": 200.0, "minting": 500.0,
                              "government_dividends": 300.0,
                              "investment_pool": 0.0,
                              "diplomatic_pacts": 0.0, "treaty": 500.0,
                              "other": 0.0},
            "revenue_shares": {"income_tax": 2.5, "poll_tax": 22.5,
                               "consumption_tax": 0.0, "dividend_tax": 0.0,
                               "tariff": 10.0, "minting": 25.0,
                               "government_dividends": 15.0,
                               "investment_pool": 0.0,
                               "diplomatic_pacts": 0.0, "treaty": 25.0,
                               "other": 0.0},
                "spending_shares": {"army": 13.64, "navy": 9.09,
                                "bureaucracy": 22.73, "university": 13.64,
                                "arts": 2.27, "construction": 22.73,
                                "subsidies": 4.55, "interest": 4.55,
                                "pacts": 4.55, "other": 2.27},
            "tax_to_revenue": 35.0,
        },
        "family": {"region_name": "甲州", "hub_name": "甲城", "pop_type": "laborers",
                   "culture_key": "south_italian",
                   "children_count": 3, "literacy_pct": 20.0, "sol": 8,
                   "income": 100.0, "expense": 90.0, "death_rate_pct": 3.0,
                   "birth_rate_pct": 5.0, "hazard_excess_pct": 5.0,
                   "education_law": "law_no_schools",
                   "health_law": "law_no_health_system", "workplace": "码头",
                   "engel_coefficient": 70,
                   "consumption_goods": [{"name": "谷物"}, {"name": "衣物"}]},
        "player_tag": "TST",
    }
    f.update(kw)
    return f


def make_camp(years=14, start=1836):
    facts = {}
    for i in range(years):
        facts[start + i] = _fact(start + i)

    def put(i, key, val):
        if start + i in facts:
            facts[start + i][key] = val

    put(0, "wars", [_war(start + 4, start + 6)])
    put(4, "wars", [_war(start + 4, start + 6)])
    put(5, "wars", [_war(start + 4, start + 6)])
    put(6, "wars", [_war(start + 4, start + 6)])
    put(6, "laws", facts[start]["laws"] | {"law_religious_schools"})
    put(6, "enacted", ["law_religious_schools"])
    put(6, "repealed", ["law_no_schools"])
    put(8, "wars", [_war(start + 8, None, player=False,
                         opp=("大不列颠",), gp=True)])
    put(9, "epidemic", {"active": True, "outbreaks": [{
        "disease": "霍乱", "since": start + 9, "states": ["甲州"],
        "deaths": 12000, "infected": 40000}]})
    years_list = sorted(facts)
    return {
        "folder": "测试国", "dir": os.path.join(tempfile.gettempdir(), "测试国"),
        "years": years_list, "facts": facts,
        "start": years_list[0], "end": years_list[-1],
        "span": years_list[-1] - years_list[0] + 1,
        "first": facts[years_list[0]], "last": facts[years_list[-1]],
        "full_name": "测试王国", "folder_dir": "",
    }


def test_periodize():
    print("[1] 分期")
    short = make_camp(3)
    ps = E.periodize(short)
    check(len(ps) == 1, f"3 年会话应为 1 卷, 实得 {len(ps)}")
    check(ps[0]["start"] == 1836 and ps[0]["end"] == 1838, "3 年卷范围错误")

    c14 = make_camp(14)
    ps = E.periodize(c14)
    check(2 <= len(ps) <= 3, f"14 年会话应为 2—3 卷, 实得 {len(ps)}")
    check(ps[0]["start"] == 1836 and ps[-1]["end"] == 1849, "14 年卷首尾不符")
    for a, b in zip(ps, ps[1:]):
        check(b["start"] == a["end"] + 1, f"卷间断档: {a['end']}→{b['start']}")
    check(all(p["years"] >= 3 for p in ps), f"存在不足 3 年的卷: {[p['years'] for p in ps]}")

    c100 = make_camp(100)
    ps = E.periodize(c100)
    check(len(ps) <= 6, f"100 年会话最多 6 卷, 实得 {len(ps)}")
    check(ps[0]["start"] == 1836 and ps[-1]["end"] == 1935, "100 年卷首尾不符")
    check(all(p["years"] >= 3 for p in ps), f"100 年存在过短卷: {[p['years'] for p in ps]}")
    covered = [y for p in ps for y in range(p["start"], p["end"] + 1)]
    check(len(covered) == len(set(covered)) == 100, "100 年分期未覆盖全部年份")


def test_ticks():
    print("[2] 逐年指标抽稀")
    c14 = make_camp(14)
    p = {"no": 1, "start": 1836, "end": 1849, "years": 14}
    ticks = E._tick_years(c14, p)
    check(ticks == list(range(1836, 1850)), f"短会话应逐年, 实得 {ticks}")
    c100 = make_camp(100)
    p = {"no": 1, "start": 1836, "end": 1935, "years": 100}
    ticks = E._tick_years(c100, p)
    check(len(ticks) <= 8, f"单卷抽点应 ≤8 行, 实得 {len(ticks)}")
    check(ticks[0] == 1836 and ticks[-1] == 1935, "抽点首尾年份缺失")
    check(all(t % 5 == 0 for t in ticks[1:-1]), f"抽点未按五年对齐: {ticks}")


def test_ledger():
    print("[3] 事件账本")
    c = make_camp(14)
    rows = E.ledger_rows(c)
    text = "\n".join(rows)
    check(any("与甲国开战" in r for r in rows), "战争开战事件缺失")
    check(any("停战" in r for r in rows), "战争停战事件缺失")
    check(any("教会学校" in r and "立法" in r for r in rows), "立法事件缺失")
    check(any("霍乱" in r for r in rows), "疫病事件缺失")
    check(any("世界" in r for r in rows), "世界战事缺失")
    check(not any("世界" in r for r in E.ledger_rows(c) if "甲国" in r),
          "世界战事与我国战事混淆")
    check(E.ledger_text(c).count("\n") == len(rows) - 1, "账本文本行数不符")
    capped = E.ledger_rows(c, 1836, 1849, cap=3)
    check(len(capped) == 3, f"账本上限应生效, 实得 {len(capped)}")
    check("1836" in rows[0], "账本首行应为开局国情")


def test_spacing():
    print("[3b] 中文排版空格")
    raw = "1849 年 GDP 达 44.74 亿里拉，比 1836 年增长 137.9%"
    fixed = E.J.clean_number_spaces(raw)
    check(fixed == "1849年GDP达44.74亿里拉，比1836年增长137.9%",
          f"数字/拉丁字母空格未清: {fixed!r}")


def test_materials():
    print("[4] 材料块")
    c = make_camp(14)
    ps = E.periodize(c)
    shared, vols = E.build_materials(c, ps)
    for token in ("【国名】", "【纪年】", "【政体】", "【人口】", "【经济】", "【卷目】"):
        check(token in shared, f"共用块缺 {token}")
    for bad in ("【存档】", "含首尾", "末次存档", "列强威望", "报告日期"):
        check(bad not in shared, f"共用块残留元信息: {bad}")
    check("第1卷" not in shared, "卷目仍用阿拉伯数字")
    for p in ps:
        v = vols[p["no"]]
        for token in ("【本卷概览】", "【逐年国情】", "【财政收支】", "【大事编年】",
                      "【人口与社会】", "本卷政体", "本卷关键走势"):
            check(token in v["block"], f"第{p['no']}卷材料缺 {token}")
        check("【世界】" not in v["block"] and "【天下大势】" not in v["block"],
              "旧【世界】/【天下大势】标题残留")
        check(3 <= len(v["subsections"]) <= 5, f"子目数异常: {v['subsections']}")
        check(v["sub_block"].count("###") == len(v["subsections"]), "子目标题块与子目数不符")
        check(v["lo"] <= v["hi"], "字数区间倒挂")
        check(v["density_tier"] in ("lean", "standard", "rich"), f"密度档位异常: {v['density_tier']}")


def test_fiscal_extract():
    print("[4b] 国家财政抽取")
    country = {
        "gdp": {"channels": {"0": {"values": [100000.0]}}},
        "budget": {
            "weekly_income": [0] * 7 + [500.0, 2000.0] + [0] * 13,
            "weekly_expenses": ([0, 0, 900.0, 0, 0, 200.0, 100.0, 500.0,
                                 100.0, 0, 100.0, 60.0] + [0] * 7
                                + [100.0, 40.0, 0, 0]),
            "country_building_budget": {
                "incomes": {
                    "tariffs": {"values": {"x": 200.0}},
                    "poll_taxes": 450.0,
                    "income_taxes": 50.0,
                    "dividends_taxes": 0.0,
                },
                "expenses": {
                    "military_goods": {"values": {
                        "building_barrack": 120.0,
                        "building_naval_fortification": 80.0,
                    }},
                    "military_wages": {
                        "building_barrack": 70.0,
                        "building_naval_administration": 30.0,
                    },
                    "government_goods": {"values": {
                        "building_government_administration": 300.0,
                        "building_university": 200.0,
                    }},
                    "government_wages": {
                        "building_government_administration": 250.0,
                        "building_university": 100.0,
                        "building_construction_sector": 50.0,
                    },
                    "construction_goods": 500.0,
                    "subsidies": 100.0,
                },
            },
        },
    }
    f = S._extract_country_fiscal(country)
    check(f is not None, "财政抽取返回 None")
    check(abs(f["weekly"]["revenue"] - 2500.0) < 1e-6, f"岁入合计错误: {f}")
    check(abs(f["weekly"]["expense"] - 2100.0) < 1e-6, f"岁出合计错误: {f}")
    check(abs(f["weekly"]["balance"] - 400.0) < 1e-6, f"收支差额错误: {f}")
    check(abs(f["tax_shares"]["tariff"] - 28.57) < 0.02, f"关税占比错误: {f}")
    # 政府工资按建筑拆分: 行政 550 / 大学 300, 建设部门工资并入建设
    spending = f["weekly"]["spending"]
    check(abs(spending["army"] - 190.0) < 1e-6, f"陆军支出错误: {spending}")
    check(abs(spending["navy"] - 150.0) < 1e-6,
          f"海军支出应含舰队维持: {spending}")
    check(abs(spending["pacts"] - 60.0) < 1e-6, f"外交协定支出错误: {spending}")
    check(abs(spending["bureaucracy"] - 550.0) < 1e-6, f"官僚支出错误: {spending}")
    check(abs(spending["university"] - 300.0) < 1e-6, f"大学支出错误: {spending}")
    check(abs(spending["arts"]) < 1e-6, f"艺术学院支出应为 0: {spending}")
    check(abs(spending["other"] - 100.0) < 1e-6, f"其他应为 100: {spending}")
    check(abs(spending["construction"] - 550.0) < 1e-6,
          f"建设支出应含建设部门工资: {spending}")
    check(abs(f["spending_shares"]["construction"] - 26.19) < 0.02,
          f"建设占比错误: {f}")
    check(abs(f["spending_shares"]["bureaucracy"] - 26.19) < 0.02,
          f"官僚占比错误: {f}")
    check(abs(f["spending_shares"]["army"] - 9.05) < 0.02,
          f"陆军占比错误: {f}")
    check(abs(f["spending_shares"]["navy"] - 7.14) < 0.02,
          f"海军占比错误: {f}")
    check(abs(sum(f["spending_shares"].values()) - 100.0) < 0.1,
          f"支出占比合计应为 100: {f['spending_shares']}")
    check(abs(f["balance_pct_gdp"] - 20.8) < 0.02, f"盈余率错误: {f}")
    snap = S.snapshot_from_country(country, {"game_date": "1839.1.1"})
    check(snap.get("fiscal") == f, "快照未写入 fiscal 块")
    check(S._extract_country_fiscal({}) is None, "空国家对象应返回 None")


def test_fiscal_block():
    print("[4c] 财政材料块")
    c = make_camp(14)
    ps = E.periodize(c)
    text = E._fiscal_lines(c, ps[0])
    for token in ("岁入", "岁出", "赤字", "岁入构成：", "铸币收入", "条约收入",
                  "支出构成：",
                  "陆军支出", "海军支出", "官僚", "大学", "艺术学院", "建设",
                  "国债利息", "外交协定", "占GDP"):
        check(token in text, f"财政块缺 {token}: {text}")
    check("税收占岁入" not in text, "财政块仍附带税收占比行")
    block = E.volume_block(c, ps[0], ["经济与财政"])
    check("【财政收支】" in block, "卷材料缺【财政收支】标题")
    shared, vols = E.build_materials(c, ps)
    msgs = E._volume_messages(c, ps[0], shared, vols[ps[0]["no"]], E.style.EPILOGUE)
    check("【财政收支】" in msgs[1]["content"], "卷提示词缺财政材料")
    for f in c["facts"].values():
        f["fiscal"] = None
    shared, vols = E.build_materials(c, ps)
    msgs = E._volume_messages(c, ps[0], shared, vols[ps[0]["no"]], E.style.EPILOGUE)
    check("【财政收支】" not in msgs[1]["content"], "无财政数据时提示词仍引用【财政收支】")


def test_fiscal_newspaper():
    print("[4e] 报纸经济要闻财政")
    data = dict(make_camp(1)["first"])
    econ = J.render_econ(data)
    for token in ("国家财政", "岁入", "岁出", "赤字", "占GDP", "岁入构成",
                  "铸币收入", "条约收入", "陆军支出", "海军支出",
                  "官僚", "大学", "艺术学院", "建设", "国债利息", "外交协定"):
        check(token in econ, f"经济要闻财政块缺 {token}: {econ}")
    check("税收占岁入" not in econ, "岁入构成仍附带税收占比行")
    check("岁入构成（" not in econ, "岁入构成仍带括注")
    cfg = {"style_system": "legacy", "newspaper_style": J.DEFAULT_STYLE}
    msgs = J.build_section_messages("econ", data, cfg, [], "# 《测试报》")
    user = msgs[1]["content"]
    check("国家财政：岁入" in user, "经济要闻提示词缺财政材料")
    check("国家财政的岁入、岁出" in user, "经济要闻提示词缺财政写作要求")
    clean = dict(data, fiscal=None)
    check("国家财政" not in J.render_econ(clean),
          "无财政数据时经济要闻仍输出财政行")
    check("国家财政" not in J.build_section_messages(
        "econ", clean, cfg, [], "# 《测试报》")[1]["content"],
        "无财政数据时经济要闻提示词仍要求写财政")


def test_fiscal_magazine():
    print("[4f] 杂志导言财政率")
    data = dict(make_camp(1)["first"])
    intro = M._intro_framework(data)
    check("国家财政赤字，占GDP10.4%" in intro, f"杂志导言缺赤字率: {intro}")
    msgs = M.build_intro_messages(data)
    check("国家财政赤字，占GDP10.4%" in msgs[1]["content"],
          "杂志导言提示词缺赤字率")
    clean = dict(data, fiscal=None)
    check("国家财政" not in M._intro_framework(clean),
          "无财政数据时杂志导言仍输出财政行")
    check("国家财政" not in M.build_intro_messages(clean)[1]["content"],
          "无财政数据时杂志导言提示词仍要求写财政")


def test_prompt_meta():
    print("[4d] 提示词去元信息")
    for key in ("system", "front_system", "volume_user", "intro_user", "outro_user",
                "bio_system", "bio_user", "bio_short_user"):
        text = E.style.EPILOGUE[key]
        for bad in ("存档", "事件账本", "逐年指标", "排版端", "节点表", "材料字段"):
            check(bad not in text, f"提示词 {key} 残留元信息: {bad}")


def test_person():
    print("[5] 样本人物")
    c = make_camp(14)
    p = E.person_of(c)
    check(bool(p["name"]) and p["name"] != "无名", f"姓名生成失败: {p['name']}")
    check(p["birth_year"] == 1836, "出生年应为开局年")
    check(p["culture"] in ("南意大利", "希腊"), f"文化抽取异常: {p['culture']}")
    check(p["religion"] in ("天主教", "逊尼派"), f"宗教抽取异常: {p['religion']}")
    check(30 <= p["death_age"] <= 90, f"寿数异常: {p['death_age']}")
    nodes = E.life_nodes(c, p)
    check(1 <= len(nodes) <= 14, f"节点数异常: {len(nodes)}")
    check(all(n["age"] == n["year"] - 1836 for n in nodes), "节点年龄与年份不一致")
    check(nodes == sorted(nodes, key=lambda n: n["year"]), "节点未按年份排序")
    check(all(0 <= n["age"] <= c["end"] - 1836 for n in nodes), "节点超出存档跨度")
    table = E.bio_nodes_table(nodes)
    check("数据依据" not in table, "模型节点表残留数据依据列")
    person_block = E.bio_person_block(c, p)
    for bad in ("开局占", "存档止于", "未记录"):
        check(bad not in person_block, f"人物材料残留元信息: {bad}")

    # 公民权法: 民族至上 → 同化; 文化多元 → 不同化
    strict = dict(c)
    strict["first"] = dict(c["first"])
    strict["first"]["laws"] = {"law_racial_segregation", "law_state_religion"}
    person = dict(p, culture="希腊", religion="逊尼派", is_primary=False,
                  education_law="law_public_schools")
    a = E._assimilation(strict, person)
    check(a["culture_changed"] is True, "种族隔离法下应判同化")
    check(a["assim_year"] == 1836 + 9, f"同化年份应落在入学年: {a['assim_year']}")
    check(a["convert"] is True, "国教法下异教应判皈依")

    open_c = dict(c)
    open_c["first"] = dict(c["first"])
    open_c["first"]["laws"] = {"law_multicultural", "law_freedom_of_conscience"}
    b = E._assimilation(open_c, person)
    check(b["culture_changed"] is False, "文化多元法下不应判同化")
    check(b["convert"] is False, "信仰自由法下不应判皈依")

    primary = dict(p, culture="南意大利", is_primary=True)
    d = E._assimilation(strict, primary)
    check(d["culture_changed"] is False and "主体文化" in d["assim_note"], "主体文化判定错误")


def test_titles():
    print("[6] 题名与排版")
    c = make_camp(14)
    check(E._bio_title(c) == "《王国的同龄人》", f"王国题名错误: {E._bio_title(c)}")
    c2 = dict(c, first=dict(c["first"], govt="军事独裁政府",
                            govt_key="gov_military_dictatorship",
                            govt_law="law_presidential_republic"))
    check(E._bio_title(c2) == "《共和国的同龄人》", f"共和国题名错误: {E._bio_title(c2)}")
    c3 = dict(c, first=dict(c["first"], govt="神权制", govt_key="gov_theocracy",
                            full_name="教宗国"),
              folder="教宗国")
    check(E._bio_title(c3) == "《教宗国的同龄人》", f"无后缀政体应回国名: {E._bio_title(c3)}")

    title, body = E._split_volume("# 第一卷　王座与旧秩序\n\n正文。", 1)
    check(title == "王座与旧秩序", f"卷题解析错误: {title}")
    check(body == "正文。", f"卷题未从正文剥离: {body!r}")
    title, _b = E._split_volume("铁路与工厂\n\n正文。", 2)
    check(title == "铁路与工厂", f"无序号卷题解析错误: {title}")
    title, _b = E._split_volume("卷二·共和初基（1858—1860）\n\n正文。", 2)
    check(title == "共和初基", f"卷号/年份括注剥离失败: {title}")
    title, _b = E._split_volume("### 铁轨与账簿：立宪奠基（1836—1857）\n\n正文。", 1)
    check(title == "铁轨与账簿：立宪奠基", f"含冒号副题解析失败: {title}")
    check(E._strip_lead_headings("【尾声】\n\n正文。") == "正文。", "首行【尾声】未剥离")
    check("卷末总束" not in E._normalize_subsections("### 卷末总束\n\n收束段。", []),
          "机械小标「卷末总束」未剥离")
    title, _b = E._split_volume("这是一句完整的话。", 3)
    check(title == E._volume_title_fallback(3), f"句子不应作卷题: {title}")

    body = E._normalize_subsections(
        "### 一、政治与制度\n甲。\n## 经济与财政\n乙。\n### 附记\n丙。",
        ["政治与制度", "经济与财政", "社会与人口"])
    check("### 一、政治与制度" in body and "### 二、经济与财政" in body,
          f"子目标题未规范化: {body}")
    check("### 附记" in body, "非子目标题被误改")


def test_assemble():
    print("[7] 成稿结构")
    c = make_camp(14)
    ps = E.periodize(c)
    person = E.person_of(c)
    parts = [{"no": p["no"], "start": p["start"], "end": p["end"], "title": f"卷题{p['no']}",
              "text": "### 一、政治与制度\n\n正文。", "subsections": ["政治与制度"]}
             for p in ps]
    md = E._assemble(c, ps, "序论正文。", parts, "尾声正文。", "人物正文。", person)
    for token in ("# 《测试王国封档总评（1836—1849）》", "## 序论", "## 第一卷",
                  "## 尾声", "## 《王国的同龄人》", "## 附一", "## 附二", "## 附三",
                  "| 年份 | 事件 |", "编者：V3 Journal", "本志纪年起于"):
        check(token in md, f"成稿缺 {token}")
    check(md.count("## 第") == len(parts), "分卷数与材料不符")
    for bad in ("报告日期", "生成时间：", "模型：", "年度块", "材料范围", "数据依据"):
        check(bad not in md, f"成稿残留元信息: {bad}")
    check("人物志为一代人的样本" in md, "人物志缺样本说明")
    check("【天下大势】" not in E._normalize_subsections("【天下大势】所记一战。", []),
          "块标签泄漏未清洗")


def test_htmlview():
    print("[8] 阅读页收集")
    tmp = os.path.join(ROOT, "_scratch", f"eph_{os.getpid()}")
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    try:
        sub = os.path.join(tmp, "封档总评")
        os.makedirs(sub)
        with open(os.path.join(sub, "测试国_封档总评_1836_1849.md"), "w", encoding="utf-8") as f:
            f.write("<!-- 篇目: 封档总评 | 报告日期: 1849.11.18 | 生成时间: 2026-10-21 -->\n"
                    "\n# 《测试王国封档总评（1836—1849）》\n\n## 导言\n\n正文。\n")
        entries = htmlview._collect_entries(tmp)
        check(len(entries) == 1, f"应收集 1 篇, 实得 {len(entries)}")
        e = entries[0]
        check(e["type"] == "封档总评", f"类型错误: {e['type']}")
        check(e["year"] == 1849, f"年份应取末年: {e['year']}")
        check(e.get("label") == "1836—1849 年", f"年份标签错误: {e.get('label')}")
        check("meta" not in e, "阅读页条目不应再带页脚元信息")
        check("<h1" in e["html"], "正文未渲染")

        # 多截止年份封档总评并存 + 默认锚定报纸 + 标签页标题仅留国名
        with open(os.path.join(sub, "测试国_封档总评_1836_1860.md"), "w", encoding="utf-8") as f:
            f.write("# 《测试王国封档总评（1836—1860）》\n\n## 序论\n\n新版。\n")
        news_sub = os.path.join(tmp, "报纸")
        os.makedirs(news_sub)
        with open(os.path.join(news_sub, "报纸_1860.md"), "w", encoding="utf-8") as f:
            f.write("# 1860 年报\n\n要闻。\n")
        entries2 = htmlview._collect_entries(tmp)
        ep_entries = [x for x in entries2 if x["type"] == "封档总评"]
        check([x["year"] for x in ep_entries] == [1849, 1860],
              f"多截止年份封档总评应按末年递增收集: {[x['year'] for x in ep_entries]}")
        check([x["label"] for x in ep_entries] == ["1836—1849 年", "1836—1860 年"],
              f"多截止年份标签错误: {[x['label'] for x in ep_entries]}")
        page = htmlview.rebuild_session(os.path.dirname(tmp), os.path.basename(tmp))
        check(bool(page) and os.path.isfile(page), "rebuild_session 应写出 index.html")
        with open(page, encoding="utf-8") as fp:
            html_out = fp.read()
        check(f"<title>{os.path.basename(tmp)}</title>" in html_out,
              "标签页 <title> 应仅保留会话目录名")
        check('has("报纸") ? "报纸"' in html_out,
              "阅读页默认落地页应优先锚定报纸")

        # load_campaign 支持 end_year 截止筛选
        us_dir = os.path.join(ROOT, "output", "美利坚合众国")
        if os.path.isdir(us_dir):
            c1900 = E.load_campaign(us_dir, end_year=1900)
            check(c1900["end"] == 1900 and c1900["start"] == 1836,
                  f"end_year=1900 截断错误: {c1900['start']}—{c1900['end']}")
            check(E.epilogue_path(c1900).endswith("美利坚合众国_封档总评_1836_1900.md"),
                  f"截断后路径命名错误: {E.epilogue_path(c1900)}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_real_session():
    print("[9] 真实会话冒烟")
    d = os.path.join(ROOT, "output", "两西西里")
    if not os.path.isdir(d):
        print("      跳过: output/两西西里 不存在")
        return
    camp = E.load_campaign(d)
    check(camp["span"] == 14, f"两西西里跨度应为 14 年: {camp['span']}")
    ps = E.periodize(camp)
    check(1 <= len(ps) <= 6, f"卷数异常: {len(ps)}")
    check(len(E.ledger_rows(camp)) > 3, "事件账本为空")
    person = E.person_of(camp)
    check(bool(person["name"]), "真实会话姓名生成失败")
    md = E.shared_block(camp, ps)
    check("两西西里王国" in md, "正式国名缺失")


def test_territory_code_diff():
    print("[10] 疆域与附属国按代码对比（改名/分裂州合并/运行时ID变化不误报）")
    # 1) 合成用例: 同州域改名 (意大利属费赞 -> 费赞) 与 同附属国改名 (country_id 不变)
    d12 = {
        "year": 1912, "date": "1912.6.1", "player_tag": "ITA", "player_full": "意大利共和国",
        "govt": "法团国家", "govt_key": "gov_corporate_state",
        "states": [
            {"id": 100, "name": "意大利属费赞", "region": "STATE_LIBYAN_DESERT"},
            {"id": 101, "name": "贝宁", "region": "STATE_BENIN"},
        ],
        "subjects": [{"country_id": 55, "name": "旧附属国名"}],
    }
    d13 = {
        "year": 1913, "date": "1913.6.1", "player_tag": "ITA", "player_full": "意大利共和国",
        "govt": "法团国家", "govt_key": "gov_corporate_state",
        "states": [
            {"id": 200, "name": "费赞", "region": "STATE_LIBYAN_DESERT"},
        ],
        "subjects": [
            {"country_id": 55, "name": "新附属国名"},
            {"country_id": 77, "name": "塞内加尔"},
        ],
    }
    f12, f13 = E._year_facts(d12), E._year_facts(d13)
    camp = {"years": [1912, 1913], "start": 1912, "end": 1913, "span": 2,
            "folder": "意大利", "facts": {1912: f12, 1913: f13}}
    rows13 = [(k, t) for y, k, t, _ in E._event_rows(camp) if y == 1913]
    check(("疆域", "失去贝宁") in rows13, f"1913 应报告失去贝宁: {rows13}")
    check(not any("费赞" in t for _, t in rows13), f"同州域合并改名不应误报得失: {rows13}")
    check(("外交", "塞内加尔成为附属国") in rows13, f"1913 应报告塞内加尔成为附属国: {rows13}")
    check(not any("旧附属国名" in t or "新附属国名" in t for _, t in rows13),
          f"同 country_id 附属国改名不应误报: {rows13}")

    # 2) journal._render_territory_change 面对运行时 state id 重排 (无 region 字段但有 state_id_map)
    prev_raw = {
        "year": 1883,
        "states": [{"id": 16777992, "name": "教宗国属尼日尔河三角洲"}],
        "state_id_map": {"16777992": {"region": "STATE_NIGER_DELTA", "name": "教宗国属尼日尔河三角洲"}},
    }
    cur_raw = {
        "year": 1884,
        "states": [{"id": 33555069, "name": "天国属尼日尔河三角洲"}],
        "state_id_map": {"33555069": {"region": "STATE_NIGER_DELTA", "name": "天国属尼日尔河三角洲"}},
    }
    tc_lines = J._render_territory_change(cur_raw, [prev_raw])
    check(tc_lines == [], f"同州域运行时 id 重排且改名不应触发疆域变动: {tc_lines}")

    # 3) 真实会话 output/教宗国2 1913 年验证 (存在时执行)
    d_papal = os.path.join(ROOT, "output", "教宗国2")
    if os.path.isdir(d_papal):
        pc = E.load_campaign(d_papal)
        erows = E._event_rows(pc)
        r1913 = [(k, t) for y, k, t, _ in erows if y == 1913 and k == "疆域"]
        check(r1913 == [("疆域", "失去贝宁")], f"教宗国2 1913 疆域事件应仅失去贝宁, 实得: {r1913}")
        # 验证无同年「并入X / 失去YY属X」或国名改名成对误报
        for y in pc["years"][1:]:
            fa, fb = pc["facts"][y - 1], pc["facts"][y]
            sm_a, sm_b = E._state_map_of(fa), E._state_map_of(fb)
            overlap = set(sm_a) & set(sm_b)
            yt = [t for yy, k, t, _ in erows if yy == y and k == "疆域"]
            for code in overlap:
                na, nb = sm_a[code], sm_b[code]
                if na != nb:
                    check(not any(na in t or nb in t for t in yt),
                          f"教宗国2 {y} 年 {code} ({na}->{nb}) 不应出现在疆域事件: {yt}")


def test_civil_war_and_name_timeline():
    print("[11] 同 TAG 内战阵营伤亡归属与全档国号沿革")
    # 1) _war_facts 优先按 country_id 锚定玩家阵营（不因同 TAG 误认对手为己方）
    w108 = {
        "id": 108, "start_date": "1913.10.28", "peace_date": "1915.2.3",
        "player_involved": True,
        "casualties_total": 3.24809,
        "casualties_by_side": {"initiator": 1.25557, "target": 1.99252},
        "total_cost": 180000000,
        "participants": [
            {"id": 33554630, "definition": "USA", "name": "美利坚白军", "side": "initiator", "primary": True},
            {"id": 33554653, "definition": "USA", "name": "美利坚联合工团", "side": "target", "primary": True},
            {"id": 999, "definition": "CUB", "name": "古巴", "side": "target", "primary": False},
        ],
    }
    wf = E._war_facts(w108, "USA", player_id=33554653)
    check(wf["civil_war"] is True, f"同 TAG 内战应标 civil_war=True: {wf}")
    check(wf["opponents"] == ["美利坚白军"], f"内战对手应为美利坚白军: {wf['opponents']}")
    check(wf["allies"] == ["古巴"], f"内战盟友应排除己方只留古巴: {wf['allies']}")
    check(abs(wf["player_dead"] - 199252) < 5, f"己方伤亡被倒置: {wf['player_dead']}")
    check(abs(wf["enemy_dead"] - 125557) < 5, f"敌方伤亡被倒置: {wf['enemy_dead']}")

    # 2) 国号沿革：1836 美利坚合众国 → 1912 美利坚联合工团（不拼多余「共和国」）
    d36 = {
        "year": 1836, "date": "1836.1.1", "player": "美利坚合众国", "player_full": "美利坚合众国",
        "player_tag": "USA", "player_country_id": 33554653,
        "govt": "共和国", "govt_key": "gov_presidential_republic", "govt_law": "law_presidential_republic",
        "capital": "华盛顿", "gdp": 1500000000, "pop": 16000000, "sol": 10.5, "literacy": 46.5,
        "prestige": 140, "states": [{"id": 1, "name": "纽约", "region": "STATE_NEW_YORK"}],
    }
    d12 = dict(d36, year=1912, date="1912.1.1", player="美利坚联合工团",
               player_full="美利坚联合工团共和国",  # 模拟旧 raw 的错误后缀
               govt="委员会共和国", govt_key="gov_council_republic", govt_law="law_council_republic",
               gdp=30000000000, pop=90000000)
    d15 = dict(d12, year=1915, date="1915.6.1", wars=[w108])
    facts = {1836: E._year_facts(d36), 1912: E._year_facts(d12), 1915: E._year_facts(d15)}
    camp = {
        "folder": "美利坚合众国", "dir": "", "years": [1836, 1912, 1915],
        "facts": facts, "start": 1836, "end": 1915, "span": 80,
        "first": facts[1836], "last": facts[1915],
        "full_name": facts[1915]["full_name"],
    }
    check(camp["full_name"] == "美利坚联合工团", f"动态国名不应叠加共和国: {camp['full_name']}")
    periods = [{"no": 1, "start": 1836, "end": 1915, "years": 80}]
    shared = E.shared_block(camp, periods)
    check("【国名】1836年美利坚合众国 → 1912年美利坚联合工团" in shared, f"共用块缺国号沿革: {shared}")
    pol_line, *_ = E._volume_polity_and_rulers(camp, periods[0])
    check("本卷国名沿革：1836年起为美利坚合众国 → 1912年起为美利坚联合工团" in pol_line,
          f"分卷概览缺国名沿革: {pol_line}")
    w_lines = E._war_lines(camp, periods[0])
    check("1913—1915（内战）｜对手：美利坚白军" in w_lines, f"战事块未标注内战对手: {w_lines}")
    ev_texts = [t for _y, _k, t, _w in E._event_rows(camp)]
    check("国名由美利坚合众国改为美利坚联合工团" in ev_texts, f"事件表缺更名记录: {ev_texts}")
    check("与美利坚白军爆发内战" in ev_texts and "与美利坚白军结束内战" in ev_texts,
          f"事件表缺内战起止: {ev_texts}")
    md = E._assemble(camp, periods, "序论正文。", [{"no": 1, "start": 1836, "end": 1915,
                     "title": "卷题", "text": "卷正文。"}], "尾声正文。", "", {})
    check("# 《美利坚联合工团封档总评（1836—1915）》" in md, "H1 题名应使用终局正式国名")
    check("国号沿革：1836年美利坚合众国 → 1912年美利坚联合工团" in md, "副题应列明国号沿革")
    (intro_m, _), (outro_m, _) = E._front_messages(camp, periods, shared, "")
    check("1836 年的美利坚合众国与 1915 年的美利坚联合工团" in intro_m[1]["content"],
          f"序论约稿未锚定起止国号: {intro_m[1]['content']}")
    check("1836 年的美利坚合众国至 1915 年的美利坚联合工团" in outro_m[1]["content"],
          f"尾声约稿未锚定起止国号: {outro_m[1]['content']}")


def test_derived_history_blocks():
    print("[12] 史书衍生史料块（政局/破产/股指/外交/城市化/结构转折）")
    tok_dir = os.path.join(ROOT, "output", "德川幕府")
    if os.path.isdir(tok_dir):
        camp = E.load_campaign(tok_dir)
        ps = E.periodize(camp)
        _sh, vols = E.build_materials(camp, ps)
        v3_sec = vols[ps[-1]["no"]]["sections_block"]
        for needle in ("【结构转折提要】", "【政局与权力变迁】", "【金融、物价与实业】",
                       "【外交格局】", "【地方、城市化与治理】",
                       "宣布破产", "全国大选", "1540.37万票", "尊王攘夷运动",
                       "萨长同盟与日本帝国、朝鲜爆发内战", "第3列强", "战争目的："):
            check(needle in v3_sec, f"德川第三卷缺关键衍生史料「{needle}」")
        check("1858｜战争｜与日本帝国" not in v3_sec, "内战编年不应再出现我打我自己")
        # 联盟集合去重检查（第二卷 1841/1842/1845 同为大名+武士+寺社）
        v2_sec = vols[ps[1]["no"]]["sections_block"]
        check("1842年大名、寺社、武士" not in v2_sec, f"同执政联盟不应因顺位微调重复列出: {v2_sec[:400]}")
        app = "\n".join(E._appendix(camp))
        check("列强位次" in app and "股指" in app and "通胀" in app, "附二国情统计应自动扩充通胀/股指/列强位次列")
    else:
        print("      跳过: output/德川幕府 不存在")


def test_peer_event_library():
    print("[13] 《同龄人》事件库与逐年状态机引擎（288条事件 = 旧96 + 新192；18条事件链 = 旧12 + C13–C18 + 地域衣食住行联动）")
    import peer_events as PEV
    import prompt_engine as PE

    errs = PEV.validate_event_library()
    check(not errs, f"事件库校验失败: {errs[:5]}")
    evs, by_id = PEV.load_event_library(force_reload=True)
    check(len(evs) >= 96, f"事件库条数不足 96: {len(evs)}")
    chains = {e.get("chain_id") for e in evs if e.get("chain_id")}
    for cid in (f"C{i:02d}" for i in range(1, 13)):
        check(cid in chains, f"缺少核心事件链 {cid}")

    # 1) 真实德川幕府战役验证
    tok_dir = os.path.join(ROOT, "output", "德川幕府")
    if os.path.isdir(tok_dir):
        camp = E.load_campaign(tok_dir)
        person = E.person_of(camp)
        bm = E.bio_mode_of(camp, person)
        nodes = E.life_nodes(camp, person, bio_mode=bm)
        check(8 <= len(nodes) <= 16, f"德川节点数应在 8-16: {len(nodes)}")
        check(all(n["year"] <= camp["end"] for n in nodes), "truncate 模式严禁越过封档年")
        if camp["span"] >= 40:
            late_nodes = [n for n in nodes if 1867 <= n["year"] <= 1881]
            check(len(late_nodes) >= 2, f"长跨度德川晚段 (1867-1881) 应至少保底 2 条事件: {late_nodes}")
            # 新事件池会把“盘下小铺”提前到 1860 年代前半；它仍须入选节点表（不再限 1867 后），
            # 同时晚段仍保底 2 条事件（由上面的 late_nodes 断言把关）。
            check(any("杂货小铺" in n["event"] or "自营" in n["event"] for n in nodes),
                  f"关键阶层跃升事件 (盘下小铺) 应入选节点表: {nodes}")
        tbl = E.bio_nodes_table(nodes)
        check("{" not in tbl and "}" not in tbl, f"节点表含未替换占位符: {tbl}")
        # 6岁幼童不得标为劳工
        child_nodes = [n for n in nodes if n["age"] < 7]
        check(all(n["role"] != "劳工" for n in child_nodes), f"幼童节点身份异常: {child_nodes}")
        # 婚育时序一致（生子不得早于成婚）
        m_ys = [n["year"] for n in nodes if "完婚" in n["event"] or "结亲" in n["event"]]
        c_ys = [n["year"] for n in nodes if "长子或长女出生" in n["event"]]
        if m_ys and c_ys:
            check(min(c_ys) >= min(m_ys), f"生子早于成婚: m={m_ys}, c={c_ys}")
        blk = E.bio_person_block(camp, person, bio_mode=bm)
        check("迁徙轨迹：" in blk, f"人物小传应含迁徙轨迹: {blk}")
        check("身体与境遇印记：" in blk, f"人物小传应含身体与境遇印记: {blk}")
        brief = PE.compose_epilogue_bio_brief(bio_mode=bm, person=person,
                                              start=camp["start"], end=camp["end"], nodes=nodes)
        check("迁徙轨迹" in brief["dynamic_brief"], f"约稿重心应承接迁徙线索: {brief['dynamic_brief']}")
        if bm == "truncate" and camp["span"] >= 30:
            check(brief["lo"] >= 3000 and brief["hi"] >= 4000,
                  f"30 年以上 truncate 篇幅目标应升档至 3000-4000: {brief['lo']}-{brief['hi']}")
            _bmsgs, bmin = E._bio_messages(camp, E.shared_block(camp, E.periodize(camp)), person, nodes, bm)
            check(bmin == int(brief["lo"] * 0.95), f"重写下限应为 lo*0.95: {bmin} vs {brief['lo']}")

    # 2) 合成验证：战争失腿链（C01）与殖民地独立遣返链（C02）条件与效果可达
    ev_c1 = by_id["war_conscripted"]
    ev_leg = by_id["war_lose_leg"]
    ev_col = by_id["colony_depart_pioneer"]
    ev_exp = by_id["colony_expelled_repatriate"]
    check(ev_c1["chain_id"] == "C01" and ev_leg["chain_id"] == "C01", "C01 失腿链结构错误")
    check("missing_leg" in (ev_leg.get("effects") or {}).get("add_health", []), "war_lose_leg 应添加 missing_leg")
    check(ev_col["chain_id"] == "C02" and ev_exp["chain_id"] == "C02", "C02 殖民地遣返链结构错误")
    check((ev_exp.get("effects") or {}).get("move_to") == "repatriate_dest", "遣返事件 move_to 应为 repatriate_dest")

    # 3) 合成完整模拟：强制高伤亡战争触发 C01 失腿链
    st_war = {
        "year": 1858, "age": 22, "gender": "male", "tier": "lower", "place_kind": "hometown",
        "state": "关东", "region_key": "STATE_KANTO", "place": "水户",
        "birth_state": "关东", "birth_region_key": "STATE_KANTO", "birth_place": "水户",
        "colony_key": "", "colony_name": "", "colony_kind": "",
        "pop_type": "laborers", "role": "劳工", "workplace": "伐木营地", "job_verb": "做",
        "sol": 9.0, "sol_perm_delta": 0.0, "sol_temp_delta": 0.0, "sol_temp_until": 1850,
        "literacy": 40.0, "health": set(), "tags": {"conscripted"},
        "married": False, "children": 0, "parents_alive": True,
    }
    sig_war = {
        "year": 1858, "avg_sol": 9.5, "sol_ratio": 1.0, "laws": set(), "enacted": [], "repealed": [],
        "tech_keys": set(), "new_tech_keys": set(), "new_techs_zh": [], "women_law": "",
        "women_rights_open": False, "free_speech_law": "", "player_war_active": True,
        "player_war_ended": False, "civil_war_active": False,
        "top_war": {"start_year": 1858, "opponents": ["俄罗斯"], "player_dead": 60000, "civil_war": False},
        "war_player_dead": 60000.0, "states_gained": [], "states_lost": [], "subjects_lost": [],
        "state_map": {"STATE_KANTO": "关东"}, "subject_map": {}, "sdet_by_name": {}, "sdet_by_code": {},
        "urban_by_name": {}, "urban_by_reg": {}, "top_urban": [], "max_urban_lv": 5, "colony_targets": [],
        "emigration": [], "capital": "江户", "capital_moved": False, "regime_changed": False,
        "govt": "帝国", "full_name": "日本帝国", "bankruptcy_active": False, "bankruptcy_declared": False,
        "inflation": 2.0, "stock_open": False, "stock_idx": None, "stock_chg": None, "companies": [],
        "mergers": [], "epidemic_active": False, "outbreaks": [], "radicals_pct": 5.0, "loyalists_pct": 5.0,
        "movements": [], "has_election": False, "state_decrees": [], "harvest_conditions": [],
        "birth_rate": 4.0, "death_rate": 2.0, "hazard": 2.0,
    }
    m_w = PEV._cur_state_metrics(st_war, sig_war)
    check(PEV._match_requires(ev_leg, st_war, sig_war, m_w), "应征青年遇 6 万阵亡大战应命中 war_lose_leg")


def test_subject_annex_and_colonial_handover():
    print("[18] 附庸吞并 vs 脱离与殖民地移交傀儡国分流")
    # 1) 附庸吞并 (外交博弈屈服 / 分属州合拢灭亡) vs 附庸真脱离 (仍存活) vs 第三国吞并 vs 并入他附庸
    fa = _fact(
        1856,
        player="索科托", player_country_id=479,
        state_map={"STATE_HAUSALAND": "豪萨兰", "STATE_WADDAI": "索科托属瓦达伊"},
        state_details=[
            {"code": "STATE_HAUSALAND", "name": "豪萨兰", "incorporation": 1.0},
            {"code": "STATE_WADDAI", "name": "索科托属瓦达伊", "incorporation": 1.0},
        ],
        subject_map={"CID_560": "瓦达伊", "CID_572": "塞古", "CID_333": "霍亨索伦", "CID_888": "小邦甲", "CID_889": "小邦乙"},
        subject_details={
            "CID_560": {"name": "瓦达伊", "type": "vassal", "country_id": 560, "tag": "WAD", "states": []},
            "CID_572": {"name": "塞古", "type": "puppet", "country_id": 572, "tag": "SEG", "states": ["STATE_WESTERN_MALI"]},
            "CID_333": {"name": "霍亨索伦", "type": "puppet", "country_id": 333, "tag": "HOH", "states": []},
            "CID_888": {"name": "小邦甲", "type": "vassal", "country_id": 888, "tag": "X1", "states": ["STATE_X1"]},
            "CID_889": {"name": "小邦乙", "type": "vassal", "country_id": 889, "tag": "X2", "states": ["STATE_X2"]},
        },
        living_cids={"479", "560", "572", "333", "888", "889", "1", "900"},
        diplomatic_goals=[
            {"type": "annex_country", "status": "active", "holder": 479, "holder_zh": "索科托", "target": 572, "target_zh": "塞古", "state_zh": "西马里"},
            {"type": "annex_country", "status": "executed", "holder": 1, "holder_zh": "大不列颠", "target": 888, "target_zh": "小邦甲", "state_zh": "甲地"},
        ],
    )
    fb = _fact(
        1857,
        player="索科托", player_country_id=479,
        state_map={"STATE_HAUSALAND": "豪萨兰", "STATE_WADDAI": "瓦达伊", "STATE_WESTERN_MALI": "西马里"},
        state_details=[
            {"code": "STATE_HAUSALAND", "name": "豪萨兰", "incorporation": 1.0},
            {"code": "STATE_WADDAI", "name": "瓦达伊", "incorporation": 1.0},
            {"code": "STATE_WESTERN_MALI", "name": "西马里", "incorporation": 1.0},
        ],
        subject_map={"CID_900": "索科托属西非"},
        subject_details={
            "CID_900": {"name": "索科托属西非", "type": "colony", "country_id": 900, "tag": "COL", "states": ["STATE_X2"]},
        },
        living_cids={"479", "333", "1", "900"},
        diplomatic_goals=[],
    )
    rows = E._territory_and_subject_rows(fa, fb, 1857)
    txts = [f"{k}｜{t}" for _y, k, t, _w in rows]
    check(any("疆域｜吞并附属国瓦达伊、塞古" in x for x in txts), f"吞并附庸分流错误: {txts}")
    check(any("外交｜霍亨索伦脱离附属" in x for x in txts), f"存活附庸脱离分流错误: {txts}")
    check(any("外交｜附属国小邦甲被大不列颠吞并" in x for x in txts), f"他国吞并附庸分流错误: {txts}")
    check(any("外交｜附属国小邦乙并入索科托属西非" in x for x in txts), f"并入他附庸分流错误: {txts}")
    check(not any("瓦达伊脱离" in x or "塞古脱离" in x for x in txts), f"被吞并附庸不应出现脱离: {txts}")

    # 2) 海外地区移交殖民地傀儡国: 精确路径 (cur_subjects 带 states) — 新设 & 既有
    fa_col = _fact(
        1880, player="索科托", player_country_id=479,
        state_map={"STATE_HAUSALAND": "豪萨兰", "STATE_SENEGAL": "索科托属塞内加尔", "STATE_GUINEA": "索科托属几内亚", "STATE_CONGO": "索科托属刚果"},
        state_details=[
            {"code": "STATE_HAUSALAND", "name": "豪萨兰", "incorporation": 1.0},
            {"code": "STATE_SENEGAL", "name": "索科托属塞内加尔", "incorporation": 0.0},
            {"code": "STATE_GUINEA", "name": "索科托属几内亚", "incorporation": 0.0},
            {"code": "STATE_CONGO", "name": "索科托属刚果", "incorporation": 0.0},
        ],
        subject_map={"CID_901": "索科托属中非"},
        subject_details={
            "CID_901": {"name": "索科托属中非", "type": "colony", "country_id": 901, "tag": "C1", "states": ["STATE_GABON"]},
        },
        living_cids={"479", "901"},
    )
    fb_col = _fact(
        1881, player="索科托", player_country_id=479,
        state_map={"STATE_HAUSALAND": "豪萨兰"},
        state_details=[{"code": "STATE_HAUSALAND", "name": "豪萨兰", "incorporation": 1.0}],
        subject_map={"CID_901": "索科托属中非", "CID_902": "索科托属塞内加尔"},
        subject_details={
            "CID_901": {"name": "索科托属中非", "type": "colony", "country_id": 901, "tag": "C1", "states": ["STATE_GABON", "STATE_CONGO"]},
            "CID_902": {"name": "索科托属塞内加尔", "type": "colony", "country_id": 902, "tag": "C2", "states": ["STATE_SENEGAL", "STATE_GUINEA"]},
        },
        living_cids={"479", "901", "902"},
    )
    rows_col = E._territory_and_subject_rows(fa_col, fb_col, 1881)
    txts_col = [f"{k}｜{t}" for _y, k, t, _w in rows_col]
    check(any("疆域｜划出索科托属塞内加尔、索科托属几内亚设立殖民地政府索科托属塞内加尔" in x for x in txts_col), f"新设殖民地政府分流错: {txts_col}")
    check(any("疆域｜将索科托属刚果移交附属国索科托属中非" in x for x in txts_col), f"移交既有殖民地政府分流错: {txts_col}")
    check(not any("失去" in x for x in txts_col), f"移交殖民地傀儡国不应报失去: {txts_col}")
    check(not any("索科托属塞内加尔成为附属国" in x for x in txts_col), f"已通过划出设立表述的殖民地政府不应重复报成为附属国: {txts_col}")

    # 3) 存量旧快照兜底路径 (无附庸 states): 和平移交未并入殖民地 vs 战时/内战丢本土不误判
    fa_leg = _fact(
        1882, player="索科托", player_country_id=479,
        state_map={"STATE_HAUSALAND": "豪萨兰", "STATE_SENEGAL": "索科托属塞内加尔"},
        state_details=[
            {"code": "STATE_HAUSALAND", "name": "豪萨兰", "incorporation": 1.0},
            {"code": "STATE_SENEGAL", "name": "索科托属塞内加尔", "incorporation": 0.0},
        ],
        subject_map={}, subject_details={}, living_cids={"479"},
    )
    fb_leg = _fact(
        1883, player="索科托", player_country_id=479,
        state_map={"STATE_HAUSALAND": "豪萨兰"},
        state_details=[{"code": "STATE_HAUSALAND", "name": "豪萨兰", "incorporation": 1.0}],
        subject_map={"CID_902": "索科托属西非"},
        subject_details={"CID_902": {"name": "索科托属西非", "type": "colony", "country_id": 902, "tag": "C2", "states": []}},
        living_cids={"479", "902"},
    )
    txts_leg = [f"{k}｜{t}" for _y, k, t, _w in E._territory_and_subject_rows(fa_leg, fb_leg, 1883)]
    check(any("划出索科托属塞内加尔设立殖民地政府索科托属西非" in x for x in txts_leg), f"旧快照殖民地兜底失败: {txts_leg}")

    # 内战切边 / 本土州丧失绝不误判为移交殖民地
    fb_cw = _fact(
        1883, player="索科托", player_country_id=99999,
        state_map={}, state_details=[],
        subject_map={"CID_902": "索科托属西非"},
        subject_details={"CID_902": {"name": "索科托属西非", "type": "colony", "country_id": 902, "tag": "C2", "states": []}},
        living_cids={"99999", "902"},
    )
    txts_cw = [f"{k}｜{t}" for _y, k, t, _w in E._territory_and_subject_rows(fa_leg, fb_cw, 1883)]
    check(any("疆域｜失去豪萨兰、索科托属塞内加尔" in x for x in txts_cw), f"内战切边丢地不应误判为移交殖民地: {txts_cw}")

    # 4) journal._render_territory_change 同步分流
    prev_raw = {
        "year": 1880, "player": "索科托", "player_country_id": 479,
        "states": [
            {"id": 1, "region": "STATE_HAUSALAND", "name": "豪萨兰", "incorporation": 1.0},
            {"id": 2, "region": "STATE_SENEGAL", "name": "索科托属塞内加尔", "incorporation": 0.0, "top_culture": "沃洛夫"},
        ],
        "subjects": [],
    }
    cur_raw = {
        "year": 1881, "player": "索科托", "player_country_id": 479,
        "states": [{"id": 1, "region": "STATE_HAUSALAND", "name": "豪萨兰", "incorporation": 1.0}],
        "subjects": [{"name": "索科托属塞内加尔", "type": "colony", "country_id": 902, "states": ["STATE_SENEGAL"]}],
    }
    tc_lines = "\n".join(J._render_territory_change(cur_raw, history=[prev_raw]))
    check("划出「索科托属塞内加尔」设立殖民地政府「索科托属塞内加尔」" in tc_lines and "我国失去" not in tc_lines,
          f"年度报纸殖民地移交分流失败: {tc_lines}")

    # 5) journal_save._extract_subjects 从 states.database 提取附庸 states 列表
    fake_melt = (
        b'{"states":{"database":{"10":{"country":479,"region":"STATE_HAUSALAND"},'
        b'"11":{"country":902,"region":"STATE_SENEGAL"},'
        b'"12":{"country":902,"region":"STATE_GUINEA"}}}}'
    )
    subs = S._extract_subjects(
        fake_melt, 479, {}, index={},
        pacts=[{"action": "colony", "first": 479, "second": 902, "second_name": "索科托属塞内加尔"}],
    )
    check(len(subs) == 1 and subs[0].get("states") == ["STATE_GUINEA", "STATE_SENEGAL"],
          f"_extract_subjects 未提取附庸州域列表: {subs}")

    # 6) 审计加固回归: 精确路径遇 player_changed 不误判移交; 附庸键 TAG/name→CID 切换不双报;
    #    仅在当年 fb 出现的第三国吞并已消失附庸目标仍能被 _year_facts 保留并识别
    tr_cw, tl_cw = J.classify_lost_states(
        [("STATE_SENEGAL", "索科托属塞内加尔", 0.0, None)],
        prev_subjects=[],
        cur_subjects=[{"name": "新政权殖民地", "type": "colony", "country_id": 999, "states": ["STATE_SENEGAL"]}],
        player_name="索科托", player_changed=True,
    )
    check(not tr_cw and len(tl_cw) == 1, f"精确路径 player_changed 不应判为移交: tr={tr_cw}, tl={tl_cw}")

    fa_key = _fact(
        1860, player="索科托", player_country_id=479,
        subject_map={"瓦达伊": "瓦达伊"},
        subject_details={"瓦达伊": {"name": "瓦达伊", "type": "vassal", "country_id": None, "tag": "", "states": []}},
        living_cids={"479", "560"},
    )
    fb_key = _fact(
        1861, player="索科托", player_country_id=479,
        subject_map={"CID_560": "瓦达伊"},
        subject_details={"CID_560": {"name": "瓦达伊", "type": "vassal", "country_id": 560, "tag": "", "states": []}},
        living_cids={"479", "560"},
    )
    check(not E._territory_and_subject_rows(fa_key, fb_key, 1861),
          f"同名附庸键从 name 切至 CID 不应产生假事件: {E._territory_and_subject_rows(fa_key, fb_key, 1861)}")

    yf_fb = E._year_facts({
        "year": 1875, "player": "索科托", "player_country_id": 479,
        "states": [{"region": "STATE_HAUSALAND", "name": "豪萨兰", "incorporation": 1.0}],
        "subjects": [],
        "country_names": {"479": "索科托", "1": "大不列颠"},
        "war_goals": [{"war": 4294967295, "type": "annex_country", "status": "executed",
                       "holder": 1, "holder_zh": "大不列颠", "target": 888, "target_zh": "小邦甲",
                       "state_zh": "甲地", "nl": "大不列颠要求吞并小邦甲"}],
    })
    check(any(g.get("target") == 888 and g.get("holder") == 1 for g in yf_fb.get("diplomatic_goals") or []),
          f"_year_facts 漏掉了针对刚消失附庸的第三国吞并目标: {yf_fb.get('diplomatic_goals')}")


def main():
    test_periodize()
    test_ticks()
    test_ledger()
    test_spacing()
    test_materials()
    test_fiscal_extract()
    test_fiscal_block()
    test_fiscal_newspaper()
    test_fiscal_magazine()
    test_prompt_meta()
    test_person()
    test_titles()
    test_assemble()
    test_htmlview()
    test_real_session()
    test_territory_code_diff()
    test_civil_war_and_name_timeline()
    test_derived_history_blocks()
    test_peer_event_library()
    test_subject_annex_and_colonial_handover()
    print()
    if FAIL:
        print(f"共 {len(FAIL)} 项失败")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
