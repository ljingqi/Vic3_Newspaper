# -*- coding: utf-8 -*-
"""统一条件提示词引擎 (prompt_engine.py)
=========================================
借鉴 Roman v163 架构: 零 IO、零存档依赖、纯函数可单测。
把信号抽取下沉到「事实渲染之后」，根据本节/本卷实际落入的史料与特征，
动态装配自然语言约稿说明（写作重心、章节结构、弹性篇幅）。

全程严守项目两条铁律:
  1. no-negative-prompts: 全部面向模型的文案 100% 正向表述，零禁令词、零工程流水线腔；
  2. prompt-last: 政体沿革、数字方向、旧战过滤、时间边界与排版去重由程序确定性完成，
     本引擎只生成文学与史学层面的写作引导。
"""

import re
import style
import legal_status as LS

# ---------------------------------------------------------------------------
# 弹性实料密度定档
# ---------------------------------------------------------------------------

EPILOGUE_LENGTH_GUIDES = {
    "lean": {
        "range": (650, 1000),
        "text": "正文约 650 至 1000 字。本卷实料精悍，笔墨力求洗练紧致，写足既有筋骨，寻常岁月凝练带过。",
    },
    "standard": {
        "range": (1100, 1700),
        "text": "正文约 1100 至 1700 字。详略得当，重笔落在关键转折与结构张力上，平淡经过一笔带过。",
    },
    "rich": {
        "range": (1700, 2400),
        "text": "正文约 1700 至 2400 字。本卷史料丰赡，按因果主线择重铺展，同类细事合笔收束，使脉络清朗而主次分明。",
    },
}

EPILOGUE_STRUCTURE_GUIDES = {
    "lean": (
        "卷首一段点明本期总气象；卷内按上述线索自然分为 2 节（或直写为连贯短章），"
        "每节以三级标题（### …）自拟凝练的史书专题名；卷末一段自然收束本期的沉淀与伏笔。"
    ),
    "standard": (
        "卷首以一段总起本期的时代气象；卷内按上述主线自然分为 3 节，"
        "每节以三级标题（### …）自拟贴合史实的史书专题名，将彼此牵动的政局、财计、战事与民生有机织入叙事；"
        "卷末以一段沉着的总束沉淀本期的转折与余波。"
    ),
    "rich": (
        "卷首以一段总起本期的时代气象；卷内按上述主线自然分为 3 至 4 节，"
        "每节以三级标题（### …）自拟贴合史实的史书专题名，按因果脉络统筹政制、国库、战局与社会变迁；"
        "卷末以一段沉着的总束沉淀本期的历史转折与长远张力。"
    ),
}

BIO_LENGTH_GUIDES = {
    "short": {
        "range": (1000, 1500),
        "text": "正文约 1000 至 1500 字，按童年与少年片断分为 3 节，每节约 350 至 500 字，聚焦家计、日常与初见世事的瞬间。",
    },
    "truncate": {
        "range": (2200, 3000),
        "text": "正文约 2200 至 3000 字，按成长与立身阶段分为 4 至 5 节，每节约 500 至 650 字，随岁月推移从容铺陈至封档之年。",
    },
    "truncate_mid": {
        "range": (2200, 3000),
        "text": "正文约 2200 至 3000 字，按成长与立身阶段分为 4 至 5 节，每节约 500 至 650 字，随岁月推移从容铺陈至封档之年。",
    },
    "truncate_long": {
        "range": (3000, 4000),
        "text": "正文约 3000 至 4000 字，按童稚、求学、立业、成家、中年转折等阶段分为 6 至 7 节，每节约 500 至 650 字，从容写透各阶段的生活场景与岁月推移。",
    },
    "full": {
        "range": (3400, 4500),
        "text": "正文约 3400 至 4500 字，按人生阶段分为 6 至 8 节，每节约 500 至 650 字，从出生写到终老，详略错落、余韵绵长。",
    },
}


# ---------------------------------------------------------------------------
# 一、封档总评：信号抽取与动态装配
# ---------------------------------------------------------------------------

def epilogue_density_tier(facts_chars, n_events, years):
    """按本卷实际发给模型的史料字数、大事数与跨度定档: lean / standard / rich。"""
    if facts_chars < 950 or (years <= 4 and n_events <= 3):
        return "lean"
    if facts_chars > 2100 or (n_events >= 12 and facts_chars >= 1500):
        return "rich"
    return "standard"


def epilogue_volume_length(tier):
    """返回 (lo, hi, guide_text)。"""
    spec = EPILOGUE_LENGTH_GUIDES.get(tier, EPILOGUE_LENGTH_GUIDES["standard"])
    lo, hi = spec["range"]
    return lo, hi, spec["text"]


def extract_epilogue_volume_signals(
    *,
    sphere,
    vol_no,
    n_volumes,
    start,
    end,
    years,
    start_govt,
    end_govt,
    rulers,
    has_war,
    war_count,
    has_fiscal,
    fiscal_dominant,
    has_trade,
    trade_status,
    has_law,
    has_epidemic,
    has_territory_change,
    has_tech,
    has_world_wars,
    n_events,
    facts_chars,
    start_name="",
    end_name="",
    has_politics=False,
    has_election=False,
    has_movement_crisis=False,
    has_bankruptcy=False,
    has_finance=False,
    has_diplomacy=False,
    has_regions=False,
    has_minor_laws=False,
    has_stock_market=None,
    has_inflation_gdp=None,
    has_urban=None,
    has_rail_or_tram=None,
    has_rail=None,
    has_tram=None,
    has_pollution=None,
    has_decrees=None,
    has_gp_rank=None,
    has_pacts=None,
    has_subjects=None,
    has_elections=None,
):
    """汇总单卷确定性历史信号 (纯函数，供 compose_epilogue_volume_brief 使用)。"""
    if n_volumes <= 1:
        vol_pos = "only"
    elif vol_no == 1:
        vol_pos = "first"
    elif vol_no == n_volumes:
        vol_pos = "last"
    else:
        vol_pos = "mid"
    tier = epilogue_density_tier(facts_chars, n_events, years)

    # 细粒度信号向后兼容回退: 仅当整组细粒度参数均未显式传入时回退旧粗粒度布尔值
    if has_stock_market is None and has_inflation_gdp is None:
        eff_stock_market = bool(has_finance)
        eff_inflation_gdp = bool(has_finance)
    else:
        eff_stock_market = bool(has_stock_market)
        eff_inflation_gdp = bool(has_inflation_gdp)

    if (has_urban is None and has_rail_or_tram is None
            and has_pollution is None and has_decrees is None):
        eff_urban = bool(has_regions)
        eff_rail_or_tram = bool(has_regions)
        eff_pollution = bool(has_regions)
        eff_decrees = bool(has_regions)
    else:
        eff_urban = bool(has_urban)
        eff_rail_or_tram = bool(has_rail_or_tram) or bool(has_rail) or bool(has_tram)
        eff_pollution = bool(has_pollution)
        eff_decrees = bool(has_decrees)

    if has_gp_rank is None and has_pacts is None and has_subjects is None:
        eff_gp_rank = bool(has_diplomacy)
        eff_pacts = bool(has_diplomacy)
        eff_subjects = bool(has_diplomacy)
    else:
        eff_gp_rank = bool(has_gp_rank)
        eff_pacts = bool(has_pacts)
        eff_subjects = bool(has_subjects)

    eff_elections = bool(has_election) if has_elections is None else bool(has_elections)

    return {
        "sphere": sphere or style.SPHERE_OTHER,
        "vol_no": vol_no,
        "n_volumes": n_volumes,
        "vol_pos": vol_pos,
        "start": start,
        "end": end,
        "years": years,
        "start_name": start_name or "",
        "end_name": end_name or "",
        "name_changed": bool(start_name and end_name and start_name != end_name),
        "start_govt": start_govt or "",
        "end_govt": end_govt or "",
        "govt_changed": bool(start_govt and end_govt and start_govt != end_govt),
        "rulers": [r for r in (rulers or []) if r],
        "rulers_changed": len([r for r in (rulers or []) if r]) > 1,
        "has_war": bool(has_war),
        "war_count": int(war_count or 0),
        "has_fiscal": bool(has_fiscal),
        "fiscal_dominant": fiscal_dominant or "",   # "deficit" | "surplus" | "mixed" | ""
        "has_trade": bool(has_trade),
        "trade_status": trade_status or "",         # "出超" | "入超" | ""
        "has_law": bool(has_law),
        "has_epidemic": bool(has_epidemic),
        "has_territory_change": bool(has_territory_change),
        "has_tech": bool(has_tech),
        "has_world_wars": bool(has_world_wars),
        "has_politics": bool(has_politics),
        "has_election": bool(has_election),
        "has_elections": eff_elections,
        "has_movement_crisis": bool(has_movement_crisis),
        "has_bankruptcy": bool(has_bankruptcy),
        "has_finance": bool(has_finance) or eff_stock_market or eff_inflation_gdp,
        "has_stock_market": eff_stock_market,
        "has_inflation_gdp": eff_inflation_gdp,
        "has_diplomacy": bool(has_diplomacy) or eff_gp_rank or eff_pacts or eff_subjects,
        "has_gp_rank": eff_gp_rank,
        "has_pacts": eff_pacts,
        "has_subjects": eff_subjects,
        "has_regions": bool(has_regions) or eff_urban or eff_rail_or_tram or eff_pollution or eff_decrees,
        "has_urban": eff_urban,
        "has_rail_or_tram": eff_rail_or_tram,
        "has_rail": has_rail,
        "has_tram": has_tram,
        "has_pollution": eff_pollution,
        "has_decrees": eff_decrees,
        "has_minor_laws": bool(has_minor_laws),
        "n_events": int(n_events or 0),
        "facts_chars": int(facts_chars or 0),
        "density_tier": tier,
    }


def compose_epilogue_volume_brief(signals):
    """由单卷信号装配自然语言写作重心、结构指引与弹性篇幅。"""
    s = signals
    clauses = []

    # 1. 政体、派系与中枢主线
    pol_bits = []
    if s["govt_changed"]:
        reorg_target = "议会、官僚与军权格局" if s.get("has_elections") else "中枢官僚与军权格局"
        pol_bits.append(
            f"交代国家由「{s['start_govt']}」转入「{s['end_govt']}」的制度变迁，"
            f"讲清转型前后的法理更迭、执政核心改组以及{reorg_target}的实务重组"
        )
    elif s["end_govt"]:
        if s["rulers_changed"]:
            pol_bits.append(
                f"立足本卷{s['end_govt']}的政治架构，交代元首更迭与执政力量的消长"
            )
        else:
            pol_bits.append(
                f"立足本卷{s['end_govt']}的统治秩序，写清中枢运转与权力格局"
            )
    if s.get("has_politics") or s.get("has_election") or s.get("has_movement_crisis"):
        sub_pol = []
        if s.get("has_politics"):
            sub_pol.append("各利益集团的势力消长与执政联盟重组")
        if s.get("has_election"):
            sub_pol.append("全国大选与政党票势")
        if s.get("has_movement_crisis"):
            sub_pol.append("激进政治运动对政局的牵动")
        pol_bits.append("写明" + "、".join(sub_pol))
    if pol_bits:
        clauses.append("，".join(pol_bits))

    # 2. 立法改废与单行法规
    if s["has_law"] and s.get("has_minor_laws"):
        clauses.append("剖析新颁废止的基本法与随经济技术演进的单行法规背后的社会诉求及国家职能变迁")
    elif s["has_law"]:
        clauses.append("剖析新颁与废止法律背后的社会诉求及国家职能变迁")
    elif s.get("has_minor_laws"):
        clauses.append("交代随经济与技术发展相继落地的单行法规如何重塑国家治理")

    # 3. 经济、财政、金融与贸易
    econ_bits = ["经济体量与产业脉动"]
    if s["has_fiscal"]:
        if s["fiscal_dominant"] == "deficit":
            econ_bits.append("国库赤字与岁入岁出结构")
        elif s["fiscal_dominant"] == "surplus":
            econ_bits.append("国库盈余与公共开支取向")
        else:
            econ_bits.append("国库收支消长与财政结构")
    if s.get("has_bankruptcy"):
        econ_bits.append("国家破产冲击下的债务清零、威望下挫与财政善后")
    fin_bits = []
    if s.get("has_stock_market"):
        fin_bits.append("股市起落与龙头实业更迭")
    if s.get("has_inflation_gdp"):
        fin_bits.append("物价通胀与实际产出增速")
    if fin_bits:
        econ_bits.append("、".join(fin_bits))
    if s["has_trade"]:
        if s["trade_status"]:
            econ_bits.append(f"对外贸易{s['trade_status']}格局及大宗进出口流向")
        else:
            econ_bits.append("对外贸易与大宗进出口格局")
    clauses.append("贯通" + "、".join(econ_bits))

    # 4. 战争、疆域与外交
    if s["has_war"]:
        war_phrase = "多场战事" if s["war_count"] >= 2 else "战事"
        if s["has_territory_change"]:
            clauses.append(
                f"写透本卷{war_phrase}的缘起、战争目的、伤亡耗资与疆域进退，交代对外位次与盟敌格局的变化"
            )
        else:
            clauses.append(
                f"写透本卷{war_phrase}的缘起、战争目的、伤亡耗资与外交后果，交代战火对内政与国库的牵动"
            )
    elif s["has_territory_change"] or s.get("has_gp_rank") or s.get("has_subjects") or s.get("has_pacts"):
        dip_bits = []
        if s["has_territory_change"]:
            dip_bits.append("疆域变动")
        if s.get("has_gp_rank"):
            dip_bits.append("国际位次沉浮")
        if s.get("has_subjects"):
            dip_bits.append("属国关系")
        if s.get("has_pacts"):
            dip_bits.append("外交阵线演变")
        clauses.append("交代本卷" + "、".join(dip_bits))
    elif s["has_world_wars"]:
        clauses.append("交代本国在列强竞逐与外部战火中的处境与对外姿态")

    # 5. 人口、地方城市化、疫病与技术
    soc_bits = ["人口增减、职业与族群分布、识字率及生活水平的实际冷暖"]
    reg_bits = []
    if s.get("has_urban"):
        reg_bits.append("核心州城镇化崛起")
    if s.get("has_rail_or_tram"):
        if s.get("has_rail") and s.get("has_tram"):
            reg_bits.append("铁路与电车铺开")
        elif s.get("has_rail") and s.get("has_tram") is False:
            reg_bits.append("铁路干线延伸")
        elif s.get("has_tram") and s.get("has_rail") is False:
            reg_bits.append("市政电车铺开")
        else:
            reg_bits.append("交通市政延伸")
    if s.get("has_decrees"):
        reg_bits.append("地方重点政令")
    if s.get("has_pollution"):
        reg_bits.append("工业烟尘的地域分化")
    if reg_bits:
        soc_bits.append("、".join(reg_bits))
    if s["has_epidemic"]:
        soc_bits.append("疫病爆发对地方人口与社会秩序的冲击")
    if s["has_tech"]:
        soc_bits.append("新技术的落地如何重塑生产、交通与社会观念")
    clauses.append("落笔于" + "，并写清".join(soc_bits))

    # 6. 卷位收束视角
    if s["vol_pos"] in ("last", "only"):
        closing = f"卷末收束于 {s['end']} 年之际的历史格局，点出已经固化的结构与留待后世面对的长远课题。"
    elif s["vol_pos"] == "first":
        closing = "卷末自然沉淀这一开端时期留给后续年代的制度与社会伏笔。"
    else:
        closing = "卷末自然承前启后，沉淀本卷留给下一阶段的历史张力。"

    if s.get("name_changed"):
        lead = (
            f"本卷叙写 {s['start']}—{s['end']} 年共 {s['years']} 年的历史进程，"
            f"国号于卷内由「{s['start_name']}」转为「{s['end_name']}」，按各年实有国号称呼本国："
        )
    elif s.get("end_name"):
        lead = f"本卷叙写 {s['start']}—{s['end']} 年间{s['end_name']}共 {s['years']} 年的历史进程："
    else:
        lead = f"本卷叙写 {s['start']}—{s['end']} 年共 {s['years']} 年的历史进程："
    dynamic_brief = lead + "；".join(clauses) + "。" + closing
    tier = s["density_tier"]
    lo, hi, length_guide = epilogue_volume_length(tier)
    structure_guide = EPILOGUE_STRUCTURE_GUIDES.get(tier, EPILOGUE_STRUCTURE_GUIDES["standard"])
    return {
        "dynamic_brief": dynamic_brief,
        "structure_guide": structure_guide,
        "length_guide": length_guide,
        "lo": lo,
        "hi": hi,
        "density_tier": tier,
    }


