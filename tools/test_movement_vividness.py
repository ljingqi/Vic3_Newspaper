#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""政治运动生动化与五时态口号全链路离线回归自检（T1–T6）。

用法: python tools/test_movement_vividness.py
覆盖:
- T1: P0 五时态防语病（在审阻击不含「废除」、phase 0/1/2 区分、新颁清算、撤回凯旋）
- T2: SPECIAL_LAW_SLOGANS 方向防错味（6 处 ideal_law 分流 + 全表 draft 禁含「废除」）
- T3: 四维变体与跨年防重（连续 4 年不相邻撞句 + 确定性复现）
- T4: managed_status 三层联动（载体标签、反压迫槽位、法律具象手段、6 态跨年转移、张力提炼）
- T5: 存档生动维度提取与降噪（timed_modifiers 去噪、leaders 解析、新萌发判定、人群画像）
- T6: 消费点预算与正向提示词条件挂载（render_politics、pop_politics、_facts_regime、turmoil/crime 防空索）

不重熔存档、不调 API, 秒级。
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

import journal as J
import journal_save as S
import magazine as M
import movement_slogans as MS
import prompt_engine as PE

PASS = 0
FAIL = 0


def check(cond, msg):
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        print(f"  [FAIL] {msg}")


def test_t1_p0_five_tenses():
    print("[T1] P0 五时态防语病与 3 阶段区分")
    mv_pro = {
        "id": 19, "type": "movement_pro_slavery", "name": "拥奴运动",
        "ideology": "蓄奴主义者", "ideology_key": "ideology_pro_slavery_movement",
        "activism": "抗议", "radicalism": 0.60,
    }
    phase_slogans = {}
    for ph in (0, 1, 2):
        ctx = {
            "year": 1836, "country_id": 10, "player": "美利坚合众国",
            "govt_zh": "总统共和制", "govt_law": "law_presidential_republic",
            "active_laws": ["law_local_police", "law_legacy_slavery"],
            "laws_in_progress": [{
                "law": "law_dedicated_police", "replace_law": "law_local_police",
                "phase": ph, "last_checkpoint_result": "stall" if ph == 1 else None,
            }],
        }
        _, sls = MS.movement_slogans(mv_pro, ctx)
        phase_slogans[ph] = sls[0] if sls else ""
        check(all("废除专职警察部队" not in s for s in sls),
              f"phase={ph} 在审法案绝不应喊「废除专职警察部队」: {sls}")
        check(any("专职警察部队" in s and any(v in s for v in ("撤回", "打倒", "搁置", "否决", "反对", "打回", "废纸篓")) for s in sls),
              f"phase={ph} 应使用在审阻击动词: {sls}")
    check(len(set(phase_slogans.values())) == 3,
          f"phase 0/1/2 措辞应有区分: {phase_slogans}")

    # 特殊高危法律在审阻击：绝不出现「废除/破除/重开/恢复」
    mv_lab = {
        "id": 2, "type": "movement_labor", "name": "劳工运动",
        "ideology": "无产阶级主义者", "ideology_key": "ideology_proletarian_movement",
        "activism": "抗议", "radicalism": 0.65,
    }
    for bad_law in ("law_outlawed_dissent", "law_combination_acts", "law_anti_strike_laws"):
        s_draft = MS._oppose_law_slogan(bad_law, mode="block_draft", phase=0, year=1850)
        for forbidden_v in ("废除", "破除", "重开", "恢复"):
            check(forbidden_v not in s_draft,
                  f"{bad_law} block_draft 不应含已生效动词「{forbidden_v}」: {s_draft}")
    # 全表 28 条 SPECIAL_LAW_SLOGANS 的 opp.draft 一律不含「废除/破除/重开/恢复」
    for lk in MS.SPECIAL_LAW_SLOGANS:
        s_d = MS._oppose_law_slogan(lk, mode="block_draft", phase=0, year=1850)
        for fv in ("废除", "破除", "重开", "恢复"):
            check(fv not in s_d, f"SPECIAL_LAW_SLOGANS[{lk}] block_draft 含「{fv}」: {s_d}")

    # 本年刚通过恶法 -> 废除/清算新颁
    mv_anti = {
        "id": 20, "type": "movement_anti_slavery", "name": "废奴运动",
        "ideology": "废奴主义者", "ideology_key": "ideology_anti_slavery_movement",
        "activism": "抗议", "radicalism": 0.66,
    }
    ctx_enacted = {
        "year": 1839, "country_id": 10, "player": "美利坚合众国",
        "active_laws": ["law_slave_trade", "law_local_police"],
        "laws_enacted": ["law_slave_trade"],
        "laws_repealed": ["law_legacy_slavery"],
    }
    _, sl_en = MS.movement_slogans(mv_anti, ctx_enacted)
    check(any("废" in s or "恶法" in s or "绝不承认" in s for s in sl_en),
          f"新颁奴隶贸易应喊废除/清算新颁恶法: {sl_en}")

    # 撤回反罢工法 -> 凯旋而非「废除反罢工法」
    ctx_wd = {
        "year": 1860, "country_id": 10, "player": "美利坚合众国",
        "active_laws": ["law_right_to_associate"],
        "laws_withdrawn": [{"law": "law_anti_strike_laws"}],
    }
    _, sl_wd = MS.movement_slogans(mv_lab, ctx_wd)
    check(any(any(k in s for k in ("破产", "流产", "胎死腹中", "卷土重来")) for s in sl_wd)
          and all("废除反罢工法" not in s for s in sl_wd),
          f"撤回反罢工法应欢庆破产而非喊废除: {sl_wd}")


