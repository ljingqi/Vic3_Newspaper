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
    d2 = _base_data(player="普鲁士", capital="柏林", govt="专制君主国",
                    govt_key="gov_absolute_kingdom")
    full = journal.full_country_name(
        "普鲁士", journal.GOVT_NAMES.get(d2["govt"], d2["govt"]),
        d2.get("govt_law"), d2.get("govt_key"))
    check(full == "普鲁士王国", f"正式国名 {full!r}")
    msgs2 = journal.build_masthead_messages(d2, st)
    check("合并政体后的正式国名" not in msgs2[1]["content"],
          "正式国名与通称不同时仍保留括注")
    check(f"【国名】{full}" in msgs2[1]["content"],
          f"国名行未直接给正式全名: {msgs2[1]['content']}")


def test_history_table():
    import currency
    d = _base_data()
    d["pop_cultures"] = [{"name": "南意大利", "pct": 68.9}]
    d["pop_religions"] = [{"name": "catholic", "pct": 99.8}]
    d["currency"] = "法郎"
    d["exchange_rates"] = {"法郎": 1.0}
    d["gdp"] = 102_742_917_946
    d["pop"] = 101_812_615
    d["price_index"] = {"index": 100.0, "real_gdp": 122_458_781_818, "inflation": -0.4}
    hist = [dict(d, year=1838, gdp=60_090_475_189, pop=80_711_776,
                 price_index={"index": 100.0, "real_gdp": 69_710_528_060, "inflation": -0.5})]
    lines = journal.render_history_table(d, hist).splitlines()
    check(lines[1].startswith("| 年份 |"), "历史表首行不是表头")
    check(lines[2].startswith("| --- |"), "历史表缺少 Markdown 分隔行")
    for ln in lines[3:]:
        check(bool(ln.strip()), "历史表存在空数据行")
    joined = "\n".join(lines)
    check("1,027亿4,292万法郎" in joined, f"历史表 GDP 未精确到万位亿万分段: {joined}")
    check("1亿181万人" in joined, f"历史表亿级人口未精确到万位: {joined}")
    check("8,071万人" in joined, f"历史表千万级人口未精确到万位: {joined}")
    check("1,224亿5,878万法郎" in joined, f"历史表实际GDP未精确到万位: {joined}")
    # 小国边界验证
    check(currency.format_wan_number(8_420, "人") == "8,420人", "万以下应保留整数")
    check(currency.format_wan_number(45_678, "人") == "4.6万人", "1万~10万应保留1位小数万")
    check(currency.format_wan_number(99_960, "人") == "10万人", "9.996万进位应归10万")
    check(currency.format_wan_number(99_996_000, "人") == "1亿人", "进位整亿不带0万")


def test_ownership_skip():
    s = ("教宗视察了位于罗马涅省的金融区"
         "（该建筑物完全由本楼从业者所有（从业者以资本家、店主为主））")
    out = journal._strip_redundant_ruler_ownership(s)
    check("本楼从业者" not in out, "金融区活动仍保留冗余所有权说明")
    check(journal._ownership_lines_for_workplace({"summary": "x"}, "金融区") == [],
          "金融区采访仍输出所有权行")


def test_migration_lines():
    txt = "\n".join(journal._migration_fact_lines({
        "mass_migrations": [{
            "direction": "inbound", "culture_zh": "德意志", "target_state": "阿拉善",
            "origin_country": "普鲁士", "annual_in_people": 600,
        }],
        "migration_summary": {
            "total_annual_in": 600, "total_annual_out": 0, "net_annual": 600,
            "top_inbound_states": [{"state": "宁夏", "annual_in": 1200,
                                    "foreign_countries": ["普鲁士"], "domestic_count": 2}],
        },
    }))
    check("涌入阿拉善" in txt and "600人" in txt, f"大规模移民未输出迁入潮: {txt}")
    check("全国人口流动" in txt and "各州全年合计迁入约600人" in txt, f"全国流动汇总异常: {txt}")
    check("热门迁入州：宁夏" in txt, f"热门迁入州缺失: {txt}")
    check("\n".join(journal._migration_fact_lines({})) == "",
          "无迁移数据时仍输出移民行动")
    check(journal._migration_fact_lines({"migrations": [
        {"origin_state": "苏州", "target_name": "阿拉善", "num_people": 100}]}) == [],
        "旧 migrations 字段不应再产出移民行")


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


def test_defensive_pact_parties():
    d = _base_data(treaties=[{
        "name": "中美共同防御条约", "first_name": "美利坚合众国", "second_name": "中美洲",
        "date": "1860.3.16",
        "articles": [{"article": "defensive_pact", "from": None, "to": None}],
    }])
    txt = journal.render_diplo(d)
    check("？" not in txt, f"条约出现问号占位: {txt}")
    check("美利坚合众国与中美洲缔结共同防御之约" in txt,
          f"共同防御条款未写出双方: {txt}")


def test_pact_subject_direction():
    pacts = []
    for i, (action, _phrases) in enumerate(journal._PACT_ACTION_PHRASES.items()):
        fname, sname = f"甲{i}", f"乙{i}"
        pacts.append({
            "action": action, "first": 1, "second": 100 + i,
            "first_name": "大清", "second_name": fname,
            "start_date": "1836.1.8",
        })
        pacts.append({
            "action": action, "first": 200 + i, "second": 1,
            "first_name": sname, "second_name": "大清",
            "start_date": "1836.1.9",
        })
    txt = journal.render_diplo(_base_data(
        player="大清", player_country_id=1, pacts=pacts))
    for i, (action, (first_tpl, second_tpl)) in enumerate(
            journal._PACT_ACTION_PHRASES.items()):
        other_f, other_s = f"甲{i}", f"乙{i}"
        check(first_tpl.format(other=other_f) in txt,
              f"{action} 玩家为 first 时主语/方向错误: {txt}")
        check(second_tpl.format(other=other_s) in txt,
              f"{action} 玩家为 second 时主语/方向错误: {txt}")
    check("大清与甲" not in txt and "乙0与大清" not in txt,
          f"外交行动仍以国名而非「我国」作主谓: {txt}")


def test_tariff_goods():
    d = _base_data(treaties=[{
        "name": "关税条约", "first_name": "中美洲", "second_name": "美利坚合众国",
        "date": "1860.3.16",
        "articles": [{"article": "no_tariffs", "from": "中美洲", "to": "美利坚合众国",
                      "meta": {"kind": "goods", "goods": "发动机", "key": "engines"}},
                     {"article": "no_subventions", "from": "中美洲", "to": "美利坚合众国",
                      "meta": {"kind": "goods", "goods": "发动机", "key": "engines"}}],
    }])
    txt = journal.render_diplo(d)
    check("发动机" in txt, f"免税/补助条款丢了商品名: {txt}")
    check(txt.count("发动机") == 2, f"商品名未逐条写出: {txt}")


def test_tag_name_safe():
    check(journal.country_display_name("D01", "D01") == "地方起义军",
          "D## 裸标签未转写")
    check(journal.country_display_name("UCA", "UCA") == "无名国家",
          "裸 TAG 未转写")
    check(journal.country_display_name("中美洲", "UCA") == "中美洲",
          "正常国名被改写")


def test_state_flavor_paragraph():
    para = journal._state_flavor_paragraph([
        "- 省情·路网：苏州官道纵横。",
        "- 省情·行政：苏州政令通畅；",
        "- 殖民地情·人群：以蒙古、哈萨克裔居多！",
    ])
    check(para == "苏州官道纵横。苏州政令通畅。以蒙古、哈萨克裔居多！",
          f"州情速写未合成单段: {para}")
    check("\n" not in para and "- " not in para and "省情·" not in para
          and "殖民地情·" not in para, f"州情速写仍残留列表标签: {para}")
    check(journal._state_flavor_paragraph([]) == "",
          "空州情行仍产出文本")