def compose_epilogue_intro_brief(*, start, end, span, n_volumes,
                                 govt_changed, start_govt, end_govt,
                                 has_trade, has_war,
                                 start_name="", end_name=""):
    """装配封档总评《序论》的动态约稿说明。"""
    if n_volumes <= 1:
        length_guide = "正文约 320 至 480 字，分 2 至 3 段自然展开。"
        arc_clause = f"自然点出本卷（{start}—{end} 年）所聚焦的核心局面与历史脉络"
    else:
        length_guide = "正文约 450 至 650 字，分 3 段自然展开。"
        arc_clause = f"提纲挈领交代全书 {n_volumes} 卷的分期脉络与时代递进"

    theme_bits = []
    if govt_changed:
        theme_bits.append(f"政体自{start_govt}转向{end_govt}的制度演进")
    else:
        theme_bits.append(f"{end_govt or '现行体制'}之下权力运转的延展与调试")
    if has_trade:
        theme_bits.append("产出增长、商贸流向与普通人生计之间的张力")
    else:
        theme_bits.append("经济增长、人口迁徙与民众生活冷暖之间的落差")
    if has_war:
        theme_bits.append("对外征伐、疆域盈缩与国际位次的沉浮")
    else:
        theme_bits.append("这个国家在列强环伺的国际体系中的自处之道")

    if start_name and end_name and start_name != end_name:
        open_clause = (
            f"开篇以 {start} 年的{start_name}与 {end} 年的{end_name}作宏观对照，"
            f"依各年代实有国号称呼本国，点缀最具分量的两三个关键数字；"
        )
    else:
        open_clause = (
            f"开篇以 {start} 年与 {end} 年的宏观对照立起全书气象，点缀最具分量的两三个关键数字；"
        )
    dynamic_brief = (
        open_clause
        + f"中段以流畅的史论散文自然引出贯穿这 {span} 年的深层历史张力——"
        + "、".join(theme_bits) + f"；末段{arc_clause}，留出开卷的纵深感。"
    )
    return {
        "dynamic_brief": dynamic_brief,
        "length_guide": length_guide,
        "min_chars": 260 if n_volumes <= 1 else 360,
    }


def compose_epilogue_outro_brief(*, start, end, span, n_volumes,
                                 govt_changed, start_govt, end_govt,
                                 has_war, has_trade,
                                 start_name="", end_name=""):
    """装配封档总评《尾声》的动态约稿说明。"""
    length_guide = (
        "正文约 300 至 450 字，分 2 至 3 段沉着收束。"
        if n_volumes <= 1
        else "正文约 380 至 560 字，分 3 段沉着收束。"
    )
    axis = []
    if govt_changed:
        axis.append(f"从{start_govt}到{end_govt}的体制沉淀")
    else:
        axis.append(f"{end_govt or '既有体制'}历经 {span} 年后的稳固与限度")
    if has_trade:
        axis.append("增长、财政与对外贸易的结构性得失")
    else:
        axis.append("物质积累与社会民生的深层得失")
    if has_war:
        axis.append("战火与外交所换来的国际位置及其代价")
    else:
        axis.append("和平年代里的外部位置与内在潜流")

    if start_name and end_name and start_name != end_name:
        span_phrase = f"{start} 年的{start_name}至 {end} 年的{end_name}间"
    else:
        span_phrase = f"{start}—{end} 年"
    dynamic_brief = (
        f"以史家回望的眼光总括 {span_phrase}的变与不变，聚焦"
        + "、".join(axis)
        + f"，择最关键的两三个年代与数字作锚点；"
        f"再剖析这 {span} 年沉淀下来的制度惯性、社会结构与悬而未决的历史课题；"
        f"末句以冷静而有余韵的历史定格收束全书。"
    )
    return {
        "dynamic_brief": dynamic_brief,
        "length_guide": length_guide,
        "min_chars": 240,
    }


def compose_epilogue_bio_brief(*, bio_mode, person, start, end, nodes):
    """装配《同龄人》社会微史人物志的动态约稿说明。"""
    span = max(1, int(end) - int(start) + 1)
    if bio_mode == "truncate":
        guide_key = "truncate_long" if span >= 30 else "truncate_mid"
    else:
        guide_key = bio_mode
    guide_spec = BIO_LENGTH_GUIDES.get(guide_key, BIO_LENGTH_GUIDES["truncate_mid"])
    lo, hi = guide_spec["range"]
    end_age = end - person["birth_year"]

    # 探测传主真实经历过的具体生活线索，做到「实有才引导」
    sources = {n.get("source") for n in (nodes or [])}
    edu_law = str(person.get("education_law") or "")
    has_school_env = (
        edu_law not in ("", "law_no_schools")
        or any(
            any(w in str(n.get("text") or "") for w in ("学堂", "学校", "校园"))
            for n in (nodes or [])
        )
    )
    threads = [
        f"从 {person['birth_year']} 年出生地{person['place']}的家境、营生与早年衣食住行起笔，"
        f"顺着人生节点自然写出一生中饭食、衣着、居所与出行的具体变化"
    ]
    if person.get("culture_changed") and person.get("official_name"):
        threads.append(
            f"写清{person['assim_year']}年前后因公民权法改用登记名「{person['official_name']}」的语言与身份落差"
        )
    elif person.get("children_assimilate"):
        if has_school_env:
            threads.append("写清家中母语与下一代学堂语文之间的代际过渡")
        else:
            threads.append("写清家中母语与下一代日常语文之间的代际过渡")
    if person.get("convert"):
        threads.append("写清国教体制下改宗与家中旧礼并存的微妙处境")
    if "wars" in sources:
        threads.append("战争经由征兵名册、配给、物价或后方转产渗入日常，只写人物亲眼所见的一角")
    if "epidemic" in sources:
        threads.append("疫病经由钟声、街巷传闻与邻里丧亲落在日常生活里")
    if "laws" in sources:
        if has_school_env:
            threads.append("新法经由学堂课本、税单、工钱或地方布告改变家里的日常")
        else:
            threads.append("新法经由税单、工钱、身份规章或地方布告改变家里的日常")

    # 聚合最终入表节点的正向叙事重心：nodes 与约稿严格同源，避免把未入表事件塞进约稿引起脱节；
    # 无 nodes 时回退 fired_events 兼容旧单测。
    fired = list(person.get("fired_events") or [])
    node_ids = {n.get("id") for n in (nodes or []) if n.get("id")}
    if node_ids:
        cue_rows = [n for n in (nodes or []) if n.get("brief_cue")]
        # 若某入表节点合并了多条事件（event_ids），一并带出同表合并事件的线索
        merged_ids = set()
        for n in (nodes or []):
            for eid in (n.get("event_ids") or []):
                if eid:
                    merged_ids.add(eid)
        for e in fired:
            if e.get("id") in merged_ids and e.get("id") not in node_ids:
                cue_rows.append(e)
    else:
        cue_rows = list(fired) + [n for n in (nodes or []) if n.get("id") and n.get("id") not in {e.get("id") for e in fired}]
    scored_cues = []
    seen_chains = {}
    for n in cue_rows:
        cue = (n.get("brief_cue") or "").strip()
        cid = n.get("chain_id")
        if cid:
            seen_chains[cid] = seen_chains.get(cid, 0) + 1
        if cue:
            prio = (3 if n.get("severity") == "heavy" else (2 if cid else 1), n.get("chain_stage") or 0)
            scored_cues.append((prio, cue))
    scored_cues.sort(key=lambda x: x[0], reverse=True)
    event_cues = []
    for _p, cue in scored_cues:
        if cue not in event_cues:
            event_cues.append(cue)
    threads.extend(event_cues)
    has_chain = any(v >= 2 for v in seen_chains.values())
    if len(person.get("migration_trail") or []) > 1:
        threads.append("顺着迁徙轨迹写出每一处落脚点的水土、营生与街巷差异")
    if person.get("health_flags"):
        threads.append("让身体上的旧伤或随身物件在后续岁月里反复回响，成为真实的年岁刻度")
    if has_chain:
        threads.append("写清命运前因与后果之间的呼应，让早年的学徒、受雇、迁徙或从军在后来的转折里见出回响")
    # 法权事实行：传主身份、妇女法/监护、能力、账本、住居、关键法权转换。
    # 只有状态机确实给出法权字段时才加（兼容旧的单测样本）。
    if person.get("legal_status") or person.get("women_law"):
        bst = (person.get("state_by_year") or {}).get(person["birth_year"]) or {}
        end_y = min(int(end), int(person.get("death_year") or end))
        est = (person.get("state_by_year") or {}).get(end_y) or {}
        ls0 = bst.get("legal_status") or person.get("legal_status") or "free"
        parent_mode = bst.get("parent_enslaved_mode") or person.get("parent_enslaved_mode")
        trans = person.get("legal_transitions") or {}
        kinds = {((t.get("kind") if isinstance(t, dict) else str(t))) for t in trans.values()}
        legal_bits = []
        if parent_mode == "debt" and ls0 == "free":
            legal_bits.append("传主身份为债奴子女：本生而自由，父亲为在册债奴、家中债契在身")
            for ty, tr in trans.items():
                if (tr.get("kind") if isinstance(tr, dict) else str(tr)) == "debt_household_released":
                    legal_bits.append(f"{ty} 年写父辈债役解除、家中债契作废；她本人本生而自由，身份从未入奴籍")
                    break
        elif ls0 == "enslaved":
            legal_bits.append("传主为在册奴籍，身份自出生随父母取得；获释之年写本人除籍、凭自由身份安排生计")
        elif ls0 == "serf":
            legal_bits.append("传主为农奴身份，附着于土地；解放之年写本人脱籍、转为自由身")
        elif ls0 in ("free", "freed"):
            legal_bits.append("传主为自由身" + ("（已获释）" if ls0 == "freed" else ""))
        if "emancipated" in kinds and ls0 != "enslaved":
            legal_bits.append("按事件记载写本人获释、奴籍除名")
        if "serf_emancipated" in kinds:
            legal_bits.append("按事件记载写本人农奴解放")
        sby_all = person.get("state_by_year") or {}
        wl_chain = []
        for yk in sorted(sby_all):
            if yk > end_y:
                break
            wlk = (sby_all[yk] or {}).get("women_law")
            if wlk and (not wl_chain or wl_chain[-1][1] != wlk):
                wl_chain.append((yk, wlk))
        wl = bst.get("women_law") or person.get("women_law") or ""
        wp = LS.women_profile(wl) if wl else {}
        if person.get("gender") == "female":
            if len(wl_chain) > 1:
                wl_steps = " → ".join(
                    f"{yk}年《{(LS.women_profile(wk) or {}).get('name') or wk}》"
                    for yk, wk in wl_chain
                )
                legal_bits.append(f"妇女法随时代演进：{wl_steps}，各阶段按当年法权书写她的持家、置产、受雇与参政变化")
            elif wp:
                gk = bst.get("guardian_kind") or "self"
                gl = {"self": "本人", "father": "父亲", "mother": "母亲", "husband": "丈夫",
                      "adult_son": "成年子女", "owner": "主家", "lord": "领主"}.get(gk, "家中长辈")
                legal_bits.append(f"妇女法为《{wp.get('name')}》，监护依{gl}")
        caps_ref = (est.get("capabilities") if est else None) or bst.get("capabilities") or person.get("initial_capabilities") or {}
        if caps_ref:
            if not caps_ref.get("wage_work") and not caps_ref.get("property"):
                legal_bits.append("按当年法权，她以家庭农活和家务为主，日常经济安排依父亲与家庭")
            elif not caps_ref.get("wage_work"):
                legal_bits.append("按当年法权，她可置产、立约、理财并帮家庭农活，受雇领薪与独立迁徙依妇女法尚待开放")
            elif not caps_ref.get("independent_move"):
                legal_bits.append("按当年法权，她可受雇领薪、置产立约，独立迁徙与公职依妇女法尚待开放")
            elif not caps_ref.get("vote"):
                legal_bits.append("按当年法权，她可受雇领薪、置产立约与独立迁徙，投票与公职依妇女法尚待开放")
            else:
                legal_bits.append(f"至 {end_y} 年她已享有完整民事与选举权利，可独立置产、立约、受雇与参与公共投票")
        if est:
            sav = float(est.get("savings_mhc") or 0.0)
            pos = int(est.get("years_positive_saving") or 0)
            ht = est.get("home_tenure") or "kin"
            hz = {"kin": "与父母同住旧家屋", "spouse_family": "随夫家居住", "rented": "租屋而居",
                  "employer": "寄住雇主家", "owned_small": "住自家小店后屋", "owned_courtyard": "自有庭院"}.get(ht, "与家人同住旧屋")
            home_bits = f"至 {end_y} 年居住为{hz}"
            if int(est.get("servant_count") or 0) > 0:
                home_bits += f"，仆役 {int(est.get('servant_count'))} 人"
            if int(est.get("livestock") or 0) > 0:
                home_bits += f"，自养马匹 {int(est.get('livestock'))} 头"
            home_bits += "，居所器用与出行方式顺着各年衣食住行节点所记的实有路网与市政条件自然演进"
            legal_bits.append(
                f"据家中账本，至 {end_y} 年可支配储蓄约 {sav:.1f} 个月家庭消费、正结余年份 {pos} 年；"
                + home_bits)
        if legal_bits:
            threads.append("法权与家计事实：" + "；".join(legal_bits))

    if bio_mode == "short":
        closing = (
            f"全篇止于 {end} 年（传主时年 {end_age} 岁），聚焦童年与家计片段，"
            f"末尾停在 {end} 年寻常一日的具体物件或动作上。"
        )
    elif bio_mode == "full":
        closing = (
            f"全篇从 {person['birth_year']} 年写至 {person['death_year']} 年去世"
            f"（享年 {person['death_age']} 岁），结尾停在身后的一件寻常遗物、一行登记或静谧日常上。"
        )
    else:
        closing = (
            f"全篇时间线严格止于 {end} 年，彼时传主 {end_age} 岁仍在世，前路犹长；"
            f"末节落在 {end} 年的一次日常光景与具体物件上，余韵收束。"
        )

    dynamic_brief = "；".join(threads) + "。" + closing
    return {
        "dynamic_brief": dynamic_brief,
        "length_guide": guide_spec["text"],
        "lo": lo,
        "hi": hi,
    }


# ---------------------------------------------------------------------------
# 二、报纸专栏：13 板块信号抽取与动态约稿装配
# ---------------------------------------------------------------------------

_NEWSPAPER_PACING_GUIDES = {
    "lean": "本栏实料精悍，笔墨洗练紧致，写足既有筋骨即可自然收束。",
    "standard": "",
    "rich": "本栏实料丰赡，按轻重缓急择要展开，同类细目合笔带过。",
}


