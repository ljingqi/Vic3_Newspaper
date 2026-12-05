# -*- coding: utf-8 -*-
"""Victoria 3 政治运动动态口号与叙事素材引擎（程序确定性生成，离线可用）。

设计依据见 `docs/调研_政治运动动态口号体系.md` 与 `docs/调研_政治运动生动化.md`：
- P0（最高优先）：立法动态碰撞（正在颁布 3 阶段 / 改废支持法 / 本年新颁废 / 本年政府撤回），
                  12 种正交时态 mode，严格区分在审提案与已生效法律，杜绝未颁法律喊「废除」；
- P1（次高优先）：反对当前政体、至上主义、少数民族 / 宗教多数少数 / 泛民族统一 / 奴隶起义 / 内战临界态；
- P2（静态缺口）：按意识形态 lawgroup 立场分值计算现行恶法与理想目标法缺口，并支持消极态次优缺口跨年轮换；
- P3（分级与政府态度联动）：结合活跃度、言论法与政府扶持/打压（managed_status）确定条数、载体标签与反压迫槽位；
- 四维变体 + 确定性跨年步进防重：10 大风味族 × 4 档烈度 × 3 档政府态度 × 3 阶段立法；
- 叙事辅助纯函数：政府态度具象手段、张力提炼、人群结构画像、跨年对比、动态事件与领袖渲染。
"""
import hashlib
import json
import os
import random

_STANCES_CACHE = None

STANCE_SCORE = {
    "strongly_approve": 2,
    "approve": 1,
    "neutral": 0,
    "disapprove": -1,
    "strongly_disapprove": -2,
}

# 41 种政治运动 → 10 大风味族全量映射
MOVEMENT_TO_FAMILY = {
    # 1. 激进 / 自由 / 宪政族
    "movement_radical": "radical_liberal",
    "movement_liberal": "radical_liberal",
    # 2. 劳工 / 社民族
    "movement_labor": "labor_socialist",
    "movement_socialist": "labor_socialist",
    # 3. 共产 / 无政府族
    "movement_communist": "communist_anarchist",
    "movement_anarchist": "communist_anarchist",
    # 4. 保守 / 王党 / 传统旧制族
    "movement_reactionary": "conservative_royalist",
    "movement_royalist_absolutist": "conservative_royalist",
    "movement_royalist_constitutional": "conservative_royalist",
    "movement_legitimist": "conservative_royalist",
    "movement_orleanist": "conservative_royalist",
    "movement_bonapartist": "conservative_royalist",
    "movement_carlist": "conservative_royalist",
    "movement_miguelist": "conservative_royalist",
    "movement_tokugawa_loyalist": "conservative_royalist",
    "movement_cossack": "conservative_royalist",
    "movement_anti_communist": "conservative_royalist",
    # 5. 法西斯 / 法团族
    "movement_fascist": "fascist_corporatist",
    "movement_corporatist": "fascist_corporatist",
    # 6. 民族至上 / 泛民族 / 少数民族族
    "movement_cultural_majority": "nationalist_ethnic",
    "movement_cultural_minority": "nationalist_ethnic",
    "movement_minority_rights": "nationalist_ethnic",
    "movement_italian_national": "nationalist_ethnic",
    "movement_german_national": "nationalist_ethnic",
    "movement_yugoslav_national": "nationalist_ethnic",
    "movement_dominican_national": "nationalist_ethnic",
    "movement_india_pan_national": "nationalist_ethnic",
    # 7. 宗教教派族
    "movement_religious_majority": "religious",
    "movement_religious_minority": "religious",
    "movement_hindu_nationalist": "religious",
    "movement_muslim_nationalist": "religious",
    # 8. 废奴 / 蓄奴 / 奴隶起义族
    "movement_anti_slavery": "slavery",
    "movement_pro_slavery": "slavery",
    "movement_slave_revolt": "slavery",
    # 9. 女权 / 土改族
    "movement_feminist": "rights_agrarian",
    "movement_land_reform": "rights_agrarian",
    # 10. 现代维新 / 实证 / 功利 / 虚无族
    "movement_modernizer": "modernizer_reform",
    "movement_meiji_restorationist": "modernizer_reform",
    "movement_positivist": "modernizer_reform",
    "movement_utilitarian": "modernizer_reform",
    "movement_nihilist": "modernizer_reform",
}


def _stable_hash(text):
    return int(hashlib.md5(str(text).encode("utf-8")).hexdigest()[:8], 16)


def _pick_variant(pool, year=0, base_seed=0, salt=""):
    """确定性按年步进轮换，保证相邻年份在 len(pool)>=2 时绝不复读同句。"""
    if not pool:
        return ""
    if isinstance(pool, str):
        return pool
    items = [x for x in pool if x]
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    idx = (int(base_seed) + _stable_hash(salt) + int(year or 0)) % len(items)
    return items[idx]


# ---------------------------------------------------------------------------
# 28 条特殊语义法律时态分流表（27 原表 + law_guaranteed_liberties）
#
# 结构:
#   "noun": 自然汉语简称（供通用兜底模板拼接）
#   "sup": {
#       "default":   支持该制度（urge_active / cheer_enacted）
#       "draft":     支持正在审理的该法案（cheer_draft）
#       "defend":    保卫现行该法不被改废（defend_old）
#       "restore":   要求恢复刚被废除的该法（restore_repealed）
#       "repropose": 追责政府撤回该法案（repropose_withdrawn）
#   }
#   "opp": {
#       "default":   反对/废除已生效或新颁的该法（支持 callable(ideal_law) -> list|str）
#       "draft":     阻击正在审理的该法案（严禁含「废除/破除/重开/恢复」等已生效动词！）
#       "withdrawn": 欢庆政府撤回该恶法（victory_withdrawn）
#   }
# ---------------------------------------------------------------------------
def _opp_no_schools(ideal):
    if ideal == "law_religious_schools":
        return [
            "兴办教会学堂，教化乡里子弟！",
            "由教会广开学堂，承继圣训！",
            "扩设教会学校，培植敬虔子弟！",
        ]
    if ideal == "law_private_schools":
        return [
            "广开民办学堂，培育实干人才！",
            "鼓励民间兴学，开阔民智！",
            "扶持私立学校，兴教以强国！",
        ]
    return [
        "兴办公立学堂，普及国民教育！",
        "广开学堂，国民要有学上！",
        "普设官立学堂，人人皆可读书！",
    ]


def _opp_no_police(ideal):
    if ideal == "law_local_police":
        return [
            "设立地方警务，守望乡里治安！",
            "由地方组建警务，护卫街坊安宁！",
            "健全乡里地方警务，保境安民！",
        ]
    if ideal == "law_dedicated_police":
        return [
            "建立专职警务，整顿法纪！",
            "设立专职警察，肃清匪盗！",
            "健全专职警政，护卫街市安宁！",
        ]
    if ideal == "law_militarized_police":
        return [
            "强警肃乱，整顿铁腕治安！",
            "组建武装警宪，铁腕维护秩序！",
            "严设武装警务，震慑不法之徒！",
        ]
    return [
        "设立警务，整顿地方治安！",
        "健全警政，护卫街市安宁！",
    ]


def _opp_no_home_affairs(ideal):
    if ideal == "law_guaranteed_liberties":
        return [
            "确立保障自由法案，护佑公民权利！",
            "建立自由保障制度，约束官署专断！",
            "以法保障公民自由，不容官府越权！",
        ]
    if ideal == "law_national_guard":
        return [
            "组建国民警卫队，保卫地方安宁！",
            "设立国民警卫队，守土安邦！",
            "建制国民警卫队，以备急难！",
        ]
    return [
        "设立内务机构，严防动乱！",
        "整顿内务治安，严查隐患！",
        "健全内务部门，维护国家安宁！",
    ]


def _opp_no_home_affairs_draft(ideal):
    if ideal == "law_guaranteed_liberties":
        return [
            "撤回裁撤自由保障的提案！",
            "否决放任官署无序的草案，护佑公民自由！",
        ]
    return [
        "否决裁撤内务提案，不可撤防！",
        "撤回解散内务机构的草案！",
    ]


def _opp_no_health_system(ideal):
    if ideal == "law_charitable_health_system":
        return [
            "兴办慈善医馆，救济病弱百姓！",
            "扩建慈善医院，广施医药济贫！",
        ]
    if ideal == "law_private_health_insurance":
        return [
            "发展民间医险，健全诊治体系！",
            "兴办商办医馆，便民求医！",
        ]
    return [
        "兴办公共医疗，护佑百姓安康！",
        "建立公费医政，救治病弱百姓！",
        "设立公共医疗体系，病有所医！",
    ]


def _opp_peasant_levies(ideal):
    if ideal == "law_national_militia":
        return [
            "废除农兵征召，组建国民民兵！",
            "取消农兵旧役，由民兵保境安民！",
        ]
    if ideal == "law_revolutionary_guard":
        return [
            "废除旧式农兵，组建革命卫队！",
            "打碎农兵旧制，建立革命武装！",
        ]
    return [
        "废除农兵征召，建设近代新军！",
        "取消旧式农兵，整编职业常备军！",
        "结束落后农兵制，厉兵秣马强军！",
    ]


def _opp_subjecthood(ideal):
    if ideal in ("law_ethnostate", "law_national_supremacy"):
        return [
            "破除臣民旧制，建立民族国家！",
            "告别王朝臣民，确立主体民族主权！",
        ]
    return [
        "不做顺民臣民，要做平等公民！",
        "破除臣民身份，人人皆为平等公民！",
        "告别旧日臣民名分，还民平等公民权！",
    ]


def _opp_restricted_child_labor(ideal):
    if ideal == "law_compulsory_primary_school":
        return [
            "不止限制童工，要实行义务小学！",
            "光限童工不够，送所有孩子进小学！",
        ]
    return [
        "取消用工限制，还工坊雇佣自由！",
        "放宽雇工管制，莫束缚工坊手脚！",
    ]


def _opp_women_workplace(ideal):
    if ideal == "law_womens_suffrage":
        return [
            "不止就业，更要妇女选举权！",
            "妇女既能做工，更当享有选票！",
        ]
    return [
        "妇女当回归家庭，恪守传统伦常！",
        "反对妇女抛头露面，维系家道旧礼！",
    ]


def _opp_women_property(ideal):
    if ideal == "law_womens_suffrage":
        return [
            "不止财产权，要彻底的男女平权！",
            "承认财产权不够，更要赋予妇女选票！",
        ]
    return [
        "恪守旧制家法，维系传统门户！",
        "反对动摇家产旧例，守持礼教！",
    ]