def test_movement_custom_loc():
    import journal_save
    loc = {
        "movement_royalist_absolutist":
            "[COUNTRY.GetCustom('absolutist_or_tsarist_movement')]运动",
        "movement_royalist_absolutist_name":
            "$movement_royalist_absolutist$",
        "movement_royalist_absolutist_short": "专制",
        "absolutist_movement": "专制",
        "tsarist_movement": "沙皇",
        "movement_yugoslav_national_name":
            "[COUNTRY.GetCustom('illyrian_or_yugoslav_movement')]民族主义运动",
        "illyrian_movement": "伊利里亚",
        "yugoslav_movement": "南斯拉夫",
        "movement_unknown": "[COUNTRY.GetCustom('unknown')]运动",
        "movement_unknown_name": "$movement_unknown$",
        "movement_unknown_short": "未知",
    }
    name = journal_save._movement_display_name(
        "movement_royalist_absolutist", {}, loc,
        primary_culture_keys=["han"])
    check(name == "专制运动", f"大清专制运动名错误: {name}")
    name = journal_save._movement_display_name(
        "movement_royalist_absolutist", {}, loc,
        primary_culture_keys=["russian"])
    check(name == "沙皇运动", f"俄国专制运动名错误: {name}")
    name = journal_save._movement_display_name(
        "movement_yugoslav_national", {}, loc,
        primary_culture_keys=["croat"])
    check(name == "伊利里亚民族主义运动", f"克罗地亚运动名错误: {name}")
    name = journal_save._movement_display_name(
        "movement_yugoslav_national", {}, loc,
        primary_culture_keys=["serbian"])
    check(name == "南斯拉夫民族主义运动", f"塞尔维亚运动名错误: {name}")
    name = journal_save._movement_display_name(
        "movement_unknown", {}, loc, primary_culture_keys=["han"])
    check(name == "未知" and "[" not in name,
          f"未知 GetCustom 未退回短名: {name}")


def test_legislature_seats():
    check(journal.legislature_seats(16868266) == 251, "1866 年下院席位数不对")
    check(journal.legislature_seats(1696268) == 117, "1836 年下院席位数不对")
    check(journal.upper_house_seats(16868266) == 151, "1866 年上院席位数不对")
    igs = [
        {"name": "ig_petty_bourgeoisie", "clout_pct": 23.4},
        {"name": "ig_industrialists", "clout_pct": 19.9},
        {"name": "ig_armed_forces", "clout_pct": 14.2},
        {"name": "ig_intelligentsia", "clout_pct": 13.0},
        {"name": "ig_catholic_church", "clout_pct": 11.8},
        {"name": "ig_landowners", "clout_pct": 9.2},
        {"name": "ig_trade_unions", "clout_pct": 5.3},
        {"name": "ig_rural_folk", "clout_pct": 3.1},
    ]
    seats = journal.ig_seat_map(igs, 151)
    check(sum(seats.values()) == 151, f"上院分席总数不等于院席数: {seats}")
    check(seats.get("ig_intelligentsia") == 20, f"知识分子上院席位数不对: {seats}")
    check(journal.ig_seat_text(igs[3], seats, "参议院") == "参议院20席", "上院席位文案不对")
    check(journal.ig_seat_map([], 151) == {}, "无集团时仍分配席位")


def test_chamber_names():
    table = journal.load_chamber_names()
    names = table.get("names") or {}
    cats = ("monarchy", "social_monarchy", "parliamentary_republic",
            "presidential_republic", "council_republic", "theocracy",
            "chiefdom", "other")
    spheres = ("sinic", "west", "islam", "other")
    for cat in cats:
        for sphere in spheres:
            cell = (names.get(cat) or {}).get(sphere) or {}
            check(cell.get("upper") and cell.get("lower"),
                  f"命名表缺格: {cat} × {sphere}")
    uca = journal.chamber_names({"govt_law": "law_presidential_republic",
                                 "player_tag": "UCA"})
    check((uca["upper"], uca["lower"]) == ("参议院", "众议院"),
          f"中美洲命名不对: {uca}")
    gbr = journal.chamber_names({"govt_law": "law_monarchy", "player_tag": "GBR"})
    check((gbr["upper"], gbr["lower"]) == ("贵族院", "平民院"),
          f"英国命名不对: {gbr}")
    bel = journal.chamber_names({"govt_law": "law_monarchy", "player_tag": "BEL"})
    check((bel["upper"], bel["lower"]) == ("参议院", "众议院"),
          f"比利时命名不对: {bel}")
    fra = journal.chamber_names({"govt_law": "law_parliamentary_republic",
                                 "govt_key": "gov_french_3rd_republic_parliamentary",
                                 "player_tag": "FRA"})
    check((fra["upper"], fra["lower"]) == ("参议院", "众议院"),
          f"法国第三共和国命名不对: {fra}")
    # 委员会制默认：全文化圈均为 中央委员会 / 人民代表大会；RUS 与 gov_soviet_* 下院为 苏维埃
    for tag, want in (
        ("USA", ("中央委员会", "人民代表大会")),
        ("CHI", ("中央委员会", "人民代表大会")),
        ("TUR", ("中央委员会", "人民代表大会")),
        ("BEL", ("中央委员会", "人民代表大会")),
        ("RUS", ("中央委员会", "苏维埃")),
    ):
        got = journal.chamber_names({"govt_law": "law_council_republic", "player_tag": tag})
        check((got["upper"], got["lower"]) == want, f"{tag} 委员会制命名不对: {got}")
    sov = journal.chamber_names({"govt_law": "law_council_republic",
                                 "govt_key": "gov_soviet_republic", "player_tag": "UKR"})
    check((sov["upper"], sov["lower"]) == ("中央委员会", "苏维埃"), f"苏维埃兜底命名不对: {sov}")
    # 无政府 / 幕府 / 技术官僚 / 法团国家 / 帝俄 / 神权 / 西方酋邦
    anarchy = journal.chamber_names({"govt_law": "law_council_republic",
                                     "dop_law": "law_anarchy", "player_tag": "USA"})
    check((anarchy["upper"], anarchy["lower"]) == ("公社联席会", "公社大会"), f"无政府命名不对: {anarchy}")
    bakufu = journal.chamber_names({"govt_law": "law_monarchy", "dop_law": "law_bakufu",
                                    "govt_key": "gov_shogunate", "player_tag": "JAP"})
    check(bakufu["upper"] == "幕阁", f"幕府上院命名不对: {bakufu}")
    jap_emp = journal.chamber_names({"govt_law": "law_monarchy", "dop_law": "law_landed_voting",
                                     "player_tag": "JAP"})
    check((jap_emp["upper"], jap_emp["lower"]) == ("贵族院", "众议院"), f"日本帝国议会命名不对: {jap_emp}")
    tech = journal.chamber_names({"govt_law": "law_presidential_republic",
                                  "dop_law": "law_technocracy", "player_tag": "USA"})
    check(tech["upper"] == "技术评议会", f"技术官僚上院命名不对: {tech}")
    corp = journal.chamber_names({"govt_law": "law_corporate_state", "player_tag": "ITA"})
    check((corp["upper"], corp["lower"]) == ("职团评议院", "国民议会"), f"法团国家命名不对: {corp}")
    fasc = journal.chamber_names({"govt_law": "law_corporate_state",
                                  "govt_key": "gov_fascist_corporate_state", "player_tag": "ITA"})
    check((fasc["upper"], fasc["lower"]) == ("大评议会", "职团议会"), f"法西斯法团命名不对: {fasc}")
    rus_m = journal.chamber_names({"govt_law": "law_monarchy", "player_tag": "RUS"})
    check((rus_m["upper"], rus_m["lower"]) == ("国务会议", "国家杜马"), f"帝俄两院命名不对: {rus_m}")
    pap = journal.chamber_names({"govt_law": "law_theocracy", "player_tag": "PAP"})
    check((pap["upper"], pap["lower"]) == ("枢机院", "教民大会"), f"教宗国命名不对: {pap}")
    prot_t = journal.chamber_names({"govt_law": "law_theocracy", "player_tag": "PRU",
                                    "religion": "protestant"})
    check((prot_t["upper"], prot_t["lower"]) == ("教务院", "教民大会"), f"新教神权命名不对: {prot_t}")
    west_c = journal.chamber_names({"govt_law": "law_chiefdom", "player_tag": "USA"})
    check((west_c["upper"], west_c["lower"]) == ("酋长院", "部众大会"), f"西方酋邦命名不对: {west_c}")