_VOTING_DOPS = frozenset((
    "law_landed_voting", "law_wealth_voting", "law_census_voting",
    "law_universal_suffrage", "law_labour_suffrage", "law_single_party_state",
))
_CHRISTIAN_RELIGIONS = frozenset((
    "catholic", "protestant", "orthodox", "oriental_orthodox",
))
_ISLAMIC_RELIGIONS = frozenset(("sunni", "shiite", "ibadi"))
_EASTERN_RELIGIONS = frozenset((
    "confucian", "mahayana", "gelugpa", "shinto", "theravada", "hindu", "sikh",
))
_SCHOOL_LAW_MAP = {
    "law_public_schools": "公立学堂",
    "law_religious_schools": "教会学堂",
    "law_private_schools": "私立学堂",
}
_HEALTH_LAW_MAP = {
    "law_public_health_insurance": "公立医局",
    "law_charitable_health_system": "慈善医馆",
    "law_private_health_insurance": "私立诊所",
}
_DISEASE_HEALTH_VENUE_MAP = {
    "law_public_health_insurance": "公立医局与隔离所",
    "law_charitable_health_system": "慈善医馆与善堂",
    "law_private_health_insurance": "私立诊所与药铺",
}


def _data_has_elections(data):
    """纯数据判定当前国家是否处于选举体制 (与 journal.has_elections 同口径)。"""
    if not isinstance(data, dict):
        return False
    dop = data.get("dop_law")
    if dop not in _VOTING_DOPS:
        return False
    return bool((data.get("election") or {}).get("parties"))


def free_speech_posture(data):
    """返回当前言论自由法律对应的编辑部行文分寸短语；缺失时返回空串。

    与 journal._letters_stance_guide 同口径:
      1. 一党制国家 (law_single_party_state) 统一按 law_outlawed_dissent 口径;
      2. 无议会选举国家将 FREE_SPEECH_FLAVOR 中的「议会辩论/议会」替换为「朝野议论/政务」。
    """
    if not isinstance(data, dict):
        return ""
    active_laws = set(data.get("active_laws") or [])
    if data.get("dop_law") == "law_single_party_state" or "law_single_party_state" in active_laws:
        fs_law = "law_outlawed_dissent"
    else:
        fs_law = data.get("free_speech_law")
    if not fs_law:
        return ""
    text = style.FREE_SPEECH_FLAVOR.get(fs_law, "")
    if text and not _data_has_elections(data):
        text = text.replace("议会辩论", "朝野议论").replace("议会", "政务")
    return text


def newspaper_density_tier(key, facts_chars):
    """按报纸单栏实发素材字数给出温和的详略档位 (不设死字数框)。"""
    if key in ("headline", "ads", "letters"):
        return "standard"
    if facts_chars < 220:
        return "lean"
    if facts_chars > 1200:
        return "rich"
    return "standard"


def extract_newspaper_signals(
    key,
    data,
    st,
    facts,
    *,
    has_law_activity=False,
    has_elections=False,
    family_title="民生访谈",
    upper_chamber=None,
):
    """在 render_section_facts 之后抽取报纸单栏的确定性信号 (纯函数)。"""
    data = data or {}
    facts = facts or ""
    active_laws = set(data.get("active_laws") or [])
    dop_v = data.get("dop_law") or ""
    is_single_party = (dop_v == "law_single_party_state") or ("law_single_party_state" in active_laws)
    if active_laws:
        has_schools = (
            "law_no_schools" not in active_laws
            and any(k in active_laws for k in _SCHOOL_LAW_MAP)
        )
        has_health = (
            "law_no_health_system" not in active_laws
            and any(k in active_laws for k in _HEALTH_LAW_MAP)
        )
    else:
        has_schools = (data.get("education_law") or "") in _SCHOOL_LAW_MAP
        has_health = (data.get("health_law") or "") in _HEALTH_LAW_MAP
    has_railways = bool(
        ((data.get("map") or {}).get("railways"))
        or any(
            isinstance(s, dict) and "railway" in (s.get("facilities") or [])
            for s in (data.get("states") or [])
        )
    )
    rel = str(data.get("religion") or "").lower()
    is_state_atheism = ("law_state_atheism" in active_laws) or (rel == "atheist")
    upper_name = str(upper_chamber or "").strip() or "上院"
    peer = data.get("top_sol_peer") or {}
    psol = peer.get("sol")
    peer_modest = (
        key == "peer" and isinstance(psol, (int, float)) and psol < 15
    )

    iv_map = {
        "family": "family_interview",
        "peer": "top_sol_peer",
        "unemployed": "unemployed_interview",
    }
    iv_has_movements = False
    if key in iv_map:
        iv = data.get(iv_map[key])
        if isinstance(iv, dict):
            iv_has_movements = bool(iv.get("political_movements"))
        else:
            iv_has_movements = "政治运动" in facts

    fiscal = data.get("fiscal") or {}
    has_fiscal = bool(fiscal) or ("国家财政" in facts)
    pct = fiscal.get("balance_pct_gdp")
    fiscal_status = ""
    if isinstance(pct, (int, float)):
        fiscal_status = "盈余" if pct > 0 else ("赤字" if pct < 0 else "收支相抵")

    trade = data.get("trade") or {}
    has_trade = bool(trade) or ("对外贸易" in facts)
    trade_status = str(trade.get("status") or "")

    posture = free_speech_posture(data) if key in ("headline", "comment", "politics", "letters") else ""

    st_dict = st if isinstance(st, dict) else {}
    tier_v = st_dict.get("tier")
    if isinstance(tier_v, (int, float)):
        modern_tier = tier_v >= 3
    else:
        sid_v = st_dict.get("id")
        modern_tier = (sid_v != 1) if sid_v is not None else True

    iv_obj = data.get(iv_map[key]) if key in iv_map else None
    iv_sol = iv_obj.get("sol") if isinstance(iv_obj, dict) else None
    iv_tight_budget = (
        ("家计余量：" in facts)
        or ("收支缺口" in facts and (not isinstance(iv_sol, (int, float)) or iv_sol < 15))
        or ("恩格尔系数" in facts and isinstance(iv_sol, (int, float)) and iv_sol < 15)
    )
    iv_price_squeeze = "采买痛点：" in facts
    iv_cushion = "家底与退路：" in facts
    iv_migrant = "系外来/迁徙定居" in facts
    iv_discriminated = any(
        t in facts for t in ("暴力敌视", "文化抹除", "公开歧视", "二等公民")
    )

    bk = data.get("bankruptcy") or {}
    has_bankruptcy_new = bool(bk.get("declared_this_year")) or ("宣布国家破产" in facts) or ("- 国家破产：" in facts)
    has_default = bool(bk.get("in_default")) or ("国库违约" in facts) or ("进入违约状态" in facts)
    has_power_bankruptcy = ("国际财政异动" in facts) or ("本年宣布国家破产" in facts)
    cp = data.get("coup") or {}
    has_coup_new = bool(cp.get("occurred_this_year")) or ("- 本年政变：" in facts) or ("- 本年未遂政变：" in facts) or ("- 政局剧变：" in facts) or ("挫败一场" in facts and "政变企图" in facts)
    coup_outcome = cp.get("outcome") or ("failed" if ("未遂政变" in facts or "挫败一场" in facts) else ("succeeded" if has_coup_new else ""))
    has_power_coup = ("国际政局异动" in facts) or ("本年爆发政变" in facts) or ("本年挫败政变企图" in facts)
    has_power_movements = (
        any(isinstance(p, dict) and not p.get("is_player") and (p.get("movements") or [])
            for p in (data.get("powers") or []))
        or any(k in facts for k in (
            "引发街头抗议", "爆发街头暴力冲突", "遭当局严厉镇压",
            "逼近内战危机", "逼近分离危机", "本年新起",
        ))
    )
    has_power_rank_change = "列强位次变动" in facts
    has_politician_scandal = ("政坛风闻与人物批评" in facts)
    has_agitator_scandal = any(
        t in facts for t in ("花边传闻", "官报痛斥", "人物风闻与追问", "街巷传闻与非议", "小报花边与热议")
    )
    try:
        import scandal_engine as _se_pe
        scandal_tone = _se_pe.detect_scandal_tone(data)
    except Exception:
        scandal_tone = "balanced"

    has_turmoil_hotspot = ("地方动乱与弹压态势：" in facts) or ("地方社会动荡实景" in facts)
    has_violent_suppression_state = has_turmoil_hotspot and ("暴力镇压" in facts)
    has_turmoil_barricades = has_turmoil_hotspot and ("街垒" in facts)
    has_turmoil_guerrillas = has_turmoil_hotspot and ("游击队" in facts)
    has_motto_change = ("国家格言更易" in facts)

    return {
        "key": key,
        "facts_chars": len(facts),
        "density_tier": newspaper_density_tier(key, len(facts)),
        "press_posture": posture,
        "has_turmoil_hotspot": has_turmoil_hotspot,
        "has_violent_suppression_state": has_violent_suppression_state,
        "has_turmoil_barricades": has_turmoil_barricades,
        "has_turmoil_guerrillas": has_turmoil_guerrillas,
        "has_motto_change": has_motto_change,
        "has_war": bool(data.get("player_wars") or ("交战" in facts)),
        "has_stalemate": ("拉锯" in facts) or ("僵持" in facts),
        "has_ended_war": ("结束战事" in facts) or ("停战" in facts) or ("已结束" in facts),
        "has_treaties": bool(data.get("treaties")) or ("条约" in facts),
        "has_new_treaty": ("【本年新订】" in facts),
        "has_rivals": bool(data.get("rivals")) or ("宿敌" in facts),
        "has_subjects": bool(data.get("subjects")) or ("附庸" in facts),
        "has_pacts": bool(data.get("pacts")) or ("外交行动" in facts),
        "has_powers": bool(data.get("powers")) or ("世界八强" in facts) or ("列强" in facts),
        "has_power_bankruptcy": has_power_bankruptcy,
        "has_power_coup": has_power_coup,
        "has_power_movements": has_power_movements,
        "has_power_rank_change": has_power_rank_change,
        "has_bankruptcy_new": has_bankruptcy_new,
        "has_default": has_default,
        "has_coup_new": has_coup_new,
        "coup_outcome": coup_outcome,
        "_war_bk_hint": "战时财政" if "战时财政" in facts else "",
        "has_territory_change": ("新获" in facts) or ("失去" in facts) or ("疆域变动" in facts),
        "has_fiscal": has_fiscal,
        "fiscal_status": fiscal_status,
        "has_trade": has_trade,
        "trade_status": trade_status,
        "has_pi": bool((data.get("price_index") or {}).get("index")) or ("通胀率" in facts),
        "has_stock_index": ("大盘概况" in facts) or ("交易所指数" in facts),
        "has_new_ipo": "新设上市" in facts,
        "has_cross_state": ("各州经营" in facts) or ("跨州" in facts) or (facts.count("主营") >= 2),
        "has_law_activity": bool(has_law_activity) or ("撤回立法" in facts),
        "has_law_withdrawn": bool(data.get("laws_withdrawn")) or ("撤回立法" in facts),
        "has_elections": bool(has_elections),
        "has_politics_movements": ("政治运动" in facts) or bool(data.get("political_movements")),
        "has_mv_govt_action": any(
            k in facts for k in ("遭当局", "获当局", "转入打压", "解除了对该运动的打压", "公开扶持", "严厉打压")
        ),
        "has_mv_surge_or_new": any(
            k in facts for k in ("本年新萌发", "支持度较上年", "升格为", "骤降")
        ),
        "has_politician_scandal": has_politician_scandal,
        "has_agitator_scandal": has_agitator_scandal,
        "has_intl_congress": ("国际思潮与跨国大会" in facts),
        "has_war_outcome": ("战局结局：" in facts),
        "scandal_tone": scandal_tone,
        "letters_has_prev_issue": ("呼应本报上期" in facts),
        "letters_has_scandal_echo": ("本期政坛/运动风闻" in facts) or ("本期国际思潮热议" in facts),
        "letters_has_editor_reply": ("本封附编者简复" in facts),
        "has_ruler_activity": bool(data.get("ruler_activity")) or ("本期统治者活动" in facts),
        "has_migration": "移民动向" in facts,
        "has_state_flavor": any(t in facts for t in ("州情速写", "地方情速写", "全国社会演进")),
        "epidemic_multi_year": ("较上年" in facts) or ("延续" in facts) or ("波次" in facts),
        "epidemic_cross_border": ("邻国" in facts) or ("越境" in facts),
        "peer_modest": peer_modest,
        "modern_tier": modern_tier,
        "family_title": family_title or "民生访谈",
        "iv_has_movements": iv_has_movements,
        "iv_has_life_exp": "预期寿命" in facts,
        "iv_has_investment": "投资结果" in facts,
        "iv_has_food_flavor": any(t in facts for t in ("- 灶火：", "- 饭食：", "【灶火与饭食】")),
        "iv_has_living_flavor": any(t in facts for t in ("- 衣着：", "- 居所：", "- 出行：", "【衣着】", "【居所】", "【出行】")),
        "iv_tight_budget": iv_tight_budget,
        "iv_price_squeeze": iv_price_squeeze,
        "iv_cushion": iv_cushion,
        "iv_migrant": iv_migrant,
        "iv_discriminated": iv_discriminated,
        "has_stock": bool(data.get("stock_market")) or ("交易所指数" in facts),
        "has_techs": bool(data.get("techs")) or ("已研发科技" in facts),
        "upper_chamber": upper_name,
        "is_single_party": is_single_party,
        "has_schools": has_schools,
        "has_health": has_health,
        "has_railways": has_railways,
        "religion": rel,
        "is_state_atheism": is_state_atheism,
    }


def _interview_flavor_clauses(s):
    """采访类板块共用的感官与投资动态短语 (实有才注入)。"""
    extra = []
    if s["iv_has_life_exp"]:
        extra.append("将预期寿命自然化入受访者的寿数感受、病痛记忆或家常年景")
    if s["iv_has_food_flavor"]:
        extra.append("顺手带出一笔屋里的灶火与饭食，让油盐柴米和碗筷热气把人物的家计光景落到实处")
    if s["iv_has_living_flavor"]:
        extra.append("将人物身上的衣料鞋帽、所住屋舍的格局陈设与日常代步的车船脚力融进走动起居里，随场景自然显出其行当与家境")
    if s["iv_has_investment"]:
        extra.append("顺势写出该户分红收益与所投企业本年股市行情的盈亏得失")
    return extra


