#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""罪案互动小游戏 v2：第一幕动态多场所侦察纯函数状态机（0 LLM，服务端专用）。

核心能力：
1. 三态伤害分级（corpse / injury / none）与三层动态房间装配（core + specialist + context）；
2. 四维行动池（案型专属 / 时代科技产业 / 现行法律制度 / 线索触发渐进浮现）；
3. 实名证人双向对齐（每位清白嫌疑人与真凶谎言均绑定真实存在的具名证人）；
4. 真推理证物印证（戳谎矛盾卷 / 不在场互证卷 / 实证锁定链；不相干组合退回 AP 不产假卷）；
5. 5 种刑讯/逼供方式（含无痕暗审与秘密警察专属「威胁家人」），每次必出可核查真情报；
6. 0 AP 贴身助手引擎（纯程序 3 项快捷问诊 + 无真值泄露的 LLM 上下文构建）。
"""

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
    "law_secret_police", "law_shinsengumi", "law_third_section",
    "law_okhrana", "law_extraordinary_commission",
]

HIGH_PRESSURE_SPEECH_LAWS = {"law_censorship", "law_outlawed_dissent"}
FREE_SPEECH_LAWS = {"law_protected_speech", "law_right_of_assembly"}
HIGH_PRESSURE_MANDATE_LAWS = {"law_outlawed_dissent", "law_censorship"}
BONDAGE_LAWS = {"law_slave_trade", "law_legacy_slavery", "law_debt_slavery", "law_colonial_slavery", "law_serfdom"}
CHURCH_LAWS = {"law_state_religion", "law_people_of_the_book"}
INDUSTRIAL_WORDS = ("矿", "铁", "钢", "煤", "纺织", "机器", "制造", "兵工", "造船", "玻璃", "工具", "电机", "化工", "铁路", "工厂")
THEFT_TYPES = frozenset(("theft", "famine_theft", "robbery"))
BODILY_HARM_TYPES = frozenset(("assault", "robbery", "piracy"))

TOPICS = ["行踪", "财货", "关系", "当日见闻"]
TONES = ["宽言", "官腔", "试探", "威吓"]
MOOD_CANDIDATES = ["平静", "戒备", "委屈", "慌张", "松动", "恼怒", "感激", "含糊"]

# 全量可能场所顺序（实际每案由 resolve_active_rooms 动态装配 6-9 间）
ROOM_ORDER = [
    "room_scene", "room_cells",
    "room_coroner", "room_infirmary", "room_chancery", "room_customs",
    "room_press", "room_ransom_ops", "room_fire_bureau", "room_pawnshop",
    "room_evidence", "room_teahouse", "room_archive", "room_barracks",
    "room_guild_hall", "room_telegraph_bank", "room_safehouse",
]

ROOM_SPECS = {
    "room_scene": {
        "role": "core", "order": 10, "name": "案发现场", "icon": "勘",
        "subtitle": "初勘台与遗留痕迹",
        "desc": "案发地四周围着麻绳与差役，地上留着勘验白灰圈，正待逐项查勘。",
    },
    "room_cells": {
        "role": "core", "order": 20, "name": "班房·拘留室", "icon": "囚",
        "subtitle": "在押涉案人与狱卒",
        "desc": "木栅潮气氤氲，几名涉案人被分开拘在号房里，狱卒提着灯笼候在廊下。",
    },
    "room_coroner": {
        "role": "specialist", "order": 30, "name": "仵作房", "icon": "验",
        "subtitle": "验尸格目与毒物检验",
        "desc": "格目簿、银针与药箱摆在长案上，仵作净手后逐条检验尸身创痕与凶器。",
    },
    "room_infirmary": {
        "role": "specialist", "order": 30, "name": "官医验伤所", "icon": "医",
        "subtitle": "保辜验伤与跌打药簿",
        "desc": "药香与绷带气味弥漫，官医依保辜律令查验活体伤势、开具伤单与抓药线索。",
    },
    "room_chancery": {
        "role": "specialist", "order": 31, "name": "刑房鉴验室", "icon": "契",
        "subtitle": "文书纸墨与账目稽核",
        "desc": "长案上铺满涉案契纸、票据与底账，放大铜镜、朱泥印泥与水洗试纸一字排开。",
    },
    "room_customs": {
        "role": "specialist", "order": 31, "name": "海关货栈", "icon": "关",
        "subtitle": "市舶税册与关卡出入",
        "desc": "栈房里堆着待查货箱，验货司事翻检货单、税册与渡口关卡出入簿。",
    },
    "room_press": {
        "role": "specialist", "order": 31, "name": "报馆印务局", "icon": "印",
        "subtitle": "雕版墨迹与社团舆论",
        "desc": "铅字木版散在油墨台边，报人、书坊伙计与巡查差役正核对传单揭帖出处。",
    },
    "room_ransom_ops": {
        "role": "specialist", "order": 31, "name": "苦主宅邸·专案", "icon": "救",
        "subtitle": "寻踪布控与赎金交接",
        "desc": "苦主家属焦急等候音讯，差役在此比对勒索信纸墨、护卫联络渠道并部署营救。",
    },
    "room_fire_bureau": {
        "role": "specialist", "order": 31, "name": "营造火勘所", "icon": "火",
        "subtitle": "起火点与助燃物鉴验",
        "desc": "焦木与灰烬分装在木匣里，营造匠师细辨风向、火路及油烛硫磺泼洒痕。",
    },
    "room_pawnshop": {
        "role": "specialist", "order": 31, "name": "当铺行会", "icon": "当",
        "subtitle": "典当底簿与销赃暗市",
        "desc": "高柜台上叠着当票与折估簿，行东与巡差核查失窃物件去向与夜行收货人。",
    },
    "room_evidence": {
        "role": "core", "order": 40, "name": "证物库房", "icon": "证",
        "subtitle": "签押库房与证物印证",
        "desc": "木架上分格摆着证物匣，书办守着出入底簿，可在此印证合卷或火漆封存。",
    },
    "room_teahouse": {
        "role": "core", "order": 50, "name": "街巷茶肆", "icon": "茶",
        "subtitle": "证人茶叙与市井求证",
        "desc": "盖碗茶热气腾腾，掌柜、更夫与街坊在此低声议论案发前后的见闻与行踪。",
    },
    "room_archive": {
        "role": "context", "order": 60, "name": "县衙卷库", "icon": "卷",
        "subtitle": "户刑底簿与保甲契据",
        "desc": "架阁库叠满黄册与户刑卷宗，老书吏戴着老花镜在字纸堆里核对朱批。",
    },
    "room_barracks": {
        "role": "context", "order": 70, "name": "巡防军营", "icon": "营",
        "subtitle": "营伍名册与车船班次",
        "desc": "演武场尘土飞扬，营门口贴着轮值告示，可调兵协防或核查站房船期签票。",
    },
    "room_guild_hall": {
        "role": "context", "order": 75, "name": "行会与教区公所", "icon": "会",
        "subtitle": "行规工牌与教区名册",
        "desc": "商帮会首、工匠代表或教区执事聚集于此，掌握行当账册、工牌与礼拜记录。",
    },
    "room_telegraph_bank": {
        "role": "context", "order": 78, "name": "电报房与汇兑票号", "icon": "电",
        "subtitle": "跨州协查与银钱汇兑",
        "desc": "铜线电报机滴答作响，隔壁票号柜房记录着跨州汇票与大额银钱往来。",
    },
    "room_safehouse": {
        "role": "context", "order": 90, "name": "密探暗桩", "icon": "密",
        "subtitle": "秘密警察与内线联络",
        "desc": "城南不起眼的小铺后院，暗桩联络人烧着炭炉，把盯梢纸条递到你手里。",
    },
}

# 5 种细化刑讯/逼供方式
TORTURE_METHODS = [
    {
        "id": "beating", "name": "堂刑重杖·夹棍",
        "desc": "明刑上夹棍板子，成本低但体表留明显外伤，公堂易被抨击并压低评分上限。",
        "funds": 0, "mandate": 0, "unrest": 12,
        "guard_drop": 35, "trust_drop": 30, "alert_add": 22,
        "leaves_marks": True, "physical": True, "secret_only": False,
        "prereq": "beating", "unlock_label": "刑律许可且非保障自由",
    },
    {
        "id": "deprivation", "name": "熬鹰禁睡·冻饿",
        "desc": "连夜车轮审讯不许合眼，体表几无外伤，不易当庭验出。",
        "funds": 5, "mandate": 0, "unrest": 6,
        "guard_drop": 24, "trust_drop": 22, "alert_add": 16,
        "leaves_marks": False, "physical": True, "secret_only": False,
        "prereq": "deprivation", "unlock_label": "非保障自由或设专职/秘密警察",
    },
    {
        "id": "traceless", "name": "湿纸贴面·无痕暗审",
        "desc": "暗室施压不留皮肉伤痕；法律严格期仍可启用但需高额封口费与手谕（秘密警察减半）。",
        "funds": 12, "mandate": 8, "unrest": 4,
        "guard_drop": 28, "trust_drop": 24, "alert_add": 14,
        "leaves_marks": False, "physical": True, "secret_only": False,
        "prereq": "traceless", "unlock_label": "通用（严格法制期须付代价）",
    },
    {
        "id": "livelihood_threat", "name": "拿家计铺面要挟",
        "desc": "以查封字号、断绝差事与生计相威胁，零体罚零伤痕，对商贾体面人效果显著。",
        "funds": 0, "mandate": 6, "unrest": 3,
        "guard_drop": 26, "trust_drop": 18, "alert_add": 12,
        "leaves_marks": False, "physical": False, "secret_only": False,
        "prereq": "all", "unlock_label": "通用",
    },
    {
        "id": "threaten_family", "name": "威胁家人",
        "desc": "由暗桩传话以其妻儿父母安危相挟，零外伤且心防剧崩，但民怨上升。",
        "funds": 4, "mandate": 8, "unrest": 8,
        "guard_drop": 40, "trust_drop": 35, "alert_add": 20,
        "leaves_marks": False, "physical": False, "secret_only": True,
        "prereq": "secret_police", "unlock_label": "内务法须为秘密警察全族",
    },
]
TORTURE_METHOD_MAP = {m["id"]: m for m in TORTURE_METHODS}

# 行动定义：visibility = always | case_match | emergent
# kind: program (0 LLM) | dialogue (短对话 LLM)
ACTION_SPECS = [
    # --- room_scene (案发现场) ---
    {"id": "scene_sweep", "room_id": "room_scene", "name": "复勘现场痕迹",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "none", "prereq": "all", "visibility": "always", "badge": "",
     "unlock_label": "通用（首次免费）",
     "desc": "丈量脚印与遗留物位置，首次复勘免费，取得现场基础物证。"},
    {"id": "scene_question_forensics", "room_id": "room_scene", "name": "追问勘验细部",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "dialogue",
     "target_kind": "none", "prereq": "all", "visibility": "always", "badge": "",
     "unlock_label": "通用",
     "desc": "就物证落点、作案时辰与行当手法当面请教主勘人。"},
    {"id": "scene_cordon", "room_id": "room_scene", "name": "封锁现场护卫证人",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "none", "prereq": "all", "visibility": "always", "badge": "",
     "unlock_label": "通用",
     "desc": "拉绳布岗稳住证人情绪，压下灭口与串供风险。"},
    {"id": "scene_force_entry", "room_id": "room_scene", "name": "强行入户搜检",
     "cost_ap": 1, "funds": 0, "mandate": 10, "unrest": 8, "kind": "dialogue",
     "target_kind": "suspect", "prereq": "force_entry", "visibility": "case_match", "badge": "现行法权",
     "show_if": "not_guaranteed_lib", "unlock_label": "地方警察及以上 / 镇压令",
     "desc": "带差役直入其居所翻检藏物；无镇压令背书易落程序瑕疵。"},
    {"id": "law_search_warrant", "room_id": "room_scene", "name": "申领法庭搜查令",
     "cost_ap": 1, "funds": 0, "mandate": 10, "unrest": 0, "kind": "program",
     "target_kind": "suspect", "prereq": "all", "visibility": "case_match", "badge": "现行法权",
     "show_if": "guaranteed_lib", "unlock_label": "保障自由法",
     "desc": "依法领票搜检宅院：零动荡，所得证物程序完全合法且提升士绅观感。"},
    {"id": "law_scene_reconstruct", "room_id": "room_scene", "name": "警探现场重演推演",
     "cost_ap": 1, "funds": 4, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "none", "prereq": "min2_evidence", "visibility": "case_match", "badge": "现行法权",
     "show_if": "dedicated_police_lv2", "unlock_label": "专职警察且警务≥2级",
     "desc": "由职业警探串联已有线索重演动线，识破时间差与移尸掩饰。"},
    {"id": "tech_crime_photo", "room_id": "room_scene", "name": "现场影相封存",
     "cost_ap": 1, "funds": 4, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "none", "prereq": "all", "visibility": "case_match", "badge": "时代科技",
     "show_if": "has_camera", "unlock_label": "摄影科技或经验主义(1860+)",
     "desc": "以银版照相留存现场与证物：全部在卷物证永久加封且可信度提升。"},
    {"id": "emg_raid_confessed_stash", "room_id": "room_scene", "name": "顺供直捣藏匿点起赃",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "none", "prereq": "all", "visibility": "emergent", "badge": "线索触发",
     "show_if": "has_stash_lead", "unlock_label": "逼供/内线获藏物线索",
     "desc": "依据已撬出的藏物线索当场起赃，获得合法且可信度极高的 3 级硬物证！"},
    {"id": "emg_trace_first_scene", "room_id": "room_scene", "name": "循异常反查真正作案点",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "none", "prereq": "all", "visibility": "emergent", "badge": "线索触发",
     "show_if": "has_trick_warning", "unlock_label": "已发现现场异常诡计",
     "desc": "顺着勘验发现的掩饰破绽逆推真相，直破诡计并产出 3 级关键证物。"},

    # --- room_cells (班房·拘留室) ---
    {"id": "cell_question", "room_id": "room_cells", "name": "例行讯问",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "dialogue",
     "target_kind": "suspect", "topics": TOPICS, "prereq": "all", "visibility": "always", "badge": "",
     "unlock_label": "通用",
     "desc": "按行踪、财货、关系或见闻逐项问话，套出绑定实名证人的口供。"},
    {"id": "cell_empathy", "room_id": "room_cells", "name": "宽言安抚缕陈利害",
     "cost_ap": 1, "funds": 5, "mandate": 0, "unrest": 0, "kind": "dialogue",
     "target_kind": "suspect", "prereq": "all", "visibility": "always", "badge": "",
     "unlock_label": "通用",
     "desc": "以宽言消解戒心；信任够深时吐露实名证人或露出行踪碎片。"},
    {"id": "cell_confront", "room_id": "room_cells", "name": "出示证据对质",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "dialogue",
     "target_kind": "suspect_evidence", "prereq": "has_evidence", "visibility": "always", "badge": "",
     "unlock_label": "需持有证物",
     "desc": "拿一件已得证物拍在桌上比对供词，戳中矛盾即记一次破口。"},
    {"id": "torture", "room_id": "room_cells", "name": "刑讯与胁迫逼供",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "dialogue",
     "target_kind": "suspect", "prereq": "torture_any", "visibility": "always", "badge": "5 档可选",
     "unlock_label": "依法律解锁明刑/无痕/威胁家人",
     "desc": "可选重杖、熬鹰、无痕暗审、家计要挟或威胁家人；每次必撬出至少一条可核查真情报。"},
    {"id": "emg_plea_break", "room_id": "room_cells", "name": "趁势心理突破",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "dialogue",
     "target_kind": "suspect", "prereq": "all", "visibility": "emergent", "badge": "线索触发",
     "show_if": "suspect_ready_to_break", "unlock_label": "已有矛盾且心防松动",
     "desc": "趁对方防线松动合法劝降：不动刑取得真凶自白或清白者关键指认！"},

    # --- room_coroner (仵作房 / 近代法医检验所 — 仅 harm_level == corpse) ---
    {"id": "coroner_autopsy", "room_id": "room_coroner", "name": "开验尸格目",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "none", "prereq": "all", "visibility": "always", "badge": "命案专属",
     "unlock_label": "涉尸案件",
     "desc": "开验格目定死因、创伤与死亡时段窗，所得为硬物证。"},
    {"id": "coroner_tox_lab", "room_id": "room_coroner", "name": "药毒成分化验",
     "cost_ap": 1, "funds": 12, "mandate": 0, "unrest": 0, "kind": "dialogue",
     "target_kind": "evidence_opt", "prereq": "tox_lab", "visibility": "case_match", "badge": "专业检验",
     "unlock_label": "法医技术或卫生机构≥2级",
     "desc": "以银针药水验看物证残留成分，精鉴定提升强度与行当指向。"},
    {"id": "coroner_hand_compare", "room_id": "room_coroner", "name": "凶器创口比对",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "dialogue",
     "target_kind": "suspect", "prereq": "all", "visibility": "always", "badge": "命案专属",
     "unlock_label": "涉尸案件",
     "desc": "比对嫌疑人随身营生器具与创口痕迹，相符成证、不符则排除。"},
    {"id": "coroner_seal_copy", "room_id": "room_coroner", "name": "火漆封存格目押签",
     "cost_ap": 1, "funds": 0, "mandate": 6, "unrest": 0, "kind": "program",
     "target_kind": "none", "prereq": "police_not_none", "visibility": "always", "badge": "",
     "unlock_label": "非无警察法",
     "desc": "格目副本火漆押签存档，防篡改并强化仵作当庭专业背书。"},
    {"id": "tech_modern_tox", "room_id": "room_coroner", "name": "近代化学试剂精验",
     "cost_ap": 1, "funds": 10, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "evidence_opt", "prereq": "has_evidence", "visibility": "case_match", "badge": "时代科技",
     "show_if": "has_modern_tox", "unlock_label": "制药/护理科技或卫生机构≥3级",
     "desc": "用近代化学试剂把物证精验升至 3 级并加封，直破下毒与毁证诡计。"},

    # --- room_infirmary (官医验伤所 — 仅 harm_level == injury) ---
    {"id": "med_wound_exam", "room_id": "room_infirmary", "name": "验伤定保辜期限",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "none", "prereq": "all", "visibility": "always", "badge": "伤案专属",
     "unlock_label": "活体伤案",
     "desc": "查验伤者伤势轻重、受伤时辰与施力方向，出具保辜验伤单。"},
    {"id": "med_apothecary_trace", "room_id": "room_infirmary", "name": "药铺查跌打伤药",
     "cost_ap": 1, "funds": 4, "mandate": 0, "unrest": 0, "kind": "dialogue",
     "target_kind": "none", "prereq": "all", "visibility": "always", "badge": "伤案专属",
     "unlock_label": "活体伤案",
     "desc": "走访城内药铺查案发后谁来急购金疮跌打伤药，追查搏斗留伤之人。"},
    {"id": "med_weapon_fit", "room_id": "room_infirmary", "name": "致伤器物比对",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "dialogue",
     "target_kind": "suspect", "prereq": "all", "visibility": "always", "badge": "伤案专属",
     "unlock_label": "活体伤案",
     "desc": "比对嫌疑人随身器具与伤者瘀裂创痕，相符锁定、不符则排除。"},
    {"id": "med_affidavit", "room_id": "room_infirmary", "name": "官医出具验伤结状",
     "cost_ap": 1, "funds": 0, "mandate": 5, "unrest": 0, "kind": "program",
     "target_kind": "none", "prereq": "police_not_none", "visibility": "always", "badge": "",
     "unlock_label": "非无警察法",
     "desc": "将伤单火漆押签入卷，锁死伤证可信度并供堂上官医作证。"},

    # --- room_chancery (刑房鉴验室 — document 案型) ---
    {"id": "doc_inspect_flaw", "room_id": "room_chancery", "name": "细勘涉案文书瑕疵",
     "cost_ap": 0, "funds": 0, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "none", "prereq": "all", "visibility": "always", "badge": "案型专属",
     "unlock_label": "文书/伪造/贪腐案（免费）",
     "desc": "检视涉案文书印泥、纸色、字体刀模与伪造破绽（0 AP）。"},
    {"id": "doc_handwriting", "room_id": "room_chancery", "name": "比对笔迹与识字档",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "suspect_opt", "prereq": "all", "visibility": "always", "badge": "案型专属",
     "unlock_label": "文书/伪造/贪腐案",
     "desc": "比对笔迹与嫌疑人识字档：低识字无辜者可当场排除，高识字造假者露馅。"},
    {"id": "doc_money_trail", "room_id": "room_chancery", "name": "查票号钱庄汇兑账",
     "cost_ap": 1, "funds": 4, "mandate": 0, "unrest": 0, "kind": "dialogue",
     "target_kind": "none", "prereq": "all", "visibility": "always", "badge": "案型专属",
     "unlock_label": "文书/伪造/贪腐案",
     "desc": "顺着假币/伪契/赃款查清资金流向，锁定幕后经手人特征。"},
    {"id": "doc_registry_cross", "room_id": "room_chancery", "name": "户籍婚书契据对账",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "suspect_opt", "prereq": "all", "visibility": "always", "badge": "案型专属",
     "unlock_label": "文书/伪造/贪腐案",
     "desc": "交叉核对婚书、田契与户籍底档，揪出冒名顶替或洗改记录。"},
    {"id": "emg_trace_beneficiary", "room_id": "room_chancery", "name": "顺藤追查最终受益人",
     "cost_ap": 1, "funds": 5, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "none", "prereq": "all", "visibility": "emergent", "badge": "线索触发",
     "show_if": "has_ledger_or_paper_clue", "unlock_label": "已得账目/纸墨异常证物",
     "desc": "跨过中间假名账页，直指最终收款与得利嫌疑人的 3 级强证！"},

    # --- room_customs (海关货栈 — port_trade 案型) ---
    {"id": "port_manifest", "room_id": "room_customs", "name": "核对货单与税册",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "none", "prereq": "all", "visibility": "always", "badge": "案型专属",
     "unlock_label": "走私/海盗/逃兵案",
     "desc": "比对报关单、实装货种与税册差额，查明夹带货类与经手人特征。"},
    {"id": "port_gate_log", "room_id": "room_customs", "name": "查港口关卡出入簿",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "suspect_opt", "prereq": "all", "visibility": "always", "badge": "案型专属",
     "unlock_label": "走私/海盗/逃兵案",
     "desc": "查阅渡口船只与陆路关卡出入簿，核实涉案人出行时间。"},
    {"id": "port_cargo_trace", "room_id": "room_customs", "name": "货栈酒馆追查私货",
     "cost_ap": 1, "funds": 5, "mandate": 0, "unrest": 0, "kind": "dialogue",
     "target_kind": "none", "prereq": "all", "visibility": "always", "badge": "案型专属",
     "unlock_label": "走私/海盗/逃兵案",
     "desc": "循着包装与船记打听私货在货栈、酒馆的脱手线索。"},
    {"id": "port_intercept", "room_id": "room_customs", "name": "布置关卡巡船拦截",
     "cost_ap": 1, "funds": 8, "mandate": 5, "unrest": 0, "kind": "dialogue",
     "target_kind": "suspect", "prereq": "all", "visibility": "always", "badge": "案型专属",
     "unlock_label": "走私/海盗/逃兵案",
     "desc": "在必经航道关卡设伏盘查目标，命中即截获人赃俱获硬证。"},

    # --- room_press (报馆印务局 — political 案型) ---
    {"id": "pol_print_trace", "room_id": "room_press", "name": "查印刷所纸墨雕版",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "none", "prereq": "all", "visibility": "always", "badge": "案型专属",
     "unlock_label": "政治/异端/恐袭案",
     "desc": "追查传单、揭帖使用的纸张油墨与雕版出处，缩小作案圈子。"},
    {"id": "pol_pamphlet_style", "room_id": "room_press", "name": "比对措辞与口号笔路",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "suspect_opt", "prereq": "all", "visibility": "always", "badge": "案型专属",
     "unlock_label": "政治/异端/恐袭案",
     "desc": "比对文风、错字与识字档，辨认匿名投书或宣传品背后的写手。"},
    {"id": "pol_question_cell", "room_id": "room_press", "name": "约谈报人与会党线人",
     "cost_ap": 1, "funds": 6, "mandate": 0, "unrest": 0, "kind": "dialogue",
     "target_kind": "none", "prereq": "all", "visibility": "always", "badge": "案型专属",
     "unlock_label": "政治/异端/恐袭案",
     "desc": "从街面报馆与会党耳目嘴里探听幕后组织分工与行动风声。"},
    {"id": "pol_seal_press", "room_id": "room_press", "name": "查封私刻印版书坊",
     "cost_ap": 1, "funds": 0, "mandate": 10, "unrest": 5, "kind": "dialogue",
     "target_kind": "none", "prereq": "seal_print", "visibility": "case_match", "badge": "现行法权",
     "unlock_label": "政治/文书案或言论管制",
     "desc": "持手谕查封私刻印版铺面，起获原版作强证；自由言论期损士绅观感。"},

    # --- room_ransom_ops (苦主宅邸·专案 — ransom 案型) ---
    {"id": "ran_letter_exam", "room_id": "room_ransom_ops", "name": "查验勒索信纸墨",
     "cost_ap": 0, "funds": 0, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "none", "prereq": "all", "visibility": "always", "badge": "案型专属",
     "unlock_label": "绑架勒索案（免费）",
     "desc": "细检勒索信的纸张、字迹与联络方式，取得藏匿线索并解锁突袭。"},
    {"id": "ran_protect_family", "room_id": "room_ransom_ops", "name": "护卫家属保联络线",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "none", "prereq": "all", "visibility": "always", "badge": "案型专属",
     "unlock_label": "绑架勒索案",
     "desc": "派差役暗中护卫苦主一家，压低证人恐惧并防绑匪中途转移撕票。"},
    {"id": "ran_stakeout_drop", "room_id": "room_ransom_ops", "name": "布控赎金交接点",
     "cost_ap": 1, "funds": 8, "mandate": 4, "unrest": 0, "kind": "dialogue",
     "target_kind": "none", "prereq": "all", "visibility": "always", "badge": "案型专属",
     "unlock_label": "绑架勒索案",
     "desc": "在约定交接处暗布便衣，记录取款人特征并解锁藏匿点突袭。"},
    {"id": "ran_raid_hideout", "room_id": "room_ransom_ops", "name": "突袭藏匿点救人质",
     "cost_ap": 1, "funds": 6, "mandate": 6, "unrest": 2, "kind": "dialogue",
     "target_kind": "none", "prereq": "all", "visibility": "emergent", "badge": "线索触发",
     "show_if": "ransom_ready_raid", "unlock_label": "已查勒索信或布控交接点",
     "desc": "按线索直扑藏匿点救出人质，获 3 级铁证并显著抬升士绅观感。"},

    # --- room_fire_bureau (营造火勘所 — arson) ---
    {"id": "fire_origin_exam", "room_id": "room_fire_bureau", "name": "起火点与助燃物勘验",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "none", "prereq": "all", "visibility": "always", "badge": "火案专属",
     "unlock_label": "纵火案件",
     "desc": "从烧蚀方向与油烟残渣定出人为引燃点，戳穿伪装走水。"},
    {"id": "fire_oil_shop", "room_id": "room_fire_bureau", "name": "查油烛硫磺采购簿",
     "cost_ap": 1, "funds": 4, "mandate": 0, "unrest": 0, "kind": "dialogue",
     "target_kind": "none", "prereq": "all", "visibility": "always", "badge": "火案专属",
     "unlock_label": "纵火案件",
     "desc": "排查城内油烛铺近几日大宗购入火油硫磺的可疑主顾。"},
    {"id": "fire_wind_timeline", "room_id": "room_fire_bureau", "name": "测风向火路推时辰",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "none", "prereq": "all", "visibility": "always", "badge": "火案专属",
     "unlock_label": "纵火案件",
     "desc": "据风向蔓延速度倒推精准点火时辰，直击纵火者不在场谎言。"},

    # --- room_pawnshop (当铺行会 — theft / famine_theft / robbery) ---
    {"id": "pawn_ledger_check", "room_id": "room_pawnshop", "name": "清查典当底簿",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "suspect_opt", "prereq": "all", "visibility": "always", "badge": "盗案专属",
     "unlock_label": "盗窃/抢劫案件",
     "desc": "逐页比对当票特征与典当人登记，揪出销赃经手人与时间。"},
    {"id": "pawn_fence_talk", "room_id": "room_pawnshop", "name": "约谈行东查销赃渠道",
     "cost_ap": 1, "funds": 5, "mandate": 0, "unrest": 0, "kind": "dialogue",
     "target_kind": "none", "prereq": "all", "visibility": "always", "badge": "盗案专属",
     "unlock_label": "盗窃/抢劫案件",
     "desc": "让老行东细说近日急着贱卖赃物者的口音、装束与行当。"},
    {"id": "pawn_watch_check", "room_id": "room_pawnshop", "name": "走访夜巡更夫路线",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "dialogue",
     "target_kind": "none", "prereq": "all", "visibility": "always", "badge": "盗案专属",
     "unlock_label": "盗窃/抢劫案件",
     "desc": "核对当夜更夫巡逻梆次与搬运赃物动静，锁死案发时段。"},

    # --- room_evidence (证物库房) ---
    {"id": "ev_lab_chain", "room_id": "room_evidence", "name": "证物印证合卷",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "two_evidence_opt", "prereq": "min2_evidence", "visibility": "emergent", "badge": "线索触发",
     "show_if": "min2_evidence", "unlock_label": "持有≥2件证物（拼错退AP）",
     "desc": "校验两件证物是否构成戳谎矛盾、不在场互证或实证锁定；不相干组合退回 AP。"},
    {"id": "ev_handwriting", "room_id": "room_evidence", "name": "笔迹纸墨比对",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "evidence_opt", "prereq": "handwriting", "visibility": "case_match", "badge": "专业检验",
     "unlock_label": "文书/政治案或法医/文牍科技",
     "desc": "核对笔迹、印鉴与纸墨刀刻痕，揭破伪契与匿名揭帖来历。"},
    {"id": "ev_guard_seal", "room_id": "room_evidence", "name": "火漆封卷交叉押签",
     "cost_ap": 1, "funds": 4, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "none", "prereq": "has_evidence", "visibility": "always", "badge": "",
     "unlock_label": "需持有证物",
     "desc": "给全部证物加封火漆，免疫潮损与库房篡改风险。"},
    {"id": "ev_sting_swap", "room_id": "room_evidence", "name": "设饵调换赃物箱",
     "cost_ap": 1, "funds": 15, "mandate": 5, "unrest": 0, "kind": "dialogue",
     "target_kind": "suspect", "prereq": "sting", "visibility": "always", "badge": "",
     "unlock_label": "秘密警察或持有证物",
     "desc": "以假线报诱对方转移赃物，差役埋伏夜截取赃。"},

    # --- room_teahouse (街巷茶肆) ---
    {"id": "tea_witness_talk", "room_id": "room_teahouse", "name": "请茶叙话",
     "cost_ap": 1, "funds": 5, "mandate": 0, "unrest": 0, "kind": "dialogue",
     "target_kind": "witness", "prereq": "all", "visibility": "always", "badge": "",
     "unlock_label": "通用",
     "desc": "请具名证人吃茶宽心，核实清白嫌疑人行踪或戳穿真凶谎言。"},
    {"id": "tea_verify_alibi", "room_id": "room_teahouse", "name": "铺户更夫核查行踪",
     "cost_ap": 1, "funds": 4, "mandate": 0, "unrest": 0, "kind": "dialogue",
     "target_kind": "suspect", "prereq": "all", "visibility": "always", "badge": "",
     "unlock_label": "通用",
     "desc": "拿嫌疑人自报行踪去问铺户更夫；清白者得排除铁证，撒谎者得矛盾。"},
    {"id": "tea_tip_trace", "room_id": "room_teahouse", "name": "追查揭帖书坊来源",
     "cost_ap": 1, "funds": 6, "mandate": 0, "unrest": 0, "kind": "dialogue",
     "target_kind": "none", "prereq": "all", "visibility": "always", "badge": "",
     "unlock_label": "通用",
     "desc": "顺墨纸与刻版摸到书坊报馆底簿，追查匿名信与风言源头。"},
    {"id": "tea_public_rumor", "room_id": "room_teahouse", "name": "放风钓鱼听市井",
     "cost_ap": 1, "funds": 8, "mandate": 0, "unrest": 0, "kind": "dialogue",
     "target_kind": "none", "prereq": "all", "visibility": "always", "badge": "",
     "unlock_label": "通用",
     "desc": "放出赃物已寻获的风声，听茶博士与三教九流如何接话。"},
    {"id": "law_baojia_muster", "room_id": "room_teahouse", "name": "传唤地保乡绅联保",
     "cost_ap": 1, "funds": 2, "mandate": 0, "unrest": 0, "kind": "dialogue",
     "target_kind": "suspect", "prereq": "all", "visibility": "case_match", "badge": "现行法权",
     "show_if": "no_police", "unlock_label": "无警察法",
     "desc": "借地保宗族打听消息（省钱但对上层嫌疑人易走漏风声）。"},
    {"id": "tech_press_bounty", "room_id": "room_teahouse", "name": "登报悬赏征集目击",
     "cost_ap": 1, "funds": 8, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "none", "prereq": "all", "visibility": "case_match", "badge": "时代科技",
     "show_if": "has_mass_comm", "unlock_label": "大众传媒科技",
     "desc": "登报悬赏召出高价值行踪线索；保障言论自由时额外提升士绅观感。"},
    {"id": "emg_alibi_spot_check", "room_id": "room_teahouse", "name": "直赴落脚点当面对证",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "suspect", "prereq": "all", "visibility": "emergent", "badge": "线索触发",
     "show_if": "has_alibi_lead", "unlock_label": "已获落脚点自陈/逼供线索",
     "desc": "0 经费精准复核所报落脚点：清白者即刻坐实排除，撒谎者直接记矛盾！"},
    {"id": "emg_safe_escort", "room_id": "room_teahouse", "name": "护送受惊证人录密供",
     "cost_ap": 1, "funds": 4, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "witness", "prereq": "all", "visibility": "emergent", "badge": "线索触发",
     "show_if": "witness_scared", "unlock_label": "有证人恐惧≥60",
     "desc": "暗中移送受惊证人并清空恐惧，立即录得其不敢当街说出的证词。"},

    # --- room_archive (县衙卷库) ---
    {"id": "arc_audit_ledger", "room_id": "room_archive", "name": "核查户房账底",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "dialogue",
     "target_kind": "none", "prereq": "all", "visibility": "always", "badge": "",
     "unlock_label": "通用",
     "desc": "比对钱粮货账与流水底簿，揪出被买通书吏抹去的进出款项。"},
    {"id": "arc_registry", "room_id": "room_archive", "name": "调户籍契据底册",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "suspect_opt", "prereq": "all", "visibility": "always", "badge": "",
     "unlock_label": "通用",
     "desc": "核籍贯、别名、婚书与铺契，查实是否冒名顶姓或有旧契纠葛。"},
    {"id": "arc_bribe_clerk", "room_id": "room_archive", "name": "请老书吏暗核涂改",
     "cost_ap": 1, "funds": 12, "mandate": 0, "unrest": 0, "kind": "dialogue",
     "target_kind": "none", "prereq": "all", "visibility": "always", "badge": "",
     "unlock_label": "通用",
     "desc": "备礼请教告老书吏，辨认卷页纸色与补抄笔迹里的手脚。"},
    {"id": "arc_seal_print", "room_id": "room_archive", "name": "查封伪契与印版",
     "cost_ap": 1, "funds": 0, "mandate": 10, "unrest": 0, "kind": "dialogue",
     "target_kind": "none", "prereq": "seal_print", "visibility": "case_match", "badge": "现行法权",
     "unlock_label": "政治/文书案或言论管制",
     "desc": "持手谕查封私刻雕版与伪印铺子，抄没原页作铁证。"},
    {"id": "ind_granary_tally", "room_id": "room_archive", "name": "核查义仓赈粮放赈簿",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "none", "prereq": "all", "visibility": "case_match", "badge": "灾荒专属",
     "show_if": "famine_or_relief", "unlock_label": "灾荒/盗粮或赈济法令",
     "desc": "清点义仓放赈花名册与仓底损耗，专破盗粮与贪墨赈款案。"},
    {"id": "law_bondage_roster", "room_id": "room_archive", "name": "调庄园奴籍与身契簿",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "suspect_opt", "prereq": "all", "visibility": "case_match", "badge": "现行法权",
     "show_if": "has_bondage", "unlock_label": "奴隶制/农奴制法律生效",
     "desc": "核查涉案奴仆/农奴的出行路条与主家签押记录。"},

    # --- room_barracks (巡防军营) ---
    {"id": "bar_logistics", "room_id": "room_barracks", "name": "查营伍轮值名册",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "suspect_opt", "prereq": "all", "visibility": "always", "badge": "",
     "unlock_label": "通用",
     "desc": "核对绿营团练军籍与岗哨夜查簿，核清涉案人当夜行踪。"},
    {"id": "bar_train_schedule", "room_id": "room_barracks", "name": "核班次船期签票",
     "cost_ap": 1, "funds": 6, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "suspect_opt", "prereq": "railway", "visibility": "case_match", "badge": "交通核查",
     "unlock_label": "有铁路或水路码头",
     "desc": "到站房船坞调班次签票底联，戳穿跨城往返的不在场谎言。"},
    {"id": "tech_freight_waybill", "room_id": "room_barracks", "name": "查货运托运底单",
     "cost_ap": 1, "funds": 5, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "none", "prereq": "railway", "visibility": "case_match", "badge": "时代科技",
     "show_if": "has_rail_tech", "unlock_label": "铁路科技或州内已通铁路",
     "desc": "查核大宗货箱与器械的铁路托运单，锁定运赃或移尸路线。"},
    {"id": "bar_patrol_backup", "room_id": "room_barracks", "name": "调巡防兵丁协防",
     "cost_ap": 1, "funds": 15, "mandate": 0, "unrest": 4, "kind": "dialogue",
     "target_kind": "none", "prereq": "patrol_backup", "visibility": "always", "badge": "",
     "unlock_label": "常备军/国民军或警务法",
     "desc": "借一队巡防兵丁沿途弹压，后续三次行动证人安心、毁证受阻。"},
    {"id": "law_curfew_sweep", "room_id": "room_barracks", "name": "宵禁封街逐户盘查",
     "cost_ap": 1, "funds": 0, "mandate": 8, "unrest": 12, "kind": "program",
     "target_kind": "none", "prereq": "all", "visibility": "case_match", "badge": "现行法权",
     "show_if": "militarized_or_guard", "unlock_label": "军事化警察或国民警卫队",
     "desc": "封街强行盘查迫使真凶暴露夜行迹，但大幅推高民怨与证人恐惧。"},
    {"id": "bar_mobilize_suppression", "room_id": "room_barracks", "name": "镇压警力协同搜捕",
     "cost_ap": 1, "funds": 0, "mandate": 10, "unrest": 15, "kind": "dialogue",
     "target_kind": "suspect", "prereq": "suppression", "visibility": "case_match", "badge": "州级法令",
     "show_if": "local_suppression", "unlock_label": "本州已施暴力镇压令",
     "desc": "凭本州暴力镇压令调兵直搜其宅并封锁巷口，所得合法有效。"},

    # --- room_guild_hall (行会与教区公所) ---
    {"id": "law_guild_master", "room_id": "room_guild_hall", "name": "拜会行会会首查账",
     "cost_ap": 1, "funds": 4, "mandate": 0, "unrest": 0, "kind": "dialogue",
     "target_kind": "suspect_opt", "prereq": "all", "visibility": "always", "badge": "行会专属",
     "unlock_label": "行会/商业/产业案",
     "desc": "向行会会首查问同业进出货与学徒作息，直接坐实或推翻嫌疑。"},
    {"id": "ind_factory_foreman", "room_id": "room_guild_hall", "name": "工棚查工牌与安监簿",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "suspect_opt", "prereq": "all", "visibility": "case_match", "badge": "产业专属",
     "show_if": "industrial_context", "unlock_label": "矿冶/制造/铁路等产业或安监机构",
     "desc": "调取工棚当值工牌与工伤记录，排查案发时段出勤矛盾。"},
    {"id": "law_union_delegate", "room_id": "room_guild_hall", "name": "约谈工会代表探风声",
     "cost_ap": 1, "funds": 3, "mandate": 0, "unrest": 0, "kind": "dialogue",
     "target_kind": "none", "prereq": "all", "visibility": "case_match", "badge": "现行法权",
     "show_if": "has_union_law", "unlock_label": "允许结社/工会法",
     "desc": "从工会代表口中获取劳资积怨与底层见闻，并显著降低证人恐惧。"},
    {"id": "law_church_parish", "room_id": "room_guild_hall", "name": "核查教区礼拜名册",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "suspect_opt", "prereq": "all", "visibility": "case_match", "badge": "宗教法权",
     "show_if": "has_church_law_or_heresy", "unlock_label": "国教/有经人法或异端案",
     "desc": "核对受洗、婚丧与礼拜签到记录，可破钟声诡计与骗婚案。"},

    # --- room_telegraph_bank (电报房与汇兑票号) ---
    {"id": "tech_telegraph_check", "room_id": "room_telegraph_bank", "name": "跨州电报协查",
     "cost_ap": 1, "funds": 10, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "suspect_opt", "prereq": "all", "visibility": "case_match", "badge": "时代科技",
     "show_if": "has_telegraph", "unlock_label": "电报科技",
     "desc": "拍发加急电报跨州核验旧籍、通缉前科与异地票根，直破假名与列车诡计！"},
    {"id": "tech_bank_draft", "room_id": "room_telegraph_bank", "name": "银行票号查汇兑底单",
     "cost_ap": 1, "funds": 6, "mandate": 0, "unrest": 0, "kind": "program",
     "target_kind": "suspect_opt", "prereq": "all", "visibility": "case_match", "badge": "时代科技",
     "show_if": "has_banking", "unlock_label": "银行/证券科技",
     "desc": "调阅大额汇票与异常兑付底单，锁定动机轴强证或证明清白者资金来源。"},

    # --- room_safehouse (密探暗桩) ---
    {"id": "safe_surveil", "room_id": "room_safehouse", "name": "秘密监视嫌疑人",
     "cost_ap": 1, "funds": 0, "mandate": 6, "unrest": 0, "kind": "program",
     "target_kind": "suspect", "prereq": "safehouse", "visibility": "always", "badge": "密探专属",
     "unlock_label": "秘密警察全族或政治案借调",
     "desc": "暗桩布眼盯梢 3 次行动，自动回报接触并压制毁证反制。"},
    {"id": "safe_ask_informant", "room_id": "room_safehouse", "name": "追问暗桩盯梢细节",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 0, "kind": "dialogue",
     "target_kind": "suspect", "prereq": "surveil_log", "visibility": "emergent", "badge": "线索触发",
     "show_if": "has_surveil_log", "unlock_label": "已有盯梢记录",
     "desc": "让盯梢密探细说接头时辰、递物手法与会面场所的猫腻。"},
    {"id": "safe_dossier", "room_id": "room_safehouse", "name": "调密探内档邮检簿",
     "cost_ap": 1, "funds": 0, "mandate": 10, "unrest": 0, "kind": "dialogue",
     "target_kind": "suspect_opt", "prereq": "safe_dossier", "visibility": "always", "badge": "密探专属",
     "unlock_label": "秘密警察且内务机构≥1",
     "desc": "调阅邮检黑簿与会党名册，梳理涉案人私下书信串联网络。"},
    {"id": "safe_informant", "room_id": "room_safehouse", "name": "安插内线入伙套话",
     "cost_ap": 1, "funds": 18, "mandate": 5, "unrest": 0, "kind": "dialogue",
     "target_kind": "suspect_opt", "prereq": "safehouse", "visibility": "always", "badge": "密探专属",
     "unlock_label": "秘密警察全族",
     "desc": "使钱派自己人混进对方圈子，带回真凶酒后露底密报或排疑回报。"},
    {"id": "law_extraordinary_detain", "room_id": "room_safehouse", "name": "非常羁押密审",
     "cost_ap": 1, "funds": 0, "mandate": 0, "unrest": 10, "kind": "dialogue",
     "target_kind": "suspect", "prereq": "all", "visibility": "case_match", "badge": "现行法权",
     "show_if": "has_extraordinary", "unlock_label": "非常委员会",
     "desc": "免手谕强压目标心防 -25 并逼出线索，但明显折损士绅观感。"},
    {"id": "emg_ambush_handoff", "room_id": "room_safehouse", "name": "夜伏接头暗巷擒赃",
     "cost_ap": 1, "funds": 6, "mandate": 4, "unrest": 0, "kind": "program",
     "target_kind": "none", "prereq": "all", "visibility": "emergent", "badge": "线索触发",
     "show_if": "has_surveil_log", "unlock_label": "盯梢已掌握接头动静",
     "desc": "按盯梢记录连夜布伏暗巷，合法截获 3 级接头硬证！"},
]

ACTION_MAP = {a["id"]: a for a in ACTION_SPECS}

TONE_EFFECT = {
    "宽言": (5, -6),
    "官腔": (0, -4),
    "试探": (2, -3),
    "威吓": (-8, -10),
}

CONFRONT_CONFLICT_TAGS = {
    "timeline_conflict", "station_pass_conflict", "hidden_stash",
    "tool_binding", "ledger_anomaly", "network_trace", "paper_mismatch",
    "witness_account", "autopsy_report", "time_window", "tox_refined",
    "evidence_chain", "contradiction_chain", "tip_origin",
    "registry_identity", "rumor_trace", "barracks_night_log",
    "sealed_blocks", "telegraph_check", "bank_trail", "confessed_stash",
    "trick_broken", "plea_confession", "hostage_rescued",
}

EXCLUSION_TAGS = {"alibi_verified", "tool_mismatch", "registry_clean", "alibi_hint", "alibi_lead"}
NON_LOCK_TAGS = EXCLUSION_TAGS | {"oral_statement"}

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
    if not s or len(s) > 16 or re.search(r"[A-Za-z]", s):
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


def _pop_type_labels_all():
    try:
        from journal import POP_TYPE_NAMES
        return list(POP_TYPE_NAMES.values())
    except Exception:
        return ["教士", "劳工", "农民", "资本家", "贵族", "军官", "官僚"]


def _canonical_role_label(seg):
    labels = list(set(_pop_type_labels_all()) | set(_POP_TYPE_SHORT_EXTRA.values()))
    labels = sorted({x for x in labels if x}, key=lambda s: (-len(s), s))
    if seg in labels:
        return seg
    for lab in labels:
        if len(seg) <= 16 and seg.endswith(lab):
            return lab
    return seg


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
        return job if len(job) <= 12 and ("掌柜" in job or "更夫" in job or "船老大" in job or "堂倌" in job or "学徒" in job) else _canonical_role_label(job)
    zh = _pop_type_job_zh((p.get("pop_min") or {}).get("type") or p.get("type"))
    if _is_short_role_text(zh, nm):
        return zh
    rzh = str(p.get("role_zh") or "").strip()
    if _is_short_role_text(rzh, nm):
        return rzh if len(rzh) <= 12 and ("掌柜" in rzh or "更夫" in rzh or "船老大" in rzh or "堂倌" in rzh or "学徒" in rzh) else _canonical_role_label(rzh)
    for cand in (job, p.get("role_body"), rzh):
        seg = _short_role_from_bio(cand, nm, default)
        if seg and _is_short_role_text(seg, nm):
            return seg
    return default


def clean_role_text(text, name="", default="涉案人"):
    s = str(text or "").strip()
    if _is_short_role_text(s, name):
        return s if ("掌柜" in s or "更夫" in s or "船老大" in s or "堂倌" in s or "学徒" in s) else _canonical_role_label(s)
    return _short_role_from_bio(s, name, default) or default


def clean_role_text_for_turn(turn, witnesses, suspects):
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


# ---------------------------------------------------------------------------
# 伤害分级、专家分派、法律与动态房间装配
# ---------------------------------------------------------------------------

def case_harm_level(case_dict):
    c = (case_dict or {}).get("case") or {}
    hl = c.get("harm_level")
    if hl in ("corpse", "injury", "none"):
        return hl
    if c.get("has_corpse") or c.get("fatal"):
        return "corpse"
    ct = c.get("crime_type") or ""
    sub = c.get("subtype")
    if ct in ("grave_robbery", "body_snatching") or sub in ("assassination", "bomb"):
        return "corpse"
    if c.get("has_bodily_harm") or ct in BODILY_HARM_TYPES or sub == "riot":
        return "injury"
    return "none"


def expert_for_case(case_dict, law_context=None):
    c = (case_dict or {}).get("case") or {}
    hl = case_harm_level(case_dict)
    variant = c.get("variant") or "scene_trace"
    ct = c.get("crime_type") or ""
    techs = set((law_context or {}).get("tech_keys") or [])
    if hl == "corpse":
        if {"medical_degrees", "empiricism"} <= techs:
            return {"name": "法医宋先生", "role_zh": "近代法医检验师", "court_label": "法医到堂",
                    "persona": "受过近代医理训练的法医，重证物实测与时辰推断", "speech_style": "严谨清楚，兼有格目与医理口吻"}
        return {"name": "仵作老宋", "role_zh": "州县衙门仵作", "court_label": "仵作到堂",
                "persona": "干了一辈子验尸勘验的老把式，话直讲实证", "speech_style": "行家口吻，爱说尺寸、时辰和物件名"}
    if hl == "injury":
        return {"name": "官医周郎中", "role_zh": "验伤官医", "court_label": "官医到堂",
                "persona": "常年验看跌打刀伤的老郎中，熟稔保辜期限与创口力道", "speech_style": "医家口吻，言谈沉稳分明"}
    if ct == "arson":
        return {"name": "匠师徐老栓", "role_zh": "营造火勘匠师", "court_label": "火勘匠师到堂",
                "persona": "精通梁柱风向与火路的老营造匠，一眼辨得出人为纵火", "speech_style": "爽直朴实，报风向火路很准"}
    if variant == "document":
        return {"name": "书办周先生", "role_zh": "刑房笔帖式", "court_label": "刑房笔帖式到堂",
                "persona": "在衙门鉴验字纸契据数十年的老笔帖式，精明仔细", "speech_style": "斯文条理，指着纸色墨迹说话"}
    if variant == "port_trade":
        return {"name": "司事陆明安", "role_zh": "关口验货司事", "court_label": "关税司事到堂",
                "persona": "管惯了码头货单税册的验货司事，记性极好", "speech_style": "利落账房腔，报货数船期清楚"}
    if variant == "political":
        return {"name": "队正赵廷辉", "role_zh": "稽查队正", "court_label": "稽查队正到堂",
                "persona": "办惯会党揭帖案的稽查干吏，眼光敏锐", "speech_style": "简练干脆，直奔印版与线人要点"}
    if variant == "ransom":
        return {"name": "捕头马顺", "role_zh": "专案缉捕头目", "court_label": "专案捕头到堂",
                "persona": "经验老道的缉捕头目，最懂勒索套路与暗哨布控", "speech_style": "干脆利落，紧盯交接点与时限"}
    return {"name": "捕头马顺", "role_zh": "资深缉捕头目", "court_label": "捕头到堂",
            "persona": "跑了二十年街巷的老捕头，熟悉各路销赃与踩点门道", "speech_style": "老江湖公门腔，说话实在管用"}


def secret_laws_set(cfg=None):
    laws = (cfg or {}).get("crime_secret_police_laws")
    if not isinstance(laws, list) or not laws:
        laws = DEFAULT_SECRET_POLICE_LAWS
    return set(laws)


def has_secret_police(law_context, cfg=None):
    active = set((law_context or {}).get("active_laws") or [])
    internal = (law_context or {}).get("internal_law") or ""
    return bool((active | {internal}) & secret_laws_set(cfg))


def has_local_suppression(case_dict, law_context):
    csid = (case_dict.get("case") or {}).get("state_id")
    if csid is None:
        return False
    for d in (law_context or {}).get("state_decrees") or []:
        try:
            same = int(d.get("state_id")) == int(csid)
        except (TypeError, ValueError):
            same = False
        if same and d.get("type") == "decree_violent_suppression":
            return True
    return False


def is_political_case(case_dict):
    c = (case_dict or {}).get("case") or {}
    return c.get("motive") == "political" or c.get("crime_type") in ("terrorism", "political", "heresy")


def safehouse_unlocked(case_dict, law_context, cfg=None):
    inst = (law_context or {}).get("institution_levels") or {}
    if has_secret_police(law_context, cfg):
        return True
    return is_political_case(case_dict) and int(inst.get("institution_home_affairs") or 0) >= 1


def _has_waterway(case_dict):
    c = (case_dict or {}).get("case") or {}
    blob = f"{c.get('scene','')}{c.get('bzh','')}{c.get('hub_label','')}{c.get('place','')}"
    return bool(((case_dict or {}).get("police") or {}).get("has_railway")) or any(
        w in blob for w in ("港", "码头", "渡口", "船", "河", "海", "埠"))


def _has_military_context(case_dict, law_context):
    c = (case_dict or {}).get("case") or {}
    if c.get("crime_type") == "desertion" or _has_waterway(case_dict):
        return True
    pol = (case_dict or {}).get("police") or {}
    policing = (law_context or {}).get("policing_law") or pol.get("policing_law") or ""
    if policing != "law_no_police":
        return True
    active = set((law_context or {}).get("active_laws") or [])
    if active & {"law_professional_army", "law_national_guard", "law_militarized_police"}:
        return True
    if has_local_suppression(case_dict, law_context):
        return True
    for s in ((case_dict or {}).get("people") or {}).get("suspects") or []:
        if any(w in str(s.get("job_zh") or "") for w in ("军", "兵", "营", "卒")):
            return True
    return False


def _has_guild_or_church_context(case_dict, law_context):
    c = (case_dict or {}).get("case") or {}
    active = set((law_context or {}).get("active_laws") or [])
    if active & {"law_guild_system", "law_right_to_associate", "law_state_religion", "law_people_of_the_book"}:
        return True
    if c.get("crime_type") in ("heresy", "lynching"):
        return True
    ind = f"{c.get('industry','')}{c.get('bzh','')}"
    if any(w in ind for w in INDUSTRIAL_WORDS):
        return True
    return False


def _has_telegraph_bank_context(law_context):
    techs = set((law_context or {}).get("tech_keys") or [])
    return bool(techs & {"electric_telegraph", "banking", "stock_exchange"})


def _room_active(rid, case_dict, law_context, cfg=None):
    c = (case_dict or {}).get("case") or {}
    hl = case_harm_level(case_dict)
    variant = c.get("variant") or "scene_trace"
    ct = c.get("crime_type") or ""
    if rid in ("room_scene", "room_cells", "room_evidence", "room_teahouse", "room_archive"):
        return True
    if rid == "room_coroner":
        return hl == "corpse"
    if rid == "room_infirmary":
        return hl == "injury"
    if rid == "room_chancery":
        return variant == "document"
    if rid == "room_customs":
        return variant == "port_trade"
    if rid == "room_press":
        return variant == "political"
    if rid == "room_ransom_ops":
        return variant == "ransom"
    if rid == "room_fire_bureau":
        return ct == "arson"
    if rid == "room_pawnshop":
        return variant == "scene_trace" and ct in THEFT_TYPES
    if rid == "room_barracks":
        return _has_military_context(case_dict, law_context)
    if rid == "room_guild_hall":
        return _has_guild_or_church_context(case_dict, law_context)
    if rid == "room_telegraph_bank":
        return _has_telegraph_bank_context(law_context)
    if rid == "room_safehouse":
        return has_secret_police(law_context, cfg) or is_political_case(case_dict)
    return False


def room_name_for(room_id, case_dict, law_context=None):
    if room_id == "room_coroner":
        techs = set((law_context or {}).get("tech_keys") or [])
        if {"medical_degrees", "empiricism"} <= techs:
            return "近代法医检验所"
    if room_id == "room_scene":
        c = (case_dict or {}).get("case") or {}
        if c.get("scene"):
            return f"现场·{str(c.get('scene'))[:6]}"
    return (ROOM_SPECS.get(room_id) or {}).get("name", room_id)


def room_lock_reason(case_dict, law_context, room_id, cfg=None):
    if not _room_active(room_id, case_dict, law_context, cfg):
        return "本案无涉该场所，请另选已开放处所查办"
    if room_id == "room_safehouse" and not safehouse_unlocked(case_dict, law_context, cfg):
        return "须施行秘密警察类内务法（或政治案且内务机构≥1级）方可启用密探暗桩"
    return ""


def resolve_active_room_ids(case_dict, law_context, cfg=None):
    ids = [rid for rid in ROOM_ORDER if _room_active(rid, case_dict, law_context, cfg)]
    return sorted(ids, key=lambda r: (ROOM_SPECS[r]["order"], ROOM_ORDER.index(r)))


def compute_ap_budget(case_dict, law_context, cfg=None):
    cfg = cfg or {}
    pol = (case_dict or {}).get("police") or {}
    inst = (law_context or {}).get("institution_levels") or {}
    active = set((law_context or {}).get("active_laws") or [])
    policing = (law_context or {}).get("policing_law") or pol.get("policing_law") or "law_local_police"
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


def _torture_method_cost(m, law_context, cfg=None):
    funds = int(m["funds"])
    mandate = int(m["mandate"])
    if m["id"] == "traceless" and has_secret_police(law_context, cfg):
        funds = funds // 2
        mandate = mandate // 2
    return funds, mandate


def torture_methods_availability(state, case_dict, law_context, cfg=None):
    active = set((law_context or {}).get("active_laws") or [])
    pol = (case_dict or {}).get("police") or {}
    policing = (law_context or {}).get("policing_law") or pol.get("policing_law") or "law_local_police"
    has_sec = has_secret_police(law_context, cfg)
    has_lib = "law_guaranteed_liberties" in active
    funds = int(state.get("funds") or 0)
    mandate = int(state.get("mandate") or 0)
    out = []
    for m in TORTURE_METHODS:
        cf, cm = _torture_method_cost(m, law_context, cfg)
        ok, reason = True, ""
        pr = m["prereq"]
        if pr == "beating":
            if not bool(pol.get("torture_allowed")) or has_lib:
                ok, reason = False, "现行保障自由法或刑律约束下明刑重杖受限"
        elif pr == "deprivation":
            if has_lib and not (has_sec or policing in ("law_dedicated_police", "law_militarized_police")):
                ok, reason = False, "保障自由法下需秘密警察或专职/军事警察方可实施连审禁睡"
        elif pr == "secret_police":
            if not has_sec:
                ok, reason = False, "内务法须为秘密警察全族方可使用「威胁家人」"
        if ok and cf > funds:
            ok, reason = False, f"经费不足（需 {cf}，余 {funds}）"
        if ok and cm > mandate:
            ok, reason = False, f"手谕额度不足（需 {cm}，余 {mandate}）"
        out.append({
            "id": m["id"], "name": m["name"], "desc": m["desc"],
            "funds": cf, "mandate": cm, "unrest": m["unrest"],
            "leaves_marks": m["leaves_marks"], "physical": m["physical"],
            "secret_only": m["secret_only"], "unlock_label": m["unlock_label"],
            "enabled": ok, "lock_reason": reason,
        })
    return out


def _show_if_met(spec, state, case_dict, law_context, cfg=None):
    cond = spec.get("show_if")
    if not cond:
        return True
    active = set((law_context or {}).get("active_laws") or [])
    techs = set((law_context or {}).get("tech_keys") or [])
    inst = (law_context or {}).get("institution_levels") or {}
    pol = (case_dict or {}).get("police") or {}
    policing = (law_context or {}).get("policing_law") or pol.get("policing_law") or "law_local_police"
    c = (case_dict or {}).get("case") or {}
    evs = state.get("evidence_list") or []
    bp = _build_case_clues(case_dict)
    sf = (law_context or {}).get("case_state_facts") or {}
    yr = int((law_context or {}).get("year") or case_dict.get("year") or 0)

    if cond == "not_guaranteed_lib":
        return "law_guaranteed_liberties" not in active
    if cond == "guaranteed_lib":
        return "law_guaranteed_liberties" in active
    if cond == "dedicated_police_lv2":
        return policing == "law_dedicated_police" and int(inst.get("institution_police") or pol.get("police_level") or 0) >= 2
    if cond == "has_camera":
        return "camera" in techs or ("empiricism" in techs and yr >= 1860)
    if cond == "has_modern_tox":
        return bool(techs & {"pharmaceuticals", "modern_nursing"}) or int(inst.get("institution_health_system") or 0) >= 3
    if cond == "has_mass_comm":
        return "mass_communication" in techs
    if cond == "no_police":
        return policing == "law_no_police"
    if cond == "has_rail_tech":
        return "railways" in techs or bool(pol.get("has_railway")) or bool(sf.get("rail_key"))
    if cond == "militarized_or_guard":
        return bool(active & {"law_militarized_police", "law_national_guard"}) or policing == "law_militarized_police"
    if cond == "local_suppression":
        return has_local_suppression(case_dict, law_context) and "law_guaranteed_liberties" not in active
    if cond == "famine_or_relief":
        if c.get("crime_type") == "famine_theft" or sf.get("famine_active"):
            return True
        csid = c.get("state_id")
        return any(d.get("type") == "decree_emergency_relief" and (csid is None or str(d.get("state_id")) == str(csid))
                   for d in (law_context or {}).get("state_decrees") or [])
    if cond == "has_bondage":
        return bool(active & BONDAGE_LAWS) or any(s.get("is_slave") for s in ((case_dict or {}).get("people") or {}).get("suspects") or [])
    if cond == "industrial_context":
        ind = f"{c.get('industry','')}{c.get('bzh','')}"
        return any(w in ind for w in INDUSTRIAL_WORDS) or int(inst.get("institution_workplace_safety") or 0) >= 1
    if cond == "has_union_law":
        return "law_right_to_associate" in active or "law_corporatized_unions" in active
    if cond == "has_church_law_or_heresy":
        return bool(active & CHURCH_LAWS) or c.get("crime_type") in ("heresy", "marriage_fraud")
    if cond == "has_telegraph":
        return "electric_telegraph" in techs
    if cond == "has_banking":
        return bool(techs & {"banking", "stock_exchange"})
    if cond == "has_extraordinary":
        return "law_extraordinary_commission" in active
    if cond == "min2_evidence":
        return len(evs) >= 2
    if cond == "has_stash_lead":
        return bool(state.get("torture_stash_lead_sid")) and not state.get("stash_raided")
    if cond == "has_trick_warning":
        return bool(bp.get("trick_warning")) and bool(state.get("scene_swept") or state.get("autopsy_done") or state.get("specialist_done")) and not state.get("trick_broken")
    if cond == "suspect_ready_to_break":
        return any(int(sv.get("contra") or 0) >= 1 and open_label(sv) in ("松动", "畅所欲言")
                   for sv in (state.get("suspects_state") or {}).values())
    if cond == "has_ledger_or_paper_clue":
        return any(e.get("tag") in ("ledger_anomaly", "paper_mismatch", "forgery_flaw") for e in evs) and not state.get("beneficiary_traced")
    if cond == "ransom_ready_raid":
        return bool(state.get("ransom_letter_checked") or state.get("ransom_stakeout_done")) and not state.get("hostage_rescued")
    if cond == "has_surveil_log":
        return any((sv.get("surveil_logs") or []) for sv in (state.get("suspects_state") or {}).values())
    if cond == "has_alibi_lead":
        return any(e.get("tag") in ("alibi_hint", "alibi_lead") and e.get("subject_id") for e in evs)
    if cond == "witness_scared":
        return any(int(w.get("fear") or 0) >= 60 for w in state.get("witnesses") or [])
    return True


def _prereq_met(spec, state, case_dict, law_context, cfg):
    p = spec.get("prereq", "all")
    active = set((law_context or {}).get("active_laws") or [])
    pol = (case_dict or {}).get("police") or {}
    policing = (law_context or {}).get("policing_law") or pol.get("policing_law") or "law_local_police"
    inst = (law_context or {}).get("institution_levels") or {}
    techs = set((law_context or {}).get("tech_keys") or [])
    ev = (case_dict or {}).get("evidence") or {}
    evs = state.get("evidence_list") or []
    sup_ok = has_local_suppression(case_dict, law_context) and "law_guaranteed_liberties" not in active
    variant = ((case_dict or {}).get("case") or {}).get("variant")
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
        return ok, "" if ok else "需先收集至少两件证物才能印证合卷"
    if p == "torture_any":
        methods = torture_methods_availability(state, case_dict, law_context, cfg)
        ok = any(m["enabled"] for m in methods)
        return ok, "" if ok else "当前经费、手谕或法律条件不足以启用任何逼供方式"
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
        return ok, "" if ok else "须本州当前已施行「暴力镇压」法令"
    if p == "safehouse":
        ok = safehouse_unlocked(case_dict, law_context, cfg)
        return ok, "" if ok else room_lock_reason(case_dict, law_context, "room_safehouse", cfg)
    if p == "surveil_log":
        ok = safehouse_unlocked(case_dict, law_context, cfg) and any(
            (s.get("surveil_logs") or []) for s in (state.get("suspects_state") or {}).values())
        return ok, "" if ok else "须先对至少一名嫌疑人实施秘密监视并积累盯梢记录"
    if p == "safe_dossier":
        ok = has_secret_police(law_context, cfg) and int(inst.get("institution_home_affairs") or 0) >= 1
        return ok, "" if ok else "须施行秘密警察类内务法且内务机构达 1 级"
    return True, ""


def action_availability(spec, state, case_dict, law_context, cfg=None, target_id=None):
    cfg = cfg or {}
    if not _room_active(spec["room_id"], case_dict, law_context, cfg):
        return {"visible": False, "enabled": False, "lock_reason": "本案无此场所",
                "cost_ap": int(spec["cost_ap"]), "cost_funds": int(spec["funds"]),
                "cost_mandate": int(spec["mandate"]), "unrest_delta": int(spec["unrest"])}
    if not _show_if_met(spec, state, case_dict, law_context, cfg):
        return {"visible": False, "enabled": False, "lock_reason": "",
                "cost_ap": int(spec["cost_ap"]), "cost_funds": int(spec["funds"]),
                "cost_mandate": int(spec["mandate"]), "unrest_delta": int(spec["unrest"])}

    funds = int(state.get("funds") or 0)
    mandate = int(state.get("mandate") or 0)
    cost_ap = int(spec["cost_ap"])
    if spec["id"] == "scene_sweep" and not state.get("scene_swept"):
        cost_ap = 0
    cost_funds = int(spec["funds"])
    cost_mandate = int(spec["mandate"])
    active = set((law_context or {}).get("active_laws") or [])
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

    out = {"visible": True, "enabled": True, "lock_reason": "",
           "cost_ap": cost_ap, "cost_funds": cost_funds,
           "cost_mandate": cost_mandate, "unrest_delta": u_delta}
    if spec["id"] == "torture":
        methods = torture_methods_availability(state, case_dict, law_context, cfg)
        out["methods"] = methods
    ok, reason = _prereq_met(spec, state, case_dict, law_context, cfg)
    if not ok:
        out["enabled"], out["lock_reason"] = False, reason
        return out
    if cost_funds > funds:
        out["enabled"], out["lock_reason"] = False, f"经费不足（需 {cost_funds}，余 {funds}）"
        return out
    if cost_mandate > mandate:
        out["enabled"], out["lock_reason"] = False, f"官府手谕额度不足（需 {cost_mandate}，余 {mandate}）"
        return out
    if cost_ap > int(state.get("ap") or 0):
        out["enabled"], out["lock_reason"] = False, "剩余行动点不足"
        return out
    return out


# ---------------------------------------------------------------------------
# 案件线索蓝图 + 实名证人双向对齐
# ---------------------------------------------------------------------------

_NAME_POOL = [
    "王守义", "李福全", "陈阿桂", "赵顺生", "周德厚", "吴长贵", "郑九如", "孙大有",
    "朱阿旺", "何玉堂", "郭铁柱", "高永安", "罗应魁", "梁金生", "宋宝田", "唐阿四",
]

# 每个地点配对匹配的真实店主/职役身份，保证口供与证人列表 100% 实名一致
_ALIBI_SPOT_DEFS = (
    ("南街茶棚", "南街茶棚掌柜", "茶棚掌柜记性好，常留心过往主顾的时辰"),
    ("西市粮行", "西市粮行账房", "粮行账房整日拨算盘记出入，说话一板一眼"),
    ("城东药铺", "济生堂药铺掌柜", "药铺掌柜认得各色主顾，记账极细"),
    ("河口渡头", "河口渡头船老大", "渡口船老大常年在埠头迎客，眼睛最亮"),
    ("北巷杂货铺", "北巷杂货铺掌柜", "杂货铺掌柜爱拉家常，谁来买东西都记得真"),
    ("会馆戏楼", "会馆戏楼门房", "戏楼门房守着门帘，哪桌客几时散场都门儿清"),
)

_INNOCENT_MONEY_STORIES = (
    "前几日确有一笔银钱往来，是替乡下亲戚凑的婚嫁礼金，账目有凭有据",
    "手头那点进项是变卖自家旧器物换的现钱，当票与铺号收据都留着底",
    "近来向相熟字号周转了些本钱进货，借据中人姓名都在卷上可查",
    "家里的开销全靠平日做工攒下的工钱，绝无来路不明的横财",
)

_INNOCENT_REL_STORIES = (
    "与事主不过同城谋生、点头之交，逢年过节碰面打声招呼罢了",
    "昔日虽和事主有过一两回买卖上的口角，早经街坊劝和，绝无积怨",
    "平日各做各的营生，与事主并无深交，也未曾去过事主住处",
    "只认得事主家门面，近半月压根没同他打过照面",
)

_CLASS_BRIEF_ZH = {
    "upper_class": "上层体面人",
    "middle_class": "殷实人家",
    "lower_class": "下层力作",
}

_TRICK_ANOMALIES = {
    "moved_body": "血迹溅落方向与遗体陈放方位不合，疑系他处遇害后再被移尸于此",
    "fake_suicide": "创痕走向平直且周围无自尽挣扎抓痕，疑系他杀后刻意摆作自尽",
    "destroy_evidence": "现场余烬与翻动痕印刻意凌乱，作案者曾动手销毁原留物证",
    "arson_fire": "起火点留有火油泼洒与人为引燃痕迹，借火势掩盖原本作案痕印",
    "sink_body": "衣物水渍与落水处泥沙成分不合，疑系行凶后投水掩迹",
    "body_to_anatomy": "创口外缘留有事后改动的切痕，意在混淆真正致死手法",
    "poison_food": "器皿残液气味微苦，涉案人疑在饮食器物里动过手脚",
    "tamper_recipe": "药包配伍分量被刻意调换，绝非寻常抓药差错",
    "bribe_clerks": "底簿账页曾被人用药水洗擦补抄，墨色与装订纸色前后不一",
    "destroy_ledger": "关键几页底账被整页抽走，夹层里尚留残线与补页痕迹",
    "forge_papers": "涉案字纸印泥新旧不匀、笔势僵硬，疑系事后仿刻补造",
    "frame_report": "外头流出的匿名揭帖笔势刻意引向无辜旁人，系真凶暗中栽赃",
    "press_letters": "街面风传的投书来历蹊跷，字句处处替真正动手之人开脱",
    "disguise": "作案人外罩宽大旧衫遮掩面目，但步态手势仍露原本行当习惯",
    "alias_identity": "涉案人平日所用名姓之外另有旧籍别名，户籍底册可查端倪",
    "bells_alibi": "作案人借更鼓钟声制造时间差，自报时辰与实际脚程对不上",
    "train_alibi": "作案人借车船班次打时间差，签票存根可戳穿其不在场说辞",
    "silence_witness": "有人暗中盯梢威胁目击证人，企图趁开堂前堵住证人口风",
}


def _build_case_clues(case_dict):
    c = (case_dict or {}).get("case") or {}
    ev = (case_dict or {}).get("evidence") or {}
    people = (case_dict or {}).get("people") or {}
    suspects = list(people.get("suspects") or [])
    cul = next((s for s in suspects if s.get("is_culprit")), suspects[0] if suspects else {})
    inns = [s for s in suspects if s.get("id") != cul.get("id")]
    trk = (case_dict or {}).get("trick") or {}
    trk_key = trk.get("key") or ""
    td = c.get("template_data") or {}

    cul_job = short_role_zh(cul, default="涉案人")
    cul_cls = _CLASS_BRIEF_ZH.get(cul.get("class_key") or "", "")
    cul_cult = str(cul.get("culture_zh") or "").strip()
    cul_good = str(cul.get("good_name") or "").strip()
    cul_tools = [str(t).strip() for t in (cul.get("tool_items") or []) if str(t).strip()]
    cul_lit = str(cul.get("literacy_tier") or "").strip()
    cul_ev = str(cul.get("evidence") or "").strip() or str(ev.get("scene_phys") or "现场遗留物什")[:28]

    inn_jobs = {short_role_zh(s, default="") for s in inns}
    inn_cls = {_CLASS_BRIEF_ZH.get(s.get("class_key") or "", "") for s in inns}
    inn_cults = {str(s.get("culture_zh") or "").strip() for s in inns}
    inn_goods = {str(s.get("good_name") or "").strip() for s in inns}

    diff_traits = []
    if cul_job and cul_job not in inn_jobs:
        diff_traits.append(f"装束行止像{cul_job}出身")
    if cul_cls and cul_cls not in inn_cls:
        diff_traits.append(f"举止神态近{cul_cls}")
    if cul_cult and cul_cult not in inn_cults:
        diff_traits.append(f"口音带{cul_cult}地乡音")
    if cul_good and cul_good not in inn_goods:
        diff_traits.append(f"身上隐约带着{cul_good}行当的气味或物件")
    if len(diff_traits) < 2 and cul_job:
        t = f"做派像{cul_job}一路人"
        if t not in diff_traits:
            diff_traits.append(t)
    if len(diff_traits) < 2 and cul_tools:
        diff_traits.append(f"顺手使着{'、'.join(cul_tools[:2])}一类器物")
    if len(diff_traits) < 2 and cul_cult:
        t = f"说话带{cul_cult}人口音"
        if t not in diff_traits:
            diff_traits.append(t)
    if not diff_traits:
        diff_traits.append("身形步态沉急，手脚颇为熟稔")

    cul_desc_brief = "，".join(diff_traits[:2])
    cul_tool_str = "、".join(cul_tools[:2]) if cul_tools else (cul_good or "随身器具")
    return {
        "culprit": cul, "culprit_id": cul.get("id") or "", "culprit_name": cul.get("name") or "",
        "innocents": inns, "cul_job": cul_job, "cul_cls": cul_cls, "cul_cult": cul_cult,
        "cul_good": cul_good, "cul_tools": cul_tools, "cul_tool_str": cul_tool_str,
        "cul_lit": cul_lit or "寻常识字程度", "cul_ev": cul_ev,
        "cul_desc_brief": cul_desc_brief, "diff_traits": diff_traits,
        "trick_key": trk_key, "trick_name": str(trk.get("name") or ""),
        "trick_warning": _TRICK_ANOMALIES.get(trk_key, ""),
        "place": c.get("place") or "本地", "scene": c.get("scene") or "案发地",
        "season": c.get("season") or "", "time": c.get("time") or "入夜前后",
        "crime_zh": c.get("crime_zh") or "刑案",
        "template_data": td,
        "harm_level": case_harm_level(case_dict),
    }


def _pick_unique_name(case_id, used, salt):
    idx = hash_int(case_id, "wname", salt) % len(_NAME_POOL)
    nm = _NAME_POOL[idx]
    tries = 0
    while nm in used and tries < len(_NAME_POOL):
        idx = (idx + 1) % len(_NAME_POOL)
        nm = _NAME_POOL[idx]
        tries += 1
    if nm in used:
        nm = f"{nm}·{salt}"
    used.add(nm)
    return nm


def _build_witnesses_and_truths(case_dict):
    """统一构建实名证人列表与每位嫌疑人的服务端真值槽，保证口供里的证人 100% 真实存在。"""
    case_id = case_dict.get("case_id", "case")
    c = (case_dict.get("case") or {})
    ev = (case_dict.get("evidence") or {})
    people = (case_dict.get("people") or {})
    suspects = list(people.get("suspects") or [])
    bp = _build_case_clues(case_dict)
    place = bp["place"]
    scene = bp["scene"]
    cul = bp["culprit"]
    cul_id = bp["culprit_id"]
    cul_name = bp["culprit_name"]
    inns = bp["innocents"]

    witnesses = []
    used_names = {s.get("name") for s in suspects if s.get("name")}

    # w0: 卷宗原生主目击者（见证真凶行当特征与现场遗留物）
    base_w = dict(people.get("witness") or {})
    w0_name = base_w.get("name") or _pick_unique_name(case_id, used_names, 0)
    used_names.add(w0_name)
    w0_short = short_role_zh(base_w, name=w0_name, default="街坊")
    disguise_note = "，虽然外罩宽大旧衫遮了半张脸，但步态身手瞒不住" if bp["trick_key"] in ("disguise", "alias_identity") else ""
    w0_fact = (
        f"案发{bp['season']}{bp['time']}前后，我在{scene}附近亲眼撞见一人匆匆现身，"
        f"{bp['cul_desc_brief']}{disguise_note}；地上遗落的正是「{bp['cul_ev']}」一类物件"
    )
    witnesses.append({
        "id": "w0", "name": w0_name, "role_zh": w0_short, "job_zh": w0_short,
        "persona": "本案关键目击者，心有余悸，既想早日结案又怕招惹是非",
        "speech_style": "说话口语化，紧张时来回重复细节",
        "is_primary": True, "fear": 46, "cooperate": 58,
        "base_fact": w0_fact, "spot": scene,
        "clears_sid": "", "clears_name": "",
        "refutes_culprit_sid": "", "refutes_culprit_name": "",
    })

    # 为每位清白嫌疑人分配互不重复的地点 + 实名具名证人
    spot_indices = list(range(len(_ALIBI_SPOT_DEFS)))
    start_idx = hash_int(case_id, "spot_start") % len(spot_indices)
    inn_bindings = {}
    for k, inn in enumerate(inns):
        spot_name, spot_role, spot_persona = _ALIBI_SPOT_DEFS[(start_idx + k) % len(_ALIBI_SPOT_DEFS)]
        wid = f"w{len(witnesses)}"
        wname = _pick_unique_name(case_id, used_names, f"inn_{k}")
        inn_nm = inn.get("name") or inn.get("id")
        inn_sid = inn.get("id") or ""
        w_fact = (
            f"案发{bp['time']}那阵，我在{place}{spot_name}亲眼瞧见{inn_nm}就在这儿歇脚算账，"
            f"直到天色暗透才散，{inn_nm}绝无分身赶去{scene}的道理"
        )
        witnesses.append({
            "id": wid, "name": wname, "role_zh": spot_role, "job_zh": spot_role,
            "persona": spot_persona, "speech_style": "市井大白话，记得住熟客和时辰",
            "is_primary": False, "fear": 32 + (hash_int(case_id, wid, "fear") % 18),
            "cooperate": 60 + (hash_int(case_id, wid, "coop") % 15),
            "base_fact": w_fact, "spot": f"{place}{spot_name}",
            "clears_sid": inn_sid, "clears_name": inn_nm,
            "refutes_culprit_sid": "", "refutes_culprit_name": "",
        })
        inn_bindings[inn_sid] = {
            "spot_short": spot_name, "spot": f"{place}{spot_name}",
            "wid": wid, "wname": wname, "wrole": spot_role,
        }

    # 为真凶谎言也绑定一名真实存在的证人（单独分配新地点，去问即可当面戳穿谎言！）
    lie_spot_name, lie_spot_role, lie_spot_persona = _ALIBI_SPOT_DEFS[(start_idx + len(inns)) % len(_ALIBI_SPOT_DEFS)]
    lie_wid = f"w{len(witnesses)}"
    lie_wname = _pick_unique_name(case_id, used_names, "lie_refute")
    item_hint = bp["cul_tool_str"] if bp["cul_tools"] else bp["cul_good"]
    lie_w_fact = (
        f"案发{bp['time']}那会儿我一直守在{place}{lie_spot_name}，根本没见过{cul_name}半个人影！"
        f"倒记得前一两日有个{bp['cul_job']}行当的人在街口打听{scene}，手里拎着与「{item_hint}」相仿的物什"
    )
    witnesses.append({
        "id": lie_wid, "name": lie_wname, "role_zh": lie_spot_role, "job_zh": lie_spot_role,
        "persona": lie_spot_persona, "speech_style": "说话直爽较真，记错时辰不干",
        "is_primary": False, "fear": 38 + (hash_int(case_id, lie_wid, "fear") % 16),
        "cooperate": 60, "base_fact": lie_w_fact, "spot": f"{place}{lie_spot_name}",
        "clears_sid": "", "clears_name": "",
        "refutes_culprit_sid": cul_id, "refutes_culprit_name": cul_name,
    })

    # 生成每位嫌疑人的服务端真值槽（口供直呼真实证人姓名与身份！）
    truths = {}
    for s in suspects:
        sid = s.get("id") or ""
        goods = s.get("good_name") or "土货"
        is_cul = bool(sid == cul_id)
        if is_cul:
            claim_text = (
                f"案发那段辰光我一直待在{place}{lie_spot_name}谈事歇脚，"
                f"不信您去问{lie_spot_role}{lie_wname}，他见着我了"
            )
            actual_spot = f"{scene}后巷的暗角"
            hide_detail = (
                f"案发那阵我确实去过{scene}一带，还把与「{bp['cul_ev']}」相干的物什藏在{actual_spot}附近"
            )
            money_claim = f"那几日账面上有笔零碎的{goods}货款来往，数目我都记在本子上了，绝无异常"
            rel_claim = c.get("motive_text") or "与事主平日仅有些微财货磕碰，早算清了"
            side_obs = ""
            time_refutes = [
                "lie_timeline", "timeline_conflict", "station_pass_conflict",
                "witness_account", "autopsy_report", "time_window",
                "barracks_night_log", "contradiction_chain", f"alibi_conflict:{sid}",
            ]
            money_refutes = [
                "ledger_anomaly", "tool_binding", "hidden_stash", "confessed_stash",
                "paper_mismatch", "evidence_chain", "tox_refined", "sealed_blocks",
                "bank_trail", "trick_broken",
            ]
            rel_refutes = [
                "network_trace", "tip_origin", "registry_identity", "rumor_trace",
                "telegraph_check", "plea_confession",
            ]
            alibi_meta = {
                "alibi_witness_id": lie_wid,
                "alibi_witness_name": lie_wname,
                "alibi_witness_role": lie_spot_role,
            }
        else:
            b = inn_bindings[sid]
            claim_text = (
                f"案发前后我一直在{b['spot']}办事歇脚，"
                f"{b['wrole']}{b['wname']}就在场，可以替我作证"
            )
            actual_spot = b["spot"]
            hide_detail = (
                f"那天晚上我真在{b['spot']}待了半个时辰，"
                f"您去问{b['wrole']}{b['wname']}，他准能证明"
            )
            money_claim = _INNOCENT_MONEY_STORIES[hash_int(case_id, sid, "money") % len(_INNOCENT_MONEY_STORIES)]
            rel_claim = _INNOCENT_REL_STORIES[hash_int(case_id, sid, "rel") % len(_INNOCENT_REL_STORIES)]
            side_obs = (
                f"不过案发前我在巷口瞧见一个{bp['cul_desc_brief']}的人往{scene}那头急走，"
                f"您不妨顺着这条线去查"
            )
            time_refutes, money_refutes, rel_refutes = [], [], []
            alibi_meta = {
                "alibi_witness_id": b["wid"],
                "alibi_witness_name": b["wname"],
                "alibi_witness_role": b["wrole"],
            }

        truths[sid] = {
            "truth_mode": "lying" if is_cul else "honest",
            "lie_slot_index": 0 if is_cul else -1,
            "slots": [
                {"slot_id": f"{sid}_slot_time", "topic": "行踪", "claim_text": claim_text,
                 "refute_tags": time_refutes, "is_lie": is_cul},
                {"slot_id": f"{sid}_slot_money", "topic": "财货", "claim_text": money_claim,
                 "refute_tags": money_refutes, "is_lie": is_cul},
                {"slot_id": f"{sid}_slot_rel", "topic": "关系", "claim_text": rel_claim,
                 "refute_tags": rel_refutes, "is_lie": is_cul},
            ],
            "hidden_fact": hide_detail,
            "side_observation": side_obs,
            "actual_spot": actual_spot,
            "tool_items": list(s.get("tool_items") or []),
            "scene_phys": ev.get("scene_phys") or f"{scene}留有踩踏与翻动痕迹",
            **alibi_meta,
        }
    return witnesses, truths


def _suspect_public(s):
    pop = s.get("pop_min") or {}
    short = short_role_zh(s, default="涉案居民")
    return {
        "id": s.get("id"), "name": s.get("name") or "涉案人",
        "job_zh": short, "role_zh": short,
        "culture_zh": s.get("culture_zh") or "", "state_zh": s.get("state_zh") or "",
        "class_zh": {"upper_class": "上层人家", "middle_class": "殷实人家",
                     "lower_class": "贫寒人家"}.get(s.get("class_key"), "普通人家"),
        "tool_items": list(s.get("tool_items") or [])[:2],
        "good_name": s.get("good_name") or "",
        "literacy_tier": s.get("literacy_tier") or "粗通文字",
        "acceptance": round(float(pop.get("acceptance_data") or 0.5) * 100)
        if isinstance(pop.get("acceptance_data"), (int, float)) else None,
    }


def _initial_guard_trust(s):
    guard, trust = 42, 42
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
    active = set((law_context or {}).get("active_laws") or [])
    mandate_start = int(cfg.get("crime_high_authority_mandate_start", 60)) if (HIGH_PRESSURE_MANDATE_LAWS & active) else int(cfg.get("crime_start_mandate", 50))
    imp = (case_dict or {}).get("impact") or {}
    try:
        turmoil = float(imp.get("turmoil_pct") or 0)
    except (TypeError, ValueError):
        turmoil = 0.0

    witnesses, truths = _build_witnesses_and_truths(case_dict)
    bp_init = _build_case_clues(case_dict)
    import crime_health as CH
    health_state = CH.init_case_health(
        case_dict, witnesses,
        cul_tool_str=bp_init["cul_tool_str"],
        time_zh=bp_init["time"],
    )
    suspects_state = {}
    for s in ((case_dict or {}).get("people") or {}).get("suspects") or []:
        sid = s.get("id")
        g, t = _initial_guard_trust(s)
        suspects_state[sid] = {
            "guard": g, "trust": t, "alert": 22 + hash_int(case_id, sid, "al") % 12,
            "contra": 0, "surveilled": 0, "surveil_logs": [], "tool_mismatch": 0,
            "alibi_verified": False, "alibi_hint_given": False, "torture_lead_given": False,
            "confessed": False, "torture_confessed": False, "alibi_refuted": False,
            "asked_topics": [],
            "ask_counts": {}, "statements": [], "_stmt_counter": 0,
            "_truth": truths[sid],
        }
    return {
        "phase": "recon", "room_id": "room_scene", "ap": max_ap, "max_ap": max_ap,
        "ap_spent": 0, "funds": funds, "mandate": mandate_start, "unrest": clamp(turmoil, 0, 20),
        "action_seq": 0, "seq": 0, "room_moves": [], "scene_swept": False,
        "autopsy_done": False, "specialist_done": False, "sealed_autopsy": False, "cordon_done": False,
        "tip_origin": False, "audit_clean": False, "escort_left": 0, "informant_pending": 0,
        "open_court_flag": None, "patrol_saves": 0,
        "torture_count": 0, "torture_marks_count": 0, "torture_methods_used": [],
        "torture_stash_lead_sid": "", "stash_raided": False,
        "trick_broken": False, "beneficiary_traced": False,
        "ransom_letter_checked": False, "ransom_stakeout_done": False, "hostage_rescued": False,
        "force_search_count": 0, "gentry_initial_mod": 0,
        "witness_attack_resolved": False, "witness_attack_info": None,
        "health": health_state,
        "evidence_list": [], "_ev_counter": 0,
        "suspects_state": suspects_state, "witnesses": witnesses,
        "investigation_turns": [], "assistant_turns": [],
        "seen_emergent_actions": [],
        "processed_requests": {}, "pending_tick_notes": [],
        "warehouse_incident_count": 0,
        "_current_action_id": "", "_used_repeat_keys": [],
    }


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
    seen = set(state.get("seen_emergent_actions") or [])
    for rid in resolve_active_room_ids(case_dict, law_context, cfg):
        sp = ROOM_SPECS[rid]
        r_lock = room_lock_reason(case_dict, law_context, rid, cfg)
        acts = []
        new_emg = 0
        for a in ACTION_SPECS:
            if a["room_id"] != rid:
                continue
            av = action_availability(a, state, case_dict, law_context, cfg)
            if not av.get("visible", True):
                continue
            if r_lock:
                av = dict(av, enabled=False, lock_reason=r_lock)
            is_emg = a.get("visibility") == "emergent"
            is_new = bool(is_emg and a["id"] not in seen)
            if is_new:
                new_emg += 1
            item = {k: a.get(k) for k in (
                "id", "room_id", "name", "desc", "unlock_label", "target_kind",
                "kind", "topics", "visibility", "badge",
            )}
            item["is_new_emergent"] = is_new
            item["uses_topic"] = bool(a.get("topics"))
            item["uses_tone"] = a["id"] in ("cell_question", "cell_empathy")
            item["uses_free_text"] = a["id"] != "ev_lab_chain"
            item.update(av)
            acts.append(item)
        out.append({
            "room_id": rid, "name": room_name_for(rid, case_dict, law_context),
            "icon": sp["icon"], "role": sp["role"],
            "subtitle": sp["subtitle"], "desc": sp["desc"],
            "locked": bool(r_lock), "lock_reason": r_lock,
            "new_emergent_count": new_emg,
            "actions": acts,
        })
    return out


def _detect_new_emergent_notes(state, case_dict, law_context, cfg=None):
    seen = set(state.get("seen_emergent_actions") or [])
    notes = []
    for rid in resolve_active_room_ids(case_dict, law_context, cfg):
        for a in ACTION_SPECS:
            if a["room_id"] != rid or a.get("visibility") != "emergent":
                continue
            if a["id"] in seen:
                continue
            if _show_if_met(a, state, case_dict, law_context, cfg):
                seen.add(a["id"])
                rname = room_name_for(rid, case_dict, law_context)
                notes.append(f"【解锁新行动】可在「{rname}」执行「{a['name']}」")
    state["seen_emergent_actions"] = sorted(seen)
    return notes


def public_recon_state(state, case_dict, law_context, cfg=None):
    cfg = cfg or {}
    c = (case_dict or {}).get("case") or {}
    people = (case_dict or {}).get("people") or {}
    pol = (case_dict or {}).get("police") or {}
    loc_names = (law_context or {}).get("law_names_zh") or {}
    policing = (law_context or {}).get("policing_law") or pol.get("policing_law") or ""
    internal = (law_context or {}).get("internal_law") or pol.get("internal_law") or ""
    import crime_health as CH
    health_root = state.get("health") or {}
    h_suspects = health_root.get("suspects") or {}
    h_witnesses = health_root.get("witnesses") or {}
    victim = people.get("victim") or {}
    victim_inspected = bool(health_root.get("victim_inspected") or state.get("autopsy_done") or state.get("specialist_done"))
    victim_health_card = CH.public_health_card(
        health_root.get("victim"),
        inspected=victim_inspected,
        name=victim.get("name") or "事主",
        role_zh=short_role_zh(victim, default="受害者"),
    ) if health_root.get("victim") else None

    sus_out = []
    for s in people.get("suspects") or []:
        sid = s.get("id")
        st = (state.get("suspects_state") or {}).get(sid) or {}
        card = _suspect_public(s)
        card.update({
            "guard": int(st.get("guard") or 0), "trust": int(st.get("trust") or 0),
            "open_label": open_label(st), "contra": int(st.get("contra") or 0),
            "alert_label": alert_label(st), "surveilled": int(st.get("surveilled") or 0) > 0,
            "has_surveil_log": bool(st.get("surveil_logs")),
            "alibi_verified": bool(st.get("alibi_verified")),
            "alibi_refuted": bool(st.get("alibi_refuted")),
            "confessed": bool(st.get("confessed") or st.get("torture_confessed")),
            "health": CH.public_health_card(
                h_suspects.get(sid), inspected=True,
                name=s.get("name") or sid, role_zh=short_role_zh(s, default="嫌疑人"),
            ),
            "statements": [public_statement(x) for x in st.get("statements") or []],
        })
        sus_out.append(card)
    wit_out = []
    for w in state.get("witnesses") or []:
        fear = int(w.get("fear") or 50)
        w_short = short_role_zh(w, default="街坊")
        wit_out.append({
            "id": w["id"], "name": w["name"], "role_zh": w_short, "job_zh": w_short,
            "persona": w.get("persona") or "", "spot": w.get("spot") or "",
            "fear_label": "神色慌张" if fear >= 60 else ("尚算安稳" if fear >= 35 else "心平气和"),
            "cooperate": int(w.get("cooperate") or 50),
            "assaulted": bool(w.get("assaulted")),
            "health": CH.public_health_card(
                h_witnesses.get(w["id"]), inspected=True,
                name=w["name"], role_zh=w_short,
            ),
        })
    hl = case_harm_level(case_dict)
    case_pub = {
        "case_id": case_dict.get("case_id"), "crime_zh": c.get("crime_zh") or "刑案",
        "variant": c.get("variant"), "variant_label": c.get("variant_label") or "",
        "place": c.get("place") or "", "state_zh": c.get("state_zh") or "",
        "scene": c.get("scene") or "", "bzh": c.get("bzh") or "",
        "season": c.get("season") or "", "time": c.get("time") or "",
        "has_corpse": hl == "corpse", "has_bodily_harm": hl != "none", "harm_level": hl,
        "fatal": bool(c.get("fatal")),
        "victim_name": victim.get("name") or "事主", "victim_role": short_role_zh(victim, default="本地居民"),
        "policing_law_zh": law_label_zh(policing, loc_names, default="地方警务"),
        "internal_law_zh": law_label_zh(internal, loc_names, default="现行相关法令"),
    }
    turns_pub = [
        clean_role_text_for_turn(t, state.get("witnesses"), people.get("suspects"))
        for t in (state.get("investigation_turns") or [])
    ]
    rooms_pub = public_rooms(case_dict, law_context, state, cfg)
    active_ids = {rm["room_id"] for rm in rooms_pub}
    cur_rid = state.get("room_id") if state.get("room_id") in active_ids else (rooms_pub[0]["room_id"] if rooms_pub else "room_scene")
    return {
        "phase": state.get("phase", "recon"), "room_id": cur_rid,
        "ap": state.get("ap"), "max_ap": state.get("max_ap"), "ap_spent": state.get("ap_spent"),
        "funds": state.get("funds"), "mandate": state.get("mandate"), "unrest": state.get("unrest"),
        "action_seq": state.get("action_seq"), "seq": state.get("seq"),
        "rooms": rooms_pub, "case_pub": case_pub,
        "suspects": sus_out, "suspects_brief": [_suspect_public(s) for s in people.get("suspects") or []],
        "witnesses": wit_out,
        "victim_health": victim_health_card,
        "evidence": [public_evidence(e) for e in state.get("evidence_list") or []],
        "investigation_turns": turns_pub,
        "assistant_turns": copy.deepcopy(state.get("assistant_turns") or []),
        "room_moves": copy.deepcopy(state.get("room_moves") or []),
        "flags": {
            "autopsy_done": bool(state.get("autopsy_done")),
            "specialist_done": bool(state.get("specialist_done")),
            "sealed_autopsy": bool(state.get("sealed_autopsy")),
            "cordon_done": bool(state.get("cordon_done")),
            "escort_active": int(state.get("escort_left") or 0) > 0,
            "torture_count": int(state.get("torture_count") or 0),
            "torture_marks_count": int(state.get("torture_marks_count") or 0),
            "hostage_rescued": bool(state.get("hostage_rescued")),
        },
    }


_POLICE_LAW_ZH = {
    "law_no_police": "无专设警察", "law_local_police": "地方警察",
    "law_dedicated_police": "专职警察部队", "law_militarized_police": "军事化警察部队",
    "law_secret_police": "秘密警察", "law_shinsengumi": "新选组", "law_third_section": "第三厅",
    "law_okhrana": "奥克瑞纳安保处", "law_extraordinary_commission": "非常委员会",
    "law_national_guard": "国民警卫队", "law_no_home_affairs": "无内务机构",
    "law_local_policing": "地方警察",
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
    candidates = [(law_names_zh or {}).get(raw), _POLICE_LAW_ZH.get(raw)]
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


# ---------------------------------------------------------------------------
# 内部小工具
# ---------------------------------------------------------------------------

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


def _find_suspect(case_dict, sid):
    for s in ((case_dict or {}).get("people") or {}).get("suspects") or []:
        if s.get("id") == sid:
            return s
    return None


def _suspect_name(case_dict, sid):
    s = _find_suspect(case_dict, sid)
    return (s.get("name") or "") if s else ""


def _ev_brief_line(e):
    return f"{e['label']}：{e['fact_text'][:38]}"


def _speaker_for_suspect(s):
    job = short_role_zh(s, default="在押人")
    cl = {"upper_class": "平日养尊处优，极爱体面，话里带着生意人或老爷架子",
          "middle_class": "精打细算过日子，心思细密，怕吃官司连累家小",
          "lower_class": "常年做力气活养家，说话直朴，见了官差先三分怯"}.get(s.get("class_key"), "谨慎小心")
    lit = s.get("literacy_tier") or ""
    style = "认字多，话里爱咬文嚼字绕弯子" if lit in ("精通文墨", "博学多闻") else "大白话口语，急了会结巴"
    return {"name": s.get("name"), "role_zh": job, "persona": cl, "speech_style": style}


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


def _pack_result(st, req, aid, items, notes, facts, points, local, speaker, eids_override=None, room_id_override=None):
    spec = ACTION_MAP[aid]
    rid = room_id_override or spec["room_id"]
    case_dict = st.get("_case_dict") or {}
    lc = st.get("_law_context") or {}
    eids = [e["eid"] for e in items] if eids_override is None else list(eids_override)
    return {
        "ok": True, "action_id": aid, "action_zh": spec["name"],
        "room_id": rid, "room_zh": room_name_for(rid, case_dict, lc) if case_dict else ROOM_SPECS[rid]["name"],
        "player_said": req.get("player_said") or spec["name"],
        "program_note": " ".join(notes) or "本轮查访已记入侦讯底簿。",
        "eids_gained": eids, "ap_cost": int(req.get("_cost_ap", spec["cost_ap"])),
        "llm_mode": spec.get("kind", "program"),
        "speaker_name": speaker.get("name"), "speaker_role_zh": speaker.get("role_zh"),
        "persona": speaker.get("persona", ""), "speech_style": speaker.get("speech_style", ""),
        "mood_label": req.get("_mood_label") or "平静开口作答",
        "mood_candidates": MOOD_CANDIDATES,
        "line_count": int(req.get("_line_count") or (len(local) or 1)),
        "required_points": list(points or facts)[:4], "allowed_facts": list(facts)[:6],
        "local_replies": [{"speaker_name": speaker.get("name"), "text": t} for t in (local or ["……"])],
        "local_mood": "平静", "_req": req,
    }


def _default_scene_evidence_text(bp, ev):
    sp = ev.get("scene_phys") or ""
    if sp:
        return sp
    return f"现场（{bp['scene']}）留有踩踏擦痕与「{bp['cul_ev']}」一类遗留物"


# ---------------------------------------------------------------------------
# 各房间/行动处理器
# ---------------------------------------------------------------------------

def _act_scene(aid, st, req, case_dict, law_context, cfg):
    ev = case_dict.get("evidence") or {}
    bp = _build_case_clues(case_dict)
    expert = expert_for_case(case_dict, law_context)
    speaker = {"name": expert["name"], "role_zh": expert["role_zh"],
               "persona": expert["persona"], "speech_style": expert["speech_style"]}
    scene_phys = _default_scene_evidence_text(bp, ev)
    items, notes, facts, points, local = [], [], [], [], []

    if aid == "scene_sweep":
        st["scene_swept"] = True
        e = _new_evidence(st, "means", f"{bp['scene']}痕迹格目", scene_phys, 1,
                          tag="scene_trace", reliability=82, refute_tags=[])
        items.append(e)
        notes.append(f"初勘笔录记下现场环境与遗留物总览（要点：{bp['cul_ev']}）。")
        local = [f"大人您瞧，现场留着「{bp['cul_ev']}」和周遭痕印，小的先用石灰圈起，细处可再追问或送去查验。"]
    elif aid == "scene_question_forensics":
        st["scene_swept"] = True
        trick_tail = f"；另见异常：{bp['trick_warning']}" if bp["trick_warning"] else ""
        detail_txt = (
            f"依痕印深浅、步距与手法推断：出事时辰在{bp['season']}{bp['time']}前后，"
            f"动手之人{bp['cul_desc_brief']}，路数与「{bp['cul_tool_str']}」类物件吻合{trick_tail}"
        )
        e = _new_evidence(st, "time", "现场细部勘验推演单", detail_txt, 2,
                          tag="time_window", reliability=88, refute_tags=["time_window", "lie_timeline", "timeline_conflict"])
        items.append(e)
        facts.extend([
            f"事发时段在{bp['season']}{bp['time']}前后",
            f"细看现场痕迹，作案人{bp['cul_desc_brief']}",
            f"遗留「{bp['cul_ev']}」，手法偏向常使「{bp['cul_tool_str']}」的行当",
        ])
        if bp["trick_warning"]:
            facts.append(f"异常示警：{bp['trick_warning']}")
        points.extend([
            f"点出作案人「{bp['cul_desc_brief']}」及「{bp['cul_tool_str']}」特征",
            f"说清{bp['time']}前后时辰" + (f"并示警异常" if bp["trick_warning"] else ""),
        ])
        local = [
            f"回老爷，细看这痕迹与手法，动手的多半是个{bp['cul_desc_brief']}的人，惯使{bp['cul_tool_str']}。",
            (f"更蹊跷的是：{bp['trick_warning']}，您可顺着这茬反查。" if bp["trick_warning"]
             else f"时辰卡在{bp['time']}前后，谁若编排那会儿在别处，找他口供里的证人一核就露馅。"),
        ]
        notes.append(f"{expert['name']}给出推演：作案人{bp['cul_desc_brief']}" + ("，并示警存在掩饰诡计。" if bp["trick_warning"] else "。"))
    elif aid == "scene_cordon":
        st["cordon_done"] = True
        for w in st.get("witnesses") or []:
            w["fear"] = clamp(w["fear"] - 25)
            w["cooperate"] = clamp(w["cooperate"] + 20)
        notes.append("现场拉起麻绳加派岗哨，证人心神稍安，更愿吐露实情。")
        local = ["老爷放心，岗哨都布下了，街坊只许在外头瞧，证人小的亲自护着。"]
    elif aid in ("scene_force_entry", "law_search_warrant"):
        sid = req.get("target_id") or ""
        s = _find_suspect(case_dict, sid)
        if not s:
            return None, "请选择要搜检的嫌疑人"
        tr = st["suspects_state"][sid]["_truth"]
        active = set((law_context or {}).get("active_laws") or [])
        if aid == "law_search_warrant":
            lawful, rel = True, 95
            st["gentry_initial_mod"] = int(st.get("gentry_initial_mod") or 0) + 4
        else:
            lawful = has_local_suppression(case_dict, law_context) or "law_guaranteed_liberties" not in active
            rel = 88
            st["force_search_count"] = int(st.get("force_search_count") or 0) + 1
            st["suspects_state"][sid]["alert"] = clamp(st["suspects_state"][sid]["alert"] + 18)
            st["suspects_state"][sid]["trust"] = clamp(st["suspects_state"][sid]["trust"] - 12)
        is_cul = tr["truth_mode"] == "lying"
        sname = s.get("name")
        if is_cul:
            e = _new_evidence(st, "motive", f"{sname}宅中搜获涉案物",
                              f"{'持法庭搜查令' if aid=='law_search_warrant' else '差役'}在{sname}住处夹墙翻出与本案现场相合的物什（{bp['cul_ev']}）",
                              3 if aid == "law_search_warrant" else 2,
                              subject_id=sid, tag="hidden_stash", lawful=lawful, reliability=rel,
                              refute_tags=["tool_binding", "lie_timeline", "hidden_stash"])
            fact_line = f"在其住处夹墙里搜出与「{bp['cul_ev']}」相合的涉案物"
        else:
            e = _new_evidence(st, "identity", f"{sname}家中无异搜检记",
                              f"从{sname}家中搜出的皆是日常营生器具与寻常家计账本，未见与本案相干之物",
                              1, subject_id=sid, tag="registry_clean", lawful=lawful, reliability=rel, kind="alibi_hint")
            fact_line = "搜出的多是日常用物与家计账本，未见异常藏物"
        items.append(e)
        notes.append(f"对{sname}住所作{'合法令状搜查' if aid=='law_search_warrant' else '强行搜检'}：{fact_line}。")
        facts.append(fact_line)
        points.append(fact_line)
        speaker = {"name": "带队差役头", "role_zh": "领班缉捕差役", "persona": "干练老练的公门中人", "speech_style": "回禀口语干脆利落"}
        local = [f"回老爷，小的们依规把{sname}屋里查了个遍，{fact_line}，已登记封存。"]
    elif aid == "law_scene_reconstruct":
        e = _new_evidence(st, "time", "警探现场动线重演单",
                          f"职业警探串联已有线索重演动线：锁死作案人{bp['cul_desc_brief']}，系在{bp['time']}前后往返{bp['scene']}，足破时间差诡计",
                          3, subject_id=bp["culprit_id"], tag="time_window", reliability=92,
                          refute_tags=["time_window", "lie_timeline", "timeline_conflict"])
        items.append(e)
        st["trick_broken"] = True
        notes.append("警探完成现场动线重演，取得 3 级时间线实证并戳破掩饰伎俩。")
        local = ["老爷，动线都走通了：从落点、脚程到时辰，全指向那一类人，任何时间差诡计都圆不上了。"]
    elif aid == "tech_crime_photo":
        n = 0
        for e0 in st.get("evidence_list") or []:
            e0["sealed"] = True
            e0["reliability"] = clamp(int(e0.get("reliability") or 80) + 10)
            n += 1
        e = _new_evidence(st, "means", "现场影相原版存照",
                          f"以摄影干版拍存{bp['scene']}与「{bp['cul_ev']}」原状，全部已录证物可信度大增且免遭潮损质疑",
                          2, tag="sealed_blocks", sealed=True, reliability=96, refute_tags=[])
        items.append(e)
        notes.append(f"现场影相封存完成：在卷 {n} 件物证永久加封并提升可信度。")
        local = ["咔嚓一声，原状全拓在玻璃干版上了，往后堂上任谁也赖不掉。"]
    elif aid == "emg_raid_confessed_stash":
        sid = st.get("torture_stash_lead_sid") or bp["culprit_id"]
        sname = _suspect_name(case_dict, sid) or bp["culprit_name"]
        spot = st["suspects_state"].get(sid, {}).get("_truth", {}).get("actual_spot") or f"{bp['scene']}后巷"
        st["stash_raided"] = True
        e = _new_evidence(st, "means", f"{spot}起获涉案铁证",
                          f"依逼供线索直赴{spot}搜检，果然当场起获与「{bp['cul_ev']}」相合的涉案物什，经差役见证合法封签归卷",
                          3, subject_id=sid, tag="confessed_stash", lawful=True, reliability=95, sealed=True,
                          refute_tags=["hidden_stash", "confessed_stash", "tool_binding", "lie_timeline"])
        items.append(e)
        notes.append(f"顺供起赃大功告成！在{spot}合法起获指向{sname}的 3 级硬物证（已加封）。")
        local = [f"老爷，真叫撬对了！照供词去{spot}一挖，那包与「{bp['cul_ev']}」对得上的东西就在那儿，现在已是 100% 合法硬证！"]
    elif aid == "emg_trace_first_scene":
        st["trick_broken"] = True
        e = _new_evidence(st, "means", f"反查破诡：{bp['trick_name'] or '掩饰真相'}",
                          f"顺现场异常反查真相，戳破「{bp['trick_name'] or '伪装手法'}」：{bp['trick_warning']}；锁定向{bp['cul_desc_brief']}之真迹",
                          3, subject_id=bp["culprit_id"], tag="trick_broken", lawful=True, reliability=94,
                          refute_tags=["trick_broken", "lie_timeline", "tool_binding"])
        items.append(e)
        notes.append(f"成功识破本案诡计「{bp['trick_name'] or '掩饰'}」，取得 3 级破诡实证！")
        local = [f"好险没上当！顺着这处异常一反查，果然是个障眼法，真迹全记在这张破诡单上了。"]
    else:
        return None, "未知现场行动"
    return st, _pack_result(st, req, aid, items, notes, facts, points, local, speaker)


def _act_cells(aid, st, req, case_dict, law_context, cfg):
    c = (case_dict or {}).get("case") or {}
    bp = _build_case_clues(case_dict)
    sid = req.get("target_id") or ""
    s = _find_suspect(case_dict, sid)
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
        asked_topics = sst.setdefault("asked_topics", [])
        if topic not in asked_topics:
            asked_topics.append(topic)
        slot = tr["slots"][_topic_slot_idx(topic)]
        open_lbl = open_label(sst)
        w_ref = f"{tr.get('alibi_witness_role','')}{tr.get('alibi_witness_name','')}".strip()
        is_confessed = bool(sst.get("confessed"))
        is_torture_conf = bool(sst.get("torture_confessed"))
        is_refuted = bool(sst.get("alibi_refuted"))

        if is_confessed:
            notes.append(f"{s.get('name')}此前已认罪画押，此番顺着「{topic}」补充作案细节与悔罪交代。")
            facts.append(f"重要前情：{s.get('name')}此前在侦讯中已经合法认罪画押，承认案发当夜赴{tr['actual_spot']}并涉「{bp['cul_ev']}」")
            facts.append(f"本轮追问话题为「{topic}」，人物顺着已认罪的事实补充细节或交代心境")
            points.append("承接已经认罪的前情，就玩家新问焦点给出具体补充或悔意，回应自然推进")
            local = [
                f"老爷，小的方才已经全认了，那晚确实去过{tr['actual_spot']}。",
                f"您若还问{topic}这一节，小的不敢再隐瞒，照实补齐给大人。",
            ]
            mood_lbl = "已认罪画押，低头懊悔并据实补供"
        elif is_torture_conf:
            notes.append(f"{s.get('name')}此前已在逼供下松口招出藏物处，此番心虚畏惧并试图求情。")
            facts.append(f"重要前情：{s.get('name')}此前在逼供之下已供出「{tr['actual_spot']}」的藏物线索")
            facts.append(f"本轮追问话题为「{topic}」，人物既心虚害怕再吃苦头，又围绕已招供内容作进一步辩白或交代")
            points.append("承接先前已松口招出藏物处的前情，流露畏惧痛楚与求情之意")
            local = [
                f"老爷，小的前头已经招出{tr['actual_spot']}那处地方了……实在经不住再问了。",
                f"至于{topic}一节，小的也是被逼无奈才走到这一步……",
            ]
            mood_lbl = "防线已破，心虚畏惧、疼痛未消"
        elif is_refuted and _topic_slot_idx(topic) == 0:
            notes.append(f"{s.get('name')}先前所报不在场证人{w_ref}已被证伪，追问之下只得支吾改口。")
            facts.append(f"重要前情：{s.get('name')}先前谎称案发时在{tr.get('alibi_witness_name') or '该处'}处，已被当面证伪否认见过其人")
            facts.append(f"围绕「{topic}」被再问时，人物心虚慌张、试图辩称记错时辰或转移话头")
            points.append(f"承认{w_ref}既说没见过自己，声气发虚地辩称许是记岔或慌乱改口")
            local = [
                f"（喉头一紧）这……{w_ref}既说那会儿没瞧见小的，许是小的记岔了时辰……",
                "老爷容小的再仔细想想，那晚我真没打算撒谎……",
            ]
            mood_lbl = "谎言已被证伪，声气发虚、慌乱找补"
        elif repeat and cfg.get("crime_suspect_repeat_diminishing", True):
            rep_slot = tr["slots"][_topic_slot_idx(topic)]
            notes.append(f"同一话题再问起时{s.get('name')}只重复先前说法，未添新内容。")
            if w_ref and _topic_slot_idx(topic) == 0:
                facts.append(f"该人此前口供：{rep_slot['claim_text']}")
                points.append(f"顺着玩家本轮新追问的角度补充神态与语气，证人姓名仍为{w_ref}")
                local = ["这话小的方才已经回过了，句句是实，实在没有再添的。", f"老爷若不信，只管去问{w_ref}。"]
            else:
                facts.append(f"该人此前口供：{rep_slot['claim_text']}")
                local = ["这话小的方才已经回过了，句句是实，实在没有再添的。", "小的说的句句属实，并无改口之处。"]
            mood_lbl = "被反复追问同一处，有些不耐烦"
        else:
            claim = slot["claim_text"]
            _new_statement(st, sid, topic, claim, lawful=True, slot_id=slot["slot_id"], refute_tags=slot["refute_tags"])
            e_axis = "time" if topic in ("行踪", "当日见闻") else ("motive" if topic == "财货" else "network")
            # 记录可参与「证物印证合卷」的口供证物
            e = _new_evidence(st, e_axis, f"{s.get('name')}「{topic}」口供", f"{s.get('name')}供称：{claim}", 1,
                              subject_id=sid, tag="oral_statement", lawful=True, reliability=74,
                              refute_tags=slot["refute_tags"])
            items.append(e)
            notes.append(f"记下{s.get('name')}关于「{topic}」的口供：{claim[:46]}。")
            facts.append(f"该人关于{topic}的供述是：{claim}")
            if w_ref and _topic_slot_idx(topic) == 0:
                points.append(f"提到证人时原样报出{w_ref}及供述中的落脚处所")
            local = [claim, "大人明鉴，小的说的都是实名实处，您派人一问便知。"]
            mood_lbl = "嘴硬撑着圆谎，眼神有些闪躲" if (slot["is_lie"] and open_lbl in ("缄默", "支吾")) else "顺着问话小心作答"
            if open_lbl in ("松动", "畅所欲言"):
                if is_cul and topic in ("行踪", "当日见闻"):
                    facts.append(f"他话里透出案发前后曾靠近{c.get('scene') or '现场'}一带的口风")
                    points.append("在口风里透出一点去过现场附近、又赶紧往回收的破绽")
                elif (not is_cul) and tr.get("side_observation") and topic in ("关系", "当日见闻"):
                    facts.append(tr["side_observation"])
                    points.append("顺口说出在巷口见过的可疑人影特征，指明一条新线")
                    local = [claim, tr["side_observation"]]
                    notes.append(f"{s.get('name')}另提供一条侧面见闻，指向案发前可疑人物特征。")
    elif aid == "cell_empathy":
        _apply_tone(sst, req.get("tone") or "宽言")
        sst["trust"] = clamp(sst["trust"] + 14)
        sst["guard"] = clamp(sst["guard"] - 10)
        if sst["trust"] >= 58:
            if not is_cul:
                e = _new_evidence(st, "time", f"{s.get('name')}自陈证人线索",
                                  f"{s.get('name')}卸下心防：{tr['hidden_fact']}", 2,
                                  subject_id=sid, tag="alibi_hint", reliability=86, kind="alibi_hint")
                items.append(e)
                sst["alibi_hint_given"] = True
                facts.append(tr["hidden_fact"])
                points.extend(["感激老爷肯听实话", f"准确报出「{tr['actual_spot']}」和证人{tr['alibi_witness_role']}{tr['alibi_witness_name']}"])
                notes.append(f"{s.get('name')}供出实名证人：{tr['alibi_witness_role']}{tr['alibi_witness_name']}（{tr['actual_spot']}）。")
                local = [f"老爷宽宏，小的实在踏实了。{tr['hidden_fact']}！"]
            else:
                e = _new_evidence(st, "network", f"{s.get('name')}言谈露出行踪",
                                  f"{s.get('name')}在宽言安抚下无意说漏曾在{tr['actual_spot']}一带走动", 2,
                                  subject_id=sid, tag="network_trace", reliability=82, refute_tags=["network_trace", "lie_timeline"])
                items.append(e)
                facts.append(f"套出其人案发前后曾在{tr['actual_spot']}一带露过面")
                points.append(f"无意说漏曾在{tr['actual_spot']}附近露过面，随即想岔开话头")
                notes.append(f"{s.get('name')}松口漏出案发前后的行踪碎片。")
                local = [f"老爷体恤……那日我确在{tr['actual_spot']}边转过一圈，可也就看了一眼就回了！"]
            mood_lbl = "心怀感激，话匣子打开"
        else:
            notes.append(f"{s.get('name')}戒心虽稍缓，仍只肯说些场面话。")
            facts.append("对方戒心尚未全消，仍需再宽慰或以证物相询")
            points.append("嘴上谢过老爷宽宏，对要紧事仍含糊其辞")
            mood_lbl = "有些动摇但仍留着戒心"
            local = ["老爷这话说到小的痛处了……只是这案子牵涉太大，小的还得再想想。"]
            line_count = 1
    elif aid == "cell_confront":
        ev_obj = _find_ev(st, req.get("evidence_id") or "")
        if not ev_obj:
            return None, "请先勾选一件已持有的证物再对质"
        tags = set(ev_obj.get("refute_tags") or [])
        matched_slot = next((sl for sl in tr["slots"] if tags & set(sl.get("refute_tags") or [])), None)
        if matched_slot is None and is_cul and ev_obj.get("tag") in CONFRONT_CONFLICT_TAGS and ev_obj.get("subject_id") in ("", sid):
            matched_slot = tr["slots"][0]
        if matched_slot and is_cul:
            sst["contra"] = int(sst.get("contra") or 0) + 1
            sst["guard"] = clamp(sst["guard"] - 18)
            sst["alert"] = clamp(sst["alert"] + 12)
            matched_slot["exposed"] = True
            for stm in sst.get("statements") or []:
                if stm.get("slot_id") == matched_slot["slot_id"]:
                    stm["exposed"] = True
            notes.append(f"证物「{ev_obj['label']}」戳中{s.get('name')}供述破绽（矛盾 +1，共 {sst['contra']} 处）。")
            w_ref = f"{tr.get('alibi_witness_role','')}{tr.get('alibi_witness_name','')}".strip()
            facts.append(f"先前说「{matched_slot['claim_text'][:48]}」，被「{ev_obj['label']}」当场驳住，实际曾在{tr['actual_spot']}")
            if w_ref:
                facts.append(f"其自报证人为{w_ref}")
            points.extend([f"被「{ev_obj['label'][:14]}」问住，认下先前话里有假", f"声气发虚地往「{tr['actual_spot']}」找补"])
            local = ["（额头冒汗）这……许是小的记岔了日子，我再想想那日去的到底是哪儿……",
                     "老爷饶恕，我确是打那儿经过了，可真没干伤天害理的事啊！"]
            mood_lbl = "被证据戳中软肋，强作镇定却露了怯"
        else:
            sst["trust"] = clamp(sst["trust"] - 8)
            sst["guard"] = clamp(sst["guard"] + 5)
            notes.append(f"所持「{ev_obj['label']}」与{s.get('name')}当前供述对不上茬口，未能驳倒对方。")
            w_ref = f"{tr.get('alibi_witness_role','')}{tr.get('alibi_witness_name','')}".strip()
            facts.append(f"「{ev_obj['label']}」驳不倒他，对方反而底气更足")
            if w_ref:
                facts.append(f"若提及不在场证人，实名是{w_ref}")
            points.append("指出这件证物跟自己的话并不相干，神色稳了几分")
            local = [f"老爷，这「{ev_obj['label']}」跟小的说的事挨不上边啊，您再细细核核。"]
            mood_lbl = "见对方拿错证据，暗暗松了口气"
    elif aid == "torture":
        methods = torture_methods_availability(st, case_dict, law_context, cfg)
        want_mid = req.get("torture_method") or ""
        m = next((x for x in methods if x["id"] == want_mid), None)
        if not m:
            m = next((x for x in methods if x["enabled"]), None)
        if not m or not m["enabled"]:
            return None, (m["lock_reason"] if m else "当前无可用的逼供方式")
        m_spec = TORTURE_METHOD_MAP[m["id"]]
        # 扣除该方式特有代价（action 级代价为 0，这里独立按方式计）
        st["funds"] = max(0, int(st.get("funds") or 0) - int(m["funds"]))
        st["mandate"] = max(0, int(st.get("mandate") or 0) - int(m["mandate"]))
        st["unrest"] = clamp(int(st.get("unrest") or 0) + int(m["unrest"]))
        gdrop = int(m_spec["guard_drop"])
        if m["id"] == "livelihood_threat" and s.get("class_key") == "lower_class":
            gdrop = 16
        sst["guard"] = clamp(sst["guard"] - gdrop)
        sst["trust"] = clamp(sst["trust"] - int(m_spec["trust_drop"]))
        sst["alert"] = clamp(sst["alert"] + int(m_spec["alert_add"]))
        st["torture_count"] = int(st.get("torture_count") or 0) + 1
        st.setdefault("torture_methods_used", []).append(m["id"])
        if m_spec["leaves_marks"]:
            st["torture_marks_count"] = int(st.get("torture_marks_count") or 0) + 1

        # 应用 RimWorld 健康系统伤病变化
        import crime_health as CH
        h_root = st.setdefault("health", {})
        h_sus = h_root.setdefault("suspects", {})
        if sid not in h_sus:
            h_sus[sid] = CH.build_npc_initial_health(f"{case_dict.get('case_id')}|s|{sid}")
        injury_summary = CH.apply_torture_injury(h_sus[sid], m["id"], m["name"])
        if injury_summary:
            notes.append(f"健康变化：{injury_summary}。")
            facts.append(f"受刑身体反应：{injury_summary}")

        # 必产出至少 1 条可独立核查的真情报！
        if not is_cul:
            if not sst.get("alibi_verified") and not sst.get("torture_lead_given"):
                sst["torture_lead_given"] = True
                lead_txt = (
                    f"{s.get('name')}在「{m['name']}」之下哭喊招出实情："
                    f"「那天晚上我真在{tr['actual_spot']}，您去问{tr['alibi_witness_role']}{tr['alibi_witness_name']}，他能替我证明！」"
                )
                e_lead = _new_evidence(
                    st, "time", f"{s.get('name')}供出证人{tr['alibi_witness_name']}", lead_txt, 2,
                    subject_id=sid, tag="alibi_lead", lawful=True, reliability=80, kind="alibi_hint",
                )
                items.append(e_lead)
                facts.append(lead_txt)
                points.extend([
                    f"按「{m['name']}」的压迫反应写出惊惧神色",
                    f"哭喊报出真实落脚点「{tr['actual_spot']}」与具名证人「{tr['alibi_witness_role']}{tr['alibi_witness_name']}」",
                ])
                local = [
                    f"（惊惧发颤）别、别再这样了！我招！那天晚上我真去了{tr['actual_spot']}！",
                    f"老爷去问{tr['alibi_witness_role']}{tr['alibi_witness_name']}，他准能证明！",
                ]
                notes.append(f"施用「{m['name']}」：撬出可核查证人情报——去茶肆找{tr['alibi_witness_role']}{tr['alibi_witness_name']}对证！")
            else:
                side_txt = tr.get("side_observation") or f"我曾在巷口见过{bp['cul_desc_brief']}之人匆匆往{bp['scene']}去"
                lead_txt = f"{s.get('name')}在「{m['name']}」之下吐露不敢惹祸的目击线索：{side_txt}"
                e_lead = _new_evidence(
                    st, "identity", f"{s.get('name')}吐露的目击线索", lead_txt, 2,
                    subject_id="", tag="witness_account", lawful=True, reliability=78,
                    refute_tags=["witness_account", "lie_timeline"], kind="lead",
                )
                items.append(e_lead)
                facts.append(lead_txt)
                points.extend(["惊惧之下吐露此前不敢讲的侧面目击", f"清晰说出「{bp['cul_desc_brief']}」关键特征"])
                local = ["老爷饶命，我真没干！不过我把压在肚里不敢说的倒出来——", side_txt]
                notes.append(f"施用「{m['name']}」：撬出真凶特征侧面目击线索。")

            # 仅明刑留痕重杖额外生成低可靠度屈打成招画押单
            if m_spec["leaves_marks"]:
                conf_txt = f"{s.get('name')}受「{m['name']}」留有外伤并被迫画押，供单程序瑕疵显著（可靠性低，须靠独立证物核实）"
                e_conf = _new_evidence(
                    st, "means", f"{s.get('name')}明刑画押供单", conf_txt, 1,
                    subject_id=sid, tag="torture_confession", lawful=False, reliability=40, kind="confession",
                )
                e_conf["_is_torture"] = True
                e_conf["_false_confession"] = True
                items.append(e_conf)
                _new_statement(st, sid, "画押口供", conf_txt, lawful=False)
                notes.append("（明刑留有外伤并附一份瑕疵画押供单，庭审若强采将遭攻讦。）")
        else:
            sst["torture_confessed"] = True
            if not st.get("torture_stash_lead_sid"):
                st["torture_stash_lead_sid"] = sid
                lead_txt = (
                    f"{s.get('name')}在「{m['name']}」之下崩溃供出关键藏物线索："
                    f"「我招！那天晚上我确实去过{tr['actual_spot']}，把与「{bp['cul_ev']}」相干的东西藏在那儿附近了！」"
                )
                e_lead = _new_evidence(
                    st, "means", f"{s.get('name')}招供的藏物线索", lead_txt, 2,
                    subject_id=sid, tag="stash_lead", lawful=not m_spec["leaves_marks"], reliability=82,
                    refute_tags=["hidden_stash", "lie_timeline"], kind="lead",
                )
                items.append(e_lead)
                facts.append(lead_txt)
                points.extend([
                    f"呈现「{m['name']}」后的崩溃防线",
                    f"清晰招出「那天晚上确实去了{tr['actual_spot']}，东西藏在那儿」",
                ])
                local = [
                    f"（冷汗涔涔，终于崩了）我招！我招！那天晚上我确实去了{tr['actual_spot']}！",
                    f"那件「{bp['cul_ev']}」就藏在那附近……求老爷照规矩收网，放我一条活路！",
                ]
                notes.append(f"施用「{m['name']}」击穿防线：逼出藏匿点「{tr['actual_spot']}」，已解锁「顺供直捣藏匿点起赃」（去案发现场执行即可获 3 级合法硬证）！")
            else:
                tw_txt = bp["trick_warning"] or f"其实我根本没去过{tr['alibi_witness_role']}{tr['alibi_witness_name']}那儿，那是扯谎应付的"
                lead_txt = f"{s.get('name')}在追逼下供出掩饰破绽：{tw_txt}"
                e_lead = _new_evidence(
                    st, "time", f"{s.get('name')}供出诡计破绽", lead_txt, 2,
                    subject_id=sid, tag="timeline_conflict", lawful=not m_spec["leaves_marks"], reliability=84,
                    refute_tags=["lie_timeline", "timeline_conflict", "trick_broken"], kind="lead",
                )
                items.append(e_lead)
                sst["contra"] = int(sst.get("contra") or 0) + 1
                facts.append(lead_txt)
                points.append("崩溃交代先前说谎/掩饰的具体破绽")
                local = ["我全说了，不敢再瞒——", tw_txt]
                notes.append(f"施用「{m['name']}」再撬真情：揭破其谎言与掩饰破绽（矛盾 +1）！")
        mood_lbl = "防线彻底失守，惊惧吐露实情"
        if m["id"] == "threaten_family":
            notes.append("（暗桩传话以家人安危相挟，体表零伤痕但民怨 +8。）")
        elif m["id"] == "traceless":
            notes.append("（暗审未在体表留痕；公堂只要以合法起获的独立物证定罪，不致被当庭验伤攻讦。）")
    elif aid == "emg_plea_break":
        if is_cul:
            sst["confessed"] = True
            e = _new_evidence(st, "means", f"{s.get('name')}合法认罪自白",
                              f"{s.get('name')}在铁证与矛盾压身下心防崩溃，合法画押供述案发当夜赴{tr['actual_spot']}经过与「{bp['cul_ev']}」藏处",
                              3, subject_id=sid, tag="plea_confession", lawful=True, reliability=93,
                              refute_tags=["plea_confession", "lie_timeline", "hidden_stash"])
            items.append(e)
            st["torture_stash_lead_sid"] = st.get("torture_stash_lead_sid") or sid
            notes.append(f"趁势心理突破成功：{s.get('name')}合法自白认罪，取得 3 级硬证！")
            local = [f"罢了……证据全对上了，我全盘招认。那晚我确实去了{tr['actual_spot']}，求大人照律发落。"]
        else:
            sst["alibi_verified"] = True
            e = _new_evidence(st, "identity", f"{s.get('name')}自证清白并指明线索",
                              f"{s.get('name')}痛哭陈明实情（{tr['hidden_fact']}），并提供侧面线索：{tr['side_observation']}",
                              2, subject_id=sid, tag="alibi_verified", lawful=True, reliability=92, kind="alibi_verified")
            items.append(e)
            notes.append(f"{s.get('name')}趁势陈冤洗脱嫌疑，并给出指向真凶特征的侧面情报。")
            local = [f"大人明察！{tr['hidden_fact']}。{tr['side_observation']}"]
        facts.append(notes[-1])
        points.append("情绪崩塌或豁然吐露真言，语气恳切")
        mood_lbl = "防线彻底松动，倾囊吐露真情"
    else:
        return None, "未知班房行动"

    res = _pack_result(st, req, aid, items, notes, facts, points, local, speaker)
    res["mood_label"] = mood_lbl
    res["line_count"] = line_count
    res["target_id"] = sid
    res["speaker_name"] = s.get("name")
    res["speaker_role_zh"] = speaker["role_zh"]
    return st, res


def _act_coroner(aid, st, req, case_dict, law_context, cfg):
    bp = _build_case_clues(case_dict)
    expert = expert_for_case(case_dict, law_context)
    speaker = {"name": expert["name"], "role_zh": expert["role_zh"],
               "persona": expert["persona"], "speech_style": expert["speech_style"]}
    trk = bp["trick_key"]
    items, notes, facts, points, local = [], [], [], [], []
    if aid == "coroner_autopsy":
        st["autopsy_done"] = True
        st["specialist_done"] = True
        import crime_health as CH
        h_root = st.setdefault("health", {})
        h_root["victim_inspected"] = True
        wound_detail = CH.health_forensic_summary(h_root.get("victim"))
        trick_txt = f"；格目另查明：{bp['trick_warning']}" if trk in ("moved_body", "fake_suicide", "poison_food", "sink_body", "body_to_anatomy", "tamper_recipe") and bp["trick_warning"] else ""
        wound_part = f"；验明部位创伤：{wound_detail}" if wound_detail else ""
        txt = (f"验尸格目载明：致命创口宽窄与发力角度贴合「{bp['cul_tool_str']}」类器物，"
               f"伤口残留与「{bp['cul_ev']}」一致，死亡时段定在{bp['time']}前后{wound_part}{trick_txt}")
        e = _new_evidence(st, "means", "验尸格目正本", txt, 2, tag="autopsy_report", reliability=91,
                          refute_tags=["autopsy_report", "tool_binding", "lie_timeline"])
        if st.get("sealed_autopsy") or st.get("cordon_done"):
            e["sealed"] = True
        items.append(e)
        facts.append(txt)
        if wound_detail:
            points.append(f"据实报出验明部位创伤：{wound_detail[:60]}")
        notes.append(f"{expert['name']}开出验尸格目：锁定「{bp['cul_tool_str']}」与{bp['time']}死亡窗（已解锁受害者健康伤痕图谱）。")
        local = [f"老爷，格目填妥了：痕宽与受力角度正合「{bp['cul_tool_str']}」一路器物，死亡时辰定在{bp['time']}前后{wound_part}{trick_txt}。"]
    elif aid == "coroner_tox_lab":
        e0 = _pick_evidence_arg(st, req)
        if not e0:
            return None, "请先取得至少一件证物再送化验"
        e0["strength"] = clamp(int(e0.get("strength") or 1) + 1, 1, 3)
        e0["reliability"] = clamp(int(e0.get("reliability") or 80) + 10, 20, 100)
        e0.setdefault("refute_tags", []).append("tox_refined")
        residue_hint = bp["cul_good"] or bp["cul_job"]
        res_ev = _new_evidence(st, "means", f"{e0['label']}药毒化验单",
                               f"银针药水细验「{e0['label']}」附着微尘：检出「{residue_hint}」行当常见残留，指向常接触{residue_hint}之人",
                               2, tag="tox_refined", reliability=90, refute_tags=["tox_refined", "tool_binding"])
        items.append(res_ev)
        notes.append(f"药毒化验完成：检出「{residue_hint}」相关残留。")
        facts.append(res_ev["fact_text"])
        points.append(f"点明检出的是「{residue_hint}」一类物什残留")
        local = [f"回老爷，银针药汤连试三回，「{e0['label']}」上头沾着「{residue_hint}」行当特有的渍味！"]
    elif aid == "coroner_hand_compare":
        sid = req.get("target_id") or ""
        s = _find_suspect(case_dict, sid)
        if not s:
            return None, "请选择要比对器具的嫌疑人"
        sst = st["suspects_state"][sid]
        tname = "、".join(str(t) for t in (s.get("tool_items") or [])[:2]) or (s.get("good_name") or "随身器具")
        if sst["_truth"]["truth_mode"] == "lying":
            e = _new_evidence(st, "means", f"{s.get('name')}凶器创口比对单",
                              f"比对发现{s.get('name')}惯用的「{tname}」刃口缺口与创口痕宽严丝合缝",
                              2, subject_id=sid, tag="tool_binding", reliability=88, refute_tags=["tool_binding"])
            items.append(e)
            notes.append(f"凶器比对命中：{s.get('name')}的「{tname}」与创口相合！")
            facts.append(e["fact_text"])
            points.append(f"直说「{tname}」缺口与创口对得上")
            local = [f"老爷您瞧这道缺口，正是{tname}崩出来的茬口，宽窄分毫不差！"]
        else:
            sst["tool_mismatch"] = int(sst.get("tool_mismatch") or 0) + 1
            e = _new_evidence(st, "identity", f"{s.get('name')}器具不符勘记",
                              f"{s.get('name')}惯用的「{tname}」尺寸刃角与创口不符，未见血迹使用痕",
                              1, subject_id=sid, tag="tool_mismatch", reliability=84, kind="alibi_hint")
            items.append(e)
            notes.append(f"凶器比对不符：{s.get('name')}惯用器具与创口无关（排除参考）。")
            facts.append(e["fact_text"])
            points.append("如实禀明器具与创口不合")
            local = [f"老爷明察，这{tname}的口子和创口差着老大一截呢。"]
    elif aid == "coroner_seal_copy":
        st["sealed_autopsy"] = True
        for e0 in st.get("evidence_list") or []:
            if e0.get("axis") == "means":
                e0["sealed"] = True
        notes.append("格目副本已火漆封存押签，防篡改并强化当庭背书。")
        local = ["副本已经火漆封好，往后谁也挑不出换纸改字的毛病。"]
    elif aid == "tech_modern_tox":
        e0 = _pick_evidence_arg(st, req)
        if not e0:
            return None, "请先取得至少一件证物"
        e0["strength"] = 3
        e0["sealed"] = True
        e0["reliability"] = 96
        res_ev = _new_evidence(st, "means", "近代化学试剂精验报告",
                               f"以近代试剂精密检验「{e0['label']}」，铁定指向{bp['cul_job']}及「{bp['cul_good'] or bp['cul_ev']}」来源，已永久封签",
                               3, subject_id=bp["culprit_id"], tag="tox_refined", sealed=True, reliability=96,
                               refute_tags=["tox_refined", "tool_binding", "lie_timeline"])
        items.append(res_ev)
        notes.append("近代化学试剂精验完成，产 3 级永久封签硬证！")
        local = ["试剂变色毫厘不爽，物证直接升作 3 级铁证并永久封存！"]
    else:
        return None, "未知仵作房行动"
    return st, _pack_result(st, req, aid, items, notes, facts, points, local, speaker)


def _act_specialist(aid, st, req, case_dict, law_context, cfg):
    """统一处理官医验伤所 / 刑房鉴验室 / 海关货栈 / 报馆印务局 / 苦主宅邸 / 火勘所 / 当铺行会。"""
    bp = _build_case_clues(case_dict)
    td = bp["template_data"]
    expert = expert_for_case(case_dict, law_context)
    speaker = {"name": expert["name"], "role_zh": expert["role_zh"],
               "persona": expert["persona"], "speech_style": expert["speech_style"]}
    items, notes, facts, points, local = [], [], [], [], []
    sid = req.get("target_id") or ""
    s = _find_suspect(case_dict, sid) if sid else None

    if aid == "med_wound_exam":
        st["specialist_done"] = True
        import crime_health as CH
        h_root = st.setdefault("health", {})
        h_root["victim_inspected"] = True
        wound_detail = CH.health_forensic_summary(h_root.get("victim"))
        wound_part = f"；验明伤处：{wound_detail}" if wound_detail else ""
        txt = f"保辜验伤单载明：伤者创痕系「{bp['cul_tool_str']}」类器具所致，受伤时段在{bp['time']}前后，施力偏向{bp['cul_job']}行当{wound_part}"
        items.append(_new_evidence(st, "means", "保辜验伤单", txt, 2, tag="autopsy_report", reliability=90,
                                   refute_tags=["autopsy_report", "tool_binding", "lie_timeline"]))
        facts.append(txt)
        notes.append("官医验明伤势轻重并定出保辜期限与受伤时辰（已解锁伤者健康伤痕图谱）。")
        local = [f"验明白了：并非致命创伤，乃「{bp['cul_tool_str']}」所致，时辰落在{bp['time']}前后{wound_part}，保辜限期已登记。"]
    elif aid == "med_apothecary_trace":
        txt = f"药铺掌柜回忆：案发后确有一名{bp['cul_desc_brief']}的人急购金疮跌打伤药，似带搏斗擦伤"
        items.append(_new_evidence(st, "identity", "药铺伤药购药线索单", txt, 2, tag="witness_account",
                                   reliability=84, refute_tags=["witness_account", "lie_timeline"]))
        notes.append(f"药铺查访锁定可疑伤药买家特征：{bp['cul_desc_brief']}。")
        facts.append(txt)
        points.append(f"点明急购伤药者「{bp['cul_desc_brief']}」特征")
        local = [f"老爷，掌柜记着呢，案发后刚亮天就来了个{bp['cul_desc_brief']}的人买跌打药，神色慌慌张张的！"]
    elif aid == "med_weapon_fit":
        if not s:
            return None, "请选择要比对致伤器具的嫌疑人"
        is_cul = st["suspects_state"][sid]["_truth"]["truth_mode"] == "lying"
        tname = "、".join(str(t) for t in (s.get("tool_items") or [])[:2]) or "随身器具"
        if is_cul:
            txt = f"{s.get('name')}惯用「{tname}」的形状棱角与伤者瘀裂创痕吻合"
            items.append(_new_evidence(st, "means", f"{s.get('name')}致伤器物比对单", txt, 2,
                                       subject_id=sid, tag="tool_binding", reliability=88, refute_tags=["tool_binding"]))
            notes.append(f"致伤器物比对命中：{s.get('name')}的「{tname}」与伤痕相合。")
            local = [f"这「{tname}」的棱角和伤者创痕严丝合缝！"]
        else:
            st["suspects_state"][sid]["tool_mismatch"] += 1
            txt = f"{s.get('name')}惯用「{tname}」与伤者创痕尺寸力道均不相合"
            items.append(_new_evidence(st, "identity", f"{s.get('name')}器物不符验单", txt, 1,
                                       subject_id=sid, tag="tool_mismatch", reliability=84, kind="alibi_hint"))
            notes.append(f"器物不符：{s.get('name')}可作排除参考。")
            local = [f"不对号，这「{tname}」留不下那样的伤。"]
        facts.append(txt)
        points.append(txt)
    elif aid == "med_affidavit":
        st["sealed_autopsy"] = True
        for e0 in st.get("evidence_list") or []:
            if e0.get("axis") == "means":
                e0["sealed"] = True
        notes.append("官医出具验伤结状并火漆押签，强化堂上背书。")
        local = ["结状盖好医署大印了，堂上随时传我作证。"]
    elif aid == "doc_inspect_flaw":
        st["specialist_done"] = True
        flaw = td.get("forgery_flaw") or "纸墨印泥新旧不匀、笔画与官版有异"
        txt = f"涉案文书查验：{td.get('document_kind') or bp['crime_zh']}存在明显破绽——{flaw}"
        items.append(_new_evidence(st, "means", "涉案文书破绽勘验单", txt, 2, tag="paper_mismatch",
                                   reliability=90, refute_tags=["paper_mismatch", "lie_timeline"]))
        notes.append(f"鉴验涉案文书发现关键瑕疵（0 AP）：{flaw}。")
        local = [f"一眼就能瞧出猫腻：{flaw}，不是寻常笔误，必是熟稔此道之人所为。"]
    elif aid == "doc_handwriting":
        if s:
            lit = s.get("literacy_tier") or "粗通文字"
            is_cul = st["suspects_state"][sid]["_truth"]["truth_mode"] == "lying"
            if is_cul:
                txt = f"笔迹与识字档核对：{s.get('name')}识字程度「{lit}」，行笔习惯与涉案文书破绽高度吻合"
                items.append(_new_evidence(st, "means", f"{s.get('name')}笔迹吻合核单", txt, 2,
                                           subject_id=sid, tag="paper_mismatch", reliability=90,
                                           refute_tags=["paper_mismatch", "tool_binding", "lie_timeline"]))
                notes.append(f"笔迹比对命中：{s.get('name')}（{lit}）与造假文书吻合！")
            else:
                txt = f"笔迹与识字档核对：{s.get('name')}识字程度「{lit}」，书写特征与涉案文书迥异，可大幅排除造假嫌疑"
                items.append(_new_evidence(st, "identity", f"{s.get('name')}笔迹不符核单", txt, 2,
                                           subject_id=sid, tag="registry_clean", reliability=88, kind="alibi_hint"))
                notes.append(f"笔迹排除：{s.get('name')}（{lit}）与涉案文书不符。")
            local = [txt]
        else:
            txt = f"笔迹与识字档筛选：涉案文书出自识字程度约「{bp['cul_lit']}」的{bp['cul_job']}一路人手笔"
            items.append(_new_evidence(st, "identity", "文书笔迹识字筛选单", txt, 2, tag="paper_mismatch",
                                       reliability=86, refute_tags=["paper_mismatch"]))
            notes.append(f"笔迹筛选缩小范围：指向识字「{bp['cul_lit']}」的{bp['cul_job']}。")
            local = [txt]
    elif aid == "doc_money_trail":
        mt = td.get("money_trail") or f"涉及「{bp['cul_good'] or bp['cul_ev']}」的款项流向异常"
        txt = f"票号钱庄核账：{mt}；经手往来偏向{bp['cul_job']}行当（{bp['cul_cult'] or '本地'}口音）"
        items.append(_new_evidence(st, "motive", "票号钱庄异常流水单", txt, 2, tag="ledger_anomaly",
                                   reliability=88, refute_tags=["ledger_anomaly", "lie_timeline"]))
        notes.append("票号核账查出资金异常流向，已解锁「顺藤追查最终受益人」。")
        facts.append(txt)
        points.append("讲明资金异常去向与经手行当特征")
        local = [f"查到了！这笔银钱兜了个圈子，经手的就是{bp['cul_job']}这一路人，底账我都拓下来了！"]
    elif aid == "doc_registry_cross":
        return _act_archive("arc_registry", st, req, case_dict, law_context, cfg)
    elif aid == "emg_trace_beneficiary":
        st["beneficiary_traced"] = True
        txt = f"跨过中间假名账页，查明真正最终收款得利之人正是{bp['culprit_name']}（{bp['cul_job']}），账据环环相扣"
        items.append(_new_evidence(st, "motive", f"最终受益人铁证（{bp['culprit_name']}）", txt, 3,
                                   subject_id=bp["culprit_id"], tag="ledger_anomaly", sealed=True, reliability=95,
                                   refute_tags=["ledger_anomaly", "lie_timeline", "hidden_stash"]))
        notes.append(f"顺藤追查成功！最终受益人锁定为{bp['culprit_name']}（3 级硬证）！")
        local = [f"水落石出了！绕了三道假账，最后收银子的正是{bp['culprit_name']}！"]
    elif aid == "port_manifest":
        st["specialist_done"] = True
        cargo = td.get("cargo_kind") or bp["cul_good"] or "违禁货"
        diff = td.get("manifest_diff") or "实装数量与税册报关明显不符"
        txt = f"货单税册核对：涉案「{cargo}」出现差额（{diff}），经手行当指向{bp['cul_job']}"
        items.append(_new_evidence(st, "motive", "货单税册差额核单", txt, 2, tag="ledger_anomaly",
                                   reliability=90, refute_tags=["ledger_anomaly", "lie_timeline"]))
        notes.append(f"货单税册查出「{cargo}」报关差额。")
        local = [txt]
    elif aid == "port_gate_log":
        if s:
            is_cul = st["suspects_state"][sid]["_truth"]["truth_mode"] == "lying"
            if is_cul:
                txt = f"关卡出入簿查明：{s.get('name')}在案发{bp['time']}前后确有出入{bp['scene']}关卡记录"
                items.append(_new_evidence(st, "time", f"{s.get('name')}关卡异常记录", txt, 2,
                                           subject_id=sid, tag="station_pass_conflict", reliability=90,
                                           refute_tags=["station_pass_conflict", "lie_timeline", "timeline_conflict"]))
            else:
                st["suspects_state"][sid]["alibi_verified"] = True
                txt = f"关卡出入簿查明：{s.get('name')}案发当日并未出入涉案关卡，可资排除"
                items.append(_new_evidence(st, "identity", f"{s.get('name')}关卡清白单", txt, 2,
                                           subject_id=sid, tag="alibi_verified", reliability=88, kind="alibi_verified"))
            notes.append(txt)
            local = [txt]
        else:
            txt = f"关卡出入簿载明：案发{bp['time']}前后有一名{bp['cul_desc_brief']}者夹带「{td.get('cargo_kind') or bp['cul_ev']}」过卡"
            items.append(_new_evidence(st, "time", "关卡可疑出入记录", txt, 2, tag="station_pass_conflict",
                                       reliability=85, refute_tags=["station_pass_conflict", "lie_timeline"]))
            notes.append(txt)
            local = [txt]
    elif aid == "port_cargo_trace":
        txt = f"货栈酒馆打听得知：近来急着低价出手「{td.get('cargo_kind') or bp['cul_ev']}」的正是{bp['cul_desc_brief']}之人"
        items.append(_new_evidence(st, "network", "货栈私货流向密记", txt, 2, tag="network_trace",
                                   reliability=84, refute_tags=["network_trace", "lie_timeline"]))
        notes.append("货栈查访锁定私货脱手者特征。")
        facts.append(txt)
        points.append(txt)
        local = [f"栈房伙计漏了底：急着脱手这批货的，正是{bp['cul_desc_brief']}那一路人！"]
    elif aid == "port_intercept":
        if not s:
            return None, "请选择要拦截的目标嫌疑人"
        is_cul = st["suspects_state"][sid]["_truth"]["truth_mode"] == "lying"
        st["suspects_state"][sid]["alert"] = clamp(st["suspects_state"][sid]["alert"] + 16)
        if is_cul:
            txt = f"关卡巡船拦截立功：人赃并获截住{s.get('name')}转移涉案货包，与税册差额吻合"
            items.append(_new_evidence(st, "means", f"{s.get('name')}关卡截获赃物", txt, 3,
                                       subject_id=sid, tag="hidden_stash", reliability=94, sealed=True,
                                       refute_tags=["hidden_stash", "lie_timeline", "tool_binding"]))
            notes.append(f"拦截命中！对{s.get('name')}人赃并获（3 级硬证）！")
        else:
            txt = f"拦截查验{s.get('name')}行李均为正当营生物件，未见违禁私货"
            items.append(_new_evidence(st, "identity", f"{s.get('name')}关卡放行记录", txt, 1,
                                       subject_id=sid, tag="registry_clean", reliability=84, kind="alibi_hint"))
            notes.append(f"拦截扑空：{s.get('name')}未携违禁品。")
        facts.append(txt)
        points.append(txt)
        local = [txt]
    elif aid == "pol_print_trace":
        st["specialist_done"] = True
        lk = td.get("leaflet_kind") or "匿名传单揭帖"
        txt = f"印刷所查验：「{lk}」所用纸墨与{bp['cul_job']}圈子常买货源同款，指向{bp['cul_cult'] or '本地'}籍人手笔"
        items.append(_new_evidence(st, "means", "印刷所纸墨来源单", txt, 2, tag="tip_origin",
                                   reliability=88, refute_tags=["tip_origin", "network_trace", "lie_timeline"]))
        notes.append(txt)
        local = [txt]
    elif aid == "pol_pamphlet_style":
        if s:
            lit = s.get("literacy_tier") or "粗通文字"
            is_cul = st["suspects_state"][sid]["_truth"]["truth_mode"] == "lying"
            if is_cul:
                txt = f"措辞比对：{s.get('name')}（{lit}）惯用字眼与涉案文稿高度相合"
                items.append(_new_evidence(st, "identity", f"{s.get('name')}文风吻合单", txt, 2,
                                           subject_id=sid, tag="paper_mismatch", reliability=88, refute_tags=["paper_mismatch", "lie_timeline"]))
            else:
                txt = f"措辞比对：{s.get('name')}（{lit}）不具备涉案文稿的书写习惯，可作排除参考"
                items.append(_new_evidence(st, "identity", f"{s.get('name')}文风不符单", txt, 1,
                                           subject_id=sid, tag="registry_clean", reliability=85, kind="alibi_hint"))
            notes.append(txt)
            local = [txt]
        else:
            txt = f"措辞筛选：涉案文稿出自识字约「{bp['cul_lit']}」的{bp['cul_job']}人士"
            items.append(_new_evidence(st, "identity", "传单措辞筛选单", txt, 2, tag="paper_mismatch",
                                       reliability=84, refute_tags=["paper_mismatch"]))
            notes.append(txt)
            local = [txt]
    elif aid == "pol_question_cell":
        txt = f"线人暗报：此番行动牵头联络的是个{bp['cul_desc_brief']}的人，近来常在{bp['scene']}外接头"
        items.append(_new_evidence(st, "network", "会党线人暗谈记", txt, 2, tag="network_trace",
                                   reliability=85, refute_tags=["network_trace", "lie_timeline"]))
        notes.append("约谈报人与线人取得关键串联线索。")
        facts.append(txt)
        points.append(txt)
        local = [f"压低声跟您透个底：牵头那人正是{bp['cul_desc_brief']}，前两天还在{bp['scene']}边露过面！"]
    elif aid == "pol_seal_press":
        return _act_archive("arc_seal_print", st, req, case_dict, law_context, cfg)
    elif aid == "ran_letter_exam":
        st["ransom_letter_checked"] = True
        st["specialist_done"] = True
        drop = td.get("drop_point") or "城郊旧庙"
        txt = f"勒索信细检：纸墨带有「{bp['cul_good'] or bp['cul_ev']}」行当气味，字迹近「{bp['cul_lit']}」，约定交接处为「{drop}」"
        items.append(_new_evidence(st, "means", "勒索信纸墨检验单", txt, 2, tag="paper_mismatch",
                                   reliability=90, refute_tags=["paper_mismatch", "lie_timeline"]))
        notes.append("查验勒索信完毕（0 AP），已解锁「突袭藏匿点救人质」！")
        local = [txt]
    elif aid == "ran_protect_family":
        for w in st.get("witnesses") or []:
            w["fear"] = clamp(w["fear"] - 25)
            w["cooperate"] = clamp(w["cooperate"] + 18)
        notes.append("已护卫苦主家属并稳住联络线，全案证人恐惧大幅下降。")
        local = ["差役已把府邸前后门守死，联络渠道稳妥无虞。"]
    elif aid == "ran_stakeout_drop":
        st["ransom_stakeout_done"] = True
        drop = td.get("drop_point") or "交接处"
        txt = f"布控{drop}观察到前来踩点的可疑人影：{bp['cul_desc_brief']}，已摸清其撤往藏匿点的方向"
        items.append(_new_evidence(st, "time", "交接点布控目击单", txt, 2, tag="witness_account",
                                   reliability=88, refute_tags=["witness_account", "lie_timeline"]))
        notes.append("布控交接点得手，已解锁「突袭藏匿点救人质」！")
        facts.append(txt)
        points.append(txt)
        local = [f"盯住了！来踩点的是个{bp['cul_desc_brief']}的人，往藏匿点去了！"]
    elif aid == "ran_raid_hideout":
        st["hostage_rescued"] = True
        st["gentry_initial_mod"] = int(st.get("gentry_initial_mod") or 0) + 10
        txt = f"突袭藏匿点成功解救人质！当场起获与{bp['culprit_name']}（{bp['cul_job']}）直接关联的 3 级铁证"
        items.append(_new_evidence(st, "means", "藏匿点解救人质铁证", txt, 3,
                                   subject_id=bp["culprit_id"], tag="hostage_rescued", sealed=True, reliability=96,
                                   refute_tags=["hostage_rescued", "hidden_stash", "lie_timeline"]))
        notes.append("人质平安获救！士绅观感大幅提升，获 3 级现场铁证！")
        facts.append(txt)
        points.append("绘声绘色禀报人质获救与起获铁证经过")
        local = ["喜报大人！人质平安救出，毫发无伤，看守窝点遗留的铁证全封存带回了！"]
    elif aid == "fire_origin_exam":
        st["specialist_done"] = True
        st["trick_broken"] = True
        txt = f"火勘确认起火点有多处助燃泼洒痕，确系人为纵火掩迹；手法贴合「{bp['cul_tool_str']}」类行当"
        items.append(_new_evidence(st, "means", "营造火勘起火点格目", txt, 2, tag="trick_broken",
                                   reliability=90, refute_tags=["trick_broken", "tool_binding", "lie_timeline"]))
        notes.append("起火点勘验完成，戳破伪装失火并取得 2 级物证。")
        local = [txt]
    elif aid == "fire_oil_shop":
        txt = f"油烛铺掌柜指认：火起前一两日有个{bp['cul_desc_brief']}的人急购大宗火油引物"
        items.append(_new_evidence(st, "motive", "油烛铺火油采购线索", txt, 2, tag="witness_account",
                                   reliability=85, refute_tags=["witness_account", "lie_timeline"]))
        notes.append(txt)
        facts.append(txt)
        points.append(txt)
        local = [f"油烛铺查清了！买火油的正是{bp['cul_desc_brief']}那一路人！"]
    elif aid == "fire_wind_timeline":
        txt = f"依当夜风向与焦痕测算，真实点火时辰在{bp['time']}前后，足以戳穿纵火者时间说辞"
        items.append(_new_evidence(st, "time", "火路风向时辰推算单", txt, 2, tag="time_window",
                                   reliability=88, refute_tags=["time_window", "lie_timeline", "timeline_conflict"]))
        notes.append(txt)
        local = [txt]
    elif aid == "pawn_ledger_check":
        st["specialist_done"] = True
        if s:
            is_cul = st["suspects_state"][sid]["_truth"]["truth_mode"] == "lying"
            if is_cul:
                txt = f"典当底簿记明：{s.get('name')}于案发后次日典当过与失物相合的「{bp['cul_ev']}」"
                items.append(_new_evidence(st, "motive", f"{s.get('name')}典当销赃底单", txt, 3,
                                           subject_id=sid, tag="hidden_stash", reliability=92,
                                           refute_tags=["hidden_stash", "lie_timeline"]))
            else:
                txt = f"典当底簿核明：{s.get('name')}近日仅当过自家旧衣日用，与失物特征无涉"
                items.append(_new_evidence(st, "identity", f"{s.get('name')}当簿清白单", txt, 1,
                                           subject_id=sid, tag="registry_clean", reliability=86, kind="alibi_hint"))
            notes.append(txt)
            local = [txt]
        else:
            txt = f"典当底簿查明：失窃物「{td.get('loot_desc') or bp['cul_ev']}」近日经一名{bp['cul_desc_brief']}之手转当"
            items.append(_new_evidence(st, "motive", "典当行会销赃底单", txt, 2, tag="ledger_anomaly",
                                       reliability=87, refute_tags=["ledger_anomaly", "lie_timeline"]))
            notes.append(txt)
            local = [txt]
    elif aid == "pawn_fence_talk":
        txt = f"当铺行东私语：来询价压货的是个{bp['cul_desc_brief']}的人，口音带{bp['cul_cult'] or '本地'}腔"
        items.append(_new_evidence(st, "network", "行东销赃口风记", txt, 2, tag="network_trace",
                                   reliability=84, refute_tags=["network_trace", "lie_timeline"]))
        notes.append(txt)
        facts.append(txt)
        points.append(txt)
        local = [f"老行东压低声说，急着脱手赃物的是个{bp['cul_desc_brief']}的人！"]
    elif aid == "pawn_watch_check":
        txt = f"夜巡更夫回忆：案发{bp['time']}那更，曾见{bp['cul_desc_brief']}的人影夹着包袱从{bp['scene']}闪出"
        items.append(_new_evidence(st, "time", "更夫夜巡目击记", txt, 2, tag="witness_account",
                                   reliability=86, refute_tags=["witness_account", "lie_timeline", "timeline_conflict"]))
        notes.append(txt)
        facts.append(txt)
        points.append(txt)
        local = [txt]
    else:
        return None, f"未知专业房行动：{aid}"
    res = _pack_result(st, req, aid, items, notes, facts, points, local, speaker)
    res["line_count"] = max(1, min(2, len(local)))
    return st, res


def _act_evidence(aid, st, req, case_dict, law_context, cfg):
    bp = _build_case_clues(case_dict)
    items, notes, facts, points, local = [], [], [], [], []
    speaker = {"name": "库房书办老钱", "role_zh": "证物签押库房书办", "persona": "办事谨慎、怕担干系的老书办", "speech_style": "一口公事公办的库房腔，报编号清楚"}

    if aid == "ev_lab_chain":
        e1 = _find_ev(st, req.get("evidence_id") or "")
        e2 = _find_ev(st, req.get("evidence_id2") or "")
        if not e1 or not e2 or e1["eid"] == e2["eid"]:
            return None, "请先在下方选择两件不同的证物再进行印证合卷"
        pair = (e1, e2)
        oral = next((x for x in pair if x.get("tag") == "oral_statement" and x.get("subject_id")), None)
        other = next((x for x in pair if x is not oral), None) if oral else None

        # 分支 1：戳谎矛盾卷（真凶口供 + 反驳该口供的证物）
        if oral and other:
            osid = oral["subject_id"]
            osst = st["suspects_state"].get(osid) or {}
            otr = osst.get("_truth") or {}
            is_cul_oral = otr.get("truth_mode") == "lying"
            otags = set(other.get("refute_tags") or [])
            refutes_cul = is_cul_oral and (
                other.get("subject_id") in ("", osid)
                and (bool(otags & set(oral.get("refute_tags") or []))
                     or other.get("tag") in ("timeline_conflict", "station_pass_conflict", "barracks_night_log", "hidden_stash", "confessed_stash", "tool_binding", "ledger_anomaly", "paper_mismatch", "witness_account", "autopsy_report", "time_window", "network_trace", "telegraph_check", "bank_trail"))
                and other.get("tag") not in EXCLUSION_TAGS
            )
            if refutes_cul:
                oname = _suspect_name(case_dict, osid)
                osst["contra"] = int(osst.get("contra") or 0) + 1
                osst["guard"] = clamp(osst["guard"] - 15)
                for stm in osst.get("statements") or []:
                    if stm.get("topic") == "行踪":
                        stm["exposed"] = True
                e_out = _new_evidence(
                    st, "time", f"戳穿{oname}铁口矛盾卷",
                    f"经库房印证：「{oral['label']}」与「{other['label']}」直接抵触，证实{oname}供词有假（矛盾 +1）",
                    3, subject_id=osid, tag="contradiction_chain", reliability=94,
                    sealed=bool(e1.get("sealed") and e2.get("sealed")),
                    refute_tags=["lie_timeline", "contradiction_chain"],
                )
                items.append(e_out)
                notes.append(f"印证成功！合成 3 级「{e_out['label']}」，{oname}已暴露矛盾（共 {osst['contra']} 处）！")
                local = [f"老爷高明！这两件一比，{oname}口供里的假话当场露馅了，已订成 3 级矛盾铁卷！"]
                return st, _pack_result(st, req, aid, items, notes, facts, points, local, speaker)

            # 分支 2：不在场互证卷（清白嫌疑人口供 + 同对象佐证）
            if (not is_cul_oral) and other.get("subject_id") == osid and (
                other.get("kind") in ("alibi_hint", "alibi_verified")
                or other.get("tag") in ("alibi_hint", "alibi_lead", "alibi_verified", "registry_clean", "tool_mismatch")
            ):
                oname = _suspect_name(case_dict, osid)
                osst["alibi_verified"] = True
                e_out = _new_evidence(
                    st, "identity", f"{oname}不在场互证卷",
                    f"经库房核对：「{oral['label']}」与「{other['label']}」地点、时辰、人证严丝合缝，足以排除{oname}嫌疑",
                    2, subject_id=osid, tag="alibi_verified", kind="alibi_verified", reliability=94,
                    sealed=True, refute_tags=[],
                )
                items.append(e_out)
                notes.append(f"互证成功！{oname}的不在场证明已完全坐实排除！")
                local = [f"这两件对得丝丝入扣，{oname}当时确实不在现场，已立排除互证卷。"]
                return st, _pack_result(st, req, aid, items, notes, facts, points, local, speaker)

        # 分支 3：实证锁定链（现场/专业/目击特征 + 真凶非口供专项硬证）
        cul_id = bp["culprit_id"]
        spec_cul = next((x for x in pair if x.get("subject_id") == cul_id and x.get("tag") not in NON_LOCK_TAGS), None)
        gen_ev = next((x for x in pair if x is not spec_cul), None) if spec_cul else None
        if spec_cul and gen_ev and gen_ev.get("subject_id") in ("", cul_id) and gen_ev.get("tag") not in EXCLUSION_TAGS:
            cname = bp["culprit_name"]
            e_out = _new_evidence(
                st, "means", f"指向{cname}实证锁定链",
                f"库房将「{gen_ev['label']}」与「{spec_cul['label']}」串联成链：特征、时辰与涉案人彼此咬合，形成 3 级实证",
                3, subject_id=cul_id, tag="evidence_chain", reliability=94,
                sealed=bool(e1.get("sealed") and e2.get("sealed")),
                refute_tags=["evidence_chain", "lie_timeline", "tool_binding"],
            )
            items.append(e_out)
            notes.append(f"合卷成功！合成 3 级「{e_out['label']}」，证据链直指{cname}！")
            local = [f"老爷，这两样东西彼此咬合紧实，合订成 3 级实证锁定链，堂上分量极重！"]
            return st, _pack_result(st, req, aid, items, notes, facts, points, local, speaker)

        # 分支 4：不相干组合 → 退回 AP，不产假合卷！
        reason = f"「{e1['label']}」与「{e2['label']}」暂未构成戳谎矛盾、不在场互证或同向锁定链，库房未立合卷，已退还行动点。"
        notes.append(reason)
        local = [f"回老爷，这两件东西各说各话，硬凑会出冤案，小的没敢合卷，行动点原数退回您。"]
        res = _pack_result(st, req, aid, [], notes, facts, points, local, speaker, eids_override=[])
        res["_refund_ap"] = True
        return st, res

    if aid == "ev_handwriting":
        trk = bp["trick_key"]
        e0 = _pick_evidence_arg(st, req)
        tag = "paper_mismatch" if trk in ("forge_papers", "frame_report") else "handwriting_match"
        target_lbl = e0["label"] if e0 else "卷内留存的字纸"
        e = _new_evidence(st, "identity" if tag == "paper_mismatch" else "means", "笔迹纸墨核验单",
                          f"比对「{target_lbl}」的纸墨产地、印章刀工与行笔习惯" + ("，查出补笔添字与仿刻印痕" if tag == "paper_mismatch" else "，未见整页仿写"),
                          2, tag=tag, reliability=88, refute_tags=["lie_timeline", "paper_mismatch"] if tag == "paper_mismatch" else [])
        if e0:
            e0["sealed"] = True
        items.append(e)
        notes.append("完成笔迹、印鉴与纸墨刀工比对，核验单已归档。")
        local = ["回老爷，纸墨和印章刀工都比对过了，核验单子已押好字放进卷里。"]
    elif aid == "ev_guard_seal":
        n = 0
        for e0 in st.get("evidence_list") or []:
            if not e0.get("sealed"):
                n += 1
            e0["sealed"] = True
            if not e0.get("lawful") and e0.get("tag") != "torture_confession":
                e0["lawful"] = True
                e0["reliability"] = clamp(e0["reliability"] + 5)
        notes.append(f"库房对全部证物加封火漆、交叉押签（新封 {n} 件），防篡改保全完成。")
        local = ["回老爷，库里物件全用火漆封死了，再没人动得了手脚。"]
    elif aid == "ev_sting_swap":
        sid = req.get("target_id") or ""
        s = _find_suspect(case_dict, sid)
        if not s:
            return None, "请选择设饵的目标嫌疑人"
        sst = st["suspects_state"][sid]
        sst["alert"] = clamp(sst["alert"] + 15)
        speaker = {"name": "埋伏差役小头", "role_zh": "夜班埋伏差役", "persona": "利落机灵", "speech_style": "压低嗓门回禀"}
        if sst["_truth"]["truth_mode"] == "lying":
            e = _new_evidence(st, "motive", f"{s.get('name')}转移赃物夜查记",
                              f"差役放话收赃，当夜截住{s.get('name')}往{sst['_truth']['actual_spot']}转移的包袱，验出涉案物什",
                              2, subject_id=sid, tag="hidden_stash", lawful=True, reliability=88,
                              refute_tags=["lie_timeline", "hidden_stash"])
            items.append(e)
            notes.append("设饵夜查奏效：截获转移包袱，搜出涉案物件。")
            facts.append(e["fact_text"])
            points.append("描述夜里埋伏截包袱的情形")
            local = ["老爷，鱼咬钩了！半夜里真有人摸黑搬箱子，当场拦个正着！"]
        else:
            notes.append("设饵守了一夜，目标照常歇业关门，未见异常举动。")
            facts.append("放风后那人早早关门睡觉，没见异常")
            points.append("禀报扑空经过")
            local = ["老爷，守到三更天，那人早早就睡下了，巷里啥动静没有。"]
    else:
        return None, "未知证物房行动"
    res = _pack_result(st, req, aid, items, notes, facts, points, local, speaker)
    res["line_count"] = max(1, min(2, len(res["local_replies"])))
    return st, res


def _act_teahouse(aid, st, req, case_dict, law_context, cfg):
    bp = _build_case_clues(case_dict)
    items, notes, facts, points, local = [], [], [], [], []
    ft = str(req.get("free_text") or "")

    if aid == "tea_witness_talk":
        w = _find_witness(st, req.get("target_id") or "")
        if not w:
            return None, "暂无可寻访证人"
        w["cooperate"] = clamp(w["cooperate"] + 20)
        w["fear"] = clamp(w["fear"] - 14)
        speaker = {"name": w["name"], "role_zh": short_role_zh(w, default="街坊"),
                   "persona": w["persona"], "speech_style": w["speech_style"]}
        rep_key = f"tea_witness_talk|{w['id']}"
        repeat = rep_key in st["_used_repeat_keys"]
        st["_used_repeat_keys"].append(rep_key)

        # 检查玩家是否在提问中点名了某个嫌疑人，注入精准关系事实
        mentioned_note = ""
        for sx in ((case_dict.get("people") or {}).get("suspects") or []):
            sname = sx.get("name") or ""
            if sname and sname in ft:
                if sx.get("id") == w.get("clears_sid"):
                    mentioned_note = f"玩家问到{sname}，你确认案发{bp['time']}他确实就在你这儿（{w.get('spot')}）！"
                elif sx.get("id") == w.get("refutes_culprit_sid"):
                    mentioned_note = f"玩家问到{sname}，你当场戳穿：那晚{bp['time']}我守在{w.get('spot')}，根本没见过{sname}半个人影！"
                else:
                    mentioned_note = f"玩家问到{sname}，你如实说案发那会儿他没来过{w.get('spot')}，倒是记得别人。"
                break

        if w["fear"] < 62 and not repeat:
            if w.get("clears_sid"):
                csid = w["clears_sid"]
                cname = w.get("clears_name") or _suspect_name(case_dict, csid)
                st["suspects_state"][csid]["alibi_hint_given"] = True
                e = _new_evidence(st, "identity", f"{w['name']}证实{cname}行踪", w["base_fact"], 2,
                                  subject_id=csid, tag="alibi_hint", reliability=88, kind="alibi_hint")
                notes.append(f"证人{w['role_zh']}{w['name']}亲口证实{cname}案发时段就在{w.get('spot')}（可去证物房与口供合成排除互证卷）。")
            elif w.get("refutes_culprit_sid"):
                csid = w["refutes_culprit_sid"]
                cname = w.get("refutes_culprit_name") or _suspect_name(case_dict, csid)
                if csid in st["suspects_state"]:
                    st["suspects_state"][csid]["alibi_refuted"] = True
                    st["suspects_state"][csid]["contra"] = int(st["suspects_state"][csid].get("contra") or 0) + 1
                e = _new_evidence(st, "time", f"{w['name']}戳穿{cname}谎言", w["base_fact"], 2,
                                  subject_id=csid, tag="timeline_conflict", reliability=92,
                                  refute_tags=["lie_timeline", "timeline_conflict"])
                notes.append(f"重大突破！{w['role_zh']}{w['name']}明确否认当晚见过{cname}，直接戳穿其不在场谎言！")
            else:
                e = _new_evidence(st, "time" if w["is_primary"] else "means",
                                  f"{w['name']}目击笔录", w["base_fact"], 2 if w["is_primary"] else 1,
                                  tag="witness_account", reliability=86 if w["is_primary"] else 78,
                                  refute_tags=["witness_account", "lie_timeline", "timeline_conflict"])
                notes.append(f"证人{w['name']}喝过茶定了神，讲出具体目击特征并记入笔录。")
            items.append(e)
            facts.append(w["base_fact"])
            if mentioned_note:
                facts.append(mentioned_note)
            points.append("把亲眼听见看见的具体人名、地点与特征如实讲出来")
            local = [f"（捧着茶碗）老爷，我把那晚的事照直说了：{w['base_fact']}！"]
        elif repeat:
            notes.append(f"{w['name']}重申了先前的见闻。")
            facts.append(w["base_fact"])
            if mentioned_note:
                facts.append(mentioned_note)
            points.append("重申已知见闻并正面回应玩家点名问的人")
            local = [mentioned_note or f"老爷，我前头说的就是实情：{w['base_fact']}。"]
        else:
            notes.append(f"证人{w['name']}心里太害怕（恐惧 {w['fear']}），可等「护送受惊证人录密供」浮现后处理。")
            facts.append("证人怕报复，只敢说街面风传")
            points.append("压低嗓门含糊敷衍，盼官府先护着自己")
            local = ["（四下张望）外头有人盯着呢，老爷先护着小人些，小人才敢全说……"]
        res = _pack_result(st, req, aid, items, notes, facts, points, local, speaker)
        res["line_count"] = 1 if w["fear"] >= 62 else 2
        res["target_id"] = w["id"]
        res["speaker_name"] = w["name"]
        return st, res

    speaker = {"name": "南街更夫老耿", "role_zh": "老更夫兼消息通", "persona": "记性极好、认死理", "speech_style": "更次背得滚瓜烂熟"}
    if aid == "tea_verify_alibi":
        sid = req.get("target_id") or ""
        s = _find_suspect(case_dict, sid)
        if not s:
            return None, "请选择要核查行踪的嫌疑人"
        sst = st["suspects_state"][sid]
        tr = sst["_truth"]
        if tr["truth_mode"] == "lying":
            e = _new_evidence(st, "time", f"核查{s.get('name')}行踪更次证",
                              f"铺户与{tr['alibi_witness_role']}{tr['alibi_witness_name']}对簿：{s.get('name')}报称身在该处，实则当夜根本没去过！",
                              2, subject_id=sid, tag="timeline_conflict", reliability=91,
                              refute_tags=["lie_timeline", "timeline_conflict"])
            sst["contra"] = int(sst.get("contra") or 0) + 1
            sst["alibi_refuted"] = True
            sst["guard"] = clamp(sst["guard"] - 12)
            items.append(e)
            notes.append(f"行踪核查戳穿{s.get('name')}的谎言（矛盾 +1）！")
            facts.append(e["fact_text"])
            points.append("明明白白指出那人先前报的去处是假的")
            local = [f"老爷，我找{tr['alibi_witness_role']}{tr['alibi_witness_name']}当面对过了，那夜根本没见着{s.get('name')}！"]
        else:
            sst["alibi_verified"] = True
            e = _new_evidence(st, "identity", f"{s.get('name')}不在场核验证",
                              f"经{tr['alibi_witness_role']}{tr['alibi_witness_name']}与更夫三方对证：{s.get('name')}案发时段确在{tr['actual_spot']}",
                              2, subject_id=sid, tag="alibi_verified", reliability=92, kind="alibi_verified")
            items.append(e)
            notes.append(f"行踪核查证实：{s.get('name')}有确凿不在场证人（已排除）。")
            facts.append(e["fact_text"])
            points.append("痛快证实那人当夜确在别处")
            local = [f"老爷放心，{tr['alibi_witness_name']}和我都对过了，{s.get('name')}那会儿就在{tr['actual_spot']}，确非他本人！"]
    elif aid == "emg_alibi_spot_check":
        sid = req.get("target_id") or ""
        s = _find_suspect(case_dict, sid)
        if not s:
            cand = next((e.get("subject_id") for e in st.get("evidence_list") or [] if e.get("tag") in ("alibi_hint", "alibi_lead") and e.get("subject_id")), "")
            s = _find_suspect(case_dict, cand)
            sid = s["id"] if s else ""
        if not s:
            return None, "请选择要复核落脚点的嫌疑人"
        sst = st["suspects_state"][sid]
        tr = sst["_truth"]
        if tr["truth_mode"] == "lying":
            sst["contra"] = int(sst.get("contra") or 0) + 1
            sst["alibi_refuted"] = True
            txt = f"直赴{tr['alibi_witness_role']}{tr['alibi_witness_name']}处当面对证：戳穿{s.get('name')}假托不在场之说"
            items.append(_new_evidence(st, "time", f"{s.get('name')}落脚点对证矛盾", txt, 3,
                                       subject_id=sid, tag="timeline_conflict", reliability=94,
                                       refute_tags=["lie_timeline", "timeline_conflict"]))
            notes.append(f"直赴对证立功！当场戳破{s.get('name')}谎言（3 级矛盾）！")
        else:
            sst["alibi_verified"] = True
            txt = f"直赴{tr['actual_spot']}与{tr['alibi_witness_role']}{tr['alibi_witness_name']}对证：确证{s.get('name')}完全不在现场"
            items.append(_new_evidence(st, "identity", f"{s.get('name')}当面对证清白", txt, 2,
                                       subject_id=sid, tag="alibi_verified", reliability=94, kind="alibi_verified"))
            notes.append(f"直赴对证坐实：{s.get('name')}已正式排除嫌疑！")
        local = [txt]
    elif aid == "emg_safe_escort":
        want_wid = str(req.get("target_id") or "").strip()
        w = next((x for x in st.get("witnesses") or [] if x.get("id") == want_wid), None) if want_wid else None
        if not w:
            w = next((x for x in st.get("witnesses") or [] if int(x.get("fear") or 0) >= 60 or x.get("assaulted")), None)
        if not w:
            return None, "当前暂无受惊证人"
        w["fear"] = 10
        w["cooperate"] = 90
        w["escorted"] = True
        import crime_health as CH
        w_h = ((st.get("health") or {}).get("witnesses") or {}).get(w["id"])
        tended_n = CH.tend_all_wounds(w_h) if w_h else 0
        tend_note = "，并延医包扎止血、疼痛明显缓解" if tended_n > 0 else ""
        txt = f"秘密护送{w['name']}至安全处所录得完整证词{tend_note}：{w['base_fact']}"
        items.append(_new_evidence(st, "time", f"{w['name']}护送密供", txt, 2,
                                   subject_id=w.get("refutes_culprit_sid") or w.get("clears_sid") or "",
                                   tag="timeline_conflict" if w.get("refutes_culprit_sid") else ("alibi_hint" if w.get("clears_sid") else "witness_account"),
                                   reliability=92, kind="alibi_hint" if w.get("clears_sid") else "clue",
                                   refute_tags=["witness_account", "lie_timeline", "timeline_conflict"] if not w.get("clears_sid") else []))
        notes.append(f"证人{w['name']}已护送安置{tend_note}，恐惧清零并录下完整密供！")
        local = [txt]
    elif aid == "tea_tip_trace":
        st["tip_origin"] = True
        is_frame = bp["trick_key"] in ("frame_report", "press_letters")
        accent = f"操{bp['cul_cult']}地口音" if bp["cul_cult"] else "口音略异"
        txt = (f"书坊伙计认出匿名揭帖出自{accent}、识字约「{bp['cul_lit']}」的{bp['cul_job']}人士手笔"
               + ("，实为栽赃嫁祸" if is_frame else f"，落纸前打听过{bp['scene']}动静"))
        items.append(_new_evidence(st, "network", "揭帖书坊纸墨来源单", txt, 2, tag="tip_origin",
                                   reliability=86, refute_tags=["tip_origin", "network_trace", "lie_timeline"]))
        notes.append(txt)
        facts.append(txt)
        points.append(txt)
        local = [txt]
    elif aid == "tea_public_rumor":
        hint_item = bp["cul_good"] or bp["cul_tool_str"]
        txt = f"放出「赃物已获」风声后，茶肆里最慌神的正是{bp['cul_job']}圈里做「{hint_item}」营生那一路人"
        items.append(_new_evidence(st, "network", "市井放风反应密记", txt, 2, tag="rumor_trace",
                                   reliability=80, refute_tags=["rumor_trace", "network_trace"]))
        st["gentry_initial_mod"] = int(st.get("gentry_initial_mod") or 0) + 2
        notes.append(txt)
        facts.append(txt)
        points.append(txt)
        local = [txt]
    elif aid == "law_baojia_muster":
        if not req.get("target_id"):
            return None, "请选择要由地保核查的嫌疑人"
        s = _find_suspect(case_dict, req["target_id"])
        if not s:
            return None, "请选择要由地保核查的嫌疑人"
        sst = st["suspects_state"][s["id"]]
        if s.get("class_key") == "upper_class":
            sst["alert"] = clamp(sst["alert"] + 15)
        is_cul = sst["_truth"]["truth_mode"] == "lying"
        txt = (f"地保乡绅联保核查：{s.get('name')}近来在乡里行迹可疑，曾打听{bp['scene']}" if is_cul
               else f"地保乡绅联保核查：{s.get('name')}素日安分守己，乡邻皆可担保")
        items.append(_new_evidence(st, "identity", f"{s.get('name')}地保联保记", txt, 2 if is_cul else 1,
                                   subject_id=s["id"], tag="network_trace" if is_cul else "registry_clean",
                                   reliability=82, kind="clue" if is_cul else "alibi_hint",
                                   refute_tags=["network_trace", "lie_timeline"] if is_cul else []))
        notes.append(txt)
        facts.append(txt)
        points.append(txt)
        local = [txt]
    elif aid == "tech_press_bounty":
        active = set((law_context or {}).get("active_laws") or [])
        if FREE_SPEECH_LAWS & active:
            st["gentry_initial_mod"] = int(st.get("gentry_initial_mod") or 0) + 4
        txt = f"登报悬赏后有热心市民投书：亲眼见{bp['cul_desc_brief']}之人在案发{bp['time']}于{bp['scene']}现身"
        items.append(_new_evidence(st, "time", "报馆悬赏征集目击单", txt, 2, tag="witness_account",
                                   reliability=88, refute_tags=["witness_account", "lie_timeline", "timeline_conflict"]))
        notes.append("登报悬赏取得高价值目击线索！")
        local = [txt]
    else:
        return None, "未知茶肆行动"
    res = _pack_result(st, req, aid, items, notes, facts, points, local, speaker)
    res["line_count"] = max(1, min(2, len(local)))
    return st, res


def _act_archive(aid, st, req, case_dict, law_context, cfg):
    bp = _build_case_clues(case_dict)
    trk = bp["trick_key"]
    items, notes, facts, points, local = [], [], [], [], []
    speaker = {"name": "户房当值书吏", "role_zh": "县衙户房书吏", "persona": "常年坐衙抄书的内行", "speech_style": "斯文小心"}
    if aid == "arc_audit_ledger":
        item_hint = bp["cul_good"] or bp["cul_job"]
        txt = f"核对户房流水底簿发现一笔与「{item_hint}」相关的银钱记录被洗改，指向{bp['cul_job']}名下异常账款"
        items.append(_new_evidence(st, "motive", "户房异常流水涂改单", txt, 2,
                                   tag="ledger_anomaly", reliability=86, refute_tags=["ledger_anomaly", "lie_timeline"]))
        st["audit_clean"] = True
        notes.append("查出户房异常涂改账目，已解锁「顺藤追查最终受益人」（若为文书案）。")
        facts.append(txt)
        points.append(txt)
        local = [txt]
    elif aid == "arc_registry":
        sid = req.get("target_id") or ""
        s = _find_suspect(case_dict, sid) if sid else None
        sname = s.get("name") if s else None
        is_cul = bool(s and st["suspects_state"][sid]["_truth"]["truth_mode"] == "lying")
        if is_cul or (not s and trk in ("alias_identity", "disguise")):
            txt = (f"调户籍契据底册查明：{sname or '涉案人'}另有旧籍别名或与事主存在旧债契纠葛"
                   + (f"，曾在{bp['place']}隐匿活动" if trk in ("alias_identity", "disguise") else ""))
            items.append(_new_evidence(st, "identity", f"{sname or '涉案人'}底册异常核单", txt, 2,
                                       subject_id=sid or "", tag="registry_identity", reliability=90,
                                       refute_tags=["registry_identity", "network_trace", "lie_timeline"]))
        elif s:
            txt = f"户籍契据底册核明：{sname}籍贯清白、历年与事主无债契纠纷（排除参考）"
            items.append(_new_evidence(st, "identity", f"{sname}户籍清白核单", txt, 1,
                                       subject_id=sid, tag="registry_clean", reliability=88, kind="alibi_hint"))
        else:
            txt = f"通查契据底册：与事主有旧契纠葛的一户系{bp['cul_job']}出身、籍属{bp['cul_cult'] or '本地'}"
            items.append(_new_evidence(st, "identity", "涉案旧契底册线索单", txt, 2,
                                       tag="registry_identity", reliability=84, refute_tags=["registry_identity"]))
        notes.append(txt)
        local = [txt]
    elif aid == "arc_bribe_clerk":
        speaker = {"name": "告老书吏秦翁", "role_zh": "退休老书吏", "persona": "眼里容不下沙子，贪杯讲义气", "speech_style": "慢条斯理讲旧规矩"}
        if trk in ("bribe_clerks", "destroy_ledger") and not st.get("archive_restored"):
            st["archive_restored"] = True
            txt = f"秦翁从夹层找回原卷残页：白纸黑字记着「{bp['cul_good'] or bp['cul_job']}」一脉的真实经手账目"
        else:
            st["audit_clean"] = True
            txt = f"秦翁核清现卷未经抽换，并从旧案存根翻出{bp['cul_job']}一路人近年与事主的银钱争讼"
        items.append(_new_evidence(st, "motive", "秦翁暗核原卷存根单", txt, 2,
                                   tag="ledger_anomaly", reliability=88, refute_tags=["ledger_anomaly", "lie_timeline"]))
        notes.append(txt)
        facts.append(txt)
        points.append(txt)
        local = [txt]
    elif aid == "arc_seal_print":
        active = set((law_context or {}).get("active_laws") or [])
        if "law_protected_speech" in active:
            st["gentry_initial_mod"] = int(st.get("gentry_initial_mod") or 0) - 8
        txt = "差役查封城南私刻铺面，起出雕版两块、仿刻木印三方与底页原物，刀法与案内文书同源"
        items.append(_new_evidence(st, "means", "查封印版与伪契原页", txt, 3,
                                   tag="sealed_blocks", reliability=92, refute_tags=["lie_timeline", "paper_mismatch"]))
        notes.append(txt)
        facts.append(txt)
        points.append(txt)
        local = [txt]
    elif aid == "ind_granary_tally":
        txt = f"核查义仓放赈花名册发现亏空记录，经手领取转卖之人特征贴合「{bp['cul_desc_brief']}」"
        items.append(_new_evidence(st, "motive", "义仓赈粮亏空核单", txt, 2,
                                   tag="ledger_anomaly", reliability=88, refute_tags=["ledger_anomaly", "lie_timeline"]))
        notes.append(txt)
        local = [txt]
    elif aid == "law_bondage_roster":
        sid = req.get("target_id") or ""
        s = _find_suspect(case_dict, sid) if sid else None
        if s and st["suspects_state"][sid]["_truth"]["truth_mode"] == "lying":
            txt = f"庄园身契路条簿查明：{s.get('name')}案发当夜无主家签押擅自离庄"
            items.append(_new_evidence(st, "time", f"{s.get('name')}路条异常单", txt, 2,
                                       subject_id=sid, tag="timeline_conflict", reliability=89,
                                       refute_tags=["timeline_conflict", "lie_timeline"]))
        elif s:
            txt = f"庄园身契路条簿核明：{s.get('name')}案发当日留庄当差，主家签押齐全"
            items.append(_new_evidence(st, "identity", f"{s.get('name')}留庄清白单", txt, 2,
                                       subject_id=sid, tag="alibi_verified", reliability=88, kind="alibi_verified"))
            st["suspects_state"][sid]["alibi_verified"] = True
        else:
            txt = f"庄园路条簿查明：案发当夜私离庄园者偏向{bp['cul_job']}出身"
            items.append(_new_evidence(st, "time", "庄园路条夜查单", txt, 2, tag="barracks_night_log",
                                       reliability=85, refute_tags=["barracks_night_log", "timeline_conflict"]))
        notes.append(txt)
        local = [txt]
    else:
        return None, "未知卷库行动"
    return st, _pack_result(st, req, aid, items, notes, facts, points, local, speaker)


def _act_barracks(aid, st, req, case_dict, law_context, cfg):
    bp = _build_case_clues(case_dict)
    items, notes, facts, points, local = [], [], [], [], []
    speaker = {"name": "巡防营书吏", "role_zh": "营伍管籍书吏", "persona": "办事爽利的行伍老卒", "speech_style": "报番号时辰响亮清楚"}
    sid = req.get("target_id") or ""
    s = _find_suspect(case_dict, sid) if sid else None

    if aid == "bar_logistics":
        if s:
            sname = s.get("name")
            is_cul = st["suspects_state"][sid]["_truth"]["truth_mode"] == "lying"
            if is_cul:
                txt = f"巡防坊门夜查簿记明：{sname}案发{bp['time']}后仓皇经过{bp['scene']}外坊门，盘查时言辞闪烁"
                items.append(_new_evidence(st, "time", f"{sname}巡防夜查异常单", txt, 2,
                                           subject_id=sid, tag="barracks_night_log", reliability=88,
                                           refute_tags=["barracks_night_log", "timeline_conflict", "lie_timeline"]))
            else:
                st["suspects_state"][sid]["alibi_verified"] = True
                txt = f"巡防坊门夜查簿查明：{sname}当夜未曾出入{bp['scene']}坊门，行踪清白"
                items.append(_new_evidence(st, "identity", f"{sname}巡防清白核查单", txt, 2,
                                           subject_id=sid, tag="alibi_verified", reliability=90, kind="alibi_verified"))
            notes.append(txt)
            local = [txt]
        else:
            txt = f"巡防坊门夜查簿载明：案发{bp['time']}前后盘查过一名{bp['cul_desc_brief']}的可疑行人"
            items.append(_new_evidence(st, "time", "巡防坊门夜查记录单", txt, 2,
                                       tag="barracks_night_log", reliability=84, refute_tags=["barracks_night_log", "timeline_conflict"]))
            notes.append(txt)
            local = [txt]
    elif aid == "bar_train_schedule":
        sname = s.get("name") if s else "涉案人"
        is_cul = bool(s and st["suspects_state"][sid]["_truth"]["truth_mode"] == "lying")
        if is_cul:
            txt = f"班次签票底联载明：{sname}回程签票与案发时段高度贴近，戳破其不在场说辞"
            items.append(_new_evidence(st, "time", f"{sname}班次签票矛盾单", txt, 2,
                                       subject_id=sid, tag="station_pass_conflict", reliability=91,
                                       refute_tags=["station_pass_conflict", "lie_timeline", "timeline_conflict"]))
        else:
            txt = f"核对班次底联：{sname}近日无异常跨城远行购票记录"
            items.append(_new_evidence(st, "time", f"{sname}班次核查单", txt, 1,
                                       subject_id=sid or "", tag="travel_check", reliability=78))
        notes.append(txt)
        local = [txt]
    elif aid == "tech_freight_waybill":
        txt = f"货运托运底单查明：案发前后有一票与「{bp['cul_ev']}」相合的货箱经由{bp['cul_job']}名义托运"
        items.append(_new_evidence(st, "means", "货运托运底单", txt, 2,
                                   tag="ledger_anomaly", reliability=88, refute_tags=["ledger_anomaly", "lie_timeline"]))
        notes.append(txt)
        local = [txt]
    elif aid == "bar_patrol_backup":
        st["escort_left"] = 3
        notes.append("巡防兵丁领命协防：后续 3 次行动证人更安心、可挡库房滋扰。")
        facts.append("拨出一队巡防兵丁随行弹压")
        points.append("大声领命")
        local = ["得令！卑职这就点十名弟兄随老爷办事！"]
    elif aid == "law_curfew_sweep":
        for w in st.get("witnesses") or []:
            w["fear"] = clamp(w["fear"] + 10)
        txt = f"宵禁封街盘查：截获{bp['culprit_name']}（{bp['cul_job']}）夜行违禁与涉案物什相合的口风记录"
        items.append(_new_evidence(st, "time", "宵禁封街盘查记录", txt, 2,
                                   subject_id=bp["culprit_id"], tag="barracks_night_log", reliability=87,
                                   refute_tags=["barracks_night_log", "lie_timeline", "timeline_conflict"]))
        notes.append("宵禁盘查直击真凶夜行迹，但民怨 +12、证人恐惧 +10。")
        local = [txt]
    elif aid == "bar_mobilize_suppression":
        if not s:
            return None, "请指定镇压搜捕目标嫌疑人"
        sst = st["suspects_state"][sid]
        is_cul = sst["_truth"]["truth_mode"] == "lying"
        sst["guard"] = clamp(sst["guard"] - 20)
        sst["alert"] = clamp(sst["alert"] + 25)
        for w in st.get("witnesses") or []:
            w["fear"] = clamp(w["fear"] + 15)
        st["gentry_initial_mod"] = int(st.get("gentry_initial_mod") or 0) - 6
        if is_cul:
            txt = f"凭暴力镇压令直搜{s.get('name')}宅院，暗柜起出涉案物什并盖营印县印"
            items.append(_new_evidence(st, "means", f"镇压搜捕{s.get('name')}物证单", txt, 2,
                                       subject_id=sid, tag="tool_binding", reliability=92,
                                       refute_tags=["tool_binding", "lie_timeline"]))
        else:
            txt = f"凭镇压令全面搜检{s.get('name')}宅院，未见直接涉案之物"
            items.append(_new_evidence(st, "motive", f"{s.get('name')}住宅强搜清单", txt, 1,
                                       subject_id=sid, tag="seized_goods", reliability=78))
        notes.append(txt)
        facts.append(txt)
        points.append(txt)
        local = [txt]
    else:
        return None, "未知军营行动"
    return st, _pack_result(st, req, aid, items, notes, facts, points, local, speaker)


def _act_guild_telegraph(aid, st, req, case_dict, law_context, cfg):
    bp = _build_case_clues(case_dict)
    items, notes, facts, points, local = [], [], [], [], []
    sid = req.get("target_id") or ""
    s = _find_suspect(case_dict, sid) if sid else None

    if aid == "law_guild_master":
        speaker = {"name": "行会会首钱爷", "role_zh": "同业行会会首", "persona": "老成持重、看重行规信誉", "speech_style": "商帮行话夹着客气"}
        if s and st["suspects_state"][sid]["_truth"]["truth_mode"] == "lying":
            txt = f"行会会首证实：{s.get('name')}近日确有异常低价周转与打听{bp['scene']}之举"
            items.append(_new_evidence(st, "motive", f"{s.get('name')}行会异动证言", txt, 2,
                                       subject_id=sid, tag="network_trace", reliability=88, refute_tags=["network_trace", "lie_timeline"]))
        elif s:
            st["suspects_state"][sid]["alibi_verified"] = True
            txt = f"行会会首作保：{s.get('name')}案发时段确在会所核账，同业数人可证"
            items.append(_new_evidence(st, "identity", f"{s.get('name')}行会作保清白单", txt, 2,
                                       subject_id=sid, tag="alibi_verified", reliability=90, kind="alibi_verified"))
        else:
            txt = f"行会会首点明：近来违规串货的正是{bp['cul_job']}这一支"
            items.append(_new_evidence(st, "network", "行会行规异常线索", txt, 2, tag="network_trace",
                                       reliability=84, refute_tags=["network_trace"]))
        notes.append(txt)
        facts.append(txt)
        points.append(txt)
        local = [txt]
    elif aid == "ind_factory_foreman":
        speaker = {"name": "工棚管事老韩", "role_zh": "工坊值班管事", "persona": "嗓门大、认工牌不认人", "speech_style": "直来直去"}
        if s and st["suspects_state"][sid]["_truth"]["truth_mode"] == "lying":
            txt = f"工牌安监簿查明：{s.get('name')}案发当班旷工未归，且领用过「{bp['cul_tool_str']}」"
            items.append(_new_evidence(st, "time", f"{s.get('name')}工牌旷工单", txt, 2,
                                       subject_id=sid, tag="barracks_night_log", reliability=90,
                                       refute_tags=["barracks_night_log", "timeline_conflict", "lie_timeline"]))
        elif s:
            st["suspects_state"][sid]["alibi_verified"] = True
            txt = f"工牌安监簿查明：{s.get('name')}当班全程在岗，工牌记录完备"
            items.append(_new_evidence(st, "identity", f"{s.get('name')}在岗工牌清白单", txt, 2,
                                       subject_id=sid, tag="alibi_verified", reliability=90, kind="alibi_verified"))
        else:
            txt = f"安监簿载明：案发前后有一名{bp['cul_job']}身份者私带器具离棚"
            items.append(_new_evidence(st, "time", "工棚器具私离记录", txt, 2, tag="barracks_night_log",
                                       reliability=85, refute_tags=["barracks_night_log"]))
        notes.append(txt)
        local = [txt]
    elif aid == "law_union_delegate":
        speaker = {"name": "工会代表林大勇", "role_zh": "工会干事", "persona": "敢言热心、护着底层弟兄", "speech_style": "爽直恳切"}
        for w in st.get("witnesses") or []:
            w["fear"] = clamp(w["fear"] - 20)
        txt = f"工会代表透底：工人弟兄们议论案发前见过{bp['cul_desc_brief']}之人往{bp['scene']}去"
        items.append(_new_evidence(st, "network", "工会代表见闻记", txt, 2, tag="witness_account",
                                   reliability=85, refute_tags=["witness_account", "lie_timeline"]))
        notes.append("约谈工会代表安抚了证人（恐惧 -20），获底层关键见闻。")
        facts.append(txt)
        points.append(txt)
        local = [txt]
    elif aid == "law_church_parish":
        speaker = {"name": "教区执事", "role_zh": "教区执事", "persona": "严谨端方，守着教堂名册", "speech_style": "温和平缓"}
        if s and st["suspects_state"][sid]["_truth"]["truth_mode"] == "lying":
            txt = f"教区礼拜与婚丧名册核明：{s.get('name')}报称到堂时刻查无签到记录，实属伪托"
            items.append(_new_evidence(st, "time", f"{s.get('name')}教区签到破绽", txt, 2,
                                       subject_id=sid, tag="timeline_conflict", reliability=90,
                                       refute_tags=["timeline_conflict", "lie_timeline"]))
        elif s:
            st["suspects_state"][sid]["alibi_verified"] = True
            txt = f"教区名册核明：{s.get('name')}当日按时到堂祈祷，执事亲见签到"
            items.append(_new_evidence(st, "identity", f"{s.get('name')}教区清白证", txt, 2,
                                       subject_id=sid, tag="alibi_verified", reliability=91, kind="alibi_verified"))
        else:
            txt = f"教区名册查出：案发前后与事主有过纠葛的教民偏向{bp['cul_job']}一脉"
            items.append(_new_evidence(st, "identity", "教区名册排查单", txt, 2, tag="registry_identity",
                                       reliability=84, refute_tags=["registry_identity"]))
        notes.append(txt)
        local = [txt]
    elif aid == "tech_telegraph_check":
        speaker = {"name": "电报房译电员", "role_zh": "跨州电报司事", "persona": "利落专业，按字数拍电", "speech_style": "简洁干脆"}
        target_sid = sid or bp["culprit_id"]
        sname = _suspect_name(case_dict, target_sid) or bp["culprit_name"]
        is_cul = bool(target_sid == bp["culprit_id"])
        if is_cul:
            txt = f"跨州加急电报复电：{sname}（{bp['cul_job']}）旧籍有前科或异地票根与自述不符，直破假名与班次诡计！"
            items.append(_new_evidence(st, "identity", f"{sname}电报协查铁证", txt, 3,
                                       subject_id=target_sid, tag="telegraph_check", sealed=True, reliability=95,
                                       refute_tags=["telegraph_check", "lie_timeline", "timeline_conflict", "registry_identity"]))
            st["trick_broken"] = True
        else:
            st["suspects_state"][target_sid]["alibi_verified"] = True
            txt = f"跨州加急电报复电：{sname}身世清白、无前科且异地行踪吻合"
            items.append(_new_evidence(st, "identity", f"{sname}电报清白复电", txt, 2,
                                       subject_id=target_sid, tag="alibi_verified", reliability=94, kind="alibi_verified"))
        notes.append(txt)
        local = [txt]
    elif aid == "tech_bank_draft":
        speaker = {"name": "票号大掌柜", "role_zh": "汇兑票号掌柜", "persona": "精明谨慎，重票据底联", "speech_style": "账目数字清清楚楚"}
        if s and st["suspects_state"][sid]["_truth"]["truth_mode"] == "lying":
            txt = f"汇兑底单铁证：{s.get('name')}案发前后有一笔大额异常兑付，与本案动机完全咬合"
            items.append(_new_evidence(st, "motive", f"{s.get('name')}异常汇票铁证", txt, 3,
                                       subject_id=sid, tag="bank_trail", reliability=93,
                                       refute_tags=["bank_trail", "ledger_anomaly", "lie_timeline"]))
        elif s:
            txt = f"汇兑底单核明：{s.get('name')}近月银钱往来悉为正当家用营生，无大额异常"
            items.append(_new_evidence(st, "identity", f"{s.get('name')}票号清白单", txt, 1,
                                       subject_id=sid, tag="registry_clean", reliability=88, kind="alibi_hint"))
        else:
            txt = f"票号查出异常大额汇兑流向，收款账户特征直指{bp['culprit_name']}（{bp['cul_job']}）"
            items.append(_new_evidence(st, "motive", "票号异常汇兑线索单", txt, 2,
                                       subject_id=bp["culprit_id"], tag="bank_trail", reliability=90,
                                       refute_tags=["bank_trail", "ledger_anomaly", "lie_timeline"]))
        notes.append(txt)
        local = [txt]
    else:
        return None, f"未知公所/电报行动：{aid}"
    res = _pack_result(st, req, aid, items, notes, facts, points, local, speaker)
    res["line_count"] = max(1, min(2, len(local)))
    return st, res


def _act_safehouse(aid, st, req, case_dict, law_context, cfg):
    bp = _build_case_clues(case_dict)
    items, notes, facts, points, local = [], [], [], [], []
    speaker = {"name": "暗桩联络人老莫", "role_zh": "密探暗桩接头人", "persona": "神出鬼没、口风极紧", "speech_style": "压低嗓门"}
    sid = req.get("target_id") or ""
    s = _find_suspect(case_dict, sid) if sid else None

    if aid == "safe_surveil":
        if not s:
            return None, "请选择要监视的嫌疑人"
        sst = st["suspects_state"][sid]
        sst["surveilled"] = 3
        log1 = f"盯梢第一日报：{s.get('name')}出门后绕道去了{sst['_truth']['actual_spot']}附近，神色警惕"
        sst["surveil_logs"].append(log1)
        notes.append(f"密探已盯梢{s.get('name')}（持续 3 次行动），已解锁「追问暗桩细节」与「夜伏街头擒赃」！")
        local = [log1]
    elif aid == "safe_ask_informant":
        if not sid:
            with_logs = [k for k, v in st["suspects_state"].items() if v.get("surveil_logs")]
            sid = with_logs[-1] if with_logs else ""
        s = _find_suspect(case_dict, sid)
        if not s or not st["suspects_state"][sid].get("surveil_logs"):
            return None, "请先对至少一名嫌疑人执行秘密监视"
        sst = st["suspects_state"][sid]
        is_cul = sst["_truth"]["truth_mode"] == "lying"
        detail = (f"二更前{s.get('name')}在{sst['_truth']['actual_spot']}与戴斗笠人接头接过油纸包" if is_cul
                  else f"连日盯梢未见{s.get('name')}与可疑人物串联，行踪如常")
        sst["surveil_logs"].append(detail)
        if is_cul:
            items.append(_new_evidence(st, "network", f"暗桩盯梢{s.get('name')}接头记", detail, 2,
                                       subject_id=sid, tag="network_trace", reliability=88, refute_tags=["network_trace", "lie_timeline"]))
        notes.append(detail)
        facts.append(detail)
        points.append(detail)
        local = [detail]
    elif aid == "emg_ambush_handoff":
        txt = f"依盯梢记录连夜布伏暗巷，当场截住{bp['culprit_name']}接头交递与「{bp['cul_ev']}」相合之物！"
        items.append(_new_evidence(st, "network", f"暗巷擒获{bp['culprit_name']}接头赃证", txt, 3,
                                   subject_id=bp["culprit_id"], tag="hidden_stash", sealed=True, reliability=95,
                                   refute_tags=["hidden_stash", "network_trace", "lie_timeline"]))
        notes.append(txt)
        local = [txt]
    elif aid == "safe_dossier":
        speaker = {"name": "密探头目", "role_zh": "内档密探头目", "persona": "城府极深，只认手谕", "speech_style": "冷淡公事腔"}
        if s and st["suspects_state"][sid]["_truth"]["truth_mode"] == "lying":
            txt = f"密探邮检黑簿摘录：{s.get('name')}案发前曾密寄书信打听{bp['scene']}与事主底细"
            items.append(_new_evidence(st, "network", f"{s.get('name')}邮检黑簿密证", txt, 2,
                                       subject_id=sid, tag="network_trace", reliability=88, refute_tags=["network_trace", "lie_timeline"]))
        elif s:
            txt = f"密探邮检黑簿核明：{s.get('name')}近月书信俱为正当家书，与本案全无牵连"
            items.append(_new_evidence(st, "identity", f"{s.get('name')}邮检清白核单", txt, 1,
                                       subject_id=sid, tag="registry_clean", reliability=86, kind="alibi_hint"))
        else:
            txt = f"邮检黑簿摘录：案发前有匿名密信出自{bp['cul_job']}圈子提及{bp['scene']}"
            items.append(_new_evidence(st, "network", "邮检黑簿涉案线索", txt, 2, tag="network_trace",
                                       reliability=85, refute_tags=["network_trace"]))
        notes.append(txt)
        facts.append(txt)
        points.append(txt)
        local = [txt]
    elif aid == "safe_informant":
        speaker = {"name": "内线小厮阿七", "role_zh": "内线耳目", "persona": "机灵胆大", "speech_style": "市井机灵腔"}
        if s and st["suspects_state"][sid]["_truth"]["truth_mode"] == "lying":
            txt = f"内线酒后听见{s.get('name')}露口风：担心官府顺着「{bp['cul_ev']}」查到自己头上"
            items.append(_new_evidence(st, "motive", f"{s.get('name')}内线酒后密报", txt, 2,
                                       subject_id=sid, tag="network_trace", reliability=87,
                                       refute_tags=["network_trace", "hidden_stash", "lie_timeline"]))
        elif s:
            txt = f"内线蹲守三日见{s.get('name')}言行坦荡，对{bp['scene']}案情一无所知（排除参考）"
            items.append(_new_evidence(st, "identity", f"{s.get('name')}内线排疑回报", txt, 1,
                                       subject_id=sid, tag="alibi_hint", reliability=84, kind="alibi_hint"))
        else:
            txt = f"内线打听得风声：动手的是个{bp['cul_desc_brief']}之人，正急着出手涉案物件"
            items.append(_new_evidence(st, "motive", "城中内线暗访密报", txt, 2, tag="network_trace",
                                       reliability=83, refute_tags=["network_trace"]))
        notes.append(txt)
        facts.append(txt)
        points.append(txt)
        local = [txt]
    elif aid == "law_extraordinary_detain":
        if not s:
            return None, "请选择要非常羁押密审的嫌疑人"
        sst = st["suspects_state"][sid]
        sst["guard"] = clamp(sst["guard"] - 25)
        st["gentry_initial_mod"] = int(st.get("gentry_initial_mod") or 0) - 10
        is_cul = sst["_truth"]["truth_mode"] == "lying"
        if is_cul:
            st["torture_stash_lead_sid"] = st.get("torture_stash_lead_sid") or sid
            txt = f"非常羁押密审击穿{s.get('name')}：招出当夜曾赴{sst['_truth']['actual_spot']}藏物"
            items.append(_new_evidence(st, "means", f"{s.get('name')}非常密审供词", txt, 2,
                                       subject_id=sid, tag="stash_lead", reliability=84, kind="lead",
                                       refute_tags=["hidden_stash", "lie_timeline"]))
        else:
            txt = f"非常羁押密审：{s.get('name')}哭诉实情在{sst['_truth']['actual_spot']}，可找{sst['_truth']['alibi_witness_role']}{sst['_truth']['alibi_witness_name']}对证"
            items.append(_new_evidence(st, "time", f"{s.get('name')}密审证人线索", txt, 2,
                                       subject_id=sid, tag="alibi_lead", reliability=82, kind="alibi_hint"))
        notes.append(txt + "（士绅观感 -10）")
        facts.append(txt)
        points.append(txt)
        local = [txt]
    else:
        return None, "未知暗桩行动"
    res = _pack_result(st, req, aid, items, notes, facts, points, local, speaker)
    res["line_count"] = max(1, min(2, len(local)))
    return st, res


_ROOM_HANDLERS = {
    "room_scene": _act_scene,
    "room_cells": _act_cells,
    "room_coroner": _act_coroner,
    "room_infirmary": _act_specialist,
    "room_chancery": _act_specialist,
    "room_customs": _act_specialist,
    "room_press": _act_specialist,
    "room_ransom_ops": _act_specialist,
    "room_fire_bureau": _act_specialist,
    "room_pawnshop": _act_specialist,
    "room_evidence": _act_evidence,
    "room_teahouse": _act_teahouse,
    "room_archive": _act_archive,
    "room_barracks": _act_barracks,
    "room_guild_hall": _act_guild_telegraph,
    "room_telegraph_bank": _act_guild_telegraph,
    "room_safehouse": _act_safehouse,
}


def _end_tick(st, case_dict, cfg):
    notes = []
    surveilled_any = any(int(v.get("surveilled") or 0) > 0 for v in st["suspects_state"].values())
    for v in st["suspects_state"].values():
        if int(v.get("surveilled") or 0) > 0:
            v["surveilled"] = int(v["surveilled"]) - 1
            if int(v.get("surveilled") or 0) == 0:
                notes.append("一轮盯梢期满，暗桩已把行踪纸片整理归拢。")
    if st.get("escort_left", 0) > 0:
        st["escort_left"] -= 1
        if st["escort_left"] == 0:
            notes.append("随行巡防兵丁交班回营，协防状态结束。")
    seq = int(st.get("action_seq") or 0)
    max_inc = int((cfg or {}).get("crime_warehouse_incident_max", 1))
    inc_cnt = int(st.get("warehouse_incident_count") or 0)
    if seq in (5, 9, 13) and inc_cnt < max_inc:
        unsealed = [e for e in st.get("evidence_list") or [] if not e.get("sealed")]
        if len(unsealed) >= 2:
            trk_key = (case_dict.get("trick") or {}).get("key") or ""
            is_destroy_trick = trk_key in ("destroy_evidence", "bribe_clerks", "destroy_ledger", "arson_fire")
            prob = 60 if is_destroy_trick else 25
            if (hash_int(case_dict.get("case_id"), seq, "wh_inc") % 100) < prob:
                st["warehouse_incident_count"] = inc_cnt + 1
                if st.get("escort_left", 0) > 0:
                    st["patrol_saves"] = int(st.get("patrol_saves") or 0) + 1
                    notes.append("巡防兵丁拦下了靠近证物库的闲杂人，库房未受滋扰。")
                elif surveilled_any:
                    notes.append("暗桩盯梢牵制了外头动静，库房证物安稳无损。")
                else:
                    victim_ev = unsealed[hash_int(case_dict.get("case_id"), seq, "t" + str(seq)) % len(unsealed)]
                    victim_ev["reliability"] = clamp(int(victim_ev.get("reliability") or 80) - 8, 30, 100)
                    if is_destroy_trick:
                        notes.append(f"库房外有人探听虚实，未加火漆的「{victim_ev['label']}」封签微松（可信度略降）。")
                    else:
                        inc_msgs = (
                            f"夜雨返潮致未加火漆的「{victim_ev['label']}」纸面微皱（可信度略降；可用火漆封卷保全）。",
                            f"库房换班疏忽，未封卷的「{victim_ev['label']}」卷角微有墨晕（可信度略降；可用火漆封卷保全）。",
                            f"阴湿潮气浸入木匣，未加火漆的「{victim_ev['label']}」字迹略漶（可信度略降；可用火漆封卷保全）。",
                        )
                        notes.append(inc_msgs[hash_int(case_dict.get("case_id"), seq, "wh_msg") % len(inc_msgs)])
    if seq % 3 == 0:
        for w in st.get("witnesses") or []:
            w["fear"] = clamp(int(w.get("fear") or 40) + 4)
        if st.get("unrest", 0) >= 50:
            notes.append("街面议论激愤，几名证人神色更加慌张。")
    # silence_witness 诡计：第 5 步（或第 6 步）判定证人遭暗算或被护卫拦截
    trk_key_sw = (case_dict.get("trick") or {}).get("key") or ""
    if trk_key_sw == "silence_witness" and not st.get("witness_attack_resolved") and seq in (5, 6):
        wits = st.get("witnesses") or []
        target_w = next((w for w in wits if w.get("refutes_culprit_sid")), None) or (wits[0] if wits else None)
        if target_w:
            st["witness_attack_resolved"] = True
            protected = bool(st.get("cordon_done") or st.get("escort_left", 0) > 0 or target_w.get("escorted"))
            if protected:
                bp_sw = _build_case_clues(case_dict)
                _new_evidence(
                    st, "network", f"护卫截获暗算{target_w['name']}嫌踪",
                    f"幸亏提前布防护卫，差役当夜拦下企图暗算堵口证人{target_w['name']}之黑影，查明其行止指向{bp_sw['cul_desc_brief']}",
                    2, subject_id=bp_sw["culprit_id"], tag="network_trace", lawful=True, reliability=90,
                    refute_tags=["network_trace", "lie_timeline", "trick_broken"],
                )
                st["witness_attack_info"] = {"intercepted": True, "witness_id": target_w["id"], "witness_name": target_w["name"]}
                notes.append(f"【暗算拦截】有人夜探企图暗算证人{target_w['name']}堵口，已被提前部署的护卫惊退并留下线索！")
            else:
                import crime_health as CH
                h_root = st.setdefault("health", {})
                h_wits = h_root.setdefault("witnesses", {})
                wid_t = target_w["id"]
                if wid_t not in h_wits:
                    h_wits[wid_t] = CH.build_npc_initial_health(f"{case_dict.get('case_id')}|w|{wid_t}")
                inj_txt = CH.apply_witness_assault(h_wits[wid_t], cause_zh="不明歹人夜袭灭口未遂")
                target_w["assaulted"] = True
                target_w["fear"] = max(int(target_w.get("fear") or 40), 82)
                bp_sw = _build_case_clues(case_dict)
                _new_evidence(
                    st, "network", f"证人{target_w['name']}遭暗算验伤单",
                    f"证人{target_w['name']}方才遭不明歹人暗算企图堵口（{inj_txt}），足见真凶心虚急欲灭口",
                    2, subject_id=bp_sw["culprit_id"], tag="network_trace", lawful=True, reliability=88,
                    refute_tags=["network_trace", "lie_timeline", "trick_broken"],
                )
                st["witness_attack_info"] = {
                    "intercepted": False, "witness_id": wid_t, "witness_name": target_w["name"], "injury": inj_txt,
                }
                notes.append(f"【突发 · 证人遭暗算】证人{target_w['name']}方才遇袭负伤（{inj_txt}），恐惧飙升！可赴「街巷茶肆」执行「护送受惊证人录密供」包扎止血。")
    return notes


def _extract_clean_player_line(player_said, action_zh="", max_chars=160):
    """剥离冗长括号前缀，保留玩家真正提出的问题原话。"""
    s = str(player_said or "").strip()
    if not s:
        return str(action_zh or "").strip()[:max_chars]
    m = re.search(r"问道：「([^」]+)」", s)
    if m:
        q = m.group(1).strip()
        m_tone = re.search(r"）\s*([^\s（]{1,4})问道：", s)
        tone_s = f"{m_tone.group(1)}问：" if m_tone else "问："
        tag = f"[{action_zh}] " if action_zh else ""
        return (tag + tone_s + q)[:max_chars]
    s = re.sub(r"^（[^）]{0,60}）\s*", f"[{action_zh}] " if action_zh else "", s)
    return s.strip()[:max_chars]


def _format_turn_replies(replies, max_chars=220):
    """合并同一回合全部角色发言，完整保留多条气泡。"""
    parts = []
    for r in replies or []:
        if not isinstance(r, dict):
            continue
        txt = str(r.get("text") or "").strip()
        if not txt:
            continue
        nm = str(r.get("speaker_name") or "").strip()
        parts.append(f"{nm}：{txt}" if nm else txt)
    joined = " | ".join(parts)
    return joined[:max_chars]


def _speaker_health_note_for_recon(state, res, case_dict):
    import crime_health as CH
    h_root = state.get("health") or {}
    tid = str(res.get("target_id") or "")
    spk_name = str(res.get("speaker_name") or "")
    aid = str(res.get("action_id") or "")
    # 嫌疑人
    if tid in (h_root.get("suspects") or {}) and spk_name == (_suspect_name(case_dict, tid) or spk_name):
        return CH.health_prompt_note(h_root["suspects"][tid], role_zh=spk_name or "嫌疑人")
    # 证人
    if tid in (h_root.get("witnesses") or {}):
        w_obj = next((w for w in state.get("witnesses") or [] if w.get("id") == tid), None)
        if w_obj and spk_name == w_obj.get("name"):
            return CH.health_prompt_note(h_root["witnesses"][tid], role_zh=f"证人{spk_name}")
    # 法医/仵作/官医谈及受害者验尸时，注入受害者创伤部位
    if aid in ("coroner_autopsy", "coroner_hand_compare", "coroner_tox_lab", "med_wound_exam", "med_weapon_fit"):
        if h_root.get("victim") and (h_root.get("victim_inspected") or state.get("autopsy_done") or state.get("specialist_done")):
            return CH.health_prompt_note(h_root["victim"], role_zh="受害者")
    return ""


def move_room(state, room_id, case_dict, law_context, cfg=None):
    cfg = cfg or {}
    if room_id not in ROOM_SPECS:
        return state, {"ok": False, "error": "该处不属于本次可去查访的场所"}
    if not _room_active(room_id, case_dict, law_context, cfg):
        return state, {"ok": False, "error": "本案无涉该场所（仅涉尸或活体伤案开放验尸或验伤）"}
    r_lock = room_lock_reason(case_dict, law_context, room_id, cfg)
    if r_lock:
        return state, {"ok": False, "error": r_lock}
    st = copy.deepcopy(state)
    if st["room_id"] != room_id:
        st["room_id"] = room_id
        st["room_moves"].append({"seq": st.get("action_seq", 0), "room_id": room_id,
                                 "room_zh": room_name_for(room_id, case_dict, law_context)})
        st["seq"] = int(st.get("seq", 0)) + 1
    return st, {"ok": True, "room_id": room_id, "room_zh": room_name_for(room_id, case_dict, law_context)}


def _target_name_for(req, case_dict, st):
    tid = req.get("target_id") or ""
    if not tid:
        return ""
    s = _find_suspect(case_dict, tid)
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
    if not _room_active(rid, case_dict, law_context, cfg):
        return state, {"ok": False, "error": "本案无涉该场所，该行动暂未开放"}
    r_lock = room_lock_reason(case_dict, law_context, rid, cfg)
    if r_lock:
        return state, {"ok": False, "error": r_lock}

    st = copy.deepcopy(state)
    st["_case_dict"] = case_dict
    st["_law_context"] = law_context
    st["_current_action_id"] = aid
    av = action_availability(spec, st, case_dict, law_context, cfg, target_id=req.get("target_id"))
    if not av.get("visible", True):
        return state, {"ok": False, "error": "该行动当前尚未解锁或不符合本案条件"}
    if not av["enabled"]:
        return state, {"ok": False, "error": av["lock_reason"] or "当前条件不足，无法执行该行动"}

    target_id = req.get("target_id") or ""
    tkind = spec.get("target_kind")
    if tkind == "suspect" and target_id not in st["suspects_state"]:
        return state, {"ok": False, "error": "请先选定一名嫌疑人作为对象"}
    if tkind == "suspect_evidence":
        if target_id not in st["suspects_state"]:
            return state, {"ok": False, "error": "请选定对质的嫌疑人"}
        if not _find_ev(st, req.get("evidence_id") or ""):
            return state, {"ok": False, "error": "请勾选一件证物用于对质"}

    topic = req.get("topic") if req.get("topic") in (spec.get("topics") or []) else ""
    tone = req.get("tone") if req.get("tone") in TONES else ""
    tname = _target_name_for(req, case_dict, st)
    lead_parts = [spec["name"]]
    if tname:
        lead_parts.append(f"对象：{tname}")
    if topic:
        lead_parts.append(f"问点：{topic}")
    if aid == "torture" and req.get("torture_method") in TORTURE_METHOD_MAP:
        lead_parts.append(f"方式：{TORTURE_METHOD_MAP[req['torture_method']]['name']}")
    if aid == "cell_confront":
        ev0 = _find_ev(st, req.get("evidence_id") or "")
        if ev0:
            lead_parts.append(f"出示「{ev0['label']}」")
    lead = "（" + "，".join(lead_parts) + "）"
    ft = clean_free_text(req.get("free_text"), cfg.get("crime_turn_free_text_max_chars", 120))
    if ft:
        player_said = f"{lead} {tone or '郑重'}问道：「{ft}」"
    else:
        player_said = lead + f"你下令开展「{spec['name']}」" + (f"（对象：{tname}）" if tname else "") + "。"

    # 暂存资源以支持「证物印证退 AP」
    prev_ap, prev_spent, prev_seq, prev_acc = st.get("ap"), st.get("ap_spent"), st.get("action_seq"), st.get("_ap_acc_mandate", 0)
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
    st.pop("_law_context", None)

    refunded = bool(res.pop("_refund_ap", False))
    if refunded:
        st["ap"] = prev_ap
        st["ap_spent"] = prev_spent
        st["action_seq"] = prev_seq
        st["_ap_acc_mandate"] = prev_acc
        res["ap_cost"] = 0
    else:
        if int(st.get("escort_left") or 0) > 0:
            for eid in res.get("eids_gained") or []:
                e0 = _find_ev(st, eid)
                if e0:
                    e0["reliability"] = clamp(int(e0.get("reliability") or 80) + 4)
        for sid, sv in st["suspects_state"].items():
            if int(sv.get("surveilled") or 0) >= 2 and aid != "safe_surveil":
                nm = _suspect_name(case_dict, sid) or "盯梢对象"
                logs = sv.setdefault("surveil_logs", [])
                if len(logs) == 1:
                    logs.append(f"盯梢续报：暗桩见{nm}今日在外头绕了两条巷子。")
                res["program_note"] = (res.get("program_note") or "") + f"（暗桩盯梢中：{nm} 动静已续记。）"
        tick_notes = _end_tick(st, case_dict, cfg)
        if tick_notes:
            res["program_note"] = (res["program_note"] + " " + " ".join(tick_notes)).strip()

    # 检测并提示新解锁的渐进浮现行动
    emg_notes = _detect_new_emergent_notes(st, case_dict, law_context, cfg)
    if emg_notes:
        res["program_note"] = (res.get("program_note") or "") + " " + " ".join(emg_notes)

    res["player_said"] = player_said
    res["room_zh"] = room_name_for(rid, case_dict, law_context)
    res["room_id"] = rid
    if "target_id" not in res:
        res["target_id"] = target_id
    res["target_name"] = tname or _target_name_for(res, case_dict, st)

    if (not refunded) and ft and res.get("llm_mode") == "program" and (cfg or {}).get("crime_dialogue_llm_mode", "rich") != "offline":
        res["llm_mode"] = "dialogue"
        res["line_count"] = 1
        if not res.get("allowed_facts"):
            local_txt = "；".join(r.get("text", "") for r in (res.get("local_replies") or []) if r.get("text"))
            res["allowed_facts"] = [x for x in (res.get("program_note"), local_txt) if x][:4]
        if not res.get("required_points"):
            res["required_points"] = [str(res.get("program_note") or "据实简明回应玩家所问")[:80]]

    c_case = case_dict.get("case") or {}
    victim_p = (case_dict.get("people") or {}).get("victim") or {}
    res["case_brief"] = {
        "crime_zh": c_case.get("crime_zh") or "刑案",
        "place": c_case.get("place") or "本地",
        "scene": c_case.get("scene") or "案发地",
        "time": f"{c_case.get('season') or ''}{c_case.get('time') or ''}",
        "victim_name": victim_p.get("name") or "事主",
        "suspects": [f"{sx.get('name') or ''}（{short_role_zh(sx, default='居民')}）"
                     for sx in ((case_dict.get("people") or {}).get("suspects") or [])],
    }
    clues = sorted(st.get("evidence_list") or [], key=lambda e: (-e.get("strength", 1), -e.get("reliability", 80)))
    res["known_public_clues"] = [_ev_brief_line(e) for e in clues[:int(cfg.get("crime_turn_max_clues_in_prompt", 6))]]
    res["witness_roster"] = [
        {"name": str(w.get("name") or ""), "role_zh": short_role_zh(w, default="街坊"), "spot": str(w.get("spot") or "")}
        for w in (st.get("witnesses") or []) if w.get("name")
    ]
    hist_n = max(6, int(cfg.get("crime_turn_history_n", 8)))
    spk = res.get("speaker_name")
    speaker_hist = [
        {
            "seq": int(t.get("seq") or 0),
            "action": str(t.get("action_zh") or ""),
            "player": _extract_clean_player_line(t.get("player_said"), t.get("action_zh") or "", 160),
            "npc": _format_turn_replies(t.get("replies"), 220),
        }
        for t in st.get("investigation_turns") or [] if t.get("speaker_name") == spk
    ]
    res["recent_exchanges"] = speaker_hist[-hist_n:]
    res["speaker_history"] = speaker_hist[-6:]
    res["case_recent_events"] = [
        str(t.get("program_note") or "")[:120]
        for t in (st.get("investigation_turns") or [])[-4:]
        if t.get("program_note")
    ]
    res["speaker_health"] = _speaker_health_note_for_recon(st, res, case_dict)
    res["scene_zh"] = f"{case_dict.get('year','')}年，{res.get('room_zh') or ''}，{c_case.get('place','本地')}"
    return st, res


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


# ---------------------------------------------------------------------------
# 0 AP 贴身助手（刑名师爷）— 严格只读公开状态，绝不触碰 is_culprit / _truth
# ---------------------------------------------------------------------------

def assistant_quick_advice(state, case_dict, law_context, mode="next_step", cfg=None):
    """纯程序 0 API / 0 AP 助手问诊：suspects | next_step | combine。"""
    people = (case_dict or {}).get("people") or {}
    suspects = list(people.get("suspects") or [])
    evs = [public_evidence(e) for e in state.get("evidence_list") or []]
    wits = state.get("witnesses") or []
    sstate = state.get("suspects_state") or {}
    turns = state.get("investigation_turns") or []
    asked_wids = {t.get("target_id") for t in turns if t.get("action_id") == "tea_witness_talk"}

    if mode == "suspects":
        lines = ["【师爷梳理嫌疑人】"]
        for s in suspects:
            sid = s.get("id")
            st = sstate.get(sid) or {}
            nm = s.get("name") or sid
            job = short_role_zh(s, default="居民")
            rel_evs = [e for e in evs if e.get("subject_id") == sid]
            has_alibi_ok = bool(st.get("alibi_verified"))
            contra = int(st.get("contra") or 0)
            tags = []
            if has_alibi_ok:
                tags.append("行踪已核实排除")
            if contra > 0:
                tags.append(f"已露破绽 {contra} 处")
            if not rel_evs and not tags:
                tags.append("尚无专项查证")
            status = "，".join(tags) if tags else f"已收集相关记录 {len(rel_evs)} 件"
            lines.append(f"· {nm}（{job}，心防：{open_label(st)}）：{status}。")
        lines.append("提示：口供里提到的每位证人都真实在「街巷茶肆」，逐一核对便可分清真伪。")
        return "\n".join(lines)

    if mode == "combine":
        lines = ["【师爷看证物印证】"]
        if len(evs) < 2:
            lines.append("当前证物袋尚不足 2 件，先到现场、专业检验房或茶肆多取些口供与物证吧。")
            return "\n".join(lines)
        orals = [e for e in evs if e.get("tag") == "oral_statement" and e.get("subject_id")]
        hints = [e for e in evs if e.get("kind") in ("alibi_hint", "alibi_verified") or e.get("tag") in ("alibi_hint", "alibi_lead", "registry_clean", "tool_mismatch")]
        strongs = [e for e in evs if e.get("tag") not in NON_LOCK_TAGS and int(e.get("strength") or 1) >= 2]
        tips = []
        for o in orals:
            sid = o["subject_id"]
            same_h = next((h for h in hints if h.get("subject_id") == sid), None)
            if same_h:
                tips.append(f"可试「{o['label']}」+「{same_h['label']}」→ 有望合成不在场互证卷")
            diff_c = next((c for c in strongs if c.get("subject_id") in ("", sid)), None)
            if diff_c:
                tips.append(f"可试「{o['label']}」+「{diff_c['label']}」→ 若存在矛盾可合成 3 级戳谎铁卷")
        if not tips and strongs:
            tips.append(f"可将现场/专业鉴验类证物与针对某一嫌疑人的专项物证尝试合卷，拼错会退还行动点。")
        if tips:
            lines.extend(f"· {t}" for t in tips[:4])
        else:
            lines.append("· 已有证物暂时多属单一线索，建议先去班房录口供或去茶肆问具名证人，再来「证物库房」印证。")
        lines.append("放心大胆试：在证物库房拼错不会扣行动点！")
        return "\n".join(lines)

    # 默认 next_step
    lines = ["【师爷参谋下一步】"]
    # 1. 优先提醒新浮现的高价值行动
    active_rooms = public_rooms(case_dict, law_context, state, cfg)
    emgs = []
    for rm in active_rooms:
        for a in rm["actions"]:
            if a.get("visibility") == "emergent" and a.get("enabled"):
                emgs.append((rm["name"], a["name"]))
    if emgs:
        rname, aname = emgs[0]
        lines.append(f"· 优先建议：去「{rname}」执行刚浮现的「{aname}」。")
    # 2. 提醒未核查的实名证人
    unasked = [w for w in wits if w["id"] not in asked_wids]
    if unasked:
        w = unasked[0]
        lines.append(f"· 人证未尽：「街巷茶肆」还有 {w['role_zh']}{w['name']} 未曾访谈（可核实嫌疑人行踪真伪）。")
    # 3. 提醒证据轴缺口
    axes_have = {e.get("axis") for e in evs if e.get("tag") not in EXCLUSION_TAGS and e.get("kind") != "lead"}
    missing = [axis_zh(ax) for ax in ("means", "time", "motive", "identity") if ax not in axes_have]
    if missing:
        lines.append(f"· 证据缺口：当前尚缺「{'、'.join(missing[:2])}」方向的硬证物，可走访本案专属检验房或卷库。")
    # 4. 提醒可以升堂
    if len([e for e in evs if e.get("tag") not in EXCLUSION_TAGS]) >= 3 and any(int(sv.get("contra") or 0) >= 1 for sv in sstate.values()):
        lines.append("· 升堂时机：手头已有多件证物且戳出破绽，若锁定目标即可押至公堂审理。")
    if len(lines) == 1:
        lines.append("· 先去现场免费复勘，再去本案专属检验房查底细，最后逐一提审嫌疑人对证口供里的实名证人。")
    return "\n".join(lines)


def build_assistant_llm_context(state, case_dict, law_context, question):
    """构建给助手 LLM 的纯公开上下文（严格不含 is_culprit、_truth、_false_confession 等真值）。"""
    c = (case_dict or {}).get("case") or {}
    people = (case_dict or {}).get("people") or {}
    suspects = []
    for s in people.get("suspects") or []:
        sid = s.get("id")
        st = (state.get("suspects_state") or {}).get(sid) or {}
        suspects.append({
            "name": s.get("name"), "job_zh": short_role_zh(s, default="居民"),
            "open_label": open_label(st), "contra": int(st.get("contra") or 0),
            "alibi_verified": bool(st.get("alibi_verified")),
            "statements": [x.get("text", "")[:80] for x in (st.get("statements") or [])[-3:]],
        })
    wits = [
        {"name": w["name"], "role_zh": short_role_zh(w, default="街坊"), "spot": w.get("spot") or ""}
        for w in state.get("witnesses") or []
    ]
    evs = [
        {"label": e["label"], "axis": axis_zh(e.get("axis")), "strength": e.get("strength"),
         "lawful": e.get("lawful"), "summary": e.get("fact_text", "")[:80]}
        for e in (state.get("evidence_list") or [])[-12:]
    ]
    rooms = [
        {"name": rm["name"], "actions": [a["name"] for a in rm["actions"] if a.get("enabled")]}
        for rm in public_rooms(case_dict, law_context, state) if not rm.get("locked")
    ]
    return {
        "case_brief": {
            "crime_zh": c.get("crime_zh") or "刑案",
            "place": c.get("place") or "", "scene": c.get("scene") or "",
            "time": f"{c.get('season') or ''}{c.get('time') or ''}",
            "ap_left": state.get("ap"), "funds": state.get("funds"), "mandate": state.get("mandate"),
        },
        "suspects": suspects, "witnesses": wits, "known_evidence": evs,
        "available_places": rooms,
        "question": clean_free_text(question, 160),
    }


def append_assistant_turn(state, question, reply_text, mode_label="师爷参谋", ts=""):
    turn = {
        "mode_label": mode_label, "question": str(question or "")[:160],
        "reply": str(reply_text or "")[:600], "ts": ts,
    }
    arr = state.setdefault("assistant_turns", [])
    arr.append(turn)
    if len(arr) > 12:
        del arr[:-12]
    state["seq"] = int(state.get("seq", 0)) + 1
    return turn
