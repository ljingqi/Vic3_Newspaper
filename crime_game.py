#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""罪案与法网 · 互动侦审小游戏纯函数引擎与落盘层 (crime_game.py)
==============================================================
职责：
1. `compile_bundle(bundle)` — 将构建期落盘的 `data/crime_case_<年>.json`（多案池）
   编译为阅读页前端可离线游玩的结构化数据（含两幕行动表、线索卡、量刑滑杆菜单）；
2. `adjudicate(case_dict, actions, arrest_id, verdict)` — 服务端重放玩家在第一幕（警察）
   与第二幕（法官）的行动与裁决，校验合法性，确定性映射为与 `journal_save` 同结构的 `outcome`；
3. `render_sections(case_dict, outcome, trick, play_log, accused_id)` — 复用 `journal_save`
   共享纯函数拼装 5 板块素材（case / victim / perpetrator / justice / impact），
   与既有杂志罪案管线口径一致；
4. `generate_crime_article(folder, year, payload, cfg)` — 调 `magazine.generate_appendix_article`
   生成单篇 5 板块特稿，按 `case_id` 标记块追加（或覆写）到 `杂志_<年>.md` 末尾并重建阅读页。
"""

import base64
import datetime
import json
import os
import re

import journal
import journal_save as JS

# ---------------------------------------------------------------------------
# 玩法常量
# ---------------------------------------------------------------------------

POLICE_DAYS_BY_LAW = {
    "law_no_police": 3,
    "law_local_police": 4,
    "law_dedicated_police": 5,
    "law_militarized_police": 6,
}

# 诡计反制映射: key -> 允许反制它的行动集合（命中任意一项即识破诡计）
_TRICK_EVIDENCE_KEYS = frozenset((
    "destroy_evidence", "arson_fire", "moved_body", "fake_suicide",
    "sink_body", "body_to_anatomy", "poison_food", "tamper_recipe",
))
_TRICK_AUDIT_KEYS = frozenset(("bribe_clerks", "destroy_ledger", "forge_papers"))
_TRICK_TIP_KEYS = frozenset(("frame_report", "press_letters"))
_TRICK_ALIBI_KEYS = frozenset(("disguise", "alias_identity", "bells_alibi",
                               "burn_letters", "herbal_cover"))

VERDICT_REASON_TAGS = (
    ("依律常例", "all"),
    ("证据确凿", "all"),
    ("以儆效尤", "all"),
    ("案涉政治", "political"),
    ("念其贫苦", "lower_class"),
    ("顾念体面", "upper_class"),
    ("疑罪从轻", "all"),
    ("舆情汹汹", "all"),
)

_CLASS_ZH = {
    "upper_class": "上层阶层",
    "middle_class": "中层阶层",
    "lower_class": "下层平民",
}

_TIER_ZH = {
    "lenient": "从轻处置",
    "standard": "常规刑罚",
    "harsh": "从重严惩",
    "capital": "极刑（死刑）",
}


def _find_culprit(case_dict):
    for s in (case_dict.get("people") or {}).get("suspects") or []:
        if s.get("is_culprit"):
            return s
    suspects = (case_dict.get("people") or {}).get("suspects") or []
    return suspects[0] if suspects else None


def _find_suspect(case_dict, sid):
    for s in (case_dict.get("people") or {}).get("suspects") or []:
        if s.get("id") == sid:
            return s
    return None


def _compute_max_days(case_dict):
    pol = case_dict.get("police") or {}
    c = case_dict.get("case") or {}
    base = POLICE_DAYS_BY_LAW.get(pol.get("policing_law"), 4)
    base += (int(pol.get("police_level") or 0)) // 2
    political = (c.get("crime_type") == "terrorism" or c.get("motive") == "political")
    if political and pol.get("internal_law") in ("law_secret_police", "law_shinsengumi",
                                                "law_national_guard"):
        base += 1
    return max(3, min(8, base))


def _allowed_verdict_tiers(case_dict):
    penal = case_dict.get("penal") or {}
    c = case_dict.get("case") or {}
    laws = set(penal.get("laws") or [])
    tiers = ["lenient", "standard", "harsh"]
    political = (c.get("motive") == "political" or c.get("crime_type") == "terrorism")
    outlawed = "law_outlawed_dissent" in laws
    death_ok = bool(penal.get("death_available")) or (political and outlawed)
    eligible = (c.get("crime_type") in ("murder", "terrorism")
                or (political and outlawed))
    if death_ok and eligible:
        tiers.append("capital")
    return tiers


def _build_sentencing_menu(case_dict):
    """为每位嫌疑对象 × 合法档位 × 5 档轻重预计算确定性判词文本。"""
    penal = case_dict.get("penal") or {}
    fw = penal.get("framework_dict") or {
        "dominant": penal.get("dominant") or "imprisonment",
        "secondary": penal.get("secondary"),
        "death_available": bool(penal.get("death_available")),
        "basis": penal.get("basis") or "",
    }
    laws = penal.get("laws") or []
    fine_m = penal.get("fine_monthly")
    unit = penal.get("unit") or "英镑"
    rate = penal.get("rate")
    c_obj = case_dict.get("case") or {}
    victim_min = ((case_dict.get("people") or {}).get("victim") or {}).get("pop_min") or {}
    tiers = _allowed_verdict_tiers(case_dict)

    menu = {}
    for s in (case_dict.get("people") or {}).get("suspects") or []:
        sid = s["id"]
        s_min = s.get("pop_min") or {}
        per_tier = {}
        for tier in tiers:
            if tier == "capital":
                sent = JS._crime_sentence(
                    c_obj, laws, fw, 92, "capital", s_min, victim_min,
                    fine_monthly=fine_m, unit=unit, rate=rate,
                )
                per_tier[tier] = {
                    "label": _TIER_ZH[tier],
                    "steps": [{"severity": 92, "sentence": sent}],
                }
            else:
                lo, hi = JS._PENAL_TIER_BOUNDS[tier]
                steps = []
                for k in range(5):
                    sev = int(round(lo + (hi - lo - 1) * (k / 4.0)))
                    sent = JS._crime_sentence(
                        c_obj, laws, fw, sev, tier, s_min, victim_min,
                        fine_monthly=fine_m, unit=unit, rate=rate,
                    )
                    steps.append({"severity": sev, "sentence": sent})
                per_tier[tier] = {"label": _TIER_ZH[tier], "steps": steps}
        menu[sid] = per_tier
    return tiers, menu


def _trick_is_countered(trick, actions, culprit_id, has_forensics):
    if not trick:
        return True
    tkey = trick.get("key")
    act_set = set(actions or [])
    if tkey in _TRICK_EVIDENCE_KEYS:
        return ("forensics" in act_set) if has_forensics else ("re_inspect" in act_set)
    if tkey == "silence_witness":
        # 须在前两日（前两个耗日行动内）执行保护
        day_spent = 0
        for a in (actions or []):
            if a == "protect_witness":
                return day_spent < 2
            if a != "inspect_scene":
                day_spent += 1
        return False
    if tkey == "train_alibi":
        return "check_railway" in act_set
    if tkey in _TRICK_AUDIT_KEYS:
        return "audit_yamen" in act_set
    if tkey in _TRICK_TIP_KEYS:
        return "trace_tip" in act_set
    if tkey in _TRICK_ALIBI_KEYS:
        return f"alibi:{culprit_id}" in act_set
    return "forensics" in act_set or f"alibi:{culprit_id}" in act_set


def _action_clue(case_dict, action_id, trick_countered=False):
    """确定性生成单个侦办行动返回的线索文本与元数据（供前端实时展示与服务端重放共用）。"""
    c = case_dict.get("case") or {}
    people = case_dict.get("people") or {}
    victim = people.get("victim") or {}
    witness = people.get("witness") or {}
    ev = case_dict.get("evidence") or {}
    trick = case_dict.get("trick")
    culprit = _find_culprit(case_dict) or {}
    culprit_id = culprit.get("id")
    tkey = (trick or {}).get("key")

    if action_id == "inspect_scene":
        bits = [f"案发于{c.get('season', '')}{c.get('time', '')}，地点在{c.get('place', '')}（{c.get('scene', '')}）。"]
        if ev.get("scene_phys"):
            bits.append(f"现场实物：{ev['scene_phys']}")
        if culprit.get("evidence"):
            if tkey in _TRICK_EVIDENCE_KEYS and not trick_countered:
                bits.append(f"现场似遭人为扰动，隐约残存「{culprit['evidence']}」痕迹，须进一步化验或细勘方能坐实。")
            else:
                bits.append(f"现场遗留关键物证：{culprit['evidence']}。")
        elif culprit.get("tool_items"):
            bits.append(f"现场留有与「{culprit['tool_items'][0]}」相符的使用痕迹。")
        if victim.get("evidence"):
            bits.append(f"受害者随身见有{victim['evidence']}。")
        return {
            "title": "现场勘验笔录",
            "text": "".join(bits),
            "tag": "物证",
            "target": None,
            "strength": 16,
        }

    if action_id in ("forensics", "re_inspect"):
        label = "物证化验报告" if action_id == "forensics" else "二次细勘笔录"
        bits = []
        if culprit.get("good_name") and culprit.get("evidence"):
            bits.append(f"比对确认现场「{culprit['evidence']}」源自常购「{culprit['good_name']}」之人。")
        elif culprit.get("evidence"):
            bits.append(f"确认「{culprit['evidence']}」确系作案人所留。")
        if culprit.get("tool_hint"):
            bits.append(f"器具痕迹指向：{culprit['tool_hint']}")
        if tkey in _TRICK_EVIDENCE_KEYS:
            bits.append(f"勘验同时识破了嫌疑人「{trick['name']}」的遮掩手法，关键物证得以保全！")
        if not bits:
            bits.append("细勘排除了意外可能，确认系蓄意作案。")
        return {
            "title": label,
            "text": "".join(bits),
            "tag": "铁证",
            "target": culprit_id,
            "strength": 28,
            "counters_trick": (tkey in _TRICK_EVIDENCE_KEYS),
        }

    if action_id == "interview_witness":
        bits = [f"证人{witness.get('name', '目击者')}供称："]
        desc_parts = []
        if culprit.get("culture_zh"):
            desc_parts.append(f"口音似{culprit['culture_zh']}人")
        if culprit.get("job_zh"):
            desc_parts.append(f"装束像{culprit['job_zh']}行当")
        if culprit.get("class_key") in _CLASS_ZH:
            desc_parts.append(f"举止近{_CLASS_ZH[culprit['class_key']]}")
        if tkey in ("disguise", "alias_identity"):
            bits.append("案发时对方似有乔装遮面，容貌难辨，仅约略看出" + ("、".join(desc_parts[:2]) if desc_parts else "身材轮廓") + "。")
        else:
            bits.append("案发前后见一人影匆匆离去，" + ("，".join(desc_parts) if desc_parts else "神色慌张") + "。")
        if witness.get("place"):
            bits.append(f"证人案发前后常出入{witness['place']}，所述时间可与街坊互证。")
        return {
            "title": "证人询问笔录",
            "text": "".join(bits),
            "tag": "人证",
            "target": culprit_id,
            "strength": 20 if tkey not in ("disguise", "alias_identity") else 12,
        }

    if action_id == "protect_witness":
        fw2 = (trick or {}).get("first_witness") or {}
        nm = fw2.get("name") or "第一目击者"
        ident = fw2.get("identity") or "街坊"
        return {
            "title": f"保全{nm}证词",
            "text": (f"及时派役护住{ident}{nm}，挫败「灭口目击者」图谋！{nm}供称作案人"
                     f"口音属{culprit.get('culture_zh') or '本地'}，行事熟稔{culprit.get('job_zh') or '其本业'}门路。"),
            "tag": "铁证",
            "target": culprit_id,
            "strength": 26,
            "counters_trick": True,
        }

    if action_id == "check_railway":
        if tkey == "train_alibi":
            txt = (f"核对站房时刻表与售票存根，识破「火车时刻表诡计」！"
                   f"当日班次晚点，{culprit.get('name')}所称乘车时间与行踪自相矛盾。")
            return {"title": "车站班次核查", "text": txt, "tag": "铁证",
                    "target": culprit_id, "strength": 28, "counters_trick": True}
        return {"title": "车站班次核查",
                "text": "查阅当日车站班次与售票簿，未见涉案人跨城乘车记录，作案人当在本地。",
                "tag": "查访", "target": None, "strength": 8}

    if action_id == "audit_yamen":
        if tkey in _TRICK_AUDIT_KEYS:
            txt = (f"清查衙门账房与文书底册，当场识破「{trick['name']}」！涉事胥吏反水，"
                   f"供出{culprit.get('name')}曾托人打点压案。")
            return {"title": "衙门账房清查", "text": txt, "tag": "铁证",
                    "target": culprit_id, "strength": 28, "counters_trick": True}
        return {"title": "衙门账房清查",
                "text": "查阅衙门旧档与账册，未见篡改压案之迹。",
                "tag": "查访", "target": None, "strength": 8}

    if action_id == "trace_tip":
        decoys = [s for s in (people.get("suspects") or []) if not s.get("is_culprit")]
        d_nm = decoys[0]["name"] if decoys else "无辜者"
        if tkey in _TRICK_TIP_KEYS:
            txt = (f"顺纸墨笔迹追查匿名信来源，识破「{trick['name']}」嫁祸之计！"
                   f"信中所指{d_nm}纯属遭人攀诬，笔迹纸张反指向{culprit.get('name')}一脉。")
            return {"title": "匿名信溯源", "text": txt, "tag": "铁证",
                    "target": culprit_id, "strength": 26, "counters_trick": True}
        return {"title": "匿名信溯源", "text": "坊间并无可靠匿名线报。",
                "tag": "查访", "target": None, "strength": 6}

    if action_id.startswith("canvass:"):
        sid = action_id.split(":", 1)[1]
        s = _find_suspect(case_dict, sid)
        if not s:
            return None
        bits = [f"{s['name']}：{s['text_body']}"]
        if s.get("good_name"):
            ev_s = f"（关联物证：{s['evidence']}）" if s.get("evidence") else ""
            bits.append(f"平日惯购{s['good_name']}{ev_s}。")
        if s.get("tool_hint"):
            bits.append(s["tool_hint"])
        return {
            "title": f"查访·{s['name']}",
            "text": "".join(bits),
            "tag": "查访",
            "target": sid,
            "strength": 14 if s.get("is_culprit") else 6,
        }

    if action_id.startswith("alibi:"):
        sid = action_id.split(":", 1)[1]
        s = _find_suspect(case_dict, sid)
        if not s:
            return None
        plc = s.get("place") or "本地集市"
        if s.get("is_culprit"):
            if tkey == "train_alibi" and not trick_countered:
                txt = (f"{s['name']}出示火车票根自称案发时在{plc}外往返，乍看严丝合缝，"
                       "然票面时刻似有蹊跷，须查车站班次方能定夺。")
                return {"title": f"在场核查·{s['name']}", "text": txt, "tag": "疑点",
                        "target": sid, "strength": 12}
            if tkey in _TRICK_ALIBI_KEYS:
                txt = (f"{s['name']}原欲借「{trick['name']}」称案发时身在{plc}，"
                       "经逐户对质当场拆穿，案发时段行踪空白！")
                return {"title": f"在场核查·{s['name']}", "text": txt, "tag": "铁证",
                        "target": sid, "strength": 26, "counters_trick": True}
            txt = (f"{s['name']}自称案发时身在{plc}，但铺主与街坊均称当日未见其踪影，"
                   "在场证明存在明显破绽。")
            return {"title": f"在场核查·{s['name']}", "text": txt, "tag": "疑点",
                    "target": sid, "strength": 22}
        txt = (f"{s['name']}称案发时在{plc}，经邻里与铺户多方互证，其行踪吻合，无作案时间。")
        return {"title": f"在场核查·{s['name']}", "text": txt, "tag": "清白",
                "target": sid, "strength": 10}

    if action_id.startswith("torture:"):
        sid = action_id.split(":", 1)[1]
        s = _find_suspect(case_dict, sid)
        if not s:
            return None
        txt = (f"对{s['name']}用刑审讯后取得画押供状（口供系严刑逼得，真伪须由主审官自断）。")
        return {
            "title": f"刑讯口供·{s['name']}",
            "text": txt,
            "tag": "口供",
            "target": sid,
            "strength": 25,
            "is_torture": True,
        }
    return None


def _available_actions_for_case(case_dict):
    """列出本案第一幕全部可执行行动的定义列表（含成本、分类与解锁说明）。"""
    pol = case_dict.get("police") or {}
    ev = case_dict.get("evidence") or {}
    trick = case_dict.get("trick") or {}
    tkey = trick.get("key")
    suspects = (case_dict.get("people") or {}).get("suspects") or []

    acts = [
        {"id": "inspect_scene", "label": "勘验现场", "cost": 0, "group": "现场",
         "desc": "查验案发地实物与遗留痕迹（首次不耗差役日）"},
    ]
    if ev.get("forensics"):
        acts.append({"id": "forensics", "label": "物证化验", "cost": 1, "group": "现场",
                     "desc": "以近代勘验法化验物证成分，可识破毁证/伪装现场"})
    else:
        acts.append({"id": "re_inspect", "label": "二次细勘", "cost": 1, "group": "现场",
                     "desc": "仔细复勘现场隐蔽痕迹，可防毁证/移尸等障眼法"})
    acts.append({"id": "interview_witness", "label": "询问证人", "cost": 1, "group": "人证",
                 "desc": "向固定证人录供，获取作案人口音、职业与装束线索"})

    if tkey == "silence_witness":
        acts.append({"id": "protect_witness", "label": "保护第一目击者", "cost": 1, "group": "专项",
                     "desc": "前两日内派役保护街头第一目击者，防灭口并取证"})
    if pol.get("has_railway"):
        acts.append({"id": "check_railway", "label": "查车站班次", "cost": 1, "group": "专项",
                     "desc": "核对铁路时刻表与票根，防列车时间差伪证"})
    if tkey in _TRICK_AUDIT_KEYS or (case_dict.get("case") or {}).get("nonviolent"):
        acts.append({"id": "audit_yamen", "label": "查衙门账房", "cost": 1, "group": "专项",
                     "desc": "清查衙署账册文书，防胥吏受贿压案或伪造文书"})
    if tkey in _TRICK_TIP_KEYS:
        acts.append({"id": "trace_tip", "label": "追查匿名信", "cost": 1, "group": "专项",
                     "desc": "循纸墨笔迹追查匿名举报来源，辨别嫁祸之计"})

    for s in suspects:
        acts.append({"id": f"canvass:{s['id']}", "label": f"查访 {s['name']}", "cost": 1,
                     "group": "嫌疑人", "target": s["id"],
                     "desc": "走访其居所、生计、常购物品与随身器具"})
        acts.append({"id": f"alibi:{s['id']}", "label": f"核查 {s['name']} 在场证明", "cost": 1,
                     "group": "嫌疑人", "target": s["id"],
                     "desc": "向铺户与街坊核验其案发时段的行踪"})
        if pol.get("torture_allowed"):
            acts.append({"id": f"torture:{s['id']}", "label": f"刑讯 {s['name']}", "cost": 1,
                         "group": "非常", "target": s["id"],
                         "desc": "用刑逼取画押口供（极易屈打成招，慎用）"})
    return acts


def compile_case(case_dict):
    """编译单桩卷宗为前端离线游玩 JSON（含真凶加密真相块与预计算量刑菜单）。"""
    c = case_dict.get("case") or {}
    people = case_dict.get("people") or {}
    pol = case_dict.get("police") or {}
    penal = case_dict.get("penal") or {}
    imp = case_dict.get("impact") or {}
    trick = case_dict.get("trick")
    culprit = _find_culprit(case_dict) or {}

    max_days = _compute_max_days(case_dict)
    actions = _available_actions_for_case(case_dict)
    # 预先生成每个行动的静态线索结果（含 trick_countered False/True 两种情形仅极少数有差）
    clue_map = {}
    for a in actions:
        aid = a["id"]
        clue_map[aid] = _action_clue(case_dict, aid, trick_countered=False)

    tiers, sentencing_menu = _build_sentencing_menu(case_dict)

    # 嫌疑对象公开卡（不含 is_culprit 明文，防前端误看）
    public_suspects = []
    for s in people.get("suspects") or []:
        plc = s.get("place") or "本地"
        defense = (
            f"「青天大老爷明鉴，案发时小人一直在{plc}，街坊铺主皆可作证，实乃遭人误拿！」"
            if not s.get("is_culprit")
            else f"「案发时我身在{plc}，与受害者并无深仇，绝非我所为！」"
        )
        public_suspects.append({
            "id": s["id"],
            "name": s["name"],
            "job_zh": s.get("job_zh") or "",
            "culture_zh": s.get("culture_zh") or "",
            "religion_zh": s.get("religion_zh") or "",
            "state_zh": s.get("state_zh") or "",
            "class_key": s.get("class_key") or "",
            "class_zh": _CLASS_ZH.get(s.get("class_key"), ""),
            "acc_rank": s.get("acc_rank"),
            "literacy_tier": s.get("literacy_tier") or "",
            "defense": defense,
        })

    # 真相包 base64 编码，仅在法官落槌后由前端解码揭晓
    truth_obj = {
        "culprit_id": culprit.get("id"),
        "culprit_name": culprit.get("name"),
        "motive_text": c.get("motive_text") or "",
        "trick_key": (trick or {}).get("key"),
        "trick_name": (trick or {}).get("name"),
        "trick_desc": (trick or {}).get("desc"),
        "engine_ref": case_dict.get("engine_ref") or {},
    }
    truth_b64 = base64.b64encode(
        json.dumps(truth_obj, ensure_ascii=False).encode("utf-8")
    ).decode("ascii")

    reason_tags = []
    political = (c.get("motive") == "political" or c.get("crime_type") == "terrorism")
    for label, cond in VERDICT_REASON_TAGS:
        if cond == "political" and not political:
            continue
        reason_tags.append({"label": label, "cond": cond})

    return {
        "case_id": case_dict["case_id"],
        "summary": {
            "crime_zh": c.get("crime_zh") or "刑案",
            "crime_type": c.get("crime_type") or "",
            "fatal": bool(c.get("fatal")),
            "place": c.get("place") or "",
            "scene": c.get("scene") or "",
            "bzh": c.get("bzh") or "",
            "season": c.get("season") or "",
            "time": c.get("time") or "",
            "case_head": c.get("case_head") or "",
            "victim_name": (people.get("victim") or {}).get("name") or "受害者",
            "victim_brief": (people.get("victim") or {}).get("role_body") or "",
            "witness_name": (people.get("witness") or {}).get("name") or "证人",
            "ransom_line": c.get("ransom_line") or "",
            "political": political,
        },
        "max_days": max_days,
        "police": {
            "police_lv_zh": pol.get("police_lv_zh") or "",
            "police_card": pol.get("police_card") or "",
            "home_card": pol.get("home_card") or "",
            "bureaucracy_card": pol.get("bureaucracy_card") or "",
            "forensics": bool((case_dict.get("evidence") or {}).get("forensics")),
            "has_railway": bool(pol.get("has_railway")),
            "torture_allowed": bool(pol.get("torture_allowed")),
        },
        "penal": {
            "framework": penal.get("framework") or "",
            "basis": penal.get("basis") or "",
            "death_available": bool(penal.get("death_available")),
            "allowed_tiers": tiers,
            "slavery_active": bool(penal.get("slavery_active")),
        },
        "impact_ctx": {
            "state_line": imp.get("state_line") or "",
            "state_mov_line": imp.get("state_mov_line") or "",
            "slogan_line": imp.get("slogan_line") or "",
            "turmoil_band": imp.get("turmoil_band") or 0,
            "turmoil_pct": imp.get("turmoil_pct") or 0.0,
        },
        "suspects": public_suspects,
        "actions": actions,
        "clues": clue_map,
        "sentencing": sentencing_menu,
        "reason_tags": reason_tags,
        "truth_b64": truth_b64,
    }


def compile_bundle(bundle):
    """编译某年多案卷宗包为前端内嵌对象。"""
    if not bundle or not bundle.get("cases"):
        return None
    return {
        "year": bundle.get("year"),
        "player": bundle.get("player"),
        "cases": [compile_case(c) for c in bundle["cases"]],
    }


# ---------------------------------------------------------------------------
# 服务端确定性裁决重放
# ---------------------------------------------------------------------------

def adjudicate(case_dict, actions, arrest_id, verdict):
    """服务端重放并校验玩家两幕操作，返回 (outcome, trick_out, play_log, accused_id)。"""
    actions = list(actions or [])
    avail = {a["id"]: a for a in _available_actions_for_case(case_dict)}
    max_days = _compute_max_days(case_dict)

    seen = set()
    spent = 0
    valid_actions = []
    for aid in actions:
        if aid not in avail:
            raise ValueError(f"本案不支持该侦办行动: {aid}")
        if aid in seen:
            raise ValueError(f"重复执行侦办行动: {aid}")
        cost = int(avail[aid]["cost"])
        if spent + cost > max_days:
            raise ValueError(f"差役日超限（最多 {max_days} 日）")
        seen.add(aid)
        spent += cost
        valid_actions.append(aid)

    culprit = _find_culprit(case_dict)
    culprit_id = culprit["id"] if culprit else None
    has_forensics = bool((case_dict.get("evidence") or {}).get("forensics"))
    trick_raw = case_dict.get("trick")
    trick_out = None
    if trick_raw:
        countered = _trick_is_countered(trick_raw, valid_actions, culprit_id, has_forensics)
        trick_out = dict(trick_raw)
        trick_out["success"] = (not countered)
        base_sd = trick_raw.get("base_solve_delta", -25)
        trick_out["solve_delta"] = (base_sd if trick_out["success"]
                                    else min(15, max(5, -base_sd // 3)))
        trick_out["severity_delta"] = (trick_raw.get("base_severity_delta", 0)
                                       if trick_out["success"] else 0)
        if trick_out.get("first_witness"):
            fw2 = dict(trick_out["first_witness"])
            fw2["status"] = "已死亡" if trick_out["success"] else "死里逃生"
            trick_out["first_witness"] = fw2

    # 计算线索证据分
    clue_score = 0
    tortured_ids = []
    action_labels = []
    for aid in valid_actions:
        cl = _action_clue(case_dict, aid, trick_countered=bool(trick_out and not trick_out["success"]))
        if cl:
            clue_score += int(cl.get("strength") or 0)
            if cl.get("is_torture"):
                tortured_ids.append(cl.get("target"))
        action_labels.append(avail[aid]["label"])
    solve_score = max(0.0, min(100.0, float(clue_score)))

    penal = case_dict.get("penal") or {}
    c_obj = case_dict.get("case") or {}
    victim_min = ((case_dict.get("people") or {}).get("victim") or {}).get("pop_min") or {}

    outcome = {
        "framework": penal.get("framework") or "",
        "basis": penal.get("basis") or "",
        "death_available": bool(penal.get("death_available")),
        "fine_baseline_monthly": penal.get("fine_monthly"),
        "solve_score": round(solve_score, 1),
        "solve_tier": "unsolved",
        "sentence": None,
        "miscarriage": None,
        "culprit_name": None,
        "player_driven": True,
    }
    if trick_out:
        outcome["trick"] = trick_out

    verdict = verdict or {}
    accused = _find_suspect(case_dict, arrest_id) if arrest_id else None
    if arrest_id and not accused:
        raise ValueError(f"无效的缉拿对象: {arrest_id}")

    inv_parts = []
    if action_labels:
        inv_parts.append("侦办期间先后执行了" + "、".join(action_labels[:6]) + f"（共耗{spent}个差役日）")
    else:
        inv_parts.append("侦办人手未及深入勘查")
    if trick_out:
        inv_parts.append(
            f"识破了嫌疑人「{trick_out['name']}」之计"
            if not trick_out["success"]
            else f"未能识破嫌疑人「{trick_out['name']}」之计"
        )

    trial_parts = []
    custom_reason = None

    if accused is None:
        outcome["solve_tier"] = "unsolved"
        outcome["verdict_tier"] = "unsolved"
        outcome["verdict_summary"] = "案件未破，悬案收束"
        inv_parts.append("终以证据难继而存疑结案")
        trial_parts.append("本案未移送公堂审理，暂作悬案归档")
        accused_id = None
    else:
        accused_id = accused["id"]
        is_right = bool(accused.get("is_culprit"))
        used_torture = accused_id in tortured_ids
        inv_parts.append(
            f"缉拿{accused['name']}归案移送审理"
            + ("（侦办中曾对其动刑取供）" if used_torture else "")
        )
        guilty = bool(verdict.get("guilty"))
        reasons = [str(r).strip() for r in (verdict.get("reasons") or []) if str(r).strip()][:3]
        reason_str = "、".join(reasons)

        if guilty:
            allowed = _allowed_verdict_tiers(case_dict)
            vtier = str(verdict.get("tier") or "standard")
            if vtier not in allowed:
                raise ValueError(f"当年刑法框架下不允许该量刑档位: {vtier}")
            sev_raw = verdict.get("severity")
            if vtier == "capital":
                sev = 92
            else:
                lo, hi = JS._PENAL_TIER_BOUNDS[vtier]
                sev = int(sev_raw) if isinstance(sev_raw, (int, float)) else (lo + hi) // 2
                sev = max(lo, min(hi - 1, sev))
            fw = penal.get("framework_dict") or {
                "dominant": penal.get("dominant") or "imprisonment",
                "secondary": penal.get("secondary"),
                "death_available": bool(penal.get("death_available")),
                "basis": penal.get("basis") or "",
            }
            sentence = JS._crime_sentence(
                c_obj, penal.get("laws") or [], fw, sev, vtier,
                accused.get("pop_min") or {}, victim_min,
                fine_monthly=penal.get("fine_monthly"),
                unit=penal.get("unit") or "英镑",
                rate=penal.get("rate"),
            )
            outcome["solve_tier"] = "convicted"
            outcome["verdict_tier"] = vtier
            outcome["severity"] = sev
            outcome["sentence"] = sentence
            if not is_right:
                outcome["miscarriage"] = "wrongful"
                outcome["culprit_name"] = culprit["name"] if culprit else None
            if reason_str:
                custom_reason = f"依据现行刑法框架，主审官审酌{reason_str}，{_TIER_ZH[vtier]}。"
            trial_parts.append(
                f"主审官当庭审理{accused['name']}一案，裁定有罪，{sentence.rstrip('。')}"
                + (f"（判词侧重：{reason_str}）" if reason_str else "")
            )
            if not is_right and culprit:
                trial_parts.append(f"后经复查始知真凶实系{culprit['name']}，原判系错判，冤情昭雪")
        else:
            outcome["solve_tier"] = "acquitted"
            outcome["verdict_tier"] = "acquitted"
            if not is_right:
                outcome["miscarriage"] = "framed"
                outcome["culprit_name"] = culprit["name"] if culprit else None
                outcome["verdict_summary"] = (
                    f"无罪开释（蒙冤被诬，真凶{outcome['culprit_name'] or '身份未明'}仍在逃）"
                )
            else:
                outcome["verdict_summary"] = "无罪开释（证据不足或贵势庇护）"
            if reason_str:
                custom_reason = f"依据现行刑法框架，主审官审酌{reason_str}，宣告无罪开释。"
            trial_parts.append(
                f"主审官当庭审理{accused['name']}一案，裁定无罪开释"
                + (f"（理由：{reason_str}）" if reason_str else "")
            )
            if not is_right and culprit:
                trial_parts.append(f"{accused['name']}实系无辜蒙冤，真凶{culprit['name']}仍逍遥法外")

    play_log = {
        "investigation_summary": "；".join(inv_parts) + "。",
        "trial_summary": "；".join(trial_parts) + "。",
        "custom_reason": custom_reason,
        "spent_days": spent,
        "max_days": max_days,
        "actions": valid_actions,
    }
    return outcome, trick_out, play_log, accused_id


# ---------------------------------------------------------------------------
# 玩家结局 → 5 板块素材（与 _pool_crime_case 同口径）
# ---------------------------------------------------------------------------

def _build_evidence_lines_from_case(case_dict, accused, outcome, trick, scope="full"):
    people = case_dict.get("people") or {}
    victim = people.get("victim") or {}
    witness = people.get("witness") or {}
    ev = case_dict.get("evidence") or {}
    c = case_dict.get("case") or {}

    lines = ["物证与在场证明："] if scope != "impact" else []
    if scope == "full":
        role_entries = (("受害者", victim), ("犯罪嫌疑人", accused), ("证人", witness))
    elif scope == "suspect":
        role_entries = (("犯罪嫌疑人", accused),)
    else:
        role_entries = ()

    for role, person in role_entries:
        if not person:
            continue
        bits = []
        if role == "犯罪嫌疑人" and person.get("good_name"):
            bits.append(f"常购{person['good_name']}")
        if person.get("evidence"):
            bits.append(f"可作物证：{person['evidence']}")
        if person.get("place"):
            if role == "犯罪嫌疑人":
                bits.append(f"案发时自称在{person['place']}")
            elif role == "证人":
                bits.append(f"案发前后常出入{person['place']}")
            else:
                bits.append(f"常出入{person['place']}")
        if bits:
            lines.append(f"- 【{role}】{'，'.join(bits)}。")

    if ev.get("scene_phys"):
        lines.append(f"- 案发现场实物：{ev['scene_phys']}")

    eo = JS._crime_evidence_outcome(
        outcome, trick, bool(ev.get("forensics")),
        crime_type=c.get("crime_type"), subtype=c.get("subtype"),
    )
    if eo:
        lines.append(f"- 勘验与结局：{eo}。")
    return lines


def render_sections(case_dict, outcome, trick, play_log, accused_id=None):
    """按 _pool_crime_case 同一结构拼装 5 板块素材字典。"""
    c = case_dict.get("case") or {}
    people = case_dict.get("people") or {}
    victim = people.get("victim") or {}
    witness = people.get("witness") or {}
    culprit = _find_culprit(case_dict)
    accused = _find_suspect(case_dict, accused_id) if accused_id else culprit
    pol = case_dict.get("police") or {}
    imp = case_dict.get("impact") or {}
    police_lv = pol.get("police_lv_zh") or "初具雏形"

    # 若缉拿的是陪绑者（蒙冤或错判），角色表中【犯罪嫌疑人】为陪绑者，【真凶】为原真嫌疑人
    show_culprit_4th = bool(
        accused and culprit and accused["id"] != culprit["id"]
        and outcome.get("miscarriage") in ("framed", "wrongful")
    )
    culprit_line = (f"\n- 【真凶】{culprit['role_body']}" if show_culprit_4th else "")
    role_table = (
        "全篇" + ("四角色身份固定" if show_culprit_4th else "三角色身份固定") + "：\n"
        + f"- 【受害者】{victim.get('role_body', '')}\n"
        + f"- 【犯罪嫌疑人】{(accused or {}).get('role_body', '')}\n"
        + f"- 【证人】{witness.get('role_body', '')}"
        + culprit_line
    )

    outcome_line = JS._crime_outcome_line(outcome, police_lv)
    verdict_line, verdict_reason = JS._crime_verdict_lines(
        c, outcome,
        culprit_name=outcome.get("culprit_name"),
        murderer=(accused or {}).get("pop_min") or {},
        custom_reason=(play_log or {}).get("custom_reason"),
    )
    ev_full = _build_evidence_lines_from_case(case_dict, accused, outcome, trick, scope="full")
    ev_impact = _build_evidence_lines_from_case(case_dict, accused, outcome, trick, scope="impact")

    case_head = c.get("case_head") or ""
    bzh = c.get("bzh") or "本地建筑"
    place = c.get("place") or "本地"
    hub_label = c.get("hub_label") or "城邑"

    # 1. case (案件卷宗)
    case_lines = [
        case_head,
        f"受害者工作建筑：{bzh}（位于{place}）。",
        role_table,
        f"动机：{c.get('motive_text', '')}",
    ]
    if c.get("mov_line"):
        case_lines.append(c["mov_line"])
    if c.get("ransom_line"):
        case_lines.append(c["ransom_line"])
        if c.get("subtype") == "political_kidnapping":
            case_lines.append("绑匪另提政治条件，以要员安全为质。")
    if (accused or {}).get("tool_hint"):
        case_lines.append(f"犯罪嫌疑人职业线索：{accused['tool_hint']}")
    if trick and trick.get("first_witness"):
        fw2 = trick["first_witness"]
        case_lines.append(f"第一目击者：{fw2['name']}（{fw2['identity']}），结局：{fw2['status']}。")
    if outcome_line:
        case_lines.append(outcome_line)
    case_lines.extend(ev_full)
    case_lines.extend(c.get("role_extra") or [])
    case_lines.extend(c.get("flavor") or [])
    case_lines.append(f"开篇请立起案发地（{hub_label}）的场景与人物，可按案件类型还原案发经过。")

    # 2. victim (受害者与证人)
    victim_lines = [
        case_head,
        role_table,
        f"受害者工作建筑：{bzh}（位于{place}）。",
    ]
    victim_lines.extend(ev_full)
    victim_lines.append(
        "本板块从【受害者】与【证人】两位的视角写案发前后的生活、现场与听闻，"
        "以名单所列的职业/文化/宗教/生活水平塑造人物。"
    )
    if outcome_line:
        victim_lines.append(outcome_line)

    # 3. perpetrator (嫌疑人与动机)
    perp_lines = [
        case_head,
        role_table,
        f"动机：{c.get('motive_text', '')}",
    ]
    if c.get("mov_line"):
        perp_lines.append(c["mov_line"])
    if c.get("crime_type") == "terrorism":
        perp_lines.append(
            "本板块从【犯罪嫌疑人】一人的视角写犯罪嫌疑人的处境与动机，"
            "交代其投身的政治运动背景与具体行动形式。"
        )
    else:
        perp_lines.append(
            "本板块从【犯罪嫌疑人】一人的视角写犯罪嫌疑人的处境与动机，"
            "经济落差、文化隔阂或个人积怨均按上文动机展开。"
        )
    perp_lines.extend(ev_full)
    if outcome_line:
        perp_lines.append(outcome_line)

    # 4. justice (法网与衙门)
    justice_lines = [case_head, role_table]
    if pol.get("police_card"):
        justice_lines.append(pol["police_card"])
    if pol.get("home_card"):
        justice_lines.append(pol["home_card"])
    if pol.get("bureaucracy_card"):
        justice_lines.append(pol["bureaucracy_card"])
    justice_lines.extend(ev_full)
    fw_line = f"现行刑法框架：{outcome['framework']}"
    if outcome.get("basis"):
        fw_line += f"（依据：{outcome['basis']}）"
    justice_lines.append(fw_line + "。")
    justice_lines.append(
        f"破案结果：{JS._CRIME_SOLVE_TIER_ZH[outcome['solve_tier']]}——"
        f"{JS._crime_outcome_reason(outcome['solve_tier'], police_lv, outcome)}"
    )
    justice_lines.append(verdict_line)
    justice_lines.append(f"判决理由：{verdict_reason}")
    if trick:
        justice_lines.append(JS._crime_trick_line(trick, style="justice"))
        if trick.get("first_witness"):
            fw2 = trick["first_witness"]
            justice_lines.append(f"第一目击者：{fw2['name']}（{fw2['identity']}），结局：{fw2['status']}。")
    if (play_log or {}).get("investigation_summary"):
        justice_lines.append(f"侦办经过：{play_log['investigation_summary']}")
    if (play_log or {}).get("trial_summary"):
        justice_lines.append(f"庭审经过：{play_log['trial_summary']}")
    justice_lines.append(
        "本板块请写案件进入法网后的后续——侦办、缉凶、庭审或悬案收束，"
        "尺度落在上文所列法律与机构之内。"
    )

    # 5. impact (判决之后)
    impact_lines = [
        "本期为案件了结后的社会余波报道：",
        verdict_line,
        f"判决理由：{verdict_reason}",
    ]
    if trick:
        impact_lines.append(JS._crime_trick_line(trick, style="impact"))
        if trick.get("first_witness"):
            fw2 = trick["first_witness"]
            impact_lines.append(f"第一目击者：{fw2['name']}（{fw2['identity']}），结局：{fw2['status']}。")
    if imp.get("state_line"):
        impact_lines.append(imp["state_line"])
    if imp.get("nat_line"):
        impact_lines.append(imp["nat_line"])
    if imp.get("nat_mov_line"):
        impact_lines.append(imp["nat_mov_line"])
    if imp.get("state_mov_line"):
        impact_lines.append(imp["state_mov_line"])
    if imp.get("slogan_line"):
        impact_lines.append(imp["slogan_line"])
    impact_lines.append(f"社会舆论方向：{JS._crime_impact_direction(outcome, trick)}。")
    if (play_log or {}).get("trial_summary"):
        impact_lines.append(f"审结纪实：{play_log['trial_summary']}")
    impact_lines.extend(ev_impact)
    impact_lines.append(
        "本板块写案件了结后的社会余波，围绕上文判决、诡计、机构与动乱数据展开；"
        "非暴力案（盗窃/勒索/欺诈/走私等）按非暴力性质写，"
        "绑架/政治绑架案受害者获救或放归、安然无恙。"
    )

    return {
        "case": "\n".join(case_lines),
        "victim": "\n".join(victim_lines),
        "perpetrator": "\n".join(perp_lines),
        "justice": "\n".join(justice_lines),
        "impact": "\n".join(impact_lines),
    }


# ---------------------------------------------------------------------------
# 持久化与杂志文末追加/覆写/删除
# ---------------------------------------------------------------------------

def _records_path(base_dir, year):
    return os.path.join(base_dir, "data", f"crime_game_{year}.json")


def load_game_records(base_dir, year):
    path = _records_path(base_dir, year)
    if not os.path.isfile(path):
        return {"year": int(year), "records": {}}
    try:
        with open(path, encoding="utf-8") as f:
            obj = json.load(f)
        if isinstance(obj, dict) and isinstance(obj.get("records"), dict):
            return obj
    except Exception:
        pass
    return {"year": int(year), "records": {}}


def save_game_records(base_dir, year, data):
    path = _records_path(base_dir, year)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return path


def _block_pattern(case_id):
    cid_esc = re.escape(str(case_id))
    return re.compile(
        rf"(?:\n\n---\n\n)?<!--\s*crime_game:begin\s+id={cid_esc}\b[^>]*-->"
        rf".*?<!--\s*crime_game:end\s+id={cid_esc}\s*-->",
        re.DOTALL,
    )


def upsert_magazine_appendix(mag_path, year, case_id, article_md):
    """把互动罪案特稿按 case_id 标记块追加或覆写到杂志_<年>.md 末尾。"""
    if not os.path.isfile(mag_path):
        raise FileNotFoundError(f"未找到当年杂志文件: {mag_path}")
    with open(mag_path, encoding="utf-8") as f:
        orig = f.read()
    wrapped = (
        f"<!-- crime_game:begin id={case_id} year={year} -->\n"
        f"{article_md.strip()}\n"
        f"<!-- crime_game:end id={case_id} -->"
    )
    pat = _block_pattern(case_id)
    if pat.search(orig):
        updated = pat.sub(f"\n\n---\n\n{wrapped}", orig, count=1)
    else:
        updated = orig.rstrip() + f"\n\n---\n\n{wrapped}\n"
    with open(mag_path, "w", encoding="utf-8") as f:
        f.write(updated.rstrip() + "\n")
    return mag_path


def remove_magazine_appendix(mag_path, case_id):
    """从杂志_<年>.md 删除指定 case_id 的互动罪案标记块。"""
    if not os.path.isfile(mag_path):
        return False
    with open(mag_path, encoding="utf-8") as f:
        orig = f.read()
    pat = _block_pattern(case_id)
    if not pat.search(orig):
        return False
    updated = pat.sub("", orig, count=1).rstrip() + "\n"
    with open(mag_path, "w", encoding="utf-8") as f:
        f.write(updated)
    return True


def _extract_magazine_intro(mag_path):
    """截取杂志_<年>.md 首个分隔线 --- 之前的导言部分，供单篇特稿生成复用。"""
    if not os.path.isfile(mag_path):
        return ""
    with open(mag_path, encoding="utf-8") as f:
        text = f.read()
    # 去掉文件头注释行
    text = re.sub(r"^\s*<!--.*?-->\s*", "", text, count=1, flags=re.DOTALL)
    parts = re.split(r"\n\s*---\s*\n", text, maxsplit=1)
    return (parts[0] or "").strip()


def generate_crime_article(folder, year, payload, cfg=None):
    """端到端：重放玩家选择 → 拼 5 板块素材 → 调杂志单篇管线生成 → 追加至杂志并重建阅读页。"""
    cfg = cfg or journal.load_config()
    base_dir = os.path.join(cfg["journal_dir"], folder)
    bundle = JS.load_crime_case_bundle(base_dir, year)
    if not bundle or not bundle.get("cases"):
        raise FileNotFoundError(f"未找到 {folder} {year} 年侦审卷宗包（data/crime_case_{year}.json）")

    case_id = str((payload or {}).get("case_id") or bundle["cases"][0]["case_id"])
    case_dict = next((c for c in bundle["cases"] if c.get("case_id") == case_id), None)
    if not case_dict:
        raise ValueError(f"卷宗包中无该案件: {case_id}")

    actions = (payload or {}).get("actions") or []
    arrest_id = (payload or {}).get("arrest_id")
    verdict = (payload or {}).get("verdict") or {}

    outcome, trick_out, play_log, accused_id = adjudicate(
        case_dict, actions, arrest_id, verdict
    )
    sections = render_sections(
        case_dict, outcome, trick_out, play_log, accused_id=accused_id
    )

    # 离线组装杂志生成所需的 jdata
    snap_path = os.path.join(base_dir, "data", f"snapshot_{year}.json")
    if not os.path.isfile(snap_path):
        raise FileNotFoundError(f"未找到 {folder} {year} 年快照: {snap_path}")
    with open(snap_path, encoding="utf-8") as f:
        snap = json.load(f)
    jdata = JS.build_journal_data(snap)
    jdata["output_dir"] = folder

    mag_cache = {}
    mc_path = os.path.join(base_dir, "data", f"magazine_data_{year}.json")
    if os.path.isfile(mc_path):
        try:
            with open(mc_path, encoding="utf-8") as f:
                mc_obj = json.load(f)
            mag_cache = mc_obj.get("data") or mc_obj or {}
        except Exception:
            mag_cache = {}
    mag_dict = dict(mag_cache)
    mag_dict["crime"] = {
        "sections": sections,
        "crime_type": (case_dict.get("case") or {}).get("crime_type"),
        "fatal": bool((case_dict.get("case") or {}).get("fatal")),
        "outcome": outcome,
    }
    if (case_dict.get("case") or {}).get("subtype"):
        mag_dict["crime"]["subtype"] = case_dict["case"]["subtype"]
    jdata["magazine"] = mag_dict

    mag_path = os.path.join(base_dir, "杂志", f"杂志_{year}.md")
    intro = _extract_magazine_intro(mag_path)

    import magazine
    title, article_md = magazine.generate_appendix_article(
        jdata, cfg, article_key="crime", intro=intro, title_prefix="增刊·"
    )
    upsert_magazine_appendix(mag_path, year, case_id, article_md)

    recs = load_game_records(base_dir, year)
    rec = {
        "case_id": case_id,
        "title": title,
        "crime_zh": (case_dict.get("case") or {}).get("crime_zh") or "",
        "actions": play_log["actions"],
        "arrest_id": accused_id,
        "verdict": verdict,
        "outcome": outcome,
        "play_log": play_log,
        "created_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
    }
    recs["records"][case_id] = rec
    save_game_records(base_dir, year, recs)

    import htmlview
    htmlview.rebuild_session(cfg["journal_dir"], folder)
    return rec, article_md


def reset_crime_article(folder, year, case_id, cfg=None):
    """删除指定 case_id 的杂志追加块与游玩记录并重建阅读页。"""
    cfg = cfg or journal.load_config()
    base_dir = os.path.join(cfg["journal_dir"], folder)
    mag_path = os.path.join(base_dir, "杂志", f"杂志_{year}.md")
    removed_md = remove_magazine_appendix(mag_path, case_id)
    recs = load_game_records(base_dir, year)
    removed_rec = recs["records"].pop(case_id, None) is not None
    save_game_records(base_dir, year, recs)
    if removed_md or removed_rec:
        import htmlview
        htmlview.rebuild_session(cfg["journal_dir"], folder)
    return bool(removed_md or removed_rec)