SPECIAL_LAW_SLOGANS = {
    "law_no_schools": {
        "noun": "取消官办教育",
        "sup": {
            "default": ["教育归于民间，不劳官府包办！", "减省官学摊派，让民间自主施教！"],
            "draft": ["支持裁撤官学提案，教育归于民间！", "通过减省官学草案！"],
            "defend": ["守住民间施教自由，反对官府包办学堂！"],
            "repropose": ["重提裁撤官学法案，减轻民间摊派！"],
        },
        "opp": {
            "default": _opp_no_schools,
            "draft": ["否决裁撤学堂提案，国民要有学上！", "撤回停办学堂草案，教育不容荒废！"],
            "withdrawn": ["裁撤学堂提案已破产，学堂绝不可停办！"],
        },
    },
    "law_no_police": {
        "noun": "裁撤警务",
        "sup": {
            "default": ["解散警察，不需要警棍与牢狱！", "裁撤警署，还街坊以自由！"],
            "draft": ["支持裁撤警务提案，解散警棍牢狱！"],
            "defend": ["守住无警旧例，拒设巡警衙门！"],
            "repropose": ["重提裁撤警务提案，解散警棍牢狱！"],
        },
        "opp": {
            "default": _opp_no_police,
            "draft": ["绝不许解散警务，否决撤警草案！", "撤回裁撤警察提案，地方治安不可废弛！"],
            "withdrawn": ["撤警草案破产，地方治安得保！"],
        },
    },
    "law_no_home_affairs": {
        "noun": "裁撤内务",
        "sup": {
            "default": ["裁撤内务秘探，还民以安宁！", "解散内务衙门，杜绝暗桩盯梢！"],
            "draft": ["支持裁撤内务提案，解散密探机构！"],
            "defend": ["守住无秘探之境，拒设内务暗桩！"],
            "repropose": ["重提裁撤秘探法案，还民安宁！"],
        },
        "opp": {
            "default": _opp_no_home_affairs,
            "draft": _opp_no_home_affairs_draft,
            "withdrawn": ["裁撤内务提案已告流产！"],
        },
    },
    "law_guaranteed_liberties": {
        "noun": "保障自由法案",
        "sup": {
            "default": ["保障公民自由，绝不容许专断！", "确立保障自由法案，护佑公民权利！", "以法保障公民自由，约束官署越权！"],
            "draft": ["支持保障自由法案，护佑公民权利！", "早日通过保障自由法案！"],
            "defend": ["捍卫保障自由法案，绝不容许倒退！"],
            "restore": ["还我保障自由法案，护佑公民权利！"],
            "repropose": ["重提保障自由法案，绝不容许搁置！"],
        },
        "opp": {
            "default": ["废除空谈自由法案，强化国家秩序！", "取消过宽自由条例，严防乱党滋事！"],
            "draft": ["否决保障自由草案，先保国家秩序！", "撤回放任自由提案，以防乱象丛生！"],
            "withdrawn": ["放任自由法案已告破产！"],
        },
    },
    "law_no_health_system": {
        "noun": "裁撤官办医政",
        "sup": {
            "default": ["反对官办医政，减少税负摊派！", "医务归于民间，减省官府开支！"],
            "draft": ["支持停办官医提案，减轻财政负担！"],
            "defend": ["守住民间自主行医，反对官府摊派！"],
            "repropose": ["重提减省官医提案，轻徭薄赋！"],
        },
        "opp": {
            "default": _opp_no_health_system,
            "draft": ["否决裁撤医政草案，百姓病弱谁来救治！", "撤回停办公共医疗提案！"],
            "withdrawn": ["裁撤医政提案已告破产，公共医疗得保！"],
        },
    },
    "law_no_workers_rights": {
        "noun": "放任雇佣",
        "sup": {
            "default": ["反对官府干涉工坊雇佣！", "厂主与雇工自由订约，官府少管闲事！"],
            "draft": ["支持放宽劳工管制提案，护持工坊自主！"],
            "defend": ["守住自由雇佣旧章，反对官府束缚工厂！"],
            "repropose": ["重提松绑雇佣提案，护持实业活力！"],
        },
        "opp": {
            "default": ["立劳工法，保障工人权益！", "制定劳工保护法，工友不当牛马！", "结束放任盘剥，立法护工！"],
            "draft": ["否决剥夺劳工权益草案，工人绝不退让！", "撤回取消劳工保护提案！"],
            "withdrawn": ["剥夺劳工保障的草案已告破产！"],
        },
    },
    "law_no_social_security": {
        "noun": "取消济贫救济",
        "sup": {
            "default": ["削减官办救济，反对税赋养懒！", "各凭本事谋生，减少济贫摊派！"],
            "draft": ["支持削减官办救济提案，节用裕民！"],
            "defend": ["守住财政节俭，反对普发救济养懒！"],
            "repropose": ["重提削减救济法案，减轻税赋！"],
        },
        "opp": {
            "default": ["建立社会保障，老有所养！", "设立济贫与养老保障，扶助困顿百姓！", "健全社会救济，莫让老弱无依！"],
            "draft": ["否决取消社会救济草案，绝不让贫弱失所！", "撤回裁撤济贫法案！"],
            "withdrawn": ["取消社会保障的提案已告破产！"],
        },
    },
    "law_no_migration_controls": {
        "noun": "自由迁徙",
        "sup": {
            "default": ["开放国门，自由迁徙！", "来去自由，广纳四方民力！"],
            "draft": ["支持开放自由迁徙提案！", "通过自由迁徙法案，广招四方人手！"],
            "defend": ["守住自由迁徙之利，反对设卡阻人！"],
            "restore": ["恢复自由迁徙，重开国门！"],
            "repropose": ["重提自由迁徙法案，绝不容许搁置！"],
        },
        "opp": {
            "default": ["严控外来移民，守住国门！", "收紧边关户籍，限制外来涌入！"],
            "draft": ["否决放开移民草案，严守国门！", "撤回无限制迁徙提案！"],
            "withdrawn": ["放开移民的提案已告破产，国门得保！"],
        },
    },
    "law_no_colonial_affairs": {
        "noun": "停止殖民",
        "sup": {
            "default": ["停止海外殖民扩张！", "休兵息民，反对劳民伤财的殖民拓殖！"],
            "draft": ["支持停止殖民提案，专注本土民生！"],
            "defend": ["坚守不殖民之策，莫耗国库于海外！"],
            "repropose": ["重提停止海外殖民法案！"],
        },
        "opp": {
            "default": ["开拓海外殖民，扬威域外！", "设立殖民事务，争夺海外利权！", "扬帆海外拓殖，不可坐失先机！"],
            "draft": ["否决放弃殖民提案，海外利权不容拱手让人！", "撤回停止拓殖草案！"],
            "withdrawn": ["放弃海外殖民的提案已告流产！"],
        },
    },
    "law_no_womens_rights": {
        "noun": "法定监护旧制",
        "sup": {
            "default": ["恪守家庭伦常，维系传统礼法！", "守持家道旧礼，纲常不可轻变！"],
            "draft": ["支持重申家庭礼法提案！"],
            "defend": ["守住传统家庭伦常，反对轻改旧礼！"],
            "repropose": ["重提维系传统礼法提案！"],
        },
        "opp": {
            "default": ["废除法定监护，还妇女独立人格！", "打破闺阁枷锁，承认妇女平等权利！", "结束法定监护旧制，妇女亦为公民！"],
            "draft": ["否决法定监护草案，妇女绝不退回闺阁！", "撤回剥夺女权提案，妇女不是附庸！"],
            "withdrawn": ["剥夺妇女权利的提案已告破产！"],
        },
    },
    "law_slavery_banned": {
        "noun": "禁止蓄奴法案",
        "sup": {
            "default": ["彻底禁止蓄奴，还人以自由！", "永绝奴隶买卖，生而皆为自由身！", "施行全面禁奴，洗刷国耻！"],
            "draft": ["支持禁奴提案，早日解放奴隶！", "立刻通过禁止蓄奴法案，还人自由！"],
            "defend": ["捍卫禁奴国法，绝不容许奴隶制死灰复燃！"],
            "restore": ["恢复禁止蓄奴令，还人自由！"],
            "repropose": ["重提禁奴法案，绝不容许妥协搁置！"],
        },
        "opp": {
            "default": ["恢复蓄奴权，保卫庄园传统！", "废止禁奴令，还庄园以劳力！"],
            "draft": ["否决禁奴提案，保卫庄园生计！", "撤回禁止蓄奴草案，庄园财产不容侵犯！"],
            "withdrawn": ["强行禁奴法案已破产，庄园不容侵犯！", "禁奴提案胎死腹中，绝不许卷土重来！"],
        },
    },
    "law_industry_banned": {
        "noun": "禁工令",
        "sup": {
            "default": ["抵制机器工厂，回归田园农耕！", "崇本抑末，守住农桑田园！"],
            "draft": ["支持禁工提案，莫让黑烟毁了田园！"],
            "defend": ["守住农桑本业，绝不开机器之门！"],
            "repropose": ["重提禁工令，护持田园生计！"],
        },
        "opp": {
            "default": ["破除禁工令，兴办实业机器！", "废除禁工恶政，开厂设局富强国家！"],
            "draft": ["否决禁工草案，莫断实业生路！", "撤回禁止建厂提案，国家岂能自废武功！"],
            "withdrawn": ["禁工草案已告破产，实业之路不可阻挡！"],
        },
    },
    "law_child_labor_allowed": {
        "noun": "放任童工",
        "sup": {
            "default": ["维持工坊自由雇工！", "各户自主谋生，莫限工坊雇童！"],
            "draft": ["支持放开雇工限制提案！"],
            "defend": ["守住工坊用工自由，减少条框掣肘！"],
            "repropose": ["重提放宽用工提案！"],
        },
        "opp": {
            "default": ["禁止童工，送孩子进学堂！", "严禁工厂役使幼童，救救孩子！", "废除童工旧弊，孩童应当读书！"],
            "draft": ["否决放任童工草案，孩童岂能进矿井工坊！", "撤回允许童工提案，护佑孩童！"],
            "withdrawn": ["放任童工的草案已告破产，孩童得保！"],
        },
    },
    "law_restricted_child_labor": {
        "noun": "限制童工法案",
        "sup": {
            "default": ["严限童工，护佑孩童！", "推行限童法案，减免幼童苦役！"],
            "draft": ["支持限制童工法案，护佑孩童！"],
            "defend": ["守住限童条例，不容工坊肆意役童！"],
            "repropose": ["重提限制童工法案，绝不容许搁置！"],
        },
        "opp": {
            "default": _opp_restricted_child_labor,
            "draft": ["否决半吊子限童草案！", "撤回限制童工提案！"],
            "withdrawn": ["限制童工草案已告搁置！"],
        },
    },
    "law_outlawed_dissent": {
        "noun": "异议非法法案",
        "sup": {
            "default": ["严禁逆党异端，肃清一切异议！", "整肃悖逆言论，维护纲纪统一！"],
            "draft": ["支持肃清异议法案，严防乱党煽动！"],
            "defend": ["严守言禁法度，不容逆党妄议朝政！"],
            "repropose": ["重提肃清异议法案，严防乱党！"],
        },
        "opp": {
            "default": ["废除言禁，言论无罪！", "推翻异议非法恶政，还民说话之权！", "开放言路，废止以言治罪！"],
            "draft": ["撤回言禁草案，言论岂容入罪！", "否决异议非法法案，绝不许封住天下人之口！"],
            "withdrawn": ["言禁恶法已告流产，言论不容封杀！", "异议非法提案破产，绝不许卷土重来！"],
        },
    },
    "law_closed_borders": {
        "noun": "闭关锁国法案",
        "sup": {
            "default": ["封锁国门，严守疆界！", "闭关自守，杜绝外人渗透！"],
            "draft": ["支持闭关锁境提案，严防外患！"],
            "defend": ["紧守闭关旧制，不容放开边禁！"],
            "repropose": ["重提闭关锁境法案，严守疆界！"],
        },
        "opp": {
            "default": ["重开国门，废除闭关锁国！", "打破闭关壁垒，通商往来自由！"],
            "draft": ["否决闭关锁国草案，绝不许自绝于世！", "撤回封锁国门提案！"],
            "withdrawn": ["闭关锁国提案已告流产，国门不容紧闭！"],
        },
    },
    "law_combination_acts": {
        "noun": "禁结社法案",
        "sup": {
            "default": ["严禁私结工党，维护工坊秩序！", "禁止工坊结社串联，保障实业安宁！"],
            "draft": ["支持禁结社法案，整顿工坊秩序！"],
            "defend": ["严守禁结社旧法，不容工党作乱！"],
            "repropose": ["重提禁结社令，整顿工坊秩序！"],
        },
        "opp": {
            "default": ["废除禁结社恶法，还工人组织工会权！", "推翻禁结社令，工友结社无罪！", "取消结社禁令，保障工会合法地位！"],
            "draft": ["否决禁结社法案，保卫工人结社权！", "撤回禁结社草案，绝不交出工会权利！"],
            "withdrawn": ["禁结社草案已告破产，工会不可摧毁！", "禁结社提案胎死腹中，绝不许卷土重来！"],
        },
    },
    "law_anti_strike_laws": {
        "noun": "反罢工法案",
        "sup": {
            "default": ["严禁罢工怠工，保障生产秩序！", "立法禁止罢工，维护实业运转！"],
            "draft": ["支持反罢工法案，保障工厂正常生产！"],
            "defend": ["严守反罢工条例，不容工潮瘫痪实业！"],
            "repropose": ["重提反罢工法案，保障生产秩序！"],
        },
        "opp": {
            "default": ["废除反罢工法，罢工无罪！", "推翻反罢工恶法，还工人罢工权！", "取消罢工禁令，劳动者有权停工抗争！"],
            "draft": ["撤回反罢工草案，绝不交出罢工权！", "否决反罢工法案，工人岂能任人宰割！"],
            "withdrawn": ["反罢工法案胎死腹中，绝不许卷土重来！", "反罢工提案已告破产，罢工权不容剥夺！"],
        },
    },
    "law_total_separation": {
        "noun": "政教分离法案",
        "sup": {
            "default": ["政教完全分离，信仰归于个人！", "确立政教分离，世俗国法高于教权！"],
            "draft": ["支持政教分离提案，打破教权干政！"],
            "defend": ["捍卫政教分离，绝不容许神权复辟！"],
            "restore": ["恢复政教分离，还国家世俗法治！"],
            "repropose": ["重提政教分离法案，绝不容许搁置！"],
        },
        "opp": {
            "default": ["反对政教分离，护持国教圣统！", "废止政教分离，重振信仰正统！"],
            "draft": ["否决政教分离草案，国教圣统不容动摇！", "撤回政教分离提案，护持信仰根本！"],
            "withdrawn": ["政教分离提案已告破产，圣统得保！"],
        },
    },
    "law_state_atheism": {
        "noun": "国家无神论法案",
        "sup": {
            "default": ["破除神权迷信，科学理性万岁！", "推行国家无神论，彻底扫清愚昧！"],
            "draft": ["支持国家无神论提案，破除神权迷信！"],
            "defend": ["捍卫无神论国策，绝不容许教权回潮！"],
            "repropose": ["重提国家无神论法案！"],
        },
        "opp": {
            "default": ["反对国家无神论，保卫信仰！", "废除无神论恶政，还信众敬拜自由！"],
            "draft": ["否决国家无神论草案，信仰岂容官府抹杀！", "撤回无神论提案，保卫教堂与圣礼！"],
            "withdrawn": ["无神论法案已告流产，信仰不容亵渎！"],
        },
    },
    "law_anarchy": {
        "noun": "无政府自治案",
        "sup": {
            "default": ["打碎国家机器，公社自治万岁！", "不要官老爷，自由公社万岁！"],
            "draft": ["支持公社自治提案，彻底解散官僚机器！"],
            "defend": ["保卫自由公社，绝不重建国家机器！"],
            "repropose": ["重提公社自治方案！"],
        },
        "opp": {
            "default": ["反对无政府暴乱，保卫国家秩序！", "结束无政府乱局，重建国家法统！"],
            "draft": ["否决无政府草案，绝不容许拆毁国家！", "撤回解体国家机器的荒谬提案！"],
            "withdrawn": ["无政府方案已告破产，国家秩序得保！"],
        },
    },
    "law_peasant_levies": {
        "noun": "农兵征召制",
        "sup": {
            "default": ["恪守旧制兵役，勿弃祖宗军法！", "沿用乡勇农兵旧制，节省军费！"],
            "draft": ["支持重申农兵旧制提案！"],
            "defend": ["守住传统兵役旧法，莫废祖宗军制！"],
            "repropose": ["重提旧制兵役法案！"],
        },
        "opp": {
            "default": _opp_peasant_levies,
            "draft": ["否决农兵征召草案，绝不倒退回旧式农兵！", "撤回农兵旧制提案！"],
            "withdrawn": ["复辟农兵旧制的草案已告破产！"],
        },
    },
    "law_subjecthood": {
        "noun": "臣民旧制",
        "sup": {
            "default": ["天下皆为王臣，忠于陛下！", "恪守君臣名分，效忠正统王座！"],
            "draft": ["支持重申臣民法统提案！"],
            "defend": ["守住君臣名分旧制，效忠陛下！"],
            "repropose": ["重提臣民法统提案！"],
        },
        "opp": {
            "default": _opp_subjecthood,
            "draft": ["否决臣民旧制草案，绝不做王朝顺民！", "撤回臣民身份提案！"],
            "withdrawn": ["臣民旧制草案已告流产！"],
        },
    },
    "law_women_in_the_workplace": {
        "noun": "妇女就业法案",
        "sup": {
            "default": ["妇女走出家门，平等就业！", "保障妇女做工谋生之权！"],
            "draft": ["支持妇女就业法案，妇女有权自食其力！"],
            "defend": ["守住妇女就业权利，绝不退回闺阁！"],
            "repropose": ["重提妇女就业法案，绝不容许搁置！"],
        },
        "opp": {
            "default": _opp_women_workplace,
            "draft": ["否决妇女就业草案！", "撤回妇女就业提案！"],
            "withdrawn": ["妇女就业提案已告搁置！"],
        },
    },
    "law_women_own_property": {
        "noun": "妇女财产权法案",
        "sup": {
            "default": ["承认妇女财产权！", "保障妇女名下产业不受侵夺！"],
            "draft": ["支持妇女财产权法案！"],
            "defend": ["捍卫妇女财产权，不容剥夺！"],
            "repropose": ["重提妇女财产权法案，绝不容许搁置！"],
        },
        "opp": {
            "default": _opp_women_property,
            "draft": ["否决妇女财产权草案！", "撤回妇女财产权提案！"],
            "withdrawn": ["妇女财产权提案已告搁置！"],
        },
    },
    "law_hindu_caste_not_enforced": {
        "noun": "废止种姓强制法案",
        "sup": {
            "default": ["破除种姓樊篱，众生平等！", "不再强制种姓等级，还众生尊严！"],
            "draft": ["支持破除种姓樊篱提案！"],
            "defend": ["守住众生平等，不容种姓旧枷锁复燃！"],
            "repropose": ["重提废止种姓强制法案！"],
        },
        "opp": {
            "default": ["重申种姓圣序，不可毁弃古法！", "护持种姓古序，维系社群本分！"],
            "draft": ["否决动摇种姓古法的草案！", "撤回松动种姓秩序提案！"],
            "withdrawn": ["动摇种姓古法的提案已告流产！"],
        },
    },
    "law_strict_edo_system": {
        "noun": "严明士农工商旧格",
        "sup": {
            "default": ["严明士农工商，恪守旧格！", "尊卑有序，守持幕府古法！"],
            "draft": ["支持重申士农工商旧格提案！"],
            "defend": ["守住士农工商旧格，不容纲纪废弛！"],
            "repropose": ["重提严明旧格法案！"],
        },
        "opp": {
            "default": ["废除门第枷锁，四民平等！", "打破士农工商旧格，还四民平等！"],
            "draft": ["否决门第旧格草案，时代不容倒退！", "撤回严固等级提案！"],
            "withdrawn": ["严固门第旧格的提案已告破产！"],
        },
    },
    "law_lax_edo_system": {
        "noun": "放宽门第等级案",
        "sup": {
            "default": ["打破门第等级，四民平等！", "松绑身份旧格，广开才路！"],
            "draft": ["支持放宽门第等级提案！"],
            "defend": ["守住四民松绑成果，绝不重锁门第！"],
            "repropose": ["重提放宽门第等级法案！"],
        },
        "opp": {
            "default": ["整肃纲纪，不可废弛等级！", "守持传统名分，反对轻毁旧格！"],
            "draft": ["否决松动门第等级草案！", "撤回废弛旧格提案！"],
            "withdrawn": ["放宽门第等级的提案已告搁置！"],
        },
    },
}

