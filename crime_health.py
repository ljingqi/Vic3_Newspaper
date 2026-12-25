#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""罪案互动小游戏：简易版 RimWorld 风格人物健康系统（纯函数、0 LLM、服务端专用）。

设计取法 RimWorld Core Defs：
- 16 个核心人体部位 + `whole_body` 虚拟根（区分 Outside / Inside、skin / solid / vital 与功能标签）；
- 局部创伤与全局 Hediff 词条（枪伤/刺伤/割伤/淤伤/骨折/压伤/烧伤/勒痕/抓伤/旧伤疤痕/失血/毒素积聚/极度疲惫/缺氧惊悸/醉酒/迷药）；
- 机能级联计算（疼痛 5 档、流血率、意识/语言/移动/操作 4 项机能、总状态徽章）；
- 验尸前后可见性控制（未勘验尸体显示「未勘验」，开验格目后解锁完整伤痕图谱）；
- 刑讯逼供（区分明刑外伤与无痕暗审）与 `silence_witness` 证人暗算联动；
- 输出精炼中文状态描述供 LLM 对话注入，以及结构化双栏健康卡供前端渲染。
"""

import copy
import hashlib

# ---------------------------------------------------------------------------
# 1. 核心部位树（精简自 RimWorld Bodies_Humanlike.xml）
# ---------------------------------------------------------------------------

BODY_PARTS = {
    "whole_body": {"zh": "全身", "parent": None, "hp": 100, "depth": "global", "order": 0, "tags": ()},
    "head": {"zh": "头部", "parent": "neck", "hp": 25, "depth": "outside", "skin": True, "bleed_mult": 2.0, "order": 10, "tags": ()},
    "skull": {"zh": "颅骨", "parent": "head", "hp": 25, "depth": "inside", "solid": True, "order": 11, "tags": ()},
    "brain": {"zh": "大脑", "parent": "skull", "hp": 10, "depth": "inside", "vital": True, "order": 12, "tags": ("consciousness",)},
    "left_eye": {"zh": "左眼", "parent": "head", "hp": 10, "depth": "outside", "order": 13, "tags": ("sight",)},
    "right_eye": {"zh": "右眼", "parent": "head", "hp": 10, "depth": "outside", "order": 14, "tags": ("sight",)},
    "jaw": {"zh": "下颌", "parent": "head", "hp": 20, "depth": "outside", "solid": True, "order": 15, "tags": ("talking",)},
    "tongue": {"zh": "舌头", "parent": "jaw", "hp": 10, "depth": "inside", "order": 16, "tags": ("talking",)},
    "neck": {"zh": "颈部", "parent": "torso", "hp": 25, "depth": "outside", "skin": True, "bleed_mult": 4.0, "vital": True, "order": 20, "tags": ("talking_path", "breathing_path")},
    "torso": {"zh": "躯干", "parent": None, "hp": 40, "depth": "outside", "skin": True, "vital": True, "order": 30, "tags": ()},
    "ribcage": {"zh": "胸肋", "parent": "torso", "hp": 30, "depth": "inside", "solid": True, "order": 31, "tags": ("breathing",)},
    "heart": {"zh": "心脏", "parent": "torso", "hp": 15, "depth": "inside", "bleed_mult": 5.0, "vital": True, "order": 32, "tags": ("blood_pumping",)},
    "lungs": {"zh": "肺部", "parent": "torso", "hp": 20, "depth": "inside", "vital": True, "order": 33, "tags": ("breathing",)},
    "stomach": {"zh": "胃部", "parent": "torso", "hp": 20, "depth": "inside", "order": 34, "tags": ()},
    "left_arm": {"zh": "左臂", "parent": "torso", "hp": 30, "depth": "outside", "skin": True, "order": 40, "tags": ("manipulation",)},
    "left_hand": {"zh": "左手", "parent": "left_arm", "hp": 20, "depth": "outside", "skin": True, "order": 41, "tags": ("manipulation",)},
    "right_arm": {"zh": "右臂", "parent": "torso", "hp": 30, "depth": "outside", "skin": True, "order": 50, "tags": ("manipulation",)},
    "right_hand": {"zh": "右手", "parent": "right_arm", "hp": 20, "depth": "outside", "skin": True, "order": 51, "tags": ("manipulation",)},
    "left_leg": {"zh": "左腿", "parent": "torso", "hp": 30, "depth": "outside", "skin": True, "order": 60, "tags": ("moving",)},
    "right_leg": {"zh": "右腿", "parent": "torso", "hp": 30, "depth": "outside", "skin": True, "order": 70, "tags": ("moving",)},
}

# ---------------------------------------------------------------------------
# 2. Hediff 定义表（疼痛/流血系数取法 RimWorld Hediffs_Local_Injuries.xml）
# ---------------------------------------------------------------------------

HEDIFF_DEFS = {
    "gunshot": {"label": "枪伤", "pain_per_sev": 0.014, "bleed_per_sev": 0.025, "color": "red", "external": True},
    "stab": {"label": "刺伤", "pain_per_sev": 0.013, "bleed_per_sev": 0.028, "color": "red", "external": True},
    "cut": {"label": "割伤", "pain_per_sev": 0.0125, "bleed_per_sev": 0.026, "color": "red", "external": True},
    "bruise": {"label": "淤伤", "pain_per_sev": 0.0125, "bleed_per_sev": 0.0, "color": "orange", "external": True},
    "crack": {"label": "骨裂", "pain_per_sev": 0.014, "bleed_per_sev": 0.0, "color": "orange", "external": True},
    "crush": {"label": "压伤", "pain_per_sev": 0.013, "bleed_per_sev": 0.008, "color": "red", "external": True},
    "burn": {"label": "烧伤", "pain_per_sev": 0.01875, "bleed_per_sev": 0.0, "color": "red", "external": True},
    "strangulation": {"label": "勒痕", "pain_per_sev": 0.015, "bleed_per_sev": 0.0, "color": "purple", "external": True},
    "scratch": {"label": "抓伤", "pain_per_sev": 0.012, "bleed_per_sev": 0.014, "color": "orange", "external": True},
    "scar": {"label": "旧伤疤痕", "pain_per_sev": 0.003, "bleed_per_sev": 0.0, "color": "gray", "external": True, "permanent": True},
    # 全局/内伤/系统性状态
    "blood_loss": {"label": "失血", "pain_per_sev": 0.0, "bleed_per_sev": 0.0, "color": "red", "external": False, "global": True},
    "toxic_buildup": {"label": "毒素积聚", "pain_per_sev": 0.006, "bleed_per_sev": 0.0, "color": "green", "external": False, "global": True},
    "exhaustion": {"label": "极度疲惫", "pain_per_sev": 0.005, "bleed_per_sev": 0.0, "color": "yellow", "external": False, "global": True},
    "hypoxia_shock": {"label": "缺氧惊悸", "pain_per_sev": 0.012, "bleed_per_sev": 0.0, "color": "yellow", "external": False},
    "sedated": {"label": "迷药昏沉", "pain_per_sev": 0.0, "bleed_per_sev": 0.0, "color": "purple", "external": False, "global": True},
    "alcohol_high": {"label": "醉酒", "pain_per_sev": 0.0, "bleed_per_sev": 0.0, "color": "purple", "external": False, "global": True},
}

DEFAULT_PAIN_SHOCK_THRESHOLD = 80

_OLD_SCAR_POOL = [
    ("left_arm", "旧刀疤", "早年劳作或旧事留下的浅疤"),
    ("right_hand", "老茧裂口", "常年做活磨出的陈旧裂痕"),
    ("left_leg", "旧磕伤疤痕", "多年前跌扑留下的隐痛旧疤"),
    ("head", "额角旧疤", "陈年磕碰遗留的小块淡疤"),
]


def _clamp(v, lo=0.0, hi=100.0):
    try:
        x = float(v)
    except (TypeError, ValueError):
        x = lo
    return max(lo, min(hi, x))


def _hash_int(*parts):
    s = "|".join(str(p) for p in parts)
    return int(hashlib.md5(s.encode("utf-8")).hexdigest()[:8], 16)


def new_health_profile(dead=False, pain_shock_threshold=DEFAULT_PAIN_SHOCK_THRESHOLD, note=""):
    return {
        "dead": bool(dead),
        "pain_shock_threshold": int(pain_shock_threshold),
        "note": str(note or ""),
        "hediffs": [],
        "_counter": 0,
    }


def add_hediff(profile, part, kind, severity=10.0, cause="", age_zh="方才",
               label=None, pain=None, bleed=None, permanent=None, tended=False,
               visible_external=None, fatal_wound=False, cap_mods=None):
    if profile is None:
        return None
    p_key = part if part in BODY_PARTS else "whole_body"
    p_meta = BODY_PARTS[p_key]
    d_meta = HEDIFF_DEFS.get(kind, HEDIFF_DEFS["bruise"])
    profile["_counter"] = int(profile.get("_counter") or 0) + 1
    sev = round(float(severity), 1)
    if pain is None:
        pain = round(min(0.65, sev * float(d_meta.get("pain_per_sev") or 0.0)), 3)
    else:
        pain = round(max(0.0, min(1.0, float(pain))), 3)
    if bleed is None:
        b_base = sev * float(d_meta.get("bleed_per_sev") or 0.0)
        b_mult = float(p_meta.get("bleed_mult") or 1.0)
        bleed = round(min(1.0, b_base * b_mult), 3) if p_meta["depth"] != "inside" or kind in ("stab", "gunshot", "cut", "crush") else 0.0
    else:
        bleed = round(max(0.0, min(1.0, float(bleed))), 3)
    if permanent is None:
        permanent = bool(d_meta.get("permanent", False))
    if visible_external is None:
        visible_external = bool(d_meta.get("external", True)) and p_meta["depth"] == "outside"
    item = {
        "hid": f"h{profile['_counter']}",
        "part": p_key,
        "part_zh": p_meta["zh"],
        "kind": kind,
        "label": str(label or d_meta["label"]),
        "severity": sev,
        "pain": pain,
        "bleed": bleed,
        "permanent": bool(permanent),
        "tended": bool(tended),
        "visible_external": bool(visible_external),
        "fatal_wound": bool(fatal_wound),
        "cause": str(cause or ""),
        "age_zh": str(age_zh or "新近"),
        "color": d_meta.get("color", "orange"),
        "cap_mods": dict(cap_mods or {}),
    }
    profile.setdefault("hediffs", []).append(item)
    return item


def tend_all_wounds(profile):
    """包扎止血照料全部活跃外伤（如护送负伤证人后医治），止血并减轻疼痛。"""
    if not isinstance(profile, dict):
        return 0
    count = 0
    for h in profile.get("hediffs") or []:
        if h.get("permanent"):
            continue
        changed = False
        if not h.get("tended") and h.get("kind") in ("gunshot", "stab", "cut", "bruise", "crack", "crush", "burn", "scratch", "strangulation"):
            h["tended"] = True
            h["pain"] = round(float(h.get("pain") or 0) * 0.65, 3)
            changed = True
        if float(h.get("bleed") or 0) > 0:
            h["bleed"] = round(float(h["bleed"]) * 0.2, 3)
            changed = True
        if changed:
            count += 1
    return count


def pain_label_zh(pain_pct):
    p = float(pain_pct or 0)
    if p < 1:
        return "无"
    if p < 15:
        return "轻微"
    if p < 40:
        return "中等"
    if p < 80:
        return "严重"
    return "极强"


def cap_tier_zh(pct):
    v = float(pct or 0)
    if v <= 0:
        return "丧失"
    if v < 40:
        return "极差"
    if v < 80:
        return "受损"
    if v < 100:
        return "减弱"
    return "正常"


def _part_damage_ratio(hediffs, part_key):
    p = BODY_PARTS.get(part_key)
    if not p:
        return 0.0
    hp = max(1.0, float(p["hp"]))
    dmg = sum(float(h.get("severity") or 0) for h in hediffs if h.get("part") == part_key and not h.get("permanent"))
    return min(1.0, dmg / hp)


def evaluate_health(profile):
    """纯函数：根据 Hediff 列表重算疼痛、流血、4 项核心机能与总状态。"""
    if not isinstance(profile, dict):
        profile = new_health_profile()
    hediffs = list(profile.get("hediffs") or [])
    dead = bool(profile.get("dead"))
    shock_th = int(profile.get("pain_shock_threshold") or DEFAULT_PAIN_SHOCK_THRESHOLD)

    total_pain = 0.0
    total_bleed = 0.0
    cap_mods = {"consciousness": 0.0, "talking": 0.0, "moving": 0.0, "manipulation": 0.0}
    has_external = False
    has_fatal_wound = False

    for h in hediffs:
        p_val = float(h.get("pain") or 0.0)
        b_val = float(h.get("bleed") or 0.0)
        if h.get("tended"):
            b_val *= 0.25
        total_pain += p_val
        total_bleed += b_val
        if h.get("visible_external") and not h.get("permanent"):
            has_external = True
        if h.get("fatal_wound"):
            has_fatal_wound = True
        for ck, dv in (h.get("cap_mods") or {}).items():
            if ck in cap_mods:
                cap_mods[ck] += float(dv)

    pain_pct = int(round(_clamp(total_pain * 100.0, 0, 100)))
    bleed_pct_day = int(round(_clamp(total_bleed * 100.0, 0, 500)))

    # 致命器官摧毁判定
    if not dead:
        for vital_p in ("brain", "heart", "neck", "head"):
            if _part_damage_ratio(hediffs, vital_p) >= 1.0:
                dead = True
                break

    if dead:
        return {
            "dead": True,
            "status": "dead",
            "status_zh": "已死亡",
            "pain_pct": 0,
            "pain_label": "无",
            "bleed_pct_day": 0,
            "bleed_label": "已停止循环",
            "has_external_marks": has_external,
            "has_fatal_wound": has_fatal_wound,
            "capacities": {
                "consciousness": 0,
                "talking": 0,
                "moving": 0,
                "manipulation": 0,
            },
            "capacities_zh": {
                "consciousness": "丧失",
                "talking": "丧失",
                "moving": "丧失",
                "manipulation": "丧失",
            },
            "pain_shock": False,
        }

    # 1. 意识：受大脑、疼痛(>10% 线性扣至 -40%)、全局状态影响
    brain_eff = 1.0 - _part_damage_ratio(hediffs, "brain") * 0.9
    lungs_eff = 1.0 - _part_damage_ratio(hediffs, "lungs") * 0.6
    heart_eff = 1.0 - _part_damage_ratio(hediffs, "heart") * 0.7
    pain_pen = 0.0
    if pain_pct > 10:
        pain_pen = 0.40 * (pain_pct - 10.0) / 90.0
    consc = brain_eff * (0.7 + 0.15 * lungs_eff + 0.15 * heart_eff) - pain_pen + cap_mods["consciousness"]
    consc_pct = int(round(_clamp(consc * 100.0, 0, 100)))

    # 2. 语言：下颌/舌头/颈部 + 意识联动 + 剧痛扣减
    jaw_eff = 1.0 - _part_damage_ratio(hediffs, "jaw") * 0.75
    tongue_eff = 1.0 - _part_damage_ratio(hediffs, "tongue") * 0.9
    neck_eff = 1.0 - _part_damage_ratio(hediffs, "neck") * 0.55
    talk = (jaw_eff * tongue_eff * neck_eff) * (consc_pct / 100.0) + cap_mods["talking"]
    if pain_pct >= 40:
        talk -= 0.15
    if consc_pct < 30:
        talk = 0.0
    talk_pct = int(round(_clamp(talk * 100.0, 0, 100)))

    # 3. 移动：双腿 + 胸肋 + 意识
    leg_l = 1.0 - _part_damage_ratio(hediffs, "left_leg") * 0.85
    leg_r = 1.0 - _part_damage_ratio(hediffs, "right_leg") * 0.85
    rib_eff = 1.0 - _part_damage_ratio(hediffs, "ribcage") * 0.35
    mov = ((leg_l + leg_r) / 2.0) * rib_eff * (consc_pct / 100.0) + cap_mods["moving"]
    if consc_pct < 30:
        mov = 0.0
    mov_pct = int(round(_clamp(mov * 100.0, 0, 100)))

    # 4. 操作：双臂双手 + 意识
    arm_l = (1.0 - _part_damage_ratio(hediffs, "left_arm") * 0.55) * (1.0 - _part_damage_ratio(hediffs, "left_hand") * 0.45)
    arm_r = (1.0 - _part_damage_ratio(hediffs, "right_arm") * 0.55) * (1.0 - _part_damage_ratio(hediffs, "right_hand") * 0.45)
    manip = ((arm_l + arm_r) / 2.0) * (consc_pct / 100.0) + cap_mods["manipulation"]
    if consc_pct < 30:
        manip = 0.0
    manip_pct = int(round(_clamp(manip * 100.0, 0, 100)))

    pain_shock = pain_pct >= shock_th
    if consc_pct <= 0:
        status, status_zh = "dead", "已死亡"
    elif pain_shock:
        status, status_zh = "pain_shock", "疼痛休克"
    elif consc_pct < 30:
        status, status_zh = "unconscious", "失去意识"
    elif pain_pct >= 15 or min(consc_pct, talk_pct, mov_pct, manip_pct) < 80 or has_external or bleed_pct_day > 0:
        status, status_zh = "impaired", "带伤受限"
    else:
        status, status_zh = "healthy", "健康"

    bleed_label = f"流血 {bleed_pct_day}%/天" if bleed_pct_day > 0 else "无流血"
    caps = {
        "consciousness": consc_pct,
        "talking": talk_pct,
        "moving": mov_pct,
        "manipulation": manip_pct,
    }
    return {
        "dead": False,
        "status": status,
        "status_zh": status_zh,
        "pain_pct": pain_pct,
        "pain_label": pain_label_zh(pain_pct),
        "bleed_pct_day": bleed_pct_day,
        "bleed_label": bleed_label,
        "has_external_marks": has_external,
        "has_fatal_wound": has_fatal_wound,
        "capacities": caps,
        "capacities_zh": {k: cap_tier_zh(v) for k, v in caps.items()},
        "pain_shock": pain_shock,
    }


# ---------------------------------------------------------------------------
# 3. 剧本驱动初始化与事件施伤
# ---------------------------------------------------------------------------

def build_victim_health(case_dict, tool_str="钝器", time_zh="案发时"):
    """按案件伤害等级、罪型、凶器与诡计确定性生成受害者健康档案。"""
    c = (case_dict or {}).get("case") or {}
    hl = c.get("harm_level") or ("corpse" if (c.get("has_corpse") or c.get("fatal")) else ("injury" if c.get("has_bodily_harm") else "none"))
    ct = c.get("crime_type") or ""
    sub = c.get("subtype") or ""
    trk = ((case_dict or {}).get("trick") or {}).get("key") or ""
    age = f"{c.get('season') or ''}{time_zh or '案发时'}前后"
    tool_cause = str(tool_str or "涉案器物")

    if hl == "none":
        prof = new_health_profile(dead=False, note="本案未涉及受害者人身伤亡。")
        return prof

    if hl == "injury":
        prof = new_health_profile(dead=False, note="活体受创，待官医验伤定保辜期限。")
        add_hediff(prof, "left_arm", "bruise", severity=9, cause=tool_cause, age_zh=age,
                   label="防御性淤伤", cap_mods={"manipulation": -0.15})
        if ct == "robbery":
            add_hediff(prof, "head", "bruise", severity=10, cause=tool_cause, age_zh=age,
                       label="头部钝击淤伤")
        else:
            add_hediff(prof, "torso", "cut", severity=11, cause=tool_cause, age_zh=age,
                       label="皮肉裂伤", tended=False)
        return prof

    # corpse 命案
    prof = new_health_profile(dead=True, note="待开验尸格目查明致命创口与致伤器物。")
    if trk == "poison_food" or trk == "tamper_recipe":
        add_hediff(prof, "stomach", "toxic_buildup", severity=85, pain=0.0, bleed=0.0,
                   cause="饮食器物中混入毒物", age_zh=age, label="急性中毒残留",
                   visible_external=False, fatal_wound=True)
        add_hediff(prof, "jaw", "bruise", severity=4, cause="中毒抽搐磕碰", age_zh=age,
                   label="唇齿微淤", visible_external=True)
    elif trk == "fake_suicide":
        add_hediff(prof, "neck", "strangulation", severity=22, cause="麻绳/巾带（受力角偏平）",
                   age_zh=age, label="颈部异常勒痕", visible_external=True, fatal_wound=True)
        add_hediff(prof, "left_hand", "bruise", severity=6, cause="生前制伏挤压", age_zh=age,
                   label="手腕抓握淤痕", visible_external=True)
    elif trk == "sink_body":
        add_hediff(prof, "lungs", "hypoxia_shock", severity=90, pain=0.0, bleed=0.0,
                   cause="口鼻呛水窒息（泥沙与现场不合）", age_zh=age, label="溺亡肺水肿",
                   visible_external=False, fatal_wound=True)
        add_hediff(prof, "skull", "crack", severity=14, cause=f"{tool_cause}类钝器", age_zh=age,
                   label="生前钝击骨裂", visible_external=False)
    elif sub == "bomb":
        add_hediff(prof, "torso", "burn", severity=24, cause="爆炸冲击与火药灼焰", age_zh=age,
                   label="重度爆燃烧伤", fatal_wound=True)
        add_hediff(prof, "ribcage", "crack", severity=20, cause="冲击波", age_zh=age,
                   label="多处胸肋骨裂", visible_external=False)
    elif ct == "lynching":
        add_hediff(prof, "skull", "crack", severity=25, cause=f"{tool_cause}类钝器", age_zh=age,
                   label="颅骨碎裂", visible_external=False, fatal_wound=True)
        add_hediff(prof, "head", "bruise", severity=15, cause=f"{tool_cause}类钝器", age_zh=age,
                   label="头部重度淤伤", visible_external=True)
        add_hediff(prof, "right_hand", "scratch", severity=7, cause="生前格挡挣扎", age_zh=age,
                   label="防御性抓伤", visible_external=True)
    elif sub == "assassination":
        add_hediff(prof, "heart", "stab", severity=18, cause=f"{tool_cause}类利器", age_zh=age,
                   label="要害贯通刺伤", visible_external=False, fatal_wound=True)
        add_hediff(prof, "torso", "stab", severity=14, cause=f"{tool_cause}类利器", age_zh=age,
                   label="胸腹刺创", visible_external=True)
    else:
        # 通用命案：钝击头部或刺击胸口（确定性选择）
        if _hash_int(case_dict.get("case_id"), "wound_style") % 2 == 0:
            add_hediff(prof, "skull", "crack", severity=25, cause=f"{tool_cause}类钝器", age_zh=age,
                       label="颅骨骨折", visible_external=False, fatal_wound=True)
            add_hediff(prof, "head", "bruise", severity=14, cause=f"{tool_cause}类钝器", age_zh=age,
                       label="头部钝击淤伤", visible_external=True)
            add_hediff(prof, "left_arm", "scratch", severity=6, cause="生前防御格挡", age_zh=age,
                       label="前臂擦伤", visible_external=True)
        else:
            add_hediff(prof, "torso", "cut", severity=16, cause=f"{tool_cause}类器物", age_zh=age,
                       label="躯干致命创口", visible_external=True, fatal_wound=True)
            add_hediff(prof, "lungs", "stab", severity=16, cause=f"{tool_cause}类器物", age_zh=age,
                       label="肺部贯通伤", visible_external=False)
            add_hediff(prof, "right_hand", "cut", severity=7, cause="生前格挡", age_zh=age,
                       label="掌侧防御割痕", visible_external=True)

    if trk == "moved_body":
        add_hediff(prof, "torso", "bruise", severity=8, cause="尸斑分布与陈放方位不合",
                   age_zh=age, label="移尸尸斑异常", visible_external=True)
    return prof


def build_npc_initial_health(seed_tag):
    """为嫌疑人/证人初始化健康档案（偶带 1 条无害陈旧疤痕增加 RimWorld 风味）。"""
    prof = new_health_profile(dead=False)
    h = _hash_int(seed_tag, "init_scar")
    if h % 4 == 0:
        part, lbl, cause = _OLD_SCAR_POOL[h % len(_OLD_SCAR_POOL)]
        add_hediff(prof, part, "scar", severity=4.0, pain=0.01, bleed=0.0,
                   permanent=True, tended=True, visible_external=True,
                   cause=cause, age_zh="多年前", label=lbl)
    return prof


def apply_torture_injury(profile, method_id, method_name="刑讯"):
    """按 5 档刑讯方式向嫌疑人施加确定性健康变化，返回本次新增伤情中文摘要。"""
    if not isinstance(profile, dict):
        return ""
    if method_id == "beating":
        existing_cnt = sum(1 for h in (profile.get("hediffs") or []) if "重杖" in str(h.get("cause") or "") or "夹棍" in str(h.get("cause") or ""))
        if existing_cnt == 0:
            add_hediff(profile, "right_leg", "bruise", severity=13, pain=0.22, bleed=0.0,
                       cause="堂刑重杖·夹棍", age_zh="方才受刑", label="重杖淤伤",
                       visible_external=True, cap_mods={"moving": -0.22})
            add_hediff(profile, "right_leg", "crack", severity=9, pain=0.22, bleed=0.0,
                       cause="夹棍夹压", age_zh="方才受刑", label="骨裂",
                       visible_external=True, cap_mods={"moving": -0.18})
            return "右腿留有明显重杖淤伤与夹棍骨裂（体表外伤显著）"
        add_hediff(profile, "left_leg", "bruise", severity=14, pain=0.24, bleed=0.0,
                   cause="再上重杖·夹棍", age_zh="方才再受刑", label="重杖淤伤",
                   visible_external=True, cap_mods={"moving": -0.24})
        add_hediff(profile, "left_hand", "crack", severity=10, pain=0.20, bleed=0.0,
                   cause="夹指", age_zh="方才再受刑", label="指骨裂伤",
                   visible_external=True, cap_mods={"manipulation": -0.22})
        return "双腿与左手新增重杖淤伤及骨裂（体表重伤，濒临疼痛休克）"
    if method_id == "deprivation":
        add_hediff(profile, "whole_body", "exhaustion", severity=30, pain=0.14, bleed=0.0,
                   cause="熬鹰禁睡·冻饿", age_zh="连夜受审", label="极度疲惫",
                   visible_external=False, cap_mods={"consciousness": -0.22, "talking": -0.15})
        return "全身极度疲惫、精神恍惚（体表无明显外伤）"
    if method_id == "traceless":
        add_hediff(profile, "lungs", "hypoxia_shock", severity=24, pain=0.22, bleed=0.0,
                   cause="湿纸贴面·无痕暗审", age_zh="暗室受审", label="缺氧惊悸",
                   visible_external=False, cap_mods={"consciousness": -0.15, "talking": -0.20})
        return "肺部气促、缺氧惊悸胸闷（体表零外伤）"
    return f"受「{method_name}」心理威逼，身体无物理创伤"


def apply_witness_assault(profile, cause_zh="不明歹人夜袭恐吓"):
    """silence_witness 诡计触发证人遭非致命暗算负伤，返回伤情中文摘要。"""
    if not isinstance(profile, dict):
        return ""
    add_hediff(profile, "left_arm", "cut", severity=11, pain=0.18, bleed=0.22,
               cause=cause_zh, age_zh="方才遇袭", label="刀划割伤",
               visible_external=True, tended=False, cap_mods={"manipulation": -0.18})
    add_hediff(profile, "jaw", "bruise", severity=9, pain=0.18, bleed=0.0,
               cause=cause_zh, age_zh="方才遇袭", label="殴击淤伤",
               visible_external=True, tended=False, cap_mods={"talking": -0.20})
    return "左臂遭利器划伤流血，下颌受殴击淤肿，说话吃力漏风"


# ---------------------------------------------------------------------------
# 4. 结构化输出（前端双栏健康卡 + LLM 状态注入）
# ---------------------------------------------------------------------------

def init_case_health(case_dict, witnesses, cul_tool_str="钝器", time_zh="案发时"):
    """构建整桩案件的 state['health'] 初始字典。"""
    hl = ((case_dict or {}).get("case") or {}).get("harm_level") or "none"
    v_prof = build_victim_health(case_dict, tool_str=cul_tool_str, time_zh=time_zh)
    s_map = {}
    for s in ((case_dict or {}).get("people") or {}).get("suspects") or []:
        sid = s.get("id")
        if sid:
            s_map[sid] = build_npc_initial_health(f"{case_dict.get('case_id')}|s|{sid}")
    w_map = {}
    for w in witnesses or []:
        wid = w.get("id")
        if wid:
            w_map[wid] = build_npc_initial_health(f"{case_dict.get('case_id')}|w|{wid}")
    return {
        "victim": v_prof,
        "victim_inspected": (hl == "none"),
        "suspects": s_map,
        "witnesses": w_map,
    }


def public_health_card(profile, inspected=True, name="", role_zh=""):
    """供前端渲染的 RimWorld 风格双栏健康卡数据。"""
    if not inspected:
        return {
            "name": name,
            "role_zh": role_zh,
            "inspected": False,
            "dead": bool((profile or {}).get("dead")),
            "status": "uninspected",
            "status_zh": "未勘验",
            "pain_pct": 0,
            "pain_label": "待验",
            "bleed_pct_day": 0,
            "bleed_label": "待验",
            "capacities": {},
            "capacities_zh": {},
            "groups": [],
            "short_badge": "待开验格目",
            "note": (profile or {}).get("note") or "尚未勘验伤情。",
        }
    ev = evaluate_health(profile)
    hediffs = list((profile or {}).get("hediffs") or [])
    by_part = {}
    for h in hediffs:
        pk = h.get("part") or "whole_body"
        order = (BODY_PARTS.get(pk) or {}).get("order", 99)
        entry = by_part.setdefault(pk, {"part": pk, "part_zh": h.get("part_zh") or (BODY_PARTS.get(pk) or {}).get("zh", pk), "order": order, "items": []})
        tags = []
        if h.get("fatal_wound"):
            tags.append("致命伤")
        if h.get("permanent"):
            tags.append("永久疤痕")
        elif h.get("tended"):
            tags.append("已包扎")
        elif float(h.get("bleed") or 0) > 0:
            tags.append("流血")
        if h.get("visible_external") and not h.get("permanent"):
            tags.append("体表可见")
        entry["items"].append({
            "hid": h.get("hid"),
            "label": h.get("label"),
            "severity": h.get("severity"),
            "pain_pct": int(round(float(h.get("pain") or 0) * 100)),
            "color": h.get("color", "orange"),
            "cause": h.get("cause") or "",
            "age_zh": h.get("age_zh") or "",
            "tags": tags,
            "fatal_wound": bool(h.get("fatal_wound")),
            "visible_external": bool(h.get("visible_external")),
            "tended": bool(h.get("tended")),
        })
    groups = sorted(by_part.values(), key=lambda g: g["order"])

    active_wounds = [h for h in hediffs if not h.get("permanent")]
    if ev["dead"]:
        short_badge = f"已死亡 · {len(active_wounds)}处创伤" if active_wounds else "已死亡"
    elif ev["pain_shock"]:
        short_badge = f"疼痛休克 {ev['pain_pct']}%"
    elif ev["status"] == "unconscious":
        short_badge = f"失去意识 · 意识{ev['capacities']['consciousness']}%"
    elif active_wounds:
        top_w = max(active_wounds, key=lambda x: (float(x.get("pain") or 0), float(x.get("severity") or 0)))
        short_badge = f"{top_w['part_zh']}{top_w['label']} · 痛{ev['pain_pct']}%"
    else:
        short_badge = "健康"

    return {
        "name": name,
        "role_zh": role_zh,
        "inspected": True,
        "dead": ev["dead"],
        "status": ev["status"],
        "status_zh": ev["status_zh"],
        "pain_pct": ev["pain_pct"],
        "pain_label": ev["pain_label"],
        "bleed_pct_day": ev["bleed_pct_day"],
        "bleed_label": ev["bleed_label"],
        "has_external_marks": ev["has_external_marks"],
        "capacities": ev["capacities"],
        "capacities_zh": ev["capacities_zh"],
        "groups": groups,
        "short_badge": short_badge,
        "note": (profile or {}).get("note") or "",
    }


def health_forensic_summary(profile):
    """生成验尸/验伤用的一行精准创伤部位与器物摘要（供格目证物与法医公堂复用）。"""
    if not isinstance(profile, dict):
        return ""
    items = []
    for h in (profile.get("hediffs") or []):
        if h.get("permanent"):
            continue
        flag = "（致命伤）" if h.get("fatal_wound") else ""
        cause = f"，致伤源：{h['cause']}" if h.get("cause") else ""
        items.append(f"{h.get('part_zh')}{h.get('label')}{flag}{cause}")
    return "；".join(items)


def health_prompt_note(profile, role_zh="当事人"):
    """生成注入 LLM 的简洁中文身体与伤痛状态（仅在有活跃伤病/疼痛时返回非空）。"""
    if not isinstance(profile, dict):
        return ""
    ev = evaluate_health(profile)
    active = [h for h in (profile.get("hediffs") or []) if not h.get("permanent")]
    if not active and not ev["dead"]:
        return ""
    if ev["dead"]:
        return f"验尸记录所见创伤：{health_forensic_summary(profile)}。"
    parts_txt = []
    for h in active[:4]:
        st_note = "已包扎" if h.get("tended") else ("正在流血" if float(h.get("bleed") or 0) > 0 else "")
        vis = "体表可见" if h.get("visible_external") else "体表无痕"
        meta = "、".join(x for x in (vis, st_note) if x)
        parts_txt.append(f"{h.get('part_zh')}{h.get('label')}（{meta}）")
    caps = ev["capacities"]
    if ev["pain_shock"]:
        act_hint = "因剧痛濒临休克，说话断续嘶哑、大口喘气并反复喊伤处剧痛"
    elif ev["status"] == "unconscious":
        act_hint = "神志不清，勉强发出微弱呻吟"
    elif caps["talking"] <= 70 or ev["pain_pct"] >= 35:
        act_hint = "说话带抽气停顿与痛感，行动护着伤处，会自然流露哪里作痛"
    else:
        act_hint = "语气中略带不适与疲惫，偶有提及伤处隐痛"
    return (
        f"{role_zh}当前身体状况：{'、'.join(parts_txt)}；"
        f"疼痛 {ev['pain_pct']}%（{ev['pain_label']}），意识 {caps['consciousness']}%、语言 {caps['talking']}%、移动 {caps['moving']}%。"
        f"表现指引：{act_hint}。"
    )
