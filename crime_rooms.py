#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""罪案互动小游戏 v2：第一幕多房间侦察纯函数状态机（0 LLM，服务端专用）。"""

import copy
import hashlib
import re

POLICE_DAYS_BY_LAW = {
    "law_no_police": 3,
    "law_local_police": 4,
    "law_dedicated_police": 4,
    "law_militarized_police": 5,
}

DEFAULT_SECRET_POLICE_LAWS = [
    "law_secret_police", "law_shinsengumi", "law_third_section", "law_okhrana",
]

HIGH_PRESSURE_SPEECH_LAWS = {"law_censorship", "law_outlawed_dissent"}
FREE_SPEECH_LAWS = {"law_protected_speech", "law_right_of_assembly"}
HIGH_PRESSURE_MANDATE_LAWS = {"law_outlawed_dissent", "law_censorship"}

TOPICS = ["行踪", "财货", "关系", "当日见闻"]
TONES = ["宽言", "官腔", "试探", "威吓"]
MOOD_CANDIDATES = ["平静", "戒备", "委屈", "慌张", "松动", "恼怒", "感激", "含糊"]

ROOM_ORDER = [
    "room_scene", "room_cells", "room_coroner", "room_evidence",
    "room_teahouse", "room_archive", "room_barracks", "room_safehouse",
]

ROOM_SPECS = {
    "room_scene": {"name": "案发现场", "icon": "勘", "subtitle": "仵作初勘台与街坊四邻",
                   "desc": "案发地四周围着麻绳与差役，地上留着勘验白灰圈，仵作正在核对遗留物。"},
    "room_cells": {"name": "班房·拘留室", "icon": "囚", "subtitle": "在押嫌疑犯与狱卒",
                   "desc": "木栅潮气氤氲，三名涉案人被分开拘在号房里，狱卒提着灯笼候在廊下。"},
    "room_coroner": {"name": "仵作房", "icon": "验", "subtitle": "仵作与格目检验所",
                     "desc": "格目簿、银针与药箱摆在长案上，仵作净手后逐条比对人体伤痕与器物痕迹。"},
    "room_evidence": {"name": "证物房", "icon": "证", "subtitle": "签押库房与证物架",
                      "desc": "木架上分格摆着证物匣，库房里线香混着桐油味，书办守着出入底簿。"},
    "room_teahouse": {"name": "街巷茶肆", "icon": "茶", "subtitle": "证人茶叙与线人暗巷",
                      "desc": "盖碗茶热气腾腾，跑堂的吆喝声里夹杂着更夫、铺户与街坊的低声议论。"},
    "room_archive": {"name": "县衙卷库", "icon": "卷", "subtitle": "户刑两房底簿与书吏",
                     "desc": "架阁库叠满黄册与户刑卷宗，老书吏戴着老花镜在字纸堆里核对朱批。"},
    "room_barracks": {"name": "巡防军营", "icon": "营", "subtitle": "营弁名册与车站船期",
                      "desc": "演武场尘土飞扬，营门口贴着轮值告示，军械架旁备着快马与号炮。"},
    "room_safehouse": {"name": "密探暗桩", "icon": "密", "subtitle": "秘密警察与内线联络",
                       "desc": "城南不起眼的小铺后院，暗桩联络人烧着炭炉，把盯梢纸条递到你手里。"},
}

# kind: dialogue -> rich 模式调 LLM；program -> 纯程序话本 0 API
ACTION_SPECS = [
    # room_scene
    {"id": "scene_sweep", "room_id": "room_scene", "name": "复勘现场痕迹",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "none", "prereq": "all", "unlock_label": "通用",
     "desc": "丈量脚印与遗留物位置，首次复勘免费，取得现场手段类物证。"},
    {"id": "scene_question_forensics", "room_id": "room_scene", "name": "追问仵作现场细部",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "dialogue",
     "target_kind": "none", "prereq": "all", "unlock_label": "通用",
     "desc": "就物证落点、创伤初判与更次细节当面请教仵作。"},
    {"id": "scene_cordon", "room_id": "room_scene", "name": "封锁现场护卫证人",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "none", "prereq": "all", "unlock_label": "通用",
     "desc": "拉绳布岗稳住证人情绪，压下灭口与串供风险。"},
    {"id": "scene_force_entry", "room_id": "room_scene", "name": "强行入户搜检",
     "cost_ap": 1, "funds": 0, "mandate": 10, "unrest": 8, "kind": "dialogue",
     "target_kind": "suspect", "prereq": "force_entry", "unlock_label": "地方警察及以上 / 镇压令",
     "desc": "带差役直入其居所翻检藏物；无镇压令背书易落程序瑕疵。"},
    # room_cells
    {"id": "cell_question", "room_id": "room_cells", "name": "例行讯问",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "dialogue",
     "target_kind": "suspect", "topics": TOPICS, "prereq": "all", "unlock_label": "通用",
     "desc": "按行踪、财货、关系或当日见闻逐项问话，套出可核查的供述槽。"},
    {"id": "cell_empathy", "room_id": "room_cells", "name": "宽言安抚缕陈利害",
     "cost_ap": 1, "funds": 5, "mandate": 0, "unrest": 0, "kind": "dialogue",
     "target_kind": "suspect", "prereq": "all", "unlock_label": "通用",
     "desc": "以宽言消解戒心；信任够深时吐露内情或供出不在场证人。"},
    {"id": "cell_confront", "room_id": "room_cells", "name": "出示证据对质",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "dialogue",
     "target_kind": "suspect_evidence", "prereq": "has_evidence", "unlock_label": "需持有证物",
     "desc": "拿一件已得证物拍在桌上比对供词，戳中矛盾即记一次破口。"},
    {"id": "torture", "room_id": "room_cells", "name": "刑讯逼供",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 12, "kind": "dialogue",
     "target_kind": "suspect", "prereq": "torture", "unlock_label": "刑律许可且非保障自由",
     "desc": "上刑取画押口供；口供程序有瑕疵且可能屈打成招，庭审易被攻讦。"},
    # room_coroner
    {"id": "coroner_autopsy", "room_id": "room_coroner", "name": "仵作开格目检验",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "none", "prereq": "all", "unlock_label": "通用",
     "desc": "开验格目定死因、创伤与死亡时段窗，所得为硬物证。"},
    {"id": "coroner_tox_lab", "room_id": "room_coroner", "name": "药毒成分化验",
     "cost_ap": 1, "funds": 12, "mandate": 0, "unrest": 0, "kind": "dialogue",
     "target_kind": "evidence_opt", "prereq": "tox_lab", "unlock_label": "法医技术或卫生机构",
     "desc": "以银针药水验看物证成分与产地，精鉴定提升强度与可信度。"},
    {"id": "coroner_hand_compare", "room_id": "room_coroner", "name": "伤痕器具比对",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "dialogue",
     "target_kind": "suspect", "prereq": "all", "unlock_label": "通用",
     "desc": "比对嫌疑人随身营生器具与现场痕迹，相符成证、不符则排除。"},
    {"id": "coroner_seal_copy", "room_id": "room_coroner", "name": "封存格目押签",
     "cost_ap": 1, "funds": 0, "mandate": 6, "unrest": 0, "kind": "program",
     "target_kind": "none", "prereq": "police_not_none", "unlock_label": "非无警察法",
     "desc": "格目副本火漆押签存档，防篡改并解锁仵作当庭专业背书。"},
    # room_evidence
    {"id": "ev_lab_chain", "room_id": "room_evidence", "name": "证物链条拼合",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "two_evidence_opt", "prereq": "min2_evidence", "unlock_label": "需至少 2 件证物",
     "desc": "把两件相关物证串成完整链条，提升证明强度。"},
    {"id": "ev_handwriting", "room_id": "room_evidence", "name": "笔迹纸墨比对",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "evidence_opt", "prereq": "handwriting", "unlock_label": "文书案 / 法医 / 文牍科技",
     "desc": "核对笔迹、印鉴与纸墨刀刻痕，揭破伪契与匿名揭帖来历。"},
    {"id": "ev_guard_seal", "room_id": "room_evidence", "name": "火漆封卷交叉押签",
     "cost_ap": 1, "funds": 4, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "none", "prereq": "has_evidence", "unlock_label": "需持有证物",
     "desc": "给全部证物加封火漆，洗去潮损与涂改痕迹。"},
    {"id": "ev_sting_swap", "room_id": "room_evidence", "name": "设饵调换赃物箱",
     "cost_ap": 1, "funds": 15, "mandate": 5, "unrest": 0, "kind": "dialogue",
     "target_kind": "suspect", "prereq": "sting", "unlock_label": "秘密警察或持有证物",
     "desc": "以假线报诱对方转移赃物，差役埋伏夜截取赃。"},
    # room_teahouse
    {"id": "tea_witness_talk", "room_id": "room_teahouse", "name": "请茶叙话",
     "cost_ap": 1, "funds": 5, "mandate": 0, "unrest": 0, "kind": "dialogue",
     "target_kind": "witness", "prereq": "all", "unlock_label": "通用",
     "desc": "请证人吃碗茶宽心叙话，恐惧消退后给出真切见闻。"},
    {"id": "tea_verify_alibi", "room_id": "room_teahouse", "name": "铺户更夫核查行踪",
     "cost_ap": 1, "funds": 4, "mandate": 0, "unrest": 0, "kind": "dialogue",
     "target_kind": "suspect", "prereq": "all", "unlock_label": "通用",
     "desc": "拿嫌疑人自报行踪去问铺户更夫；清白者得排除铁证，撒谎者得矛盾。"},
    {"id": "tea_tip_trace", "room_id": "room_teahouse", "name": "追查揭帖书坊来源",
     "cost_ap": 1, "funds": 6, "mandate": 0, "unrest": 0, "kind": "dialogue",
     "target_kind": "none", "prereq": "all", "unlock_label": "通用",
     "desc": "顺墨纸与刻版摸到书坊报馆底簿，追查匿名信与风言源头。"},
    {"id": "tea_public_rumor", "room_id": "room_teahouse", "name": "放风钓鱼听市井",
     "cost_ap": 1, "funds": 8, "mandate": 0, "unrest": 0, "kind": "dialogue",
     "target_kind": "none", "prereq": "all", "unlock_label": "通用",
     "desc": "放出赃物已寻获的风声，听茶博士与三教九流如何接话。"},
    # room_archive
    {"id": "arc_audit_ledger", "room_id": "room_archive", "name": "核查户房账底",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "dialogue",
     "target_kind": "none", "prereq": "all", "unlock_label": "通用",
     "desc": "比对钱粮货账与流水底簿，揪出被买通书吏抹去的进出款项。"},
    {"id": "arc_registry", "room_id": "room_archive", "name": "调户籍契据底册",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "suspect_opt", "prereq": "all", "unlock_label": "通用",
     "desc": "核籍贯、别名、婚书与铺契，查实是否冒名顶姓。"},
    {"id": "arc_bribe_clerk", "room_id": "room_archive", "name": "请老书吏暗核涂改",
     "cost_ap": 1, "funds": 12, "mandate": 0, "unrest": 0, "kind": "dialogue",
     "target_kind": "none", "prereq": "all", "unlock_label": "通用",
     "desc": "备礼请教告老书吏，辨认卷页纸色与补抄笔迹里的手脚。"},
    {"id": "arc_seal_print", "room_id": "room_archive", "name": "查封伪契与印版",
     "cost_ap": 1, "funds": 0, "mandate": 10, "unrest": 0, "kind": "dialogue",
     "target_kind": "none", "prereq": "seal_print", "unlock_label": "政治/文书案或言论管制",
     "desc": "持手谕查封私刻雕版与伪印铺子，抄没原页作铁证。"},
    # room_barracks
    {"id": "bar_logistics", "room_id": "room_barracks", "name": "查营伍轮值名册",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "suspect_opt", "prereq": "all", "unlock_label": "通用",
     "desc": "核对绿营团练军籍与岗哨表，核清当兵吃粮者当日是否在营。"},
    {"id": "bar_train_schedule", "room_id": "room_barracks", "name": "核班次船期签票",
     "cost_ap": 1, "funds": 6, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "suspect_opt", "prereq": "railway", "unlock_label": "有铁路或水路码头",
     "desc": "到站房船坞调班次签票底联，锁定跨城往返的准确时辰。"},
    {"id": "bar_patrol_backup", "room_id": "room_barracks", "name": "调巡防兵丁协防",
     "cost_ap": 1, "funds": 15, "mandate": 0, "unrest": 4, "kind": "dialogue",
     "target_kind": "none", "prereq": "patrol_backup", "unlock_label": "常备军/国民军或警务法",
     "desc": "借一队巡防兵丁沿途弹压，后续三次行动证人安心、毁证受阻。"},
    {"id": "bar_mobilize_suppression", "room_id": "room_barracks", "name": "镇压警力协同搜捕",
     "cost_ap": 1, "funds": 0, "mandate": 10, "unrest": 15, "kind": "dialogue",
     "target_kind": "suspect", "prereq": "suppression", "unlock_label": "本州已施暴力镇压令",
     "desc": "凭本州在施暴力镇压令调动镇压力量直搜其宅并封锁巷口，所得完全合法。"},
    # room_safehouse
    {"id": "safe_surveil", "room_id": "room_safehouse", "name": "秘密监视嫌疑人",
     "cost_ap": 1, "funds": 0, "mandate": 6, "unrest": 0, "kind": "program",
     "target_kind": "suspect", "prereq": "safehouse", "unlock_label": "秘密警察全族或政治案借调",
     "desc": "暗桩布眼盯梢 3 次行动，自动回报行踪接触并阻断其警觉反制。"},
    {"id": "safe_ask_informant", "room_id": "room_safehouse", "name": "追问暗桩盯梢细节",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "dialogue",
     "target_kind": "suspect", "prereq": "surveil_log", "unlock_label": "已有该人盯梢记录",
     "desc": "让盯梢密探细说接头时辰、递物手法与会面场所的猫腻。"},
    {"id": "safe_dossier", "room_id": "room_safehouse", "name": "调密探内档邮检簿",
     "cost_ap": 1, "funds": 0, "mandate": 10, "unrest": 0, "kind": "dialogue",
     "target_kind": "suspect_opt", "prereq": "safe_dossier", "unlock_label": "秘密警察且内务机构≥1",
     "desc": "调阅邮检黑簿与会党名册，梳理涉案人私下书信串联网络。"},
    {"id": "safe_informant", "room_id": "room_safehouse", "name": "安插内线入伙套话",
     "cost_ap": 1, "funds": 18, "mandate": 5, "unrest": 0, "kind": "dialogue",
     "target_kind": "suspect_opt", "prereq": "safehouse", "unlock_label": "秘密警察全族",
     "desc": "使钱派自己人混进对方圈子，隔日递回一份内幕密报。"},
]

ACTION_MAP = {a["id"]: a for a in ACTION_SPECS}

TONE_EFFECT = {
    "宽言": (5, -6),
    "官腔": (0, -4),
    "试探": (2, -3),
    "威吓": (-8, -10),
}

_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]+")


def clamp(v, lo=0, hi=100):
    try:
        v = int(round(v))
    except (TypeError, ValueError):
        v = lo
    return max(lo, min(hi, v))