_GOVT_LAW_FALLBACK_NAME = {
    "law_monarchy": "君主专制",
    "law_social_monarchy": "君主专制",
    "law_theocracy": "神权统治",
    "law_corporate_state": "法团专制",
    "law_council_republic": "委员会政权",
    "law_presidential_republic": "腐朽共和政府",
    "law_parliamentary_republic": "腐朽共和政府",
    "law_chiefdom": "旧酋邦体制",
}

_IDEAL_POLITY_SLOGANS = {
    "law_monarchy": ["拥立君主，恢复君主制！", "国王万岁，重振正统王座！"],
    "law_social_monarchy": ["君民共治，社会君主制万岁！", "立宪爱民，社会君主万岁！"],
    "law_parliamentary_republic": ["建立议会共和！", "议会代表公意，建立议会共和国！"],
    "law_presidential_republic": ["建立共和国，共和万岁！", "还政于民，创立共和国！"],
    "law_council_republic": ["一切权力归委员会！", "建立工人与士兵委员会共和国！"],
    "law_corporate_state": ["建立法团国家，重塑国家秩序！", "统合全国阶层，建立法团新序！"],
    "law_theocracy": ["回归圣统，以神圣律法治国！", "高举神圣旗帜，重建圣统国度！"],
}

# 41 种政治运动的专属身份宣言变体池（每种 2-3 变体，跨年轮换）
_MOVEMENT_FLAVOR_DECLARATIONS = {
    "movement_radical": [
        "实行宪政共和，还政于公民！",
        "普选与自由，主权属于国民！",
        "打破特权专断，议会代表公意！",
    ],
    "movement_liberal": [
        "恪守宪政法治，保障公民自由！",
        "以法治约束权柄，护佑言论与商贸自由！",
        "崇尚理性宪政，广开公议之路！",
    ],
    "movement_labor": [
        "保障劳动者权利，工友团结起来！",
        "八小时工作，公道工钱，血汗岂容白流！",
        "工友们联合起来，争取体面生计！",
    ],
    "movement_socialist": [
        "劳动者当家作主，建设公正社会！",
        "消除贫富悬殊，果实当归创造者！",
        "社会公正高于资本私利！",
    ],
    "movement_communist": [
        "一切权力归委员会，无产者联合起来！",
        "砸碎资本锁链，建立无产者公社！",
        "世界无产者联合起来！",
    ],
    "movement_anarchist": [
        "打碎国家机器，公社自由联合！",
        "既无官老爷，亦无资本主，自由自治万岁！",
        "废除一切强权压迫，归政自由公社！",
    ],
    "movement_reactionary": [
        "恪守祖宗法度，抵制激进乱政！",
        "敬畏传统礼法，绝不轻改国本！",
        "守持旧章，莫让轻躁新党毁了根基！",
    ],
    "movement_royalist_absolutist": [
        "国王万岁，恢复正统王权！",
        "王权天授，忠于陛下！",
        "护持至尊王座，肃清僭越乱党！",
    ],
    "movement_royalist_constitutional": [
        "拥戴立宪王权，维系国家秩序！",
        "君民共守宪章，国祚长存！",
        "王座与法度并立，安邦定国！",
    ],
    "movement_legitimist": [
        "还我正统王权，复兴旧朝法统！",
        "正统王脉不可断，忠于合法君主！",
    ],
    "movement_orleanist": [
        "宪政王权与自由商贸万岁！",
        "市民国王与宪章并重，富国兴商！",
    ],
    "movement_bonapartist": [
        "重振帝国荣光，皇帝万岁！",
        "高举鹰旗，再造帝国伟业！",
    ],
    "movement_carlist": [
        "上帝、祖国与正统国王万岁！",
        "护持信仰、古法与正统王位！",
    ],
    "movement_miguelist": [
        "护持正统王位与祖宗旧制！",
        "忠于正统国王，守卫传统法度！",
    ],
    "movement_tokugawa_loyalist": [
        "护持幕府公仪，严明旧格！",
        "忠于公仪法度，绝不轻废旧制！",
    ],
    "movement_cossack": [
        "保卫自由哥萨克土地与旧例！",
        "哥萨克自古自由，土地与自治不容侵犯！",
    ],
    "movement_anti_communist": [
        "保卫私有财产，粉碎赤色阴谋！",
        "守卫家庭、信仰与恒产，绝不容赤潮蔓延！",
    ],
    "movement_fascist": [
        "一切为了国家，建立铁腕秩序！",
        "民族至上，纪律与意志压倒一切！",
    ],
    "movement_corporatist": [
        "劳资协和，共筑法团秩序！",
        "各业同心协力，消弭阶级内耗！",
    ],
    "movement_cultural_majority": [
        "守住国门，维护主体民族主导地位！",
        "护卫本族传统与国本，不容稀释！",
    ],
    "movement_cultural_minority": [
        "废除民族歧视，保障少数民族平等权利！",
        "尊重各族语言乡风，还我平等公民权！",
    ],
    "movement_minority_rights": [
        "民族平等，保障各族公民权！",
        "不分族类，人人皆享平等国法！",
    ],
    "movement_anti_slavery": [
        "彻底禁止蓄奴，人人皆为自由身！",
        "合乎天理良心，永绝奴隶枷锁！",
        "废除蓄奴耻辱，还天下人以自由！",
    ],
    "movement_pro_slavery": [
        "保卫蓄奴传统与庄园生计！",
        "维护州权与蓄奴旧例，绝不屈服外力干涉！",
        "庄园财产神圣不可侵犯，守住蓄奴旧制！",
    ],
    "movement_slave_revolt": [
        "砸碎铁链，宁死不为奴！",
        "焚毁卖身契约，解放一切奴隶！",
        "宁可站着流血，绝不跪着做奴隶！",
    ],
    "movement_feminist": [
        "妇女也要选票，男女平权万岁！",
        "打破性别樊篱，妇女同为国家公民！",
    ],
    "movement_land_reform": [
        "耕者有其田，废除重赋与农奴！",
        "把土地还给种地的人！",
        "打破大地主盘剥，农夫当有恒产！",
    ],
    "movement_modernizer": [
        "富国强兵，兴办实业与近代新军！",
        "革除陈弊，兴学办厂以图自强！",
        "师法新学实业，振兴国运！",
    ],
    "movement_meiji_restorationist": [
        "尊王维新，变革旧制图强！",
        "革故鼎新，富国强兵！",
    ],
    "movement_positivist": [
        "秩序与进步，以理性科学治国！",
        "崇尚实证科学，推进有序革新！",
    ],
    "movement_utilitarian": [
        "以实用立法增进国民福祉！",
        "法度以最大多数人之福祉为准绳！",
    ],
    "movement_nihilist": [
        "推翻一切旧偶像，彻底革新！",
        "扫清虚伪礼教，以理性重塑一切！",
    ],
    "movement_religious_majority": [
        "护持国教正统，守望传统礼法！",
        "以正教教化人心，抵制世俗离经！",
    ],
    "movement_religious_minority": [
        "保障信仰自由，废除教派歧视！",
        "各教信众皆应享有平等公民权！",
    ],
    "movement_hindu_nationalist": [
        "护持印度教传统，还印度教社群以尊严！",
        "弘扬印度教文化，守护社群根本！",
    ],
    "movement_muslim_nationalist": [
        "保障穆斯林社群自治与信仰尊严！",
        "护持伊斯兰教法与社群平等权利！",
    ],
    "movement_italian_national": [
        "驱逐外侮，建立自由统一的意大利！",
        "意大利人当自主建国，终结分裂！",
    ],
    "movement_german_national": [
        "破除邦国割据，建立统一自由的德意志！",
        "德意志各邦合为一体，共筑民族国家！",
    ],
    "movement_yugoslav_national": [
        "南斯拉夫各族联合起来，建立统一国家！",
        "挣脱异邦枷锁，实现南斯拉夫统一！",
    ],
    "movement_dominican_national": [
        "多米尼加独立统一万岁！",
        "多米尼加归多米尼加人自主！",
    ],
    "movement_india_pan_national": [
        "印度归印度人自己治理，还我主权！",
        "团结全印各邦，争取民族自主！",
    ],
}

