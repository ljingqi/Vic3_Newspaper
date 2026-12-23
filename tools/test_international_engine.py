#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""回归测试: 第二国际 (je_reform_or_revolution) + 反动主义国际 (corporatism) + 三池轮抽。

用法:
  python tools/test_international_engine.py
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

import international_engine as ie
import journal
import journal_save as js
import scandal_engine as se

PASS = 0
FAIL = 0


def check(label, got, expect):
    global PASS, FAIL
    if got == expect:
        PASS += 1
        print(f"[PASS] {label}")
    else:
        FAIL += 1
        print(f"[FAIL] {label}: got={got!r}, expect={expect!r}")


def _sample_ror(active=True, just_ended=False, outcome=None, progress=236.24,
                war_between=False, soc_gov=-2.4):
    return {
        "active": active,
        "just_ended": just_ended,
        "outcome": outcome,
        "date_added": "1883.7.2",
        "progress": progress,
        "reform_pct": round((500.0 - progress) / 5.0, 1),
        "revolution_pct": round(progress / 5.0, 1),
        "progress_delta": -12.0,
        "drivers": {
            "socialist_parties_in_government": soc_gov,
            "insurrectionary_movements": 0.14,
            "activism_movements": -0.18,
            "workplace_safety": 0.21,
            "social_security": 0.04,
            "health": 0.01,
            "trade_unions_pro": 0.58,
            "trade_unions_anti": 0.36,
            "council_republic_confrontation": 0.0,
        },
        "involved_count": 21,
        "player_involved": True,
        "involved_countries": [
            {"id": 479, "name": "索科托", "tag": "SOK", "capital": "索科托", "rank": "great_power", "is_player": True, "in_war_with_involved": False},
            {"id": 1, "name": "大不列颠", "tag": "GBR", "capital": "伦敦", "rank": "great_power", "is_player": False, "in_war_with_involved": war_between},
            {"id": 10, "name": "美利坚合众国", "tag": "USA", "capital": "华盛顿", "rank": "great_power", "is_player": False, "in_war_with_involved": False},
            {"id": 24, "name": "斯堪的纳维亚", "tag": "SCA", "capital": "斯德哥尔摩", "rank": "great_power", "is_player": False, "in_war_with_involved": False},
            {"id": 16777776, "name": "尼德兰联省", "tag": "UNL", "capital": "阿姆斯特丹", "rank": "great_power", "is_player": False, "in_war_with_involved": False},
            {"id": 38, "name": "西班牙", "tag": "SPA", "capital": "马德里", "rank": "great_power", "is_player": False, "in_war_with_involved": False},
        ],
        "war_between_involved": war_between,
    }


def _sample_reac():
    return {
        "active": True,
        "player_has_corporatism": False,
        "countries_count": 4,
        "countries": [
            {"id": 9, "name": "奥地利", "tag": "AUS", "capital": "维也纳", "rank": "great_power", "govt": "gov_monarchy", "is_player": False},
            {"id": 5, "name": "法兰西共和国", "tag": "FRA", "capital": "巴黎", "rank": "great_power", "govt": "gov_presidential_republic", "is_player": False},
            {"id": 2, "name": "普鲁士", "tag": "PRU", "capital": "柏林", "rank": "great_power", "govt": "gov_monarchy", "is_player": False},
            {"id": 38, "name": "西班牙", "tag": "SPA", "capital": "马德里", "rank": "major_power", "govt": "gov_monarchy", "is_player": False},
        ],
    }


