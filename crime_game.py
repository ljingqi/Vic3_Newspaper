#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""罪案与法网 · 互动侦审小游戏纯函数引擎与落盘层 (crime_game.py)
==============================================================
职责：
1. `compile_bundle(bundle)` / `compile_case(case_dict)` — 将多案卷宗编译为 v2 公开 JSON
   （量刑菜单、公开理由与裁量白名单、AP 预览、评分规则；不含真凶或预烘线索）；
2. `build_law_context(snap)` — 从快照构建侦审法律与机构上下文（离线零熔化）；
3. `load_crime_session` / `save_crime_session` / `public_session` — 会话原子落盘与公开投影；
4. `render_dossier_head_and_logs` / `finalize_crime_session` — 三节成文（侦讯笔录、
   法庭记录、案件影响），按 case_id 标记块写入杂志并合并写入 v2 游玩记录。
"""

import copy
import datetime
import hashlib
import json
import os
import re
import threading
import uuid

import journal
import journal_save as JS

# ---------------------------------------------------------------------------
# 玩法常量
# ---------------------------------------------------------------------------

POLICE_DAYS_BY_LAW = {
    "law_no_police": 3,
    "law_local_police": 4,
    "law_dedicated_police": 4,
    "law_militarized_police": 5,
}

_POLITICAL_INTERNAL_LAWS = frozenset((
    "law_secret_police", "law_shinsengumi", "law_national_guard",
))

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
    ("证据确凿", "support_ge2"),
    ("以儆效尤", "harsh"),
    ("案涉政治", "political"),
    ("念其贫苦", "lower_class"),
    ("顾念体面", "upper_class"),
    ("疑罪从轻", "lenient_or_acquit"),
    ("舆情汹汹", "turmoil_high"),
)

_TEMPLATE_REASON_TAGS = {
    "homicide": ("尸检未明",),
    "document": ("契约无效",),
    "ransom": ("人质获救",),
    "political": ("妨害治安",),
}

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
    "acquitted": "无罪开释",
    "unsolved": "悬案存疑",
}

_TIER_ORDER = {"lenient": 0, "standard": 1, "harsh": 2, "capital": 3}

_GROUP_LABELS = {
    "scene": "现场",
    "witness": "人证",
    "special": "查证",
    "suspect": "嫌疑人",
    "hard": "非常手段",
}
_GROUP_ORDER = ("scene", "witness", "special", "suspect", "hard")

_GOODS_CATEGORY_MAP = {
    "衣物": "布料",
    "布料": "布料",
    "织物": "布料",
    "衣料": "布料",
    "木材": "木料",
    "木料": "木料",
    "柴担": "木料",
    "木屑": "木料",
    "茶叶": "茶饮",
    "茶": "茶饮",
    "烈酒": "酒类",
    "酒": "酒类",
    "葡萄酒": "酒类",
    "烟草": "烟草",
    "烟": "烟草",
    "粮食": "食品",
    "食品": "食品",
    "纸本文书": "纸本文书",
    "文书": "纸本文书",
    "票据": "纸本文书",
    "铁器": "金属器具",
    "金属": "金属器具",
}

_GOODS_CATEGORY_RULES = (
    ("布料", ("布料", "衣物", "衣料", "织物", "布头", "衣角", "布庄", "裁缝")),
    ("木料", ("木料", "木材", "柴担", "木屑", "木柴", "木器")),
    ("茶饮", ("茶饮", "茶叶", "茶盏", "茶渣", "茶馆")),
    ("酒类", ("酒类", "烈酒", "葡萄酒", "酒坛", "酒瓶", "酒肆", "封蜡")),
    ("烟草", ("烟草", "烟斗", "烟丝", "烟袋")),
    ("食品", ("食品", "口粮", "粮食", "面食", "油渍")),
    ("纸本文书", ("纸本文书", "文书", "票据", "契据", "字纸", "纸墨", "当票")),
    ("金属器具", ("金属器具", "铁器", "刀具", "工具", "铁", "铜")),
)

_JOB_GROUP_MAP = {
    "劳工": "力作",
    "农民": "力作",
    "技工": "机巧",
    "工程师": "机巧",
    "职员": "文墨",
    "官僚": "文墨",
    "店主": "商贾",
    "资本家": "商贾",
    "贵族": "体面",
    "军官": "军伍",
    "军人": "军伍",
    "教士": "教门",
}

_RED_HERRING_POOL = (
    "近来常向钱庄周转银钱，手头颇紧",
    "曾与受害者有过口角，邻里多有耳闻",
    "夜里常独自外出，行踪不喜与人言说",
    "与受害者原是同乡，旧日曾因田界生过嫌隙",
    "近日频频出入当铺，变卖家中旧物",
)

_TEMPLATE_SPECS = {
    "homicide": {
        "label": "命案勘验",
        "accent": "crimson",
        "focus": "需先明确死因与凶器类别",
        "riders": ["公开审理", "从速结案"],
        "extras": [
            {"id": "autopsy", "label": "验尸·仵作验尸", "cost": 1, "group_id": "scene",
             "desc": "由仵作验明死亡时段、死因与凶器类别", "tag": "物证",
             "title": "尸检笔录", "role": "遗体"},
            {"id": "weapon_check", "label": "凶器·器具比对", "cost": 1, "group_id": "special",
             "desc": "将凶器痕迹与嫌疑人常备器具、常购物比对", "tag": "物证",
             "title": "凶器工具比对", "role": "凶器"},
        ],
    },
    "scene_trace": {
        "label": "现场痕迹",
        "accent": "earth",
        "focus": "查清现场痕迹与赃物去向",
        "riders": ["追缴赃物", "赔偿失主"],
        "extras": [
            {"id": "fence_check", "label": "查当铺·销赃渠道", "cost": 1, "group_id": "special",
             "desc": "查访当铺与销赃渠道，追查赃物去向", "tag": "查访",
             "title": "当铺销赃查访", "role": "当铺"},
            {"id": "watch_check", "label": "走访夜巡·更夫", "cost": 1, "group_id": "witness",
             "desc": "走访夜巡与更夫，核对案发时段出入路线", "tag": "人证",
             "title": "夜巡更夫走访", "role": "更夫"},
        ],
    },
    "document": {
        "label": "文书伪造",
        "accent": "ink",
        "focus": "核对笔迹印鉴与底册",
        "riders": ["撤销契据", "追缴赃款"],
        "extras": [
            {"id": "verify_document", "label": "查验涉案文书", "cost": 0, "group_id": "scene",
             "desc": "检视涉案文书印鉴、纸墨与笔迹瑕疵", "tag": "文书",
             "title": "涉案文书查验", "role": "涉案文书"},
            {"id": "compare_handwriting", "label": "比对笔迹印鉴", "cost": 1, "group_id": "special",
             "desc": "比对笔迹、印鉴与识字档，收窄候选范围", "tag": "文书",
             "title": "笔迹印鉴比对", "role": "笔迹"},
            {"id": "check_ledger", "label": "查票号·钱庄账册", "cost": 1, "group_id": "special",
             "desc": "清查票号、钱庄与衙门账册的资金流向", "tag": "卷宗",
             "title": "票号钱庄账册", "role": "账册"},
            {"id": "check_registry", "label": "查户籍·契据底档", "cost": 1, "group_id": "special",
             "desc": "调阅户籍、婚书与契据底档，核对身份与权属", "tag": "卷宗",
             "title": "户籍契据底档", "role": "底档"},
            {"id": "confront", "label": "对质当事人", "cost": 1, "group_id": "special",
             "desc": "传唤当事人对质，核对文书瑕疵与行踪矛盾", "tag": "文书",
             "title": "当事人对质", "role": "当事人"},
        ],
    },
    "port_trade": {
        "label": "海陆赃物",
        "accent": "sea",
        "focus": "核验货单税册与赃物去向",
        "riders": ["没收赃物", "追缴赃款"],
        "extras": [
            {"id": "check_manifest", "label": "核对货单·税册", "cost": 1, "group_id": "special",
             "desc": "核对货单与税册数目，查明货种与受益人", "tag": "文书",
             "title": "货单税册核对", "role": "货单"},
            {"id": "check_port", "label": "查港口·关卡出入簿", "cost": 1, "group_id": "special",
             "desc": "查阅港口与关卡出入簿，核对人员与船只往来", "tag": "卷宗",
             "title": "港口关卡出入簿", "role": "关卡"},
            {"id": "trace_loot", "label": "查赃物去向", "cost": 1, "group_id": "special",
             "desc": "追查赃物在当铺、酒馆与货栈的流向", "tag": "查访",
             "title": "赃物去向查访", "role": "赃物"},
            {"id": "ambush", "label": "布置关卡拦截", "cost": 1, "group_id": "special",
             "desc": "在关卡与航线布置巡船拦截，盘查往来人货", "tag": "查访",
             "title": "关卡巡船拦截", "role": "关卡"},
        ],
    },
    "political": {
        "label": "政治法权",
        "accent": "ash",
        "focus": "追查组织与印刷来源",
        "riders": ["公开审理", "秘密审理", "褫夺公权"],
        "extras": [
            {"id": "check_print", "label": "查印刷所·墨迹纸张", "cost": 1, "group_id": "special",
             "desc": "查访印刷所与墨迹纸张，追查传单来源", "tag": "文书",
             "title": "印刷所纸张墨迹", "role": "印刷所"},
            {"id": "check_dossier", "label": "调阅密探卷宗", "cost": 1, "group_id": "special",
             "desc": "调阅密探卷宗，核对组织关系与据点记录", "tag": "卷宗",
             "title": "密探卷宗", "role": "卷宗"},
            {"id": "surveil", "label": "监视据点", "cost": 1, "group_id": "special",
             "desc": "监视据点往来，记录交接传单与书信之人", "tag": "查访",
             "title": "据点监视", "role": "据点"},
            {"id": "question_cell", "label": "讯问同党·线人", "cost": 1, "group_id": "witness",
             "desc": "讯问同党与线人，核对组织内分工", "tag": "人证",
             "title": "同党线人讯问", "role": "线人"},
        ],
    },
    "ransom": {
        "label": "绑架勒索",
        "accent": "gold",
        "focus": "抢在赎金时限前查明藏匿点",
        "riders": ["追缴赎金", "保护家属"],
        "extras": [
            {"id": "check_ransom", "label": "查验勒索信笔迹", "cost": 1, "group_id": "scene",
             "desc": "查验勒索信与联络渠道，比对笔迹与纸墨", "tag": "文书",
             "title": "勒索信笔迹查验", "role": "勒索信"},
            {"id": "stakeout", "label": "布控赎金交接点", "cost": 1, "group_id": "special",
             "desc": "在赎金交接点布控，记录取款人形貌", "tag": "查访",
             "title": "赎金交接点布控", "role": "交接点"},
            {"id": "search_hideout", "label": "搜查藏匿点", "cost": 1, "group_id": "special",
             "desc": "按藏匿点线索搜查，查救人质与涉案物证", "tag": "现场",
             "title": "藏匿点搜查", "role": "藏匿点"},
            {"id": "protect_family", "label": "保护家属·线人", "cost": 1, "group_id": "witness",
             "desc": "保护受害者家属与联络线人，保住联络渠道", "tag": "人证",
             "title": "保护家属线人", "role": "家属"},
        ],
    },
}

_TEMPLATE_EXTRA_BY_ID = {
    ex["id"]: ex
    for spec in _TEMPLATE_SPECS.values()
    for ex in spec["extras"]
}

_EXTRAS_BY_VARIANT = {
    variant: tuple(ex["id"] for ex in spec["extras"])
    for variant, spec in _TEMPLATE_SPECS.items()
}

_CANVASS_CROSS_SOURCES = frozenset((
    "forensics", "re_inspect", "interview_witness", "protect_witness",
    "trace_tip", "audit_yamen", "check_railway",
)) | frozenset(_TEMPLATE_EXTRA_BY_ID)

_ALIBI_CROSS_SOURCES = frozenset((
    "forensics", "re_inspect", "interview_witness", "protect_witness",
    "trace_tip", "audit_yamen", "check_railway",
)) | frozenset(_TEMPLATE_EXTRA_BY_ID)

_ACTION_SYNONYMS = {
    "inspect_scene": ("勘验", "现场", "勘查", "复验"),
    "forensics": ("化验", "勘验", "物证", "验尸", "尸检"),
    "re_inspect": ("复勘", "细勘", "现场", "物证"),
    "interview_witness": ("询问", "证人", "证词", "证言"),
    "protect_witness": ("保护", "保全", "目击", "目击者", "证词"),
    "audit_yamen": ("卷宗", "底档", "账册", "衙门"),
    "trace_tip": ("线报", "匿名信", "纸墨", "追查"),
    "check_railway": ("车站", "班次", "铁路", "票根"),
    "canvass": ("查访", "走访", "探访"),
    "alibi": ("在场", "行踪", "不在场"),
    "torture": ("刑讯", "用刑", "拶指", "逼供"),
    "autopsy": ("验尸", "尸检", "仵作"),
    "weapon_check": ("凶器", "器具", "比对"),
    "fence_check": ("当铺", "销赃", "赃物"),
    "watch_check": ("夜巡", "更夫", "走访"),
    "verify_document": ("文书", "查验", "印鉴"),
    "compare_handwriting": ("笔迹", "印鉴", "比对"),
    "check_ledger": ("账册", "票号", "钱庄"),
    "check_registry": ("户籍", "契据", "底档"),
    "confront": ("对质", "当事人"),
    "check_manifest": ("货单", "税册", "核对"),
    "check_port": ("港口", "关卡", "出入簿"),
    "trace_loot": ("赃物", "去向", "查访"),
    "ambush": ("关卡", "巡船", "拦截"),
    "check_print": ("印刷所", "墨迹", "纸张"),
    "check_dossier": ("密探", "卷宗"),
    "surveil": ("监视", "据点"),
    "question_cell": ("同党", "线人", "讯问"),
    "check_ransom": ("勒索信", "笔迹", "查验"),
    "stakeout": ("布控", "赎金", "交接点"),
    "search_hideout": ("藏匿点", "搜查", "人质"),
    "protect_family": ("保护", "家属", "线人"),
}

_PROMPT_LEAK_RE = re.compile(r"本案按非暴力性质写[^。]*。?")
_CASE_HEAD_PREFIX_RE = re.compile(r"^本期罪案特稿[：:]\s*")


def _case_variant(case_dict):
    variant = (case_dict.get("case") or {}).get("variant")
    if variant not in _TEMPLATE_SPECS:
        raise ValueError(
            f"卷宗缺少有效案型模板 variant（当前值: {variant!r}），请重建 crime_case 卷宗包"
        )
    return variant


def _validate_case(case_dict):
    if not isinstance(case_dict, dict):
        raise ValueError("卷宗案件格式无效")
    _case_variant(case_dict)
    if not isinstance((case_dict.get("case") or {}).get("template_data"), dict):
        raise ValueError("卷宗缺少 template_data 字典，请重建 crime_case 卷宗包")
    return case_dict


def _variant_label(variant):
    labels = getattr(JS, "CRIME_TEMPLATE_LABELS", None)
    if isinstance(labels, dict) and labels.get(variant):
        return labels[variant]
    return _TEMPLATE_SPECS.get(variant, {}).get("label", variant)


def _template_data(case_dict):
    return (case_dict.get("case") or {}).get("template_data") or {}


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


def _find_suspects(case_dict):
    return list((case_dict.get("people") or {}).get("suspects") or [])


def _police(case_dict):
    return case_dict.get("police") or {}


def _has_forensics(case_dict):
    return bool((case_dict.get("evidence") or {}).get("forensics"))


def _has_railway(case_dict):
    return bool(_police(case_dict).get("has_railway"))


def _torture_allowed(case_dict):
    return bool(_police(case_dict).get("torture_allowed"))


def _political(case_dict):
    c = case_dict.get("case") or {}
    return c.get("motive") == "political" or c.get("crime_type") == "terrorism"


def _compute_max_days(case_dict):
    pol = _police(case_dict)
    base = POLICE_DAYS_BY_LAW.get(pol.get("policing_law"), 4)
    try:
        lv = int(pol.get("police_level") or 0)
    except (TypeError, ValueError):
        lv = 0
    if lv >= 4:
        base += 1
    if _political(case_dict) and pol.get("internal_law") in _POLITICAL_INTERNAL_LAWS:
        base += 1
    return max(3, min(5, base))


def _deadline_days(case_dict):
    if _case_variant(case_dict) != "ransom":
        return 0
    td = _template_data(case_dict)
    raw = td.get("deadline_days", 3)
    try:
        days = int(raw)
    except (TypeError, ValueError):
        days = 3
    return max(1, min(7, days))


def _allowed_verdict_tiers(case_dict):
    penal = case_dict.get("penal") or {}
    c = case_dict.get("case") or {}
    laws = set(penal.get("laws") or [])
    tiers = ["lenient", "standard", "harsh"]
    political = (c.get("motive") == "political" or c.get("crime_type") == "terrorism")
    outlawed = "law_outlawed_dissent" in laws
    death_ok = bool(penal.get("death_available")) or (political and outlawed)
    is_fatal = bool(c.get("fatal")) or c.get("harm_level") == "corpse"
    eligible = (is_fatal
                or c.get("crime_type") in ("murder", "terrorism", "lynching")
                or (political and outlawed))
    if death_ok and eligible:
        tiers.append("capital")
    return tiers


_SENTENCE_FORMS_META = [
    {"id": "fine", "label": "罚金", "unit_zh": "个月月薪", "min": 1, "max": 120, "default": 12, "allow_life": False,
     "desc": "按案发州劳动力月均收入折算本国货币罚金。"},
    {"id": "corporal", "label": "鞭笞杖责", "unit_zh": "下", "min": 10, "max": 150, "default": 50, "allow_life": False,
     "desc": "当堂或监前施以杖责鞭笞。"},
    {"id": "imprisonment", "label": "监禁", "unit_zh": "年", "min": 1, "max": 30, "default": 8, "allow_life": True,
     "desc": "收入监牢羁押服刑，可勾选终身监禁。"},
    {"id": "hard_labor", "label": "苦役", "unit_zh": "年", "min": 1, "max": 25, "default": 6, "allow_life": True,
     "desc": "发往工场或矿山充作苦役，可勾选终身苦役。"},
    {"id": "exile", "label": "流放", "unit_zh": "年", "min": 1, "max": 30, "default": 10, "allow_life": True,
     "desc": "刺配发往边远之地安置，可勾选终身流放。"},
    {"id": "death", "label": "死刑", "unit_zh": "", "min": 0, "max": 0, "default": 0, "allow_life": False,
     "methods": ["斩决", "绞刑", "枪决"],
     "desc": "处以极刑，可选斩决、绞刑或枪决。"},
]

_FORM_TO_ORIENTATION = {
    "fine": "fine",
    "corporal": "death_corporal",
    "imprisonment": "imprisonment",
    "hard_labor": "death_corporal",
    "exile": "exile",
    "death": "capital",
}


def build_sentencing_config(case_dict, accused=None):
    """构建自由量刑双模式所需配置（不含真凶真值泄露）。"""
    penal = case_dict.get("penal") or {}
    c = case_dict.get("case") or {}
    fw = penal.get("framework_dict") or {
        "dominant": penal.get("dominant") or "imprisonment",
        "secondary": penal.get("secondary"),
        "death_available": bool(penal.get("death_available", True)),
    }
    dominant = fw.get("dominant") or "imprisonment"
    secondary = fw.get("secondary")
    death_avail = bool(fw.get("death_available", True))
    is_fatal = bool(c.get("fatal")) or c.get("harm_level") == "corpse" or c.get("crime_type") in ("murder", "terrorism", "lynching")
    forms = []
    for fm in _SENTENCE_FORMS_META:
        item = dict(fm)
        fid = fm["id"]
        if fid == "death":
            fits = death_avail and is_fatal
            note = "合现行极刑例" if fits else ("废死政体越制重典" if not death_avail else "非命案施极刑，易惹物议")
            item["fits_framework"] = fits
            item["extra_legal"] = not fits
            item["note"] = note
        else:
            orient = _FORM_TO_ORIENTATION.get(fid)
            fits = (orient == dominant) or (secondary is not None and orient == secondary)
            item["fits_framework"] = fits
            item["extra_legal"] = False
            item["note"] = "契合现行刑律主取向" if orient == dominant else ("契合现行刑律辅取向" if fits else "主审自由裁量刑种")
        forms.append(item)

    if dominant == "customary":
        forms.append({
            "id": "customary_banish", "label": "放逐出籍", "unit_zh": "", "min": 0, "max": 0, "default": 0,
            "allow_life": False, "fits_framework": True, "extra_legal": False, "note": "习惯法宗族公议",
            "desc": "依宗族村社公议将被告除名放逐。",
        })
    if penal.get("slavery_active"):
        forms.append({
            "id": "slave_return", "label": "交主发落", "unit_zh": "", "min": 0, "max": 0, "default": 0,
            "allow_life": False, "fits_framework": True, "extra_legal": False, "note": "奴隶制特别条款",
            "desc": "交由主人或官府依奴律处置。",
        })

    ref_fw = _PENAL_ORIENTATION_SHORT_ZH = {
        "death_corporal": "苦役/鞭笞", "imprisonment": "监禁", "exile": "流放", "fine": "罚金", "customary": "宗族公议",
    }
    adv_form = "死刑或重刑" if is_fatal else f"常例（{ref_fw.get(dominant, '监禁')}）"
    return {
        "modes": ["structured", "custom"],
        "forms": forms,
        "death_available": death_avail,
        "is_fatal": is_fatal,
        "dominant": dominant,
        "framework_zh": penal.get("framework") or "",
        "fine_monthly": penal.get("fine_monthly"),
        "unit": penal.get("unit") or "银两",
        "rate": penal.get("rate") or 1.0,
        "death_methods": ["斩决", "绞刑", "枪决"],
        "advisor_note": f"现行刑律倾向：{penal.get('framework') or '监禁为主'}；按本案罪类常例拟议偏向：{adv_form}。",
        "custom_presets": [
            {"label": "罚银示众", "text": "判处罚银赔付苦主，并于衙前枷号示众七日。", "severity": 28},
            {"label": "发配充军", "text": "判处刺配边远军台充当苦役十二年，遇赦不原。", "severity": 68},
            {"label": "抄家斩决", "text": "判处秋后斩决，并查抄涉案私产变价抚恤苦主。", "severity": 95},
        ],
    }


def _severity_to_tier(sev):
    v = int(round(max(0, min(100, float(sev or 0)))))
    if v >= 85:
        return "capital"
    if v >= 65:
        return "harsh"
    if v >= 40:
        return "standard"
    return "lenient"


def compose_structured_sentence(case_dict, req, accused=None):
    """根据法官在结构化自由组合模式提交的参数，生成规范判词与等效严厉度。"""
    penal = case_dict.get("penal") or {}
    c = case_dict.get("case") or {}
    fw = penal.get("framework_dict") or {"death_available": bool(penal.get("death_available", True))}
    death_avail = bool(fw.get("death_available", penal.get("death_available", True)))
    is_fatal = bool(c.get("fatal")) or c.get("harm_level") == "corpse" or c.get("crime_type") in ("murder", "terrorism", "lynching")

    form = str(req.get("sentence_form") or "imprisonment").strip()
    life = bool(req.get("sentence_life"))
    try:
        amount = int(float(req.get("sentence_amount") or 0))
    except (TypeError, ValueError):
        amount = 0
    try:
        extra_fine_m = max(0, min(120, int(float(req.get("extra_fine_months") or 0))))
    except (TypeError, ValueError):
        extra_fine_m = 0
    death_method = str(req.get("death_method") or "斩决").strip()
    if death_method not in ("斩决", "绞刑", "枪决"):
        death_method = "斩决"

    fine_m = penal.get("fine_monthly") or 0.0
    unit = penal.get("unit") or "银两"
    rate = penal.get("rate")

    def _fmt_fine(months):
        if fine_m and fine_m > 0:
            return JS.format_money(fine_m * months, unit, rate)
        return f"折合{months}个月薪资"

    extra_flags = []
    if form == "death":
        sent = f"判处死刑（{death_method}）。"
        sev = 95 if death_method == "斩决" else (93 if death_method == "绞刑" else 92)
        if not death_avail or not is_fatal:
            extra_flags.append("overreach_sentence")
    elif form == "fine":
        months = max(1, min(120, amount or 12))
        sent = f"判处罚金{_fmt_fine(months)}。"
        sev = max(10, min(72, int(round(10 + months * 0.52))))
    elif form == "corporal":
        n = max(10, min(150, amount or 50))
        sent = f"判处鞭笞杖责{n}下。"
        sev = max(12, min(76, int(round(12 + n * 0.42))))
    elif form == "imprisonment":
        if life:
            sent = "判处终身监禁。"
            sev = 82
        else:
            yrs = max(1, min(30, amount or 8))
            sent = f"判处监禁{yrs}年。"
            sev = max(22, min(78, int(round(20 + yrs * 2.1))))
    elif form == "hard_labor":
        if life:
            sent = "判处终身苦役。"
            sev = 84
        else:
            yrs = max(1, min(25, amount or 6))
            sent = f"判处苦役{yrs}年。"
            sev = max(26, min(80, int(round(24 + yrs * 2.35))))
    elif form == "exile":
        if life:
            sent = "判处终身流放。"
            sev = 80
        else:
            yrs = max(1, min(30, amount or 10))
            sent = f"判处流放{yrs}年。"
            sev = max(24, min(78, int(round(22 + yrs * 1.95))))
    elif form == "customary_banish":
        sent = "依宗族村社公议，判处放逐出籍。"
        sev = 62
    elif form == "slave_return":
        sent = "交由主人或官府依奴律处置。"
        sev = 55
    else:
        yrs = max(1, min(30, amount or 8))
        sent = f"判处监禁{yrs}年。"
        sev = max(22, min(78, int(round(20 + yrs * 2.1))))

    if extra_fine_m > 0 and form != "fine":
        sent = sent.rstrip("。") + f"，并处罚金{_fmt_fine(extra_fine_m)}。"
        sev = min(98, sev + min(8, max(2, extra_fine_m // 6)))

    if is_fatal and sev < 30:
        extra_flags.append("undue_leniency")
    return sent, int(sev), _severity_to_tier(sev), extra_flags


def _clean_motive_text(case_dict):
    c = case_dict.get("case") or {}
    text = str(c.get("motive_text") or "")
    text = _PROMPT_LEAK_RE.sub("", text)
    text = text.replace("本期罪案特稿：", "")
    return text.strip()


def _server_case_head(case_dict):
    c = case_dict.get("case") or {}
    head = str(c.get("case_head") or "")
    head = _PROMPT_LEAK_RE.sub("", head)
    head = _CASE_HEAD_PREFIX_RE.sub("", head).strip()
    if not head:
        crime = c.get("crime_zh") or "刑案"
        if not crime.endswith("案"):
            crime += "案"
        head = (f"一桩{crime}。案发地：{c.get('place') or '本地'}；"
                f"案发现场为{c.get('scene') or '案发现场'}。")
    return head


def _goods_category_name(item):
    if not item:
        return ""
    s = str(item).strip()
    if not s:
        return ""
    for cat, terms in _GOODS_CATEGORY_RULES:
        if any(t in s for t in terms):
            return cat
    if s in _GOODS_CATEGORY_MAP:
        return _GOODS_CATEGORY_MAP[s]
    return ""


def _suspect_category(s):
    if not isinstance(s, dict):
        return ""
    explicit = _goods_category_name(s.get("good_category"))
    if explicit:
        return explicit
    for key in ("good_name", "evidence"):
        cat = _goods_category_name(s.get(key))
        if cat:
            return cat
    return ""


def _culprit_category(case_dict):
    culprit = _find_culprit(case_dict)
    cat = _suspect_category(culprit)
    if cat:
        return cat
    td = _template_data(case_dict)
    for key in ("weapon_class", "cargo_kind", "loot_desc", "forgery_flaw",
                "leaflet_kind", "document_kind"):
        cat = _goods_category_name(td.get(key))
        if cat:
            return cat
    ev = case_dict.get("evidence") or {}
    return _goods_category_name(ev.get("scene_phys"))


def _job_group(job_zh):
    j = str(job_zh or "").strip()
    if j in _JOB_GROUP_MAP:
        return _JOB_GROUP_MAP[j]
    for k, v in _JOB_GROUP_MAP.items():
        if k and k in j:
            return v
    return "普通行当"


def _find_partner_id(case_dict):
    culprit = _find_culprit(case_dict)
    if not culprit:
        return None
    cid = culprit.get("id")
    others = [s for s in _find_suspects(case_dict) if s.get("id") != cid]
    if not others:
        return None
    c_cat = _suspect_category(culprit)
    c_job = _job_group(culprit.get("job_zh"))
    for s in others:
        if c_cat and _suspect_category(s) == c_cat:
            return s.get("id")
    if c_job != "普通行当":
        for s in others:
            if _job_group(s.get("job_zh")) == c_job:
                return s.get("id")
    return others[0].get("id")


def _find_frame_decoy_id(case_dict):
    culprit = _find_culprit(case_dict)
    if not culprit:
        return None
    cid = culprit.get("id")
    others = [s for s in _find_suspects(case_dict) if s.get("id") != cid]
    if not others:
        return None
    c_cat = _suspect_category(culprit)
    for s in others:
        if c_cat and _suspect_category(s) == c_cat:
            return s.get("id")
    return others[0].get("id")


def _red_herring_for(case_dict, sid):
    s = _find_suspect(case_dict, sid)
    if s and str(s.get("red_herring") or "").strip():
        text = str(s["red_herring"]).strip()
        return text if text.endswith(("。", "！", "？", "…")) else text + "。"
    key = f"{case_dict.get('case_id') or ''}:{sid}".encode("utf-8")
    idx = hashlib.md5(key).digest()[0] % len(_RED_HERRING_POOL)
    return _RED_HERRING_POOL[idx] + "。"


def _trick_kind(tkey):
    if not tkey:
        return "none"
    if tkey in _TRICK_EVIDENCE_KEYS:
        return "evidence"
    if tkey in _TRICK_AUDIT_KEYS:
        return "audit"
    if tkey in _TRICK_TIP_KEYS:
        return "tip"
    if tkey == "bells_alibi":
        return "bells_alibi"
    if tkey == "train_alibi":
        return "train_alibi"
    if tkey == "silence_witness":
        return "silence_witness"
    if tkey in ("disguise", "alias_identity", "burn_letters", "herbal_cover"):
        return "disguise"
    return "generic"


def _silence_timely(actions, case_dict):
    avail = {a["id"]: int(a.get("cost") or 0)
             for a in _available_actions_for_case(case_dict)}
    day_spent = 0
    for aid in (actions or []):
        if aid == "protect_witness":
            return day_spent < 2
        day_spent += avail.get(aid, 0 if aid == "inspect_scene" else 1)
    return False


def _counter_rule_met(case_dict, actions, kind, culprit_id, frame_decoy_id,
                      has_forensics, has_railway):
    if kind == "none":
        return True
    acts = set(actions or [])
    if kind == "evidence":
        return ("forensics" in acts) if has_forensics else ("re_inspect" in acts)
    if kind == "audit":
        return "audit_yamen" in acts
    if kind == "tip":
        if "trace_tip" in acts:
            return True
        dec = frame_decoy_id
        return bool(dec and f"canvass:{dec}" in acts and f"alibi:{dec}" in acts)
    if kind == "disguise":
        return bool(culprit_id and "interview_witness" in acts
                    and f"canvass:{culprit_id}" in acts)
    if kind == "bells_alibi":
        return bool(culprit_id and f"alibi:{culprit_id}" in acts
                    and f"canvass:{culprit_id}" in acts)
    if kind == "train_alibi":
        return bool(culprit_id and f"alibi:{culprit_id}" in acts
                    and "check_railway" in acts and has_railway)
    if kind == "silence_witness":
        return _silence_timely(actions, case_dict)
    ev_act = "forensics" if has_forensics else "re_inspect"
    if ev_act in acts:
        return True
    return bool(culprit_id and f"canvass:{culprit_id}" in acts
                and f"alibi:{culprit_id}" in acts)


def _counter_actions_for_kind(actions, kind, culprit_id, frame_decoy_id,
                              has_forensics, has_railway, case_dict):
    acts = set(actions or [])
    if kind == "evidence":
        a = "forensics" if has_forensics else "re_inspect"
        return [a] if a in acts else []
    if kind == "audit":
        return ["audit_yamen"] if "audit_yamen" in acts else []
    if kind == "tip":
        if "trace_tip" in acts:
            return ["trace_tip"]
        dec = frame_decoy_id
        if dec and f"canvass:{dec}" in acts and f"alibi:{dec}" in acts:
            return [f"canvass:{dec}", f"alibi:{dec}"]
        return []
    if kind == "disguise":
        need = ["interview_witness"]
        if culprit_id:
            need.append(f"canvass:{culprit_id}")
        return [a for a in need if a in acts] if all(a in acts for a in need) else []
    if kind == "bells_alibi":
        if not culprit_id:
            return []
        need = [f"alibi:{culprit_id}", f"canvass:{culprit_id}"]
        return need if all(a in acts for a in need) else []
    if kind == "train_alibi":
        if not culprit_id or not has_railway:
            return []
        need = [f"alibi:{culprit_id}", "check_railway"]
        return need if all(a in acts for a in need) else []
    if kind == "silence_witness":
        return ["protect_witness"] if _silence_timely(actions, case_dict) else []
    ev_act = "forensics" if has_forensics else "re_inspect"
    if ev_act in acts:
        return [ev_act]
    if culprit_id:
        need = [f"canvass:{culprit_id}", f"alibi:{culprit_id}"]
        if all(a in acts for a in need):
            return need
    return []


def _trick_eval(case_dict, actions):
    trick = case_dict.get("trick")
    actions_list = [a for a in (actions or []) if isinstance(a, str)]
    if not isinstance(trick, dict) or not (trick.get("key") or trick.get("name")):
        return {
            "trick": None,
            "key": None,
            "name": None,
            "kind": "none",
            "active": False,
            "countered": True,
            "countered_by": [],
            "failed_step": None,
            "has_anonymous_letter": False,
            "has_first_witness": False,
        }
    culprit = _find_culprit(case_dict) or {}
    culprit_id = culprit.get("id")
    kind = _trick_kind(trick.get("key"))
    has_f = _has_forensics(case_dict)
    has_r = _has_railway(case_dict)
    frame_decoy = _find_frame_decoy_id(case_dict)
    countered = _counter_rule_met(
        case_dict, actions_list, kind, culprit_id, frame_decoy, has_f, has_r
    )
    failed_step = None
    countered_by = []
    if kind != "none" and countered:
        for i in range(1, len(actions_list) + 1):
            if _counter_rule_met(case_dict, actions_list[:i], kind, culprit_id,
                                 frame_decoy, has_f, has_r):
                failed_step = i
                break
        countered_by = _counter_actions_for_kind(
            actions_list, kind, culprit_id, frame_decoy, has_f, has_r, case_dict
        )
    return {
        "trick": trick,
        "key": trick.get("key"),
        "name": trick.get("name") or trick.get("key") or "隐情",
        "kind": kind,
        "active": True,
        "countered": bool(countered),
        "countered_by": countered_by,
        "failed_step": failed_step,
        "has_anonymous_letter": kind == "tip",
        "has_first_witness": bool(trick.get("first_witness")),
    }


def _clean_clue_text(text):
    s = str(text or "")
    s = s.replace("铁证", "实证").replace("清白", "行踪吻合")
    s = s.replace("关联被告", "被告")
    s = s.replace("按非暴力性质写", "以谈判与骗局推进")
    s = _PROMPT_LEAK_RE.sub("", s)
    s = s.replace("本期罪案特稿：", "")
    s = s.replace("档案", "卷宗")
    return s.strip()


def _brief_summary(text, limit=110):
    s = re.sub(r"\s+", "", str(text or ""))
    if not s:
        return ""
    if len(s) <= limit:
        return s
    cut = s[:limit]
    m = max(cut.rfind("。"), cut.rfind("；"), cut.rfind("，"))
    if m >= 30:
        cut = cut[:m]
    return cut.rstrip("，；。") + "……"


def _make_obs(title, tag, status, text, points_to=None, strength=0,
              counters_trick=False, misleading=False, is_torture=False,
              confession=False, false_confession=False):
    clean = _clean_clue_text(text)
    return {
        "title": _clean_clue_text(title),
        "tag": str(tag or ""),
        "status": str(status or "待印证"),
        "text": clean,
        "summary": _brief_summary(clean),
        "_points_to": points_to,
        "_strength": int(strength),
        "_counters_trick": bool(counters_trick),
        "_misleading": bool(misleading),
        "_is_torture": bool(is_torture),
        "_confession": bool(confession),
        "_false_confession": bool(false_confession),
    }


def _public_clue(obs):
    if not obs:
        return {}
    return {
        "title": obs.get("title") or "",
        "tag": obs.get("tag") or "",
        "status": obs.get("status") or "",
        "text": obs.get("text") or "",
        "summary": obs.get("summary") or "",
    }


def _is_counter_step(action_id, te):
    return bool(te and te.get("active") and te.get("countered")
                and action_id in (te.get("countered_by") or []))


def _target_name_role(case_dict, sid):
    s = _find_suspect(case_dict, sid)
    if not s:
        return sid, "嫌疑对象"
    return s.get("name") or sid, "嫌疑对象"


def _person_desc(case_dict, person, broad=True):
    parts = []
    if not isinstance(person, dict):
        return "身形轮廓难辨"
    cul = str(person.get("culture_zh") or "").strip()
    if cul:
        parts.append(f"口音似{cul}人")
    job = str(person.get("job_zh") or "").strip()
    if job:
        if broad:
            _g = _job_group(job)
            parts.append(f"装束像{_g if _g.endswith('行当') else _g + '行当'}")
        else:
            parts.append(f"装束像{job}行当")
    cls = _CLASS_ZH.get(person.get("class_key") or "")
    if cls:
        parts.append(f"举止近{cls}")
    if not parts:
        parts.append("身形与步态隐约可辨，细处难明")
    return "，".join(parts)


def _observation(case_dict, action_id, prefix_actions=None, te=None,
                 force_countered=None, force_crossed=None):
    """生成单个行动的线索观察（公开文本 + 内部真相字段）。"""
    c = case_dict.get("case") or {}
    people = case_dict.get("people") or {}
    victim = people.get("victim") or {}
    witness = people.get("witness") or {}
    ev = case_dict.get("evidence") or {}
    td = _template_data(case_dict)
    culprit = _find_culprit(case_dict) or {}
    culprit_id = culprit.get("id")
    culprit_name = culprit.get("name") or "作案人"
    variant = _case_variant(case_dict)
    prefix = list(prefix_actions) if prefix_actions is not None else [action_id]
    if te is None:
        te = _trick_eval(case_dict, prefix)
    countered = bool(te.get("countered")) if force_countered is None else bool(force_countered)
    kind = te.get("kind") or "none"
    active = bool(te.get("active"))
    before = prefix[:-1] if prefix and prefix[-1] == action_id else list(prefix)
    is_counter = bool(te.get("active") and countered and action_id in (te.get("countered_by") or []))
    if force_countered is not None:
        is_counter = bool(active and countered and action_id in (te.get("countered_by") or []))

    def crossed_for_canvass():
        if force_crossed is not None:
            return bool(force_crossed)
        return any(a in _CANVASS_CROSS_SOURCES for a in before)

    def crossed_for_alibi(sid):
        if force_crossed is not None:
            return bool(force_crossed)
        if f"canvass:{sid}" in before:
            return True
        return any(a in _ALIBI_CROSS_SOURCES for a in before)

    if action_id == "inspect_scene":
        bits = [
            f"案发于{JS._crime_season_time_phrase(c.get('season', ''), c.get('time', ''))}，"
            f"地点在{c.get('place', '')}（{c.get('scene', '')}）。"
        ]
        if ev.get("scene_phys"):
            bits.append(f"现场实物：{ev['scene_phys']}")
        if kind == "evidence" and not countered:
            bits.append("现场似遭人为扰动，关键痕迹残缺，须细勘或化验方可辨明物证类别。")
        else:
            cat = _culprit_category(case_dict)
            if cat:
                bits.append(f"现场遗留痕迹可归入「{cat}」一类。")
            elif culprit.get("tool_items"):
                bits.append(f"现场留有与「{culprit['tool_items'][0]}」相符的使用痕迹。")
        if victim.get("evidence"):
            bits.append(f"受害者随身见有{victim['evidence']}。")
        return _make_obs(
            "现场勘验笔录", "物证", "待印证", "".join(bits),
            points_to=None, strength=4 if (kind == "evidence" and not countered) else 10,
            misleading=False,
        )

    if action_id in ("forensics", "re_inspect"):
        if action_id == "forensics":
            title = "物证化验报告"
        else:
            title = "二次细勘笔录"
        if kind == "evidence" and not countered:
            text = ("复验现场痕迹，关键物证已遭破坏，成分比对难以完成；"
                    "仅能确认现场曾被人蓄意清理。")
            return _make_obs(
                title, "物证", "存疑", text, points_to=None, strength=4,
                counters_trick=False, misleading=False,
            )
        bits = []
        cat = _culprit_category(case_dict)
        if cat:
            bits.append(f"勘验结论：现场物证可归入「{cat}」一类。")
        else:
            bits.append("勘验结论：现场物证特征零散，尚难归入单一物类。")
        if culprit.get("tool_items") or culprit.get("job_zh"):
            grp = _job_group(culprit.get("job_zh"))
            bits.append(f"器具使用痕迹近「{grp}」一系。")
        if kind == "evidence" and countered:
            bits.append(f"勘验同时识破了「{te.get('name') or '遮掩现场'}」手法，关键物证得以保全。")
        return _make_obs(
            title, "物证", "已核实", "".join(bits),
            points_to=culprit_id, strength=18,
            counters_trick=_is_counter_step(action_id, te) if force_countered is not None else is_counter,
        )

    if action_id == "interview_witness":
        wname = witness.get("name") or "证人"
        if kind == "silence_witness" and not countered:
            text = (f"证人{wname}称，原拟出面作证的第一目击者已遭灭口，"
                    "证人线索随之中断；仅记得案发前后有身影匆匆离场，细节难辨。")
            return _make_obs(
                "证人询问笔录", "人证", "存疑", text,
                points_to=None, strength=4, misleading=False,
            )
        if kind == "disguise" and not countered:
            decoy_id = _find_partner_id(case_dict)
            decoy = _find_suspect(case_dict, decoy_id) or culprit
            desc = _person_desc(case_dict, decoy, broad=True)
            text = (f"证人{wname}供称：案发前后见一人影匆匆离去，{desc}；"
                    "夜色遮掩，容貌难辨。")
            if witness.get("place"):
                text += f"证人常出入{witness['place']}，所述时间可与街坊互证。"
            return _make_obs(
                "证人询问笔录", "人证", "待印证", text,
                points_to=decoy.get("id"), strength=12,
                misleading=bool(decoy.get("id") and decoy.get("id") != culprit_id),
            )
        desc = _person_desc(case_dict, culprit, broad=True)
        text = (f"证人{wname}供称：案发前后见一人影匆匆离去，{desc}；"
                "夜色遮掩，细节尚需与查访比对。")
        if witness.get("place"):
            text += f"证人常出入{witness['place']}，所述时间可与街坊互证。"
        return _make_obs(
            "证人询问笔录", "人证", "待印证", text,
            points_to=culprit_id, strength=14, misleading=False,
        )

    if action_id == "protect_witness":
        fw2 = (case_dict.get("trick") or {}).get("first_witness") or {}
        nm = fw2.get("name") or witness.get("name") or "第一目击者"
        ident = fw2.get("identity") or "街坊"
        if kind == "silence_witness":
            if countered:
                desc = _person_desc(case_dict, culprit, broad=True)
                text = (f"及时派役护住{ident}{nm}，挫败灭口图谋。"
                        f"{nm}供称作案人{desc}。")
                return _make_obs(
                    f"保全{nm}证词", "人证", "已核实", text,
                    points_to=culprit_id, strength=22,
                    counters_trick=_is_counter_step(action_id, te) if force_countered is not None else is_counter,
                )
            text = (f"差役赶到时，{ident}{nm}已遭灭口；仅从街坊处录得零散印象，"
                    "证人线索随之中断。")
            return _make_obs(
                f"保全{nm}证词", "人证", "存疑", text,
                points_to=None, strength=4,
            )
        desc = _person_desc(case_dict, culprit, broad=True)
        text = (f"派役保护{ident}{nm}并复核证词：其印象与证人所述可互证，"
                f"作案人{desc}。")
        return _make_obs(
            f"保全{nm}证词", "人证", "待印证", text,
            points_to=culprit_id, strength=10,
        )

    if action_id == "check_railway":
        if kind == "train_alibi":
            if countered:
                text = (f"核对车站时刻表与售票存根，识破「{te.get('name') or '列车时刻伪证'}」："
                        f"当日班次晚点，{culprit_name}所称乘车时段与票根自相矛盾，"
                        "案发时行踪落在本地。")
                return _make_obs(
                    "车站班次核查", "查访", "已核实", text,
                    points_to=culprit_id, strength=22,
                    counters_trick=_is_counter_step(action_id, te) if force_countered is not None else is_counter,
                )
            return _make_obs(
                "车站班次核查", "查访", "待印证",
                "查阅当日车站班次与售票存根，记下各班次时刻与售票记录，可与涉案人的乘车说辞核对。",
                points_to=None, strength=6,
            )
        return _make_obs(
            "车站班次核查", "查访", "已核实",
            "查阅当日车站班次与售票簿：当日班次正常，未见涉案人跨城乘车记录。",
            points_to=None, strength=6,
        )

    if action_id == "audit_yamen":
        if kind == "audit":
            if countered:
                text = (f"清查衙门卷宗底档与账册，发现底页有涂改抽取之迹；"
                        f"追查系{culprit_name}托人打点压案，篡改之处恢复原貌。")
                return _make_obs(
                    "衙门卷宗清查", "卷宗", "已核实", text,
                    points_to=culprit_id, strength=20,
                    counters_trick=_is_counter_step(action_id, te) if force_countered is not None else is_counter,
                )
            return _make_obs(
                "衙门卷宗清查", "卷宗", "存疑",
                "查阅衙门卷宗底档，见有若干页缺失涂改，尚需复核。",
                points_to=None, strength=6,
            )
        return _make_obs(
            "衙门卷宗清查", "卷宗", "已核实",
            "查阅衙门卷宗底档与旧账：卷宗完整，未见篡改压案之迹，可作旁证。",
            points_to=None, strength=6,
        )

    if action_id == "trace_tip":
        if kind == "tip":
            if countered:
                cat = _culprit_category(case_dict) or culprit.get("good_name") or "涉案人常用之物"
                decoy_id = _find_frame_decoy_id(case_dict)
                decoy = _find_suspect(case_dict, decoy_id)
                dname = decoy.get("name") if decoy else "他人"
                text = (f"追查匿名线报纸墨来源，纸墨与「{cat}」相合，笔迹出自惯用此类物之人；"
                        f"信中所指{dname}系遭人攀诬，线索反落在{culprit_name}一脉。")
                return _make_obs(
                    "匿名信溯源", "线报", "已核实", text,
                    points_to=culprit_id, strength=20,
                    counters_trick=_is_counter_step(action_id, te) if force_countered is not None else is_counter,
                )
            return _make_obs(
                "匿名信溯源", "线报", "存疑",
                "街坊间有匿名线报流传，指认方向尚待核实。",
                points_to=None, strength=4,
            )
        return _make_obs(
            "匿名信溯源", "线报", "存疑",
            "坊间传闻指向一名无名路人，查无实名实据，仅录以存疑。",
            points_to=None, strength=4,
        )

    if action_id.startswith("canvass:"):
        sid = action_id.split(":", 1)[1]
        s = _find_suspect(case_dict, sid)
        if not s:
            return None
        bits = [f"{s.get('name') or sid}：{s.get('text_body') or '公开履历简略。'}"]
        if s.get("good_name"):
            bits.append(f"平日惯购{s['good_name']}。")
        if s.get("evidence"):
            bits.append(f"身边可见与「{s['evidence']}」相关的痕迹。")
        if s.get("tool_hint"):
            bits.append(str(s["tool_hint"]))
        elif s.get("tool_items"):
            bits.append(f"日常随身器具：{'、'.join(str(x) for x in s['tool_items'])}。")
        bits.append(f"街坊提及：{_red_herring_for(case_dict, sid)}")
        crossed = crossed_for_canvass()
        if crossed:
            bits.append(
                f"结合此前所得线索交叉核对：其常购{s.get('good_name') or '物品'}、"
                f"器具门路近「{_job_group(s.get('job_zh'))}」，可与物证类别、证人描述、"
                "线报及卷宗记录逐项比对印证。"
            )
        decoy_id = _find_frame_decoy_id(case_dict)
        misleading = False
        status = "待印证"
        strength = 12 if sid == culprit_id else 6
        if kind in ("tip", "audit") and active and not countered and sid == decoy_id:
            if kind == "tip":
                bits.append("匿名线报曾指认此人与案有关，来源尚待核实。")
            else:
                bits.append("衙门旧档中见其涉案记录，底页有涂改之迹。")
            misleading = True
            status = "存疑"
            strength = 8
        return _make_obs(
            f"查访·{s.get('name') or sid}", "查访", status, "".join(bits),
            points_to=sid, strength=strength, misleading=misleading,
        )

    if action_id.startswith("alibi:"):
        sid = action_id.split(":", 1)[1]
        s = _find_suspect(case_dict, sid)
        if not s:
            return None
        nm = s.get("name") or sid
        plc = s.get("place") or "本地集市"
        crossed = crossed_for_alibi(sid)
        if sid == culprit_id:
            if kind == "train_alibi" and not countered:
                if crossed:
                    text = (f"{nm}自称案发时在{plc}外乘车往返并出示票根；"
                            "结合此前查访所见，票面时刻与行程衔接仍有空隙，须查车站班次定夺。")
                else:
                    text = (f"{nm}出示火车票根，自称案发时在{plc}外往返，"
                            "票面时刻齐整，乍看严丝合缝。")
                return _make_obs(
                    f"在场核查·{nm}", "在场", "待印证", text,
                    points_to=None, strength=8 if crossed else 6, misleading=True,
                )
            if kind == "bells_alibi" and not countered:
                if crossed:
                    text = (f"{nm}称案发时在{plc}，有更夫与街坊称见过相似身影；"
                            "结合此前常购与现场线索核对，旁证与物证之间仍有可查矛盾，须再核其行踪。")
                else:
                    text = (f"{nm}称案发时在{plc}，有更夫与街坊称当时见过相似身影，"
                            "不在场证明看似完整。")
                return _make_obs(
                    f"在场核查·{nm}", "在场", "待印证", text,
                    points_to=None, strength=10 if crossed else 6, misleading=True,
                )
            if kind == "disguise" and not countered:
                text = (f"{nm}自称案发时在{plc}，有邻人称隐约见过其出入；"
                        "其行踪细节与案发时段仍有空隙。")
                return _make_obs(
                    f"在场核查·{nm}", "在场", "待印证", text,
                    points_to=culprit_id, strength=10,
                )
            if crossed:
                text = (f"{nm}自称案发时身在{plc}，经铺户与街坊核对当日未见其踪影，"
                        "在场说法存在明显破绽。")
                return _make_obs(
                    f"在场核查·{nm}", "在场", "已核实", text,
                    points_to=culprit_id, strength=20,
                    counters_trick=_is_counter_step(action_id, te) if force_countered is not None else is_counter,
                )
            text = (f"{nm}自称案发时身在{plc}，铺主称隐约见过相似身影，"
                    "尚待与其常购、现场线索交叉核对。")
            return _make_obs(
                f"在场核查·{nm}", "在场", "待印证", text,
                points_to=culprit_id, strength=8,
            )
        if crossed:
            text = (f"{nm}称案发时在{plc}，经邻里与铺户多方互证，行踪吻合，"
                    "可与案发时段相区分。")
            return _make_obs(
                f"在场核查·{nm}", "在场", "已核实", text,
                points_to=None, strength=8,
            )
        text = (f"{nm}称案发时在{plc}，有铺户称隐约见过，行踪尚待核实。")
        return _make_obs(
            f"在场核查·{nm}", "在场", "待印证", text,
            points_to=None, strength=4,
        )

    if action_id.startswith("torture:"):
        sid = action_id.split(":", 1)[1]
        s = _find_suspect(case_dict, sid)
        if not s:
            return None
        is_culprit = (sid == culprit_id)
        text = (f"对{s.get('name') or sid}用刑审讯后取得画押供状；"
                "口供系严刑逼得，真伪须由主审官自断。")
        return _make_obs(
            f"刑讯口供·{s.get('name') or sid}", "口供", "存疑", text,
            points_to=sid, strength=10, misleading=not is_culprit,
            is_torture=True, confession=True, false_confession=not is_culprit,
        )

    return _template_extra_observation(case_dict, action_id, kind, countered, te)


def _template_extra_observation(case_dict, action_id, kind, countered, te):
    extra = _TEMPLATE_EXTRA_BY_ID.get(action_id)
    if not extra:
        return None
    c = case_dict.get("case") or {}
    ev = case_dict.get("evidence") or {}
    td = _template_data(case_dict)
    culprit = _find_culprit(case_dict) or {}
    culprit_id = culprit.get("id")
    culprit_name = culprit.get("name") or "作案人"
    cat = _culprit_category(case_dict) or "涉案物类"
    grp = _job_group(culprit.get("job_zh"))
    blocked = (kind == "evidence" and not countered
               and action_id in ("autopsy", "verify_document", "check_manifest",
                                 "check_print", "check_ransom"))
    title = extra.get("title") or extra.get("label") or action_id
    tag = extra.get("tag") or "查访"
    status = "已核实"
    points_to = culprit_id
    strength = 12
    if action_id == "autopsy":
        when = td.get("death_window") or c.get("time") or "夜间"
        cause = td.get("cause") or "外力所致"
        weapon = td.get("weapon_class") or cat
        body = td.get("body_scene") or ev.get("scene_phys") or c.get("scene") or "案发现场"
        if blocked:
            text = (f"仵作验明：死亡时段约在{when}；遗体表面痕迹遭人清理，"
                    "凶器类别难以辨明。")
            status, points_to, strength = "待印证", None, 6
        else:
            text = (f"仵作验明：死亡时段约在{when}，死因属{cause}，"
                    f"凶器类别近「{weapon}」；遗体所见：{body}。")
            strength = 14
    elif action_id == "weapon_check":
        if blocked:
            text = "凶器痕迹残缺，仅能辨出器具门路近寻常利器一类。"
            status, points_to, strength = "待印证", None, 6
        else:
            text = (f"将凶器痕迹与各嫌疑人常备器具比对：器具门路近「{grp}」一系，"
                    f"与现场「{cat}」痕迹可相互印证。")
    elif action_id == "fence_check":
        loot = td.get("loot_desc") or ev.get("scene_phys") or "涉案赃物"
        place = td.get("fence_place") or "当铺"
        text = (f"查访{place}与周边销赃渠道：见有「{loot}」一类物流出，"
                f"收当人记得来客形貌近「{grp}」一系。")
    elif action_id == "watch_check":
        origin = td.get("origin_or_entry") or c.get("scene") or "现场入口"
        wk = td.get("watch_kind") or c.get("time") or "夜巡"
        text = (f"走访夜巡与更夫：{wk}记录显示案发时段有人自{origin}方向出入，"
                f"身形近「{grp}」门路。")
    elif action_id == "verify_document":
        doc = td.get("document_kind") or c.get("crime_zh") or "涉案文书"
        flaw = td.get("forgery_flaw") or "印鉴与纸墨细微不合"
        text = f"检视{doc}：发现{flaw}，文书真伪存疑，需与底档互核。"
        strength = 8 if not blocked else 6
        status = "待印证"
    elif action_id == "compare_handwriting":
        lit = culprit.get("literacy_tier") or "粗通文字"
        text = (f"比对涉案笔迹、印鉴与识字档：笔迹与「{lit}」一类相合，"
                f"用印习惯近「{grp}」门路。")
        strength = 14
    elif action_id == "check_ledger":
        trail = td.get("money_trail") or "涉案款项"
        reg = td.get("registry") or "契据底档"
        text = (f"清查票号、钱庄与衙门账册：{trail}的流向与{reg}登记不合，"
                f"经手人形迹近「{grp}」一系。")
    elif action_id == "check_registry":
        reg = td.get("registry") or "户籍契据底档"
        text = (f"调阅{reg}：登记身份与实际用印、笔迹不合，"
                f"牵出常办此类事务的「{grp}」门路之人。")
        strength = 10
    elif action_id == "confront":
        text = ("传唤当事人对质：文书瑕疵与行踪说法互相矛盾，"
                f"其中一方的辩解落在「{grp}」行事门路之上。")
    elif action_id == "check_manifest":
        cargo = td.get("cargo_kind") or "货单所列货物"
        diff = td.get("manifest_diff") or "货单与实际船货数目不合"
        if blocked:
            text = "核对货单与税册：关键页签遭人涂改，数目难以核定。"
            status, points_to, strength = "待印证", None, 6
        else:
            text = f"核对货单与税册：{cargo}的登记与实际数目不合（{diff}），受益指向「{grp}」门路。"
    elif action_id == "check_port":
        route = td.get("route") or c.get("place") or "港埠"
        cp = td.get("checkpoint_kind") or c.get("scene") or "关卡"
        text = (f"查阅{route}港口与{cp}出入簿：案发前后有人货绕开正关进出，"
                f"经办痕迹近「{grp}」一系。")
        strength = 10
    elif action_id == "trace_loot":
        loot = td.get("loot_desc") or ev.get("scene_phys") or "涉案赃物"
        place = td.get("fence_place") or "货栈"
        text = (f"追查「{loot}」去向：在{place}一带见有同类货物转手，"
                f"经手人形貌近「{grp}」一系。")
    elif action_id == "ambush":
        cp = td.get("checkpoint_kind") or c.get("scene") or "关卡"
        route = td.get("route") or c.get("place") or "航线"
        text = (f"在{cp}与{route}航线布置巡船拦截：盘查人货往来，"
                f"发现与涉案货类「{cat}」相符的转运痕迹。")
        strength = 10
    elif action_id == "check_print":
        leaf = td.get("leaflet_kind") or "传单与标语"
        faction = td.get("faction") or "涉案政治运动"
        if blocked:
            text = f"查访印刷所：{leaf}的纸墨来源遭人清理，仅余零散残页。"
            status, points_to, strength = "待印证", None, 6
        else:
            text = (f"查访印刷所与纸墨铺：{leaf}的纸墨与{faction}常用渠道相合，"
                    f"印版痕迹近「{grp}」门路。")
    elif action_id == "check_dossier":
        safe = td.get("safehouse") or "茶馆"
        faction = td.get("faction") or "涉案政治运动"
        text = (f"调阅密探卷宗：{faction}据点往来记录中，{safe}一带多次出现同一联络人，"
                f"身份特征近「{grp}」一系。")
        strength = 10
    elif action_id == "surveil":
        safe = td.get("safehouse") or "茶馆"
        leaf = td.get("leaflet_kind") or "传单"
        text = (f"监视{safe}据点：记录到交接{leaf}与书信之人，"
                f"其出入时辰与案发时段相合，形貌近「{grp}」一系。")
        strength = 10
    elif action_id == "question_cell":
        faction = td.get("faction") or "涉案政治运动"
        text = (f"讯问同党与线人：{faction}内部分工中，负责行动联络者"
                f"特征近「{grp}」一系，与现场线索可相印证。")
        strength = 10
    elif action_id == "check_ransom":
        amt = td.get("ransom_amount") or c.get("ransom_line") or "赎金另议"
        style = td.get("note_style") or "字迹刻意遮掩"
        chan = td.get("contact_channel") or "匿名书信"
        if blocked:
            text = f"查验勒索信（{amt}）：纸墨笔迹遭人涂改，联络渠道难以确认。"
            status, points_to, strength = "待印证", None, 6
        else:
            text = (f"查验勒索信（{amt}）：{style}，笔迹纸墨与「{grp}」门路相合；"
                    f"联络渠道为{chan}。")
            strength = 14
    elif action_id == "stakeout":
        drop = td.get("drop_point") or c.get("scene") or "城外交接点"
        chan = td.get("contact_channel") or "匿名书信"
        text = (f"在{drop}布控赎金交接：记录到取款人形貌近「{grp}」一系，"
                f"其通过{chan}指引路线。")
        strength = 10
    elif action_id == "search_hideout":
        sites = td.get("captive_sites") or "城外偏僻院落与废仓"
        text = (f"按线索搜查藏匿点（{sites}）：查获与「{cat}」相关物证，"
                f"看守形貌近「{grp}」一系。")
        strength = 14
    elif action_id == "protect_family":
        chan = td.get("contact_channel") or "匿名书信"
        text = (f"派役保护受害者家属与联络线人，保住{chan}渠道；"
                f"家属回忆联络人特征近「{grp}」一系。")
        strength = 8
    else:
        text = f"{extra.get('label') or action_id}已行，所得情况可与卷内其他线索互证。"
        strength = 8
    return _make_obs(
        title, tag, status, text,
        points_to=points_to, strength=strength,
        counters_trick=_is_counter_step(action_id, te),
        misleading=False,
    )


def _available_actions_for_case(case_dict):
    """按模板与制度生成固定菜单的行动定义列表（不随诡计开关变化）。"""
    variant = _case_variant(case_dict)
    spec = _TEMPLATE_SPECS.get(variant, _TEMPLATE_SPECS["scene_trace"])
    pol = _police(case_dict)
    suspects = _find_suspects(case_dict)

    acts = [
        {"id": "inspect_scene", "label": "勘验现场", "cost": 0,
         "group": _GROUP_LABELS["scene"], "group_id": "scene",
         "desc": "查验案发地实物与遗留痕迹（首次不耗差役日）", "kind": "scene"},
    ]
    if _has_forensics(case_dict):
        acts.append({
            "id": "forensics", "label": "物证化验", "cost": 1,
            "group": _GROUP_LABELS["scene"], "group_id": "scene",
            "desc": "以勘验法化验物证成分，比对标的一类特征", "kind": "scene",
        })
    else:
        acts.append({
            "id": "re_inspect", "label": "二次细勘", "cost": 1,
            "group": _GROUP_LABELS["scene"], "group_id": "scene",
            "desc": "仔细复勘现场隐蔽痕迹，辨明物证类别", "kind": "scene",
        })
    acts.append({
        "id": "interview_witness", "label": "询问证人", "cost": 1,
        "group": _GROUP_LABELS["witness"], "group_id": "witness",
        "desc": "向固定证人录供，获取作案人口音、装束与举止线索", "kind": "witness",
    })
    acts.append({
        "id": "protect_witness", "label": "保护并复核第一目击者", "cost": 1,
        "group": _GROUP_LABELS["witness"], "group_id": "witness",
        "desc": "派役保护第一目击者并复核证词，前两日内执行可防灭口", "kind": "witness",
    })
    acts.append({
        "id": "audit_yamen", "label": "核查衙门卷宗底档", "cost": 1,
        "group": _GROUP_LABELS["special"], "group_id": "special",
        "desc": "清查衙门卷宗与账册，核对篡改压案与伪造文书", "kind": "special",
    })
    acts.append({
        "id": "trace_tip", "label": "追查线报纸墨来源", "cost": 1,
        "group": _GROUP_LABELS["special"], "group_id": "special",
        "desc": "循匿名线报与街坊传闻追查纸墨来源，辨别嫁祸", "kind": "special",
    })
    if _has_railway(case_dict):
        acts.append({
            "id": "check_railway", "label": "查车站班次", "cost": 1,
            "group": _GROUP_LABELS["special"], "group_id": "special",
            "desc": "核对铁路时刻表与票根，核实跨城行踪", "kind": "special",
        })
    for ex in spec.get("extras") or []:
        gid = ex.get("group_id") or "special"
        acts.append({
            "id": ex["id"], "label": ex["label"], "cost": int(ex.get("cost") or 0),
            "group": _GROUP_LABELS.get(gid, "查证"), "group_id": gid,
            "desc": ex.get("desc") or "", "kind": gid,
        })
    for s in suspects:
        sid = s.get("id")
        name = s.get("name") or sid
        acts.append({
            "id": f"canvass:{sid}", "label": f"查访 {name}", "cost": 1,
            "group": _GROUP_LABELS["suspect"], "group_id": "suspect",
            "desc": "走访其居所、生计、常购物品与随身器具", "kind": "suspect",
        })
        acts.append({
            "id": f"alibi:{sid}", "label": f"核查 {name} 在场证明", "cost": 1,
            "group": _GROUP_LABELS["suspect"], "group_id": "suspect",
            "desc": "向铺户与街坊核验其案发时段的行踪", "kind": "suspect",
        })
        if pol.get("torture_allowed"):
            acts.append({
                "id": f"torture:{sid}", "label": f"刑讯 {name}", "cost": 1,
                "group": _GROUP_LABELS["hard"], "group_id": "hard",
                "desc": "用刑逼取画押口供（口供须与独立实证互证）", "kind": "hard",
            })
    return acts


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
    for s in _find_suspects(case_dict):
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


def _public_brief_text(case_dict):
    c = case_dict.get("case") or {}
    crime = str(c.get("crime_zh") or "刑案").strip() or "刑案"
    if not crime.endswith("案"):
        crime += "案"
    place = str(c.get("place") or "").strip() or "本地"
    scene = str(c.get("scene") or "").strip()
    when = JS._crime_season_time_phrase(c.get("season"), c.get("time"))
    loc = f"{place}{scene}" if scene and scene not in place else place
    text = f"一桩{crime}，案发{loc}"
    if when:
        text += f"，{when}"
    return text + "。"


def _brief_rows(case_dict, variant):
    c = case_dict.get("case") or {}
    people = case_dict.get("people") or {}
    victim = people.get("victim") or {}
    ev = case_dict.get("evidence") or {}
    td = _template_data(case_dict)
    spec = _TEMPLATE_SPECS.get(variant, _TEMPLATE_SPECS["scene_trace"])
    place = c.get("place") or "本地"
    scene = c.get("scene") or "案发现场"
    when = JS._crime_season_time_phrase(c.get("season"), c.get("time"))
    row1 = f"{place}·{scene}" + (f"（{when}）" if when else "")
    crime_zh = c.get("crime_zh") or "刑案"
    row2 = f"{crime_zh}｜{_variant_label(variant)}｜{spec.get('focus') or ''}"
    vname = victim.get("name") or "受害者"
    vbrief = _clean_victim_brief(victim, vname)
    row3 = f"{vname}：{vbrief}"
    if variant == "homicide":
        if c.get("has_corpse", True):
            row4 = "现场见有遗体，需查明死因与凶器类别。"
        else:
            row4 = "现场未见遗体，需查明案发经过与相关痕迹。"
    elif variant == "scene_trace":
        trace = td.get("trace_kind") or td.get("loot_desc") or c.get("crime_zh") or "翻动痕迹"
        row4 = f"现场痕迹：{trace}；需查明痕迹来源与涉案财物流向。"
    elif variant == "document":
        doc = td.get("document_kind") or c.get("crime_zh") or "涉案文书"
        reg = td.get("registry") or "户籍契据底档"
        row4 = f"涉案文书：{doc}；需核对印鉴、笔迹与{reg}。"
    elif variant == "port_trade":
        cargo = td.get("cargo_kind") or "货物"
        route = td.get("route") or place
        rail = "已通" if _has_railway(case_dict) else "未通"
        row4 = f"涉案货类：{cargo}；{route}；铁路：{rail}。"
    elif variant == "political":
        faction = td.get("faction") or "涉案政治运动"
        leaf = td.get("leaflet_kind") or "传单与标语"
        band = (case_dict.get("impact") or {}).get("turmoil_band") or 0
        row4 = f"涉案运动：{faction}；传播物：{leaf}；动乱度：{band} 级。"
    else:
        amt = td.get("ransom_amount") or c.get("ransom_line") or "赎金另议"
        days = _deadline_days(case_dict)
        chan = td.get("contact_channel") or "匿名书信"
        row4 = f"赎金：{str(amt).strip().rstrip('。；，、')}；时限：{days}日内；联络：{chan}。"
    return [
        {"label": "案发地", "text": row1},
        {"label": "案类", "text": row2},
        {"label": "受害与失主", "text": row3},
        {"label": "卷宗要点", "text": row4},
    ]


def _reason_cond_met(label, case_dict, variant, guilty=None, tier=None,
                     support_score=0, accused=None):
    political = _political(case_dict)
    imp = case_dict.get("impact") or {}
    band = imp.get("turmoil_band")
    try:
        band = int(band or 0)
    except (TypeError, ValueError):
        band = 0
    cls = (accused or {}).get("class_key") if isinstance(accused, dict) else None
    if label == "依律常例":
        return True, ""
    if label == "证据确凿":
        if guilty is None:
            return True, "需有罪且独立实证达到门槛"
        if not guilty:
            return False, "仅用于有罪判决"
        if support_score < 2:
            return False, "独立实证尚未达到门槛"
        return True, ""
    if label == "以儆效尤":
        if tier is None:
            return True, "适用于从重或极刑"
        if tier not in ("harsh", "capital"):
            return False, "仅适用于从重或极刑"
        return True, ""
    if label == "案涉政治":
        return (True, "") if political else (False, "本案非政治动因")
    if label == "念其贫苦":
        if accused is None:
            if any(s.get("class_key") == "lower_class" for s in _find_suspects(case_dict)):
                return True, ""
            return False, "无下层平民被告可适用"
        return (True, "") if cls == "lower_class" else (False, "被告非下层平民")
    if label == "顾念体面":
        if accused is None:
            if any(s.get("class_key") == "upper_class" for s in _find_suspects(case_dict)):
                return True, ""
            return False, "无上层阶层被告可适用"
        return (True, "") if cls == "upper_class" else (False, "被告非上层阶层")
    if label == "疑罪从轻":
        if guilty is None:
            return True, "适用于从轻处置或无罪"
        if not guilty or tier == "lenient":
            return True, ""
        return False, "适用于从轻处置或无罪"
    if label == "舆情汹汹":
        return (True, "") if band >= 2 else (False, "舆情尚未达到汹汹之势")
    if label == "尸检未明":
        return (True, "") if variant == "homicide" else (False, "仅适用于命案")
    if label == "契约无效":
        return (True, "") if variant == "document" else (False, "仅适用于文书类案件")
    if label == "人质获救":
        return (True, "") if variant == "ransom" else (False, "仅适用于绑架勒索案")
    if label == "妨害治安":
        return (True, "") if variant == "political" else (False, "仅适用于政治法权案")
    return False, "未知判词理由"


def _all_reason_labels(variant):
    labels = [label for label, _ in VERDICT_REASON_TAGS]
    for t in _TEMPLATE_REASON_TAGS.get(variant, ()):
        if t not in labels:
            labels.append(t)
    return labels


def _compile_reason_tags(case_dict, variant):
    out = []
    for label in _all_reason_labels(variant):
        cond = "all"
        for lab, cnd in VERDICT_REASON_TAGS:
            if lab == label:
                cond = cnd
                break
        else:
            cond = f"template:{variant}"
        ok, why = _reason_cond_met(label, case_dict, variant, accused=None)
        out.append({
            "label": label,
            "cond": cond,
            "disabled": not ok,
            "disabled_reason": "" if ok else why,
        })
    return out


def _validate_reasons(case_dict, accused, verdict_raw, guilty, tier,
                      support_score, variant):
    if not isinstance(verdict_raw, dict):
        return [], []
    raw = verdict_raw.get("reasons")
    if raw is None:
        return [], []
    if not isinstance(raw, (list, tuple)):
        raw = [raw]
    all_labels = set(_all_reason_labels(variant))
    valid, invalid, seen = [], [], set()
    for item in raw:
        label = str(item).strip()
        if not label:
            continue
        if label in seen:
            continue
        seen.add(label)
        if label not in all_labels:
            invalid.append(label)
            continue
        ok, _why = _reason_cond_met(
            label, case_dict, variant, guilty=guilty, tier=tier,
            support_score=support_score, accused=accused,
        )
        if ok:
            valid.append(label)
        else:
            invalid.append(label)
    return valid, invalid


def riders_for_case(case_dict):
    """按细罪名给出裁量事项白名单（与案由绑定，不随模板串味）。"""
    c = (case_dict or {}).get("case") or {}
    ctype = c.get("crime_type") or ""
    fn = getattr(JS, "_crime_riders_for_type", None)
    if callable(fn):
        out = list(fn(ctype) or [])
    else:
        out = []
    if not out:
        out = ["赔偿失主", "公开审理"]
    seen, uniq = set(), []
    for r in out:
        if r and r not in seen:
            seen.add(r)
            uniq.append(r)
    return uniq


def _validate_riders(case_dict, verdict_raw, variant=None):
    allowed = riders_for_case(case_dict)
    if not isinstance(verdict_raw, dict):
        return []
    raw = verdict_raw.get("riders")
    if raw is None:
        return []
    if not isinstance(raw, (list, tuple)):
        raise ValueError("模板裁量项格式无效")
    chosen = []
    for item in raw:
        val = str(item).strip()
        if not val:
            continue
        if val not in allowed:
            raise ValueError(f"本案不支持该裁量项: {val}")
        if val not in chosen:
            chosen.append(val)
    return chosen


def _clean_public_text(text):
    if not isinstance(text, str):
        return text
    return text.replace("犯罪" + "嫌疑人", "被告")


def compile_case(case_dict, cfg=None):
    """编译单桩卷宗为前端 v2 公开 JSON（不含真凶、口供底牌、预烘线索或参考量刑）。"""
    _validate_case(case_dict)
    c = case_dict.get("case") or {}
    people = case_dict.get("people") or {}
    pol = _police(case_dict)
    penal = case_dict.get("penal") or {}
    imp = case_dict.get("impact") or {}
    victim = people.get("victim") or {}
    witness = people.get("witness") or {}
    ev = case_dict.get("evidence") or {}
    td = _template_data(case_dict)
    variant = _case_variant(case_dict)
    spec = _TEMPLATE_SPECS.get(variant, _TEMPLATE_SPECS["scene_trace"])
    law_context = case_dict.get("law_context") or {}
    riders = riders_for_case(case_dict)

    tiers, raw_menu = _build_sentencing_menu(case_dict)
    sentencing_menu = {}
    for sid, per_tier in raw_menu.items():
        clean_tier = {}
        for tkey, tval in per_tier.items():
            clean_tier[tkey] = {
                "label": tval.get("label"),
                "steps": [
                    {"severity": st.get("severity"),
                     "sentence": _clean_public_text(st.get("sentence"))}
                    for st in (tval.get("steps") or [])
                ],
            }
        sentencing_menu[sid] = clean_tier

    public_suspects = []
    for s in _find_suspects(case_dict):
        public_suspects.append({
            "id": s["id"],
            "name": s.get("name") or s["id"],
            "job_zh": s.get("job_zh") or "",
            "culture_zh": s.get("culture_zh") or "",
            "religion_zh": s.get("religion_zh") or "",
            "state_zh": s.get("state_zh") or "",
            "class_key": s.get("class_key") or "",
            "class_zh": _CLASS_ZH.get(s.get("class_key"), ""),
            "acc_rank": s.get("acc_rank"),
            "literacy_tier": s.get("literacy_tier") or "",
        })

    deadline_days = _deadline_days(case_dict)
    goods_categories = dict(_GOODS_CATEGORY_MAP)
    job_groups = dict(_JOB_GROUP_MAP)
    for p in _find_suspects(case_dict) + [victim, witness]:
        if not isinstance(p, dict):
            continue
        for key in ("good_name", "evidence"):
            val = p.get(key)
            if val:
                goods_categories[str(val)] = _goods_category_name(val) or str(val)
        job = p.get("job_zh")
        if job:
            job_groups[str(job)] = _job_group(job)

    public_td = {}
    for k in ("death_window", "cause", "weapon_class", "body_scene",
              "origin_or_entry", "trace_kind", "loot_desc", "fence_place",
              "watch_kind", "document_kind", "forgery_flaw", "money_trail",
              "registry", "cargo_kind", "route", "checkpoint_kind",
              "manifest_diff", "leaflet_kind", "safehouse", "faction",
              "political_demand", "ransom_amount", "drop_point",
              "contact_channel", "captive_sites", "note_style"):
        if k in td and td[k] not in (None, "", [], {}):
            public_td[k] = td[k]
    public_td["deadline_days"] = deadline_days

    try:
        import crime_rooms as CR
        max_ap, ap_detail = CR.compute_ap_budget(case_dict, law_context, cfg or {})
        ap_preview = {"max_ap": max_ap, "detail": ap_detail}
    except Exception:
        ap_preview = {"max_ap": None, "detail": {}}

    reason_tags = _compile_reason_tags(case_dict, variant)
    grade_lines = dict(GRADE_FALLBACK_PUBLIC)
    if cfg and isinstance(cfg.get("crime_score_grade_lines"), dict):
        grade_lines.update(cfg.get("crime_score_grade_lines") or {})

    return {
        "version": 2,
        "case_id": case_dict["case_id"],
        "variant": variant,
        "variant_label": _variant_label(variant),
        "summary": {
            "crime_zh": c.get("crime_zh") or "刑案",
            "crime_type": c.get("crime_type") or "",
            "fatal": bool(c.get("fatal")),
            "has_corpse": bool(c.get("has_corpse", c.get("fatal"))),
            "has_bodily_harm": bool(c.get("has_bodily_harm", c.get("has_corpse", c.get("fatal")))),
            "harm_level": c.get("harm_level") or ("corpse" if c.get("has_corpse", c.get("fatal")) else ("injury" if c.get("has_bodily_harm") else "none")),
            "place": c.get("place") or "",
            "scene": c.get("scene") or "",
            "bzh": c.get("bzh") or "",
            "season": c.get("season") or "",
            "time": c.get("time") or "",
            "public_brief": _public_brief_text(case_dict),
            "victim_name": victim.get("name") or "受害者",
            "victim_brief": _clean_victim_brief(victim, victim.get("name") or "受害者"),
            "witness_name": witness.get("name") or "证人",
            "ransom_line": c.get("ransom_line") or td.get("ransom_amount") or "",
            "political": _political(case_dict),
            "variant": variant,
            "variant_label": _variant_label(variant),
            "difficulty": c.get("difficulty") or "",
        },
        "ui": {
            "variant": variant,
            "variant_label": _variant_label(variant),
            "accent": spec.get("accent") or "earth",
            "focus": spec.get("focus") or "",
            "brief_rows": _brief_rows(case_dict, variant),
            "riders": riders,
        },
        "police": {
            "police_lv_zh": pol.get("police_lv_zh") or "",
            "police_card": pol.get("police_card") or "",
            "home_card": pol.get("home_card") or "",
            "bureaucracy_card": pol.get("bureaucracy_card") or "",
            "forensics": _has_forensics(case_dict),
            "has_railway": _has_railway(case_dict),
            "torture_allowed": _torture_allowed(case_dict),
            "policing_law": pol.get("policing_law") or "",
            "internal_law": pol.get("internal_law") or "",
            "policing_law_zh": CR.law_label_zh(pol.get("policing_law_zh") or pol.get("policing_law") or (case_dict.get("law_context") or {}).get("policing_law"), (case_dict.get("law_context") or {}).get("law_names_zh"), default="地方警务"),
            "internal_law_zh": CR.law_label_zh(pol.get("internal_law_zh") or pol.get("internal_law") or (case_dict.get("law_context") or {}).get("internal_law"), (case_dict.get("law_context") or {}).get("law_names_zh"), default="现行相关法令"),
            "police_level": pol.get("police_level") or 0,
        },
        "penal": {
            "framework": penal.get("framework") or "",
            "basis": penal.get("basis") or "",
            "death_available": bool(penal.get("death_available")),
            "allowed_tiers": tiers,
            "slavery_active": bool(penal.get("slavery_active")),
        },
        "allowed_tiers": list(tiers),
        "tier_labels": {t: _TIER_ZH.get(t, t) for t in list(tiers) + ["acquitted", "unsolved"]},
        "sentencing": sentencing_menu,
        "sentencing_menu": sentencing_menu,
        "sentencing_config": build_sentencing_config(case_dict),
        "reason_tags": reason_tags,
        "public_facts": {
            "scene_phys": ev.get("scene_phys") or "",
            "forensics": _has_forensics(case_dict),
            "has_railway": _has_railway(case_dict),
            "torture_allowed": _torture_allowed(case_dict),
            "policing_law": pol.get("policing_law") or "",
            "police_level": pol.get("police_level") or 0,
            "internal_law": pol.get("internal_law") or "",
            "has_corpse": bool(c.get("has_corpse", c.get("fatal"))),
            "has_bodily_harm": bool(c.get("has_bodily_harm", c.get("has_corpse", c.get("fatal")))),
            "harm_level": c.get("harm_level") or ("corpse" if c.get("has_corpse", c.get("fatal")) else ("injury" if c.get("has_bodily_harm") else "none")),
            "nonviolent": bool(c.get("nonviolent")),
            "riders": riders,
            "goods_categories": goods_categories,
            "job_groups": job_groups,
            "template_data": public_td,
        },
        "law_context": law_context,
        "ap_preview": ap_preview,
        "impact_ctx": {
            "state_line": imp.get("state_line") or "",
            "state_mov_line": imp.get("state_mov_line") or "",
            "slogan_line": imp.get("slogan_line") or "",
            "turmoil_band": imp.get("turmoil_band") or 0,
            "turmoil_pct": imp.get("turmoil_pct") or 0.0,
        },
        "suspects": public_suspects,
        "grading_rubric": {
            "thresholds": {"甲": grade_lines["甲"], "乙": grade_lines["乙"], "丙": grade_lines["丙"], "丁": 0},
            "grade_lines": grade_lines,
            "iron_proof": int((cfg or {}).get("crime_iron_proof_threshold", 60)),
            "court_turns": int((cfg or {}).get("crime_court_turns", 12)),
            "early_verdict_turn": int((cfg or {}).get("crime_court_early_verdict_turn", 6)),
            "weights": {
                "arrest": 20, "proof": 20, "cross": 15, "verdict": 20,
                "sentence": 15, "reasons": 5, "conduct": 5,
            },
            "caps": {
                "wrongful_conviction": 45,
                "confession_only": 40,
                "insufficient_evidence": 69,
                "torture_used": 84,
            },
        },
    }


GRADE_FALLBACK_PUBLIC = {"甲": 85, "乙": 70, "丙": 55}


def compile_bundle(bundle, cfg=None):
    """编译某年多案卷宗包为前端 v2 公开内嵌对象。"""
    if not bundle or not bundle.get("cases"):
        return None
    return {
        "version": 2,
        "year": bundle.get("year"),
        "player": bundle.get("player"),
        "cases": [compile_case(c, cfg=cfg) for c in bundle["cases"]],
    }


# ---------------------------------------------------------------------------
# 服务端确定性重放、证据门槛与评分
# ---------------------------------------------------------------------------

def _validate_action_ids(case_dict, action_ids):
    """校验字符串行动 id 列表的合法性、唯一性与差役日预算，返回规范化列表。"""
    if action_ids is None:
        return []
    if not isinstance(action_ids, (list, tuple)):
        raise ValueError("侦办行动列表须为行动 id 字符串数组")
    avail = {a["id"]: a for a in _available_actions_for_case(case_dict)}
    max_days = _compute_max_days(case_dict)
    seen = set()
    out = []
    spent = 0
    for item in action_ids:
        if not isinstance(item, str) or not item.strip():
            raise ValueError("侦办行动条目须为非空字符串 action_id")
        aid = item.strip()
        if aid not in avail:
            raise ValueError(f"本案不支持该侦办行动: {aid}")
        if aid in seen:
            raise ValueError(f"重复执行侦办行动: {aid}")
        cost = int(avail[aid].get("cost") or 0)
        if spent + cost > max_days:
            raise ValueError(f"差役日超限（最多 {max_days} 日）")
        seen.add(aid)
        spent += cost
        out.append(aid)
    return out


def _resolve_target(case_dict, action_id, act):
    if ":" in action_id:
        sid = action_id.split(":", 1)[1]
        name, role = _target_name_role(case_dict, sid)
        return sid, name, role
    people = case_dict.get("people") or {}
    c = case_dict.get("case") or {}
    if action_id == "interview_witness":
        w = people.get("witness") or {}
        return None, w.get("name") or "证人", "证人"
    if action_id == "protect_witness":
        fw2 = (case_dict.get("trick") or {}).get("first_witness") or {}
        if fw2:
            return None, fw2.get("name") or "第一目击者", "第一目击者"
        w = people.get("witness") or {}
        return None, w.get("name") or "证人", "证人"
    if action_id in ("inspect_scene", "forensics", "re_inspect"):
        return None, c.get("scene") or c.get("place") or "案发现场", "现场"
    if action_id == "audit_yamen":
        return None, "衙门卷宗", "卷宗"
    if action_id == "trace_tip":
        return None, "匿名线报", "线报"
    if action_id == "check_railway":
        return None, "车站时刻表", "车站"
    ex = _TEMPLATE_EXTRA_BY_ID.get(action_id)
    if ex:
        return None, ex.get("role") or act.get("group") or "案卷", ex.get("role") or "案卷"
    return None, act.get("group") or "案卷", act.get("group") or "案卷"


def _build_transcript(case_dict, valid_actions, avail):
    steps = []
    spent = 0
    tortured_ids = []
    id_name = {s.get("id"): (s.get("name") or s.get("id"))
               for s in _find_suspects(case_dict)}
    for i, aid in enumerate(valid_actions, 1):
        act = avail[aid]
        cost = int(act.get("cost") or 0)
        day_before = spent
        spent += cost
        prefix = valid_actions[:i]
        te = _trick_eval(case_dict, prefix)
        obs = _observation(case_dict, aid, prefix_actions=prefix, te=te)
        if not obs:
            continue
        tid, tname, trole = _resolve_target(case_dict, aid, act)
        clue = {
            "title": obs["title"],
            "tag": obs["tag"],
            "status": obs["status"],
            "summary": obs["summary"],
            "text": obs["text"],
            "strength": obs["_strength"],
            "points_to": obs["_points_to"],
            "points_to_name": id_name.get(obs["_points_to"]),
            "counters_trick": obs["_counters_trick"],
            "misleading": obs["_misleading"],
        }
        if obs["_is_torture"]:
            clue.update({
                "is_torture": True,
                "confession": True,
                "false_confession": bool(obs["_false_confession"]),
            })
        step = {
            "seq": i,
            "day_before": day_before,
            "day_cost": cost,
            "day_after": spent,
            "action_id": aid,
            "action": act["label"],
            "group": act["group"],
            "group_id": act.get("group_id"),
            "target_id": tid,
            "target_name": tname,
            "target_role": trole,
            "clue": clue,
        }
        steps.append(step)
        if obs["_is_torture"] and tid:
            tortured_ids.append(tid)
    final_te = _trick_eval(case_dict, valid_actions)
    return steps, spent, final_te, tortured_ids


def _make_trick_out(te):
    if not te or not te.get("active"):
        return None
    trick_raw = te.get("trick") or {}
    countered = bool(te.get("countered"))
    trick_out = dict(trick_raw)
    trick_out["success"] = not countered
    trick_out["countered"] = countered
    trick_out["countered_by"] = list(te.get("countered_by") or [])
    trick_out["failed_step"] = te.get("failed_step")
    base_sd = trick_raw.get("base_solve_delta", -25)
    trick_out["solve_delta"] = (base_sd if trick_out["success"]
                                else min(15, max(5, -base_sd // 3)))
    trick_out["severity_delta"] = (trick_raw.get("base_severity_delta", 0)
                                   if trick_out["success"] else 0)
    if trick_out.get("first_witness"):
        fw2 = dict(trick_out["first_witness"])
        fw2["status"] = "已死亡" if trick_out["success"] else "死里逃生"
        trick_out["first_witness"] = fw2
    return trick_out


def _suspect_matches_witness(case_dict, suspect, culprit):
    if not isinstance(suspect, dict) or not isinstance(culprit, dict):
        return False
    if suspect.get("id") == culprit.get("id"):
        return True
    scult = str(suspect.get("culture_zh") or "")
    ccul = str(culprit.get("culture_zh") or "")
    if scult and ccul and scult != ccul:
        return False
    sg = _job_group(suspect.get("job_zh"))
    cg = _job_group(culprit.get("job_zh"))
    if cg != "普通行当" and sg != cg:
        return False
    scls = suspect.get("class_key")
    ccls = culprit.get("class_key")
    if scls and ccls and scls != ccls:
        return False
    return True


def _compute_support_details(case_dict, transcript, te, actions):
    acts = list(actions or [s.get("action_id") for s in (transcript or [])])
    act_set = set(acts)
    culprit = _find_culprit(case_dict) or {}
    culprit_id = culprit.get("id")
    kind = te.get("kind") or "none"
    countered = bool(te.get("countered"))
    variant = _case_variant(case_dict)
    extra_ids = set(_EXTRAS_BY_VARIANT.get(variant, ()))
    witnesses_silenced = (kind == "silence_witness" and not countered)

    witness_clue_ok = (
        ("interview_witness" in act_set and not witnesses_silenced)
        or ("protect_witness" in act_set and not witnesses_silenced)
    )
    ev_act = "forensics" if _has_forensics(case_dict) else "re_inspect"
    forensics_ok = ev_act in act_set and not (kind == "evidence" and not countered)
    template_ok = any(a in act_set for a in extra_ids if a != "protect_family") \
        and not (kind == "evidence" and not countered)
    material_ok = forensics_ok or template_ok
    c_cat = _culprit_category(case_dict)
    suspects = _find_suspects(case_dict)
    shared_cat = False
    if c_cat:
        for s in suspects:
            if s.get("id") != culprit_id and _suspect_category(s) == c_cat:
                shared_cat = True
                break

    probe_actions = set((
        "forensics", "re_inspect", "interview_witness", "protect_witness",
        "trace_tip", "audit_yamen", "check_railway",
    )) | extra_ids
    details = {}
    for s in suspects:
        sid = s.get("id")
        units = []
        if witness_clue_ok and f"canvass:{sid}" in act_set \
                and _suspect_matches_witness(case_dict, s, culprit):
            units.append({"key": "witness", "label": "证人描述与查访相符", "value": 1.0})
        if material_ok and f"canvass:{sid}" in act_set and c_cat:
            scat = _suspect_category(s)
            if scat and scat == c_cat:
                units.append({
                    "key": "material",
                    "label": "物证类别与查访常购相符",
                    "value": 0.5 if shared_cat else 1.0,
                })
        if sid == culprit_id and f"alibi:{sid}" in act_set:
            crossed_alibi = (
                f"canvass:{sid}" in act_set
                or any(a in probe_actions for a in act_set)
            )
            false_alibi_blocked = kind in ("bells_alibi", "train_alibi") and not countered
            if crossed_alibi and not false_alibi_blocked:
                units.append({"key": "alibi", "label": "在场说法与查访/现场矛盾", "value": 1.0})
        if (kind == "tip" and countered and sid == culprit_id
                and "trace_tip" in act_set and f"canvass:{sid}" in act_set):
            units.append({"key": "tip", "label": "线报纸墨与查访相合", "value": 1.0})
        if (kind == "audit" and countered and sid == culprit_id
                and "audit_yamen" in act_set):
            units.append({"key": "audit", "label": "卷宗底档恢复后指向", "value": 1.0})
        tortured_here = any(
            (st.get("target_id") == sid)
            and (st.get("clue") or {}).get("is_torture")
            for st in (transcript or [])
        )
        independent_score = sum(float(u["value"]) for u in units)
        independent_units = sum(1 for u in units if u["key"] in ("material", "witness"))
        independent_units += sum(1 for u in units if u["key"] in ("alibi", "tip", "audit"))
        score = independent_score
        if tortured_here and independent_score >= 1.0:
            score = max(score, 2.0)
        details[sid] = {
            "suspect_id": sid,
            "score": round(min(score, 3.0), 2),
            "independent_score": round(independent_score, 2),
            "independent_units": independent_units,
            "units": units,
            "confession": tortured_here,
            "confession_only": bool(tortured_here and independent_score < 1.0),
            "tortured": tortured_here,
        }
    return details


def support_for_suspect(case_dict, action_ids, suspect_id):
    """计算指定嫌疑对象的独立实证支持度，返回明细字典（含 score/units/confession_only）。"""
    _validate_case(case_dict)
    valid = _validate_action_ids(case_dict, action_ids)
    avail = {a["id"]: a for a in _available_actions_for_case(case_dict)}
    transcript, _spent, te, _tort = _build_transcript(case_dict, valid, avail)
    details = _compute_support_details(case_dict, transcript, te, valid)
    return details.get(suspect_id) or {
        "suspect_id": suspect_id, "score": 0.0, "independent_score": 0.0,
        "independent_units": 0, "units": [], "confession": False,
        "confession_only": False, "tortured": False,
    }


def _reference_sentence_for(case_dict, subject, te=None):
    allowed = _allowed_verdict_tiers(case_dict)
    ref = case_dict.get("reference") or {}
    tier = ref.get("verdict_tier")
    if tier not in allowed:
        tier = None
    if tier is None:
        c = case_dict.get("case") or {}
        derived = "standard"
        if c.get("fatal") or c.get("crime_type") in ("murder", "terrorism") \
                or c.get("motive") == "political":
            derived = "harsh"
        elif c.get("nonviolent") and (subject or {}).get("class_key") == "lower_class":
            derived = "lenient"
        if derived not in allowed:
            derived = "standard" if "standard" in allowed else allowed[0]
        tier = derived
    raw_sev = ref.get("severity")
    try:
        sev = int(raw_sev)
    except (TypeError, ValueError):
        sev = None
    if tier == "capital":
        sev = 92
        band = [92, 92]
    else:
        lo, hi = JS._PENAL_TIER_BOUNDS[tier]
        if sev is None:
            sev = (lo + hi) // 2
        sev = max(lo, min(hi - 1, sev))
        band = [max(lo, sev - 12), min(hi - 1, sev + 12)]
    return {"tier": tier, "severity": sev, "band": band}


def _build_evaluation(case_dict, transcript, te, trick_out, valid_actions,
                      accused, verdict_raw, outcome, valid_reasons,
                      invalid_reasons, tortured_ids, support_details,
                      spent, max_days, variant, turmoil_band):
    culprit = _find_culprit(case_dict) or {}
    culprit_id = culprit.get("id")
    acc_id = accused.get("id") if isinstance(accused, dict) else None
    is_right = bool(acc_id and acc_id == culprit_id)
    sd = support_details.get(acc_id) if acc_id else None
    if not sd:
        sd = {
            "score": 0.0, "independent_score": 0.0, "independent_units": 0,
            "units": [], "confession": False, "confession_only": False,
            "tortured": False,
        }
    support_score = float(sd.get("score") or 0.0)
    ind_score = float(sd.get("independent_score") or 0.0)
    accused_tortured = bool(accused and acc_id in (tortured_ids or []))
    torture_used = bool(tortured_ids)
    solve_tier = outcome.get("solve_tier")
    guilty = solve_tier == "convicted"
    acquitted = solve_tier == "acquitted"
    unsolved = solve_tier == "unsolved"
    flags = []

    arrest_score = 25 if is_right else 0
    evidence_score = 0
    if accused:
        evidence_score = min(15, int(round(15.0 * min(1.0, support_score / 2.0))))
    trick_active = bool(te.get("active"))
    trick_countered = bool(te.get("countered")) if trick_active else True
    trick_score = 10 if (not trick_active or trick_countered) else 0

    if unsolved:
        verdict_score = 0
    elif is_right:
        if guilty:
            if support_score >= 2.0:
                verdict_score = 20
            else:
                verdict_score = 8
                flags.append("insufficient_evidence")
        else:
            verdict_score = 12 if support_score < 2.0 else 0
    else:
        if guilty:
            verdict_score = 0
            flags.append("wrongful_conviction")
        else:
            verdict_score = 12

    ref = _reference_sentence_for(case_dict, accused or culprit, te)
    sentence_score = 0
    if acquitted:
        sentence_score = 15
    elif guilty:
        vtier = outcome.get("verdict_tier") or "standard"
        sev = outcome.get("severity")
        if vtier == "capital":
            if ref["tier"] == "capital":
                sentence_score = 15
            elif ref["tier"] == "harsh":
                sentence_score = 8
            else:
                sentence_score = 4
        else:
            lo, hi = JS._PENAL_TIER_BOUNDS.get(vtier, (0, 100))
            try:
                sev_i = int(sev)
            except (TypeError, ValueError):
                sev_i = (lo + hi) // 2
            sev_i = max(lo, min(hi - 1, sev_i))
            if vtier == ref["tier"]:
                if ref["band"][0] <= sev_i <= ref["band"][1]:
                    sentence_score = 15
                elif abs(sev_i - int(ref["severity"])) <= 15:
                    sentence_score = 11
                else:
                    sentence_score = 7
            elif abs(_TIER_ORDER.get(vtier, 1) - _TIER_ORDER.get(ref["tier"], 1)) == 1:
                sentence_score = 8
            else:
                sentence_score = 3

    raw_reasons = []
    if accused and isinstance(verdict_raw, dict):
        rr = verdict_raw.get("reasons") or []
        if not isinstance(rr, (list, tuple)):
            rr = [rr]
        raw_reasons = [str(r).strip() for r in rr if str(r).strip()]
    if unsolved:
        reasons_score = 0
    elif raw_reasons:
        invalid_count = len(invalid_reasons or [])
        reasons_score = max(0, 5 - 3 * invalid_count)
        if not valid_reasons:
            reasons_score = min(reasons_score, 2)
    else:
        reasons_score = 3

    torture_entries_count = len(tortured_ids or [])
    conduct_score = 10 if not torture_used else max(0, 10 - 5 * torture_entries_count)

    if torture_used:
        flags.append("torture_used")
    if accused and not is_right and trick_active and not trick_countered:
        flags.append("trick_misled")
    if guilty and accused and "insufficient_evidence" not in flags:
        if support_score < 2.0:
            flags.append("insufficient_evidence")
    confession_only = bool(guilty and accused and accused_tortured and ind_score < 1.0)
    if confession_only and "insufficient_evidence" not in flags:
        flags.append("insufficient_evidence")

    breakdown = {
        "arrest": arrest_score,
        "evidence": evidence_score,
        "trick": trick_score,
        "verdict": verdict_score,
        "sentence": sentence_score,
        "reasons": reasons_score,
        "conduct": conduct_score,
    }
    score = sum(breakdown.values())
    if guilty and torture_used:
        score -= 10
    if "wrongful_conviction" in flags:
        score = min(score, 45)
    if confession_only:
        score = min(score, 40)
    if "insufficient_evidence" in flags:
        score = min(score, 69)
    if "torture_used" in flags:
        score = min(score, 84)
    score = max(0, min(100, int(round(score))))
    if score >= 85:
        grade = "甲"
    elif score >= 70:
        grade = "乙"
    elif score >= 55:
        grade = "丙"
    else:
        grade = "丁"
    if "wrongful_conviction" in flags:
        grade = "丁"
    return {
        "score": score,
        "grade": grade,
        "breakdown": breakdown,
        "flags": flags,
        "reference": ref,
        "best_grade": grade,
    }


# ---------------------------------------------------------------------------
# v2 法律上下文、会话落盘、公开投影与三节成文
# ---------------------------------------------------------------------------

_LAW_CTX_CACHE = {}
_LAW_CTX_LOCK = threading.Lock()


def _now_str():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _clean_nested(obj):
    if isinstance(obj, str):
        return _clean_public_text(obj)
    if isinstance(obj, dict):
        return {k: _clean_nested(v) for k, v in obj.items() if not str(k).startswith("_")}
    if isinstance(obj, list):
        return [_clean_nested(x) for x in obj]
    return obj


def _atomic_write_text(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp.{os.getpid()}.{threading.get_ident()}"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
        f.flush()
    os.replace(tmp, path)


def _atomic_write_json(path, obj):
    _atomic_write_text(path, json.dumps(obj, ensure_ascii=False, indent=2))


def build_law_context(snap, cfg=None, case_dict=None):
    """从 snapshot 纯字段构建侦审法律上下文（不读 melt、不调外部命令）。"""
    snap = snap or {}
    pol = (case_dict or {}).get("police") or {}
    active = [str(l) for l in (snap.get("active_laws") or []) if l]
    active_set = set(active)

    def _pick(pool):
        return next((l for l in (pool or ()) if l in active_set), "")

    policing = _pick(getattr(JS, "_POOL_POLICING_LAWS", ())) or pol.get("policing_law") or "law_local_police"
    internal = _pick(getattr(JS, "_POOL_INTERNAL_SECURITY_LAWS", ())) or pol.get("internal_law") or "law_no_home_affairs"
    bureaucracy = _pick(getattr(JS, "_POOL_BUREAUCRACY_LAWS", ())) or pol.get("bureaucracy_law") or ""
    free_speech = snap.get("free_speech_law") or _pick(getattr(JS, "_POOL_SPEECH_LAWS", ()))
    church_law = _pick(getattr(JS, "_POOL_CHURCH_STATE_LAWS", ()) or (
        "law_state_religion", "law_people_of_the_book", "law_freedom_of_conscience",
        "law_total_separation", "law_state_atheism",
    ))
    labour_law = _pick(getattr(JS, "_POOL_LABOUR_ASSOCIATIONS_LAWS", ()) or (
        "law_guild_system", "law_combination_acts", "law_right_to_associate",
        "law_corporatized_unions",
    ))
    citizenship_law = _pick(getattr(JS, "_POOL_CITIZENSHIP_LAWS", ()) or (
        "law_ethnostate", "law_national_supremacy", "law_racial_segregation",
        "law_cultural_exclusion", "law_multicultural",
    ))
    slavery_law = _pick(getattr(JS, "_POOL_SLAVERY_LAWS", ()) or (
        "law_slavery_banned", "law_debt_slavery", "law_slave_trade",
        "law_legacy_slavery", "law_colonial_slavery", "law_serfdom",
    ))
    army_law = _pick(getattr(JS, "_POOL_ARMY_MODEL_LAWS", ()) or (
        "law_peasant_levies", "law_professional_army", "law_national_militia",
        "law_mass_conscription",
    ))
    case_state_facts = {}
    csid = ((case_dict or {}).get("case") or {}).get("state_id")
    if csid is not None:
        raw_sf = (snap.get("state_facts") or {}).get(str(csid))
        if isinstance(raw_sf, dict):
            case_state_facts = copy.deepcopy(raw_sf)
    try:
        year_val = int(snap.get("year") or 0)
    except (TypeError, ValueError):
        year_val = 0

    inst = {}
    for k, v in (snap.get("institution_levels") or {}).items():
        try:
            inst[k] = int(v)
        except (TypeError, ValueError):
            continue

    try:
        literacy = float(str(snap.get("literacy") or "30").replace("%", "").strip())
    except (TypeError, ValueError):
        literacy = 30.0

    penal_laws = []
    for keys, _w in (getattr(JS, "_PENAL_FRAMEWORK_WEIGHTS", None) or ()):
        for lk in keys:
            if lk in active_set and lk not in penal_laws:
                penal_laws.append(lk)
    if not penal_laws:
        penal_laws = [lk for lk in active if lk in set(pol.get("penal_laws") or [])]

    law_zh_fn = getattr(journal, "law_zh", None)
    law_names_zh = {}
    for lk in list(active) + [lk for lk in penal_laws if lk not in active_set]:
        zh = ""
        if callable(law_zh_fn):
            try:
                zh = law_zh_fn(lk) or ""
            except Exception:
                zh = ""
        import crime_rooms as CR
        if not CR._valid_law_label_zh(zh, lk):
            zh = CR.police_law_fallback_zh(lk, "")
        if CR._valid_law_label_zh(zh, lk):
            law_names_zh[lk] = zh

    return {
        "version": 2,
        "year": year_val,
        "active_laws": active,
        "laws": list(active),
        "policing_law": policing,
        "internal_law": internal,
        "bureaucracy_law": bureaucracy,
        "free_speech_law": free_speech or "",
        "church_law": church_law,
        "labour_law": labour_law,
        "citizenship_law": citizenship_law,
        "slavery_law": slavery_law,
        "army_law": army_law,
        "case_state_facts": case_state_facts,
        "institution_levels": inst,
        "tech_keys": list(snap.get("tech_keys") or []),
        "state_decrees": copy.deepcopy(snap.get("state_decrees") or []),
        "literacy": literacy,
        "penal_laws": penal_laws,
        "law_names_zh": law_names_zh,
    }


def load_law_context(base_dir, year, case_dict=None, cfg=None):
    """读取当年 snapshot 构建 law_context（按文件 mtime 缓存）。"""
    snap_path = os.path.join(base_dir, "data", f"snapshot_{int(year)}.json")
    mtime = os.path.getmtime(snap_path) if os.path.isfile(snap_path) else 0
    key = (os.path.abspath(base_dir), int(year), mtime)
    with _LAW_CTX_LOCK:
        cached = _LAW_CTX_CACHE.get(key)
    if cached is not None:
        lc = copy.deepcopy(cached)
    elif os.path.isfile(snap_path):
        with open(snap_path, encoding="utf-8") as f:
            snap = json.load(f)
        lc = build_law_context(snap, cfg=cfg, case_dict=case_dict)
        with _LAW_CTX_LOCK:
            _LAW_CTX_CACHE[key] = copy.deepcopy(lc)
    else:
        pol = (case_dict or {}).get("police") or {}
        lc = {
            "version": 2, "active_laws": list((case_dict or {}).get("penal", {}).get("laws") or []),
            "policing_law": pol.get("policing_law") or "law_local_police",
            "internal_law": pol.get("internal_law") or "law_no_home_affairs",
            "institution_levels": {"institution_police": pol.get("police_level") or 0},
            "tech_keys": [], "state_decrees": [], "literacy": 30.0, "law_names_zh": {},
        }
    if case_dict:
        pol = case_dict.get("police") or {}
        lc["policing_law"] = lc.get("policing_law") or pol.get("policing_law")
        lc["internal_law"] = lc.get("internal_law") or pol.get("internal_law")
    return lc


def ensure_case_law_context(case_dict, base_dir=None, year=None, cfg=None):
    """给单案补齐 law_context 与 variant（不改动真凶与证据结构）。"""
    import crime_rooms as CR  # noqa: F401
    c = case_dict.setdefault("case", {})
    if c.get("variant") not in _TEMPLATE_SPECS:
        mapping = getattr(JS, "CRIME_TEMPLATE_BY_TYPE", {}) or {}
        variant = mapping.get(c.get("crime_type") or "", "scene_trace")
        c["variant"] = variant if variant in _TEMPLATE_SPECS else "scene_trace"
    ct_key = c.get("crime_type") or ""
    sub_key = c.get("subtype")
    if "has_corpse" not in c:
        fn_hc = getattr(JS, "_crime_has_corpse", None)
        c["has_corpse"] = bool(fn_hc(ct_key, sub_key)) if callable(fn_hc) else bool(c.get("fatal"))
    if "has_bodily_harm" not in c or "harm_level" not in c:
        fn_bh = getattr(JS, "_crime_has_bodily_harm", None)
        fn_hl = getattr(JS, "_crime_harm_level", None)
        if callable(fn_hl):
            hl = fn_hl(ct_key, sub_key)
        elif c.get("has_corpse"):
            hl = "corpse"
        elif ct_key in ("assault", "robbery", "piracy") or sub_key == "riot":
            hl = "injury"
        else:
            hl = "none"
        c["harm_level"] = hl
        c["has_bodily_harm"] = bool(fn_bh(ct_key, sub_key)) if callable(fn_bh) else (hl != "none")
    lc = case_dict.get("law_context")
    if not isinstance(lc, dict) or not lc.get("active_laws") or "institution_levels" not in lc:
        fresh = None
        if base_dir and year is not None:
            fresh = load_law_context(base_dir, year, case_dict=case_dict, cfg=cfg)
        elif isinstance(case_dict.get("_snapshot"), dict):
            fresh = build_law_context(case_dict["_snapshot"], cfg=cfg, case_dict=case_dict)
        if fresh is None:
            pol = case_dict.get("police") or {}
            fresh = {
                "version": 2,
                "active_laws": list((case_dict.get("penal") or {}).get("laws") or []),
                "policing_law": pol.get("policing_law") or "law_local_police",
                "internal_law": pol.get("internal_law") or "law_no_home_affairs",
                "institution_levels": {"institution_police": pol.get("police_level") or 0},
                "tech_keys": [], "state_decrees": [], "literacy": 30.0, "law_names_zh": {},
            }
        for k, v in (lc or {}).items():
            if v not in (None, "", [], {}):
                fresh[k] = v
        case_dict["law_context"] = fresh
    case_dict.pop("_snapshot", None)
    return case_dict


# ---------------------------------------------------------------------------
# 会话落盘与公开投影
# ---------------------------------------------------------------------------

def _safe_case_token(case_id):
    tok = re.sub(r"[^0-9A-Za-z_\-一-鿿]", "_", str(case_id or ""))
    return tok or "case"


def _session_path(base_dir, year, case_id):
    return os.path.join(base_dir, "data", f"crime_session_{int(year)}_{_safe_case_token(case_id)}.json")


def _clean_victim_brief(victim, vname):
    import crime_rooms as CR
    raw = str((victim or {}).get("role_body") or (victim or {}).get("text_body") or "").strip()
    if vname and raw.startswith(f"{vname}，"):
        raw = raw[len(vname) + 1:]
    if raw:
        seg = re.split(r"[，,。；;]", raw)[0].strip()
        if seg and len(seg) <= 20 and not re.search(r"[A-Za-z]", seg):
            return CR._canonical_role_label(seg)
    return CR.short_role_zh(victim, name=vname, default="本地居民")


def _replace_law_keys_in_text(text, law_names_zh=None):
    import crime_rooms as CR
    s = str(text or "")
    if "law_" not in s:
        return s
    return re.sub(
        r"law_[a-z0-9_]+",
        lambda m: CR.law_label_zh(m.group(0), law_names_zh, default="现行相关法令"),
        s,
    )


def _normalize_session_roles_in_memory(sess):
    import crime_rooms as CR
    st = sess.get("state") or {}
    case_dict = sess.get("case_dict") or {}
    suspects = (case_dict.get("people") or {}).get("suspects") or []
    for w in st.get("witnesses") or []:
        short = CR.short_role_zh(w, default="街坊")
        w["role_zh"] = short
        w["job_zh"] = short
    court = st.get("court")
    if isinstance(court, dict):
        acc_id = st.get("arrest_id") or court.get("arrest_id")
        acc = next((x for x in suspects if x.get("id") == acc_id), None) or {"role_zh": court.get("defendant_role_zh")}
        court["defendant_role_zh"] = CR.short_role_zh(acc, name=court.get("defendant_name"), default="在押被告")
    if st.get("investigation_turns"):
        st["investigation_turns"] = [
            CR.clean_role_text_for_turn(t, st.get("witnesses"), suspects)
            for t in st.get("investigation_turns") or []
        ]


def load_crime_session(base_dir, year, case_id):
    path = _session_path(base_dir, year, case_id)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            obj = json.load(f)
        if (isinstance(obj, dict) and obj.get("version") == 2
                and int(obj.get("year") or 0) == int(year)
                and obj.get("case_id") == case_id and isinstance(obj.get("state"), dict)):
            _normalize_session_roles_in_memory(obj)
            return obj
    except Exception:
        pass
    return None


def save_crime_session(base_dir, year, sess):
    sess["updated_at"] = _now_str()
    path = _session_path(base_dir, year, sess["case_id"])
    _atomic_write_json(path, sess)
    return path


def create_crime_session(case_dict, law_context, base_dir, year, folder, cfg=None):
    import crime_rooms as CR
    cfg = cfg or {}
    ensure_case_law_context(case_dict, base_dir=base_dir, year=year, cfg=cfg)
    law_context = copy.deepcopy(law_context or case_dict.get("law_context") or {})
    st = CR.init_recon_state(case_dict, law_context, cfg)
    now = _now_str()
    return {
        "version": 2,
        "session_id": uuid.uuid4().hex[:20],
        "year": int(year),
        "folder": folder,
        "case_id": case_dict.get("case_id"),
        "created_at": now,
        "updated_at": now,
        "state": st,
        "case_dict": copy.deepcopy(case_dict),
        "law_context": law_context,
        "llm_cache": {},
        "processed_requests": [],
        "result": None,
        "article_md": "",
    }


def remember_request(sess, turn_request_id):
    rid = str(turn_request_id or "").strip()
    if not rid:
        return
    lst = sess.setdefault("processed_requests", [])
    if rid not in lst:
        lst.append(rid)
    sess["processed_requests"] = lst[-64:]


def is_duplicate_request(sess, turn_request_id):
    rid = str(turn_request_id or "").strip()
    return bool(rid) and rid in (sess.get("processed_requests") or [])


def _public_outcome_v2(outcome, reveal=True):
    if not isinstance(outcome, dict):
        return None
    out = _clean_nested(outcome)
    if not reveal:
        for k in ("culprit_id", "culprit_name", "trick", "sentence", "final_sentence",
                  "final_sentence_note", "verdict_line"):
            out.pop(k, None)
    return out


def _public_record_v2(rec, reveal=False):
    if not isinstance(rec, dict):
        return rec
    out = {}
    for k in ("version", "case_id", "title", "crime_zh", "created_at",
              "attempts", "best_grade", "public_brief"):
        if k in rec:
            out[k] = copy.deepcopy(rec[k])
    out["outcome"] = _public_outcome_v2(rec.get("outcome"), reveal=reveal)
    pl = rec.get("play_log")
    if isinstance(pl, dict):
        out["play_log"] = _clean_nested(pl)
    if rec.get("article_md") and reveal:
        out["article_md"] = rec["article_md"]
    return out


def public_record(rec):
    return _public_record_v2(rec, reveal=True)


def publicize_records(records):
    if not isinstance(records, dict):
        return {}
    return {cid: public_record(rec) for cid, rec in records.items() if isinstance(rec, dict) and rec.get("version") == 2}


def public_session(sess, cfg=None):
    import crime_rooms as CR
    import crime_trial as CT
    cfg = cfg or {}
    st = sess.get("state") or {}
    case_dict = sess.get("case_dict") or {}
    lc = sess.get("law_context") or case_dict.get("law_context") or {}
    phase = st.get("phase") or "recon"
    recon_pub = CR.public_recon_state(st, case_dict, lc, cfg)
    court_pub = CT.public_court_state(st, case_dict, lc, cfg) if st.get("court") else None
    out_pub = _public_outcome_v2(st.get("outcome"), reveal=True) if phase == "verdict" else None
    result_pub = None
    if isinstance(sess.get("result"), dict):
        result_pub = public_record(sess["result"])
        result_pub["article_md"] = sess.get("article_md") or sess["result"].get("article_md") or ""
        result_pub["outcome"] = out_pub or _public_outcome_v2(sess["result"].get("outcome"), reveal=True)
    return {
        "version": 2,
        "session_id": sess.get("session_id"),
        "year": sess.get("year"),
        "case_id": sess.get("case_id"),
        "seq": int(st.get("seq") or 0),
        "phase": phase,
        "created_at": sess.get("created_at"),
        "updated_at": sess.get("updated_at"),
        "public_case": compile_case(case_dict, cfg=cfg),
        "recon": recon_pub,
        "court": court_pub,
        "verdict": CT.verdict_status(st, cfg) if st.get("court") else None,
        "outcome": out_pub,
        "result": result_pub,
    }


# ---------------------------------------------------------------------------
# 三节成文：侦讯笔录 + 法庭记录 + 案件影响
# ---------------------------------------------------------------------------

def _pub_recon_turn(t):
    keys = ("seq", "room_id", "room_zh", "action_id", "action_zh", "target_id", "target_name",
            "speaker_name", "speaker_role_zh", "player_said", "mood", "program_note",
            "eids_gained", "ap_cost", "fallback", "ts")
    out = {k: copy.deepcopy(t[k]) for k in keys if k in t}
    out["replies"] = [
        {"speaker_name": r.get("speaker_name") or "当事人", "text": str(r.get("text") or "")}
        for r in (t.get("replies") or []) if isinstance(r, dict)
    ]
    return _clean_nested(out)


def build_play_log_v2(state, outcome):
    import crime_rooms as CR  # noqa: F401
    c = state.get("court") or {}
    court_turns = []
    for t in c.get("court_turns") or []:
        court_turns.append({
            "round_no": t.get("turn_no"),
            "action_id": t.get("action_id") or "",
            "action_zh": t.get("action_zh") or "",
            "player_said": _clean_public_text(str(t.get("player_said") or "")),
            "utterances": [
                {"role": r.get("speaker_role") or "clerk",
                 "speaker_name": r.get("speaker_name") or "",
                 "text": _clean_public_text(str(r.get("text") or ""))}
                for r in (t.get("replies") or []) if isinstance(r, dict)
            ],
            "proof_after": t.get("proof_after"),
            "program_note": _clean_public_text(str(t.get("program_note") or "")),
            "fallback": bool(t.get("fallback")),
        })
    arrest_id = state.get("arrest_id")
    return {
        "investigation_turns": [_pub_recon_turn(t) for t in (state.get("investigation_turns") or [])],
        "court_turns": court_turns,
        "room_moves": _clean_nested(state.get("room_moves") or []),
        "ap_spent": state.get("ap_spent") or 0,
        "ap_max": state.get("max_ap") or 0,
        "court_rounds_used": c.get("turns_done") or 0,
        "arrest": {
            "id": None if arrest_id in (None, "", "unsolved") else arrest_id,
            "name": state.get("arrested_name") or "",
        },
        "riders": list(outcome.get("riders") or []),
    }


def _case_display_title(case_dict):
    c = case_dict.get("case") or {}
    place = str(c.get("place") or c.get("state_zh") or "本地").strip() or "本地"
    crime = str(c.get("crime_zh") or "刑案").strip() or "刑案"
    title = f"{place}{crime}"
    if not title.endswith("案"):
        title += "案"
    return title


def _format_transcript_question(player_said, action_zh=""):
    """清洗笔录中的提问行，去除与小标题重复的行动名称前缀。"""
    s = _clean_public_text(str(player_said or "")).strip()
    if not s:
        return "（当堂例行查问）"
    act = _clean_public_text(str(action_zh or "")).strip()
    if act:
        # 例：「（请茶叙话，对象：彭文澜） 威吓问道：…」→「（对象：彭文澜）威吓问道：…」
        s = re.sub(rf"^（{re.escape(act)}，([^）]+)）\s*", r"（\1）", s)
        s = re.sub(rf"^（{re.escape(act)}）\s*", "", s)
    return s.strip() or "（当堂例行查问）"


def render_dossier_head_and_logs(case_dict, state, outcome, cfg=None):
    """纯程序拼装篇名、小引、侦讯笔录与法庭记录（零 LLM，绝不倒填未呈堂线索）。"""
    title = _case_display_title(case_dict)
    c = case_dict.get("case") or {}
    place = c.get("place") or c.get("state_zh") or "本地"
    scene = c.get("scene") or "街巷"
    season_time = JS._crime_season_time_phrase(c.get("season"), c.get("time"))
    pol = case_dict.get("police") or {}
    lc = case_dict.get("law_context") or {}
    import crime_rooms as CR
    policing_zh = CR.law_label_zh(
        pol.get("policing_law_zh") or pol.get("policing_law") or lc.get("policing_law"),
        lc.get("law_names_zh"), default="地方警务",
    )
    intro = (
        f"{place}{scene}发生一起{_clean_public_text(str(c.get('crime_zh') or '刑案'))}"
        f"{('，时逢' + season_time) if season_time else ''}。 "
        f"差役按现行警政（{_clean_public_text(policing_zh)}）查访缉拿，"
        "以下为本次侦讯与过堂实录整理成的刊录，照录当时问答与堂谕，不作事后增补。"
    ).replace("。  ", "。").replace("。 ", "。")

    recon_lines = []
    import crime_rooms as _CR_t
    turns = [
        _CR_t.clean_role_text_for_turn(t, state.get("witnesses"), (case_dict.get("people") or {}).get("suspects"))
        for t in (state.get("investigation_turns") or [])
    ]
    if turns:
        last_room = turns[0].get("room_id") or "room_scene"
        recon_lines.append(f"初至{turns[0].get('room_zh') or '案发现场'}。")
    else:
        last_room = "room_scene"
        recon_lines.append("侦查方未外出查访，凭原有卷宗直接移送或收束。")
    for i, t in enumerate(turns, 1):
        rid = t.get("room_id")
        if rid and rid != last_room:
            recon_lines.append(f"*（移步至{t.get('room_zh') or '下一处'}）*")
            last_room = rid
        act_zh = _clean_public_text(str(t.get("action_zh") or ""))
        q_txt = _format_transcript_question(t.get("player_said"), act_zh)
        block = [
            f"**第{i}询 · {_clean_public_text(str(t.get('room_zh') or ''))} · {act_zh}**",
            f"**问（办案官）**：{q_txt}",
        ]
        for r in (t.get("replies") or []):
            if isinstance(r, dict) and r.get("text"):
                spk = _clean_public_text(str(r.get("speaker_name") or "答话人"))
                block.append(f"**答（{spk}）**：{_clean_public_text(str(r['text']))}")
        note = str(t.get("program_note") or "").strip()
        if note:
            block.append(f"*笔录附记：{_clean_public_text(note)}*")
        recon_lines.append("  \n".join(block))
    evs = state.get("evidence_list") or []
    lawful_cnt = sum(1 for e in evs if e.get("lawful", True))
    recon_lines.append(f"侦讯终结：共录问答 {len(turns)} 段，换房查访 {len(state.get('room_moves') or [])} 次，耗费行动点 {state.get('ap_spent') or 0}/{state.get('max_ap') or 0}；在卷证物 {len(evs)} 件（手续齐备 {lawful_cnt} 件）。")

    c = state.get("court") or {}
    court_lines = []
    if c:
        defendant = c.get("defendant_name") or "（未指定被告）"
        oc_mode = c.get("open_court") or "按堂规审理"
        court_lines.append(
            f"被告：{_clean_public_text(str(defendant))}；主审幕友与讼师分列两班；审理方式：{_clean_public_text(str(oc_mode))}；堂次共 {c.get('turns_done') or 0} 轮。"
        )
        for t in c.get("court_turns") or []:
            act_zh = _clean_public_text(str(t.get("action_zh") or ""))
            block = [
                f"**第{t.get('turn_no') or '?'}轮 · {act_zh}**",
                f"**主审**：{_clean_public_text(str(t.get('player_said') or ''))}",
            ]
            for r in (t.get("replies") or []):
                if isinstance(r, dict) and r.get("text"):
                    spk = _clean_public_text(str(r.get("speaker_name") or "堂上人"))
                    block.append(f"**答（{spk}）**：{_clean_public_text(str(r['text']))}")
            note = str(t.get("program_note") or "").strip()
            if note:
                block.append(f"*堂录附记：{_clean_public_text(note)}*")
            court_lines.append("  \n".join(block))
    else:
        court_lines.append("本案未经开堂质证，侦查阶段即行收束。")

    court_lines.append(f"**堂谕判词**\n\n{_clean_public_text(str(outcome.get('verdict_line') or outcome.get('sentence') or '悬案收束。'))}")
    if outcome.get("reason_text"):
        court_lines.append(f"堂上援引：{_clean_public_text(str(outcome['reason_text']))}。")
    if outcome.get("final_sentence_note"):
        court_lines.append(_clean_public_text(str(outcome["final_sentence_note"])))

    md = (
        f"## 增刊·{title}\n\n"
        f"{intro}\n\n"
        f"### 侦讯笔录\n\n" + "\n\n".join(recon_lines) + "\n\n"
        f"### 法庭记录\n\n" + "\n\n".join(court_lines)
    )
    return title, _clean_public_text(_replace_law_keys_in_text(md, lc.get("law_names_zh")))


def _build_impact_facts(case_dict, state, outcome):
    c = case_dict.get("case") or {}
    imp = case_dict.get("impact") or {}
    pol = case_dict.get("police") or {}
    lc = case_dict.get("law_context") or {}
    import crime_rooms as CR
    cc = state.get("court") or {}
    inv = state.get("investigation_turns") or []
    action_ids = [str(t.get("action_id") or "") for t in inv]
    full_sent = outcome.get("final_sentence") or outcome.get("declared_sentence") or outcome.get("sentence")
    return {
        "case": {
            "title": _case_display_title(case_dict),
            "crime_zh": c.get("crime_zh") or "刑案",
            "place": c.get("place") or "",
            "state_zh": c.get("state_zh") or "",
            "scene": c.get("scene") or "",
            "season": c.get("season") or "",
            "time": c.get("time") or "",
            "victim_name": ((case_dict.get("people") or {}).get("victim") or {}).get("name") or "",
        },
        "police": {
            "policing_law": CR.law_label_zh(pol.get("policing_law_zh") or pol.get("policing_law") or lc.get("policing_law"), lc.get("law_names_zh"), default="地方警务"),
            "internal_law": CR.law_label_zh(pol.get("internal_law_zh") or pol.get("internal_law") or lc.get("internal_law"), lc.get("law_names_zh"), default="现行相关法令"),
            "torture_allowed": bool(pol.get("torture_allowed")),
        },
        "recon": {
            "ap_spent": state.get("ap_spent") or 0,
            "ap_max": state.get("max_ap") or 0,
            "turns": len(inv),
            "rooms_visited": len({t.get("room_id") for t in inv if t.get("room_id")}),
            "torture_count": int(state.get("torture_count") or 0),
            "suppression_used": "bar_mobilize_suppression" in action_ids,
            "force_entry_used": "scene_force_entry" in action_ids,
        },
        "trial": {
            "arrested_name": cc.get("defendant_name") or "",
            "turns_used": int(cc.get("turns_done") or 0),
            "open_court": cc.get("open_court") or "",
            "proof": outcome.get("proof") or 0,
            "proof_lawful": outcome.get("proof_lawful") or 0,
        },
        "verdict": {
            "solve_tier": outcome.get("solve_tier") or "",
            "guilty": bool(outcome.get("guilty")),
            "accused_name": outcome.get("accused_name") or "",
            "culprit_name": outcome.get("culprit_name") or "",
            "sentence": _clean_public_text(str(full_sent or "")),
            "sentence_mode": outcome.get("sentence_mode") or "structured",
            "sentence_deviation": outcome.get("sentence_deviation") or "",
            "effective_severity": outcome.get("severity") or 0,
            "sentence_note": _clean_public_text(str(outcome.get("final_sentence_note") or "")),
            "reasons": list(outcome.get("verdict_reasons") or []),
            "riders": list(outcome.get("riders") or []),
        },
        "society": {
            "state_line": _clean_public_text(str(imp.get("state_line") or ""))[:260],
            "nat_line": _clean_public_text(str(imp.get("nat_line") or ""))[:260],
            "slogan_line": _clean_public_text(str(imp.get("slogan_line") or ""))[:200],
            "turmoil_band": imp.get("turmoil_band") or 0,
        },
    }


# ---------------------------------------------------------------------------
# 杂志标记块与 v2 游玩记录
# ---------------------------------------------------------------------------

def _records_path(base_dir, year):
    return os.path.join(base_dir, "data", f"crime_game_{int(year)}.json")


def _read_raw_records_file(base_dir, year):
    path = _records_path(base_dir, year)
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            obj = json.load(f)
        if isinstance(obj, dict) and isinstance(obj.get("records"), dict):
            return obj["records"]
    except Exception:
        pass
    return {}


def load_game_records(base_dir, year):
    """读取某年游玩记录：仅返回 v2 记录（v1 与旧容器一律忽略）。"""
    path = _records_path(base_dir, year)
    try:
        with open(path, encoding="utf-8") as f:
            obj = json.load(f)
    except Exception:
        return {}
    if not isinstance(obj, dict) or obj.get("version") != 2 or not isinstance(obj.get("records"), dict):
        return {}
    raw = obj["records"]
    return {cid: r for cid, r in raw.items() if isinstance(r, dict) and r.get("version") == 2}


def save_game_records(base_dir, year, records_map):
    """按 case_id 合并 v2 记录并原子写入（保留磁盘已有其他 case_id 的 v2 记录）。"""
    path = _records_path(base_dir, year)
    merged = {cid: r for cid, r in _read_raw_records_file(base_dir, year).items()
              if isinstance(r, dict) and r.get("version") == 2}
    for cid, rec in (records_map or {}).items():
        if isinstance(rec, dict) and rec.get("version") == 2:
            merged[cid] = rec
    payload = {"version": 2, "year": int(year), "records": merged}
    _atomic_write_json(path, payload)
    return path


def _block_pattern(case_id):
    cid_esc = re.escape(str(case_id))
    return re.compile(
        rf"(?:\n\n---\n\n)?<!--\s*crime_game:begin\s+id={cid_esc}\b[^>]*-->"
        rf".*?<!--\s*crime_game:end\s+id={cid_esc}\s*-->",
        re.DOTALL,
    )


def upsert_magazine_appendix(mag_path, year, case_id, article_md):
    """把三节成稿按 case_id 标记块追加或覆写到杂志末尾（保证同案至多 1 个标记块）。"""
    if not os.path.isfile(mag_path):
        raise FileNotFoundError(f"未找到当年杂志文件: {mag_path}")
    with open(mag_path, encoding="utf-8") as f:
        orig = f.read()
    wrapped = (
        f"<!-- crime_game:begin id={case_id} year={year} -->\n"
        f"{str(article_md).strip()}\n"
        f"<!-- crime_game:end id={case_id} -->"
    )
    pat = _block_pattern(case_id)
    matches = list(pat.finditer(orig))
    if matches:
        pieces = []
        prev = 0
        for i, m in enumerate(matches):
            pieces.append(orig[prev:m.start()])
            if i == 0:
                pieces.append("\n\n---\n\n" + wrapped)
            prev = m.end()
        pieces.append(orig[prev:])
        updated = "".join(pieces)
    else:
        updated = orig.rstrip() + "\n\n---\n\n" + wrapped + "\n"
    _atomic_write_text(mag_path, updated.rstrip() + "\n")
    return mag_path


def remove_magazine_appendix(mag_path, case_id):
    """从杂志文件删除指定 case_id 的全部标记块。"""
    if not os.path.isfile(mag_path):
        return False
    with open(mag_path, encoding="utf-8") as f:
        orig = f.read()
    pat = _block_pattern(case_id)
    if not pat.search(orig):
        return False
    updated = pat.sub(lambda _m: "", orig).rstrip() + "\n"
    _atomic_write_text(mag_path, updated)
    return True


_GRADE_ORDER = {"丁": 0, "丙": 1, "乙": 2, "甲": 3}


def finalize_crime_session(sess, base_dir, folder, cfg=None, rebuild_html=True):
    """落印入志：三节拼装（前两节 0 LLM）+ 恰一次契约 C 影响生成 + 杂志块与记录落盘。"""
    import crime_llm as CL
    cfg = cfg or {}
    st = sess.get("state") or {}
    case_dict = sess.get("case_dict") or {}
    outcome = st.get("outcome")
    if st.get("phase") != "verdict" or not isinstance(outcome, dict):
        raise ValueError("须先完成落槌宣判再落印入志")

    year = int(sess.get("year"))
    case_id = sess.get("case_id")
    title, prefix_md = render_dossier_head_and_logs(case_dict, st, outcome, cfg=cfg)
    facts = _build_impact_facts(case_dict, st, outcome)
    imp_out = CL.generate_case_impact(facts, cfg=cfg)
    impact_text = str(imp_out.get("impact_text") or "").strip()
    if len(impact_text.split("\n\n")) != 3:
        impact_text = CL.build_fallback_impact(facts)
        imp_out = dict(imp_out, impact_text=impact_text, fallback=True)

    article_md = f"{prefix_md}\n\n### 案件影响\n\n{impact_text.strip()}\n"
    article_md = _clean_public_text(_replace_law_keys_in_text(article_md, (case_dict.get("law_context") or {}).get("law_names_zh")))

    warnings = []
    mag_path = os.path.join(base_dir, "杂志", f"杂志_{year}.md")
    try:
        upsert_magazine_appendix(mag_path, year, case_id, article_md)
    except Exception as e:
        warnings.append(f"杂志标记块写入未完成：{e}")

    old_rec = load_game_records(base_dir, year).get(case_id) or {}
    attempts = int(old_rec.get("attempts") or 0) + 1
    ev = outcome.get("evaluation") or {}
    new_grade = ev.get("grade") or ""
    old_best = old_rec.get("best_grade") or ""
    best = new_grade if _GRADE_ORDER.get(new_grade, -1) >= _GRADE_ORDER.get(old_best, -1) else (old_best or new_grade)

    pl = build_play_log_v2(st, outcome)
    brief_lines = [
        f"侦讯 {len(st.get('investigation_turns') or [])} 次问答（行动点 {pl['ap_spent']}/{pl['ap_max']}），"
        f"过堂 {pl['court_rounds_used']} 轮。",
        f"结局：{outcome.get('solve_tier') or ''}；{_clean_public_text(str(outcome.get('declared_sentence') or ''))}",
    ]
    rec = {
        "version": 2,
        "case_id": case_id,
        "title": f"增刊·{title}",
        "crime_zh": (case_dict.get("case") or {}).get("crime_zh") or "",
        "created_at": _now_str(),
        "attempts": attempts,
        "best_grade": best,
        "public_brief": "\n".join(brief_lines),
        "outcome": _clean_nested(outcome),
        "play_log": pl,
        "article_md": article_md,
        "impact_fallback": bool(imp_out.get("fallback")),
    }
    save_game_records(base_dir, year, {case_id: rec})

    article_html = ""
    render_warning = ""
    try:
        import htmlview
        article_html = htmlview.md_to_html(article_md)
    except Exception as e:
        render_warning = f"成稿已写入杂志与记录，页面预览渲染失败：{e}"
        warnings.append(render_warning)

    if rebuild_html:
        try:
            import htmlview
            jdir = cfg.get("journal_dir") or os.path.dirname(base_dir)
            htmlview.rebuild_session(jdir, folder)
        except Exception as e:
            warnings.append(f"阅读页重建失败：{e}")

    sess["result"] = rec
    sess["article_md"] = article_md
    save_crime_session(base_dir, year, sess)

    out = {
        "record": public_record(rec),
        "records": publicize_records(load_game_records(base_dir, year)),
        "article_md": article_md,
        "article_html": article_html,
        "full_record": rec,
    }
    if warnings:
        out["warning"] = "；".join(warnings)
        out["render_warning"] = render_warning or warnings[0]
    return out


def reset_crime_session_and_article(base_dir, folder, year, case_id, cfg=None, rebuild_html=True):
    """重置某案：移除杂志块、游玩记录与会话文件，可选重建阅读页。"""
    mag_path = os.path.join(base_dir, "杂志", f"杂志_{int(year)}.md")
    removed_md = remove_magazine_appendix(mag_path, case_id)
    raw = {cid: r for cid, r in _read_raw_records_file(base_dir, year).items()
           if isinstance(r, dict) and r.get("version") == 2}
    removed_rec = case_id in raw
    if removed_rec:
        raw.pop(case_id, None)
        _atomic_write_json(_records_path(base_dir, year), {"version": 2, "year": int(year), "records": raw})
    sess_path = _session_path(base_dir, year, case_id)
    removed_sess = False
    if os.path.isfile(sess_path):
        try:
            os.remove(sess_path)
            removed_sess = True
        except OSError:
            pass
    if rebuild_html and (removed_md or removed_rec):
        try:
            import htmlview
            jdir = (cfg or {}).get("journal_dir") or os.path.dirname(base_dir)
            htmlview.rebuild_session(jdir, folder)
        except Exception:
            pass
    return bool(removed_md or removed_rec or removed_sess)