def compose_newspaper_brief(key, signals, st=None, unit="英镑", src=""):
    """由报纸单栏信号装配自然语言写作要旨 (零工程腔、零空索素材)。"""
    s = signals
    st = st or {}
    parts = []

    if key == "headline":
        if st.get("use_ganzhi"):
            gz = st.get("ganzhi") or ""
            yr_phrase = f"干支岁次（{gz}年）" if gz else "本年干支岁次"
            core = f"以凝练有力的一句话导语概括本年度头等大事，点明正式国名与{yr_phrase}"
        else:
            core = "以凝练有力的一句话导语概括本年度头等大事，点明正式国名与公历年份"
        if s.get("has_coup_new"):
            if s.get("coup_outcome") == "failed":
                core += "，突出本年度当局挫败政变企图与中枢戒备"
            else:
                core += "，突出本年度政变剧变与中枢改组"
        elif s.get("has_bankruptcy_new"):
            core += "，突出本年度国家破产与财政震荡"
        elif s.get("has_default"):
            core += "，突出国库违约与财政危机"
        elif s["has_war"] and s["has_territory_change"]:
            core += "，突出战局与疆域进退"
        elif s["has_war"]:
            core += "，突出战事动态"
        elif s["has_territory_change"]:
            core += "，突出疆域进退"
        else:
            core += "，立足本年度实有政务、新法、经济民生或对外动态落笔成句"
        parts.append(core + "。")
    elif key == "war":
        line = "报道上一历年发生的战事：交战双方主力、死伤规模、耗资、战争支持度与战事结局"
        if s["has_stalemate"]:
            line += "；结合战局拉锯或僵持态势与各方战争支持度写清前线相持局面"
        if s.get("has_war_outcome"):
            line += "；严格依据材料给出的战争目的兑现情形与战局结局写明胜负归属与既得成果"
        if "战时财政" in (s.get("_war_bk_hint") or ""):
            line += "；点明本国破产导致军费拮据与前线后勤补给吃紧的掣肘"
        parts.append(line + "。")
    elif key == "diplo":
        items = []
        if s["has_treaties"]:
            items.append("同盟、商约与各项条约往来")
        if s["has_rivals"]:
            items.append("敌对与宿敌动向")
        if s["has_subjects"]:
            items.append("附庸属国关系")
        if s["has_pacts"]:
            items.append("其余双边外交举措")
        if s["has_territory_change"]:
            items.append("边疆与领土变动")
        if s["has_powers"]:
            items.append("世界列强格局")
        focus = "、".join(items) if items else "本国对外往来与国际局势"
        clauses = [f"围绕{focus}展开报道，勾勒本国在国际格局中的处境"]
        if s.get("has_new_treaty"):
            clauses.append("重点报道本年新订条约")
        if s.get("has_power_rank_change"):
            clauses.append("交代列强位次的新晋与升降变化")
        if s.get("has_power_movements"):
            clauses.append("报道各列强国内爆发的激化政治运动、街头风潮或内战危机及其对外局势的牵动")
        if s.get("has_power_bankruptcy"):
            clauses.append("通报本年度宣布国家破产的列强或邦交国，剖析其财政失信对国际均势的震动")
        if s.get("has_power_coup"):
            clauses.append("通报本年度爆发或挫败政变的列强，剖析其政局异动对周边与国际均势的牵动")
        if s.get("has_intl_congress"):
            clauses.append("结合国际思潮与跨国大会外电，写清东道城市、与会列强及跨国路线分歧对国际局势的牵动")
        parts.append("；".join(clauses) + "。")
    elif key == "econ":
        core = "报道本国经济总貌：国民生产总值、人口、生活水平与识字率"
        if s["has_fiscal"]:
            core += "，以及国家财政的岁入、岁出、盈余或赤字与收支分项占比"
        if s.get("has_bankruptcy_new"):
            core += "，重点写清本年国家破产带来的建筑现金储备清空、国有建筑强制私有化、借贷利率飙升、市场传导受阻与福利停发等财政经济冲击"
        elif s.get("has_default"):
            core += "，重点交代国库违约、建造停摆与债务触顶风险"
        if s["has_trade"]:
            core += "，并交代对外贸易的出超或入超、顺逆差额及大宗进出口商品"
        parts.append(core + "。")
        econ_guide = st.get("econ_guide")
        if econ_guide:
            guide = econ_guide.replace("{CURRENCY}", unit)
            guide = guide.replace(
                "{SOURCE}",
                src or str(st.get("source_fallback") or "官方公报"),
            )
            parts.append(guide)
    elif key == "stock":
        clauses = ["报道证券交易所各公司与地方企业的名称、所在州域、主营商品、现价、年度涨跌与景气概况"]
        if s["has_stock_index"]:
            clauses.append("交代交易所指数与大盘整体走势")
        if s["has_new_ipo"]:
            clauses.append("新上市企业标明「新设上市」")
        if s["has_cross_state"]:
            clauses.append("跨州经营的企业分州交代各自的主营产销")
        if s.get("has_bankruptcy_new"):
            clauses.append("结合本年国家破产、企业储备遭清空与国有实业强制私有化写清资本流向与市场震荡")
        parts.append("；".join(clauses) + "。")
    elif key == "politics":
        upper_name = s.get("upper_chamber") or "上院"
        clauses = [f"以执政利益集团、{upper_name}席位与首领政见为主轴，写清政体运转、中枢势力格局与当期施政倾向"]
        if s["has_elections"]:
            if s.get("is_single_party"):
                clauses.append("交代议席格局、唯一合法政党与上次选期，上下两院各用专名")
            else:
                clauses.append("交代下院政党席位与上次选期，上下两院各用专名")
        if s.get("has_coup_new"):
            if s.get("coup_outcome") == "failed":
                clauses.append("交代本年未遂政变的经过、涉事势力受挫与中枢随后的整肃戒备")
            else:
                clauses.append("写清本年政变的经过、接管中枢的势力、内阁改组与在野各派承受的政治压力")
        if s.get("has_bankruptcy_new"):
            clauses.append("写清本年国家破产引发的朝野震荡、持股阶层与民众激进化、国有资产强制私有化争端及行政机构扩编停滞")
        elif s.get("has_default"):
            clauses.append("交代国库违约引发的朝野财税争议与问责压力")
        if s["has_politics_movements"]:
            clauses.append("报道当前影响最大的政治运动、民间诉求、支持规模与街头动态")
        if s.get("has_mv_govt_action"):
            clauses.append("写出当局对相关政治运动的扶持或查禁举措，以及民间声势起落与街头呼声之间的张力")
        elif s.get("has_mv_surge_or_new"):
            clauses.append("写清政治运动声势起落与新起思潮引发的朝野反响")
        if s.get("has_law_withdrawn"):
            clauses.append("报道本年度新颁、废止、推进中及政府撤回的法律变化，交代改革搁置后的朝野反响")
        elif s["has_law_activity"]:
            clauses.append("报道本年度新颁、废止或推进中的法律变化")
        if s.get("has_politician_scandal"):
            _pol_sc_map = {
                "smear": "将材料给出的政坛人物风闻按官报严辞口径写成具象批评，烘托当局整肃纲纪的姿态",
                "veiled": "将材料中的政坛私议与人物批评化入委婉曲笔之中，以坊间流言与侧面记述带出隐忧",
                "balanced": "如实纳入材料中的政坛人物批评与花边风闻，兼写各方辩解与朝野议论",
                "sharp": "紧扣材料给出的人物失德与风闻实据展开犀利评议，直指公职操守与问责呼声",
                "tabloid": "将材料中的政坛丑闻与小报花边绘声绘色地织入报道，放手展现尖锐讽刺与舆论沸腾之景",
            }
            clauses.append(_pol_sc_map.get(s.get("scandal_tone"), _pol_sc_map["balanced"]))
        if s.get("has_agitator_scandal"):
            clauses.append("围绕运动代表人物的风闻与花边细节顺笔成章，写出官府舆论攻势、街巷传言与运动声势之间的戏剧反差")
        if s.get("has_intl_congress"):
            clauses.append("专段报道材料所载的国际思潮与跨国大会动态（写明承办城市、争论焦点、阵营消长与本国朝野各方反应）")
        if s.get("has_violent_suppression_state"):
            clauses.append("顺势交代高动乱州施行「暴力镇压」的戒严态势、执法主体与重点盯防群体")
        elif s.get("has_turmoil_hotspot"):
            clauses.append("顺势交代地方高动乱或消极抗拒州的治权管控与重点盯防群体")
        if s.get("has_motto_change"):
            clauses.append("顺笔交代国家格言随政制变迁之改易与朝野反响")
        if s["has_ruler_activity"]:
            clauses.append("围绕本期统治者活动展开具体细节")
        else:
            clauses.append("顺笔交代统治者在当前政体下的姿态与动向")
        parts.append("；".join(clauses) + "。")
    elif key == "society":
        venues = ["集市", "铺面"]
        if not s.get("is_state_atheism"):
            rel_k = s.get("religion") or ""
            if rel_k in _CHRISTIAN_RELIGIONS:
                venues.append("礼拜堂")
            elif rel_k in _ISLAMIC_RELIGIONS:
                venues.append("清真寺")
            elif rel_k in _EASTERN_RELIGIONS:
                venues.append("寺庙祠堂")
        if s.get("has_railways"):
            venues.append("车站")
        if s.get("has_schools"):
            venues.append("乡间学堂")
        if len(venues) <= 2:
            venue_phrase = "集市、铺面与街巷公共空间"
        else:
            venue_phrase = "、".join(venues[:4]) + "等公共空间"
        clauses = [
            f"从{venue_phrase}的日常切面起笔，"
            "自然分段展开，将全国族群构成、宗教并置与识字风尚织入市井众生相与街巷见闻之中"
        ]
        if s.get("has_bankruptcy_new"):
            clauses.append("写出本年国家破产后社会福利停发、外来移民遇冷与民间资产受损所引发的市井恐慌与激进情绪")
        if s["has_migration"]:
            clauses.append("写清各州间的人口迁移潮汐与落脚景象")
        if s["has_state_flavor"]:
            clauses.append("将地方风土与社会演进细节自然织入街巷见闻")
        if s.get("has_turmoil_hotspot"):
            _t_scenes = []
            if s.get("has_turmoil_barricades"):
                _t_scenes.append("城市街垒对峙")
            if s.get("has_turmoil_guerrillas"):
                _t_scenes.append("外围游击袭扰")
            if not _t_scenes:
                _t_scenes.append("坊间抗税怠工与消极抗拒")
            clauses.append(
                f"结合地方社会动荡实景，顺笔带出高动乱州的{'与'.join(_t_scenes)}对市井日常的牵动"
            )
        parts.append("；".join(clauses) + "。")
    elif key == "epidemic":
        med_clause = (
            "写清官府卫生法律、医疗机构救治以及民间的防治众生相"
            if s.get("has_health")
            else "写清官府检疫举措、民间药铺救治以及街坊邻里的防治众生相"
        )
        clauses = [
            "报道当前流行疫病的名称与俗称、传播途径、首发与蔓延地方、染病与病亡规模及感染率",
            med_clause,
        ]
        if s["epidemic_cross_border"]:
            clauses.append("交代疫情越境传入邻国的情形")
        if s["epidemic_multi_year"]:
            clauses.append("写明疫病延续以来的来势起伏与较上年变化")
        parts.append("；".join(clauses) + "。")
    elif key == "family":
        lead = (
            "以记者实地登门的连贯人物特写自然分段展开，每段聚焦一个生活切面以利阅读，"
            "将衣食住行、收支账目与眷属负担融进一日生计场景之中"
        )
        if s["modern_tier"]:
            lead += "，可用受访者一句直白原话领起关键段落"
        clauses = [lead]
        if s["iv_tight_budget"]:
            clauses.append(
                "算清刚性开销扣减后的月度余钱或贴补缺口，写出旧器物的修补凑合以及对突发开销的提防"
            )
        if s["iv_price_squeeze"]:
            clauses.append("写出涨价物事面前的采买取舍与降级替代")
        if s["iv_migrant"] or s["iv_discriminated"]:
            clauses.append("顺势带出异乡落脚或受排挤处境下同乡邻里的搭伙帮衬")
        clauses.append(
            "把群体政治阵营"
            + ("与所参与的主要政治运动" if s["iv_has_movements"] else "")
            + "化入受访者及工友邻里的日常言谈与生计顾虑之中"
        )
        clauses.extend(_interview_flavor_clauses(s))
        parts.append("；".join(clauses) + "。")
    elif key == "peer":
        if s["peer_modest"]:
            clauses = [
                f"以实地访谈体自然分段写同处生计稍稳一筹的殷实之家，与《{s['family_title']}》形成贴近对照",
                "写出虽多一分余钱或微薄进项、日子略宽一线，却仍须精打细算、凭勤俭与家什维护守住体面的真实处境",
                "将政治倾向"
                + ("及所参与的主要政治运动" if s["iv_has_movements"] else "")
                + "融进日常盘算之中",
            ]
        else:
            if s["modern_tier"]:
                lead = (
                    "以深度人物专访笔法自然分段展开，主体采用受访者第一人称口述实录，"
                    f"首尾配记者简短现场按语，与《{s['family_title']}》的走访体形成文体与处境的双重对照"
                )
            else:
                lead = (
                    "以记者登门深度专访笔法自然分段展开，写同处生活水平最高的富户家世来路与居室日常，"
                    f"与《{s['family_title']}》形成鲜明对照"
                )
            origin = "先从其家世来路与在本处产业中的职司谈起"
            if s["iv_migrant"]:
                origin += "，带出跨地阅历与眼界"
            clauses = [lead, origin]
            if s["iv_cushion"]:
                clauses.append(
                    "借家计收支与分红资产写出优渥家底所提供的安全垫与退路，"
                    "细腻勾勒其舒适体面生活与当下政治思潮、邻里劳工处境之间的微妙心境"
                )
            else:
                clauses.append(
                    "结合其衣食住行与家计宽裕处境，勾勒体面生活与当下政治思潮、邻里劳工处境之间的微妙心境"
                )
            clauses.append(
                "将群体政治倾向"
                + ("及所参与的主要政治运动" if s["iv_has_movements"] else "")
                + "自然化入其谈吐与立场之中"
            )
        clauses.extend(_interview_flavor_clauses(s))
        parts.append("；".join(clauses) + "。")
    elif key == "unemployed":
        clauses = [
            "结合当地失业情势，以实地纪实特写自然分段聚焦断薪家庭的日常煎熬："
            "写清靠积蓄、眷属微薄进项或救济腾挪度日的窘迫，带出四处寻活时的路费计较与现实门槛"
        ]
        if s["iv_price_squeeze"]:
            clauses.append("写出物价偏高下柴米采买的捉襟见肘")
        if s["iv_migrant"] or s["iv_discriminated"]:
            clauses.append("带出同乡邻里互相搭手或受排挤的冷暖")
        clauses.append(
            "刻画失业群体在隐忍体面、心灰意冷与街头政治风潮"
            + ("及所参与的主要政治运动" if s["iv_has_movements"] else "")
            + "感召之间的真实分化"
        )
        clauses.extend(_interview_flavor_clauses(s))
        parts.append("；".join(clauses) + "。")
    elif key == "comment":
        clauses = ["以编辑部评论视角，纵览历年走势对照，评述国运兴衰与民生冷暖之变迁"]
        if s.get("has_bankruptcy_new"):
            clauses.append("结合本年国家破产与历年财政走势剖析危机根由与善后方向")
        if s["has_pi"]:
            clauses.append("结合物价通胀与实际产出起伏衡量民间体感")
        if s["has_stock"]:
            clauses.append("顺带观照证券市况所折射的工商景气")
        if s.get("has_motto_change"):
            clauses.append("顺笔评点国家格言随政制变迁之改易所折射的国运转向与朝野反响")
        parts.append("；".join(clauses) + "。")
    elif key == "letters":
        clauses = [
            "依次刊登所列读者来信，每封单独成段并拟定醒目小标题，行文贴合各写信人的地域、行当与口吻，信末落款写明地点、身份与姓名"
        ]
        if s.get("letters_has_prev_issue"):
            clauses.append("首封来信自然援引上期报纸期号与报道内容，写出今昔对照后的切身感慨或追问")
        if s.get("letters_has_scandal_echo"):
            clauses.append("涉及政坛或运动风闻的来信写出市井舆论的真切反响")
        if s.get("letters_has_editor_reply"):
            clauses.append("在指定来信末尾附一至两句精炼的「编者复」，语气与本刊立场合拍")
        parts.append("；".join(clauses) + "。")
    elif key == "ads":
        parts.append("围绕本期所列已研发科技创作一两则时代感十足的趣味广告，至少一则将科技器物直接化入商号、服务或启事之中。")
        ads_guide = st.get("ads_guide")
        if ads_guide:
            parts.append(ads_guide)

    pacing = _NEWSPAPER_PACING_GUIDES.get(s["density_tier"], "")
    if pacing:
        parts.append(pacing)
    if s["press_posture"]:
        parts.append(s["press_posture"])

    return {
        "brief": "\n".join(parts),
        "density_tier": s["density_tier"],
        "peer_modest": s["peer_modest"],
    }