def hash_int(*parts):
    s = "|".join(str(p) for p in parts)
    return int(hashlib.sha256(s.encode("utf-8")).hexdigest()[:12], 16)


def clean_free_text(text, max_chars=120):
    t = _CONTROL_RE.sub(" ", str(text or "")).strip()
    return t[:max(1, int(max_chars))]


_POP_TYPE_SHORT_EXTRA = {
    "craftsmen": "工匠", "artisans": "工匠", "servicemen": "海员",
    "sailors": "水手", "mercenaries": "佣兵", "mystics": "神职人员",
}
_ROLE_SENT_MARKERS = ("居住在", "生活水平", "识字程度", "人均月收支", "当地接受度", "完全接纳")


def _is_short_role_text(text, name=""):
    s = str(text or "").strip()
    if not s or len(s) > 12 or re.search(r"[A-Za-z]", s):
        return False
    if any(m in s for m in _ROLE_SENT_MARKERS):
        return False
    if name and (s.startswith(f"{name}，") or s == name):
        return False
    return True


def _pop_type_job_zh(pop_type):
    if not pop_type:
        return ""
    try:
        from journal import POP_TYPE_NAMES
        zh = POP_TYPE_NAMES.get(pop_type) or ""
    except Exception:
        zh = ""
    if not zh or re.search(r"[A-Za-z]", zh):
        zh = _POP_TYPE_SHORT_EXTRA.get(pop_type) or ""
    return zh if zh and not re.search(r"[A-Za-z]", zh) else ""


def _canonical_role_label(seg):
    labels = list(set(_pop_type_labels_all()) | set(_POP_TYPE_SHORT_EXTRA.values()))
    labels = sorted({x for x in labels if x}, key=lambda s: (-len(s), s))
    if seg in labels:
        return seg
    for lab in labels:
        if len(seg) <= 16 and seg.endswith(lab):
            return lab
    return seg


def _pop_type_labels_all():
    try:
        from journal import POP_TYPE_NAMES
        return list(POP_TYPE_NAMES.values())
    except Exception:
        return ["教士", "劳工", "农民", "资本家", "贵族", "军官", "官僚"]


def _short_role_from_bio(text, nm, default):
    s = str(text or "").strip()
    if not s:
        return ""
    if nm and s.startswith(nm + "，"):
        s = s[len(nm) + 1:]
    elif "，" in s and s.split("，", 1)[0].strip() == nm:
        s = s.split("，", 1)[1]
    seg = re.split(r"[，,。；;]", s)[0].strip()
    if not seg or len(seg) > 16 or re.search(r"[A-Za-z]", seg) or seg == nm:
        return ""
    if any(m in seg for m in _ROLE_SENT_MARKERS):
        return ""
    return _canonical_role_label(seg)


def short_role_zh(person=None, name="", default="涉案人"):
    p = person or {}
    nm = name or p.get("name") or ""
    job = str(p.get("job_zh") or "").strip()
    if _is_short_role_text(job, nm):
        return _canonical_role_label(job)
    zh = _pop_type_job_zh((p.get("pop_min") or {}).get("type") or p.get("type"))
    if _is_short_role_text(zh, nm):
        return zh
    rzh = str(p.get("role_zh") or "").strip()
    if _is_short_role_text(rzh, nm):
        return _canonical_role_label(rzh)
    for cand in (job, p.get("role_body"), rzh):
        seg = _short_role_from_bio(cand, nm, default)
        if seg and _is_short_role_text(seg, nm):
            return seg
    return default


def clean_role_text(text, name="", default="涉案人"):
    s = str(text or "").strip()
    if _is_short_role_text(s, name):
        return _canonical_role_label(s)
    return _short_role_from_bio(s, name, default) or default


def clean_role_text_for_turn(turn, witnesses, suspects):
    """按说话人名匹配已知证人/嫌疑人给出短身份，并清理历史回合里的内部编号对象名。"""
    out = copy.deepcopy(turn)
    id_names = {}
    for w in witnesses or []:
        if w.get("id") and w.get("name"):
            id_names[str(w["id"])] = w["name"]
    for s in suspects or []:
        if s.get("id") and s.get("name"):
            id_names[str(s["id"])] = s["name"]

    nm = str(out.get("speaker_name") or "")
    role = str(out.get("speaker_role_zh") or "")
    if role or nm:
        matched = False
        for w in witnesses or []:
            if nm and w.get("name") == nm:
                out["speaker_role_zh"] = short_role_zh(w, name=nm, default="街坊")
                matched = True
                break
        if not matched:
            for s in suspects or []:
                if nm and s.get("name") == nm:
                    out["speaker_role_zh"] = short_role_zh(s, name=nm, default="涉案人")
                    matched = True
                    break
        if not matched:
            out["speaker_role_zh"] = clean_role_text(role, name=nm, default="当事人")

    tid = str(out.get("target_id") or "")
    tname = str(out.get("target_name") or "")
    real_name = id_names.get(tid) or ("" if tname in id_names or re.fullmatch(r"[ws]\d+", tname) else tname)
    if tid or tname:
        out["target_name"] = real_name
    ps = str(out.get("player_said") or "")
    if ps and re.search(r"对象\s*[:：]\s*[ws]\d+", ps):
        def _sub_target(m):
            key = m.group(1)
            return f"对象：{id_names[key]}" if key in id_names else ""
        ps = re.sub(r"对象\s*[:：]\s*([ws]\d+)", _sub_target, ps)
        ps = re.sub(r"，\s*（?\s*）", "（", ps).replace("（，", "（").replace("，）", "）").strip()
        if ps.startswith("（）"):
            ps = ps[3:].strip()
        out["player_said"] = ps
    return out


def room_name_for(room_id, case_dict):
    if room_id == "room_coroner" and not (case_dict.get("case") or {}).get("has_corpse", True):
        return "伤科与物性检验房"
    return (ROOM_SPECS.get(room_id) or {}).get("name", room_id)


def secret_laws_set(cfg=None):
    laws = (cfg or {}).get("crime_secret_police_laws")
    if not isinstance(laws, list) or not laws:
        laws = DEFAULT_SECRET_POLICE_LAWS
    return set(laws)


def has_secret_police(law_context, cfg=None):
    active = set(law_context.get("active_laws") or [])
    internal = law_context.get("internal_law") or ""
    return bool((active | {internal}) & secret_laws_set(cfg))


def has_local_suppression(case_dict, law_context):
    csid = (case_dict.get("case") or {}).get("state_id")
    if csid is None:
        return False
    for d in law_context.get("state_decrees") or []:
        try:
            same = int(d.get("state_id")) == int(csid)
        except (TypeError, ValueError):
            same = False
        if same and d.get("type") == "decree_violent_suppression":
            return True
    return False


def is_political_case(case_dict):
    c = case_dict.get("case") or {}
    return c.get("motive") == "political" or c.get("crime_type") in ("terrorism", "political")


def safehouse_unlocked(case_dict, law_context, cfg=None):
    inst = law_context.get("institution_levels") or {}
    if has_secret_police(law_context, cfg):
        return True
    return is_political_case(case_dict) and int(inst.get("institution_home_affairs") or 0) >= 2


def room_lock_reason(case_dict, law_context, room_id, cfg=None):
    if room_id == "room_safehouse" and not safehouse_unlocked(case_dict, law_context, cfg):
        return "须施行秘密警察类内务法（或政治案且内务机构达 2 级）方可启用密探暗桩"
    return ""


def compute_ap_budget(case_dict, law_context, cfg=None):
    cfg = cfg or {}
    pol = case_dict.get("police") or {}
    inst = law_context.get("institution_levels") or {}
    active = set(law_context.get("active_laws") or [])
    policing = law_context.get("policing_law") or pol.get("policing_law") or "law_local_police"
    scale = cfg.get("crime_ap_scale", 2.0)
    base = int(round(POLICE_DAYS_BY_LAW.get(policing, 4) * scale))
    lv = inst.get("institution_police", pol.get("police_level", 0))
    try:
        lv = int(lv or 0)
    except (TypeError, ValueError):
        lv = 0
    bonus_tbl = cfg.get("crime_ap_police_level_bonus") or {"0": 0, "1": 0, "2": 1, "3": 2, "4": 3, "5": 3}
    lv_bonus = bonus_tbl.get(str(min(5, max(0, lv))), 0)
    mil_bonus = int(cfg.get("crime_military_bureaucrats_ap_bonus", 2)) if "law_military_bureaucrats" in active else 0
    sec_bonus = int(cfg.get("crime_secret_police_ap_bonus", 2)) if has_secret_police(law_context, cfg) else 0
    home_lv = inst.get("institution_home_affairs", pol.get("home_level", 0)) or 0
    hg_bonus = int(cfg.get("crime_home_guard_ap_bonus", 1)) if ("law_national_guard" in active and home_lv >= 1) else 0
    sup_ok = has_local_suppression(case_dict, law_context) and "law_guaranteed_liberties" not in active
    sup_bonus = int(cfg.get("crime_violent_suppression_ap_bonus", 2)) if sup_ok else 0
    raw = base + int(lv_bonus or 0) + mil_bonus + sec_bonus + hg_bonus + sup_bonus
    lo = int(cfg.get("crime_ap_min", 6))
    hi = int(cfg.get("crime_ap_max", 18))
    max_ap = max(lo, min(hi, raw))
    detail = {"base": base, "police_level_bonus": int(lv_bonus or 0),
              "military_bureaucrats": mil_bonus, "secret_police": sec_bonus,
              "home_guard": hg_bonus, "violent_suppression": sup_bonus}
    return max_ap, detail


def _has_waterway(case_dict):
    c = case_dict.get("case") or {}
    blob = f"{c.get('scene','')}{c.get('bzh','')}{c.get('hub_label','')}{c.get('place','')}"
    return bool(case_dict.get("police", {}).get("has_railway")) or any(
        w in blob for w in ("港", "码头", "渡口", "船", "河", "海", "埠"))


def _prereq_met(spec, state, case_dict, law_context, cfg):
    p = spec.get("prereq", "all")
    active = set(law_context.get("active_laws") or [])
    pol = case_dict.get("police") or {}
    policing = law_context.get("policing_law") or pol.get("policing_law") or "law_local_police"
    inst = law_context.get("institution_levels") or {}
    techs = set(law_context.get("tech_keys") or [])
    ev = case_dict.get("evidence") or {}
    evs = state.get("evidence_list") or []
    sup_ok = has_local_suppression(case_dict, law_context) and "law_guaranteed_liberties" not in active
    variant = (case_dict.get("case") or {}).get("variant")
    if p == "all":
        return True, ""
    if p == "force_entry":
        ok = policing in ("law_local_police", "law_dedicated_police", "law_militarized_police") or sup_ok
        return ok, "" if ok else "须施行地方警察及以上警务法，或本州已施暴力镇压令"
    if p == "has_evidence":
        ok = len(evs) >= 1
        return ok, "" if ok else "需先在勘验、讯问或查证中取得至少一件证物"
    if p == "min2_evidence":
        ok = len(evs) >= 2
        return ok, "" if ok else "需先收集至少两件证物才能拼合链条"
    if p == "torture":
        ok = bool(pol.get("torture_allowed")) and "law_guaranteed_liberties" not in active
        return ok, "" if ok else "现行保障自由法或刑律约束下刑讯受限"
    if p == "tox_lab":
        ok = bool(ev.get("forensics")) or int(inst.get("institution_health_system") or 0) >= 2
        return ok, "" if ok else "需本地具备法医检验技术或卫生机构达 2 级"
    if p == "police_not_none":
        ok = policing != "law_no_police"
        return ok, "" if ok else "需施行至少一种警务法方有公门押签流程"
    if p == "handwriting":
        ok = variant in ("document", "political") or bool(ev.get("forensics")) or bool(
            {"central_archives", "tech_bureaucracy"} & techs)
        return ok, "" if ok else "需文书或政治案型，或具备法医与文牍类科技"
    if p == "sting":
        ok = has_secret_police(law_context, cfg) or len(evs) >= 1
        return ok, "" if ok else "需秘密警察背景支撑，或先掌握至少一件线索作饵"
    if p == "seal_print":
        if variant in ("political", "document") or (HIGH_PRESSURE_SPEECH_LAWS & active):
            if "law_guaranteed_liberties" in active and len(evs) < 2:
                return False, "保障自由法下须先掌握至少两件实证方可查封印版"
            return True, ""
        return False, "须政治或文书案型，或施行出版物审查、异见管制法"
    if p == "railway":
        ok = _has_waterway(case_dict)
        return ok, "" if ok else "本地尚无铁路车站或水路码头可查"
    if p == "patrol_backup":
        ok = bool({"law_militarized_police", "law_national_guard", "law_professional_army"} & active) \
            or policing != "law_no_police"
        return ok, "" if ok else "需常备军、国民警卫队、军事化警察或任一常设警务法"
    if p == "suppression":
        if "law_guaranteed_liberties" in active:
            return False, "现行保障自由法限制动用镇压警力强搜民居"
        ok = has_local_suppression(case_dict, law_context)
        return ok, "" if ok else "须本州当前已施行「暴力镇压」法令（他州法令不通用）"
    if p == "safehouse":
        ok = safehouse_unlocked(case_dict, law_context, cfg)
        return ok, "" if ok else room_lock_reason(case_dict, law_context, "room_safehouse", cfg)
    if p == "surveil_log":
        ok = safehouse_unlocked(case_dict, law_context, cfg) and any(
            (s.get("surveil_logs") or []) for s in state.get("suspects_state", {}).values())
        return ok, "" if ok else "须先对至少一名嫌疑人实施秘密监视并积累盯梢记录"
    if p == "safe_dossier":
        ok = has_secret_police(law_context, cfg) and int(inst.get("institution_home_affairs") or 0) >= 1
        return ok, "" if ok else "须施行秘密警察类内务法且内务机构达 1 级"
    return True, ""


