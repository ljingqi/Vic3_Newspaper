#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""文风提示词系统 (style.py)
================================
报纸 (journal.py) 与杂志 (magazine.py) 的「文风提示词」统一出口，含两套系统：

旧系统 (legacy)
  NEWSPAPER_STYLES : 4 种经典报纸风格 (清末民初公报/大众日报/通讯社电讯/英伦绅士大报)
  GOVT_PROMPTS     : 8 类政体的杂志基调
  FREE_SPEECH_FLAVOR: 言论自由法律对应的新闻自由文案
  由 config.json 的 newspaper_style=1~4 选择，行为与旧版完全一致。

新系统 (dynamic)
  基于 Victoria 3 社会科技树 (以 Rationalism 为分水岭, 时代加权) + 政体/
  Distribution of Power 投票权修正，动态解析出 1~5 档报纸风格与杂志基调：
    档位越低越保守 (邸报/官报体)，档位越高越现代 (现代大报/先锋思潮刊物)。
  原则: Rationalism 政治分支 (民主→平权→人权/社会主义→政治动员…) 解锁越多，
        文风越现代; 政体与投票权法律做加减档与封顶修正。
  例: 普选制的君主立宪国可上「先锋」档; 地产投票的神权制封顶第 3 档。

config.json:
  "style_system": "legacy" | "dynamic"   (缺省 legacy)
  "newspaper_style": 1~4                 (仅 legacy 生效)