# ---------------------------------------------------------------------------
# 三、杂志特稿：12 题材独立声部、信号抽取与弹性篇幅
# ---------------------------------------------------------------------------

MAGAZINE_VOICE_MAP = {
    "railway": "railway",
    "shelf": "shelf",
    "multinational": "multinational",
    "letters": "letters",
    "turmoil": "turmoil_dispatch",
    "service": "service",
    "voting": "voting",
    "price": "price",
    "disease": "disease",
    "migration_change": "migration_change",
    "crime": "crime",
    "crime_big": "crime",
    "crime_small_a": "crime",
    "crime_small_b": "crime",
    "war_family": "war_family",
    "court_household": "court_household",
}

MAGAZINE_LENGTH_GUIDES = {
    "lead": {
        "lean": ((550, 850), "正文约 550 至 850 字，分 2 至 3 个自然段展开；实料精悍，笔墨洗练紧致，顺势留白。"),
        "standard": ((750, 1100), "正文约 750 至 1100 字，分 2 至 4 个自然段展开；详略得当，立起人物与现场质感。"),
        "rich": ((950, 1300), "正文约 950 至 1300 字，分 3 至 4 个自然段展开；实料丰赡，择重落笔、主次清朗。"),
    },
    "section": {
        "lean": ((650, 950), "正文约 650 至 950 字，分 2 至 3 个自然段展开；实料精悍，凝练写足既有筋骨。"),
        "standard": ((950, 1400), "正文约 950 至 1400 字，分 3 至 4 个自然段展开；详略得当，重笔落在核心现场与冲突上。"),
        "rich": ((1300, 1800), "正文约 1300 至 1800 字，分 3 至 5 个自然段展开；实料丰赡，按叙事主线择重铺展、同类细节合笔收束。"),
    },
}

MAGAZINE_GARRISON_TONES = {
    "full_acceptance": (
        "军民鱼水情",
        "当地社会充分接纳驻军，军民互信互助，可着墨于同乐共建的融洽日常",
    ),
    "open_prejudice": (
        "军民隔阂",
        "当地人对驻军心存疏离，双方礼节往来而各自保持分寸",
    ),
    "second_rate_citizen": (
        "身份落差",
        "当地与驻军存在明显的身份高下，日常里隐忍与隔膜并存",
    ),
    "cultural_erasure": (
        "文化压制",
        "驻军所代表的文化在当地居于强势，写清教化推行与本地风俗失语的张力",
    ),
    "violent_hostility": (
        "占领与敌对",
        "当地社会与驻军敌对紧张，写清戒严巡防、暗涌敌意与摩擦对峙",
    ),
}

_CRIME_ARTICLE_KEYS = ("crime", "crime_big", "crime_small_a", "crime_small_b")
_NONVIOLENT_CRIME_HINTS = (
    "盗窃", "勒索", "欺诈", "走私", "贪腐", "伪造货币", "伪造文书", "骗婚", "盗粮",
)
_CRIME_TYPE_ZH = {
    "murder": "凶杀案",
    "arson": "纵火案",
    "assault": "故意伤害案",
    "blackmail": "勒索案",
    "robbery": "抢劫案",
    "theft": "盗窃案",
    "kidnapping": "绑架案",
    "terrorism": "激进派恐怖袭击案",
    "counterfeiting": "伪造货币案",
    "smuggling": "走私案",
    "embezzlement": "官仓贪腐案",
    "famine_theft": "饥年盗粮案",
    "piracy": "海盗劫掠案",
    "lynching": "私刑案",
    "heresy": "异端审判案",
    "desertion": "逃兵军纪案",
    "grave_robbery": "坟场盗掘案",
    "marriage_fraud": "骗婚案",
    "forgery": "伪造文书案",
    "serial_murder": "连环杀人案",
    "poison_series": "连环毒杀案",
    "body_snatching": "可疑盗尸案",
    "double_life": "双重生活奇案",
    "dismemberment": "分尸弃尸案",
}


def _crime_type_zh(raw_type):
    """罪案类型英文键 → 中文案型名; 未知英文键返回空串, 避免英文原键渗入提示词。"""
    s = str(raw_type or "").strip()
    if not s:
        return ""
    if s in _CRIME_TYPE_ZH:
        return _CRIME_TYPE_ZH[s]
    if not re.fullmatch(r"[A-Za-z0-9_ -]+", s):
        return s
    return ""


def magazine_density_tier(facts_chars):
    """按杂志板块最终事实文本长度定档: lean / standard / rich。"""
    if facts_chars < 480:
        return "lean"
    if facts_chars > 1500:
        return "rich"
    return "standard"


def extract_magazine_signals(
    article_key,
    section_key,
    data,
    facts,
    *,
    is_lead=False,
    garrison_tone=None,
):
    """在 render_facts 之后抽取杂志板块的确定性信号 (纯函数)。"""
    data = data or {}
    m = data.get("magazine") or {}
    art_data = m.get(article_key) or {}
    facts = facts or ""

    at_war = m.get("player_at_war")
    battles = m.get("battles") or []
    wars = m.get("player_wars") or []

    has_law_change = bool(
        data.get("laws_enacted")
        or data.get("laws_repealed")
        or data.get("laws_in_progress")
        or data.get("laws_withdrawn")
        or data.get("new_amendments")
    )

    # 罪案专项信号: 读取结构化 crime_type / subtype
    raw_ctype = str(art_data.get("crime_type") or "").strip()
    raw_sub = str(art_data.get("subtype") or "").strip()
    crime_type = _crime_type_zh(raw_ctype)
    oc = art_data.get("outcome") or {}
    sentence = str(oc.get("sentence") or "")
    crime_head_blob = f"{crime_type}\n{sentence}"
    crime_blob = f"{crime_type}\n{sentence}\n{facts}"

    is_crime = article_key in _CRIME_ARTICLE_KEYS
    is_terrorism = is_crime and (raw_ctype == "terrorism")
    is_kidnap = is_crime and (
        raw_ctype == "kidnapping" or raw_sub == "political_kidnapping"
    )
    is_nonviolent = is_crime and any(k in crime_head_blob for k in _NONVIOLENT_CRIME_HINTS) and not is_terrorism
    is_serial = is_crime and ("连环" in crime_head_blob)
    is_grave_rob = is_crime and (("盗尸" in crime_head_blob) or ("盗掘" in crime_head_blob))
    is_double_life = is_crime and ("双重生活" in crime_head_blob)
    is_ritual = is_crime and ("献祭" in crime_blob)
    has_trick = is_crime and (("嫌疑人使计" in facts) or ("诡计" in facts))
    has_first_witness = is_crime and ("第一目击者" in facts)
    _pl_obj = art_data.get("play_log") if isinstance(art_data.get("play_log"), dict) else {}
    has_player_log = is_crime and bool(
        art_data.get("player_driven")
        or _pl_obj.get("transcript")
        or ("【玩家侦办与审理实录】" in facts)
        or ("玩家侦办" in facts)
    )
    has_player_evaluation = is_crime and bool(
        ((oc.get("evaluation") or {}).get("grade"))
        or ("办案评价" in facts)
    )
    is_death_penalty = is_crime and (("判处死刑" in crime_blob) or ("死刑" in sentence))
    is_solved = is_crime and not (
        oc.get("solve_tier") == "unsolved" or ("悬案" in sentence) or ("尚未破获" in facts) or ("悬而未决" in facts)
    )

    # 跨国货运分流信号
    cargo_mode = "general"
    if article_key == "multinational" and section_key == "cargo":
        if ("收货工厂" in facts) or ("生产投入" in facts):
            cargo_mode = "factory"
        elif ("外国消费者" in facts) or ("消费者" in facts) or ("居民消费" in facts):
            cargo_mode = "consumer"
    is_single_batch = ("货运批次" in facts) and ("一批" in facts)

    # 疫情进程信号
    disease_ongoing = not any(w in facts for w in ("入尾", "尾声", "已平息", "渐息"))
    disease_has_new_spread = any(w in facts for w in ("新波及", "新传至", "新近传入"))

    # 制度法律信号 (学务/医卫/警政/一党制)
    active_laws = set(data.get("active_laws") or [])
    school_law = next(
        (k for k in ("law_public_schools", "law_religious_schools",
                     "law_private_schools", "law_no_schools")
         if k in active_laws),
        None,
    )
    if school_law is None:
        if "无学校" in facts:
            school_law = "law_no_schools"
        elif "公立学校" in facts:
            school_law = "law_public_schools"
        elif "教会学校" in facts:
            school_law = "law_religious_schools"
        elif "私立学校" in facts:
            school_law = "law_private_schools"

    health_law = next(
        (k for k in ("law_public_health_insurance", "law_charitable_health_system",
                     "law_private_health_insurance", "law_no_health_system")
         if k in active_laws),
        None,
    )
    if health_law is None:
        if "无医疗系统" in facts or "尚未设立医疗" in facts:
            health_law = "law_no_health_system"
        elif "公共医疗" in facts:
            health_law = "law_public_health_insurance"
        elif "慈善医院" in facts:
            health_law = "law_charitable_health_system"
        elif "私人医疗" in facts:
            health_law = "law_private_health_insurance"

    police_law = next(
        (k for k in ("law_no_police", "law_local_police",
                     "law_dedicated_police", "law_militarized_police")
         if k in active_laws),
        None,
    )
    if police_law is None and ("无警察" in facts or "未设专门警察" in facts):
        police_law = "law_no_police"

    if "has_schools" in art_data and art_data.get("has_schools") is not None:
        has_schools = bool(art_data.get("has_schools"))
    elif school_law is not None:
        has_schools = (school_law != "law_no_schools")
    else:
        has_schools = True

    if "has_health" in art_data and art_data.get("has_health") is not None:
        has_health = bool(art_data.get("has_health"))
    elif health_law is not None:
        has_health = (health_law != "law_no_health_system")
    else:
        has_health = True

    has_police = (police_law != "law_no_police")

    # 餐桌价格奴隶户信号
    price_is_slave = (
        article_key == "price"
        and (
            bool(art_data.get("is_slave"))
            or any(k in facts for k in ("不领现金工钱", "受访债奴", "受访奴隶", "债奴家庭", "奴隶家庭"))
        )
    )

    # 海外来信全篇帆船时代信号 (覆盖 lead/harbor/island/home 全部 4 节)
    letters_sail_only = False
    if article_key == "letters":
        harbor_txt = str(((art_data.get("sections") or {}).get("harbor")) or "")
        letters_blob = f"{harbor_txt}\n{facts}"
        has_steam_hint = any(w in letters_blob for w in ("蒸汽", "轮船", "货轮", "铁甲", "铁路"))
        tech_set = set(data.get("tech_keys") or [])
        if ("帆船" in letters_blob) and not has_steam_hint:
            letters_sail_only = True
        elif tech_set and ("steamers" not in tech_set) and ("ironclads" not in tech_set) and not has_steam_hint:
            letters_sail_only = True

    # 庙堂特稿是否含战时军政调度
    court_has_war_dispatch = (
        article_key == "court_household"
        and bool(at_war)
        and any(w in facts for w in ("战事", "战役", "前线", "开战", "军务", "将士", "军队", "兵力", "战局"))
    )

    # 移民与投票专项信号
    mpkg = m.get("migration_pkg") or {}
    vpkg = m.get("voting") or {}
    tpkg = (m.get("turmoil") or {}) if isinstance(m.get("turmoil"), dict) else {}
    v_mode = vpkg.get("contrast_mode") or ""
    is_single_party = (
        ("一党制" in facts)
        or (v_mode == "single_party")
        or (data.get("dop_law") == "law_single_party_state")
        or ("law_single_party_state" in active_laws)
    )
    has_violent_suppression = (
        any(t in facts for t in ("暴力镇压", "武力弹压"))
        or (article_key == "turmoil" and bool(tpkg.get("has_suppression")))
    )
    turmoil_unincorporated = (
        bool(tpkg.get("unincorporated"))
        or ("未并入领地" in facts)
        or ("尚未完全并入本土" in facts)
    )
    turmoil_has_obstinance = bool(tpkg.get("has_obstinance")) or ("消极抗拒" in facts)
    turmoil_has_target_profile = (
        bool(tpkg.get("has_target_profile"))
        or ("治理体系与重点盯防群体" in facts)
        or ("重点指向" in facts)
        or ("重点盯防" in facts)
    )
    turmoil_has_tech_tactics = (
        bool(tpkg.get("has_tech_tactics"))
        or ("当世警政侦控与弹压手段" in facts)
        or ("当世民间动员与抗争形态" in facts)
    )
    turmoil_activism_tier = str(tpkg.get("activism_tier") or "").strip()
    if not turmoil_activism_tier:
        if has_violent_suppression or ("处于「武斗」状态" in facts):
            turmoil_activism_tier = "violent"
        elif "暗流潜伏" in facts:
            turmoil_activism_tier = "simmering"
        else:
            turmoil_activism_tier = "protest"
    turmoil_era_tier = str(tpkg.get("era_tier") or "").strip()
    turmoil_arena = str(tpkg.get("arena") or "").strip()
    turmoil_has_barricades = (
        bool(tpkg.get("has_barricades"))
        or ("城市街垒实景" in facts)
        or ("垒起的街垒" in facts)
    )
    turmoil_has_guerrillas = (
        bool(tpkg.get("has_guerrillas"))
        or ("外围游击动向" in facts)
        or ("边地游击态势" in facts)
        or ("游击队出没" in facts)
    )
    turmoil_city_name = str(tpkg.get("city_name") or "").strip()
    turmoil_state_name = str(tpkg.get("state_name") or "").strip()
    turmoil_speech_law = str(tpkg.get("speech_law") or data.get("free_speech_law") or "").strip()

    return {
        "article_key": article_key,
        "section_key": section_key,
        "voice_key": MAGAZINE_VOICE_MAP.get(article_key, "service"),
        "is_lead": bool(is_lead),
        "facts_chars": len(facts),
        "density_tier": magazine_density_tier(len(facts)),
        "at_war": bool(at_war),
        "has_battles": bool(battles),
        "has_wars": bool(wars),
        "has_mil_pm": any(k in facts for k in (
            "战时保障与作战方式", "主力兵种构成", "主力兵种与器械", "兵种构成：", "战场态势：",
        )),
        "has_mil_aftermath_pm": "战地救护与兵器余波" in facts,
        "garrison_tone": garrison_tone,
        "has_law_change": has_law_change,
        "has_bureaucracy_card": any(
            t in facts for t in ("官僚体制", "地方公署办事景况", "当朝仕途风气", "地方官署经办风气")
        ),
        "has_coup_new": bool((data.get("coup") or {}).get("occurred_this_year")) or ("本年政变：" in facts) or ("本年未遂政变：" in facts),
        "coup_outcome": ((data.get("coup") or {}).get("outcome") or ("failed" if "本年未遂政变：" in facts else "succeeded")),
        "has_investment": "投资结果" in facts,
        "has_food_flavor": any(t in facts for t in ("- 灶火：", "- 饭食：", "【灶火与饭食】")),
        "has_living_flavor": any(t in facts for t in ("- 衣着：", "- 居所：", "- 出行：", "【衣着】", "【居所】", "【出行】")),
        "has_state_flavor": any(t in facts for t in ("【州情速写】", "州情速写", "地方情速写")),
        "price_hit": ("直接推高灶头开销" in facts) or ("采买痛点：" in facts) or ("涨价约" in facts),
        "price_is_slave": price_is_slave,
        "has_street_voices": any(t in facts for t in ("街面铺户", "掌柜", "小店主")),
        "turmoil_has_pop": any(t in facts for t in ("受访样本", "当地运动支持者", "代表人物", "当地基层", "当地铺户")),
        "has_violent_suppression": has_violent_suppression,
        "turmoil_unincorporated": turmoil_unincorporated,
        "turmoil_has_obstinance": turmoil_has_obstinance,
        "turmoil_has_target_profile": turmoil_has_target_profile,
        "turmoil_has_tech_tactics": turmoil_has_tech_tactics,
        "turmoil_activism_tier": turmoil_activism_tier,
        "turmoil_era_tier": turmoil_era_tier,
        "turmoil_arena": turmoil_arena,
        "turmoil_has_barricades": turmoil_has_barricades,
        "turmoil_has_guerrillas": turmoil_has_guerrillas,
        "turmoil_city_name": turmoil_city_name,
        "turmoil_state_name": turmoil_state_name,
        "turmoil_speech_law": turmoil_speech_law,
        "has_mv_govt_action": any(
            k in facts for k in ("遭当局", "获当局", "转入打压", "解除了对该运动的打压", "公开扶持", "严厉打压")
        ),
        "has_mv_leader": "运动代表人物" in facts,
        "has_mv_events": "近期动态：" in facts,
        "transform_up": "阶层跃升" in facts,
        "transform_down": ("生计下沉" in facts) or ("同行当转换" in facts),
        "is_mass_migration": ("大规模移民" in facts) or bool(mpkg.get("is_mass_migration")),
        "mig_has_compare": ("推拉对照" in facts) or ("拉力条件" in facts),
        "has_state_shift": "年度产业转型潮" in facts,
        "assim_has_law": ("现行制度背景" in facts) or ("现行相关法律" in facts),
        "assim_homeland": "世居本土族群" in facts,
        "newhome_has_nativist": ("政治运动" in facts) or ("族群境遇对照" in facts),
        "is_campaign_period": ("大选竞选期" in facts) or bool(vpkg.get("campaign_period")),
        "is_single_party": is_single_party,
        "has_election_parties": ("参选政党格局" in facts) or ("竞选势头" in facts),
        "voting_contrast_mode": v_mode,
        "voting_has_leader": "运动代表人物" in facts,
        "voting_has_law_progress": "立法进行中" in facts,
        "crime_type": crime_type,
        "is_crime": is_crime,
        "is_nonviolent": is_nonviolent,
        "is_kidnap": is_kidnap,
        "is_terrorism": is_terrorism,
        "is_serial": is_serial,
        "is_grave_rob": is_grave_rob,
        "is_double_life": is_double_life,
        "is_ritual": is_ritual,
        "has_trick": has_trick,
        "has_first_witness": has_first_witness,
        "has_player_log": has_player_log,
        "has_player_evaluation": has_player_evaluation,
        "is_death_penalty": is_death_penalty,
        "is_solved": is_solved,
        "cargo_mode": cargo_mode,
        "is_single_batch": is_single_batch,
        "disease_ongoing": disease_ongoing,
        "disease_has_new_spread": disease_has_new_spread,
        "school_law": school_law,
        "health_law": health_law,
        "police_law": police_law,
        "has_schools": has_schools,
        "has_health": has_health,
        "has_police": has_police,
        "service_has_health": has_health,
        "service_has_schools": has_schools,
        "letters_sail_only": letters_sail_only,
        "harbor_sail_only": letters_sail_only,
        "court_has_war_dispatch": court_has_war_dispatch,
    }


