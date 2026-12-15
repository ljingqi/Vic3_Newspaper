#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""V3 Journal 电影剧本 / 时代新剧「故事圣经 (Story Bible)」确定性构建引擎。

本模块零网络/LLM 依赖，只消费单年存档落盘数据 (`raw_<年>.json` + 可选
`magazine_data_<年>.json`) 与跨年新鲜度台账 (`movie_history.json`)，
完成：
1. 时代媒介分期（舞台新剧 / 默片影戏 / 有声电影）与科技器物白名单；
2. 12 种维多利亚3专属冲突轴 × 类型加权择优与跨年滑窗防重；
3. 去报表化的 6–8 条时代底色提炼（含政治运动真实标语、股市公司、法案与州风物）；
4. 同域/同链 3–4 人强关联三角选角与地道文化命名（亲属同姓/非亲属异姓）；
5. 同城 3 景群组、贯穿道具 MacGuffin、视听母题、7 节拍三幕骨架与 6 种结局原型；
6. 100% 纯正向单次生成提示词拼装（遵循 no-negative-prompts 与 prompt-last 铁律）。
"""

from dataclasses import dataclass, field
import json
import os
import random
import re

import journal as J


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------

@dataclass
class CastMember:
    slot: str              # protagonist / antagonist / pivot / catalyst
    role_label: str        # 主角 / 对手 / 夹心配角 / 见证人
    name: str
    age_band: str
    identity: str          # 职业、机构与同城落点
    culture: str
    religion: str
    life_texture: str      # 去数字化的生活质感描述
    want: str              # 本剧核心诉求
    leverage: str          # 软肋、压力或制约筹码
    gender: str = "male"
    tier_band: str = "middle"  # low / middle / high


@dataclass
class StoryBible:
    year: int
    country_name: str
    currency: str
    medium: str                      # stage / silent / sound
    medium_label: str                # 舞台新剧 / 默片影戏 / 有声电影
    medium_subtitle: str             # 呈现规格说明
    censorship_tag: str              # 审检/发行风味注记
    conflict_axis: str               # 12 种冲突轴编码
    conflict_name: str
    primary_genre: str
    secondary_genre: str
    conflict_one_liner: str
    anchor_state: str
    anchor_hub: str
    venue_cluster_id: str
    target_scenes: int
    act_scene_counts: tuple
    world_context: list = field(default_factory=list)
    artifacts_line: str = ""
    cast: list = field(default_factory=list)
    relationship_edges: list = field(default_factory=list)
    locations: list = field(default_factory=list)
    macguffin_id: str = ""
    macguffin_name: str = ""
    macguffin_role: str = ""
    sound_motif: str = ""
    visual_motif: str = ""
    beats: list = field(default_factory=list)
    ending_id: str = ""
    ending_label: str = ""
    ending_desc: str = ""
    fallback_title: str = "时代回声"
    protagonist_tier: str = "middle"
    genre_mix_label: str = ""
    structure_label: str = ""
    structure_guide: str = ""
    tone_labels: list = field(default_factory=list)
    theme_labels: list = field(default_factory=list)
    event_labels: list = field(default_factory=list)
    twist_labels: list = field(default_factory=list)
    director_note: str = ""
    recipe_meta: dict = field(default_factory=dict)


# ---------------------------------------------------------------------------
# 1. 时代媒介分期、科技器物白名单与审检注记
# ---------------------------------------------------------------------------

MEDIUM_SPECS = {
    "stage": {
        "label": "舞台新剧",
        "subtitle": "三幕舞台剧剧情梗概",
        "target_scenes": 6,
        "act_counts": (2, 2, 2),
    },
    "silent": {
        "label": "默片影戏",
        "subtitle": "银盐默片剧情梗概",
        "target_scenes": 7,
        "act_counts": (2, 3, 2),
    },
    "sound": {
        "label": "有声电影",
        "subtitle": "有声电影剧情梗概",
        "target_scenes": 7,
        "act_counts": (2, 3, 2),
    },
}

_CENSORSHIP_TAGS = {
    "law_outlawed_dissent": "民间抄本·闭门排演",
    "law_censorship": "官署审检核准本",
    "law_right_of_assembly": "剧社公开排演本",
    "law_protected_speech": "自由剧社首映本",
}


def detect_medium(year, tech_keys):
    """按年份与科技键确定性判定媒介形态: stage / silent / sound。"""
    y = int(year or 1836)
    tk = set(tech_keys or ())
    if y >= 1927 and ("film" in tk or "radio" in tk or y >= 1930):
        return "sound"
    if (y >= 1895 and "film" in tk) or (1905 <= y <= 1926):
        return "silent"
    return "stage"


def build_artifacts_line(tech_keys, year):
    """只下发当年已解锁的可见器物白名单，从源头保证时代质感一致。"""
    tk = set(tech_keys or ())
    y = int(year or 1836)
    if "electrical_generation" in tk:
        light = "白炽电灯、电线杆与街头亮灯招牌"
    elif y >= 1860 or "distillation" in tk:
        light = "煤气壁灯、玻璃罩煤油灯与铸铁街灯"
    else:
        light = "菜油灯、黄铜烛台与壁炉明火"

    trans = ["四轮马车与码头帆船"]
    if "railways" in tk:
        trans.append("蒸汽火车与站台煤烟")
    if "electric_railway" in tk:
        trans.append("叮当有轨电车")
    if "combustion_engine" in tk:
        trans.append("汽油轿车与货运卡车")
    if tk & {"zeppelins", "military_aviation"}:
        trans.append("远空飞艇或双翼机剪影")

    comm = ["火漆驿信与油印传单"]
    if tk & {"mass_communication", "photography"} or y >= 1875:
        comm.append("铅印号外与玻璃底片照相馆")
    if "telephone" in tk:
        comm.append("墙挂摇把电话")
    if "radio" in tk:
        comm.append("真空管收音机广播")

    arch = "钢铁骨架大厦与铁栅电梯" if "steel_frame_buildings" in tk else "砖石廊柱街屋与木结构作坊"
    return (
        f"照明：{light}；交通：{'、'.join(trans)}；"
        f"讯息：{'、'.join(comm)}；城建：{arch}。"
    )


def censorship_note(free_speech_law):
    return _CENSORSHIP_TAGS.get(str(free_speech_law or ""), "当季剧场演出本")


# ---------------------------------------------------------------------------
# 2. 12 种 V3 专属冲突轴 × 场地群组 × 道具 × 视听母题 × 结局兼容表
# ---------------------------------------------------------------------------

ENDINGS = {
    "pyrrhic_victory": ("惨胜", "主角守住了底线或关键公义，但为此付出沉重的个人代价。"),
    "ironic_twist": ("时代反讽", "众人机关算尽，却被更宏大的历史浪潮以出人意料的方式改写格局。"),
    "bittersweet_departure": ("怅然启程", "旧日秩序终究落幕，主角带着新的清醒与行囊告别故地。"),
    "quiet_defiance": ("微火暗存", "高墙一时稳固，但真相、凭证或体面已悄然交到下一双手里。"),
    "hard_won_breakthrough": ("险中突围", "凭借机智、临阵妥协或意外结盟搏出活路，风波暂告平息。"),
    "tragic_collision": ("双悲剧对撞", "主角与对手各怀无法退让的现实理由，在时代齿轮中两败俱伤。"),
}

# 场地群组模板 (供单州小国按群组跨年轮换，以及按冲突轴匹配具体3景)
VENUE_CLUSTERS = {
    "factory_bank": {
        "stage": ["作坊账房内间", "工厂大门外长廊", "商会清算会议厅"],
        "screen": ["红砖厂二楼账房", "车站旁工友茶座", "商业银行清算室"],
    },
    "parliament_hall": {
        "stage": ["议员私宅书房", "报馆校对间", "议会大厅旁听后廊"],
        "screen": ["政要私宅书房", "市政广场咖啡馆", "议会走廊与表决偏厅"],
    },
    "front_and_station": {
        "stage": ["城中旧屋堂屋", "火车站候车长椅", "军区征兵与后勤署"],
        "screen": ["老宅檐下厨房", "蒸汽火车站月台", "城防司令部值班室"],
    },
    "exchange_floor": {
        "stage": ["商行账桌内室", "茶楼行情告示牌旁", "证券交易所包厢"],
        "screen": ["经纪人阁楼公寓", "交易所门廊与茶座", "财团董事局密室"],
    },
    "underground_press": {
        "stage": ["地下室铅字排字间", "街角旧书铺", "新闻审检署讯问室"],
        "screen": ["阁楼油印排字房", "报童聚集的街角书店", "官署新闻审检科"],
    },
    "dock_frontier": {
        "stage": ["码头客栈统间", "船票代办行柜台", "港务稽查与垦殖署"],
        "screen": ["移民客栈窄屋", "轮船码头货棚茶摊", "港务关防登记厅"],
    },
    "parish_hearth": {
        "stage": ["老宅中堂香案旁", "街坊市集茶铺", "教区登记堂与学堂"],
        "screen": ["石巷家族老屋", "双语街市杂货铺", "教区礼堂与户籍室"],
    },
    "quarantine_ward": {
        "stage": ["街区诊所值班室", "药房货栈外窗", "城门检疫隔离哨"],
        "screen": ["老诊所药柜间", "码头药材货栈", "铁栅封锁的检疫哨所"],
    },
    "consulate_cipher": {
        "stage": ["译员寓所书桌前", "大饭店穿堂酒会", "领事馆档案密室"],
        "screen": ["译员顶楼寓所", "使馆区晚宴大厅", "边关电报与密档室"],
    },
    "court_alley": {
        "stage": ["目击者租屋阁楼", "街角当铺与警署廊下", "巡回法庭证人席"],
        "screen": ["窄巷阁楼租屋", "老当铺与街口酒馆", "庄严的巡回法庭"],
    },
    "civic_festival": {
        "stage": ["老字号茶楼雅座", "市政新筑门前广场", "庆典大礼堂后台"],
        "screen": ["老商号后院", "新落成车站广场", "市政庆典礼堂后台"],
    },
    "old_workshop": {
        "stage": ["祖传作坊前店后堂", "巷口信用社柜台", "公证行遗产签约室"],
        "screen": ["老字号作坊内院", "城中百货商街茶座", "律师公证行签约室"],
    },
}

CONFLICT_AXES = {
    "labor_strike": {
        "name": "劳资博弈",
        "genres": [("社会写实", "工业悬疑"), ("社会写实", "家庭剧情")],
        "venue_cluster": "factory_bank",
        "macguffins": [
            ("wage_ledger", "双面工薪总账", "一册记着真实工伤赔款与克扣工钱的蓝皮账簿，决定全厂是否停工"),
            ("safety_seal", "锅炉检定铅封", "一枚证明锅炉超压失修却被强行签字放行的黄铜检定封章"),
        ],
        "sound": "厂区交班汽笛与沉闷的机器震动",
        "visual": "沾满油污的工装袖口与雪白烫金的资方通知",
        "endings": ["pyrrhic_victory", "quiet_defiance", "hard_won_breakthrough", "tragic_collision"],
        "prot_tiers": ("low", "middle"),
        "prot_roles": ["厂区领班", "资深技工", "工厂会计", "工会代表"],
        "antag_roles": ["厂方总管", "资方清算代表", "商会理事"],
        "antag_pressures": [
            "总行七日后催收抵押贷款，若本季不压低成本，全厂将被拍卖吞并",
            "同业大厂正借低价倾销逼宫，若停工三日，所有长期订单即刻作废",
        ],
        "pivot_roles": [
            ("老工头", "曾亲手带主角入行，同时全家老小指望对手发薪糊口"),
            ("账房书记", "主角的表亲，却在对手手下掌管印鉴与出入账单"),
        ],
        "rel_kin_idx": 1,
        "fallback_title": "汽笛停响前夜",
    },
    "constitutional_crisis": {
        "name": "宪政风波",
        "genres": [("政治惊悚", "历史剧情"), ("政治讽刺", "风俗喜剧")],
        "venue_cluster": "parliament_hall",
        "macguffins": [
            ("ballot_list", "联署请愿名册", "一卷按满选民指印却被暗中抽换页码的法案联署原册"),
            ("draft_clause", "法案密改附条", "一纸在三读前夜被临时夹进议案夹层的秘密修正条款"),
        ],
        "sound": "议事厅表决钟声与走廊急促皮鞋声",
        "visual": "庄严的石柱议事堂与被雨淋湿的街头传单",
        "endings": ["ironic_twist", "pyrrhic_victory", "quiet_defiance", "hard_won_breakthrough"],
        "prot_tiers": ("middle",),
        "prot_roles": ["议会速记员", "基层选区干事", "政论报主笔", "年轻议员助理"],
        "antag_roles": ["党团党鞭", "内阁幕僚长", "保守派选区大佬"],
        "antag_pressures": [
            "执政联盟只剩微弱多数，此案若败，内阁即刻垮台并引发街头失控",
            "背后金主与地方实力派已下最后通牒，必须在本周表决前锁死票数",
        ],
        "pivot_roles": [
            ("摇摆派议员秘书", "手握关键一票的动向，既欠主角人情又受对手提拔"),
            ("报社老编辑", "主角的舅父，却长期靠对手阵营的官报津贴维持印厂"),
        ],
        "rel_kin_idx": 1,
        "fallback_title": "表决钟响之前",
    },
    "war_front_and_home": {
        "name": "战地家书",
        "genres": [("战争剧情", "心理伦理"), ("历史剧情", "悬疑惊悚")],
        "venue_cluster": "front_and_station",
        "macguffins": [
            ("redacted_letter", "涂黑三行的战地家书", "一封盖着前线军邮戳、关键地名与阵亡名单被墨笔涂抹的信件"),
            ("exemption_pass", "兵役缓征通行证", "一张只剩最后一枚空白名额的盖章缓征与调运凭证"),
        ],
        "sound": "远去的运兵列车汽笛与雨夜巡逻靴声",
        "visual": "崭新的红纸征兵告示与褪色的全家旧影",
        "endings": ["pyrrhic_victory", "tragic_collision", "bittersweet_departure", "quiet_defiance"],
        "prot_tiers": ("low", "middle"),
        "prot_roles": ["铁道调度员", "军需缝纫工", "伤兵医院护工", "退伍老兵"],
        "antag_roles": ["本州征兵委员", "军需稽查上校", "军邮审查官"],
        "antag_pressures": [
            "前线战事吃紧，司令部限令三日内补足本州兵员与给养定额，违者军法处置",
            "若放走一份失控军情，整条补给线将陷入恐慌与溃散",
        ],
        "pivot_roles": [
            ("军邮分拣员", "主角的胞妹，恰好在对手管辖的驿站经手每一封前线来信"),
            ("站台宪兵班长", "昔日与主角同乡共伍，如今奉对手之命把守车站闸口"),
        ],
        "rel_kin_idx": 0,
        "fallback_title": "迟到的军邮戳",
    },
    "market_frenzy": {
        "name": "股市风暴",
        "genres": [("金融商战", "黑色喜剧"), ("金融商战", "社会悬疑")],
        "venue_cluster": "exchange_floor",
        "macguffins": [
            ("stock_cert", "优先股票凭证", "一叠印着烫金徽记、随时可能化作废纸的公司抵押股票"),
            ("telegraph_slip", "隔夜行情密电", "一张比公开挂牌早到六小时的电报抄件，足以改写整条街的身家"),
        ],
        "sound": "交易所开市铜铃与算盘珠子的急响",
        "visual": "漫天飘落的作废报价单与锃亮的怀表链",
        "endings": ["ironic_twist", "hard_won_breakthrough", "pyrrhic_victory", "bittersweet_departure"],
        "prot_tiers": ("middle", "high"),
        "prot_roles": ["小商行掌柜", "银行初级核账员", "股票经纪行跑街", "实业厂主"],
        "antag_roles": ["银团清算代表", "大券商做市主事", "财团并购顾问"],
        "antag_pressures": [
            "明早开市前若补不齐拆借保证金，整家银行都将遭遇挤兑风潮",
            "总董会限令在收盘前吞并标的资产，否则自己将被当成替罪羊踢出局",
        ],
        "pivot_roles": [
            ("交易所行情书记", "与主角同住一条街，却暗中替对手抄送头盘成交底单"),
            ("典当行女东家", "主角的姑母，手中压着对手早年签下的私人借据"),
        ],
        "rel_kin_idx": 1,
        "fallback_title": "收盘前的一张票",
    },
    "censor_and_press": {
        "name": "言论铁幕",
        "genres": [("悬疑惊悚", "黑色戏剧"), ("历史剧情", "心理伦理")],
        "venue_cluster": "underground_press",
        "macguffins": [
            ("proof_sheet", "未干油墨的铅印校样", "一叠揭露地方实情的头版校样，墨迹未干却已引来搜查令"),
            ("lead_plate", "藏匿的铅字版模", "一块拆成三截、只要拼齐便能在天亮前印出千份号外的铅版"),
        ],
        "sound": "手摇印机规律的咔哒声与街面敲门声",
        "visual": "黑亮的铅字墨痕与官署朱红查封条",
        "endings": ["quiet_defiance", "pyrrhic_victory", "tragic_collision", "hard_won_breakthrough"],
        "prot_tiers": ("middle",),
        "prot_roles": ["小报排字工", "书店掌柜", "独立记者", "学堂教员"],
        "antag_roles": ["新闻审检科长", "警务密探头目", "官报督印官"],
        "antag_pressures": [
            "上面刚下达整肃令，若明晨街头再见禁刊，全科官吏即刻革职查办",
            "自己年轻时也曾写过禁文，唯有严办此案才能遮掩过往保住全家",
        ],
        "pivot_roles": [
            ("官署抄录员", "主角的旧日同窗，如今天天坐在对手隔壁桌核对查禁名录"),
            ("印厂学徒", "主角收留的远房侄儿，因欠债险些被对手收买作内线"),
        ],
        "rel_kin_idx": 1,
        "fallback_title": "墨迹未干的号外",
    },
    "frontier_migration": {
        "name": "大迁徙",
        "genres": [("边疆史诗", "家庭剧情"), ("冒险剧情", "社会写实")],
        "venue_cluster": "dock_frontier",
        "macguffins": [
            ("land_deed", "垦殖地契与船票夹", "一本夹着全家三等舱船票与边疆地块的牛皮纸证照夹"),
            ("harbor_manifest", "移民登船花名册", "一本被恶意篡改雇工年限与船费欠款的港务花名册"),
        ],
        "sound": "远洋轮船低沉的汽笛与码头铁链拖曳声",
        "visual": "塞满旧衣的藤条箱与空旷辽阔的新土站台",
        "endings": ["bittersweet_departure", "hard_won_breakthrough", "pyrrhic_victory", "quiet_defiance"],
        "prot_tiers": ("low", "middle"),
        "prot_roles": ["携家迁徙的手艺人", "垦荒农民", "码头搬运工", "乡村教师"],
        "antag_roles": ["劳工中介行东家", "港务稽查主事", "垦殖公司包工头"],
        "antag_pressures": [
            "船东与矿场按人头扣押保证金，凑不齐这批契约工便要赔光家底",
            "港务署严查超载与欠税，必须赶在潮汐退去前封舱结账",
        ],
        "pivot_roles": [
            ("双语译员兼客栈伙计", "帮主角一家落脚，同时替对手核对船票与契约条款"),
            ("同乡先来者", "主角的堂兄，早已在对手的垦殖公司当上管事"),
        ],
        "rel_kin_idx": 1,
        "fallback_title": "渡海的三等舱票",
    },
    "faith_and_identity": {
        "name": "认同裂缝",
        "genres": [("家庭伦理", "成长剧情"), ("社会写实", "时代剧情")],
        "venue_cluster": "parish_hearth",
        "macguffins": [
            ("registry_book", "户籍与教籍登记簿", "一册决定能否入学、经商或合法成婚的改籍签字簿"),
            ("heirloom_book", "母语旧诗抄本", "一册传了三代的母语家族手抄本，藏着一家人不敢明说的根脉"),
        ],
        "sound": "教堂或礼堂的钟声与两代人压低的争执",
        "visual": "老宅旧式牌匾与崭新的官署通用语招牌",
        "endings": ["bittersweet_departure", "tragic_collision", "quiet_defiance", "ironic_twist"],
        "prot_tiers": ("low", "middle"),
        "prot_roles": ["双语学堂助教", "少数族群商铺少东", "社区抄写员", "年轻艺徒"],
        "antag_roles": ["学区督学", "教区执事", "同乡会保守长老"],
        "antag_pressures": [
            "新规颁行在即，若辖区同化与登记考核不达标，整所学堂将被停拨经费",
            "担心年轻一代抛弃祖训后族群彻底散架，执意以族规硬压婚约与前程",
        ],
        "pivot_roles": [
            ("主角之妹", "与本地名门订有婚约，夹在家族旧俗与对手的新籍审查之间"),
            ("老书商", "既是主角的启蒙师长，又是对手礼堂的常年捐助人"),
        ],
        "rel_kin_idx": 0,
        "fallback_title": "改名簿上的旧姓",
    },
    "epidemic_quarantine": {
        "name": "疫城孤灯",
        "genres": [("密室灾难", "心理悬疑"), ("社会写实", "伦理剧情")],
        "venue_cluster": "quarantine_ward",
        "macguffins": [
            ("quinine_crate", "加封的药剂木箱", "最后一箱贴着关防封条的退热与防疫药剂，全街区人命所系"),
            ("quarantine_order", "封街检疫令原件", "一份一旦贴出便会让码头停摆、商号破产的城防检疫签令"),
        ],
        "sound": "夜半消毒铜铃声与铁门落锁声",
        "visual": "昏黄诊所灯影与粉笔画在门板上的隔离白叉",
        "endings": ["pyrrhic_victory", "hard_won_breakthrough", "tragic_collision", "quiet_defiance"],
        "prot_tiers": ("middle",),
        "prot_roles": ["社区医师", "药房配药师", "卫生稽查员", "医院护士长"],
        "antag_roles": ["港务商会会长", "市政公卫主官", "药材囤积大商"],
        "antag_pressures": [
            "若今晚宣布封港，港内十余艘满载生鲜货物的商船全部烂仓，全城生计断绝",
            "上级只给半份药剂配额，必须在官署优先与平民街区之间做出冷酷取舍",
        ],
        "pivot_roles": [
            ("药栈掌柜", "主角亡父的老友，货仓里正压着对手托存的整批药箱"),
            ("检疫哨巡官", "主角的姐夫，奉对手之命守死隔离铁栅不许通行"),
        ],
        "rel_kin_idx": 1,
        "fallback_title": "隔离线后的药箱",
    },
    "espionage_diplomacy": {
        "name": "密约阴影",
        "genres": [("谍战悬疑", "黑色电影"), ("政治惊悚", "历史剧情")],
        "venue_cluster": "consulate_cipher",
        "macguffins": [
            ("cipher_notebook", "密码电报译本", "一本夹在乐谱里、记载边界调兵与秘密商约条款的译码手抄本"),
            ("wax_envelope", "火漆外交密袋", "一只必须在午夜专列发车前送抵外务署的火漆封印公文袋"),
        ],
        "sound": "电报机滴答长短音与宴会厅远处的弦乐",
        "visual": "雨夜路灯下的长风衣剪影与蜡封印记",
        "endings": ["ironic_twist", "hard_won_breakthrough", "pyrrhic_victory", "quiet_defiance"],
        "prot_tiers": ("middle", "high"),
        "prot_roles": ["外务署译员", "海关核验官", "电报局值夜报务员", "航运商行副理"],
        "antag_roles": ["邻国商务参赞", "反谍署冷面专员", "军火掮客"],
        "antag_pressures": [
            "两国谈判濒临破裂，拿不到这份底牌，本国代表团明晨将在谈判桌上彻底失势",
            "已察觉内部出了内鬼，必须在天亮前揪出泄密人以保整条情报网",
        ],
        "pivot_roles": [
            ("饭店总机接线员", "与主角暗生情愫，却因家人在边境受对手胁迫而替对方监听线路"),
            ("海关老文书", "主角的叔父，经手了对手夹带密件的免检行李单"),
        ],
        "rel_kin_idx": 1,
        "fallback_title": "午夜专列的密袋",
    },
    "crime_and_justice": {
        "name": "阶级审判",
        "genres": [("罪案推理", "律政剧情"), ("社会悬疑", "黑色电影")],
        "venue_cluster": "court_alley",
        "macguffins": [
            ("pawn_ticket", "当票与失窃怀表", "一张写错典当日期的旧当票，把一桩普通窃案直指显贵私账"),
            ("witness_note", "匿名目击证词", "一页从警署卷宗里神秘消失的证人笔录副本"),
        ],
        "sound": "法庭木槌敲击声与雨夜窄巷的脚步回音",
        "visual": "法庭高窗斜射的灰白光柱与粗糙的粗麻袖口",
        "endings": ["hard_won_breakthrough", "ironic_twist", "pyrrhic_victory", "quiet_defiance"],
        "prot_tiers": ("low", "middle"),
        "prot_roles": ["基层警探", "辩护律师助手", "当铺朝奉", "案发现场夜巡工"],
        "antag_roles": ["地方治安法官", "豪门法律顾问", "警署总巡长"],
        "antag_pressures": [
            "此案牵扯本城最大纳税商号的声誉，若公堂翻案，自己升迁与全署预算尽毁",
            "坚信迅速结案才能平息街头谣言，宁肯用替罪羊也不愿引爆全城丑闻",
        ],
        "pivot_roles": [
            ("法庭书记员", "主角的同乡旧友，唯一见过原版证词且掌握对手批示手迹"),
            ("目击女仆", "主角的妹妹，案发当夜正在对手雇主的宅邸当差"),
        ],
        "rel_kin_idx": 1,
        "fallback_title": "消失的第七页笔录",
    },
    "industrial_boom_comedy": {
        "name": "新潮乌龙",
        "genres": [("风俗喜剧", "轻讽刺喜剧"), ("浪漫喜剧", "年代风俗")],
        "venue_cluster": "civic_festival",
        "macguffins": [
            ("vip_invite", "写错姓名的庆典请柬", "一张把城中宿敌与守旧老爹名字印反的市政新设施剪彩请柬"),
            ("patent_model", "半成品新式样机", "一台一到关键时刻就冒烟喷气的家用新奇发明样机"),
        ],
        "sound": "铜管乐队跑调的排练声与街坊七嘴八舌的喧笑",
        "visual": "崭新雪亮的摩登礼帽与老掌柜死捂不放的旧算盘",
        "endings": ["hard_won_breakthrough", "ironic_twist", "bittersweet_departure"],
        "prot_tiers": ("middle",),
        "prot_roles": ["热衷新奇发明的青年技师", "老茶楼机灵少东", "报社副刊小记者", "新式百货店橱窗陈列师"],
        "antag_roles": ["古板爱面子的商会老执事", "讲究排场的市政庆典主委", "死守旧规的岳父大掌柜"],
        "antag_pressures": [
            "外埠贵宾与报社摄影师明午驾临，若剪彩出洋相，半生体面将沦为全城笑柄",
            "担心新式风潮抢走老字号客源，执意要在全城面前证明老规矩才靠得住",
        ],
        "pivot_roles": [
            ("机智的未婚妻/女儿", "既是对手的掌上明珠，又暗中帮主角在后台瞒天过海"),
            ("爱凑热闹的驿站/站台管事", "同时收了主角与对手的跑腿赏钱，左右逢源反越帮越忙"),
        ],
        "rel_kin_idx": 0,
        "fallback_title": "剪彩前的半小时",
    },
    "family_upheaval": {
        "name": "家业转轨",
        "genres": [("家族年代剧", "室内心理剧"), ("时代剧情", "家庭伦理")],
        "venue_cluster": "old_workshop",
        "macguffins": [
            ("shop_deed", "老字号房契与公证遗嘱", "一纸写着祖传作坊归属的旧契约，面对新式工厂并购报价摇摇欲坠"),
            ("ledger_key", "祖传账柜铜钥匙", "一把只在家族换代时交接的紫铜钥匙，开启的却是意想不到的欠条"),
        ],
        "sound": "堂屋老挂钟缓慢的摆动声与窗外日渐响亮的汽笛",
        "visual": "斑驳的木匾金字与对面新落成厂房的整排亮窗",
        "endings": ["bittersweet_departure", "hard_won_breakthrough", "ironic_twist", "tragic_collision"],
        "prot_tiers": ("middle", "high"),
        "prot_roles": ["老作坊长女/少东", "返乡青年工程师", "家族绸缎庄掌柜", "独立女会计"],
        "antag_roles": ["固守祖业的家族长辈", "趁机低价收购的姻亲大商", "苛刻的家族信托律师"],
        "antag_pressures": [
            "作坊三代心血养活了十几户老伙计，一旦卖掉或改制，全族体面与养老尽失",
            "银行贷款月底到期，只有立刻并入大厂才能替整个家族免去破产清偿",
        ],
        "pivot_roles": [
            ("幼弟/幼妹", "夹在主角的改制蓝图与对手的家族威严之间，手中握有关键一份继承签字"),
            ("跟了三十年的老账房", "看着主角长大，却掌握着对手隐瞒多年的陈年亏空秘密"),
        ],
        "rel_kin_idx": 0,
        "fallback_title": "老匾卸下那一天",
    },
}

# 离线兜底姓名池 (仅当游戏本体目录不可访问、person_names 返回空时启用)
_FALLBACK_NAMES = {
    "east_asian": (
        ["林", "陈", "周", "沈", "顾", "陆", "许", "韩", "郑", "谢", "程", "宋"],
        ["明远", "书衡", "德昌", "景和", "启明", "志诚", "仲卿", "维新"],
        ["素秋", "婉清", "秀兰", "慧芳", "玉珍", "静仪", "桂芬", "明珠"],
    ),
    "islam": (
        ["哈桑", "马哈茂德", "卡里姆", "纳赛尔", "拉希德", "法鲁克", "萨利赫", "塔里克"],
        ["优素福", "易卜拉欣", "奥马尔", "伊斯梅尔", "穆斯塔法", "哈立德"],
        ["莱拉", "法蒂玛", "阿米娜", "萨尔玛", "玛丽亚姆", "娜迪亚"],
    ),
    "french": (
        ["莫罗", "杜邦", "勒菲弗", "洛朗", "贝尔纳", "博蒙", "瓦卢瓦", "布兰查德", "马丁", "德拉克洛瓦", "加尼叶", "勒克莱尔"],
        ["亨利", "儒勒", "安托万", "皮埃尔", "埃米尔", "加布里埃尔", "卢西安", "马塞尔", "夏尔", "奥古斯特"],
        ["卡米尔", "克莱尔", "科莱特", "约瑟芬", "玛德琳", "塞琳", "阿黛尔", "艾洛伊斯", "露西"],
    ),
    "west": (
        ["哈格里夫斯", "克劳福德", "惠特克", "莫雷尔", "科斯特", "卡特赖特", "贝内特", "兰登", "索耶", "米勒", "瓦格纳", "莫罗"],
        ["阿瑟", "爱德华", "托马斯", "亨利", "弗雷德里克", "查尔斯", "沃尔特", "乔治", "马丁", "维克托"],
        ["玛莎", "克拉拉", "艾琳", "海伦", "伊丽莎白", "路易莎", "艾米丽", "诺拉", "夏洛特"],
    ),
}


# ---------------------------------------------------------------------------
# 3. 跨年新鲜度台账读写 (`movie_history.json`)
# ---------------------------------------------------------------------------

def load_movie_history(data_dir):
    """读取 output/<国名>/data/movie_history.json；缺失或损坏返回空列表。"""
    if not data_dir:
        return []
    path = os.path.join(data_dir, "movie_history.json")
    try:
        with open(path, encoding="utf-8") as f:
            obj = json.load(f)
        return obj if isinstance(obj, list) else []
    except (OSError, ValueError):
        return []


def save_movie_history(data_dir, entry):
    """按年份幂等覆写 movie_history.json 中该年份条目（支持 regen 不重复污染）。"""
    if not data_dir or not isinstance(entry, dict):
        return []
    hist = load_movie_history(data_dir)
    yr = entry.get("year")
    hist = [r for r in hist if isinstance(r, dict) and r.get("year") != yr]
    hist.append(entry)
    hist.sort(key=lambda r: int(r.get("year") or 0))
    try:
        os.makedirs(data_dir, exist_ok=True)
        path = os.path.join(data_dir, "movie_history.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(hist, f, ensure_ascii=False, indent=2)
    except OSError:
        pass
    return hist


def history_entry_from_bible(bible, title):
    return {
        "year": bible.year,
        "title": title,
        "medium": bible.medium,
        "conflict_axis": bible.conflict_axis,
        "primary_genre": bible.primary_genre,
        "anchor_state": bible.anchor_state,
        "venue_cluster": bible.venue_cluster_id,
        "protagonist_tier": bible.protagonist_tier,
        "ending_archetype": bible.ending_id,
        "macguffin_id": bible.macguffin_id,
        "cast_names": [c.name for c in bible.cast],
    }


# ---------------------------------------------------------------------------
# 4. 辅助取值与去报表化转译
# ---------------------------------------------------------------------------

def _safe_list(val):
    return val if isinstance(val, list) else []


def _safe_dict(val):
    return val if isinstance(val, dict) else {}


def _clean_text(s):
    return re.sub(r"\s+", " ", str(s or "")).strip()


def _pop_type_zh(raw_type):
    k = str(raw_type or "").strip()
    return J.POP_TYPE_NAMES.get(k, k or "市民")


def _religion_zh(raw_rel):
    k = str(raw_rel or "").strip()
    return J.RELIGION_NAMES.get(k, k or "本地教派")


def _sol_tier_band(sol):
    if not isinstance(sol, (int, float)):
        return "middle"
    if sol < 10:
        return "low"
    if sol < 20:
        return "middle"
    return "high"


def _sol_texture(sol, literacy=None):
    band = J.sol_band(sol) if isinstance(sol, (int, float)) else ""
    tier_desc = {
        "赤贫如洗": "家计捉襟见肘，衣食勉强糊口",
        "拮据度日": "日常精打细算，生计颇为紧巴",
        "温饱尚可": "温饱无虞，精明盘算着月头月尾开销",
        "小康殷实": "小康之家，衣履体面且略有积蓄",
        "富足安乐": "家境优渥，起居讲究排场与体面",
        "豪门奢华": "豪门阔绰，出入体面且广有门路",
    }.get(band, "家境平常，日子按部就班")
    if isinstance(literacy, (int, float)):
        lb = J.literacy_band(literacy)
        if lb:
            tier_desc += f"，识字程度属{lb}"
    return tier_desc


def _recent_window(history, cur_year, max_gap=4):
    """取早于 cur_year 且距今 1..max_gap 年的台账条目（排除同年，保证 regen 幂等）。"""
    out = []
    for r in _safe_list(history):
        if not isinstance(r, dict):
            continue
        ry = r.get("year")
        if not isinstance(ry, (int, float)):
            continue
        gap = int(cur_year) - int(ry)
        if 1 <= gap <= max_gap:
            out.append((gap, r))
    return out


def _decay_factor(recent_rows, field_name, value, schedule):
    """按滑窗距离查衰减系数 (命中多条取最小系数)。"""
    mult = 1.0
    for gap, r in recent_rows:
        if r.get(field_name) == value and gap in schedule:
            mult = min(mult, schedule[gap])
    return mult


def _weighted_choice(rnd, items_with_weights):
    pool = [(k, max(float(w), 0.0001)) for k, w in items_with_weights if w > 0]
    if not pool:
        return items_with_weights[0][0]
    keys = [k for k, _ in pool]
    ws = [w for _, w in pool]
    return rnd.choices(keys, weights=ws, k=1)[0]


# ---------------------------------------------------------------------------
# 5. 冲突轴打分引擎
# ---------------------------------------------------------------------------

def _pick_conflict_axis(rnd, raw, mag, history, year):
    """结合当年真实存档信号与跨年滑窗防重，确定性选出冲突轴。"""
    scores = {k: 1.0 for k in CONFLICT_AXES}
    scores["family_upheaval"] = 1.6

    radicals = raw.get("radicals_pct") or 0
    loyalists = raw.get("loyalists_pct") or 0
    active_laws = set(_safe_list(raw.get("active_laws")))
    enacted = _safe_list(raw.get("laws_enacted"))
    repealed = _safe_list(raw.get("laws_repealed"))
    in_prog = _safe_list(raw.get("laws_in_progress"))
    movements = _safe_list(raw.get("political_movements"))
    wars = [w for w in _safe_list(raw.get("wars")) if isinstance(w, dict) and w.get("player_involved")]
    last_wars = [w for w in _safe_list(raw.get("last_year_wars")) if isinstance(w, dict) and w.get("player_involved")]
    battles = _safe_list(mag.get("battles"))
    player_at_war = bool(mag.get("player_at_war") or wars or battles)

    # 1) 劳资博弈
    if radicals >= 8:
        scores["labor_strike"] += 2.5
    if _safe_list(mag.get("promotions")):
        scores["labor_strike"] += 1.5
    if any("labor" in str(m.get("ideology_key") or m.get("type") or "").lower()
           or "social" in str(m.get("ideology_key") or m.get("name") or "").lower()
           or "工" in str(m.get("name") or "")
           for m in movements if isinstance(m, dict)):
        scores["labor_strike"] += 2.0

    # 2) 宪政风波
    if in_prog or enacted or repealed:
        scores["constitutional_crisis"] += 2.5
    if _safe_dict(raw.get("election")).get("parties"):
        scores["constitutional_crisis"] += 1.8
    if any(isinstance(g, dict) and not J.is_marginal_ig(g) and not g.get("in_government")
           and g.get("approval_state") in ("angry", "unhappy")
           for g in _safe_list(raw.get("interest_groups"))):
        scores["constitutional_crisis"] += 1.2

    # 3) 战地家书
    if player_at_war:
        scores["war_front_and_home"] += 4.5
    elif last_wars:
        scores["war_front_and_home"] += 2.2
    else:
        scores["war_front_and_home"] = 0.25

    # 4) 股市风暴
    sm = _safe_dict(raw.get("stock_market"))
    sm_events = _safe_list(sm.get("events"))
    avg_chg = sm.get("avg_change")
    infl = _safe_dict(raw.get("price_index")).get("inflation")
    if sm_events:
        scores["market_frenzy"] += 3.0
    if isinstance(avg_chg, (int, float)) and abs(avg_chg) >= 5:
        scores["market_frenzy"] += 2.5
    if isinstance(infl, (int, float)) and abs(infl) >= 6:
        scores["market_frenzy"] += 1.5
    if not sm.get("companies") and not _safe_dict(raw.get("trade")).get("exports"):
        scores["market_frenzy"] = 0.3

    # 5) 言论铁幕
    fsl = str(raw.get("free_speech_law") or "")
    if fsl in ("law_outlawed_dissent", "law_censorship"):
        scores["censor_and_press"] += 3.0
        if movements or radicals >= 5:
            scores["censor_and_press"] += 1.5
    else:
        scores["censor_and_press"] = 0.3

    # 6) 大迁徙
    migs = _safe_list(mag.get("migrations")) or _safe_list(raw.get("migrations"))
    if migs:
        scores["frontier_migration"] += 2.6

    # 7) 改信与认同
    convs = _safe_list(mag.get("conversions"))
    pop_c = _safe_list(raw.get("pop_cultures"))
    if convs:
        scores["faith_and_identity"] += 2.8
    elif len(pop_c) >= 2 and (pop_c[0].get("pct") or 100) < 85:
        scores["faith_and_identity"] += 1.5

    # 8) 瘟疫封城 / 公卫危机
    epi = _safe_dict(raw.get("epidemic"))
    heavy_poll = any(
        isinstance(s, dict) and (s.get("pollution_effective") or 0) >= 60
        for s in _safe_list(raw.get("states"))
    )
    if epi.get("active"):
        scores["epidemic_quarantine"] += 5.0
    elif heavy_poll:
        scores["epidemic_quarantine"] += 1.8
    else:
        scores["epidemic_quarantine"] = 0.2

    # 9) 谍战迷局
    if _safe_list(raw.get("rivals")) or _safe_list(raw.get("treaties")) or len(_safe_list(raw.get("pacts"))) >= 3:
        scores["espionage_diplomacy"] += 2.2

    # 10) 奇案审判
    if mag.get("crime") or mag.get("crime_big"):
        scores["crime_and_justice"] += 4.0
    elif raw.get("unemployed_interview"):
        scores["crime_and_justice"] += 1.8

    # 11) 和平市民喜剧 (和平稳定年加权，调和全档基调)
    if not player_at_war and radicals < 10:
        scores["industrial_boom_comedy"] += 2.6
        if loyalists >= 12 or (raw.get("sol") or 0) >= 14:
            scores["industrial_boom_comedy"] += 1.2

    # 12) 家业转轨
    if raw.get("women_law") in ("law_women_own_property", "law_women_in_the_workplace", "law_womens_suffrage"):
        scores["family_upheaval"] += 1.2

    # 跨年滑窗防重衰减
    recent = _recent_window(history, year, max_gap=4)
    axis_sched = {1: 0.08, 2: 0.35, 3: 0.60, 4: 0.80}
    venue_sched = {1: 0.20, 2: 0.50}
    single_state = len(_safe_list(raw.get("states"))) <= 1
    weighted = []
    for k, sc in scores.items():
        mult = _decay_factor(recent, "conflict_axis", k, axis_sched)
        if single_state:
            vc = CONFLICT_AXES[k]["venue_cluster"]
            mult *= _decay_factor(recent, "venue_cluster", vc, venue_sched)
        weighted.append((k, sc * mult))
    return _weighted_choice(rnd, weighted)


# ---------------------------------------------------------------------------
# 6. 主舞台地理锚点锁定 + 时代底色背景包
# ---------------------------------------------------------------------------

def _pick_anchor_location(rnd, axis, raw, mag, history, year):
    """锁定唯一主舞台州与城市 (anchor_state, anchor_hub, anchor_sid)。"""
    capital = _clean_text(raw.get("capital")) or "都城"
    cap_reg = _clean_text(raw.get("capital_region")) or capital
    states = [s for s in _safe_list(raw.get("states")) if isinstance(s, dict) and s.get("name")]
    flavors = _safe_dict(mag.get("state_flavors"))
    recent = _recent_window(history, year, max_gap=2)

    def _hub_for_state(sname):
        for key in ("family_interview", "top_sol_peer", "unemployed_interview"):
            obj = _safe_dict(raw.get(key))
            if obj.get("region_name") == sname and obj.get("hub_name"):
                return obj["hub_name"]
        for pool_k in ("civilians", "elites", "families", "soldiers"):
            for p in _safe_list(mag.get(pool_k)):
                if isinstance(p, dict) and (p.get("state_name") or p.get("state")) == sname and p.get("hub_name"):
                    return p["hub_name"]
        if sname == cap_reg:
            return capital
        return sname

    # 首都锚定型冲突轴
    if axis in ("constitutional_crisis", "market_frenzy", "espionage_diplomacy"):
        return cap_reg, capital

    # 战地锚定
    if axis == "war_front_and_home":
        battles = _safe_list(mag.get("battles"))
        if battles and isinstance(battles[0], dict):
            place = _clean_text(battles[0].get("place"))
            if place:
                return place, capital if place == cap_reg else place

    # 迁徙热点州
    if axis == "frontier_migration":
        migs = _safe_list(mag.get("migrations")) or _safe_list(raw.get("migrations"))
        for m in migs:
            if isinstance(m, dict):
                st = _clean_text(m.get("target_name") or m.get("to_state") or m.get("origin_state"))
                if st:
                    return st, _hub_for_state(st)

    # 疫情/污染州
    if axis == "epidemic_quarantine":
        outbreaks = _safe_list(_safe_dict(raw.get("epidemic")).get("outbreaks"))
        for ob in outbreaks:
            for st in _safe_list(_safe_dict(ob).get("states")):
                nm = _clean_text(_safe_dict(st).get("name") if isinstance(st, dict) else st)
                if nm:
                    return nm, _hub_for_state(nm)
        polluted = sorted(
            [s for s in states if (s.get("pollution_effective") or 0) > 0],
            key=lambda s: -(s.get("pollution_effective") or 0),
        )
        if polluted:
            st = polluted[0]["name"]
            return st, _hub_for_state(st)

    # 常规: 优先从真实访谈州 + 本地州池中按跨年轮换加权择一
    cands = []
    fi = _safe_dict(raw.get("family_interview"))
    if fi.get("region_name"):
        cands.append((fi["region_name"], 3.0))
    peer = _safe_dict(raw.get("top_sol_peer"))
    if peer.get("region_name"):
        cands.append((peer["region_name"], 2.0))
    for fl in flavors.values():
        if isinstance(fl, dict) and fl.get("state"):
            cands.append((fl["state"], 1.5))
    for s in states[:12]:
        cands.append((s["name"], 1.0))

    if not cands:
        return cap_reg, capital

    merged = {}
    for nm, w in cands:
        merged[nm] = max(merged.get(nm, 0.0), w)
    state_sched = {1: 0.30, 2: 0.60}
    weighted = [
        (nm, w * (_decay_factor(recent, "anchor_state", nm, state_sched) if len(merged) > 1 else 1.0))
        for nm, w in merged.items()
    ]
    picked_state = _weighted_choice(rnd, weighted)
    return picked_state, _hub_for_state(picked_state)


def _extract_movement_slogan(raw, rnd):
    """从当年最活跃政治运动提取 1 条真实街头标语（复用 movement_slogans.py）。"""
    moves = [m for m in _safe_list(raw.get("political_movements")) if isinstance(m, dict)]
    if not moves:
        return None
    moves.sort(key=lambda m: -((m.get("radicalism") or 0) + (m.get("support") or 0)))
    top = moves[0]
    mname = _clean_text(top.get("name") or top.get("ideology") or "政治运动")
    try:
        import movement_slogans as MS
        res = MS.movement_slogans(top, raw, max_count=1, seed_tag="movie")
        # movement_slogans 返回 (label, [slogan, ...]) 元组
        if isinstance(res, tuple) and len(res) == 2 and res[1]:
            sl_list = res[1]
            sl = sl_list[0] if isinstance(sl_list, (list, tuple)) else str(sl_list)
            if sl:
                return f"街头活跃着「{mname}」，巷尾传单与墙头可见标语：「{sl}」。"
        elif isinstance(res, list) and res:
            return f"街头活跃着「{mname}」，巷尾传单与墙头可见标语：「{res[0]}」。"
    except Exception:
        pass
    return f"坊间正热议「{mname}」，酒馆与工坊里议论纷纷。"


def _build_world_context(rnd, axis, raw, mag, anchor_state, anchor_hub):
    """提炼 6–8 条去报表化的生活化时代底色。"""
    bullets = []
    govt = _clean_text(raw.get("govt")) or "现行体制"
    ruler_title = _clean_text(raw.get("ruler_title"))
    ruler = _clean_text(raw.get("ruler"))
    rad = raw.get("radicals_pct") or 0
    loy = raw.get("loyalists_pct") or 0
    if rad >= 15:
        mood = "街头怨气暗涌，茶馆与厂房里议论颇多"
    elif rad >= 7:
        mood = "市面表面平静，私下却对时政各有计较"
    elif loy >= 18:
        mood = "市面安稳兴旺，百姓大多感念时局太平"
    else:
        mood = "时局波澜不惊，各行各业按部就班营生"
    head = f"{ruler_title}{ruler}主政下的{govt}" if ruler else govt
    bullets.append(f"政局气压：{head}，{mood}。")

    # 热点法案
    in_prog = _safe_list(raw.get("laws_in_progress"))
    enacted = _safe_list(raw.get("laws_enacted"))
    repealed = _safe_list(raw.get("laws_repealed"))
    bill_line = None
    if in_prog and isinstance(in_prog[0], dict) and in_prog[0].get("law"):
        lname = J.law_zh(str(in_prog[0]["law"]))
        bill_line = f"议会与朝堂焦点：正在激辩《{lname}》的去留，报童满街兜售政论号外。"
    elif enacted:
        lname = J.law_zh(str(enacted[0]))
        bill_line = f"新法落地：本年新颁《{lname}》，各行各业正忙着适应新规矩。"
    elif repealed:
        lname = J.law_zh(str(repealed[0]))
        bill_line = f"旧法废止：《{lname}》新近废除，旧秩序松动带来新的机缘与不安。"
    if bill_line:
        bullets.append(bill_line)

    # 政治运动与标语
    mv_line = _extract_movement_slogan(raw, rnd)
    if mv_line:
        bullets.append(mv_line)

    # 市井钱袋、物价与股市/外贸公司
    infl = _safe_dict(raw.get("price_index")).get("inflation")
    if isinstance(infl, (int, float)) and infl >= 4:
        price_mood = "面包、煤油与房租节节走高，薪水袋显得愈发单薄"
    elif isinstance(infl, (int, float)) and infl <= -3:
        price_mood = "市价回落，商铺纷纷挂牌减价招徕主顾"
    else:
        price_mood = "柴米油盐市价大致平稳，商行精打细算抢占主顾"

    sm = _safe_dict(raw.get("stock_market"))
    companies = [c for c in _safe_list(sm.get("companies")) if isinstance(c, dict) and c.get("name")]
    sm_events = [e for e in _safe_list(sm.get("events")) if isinstance(e, dict)]
    biz_note = ""
    if sm_events:
        ev = sm_events[0]
        cname = _clean_text(ev.get("name") or ev.get("company") or ev.get("target"))
        etype = ev.get("type") or ""
        if cname:
            ev_zh = {"ipo": "挂牌上市", "merger": "并购重组", "delisting": "退市清盘",
                     "crash": "股价重挫"}.get(etype, "行情剧烈震荡")
            biz_note = f"；城中茶余饭后都在谈论「{cname}」{ev_zh}的消息"
    elif companies:
        top_c = max(companies, key=lambda c: abs(c.get("change_pct") or 0))
        cname = _clean_text(top_c.get("name"))
        chg = top_c.get("change_pct") or 0
        dir_zh = "股价连日走俏" if chg >= 0 else "股价承压走低"
        biz_note = f"；商界正紧盯本地实业巨头「{cname}」{dir_zh}的动向"
    else:
        trade = _safe_dict(raw.get("trade"))
        exps = _safe_list(trade.get("exports"))
        if exps and isinstance(exps[0], dict) and exps[0].get("name"):
            biz_note = f"；码头货栈里成批起运的{exps[0]['name']}牵动着全城银根"
    bullets.append(f"市井经济：{price_mood}{biz_note}。")

    # 战事或外交暗流
    battles = [b for b in _safe_list(mag.get("battles")) if isinstance(b, dict)]
    wars = [w for w in _safe_list(raw.get("wars")) if isinstance(w, dict) and w.get("player_involved")]
    if battles:
        b0 = battles[0]
        place = _clean_text(b0.get("place") or "前线")
        atk = _clean_text(_safe_dict(b0.get("attacker")).get("country"))
        dfd = _clean_text(_safe_dict(b0.get("defender")).get("country"))
        pair = f"{atk}与{dfd}" if atk and dfd else "前线战事"
        bullets.append(f"战时阴云：{place}一带正爆发{pair}战事，后方贴满征兵与军需赶工告示。")
    elif wars:
        bullets.append("战时阴云：国家正处战事之中，车站常见送别亲人的家属与来往军邮。")
    else:
        rivals = _safe_list(raw.get("rivals"))
        if rivals:
            r0 = _clean_text(rivals[0].get("name") if isinstance(rivals[0], dict) else rivals[0])
            if r0:
                bullets.append(f"外交暗流：与邻强{r0}关系绷紧，报端常议边防与关税博弈。")
        else:
            bullets.append("对外局势：边疆暂告安宁，商旅与邮船往来如常。")

    # 主舞台州风物与环境
    flavors = _safe_dict(mag.get("state_flavors"))
    st_fl_lines = []
    for fl in flavors.values():
        if isinstance(fl, dict) and fl.get("state") == anchor_state:
            st_fl_lines = [ln for ln in _safe_list(fl.get("lines")) if isinstance(ln, str)]
            break
    if st_fl_lines:
        clean_fl = re.sub(r"^-\s*州情·[^：]+：", "", st_fl_lines[0]).strip()
        bullets.append(f"主舞台风物（{anchor_state}·{anchor_hub}）：{clean_fl}")
    else:
        st_obj = next((s for s in _safe_list(raw.get("states"))
                       if isinstance(s, dict) and s.get("name") == anchor_state), {})
        poll = st_obj.get("pollution_effective") or 0
        air = "工厂烟囱林立、煤烟味常年萦绕街巷" if poll >= 50 else "街巷天光清朗，商市车马往来"
        bullets.append(f"主舞台风物（{anchor_state}·{anchor_hub}）：{air}。")

    # 社会与性别/文化边界
    wlaw = str(raw.get("women_law") or "")
    if wlaw == "law_womens_suffrage":
        women_note = "妇女已获参政与独立营生之权，女职员与女社员频现公共场合"
    elif wlaw in ("law_women_in_the_workplace", "law_women_own_property"):
        women_note = "女性已可持产或外出做工，但宗法旧俗仍时常设下阻力"
    else:
        women_note = "礼俗尚守旧制，女性抛头露面或掌管产业常遭坊间侧目"
    fsl = str(raw.get("free_speech_law") or "")
    speech_note = (
        "，且官府对报刊言论严加审检" if fsl in ("law_outlawed_dissent", "law_censorship")
        else "，报馆与剧社得以自由针砭时弊"
    )
    bullets.append(f"世态风气：{women_note}{speech_note}。")

    return bullets[:8]


# ---------------------------------------------------------------------------
# 7. 同域/同链强关联选角与地道文化命名
# ---------------------------------------------------------------------------

def _sphere_from_culture(culture_key, culture_zh, religion):
    ck = str(culture_key or "").lower()
    cz = str(culture_zh or "")
    rel = str(religion or "").lower()
    if any(k in ck for k in ("han", "manchu", "japanese", "korean", "viet", "yue", "min", "hakka")) or any(
        k in cz for k in ("汉", "满", "大和", "朝鲜", "越", "华", "壮")
    ):
        return "east_asian"
    if rel in ("sunni", "shiite", "ibadi") or any(
        k in ck for k in ("arab", "turkish", "persian", "maghreb", "bedouin", "egypt")
    ):
        return "islam"
    if any(k in ck for k in ("french", "occitan", "francoprovencal", "breton", "wallonian")) or any(
        k in cz for k in ("法兰西", "法语", "欧西坦", "布列塔尼", "瓦隆")
    ):
        return "french"
    return "west"


def _split_surname(full_name, sphere):
    """提取姓氏（中文取首字，西式取·后姓氏），用于亲属同姓/非亲属异姓控制。"""
    s = str(full_name or "").strip()
    if not s:
        return ""
    if "·" in s:
        return s.split("·")[-1]
    if sphere == "east_asian" and len(s) >= 2:
        return s[0]
    parts = s.split()
    return parts[-1] if len(parts) > 1 else s


def _split_given(full_name, sphere):
    """提取名字部分（防同剧角色撞名）。"""
    s = str(full_name or "").strip()
    if not s:
        return ""
    if "·" in s:
        return s.split("·")[0]
    if sphere == "east_asian" and len(s) >= 2:
        return s[1:]
    parts = s.split()
    return parts[0] if len(parts) > 1 else s


def _generate_person_name(seed, culture_key, culture_zh, religion, gender,
                          banned_names, banned_surnames, banned_givens=None,
                          fixed_surname=None):
    """优先调用 journal_save.person_names，缺失游戏目录时回退内置文化姓名池。"""
    sphere = _sphere_from_culture(culture_key, culture_zh, religion)
    bg = banned_givens if banned_givens is not None else set()
    # 尝试调用项目真实姓名库
    try:
        import journal_save as JS
        ck = culture_key
        if not ck and culture_zh:
            ck = JS.culture_key_from_zh(culture_zh)
        if ck:
            for attempt in range(10):
                nm_map = JS.person_names(
                    f"{seed}|a{attempt}",
                    [("角色", ck)],
                    genders={"角色": gender},
                    fixed_last=fixed_surname,
                )
                cand = (nm_map or {}).get("角色")
                if not cand:
                    break
                sn = _split_surname(cand, sphere)
                gv = _split_given(cand, sphere)
                if cand in banned_names or (gv and gv in bg):
                    continue
                if not fixed_surname and sn and sn in banned_surnames:
                    continue
                return cand
    except Exception:
        pass

    # 离线确定性文化兜底池
    rnd = random.Random(f"fallback|{seed}|{gender}|{fixed_surname or ''}")
    surnames, males, females = _FALLBACK_NAMES.get(sphere, _FALLBACK_NAMES["west"])
    givens = females if gender == "female" else males
    for _ in range(40):
        sn = fixed_surname or rnd.choice(surnames)
        if not fixed_surname and sn in banned_surnames:
            continue
        gv = rnd.choice(givens)
        if gv in bg:
            continue
        cand = f"{sn}{gv}" if sphere == "east_asian" else f"{gv}·{sn}"
        if cand not in banned_names:
            return cand
    sn = fixed_surname or surnames[0]
    gv = next((g for g in givens if g not in bg), givens[0])
    return f"{sn}{gv}" if sphere == "east_asian" else f"{gv}·{sn}"


def _sample_culture_and_sol(raw, mag, anchor_state, want_tiers):
    """从主舞台州采样真实人物背景 (culture, culture_key, religion, sol, literacy, workplace)。"""
    pool = []
    for k in ("family_interview", "top_sol_peer", "unemployed_interview"):
        obj = _safe_dict(raw.get(k))
        if obj:
            pool.append({
                "state": obj.get("region_name"),
                "culture": obj.get("culture"),
                "culture_key": obj.get("culture_key"),
                "religion": obj.get("religion"),
                "sol": obj.get("sol") or obj.get("wealth"),
                "literacy": obj.get("literacy_pct"),
                "workplace": obj.get("workplace"),
            })
    for pk in ("civilians", "families", "elites", "soldiers"):
        for p in _safe_list(mag.get(pk)):
            if isinstance(p, dict):
                pool.append({
                    "state": p.get("state_name") or p.get("state"),
                    "culture": p.get("culture"),
                    "culture_key": p.get("culture_key"),
                    "religion": p.get("religion"),
                    "sol": p.get("sol"),
                    "literacy": p.get("literacy_pct"),
                    "workplace": p.get("workplace"),
                })

    same_state = [x for x in pool if x.get("state") == anchor_state]
    candidates = same_state or pool
    tier_match = [x for x in candidates if _sol_tier_band(x.get("sol")) in want_tiers]
    picked = (tier_match or candidates or [None])[0]
    if picked:
        return picked

    # 稀疏降级: 取主舞台州主体文化或国家主体文化
    st_obj = next((s for s in _safe_list(raw.get("states"))
                   if isinstance(s, dict) and s.get("name") == anchor_state), {})
    prim = _safe_list(raw.get("primary_cultures"))
    cul = _clean_text(st_obj.get("top_culture") or (prim[0] if prim else "") or "本地居民")
    return {
        "state": anchor_state,
        "culture": cul,
        "culture_key": None,
        "religion": raw.get("religion") or "",
        "sol": raw.get("sol") or 12,
        "literacy": None,
        "workplace": None,
    }


def _build_cast_and_relations(rnd, axis, raw, mag, anchor_state, anchor_hub, history, year):
    """构建同域/同链 3 人强关联三角人物网，返回 (cast_list, edges_list, prot_tier)。"""
    spec = CONFLICT_AXES[axis]
    player = _clean_text(raw.get("player_full") or raw.get("player") or "本国")

    # 最近 5 年已用全名进入黑名单
    banned_names = set()
    for _gap, r in _recent_window(history, year, max_gap=5):
        banned_names.update(_safe_list(r.get("cast_names")))
    banned_surnames = set()
    banned_givens = set()

    # 1) 主角
    prot_sample = _sample_culture_and_sol(raw, mag, anchor_state, spec["prot_tiers"])
    prot_gender = "female" if (axis in ("family_upheaval", "epidemic_quarantine") and rnd.random() < 0.5) else (
        "female" if rnd.random() < 0.3 else "male"
    )
    prot_name = _generate_person_name(
        f"{year}|{player}|{axis}|prot",
        prot_sample.get("culture_key"), prot_sample.get("culture"),
        prot_sample.get("religion"), prot_gender,
        banned_names, banned_surnames, banned_givens,
    )
    prot_sphere = _sphere_from_culture(
        prot_sample.get("culture_key"), prot_sample.get("culture"), prot_sample.get("religion")
    )
    prot_surname = _split_surname(prot_name, prot_sphere)
    prot_given = _split_given(prot_name, prot_sphere)
    banned_names.add(prot_name)
    if prot_surname:
        banned_surnames.add(prot_surname)
    if prot_given:
        banned_givens.add(prot_given)

    prot_role = rnd.choice(spec["prot_roles"])
    wp = _clean_text(prot_sample.get("workplace"))
    prot_loc = f"{anchor_hub}{wp}的{prot_role}" if wp and axis in ("labor_strike", "family_upheaval") else f"{anchor_hub}{prot_role}"
    prot_tier = _sol_tier_band(prot_sample.get("sol"))
    prot_age = rnd.choice(["二十八岁上下", "三十四岁", "三十九岁", "四十二岁"])
    prot = CastMember(
        slot="protagonist",
        role_label="主角",
        name=prot_name,
        age_band=prot_age,
        identity=prot_loc,
        culture=_clean_text(prot_sample.get("culture") or "本地"),
        religion=_religion_zh(prot_sample.get("religion")),
        life_texture=_sol_texture(prot_sample.get("sol"), prot_sample.get("literacy")),
        want=f"在{anchor_hub}这场{spec['name']}风波里护住身边人的生计、公道或体面底线",
        leverage="手里握有能撬动局面的关键线索或人证，但自身处境也受制于时局与家计",
        gender=prot_gender,
        tier_band=prot_tier,
    )

    # 2) 核心对手 (优先绑定真实在野/执政集团或同城实权人物，强注入现实困境，绝不脸谱化)
    antag_role = rnd.choice(spec["antag_roles"])
    antag_pressure = rnd.choice(spec["antag_pressures"])
    antag_cul = prot.culture
    antag_ck = prot_sample.get("culture_key")
    antag_rel = prot_sample.get("religion")
    antag_name = None

    # 宪政/谍战/言论轴可吸收真实利益集团领袖（保持同国政坛真实感）
    if axis in ("constitutional_crisis", "censor_and_press") and _safe_list(raw.get("interest_groups")):
        igs = [g for g in _safe_list(raw.get("interest_groups"))
               if isinstance(g, dict) and not J.is_marginal_ig(g)
               and g.get("leader_name") and g["leader_name"] not in banned_names]
        if igs:
            g0 = rnd.choice(igs[:4])
            antag_name = _clean_text(g0["leader_name"])
            ig_zh = J.ig_zh(g0.get("name"), g0.get("definition"))
            antag_role = f"{ig_zh}{antag_role}"
            antag_cul = _clean_text(g0.get("leader_culture") or antag_cul)

    if not antag_name:
        antag_name = _generate_person_name(
            f"{year}|{player}|{axis}|antag",
            antag_ck, antag_cul, antag_rel, "male",
            banned_names, banned_surnames, banned_givens,
        )
    banned_names.add(antag_name)
    antag_sp = _sphere_from_culture(antag_ck, antag_cul, antag_rel)
    antag_sn = _split_surname(antag_name, antag_sp)
    antag_gv = _split_given(antag_name, antag_sp)
    if antag_sn:
        banned_surnames.add(antag_sn)
    if antag_gv:
        banned_givens.add(antag_gv)

    antag_sol = max(float(prot_sample.get("sol") or 12) + 8, 18)
    antag = CastMember(
        slot="antagonist",
        role_label="对手",
        name=antag_name,
        age_band=rnd.choice(["四十五岁", "五十一岁", "五十六岁"]),
        identity=f"{anchor_hub}{antag_role}",
        culture=antag_cul,
        religion=_religion_zh(antag_rel),
        life_texture=_sol_texture(antag_sol),
        want=f"在期限截止前按既定规矩平息或收口{spec['name']}局面",
        leverage=f"现实死局：{antag_pressure}",
        gender="male",
        tier_band="high",
    )

    # 3) 夹心关键配角 (Pivot — 必须同时牵连主角与对手；若为亲属则自动同姓)
    pivot_idx = rnd.randrange(len(spec["pivot_roles"]))
    pivot_role, pivot_bind = spec["pivot_roles"][pivot_idx]
    is_kin = (pivot_idx == spec.get("rel_kin_idx"))
    pivot_gender = "female" if any(t in pivot_role for t in ("妹", "女", "母", "妻", "姑")) else (
        "male" if any(t in pivot_role for t in ("兄", "弟", "父", "叔", "舅", "夫", "伯")) else "female"
    )
    kin_surname = prot_surname if (is_kin and prot_surname) else None
    # 若与对手为父女/姻亲关系（市民喜剧轴）则随对手姓
    if is_kin and "对手" in pivot_bind and "掌上明珠" in pivot_bind and antag_sn:
        kin_surname = antag_sn

    pivot_name = _generate_person_name(
        f"{year}|{player}|{axis}|pivot",
        prot_sample.get("culture_key"), prot_sample.get("culture"),
        prot_sample.get("religion"), pivot_gender,
        banned_names, banned_surnames, banned_givens,
        fixed_surname=kin_surname,
    )
    banned_names.add(pivot_name)
    role_bind_txt = f"{pivot_role}{pivot_bind}"
    if any(k in role_bind_txt for k in ("老", "长辈", "叔", "舅", "姑", "师长", "三十年的")):
        pivot_age = rnd.choice(["五十岁上下", "五十五岁", "五十八岁"])
    elif any(k in role_bind_txt for k in ("妹", "幼", "学徒", "未婚妻", "女儿", "侄")):
        pivot_age = rnd.choice(["二十二岁", "二十五岁", "二十七岁"])
    else:
        pivot_age = rnd.choice(["三十二岁", "三十七岁", "四十二岁"])
    pivot = CastMember(
        slot="pivot",
        role_label="关键配角",
        name=pivot_name,
        age_band=pivot_age,
        identity=f"{anchor_hub}{pivot_role}",
        culture=prot.culture,
        religion=prot.religion,
        life_texture=_sol_texture(prot_sample.get("sol")),
        want="在两头为难的夹缝中尽量保住双方颜面与自己安稳，最终被迫亮出真正立场",
        leverage=pivot_bind,
        gender=pivot_gender,
        tier_band=prot_tier,
    )

    edges = [
        f"{prot.name} ↔ {antag.name}（核心交锋）：同处{anchor_hub}，围绕{spec['name']}针锋相对；{antag.name}背负现实死限，{prot.name}寸步难退。",
        f"{pivot.name} ↔ {prot.name}（情感/利益牵绊）：{pivot_bind}。",
        f"{pivot.name} ↔ {antag.name}（制约/共生杠杆）：{pivot.name}握有足以左右{antag.name}成败的一环，也受其权势或规矩牵制。",
    ]
    return [prot, antag, pivot], edges, prot_tier


# ---------------------------------------------------------------------------
# 8. 构建完整 StoryBible
# ---------------------------------------------------------------------------

def build_story_bible(raw, mag=None, history=None, seed=None):
    """主入口: raw_<年>.json + 可选 magazine_data_<年>.json → StoryBible。"""
    raw = _safe_dict(raw)
    mag = _safe_dict(mag)
    if "data" in mag and isinstance(mag["data"], dict) and "state_flavors" in mag["data"]:
        mag = mag["data"]
    history = _safe_list(history)

    year = int(raw.get("year") or 1836)
    country = _clean_text(raw.get("player_full") or raw.get("player") or "本国")
    currency = _clean_text(raw.get("currency") or J.DEFAULT_CURRENCY)
    tech_keys = _safe_list(raw.get("tech_keys"))

    rnd = random.Random(f"{seed if seed is not None else year}|{country}|movie_v2")
    medium = detect_medium(year, tech_keys)
    mspec = MEDIUM_SPECS[medium]
    axis = _pick_conflict_axis(rnd, raw, mag, history, year)
    aspec = CONFLICT_AXES[axis]

    recent = _recent_window(history, year, max_gap=2)
    genre_cands = [
        (pair, _decay_factor(recent, "primary_genre", pair[0], {1: 0.25, 2: 0.55}))
        for pair in aspec["genres"]
    ]
    primary_genre, secondary_genre = _weighted_choice(rnd, genre_cands)

    anchor_state, anchor_hub = _pick_anchor_location(rnd, axis, raw, mag, history, year)
    world_ctx = _build_world_context(rnd, axis, raw, mag, anchor_state, anchor_hub)
    artifacts_line = build_artifacts_line(tech_keys, year)
    cast, edges, prot_tier = _build_cast_and_relations(
        rnd, axis, raw, mag, anchor_state, anchor_hub, history, year
    )

    vc_id = aspec["venue_cluster"]
    vc = VENUE_CLUSTERS[vc_id]
    raw_locs = vc["stage"] if medium == "stage" else vc["screen"]
    locations = [
        f"私密空间 · {anchor_hub}{raw_locs[0]}（人物吐露隐衷、暴露软肋之处）",
        f"公共空间 · {anchor_hub}{raw_locs[1]}（消息流转、偶遇试探与暗流交汇之处）",
        f"决战空间 · {anchor_hub}{raw_locs[2]}（规矩落地、三方正面摊牌与最终决断之处）",
    ]

    mac_id, mac_name, mac_role = rnd.choice(aspec["macguffins"])

    end_cands = [
        (eid, _decay_factor(recent, "ending_archetype", eid, {1: 0.20, 2: 0.50}))
        for eid in aspec["endings"]
    ]
    ending_id = _weighted_choice(rnd, end_cands)
    ending_label, ending_desc = ENDINGS[ending_id]

    p, a, c = cast[0], cast[1], cast[2]
    beats = [
        f"在{anchor_hub}{raw_locs[0]}落地时代气息与{p.name}的日常处境，「{mac_name}」首次露面并点明其利害分量。",
        f"本年{aspec['name']}风波骤然砸落，{a.name}带着期限压力现身与{p.name}正面交锋，倒计时就此启动。",
        f"在{anchor_hub}{raw_locs[1]}，{p.name}试探并争取{c.name}相助，{a.name}动用手中筹码步步施压。",
        f"隐藏内情或时局急转曝光，「{mac_name}」易主或显现出人意料的破绽，原定计划彻底失效。",
        f"{c.name}陷入两难被迫亮明立场，{p.name}被逼至退无可退的悬崖边缘。",
        f"三人在{anchor_hub}{raw_locs[2]}正面亮底，围绕「{mac_name}」完成终极博弈，所有潜台词揭晓。",
        f"{ending_desc}尾声以「{aspec['sound']}」与「{aspec['visual']}」的变奏收束全剧。",
    ]

    one_liner = (
        f"{year}年{anchor_hub}{aspec['name']}风波骤起，{p.identity}{p.name}"
        f"围绕「{mac_name}」与{a.identity}{a.name}正面交锋，夹在中间的{c.name}成为决定结局的关键砝码。"
    )

    return StoryBible(
        year=year,
        country_name=country,
        currency=currency,
        medium=medium,
        medium_label=mspec["label"],
        medium_subtitle=mspec["subtitle"],
        censorship_tag=censorship_note(raw.get("free_speech_law")),
        conflict_axis=axis,
        conflict_name=aspec["name"],
        primary_genre=primary_genre,
        secondary_genre=secondary_genre,
        conflict_one_liner=one_liner,
        anchor_state=anchor_state,
        anchor_hub=anchor_hub,
        venue_cluster_id=vc_id,
        target_scenes=mspec["target_scenes"],
        act_scene_counts=mspec["act_counts"],
        world_context=world_ctx,
        artifacts_line=artifacts_line,
        cast=cast,
        relationship_edges=edges,
        locations=locations,
        macguffin_id=mac_id,
        macguffin_name=mac_name,
        macguffin_role=mac_role,
        sound_motif=aspec["sound"],
        visual_motif=aspec["visual"],
        beats=beats,
        ending_id=ending_id,
        ending_label=ending_label,
        ending_desc=ending_desc,
        fallback_title=aspec["fallback_title"],
        protagonist_tier=prot_tier,
    )


# ---------------------------------------------------------------------------
# 8B. 互动工坊：玩家自定义配方 × 当年历史锚点 → StoryBible
# ---------------------------------------------------------------------------

_SETTING_SUBSPOTS = {
    "s_salon": ("宅邸偏厅书房", "水晶灯沙龙会客厅", "二楼密谈露台"),
    "s_factory": ("工厂二楼账房", "厂区大门口茶座", "蒸汽锅炉房与经理室"),
    "s_exchange": ("经纪人窄寓书桌", "交易所报价牌长廊", "财团董事局密室"),
    "s_parliament": ("议员私宅书房", "议会走廊咖啡座", "表决偏厅与旁听廊"),
    "s_harbor": ("码头客栈阁楼", "轮船货棚茶摊", "港务稽查与关防大厅"),
    "s_frontline": ("后方家宅厨房", "运兵火车站月台", "战地司令部值班室"),
    "s_frontier": ("垦荒木屋灯下", "驿站杂货酒馆", "垦殖署与土地登记堂"),
    "s_colony": ("港埠旅馆凉台", "商站货栈集市", "总督府议事厅"),
    "s_manor": ("老宅旧书房", "葡萄园石桥茶亭", "庄园宴会厅与公证室"),
    "s_press": ("地下排字油墨间", "报童聚集的街角书店", "新闻审检署讯问室"),
    "s_train": ("头等卧铺包厢", "餐车长廊吧台", "车尾行李车厢"),
    "s_opera": ("剧院化妆后台", "剧场包厢穿堂", "主舞台聚光幕后"),
    "s_slum": ("窄巷阁楼租屋", "街口小酒馆与洗衣场", "巡捕房值班讯问室"),
    "s_quarantine": ("诊所药柜值班室", "药材货栈外窗", "铁栅封锁的检疫哨所"),
    "s_parish": ("教区学堂旧屋", "街坊茶铺市集", "修道院礼堂与登记室"),
    "s_consulate": ("译员顶楼寓所", "使馆酒会大厅", "领事馆密电室"),
    "s_lab": ("实验台铜仪阁楼", "大学石廊演讲厅", "学院评审密议室"),
    "s_mine": ("矿工矮屋灯下", "矿口铁轨工棚", "矿务局调度室与深井口"),
    "s_court": ("律师窄室书桌", "当铺与街角证人茶馆", "巡回法庭审判厅"),
    "s_castle": ("古堡东翼旧卧房", "壁炉长廊大厅", "塔楼密室与钟楼"),
}

_STRUCTURE_GUIDES = {
    "st_classic": "按起承转合线性推进三幕，层层累加危机并在第三幕正面决断。",
    "st_flashback": "第一幕开场先定格高潮瞬间的悬念画面，随后倒叙回到风波起点，逐步逼近并超越开场一刻。",
    "st_parallel": "前两幕以双线交替推进主角与对手（或两处空间）的行动，第三幕让两条线索猛然碰撞交汇。",
    "st_countdown": "全剧压缩在天明前或表决前的同一昼夜密闭时段内，场次头标注清晰时刻，营造步步紧逼的实时倒计时。",
    "st_rashomon": "围绕核心事件在各幕切换主角、对手与配角的陈述与视角，逐步剥落谎言、拼出令人震动的全貌。",
    "st_trial": "以当堂质证或念读书信作为主干框架，穿插回忆场次与当下现场交锋，虚实呼应推向真相。",
    "st_playinplay": "借排演剧目或戏台演出映射戏外真实时局，让台上戏词与台下博弈形成辛辣双关。",
    "st_journey": "随列车停靠或航程一站站推进，在相对封闭的移动空间里逐一揭开众人秘密并迎来终点对决。",
}

_SETTING_MOTIFS = {
    "s_parliament": ("议事厅表决钟声与走廊急促皮鞋声", "庄严石柱廊下与被雨打湿的街头传单"),
    "s_exchange": ("交易所开市铜铃与纸票翻动声", "漫天作废报价单与锃亮怀表链"),
    "s_factory": ("厂区交班汽笛与沉闷机器震动", "沾满机油的工装袖口与雪白资方告示"),
    "s_press": ("手摇印机规律咔哒声与急促敲门声", "黑亮铅字墨痕与朱红查封条"),
    "s_frontline": ("远处运兵列车汽笛与雨夜巡逻靴声", "崭新征兵布告与褪色全家旧影"),
    "s_quarantine": ("铁栅锁链碰响与夜巡摇铃声", "苍白药纱与昏黄油灯光晕"),
    "s_salon": ("沙龙钢琴圆舞曲与水晶杯轻碰声", "华丽缎面礼服与暗处紧攥的密信"),
    "s_opera": ("乐池定音鼓声与幕布升降绳索声", "聚光灯下的浓妆与后台斑驳木架"),
    "s_train": ("铁轨节律撞击声与穿夜蒸汽长鸣", "车窗掠过的寒夜灯火与紧锁包厢门"),
    "s_consulate": ("电报机嘀嗒声与酒会低语笑声", "水晶吊灯辉光与暗格里的数字密文"),
    "s_harbor": ("远洋轮船低沉汽笛与铁链拖曳声", "潮湿雾气里的绳缆与塞满旧衣的藤箱"),
    "s_court": ("法庭木槌清脆敲响与旁听席低声骚动", "冷峻法台天平与颤抖的手写证词"),
    "s_castle": ("寒风穿过长廊的呜咽与老挂钟报时", "摇曳烛影与尘封蜡封的旧纹章"),
}


def build_custom_story_bible(raw, mag=None, recipe=None, history=None, seed=None):
    """依据玩家互动工坊所选配方 + 当年 V3 存档数据构建定制 StoryBible。"""
    import movie_catalog as MC

    raw = _safe_dict(raw)
    mag = _safe_dict(mag)
    if "data" in mag and isinstance(mag["data"], dict) and "state_flavors" in mag["data"]:
        mag = mag["data"]
    history = _safe_list(history)

    cat = MC.load_catalog()
    by_id = cat["_by_id"]
    year_ctx = MC.extract_year_studio_context(raw, mag)
    norm = MC.normalize_recipe(recipe, year_ctx=year_ctx)
    eval_res = MC.evaluate_recipe(norm, year_ctx=year_ctx)

    year = year_ctx["year"]
    country = year_ctx["country_name"]
    currency = year_ctx["currency"]
    tech_keys = _safe_list(raw.get("tech_keys"))

    # 确定性种子：包含配方指纹，让同一配方预览与生成人物一致，换配方则换新卡司
    fp = json.dumps(norm, ensure_ascii=False, sort_keys=True)
    rnd = random.Random(f"{seed if seed is not None else year}|{country}|custom|{fp}")

    med = norm["medium_override"] if norm["medium_override"] in MEDIUM_SPECS else detect_medium(year, tech_keys)
    mspec = MEDIUM_SPECS[med]

    # 1. 类型与配比
    genres = norm["genres"] or [{"id": "g_drama", "pct": 100}]
    g_names = [by_id[g["id"]]["name"] for g in genres if g["id"] in by_id]
    primary_genre = g_names[0] if g_names else "正剧"
    secondary_genre = g_names[1] if len(g_names) > 1 else primary_genre
    genre_mix_label = " / ".join(
        f"{by_id[g['id']]['name']} {g['pct']}%" for g in genres if g["id"] in by_id
    ) if len(genres) > 1 else primary_genre

    # 2. 主舞台州与城邑
    st_map = {s["name"]: s for s in year_ctx.get("states", [])}
    chosen_st = st_map.get(norm["anchor_state"]) or (year_ctx["states"][0] if year_ctx.get("states") else None)
    anchor_state = chosen_st["name"] if chosen_st else _clean_text(raw.get("capital_region") or "都城")
    anchor_hub = chosen_st["hub"] if chosen_st else _clean_text(raw.get("capital") or anchor_state)

    # 3. 时代底色：基础政局/世态 + 玩家勾选的当年真实事件（若全未勾选则自动保留前两条当年热点）
    world_ctx = []
    govt = year_ctx["govt"]
    rad = raw.get("radicals_pct") or 0
    loy = raw.get("loyalists_pct") or 0
    if rad >= 15:
        mood = "街头怨气暗涌，茶馆与厂房议论颇多"
    elif rad >= 7:
        mood = "市面表面平静，私下对时政各有计较"
    elif loy >= 18:
        mood = "市面安稳兴旺，百姓大多感念太平"
    else:
        mood = "时局波澜不惊，各行各业照常营生"
    ruler_title = _clean_text(raw.get("ruler_title"))
    ruler = _clean_text(raw.get("ruler"))
    head = f"{ruler_title}{ruler}主政下的{govt}" if ruler else govt
    world_ctx.append(f"政局气压：{head}，{mood}。")

    ev_by_id = {e["id"]: e for e in year_ctx.get("events", [])}
    chosen_ev_ids = list(norm.get("year_events") or [])
    if not chosen_ev_ids:
        chosen_ev_ids = [e["id"] for e in year_ctx.get("events", []) if e.get("default_checked")][:2]
        if not chosen_ev_ids:
            chosen_ev_ids = [e["id"] for e in year_ctx.get("events", [])][:2]
    for eid in chosen_ev_ids:
        ev_obj = ev_by_id.get(eid)
        if ev_obj:
            world_ctx.append(f"{ev_obj['badge']}（{ev_obj['title']}）：{ev_obj['detail']}")

    if chosen_st and chosen_st.get("flavor"):
        world_ctx.append(f"主舞台风物（{anchor_state}·{anchor_hub}）：{chosen_st['flavor']}")

    # 世态与审检语境
    wlaw = str(raw.get("women_law") or "")
    if wlaw == "law_womens_suffrage":
        women_note = "妇女已获参政与独立营生之权，女职员与女社员频现公共场合"
    elif wlaw in ("law_women_in_the_workplace", "law_women_own_property"):
        women_note = "女性已可持产或外出做工，宗法旧俗仍在暗中拉锯"
    else:
        women_note = "礼俗尚守旧制，女性抛头露面或掌管产业常遭坊间侧目"
    censor_info = eval_res["censorship"]
    world_ctx.append(f"世态与言论风气：{women_note}；{censor_info['message']}。")

    # 4. 选角与人物关系网（严格落实现有原型 + 当年地道文化姓名 + 勾选真实人物）
    prot_el = by_id.get(norm["protagonist"]) or by_id["p_journalist"]
    antag_el = by_id.get(norm["antagonist"]) or by_id["a_bureaucrat"]
    supp_els = [by_id[eid] for eid in (norm["supporting"] or []) if eid in by_id]
    if not supp_els:
        supp_els = [by_id["c_newsboy"]]

    fig_by_id = {f["id"]: f for f in year_ctx.get("figures", [])}
    chosen_figs = [fig_by_id[fid] for fid in (norm.get("year_figures") or []) if fid in fig_by_id]
    leader_figs = [f for f in chosen_figs if f.get("kind") == "leader"]
    ruler_figs = [f for f in chosen_figs if f.get("kind") == "ruler"]
    if ruler_figs:
        rf = ruler_figs[0]
        world_ctx.append(f"庙堂人物映照：{rf['label']}的态度与动向成为全城议论与人物博弈的重要参照。")

    banned_names = set()
    for _gap, r in _recent_window(history, year, max_gap=5):
        banned_names.update(_safe_list(r.get("cast_names")))
    banned_surnames = set()
    banned_givens = set()

    prot_traits = set(prot_el.get("traits") or [])
    want_tiers = ("low", "middle") if (prot_traits & {"working_class", "social", "frontier"}) else (
        ("high", "middle") if (prot_traits & {"high_society", "finance"}) else ("middle",)
    )
    prot_sample = _sample_culture_and_sol(raw, mag, anchor_state, want_tiers)
    prot_gender = "female" if (prot_el["id"] == "p_suffragette" or rnd.random() < 0.35) else "male"
    prot_name = _generate_person_name(
        f"{year}|{country}|custom|{prot_el['id']}|prot",
        prot_sample.get("culture_key"), prot_sample.get("culture"),
        prot_sample.get("religion"), prot_gender,
        banned_names, banned_surnames, banned_givens,
    )
    prot_sp = _sphere_from_culture(prot_sample.get("culture_key"), prot_sample.get("culture"), prot_sample.get("religion"))
    prot_sn = _split_surname(prot_name, prot_sp)
    prot_gv = _split_given(prot_name, prot_sp)
    banned_names.add(prot_name)
    if prot_sn:
        banned_surnames.add(prot_sn)
    if prot_gv:
        banned_givens.add(prot_gv)

    prot_tier = _sol_tier_band(prot_sample.get("sol"))
    prot = CastMember(
        slot="protagonist",
        role_label="主角",
        name=prot_name,
        age_band=rnd.choice(["二十七岁", "三十二岁", "三十七岁", "四十一岁"]),
        identity=f"{anchor_hub}{prot_el['name']}",
        culture=_clean_text(prot_sample.get("culture") or "本地"),
        religion=_religion_zh(prot_sample.get("religion")),
        life_texture=_sol_texture(prot_sample.get("sol"), prot_sample.get("literacy")),
        want=f"{prot_el['desc']}，在{year}年{anchor_hub}的变局中竭力守住所信与所爱",
        leverage="握有撬动局势的关键线索或筹码，自身也受制于时局压力与切身软肋",
        gender=prot_gender,
        tier_band=prot_tier,
    )

    # 核心对手（优先接纳玩家勾选的第 1 位真实利益集团领袖）
    antag_cul = prot.culture
    antag_rel = prot_sample.get("religion")
    antag_ck = prot_sample.get("culture_key")
    if leader_figs and antag_el["id"] != "a_calamity":
        lf0 = leader_figs.pop(0)
        antag_name = lf0["name"]
        antag_identity = f"{anchor_hub}{lf0['ig']}领袖兼{antag_el['name']}"
        antag_cul = lf0.get("culture") or antag_cul
    else:
        antag_name = _generate_person_name(
            f"{year}|{country}|custom|{antag_el['id']}|antag",
            antag_ck, antag_cul, antag_rel, "male",
            banned_names, banned_surnames, banned_givens,
        )
        antag_identity = f"{anchor_hub}{antag_el['name']}"
    banned_names.add(antag_name)
    antag_sp = _sphere_from_culture(antag_ck, antag_cul, antag_rel)
    if _split_surname(antag_name, antag_sp):
        banned_surnames.add(_split_surname(antag_name, antag_sp))
    if _split_given(antag_name, antag_sp):
        banned_givens.add(_split_given(antag_name, antag_sp))

    antag_sol = max(float(prot_sample.get("sol") or 12) + 8, 18)
    antag = CastMember(
        slot="antagonist",
        role_label="对手",
        name=antag_name,
        age_band=rnd.choice(["四十四岁", "四十九岁", "五十五岁"]),
        identity=antag_identity,
        culture=antag_cul,
        religion=_religion_zh(antag_rel),
        life_texture=_sol_texture(antag_sol),
        want=f"{antag_el['desc']}，力图在期限之前按自身规矩与利益彻底收口",
        leverage="背负上峰死限、同业倾轧或家族存亡的现实压力，进退维谷之下步步紧逼",
        gender="male",
        tier_band="high",
    )

    cast = [prot, antag]
    edges = [
        f"{prot.name} ↔ {antag.name}（核心对抗）：同处{anchor_hub}，围绕核心事件针锋相对，双方皆有难以退让的现实重压。",
    ]

    # 关键配角（1–3 名，含玩家勾选的第 2 位真实政要领袖）
    for idx, sel in enumerate(supp_els[:3]):
        s_name_txt = sel["name"]
        s_gender = "female" if any(k in s_name_txt for k in ("美人", "女仆", "恋人")) else (
            "male" if any(k in s_name_txt for k in ("工头", "报童", "军官", "律师", "议员")) else (
                "female" if idx % 2 == 0 else "male"
            )
        )
        if leader_figs and idx == 0:
            lf1 = leader_figs.pop(0)
            s_person = lf1["name"]
            s_identity = f"{anchor_hub}{lf1['ig']}要员（{s_name_txt}）"
            s_cul = lf1.get("culture") or prot.culture
        else:
            s_person = _generate_person_name(
                f"{year}|{country}|custom|{sel['id']}|supp{idx}",
                prot_sample.get("culture_key"), prot_sample.get("culture"),
                prot_sample.get("religion"), s_gender,
                banned_names, banned_surnames, banned_givens,
            )
            s_identity = f"{anchor_hub}{s_name_txt}"
            s_cul = prot.culture
        banned_names.add(s_person)
        ssp = _sphere_from_culture(prot_sample.get("culture_key"), s_cul, prot_sample.get("religion"))
        if _split_surname(s_person, ssp):
            banned_surnames.add(_split_surname(s_person, ssp))
        if _split_given(s_person, ssp):
            banned_givens.add(_split_given(s_person, ssp))

        if any(k in s_name_txt for k in ("老", "长辈", "导师")):
            s_age = rnd.choice(["五十一岁", "五十六岁"])
        elif any(k in s_name_txt for k in ("报童", "女仆", "恋人")):
            s_age = rnd.choice(["十九岁", "二十三岁", "二十六岁"])
        else:
            s_age = rnd.choice(["三十一岁", "三十六岁", "四十二岁"])

        role_lbl = "关键配角" if idx == 0 else f"配角{idx + 1}"
        member = CastMember(
            slot=f"supporting_{idx}",
            role_label=role_lbl,
            name=s_person,
            age_band=s_age,
            identity=s_identity,
            culture=s_cul,
            religion=prot.religion,
            life_texture=_sol_texture(prot_sample.get("sol")),
            want=f"{sel['desc']}，在关键节点做出牵动全局的抉择",
            leverage=f"与{prot.name}和{antag.name}皆有直接渊源或利害牵连",
            gender=s_gender,
            tier_band=prot_tier,
        )
        cast.append(member)
        edges.append(
            f"{member.name} ↔ {prot.name} / {antag.name}（杠杆牵连）：作为{s_name_txt}，既牵动{prot.name}的软肋或信任，也握有左右{antag.name}成败的一环。"
        )

    # 5. 场地群组（融合玩家选中的 1–2 个舞台场景 + 主舞台城邑）
    set_els = [by_id[eid] for eid in (norm["setting"] or []) if eid in by_id]
    if not set_els:
        set_els = [by_id["s_salon"]]
    primary_set = set_els[0]
    spots = _SETTING_SUBSPOTS.get(primary_set["id"], ("旧屋私室", "街市茶座", "中心大厅"))
    if len(set_els) >= 2:
        sec_spots = _SETTING_SUBSPOTS.get(set_els[1]["id"], spots)
        loc_1 = f"私密空间 · {anchor_hub}{spots[0]}（{primary_set['name']}一隅，人物卸防吐露隐衷之处）"
        loc_2 = f"公共空间 · {anchor_hub}{sec_spots[1]}（{set_els[1]['name']}，消息交汇与暗流试探之所）"
        loc_3 = f"决战空间 · {anchor_hub}{spots[2]}（{primary_set['name']}核心区，最终亮底与摊牌之场）"
    else:
        loc_1 = f"私密空间 · {anchor_hub}{spots[0]}（人物吐露隐衷、暴露软肋之处）"
        loc_2 = f"公共空间 · {anchor_hub}{spots[1]}（消息流转、偶遇试探与暗流交汇之处）"
        loc_3 = f"决战空间 · {anchor_hub}{spots[2]}（规矩落地、正面摊牌与最终决断之处）"
    locations = [loc_1, loc_2, loc_3]

    # 6. 核心道具、母题、事件、反转、结构、基调、结局
    mac_el = by_id.get(norm["macguffin"]) if norm.get("macguffin") else None
    if mac_el:
        mac_id, mac_name, mac_role = mac_el["id"], mac_el["name"], mac_el["desc"]
    else:
        mac_id, mac_name, mac_role = "mg_watch", "镀金怀表与旧信", "一件在第一幕确立利害分量、第三幕见证终局抉择的贴身信物"

    theme_els = [by_id[eid] for eid in (norm["theme"] or []) if eid in by_id]
    event_els = [by_id[eid] for eid in (norm["event"] or []) if eid in by_id]
    twist_els = [by_id[eid] for eid in (norm["twist"] or []) if eid in by_id]
    tone_els = [by_id[eid] for eid in (norm["tone"] or []) if eid in by_id]
    struct_el = by_id.get(norm["structure"]) or by_id["st_classic"]
    finale_el = by_id.get(norm["finale"]) or by_id["fn_ironic"]

    sound_motif, visual_motif = _SETTING_MOTIFS.get(
        primary_set["id"],
        ("城中老挂钟整点报时与远街车马声", "昏黄灯火下的神情微光与街头时局告示"),
    )

    ev_names = "、".join(e["name"] for e in event_els) if event_els else "突发变故"
    tw_mid = twist_els[0]["name"] + "（" + twist_els[0]["desc"] + "）" if twist_els else "隐藏内情曝光令原计划骤然失效"
    tw_end = (
        f"并引爆第二重反转「{twist_els[1]['name']}」（{twist_els[1]['desc']}），"
        if len(twist_els) > 1 else ""
    )
    pivot_name = cast[2].name
    beats = [
        f"依「{struct_el['name']}」手法开篇：在{anchor_hub}{spots[0]}铺开{year}年时代气息与{prot.name}的日常处境，「{mac_name}」首次亮相并确立利害分量。",
        f"围绕「{ev_names}」的危机突然砸落，{antag.name}带着期限与权势压力与{prot.name}正面交锋，矛盾彻底点燃。",
        f"在{anchor_hub}{spots[1]}，{prot.name}争取{pivot_name}相助并推进应对之策，{antag.name}动用筹码层层封堵。",
        f"中点反转触发：{tw_mid}；围绕「{mac_name}」的局势急转直下。",
        f"{pivot_name}在夹缝中被逼亮出真正立场，{prot.name}退无可退、跌入两难谷底。",
        f"众人齐聚{anchor_hub}{spots[2]}正面亮底，{tw_end}围绕「{mac_name}」与核心事件完成终极对决。",
        f"落实结局「{finale_el['name']}」：{finale_el['desc']}；尾声以「{sound_motif}」与「{visual_motif}」的意象变奏收束全剧。",
    ]

    theme_str = "与".join(e["name"] for e in theme_els[:2]) if theme_els else "时代与人心"
    one_liner = (
        f"{year}年{anchor_hub}，围绕「{ev_names}」与「{mac_name}」，{prot.identity}{prot.name}"
        f"与{antag.identity}{antag.name}展开关于{theme_str}的殊死博弈，最终走向「{finale_el['name']}」。"
    )

    return StoryBible(
        year=year,
        country_name=country,
        currency=currency,
        medium=med,
        medium_label=mspec["label"],
        medium_subtitle=mspec["subtitle"],
        censorship_tag=censor_info["tag"],
        conflict_axis=f"custom:{primary_set['id']}",
        conflict_name=ev_names,
        primary_genre=primary_genre,
        secondary_genre=secondary_genre,
        conflict_one_liner=one_liner,
        anchor_state=anchor_state,
        anchor_hub=anchor_hub,
        venue_cluster_id=primary_set["id"],
        target_scenes=mspec["target_scenes"],
        act_scene_counts=mspec["act_counts"],
        world_context=world_ctx[:9],
        artifacts_line=year_ctx["artifacts_line"],
        cast=cast,
        relationship_edges=edges,
        locations=locations,
        macguffin_id=mac_id,
        macguffin_name=mac_name,
        macguffin_role=mac_role,
        sound_motif=sound_motif,
        visual_motif=visual_motif,
        beats=beats,
        ending_id=finale_el["id"],
        ending_label=finale_el["name"],
        ending_desc=finale_el["desc"],
        fallback_title=f"{anchor_hub}{primary_genre[:2]}夜",
        protagonist_tier=prot_tier,
        genre_mix_label=genre_mix_label,
        structure_label=struct_el["name"],
        structure_guide=_STRUCTURE_GUIDES.get(struct_el["id"], struct_el["desc"]),
        tone_labels=[f"{e['name']}（{e['desc']}）" for e in tone_els],
        theme_labels=[f"{e['name']}（{e['desc']}）" for e in theme_els],
        event_labels=[f"{e['name']}（{e['desc']}）" for e in event_els],
        twist_labels=[f"{e['name']}（{e['desc']}）" for e in twist_els],
        director_note=norm.get("director_note", ""),
        recipe_meta={"recipe": norm, "scores": eval_res},
    )


# ---------------------------------------------------------------------------
# 9. 100% 纯正向单次生成提示词装配 (零禁令词、零软否定)
# ---------------------------------------------------------------------------

SYSTEM_PROMPT = (
    "你是一位功底深厚的电影与戏剧故事大纲编审，擅长用凝练流畅的第三人称叙事散文，"
    "完整呈现一整部影片或舞台大戏从开篇到落幕的全貌，让读者一口气读完一整部作品的完整剧情。\n\n"
    "【剧情梗概写作标准】\n"
    "1. 完整全片叙事：采用第三人称现在时叙事散文，依三幕结构把整部作品的起因、发展、转折、高潮与结局完整讲透；"
    "每个段落交代清晰的事件因果、人物行动、空间转换与局势变化。\n"
    "2. 人物动机与群像博弈：紧扣故事圣经中主角、对手与配角的诉求与筹码，写出各方在时局压力下的心理权衡、"
    "试探交易、秘密暴露与立场翻转，把时代风云落实为工钱、债务、家信、契约与命运抉择。\n"
    "3. 关键名场面与点睛对白：在矛盾爆发、中点反转与终局摊牌等核心节点，细描两三个富有画面感的具体动作、"
    "器物细节或环境声光；全篇可在最紧要的戏剧时刻自然穿插两三句带引号的原片经典对白，增强临场张力。\n"
    "4. 伏笔闭环与意象回收：严格沿着七个节拍推进全片，让核心道具在第一幕确立利害重量、第二幕引爆局势反转、"
    "第三幕完成终局决断，让开场的声音与视觉母题在结尾画面产生回响。\n"
    "5. 篇幅与节奏掌控：全文三幕正文控制在 2,000 至 3,000 中文字之间，第一幕明快立局（约 600 字），"
    "第二幕层层加压并落实中点反转与谷底危机（约 1,100 字），第三幕直奔高潮摊牌并以余韵悠长的尾声收束（约 800 字）。\n"
    "6. 度量与货币口径：文中的长度重量采用公制单位，涉钱数额一律采用故事圣经给定的本国货币名称。\n\n"
    "【剧情梗概体例】\n"
    "首两行依次给出片名与一句话梗概，随后直接以三幕叙事散文展开完整剧情，结尾以终局画面自然收束：\n"
    "【剧名】凝练有画面感的四至九字片名\n"
    "【一句话梗概】三十五至五十五字，点明主角、危机与核心抉择。\n\n"
    "## 第一幕：四至八字幕副题\n"
    "若干流畅紧凑的第三人称叙事段落，完整交代第一幕剧情起势。\n\n"
    "## 第二幕：四至八字幕副题\n"
    "若干流畅紧凑的第三人称叙事段落，完整交代第二幕风波升级、反转与低谷。\n\n"
    "## 第三幕：四至八字幕副题\n"
    "若干流畅紧凑的第三人称叙事段落，完整交代第三幕摊牌对决与结局尾声。"
)

MEDIUM_ADDONS = {
    "stage": (
        "\n\n【舞台新剧叙事风味】\n"
        "本作为三幕剧场话剧的完整剧情梗概：叙事突出封闭空间内的当面对峙、幕启幕落间的局势递进与器物线索流转，"
        "呈现剧场大戏的浓缩张力。"
    ),
    "silent": (
        "\n\n【默片影戏叙事风味】\n"
        "本作为银盐默片的完整剧情梗概：叙事着重表现肢体神态、蒙太奇对照与现场乐队情绪推进；"
        "全篇在最关键的转折处穿插两至四张复古字幕卡，格式写作：\n"
        "> 【字幕卡】「凝练传神的短句。」"
    ),
    "sound": (
        "\n\n【有声电影叙事风味】\n"
        "本作为有声银幕长片的完整剧情梗概：叙事自然融入环境声效、声画对照与一两句穿透人心的原片关键台词，"
        "以利落的蒙太奇节奏讲完一整部电影。"
    ),
}


def render_movie_prompts(bible):
    """依据 StoryBible 拼装单次生成的 (system_prompt, user_prompt)。"""
    sys_msg = SYSTEM_PROMPT + MEDIUM_ADDONS.get(bible.medium, MEDIUM_ADDONS["sound"])
    ctx_block = "\n".join(f"- {ln}" for ln in bible.world_context)
    cast_lines = []
    for c in bible.cast:
        cast_lines.append(
            f"- {c.role_label} **{c.name}**（{c.age_band}，{c.identity}｜{c.culture}人，{c.religion}｜{c.life_texture}）："
            f"诉求——{c.want}；制约——{c.leverage}。"
        )
    cast_block = "\n".join(cast_lines)
    edges_block = "\n".join(f"- {e}" for e in bible.relationship_edges)
    loc_block = "\n".join(f"- {loc}" for loc in bible.locations)

    genre_line = bible.genre_mix_label or f"{bible.primary_genre} / {bible.secondary_genre}"
    craft_lines = []
    if bible.structure_label:
        craft_lines.append(f"- 叙事结构：{bible.structure_label}——{bible.structure_guide}")
    if bible.tone_labels:
        craft_lines.append(f"- 美学基调：{'；'.join(bible.tone_labels)}")
    if bible.theme_labels:
        craft_lines.append(f"- 核心母题：{'；'.join(bible.theme_labels)}")
    if bible.event_labels:
        craft_lines.append(f"- 必写戏肉事件：{'；'.join(bible.event_labels)}")
    if bible.twist_labels:
        craft_lines.append(f"- 预设剧情反转：{'；'.join(bible.twist_labels)}")
    if bible.director_note:
        craft_lines.append(f"- 导演构想补充：{bible.director_note}")
    craft_block = ("\n【编剧自选要素组合】\n" + "\n".join(craft_lines) + "\n") if craft_lines else ""

    user_msg = (
        f"请依据以下「故事圣经」，一次性撰写一部完整的三幕{bible.medium_label}剧情梗概。\n\n"
        "【基础规格】\n"
        f"- 时代与国家：{bible.year} 年 · {bible.country_name}（货币：{bible.currency}）\n"
        f"- 主舞台：{bible.anchor_state}（{bible.anchor_hub}）\n"
        f"- 戏剧类型：{genre_line}\n"
        f"- 冲突核心：{bible.conflict_one_liner}\n"
        "- 篇幅结构：三幕完整剧情梗概（第一幕约 600 字、第二幕约 1,100 字、第三幕约 800 字）\n"
        f"{craft_block}\n"
        f"【时代底色】\n{ctx_block}\n\n"
        f"【当年可见器物与风物】\n{bible.artifacts_line}\n\n"
        f"【登场人物与人物关系网】\n{cast_block}\n\n"
        f"人物牵连：\n{edges_block}\n\n"
        f"【核心场地群组】\n{loc_block}\n\n"
        "【贯穿道具与视听母题】\n"
        f"- 核心道具：{bible.macguffin_name}（{bible.macguffin_role}）\n"
        f"- 声音母题：{bible.sound_motif}\n"
        f"- 视觉对照：{bible.visual_motif}\n\n"
        "【三幕节拍骨架】\n"
        "- 第一幕（约 600 字）：\n"
        f"  1. 日常与微澜：{bible.beats[0]}\n"
        f"  2. 激励事件：{bible.beats[1]}\n"
        "- 第二幕（约 1,100 字）：\n"
        f"  3. 试探与博弈：{bible.beats[2]}\n"
        f"  4. 中点反转：{bible.beats[3]}\n"
        f"  5. 最低谷：{bible.beats[4]}\n"
        "- 第三幕（约 800 字）：\n"
        f"  6. 高潮摊牌：{bible.beats[5]}\n"
        f"  7. 结局落点（{bible.ending_label}）：{bible.beats[6]}\n\n"
        "请严格使用上述登场人物的姓名与关系设定，把所选剧作要素与当年真实时局自然熔铸于剧情脉络之中，"
        "沿着七个节拍以流畅的第三人称叙事散文把整部作品从开场到结局完整写完，以富于时代余韵的最终画面收束全篇。"
    )
    return sys_msg, user_msg