def action_availability(spec, state, case_dict, law_context, cfg=None, target_id=None):
    cfg = cfg or {}
    funds = int(state.get("funds") or 0)
    mandate = int(state.get("mandate") or 0)
    cost_ap = int(spec["cost_ap"])
    if spec["id"] == "scene_sweep" and not state.get("scene_swept"):
        cost_ap = 0
    cost_funds = int(spec["funds"])
    cost_mandate = int(spec["mandate"])
    active = set(law_context.get("active_laws") or [])
    if spec["id"] == "scene_force_entry":
        if has_local_suppression(case_dict, law_context) and "law_guaranteed_liberties" not in active:
            u_delta = int(spec["unrest"] // 2)
        elif "law_guaranteed_liberties" in active:
            cost_mandate = 15
            u_delta = int(spec["unrest"])
        else:
            u_delta = int(spec["unrest"])
    else:
        u_delta = int(spec["unrest"])
    if spec["id"] == "tea_tip_trace" and (HIGH_PRESSURE_SPEECH_LAWS & active):
        cost_funds = 3
    if spec["id"] == "tea_public_rumor":
        if FREE_SPEECH_LAWS & active:
            cost_funds = 8
        elif HIGH_PRESSURE_SPEECH_LAWS & active:
            cost_funds, cost_mandate = 0, 8
    if spec["id"] == "safe_surveil" and target_id and state.get("escort_left", 0) > 0:
        pass
    ok, reason = _prereq_met(spec, state, case_dict, law_context, cfg)
    if not ok:
        return {"visible": True, "enabled": False, "lock_reason": reason,
                "cost_ap": cost_ap, "cost_funds": cost_funds, "cost_mandate": cost_mandate,
                "unrest_delta": u_delta}
    if cost_funds > funds:
        return {"visible": True, "enabled": False,
                "lock_reason": f"经费不足（需 {cost_funds}，余 {funds}）",
                "cost_ap": cost_ap, "cost_funds": cost_funds, "cost_mandate": cost_mandate,
                "unrest_delta": u_delta}
    if cost_mandate > mandate:
        return {"visible": True, "enabled": False,
                "lock_reason": f"官府手谕额度不足（需 {cost_mandate}，余 {mandate}）",
                "cost_ap": cost_ap, "cost_funds": cost_funds, "cost_mandate": cost_mandate,
                "unrest_delta": u_delta}
    if cost_ap > int(state.get("ap") or 0):
        return {"visible": True, "enabled": False, "lock_reason": "剩余行动点不足",
                "cost_ap": cost_ap, "cost_funds": cost_funds, "cost_mandate": cost_mandate,
                "unrest_delta": u_delta}
    return {"visible": True, "enabled": True, "lock_reason": "",
            "cost_ap": cost_ap, "cost_funds": cost_funds, "cost_mandate": cost_mandate,
            "unrest_delta": u_delta}


_NAME_POOL = [
    "王守义", "李福全", "陈阿桂", "赵顺生", "周德厚", "吴长贵", "郑九如", "孙大有",
    "朱阿旺", "何玉堂", "郭铁柱", "高永安", "罗应魁", "梁金生", "宋宝田", "唐阿四",
]
_WITNESS_JOBS = [
    ("更夫老赵", "打更的更夫", "夜里走街串巷，耳朵最灵，胆子偏小"),
    ("米铺陈掌柜", "街口米铺掌柜", "精于算计，怕惹官非又惦记铺子生意"),
    ("渡口船老大", "渡口摇船的船老大", "走南闯北见多识广，说话直爽带江湖气"),
    ("茶肆跑堂", "茶肆里的堂倌", "嘴快耳尖，三教九流的闲话都往耳朵里钻"),
    ("药铺学徒", "济生堂药铺学徒", "识字不多但记性极好，认得各色药材与主顾"),
]


def _make_witnesses(case_dict):
    case_id = case_dict.get("case_id", "case")
    people = case_dict.get("people") or {}
    base_w = dict(people.get("witness") or {})
    c = case_dict.get("case") or {}
    out = []
    if base_w.get("name"):
        w_short = short_role_zh(base_w, default="教士" if _pop_type_job_zh((base_w.get("pop_min") or {}).get("type")) else "街坊")
        w_job = w_short
        out.append({
            "id": "w0", "name": base_w["name"], "role_zh": w_short,
            "job_zh": w_job,
            "persona": "本案关键目击者，心有余悸，既想早日结案又怕招惹是非",
            "speech_style": "说话口语化，紧张时来回重复细节",
            "is_primary": True, "fear": 48, "cooperate": 55,
            "base_fact": (base_w.get("evidence") or (case_dict.get("evidence") or {}).get("scene_phys")
                          or f"案发前后曾在{c.get('place','本地')}{c.get('scene','附近')}听见异动，事后心里一直发慌"),
        })
    used = {out[0]["name"]} if out else set()
    for i in range(1, 3):
        idx = (hash_int(case_id, "witness", i) % (len(_NAME_POOL) - 2)) + 2
        nm = _NAME_POOL[idx]
        while nm in used:
            idx = (idx + 1) % len(_NAME_POOL)
            nm = _NAME_POOL[idx]
        used.add(nm)
        role, job, persona = _WITNESS_JOBS[(hash_int(case_id, "wjob", i) % len(_WITNESS_JOBS))]
        facts = [
            f"{c.get('place','本地')}一带在{c.get('season','秋日')}夜里比往常安静，二更后街上很少有人走动",
            f"案发前后巷口有陌生短衣人影匆匆走过，手里像提着{c.get('industry','杂货')}铺里常见的东西",
            f"{c.get('scene','出事地段')}附近的住户近两日都在议论这起{c.get('crime_zh','刑案')}，人心惶惶",
        ]
        out.append({
            "id": f"w{i}", "name": nm, "role_zh": role, "job_zh": job,
            "persona": persona, "speech_style": "市井大白话，边说边喝茶压惊",
            "is_primary": False, "fear": 35 + (hash_int(case_id, "wfear", i) % 20),
            "cooperate": 55 + (hash_int(case_id, "wcoop", i) % 15),
            "base_fact": facts[i - 1],
        })
    return out


def _suspect_public(s):
    pop = s.get("pop_min") or {}
    short = short_role_zh(s, default="涉案居民")
    return {
        "id": s.get("id"),
        "name": s.get("name") or "涉案人",
        "job_zh": short,
        "role_zh": short,
        "culture_zh": s.get("culture_zh") or "",
        "state_zh": s.get("state_zh") or "",
        "class_zh": {"upper_class": "上层人家", "middle_class": "殷实人家",
                     "lower_class": "贫寒人家"}.get(s.get("class_key"), "普通人家"),
        "tool_items": list(s.get("tool_items") or [])[:2],
        "good_name": s.get("good_name") or "",
        "literacy_tier": s.get("literacy_tier") or "粗通文字",
        "acceptance": round(float(pop.get("acceptance_data") or 0.5) * 100)
        if isinstance(pop.get("acceptance_data"), (int, float)) else None,
    }


def _initial_guard_trust(s):
    guard = 42
    trust = 42
    if s.get("class_key") == "upper_class":
        guard += 8
    elif s.get("class_key") == "lower_class":
        guard -= 5
        trust += 4
    lit = s.get("literacy_tier") or ""
    if lit in ("目不识丁", "粗识文字"):
        trust += 5
    elif lit in ("精通文墨", "博学多闻"):
        guard += 6
    h = hash_int(s.get("id"), "init") % 9 - 4
    return clamp(guard + h), clamp(trust + h)


def _build_suspect_truth(case_dict, s):
    """服务端专用事实槽与谎言槽；所有真值字段只进 session 文件。"""
    case_id = case_dict.get("case_id", "case")
    c = case_dict.get("case") or {}
    ev = case_dict.get("evidence") or {}
    place = c.get("place") or s.get("place") or "本县"
    scene = c.get("scene") or "街市"
    goods = s.get("good_name") or "土货"
    is_cul = bool(s.get("is_culprit"))
    truth_mode = "honest"
    timeline_true = f"案发前后我去了{place}南街的相熟人家借还家什，来回走了半个时辰，半路在茶棚歇过脚"
    if is_cul:
        truth_mode = "lying"
        cover_places = [
            f"我一直守在{goods}的摊子前照料生意，一步也没离开过",
            f"案发那段辰光我在屋里闭门核对账簿，外头的事一概不知",
            f"我那会儿正在河埠头替东家看货，直到天黑才回住处",
        ]
        claim_text = cover_places[hash_int(case_id, s.get("id"), "lie") % len(cover_places)]
        actual_spot = f"{scene}后巷的暗角"
        hide_detail = f"案发那阵我确实去过{scene}一带，还丢落了一样随身用的物件，回来路上也怕人撞见"
    else:
        claim_text = timeline_true
        actual_spot = f"{place}南街茶棚"
        hide_detail = f"我在南街茶棚与两个跑脚的挑夫同坐了一刻，掌柜的应当还记得我的茶碗"
    slot = {
        "slot_id": f"{s.get('id')}_slot_time",
        "topic": "行踪",
        "claim_text": claim_text,
        "refute_tags": [f"alibi_conflict:{s.get('id')}", "station_pass_conflict", "timeline_conflict"] if is_cul else [],
        "is_lie": is_cul,
    }
    motive_fact = (c.get("motive_text") or c.get("motive") or "平日钱货往来有些小磕碰") if is_cul else (
        f"我与事主平日只做些寻常往来，并无深仇大恨，手头近来也算安稳"
    )
    return {
        "truth_mode": truth_mode,
        "lie_slot_index": 0 if is_cul else -1,
        "slots": [
            slot,
            {"slot_id": f"{s.get('id')}_slot_money", "topic": "财货",
             "claim_text": (f"最近手头确有一笔银钱进出，是给乡下亲戚凑的彩礼钱，走的是正路" if not is_cul
                            else f"那几日账面上有笔零碎的{goods}货款来往，数目我都记在本子上了"),
             "refute_tags": ["ledger_anomaly", "tool_binding"] if is_cul else [], "is_lie": is_cul},
            {"slot_id": f"{s.get('id')}_slot_rel", "topic": "关系",
             "claim_text": (motive_fact if is_cul else "与事主顶多算点头之交，逢年过节碰面点个头，平日各做各营生"),
             "refute_tags": ["network_trace"] if is_cul else [], "is_lie": is_cul},
        ],
        "hidden_fact": hide_detail,
        "actual_spot": actual_spot,
        "tool_items": list(s.get("tool_items") or []),
        "scene_phys": (ev.get("scene_phys") or "现场遗留的布头与擦痕"),
    }


def _new_evidence(state, axis, label, fact_text, strength=1, subject_id="", tag="",
                  lawful=True, reliability=80, sealed=False, refute_tags=None, kind="clue"):
    state["_ev_counter"] = int(state.get("_ev_counter") or 0) + 1
    eid = f"ev_{state['_ev_counter']:02d}"
    item = {
        "eid": eid, "axis": axis, "subject_id": subject_id or "", "kind": kind,
        "tag": tag or axis, "strength": clamp(strength, 1, 3), "lawful": bool(lawful),
        "reliability": clamp(reliability, 20, 100), "sealed": bool(sealed),
        "excluded": False, "admitted_override": False,
        "source_action": state.get("_current_action_id", ""),
        "label": str(label)[:40], "fact_text": str(fact_text)[:220],
        "refute_tags": list(refute_tags or []),
    }
    state["evidence_list"].append(item)
    return item


def _new_statement(state, sid, topic, text, reliable=True, lawful=True, slot_id="", refute_tags=None):
    st = state["suspects_state"][sid]
    st["_stmt_counter"] = int(st.get("_stmt_counter") or 0) + 1
    stmt = {
        "stmt_id": f"{sid}_st{st['_stmt_counter']}",
        "subject_id": sid, "topic": topic or "行踪", "text": text[:200],
        "lawful": bool(lawful), "slot_id": slot_id or "", "turn_seq": state.get("action_seq", 0),
        "refute_tags": list(refute_tags or []), "exposed": False,
    }
    st["statements"].append(stmt)
    return stmt


def init_recon_state(case_dict, law_context, cfg=None, max_ap=None):
    cfg = cfg or {}
    case_id = case_dict.get("case_id", "case")
    if max_ap is None:
        max_ap, _ap_detail = compute_ap_budget(case_dict, law_context, cfg)
    funds = int(cfg.get("crime_start_funds", 60))
    active = set(law_context.get("active_laws") or [])
    mandate_start = int(cfg.get("crime_high_authority_mandate_start", 60)) if (HIGH_PRESSURE_MANDATE_LAWS & active) else int(cfg.get("crime_start_mandate", 50))
    imp = case_dict.get("impact") or {}
    try:
        turmoil = float(imp.get("turmoil_pct") or 0)
    except (TypeError, ValueError):
        turmoil = 0.0
    suspects_state = {}
    for s in (case_dict.get("people") or {}).get("suspects") or []:
        sid = s.get("id")
        g, t = _initial_guard_trust(s)
        tr = _build_suspect_truth(case_dict, s)
        suspects_state[sid] = {
            "guard": g, "trust": t, "alert": 22 + hash_int(case_id, sid, "al") % 12,
            "contra": 0, "surveilled": 0, "surveil_logs": [], "tool_mismatch": 0,
            "alibi_verified": False, "ask_counts": {}, "statements": [], "_stmt_counter": 0,
            "_truth": tr,
        }
    st = {
        "phase": "recon", "room_id": "room_scene", "ap": max_ap, "max_ap": max_ap,
        "ap_spent": 0, "funds": funds, "mandate": mandate_start, "unrest": clamp(turmoil, 0, 20),
        "action_seq": 0, "seq": 0, "room_moves": [], "scene_swept": False,
        "autopsy_done": False, "sealed_autopsy": False, "cordon_done": False,
        "tip_origin": False, "audit_clean": False, "escort_left": 0, "informant_pending": 0,
        "open_court_flag": None, "patrol_saves": 0, "torture_count": 0,
        "force_search_count": 0, "gentry_initial_mod": 0,
        "evidence_list": [], "_ev_counter": 0,
        "suspects_state": suspects_state, "witnesses": _make_witnesses(case_dict),
        "investigation_turns": [], "processed_requests": {}, "pending_tick_notes": [],
        "_current_action_id": "", "_used_repeat_keys": [],
    }
    return st


def open_label(st):
    score = st.get("trust", 40) - st.get("guard", 50) * 0.6 + st.get("contra", 0) * 6
    if score < 5:
        return "缄默"
    if score < 20:
        return "支吾"
    if score < 40:
        return "松动"
    return "畅所欲言"


def alert_label(st):
    a = st.get("alert", 20)
    if a < 35:
        return "神色如常"
    if a < 70:
        return "有所警觉"
    return "行迹仓皇"


def public_evidence(e):
    return {k: e[k] for k in (
        "eid", "axis", "subject_id", "kind", "tag", "strength", "lawful",
        "reliability", "sealed", "excluded", "admitted_override",
        "source_action", "label", "fact_text",
    ) if k in e}


def public_statement(s):
    return {k: s[k] for k in ("stmt_id", "subject_id", "topic", "text", "lawful", "turn_seq", "exposed") if k in s}


def axis_zh(axis):
    return {"identity": "身份", "time": "行踪", "means": "手段物证",
            "motive": "财货动机", "network": "关系网络"}.get(axis, axis)


def public_rooms(case_dict, law_context, state, cfg=None):
    out = []
    for rid in ROOM_ORDER:
        sp = ROOM_SPECS[rid]
        r_lock = room_lock_reason(case_dict, law_context, rid, cfg)
        acts = []
        for a in ACTION_SPECS:
            if a["room_id"] != rid:
                continue
            av = action_availability(a, state, case_dict, law_context, cfg)
            if r_lock:
                av = dict(av, enabled=False, lock_reason=r_lock)
            item = {k: a.get(k) for k in ("id", "room_id", "name", "desc", "unlock_label", "target_kind", "kind", "topics")}
            item.update(av)
            acts.append(item)
        out.append({
            "room_id": rid, "name": room_name_for(rid, case_dict), "icon": sp["icon"],
            "subtitle": sp["subtitle"], "desc": sp["desc"],
            "locked": bool(r_lock), "lock_reason": r_lock,
            "unlocked_by_decree": rid == "room_barracks" and not r_lock,
            "actions": acts,
        })
    return out


def public_recon_state(state, case_dict, law_context, cfg=None):
    cfg = cfg or {}
    c = case_dict.get("case") or {}
    people = case_dict.get("people") or {}
    pol = case_dict.get("police") or {}
    loc_names = law_context.get("law_names_zh") or {}
    policing = law_context.get("policing_law") or pol.get("policing_law") or ""
    internal = law_context.get("internal_law") or pol.get("internal_law") or ""
    sus_out = []
    for s in people.get("suspects") or []:
        sid = s.get("id")
        st = state["suspects_state"].get(sid) or {}
        card = _suspect_public(s)
        card.update({
            "guard": int(st.get("guard") or 0), "trust": int(st.get("trust") or 0),
            "open_label": open_label(st), "contra": int(st.get("contra") or 0),
            "alert_label": alert_label(st), "surveilled": int(st.get("surveilled") or 0) > 0,
            "alibi_verified": bool(st.get("alibi_verified")),
            "statements": [public_statement(x) for x in st.get("statements") or []],
        })
        sus_out.append(card)
    wit_out = []
    for w in state.get("witnesses") or []:
        fear = int(w.get("fear") or 50)
        w_short = short_role_zh(w, default="街坊")
        wit_out.append({
            "id": w["id"], "name": w["name"], "role_zh": w_short, "job_zh": w_short,
            "persona": w["persona"], "fear_label": "神色慌张" if fear >= 60 else ("尚算安稳" if fear >= 35 else "心平气和"),
            "cooperate": int(w.get("cooperate") or 50),
        })
    suspects_pub = []
    for s in people.get("suspects") or []:
        suspects_pub.append(_suspect_public(s))
    victim = people.get("victim") or {}
    case_pub = {
        "case_id": case_dict.get("case_id"), "crime_zh": c.get("crime_zh") or "刑案",
        "variant": c.get("variant"), "variant_label": c.get("variant_label") or "",
        "place": c.get("place") or "", "state_zh": c.get("state_zh") or "",
        "scene": c.get("scene") or "", "bzh": c.get("bzh") or "",
        "season": c.get("season") or "", "time": c.get("time") or "",
        "has_corpse": bool(c.get("has_corpse", True)), "fatal": bool(c.get("fatal")),
        "victim_name": victim.get("name") or "事主", "victim_role": short_role_zh(victim, default="本地居民"),
        "policing_law_zh": law_label_zh(policing, loc_names, default="地方警务"),
        "internal_law_zh": law_label_zh(internal, loc_names, default="现行相关法令"),
    }
    turns_pub = [
        clean_role_text_for_turn(t, state.get("witnesses"), people.get("suspects"))
        for t in (state.get("investigation_turns") or [])
    ]
    return {
        "phase": state.get("phase", "recon"), "room_id": state.get("room_id"),
        "ap": state.get("ap"), "max_ap": state.get("max_ap"), "ap_spent": state.get("ap_spent"),
        "funds": state.get("funds"), "mandate": state.get("mandate"), "unrest": state.get("unrest"),
        "action_seq": state.get("action_seq"), "seq": state.get("seq"),
        "rooms": public_rooms(case_dict, law_context, state, cfg),
        "case_pub": case_pub, "suspects": sus_out, "suspects_brief": suspects_pub, "witnesses": wit_out,
        "evidence": [public_evidence(e) for e in state.get("evidence_list") or []],
        "investigation_turns": turns_pub,
        "room_moves": copy.deepcopy(state.get("room_moves") or []),
        "flags": {
            "autopsy_done": bool(state.get("autopsy_done")), "sealed_autopsy": bool(state.get("sealed_autopsy")),
            "cordon_done": bool(state.get("cordon_done")), "escort_active": int(state.get("escort_left") or 0) > 0,
            "torture_count": int(state.get("torture_count") or 0),
        },
    }


_POLICE_LAW_ZH = {
    "law_no_police": "无专设警察", "law_local_police": "地方警察",
    "law_dedicated_police": "专职警察部队", "law_militarized_police": "军事化警察部队",
    "law_secret_police": "秘密警察", "law_shinsengumi": "新选组", "law_third_section": "第三厅",
    "law_okhrana": "奥克瑞纳安保处", "law_national_guard": "国民警卫队",
    "law_no_home_affairs": "无内务机构", "law_local_policing": "地方警察",
}


def police_law_fallback_zh(key, default="现行相关法令"):
    return _POLICE_LAW_ZH.get(key, default)


def _valid_law_label_zh(text, key=""):
    s = str(text or "").strip()
    if not s or s == key or re.search(r"[A-Za-z]", s):
        return ""
    return s


def law_label_zh(key, law_names_zh=None, default="现行相关法令"):
    raw = str(key or "").strip()
    if not raw:
        return _valid_law_label_zh(default) or "现行相关法令"
    if not raw.startswith("law_") and _valid_law_label_zh(raw, key):
        return raw
    candidates = [
        (law_names_zh or {}).get(raw),
        _POLICE_LAW_ZH.get(raw),
    ]
    try:
        from journal import law_zh
        candidates.append(law_zh(raw))
    except Exception:
        pass
    for cand in candidates:
        zh = _valid_law_label_zh(cand, raw)
        if zh:
            return zh
    return _valid_law_label_zh(default) or "现行相关法令"


CONFRONT_CONFLICT_TAGS = {
    "timeline_conflict", "station_pass_conflict", "hidden_stash",
    "tool_binding", "ledger_anomaly", "network_trace", "paper_mismatch",
}


def _find_ev(state, eid):
    for e in state.get("evidence_list") or []:
        if e["eid"] == eid:
            return e
    return None


def _find_witness(state, wid):
    ws = state.get("witnesses") or []
    for w in ws:
        if w["id"] == wid:
            return w
    return ws[0] if ws else None


def _suspect_name(case_dict, sid):
    for s in (case_dict.get("people") or {}).get("suspects") or []:
        if s.get("id") == sid:
            return s.get("name") or ""
    return ""


def _ev_brief_line(e):
    return f"{e['label']}：{e['fact_text'][:38]}"


def _speaker_for_suspect(s):
    job = s.get("job_zh") or s.get("role_body") or "在押人"
    cl = {"upper_class": "平日养尊处优，极爱体面，话里带着生意人或老爷架子",
          "middle_class": "精打细算过日子，心思细密，怕吃官司连累家小",
          "lower_class": "常年做力气活养家，说话直朴，见了官差先三分怯"}.get(s.get("class_key"), "谨慎小心")
    lit = s.get("literacy_tier") or ""
    style = "认字多，话里爱咬文嚼字绕弯子" if lit in ("精通文墨", "博学多闻") else "大白话口语，急了会结巴"
    return {
        "name": s.get("name"), "role_zh": f"班房在押嫌疑人，{job}",
        "persona": cl, "speech_style": style,
    }


def _apply_tone(st, tone):
    dt, dg = TONE_EFFECT.get(tone or "官腔", (0, -3))
    st["trust"] = clamp(st["trust"] + dt)
    st["guard"] = clamp(st["guard"] + dg)


def _topic_slot_idx(topic):
    return {"行踪": 0, "当日见闻": 0, "财货": 1, "关系": 2}.get(topic or "行踪", 0)


def _pick_evidence_arg(state, req, prefer_axes=None):
    eid = req.get("evidence_id")
    if eid:
        e = _find_ev(state, eid)
        if e:
            return e
    evs = state.get("evidence_list") or []
    if prefer_axes:
        pref = [e for e in evs if e.get("axis") in prefer_axes]
        if pref:
            return sorted(pref, key=lambda x: -x.get("strength", 1))[0]
    return evs[0] if evs else None


def _act_scene(aid, st, req, case_dict, law_context, cfg):
    c = case_dict.get("case") or {}
    ev = case_dict.get("evidence") or {}
    scene_phys = ev.get("scene_phys") or f"{c.get('scene','现场')}留有踩踏擦痕与泥水足迹"
    items, notes, facts, points, local = [], [], [], [], []
    speaker = {"name": "仵作老宋", "role_zh": "州县衙门仵作", "persona": "干了一辈子验尸勘验的老把式，话直讲实证", "speech_style": "行家口吻，爱说尺寸、时辰和物件名"}
    if aid == "scene_sweep":
        first = not st.get("scene_swept")
        st["scene_swept"] = True
        e = _new_evidence(st, "means", f"{c.get('scene','现场')}痕迹格目", scene_phys, 1,
                          tag="scene_trace", reliability=80, refute_tags=[])
        items.append(e)
        notes.append(f"初勘笔录记下现场物证特征（{scene_phys[:28]}）。")
        local = [f"大人您瞧，这{scene_phys[:24]}，小的先用石灰圈起来，回头送到格目房里细验。"]
    elif aid == "scene_question_forensics":
        st["scene_swept"] = True
        e = _new_evidence(st, "time", "仵作初断时辰单", f"依现场痕迹与体感温度推算，出事时段约在{c.get('season','秋日')}{c.get('time','入夜时分')}前后，{scene_phys[:30]}", 2,
                          tag="time_window", reliability=86, refute_tags=["lie_timeline"])
        items.append(e)
        facts.extend([
            f"依现场痕迹判断，事发时辰在{c.get('time','入夜')}前后",
            f"现场物证特征是：{scene_phys[:40]}",
            "若是推托说一直没靠近过出事那条街，光凭这话搪塞不过去",
        ])
        points.extend(["把初断的事发时段讲明白", f"点出{scene_phys[:18]}这处物证细节"])
        local = [
            f"回老爷话，依小的看，事发不出{c.get('time','入夜')}前后那一带。",
            f"{scene_phys[:26]}——您拿去对对人说的话，就知有没有出入。",
        ]
        notes.append("仵作报出初断时段窗并录入格目底稿。")
    elif aid == "scene_cordon":
        st["cordon_done"] = True
        for w in st.get("witnesses") or []:
            w["fear"] = clamp(w["fear"] - 25)
            w["cooperate"] = clamp(w["cooperate"] + 20)
        notes.append("现场拉起麻绳加派岗哨，几名证人心神稍安，愿意多讲几句实话。")
        local = ["老爷放心，岗哨都布下了，街坊只许在外头瞧，证人小的亲自护送着。"]
    elif aid == "scene_force_entry":
        sid = req.get("target_id") or ""
        s = next((x for x in (case_dict.get("people", {}).get("suspects") or []) if x["id"] == sid), None)
        if not s:
            return None, "请选择要搜检的嫌疑人"
        tr = st["suspects_state"][sid]["_truth"]
        active = set(law_context.get("active_laws") or [])
        lawful = has_local_suppression(case_dict, law_context) or "law_guaranteed_liberties" not in active
        is_cul = tr["truth_mode"] == "lying"
        sname = s.get("name")
        st["force_search_count"] = int(st.get("force_search_count") or 0) + 1
        st["suspects_state"][sid]["alert"] = clamp(st["suspects_state"][sid]["alert"] + 18)
        st["suspects_state"][sid]["trust"] = clamp(st["suspects_state"][sid]["trust"] - 12)
        if is_cul:
            e = _new_evidence(st, "motive", f"{sname}宅中搜出的物件", f"差役在{sname}住处夹墙里翻出与本案现场相合的物什（{tr['scene_phys'][:20]}）", 2,
                              subject_id=sid, tag="hidden_stash", lawful=lawful, reliability=88,
                              refute_tags=["tool_binding", "lie_timeline"])
            fact_line = f"在其住处夹墙里搜出与现场相合的物件"
        else:
            e = _new_evidence(st, "means", f"{sname}家中日常器具", f"从{sname}家中搜出的主要是日常营生器具与账目纸页，登记在册", 1,
                              subject_id=sid, tag="seized_goods", lawful=lawful, reliability=80, refute_tags=[])
            fact_line = "搜出的多是日常用物与家计账本，暂未见到异常藏物"
        items.append(e)
        notes.append(f"对{sname}住所作强行搜检" + ("（手续齐备）。" if lawful else "（程序存瑕疵，庭审可能被质）。") + fact_line + "。")
        facts.append(fact_line)
        points.append(fact_line)
        speaker = {"name": "带队差役头", "role_zh": "领班缉捕差役", "persona": "干练老练的公门中人", "speech_style": "回禀口语干脆利落"}
        local = [f"回老爷，小的们把{sname}屋里翻了个遍，{fact_line}，东西已经封存带回。"]
    return st, _pack_result(st, req, aid, items, notes, facts, points, local, speaker, eids_override=None)


def _act_cells(aid, st, req, case_dict, law_context, cfg):
    c = case_dict.get("case") or {}
    sid = req.get("target_id") or ""
    s = next((x for x in (case_dict.get("people", {}).get("suspects") or []) if x["id"] == sid), None)
    if not s:
        return None, "请选择班房里要提审的嫌疑人"
    sst = st["suspects_state"][sid]
    tr = sst["_truth"]
    speaker = _speaker_for_suspect(s)
    topic = req.get("topic") if req.get("topic") in TOPICS else "行踪"
    items, notes, facts, points, local = [], [], [], [], []
    mood_lbl = "心存戒备，说话留三分"
    is_cul = tr["truth_mode"] == "lying"
    line_count = 2

    if aid == "cell_question":
        _apply_tone(sst, req.get("tone"))
        sst["guard"] = clamp(sst["guard"] - 8)
        sst["trust"] = clamp(sst["trust"] + 6)
        rep_key = f"cell_question|{sid}|{topic}"
        repeat = rep_key in st["_used_repeat_keys"]
        st["_used_repeat_keys"].append(rep_key)
        idx = _topic_slot_idx(topic)
        slot = tr["slots"][idx]
        open_lbl = open_label(sst)
        if repeat and cfg.get("crime_suspect_repeat_diminishing", True):
            notes.append(f"同一话题再问起时{s.get('name')}只重复先前说法，未添新内容。")
            local = ["这话小的方才已经回过了，句句是实，实在没有再添的。", "老爷若不信，只管去外头查，小的还是那句话。"]
            mood_lbl = "被反复追问同一处，有些不耐烦"
            line_count = 2
        else:
            claim = slot["claim_text"]
            stmt = _new_statement(st, sid, topic, claim, lawful=True, slot_id=slot["slot_id"], refute_tags=slot["refute_tags"])
            notes.append(f"记下{s.get('name')}关于「{topic}」的口供：{claim[:32]}。")
            facts.append(f"该人关于{topic}的供述是：{claim}")
            local = [claim[:42] + ("。" if not claim.endswith("。") else ""), "大人明鉴，小的一个本分人，哪敢拿假话糊弄您。"]
            mood_lbl = "顺着问话小心作答，留意堂上脸色"
            if slot["is_lie"] and open_lbl in ("缄默", "支吾"):
                mood_lbl = "嘴硬撑着圆谎，眼神却有些闪躲"
                local = ["我、我那会儿确实没离开过那处，凭空疑心可是要屈死小人的。", claim[:36] + "……"]
            elif open_lbl in ("松动", "畅所欲言"):
                e = _new_evidence(st, "time" if topic in ("行踪", "当日见闻") else ("motive" if topic == "财货" else "network"),
                                  f"{s.get('name')}供述笔录", f"{s.get('name')}供称：{claim}", 1,
                                  subject_id=sid, tag="oral_statement", lawful=True, reliability=72,
                                  refute_tags=slot["refute_tags"])
                items.append(e)
                if is_cul and topic == "行踪":
                    facts.append(f"他话里其实透出案发前后曾靠近{c.get('scene') or '现场'}一带的口风")
                    points.append("在口风里透出一点去过现场附近、又赶紧往回收的破绽")
            line_count = 2
    elif aid == "cell_empathy":
        _apply_tone(sst, req.get("tone") or "宽言")
        sst["trust"] = clamp(sst["trust"] + 14)
        sst["guard"] = clamp(sst["guard"] - 10)
        if sst["trust"] >= 62:
            if not is_cul:
                aid_tag = f"alibi_hint:{sid}"
                e = _new_evidence(st, "time", f"{s.get('name')}自陈落脚处", f"{s.get('name')}供称案发前后在{tr['actual_spot']}歇脚，称有同坐茶客可资对证", 2,
                                  subject_id=sid, tag="alibi_hint", reliability=85,
                                  refute_tags=[], kind="alibi_hint")
                items.append(e)
                st["suspects_state"][sid]["alibi_hint_given"] = True
                facts.append(f"该人卸下心防说出可去对证的落脚点：{tr['hidden_fact']}")
                points.extend(["真心感激老爷肯听他说话", f"说出可去查证的具体落脚处（{tr['actual_spot']}）"])
                notes.append(f"{s.get('name')}动了真情，供出可去街坊铺户核对的落脚细节，建议去茶肆核查。")
                local = [f"老爷肯这么跟小的说话，小的心里踏实了。{tr['hidden_fact']}，您派人一问便知！"]
            else:
                e = _new_evidence(st, "network", f"{s.get('name')}言谈中露出的往来", f"{s.get('name')}在闲谈中提及案发前后曾去{tr['actual_spot']}一带走动，随后又匆匆离去", 2,
                                  subject_id=sid, tag="network_trace", reliability=82, refute_tags=["network_trace", "lie_timeline"])
                items.append(e)
                facts.append(f"套出其人案发前后曾在{tr['actual_spot']}一带露过面")
                points.append(f"无意间说漏曾在{tr['actual_spot']}附近露过面，随即想岔开话头")
                notes.append(f"{s.get('name')}卸下部分心防，言谈间漏出案发前后的行踪碎片。")
                local = ["老爷体恤，小的也不敢再瞒……那日我确在外头转过一圈，可也就看了一眼就回了，旁的实在不知！"]
            mood_lbl = "心怀感激，话匣子打开"
        else:
            notes.append(f"{s.get('name')}戒心虽稍缓，仍只肯说些场面话。")
            facts.append("对方戒心尚未全消，只肯重复些不相干的客套话")
            points.append("嘴上谢过老爷宽宏，对要紧事仍含糊其辞")
            mood_lbl = "有些动摇但仍留着戒心"
            local = ["老爷这话说到小的痛处了……只是这案子牵涉太大，小的还得再想想，实在怕牵累家里。"]
        line_count = 1 if sst["trust"] < 60 else 2
    elif aid == "cell_confront":
        ev_obj = _find_ev(st, req.get("evidence_id") or "")
        if not ev_obj:
            return None, "请先勾选一件已持有的证物再对质"
        tags = set(ev_obj.get("refute_tags") or [])
        matched_slot = None
        for sl in tr["slots"]:
            if tags & set(sl.get("refute_tags") or []):
                matched_slot = sl
                break
        if matched_slot is None and (ev_obj.get("tag") in CONFRONT_CONFLICT_TAGS and ev_obj.get("subject_id") in ("", sid)):
            matched_slot = tr["slots"][0]
        eid = ev_obj["eid"]
        if matched_slot:
            sst["contra"] = int(sst.get("contra") or 0) + 1
            sst["guard"] = clamp(sst["guard"] - 18)
            sst["alert"] = clamp(sst["alert"] + 12)
            matched_slot["exposed"] = True
            for stm in sst.get("statements") or []:
                if stm.get("slot_id") == matched_slot["slot_id"]:
                    stm["exposed"] = True
            notes.append(f"证物「{ev_obj['label']}」与{s.get('name')}先前供述当堂对出冲突，其人已暴露第 {sst['contra']} 处矛盾。")
            facts.append(f"先前说「{matched_slot['claim_text'][:32]}」，如今被「{ev_obj['label']}」当场驳住，且案发时真正落脚处在{tr['actual_spot']}")
            points.extend([f"被「{ev_obj['label'][:14]}」问住，当堂认下先前话里有假", f"声气发虚地往「{tr['actual_spot']}」或寻常小事上往回找补"])
            local = ["（额头冒汗，手指绞着衣角）这、这签票……许是伙计记错了日子，我、我再想想那日去的到底是哪儿……",
                     "老爷饶恕，我确是去了那一趟，可我真没干那伤天害理的事啊！"]
            mood_lbl = "被证据戳中软肋，强作镇定却露了怯"
        else:
            sst["trust"] = clamp(sst["trust"] - 10)
            sst["guard"] = clamp(sst["guard"] + 6)
            notes.append(f"所持「{ev_obj['label']}」与{s.get('name')}当前供述对不上茬口，未能驳倒对方。")
            facts.append(f"玩家拿出的「{ev_obj['label']}」其实驳不倒他的话，他心里反倒有了底气")
            points.append("指出这件证物跟自己的话并不相干，神色比先前稳了几分")
            local = [f"老爷，这{ev_obj['label']}是衙门里查出来的东西，可跟我方才说的那桩事挨不上边啊，您再细细瞧瞧。"]
            mood_lbl = "见对方拿错证据，暗暗松了口气"
        req = dict(req, _confront_ev_label=ev_obj["label"])
    elif aid == "torture":
        sst["guard"] = clamp(sst["guard"] - 25)
        sst["trust"] = clamp(sst["trust"] - 30)
        sst["alert"] = clamp(sst["alert"] + 20)
        st["torture_count"] = int(st.get("torture_count") or 0) + 1
        confess_text = f"{s.get('name')}在刑具之下画了押，口供称涉案经过，但未供出可独立核对的物证位置"
        e = _new_evidence(st, "means", f"{s.get('name')}刑讯画押供单", confess_text, 1,
                          subject_id=sid, tag="torture_confession", lawful=False, reliability=45,
                          kind="confession")
        e["_is_torture"] = True
        e["_false_confession"] = not is_cul
        items.append(e)
        _new_statement(st, sid, "画押口供", confess_text, lawful=False)
        notes.append(f"对{s.get('name')}施用刑讯取得画押供单（程序非法、可靠性低，庭审若强采将损及官声）。")
        facts.append("刚受过刑讯，身上疼痛，只求赶紧画押了事，随口把罪名揽下")
        points.extend(["哭诉皮肉受苦、声音发颤", "按衙役教的话画押认下，恳求老爷息刑"])
        local = ["（浑身发抖，话不成句）别……别打了，老爷让我画押我就画，都依老爷的……", "我认，我全认，只求给个痛快，别再动刑了……"]
        mood_lbl = "刑后惊惧，唯求速死"
        line_count = 2
        req = dict(req, _torture=True)
    else:
        return None, "未知班房行动"

    sp = speaker
    res = _pack_result(st, req, aid, items, notes, facts, points, local, sp)
    res["mood_label"] = mood_lbl
    res["line_count"] = line_count
    res["target_id"] = sid
    res["speaker_name"] = s.get("name")
    res["speaker_role_zh"] = speaker["role_zh"]
    return st, res


def _pack_result(st, req, aid, items, notes, facts, points, local, speaker, eids_override=None):
    spec = ACTION_MAP[aid]
    eids = [e["eid"] for e in items] if eids_override is None else list(eids_override)
    player_said = req.get("player_said") or spec["name"]
    return {
        "ok": True, "action_id": aid, "action_zh": spec["name"],
        "room_id": spec["room_id"], "room_zh": room_name_for(spec["room_id"], st.get("_case_dict") or {}) if st.get("_case_dict") else ROOM_SPECS[spec["room_id"]]["name"],
        "player_said": player_said, "program_note": " ".join(notes) or "本轮查访已记入侦讯底簿。",
        "eids_gained": eids, "ap_cost": int(req.get("_cost_ap", spec["cost_ap"])),
        "llm_mode": spec.get("kind", "program"),
        "speaker_name": speaker.get("name"), "speaker_role_zh": speaker.get("role_zh"),
        "persona": speaker.get("persona", ""), "speech_style": speaker.get("speech_style", ""),
        "mood_label": req.get("_mood_label") or "平静开口作答",
        "mood_candidates": MOOD_CANDIDATES, "line_count": int(req.get("_line_count") or (len(local) or 1)),
        "required_points": list(points or facts)[:4], "allowed_facts": list(facts)[:6],
        "local_replies": [{"speaker_name": speaker.get("name"), "text": t} for t in (local or ["……"])] ,
        "local_mood": "平静", "_req": req,
    }


def _act_coroner(aid, st, req, case_dict, law_context, cfg):
    c = case_dict.get("case") or {}
    ev = case_dict.get("evidence") or {}
    has_corpse = bool(c.get("has_corpse", True))
    trk = (case_dict.get("trick") or {}).get("key") or ""
    scene_phys = ev.get("scene_phys") or "现场器物擦痕与泥渍"
    speaker = {"name": "仵作老宋", "role_zh": "衙门资深仵作与物性检验师", "persona": "严谨老成，只认手上验出来的门道", "speech_style": "格目术语掺着大白话，报尺寸和药色很准"}
    items, notes, facts, points, local = [], [], [], [], []

    if aid == "coroner_autopsy":
        st["autopsy_done"] = True
        if has_corpse:
            txt = f"仵作格目载明：死者致命创伤为钝器击砸类伤痕，创口深浅与{scene_phys[:22]}相合，死亡时段在{c.get('time','入夜')}前后"
            lbl = "验尸格目正本"
        else:
            txt = f"伤科与物性检验载明：涉案物件与破损痕迹指向利器或重物撬动，遗留{scene_phys[:26]}，作案时辰约在{c.get('time','入夜')}前后"
            lbl = "伤损物性检验格目"
        tag = "autopsy_report"
        refute = ["lie_timeline"]
        e = _new_evidence(st, "means", lbl, txt, 2, tag=tag, reliability=90, refute_tags=refute)
        if st.get("sealed_autopsy") or st.get("cordon_done"):
            e["sealed"] = True
        items.append(e)
        notes.append("仵作开出正式检验格目，定明创伤类别、死亡（或事发）时段窗与物证特征。")
        local = [f"老爷，格目填妥了：{txt[7:48]}……这一条条都有凭据，不怕人翻。"]
    elif aid == "coroner_tox_lab":
        e0 = _pick_evidence_arg(st, req)
        if not e0:
            return None, "请先取得至少一件证物再送化验"
        e0["strength"] = clamp(int(e0.get("strength") or 1) + 1, 1, 3)
        e0["reliability"] = clamp(int(e0.get("reliability") or 80) + 10, 20, 100)
        e0["tag"] = "tox_refined" if e0.get("tag") in ("scene_trace", "oral_statement") else e0.get("tag")
        st["tox_done"] = True
        notes.append(f"药毒与成分化验完成：「{e0['label']}」的成分来源已核清，证明强度升为 {e0['strength']} 级。")
        facts.append(f"药铺水银试法验明「{e0['label']}」所含的杂质与本地市面所售相合，并非来路不明的劣货")
        points.extend([f"讲清化验药色反应，确认「{e0['label']}」成分可靠", "顺带指出这类东西在市井药铺里的来路"])
        local = [f"回老爷，用银针和药汤试过三回了，这{e0['label']}里头掺的东西，跟本县南货铺里卖的货色对得上号！",
                 "成色纯粹，先前那点含糊的地方如今都能落到纸面上。"]
    elif aid == "coroner_hand_compare":
        sid = req.get("target_id") or ""
        s = next((x for x in (case_dict.get("people", {}).get("suspects") or []) if x["id"] == sid), None)
        if not s:
            return None, "请选择要比对器具的嫌疑人"
        sst = st["suspects_state"][sid]
        is_cul = sst["_truth"]["truth_mode"] == "lying"
        tools = s.get("tool_items") or []
        tname = "、".join(str(t) for t in tools[:2]) or (s.get("good_name") or "随身工具")
        if is_cul:
            e = _new_evidence(st, "means", f"{s.get('name')}器具伤痕比对单",
                              f"比对发现{s.get('name')}惯用的「{tname}」刃口缺口与现场遗留痕宽相合，吻合处有三",
                              2, subject_id=sid, tag="tool_binding", reliability=87, refute_tags=["tool_binding"])
            items.append(e)
            notes.append(f"器具比对命中：{s.get('name')}常备器具痕迹与本案现场痕宽吻合。")
            facts.append(f"该人惯用的「{tname}」刃口缺口与现场痕宽严丝合缝")
            points.extend([f"直说「{tname}」的缺口与现场痕迹对得上", "嘱咐老爷庭审时让此人自己辨看痕迹"])
            local = [f"老爷您瞧这道缺口，正是{tname}崩出来的茬口，宽窄分毫不差！",
                     "我把比对的样子都描在纸上了，堂上一验便知真假。"]
        else:
            sst["tool_mismatch"] = int(sst.get("tool_mismatch") or 0) + 1
            e = _new_evidence(st, "identity", f"{s.get('name')}器具不符勘记",
                              f"{s.get('name')}惯用器具（{tname}）的尺寸、刃角与现场痕迹不符，未见使用痕",
                              1, subject_id=sid, tag="tool_mismatch", reliability=82, refute_tags=[])
            items.append(e)
            if sst["tool_mismatch"] >= 2 or (sst.get("alibi_hint_given") and sst["tool_mismatch"] >= 1):
                sst["alibi_verified"] = True
            notes.append(f"器具比对不符：{s.get('name')}惯用器具与现场痕迹对不上（排除记录 +1）。")
            facts.append(f"该人惯用的「{tname}」跟现场痕迹大小宽窄全然不合")
            points.extend(["如实禀明器具与伤痕不合，这人手里的家伙对不上号", "提醒老爷莫只凭平日常用的物件冤枉人"])
            local = [f"老爷明察，这{tname}的口子和现场的痕子对不上，差着老大一截呢。", "依小的看，单凭他平日里使的家伙，倒该先把他从疑心里摘出来。"]
    elif aid == "coroner_seal_copy":
        st["sealed_autopsy"] = True
        for e in st.get("evidence_list") or []:
            if e.get("axis") == "means":
                e["sealed"] = True
        notes.append("仵作格目副本已火漆封存、三人画押，后续堂上质疑鉴定调换时可凭副本自明。")
        local = ["副本已经火漆封好，上头盖了验房的戳记，往后谁也说不上换纸改字的闲话。"]
    else:
        return None, "未知检验房行动"
    res = _pack_result(st, req, aid, items, notes, facts, points, local, speaker)
    res["line_count"] = max(1, min(2, len(local)))
    if aid in ("coroner_autopsy", "coroner_seal_copy"):
        res["line_count"] = 1
    return st, res


def _act_evidence(aid, st, req, case_dict, law_context, cfg):
    evs = st.get("evidence_list") or []
    items, notes, facts, points, local = [], [], [], [], []
    speaker = {"name": "库房书办老钱", "role_zh": "证物签押库房书办", "persona": "办事谨慎、怕担干系的老书办", "speech_style": "一口公事公办的库房腔，报编号清楚"}
    if aid == "ev_lab_chain":
        e1 = _find_ev(st, req.get("evidence_id") or "") if req.get("evidence_id") else None
        e2 = _find_ev(st, req.get("evidence_id2") or "") if req.get("evidence_id2") else None
        if not e1 or not e2 or e1["eid"] == e2["eid"]:
            cand = sorted(evs, key=lambda x: (-x["strength"], -x["reliability"]))
            if len(cand) < 2:
                return None, "需至少两件不同证物才能拼合链条"
            if e1 and not e2:
                e2 = next((x for x in cand if x["eid"] != e1["eid"]), None)
            else:
                e1, e2 = cand[0], cand[1]
        strength = clamp(max(e1["strength"], e2["strength"]) + 1, 1, 3)
        cross_subject = bool(e1.get("subject_id") and e2.get("subject_id") and e1["subject_id"] != e2["subject_id"])
        subj = e1.get("subject_id") or e2.get("subject_id") or ""
        e = _new_evidence(st, e1.get("axis") or "means", f"{e1['label']}链条合卷",
                          f"经库房比对拼合「{e1['label']}」与「{e2['label']}」：两处记载的时间与物件去向彼此衔接，形成完整链条",
                          strength, subject_id=subj, tag="evidence_chain", reliability=88,
                          sealed=bool(e1.get("sealed") and e2.get("sealed")), refute_tags=["lie_timeline"])
        items.append(e)
        notes.append(f"证物链条拼合完成：「{e1['label']}」+「{e2['label']}」→ 合成「{e['label']}」（强度 {strength}）。")
        local = [f"老爷，两件东西的来路册子都核过了，{e1['label']}跟{e2['label']}在日子和经手人对得上，合订成一卷更有分量。"]
    elif aid == "ev_handwriting":
        trk = (case_dict.get("trick") or {}).get("key") or ""
        e0 = _pick_evidence_arg(st, req)
        tag = "paper_mismatch" if trk in ("forge_papers", "frame_report") else "handwriting_match"
        target_lbl = e0["label"] if e0 else "卷内留存的字纸"
        e = _new_evidence(st, "identity" if tag == "paper_mismatch" else "means", f"笔迹纸墨核验单",
                          f"笔帖式比对「{target_lbl}」与日常书写样本：纸墨产地、印章刀工与行笔习惯已逐项核明" + ("，查出补笔添字与仿刻印痕" if tag == "paper_mismatch" else "，未见整页仿写痕迹"),
                          2, tag=tag, reliability=88, refute_tags=["lie_timeline"] if tag == "paper_mismatch" else [])
        if e0:
            e0["sealed"] = True
        items.append(e)
        st["handwriting_done"] = True
        notes.append("完成笔迹、印鉴与纸墨刀工比对，核验单已归档。")
        facts.append(f"比对「{target_lbl}」的纸墨和刀工后，确有仿刻补笔痕迹" if tag == "paper_mismatch" else f"比对了「{target_lbl}」的纸墨刀工，写下核验底单")
        points.append("点明纸墨刀工的比对结论")
        local = [f"回老爷，纸墨和印章刀工都比对过了，核验单子已经押好字放在卷里，堂上随时能呈。"]
    elif aid == "ev_guard_seal":
        n = 0
        for e in evs:
            if not e.get("sealed"):
                n += 1
            e["sealed"] = True
            if not e.get("lawful") and e.get("tag") != "torture_confession":
                e["lawful"] = True
                e["reliability"] = clamp(e["reliability"] + 5)
        notes.append(f"库房对全部证物加封火漆、交叉押签（新封 {n} 件），防篡改保全完成。")
        local = ["回老爷，库里几件要紧物件全用火漆封死了，经手的三个书办都画了押，再没人动得了手脚。"]
    elif aid == "ev_sting_swap":
        sid = req.get("target_id") or ""
        s = next((x for x in (case_dict.get("people", {}).get("suspects") or []) if x["id"] == sid), None)
        if not s:
            return None, "请选择设饵的目标嫌疑人"
        sst = st["suspects_state"][sid]
        sst["alert"] = clamp(sst["alert"] + 15)
        if sst["_truth"]["truth_mode"] == "lying":
            e = _new_evidence(st, "motive", f"{s.get('name')}转移赃物夜查记",
                              f"差役扮作收旧货的贩子放话收赃，当夜便见有人提着包袱往{sst['_truth']['actual_spot']}方向摸去，箱底验出与本案相合的物件",
                              2, subject_id=sid, tag="hidden_stash", lawful=True, reliability=86,
                              refute_tags=["lie_timeline"])
            items.append(e)
            notes.append("设饵夜查奏效：差役埋伏截住连夜转移包袱的人，搜出涉案物件。")
            facts.append("放出收赃风声当夜，果然有人摸黑提着包袱转移，被我们的人堵个正着")
            points.append(f"绘声绘色描述夜里的埋伏与截住包袱的情景")
            speaker = {"name": "埋伏差役小头", "role_zh": "埋伏截赃的夜班差役", "persona": "兴奋利落，熬了半宿抓到现行", "speech_style": "压低嗓门的快活回禀腔"}
            local = ["老爷，鱼咬钩了！半夜里真有人摸黑往巷口搬箱子，小的们上去一拦，箱底那点东西可对上了！"]
        else:
            notes.append("设饵守了一夜，目标只是照常歇业关门，未见有异常转移物件。")
            facts.append("放风后那人反倒把铺子门关得更早，没见着藏东西的影子")
            points.append("无奈禀报夜里扑了个空，只瞧见人早早关门睡觉")
            speaker = {"name": "埋伏差役小头", "role_zh": "埋伏夜查的夜班差役", "persona": "守了半宿没收获，有些泄气", "speech_style": "挠着头回禀"}
            local = ["老爷，小的们守到三更天，那人天一黑就关门上板了，巷子里除了野狗连个鬼影子都没多。"]
    else:
        return None, "未知证物房行动"
    res = _pack_result(st, req, aid, items, notes, facts, points, local, speaker)
    res["line_count"] = max(1, min(2, len(res["local_replies"])))
    return st, res


def _act_teahouse(aid, st, req, case_dict, law_context, cfg):
    c = case_dict.get("case") or {}
    items, notes, facts, points, local = [], [], [], [], []
    if aid == "tea_witness_talk":
        w = _find_witness(st, req.get("target_id") or "")
        w["cooperate"] = clamp(w["cooperate"] + 20)
        w["fear"] = clamp(w["fear"] - 14)
        speaker = {"name": w["name"], "role_zh": short_role_zh(w, default="街坊"), "persona": w["persona"], "speech_style": w["speech_style"]}
        rep_key = f"tea_witness_talk|{w['id']}"
        repeat = rep_key in st["_used_repeat_keys"]
        st["_used_repeat_keys"].append(rep_key)
        if w["fear"] < 62 and not repeat:
            e = _new_evidence(st, "time" if w["is_primary"] else "identity",
                              f"{w['name']}茶叙笔录", w["base_fact"], 2 if w["is_primary"] else 1,
                              tag="witness_account", reliability=84 if w["fear"] < 40 else 72, refute_tags=["lie_timeline"] if w["is_primary"] else [])
            items.append(e)
            notes.append(f"证人{w['name']}喝过茶定了神，讲出一段可用见闻并记入笔录。")
            facts.append(w["base_fact"])
            points.append("把亲眼听见看见的事如实讲出来，语气带着余悸")
            local = [f"（捧着茶碗暖手）老爷，既然您肯给个安稳，我就把那天瞧见的都说了。{w['base_fact']}，我真是一句瞎话没掺。"]
        elif repeat:
            notes.append(f"{w['name']}又说了一遍先前的见闻，未添新话。")
            facts.append(w["base_fact"])
            points.append("还是先前那几句见闻，反复说自己记不大真了")
            local = ["老爷，我前头都跟您说了，就是那点儿事，我这脑子笨，再多也想不起来了。"]
        else:
            notes.append(f"证人{w['name']}心里还是害怕（顾虑 {w['fear']}），只敢含糊说几句街谈巷议。")
            facts.append("证人心里怕报复，只敢讲几句街坊间的传言，不肯把话说死")
            points.append("压低了嗓门说些听来的闲话，劝老爷别往外说是自己讲的")
            local = ["（四下张望）外头有人盯着呢，老爷，我只敢悄悄说一句，街面上都在传那几天有生面孔晃悠，多的我可不敢讲……"]
        res = _pack_result(st, req, aid, items, notes, facts, points, local, speaker)
        res["line_count"] = 1 if w["fear"] >= 62 else 2
        res["target_id"] = w["id"]
        res["speaker_name"] = w["name"]
        return st, res

    speaker = {"name": "茶肆陈掌柜", "role_zh": "街巷茶肆掌柜兼消息灵通人", "persona": "八面玲珑，南来北往的客人都爱跟他聊两句", "speech_style": "热络市侩的买卖人腔，懂得察言观色"}
    if aid == "tea_verify_alibi":
        sid = req.get("target_id") or ""
        s = next((x for x in (case_dict.get("people", {}).get("suspects") or []) if x["id"] == sid), None)
        if not s:
            return None, "请选择要核查行踪的嫌疑人"
        sst = st["suspects_state"][sid]
        is_cul = sst["_truth"]["truth_mode"] == "lying"
        speaker = {"name": "南街更夫老耿", "role_zh": "打更三十年的老更夫兼茶肆常客", "persona": "记性极好，认死理，听见时辰不对就较真", "speech_style": "更次背得滚瓜烂熟，讲事实一板一眼"}
        if is_cul:
            e = _new_evidence(st, "time", f"核查{s.get('name')}行踪的签票更次证",
                              f"铺户与更夫当面对簿：{s.get('name')}自称案发时辰守在原处，然更夫二更巡过与渡口签票时辰均证明其人当时并不在该处",
                              2, subject_id=sid, tag="timeline_conflict", reliability=90,
                              refute_tags=["lie_timeline"])
            sst["contra"] = int(sst.get("contra") or 0) + 1
            sst["guard"] = clamp(sst["guard"] - 12)
            items.append(e)
            notes.append(f"行踪核查戳穿{s.get('name')}的时间说辞：更次与签票均证明其当时不在自称之地，矛盾 +1。")
            facts.append(f"更夫与铺户都证实那人报的时辰对不上，二更巡街时根本没见他在他自称的地方")
            points.append("把更次和渡口签票一对，明明白白指出那人先前在撒谎")
            local = ["老爷，老朽巡了三十年夜，几时敲的梆子错不了！那人非说那会儿守在铺里，可我二更打门前过时，铺门闩得好好的，里头黑洞洞没一个人！"]
        else:
            sst["alibi_verified"] = True
            e = _new_evidence(st, "identity", f"{s.get('name')}不在场核验证",
                              f"经铺户、更夫与茶棚掌柜三方对证：{s.get('name')}案发时段确在{st['suspects_state'][sid]['_truth']['actual_spot']}一带活动，多人可作证",
                              2, subject_id=sid, tag="alibi_verified", reliability=92, kind="alibi_verified")
            items.append(e)
            notes.append(f"行踪核查证实：{s.get('name')}在案发时段有确凿落脚地与证人（可作排除依据）。")
            facts.append(f"铺户、更夫与茶棚掌柜都记得案发那会儿见过那人，行踪对得上")
            points.append("痛快给出不在场的人证，说那人当时确实在那条街上，与出事的地方隔得远")
            local = ["老爷，我敢拿脑袋担保，那会儿他就在茶棚坐着喝茶呢，三个人都瞧见了，您可别错怪了好人呐！"]
    elif aid == "tea_tip_trace":
        st["tip_origin"] = True
        e = _new_evidence(st, "network", "揭帖书坊纸墨来源单",
                          f"顺藤摸瓜查到近日散出的匿名揭帖与字条用的是同一批竹纸，书坊伙计供出誊写者的口音与包裹落点特征",
                          2, tag="tip_origin", reliability=84, refute_tags=["lie_timeline"])
        items.append(e)
        notes.append("追查揭帖来源取得进展：书坊纸墨批次与誊写者口音特征已录。")
        facts.append("散在外头的匿名字条出自城南一家纸铺的同批竹纸，送纸的人说话带点外路口音")
        points.append("凑近了说书坊伙计透露的纸批和口音秘密")
        local = ["老爷，您来巧了，前儿夜里确实有人来买这种带斑点的竹纸，付钱的手指头缝里还有墨渍呢，我悄悄跟您说……"]
    elif aid == "tea_public_rumor":
        e = _new_evidence(st, "network", "市井听风汇总纸",
                          f"自放出「赃物已被寻获」的风声后，茶肆酒肆里几种口径的议论都在传：案发后有人急着打听县衙何时开堂、哪些证物被封存",
                          1, tag="rumor_trace", reliability=70)
        items.append(e)
        st["gentry_initial_mod"] = int(st.get("gentry_initial_mod") or 0) + 2
        notes.append("市井放风引发议论，三教九流的说法已汇总成一页耳风记。")
        facts.append("风声放出去后，有人连夜打听赃物下落，也有人赶着来茶楼洗手装没事人")
        points.append("眉飞色舞学几个茶客听了风声后的慌乱模样")
        local = ["哎哟老爷，您是不知道，早上那风声一传开，西头那桌两位爷们茶钱都没喝完就起身走了，脸白得跟纸似的！"]
    else:
        return None, "未知茶肆行动"
    res = _pack_result(st, req, aid, items, notes, facts, points, local, speaker)
    res["line_count"] = 2 if len(local) > 1 or aid == "tea_public_rumor" else 1
    return st, res


def _act_archive(aid, st, req, case_dict, law_context, cfg):
    trk = (case_dict.get("trick") or {}).get("key") or ""
    items, notes, facts, points, local = [], [], [], [], []
    speaker = {"name": "户房当值书吏", "role_zh": "县衙户房管册书吏", "persona": "常年坐衙抄书的内行，懂规矩也懂门道", "speech_style": "斯文小心，说官话也带一点书吏的油滑"}
    if aid == "arc_audit_ledger":
        clean_key = trk in ("bribe_clerks", "destroy_ledger") and not st.get("audit_clean")
        tag = "ledger_anomaly"
        txt = (f"核对户房流水底簿发现一笔被涂去半行的银钱经手记录，朱批添改处墨色斑驳，与案发前后数日钱货进出相合")
        strength = 2
        refute = ["lie_timeline"]
        st["audit_clean"] = True
        notes.append("核查户房账底找出涂改添补痕迹，录得账目异常证据；账本已当场加签防再改。")
        facts.append("底簿上有半行银钱记录被米汤药水洗过，对着窗光看还能认出原字")
        points.append("指着纸页透亮的洗痕，把涂改前后的数目讲清楚")
        local = ["老爷您把灯凑过来照照，这页纸背透着光呢，原先的数儿叫人用药水洗过，小的把原来的字描下来了！"]
    elif aid == "arc_registry":
        sid = req.get("target_id") or ""
        s = next((x for x in (case_dict.get("people", {}).get("suspects") or []) if x["id"] == sid), None)
        sname = s.get("name") if s else None
        if trk in ("alias_identity", "disguise"):
            e = _new_evidence(st, "identity", "户籍契据真名核对单",
                              f"调户籍婚书底册比对保甲连坐册：涉案人惯用名之外另有旧籍原名，籍贯与寄居年数均在册可查",
                              2, subject_id=sid or "", tag="registry_identity", reliability=90, refute_tags=["lie_timeline"])
            facts.append("户籍黄册里查到了这人早年的旧名和真实籍贯，保甲簿内也是同一个名字")
            points.append("讲出黄册里的旧名与寄居年份")
            local = ["老爷，黄册跟婚书底本都翻出来了，这人早年报过一个旧名，保甲簿里一笔一笔记得清楚。"]
        else:
            e = _new_evidence(st, "identity", f"{sname or '涉案人'}户籍身份核单",
                              f"户籍与契据底册核对：{sname or '涉案人'}籍贯、居址与保甲登记相符，未发现冒名顶籍情事",
                              1, subject_id=sid or "", tag="registry_clean", reliability=88)
            facts.append("查过户籍底册，姓名籍贯都对得上号，没有冒名顶替")
            points.append("回禀户籍干净，姓名籍贯与保甲册一致")
            local = [f"回老爷，{sname or '这人'}的籍貫居址在保甲簿里写得明明白白，画押花押也一样，身分是真的。"]
        items.append(e)
        notes.append("调取户籍与契据底册完成身份核验并留单。")
    elif aid == "arc_bribe_clerk":
        speaker = {"name": "告老书吏秦翁", "role_zh": "在县衙干了四十年的退休老书吏", "persona": "见过几代官的替换，眼里容不下沙子，讲义气也贪杯", "speech_style": "眯眼抿酒、慢条斯理讲衙门旧规矩"}
        if trk in ("bribe_clerks", "destroy_ledger") and not st.get("archive_restored"):
            st["archive_restored"] = True
            e = _new_evidence(st, "time", "老书吏找回的原卷残页",
                              f"秦翁凭记忆指出库中一本「遗失」副册的存放夹层，寻回未被抽换的原页，上面记着案发前后的真实经手记录",
                              2, tag="ledger_anomaly", lawful=True, reliability=88, refute_tags=["lie_timeline"])
            items.append(e)
            notes.append("老书吏认出补抄页纸色发新，凭旧档规矩从副册夹层找回原始记录页。")
            facts.append("被抽换的原页藏在副册蓝布函套夹层里，纸色比补抄的新页黄得多")
            points.append("得意地讲出自己当年定的装订规矩，指出补页纸色不对")
            local = ["嘿嘿，小年轻的这点手脚瞒不过我！当年卷宗怎么函套装订还是老头子我定的规矩，原页就压在蓝布函套夹层里，您一掏一个准！"]
        else:
            st["audit_clean"] = True
            notes.append("秦翁逐页验看纸色装订，确认卷宗各页一气呵成、未经抽换。")
            facts.append("翻遍了卷宗纸色和线脚，没看出抽页换纸的痕迹，可保堂上没人拿改卷说事")
            points.append("拍胸脯担保卷页都是原装的，没人动过手脚")
            local = ["老爷子我把纸捻子一根根捻过了，线脚纸色都是原装的，没叫人抽换过，您只管放心往堂上呈。"]
    elif aid == "arc_seal_print":
        e = _new_evidence(st, "means", "查封印版与伪契原页",
                          f"差役持手谕查封城南私刻铺面，当场起出雕版两块、仿刻木印三方与未散出的字纸底页，与案内文书刀法同源",
                          3, tag="sealed_blocks", lawful=True, reliability=92, refute_tags=["lie_timeline"])
        items.append(e)
        active = set(law_context.get("active_laws") or [])
        if "law_protected_speech" in active:
            st["gentry_initial_mod"] = int(st.get("gentry_initial_mod") or 0) - 8
        notes.append("查抄私刻铺面起获雕版、伪印与底页原物，已火漆封存入证物房。")
        facts.append(f"查封铺子时抄出两块雕版三方伪印，印出来的字跟案内文书笔势一个模子")
        points.append("高声回禀查抄缴获的印版数目与封箱情形")
        speaker = {"name": "查抄差役领班", "role_zh": "持手谕查抄的领班差役", "persona": "雷厉风行，办案得力", "speech_style": "干脆利落的公事回禀"}
        local = ["回老爷！私刻铺子已经封门，两块雕版、三方木印、一摞没散完的底纸全在这儿了，箱子贴好封条了！"]
    else:
        return None, "未知卷库行动"
    res = _pack_result(st, req, aid, items, notes, facts, points, local, speaker)
    res["line_count"] = 2 if aid == "arc_bribe_clerk" else 1
    return st, res


def _act_barracks(aid, st, req, case_dict, law_context, cfg):
    c = case_dict.get("case") or {}
    items, notes, facts, points, local = [], [], [], [], []
    speaker = {"name": "巡防营书吏", "role_zh": "营伍管籍书吏", "persona": "粗通文墨的行伍老卒出身，办事爽利", "speech_style": "行伍口吻，说番号时辰响亮清楚"}
    if aid == "bar_logistics":
        sid = req.get("target_id") or ""
        s = next((x for x in (case_dict.get("people", {}).get("suspects") or []) if x["id"] == sid), None)
        e = _new_evidence(st, "identity", f"{s.get('name') if s else '涉案人'}军籍岗哨核查单",
                          (f"核查营伍名册与岗哨签押：{s.get('name')}非在册军伍，或案发当夜另有明确岗哨签押可稽" if s else "核对营伍轮值名册，当值兵丁岗哨签押齐全，名册副本已带回"),
                          1, subject_id=sid or "", tag="barracks_roster", reliability=80)
        items.append(e)
        notes.append("核过营伍名册与岗哨表，相关军籍与轮值情况已录单带回。")
        local = ["老爷，名册和轮值表都在这儿了，哪个当兵的哪天守夜、哪天告假，签押一个不少，您一看便知。"]
    elif aid == "bar_train_schedule":
        sid = req.get("target_id") or ""
        s = next((x for x in (case_dict.get("people", {}).get("suspects") or []) if x["id"] == sid), None)
        sname = s.get("name") if s else "相关当事人"
        is_cul = bool(s and st["suspects_state"][sid]["_truth"]["truth_mode"] == "lying")
        if is_cul:
            e = _new_evidence(st, "time", f"{sname}班次签票底联",
                              f"站房船期签票底联载明：{sname}在案发当日辰时购票南下/渡江，回程签票与案发时段高度贴近，足以核对不在场说辞",
                              2, subject_id=sid, tag="station_pass_conflict", reliability=90,
                              refute_tags=["lie_timeline"])
            notes.append(f"调签票底联得关键跨城行踪证据：{sname}当日行程与自称地点冲突。")
            facts.append(f"签票底联白纸黑字写着{sname}那趟船的号数和开船时辰，跟他说的日子对不上")
            points.append(f"把签票上的船次和时辰一字一句念给老爷听")
            speaker = {"name": "站房司事", "role_zh": "码头站房管签票的司事", "persona": "做事精细，票根码得整整齐齐", "speech_style": "报票号与船期清晰流利"}
            local = ["老爷您过目，这就是底联存根，票号、船名、开船时辰都在这格子里，买主画押的字样也对得上！"]
        else:
            e = _new_evidence(st, "time", f"{sname}班次核查单",
                              f"核对站房与渡口班次底联：{sname}近日无跨城远行购票记录，其活动范围主要在本城一带",
                              1, subject_id=sid, tag="travel_check", reliability=78)
            notes.append(f"核查班次船期底联，未查出{sname}有异常跨城行程。")
            facts.append(f"翻遍了这几天的班次底联，没见着{sname}买远路票")
            points.append("说明票根上没查到此人的远行记录")
            speaker = {"name": "站房司事", "role_zh": "码头站房管签票的司事", "persona": "做事精细", "speech_style": "公事公办的回报腔"}
            local = ["回老爷，我把这半个月的票根翻了两遍，没瞧见这人的名字，想来没坐过远路的船车。"]
        items.append(e)
    elif aid == "bar_patrol_backup":
        st["escort_left"] = 3
        speaker = {"name": "巡防营带队武官", "role_zh": "巡防营把总武官", "persona": "嗓门洪亮、重然诺的军汉", "speech_style": "爽直的军营领命腔"}
        notes.append("巡防兵丁领命布控：后续 3 次主行动中证人问话更安心、秘密取证更稳，并可拦下一次毁证。")
        facts.append("已拨一队精干巡防兵丁随行弹压，街坊见了号衣秩序好了许多")
        points.append("大声领命，保证手下兵丁沿途把场面镇住")
        local = ["得令！卑职这就点十名干练弟兄换上号衣随老爷办事，保管街坊不敢喧哗，闲杂人等近不了身！"]
    elif aid == "bar_mobilize_suppression":
        sid = req.get("target_id") or ""
        s = next((x for x in (case_dict.get("people", {}).get("suspects") or []) if x["id"] == sid), None)
        if not s:
            return None, "请指定镇压警力协同搜捕的目标嫌疑人"
        sst = st["suspects_state"][sid]
        is_cul = sst["_truth"]["truth_mode"] == "lying"
        sst["guard"] = clamp(sst["guard"] - 20)
        sst["trust"] = clamp(sst["trust"] - 15)
        sst["alert"] = clamp(sst["alert"] + 25)
        for w in st.get("witnesses") or []:
            w["fear"] = clamp(w["fear"] + 15)
        st["gentry_initial_mod"] = int(st.get("gentry_initial_mod") or 0) - 6
        speaker = {"name": "镇压带队营弁", "role_zh": "奉本州法令执行镇压搜捕的营弁", "persona": "奉命行事、气势凌人，手腕强硬", "speech_style": "半是军人半是衙门的强硬腔"}
        if is_cul:
            e = _new_evidence(st, "means", f"镇压搜捕搜获{s.get('name')}物证单",
                              f"凭本州暴力镇压令封巷直搜{s.get('name')}宅院，在夹层暗柜内搜出涉案关键物什与沾污衣料，全程由镇压力量背书封签",
                              2, subject_id=sid, tag="tool_binding", lawful=True, reliability=92,
                              refute_tags=["tool_binding", "lie_timeline"])
            items.append(e)
            notes.append(f"凭暴力镇压令协同搜捕{s.get('name')}：取得合法程序背书的硬物证；街坊与士绅观感受挫。")
            facts.append(f"封巷搜院时当着邻里的面从暗柜里起出关键物什，搜获单已经盖了营印县印")
            points.append("禀报搜获的物什与盖印封存的清单")
            local = ["回大人！弟兄们把巷子两头都封死了，直进内院翻箱倒柜，暗柜夹层里这两样东西全起出来了，盖印的单据请大人过目！"]
        else:
            e = _new_evidence(st, "motive", f"{s.get('name')}住宅强搜清单",
                              f"凭镇压令对{s.get('name')}宅院全面搜检，抄走箱笼细软若干，经当场清点未见与本案直接相合之物",
                              1, subject_id=sid, tag="seized_goods", lawful=True, reliability=78)
            items.append(e)
            notes.append(f"凭暴力镇压令搜检{s.get('name')}宅院，未见关键罪证，邻里观感与民怨受损。")
            facts.append(f"翻遍了{s.get('name')}家里箱笼，抄走些细软，可跟案子要紧的地方没对上的东西")
            points.append("语气强硬地报上一堆抄出的箱笼物件，其实都是寻常家私")
            local = ["报告大人！那院子里外搜了个底朝天，箱子柜子全撬开了，就搜出这些细软家私，单子在这儿！"
                     "街坊围在门口指指点点，弟兄们把他们全喝退了。"]
    else:
        return None, "未知军营行动"
    res = _pack_result(st, req, aid, items, notes, facts, points, local, speaker)
    res["line_count"] = 2 if aid in ("bar_mobilize_suppression",) else 1
    return st, res


def _act_safehouse(aid, st, req, case_dict, law_context, cfg):
    items, notes, facts, points, local = [], [], [], [], []
    speaker = {"name": "暗桩联络人老莫", "role_zh": "密探暗桩接头人", "persona": "神出鬼没、口风极紧的内线老吏，只跟单线联络", "speech_style": "压低嗓门的耳语腔，话说一半留一半"}
    if aid == "safe_surveil":
        sid = req.get("target_id") or ""
        s = next((x for x in (case_dict.get("people", {}).get("suspects") or []) if x["id"] == sid), None)
        if not s:
            return None, "请选择要布眼监视的嫌疑人"
        sst = st["suspects_state"][sid]
        sst["surveilled"] = 3
        tr = sst["_truth"]
        log1 = f"盯梢第一日报：{s.get('name')}近日出门后绕道去了{tr['actual_spot']}附近，在巷口东张西望后进了茶馆"
        sst["surveil_logs"].append(log1)
        notes.append(f"密探已对{s.get('name')}布眼盯梢（持续 3 次主行动）：每次行动自动回报行踪接触，并压住其毁证反制。")
        local = [f"{log1}。底下人盯得死死的，他见了生人绕开走，下一步见了什么人要紧接头咱们都记下。"]
        return st, _pack_result(st, req, aid, items, notes, facts, points, local, speaker)

    if aid == "safe_ask_informant":
        sid = req.get("target_id") or ""
        if not sid:
            with_logs = [k for k, v in st["suspects_state"].items() if v.get("surveil_logs")]
            sid = with_logs[-1] if with_logs else ""
        s = next((x for x in (case_dict.get("people", {}).get("suspects") or []) if x["id"] == sid), None)
        if not s or not st["suspects_state"][sid].get("surveil_logs"):
            return None, "该嫌疑人暂无盯梢记录，请先执行秘密监视"
        sst = st["suspects_state"][sid]
        tr = sst["_truth"]
        is_cul = tr["truth_mode"] == "lying"
        st["informant_discount"] = 4
        detail = f"前日夜间二更前，{s.get('name')}在{tr['actual_spot']}附近跟一名戴斗笠的人碰了面，接过一个油纸包后分头快步离开" if is_cul else (
            f"这几日盯下来，{s.get('name')}除了去铺子里做活，就是绕到{tr['actual_spot']}买了点东西回家，没见过什么神秘人物")
        sst["surveil_logs"].append(f"暗桩细报：{detail}")
        if is_cul:
            e = _new_evidence(st, "network", f"暗桩盯梢{s.get('name')}接头记",
                              f"{detail}；暗桩已记下递物者的身形特征，可与后续证物对照", 2, subject_id=sid,
                              tag="network_trace", lawful=True, reliability=86, refute_tags=["network_trace"])
            items.append(e)
        else:
            notes.append(f"暗桩回报：近日未见{s.get('name')}与可疑人物串联，行踪大体寻常。")
        notes.append("暗桩交底了接头细节，后续对其搜检或设饵的手续成本降低。")
        facts.append(detail)
        points.append(f"压低声音描述盯梢看到的细节（地点在{tr['actual_spot']}一带）")
        local = [f"（凑到耳边）老爷您可别声张，底下兄弟瞧得真真的——{detail}。"]
    elif aid == "safe_dossier":
        sid = req.get("target_id") or ""
        s = next((x for x in (case_dict.get("people", {}).get("suspects") or []) if x["id"] == sid), None)
        sname = s.get("name") if s else "城中帮会与商号圈"
        sid_out = sid if s else ""
        e = _new_evidence(st, "network", f"{sname}邮检往来黑簿摘抄",
                          f"密探内档与邮检簿摘录：{sname}近月与外地会馆、同乡会信札往来频繁，信件经手人与案发前后活动线有交叉",
                          2, subject_id=sid_out, tag="network_trace", reliability=84, refute_tags=["network_trace"])
        items.append(e)
        notes.append(f"调阅密探邮检黑簿，摘录{sname}的书信网络与会馆往来线。")
        facts.append(f"邮检黑簿里记着{sname}跟省城、码头两边会馆的通信往来，有几封信日子就在案发前几天")
        points.append("翻开黑簿指出那几封案发前几天的信札日子")
        speaker = {"name": "密探头目", "role_zh": "专管内档的密探头目", "persona": "城府极深，只认手谕与章程", "speech_style": "冷淡公事腔，报条目一字不差"}
        local = ["手谕我核过了，邮检黑簿在这里。案发前七天里，有两封外埠信是寄到这条线上的，经手人的名字我已经用朱笔圈出来了。"]
    elif aid == "safe_informant":
        sid = req.get("target_id") or ""
        s = next((x for x in (case_dict.get("people", {}).get("suspects") or []) if x["id"] == sid), None)
        if s:
            sst = st["suspects_state"][sid]
            sst["_informant_boost"] = True
            sst["guard"] = clamp(sst["guard"] - 10)
            target_txt = f"{s.get('name')}"
        else:
            target_txt = "城中涉案圈子"
        e = _new_evidence(st, "motive", f"{target_txt}内线接头密报",
                          f"内线混入{target_txt}常去的茶局牌局，听到酒酣后有人抱怨最近风声太紧、急着把手里烫手的物件脱手",
                          2 if not s or st["suspects_state"][sid]["alert"] < 65 else 1,
                          subject_id=sid or "", tag="network_trace", reliability=80, refute_tags=["network_trace"])
        items.append(e)
        notes.append("内线已成功混入对方牌局茶局并递回首份密报，目标心防松动。")
        facts.append("牌桌上有人酒后说漏嘴，讲最近风声紧、得赶紧把一件烫手物件折价处理掉")
        points.append("带着酒气学和事佬酒后吐真言的口气")
        speaker = {"name": "内线小厮阿七", "role_zh": "刚混进对方圈子的内线耳目", "persona": "机灵胆大，刚回来复命还有些兴奋", "speech_style": "市井混子学话的机灵腔"}
        local = ["爷，我混进他们那桌牌局了！三圈牌下来那小子输了钱，嘴里直骂晦气，说手里有件烫手的东西急着脱手，我悄悄把话记下来了。"]
    else:
        return None, "未知暗桩行动"
    res = _pack_result(st, req, aid, items, notes, facts, points, local, speaker)
    res["line_count"] = max(1, min(2, len(local)))
    return st, res


def _end_tick(st, case_dict, cfg):
    notes = []
    surveilled_any = any(int(v.get("surveilled") or 0) > 0 for v in st["suspects_state"].values())
    for v in st["suspects_state"].values():
        if int(v.get("surveilled") or 0) > 0:
            v["surveilled"] = int(v["surveilled"]) - 1
            if int(v.get("surveilled") or 0) == 0:
                notes.append("一轮盯梢期满，暗桩把记下的行踪纸片整理归拢（可随时追问细节）。")
    if int(st.get("informant_pending") or 0) > 0:
        st["informant_pending"] = 0
    if st.get("escort_left", 0) > 0:
        st["escort_left"] -= 1
        if st["escort_left"] == 0:
            notes.append("随行巡防兵丁交班回营，协防状态结束。")
    seq = int(st.get("action_seq") or 0)
    if seq % 3 == 0:
        unsealed = [e for e in st.get("evidence_list") or [] if not e.get("sealed")]
        if st.get("escort_left", 0) > 0:
            st["patrol_saves"] = int(st.get("patrol_saves") or 0) + 1
            notes.append("巡防兵丁当街拦下一拨想要靠近证物房的闲杂人，库房未受滋扰。")
        elif surveilled_any:
            notes.append("暗桩盯梢牵制了外头的动静，本轮库房内证物安稳无损。")
        elif unsealed:
            victim_ev = unsealed[hash_int(case_dict.get("case_id"), seq, "t" + str(st["action_seq"])) % len(unsealed)]
            victim_ev["reliability"] = clamp(int(victim_ev.get("reliability") or 80) - 8, 30, 100)
            notes.append(f"库房走水潮气，未加火漆的「{victim_ev['label']}」纸面受潮发皱（可信度略降；可用火漆封卷保全）。")
        for w in st.get("witnesses") or []:
            w["fear"] = clamp(int(w.get("fear") or 40) + 4)
        if st.get("unrest", 0) >= 50:
            notes.append("街面议论激愤，茶肆里几位证人神色比先前更加慌张。")
    return notes


def move_room(state, room_id, case_dict, law_context, cfg=None):
    cfg = cfg or {}
    if room_id not in ROOM_SPECS:
        return state, {"ok": False, "error": "该处不属于本次可去查访的场所"}
    r_lock = room_lock_reason(case_dict, law_context, room_id, cfg)
    if r_lock:
        return state, {"ok": False, "error": r_lock}
    st = copy.deepcopy(state)
    if st["room_id"] != room_id:
        st["room_id"] = room_id
        st["room_moves"].append({"seq": st.get("action_seq", 0), "room_id": room_id, "room_zh": room_name_for(room_id, case_dict)})
        st["seq"] = int(st.get("seq", 0)) + 1
    return st, {"ok": True, "room_id": room_id, "room_zh": room_name_for(room_id, case_dict)}


def _target_name_for(req, case_dict, st):
    tid = req.get("target_id") or ""
    if not tid:
        return ""
    s = next((x for x in (case_dict.get("people") or {}).get("suspects") or [] if x.get("id") == tid), None)
    if s:
        return s.get("name") or ""
    w = next((w for w in st.get("witnesses") or [] if w["id"] == tid), None)
    return (w.get("name") or "") if w else ""


def step_recon(state, req, case_dict, law_context, cfg=None):
    cfg = cfg or {}
    if state.get("phase") != "recon":
        return state, {"ok": False, "error": "当前已不在侦察阶段"}
    req = dict(req or {})
    aid = req.get("action_id") or ""
    spec = ACTION_MAP.get(aid)
    if not spec:
        return state, {"ok": False, "error": "未知侦察行动"}
    rid = spec["room_id"]
    r_lock = room_lock_reason(case_dict, law_context, rid, cfg)
    if r_lock:
        return state, {"ok": False, "error": r_lock}

    st = copy.deepcopy(state)
    st["_case_dict"] = case_dict
    st["_current_action_id"] = aid
    av = action_availability(spec, st, case_dict, law_context, cfg, target_id=req.get("target_id"))
    if not av["enabled"]:
        return state, {"ok": False, "error": av["lock_reason"] or "当前条件不足，无法执行该行动"}

    target_id = req.get("target_id") or ""
    tkind = spec.get("target_kind")
    if tkind == "suspect" and target_id not in st["suspects_state"]:
        return state, {"ok": False, "error": "请先选定班房里的一名嫌疑人作为对象"}
    if tkind == "suspect_evidence":
        if target_id not in st["suspects_state"]:
            return state, {"ok": False, "error": "请选定对质的嫌疑人"}
        if not _find_ev(st, req.get("evidence_id") or ""):
            return state, {"ok": False, "error": "请勾选一件证物用于对质"}

    # 自由补充 → 拼进 player_said
    topic = req.get("topic") if req.get("topic") in (spec.get("topics") or []) else ""
    tone = req.get("tone") if req.get("tone") in TONES else ""
    tname = _target_name_for(req, case_dict, st)
    lead_parts = [f"{spec['name']}"]
    if tname:
        lead_parts.append(f"对象：{tname}")
    if topic:
        lead_parts.append(f"问点：{topic}")
    if aid == "cell_confront":
        ev0 = _find_ev(st, req.get("evidence_id") or "")
        if ev0:
            lead_parts.append(f"出示「{ev0['label']}」")
    lead = "（" + "，".join(lead_parts) + "）"
    ft = clean_free_text(req.get("free_text"), cfg.get("crime_turn_free_text_max_chars", 120))
    if ft:
        player_said = f"{lead} {tone or '郑重'}问道：「{ft}」"
    else:
        default_q = {
            "cell_question": f"你把案卷放到桌上，就「{topic or '行踪'}」一事细细盘问{tname}。",
            "cell_empathy": f"你屏退左右杂人，温言宽慰{tname}，晓以坦白从宽的利害。",
            "cell_confront": f"你将证物拍在案上，要{tname}当面把话圆上。",
            "torture": f"你令皂隶将刑具摆到堂前，喝令{tname}从实招来。",
            "scene_question_forensics": "你指着石灰圈出的痕迹，请仵作把现场细部与更次再掰开讲讲。",
            "scene_force_entry": f"你把手一挥，命差役立刻进{tname}屋内仔细搜检。",
            "coroner_hand_compare": f"你命人取{tname}平日常用的器具来，与现场痕印当场比对。",
            "tea_witness_talk": f"你在茶肆僻静角落坐下，请{tname}喝茶慢慢说当日见闻。",
            "tea_verify_alibi": f"你拿{tname}自报的行踪去向更夫铺户当面求证。",
            "ev_sting_swap": f"你安排人放出收赃的风声，派差役暗中盯着{tname}的动静。",
            "safe_surveil": f"你交给暗桩头目一张照片画像，命其派人日夜盯紧{tname}。",
            "safe_ask_informant": f"你把暗桩联络人叫进后堂，细问{tname or '盯梢目标'}近日的一举一动。",
        }
        q = default_q.get(aid)
        if not q:
            q = f"你吩咐手下：「去办——{spec['name']}。」"
            if tname:
                q += f"（对象：{tname}）"
        player_said = lead + q + (f"（语气：{tone}）" if tone and tone != "官腔" else "")

    st["room_id"] = rid
    st["ap"] = int(st.get("ap") or 0) - int(av["cost_ap"])
    st["ap_spent"] = int(st.get("ap_spent") or 0) + int(av["cost_ap"])
    st["_ap_acc_mandate"] = int(st.get("_ap_acc_mandate") or 0) + int(av["cost_ap"])
    while st["_ap_acc_mandate"] >= 3:
        st["_ap_acc_mandate"] -= 3
        st["mandate"] = min(70, int(st.get("mandate") or 0) + 4)
    st["funds"] = max(0, int(st.get("funds") or 0) - int(av["cost_funds"]))
    st["mandate"] = max(0, int(st.get("mandate") or 0) - int(av["cost_mandate"]))
    st["unrest"] = clamp(int(st.get("unrest") or 0) + int(av.get("unrest_delta") or 0))
    st["action_seq"] = int(st.get("action_seq") or 0) + 1
    req["_cost_ap"] = av["cost_ap"]
    req["player_said"] = player_said

    fn = _ROOM_HANDLERS.get(rid)
    st2, res = fn(aid, st, req, case_dict, law_context, cfg)
    if st2 is None or isinstance(res, str) or not res:
        return state, {"ok": False, "error": res or "行动未能执行"}
    st = st2
    st.pop("_case_dict", None)
    res["player_said"] = player_said
    res["room_zh"] = room_name_for(rid, case_dict)
    res["room_id"] = rid
    if "target_id" not in res:
        res["target_id"] = target_id
    res["target_name"] = tname or _target_name_for(res, case_dict, st)

    # 巡防协防加持
    if int(st.get("escort_left") or 0) > 0:
        for eid in res.get("eids_gained") or []:
            e0 = _find_ev(st, eid)
            if e0:
                e0["reliability"] = clamp(int(e0.get("reliability") or 80) + 4)

    # 盯梢期间追加一次简短盯梢附记
    for sid, sv in st["suspects_state"].items():
        if int(sv.get("surveilled") or 0) >= 2 and aid != "safe_surveil":
            nm = _suspect_name(case_dict, sid) or "盯梢对象"
            logs = sv.setdefault("surveil_logs", [])
            if len(logs) == 1:
                logs.append(f"盯梢续报：暗桩见{nm}今日在外头绕了两条巷子，未察觉身后有人跟着。")
            res["program_note"] = (res.get("program_note") or "") + f"（暗桩盯梢中：{nm} 周边动静已续记。）"

    tick_notes = _end_tick(st, case_dict, cfg)
    if tick_notes:
        res["program_note"] = (res["program_note"] + " " + " ".join(tick_notes)).strip()

    # 给模型准备公开物证摘要与近期问答摘录
    clues = sorted(st.get("evidence_list") or [], key=lambda e: (-e.get("strength", 1), -e.get("reliability", 80)))
    res["known_public_clues"] = [_ev_brief_line(e) for e in clues[:int(cfg.get("crime_turn_max_clues_in_prompt", 6))]]
    hist_n = int(cfg.get("crime_turn_history_n", 4))
    spk = res.get("speaker_name")
    hist = []
    for t in st.get("investigation_turns") or []:
        if t.get("speaker_name") == spk:
            rep = (t.get("replies") or [{}])[0].get("text", "")
            hist.append({"player": str(t.get("player_said", ""))[:80], "npc": str(rep)[:80]})
    res["recent_exchanges"] = hist[-hist_n:]
    res["scene_zh"] = f"{case_dict.get('year','')}年，{res.get('room_zh') or ''}，{(case_dict.get('case') or {}).get('place','本地')}"
    return st, res


_ROOM_HANDLERS = {
    "room_scene": _act_scene,
    "room_cells": _act_cells,
    "room_coroner": _act_coroner,
    "room_evidence": _act_evidence,
    "room_teahouse": _act_teahouse,
    "room_archive": _act_archive,
    "room_barracks": _act_barracks,
    "room_safehouse": _act_safehouse,
}


def append_recon_turn(state, res, replies, mood, fallback, ts=""):
    st = state
    turn = {
        "seq": int(st.get("action_seq") or 0),
        "room_id": res.get("room_id"), "room_zh": res.get("room_zh"),
        "action_id": res.get("action_id"), "action_zh": res.get("action_zh"),
        "target_id": res.get("target_id") or "", "target_name": res.get("target_name") or "",
        "speaker_name": res.get("speaker_name"), "speaker_role_zh": res.get("speaker_role_zh"),
        "player_said": res.get("player_said"), "replies": replies, "mood": mood,
        "program_note": res.get("program_note"), "eids_gained": list(res.get("eids_gained") or []),
        "ap_cost": res.get("ap_cost"), "fallback": bool(fallback), "ts": ts,
    }
    st.setdefault("investigation_turns", []).append(turn)
    st["seq"] = int(st.get("seq", 0)) + 1
    return turn