def test_t2_special_law_ideal_direction():
    print("[T2] SPECIAL_LAW_SLOGANS 方向防错味（6 项 ideal_law 分流）")
    mv_lib = {
        "id": 18, "type": "movement_liberal", "name": "自由主义运动",
        "ideology": "自由主义者", "ideology_key": "ideology_liberal_movement",
        "activism": "消极", "radicalism": 0.05,
    }
    ctx_usa = {
        "year": 1836, "country_id": 10, "player": "美利坚合众国",
        "govt_law": "law_presidential_republic",
        "active_laws": ["law_presidential_republic", "law_no_home_affairs",
                        "law_right_of_assembly", "law_wealth_voting",
                        "law_elected_bureaucrats", "law_racial_segregation"],
    }
    _, sl_lib = MS.movement_slogans(mv_lib, ctx_usa)
    check(all("严防动乱" not in s for s in sl_lib),
          f"自由主义运动绝不应喊威权口号「严防动乱」: {sl_lib}")
    check(any("自由" in s for s in sl_lib),
          f"美国 1836 自由主义运动应呼应公民自由: {sl_lib}")

    s_sch_rel = MS._oppose_law_slogan("law_no_schools", ideal_law="law_religious_schools", year=1840)
    s_sch_pub = MS._oppose_law_slogan("law_no_schools", ideal_law="law_public_schools", year=1840)
    check("教会" in s_sch_rel, f"传统派对无学校应含教会学堂: {s_sch_rel}")
    check("学堂" in s_sch_pub and "教会" not in s_sch_pub, f"自由派对无学校应含公立/学堂: {s_sch_pub}")

    s_sub_eth = MS._oppose_law_slogan("law_subjecthood", ideal_law="law_ethnostate", year=1840)
    s_sub_mul = MS._oppose_law_slogan("law_subjecthood", ideal_law="law_multicultural", year=1840)
    check("平等公民" not in s_sub_eth and "民族" in s_sub_eth,
          f"族裔派反对臣民制不应喊平等公民: {s_sub_eth}")
    check("平等公民" in s_sub_mul, f"多元/激进派反对臣民制应含平等公民: {s_sub_mul}")