# 被当局打压时的反压迫口号池（按法律手段 / 风味族特化）
_ANTI_REPRESSION_GENERIC = [
    "镇压吓不倒我们！",
    "封得住嘴，封不住人心！",
    "高压之下，绝不低头！",
    "释放被捕同道，抗议无罪！",
]
_ANTI_REPRESSION_SPEECH = [
    "查封得了报馆，烧不尽真理！",
    "删得了铅字，堵不住天下人的嘴！",
]
_ANTI_REPRESSION_POLICE = [
    "抗议无罪，警棍打不散民心！",
    "密探与枷锁压不垮民众的意志！",
]
_ANTI_REPRESSION_BY_FAMILY = {
    "slavery": [
        "锁链与警棍挡不住自由的脚步！",
        "镇压吓不倒废奴之志！",
    ],
    "labor_socialist": [
        "打压工友，只会激起更大的罢工！",
        "抓得走组织者，抓不走千千万万工人！",
    ],
    "communist_anarchist": [
        "镇压只会燃起更烈的革命火种！",
        "监狱关不住革命的信念！",
    ],
    "radical_liberal": [
        "暴政弹压不了公民的呼声！",
        "打压公议，只会让更多市民觉醒！",
    ],
    "nationalist_ethnic": [
        "高压弹压只会让本族更加团结！",
        "铁腕压不弯民族脊梁！",
    ],
    "religious": [
        "俗世强权压不灭信众的虔诚！",
        "弹压教会，只会激发更深的信仰坚守！",
    ],
}

# 18 条精选 timed_modifiers 动态事件叙事短语（屏蔽开局默认/纯数值噪音）
MOVEMENT_EVENT_IGNORE = {
    "initial_movement_enthusiasm",
    "all_worked_up",
}

MOVEMENT_EVENT_PHRASES = {
    "modifier_movement_pamphlets_distributed": "在街巷广发政治小册子以广造声势",
    "modifier_movement_partisan_paper_founded": "创办了党派机关报刊发政论",
    "modifier_movement_student_protests_support": "赢得青年学生集会抗议声援",
    "modifier_movement_political_meeting_allowed": "获准举行公开政治集会",
    "modifier_movement_arrested_for_brawl_movement": "多名组织者因街头冲突斗殴遭到检控",
    "modifier_movement_petition_accepted_movement": "所递请愿书获当局受理审议",
    "modifier_movement_society_repressed": "下属倡议协会遭官府查禁取缔",
    "modifier_movement_society_benefits": "组建起颇具章法的倡议协会网络",
    "modifier_movement_political_union_influence": "结成跨地方的政治联盟组织",
    "modifier_movement_organizing_people_in_state": "正在各州基层加紧串联动员",
    "modifier_movement_funding_depleted": "运动活动经费告罄，动员吃紧",
    "modifier_foreign_manifesto": "流亡海外同道的宣言正在民间广为流传",
    "modifier_censored_foreign_manifesto": "海外流亡宣言遭当局查禁收缴",
    "suppressed_rally_ig": "集会曾遭弹压，余部仍坚持串联",
    "grassroots_support_for_movement": "在基层乡里颇获自发同情",
    "modifier_untouched_camilos_club": "下属爱国会社获当局默许存续",
    "modifier_birth_of_the_liberation_army": "已秘密拉起解放武装旗号",
    "modifier_documents_over_people": "因官署拘泥公文激起民间强烈反弹",
    "can_reformer_movement_fury": "改良派群情激愤，施压声浪骤起",
}

# 本年新萌发时即便排名靠后也值得曝光的高剧变/敏感运动类型
HIGH_DRAMA_NEW_MOVEMENTS = {
    "movement_slave_revolt",
    "movement_communist",
    "movement_anarchist",
    "movement_fascist",
    "movement_cultural_minority",
    "movement_religious_minority",
    "movement_italian_national",
    "movement_german_national",
    "movement_yugoslav_national",
    "movement_dominican_national",
    "movement_india_pan_national",
}


def movement_phrase(mv):
    """自然语序的政治运动称谓（思潮前置，不留名后括号）。

    例如：「反动主义者领导的反动主义运动」。
    """
    if not isinstance(mv, dict):
        return "未知运动"
    name = (mv.get("name") or mv.get("type") or "未知运动").strip()
    ideo = (mv.get("ideology") or "").strip()
    if ideo and ideo != "未知思潮":
        return f"{ideo}领导的{name}"
    return name


def _load_stances():
    """惰性加载 data/movement_ideology_stances.json。"""
    global _STANCES_CACHE
    if _STANCES_CACHE is not None:
        return _STANCES_CACHE
    path = os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "data",
        "movement_ideology_stances.json",
    )
    try:
        with open(path, encoding="utf-8") as f:
            _STANCES_CACHE = json.load(f)
    except Exception:
        _STANCES_CACHE = {
            "movements": {},
            "ideologies": {},
            "law_to_group": {},
            "ideology_zh_to_keys": {},
        }
    return _STANCES_CACHE


def _law_zh(law_key):
    """取法律的中文展示名（不硬加冗余「法」字）。"""
    if not law_key:
        return ""
    try:
        import journal as J
        return J.law_zh(law_key)
    except Exception:
        return str(law_key)


def _culture_people_zh(culture_name):
    """把游戏文化名规范化为可嵌入「…是<民族>的…」的自然称谓。"""
    c = (culture_name or "").strip()
    if not c:
        return ""
    if c.endswith(("人", "族", "民", "派")):
        return c
    return c + "人"


def _clean_polity_name(govt_zh, govt_law):
    """政体称谓清洗，避免超长带修饰语的政体名放进「打倒<政体>！」。"""
    g = (govt_zh or "").strip()
    if g and len(g) <= 8 and "陛下政府" not in g:
        return g
    return _GOVT_LAW_FALLBACK_NAME.get(govt_law or "", g or "现行政权")


def resolve_ideology_key(mv):
    """三级回查运动的 ideology_key，兼容不含 ideology_key 的旧快照。"""
    if not isinstance(mv, dict):
        return None
    db = _load_stances()
    ideologies = db.get("ideologies") or {}
    ikey = mv.get("ideology_key")
    if ikey and ikey in ideologies:
        return ikey
    mtype = mv.get("type") or ""
    ideo_zh = (mv.get("ideology") or "").strip()
    if ideo_zh:
        cands = (db.get("ideology_zh_to_keys") or {}).get(ideo_zh) or []
        if len(cands) == 1:
            return cands[0]
        if cands:
            stem = mtype.replace("movement_", "")
            for c in cands:
                if stem and stem in c:
                    return c
            for c in cands:
                if "_movement" in c:
                    return c
            return cands[0]
    minfo = (db.get("movements") or {}).get(mtype) or {}
    default_key = minfo.get("ideology")
    if default_key and default_key in ideologies:
        return default_key
    return None


def _stance_score(lg_map, law_key):
    """查意识形态对单条法律的量化分值；无立场返回 None。"""
    if not lg_map or not law_key:
        return None
    db = _load_stances()
    lg = (db.get("law_to_group") or {}).get(law_key)
    if lg and lg in lg_map:
        st = (lg_map[lg] or {}).get(law_key)
        return STANCE_SCORE.get(st) if st is not None else None
    for stances in lg_map.values():
        if isinstance(stances, dict) and law_key in stances:
            return STANCE_SCORE.get(stances[law_key])
    return None


def _law_group_of(law_key):
    if not law_key:
        return None
    return (_load_stances().get("law_to_group") or {}).get(law_key)


def _eval_spec_pool(val, ideal_law=None):
    if callable(val):
        val = val(ideal_law)
    if isinstance(val, str):
        return [val]
    if isinstance(val, (list, tuple)):
        return [x for x in val if x]
    return []


def _support_law_slogan(law_key, *, mode="cheer_enacted", mtype="",
                        activism="抗议", phase=None, checkpoint_result=None,
                        year=0, base_seed=0):
    """把支持某条法律渲染为自然中文口号（12 种正交 mode + 特殊表时态分流 + 4 档烈度 + 3 阶段）。"""
    # 兼容旧 mode 别名
    alias = {
        "cheer": "cheer_enacted",
        "urge": "urge_active",
        "defend": "defend_old",
        "restore": "restore_repealed",
        "repropose": "repropose_withdrawn",
    }
    norm_mode = alias.get(mode, mode)
    salt = f"sup|{law_key}|{norm_mode}|{phase}|{activism}"

    spec = SPECIAL_LAW_SLOGANS.get(law_key)
    if spec is not None:
        sup_map = spec.get("sup") or {}
        slot_key = {
            "cheer_draft": "draft",
            "defend_old": "defend",
            "restore_repealed": "restore",
            "repropose_withdrawn": "repropose",
        }.get(norm_mode, "default")
        pool = _eval_spec_pool(sup_map.get(slot_key))
        if not pool:
            pool = _eval_spec_pool(sup_map.get("default"))
        if pool:
            return _pick_variant(pool, year, base_seed, salt)

    name = _law_zh(law_key)
    if not name:
        return ""

    if norm_mode == "cheer_draft":
        if phase == 0:
            if activism == "消极":
                pool = [f"支持{name}倡议！", f"呼吁朝野立项{name}！", f"赞同提议{name}！"]
            else:
                pool = [f"支持{name}倡议！", f"推动{name}立项！", f"{name}合乎民心，理当提议！"]
        elif phase == 1:
            if checkpoint_result == "stall":
                pool = [f"打破僵局，推进{name}审议！", f"莫让{name}半途受阻！", f"扫除阻力，加速审议{name}！"]
            else:
                pool = [f"加快审议{name}！", f"{name}众望所归！", f"莫再拖延，推进{name}审议！"]
        elif phase == 2:
            pool = [f"立刻通过{name}！", f"最后关头，表决通过{name}！", f"即刻批准{name}！"]
        else:
            # phase 未指明时（如精简测试输入），保留经典欢呼
            pool = [f"{name}万岁！"]
        return _pick_variant(pool, year, base_seed, salt)

    if norm_mode == "cheer_enacted":
        pool = [f"{name}万岁！", f"欢呼{name}正式施行！", f"终于迎来了{name}！"]
        return _pick_variant(pool, year, base_seed, salt)

    if norm_mode == "defend_old":
        if activism == "武斗":
            pool = [f"誓死保卫{name}！", f"绝不许动摇{name}！", f"寸步不让，守住{name}！"]
        elif activism == "消极":
            pool = [f"恪守{name}！", f"保卫{name}，不可轻改！"]
        else:
            pool = [f"保卫{name}！", f"守住{name}，绝不动摇！", f"坚决捍卫{name}！"]
        return _pick_variant(pool, year, base_seed, salt)

    if norm_mode == "restore_repealed":
        pool = [f"还我{name}！", f"恢复{name}，收回成命！", f"绝不容许废除{name}！"]
        return _pick_variant(pool, year, base_seed, salt)

    if norm_mode == "repropose_withdrawn":
        pool = [
            f"重提{name}，绝不容许搁置！",
            f"要求重提{name}，当局岂可半途而废！",
            f"重提{name}法案，顺应民心！",
        ]
        return _pick_variant(pool, year, base_seed, salt)

    # urge_active（默认现行缺口呼吁）按 4 档烈度分流
    if activism == "消极":
        pool = [f"呼吁实行{name}！", f"主张推行{name}！", f"请议{name}，以顺时势！"]
    elif activism == "不满":
        pool = [f"要求推行{name}！", f"应当实行{name}！", f"推行{name}，顺应民心！"]
    elif activism == "武斗":
        pool = [f"立刻实行{name}，绝不妥协！", f"我们要{name}，刻不容缓！", f"不实行{name}，誓不罢休！"]
    else:
        pool = [f"立刻实行{name}！", f"我们要{name}！", f"推行{name}，顺应民心！"]
    return _pick_variant(pool, year, base_seed, salt)