def compose_magazine_voice(article_key, section_key, signals, data=None):
    """按杂志题材与当期实有信号动态装配独立笔调 (一题一调 + 信号门控，零跨题材混串)。"""
    s = signals or {}
    if data and not s:
        s = extract_magazine_signals(article_key, section_key, data, "")

    if article_key == "price":
        if section_key == "household" and s.get("price_is_slave"):
            return (
                "将镜头沉入菜市米铺与劳役人家的灶台起居，"
                "盯紧主家配给口粮、衣食份例与市价波动之间的隐秘牵连。"
                "透过口粮份量、粗细米粮的替换与日常劳作实录，映出无薪劳役人家在物价起伏中的真实承压。"
            )
        return (
            "将镜头沉入菜市米铺、账房货柜与寻常人家的餐桌账本，"
            "盯紧柴米油盐的标价涨落、斤两算计与街坊采买的鲜活日常。"
            "透过货架价签与灶台开销的并置实录，映出市井物价潮汐与百姓家计的真实承压。"
        )

    if article_key == "turmoil":
        try:
            import turmoil_engine as _te_v
            v_pack = _te_v.build_turmoil_voice(
                section_key,
                activism_tier=s.get("turmoil_activism_tier") or "protest",
                has_suppression=bool(s.get("has_violent_suppression")),
                incorporated=not bool(s.get("turmoil_unincorporated")),
                era_tier=s.get("turmoil_era_tier") or "industrial",
                arena=s.get("turmoil_arena") or "industrial",
                has_barricades=bool(s.get("turmoil_has_barricades")),
                has_guerrillas=bool(s.get("turmoil_has_guerrillas")),
                city_name=s.get("turmoil_city_name") or "",
                state_name=s.get("turmoil_state_name") or "",
                speech_law=s.get("turmoil_speech_law") or "",
            )
            if v_pack and v_pack.get("voice_guide"):
                return v_pack["voice_guide"]
        except Exception:
            pass
        return (
            "以贴身纪实笔法深入动乱州份的街巷集会、工坊门口与官署门前，"
            "盯紧标语传单、人群聚集、公文告示与街头摩擦的紧绷空气。"
            "通过运动参与者、地方官吏与市井旁观者的多方实录并置，映出地方秩序与社会矛盾的真实张力。"
        )

    if article_key == "service":
        has_s = s.get("service_has_schools", s.get("has_schools", True))
        has_h = s.get("service_has_health", s.get("has_health", True))
        school_term = _SCHOOL_LAW_MAP.get(s.get("school_law"), "基层学堂") if has_s else None
        health_term = _HEALTH_LAW_MAP.get(s.get("health_law"), "基层诊所") if has_h else None
        if school_term and health_term:
            places = f"{school_term}、{health_term}与地方公署"
            actions = "办事、就学与问诊"
        elif school_term:
            places = f"{school_term}与地方公署"
            actions = "办事与就学"
        elif health_term:
            places = f"{health_term}与地方公署"
            actions = "办事与问诊"
        else:
            places = "地方公署与民间自办私塾、药铺善堂"
            actions = "办事与日常自理"
        return (
            f"将镜头沉入{places}的日常运转，"
            f"盯紧基层经办人员、窗口往来与普通人家{actions}的切身经历。"
            "通过多个切面的实录并置，映出国家治理触角与民间日常供给的真实承压。"
        )

    if article_key == "disease":
        has_h = s.get("has_health", True)
        med_venue = (
            _DISEASE_HEALTH_VENUE_MAP.get(s.get("health_law"), "医护诊所与疫区救护")
            if has_h
            else "民间药铺与街坊自救"
        )
        return (
            f"将镜头沉入疫区街巷与寻常门户，紧贴{med_venue}、日常隔离应对与邻里守望的真实景况。"
            "通过病患家户、行医者与街坊的实录并置，沉着映出瘟疫阴影下的煎熬与求生韧性。"
        )

    if article_key == "war_family":
        if s.get("at_war"):
            return (
                "战地特稿聚焦前线阵地、营房驻扎、后方兵站与士兵家书，"
                "在前线军情、补给转运与故乡候信之间切换视角。"
                "把战局推进与伤亡代价落到具体官佐的调度、士卒的日常与家属的牵挂之中。"
            )
        return (
            "和平年代的军旅特稿聚焦驻地营房、日常操演、周边市井与士兵家书，"
            "在营区作息、军民往来与故乡牵挂之间自然切换视角。"
            "把和平岁月的军务日常落到具体兵员的起居、操练与远方亲人的守望之中。"
        )

    if article_key == "court_household":
        if s.get("court_has_war_dispatch"):
            return (
                "庙堂特稿立足中枢议事厅堂、官署案牍与执政人物门庭，"
                "在朝政商议、军政统筹与府邸起居之间切换视角。"
                "把中枢决策与战时调度落到具体执政者的筹划、公文流转与门庭往来之中。"
            )
        return (
            "庙堂特稿立足中枢议事厅堂、官署案牍与执政人物门庭，"
            "在朝政商议、法令斟酌与府邸起居之间切换视角。"
            "把高层的权衡决断落到具体执政者的言谈、公文流转与门庭日常之中。"
        )

    if article_key == "railway":
        return (
            "循着铁道线路、沿线站台与城乡货厢的流转轨迹展开追访，"
            "串起枢纽车站、厂矿农产与沿线百姓的日常生计。"
            "用里程班次、装卸工时与站台内外的所见所闻，把蒸汽铁道如何重塑地方脉动写实落细。"
        )

    if article_key == "shelf":
        return (
            "顺着一件畅销商品从上游产区、加工车间到商埠货架与寻常人家的流转链条展开追访，"
            "串起原料采掘、工坊制造、商贸行销与末端消费的环环相扣。"
            "用工时、工序、货价与沿途从业者的所见所闻，把商品背后的产业链写实落细。"
        )

    if article_key == "multinational":
        return (
            "循着跨国企业的总部账簿、海外厂矿与跨海商路展开追访，"
            "串起母国总号、驻外工场与目的商埠之间的资本与货物流转。"
            "用调度往来、运费价税与各环节人物的所见所闻，把跨国实业网络写实落细。"
        )

    if article_key == "letters":
        if s.get("letters_sail_only") or s.get("harbor_sail_only"):
            return (
                "循着帆船航程、海港商行与一封越洋家书的往返轨迹展开追访，"
                "串起海外属地、通商码头与故乡门户之间的牵挂。"
                "用风信船期、港埠见闻与书信字句，把隔海相望的异域日常与绵长乡愁写实落细。"
            )
        return (
            "循着海运航程、商港码头与一封越洋家书的往返轨迹展开追访，"
            "串起海外属地、口岸商行与故乡门户之间的牵挂。"
            "用船期邮路、港埠见闻与书信字句，把隔海相望的异域日常与绵长乡愁写实落细。"
        )

    if article_key == "voting":
        is_sp = bool(s.get("is_single_party"))
        is_camp = bool(s.get("is_campaign_period"))
        has_prog = bool(s.get("voting_has_law_progress"))
        if is_sp:
            extras = []
            if is_camp:
                extras.append("选期宣传氛围")
            if has_prog:
                extras.append("审议中的法案动向")
            extra_s = ("、" + "与".join(extras)) if extras else ""
            return (
                f"围绕现行选制条文、选民名册核验、投票日票站秩序与基层组织动员{extra_s}展开现场采写，"
                "近距离记录不同阶层居民的登记、投票与日常议论。"
                "借一场投票日的台前幕后，呈现动员体制下的政治参与与基层实态。"
            )
        lead_c = (
            "围绕选举法案推进、选民名册核验与投票日票站秩序"
            if has_prog
            else "围绕现行选制条文、选民名册核验与投票日票站秩序"
        )
        camp_c = "及各党助选活动" if is_camp else "及各方政治角力"
        return (
            f"{lead_c}{camp_c}展开现场采写，"
            "近距离记录不同阶层选民的登记、排队与议论。"
            "借一场具体投票的台前幕后，呈现选民门槛与代议政治的真实肌理。"
        )

    if article_key in _CRIME_ARTICLE_KEYS:
        inv_body = "地方官署查办" if not s.get("has_police", True) else "警署侦办"
        if section_key in ("victim", "perpetrator"):
            return (
                "贴近当事人的生活视野与亲历片段展开非虚构纪实，"
                "详写案发前后的日常细节、现场所见与心理波动。"
                "行文紧扣既定物证与时间线，在克制冷静的叙述中还原人物所见的一角。"
            )
        if not s.get("is_solved", True):
            return (
                f"按案发现场、物证流转、目击证词与{inv_body}的次序层层推进，"
                "详写勘验记录、线索排查与各方陈述的吻合或出入。"
                "全文紧贴卷宗脉络与悬案疑点，在克制冷静的叙述中还原未决谜案的全貌。"
            )
        return (
            f"按案发现场、物证流转、目击证词、{inv_body}与法庭宣判的次序层层推进，"
            "详写勘验记录、讯问细节与各方陈述的吻合或出入。"
            "全文紧贴卷宗脉络与程序节点，在克制冷静的叙述中还原案件全貌。"
        )

    if article_key == "migration_change":
        if section_key == "transformed":
            return (
                "聚焦本地行当更迭与从业者的生计转折，"
                "细写人物离开旧业、跨入新工场或新职司后的手艺磨合与账本冷暖。"
                "用每日工时、器具变换与家庭开销的起伏，勾勒产业变迁中普通人的谋生路径。"
            )
        if section_key == "assimilation":
            if s.get("assim_homeland"):
                pub_scene = "学堂公署见闻" if s.get("has_schools", True) else "官署街坊见闻"
                return (
                    "贴近世居本土族群的日常院落与街坊往来，"
                    "细写其在礼俗仪节、日常语文与制度变迁中的切身调适与代际差异。"
                    f"用家中称谓、节庆习俗与{pub_scene}，勾勒传统根脉与时代推力之间的真实张力。"
                )
            return (
                "沿着异乡来客融入本地社会的日常轨迹展开采写，"
                "细写其学讲新语、适应教俗与应对制度规章的具体过程。"
                "用称谓变化、社区往来与两代人的生活差异，勾勒身份流变与文化融合的真实肌理。"
            )
        return (
            "沿着迁徙者的出发故土、途中车船与落脚新坊一路跟访，"
            "细写其改换生计、适应风土与租屋安家的具体过程。"
            "用随身行囊、汇寄老家的字据与两代人的生活差异，勾勒新旧家园之间的过渡与融入。"
        )

    return style.MAGAZINE_VOICES.get(
        MAGAZINE_VOICE_MAP.get(article_key, "service"),
        style.MAGAZINE_VOICES["service"],
    )