def test_t3_four_dim_anti_repeat():
    print("[T3] 四维变体跨年防重与确定性复现")
    ctx_base = {
        "country_id": 10, "player": "美利坚合众国", "govt_law": "law_presidential_republic",
        "primary_cultures": ["扬基", "迪克西"], "state_religion": "新教",
        "active_laws": ["law_presidential_republic", "law_no_home_affairs",
                        "law_total_separation", "law_right_of_assembly",
                        "law_wealth_voting", "law_racial_segregation"],
    }
    test_mvs = [
        {"id": 21, "type": "movement_religious_majority", "name": "新教传统主义运动",
         "ideology": "传统主义者", "activism": "消极", "radicalism": 0.05},
        {"id": 18, "type": "movement_liberal", "name": "自由主义运动",
         "ideology": "自由主义者", "ideology_key": "ideology_liberal_movement",
         "activism": "消极", "radicalism": 0.05},
        {"id": 22, "type": "movement_cultural_majority", "name": "美利坚至上主义运动",
         "ideology": "族裔民族主义者", "activism": "消极", "radicalism": 0.05},
    ]
    for mv in test_mvs:
        seq = []
        for y in (1836, 1837, 1838, 1839):
            ctx = dict(ctx_base, year=y)
            r1 = MS.movement_slogans(mv, ctx, seed_tag="t3")
            r2 = MS.movement_slogans(mv, ctx, seed_tag="t3")
            check(r1 == r2, f"{mv['name']} {y} 非确定性: {r1} != {r2}")
            seq.append(r1[1][0] if r1[1] else "")
        for i in range(len(seq) - 1):
            check(seq[i] != seq[i + 1],
                  f"{mv['name']} 相邻年份复读同句 ({1836+i}->{1837+i}): {seq}")


def test_t4_managed_status_linkage():
    print("[T4] managed_status 三层联动与 6 态跨年转移")
    # ① promoted + law_outlawed_dissent -> 非地下，含官方/官府
    mv_prom = {
        "id": 1, "type": "movement_reactionary", "name": "反动主义运动",
        "ideology": "反动主义者", "activism": "消极", "radicalism": 0.05,
        "managed_status": "promoted",
    }
    ctx_od = {"year": 1840, "country_id": 1, "active_laws": ["law_outlawed_dissent"]}
    lbl_p, _ = MS.movement_slogans(mv_prom, ctx_od)
    check("地下" not in lbl_p and any(w in lbl_p for w in ("官方", "官府", "官报")),
          f"被扶持运动载体标签应体现官方背书而非地下: {lbl_p}")

    # ② suppressed + law_secret_police + 抗议 -> 事实含密探，标签含查禁/地下，口号含反压迫槽位
    mv_sup_sp = {
        "id": 2, "type": "movement_labor", "name": "劳工运动",
        "ideology": "无产阶级主义者", "activism": "抗议", "radicalism": 0.65,
        "managed_status": "suppressed", "status_change": "newly_suppressed",
    }
    ctx_sp = {"year": 1850, "country_id": 1, "active_laws": ["law_secret_police", "law_combination_acts"]}
    g_sp = MS.describe_govt_stance(mv_sup_sp, ctx_sp["active_laws"])
    lbl_sp, sl_sp = MS.movement_slogans(mv_sup_sp, ctx_sp)
    check("密探" in g_sp, f"秘密警察下打压事实应含「密探」: {g_sp}")
    check("查禁" in lbl_sp or "地下" in lbl_sp, f"被打压抗议标签应含查禁/地下: {lbl_sp}")
    check(len(sl_sp) >= 2 and any(w in sl_sp[-1] for w in ("镇压", "打压", "警棍", "密探", "封", "高压", "抓", "释放", "抗议无罪")),
          f"被打压抗议末槽应含反压迫口号: {sl_sp}")

    # ③ 1839 美国废奴：law_local_police + law_right_of_assembly，44.5% -> 21.9%，rad=0.66
    mv_usa_ab = {
        "id": 20, "type": "movement_anti_slavery", "name": "废奴运动",
        "ideology": "废奴主义者", "activism": "抗议", "radicalism": 0.6624,
        "managed_status": "suppressed", "status_change": "newly_suppressed",
        "support_pct": 21.94, "prev_support_pct": 44.54, "support_delta": -22.6,
    }
    usa_laws = ["law_local_police", "law_no_home_affairs", "law_right_of_assembly", "law_slave_trade"]
    g_usa = MS.describe_govt_stance(mv_usa_ab, usa_laws)
    t_usa = MS.describe_movement_tension(mv_usa_ab)
    check("地方警务" in g_usa and "密探" not in g_usa and "秘密警察" not in g_usa,
          f"1839 美国打压手段应贴合地方警务而非密探: {g_usa}")
    check("骤降" in t_usa and "抗议" in t_usa,
          f"1839 美国废奴张力句应点明骤降且抗议未减: {t_usa}")

    # ④ 跨年 6 态转移全覆盖
    cases = [
        (None, "suppressed", "newly_suppressed"),
        ("promoted", "suppressed", "flipped_to_suppressed"),
        ("suppressed", "suppressed", "still_suppressed"),
        ("suppressed", None, "suppression_lifted"),
        (None, "promoted", "newly_promoted"),
        ("suppressed", "promoted", "flipped_to_promoted"),
        ("promoted", "promoted", "still_promoted"),
        ("promoted", None, "promotion_ended"),
    ]
    for idx, (p_ms, c_ms, want) in enumerate(cases, start=100):
        prev = [{"id": idx, "type": "movement_liberal", "managed_status": p_ms, "support_pct": 20.0}]
        cur = [{"id": idx, "type": "movement_liberal", "managed_status": c_ms, "support_pct": 20.0}]
        MS.compute_movement_yoy_fields(cur, prev, report_year=1840)
        check(cur[0].get("status_change") == want,
              f"状态转移 {p_ms}->{c_ms} 期望 {want}，实得 {cur[0].get('status_change')}")