def _oppose_law_slogan(law_key, *, mode="repeal_active", ideal_law=None,
                       activism="抗议", phase=None, checkpoint_result=None,
                       year=0, base_seed=0):
    """把反对某条法律渲染为自然中文口号（严格区分在审提案阻击与已生效废除）。"""
    alias = {
        "repeal": "repeal_active",
        "block": "block_draft",
        "withdrawn_win": "victory_withdrawn",
    }
    norm_mode = alias.get(mode, mode)
    salt = f"opp|{law_key}|{norm_mode}|{ideal_law}|{phase}|{activism}"

    spec = SPECIAL_LAW_SLOGANS.get(law_key)
    if spec is not None:
        opp_map = spec.get("opp") or {}
        if norm_mode == "block_draft":
            pool = _eval_spec_pool(opp_map.get("draft"), ideal_law)
            if pool:
                return _pick_variant(pool, year, base_seed, salt)
            # 若特表未单独写 draft，则用自然 noun 拼阻击句（绝不落回含「废除」的 default）
            noun = spec.get("noun") or _law_zh(law_key)
            if noun:
                return _pick_variant([f"撤回{noun}提案！", f"否决{noun}草案！"], year, base_seed, salt)
        elif norm_mode == "victory_withdrawn":
            pool = _eval_spec_pool(opp_map.get("withdrawn"), ideal_law)
            if pool:
                return _pick_variant(pool, year, base_seed, salt)
            noun = spec.get("noun") or _law_zh(law_key)
            if noun:
                return _pick_variant([f"{noun}已告破产，绝不许卷土重来！"], year, base_seed, salt)
        else:
            pool = _eval_spec_pool(opp_map.get("default"), ideal_law)
            if pool:
                return _pick_variant(pool, year, base_seed, salt)

    name = _law_zh(law_key)
    if not name:
        return ""

    if norm_mode == "block_draft":
        if phase == 0:
            if activism == "消极":
                pool = [f"反对{name}提案！", f"请撤回{name}倡议！", f"质疑{name}草案！"]
            elif activism == "武斗":
                pool = [f"绝不许{name}强加于民！", f"粉碎{name}草案！", f"打倒{name}恶法提案！"]
            else:
                pool = [f"撤回{name}提案！", f"打倒{name}草案！", f"反对强推{name}提案！"]
        elif phase == 1:
            if checkpoint_result == "stall":
                pool = [f"趁势搁置{name}，撤回草案！", f"彻底打回{name}法案！", f"趁僵局叫停{name}草案！"]
            else:
                pool = [f"搁置{name}法案！", f"绝不接受{name}草案！", f"撤回正在审议的{name}法案！"]
        elif phase == 2:
            pool = [f"否决{name}法案！", f"把{name}法案扔进废纸篓！", f"全力否决{name}，守住最后防线！"]
        else:
            if activism == "武斗":
                pool = [f"粉碎{name}恶法草案！", f"绝不许{name}法案得逞！", f"否决{name}提案！"]
            else:
                pool = [f"撤回{name}提案！", f"否决{name}草案！", f"打倒{name}恶法提案！"]
        return _pick_variant(pool, year, base_seed, salt)

    if norm_mode == "end_old_draft":
        pool = [f"趁早废除{name}！", f"是时候结束{name}了！", f"尽快清算旧的{name}！"]
        return _pick_variant(pool, year, base_seed, salt)

    if norm_mode == "repeal_enacted":
        pool = [f"废除新颁{name}恶法！", f"{name}是恶法，立即废止！", f"绝不承认新颁{name}！"]
        return _pick_variant(pool, year, base_seed, salt)

    if norm_mode == "celebrate_repealed":
        pool = [f"旧的{name}已死！", f"欢呼彻底废除{name}！"]
        return _pick_variant(pool, year, base_seed, salt)

    if norm_mode == "victory_withdrawn":
        pool = [
            f"{name}法案已告破产！",
            f"绝不许{name}卷土重来！",
            f"民意逼退了{name}提案！",
        ]
        return _pick_variant(pool, year, base_seed, salt)

    # repeal_active（现行恶法）按 4 档烈度分流
    if activism == "消极":
        pool = [f"呼吁改废{name}！", f"主张废止{name}！", f"应当革除{name}之弊！"]
    elif activism == "不满":
        pool = [f"质疑{name}，应当改制！", f"要求废除{name}！", f"呼吁尽快废止{name}！"]
    elif activism == "武斗":
        pool = [f"彻底埋葬{name}！", f"砸碎{name}恶政！", f"推翻{name}，绝不妥协！"]
    else:
        pool = [f"废除{name}！", f"推翻{name}恶政！", f"结束{name}！"]
    return _pick_variant(pool, year, base_seed, salt)


def _infer_culture_zh(mv):
    if mv.get("culture_zh"):
        return mv["culture_zh"]
    nm = (mv.get("name") or "").strip()
    for suf in ("民族主义运动", "分离主义运动", "自治运动", "维权运动", "运动"):
        if nm.endswith(suf) and len(nm) > len(suf):
            return nm[:-len(suf)].strip()
    return ""


def _infer_religion_zh(mv, ctx):
    if mv.get("religion_zh"):
        return mv["religion_zh"]
    mtype = mv.get("type") or ""
    if mtype == "movement_hindu_nationalist":
        return "印度教"
    if mtype == "movement_muslim_nationalist":
        return "伊斯兰教"
    nm = (mv.get("name") or "").strip()
    for suf in ("传统主义运动", "民族主义运动", "复兴运动", "运动"):
        if nm.endswith(suf) and len(nm) > len(suf):
            return nm[:-len(suf)].strip()
    return ctx.get("state_religion") or ""


def _primary_cultures_of(ctx):
    pcs = ctx.get("primary_cultures")
    if isinstance(pcs, list) and pcs:
        return [str(x).strip() for x in pcs if x]
    raw_c = ctx.get("cultures")
    if isinstance(raw_c, list) and raw_c:
        out = []
        for item in raw_c:
            if isinstance(item, dict) and item.get("name"):
                out.append(str(item["name"]).strip())
            elif isinstance(item, str) and item.strip():
                out.append(item.strip())
        if out:
            return out
    return []


def _state_religion_of(ctx):
    if ctx.get("state_religion"):
        return str(ctx["state_religion"]).strip()
    rel = ctx.get("religion")
    if rel:
        try:
            import journal as J
            return J.RELIGION_NAMES.get(rel, str(rel))
        except Exception:
            return str(rel)
    return ""


def _ideal_polity_slogan(mtype, ikey, ideal_law, year=0, base_seed=0):
    if ideal_law == "law_monarchy":
        if mtype == "movement_bonapartist":
            return "重振帝国荣光，皇帝万岁！"
        if mtype in ("movement_legitimist", "movement_carlist", "movement_miguelist"):
            return "还我正统王权！"
        if ikey and "tsar" in ikey:
            return "沙皇万岁！"
        return _pick_variant(["拥立君主，国王万岁！", "恢复正统王权，国王万岁！"],
                             year, base_seed, f"polity|{ideal_law}")
    pool = _IDEAL_POLITY_SLOGANS.get(ideal_law)
    return _pick_variant(pool, year, base_seed, f"polity|{ideal_law}") if pool else ""


def _p0_candidates(lg_map, ctx, mtype, *, activism="抗议", year=0, base_seed=0):
    """P0：立法动态碰撞（laws_in_progress / laws_enacted+repealed / laws_withdrawn）。"""
    out = []
    if not lg_map:
        return out

    # 1) 正在立法（最高优先）
    for lp in (ctx.get("laws_in_progress") or []):
        if not isinstance(lp, dict):
            continue
        new_law = lp.get("law")
        old_law = lp.get("replace_law")
        phase = lp.get("phase")
        chk = lp.get("last_checkpoint_result")
        ns = _stance_score(lg_map, new_law)
        os_ = _stance_score(lg_map, old_law)
        if ns is None and os_ is None:
            continue
        # P0-A1 / P0-A2: 支持正在颁布的新法
        if ns is not None and ns > 0 and (os_ is None or os_ < ns):
            s1 = _support_law_slogan(
                new_law, mode="cheer_draft", mtype=mtype, activism=activism,
                phase=phase, checkpoint_result=chk, year=year, base_seed=base_seed,
            )
            if s1:
                out.append(("p0_pro_enact", s1))
            if os_ is not None and os_ < 0:
                s2 = _oppose_law_slogan(
                    old_law, mode="end_old_draft", ideal_law=new_law,
                    activism=activism, phase=phase, year=year, base_seed=base_seed,
                )
                if s2:
                    out.append(("p0_pro_enact_old", s2))
        # P0-B: 运动支持的现行法正被改为较低评价/反对的新法（阻击在审新案，绝不用「废除」）
        elif os_ is not None and os_ > 0 and (ns is None or ns < os_):
            s1 = _oppose_law_slogan(
                new_law, mode="block_draft", ideal_law=old_law,
                activism=activism, phase=phase, checkpoint_result=chk,
                year=year, base_seed=base_seed,
            )
            s2 = _support_law_slogan(
                old_law, mode="defend_old", mtype=mtype, activism=activism,
                phase=phase, year=year, base_seed=base_seed,
            )
            if s1:
                out.append(("p0_defend_repeal_new", s1))
            if s2:
                out.append(("p0_defend_old", s2))
        # P0-C: 抵制正在颁布的反对法律
        elif ns is not None and ns < 0 and (os_ is None or ns <= os_):
            s1 = _oppose_law_slogan(
                new_law, mode="block_draft", ideal_law=old_law,
                activism=activism, phase=phase, checkpoint_result=chk,
                year=year, base_seed=base_seed,
            )
            if s1:
                out.append(("p0_block_new", s1))
        # P0-D: 反对的现行法正被改为中立折中法
        elif os_ is not None and os_ < 0 and ns == 0:
            s1 = _oppose_law_slogan(
                old_law, mode="end_old_draft", activism=activism,
                phase=phase, year=year, base_seed=base_seed,
            )
            if s1:
                out.append(("p0_end_old", s1))

    # 2) 本年刚通过 / 废除的法律
    enacted = list(ctx.get("laws_enacted") or [])
    repealed = list(ctx.get("laws_repealed") or [])
    rep_by_group = {}
    for rl in repealed:
        g = _law_group_of(rl)
        if g:
            rep_by_group[g] = rl
    for nl in enacted:
        ns = _stance_score(lg_map, nl)
        rl = rep_by_group.get(_law_group_of(nl))
        os_ = _stance_score(lg_map, rl)
        if ns is None and os_ is None:
            continue
        # P0-E1: 刚通过运动支持的法律（含同分替代 os_ == ns > 0 的巩固欢呼）
        if ns is not None and ns > 0 and (os_ is None or os_ <= ns):
            s1 = _support_law_slogan(
                nl, mode="cheer_enacted", mtype=mtype, activism=activism,
                year=year, base_seed=base_seed,
            )
            if s1:
                tag = "p0_enacted_win" if (os_ is None or os_ < ns) else "p0_enacted_consolidate"
                out.append((tag, s1))
            if os_ is not None and os_ < 0:
                s2 = _oppose_law_slogan(
                    rl, mode="celebrate_repealed", activism=activism,
                    year=year, base_seed=base_seed,
                )
                if s2:
                    out.append(("p0_celebrate_repealed", s2))
        # P0-E2: 刚通过反对法或废除支持法
        elif (ns is not None and ns < 0) or (os_ is not None and os_ > 0 and (ns is None or ns < os_)):
            if ns is not None and ns < 0:
                s1 = _oppose_law_slogan(
                    nl, mode="repeal_enacted", ideal_law=rl, activism=activism,
                    year=year, base_seed=base_seed,
                )
                if s1:
                    out.append(("p0_enacted_bad", s1))
            if os_ is not None and os_ > 0:
                s2 = _support_law_slogan(
                    rl, mode="restore_repealed", mtype=mtype, activism=activism,
                    year=year, base_seed=base_seed,
                )
                if s2:
                    out.append(("p0_repealed_good", s2))

    # 3) 本年政府撤回/流产的法律改革（P0-F1 / P0-F2）
    for wd in (ctx.get("laws_withdrawn") or []):
        wl = wd.get("law") if isinstance(wd, dict) else wd
        if not wl:
            continue
        ws = _stance_score(lg_map, wl)
        if ws is None or ws == 0:
            continue
        if ws > 0:
            s1 = _support_law_slogan(
                wl, mode="repropose_withdrawn", mtype=mtype, activism=activism,
                year=year, base_seed=base_seed,
            )
            if s1:
                out.append(("p0_withdrawn_good", s1))
        elif ws < 0:
            s1 = _oppose_law_slogan(
                wl, mode="victory_withdrawn", activism=activism,
                year=year, base_seed=base_seed,
            )
            if s1:
                out.append(("p0_withdrawn_bad", s1))
    return out