def _base_data(year=1884, ror=None, reac=None, tech_keys=None):
    return {
        "year": year,
        "player": "索科托",
        "player_tag": "SOK",
        "player_country_id": 479,
        "playthrough_id": "test_sokoto_intl",
        "capital": "索科托",
        "govt": "gov_presidential_republic",
        "govt_key": "gov_presidential_republic",
        "free_speech_law": "law_censorship",
        "religion": "atheist",
        "tech_keys": list(tech_keys or ["socialism", "labor_movement"]),
        "interest_groups": [
            {
                "name": "工会", "definition": "ig_trade_unions", "in_government": True,
                "party_zh": "社会民主党", "leader_id": 101, "leader_name": "扎菲尔",
                "leader_trait_keys": [], "leader_timed_modifiers": [], "ig_timed_modifiers": [],
            },
            {
                "name": "小市民", "definition": "ig_petty_bourgeoisie", "in_government": False,
                "leader_id": 102, "leader_name": "达乌德",
                "leader_trait_keys": ["sickly", "alcoholic"], "leader_timed_modifiers": [], "ig_timed_modifiers": [],
            },
            {
                "name": "乡村民众", "definition": "ig_rural_folk", "in_government": False,
                "leader_id": 103, "leader_name": "哈桑",
                "leader_trait_keys": ["sycophant", "reckless"], "leader_timed_modifiers": [], "ig_timed_modifiers": [],
            },
            {
                "name": "实业家", "definition": "ig_industrialists", "in_government": False,
                "leader_id": 104, "leader_name": "贝洛",
                "leader_trait_keys": ["greedy", "cruel"], "leader_timed_modifiers": [], "ig_timed_modifiers": [],
            },
        ],
        "political_movements": [
            {"id": 1, "name": "社会主义运动", "type": "movement_socialist", "support_pct": 11.0, "activism": "消极"},
        ],
        "states": [
            {"id": 1, "name": "豪萨兰", "pop": 500000},
            {"id": 2, "name": "尼日利亚", "pop": 600000},
            {"id": 3, "name": "达荷美", "pop": 400000},
            {"id": 4, "name": "瓦达伊", "pop": 300000},
        ],
        "powers": [
            {"id": 1, "name": "大不列颠", "definition": "GBR", "war": False},
            {"id": 479, "name": "索科托", "definition": "SOK", "war": False, "is_player": True},
        ],
        "reform_or_revolution": ror,
        "reactionary_international": reac,
    }