def test_party_seat_map():
    parties = [
        {"name": "自由贸易党", "votes": 3765645},
        {"name": "自由党", "votes": 3333376},
        {"name": "保守党", "votes": 1919690},
        {"name": "激进党", "votes": 1838223},
    ]
    seats = journal.party_seat_map(parties, 251)
    check(seats == {"自由贸易党": 87, "自由党": 77, "保守党": 44, "激进党": 43},
          f"下院政党分席不对: {seats}")
    check(sum(seats.values()) == 251, f"下院分席总数不对: {seats}")
    check(journal.party_seat_map([], 251) == {}, "无政党时仍分配席位")
    check(journal.party_seat_map(parties, None) == {}, "无院席数时仍分配席位")


def test_no_election_no_lower():
    data = {
        "govt_law": "law_presidential_republic", "player_tag": "UCA",
        "pop": 16868266, "interest_groups": [
            {"name": "小市民", "clout_pct": 60.0, "in_government": True},
            {"name": "实业家", "clout_pct": 40.0},
        ],
    }
    check(not journal.has_elections(data), "无选举数据被判为有选举")
    txt = journal.render_politics(data)
    check("参议院" in txt, f"无选举国家缺上院: {txt}")
    check("下院" not in txt and "众议院" not in txt,
          f"无选举国家仍渲染下院: {txt}")


def test_party_name_fallback():
    import journal_save
    check(journal_save._PARTY_NAME_FALLBACK.get("radical_party") == "激进党",
          "激进党缺中文兜底名")
    check(journal_save._PARTY_NAME_FALLBACK.get("revolutionary_party") == "革命党",
          "革命党缺中文兜底名")
    # 政党动态命名求值: has_global_variable / has_variable / has_technology_researched
    blob = (b'{"meta_data":{"game_date":"1839.1.1"},'
            b'"variables":{"data":[{"flag":"labour_movement_researched","data":{"type":"boolean"}}]}}')
    gvars = journal_save._global_variables(blob)
    check("labour_movement_researched" in gvars and "american_civil_war" not in gvars,
          f"全局变量提取异常: {gvars}")
    ast_rep = journal_save._pdx_parse("c:USA ?= THIS has_global_variable = american_civil_war")
    ast_whig = journal_save._pdx_parse(
        "OR = { AND = { country_has_primary_culture = cu:dixie NOT = { c:USA ?= this } } "
        "AND = { c:USA ?= this NOT = { has_global_variable = american_civil_war } } }"
    )
    ctx_pre = {
        "tag": "USA", "cultures": {"yankee", "dixie"}, "religion": "protestant",
        "laws": set(), "global_vars": gvars, "vars": {"monroe_doctrine"},
        "techs": {"democracy", "egalitarianism"}, "date": (1839, 1, 1),
    }
    check(journal_save._party_and_value(ast_rep, ctx_pre) is False, "内战前共和党分支误命中")
    check(journal_save._party_and_value(ast_whig, ctx_pre) is True, "内战前美国辉格党分支未命中")
    ctx_post = dict(ctx_pre, global_vars=gvars | {"american_civil_war"})
    check(journal_save._party_and_value(ast_rep, ctx_post) is True, "内战后美国共和党分支未命中")
    check(journal_save._party_and_value(ast_whig, ctx_post) is False, "内战后美国辉格党分支仍命中")
    check(journal_save._party_eval_one("has_variable", "=", "monroe_doctrine", ctx_pre) is True,
          "has_variable 命中失败")
    check(journal_save._party_eval_one("has_variable", "=", "absent_var", ctx_pre) is False,
          "has_variable 未命中应为 False")
    check(journal_save._party_eval_one("has_technology_researched", "=", "democracy", ctx_pre) is True,
          "has_technology_researched 命中失败")
    check(journal_save._party_eval_one("has_technology_researched", "=", "tech:socialism", ctx_pre) is False,
          "has_technology_researched 未命中应为 False")
    check(journal_save._party_eval_one("has_global_variable", "=", "x", {"tag": "USA"}) is None,
          "缺省上下文应维持三值 None")


def test_amendment_no_effect():
    for key, text in journal.POLITICAL_CONCESSION_TEXT.items():
        for bad in ("提高", "支持度", "增长", "上升", "大增", "极增", "两成",
                    "三成", "四成"):
            check(bad not in text, f"修正案 {key} 仍含机制效果词「{bad}」: {text}")
    check("%" not in "".join(journal.POLITICAL_CONCESSION_TEXT.values()),
          "修正案仍写百分比")


def test_treaty_monopoly_and_extras():
    import journal_save
    # 1. acquire_monopoly_for_company: company + building_type
    detail, meta = journal_save._article_detail(
        {"article": "acquire_monopoly_for_company",
         "inputs": [{"company": 42}, {"building_type": "building_textile_mills"}]},
        company_names={42: "中美纺织公司"},
    )
    check(meta and meta.get("kind") == "monopoly", f"monopoly meta 错误: {meta}")
    check(meta.get("company") == "中美纺织公司", f"company 解析错误: {meta}")
    check(bool(meta.get("building")), f"building 解析为空: {meta}")
    nat = journal_save._article_natural(
        "acquire_monopoly_for_company", "法兰西共和国", "中美洲", meta)
    check("中美纺织公司" in nat and meta["building"] in nat, f"垄断 natural 错误: {nat}")
    # 2. transfer_subject
    d2, m2 = journal_save._article_detail(
        {"article": "transfer_subject", "inputs": [{"country": 99}]},
        country_id_names={99: "尼加拉瓜"},
    )
    check(m2 and m2.get("country") == "尼加拉瓜", f"属国 meta 错误: {m2}")
    t2 = journal._period_article_text(
        {"article": "transfer_subject", "meta": m2}, "西班牙", "中美洲", m2, {})
    check(t2 == "西班牙将属国尼加拉瓜转让给中美洲", f"属国公文句错误: {t2}")
    # 3. ship_transfer
    d3, m3 = journal_save._article_detail(
        {"article": "ship_transfer", "inputs": [{"ship": 7}]},
        ship_names={7: "圣萨尔瓦多"},
    )
    t3 = journal._period_article_text(
        {"article": "ship_transfer", "meta": m3}, "法兰西共和国", "中美洲", m3, {})
    check(t3 == "法兰西共和国将「圣萨尔瓦多」号舰船移交给中美洲", f"舰船移交句错误: {t3}")
    # 4. host_power_bloc_embassy 方向修正
    t4 = journal._period_article_text(
        {"article": "host_power_bloc_embassy"}, "法兰西共和国", "中美洲", {}, {})
    check(t4 == "法兰西共和国准许中美洲在本国设立势力集团领事馆", f"领事馆方向错误: {t4}")

    # establish_protectorate / establish_tributary / offer_embassy 方向与未知条款防键泄露
    t5 = journal._period_article_text(
        {"article": "establish_protectorate", "natural": "埃及对法兰西共和国实施establish_protectorate"},
        "埃及", "法兰西共和国", {}, {})
    check(t5 == "埃及成为法兰西共和国的受保护国", f"受保护国渲染错误: {t5}")
    t6 = journal._period_article_text(
        {"article": "establish_tributary"}, "安南", "大清", {}, {})
    check(t6 == "安南成为大清的朝贡国", f"朝贡国渲染错误: {t6}")
    t7 = journal._period_article_text(
        {"article": "offer_embassy"}, "法兰西共和国", "埃及", {}, {})
    check(t7 == "埃及在法兰西共和国设立使馆", f"使馆方向反转: {t7}")
    t8 = journal_save._article_natural("establish_protectorate", "埃及", "法兰西共和国", None)
    check(t8 == "埃及成为法兰西共和国的受保护国", f"natural 受保护国错误: {t8}")
    t9 = journal_save._article_natural("future_unknown_article_key", "甲国", "乙国", None)
    check("future_unknown_article_key" not in t9, f"未知条约键泄露: {t9}")