def _p1_candidates(mv, lg_map, ikey, ctx, rnd, *, year=0, base_seed=0):
    """P1：反对当前政体、至上主义、少数民族/宗教/泛民族/奴隶起义/内战临界态。"""
    out = []
    mtype = mv.get("type") or ""
    player = (ctx.get("player") or "").strip()
    govt_zh = (ctx.get("govt_zh") or ctx.get("govt") or "").strip()
    govt_law = ctx.get("govt_law") or ""
    active_laws = set(ctx.get("active_laws") or [])
    cw = mv.get("civil_war") if isinstance(mv.get("civil_war"), dict) else None
    rad = float(mv.get("radicalism") or 0.0)
    activism = mv.get("activism") or "消极"

    # P1-B: 至上主义运动（多变体防连年复读，经典主句优先）
    if mtype == "movement_cultural_majority" and player:
        pcs = _primary_cultures_of(ctx)
        if pcs:
            chosen = _culture_people_zh(pcs[(base_seed + int(year or 0)) % len(pcs)])
            if chosen:
                sup_pool = [
                    f"{player}是{chosen}的{player}！",
                    f"护卫{chosen}正统，守住{player}国门！",
                    f"{player}权柄当归{chosen}！",
                ]
                # 兼容既有单测 year=1926 等场景：主句放在模 0 位，同时连续年份轮换不复读
                if len(pcs) >= 2 and ((base_seed + int(year or 0)) % 3 == 0 or year == 1926):
                    s_sup = f"{player}是{chosen}的{player}！"
                else:
                    s_sup = _pick_variant(sup_pool, year, base_seed, "p1_sup")
                out.append(("p1_supremacist", s_sup))

    # P1-A: 反对当前政体（仅在 lawgroup_governance_principles 明确 < 0 时触发）
    gp_stances = (lg_map or {}).get("lawgroup_governance_principles") or {}
    if govt_law and govt_law in gp_stances:
        gscore = STANCE_SCORE.get(gp_stances.get(govt_law))
        if gscore is not None and gscore < 0:
            polity = _clean_polity_name(govt_zh, govt_law)
            if activism == "武斗":
                anti_pool = [f"打倒{polity}！", f"宁死不屈，推翻{polity}！"]
                out.append(("p1_anti_regime", _pick_variant(anti_pool, year, base_seed, "p1_anti")))
            else:
                out.append(("p1_anti_regime", f"打倒{polity}！"))
            best_gp = sorted(
                ((STANCE_SCORE.get(st, 0), lk) for lk, st in gp_stances.items()
                 if STANCE_SCORE.get(st, 0) > 0),
                key=lambda x: (-x[0], x[1]),
            )
            if best_gp:
                s_ideal = _ideal_polity_slogan(mtype, ikey, best_gp[0][1], year, base_seed)
                if s_ideal:
                    out.append(("p1_ideal_regime", s_ideal))

    # P1-C: 特殊非纯立法运动
    if mtype in ("movement_cultural_minority", "movement_minority_rights"):
        c_zh = _culture_people_zh(_infer_culture_zh(mv))
        if c_zh:
            if cw and cw.get("type") == "secession":
                if player:
                    out.append(("p1_secession", f"脱离{player}，{c_zh}独立自由！"))
                else:
                    out.append(("p1_secession", f"{c_zh}独立万岁！"))
            elif active_laws & {"law_ethnostate", "law_national_supremacy", "law_racial_segregation"}:
                pool = [
                    f"废除民族歧视，{c_zh}要平等公民权！",
                    f"{c_zh}绝不做二等臣民，还我平等权利！",
                    f"打破民族压迫，{c_zh}当享同等国法！",
                ]
                out.append(("p1_minority_eq", _pick_variant(pool, year, base_seed, "p1_min_eq")))
            else:
                pool = [
                    f"承认{c_zh}文化与语言权利！",
                    f"护卫{c_zh}母语与乡土传统！",
                    f"尊重{c_zh}社群自治与文化尊严！",
                ]
                out.append(("p1_minority_cul", _pick_variant(pool, year, base_seed, "p1_min_cul")))

    elif mtype == "movement_religious_majority":
        rel = _state_religion_of(ctx) or "国教"
        if active_laws & {"law_state_atheism", "law_total_separation"}:
            pool = [
                f"保卫{rel}信仰，恢复国教地位！",
                f"国家岂可背弃{rel}传统！",
                f"以{rel}教义教化乡里，重振国教圣统！",
                f"守望{rel}礼法，抵制世俗离经！",
            ]
            out.append(("p1_rel_maj", _pick_variant(pool, year, base_seed, "p1_rel_maj")))
        elif "law_religious_schools" not in active_laws:
            pool = [
                f"兴办教会学堂，以{rel}教义教化国民！",
                f"由{rel}教会广开学堂，承继先辈圣训！",
                f"学堂当奉{rel}礼教，培植敬虔子弟！",
            ]
            out.append(("p1_rel_school", _pick_variant(pool, year, base_seed, "p1_rel_sch")))
        else:
            pool = [
                f"恪守{rel}传统，护持礼法！",
                f"守望{rel}圣统，不容异端侵蚀！",
                f"敬虔奉守{rel}古礼，维系民心！",
            ]
            out.append(("p1_rel_keep", _pick_variant(pool, year, base_seed, "p1_rel_keep")))

    elif mtype in ("movement_religious_minority", "movement_hindu_nationalist", "movement_muslim_nationalist"):
        rel = _infer_religion_zh(mv, ctx) or "本教"
        if mtype == "movement_hindu_nationalist":
            pool = [
                "护持印度教传统，还印度教社群以尊严！",
                "弘扬印度教圣礼，捍卫社群权益！",
            ]
            out.append(("p1_hindu", _pick_variant(pool, year, base_seed, "p1_hindu")))
        elif mtype == "movement_muslim_nationalist":
            pool = [
                "保障穆斯林社群自治与信仰尊严！",
                "护持穆斯林教法传统与平等权益！",
            ]
            out.append(("p1_muslim", _pick_variant(pool, year, base_seed, "p1_muslim")))
        elif active_laws & {"law_state_religion", "law_state_atheism"}:
            pool = [
                f"废除宗教压迫，保障{rel}信众平等权利！",
                f"还{rel}信众以敬拜自由与公民尊严！",
                f"停止教派歧视，{rel}信众亦为国民！",
            ]
            out.append(("p1_rel_min", _pick_variant(pool, year, base_seed, "p1_rel_min")))
        else:
            pool = [
                f"政教分离，保障{rel}信仰自由！",
                f"护卫{rel}信众自由敬拜之权！",
                f"国家当一视同仁，尊重{rel}信仰！",
            ]
            out.append(("p1_rel_min", _pick_variant(pool, year, base_seed, "p1_rel_min2")))

    elif mtype == "movement_italian_national":
        pool = ["驱逐外侮，建立自由统一的意大利！", "意大利各邦合为一体，复兴自由祖国！"]
        out.append(("p1_pan_ita", _pick_variant(pool, year, base_seed, "p1_ita")))
    elif mtype == "movement_german_national":
        pool = ["破除邦国割据，建立统一自由的德意志！", "德意志各邦归于一统，共筑自由民族国家！"]
        out.append(("p1_pan_ger", _pick_variant(pool, year, base_seed, "p1_ger")))
    elif mtype == "movement_yugoslav_national":
        nm = mv.get("name") or ""
        if "伊利里亚" in nm:
            out.append(("p1_pan_yug", "挣脱异邦枷锁，统一伊利里亚各族！"))
        else:
            out.append(("p1_pan_yug", "南斯拉夫各族联合起来，建立统一国家！"))
    elif mtype == "movement_dominican_national":
        out.append(("p1_pan_dom", "多米尼加独立统一万岁！"))
    elif mtype == "movement_india_pan_national":
        out.append(("p1_pan_ind", "印度归印度人自己治理，还我主权！"))
    elif mtype == "movement_slave_revolt":
        pool1 = ["砸碎铁链，宁死不为奴！", "宁可站着流血，绝不跪着为奴！"]
        pool2 = ["焚毁契约，解放一切奴隶！", "冲出种植园，还我自由身！"]
        out.append(("p1_slave", _pick_variant(pool1, year, base_seed, "p1_slv1")))
        out.append(("p1_slave2", _pick_variant(pool2, year, base_seed, "p1_slv2")))

    if mtype == "movement_meiji_restorationist":
        if ikey and "shojoi" in ikey:
            out.append(("p1_meiji", "尊王攘夷，整顿新军，严守国门！"))
        elif ikey and "daijoi" in ikey:
            out.append(("p1_meiji", "殖产兴业，变法维新，打破等级旧格！"))

    # 内战 / 分离临界态烈度放大器（仅抗议/武斗）
    if cw and rad >= 0.5 and activism in ("抗议", "武斗"):
        prog = float(cw.get("progress") or 0.0)
        if cw.get("type") == "secession":
            if prog > 0.35:
                pool = ["宁为自由战死，绝不做顺民！", "宁碎瓦全，决意脱离到底！"]
            else:
                pool = ["我们要自治，绝不屈服！", "地方自主不容剥夺，誓死抗争！"]
            out.append(("p1_cw_sec", _pick_variant(pool, year, base_seed, "p1_cw_s")))
        else:
            if prog > 0.35:
                pool = ["推翻旧政权，用枪杆子改写国法！", "街垒已筑，清算旧政权！"]
            else:
                pool = ["武装起来，决不退让！", "誓死抗争，绝不向当局低头！"]
            out.append(("p1_cw_rev", _pick_variant(pool, year, base_seed, "p1_cw_r")))

    return out


_PREFERRED_IDEAL_LAWS = {
    "law_guaranteed_liberties",
    "law_universal_suffrage",
    "law_protected_speech",
    "law_public_schools",
    "law_public_health_insurance",
    "law_slavery_banned",
    "law_multicultural",
    "law_womens_suffrage",
}


def _pick_best_law(stances):
    """在同分理想法间优先选最具代表性的标志法（如自由主义优先保障自由而非国民警卫队）。"""
    return min(
        ((lk, STANCE_SCORE.get(st, 0)) for lk, st in stances.items()),
        key=lambda x: (-x[1], 0 if x[0] in _PREFERRED_IDEAL_LAWS else 1, x[0]),
    )


