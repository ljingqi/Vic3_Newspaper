#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""机构与法律运作实态知识库 (data/law_institution_guide.json + law_guide.py) 离线单测。

覆盖:
  1. JSON 结构完整性与全部 152 条原版/DLC 法律 100% 覆盖 (对照 journal.LAW_NAMES 与 constitution_clauses.json);
  2. 7 大机构 × 0~5 级阶梯全覆盖 + 特例覆写有效;
  3. 严格正向表述与零管道词/零游戏数值腔扫描 (对齐 test_prompt_audit.py 的禁用词正则);
  4. 完整版 / 精简版渲染、0 级民间替代图景、未并入领地边界提示、mod 未知法律平滑回退。

用法: python tools/test_law_institution_guide.py
"""
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import journal  # noqa: E402
import law_guide as LG  # noqa: E402

# 与 tools/test_prompt_audit.py 对齐的禁用词正则
FORBIDDEN = {
    "A 数据管道词/考据腔": re.compile(
        r"以资料为准|以资料为限|以资料给出为准|以资料原文|照抄资料|照录资料|"
        r"资料未给出|资料未写明|资料未保留|以给定资料为限|"
        r"数据缺失的内容|数据缺失时|相应内容简写|简写或略去|"
        r"史料未|见载|档案|册上|客观平实"),
    "B 元指令残留": re.compile(
        r"风格化估算|当地死亡情形|按当地死亡情形|数据未载|档位可查|"
        r"程序端|提示词|提示行"),
    "C 负向措辞": re.compile(
        r"不要|请勿|禁止|避免|切勿|不得|严禁|不可|勿|不另"),
    "D 样本工程词": re.compile(
        r"样本州|人群样本|人物样本|工人样本|受访样本|兵源样本"),
    "E 游戏数值/引擎腔": re.compile(
        r"[+\-−]\d+(?:\.\d+)?%|\bSoL\b|\bPop\b|\bIG\b|modifier|修正值|行政力|权威力|权威消耗|"
        r"扣分|加分|加成|减成|debuff|buff|投入档位|投资池|掉分|得分|宗教分(?![布裂化支])|文化分(?![布裂化支])"),
}

# 游戏官方固有法律名称里本身含「禁止」的 3 个法名豁免 (仅豁免 name 字段本身, 不豁免说明正文)
OFFICIAL_NAME_EXEMPT = {"law_industry_banned", "law_child_labor_forbidden", "law_slavery_banned"}

FAIL = []


def check(cond, msg):
    if not cond:
        FAIL.append(msg)
        print(f"  FAIL  {msg}")
    return cond


def scan_text(where, text):
    if not isinstance(text, str):
        return
    for label, rx in FORBIDDEN.items():
        m = rx.search(text)
        if m:
            check(False, f"[{label}] {where}: 命中「{m.group(0)}」 -> {text}")


def main():
    g = LG.load_guide()
    check(bool(g), "law_institution_guide.json 加载为空")

    print("[1] 152 条法律 100% 覆盖校验")
    cc = json.load(open(os.path.join(ROOT, "data", "constitution_clauses.json"), encoding="utf-8"))
    expected_laws = set(journal.LAW_NAMES.keys()) | set(cc.keys())
    inst_laws = g.get("institution_laws") or {}
    gen_laws = g.get("general_laws") or {}
    covered = set(inst_laws.keys()) | set(gen_laws.keys())
    missing = sorted(expected_laws - covered)
    overlap = sorted(set(inst_laws.keys()) & set(gen_laws.keys()))
    check(not missing, f"缺失法律 ({len(missing)}): {missing[:15]}")
    check(not overlap, f"机构法与非机构法重复 ({len(overlap)}): {overlap}")
    print(f"      已覆盖 {len(covered)} 条法律 (机构法 {len(inst_laws)} + 非机构法 {len(gen_laws)})")

    print("[2] 7 大机构元数据与 0~5 级阶梯校验")
    meta = g.get("institution_meta") or {}
    levels = g.get("institution_levels") or {}
    check(set(LG.INSTITUTION_ORDER) == set(meta.keys()), "institution_meta 键集与 INSTITUTION_ORDER 不符")
    for ik in LG.INSTITUTION_ORDER:
        check(ik in levels, f"institution_levels 缺 {ik}")
        for lv in range(6):
            txt = (levels.get(ik) or {}).get(str(lv), "")
            check(len(txt) >= 18, f"{ik} 等级 {lv} 说明过短: {txt!r}")
        zlaw = (meta.get(ik) or {}).get("default_zero_law")
        check(zlaw in inst_laws and inst_laws[zlaw].get("is_zero") is True,
              f"{ik} 默认 0 级法异常: {zlaw!r}")
    for ov_k, ov_v in (g.get("level_overrides") or {}).items():
        lk, lv_s = ov_k.split(":", 1)
        check(lk in inst_laws, f"level_overrides 引用未知法 {lk}")
        check(lv_s in {"0", "1", "2", "3", "4", "5"}, f"level_overrides 非法等级 {lv_s}")
        check(len(ov_v) >= 20, f"level_overrides[{ov_k}] 过短")

    print("[3] 全量文案正向表述 / 无管道词 / 无游戏数值腔扫描")
    for ik, m in meta.items():
        for fk in ("scope_incorporated", "scope_unincorporated"):
            scan_text(f"meta[{ik}].{fk}", m.get(fk, ""))
    for lk, info in inst_laws.items():
        if lk not in OFFICIAL_NAME_EXEMPT:
            scan_text(f"inst[{lk}].name", info.get("name", ""))
        for fk in ("operator", "mechanism", "compact"):
            scan_text(f"inst[{lk}].{fk}", info.get(fk, ""))
        for idx, anc in enumerate(info.get("scene_anchors") or []):
            scan_text(f"inst[{lk}].anchor[{idx}]", anc)
    for ik, lmap in levels.items():
        for lv_s, txt in lmap.items():
            scan_text(f"levels[{ik}][{lv_s}]", txt)
    for ov_k, txt in (g.get("level_overrides") or {}).items():
        scan_text(f"override[{ov_k}]", txt)
    for lk, info in gen_laws.items():
        if lk not in OFFICIAL_NAME_EXEMPT:
            scan_text(f"gen[{lk}].name", info.get("name", ""))
        for fk in ("compact", "operator", "selection", "mechanism",
                   "grassroots_feel", "court_feel", "justice_feel",
                   "admin_local_desc", "staff_role_label"):
            if info.get(fk):
                scan_text(f"gen[{lk}].{fk}", info.get(fk, ""))
        for idx, anc in enumerate(info.get("scene_anchors") or []):
            scan_text(f"gen[{lk}].anchor[{idx}]", anc)

    print("[4] 渲染逻辑与边界行为校验 (法兰西 1836 实景)")
    fr_laws = [
        "law_monarchy", "law_wealth_voting", "law_cultural_exclusion",
        "law_freedom_of_conscience", "law_appointed_bureaucrats",
        "law_professional_army", "law_professional_navy", "law_national_guard",
        "law_interventionism", "law_protectionism", "law_per_capita_based_taxation",
        "law_peasant_proprietorship", "law_colonial_resettlement",
        "law_dedicated_police", "law_public_schools", "law_no_health_system",
        "law_censorship", "law_no_workers_rights", "law_child_labor_allowed",
        "law_women_own_property", "law_poor_laws", "law_no_migration_controls",
        "law_colonial_slavery", "law_combination_acts",
    ]
    fr_insts = {
        "institution_colonial_affairs": 1,
        "institution_home_affairs": 1,
        "institution_police": 1,
        "institution_schools": 2,
        "institution_social_security": 1,
    }
    cards = LG.render_all_institutions_block(fr_laws, fr_insts, incorporated=True)
    check(len(cards) == 7, f"7 大机构完整块应为 7 行, 实得 {len(cards)}")
    blob = "\n".join(cards)
    check("济贫院" in blob and "选民" in blob, "济贫法缺少济贫院/选民核心机制")
    check("制服巡警" in blob and "定线步巡" in blob, "专职警察缺少制服步巡机制")
    check("市民" in blob and "救灾" in blob, "国民警卫队缺少市民民团与救灾机制")
    check("无卫生系统" in blob and "私人医师" in blob and "街角药铺" in blob,
          "0 级无卫生系统未输出民间替代图景")
    check("无劳动者权利" in blob and "厂主" in blob,
          "0 级无劳动者权利未输出雇主自定图景")
    # 核对无裸「1级/2级」与无「初具雏形」空洞词
    check("初具雏形" not in blob and "有限运转" not in blob, "仍残留旧版通用空洞档位词")

    # 未并入领地边界
    col_cards = LG.render_all_institutions_block(fr_laws, fr_insts, incorporated=False)
    check(len(col_cards) == 8 and "尚未完全并入本土" in col_cards[0],
          "未并入领地未输出顶部正向边界提示")

    # 特例覆写: 秘密警察 5 级 vs 保障自由 5 级
    sp5 = LG.render_institution_card("institution_home_affairs", "law_secret_police", 5)
    gl5 = LG.render_institution_card("institution_home_affairs", "law_guaranteed_liberties", 5)
    check("毛细血管" in sp5 and "人人自危" in sp5, f"秘密警察 5 级特例未生效: {sp5}")
    check("法治屏障" in gl5 and "高度认同" in gl5, f"保障自由 5 级特例未生效: {gl5}")

    # 精简卡 & 非机构法律分组渲染
    econ_lines = LG.render_law_group_lines(fr_laws, ("economy", "trade", "taxation"))
    check(len(econ_lines) == 3, f"经济三法行数异常: {econ_lines}")
    check("经济干预" in econ_lines[0] and "贸易保护" in econ_lines[1] and "人均税制" in econ_lines[2],
          f"经济三法渲染内容异常: {econ_lines}")

    # 未知 mod 法律平滑回退
    mod_note = LG.render_law_note("law_mod_custom_tax", loc={
        "law_mod_custom_tax": "特设盐税法",
        "law_mod_custom_tax_desc": "由盐务官署统一专卖食盐以充国库。",
    })
    check(mod_note == "特设盐税法——由盐务官署统一专卖食盐以充国库", f"mod 回退异常: {mod_note!r}")

    print("[5] 生产链路挂载与动态标题/笔调回归")
    import journal_save as JS  # noqa: E402
    import magazine as MAG  # noqa: E402
    import prompt_engine as PE  # noqa: E402
    # 5a. PM 动力显性化 & 否定态过滤
    pms = JS._pm_names_zh(
        ["pm_fishing_trawlers", "pm_disabled_steam_power", "pm_basic_port"],
        drop_raw=True,
    )
    check(pms == ["风帆拖网渔船", "风帆货运港口"], f"PM 动力显性化/过滤异常: {pms!r}")

    # 5b. 报纸经济/内政/失业/医疗挂载: 仅当年该法律修改时才附带知识库说明, 未修改不冗余铺陈
    sample_raw = json.load(open(os.path.join(ROOT, "output", "法兰西", "data", "raw_1836.json"), encoding="utf-8")) \
        if os.path.exists(os.path.join(ROOT, "output", "法兰西", "data", "raw_1836.json")) else {
            "year": 1836, "player": "法兰西", "capital": "巴黎", "currency": "法郎",
            "active_laws": fr_laws, "laws_enacted": [], "laws_repealed": [],
            "laws_in_progress": [],
            "gdp": 12000000, "pop": 33000000, "sol": 10.5, "literacy": "47.9%",
        }
    unchanged_raw = dict(sample_raw, laws_enacted=[], laws_repealed=[])
    econ_unchanged = journal.render_econ(unchanged_raw)
    check("经济体制：" not in econ_unchanged and "贸易政策：" not in econ_unchanged and "税收制度：" not in econ_unchanged,
          f"报纸经济栏在无修法年份仍输出法律知识库: {econ_unchanged[-300:]!r}")
    changed_econ_raw = dict(sample_raw, laws_enacted=["law_protectionism"], laws_repealed=["law_mercantilism"])
    econ_changed = journal.render_econ(changed_econ_raw)
    check("贸易政策：贸易保护" in econ_changed and "经济体制：" not in econ_changed and "税收制度：" not in econ_changed,
          f"报纸经济栏未仅针对当年修改法律输出说明: {econ_changed[-300:]!r}")
    # 失业/民生: 福利法当年未改时不加知识库卡, 当年改为济贫法时才加
    uni_unchanged = journal.render_unemployed(unchanged_raw)
    check("济贫院" not in uni_unchanged, f"失业栏在无修法年份仍输出济贫法知识库卡: {uni_unchanged[-300:]!r}")
    if unchanged_raw.get("unemployed_interview"):
        uni_changed = journal.render_unemployed(dict(sample_raw, laws_enacted=["law_poor_laws"], laws_repealed=[]))
        check("济贫院" in uni_changed, f"失业栏在当年改施济贫法时未输出知识库卡: {uni_changed[-300:]!r}")
    pol_sample = dict(sample_raw)
    pol_sample["laws_enacted"] = ["law_poor_laws"]
    pol_sample["laws_in_progress"] = [{"law": "law_proportional_taxation", "phase_zh": "审议",
                                       "start_date": "1836.2.1", "replace_law": "law_per_capita_based_taxation"}]
    pol_txt = journal.render_politics(pol_sample)
    check("济贫院" in pol_txt and "统一税率" in pol_txt,
          f"报纸内政栏立法说明缺失: {pol_txt[-300:]!r}")
    dec_txt = MAG._facts_decrees({}, pol_sample)
    check("济贫院" in dec_txt and "统一税率" in dec_txt,
          f"杂志庙堂政令立法说明缺失: {dec_txt!r}")

    # 5c. 杂志《国家的触手》无卫生系统动态引导 & 笔调 (不再提官办医局/诊所)
    svc_data = {
        "year": 1836, "player": "法兰西", "capital": "巴黎",
        "active_laws": fr_laws,
        "magazine": {
            "service": {
                "has_health": False, "has_schools": True,
                "section_titles": {"classroom": "课堂与公署"},
                "sections": {"classroom": "卫生法律：无卫生系统。"},
            }
        },
    }
    sig = PE.extract_magazine_signals("service", "classroom", svc_data, "卫生法律：无卫生系统。")
    brief = PE.compose_magazine_brief("service", "classroom", sig, base_focus=MAG.POOL["service"]["sections"][1]["req"])
    check("基层诊所" not in brief["dynamic_brief"] and "公立学堂与医局" not in brief["voice_guide"],
          f"无卫生系统时仍含诊所/医局引导: {brief!r}")
    check("民间寻医买药" in brief["dynamic_brief"] and "学堂与地方公署" in brief["voice_guide"],
          f"无卫生系统动态引导缺失: {brief!r}")

    # 5d. style.py 1837 年 Tier 3 不再输出「二十世纪」与「1890年」
    import style  # noqa: E402
    st_1837 = style.resolve_newspaper_style(sample_raw)
    check("二十世纪" not in st_1837["voice"], f"1836/1837 报纸文风仍含「二十世纪」: {st_1837['voice']!r}")
    mv_1837 = style.resolve_magazine_voice(sample_raw)
    check("1890年" not in mv_1837 and "1836年" in mv_1837,
          f"1836 杂志基调仍含硬编码 1890年 或缺实际年份: {mv_1837!r}")

    # 5e. 官僚法律 (世袭/任命/选举/军事 + 2 特例) 杂志四维差异化校验
    print("[6] 官僚法律差异化卡片与杂志板块联动")
    bur_cases = [
        ("law_hereditary_bureaucrats", "世袭官僚制", "门第", "aristocrats", "世袭"),
        ("law_appointed_bureaucrats", "任命官僚制", "考选", "bureaucrats", "考铨"),
        ("law_elected_bureaucrats", "选举官僚制", "公举", "shopkeepers", "选票"),
        ("law_military_bureaucrats", "军事官僚", "军官", "officers", "岗哨"),
        ("law_crownland_diets", "王冠领地议会", "领地", "aristocrats", "古宪"),
        ("law_communal_administration", "集体参政", "公社", "clerks", "公议簿"),
    ]
    seen_full = set()
    for lk, zh, kw_op, exp_ptype, kw_anchor in bur_cases:
        full_c = LG.render_bureaucracy_card([lk], mode="full")
        comp_c = LG.render_bureaucracy_card([lk], mode="compact")
        gr_c = LG.render_bureaucracy_card([lk], mode="grassroots")
        ct_c = LG.render_bureaucracy_card([lk], mode="court")
        ju_c = LG.render_bureaucracy_card([lk], mode="justice")
        check(zh in full_c and kw_op in full_c and kw_anchor in full_c,
              f"{lk} full 卡缺关键分化词: {full_c!r}")
        check(zh in comp_c and zh in gr_c and zh in ct_c and zh in ju_c,
              f"{lk} 多视角模式渲染缺失")
        ptypes, rlabel = LG.bureaucracy_staff_profile([lk])
        check(exp_ptype in ptypes and bool(rlabel), f"{lk} 人员抽样配置异常: {ptypes}, {rlabel}")
        ad_desc = LG.bureaucracy_admin_local_desc([lk])
        check(len(ad_desc) >= 12, f"{lk} admin_local_desc 过短: {ad_desc!r}")
        seen_full.add(full_c)
    check(len(seen_full) == 6, "6 条官僚法渲染结果应各不相同")

    # 验证《庙堂与门庭》decrees / household 随官僚法分化
    d_her = dict(sample_raw, active_laws=["law_monarchy", "law_hereditary_bureaucrats"])
    d_mil = dict(sample_raw, active_laws=["law_monarchy", "law_military_bureaucrats"])
    dec_her = MAG._facts_decrees({}, d_her)
    dec_mil = MAG._facts_decrees({}, d_mil)
    hh_her = MAG._facts_household({"elites": []}, d_her)
    hh_mil = MAG._facts_household({"elites": []}, d_mil)
    check("世袭官僚制" in dec_her and "军事官僚" in dec_mil and dec_her != dec_mil,
          "《政令与朝局》未随官僚法分化")
    check("门第族谱" in hh_her and "军装勋章" in hh_mil and hh_her != hh_mil,
          "《大臣之家》未随官僚法分化")

    sig_dec = PE.extract_magazine_signals("court_household", "decrees", d_mil, dec_mil)
    check(sig_dec["has_bureaucracy_card"] is True, "prompt_engine 未识别 has_bureaucracy_card")
    br_dec = PE.compose_magazine_brief("court_household", "decrees", sig_dec)["dynamic_brief"]
    check("官僚体制" in br_dec, f"《政令与朝局》brief 未联动官僚体制: {br_dec}")

    # 6b. 未并入州 compact 卡不灌本土 Lv1 警力单薄; 暴力镇压 enforcer 判定与 admin_lv 分档
    uninc_pol = LG.render_institution_card(
        "institution_police", "law_dedicated_police", 1, incorporated=False, compact=True
    )
    check("警力单薄" not in uninc_pol and "点状驻守" not in uninc_pol and "总督警备或驻军" in uninc_pol,
          f"未并入州 compact 警务卡误灌本土 Lv1 警力单薄: {uninc_pol!r}")
    supp_pol = LG.render_institution_card(
        "institution_police", "law_dedicated_police", 1,
        incorporated=True, compact=True, include_level=False
    )
    check("警力单薄" not in supp_pol and "专职警察部队" in supp_pol,
          f"include_level=False 未隐藏本土 Lv1 警力单薄: {supp_pol!r}")

    import journal_save as JS
    check("专职警队" in JS._suppression_enforcer(["law_dedicated_police"], True),
          "已并入专职警察暴力镇压主体异常")
    check("武装宪兵" in JS._suppression_enforcer(["law_militarized_police"], True),
          "已并入军事化警察暴力镇压主体异常")
    check("秘密警察" in JS._suppression_enforcer(["law_dedicated_police", "law_secret_police"], True),
          "已并入秘密警察协同主体缺失")
    check("防区驻军" in JS._suppression_enforcer(["law_dedicated_police"], False)
          and "专职警队" not in JS._suppression_enforcer(["law_dedicated_police"], False),
          "未并入领地暴力镇压主体误含本土专职警队")

    class _FakeStateCtx:
        def state_object(self, sid):
            return {"incorporation": 0.2, "infrastructure": 30, "infrastructure_usage": 10,
                    "pop_statistics": {"population_lower_strata": 500000, "population_radicals": 250000}}
        def state_zh(self, sid):
            return "镇西城"
        def buildings_index(self, sids):
            return ({1: ["b1"]}, {"b1": "building_government_administration"},
                    {"b1": {"levels": 5, "staffing": 5, "production_methods": []}})

    _fk_ctx = _FakeStateCtx()
    _fk_snap = {
        "country_id": 1, "govt": "专制君主国", "states": [{"id": 1}],
        "active_laws": ["law_military_bureaucrats"],
        "state_decrees": [{
            "state_id": 1, "type": "decree_violent_suppression",
            "name": "暴力镇压", "category": "order",
            "effect": "官府动用军警强力武力弹压动乱，封街搜捕、流血冲突频发，当地平民死伤与死亡率明显攀升",
        }],
        "_admin_cover": {"ratio": 0.1, "band": ("admin_none", "政令不出都门", "国家行政触角几乎不到州县，各地各行其是")},
    }
    _fl_txt = "\n".join(JS.build_state_flavor(
        {}, _fk_ctx, _fk_snap, 1, pops={}, buildings=_fk_ctx.buildings_index([1])
    )["lines"])
    check("行政机构约1处" not in _fl_txt and "颇具规模" in _fl_txt,
          f"build_state_flavor 行政建筑未按 levels 分档: {_fl_txt!r}")
    check("日常民政与税册多所停摆，官署实有人手集中倾注于弹压民变" in _fl_txt,
          f"build_state_flavor 低行政+暴力镇压缺政务/弹压失衡句: {_fl_txt!r}")

    print()
    if FAIL:
        print(f"共 {len(FAIL)} 项失败")
        return 1
    print(f"全部通过 ({len(covered)} 条法律 × 7 机构 0~5 级, 零负向/零管道词/零数值腔)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
