#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""罪案与法网 v2 玩法与玩家实录契约回归 (tools/test_crime_game_v2.py)

覆盖：
1. compile 脱敏 / public_brief / ui / 线索四变体 / action 无 target；
2. 六模板额外行动、riders、ransom 时限救援/逾期；
3. 诡计反制矩阵全部 kind；
4. 固定行动菜单不随诡计变化；
5. 动态线索变体与交叉核对文本；
6. 软证据门槛与 torture 仅口供；
7. 评分 flags/caps/grade、disabled 判词理由、riders 校验；
8. v2 play_log、legacy normalize、公开记录投影、evaluation/attempts/best_grade；
9. render_sections 实录注入、verify_player_coverage、rewrite_crime_coverage；
10. magazine 玩家驱动事实注入/事实卡/权威要点/系统提示/信号与动态要旨。
"""

import copy
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import crime_game as CG
import journal
import magazine
import prompt_engine
from test_crime_game import _load_sample_bundle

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


def _mock_data_for(case_dict, sections, outcome, play_log=None):
    data = {
        "year": 1845, "player": "大清", "player_tag": "CHI", "capital": "北京",
        "govt": "君主专制", "govt_zh": "君主专制", "govt_key": "gov_monarchy",
        "govt_law": "law_autocracy", "dop_law": "law_autocracy",
        "tech_keys": ["rationalism"], "religion": "confucian",
        "primary_cultures": ["汉"], "currency": "两", "date": "1845.7.8",
        "active_laws": ["law_autocracy", "law_dedicated_police"],
        "magazine": {
            "crime": {
                "sections": sections,
                "crime_type": (case_dict.get("case") or {}).get("crime_type"),
                "fatal": bool((case_dict.get("case") or {}).get("fatal")),
                "outcome": outcome,
                "verdict": (play_log or {}).get("verdict"),
                "play_log": play_log,
                "player_driven": True,
            }
        },
    }
    if play_log is not None:
        data["magazine"]["crime"]["player_model_block"] = CG.format_model_transcript(
            case_dict, outcome, outcome.get("trick"), play_log,
        )
    return data


def main():
    bundle = _load_sample_bundle()
    c0 = copy.deepcopy(bundle["cases"][0])
    culprit = next(s for s in c0["people"]["suspects"] if s["is_culprit"])
    decoy = next(s for s in c0["people"]["suspects"] if not s["is_culprit"])
    cid = culprit["id"]
    did = decoy["id"]

    # 1) compile 脱敏 / public_brief / ui / 线索四变体 / action 无 target
    cc0 = CG.compile_case(copy.deepcopy(c0))
    check("本期罪案特稿" not in cc0["summary"]["public_brief"]
          and "按非暴力性质写" not in cc0["summary"]["public_brief"]
          and bool(cc0["summary"]["public_brief"]),
          f"public_brief 干净: {cc0['summary']['public_brief']}")
    check(all("target" not in a for a in cc0["actions"]),
          "所有行动定义无 target 键")
    check(bool(cc0["ui"]["action_groups"]) and len(cc0["ui"]["brief_rows"]) == 4,
          "ui.action_groups 与 4 行 brief_rows 完整")
    check(all(set(cl["variants"].keys()) == {"default", "countered", "crossed", "crossed_countered"}
              for cl in cc0["clues"].values()),
          "全部线索含 default/countered/crossed/crossed_countered 四变体")
    raw_cc = json.dumps(cc0, ensure_ascii=False)
    check(not any(w in raw_cc for w in ("is_culprit", "engine_ref", "本期罪案特稿", "按非暴力性质写")),
          "编译产物无内部真相字段与提示词残留")
    truth = json.loads(__import__("base64").b64decode(cc0["truth_b64"]).decode("utf-8"))
    check(truth.get("culprit_id") == cid and "engine_ref" not in truth and "is_culprit" not in truth,
          "truth_b64 仅含混淆真相且无内部键")

    # 2) 六模板额外行动 / riders / 编译
    from crime_game import _TEMPLATE_SPECS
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
    cv_clue = copy.deepcopy(c0)
    cv_clue["case"]["variant"] = "homicide"
    cv_clue["evidence"]["forensics"] = True
    cv_clue["trick"] = {"key": "destroy_evidence", "name": "毁灭证据"}
    ccomp = CG.compile_case(cv_clue)
    fcl = ccomp["clues"].get("forensics") or {}
    fv = fcl.get("variants") or {}
    check(fv.get("default", {}).get("status") == "存疑"
          and fv.get("countered", {}).get("status") == "已核实"
          and fv.get("default", {}).get("text") != fv.get("countered", {}).get("text"),
          "forensics 线索 default(存疑)/countered(已核实) 文本随反制变化")
    obs_default = CG._observation(c0, f"canvass:{cid}", prefix_actions=[f"canvass:{cid}"],
                                  force_crossed=False)
    obs_crossed = CG._observation(c0, f"canvass:{cid}", prefix_actions=[f"canvass:{cid}"],
                                  force_crossed=True)
    check(obs_default and obs_crossed and obs_default["text"] != obs_crossed["text"]
          and "交叉核对" in obs_crossed["text"],
          "canvass 线索交叉核对变体文本变化")
    obs_al0 = CG._observation(c0, f"alibi:{cid}", prefix_actions=[f"alibi:{cid}"],
                              force_crossed=False)
    obs_al1 = CG._observation(c0, f"alibi:{cid}", prefix_actions=[f"alibi:{cid}"],
                              force_crossed=True)
    check(obs_al0["status"] == "待印证" and obs_al1["status"] == "已核实"
          and obs_al0["text"] != obs_al1["text"],
          "真凶 alibi 线索随交叉核对由待印证升为已核实")

    # 6) 软证据门槛
    c_sup = copy.deepcopy(c0)
    c_sup["case"]["variant"] = "homicide"
    c_sup["police"]["torture_allowed"] = True
    single_max = 0.0
    for a in CG._available_actions_for_case(c_sup):
        if int(a["cost"]) > CG._compute_max_days(c_sup):
            continue
        single_max = max(single_max, float(CG.support_for_suspect(c_sup, [a["id"]], cid)))
    check(single_max < 2.0, f"任意单行动支持度均低于门槛 2.0 (max={single_max})")
    path_ok = ["interview_witness", f"canvass:{cid}", f"alibi:{cid}"]
    sup_ok = CG.support_for_suspect(c_sup, path_ok, cid)
    unit_keys = [u["key"] for u in sup_ok.detail.get("units", [])]
    check(float(sup_ok) >= 2.0 and "witness" in unit_keys and "alibi" in unit_keys,
          f"组合行动支持度达门槛 (score={float(sup_ok)}, units={unit_keys})")
    sup_t = CG.support_for_suspect(c_sup, [f"torture:{cid}"], cid)
    check(float(sup_t) == 0.0 and sup_t.detail.get("confession_only") is True
          and sup_t.detail.get("independent_score") == 0.0,
          "仅刑讯口供独立支持度为 0 且标记 confession_only")
    sup_t2 = CG.support_for_suspect(
        c_sup, [f"torture:{cid}", "interview_witness", f"canvass:{cid}"], cid)
    check(float(sup_t2) >= 2.0 and sup_t2.detail.get("confession_only") is False,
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
    riders_rejected = False
    try:
        CG.adjudicate(c_sup, ["inspect_scene"], cid,
                      {"guilty": True, "tier": "standard", "severity": 50,
                       "reasons": ["依律常例"], "riders": ["不存在的裁量项"]})
    except ValueError:
        riders_rejected = True
    check(riders_rejected, "非法 riders 被服务端拒绝")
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

    # 9) play_log v2 / legacy normalize / 公开记录投影
    check(pl_ok.get("version") == 2 and len(pl_ok.get("transcript") or []) == 4
          and not pl_ok.get("legacy_reconstructed"),
          "adjudicate 产出 v2 transcript")
    brief_txt = CG.format_player_brief(c_sup, oc_ok, None, pl_ok, accused_id=aid_ok)
    check("本局评价" in brief_txt and ev_ok["grade"] in brief_txt
          and not any(w in brief_txt for w in ("points_to", "actual_culprit",
                                               "false_confession", "is_culprit")),
          "玩家简报含评价且无内部字段")
    model_txt = CG.format_model_transcript(c_sup, oc_ok, None, pl_ok, accused_id=aid_ok)
    check("【玩家侦办与审理实录】" in model_txt and "缉拿：" in model_txt
          and "审理：" in model_txt and "办案评价" not in model_txt,
          "模型实录含侦办/缉拿/审理并按序可复用")
    legacy_pl = {
        "version": 1,
        "actions": ["inspect_scene", "interview_witness", f"canvass:{cid}"],
        "spent_days": 2, "max_days": 4,
        "verdict": {"guilty": True, "tier": "standard", "severity": 50,
                    "reasons": ["依律常例"]},
    }
    norm = CG.normalize_play_log(
        legacy_pl, case_dict=c_sup, outcome=oc_ok, verdict=legacy_pl["verdict"],
        arrest_id=cid,
    )
    check(norm.get("version") == 2 and norm.get("legacy_reconstructed") is True
          and len(norm.get("transcript") or []) == 3
          and norm.get("arrest", {}).get("actual_culprit_id") == cid,
          "旧 play_log 升级为 v2 且步骤数/真凶对齐")
    rec = {
        "case_id": c_sup["case_id"],
        "title": "测试增刊",
        "actions": pl_ok["actions"],
        "arrest_id": aid_ok,
        "verdict": pl_ok["verdict"],
        "outcome": oc_ok,
        "play_log": pl_ok,
        "model_block": "SECRET_MODEL_BLOCK",
        "player_model_block": "SECRET_PLAYER_BLOCK",
        "evaluation": oc_ok["evaluation"],
        "attempts": 2,
        "best_grade": ev_ok["grade"],
        "created_at": "2026-12-24T00:00:00",
    }
    pub = CG.public_record(rec, case_dict=c_sup)
    pub_raw = json.dumps(pub, ensure_ascii=False)
    check("model_block" not in pub and "player_model_block" not in pub
          and "SECRET_" not in pub_raw,
          "public_record 去除模型内部材料")
    check(pub.get("evaluation") == oc_ok["evaluation"]
          and pub.get("attempts") == 2 and pub.get("best_grade") == ev_ok["grade"],
          "public_record 保留 evaluation/attempts/best_grade")
    check(all(set(st.keys()) == {"seq", "day_before", "day_cost", "day_after",
                                 "action_id", "action", "group", "clue"}
              for st in pub["play_log"]["transcript"])
          and all(set(st["clue"].keys()) == {"title", "tag", "status", "summary", "text"}
                  for st in pub["play_log"]["transcript"]),
          "公开 play_log transcript 无 target/points_to/misleading 等内部键")
    pub_bundle = CG.publicize_records(
        {"version": 1, "records": {c_sup["case_id"]: rec}},
        {"cases": [c_sup]},
    )
    check("SECRET_" not in json.dumps(pub_bundle, ensure_ascii=False)
          and pub_bundle["records"][c_sup["case_id"]]["best_grade"] == ev_ok["grade"],
          "publicize_records 批量投影脱敏且保留评价")

    # 10) render_sections / verify_player_coverage / rewrite_crime_coverage
    secs = CG.render_sections(c_sup, oc_ok, oc_ok.get("trick"), pl_ok, accused_id=aid_ok)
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
    mock_data["magazine"]["crime"]["player_model_block"] = model_txt
    orig_call = journal.call_deepseek
    captured = []

    def _fake_rewrite(msgs, cfg):
        captured.append(msgs)
        return ("### 案件卷宗\n\n补写：凶手赵六经查访归案，判处杖刑。")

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
          "_crime_player_driven 识别 play_log 驱动")
    facts_case = magazine.render_facts("crime", "case", mock_data)
    check("【玩家侦办与审理实录】" in facts_case
          and facts_case.count("【玩家侦办与审理实录】") == 1,
          "render_facts 追加实录材料且不重复注入")
    card = magazine._build_crime_card(mock_data)
    check(len(card.splitlines()) == 6 and "侦办与审理：" in card
          and f"办案评价{ev_ok['grade']}等" in card,
          f"玩家局事实卡为 6 行含侦办与审理/评价: {len(card.splitlines())} 行")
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

    print(f"\n结果: {PASS} 通过, {FAIL} 失败")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