def _crime_dynamic_clauses(section_key, s):
    """按罪案真实特征动态装配 1~3 条精准写作引导 (零无关案型干扰)。"""
    clauses = []
    if section_key in ("case", "brief"):
        if s["crime_type"]:
            clauses.append(f"围绕这宗{s['crime_type']}展开现场纪实，写清案发聚落、涉案三方身份关系与关键物证")
        else:
            clauses.append("围绕这宗案件展开现场纪实，写清案发聚落、涉案三方身份关系与关键物证")
        if s["is_serial"]:
            clauses.append("按时序写清多名受害者先后遇害的脉络")
        if s["is_grave_rob"]:
            clauses.append("紧扣遗体失踪与解剖房疑云铺开悬念")
        if s["is_double_life"]:
            clauses.append("勾勒嫌疑人公开体面与隐秘行迹之间的反差")
        if s["is_ritual"]:
            clauses.append("所涉献祭动机作为民间传闻与迷信之说克制呈现")
        if s["is_kidnap"]:
            clauses.append("紧扣胁迫、囚禁、赎金交涉与受害者脱险安好展开")
        elif s["is_nonviolent"]:
            clauses.append("紧扣本案非暴力特质，聚焦财物、账目或智计周旋，在案人物皆安好")
        if s.get("has_player_log"):
            clauses.append("按卷内玩家侦办实录的先后顺序，写清每一步勘验、查访与反制所获线索及物证印证")
        clauses.append("收束于破案结果" if s["is_solved"] else "收束于侦办受阻与悬案未决的余音")
    elif section_key == "victim":
        clauses.append("从受害者与证人的日常视角出发，写案发前后他们在同一聚落的生计、见闻与亲历物证")
        if s.get("has_player_log"):
            clauses.append("结合实录所记的询问、保全与查访细节补写证人亲历，让人物见闻与侦办行动彼此照应")
        if s["is_kidnap"]:
            clauses.append("落笔于受害者获救归家后的惊悸与安稳")
        elif s["is_nonviolent"]:
            clauses.append("紧扣非暴力案情与财产损失对日常的冲击")
    elif section_key == "perpetrator":
        clauses.append("专从犯罪嫌疑人一人的视角切入，写其生计窘境、怨愤或动念如何在既定处境中滋长")
        if s.get("has_player_log"):
            clauses.append("从犯罪嫌疑人视角写其设局与遮掩，并与实录所记诡计得逞或败露的节点相衔接")
        if s["is_terrorism"]:
            if s.get("has_mv_leader"):
                clauses.append("结合其投身的政治运动、运动代表人物与具体行动形式交代心理轨迹")
            else:
                clauses.append("结合其投身的政治运动、街头口号与具体行动形式交代心理轨迹")
        if s["is_double_life"]:
            clauses.append("展开其别名、隐秘住所与双重身份的维持")
        clauses.append("笔墨聚焦案发前后的处境与心路，把庭审与判词留给后续司法章节")
    elif section_key in ("justice", "close"):
        if not s.get("has_police", True):
            clauses.append("写案件进入法网后地方官署与司法部门的查办、缉捕与处置，结合现行治安、国内安全法、机构投入与刑法取向展开")
        else:
            clauses.append("写案件进入法网后的侦办、缉捕与司法处置，结合现行警政、国内安全法、机构投入与刑法取向展开")
        if s["is_solved"]:
            clauses.append("完整落笔于破案经过与判词所记刑种、刑期或罚金")
        else:
            clauses.append("如实写清追查线索中断、案卷暂搁的悬案收束")
        if s["is_death_penalty"]:
            clauses.append("判决保留「判处死刑」原称，行刑方式可依当地惯例合情勾勒")
        if s["has_trick"]:
            clauses.append("写明嫌疑人所施计谋如何得逞或被办案人员识破")
        if s.get("has_player_log"):
            clauses.append("依照玩家实录落笔侦办行动、反制诡计、缉拿对象与庭审过程，判词、裁决理由与裁量事项与实录保持一致")
        if s.get("has_player_evaluation"):
            clauses.append("结合办案评价的等级与依据，写出办案疏密得失与判词轻重之间的呼应")
        if s["has_first_witness"]:
            clauses.append("交代第一目击者的关键作用与最终命运")
    elif section_key in ("impact", "street"):
        clauses.append("报道案件在街巷掀起的舆论反响，以及受害与加害两方家庭的后续境遇")
        if s["has_trick"]:
            clauses.append("顺势写清民间对嫌疑人诡计得逞或败露的议论")
        if s.get("has_player_log"):
            clauses.append("围绕实录所记侦办波折、诡计成败与判词结果写街巷议论与两方家庭余波")
        if s["has_first_witness"]:
            clauses.append("带出第一目击者结局在邻里间引发的唏嘘")
        clauses.append("结合当地动乱情绪、执法风气与社会思潮沉着收束")
    return clauses


def compose_magazine_brief(article_key, section_key, signals, base_focus=""):
    """装配杂志单节的声部笔调、动态写作要旨、弹性篇幅与推进指引。"""
    s = signals
    clauses = []

    if s["is_crime"]:
        clauses.extend(_crime_dynamic_clauses(section_key, s))
    elif article_key == "multinational" and section_key == "cargo":
        clauses.append("追踪这批出口货物自海外厂矿起运至目标商埠的航路、当地市价与关税")
        if s["cargo_mode"] == "factory":
            clauses.append("聚焦指定收货工厂的行业、雇工与年度产耗，写货物整批入厂并在车间工序中被加工消耗的过程，结尾落回厂房与工人")
        elif s["cargo_mode"] == "consumer":
            clauses.append("镜头落向具名外国消费者的身份、家计收支与衣食起居，写其买下、使用或转售这件货物的寻常光景")
        else:
            clauses.append("顺着货物流转落到目的地商埠与接货人手中")
        if s["is_single_batch"]:
            clauses.append("全篇按单一批次货船叙写，吨数与件数依循所记")
    elif article_key == "war_family":
        if s["at_war"]:
            if section_key == "front":
                if s["has_battles"]:
                    clauses.append("报道前线真实战役的发生地、起止日期、攻守双方将领、兵力战损与胜负撤退实况，军队名可据将领与家乡州合情拟称")
                    if s.get("has_mil_pm"):
                        clauses.append("将参战双方的兵种装备、侦察运输、特种支援武器与临阵态势具体写进交战过程")
                elif s["has_wars"]:
                    clauses.append("围绕参战各方、开战时日、战争目的与战争支持度写清当前战局拉锯态势")
                else:
                    clauses.append("写战云之下国内各州与民生的真实气象")
            elif section_key == "soldier":
                if base_focus:
                    clauses.append(base_focus)
                if s.get("has_mil_pm"):
                    clauses.append("将部队配发的兵种器械、补给运输、侦察、特种武器或战地救护等战时保障融进营地与阵地现场")
            elif section_key == "aftermath":
                if base_focus:
                    clauses.append(base_focus)
                if s.get("has_mil_aftermath_pm"):
                    clauses.append("结合野战医疗救护或新式兵器留下的战区创痕，写清伤员转运与废墟善后")
            else:
                if base_focus:
                    clauses.append(base_focus)
        else:
            tone_name, tone_desc = MAGAZINE_GARRISON_TONES.get(
                s["garrison_tone"],
                ("军民日常相处", "平实写清驻军与当地居民的日常往来"),
            )
            if section_key == "garrison":
                clauses.append(f"报道我国军队在和平年代的驻地操演、营务整饬与兵员风貌；军民关系基调为「{tone_name}」，{tone_desc}")
            elif section_key == "soldier":
                clauses.append(f"以我方营中步兵与驻地平民为主角，写营房日常与军民互动；基调为「{tone_name}」，{tone_desc}")
            elif section_key == "homefront":
                clauses.append("以家书或邻人口述体，写士兵家乡亲人在和平岁月的日常生计与远方牵挂")
            elif section_key == "aftermath":
                clauses.append(f"报道驻军所在地的恢复建设与地方民生，兼顾当地荒废或污染实况；基调为「{tone_name}」，{tone_desc}")
            elif base_focus:
                clauses.append(base_focus)
    elif article_key == "disease":
        if section_key == "healers":
            if s.get("has_health", True):
                med_venue = _DISEASE_HEALTH_VENUE_MAP.get(s.get("health_law"), "医疗机构")
                clauses.append(f"结合本国现行卫生制度、{med_venue}运转实况、相关科技与疫区民众境遇，写医护诊治、民间偏方传闻与防疫求生的众生相")
            else:
                clauses.append("结合当前民间药铺、游医诊治、相关科技与疫区民众境遇，写官办卫生机构尚未设立时的街坊自救、民间偏方传闻与防疫求生众生相")
        elif section_key == "households":
            if base_focus:
                clauses.append(base_focus)
            if s.get("disease_has_new_spread"):
                clauses.append("兼及新近波及州份初见疫讯时的警觉与应对")
        elif section_key == "aftermath":
            clauses.append("以全国累计染病与病亡数目及最重疫区实况写清瘟疫代价，写遗属处境与官府善后得失")
            if s["disease_ongoing"]:
                clauses.append("落笔于疫势未息之下的警醒与来年忧思")
            else:
                clauses.append("落笔于疫潮渐退后的创痕、整顿与教训")
        elif base_focus:
            clauses.append(base_focus)
    elif article_key == "court_household" and section_key == "decrees":
        if s["has_law_change"]:
            clauses.append("报道本年度新颁与废止法律、统治者活动及执政集团格局，写出庙堂决策如何落到民间")
        else:
            clauses.append("报道统治者活动与执政集团格局，写出庙堂施政取向如何落到民间")
        if s.get("has_bureaucracy_card"):
            clauses.append("紧扣现行官僚体制，写出中枢政令经由何种官署与官员班底传达至地方")
        if s.get("has_coup_new"):
            if s.get("coup_outcome") == "failed":
                clauses.append("紧扣本年挫败的政变企图，写出中枢戒备与朝局整顿对施政风向的牵动")
            else:
                clauses.append("紧扣本年政变后的中枢改组与权柄易主，写出新执政核心的施政转向")
    elif article_key == "court_household" and section_key == "household":
        if base_focus:
            clauses.append(base_focus)
        if s.get("has_bureaucracy_card"):
            clauses.append("将当朝官僚体制下的仕途风气与门庭往来自然化入客厅谈资与子弟前程")
    elif article_key == "court_household" and section_key == "regime":
        if base_focus:
            clauses.append(base_focus)
        if s.get("has_coup_new"):
            if s.get("coup_outcome") == "failed":
                clauses.append("结合本年未遂政变后的震荡与戒备，评议朝局隐忧与来年稳态")
            else:
                clauses.append("结合本年政变引发的合法性重构与各方承压，评议新政权根基与来年走向")
        if s.get("has_mv_govt_action"):
            clauses.append("结合当局对民间运动的扶持或弹压举措，写出庙堂应对与人心向背的深层张力")
    elif article_key == "price":
        if section_key == "household" and s.get("price_is_slave"):
            clauses.append("走进记者本次探访之州的一户劳役人家，紧扣主家配给口粮、衣食份例与日常劳作，写市价波动如何折算成口粮粗细与生存承压")
        else:
            if base_focus:
                clauses.append(base_focus)
            if section_key == "household" and s["price_hit"]:
                clauses.append("紧扣主妇按斤两升斗算账的日常，写出面对涨价物事时的放回与替代、刚性开销后的紧巴余钱")
            elif section_key == "street" and s["has_street_voices"]:
                clauses.append("以街面小铺掌柜眼中的客流赊账变化为晴雨表，交织普通劳工按实物斤两盘算工钱的市井对白，并带出街坊邻里互通有无的谋生韧性")
    elif article_key == "turmoil":
        if base_focus:
            clauses.append(base_focus)
        if section_key == "lead":
            if s.get("has_violent_suppression"):
                clauses.append("点明当地「暴力镇压」令下戒严肃杀、街头冲突死伤与平民死亡率攀升的压抑气象")
            if s.get("turmoil_unincorporated"):
                clauses.append("紧扣该州尚属未并入领地的治权现状，交代属地警备、驻军与本地社会旧俗之间的疏离张力")
            if s.get("turmoil_has_barricades") and s.get("turmoil_activism_tier") == "violent":
                _b_city = s.get("turmoil_city_name") or s.get("turmoil_state_name") or "当地城区"
                clauses.append(f"带出{_b_city}街口初现当世材质街垒与戒严盘查的肃杀气息")
            elif s.get("turmoil_activism_tier") == "simmering" and s.get("turmoil_has_obstinance"):
                clauses.append("写出表面维持秩序之下抗税拖缴与消极抗拒持续积聚的暗涌气象")
        elif section_key == "movement":
            if s.get("has_mv_leader"):
                clauses.append("勾勒具名运动代表人物的言谈风貌与号召力")
            if s.get("has_mv_events"):
                clauses.append("将传单、报刊、集会或查禁等具体动态细节化入街头现场")
            if s.get("has_mv_govt_action"):
                clauses.append("写出官府对该运动的扶持或查禁举措与民间呼声之间的张力")
            if s.get("has_violent_suppression"):
                clauses.append("写清该运动在军警武力清街、搜捕与流血伤亡重压下的抗争姿态与街头惊惧")
            if s.get("turmoil_has_tech_tactics"):
                clauses.append("紧扣材料所记当世民间联络与抗争组织形态，将传单揭帖、罢工或隐蔽串联细节落入现场")
            if s.get("turmoil_has_guerrillas"):
                _g_st = s.get("turmoil_state_name") or "当地"
                clauses.append(f"顺势写清{_g_st}外围乡野与边地零星游击队袭扰补给线、依托地形与民间掩护周旋的态势")
            if s["turmoil_has_pop"]:
                clauses.append("结合动乱州具体受访劳作者的境遇，写清生计挤压与身份际遇如何把普通人推向街头旗帜")
        elif section_key == "institutions":
            if s.get("has_violent_suppression"):
                if s.get("has_bureaucracy_card"):
                    clauses.append("紧扣当地「暴力镇压」戒严实况，写清军警或警备力量如何以武力驱散、宵禁搜捕强力弹压民变并推高街区死伤与平民死亡率；同时结合现行官僚体制与当地基层经办人物，如实呈现常规民政运转与弹压倾注之间的真实格局")
                else:
                    clauses.append("紧扣当地「暴力镇压」戒严实况，写清军警或警备力量如何以武力驱散、宵禁搜捕强力弹压民变并推高街区死伤与平民死亡率，并如实呈现常规民政运转与弹压倾注之间的真实格局")
            elif s["turmoil_has_pop"]:
                if s.get("has_bureaucracy_card"):
                    clauses.append("结合现行官僚体制、警务内务法度与当地基层经办人物，分清常规民政运转与治安处置两条线索，写出坐堂官吏或堂区人员在既定法度与民间积怨之间的周旋与吃紧")
                else:
                    clauses.append("结合警务内务法度与当地基层经办人物，分清常规民政运转与治安处置两条线索，写出官署或堂区人员在现行法度与民间积怨之间的周旋与吃紧")
            if s.get("turmoil_has_target_profile"):
                clauses.append("明确写出当地执法主体重点盯防哪些群体，以及现行宗教、族群、结社与言论法度划出的执法边界")
            if s.get("turmoil_has_tech_tactics"):
                clauses.append("将材料所记当世通讯侦控、户籍档案与调兵装备具体化入官署布控与清场细节")
            if s.get("turmoil_unincorporated"):
                clauses.append("突出未并入属地由总督府警备、防区驻军与派驻特派员直接统辖的特殊治权格局")
            if s.get("turmoil_has_obstinance"):
                clauses.append("交代民间消极抗拒对当地征税、征兵、文化同化与官署日常政令推行的拖累")
        elif section_key == "clash":
            if s.get("has_violent_suppression"):
                clauses.append("直面「暴力镇压」下的流血对峙、清街搜捕与死伤代价，交织街头抗争者、提心吊胆守着铺面的生意人以及在宵禁与枪声中求活的沉默家庭，沉着凝重地收束全篇")
            elif s["turmoil_has_pop"]:
                clauses.append("交织街头抗争者、守着铺面叹息的生意人、心力交瘁只求温饱的沉默家庭，以及民间分化或邻里守望的复杂众生相")
            if s.get("turmoil_has_barricades"):
                _b_city = s.get("turmoil_city_name") or s.get("turmoil_state_name") or "当地城区"
                clauses.append(f"将{_b_city}街面出现当世材质街垒的对峙场景落细入笔，写清街口阻滞、巡防清拆与人群进退")
            if s.get("turmoil_has_guerrillas"):
                _g_st = s.get("turmoil_state_name") or "当地"
                clauses.append(f"将{_g_st}乡野边地零星游击队袭扰税卡与补给线的态势与城区局势遥相呼应")
            if s.get("turmoil_activism_tier") == "simmering":
                clauses.append("立足暗流潜伏与消极抗拒格局，以坊间怠工、抗税、匿名揭帖与沉默家庭夜谈沉着收束")
    elif article_key == "migration_change":
        if base_focus:
            clauses.append(base_focus)
        if section_key == "migrants":
            if s.get("is_mass_migration"):
                clauses.append("紧扣这场跨国大规模移民潮的来源国度、抵达口岸与迁入地招工热潮，写出大潮裹挟下具体人物的启程与落脚")
            elif s.get("mig_has_compare"):
                clauses.append("紧扣迁出地与迁入地在工钱、生计与社会接纳度上的真实落差，写出旅途车船与异乡落脚的切身见闻")
            else:
                clauses.append("带出异乡落脚的车马房舍开销、向故土亲人捎信寄钱的牵挂与同乡结伴搭伙的安身之道")
        elif section_key == "transformed":
            if s.get("has_state_shift"):
                clauses.append("以当地年度产业转型大潮为经，以新旧两行当具体劳作者的工场、月薪与生活落差为纬，写活转行前后的切身变化")
            if s["transform_up"] and s["transform_down"]:
                clauses.append("按当事人的阶层走向拉开对照：跃升者写出初入新行当后的眼界开阔、家计宽展及与旧出身的微妙距离；下沉或转行者写出体面收缩、重算柴米与咬牙立身的韧性")
            elif s["transform_up"]:
                clauses.append("写出当事人在阶层跃升后的眼界开阔、家计宽展以及与旧出身之间的微妙距离")
            elif s["transform_down"]:
                clauses.append("写出旧行当变动后的体面收缩、重新算计柴米与咬牙立身的韧性")
        elif section_key == "assimilation":
            if s.get("assim_has_law"):
                if s.get("has_schools", True):
                    clauses.append("紧扣现行公民权、政教与教育法度及学堂投入，写出政策与学校如何重塑当事人的信仰、语言与日常称谓")
                else:
                    clauses.append("紧扣现行公民权与政教法度，写出制度规章与日常往来如何重塑当事人的信仰、语言与日常称谓")
            if s.get("assim_homeland"):
                clauses.append("细写世居本土族群在强势文化与制度推力下面对母语、礼俗与旧信仰的抉择与张力")
        elif section_key == "newhome":
            if s.get("newhome_has_nativist"):
                clauses.append("结合同州各族群在生活水平与政治话语权上的差距以及当地族群政治运动，写出新老居民在共处、竞争与互助之间的真实张力")
            else:
                clauses.append("借移民家庭的灶火饭食、居所器物与社区往来，写出故土记忆与异乡扎根的日常交织")
    elif article_key == "voting":
        if base_focus:
            clauses.append(base_focus)
        if section_key == "lead":
            clauses.append("援引现行宪法选举条文中的法定年入、税额或职业标准，以及籍贯血统、宗教礼仪、品行记录与被选举权规定，写清制度框架下谁有选票、谁可参选")
            if s.get("has_election_parties"):
                if s.get("is_single_party"):
                    clauses.append("紧扣唯一合法执政党的提名格局、基层组织与得票概况，写清一党体制下的代议架构")
                else:
                    clauses.append("紧扣议院格局、执政联盟与在野党的得票及势头，写清制度框架下谁在掌舵、谁在争席")
            if s.get("is_campaign_period"):
                if s.get("is_single_party"):
                    clauses.append("带出选期铺开时的动员集会、标语宣传与街头议论氛围")
                else:
                    clauses.append("带出大选竞选期铺开时的演说、传单与街头议论氛围")
        elif section_key == "gate":
            clauses.append("依据当地合格选民占比、法定门槛条件与各族群或教派的政治话语权落差，写清纸面法条与基层现实之间的层次")
        elif section_key == "ballot":
            vmode = s.get("voting_contrast_mode")
            if vmode == "gate_split":
                clauses.append("以当地拥有选票者与被门槛挡在门外者并置对照，紧扣各自工作场所、实际年收入、籍贯信仰与衣食起居写出投票日现场切片")
            elif vmode == "all_barred":
                clauses.append("聚焦该省因法定门槛高悬而选民稀缺的冷清票站，借两位因不同法定要件（如自由民身份、财产数额或籍贯信仰）被拒于名册之外的当地居民，写出纸面选制与基层现实的巨大落差")
            elif vmode == "gender_gap":
                clauses.append("以步入票站的男性选民与同城有产受教却尚无投票权的女性居民并置对照，写出性别门槛在投票日的具体回响")
            elif vmode == "single_party":
                clauses.append("聚焦唯一合法政党主持下的投票日现场，写出动员流程、基层参与心态与体制秩序")
            else:
                clauses.append("以分属执政阵营与在野阵营的两位同州选民展开投票日对照，结合各自的职业处境、政党支持与切身议题写出交锋")
        elif section_key == "future":
            lead_part = "结合具名运动领袖的号召" if s.get("voting_has_leader") else "结合当前政治运动呼声"
            law_part = "、正在推进的法案进程" if s.get("voting_has_law_progress") else ""
            if s.get("is_single_party"):
                clauses.append(f"锚定同一州份与下届选期时点，{lead_part}{law_part}与执政党基层动员态势，写出体制延续与基层民意的来年走向")
            else:
                clauses.append(f"锚定同一州份与下届大选时点，{lead_part}{law_part}与各党势头消长，写出选举权与代议格局的来年动向")
    elif article_key == "service":
        has_h = s.get("service_has_health", True)
        has_s = s.get("service_has_schools", True)
        focus = base_focus
        if section_key == "lead":
            if s.get("has_bureaucracy_card"):
                focus = "依本国官僚体制与七大常设机构（含未设立机构的民间自理格局），写清谁在坐堂经办以及国家治理触角如何自上而下延伸至基层地方"
            else:
                focus = "依本国七大常设机构（含未设立机构的民间自理格局）与现行法律，写国家治理触角如何自上而下延伸至基层地方"
        elif section_key == "classroom":
            if not has_h and has_s:
                focus = "结合当地识字率、公职雇员与教员，写学堂课堂与地方公署办事窗口的真实运转面貌，以及民间寻医买药的自理格局"
            elif has_h and not has_s:
                focus = "结合当地公职雇员与医护人员，写基层医院诊所与地方公署的真实运转面貌，以及民间私塾或作坊带徒的识字情形"
            elif not has_h and not has_s:
                focus = "结合当地公职雇员与基层实态，写地方公署办事窗口与民间私塾、药铺善堂的自理运转面貌"
        elif section_key == "grassroots":
            if not has_h and has_s:
                focus = "以记者本次探访之州下层民众的一日行止为主线，写国家学务、福利与公署服务落入日常时的具体体验，以及生病时赴药铺善堂自理的冷暖"
            elif has_h and not has_s:
                focus = "以记者本次探访之州下层民众的一日行止为主线，写医护诊治、福利与公署服务落入日常时的具体体验，以及民间私塾或作坊带徒的冷暖"
            elif not has_h and not has_s:
                focus = "以记者本次探访之州下层民众的一日行止为主线，写地方公署与民间私塾、药铺善堂、宗族互助织成的日常冷暖"
        if focus:
            clauses.append(focus)
        if section_key in ("classroom", "grassroots"):
            if has_h and has_s:
                clauses.append("点出基层教员、医护或书吏在现行机构覆盖与人力规模下的日常奔忙，以及普通家庭跨越识字与文书门槛时的真实冷暖")
            elif has_s:
                clauses.append("点出基层教员与官署书吏在现行机构覆盖与人力规模下的日常奔忙，以及普通家庭跨越识字与文书门槛时的真实冷暖")
            elif has_h:
                clauses.append("点出基层医护与官署书吏在现行机构覆盖与人力规模下的日常奔忙，以及普通家庭就医办文的真实冷暖")
            else:
                clauses.append("点出官署书吏与民间街坊在国家公共服务尚未铺开时的日常周旋与冷暖")
            if s.get("has_bureaucracy_card"):
                clauses.append("结合现行官僚体制下的公署作风与经办人物身份，写出地方窗口办事的具体气场与礼数")
    else:
        if base_focus:
            clauses.append(base_focus)

    # 横切感官、风土与投资短语 (实有才注入)
    if s["has_state_flavor"] and article_key in (
        "railway", "service", "turmoil", "letters", "disease",
        "voting", "migration_change",
    ):
        clauses.append("将州情速写所记的路网、治理与民风自然化入场景")
    if s["has_food_flavor"]:
        clauses.append("顺手带出一笔屋里的灶火与饭食，让油盐柴米和碗筷热气把人物的家计光景落到实处")
    if s["has_living_flavor"]:
        clauses.append("将人物身上的衣料鞋帽、所住屋舍的格局陈设与日常代步的车船脚力融进走动起居里，随场景自然显出其行当与家境")
    if s["has_investment"]:
        clauses.append("顺势写出该户分红收益与所投企业本年市况的盈亏冷暖")

    kind = "lead" if s["is_lead"] else "section"
    tier = s["density_tier"]
    (lo, hi), length_guide = MAGAZINE_LENGTH_GUIDES[kind][tier]
    voice_guide = compose_magazine_voice(article_key, section_key, s)

    if s["is_lead"]:
        bridge_guide = "作为本篇开篇，立起全篇核心人物、主线物事与现场气息。"
    elif s["is_crime"]:
        if s.get("has_player_log"):
            bridge_guide = "紧扣卷内玩家侦办与审理实录的行动顺序、线索、判词与评价，本节从专属人物或办案环节的视角切入，补充展开新的现场与证词细节，全篇人物、判词与结局前后一致。"
        else:
            bridge_guide = "紧扣案件既定的时间线、物证清单与最终结局，本节从专属人物或办案环节的视角切入，补充展开新的现场与证词细节。"
    else:
        bridge_guide = "承接前文已经交代的核心人物与主线脉络，本节转入新的地点、新的人物或新的观察切面，顺着全篇节奏向前推进。"

    dynamic_brief = "；".join(c.rstrip("。；") for c in clauses if c.strip()) + "。"
    return {
        "voice_key": s["voice_key"],
        "voice_guide": voice_guide,
        "dynamic_brief": dynamic_brief,
        "length_guide": length_guide,
        "bridge_guide": bridge_guide,
        "density_tier": tier,
        "lo": lo,
        "hi": hi,
    }