def main():
    print("== 1. 定点数补码解码与存档解析 ==")
    check("正数定点数", round(js._decode_v3_fixed_point(23623915), 2), 236.24)
    check("64位无符号负数补码", js._decode_v3_fixed_point("18446744073709311386"), -2.4023)
    check("空值回退 0.0", js._decode_v3_fixed_point(None), 0.0)

    # 模拟熔件字节串解析 je_reform_or_revolution 与 corporatism
    mock_melt = json.dumps({
        "journal_entry_manager": {
            "database": {
                "79": {
                    "type": "je_reform_or_revolution",
                    "active": True,
                    "date_added": "1883.7.2",
                    "variables": {"data": [
                        {"flag": "reform_or_revolution_socialist_parties_in_government_var",
                         "data": {"type": "value", "identity": "18446744073709311386"}},
                        {"flag": "reform_or_revolution_insurrectionary_movements_var",
                         "data": {"type": "value", "identity": 14210}},
                    ]},
                    "involved_countries": [1, 479],
                    "progress_bars": [{"type": "reform_or_revolution_progress_bar", "value": 236.24}],
                }
            }
        },
        "technology": {
            "database": {
                "10": {"country": 9, "acquired_technologies": ["railways", "corporatism"]},
                "11": {"country": 479, "acquired_technologies": ["railways", "socialism"]},
            }
        }
    }).encode("utf-8")
    idx = {
        1: {"definition": "GBR", "rank": "great_power", "prestige": 900},
        9: {"definition": "AUS", "rank": "great_power", "prestige": 600, "government": "gov_monarchy"},
        479: {"definition": "SOK", "rank": "great_power", "prestige": 960},
    }
    id_names = {1: "大不列颠", 9: "奥地利", 479: "索科托"}
    ror_parsed = js.parse_reform_or_revolution(mock_melt, index=idx, id_names=id_names, player_cid=479)
    check("parse_reform_or_revolution 识别 active", ror_parsed["active"], True)
    check("parse_reform_or_revolution 进度与改革占比", (ror_parsed["progress"], ror_parsed["reform_pct"]), (236.24, 52.8))
    check("parse_reform_or_revolution 解码负变量", ror_parsed["drivers"]["socialist_parties_in_government"], -2.4023)
    check("parse_reform_or_revolution 玩家参与", ror_parsed["player_involved"], True)

    reac_parsed = js.parse_corporatism_international(mock_melt, index=idx, id_names=id_names, player_cid=479, player_techs=["socialism"])
    check("parse_corporatism_international 识别法团国家", reac_parsed["active"], True)
    check("parse_corporatism_international 统计数量", reac_parsed["countries_count"], 1)
    check("parse_corporatism_international 玩家未研发标志", reac_parsed["player_has_corporatism"], False)

    print("\n== 2. 三池轮抽（每次三抽二）与阶段退化 ==")
    # 阶段 1: 仅花边池
    p1 = ie.select_late_game_pools(_base_data(1850))
    check("前中期仅 1 池可用", p1["available"], ["scandal"])
    check("前中期 scandal_mode == full", p1["scandal_mode"], "full")

    # 阶段 2: 花边 + 第二国际 (2 池)
    p2 = ie.select_late_game_pools(_base_data(1884, ror=_sample_ror()))
    check("2 池可用时两池全选", p2["selected"], ["scandal", "second_intl"])
    check("2 池同台时 scandal_mode == yield_one", p2["scandal_mode"], "yield_one")

    # 阶段 2b: 花边 + 反动国际 (仅玩家研发法团主义兜底)
    p2b = ie.select_late_game_pools(_base_data(1888, tech_keys=["corporatism"]))
    check("法团主义科技自动解锁反动国际", p2b["selected"], ["scandal", "reactionary_intl"])
    check("反动国际同台时 scandal_mode == yield_one", p2b["scandal_mode"], "yield_one")

    # 阶段 3: 三池全开 (连续 3 年必然覆盖全部 3 种二元组合，无连年重样)
    seen_pairs = []
    for yr in (1890, 1891, 1892):
        pk = ie.select_late_game_pools(_base_data(yr, ror=_sample_ror(), reac=_sample_reac()))
        check(f"{yr}年三池抽俩数量=2", len(pk["selected"]), 2)
        seen_pairs.append(tuple(pk["selected"]))
    check("连续 3 年覆盖全部 3 组二元组合", len(set(seen_pairs)), 3)
    check("三池轮抽包含 (second_intl, reactionary_intl) 纯国际组合",
          ("second_intl", "reactionary_intl") in seen_pairs, True)

    # 验证 (second_intl, reactionary_intl) 年份 scandal_mode == suppressed_only 且常规花边归零
    dual_yr = [yr for yr, pr in zip((1890, 1891, 1892), seen_pairs) if pr == ("second_intl", "reactionary_intl")][0]
    dual_data = _base_data(dual_yr, ror=_sample_ror(), reac=_sample_reac())
    dual_pack = ie.build_international_news(dual_data)
    check("双国际年份 scandal_mode == suppressed_only", dual_pack["scandal_mode"], "suppressed_only")
    check("双国际年份产出 2 条国际思潮与对垒评述",
          (len(dual_pack["politics_items"]), bool(dual_pack["dual_clash_line"])), (2, True))
    sc_dual = se.build_politics_scandals(dual_data, cfg={"scandal_prob_scale": 10.0},
                                         scandal_mode=dual_pack["scandal_mode"])
    check("双国际年份非打压常规政客花边归零", len(sc_dual["politicians"]), 0)

    # 验证 yield_one 年份花边配额从 2 降至 1
    mix_yr = [yr for yr, pr in zip((1890, 1891, 1892), seen_pairs) if "scandal" in pr][0]
    mix_data = _base_data(mix_yr, ror=_sample_ror(), reac=_sample_reac())
    sc_mix = se.build_politics_scandals(mix_data, cfg={"scandal_max_politicians": 2, "scandal_prob_scale": 10.0},
                                        scandal_mode="yield_one")
    check("yield_one 年份政客花边上限压至 1", len(sc_mix["politicians"]) <= 1, True)

    print("\n== 3. 报道内容质量、终局特报、跨板块联动与确定性 ==")
    # 激活当年 (1883) → 成立大会
    d83 = _base_data(1883, ror=_sample_ror())
    pk83 = ie.build_international_news(d83)
    it83 = pk83["politics_items"][0]
    check("1883 首年报道第二国际成立大会", "成立大会" in it83["text"] and "第二国际" in it83["text"], True)
    check("东道城市来自参与国真实首都", it83["host_city"] in ("索科托", "伦敦", "华盛顿", "斯德哥尔摩", "阿姆斯特丹", "马德里"), True)

    # 结案当年 (just_ended=True) 必保 second_intl 且输出历史性分裂
    d_end = _base_data(1895, ror=_sample_ror(active=False, just_ended=True, outcome="reform"), reac=_sample_reac())
    pk_end = ie.build_international_news(d_end)
    check("结案年必保 second_intl", "second_intl" in pk_end["selected_pools"], True)
    check("结案年输出社会民主主义危机", any("社会民主主义危机" in x["text"] for x in pk_end["politics_items"]), True)

    # 渲染层联动: 政界 + 外交 + 读者来信
    pol_txt = journal.render_politics(dual_data)
    dip_txt = journal.render_diplo(dual_data)
    let_txt = journal.render_letters(dual_data)
    check("render_politics 挂载国际思潮与跨国大会动态", "国际思潮与跨国大会动态" in pol_txt, True)
    check("render_diplo 挂载国际思潮外电", "国际思潮与跨国大会外电" in dip_txt, True)
    check("render_letters L3 联动国际思潮热议", "国际思潮热议" in let_txt, True)

    # 确定性幂等
    pk_a = ie.build_international_news(dual_data)
    pk_b = ie.build_international_news(dual_data)
    check("同输入两次调用逐字一致", pk_a, pk_b)

    # 审计加固回归: 旧 raw 兜底不拼出「国名都城国名」; 非大会母题不出现「代表团与会」
    d_old = _base_data(1888, tech_keys=["corporatism"])
    d_old["powers"] = [{"id": 5, "name": "法兰西共和国", "definition": "FRA", "war": False}]
    pk_old = ie.build_international_news(d_old)
    check("旧 raw 兜底不产生国名冒充都城",
          all(x["host_city"] != "法兰西共和国" for x in pk_old["politics_items"]), True)

    d_non_cong = _base_data(1884, ror=_sample_ror())
    pk_nc = ie.build_international_news(d_non_cong)
    check("非大会母题不出现「代表团与会」违和措辞",
          all("代表团与会" not in x["text"] for x in pk_nc["politics_items"] if x["motif"] != "congress"), True)
    check("国名与都城同名去重",
          (ie._host_loc_paren("索科托", "索科托"), ie._host_loc_join("索科托", "索科托"), ie._host_capital_phrase("索科托", "索科托")),
          ("索科托", "索科托", "索科托都城"))

    # 各国党派名接入与智能去重验证
    sec_txt = [x["text"] for x in pk_a["politics_items"] if x["pool"] == "second_intl"][0]
    reac_txt = [x["text"] for x in pk_a["politics_items"] if x["pool"] == "reactionary_intl"][0]
    check("第二国际带出玩家实时政党名与列强党名",
          all(tok in sec_txt for tok in ("索科托社会民主党", "英国社会党", "美国社会党")), True)
    check("第二国际不出现西班牙西班牙工人社会党式重复",
          "西班牙西班牙" not in sec_txt and "英国英国" not in sec_txt, True)
    check("反动国际带出各国保守/法团党名",
          all(tok in reac_txt for tok in ("奥地利基督教社会党", "法兰西共和国秩序党", "普鲁士天主教中央党")), True)
    # 若存档直接给出了特化党名 (如祖国阵线), 优先采用存档特化党名而非 TAG 兜底
    custom_reac = _sample_reac()
    custom_reac["countries"][0]["party_name"] = "祖国阵线"
    custom_reac["countries"][0]["party_specific"] = True
    lbl_custom = ie._resolve_member_party_label(custom_reac["countries"][0], dual_data, "reactionary_intl", ie._load_pack())
    check("存档特化党名优先于 TAG 兜底", lbl_custom, "奥地利祖国阵线")

    # 单国/全量列举/截断列举汉语语法校验（零「等1国」、零「保守党保守政党」重叠）
    single_reac = {
        "active": True,
        "player_has_corporatism": False,
        "countries_count": 1,
        "countries": [{
            "id": 16777448, "name": "英格兰政权", "tag": "D01", "capital": "伦敦",
            "rank": "minor_power", "govt": "gov_anglo_parliamentary_provincial",
            "is_player": False, "party_name": "保守党", "party_specific": False,
        }],
    }
    for yr in (1858, 1859, 1860, 1861, 1862):
        pk_s = ie.build_international_news(_base_data(yr, reac=single_reac))
        reac_it = [x for x in pk_s["politics_items"] if x["pool"] == "reactionary_intl"][0]
        check(f"{yr}年单国反动国际不含等1国或党名重复",
              ("等1国" not in reac_it["text"]
               and "等1国" not in reac_it["diplo_line"]
               and "保守党保守政党" not in reac_it["text"]
               and "保守党右翼政党" not in reac_it["text"]
               and "英格兰政权保守党" in reac_it["text"]), True)
    two_reac = {
        "active": True, "player_has_corporatism": False, "countries_count": 2,
        "countries": _sample_reac()["countries"][:2],
    }
    pk_2 = ie.build_international_news(_base_data(1859, reac=two_reac))
    reac_2 = [x for x in pk_2["politics_items"] if x["pool"] == "reactionary_intl"][0]
    check("两国全列举用「两国」而非「等2国」",
          ("两国" in reac_2["text"] and "等2国" not in reac_2["text"]), True)
    check("四舍全列举用「四国」而非「等4国」",
          ("四国" in reac_txt and "等4国" not in reac_txt), True)
    check("超额截断列举保留「等21国」", "等21国" in sec_txt, True)

    print("\n== 4. 科技/政体/政党资格门控（防自由党工会入二国、防红色公社办反动国际） ==")
    # 场景 A: 1878 大南 — 未解锁社会主义、player_involved=False、工会隶属自由党且领袖自由主义者
    d_lib_union = _base_data(1878, ror=_sample_ror(), tech_keys=["egalitarianism", "mass_communication"])
    d_lib_union["reform_or_revolution"]["player_involved"] = False
    d_lib_union["free_speech_law"] = "law_protected_speech"
    d_lib_union["interest_groups"] = [
        {"name": "工会", "definition": "ig_trade_unions", "in_government": True,
         "party_zh": "自由党", "leader_ideology": "自由主义者"},
        {"name": "小市民", "definition": "ig_petty_bourgeoisie", "in_government": True,
         "party_zh": "激进党", "leader_ideology": "激进主义者"},
    ]
    check("自由党工会且无社会主义科技不判 socialist_gov",
          ie._player_second_intl_perspective(d_lib_union), "free_press")
    pk_lib = ie.build_international_news(d_lib_union)
    sec_lib = [x for x in pk_lib["politics_items"] if x["pool"] == "second_intl"][0]
    check("1878 自由党工会不写本国社会民主与工会阵营派团与会",
          "本国执政的社会民主与工会阵营" not in sec_lib["text"], True)
    check("自由党工会不误判反动国际 socialist_or_council",
          ie._player_reactionary_perspective(d_lib_union, reac=_sample_reac()), "free_press")

    # 场景 B: 1892 红色越南（委员会共和国 + 共产/无政府社民党执政 + 已研发法团主义）
    red_reac = {
        "active": True,
        "player_has_corporatism": True,
        "countries_count": 33,
        "countries": [
            {"id": 16777748, "name": "大南", "tag": "DAI", "capital": "顺化",
             "rank": "great_power", "govt": "gov_council_republic", "is_player": True,
             "party_name": "保守党", "party_template": "conservative_party", "party_active": True},
        ] + _sample_reac()["countries"],
    }
    d_red = _base_data(1892, reac=red_reac, tech_keys=["socialism", "anarchism", "corporatism"])
    d_red["player"] = "大南"
    d_red["player_tag"] = "DAI"
    d_red["capital"] = "顺化"
    d_red["govt"] = "委员会共和国"
    d_red["govt_key"] = "gov_council_republic"
    d_red["active_laws"] = ["law_council_republic", "law_labour_suffrage"]
    d_red["interest_groups"] = [
        {"name": "工会", "definition": "ig_trade_unions", "in_government": True,
         "party_zh": "社会民主党", "leader_ideology": "共产主义者"},
        {"name": "军队", "definition": "ig_armed_forces", "in_government": True,
         "party_zh": "社会民主党", "leader_ideology": "无政府主义者"},
    ]
    pk_red = ie.build_international_news(d_red)
    reac_red = [x for x in pk_red["politics_items"] if x["pool"] == "reactionary_intl"][0]
    check("红色公社视角为 socialist_or_council",
          ie._player_reactionary_perspective(d_red, reac=red_reac), "socialist_or_council")
    check("1892 红色大南绝不在顺化主办反动国际", reac_red["host_city"] != "顺化", True)
    check("1892 红色大南不以大南保守党列入反动国际",
          "大南保守党" not in reac_red["text"] and "大南保守党" not in reac_red["diplo_line"], True)

    # 采集层 parse_corporatism_international 硬排除 gov_council_republic
    mock_melt_red = json.dumps({
        "technology": {
            "database": {
                "10": {"country": 9, "acquired_technologies": ["corporatism"]},
                "11": {"country": 479, "acquired_technologies": ["corporatism"]},
            }
        }
    }).encode("utf-8")
    idx_red = {
        9: {"definition": "AUS", "rank": "great_power", "prestige": 600, "government": "gov_monarchy"},
        479: {"definition": "DAI", "rank": "great_power", "prestige": 1400, "government": "gov_council_republic"},
    }
    reac_parsed_red = js.parse_corporatism_international(
        mock_melt_red, index=idx_red, id_names={9: "奥地利", 479: "大南"},
        player_cid=479, player_techs=["corporatism"])
    check("parse_corporatism_international 剔除委员会共和国",
          ([c["id"] for c in reac_parsed_red["countries"]], reac_parsed_red["player_eligible"]),
          ([9], False))

    print(f"\n结果: {PASS} 通过, {FAIL} 失败")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
