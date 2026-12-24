#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""罪案与法网 · 互动侦审小游戏纯函数引擎与落盘层 (crime_game.py)
==============================================================
职责：
1. `compile_bundle(bundle)` — 将构建期落盘的 `data/crime_case_<年>.json`（多案池）
   编译为阅读页前端可离线游玩的结构化数据（六模板、统一行动菜单、公开线索变体、
   量刑菜单与评分规则；不含真凶标记/提示词）；
2. `adjudicate(case_dict, actions, arrest_id, verdict)` — 服务端重放两幕行动与裁决，
   逐步生成 v2 transcript、组合反制诡计、证据门槛与评分 `evaluation`，保持既有
   `solve_tier` 五种结局语义；
3. `render_sections(case_dict, outcome, trick, play_log, accused_id)` — 复用
   `journal_save` 共享纯函数拼装 5 板块素材，并把同一份玩家实录注入所有板块；
4. `generate_crime_article(folder, year, payload, cfg)` — 调 `magazine.generate_appendix_article`
   生成单篇 5 板块特稿，按 `case_id` 标记块追加（或覆写）到 `杂志_<年>.md` 末尾，
   写入 v2 游玩记录并重建阅读页。
"""

import base64
import copy
import datetime
import hashlib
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
        "riders": ["没收赃物", "补缴关税"],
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


def _load_crime_template_map():
    m = getattr(JS, "CRIME_TEMPLATE_BY_TYPE", None)
    if isinstance(m, dict) and m:
        return m
    return {
        "murder": "homicide", "assault": "homicide", "lynching": "homicide",
        "arson": "scene_trace", "grave_robbery": "scene_trace",
        "theft": "scene_trace", "famine_theft": "scene_trace",
        "counterfeiting": "document", "forgery": "document",
        "marriage_fraud": "document", "embezzlement": "document",
        "piracy": "port_trade", "robbery": "port_trade",
        "smuggling": "port_trade", "desertion": "port_trade",
        "terrorism": "political", "heresy": "political",
        "kidnapping": "ransom", "blackmail": "ransom",
    }


def _load_crime_template_labels():
    m = getattr(JS, "CRIME_TEMPLATE_LABELS", None)
    if isinstance(m, dict) and m:
        return m
    return {k: v["label"] for k, v in _TEMPLATE_SPECS.items()}


def _case_variant(case_dict):
    c = case_dict.get("case") or {}
    explicit = str(c.get("variant") or "").strip()
    if explicit in _TEMPLATE_SPECS:
        return explicit
    if c.get("crime_type") == "terrorism" and c.get("subtype") == "political_kidnapping":
        return "ransom"
    tmap = _load_crime_template_map()
    v = tmap.get(c.get("crime_type"))
    return v if v in _TEMPLATE_SPECS else "scene_trace"


def _variant_label(variant):
    labels = _load_crime_template_labels()
    if labels.get(variant):
        return labels[variant]
    return _TEMPLATE_SPECS.get(variant, {}).get("label", "现场痕迹")


def _template_data(case_dict):
    td = (case_dict.get("case") or {}).get("template_data")
    return td if isinstance(td, dict) else {}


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
    eligible = (c.get("crime_type") in ("murder", "terrorism")
                or (political and outlawed))
    if death_ok and eligible:
        tiers.append("capital")
    return tiers


def _clean_motive_text(case_dict):
    c = case_dict.get("case") or {}
    text = str(c.get("motive_text") or "")
    text = _PROMPT_LEAK_RE.sub("", text)
    text = text.replace("本期罪案特稿：", "")
    # 去掉旧卷宗里偶发的空半句占位，保持材料可读
    text = re.sub(r"政治动机：[^。]*。；?", "", text)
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


def _trick_is_countered(trick, actions, culprit_id, has_forensics):
    """兼容旧调用：按旧签名推断反制状态（新引擎内部走 `_trick_eval`）。"""
    if not trick:
        return True
    kind = _trick_kind(trick.get("key"))
    acts = set(actions or [])
    if kind == "evidence":
        return ("forensics" in acts) if has_forensics else ("re_inspect" in acts)
    if kind == "audit":
        return "audit_yamen" in acts
    if kind == "tip":
        return "trace_tip" in acts
    if kind == "disguise":
        return "interview_witness" in acts and f"canvass:{culprit_id}" in acts
    if kind == "bells_alibi":
        return f"alibi:{culprit_id}" in acts and f"canvass:{culprit_id}" in acts
    if kind == "train_alibi":
        return f"alibi:{culprit_id}" in acts and "check_railway" in acts
    if kind == "silence_witness":
        day = 0
        for a in (actions or []):
            if a == "protect_witness":
                return day < 2
            if a != "inspect_scene":
                day += 1
        return False
    return (("forensics" in acts) if has_forensics else ("re_inspect" in acts)) \
        or (f"canvass:{culprit_id}" in acts and f"alibi:{culprit_id}" in acts)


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
            parts.append(f"装束像{_job_group(job)}行当")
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
            f"案发于{c.get('season', '')}{c.get('time', '')}，"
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


def _action_clue(case_dict, action_id, trick_countered=False, prefix_actions=None):
    """兼容旧接口：返回带旧字段名的单步观察。"""
    obs = _observation(case_dict, action_id, prefix_actions=prefix_actions)
    if not obs:
        return None
    out = {
        "title": obs["title"], "text": obs["text"], "tag": obs["tag"],
        "status": obs["status"], "summary": obs["summary"],
        "target": obs["_points_to"], "strength": obs["_strength"],
        "counters_trick": obs["_counters_trick"],
        "misleading": obs["_misleading"],
    }
    if obs["_is_torture"]:
        out["is_torture"] = True
    return out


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
    when = (str(c.get("season") or "") + str(c.get("time") or "")).strip()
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
    when = f"{c.get('season') or ''}{c.get('time') or ''}".strip()
    row1 = f"{place}·{scene}" + (f"（{when}）" if when else "")
    crime_zh = c.get("crime_zh") or "刑案"
    row2 = f"{crime_zh}｜{_variant_label(variant)}｜{spec.get('focus') or ''}"
    vname = victim.get("name") or "受害者"
    vbrief = victim.get("role_body") or victim.get("text_body") or "身份见卷宗"
    row3 = f"{vname}：{vbrief}"
    if variant == "homicide":
        if c.get("has_corpse", True):
            row4 = "现场见有遗体，需查明死因与凶器类别。"
        else:
            row4 = "现场未见遗体，需查明案发经过与相关痕迹。"
    elif variant == "scene_trace":
        trace = td.get("trace_kind") or td.get("loot_desc") or c.get("crime_zh") or "翻动痕迹"
        row4 = f"现场痕迹：{trace}；需追查痕迹来源与赃物去向。"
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
        row4 = f"赎金：{amt}；时限：{days}日内；联络：{chan}。"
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


def _validate_riders(case_dict, verdict_raw, variant):
    spec = _TEMPLATE_SPECS.get(variant, _TEMPLATE_SPECS["scene_trace"])
    allowed = list(spec.get("riders") or [])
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


def compile_case(case_dict):
    """编译单桩卷宗为前端离线游玩 JSON（公开信息 + 规则参数 + 混淆真相块）。"""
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
    culprit = _find_culprit(case_dict) or {}
    culprit_id = culprit.get("id")

    max_days = _compute_max_days(case_dict)
    deadline_days = _deadline_days(case_dict)
    actions = _available_actions_for_case(case_dict)
    base_te = _trick_eval(case_dict, [])
    base_te = dict(base_te)
    base_te["countered"] = False if base_te.get("active") else True

    clue_map = {}
    for a in actions:
        aid = a["id"]
        variants = {}
        for vkey, fc, fx in (
            ("default", False, False),
            ("countered", True, False),
            ("crossed", False, True),
            ("crossed_countered", True, True),
        ):
            obs = _observation(
                case_dict, aid, prefix_actions=[aid], te=base_te,
                force_countered=fc, force_crossed=fx,
            )
            pub = _public_clue(obs)
            variants[vkey] = {"text": pub.get("text", ""), "status": pub.get("status", "")}
            if vkey == "default":
                default_pub = pub
        if default_pub:
            clue_map[aid] = {
                "title": default_pub["title"],
                "tag": default_pub["tag"],
                "status": default_pub["status"],
                "text": default_pub["text"],
                "summary": default_pub["summary"],
                "variants": variants,
            }

    tiers, sentencing_menu = _build_sentencing_menu(case_dict)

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
            "defense": "「案发时小人一直在本地，街坊铺主皆可作证，请青天大老爷明察。」",
        })

    partner_id = _find_partner_id(case_dict)
    frame_decoy_id = _find_frame_decoy_id(case_dict)
    reference_by_suspect = {}
    allowed_tiers = _allowed_verdict_tiers(case_dict)
    for s in _find_suspects(case_dict):
        ref = _reference_sentence_for(case_dict, s, base_te)
        reference_by_suspect[s["id"]] = {
            "tier": ref["tier"],
            "severity": ref["severity"],
            "band": list(ref["band"]),
            "tier_zh": _TIER_ZH.get(ref["tier"], ref["tier"]),
        }

    truth_obj = {
        "culprit_id": culprit_id,
        "culprit_name": culprit.get("name"),
        "motive_text": _clean_motive_text(case_dict),
        "trick_key": base_te.get("key"),
        "trick_name": base_te.get("name"),
        "trick_kind": base_te.get("kind"),
        "trick_active": bool(base_te.get("active")),
        "partner_id": partner_id,
        "frame_decoy_id": frame_decoy_id,
        "deadline_days": deadline_days,
        "max_days": max_days,
        "variant": variant,
        "variant_label": _variant_label(variant),
        "reference_by_suspect": reference_by_suspect,
        "conditions": {
            "political": _political(case_dict),
            "turmoil_band": int(imp.get("turmoil_band") or 0),
            "allowed_tiers": allowed_tiers,
            "lower_class_ids": [s["id"] for s in _find_suspects(case_dict)
                                if s.get("class_key") == "lower_class"],
            "upper_class_ids": [s["id"] for s in _find_suspects(case_dict)
                                if s.get("class_key") == "upper_class"],
            "variant": variant,
        },
    }
    truth_b64 = base64.b64encode(
        json.dumps(truth_obj, ensure_ascii=False).encode("utf-8")
    ).decode("ascii")

    goods_categories = dict(_GOODS_CATEGORY_MAP)
    job_groups = dict(_JOB_GROUP_MAP)
    all_people = _find_suspects(case_dict) + [victim, witness]
    for p in all_people:
        if not isinstance(p, dict):
            continue
        for key in ("good_name", "evidence"):
            val = p.get(key)
            if val:
                goods_categories[str(val)] = _goods_category_name(val) or str(val)
        job = p.get("job_zh")
        if job:
            job_groups[str(job)] = _job_group(job)

    action_groups = []
    for gid in _GROUP_ORDER:
        ids = [a["id"] for a in actions if a.get("group_id") == gid]
        if ids:
            action_groups.append({
                "id": gid, "label": _GROUP_LABELS[gid], "actions": ids,
            })
    clue_tags = []
    for a in actions:
        tag = (clue_map.get(a["id"]) or {}).get("tag")
        if tag and tag not in clue_tags:
            clue_tags.append(tag)

    deadline = None
    if deadline_days > 0:
        deadline = {"days": deadline_days, "label": f"赎金时限 {deadline_days} 日"}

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

    reason_tags = _compile_reason_tags(case_dict, variant)

    return {
        "case_id": case_dict["case_id"],
        "variant": variant,
        "variant_label": _variant_label(variant),
        "summary": {
            "crime_zh": c.get("crime_zh") or "刑案",
            "crime_type": c.get("crime_type") or "",
            "fatal": bool(c.get("fatal")),
            "place": c.get("place") or "",
            "scene": c.get("scene") or "",
            "bzh": c.get("bzh") or "",
            "season": c.get("season") or "",
            "time": c.get("time") or "",
            "public_brief": _public_brief_text(case_dict),
            "victim_name": victim.get("name") or "受害者",
            "victim_brief": victim.get("role_body") or victim.get("text_body") or "",
            "witness_name": witness.get("name") or "证人",
            "ransom_line": c.get("ransom_line") or td.get("ransom_amount") or "",
            "political": _political(case_dict),
            "variant": variant,
            "variant_label": _variant_label(variant),
            "difficulty": c.get("difficulty") or "",
        },
        "max_days": max_days,
        "ui": {
            "variant": variant,
            "variant_label": _variant_label(variant),
            "accent": spec.get("accent") or "earth",
            "focus": spec.get("focus") or "",
            "brief_rows": _brief_rows(case_dict, variant),
            "action_groups": action_groups,
            "judge_panel": [
                {"id": f"rider_{i}", "label": f"裁量事项 {i}", "options": list(spec.get("riders") or [])}
                for i in range(1) if spec.get("riders")
            ],
            "riders": list(spec.get("riders") or []),
            "deadline": deadline,
            "clue_tags": clue_tags,
        },
        "police": {
            "police_lv_zh": pol.get("police_lv_zh") or "",
            "police_card": pol.get("police_card") or "",
            "home_card": pol.get("home_card") or "",
            "bureaucracy_card": pol.get("bureaucracy_card") or "",
            "forensics": _has_forensics(case_dict),
            "has_railway": _has_railway(case_dict),
            "torture_allowed": _torture_allowed(case_dict),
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
        "public_facts": {
            "scene_phys": ev.get("scene_phys") or "",
            "forensics": _has_forensics(case_dict),
            "has_railway": _has_railway(case_dict),
            "torture_allowed": _torture_allowed(case_dict),
            "policing_law": pol.get("policing_law") or "",
            "police_level": pol.get("police_level") or 0,
            "internal_law": pol.get("internal_law") or "",
            "deadline_days": deadline_days,
            "max_days": max_days,
            "has_corpse": bool(c.get("has_corpse", c.get("fatal"))),
            "nonviolent": bool(c.get("nonviolent")),
            "riders": list(spec.get("riders") or []),
            "goods_categories": goods_categories,
            "job_groups": job_groups,
            "template_data": public_td,
        },
        "observation_templates": {
            "canvass": {"red_herring_pool": list(_RED_HERRING_POOL)},
            "alibi": {"verified_with": ["canvass", "forensics", "interview_witness"]},
            "trick_public": {
                "has_anonymous_letter": bool(base_te.get("active") and base_te.get("kind") == "tip"),
                "has_first_witness": bool(base_te.get("has_first_witness")),
                "kind": base_te.get("kind") if base_te.get("active") else "none",
            },
        },
        "grading_rubric": {
            "thresholds": {"甲": 85, "乙": 70, "丙": 55, "丁": 0},
            "weights": {
                "arrest": 25, "evidence": 15, "trick": 10, "verdict": 20,
                "sentence": 15, "reasons": 5, "conduct": 10,
            },
            "caps": {
                "wrongful_conviction": 45,
                "confession_only": 40,
                "insufficient_evidence": 69,
                "torture_used": 84,
            },
        },
        "truth_b64": truth_b64,
    }


def compile_bundle(bundle):
    """编译某年多案卷宗包为前端内嵌对象。"""
    if not bundle or not bundle.get("cases"):
        return None
    return {
        "version": bundle.get("version") or 1,
        "year": bundle.get("year"),
        "player": bundle.get("player"),
        "cases": [compile_case(c) for c in bundle["cases"]],
    }


# ---------------------------------------------------------------------------
# 服务端确定性重放、证据门槛与评分
# ---------------------------------------------------------------------------

class SupportScore(float):
    """数值型支持度，同时可当作明细字典读取，便于外部检查。"""

    def __new__(cls, value, detail):
        obj = float.__new__(cls, value)
        obj.detail = detail
        return obj

    @property
    def score(self):
        return float(self)

    @property
    def units(self):
        return self.detail.get("units") or []

    def __getitem__(self, key):
        if key == "score":
            return float(self)
        return self.detail[key]

    def get(self, key, default=None):
        if key == "score":
            return float(self)
        return self.detail.get(key, default)

    def keys(self):
        return set(self.detail.keys()) | {"score"}

    def __contains__(self, key):
        return key in self.detail or key == "score"


class _SupportScore(SupportScore):
    pass


def _extract_action_ids(actions):
    out = []
    for item in (actions or []):
        if isinstance(item, str):
            out.append(item)
        elif isinstance(item, dict):
            aid = item.get("action_id") or item.get("id")
            if isinstance(aid, str):
                out.append(aid)
    return out


def _normalize_action_payload(actions):
    """接受 v1 字符串数组或 v2 对象数组；只取 action_id 序列并做结构校验。"""
    out = []
    if actions is None:
        return out
    if not isinstance(actions, (list, tuple)):
        raise ValueError("侦办行动列表格式无效")
    for idx, item in enumerate(actions, 1):
        if isinstance(item, str):
            aid = item.strip()
            if not aid:
                raise ValueError("侦办行动 id 为空")
            out.append(aid)
            continue
        if not isinstance(item, dict):
            raise ValueError("侦办行动条目格式无效")
        seq = item.get("seq")
        if seq is not None:
            try:
                seq_i = int(seq)
            except (TypeError, ValueError):
                raise ValueError("侦办行动序号无效")
            if seq_i != idx:
                raise ValueError("侦办行动序号须自 1 起连续递增")
        aid = item.get("action_id") or item.get("id")
        if not isinstance(aid, str) or not aid.strip():
            raise ValueError("侦办行动缺少 action_id")
        aid = aid.strip()
        if ":" in aid:
            embedded = aid.split(":", 1)[1]
            if item.get("target_id") is not None and str(item.get("target_id")) != embedded:
                raise ValueError(f"侦办行动目标不一致: {aid}")
        elif item.get("target_id") is not None:
            raise ValueError(f"该行动不含目标对象: {aid}")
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
    strength_sum = 0
    tortured_ids = []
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
            "summary": obs["summary"],
            "text": obs["text"],
            "strength": obs["_strength"],
            "points_to": obs["_points_to"],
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
        strength_sum += int(obs["_strength"] or 0)
        if obs["_is_torture"] and tid:
            tortured_ids.append(tid)
    final_te = _trick_eval(case_dict, valid_actions)
    return steps, spent, final_te, tortured_ids, strength_sum


def replay_actions(case_dict, actions):
    """按顺序重放行动，返回逐步 transcript 与最终诡计状态。"""
    actions_list = _normalize_action_payload(actions)
    avail = {a["id"]: a for a in _available_actions_for_case(case_dict)}
    valid = []
    spent = 0
    max_days = _compute_max_days(case_dict)
    seen = set()
    for aid in actions_list:
        if aid not in avail:
            raise ValueError(f"本案不支持该侦办行动: {aid}")
        if aid in seen:
            raise ValueError(f"重复执行侦办行动: {aid}")
        cost = int(avail[aid]["cost"])
        if spent + cost > max_days:
            raise ValueError(f"差役日超限（最多 {max_days} 日）")
        spent += cost
        seen.add(aid)
        valid.append(aid)
    steps, _spent, te, _tort, _sum = _build_transcript(case_dict, valid, avail)
    trick_out = _make_trick_out(te) if te.get("active") else None
    return {
        "transcript": steps,
        "steps": steps,
        "spent_days": _spent,
        "max_days": max_days,
        "remaining_days": max_days - _spent,
        "trick": trick_out,
        "trick_state": te,
    }


def resolve_observation(case_dict, action_id, action_set=None):
    """按动作前缀求当前线索的公开视图（前端/测试共用）。"""
    if action_set is None:
        prefix = [action_id]
    else:
        prefix = list(action_set)
        if action_id not in prefix:
            prefix.append(action_id)
    obs = _observation(case_dict, action_id, prefix_actions=prefix)
    return _public_clue(obs) if obs else None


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
    if cg == "普通行当" and not (scul and ccul) and not (scls and ccls):
        return True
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


def support_for_suspect(case_dict, actions=None, suspect_id=None,
                        transcript=None, te=None):
    """返回指定嫌疑对象的支持度（数值型，带明细属性）。"""
    if isinstance(actions, str) and isinstance(suspect_id, (list, tuple)):
        actions, suspect_id = suspect_id, actions
    actions_list = _extract_action_ids(actions or [])
    if transcript is None:
        avail = {a["id"]: a for a in _available_actions_for_case(case_dict)}
        valid = [a for a in actions_list if a in avail]
        transcript, _spent, te2, _tort, _sum = _build_transcript(case_dict, valid, avail)
        if te is None:
            te = te2
    if te is None:
        te = _trick_eval(case_dict, actions_list)
    details = _compute_support_details(case_dict, transcript, te, actions_list)
    d = details.get(suspect_id)
    if not d:
        d = {
            "suspect_id": suspect_id, "score": 0.0, "independent_score": 0.0,
            "independent_units": 0, "units": [], "confession": False,
            "confession_only": False, "tortured": False,
        }
    return _SupportScore(d["score"], d)


def _reference_sentence_for(case_dict, subject, te=None):
    allowed = _allowed_verdict_tiers(case_dict)
    ref = case_dict.get("engine_ref") or {}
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


def adjudicate(case_dict, actions, arrest_id, verdict):
    """服务端重放并校验玩家两幕操作，返回 (outcome, trick_out, play_log, accused_id)。"""
    actions_list = _normalize_action_payload(actions)
    avail = {a["id"]: a for a in _available_actions_for_case(case_dict)}
    max_days = _compute_max_days(case_dict)
    variant = _case_variant(case_dict)
    deadline_days = _deadline_days(case_dict)

    seen = set()
    spent = 0
    valid_actions = []
    for aid in actions_list:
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
    culprit_id = culprit.get("id") if culprit else None
    culprit_name = culprit.get("name") if culprit else None
    trick_raw = case_dict.get("trick")
    steps, _spent, te, tortured_ids, clue_strength = _build_transcript(
        case_dict, valid_actions, avail
    )
    trick_out = _make_trick_out(te) if te.get("active") else None
    support_details = _compute_support_details(case_dict, steps, te, valid_actions)
    solve_score = max(0.0, min(100.0, float(clue_strength)))

    verdict = verdict if isinstance(verdict, dict) else {}
    if arrest_id is not None and not isinstance(arrest_id, str):
        raise ValueError("无效的缉拿对象")
    accused = _find_suspect(case_dict, arrest_id) if arrest_id else None
    if arrest_id and not accused:
        raise ValueError(f"无效的缉拿对象: {arrest_id}")
    if accused is not None and "guilty" in verdict and not isinstance(verdict.get("guilty"), bool):
        raise ValueError("裁决 guilty 须为布尔值")

    penal = case_dict.get("penal") or {}
    c_obj = case_dict.get("case") or {}
    victim_min = ((case_dict.get("people") or {}).get("victim") or {}).get("pop_min") or {}
    imp = case_dict.get("impact") or {}
    political = _political(case_dict)
    turmoil_band = imp.get("turmoil_band")
    try:
        turmoil_band = int(turmoil_band or 0)
    except (TypeError, ValueError):
        turmoil_band = 0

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
        "template_id": variant,
        "variant": variant,
        "riders": [],
        "deadline_missed": bool(variant == "ransom" and spent > deadline_days),
        "rescued": bool(variant == "ransom" and spent <= deadline_days),
    }
    if trick_out:
        outcome["trick"] = trick_out

    valid_riders = _validate_riders(case_dict, verdict, variant) if accused is not None else []
    outcome["riders"] = valid_riders

    valid_reasons = []
    invalid_reasons = []
    custom_reason = None
    inv_parts = []
    trial_parts = []
    accused_id = None

    action_labels = [avail[a]["label"] for a in valid_actions]
    if action_labels:
        inv_parts.append("侦办期间先后执行了" + "、".join(action_labels)
                         + f"（共耗{spent}个差役日）")
    else:
        inv_parts.append("侦办人手未及深入勘查")
    if te.get("active"):
        if te.get("countered"):
            inv_parts.append(f"识破了嫌疑人「{te.get('name')}」之计")
        else:
            inv_parts.append(f"嫌疑人「{te.get('name')}」之计得逞")
    if valid_riders:
        outcome["riders"] = valid_riders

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
            + ("（后查明实非真凶）" if not is_right else "")
            + ("（侦办中曾对其动刑取供）" if used_torture else "")
        )
        guilty = bool(verdict.get("guilty"))
        reason_str = ""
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
                sev = int(sev_raw) if isinstance(sev_raw, (int, float)) \
                    else (lo + hi) // 2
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
            support_score = float((support_details.get(accused_id) or {}).get("score") or 0.0)
            valid_reasons, invalid_reasons = _validate_reasons(
                case_dict, accused, verdict, True, vtier,
                support_score, variant,
            )
            reason_str = "、".join(valid_reasons)
            outcome["solve_tier"] = "convicted"
            outcome["verdict_tier"] = vtier
            outcome["severity"] = sev
            outcome["sentence"] = sentence
            if not is_right:
                outcome["miscarriage"] = "wrongful"
                outcome["culprit_name"] = culprit_name
            if reason_str:
                custom_reason = (
                    f"依据现行刑法框架，主审官审酌{reason_str}，{_TIER_ZH[vtier]}。"
                )
            trial_parts.append(
                f"主审官当庭审理{accused['name']}一案，裁定有罪，{sentence.rstrip('。')}"
                + (f"（判词侧重：{reason_str}）" if reason_str else "")
            )
            if not is_right and culprit:
                trial_parts.append(
                    f"后经复查始知真凶实系{culprit.get('name')}，原判系错判，冤情昭雪"
                )
        else:
            valid_reasons, invalid_reasons = _validate_reasons(
                case_dict, accused, verdict, False, None, 0.0, variant,
            )
            reason_str = "、".join(valid_reasons)
            outcome["solve_tier"] = "acquitted"
            outcome["verdict_tier"] = "acquitted"
            if not is_right:
                outcome["miscarriage"] = "framed"
                outcome["culprit_name"] = culprit_name
                outcome["verdict_summary"] = (
                    f"无罪开释（蒙冤被诬，真凶{outcome['culprit_name'] or '身份未明'}仍在逃）"
                )
            else:
                outcome["verdict_summary"] = "无罪开释（证据不足或贵势庇护）"
            if reason_str:
                custom_reason = (
                    f"依据现行刑法框架，主审官审酌{reason_str}，宣告无罪开释。"
                )
            trial_parts.append(
                f"主审官当庭审理{accused['name']}一案，裁定无罪开释"
                + (f"（理由：{reason_str}）" if reason_str else "")
            )
            if not is_right and culprit:
                trial_parts.append(
                    f"{accused['name']}实系无辜蒙冤，真凶{culprit.get('name')}仍逍遥法外"
                )

    outcome["verdict_reasons"] = list(valid_reasons)
    if custom_reason:
        outcome["verdict_reason"] = custom_reason
    evaluation = _build_evaluation(
        case_dict, steps, te, trick_out, valid_actions, accused, verdict,
        outcome, valid_reasons, invalid_reasons, tortured_ids,
        support_details, spent, max_days, variant, turmoil_band,
    )
    outcome["evaluation"] = evaluation
    acc_support = float((support_details.get(accused_id) or {}).get("score") or 0.0) \
        if accused_id else 0.0
    outcome["evidence_sufficient"] = bool(accused_id and acc_support >= 2.0)

    # 结构化判决（供 transcript/模型材料复用）
    if accused is None:
        verdict_obj = {
            "guilty": False, "tier": None, "tier_zh": "",
            "severity": None, "reasons": [], "sentence": None,
            "outcome": "unsolved", "miscarriage": None,
            "wrongful": False, "framed": False, "real_culprit_name": None,
        }
    elif outcome["solve_tier"] == "convicted":
        verdict_obj = {
            "guilty": True,
            "tier": outcome.get("verdict_tier"),
            "tier_zh": _TIER_ZH.get(outcome.get("verdict_tier"), ""),
            "severity": outcome.get("severity"),
            "reasons": list(valid_reasons),
            "sentence": outcome.get("sentence"),
            "outcome": "convicted",
            "miscarriage": outcome.get("miscarriage"),
            "wrongful": outcome.get("miscarriage") == "wrongful",
            "framed": False,
            "real_culprit_name": outcome.get("culprit_name"),
        }
    else:
        verdict_obj = {
            "guilty": False, "tier": "acquitted", "tier_zh": "无罪开释",
            "severity": None, "reasons": list(valid_reasons), "sentence": None,
            "outcome": "acquitted",
            "miscarriage": outcome.get("miscarriage"),
            "wrongful": False,
            "framed": outcome.get("miscarriage") == "framed",
            "real_culprit_name": outcome.get("culprit_name"),
        }

    torture_entries = []
    for st in steps:
        cl = st.get("clue") or {}
        if cl.get("is_torture"):
            tid = st.get("target_id")
            actual = bool(tid and tid == culprit_id)
            torture_entries.append({
                "seq": st.get("seq"),
                "target_id": tid,
                "target_name": st.get("target_name"),
                "actual_culprit": actual,
                "false_confession": not actual,
                "confession_text": cl.get("text") or "",
            })

    if accused is None:
        arrest_obj = {
            "id": None, "name": None, "role": None,
            "actual_culprit_id": culprit_id,
            "actual_culprit_name": culprit_name,
            "innocent": False, "was_misled": False, "tortured": False,
        }
    else:
        inn = not bool(accused.get("is_culprit"))
        arrest_obj = {
            "id": accused_id,
            "name": accused.get("name"),
            "role": "嫌疑对象",
            "actual_culprit_id": culprit_id,
            "actual_culprit_name": culprit_name,
            "innocent": inn,
            "was_misled": inn,
            "tortured": accused_id in tortured_ids,
        }

    trick_log = None
    if trick_out:
        trick_log = {
            "key": trick_out.get("key"),
            "name": trick_out.get("name"),
            "success": trick_out.get("success"),
            "countered": trick_out.get("countered"),
            "countered_by": list(trick_out.get("countered_by") or []),
            "failed_step": trick_out.get("failed_step"),
        }

    play_log = {
        "version": 2,
        "case_id": case_dict.get("case_id"),
        "transcript": steps,
        "trick": trick_log,
        "torture": {"used": bool(torture_entries), "entries": torture_entries},
        "arrest": arrest_obj,
        "verdict": verdict_obj,
        "riders": list(valid_riders),
        "spent_days": spent,
        "max_days": max_days,
        "remaining_days": max_days - spent,
        "investigation_summary": "；".join(inv_parts) + "。",
        "trial_summary": "；".join(trial_parts) + "。",
        "custom_reason": custom_reason,
        "actions": list(valid_actions),
    }
    return outcome, trick_out, play_log, accused_id


def evaluate_case(case_dict, actions=None, arrest_id=None, verdict=None,
                  outcome=None, play_log=None, trick=None):
    """纯函数入口：返回评分与等级；可传动作组合或已有 outcome。"""
    if isinstance(outcome, dict) and isinstance(outcome.get("evaluation"), dict):
        return copy.deepcopy(outcome["evaluation"])
    if play_log is not None and actions is None:
        pl = play_log
        if isinstance(pl, dict) and "play_log" in pl:
            rec = pl
            pl = rec.get("play_log") or {}
            outcome = outcome or rec.get("outcome")
            verdict = verdict or rec.get("verdict")
            if arrest_id is None:
                arrest_id = rec.get("arrest_id")
        if isinstance(pl, dict):
            actions = pl.get("actions") or _extract_action_ids(pl.get("transcript") or [])
            if verdict is None and isinstance(pl.get("verdict"), dict):
                verdict = {
                    "guilty": pl["verdict"].get("guilty"),
                    "tier": pl["verdict"].get("tier"),
                    "severity": pl["verdict"].get("severity"),
                    "reasons": pl["verdict"].get("reasons") or [],
                    "riders": pl.get("riders") or [],
                }
            if arrest_id is None and isinstance(pl.get("arrest"), dict):
                arrest_id = pl["arrest"].get("id")
    if actions is not None:
        oc, _trick, _pl, _aid = adjudicate(case_dict, actions, arrest_id, verdict or {})
        return copy.deepcopy(oc["evaluation"])
    if isinstance(outcome, dict) and isinstance(outcome.get("evaluation"), dict):
        return copy.deepcopy(outcome["evaluation"])
    raise ValueError("evaluate_case 需要 actions 或带 evaluation 的 outcome")


# ---------------------------------------------------------------------------
# play_log 兼容、公开/模型双视图
# ---------------------------------------------------------------------------

def _legacy_action_label(action_id):
    if action_id == "inspect_scene":
        return "勘验现场"
    if action_id == "forensics":
        return "物证化验"
    if action_id == "re_inspect":
        return "二次细勘"
    if action_id == "interview_witness":
        return "询问证人"
    if action_id == "protect_witness":
        return "保护并复核第一目击者"
    if action_id == "audit_yamen":
        return "核查衙门卷宗底档"
    if action_id == "trace_tip":
        return "追查线报纸墨来源"
    if action_id == "check_railway":
        return "查车站班次"
    if action_id.startswith("canvass:"):
        return f"查访 {action_id.split(':', 1)[1]}"
    if action_id.startswith("alibi:"):
        return f"核查 {action_id.split(':', 1)[1]} 在场证明"
    if action_id.startswith("torture:"):
        return f"刑讯 {action_id.split(':', 1)[1]}"
    ex = _TEMPLATE_EXTRA_BY_ID.get(action_id)
    return ex.get("label") if ex else action_id


def normalize_play_log(play_log, case_dict=None, outcome=None, verdict=None,
                       arrest_id=None):
    """把旧记录 play_log 升级/补齐为 v2；v2 直接返回，不修改磁盘数据。"""
    if not isinstance(play_log, dict):
        return play_log
    # 允许直接传整条记录
    if "play_log" in play_log and "case_id" in play_log and "transcript" not in play_log:
        rec = play_log
        inner = rec.get("play_log") if isinstance(rec.get("play_log"), dict) else {}
        if outcome is None:
            outcome = rec.get("outcome")
        if verdict is None:
            verdict = rec.get("verdict")
        if arrest_id is None:
            arrest_id = rec.get("arrest_id")
        play_log = inner
    if not play_log:
        return play_log
    if play_log.get("version") == 2 and isinstance(play_log.get("transcript"), list):
        return play_log

    legacy = copy.deepcopy(play_log)
    actions = _extract_action_ids(legacy.get("actions") or [])
    outcome = outcome if isinstance(outcome, dict) else {}
    verdict = verdict if isinstance(verdict, dict) else {}

    culprit = _find_culprit(case_dict) if case_dict else None
    culprit_id = culprit.get("id") if culprit else None
    culprit_name = culprit.get("name") if culprit else None
    cid = (case_dict or {}).get("case_id") or legacy.get("case_id")
    variant = _case_variant(case_dict) if case_dict else "scene_trace"

    steps = []
    spent_calc = 0
    tortured_ids = []
    if case_dict:
        avail = {a["id"]: a for a in _available_actions_for_case(case_dict)}
        valid = [a for a in actions if a in avail]
        steps, spent_calc, te, tortured_ids, _strength = _build_transcript(
            case_dict, valid, avail
        )
        for st in steps:
            st.setdefault("target_id", None)
        valid_actions = valid
    else:
        max_fallback = int(legacy.get("max_days") or 0)
        for i, aid in enumerate(actions, 1):
            is_torture = aid.startswith("torture:")
            tid = aid.split(":", 1)[1] if ":" in aid and aid.split(":", 1)[0] in (
                "canvass", "alibi", "torture") else None
            tname = tid
            trole = "嫌疑对象" if tid else None
            if aid == "interview_witness":
                trole = "证人"
            elif aid == "inspect_scene":
                trole = "现场"
            clue_text = legacy.get("investigation_summary") or ""
            steps.append({
                "seq": i, "day_before": spent_calc,
                "day_cost": 0 if aid == "inspect_scene" else 1,
                "day_after": spent_calc + (0 if aid == "inspect_scene" else 1),
                "action_id": aid, "action": _legacy_action_label(aid),
                "group": "", "group_id": "",
                "target_id": tid, "target_name": tname, "target_role": trole,
                "clue": {
                    "title": _legacy_action_label(aid), "tag": "",
                    "status": "待印证", "summary": clue_text, "text": clue_text,
                    "strength": 0, "points_to": tid if is_torture else None,
                    "counters_trick": False, "misleading": False,
                },
            })
            if is_torture and tid:
                tortured_ids.append(tid)
                steps[-1]["clue"].update({
                    "is_torture": True, "confession": True,
                    "false_confession": bool(culprit_id and tid != culprit_id),
                })
            if aid == "inspect_scene":
                spent_calc += 0
            else:
                spent_calc += 1
        valid_actions = actions
        te = _trick_eval({}, actions)

    spent = legacy.get("spent_days")
    if not isinstance(spent, (int, float)):
        spent = spent_calc
    spent = int(spent)
    max_days = legacy.get("max_days")
    if not isinstance(max_days, (int, float)):
        max_days = _compute_max_days(case_dict) if case_dict else max(spent, 1)
    max_days = int(max_days)

    trick_raw = outcome.get("trick") if isinstance(outcome.get("trick"), dict) else legacy.get("trick")
    trick_log = None
    if isinstance(trick_raw, dict) and (trick_raw.get("key") or trick_raw.get("name")):
        success = trick_raw.get("success")
        countered = trick_raw.get("countered")
        if countered is None:
            countered = not bool(success)
        contradicted_by = trick_raw.get("countered_by")
        failed_step = trick_raw.get("failed_step")
        if not isinstance(contradicted_by, list):
            contradicted_by = []
            if case_dict and not bool(success):
                te_full = _trick_eval(case_dict, valid_actions)
                contradicted_by = list(te_full.get("countered_by") or [])
                if failed_step is None:
                    failed_step = te_full.get("failed_step")
        trick_log = {
            "key": trick_raw.get("key"),
            "name": trick_raw.get("name"),
            "success": bool(success) if success is not None else (not bool(countered)),
            "countered": bool(countered),
            "countered_by": contradicted_by,
            "failed_step": failed_step,
        }

    torture_entries = []
    for st in steps:
        cl = st.get("clue") or {}
        if cl.get("is_torture"):
            tid = st.get("target_id")
            actual = bool(culprit_id and tid == culprit_id) if culprit_id else False
            false_conf = (tid != culprit_id) if culprit_id else False
            torture_entries.append({
                "seq": st.get("seq"), "target_id": tid,
                "target_name": st.get("target_name"),
                "actual_culprit": actual,
                "false_confession": false_conf,
                "confession_text": cl.get("text") or "",
            })

    accused_id = arrest_id
    if accused_id is None and isinstance(legacy.get("arrest"), dict):
        accused_id = legacy["arrest"].get("id")
    accused = _find_suspect(case_dict, accused_id) if (case_dict and accused_id) else None
    innocent = bool(accused_id and culprit_id and accused_id != culprit_id)
    if accused is not None and culprit_id:
        innocent = accused_id != culprit_id
    actual_id = culprit_id
    actual_name = culprit_name
    if not actual_id and isinstance(outcome, dict):
        actual_id = outcome.get("actual_culprit_id")
    if not actual_name and isinstance(outcome, dict) and outcome.get("miscarriage"):
        actual_name = outcome.get("culprit_name")
    arrest_obj = {
        "id": accused_id,
        "name": (accused.get("name") if accused else None),
        "role": "嫌疑对象" if accused_id else None,
        "actual_culprit_id": actual_id,
        "actual_culprit_name": actual_name,
        "innocent": bool(innocent),
        "was_misled": bool(innocent),
        "tortured": bool(accused_id and accused_id in tortured_ids),
    }
    if arrest_obj["name"] is None and accused_id:
        arrest_obj["name"] = _legacy_action_label(f"canvass:{accused_id}").split(" ", 1)[-1] \
            if case_dict is None else accused_id

    solve_tier = outcome.get("solve_tier") or (
        "unsolved" if not accused_id else ("convicted" if verdict.get("guilty") else "acquitted")
    )
    misc = outcome.get("miscarriage")
    if accused_id is None:
        verdict_obj = {
            "guilty": False, "tier": None, "tier_zh": "",
            "severity": None, "reasons": list(verdict.get("reasons") or []),
            "sentence": None, "outcome": "unsolved", "miscarriage": None,
            "wrongful": False, "framed": False, "real_culprit_name": None,
        }
    elif solve_tier == "convicted":
        vtier = outcome.get("verdict_tier") or verdict.get("tier") or "standard"
        verdict_obj = {
            "guilty": True, "tier": vtier, "tier_zh": _TIER_ZH.get(vtier, ""),
            "severity": outcome.get("severity", verdict.get("severity")),
            "reasons": list(verdict.get("reasons") or outcome.get("verdict_reasons") or []),
            "sentence": outcome.get("sentence"),
            "outcome": "convicted", "miscarriage": misc,
            "wrongful": misc == "wrongful", "framed": False,
            "real_culprit_name": outcome.get("culprit_name"),
        }
    else:
        verdict_obj = {
            "guilty": False, "tier": "acquitted", "tier_zh": "无罪开释",
            "severity": None,
            "reasons": list(verdict.get("reasons") or outcome.get("verdict_reasons") or []),
            "sentence": None, "outcome": "acquitted", "miscarriage": misc,
            "wrongful": False, "framed": misc == "framed",
            "real_culprit_name": outcome.get("culprit_name"),
        }

    out = dict(legacy)
    out.update({
        "version": 2,
        "case_id": cid,
        "transcript": steps,
        "trick": trick_log,
        "torture": {"used": bool(torture_entries), "entries": torture_entries},
        "arrest": arrest_obj,
        "verdict": verdict_obj,
        "riders": list(legacy.get("riders") or outcome.get("riders") or []),
        "spent_days": spent,
        "max_days": max_days,
        "remaining_days": max(0, max_days - spent),
        "actions": list(valid_actions),
        "legacy_reconstructed": True,
        "variant": variant,
    })
    for key in ("investigation_summary", "trial_summary", "custom_reason"):
        if not out.get(key):
            out[key] = legacy.get(key) or ""
    return out


def _verdict_line_from_outcome(outcome, accused_name=None):
    if not outcome:
        return ""
    if outcome.get("solve_tier") == "convicted":
        sent = outcome.get("sentence") or "判处刑罚。"
        if outcome.get("miscarriage") == "wrongful":
            return f"判决：{sent}（后查真凶另有其人：{outcome.get('culprit_name') or '身份未明'}，原判系错判，冤情昭雪）"
        return f"判决：{sent}"
    if outcome.get("solve_tier") == "acquitted":
        if outcome.get("miscarriage") == "framed":
            return (f"判决：无罪开释（犯罪嫌疑人实系无辜蒙冤——真凶另有其人："
                    f"{outcome.get('culprit_name') or '身份未明'}，仍逍遥法外）。")
        return "判决：无罪开释（犯罪嫌疑人身份已查明，然证据不足或贵势庇护）。"
    return "判决：无（案件未破，悬案收束）。"


def format_player_brief(case_dict, outcome=None, trick=None, play_log=None,
                        accused_id=None):
    """玩家可见简报：不含 points_to/actual_culprit/is_culprit/false_confession 等真相字段。"""
    if outcome is None and isinstance(trick, dict) and "solve_tier" in trick:
        outcome, trick = trick, None
    if play_log is None and isinstance(outcome, dict) and "play_log" in outcome:
        rec = outcome
        outcome = rec.get("outcome")
        trick = trick if trick is not None else (outcome or {}).get("trick")
        play_log = rec.get("play_log")
    pl = play_log if isinstance(play_log, dict) else {}
    if case_dict and pl and not (pl.get("version") == 2 and isinstance(pl.get("transcript"), list)):
        try:
            pl = normalize_play_log(pl, case_dict, outcome=outcome,
                                    verdict=pl.get("verdict"), arrest_id=accused_id)
        except Exception:
            pass
    lines = ["【侦办与审理简报】"]
    steps = pl.get("transcript") or []
    if steps:
        for st in steps:
            cl = st.get("clue") or {}
            tag = cl.get("tag") or ""
            title = cl.get("title") or ""
            text = cl.get("summary") or cl.get("text") or ""
            action = st.get("action") or st.get("action_id") or ""
            cost = st.get("day_cost", 0)
            line = f"第{st.get('seq', '?')}步（耗{cost}日）{action}"
            if cl.get("is_torture"):
                line += f" → 【{tag}】{text}"
            else:
                line += f" → 【{tag}】{title}：{text}"
            lines.append(line)
    else:
        acts = pl.get("actions") or []
        if acts:
            lines.append("已执行行动：" + "、".join(_extract_action_ids(acts)))
        else:
            lines.append("本局未及展开侦办行动。")
    if outcome:
        tier_zh = {"convicted": "定罪", "acquitted": "无罪开释",
                   "unsolved": "悬案存疑"}.get(outcome.get("solve_tier"), "")
        if tier_zh:
            lines.append(f"审理结果：{tier_zh}。")
        vline = _verdict_line_from_outcome(outcome)
        if vline:
            lines.append(vline)
        ev = outcome.get("evaluation") or {}
        if ev.get("grade"):
            lines.append(f"本局评价：{ev.get('grade')}等（{ev.get('score', 0)}分）。")
    return "\n".join(lines)


def format_model_transcript(case_dict, outcome=None, trick=None, play_log=None,
                            accused_id=None):
    """模型写作材料：按序含真相标记，供 5 板块共用。"""
    if outcome is None and isinstance(trick, dict) and "solve_tier" in trick:
        outcome, trick = trick, None
    if play_log is None and isinstance(outcome, dict) and "play_log" in outcome:
        rec = outcome
        outcome = rec.get("outcome")
        trick = trick if trick is not None else (outcome or {}).get("trick")
        play_log = rec.get("play_log")
    outcome = outcome if isinstance(outcome, dict) else {}
    pl = play_log if isinstance(play_log, dict) else {}
    if case_dict and pl and not (pl.get("version") == 2 and isinstance(pl.get("transcript"), list)):
        try:
            pl = normalize_play_log(pl, case_dict, outcome=outcome,
                                    verdict=pl.get("verdict"), arrest_id=accused_id)
        except Exception:
            pass
    if trick is None:
        trick = outcome.get("trick") or pl.get("trick")
    trick = trick if isinstance(trick, dict) else {}
    culprit = _find_culprit(case_dict) if case_dict else None
    culprit_id = culprit.get("id") if culprit else None
    suspects = _find_suspects(case_dict) if case_dict else []
    id_name = {s.get("id"): s.get("name") or s.get("id") for s in suspects}
    steps = pl.get("transcript") or []
    spent = pl.get("spent_days", 0)
    max_days = pl.get("max_days", 0)
    lines = [
        "【玩家侦办与审理实录】（本刊特稿的办案情节以此为准）",
        f"侦办（差役日 {spent}/{max_days}，共 {len(steps)} 步）：",
    ]
    if not steps:
        lines.append("未及展开侦查。")
    any_misleading = False
    for st in steps:
        cl = st.get("clue") or {}
        seq = st.get("seq", "?")
        cost = st.get("day_cost", 0)
        after = st.get("day_after", 0)
        action = st.get("action") or st.get("action_id") or ""
        tname = st.get("target_name")
        trole = st.get("target_role")
        show_t = bool(tname and trole and (
            st.get("target_id")
            or st.get("action_id") in ("interview_witness", "protect_witness")
            or st.get("action_id") in _TEMPLATE_EXTRA_BY_ID
        ))
        t_suffix = f"（{trole}{tname}）" if show_t else ""
        pt = cl.get("points_to")
        pt_name = id_name.get(pt) or pt
        directed = f"线索指向{pt_name}" if pt_name else "线索未指向特定嫌疑对象"
        if cl.get("misleading"):
            any_misleading = True
        tag_title = f"【{cl.get('tag') or '线索'}·{cl.get('title') or action}】"
        text = cl.get("text") or cl.get("summary") or ""
        if cl.get("is_torture"):
            false_conf = "是" if cl.get("false_confession") else "否"
            line = (
                f"{seq}. 第{seq}步（耗{cost}日，累计{after}日）{action}{t_suffix}："
                f"获{tag_title}{text}系严刑逼得，屈打成招：{false_conf}；{directed}。"
            )
        else:
            line = (
                f"{seq}. 第{seq}步（耗{cost}日，累计{after}日）{action}{t_suffix}："
                f"获{tag_title}{text}；{directed}。"
            )
        if cl.get("counters_trick"):
            line += "本步构成诡计反制。"
        lines.append(line)

    trick_name = trick.get("name") or (pl.get("trick") or {}).get("name")
    trick_active = bool(trick_name) or bool(trick.get("success") is not None)
    if trick_active:
        success = trick.get("success")
        if success is None:
            success = not bool(trick.get("countered"))
        countered_by = trick.get("countered_by") or []
        if success:
            lines.append(
                f"诡计：嫌疑人「{trick_name or '隐情'}」之计得逞"
                f"（反制行动：无；玩家被误导：{'是' if any_misleading else '否'}）。"
            )
        else:
            cb = "、".join(str(x) for x in countered_by) if countered_by else "无"
            failed = trick.get("failed_step")
            step_txt = f"第{failed}步" if failed else "实录所列步骤"
            lines.append(
                f"诡计：识破嫌疑人「{trick_name or '隐情'}」之计"
                f"（反制行动：{cb}；反制步骤：{step_txt}；玩家被误导：{'是' if any_misleading else '否'}）。"
            )
    else:
        lines.append("诡计：无。")

    arrest = pl.get("arrest") or {}
    aid = arrest.get("id")
    aname = arrest.get("name")
    if aid or aname:
        actual = bool(aid and culprit_id and aid == culprit_id)
        parts = []
        if actual:
            parts.append("实为真凶")
        else:
            parts.append("实非真凶")
        parts.append("曾受刑讯" if arrest.get("tortured") else "未受刑讯")
        lines.append(f"缉拿：{aname or aid}（{'；'.join(parts)}）。")
    else:
        lines.append("缉拿：无（存疑结案）。")

    vo = pl.get("verdict") or {}
    solve_tier = outcome.get("solve_tier") or vo.get("outcome")
    if solve_tier == "unsolved":
        lines.append("审理：未移送公审，悬案收束。错判/蒙冤：无。")
    else:
        guilty = bool(vo.get("guilty") if "guilty" in vo else outcome.get("solve_tier") == "convicted")
        reasons = vo.get("reasons") or outcome.get("verdict_reasons") or []
        reason_str = "、".join(str(r) for r in reasons) if reasons else "无"
        if guilty:
            tier_zh = vo.get("tier_zh") or _TIER_ZH.get(vo.get("tier") or outcome.get("verdict_tier"), "")
            sent = vo.get("sentence") or outcome.get("sentence") or ""
            misc = vo.get("miscarriage") or outcome.get("miscarriage")
            if misc == "wrongful":
                real = vo.get("real_culprit_name") or outcome.get("culprit_name") or "身份未明"
                misc_txt = f"错判，真凶{real}，原判撤销、冤情昭雪"
            else:
                misc_txt = "无"
            lines.append(
                f"审理：有罪，{tier_zh}；{sent}判词理由：{reason_str}。错判/蒙冤：{misc_txt}。"
            )
        else:
            misc = vo.get("miscarriage") or outcome.get("miscarriage")
            if misc == "framed":
                real = vo.get("real_culprit_name") or outcome.get("culprit_name") or "身份未明"
                misc_txt = f"蒙冤开释，真凶{real}仍逍遥法外"
            else:
                misc_txt = "无"
            lines.append(
                f"审理：无罪开释；判词理由：{reason_str}。错判/蒙冤：{misc_txt}。"
            )
    return "\n".join(lines)


def _public_transcript(steps):
    out = []
    for st in steps or []:
        cl = st.get("clue") or {}
        step = {
            "seq": st.get("seq"),
            "day_before": st.get("day_before"),
            "day_cost": st.get("day_cost"),
            "day_after": st.get("day_after"),
            "action_id": st.get("action_id"),
            "action": st.get("action"),
            "group": st.get("group"),
            "clue": {
                "title": cl.get("title") or "",
                "tag": cl.get("tag") or "",
                "status": cl.get("status") or "",
                "summary": cl.get("summary") or "",
                "text": cl.get("text") or "",
            },
        }
        out.append(step)
    return out


def _public_outcome(outcome):
    if not isinstance(outcome, dict):
        return outcome
    out = copy.deepcopy(outcome)
    out.pop("engine_ref", None)
    trick = out.get("trick")
    if isinstance(trick, dict):
        pub_trick = {}
        for k in ("key", "name", "success", "countered", "countered_by",
                  "failed_step", "solve_delta", "severity_delta", "first_witness"):
            if k in trick:
                if k == "first_witness" and isinstance(trick[k], dict):
                    pub_trick[k] = {
                        "name": trick[k].get("name"),
                        "identity": trick[k].get("identity"),
                        "status": trick[k].get("status"),
                    }
                else:
                    pub_trick[k] = copy.deepcopy(trick[k])
        out["trick"] = pub_trick
    return out


def _public_play_log(pl):
    if not isinstance(pl, dict):
        return pl
    out = {}
    for k in ("version", "case_id", "spent_days", "max_days", "remaining_days",
              "investigation_summary", "trial_summary", "custom_reason",
              "actions", "riders", "legacy_reconstructed"):
        if k in pl:
            out[k] = copy.deepcopy(pl[k])
    out["transcript"] = _public_transcript(pl.get("transcript") or [])
    trick = pl.get("trick")
    if isinstance(trick, dict):
        out["trick"] = {
            k: copy.deepcopy(trick[k])
            for k in ("key", "name", "success", "countered", "countered_by",
                      "failed_step") if k in trick
        }
    else:
        out["trick"] = None
    torture = pl.get("torture")
    if isinstance(torture, dict):
        out["torture"] = {
            "used": bool(torture.get("used")),
            "entries": [
                {
                    "seq": e.get("seq"),
                    "target_name": e.get("target_name"),
                }
                for e in (torture.get("entries") or [])
            ],
        }
    arrest = pl.get("arrest")
    if isinstance(arrest, dict):
        out["arrest"] = {
            k: copy.deepcopy(arrest[k])
            for k in ("id", "name", "role") if k in arrest
        }
    verdict = pl.get("verdict")
    if isinstance(verdict, dict):
        out["verdict"] = copy.deepcopy(verdict)
    return out


def public_record(rec, case_dict=None):
    """把落盘记录投影为公开记录（去除真相/模型内部字段）。"""
    if not isinstance(rec, dict):
        return rec
    out = {}
    allowed = ("case_id", "title", "crime_zh", "actions", "arrest_id", "verdict",
               "outcome", "created_at", "schema_version", "bundle_version",
               "evaluation", "evaluation_at", "attempts", "best_grade",
               "public_brief", "coverage")
    for k in allowed:
        if k in rec:
            if k == "outcome":
                out[k] = _public_outcome(rec[k])
            elif k == "evaluation":
                out[k] = copy.deepcopy(rec[k])
            else:
                out[k] = copy.deepcopy(rec[k])
    pl = rec.get("play_log")
    if isinstance(pl, dict):
        if not (pl.get("version") == 2 and isinstance(pl.get("transcript"), list)):
            try:
                pl = normalize_play_log(
                    pl, case_dict, outcome=rec.get("outcome"),
                    verdict=rec.get("verdict"), arrest_id=rec.get("arrest_id"),
                )
            except Exception:
                pass
        out["play_log"] = _public_play_log(pl)
    out.pop("model_block", None)
    out.pop("player_model_block", None)
    out.pop("model_material", None)
    return out


def _bundle_case_map(bundle):
    mp = {}
    if isinstance(bundle, dict) and isinstance(bundle.get("cases"), list):
        for c in bundle["cases"]:
            if isinstance(c, dict) and c.get("case_id"):
                mp[c["case_id"]] = c
    return mp


def publicize_records(records, bundle=None):
    """把记录字典或记录映射投影为公开形态。"""
    if not isinstance(records, dict):
        return records
    if "records" in records and isinstance(records.get("records"), dict):
        cmap = _bundle_case_map(bundle)
        inner = {}
        for cid, rec in records["records"].items():
            cdict = cmap.get(cid) if cmap else None
            inner[cid] = public_record(rec, case_dict=cdict)
        out = copy.deepcopy(records)
        out["records"] = inner
        return out
    cmap = _bundle_case_map(bundle)
    out = {}
    for cid, rec in records.items():
        cdict = cmap.get(cid) or cmap.get((rec or {}).get("case_id")) if isinstance(rec, dict) else None
        out[cid] = public_record(rec, case_dict=cdict)
    return out


def verify_player_coverage(article_md, play_log):
    """校验成文是否覆盖玩家关键行动/线索/判词/诡计锚点。"""
    if isinstance(play_log, dict) and "play_log" in play_log and "transcript" not in play_log:
        play_log = play_log.get("play_log") or {}
    pl = play_log if isinstance(play_log, dict) else {}
    if not pl:
        return {"ok": True, "missing": [], "checked": 0}
    steps = pl.get("transcript") or []
    if not steps and not pl.get("actions"):
        return {"ok": True, "missing": [], "checked": 0}
    article = str(article_md or "")
    checked = 0
    missing = []

    def hit(keywords):
        for kw in keywords:
            if kw and kw in article:
                return True
        return False

    def check_anchor(kind, keywords, label):
        nonlocal checked
        checked += 1
        if not hit(keywords):
            kws = "/".join(str(k) for k in keywords if k)
            missing.append(f"{kind}：{label}（关键词：{kws}）")

    arrest = pl.get("arrest") or {}
    if arrest.get("id") or arrest.get("name"):
        nm = arrest.get("name") or arrest.get("id")
        check_anchor("缉拿对象", [str(nm)], str(nm))
    vo = pl.get("verdict") or {}
    sent = vo.get("sentence")
    if sent:
        core = str(sent).strip().rstrip("。；;.!！")
        if core:
            check_anchor("判词", [core, str(sent)], core)
    for reason in (vo.get("reasons") or []):
        rs = str(reason).strip()
        if rs:
            check_anchor("判词理由", [rs], rs)
    trick = pl.get("trick")
    if isinstance(trick, dict) and (trick.get("key") or trick.get("name")):
        if trick.get("success"):
            check_anchor("诡计", ["得逞"], "得逞")
        else:
            check_anchor("诡计", ["被识破", "识破", "拆穿", "反制"], "被识破")
    if steps:
        for st in steps:
            aid = st.get("action_id") or ""
            if ":" in aid:
                base = aid.split(":", 1)[0]
            else:
                base = aid
            kws = list(_ACTION_SYNONYMS.get(base, ()))
            label = st.get("action") or aid
            if label:
                kws.append(str(label))
            if ":" in str(label):
                kws.append(str(label).replace(" ", ""))
            if base in ("canvass", "alibi", "torture"):
                kws.extend(_ACTION_SYNONYMS.get(base, ()))
            cl = st.get("clue") or {}
            if cl.get("title"):
                kws.append(str(cl["title"]))
                # 标题里的“·X”可拆开命中
                if "·" in str(cl["title"]):
                    kws.append(str(cl["title"]).split("·", 1)[1])
            kws = [k for i, k in enumerate(kws) if k and k not in kws[:i]]
            check_anchor(f"行动{st.get('seq', '?')}", kws, str(label))
    else:
        for aid in _extract_action_ids(pl.get("actions") or []):
            base = aid.split(":", 1)[0] if ":" in aid else aid
            kws = list(_ACTION_SYNONYMS.get(base, ())) + [_legacy_action_label(aid)]
            check_anchor("行动", kws, str(aid))
    return {"ok": not missing, "missing": missing, "checked": checked}


# ---------------------------------------------------------------------------
# 玩家结局 → 5 板块素材（与 _pool_crime_case 同口径）
# ---------------------------------------------------------------------------

def _build_evidence_lines_from_case(case_dict, accused, outcome, trick,
                                    scope="full", play_log=None):
    people = case_dict.get("people") or {}
    victim = people.get("victim") or {}
    witness = people.get("witness") or {}
    ev = case_dict.get("evidence") or {}
    c = case_dict.get("case") or {}

    player_driven = bool((outcome or {}).get("player_driven"))
    lines = [] if (scope == "impact" and player_driven) else ["物证与在场证明："]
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

    if player_driven:
        steps = (play_log or {}).get("transcript") or []
        labels = []
        for st in steps:
            lab = st.get("action") or st.get("action_id")
            if lab and lab not in labels:
                labels.append(lab)
        spent = (play_log or {}).get("spent_days", 0)
        max_days = (play_log or {}).get("max_days", 0)
        if labels:
            lines.append(
                f"- 本案侦办实录手段：{'、'.join(labels)}（共耗{spent}个差役日，上限{max_days}日）。"
            )
        else:
            lines.append("- 本案侦办实录手段：未及展开侦办行动。")
        if trick and isinstance(trick, dict) and trick.get("success") is not None:
            if trick.get("success"):
                lines.append(f"- 嫌疑人使计（{trick.get('name') or '隐情'}）得逞。")
            else:
                lines.append(f"- 嫌疑人使计（{trick.get('name') or '隐情'}）被识破。")
        return lines

    eo = JS._crime_evidence_outcome(
        outcome, trick, bool(ev.get("forensics")),
        crime_type=c.get("crime_type"), subtype=c.get("subtype"),
    )
    if eo:
        lines.append(f"- 勘验与结局：{eo}。")
    return lines


def _safe_trick_line(trick, style="justice"):
    if not trick:
        return ""
    t = dict(trick)
    if "tier" not in t:
        t["tier"] = "粗通文字"
    if "literacy" not in t:
        t["literacy"] = 35.0
    try:
        return JS._crime_trick_line(t, style=style)
    except Exception:
        if style == "justice":
            return f"诡计：嫌疑人「{t.get('name') or '隐情'}」之计得逞。" if t.get("success") \
                else f"诡计：识破嫌疑人「{t.get('name') or '隐情'}」之计。"
        return f"案件余波涉及嫌疑人「{t.get('name') or '隐情'}」之计的成败。"


def render_sections(case_dict, outcome, trick, play_log, accused_id=None):
    """按 _pool_crime_case 同一结构拼装 5 板块素材字典。"""
    c = case_dict.get("case") or {}
    people = case_dict.get("people") or {}
    victim = people.get("victim") or {}
    witness = people.get("witness") or {}
    culprit = _find_culprit(case_dict)
    accused = _find_suspect(case_dict, accused_id) if accused_id else culprit
    pol = _police(case_dict)
    imp = case_dict.get("impact") or {}
    police_lv = pol.get("police_lv_zh") or "初具雏形"
    outcome = outcome if isinstance(outcome, dict) else {}

    pl = play_log if isinstance(play_log, dict) else {}
    if pl and not (pl.get("version") == 2 and isinstance(pl.get("transcript"), list)):
        try:
            pl = normalize_play_log(pl, case_dict, outcome=outcome,
                                    verdict=pl.get("verdict"), arrest_id=accused_id)
        except Exception:
            pl = play_log or {}

    show_culprit_4th = bool(
        accused and culprit and accused["id"] != culprit["id"]
        and outcome.get("miscarriage") in ("framed", "wrongful")
    )
    culprit_line = (f"\n- 【真凶】{culprit.get('role_body', '')}" if show_culprit_4th else "")
    role_table = (
        "全篇" + ("四角色身份固定" if show_culprit_4th else "三角色身份固定") + "：\n"
        + f"- 【受害者】{victim.get('role_body', '')}\n"
        + f"- 【犯罪嫌疑人】{(accused or {}).get('role_body', '')}\n"
        + f"- 【证人】{witness.get('role_body', '')}"
        + culprit_line
    )

    outcome_line = JS._crime_outcome_line(outcome, police_lv) if outcome else ""
    verdict_line, verdict_reason = JS._crime_verdict_lines(
        c, outcome,
        culprit_name=outcome.get("culprit_name"),
        murderer=(accused or {}).get("pop_min") or {},
        custom_reason=pl.get("custom_reason"),
    ) if outcome else ("", "")
    ev_full = _build_evidence_lines_from_case(
        case_dict, accused, outcome, trick, scope="full", play_log=pl
    )
    ev_impact = _build_evidence_lines_from_case(
        case_dict, accused, outcome, trick, scope="impact", play_log=pl
    )

    model_block = ""
    if outcome.get("player_driven") or pl.get("transcript"):
        try:
            model_block = format_model_transcript(
                case_dict, outcome, trick, pl, accused_id=accused_id
            )
        except Exception:
            model_block = ""

    case_head = _server_case_head(case_dict)
    bzh = c.get("bzh") or "本地建筑"
    place = c.get("place") or "本地"
    hub_label = c.get("hub_label") or "城邑"
    motive_text = _clean_motive_text(case_dict)

    # 1. case (案件卷宗)
    case_lines = [
        case_head,
        f"受害者工作建筑：{bzh}（位于{place}）。",
        role_table,
        f"动机：{motive_text}",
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
    if model_block:
        case_lines.append(model_block)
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
    if model_block:
        victim_lines.append(model_block)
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
        f"动机：{motive_text}",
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
    if model_block:
        perp_lines.append(model_block)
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
    fw_line = f"现行刑法框架：{outcome.get('framework', '')}"
    if outcome.get("basis"):
        fw_line += f"（依据：{outcome['basis']}）"
    justice_lines.append(fw_line + "。")
    if outcome:
        justice_lines.append(
            f"破案结果：{JS._CRIME_SOLVE_TIER_ZH[outcome.get('solve_tier', 'unsolved')]}——"
            f"{JS._crime_outcome_reason(outcome.get('solve_tier', 'unsolved'), police_lv, outcome)}"
        )
    justice_lines.append(verdict_line)
    justice_lines.append(f"判决理由：{verdict_reason}")
    if outcome.get("riders"):
        justice_lines.append("裁量事项：" + "、".join(str(x) for x in outcome["riders"]) + "。")
    if trick:
        justice_lines.append(_safe_trick_line(trick, style="justice"))
        if trick.get("first_witness"):
            fw2 = trick["first_witness"]
            justice_lines.append(f"第一目击者：{fw2['name']}（{fw2['identity']}），结局：{fw2['status']}。")
    if pl.get("investigation_summary"):
        justice_lines.append(f"侦办经过：{pl['investigation_summary']}")
    if pl.get("trial_summary"):
        justice_lines.append(f"庭审经过：{pl['trial_summary']}")
    if model_block:
        justice_lines.append(model_block)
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
    if outcome.get("riders"):
        impact_lines.append("裁量事项：" + "、".join(str(x) for x in outcome["riders"]) + "。")
    if trick:
        impact_lines.append(_safe_trick_line(trick, style="impact"))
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
    if outcome:
        impact_lines.append(f"社会舆论方向：{JS._crime_impact_direction(outcome, trick)}。")
    if pl.get("trial_summary"):
        impact_lines.append(f"审结纪实：{pl['trial_summary']}")
    impact_lines.extend(ev_impact)
    if model_block:
        impact_lines.append(model_block)
    impact_lines.append(
        "本板块写案件了结后的社会余波，围绕上文判决、诡计、机构与动乱数据展开；"
        "非暴力案（盗窃/勒索/欺诈/走私等）以谈判、骗局与追赃线索推进，"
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

    payload = payload if isinstance(payload, dict) else {}
    case_id = str(payload.get("case_id") or bundle["cases"][0]["case_id"])
    case_dict = next((c for c in bundle["cases"] if c.get("case_id") == case_id), None)
    if not case_dict:
        raise ValueError(f"卷宗包中无该案件: {case_id}")

    actions = payload.get("actions") or []
    arrest_id = payload.get("arrest_id")
    verdict = payload.get("verdict") or {}

    outcome, trick_out, play_log, accused_id = adjudicate(
        case_dict, actions, arrest_id, verdict
    )
    sections = render_sections(
        case_dict, outcome, trick_out, play_log, accused_id=accused_id
    )
    player_brief = format_player_brief(
        case_dict, outcome, trick_out, play_log, accused_id=accused_id
    )
    model_block = format_model_transcript(
        case_dict, outcome, trick_out, play_log, accused_id=accused_id
    )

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
    variant = _case_variant(case_dict)
    mag_dict["crime"] = {
        "sections": sections,
        "crime_type": (case_dict.get("case") or {}).get("crime_type"),
        "fatal": bool((case_dict.get("case") or {}).get("fatal")),
        "outcome": outcome,
        "play_log": play_log,
        "player_driven": True,
        "player_model_block": model_block,
        "variant": variant,
        "variant_label": _variant_label(variant),
        "riders": outcome.get("riders") or [],
    }
    subtype = (case_dict.get("case") or {}).get("subtype")
    if subtype:
        mag_dict["crime"]["subtype"] = subtype
    jdata["magazine"] = mag_dict

    mag_path = os.path.join(base_dir, "杂志", f"杂志_{year}.md")
    intro = _extract_magazine_intro(mag_path)

    import magazine
    title, article_md = magazine.generate_appendix_article(
        jdata, cfg, article_key="crime", intro=intro, title_prefix="增刊·"
    )

    coverage = verify_player_coverage(article_md, play_log)
    rewrite_fn = getattr(magazine, "rewrite_crime_coverage", None)
    if not coverage.get("ok") and callable(rewrite_fn):
        try:
            new_md = rewrite_fn(
                jdata, cfg, article_key="crime", article_md=article_md,
                coverage=coverage, play_log=play_log,
            )
            if isinstance(new_md, str) and new_md.strip():
                article_md = new_md
            coverage = verify_player_coverage(article_md, play_log)
            coverage["rewritten"] = True
        except Exception as e:
            coverage["rewritten"] = False
            coverage["rewrite_error"] = str(e)

    upsert_magazine_appendix(mag_path, year, case_id, article_md)

    recs = load_game_records(base_dir, year)
    created_at = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    old_rec = recs.get("records", {}).get(case_id) or {}
    try:
        attempts = int(old_rec.get("attempts") or 0) + 1
    except (TypeError, ValueError):
        attempts = 1
    grade_order = {"丁": 0, "丙": 1, "乙": 2, "甲": 3}
    new_grade = (outcome.get("evaluation") or {}).get("grade") or ""
    old_best = old_rec.get("best_grade") or (old_rec.get("evaluation") or {}).get("grade") or ""
    if grade_order.get(new_grade, -1) >= grade_order.get(old_best, -1):
        best = new_grade or old_best
    else:
        best = old_best
    eval_rec = copy.deepcopy(outcome.get("evaluation") or {})
    eval_rec["best_grade"] = best
    rec = {
        "case_id": case_id,
        "title": title,
        "crime_zh": (case_dict.get("case") or {}).get("crime_zh") or "",
        "actions": play_log["actions"],
        "arrest_id": accused_id,
        "verdict": verdict,
        "outcome": outcome,
        "play_log": play_log,
        "created_at": created_at,
        "schema_version": 2,
        "bundle_version": bundle.get("version") or 1,
        "attempts": attempts,
        "best_grade": best,
        "evaluation": eval_rec,
        "evaluation_at": created_at,
        "public_brief": player_brief,
        "coverage": coverage,
    }
    recs.setdefault("records", {})[case_id] = rec
    save_game_records(base_dir, year, recs)

    import htmlview
    htmlview.rebuild_session(cfg["journal_dir"], folder)
    return public_record(rec, case_dict=case_dict), article_md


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
