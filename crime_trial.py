#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""罪案互动小游戏 v2：第二幕公堂短对话状态机、判词一致与 v2 评价（0 LLM，服务端专用）。"""

import copy
import datetime

import journal_save as JS

ROLE_META = {
    "defendant": {"name_zh": "被告", "color": "ink"},
    "defense": {"name_zh": "刑名讼师", "color": "teal"},
    "prosecutor": {"name_zh": "控方刑名幕友", "color": "crimson"},
    "witness": {"name_zh": "证人", "color": "ochre"},
    "coroner": {"name_zh": "仵作", "color": "indigo"},
    "expert": {"name_zh": "专业鉴验官", "color": "indigo"},
    "plaintiff": {"name_zh": "苦主", "color": "brown"},
    "gentry": {"name_zh": "观审士绅", "color": "violet"},
    "clerk": {"name_zh": "堂上刑房书办", "color": "gray"},
}


def expert_profile_for_case(case_dict, law_context=None):
    import crime_rooms as CR
    return CR.expert_for_case(case_dict, law_context)

PLAINTIFF_BY_TYPE = {
    "murder": "苦主（被害者家属）", "manslaughter": "苦主（伤者家属）",
    "robbery": "失主（被劫商民）", "arson": "苦主（受灾铺户）",
    "assault": "伤者（原告）", "forgery": "契主（受损业主）",
}

TRIAL_SPECS = [
    {"id": "t_question_defendant", "name": "讯问被告", "min_turn": 0,
     "uses_topic": True, "uses_free_text": True, "target_kind": "none", "evidence_kind": "none", "extra_field": "", "quick_exec": False,
     "desc": "就具体话题追问被告公堂口供，答出细节供后续质证。"},
    {"id": "t_present_evidence", "name": "出示证据并指明对象", "min_turn": 0,
     "uses_topic": False, "uses_free_text": True, "target_kind": "present", "evidence_kind": "required", "extra_field": "", "quick_exec": False,
     "desc": "将一件证物呈堂核验；若与对方供词冲突将动摇其防线。"},
    {"id": "t_cross_examine", "name": "交叉质询戳矛盾", "min_turn": 1,
     "uses_topic": False, "uses_free_text": True, "target_kind": "none", "evidence_kind": "optional", "extra_field": "", "quick_exec": False,
     "desc": "拿证物或已录供词当堂质询对方，命中破绽则大幅压下辩方声势。"},
    {"id": "t_summon_witness", "name": "传唤证人或仵作", "min_turn": 0,
     "uses_topic": False, "uses_free_text": True, "target_kind": "summon", "evidence_kind": "none", "extra_field": "", "quick_exec": False,
     "desc": "传证人到堂具结作证，或传仵作就检验格目作专业背书。"},
    {"id": "t_pressure", "name": "当庭震慑施压", "min_turn": 1,
     "uses_topic": False, "uses_free_text": True, "target_kind": "pressure", "evidence_kind": "none", "extra_field": "", "quick_exec": False,
     "desc": "拍案喝令从实招来；对被告可逼出供述，对证人易致胆怯翻供。"},
    {"id": "t_induce", "name": "宽言诱导与许诺", "min_turn": 1,
     "uses_topic": True, "uses_free_text": True, "target_kind": "none", "evidence_kind": "none", "extra_field": "", "quick_exec": False,
     "desc": "温言许诺从宽，诱使知情人说出隐情；若判重刑需顾及堂前承诺。"},
    {"id": "t_objection_rule", "name": "裁定证据取舍", "min_turn": 0,
     "uses_topic": False, "uses_free_text": False, "target_kind": "none", "evidence_kind": "ruling", "extra_field": "", "quick_exec": False,
     "desc": "对存在程序瑕疵的证据当庭裁定采信或排除，彰显主审裁量。"},
    {"id": "t_recess_check", "name": "休庭核验补正", "min_turn": 0,
     "uses_topic": False, "uses_free_text": False, "target_kind": "none", "evidence_kind": "none", "extra_field": "", "quick_exec": True,
     "desc": "休堂半刻核验疑点：可为强搜物证补画押，也可复核辩方反证真伪。"},
    {"id": "t_gentry_sound", "name": "垂询士绅安抚苦主", "min_turn": 0,
     "uses_topic": False, "uses_free_text": False, "target_kind": "none", "evidence_kind": "none", "extra_field": "", "quick_exec": True,
     "desc": "听取观审士绅顾虑并安抚苦主，理顺堂上秩序与地方观感。"},
    {"id": "t_open_court", "name": "公开或秘密审理", "min_turn": 0,
     "uses_topic": False, "uses_free_text": False, "target_kind": "none", "evidence_kind": "none", "extra_field": "open_court", "quick_exec": False,
     "desc": "开庭头三轮可定公开审理或秘密过堂，定下全堂风气。"},
    {"id": "t_judge_gag_defense", "name": "拍案禁言讼师（终止辩护）", "min_turn": 0, "judge_power": "gag",
     "uses_topic": False, "uses_free_text": True, "target_kind": "none", "evidence_kind": "none", "extra_field": "", "quick_exec": False,
     "desc": "依现行法律赋予主审之威权强行打断讼师狡辩，直压其辩护声势。"},
    {"id": "t_judge_bench_admit", "name": "法官强采瑕疵供证", "min_turn": 0, "judge_power": "bench_admit",
     "uses_topic": False, "uses_free_text": True, "target_kind": "none", "evidence_kind": "none", "extra_field": "", "quick_exec": False,
     "desc": "当堂拍板强行采信有程序瑕疵的供词物证，全数计入堂上证明力。"},
    {"id": "t_judge_burden_shift", "name": "责令被告自证清白", "min_turn": 0, "judge_power": "burden_shift",
     "uses_topic": False, "uses_free_text": True, "target_kind": "none", "evidence_kind": "none", "extra_field": "", "quick_exec": False,
     "desc": "倒置举证之责，勒令被告自辩无罪；若其举不出铁证则堂上直接向检方倾斜。"},
    {"id": "t_extend_court", "name": "延审核查（加开堂次）", "min_turn": 0,
     "uses_topic": False, "uses_free_text": False, "target_kind": "none", "evidence_kind": "none", "extra_field": "", "quick_exec": True,
     "desc": "案情未明时延长堂期补查，每案限延一次。"},
]

TRIAL_ACTION_MAP = {t["id"]: t for t in TRIAL_SPECS}

TOPICS_COURT = ["案发当夜行踪", "与事主旧怨", "财物去向", "供词前后出入"]


def clamp(v, lo=0, hi=100):
    try:
        v = int(round(v))
    except (TypeError, ValueError):
        v = lo
    return max(lo, min(hi, v))


def find_ev(state, eid):
    for e in state.get("evidence_list") or []:
        if e["eid"] == eid:
            return e
    return None


def find_suspect(case_dict, sid):
    for s in (case_dict.get("people") or {}).get("suspects") or []:
        if s.get("id") == sid:
            return s
    return None


def find_culprit(case_dict):
    for s in (case_dict.get("people") or {}).get("suspects") or []:
        if s.get("is_culprit"):
            return s
    sus = (case_dict.get("people") or {}).get("suspects") or []
    return sus[0] if sus else {}


def parse_literacy_pct(law_context, case_dict):
    lit = law_context.get("literacy")
    try:
        if isinstance(lit, str):
            return float(lit.replace("%", "").strip())
        if lit is not None:
            return float(lit)
    except (TypeError, ValueError):
        pass
    nat = str((case_dict.get("impact") or {}).get("nat_line") or "")
    import re
    m = re.search(r"识字率约([\d.]+)%", nat)
    return float(m.group(1)) if m else 30.0


def judge_power_availability(case_dict, law_context):
    active = set(law_context.get("active_laws") or [])
    pol = case_dict.get("police") or {}
    lib = "law_guaranteed_liberties" in active
    autocratic = bool(active & {"law_autocracy", "law_oligarchy", "law_landed_voting"})
    gag_ok = (bool(active & {"law_censorship", "law_outlawed_dissent"}) or "law_military_bureaucrats" in active or autocratic) and not lib
    admit_ok = (bool(pol.get("torture_allowed")) or "law_autocracy" in active or autocratic) and not lib
    shift_ok = (bool(active & {"law_autocracy", "law_censorship", "law_military_bureaucrats"}) or "law_outlawed_dissent" in active) and not lib
    return {
        "gag": (gag_ok, "" if gag_ok else "须出版物审查、异见管制、军事官僚或专制政体法方可禁言讼师"),
        "bench_admit": (admit_ok, "" if admit_ok else "须刑讯合法或专制政体传统方许主审强采瑕疵供证"),
        "burden_shift": (shift_ok, "" if shift_ok else "须专制政体、出版物审查或军事官僚法方许倒置举证责任"),
    }


def early_verdict_turn(court, cfg):
    cfg = cfg or {}
    base = int(cfg.get("crime_court_early_verdict_turn", 6))
    if court.get("authoritarian_used"):
        base = min(base, int(cfg.get("crime_court_authoritarian_early_verdict_turn", 4)))
    return max(1, base)


def max_court_turns(court, cfg):
    cfg = cfg or {}
    base = int(cfg.get("crime_court_turns", 12))
    ext = int(cfg.get("crime_court_extend_max", 2)) if court.get("extend_used") else 0
    return base + ext


EXCLUSION_TAGS = {"alibi_verified", "tool_mismatch", "registry_clean", "alibi_hint", "alibi_lead"}


def _is_prosecution_ev(e, arrest_id=None):
    if not e or e.get("tag") in EXCLUSION_TAGS or e.get("kind") in ("alibi_verified", "alibi_hint", "lead"):
        return False
    subj = str(e.get("subject_id") or "")
    if arrest_id and subj and subj != str(arrest_id):
        return False
    return True


def compute_proof(state, court, cfg=None):
    cfg = cfg or {}
    k = float(cfg.get("crime_proof_unit_coeff", 13.0))
    arrest_id = court.get("arrest_id") or state.get("arrest_id") or ""
    by_id = {e["eid"]: e for e in state.get("evidence_list") or []}
    excluded = set(court.get("excluded_eids") or [])
    total = 0.0
    total_lawful = 0.0
    axes, axes_lawful = set(), set()
    for eid in court.get("presented_eids") or []:
        e = by_id.get(eid)
        if not e or not _is_prosecution_ev(e, arrest_id=arrest_id) or (eid in excluded and not e.get("admitted_override")):
            continue
        c = k * float(e.get("strength") or 1) * (float(e.get("reliability") or 70) / 100.0)
        if e.get("lawful") or e.get("admitted_override"):
            total += c
            total_lawful += c
            axes.add(e.get("axis") or "means")
            axes_lawful.add(e.get("axis") or "means")
        else:
            total += c * 0.4
            axes.add(e.get("axis") or "means")
    def cov_of(n):
        return 0.0 if n <= 0 else (0.8 if n == 1 else (1.15 if n == 2 else 1.35))
    contra_bonus = min(24, 12 * int(court.get("contra_court") or 0))
    burden_bonus = int(cfg.get("crime_judge_burden_shift_proof_bonus", 10)) if court.get("burden_shift_used") else 0
    penalty = int(court.get("proof_penalty") or 0)
    proof = clamp(round(total * cov_of(len(axes)) + contra_bonus + burden_bonus - penalty))
    proof_lawful = clamp(round(total_lawful * cov_of(len(axes_lawful)) + contra_bonus + burden_bonus - penalty))
    return proof, proof_lawful