def test_t5_save_vivid_dimensions():
    print("[T5] 存档生动维度提取与降噪（events / leaders / start_date / 人群画像）")
    loc = S._load_loc_all()
    mock_mv = {
        "timed_modifiers": {
            "modifiers": [
                {"id": 0, "modifier": "initial_movement_enthusiasm", "start_date": "1836.1.1"},
                {"id": 1, "modifier": "all_worked_up", "start_date": "1838.1.1"},
                {"id": 2, "modifier": "modifier_movement_pamphlets_distributed", "start_date": "1839.2.1"},
                {"id": 3, "modifier": "modifier_movement_arrested_for_brawl_movement", "start_date": "1839.5.10"},
                {"id": 4, "modifier": "unknown_raw_ascii_mod_key", "start_date": "1839.3.1"},
            ],
            "next_id": 5,
        },
        "characters": [3950],
    }
    evs = S._extract_movement_events(mock_mv, loc, report_year=1839)
    keys = [e["key"] for e in evs]
    phrases = [e["phrase"] for e in evs]
    check("initial_movement_enthusiasm" not in keys and "all_worked_up" not in keys,
          f"应过滤噪音修正: {keys}")
    check("unknown_raw_ascii_mod_key" not in keys,
          f"无中文译名的未知英文 key 不应泄漏: {keys}")
    check(any("小册子" in p for p in phrases) and any("斗殴" in p and "检控" in p for p in phrases),
          f"应精准渲染小册子与斗殴检控事件: {phrases}")

    mock_chars = {
        3950: {
            "name": "雅各布·格林",
            "ideology": "ideology_radical",
            "traits": ["文学家", "谨小慎微", "敏锐"],
            "home_region": "汉诺威",
            "roles": ["agitator"],
        }
    }
    leaders = S._extract_movement_leaders(mock_mv, mock_chars, loc)
    check(len(leaders) == 1 and leaders[0]["name"] == "雅各布·格林" and len(leaders[0]["traits"]) == 2,
          f"领袖解析应含中文名与前 2 个特质: {leaders}")
    ld_txt = MS.describe_movement_leaders({"leaders": leaders}, compact=False)
    check("雅各布·格林" in ld_txt and "文学家" in ld_txt and "ideology_" not in ld_txt,
          f"领袖描述不应泄漏英文 key: {ld_txt}")

    # start_date 本年新萌发 + 奴隶叛乱保留核心身份口号
    cur_mvs = [{"id": 33554893, "type": "movement_slave_revolt", "name": "奴隶叛乱运动",
                "ideology": "废奴主义者", "activism": "消极", "radicalism": 0.1,
                "support_pct": 1.87, "supporters": 143000, "start_date": "1838.8.19"}]
    MS.compute_movement_yoy_fields(cur_mvs, [{"id": 20, "type": "movement_anti_slavery"}], report_year=1839)
    check(cur_mvs[0]["is_new_this_year"] is True, f"1838.8.19 在 1839 报告年应标为新萌发: {cur_mvs[0]}")
    _, sl_slv = MS.movement_slogans(
        cur_mvs[0], {"year": 1839, "country_id": 10, "laws_enacted": ["law_slave_trade"], "active_laws": ["law_slave_trade"]})
    check(len(sl_slv) == 1 and any(k in sl_slv[0] for k in ("奴隶", "为奴", "铁链")),
          f"消极新起奴隶叛乱应保底核心身份口号: {sl_slv}")

    # 人群结构画像：极端军营倾向命中，普通 26% 不误报
    base_hi = MS.describe_movement_base({"popular_pct": 30.4, "military_pct": 71.9, "wealth_pct": 31.7})
    base_lo = MS.describe_movement_base({"popular_pct": 10.5, "military_pct": 25.1, "wealth_pct": 11.0})
    check("军中官兵" in base_hi, f"71.9% vs 30.4% 应命中军营画像: {base_hi}")
    check(base_lo == "", f"常态 25.1% 不应误触发军营画像: {base_lo}")


