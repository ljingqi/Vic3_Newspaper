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

import style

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
        "range": (700, 1100),
        "text": "正文约 700 至 1100 字，按童年与少年片断分为 2 至 3 节，聚焦家计、日常与初见世事的瞬间。",
    },
    "truncate": {
        "range": (1400, 2200),
        "text": "正文约 1400 至 2200 字，按成长与立身阶段分为 3 至 5 节，随岁月推移自然推进至封档之年。",
    },
    "full": {
        "range": (2000, 2800),
        "text": "正文约 2000 至 2800 字，按人生阶段分为 5 至 6 节，从出生写到终老，详略错落。",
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
    return {
        "sphere": sphere or style.SPHERE_OTHER,
        "vol_no": vol_no,
        "n_volumes": n_volumes,
        "vol_pos": vol_pos,
        "start": start,
        "end": end,
        "years": years,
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
        "n_events": int(n_events or 0),
        "facts_chars": int(facts_chars or 0),
        "density_tier": tier,
    }


def compose_epilogue_volume_brief(signals):
    """由单卷信号装配自然语言写作重心、结构指引与弹性篇幅。"""
    s = signals
    clauses = []

    # 1. 政体与中枢主线
    if s["govt_changed"]:
        clauses.append(
            f"写清政体由{s['start_govt']}转为{s['end_govt']}的制度转折与权柄转移"
        )
    elif s["end_govt"]:
        if s["rulers_changed"]:
            clauses.append(
                f"立足本卷{s['end_govt']}的政治架构，交代元首更迭与执政力量的消长"
            )
        else:
            clauses.append(
                f"立足本卷{s['end_govt']}的统治秩序，写清中枢运转与权力格局"
            )

    # 2. 立法改废
    if s["has_law"]:
        clauses.append("剖析新颁与废止法律背后的社会诉求及国家职能变迁")

    # 3. 经济、财政与贸易
    econ_bits = ["经济体量与产业脉动"]
    if s["has_fiscal"]:
        if s["fiscal_dominant"] == "deficit":
            econ_bits.append("国库赤字与岁入岁出结构")
        elif s["fiscal_dominant"] == "surplus":
            econ_bits.append("国库盈余与公共开支取向")
        else:
            econ_bits.append("国库收支消长与财政结构")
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
                f"写透本卷{war_phrase}的缘起、伤亡耗资与疆域进退，交代对外位次的变化"
            )
        else:
            clauses.append(
                f"写透本卷{war_phrase}的缘起、伤亡耗资与外交后果，交代战火对内政与国库的牵动"
            )
    elif s["has_territory_change"]:
        clauses.append("交代本卷疆域变动、属国关系与对外威望消长")
    elif s["has_world_wars"]:
        clauses.append("交代本国在列强竞逐与外部战火中的处境与对外姿态")

    # 5. 人口、社会、疫病与技术
    soc_bits = ["人口增减、职业与族群分布、识字率及生活水平的实际冷暖"]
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

    dynamic_brief = (
        f"本卷叙写 {s['start']}—{s['end']} 年共 {s['years']} 年的历史进程："
        + "；".join(clauses) + "。" + closing
    )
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
                                 has_trade, has_war):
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

    dynamic_brief = (
        f"开篇以 {start} 年与 {end} 年的宏观对照立起全书气象，点缀最具分量的两三个关键数字；"
        f"中段以流畅的史论散文自然引出贯穿这 {span} 年的深层历史张力——"
        + "、".join(theme_bits) + f"；末段{arc_clause}，留出开卷的纵深感。"
    )
    return {
        "dynamic_brief": dynamic_brief,
        "length_guide": length_guide,
        "min_chars": 260 if n_volumes <= 1 else 360,
    }


def compose_epilogue_outro_brief(*, start, end, span, n_volumes,
                                 govt_changed, start_govt, end_govt,
                                 has_war, has_trade):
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

    dynamic_brief = (
        f"以史家回望的眼光总括 {start}—{end} 年的变与不变，聚焦"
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
    guide_spec = BIO_LENGTH_GUIDES.get(bio_mode, BIO_LENGTH_GUIDES["truncate"])
    lo, hi = guide_spec["range"]
    end_age = end - person["birth_year"]

    # 探测传主真实经历过的具体生活线索，做到「实有才引导」
    sources = {n.get("source") for n in (nodes or [])}
    threads = [
        f"从 {person['birth_year']} 年出生地{person['place']}的家境、营生与日常开销起笔，"
        f"以具体器物与家计账目立起家庭在地方上的位置"
    ]
    if person.get("culture_changed") and person.get("official_name"):
        threads.append(
            f"写清{person['assim_year']}年前后因公民权法改用登记名「{person['official_name']}」的语言与身份落差"
        )
    elif person.get("children_assimilate"):
        threads.append("写清家中母语与下一代学堂语文之间的代际过渡")
    if person.get("convert"):
        threads.append("写清国教体制下改宗与家中旧礼并存的微妙处境")
    if "wars" in sources:
        threads.append("战争经由征兵名册、配给、物价或后方转产渗入日常，只写人物亲眼所见的一角")
    if "epidemic" in sources:
        threads.append("疫病经由钟声、街巷传闻与邻里丧亲落在日常生活里")
    if "laws" in sources:
        threads.append("新法经由学堂课本、税单、工钱或堂区布告改变家里的日常")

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