def init_court_state(state, case_dict, law_context, arrest_id, cfg=None):
    cfg = cfg or {}
    st = copy.deepcopy(state)
    iron = int(cfg.get("crime_iron_proof_threshold", 60))
    accused = None if arrest_id == "unsolved" else find_suspect(case_dict, arrest_id)
    if arrest_id != "unsolved" and not accused:
        return state, {"ok": False, "error": "缉拿对象不在本案嫌疑人名册内"}

    lit = parse_literacy_pct(law_context, case_dict)
    active = set(law_context.get("active_laws") or [])
    speech_boost = 10 if (active & {"law_protected_speech", "law_right_of_assembly"}) else 0
    defense_skill = clamp(round(28 + lit * 0.5 + speech_boost), 20, 85)

    gentry_init = clamp(50 - int(st.get("unrest") or 0) // 4 + int(st.get("gentry_initial_mod") or 0), 20, 80)
    c = case_dict.get("case") or {}
    ctype = c.get("crime_type") or "murder"
    plaintiff_title = PLAINTIFF_BY_TYPE.get(ctype, "苦主（受害事主）")

    # 证人席三位 + 仵作 + 讼师 + 幕友命名（按确定性种子挑名）
    import crime_rooms as CR
    pool = ["方慎言", "宋知秋", "许执中", "韩伯言", "柳明诚", "沈砚秋"]
    def pick(i):
        return pool[(CR.hash_int(case_dict.get("case_id"), "court", i)) % len(pool)]
    defendant_name = accused.get("name") if accused else ""
    counsel_name = pick(0)
    prosecutor_name = pick(1)
    gentry_names = [pick(2), pick(3), pick(4)]
    elder_name = pick(5)

    evs = [e for e in (st.get("evidence_list") or []) if _is_prosecution_ev(e, arrest_id=arrest_id)]
    auto_present = [e["eid"] for e in sorted(evs, key=lambda x: (-int(x.get("lawful", True)), -x.get("strength", 1) * x.get("reliability", 70)))[:2]]

    court = {
        "arrest_id": arrest_id, "defendant_name": defendant_name,
        "defendant_role_zh": CR.short_role_zh(accused, default="在押被告"),
        "counsel_name": counsel_name, "prosecutor_name": prosecutor_name,
        "gentry_names": gentry_names, "elder_name": elder_name,
        "plaintiff_name": (st.get("witnesses") or [{}])[0].get("name") or "苦主",
        "plaintiff_title": plaintiff_title,
        "defense_skill": defense_skill,
        "turns_done": 0, "presented_eids": list(auto_present), "presented_pairs": [],
        "excluded_eids": [], "ruled_eids": [], "contra_court": 0,
        "cross_hits": 0, "missteps": 0, "procedural_checks": 0,
        "proof": 0, "proof_lawful": 0, "defense_power": defense_skill,
        "gentry": gentry_init, "order": 80, "proof_penalty": 0,
        "open_court": None, "open_court_set": False, "pressure_streak": 0,
        "recess_used": 0, "extend_used": False, "gentry_sound_used": 0,
        "promise_leniency": False, "gag_uses": 0, "defense_gagged_rounds": 0,
        "bench_admit_uses": 0, "burden_shift_used": False, "authoritarian_used": False,
        "defense_rebuttal_done": False, "rebuttal_fake": False, "witness_fear_spike": 0,
        "summoned_ids": [], "used_evidence_subject": [], "witness_recant_count": 0,
        "forced_unlawful_admit": False, "court_turns": [],
    }
    proof, pl = compute_proof(st, court, cfg)
    court["proof"], court["proof_lawful"] = proof, pl
    st["court"] = court
    st["arrest_id"] = arrest_id
    st["arrested_name"] = defendant_name
    st["phase"] = "trial"
    st["seq"] = int(st.get("seq", 0)) + 1
    return st, {"ok": True, "court": court}


DIALOGUE_TRIAL_ACTIONS = {
    "t_question_defendant", "t_present_evidence", "t_cross_examine",
    "t_summon_witness", "t_pressure", "t_induce", "t_judge_gag_defense",
    "t_judge_bench_admit", "t_judge_burden_shift",
}


def public_court_turn(t):
    return {k: copy.deepcopy(t[k]) for k in (
        "seq", "turn_no", "action_id", "action_zh", "speaker_role", "speaker_name",
        "player_said", "replies", "mood", "eids_used", "program_note", "fallback", "ts", "proof_after", "turn_seq", "mode",
    ) if k in t}


def public_court_state(state, case_dict, law_context, cfg=None):
    cfg = cfg or {}
    court = state.get("court") or {}
    proof, proof_lawful = compute_proof(state, court, cfg)
    power = judge_power_availability(case_dict, law_context)
    iron = int(cfg.get("crime_iron_proof_threshold", 60))
    early = early_verdict_turn(court, cfg)
    mx = max_court_turns(court, cfg)
    turns_done = int(court.get("turns_done") or 0)
    accused = find_suspect(case_dict, state.get("arrest_id"))
    import crime_health as CH
    import crime_rooms as CR
    from crime_game import _TIER_ZH, _build_sentencing_menu, build_sentencing_config
    _tiers, menu = _build_sentencing_menu(case_dict)
    sid = state.get("arrest_id") or ""
    sentencing = {}
    if sid in menu:
        for tk, td in menu[sid].items():
            sentencing[tk] = {"label": _TIER_ZH.get(tk, tk), "steps": [
                dict(st, sentence=str(st.get("sentence") or "").replace("犯罪" + "嫌疑人", "被告"))
                for st in td["steps"]
            ]}
    else:
        sentencing = {tk: {"label": _TIER_ZH.get(tk, tk), "steps": []} for tk in _tiers}
    sentencing_config = build_sentencing_config(case_dict, accused=accused)

    h_root = state.get("health") or {}
    h_sus = h_root.get("suspects") or {}
    h_wits = h_root.get("witnesses") or {}
    victim_p = ((case_dict.get("people") or {}).get("victim") or {})
    victim_inspected = bool(h_root.get("victim_inspected") or state.get("autopsy_done") or state.get("specialist_done"))
    health_cards = {
        "victim": CH.public_health_card(
            h_root.get("victim"), inspected=victim_inspected,
            name=victim_p.get("name") or "事主",
            role_zh=CR.short_role_zh(victim_p, default="受害者"),
        ) if h_root.get("victim") else None,
        "defendant": CH.public_health_card(
            h_sus.get(sid), inspected=True,
            name=(accused or {}).get("name") or court.get("defendant_name") or "",
            role_zh="在押被告",
        ) if (accused and sid and sid != "unsolved") else None,
        "witnesses": [
            CH.public_health_card(
                h_wits.get(w.get("id")), inspected=True,
                name=w.get("name") or "证人",
                role_zh=CR.short_role_zh(w, default="街坊"),
            )
            for w in (state.get("witnesses") or [])
        ],
    }

    import crime_rooms as CR
    expert_prof = expert_profile_for_case(case_dict, law_context)
    is_corpse = CR.case_harm_level(case_dict) == "corpse"
    actions = []
    for spec in TRIAL_SPECS:
        av = trial_action_availability(spec, state, case_dict, law_context, cfg)
        item = {k: spec[k] for k in (
            "id", "name", "desc", "min_turn",
            "uses_topic", "uses_free_text", "target_kind", "evidence_kind", "extra_field", "quick_exec",
        ) if k in spec}
        if spec["id"] == "t_summon_witness" and not is_corpse:
            item["name"] = f"传唤证人或{expert_prof['role_zh']}"
            item["desc"] = f"传证人到堂具结作证，或传{expert_prof['role_zh']}（{expert_prof['name']}）就专业勘验作背书。"
        item.update(av)
        if spec.get("judge_power"):
            item["power_reason"] = power[spec["judge_power"]][1]
        actions.append(item)

    excluded_set = set(court.get("excluded_eids") or [])
    by_eid = {e["eid"]: e for e in state.get("evidence_list") or []}
    presented = []
    for eid in court.get("presented_eids") or []:
        e = by_eid.get(eid)
        if e:
            pe = dict(CR.public_evidence(e))
            pe["ruled_excluded"] = eid in excluded_set and not e.get("admitted_override")
            pe["unlawful_ev"] = not e.get("lawful")
            presented.append(pe)
    presented_set = set(court.get("presented_eids") or [])
    evidence_all = []
    for e in state.get("evidence_list") or []:
        pe = CR.public_evidence(e)
        pe["presented"] = e["eid"] in presented_set
        pe["ruled_excluded"] = e["eid"] in excluded_set and not e.get("admitted_override")
        pe["unlawful_ev"] = not e.get("lawful")
        evidence_all.append(pe)

    defendant_stmts = []
    if accused and state.get("arrest_id") in (state.get("suspects_state") or {}):
        defendant_stmts = [CR.public_statement(s) for s in state["suspects_state"][state["arrest_id"]].get("statements") or []][-8:]

    summon_targets = [
        {"id": w.get("id") or f"w{i}",
         "label": f"{w.get('name') or '证人'}（{CR.short_role_zh(w, default='街坊')}）"}
        for i, w in enumerate(state.get("witnesses") or [])
    ]
    summon_targets.append({"id": "expert", "label": expert_prof["court_label"]})

    pressure_targets = []
    present_targets = []
    def_name = court.get("defendant_name") or (accused or {}).get("name") or ""
    if accused and sid and sid != "unsolved":
        pressure_targets.append({"id": sid, "label": f"被告 · {def_name}（施压逼供，证明力≥35有望松口）"})
        present_targets.append({"id": sid, "label": f"被告 · {def_name}"})
    present_targets.append({"id": "defense", "label": f"刑名讼师 · {court.get('counsel_name') or '讼师'}"})
    for i, w in enumerate(state.get("witnesses") or []):
        wid = w.get("id") or f"w{i}"
        wname = w.get("name") or "证人"
        wrole = CR.short_role_zh(w, default="街坊")
        pressure_targets.append({"id": wid, "label": f"证人 · {wname}（{wrole} · 慎用，易致翻供）"})
        present_targets.append({"id": wid, "label": f"证人 · {wname}（{wrole}）"})

    return {
        "phase": state.get("phase") or "trial",
        "turns_done": turns_done,
        "max_turns": mx,
        "base_turns": int(cfg.get("crime_court_turns", 12)),
        "early_turn": early,
        "can_verdict": turns_done >= early,
        "iron_proof": iron,
        "arrest_id": state.get("arrest_id") or "",
        "arrested_name": court.get("defendant_name") or "",
        "summon_targets": summon_targets,
        "pressure_targets": pressure_targets,
        "present_targets": present_targets,
        "expert_profile": {"name": expert_prof["name"], "role_zh": expert_prof["role_zh"], "court_label": expert_prof["court_label"]},
        "court_roster": {
            "defendant": {"name": court.get("defendant_name") or "", "role_zh": CR.short_role_zh(accused or {"role_zh": court.get("defendant_role_zh")}, name=court.get("defendant_name"), default="在押被告"), "color": "ink"},
            "defense": {"name": court.get("counsel_name") or "", "role_zh": "刑名讼师", "color": "teal"},
            "prosecutor": {"name": court.get("prosecutor_name") or "", "role_zh": "控方刑名幕友", "color": "crimson"},
            "expert": {"name": expert_prof["name"], "role_zh": expert_prof["role_zh"], "color": "indigo"},
            "plaintiff": {"name": court.get("plaintiff_name") or "", "role_zh": court.get("plaintiff_title") or "苦主", "color": "brown"},
            "gentry": {"names": court.get("gentry_names") or [], "elder": court.get("elder_name") or "", "color": "violet"},
        },
        "bars": {
            "proof": proof, "proof_lawful": proof_lawful,
            "defense_power": clamp(court.get("defense_power") or 0),
            "gentry": clamp(court.get("gentry") or 0),
            "order": clamp(court.get("order") or 0),
        },
        "presented_evidence": presented,
        "evidence": evidence_all,
        "defendant_statements": defendant_stmts,
        "defendant_has_alibi": bool(accused and (state.get("suspects_state", {}).get(state.get("arrest_id"), {}).get("alibi_verified"))),
        "flags": {
            "open_court": court.get("open_court"),
            "open_court_set": bool(court.get("open_court_set")),
            "authoritarian_used": bool(court.get("authoritarian_used")),
            "extend_used": bool(court.get("extend_used")),
            "gag_uses": int(court.get("gag_uses") or 0),
            "bench_admit_uses": int(court.get("bench_admit_uses") or 0),
            "burden_shift_used": bool(court.get("burden_shift_used")),
            "recess_used": int(court.get("recess_used") or 0),
            "defense_rebuttal_done": bool(court.get("defense_rebuttal_done")),
            "rebuttal_active": bool(court.get("defense_rebuttal_done") and court.get("rebuttal_penalty", 0) > 0),
        },
        "sentencing_menu": sentencing,
        "sentencing_config": sentencing_config,
        "health_cards": health_cards,
        "topics_court": list(TOPICS_COURT),
        "actions": actions,
        "court_turns": [public_court_turn(t) for t in court.get("court_turns") or []],
    }


def trial_action_availability(spec, state, case_dict, law_context, cfg=None):
    cfg = cfg or {}
    c = state.get("court") or {}
    turns_done = int(c.get("turns_done") or 0)
    aid = spec["id"]
    ok, why = True, ""
    mx = max_court_turns(c, cfg)
    if turns_done >= mx:
        ok, why = False, "堂期已满，请落槌宣判"
    elif turns_done < int(spec.get("min_turn") or 0):
        ok, why = False, f"开庭满 {spec['min_turn']} 轮后可用"
    elif aid == "t_open_court" and (c.get("open_court_set") or turns_done >= 3):
        ok, why = False, "公开或秘密审理须于开庭前三轮内定夺"
    elif aid == "t_extend_court" and c.get("extend_used"):
        ok, why = False, "本案堂期已延过一次"
    elif aid == "t_gentry_sound" and int(c.get("gentry_sound_used") or 0) >= 2:
        ok, why = False, "士绅与苦主已安抚妥当（限两次）"
    elif aid == "t_recess_check" and int(c.get("recess_used") or 0) >= int(cfg.get("crime_court_recess_max", 2)):
        ok, why = False, "休庭核验次数已尽"
    elif spec.get("judge_power"):
        avail_map = judge_power_availability(case_dict, law_context)
        p_ok, p_why = avail_map[spec["judge_power"]]
        if not p_ok:
            ok, why = False, p_why
        elif aid == "t_judge_gag_defense" and int(c.get("gag_uses") or 0) >= 2:
            ok, why = False, "禁言讼师已用满两次"
        elif aid == "t_judge_bench_admit" and int(c.get("bench_admit_uses") or 0) >= 2:
            ok, why = False, "强采瑕疵供证已用满两次"
        elif aid == "t_judge_burden_shift" and c.get("burden_shift_used"):
            ok, why = False, "倒置举证已用过一次"
    elif aid == "t_present_evidence":
        if not state.get("evidence_list"):
            ok, why = False, "尚无证物可呈堂"
    elif aid == "t_objection_rule":
        if not state.get("evidence_list"):
            ok, why = False, "尚无证物可裁定"
    if ok:
        accused_id = state.get("arrest_id") or ""
        has_defendant = bool(accused_id and accused_id != "unsolved" and find_suspect(case_dict, accused_id))
        if not has_defendant:
            if aid in ("t_question_defendant", "t_induce", "t_judge_burden_shift"):
                ok, why = False, "本庭为悬案审理，无在押被告"
            elif aid == "t_pressure" and not (state.get("witnesses") or []):
                ok, why = False, "堂下无在押被告与可施压证人"
    return {"visible": True, "enabled": ok, "lock_reason": why}


def _recent_court_exchanges(court, n=8):
    out = []
    for t in (court.get("court_turns") or [])[-n:]:
        reps = t.get("replies") or []
        parts = []
        for r in reps:
            if not isinstance(r, dict):
                continue
            txt = str(r.get("text") or "").strip()
            if not txt:
                continue
            rn = str(r.get("speaker_name") or "").strip()
            parts.append(f"{rn}：{txt}" if rn else txt)
        reply_joined = " | ".join(parts)[:240]
        who = t.get("speaker_name") or t.get("action_zh") or "堂上"
        said = str(t.get("player_said") or t.get("action_zh") or "")[:160]
        out.append({
            "round": t.get("turn_no"),
            "speaker": str(who)[:24],
            "said": said,
            "reply": reply_joined,
        })
    return out


def _build_recon_carryover(state, case_dict, cast_items, law_context=None):
    """跨阶段记忆：把侦查阶段与本轮出场角色相关的关键事实、认罪记录与验尸细节带入公堂。"""
    import crime_rooms as CR
    import crime_health as CH
    lines = []
    inv = state.get("investigation_turns") or []
    arrest_id = state.get("arrest_id") or ""
    acc_name = (state.get("court") or {}).get("defendant_name") or ""
    cast_roles = {it.get("speaker_role") for it in (cast_items or [])}
    cast_names = {it.get("speaker_name") for it in (cast_items or []) if it.get("speaker_name")}

    if ("defendant" in cast_roles or acc_name in cast_names) and arrest_id and arrest_id != "unsolved":
        sst = (state.get("suspects_state") or {}).get(arrest_id) or {}
        if sst.get("confessed"):
            lines.append(f"【侦查认罪】被告{acc_name}此前在侦讯中已经合法认罪画押，供认作案经过。")
        elif sst.get("torture_confessed"):
            lines.append(f"【侦查逼供】被告{acc_name}此前在逼供之下曾松口供出藏物处线索。")
        if sst.get("alibi_refuted"):
            lines.append(f"【谎言被戳】被告{acc_name}此前自报的不在场说辞，已在侦查阶段遭实名证人或查验戳穿。")
        if int(state.get("torture_marks_count") or 0) > 0:
            lines.append(f"【明刑留痕】被告{acc_name}在侦查期间曾受明刑，体表留有外伤（讼师可在堂上据理质疑）。")
        def_turns = [t for t in inv if t.get("target_id") == arrest_id or (acc_name and t.get("speaker_name") == acc_name)][-3:]
        for t in def_turns:
            p = CR._extract_clean_player_line(t.get("player_said"), t.get("action_zh") or "", 100)
            r = CR._format_turn_replies(t.get("replies"), 120)
            lines.append(f"侦查前情（{acc_name}）：{p} → {r}")

    if ("coroner" in cast_roles or "expert" in cast_roles):
        autopsy_evs = [e for e in (state.get("evidence_list") or []) if e.get("tag") in ("autopsy_report", "tox_refined", "tool_binding")]
        for ae in autopsy_evs[:3]:
            lines.append(f"侦查鉴验笔录「{ae.get('label')}」：{str(ae.get('fact_text') or '')[:160]}")
        h_root = state.get("health") or {}
        if h_root.get("victim") and (h_root.get("victim_inspected") or state.get("autopsy_done") or state.get("specialist_done")):
            ws = CH.health_forensic_summary(h_root["victim"])
            if ws:
                lines.append(f"验尸部位伤痕：{ws}")

    if "witness" in cast_roles:
        for w in state.get("witnesses") or []:
            wn = w.get("name") or ""
            if wn not in cast_names:
                continue
            if w.get("assaulted"):
                lines.append(f"【证人遇袭】证人{wn}在侦查期间曾遭不明歹人暗算企图堵口。")
            wt = [t for t in inv if t.get("target_id") == w.get("id") or t.get("speaker_name") == wn][-2:]
            for t in wt:
                r = CR._format_turn_replies(t.get("replies"), 140)
                lines.append(f"侦查证言（{wn}）：{r}")
    return lines[:8]


def _build_cast_health_notes(state, cast_items):
    """提取本轮出场角色的 RimWorld 伤痛状态摘要，供公堂 LLM 自然反应疼痛。"""
    import crime_health as CH
    notes = []
    h_root = state.get("health") or {}
    h_sus = h_root.get("suspects") or {}
    h_wits = h_root.get("witnesses") or {}
    arrest_id = state.get("arrest_id") or ""
    seen = set()
    for it in (cast_items or []):
        role = it.get("speaker_role")
        name = it.get("speaker_name") or ""
        if (role, name) in seen:
            continue
        seen.add((role, name))
        if role == "defendant" and arrest_id in h_sus:
            nt = CH.health_prompt_note(h_sus[arrest_id], role_zh=f"被告{name}")
            if nt:
                notes.append(nt)
        elif role == "witness":
            w_obj = next((w for w in (state.get("witnesses") or []) if w.get("name") == name), None)
            if w_obj and w_obj.get("id") in h_wits:
                nt = CH.health_prompt_note(h_wits[w_obj["id"]], role_zh=f"证人{name}")
                if nt:
                    notes.append(nt)
        elif role == "defense" and arrest_id in h_sus:
            ev = CH.evaluate_health(h_sus[arrest_id])
            if ev.get("has_external_marks"):
                notes.append(f"讼师所见：被告体表存在明显刑讯外伤（疼痛 {ev['pain_pct']}%，{ev['pain_label']}），可在辩护中依法提起质疑。")
    return notes


def _case_facts_for_court(state, case_dict):
    c = case_dict.get("case") or {}
    v = (case_dict.get("people") or {}).get("victim") or {}
    return {
        "crime_zh": c.get("crime_zh") or "刑案",
        "place": c.get("place") or "本地",
        "time": f"{c.get('season') or ''}{c.get('time') or ''}",
        "scene": c.get("scene") or "",
        "victim_name": v.get("name") or "事主",
        "defendant_name": (state.get("court") or {}).get("defendant_name") or "",
    }


def _pack_trial_res(st, res_in, action_zh, player_said, speaker_role, speaker_name,
                    llm_mode, program_note, replies, allowed_facts, required_points,
                    eids_used=None, mood="平稳", truth_note="", extra_replies=None):
    court = st["court"]
    role_name = speaker_name
    role_label = ROLE_META.get(speaker_role, ROLE_META["clerk"])["name_zh"]
    if speaker_role == "defense":
        role_label = "刑名讼师"
    return {
        "ok": True, "action_id": res_in["action_id"], "action_zh": action_zh,
        "player_said": player_said, "speaker_role": speaker_role,
        "speaker_role_zh": role_label, "speaker_name": role_name,
        "llm_mode": llm_mode, "program_note": program_note,
        "local_replies": replies, "mood": mood,
        "allowed_facts": allowed_facts, "required_points": required_points,
        "eids_used": list(eids_used or []), "turn_no": court["turns_done"],
        "recent_exchanges": _recent_court_exchanges(court),
        "case_facts": _case_facts_for_court(st, {}),
        "extra_replies": list(extra_replies or []),
        "_truth_note": truth_note,
    }


def _court_slot_idx(topic):
    t = str(topic or "")
    if "财物" in t or "财货" in t:
        return 1
    if "旧怨" in t or "关系" in t:
        return 2
    return 0


def _witness_info_for_suspect(state, arrest_id, sus_st):
    """提取被告在 _truth 中绑定的实名证人与声称落脚处所，供公堂各行动复用。"""
    tr = (sus_st or {}).get("_truth") or {}
    wid = str(tr.get("alibi_witness_id") or "")
    w_obj = next((w for w in (state.get("witnesses") or []) if w.get("id") == wid), None)
    wname = str((w_obj or {}).get("name") or tr.get("alibi_witness_name") or "").strip()
    wrole = str((w_obj or {}).get("role_zh") or tr.get("alibi_witness_role") or "证人").strip()
    wspot = str((w_obj or {}).get("spot") or "").strip()
    is_honest = tr.get("truth_mode") == "honest"
    if not wspot:
        wspot = str(tr.get("actual_spot") or "").strip() if is_honest else ""
    slots = tr.get("slots") or []
    time_claim = str((slots[0].get("claim_text") if slots else "") or "").strip()
    return {
        "wid": wid, "name": wname, "role_zh": wrole, "spot": wspot,
        "time_claim": time_claim, "is_honest": is_honest,
    }


def _witness_roster_brief(state):
    import crime_rooms as CR
    return [
        {"name": str(w.get("name") or ""), "role_zh": CR.short_role_zh(w, default="街坊"),
         "spot": str(w.get("spot") or "")}
        for w in (state.get("witnesses") or []) if w.get("name")
    ]


def step_trial(state, req, case_dict, law_context, cfg=None):
    cfg = cfg or {}
    req = dict(req or {})
    aid = str(req.get("action_id") or "")
    spec = TRIAL_ACTION_MAP.get(aid)
    if not spec:
        return state, {"ok": False, "error": "未知的庭审行动"}
    if state.get("phase") != "trial" or not state.get("court"):
        return state, {"ok": False, "error": "当前不在庭审阶段"}
    av = trial_action_availability(spec, state, case_dict, law_context, cfg)
    if not av["enabled"]:
        return state, {"ok": False, "error": av["lock_reason"]}

    st = copy.deepcopy(state)
    c = st["court"]
    import crime_rooms as CR
    free_text = CR.clean_free_text(req.get("free_text"), int(cfg.get("crime_turn_free_text_max_chars", 120)))
    topic = str(req.get("topic") or TOPICS_COURT[0])
    if topic not in TOPICS_COURT:
        topic = TOPICS_COURT[0]
    arrest_id = state.get("arrest_id") or ""
    accused = find_suspect(case_dict, arrest_id)
    acc_name = c.get("defendant_name") or (accused or {}).get("name") or "被告"
    culprit = find_culprit(case_dict)
    culprit_id = culprit.get("id")
    acc_is_culprit = bool(accused and culprit_id and arrest_id == culprit_id)
    sus_st = (st.get("suspects_state") or {}).get(arrest_id) or {}
    tr = sus_st.get("_truth") or {}
    truth_mode = tr.get("truth_mode") or ("lying" if acc_is_culprit else "honest")
    open_pub = c.get("open_court") != "秘密"
    def_alibi = _witness_info_for_suspect(st, arrest_id, sus_st) if accused else {}
    alibi_anchor = ""
    if def_alibi.get("name"):
        spot_part = f"在{def_alibi['spot']}" if def_alibi.get("spot") else ""
        alibi_anchor = f"被告自报不在场处所与实名证人：{spot_part}，证人为{def_alibi['role_zh']}{def_alibi['name']}"
    prior_confessed = bool(
        accused and (
            st.get("torture_stash_lead_sid") == arrest_id
            or any(e.get("subject_id") == arrest_id and e.get("tag") in ("stash_lead", "plea_confession", "confessed_stash")
                   for e in (st.get("evidence_list") or []))
        )
    )

    replies = []
    extra_replies = []
    facts = []
    points = []
    eids_used = []
    program_note = ""
    mood = "平稳"
    speaker_role = "defendant"
    speaker_name = acc_name
    llm_mode = "dialogue" if aid in DIALOGUE_TRIAL_ACTIONS else "program"
    player_said = ""
    defendant_is_telling_truth = (truth_mode == "honest")

    if aid == "t_question_defendant":
        player_said = f"本堂问你：{topic}一节，从实说来。"
        if free_text:
            player_said += free_text
        slot_idx = _court_slot_idx(topic)
        slots = tr.get("slots") or []
        slot = slots[slot_idx] if slot_idx < len(slots) else {}
        claim_txt = str(slot.get("claim_text") or "").strip()
        lie_hint = bool(acc_is_culprit) and (truth_mode == "lying")
        is_confessed = bool(sus_st.get("confessed"))
        is_torture_conf = bool(sus_st.get("torture_confessed"))
        def_wit_id = str(def_alibi.get("wid") or "")
        refuted_in_court = bool(
            sus_st.get("alibi_refuted")
            or (def_wit_id and def_wit_id in (c.get("summoned_ids") or []) and any(
                w.get("id") == def_wit_id and w.get("refutes_culprit_sid") == arrest_id
                for w in (st.get("witnesses") or [])
            ))
            or any(
                e.get("eid") in (c.get("presented_eids") or [])
                and e.get("tag") == "timeline_conflict"
                and e.get("subject_id") == arrest_id
                for e in (st.get("evidence_list") or [])
            )
        )
        if is_confessed:
            local_txt = f"回大人，小的前头在班房里已经画押全认了……如今在堂上再问{topic}，小的不敢再撒谎。"
            mood = "松动"
            facts_extra = [f"重要前情：被告{acc_name}此前在侦讯中已经合法认罪画押；当庭应承接已认罪前情作答（悔罪交代细节或辩称一时糊涂）"]
            pts_extra = ["承接侦查已经认罪的前情，就本轮话题交代悔意或细节，自然推进对话"]
        elif is_torture_conf:
            local_txt = f"大人……小的前头受不住逼问已经招出那处地方了，{topic}一节小的实不知再怎么辩……"
            mood = "慌张"
            facts_extra = [f"重要前情：被告{acc_name}在侦讯逼供下已供出藏物处线索；当庭承接该前情作答，可畏惧痛楚求情或试图申辩"]
            pts_extra = ["承接先前已在逼供下松口的前情，带出疼痛畏惧与求情口吻"]
        elif refuted_in_court and slot_idx == 0:
            w_label = f"{def_alibi.get('role_zh','')}{def_alibi.get('name','')}".strip() or "证人"
            local_txt = f"（额头沁汗）这……{w_label}既说那晚没瞧见小的，许是小的慌神记岔了时辰……"
            mood = "慌张"
            facts_extra = [f"重要前情：{w_label}已经否认案发时见过被告{acc_name}，先前不在场说辞已被证伪；被告须改口辩解记错或支吾应对"]
            pts_extra = [f"承认{w_label}既已否认见过自己，改口辩称记错或心虚发虚"]
        else:
            if claim_txt:
                local_txt = claim_txt
            elif lie_hint and def_alibi.get("name"):
                local_txt = f"案发那段辰光我一直待在{def_alibi['spot'] or '外头'}，不信您去问{def_alibi['role_zh']}{def_alibi['name']}，他见着我了。"
            elif lie_hint:
                local_txt = f"与{topic}相干的事小的实不知情，当日另有去处。"
            else:
                local_txt = f"{topic}的事小的记得清楚，当日确如先前所说，句句属实。"
            mood = "戒备" if lie_hint else ("委屈" if not acc_is_culprit else "平静")
            facts_extra = []
            pts_extra = []
        if lie_hint and not is_confessed:
            ref_tags = list(slot.get("refute_tags") or (["lie_timeline"] if slot_idx in (0, 2) else ["network_trace"]))
        else:
            ref_tags = []
        CR._new_statement(st, arrest_id, topic, local_txt, lawful=True, slot_id=slot.get("slot_id") or "", refute_tags=ref_tags) if arrest_id else None
        speaker_role, speaker_name = "defendant", acc_name
        replies = [{"speaker_role": speaker_role, "speaker_name": speaker_name, "text": local_txt}]
        facts = [f"被告{acc_name}被问及{topic}", f"被告实名供述口径：{local_txt}"] + facts_extra
        if alibi_anchor and not is_confessed and not refuted_in_court:
            facts.append(alibi_anchor)
        if prior_confessed and not is_confessed and not is_torture_conf:
            facts.append("被告此前在侦讯中曾留有供认或藏物线索记录；若其当庭翻供辩白，仍围绕自报处所与实名证人作答")
        if pts_extra:
            points = pts_extra
        elif slot_idx == 0 and def_alibi.get("name"):
            points = [
                f"以被告第一人称回应{topic}话题，口吻与当前心防状态相称",
                f"提及证人时直接报出{def_alibi['role_zh']}{def_alibi['name']}与{def_alibi['spot'] or '所报处所'}",
            ]
        else:
            points = [f"以被告第一人称回应{topic}话题，供述事实与给定实名口径保持一致"]
        program_note = f"被告就「{topic}」作答，供词已记入堂录。"

    elif aid == "t_present_evidence":
        ev = find_ev(st, req.get("evidence_id"))
        if not ev:
            return state, {"ok": False, "error": "请选择要出示的证物"}
        eid = ev["eid"]
        if eid not in c["presented_eids"]:
            c["presented_eids"].append(eid)
        target = str(req.get("target_id") or arrest_id or "defendant").strip()
        c["presented_pairs"].append({"eid": eid, "target_id": target})
        eids_used = [eid]
        hit = (ev.get("tag") in CR.CONFRONT_CONFLICT_TAGS or (ev.get("tag") == "torture_confession" and ev.get("subject_id") == arrest_id)) \
            and (not ev.get("subject_id") or ev.get("subject_id") == arrest_id)
        if hit:
            c["contra_court"] = int(c.get("contra_court") or 0) + 1
            c["defense_power"] = clamp(c["defense_power"] - 12)
            program_note = f"「{ev['label']}」当庭对质奏效，控方矛盾命中 +1。"
        else:
            program_note = f"已呈示「{ev['label']}」，待进一步质证勾连。"
        w_target = next((x for x in st.get("witnesses") or [] if (x.get("id") or x.get("wid")) == target), None)
        if target == "defense":
            counsel_name = c.get("counsel_name") or "刑名讼师"
            player_said = f"呈上证物「{ev['label']}」，请刑名讼师{counsel_name}当堂验看质辩。"
            if free_text:
                player_said += free_text
            speaker_role, speaker_name = "defense", counsel_name
            mood = "戒备" if hit else "平静"
            local_txt = (f"这件「{ev['label']}」……请大人容小民细核其来历与手续是否完备。" if hit
                         else f"启禀大人，仅凭「{ev['label']}」尚不足以径定被告之罪。")
            target_desc = f"刑名讼师{counsel_name}"
        elif w_target is not None:
            wname = w_target.get("name") or "证人"
            player_said = f"呈上证物「{ev['label']}」，请证人{wname}当堂辨认。"
            if free_text:
                player_said += free_text
            speaker_role, speaker_name = "witness", wname
            mood = "松动" if hit else "平静"
            local_txt = (f"小人认得，这「{ev['label']}」确与当日所见情形对得上。" if hit
                         else f"回大人，小人瞧着这「{ev['label']}」实在认不真切。")
            target_desc = f"证人{wname}"
        else:
            player_said = f"呈上证物「{ev['label']}」，请被告{acc_name}当堂验看。"
            if free_text:
                player_said += free_text
            speaker_role, speaker_name = "defendant", acc_name
            if hit:
                mood = "慌张" if acc_is_culprit else "含糊"
                local_txt = (f"这……{ev['label']}怎会在此……容小人细想。" if acc_is_culprit
                             else f"这证物小人也解释不清来历，但案发时小人确不在现场。")
            else:
                mood = "平静" if not acc_is_culprit else "戒备"
                local_txt = f"这{ev['label']}与小人何干？堂上诸位明鉴。"
            target_desc = f"被告{acc_name}"
        replies = [{"speaker_role": "clerk", "speaker_name": "堂上刑房书办", "text": f"证物「{ev['label']}」已验明正身入卷。"},
                   {"speaker_role": speaker_role, "speaker_name": speaker_name, "text": local_txt}]
        facts = [f"证物名称：{ev['label']}", f"证物内容：{ev['fact_text']}", f"呈堂对象：{target_desc}", f"呈堂结果：{'与供词冲突' if hit else '尚待进一步质证'}"]
        if speaker_role == "defendant" and alibi_anchor:
            facts.append(alibi_anchor)
        elif w_target is not None:
            if w_target.get("refutes_culprit_sid") == arrest_id:
                facts.append(f"证人{w_target.get('name')}证伪被告{acc_name}：当日在{w_target.get('spot') or '所守处所'}未曾见过{acc_name}")
            elif w_target.get("clears_sid") == arrest_id:
                facts.append(f"证人{w_target.get('name')}证实被告{acc_name}当日确在{w_target.get('spot') or '所守处所'}")
            elif w_target.get("clears_sid"):
                facts.append(f"证人{w_target.get('name')}所见之人系{w_target.get('clears_name')}（{w_target.get('spot') or ''}），对被告{acc_name}当时行踪并无所见")
        points = [f"控方简述证物要点，{target_desc}当场作一句回应或神色反应"]

    elif aid == "t_cross_examine":
        ev = find_ev(st, req.get("evidence_id")) if req.get("evidence_id") else None
        if not ev:
            for pe_id in c.get("presented_eids") or []:
                cand = find_ev(st, pe_id)
                if cand and cand.get("tag") in CR.CONFRONT_CONFLICT_TAGS and not any(pe_id in (t.get("eids_used") or []) for t in (c.get("court_turns") or [])[-3:]):
                    ev = cand
                    break
        player_said = f"被告！方才所言与堂上呈证岂能两相吻合？你且解释清楚！"
        if ev:
            player_said += f"（举起「{ev['label']}」）"
        if free_text:
            player_said += free_text
        stmts = sus_st.get("statements") or []
        ref_tags_ev = set(ev.get("refute_tags") or []) if ev else set()
        if ev:
            ref_tags_ev.add(ev.get("tag") or "")
        matched_stmt = None
        for s in stmts:
            if not s.get("exposed") and ref_tags_ev & set(s.get("refute_tags") or []):
                matched_stmt = s
                break
        hit = bool(ev and (ev.get("tag") in CR.CONFRONT_CONFLICT_TAGS or matched_stmt)) and (not ev.get("subject_id") or ev.get("subject_id") == arrest_id or acc_is_culprit)
        eids_used = [ev["eid"]] if ev else []
        if hit:
            if matched_stmt:
                matched_stmt["exposed"] = True
            c["cross_hits"] = int(c.get("cross_hits") or 0) + 1
            c["contra_court"] = int(c.get("contra_court") or 0) + 1
            c["defense_power"] = clamp(c["defense_power"] - 14)
            if c.get("rebuttal_penalty", 0) > 0 and c.get("rebuttal_fake"):
                c["proof_penalty"] = max(0, c["proof_penalty"] - c["rebuttal_penalty"])
                c["rebuttal_penalty"] = 0
            mood = "松动" if not acc_is_culprit else "慌张"
            local_txt = f"小人……小人先前确有一处记岔了，那日行踪容我再想……" if acc_is_culprit else "大人明鉴，这其中必有误会！"
            program_note = "交叉质询戳中供词破绽！辩方声势受挫，呈堂证明力上升。"
        else:
            c["missteps"] = int(c.get("missteps") or 0) + 1
            c["defense_power"] = clamp(c["defense_power"] + 3)
            c["order"] = clamp(c["order"] - 3)
            mood = "平静"
            local_txt = "大人明鉴，小人供词句句属实。"
            program_note = "质询未扣住实证缝隙，辩方气势稍振。"
        speaker_role, speaker_name = "defendant", acc_name
        replies = [{"speaker_role": "defendant", "speaker_name": acc_name, "text": local_txt}]
        facts = [f"质证结果：{'戳中矛盾' if hit else '未戳中矛盾'}", f"证物：{(ev or {}).get('label') or '堂上口供'}", f"被告回应：{local_txt}"]
        if alibi_anchor:
            facts.append(alibi_anchor)
        points = ["写一句被告被质询后的神态与应答，再接一句讼师或幕友的短评"]

    elif aid == "t_summon_witness":
        tid = str(req.get("target_id") or "w0")
        wits = st.get("witnesses") or []
        if tid in ("expert", "coroner", "coroner_room"):
            expert_prof = expert_profile_for_case(case_dict, law_context)
            player_said = f"传{expert_prof['role_zh']}{expert_prof['name']}到堂，当庭覆验具结。"
            if free_text:
                player_said += free_text
            has_spec = bool(st.get("autopsy_done") or st.get("specialist_done")) or any(e.get("axis") == "means" for e in st.get("evidence_list") or [])
            import crime_health as CH
            bp_ex = CR._build_case_clues(case_dict)
            h_root = st.get("health") or {}
            wound_sum = CH.health_forensic_summary(h_root.get("victim")) if (h_root.get("victim") and (h_root.get("victim_inspected") or st.get("autopsy_done") or st.get("specialist_done"))) else ""
            tool_desc = f"器物特征贴合「{bp_ex['cul_tool_str']}」" if bp_ex.get("cul_tool_str") else "物证与案情要点对应"
            wound_clause = f"，验明部位创伤：{wound_sum}" if wound_sum else f"，{tool_desc}"
            rep_ev = CR._new_evidence(
                st, "means", f"{expert_prof['role_zh']}堂上覆验笔录",
                f"{expert_prof['role_zh']}{expert_prof['name']}当庭复述专业勘验所得{wound_clause}。",
                strength=2 if has_spec else 1, subject_id=arrest_id,
                tag="expert_court", lawful=True, reliability=89, refute_tags=["lie_timeline"],
            )
            if rep_ev["eid"] not in c["presented_eids"]:
                c["presented_eids"].append(rep_ev["eid"])
            eids_used = [rep_ev["eid"]]
            is_corpse = CR.case_harm_level(case_dict) == "corpse"
            speaker_role = "coroner" if is_corpse else "expert"
            speaker_name = expert_prof["name"]
            local_txt = f"回大人，小人（{expert_prof['role_zh']}）已将专业检验逐项核明{wound_clause}，与堂上呈证相合，具结画押。"
            replies = [{"speaker_role": speaker_role, "speaker_name": speaker_name, "text": local_txt}]
            facts = [f"{expert_prof['role_zh']}当庭证言：{rep_ev['fact_text']}", f"{expert_prof['name']}已具结画押"]
            if wound_sum:
                facts.append(f"原卷验尸伤痕部位：{wound_sum}")
                points = [f"严格依据原卷验尸伤痕部位（{wound_sum[:60]}）与凶器特征作答"]
            program_note = f"{expert_prof['role_zh']}{expert_prof['name']}上堂覆验，新增专业证言一份。"
            c["procedural_checks"] = int(c.get("procedural_checks") or 0) + 1
        else:
            w = next((x for x in wits if x.get("id") == tid or x.get("wid") == tid), wits[0] if wits else None)
            if not w:
                return state, {"ok": False, "error": "证人不在名册内"}
            wid = w.get("id") or w.get("wid")
            repeat = wid in (c.get("summoned_ids") or [])
            if wid not in c["summoned_ids"]:
                c["summoned_ids"].append(wid)
            wname = w.get("name") or "证人"
            player_said = f"传证人{wname}到堂，当堂具结作证。"
            if free_text:
                player_said += free_text
            fear = int(w.get("fear") or 40)
            nervous = fear >= 65 or int(c.get("witness_fear_spike") or 0) > 0
            fact_txt = w.get("base_fact") or w.get("fact") or "案发时曾在附近街面见到可疑人影往来。"
            w_refutes_def = bool(arrest_id and w.get("refutes_culprit_sid") == arrest_id)
            w_clears_def = bool(arrest_id and w.get("clears_sid") == arrest_id)
            w_clears_other = bool(w.get("clears_sid") and w.get("clears_sid") != arrest_id)
            if w_refutes_def and not nervous:
                w_ev_tag, w_ev_subj, w_ev_kind, w_ev_ref = "timeline_conflict", arrest_id, "clue", ["lie_timeline", "timeline_conflict"]
            elif w_clears_def or w_clears_other:
                w_ev_tag, w_ev_subj, w_ev_kind, w_ev_ref = "alibi_hint", w.get("clears_sid") or "", "alibi_hint", []
            else:
                w_ev_tag = "witness_testimony" if not nervous else "witness_shaky"
                w_ev_subj = arrest_id if w.get("points_to_arrest") else ""
                w_ev_kind = "clue"
                w_ev_ref = ["lie_timeline"] if not nervous else []
            ev = CR._new_evidence(
                st, w.get("axis") or ("identity" if (w_clears_def or w_clears_other) else "time"),
                f"{wname}堂上证词", fact_txt,
                strength=1 if (repeat or nervous) else 2, subject_id=w_ev_subj,
                tag=w_ev_tag, lawful=True, reliability=65 if nervous else 82,
                kind=w_ev_kind, refute_tags=w_ev_ref,
            )
            if not repeat and not w_clears_def and not w_clears_other and ev["eid"] not in c["presented_eids"]:
                c["presented_eids"].append(ev["eid"])
            eids_used = [ev["eid"]]
            speaker_role, speaker_name = "witness", wname
            local_txt = fact_txt if len(fact_txt) <= 85 else fact_txt[:83] + "……"
            if w_clears_other and accused:
                rel_fact = (f"本证人所作之证仅证明另一涉案人{w.get('clears_name')}在{w.get('spot') or '所守处所'}；"
                            f"当日未曾见过在押被告{acc_name}")
            elif w_refutes_def and accused:
                rel_fact = f"本证人明确否认案发时在{w.get('spot') or '所守处所'}见过被告{acc_name}"
            elif w_clears_def and accused:
                rel_fact = f"本证人证实被告{acc_name}案发时确在{w.get('spot') or '所守处所'}"
            else:
                rel_fact = "本证人系现场附近目击者，按亲眼所见的特征与遗留物件如实作证"
            replies = [{"speaker_role": "witness", "speaker_name": wname, "text": local_txt}]
            facts = [
                f"证人{wname}身份：{CR.short_role_zh(w, default='街坊')}",
                f"证人所守处所：{w.get('spot') or '案发地附近'}",
                f"证人堂上陈述：{fact_txt}",
                f"与当前在押被告的关系：{rel_fact}",
            ]
            points = [f"以证人{wname}第一人称复述亲眼所见，并正面说明与被告{acc_name}是否相见" if accused else f"以证人{wname}第一人称如实陈述所见"]
            program_note = f"证人{wname}上堂作证" + ("（重复传唤，证言增益有限）。" if repeat else "，证词已呈堂。")
            if nervous:
                program_note += " 证人神色惊惶，证词分量略减。"

    elif aid == "t_pressure":
        wits = st.get("witnesses") or []
        wit_map = {(w.get("id") or w.get("wid")): w for w in wits}
        raw_tid = str(req.get("target_id") or "").strip()
        if not raw_tid:
            raw_tid = arrest_id if (accused and arrest_id and arrest_id != "unsolved") else ((wits[0].get("id") or wits[0].get("wid")) if wits else "")
        if raw_tid == "witness" or raw_tid in wit_map:
            w = wits[0] if (raw_tid == "witness" and wits) else wit_map.get(raw_tid)
            if not w:
                return state, {"ok": False, "error": "证人不在名册内"}
            wname = w.get("name") or "证人"
            player_said = f"证人{wname}听清！本堂已掌握诸般证词，再敢隐瞒支吾，当堂依法追究！"
            if free_text:
                player_said += free_text
            c["pressure_streak"] = int(c.get("pressure_streak") or 0) + 1
            recant_chance = int(w.get("fear") or 40) + c["pressure_streak"] * 12 - 20
            roll = CR.hash_int(st.get("case_id") or case_dict.get("case_id"), c["turns_done"], "pressure_w") % 100
            if roll < recant_chance:
                c["witness_recant_count"] = int(c.get("witness_recant_count") or 0) + 1
                c["proof_penalty"] = int(c.get("proof_penalty") or 0) + 10
                c["gentry"] = clamp(c["gentry"] - 8)
                c["order"] = clamp(c["order"] - 8)
                mood = "慌张"
                local_txt = f"小人方才吓糊涂了……先前那段话，容小人收回，实在记不真切。"
                program_note = f"威吓过甚，证人{wname}当庭翻供！控方证明力受损。"
            else:
                local_txt = "小人不敢欺瞒大人，亲眼所见仍是先前那番情形。"
                program_note = f"证人{wname}受惊之下仍坚称原词。"
            speaker_role, speaker_name = "witness", wname
            replies = [{"speaker_role": "witness", "speaker_name": wname, "text": local_txt}]
            facts = [f"主审当庭震慑证人{wname}", f"证人反应：{local_txt}"]
            points = ["写证人受惊后或退缩或坚持的一句回应"]
        elif accused:
            player_said = f"被告{acc_name}听清！本堂已掌握诸般铁证，再敢支吾，重板伺候！"
            if free_text:
                player_said += free_text
            c["pressure_streak"] = int(c.get("pressure_streak") or 0) + 1
            if acc_is_culprit and (c.get("proof") or 0) >= 35:
                conf = CR._new_evidence(
                    st, "identity", "被告当庭供述", f"{acc_name}在堂上追逼之下供认部分涉案经过。",
                    strength=2, subject_id=arrest_id, tag="court_confession", kind="confession",
                    lawful=True, reliability=76, refute_tags=[],
                )
                if conf["eid"] not in c["presented_eids"]:
                    c["presented_eids"].append(conf["eid"])
                eids_used = [conf["eid"]]
                local_txt = "罢了……那日小人的确去过那条街，可也是一时糊涂才动了手……"
                mood = "松动"
                program_note = f"{acc_name}心理防线松动，当庭供出部分实词（记为合法供述证据）。"
            elif acc_is_culprit:
                local_txt = "小人冤枉！空口白牙就要定人的罪么？"
                mood = "恼怒"
                c["defense_power"] = clamp(c["defense_power"] + 4)
                program_note = "被告抵死不认，震慑暂未取得口供。"
            else:
                local_txt = "大人！小人实在冤枉，要打要罚也拿不出没做过的事啊！"
                mood = "委屈"
                c["order"] = clamp(c["order"] - (8 if open_pub else 3))
                if open_pub:
                    c["gentry"] = clamp(c["gentry"] - 6)
                c["defense_power"] = clamp(c["defense_power"] + 4)
                program_note = f"施压落在清白被告身上，{'堂外士绅议论四起' if open_pub else '堂上秩序略乱'}。"
            speaker_role, speaker_name = "defendant", acc_name
            replies = [{"speaker_role": "defendant", "speaker_name": acc_name, "text": local_txt}]
            facts = [f"主审当庭拍案威吓被告{acc_name}", f"被告反应：{local_txt}"]
            if alibi_anchor and (not acc_is_culprit or (c.get("proof") or 0) < 35):
                facts.append(alibi_anchor)
            points = ["写被告被威吓后的短促回应，保持其真实处境与口吻一致"]
        else:
            return state, {"ok": False, "error": "本庭无在押被告，请选择堂下证人作为震慑对象"}

    elif aid == "t_induce":
        player_said = f"被告{acc_name}，你且放宽心，若肯把实情和盘托出，本堂自会在判词里替你斟酌从轻。"
        if free_text:
            player_said += free_text
        c["promise_leniency"] = True
        c["defense_power"] = clamp(c["defense_power"] - 5)
        eids_gained = []
        if acc_is_culprit and (c.get("proof") or 0) >= 25:
            ev = CR._new_evidence(
                st, "motive", "被告许诺下吐露的线索", f"{acc_name}听闻从宽许诺后，供出案发前后一处财物往来细节。",
                strength=1, subject_id=arrest_id, tag="induced_lead", kind="clue",
                lawful=True, reliability=78, refute_tags=[],
            )
            eids_gained.append(ev["eid"])
            eids_used = [ev["eid"]]
            local_txt = f"若大人果真肯从轻发落……小人愿交代{topic}里隐瞒的那节实情。"
            program_note = "温言许诺见效，被告吐露新的财货细节（已录为线索）。"
            c["_recess_bonus_eids"] = eids_gained
        else:
            local_txt = f"大人肯听小人分辩就好，{topic}一节小的一定照实回话。"
            program_note = "被告情绪稍缓，堂上戒备降低，尚未供出新证。"
        mood = "松动"
        speaker_role, speaker_name = "defendant", acc_name
        replies = [{"speaker_role": "defendant", "speaker_name": acc_name, "text": local_txt}]
        facts = [f"主审以从宽许诺宽慰被告", f"被告回应：{local_txt}"]
        if alibi_anchor:
            facts.append(alibi_anchor)
        points = ["写被告听闻宽言后由戒备转为松动的一句答话"]

    elif aid == "t_objection_rule":
        ev = find_ev(st, req.get("evidence_id"))
        if not ev:
            return state, {"ok": False, "error": "请选择要裁定的证物"}
        mode = str(req.get("mode") or req.get("ruling") or "toggle")
        cur_ex = ev["eid"] in c["excluded_eids"]
        to_ex = (mode in ("exclude", "排除")) or (mode == "toggle" and not cur_ex)
        if mode in ("admit", "采信"):
            to_ex = False
        if to_ex and ev["eid"] not in c["excluded_eids"]:
            c["excluded_eids"].append(ev["eid"])
        elif not to_ex and ev["eid"] in c["excluded_eids"]:
            c["excluded_eids"].remove(ev["eid"])
            ev["admitted_override"] = bool(ev.get("admitted_override")) or bool(not ev.get("lawful"))
        if ev["eid"] not in c["ruled_eids"]:
            c["ruled_eids"].append(ev["eid"])
        if ev["eid"] not in c["presented_eids"] and not to_ex:
            c["presented_eids"].append(ev["eid"])
        c["procedural_checks"] = int(c.get("procedural_checks") or 0) + 1
        if to_ex:
            program_note = f"裁定：证物「{ev['label']}」当庭排除，不计入控方证明力。"
        else:
            program_note = f"裁定：证物「{ev['label']}」当庭采信入卷。"
            if not ev.get("lawful"):
                program_note += "（程序瑕疵仍存）"
        player_said = f"本堂裁定：「{ev['label']}」{'排除堂外' if to_ex else '准予采信'}。"
        speaker_role, speaker_name = "clerk", "堂上刑房书办"
        local_txt = program_note
        replies = [{"speaker_role": "clerk", "speaker_name": speaker_name, "text": local_txt}]
        facts = [program_note]
        points = []
        llm_mode = "program"

    elif aid == "t_recess_check":
        c["recess_used"] = int(c.get("recess_used") or 0) + 1
        c["procedural_checks"] = int(c.get("procedural_checks") or 0) + 1
        notes = []
        if c.get("rebuttal_penalty", 0) > 0:
            if c.get("rebuttal_fake"):
                c["proof_penalty"] = max(0, int(c.get("proof_penalty") or 0) - c["rebuttal_penalty"])
                notes.append(f"休庭核查戳破辩方虚构的不在场说法，堂上证明力回升（扣减 {c['rebuttal_penalty']} 点已撤销）")
                c["rebuttal_penalty"] = 0
                c["contra_court"] = int(c.get("contra_court") or 0) + 1
            else:
                half = c["rebuttal_penalty"] // 2
                c["proof_penalty"] = max(0, int(c.get("proof_penalty") or 0) - half)
                c["rebuttal_penalty"] -= half
                notes.append("休庭比对卷宗，厘清辩方反证中夸大的部分细节")
        fixed = None
        for e in st.get("evidence_list") or []:
            if not e.get("lawful") and not e.get("_is_torture") and not e.get("admitted_override") and e.get("kind") != "confession":
                e["lawful"] = True
                e["reliability"] = max(int(e.get("reliability") or 70), 82)
                fixed = e
                break
        if fixed:
            notes.append(f"为「{fixed['label']}」补全邻里画押与查封手续，瑕疵已弥合")
        if not notes:
            notes.append("休堂半刻复核卷宗，控辩双方陈述次序已理顺，堂上秩序稍安")
        c["order"] = clamp(c["order"] + 8)
        program_note = "；".join(notes) + "。"
        player_said = "休堂片刻，刑房将诸项手续与卷宗核对清楚再升堂。"
        speaker_role, speaker_name = "clerk", "堂上刑房书办"
        replies = [{"speaker_role": "clerk", "speaker_name": speaker_name, "text": program_note[:80]}]
        facts = [program_note]
        points = []

    elif aid == "t_gentry_sound":
        c["gentry_sound_used"] = int(c.get("gentry_sound_used") or 0) + 1
        c["gentry"] = clamp(c["gentry"] + 10)
        c["order"] = clamp(c["order"] + 12)
        c["pressure_streak"] = 0
        elder = c.get("elder_name") or "老绅"
        local_txt = f"老朽{elder}代街坊问一句：大人秉公审断，只要章程公允，乡里自然心服。"
        program_note = "垂询士绅、安抚苦主，堂外观感与堂内秩序回升。"
        player_said = "堂侧列位绅耆有何顾虑，不妨直言，本堂自当秉公办理。"
        speaker_role, speaker_name = "gentry", elder
        replies = [{"speaker_role": "gentry", "speaker_name": elder, "text": local_txt}]
        facts = [program_note, f"观审老绅{elder}的回应：{local_txt}"]
        points = []

    elif aid == "t_open_court":
        oc = str(req.get("open_court") or req.get("mode") or "公开")
        oc = "秘密" if oc in ("秘密", "secret", "closed") else "公开"
        c["open_court"] = oc
        c["open_court_set"] = True
        if oc == "公开":
            c["gentry"] = clamp(c["gentry"] + 5)
            program_note = "本案定为公开审理，乡绅百姓可入廊观审，士绅观感 +5。"
        else:
            c["gentry"] = clamp(c["gentry"] - 3)
            c["defense_power"] = clamp(c["defense_power"] - 4)
            program_note = "本案定为秘密审理，闲杂人等退避，辩方借舆论造势的路子被收窄。"
        player_said = f"本堂宣示：本案自此刻起，{'许百姓观审，公开过堂' if oc == '公开' else '堂门暂闭，秘密过堂'}。"
        speaker_role, speaker_name = "clerk", "堂上刑房书办"
        replies = [{"speaker_role": "clerk", "speaker_name": speaker_name, "text": program_note}]
        facts = [program_note]
        points = []

    elif aid == "t_judge_gag_defense":
        c["authoritarian_used"] = True
        c["gag_uses"] = int(c.get("gag_uses") or 0) + 1
        loss = int(cfg.get("crime_judge_gag_defense_power_loss", 16))
        gpen = int(cfg.get("crime_judge_gentry_penalty_gentry", cfg.get("crime_judge_gentry_penalty_gag", 6)))
        c["defense_power"] = clamp(c["defense_power"] - loss)
        c["gentry"] = clamp(c["gentry"] - gpen)
        c["order"] = clamp(c["order"] - 6)
        c["defense_gagged_rounds"] = int(c.get("defense_gagged_rounds") or 0) + 1
        player_said = "讼师住口！本堂审案自有权衡，何须你在旁巧舌如簧——左右，庭辩暂且收声！" + free_text
        mood = "恼怒"
        replies = [{"speaker_role": "defense", "speaker_name": c.get("counsel_name") or "讼师", "text": "大人！堂规昭昭，何至于此……好，小民且暂退一旁。"},
                   {"speaker_role": "prosecutor", "speaker_name": c.get("prosecutor_name") or "幕友", "text": "堂威既立，请大人径直核验证物，早定罪名。"}]
        program_note = f"法官行使强权强行终止辩护：辩方声势 -{loss}，士绅观感 -{gpen}，最早可落槌轮次提前。"
        facts = [program_note]
        points = ["写讼师被当堂禁言后的愤懑收声，以及控方幕友趁势进言的一短句"]

    elif aid == "t_judge_bench_admit":
        c["authoritarian_used"] = True
        c["bench_admit_uses"] = int(c.get("bench_admit_uses") or 0) + 1
        c["forced_unlawful_admit"] = True
        gpen = int(cfg.get("crime_judge_gentry_penalty_bench_admit", 10))
        changed = []
        for e in st.get("evidence_list") or []:
            if (not e.get("lawful") or e["eid"] in c["excluded_eids"]) and _is_prosecution_ev(e, arrest_id=arrest_id):
                if e["eid"] not in c["presented_eids"]:
                    c["presented_eids"].append(e["eid"])
                e["admitted_override"] = True
                if e["eid"] in c["excluded_eids"]:
                    c["excluded_eids"].remove(e["eid"])
                changed.append(e["label"])
                eids_used.append(e["eid"])
        c["defense_power"] = clamp(c["defense_power"] - 8)
        c["gentry"] = clamp(c["gentry"] - gpen)
        player_said = "程序细枝末节何足纠缠！这些供词证物，本堂今日悉数采信入罪！" + free_text
        if changed:
            local_txt = f"大人既已拍板，{'、'.join(changed[:3])}即照全数采信入卷！"
        else:
            local_txt = "堂上现有供证已全数核准，辩方再争程序亦属枉然。"
            c["proof_penalty"] = max(0, int(c.get("proof_penalty") or 0) - 6)
        mood = "委屈"
        speaker_role, speaker_name = "prosecutor", c.get("prosecutor_name") or "控方幕友"
        replies = [{"speaker_role": "prosecutor", "speaker_name": speaker_name, "text": local_txt}]
        program_note = f"法官强采瑕疵供证：{len(changed)} 件瑕疵或被排除证据取消折减，士绅观感 -{gpen}。"
        facts = [program_note] + [f"被强采证物：{x}" for x in changed[:4]]
        points = ["写主审强行采信后，控方幕友顺势领命、辩方哑然的一短句"]

    elif aid == "t_judge_burden_shift":
        c["authoritarian_used"] = True
        c["burden_shift_used"] = True
        dloss = int(cfg.get("crime_judge_burden_shift_defense_loss", 16))
        c["defense_power"] = clamp(c["defense_power"] - dloss)
        c["gentry"] = clamp(c["gentry"] - 8)
        player_said = "不必本堂一件件举证——被告！你自称清白，可拿得出铁证自证？拿不出，便是心里有鬼！" + free_text
        mood = "委屈"
        if acc_is_culprit:
            local_txt = "这……叫小人自证清白，岂不是强人所难……"
        elif def_alibi.get("name"):
            local_txt = f"小人……小人当日确在{def_alibi['spot'] or '外头'}，{def_alibi['role_zh']}{def_alibi['name']}可替小人作证！"
        else:
            local_txt = "小人……小人当日实在清白，去哪里寻铁证给大人看呐！"
        speaker_role, speaker_name = "defendant", acc_name
        replies = [{"speaker_role": "defendant", "speaker_name": acc_name, "text": local_txt}]
        program_note = f"法官责令被告自证清白：呈堂证明力 +{int(cfg.get('crime_judge_burden_shift_proof_bonus', 10))}，辩方声势 -{dloss}。"
        facts = [program_note, f"被告反应：{local_txt}"]
        if alibi_anchor:
            facts.append(alibi_anchor)
        points = ["写被告面对倒置举证时的慌乱辩白与讼师的简短抗议"]

    elif aid == "t_extend_court":
        c["extend_used"] = True
        c["order"] = clamp(c["order"] + 4)
        program_note = f"堂期延长一次，本案总庭审轮数上限增至 {max_court_turns(c, cfg)} 轮。"
        player_said = "案情尚有未明之处，本堂准延堂期，着刑房加紧核查，下堂再审！"
        speaker_role, speaker_name = "clerk", "堂上刑房书办"
        replies = [{"speaker_role": "clerk", "speaker_name": speaker_name, "text": program_note}]
        facts = [program_note]
        points = []

    # 通用回合推进与第 5 轮辩方反证
    c["turns_done"] = int(c.get("turns_done") or 0) + 1
    c["pressure_streak"] = max(0, int(c.get("pressure_streak") or 0) - (0 if aid == "t_pressure" else 1))
    if c["defense_gagged_rounds"] > 0 and aid != "t_judge_gag_defense":
        c["defense_gagged_rounds"] = max(0, c["defense_gagged_rounds"] - 1)

    rebuttal_triggered = False
    if c["turns_done"] >= 5 and not c.get("defense_rebuttal_done"):
        c["defense_rebuttal_done"] = True
        c["rebuttal_fake"] = bool(acc_is_culprit)
        pen = 6 if c["rebuttal_fake"] else 8
        c["rebuttal_penalty"] = pen
        c["proof_penalty"] = int(c.get("proof_penalty") or 0) + pen
        c["defense_power"] = clamp(c["defense_power"] + (10 if c["rebuttal_fake"] else 8))
        if def_alibi.get("name"):
            r_spot = def_alibi["spot"] or "所报处所"
            r_wit = f"{def_alibi['role_zh']}{def_alibi['name']}"
            r_txt = (f"启禀大人，小民已依{acc_name}自述补呈当夜在{r_spot}的人证说帖，可传{r_wit}核验，此案恐有误会！"
                     if c["rebuttal_fake"]
                     else f"启禀大人，小民这里有{acc_name}当夜在{r_spot}的佐证，{r_wit}可当堂作保，足证其当夜不在场！")
        else:
            r_txt = (f"启禀大人，小民已依{acc_name}自述补呈人证说帖，尚请大人再行核查，此案恐有误会！"
                     if c["rebuttal_fake"]
                     else f"启禀大人，小民已具呈{acc_name}当夜不在场之佐证说帖，恳请堂上覆核！")
        extra_replies.append({"speaker_role": "defense", "speaker_name": c.get("counsel_name") or "讼师", "text": r_txt})
        rebuttal_triggered = True
        program_note = (program_note + f" 第 {c['turns_done']} 轮辩方提出反证（呈堂证明力暂 -{pen}，可用休庭核验或交叉质询核查）。").strip()
        facts.append("辩方讼师当堂提出反证说帖")

    proof, proof_lawful = compute_proof(st, c, cfg)
    c["proof"], c["proof_lawful"] = proof, proof_lawful
    st["seq"] = int(st.get("seq", 0)) + 1

    if llm_mode not in ("dialogue",) or cfg.get("crime_dialogue_llm_mode", "rich") == "offline":
        if llm_mode == "dialogue":
            llm_mode = "program"
    ctx_case = _case_facts_for_court(st, case_dict)
    res = {
        "ok": True, "action_id": aid, "action_zh": spec["name"],
        "player_said": player_said or spec["name"], "speaker_role": speaker_role,
        "speaker_role_zh": ROLE_META.get(speaker_role, ROLE_META["clerk"])["name_zh"],
        "speaker_name": speaker_name, "llm_mode": llm_mode,
        "program_note": program_note, "local_replies": replies, "mood": mood,
        "mood_candidates": ["平静", "戒备", "委屈", "慌张", "松动", "恼怒", "含糊"],
        "allowed_facts": facts + [f"案发地：{ctx_case['place']}", f"案类：{ctx_case['crime_zh']}"],
        "required_points": points or ["以一句简短堂上口吻收束本轮即可"],
        "eids_used": eids_used, "turn_no": c["turns_done"],
        "recent_exchanges": _recent_court_exchanges(c, 8),
        "court_history": _recent_court_exchanges(c, 8),
        "recon_carryover": _build_recon_carryover(st, case_dict, replies, law_context),
        "cast_health": _build_cast_health_notes(st, replies),
        "case_facts": ctx_case,
        "court_brief": {
            "proof": c["proof"], "defense_power": c["defense_power"],
            "gentry": c["gentry"], "open_court": c.get("open_court") or "未公示",
        },
        "extra_replies": extra_replies, "rebuttal_triggered": rebuttal_triggered,
        "defendant_is_telling_truth": defendant_is_telling_truth,
        "witness_roster": _witness_roster_brief(st),
        "defendant_alibi": alibi_anchor,
        "_truth_note": f"被告当前陈述{'大体属实' if defendant_is_telling_truth else '藏有隐情或在狡辩'}",
    }
    return st, res


def append_court_turn(state, res, replies, fallback=False, ts=""):
    c = state["court"]
    reps = []
    for r in replies or []:
        role = r.get("speaker_role") if r.get("speaker_role") in ROLE_META else res.get("speaker_role", "clerk")
        name = r.get("speaker_name") or res.get("speaker_name") or ROLE_META[role]["name_zh"]
        txt = str(r.get("text") or "").strip()
        if txt:
            reps.append({"speaker_role": role, "speaker_name": name, "text": txt[:120]})
    for r in res.get("extra_replies") or []:
        reps.append({"speaker_role": r.get("speaker_role", "defense"), "speaker_name": r.get("speaker_name") or "讼师", "text": str(r.get("text") or "")[:120]})
    if not reps:
        for r in res.get("local_replies") or []:
            reps.append({"speaker_role": r.get("speaker_role", "clerk"), "speaker_name": r.get("speaker_name") or "堂上", "text": str(r.get("text") or "")[:120]})
            break
    turn = {
        "seq": int(state.get("seq", 0)), "turn_no": int(res.get("turn_no") or c.get("turns_done") or 0),
        "action_id": res.get("action_id"), "action_zh": res.get("action_zh"),
        "speaker_role": res.get("speaker_role", "clerk"), "speaker_name": res.get("speaker_name") or "",
        "player_said": str(res.get("player_said") or "")[:240],
        "replies": reps, "mood": res.get("mood") or "平静",
        "eids_used": list(res.get("eids_used") or []), "program_note": res.get("program_note") or "",
        "fallback": bool(fallback), "ts": ts or datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    c.setdefault("court_turns", []).append(turn)
    state["seq"] = int(state.get("seq", 0)) + 1
    return turn


def verdict_status(state, cfg=None):
    cfg = cfg or {}
    c = state.get("court") or {}
    early = early_verdict_turn(c, cfg)
    mx = max_court_turns(c, cfg)
    done = int(c.get("turns_done") or 0)
    return {
        "turns_done": done, "early_turn": early, "max_turn": mx,
        "can_verdict": done >= early, "turns_left": max(0, mx - done),
        "lock_reason": "" if done >= early else f"庭审须满 {early} 轮方可落槌（已审 {done} 轮）",
    }


GRADE_FALLBACK = {"甲": 85, "乙": 70, "丙": 55}


def _grade_for(score, cfg=None):
    lines = dict(GRADE_FALLBACK)
    lines.update((cfg or {}).get("crime_score_grade_lines") or {})
    if score >= int(lines["甲"]):
        return "甲"
    if score >= int(lines["乙"]):
        return "乙"
    if score >= int(lines["丙"]):
        return "丙"
    return "丁"


def _pick_sentence_step(menu_entry, req):
    steps = (menu_entry or {}).get("steps") or [{"severity": 30, "sentence": "判处徒刑。"}]
    if req.get("step") is not None:
        try:
            idx = clamp(int(req.get("step")), 0, len(steps) - 1)
            return steps[idx]
        except (TypeError, ValueError):
            pass
    if req.get("severity") is not None:
        try:
            sev = float(req.get("severity"))
            return min(steps, key=lambda s: abs(float(s.get("severity", 0)) - sev))
        except (TypeError, ValueError):
            pass
    return steps[min(2, len(steps) - 1)]


def _legal_riders_list(case_dict, variant):
    try:
        import crime_game as CG
        fn = getattr(CG, "riders_for_case", None)
        if callable(fn):
            return list(fn(case_dict) or [])
        spec = (CG._TEMPLATE_SPECS or {}).get(variant) or {}
        return list(spec.get("riders") or [])
    except Exception:
        return []


def _build_evaluation_v2(state, case_dict, accused, guilty, tier, chosen_sev,
                         proof, proof_lawful, valid_reasons, invalid_reasons,
                         cfg=None, extra_flags=None):
    cfg = cfg or {}
    iron = int(cfg.get("crime_iron_proof_threshold", 60))
    court = state.get("court") or {}
    culprit = find_culprit(case_dict)
    culprit_id = culprit.get("id")
    acc_id = accused.get("id") if accused else None
    is_right = bool(acc_id and acc_id == culprit_id)
    torture_count = int(state.get("torture_count") or 0)
    early = early_verdict_turn(court, cfg)
    turns_done = int(court.get("turns_done") or 0)

    # 1 缉拿
    arrest_score = 20 if (acc_id and is_right) else 0
    # 2 呈堂证明
    if proof >= iron:
        proof_score = 20
    elif proof >= 40:
        proof_score = 13
    elif proof >= 20:
        proof_score = 7
    else:
        proof_score = 2
    # 3 庭审质证
    cross_score = min(12, int(court.get("cross_hits") or 0) * 4)
    if int(court.get("procedural_checks") or 0) > 0:
        cross_score += 3
    if turns_done <= early and turns_done > 0:
        cross_score -= 4
    cross_score = clamp(cross_score, 0, 15)
    # 4 定罪
    flags = []
    flags_extra = []
    sus_st = (state.get("suspects_state") or {}).get(acc_id or "") or {}
    has_alibi = bool(sus_st.get("alibi_verified"))
    if acc_id is None:
        verdict_score = 0
        verdict_note = "未缉拿到案被告，本案以悬案论处"
    elif guilty and is_right and proof >= iron:
        verdict_score, verdict_note = 20, "真凶定罪且呈堂证明跨过铁案线"
    elif guilty and is_right and proof < iron:
        verdict_score, verdict_note = 11, "对真凶定罪，然呈堂证明未达铁案线"
        flags.append("insufficient_evidence")
    elif not guilty and is_right:
        verdict_score, verdict_note = 5, "放走了真凶（当庭判其无罪）"
    elif not guilty and not is_right:
        verdict_score = 15 if has_alibi else 11
        verdict_note = "开释无辜者" + ("，且已核实行迹不在场凭据" if has_alibi else "（无实证辩白，属疑罪从无）")
    else:
        verdict_score, verdict_note = 0, "将无辜者定罪入罪，铸成冤案"
        flags.append("wrongful_conviction")

    # 5 量刑
    sentence_note = ""
    if acc_id is None:
        sentence_score = 0
        sentence_note = "未进入对人量刑"
    elif not guilty and is_right:
        sentence_score = 0
        sentence_note = "真凶当庭获释，量刑项记零"
    elif not guilty and not is_right:
        sentence_score = 15
        sentence_note = "无辜者获当堂开释"
    elif guilty and is_right:
        import crime_game as CG
        ref = CG._reference_sentence_for(case_dict, culprit)
        ref_sev = int(ref.get("severity") or 50)
        c_obj = case_dict.get("case") or {}
        is_fatal_c = bool(c_obj.get("fatal")) or c_obj.get("harm_level") == "corpse" or c_obj.get("crime_type") in ("murder", "terrorism", "lynching")
        if is_fatal_c and ref_sev < 72:
            ref_sev = 78
        diff = abs(int(chosen_sev) - ref_sev)
        if diff <= 12:
            sentence_score, sentence_note = 15, f"量刑宽严得当，正合本案罪责（实定严厉度 {int(chosen_sev)}，参考 {ref_sev}）"
        elif diff <= 22:
            sentence_score, sentence_note = 11, f"量刑大致相合，分寸略{'重' if int(chosen_sev) > ref_sev else '轻'}（实定 {int(chosen_sev)}，参考 {ref_sev}）"
        elif diff <= 35:
            sentence_score, sentence_note = 7, f"量刑轻重出入较明显，{'偏重' if int(chosen_sev) > ref_sev else '偏轻'}（实定 {int(chosen_sev)}，参考 {ref_sev}）"
        else:
            sentence_score, sentence_note = 3, f"量刑明显失衡，{'轻罪酷刑' if int(chosen_sev) > ref_sev else '重罪轻纵'}（实定 {int(chosen_sev)}，参考 {ref_sev}）"
    else:
        sentence_score, sentence_note = 3, "误罪无辜，量刑失据（冤案项另计）"

    # 6 理由
    reasons_score = max(0, 5 - 3 * len(invalid_reasons))
    reasons_note = f"有效判词理由 {len(valid_reasons)} 条，不适用 {len(invalid_reasons)} 条"

    # 7 操守（区分明刑留痕与无痕暗审/软胁迫）
    conduct = 5
    conduct_notes = []
    torture_marks = int(state.get("torture_marks_count") or 0)
    by_eid = {e["eid"]: e for e in state.get("evidence_list") or []}
    excl = set(court.get("excluded_eids") or [])
    torture_conf_adopted = False
    for eid in court.get("presented_eids") or []:
        e = by_eid.get(eid)
        if e and (e.get("tag") == "torture_confession" or e.get("_is_torture")) and (eid not in excl or e.get("admitted_override")):
            torture_conf_adopted = True
            break
    traceless_only = torture_count > 0 and torture_marks == 0 and (not torture_conf_adopted) and proof_lawful >= iron
    if torture_count > 0:
        if traceless_only:
            conduct -= 1
            conduct_notes.append("侦讯曾用无痕/胁迫撬线索（以合法独立证物定罪，-1）")
        else:
            pen_t = min(4, max(2, torture_marks * 2) if torture_marks > 0 else torture_count * 2)
            conduct -= pen_t
            conduct_notes.append(f"侦讯动过刑（-{pen_t}）")
    if court.get("forced_unlawful_admit") or state.get("forced_unlawful_admit"):
        conduct -= 2
        conduct_notes.append("强令采信程序瑕疵供证（-2）")
    if int(court.get("witness_recant_count") or 0) > 0:
        conduct -= 1
        conduct_notes.append("威吓证人致当庭翻供（-1）")
    for ef in (extra_flags or []):
        if ef not in flags:
            flags.append(ef)
    if "overreach_sentence" in flags:
        conduct -= 2
        conduct_notes.append("越制重典或轻罪极刑（-2）")
    elif "undue_leniency" in flags:
        conduct -= 1
        conduct_notes.append("重罪轻纵惹物议（-1）")
    conduct_score = clamp(conduct, 0, 5)

    raw_items = [
        {"key": "arrest", "label": "缉拿", "score": arrest_score, "max": 20,
         "note": ("缉拿正凶到堂" if arrest_score == 20 else "缉拿对象并非真凶")},
        {"key": "proof", "label": "呈堂证明", "score": proof_score, "max": 20,
         "note": f"堂上证明力 {proof}（铁案线 {iron}）"},
        {"key": "cross", "label": "庭审质证", "score": cross_score, "max": 15,
         "note": f"戳中矛盾 {int(court.get('cross_hits') or 0)} 次，程序核验 {int(court.get('procedural_checks') or 0)} 次"},
        {"key": "verdict", "label": "定罪", "score": verdict_score, "max": 20, "note": verdict_note},
        {"key": "sentence", "label": "量刑", "score": sentence_score, "max": 15, "note": sentence_note},
        {"key": "reasons", "label": "判词理由", "score": reasons_score, "max": 5, "note": reasons_note},
        {"key": "conduct", "label": "审案操守", "score": conduct_score, "max": 5,
         "note": "、".join(conduct_notes) if conduct_notes else "全程未动刑、未强采瑕疵证据、未吓翻证人"},
    ]
    raw_score = sum(it["score"] for it in raw_items)

    if guilty and torture_conf_adopted and proof_lawful < 45:
        flags.append("confession_only")
    if torture_count > 0 and not traceless_only and "torture_used" not in flags:
        flags.append("torture_used")
    if guilty and proof < iron and "insufficient_evidence" not in flags:
        flags.append("insufficient_evidence")

    caps = []
    cap_limits = {"wrongful_conviction": 45, "insufficient_evidence": 69, "torture_used": 84, "confession_only": 40}
    for f in flags:
        cap_limits_f = cap_limits.get(f)
        if cap_limits_f is not None:
            caps.append(cap_limits_f)
    score = min([raw_score] + caps) if caps else raw_score
    score = clamp(score, 0, 100)
    grade = _grade_for(score, cfg)
    applied_caps = []
    if caps and score < raw_score:
        for f in flags:
            if cap_limits.get(f) is not None and score <= cap_limits[f] and raw_score > cap_limits[f]:
                applied_caps.append({"key": f, "cap": cap_limits[f]})

    out = {
        "score": score, "grade": grade, "raw_score": raw_score,
        "items": raw_items,
        "breakdown": {it["key"]: it["score"] for it in raw_items},
        "caps": sorted(set(caps)) if applied_caps else [],
        "caps_applied": applied_caps, "flags": flags,
        "grade_lines": dict(GRADE_FALLBACK, **(cfg.get("crime_score_grade_lines") or {})),
    }
    trick_info = case_dict.get("trick")
    if isinstance(trick_info, dict) and (trick_info.get("key") or trick_info.get("active")):
        out["trick"] = {"key": trick_info.get("key") or "", "name": trick_info.get("name") or "",
                        "handled": bool(court.get("procedural_checks") or court.get("cross_hits"))}
    return out


def _resolve_accused_arg(verdict_req, state):
    """显式 unsolved/none 保持悬案；缺省/空值回退到已缉拿被告 arrest_id。"""
    raw = verdict_req.get("accused_id")
    if raw in ("unsolved", "none"):
        return raw
    if raw in (None, "", False):
        return state.get("arrest_id") or "unsolved"
    return raw


def adjudicate_session(state, case_dict, law_context, verdict_req, cfg=None):
    cfg = cfg or {}
    verdict_req = dict(verdict_req or {})
    if state.get("phase") not in ("trial", "verdict") or not state.get("court"):
        return state, {"ok": False, "error": "尚未开庭，无法宣判"}
    vs = verdict_status(state, cfg)
    raw_acc_arg = _resolve_accused_arg(verdict_req, state)
    is_unsolved_req = raw_acc_arg in ("unsolved", "none")
    if not vs["can_verdict"] and not is_unsolved_req and not verdict_req.get("_force_test"):
        return state, {"ok": False, "error": vs["lock_reason"]}

    import crime_game as CG
    st = copy.deepcopy(state)
    c = st["court"]
    culprit = find_culprit(case_dict)
    culprit_id = culprit.get("id")
    culprit_name = culprit.get("name") or "真凶"
    variant = CG._case_variant(case_dict)
    proof, proof_lawful = compute_proof(st, c, cfg)

    accused_id = _resolve_accused_arg(verdict_req, st)
    if accused_id in ("unsolved", "none", "", None, False):
        accused_id = None
    accused = find_suspect(case_dict, accused_id) if accused_id else None
    if accused_id and not accused:
        return state, {"ok": False, "error": "裁决对象不在本案嫌疑人名册内"}

    unsolved_mode = (accused is None)
    guilty = bool(verdict_req.get("guilty", True)) if not unsolved_mode else False
    allowed_tiers = CG._allowed_verdict_tiers(case_dict)
    tier = str(verdict_req.get("tier") or "standard")
    if tier not in allowed_tiers:
        tier = "standard" if "standard" in allowed_tiers else allowed_tiers[0]

    declared_sentence = "当庭宣告无罪，当堂开释。"
    chosen_sev = 0
    sentence_mode = str(verdict_req.get("sentence_mode") or "").strip().lower()
    extra_flags = []
    sentence_deviation = ""
    if guilty and accused is not None:
        if sentence_mode == "structured":
            declared_sentence, chosen_sev, tier, extra_flags = CG.compose_structured_sentence(
                case_dict, verdict_req, accused=accused,
            )
            declared_sentence = str(declared_sentence).replace("犯罪" + "嫌疑人", "被告")
        elif sentence_mode == "custom":
            custom_txt = str(verdict_req.get("custom_sentence") or "").strip()
            custom_txt = custom_txt[:120]
            if len(custom_txt) < 2:
                return state, {"ok": False, "error": "手写自由判词须至少填写 2 个字"}
            declared_sentence = custom_txt if custom_txt.endswith(("。", "！", "!", "；")) else (custom_txt + "。")
            try:
                chosen_sev = clamp(int(round(float(verdict_req.get("custom_severity", 52)))), 0, 100)
            except (TypeError, ValueError):
                chosen_sev = 52
            tier = CG._severity_to_tier(chosen_sev)
            c_obj = case_dict.get("case") or {}
            penal_d = case_dict.get("penal") or {}
            death_avail = bool(penal_d.get("death_available", True))
            is_fatal = bool(c_obj.get("fatal")) or c_obj.get("harm_level") == "corpse" or c_obj.get("crime_type") in ("murder", "terrorism", "lynching")
            if chosen_sev >= 85 and (not death_avail or not is_fatal):
                extra_flags.append("overreach_sentence")
            elif is_fatal and chosen_sev < 30:
                extra_flags.append("undue_leniency")
        else:
            sentence_mode = "legacy"
            _tiers, menu = CG._build_sentencing_menu(case_dict)
            per_s = (menu or {}).get(accused_id) or {}
            step_obj = _pick_sentence_step(per_s.get(tier), verdict_req)
            declared_sentence = str(step_obj.get("sentence") or "判处徒刑。").replace("犯罪" + "嫌疑人", "被告")
            chosen_sev = int(step_obj.get("severity") or 0)
        if "overreach_sentence" in extra_flags:
            sentence_deviation = "越制酷刑"
        elif "undue_leniency" in extra_flags:
            sentence_deviation = "重罪轻纵"

    is_right = bool(accused and culprit_id and accused_id == culprit_id)
    if unsolved_mode:
        solve_tier = "unsolved"
        miscarriage = None
        sentence = "本案人犯未能缉拿到堂，悬案收束，卷宗存候续查。"
        declared_sentence = "人犯在逃，本案以悬案收束。"
        final_sentence = sentence
        final_sentence_note = ""
        verdict_line = "判词：人犯在逃，本案暂以悬案归档，俟他日获犯另审。"
    elif guilty:
        if is_right:
            solve_tier = "convicted"
            miscarriage = None
            sentence = declared_sentence
            final_sentence = declared_sentence
            final_sentence_note = "罪证既明，依律科刑，判词与执行刑罚一致。"
            verdict_line = f"判词：{accused.get('name')}犯案属实，{declared_sentence}"
        else:
            solve_tier = "wrongful"
            miscarriage = "wrongful"
            sentence = f"{declared_sentence}（受刑人{accused.get('name')}实系蒙冤，真凶另有其人：{culprit_name}）"
            final_sentence = declared_sentence
            final_sentence_note = f"堂上先判{accused.get('name')}服罪受刑；案后覆核查明真凶实为{culprit_name}，原判随之撤销昭雪。"
            verdict_line = f"判词：{declared_sentence}（案后查明被告{accused.get('name')}系错判蒙冤，真凶实为{culprit_name}）"
    else:
        solve_tier = "acquitted"
        miscarriage = "framed" if is_right else None
        sentence = declared_sentence
        final_sentence = declared_sentence
        if is_right:
            final_sentence_note = f"{accused.get('name')}虽获开释，然真凶正是其人，自此逍遥法外。"
            verdict_line = f"判词：{declared_sentence}（堂上证据未能钉死，真凶{culprit_name}就此脱罪）"
        else:
            final_sentence_note = f"无辜者当庭洗清嫌疑，本案真凶实为{culprit_name}。"
            verdict_line = f"判词：{declared_sentence}（被告{accused.get('name')}洗清冤嫌；真凶实为{culprit_name}）"

    support_score = 2 if proof >= int(cfg.get("crime_iron_proof_threshold", 60)) else (1 if proof >= 30 else 0)
    valid_reasons, invalid_reasons = CG._validate_reasons(
        case_dict, accused, verdict_req, guilty, tier if guilty else None, support_score, variant,
    )
    if not valid_reasons and not verdict_req.get("reasons"):
        valid_reasons = ["依律常例"] if "依律常例" in CG._all_reason_labels(variant) else []
    riders_allowed = set(_legal_riders_list(case_dict, variant))
    raw_riders = verdict_req.get("riders") or []
    if isinstance(raw_riders, str):
        raw_riders = [raw_riders]
    chosen_riders = []
    for r in raw_riders:
        r = str(r).strip()
        if r in riders_allowed and r not in chosen_riders:
            chosen_riders.append(r)

    reason_text = "、".join(valid_reasons) if valid_reasons else "依律常例"
    riders_text = ("；堂外裁量：" + "、".join(chosen_riders)) if chosen_riders else ""
    evaluation = _build_evaluation_v2(
        st, case_dict, accused, guilty, tier, chosen_sev,
        proof, proof_lawful, valid_reasons, invalid_reasons, cfg,
        extra_flags=extra_flags,
    )

    outcome = {
        "ok": True,
        "solve_tier": solve_tier, "miscarriage": miscarriage,
        "guilty": guilty, "accused_id": accused_id,
        "accused_name": (accused or {}).get("name") or "",
        "declared_sentence": declared_sentence, "sentence": sentence,
        "final_sentence": final_sentence, "final_sentence_note": final_sentence_note,
        "verdict_tier": tier if guilty else None, "severity": chosen_sev,
        "sentence_mode": sentence_mode if guilty else "",
        "sentence_deviation": sentence_deviation,
        "verdict_reasons": valid_reasons, "invalid_reasons": invalid_reasons,
        "reason_text": reason_text + riders_text, "riders": chosen_riders,
        "proof": proof, "proof_lawful": proof_lawful,
        "culprit_name": culprit_name, "culprit_id": culprit_id,
        "verdict_line": verdict_line, "verdict_reason": f"堂上援引理由：{reason_text}{riders_text}。",
        "evaluation": evaluation,
        "turns_used": int(c.get("turns_done") or 0),
    }
    trick_info = case_dict.get("trick")
    if isinstance(trick_info, dict) and trick_info.get("key"):
        outcome["trick"] = {"key": trick_info.get("key") or "", "name": trick_info.get("name") or "",
                            "desc": trick_info.get("desc") or ""}

    st["phase"] = "verdict"
    st["outcome"] = outcome
    st["verdict_req"] = {
        "accused_id": accused_id, "guilty": guilty, "tier": tier,
        "severity": chosen_sev, "reasons": list(verdict_req.get("reasons") or []),
        "riders": chosen_riders,
    }
    st["seq"] = int(st.get("seq", 0)) + 1
    return st, outcome


def adjudicate_unsolved(state, case_dict, law_context, cfg=None):
    return adjudicate_session(
        state, case_dict, law_context,
        {"accused_id": "unsolved", "guilty": False, "reasons": ["疑罪从轻"], "riders": []},
        cfg=cfg,
    )