def test_ruler_inspection_and_ownership():
    import journal_save
    # 结构化多持有者 (同为 private 桶内的两栋不同建筑)
    holders = [{
        "kind": "private", "zh": "私人", "levels": 5, "pct": 100.0,
        "owners": [
            {"building_zh": "庄园宅邸", "state_id": 10, "state_zh": "圣萨尔瓦多", "levels": 3, "pct": 60.0},
            {"building_zh": "金融区", "state_id": 20, "state_zh": "危地马拉", "levels": 2, "pct": 40.0},
        ],
    }]
    sent = journal_save._ownership_sentence(
        holders, local_state_id=10, local_state_zh="圣萨尔瓦多", local_label="本州")
    check(sent == "该建筑物由本州庄园宅邸、危地马拉的金融区共同持有", f"多私有建筑展开失败: {sent}")


def test_dynamic_section_system_prompt():
    import style
    d = {
        "player": "中美洲", "player_tag": "UCA", "capital": "圣萨尔瓦多",
        "year": 1875, "date": "1875.1.2", "govt": "总统共和制",
        "govt_law": "law_presidential_republic", "dop_law": "law_wealth_voting",
        "tech_keys": ["rationalism", "democracy"], "religion": "catholic",
        "primary_cultures": ["中美洲"], "currency": "比索",
        "treaties": [], "rivals": [], "techs": ["铁路"],
    }
    st = style.resolve_newspaper_style(d)
    diplo_sys = journal.build_section_messages("diplo", d, {}, [], "# 《报》", style=st)[0]["content"]
    check("神情、言谈" not in diplo_sys, f"diplo 仍含神情言谈: {diplo_sys}")
    check("人物称谓" not in diplo_sys, f"diplo 仍含人物称谓: {diplo_sys}")
    check("货币口径" not in diplo_sys, f"无金额 diplo 仍含货币口径: {diplo_sys}")

    fam_sys = journal.build_section_messages("family", d, {}, [], "# 《报》", style=st)[0]["content"]
    check("神情、言谈" in fam_sys, f"family 缺神情言谈准则: {fam_sys}")
    check("人物称谓" in fam_sys, f"family 缺人物称谓: {fam_sys}")

    ads_sys = journal.build_section_messages("ads", d, {}, [], "# 《报》", style=st)[0]["content"]
    check("数字格式" not in ads_sys, f"ads 仍含数字格式: {ads_sys}")
    check("货币口径" not in ads_sys, f"ads 仍含货币口径: {ads_sys}")
    check("板块首段点明一次" not in ads_sys, f"ads 仍含官源归属句: {ads_sys}")


def test_labour_suffrage_civil_war_and_regen():
    import json
    import journal_save
    import tempfile
    import shutil
    # 1. law_labour_suffrage 纳入 DOP_LAWS 且作为 dop_law 生效
    check("law_labour_suffrage" in journal_save.DOP_LAWS,
          "journal_save.DOP_LAWS 缺少 law_labour_suffrage")
    us17 = {
        "player": "美利坚联合工团", "player_tag": "USA", "player_country_id": 33554653,
        "govt": "委员会共和国", "govt_law": "law_council_republic", "govt_key": "gov_council_republic",
        "dop_law": "law_labour_suffrage", "active_laws": ["law_council_republic", "law_labour_suffrage"],
        "pop": 95000000,
        "interest_groups": [{"name": "工会", "clout_pct": 70.0, "in_government": True}],
        "election": {"last_election": "1916.3.8", "parties": [
            {"name": "共产党", "votes": 8000000, "in_government": True},
            {"name": "进步党", "votes": 2000000, "in_government": False},
        ]},
    }
    check(journal.has_elections(us17), "委员会+劳工普选（dop_law=law_labour_suffrage）未判定为有选举")
    pol_txt = journal.render_politics(us17)
    check("中央委员会" in pol_txt and "人民代表大会" in pol_txt,
          f"委员会+劳工普选两院缺失: {pol_txt}")

    # 2. 同 TAG 内战 render_overview 不吞对手且标明内战
    us14 = dict(us17)
    us14["year"] = 1914
    us14["date"] = "1914.1.14"
    us14["prev_year_wars"] = [{
        "id": 108, "start_date": "1913.10.28", "ended": False, "player_involved": True,
        "participants": [
            {"id": 33554630, "definition": "USA", "name": "美利坚白军", "side": "initiator", "primary": True},
            {"id": 33554653, "definition": "USA", "name": "美利坚联合工团", "side": "target", "primary": True},
        ],
    }]
    ov = journal.render_overview(us14, {})
    check("与美利坚白军爆发内战" in ov, f"同 TAG 内战未识别对手: {ov}")

    # 3. cmd_regen 多会话隔离、按目录/动态国名匹配、不覆盖有效动态国名
    tmp = tempfile.mkdtemp(prefix="v3j_regen_")
    calls = []
    orig_obc = journal.on_block_complete
    orig_folder = journal.SESSION.get("folder")
    try:
        for folder, pname in (("教宗国2", "意大利"), ("美利坚合众国", "美利坚联合工团")):
            ddir = os.path.join(tmp, folder, "data")
            os.makedirs(ddir, exist_ok=True)
            with open(os.path.join(ddir, "raw_1917.json"), "w", encoding="utf-8") as f:
                json.dump({"year": 1917, "player": pname}, f, ensure_ascii=False)
        journal.on_block_complete = lambda d, c, force=False: calls.append(
            (d.get("output_dir"), d.get("player"), journal.SESSION.get("folder"))
        )
        cfg = {"journal_dir": tmp}
        # 多会话未指定目标 → 退出 1 且不调用
        rc = journal.cmd_regen(cfg, 1917)
        check(rc == 1 and not calls, f"多会话无参数应返回 1: rc={rc} calls={calls}")
        # --player 美利坚合众国 → 命中目录且保留动态国名 美利坚联合工团
        rc = journal.cmd_regen(cfg, 1917, player="美利坚合众国")
        check(rc == 0 and calls == [("美利坚合众国", "美利坚联合工团", "美利坚合众国")],
              f"--player 按目录命中失败: rc={rc} calls={calls}")
        calls.clear()
        # --folder 美利坚合众国
        rc = journal.cmd_regen(cfg, 1917, folder="美利坚合众国")
        check(rc == 0 and calls == [("美利坚合众国", "美利坚联合工团", "美利坚合众国")],
              f"--folder 命中失败: rc={rc} calls={calls}")
        calls.clear()
        # --all → 两次调用各自绑定独立目录
        rc = journal.cmd_regen(cfg, 1917, regen_all=True)
        check(rc == 0 and calls == [
            ("教宗国2", "意大利", "教宗国2"),
            ("美利坚合众国", "美利坚联合工团", "美利坚合众国"),
        ], f"--all 多会话隔离失败: rc={rc} calls={calls}")
        calls.clear()
        # 不存在的目标 → 返回 1
        rc = journal.cmd_regen(cfg, 1917, folder="不存在的国家")
        check(rc == 1 and not calls, f"零匹配应返回 1: rc={rc} calls={calls}")
    finally:
        journal.on_block_complete = orig_obc
        journal.SESSION["folder"] = orig_folder
        shutil.rmtree(tmp, ignore_errors=True)