def test_t6_consumers_and_prompt_gating():
    print("[T6] 消费点预算与条件正向提示词防空索")
    # 1) 报纸 render_politics 兼容新字段 + 曝光新萌发奴隶叛乱
    data_1839 = {
        "year": 1839, "country_id": 10, "player": "美利坚合众国",
        "govt": "presidential_republic", "govt_zh": "总统共和制",
        "govt_law": "law_presidential_republic",
        "active_laws": ["law_presidential_republic", "law_local_police",
                        "law_no_home_affairs", "law_right_of_assembly", "law_slave_trade"],
        "laws_enacted": ["law_slave_trade"], "laws_repealed": ["law_legacy_slavery"],
        "political_movements": [
            {"id": 22, "type": "movement_cultural_majority", "name": "美利坚至上主义运动",
             "ideology": "族裔民族主义者", "activism": "消极", "radicalism": 0.05,
             "support_pct": 27.8, "supporters": 900000, "popular_pct": 8.1, "military_pct": 66.5, "wealth_pct": 9.0},
            {"id": 20, "type": "movement_anti_slavery", "name": "废奴运动",
             "ideology": "废奴主义者", "activism": "抗议", "radicalism": 0.66,
             "support_pct": 21.9, "prev_support_pct": 44.5, "support_delta": -22.6,
             "supporters": 766000, "managed_status": "suppressed", "status_change": "newly_suppressed"},
            {"id": 21, "type": "movement_religious_majority", "name": "新教传统主义运动",
             "ideology": "传统主义者", "activism": "消极", "radicalism": 0.02, "support_pct": 15.6, "supporters": 500000},
            {"id": 19, "type": "movement_pro_slavery", "name": "拥奴运动",
             "ideology": "蓄奴主义者", "activism": "消极", "radicalism": 0.05, "support_pct": 15.5, "supporters": 480000},
            {"id": 33554893, "type": "movement_slave_revolt", "name": "奴隶叛乱运动",
             "ideology": "废奴主义者", "activism": "消极", "radicalism": 0.10,
             "support_pct": 1.9, "supporters": 143000, "start_date": "1838.8.19", "is_new_this_year": True},
        ],
    }
    pol = J.render_politics(data_1839)
    check("本年遭当局转入打压" in pol and "地方警务" in pol, f"报纸政界动态应含打压与手段:\n{pol}")
    check("奴隶叛乱运动" in pol and "1838年8月兴起" in pol, f"报纸政界动态应曝光新萌发奴隶叛乱:\n{pol}")

    # 2) 受访人群参加被打压运动时标注「遭当局打压的」
    pop_lines = J._render_pop_politics(
        {"political_movements": [{"id": 20, "name": "废奴运动", "pct": 12.5}]},
        data=data_1839,
    )
    check(any("遭当局打压的废奴运动" in ln for ln in pop_lines),
          f"访谈政治运动应标明遭当局打压: {pop_lines}")

    # 3) 杂志《体制与展望》接入政府态度与口号
    reg = M._facts_regime({}, data_1839)
    check("本年遭当局转入打压" in reg and "「" in reg,
          f"杂志《体制与展望》应含政府态度与代表口号:\n{reg}")

    # 4) 杂志《旗帜与人群》防空索：无领袖不提「领袖风貌」，有领袖才挂载具名领袖引导
    base_req = M.POOL["turmoil"]["sections"][1]["req"]
    check("领袖风貌" not in base_req, f"magazine.py turmoil movement req 仍硬写「领袖风貌」: {base_req}")
    facts_no_ld = "该州支持度最高的政治运动：废奴主义者领导的废奴运动。\n运动当前处于「抗议」状态。"
    sig_no = PE.extract_magazine_signals("turmoil", "movement", data_1839, facts_no_ld)
    brief_no = PE.compose_magazine_brief("turmoil", "movement", sig_no, base_focus=base_req)
    check("领袖" not in brief_no["dynamic_brief"],
          f"无领袖素材时 turmoil brief 不应索要领袖: {brief_no['dynamic_brief']}")

    facts_with_ld = (
        facts_no_ld
        + "\n运动代表人物（鼓动家）：雅各布·格林（激进主义者，素以文学家、谨小慎微著称）。"
        + "\n近期动态：在街巷广发政治小册子以广造声势。"
        + "\n当局态度：本年遭当局转入打压（由密探与内务暗桩严密盯梢、查抄联络据点）。"
    )
    sig_yes = PE.extract_magazine_signals("turmoil", "movement", data_1839, facts_with_ld)
    brief_yes = PE.compose_magazine_brief("turmoil", "movement", sig_yes, base_focus=base_req)
    check("运动代表人物" in brief_yes["dynamic_brief"]
          and "传单" in brief_yes["dynamic_brief"] and "查禁" in brief_yes["dynamic_brief"],
          f"有领袖/事件/打压素材时应条件挂载正向引导: {brief_yes['dynamic_brief']}")

    # 5) 罪案恐怖主义无领袖时不再空索「运动领袖」
    sig_cr_no = PE.extract_magazine_signals(
        "crime", "perpetrator", {"magazine": {"crime": {"crime_type": "terrorism"}}},
        "犯罪嫌疑人参与的抗议政治运动：废奴主义者领导的废奴运动。",
    )
    brief_cr_no = PE.compose_magazine_brief("crime", "perpetrator", sig_cr_no)
    check("运动领袖" not in brief_cr_no["dynamic_brief"] and "运动代表人物" not in brief_cr_no["dynamic_brief"],
          f"罪案无领袖素材时不应索要运动领袖: {brief_cr_no['dynamic_brief']}")

    # 6) 报纸 politics 信号条件挂载
    sig_np = PE.extract_newspaper_signals("politics", data_1839, None, pol)
    brief_np = PE.compose_newspaper_brief("politics", sig_np)
    check(sig_np["has_mv_govt_action"] and "扶持或查禁" in brief_np["brief"],
          f"报纸 politics 有打压事实时应挂载正向张力引导: {brief_np['brief']}")

    # 7) 兼容老快照（教宗国2 1864，无 managed_status/leaders/events）
    papal_path = os.path.join(ROOT, "output", "教宗国2", "data", "raw_1864.json")
    if os.path.isfile(papal_path):
        with open(papal_path, encoding="utf-8") as f:
            p64 = json.load(f)
        p_txt = J.render_politics(p64)
        check("打倒教廷！" in p_txt, f"老快照 1864 教宗国2 兼容回归失败:\n{p_txt}")


def main():
    test_t1_p0_five_tenses()
    test_t2_special_law_ideal_direction()
    test_t3_four_dim_anti_repeat()
    test_t4_managed_status_linkage()
    test_t5_save_vivid_dimensions()
    test_t6_consumers_and_prompt_gating()
    print(f"\n结果: {PASS} 通过, {FAIL} 失败")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