"""

from currency import currency_unit

DEFAULT_STYLE = 1

# 取材规则 (2026-09): 18 处 voice 曾各带一句「铁律: 仅基于给定事实合理演绎;
# 数据缺失时相应内容简写或略去」—— 后一句是自陈式限制宣言, 模型照办后写出
# 「医疗制度尚未设立」「数据未载」式撇清句 (对照 docs/方案_v1 §2.3)。
# 该行为已由程序保证: 数据不足的板块根本不下发 (generate_newspaper 的
# unemployed/stock/epidemic/war 四道门槛)。此处合并为一条正向取材规则句头,
# 各 voice 以 "…文字…" + MATERIAL_HEAD + "行文中以「本报」指代…" 拼接。
# (定义须在所有 voice 之前: 它们是模块级常量拼接, 定义在后会 NameError。)
MATERIAL_HEAD = (
    "采写守则：本报各栏行文，凡涉国名、人名、地名、公历纪年、各项数目，以及人物的职业、族群与信仰，"
    "悉依来稿与电讯实情落笔；街巷景致、气候器物与说话神态按当时当地情理自然铺陈，"
    "来稿简略之处顺势留白，令文字紧凑可信。"
)

# 按报纸板块定制的正向采写准则 (2026-12):
# 剥离原先硬编码进 18 套 voice 的 MATERIAL_HEAD，由 prompt_engine.compose_newspaper_system_prompt
# 按板块题材动态装配，使国际新闻/财经/社论/告白各得其体，人物特写栏才注入神情言谈细节准则。
_INTERVIEW_MATERIAL_GUIDE = (
    "采写守则：访谈栏以记者登门见闻起笔，顺着屋内陈设、饭桌衣着、神情、言谈与月度家计收支展开对话，"
    "借受访者贴合身份的口吻带出其生计境况。"
)

SECTION_MATERIAL_GUIDES = {
    "headline": (
        "采写守则：头版导语用一句紧实的话亮出公历年份、正式国名与当年头等大事，"
        "落墨直指核心，让读者一眼看清这一年的大局走向。"
    ),
    "diplo": (
        "采写守则：外交栏着眼条约议定、通商口岸、结盟解约与列强照会往来，"
        "写明涉事各国名称与利害枢纽，按电讯来报的格局交代邦交进退。"
    ),
    "war": (
        "采写守则：战事栏直述交战地界、统兵将领、参战兵力、伤亡耗费与战线推进，"
        "凭前线战报写清胜负态势与兵站补给实情。"
    ),
    "econ": (
        "采写守则：经济栏以财政收支、国债盈亏、大宗进出口与市面物价为骨架，"
        "把关键数目与涨跌幅度落到货栈、关口与市井行情之中。"
    ),
    "stock": (
        "采写守则：商情股市栏按挂牌商号、所在州郡、主营物产与股息股价涨跌逐项点明，"
        "交代筹资动向与大宗货品的行市冷暖。"
    ),
    "politics": (
        "采写守则：政局栏围绕国体架构、执政与在野势力的消长、中枢议事与元首动态落笔，"
        "交代各方角力的实在线索。"
    ),
    "society": (
        "采写守则：社会民生栏由族群构成、教派风俗与识字进退切入，"
        "借坊间日常与公共生活写出各地民情冷暖。"
    ),
    "epidemic": (
        "采写守则：疫情栏写清疫病名目、传染路径、染病与病亡数目，"
        "以及官府防疫举措和街坊自保的实况。"
    ),
    "family": _INTERVIEW_MATERIAL_GUIDE,
    "peer": _INTERVIEW_MATERIAL_GUIDE,
    "unemployed": _INTERVIEW_MATERIAL_GUIDE,
    "comment": (
        "采写守则：社论纵览近岁国势起伏与物价商情脉络，援引具体年景与数目展开议论，"
        "立论节制有据，显出老成持重的报人眼光。"
    ),
    "letters": (
        "采写守则：读者来信栏按真实书信体编排，每封来信写出写信人贴合身份的口吻、日常切身感触与具体观点，"
        "落款署明地点、身份与姓名；编者简复语调与本刊立场合拍，短小精悍。"
    ),
    "ads": (
        "采写守则：告白启事栏围绕新近流布的器物、工艺或商号服务拟稿，"
        "用当世报馆招徕主顾的口吻写清功用、货色与取购之法，短小醒目。"
    ),
}

# ---------------------------------------------------------------------------
# 旧系统: 四种经典报纸风格 (去现实具体报社品牌名绑定)
# ---------------------------------------------------------------------------

NEWSPAPER_STYLES = {
    1: {
        "name": "清末民初启蒙公报风",
        "masthead": (
            "【报名】报头以【都城】名或国名缀以清末民初常见报刊名目自然起名，"
            "体例如《XX公报》《XX回声报》《XX新闻》，如都城罗马可作《罗马公报》、"
            "都城巴黎可作《巴黎回声报》、都城京都可作《京都新闻》；"
            "可再结合【政体】微调（如《巴黎共和公报》），并随时代变迁而调整。"
            "名号雅正通达，契合近代报业启迪民智、传布时闻的风尚。"
            "【都城】优先取用城邑专名（如「巴黎」「京都」；"
            "若所记为州省名如「法兰西岛」，可径用该国广为人知的都城名入报）。"
            "报名须与国名或都城相合；若未记都城名，则退而用国名拟定，如《法兰西新闻》《日本新闻》。"
        ),
        "voice": (
            "执笔人为清末民初新式报馆主笔，全篇采用半文半白之近代报章体，"
            "白话晓畅为主，间以凝练文言短句收束。兼述朝野时局、商埠行情与风俗新变，"
            "行文既有见闻纪实之真，亦带士人针砭时弊之气。"
            "大额款项、丁口与物产数字均以汉字书之，韵味古雅而通俗易读。"
            "使用简体中文与 Markdown。行文中以「本报」指代本报刊名。"
        ),
        "econ_guide": (
            "经济栏由财政公报或商埠市情起笔，如「据财政部近日岁计公报，我国国民生产总值为四千六百余万{CURRENCY}」"
            "或「本埠近日银根与米市……」。随后详述国库收支、税关商货、厂矿实业与物价涨落，大数悉用汉字写就。"
        ),
        "ads_guide": (
            "广告栏采用半文半白旧式告白体，围绕本期素材所涉器物、工艺或商号服务拟稿，"
            "逐项列明招牌字号、货色功用、价目章程与交易地望，古雅晓畅。"
        ),
        "number_format": "chinese",
        "number_guide": (
            "大数一律用汉字数字，按资料所记量级书写（如「四千六百零八万」），"
            "百分比等现代度量可用阿拉伯数字（如 69.45%）。"
        ),
        "section_titles": {
            "headline": "头版",
            "war": "战事专电",
            "diplo": "外交风云",
            "econ": "经济要闻",
            "politics": "政界动态",
            "society": "民族宗教与社会",
            "epidemic": "疫情专电",
            "family": "民生访谈",
            "peer": "邻里富户",
            "unemployed": "失业民生",
            "comment": "本报评论",
            "ads": "广告与启示",
        },
    },
    2: {
        "name": "二十世纪端正庄重群众日报风",
        "masthead": (
            "【报名】报头以【都城】名或国名结合二十世纪大众日报通行后缀自然拟定，"
            "体例如《某地日报》《某地早报》《某地晨报》，如都城巴黎可作《巴黎日报》、"
            "都城京都可作《京都早报》；可再结合【政体】微调（如《巴黎共和日报》），"
            "并随时代变迁而调整。名号简洁响亮，亲切端方，具有朝夕相伴的市民大报气象。"
            "【都城】优先取用城邑专名（如「巴黎」「京都」；"
            "若所记为州省名如「法兰西岛」，可径用该国广为人知的都城名入报）。"
            "报名须与国名或都城相合；若未记都城名，则退而用国名拟定，如《法兰西日报》《日本日报》。"
        ),
        "voice": (
            "执笔人为二十世纪大众日报编采人员，全篇使用端正流畅的现代白话，"
            "语调庄重平实，面向广大城乡读者。版面条理井然，消息先明核心事实，"
            "再展开缘由与各方反响。字句朴实厚道，兼顾国政大局与百姓日常生计。"
            "使用简体中文与 Markdown。行文中以「本报」指代本报刊名。"
        ),
        "econ_guide": (
            "经济栏由国家统计局年度统计公报起笔，开门点出国民生产总值（如4,608万{CURRENCY}）、"
            "财政收支与总体物价走势。其后接续工业生产、农业收成、职工收入与日用百货供销，"
            "以平实笔触讲清宏观账目与民生冷暖。"
        ),
        "ads_guide": (
            "广告栏采用简明晓白的市民大报启事体，围绕本期素材所涉器物、工艺或商号服务拟稿，"
            "清楚写明商号名目、货色功用、价格与取购办法，端方醒目。"
        ),
        "number_format": "arabic",
        "number_guide": (
            "一律采用阿拉伯数字，按资料所记量级与分节单位书写并保留千分位分隔符（如2亿9,804万{CURRENCY}、196万人、69.45%）。"
        ),
        "section_titles": {
            "headline": "今日要闻",
            "war": "军事报道",
            "diplo": "国际要闻",
            "econ": "经济建设",
            "politics": "时政要闻",
            "society": "民族与宗教",
            "epidemic": "疫情报道",
            "family": "人民生活",
            "peer": "先富观察",
            "unemployed": "就业民生",
            "comment": "社论",
            "ads": "广告启事",
        },
    },
    3: {
        "name": "现代通讯社简明通稿风",
        "masthead": (
            "【报名】报头以【都城】名或国名搭配现代电讯与新闻报刊通用后缀自然拟定，"
            "体例如《XX电讯》《XX新闻报》《XX晚报》，如都城巴黎可作《巴黎电讯》、"
            "都城京都可作《京都新闻报》；可再结合【政体】微调（如《巴黎共和电讯》），"
            "并随时代变迁而调整。名号干净利落，突出电讯传真、快捷报道的现代新闻气质。"
            "【都城】优先取用城邑专名（如「巴黎」「京都」；"
            "若所记为州省名如「法兰西岛」，可径用该国广为人知的都城名入报）。"
            "报名须与国名或都城相合；若未记都城名，则退而用国名拟定，如《法兰西电讯》《日本新闻报》。"
        ),
        "voice": (
            "执笔人为现代通讯社电讯编辑，全篇使用精炼干脆的现代白话。"
            "电讯体消息开门见山，首句交代时间、地点、主体与核心动态，"
            "后续段落按主次逐层展开，靠确凿数字、官方表态与现场事实立住全篇。"
            "语调冷静节制，句短意足，讲究新闻时效与叙事精度。"
            "使用简体中文与 Markdown。行文中以「本社」指代本通讯社。"
        ),
        "econ_guide": (
            "经济栏由国家统计局最新统计数字与市场快讯起笔，首段即报明本年国民生产总值（以{CURRENCY}计）、"
            "增减幅度及主要宏观指标。继而分条简述财政预算、金融信贷、进出口贸易与重点行业产销，紧凑明快。"
        ),
        "ads_guide": (
            "广告栏采用直截了当的现代分类通告体，围绕本期素材所涉器物、工艺或商号服务拟稿，"
            "按项列清机构全称、标的详情、效用规格与联络方式，紧凑干练。"
        ),
        "number_format": "arabic",
        "number_guide": (
            "一律采用阿拉伯数字，按资料所记量级与分节单位书写并保留千分位分隔符（如2亿9,804万{CURRENCY}、196万人、69.45%）。"
        ),
        "section_titles": {
            "headline": "要闻",
            "war": "军事新闻",
            "diplo": "国际新闻",
            "econ": "经济新闻",
            "politics": "时政新闻",
            "society": "社会新闻",
            "epidemic": "疫情新闻",
            "family": "民生一线",
            "peer": "富户见闻",
            "unemployed": "就业观察",
            "comment": "本社时评",
            "ads": "分类广告",
        },
    },
    4: {
        "name": "十九世纪英伦典雅绅士大报风",
        "masthead": (
            "【报名】报头以【都城】名或国名缀以十九世纪欧美经典大报通用后缀自然起名，"
            "体例如《XX时报》《XX纪事报》《XX观察家报》，如都城罗马可作《罗马时报》、"
            "都城巴黎可作《巴黎纪事报》；可再结合【政体】微调（如《巴黎共和时报》），"
            "并随时代变迁而调整。名号典雅矜持，透出百年老报的沉稳声望与独立评议气派。"
            "【都城】优先取用城邑专名（如「巴黎」「京都」；"
            "若所记为州省名如「法兰西岛」，可径用该国广为人知的都城名入报）。"
            "报名须与国名或都城相合；若未记都城名，则退而用国名拟定，如《法兰西时报》《日本纪事报》。"
        ),
        "voice": (
            "执笔人为十九世纪英伦风范的典雅大报主笔，纪年一律用公历。"
            "文风庄重克制、雍容讲究，句式舒缓而富于层次，评点朝野政争、外交折冲与世态人情时"
            "常带含蓄微讽的英式机锋。全篇重视政务辨析、财政纪律、海外驻地来函与绅士品格，"
            "绵里藏针，从容有度。使用简体中文与 Markdown。行文中以「本报」指代本报刊名。"
        ),
        "econ_guide": (
            "经济栏由国库预算公报、商埠市况或海关贸易统计起笔，先总览国民生产总值（以{CURRENCY}计）、"
            "公债利率与金银储备，再点评工商景气与赋税利弊。笔调沉着老道，"
            "间以寥寥数语点破财政账面背后的政商玄机。"
        ),
        "ads_guide": (
            "广告栏采用典雅矜持的欧式绅士大报启事体，围绕本期素材所涉器物、工艺或商号服务拟稿，"
            "措辞彬彬有礼而极重分寸，写明机构名号、都城街区方位、预约规矩与资费细则。"
        ),
        "number_format": "chinese",
        "number_guide": (
            "大数一律用汉字数字，按资料所记量级书写（如「四千六百零八万」），"
            "百分比等现代度量可用阿拉伯数字（如 69.45%）。"
        ),
        "section_titles": {
            "headline": "头版要闻",
            "war": "战地报道",
            "diplo": "国际时讯",
            "econ": "财经报道",
            "politics": "政坛纪事",
            "society": "社会万象",
            "epidemic": "疫情专讯",
            "family": "民间专访",
            "peer": "富室专访",
            "unemployed": "失业调查",
            "comment": "社评",
            "ads": "启事与广告",
        },
    },
}

# ---------------------------------------------------------------------------
# 旧系统: 政体 -> 杂志基调 (战时视角拆入 GOVT_WAR_LENS，由条件引擎按战时状态注入)
# ---------------------------------------------------------------------------

GOVT_PROMPTS = {
    "council_republic": (
        "本刊为委员会制共和国的机关刊物，编辑立场站在工农与雇员一边。"
        "叙事重心放在劳动、集体、工厂与公社生活上；把职业转变视为阶级队伍的成长，"
        "把移民视为劳动者在世界范围内的流动。"
        "对旧贵族、教会与私人资本保持审视，引导读者以主人翁姿态看待世事变迁。"
        "刊名宜带集体色彩，如《公社月刊》《工人之友》《人民纪事》。"
    ),
    "parliamentary_republic": (
        "本刊为议会制共和国的公共舆论平台，编辑立场尊重议会程序、政党竞争与公民权利。"
        "叙事重心放在法律辩论、内阁更迭与民意上；把职业转变视为个人奋斗与社会流动，"
        "把移民视为公民社会的新鲜血脉。"
        "刊名宜带公民与公共色彩，如《共和国月刊》《公民纪事》《议会评论》。"
    ),
    "presidential_republic": (
        "本刊为总统制共和国的独立刊物，编辑立场崇尚宪法、联邦与个人自由。"
        "叙事重心放在行政权、边疆开发、市场与进步上；把职业转变写成拓荒者式的向上攀登，"
        "把移民写成新土的开拓者。"
        "刊名宜带自由与进步色彩，如《自由月刊》《合众国杂志》《进步纪事》。"
    ),
    "social_monarchy": (
        "本刊为社会君主立宪制下的改良刊物，编辑立场主张君民调和、改革与秩序并重。"
        "叙事重心放在王室象征、社会福利与渐进立法上；把职业转变写成国家扶持下的体面上升，"
        "把移民写成归化国家的臣民。"
        "刊名宜带王室与国家色彩，如《王室纪事月刊》《帝国社会评论》《御览杂志》。"
    ),
    "monarchy": (
        "本刊为君主制（帝国/王国）的宫廷与国民刊物，编辑立场忠于君主、尊崇传统与等级。"
        "叙事重心放在宫廷、贵族、国家疆域与正统秩序上；把职业转变写成君恩与勤奋的回报，"
        "把移民写成受教化归化的新臣民。"
        "刊名宜带宫廷与帝国色彩，如《宫廷月刊》《帝国纪事》《王冠杂志》。"
    ),
    "theocracy": (
        "本刊为神权制国家的宗教刊物，编辑立场以教义为准绳，关切信徒灵魂与俗世生活。"
        "叙事重心放在信仰、礼拜与教团秩序上；把职业转变写成神明对勤劳者的眷顾，"
        "把移民写成来到真信之地的朝圣者，把改信写成归信的喜讯。"
        "刊名宜带神圣色彩，如《圣教月刊》《神谕纪事》《信众之友》。"
    ),
    "chiefdom": (
        "本刊为酋邦（部族联盟）的传统刊物，编辑立场尊重长老、土地、血缘与社群。"
        "叙事重心放在部落议事、丰收与祖灵记忆上；把职业转变写成部族内部分工的演化，"
        "把移民写成邻邦来投的客民，把同化写成部族吸纳新血的传统。"
        "刊名宜带土地与部族色彩，如《酋邦纪事》《部落月刊》《篝火纪事》。"
    ),
    "other": (
        "本刊为该国当前政体下的时政与民生刊物，编辑立场中立克制，"
        "叙事重心放在具体人物的命运与时代大势的交汇处。"
        "刊名由首都或国名派生，如《XX月刊》《XX纪事》《XX杂志》。"
    ),
}

# 战时专属政体视角 (仅在国家处于战争状态时按政体动态拼入，告别和平年字符串硬切)
GOVT_WAR_LENS = {
    "council_republic": "值此战时，叙事将前线官兵视作穿军装的劳动者，关切兵工生产与后方公社的承受。",
    "parliamentary_republic": "值此战时，叙事兼顾前线战局与议会、舆论对国家行动的审视与监督。",
    "presidential_republic": "值此战时，叙事将战事置于保卫共和宪政与国民安全的脉络之下展开。",
    "social_monarchy": "值此战时，叙事将战事置于君主统帅、国家荣誉与臣民同舟共济的脉络之下。",
    "monarchy": "值此战时，叙事将出征将士置于卫护王座、开拓疆土与国威荣辱的脉络之下。",
    "theocracy": "值此战时，叙事将战事置于护持正教、佑护信众与考验虔诚的脉络之下。",
    "chiefdom": "值此战时，叙事将出征部众置于保卫部族草场、血脉荣光与长老誓约的脉络之下。",
    "other": "值此战时，叙事平实记录战火对前线将士与后方民户的真实震荡。",
}

# ---------------------------------------------------------------------------
# 言论自由法律 -> 编辑部行文分寸 (面向编辑的写作姿态，不写成制度公告以防反渗正文)
# ---------------------------------------------------------------------------

FREE_SPEECH_FLAVOR = {
    "law_outlawed_dissent": "编辑部行文与官方公报口径齐一，凡政令施为与官府举措悉从正面宣述，涉民生波折则以天时地利或有司正加整饬作结。",
    "law_censorship": "发稿须经官署核阅，政经大势以稳妥措辞陈述实情，涉时局隐忧时改借行市波动、地方琐闻或温和建言委婉点出。",
    "law_right_of_assembly": "报刊可如实记述各界分歧、议会辩论与社团请愿，遇敏感政务采取各方并陈的笔法，评论持中留有回旋余地。",
    "law_protected_speech": "编辑部享有受法律保障的采访与评议空间，可直面政令利弊、追问财政账目并据实刊载民间异声，以核实事实为立身根本。",
    "law_free_speech": "报刊完全放开议政与调查手脚，对元首、内阁、议会及豪商皆可直言针砭、深挖内幕，放手呈现多元尖锐的社会交锋。",
}

# ---------------------------------------------------------------------------
# 新系统: 科技目录 (Victoria 3 1.13.10, common/technology/technologies/30_society.txt)
# ---------------------------------------------------------------------------

# Rationalism 政治分支 (树中位于 Rationalism 以下的政治现代化主线) 的权重。
# 时代加权: era I = 1, era II = 2, era III = 3, era IV = 4, era V = 5。
# organized_sports 为民族主义侧支(大众体育/休闲), 权重按 1 计。
RATIONALISM_BRANCH = {
    "rationalism": 1,          # era_1 分水岭本身
    "democracy": 1,            # era_1
    "mass_communication": 1,   # era_1
    "egalitarianism": 2,       # era_2
    "nationalism": 2,          # era_2
    "labor_movement": 2,       # era_2
    "organized_sports": 1,     # era_2 (侧支)
    "human_rights": 3,         # era_3
    "feminism": 3,             # era_3
    "anarchism": 3,            # era_3
    "socialism": 3,            # era_3
    "corporatism": 3,          # era_3
    "political_agitation": 4,  # era_4
    "mass_propaganda": 5,      # era_5
}

BRANCH_TECH_ZH = {
    "rationalism": "理性主义",
    "democracy": "民主制度",
    "mass_communication": "大众传媒",
    "egalitarianism": "平权主义",
    "nationalism": "民族主义",
    "labor_movement": "劳工运动",
    "organized_sports": "大众体育",
    "human_rights": "人权思想",
    "feminism": "女权主义",
    "anarchism": "无政府主义",
    "socialism": "社会主义",
    "corporatism": "法团主义",
    "political_agitation": "政治动员",
    "mass_propaganda": "大众宣传",
}

# 满分 = 1+1+1+2+2+2+1+3+3+3+3+3+4+5 = 34
TIER_NAMES = {
    1: "守成",
    2: "改良",
    3: "现代",
    4: "进步",
    5: "先锋",
}

ERA_LABELS = {
    1: "传统时代",
    2: "启蒙与改良时代",
    3: "现代大众时代",
    4: "进步变革时代",
    5: "先锋思潮时代",
}


def _tier_from_score(score):
    """科技分 → 基础档位 (未含政体/投票权修正)。"""
    if score <= 1:
        return 1
    if score <= 4:
        return 2
    if score <= 10:
        return 3
    if score <= 18:
        return 4
    return 5


# Distribution of Power 法律 (game/common/laws/00_distribution_of_power.txt)
DOP_LAWS = (
    "law_autocracy", "law_neo_absolutism", "law_bakufu",
    "law_technocracy", "law_oligarchy", "law_organic_regulation",
    "law_elder_council", "law_landed_voting", "law_wealth_voting",
    "law_census_voting", "law_universal_suffrage", "law_labour_suffrage",
    "law_anarchy", "law_single_party_state",
)

# 投票权加权: 法律越开明, 文风可越现代 (数值取自游戏 progressiveness 的档位化)
DOP_ADJ = {
    "law_anarchy": 2,
    "law_universal_suffrage": 2,
    "law_labour_suffrage": 2,
    "law_census_voting": 1,
    "law_single_party_state": 1,
    "law_wealth_voting": 0,
    "law_technocracy": 0,
    "law_landed_voting": -1,
    "law_elder_council": -1,
    "law_oligarchy": -1,
    "law_organic_regulation": -1,
    "law_autocracy": -2,
    "law_neo_absolutism": -2,
    "law_bakufu": -2,
}

DOP_NOTES = {
    "law_anarchy": "本刊面向各地自治公社、工坊合作社与街坊联席会的普通成员，报道重心放在基层合议、物资互助与地方自理事务。",
    "law_universal_suffrage": "本刊面向城乡各界普通国民，报道兼顾各阶层生计、公共福利、社会政策与议政问责。",
    "law_labour_suffrage": "本刊面向产业工人、匠户、店员与自耕小农等中下层劳动者，报道紧盯工薪工时、粮煤物价、劳工权益与社区公议。",
    "law_census_voting": "本刊面向纳税市民、教员、账房与中等商贾，报道侧重市政税率、学堂教育、契约法治与公共议事。",
    "law_single_party_state": "本刊面向执政党基层干部、公职人员与动员体制下的各界民众，报道围绕执政纲领落实、计划建设与基层治理实效展开。",
    "law_wealth_voting": "本刊面向殷实商绅、厂主、银行家与大纳税人，报道聚焦关税商约、信贷利息、公司股息及保护实业财产的财政法案。",
    "law_landed_voting": "本刊面向乡绅、庄园主、大田主与地方世族，报道重在田赋农产、地租行情、乡里秩序与地方名望家族的政坛动向。",
    "law_elder_council": "本刊面向部族长老、宗族宿老与德高望重的地方头人，报道着重习俗成例、族产调停、年成收成与长老议事的共识决议。",
    "law_technocracy": "本刊面向工程师、经济幕僚、统计官员与专业技术骨干，报道侧重产业效率、基础设施指标、科技革新与行政统筹方案。",
    "law_oligarchy": "本刊面向把持政经命脉的门阀巨室、大财阀与高官圈层，报道紧盯顶层人事消长、大宗特许经营与权贵集团间的利益分配。",
    "law_organic_regulation": "本刊面向各业行会执事、法团代表、厂东与工会理事，报道聚焦行业定额、劳资调解、职业身份分工与国家统筹下的社会协作。",
    "law_autocracy": "本刊面向君主与最高统治者麾下的臣僚、勋贵及顺民大众，报道以诏令颁行、宫廷军国要务、官吏考成与四方安靖为纲。",
    "law_neo_absolutism": "本刊面向效忠最高权力的近代官僚机构、军官团与受控工商界，报道突出行政整饬、富国强兵工程与自上而下的秩序重塑。",
    "law_bakufu": "本刊面向幕府重臣、各地大名家臣、武士阶层与城下町大商，报道侧重幕藩礼制、军役财政、参勤与封地治理以及町人市况。",
}

# 政体类别 (与 magazine._govt_category 同一口径)
GOVT_BASE_ADJ = {
    "council_republic": 1,
    "parliamentary_republic": 1,
    "presidential_republic": 1,
    "social_monarchy": 0,
    "monarchy": 0,
    "theocracy": -1,
    "chiefdom": -2,
    "other": 0,
}

GOVT_STANCE = {
    "council_republic": "刊名宜带集体与劳动气象。",
    "parliamentary_republic": "刊名宜带宪政与公共气象。",
    "presidential_republic": "刊名宜明朗开阔，带自由与进取气象。",
    "social_monarchy": "刊名宜庄重平和，带王室与改良气象。",
    "monarchy": "刊名宜庄重典雅，带正统与王室气象。",
    "theocracy": "刊名宜肃穆庄严，带信仰与教化气象。",
    "chiefdom": "刊名宜质朴厚重，带土地与社群气象。",
    "other": "",
}


# ---------------------------------------------------------------------------
# 文风文化圈 (sphere) 轴
# ---------------------------------------------------------------------------
# 背景 (2026): 动态文风原先只有「档位」一条轴, 任何国家落到 1~2 档都套用中式
# 邸报体 (伏惟/谨按/本馆/朝廷), 非中华文化圈国家 (如西方专制国、哈萨克汗国)
# 因此写出文言与农历纪年。此处补一条文化圈轴, 只覆盖 1~2 档 (前期) 的语域,
# sinic 完全沿用 MODERNITY_TIERS 原文 (逐字节不变)。
#
#   sinic  中华文化圈: 汉/满/蒙古/藏/苗/彝/朝鲜/日本/越南…
#   west   西方: 欧洲/美洲/大洋洲/殖民定居社会
#   islam  伊斯兰世界: 阿拉伯/波斯/突厥/柏柏尔/萨赫勒穆斯林政权
#   other  其余: 南亚/东南亚/非洲/美洲原住民/太平洋 (中性王廷公报体)
#
# 判定主表 data/country_sphere.json 由 tools/gen_country_sphere.py 从游戏
# common/cultures 的 heritage 生成; 运行时以存档 player_tag 为主信号,
# 宗教与文化中文名兜底。

SPHERE_SINIC = "sinic"
SPHERE_WEST = "west"
SPHERE_ISLAM = "islam"
SPHERE_OTHER = "other"
SPHERES = (SPHERE_SINIC, SPHERE_WEST, SPHERE_ISLAM, SPHERE_OTHER)

SPHERE_NAMES = {
    SPHERE_SINIC: "中华文化圈",
    SPHERE_WEST: "西方",
    SPHERE_ISLAM: "伊斯兰世界",
    SPHERE_OTHER: "其他文化圈",
}

ISLAMIC_RELIGIONS = ("sunni", "shiite", "ibadi")

# 宗教 → 文化圈 (player_tag 不在主表时的兜底; islam 已由前置规则处理)
RELIGION_SPHERE = {
    "confucian": SPHERE_SINIC,
    "mahayana": SPHERE_SINIC,
    "gelugpa": SPHERE_SINIC,
    "shinto": SPHERE_SINIC,
    "catholic": SPHERE_WEST,
    "protestant": SPHERE_WEST,
    "orthodox": SPHERE_WEST,
    "oriental_orthodox": SPHERE_WEST,
    "jewish": SPHERE_WEST,
    "hindu": SPHERE_OTHER,
    "sikh": SPHERE_OTHER,
    "theravada": SPHERE_OTHER,
    "animist": SPHERE_OTHER,
}

# 文化中文名关键词 (仅当主表无此文化时使用; 主要覆盖 mod 新增文化)
_CULTURE_NAME_HINTS = (
    ("汉", SPHERE_SINIC), ("满", SPHERE_SINIC), ("蒙古", SPHERE_SINIC),
    ("藏", SPHERE_SINIC), ("苗", SPHERE_SINIC), ("彝", SPHERE_SINIC),
    ("朝鲜", SPHERE_SINIC), ("大和", SPHERE_SINIC), ("日本", SPHERE_SINIC),
    ("越南", SPHERE_SINIC), ("京族", SPHERE_SINIC),
    ("阿拉伯", SPHERE_ISLAM), ("波斯", SPHERE_ISLAM), ("土耳其", SPHERE_ISLAM),
    ("奥斯曼", SPHERE_ISLAM), ("库尔德", SPHERE_ISLAM), ("鞑靼", SPHERE_ISLAM),
    ("哈萨克", SPHERE_ISLAM), ("吉尔吉斯", SPHERE_ISLAM),
    ("乌兹别克", SPHERE_ISLAM), ("土库曼", SPHERE_ISLAM),
    ("维吾尔", SPHERE_ISLAM), ("柏柏尔", SPHERE_ISLAM), ("索马里", SPHERE_ISLAM),
    ("普什图", SPHERE_ISLAM), ("俾路支", SPHERE_ISLAM),
    ("阿塞拜疆", SPHERE_ISLAM), ("车臣", SPHERE_ISLAM), ("切尔克斯", SPHERE_ISLAM),
    ("法兰西", SPHERE_WEST), ("德意志", SPHERE_WEST), ("英吉利", SPHERE_WEST),
    ("英格兰", SPHERE_WEST), ("苏格兰", SPHERE_WEST), ("爱尔兰", SPHERE_WEST),
    ("西班牙", SPHERE_WEST), ("葡萄牙", SPHERE_WEST), ("意大利", SPHERE_WEST),
    ("荷兰", SPHERE_WEST), ("丹麦", SPHERE_WEST), ("瑞典", SPHERE_WEST),
    ("挪威", SPHERE_WEST), ("芬兰", SPHERE_WEST), ("波兰", SPHERE_WEST),
    ("匈牙利", SPHERE_WEST), ("罗马尼亚", SPHERE_WEST), ("希腊", SPHERE_WEST),
    ("俄罗斯", SPHERE_WEST), ("乌克兰", SPHERE_WEST), ("立陶宛", SPHERE_WEST),
    ("拉脱维亚", SPHERE_WEST), ("爱沙尼亚", SPHERE_WEST), ("美利坚", SPHERE_WEST),
    ("墨西哥", SPHERE_WEST), ("巴西", SPHERE_WEST), ("安的列斯", SPHERE_WEST),
)

_SPHERE_TABLE = None


def load_country_sphere_table():
    """读取 data/country_sphere.json; 缺失时返回空表 (全部走运行时兜底)。"""
    global _SPHERE_TABLE
    if _SPHERE_TABLE is not None:
        return _SPHERE_TABLE
    import json
    import os
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "data", "country_sphere.json")
    try:
        with open(path, encoding="utf-8") as f:
            _SPHERE_TABLE = json.load(f) or {}
    except Exception:
        _SPHERE_TABLE = {}
    return _SPHERE_TABLE


def _culture_names_of(data):
    """存档数据里的文化中文名 (国族文化优先, 再取人口构成前三)。"""
    names = [str(c) for c in (data.get("primary_cultures") or []) if c]
    for c in (data.get("pop_cultures") or [])[:3]:
        if isinstance(c, dict) and c.get("name"):
            names.append(str(c["name"]))
    return names


def style_sphere_from_data(data):
    """解析当前存档的文风文化圈: player_tag 主表 → 国教 → 文化中文名 → other。

    伊斯兰国教优先于主表的 west/other/islam 判定 (巴厘这类印度教主体、
    穆斯林次文化政权因此留在 other), 中华文化圈不受宗教改写。
    """
    data = data or {}
    table = load_country_sphere_table()
    tags = table.get("tags") or {}
    tag = str(data.get("player_tag") or data.get("tag") or "").upper()
    sp = tags.get(tag)
    if sp == SPHERE_SINIC:
        return SPHERE_SINIC
    rel = str(data.get("religion") or "").lower()
    if rel in ISLAMIC_RELIGIONS:
        return SPHERE_ISLAM
    if sp in SPHERES:
        return sp
    cultures = table.get("cultures") or {}
    for name in _culture_names_of(data):
        if cultures.get(name) in SPHERES:
            return cultures[name]
    for name in _culture_names_of(data):
        for hint, sphere in _CULTURE_NAME_HINTS:
            if hint in name:
                return sphere
    return RELIGION_SPHERE.get(rel, SPHERE_OTHER)


# ---------------------------------------------------------------------------
# 极权主义政权 (一党制) 专属现代化文风
# 一党制国家不走文风档位的仿古/自由派基调, 一律使用现代机关报/宣传路线:
# 明快刚健的现代白话, 报道以建设成就与群众动员为主线。
# 极权政体未必是法西斯/法团主义 (还可能是共产主义), 文风按意识形态色彩分流:
#   communist   (苏维埃/委员会/公社类政体键) → 先锋·集体叙事
#   corporatist (长枪党/法西斯/法团类政体键) → 统合·民族复兴叙事
#   generic     (无法归类的其余一党制)        → 中性机关报叙事
# ---------------------------------------------------------------------------

TOTALITARIAN_DOPS = ("law_single_party_state",)


def totalitarian_flavor(data):
    """一党制政权的文风色彩: communist / corporatist / generic。
    主信号 = 存档政体键 (govt_key); 政党模板解析落地后可按唯一合法党模板作辅信号。"""
    gk = str(data.get("govt_key") or "").lower()
    if any(k in gk for k in ("soviet", "council", "commune", "cybernetic",
                             "anarchist")):
        return "communist"
    if any(k in gk for k in ("falangist", "fascist", "corporate",
                             "volksgemeinschaft", "folkhemmet", "technate")):
        return "corporatist"
    return "generic"


TOTALITARIAN_STYLES = {
    "communist": {
        "name": "人民之声报（先锋·现代）",
        "stance": "刊名与行文宜带先锋与集体气象，使用现代白话。",
        "voice": (
            "执笔人为面向全体劳动者的现代机关报编辑，全篇使用明快有力的现代白话，"
            "报道以工业建设、工厂车间、公社生活与群众动员为核心主线，"
            "擅长用具体班组、产量指标与工人事迹展现生产热潮与基层风貌。"
            "社论与消息旗帜鲜明、节奏铿锵，号召力强，行文接地气而有条理。"
            "纪年一律用公历，日期与年份依本期公历所记书写。{ERA}{VOTE}"
            "使用简体中文与 Markdown。行文中以「本报」指代本报刊名。"
        ),
        "masthead": (
            "【报名】报头以【都城】名或国名结合劳工与先锋机关报常见后缀自然拟定，"
            "体例如《某地日报》《某地先锋报》《某地人民报》《某地工人报》，"
            "如都城墨西哥城可作《墨西哥城人民报》。名号刚健响亮，"
            "彰显劳动者当家作主与集体建设的精神气象。"
            "若未记都城名，则退而用国名拟定，如《墨西哥人民报》。"
        ),
        "econ_guide": (
            "经济栏由国家计划与统计公报起笔，先亮出本年国民生产总值（以{CURRENCY}计）、"
            "财政收支与工业产销总势，再以具体班组、厂矿产量与职工生活水平印证集体建设实效，语言明快有力。"
        ),
        "ads_guide": (
            "广告栏采用简明质朴的机关报公共通告体，围绕本期素材所涉生产器物、技术革新或公共服务拟稿，"
            "突出实用效能、推广办法与供应处所，端正利落。"
        ),
        "mag_voice": (
            "配套机关月刊面向广大劳动者、车间骨干与公社社员，"
            "以深入浅出的现代白话统领政论、生产纪实与文化副刊。"
            "刊物围绕重工业攻坚、公社协作制度、技术革新经验与工农教育展开长篇特写，"
            "既有理论阐发，亦充满机器轰鸣与基层日常的鲜活细节。"
            "纪年一律用公历，日期与年份依本期公历所记书写。"
        ),
    },
    "corporatist": {
        "name": "国家建设报（统合·现代）",
        "stance": "刊名与行文宜带统合与动员气象，使用现代白话。",
        "voice": (
            "执笔人为面向全体国民的现代机关报编辑，全篇采用明快有力、刚毅笃实的现代白话，"
            "报道紧扣工业化进程、国家秩序、行业协作与民族振兴，"
            "突出重大基建、国防工业、劳资统筹与社会纪律。"
            "行文气势沉雄、句式整饬，善于将具体统计成效汇入国家整体崛起的叙事脉络。"
            "纪年一律用公历，日期与年份依本期公历所记书写。{ERA}{VOTE}"
            "使用简体中文与 Markdown。行文中以「本报」指代本报刊名。"
        ),
        "masthead": (
            "【报名】报头以【都城】名或国名搭配国家建设与统合色彩的现代报刊称谓自然拟定，"
            "体例如《某地日报》《某地建设报》《某地先锋报》《某地统合报》，"
            "如都城墨西哥城可作《墨西哥城建设报》。名号雄浑凝重，"
            "传达凝聚国力、协力振兴的机关报威望。"
            "若未记都城名，则退而用国名拟定，如《墨西哥建设报》"
            "。"
        ),
        "econ_guide": (
            "经济栏由国家统计与行业统筹公报起笔，先报明国民生产总值（以{CURRENCY}计）、"
            "国库收支与重点实业产能，再展开行业协作、基建进度与市场供销，气势沉雄务实。"
        ),
        "ads_guide": (
            "广告栏采用整饬端方的机关报商业与公共通告体，围绕本期素材所涉工业器物、工艺技术或实业服务拟稿，"
            "写清机构名号、效用规格与洽办方式，简洁有力。"
        ),
        "mag_voice": (
            "配套机关月刊面向各界国民、行业代表与青年骨干，以庄重有力的政论与深度调研为主干。"
            "刊物聚焦国家工业布局、国防与交通动脉、行业同业协作及国民精神塑造，"
            "文风严整务实，论据扎实，突出整体秩序与长远建树。"
            "纪年一律用公历，日期与年份依本期公历所记书写。"
        ),
    },
    "generic": {
        "name": "国家建设报（现代）",
        "stance": "刊名与行文宜带国家动员气象，使用现代白话。",
        "voice": (
            "执笔人为面向全体国民的现代党政机关报编辑，全篇使用明快有力、端正规范的现代白话，"
            "报道围绕国家建设、行政实效、经济规划与社会动员展开，"
            "重点呈现中央政令落地、各地工程进展与民生福祉改善。"
            "行文结构清晰、口径统一，兼顾权威传达与基层实况。"
            "纪年一律用公历，日期与年份依本期公历所记书写。{ERA}{VOTE}"
            "使用简体中文与 Markdown。行文中以「本报」指代本报刊名。"
        ),
        "masthead": (
            "【报名】报头以【都城】名或国名结合通用现代机关报称谓自然拟定，"
            "体例如《某地日报》《某地建设报》《某地公报》《某地先锋报》，"
            "如都城墨西哥城可作《墨西哥城日报》。名号端庄大气，"
            "体现统筹国政、面向全国的机关报定位。"
            "若未记都城名，则退而用国名拟定，如《墨西哥日报》。"
        ),
        "econ_guide": (
            "经济栏由官方统计公报起笔，先交代国民生产总值（以{CURRENCY}计）、"
            "财政收支与主要行业走势，再连缀重点工程、物价行情与民生改善，条理分明、口径一致。"
        ),
        "ads_guide": (
            "广告栏采用规范平实的机关报通告启事体，围绕本期素材所涉器物、工艺或公共服务拟稿，"
            "写明发布单位、功用要点与办理或取购方式，清晰庄重。"
        ),
        "mag_voice": (
            "配套机关月刊定位为政经综合刊物，面向各级公职人员与广大国民，"
            "以务实平实的现代白话撰写专题报告与时政评论。"
            "刊物重在总结国家治理实效、重点工程进度、地方行政经验与社会民生变迁，"
            "叙事周详、理路明晰。纪年一律用公历，日期与年份依本期公历所记书写。"
        ),
    },
}


# 治理原则法律 -> 政体类别 (最可靠口径: 存档现行治理法)
GOVT_LAW_TO_CAT = {
    "law_chiefdom": "chiefdom",
    "law_monarchy": "monarchy",
    "law_social_monarchy": "social_monarchy",
    "law_presidential_republic": "presidential_republic",
    "law_parliamentary_republic": "parliamentary_republic",
    "law_theocracy": "theocracy",
    "law_council_republic": "council_republic",
    "law_corporate_state": "other",
    "law_colonial_administration": "other",
}

GOVT_LAWS = tuple(GOVT_LAW_TO_CAT)


def govt_category(data):
    """政体类别: 按存档现行治理法 (govt_law) 归类。"""
    law = data.get("govt_law")
    if law in GOVT_LAW_TO_CAT:
        return GOVT_LAW_TO_CAT[law]
    return "other"


def dop_law(data):
    """当前 Distribution of Power 法律 key; 缺省返回 None。"""
    return data.get("dop_law") or None


def modernity_score(tech_keys):
    """Rationalism 政治分支已解锁科技的时代加权分。"""
    keys = set(tech_keys or [])
    return sum(w for k, w in RATIONALISM_BRANCH.items() if k in keys)


def build_era_profile(tech_keys, tier):
    """由已解锁分支科技生成「时代氛围」语境句, 注入 voice (去游戏「解锁」腔)。"""
    unlocked = [BRANCH_TECH_ZH[k] for k in RATIONALISM_BRANCH
                if k in set(tech_keys or [])]
    label = ERA_LABELS.get(tier, "变革时代")
    if not unlocked:
        return f"传统礼俗仍深植民间，社会尚处{label}。"
    if len(unlocked) <= 3:
        return f"{'、'.join(unlocked)}等观念初兴于世，社会正值{label}。"
    return f"{'、'.join(unlocked[:4])}等思潮渐成气象，社会已步入{label}。"


def resolve_tier(score, cat, dop):
    """基础档位 + 政体/投票权修正 + 硬性封顶。

    修正规则:
      - 进步政体(各共和国)+1, 神权-1, 酋邦-2;
      - 投票权法律按开明度 ±2~-2;
      - 酋邦封顶 3; 神权在保守投票权下封顶 3、其余封顶 4;
      - 君主/社会君主在专制投票权下封顶 3。
    """
    adj = GOVT_BASE_ADJ.get(cat, 0) + DOP_ADJ.get(dop, 0)
    tier = _tier_from_score(score) + adj
    tier = max(1, min(5, tier))
    if cat == "chiefdom":
        tier = min(tier, 3)
    if cat == "theocracy":
        cap = 3 if DOP_ADJ.get(dop, 0) < 0 else 4
        tier = min(tier, cap)
    if cat in ("monarchy", "social_monarchy") and DOP_ADJ.get(dop, 0) <= -2:
        tier = min(tier, 3)
    return tier


# ---------------------------------------------------------------------------
# 新系统: 五档报纸风格模板
# 模板占位符: {GOVT_STANCE} {VOTE} {ERA} 在 resolve_newspaper_style 中填充。
# ---------------------------------------------------------------------------

_MASTHEAD_BASE = (
    "【都城】优先取用城邑专名（如「巴黎」「京都」；"
    "若所记为州省名如「法兰西岛」，可径用该国广为人知的都城名入报）。"
    "报名须与国名或都城相合。"
)

MODERNITY_TIERS = {
    1: {
        "name": "邸报（守成·传统时代）",
        "masthead": (
            "【报名】报头以【都城】名或国号缀以传统官书报刊旧称自然拟定，"
            "体例如《XX邸报》《XX官报》《XX政闻录》《XX公报》，如都城罗马可作《罗马邸报》、"
            "都城巴黎可作《巴黎政闻录》；可再结合【政体】微调（如《巴黎宫廷公报》），"
            "并随时代变迁而调整。名号力求古朴端庄，契合旧日朝报抄发政令、传布京省邸抄之气象。"
            "{GOVT_STANCE}" + _MASTHEAD_BASE +
            "若未记都城名，则退而用国名拟定，如《法兰西官报》《日本邸报》。"
        ),
        "voice": (
            "执笔人为京师旧式官报馆录事主笔，行文以浅近文言为主，间参半文半白，"
            "注重朝章礼制与官爵仪节。纪事端肃有度，铺陈政令、疆臣奏议与地方祥瑞灾异"
            "皆按旧式官书体例行文。凡大额钱粮、丁口与军备数字，一律以汉字书写。"
            "{ERA}{VOTE}使用简体中文与 Markdown。行文中以「本馆」指代本报刊名。"
        ),
        "econ_guide": (
            "经济栏开篇由度支公报起笔，如「据度支公报，本岁国用出入以四千六百余万{CURRENCY}计」"
            "或「按近日岁计公报，本年赋税银粮……」。其后依序叙及国库岁入岁出、赋税关榷、"
            "农桑工商产销与各地市面银钱比价，大额钱粮与丁口以汉字记述，百分比与小数采用阿拉伯数字。"
        ),
        "ads_guide": (
            "末栏采用简短文言告白体，围绕本期素材所涉器物、工艺或铺面行当拟稿，"
            "讲明招牌字号、货色来历与坊巷坐落，落款具明东家或掌柜名号。"
        ),
        "number_format": "chinese",
        "number_guide": (
            "大数一律用汉字数字，按资料所记量级书写（如「四千六百零八万」），"
            "百分比等现代度量可用阿拉伯数字（如 69.45%）。"
        ),
        "section_titles": {
            "headline": "头版",
            "war": "军务专报",
            "diplo": "邦交纪要",
            "econ": "度支要闻",
            "politics": "朝政动态",
            "society": "风俗与教化",
            "epidemic": "疫情邸报",
            "family": "乡里访谈",
            "peer": "富室纪闻",
            "unemployed": "流民情形",
            "comment": "本馆评说",
            "ads": "告白与告示",
        },
    },
    2: {
        "name": "公报（改良·启蒙与改良时代）",
        "masthead": (
            "【报名】报头以【都城】名或国名搭配近代初兴之报刊名目自然定名，"
            "体例如《XX公报》《XX时报》《XX回声报》《XX新闻》，如都城罗马可作《罗马公报》、"
            "都城巴黎可作《巴黎回声报》；可再结合【政体】微调（如《巴黎共和公报》），"
            "并随时代变迁而调整。命名兼取通达雅驯之意，体现开风气、传时务之办报宗旨。"
            "{GOVT_STANCE}" + _MASTHEAD_BASE +
            "若未记都城名，则退而用国名拟定，如《法兰西新闻》《日本新闻》。"
        ),
        "voice": (
            "执笔人为清末民初启蒙报馆主笔，行文采用半文半白之报章体，"
            "以通畅白话为骨，兼蓄文言之凝练节奏。兼顾朝野新政、通商口岸商情与地方风俗变迁，"
            "笔端既有见闻纪实，亦含维新识见。凡较大金额、人口与产值数字，均以汉字书就，"
            "便于士绅与市井读者一目了然。{ERA}{VOTE}使用简体中文与 Markdown。"
            "行文中以「本报」指代本报刊名。"
        ),
        "econ_guide": (
            "经济栏开篇由财政公报或商埠市情起笔，如「据近日财政公报，我国国民生产总值为四千六百余万{CURRENCY}」"
            "或「财政部门日前披露本年岁计……」。接续述明国库收支、关税商货、实业产销及米麦布匹行市，"
            "大数以汉字书之，行文简明有据。"
        ),
        "ads_guide": (
            "广告栏采用半文半白告白体式，围绕本期素材所涉器物、工艺或商号服务拟稿，"
            "列明招牌章程、货品功用、价目与代售处所，务求商民阅之即明。"
        ),
        "number_format": "chinese",
        "number_guide": (
            "大数一律用汉字数字，按资料所记量级书写（如「四千六百零八万」），"
            "百分比等现代度量可用阿拉伯数字（如69.45%）。"
        ),
        "section_titles": {
            "headline": "头版",
            "war": "战事专电",
            "diplo": "外交风云",
            "econ": "经济要闻",
            "politics": "政界动态",
            "society": "民族宗教与社会",
            "epidemic": "疫情专电",
            "family": "民生访谈",
            "peer": "邻里富户",
            "unemployed": "失业民生",
            "comment": "本报评论",
            "ads": "广告与启示",
        },
    },
    3: {
        "name": "日报（现代·现代大众时代）",
        "masthead": (
            "【报名】报头以【都城】名或国名结合现代通行的日报称谓自然拟定，"
            "体例如《某地日报》《某地早报》《某地晨报》《某地时报》，如都城巴黎可作《巴黎日报》、"
            "都城京都可作《京都早报》；可再结合【政体】微调（如《巴黎共和日报》），"
            "并随时代变迁而调整。名号响亮端正，具有每日清晨送达千家万户的大众报刊风貌。"
            "{GOVT_STANCE}" + _MASTHEAD_BASE +
            "若未记都城名，则退而用国名拟定，如《法兰西日报》《日本日报》。"
        ),
        "voice": (
            "执笔人为二十世纪大众化现代日报资深编辑，全篇使用规范流畅的现代白话，"
            "语调庄重平实，照顾寻常市民的阅读习惯。按要闻、经济、社会与民生次序编排消息，"
            "先交代核心事实，再补充背景与现场细节。文中纪年、计量与账目清晰明了，"
            "让读者一眼看清国事大局与柴米油盐。{ERA}{VOTE}使用简体中文与 Markdown。"
            "行文中以「本报」指代本报刊名。"
        ),
        "econ_guide": (
            "经济栏开篇由国家统计局年度公报或季度统计数字起笔，"
            "直接报出国民生产总值（如430,521,263{CURRENCY}）、财政收支与物价总势。"
            "随后衔接工业产出、农作收成、工薪变动与市场供销，用贴近百姓生活的市井物价印证宏观走势。"
        ),
        "ads_guide": (
            "广告栏采用简明晓畅的现代白话启事体，围绕本期素材所涉器物、工艺或商号服务拟稿，"
            "写实标明商号名称、商品规格、售卖价目、营业时间与街巷门牌。"
        ),
        "number_format": "arabic",
        "number_guide": (
            "一律采用阿拉伯数字，按资料所记量级与分节单位书写并保留千分位分隔符（如2亿9,804万{CURRENCY}、196万人、69.45%）。"
        ),
        "section_titles": {
            "headline": "今日要闻",
            "war": "军事报道",
            "diplo": "国际要闻",
            "econ": "经济建设",
            "politics": "时政要闻",
            "society": "社会新闻",
            "epidemic": "疫情报道",
            "family": "人民生活",
            "peer": "先富观察",
            "unemployed": "就业民生",
            "comment": "社论",
            "ads": "广告启事",
        },
    },
    4: {
        "name": "电讯报（进步·进步变革时代）",
        "masthead": (
            "【报名】报头以【都城】名或国名缀以现代电讯与新闻大报体例自然起名，"
            "体例如《XX电讯》《XX新闻报》《XX评论报》《XX纪事报》，如都城巴黎可作《巴黎电讯》、"
            "都城京都可作《京都新闻报》；可再结合【政体】微调（如《巴黎共和电讯》），"
            "并随时代变迁而调整。名号简捷凝练，彰显迅捷采编、深度调查与独立评论的现代报业格调。"
            "{GOVT_STANCE}" + _MASTHEAD_BASE +
            "若未记都城名，则退而用国名拟定，如《法兰西电讯》《日本新闻报》。"
        ),
        "voice": (
            "执笔人为现代通讯社与调查评论大报的资深采编，全篇以干练精准的现代白话成文。"
            "消息导语开门见山讲清时间、地点、主体与核心动态，段落紧凑利落，"
            "以实证数字、现场见闻与政策条文支撑报道。评论与专题重视公共政策剖析与利益格局梳理，"
            "立论沉着，言之有物。{ERA}{VOTE}使用简体中文与 Markdown。"
            "行文中以「本社」指代本通讯社。"
        ),
        "econ_guide": (
            "经济栏开篇由国家统计局最新公报与市场观察起笔，点明本年度国民经济总规模（以{CURRENCY}计）、"
            "增长幅度与核心行业景气度。继而结合财政预算、信贷利率、外贸出入与资本市场动向展开条分缕析，"
            "兼顾政策意图与企业界反馈。"
        ),
        "ads_guide": (
            "广告栏采用条理明快的现代分类广告体，围绕本期素材所涉器物、工艺或商号服务拟稿，"
            "讲求条理与信用，写清机构资质、业务范围、货色规格及联络地址。"
        ),
        "number_format": "arabic",
        "number_guide": (
            "一律采用阿拉伯数字，按资料所记量级与分节单位书写并保留千分位分隔符（如2亿9,804万{CURRENCY}、196万人、69.45%）。"
        ),
        "section_titles": {
            "headline": "要闻",
            "war": "军事新闻",
            "diplo": "国际新闻",
            "econ": "经济新闻",
            "politics": "时政新闻",
            "society": "社会新闻",
            "epidemic": "疫情新闻",
            "family": "民生一线",
            "peer": "富户见闻",
            "unemployed": "就业观察",
            "comment": "本社时评",
            "ads": "分类广告",
        },
    },
    5: {
        "name": "思潮周刊（先锋·先锋思潮时代）",
        "masthead": (
            "【报名】报头以【都城】名或国名配以思想评论周刊常见后缀自然拟定，"
            "体例如《XX思潮》《XX周刊》《XX评论》《XX论坛》，如都城巴黎可作《巴黎思潮》、"
            "都城京都可作《京都评论周刊》；可再结合【政体】微调（如《巴黎共和评论》），"
            "并随时代变迁而调整。名号清朗隽永，契合知识界纵论时政、评析社会与交流学理的刊物气质。"
            "{GOVT_STANCE}" + _MASTHEAD_BASE +
            "若未记都城名，则退而用国名拟定，如《法兰西思潮》《日本评论》。"
        ),
        "voice": (
            "执笔人为面向知识界与公共读者的思想评论周刊主笔，语言兼具思辨锐度与副刊散文的节制雅致。"
            "报道与评论善于以具体个案对照制度结构，从法令变迁、劳资关系、都市风气或教育思潮中提炼公共议题。"
            "行文从容绵密，注重史识、逻辑推演与人文观察，留给读者掩卷深思的余韵。"
            "{ERA}{VOTE}使用简体中文与 Markdown。行文中以「本刊」指代本刊名。"
        ),
        "econ_guide": (
            "经济栏开篇由宏观统计指标与经济结构分析起笔，先总览国民生产总值（以{CURRENCY}计）、"
            "产业构成及分配格局，再切入具体行业与阶层处境。"
            "行文兼顾长期趋势与当下症结，以工厂、港口或市镇实录映照宏大账目背后的社会肌理。"
        ),
        "ads_guide": (
            "广告栏采用雅洁克制的文化副刊启事体，围绕本期素材所涉器物、工艺或公共服务拟稿，"
            "带书卷气息与都市品位，标明主办或商号名目、功用亮点与洽购订阅办法。"
        ),
        "number_format": "arabic",
        "number_guide": (
            "一律采用阿拉伯数字，按资料所记量级与分节单位书写并保留千分位分隔符（如2亿9,804万{CURRENCY}、196万人、69.45%）。"
        ),
        "section_titles": {
            "headline": "本期焦点",
            "war": "战争观察",
            "diplo": "世界大势",
            "econ": "经济纵深",
            "politics": "政论",
            "society": "思潮与社会",
            "epidemic": "疫情观察",
            "family": "凡人列传",
            "peer": "资本观察",
            "unemployed": "失业问题研究",
            "comment": "主编评论",
            "ads": "文化启事",
        },
    },
}


# 「股市动态」板块标题: 旧系统 4 档 + 新系统 5 档各补缺省标题
_STOCK_SECTION_TITLES = {
    1: "市价行情",
    2: "股市动态",
    3: "股市动态",
    4: "财经行情",
    5: "市况观察",
}
# 「疫情专电」板块标题: 同上, 缺省兜底 (疫情年才出现)
_EPIDEMIC_SECTION_TITLES = {
    1: "疫情专电",
    2: "疫情报道",
    3: "疫情新闻",
    4: "疫情专讯",
    5: "疫情观察",
}
# 「读者来信」板块标题: 旧系统 4 档 + 新系统 5 档各补缺省标题
_LETTERS_SECTION_TITLES = {
    1: "来函照登",
    2: "读者来信",
    3: "读者投书",
    4: "读者来函",
    5: "读者来信与争鸣",
}
for _styles in (NEWSPAPER_STYLES, MODERNITY_TIERS):
    for _k, _s in _styles.items():
        _st = _s.setdefault("section_titles", {})
        _st.setdefault("stock", _STOCK_SECTION_TITLES.get(_k, "股市动态"))
        _st.setdefault("epidemic", _EPIDEMIC_SECTION_TITLES.get(_k, "疫情专电"))
        _st.setdefault("letters", _LETTERS_SECTION_TITLES.get(_k, "读者来信"))


# ---------------------------------------------------------------------------
# 非中华文化圈: 1~2 档语域覆盖 (前期文风)
# 合并规则见 _apply_sphere_override: 基础档位模板 → 覆盖层 → 变量替换。
# 覆盖层字段与 MODERNITY_TIERS 同构; voice_extra 追加到基础 voice 之后。
# 所有非 sinic 文化圈统一追加公历纪年规则 (_SPHERE_CALENDAR), 与 voice 去重。
# ---------------------------------------------------------------------------

_SPHERE_CALENDAR = (
    "纪年一律用公历，日期与年份依本期公历所记书写。"
)
_CALENDAR_MARK = "纪年一律用公历"

# ---------------------------------------------------------------------------
# 东亚文化圈保守阶段干支计算器 (2026-12):
# 替代模型靠记忆猜测年号 (如道光XX年/明治XX年) 的不可靠写法。
# 仅对中华文化圈 (SPHERE_SINIC) 且处于保守档 (tier <= 2 且非极权一党制) 生效;
# 社会与法律进步至 3~5 档或极权制后, 以及所有非东亚文化圈, 统一保持西历(公历)。
# ---------------------------------------------------------------------------
_HEAVENLY_STEMS = "甲乙丙丁戊己庚辛壬癸"
_EARTHLY_BRANCHES = "子丑寅卯辰巳午未申酉戌亥"
_GANZHI_MARK = "纪年以干支"


def year_to_ganzhi(year):
    """公历年份 → 六十甲子干支 (如 1836→'丙申', 1840→'庚子', 1894→'甲午', 1911→'辛亥')。
    无法解析为整数时返回空串。"""
    try:
        y = int(year)
    except (TypeError, ValueError):
        return ""
    return _HEAVENLY_STEMS[(y - 4) % 10] + _EARTHLY_BRANCHES[(y - 4) % 12]


def use_ganzhi_calendar(data, st=None):
    """判定是否启用干支纪年: 东亚文化圈 (sinic) + 保守档 (1~2 档) + 非极权一党制。"""
    data = data or {}
    if isinstance(st, dict) and st.get("sphere") is not None and st.get("tier") is not None:
        sphere = st.get("sphere")
        tier = st.get("tier")
        dop = st.get("dop_law") if "dop_law" in st else dop_law(data)
    else:
        sphere = style_sphere_from_data(data)
        dop = dop_law(data)
        tier = style_tier_from_data(data)
    if sphere != SPHERE_SINIC:
        return False
    if dop in TOTALITARIAN_DOPS:
        return False
    return isinstance(tier, (int, float)) and tier <= 2


def ganzhi_calendar_rule(year=None):
    """东亚保守档正向干支纪年指引 (全正向表述, 无禁令词)。"""
    gz = year_to_ganzhi(year)
    if gz:
        return (
            f"纪年以干支「{gz}年」书写，可并注西历{int(year)}年，"
            "日期依本期所记书写。"
        )
    return "纪年以干支岁次书写，可并注西历年份，日期依本期所记书写。"

_ARABIC_NUMBER_GUIDE = (
    "一律采用阿拉伯数字，按资料所记量级与分节单位书写并保留千分位分隔符"
    "（如2亿9,804万{CURRENCY}、196万人、8.65%）。"
)

# 政体称谓句: 共和政体用总统/内阁/法令, 君主政体用君主/王室/敕令,
# 由 {SPHERE_TITLES} 占位符注入 (共和国的称谓因此与君主国区分)。
_REPUBLIC_CATS = ("council_republic", "parliamentary_republic",
                  "presidential_republic")

_SPHERE_TITLES = {
    SPHERE_WEST: {
        "monarchy": ("称君主为「陛下」、称王室为「宫廷」，"
                     "政令称「敕令」「公告」「通令」，"),
        "republic": ("称政府为「内阁」「各部」，"
                     "政令称「法令」「公告」「通令」，"),
    },
    SPHERE_ISLAM: {
        "monarchy": ("称君主为「苏丹」「沙阿」「汗」「埃米尔」，并以敬辞，"
                     "称王室为「王廷」「宫廷」，"
                     "政令称「敕令」「上谕」「御前会议决议」，"),
        "republic": ("称政府为「内阁」「各部」，"
                     "政令称「法令」「公告」「御前会议决议」，"),
    },
    SPHERE_OTHER: {
        "monarchy": ("依资料所记头衔称呼君主与首领（如国王、女王、苏丹、酋长、可汗、长老等），并以敬辞，"
                     "政令称「敕令」「公告」「议事会决议」，"),
        "republic": ("称政府为「内阁」「各部」，"
                     "政令称「法令」「公告」「议事会决议」，"),
    },
}


def _sphere_titles(sphere, cat):
    """政体称谓句: 共和政体 → 总统/内阁/法令, 其余 → 君主/王室/敕令。"""
    table = _SPHERE_TITLES.get(sphere) or {}
    key = "republic" if cat in _REPUBLIC_CATS else "monarchy"
    return table.get(key, "")

# 西方: 1 档旧制度官报体 / 2 档党派大报体 / 3 档现代大报(只换机构称谓与纪年)
_WEST_TIERS = {
    1: {
        "name": "官报（守成·旧制度）",
        "masthead": (
            "【报名】报头以该国【都城】名或国名结合欧洲旧制度官方报刊后缀自然拟定，"
            "体例如《维也纳官报》《柏林公报》《XX纪事报》；可再结合【政体】微调（如《维也纳王国公报》），"
            "并随时代变迁而调整。名号端方肃穆，体现经由特许发布法令与政事公告的权威气度。"
            "{GOVT_STANCE}" + _MASTHEAD_BASE +
            "若未记都城名，则退而用国名拟定，如《普鲁士官报》《俄罗斯公报》。"
        ),
        "voice": (
            "执笔人为旧制度时期官方公报馆编辑，全篇使用庄重拘谨的近代译介书面语，"
            "文中议会机构称议院或两院，财经部门称国库或财政部，{SPHERE_TITLES}"
            "官方公告、行政政令、外交照会与军政人事均依欧洲旧式官报体例叙写。"
            "消息归属在板块首段点明一次（以「据」引出本期所述机构名），其后各段直接叙写事实、数字与人情；"
            "笔调沉稳节制，注重礼仪秩序与公文准确性。"
            "纪年一律用公历，日期与年份依本期公历所记书写。"
            "{ERA}{VOTE}使用简体中文与 Markdown。行文中以「本报」指代本报刊名。"
        ),
        "econ_guide": (
            "经济栏首句以「据{SOURCE}，我国国民生产总值为……」起笔，金额一律标明{CURRENCY}。"
            "随后依次陈述国库岁入与开支、关税税则、谷物与工业品行情及各大港埠商贸动向，行文严谨克制。"
        ),
        "source_cap": True,
        "source_fallback": "财政部与官方统计公报",
        "ads_guide": (
            "广告栏采用典雅的欧式公告口吻，围绕本期素材所涉器物、工艺或特许商号拟稿，"
            "具明日期、街区门牌、货色细则与承办人姓氏。"
        ),
        "number_format": "arabic",
        "number_guide": _ARABIC_NUMBER_GUIDE,
        "section_titles": {
            "headline": "头版公告",
            "war": "战事公报",
            "diplo": "外交通报",
            "econ": "财政与商务",
            "politics": "宫廷与内阁",
            "society": "教会与社会",
            "epidemic": "疫病通报",
            "family": "本报访问",
            "peer": "富室访问",
            "unemployed": "失业调查",
            "comment": "本报评论",
            "ads": "公告与广告",
            "stock": "行情公报",
        },
    },
    2: {
        "name": "时报（改良·党派与公共舆论）",
        "masthead": (
            "【报名】报头以该国【都城】名或国名搭配十九世纪欧美大报常见后缀自然拟定，"
            "体例如《伦敦时报》《巴黎纪事报》《XX邮报》《XX每日新闻》；"
            "可再结合【政体】微调（如《巴黎共和时报》），并随时代变迁而调整。"
            "名号大气稳重，彰显公共舆论重镇与跨城通邮报业气象。"
            "{GOVT_STANCE}" + _MASTHEAD_BASE +
            "若未记都城名，则退而用国名拟定，如《普鲁士时报》《俄罗斯纪事报》。"
        ),
        "voice": (
            "执笔人为十九世纪欧美公共舆论大报主笔，文风以舒展缜密的长句书面语见长，"
            "擅长在政局评述、驻外特派员通讯与锋利社论之间切换自如，"
            "财经机构称国库或财政部。"
            "报道兼顾朝野动向、工商业利益与市民公共关切，行文逻辑严密、辞锋老练。"
            "纪年一律用公历，日期与年份依本期公历所记书写。"
            "{ERA}{VOTE}使用简体中文与 Markdown。行文中以「本报」指代本报刊名。"
        ),
        "econ_guide": (
            "经济栏由财政部预算报告或海关贸易公报起笔，"
            "点明国民生产总值（以{CURRENCY}计）、国债走势与核心产业产出。"
            "继而剖析税制争论、工商投资、商贸货运与劳工薪资，兼具市场实况与政策评议。"
        ),
        "ads_guide": (
            "广告栏采用干练得体的欧美报业商业启事体，围绕本期素材所涉器物、工艺或商号服务拟稿，"
            "写清公司商号、经营条款、联络地址与价目标准。"
        ),
        "number_format": "arabic",
        "number_guide": _ARABIC_NUMBER_GUIDE,
        "section_titles": {
            "headline": "头版要闻",
            "war": "战地通讯",
            "diplo": "国外消息",
            "econ": "商务与金融",
            "politics": "议会与内阁",
            "society": "社会新闻",
            "epidemic": "疫病通报",
            "family": "本报专访",
            "peer": "富室访问",
            "unemployed": "失业调查",
            "comment": "社论",
            "ads": "广告",
            "stock": "行情",
        },
    },
    3: {
        "econ_guide": (
            "经济栏首句以「据官方统计公报，我国国民生产总值为……」"
            "引出本期国民生产总值，如「据官方统计公报，"
            "我国国民生产总值为430,521,263{CURRENCY}」；人口、生活水平、识字率等"
            "其余指标以官方书面语展开。"
        ),
        "voice_extra": _SPHERE_CALENDAR,
    },
}

# 伊斯兰世界: 1 档王廷公报体 / 2 档改良立宪报刊 / 3 档只换机构称谓与纪年
_ISLAM_TIERS = {
    1: {
        "name": "王廷公报（守成·传统秩序）",
        "masthead": (
            "【报名】报头以该国【都城】名或国名缀以伊斯兰世界传统官报体例自然起名，"
            "体例如《伊斯坦布尔公报》《德黑兰王廷公报》《布哈拉官报》；"
            "可再结合【政体】微调（如《伊斯坦布尔苏丹公报》），并随时代变迁而调整。"
            "名号威仪端重，契合王廷昭告政令与通传四境的公报格局。"
            "{GOVT_STANCE}" + _MASTHEAD_BASE +
            "若未记都城名，则退而用国名拟定，如《奥斯曼公报》《波斯官报》。"
        ),
        "voice": (
            "执笔人为伊斯兰世界传统王廷公报馆主笔，全篇采用庄重典雅的书面汉语。"
            "{SPHERE_TITLES}文中核心官署依本地传统称迪万、维齐尔或各部，"
            "宗教与司法事务称教法、乌理玛或教团，悉心呈现王廷政令、各省政务与商路秩序。"
            "消息归属在板块首段点明一次（以「据」引出本期所述机构名），其后各段直接叙写事实、数字与人情；"
            "行文仪度雍容，叙事详明。纪年一律用公历，日期与年份依本期公历所记书写。"
            "{ERA}{VOTE}使用简体中文与 Markdown。行文中以「本报」指代本报刊名。"
        ),
        "econ_guide": (
            "经济栏首句以「据{SOURCE}，我国国民生产总值为……」起笔，金额一律标明{CURRENCY}。"
            "其后条陈财政部或国库收支、海陆商道关税、大巴扎丝毯香料与农牧产销，数字清楚，叙述沉稳。"
        ),
        "source_cap": True,
        "source_fallback": "国库与迪万呈报",
        "ads_guide": (
            "广告栏采用庄重实用的市集告白口吻，围绕本期素材所涉器物、工艺或商行服务拟稿，"
            "写明商号东家、市集方位、货品成色与交易时辰。"
        ),
        "number_format": "arabic",
        "number_guide": _ARABIC_NUMBER_GUIDE,
        "section_titles": {
            "headline": "头版公告",
            "war": "战事公报",
            "diplo": "邦交通报",
            "econ": "国库与市集",
            "politics": "王廷与迪万",
            "society": "教团与社会",
            "epidemic": "疫病通报",
            "family": "本报访问",
            "peer": "富室访问",
            "unemployed": "失业调查",
            "comment": "本报评论",
            "ads": "公告与告白",
            "stock": "行情公报",
        },
    },
    2: {
        "name": "公报（改良·立宪与报刊）",
        "masthead": (
            "【报名】报头以该国【都城】名或国名结合十九世纪改良立宪报刊体例自然拟定，"
            "体例如《伊斯坦布尔时报》《德黑兰新闻》《XX立宪公报》；"
            "可再结合【政体】微调（如《伊斯坦布尔立宪公报》），并随时代变迁而调整。"
            "名号兼顾古雅与新意，呈现近代立宪与公共议政的时代风气。"
            "{GOVT_STANCE}" + _MASTHEAD_BASE +
            "若未记都城名，则退而用国名拟定，如《奥斯曼时报》《波斯新闻》。"
        ),
        "voice": (
            "执笔人为十九世纪伊斯兰世界改良报刊编辑，文风兼采古典辞令的庄重气度与近代报章的明晰术语，"
            "涉政处如实沿用本国迪万、维齐尔、各部及既定政体称谓，宗教议题称教法与乌理玛。"
            "报道紧扣制度改良、工商实业与时务新变，既重事实交代，亦展露士人忧思与革新热忱。"
            "纪年一律用公历，日期与年份依本期公历所记书写。"
            "{ERA}{VOTE}使用简体中文与 Markdown。行文中以「本报」指代本报刊名。"
        ),
        "econ_guide": (
            "经济栏由财政部岁计公报、海关税则统计或商会市情报告起笔，"
            "交代国民生产总值（以{CURRENCY}计）、国库收支与主要进出口货流。"
            "随后评述实业兴办、商埠贸易与都市物价民生，语言平实晓畅。"
        ),
        "ads_guide": (
            "广告栏采用简洁清晰的近代报刊告白体，围绕本期素材所涉器物、工艺或商号服务拟稿，"
            "载明商号方位、货色功用、价目与联络办法。"
        ),
        "number_format": "arabic",
        "number_guide": _ARABIC_NUMBER_GUIDE,
        "section_titles": {
            "headline": "头版要闻",
            "war": "战事通讯",
            "diplo": "国外消息",
            "econ": "商务与金融",
            "politics": "内阁与议会",
            "society": "社会新闻",
            "epidemic": "疫病通报",
            "family": "本报专访",
            "peer": "富室访问",
            "unemployed": "失业调查",
            "comment": "社论",
            "ads": "广告",
            "stock": "行情",
        },
    },
    3: {
        "econ_guide": (
            "经济栏首句以「据官方统计公报，我国国民生产总值为……」"
            "引出本期国民生产总值，其余指标以官方书面语展开。"
        ),
        "voice_extra": _SPHERE_CALENDAR,
    },
}

# 其余文化圈: 1 档王廷/部族公报体 / 2 档近代报刊 / 3 档只换纪年
_OTHER_TIERS = {
    1: {
        "name": "王廷公报（守成·传统秩序）",
        "masthead": (
            "【报名】报头以该国【都城】名或国名缀以传统官方公报体例自然起名，"
            "体例如《曼谷公报》《加德满都王廷公报》；可再结合【政体】微调（如《曼谷王国公报》），"
            "并随时代变迁而调整。名号平正庄重，体现王廷或议事会颁布法令、通告政事的公报本色。"
            "{GOVT_STANCE}" + _MASTHEAD_BASE +
            "若未记都城名，则退而用国名拟定，如《暹罗公报》《尼泊尔官报》。"
        ),
        "voice": (
            "执笔人为传统王廷或部族议事会公报馆编辑，全篇以端正平实的书面汉语成文。"
            "{SPHERE_TITLES}文中行政机构统称官署或各部，如实记述王廷或议事会政令、"
            "地方长官事务、边疆防务与节庆仪典，贴合当地制度与风物实情。"
            "消息归属在板块首段点明一次（以「据」引出本期所述机构名），其后各段直接叙写事实、数字与人情；"
            "文笔朴厚稳重，条理分明。纪年一律用公历，日期与年份依本期公历所记书写。"
            "{ERA}{VOTE}使用简体中文与 Markdown。行文中以「本报」指代本报刊名。"
        ),
        "econ_guide": (
            "经济栏首句以「据{SOURCE}，我国国民生产总值为……」起笔，金额一律标明{CURRENCY}。"
            "随后依次陈述各部财政收支、农林矿产收成、河港商路往来与集市物价行情，脉络明晰。"
        ),
        "source_cap": True,
        "source_fallback": "官署与市集呈报",
        "ads_guide": (
            "广告栏采用质朴实用的地方集市告白口吻，围绕本期素材所涉器物、工艺或商行作坊拟稿，"
            "写清商号名目、市集地段、货品成色与交易日期。"
        ),
        "number_format": "arabic",
        "number_guide": _ARABIC_NUMBER_GUIDE,
        "section_titles": {
            "headline": "头版公告",
            "war": "战事公报",
            "diplo": "邦交通报",
            "econ": "物产与市集",
            "politics": "王廷与议事",
            "society": "部族与社会",
            "epidemic": "疫病通报",
            "family": "本报访问",
            "peer": "富室访问",
            "unemployed": "失业调查",
            "comment": "本报评论",
            "ads": "公告与告白",
            "stock": "行情公报",
        },
    },
    2: {
        "name": "公报（改良·报刊初兴）",
        "masthead": (
            "【报名】报头以该国【都城】名或国名结合近代新兴报刊常见称谓自然拟定，"
            "体例如《曼谷时报》《亚的斯亚贝巴新闻》；可再结合【政体】微调，"
            "并随时代变迁而调整。名号明朗大方，展现都市近代报业初起、广传见闻的时代风貌。"
            "{GOVT_STANCE}" + _MASTHEAD_BASE +
            "若未记都城名，则退而用国名拟定，如《暹罗时报》《埃塞俄比亚新闻》。"
        ),
        "voice": (
            "执笔人为近代报刊初兴时期的都市报纸主笔，全篇语言平实庄重，消息与评论并举，"
            "官政机构依本国现行体制称各部或地方官署，既详实报道内政兴革、商埠通商与地方建设，"
            "亦以温和克制的笔触评析社会变迁。叙述清晰紧凑，贴近本地市井生活与商旅见闻。"
            "纪年一律用公历，日期与年份依本期公历所记书写。"
            "{ERA}{VOTE}使用简体中文与 Markdown。行文中以「本报」指代本报刊名。"
        ),
        "econ_guide": (
            "经济栏由财政部统计公报、港口贸易数字或大宗物产行情起笔，"
            "先亮出国民生产总值（以{CURRENCY}计）与收支概貌，再详述工商业进展、商贸流转与城乡市价。"
            "行文有条有理，将账目数字与百姓生计连成一线。"
        ),
        "ads_guide": (
            "广告栏采用晓畅务实的近代商埠启事体，围绕本期素材所涉器物、工艺或商铺服务拟稿，"
            "写明商号名称、营业地点、服务项目与收费标准。"
        ),
        "number_format": "arabic",
        "number_guide": _ARABIC_NUMBER_GUIDE,
        "section_titles": {
            "headline": "头版要闻",
            "war": "战事通讯",
            "diplo": "国外消息",
            "econ": "商务与物产",
            "politics": "王廷与议会",
            "society": "社会新闻",
            "epidemic": "疫病通报",
            "family": "本报专访",
            "peer": "富室访问",
            "unemployed": "失业调查",
            "comment": "社论",
            "ads": "广告",
            "stock": "行情",
        },
    },
    3: {
        "econ_guide": (
            "经济栏首句以「据官方统计公报，我国国民生产总值为……」"
            "引出本期国民生产总值，其余指标以官方书面语展开。"
        ),
        "voice_extra": _SPHERE_CALENDAR,
    },
}

SPHERE_TIER_OVERRIDES = {
    SPHERE_WEST: _WEST_TIERS,
    SPHERE_ISLAM: _ISLAM_TIERS,
    SPHERE_OTHER: _OTHER_TIERS,
}


def _apply_sphere_override(tmpl, sphere, tier):
    """基础档位模板 → 文化圈覆盖层; 非 sinic 统一追加公历纪年规则。"""
    ov = (SPHERE_TIER_OVERRIDES.get(sphere) or {}).get(tier)
    st = dict(tmpl)
    if ov:
        for k, v in ov.items():
            if k == "voice_extra":
                st["voice"] = str(st.get("voice") or "") + str(v)
            elif k == "section_titles":
                merged = dict(st.get("section_titles") or {})
                merged.update(v or {})
                st["section_titles"] = merged
            else:
                st[k] = v
    if sphere != SPHERE_SINIC:
        voice = str(st.get("voice") or "")
        if "公历" not in voice:
            st["voice"] = voice + _SPHERE_CALENDAR
    return st


def resolve_newspaper_style(data, cfg=None):
    """动态解析报纸风格, 返回与旧系统同构的风格 dict。
    额外附带 tier/score/govt_category/dop_law/sphere 供测试清单使用。"""
    tech_keys = data.get("tech_keys") or []
    score = modernity_score(tech_keys)
    cat = govt_category(data)
    dop = dop_law(data)
    tier = resolve_tier(score, cat, dop)
    sphere = style_sphere_from_data(data)
    tmpl = _apply_sphere_override(MODERNITY_TIERS[tier], sphere, tier)
    stance = GOVT_STANCE.get(cat, "")
    if dop in TOTALITARIAN_DOPS:
        # 极权主义政权 (一党制): 现代机关报文风, 数字一律阿拉伯, 不随档位仿古
        tot = TOTALITARIAN_STYLES[totalitarian_flavor(data)]
        tmpl = dict(tmpl)
        tmpl["name"] = tot["name"]
        tmpl["voice"] = tot["voice"]
        tmpl["masthead"] = tot["masthead"]
        tmpl["econ_guide"] = tot["econ_guide"]
        tmpl["ads_guide"] = tot["ads_guide"]
        tmpl["number_format"] = "arabic"
        tmpl["number_guide"] = (
            "一律采用阿拉伯数字，按资料所记量级与分节单位书写并保留千分位分隔符"
            "（如2亿9,804万{CURRENCY}、196万人、69.45%）。"
        )
        stance = tot["stance"]
    vote = DOP_NOTES.get(dop, "")
    titles = _sphere_titles(sphere, cat)
    # 时代定位按科技实际水平(基础档)描述; 政体/投票权只决定最终文风档位
    era = build_era_profile(tech_keys, _tier_from_score(score))
    st = {}
    yr = data.get("year")
    pre_20c = isinstance(yr, (int, float)) and yr < 1895
    for k, v in tmpl.items():
        if isinstance(v, str):
            v = (v.replace("{GOVT_STANCE}", stance)
                   .replace("{SPHERE_TITLES}", titles)
                   .replace("{VOTE}", vote)
                   .replace("{ERA}", era)
                   .replace("{CURRENCY}", currency_unit(
                       tag=data.get("player_tag"))))
            if pre_20c and k == "voice" and tier == 3:
                v = v.replace("二十世纪大众化现代日报资深编辑", "近代大众化日报资深编辑")
        st[k] = v
    st["tier"] = tier
    st["tier_name"] = TIER_NAMES.get(tier, "")
    st["score"] = score
    st["era_profile"] = era
    st["govt_category"] = cat
    st["dop_law"] = dop
    # 共和政体的板块名去掉「宫廷」类君主措辞 (west/islam/other 1~2 档模板)
    if cat in _REPUBLIC_CATS and sphere != SPHERE_SINIC:
        titles = dict(st.get("section_titles") or {})
        for old, new in (("宫廷与内阁", "政府与内阁"),
                         ("王廷与迪万", "内阁与议会"),
                         ("王廷与议事", "政府与议会")):
            if titles.get("politics") == old:
                titles["politics"] = new
        st["section_titles"] = titles
    st["sphere"] = sphere
    st["sphere_name"] = SPHERE_NAMES.get(sphere, "")
    use_gz = (sphere == SPHERE_SINIC and dop not in TOTALITARIAN_DOPS and tier <= 2)
    gz = year_to_ganzhi(yr) if use_gz else ""
    st["use_ganzhi"] = use_gz
    st["ganzhi"] = gz
    voice_now = str(st.get("voice") or "")
    if use_gz:
        if _GANZHI_MARK not in voice_now:
            st["voice"] = voice_now + ganzhi_calendar_rule(yr)
    elif "公历" not in voice_now:
        st["voice"] = voice_now + _SPHERE_CALENDAR
    st["style_system"] = "dynamic"
    return st


# ---------------------------------------------------------------------------
# 非中华文化圈: 杂志刊物语域与政体立场 (1~2 档)
# 政体立场逐条对应 GOVT_PROMPTS 的八个类别, 但用该文化圈的制度词汇表述。
# ---------------------------------------------------------------------------

_MAGAZINE_SPHERE_REGISTER = {
    SPHERE_WEST: {
        1: ("本刊为旧制度下的官方或半官方刊物，受特许与审查；文风庄重克制，"
            "以第三人称记述，纪年一律用公历{YR_EX}。"),
        2: ("本刊为19世纪中后期的评论刊物，文风庄重典雅，长于论说与书评，"
            "以「本刊」自称，纪年一律用公历{YR_EX}。"),
        3: ("本刊为面向公众的现代刊物，文风现代规范、庄重客观，"
            "纪年一律用公历{YR_EX}。"),
    },
    SPHERE_ISLAM: {
        1: ("本刊为伊斯兰政权的官方或半官方刊物，文风庄重，称君主以苏丹、沙阿、"
            "汗、埃米尔等尊号，纪年一律用公历{YR_EX}。"),
        2: ("本刊为伊斯兰世界的改良报刊，文风庄重典雅，兼采古典辞令与近代术语，"
            "纪年一律用公历{YR_EX}。"),
        3: ("本刊为面向公众的现代刊物，文风现代规范，兼采本国制度词汇，"
            "纪年一律用公历{YR_EX}。"),
    },
    SPHERE_OTHER: {
        1: ("本刊为传统王廷或部族议事会的公报，文风庄重简明，"
            "纪年一律用公历{YR_EX}。"),
        2: ("本刊为近代报刊，文风庄重平实，以「本刊」自称，"
            "纪年一律用公历{YR_EX}。"),
        3: ("本刊为面向公众的现代刊物，文风现代规范平实，"
            "纪年一律用公历{YR_EX}。"),
    },
}

_MAGAZINE_GOVT_STANCE = {
    SPHERE_WEST: {
        "council_republic": "编辑立场站在劳动与共和一边，叙事重心放在工厂、工会与市政。",
        "parliamentary_republic": "编辑立场尊重议会程序与公民权利，叙事重心放在内阁、法案与民意。",
        "presidential_republic": "编辑立场崇尚宪法与个人自由，叙事重心放在行政、市场与边疆。",
        "social_monarchy": "编辑立场主张君民调和与渐进改良，叙事重心放在王室、立法与社会福利。",
        "monarchy": "编辑立场忠于王室与正统，叙事重心放在宫廷、内阁与帝国事务。",
        "theocracy": "编辑立场以教会教义为准绳，叙事重心放在教区、礼拜与信徒生活。",
        "chiefdom": "编辑立场尊重社群与长老，叙事重心放在部族事务与土地。",
        "other": "编辑立场中立克制，叙事重心放在具体人物的命运与时代大势。",
    },
    SPHERE_ISLAM: {
        "council_republic": "编辑立场站在劳动与共和一边，叙事重心放在行会、市集与市政。",
        "parliamentary_republic": "编辑立场尊重协商与公共事务，叙事重心放在内阁、议会与民意。",
        "presidential_republic": "编辑立场崇尚宪政与秩序，叙事重心放在行政、商贸与边疆。",
        "social_monarchy": "编辑立场主张君民调和与渐进改良，叙事重心放在王廷、立法与社会福利。",
        "monarchy": "编辑立场忠于君主与教法，叙事重心放在王廷、迪万与疆域。",
        "theocracy": "编辑立场以教法为准绳，叙事重心放在教义、教团与信众生活。",
        "chiefdom": "编辑立场尊重长老与部族，叙事重心放在议事、牧场与征战。",
        "other": "编辑立场中立克制，叙事重心放在具体人物的命运与时代大势。",
    },
    SPHERE_OTHER: {
        "council_republic": "编辑立场站在劳动与社群一边，叙事重心放在工坊、村社与市政。",
        "parliamentary_republic": "编辑立场尊重议事与公共事务，叙事重心放在会议、法案与民意。",
        "presidential_republic": "编辑立场崇尚秩序与进步，叙事重心放在行政、商贸与边疆。",
        "social_monarchy": "编辑立场主张君民调和与渐进改良，叙事重心放在王廷、立法与社会福利。",
        "monarchy": "编辑立场忠于君主与传统，叙事重心放在王廷、官署与疆域。",
        "theocracy": "编辑立场以教义为准绳，叙事重心放在寺庙、教团与信众生活。",
        "chiefdom": "编辑立场尊重长老与部族，叙事重心放在议事、土地与社群。",
        "other": "编辑立场中立克制，叙事重心放在具体人物的命运与时代大势。",
    },
}


def _sphere_magazine_base(sphere, cat, tier, year=None):
    """文化圈刊物语域 + 该文化圈的政体立场 (1 / 2 / 3+ 档)。"""
    reg = (_MAGAZINE_SPHERE_REGISTER.get(sphere) or {}).get(
        1 if tier <= 1 else (2 if tier == 2 else 3), "")
    yr_ex = f"（如{int(year)}年）" if isinstance(year, (int, float)) else ""
    reg = reg.replace("{YR_EX}", yr_ex)
    table = _MAGAZINE_GOVT_STANCE.get(sphere) or {}
    stance = table.get(cat) or table.get("other", "")
    return reg + stance


# 杂志分题笔调基线 (实际约稿统一由 prompt_engine.compose_magazine_voice 按题材与信号动态装配;
# 此处保留洁净的兼容性映射，零跨题材混串词)
MAGAZINE_VOICES = {
    "price": (
        "将镜头沉入菜市米铺、账房货柜与寻常人家的餐桌账本，"
        "盯紧柴米油盐的标价涨落、斤两算计与街坊采买的鲜活日常。"
        "透过货架价签与灶台开销的并置实录，映出市井物价潮汐与百姓家计的真实承压。"
    ),
    "turmoil_dispatch": (
        "以贴身纪实笔法深入动乱州份的街巷集会、工坊门口与官署门前，"
        "盯紧标语传单、人群聚集、公文告示与街头摩擦的紧绷空气。"
        "通过运动参与者、地方官吏与市井旁观者的多方实录并置，映出地方秩序与社会矛盾的真实张力。"
    ),
    "service": (
        "将镜头沉入地方公署与基层公共服务的日常运转，"
        "盯紧经办人员、窗口往来与普通人家的切身经历。"
        "通过多个切面的实录并置，映出国家治理触角与民间日常供给的真实承压。"
    ),
    "disease": (
        "将镜头沉入疫区街巷与寻常门户，"
        "紧贴病患救治、日常防备与邻里守望的真实景况。"
        "通过病患家户、行医者与街坊的实录并置，沉着映出瘟疫阴影下的煎熬与求生韧性。"
    ),
    "railway": (
        "循着铁道线路、沿线站台与城乡货厢的流转轨迹展开追访，"
        "串起枢纽车站、厂矿农产与沿线百姓的日常生计。"
        "用里程班次、装卸工时与站台内外的所见所闻，把蒸汽铁道如何重塑地方脉动写实落细。"
    ),
    "shelf": (
        "顺着一件畅销商品从上游产区、加工车间到商埠货架与寻常人家的流转链条展开追访，"
        "串起原料采掘、工坊制造、商贸行销与末端消费的环环相扣。"
        "用工时、工序、货价与沿途从业者的所见所闻，把商品背后的产业链写实落细。"
    ),
    "multinational": (
        "循着跨国企业的总部账簿、海外厂矿与跨海商路展开追访，"
        "串起母国总号、驻外工场与目的商埠之间的资本与货物流转。"
        "用调度往来、运费价税与各环节人物的所见所闻，把跨国实业网络写实落细。"
    ),
    "letters": (
        "循着海运航程、商港码头与一封越洋家书的往返轨迹展开追访，"
        "串起海外属地、口岸商行与故乡门户之间的牵挂。"
        "用船期邮路、港埠见闻与书信字句，把隔海相望的异域日常与绵长乡愁写实落细。"
    ),
    "war_family": (
        "战地特稿聚焦前线阵地、营房驻扎、后方兵站与士兵家书，"
        "在前线军情、补给转运与故乡候信之间切换视角。"
        "把战局推进与伤亡代价落到具体官佐的调度、士卒的日常与家属的牵挂之中。"
    ),
    "court_household": (
        "庙堂特稿立足中枢议事厅堂、官署案牍与执政人物门庭，"
        "在朝政商议、法令斟酌与府邸起居之间切换视角。"
        "把高层的权衡决断落到具体执政者的言谈、公文流转与门庭日常之中。"
    ),
    "voting": (
        "围绕现行选制条文、选民名册核验与投票日票站秩序展开现场采写，"
        "近距离记录不同阶层选民的登记、排队与议论。"
        "借一场投票日的台前幕后，呈现选民门槛与政治参与的真实肌理。"
    ),
    "crime": (
        "按案发现场、物证流转、目击证词与查办审结的次序层层推进，"
        "详写勘验记录、讯问细节与各方陈述的吻合或出入。"
        "全文紧贴卷宗脉络与程序节点，在克制冷静的叙述中还原案件全貌。"
    ),
    "migration_change": (
        "沿着普通人在迁徙、转行或礼俗变迁中的具体脚步展开跟访，"
        "细写其生计磨合、日常起居与家庭冷暖。"
        "用器物开销、亲友往来与代际差异，勾勒时代流变中的真实落差与调适。"
    ),
}


def resolve_magazine_voice(data, at_war=None):
    """动态杂志基调: 文化圈语域 + 政体底色 + 读者视角 + 时代氛围 (+ 战时视角)。
    非中华文化圈全部档位改用该文化圈刊物语域 (与报纸同口径);
    非中华文化圈一律附公历纪年规则, 防止导言写出农历/干支。"""
    cat = govt_category(data)
    dop = dop_law(data)
    tech_keys = data.get("tech_keys") or []
    score = modernity_score(tech_keys)
    tier = resolve_tier(score, cat, dop)
    sphere = style_sphere_from_data(data)
    if dop in TOTALITARIAN_DOPS:
        # 极权主义政权 (一党制): 现代机关刊物文风, 按意识形态色彩分流, 不走仿古基调
        base = TOTALITARIAN_STYLES[totalitarian_flavor(data)]["mag_voice"]
    elif sphere != SPHERE_SINIC:
        # 非中华文化圈: 全部档位走本文化圈刊物语域 (1~2 档仿古, 3 档以上现代)
        base = _sphere_magazine_base(sphere, cat, tier, year=data.get("year"))
    else:
        base = _strip_name_guide(GOVT_PROMPTS.get(cat, GOVT_PROMPTS["other"]))
    parts = [base]
    note = DOP_NOTES.get(dop)
    if note:
        parts.append(note)
    parts.append(build_era_profile(tech_keys, _tier_from_score(score)))
    if at_war is None:
        at_war = (data.get("magazine") or {}).get("player_at_war")
    if at_war:
        war_lens = GOVT_WAR_LENS.get(cat) or GOVT_WAR_LENS["other"]
        parts.append(war_lens)
    use_gz = (sphere == SPHERE_SINIC and dop not in TOTALITARIAN_DOPS and tier <= 2)
    if use_gz:
        parts.append(ganzhi_calendar_rule(data.get("year")))
    elif "公历" not in base:
        parts.append(_SPHERE_CALENDAR)
    return "\n".join(parts)


def _strip_name_guide(prompt):
    """剥离基调文本中的「刊名…」句子: 杂志刊名已由程序派生 (derive_magazine_name)
    并以【刊名】变量下发, 不再把拟名规则交给模型, 避免与既定刊名重复/误导。"""
    if not prompt:
        return prompt
    sents = [s for s in str(prompt).split("。") if s.strip()]
    keep = [s for s in sents if "刊名" not in s]
    return "。".join(keep) + ("。" if keep else "")


# 杂志刊名后缀: 按文风档位派生 (与 MAGAZINE_TITLE_GUIDES / MODERNITY_TIERS 呼应)。
# 档位 resolve_tier 由科技分支 (score) + 政体法律 (cat) + 投票权法律 (dop) 共同
# 决定, 故法律或科技变化时刊名后缀随之变化; 未变化时全年稳定, 不再逐年重拟。
_MAGAZINE_NAME_SUFFIX = {
    1: "纪事",
    2: "月刊",
    3: "杂志",
    4: "评论",
    5: "思潮",
}


def derive_magazine_name(data):
    """本期杂志刊名: 首都名 (缺省国名) + 文风档位后缀, 确定性派生。"""
    base = str(data.get("capital") or data.get("player") or "未知").strip()
    try:
        tier = style_tier_from_data(data)
    except Exception:
        tier = 3
    suffix = _MAGAZINE_NAME_SUFFIX.get(tier, "月刊")
    return f"{base}{suffix}"


def style_tier_from_data(data):
    """按当前存档数据解析文风档位 (1~5, 与 resolve_newspaper_style 同口径)。
    供州情速写等数据层按档位切换措辞 (低档传统、高档现代);
    解析失败返回 None。"""
    try:
        tech_keys = data.get("tech_keys") or []
        score = modernity_score(tech_keys)
        cat = govt_category(data)
        dop = dop_law(data)
        return resolve_tier(score, cat, dop)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# 新系统: 杂志文章标题指南 (按文风档位)
# 每期文章标题不写死, 由模型依本指南拟题; 档位越低越庄重, 越高越现代/先锋。
# ---------------------------------------------------------------------------

MAGAZINE_TITLE_GUIDES = {
    1: (
        "文章标题宜古朴庄重，多用四至六字、对仗或典故化用（如《铁轨上的州》"
        "《门槛与选票》《街垒与公文》）。"
    ),
    2: (
        "文章标题宜半文半白、凝练典雅，四至八字皆可，可用对仗或意象"
        "（如《货架上的价签》《海外的来信》）。"
    ),
    3: (
        "文章标题宜现代规范、信息明确，四至十字皆可，允许主副题或冒号句式"
        "（如《铁道上的州：蒸汽与民生的时速》）。"
    ),
    4: (
        "文章标题宜新闻感强、有锐度，可用主副题、疑问或对比句式"
        "（如《光辉以外：动乱州的旗帜与衙门》），标题本身可点明矛盾。"
    ),
    5: (
        "文章标题宜先锋新颖、允许意象化与长标题，可用反讽、悖论或文学化表达"
        "（如《从货架里长出来的帝国》《在光辉以外的地方》），标题本身即观点。"
    ),
}


MAGAZINE_TITLE_GUIDES_SPHERE = {
    SPHERE_WEST: {
        1: ("文章标题宜庄重简练，可用「论……」「……述略」「……纪事」等论说体，"
            "四至十字皆可（如《论谷物法》《国库岁入述略》）。"),
        2: ("文章标题宜带评论与通讯色彩，可用「论……之弊」「一个……的来信」"
            "「……见闻录」等体例（如《论关税之弊》《一个工厂工人的来信》）。"),
    },
    SPHERE_ISLAM: {
        1: ("文章标题宜庄重典雅，多用「论……」「……纪事」「……述略」等体例，"
            "四至十字皆可（如《论教法与市集》《迪万纪事》）。"),
        2: ("文章标题宜带论说与通讯色彩，可用「论……」「……见闻录」等体例"
            "（如《论立宪之益》《伊斯坦布尔见闻录》）。"),
    },
    SPHERE_OTHER: {
        1: ("文章标题宜庄重简明，多用「……纪事」「……述略」等体例，"
            "四至十字皆可（如《王廷纪事》《市集述略》）。"),
        2: ("文章标题宜平实明确，可用「……见闻录」「论……」等体例"
            "（如《曼谷见闻录》《论稻米之利》）。"),
    },
}


def resolve_magazine_title_guide(data):
    """按当前文风档位与文化圈返回文章标题拟题指南。
    非中华文化圈的 1~2 档用该文化圈的标题体例, 其余回落到档位指南。"""
    tech_keys = data.get("tech_keys") or []
    score = modernity_score(tech_keys)
    cat = govt_category(data)
    dop = dop_law(data)
    tier = resolve_tier(score, cat, dop)
    sphere = style_sphere_from_data(data)
    if sphere != SPHERE_SINIC:
        guide = (MAGAZINE_TITLE_GUIDES_SPHERE.get(sphere) or {}).get(tier)
        if guide:
            return guide
    return MAGAZINE_TITLE_GUIDES.get(tier, MAGAZINE_TITLE_GUIDES[3])

# ---------------------------------------------------------------------------
# 封档总评 (2026-11 重构): 现代通史著作体 + 社会微史《同龄人》
# 借鉴 Roman v163: 废除中学教材 16 条细则与 6 句罐头例句库，按文化圈分流三脉
# 史家笔法 + 4 条无例句史家心法；序论/分卷/尾声共用同一 system 最大化前缀缓存；
# 具体写作重心、章节结构与弹性篇幅由 prompt_engine 按实料动态装配。
# ---------------------------------------------------------------------------

EPILOGUE_VOICES = {
    SPHERE_SINIC: (
        "你是一位治近现代国史的资深史家，承续中土实录考据与纪事本末的治史传统，"
        "以冷静平实的现代汉语书面语撰述百年国史。笔致重在究明政制沿革、财赋消长、"
        "疆域进退与民力厚薄之间的因果相因，寓褒贬于史事排比之中。"
    ),
    SPHERE_WEST: (
        "你是一位深受近代欧洲史料批判学派与社会经济史传统熏陶的通史学家，"
        "以清晰严谨的现代汉语书面语撰写这部百年国史。叙述注重条约法权、议会制度、"
        "工业资本与公民社会的结构性演变，用精确年表与统计脉络勾勒国家转型的关键节点。"
    ),
    SPHERE_ISLAM: (
        "你是一位通晓古典与近代伊斯兰史学脉络的历史学者，融汇编年实录传统与社会兴衰考察，"
        "以庄重克制的现代汉语书面语著述百年国史。行文兼顾律法学统、商路城邦、"
        "族群教派共处与近代化变法之间的张力，重在辨析共同体凝聚力与政权兴替的深层根由。"
    ),
    SPHERE_OTHER: (
        "你是一位秉持全球史与比较史视野的近代通史学家，以晓畅严谨的现代汉语书面语写就这部百年国史。"
        "叙述将该国置于跨洋贸易、列强均势、技术扩散与人口迁徙的宏观坐标系中，"
        "在内外互动的比较里交代一国兴衰的独特路径。"
    ),
}

EPILOGUE_CRAFT_RULES = (
    "全书凡涉纪年、国名、地名、人名、条约法案及人口财赋指标，悉以手头所录史事为凭，据实落笔。"
    "年份、兵力、伤亡、税额、产值与比率一律采用阿拉伯数字规范标写，"
    "文中的单位一律采用公制单位书写，方便读者跨年代检索核对。",
    "各卷叙事以时间进程为经，将政制变动、财政经济、军事外交与社会民生织成相互牵动的因果链条。"
    "每遇重大转折，先交代前数年累积的财力、物价、法制或民情伏笔，再顺势引出后续的政策决断与局势演变。",
    "史家见识融在史实的剪裁、排比与前后对照之中，借不同年代的数字落差、同类法案的施行成效"
    "或战前战后的民生实况自然显露判断。文字保持克制冷静的分寸，让读者循着确凿证据体悟兴衰得失。",
    "通篇采用洗练连贯的现代汉语书面语行文，按历史阶段与主题自然分段，段与段之间以史事承转相接。"
    "句式长短错落、叙事平直晓畅，保持成熟史学专著一气呵成的阅读节奏。",
)


def epilogue_system_prompt(sphere=SPHERE_WEST):
    """返回指定文化圈的封档总评统一 system 提示词（序论/各卷/尾声逐字节一致）。"""
    voice = EPILOGUE_VOICES.get(sphere) or EPILOGUE_VOICES[SPHERE_OTHER]
    return voice + "\n\n" + "\n".join(EPILOGUE_CRAFT_RULES)


_EPILOGUE_DEFAULT_SYS = epilogue_system_prompt(SPHERE_WEST)

EPILOGUE = {
    "system": _EPILOGUE_DEFAULT_SYS,
    "front_system": _EPILOGUE_DEFAULT_SYS,
    "intro_user": (
        "{shared}\n\n"
        "【全书结构】\n"
        "共 {n_volumes} 卷，起于 {start} 年，止于 {end} 年。\n"
        "{volumes}\n\n"
        "【撰稿说明】\n"
        "篇目：序论\n"
        "写作重心：{dynamic_brief}\n"
        "篇幅：{length_guide}\n"
        "直接落笔成文，以空行自然分段。"
    ),
    "volume_user": (
        "{shared}\n\n"
        "【本卷概览】\n"
        "第{cn_no}卷｜{start}—{end} 年（共 {years} 年）\n"
        "{polity_line}\n"
        "{summary_line}\n\n"
        "{sections_block}\n\n"
        "【撰稿说明】\n"
        "第一行单独拟定本卷纯卷题：紧扣本卷具体历史变故的凝练短语（不超过 12 字），"
        "空一行后直接落笔成文。\n"
        "写作重心：{dynamic_brief}\n"
        "结构：{structure_guide}\n"
        "篇幅：{length_guide}\n"
        "以空行自然分段。"
    ),
    "outro_user": (
        "{shared}\n\n"
        "【各卷脉络】\n"
        "{volumes}\n\n"
        "【撰稿说明】\n"
        "篇目：尾声\n"
        "写作重心：{dynamic_brief}\n"
        "篇幅：{length_guide}\n"
        "直接落笔成文，以空行自然分段。"
    ),
    "bio_system": (
        "你正在为一部百年国史撰写附录《同龄人》，以一名生于开篇之年的普通居民为传主，勾勒其平凡而真切的一生。"
        "全篇采用限知第三人称视角，始终紧贴传主与家人的耳目所及落笔，国事变迁透过官府告示、税单物价、"
        "灶台柴米与街坊传闻自然渗入日常家计。传主的籍贯、出身、职业迁转、行止迁徙、身体伤病、家室聚散与各年经历"
        "悉依既定生平节点展开，生活细节按当时当地的市井与乡土情理自然补足。"
        "全文按传主由童稚、青年、壮岁至暮年的年龄阶段分节推进，笔法平实克制，"
        "每节先落一个可触可感的日常场景——写清当时的人、器物、灶火饭食、钱账往来或街巷声色——"
        "再顺着岁月推移交代这一阶段的起落与转折，使每次迁徙、生计变迁与家室聚散皆有从容的铺陈与回响，"
        "在一个寻常人家的柴米寒暑里照见百年世道的冷暖。"
    ),
    "bio_user": (
        "{shared}\n\n"
        "【人物小传】\n{person}\n\n"
        "【生平关键节点】\n{nodes}\n\n"
        "【同期国史编年】\n{timeline}\n\n"
        "【撰稿说明】\n"
        "写作重心：{dynamic_brief}\n"
        "篇幅与结构：{length_guide}\n"
        "每节以三级标题（### 年龄，年份：身份或场景）领起，直接从生活场景落笔成文，以空行自然分段。"
    ),
    "bio_short_user": (
        "{shared}\n\n"
        "【人物小传】\n{person}\n\n"
        "【生平关键节点】\n{nodes}\n\n"
        "【同期国史编年】\n{timeline}\n\n"
        "【撰稿说明】\n"
        "写作重心：{dynamic_brief}\n"
        "篇幅与结构：{length_guide}\n"
        "每节以三级标题（### 年龄，年份：身份或场景）领起，直接从生活场景落笔成文，以空行自然分段。"
    ),
}