def test_mapi_state_local_prices():
    import journal_save as js
    gm = {
        "order": ["grain", "clothes", "coal", "services"],
        "cost": {"grain": 20, "clothes": 30, "coal": 30, "services": 30},
        "tq": {"grain": 1, "clothes": 1, "coal": 1, "services": 1},
    }

    class _FakeCtx:
        def state_object(self, sid):
            return {
                1: {"region": "STATE_NORMANDY", "incorporation": 1,
                    "infrastructure": 200, "infrastructure_usage": 100,
                    "pop_needs": {"1": {"pop_need_entry_data": [{"weights": {"1": 1.0}}]}}},
                2: {"region": "STATE_RHINELAND", "incorporation": 1,
                    "infrastructure": 200, "infrastructure_usage": 100,
                    "pop_needs": {"1": {"pop_need_entry_data": [{"weights": {"1": 1.0}}]}}},
                3: {"region": "STATE_SINAI", "incorporation": None,
                    "infrastructure": 50, "infrastructure_usage": 100,
                    "pop_needs": {"1": {"pop_need_entry_data": [{"weights": {"1": 1.0}}]}}},
            }[sid]

    b_idx = {1: [101], 2: [], 3: []}
    b_objs = {101: {"building": "building_textile_mill",
                    "output_goods": {"goods": {"1": {"value": 900.0}}},
                    "input_goods": {"goods": {}}, "goods_sales": 21690.0}}
    pops = {
        sid: [{"culture": 1, "previous_quality_of_life": 12,
               "weekly_budget": [0, 0, 0, 0, 0, 0, 0, -5000]}]
        for sid in (1, 2, 3)
    }
    mp = {0: 22.0, 1: 24.53, 2: 29.56, 3: 15.0}
    sp = js._build_state_local_prices(
        _FakeCtx(), [1, 2, 3], mp, buildings_index=b_idx, building_objs=b_objs,
        pops_index=pops, laws=["law_laissez_faire"], techs=["stock_exchange"], gm=gm)
    p1, p2, p3 = sp["1"]["1"], sp["2"]["1"], sp["3"]["1"]
    check(abs(p1 - 24.10) < 0.01, f"单产出建筑真值反推误差: {p1}")
    check(p1 < p2 < p3, f"MAPI 分化应满足 产区 < 本土非产区 < 低接入殖民地: {p1}, {p2}, {p3}")

    snap = {"currency": "法郎", "exchange_rates": {"法郎": 1.0}}
    t1 = journal._goods_unit_price_text(snap, {"key": "clothes", "name": "衣物", "price": p1}, "法郎")
    t2 = journal._goods_unit_price_text(snap, {"key": "clothes", "name": "衣物", "price": p2}, "法郎")
    t3 = journal._goods_unit_price_text(snap, {"key": "clothes", "name": "衣物", "price": p3}, "法郎")
    check(len({t1, t2, t3}) == 3, f"不同州衣物单价应分化: {t1} | {t2} | {t3}")
    # 无 price 字段不再回退 dev_pct
    t_old = journal._goods_unit_price_text(snap, {"key": "clothes", "name": "衣物", "dev_pct": -18}, "法郎")
    check(t_old is None, f"无 price 不应产出价格行: {t_old}")


def test_macro_wan_formatting():
    import prompt_engine as pe
    d = _base_data()
    d["currency"] = "法郎"
    d["exchange_rates"] = {"法郎": 1.0, "英镑": 1.0}
    d["gdp"] = 433_612_261
    d["pop"] = 1_999_541
    d["price_index"] = {"index": 102.0, "real_gdp": 425_110_000, "inflation": 2.0, "base_year": 1836}
    d["fiscal"] = {
        "annual": {"revenue": 158_766_073, "expense": 144_380_437, "balance": 14_385_636},
        "balance_pct_gdp": 3.3,
    }
    d["trade"] = {"status": "出超", "balance_value": 1_047_453}
    ov = journal.render_overview(d)
    check("4亿3,361万法郎" in ov, f"头版 GDP 应走万位: {ov}")
    check("200万人" in ov, f"头版人口应走万位: {ov}")
    check("216法郎86生丁" in ov, f"头版人均 GDP 应保留主辅币: {ov}")
    ec = journal.render_econ(d)
    check("4亿3,361万法郎" in ec and "200万人" in ec, f"经济栏 GDP/人口应走万位: {ec}")
    check("4亿2,511万法郎" in ec, f"经济栏实际 GDP 应走万位: {ec}")
    check("岁入1亿5,877万法郎" in ec and "岁出1亿4,438万法郎" in ec and "盈余1,439万法郎" in ec,
          f"经济栏国家财政应走万位: {ec}")
    check("顺差额105万法郎" in ec, f"经济栏外贸差额应走万位: {ec}")
    # 战事死伤与耗资万位
    d["last_year_wars"] = [{
        "id": 1, "start_date": "1837.2.12", "ended": False, "player_involved": True,
        "participants": [
            {"id": 1, "name": "大不列颠", "definition": "GBR", "side": "initiator", "primary": True, "rank": "great_power"},
            {"id": 2, "name": "大清", "definition": "CHI", "side": "target", "primary": True, "rank": "unrecognized_major_power"},
        ],
        "casualties_by_side": {"initiator": 0.32374, "target": 1.81609},
        "costs_by_side": {"initiator": 2_442_756, "target": 37_257_578},
    }]
    wa = journal.render_war(d)
    check("3.2万人" in wa and "18万人" in wa, f"战事死伤应走万位: {wa}")
    check("244万" in wa and "3,726万" in wa, f"战事耗资应走万位: {wa}")
    # 无金额板块示例剥离应适配新万位模板
    stripped = pe._MONEY_NUM_EXAMPLE_RE.sub("", "（如2亿9,804万{CURRENCY}、196万人、8.65%）")
    check("{CURRENCY}" not in stripped and "196万人" in stripped, f"无金额示例剥离失败: {stripped}")
    check(journal._insert_thousand_separators("1027亿4292万法郎") == "1,027亿4,292万法郎",
          "千分位兜底应同时支持万与亿")


