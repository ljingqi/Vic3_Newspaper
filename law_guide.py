#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Victoria 3 国家机构与法律运作实态知识库渲染模块。

单一数据源: data/law_institution_guide.json
供 journal.py / journal_save.py / magazine.py 按题材按需调用:
  - render_institution_card(): 单机构完整/精简运作卡 (法律本体 + 机构专属 0~5 级阶梯 + 特例覆写 + 本土边界)
  - render_all_institutions_block(): 7 大机构全量运作实态 (含 0 级民间替代图景, 供《国家的触手》)
  - render_law_note(): 单条法律的现代白话运作短句 (覆盖全部 152 条原版/DLC 法律, mod 未知法回退本地化)
  - render_law_group_lines(): 按题材分组批量渲染现行法律短句 (供财政/军政/动荡/罪案/移民等板块)
"""
import json
import os
import re

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_GUIDE_PATH = os.path.join(_SCRIPT_DIR, "data", "law_institution_guide.json")
_CULTURE_TRAITS_PATH = os.path.join(_SCRIPT_DIR, "data", "culture_traits.json")
_GUIDE_CACHE = None
_CULTURE_TRAITS_CACHE = None
_CULTURE_ZH_INDEX = None

_SLOT_RE = re.compile(r"\{([A-Z0-9_]+)\}")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")

# 全部 17 种原版宗教中文名映射 (与 journal.RELIGION_NAMES 保持一致)
_RELIGION_NAMES = {
    "animist": "泛灵信仰",
    "protestant": "新教",
    "catholic": "天主教",
    "orthodox": "东正教",
    "oriental_orthodox": "东方正统教会",
    "sunni": "逊尼派",
    "shiite": "什叶派",
    "ibadi": "伊巴德派",
    "mahayana": "大乘佛教",
    "gelugpa": "格鲁派",
    "theravada": "上座部佛教",
    "confucian": "儒教",
    "shinto": "神道教",
    "hindu": "印度教",
    "sikh": "锡克教",
    "jewish": "犹太教",
    "atheist": "无神论",
}

_RELIGION_ZH_TO_KEY = {v: k for k, v in _RELIGION_NAMES.items()}
_RELIGION_ZH_TO_KEY.update({
    "泛灵论": "animist",
    "儒家": "confucian",
})

_CULTURE_ZH_ALIASES = {
    "满洲": "manchu",
    "满族": "manchu",
    "汉族": "han",
    "大和族": "japanese",
}

# 按宗教族属细分的制度与风物语汇表 (正向白话, 覆盖全部 17 种原版宗教)
_RELIGION_LEXICON = {
    "animist": {
        "believer": "泛灵信仰信徒",
        "other_believers": "外来教派信徒",
        "clergy": "祭司、巫医与部族长老",
        "venue": "祖灵圣所、神树坛场与部族祭坛",
        "org": "传统祭祀与祖灵崇拜体系",
        "canon": "祖灵传统与部族口传训诫",
        "charity": "氏族公仓、长老施济与传统草药巫医",
        "school_operator": "泛灵信仰祭司、巫医与部族长老主持的传统教化传习所",
        "school_anchors": [
            "祖灵圣所旁的露天传习场",
            "部族长老口授古训与识字",
            "木板刻写祖灵训诫词句",
            "氏族供奉祭品与学徒束脩",
        ],
        "health_operator": "传统草药巫医、部族长老善棚与民间义诊",
        "health_anchors": [
            "草药巫医采药煎汤棚",
            "部族长老照料的病患隔离茅屋",
            "草根树皮敷料与艾烟驱疫",
            "氏族互助轮值看护病弱",
        ],
        "no_health_charity": "部族草药巫医、长老善棚",
        "no_health_anchor": "草药巫医棚免费煎药施治",
        "welfare_charity": "氏族公仓、长老施济",
        "welfare_anchor": "氏族公仓开仓分粮木斗",
        "poor_operator": "地方部族救济长老会与官办济贫院监管员",
        "ritual": "定期参与部族祖灵祭祀与传统岁时祭礼",
        "cert": "地方祭司或部族长老见证",
    },
    "protestant": {
        "believer": "新教信徒",
        "other_believers": "非新教信徒",
        "clergy": "牧师与堂区长老",
        "venue": "新教礼拜堂与堂区聚会所",
        "org": "新教教会",
        "canon": "圣经经义与教理问答",
        "charity": "堂区慈善会与新教善堂",
        "school_operator": "新教牧师、堂区执事与主日学教习主持的堂区学堂",
        "school_anchors": [
            "礼拜堂偏房木长凳课堂",
            "牧师领诵圣经与教理问答",
            "石板练写圣经箴言词句",
            "堂区学堂募捐木匣",
        ],
        "health_operator": "新教慈善会医护、执事女护士与堂区善堂义诊病房",
        "health_anchors": [
            "执事女护士巡查的长条病房",
            "堂区善堂熬药铜锅",
            "新教慈善理事会捐款碑",
            "免费发药竹牌号",
        ],
        "no_health_charity": "堂区新教善堂",
        "no_health_anchor": "堂区善堂慈善义诊长凳",
        "welfare_charity": "堂区施粥棚",
        "welfare_anchor": "堂区施粥铜锅",
        "poor_operator": "地方堂区救济委员会与官办济贫院监管员",
        "ritual": "定期参与堂区主日礼拜并遵守教规",
        "cert": "堂区牧师或执事会登记为证",
    },
    "catholic": {
        "believer": "天主教信徒",
        "other_believers": "非天主教信徒",
        "clergy": "神父与修会神职",
        "venue": "天主教堂与修道院",
        "org": "天主教会",
        "canon": "天主教教义与教理问答",
        "charity": "教区慈善堂与修会济贫院",
        "school_operator": "天主教教区神父、修女与修会修士主持的堂区学堂",
        "school_anchors": [
            "教堂偏房木长凳课堂",
            "神父领诵教理问答",
            "石板练写圣训词句",
            "教区学堂募捐木匣",
        ],
        "health_operator": "天主教修会修女、教区善堂医师与慈善理事会义诊病房",
        "health_anchors": [
            "修女巡查的长条大病房",
            "教区善堂煎药铜锅",
            "慈善理事会捐款碑",
            "免费发药竹牌号",
        ],
        "no_health_charity": "教区修会善堂",
        "no_health_anchor": "修会善堂慈善义诊长凳",
        "welfare_charity": "教区施粥棚",
        "welfare_anchor": "教区施粥铜锅",
        "poor_operator": "地方教区救济委员会与官办济贫院监管员",
        "ritual": "定期赴堂区参与主日弥撒与圣事礼仪",
        "cert": "本堂神父出具教籍证明",
    },
    "orthodox": {
        "believer": "东正教信徒",
        "other_believers": "非东正教信徒",
        "clergy": "司祭、神父与修道院神职",
        "venue": "东正教圣堂与修道院",
        "org": "东正教会",
        "canon": "东正教圣传与教理问答",
        "charity": "教区圣堂施济院与修道院慈善堂",
        "school_operator": "东正教司祭、辅祭与修道院教习主持的教区学堂",
        "school_anchors": [
            "圣堂偏房木长凳课堂",
            "司祭领诵圣传与祈祷文",
            "石板练写教会经典词句",
            "教区学堂募捐木匣",
        ],
        "health_operator": "东正教修道院善堂、慈悲修女与教区义诊病房",
        "health_anchors": [
            "修道院善堂长条病床",
            "司祭与慈悲修女煎药照料",
            "教区慈善会捐款名录碑",
            "免费施药领号木牌",
        ],
        "no_health_charity": "圣堂修道院善堂",
        "no_health_anchor": "修道院慈善义诊长凳",
        "welfare_charity": "圣堂施粥棚",
        "welfare_anchor": "圣堂施粥大铜锅",
        "poor_operator": "地方教区救济委员会与官办济贫院监管员",
        "ritual": "定期赴圣堂参与圣礼拜与斋戒仪轨",
        "cert": "教区司祭核验教籍名册",
    },
    "oriental_orthodox": {
        "believer": "东方正统教会信徒",
        "other_believers": "非本教信徒",
        "clergy": "司祭、修士与神职尊长",
        "venue": "圣堂与修道院",
        "org": "东方正统教会",
        "canon": "古教会圣传与经义训诫",
        "charity": "圣堂施济所与修道院善堂",
        "school_operator": "东方正统教会司祭与修道院修士主持的教会学堂",
        "school_anchors": [
            "圣堂回廊木凳课堂",
            "司祭领诵古经与教义",
            "羊皮抄本与石板习字",
            "圣堂学堂捐助木匣",
        ],
        "health_operator": "修道院草药房、圣堂善堂医师与慈善义诊所",
        "health_anchors": [
            "修道院石砌义诊病房",
            "修士熬制药汤铜锅",
            "圣堂慈善捐助铭碑",
            "免费领药记号牌",
        ],
        "no_health_charity": "修道院圣堂善堂",
        "no_health_anchor": "圣堂慈善义诊长廊",
        "welfare_charity": "圣堂施粥棚",
        "welfare_anchor": "圣堂施粥分饼铜锅",
        "poor_operator": "地方教区救济委员会与官办济贫院监管员",
        "ritual": "定期赴圣堂参与古教圣礼拜与斋戒仪轨",
        "cert": "教区司祭核验教籍名册",
    },
    "sunni": {
        "believer": "逊尼派信徒",
        "other_believers": "非逊尼派信徒",
        "clergy": "伊玛目、阿訇与乌里玛",
        "venue": "清真寺与经学院",
        "org": "逊尼派乌里玛与清真寺教团",
        "canon": "经典经义与教法训诫",
        "charity": "天课基金、瓦克夫善产与清真寺施济",
        "school_operator": "逊尼派伊玛目、阿訇与经学院教习主持的经堂学塾",
        "school_anchors": [
            "清真寺偏廊毡毯经堂",
            "阿訇领诵经文与书法",
            "木板蘸墨练写经句算术",
            "瓦克夫善产助学账簿",
        ],
        "health_operator": "瓦克夫慈善医馆、清真寺善堂医师与义诊病房",
        "health_anchors": [
            "瓦克夫慈善医馆穹顶病房",
            "清真寺药房熬制汤药铜炉",
            "天课善款施药登记簿",
            "免费诊病领药木牌",
        ],
        "no_health_charity": "瓦克夫善堂、清真寺义诊",
        "no_health_anchor": "清真寺善堂义诊廊席",
        "welfare_charity": "天课施粮、清真寺施粥",
        "welfare_anchor": "清真寺天课施粥大锅",
        "poor_operator": "地方善产救济委员会与官办济贫院监管员",
        "ritual": "定期赴清真寺履行主麻聚礼并恪守教法",
        "cert": "地方伊玛目或教法长老出具证明",
    },
    "shiite": {
        "believer": "什叶派信徒",
        "other_believers": "非什叶派信徒",
        "clergy": "伊玛目、阿訇与乌里玛",
        "venue": "清真寺、圣陵与经学院",
        "org": "什叶派乌里玛与经学院体系",
        "canon": "经典经义与教法训诫",
        "charity": "宗教善课、瓦克夫善产与圣陵施济",
        "school_operator": "什叶派伊玛目、阿訇与经学院教习主持的经堂学塾",
        "school_anchors": [
            "清真寺偏廊毡毯经堂",
            "阿訇领诵经文与教法",
            "木板蘸墨练写经句算术",
            "瓦克夫善产助学账簿",
        ],
        "health_operator": "瓦克夫慈善医馆、圣陵善堂医师与义诊病房",
        "health_anchors": [
            "瓦克夫慈善医馆拱廊病房",
            "善堂药房煎药铜炉",
            "善课施医登记账册",
            "免费诊病领药木牌",
        ],
        "no_health_charity": "瓦克夫善堂、清真寺义诊",
        "no_health_anchor": "清真寺善堂义诊廊席",
        "welfare_charity": "宗教善课、清真寺施粥",
        "welfare_anchor": "清真寺善课施粥大锅",
        "poor_operator": "地方善产救济委员会与官办济贫院监管员",
        "ritual": "定期赴清真寺履行主麻聚礼并恪守教法",
        "cert": "地方伊玛目或乌里玛出具证明",
    },
    "ibadi": {
        "believer": "伊巴德派信徒",
        "other_believers": "非伊巴德派信徒",
        "clergy": "伊玛目、阿訇与乌里玛",
        "venue": "清真寺与经堂",
        "org": "伊巴德派乌里玛与清真寺教团",
        "canon": "经典经义与教法训诫",
        "charity": "天课基金、瓦克夫善产与清真寺施济",
        "school_operator": "伊巴德派伊玛目、阿訇与经堂教习主持的经堂学塾",
        "school_anchors": [
            "清真寺庭院经堂课席",
            "阿訇领诵经文与律法",
            "木板蘸墨练写经句算术",
            "瓦克夫善产助学账簿",
        ],
        "health_operator": "瓦克夫慈善医馆、清真寺善堂医师与义诊所",
        "health_anchors": [
            "瓦克夫慈善医馆长廊病床",
            "善堂药房熬制汤药铜炉",
            "天课善款施药登记簿",
            "免费诊病领药木牌",
        ],
        "no_health_charity": "瓦克夫善堂、清真寺义诊",
        "no_health_anchor": "清真寺善堂义诊廊席",
        "welfare_charity": "天课施粮、清真寺施粥",
        "welfare_anchor": "清真寺天课施粥大锅",
        "poor_operator": "地方善产救济委员会与官办济贫院监管员",
        "ritual": "定期赴清真寺履行聚礼并恪守教法",
        "cert": "地方伊玛目或长老出具证明",
    },
    "mahayana": {
        "believer": "大乘佛教信徒",
        "other_believers": "非大乘佛教信徒",
        "clergy": "僧侣与寺院主持",
        "venue": "寺院、佛堂与禅院",
        "org": "大乘佛教僧团与寺院体系",
        "canon": "佛经义理与善书训诫",
        "charity": "寺院斋堂、善堂与布施功德会",
        "school_operator": "大乘佛教僧侣与寺院教习主持的寺院学堂",
        "school_anchors": [
            "寺院偏殿木案课堂",
            "僧侣领诵经文与蒙学词句",
            "纸墨木板习字算术",
            "寺院功德箱与助学簿",
        ],
        "health_operator": "寺院施药局、僧医与民间慈善善堂",
        "health_anchors": [
            "寺院偏殿施医诊席",
            "善堂煎煮草药砂锅",
            "施药功德芳名木牌",
            "免费领药竹筹号",
        ],
        "no_health_charity": "寺院施药局、慈善善堂",
        "no_health_anchor": "寺院施药廊免费诊脉长凳",
        "welfare_charity": "寺院施粥棚",
        "welfare_anchor": "寺院山门施粥铁锅",
        "poor_operator": "地方慈善救济局与官办济贫院监管员",
        "ritual": "皈依三宝并定期参与寺院法会与供养仪轨",
        "cert": "辖区寺院主持或僧录司登记",
    },
    "gelugpa": {
        "believer": "格鲁派信徒",
        "other_believers": "非格鲁派信徒",
        "clergy": "喇嘛、僧侣与寺院主持",
        "venue": "大寺、经堂与僧院",
        "org": "格鲁派僧团与寺院体系",
        "canon": "佛经律典与僧院教义",
        "charity": "寺院布施仓、僧医房与功德善会",
        "school_operator": "格鲁派僧侣与经堂格西主持的寺院学堂",
        "school_anchors": [
            "寺院经堂木板课席",
            "僧师领诵经卷与文法",
            "竹笔木板习写经文算术",
            "寺院供养与助学名簿",
        ],
        "health_operator": "寺院曼巴扎仓僧医、草药房与布施病房",
        "health_anchors": [
            "僧医院诊室与草药囊",
            "铜炉熬制藏药丸散",
            "寺院施药功德账册",
            "病患领药木签牌",
        ],
        "no_health_charity": "寺院僧医房、布施善堂",
        "no_health_anchor": "寺院僧医义诊长廊",
        "welfare_charity": "寺院布施粮仓",
        "welfare_anchor": "寺院布施糌粑热茶铜锅",
        "poor_operator": "地方寺院救济司与官办济贫院监管员",
        "ritual": "皈依三宝并定期参与大寺法会与诵经供养",
        "cert": "辖区大寺主持或堪布登记",
    },
    "theravada": {
        "believer": "上座部佛教信徒",
        "other_believers": "非上座部佛教信徒",
        "clergy": "比丘僧侣与寺院主持",
        "venue": "佛寺、讲经堂与精舍",
        "org": "上座部佛教僧伽体系",
        "canon": "三藏经义与戒律训诫",
        "charity": "佛寺斋厨、善堂与布施功德会",
        "school_operator": "上座部佛教僧侣与佛寺教习主持的寺塾学堂",
        "school_anchors": [
            "佛寺讲经堂竹席课堂",
            "僧师领诵经文与读写",
            "贝叶与石板习字算数",
            "佛寺布施助学木钵",
        ],
        "health_operator": "佛寺施药堂、僧医与民间慈善义诊",
        "health_anchors": [
            "佛寺凉亭义诊药席",
            "草药铜锅熬制汤剂",
            "佛寺慈善施药芳名碑",
            "免费领药竹筹号",
        ],
        "no_health_charity": "佛寺施药堂、慈善善堂",
        "no_health_anchor": "佛寺凉亭免费施药长凳",
        "welfare_charity": "佛寺施饭棚",
        "welfare_anchor": "佛寺山门施饭大铜锅",
        "poor_operator": "地方慈善救济会与官办济贫院监管员",
        "ritual": "皈依三宝并定期参与佛寺布萨法会与供养仪轨",
        "cert": "辖区佛寺主持或僧伽长老登记",
    },
    "confucian": {
        "believer": "儒教信徒",
        "other_believers": "非儒教信徒",
        "clergy": "儒师、书院山长与礼官",
        "venue": "孔庙、学宫与书院",
        "org": "儒学礼教与官学书院体系",
        "canon": "经史典籍与礼教训诫",
        "charity": "宗族义仓、乡贤善堂与地方社仓",
        "school_operator": "儒师、书院山长与乡绅教谕主持的社学义塾",
        "school_anchors": [
            "孔庙学宫与社学木案课堂",
            "儒师领诵经史与蒙学篇什",
            "毛笔竹纸临帖算学",
            "学田租契与乡贤捐学碑",
        ],
        "health_operator": "乡贤善堂、惠民药局与儒医义诊病房",
        "health_anchors": [
            "乡贤善堂施医诊桌",
            "惠民药局煎药砂锅",
            "官绅捐资施药石碑",
            "免费抓药竹签号牌",
        ],
        "no_health_charity": "乡贤善堂、义诊药局",
        "no_health_anchor": "乡贤善堂义诊长凳",
        "welfare_charity": "义仓施粥厂、乡贤善堂",
        "welfare_anchor": "善堂粥厂大铁锅",
        "poor_operator": "地方善堂救济局与官办养济院监管员",
        "ritual": "恪守先师礼教、定期参与宗庙乡饮与春秋祀典",
        "cert": "地方儒学学官或乡绅礼官核证",
    },
    "shinto": {
        "believer": "神道教信徒",
        "other_believers": "非神道教信徒",
        "clergy": "神官、宫司与社家",
        "venue": "神社、神宫与社殿",
        "org": "神道教神社与神职体系",
        "canon": "神典古训与敬神礼法",
        "charity": "神社奉纳施济、乡社互助与慈善施药堂",
        "school_operator": "神官、社家与国学教习主持的神社学堂",
        "school_anchors": [
            "神社偏殿木案课堂",
            "神官领诵古训与国学读写",
            "纸笔习写神典与算术",
            "神社奉纳助学账簿",
        ],
        "health_operator": "神社慈善施药所、町方善堂医师与义诊病房",
        "health_anchors": [
            "善堂诊室木榻病席",
            "药房煎煮草药铁釜",
            "神社奉纳慈善捐款木牌",
            "免费领药竹筹号",
        ],
        "no_health_charity": "神社慈善所、町方善堂",
        "no_health_anchor": "善堂慈善义诊长凳",
        "welfare_charity": "神社赈粮棚、町方善堂",
        "welfare_anchor": "神社前赈粥大铁釜",
        "poor_operator": "地方救济委员与官办济贫院监管员",
        "ritual": "登记为氏子并定期参与神社祭礼与敬神仪式",
        "cert": "辖区神社宫司或神官出具氏子证",
    },
    "hindu": {
        "believer": "印度教信徒",
        "other_believers": "非印度教信徒",
        "clergy": "祭司与婆罗门",
        "venue": "神庙与祭坛",
        "org": "印度教神庙与祭司体系",
        "canon": "圣典经义与法论训诫",
        "charity": "神庙施食堂、慈善宿坊与富商布施",
        "school_operator": "婆罗门祭司与神庙经师主持的传统经塾学堂",
        "school_anchors": [
            "神庙石廊草席课堂",
            "婆罗门经师领诵圣典与算数",
            "沙盘石板练写经句字母",
            "神庙田产助学账册",
        ],
        "health_operator": "神庙慈善药房、传统医师与善堂义诊病房",
        "health_anchors": [
            "神庙外廊慈善病房",
            "草药铜钵捣制汤散",
            "富商捐建施药石碑",
            "免费领药铜牌号",
        ],
        "no_health_charity": "神庙善堂、传统药铺",
        "no_health_anchor": "神庙廊下义诊长席",
        "welfare_charity": "神庙施食堂",
        "welfare_anchor": "神庙施食大铜锅",
        "poor_operator": "地方救济委员会与官办济贫院监管员",
        "ritual": "定期参与神庙祭仪并恪守圣典法度",
        "cert": "神庙祭司或长老核证",
    },
    "sikh": {
        "believer": "锡克教信徒",
        "other_believers": "非锡克教信徒",
        "clergy": "长老与经师",
        "venue": "谒师所与圣殿",
        "org": "锡克教谒师所与长老体系",
        "canon": "圣典经义与训诫",
        "charity": "谒师所免费公厨与教团慈善施济",
        "school_operator": "锡克教经师与谒师所长老主持的经堂学堂",
        "school_anchors": [
            "谒师所偏厅地席课堂",
            "经师领诵圣典与读写算",
            "木板墨笔练写经句",
            "谒师所布施助学账簿",
        ],
        "health_operator": "谒师所慈善医馆、教团医师与义诊病房",
        "health_anchors": [
            "谒师所慈善诊室病榻",
            "善堂药房熬药铜锅",
            "教团慈善捐助铭碑",
            "免费发药木筹号",
        ],
        "no_health_charity": "谒师所慈善医馆",
        "no_health_anchor": "谒师所义诊诊席",
        "welfare_charity": "谒师所免费公厨",
        "welfare_anchor": "谒师所公厨施食大铜锅",
        "poor_operator": "地方救济委员会与官办济贫院监管员",
        "ritual": "定期赴谒师所参与诵经聚会并恪守教戒",
        "cert": "谒师所长老或经师核证",
    },
    "jewish": {
        "believer": "犹太教信徒",
        "other_believers": "非犹太教信徒",
        "clergy": "拉比与会堂长老",
        "venue": "犹太会堂与经学院",
        "org": "犹太会堂与拉比教团",
        "canon": "律法经义与传统训诫",
        "charity": "会堂慈善基金、济贫善会与社区互助",
        "school_operator": "拉比与会堂经师主持的传统经塾学堂",
        "school_anchors": [
            "会堂偏室木桌课堂",
            "拉比领诵律法经文与读写",
            "石板练写经典字母与算术",
            "会堂慈善助学募捐盒",
        ],
        "health_operator": "会堂慈善医院、犹太社区医师与济贫善会病房",
        "health_anchors": [
            "社区慈善医院整洁病房",
            "善会药房煎药铜壶",
            "会堂慈善理事会捐款铭牌",
            "免费诊药凭号卡",
        ],
        "no_health_charity": "会堂慈善善堂",
        "no_health_anchor": "会堂慈善义诊长凳",
        "welfare_charity": "会堂济贫施粥堂",
        "welfare_anchor": "会堂济贫施粥铜锅",
        "poor_operator": "地方社区救济委员会与官办济贫院监管员",
        "ritual": "定期赴会堂参与安息日礼拜并恪守律法",
        "cert": "会堂拉比或长老核证",
    },
    "atheist": {
        "believer": "无神论者",
        "other_believers": "宗教信徒",
        "clergy": "国家世俗宣教员与公民教习",
        "venue": "公民礼堂与世俗讲习所",
        "org": "国家世俗教化体系",
        "canon": "世俗理性准则与公民训诫",
        "charity": "市政慈善会与民间互助社",
        "school_operator": "国家世俗宣教员与基层教习主持的教化学堂",
        "school_anchors": [
            "公民礼堂木长凳课堂",
            "教习讲授读写算与世俗伦理",
            "石板练写公民训诫词句",
            "市政学堂经费账簿",
        ],
        "health_operator": "世俗慈善理事会、义诊医师与民间互助病房",
        "health_anchors": [
            "慈善义诊长条病房",
            "善堂药房熬药铜锅",
            "慈善理事会捐款碑",
            "免费发药竹牌号",
        ],
        "no_health_charity": "慈善义诊所",
        "no_health_anchor": "慈善义诊所候诊长凳",
        "welfare_charity": "慈善施粥棚",
        "welfare_anchor": "民间施粥大铜锅",
        "poor_operator": "地方救济委员会与官办济贫院监管员",
        "ritual": "公开宣誓恪守世俗理性纲领且不隶属任何教团组织",
        "cert": "基层世俗公署登记备案",
    },
}

INSTITUTION_ORDER = (
    "institution_schools",
    "institution_health_system",
    "institution_police",
    "institution_home_affairs",
    "institution_social_security",
    "institution_workplace_safety",
    "institution_colonial_affairs",
)

# 兼容旧键别名 (存档老版本或测试构造)
_LAW_ALIASES = {
    "law_public_schools_only": "law_public_schools",
    "law_rights_of_workers": "law_worker_protections",
    "law_free_speech": "law_protected_speech",
    "law_child_labor_forbidden": "law_compulsory_primary_school",
}

_GROUP_LABELS = {
    "governance": "治理原则",
    "voting": "权力分配",
    "citizenship": "公民权",
    "church": "政教关系",
    "bureaucracy": "官僚体制",
    "army": "军队制度",
    "navy": "海军方略",
    "economy": "经济体制",
    "trade": "贸易政策",
    "taxation": "税收制度",
    "land": "土地制度",
    "speech": "言论与集会",
    "labor_assoc": "劳工结社",
    "children": "童工制度",
    "women": "妇女权利",
    "migration": "移民政策",
    "slavery": "蓄奴制度",
    "edo": "身份秩序",
    "caste": "社会等级",
}


def load_guide():
    """懒加载并缓存 data/law_institution_guide.json。"""
    global _GUIDE_CACHE
    if _GUIDE_CACHE is not None:
        return _GUIDE_CACHE
    try:
        with open(_GUIDE_PATH, "r", encoding="utf-8") as fp:
            _GUIDE_CACHE = json.load(fp) or {}
    except Exception:
        _GUIDE_CACHE = {}
    return _GUIDE_CACHE


def _load_culture_traits():
    """懒加载 data/culture_traits.json 并建立中文名反查索引。"""
    global _CULTURE_TRAITS_CACHE, _CULTURE_ZH_INDEX
    if _CULTURE_TRAITS_CACHE is not None:
        return _CULTURE_TRAITS_CACHE, _CULTURE_ZH_INDEX
    try:
        with open(_CULTURE_TRAITS_PATH, "r", encoding="utf-8") as fp:
            _CULTURE_TRAITS_CACHE = json.load(fp) or {}
    except Exception:
        _CULTURE_TRAITS_CACHE = {}
    zh_idx = {}
    for ck, info in (_CULTURE_TRAITS_CACHE.get("cultures") or {}).items():
        zh = (info or {}).get("zh")
        if zh and zh not in zh_idx:
            zh_idx[zh] = ck
    _CULTURE_ZH_INDEX = zh_idx
    return _CULTURE_TRAITS_CACHE, _CULTURE_ZH_INDEX


def _build_unknown_religion_lexicon(religion_zh):
    """未知 mod 宗教的中性兜底语汇表。"""
    r = (religion_zh or "").strip()
    if not r:
        return {}
    return {
        "believer": f"{r}信徒",
        "other_believers": f"非{r}信徒",
        "clergy": f"{r}神职人员与教团长老",
        "venue": f"{r}礼拜场所与祭祀殿堂",
        "org": f"{r}教团体系",
        "canon": f"{r}教义与传统训诫",
        "charity": f"{r}慈善善堂与施济机构",
        "school_operator": f"{r}神职人员与经师主持的宗教教化学堂",
        "school_anchors": [
            f"{r}礼拜场所附设木凳课堂",
            f"{r}神职领诵经义与读写",
            "石板练写经典词句",
            "宗教助学募捐木匣",
        ],
        "health_operator": f"{r}慈善善堂、宗教医护与慈善理事会义诊病房",
        "health_anchors": [
            "慈善善堂长条大病房",
            "善堂煎药铜锅",
            "慈善理事会捐款碑",
            "免费发药竹牌号",
        ],
        "no_health_charity": f"{r}慈善善堂",
        "no_health_anchor": f"{r}善堂慈善义诊长凳",
        "welfare_charity": f"{r}慈善施粥棚",
        "welfare_anchor": f"{r}慈善施粥铜锅",
        "poor_operator": "地方救济委员会与官办济贫院监管员",
        "ritual": f"定期参与{r}教团礼仪活动并恪守教规",
        "cert": f"{r}地方神职或教团长老核证",
    }


def _dedup_list(items):
    out = []
    seen = set()
    for x in items:
        s = str(x or "").strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def _join_zh(items):
    vals = _dedup_list(items)
    if not vals:
        return ""
    if len(vals) == 1:
        return vals[0]
    if len(vals) == 2:
        return f"{vals[0]}与{vals[1]}"
    return "、".join(vals[:-1]) + "与" + vals[-1]


def _format_culture_person(zh):
    """格式化主体民族称谓: 避免重复拼接「人」字。"""
    s = (zh or "").strip()
    if not s:
        return ""
    if s.endswith(("人", "族", "民", "土著")):
        return s
    return f"{s}人"


def _with_blood(s):
    s = (s or "").strip()
    if not s:
        return ""
    return s if s.endswith("血统") else f"{s}血统"


def _resolve_religion(data, religion, loc):
    """解析 (religion_key, religion_zh), 兼容 raw / snap / 直接传参 / mod 宗教。"""
    d = data if isinstance(data, dict) else {}
    rel_in = religion if religion is not None else d.get("religion")
    sr_in = d.get("state_religion") if (religion is None or d.get("religion") == religion) else None
    rel_s = str(rel_in or "").strip()
    sr_s = str(sr_in or "").strip()

    if rel_s:
        if rel_s in _RELIGION_NAMES:
            return rel_s, _RELIGION_NAMES[rel_s]
        if rel_s in _RELIGION_ZH_TO_KEY:
            rk = _RELIGION_ZH_TO_KEY[rel_s]
            return rk, _RELIGION_NAMES[rk]
        # 未知 mod 宗教: 优先 state_religion, 次之 loc, 兜底原值
        if sr_s and sr_s in _RELIGION_ZH_TO_KEY:
            rk = _RELIGION_ZH_TO_KEY[sr_s]
            return rk, _RELIGION_NAMES[rk]
        zh = sr_s or _resolve_loc(rel_s, loc) or rel_s
        return rel_s, zh

    if sr_s:
        if sr_s in _RELIGION_NAMES:
            return sr_s, _RELIGION_NAMES[sr_s]
        if sr_s in _RELIGION_ZH_TO_KEY:
            rk = _RELIGION_ZH_TO_KEY[sr_s]
            return rk, _RELIGION_NAMES[rk]
        return "", sr_s

    return "", ""


def _lookup_culture_entry(raw_item, cultures_tbl, zh_idx, loc):
    """解析单条主体文化 (支持 key / 中文名 / snapshot dict), 返回 (key, zh, info_dict)。"""
    key = ""
    name = ""
    if isinstance(raw_item, dict):
        key = str(raw_item.get("key") or "").strip()
        name = str(raw_item.get("name") or raw_item.get("zh") or "").strip()
    else:
        s = str(raw_item or "").strip()
        if not s:
            return "", "", None
        if s in cultures_tbl:
            key = s
        elif s in zh_idx:
            key = zh_idx[s]
        elif s in _CULTURE_ZH_ALIASES and _CULTURE_ZH_ALIASES[s] in cultures_tbl:
            key = _CULTURE_ZH_ALIASES[s]
        elif s.endswith(("人", "族")) and s[:-1] in zh_idx:
            key = zh_idx[s[:-1]]
        else:
            # 可能是 mod culture key 或未知中文文化名
            if _CJK_RE.search(s):
                name = s
            else:
                key = s

    if key and key in cultures_tbl:
        info = cultures_tbl[key] or {}
        return key, info.get("zh") or name or _resolve_loc(key, loc), info

    if name:
        if name in zh_idx:
            rk = zh_idx[name]
            info = cultures_tbl.get(rk) or {}
            return rk, info.get("zh") or name, info
        if name in _CULTURE_ZH_ALIASES and _CULTURE_ZH_ALIASES[name] in cultures_tbl:
            rk = _CULTURE_ZH_ALIASES[name]
            info = cultures_tbl.get(rk) or {}
            return rk, info.get("zh") or name, info
        if name.endswith(("人", "族")) and name[:-1] in zh_idx:
            rk = zh_idx[name[:-1]]
            info = cultures_tbl.get(rk) or {}
            return rk, info.get("zh") or name, info
        return key, name, None

    if key:
        loc_nm = _resolve_loc(key, loc)
        if loc_nm:
            return key, loc_nm, None
    return key, "", None


def _resolve_cultures(data, primary_cultures, loc):
    """解析国家主体民族、血统、大血统源流与官方语言。"""
    d = data if isinstance(data, dict) else {}
    explicit = primary_cultures is not None
    raw_list = primary_cultures if explicit else (
        d.get("primary_cultures") or d.get("cultures") or []
    )
    if isinstance(raw_list, (str, dict)):
        raw_list = [raw_list]

    ct, zh_idx = _load_culture_traits()
    cultures_tbl = ct.get("cultures") or {}
    heritages_tbl = ct.get("heritages") or {}

    pc_keys = []
    pc_names = []
    heritages = []
    heritage_groups = []
    languages = []

    for item in raw_list or ():
        ck, zh, info = _lookup_culture_entry(item, cultures_tbl, zh_idx, loc)
        if ck:
            pc_keys.append(ck)
        if zh:
            pc_names.append(_format_culture_person(zh))
        if info:
            h_key = info.get("heritage") or ""
            h_info = heritages_tbl.get(h_key) or {}
            if h_info.get("zh"):
                heritages.append(h_info["zh"])
            if h_info.get("group_zh"):
                heritage_groups.append(h_info["group_zh"])
            if info.get("lang_zh"):
                languages.append(info["lang_zh"])

    # raw 数据的 official_languages 作为语言兜底/补充 (仅未显式覆写 primary_cultures 时)
    if not explicit and not languages:
        off_langs = d.get("official_languages") or []
        if isinstance(off_langs, (str, dict)):
            off_langs = [off_langs]
        for ol in off_langs:
            if isinstance(ol, dict):
                lzh = str(ol.get("zh") or ol.get("name") or "").strip()
            else:
                lzh = str(ol or "").strip()
            if lzh:
                languages.append(lzh)

    return (
        _dedup_list(pc_keys),
        _join_zh(pc_names),
        _join_zh(heritages),
        _join_zh(heritage_groups),
        _join_zh(languages),
    )


def build_law_context(data=None, *, religion=None, primary_cultures=None, loc=None):
    """构造法律与机构渲染的国家上下文 (国教 + 宗教语汇 + 主体民族/血统/语言)。

    兼容 raw 结构 (religion/state_religion/primary_cultures/official_languages)、
    snapshot 结构 (religion/cultures)、直接关键字传参与已构造的 law_ctx (幂等返回)。
    """
    if (isinstance(data, dict) and data.get("_is_law_ctx")
            and religion is None and primary_cultures is None):
        return data

    rel_key, rel_zh = _resolve_religion(data, religion, loc)
    if rel_key in _RELIGION_LEXICON:
        lex = _RELIGION_LEXICON[rel_key]
    elif rel_zh:
        lex = _build_unknown_religion_lexicon(rel_zh)
    else:
        lex = {}

    pc_keys, pc_zh, ph_zh, phg_zh, pl_zh = _resolve_cultures(data, primary_cultures, loc)

    slots = {}
    if rel_zh and lex:
        slots.update({
            "REL_NAME": rel_zh,
            "REL_BELIEVER": lex["believer"],
            "REL_OTHER": lex["other_believers"],
            "REL_CLERGY": lex["clergy"],
            "REL_VENUE": lex["venue"],
            "REL_ORG": lex["org"],
            "REL_CANON": lex["canon"],
            "REL_CHARITY": lex["charity"],
            "REL_SCHOOL_OPERATOR": lex["school_operator"],
            "REL_SCHOOL_ANCHORS": list(lex["school_anchors"]),
            "REL_HEALTH_OPERATOR": lex["health_operator"],
            "REL_HEALTH_ANCHORS": list(lex["health_anchors"]),
            "REL_NO_HEALTH_CHARITY": lex["no_health_charity"],
            "REL_NO_HEALTH_ANCHOR": lex["no_health_anchor"],
            "REL_WELFARE_CHARITY": lex["welfare_charity"],
            "REL_WELFARE_ANCHOR": lex["welfare_anchor"],
            "REL_POOR_OPERATOR": lex["poor_operator"],
            "REL_RITUAL": lex.get("ritual") or f"定期参与{rel_zh}礼仪活动",
            "REL_CERT": lex.get("cert") or "地方神职或长老核证",
        })

    if pc_zh:
        slots["PRIMARY_CULTURES"] = pc_zh
        slots["ETHNOSTATE_LANG_CLAUSE"] = f"操{pl_zh}" if pl_zh else "操同一言语"
        if ph_zh and pl_zh:
            slots["NAT_SUP_NEAR_CLAUSE"] = f"同属{_with_blood(ph_zh)}、操{pl_zh}的近源族群"
            slots["CULT_EXCL_CLAUSE"] = f"同操{pl_zh}或同属{_with_blood(ph_zh)}源流之一的族群"
        elif ph_zh:
            slots["NAT_SUP_NEAR_CLAUSE"] = f"同属{_with_blood(ph_zh)}、同语言的近源族群"
            slots["CULT_EXCL_CLAUSE"] = f"共有语言传统或同属{_with_blood(ph_zh)}源流之一的族群"
        elif pl_zh:
            slots["NAT_SUP_NEAR_CLAUSE"] = f"同血统、操{pl_zh}的近源族群"
            slots["CULT_EXCL_CLAUSE"] = f"同操{pl_zh}或共有血统源流之一的族群"
        else:
            slots["NAT_SUP_NEAR_CLAUSE"] = "同血统同语言的近源族群"
            slots["CULT_EXCL_CLAUSE"] = "共有语言传统或血统源流之一的族群"

        if phg_zh:
            slots["RACIAL_BOUNDARY"] = f"以主体民族{pc_zh}所属的{_with_blood(phg_zh)}源流为界"
        else:
            slots["RACIAL_BOUNDARY"] = f"以主体民族{pc_zh}所属的血统源流为界"

    if ph_zh:
        slots["PRIMARY_HERITAGE"] = ph_zh
    if phg_zh:
        slots["PRIMARY_HERITAGE_GROUP"] = phg_zh
    if pl_zh:
        slots["PRIMARY_LANG"] = pl_zh

    if pc_zh or pl_zh:
        slots["PUBLIC_SCHOOL_LANG"] = pl_zh or "标准国语"
        slots["PUBLIC_SCHOOL_TARGET"] = f"主体民族{pc_zh}" if pc_zh else "主体文化"
        slots["PUBLIC_SCHOOL_TARGET_SHORT"] = pc_zh or "主体文化"

    if pc_zh and rel_zh:
        slots["MIGRATION_FILTER"] = f"{pc_zh}主体文化与{rel_zh}"
    elif pc_zh:
        slots["MIGRATION_FILTER"] = f"{pc_zh}主体文化与宗教"
    elif rel_zh:
        slots["MIGRATION_FILTER"] = f"本国文化与{rel_zh}"

    return {
        "_is_law_ctx": True,
        "religion_key": rel_key,
        "religion_zh": rel_zh,
        "has_religion": bool(rel_zh),
        "lexicon": lex,
        "primary_culture_keys": pc_keys,
        "primary_cultures_zh": pc_zh,
        "primary_heritages_zh": ph_zh,
        "primary_heritage_groups_zh": phg_zh,
        "primary_languages_zh": pl_zh,
        "has_cultures": bool(pc_zh),
        "slots": slots,
    }


def _ensure_ctx(ctx, loc=None):
    if ctx is None:
        return None
    return build_law_context(ctx, loc=loc)


def _substitute_slots(tpl, slots):
    """用 slots 填充 tpl 中的 {SLOT}; 若任一必需槽位缺失则返回 None 以触发优雅回退。"""
    if not tpl or not slots:
        return None
    needed = _SLOT_RE.findall(tpl)
    if not needed:
        return tpl
    for key in needed:
        val = slots.get(key)
        if not val or not isinstance(val, str):
            return None
    out = _SLOT_RE.sub(lambda m: slots[m.group(1)], tpl)
    out = re.sub(r"([，。；、])\1+", r"\1", out)
    return out


def _render_str_field(info, field, resolved_ctx):
    default = (info or {}).get(field) or ""
    if resolved_ctx:
        tpl = (info or {}).get(f"{field}_ctx")
        if tpl:
            filled = _substitute_slots(tpl, resolved_ctx.get("slots") or {})
            if filled:
                return filled
    return default


def _render_anchors_field(info, resolved_ctx):
    default = list((info or {}).get("scene_anchors") or [])
    if not resolved_ctx:
        return default
    tpl = (info or {}).get("scene_anchors_ctx")
    if not tpl:
        return default
    slots = resolved_ctx.get("slots") or {}
    if isinstance(tpl, str):
        m = _SLOT_RE.fullmatch(tpl.strip())
        if m:
            val = slots.get(m.group(1))
            if isinstance(val, (list, tuple)) and val:
                return list(val)
        return default
    if isinstance(tpl, list):
        out = []
        for idx, item in enumerate(tpl):
            filled = _substitute_slots(item, slots)
            if filled:
                out.append(filled)
            elif idx < len(default):
                out.append(default[idx])
        return out or default
    return default


def format_promote_national_values_desc(ctx=None):
    """返回融入主体民族与国教的「弘扬国家价值」法令说明。"""
    c = _ensure_ctx(ctx)
    if not c:
        return "官府强推国族教化，加速文化同化与改信，同时加剧受歧视族群不满"
    pc = c.get("primary_cultures_zh") or ""
    rel = c.get("religion_zh") or ""
    is_atheist = (c.get("religion_key") == "atheist")
    if pc and rel:
        if is_atheist:
            return f"官府强推以{pc}文化与{rel}为正统的国族教化，加速异族同化与民众转向世俗{rel}，同时加剧受歧视族群不满"
        return f"官府强推以{pc}文化与{rel}为正统的国族教化，加速异族同化与异教改信{rel}，同时加剧受歧视族群不满"
    if pc:
        return f"官府强推以{pc}文化为正统的国族教化，加速异族同化与改信，同时加剧受歧视族群不满"
    if rel:
        if is_atheist:
            return f"官府强推以{rel}为正统的国族教化，加速文化同化与民众转向世俗{rel}，同时加剧受歧视族群不满"
        return f"官府强推以{rel}为正统的国族教化，加速文化同化与异教改信{rel}，同时加剧受歧视族群不满"
    return "官府强推国族教化，加速文化同化与改信，同时加剧受歧视族群不满"


def _resolve_loc(key, loc=None):
    """安全解析本地化文案 (含嵌套 $KEY$ 展开), 不强制导入大模块。"""
    if not loc or not key:
        return ""
    val = loc.get(key)
    if not val:
        return ""
    s = str(val).strip()
    if "$" in s or "[" in s or "#" in s:
        try:
            from journal_save import _resolve_loc_prose
            s = _resolve_loc_prose(s, loc)
        except Exception:
            s = re.sub(r"\$[A-Za-z0-9_]+\$", "", s).strip()
    return s


def institution_law_keys(inst_key):
    """返回归属某机构的全部法律 key 列表。"""
    g = load_guide()
    ilaws = g.get("institution_laws") or {}
    return [k for k, v in ilaws.items() if (v or {}).get("institution") == inst_key]


def group_law_keys(group_name):
    """返回归属某非机构法律组的全部法律 key 列表。"""
    g = load_guide()
    glaws = g.get("general_laws") or {}
    return [k for k, v in glaws.items() if (v or {}).get("group") == group_name]


def find_active_law(active_laws, target):
    """从现行法律集合中找到指定机构 (institution_*) 或法律组 (economy/trade/...) 命中的法律 key。"""
    g = load_guide()
    if target in (g.get("institution_meta") or {}):
        ilaws = g.get("institution_laws") or {}
        for lk in active_laws or ():
            info = ilaws.get(lk)
            if info and info.get("institution") == target:
                return lk
        return None
    glaws = g.get("general_laws") or {}
    for lk in active_laws or ():
        info = glaws.get(lk)
        if info and info.get("group") == target:
            return lk
    return None


def law_display_name(law_key, loc=None):
    """法律中文名: 优先知识库规范名, 次之本地化, 兜底 journal.law_zh。"""
    g = load_guide()
    il = (g.get("institution_laws") or {}).get(law_key)
    if il and il.get("name"):
        return il["name"]
    gl = (g.get("general_laws") or {}).get(law_key)
    if gl and gl.get("name"):
        return gl["name"]
    loc_nm = _resolve_loc(law_key, loc)
    if loc_nm:
        return loc_nm
    try:
        import journal
        return journal.law_zh(law_key)
    except Exception:
        return str(law_key or "")


def render_law_note(law_key, *, loc=None, with_name=True, ctx=None):
    """单条法律的一句话现代白话运作实态 (覆盖全部机构法与非机构法; mod 未知法平滑回退本地化)。"""
    if not law_key:
        return ""
    g = load_guide()
    info = ((g.get("institution_laws") or {}).get(law_key)
            or (g.get("general_laws") or {}).get(law_key))
    if not info and law_key in _LAW_ALIASES:
        alias = _LAW_ALIASES[law_key]
        info = ((g.get("institution_laws") or {}).get(alias)
                or (g.get("general_laws") or {}).get(alias))
    name = (info or {}).get("name") or law_display_name(law_key, loc=loc)
    resolved_ctx = _ensure_ctx(ctx, loc=loc)
    compact = _render_str_field(info, "compact", resolved_ctx) if info else ""
    if not compact:
        compact = _resolve_loc(f"{law_key}_desc", loc).rstrip("。")
    if not with_name:
        return compact
    if not compact:
        return name
    return f"{name}——{compact.rstrip('。')}"


def _clamp_level(level, is_zero=False):
    if is_zero:
        return 0
    if not isinstance(level, (int, float)):
        return 0
    return max(0, min(5, int(round(level))))


def _level_text(inst_key, law_key, level, is_zero=False, fixed_no_level=False,
                ctx=None):
    """按「特例覆写 > 机构专属 0~5 级阶梯」取出当前等级的基层覆盖描写。"""
    if fixed_no_level:
        return ""
    g = load_guide()
    lv = _clamp_level(level, is_zero=is_zero)
    overrides = g.get("level_overrides") or {}
    ov_key = f"{law_key}:{lv}"
    if ov_key in overrides:
        return overrides[ov_key]
    levels_map = (g.get("institution_levels") or {}).get(inst_key) or {}
    if ctx:
        tpl = levels_map.get(f"{lv}_ctx")
        if tpl:
            filled = _substitute_slots(tpl, ctx.get("slots") or {})
            if filled:
                return filled
    return levels_map.get(str(lv), "")


def _short_level_clause(text):
    """精简卡只取等级句首句 (冒号后第一短句, ~22-35字), 控制精简模式字数。"""
    if not text:
        return ""
    s = text.rstrip("。")
    # 去掉前段「投入xxx：」标签中的冒号前重复, 保留最核心覆盖事实
    parts = re.split(r"[，；]", s)
    if len(parts) <= 2:
        return s
    return "，".join(parts[:2])


def render_institution_card(inst_key, law_key=None, level=0, *,
                            incorporated=True, compact=False, loc=None,
                            include_anchors=True, include_level=True, ctx=None):
    """渲染单个国家机构的运作实态卡片。

    - compact=False (完整版, ~100-140 字): 供《国家的触手》/《疫病》/《海外来信》等核心制度节;
      含经办主体、运作机制、当前等级基层实态、本土边界与时代具象锚点。
    - compact=True (精简版, ~45-70 字): 供《人民生活》《罪案》《冲突与动荡》等板块按需挂载。
    - incorporated=False: 对本土六大常设机构显式标注未并入领地边界。
    """
    g = load_guide()
    meta = (g.get("institution_meta") or {}).get(inst_key) or {}
    inst_name = meta.get("name") or _resolve_loc(inst_key, loc) or inst_key
    law_label = meta.get("law_label") or inst_name
    if not law_key:
        law_key = meta.get("default_zero_law")
    ilaws = g.get("institution_laws") or {}
    info = ilaws.get(law_key)
    if not info and law_key in _LAW_ALIASES:
        info = ilaws.get(_LAW_ALIASES[law_key])

    resolved_ctx = _ensure_ctx(ctx, loc=loc)

    # 未命中知识库 (第三方 mod 新增机构法): 回退本地化法律名+描述
    if not info:
        nm = law_display_name(law_key, loc=loc) if law_key else "未设立"
        desc = _resolve_loc(f"{law_key}_desc", loc) if law_key else ""
        lv_txt = _level_text(inst_key, law_key or "", level,
                             is_zero=(not law_key or level <= 0), ctx=resolved_ctx)
        if compact:
            body = f"{desc.rstrip('。')}；" if desc else ""
            return f"{law_label}：{nm}（{body}{_short_level_clause(lv_txt)}）".rstrip("；）") + (
                "）" if not f"{law_label}：{nm}（{body}{_short_level_clause(lv_txt)}）".endswith("）") else ""
            )
        bits = [f"【{inst_name}｜{nm}】"]
        if desc:
            bits.append(desc.rstrip("。") + "。")
        if lv_txt:
            bits.append(lv_txt.rstrip("。") + "。")
        return "".join(bits)

    law_name = info.get("name") or law_display_name(law_key, loc=loc)
    is_zero = bool(info.get("is_zero"))
    fixed = bool(info.get("fixed_no_level"))
    lv = _clamp_level(level, is_zero=is_zero)
    lv_txt = _level_text(inst_key, law_key, lv, is_zero=is_zero,
                         fixed_no_level=fixed, ctx=resolved_ctx)

    # 非殖民机构在未并入州/殖民地的边界提示
    is_colonial = (inst_key == "institution_colonial_affairs")
    if compact:
        core = (_render_str_field(info, "compact", resolved_ctx)
                or _render_str_field(info, "mechanism", resolved_ctx))
        short_lv = _short_level_clause(lv_txt)
        parts = [core.rstrip("。")]
        if short_lv and not is_zero and include_level and (incorporated or is_colonial):
            parts.append(short_lv)
        if not incorporated and not is_colonial:
            scope = meta.get("scope_unincorporated") or "本土常设机构限于已并入州"
            parts.append(scope.rstrip("。"))
        return f"{law_label}：{law_name}（{'；'.join(p for p in parts if p)}）"

    # 完整版卡片 (正向、具象、无游戏数值腔)
    operator = _render_str_field(info, "operator", resolved_ctx)
    mechanism = _render_str_field(info, "mechanism", resolved_ctx)
    anchors = _render_anchors_field(info, resolved_ctx)
    scope = (meta.get("scope_incorporated") if (incorporated or is_colonial)
             else meta.get("scope_unincorporated")) or ""
    # 0 级民间替代格局在全国通行, 不必强调「仅覆盖本土已并入州」
    if is_zero and incorporated:
        scope = ""

    segs = [f"【{inst_name}｜{law_name}】"]
    if operator:
        segs.append(f"经办主体：{operator}。")
    if mechanism:
        segs.append(mechanism.rstrip("。") + "。")
    if lv_txt:
        segs.append(lv_txt.rstrip("。") + "。")
    if scope:
        segs.append(scope.rstrip("。") + "。")
    if include_anchors and anchors:
        segs.append("基层风物锚点：" + "、".join(anchors[:4]) + "。")
    return "".join(segs)


def render_all_institutions_block(active_laws, inst_levels, *,
                                  incorporated=True, loc=None,
                                  include_anchors=True, ctx=None):
    """渲染全部 7 大机构完整运作卡 (含 0 级民间替代图景), 专供《国家的触手》首节。"""
    inst_levels = inst_levels or {}
    resolved_ctx = _ensure_ctx(ctx, loc=loc)
    lines = []
    if not incorporated:
        lines.append(
            "【属地机构边界】本次探访之州尚未完全并入本土，当地社会秩序与公共事务依本国殖民法律与地方旧制运转；"
            "下列本土六大常设机构覆及已并入本土各州。"
        )
    for inst_key in INSTITUTION_ORDER:
        law_key = find_active_law(active_laws, inst_key)
        lv = inst_levels.get(inst_key, 0)
        card = render_institution_card(
            inst_key, law_key, lv,
            incorporated=incorporated, compact=False, loc=loc,
            include_anchors=include_anchors, ctx=resolved_ctx,
        )
        if card:
            lines.append("- " + card)
    return lines


def render_law_group_lines(active_laws, groups, *, prefix="- ", loc=None, ctx=None):
    """按给定法律组列表 (group_name 或 (自定义标签, group_name)) 渲染现行法律精简说明行。"""
    resolved_ctx = _ensure_ctx(ctx, loc=loc)
    out = []
    for item in groups:
        if isinstance(item, (tuple, list)):
            label, grp = item[0], item[1]
        else:
            grp = item
            label = _GROUP_LABELS.get(grp, grp)
        lk = find_active_law(active_laws, grp)
        if not lk:
            continue
        note = render_law_note(lk, loc=loc, with_name=True, ctx=resolved_ctx)
        if note:
            out.append(f"{prefix}{label}：{note}。")
    return out


def bureaucracy_info(active_laws):
    """从现行法律中取出官僚体制法律 (law_key, info_dict); 未命中返回 (None, None)。"""
    lk = find_active_law(active_laws, "bureaucracy")
    if not lk:
        return None, None
    g = load_guide()
    info = (g.get("general_laws") or {}).get(lk)
    return lk, info


def render_bureaucracy_card(active_laws, *, mode="full", loc=None,
                            include_anchors=True):
    """渲染现行官僚法律的运作实态卡片 (供杂志多板块按视角复用)。

    mode:
      - 'full'       : 完整卡 (坐堂主体 + 选任机制 + 运转实态 + 风物锚点), 供《国家的触角》;
      - 'compact'    : 精简卡 (一句点出坐堂主体与选任机制), 供《政令与朝局》《衙门与法律》《课堂与公署》;
      - 'grassroots' : 百姓进公署办事体感, 供《最基层的一天》;
      - 'court'      : 中枢仕途与门庭风气, 供《大臣之家》;
      - 'justice'    : 地方官署经办与审理风气, 供《法网与衙门》《法网收束》。
    """
    lk, info = bureaucracy_info(active_laws)
    if not lk:
        return ""
    name = (info or {}).get("name") or law_display_name(lk, loc=loc)
    if not info:
        desc = _resolve_loc(f"{lk}_desc", loc).rstrip("。")
        return f"官僚体制：{name}" + (f"（{desc}）" if desc else "")

    if mode == "grassroots":
        feel = (info.get("grassroots_feel") or info.get("compact") or "").rstrip("。")
        return f"地方公署办事景况（{name}）：{feel}。" if feel else ""
    if mode == "court":
        feel = (info.get("court_feel") or info.get("compact") or "").rstrip("。")
        return f"当朝仕途风气（{name}）：{feel}。" if feel else ""
    if mode == "justice":
        feel = (info.get("justice_feel") or info.get("compact") or "").rstrip("。")
        return f"地方官署经办风气（{name}）：{feel}。" if feel else ""
    if mode == "compact":
        op = (info.get("operator") or "").rstrip("。")
        sel = (info.get("selection") or "").rstrip("。")
        bits = [b for b in (op, sel) if b]
        if not bits:
            bits = [(info.get("compact") or "").rstrip("。")]
        return f"官僚体制：{name}（{'；'.join(b for b in bits if b)}）"

    segs = [f"【官僚体制｜{name}】"]
    if info.get("operator"):
        segs.append(f"坐堂主体：{info['operator'].rstrip('。')}。")
    if info.get("selection"):
        segs.append(f"选任机制：{info['selection'].rstrip('。')}。")
    if info.get("mechanism"):
        segs.append(info["mechanism"].rstrip("。") + "。")
    elif info.get("compact"):
        segs.append(info["compact"].rstrip("。") + "。")
    anchors = info.get("scene_anchors") or []
    if include_anchors and anchors:
        segs.append("基层风物锚点：" + "、".join(anchors[:4]) + "。")
    return "".join(segs)


def bureaucracy_staff_profile(active_laws):
    """返回现行官僚法对应的基层公职抽样职业偏好列表与角色标签。"""
    _lk, info = bureaucracy_info(active_laws)
    if not info:
        return ("bureaucrats", "clerks"), "基层公职/教员代表"
    types = tuple(info.get("staff_types") or ("bureaucrats", "clerks"))
    label = info.get("staff_role_label") or "基层公职代表"
    return types, label


def bureaucracy_admin_local_desc(active_laws):
    """返回现行官僚法对应的低行政覆盖 (admin_local) 州情描述; 无匹配返回空串。"""
    _lk, info = bureaucracy_info(active_laws)
    if not info:
        return ""
    return (info.get("admin_local_desc") or "").rstrip("。")
