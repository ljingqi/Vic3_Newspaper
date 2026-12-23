#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""报纸板块正文规范化单测 (抬头回显与重复标题, 2026-09)。

用法: python tools/test_section_normalize.py
覆盖: _HEADER_INFO_RE 容忍「年份：1843」与「年份：1843年」两种写法/加粗包裹/
全角冒号; _normalize_section_text 剔除抬头回显、板块标题只保留一条、
标题不在首行时上提、正文缺标题时补齐、正文内合法「国名…」句原样保留。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import journal

PASS = 0
FAIL = 0

HDR = "国名：两西西里王国｜都城：那不勒斯｜年份：1843年"


def check(name, got, want):
    global PASS, FAIL
    ok = got == want
    PASS += ok
    FAIL += not ok
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: got={got!r}"
          + ("" if ok else f" want={want!r}"))


def norm(text, title, **kw):
    return journal._normalize_section_text(text, title, data=None, **kw)


def main():
    # ---- 抬头信息行识别 ----
    check("抬头 年份带年", bool(journal._HEADER_INFO_RE.match(HDR)), True)
    check("抬头 年份不带年",
          bool(journal._HEADER_INFO_RE.match(
              "国名：两西西里王国｜都城：那不勒斯｜年份：1843")), True)
    check("抬头 加粗包裹",
          bool(journal._HEADER_INFO_RE.match(f"**{HDR}**")), True)
    check("抬头 半角冒号",
          bool(journal._HEADER_INFO_RE.match(
              "国名: 两西西里王国｜都城: 那不勒斯｜年份: 1843年")), True)
    check("抬头 带政体",
          bool(journal._HEADER_INFO_RE.match(
              "国名：两西西里王国｜都城：那不勒斯｜政体：专制君主国｜年份：1843年")), True)
    check("普通国名句不误判",
          bool(journal._HEADER_INFO_RE.match("国名：两西西里王国")), False)

    # ---- 实际故障样本: 抬头回显 + 模型自写标题重复 ----
    broken = (f"{HDR}\n\n## 战事公报\n\n**据官方公报及政府发布，** 现将各役汇录如次。\n\n"
              "## 战事公报\n\n正文段落。")
    fixed = norm(broken, "战事公报")
    check("抬头回显被剔除", HDR in fixed, False)
    check("板块标题只保留一条", fixed.count("## 战事公报"), 1)
    check("首行即板块标题", fixed.split("\n")[0], "## 战事公报")
    check("正文保留", "正文段落。" in fixed, True)

    # ---- 加粗回显 + 重复 ----
    bold = f"**{HDR}**\n\n**头版公告**\n\n**头版公告：**\n\n正文。"
    fixed = norm(bold, "头版公告")
    check("加粗标题只保留一条", fixed.count("## 头版公告"), 1)
    check("加粗正文保留", "正文。" in fixed, True)

    # ---- 标题不在首行: 上提到首行且不重复 ----
    hoist = "**导语一句**\n\n正文一。\n\n## 头版公告\n\n正文二。"
    fixed = norm(hoist, "头版公告")
    check("标题上提首行", fixed.split("\n")[0], "## 头版公告")
    check("上提后标题唯一", fixed.count("## 头版公告"), 1)

    # ---- 正文缺标题: 补齐一条 ----
    fixed = norm(f"{HDR}\n\n正文一。\n\n正文二。", "头版公告")
    check("缺标题补齐", fixed.split("\n")[0], "## 头版公告")
    check("补齐后标题唯一", fixed.count("## 头版公告"), 1)

    # ---- 非本板块副标题降为三级 (社论「本报评论 / 国运与民生之变迁」不冒充一级目录) ----
    sub = f"{HDR}\n\n## 本报评论\n\n## 国运与民生之变迁\n\n正文。"
    fixed = norm(sub, "本报评论")
    check("副标题降为三级保留", "### 国运与民生之变迁" in fixed, True)
    check("副标题不留二级", [ln for ln in fixed.splitlines() if ln.startswith("## ")], ["## 本报评论"])
    check("板块标题唯一", fixed.count("## 本报评论"), 1)

    # ---- 正文内出现的抬头式句子原样保留 (行首锚定, 不误删正文) ----
    legit = "## 外交通报\n\n据官方公报，" + HDR + "登记在册。"
    fixed = norm(legit, "外交通报")
    check("正文内抬头句保留", HDR in fixed, True)

    # ---- 板块内一级标题(非主标题)一律降为三级 ----
    fixed = norm(f"{HDR}\n\n## 财政与商务\n\n# 岁入岁出\n\n正文。", "财政与商务")
    check("非主标题一级标题降三级", "\n### 岁入岁出" in fixed, True)

    # ---- 省略主标题直出子标题: 顶部自动补齐 ## {title} 且子标题降为 ### ----
    omit_title = "## 跨期回响与追问\n\n信一。\n\n## 政局新法与政坛风闻反响\n\n信二。"
    fixed_omit = norm(omit_title, "来函照登")
    check("省主标题直出子标题补齐首行", fixed_omit.split("\n")[0], "## 来函照登")
    check("省主标题时原二级子标题降三级", "### 跨期回响与追问" in fixed_omit and "### 政局新法与政坛风闻反响" in fixed_omit, True)
    check("省主标题时无多余二级标题", [ln for ln in fixed_omit.splitlines() if ln.startswith("## ")], ["## 来函照登"])

    # ---- 板块主标题拼接副标题 (## 本报访问｜xxx / ## 富室访问：xxx) 自动拆分 ----
    prefixed = "## 本报访问｜金伯利庄园宅邸格里夸教士一家的月账\n\n正文。"
    fixed_pre = norm(prefixed, "本报访问")
    check("带竖线副标题拆出主标题", fixed_pre.split("\n")[0], "## 本报访问")
    check("带竖线副标题拆出三级副标题", "### 金伯利庄园宅邸格里夸教士一家的月账" in fixed_pre, True)
    prefixed2 = "## 富室访问：金伯利庄园贵族宅邸见闻\n\n## 家世来路\n\n正文。"
    fixed_pre2 = norm(prefixed2, "富室访问")
    check("带冒号副标题拆出主标题", fixed_pre2.split("\n")[0], "## 富室访问")
    check("带冒号副标题与内部子标题均降三级",
          "### 金伯利庄园贵族宅邸见闻" in fixed_pre2 and "### 家世来路" in fixed_pre2, True)

    # ---- 编辑体例说明括号行: 真实样本一律识别 (2026-09) ----
    note_samples = [
        "（本板块所载行情，均据交易所发布；本报仅照录官方口径，不加评断。）",
        "（本节所载为报社之见，不在官方发布之列。）",
        "（本报编辑部谨识）",
        "（本报编辑部谨识：本板块所载，均据官方公报、政府发布及各部署呈报；"
        "评论之辞，另见本报「社论」栏目。）",
        "（本板块言论不影响官方政策解读）",
        "（以上为官方公报部分。）",
        "（本报编者按：以上访稿，仅据受访者口述及官方发布之数据整理，"
        "未经官方复核之部分，本报不另置评。）",
        "（本报评论，据官方公报、政府发布及各有关部院呈报编次。）",
        "（本报编辑部按：以上行情均据官方公报及交易所发布照录，评论不与焉。）",
        "（本板块稿件经审查官核准刊布）",
        "（本板块所载，均据官方公报及政府发布、各部呈报之件；"
        "评论之词，谨附于官方记述之后，以示区别。）",
        "（据官方公报、据政府发布、据西西里省访员呈报）",
        "（据官方公报、政府发布及该户账簿整理）",
        "（本报编辑部谨识：以上消息均据官方公报、政府发布及各主管部门呈报；"
        "本板块所载评论，系本报就官方材料所为之审慎阐释，非官方之正式通告。）",
        "（全文约一千四百五十字）",
        "(本板块所载均据官方发布，不加评断。)",   # 半角括号
    ]
    bad = [s for s in note_samples if not journal._is_editorial_note_line(s)]
    check("体例说明行 16 例全部识别", bad, [])

    # ---- 反例: 正文/署名/程序占位行一律保留 ----
    keep_samples = [
        "(本板块生成失败)",
        "（本报记者 阿布鲁佐省坎波巴索伐木营地 采访呈报）",
        "（评论）",
        "（该户账簿由本报记者整理）",
        "据政府发布，该家庭主要消费品中，木材每月约1立方米（折合约0.7吨）。",
        "（详见下节）",
        "",
    ]
    bad = [s for s in keep_samples if journal._is_editorial_note_line(s)]
    check("非体例说明行不误删", bad, [])

    # ---- 过滤在 _normalize_section_text 中生效 ----
    mixed = (f"{HDR}\n\n## 行情公报\n\n据交易所发布，指数约219.8。\n\n"
             "（本板块所载行情，均据交易所发布；本报仅照录官方口径，不加评断。）\n\n"
             "木材每月约1立方米（每立方米约19里拉34分）。")
    fixed = norm(mixed, "行情公报")
    check("体例说明行被剔除", "不加评断" in fixed, False)
    check("正文括号保留", "每立方米19里拉34分" in fixed, True)
    check("正文消息保留", "指数219.8" in fixed, True)
    fixed = norm(f"## 本报评论\n\n正文一。\n\n（本节所载为报社之见，不在官方发布之列。）\n\n"
                 "正文二。", "本报评论")
    check("评论板块说明行被剔除", "不在官方发布之列" in fixed, False)

    # ---- 段首官源归属句上限 (2026-09, 问题1): 每板块只留前 cap 个 ----
    body = ("据官方公报，本年度帝国国内生产总值计若干。\n\n"
            "**据迪万呈报**，大不列颠与奥斯曼帝国缔结公约。\n\n"
            "据迪万呈报，宿敌俄罗斯与奥斯曼帝国互相敌对。\n\n"
            "据其账本，衣物约每4个月1件。\n\n"
            "据本报记者观察，该家庭人均月收入约132库鲁什。\n\n"
            "**据官方公报，**现将各役汇录如次。")
    capped = norm(body, "邦交通报", source_cap=1)
    check("cap=1 只留首个归属句", capped.count("据官方公报，本年度"), 1)
    check("cap=1 次段归属句被摘除", "**据迪万呈报**，" in capped, False)
    check("cap=1 三段归属句被摘除", "据迪万呈报，宿敌" in capped, False)
    check("cap=1 段落实质内容保留", "宿敌俄罗斯与奥斯曼帝国互相敌对" in capped, True)
    check("cap=1 加粗尾逗号写法被摘除", "**据官方公报，**现将" in capped, False)
    check("cap=1 民间出处不误删(账本)", "据其账本，衣物每4个月1件" in capped, True)
    check("cap=1 记者观察不误删", "据本报记者观察" in capped, True)
    check("cap=1 本报按不受影响", "本报按" in norm("## 社论\n\n本报按：此事有裨。",
                                                  "社论", source_cap=1), True)
    check("cap=0 完全保留", norm(body, "邦交通报", source_cap=0).count("据迪万呈报"), 2)
    check("cap=2 保留第二句",
          norm(body, "邦交通报", source_cap=2).count("**据迪万呈报**"), 1)
    check("cap=2 第三句仍被摘除",
          "据迪万呈报，宿敌" in norm(body, "邦交通报", source_cap=2), False)
    check("默认不传 cap 时保留", norm(body, "邦交通报").count("据迪万呈报"), 2)

    # ---- 法律名去书名号 (2026-10, 中美洲问题2/3): 法律不是书名, 报名篇名保留 ----
    quote_src = ("## 外交\n\n新格拉纳达承诺颁行《禁止蓄奴》。另据"
                 "《圣萨尔瓦多共和日报》载，《财产投票》与《国民警卫队法》"
                 "均经议会通过；「殖民剥削」法案与「金鸡旅舍」并见报端。")
    quoted = journal._normalize_section_text(quote_src, "外交", data=None)
    check("法律名去书名号(禁止蓄奴)", "《禁止蓄奴》" not in quoted, True)
    check("法律名去书名号(财产投票)", "《财产投票》" not in quoted, True)
    check("法律名去书名号(国民警卫队法)", "《国民警卫队法》" not in quoted, True)
    check("法律名文字保留", "禁止蓄奴" in quoted, True)
    check("报名书名号保留", "《圣萨尔瓦多共和日报》" in quoted, True)
    check("法律名去「」", "「殖民剥削」" not in quoted, True)
    check("非法律「」保留", "「金鸡旅舍」" in quoted, True)
    check("法律名补法后缀",
          journal._law_with_suffix("禁止蓄奴"), "禁止蓄奴法")
    check("带法后缀不重复",
          journal._law_with_suffix("国民警卫队法"), "国民警卫队法")
    check("政体后缀州", journal._region_with_division("尤卡坦", "州"), "尤卡坦州")
    check("已带州后缀不重复",
          journal._region_with_division("尤卡坦州", "州"), "尤卡坦州")
    date_echo = journal._normalize_section_text(
        "## 社会新闻\n\n**本期出版日期：1851年10月12日｜都城：圣萨尔瓦多｜"
        "国名：中美洲共和国**\n\n正文段落。", "社会新闻", data=None)
    check("出版日期回显被剔除", "本期出版日期" not in date_echo, True)
    check("出版日期回显后正文保留", "正文段落。" in date_echo, True)

    # ---- 填空占位与编注括号清洗 (教宗国2 1908 问题2) ----
    blank_src = (
        "**意大利共和国于1908年步入法团国家的第____个年头（编注：请依既定纪年补足年序），"
        "国民经济稳健运行，民众生活水平持续跃升。**"
    )
    blank_clean = journal._clean_meta_instructions(blank_src)
    check("填空下划线被剔除", "____" not in blank_clean, True)
    check("编注括号被剔除", "编注" not in blank_clean, True)
    check("后半有效导语与加粗保留", blank_clean, "**国民经济稳健运行，民众生活水平持续跃升。**")

    # ---- 栏目/抬头/日期编辑部元信息条清洗 (法兰西测试集问题1) ----
    import htmlview
    col_samples = [
        "栏目：《本期焦点》 ｜ 本刊 ｜ 1884年1月9日",
        "本期焦点 栏目：《本期焦点》 ｜ 本刊 ｜ 1884年1月9日",
        "栏目：《经济建设》",
        "## 栏目：《读者来信与争鸣》",
        "## 栏目：就业民生",
        "**栏目：《社论》**",
        "**栏目：**《经济纵深》",
        "**栏目：** 《资本观察》",
        "**1836年12月20日｜栏目：《人民生活》**",
        "——栏目：《本期焦点》，1872年10月13日",
        "**国名：** 法兰西共和国｜**都城：** 巴黎｜**年份：** 1884年",
        "法兰西共和国｜都城：巴黎｜年份：1882年",
        "**本报编辑部｜1846年3月28日｜巴黎**",
        "**本报编辑部**｜1847年7月7日，巴黎",
        "**1840年8月17日｜法兰西王国｜巴黎**",
        "**1855年8月16日 · 第7版 · 富室访问**",
    ]
    bad_col = [s for s in col_samples if not journal._is_section_meta_echo_line(s)]
    check("栏目与元信息条 16 例全部识别", bad_col, [])

    keep_prose = [
        "**1854年，法兰西帝国在册人口达47,981,051人。**",
        "据本报《社会新闻》栏目报道，近日城中粮价平稳。",
        "本刊巴黎1月9日电：今日议院复会。",
    ]
    bad_keep = [s for s in keep_prose if journal._is_section_meta_echo_line(s)]
    check("正常正文与加粗导语不误删", bad_keep, [])

    mixed_col = (
        "## 本期焦点\n\n"
        "栏目：《本期焦点》 ｜ 本刊 ｜ 1884年1月9日\n\n"
        "**本刊记者 日亚纳·屈尔特纳**\n\n"
        "## 栏目：《本期焦点》\n\n"
        "本刊巴黎1月9日电：今日议院复会。"
    )
    cleaned_col = norm(mixed_col, "本期焦点")
    check("栏目行被剔除", "栏目：" not in cleaned_col, True)
    check("本刊记者自写署名被剔除", "日亚纳" not in cleaned_col, True)
    check("栏目清理后正文保留", "今日议院复会。" in cleaned_col, True)
    hv_html = htmlview.md_to_html(cleaned_col)
    check("htmlview 渲染无栏目回显", "栏目：" not in hv_html, True)
    check("htmlview 渲染保留正文", "今日议院复会。" in hv_html, True)

    # ---- 德川幕府测试集: 无标签/干支抬头回显 + 报头归一 + 中文小数点 + 阅读页默认字号 ----
    tok_meta_samples = [
        "德川幕府｜京都｜1836",
        "**德川幕府｜京都｜1836**",
        "德川幕府｜京都｜1838年（戊戌年）",
        "德川幕府｜京都｜1840（庚子年）",
        "德川幕府｜京都｜1840（庚子年）　岁次庚子",
        "国名：德川幕府｜都城：京都｜年份：1840｜岁次庚子",
        "岁次丁酉（1837年）十二月十三日",
        "岁次己亥（1839年）十二月十一日｜京都",
        "岁次己亥（己亥年）十二月十一日，西历1839年12月11日",
        "岁次己亥（己亥年）十二月十一日　京师旧式官报馆刊行",
        "岁次己亥（1839年）十二月十一日｜本期出版｜富室纪闻",
        "岁次辛丑（辛丑年）四月十七日｜京都",
        "**岁次辛丑（1841年）四月十七日｜邦交纪要**",
        "岁次辛丑（辛丑年）四月十七日，西历1841年4月17日。",
        "**岁次辛丑（辛丑年）四月十七日｜西历1841年4月17日**",
        "**【本篇板块】风俗与教化**",
        "## 【本篇板块】邦交纪要",
        "岁次丁酉（丁酉年）十二月十三日　【本篇板块】告白与告示",
    ]
    bad_tok = [s for s in tok_meta_samples if not journal._is_section_meta_echo_line(s)]
    check("德川无标签抬头/干支日期/板块标签 18 例全部识别", bad_tok, [])

    tok_prose_keep = [
        "岁次丁酉（丁酉年），德川幕府以通商固本、以新政安民。",
        "岁次丁酉（丁酉年）十二月十三日，本馆据总理衙门咨文，录邦交近事如左。",
        "岁次己亥，德川幕府重农恤商，新政次第颁行。",
    ]
    bad_tok_keep = [s for s in tok_prose_keep if journal._is_section_meta_echo_line(s)]
    check("干支导语正文不误删", bad_tok_keep, [])

    norm_mh = journal._normalize_masthead(
        "# 《京都幕府邸报》\n德川幕府｜京都｜1840（庚子年）",
        {"player": "德川幕府", "govt": "幕府", "govt_law": "law_monarchy",
         "capital": "京都", "year": 1840},
    )
    check("报头第2行确定性归一化",
          norm_mh, "# 《京都幕府邸报》\n国名：德川幕府｜都城：京都｜年份：1840")

    # 中文小数点规整
    check("中文小数 七.〇三 → 七点零三",
          journal._normalize_chinese_decimals(
              "已至人口百分之七.〇三，其效忠幕府者，仅得百分之〇.六三"),
          "已至人口百分之七点零三，其效忠幕府者，仅得百分之零点六三")
    check("中文小数 全角点与生活水平",
          journal._normalize_chinese_decimals(
              "生活水平五.五九，占百分之一．一、百分之三十七．零，报一百点〇"),
          "生活水平五点五九，占百分之一点一、百分之三十七点零，报一百点零")
    check("阿拉伯小数与序号不受影响",
          journal._normalize_chinese_decimals(
              "一. 论政：激进派占7.03%，二〇二六年无异。"),
          "一. 论政：激进派占7.03%，二〇二六年无异。")
    # 汉字/阿拉伯混排百分比与双重百分号 (大南 1840 实测回归)
    check("一百.0% → 100%",
          journal._normalize_chinese_decimals(
              "独恃铸币收入，凡一百.0%，进口大宗亦凡一百.00%。"),
          "独恃铸币收入，凡100%，进口大宗亦凡100%。")
    check("五十七.5% / 零.9% / 一百% → 阿拉伯百分比",
          journal._normalize_chinese_decimals(
              "占五十七.5%，贬值零.9%，满额一百%。"),
          "占57.5%，贬值0.9%，满额100%。")
    check("百分之五十七% / 百分之五十.5% / 百分之百% → 规范中文百分比",
          journal._normalize_chinese_decimals(
              "战争支持为百分之五十七%，另占百分之五十.5%、百分之百%、百分之七.03。"),
          "战争支持为百分之五十七，另占百分之五十点五、百分之百、百分之七点零三。")
    check("无百分号混排小数 五.52 → 五点五二",
          journal._normalize_chinese_decimals("平均生活水平五.52，较上年降零.01。"),
          "平均生活水平五点五二，较上年降零点零一。")
    check("概数与序号不被误改",
          journal._normalize_chinese_decimals("一. 1840年：数十%商铺歇业，几百%涨幅罕见。"),
          "一. 1840年：数十%商铺歇业，几百%涨幅罕见。")
    check("占比 100.0% 规整为 100%",
          (journal._fmt_share_pct(100.0), journal._fmt_share_pct(18.5)),
          ("100%", "18.5%"))

    # htmlview 报头隐藏 + 【本篇板块】标题去重与保留 + 字号默认 19px
    hv_tok = htmlview.md_to_html(
        "# 《京都幕府官报》\n国名：德川幕府｜都城：京都｜年份：1841\n\n"
        "## 邦交纪要\n\n岁次己亥（1839年）十二月十一日｜京都\n\n"
        "## 【本篇板块】邦交纪要\n\n正文一。\n\n"
        "## 【本篇板块】告白与告示\n\n招贴一。"
    )
    check("htmlview 隐藏报头第2行", "国名：德川幕府" not in hv_tok, True)
    check("htmlview 隐藏干支日期短条", "十二月十一日｜京都" not in hv_tok, True)
    check("htmlview 重复【本篇板块】标题去重", hv_tok.count("<h2>邦交纪要</h2>"), 1)
    check("htmlview 孤立【本篇板块】标题剥签保留", "<h2>告白与告示</h2>" in hv_tok, True)
    check("htmlview 默认字号升档为19px", "--body-size:19px" in htmlview.TEMPLATE, True)
    check("htmlview 三档字号[17,19,21]", "FONT_STEPS = [17, 19, 21]" in htmlview.TEMPLATE, True)
    check("htmlview 修复Number(null)===0判空",
          "if (rawF !== null && rawF !== \"\")" in htmlview.TEMPLATE, True)

    # ---- 普鲁士 1837 来函照登 JSON / 代码块泄露清洗 ----
    import magazine
    json_leak_sample = (
        "## 来函照登\n\n---\n\n"
        "### 一、波默恩教席之函\n\n"
        "编辑先生鉴：乡里米价平稳，谨此奉闻。\n\n"
        "波默恩中学教员 恩斯特·哈根谨启\n\n"
        "**编者复：** 已转呈有司参酌。\n\n"
        "---\n\n"
        "```json\n"
        "{\n"
        '  "date": "1837-10-12",\n'
        '  "country": "普鲁士王国",\n'
        '  "section": "来函照登",\n'
        '  "letters": [{"author": "恩斯特·哈根"}]\n'
        "}\n"
        "```\n"
    )
    cleaned_json = norm(json_leak_sample, "来函照登")
    check("围栏JSON块被彻底剥离", "```" not in cleaned_json and '"country"' not in cleaned_json, True)
    check("剥离JSON后不残留尾部---", not cleaned_json.rstrip().endswith("---"), True)
    check("标题后悬空---被清理", not cleaned_json.startswith("## 来函照登\n\n---"), True)
    check("来信正文与编者复完整保留", "恩斯特·哈根谨启" in cleaned_json and "已转呈有司参酌" in cleaned_json, True)

    raw_json_sample = (
        "## 来函照登\n\n"
        "正文内容一则，内含普通引号「如是」。\n\n"
        "---\n\n"
        '{\n  "date": "1837-10-12",\n  "section": "来函照登"\n}\n'
    )
    cleaned_raw = norm(raw_json_sample, "来函照登")
    check("文末裸JSON对象被剥离", '"date"' not in cleaned_raw and "{" not in cleaned_raw, True)
    check("裸JSON剥离后正文保留", "正文内容一则，内含普通引号「如是」。" in cleaned_raw, True)

    unclosed_fence = "## 来函照登\n\n来信正文。\n\n```json\n{\"date\": \"1837-10-12\""
    cleaned_unclosed = norm(unclosed_fence, "来函照登")
    check("未闭合围栏JSON被剥离", "```" not in cleaned_unclosed and '"date"' not in cleaned_unclosed, True)
    check("未闭合剥离后正文保留", "来信正文。" in cleaned_unclosed, True)

    mag_json_clean = magazine._normalize_section(
        "正文一段。\n\n```json\n{\"section\": \"lead\"}\n```", "铁轨上的州"
    )
    check("杂志板块同样剥离围栏JSON", "```" not in mag_json_clean and '"section"' not in mag_json_clean, True)
    check("杂志板块正文保留", "正文一段。" in mag_json_clean, True)

    hv_json = htmlview.md_to_html(json_leak_sample)
    check("htmlview 存量渲染跳过围栏JSON块", '"country"' not in hv_json and "```" not in hv_json, True)
    check("htmlview 存量渲染保留来信正文", "恩斯特·哈根谨启" in hv_json, True)

    # ---- htmlview 存量报纸分块降级: 同 --- 块仅首个 h2 留一级, 其余降 h3; 缺失来函照登补齐 ----
    legacy_np = (
        "# 《乌伦迪王廷公报》\n\n---\n\n"
        "## 本报访问｜金伯利庄园月账\n\n正文一。\n\n---\n\n"
        "## 本报评论\n\n## 国势纵览\n\n正文二。\n\n## 结语\n\n收束。\n\n---\n\n"
        "## 跨期回响与追问\n\n信一。\n\n## 地方公用与民情建言\n\n信二。"
    )
    hv_np = htmlview.md_to_html(legacy_np, is_newspaper=True)
    check("存量报纸拆出本报访问主标题", "<h2>本报访问</h2>" in hv_np and "<h3>金伯利庄园月账</h3>" in hv_np, True)
    check("存量报纸评论子标题降h3", "<h2>本报评论</h2>" in hv_np and "<h3>国势纵览</h3>" in hv_np and "<h3>结语</h3>" in hv_np, True)
    check("存量报纸评论无多余h2", "<h2>国势纵览</h2>" not in hv_np and "<h2>结语</h2>" not in hv_np, True)
    check("存量报纸缺失来函照登自动补齐", "<h2>来函照登</h2>" in hv_np and "<h3>跨期回响与追问</h3>" in hv_np and "<h3>地方公用与民情建言</h3>" in hv_np, True)
    legacy_letters_hr = (
        "## 来函照登\n\n## 跨期回响与追问\n\n信一。\n\n---\n\n"
        "## 市况商情与小股东议论\n\n信二。\n\n---\n\n"
        "### 政局新法与政坛风闻反响\n\n信三。\n\n---\n\n## 公告与告白\n\n启事。"
    )
    hv_lhr = htmlview.md_to_html(legacy_letters_hr, is_newspaper=True)
    check("存量来函内部---不重复补h2", hv_lhr.count("<h2>来函照登</h2>"), 1)
    check("存量来函内部---后信件子标题仍降h3",
          "<h3>市况商情与小股东议论</h3>" in hv_lhr and "<h2>市况商情与小股东议论</h2>" not in hv_lhr, True)
    # 审计加固用例: 连字符/书名号副标题拆分、全风格前缀白名单与国际思潮来信主题、纯---正文占位
    check("连字符副标题拆分", "### 乡里见闻" in norm("## 本报访问 - 乡里见闻\n\n正文。", "本报访问"), True)
    check("书名号主标题副标题拆分", "### 账本实录" in norm("## 《本报访问》｜账本实录\n\n正文。", "本报访问"), True)
    check("纯分隔线正文退回失败占位", norm("---\n\n---", "头版公告"), "## 头版公告\n\n(本板块生成失败)")
    hv_ext = htmlview.md_to_html(
        "## 本报专访｜矿工一家\n\n正文。\n\n---\n\n"
        "## （一）国际思潮与政局新法反响\n\n来信。\n\n---\n\n"
        "## 来函照登｜补遗\n\n来信二。", is_newspaper=True)
    check("扩展风格前缀拆分本报专访", "<h2>本报专访</h2>" in hv_ext and "<h3>矿工一家</h3>" in hv_ext, True)
    check("国际思潮来信补来函照登且后续不重复h2",
          hv_ext.count("<h2>来函照登</h2>") == 1 and "<h3>补遗</h3>" in hv_ext, True)

    print(f"\n结果: {PASS} 通过, {FAIL} 失败")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
