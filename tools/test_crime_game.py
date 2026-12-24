#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""罪案与法网 · 互动侦审小游戏离线回归测试 (tools/test_crime_game.py)

统一契约（无 v1/v2 兼容分支），全部使用自包含合成卷宗，不读取 output/：
1. 编译脱敏、public_brief、ui/brief_rows、线索四变体、缺 variant/template_data 拒绝；
2. 六模板固定行动菜单（不随诡计变化）、额外行动、riders、ransom 时限救援/逾期；
3. 诡计反制矩阵全部 kind 与动态线索变体/交叉核对；
4. 软证据门槛（仅刑讯口供独立支持度为 0）、评分 flags/caps/grade、判词理由与 riders 校验；
5. 字符串 action_ids 单格式校验（对象条目/重复/禁用刑讯/超差役日/非法量刑拒绝）；
6. play_log/transcript、format_player_brief、format_model_transcript、公开记录投影脱敏；
7. render_sections 五板块注入、verify_player_coverage、rewrite_crime_coverage；
8. magazine 玩家驱动事实注入/6 行事实卡/权威要点/系统提示/信号与动态要旨；
9. 五种 solve_tier 结局、杂志标记块幂等、generate/reset 端到端持久化（临时目录 mock）；
10. 自动抽池开关（crime_game_enabled）与非暴力/正向措辞自检。
"""

import base64
import copy
import json
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import crime_game as CG
import htmlview
import journal
import journal_save as JS
import magazine
import prompt_engine

PASS = 0
FAIL = 0


def check(cond, msg):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"[PASS] {msg}")
    else:
        FAIL += 1
        print(f"[FAIL] {msg}")


_TEMPLATE_DATA_SAMPLE = {
    "death_window": "戌时前后",
    "cause": "钝器击伤",
    "weapon_class": "棍棒",
    "body_scene": "床前血泊",
    "origin_or_entry": "后巷侧门",
    "trace_kind": "泥泞足印",
    "loot_desc": "银两与绸布",
    "fence_place": "城隍庙后暗摊",
    "watch_kind": "更夫巡夜",
    "document_kind": "田契借据",
    "forgery_flaw": "印泥色泽浮于纸面",
    "money_trail": "钱庄汇兑流水",
    "registry": "县衙户房底册",
    "cargo_kind": "私盐两包",
    "route": "运河码头至西仓",
    "checkpoint_kind": "水陆关卡",
    "manifest_diff": "舱单少报三担",
    "leaflet_kind": "揭帖传单",
    "safehouse": "城南废祠",
    "faction": "结社死党",
    "political_demand": "释放被捕同人",
    "ransom_amount": "赎银八十两",
    "drop_point": "城外石桥下",
    "contact_channel": "匿名书信",
    "captive_sites": "西郊废弃砖窑",
    "note_style": "左利手歪斜字迹",
}


def _base_case():
    return {
        "case_id": "case_1",
        "case": {
            "crime_type": "murder",
            "crime_zh": "凶杀",
            "subtype": None,
            "variant": "homicide",
            "variant_label": "凶杀命案",
            "template_data": dict(_TEMPLATE_DATA_SAMPLE),
            "fatal": True,
            "has_corpse": True,
            "nonviolent": False,
            "place": "京师",
            "hub_label": "城邑",
            "state_id": 1,
            "state_zh": "直隶",
            "scene": "受害者家中",
            "bzh": "大学",
            "case_head": "一桩凶杀案。案发地：京师；案发现场为受害者家中。",
            "motive": "economic",
            "motive_text": "经济落差引起私怨",
            "mov_line": "",
            "ransom_line": "",
            "nv_note": "",
            "flavor": ["案发时节：秋（8月，入夜）。"],
            "role_extra": [],
            "season": "秋",
            "month": 8,
            "time": "入夜",
            "industry": "农牧业",
        },
        "people": {
            "victim": {
                "name": "张三", "role_body": "张三，汉儒教劳工，居住在直隶。",
                "pop_min": {"type": "laborers", "workforce": 100, "weekly_budget": [10.0]},
                "good_key": "tobacco", "good_name": "烟草",
                "evidence": "烟斗", "place": "烟铺", "class_key": "lower_class", "acc_rank": 0,
            },
            "witness": {
                "name": "李四", "role_body": "李四，汉儒教文员，居住在直隶。",
                "pop_min": {"type": "clerks", "workforce": 100, "weekly_budget": [20.0]},
                "good_key": "clothes", "good_name": "衣物",
                "evidence": "衣角纤维", "place": "布庄", "class_key": "middle_class", "acc_rank": 0,
            },
            "suspects": [
                {
                    "id": "s0", "is_culprit": False, "name": "王五",
                    "text_body": "汉儒教商人，居住在直隶。",
                    "role_body": "王五，汉儒教商人，居住在直隶。",
                    "pop_min": {"type": "shopkeepers", "workforce": 100, "weekly_budget": [30.0]},
                    "job_zh": "店主", "culture_zh": "汉", "religion_zh": "儒教",
                    "state_zh": "直隶", "class_key": "middle_class", "acc_rank": 0,
                    "is_slave": False, "literacy_tier": "粗通文字", "literacy": 35.0,
                    "good_key": "tea", "good_name": "茶叶", "evidence": "茶包", "place": "茶馆",
                    "tool_hint": "店主出身，行迹常与秤锤、货账等物相伴。", "tool_items": ["秤锤", "货账"],
                },
                {
                    "id": "s1", "is_culprit": True, "name": "赵六",
                    "text_body": "客家儒教农民，居住在江西。",
                    "role_body": "赵六，客家儒教农民，居住在江西。",
                    "pop_min": {"type": "farmers", "workforce": 100, "weekly_budget": [15.0]},
                    "job_zh": "农民", "culture_zh": "客家", "religion_zh": "儒教",
                    "state_zh": "江西", "class_key": "lower_class", "acc_rank": 1,
                    "is_slave": False, "literacy_tier": "目不识丁", "literacy": 12.0,
                    "good_key": "wood", "good_name": "木材", "evidence": "柴担与木屑", "place": "柴市",
                    "tool_hint": "农民出身，行迹常与镰刀、绳索等物相伴。", "tool_items": ["镰刀", "绳索"],
                },
                {
                    "id": "s2", "is_culprit": False, "name": "钱七",
                    "text_body": "满儒教军官，居住在直隶。",
                    "role_body": "钱七，满儒教军官，居住在直隶。",
                    "pop_min": {"type": "officers", "workforce": 100, "weekly_budget": [80.0]},
                    "job_zh": "军官", "culture_zh": "满", "religion_zh": "儒教",
                    "state_zh": "直隶", "class_key": "middle_class", "acc_rank": 0,
                    "is_slave": False, "literacy_tier": "识字明理", "literacy": 60.0,
                    "good_key": "liquor", "good_name": "烈酒", "evidence": "酒瓶", "place": "酒肆",
                    "tool_hint": "军官出身，行迹常与佩剑、令旗等物相伴。", "tool_items": ["佩剑", "令旗"],
                },
            ],
        },
        "evidence": {"scene_phys": "大学消耗纸张。", "forensics": True,
                     "rel_top_good_key": "wood", "rel_top_good_name": "木材"},
        "trick": {
            "key": "destroy_evidence", "name": "毁灭证据", "min_tier": "目不识丁",
            "desc": "毁灭证据：物证缺失，现场勘验受阻。",
            "keywords": ["毁灭证据"], "base_solve_delta": -25, "base_severity_delta": 0,
            "tier": "目不识丁", "literacy": 12.0, "turmoil_band": 0, "turmoil_pct": 2.0,
            "police_level": 1,
        },
        "police": {
            "policing_law": "law_dedicated_police", "internal_law": "law_no_home_affairs",
            "police_level": 2, "home_level": 0, "police_lv_zh": "初具雏形", "home_lv_zh": "尚未设立",
            "police_card": "警务法律：专职警察部队。", "home_card": "内务法律：无内务机构。",
            "bureaucracy_card": "", "has_railway": False, "torture_allowed": True,
        },
        "penal": {
            "framework": "以死刑/身体刑为主",
            "framework_dict": {"dominant": "death_corporal", "secondary": None,
                               "death_available": True, "basis": "独裁制"},
            "basis": "独裁制", "death_available": True, "dominant": "death_corporal",
            "secondary": None, "laws": ["law_autocracy", "law_dedicated_police"],
            "fine_monthly": 0.5, "unit": "两", "rate": 1.0,
            "slavery_active": False, "slavery_sentence": None,
        },
        "reference": {"severity": 80, "verdict_tier": "harsh"},
        "impact": {"state_line": "案发州：直隶；动乱度：太平。", "nat_line": "",
                   "nat_mov_line": "", "state_mov_line": "", "slogan_line": "",
                   "turmoil_band": 0, "turmoil_pct": 2.0, "state_zh": "直隶"},
    }


def _sample_bundle():
    cases = []
    for i, (variant, ctype, czh) in enumerate((
        ("homicide", "murder", "凶杀"),
        ("scene_trace", "theft", "盗窃"),
        ("document", "forgery", "伪造文书"),
        ("port_trade", "smuggling", "走私"),
        ("ransom", "kidnapping", "绑架"),
    ), 1):
        c = copy.deepcopy(_base_case())
        c["case_id"] = f"case_{i}"
        c["case"]["variant"] = variant
        c["case"]["crime_type"] = ctype
        c["case"]["crime_zh"] = czh
        c["case"]["fatal"] = ctype == "murder"
        c["case"]["has_corpse"] = ctype == "murder"
        c["case"]["nonviolent"] = ctype in ("theft", "forgery", "smuggling")
        if ctype == "kidnapping":
            c["case"]["ransom_line"] = "绑匪索银八十两，限期二日交付。"
        cases.append(c)
    return {
        "version": JS.CRIME_GAME_BUNDLE_VERSION,
        "year": 1845,
        "player": "大清",
        "country_id": "1",
        "cases": cases,
    }


def _mock_data_for(case_dict, sections, outcome, play_log=None):
    crime = {
        "sections": sections,
        "crime_type": (case_dict.get("case") or {}).get("crime_type"),
        "fatal": bool((case_dict.get("case") or {}).get("fatal")),
        "outcome": outcome,
        "play_log": play_log,
    }
    if play_log is not None:
        crime["verdict"] = play_log.get("verdict")
    return {
        "year": 1845, "player": "大清", "player_tag": "CHI", "capital": "北京",
        "govt": "君主专制", "govt_zh": "君主专制", "govt_key": "gov_monarchy",
        "govt_law": "law_autocracy", "dop_law": "law_autocracy",
        "tech_keys": ["rationalism"], "religion": "confucian",
        "primary_cultures": ["汉"], "currency": "两", "date": "1845.7.8",
        "active_laws": ["law_autocracy", "law_dedicated_police"],
        "magazine": {"crime": crime},
    }


def _raises_value_error(fn, *args, **kwargs):
    try:
        fn(*args, **kwargs)
    except ValueError:
        return True
    return False


def test_core_gameplay():
    from crime_game import _TEMPLATE_SPECS

    bundle = _sample_bundle()
    compiled = CG.compile_bundle(bundle)
    check(compiled is not None and len(compiled["cases"]) == 5,
          "自包含 5 案卷宗包编译成功")
    types = {c["case"]["crime_type"] for c in bundle["cases"]}
    check(len(types) >= 4, f"同年多案类型多样（5 案含 {len(types)} 种案型）")

    c0 = copy.deepcopy(bundle["cases"][0])
    cc0 = compiled["cases"][0]
    check(len(cc0["suspects"]) == 3, "每案含 3 名嫌疑对象")
    check(all("is_culprit" not in s for s in cc0["suspects"]),
          "前端嫌疑对象列表不含 is_culprit 明文")
    truth = json.loads(base64.b64decode(cc0["truth_b64"]).decode("utf-8"))
    culprit = next(s for s in c0["people"]["suspects"] if s["is_culprit"])
    decoy = next(s for s in c0["people"]["suspects"] if not s["is_culprit"])
    cid, did = culprit["id"], decoy["id"]
    check(truth["culprit_id"] == cid, "base64 真相块与真嫌疑人一致")
    check(all(s["id"] in cc0["sentencing"] for s in cc0["suspects"]),
          "每位嫌疑对象均已预计算量刑菜单")
    check("engine_ref" not in json.dumps(cc0, ensure_ascii=False)
          and "engine_ref" not in truth,
          "编译产物与 truth_b64 均不含旧 engine_ref 字段")

    # 旧 v1 卷宗（缺 variant / template_data）统一拒绝
    v1_case = copy.deepcopy(c0)
    del v1_case["case"]["variant"]
    v1_case["case"]["crime_type"] = "theft"
    check(_raises_value_error(CG.compile_case, v1_case)
          and _raises_value_error(CG.adjudicate, v1_case, ["inspect_scene"], cid, {}),
          "缺 variant 的旧 v1 卷宗在编译与裁决时直接抛 ValueError")
    v1_case2 = copy.deepcopy(c0)
    del v1_case2["case"]["template_data"]
    check(_raises_value_error(CG.compile_case, v1_case2),
          "缺 template_data 的卷宗在编译时抛 ValueError")

    # 五种核心结局
    oc1, _tr1, pl1, aid1 = CG.adjudicate(
        c0, ["inspect_scene", "interview_witness", f"alibi:{cid}"],
        cid, {"guilty": True, "tier": "harsh", "severity": 72, "reasons": ["证据确凿", "依律常例"]},
    )
    check(oc1["solve_tier"] == "convicted" and oc1["miscarriage"] is None and bool(oc1["sentence"]),
          f"真凶有罪映射正确: {oc1.get('sentence')}")
    check("solve_score" not in oc1 and "player_driven" not in oc1 and "template_id" not in oc1,
          "outcome 不含旧 solve_score/player_driven/template_id 冗余键")
    secs1 = CG.render_sections(c0, oc1, pl1, accused_id=aid1)
    check(set(secs1.keys()) == {"case", "victim", "perpetrator", "justice", "impact"},
          "render_sections 产出全部 5 板块")
    check("侦办经过：" in secs1["justice"] and "庭审经过：" in secs1["justice"],
          "justice 板块含侦办与庭审经过")
    check(oc1["sentence"] in secs1["justice"] and oc1["sentence"] in secs1["impact"],
          "判词在 justice 与 impact 板块一致")

    oc2, _t2, _p2, _a2 = CG.adjudicate(
        c0, ["inspect_scene"], cid, {"guilty": False, "reasons": ["疑罪从轻"]},
    )
    check(oc2["solve_tier"] == "acquitted" and oc2["miscarriage"] is None,
          "真凶无罪映射为 acquitted（非蒙冤）")

    oc3, _t3, pl3, aid3 = CG.adjudicate(
        c0, ["inspect_scene", f"canvass:{did}"], did,
        {"guilty": True, "tier": "standard", "severity": 50, "reasons": ["以儆效尤"]},
    )
    check(oc3["solve_tier"] == "convicted" and oc3["miscarriage"] == "wrongful"
          and oc3["culprit_name"] == culprit["name"],
          f"陪绑者有罪映射为 wrongful，真凶={oc3.get('culprit_name')}")
    secs3 = CG.render_sections(c0, oc3, pl3, accused_id=aid3)
    check("四角色身份固定" in secs3["case"] and f"【真凶】{culprit['name']}" in secs3["case"]
          and f"【犯罪嫌疑人】{decoy['name']}" in secs3["case"],
          "错判时角色表自动切换为四角色（陪绑者为嫌疑人、真凶单列）")
    check(f"缉拿：{culprit['name']}（实为真凶" in CG.format_model_transcript(pl1)
          and "实非真凶" in CG.format_model_transcript(pl3),
          "实录缉拿段区分实为真凶与实非真凶")

    oc4, _t4, _p4, _a4 = CG.adjudicate(
        c0, ["inspect_scene"], did, {"guilty": False, "reasons": ["疑罪从轻"]},
    )
    check(oc4["solve_tier"] == "acquitted" and oc4["miscarriage"] == "framed"
          and oc4["culprit_name"] == culprit["name"],
          "陪绑者无罪映射为 framed 蒙冤开释")

    oc5, _t5, pl5, aid5 = CG.adjudicate(c0, ["inspect_scene"], None, {})
    check(oc5["solve_tier"] == "unsolved" and aid5 is None, "存疑结案映射为 unsolved")
    check("审理：未移送公审，悬案收束" in CG.format_model_transcript(pl5),
          "悬案实录审理段正确")

    # 1) compile 脱敏 / public_brief / ui / 线索四变体
    check("本期罪案特稿" not in cc0["summary"]["public_brief"]
          and "按非暴力性质写" not in cc0["summary"]["public_brief"]
          and bool(cc0["summary"]["public_brief"]),
          f"public_brief 干净: {cc0['summary']['public_brief']}")
    check(all("target" not in a for a in cc0["actions"]), "所有行动定义无 target 键")
    check(bool(cc0["ui"]["action_groups"]) and len(cc0["ui"]["brief_rows"]) == 4,
          "ui.action_groups 与 4 行 brief_rows 完整")
    check(all(set(cl["variants"].keys()) == {"default", "countered", "crossed", "crossed_countered"}
              for cl in cc0["clues"].values()),
          "全部线索含 default/countered/crossed/crossed_countered 四变体")
    raw_cc = json.dumps(cc0, ensure_ascii=False)
    check(not any(w in raw_cc for w in ("is_culprit", "engine_ref", "本期罪案特稿", "按非暴力性质写")),
          "编译产物无内部真相字段与提示词残留")
    check("engine_ref" not in truth and "is_culprit" not in truth,
          "truth_b64 仅含混淆真相且无内部键")

    # 动机清理保留真实政治动机句
    c_pol_mot = copy.deepcopy(c0)
    c_pol_mot["case"]["motive_text"] = "政治动机：刺客意欲动摇当局威信。本期罪案特稿："
    check(CG._clean_motive_text(c_pol_mot) == "政治动机：刺客意欲动摇当局威信。",
          "_clean_motive_text 保留真实「政治动机」句并剔除题头前缀")

    # 2) 六模板额外行动 / riders / 编译
    for variant, spec in _TEMPLATE_SPECS.items():
        cv = copy.deepcopy(c0)
        cv["case"]["variant"] = variant
        comp = CG.compile_case(cv)
        aids = {a["id"] for a in comp["actions"]}
        extra_ids = [ex["id"] for ex in spec["extras"]]
        check(all(i in aids for i in extra_ids) and comp["variant"] == variant,
              f"模板 {variant} 编译含全部额外行动 {extra_ids}")
        check(comp["ui"]["riders"] == list(spec["riders"])
              and (bool(comp["ui"]["judge_panel"]) == bool(spec["riders"])),
              f"模板 {variant} riders/judge_panel 与规格一致")
        ok_obs = all(CG._observation(cv, aid) for aid in extra_ids)
        check(ok_obs, f"模板 {variant} 全部额外行动可产出观察")

    # 3) 固定行动菜单不随诡计变化
    menu_sets = []
    for tkey in ("destroy_evidence", "frame_report", "silence_witness", "bells_alibi"):
        ct = copy.deepcopy(c0)
        ct["trick"] = {"key": tkey, "name": "诡计测试"}
        menu_sets.append([a["id"] for a in CG._available_actions_for_case(ct)])
    check(all(ms == menu_sets[0] for ms in menu_sets),
          "行动菜单由模板/制度决定，不随诡计开关变化")

    # 4) 诡计反制矩阵
    def trick_case(key, forensics=None, railway=None, name="诡计"):
        ct = copy.deepcopy(c0)
        ct["trick"] = {"key": key, "name": name}
        if forensics is not None:
            ct["evidence"]["forensics"] = bool(forensics)
        if railway is not None:
            ct["police"]["has_railway"] = bool(railway)
        return ct

    c_ev = trick_case("destroy_evidence", forensics=True)
    te_ev0 = CG._trick_eval(c_ev, ["inspect_scene"])
    te_ev1 = CG._trick_eval(c_ev, ["inspect_scene", "forensics"])
    check(te_ev0["kind"] == "evidence" and te_ev0["active"] and not te_ev0["countered"],
          "evidence 诡计未化验时得逞")
    check(te_ev1["countered"] and te_ev1["failed_step"] == 2
          and te_ev1["countered_by"] == ["forensics"],
          f"evidence 诡计被 forensics 反制 (step={te_ev1['failed_step']})")
    c_ev_nf = trick_case("destroy_evidence", forensics=False)
    check(CG._trick_eval(c_ev_nf, ["re_inspect"])["countered"]
          and not CG._trick_eval(c_ev_nf, ["forensics"])["countered"],
          "无化验制度时 evidence 诡计须 re_inspect 反制")
    check(CG._trick_eval(trick_case("bribe_clerks"), ["audit_yamen"])["countered"],
          "audit 诡计被 audit_yamen 反制")
    check(CG._trick_eval(trick_case("frame_report"), ["trace_tip"])["countered"],
          "tip 诡计被 trace_tip 反制")
    frame_decoy = CG._find_frame_decoy_id(c0)
    check(bool(frame_decoy) and CG._trick_eval(
        trick_case("frame_report"),
        [f"canvass:{frame_decoy}", f"alibi:{frame_decoy}"]
    )["countered"], "tip 诡计也可由查访+核查被嫁祸者反制")
    check(CG._trick_eval(trick_case("disguise"),
                         ["interview_witness", f"canvass:{cid}"])["countered"]
          and not CG._trick_eval(trick_case("disguise"),
                                 ["interview_witness"])["countered"],
          "disguise 诡计须询问证人+查访真凶同时满足")
    check(CG._trick_eval(trick_case("bells_alibi"),
                         [f"alibi:{cid}", f"canvass:{cid}"])["countered"],
          "bells_alibi 诡计被真凶查访+在场核查反制")
    c_tr = trick_case("train_alibi", railway=True)
    check(CG._trick_eval(c_tr, [f"alibi:{cid}", "check_railway"])["countered"],
          "train_alibi 诡计在有铁路时被查车站+在场核查反制")
    c_train_nr = trick_case("train_alibi", railway=False)
    check(not CG._trick_eval(c_train_nr, [f"alibi:{cid}", "check_railway"])["countered"],
          "无铁路制度时 train_alibi 不被误判反制")
    c_sil = trick_case("silence_witness")
    check(CG._trick_eval(c_sil, ["protect_witness"])["countered"],
          "silence_witness 首日保护证人可反制")
    check(CG._trick_eval(c_sil, ["inspect_scene", "interview_witness", "audit_yamen",
                                 "protect_witness"])["countered"] is False,
          "silence_witness 超过 2 日再保护证人未能反制")
    te_gen = CG._trick_eval(trick_case("mystery_trick"), ["forensics"])
    check(te_gen["kind"] == "generic" and te_gen["countered"],
          "generic 诡计被物证行动反制")
    te_none = CG._trick_eval(copy.deepcopy({k: v for k, v in c0.items() if k != "trick"}), [])
    check(te_none["kind"] == "none" and te_none["active"] is False and te_none["countered"],
          "无诡计案件返回 none/active=False")

    # 5) 动态线索变体
    obs_al0 = CG._observation(c0, f"alibi:{cid}", prefix_actions=[f"alibi:{cid}"])
    obs_al1 = CG._observation(c0, f"alibi:{cid}", prefix_actions=[f"alibi:{cid}"],
                              force_crossed=True)
    check(obs_al0["status"] == "待印证" and obs_al1["status"] == "已核实"
          and obs_al0["text"] != obs_al1["text"],
          "真凶 alibi 线索随交叉核对由待印证升为已核实")

    # 6) 软证据门槛（普通 dict 明细）
    c_sup = copy.deepcopy(c0)
    c_sup["case"]["variant"] = "homicide"
    c_sup["police"]["torture_allowed"] = True
    single_max = 0.0
    for a in CG._available_actions_for_case(c_sup):
        if int(a["cost"]) > CG._compute_max_days(c_sup):
            continue
        single_max = max(single_max, float(CG.support_for_suspect(c_sup, [a["id"]], cid)["score"]))
    check(single_max < 2.0, f"任意单行动支持度均低于门槛 2.0 (max={single_max})")
    path_ok = ["interview_witness", f"canvass:{cid}", f"alibi:{cid}"]
    sup_ok = CG.support_for_suspect(c_sup, path_ok, cid)
    unit_keys = [u["key"] for u in sup_ok.get("units", [])]
    check(isinstance(sup_ok, dict) and sup_ok["score"] >= 2.0
          and "witness" in unit_keys and "alibi" in unit_keys,
          f"组合行动支持度达门槛 (score={sup_ok['score']}, units={unit_keys})")
    sup_t = CG.support_for_suspect(c_sup, [f"torture:{cid}"], cid)
    check(sup_t["score"] == 0.0 and sup_t["confession_only"] is True
          and sup_t["independent_score"] == 0.0,
          "仅刑讯口供独立支持度为 0 且标记 confession_only")
    sup_t2 = CG.support_for_suspect(
        c_sup, [f"torture:{cid}", "interview_witness", f"canvass:{cid}"], cid)
    check(sup_t2["score"] >= 2.0 and sup_t2["confession_only"] is False,
          "刑讯配合独立实证时可将支持度补到门槛且非仅口供")

    # 7) 评分 / flags / caps / grade / 判词理由 / riders
    oc_wrong, _tw, _plw, _aw = CG.adjudicate(
        c_sup, ["inspect_scene"], did,
        {"guilty": True, "tier": "standard", "severity": 50, "reasons": ["依律常例"]},
    )
    ev_wrong = oc_wrong["evaluation"]
    check("wrongful_conviction" in ev_wrong["flags"]
          and ev_wrong["score"] <= 45 and ev_wrong["grade"] == "丁",
          f"错判封顶 45/丁 (score={ev_wrong['score']}, grade={ev_wrong['grade']})")
    oc_conf, _tc, _plc, _ac = CG.adjudicate(
        c_sup, ["inspect_scene", f"torture:{cid}"], cid,
        {"guilty": True, "tier": "standard", "severity": 50, "reasons": ["依律常例"]},
    )
    ev_conf = oc_conf["evaluation"]
    check("torture_used" in ev_conf["flags"] and "insufficient_evidence" in ev_conf["flags"]
          and ev_conf["score"] <= 40 and ev_conf["breakdown"]["conduct"] == 5,
          f"仅口供+刑讯封顶 40 且 conduct 扣减 (score={ev_conf['score']})")
    oc_ins, _ti, _pli, _ai = CG.adjudicate(
        c_sup, ["inspect_scene"], cid,
        {"guilty": True, "tier": "standard", "severity": 50,
         "reasons": ["证据确凿", "依律常例"]},
    )
    ev_ins = oc_ins["evaluation"]
    check("insufficient_evidence" in ev_ins["flags"] and ev_ins["score"] <= 69
          and oc_ins["evidence_sufficient"] is False,
          f"证据不足封顶 69 且标 insufficient (score={ev_ins['score']})")
    check(oc_ins["verdict_reasons"] == ["依律常例"]
          and "证据确凿" not in oc_ins["verdict_reasons"]
          and ev_ins["breakdown"]["reasons"] == 2,
          f"未达门槛时「证据确凿」不计入有效判词理由 (reasons={oc_ins['verdict_reasons']})")
    oc_ok, _to, pl_ok, aid_ok = CG.adjudicate(
        c_sup, ["inspect_scene", "interview_witness", f"canvass:{cid}",
                f"alibi:{cid}"], cid,
        {"guilty": True, "tier": "standard", "severity": 50,
         "reasons": ["依律常例", "证据确凿"], "riders": ["公开审理"]},
    )
    ev_ok = oc_ok["evaluation"]
    check(ev_ok["flags"] == [] and ev_ok["score"] >= 70
          and ev_ok["grade"] in ("甲", "乙")
          and ev_ok["breakdown"]["reasons"] == 5
          and "证据确凿" in oc_ok["verdict_reasons"],
          f"完整侦办无扣分 flag 且高分 (score={ev_ok['score']}, grade={ev_ok['grade']})")
    check(oc_ok["riders"] == ["公开审理"] and pl_ok["riders"] == ["公开审理"],
          "合法 riders 写入 outcome 与 play_log")
    check(_raises_value_error(
        CG.adjudicate, c_sup, ["inspect_scene"], cid,
        {"guilty": True, "tier": "standard", "severity": 50,
         "reasons": ["依律常例"], "riders": ["不存在的裁量项"]}),
        "非法 riders 被服务端拒绝")
    check(any(t["label"] == "案涉政治" and t["disabled"] and t["disabled_reason"]
              for t in cc0["reason_tags"]),
          "compile 输出 disabled 判词理由与原因")
    oc_dis, _td, _pld, _ad = CG.adjudicate(
        c_sup, ["inspect_scene", "interview_witness", f"canvass:{cid}",
                f"alibi:{cid}"], cid,
        {"guilty": True, "tier": "standard", "severity": 50,
         "reasons": ["案涉政治", "依律常例"]},
    )
    check(oc_dis["verdict_reasons"] == ["依律常例"]
          and oc_dis["evaluation"]["breakdown"]["reasons"] == 2,
          "禁用判词理由被剔除并影响理由分")

    # 8) ransom 模板时限救援/逾期
    c_ran = copy.deepcopy(c0)
    c_ran["case"]["variant"] = "ransom"
    c_ran["case"]["template_data"] = {"deadline_days": 2}
    cc_ran = CG.compile_case(c_ran)
    check(cc_ran["ui"]["deadline"] and cc_ran["ui"]["deadline"]["days"] == 2,
          "ransom compile 输出 deadline days=2")
    oc_resc, _tr, _pr, _ar = CG.adjudicate(
        c_ran, ["inspect_scene", "interview_witness", "audit_yamen"], None, {})
    check(oc_resc["rescued"] is True and oc_resc["deadline_missed"] is False,
          "ransom 时限内结案 rescued=True")
    oc_miss, _tm, _pm, _am = CG.adjudicate(
        c_ran, ["inspect_scene", "interview_witness", "audit_yamen", "trace_tip"], None, {})
    check(oc_miss["deadline_missed"] is True and oc_miss["rescued"] is False,
          "ransom 超时限 deadline_missed=True")

    # 9) play_log 单格式 / 公开记录投影
    check("version" not in pl_ok and "legacy_reconstructed" not in pl_ok
          and len(pl_ok.get("transcript") or []) == 4
          and pl_ok["actions"] == ["inspect_scene", "interview_witness", f"canvass:{cid}", f"alibi:{cid}"]
          and all(isinstance(x, str) for x in pl_ok["actions"]),
          "adjudicate 产出统一字符串 actions 与 transcript（无版本标记）")
    check(_raises_value_error(
        CG.adjudicate, c_sup, [{"seq": 1, "action_id": "inspect_scene"}], cid, {}),
        "对象形式 action 条目被服务端拒绝（仅接受字符串 id）")

    brief_txt = CG.format_player_brief(oc_ok, pl_ok)
    check(brief_txt.startswith("【侦办与审理简报】")
          and "本局评价" in brief_txt and ev_ok["grade"] in brief_txt
          and not any(w in brief_txt for w in ("points_to", "actual_culprit",
                                               "false_confession", "is_culprit")),
          "玩家简报含评价且无内部字段")
    model_txt = CG.format_model_transcript(pl_ok)
    check("【玩家侦办与审理实录】" in model_txt and "缉拿：" in model_txt
          and "审理：" in model_txt and "办案评价" not in model_txt
          and f"线索指向{culprit['name']}" in model_txt,
          "模型实录含侦办/缉拿/审理与指向人名且无需卷宗参数")

    rec = {
        "case_id": c_sup["case_id"],
        "title": "测试增刊",
        "crime_zh": "凶杀",
        "outcome": oc_ok,
        "play_log": pl_ok,
        "model_block": "SECRET_MODEL_BLOCK",
        "player_model_block": "SECRET_PLAYER_BLOCK",
        "attempts": 2,
        "best_grade": ev_ok["grade"],
        "created_at": "2026-12-24 00:00",
        "public_brief": brief_txt,
    }
    pub = CG.public_record(rec)
    pub_raw = json.dumps(pub, ensure_ascii=False)
    check("model_block" not in pub and "player_model_block" not in pub
          and "SECRET_" not in pub_raw,
          "public_record 去除模型内部材料")
    check("evaluation" not in pub
          and pub.get("outcome", {}).get("evaluation") == oc_ok["evaluation"]
          and pub.get("attempts") == 2 and pub.get("best_grade") == ev_ok["grade"],
          "public_record 评价统一由 outcome.evaluation 承载且保留 best_grade/attempts")
    check("version" not in pub["play_log"] and "legacy_reconstructed" not in pub["play_log"]
          and all(set(st.keys()) == {"seq", "day_before", "day_cost", "day_after",
                                     "action_id", "action", "group", "clue"}
                  for st in pub["play_log"]["transcript"])
          and all(set(st["clue"].keys()) == {"title", "tag", "status", "summary", "text"}
                  for st in pub["play_log"]["transcript"]),
          "公开 play_log transcript 无 version/target/points_to/misleading 等内部键")
    pub_bundle = CG.publicize_records({c_sup["case_id"]: rec})
    check("SECRET_" not in json.dumps(pub_bundle, ensure_ascii=False)
          and "records" not in pub_bundle
          and pub_bundle[c_sup["case_id"]]["best_grade"] == ev_ok["grade"],
          "publicize_records 直接投影 {cid: rec} 映射且保留评价")

    # 10) render_sections / verify_player_coverage / rewrite_crime_coverage
    secs = CG.render_sections(c_sup, oc_ok, pl_ok, accused_id=aid_ok)
    check(all("【玩家侦办与审理实录】" in secs[k]
              for k in ("case", "victim", "perpetrator", "justice", "impact")),
          "render_sections 五板块均注入玩家实录 marker")
    cov_ok = CG.verify_player_coverage("\n".join(secs.values()), pl_ok)
    check(cov_ok["ok"] and cov_ok["checked"] > 0,
          f"五板块素材覆盖全部玩家锚点 (checked={cov_ok['checked']})")
    cov_bad = CG.verify_player_coverage("空文本", pl_ok)
    check(not cov_bad["ok"] and bool(cov_bad["missing"]),
          "空文本覆盖校验报缺失")

    mock_data = _mock_data_for(c_sup, secs, oc_ok, pl_ok)
    orig_call = journal.call_deepseek
    captured = []

    def _fake_rewrite(msgs, cfg):
        captured.append(msgs)
        return ("### 案件卷宗\n\n补写：赵六经查访归案，判处杖刑。")

    article_head = (
        "## 增刊·公堂悬案录\n\n"
        "### 案件卷宗\n\n原开篇正文。\n\n"
        "### 受害者与证人\n\n原证人正文。\n\n"
        "### 嫌疑人与动机\n\n原嫌疑人正文。\n\n"
        "### 法网与衙门\n\n原司法正文。\n\n"
        "### 判决之后\n\n原余波正文。\n"
    )
    try:
        journal.call_deepseek = _fake_rewrite
        rev = magazine.rewrite_crime_coverage(
            mock_data, {"max_tokens": 2000}, article_key="crime",
            article_md=article_head,
            coverage={"ok": False, "missing": ["行动1：勘验现场（关键词：勘验/现场）"],
                      "checked": 1},
            play_log=pl_ok,
        )
    finally:
        journal.call_deepseek = orig_call
    check(rev.startswith("## 增刊·公堂悬案录")
          and rev.count("### ") >= 5
          and "### 受害者与证人" in rev and "### 判决之后" in rev,
          "rewrite_crime_coverage 保留篇名与原有 5 板块标题")
    check("凶手" not in rev and "嫌疑人" in rev,
          "rewrite_crime_coverage 输出将「凶手」统一为「嫌疑人」")
    prompt_blob = "\n".join(m["content"] for m in captured[0]) if captured else ""
    check("【玩家侦办与审理实录】" in prompt_blob
          and "行动1：勘验现场" in prompt_blob and "办案锚点" in prompt_blob,
          "rewrite 提示词含实录材料与缺失锚点")
    try:
        journal.call_deepseek = lambda msgs, cfg: "修订后的完整正文，补入各板块。"
        rev_title = magazine.rewrite_crime_coverage(
            mock_data, {}, article_key="crime", article_md=article_head,
            coverage={"ok": False, "missing": ["判词：杖刑"]}, play_log=pl_ok,
        )
    finally:
        journal.call_deepseek = orig_call
    check(rev_title.startswith("## 增刊·公堂悬案录")
          and "修订后的完整正文" in rev_title,
          "模型未回传篇名时 rewrite 自动补全原标题")
    try:
        journal.call_deepseek = lambda msgs, cfg: (_ for _ in ()).throw(RuntimeError("boom"))
        rev_err = magazine.rewrite_crime_coverage(
            mock_data, {}, article_key="crime", article_md=article_head,
            coverage={"ok": False, "missing": ["判词：杖刑"]}, play_log=pl_ok,
        )
    finally:
        journal.call_deepseek = orig_call
    check(rev_err == article_head, "rewrite 调用异常时回退原文")

    # 11) magazine 玩家驱动写作链路
    check(magazine._crime_player_driven(mock_data, "crime") is True,
          "_crime_player_driven 以 play_log 为唯一判据")
    facts_case = magazine.render_facts("crime", "case", mock_data)
    check("【玩家侦办与审理实录】" in facts_case
          and facts_case.count("【玩家侦办与审理实录】") == 1,
          "render_facts 直接提供含实录的板块素材且不重复注入")
    card = magazine._build_crime_card(mock_data)
    check(len(card.splitlines()) == 6 and "侦办与审理：" in card
          and f"办案评价{ev_ok['grade']}等" in card,
          f"玩家局事实卡为 6 行含侦办与审理/评价: {len(card.splitlines())} 行")
    non_player_data = _mock_data_for(c_sup, secs, oc_ok, None)
    check(magazine._crime_player_driven(non_player_data, "crime") is False
          and len(magazine._build_crime_card(non_player_data).splitlines()) == 5,
          "非玩家局（无 play_log）事实卡保持 5 行")

    captured2 = []

    def _fake_extract(msgs, cfg):
        captured2.append(msgs)
        return "1. 案情摘要：京师发生凶杀案。\n2. 侦办归案。"

    try:
        journal.call_deepseek = _fake_extract
        lf = magazine._extract_crime_lead_facts(
            "开篇正文", card, {"max_tokens": 2000}, data=mock_data, key="crime")
    finally:
        journal.call_deepseek = orig_call
    ext_prompt = "\n".join(m["content"] for m in captured2[0]) if captured2 else ""
    check("侦办与审理节点" in ext_prompt and "6 项" in ext_prompt,
          "要点提取提示词要求整理侦办与审理节点")
    check(lf and "【玩家侦办与审理实录（权威）】" in lf
          and "玩家侦办节点" in lf and "办案评价" in lf,
          "要点提取结果程序追加权威实录块")
    lf_empty = magazine._extract_crime_lead_facts(
        "", card, {"max_tokens": 2000}, data=mock_data, key="crime")
    check(lf_empty and "【玩家侦办与审理实录（权威）】" in lf_empty,
          "开篇为空时仍返回权威实录块")
    art = copy.deepcopy(magazine.POOL["crime"])
    art["key"] = "crime"
    sys_msg = magazine._article_system_msg(art, mock_data, section_key="case")
    check(magazine.CRIME_PLAYER_RULE in sys_msg
          and magazine.CRIME_TERM_RULE in sys_msg,
          "玩家驱动系统提示含 CRIME_PLAYER_RULE 与 CRIME_TERM_RULE")
    sig_lead = prompt_engine.extract_magazine_signals(
        "crime", "case", mock_data, facts_case, is_lead=True)
    check(sig_lead.get("has_player_log") is True
          and sig_lead.get("has_player_evaluation") is True,
          "prompt_engine 抽取 has_player_log/has_player_evaluation 信号")
    for sec in art["sections"]:
        sig = prompt_engine.extract_magazine_signals(
            "crime", sec["key"], mock_data,
            magazine.render_facts("crime", sec["key"], mock_data),
            is_lead=(sec["key"] == "case"),
        )
        br = prompt_engine.compose_magazine_brief("crime", sec["key"], sig)
        ok_clause = "实录" in br["dynamic_brief"]
        ok_bridge = (sec["key"] == "case") or ("实录" in br["bridge_guide"])
        check(sig.get("has_player_log") and ok_clause and ok_bridge,
              f"板块 {sec['key']} 动态要旨与推进指引接入实录约束")

    # 12) 门禁校验：超差役日 / 重复行动 / 禁用刑讯 / 非法量刑档位
    c_no_torture = copy.deepcopy(c0)
    c_no_torture["police"]["torture_allowed"] = False
    bad_calls = (
        (["inspect_scene", "inspect_scene"], cid, {"guilty": False}),
        ([f"torture:{cid}"], cid, {"guilty": False}),
        (["interview_witness", f"canvass:{cid}", f"alibi:{cid}",
          f"canvass:{did}", f"alibi:{did}", "forensics", "re_inspect"], cid, {"guilty": False}),
        (["inspect_scene"], "s_not_exist", {"guilty": False}),
        (["inspect_scene"], cid, {"guilty": True, "tier": "draconian", "severity": 99}),
        ("inspect_scene", cid, {"guilty": False}),
    )
    err_caught = sum(
        1 for args in bad_calls
        if _raises_value_error(CG.adjudicate, c_no_torture, *args)
    )
    check(err_caught == len(bad_calls),
          f"重复/禁用刑讯/超差役日/非法缉拿对象/无死刑档位/非列表行动全部拒绝 ({err_caught}/{len(bad_calls)})")

    # 13) 杂志标记块幂等 + 负向措辞
    with tempfile.TemporaryDirectory() as td:
        mp = os.path.join(td, "杂志_1845.md")
        with open(mp, "w", encoding="utf-8") as f:
            f.write("# 《测试刊》\n导言\n\n---\n\n## 原文一\n正文\n")
        CG.upsert_magazine_appendix(mp, 1845, "case_1", "## 增刊·案一\n内容1")
        CG.upsert_magazine_appendix(mp, 1845, "case_2", "## 增刊·案二\n内容2")
        CG.upsert_magazine_appendix(mp, 1845, "case_1", "## 增刊·案一改\n内容1改")
        with open(mp, encoding="utf-8") as f:
            txt = f.read()
        check("增刊·案一改" in txt and "内容1\n" not in txt and "增刊·案二" in txt,
              "同年多案共存且覆写单案不影响其他案")
        check(CG.remove_magazine_appendix(mp, "case_1") is True, "删除单案标记块成功")
        with open(mp, encoding="utf-8") as f:
            txt2 = f.read()
        check("增刊·案一改" not in txt2 and "增刊·案二" in txt2 and "原文一" in txt2,
              "删除 case_1 后保留原文与 case_2")

    all_sec_text = "\n".join(secs1.values()) + "\n" + "\n".join(secs3.values())
    bad_words = ("不要", "请勿", "禁止", "切勿", "不得", "严禁")
    hits = [w for w in bad_words if w in all_sec_text]
    check(not hits, f"生成的 5 板块素材无负向禁令词 (hits={hits})")

    # 14) magazine.generate_appendix_article 离线 mock 管线验证
    orig_call = journal.call_deepseek
    call_count = [0]

    def _fake_llm(msgs, cfg):
        call_count[0] += 1
        if call_count[0] == 1:
            return "公堂悬案录"
        return "这是模拟生成的罪案报道正文段落，记述案发经过与官署侦办审结。"

    try:
        journal.call_deepseek = _fake_llm
        mock_data2 = {
            "year": 1845, "player": "大清", "capital": "北京", "govt": "君主专制",
            "active_laws": ["law_autocracy", "law_dedicated_police"],
            "magazine": {
                "crime": {
                    "sections": secs1,
                    "crime_type": c0["case"]["crime_type"],
                    "fatal": c0["case"]["fatal"],
                    "outcome": oc1,
                    "play_log": pl1,
                }
            },
        }
        title, md = magazine.generate_appendix_article(
            mock_data2, {"style_system": "legacy", "max_tokens": 2000},
            article_key="crime", intro="# 《北京纪事》\n导言。", title_prefix="增刊·",
        )
        check(title == "增刊·公堂悬案录", f"单篇增刊标题正确: {title}")
        check(md.startswith("## 增刊·公堂悬案录") and md.count("### ") == 5,
              f"单篇增刊包含 1 个 h2 与 5 个 h3 板块 (calls={call_count[0]})")
        check(call_count[0] == 7, f"完整复用标题+开篇+要点提取+4小节共7次调用 (got={call_count[0]})")
    finally:
        journal.call_deepseek = orig_call

    # 15) generate_crime_article / reset_crime_article 端到端持久化（临时目录 + mock）
    with tempfile.TemporaryDirectory() as td:
        folder_dir = os.path.join(td, "大清")
        os.makedirs(os.path.join(folder_dir, "data"), exist_ok=True)
        os.makedirs(os.path.join(folder_dir, "杂志"), exist_ok=True)
        with open(os.path.join(folder_dir, "data", "snapshot_1845.json"), "w", encoding="utf-8") as f:
            json.dump({}, f)
        with open(os.path.join(folder_dir, "杂志", "杂志_1845.md"), "w", encoding="utf-8") as f:
            f.write("# 《北京纪事》\n导言\n\n---\n\n## 正刊\n原正文\n")

        orig_load = JS.load_crime_case_bundle
        orig_bjd = JS.build_journal_data
        orig_rebuild = htmlview.rebuild_session
        orig_gen = magazine.generate_appendix_article

        def _fake_appendix(jdata, cfg, article_key="crime", intro="", title_prefix=""):
            secs_j = jdata["magazine"]["crime"]["sections"]
            md = ("## 增刊·公堂悬案录\n\n"
                  + "\n\n".join(f"### {k}\n\n{v}" for k, v in secs_j.items()))
            return "增刊·公堂悬案录", md

        try:
            JS.load_crime_case_bundle = lambda base, yr: bundle
            JS.build_journal_data = lambda snap: {
                "year": 1845, "player": "大清", "magazine": {}
            }
            htmlview.rebuild_session = lambda *a, **kw: None
            magazine.generate_appendix_article = _fake_appendix

            payload = {
                "case_id": "case_1",
                "actions": ["inspect_scene", "interview_witness", f"canvass:{cid}", f"alibi:{cid}"],
                "arrest_id": cid,
                "verdict": {"guilty": True, "tier": "standard", "severity": 50,
                            "reasons": ["依律常例", "证据确凿"]},
            }
            cfg_t = {"journal_dir": td, "max_tokens": 2000}
            pub_rec1, md1 = CG.generate_crime_article("大清", 1845, payload, cfg=cfg_t)
            check(pub_rec1.get("outcome", {}).get("evaluation", {}).get("grade") == pub_rec1.get("best_grade")
                  and "evaluation" not in pub_rec1 and pub_rec1["attempts"] == 1
                  and pub_rec1["coverage"].get("ok") is True
                  and not any(w in json.dumps(pub_rec1, ensure_ascii=False)
                              for w in ("points_to", "actual_culprit", "false_confession")),
                  "generate_crime_article 首次生成返回干净公开记录且覆盖校验通过")
            recs_disk = CG.load_game_records(folder_dir, 1845)
            check(set(recs_disk.keys()) == {"case_1"}
                  and recs_disk["case_1"]["play_log"]["transcript"][2]["clue"].get("points_to") == cid,
                  "落盘记录为 {cid: rec} 内部全量结构可由 load_game_records 读回")

            payload2 = dict(payload, verdict={
                "guilty": False, "reasons": ["疑罪从轻"]})
            pub_rec2, _md2 = CG.generate_crime_article("大清", 1845, payload2, cfg=cfg_t)
            check(pub_rec2["attempts"] == 2 and pub_rec2["best_grade"] == pub_rec1["best_grade"],
                  "重审递增 attempts 且 best_grade 保留历史最佳")
            with open(os.path.join(folder_dir, "杂志", "杂志_1845.md"), encoding="utf-8") as f:
                mag_txt = f.read()
            check(mag_txt.count("<!-- crime_game:begin id=case_1") == 1 and "原正文" in mag_txt,
                  "重审覆写同一 case_id 标记块且保留杂志原文")

            removed = CG.reset_crime_article("大清", 1845, "case_1", cfg=cfg_t)
            with open(os.path.join(folder_dir, "杂志", "杂志_1845.md"), encoding="utf-8") as f:
                mag_after = f.read()
            check(removed is True and CG.load_game_records(folder_dir, 1845) == {}
                  and "crime_game:begin" not in mag_after and "原正文" in mag_after,
                  "reset_crime_article 清除追加块与游玩记录并保留原正文")
        finally:
            JS.load_crime_case_bundle = orig_load
            JS.build_journal_data = orig_bjd
            htmlview.rebuild_session = orig_rebuild
            magazine.generate_appendix_article = orig_gen

    # 16) 自动抽池开关验证：crime_game_enabled=True 时剔除 crime 与社会与法专版
    orig_elig = JS._magazine_pool_eligibility
    orig_cfg = journal.load_config
    try:
        JS._magazine_pool_eligibility = lambda *a, **kw: {
            "railway": True, "turmoil": False, "shelf": True, "multinational": False,
            "service": True, "voting": False, "price": True, "letters": True,
            "crime": True, "war_family": True, "court_household": True,
            "migration_change": True, "disease": False,
        }
        journal.load_config = lambda: {"crime_game_enabled": True, "crime_special_enabled": True, "crime_special_force": True}
        p_on = JS._select_magazine_pool(None, {"year": 1846, "player_tag": "CHI"}, None, {})
        check("crime" not in p_on["candidates"] and "crime" not in p_on["picked"] and p_on["special"] is None,
              "crime_game_enabled=True 时自动抽池剔除 crime 与社会与法专版")
        journal.load_config = lambda: {"crime_game_enabled": False, "crime_special_enabled": True, "crime_special_force": True}
        p_off = JS._select_magazine_pool(None, {"year": 1846, "player_tag": "CHI"}, None, {})
        check("crime" in p_off["candidates"],
              "crime_game_enabled=False 时自动抽池保留 crime")
    finally:
        JS._magazine_pool_eligibility = orig_elig
        journal.load_config = orig_cfg


def main():
    test_core_gameplay()
    print(f"\n结果: {PASS} 通过, {FAIL} 失败")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
