#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""维多利亚3 年度杂志生成 (magazine.py)
=======================================
与报纸 (journal.py) 平行: 同用存档快照与 DeepSeek, 但聚焦具体 POP 的民生访谈,
按政体决定整本杂志的基调。生成流程:
  杂志导言(1次) -> 三篇文章首板块(3次并发) -> 每篇后续三板块(9次并发) -> 组装。
非虚构文学风格: 给定事实(国名/人名/地名/日期/数字)按原样书写, 细节在情理内演绎。

数据由 journal_save.build_magazine_data 提供 (真实存档: 战役/移民/升职/改信/士兵POP)。
"""

import datetime
import json
import os
import re
import copy
from concurrent.futures import ThreadPoolExecutor

import journal
import law_guide as _law_guide
import style
import prompt_engine


# 当前文风系统 (legacy/dynamic), 由 generate_magazine 从 cfg 设置。
_STYLE_SYSTEM = "legacy"


def _set_style_system(s):
    global _STYLE_SYSTEM
    _STYLE_SYSTEM = s or "legacy"


# ---------------------------------------------------------------------------
# 文章定义: 三篇文章 × 四板块 (需求2)
# ---------------------------------------------------------------------------

ARTICLES = [
    {
        "key": "war_family",
        "title": "战地与后方",
        "theme": "战争年代的家庭与故土",
        "lead": "front",
        "sections": [
            {
                "key": "front",
                "title": "战地报道",
                "req": "报道前线真实战役的发生地、起止日期、攻守双方将领、兵力战损、作战方式与胜负撤退实况，军队名可据将领与家乡州合情拟称。",
                "facts": "front",
            },
            {
                "key": "soldier",
                "title": "士兵与营",
                "req": "以我方参战营队、敌军一营与当地平民三方处境展开战场对照，结合兵种装备与战时保障写清营地与前线实景，营番号与军队名可合情拟称。",
                "facts": "soldier",
            },
            {
                "key": "homefront",
                "title": "后方家书",
                "req": "以家书或邻人口述体写士兵家乡亲人的日常生计、牵挂与战时承压。",
                "facts": "homefront",
            },
            {
                "key": "aftermath",
                "title": "战火余烬",
                "req": "报道战区平民在荒废、污染、占领与伤亡阴影下的废墟生计与艰难重建。",
                "facts": "aftermath",
            },
        ],
    },
    {
        "key": "court_household",
        "title": "庙堂与门庭",
        "theme": "庙堂决策与大臣门庭",
        "lead": "minister",
        "sections": [
            {
                "key": "minister",
                "title": "大臣访谈",
                "req": "专访执政利益集团领袖，结合其意识形态、集团势力与议院席位，围绕其政见与施政方向展开对话。",
                "facts": "minister",
            },
            {
                "key": "decrees",
                "title": "政令与朝局",
                "req": "报道统治者活动与执政集团格局，写出庙堂决策如何落到民间。",
                "facts": "decrees",
            },
            {
                "key": "household",
                "title": "大臣之家",
                "req": "从首都或家乡州的上层门户切入，写大臣家族的府邸起居、门庭礼数与大人物身后的家庭世界。",
                "facts": "household",
            },
            {
                "key": "regime",
                "title": "体制与展望",
                "req": "结合政府合法性、主要政治运动与激进派、效忠派消长评议当前朝局，并展望来年大势。",
                "facts": "regime",
            },
        ],
    },
    {
        "key": "migration_change",
        "title": "迁徙与蜕变",
        "theme": "移民、同化与身份变迁",
        "lead": "migrants",
        "sections": [
            {
                "key": "migrants",
                "title": "移民群像",
                "req": "沿着真实跨州迁徙的路线、人数与族群背景，塑造移民辞别故土与踏上新地的具体故事。",
                "facts": "migrants",
            },
            {
                "key": "transformed",
                "title": "蜕变者",
                "req": "聚焦发生职业转换的群体，写从旧行当跨入新行当在个人与家庭层面引发的冷暖变迁。",
                "facts": "transformed",
            },
            {
                "key": "assimilation",
                "title": "同化与改信",
                "req": "报道正在改信或文化同化的群体，结合相关文化与宗教法律，写信仰与身份在时代浪潮中的流变。",
                "facts": "assimilation",
            },
            {
                "key": "newhome",
                "title": "新家园与旧乡愁",
                "req": "写移民落地后的社会融合、族群消长、接纳处境与旧乡愁、新家园之间的对照，沉着收束全篇。",
                "facts": "newhome",
            },
        ],
    },
]

SECTION_FACTS = {s["key"]: s["facts"] for a in ARTICLES for s in a["sections"]}


# ---------------------------------------------------------------------------
# 文章池 (pool): 每期由 journal_save 按数据可用性抽取 3 篇。
# 每节 req 只留核心叙事焦点，具体案型/货运分流/风味/投资/弹性篇幅由 prompt_engine 装配。
# ---------------------------------------------------------------------------

POOL = {
    "railway": {
        "default_title": "帝国铁道纪行",
        "theme": "铁路、蒸汽与沿线民生",
        "sections": [
            {"key": "lead", "title": "铁轨上的州", "req": (
                "以铁路枢纽城市为舞台立起全篇旅途与人物，写清铁路设施、生产方式、所有权、车站里程与沿线民生。"
            )},
            {"key": "rural", "title": "乡村的货厢", "req": (
                "沿着铁道走访两处乡村农场、矿场、林场或渔港，写清生产方式、所有权、产耗以及物产如何经货厢外运。"
            )},
            {"key": "workers", "title": "站台上的人", "req": (
                "以铁路沿线的中上层从业者为主角，结合其职业、族群、信仰与识字程度，写清值守场景与下班后的日常。"
            )},
            {"key": "life", "title": "车票的另一端", "req": (
                "转向乡村下层劳工与农矿民众的生计日常，与开篇蒸汽铁道形成对照，以家书或邻人口述收束全篇。"
            )},
        ],
    },
    "turmoil": {
        "default_title": "在光辉以外的地方",
        "theme": "动乱州的运动、衙门与街头张力",
        "sections": [
            {"key": "lead", "title": "阴影下的州", "req": (
                "报道动乱高企之州的总人口、激进派规模、职业族群与受歧视群体画像、本地驻防格局及动乱温床风貌，立起山雨欲来的现场氛围。"
            )},
            {"key": "movement", "title": "旗帜与人群", "req": (
                "聚焦当地主导动乱的活跃政治运动，写清运动名号、思潮主张、代表人物、口号传单与当世民间动员及反镇压组织形态，呈现普通支持者的切身处境。"
            )},
            {"key": "institutions", "title": "衙门与法律", "req": (
                "结合警务、内务、官僚及关联社会法度与地方治权格局，写清执法主体重点盯防何种群体、依循何种执法边界，以及当世科技侦控与弹压手段如何落到地方。"
            )},
            {"key": "clash", "title": "街垒与公文", "req": (
                "聚焦官民张力与街面实况，交织抗争人群、铺户掌柜与沉默家庭的复杂众生相，写出当地秩序与人心进退，沉着收束全篇。"
            )},
        ],
    },
    "shelf": {
        "default_title": "从货架里长出来的",
        "theme": "一件商品的产业链与家庭餐桌",
        "sections": [
            {"key": "lead", "title": "货架上的商品", "req": (
                "紧扣这件贸易中心最活跃的本国制成品及其出口规模，写清贸易中心的运营方式、所有权与货架陈列景象。"
            )},
            {"key": "workshop", "title": "车间里的手", "req": (
                "走进本地生产建筑与车间，结合生产方式、所有权、工人数目与识字水平，写原料化为成品的具体工序。"
            )},
            {"key": "mine", "title": "矿脉的尽头", "req": (
                "逆着产业链回溯至上游原料产地的矿场、农场或林场，写一线劳作者如何采掘耕作并把原料送向下游。"
            )},
            {"key": "customer", "title": "回家的路", "req": (
                "落笔于目的地顾客把这件商品买回家的场景，结合其家计收支、识字程度与生活水准收束全篇。"
            )},
        ],
    },
    "service": {
        "default_title": "为人民服务",
        "theme": "公共服务与国家触角",
        "sections": [
            {"key": "lead", "title": "国家的触角", "req": (
                "报道国家常设机构的投入规模及相关法律，写国家治理如何自上而下延伸至基层地方。"
            )},
            {"key": "classroom", "title": "课堂与诊室", "req": (
                "结合当地识字率、公职雇员与基层实态，写公共服务与地方窗口的真实运转面貌。"
            )},
            {"key": "grassroots", "title": "最基层的一天", "req": (
                "以记者本次探访之州下层民众的一日行止为主线，写国家公共服务与民间日常交汇时的具体体验与家计冷暖。"
            )},
            {"key": "lights", "title": "灯火与课本", "req": (
                "以全国识字率与激进派消长收束，含蓄克制地观照国家治理与民间人心的远近。"
            )},
        ],
    },
    "voting": {
        "default_title": "神圣庄严的权利",
        "theme": "选举权与门槛",
        "sections": [
            {"key": "lead", "title": "权利的法律", "req": (
                "紧扣现行宪法中的选举权、被选举权、公民籍贯与宗教礼仪条文，写清法律对年龄、身份、资产或职业、籍贯血统、宗教活动与品行记录的具体规定，以及当前体制下的政治格局。"
            )},
            {"key": "gate", "title": "门槛与选票", "req": (
                "对照法定选民门槛（含法定年入、直接税、职业、籍贯与信仰要件）与当地合格选民占比、族群话语权落差，勾勒门槛内外不同阶层的现实处境。"
            )},
            {"key": "ballot", "title": "投票日", "req": (
                "以记者本次探访之州具体居民的选民名册核验经历为核心，紧扣当事人实际职业、年收入、籍贯、信仰与自由民身份对照法定条文，写出投票日票站内外的鲜活切片。"
            )},
            {"key": "future", "title": "来年的潮水", "req": (
                "结合当下政治运动、立法动向与下届大选时点收束，观照选举门槛松动与代议格局的未来走向。"
            )},
        ],
    },
    "price": {
        "default_title": "餐桌上的价格",
        "theme": "物价与家庭账本",
        "sections": [
            {"key": "lead", "title": "货架上的价签", "req": (
                "报道本年度市价涨落最显眼的商品，以市价与较上年涨跌勾勒街市行情。"
            )},
            {"key": "household", "title": "餐桌上的账本", "req": (
                "走进记者本次探访之州的一户普通家庭，紧扣其收支账本、日常消费与恩格尔系数，写物价波动如何落回一家人的餐桌。"
            )},
            {"key": "market", "title": "市场的涨落", "req": (
                "选取数种大宗商品的市价与较上年涨落，剖析价格起伏背后的商贸流转与生产冷暖。"
            )},
            {"key": "street", "title": "街市与生计", "req": (
                "以平均月薪与社会阶层结构收束，平实写清市井百姓在物价潮汐里的谋生之道。"
            )},
        ],
    },
    "letters": {
        "default_title": "海外来信",
        "theme": "海外属地的家书",
        "sections": [
            {"key": "lead", "title": "海外的来信", "req": (
                "报道我国尚未并入本土的海外属地：方位、城邑、主要族群与并入进程，为一封跨海家书铺开背景。"
            )},
            {"key": "harbor", "title": "港口的抵达", "req": (
                "写属地商港的装卸运营、生产方式、所有权与往来货物，刻画书信随商船启程或抵岸的港口风物。"
            )},
            {"key": "island", "title": "海外的日子", "req": (
                "以属地普通居民的视角展开海外日常，写出族群信仰、接纳处境、家计收支以及异域水土人情。"
            )},
            {"key": "home", "title": "故乡的回信", "req": (
                "与首都本土家庭对照，写一封跨越重洋的回信与绵长乡愁，温润收束全篇。"
            )},
        ],
    },
    "crime": {
        "default_title": "罪案与法网",
        "theme": "一桩案件的社会与法",
        "sections": [
            {"key": "case", "title": "案件卷宗", "req": "展开案件现场纪实，写清聚落、涉案三方关系、关键物证与案件结局。"},
            {"key": "victim", "title": "受害者与证人", "req": "从受害者与证人的生活视角写案发前后的见闻与亲历细节。"},
            {"key": "perpetrator", "title": "嫌疑人与动机", "req": "专从犯罪嫌疑人视角写其生计处境与动念由来。"},
            {"key": "justice", "title": "法网与衙门", "req": "写治安与司法介入后的侦办、缉捕与审结。"},
            {"key": "impact", "title": "判决之后", "req": "写案件了结后的街巷舆论、两方家庭境遇与社会余波。"},
        ],
    },
    "multinational": {
        "default_title": "跨国企业",
        "theme": "一家总部在本国的公司，把工厂开到海外，把货物卖到另一国",
        "sections": [
            {"key": "hq", "title": "总部与总裁一家", "req": (
                "写跨国公司总部所在地的城市气象、公司家底与总裁一家的日常：府邸起居、夫妇子女、待客开销与家庭身份称谓。"
            )},
            {"key": "plants", "title": "海外的厂矿", "req": (
                "逐一探访该公司设于海外的厂矿，写清所在国州、主营物产、生产方式与厂内器物设备如何接受总部调度。"
            )},
            {"key": "cargo", "title": "一船货的去处", "req": (
                "追踪一船出口货物从海外厂矿运抵目标商埠后的流向、价税与最终归宿。"
            )},
        ],
    },
}

# 疫情特稿 (疫情活跃年作为第 4 篇文章加入)
POOL["disease"] = {
    "default_title": "疫海浮生",
    "theme": "一场瘟疫如何改变人与城",
    "sections": [
        {"key": "outbreak", "title": "疫起之地", "req": (
            "报道疫病的名称与俗称、首发之地、流行年数与波次、传播途径、通行应对与各州染病病亡实况，写疫病初现时的警觉与应对。"
        )},
        {"key": "healers", "title": "医者与众生", "req": (
            "结合本国现行卫生制度、相关科技与疫区民众境遇，写行医诊治、民间偏方传闻与配合防疫、照常营生的众生相。"
        )},
        {"key": "households", "title": "门户与街巷", "req": (
            "走进疫区街巷与寻常门户，写隔离防备、市井冷清、丧葬哀恸、邻里守望与寻常家庭如何熬过疫期。"
        )},
        {"key": "aftermath", "title": "疫尽或未", "req": (
            "以全国累计染病与病亡数目及最重疫区写清瘟疫代价、遗属处境与官府善后反思。"
        )},
    ],
}


# ---------------------------------------------------------------------------
# 社会与法专版 (crime 抽中后 15% 触发): 1 大案 + 2 小案 整期替换
# ---------------------------------------------------------------------------
POOL["crime_big"] = {
    "default_title": "社会与法专版·头版大案",
    "theme": "一桩大案的社会与法",
    "sections": [
        {"key": "case", "title": "案件卷宗", "req": "展开头版大案的现场纪实，写清聚落、涉案人物关系、关键物证与结局。"},
        {"key": "victim", "title": "受害人与现场", "req": "从多名受害者与证人的生活视角写案发前后的见闻与现场实情。"},
        {"key": "perpetrator", "title": "嫌疑人与动机", "req": "专从犯罪嫌疑人视角写其生计处境、动机滋长与隐秘行迹。"},
        {"key": "justice", "title": "法网与衙门", "req": "写治安、内务机构与司法介入后的侦办、缉捕与判决。"},
        {"key": "impact", "title": "判决之后", "req": "写大案了结后的街巷舆论、两方家庭境遇与社会震荡。"},
    ],
}

POOL["crime_small_a"] = {
    "default_title": "社会与法专版·案情简报（甲）",
    "theme": "一桩小案的始末",
    "sections": [
        {"key": "brief", "title": "案件简报", "req": "精炼报道这桩小案的案发地、涉案人物关系、关键物证与结局。"},
        {"key": "street", "title": "街头反响", "req": "结合当地动乱、识字、失业、物价与社会情绪，写案发地街巷邻里的即时反响与两方家庭处境。"},
        {"key": "close", "title": "法网收束", "req": "结合现行治安与内务法律及机构投入，写这桩小案进入法网后的查办与判结。"},
    ],
}

POOL["crime_small_b"] = {
    "default_title": "社会与法专版·案情简报（乙）",
    "theme": "另一桩小案的始末",
    "sections": [
        {"key": "brief", "title": "案件简报", "req": "精炼报道另一桩小案的案发地、涉案人物关系、关键物证与结局。"},
        {"key": "street", "title": "街头反响", "req": "结合当地动乱、识字、失业、物价与社会情绪，写案发地街巷邻里的即时反响与两方家庭处境。"},
        {"key": "close", "title": "法网收束", "req": "结合现行治安与内务法律及机构投入，写这桩小案进入法网后的查办与判结。"},
    ],
}


def _garrison_tone(m):
    """驻地军民关系基调: 数据层算好的 garrison_tone_status
    (逐驻军州按游戏文件 add_homeland 本土文化的接受度加权众数后取最差档)。"""
    return (m or {}).get("garrison_tone_status")


def _acceptance_zh(status):
    """接受度状态 key → 中文区间文字; 未知返回 None。"""
    if not status:
        return None
    return journal.ACCEPTANCE_NAMES.get(status)


def _war_article_variant(data):
    """文章一《战地与后方》按是否爆发战争切换结构 (具体写作短语交由 prompt_engine 装配):
    战争年 → 战地报道/士兵与营/后方家书/战火余烬;
    和平年 → 驻地与训练/士兵与营/后方家书/(营区与驻地民生, 仅玩家州有荒废时保留)。"""
    m = data.get("magazine") or {}
    at_war = m.get("player_at_war")
    if at_war:
        a = copy.deepcopy(ARTICLES[0])
        return a
    a = copy.deepcopy(ARTICLES[0])
    a["title"] = "军营与家园"
    a["theme"] = "和平年代的军营与军民生活"
    secs = []
    for s in ARTICLES[0]["sections"]:
        s2 = dict(s)
        if s["key"] == "front":
            s2["key"] = "garrison"
            s2["title"] = "驻地与训练"
            s2["facts"] = "garrison"
            secs.append(s2)
        elif s["key"] == "aftermath":
            if m.get("war_states"):
                s2["title"] = "营区与驻地民生"
                secs.append(s2)
        else:
            secs.append(s2)
    a["sections"] = secs
    return a


NONFICTION_RULE = (
    "撰写尺素与家书题材，先定住写信人与收信人的身份、籍贯与家常牵挂，"
    "让信笺字句随其文化程度与生计处境自然流露。凡涉年景、地名、银钱数目与亲友名姓，"
    "悉按本期实录落笔，将家事冷暖与世道起伏嵌在日常问候、汇款记账和行旅细节之中。"
)

NONFICTION_RULE_SCENE = (
    "撰写现场特稿，以记者亲历走访的眼光入画，从当时当地可感可闻的具象场面、日常劳作与人物问答切入。"
    "行文紧扣受访者的职业、族群、信仰、家计与实有数目，在可感的动作与对话里呈现人物处境，"
    "留出让读者自行体味的余地。"
)

NONFICTION_RULE_MACRO = (
    "撰写宏观与制度题材，从现行法度、收支账目、物价起伏与时局变动入手，"
    "把抽象数字还原为税单契据、市井行情与官民实务。论断建立在历年走势与实有事实的对照之上，"
    "行文平实绵密，重在厘清前因后果。"
)

_MAG_LETTER_SECTIONS = {("letters",), ("homefront",)}
_MAG_MACRO_SECTIONS = frozenset((
    "decrees", "economy", "prices", "market", "industry", "trade",
    "diplomacy", "front", "campaign", "finance", "reform",
))


def _section_nonfiction_rule(article_key, section_key):
    """按杂志板块题材选择对应的纪实准则: 书信栏带尺素, 宏观制度/物价栏用史实准则, 人物现场栏用场景准则。"""
    if section_key in ("letters", "homefront") or (
        article_key == "railway" and section_key == "life"
    ):
        return NONFICTION_RULE
    if section_key in _MAG_MACRO_SECTIONS:
        return NONFICTION_RULE_MACRO
    return NONFICTION_RULE_SCENE

WORLD_FRAME_RULE = (
    "本刊所记为一个自成脉络的世界，全篇涉及的纪年、疆域、国名、人物与各项数目悉以本期事实为本。"
    "全文使用规范流畅的简体中文书写，文中的单位一律采用公制单位书写。"
)

_CRIME_KEYS = ("crime", "crime_big", "crime_small_a", "crime_small_b")

CRIME_TERM_RULE = (
    "罪案报道中对被控加害人一律称作「犯罪嫌疑人」（行文熟稔后可简称「嫌疑人」），"
    "正文叙事与街巷证人议论保持同一口径。"
)

CRIME_PLAYER_RULE = (
    "本特稿依据卷内玩家侦办与审理实录写成：逐项采纳实录所记的侦查步骤、线索、"
    "诡计成败、缉拿对象、庭审量刑与判词理由，使五个板块的办案情节与同一份实录前后呼应。"
)

BATTLE_TYPE_ZH = {
    "land": "陆战",
    "land_battle": "陆战",
    "naval": "海战",
    "naval_battle": "海战",
    "naval_invasion_landing": "登陆战",
    "raid_supply": "袭扰补给",
    "invasion": "登陆作战",
    "battle": "战役",
}

_TRANSPORT_SHIP_TYPES = frozenset((
    "ship_type_supply_ship",
    "ship_type_troop_ship",
    "ship_type_early_troop_ship",
))
_TRANSPORT_SHIP_ZH = frozenset((
    "补给船", "铁甲运兵船", "早期运兵船", "运兵船", "运输船",
))


def _combat_ships(m):
    """过滤舰船列表，排除补给船与运兵船等运输船只。"""
    out = []
    for s in ((m or {}).get("ships") or []):
        if not isinstance(s, dict):
            continue
        if s.get("type") in _TRANSPORT_SHIP_TYPES or s.get("type_zh") in _TRANSPORT_SHIP_ZH:
            continue
        out.append(s)
    return out


def _combat_battles(m):
    """过滤战役列表，排除袭扰补给 (raid_supply) 与运输/补给船参与的海战（兼容存量 magazine_*.json）。"""
    raw_battles = (m or {}).get("battles") or []
    if not raw_battles:
        return []
    army_fids = {
        str(f.get("id")) for f in ((m or {}).get("formations") or [])
        if isinstance(f, dict) and f.get("type") == "army" and f.get("id") is not None
    }
    fleet_roles = {}
    for s in ((m or {}).get("ships") or []):
        if not isinstance(s, dict) or s.get("fleet") is None:
            continue
        fl = str(s.get("fleet"))
        hc, ht = fleet_roles.get(fl, (False, False))
        if s.get("type") in _TRANSPORT_SHIP_TYPES or s.get("type_zh") in _TRANSPORT_SHIP_ZH:
            ht = True
        else:
            hc = True
        fleet_roles[fl] = (hc, ht)
    out = []
    for b in raw_battles:
        if not isinstance(b, dict):
            continue
        if b.get("type") == "raid_supply":
            continue
        if b.get("naval"):
            skip = False
            for side in ("attacker", "defender"):
                sd = b.get(side) or {}
                fid = sd.get("formation")
                if fid is not None and str(fid) in army_fids:
                    skip = True
                    break
                if fid is not None and str(fid) in fleet_roles:
                    hc, ht = fleet_roles[str(fid)]
                    if ht and (not hc or sd.get("commander") is None):
                        skip = True
                        break
            if skip:
                continue
        out.append(b)
    return out

BATTLE_STATUS_ZH = {
    "attacker_victory": "攻方获胜",
    "defender_victory": "守方获胜",
    "fighting": "激战中",
    "ongoing": "交战中",
    "stalemate": "僵持",
    "draw": "平局",
    "ended": "战事告一段落",
}


# ---------------------------------------------------------------------------
# 事实渲染: 每个板块只看自己的数据 (与报纸同思路, 避免长提示词漏数据)
# ---------------------------------------------------------------------------

def _fmt_date(d):
    """V3 日期 (1861.4.11 / 1861.7.15.6) → 「1861年4月11日」; 空/未知(1.1.1) → 「未知」。"""
    if not d:
        return "未知"
    s = str(d).strip()
    if not re.match(r"\d{4}\.", s):
        return "未知"
    return journal.fmt_cn_date(s)


def _fmt_int(v):
    """整数加千分位; 非法输入返回 None。"""
    if not isinstance(v, (int, float)):
        return None
    return format(int(round(v)), ",")


def _morale_band(v):
    """士气数值 → 档位名 (提示词用自然语言, 不传裸数字)。"""
    if not isinstance(v, (int, float)):
        return None
    if v >= 0.9:
        return "高昂"
    if v >= 0.7:
        return "稳定"
    if v >= 0.4:
        return "动摇"
    if v >= 0.1:
        return "濒临崩溃"
    return "崩溃"


def _morale_change(start, end):
    """起止士气 → 自然语言, 如「由稳定跌至崩溃」「维持高昂」。"""
    s, e = _morale_band(start), _morale_band(end)
    if s is None and e is None:
        return None
    if s is None:
        return f"士气为{e}"
    if e is None:
        return f"士气自{s}起"
    if s == e:
        return f"士气维持{s}"
    if (end or 0) > (start or 0):
        return f"士气由{s}回升至{e}"
    return f"士气由{s}跌至{e}"


_MIL_FLAVOR_CACHE = None


def _load_military_flavor():
    """惰性加载 data/military_flavor.json（19兵种 + 19动员选项 + 战场态势写实锚点）。"""
    global _MIL_FLAVOR_CACHE
    if _MIL_FLAVOR_CACHE is not None:
        return _MIL_FLAVOR_CACHE
    path = os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "data",
        "military_flavor.json",
    )
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
        _MIL_FLAVOR_CACHE = raw if isinstance(raw, dict) else {}
    except Exception:
        _MIL_FLAVOR_CACHE = {}
    return _MIL_FLAVOR_CACHE


def _retreat_phrase(condition=None, demoralized=None, heavy_loss=False):
    """按战场态势与士气溃散人数生成准确撤退短语（杜绝误报全军覆没）。"""
    ck = condition.get("type") if isinstance(condition, dict) else condition
    if heavy_loss:
        return "建制几近打残，残部撤出阵地"
    if ck == "battle_condition_controlled_retreat":
        if isinstance(demoralized, (int, float)) and demoralized > 0:
            return f"余部约{_fmt_int(demoralized)}人有序撤出阵地"
        return "余部有序撤出阵地"
    if ck == "battle_condition_panicked_retreat":
        if isinstance(demoralized, (int, float)) and demoralized > 0:
            return f"约{_fmt_int(demoralized)}人溃退撤离战场"
        return "余部溃退撤离战场"
    if isinstance(demoralized, (int, float)) and demoralized > 0:
        return f"约{_fmt_int(demoralized)}人失却战意撤出阵地"
    return "战后不支撤出战场"


def _battalion_change(start, end, *, status=None, is_winner=None,
                      manpower_start=None, dead=None, wounded=None,
                      demoralized=None, condition=None):
    """营数与战损撤退口径 → 自然语言（区分交战中、真实伤亡与败退撤出，杜绝全军覆没误报）。"""
    if start is None:
        return None
    s = int(round(start))
    if status in ("fighting", "ongoing"):
        return f"参战{s}营（仍在激战）"

    has_stats = any(isinstance(v, (int, float)) for v in (dead, wounded, demoralized))
    e = int(round(end)) if isinstance(end, (int, float)) else None
    lost_field = (is_winner is False) or (is_winner is None and e == 0)

    if has_stats:
        d_i = int(round(dead or 0))
        w_i = int(round(wounded or 0))
        cas_bits = []
        if d_i > 0:
            cas_bits.append(f"阵亡约{_fmt_int(d_i)}人")
        if w_i > 0:
            cas_bits.append(f"负伤约{_fmt_int(w_i)}人")
        cas_s = "、".join(cas_bits)
        if lost_field:
            heavy = False
            if isinstance(manpower_start, (int, float)) and manpower_start > 0:
                heavy = ((d_i + w_i) / manpower_start >= 0.85
                         and (demoralized or 0) < 0.10 * manpower_start)
            ret_s = _retreat_phrase(condition, demoralized, heavy_loss=heavy)
            parts = [f"参战{s}营"]
            if cas_s:
                parts.append(cas_s)
            parts.append(ret_s)
            return "，".join(parts)
        parts = [f"参战{s}营"]
        if e is not None and 0 < e < s:
            parts.append(f"战后尚余{e}营坚守阵线")
        if cas_s:
            parts.append(cas_s)
        return "，".join(parts)

    return None


def _manpower_phrase(men, battalions):
    """兵力(人) → 自然语言; 满编比例过小时不输出离谱的精确人数。
    例: 1营1人 → 「兵力近乎空虚」; 19营3433人 → 「兵力严重不足(约3,433人)」。"""
    if men is None:
        return None
    if isinstance(battalions, (int, float)) and battalions > 0:
        frac = men / (battalions * 1000.0)
        if frac < 0.05:
            return "兵力近乎空虚"
        if frac < 0.2:
            return f"兵力严重不足（约{_fmt_int(men)}人）"
    return f"兵力约{_fmt_int(men)}人"


def _unit_manpower(mp):
    """营/舰船兵员 → 缺编括号说明; 满编(>=1,000)不输出人数，空编标「（空编）」。"""
    if mp is None:
        return ""
    if mp <= 0:
        return "（空编）"
    if mp >= 1000:
        return ""
    deficit = int(round((1000 - mp) / 1000.0 * 100))
    if deficit <= 0:
        return ""
    return f"（缺编{deficit}%）"


# 动员选项: 补给类只保留已启用中的最高档 (基础 < 额外 < 奢侈)。
MOBILIZATION_SUPPLIES_TIER = (
    "mobilization_option_basic_supplies",
    "mobilization_option_extra_supplies",
    "mobilization_option_luxurious_supplies",
)
MOBILIZATION_OPTION_ZH = {
    "mobilization_option_basic_supplies": "基础补给",
    "mobilization_option_extra_supplies": "额外补给",
    "mobilization_option_luxurious_supplies": "奢侈补给",
    "mobilization_option_chocolate": "巧克力",
    "mobilization_option_tobacco": "烟草",
    "mobilization_option_liquor": "烈酒",
    "mobilization_option_opium": "鸦片",
    "mobilization_option_narcotics_supplies": "麻醉品供给",
    "mobilization_option_forced_march": "强行军",
    "mobilization_option_truck_transport": "卡车运输",
    "mobilization_option_rail_transport": "铁路运输",
    "mobilization_option_machinegunners": "机枪手",
    "mobilization_option_chemical_weapons": "化学武器",
    "mobilization_option_flamethrowers": "火焰喷射器",
    "mobilization_option_motorized_recon": "摩托化侦察",
    "mobilization_option_balloon_recon": "气球侦察",
    "mobilization_option_aerial_recon": "空中侦察",
    "mobilization_option_first_aid": "急救",
    "mobilization_option_field_hospitals": "战地医院",
}


def _keep_top_mobilization_keys(keys):
    """动员选项 key 列表 → 去重且补给类只保留最高档。"""
    keys = list(keys or [])
    best = None
    for k in MOBILIZATION_SUPPLIES_TIER:
        if k in keys:
            best = k
    kept = []
    seen = set()
    for k in keys:
        if k in seen:
            continue
        if k in MOBILIZATION_SUPPLIES_TIER:
            if k == best:
                kept.append(k)
                seen.add(k)
        else:
            kept.append(k)
            seen.add(k)
    return kept


def _mobilization_options_zh(keys):
    """动员选项 key 列表 → 中文名; 补给类只保留最高档, 未知 key 原样保留。"""
    kept = _keep_top_mobilization_keys(keys)
    return [MOBILIZATION_OPTION_ZH.get(k, k) for k in kept]


def _notable_mob_option_keys(keys):
    """仅筛选具战地画面感的特色动员选项（排除默认的 basic_supplies），按战场重要性排序。"""
    kept = _keep_top_mobilization_keys(keys)
    mf = _load_military_flavor().get("mobilization_options") or {}
    cat_order = {"special": 0, "recon": 1, "medical": 2, "transport": 3, "supply": 4, "extras": 5}
    out = []
    for k in kept:
        info = mf.get(k) or {}
        if k == "mobilization_option_basic_supplies" or info.get("notable") is False:
            continue
        out.append(k)
    out.sort(key=lambda k: (cat_order.get((mf.get(k) or {}).get("category", "extras"), 9), k))
    return out


def _format_mob_option_anchors(keys, *, mode="front", limit=4):
    """动员选项 key 列表 → 具象战场器物锚点列表。"""
    mf = _load_military_flavor().get("mobilization_options") or {}
    notable = _notable_mob_option_keys(keys)
    field = "aftermath_anchor" if mode == "aftermath" else "front_anchor"
    out = []
    for k in notable:
        info = mf.get(k) or {}
        nm = info.get("name") or MOBILIZATION_OPTION_ZH.get(k, k)
        anc = (info.get(field) or "").strip()
        if mode == "aftermath":
            if anc:
                out.append(f"{nm}（{anc}）")
        else:
            out.append(f"{nm}（{anc}）" if anc else nm)
        if len(out) >= limit:
            break
    return out


def _format_unit_composition(comp, *, with_anchor=True, limit=3):
    """兵种构成列表 [{type, type_zh, count}] → 自然语言（含器物/战术锚点）。"""
    if not comp:
        return ""
    uf = _load_military_flavor().get("combat_unit_types") or {}
    bits = []
    for item in comp[:limit]:
        if not isinstance(item, dict):
            continue
        tk = item.get("type") or ""
        info = uf.get(tk) or {}
        nm = item.get("type_zh") or info.get("name") or tk
        cnt = item.get("count")
        anc = (info.get("anchor") or "").strip() if with_anchor else ""
        if not nm:
            continue
        head = f"{nm}{cnt}营" if isinstance(cnt, int) and cnt > 0 else nm
        bits.append(f"{head}（{anc}）" if anc else head)
    return "；".join(bits)


def _condition_flavor_text(cond, cond_zh=None):
    """battle_condition / naval_condition → 自然中文描述。"""
    ck = cond.get("type") if isinstance(cond, dict) else (cond if isinstance(cond, str) else None)
    if not ck:
        return cond_zh or ""
    cf = (_load_military_flavor().get("battle_conditions") or {}).get(ck) or {}
    zh = cf.get("zh") or cond_zh or ""
    fl = (cf.get("flavor") or "").strip()
    if zh and fl:
        return f"{zh}（{fl}）"
    return zh


def _formation_status_bits(f):
    """军团 → 动员状态/动员选项自然语言片段 (空列表表示无信息)。"""
    bits = []
    flags = set(f.get("flags") or [])
    if "is_mobilized" in flags:
        bits.append("已动员")
    else:
        bits.append("未动员")
    if "has_raised_conscripts" in flags:
        bits.append("已征召后备兵")
    opts = _mobilization_options_zh(f.get("active_mobilization_options"))
    if opts:
        bits.append("动员选项：" + "、".join(opts))
    return bits


def _fmt_battle(b):
    atk, dfd = b.get("attacker") or {}, b.get("defender") or {}
    btype = BATTLE_TYPE_ZH.get(b.get("type"), "战役")
    raw_status = b.get("status")
    status = BATTLE_STATUS_ZH.get(raw_status, "胜负未分")
    place = b.get("place") or "地点未知"
    sdate = _fmt_date(b.get("start_date"))
    edate = _fmt_date(b.get("end_date"))
    if raw_status in ("fighting", "ongoing") or edate == "未知":
        lines = [f"{btype}发生于{place}，自{sdate}起交火，目前{status}。"]
    else:
        lines = [f"{btype}发生于{place}，自{sdate}至{edate}，以{status}告终。"]

    for label, side_key, sd in (("攻方", "attacker", atk), ("守方", "defender", dfd)):
        if not sd:
            continue
        is_winner = None
        if raw_status == "attacker_victory":
            is_winner = (side_key == "attacker")
        elif raw_status == "defender_victory":
            is_winner = (side_key == "defender")

        cmd = sd.get("commander") or "未知"
        fname = sd.get("formation_name")
        cmd_part = f"由{cmd}统帅{fname}" if fname else f"由{cmd}统帅"
        bits = [f"{label}为{sd.get('country') or '未知'}，{cmd_part}"]
        bc = _battalion_change(
            sd.get("battalions_start"),
            sd.get("battalions_end"),
            status=raw_status,
            is_winner=is_winner,
            manpower_start=sd.get("manpower_start"),
            dead=sd.get("dead"),
            wounded=sd.get("wounded"),
            demoralized=sd.get("demoralized"),
            condition=sd.get("condition"),
        )
        if bc:
            bits.append(bc)
        ships = sd.get("ships_start")
        if ships is not None:
            s = int(round(ships))
            se = sd.get("ships_end")
            if raw_status in ("fighting", "ongoing"):
                bits.append(f"参战{s}艘（仍在海上交锋）")
            elif se is None or int(round(se)) <= 0:
                if is_winner is False:
                    bits.append(f"参战{s}艘，战后败退脱离海域")
                else:
                    bits.append(f"参战{s}艘")
            elif int(round(se)) < s:
                e = int(round(se))
                if is_winner is False:
                    bits.append(f"参战{s}艘，战后余{e}艘撤离海域")
                else:
                    bits.append(f"参战{s}艘，战后仍可作战者{e}艘")
            else:
                bits.append(f"参战{s}艘")
        mp = _manpower_phrase(sd.get("manpower_start"),
                              sd.get("battalions_start") or sd.get("initial_size"))
        if mp:
            bits.append(mp)
        lines.append("，".join(bits) + "。")

        # 兵种装备与动员选项（全时代军事PM具象锚点）
        u_str = _format_unit_composition(sd.get("unit_composition"), with_anchor=True, limit=3)
        if u_str:
            lines.append(f"  {label}兵种构成：{u_str}。")
        m_ancs = _format_mob_option_anchors(sd.get("mobilization_options"), mode="front", limit=4)
        if m_ancs:
            lines.append(f"  {label}战时保障与作战方式：{'；'.join(m_ancs)}。")

    # 战场临阵态势（battle_condition / naval_condition）
    cond_bits = []
    if b.get("naval"):
        nc = _condition_flavor_text((atk or {}).get("condition") or (dfd or {}).get("condition"),
                                    (atk or {}).get("condition_zh") or (dfd or {}).get("condition_zh"))
        if nc:
            cond_bits.append(f"海况：{nc}")
    else:
        ac = _condition_flavor_text((atk or {}).get("condition"), (atk or {}).get("condition_zh"))
        dc = _condition_flavor_text((dfd or {}).get("condition"), (dfd or {}).get("condition_zh"))
        if ac:
            cond_bits.append(f"攻方{ac}")
        if dc:
            cond_bits.append(f"守方{dc}")
    if cond_bits:
        lines.append("战场态势：" + "；".join(cond_bits) + "。")

    if b.get("war_participants"):
        lines.append("该役所属战争参战方包括：" + "、".join(
            str(x) for x in b["war_participants"][:8]) + "。")
    occ = b.get("occupation") or []
    if occ:
        lines.append("波及州包括：" + "、".join(
            f"{o.get('name') or o.get('state')}（约{round((o.get('fraction') or 0) * 100)}%被占）"
            for o in occ[:4]) + "。")
    return "\n".join(lines)


def _fmt_pop(p, active_laws=None):
    """POP 样本 → 自然语言: 身份/州/生活水平档位/接受度 (省略抽象 POP 桶人数与财富)。"""
    if not p:
        return None
    t = journal.POP_TYPE_NAMES.get(p.get("type"), p.get("type") or "未知职业")
    _sl_note = None
    if p.get("type") == "slaves" and active_laws:
        try:
            import legal_status as _ls
            if _ls.slavery_mode(active_laws):
                t = _ls.slavery_role_label(active_laws)
                _sl_note = _ls.slavery_pop_note("slaves", active_laws)
        except Exception:
            pass
    state = p.get("state_name") or p.get("state") or "未知州"
    if p.get("culture") and p.get("religion"):
        who = f"{p['religion']}{p['culture']}的{t}"
    elif p.get("culture"):
        who = f"{p['culture']}的{t}"
    elif p.get("religion"):
        who = f"{p['religion']}信徒中的{t}"
    else:
        who = t
    bits = [f"{who}居住于{state}"]
    band = journal.sol_band(p.get("sol"))
    if band:
        bits.append(f"生活水平{band}")
    acc = _acceptance_zh(p.get("acceptance_status"))
    if acc:
        bits.append(f"当地接受度为{acc}")
    if _sl_note:
        bits.append(_sl_note)
    return "，".join(bits) + "。"


def _facts_front(m, data):
    battles = _combat_battles(m)
    wars = m.get("player_wars") or []
    goals = m.get("war_goals") or []
    if not battles and not wars:
        return "本年我国无战事记录。"
    by_war = {}
    for g in goals:
        by_war.setdefault(g.get("war"), []).append(g)
    lines = []
    shown_goal_wars = set()
    if battles:
        for b in battles[:3]:
            lines.append(_fmt_battle(b))
            wg = by_war.get(b.get("war")) or []
            if wg and b.get("war") not in shown_goal_wars:
                shown_goal_wars.add(b.get("war"))
                lines.append("战争目的：")
                for line in journal.war_goal_lines(wg):
                    lines.append(f"- {line}")
    if not battles and wars:
        lines.append("本期依战争记录报道我方战事：")
        for w in wars[:2]:
            parties_txt = journal._war_parties_line(w.get("participants") or [])
            status = "已结束" if w.get("ended") else "仍在进行"
            if parties_txt:
                line = f"- 我国参与的战争（{parties_txt}），{status}"
            else:
                ps = [p.get("name") for p in (w.get("participants") or []) if p.get("name")]
                line = f"- 我国参与的战争：{'、'.join(str(x) for x in ps[:8])}，{status}"
            _sd = _fmt_date(w.get("start_date"))
            if _sd and _sd != "未知":
                line += f"，自{_sd}起"
            lines.append(line + "。")
            try:
                wid = int(w.get("id"))
            except (TypeError, ValueError):
                wid = None
            wg = by_war.get(wid) if wid is not None else None
            wg = wg or []
            if wg and wid not in shown_goal_wars:
                shown_goal_wars.add(wid)
                lines.append("战争目的：")
                for line in journal.war_goal_lines(wg):
                    lines.append(f"- {line}")
    # 1.15 起战争支持为 0-100%: 给出主帅支持率与拉锯/僵局判定, 战局态势有据可依
    modern_ws = journal._save_version_at_least(data, 1, 15)
    for w in wars[:2]:
        sup = journal._war_support_lines(w, modern_ws)
        if sup:
            lines.append("- 战争支持：" + "；".join(sup) + "。")
    lines.extend(_law_guide.render_law_group_lines(
        data["active_laws"], ("army", "navy"), prefix="", ctx=data))
    return "\n".join(lines)


def _rank_formations_for_war(formations, battles, peacetime=False,
                             local_state_ids=None, units=None):
    """军团优先级排序：战时优先参战军团 → 本地总部/驻地陆军 → 其余陆军 → 舰队；
    和平年优先本地总部/驻地陆军 → 其余陆军 → 舰队。"""
    battle_fids = set()
    if not peacetime:
        for b in (battles or []):
            for side in ("attacker", "defender"):
                sfid = (b.get(side) or {}).get("formation")
                if sfid is not None and sfid != 4294967295:
                    battle_fids.add(str(sfid))

    local_states = set(local_state_ids or ())
    unit_states_by_fid = {}
    if local_states and units:
        for u in units:
            fid_u = u.get("formation")
            bs = u.get("building_state")
            if fid_u is not None and bs is not None:
                unit_states_by_fid.setdefault(str(fid_u), set()).add(bs)

    def _score(f):
        fid_s = str(f.get("id"))
        flags = set(f.get("flags") or [])
        is_army = (f.get("type") == "army")
        in_battle = (fid_s in battle_fids)
        is_mob = ("is_mobilized" in flags)
        n_notable = len(_notable_mob_option_keys(f.get("active_mobilization_options")))
        has_name = bool(f.get("name"))
        loc = f.get("current_location") or {}
        cur_state = (loc.get("identity")
                     if isinstance(loc, dict) and loc.get("type") == "state" else None)
        in_local_hq = bool(local_states and (
            cur_state in local_states or f.get("supply_hub") in local_states))
        has_local_unit = bool(local_states and (
            unit_states_by_fid.get(fid_s, set()) & local_states))
        local_rank = 0 if in_local_hq else (1 if has_local_unit else 2)
        if peacetime:
            return (
                0 if is_army else 1,
                local_rank,
                -n_notable,
                0 if has_name else 1,
                fid_s,
            )
        return (
            0 if in_battle else 1,
            0 if (is_army and is_mob) else (1 if is_army else 2),
            local_rank,
            -n_notable,
            0 if has_name else 1,
            fid_s,
        )

    return sorted(list(formations or []), key=_score)


def _pick_representative_units(uu, limit=2):
    """从单个军团下挑选至多 limit 个代表营：实编优先、缺编优先、尽量覆盖不同兵种。"""
    if not uu:
        return []

    def _unit_key(u):
        mp = u.get("manpower")
        if mp is None:
            return (1, 0, str(u.get("name") or ""))
        if mp <= 0:
            return (2, 0, str(u.get("name") or ""))
        # 实编中优先展示有缺编的营（0 < mp < 1000），便于呈现缺编比例
        is_under = 0 if mp < 1000 else 1
        return (0, is_under, mp, str(u.get("name") or ""))

    ordered = sorted(uu, key=_unit_key)
    picked = []
    seen_types = set()
    for u in ordered:
        ut = u.get("type") or u.get("type_zh") or ""
        if ut and ut in seen_types:
            continue
        picked.append(u)
        if ut:
            seen_types.add(ut)
        if len(picked) >= limit:
            return picked
    if len(picked) < limit:
        picked_ids = {id(x) for x in picked}
        for u in ordered:
            if id(u) not in picked_ids:
                picked.append(u)
                if len(picked) >= limit:
                    break
    return picked


def _facts_soldier(m, data, peacetime=False):
    soldiers = m.get("soldiers") or []
    civilians = m.get("civilians") or []
    battles = _combat_battles(m)
    lines = []
    if peacetime:
        lines.append("当前我国无战事记录。")
        dom = _garrison_tone(m)
        tone_name, _tone_req = prompt_engine.MAGAZINE_GARRISON_TONES.get(dom, (None, None))
        acc_dom = _acceptance_zh(dom)
        if dom and tone_name and acc_dom:
            lines.append(f"驻地军民关系基调：{tone_name}（当地接受度为{acc_dom}）。")
    local_state_ids = {
        p.get("state") for p in (soldiers[:3] + civilians[:2])
        if isinstance(p, dict) and p.get("state") is not None
    }
    units = m.get("units") or []
    formations = _rank_formations_for_war(
        m.get("formations") or [], battles, peacetime=peacetime,
        local_state_ids=local_state_ids, units=units,
    )
    if formations or units:
        lines.append("我方军团与营：")
        featured_mobs = []
        featured_comp = []
        for f in formations[:1]:
            fname = (f.get("name")
                     or f"第{f.get('ordinal_number')}{'军' if f.get('type') == 'army' else '舰队'}")
            uu = [u for u in units if str(u.get("formation")) == str(f.get("id"))]
            picked = _pick_representative_units(uu, limit=2)
            if picked:
                unames = "、".join(
                    f"{u.get('name')}{_unit_manpower(u.get('manpower'))}"
                    for u in picked)
                tail = f"等共{len(uu)}营" if len(uu) > len(picked) else ""
                line = f"- {fname}：{unames}{tail}"
            else:
                line = f"- {fname}"
            lines.append(line)
            featured_mobs.extend(f.get("active_mobilization_options") or [])
            if f.get("unit_composition") and not featured_comp:
                featured_comp = f["unit_composition"]
        # 兵种装备与战时保障具象锚点（让早期到后期所有军事PM落入营地与阵地描写）
        u_str = _format_unit_composition(featured_comp, with_anchor=True, limit=3)
        if u_str:
            lines.append(f"主力兵种与器械：{u_str}。")
        m_ancs = _format_mob_option_anchors(featured_mobs, mode="front", limit=5)
        if m_ancs:
            lines.append(f"军团战时保障与作战方式：{'；'.join(m_ancs)}。")
    lines.append("我方士兵与军官：")
    if soldiers:
        for p in soldiers[:3]:
            lines.append("- " + _fmt_pop(p))
    else:
        lines.append("（士兵记录较简，按军团与营的番号从容落笔。）")
    ck = next((s.get("culture_key") for s in soldiers if s.get("culture_key")), None)
    blk = _mag_person_names(data, "war_family", [("受访士兵", ck)],
                            soldier=True)
    if blk:
        lines.append(blk)
    battles = _combat_battles(m)
    if not peacetime and battles:
        b = battles[0]
        atk, dfd = b.get("attacker") or {}, b.get("defender") or {}
        player = data.get("player")
        mine = atk if atk.get("country") == player else (dfd if dfd.get("country") == player else None)
        if mine is not None:
            enemy = dfd if mine is atk else atk
            lines.append(
                f"相关战事：我方（{mine.get('country') or player or '未知'}，"
                f"将领{mine.get('commander') or '未知'}）与敌军"
                f"（{enemy.get('country') or '未知'}，将领{enemy.get('commander') or '未知'}）"
                f"在{b.get('place') or '未知地点'}交战，"
                f"战期自{_fmt_date(b.get('start_date'))}至{_fmt_date(b.get('end_date'))}。")
    elif not peacetime and not battles:
        wars = m.get("player_wars") or []
        if wars:
            w = wars[0]
            player = data.get("player") or ""
            pid = data.get("player_country_id")
            ptag = data.get("player_tag") or ""
            parts = journal.disambiguate_war_participants(
                w.get("participants") or [],
                dp_initiator=w.get("dp_initiator"),
                dp_target=w.get("dp_target"),
            )
            me = next((p for p in parts if pid is not None and p.get("id") == pid), None)
            my_side = me.get("side") if me else None
            me_name = (me.get("name") or "") if me else ""
            others = []
            is_cw = False
            if my_side in ("initiator", "target"):
                opp_side = "target" if my_side == "initiator" else "initiator"
                opp_parts = [p for p in parts if p.get("side") == opp_side]
                is_cw = bool(ptag and any(p.get("definition") == ptag for p in opp_parts))
                for p in opp_parts:
                    nm = p.get("name")
                    if nm:
                        others.append(nm)
            else:
                for p in parts:
                    if pid is not None and p.get("id") == pid:
                        continue
                    nm = p.get("name")
                    if not nm:
                        continue
                    if pid is None and nm == player:
                        continue
                    others.append(nm)
            if others:
                opp_str = "、".join(dict.fromkeys(str(x) for x in others))
                if is_cw and me_name and (me_name != player or player in others):
                    lines.append(f"我方（战时称{me_name}）内战对象：{opp_str}。")
                elif is_cw:
                    lines.append(f"我方内战对象：{opp_str}。")
                else:
                    lines.append(f"我方战争对象：{opp_str}。")
    ships = _combat_ships(m)
    if (not peacetime and battles
            and battles[0].get("naval") and ships):
        cid_name = {}
        for b in battles:
            for side in ("attacker", "defender"):
                sd = b.get(side) or {}
                if sd.get("country_id") is not None and sd.get("country"):
                    cid_name[sd["country_id"]] = sd["country"]
        by_c = {}
        for s in ships:
            by_c.setdefault(s.get("country"), []).append(s)
        lines.append("双方舰船：")
        for cid2, ss in by_c.items():
            cname = cid_name.get(cid2, str(cid2))
            names = []
            for s in ss[:5]:
                if s.get("name") and s.get("type_zh"):
                    names.append(f"{s['name']}{s['type_zh']}")
                elif s.get("type_zh"):
                    names.append(f"一艘{s['type_zh']}")
            if names:
                lines.append("- " + cname + "：" + "、".join(names)
                             + ("等" if len(ss) > 5 else ""))
    lines.append("当地平民（" + ("驻军所在州" if peacetime else "战场/驻军所在州") + "居民）：")
    _sol_laws = data.get("active_laws") or []
    if civilians:
        for p in civilians[:2]:
            lines.append("- " + _fmt_pop(p, active_laws=_sol_laws))
    else:
        lines.append("（驻地平民记录较简，按驻地情形从容落笔。）")
    _fl = _mag_flavor_block(m, [s.get("state") for s in soldiers[:3]]
                            + [c.get("state") for c in civilians[:2]], data)
    if _fl:
        lines.append("【州情速写】")
        lines.extend(_fl)
    return "\n".join(lines)


def _facts_garrison(m, data):
    """和平年「驻地与训练」: 军团/营、士兵POP与驻地平民, 不含战役。"""
    return _facts_soldier(m, data, peacetime=True)


def _mag_person_names(data, article_key, roles, soldier=False, genders=None,
                      fixed_last=None):
    """生成「人物名单（姓名已给定）」提示块。
    roles: [(角色名, culture_key|None)]; 种子按 (年|国名|文章|角色) 播种,
    同一角色在同年各板块间姓名一致, 保证跨板块连续性。
    soldier=True: 士兵文章, 军人/军官角色强制男名池, 其余角色不应用法律概率
    (维持合并池现行为); 否则女性概率按现行女权法律 (data["women_law"]) 调整。
    genders: {角色: "male"/"female"} 显式强制性别 (如 长子/幼女 等自带性别的角色)。
    fixed_last: 所有角色共用同一固定姓 (如大臣之家子女随受访大臣姓)。"""
    try:
        from journal_save import person_names_block, women_law_female_pct
    except Exception:
        return ""
    seed = f"{data.get('year')}|{data.get('player')}|magazine|{article_key}"
    female_pct = None
    genders = dict(genders or {})
    if soldier:
        for role, _ck in roles:
            if "士兵" in role or "军官" in role:
                genders.setdefault(role, "male")
    else:
        female_pct = women_law_female_pct(data.get("women_law"))
    return person_names_block(seed, roles, female_pct=female_pct, genders=genders,
                              fixed_last=fixed_last)


def _facts_homefront(m, data):
    fam = m.get("families") or []
    soldiers = m.get("soldiers") or []
    _hf_laws = data.get("active_laws") or []
    lines = ["后方家庭（士兵同州的平民）："]
    if fam:
        for p in fam[:3]:
            lines.append("- " + _fmt_pop(p, active_laws=_hf_laws))
        if any(p.get("type") == "slaves" for p in fam[:3]):
            try:
                import legal_status as _ls
                lines.extend(_ls.slavery_article_facts(
                    _hf_laws,
                    enacted=data.get("laws_enacted"),
                    repealed=data.get("laws_repealed"),
                    year=data.get("year"),
                    include_unchanged_note=True,
                ))
            except Exception:
                pass
    else:
        lines.append("（暂无与士兵同州的平民记录。）")
    if soldiers:
        st = list(dict.fromkeys(
            str(s.get("state_name") or s.get("state"))
            for s in soldiers[:3] if s.get("state_name") or s.get("state")))
        if st:
            lines.append("士兵所在州：" + "、".join(st) + "。")
    ck = next((p.get("culture_key") for p in fam if p.get("culture_key")), None)
    blk = _mag_person_names(data, "war_family", [("留守军属", ck)],
                            soldier=True)
    if blk:
        lines.append(blk)
    _fl = _mag_flavor_block(m, [p.get("state") for p in fam[:3]], data)
    if _fl:
        lines.append("【州情速写】")
        lines.extend(_fl)
    return "\n".join(lines)


def _facts_aftermath(m, data):
    ws = m.get("war_states") or []
    lines = []
    if ws:
        lines.append("受战争影响或驻军所在地的州（荒废度/污染程度）：")
        for s in ws[:4]:
            bits = [f"{s.get('name') or '未知州'}"]
            dev = s.get("devastation")
            pol = s.get("pollution")
            eff_pol = s.get("pollution_effective")
            if isinstance(dev, (int, float)) and dev > 0:
                bits.append(f"荒废度{journal._devastation_band(dev)}")
            if isinstance(pol, (int, float)) and pol > 0:
                if (isinstance(eff_pol, (int, float))
                        and (s.get("pollution_reduction_pct") or 0) > 0
                        and pol >= 5):
                    bits.append(f"工业烟尘{journal._pollution_band(pol)}"
                                f"（经治理实际影响{journal._pollution_band(eff_pol)}）")
                else:
                    bits.append(f"污染{journal._pollution_band(pol)}")
            if s.get("top_culture"):
                bits.append(f"主要文化为{s['top_culture']}")
            lines.append("- " + "，".join(bits) + "。")
    else:
        lines.append("（本年度无已记录战事的州份）")
    wars = m.get("player_wars") or []
    if wars:
        for w in wars[:2]:
            w_parts = journal.disambiguate_war_participants(
                w.get("participants") or [],
                dp_initiator=w.get("dp_initiator"),
                dp_target=w.get("dp_target"),
            )
            w_eff = dict(w, participants=w_parts)
            parties_txt = journal._war_parties_line(w_parts)
            bits = []
            cas = w.get("casualties_total")
            wnd = w.get("wounded_total")
            if isinstance(cas, (int, float)):
                bits.append(f"阵亡及失踪约{_fmt_int(cas * 100000)}人")
            if isinstance(wnd, (int, float)):
                bits.append(f"负伤约{_fmt_int(wnd * 100000)}人")
            if bits:
                if parties_txt:
                    lines.append(f"- {parties_txt}一役累计" + "，".join(bits) + "。")
                else:
                    parts = list(dict.fromkeys(
                        p.get("name") for p in w_parts if p.get("name")))
                    lines.append(f"- 参战方{'、'.join(str(x) for x in parts[:6])}的战争累计"
                                 + "，".join(bits) + "。")
            sup = journal._war_support_lines(
                w_eff, journal._save_version_at_least(data, 1, 15))
            if sup:
                lines.append("- 战争支持：" + "；".join(sup) + "。")
    battles = _combat_battles(m)
    if battles:
        for b in battles[:2]:
            atk, dfd = b.get("attacker") or {}, b.get("defender") or {}
            mc = _morale_change(atk.get("morale_start"), atk.get("morale_end"))
            md = _morale_change(dfd.get("morale_start"), dfd.get("morale_end"))
            if mc or md:
                bits = []
                if mc:
                    bits.append(f"攻方（{atk.get('country') or '未知'}）" + mc)
                if md:
                    bits.append(f"守方（{dfd.get('country') or '未知'}）" + md)
                lines.append(f"- {b.get('place') or '地点未知'}一役，" + "，".join(bits) + "。")
    # 战地医疗与破坏性兵器余波（化学武器、火焰喷射器、攻城炮、战地医院、急救等）
    af_mobs = []
    af_units = set()
    for b in battles[:3]:
        for side in ("attacker", "defender"):
            sd = b.get(side) or {}
            af_mobs.extend(sd.get("mobilization_options") or [])
            for uc in (sd.get("unit_composition") or []):
                if isinstance(uc, dict) and uc.get("type"):
                    af_units.add(uc["type"])
    for f in (m.get("formations") or []):
        af_mobs.extend(f.get("active_mobilization_options") or [])
        for uc in (f.get("unit_composition") or []):
            if isinstance(uc, dict) and uc.get("type"):
                af_units.add(uc["type"])
    af_ancs = _format_mob_option_anchors(af_mobs, mode="aftermath", limit=4)
    uf = _load_military_flavor().get("combat_unit_types") or {}
    for tk in ("combat_unit_type_siege_artillery", "combat_unit_type_heavy_tank"):
        if tk in af_units:
            info = uf.get(tk) or {}
            anc = (info.get("aftermath_anchor") or "").strip()
            if anc:
                af_ancs.append(f"{info.get('name', tk)}（{anc}）")
    if af_ancs:
        lines.append("战地救护与兵器余波：" + "；".join(af_ancs) + "。")
    civ = m.get("civilians") or []
    ck = next((c.get("culture_key") for c in civ if c.get("culture_key")), None)
    blk = _mag_person_names(data, "war_family", [("战区平民代表", ck)],
                            soldier=True)
    if blk:
        lines.append(blk)
    _fl = _mag_flavor_block(m, [s.get("id") for s in ws[:4]], data, include_famine=True)
    if _fl:
        lines.append("【州情速写】")
        lines.extend(_fl)
    return "\n".join(lines)


def _is_cabinet_leader_ruler(g, ruler, data=None):
    """判定执政利益集团领袖是否即国家元首本人 (同时按 leader_id 与姓名双重校验)。"""
    if not isinstance(g, dict):
        return False
    ruler = ruler or {}
    data = data or {}
    ruler_ids = {
        str(x).strip()
        for x in (ruler.get("id"), data.get("ruler_id"))
        if x is not None and str(x).strip()
    }
    lid = g.get("leader_id")
    if lid is not None and str(lid).strip() in ruler_ids:
        return True
    lname = str(g.get("leader_name") or "").strip()
    if not lname:
        return False
    title = str(ruler.get("title") or "").strip()
    rnames = set()
    for raw in (ruler.get("name"), ruler.get("full_name"), data.get("ruler"), data.get("ruler_name")):
        s = str(raw or "").strip()
        if not s:
            continue
        rnames.add(s)
        if title and s.startswith(title) and len(s) > len(title):
            rnames.add(s[len(title):].strip())
    if title and ruler.get("name"):
        rnames.add(title + str(ruler["name"]).strip())
    cand_variants = {lname}
    if title and lname.startswith(title) and len(lname) > len(title):
        cand_variants.add(lname[len(title):].strip())
    return bool(cand_variants & rnames)


def _facts_minister(m, data):
    cab = m.get("cabinet") or []
    ruler = m.get("ruler") or {}
    names = journal.chamber_names(data)
    total = journal.upper_house_seats((data or {}).get("pop"))
    seats = journal.ig_seat_map(journal.active_interest_groups((data or {}).get("interest_groups")), total)
    lines = []
    if ruler and ruler.get("name"):
        line = (f"统治者{ruler['name']}，头衔{ruler.get('title') or '未知'}，"
                f"意识形态{ruler.get('ideology') or '意识形态未知'}")
        if ruler.get("company"):
            line += f"，兼任{ruler['company']}总裁"
        lines.append(line + "。")
    lines.append("执政利益集团（内阁大臣来源）：")
    for g in cab[:4]:
        ig_nm = journal.ig_zh(g.get("name"), g.get("definition"))
        bits = []
        if _is_cabinet_leader_ruler(g, ruler, data):
            rnm = g.get("leader_name") or ruler.get("name") or "统治者"
            bits.append(f"由统治者{rnm}本人兼任该集团领袖")
        elif g.get("leader_name"):
            bits.append(f"大臣{g['leader_name']}")
        else:
            bits.append("姓名未知")
        bits.append(f"来自{ig_nm}")
        if g.get("leader_ideology"):
            bits.append(f"意识形态为{g['leader_ideology']}")
        if journal.ig_seat_text(g, seats, names["upper"]):
            bits.append(journal.ig_seat_text(g, seats, names["upper"]))
        if g.get("leader_home_region"):
            bits.append(f"家乡在{g['leader_home_region']}")
        lines.append("- " + "，".join(bits) + "。")
    return "\n".join(lines) or "暂无执政集团数据。"


def _facts_decrees(m, data):
    lines = []
    coup_line = journal.coup_fact_line(data.get("coup"), style="magazine")
    if coup_line:
        lines.append(coup_line)
    if data.get("laws_enacted"):
        lines.append("本年新施行法律：" + "；".join(
            _law_guide.render_law_note(str(x), ctx=data) for x in data["laws_enacted"]))
    if data.get("laws_repealed"):
        lines.append("本年废除法律：" + "；".join(
            _law_guide.render_law_note(str(x), ctx=data) for x in data["laws_repealed"]))
    try:
        import legal_status as _ls
        lines.extend(_ls.slavery_article_facts(
            data.get("active_laws"),
            enacted=data.get("laws_enacted"),
            repealed=data.get("laws_repealed"),
            year=data.get("year"),
            only_changes=True,
        ))
    except Exception:
        pass
    if data.get("laws_in_progress"):
        lines.append("立法进行中：" + "；".join(
            f"{_law_guide.render_law_note(str(x.get('law')), ctx=data)}（{x.get('phase_zh') or '进行中'}）"
            for x in data["laws_in_progress"][:4]))
    ruler = m.get("ruler") or {}
    if ruler.get("activity"):
        lines.append(f"统治者活动：{journal._normalize_ruler_activity(ruler['activity'])}")
    igs = journal.active_interest_groups(data.get("interest_groups"))
    if igs:
        names = journal.chamber_names(data)
        total = journal.upper_house_seats(data.get("pop"))
        seats = journal.ig_seat_map(igs, total)
        ig_bits = []
        for g in igs[:6]:
            seat = journal.ig_seat_text(g, seats, names["upper"])
            ig_bits.append(f"{journal.ig_zh(g.get('name'), g.get('definition'))}"
                           f"（{seat}）" if seat
                           else journal.ig_zh(g.get('name'), g.get('definition')))
        lines.append("利益集团力量格局：" + "、".join(ig_bits) + "。")
    if journal.has_elections(data):
        names = journal.chamber_names(data)
        election = data.get("election") or {}
        lower = journal.legislature_seats(data.get("pop"))
        seats = journal.party_seat_map(election.get("parties"), lower)
        party_bits = journal.election_party_parts(election, seats)
        if party_bits:
            when = journal.election_day_zh(election.get("last_election"))
            head = f"{names['lower']}共{lower}席"
            if when:
                head += f"（{when}选举）"
            lines.append(head + "：" + "、".join(party_bits) + "。")
    # 本报告年新增修正案素材 (既有附则只进程序端附刊, 不进新闻素材), 无则省
    lines.extend(journal.amendment_fact_lines(data, only_new=True))
    _bur_dec = _law_guide.render_bureaucracy_card(data.get("active_laws"), mode="compact")
    if _bur_dec:
        lines.append(_bur_dec + "。")
    return "\n".join(lines)


def _facts_household(m, data):
    elites = m.get("elites") or []
    cap = data.get("capital") or "未知"
    lines = [f"首都{cap}的上层人家："]
    for p in elites[:3]:
        lines.append("- " + _fmt_pop(p))
    # 大臣之家的子女与受访大臣同姓: 优先取非元首本人的首位执政集团大臣
    surname, minister_ck = None, None
    try:
        from journal_save import surname_from_name
        ruler = m.get("ruler") or {}
        cab_list = list(m.get("cabinet") or [])
        non_ruler_cab = [g for g in cab_list if not _is_cabinet_leader_ruler(g, ruler, data)]
        for g in (non_ruler_cab or cab_list):
            nm = g.get("leader_name")
            if not nm:
                continue
            minister_ck = g.get("leader_culture_key")
            surname = surname_from_name(nm, minister_ck,
                                        raw_last=g.get("leader_last_name"))
            break
    except Exception:
        surname, minister_ck = None, None
    ck = (minister_ck
          or next((p.get("culture_key") for p in elites
                   if p.get("culture_key")), None))
    blk = _mag_person_names(data, "court_household",
                            [("府中长子", ck), ("府中次子", ck), ("府中幼女", ck)],
                            genders={"府中长子": "male", "府中次子": "male",
                                     "府中幼女": "female"},
                            fixed_last=surname)
    if blk:
        lines.append(blk)
    _bur_court = _law_guide.render_bureaucracy_card(data.get("active_laws"), mode="court")
    if _bur_court:
        lines.append(_bur_court)
    _fl = _mag_flavor_block(m, [p.get("state") for p in elites[:3]], data)
    if _fl:
        lines.append("【州情速写】")
        lines.extend(_fl)
    return "\n".join(lines)


def _facts_regime(m, data):
    lines = [
        f"政体为{data.get('govt') or '未知'}。",
    ]
    coup_line = journal.coup_fact_line(data.get("coup"), style="magazine")
    if coup_line:
        lines.append(coup_line)
    rp = data.get("radicals_pct")
    lp = data.get("loyalists_pct")
    pol_bits = []
    if rp is not None and rp:
        pol_bits.append(f"激进派约占人口{rp}%")
    if lp is not None and lp:
        pol_bits.append(f"效忠派约占人口{lp}%")
    if pol_bits:
        lines.append("、".join(pol_bits) + "。")
    movs = data.get("political_movements") or []
    if movs:
        try:
            import movement_slogans as _ms
        except Exception:
            _ms = None
        active_laws = data["active_laws"]
        shown = list(movs[:3])
        shown_ids = {mv.get("id") for mv in shown if isinstance(mv, dict) and mv.get("id") is not None}
        if _ms:
            for mv in movs[3:]:
                if (isinstance(mv, dict) and mv.get("id") not in shown_ids
                        and (mv.get("is_new_this_year") and mv.get("type") in _ms.HIGH_DRAMA_NEW_MOVEMENTS)):
                    shown.append(mv)
                    break
        lines.append("主要政治运动：")
        for idx_m, mv in enumerate(shown):
            if not isinstance(mv, dict):
                continue
            nm = mv.get("name") or mv.get("type") or "未知运动"
            if mv.get("ideology"):
                nm = f"由{mv['ideology']}发起的{nm}"
            new_tag = _ms.describe_movement_new_tag(mv) if _ms else ""
            if new_tag:
                nm = f"{new_tag}：{nm}"
            bits = []
            if isinstance(mv.get("support_pct"), (int, float)):
                bits.append(f"支持度约{mv['support_pct']:.1f}%")
            if mv.get("supporters"):
                bits.append(f"支持者约{mv['supporters'] / 10000:.1f}万人")
            tier = mv.get("activism") or "消极"
            if tier == "武斗":
                line = f"- {nm}引发了街头暴力冲突"
            elif tier == "抗议":
                line = f"- {nm}引发了街头抗议"
            elif tier == "不满":
                line = f"- {nm}引发部分群众不满"
            else:
                line = f"- {nm}"
            if bits:
                line += ("：" if tier == "消极" else "，") + "，".join(bits)
            if _ms:
                _n_st = len(data.get("states") or []) or None
                _geo = _ms.describe_movement_geography(mv, state_count=_n_st)
                if _geo:
                    line += f"；{_geo}"
                g_stance = _ms.describe_govt_stance(mv, active_laws)
                if g_stance:
                    line += f"；{g_stance}"
                tension = _ms.describe_movement_tension(mv)
                yoy = _ms.describe_movement_yoy(mv) if not tension else ""
                if tension:
                    line += f"；{tension}"
                elif yoy:
                    line += f"；{yoy}"
                ld_txt = _ms.describe_movement_leaders(mv, compact=True)
                evs = _ms.format_movement_events(mv, limit=1)
                if ld_txt:
                    line += f"；{ld_txt}"
                elif evs:
                    line += f"；近期动态：{evs[0]}"
                if idx_m == 0 or tier in ("抗议", "武斗") or mv.get("managed_status") == "suppressed":
                    try:
                        _msl = _ms.format_movement_slogan_line(
                            mv, data, max_count=1, seed_tag="magazine_regime", inline=True)
                        if _msl:
                            line += _msl
                    except Exception:
                        pass
            lines.append(line)
    return "\n".join(lines)


def _facts_migrants(m, data):
    pkg = m.get("migration_pkg") or {}
    if pkg.get("migrants_lines"):
        lines = list(pkg["migrants_lines"])
        ck = pkg.get("focus_culture_key")
        blk = _mag_person_names(data, "migration_change", [("移民代表", ck)])
        if blk:
            lines.append(blk)
        sids = [pkg.get("focus_state_id")] if pkg.get("focus_state_id") is not None else []
        _fl = _mag_flavor_block(m, sids, data, include_famine=True)
        if _fl:
            lines.append("【州情速写】")
            lines.extend(_fl)
        return "\n".join(lines)
    return "本年无本国州份迁出记录。"


def _facts_transformed(m, data):
    pkg = m.get("migration_pkg") or {}
    tr = pkg.get("transformed") or {}
    if tr.get("lines"):
        lines = list(tr["lines"])
        ck = tr.get("culture_key")
        blk = _mag_person_names(data, "migration_change", [("职业转变者代表", ck)])
        if blk:
            lines.append(blk)
        sids = [tr.get("state_id")] if tr.get("state_id") is not None else []
        _fl = _mag_flavor_block(m, sids, data)
        if _fl:
            lines.append("【州情速写】")
            lines.extend(_fl)
        return "\n".join(lines)
    return "本年各地职业构成平稳，暂未见显著跨行当流动。"


def _facts_assimilation(m, data):
    pkg = m.get("migration_pkg") or {}
    asim = pkg.get("assimilation") or {}
    if asim.get("lines"):
        lines = list(asim["lines"])
        ck = asim.get("culture_key")
        blk = _mag_person_names(data, "migration_change", [("改信者代表", ck)])
        if blk:
            lines.append(blk)
        _fl = _mag_flavor_block(m, asim.get("state_ids") or [], data)
        if _fl:
            lines.append("【州情速写】")
            lines.extend(_fl)
        return "\n".join(lines)
    return "（本年暂未见显著改信或同化记录。）"


def _facts_newhome(m, data):
    pkg = m.get("migration_pkg") or {}
    nh = pkg.get("newhome") or {}
    if nh.get("lines"):
        lines = list(nh["lines"])
        pc = data.get("pop_cultures") or []
        if pc:
            lines.append("全国文化构成：" + "、".join(
                f"{c.get('name')}约{c.get('pct')}%" for c in pc[:5]))
        ck = nh.get("culture_key") or pkg.get("focus_culture_key")
        blk = _mag_person_names(data, "migration_change", [("移居家庭代表", ck)])
        if blk:
            lines.append(blk)
        sids = [nh.get("state_id")] if nh.get("state_id") is not None else []
        _fl = _mag_flavor_block(m, sids, data)
        if _fl:
            lines.append("【州情速写】")
            lines.extend(_fl)
        return "\n".join(lines)
    return "（本年暂未见显著新家园移居记录。）"


def _mag_flavor_block(m, sids, data=None, include_famine=False):
    """按州 id 列表取州情速写行 (去重), 压成单段。
    data 提供时按文风档位现代化 (低档保留文言, 高档换现代白话)。
    include_famine=False (默认) 时过滤饥荒行，仅在写到该地区主场景时显式开启。"""
    out = []
    seen = set()
    sf = {str(k): v for k, v in (m.get("state_flavors") or {}).items()}
    for sid in sids or []:
        if sid is None:
            continue
        f = sf.get(str(sid))
        if not f:
            continue
        for ln in f.get("lines") or []:
            if ln not in seen:
                seen.add(ln)
                out.append(ln)
        if out:
            break
    if out and data is not None:
        out = journal._state_flavor_lines_for_tier(out, data, include_famine=include_famine)
    elif out and not include_famine:
        out = [ln for ln in out if not journal._STATE_FLAVOR_FAMINE_RE.match(str(ln or ""))]
    para = journal._state_flavor_paragraph(out) if out else ""
    return [para] if para else []


STATE_FLAVOR_RULE = (
    "附送的地方路网、市政风貌、识字水准与教俗风土，"
    "化入沿途行旅所见、街巷器物、官府告示与邻里谈吐之中，随场景流转自然带出。"
)

def _currency_rule(data, article_key=None):
    """货币书写规则 (正向, 只列与本文相关的币种)。"""
    base = data.get("currency") or journal.DEFAULT_CURRENCY
    units = [base]
    extra = ((data.get("magazine") or {}).get(article_key) or {}).get("units") or []
    for u in extra:
        if u and u != base and u not in units:
            units.append(u)
    segs = "、".join(units)
    return (f"货币口径：文中金额统一采用{segs}的主辅币体系，数额依循本期所记。"
            if units else "货币口径：文中金额依循本期所记。")


def _article_has_flavor(data, article_key, section_key=None):
    m = data.get("magazine") or {}
    art = m.get(article_key) or {}
    sf = art.get("state_flavor") or {}
    if article_key in POOL:
        if section_key is not None:
            return bool(sf.get(section_key))
        return any(sf.get(k) for k in sf)
    return bool(m.get("state_flavors"))


def render_facts(article_key, section_key, data):
    m = data.get("magazine") or {}
    if article_key in POOL:
        art = m.get(article_key) or {}
        secs = art.get("sections") or {}
        base = (secs.get(section_key)
                or "（本板块数据不足，请据已知事实含蓄写作或略去。）")
        fl = ((art.get("state_flavor") or {}).get(section_key)) or []
        if fl:
            # 州情速写按文风档位现代化 (低档保留文言, 高档换现代白话), 与报纸同口径;
            # 仅主定调首节 (lead) 附带当地饥荒背景，避免同一专题多小节重复刷屏。
            fl = journal._state_flavor_lines_for_tier(
                fl, data, include_famine=(section_key == "lead"))
            para = journal._state_flavor_paragraph(fl)
            if para:
                base = base.rstrip("\n") + "\n\n【州情速写】\n" + para
        if article_key in _CRIME_KEYS and _crime_player_driven(data, article_key):
            pb = _crime_player_material_block(data, article_key)
            if pb and "【玩家侦办与审理实录】" not in base:
                base = base.rstrip("\n") + "\n\n" + pb
        return base
    fn = {
        "front": lambda: _facts_front(m, data),
        "garrison": lambda: _facts_garrison(m, data),
        "soldier": lambda: _facts_soldier(
            m, data, peacetime=not bool(m.get("player_at_war"))),
        "homefront": lambda: _facts_homefront(m, data),
        "aftermath": lambda: _facts_aftermath(m, data),
        "minister": lambda: _facts_minister(m, data),
        "decrees": lambda: _facts_decrees(m, data),
        "household": lambda: _facts_household(m, data),
        "regime": lambda: _facts_regime(m, data),
        "migrants": lambda: _facts_migrants(m, data),
        "transformed": lambda: _facts_transformed(m, data),
        "assimilation": lambda: _facts_assimilation(m, data),
        "newhome": lambda: _facts_newhome(m, data),
    }[section_key]
    return fn()


# ---------------------------------------------------------------------------
# 提示词构建
# ---------------------------------------------------------------------------

def _voice(data):
    """政体 → 杂志基调 (战时视角已解耦至 style.GOVT_WAR_LENS，告别和平年标点硬切)。"""
    m = data.get("magazine") or {}
    at_war = m.get("player_at_war")
    if _STYLE_SYSTEM == "dynamic":
        return style.resolve_magazine_voice(data, at_war=bool(at_war))
    cat = style.govt_category(data)
    if style.dop_law(data) in style.TOTALITARIAN_DOPS:
        prompt = style.TOTALITARIAN_STYLES[
            style.totalitarian_flavor(data)]["mag_voice"]
    else:
        prompt = style._strip_name_guide(
            style.GOVT_PROMPTS.get(cat, style.GOVT_PROMPTS["other"]))
    if at_war:
        war_lens = style.GOVT_WAR_LENS.get(cat) or style.GOVT_WAR_LENS["other"]
        prompt = f"{prompt}\n{war_lens}"
    return prompt


def _intro_framework(data):
    """导言用「本期大势提要」: 把杂志数据里的大势事实压缩成几行。"""
    m = data.get("magazine") or {}
    battles = _combat_battles(m)
    wars = m.get("player_wars") or []
    lines = []
    if battles:
        b = battles[0]
        atk = (b.get("attacker") or {}).get("country") or "未知"
        dfd = (b.get("defender") or {}).get("country") or "未知"
        lines.append(
            f"本年度爆发战役{len(battles)}场（最近一场：{b.get('place') or '未知地点'}，"
            f"{_fmt_date(b.get('start_date'))}起，{atk}对{dfd}，"
            f"{BATTLE_STATUS_ZH.get(b.get('status'), '胜负未分')}）。")
    ongoing = [w for w in wars if not w.get("ended")]
    if ongoing:
        war_descs = []
        for w in ongoing[:2]:
            ptxt = journal._war_parties_line(w.get("participants") or [])
            if ptxt:
                war_descs.append(ptxt)
        if war_descs:
            lines.append("我国当前正处于战事之中：" + "；".join(war_descs) + "。")
        else:
            names = list(dict.fromkeys(
                str(p.get("name")) for w in ongoing
                for p in (w.get("participants") or []) if p.get("name")))
            if names:
                lines.append("我国参与进行中的战争，参战方：" + "、".join(names[:8]) + "。")
    elif not battles:
        lines.append("本年度国内太平无战事。")
    if data.get("laws_enacted"):
        lines.append("本年新施行法律：" + "、".join(
            journal.law_zh(str(x)) for x in data["laws_enacted"][:4]) + "。")
    elif data.get("laws_in_progress"):
        lines.append("本年立法进行中：" + "、".join(
            journal.law_zh(str(x.get("law")))
            for x in data["laws_in_progress"][:3]) + "。")
    ams = journal.amendment_fact_lines(data, only_new=True)
    if ams:
        lines.append("；".join(a.replace("- ", "", 1) for a in ams))
    ruler = m.get("ruler") or {}
    if ruler.get("name") and ruler.get("activity"):
        lines.append(
            f"统治者{ruler['name']}的活动："
            f"{journal._normalize_ruler_activity(ruler['activity'])}。")
    pool_keys = set((m.get("pool") or {}).get("picked") or [])
    pool_keys |= set((m.get("pool") or {}).get("fallback") or [])
    migs = m.get("migrations") or []
    if migs and "migration_change" in pool_keys:
        lines.append(f"本年度本国各州有{len(migs)}条人口迁移记录。")
    convs = m.get("conversions") or []
    if convs and "migration_change" in pool_keys:
        lines.append(f"境内有{len(convs)}处群体正经历改信或文化同化。")
    fiscal = data.get("fiscal") or {}
    pct = fiscal.get("balance_pct_gdp")
    if isinstance(pct, (int, float)):
        if pct > 0:
            lines.append(f"国家财政盈余，占GDP{pct:.1f}%。")
        elif pct < 0:
            lines.append(f"国家财政赤字，占GDP{abs(pct):.1f}%。")
        else:
            lines.append("国家财政收支相抵。")
    return "\n".join(lines) or "（本年度以国内寻常世态为主）"


def _intro_article_preview(data):
    """导言用三篇特稿预告: 文章标题 (预生成/默认) + 主题。"""
    arts = _build_article_list(data)
    pre = (((data.get("magazine") or {}).get("pool") or {})
           .get("article_titles") or {})
    marks = "①②③④⑤"
    parts = []
    for i, a in enumerate(arts, 1):
        title = pre.get(a["key"]) or a.get("default_title") or a["key"]
        theme = a.get("theme") or ""
        mark = marks[i - 1] if i <= len(marks) else f"{i}."
        parts.append(f"{mark}《{title}》" + (f"（{theme}）" if theme else ""))
    return " ".join(parts)


def _generate_article_titles(data, cfg):
    """一期文章标题预生成 (一次 LLM 调用, 按文章顺序每行一个)。"""
    articles = _build_article_list(data)
    m = data.get("magazine") or {}
    guide = style.resolve_magazine_title_guide(data)
    voice = _voice(data)
    theme_lines = []
    for i, a in enumerate(articles):
        theme = a.get("theme") or a.get("default_title") or a["key"]
        fg = (m.get(a["key"]) or {}).get("focus_good")
        if fg:
            theme = f"{theme}（主角商品：{fg}）"
        theme_lines.append(f"{i + 1}. {theme}")
    themes = "\n".join(theme_lines)
    sys_msg = (
        "你是杂志的特稿编辑。本刊基调:\n" + voice + "\n\n"
        + guide + "\n"
        "为本期每篇特稿各拟一个简体中文正式标题，每个标题 24 字以内，与主题贴合；每行一个标题，直接写出题名。"
    )
    user_msg = (f"本刊《{style.derive_magazine_name(data)}》。"
                f"本期{len(articles)}篇特稿主题:\n{themes}")
    msgs = [{"role": "system", "content": sys_msg},
            {"role": "user", "content": user_msg}]
    text = journal.call_deepseek(msgs, cfg).strip()
    cands = [journal.clean_number_spaces(
                 re.sub(r"^[①②③④⑤\d]+[.、)]?\s*", "", ln).strip("《》 \t"))
             for ln in text.splitlines() if ln.strip()]
    out = {}
    for i, a in enumerate(articles):
        fallback = a.get("default_title") or a.get("title") or a["key"]
        cand = cands[i] if i < len(cands) else ""
        out[a["key"]] = cand if 2 <= len(cand) <= 24 else fallback
    return out


def _lead_digest(text, limit=200, tail=100):
    """精炼前节脉络摘要 (前缀 + 结尾), 用于承接而不诱发整段复读。"""
    t = re.sub(r"[#*_>`~\-]", " ", text or "")
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) <= limit + tail:
        return t
    head = t[:limit].rstrip("，。；：、 ")
    tail_t = t[-tail:].lstrip("，。；：、 ")
    if len(head) + len(tail_t) + 3 >= len(t):
        return t
    return head + "……" + tail_t


def _lead_bridge_digest(lead_text, article, data):
    """非罪案长特稿的结构化【开篇线索】(纯程序由数据层提取实体锚点，不摘录开篇原文修辞以根治跨节复读)。"""
    m = (data or {}).get("magazine") or {}
    akey = article.get("key") or ""
    art_data = m.get(akey) or {}
    anchors = []

    if akey == "shelf":
        if art_data.get("focus_good"):
            anchors.append(f"主角商品：{art_data['focus_good']}")
    elif akey == "multinational":
        comp = art_data.get("company") or {}
        if isinstance(comp, dict) and comp.get("name"):
            hq = comp.get("hq_state") or ""
            anchors.append(f"跨国公司：{comp['name']}" + (f"（总部位于{hq}）" if hq else ""))
    elif akey == "voting":
        if art_data.get("focus_state"):
            anchors.append(f"探访州：{art_data['focus_state']}")
    elif akey == "migration_change":
        mpkg = m.get("migration_pkg") or {}
        if mpkg.get("focus_state_name"):
            anchors.append(f"主迁入州：{mpkg['focus_state_name']}")
        if mpkg.get("focus_culture_zh"):
            anchors.append(f"聚焦族群：{mpkg['focus_culture_zh']}")
    elif akey == "war_family":
        at_war = m.get("player_at_war")
        if at_war:
            bts = _combat_battles(m)
            if bts and isinstance(bts[0], dict):
                b0 = bts[0]
                loc = b0.get("state") or b0.get("province") or ""
                if loc:
                    anchors.append(f"交战地界：{loc}")
        else:
            gar = m.get("garrison") or {}
            if isinstance(gar, dict) and gar.get("state"):
                anchors.append(f"驻军州：{gar['state']}")
    elif akey == "court_household":
        ministers = m.get("ministers") or []
        if ministers and isinstance(ministers[0], dict):
            mn = ministers[0].get("name") or ""
            ig = ministers[0].get("ig") or ""
            if mn:
                anchors.append(f"受访执政领袖：{mn}" + (f"（{ig}）" if ig else ""))

    # 从首节结构化事实中提取核心客观锚点（地名/人物/商品/疫病/法律），绝不摘录开篇生成正文
    lead_sec_key = (article.get("sections") or [{}])[0].get("key")
    lead_facts = ""
    if lead_sec_key:
        if akey in POOL:
            lead_facts = (art_data.get("sections") or {}).get(lead_sec_key) or ""
        else:
            try:
                lead_facts = render_facts(akey, lead_sec_key, data) or ""
            except Exception:
                lead_facts = ""

    _ANCHOR_PATTERNS = (
        r"(?:记者本次探访|主报道州：|探访州：|案发州：|疫病名称：|首发地：|最重疫区：|"
        r"海外属地：|本篇主角商品：|主角铁路：|枢纽州：|跨国公司：|执政党：|"
        r"现行权力分配法：|上届大选：|下届大选：)[^\n。；]{1,60}",
        r"(?:本文涉事人物姓名|代表人物|旅途人物|士兵主角|受访领袖)[：:][^\n。；]{1,60}",
    )
    seen = set(anchors)
    for ln in (lead_facts or "").splitlines():
        s = ln.strip().lstrip("-• ").strip()
        if not s or s.startswith("【"):
            continue
        if len(anchors) >= 4:
            break
        if any(s.startswith(p) for p in (
            "记者本次探访", "现行权力分配法",
            "本篇主角", "疫病", "海外属地", "主角铁路", "跨国公司",
            "枢纽州", "上届大选", "受访人物", "本文涉事人物",
        )):
            piece = s.split("。", 1)[0].strip()
            if 4 <= len(piece) <= 90 and piece not in seen:
                anchors.append(piece)
                seen.add(piece)
                continue
        for pat in _ANCHOR_PATTERNS:
            m_hit = re.search(pat, s)
            if m_hit:
                piece = m_hit.group(0).strip()
                if piece not in seen:
                    anchors.append(piece)
                    seen.add(piece)
                    break

    cap = (data or {}).get("capital") or ""
    yr = (data or {}).get("year") or ""
    player = (data or {}).get("player") or ""
    govt_zh = (data or {}).get("govt") or ""
    full_name = (journal.full_country_name(
        player, govt_zh, (data or {}).get("govt_law"), (data or {}).get("govt_key"))
        if player else "")
    time_bits = []
    if yr:
        time_bits.append(f"{yr}年")
    if full_name:
        time_bits.append(full_name)
    if cap:
        time_bits.append(f"都城：{cap}")
    if time_bits:
        anchors.insert(0, "时空坐标：" + "｜".join(time_bits))

    if len(anchors) <= (1 if time_bits else 0):
        base_title = _article_display_title(article)
        anchors.append(f"本期专题：《{base_title}》")
    return "\n".join(f"- {a}" for a in anchors[:5])


# ---------------------------------------------------------------------------
# B1: 罪案事实卡 (纯程序生成: 从案件资料确定性拼装, 供后续板块对齐)
# 案件类型/案发地/案发现场/三角色/结局/判决全部直接取自资料,
# 不再经 LLM 抽取, 保证后续板块与资料数据一致。
# ---------------------------------------------------------------------------

# 案发地后缀元注释: 「哈尔帕（受害者工作建筑所在的村落）」→「哈尔帕」
_CRIME_PLACE_META_RE = re.compile(r"（[^）]*工作建筑[^）]*）")


def _crime_card_roles(case_facts):
    """从 case 段落「全篇X角色身份固定」块解析角色行 (只取块内首现, 不碰
    物证/补充资料段, 也不碰大案的【受害者甲/乙/丙】)。返回 [(键, 姓名)]。"""
    in_block = False
    roles = []
    seen = set()
    for ln in (case_facts or "").split("\n"):
        s = ln.strip()
        if "身份固定" in s and "全篇" in s:
            in_block = True
            continue
        if in_block:
            if s.startswith("- 【"):
                m = re.match(r"- 【(受害者|犯罪嫌疑人|证人|真凶)】([^，,]+)", s)
                if m:
                    k, nm = m.group(1), m.group(2).strip()
                    if k not in seen and nm:
                        roles.append((k, nm))
                        seen.add(k)
                    continue
            # 角色块结束: 非角色行 (如「动机：」「大案多名受害者：」等)
            if roles:
                break
    return roles


def _crime_card_motive(case_facts):
    """从 case 段落的「动机：」行提炼案发经过简述 (去「动机（X）：」前缀)。"""
    bits = []
    for ln in (case_facts or "").split("\n"):
        s = ln.strip()
        if not s.startswith("动机："):
            continue
        body = s[len("动机："):].strip()
        for part in body.split("；"):
            p = re.sub(r"^动机（[^）]+）：", "", part.strip())
            p = re.sub(r"^动机[：:]", "", p).strip()
            if p and p not in bits:
                bits.append(p)
    return "；".join(bits)


def _crime_victim_status_text(crime=None, case_facts=""):
    """确定性判定受害者生死状态，消除模糊指令。"""
    crime = crime or {}
    ctype = str(crime.get("crime_type") or "")
    sub = str(crime.get("subtype") or "")
    if crime.get("fatal") is True:
        return "受害者遇害身亡。"
    if ctype == "kidnapping" or sub == "political_kidnapping":
        return "受害者获救或放归，安然无恙。"
    return "受害者未丧命（涉财物受损或负伤）。"


def _crime_card_outcome_text(oc, crime=None, case_facts=""):
    """outcome → 结局行文本 (含蒙冤/错判、真凶下落与明确受害者生死状态)。"""
    tier = oc.get("solve_tier")
    tier_zh = {"convicted": "破案定罪", "acquitted": "无罪开释",
               "unsolved": "悬案收束"}.get(tier, "结果未知")
    misc = oc.get("miscarriage")
    culprit = oc.get("culprit_name")
    if misc == "framed":
        tier_zh = "无罪开释（蒙冤被诬）"
        if culprit:
            tier_zh += f"，真凶{culprit}仍在逃"
    elif misc == "wrongful":
        tier_zh = "错判昭雪"
        if culprit:
            tier_zh += f"，真凶{culprit}落网、原判撤销"
    return f"{tier_zh}；{_crime_victim_status_text(crime, case_facts)}"


def _crime_card_verdict_text(oc):
    """outcome → 判决行文本 (无罪开释与悬案均给出明确结论，彻底消除「未定」)。"""
    sent = oc.get("sentence")
    if sent:
        if oc.get("miscarriage") == "wrongful":
            return f"{sent}（后查真凶另有其人，原判撤销、冤情昭雪）"
        return sent
    if oc.get("verdict_summary"):
        return oc["verdict_summary"]
    tier = oc.get("solve_tier")
    if tier == "acquitted":
        if oc.get("miscarriage") == "framed":
            culprit = oc.get("culprit_name") or "身份未明"
            return f"无罪开释（蒙冤被诬，真凶{culprit}仍在逃）"
        return "无罪开释（证据不足或贵势庇护）"
    if tier == "unsolved":
        return "案件未破，悬案收束"
    return "待审"


def _crime_player_driven(data, key="crime"):
    crime = ((data or {}).get("magazine") or {}).get(key) or {}
    if crime.get("player_driven"):
        return True
    pl = crime.get("play_log")
    return isinstance(pl, dict) and bool(pl.get("transcript"))


def _crime_player_material_block(data, key="crime"):
    """玩家侦办与审理实录（供全部板块写作共用的权威底稿）。"""
    crime = ((data or {}).get("magazine") or {}).get(key) or {}
    if not _crime_player_driven(data, key):
        return ""
    pb = str(crime.get("player_model_block") or "").strip()
    if pb:
        return pb
    pl = crime.get("play_log")
    if not isinstance(pl, dict) or not pl:
        return ""
    try:
        import crime_game as _cg
        oc = crime.get("outcome") or {}
        trick = oc.get("trick") if isinstance(oc, dict) else None
        return _cg.format_model_transcript(
            None, oc, trick, pl, accused_id=None
        )
    except Exception:
        try:
            import crime_game as _cg
            return _cg.format_player_brief(None, crime.get("outcome"), None, pl)
        except Exception:
            return ""


def _crime_player_lead_points(crime):
    """程序追加的权威实录要点（不依赖模型摘要，防止要点遗漏玩家行动）。"""
    crime = crime if isinstance(crime, dict) else {}
    pl = crime.get("play_log") if isinstance(crime.get("play_log"), dict) else {}
    oc = crime.get("outcome") if isinstance(crime.get("outcome"), dict) else {}
    out = []
    steps = pl.get("transcript") or []
    if steps:
        out.append("玩家侦办节点（依序）：")
        for st in steps:
            cl = st.get("clue") or {}
            seq = st.get("seq", "?")
            action = st.get("action") or st.get("action_id") or ""
            title = cl.get("title") or ""
            text = cl.get("summary") or cl.get("text") or ""
            out.append(f"{seq}. {action} → {title}：{text}")
    if pl.get("investigation_summary"):
        out.append("侦办：" + str(pl["investigation_summary"]).strip())
    trick = pl.get("trick")
    if isinstance(trick, dict) and (trick.get("name") or trick.get("key")):
        if trick.get("success"):
            out.append(f"诡计：嫌疑人「{trick.get('name') or '隐情'}」之计得逞。")
        else:
            out.append(f"诡计：识破嫌疑人「{trick.get('name') or '隐情'}」之计。")
    if pl.get("trial_summary"):
        out.append("审理：" + str(pl["trial_summary"]).strip())
    vo = pl.get("verdict") or {}
    if vo.get("sentence"):
        out.append("判词：" + str(vo["sentence"]).strip())
    reasons = vo.get("reasons") or oc.get("verdict_reasons") or []
    if reasons:
        out.append("判词理由：" + "、".join(str(r) for r in reasons) + "。")
    if oc.get("riders"):
        out.append("裁量事项：" + "、".join(str(r) for r in oc["riders"]) + "。")
    ev = oc.get("evaluation") or {}
    if ev.get("grade"):
        out.append(f"办案评价：{ev.get('grade')}等（{ev.get('score', 0)}分）。")
    return "\n".join(out)


def _build_crime_card(data, key="crime"):
    """程序生成案件事实卡 (最多6行): 从 crime.sections['case'] 与 outcome
    确定性拼装, 不依赖 LLM, 与资料数据保持一致。"""
    m = (data.get("magazine") or {})
    crime = m.get(key) or {}
    secs = crime.get("sections") or {}
    case_facts = secs.get("case") or ""
    oc = crime.get("outcome") or {}
    lines = []
    # 1. 案件类型 / 案发地 / 案发现场
    mt = re.search(r"一桩(.+?)案", case_facts)
    place = re.search(r"案发地：([^；;。]+)", case_facts)
    scene = re.search(r"案发现场为([^。；;]+)", case_facts)
    head = "案件类型：" + (mt.group(1) + "案" if mt else "待定")
    if place:
        head += "；案发地：" + _CRIME_PLACE_META_RE.sub("", place.group(1).strip())
    if scene:
        head += "；案发现场：" + scene.group(1).strip()
    lines.append(head)
    # 2. 三角色 (含【真凶】时四角色)
    roles = _crime_card_roles(case_facts)
    if roles:
        lines.append("三角色：" + "；".join(f"{k}={v}" for k, v in roles))
    # 3. 案发经过: 动机简述
    motive = _crime_card_motive(case_facts)
    lines.append("案发经过：" + (motive if motive
                                 else "按案情所载的案件类型与案发现场书写。"))
    # 4. 结局
    lines.append("结局：" + _crime_card_outcome_text(oc, crime=crime, case_facts=case_facts))
    # 5. 判决
    lines.append("判决：" + _crime_card_verdict_text(oc))
    # 6. 玩家侦办与审理节点 (仅玩家驱动局有; 非玩家局保持 5 行)
    crime_full = crime if isinstance(crime, dict) else {}
    pl = crime_full.get("play_log") if isinstance(crime_full.get("play_log"), dict) else {}
    if crime_full.get("player_driven") or pl.get("transcript") or crime_full.get("player_model_block"):
        parts = []
        if pl.get("investigation_summary"):
            parts.append(str(pl["investigation_summary"]).strip().rstrip("。"))
        if pl.get("trial_summary"):
            parts.append(str(pl["trial_summary"]).strip().rstrip("。"))
        if not parts:
            pb = str(crime_full.get("player_model_block") or "").strip()
            pb_lines = [ln.strip() for ln in pb.splitlines()
                        if ln.strip() and not ln.strip().startswith("【玩家侦办")]
            if pb_lines:
                parts.extend(pb_lines[:3])
            elif pl.get("transcript"):
                for st in pl["transcript"][:3]:
                    cl = st.get("clue") or {}
                    parts.append(f"{st.get('action') or st.get('action_id')}→{cl.get('title') or ''}")
        ev = oc.get("evaluation") or {}
        if ev.get("grade"):
            parts.append(f"办案评价{ev.get('grade')}等（{ev.get('score', 0)}分）")
        if parts:
            lines.append("侦办与审理：" + "；".join(p.rstrip("。；") for p in parts if p) + "。")
    return "\n".join(lines[:6])


def _extract_crime_lead_facts(lead_text, crime_card, cfg, data=None, key="crime"):
    """方案B: 从已定稿的罪案开篇提炼 5-6 条客观案情要点 (时间、经过、目击位置、关键物证、警方接报)，
    替代截断中段的原文摘录，供并发的后续四节共享同一套时间线与证据链。
    玩家驱动局会程序追加权威实录要点，避免模型摘要漏掉玩家行动与判词。"""
    auth = ""
    if data is not None and _crime_player_driven(data, key):
        auth = _crime_player_lead_points(((data.get("magazine") or {}).get(key) or {}))
    if not (lead_text or "").strip():
        return (("【玩家侦办与审理实录（权威）】\n" + auth).strip()
                if auth else None)
    sys_msg = (
        "你是法制杂志的校对编辑，负责从已定稿的开篇报道中整理一份简明的客观案情核对单，"
        "供撰写后续章节的同事对齐时间线、目击位置与物证细节。"
    )
    user_msg = (
        (f"【案件事实卡】\n{crime_card}\n\n" if crime_card else "")
        + f"【开篇已定稿正文】\n{lead_text}\n\n"
        + "请按以下 6 项逐条用简短陈述句整理客观事实（每条 1 句，总计 260 字以内）：\n"
        + "1. 案发时辰与天气环境；\n"
        + "2. 案发经过与作案手法；\n"
        + "3. 受害者与嫌疑人在现场的具体位置与遭遇；\n"
        + "4. 证人所在位置及目击或听闻案发的方式；\n"
        + "5. 现场遗留的关键物证位置与官府接报勘验节点；\n"
        + "6. 侦办与审理节点（已给出的侦办行动、诡计反制结论、判词理由与裁量事项）。"
    )
    ext_cfg = dict(cfg)
    ext_cfg["max_tokens"] = 350
    try:
        out = journal.call_deepseek(
            [{"role": "system", "content": sys_msg},
             {"role": "user", "content": user_msg}],
            ext_cfg,
        ).strip()
        if auth:
            out = ((out or "").strip() + "\n\n【玩家侦办与审理实录（权威）】\n" + auth).strip()
        return out if out else None
    except Exception:
        if auth:
            return "【玩家侦办与审理实录（权威）】\n" + auth
        return None


_MOTTO_ARTICLE_KEYS = frozenset({"court_household", "voting", "turmoil"})
_MAG_MOTTO_LINE_RE = re.compile(r"(?m)^\s*\*{0,2}国家格言\s*[：:]")


def _resolve_national_motto_text(data):
    """安全获取当前存档的国家格言文本（仪典格式 ``词1 · 词2 · 词3``）。"""
    try:
        import national_motto as _nm
        return _nm.resolve_motto(data).get("text", "")
    except Exception:
        return ""


def _inject_magazine_masthead_motto(intro_text, data):
    """在杂志导言的两行刊头（`# 《刊名》` + `国名：…`）下方确定性插入国家格言行。

    幂等（已含格言行时原样返回），且格言行与第 2 行刊头、后续正文之间各留空行，
    确保 htmlview.md_to_html 隐藏第 2 行元数据并将格言行渲染为 `.masthead-motto`。"""
    text = intro_text or ""
    if not text.strip():
        return text
    if _MAG_MOTTO_LINE_RE.search(text):
        return text
    motto_text = _resolve_national_motto_text(data)
    if not motto_text:
        return text
    lines = text.splitlines()
    # 定位首条一级标题行 (# 《刊名》)
    h1_idx = None
    for idx, ln in enumerate(lines):
        s = ln.strip()
        if not s:
            continue
        if s.startswith("# ") or s.startswith("#《"):
            h1_idx = idx
        break
    if h1_idx is None:
        return f"国家格言：{motto_text}\n\n{text.lstrip()}"
    # 查找紧随其后的第 2 行刊头元数据行（国名：…｜都城：…｜年份：…）
    insert_after = h1_idx
    j = h1_idx + 1
    while j < len(lines) and not lines[j].strip():
        j += 1
    if j < len(lines):
        cand = lines[j].strip()
        if journal._is_section_meta_echo_line(cand) or (
            ("国名" in cand or "都城" in cand or "年份" in cand)
            and ("｜" in cand or "|" in cand)
        ):
            insert_after = j
    head_lines = lines[:insert_after + 1]
    tail_lines = lines[insert_after + 1:]
    while tail_lines and not tail_lines[0].strip():
        tail_lines.pop(0)
    out_lines = list(head_lines) + ["", f"国家格言：{motto_text}"]
    if tail_lines:
        out_lines.append("")
        out_lines.extend(tail_lines)
    return "\n".join(out_lines)


def build_intro_messages(data):
    country = data.get("player", "未知")
    capital = data.get("capital", "未知")
    govt_zh = data.get("govt") or "未知"
    year = data.get("year", "?")
    preview = _intro_article_preview(data)
    n_arts = len(_build_article_list(data))
    count_txt = ("四篇特稿" if n_arts == 4
                 else ("三篇特稿" if n_arts == 3 else f"{n_arts}篇特稿"))
    full = journal.full_country_name(country, govt_zh, data.get("govt_law"),
                                     data.get("govt_key"))
    mag_name = style.derive_magazine_name(data)
    cal_note = ""
    gz_line = ""
    try:
        if style.use_ganzhi_calendar(data):
            gz = style.year_to_ganzhi(year)
            if gz:
                gz_line = f"【岁次】{gz}年\n"
        else:
            cal_note = f"（纪年一律用公历书写，如{year}年）"
    except Exception:
        cal_note = ""
    intro_brief = prompt_engine.compose_magazine_intro_brief(data, n_arts)
    sys_msg = (
        f"你是《{mag_name}》总编。本刊专事长篇非虚构深度报道，"
        "透过具体的人物际遇、街巷起居与公共事务，为读者记下时代变迁的实景。"
        "本篇总编导言负责点明本期大势与几篇主打特稿之间的内在关联，为全刊定下冷静沉着的阅读基调。\n\n"
        f"本刊基调：\n{_voice(data)}\n\n"
        f"{NONFICTION_RULE_MACRO}\n{WORLD_FRAME_RULE}"
    )
    framework = _intro_framework(data)
    motto_text = _resolve_national_motto_text(data)
    if motto_text:
        framework = f"- 国家格言：{motto_text}\n{framework}" if framework else f"- 国家格言：{motto_text}"
    user_msg = (
        f"【刊名】《{mag_name}》\n"
        f"【国名】{full}\n"
        f"【都城】{capital}\n【政体】{govt_zh}\n【年份】{year}{cal_note}\n"
        f"{gz_line}\n"
        f"本期{count_txt}：{preview}。\n\n"
        "【本期大势】\n"
        f"{framework}\n\n"
        "【约稿说明】\n"
        f"写法：{intro_brief['dynamic_brief']}\n"
        f"篇幅：{intro_brief['length_guide']}\n"
        f"篇首排定两行刊头（正式国名完整保留「{full}」），空一行后直写导言正文：\n"
        f"# 《{mag_name}》\n"
        f"国名：{full}｜都城：{capital}｜年份：{year}"
    )
    return [{"role": "system", "content": sys_msg},
            {"role": "user", "content": user_msg}]


def _article_section(article_key, key):
    for ak, a in POOL.items():
        if ak == article_key:
            for s in a["sections"]:
                if s["key"] == key:
                    return s
    for a in ARTICLES:
        if a["key"] == article_key:
            for s in a["sections"]:
                if s["key"] == key:
                    return s
    return None


def _article_display_title(article, generated=None):
    """文章最终标题: 优先模型拟题, 其次 default_title/原 title, 最后 key。"""
    return (generated or article.get("default_title")
            or article.get("title") or article.get("key"))


def _article_system_msg(article, data, section_key=None):
    """按特稿与小节题材装配 system 提示词。"""
    rule = (_section_nonfiction_rule(article["key"], section_key)
            if section_key else NONFICTION_RULE_SCENE)
    sys_msg = (
        "你是本刊特稿的主笔。本刊基调：\n" + _voice(data) + "\n\n"
        + rule + "\n" + WORLD_FRAME_RULE
    )
    if _article_has_flavor(data, article["key"], section_key):
        sys_msg += f"\n{STATE_FLAVOR_RULE}"
    if article["key"] in _CRIME_KEYS:
        sys_msg += f"\n{CRIME_TERM_RULE}"
        if _crime_player_driven(data, article["key"]):
            sys_msg += f"\n{CRIME_PLAYER_RULE}"
    sys_msg += f"\n{_currency_rule(data, article['key'])}"
    return sys_msg


def build_lead_messages(article, data, intro):
    sec = article["sections"][0]
    facts = render_facts(article["key"], sec["key"], data)
    if article.get("key") in _MOTTO_ARTICLE_KEYS:
        motto_text = _resolve_national_motto_text(data)
        if motto_text:
            facts = f"- 国家格言：{motto_text}\n{facts}" if facts else f"- 国家格言：{motto_text}"
    title = _article_display_title(article)
    m = data.get("magazine") or {}
    signals = prompt_engine.extract_magazine_signals(
        article["key"], sec["key"], data, facts,
        is_lead=True, garrison_tone=_garrison_tone(m),
    )
    brief = prompt_engine.compose_magazine_brief(
        article["key"], sec["key"], signals, base_focus=sec.get("req") or "",
    )
    sys_msg = _article_system_msg(article, data, section_key=sec["key"])
    user_msg = (
        f"【本期导言】\n{intro}\n\n"
        f"【本节采写材料】\n{facts}\n\n"
        "【约稿说明】\n"
        f"篇目：《{title}》·《{sec['title']}》\n"
        f"笔调：{brief['voice_guide']}\n"
        f"写法：{brief['dynamic_brief']}\n"
        f"篇幅：{brief['length_guide']}\n"
        f"直切《{sec['title']}》正文落笔，以自然段落展开。"
    )
    return [{"role": "system", "content": sys_msg},
            {"role": "user", "content": user_msg}]


def build_section_messages(article, section, data, intro, lead_text,
                           article_title=None, crime_card=None,
                           lead_facts=None):
    facts = render_facts(article["key"], section["key"], data)
    title = _article_display_title(article, article_title)
    m = data.get("magazine") or {}
    signals = prompt_engine.extract_magazine_signals(
        article["key"], section["key"], data, facts,
        is_lead=False, garrison_tone=_garrison_tone(m),
    )
    brief = prompt_engine.compose_magazine_brief(
        article["key"], section["key"], signals, base_focus=section.get("req") or "",
    )
    sys_msg = _article_system_msg(article, data, section_key=section["key"])
    lead_title = article["sections"][0]["title"]

    # 后续板块不摘录开篇文学原文：非罪案仅给结构化线索卡，罪案给事实卡 + 完整客观案情核对单
    bridge_blocks = []
    if article["key"] in ("crime", "crime_big") and crime_card:
        bridge_blocks.append("【案件事实卡】\n" + crime_card)
        if lead_facts:
            bridge_blocks.append(f"【开篇《{lead_title}》已定案情经过】\n{lead_facts}")
    elif article["key"] in _CRIME_KEYS:
        if lead_facts:
            bridge_blocks.append(f"【开篇《{lead_title}》已定案情经过】\n{lead_facts}")
        elif lead_text:
            bridge_blocks.append(
                f"【开篇《{lead_title}》概要】\n"
                + _lead_digest(lead_text, limit=260, tail=160)
            )
    else:
        bridge_blocks.append(
            "【开篇线索】\n"
            + _lead_bridge_digest(lead_text, article, data)
        )

    user_msg = (
        "\n\n".join(bridge_blocks) + "\n\n"
        f"【本节采写材料】\n{facts}\n\n"
        "【约稿说明】\n"
        f"篇目：《{title}》·《{section['title']}》\n"
        f"笔调：{brief['voice_guide']}\n"
        f"推进：{brief['bridge_guide']}\n"
        f"写法：{brief['dynamic_brief']}\n"
        f"篇幅：{brief['length_guide']}\n"
        f"直切《{section['title']}》正文落笔，以自然段落展开。"
    )
    return [{"role": "system", "content": sys_msg},
            {"role": "user", "content": user_msg}]


# ---------------------------------------------------------------------------
# 文本规范化与组装
# ---------------------------------------------------------------------------

_MAG_HEAD_RE = re.compile(r"^#{1,6}\s+")


def _strip_markdown_tables(text):
    """把模型仍可能输出的 Markdown 表格行转成自然语言句子(逗号连接)。
    只作兜底: 事实层已全部自然语言化, 此处防御模型自行出表。"""
    lines = (text or "").split("\n")
    out = []
    i = 0
    while i < len(lines):
        ln = lines[i].strip()
        if (ln.startswith("|")
                and i + 1 < len(lines)
                and re.match(r"^\s*\|[\s:\-|]+\|\s*$", lines[i + 1])):
            headers = [c.strip() for c in ln.strip("|").split("|")]
            i += 2
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                pairs = []
                for h, v in zip(headers, cells):
                    if not h or not v or v in ("-", "—", "N/A"):
                        continue
                    pairs.append(f"{h}为{v}")
                rows.append("，".join(pairs) if pairs else "、".join(cells))
                i += 1
            if rows:
                out.append("，".join(rows) + "。")
            continue
        out.append(lines[i])
        i += 1
    return "\n".join(out)


_META_BLANK_ECHO_RE = re.compile(r"^(?:请)?空[一两二\d]?行(?:后.*)?[:：]?$")


def _normalize_section(text, title, data=None, article_title=None):
    """板块正文规范化: 所有标题降为 ###, 表格转自然语言, 无标题时补 ### 板块名。
    加粗回显标题行 (**案件卷宗** / **案件卷宗：**) 归一化为 ### 标题, 已有时删除。
    编辑体例说明括号行 (如「（本刊所载均据官方发布，不加评断。）」) 与排版元指令回显
    (如「空一行」「空一行后直切《…》正文：」) 及模型附带的围栏代码块/JSON 块整块剔除。"""
    text = journal._strip_code_and_json_leaks(text or "")
    _bold = re.compile(r"^\*\*(.+?)[:：]?\*\*[:：]?\s*$")
    out = []
    saw_title = False
    for raw in (text or "").split("\n"):
        s = raw.strip()
        if not s:
            out.append("")
            continue
        if (journal._is_section_meta_echo_line(s)
                or journal._is_editorial_note_line(s)
                or journal._is_byline_line(s)):
            continue
        if _META_BLANK_ECHO_RE.match(s):
            continue
        is_leading = not any(x.strip() and not x.startswith("#") for x in out)
        if s.startswith("#"):
            h_bare = re.sub(r"^#{1,6}\s+", "", s).strip().strip("《》「」【】 \t").rstrip("：:")
            if is_leading and article_title and h_bare == article_title and article_title != title:
                continue
            if title in s:
                saw_title = True
            s = re.sub(r"^(#{1,6})\s+", "### ", s)
            out.append(s)
            continue
        m = _bold.match(s)
        if m:
            name = m.group(1).strip().strip("《》「」").strip().rstrip("：:")
            if is_leading and article_title and name == article_title and article_title != title:
                continue
            if name == title:
                if saw_title:
                    continue
                saw_title = True
                out.append(f"### {title}")
                continue
        # 剔除段首裸子标题/文章标题回显: 如「总部与总裁一家」「《一船货的去处》」「《文章名》·《海外的厂矿》」
        if is_leading:
            bare = s.strip("《》「」【】 \t").rstrip("：:")
            if article_title and bare == article_title and article_title != title:
                continue
            if (bare == title
                    or re.match(rf"^《[^》]+》\s*[·・\-—]\s*《?{re.escape(title)}》?$", s)):
                if not saw_title:
                    saw_title = True
                    out.append(f"### {title}")
                continue
        out.append(s)
    # 剔除行后残留的连续空行折叠为一行 (纯排版整理)
    collapsed = []
    for ln in out:
        if not ln.strip() and collapsed and not collapsed[-1].strip():
            continue
        collapsed.append(ln)
    out = collapsed
    body = _strip_markdown_tables("\n".join(out)).strip()
    body = journal._strip_law_quotes(body, data)
    body = journal._desinicize_text(body, data)
    body = journal.strip_approx(body)
    body = journal._normalize_chinese_decimals(body)
    body = journal.clean_number_spaces(body)
    # 模型偶尔重复写板块标题并以 --- 分隔 (如 ### 案件卷宗\n\n---\n### 案件卷宗),
    # 折叠为单个标题, 避免正文出现空板块头。
    body = re.sub(
        rf"^### {re.escape(title)}\s*\n\s*---\s*\n\s*### {re.escape(title)}\s*\n?",
        f"### {title}\n\n", body, count=1)
    first = next((ln for ln in body.split("\n") if ln.strip()), "")
    if not _MAG_HEAD_RE.match(first):
        return f"### {title}\n\n{body}"
    return body


# 板块标题去中国化 (2026): 文章模板标题含「衙门/州县/士绅」等中式制度词,
# 非中华文化圈 (西方/伊斯兰/其他) 的刊物里改用该文化圈通用的官署称谓。
_TITLE_SPHERE_REPL = (
    ("衙门", "官署"),
    ("州县", "地方"),
    ("士绅", "乡绅"),
)


def _localize_article_titles(articles, data):
    """非中华文化圈的文章标题/主题/板块名做制度词替换 (不改动模板常量)。"""
    try:
        sphere = style.style_sphere_from_data(data)
    except Exception:
        return articles
    if sphere == style.SPHERE_SINIC:
        return articles
    out = []
    for a in articles:
        a2 = dict(a)
        for k in ("default_title", "title", "theme"):
            v = a2.get(k)
            if isinstance(v, str):
                for src, dst in _TITLE_SPHERE_REPL:
                    v = v.replace(src, dst)
                a2[k] = v
        secs = []
        for s in a2.get("sections") or []:
            s2 = dict(s)
            v = s2.get("title")
            if isinstance(v, str):
                for src, dst in _TITLE_SPHERE_REPL:
                    v = v.replace(src, dst)
                s2["title"] = v
            secs.append(s2)
        a2["sections"] = secs
        out.append(a2)
    return out


def _build_article_list(data):
    """按文章池挑选本期文章 (池数据由 journal_save 提供);
    不足 3 篇时用兜底文章补位。"""
    m = data.get("magazine") or {}
    pool = m.get("pool") or {}
    keys = list(pool.get("picked") or []) + list(pool.get("fallback") or [])
    # 疫情活跃年: 疫情特稿作为第 4 篇文章 (journal_save 按 epidemic 状态加入
    # picked), 其余年份仍 3 篇
    limit = 4 if "disease" in keys else 3
    articles = []
    for k in keys[:limit]:
        a = POOL.get(k)
        if a:
            a2 = copy.deepcopy(a)
            a2["key"] = k
            titles_map = dict((m.get(k) or {}).get("section_titles") or {})
            if k == "service":
                srv_obj = m.get("service") or {}
                srv_has_schools = srv_obj.get("has_schools")
                if srv_has_schools is None:
                    srv_has_schools = "law_no_schools" not in set(data.get("active_laws") or [])
                if not srv_has_schools:
                    titles_map.setdefault("lights", "灯火与民心")
            secs_map = (m.get(k) or {}).get("sections") or {}
            # 文章板块列表以池数据实际板块为准: 池数据含动态板块时
            # (如 shelf 的上游建筑按 mine0/mine1 拆分, 每建筑一板块),
            # 用池数据的板块顺序与标题扩列, 模板 req 按 key 匹配或回落首个
            # 上游板块的 req (mine0/mine1 与 mine 同为「原料产地工人」类)。
            if secs_map:
                tpl = {s["key"]: s for s in a2["sections"]}
                fallback_req = next(
                    (s["req"] for s in a2["sections"]
                     if s["key"] == "mine"), None)
                if fallback_req is None:
                    fallback_req = next(
                        (s["req"] for s in a2["sections"]
                         if s["key"] == "workshop"), "")
                built = []
                for sk in secs_map:
                    base = tpl.get(sk)
                    if base:
                        built.append({"key": sk,
                                      "title": titles_map.get(sk) or base["title"],
                                      "req": base["req"]})
                    else:
                        built.append({"key": sk,
                                      "title": titles_map.get(sk) or sk,
                                      "req": fallback_req})
                if built:
                    a2["sections"] = built
            else:
                for s in a2["sections"]:
                    if s["key"] in titles_map and titles_map[s["key"]]:
                        s["title"] = titles_map[s["key"]]
            articles.append(a2)
            continue
        for fa in ARTICLES:
            if fa["key"] == k:
                if k == "war_family":
                    articles.append(_war_article_variant(data))
                elif (k == "migration_change"
                      and not (m.get("migration_pkg") or {}).get("transformed")):
                    a2 = copy.deepcopy(fa)
                    a2["sections"] = [s for s in a2["sections"]
                                      if s["key"] != "transformed"]
                    articles.append(a2)
                else:
                    articles.append(copy.deepcopy(fa))
                break
    if not articles:
        articles = [copy.deepcopy(a) for a in ARTICLES[:3]]
    return _localize_article_titles(articles, data)


def _assemble(intro, leads, sections, data, articles=None, titles=None):
    parts = [_inject_magazine_masthead_motto(intro, data)]
    for a in (articles or ARTICLES):
        title = ((titles or {}).get(a["key"])
                 or a.get("default_title") or a.get("title") or a["key"])
        parts.append(f"## {title}")
        parts.append(leads[a["key"]])
        for s in a["sections"][1:]:
            parts.append(sections[(a["key"], s["key"])])
    return "\n\n---\n\n".join(parts)


def _parse_article_title(text, fallback):
    """首板块输出第一行 → 文章标题; 解析失败回退 default_title。"""
    lines = [ln.strip() for ln in (text or "").split("\n") if ln.strip()]
    if not lines:
        return fallback, text
    first = re.sub(r"^#+\s*", "", lines[0]).strip()
    cand = re.sub(r"^(?:文章标题[：:]|标题[：:])?\s*", "", first)
    cand = journal.strip_approx(cand.strip("《》 \t").strip())
    if 2 <= len(cand) <= 24:
        body_lines = [ln for ln in lines[1:]
                      if re.sub(r"^#+\s*", "", ln).strip().strip("《》 ") != cand]
        return cand, "\n".join(body_lines).strip()
    return fallback, text


def _generate_article_bodies(articles, data, intro, cfg):
    """并发生成一组杂志文章的开篇、罪案事实卡/要点提取与后续各小节。
    供整刊 generate_magazine 与单篇增刊 generate_appendix_article 共用。"""
    year = data.get("year")
    sec_cfg = dict(cfg)
    sec_cfg["max_tokens"] = min(cfg.get("max_tokens", 8000), 4000)

    def _gen_lead(article):
        try:
            msg = build_lead_messages(article, data, intro)
            text = journal.call_deepseek(msg, sec_cfg).strip()
            fixed = article.get("default_title") or article.get("title")
            if fixed:
                title, body = fixed, text
            else:
                fallback = article["key"]
                title, body = _parse_article_title(text, fallback)
            if article["key"] in _CRIME_KEYS:
                title = title.replace("凶手", "嫌疑人")
                body = (body or "").replace("凶手", "嫌疑人")
            body = _normalize_section(body or text,
                                      article["sections"][0]["title"],
                                      data=data,
                                      article_title=title)
            body = re.sub(r"(?<!\n)\n(?!\n)", "\n\n", body)
            return article["key"], title, body
        except Exception as e:
            journal.log(f"首板块《{article['sections'][0]['title']}》生成失败: {e}")
            fallback = (article.get("default_title")
                        or article.get("title") or article["key"])
            return (article["key"], fallback,
                    f"### {article['sections'][0]['title']}\n\n(本板块生成失败)")

    leads = {}
    titles = {}
    with ThreadPoolExecutor(max_workers=max(1, len(articles))) as ex:
        futures = [ex.submit(_gen_lead, a) for a in articles]
        for f in futures:
            k, t, body = f.result()
            leads[k] = body
            titles[k] = t

    crime_cards = {}
    crime_lead_facts = {}
    crime_articles = [a for a in articles if a["key"] in _CRIME_KEYS]
    for ca in crime_articles:
        ck = ca["key"]
        if ck in ("crime", "crime_big"):
            try:
                card = _build_crime_card(data, key=ck)
                if card:
                    crime_cards[ck] = card
                    journal.log(f"[{year}年] 罪案事实卡已生成 ({len(card)} 字)")
            except Exception as e:
                journal.log(f"[{year}年] 罪案事实卡生成失败: {e}")
    if crime_articles:
        def _ext_one(ca):
            ck = ca["key"]
            lf = _extract_crime_lead_facts(
                leads.get(ck) or "", crime_cards.get(ck), cfg,
                data=data, key=ck,
            )
            return ck, lf
        with ThreadPoolExecutor(max_workers=len(crime_articles)) as ex:
            for ck, lf in ex.map(_ext_one, crime_articles):
                if lf:
                    crime_lead_facts[ck] = lf
                    journal.log(f"[{year}年] 罪案开篇案情要点已提取 ({ck}, {len(lf)} 字)")

    def _gen_section(article, section):
        try:
            sec2 = dict(sec_cfg)
            if section["key"] == "newhome":
                sec2["max_tokens"] = min(cfg.get("max_tokens", 8000), 6000)
            card = (crime_cards.get(article["key"])
                    if article["key"] in ("crime", "crime_big") else None)
            lf = (crime_lead_facts.get(article["key"])
                  if article["key"] in _CRIME_KEYS else None)
            msg = build_section_messages(article, section, data, intro,
                                         leads[article["key"]],
                                         article_title=titles.get(article["key"]),
                                         crime_card=card,
                                         lead_facts=lf)
            text = journal.call_deepseek(msg, sec2).strip()
            if article["key"] in _CRIME_KEYS:
                text = text.replace("凶手", "嫌疑人")
            body = _normalize_section(text, section["title"], data=data,
                                      article_title=titles.get(article["key"]))
            return article["key"], section["key"], body
        except Exception as e:
            journal.log(f"板块《{section['title']}》生成失败: {e}")
            return (article["key"], section["key"],
                    f"### {section['title']}\n\n(本板块生成失败)")

    sections = {}
    jobs = [(a, s) for a in articles for s in a["sections"][1:]]
    if jobs:
        with ThreadPoolExecutor(max_workers=len(jobs)) as ex:
            futures = [ex.submit(_gen_section, a, s) for a, s in jobs]
            for f in futures:
                ak, sk, t = f.result()
                sections[(ak, sk)] = t
    return leads, sections, titles


def _generate_single_article_title(article, data, cfg):
    """为单篇增刊特稿拟定简洁典雅的中文篇名（4–14字），失败回退 default_title。"""
    fallback = article.get("default_title") or article.get("title") or article["key"]
    lead_sec = article["sections"][0]
    facts = render_facts(article["key"], lead_sec["key"], data)
    snippet = "\n".join(ln for ln in (facts or "").splitlines()[:8])
    mag_name = style.derive_magazine_name(data)
    sys_msg = (
        f"你是《{mag_name}》总编，为本期增刊特稿拟定一个简洁克制的中文篇名。"
        "篇名贴合本国时代与案件实情，4至14字，只输出篇名本身。"
    )
    user_msg = (
        f"【国家与年份】{data.get('player', '')} {data.get('year', '')}年\n"
        f"【案情摘要】\n{snippet}\n\n"
        "请直接输出一个贴合本案的中文篇名："
    )
    tcfg = dict(cfg)
    tcfg["max_tokens"] = 80
    try:
        raw = journal.call_deepseek(
            [{"role": "system", "content": sys_msg},
             {"role": "user", "content": user_msg}],
            tcfg,
        ).strip()
        cand = re.sub(r"^#+\s*", "", raw.splitlines()[0].strip())
        cand = re.sub(r"^(?:篇名|标题|文章标题)[：:]\s*", "", cand)
        cand = journal.strip_approx(cand.strip("《》「」\"' \t").strip())
        cand = cand.replace("凶手", "嫌疑人")
        if 2 <= len(cand) <= 22:
            return cand
    except Exception:
        pass
    return fallback


def rewrite_crime_coverage(data, cfg, article_key="crime", article_md="",
                           coverage=None, play_log=None, **kwargs):
    """玩家实录覆盖校验失败时，对成文做一次定向补写并返回修订后的 Markdown。
    保持原有篇名与 5 个板块标题结构，只补入缺失的行动/线索/判词/诡计锚点。"""
    article_md = str(article_md or "")
    if not article_md.strip():
        return article_md
    coverage = coverage if isinstance(coverage, dict) else {}
    missing = coverage.get("missing") or []
    crime = ((data or {}).get("magazine") or {}).get(article_key) or {}
    pl = play_log if isinstance(play_log, dict) else (crime.get("play_log") or {})
    if not (missing or pl):
        return article_md
    missing_txt = "\n".join(f"- {m}" for m in missing) if missing else "- 全部办案节点"
    material = ""
    try:
        import crime_game as _cg
        oc = crime.get("outcome") or {}
        trick = oc.get("trick") if isinstance(oc, dict) else None
        material = (crime.get("player_model_block")
                    or _cg.format_model_transcript(None, oc, trick, pl))
    except Exception:
        material = str(crime.get("player_model_block") or "")
    if not material:
        try:
            import crime_game as _cg
            material = _cg.format_player_brief(None, crime.get("outcome"), None, pl)
        except Exception:
            material = ""
    sys_msg = (
        "你是本刊罪案特稿的修订编辑。请在一次修订中把缺失的玩家办案锚点自然补进正文，"
        "保持篇名与五个三级标题结构完整，全部改动用规范流畅的简体中文书写，"
        "办案情节与卷内实录完全一致。"
    )
    user_msg = (
        f"【待修订成文】\n{article_md}\n\n"
        f"【需补入的办案锚点】\n{missing_txt}\n\n"
        f"【玩家侦办与审理实录】\n{material}\n\n"
        "请输出修订后的完整成文（保留首行篇名与各 `###` 板块标题），"
        "在对应板块中补入所缺行动、线索、判词理由与诡计成败表述。"
    )
    rcfg = dict(cfg or {})
    rcfg["max_tokens"] = min(rcfg.get("max_tokens", 8000), 4000)
    try:
        raw = journal.call_deepseek(
            [{"role": "system", "content": sys_msg},
             {"role": "user", "content": user_msg}],
            rcfg,
        ).strip()
    except Exception:
        return article_md
    raw = journal._strip_code_and_json_leaks(raw or "").strip()
    if not raw:
        return article_md
    if article_key in _CRIME_KEYS:
        raw = raw.replace("凶手", "嫌疑人")
    # 结构与标题保护：确保首行篇名与原有五个板块标题仍在
    orig_heads = re.findall(r"(?m)^###\s+.*$", article_md)
    fmt_heads = re.findall(r"(?m)^###\s+.*$", raw)
    title_m = re.search(r"(?m)^##\s+.*$", article_md)
    if not re.search(r"(?m)^##\s+", raw) and title_m:
        raw = title_m.group(0) + "\n\n" + raw
    if orig_heads and len(fmt_heads) < len(orig_heads):
        # 模型只回传片段：并入首个板块，保留原结构
        first_sec = orig_heads[0]
        idx = article_md.find(first_sec)
        if idx >= 0:
            body = raw
            title_line = title_m.group(0) if title_m else ""
            if title_line and body.startswith(title_line):
                body = body[len(title_line):].strip()
            insert_at = idx + len(first_sec)
            raw = (article_md[:insert_at] + "\n\n" + body + "\n\n"
                   + article_md[insert_at:].lstrip("\n"))
        else:
            raw = article_md.rstrip() + "\n\n" + raw
    return raw.strip() + "\n"


def generate_appendix_article(data, cfg, article_key="crime", intro=None,
                              title_prefix="增刊·"):
    """沿用既有杂志管线生成单篇特稿（如互动侦审小游戏产出的罪案增刊）。
    返回 (display_title, markdown_text)。"""
    _set_style_system(cfg.get("style_system", "legacy"))
    tpl = POOL.get(article_key)
    if not tpl:
        raise ValueError(f"未知杂志特稿类型: {article_key}")
    art = copy.deepcopy(tpl)
    art["key"] = article_key
    articles = _localize_article_titles([art], data)
    art = articles[0]
    art["default_title"] = _generate_single_article_title(art, data, cfg)
    intro_text = (intro or "").strip() or f"# 《{style.derive_magazine_name(data)}》"
    leads, sections, titles = _generate_article_bodies(articles, data, intro_text, cfg)
    base_title = titles.get(article_key) or art["default_title"]
    full_title = f"{title_prefix}{base_title}" if title_prefix and not base_title.startswith(title_prefix) else base_title
    parts = [f"## {full_title}", leads[article_key]]
    for s in art["sections"][1:]:
        parts.append(sections[(article_key, s["key"])])
    return full_title, "\n\n---\n\n".join(parts)


# ---------------------------------------------------------------------------
# 主流程 (需求2: 导言 -> 首板块(3并发) -> 后续三板块(9并发))
# ---------------------------------------------------------------------------

def generate_magazine(data, cfg, force=True):
    _set_style_system(cfg.get("style_system", "legacy"))
    year = data.get("year")
    folder = data.get("output_dir") or journal.SESSION.get("folder") or ""
    base_dir = os.path.join(cfg["journal_dir"], folder)
    raw_dir = os.path.join(base_dir, "data")
    try:
        os.makedirs(raw_dir, exist_ok=True)
    except Exception:
        pass
    try:
        os.makedirs(os.path.join(base_dir, "杂志"), exist_ok=True)
    except Exception:
        pass
    mag_path = os.path.join(base_dir, "杂志", f"杂志_{year}.md")
    if os.path.exists(mag_path) and not force:
        journal.log(f"[{year}年] 杂志已存在, 跳过 (加 --force 或用 magazine 命令重新生成): {mag_path}")
        return
    key = (cfg.get("deepseek_api_key") or "").strip()
    if not key or "sk-" not in key or "这里" in key or "填写" in key:
        journal.log(f"[{year}年] 未配置 DeepSeek API Key, 已跳过杂志生成。")
        return

    try:
        with open(os.path.join(raw_dir, f"magazine_{year}.json"), "w",
                  encoding="utf-8") as f:
            json.dump({"year": year, "player": data.get("player"),
                       "magazine": data.get("magazine")},
                      f, ensure_ascii=False, indent=2)
    except Exception as e:
        journal.log(f"[{year}年] 保存杂志数据失败: {e}")

    articles = _build_article_list(data)
    # 文章标题预生成 (一次调用): 导言预告与全部板块统一使用同一标题,
    # 避免导言写默认题(如《为人民服务》)而正文另拟题的刊内不同名。
    try:
        title_cfg = dict(cfg)
        title_cfg["max_tokens"] = min(cfg.get("max_tokens", 8000), 600)
        pre_titles = _generate_article_titles(data, title_cfg)
        for a in articles:
            pt = pre_titles.get(a["key"])
            if pt:
                a["default_title"] = pt
        ((data.setdefault("magazine", {})).setdefault("pool", {})
         )["article_titles"] = pre_titles
    except Exception as e:
        journal.log(f"[{year}年] 文章标题预生成失败, 使用默认标题: {e}")
    n_lead = len(articles)
    n_rest = sum(len(a["sections"]) - 1 for a in articles)
    journal.log(f"[{year}年] 开始生成杂志: 标题预生成 + 导言 + {n_lead}首板块 + {n_rest}板块 "
                f"(共{2 + n_lead + n_rest}次调用)...")
    intro_cfg = dict(cfg)
    intro_cfg["max_tokens"] = min(cfg.get("max_tokens", 8000), 1500)
    intro = journal.call_deepseek(build_intro_messages(data), intro_cfg).strip()
    intro = journal._strip_code_and_json_leaks(intro)
    intro = journal.strip_approx(
        journal._desinicize_text(
            journal._normalize_chinese_decimals(
                journal.clean_number_spaces(intro)), data))

    leads, sections, titles = _generate_article_bodies(articles, data, intro, cfg)

    text = _assemble(intro, leads, sections, data, articles=articles,
                     titles=titles)
    header = (f"<!-- 数据来源: 维多利亚3 报纸Mod 杂志版 | 报告日期: {data.get('date', '未知')} | "
              f"生成时间: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M')} -->\n\n")
    try:
        with open(mag_path, "w", encoding="utf-8") as f:
            f.write(header + text.rstrip() + "\n")
        journal.log(f"[{year}年] 杂志已生成: {mag_path}")
        try:
            import htmlview
            page = htmlview.rebuild_session(cfg["journal_dir"], folder)
            if page:
                journal.log(f"[{year}年] 阅读页已更新: {page}")
        except Exception as e:
            journal.log(f"[{year}年] 更新阅读页失败: {e}")
    except Exception as e:
        journal.log(f"[{year}年] 写入杂志失败: {e}")
    # 电影剧本板块已改为阅读页「互动剧本工坊」小游戏，由玩家自由组合元素并手动点击生成，不再随杂志自动生成。