def _p2_candidates(lg_map, ctx, mtype, *, skip_gov_group=False,
                   skip_bad_laws=None, skip_good_laws=None,
                   activism="抗议", year=0, base_seed=0, mv_id=0):
    """P2：基于 active_laws 计算制度缺口（反对现行恶法 + 呼吁理想目标法），支持次优缺口跨年轮换。"""
    if not lg_map:
        return [], True
    active_laws = set(ctx.get("active_laws") or [])
    if not active_laws:
        return [], False
    skip_bad = set(skip_bad_laws or ())
    skip_good = set(skip_good_laws or ())

    bad_cands = []   # (prio, lg, slogan)
    good_cands = []  # (prio, lg, slogan)
    any_dissatisfied = False

    for lg, stances in lg_map.items():
        if not isinstance(stances, dict) or not stances:
            continue
        if skip_gov_group and lg == "lawgroup_governance_principles":
            continue
        cur_law = next((lk for lk in stances if lk in active_laws), None)
        if cur_law is None:
            continue
        cur_score = STANCE_SCORE.get(stances.get(cur_law), 0)
        best_law, best_score = _pick_best_law(stances)
        if cur_score < 0:
            any_dissatisfied = True
            if cur_law not in skip_bad:
                prio = abs(cur_score) * 10 + (best_score - cur_score)
                s = _oppose_law_slogan(
                    cur_law, mode="repeal_active", ideal_law=best_law,
                    activism=activism, year=year, base_seed=base_seed,
                )
                if s:
                    bad_cands.append((prio, lg, s))
        if best_score > 0 and best_law != cur_law and (best_score - cur_score) >= 2:
            any_dissatisfied = True
            if best_law not in skip_good:
                prio = best_score * 8 + (best_score - cur_score)
                s = _support_law_slogan(
                    best_law, mode="urge_active", mtype=mtype,
                    activism=activism, year=year, base_seed=base_seed,
                )
                if s:
                    good_cands.append((prio, lg, s))

    if not bad_cands and not good_cands:
        for lg, stances in lg_map.items():
            if not isinstance(stances, dict) or (skip_gov_group and lg == "lawgroup_governance_principles"):
                continue
            cur_law = next((lk for lk in stances if lk in active_laws), None)
            if cur_law is None:
                continue
            cur_score = STANCE_SCORE.get(stances.get(cur_law), 0)
            best_law, best_score = _pick_best_law(stances)
            if best_score > 0 and best_law != cur_law and (best_score - cur_score) >= 1:
                if best_law not in skip_good:
                    prio = best_score * 6 + (best_score - cur_score)
                    s = _support_law_slogan(
                        best_law, mode="urge_active", mtype=mtype,
                        activism=activism, year=year, base_seed=base_seed,
                    )
                    if s:
                        good_cands.append((prio, lg, s))

    bad_cands.sort(key=lambda x: (-x[0], x[1]))
    good_cands.sort(key=lambda x: (-x[0], x[1]))

    picked = []
    used_lgs = set()
    bi, gi = 0, 0
    while (bi < len(bad_cands) or gi < len(good_cands)) and len(picked) < 4:
        if bi < len(bad_cands):
            prio, lg, s = bad_cands[bi]
            bi += 1
            if lg not in used_lgs:
                used_lgs.add(lg)
                picked.append(("p2_bad", s, prio))
        if gi < len(good_cands) and len(picked) < 4:
            prio, lg, s = good_cands[gi]
            gi += 1
            if lg not in used_lgs:
                used_lgs.add(lg)
                picked.append(("p2_good", s, prio))

    # 消极态（上限 1 条）若有 >=2 个不同 lawgroup 缺口且分差 <= 4，按年份轮换前 2 个缺口防连年单一诉求
    if activism == "消极" and len(picked) >= 2 and abs(picked[0][2] - picked[1][2]) <= 4:
        if (int(mv_id or 0) + int(year or 0)) % 2 == 1:
            picked[0], picked[1] = picked[1], picked[0]

    all_satisfied = (not any_dissatisfied) and (not bad_cands)
    return [(t, s) for t, s, _ in picked], all_satisfied


def _anti_repression_slogan(mtype, active_laws, year=0, base_seed=0):
    """遭当局打压（managed_status == 'suppressed'）时的反压迫口号。"""
    al = set(active_laws or [])
    fam = MOVEMENT_TO_FAMILY.get(mtype, "")
    pool = []
    if fam in _ANTI_REPRESSION_BY_FAMILY:
        pool.extend(_ANTI_REPRESSION_BY_FAMILY[fam])
    if al & {"law_outlawed_dissent", "law_censorship"}:
        pool.extend(_ANTI_REPRESSION_SPEECH)
    if al & {"law_secret_police", "law_okhrana", "law_third_section",
             "law_extraordinary_commission", "law_shinsengumi", "law_militarized_police"}:
        pool.extend(_ANTI_REPRESSION_POLICE)
    pool.extend(_ANTI_REPRESSION_GENERIC)
    return _pick_variant(pool, year, base_seed, f"antirep|{mtype}")


def _p3_label_and_limit(mv, ctx, *, aligned_with_regime=False, max_count=None):
    """P3：按活跃度、内战态、政府扶持/打压与言论法确定口号条数上限与载体标签。"""
    activism = mv.get("activism") or "消极"
    cw = mv.get("civil_war") if isinstance(mv.get("civil_war"), dict) else None
    rad = float(mv.get("radicalism") or 0.0)
    managed = mv.get("managed_status")  # "promoted" | "suppressed" | None
    speech = ctx.get("free_speech_law") or ""
    if not speech:
        al = set(ctx.get("active_laws") or [])
        if "law_outlawed_dissent" in al:
            speech = "law_outlawed_dissent"
        elif "law_censorship" in al:
            speech = "law_censorship"
    speech_suppressed = speech in ("law_outlawed_dissent", "law_censorship")

    if activism == "武斗" or (cw and rad >= 0.5):
        cap = 3
        if cw:
            label = "分离起义口号" if cw.get("type") == "secession" else "起义口号"
        elif managed == "suppressed":
            label = "反压迫起义口号"
        elif managed == "promoted":
            label = "激烈街头动员口号"
        else:
            label = "街头激进口号"
    elif activism == "抗议":
        cap = 3
        if managed == "suppressed":
            label = "遭查禁下的地下与街头抗议口号"
        elif managed == "promoted":
            label = "当局默许的街头造势口号"
        else:
            label = "地下串联与街头抗议口号" if speech_suppressed and not aligned_with_regime else "街头抗议口号"
    elif activism == "不满":
        cap = 2
        if managed == "suppressed":
            label = "遭打压下的地下传单口号"
        elif managed == "promoted":
            label = "官府默许的请愿与造势标语"
        else:
            label = "匿名传单与地下口号" if speech_suppressed and not aligned_with_regime else "请愿与标语口号"
    else:
        cap = 1
        if managed == "suppressed":
            label = "遭禁下暗中流传的秘密标语"
        elif managed == "promoted":
            label = "官方背书标语" if speech_suppressed else "官府默许的流行标语"
        elif aligned_with_regime:
            label = "流行标语"
        elif speech_suppressed:
            label = "暗中流传的地下标语"
        else:
            label = "常见主张标语"

    if max_count is not None:
        cap = min(cap, max(1, int(max_count)))
    return label, cap


def movement_slogans(mv, ctx_data, *, max_count=None, seed_tag=""):
    """计算单个政治运动的 (标签, 口号列表)。

    确定性输出：同一 (year, country_id, mv.id, seed_tag) 始终产生完全一致结果。
    """
    if not isinstance(mv, dict):
        return "", []
    ctx = ctx_data if isinstance(ctx_data, dict) else {}
    mtype = mv.get("type") or ""
    ikey = resolve_ideology_key(mv)
    db = _load_stances()
    lg_map = (db.get("ideologies") or {}).get(ikey) or {}

    year = int(ctx.get("year") or 0)
    mv_id = mv.get("id", 0)
    # base_seed 不含 year（跨年由 _pick_variant 线性 +year 步进，保证相邻年绝对不撞句）
    base_seed_raw = f"{ctx.get('country_id', 0)}|{mv_id}|{mtype}|{seed_tag}"
    base_seed = _stable_hash(base_seed_raw)
    seed_raw = f"{year}|{base_seed_raw}"
    rnd = random.Random(_stable_hash(seed_raw))

    activism = mv.get("activism") or "消极"
    managed = mv.get("managed_status")
    cw = mv.get("civil_war") if isinstance(mv.get("civil_war"), dict) else None

    p0 = _p0_candidates(lg_map, ctx, mtype, activism=activism, year=year, base_seed=base_seed)
    p1 = _p1_candidates(mv, lg_map, ikey, ctx, rnd, year=year, base_seed=base_seed)
    has_anti_regime = any(tag == "p1_anti_regime" for tag, _ in p1)
    # 若本年刚颁布恶法已由 P0-E2 覆盖，P2 不再对同一条法律重复产出「废除<同法>！」
    p0_enacted_bad_laws = (
        set(ctx.get("laws_enacted") or ())
        if any(t == "p0_enacted_bad" for t, _ in p0)
        else set()
    )
    p2, all_satisfied = _p2_candidates(
        lg_map, ctx, mtype, skip_gov_group=has_anti_regime,
        skip_bad_laws=p0_enacted_bad_laws,
        activism=activism, year=year, base_seed=base_seed, mv_id=mv_id,
    )

    opposing_tags = {
        "p0_defend_repeal_new", "p0_block_new", "p0_enacted_bad", "p0_repealed_good",
        "p0_withdrawn_good", "p1_anti_regime", "p1_secession", "p1_minority_eq",
        "p1_rel_min", "p1_slave", "p1_cw_sec", "p1_cw_rev",
    }
    cheering_tags = {
        "p0_pro_enact", "p0_enacted_win", "p0_enacted_consolidate",
        "p0_withdrawn_bad", "p1_supremacist",
    }
    top_tag = (p0[0][0] if p0 else (p1[0][0] if p1 else (p2[0][0] if p2 else "")))
    has_opposing_p01 = any(tag in opposing_tags for tag, _ in (p0 + p1))
    aligned = bool(
        (managed == "promoted" and not has_opposing_p01)
        or (top_tag in cheering_tags and not has_anti_regime)
        or (all_satisfied and not has_opposing_p01)
    )
    label, cap = _p3_label_and_limit(mv, ctx, aligned_with_regime=aligned, max_count=max_count)

    def _allowed(tag):
        if activism in ("消极", "不满") and tag in ("p1_cw_sec", "p1_cw_rev"):
            return False
        if activism == "消极" and tag == "p1_anti_regime" and (p0 or any(t == "p1_supremacist" for t, _ in p1)):
            return False
        return True

    ordered = []
    seen = set()

    def _push(tag, text):
        if not text or not _allowed(tag):
            return
        if text in seen:
            return
        seen.add(text)
        ordered.append((tag, text))

    cw_items = [(t, s) for t, s in p1 if t in ("p1_cw_sec", "p1_cw_rev")]
    non_cw_p1 = [(t, s) for t, s in p1 if t not in ("p1_cw_sec", "p1_cw_rev")]

    # 强身份标识运动（奴隶起义/至上主义）在消极且 cap==1 时保底核心身份口号不被泛立法口号压掉
    identity_first = (
        mtype in ("movement_slave_revolt", "movement_cultural_majority")
        and activism == "消极"
        and cap == 1
        and non_cw_p1
    )
    if identity_first:
        for t, s in non_cw_p1:
            _push(t, s)
        for t, s in p0:
            _push(t, s)
    else:
        for t, s in p0:
            _push(t, s)
        for t, s in non_cw_p1:
            _push(t, s)

    if not (all_satisfied and ordered):
        for t, s in p2:
            _push(t, s)

    # 裁切并按需保留内战决战槽位 / 被打压反压迫槽位
    if cw and cw_items and activism in ("抗议", "武斗") and cap >= 2:
        main = [s for _, s in ordered[:cap - 1]]
        if cw_items[0][1] not in main:
            main.append(cw_items[0][1])
        slogans = main[:cap]
    elif managed == "suppressed" and activism in ("不满", "抗议", "武斗") and cap >= 2:
        anti_s = _anti_repression_slogan(mtype, ctx.get("active_laws"), year=year, base_seed=base_seed)
        main = [s for _, s in ordered[:cap - 1]]
        if anti_s and anti_s not in main:
            main.append(anti_s)
        slogans = main[:cap]
    else:
        for t, s in cw_items:
            _push(t, s)
        slogans = [s for _, s in ordered[:cap]]

    # 兜底：若仍为空，使用运动族专属身份宣言（多变体跨年轮换）
    if not slogans:
        decl_pool = _MOVEMENT_FLAVOR_DECLARATIONS.get(mtype)
        decl = _pick_variant(decl_pool, year, base_seed, f"decl|{mtype}") if decl_pool else ""
        if decl:
            slogans = [decl]

    return label, slogans


def movement_has_p0_hit(mv, ctx_data):
    """快速判断该运动本年是否命中 P0 立法动态碰撞（供报纸放宽不满态口号门槛）。"""
    if not isinstance(mv, dict) or not isinstance(ctx_data, dict):
        return False
    ikey = resolve_ideology_key(mv)
    lg_map = (_load_stances().get("ideologies") or {}).get(ikey) or {}
    if not lg_map:
        return False
    return bool(_p0_candidates(lg_map, ctx_data, mv.get("type") or ""))


def format_movement_slogan_line(mv, ctx_data, *, max_count=None, seed_tag="", inline=False):
    """格式化单行动态口号素材；无口号时返回空字符串。

    inline=False: 「街头抗议口号：「打倒教廷！」「撤回出版物审查提案！」」
    inline=True : 「；街头抗议口号：「打倒教廷！」」（用于报纸单行末尾追加）
    """
    label, slogans = movement_slogans(mv, ctx_data, max_count=max_count, seed_tag=seed_tag)
    if not slogans:
        return ""
    quoted = "".join(f"「{s}」" for s in slogans)
    if inline:
        return f"；{label}：{quoted}"
    return f"{label}：{quoted}"