def compose_magazine_intro_brief(data, n_arts):
    """装配杂志导言的动态约稿说明 (无财政时不提国家财政，满足回归测试)。"""
    data = data or {}
    m = data.get("magazine") or {}
    pool = m.get("pool") or {}
    clauses = ["总览本年度国内大势，自然预告本期各篇特稿，体现本刊的编辑视野与时代气质"]
    if pool.get("special"):
        spec = "点明本期为《社会与法》专版，统领头版大案与两则案情简报"
        if "disease" in (pool.get("picked") or []):
            spec += "，并顺带预告同期刊发的疫情特稿"
        clauses.append(spec)
    pct = (data.get("fiscal") or {}).get("balance_pct_gdp")
    if isinstance(pct, (int, float)):
        clauses.append("提及国家财政盈余或赤字占GDP比例时，依本期所记数字自然嵌入")
    at_war = m.get("player_at_war")
    if not at_war:
        clauses.append("全篇立足和平年代的日常与社会变迁展开")
    return {
        "dynamic_brief": "；".join(clauses) + "。",
        "length_guide": "导言正文约 400 至 600 字，分 2 至 3 段自然展开。",
    }


# ---------------------------------------------------------------------------
# 五、报纸系统提示词按板块动态装配
# ---------------------------------------------------------------------------

_SOURCE_ATTR_SENTENCE_RE = re.compile(r"消息归属在板块首段点明一次[^；。]*[；。]")
_INTERVIEW_SECTIONS = frozenset(("family", "peer", "unemployed"))
_PERSON_FACT_GUIDE_SECTIONS = frozenset((
    "politics", "war", "society", "epidemic", "family", "peer", "unemployed",
))
_MONEY_NUM_EXAMPLE_RE = re.compile(r"[0-9,亿万]+\s*\{CURRENCY\}、")
_GENERIC_MONEY_RE = re.compile(
    r"[\d一二三四五六七八九十百千万亿]+(?:\.\d+)?(?:万|亿)?"
    r"(?:英镑|镑|法郎|马克|比索|美元|卢布|里拉|盾|克朗|日元|银元|银圆|两|元|分|便士|先令|生丁|戈比)"
)


def _facts_contain_money(facts, unit):
    """判定实发事实文本中是否确含货币金额。"""
    if not facts:
        return False
    if unit and unit in facts:
        return True
    return bool(_GENERIC_MONEY_RE.search(facts))


def compose_newspaper_system_prompt(
    key, signals, st, facts, *, unit="英镑", src="", fact_guide=None,
):
    """按板块题材与实发 facts 动态装配报纸 system 提示词 (纯函数)。

    1. 报格与消息来源起笔:
       - 有 src 的新闻板块保留首段一次机构归属;
       - 采访三栏切换为记者实地登门见闻起笔;
       - 无 src 的板块 (headline/comment/ads 等) 自动剥离官源归属句。
    2. 按板块装配正向采写准则 (style.SECTION_MATERIAL_GUIDES)。
    3. 人物称谓规则仅在含人物/群像的板块挂载。
    4. 数字格式: ads 不挂载; 无金额板块剔除货币金额示例。
    5. 货币口径: 仅在非 ads 且实发 facts 确含货币金额时挂载。
    """
    voice = (st or {}).get("voice") or ""
    if key in _INTERVIEW_SECTIONS:
        voice = _SOURCE_ATTR_SENTENCE_RE.sub(
            "本栏由记者亲赴现场采访，首段以记者到访的见闻起笔。", voice
        )
    elif not src:
        voice = _SOURCE_ATTR_SENTENCE_RE.sub("", voice)

    parts = [voice] if voice else []
    sig = signals or {}
    mat_guide = style.SECTION_MATERIAL_GUIDES.get(key) or style.MATERIAL_HEAD
    if key == "headline" and (st or {}).get("use_ganzhi"):
        gz = (st or {}).get("ganzhi") or ""
        yr_tag = f"干支岁次（{gz}年）" if gz else "干支岁次"
        mat_guide = mat_guide.replace("公历年份", yr_tag)
    elif key == "politics":
        upper_name = sig.get("upper_chamber") or "上院"
        pol_items = ["国体架构", f"{upper_name}席位消长"]
        if sig.get("has_elections") and not sig.get("is_single_party"):
            pol_items.append("各党派与利益团体的博弈")
        else:
            pol_items.append("利益团体的势力消长")
        if sig.get("has_law_activity"):
            pol_items.append("新颁法令")
        pol_items.append("元首动态")
        mat_guide = f"采写守则：政局栏围绕{'、'.join(pol_items)}落笔，交代各方角力的实在线索。"
    elif key == "society" and sig.get("has_migration"):
        mat_guide = (
            "采写守则：社会民生栏由族群构成、教派风俗、识字进退与人口流徙切入，"
            "借坊间日常与公共生活写出各地民情冷暖。"
        )
    elif key == "epidemic" and sig.get("has_health"):
        mat_guide = (
            "采写守则：疫情栏写清疫病名目、传染路径、染病与病亡数目，"
            "以及官府检疫举措、医局救治和街坊自保的实况。"
        )
    if mat_guide:
        parts.append(mat_guide)

    if key in _PERSON_FACT_GUIDE_SECTIONS and fact_guide:
        parts.append(fact_guide)

    has_money = (key != "ads") and _facts_contain_money(facts, unit)
    if key != "ads":
        num_guide = (st or {}).get("number_guide")
        if num_guide:
            if not has_money:
                num_guide = _MONEY_NUM_EXAMPLE_RE.sub("", num_guide)
            parts.append(f"数字格式：{num_guide.replace('{CURRENCY}', unit)}")
    if has_money:
        parts.append(f"货币口径：金额统一使用{unit}的主辅币体系，数额依循本期所记。")

    return "\n\n".join(parts)
