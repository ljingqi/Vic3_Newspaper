#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""教宗国2 实测九项问题专项回归测试（离线，不调 API）。

覆盖：
  1. 封档总评《同龄人》用衣食住行数据库替代抽象 SoL 数字；
  2. 封档总评完整政体沿革（共用块 + 人物小传 + 分卷）；
  3. 封档总评同龄人使用游戏职业（POP_TYPE_NAMES）+ 真实 RGO/工作场所；
  4. 逐年国情经过 clean_number_spaces 后不粘连；
  5. 封档总评财政收支结构化瘦身（概览 + 1–3 代表年赤字率/岁入结构/支出结构）；
  6. 全仓消除名后冗余括号（元首、政治运动、人群宗教、现行政体）；
  7. 政治运动动态口号引擎（P0–P3、26 条特殊法律防错、41 种运动全覆盖、报纸抗议/武斗注入）；
  8. 政府撤回法律改革双源检测（存档原生 stop_date + 跨年差分）与报纸/提示词接入；
  9. 报纸与杂志提示词移除「他国正式国名（照此书写）」。

用法: python tools/test_papal2_9issues.py
"""
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import epilogue as E  # noqa: E402
import journal as J  # noqa: E402
import journal_save as S  # noqa: E402
import magazine as M  # noqa: E402
import movement_slogans as MS  # noqa: E402
import prompt_engine as PE  # noqa: E402

FAIL = []


def check(cond, msg):
    if not cond:
        FAIL.append(msg)
        print(f"  FAIL  {msg}")
    return cond


def _load_papal_raw(year):
    p = os.path.join(ROOT, "output", "教宗国2", "data", f"raw_{year}.json")
    if not os.path.isfile(p):
        return None
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def test_1_to_6_epilogue_on_papal2():
    print("[1-6] 封档总评六项修复（教宗国2实测）")
    d_papal = os.path.join(ROOT, "output", "教宗国2")
    if not os.path.isdir(d_papal):
        print("      跳过: output/教宗国2 不存在")
        return
    camp = E.load_campaign(d_papal)
    periods = E.periodize(camp)
    shared, vols = E.build_materials(camp, periods)
    person = E.person_of(camp)
    nodes = E.life_nodes(camp, person)
    bio_block = E.bio_person_block(camp, person)
    nodes_tbl = E.bio_nodes_table(nodes)

    # 1) 同龄人衣食住行具象化，无抽象 SoL 数字
    for bad in ("个人生活水平", "当年全国均值", "出身生活水平", "以coal为火", "以wood为火"):
        check(bad not in bio_block, f"人物小传残留抽象/未翻译字段 {bad}")
        check(bad not in nodes_tbl, f"人生节点残留抽象/未翻译字段 {bad}")
    check("早年衣食住行：" in bio_block, "人物小传缺早年衣食住行")
    check("饭食：" in nodes_tbl and "居所：" in nodes_tbl and "出行：" in nodes_tbl,
          f"人生节点缺具象衣食住行词条: {nodes_tbl[:300]}")

    # 2) 完整政体沿革
    change = E._bio_change_line(camp)
    for token in ("1836年起为教廷", "1889年起为法团国家", "1891年起为法西斯国家",
                  "1904年起为法团国家", "1910年起为民主共和国", "1922年起为法西斯国家"):
        check(token in change, f"人物小传政体沿革缺 {token}: {change}")
    check("1836年教廷 → 1889年法团国家 → 1891年法西斯国家 → 1904年法团国家 → 1910年民主共和国 → 1922年法西斯国家" in shared,
          f"共用块【政体】未记录完整沿革: {shared}")

    # 3) 游戏职业 + 真实工作场所/RGO
    valid_jobs = set(J.POP_TYPE_NAMES.values())
    mob = person.get("mobility")
    check(mob is not None, "教宗国2 同龄人应触发阶级跨越")
    if mob:
        check(mob["new_role"] in valid_jobs, f"跨越职业不在 POP_TYPE_NAMES: {mob['new_role']}")
        check(bool(mob.get("workplace")), f"跨越节点缺工作场所: {mob}")
        check(mob["workplace"] in nodes_tbl and mob["new_role"] in nodes_tbl,
              "节点表未同时写出工作场所与游戏职业")
    for fake in ("工坊技师", "店铺掌柜", "初级职员", "实业东家", "没落乡绅", "老工匠"):
        check(fake not in bio_block and fake not in nodes_tbl, f"残留编造职业名: {fake}")

    # 4) 逐年国情经 clean_number_spaces 后不粘连
    for p in periods:
        ind = E._indicator_lines(camp, p)
        cleaned = J.clean_number_spaces(ind)
        check(not re.search(r"生活水平\d+(?:\.\d+)?识字率", cleaned),
              f"第{p['no']}卷逐年国情仍粘连: {cleaned}")
        check("｜生活水平" in cleaned and "｜识字率" in cleaned,
              f"第{p['no']}卷逐年国情缺竖线分隔: {cleaned}")

    # 5) 财政收支结构化瘦身
    last_p = periods[-1]  # 20年长卷
    fisc = E._fiscal_lines(camp, last_p)
    flines = [ln for ln in fisc.splitlines() if ln.strip()]
    check(2 <= len(flines) <= 4, f"20年卷财政块应精简为 2–4 行，实得 {len(flines)} 行:\n{fisc}")
    check("赤字率占GDP" in fisc or "盈余率占GDP" in fisc, f"财政块缺赤字/盈余率: {fisc}")
    check("岁入构成：" in fisc and "支出构成：" in fisc, f"财政块缺收支结构: {fisc}")

    # 6) 元首与政治运动无名后括号
    check("【元首】总统卡西米罗·切凯里尼" in shared or "集团的总统卡西米罗·切凯里尼" in shared,
          f"共用块元首格式未前置头衔: {shared}")
    check("卡西米罗·切凯里尼（" not in shared, f"共用块元首仍带名后括号: {shared}")
    pol_line = vols[last_p["no"]]["polity_line"]
    check("卡西米罗·切凯里尼（" not in pol_line and "总统卡西米罗·切凯里尼" in pol_line,
          f"分卷元首仍带名后括号: {pol_line}")


def test_6_parentheticals():
    print("[6] 实体名后括号清理")
    check(MS.movement_phrase({"name": "反动主义运动", "ideology": "反动主义者"})
          == "反动主义者领导的反动主义运动", "运动称谓应为思潮前置")
    check(S._pool_pop_identity("富尔贝", "逊尼派", "自给农") == "富尔贝逊尼派自给农",
          "人群身份应去除宗教括号")
    check(S._pool_pop_identity("瓦隆", "天主教", "贵族", compact=True) == "瓦隆天主教贵族",
          "紧凑身份保持一致")
    with open(os.path.join(ROOT, "journal_save.py"), encoding="utf-8") as f:
        src = f.read()
    check("现行政体（" not in src, "journal_save.py 仍残留「现行政体（」")


def test_7_movement_slogans():
    print("[7] 政治运动动态口号体系")
    # P0-A: 支持正在颁布的法律 -> <法律>万岁！
    mv_lib = {"id": 1, "type": "movement_liberal", "name": "自由主义运动",
              "ideology": "自由主义者", "ideology_key": "ideology_liberal_movement",
              "activism": "抗议", "radicalism": 0.6}
    ctx_a = {
        "year": 1860, "country_id": 61, "player": "意大利", "govt_zh": "共和国",
        "govt_law": "law_parliamentary_republic",
        "active_laws": ["law_parliamentary_republic", "law_censorship"],
        "laws_in_progress": [{"law": "law_protected_speech", "replace_law": "law_censorship"}],
    }
    _, sl_a = MS.movement_slogans(mv_lib, ctx_a)
    check(any("言论保护万岁！" in s for s in sl_a), f"P0-A 应含「言论保护万岁！」: {sl_a}")

    # P0-B: 支持的法律正被改为另一法律 -> 阻击未颁布提案（绝不喊「废除<新法>」）
    ctx_b = {
        "year": 1861, "country_id": 61, "player": "意大利", "govt_zh": "共和国",
        "govt_law": "law_parliamentary_republic",
        "active_laws": ["law_parliamentary_republic", "law_protected_speech"],
        "laws_in_progress": [{"law": "law_censorship", "replace_law": "law_protected_speech", "phase": 0}],
    }
    _, sl_b = MS.movement_slogans(mv_lib, ctx_b)
    check(any("出版物审查" in s and any(v in s for v in ("撤回", "否决", "打倒", "反对", "搁置")) for s in sl_b)
          and all("废除出版物审查" not in s for s in sl_b),
          f"P0-B 应阻击在审法案且不含「废除」: {sl_b}")

    # P0-F1: 支持的法律被政府撤回 -> 重提<法律>
    mv_lab = {"id": 2, "type": "movement_labor", "name": "劳工运动",
              "ideology": "无产阶级主义者", "ideology_key": "ideology_proletarian_movement",
              "activism": "不满", "radicalism": 0.35}
    ctx_f = {
        "year": 1875, "country_id": 61, "player": "意大利", "govt_zh": "共和国",
        "govt_law": "law_parliamentary_republic",
        "active_laws": ["law_parliamentary_republic", "law_combination_acts"],
        "laws_withdrawn": [{"law": "law_right_to_associate", "replace_law": "law_combination_acts"}],
    }
    _, sl_f = MS.movement_slogans(mv_lab, ctx_f)
    check(any("组织工会权" in s and "重提" in s for s in sl_f), f"P0-F1 撤回追责口号异常: {sl_f}")
    check(all("废除结社法" not in s for s in sl_f), f"不应踩「结社法」译名陷阱: {sl_f}")

    # P1-B: 至上主义 -> <国名>是<主体民族人>的<国名>！
    mv_sup = {"id": 3, "type": "movement_cultural_majority", "name": "意大利至上主义运动",
              "ideology": "族裔民族主义者", "activism": "消极", "radicalism": 0.05}
    ctx_sup = {
        "year": 1926, "country_id": 61, "player": "意大利", "govt_zh": "法西斯国家",
        "govt_law": "law_corporate_state", "primary_cultures": ["北意大利", "南意大利"],
        "active_laws": ["law_ethnostate", "law_migration_controls", "law_outlawed_dissent"],
    }
    lbl_sup, sl_sup = MS.movement_slogans(mv_sup, ctx_sup)
    check(len(sl_sup) == 1 and "意大利" in sl_sup[0]
          and ("北意大利" in sl_sup[0] or "南意大利" in sl_sup[0]),
          f"至上主义口号异常: {sl_sup}")
    check("地下" not in lbl_sup, f"执政同向至上主义不应标为地下: {lbl_sup}")

    # P1-A: 反对当前政体 -> 打倒<政体>！；中立政体不误喊打倒
    mv_rad = {"id": 4, "type": "movement_radical", "name": "激进主义运动",
              "ideology": "激进主义者", "activism": "抗议", "radicalism": 0.55}
    ctx_theo = {
        "year": 1864, "country_id": 61, "player": "天国", "govt_zh": "教廷",
        "govt_law": "law_theocracy", "active_laws": ["law_theocracy", "law_censorship"],
    }
    _, sl_rad = MS.movement_slogans(mv_rad, ctx_theo)
    check("打倒教廷！" in sl_rad, f"激进派在教廷下应喊「打倒教廷！」: {sl_rad}")

    mv_reac = {"id": 5, "type": "movement_reactionary", "name": "反动主义运动",
               "ideology": "反动主义者", "activism": "抗议", "radicalism": 0.55}
    _, sl_reac = MS.movement_slogans(mv_reac, ctx_sup)
    check(all("打倒法西斯国家" not in s for s in sl_reac),
          f"反动派对法团国家为中立，不应喊打倒法西斯国家: {sl_reac}")

    # 26 条特殊语义法律防错层
    for lk in ("law_no_schools", "law_no_police", "law_no_social_security",
               "law_slavery_banned", "law_combination_acts", "law_total_separation"):
        s_sup = MS._support_law_slogan(lk)
        s_opp = MS._oppose_law_slogan(lk)
        for bad in ("无学校万岁", "无警察万岁", "废除无社会保障", "废除禁止蓄奴", "废除结社法"):
            check(bad not in s_sup and bad not in s_opp, f"特殊法律 {lk} 踩语病陷阱: {s_sup} / {s_opp}")

    # 41 种政治运动全覆盖
    db = MS._load_stances()
    mtypes = sorted((db.get("movements") or {}).keys())
    check(len(mtypes) == 41, f"期望 41 种政治运动，实得 {len(mtypes)}")
    for i, mt in enumerate(mtypes):
        mv = {"id": 100 + i, "type": mt, "name": f"测试{mt}", "activism": "抗议", "radicalism": 0.6}
        _, sls = MS.movement_slogans(mv, ctx_theo)
        check(bool(sls), f"运动 {mt} 未生成口号")

    # 报纸政界动态接入（教宗国2 1864 / 1926）
    d64 = _load_papal_raw(1864)
    if d64:
        pol64 = J.render_politics(d64)
        check("打倒教廷！" in pol64, f"1864 报纸政界动态应为抗议激进运动注入「打倒教廷！」:\n{pol64}")
    d26 = _load_papal_raw(1926)
    if d26:
        pol26 = J.render_politics(d26)
        check("脱离意大利，法兰西人独立自由！" in pol26,
              f"1926 报纸政界动态应为武斗法兰西分离运动注入口号:\n{pol26}")


def test_8_law_withdrawn():
    print("[8] 政府撤回法律改革双源检测与报纸接入")
    # 1) 存档原生 stop_date 检测（含同年发起同年撤回）
    fake_melt = json.dumps({
        "laws": {
            "database": {
                "1": {"law": "law_public_schools", "country": 61,
                      "enactment_last_checkpoint_or_stop_date": "1909.11.24"},
                "2": {"law": "law_private_schools", "country": 61, "active": True,
                      "activation_date": "1836.1.1"},
                "3": {"law": "law_laissez_faire", "country": 61,
                      "enactment_last_checkpoint_or_stop_date": "1900.6.8"},
            }
        }
    }).encode("utf-8")
    wd = S.query_laws_withdrawn(fake_melt, 61, report_date="1910.1.1",
                                active_laws=["law_private_schools"])
    check([x["law"] for x in wd] == ["law_public_schools"],
          f"原生 stop_date 应仅命中 1909 窗口内的 law_public_schools: {wd}")
    check(wd[0].get("stop_date") == "1909.11.24", f"应保留精确撤回日期: {wd}")

    # 2) 跨年差分检测（真实教宗国2 1847->1848 与 1900->1901）
    r47, r48 = _load_papal_raw(1847), _load_papal_raw(1848)
    if r47 and r48:
        w48 = J._laws_withdrawn_of(r48, [r47])
        check(any(x["law"] == "law_national_supremacy" for x in w48),
              f"1848 跨年差分应检出撤回 law_national_supremacy: {w48}")
        pol48 = J.render_politics(r48, [r47])
        check("政府撤回立法：政府撤回「民族至上」改革法案" in pol48,
              f"1848 报纸政界动态缺撤回报道:\n{pol48}")
        check(J._has_law_activity(r48, [r47]), "撤回法律应判定 _has_law_activity=True")

    r00, r01 = _load_papal_raw(1900), _load_papal_raw(1901)
    if r00 and r01:
        w01 = J._laws_withdrawn_of(r01, [r00])
        check(any(x["law"] == "law_laissez_faire" for x in w01),
              f"1901 跨年差分应检出撤回 law_laissez_faire: {w01}")

    # 3) prompt_engine 识别撤回信号
    fake_data = {
        "year": 1909, "date": "1909.12.1", "player": "意大利", "govt": "法团国家",
        "laws_enacted": [], "laws_repealed": [], "laws_in_progress": [],
        "laws_withdrawn": [{"law": "law_public_schools", "replace_law": "law_private_schools",
                            "stop_date": "1909.11.24"}],
        "interest_groups": [],
    }
    pol = J.render_politics(fake_data)
    check("1909年11月24日" in pol and "公立学校" in pol and "私立学校" in pol,
          f"精确日期撤回行渲染异常: {pol}")
    hl = J.render_section_facts("headline", fake_data, [])
    check("政府撤回立法" in hl and "公立学校" in hl, f"头版导语缺撤回立法: {hl}")
    sig = PE.extract_newspaper_signals("politics", fake_data, {}, pol,
                                       has_law_activity=J._has_law_activity(fake_data))
    check(sig["has_law_withdrawn"] is True and sig["has_law_activity"] is True,
          f"prompt_engine 未识别撤回信号: {sig}")
    brief = PE.compose_newspaper_brief("politics", sig)["brief"]
    check("政府撤回" in brief, f"政界约稿未提及政府撤回: {brief}")


def test_9_no_foreign_full_names_line():
    print("[9] 报纸与杂志提示词不再含「他国正式国名（照此书写）」")
    data = {
        "year": 1864, "date": "1864.6.1", "player": "天国", "player_full": "天国",
        "govt": "教廷", "capital": "罗马", "currency": "里拉",
        "rivals": [{"name": "意大利"}, {"name": "法兰西"}],
        "foreign_full_names": {"意大利": "意大利共和国", "法兰西": "法兰西帝国"},
        "interest_groups": [], "states": [],
        "magazine": {"pool": {"picked": ["turmoil"], "data": {
            "turmoil": {"sections": {"lead": "意大利边境动荡。", "movement": "法兰西影响。"}}
        }}},
    }
    cfg = {"style_system": "legacy", "newspaper_style": J.DEFAULT_STYLE}
    msgs_n = J.build_section_messages("diplo", data, cfg, [], "# 《罗马公报》")
    check("他国正式国名（照此书写）" not in msgs_n[1]["content"],
          "报纸提示词仍包含「他国正式国名（照此书写）」")

    art = dict(M.POOL["turmoil"], key="turmoil")
    msgs_l = M.build_lead_messages(art, data, "导言。")
    check("他国正式国名（照此书写）" not in msgs_l[1]["content"],
          "杂志开篇提示词仍包含「他国正式国名（照此书写）」")
    msgs_s = M.build_section_messages(art, art["sections"][1], data, "导言。", "开篇正文。")
    check("他国正式国名（照此书写）" not in msgs_s[1]["content"],
          "杂志后续节提示词仍包含「他国正式国名（照此书写）」")


def main():
    test_1_to_6_epilogue_on_papal2()
    test_6_parentheticals()
    test_7_movement_slogans()
    test_8_law_withdrawn()
    test_9_no_foreign_full_names_line()
    print()
    if FAIL:
        print(f"共 {len(FAIL)} 项失败")
        return 1
    print("全部通过 (教宗国2 九项问题专项回归)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