def test_marginal_ig_and_pop_fuzzy_quantifiers():
    d = _base_data()
    d["pop"] = 2_000_000
    d["interest_groups"] = [
        {"id": 1, "name": "ig_landowners", "definition": "ig_landowners",
         "clout_pct": 68.5, "in_government": True, "influence_type": "influential",
         "is_marginal": False, "leader_name": "地主首领", "leader_ideology": "传统主义者"},
        {"id": 2, "name": "ig_armed_forces", "definition": "ig_armed_forces",
         "clout_pct": 16.3, "in_government": False, "influence_type": "neutral",
         "is_marginal": False, "leader_name": "军队首领", "leader_ideology": "威权主义者"},
        {"id": 3, "name": "ig_rural_folk", "definition": "ig_rural_folk",
         "clout_pct": 2.2, "in_government": False, "influence_type": "marginal",
         "is_marginal": True, "leader_name": "乡村首领", "leader_ideology": "温和主义者"},
        {"id": 4, "name": "ig_trade_unions", "definition": "ig_trade_unions",
         "clout_pct": 0.4, "in_government": False,
         "influence_type": "marginal", "is_marginal": True,
         "leader_name": "工会首领", "leader_ideology": "温和主义者"},
    ]
    pol = journal.render_politics(d)
    check("地主" in pol and "军队" in pol, f"政界应保留非边缘 IG: {pol}")
    check("乡村民众" not in pol and "工会" not in pol, f"政界不应纳入边缘 IG: {pol}")
    # 采样人群政治阵营保留边缘 IG，去除逐项「（一些）」并仅保留大多/主要主导表述
    pop_obj = {
        "sol": 8.1,
        "interest_groups": [
            {"name": "ig_trade_unions", "pct_of_workforce": 55.0},
            {"name": "ig_armed_forces", "pct_of_workforce": 15.0},
            {"name": "ig_rural_folk", "pct_of_workforce": 6.0},
        ],
        "unaffiliated_pct": 24.0,
    }
    pop_lines = "\n".join(journal._render_pop_igs(pop_obj, d))
    check("乡村民众" in pop_lines and "工会" in pop_lines, f"采样人群应保留边缘 IG: {pop_lines}")
    check("%" not in pop_lines and "（一些）" not in pop_lines and "（少数）" not in pop_lines,
          f"采样人群政治阵营不应出现百分比或逐项括号量词: {pop_lines}")
    check("大多支持工会" in pop_lines and "其余为军队和乡村民众" in pop_lines,
          f"单一多数 IG 应突出大多支持: {pop_lines}")
    # 极高无政治阵营分档
    pop_obj2 = {
        "sol": 8.0,
        "interest_groups": [{"name": "ig_rural_folk", "pct_of_workforce": 2.0}],
        "unaffiliated_pct": 90.0,
    }
    pop_lines2 = "\n".join(journal._render_pop_igs(pop_obj2, d))
    check("大多为无政治阵营" in pop_lines2 and "生计奔忙" in pop_lines2 and "乡村民众" in pop_lines2,
          f"高无阵营表述异常: {pop_lines2}")
    # 分散均衡分布 + 党派前置定语，不出现「（一些）」与「其余一些为无政治阵营」
    d_party = {
        "interest_groups": [
            {"name": "ig_trade_unions", "party_zh": "自由党"},
            {"name": "ig_petty_bourgeoisie", "party_zh": "保守党"},
        ]
    }
    pop_obj3 = {
        "sol": 10.0,
        "interest_groups": [
            {"name": "ig_intelligentsia", "pct_of_workforce": 21.8},
            {"name": "ig_trade_unions", "pct_of_workforce": 20.2},
            {"name": "ig_petty_bourgeoisie", "pct_of_workforce": 19.7},
        ],
        "unaffiliated_pct": 21.2,
    }
    pop_lines3 = "\n".join(journal._render_pop_igs(pop_obj3, d_party))
    check(pop_lines3 == "- 政治阵营：该人群支持知识分子、自由党的工会和保守党的小市民",
          f"分散均衡政治阵营表述异常: {pop_lines3}")
    # _family_scale_lines 不再输出「群体家口负担」
    scale_txt = "\n".join(journal._family_scale_lines({
        "workforce": 193, "dependents": 367, "workplace": "贸易中心",
        "region_name": "祖鲁兰", "pop_type": "clerks", "children_count": 3, "wife_works": False,
    }))
    check("群体家口负担" not in scale_txt and "受访家庭：户主夫妇＋子女3人" in scale_txt,
          f"_family_scale_lines 不应含群体家口负担: {scale_txt}")
    # 存档角色 flags 女性识别验证 (含无模板随机女性与大写模板历史女性)
    import json
    import journal_save as js
    blob = json.dumps({
        "character_manager": {
            "database": {
                "101": {"first_name": "Ranavalona", "last_name": "Hova", "country": 472,
                        "flags": ["female", "historical"], "template": "MAD_ranavalona_hova"},
                "102": {"first_name": "Galina", "last_name": "Khan", "country": 472,
                        "flags": ["female", "noble"]},
                "103": {"first_name": "Andriamanely", "last_name": "Hova", "country": 472,
                        "flags": ["noble"]},
            }
        }
    }, separators=(",", ":")).encode("utf-8")
    chars = js._player_characters(blob, 472)
    check(chars[101]["is_female"] is True, "带 flags=['female'] 的历史女王应判为女性")
    check(chars[102]["is_female"] is True, "无模板但带 flags=['female'] 的随机角色应判为女性")
    check(chars[103]["is_female"] is False, "无 female 标记的男性角色应判为男性")
    ri = js._ruler_info(blob, 472, 101, "gov_absolute_kingdom", chars=chars)
    check(ri["is_female"] is True and ri["title"] == "女王", f"梅里纳女王头衔应为女王: {ri}")