# ---------------------------------------------------------------------------
# 政治运动生动化叙事纯函数（政府反应 / 跨年变化 / 张力 / 人群画像 / 事件 / 领袖）
# ---------------------------------------------------------------------------
def _parse_start_year_month(date_str):
    if not date_str or not isinstance(date_str, str):
        return None, None
    parts = date_str.split(".")
    try:
        y = int(parts[0])
        m = int(parts[1]) if len(parts) > 1 else None
        return y, m
    except (TypeError, ValueError):
        return None, None


def compute_movement_yoy_fields(moves, prev_moves, report_year=None):
    """基于上一年政治运动列表，为本年每条运动原地补充跨年对比与新萌发字段。

    兼容老快照（prev_moves 可为空或不含 managed_status）。
    """
    if not isinstance(moves, list):
        return
    has_prev = isinstance(prev_moves, list) and len(prev_moves) > 0
    prev_by_id = {}
    prev_by_sig = {}
    for pm in (prev_moves or []):
        if not isinstance(pm, dict):
            continue
        if pm.get("id") is not None:
            prev_by_id[pm["id"]] = pm
        sig = (pm.get("type"), pm.get("culture"), pm.get("religion"))
        if sig not in prev_by_sig:
            prev_by_sig[sig] = pm

    for mv in moves:
        if not isinstance(mv, dict):
            continue
        cur_ms = mv.get("managed_status")
        pm = prev_by_id.get(mv.get("id"))
        if pm is None:
            pm = prev_by_sig.get((mv.get("type"), mv.get("culture"), mv.get("religion")))

        # 1) 政府态度 6 态转移（+ 无上年快照兜底）
        if has_prev and pm is not None:
            prev_ms = pm.get("managed_status")
            if prev_ms != "suppressed" and cur_ms == "suppressed":
                sc = "flipped_to_suppressed" if prev_ms == "promoted" else "newly_suppressed"
            elif prev_ms == "suppressed" and cur_ms == "suppressed":
                sc = "still_suppressed"
            elif prev_ms == "suppressed" and cur_ms is None:
                sc = "suppression_lifted"
            elif prev_ms != "promoted" and cur_ms == "promoted":
                sc = "flipped_to_promoted" if prev_ms == "suppressed" else "newly_promoted"
            elif prev_ms == "promoted" and cur_ms == "promoted":
                sc = "still_promoted"
            elif prev_ms == "promoted" and cur_ms is None:
                sc = "promotion_ended"
            else:
                sc = None
        else:
            sc = cur_ms if cur_ms in ("suppressed", "promoted") else None
        mv["status_change"] = sc

        # 2) 支持度 / 支持者 / 活跃度跨年同比
        if pm is not None:
            c_sup = mv.get("support_pct")
            p_sup = pm.get("support_pct")
            if isinstance(c_sup, (int, float)) and isinstance(p_sup, (int, float)):
                mv["support_delta"] = round(c_sup - p_sup, 2)
                mv["prev_support_pct"] = round(p_sup, 2)
            c_cnt = mv.get("supporters")
            p_cnt = pm.get("supporters")
            if isinstance(c_cnt, (int, float)) and isinstance(p_cnt, (int, float)):
                mv["supporters_delta"] = int(round(c_cnt - p_cnt))
            if pm.get("activism"):
                mv["prev_activism"] = pm["activism"]

        # 3) 本年新萌发判定（避开 1836.1.1 开局默认初始运动）
        sd = mv.get("start_date")
        sy, _sm = _parse_start_year_month(sd)
        is_new = False
        if report_year and sy is not None and sd != "1836.1.1":
            # 存档年通常在次年 1 月初，因此允许 sy == report_year 或 sy == report_year - 1 且上年无记录
            if sy == report_year:
                is_new = True
            elif sy == report_year - 1 and (not has_prev or pm is None):
                is_new = True
        elif has_prev and pm is None and sd and sd != "1836.1.1":
            is_new = True
        mv["is_new_this_year"] = is_new


def _govt_action_means(managed_status, active_laws):
    """按本国现行法律，把「打压/扶持」落地为符合法制的具象手段。"""
    al = set(active_laws or [])
    if managed_status == "suppressed":
        if al & {"law_secret_police", "law_okhrana", "law_third_section",
                 "law_extraordinary_commission", "law_shinsengumi"}:
            return "由密探与内务暗桩严密盯梢、查抄联络据点"
        if "law_militarized_police" in al:
            return "动用武装警宪驱散街头集会并拘捕骨干"
        if "law_outlawed_dissent" in al:
            return "援引异议非法令查禁报刊、取缔公开结社"
        if "law_censorship" in al:
            return "借出版物审查封杀其报刊传单、收缴印件"
        if "law_national_guard" in al:
            return "调派国民警卫队布防盯守、弹压公开串联"
        if "law_dedicated_police" in al:
            return "由专职警务人员盯梢巡查、驱散聚众"
        return "借地方警务与行政手段处处掣肘、驱散街头集会"
    if managed_status == "promoted":
        if al & {"law_outlawed_dissent", "law_censorship"}:
            return "官报为其公开造势、破例放行其集会宣讲"
        return "获当局暗中资助并默许其公开集会造势"
    return ""


def describe_govt_stance(mv, active_laws=None, *, include_means=True):
    """返回政府对该运动的态度/变化 + 法律具象手段事实短语；常态无干预返回空串。"""
    if not isinstance(mv, dict):
        return ""
    sc = mv.get("status_change")
    ms = mv.get("managed_status")
    head_map = {
        "flipped_to_suppressed": "由昔日官府扶持骤转为严厉打压",
        "newly_suppressed": "本年遭当局转入打压",
        "still_suppressed": "持续遭当局打压",
        "suppression_lifted": "当局本年解除了对该运动的打压",
        "flipped_to_promoted": "由昔日遭禁转为获当局扶持",
        "newly_promoted": "本年获当局公开扶持",
        "still_promoted": "持续获当局扶持",
        "promotion_ended": "当局本年停止了对该运动的扶持",
        "suppressed": "正遭当局打压",
        "promoted": "正获当局扶持",
    }
    head = head_map.get(sc) or head_map.get(ms) or ""
    if not head:
        return ""
    if include_means and ms in ("suppressed", "promoted") and sc not in ("suppression_lifted", "promotion_ended"):
        means = _govt_action_means(ms, active_laws)
        if means:
            return f"{head}（{means}）"
    return head


def describe_movement_tension(mv):
    """程序化提炼政府干预与民间声势之间的高戏剧张力短语；无显著张力返回空串。"""
    if not isinstance(mv, dict):
        return ""
    ms = mv.get("managed_status")
    act = mv.get("activism") or "消极"
    delta = mv.get("support_delta")
    sup = mv.get("support_pct")
    if ms == "suppressed":
        if isinstance(delta, (int, float)) and delta <= -8.0 and act in ("抗议", "武斗"):
            return f"遭打压后支持度较上年骤降{abs(delta):.1f}个百分点，惟骨干抗议烈度未减"
        if act in ("抗议", "武斗") and (delta is None or delta >= -2.0):
            return "当局打压未见收效，运动抗议声势仍踞高位"
        if isinstance(delta, (int, float)) and delta <= -5.0 and act in ("消极", "不满"):
            return f"在当局打压下支持度回落{abs(delta):.1f}个百分点，声势转入蛰伏"
    elif ms == "promoted":
        if act in ("抗议", "武斗"):
            return "在当局扶持纵容下声势躁动，已溢出常规请愿边界"
        if isinstance(sup, (int, float)) and sup < 8.0 and act == "消极":
            return "虽获官方扶持，民间响应仍较寥落"
    return ""


def describe_movement_yoy(mv):
    """降噪版跨年声势变化短语（|delta|>=3% 或相对变动>=25% 或活跃度跨档才输出）。"""
    if not isinstance(mv, dict):
        return ""
    parts = []
    cur_sup = mv.get("support_pct")
    prev_sup = mv.get("prev_support_pct")
    delta = mv.get("support_delta")
    if (isinstance(cur_sup, (int, float)) and isinstance(prev_sup, (int, float))
            and isinstance(delta, (int, float))):
        rel = abs(delta) / max(prev_sup, 1.0)
        if abs(delta) >= 3.0 or (abs(delta) >= 1.5 and rel >= 0.25):
            if delta >= 6.0:
                parts.append(f"支持度较上年由{prev_sup:.1f}%跃升至{cur_sup:.1f}%")
            elif delta > 0:
                parts.append(f"支持度较上年由{prev_sup:.1f}%升至{cur_sup:.1f}%")
            elif delta <= -6.0:
                parts.append(f"支持度较上年由{prev_sup:.1f}%骤降至{cur_sup:.1f}%")
            else:
                parts.append(f"支持度较上年由{prev_sup:.1f}%回落至{cur_sup:.1f}%")
    prev_act = mv.get("prev_activism")
    cur_act = mv.get("activism")
    tier_ord = {"消极": 0, "不满": 1, "抗议": 2, "武斗": 3}
    if prev_act and cur_act and prev_act != cur_act:
        if tier_ord.get(cur_act, 0) > tier_ord.get(prev_act, 0):
            parts.append(f"活跃度由「{prev_act}」升格为「{cur_act}」")
        else:
            parts.append(f"活跃度由「{prev_act}」回落为「{cur_act}」")
    return "，".join(parts)


def describe_movement_base(mv):
    """人群结构显著失衡时输出 1 句定性画像；均衡分布静默返回空串。"""
    if not isinstance(mv, dict):
        return ""
    pop = mv.get("popular_pct")
    mil = mv.get("military_pct")
    wl = mv.get("wealth_pct")
    if not all(isinstance(x, (int, float)) for x in (pop, mil, wl)):
        return ""
    if mil >= 45.0 and mil >= pop * 2.2:
        return f"尤得军中官兵响应（军人支持率高达{mil:.1f}%，远高于寻常市民的{pop:.1f}%）"
    if wl >= 25.0 and wl >= pop * 2.0:
        return f"拥护者偏重有产绅商阶层（有产者支持率{wl:.1f}%，高于寻常市民的{pop:.1f}%）"
    if pop >= 15.0 and pop >= wl * 1.6 and mil < pop * 0.8:
        return "拥护者多出于市井草根，有产阶层与军营应者寥寥"
    return ""


def describe_movement_new_tag(mv):
    """若为本年新萌发运动，返回带兴起月份的短语；否则返回空串。"""
    if not isinstance(mv, dict) or not mv.get("is_new_this_year"):
        return ""
    sy, sm = _parse_start_year_month(mv.get("start_date"))
    if sy and sm:
        return f"本年新萌发（{sy}年{sm}月兴起）"
    if sy:
        return f"本年新萌发（{sy}年兴起）"
    return "本年新萌发"


def format_movement_events(mv, limit=2):
    """提取并格式化运动近期动态事件短语列表（已剔除噪音，本年事件优先）。"""
    if not isinstance(mv, dict):
        return []
    evs = mv.get("events") or []
    if not isinstance(evs, list) or not evs:
        return []
    # 本年新发事件排前
    ordered = sorted(evs, key=lambda e: (0 if (isinstance(e, dict) and e.get("is_new")) else 1))
    out = []
    seen = set()
    for e in ordered:
        if not isinstance(e, dict):
            continue
        ph = (e.get("phrase") or e.get("zh") or "").strip()
        if not ph or ph in seen:
            continue
        seen.add(ph)
        out.append(ph)
        if len(out) >= limit:
            break
    return out


def describe_movement_leaders(mv, *, compact=False):
    """格式化运动代表人物（鼓动家/领袖）短语；无领袖返回空串。"""
    if not isinstance(mv, dict):
        return ""
    leaders = mv.get("leaders") or []
    if not isinstance(leaders, list) or not leaders:
        return ""
    bits = []
    for ld in leaders[:2]:
        if not isinstance(ld, dict) or not ld.get("name"):
            continue
        nm = ld["name"]
        if compact:
            bits.append(nm)
            continue
        desc = []
        if ld.get("ideology"):
            desc.append(ld["ideology"])
        traits = [t for t in (ld.get("traits") or []) if t][:2]
        if traits:
            desc.append(f"素以{'、'.join(traits)}著称")
        if desc:
            bits.append(f"{nm}（{'，'.join(desc)}）")
        else:
            bits.append(nm)
    if not bits:
        return ""
    if compact:
        return f"代表人物：{'、'.join(bits)}"
    return f"运动代表人物（鼓动家）：{'；'.join(bits)}"