def test_civil_war_wartime_name_cache():
    import json
    import shutil
    import tempfile
    import epilogue as E
    import journal_save as js
    import magazine as M

    # 1. _merge_prev_year_wars 冻结战时名，不被战后改回母国名的 cur_cn 覆写
    tmp = tempfile.mkdtemp(prefix="v3j_cwcache_")
    try:
        ddir = os.path.join(tmp, "德川幕府", "data")
        os.makedirs(ddir, exist_ok=True)
        w_cw = {
            "id": "33554445", "start_date": "1858.6.14", "peace_date": "1.1.1",
            "ended": False, "player_involved": True,
            "casualties_total": 1.211,
            "casualties_by_side": {"initiator": 0.451, "target": 0.760},
            "costs_by_side": {"initiator": 191807.73, "target": 148240.9},
            "total_cost": 340048.63,
            "dp_initiator": 33554496, "dp_target": 18,
            "participants": [
                {"id": 33554496, "definition": "JAP", "name": "萨长同盟", "side": "initiator", "primary": True, "rank": "minor_power"},
                {"id": 18, "definition": "JAP", "name": "日本帝国", "side": "target", "primary": True, "rank": "great_power"},
                {"id": 160, "definition": "KOR", "name": "朝鲜", "side": "target", "primary": False, "rank": "minor_power"},
            ],
        }
        with open(os.path.join(ddir, "raw_1859.json"), "w", encoding="utf-8") as f:
            json.dump({
                "year": 1859, "player": "萨长同盟", "player_country_id": 33554496, "player_tag": "JAP",
                "wars": [w_cw], "country_names": {"33554496": "萨长同盟", "18": "日本帝国", "160": "朝鲜"},
                "tag_names": {"JAP": "日本帝国", "KOR": "朝鲜"},
            }, f, ensure_ascii=False)
        snap60 = {
            "year": 1860, "player": "日本帝国", "player_country_id": 33554496, "player_tag": "JAP",
            "wars": [], "last_year_wars": [], "prev_year_wars": [],
            "country_names": {"33554496": "日本帝国", "160": "朝鲜"},
            "tag_names": {"JAP": "日本帝国", "KOR": "朝鲜"},
        }
        js._merge_prev_year_wars(snap60, tmp, "德川幕府")
        pyw = snap60["prev_year_wars"]
        check(len(pyw) == 1, f"1860 应合并回内战: {pyw}")
        pnames = {p["id"]: p["name"] for p in pyw[0]["participants"]}
        check(pnames.get(33554496) == "萨长同盟" and pnames.get(18) == "日本帝国",
              f"战时名应保持萨长同盟 vs 日本帝国, 实得: {pnames}")
        cache = js.load_war_names_cache(ddir)
        check(cache["wars"]["33554445"]["participants"]["33554496"]["name"] == "萨长同盟",
              f"war_names_cache.json 未锁定战时名: {cache}")

        # 2. 报纸头版 & 战事专电不再出现「我打我自己」
        d60 = {
            "year": 1860, "date": "1860.6.1", "player": "日本帝国", "player_full": "日本帝国",
            "player_country_id": 33554496, "player_tag": "JAP", "govt": "帝国", "govt_key": "gov_empire",
            "capital": "东京", "gdp": 50000000, "pop": 41000000, "sol": 10.0, "literacy": "65%",
            "currency": "两", "wars": [], "prev_year_wars": pyw, "last_year_wars": snap60["last_year_wars"],
        }
        ov = journal.render_overview(d60, [])
        check("我国（战时称萨长同盟）于1858年6月14日与日本帝国爆发内战" in ov, f"报纸头版未注明战时国名: {ov}")
        wr = journal.render_war(d60, [])
        check("萨长同盟与日本帝国开战" in wr and "日本帝国与日本帝国" not in wr, f"报纸战事专电异常: {wr}")

        # 3. 杂志不再误删同名对手，且按阵营呈现双方
        md = {"player_wars": pyw, "battles": [], "soldiers": [], "civilians": [], "formations": [], "war_states": []}
        sol_txt = M._facts_soldier(md, d60, peacetime=False)
        check("我方（战时称萨长同盟）内战对象：日本帝国、朝鲜" in sol_txt, f"杂志士兵板块异常: {sol_txt}")
        aft_txt = M._facts_aftermath(md, d60)
        check("萨长同盟与日本帝国、朝鲜开战" in aft_txt, f"杂志战后板块异常: {aft_txt}")

        # 4. 封档总评内战事件与战事块写明双方战时国号
        wf = E._war_facts(pyw[0], "JAP", player_id=33554496)
        check(wf["civil_war"] is True and wf["self_name"] == "萨长同盟", f"epilogue _war_facts 缺 self_name: {wf}")

        # 5. 同名闪击内战兜底消歧 & 叛乱名判定
        dis = journal.disambiguate_war_participants([
            {"id": 2, "definition": "JAP", "name": "日本帝国", "side": "initiator"},
            {"id": 1, "definition": "JAP", "name": "日本帝国", "side": "target"},
        ])
        check(dis[0]["name"] == "日本帝国（革命派）" and dis[1]["name"] == "日本帝国（旧政府）",
              f"同名兜底消歧失败: {dis}")
        check(js._is_revolt_dyn_name("generic_revolt_peasants", "农民起义") is True,
              "叛乱动态名判定应为 True")
        check(js._is_revolt_dyn_name("dyn_c_great_qing", "大清") is False,
              "正常动态国名不应误判为叛乱")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_famine_duration_integration():
    """饥荒持续时长提取、格式化及多板块 (头版/社会/访谈/来信) 接入校验。"""
    import json
    import journal_save as js
    check(js._v3_days_between("1848.7.16", "1849.1.1") == 169, "V3 日差 1848.7.16->1849.1.1 应为 169")
    check(js._v3_days_between("1848.2.12", "1849.1.1") == 323, "V3 日差 1848.2.12->1849.1.1 应为 323")
    check(js._v3_days_between("1849.5.1", "1849.1.1") is None, "倒挂日期应返回 None")
    check(js._format_famine_duration_zh(0) == "不足1天", "0天饥荒格式化")
    check(js._format_famine_duration_zh(10) == "约10天", "短饥荒天数格式化")
    check(js._format_famine_duration_zh(28) == "约4周", "数周饥荒格式化")
    check(js._format_famine_duration_zh(169) == "约5个半月", "5个半月饥荒格式化")
    check(js._format_famine_duration_zh(323) == "约10个半月", "10个半月饥荒格式化")
    check(js._format_famine_duration_zh(430) == "约1年2个月", "跨年饥荒格式化")
    check(js._format_famine_duration_zh(True) == "", "bool 防御返回空串")

    fake_melt = json.dumps({
        "meta_data": {"game_date": "1849.1.1"},
        "famine_manager": {
            "database": {
                "1": {"start_date": "1848.7.16", "state": 776, "num_births": -0.04432, "num_deaths": 0.05371},
                "2": "none",
                "3": {"start_date": "1848.2.12", "state": 780, "num_births": -0.02055, "num_deaths": 0.02331},
                "4": {"start_date": "1840.1.1", "state": 999, "num_births": -0.1, "num_deaths": 0.1},
            }
        }
    }).encode("utf-8")
    pops_idx = {
        776: [
            {"workforce": 1000, "dependents": 3000, "food_security": {"value": 0.05}},
            {"workforce": 500, "dependents": 500, "food_security": {"value": 0.30}},
        ],
        780: [
            {"workforce": 500, "dependents": 500, "food_security": {"value": 0.10}},
            {"workforce": 500, "dependents": 500, "food_security": {"value": 0.80}},
        ],
    }
    class _FakeCtx:
        def state_object(self, sid): return {"incorporation": 1.0}
        def state_zh(self, sid): return {776: "祖鲁兰", 780: "外奥兰治"}.get(sid)
        def state_region_key(self, sid): return {776: "STATE_ZULULAND", 780: "STATE_VRYSTAAT"}.get(sid)

    fams, fmap = js._extract_famines(fake_melt, [776, 780], ctx=_FakeCtx(),
                                      pops_index=pops_idx, save_date="1849.1.1", govt_key="gov_monarchy")
    check(len(fams) == 2 and fams[0]["state_id"] == 776 and fams[0]["deaths"] == 5371, f"饥荒按死亡排序错误: {fams}")
    check(fmap["776"]["missed_births"] == 4432 and fmap["776"]["severe_pct"] == 80.0 and fmap["776"]["starving_pct"] == 100.0,
          f"祖鲁兰饥荒占比/少生异常: {fmap.get('776')}")
    check(fmap["780"]["duration_days"] == 323 and fmap["780"]["duration_zh"] == "约10个半月",
          f"外奥兰治时长异常: {fmap.get('780')}")

    fake_data = {
        "player": "祖鲁", "capital": "乌伦迪", "govt": "君主国", "date": "1849.5.1", "year": 1849,
        "gdp": 5000000, "pop": 1000000, "sol": 5.0, "literacy": "20%",
        "famines": fams,
        "states": [{"id": 776, "name": "祖鲁兰", "region": "STATE_ZULULAND"},
                   {"id": 780, "name": "外奥兰治", "region": "STATE_VRYSTAAT"}],
        "migration_summary": {
            "total_annual_in": 0, "total_annual_out": 8000,
            "top_inbound_states": [],
            "top_outbound_states": [{"state": "祖鲁兰", "annual_out": 8000}],
        },
        "family_interview": {
            "location": 776, "region_name": "祖鲁兰", "region_key": "STATE_ZULULAND",
            "division": "省", "pop_type": "peasants", "sol": 2, "food_security": "severe_starvation",
            "state_flavor": {"lines": [
                "- 省情·路网：土路泥泞。",
                "- 省情·饥荒：祖鲁兰自1848年7月起陷入饥荒，已持续约5个半月，当地约100%民众挨饿。",
            ]},
        },
        "top_sol_peer": {
            "location": 776, "region_name": "祖鲁兰", "region_key": "STATE_ZULULAND",
            "division": "省", "pop_type": "aristocrats", "sol": 20, "food_security": "secured",
            "state_flavor": {"lines": [
                "- 省情·路网：土路泥泞。",
                "- 省情·饥荒：祖鲁兰自1848年7月起陷入饥荒，已持续约5个半月，当地约100%民众挨饿。",
            ]},
        },
    }
    ov = journal.render_overview(fake_data)
    check("国家饥荒警讯" not in ov, f"头版不应无条件播报全国饥荒警讯: {ov}")
    soc = journal.render_society(fake_data)
    check("【各州饥荒与灾情】" not in soc, f"社会板块不应无条件铺陈全量各州饥荒清单: {soc}")
    check("主要迁出州：祖鲁兰" in soc and "正值饥荒，已持续约5个半月" in soc, f"社会迁出州应附注当地饥荒: {soc}")
    fam_txt = journal.render_family(fake_data)
    check(fam_txt.count("饥荒") == 1 and "所在省自1848年7月起陷入饥荒，已持续约5个半月" in fam_txt,
          f"访谈应仅输出一处当地饥荒且不从州情复读: {fam_txt}")
    peer_txt = journal.render_peer(fake_data)
    check(peer_txt.count("饥荒") == 1 and "当地灾情：所在省自1848年7月起正值饥荒，已持续约5个半月" in peer_txt,
          f"富室访谈应仅轻提一处当地灾情: {peer_txt}")
    # 非饥荒州访谈与非饥荒州来信不应提饥荒
    non_fam_data = dict(fake_data, states=[{"id": 428, "name": "北开普", "region": "STATE_NORTHERN_CAPE"},
                                           {"id": 422, "name": "东开普", "region": "STATE_EASTERN_CAPE"}])
    let_non = journal.render_letters(non_fam_data)
    check("饥荒" not in let_non, f"写信州均非饥荒州时来信不应强塞饥荒: {let_non}")
    # 杂志州情速写默认过滤饥荒，仅主场景 include_famine=True 时才出现
    import magazine as _mag
    _mag_m = {"state_flavors": {"776": {"state": "祖鲁兰", "lines": [
        "- 省情·路网：土路泥泞。",
        "- 省情·饥荒：祖鲁兰自1848年7月起陷入饥荒，已持续约5个半月。",
    ]}}}
    fl_default = "\n".join(_mag._mag_flavor_block(_mag_m, [776], fake_data))
    fl_lead = "\n".join(_mag._mag_flavor_block(_mag_m, [776], fake_data, include_famine=True))
    check("饥荒" not in fl_default and "土路泥泞" in fl_default, f"杂志通用小节不应默认带饥荒: {fl_default}")
    check("已持续约5个半月" in fl_lead, f"杂志主场景 include_famine=True 应带当地饥荒: {fl_lead}")


def test_movement_geography_and_obstinance():
    """政治运动分州参与最多与官方抗拒 (concept_obstinance) 提取及简洁呈现校验。"""
    import json
    import journal_save as js
    import movement_slogans as ms
    import magazine as mag

    fake_melt = json.dumps({
        "political_movement_manager": {
            "database": {
                "101": {
                    "country": 1, "radicalism": 0.95,
                    "identity": {"type": "movement_cultural_minority", "culture": "english"},
                    "ideology": "ideology_ethno_nationalist_movement",
                },
                "102": {
                    "country": 1, "radicalism": 0.90,
                    "identity": {"type": "movement_liberal"},
                    "ideology": "ideology_liberal_movement",
                },
                "103": {
                    "country": 1, "radicalism": 0.30,
                    "identity": {"type": "movement_religious_minority", "religion": "protestant"},
                    "ideology": "ideology_traditionalist_movement",
                },
            }
        }
    }, separators=(",", ":")).encode("utf-8")
    pops = {
        1: {"location": 428, "workforce": 100000, "wealth": 10, "type": "laborers",
            "political_movement_support": {"101": 0.25, "102": 0.18, "103": 0.15}},
        2: {"location": 424, "workforce": 80000, "wealth": 10, "type": "laborers",
            "political_movement_support": {"101": 0.05, "102": 0.18, "103": 0.05}},
        3: {"location": 422, "workforce": 50000, "wealth": 10, "type": "laborers",
            "political_movement_support": {"101": 0.07, "102": 0.03}},
    }
    pop_stats = {
        "population_political_participants": 200000,
        "total_wealth": 20.0,
        "military_political_strength": 10.0,
    }
    snames = {428: "北开普", 424: "开普殖民地", 422: "东开普"}
    mvs = js._extract_political_movements(
        fake_melt, 1, [428, 424, 422], pop_stats,
        pops=pops, state_names=snames)
    by_id = {m["id"]: m for m in mvs}
    # 101: 文化少数派 + 武斗(0.95) -> 北开普参与最多 (25000/37000=67.6%) 且引发官方抗拒 (25.0%)
    m101 = by_id[101]
    check(m101["top_states"][0]["name"] == "北开普" and m101["top_states"][0]["supporters"] == 25000,
          f"101 主参与州错误: {m101.get('top_states')}")
    check(m101["obstinance"] and m101["obstinance"]["active"] and m101["obstinance"]["highest_pct"] == 25.0,
          f"101 官方抗拒计算错误: {m101.get('obstinance')}")
    g101 = ms.describe_movement_geography(m101, state_count=3)
    check("参与人数以北开普最多" in g101 and "消极抗拒" in g101 and "（" not in g101 and "(" not in g101,
          f"101 地理/抗拒文案应简洁无括号: {g101}")
    # 102: 自由主义(意识形态类) -> 无官方抗拒，开普殖民地与北开普并重
    m102 = by_id[102]
    check(m102["obstinance"] is None, f"意识形态运动不应触发抗拒: {m102.get('obstinance')}")
    g102 = ms.describe_movement_geography(m102, state_count=3)
    check("主要集中于" in g102 and "北开普" in g102 and "开普殖民地" in g102 and "（" not in g102,
          f"102 双州并重文案异常: {g102}")
    # 103: 宗教少数派但活跃度 0.30 < 0.50 -> 不触发抗拒，但仍写出北开普参与最多
    m103 = by_id[103]
    check(m103["obstinance"] is None, f"低于50%抗议阈值的宗教运动不应触发抗拒: {m103.get('obstinance')}")
    g103 = ms.describe_movement_geography(m103, state_count=3)
    check(g103 == "参与人数以北开普最多", f"103 文案异常: {g103}")
    # 单州国家无抗拒时返回空串
    check(ms.describe_movement_geography(m103, state_count=1) == "", "单州国家非抗拒运动不应废话")
    # 州级抗拒汇总
    st_obs = js._compute_state_obstinance(mvs)
    check(st_obs["428"]["pct"] == 25.0 and st_obs["422"]["pct"] == 14.0, f"州抗拒汇总异常: {st_obs}")
    # 报纸政局与杂志体制板块均能正常输出地理句
    fake_pol_data = {
        "player": "祖鲁", "capital": "乌伦迪", "govt": "君主国", "year": 1854,
        "states": [{"id": 428, "name": "北开普"}, {"id": 424, "name": "开普殖民地"}, {"id": 422, "name": "东开普"}],
        "active_laws": ["law_monarchy", "law_autocracy", "law_state_religion"],
        "political_movements": mvs,
    }
    pol_txt = journal.render_politics(fake_pol_data)
    check("参与人数以北开普最多" in pol_txt and "消极抗拒" in pol_txt, f"报纸政局缺运动地理/抗拒: {pol_txt}")
    reg_txt = mag._facts_regime({}, fake_pol_data)
    check("参与人数以北开普最多" in reg_txt and "消极抗拒" in reg_txt, f"杂志体制缺运动地理/抗拒: {reg_txt}")


def main():
    for fn in (test_empty_diplo, test_section_header_once, test_full_name_dedup,
               test_history_table, test_ownership_skip, test_migration_lines,
               test_treaty_period_text, test_dependent_income_label,
               test_ad_report_date, test_war_goal_merge,
               test_defensive_pact_parties, test_pact_subject_direction,
               test_tariff_goods,
               test_tag_name_safe, test_state_flavor_paragraph,
               test_movement_custom_loc,
               test_legislature_seats,
               test_chamber_names, test_party_seat_map,
               test_no_election_no_lower, test_party_name_fallback,
               test_amendment_no_effect,
               test_treaty_monopoly_and_extras,
               test_ruler_inspection_and_ownership,
               test_dynamic_section_system_prompt,
               test_labour_suffrage_civil_war_and_regen,
               test_mapi_state_local_prices,
               test_macro_wan_formatting,
               test_marginal_ig_and_pop_fuzzy_quantifiers,
               test_civil_war_wartime_name_cache,
               test_famine_duration_integration,
               test_movement_geography_and_obstinance):
        print(f"[{fn.__name__}]")
        fn()
    if FAIL:
        print(f"共 {len(FAIL)} 项失败")
        return 1
    print("全部通过 (去空/抬头/国名/历史表/所有权/迁移/条约/眷属收入/两院席位/修正案)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
