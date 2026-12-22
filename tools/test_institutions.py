#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""机构名录与板块消息来源 (2026-09, 问题1)
==========================================
覆盖:
  · data/sphere_institutions.json 的四文化圈 × 八政体类别 × 十三板块 schema;
  · 短语结尾合规 (「据〈短语〉，」成句)、无数字/拉丁字母;
  · 1 档官报体文风带 source_cap 标记 (2 档不带);
  · section_source_label: 逐板块取到来源、结果确定、跨年有变化、未知圈回退空串;
  · build_section_messages: 资料区下发「本板块消息来源」行, econ 的 {SOURCE}
    被替换为同一来源, 提示词里不留占位符。

用法: python tools/test_institutions.py
"""
import io
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import journal  # noqa: E402
import law_guide  # noqa: E402
import style  # noqa: E402

sys.path.insert(0, os.path.join(ROOT, "tools"))
import merge_institutions as MI  # noqa: E402

PASS = 0
FAIL = 0
SECTIONS = ("headline", "war", "diplo", "econ", "stock", "politics",
            "society", "epidemic", "family", "peer", "unemployed")


def check(name, got, want):
    global PASS, FAIL
    ok = got == want
    PASS += ok
    FAIL += not ok
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: got={got!r}"
          + ("" if ok else f" want={want!r}"))


def _islam_style():
    st = dict(style._ISLAM_TIERS[1])
    st["sphere"] = "islam"
    st["govt_category"] = "monarchy"
    return st


def main():
    # ---- 1. 合并产物 schema ----
    path = os.path.join(ROOT, "data", "sphere_institutions.json")
    check("合并产物存在", os.path.isfile(path), True)
    if not os.path.isfile(path):
        print(f"\n结果: {PASS} 通过, {FAIL} 失败")
        return 1
    doc = json.load(io.open(path, encoding="utf-8"))
    spheres = doc.get("spheres") or {}
    check("四文化圈齐备", sorted(spheres), sorted(MI.SPHERES))
    errs = []
    total = 0
    for sp in MI.SPHERES:
        block = {"categories": (spheres.get(sp) or {}).get("categories") or {}}
        errs.extend(MI.validate(sp, block))
        total += sum(len(v) for c in block["categories"].values()
                     for v in c.values())
    check("schema 校验 0 问题", errs[:3], [])
    check("短语总量 >= 1000", total >= 1000, True)

    # ---- 2. 分圈源文件与合并产物一致 ----
    for sp in MI.SPHERES:
        src = json.load(io.open(os.path.join(ROOT, "data",
                                             f"institutions_{sp}.json"),
                                encoding="utf-8"))
        check(f"{sp} 源文件与合并产物一致",
              src.get("categories") == (spheres.get(sp) or {}).get("categories"),
              True)

    # ---- 3. source_cap 标记: 1 档官报体有, 2 档没有 ----
    for name, tbl in (("west", style._WEST_TIERS), ("islam", style._ISLAM_TIERS),
                      ("other", style._OTHER_TIERS)):
        check(f"{name} 1 档带 source_cap", tbl[1].get("source_cap"), True)
        check(f"{name} 1 档有 source_fallback",
              bool(tbl[1].get("source_fallback")), True)
        check(f"{name} 2 档不带 source_cap", tbl[2].get("source_cap"), None)
    check("sinic 基础 1 档不带 source_cap",
          style.MODERNITY_TIERS[1].get("source_cap"), None)

    # ---- 4. section_source_label: 取值/确定性/变化 ----
    st = _islam_style()
    data = {"player": "奥斯曼帝国", "player_tag": "TUR", "year": 1839}
    labels = {k: journal.section_source_label(data, st, k, 1839) for k in SECTIONS}
    check("11 个板块都取到来源", all(labels.values()), True)
    check("comment 无来源", journal.section_source_label(data, st, "comment", 1839), "")
    check("ads 无来源", journal.section_source_label(data, st, "ads", 1839), "")
    for k, v in labels.items():
        check(f"{k} 结尾合规", v.endswith(MI.ENDINGS), True)
    check("同输入结果确定",
          journal.section_source_label(data, st, "diplo", 1839), labels["diplo"])
    # 跨年变化: 至少一半板块在不同年份取到不同来源
    varied = 0
    for k in SECTIONS:
        seen = {journal.section_source_label({**data, "year": y}, st, k, y)
                for y in range(1836, 1846)}
        if len(seen) >= 2:
            varied += 1
    check("跨年来源有变化 (>=6 个板块)", varied >= 6, True)
    # 未编目文化圈 → 空串 (不误发来源行)
    check("未知文化圈回退空串",
          journal.section_source_label(data, {"sphere": "nope"}, "diplo", 1839), "")

    # ---- 5. build_section_messages: 来源行 + {SOURCE} 替换 ----
    msg = journal.build_section_messages("econ", data, {}, None, "# 《测试报》",
                                         style=st)
    sys_msg, user_msg = msg[0]["content"], msg[1]["content"]
    src = journal.section_source_label(data, st, "econ", 1839)
    check("资料区含来源行", f"- 本板块消息来源：{src}" in user_msg, True)
    check("econ 指南替换 {SOURCE}", "{SOURCE}" in user_msg, False)
    check("econ 指南用同一来源", f"据{src}，" in user_msg, True)
    check("文风句要求首段点明一次", "板块首段点明一次" in sys_msg, True)
    check("旧逐段起句要求已移除", "起句，来源一律取资料给出的机构名" in sys_msg, False)

    # ---- 6. 法律与机构知识库融入国教/宗教语汇/主体民族回归 ----
    _run_law_context_tests()

    print(f"\n结果: {PASS} 通过, {FAIL} 失败")
    return 1 if FAIL else 0


def _run_law_context_tests():
    christian_forbidden = ("神父", "修女", "教堂", "堂区牧师", "{", "}")
    double_forbidden = ("泛灵信仰信仰", "祖鲁人人", "非洲血统血统", "东方正统教会教会", "语语言")

    # 6a. 祖鲁 (animist + zulu): 兼容 snap 与 raw 结构 + 幂等构造
    zulu_snap = {
        "religion": "animist",
        "cultures": [{"rank": "1", "key": "zulu", "name": "祖鲁", "share": None}],
    }
    zulu_raw = {
        "religion": "animist",
        "state_religion": "泛灵信仰",
        "primary_cultures": ["祖鲁"],
        "official_languages": [{"key": "language_nguni", "zh": "恩古尼语"}],
    }
    ctx_snap = law_guide.build_law_context(zulu_snap)
    ctx_raw = law_guide.build_law_context(zulu_raw)
    check("祖鲁 snap 与 raw 构造上下文一致",
          (ctx_snap["religion_zh"], ctx_snap["primary_cultures_zh"],
           ctx_snap["primary_heritages_zh"], ctx_snap["primary_heritage_groups_zh"],
           ctx_snap["primary_languages_zh"]),
          ("泛灵信仰", "祖鲁人", "南班图", "非洲", "恩古尼语"))
    check("祖鲁 raw 字段与 snap 对齐",
          (ctx_raw["religion_zh"], ctx_raw["primary_cultures_zh"],
           ctx_raw["primary_heritage_groups_zh"], ctx_raw["primary_languages_zh"]),
          ("泛灵信仰", "祖鲁人", "非洲", "恩古尼语"))
    check("build_law_context 对已构造 ctx 幂等",
          law_guide.build_law_context(ctx_snap) is ctx_snap, True)

    z_sr = law_guide.render_law_note("law_state_religion", ctx=zulu_snap)
    z_rs = law_guide.render_law_note("law_racial_segregation", ctx=zulu_snap)
    z_ns = law_guide.render_law_note("law_national_supremacy", ctx=zulu_snap)
    z_sc = law_guide.render_institution_card("institution_schools", "law_religious_schools", 2, ctx=zulu_snap)
    z_ch = law_guide.render_institution_card("institution_health_system", "law_charitable_health_system", 2, ctx=zulu_snap)
    z_nh = law_guide.render_institution_card("institution_health_system", "law_no_health_system", 0, ctx=zulu_snap)
    z_nss = law_guide.render_institution_card("institution_social_security", "law_no_social_security", 0, ctx=zulu_snap)
    z_ps = law_guide.render_institution_card("institution_schools", "law_public_schools", 2, ctx=zulu_snap)
    z_pr = law_guide.format_promote_national_values_desc(zulu_snap)
    z_grp = "\n".join(law_guide.render_law_group_lines(
        ["law_state_religion", "law_racial_segregation", "law_migration_controls"],
        ("church", "citizenship", "migration"), ctx=zulu_snap))
    z_all = "\n".join(law_guide.render_all_institutions_block(
        ["law_religious_schools", "law_charitable_health_system", "law_no_social_security"],
        {"institution_schools": 1, "institution_health_system": 1}, ctx=zulu_snap))

    check("祖鲁国教含泛灵信仰与祖灵崇拜体系",
          "泛灵信仰" in z_sr and "祖灵崇拜" in z_sr, True)
    check("祖鲁种族隔离写明祖鲁人与非洲血统源流",
          "以主体民族祖鲁人所属的非洲血统源流为界" in z_rs, True)
    check("祖鲁民族至上含南班图与恩古尼语",
          "祖鲁人" in z_ns and "南班图" in z_ns and "恩古尼语" in z_ns, True)
    check("祖鲁教会学校含泛灵信仰与祭司巫医长老",
          "泛灵信仰" in z_sc and "祭司" in z_sc and "巫医" in z_sc and "长老" in z_sc, True)
    check("祖鲁慈善医院含草药巫医与长老",
          "巫医" in z_ch and "长老" in z_ch, True)
    check("祖鲁无卫生系统含部族草药巫医",
          "巫医" in z_nh and "长老" in z_nh, True)
    check("祖鲁无社保含氏族公仓与长老施济",
          "氏族公仓" in z_nss and "长老施济" in z_nss, True)
    check("祖鲁公立学校含恩古尼语与祖鲁人",
          "恩古尼语" in z_ps and "祖鲁人" in z_ps, True)
    check("祖鲁弘扬国家价值含祖鲁人与泛灵信仰",
          "祖鲁人" in z_pr and "泛灵信仰" in z_pr, True)
    check("祖鲁法律组与全机构块正确透传 ctx",
          "泛灵信仰" in z_grp and "祖鲁人" in z_grp and "氏族公仓" in z_all, True)

    z_blob = "\n".join((z_sr, z_rs, z_ns, z_sc, z_ch, z_nh, z_nss, z_ps, z_pr, z_grp, z_all))
    check("祖鲁全部渲染不含欧陆基督教词与占位符",
          any(w in z_blob for w in christian_forbidden), False)
    check("祖鲁全部渲染无叠词",
          any(w in z_blob for w in double_forbidden), False)

    # 6b. 普鲁士 (protestant + north_german)
    pru = {"religion": "protestant", "primary_cultures": ["north_german"]}
    p_sr = law_guide.render_law_note("law_state_religion", ctx=pru)
    p_ns = law_guide.render_law_note("law_national_supremacy", ctx=pru)
    p_rs = law_guide.render_law_note("law_racial_segregation", ctx=pru)
    p_sc = law_guide.render_institution_card("institution_schools", "law_religious_schools", 2, ctx=pru)
    p_ps = law_guide.render_institution_card("institution_schools", "law_public_schools", 2, ctx=pru)
    check("普鲁士国教含新教与新教教会",
          "新教" in p_sr and "新教教会" in p_sr, True)
    check("普鲁士民族至上含北德意志人/日耳曼/德语",
          "北德意志人" in p_ns and "日耳曼" in p_ns and "德语" in p_ns, True)
    check("普鲁士种族隔离含欧洲血统源流",
          "以主体民族北德意志人所属的欧洲血统源流为界" in p_rs, True)
    check("普鲁士教会学校含新教牧师与礼拜堂",
          "牧师" in p_sc and "礼拜堂" in p_sc, True)
    check("普鲁士公立学校含德语课本",
          "德语" in p_ps and "北德意志人" in p_ps, True)

    # 6c. 索科托 (sunni + fulbe/hausa)
    sok = {"religion": "sunni", "primary_cultures": ["fulbe", "hausa"]}
    s_sr = law_guide.render_law_note("law_state_religion", ctx=sok)
    s_rs = law_guide.render_law_note("law_racial_segregation", ctx=sok)
    s_sc = law_guide.render_institution_card("institution_schools", "law_religious_schools", 1, ctx=sok)
    s_ch = law_guide.render_institution_card("institution_health_system", "law_charitable_health_system", 1, ctx=sok)
    s_nss = law_guide.render_institution_card("institution_social_security", "law_no_social_security", 0, ctx=sok)
    s_blob = "\n".join((s_sr, s_rs, s_sc, s_ch, s_nss))
    check("索科托含逊尼派/伊玛目/阿訇/清真寺/富尔贝人与豪萨人",
          ("逊尼派" in s_sr and "富尔贝人与豪萨人" in s_rs and "非洲" in s_rs
           and "阿訇" in s_sc and "清真寺" in s_sc and "瓦克夫" in s_ch and "天课" in s_nss), True)
    check("索科托不含欧陆基督教词与占位符",
          any(w in s_blob for w in christian_forbidden), False)

    # 6d. 大清 (confucian + manchu)
    qing = {"religion": "confucian", "primary_cultures": ["manchu"]}
    q_sr = law_guide.render_law_note("law_state_religion", ctx=qing)
    q_rs = law_guide.render_law_note("law_racial_segregation", ctx=qing)
    q_sc = law_guide.render_institution_card("institution_schools", "law_religious_schools", 1, ctx=qing)
    q_ch = law_guide.render_institution_card("institution_health_system", "law_charitable_health_system", 1, ctx=qing)
    q_nss = law_guide.render_institution_card("institution_social_security", "law_no_social_security", 0, ctx=qing)
    q_blob = "\n".join((q_sr, q_rs, q_sc, q_ch, q_nss))
    check("大清含儒教/儒师/书院/满人/北亚/善堂",
          ("儒教" in q_sr and "满人" in q_rs and "北亚" in q_rs
           and "儒师" in q_sc and "书院" in q_sc and "惠民药局" in q_ch and "义仓" in q_nss), True)
    check("大清不含欧陆基督教词与占位符",
          any(w in q_blob for w in christian_forbidden), False)

    # 6e. 德川幕府 (mahayana & shinto + japanese)
    tok_m = {"religion": "mahayana", "primary_cultures": ["japanese"]}
    tok_s = {"religion": "shinto", "primary_cultures": ["japanese"]}
    tm_sc = law_guide.render_institution_card("institution_schools", "law_religious_schools", 1, ctx=tok_m)
    ts_sc = law_guide.render_institution_card("institution_schools", "law_religious_schools", 1, ctx=tok_s)
    ts_sr = law_guide.render_law_note("law_state_religion", ctx=tok_s)
    tm_rs = law_guide.render_law_note("law_racial_segregation", ctx=tok_m)
    t_blob = "\n".join((tm_sc, ts_sc, ts_sr, tm_rs))
    check("德川大乘佛教含僧侣与寺院", "大乘佛教" in tm_sc and "僧侣" in tm_sc and "寺院" in tm_sc, True)
    check("德川神道教含神官社家与神社", "神道教" in ts_sr and "神官" in ts_sc and "神社" in ts_sc, True)
    check("德川种族隔离含大和人与东亚血统", "以主体民族大和人所属的东亚血统源流为界" in tm_rs, True)
    check("德川不含欧陆基督教词与占位符",
          any(w in t_blob for w in christian_forbidden), False)

    # 6f. 多主体与「人/族/民」尾缀不叠字
    bel = law_guide.build_law_context(primary_cultures=["flemish", "wallonian"])
    check("多主体民族拼接", bel["primary_cultures_zh"], "弗拉芒人与瓦隆人")
    suf = law_guide.build_law_context(primary_cultures=["sephardic", "yuanzhumin"])
    check("已有「人/民」后缀不重复拼人", suf["primary_cultures_zh"], "塞法迪犹太人与台湾原住民")

    # 6g. ctx=None 裸调用完全兼容且零占位符残留
    bare_laws = (
        "law_state_religion", "law_caesaropapism", "law_freedom_of_conscience",
        "law_millet_system", "law_people_of_the_book", "law_state_atheism",
        "law_subjecthood", "law_ethnostate", "law_national_supremacy",
        "law_racial_segregation", "law_cultural_exclusion", "law_official_nationality",
        "law_theocracy", "law_migration_controls",
        "law_religious_schools", "law_public_schools", "law_public_schools_only",
        "law_charitable_health_system", "law_no_health_system",
        "law_no_social_security", "law_poor_laws",
    )
    bare_texts = [law_guide.render_law_note(lk) for lk in bare_laws]
    bare_texts.append(law_guide.render_institution_card("institution_schools", "law_religious_schools", 2))
    bare_texts.append(law_guide.render_institution_card("institution_health_system", "law_charitable_health_system", 2))
    bare_texts.append(law_guide.render_institution_card("institution_social_security", "law_no_social_security", 0))
    bare_rs = law_guide.render_law_note("law_racial_segregation")
    bare_pr = law_guide.format_promote_national_values_desc(None)
    check("ctx=None 裸调用零占位符残留",
          any("{" in t or "}" in t for t in bare_texts), False)
    check("ctx=None 种族隔离保留原有肤色白话",
          "以肤色为界" in bare_rs, True)
    check("ctx=None 弘扬国家价值回退原句",
          bare_pr, "官府强推国族教化，加速文化同化与改信，同时加剧受歧视族群不满")

    # 6h. 未知 mod 宗教与未知 mod 文化安全兜底
    mod_data = {"religion": "mod_solar_cult", "state_religion": "太阳神教", "primary_cultures": ["星海族"]}
    m_sr = law_guide.render_law_note("law_state_religion", ctx=mod_data)
    m_sc = law_guide.render_institution_card("institution_schools", "law_religious_schools", 1, ctx=mod_data)
    m_rs = law_guide.render_law_note("law_racial_segregation", ctx=mod_data)
    m_ns = law_guide.render_law_note("law_national_supremacy", ctx=mod_data)
    m_ps = law_guide.render_institution_card("institution_schools", "law_public_schools", 1, ctx=mod_data)
    m_raw_unknown = law_guide.render_law_note(
        "law_racial_segregation",
        ctx={"religion": "mod_unlocalized_rel", "primary_cultures": ["mod_unlocalized_cult"]},
    )
    m_blob = "\n".join((m_sr, m_sc, m_rs, m_ns, m_ps, m_raw_unknown))
    check("未知 mod 宗教中性兜底含太阳神教与神职",
          "太阳神教" in m_sr and "太阳神教神职人员" in m_sc, True)
    check("未知 mod 文化不叠字且平滑退化",
          "星海族" in m_rs and "星海族人" not in m_rs and "标准国语" in m_ps, True)
    check("未知 mod 全场景不含欧陆基督教词与占位符",
          any(w in m_blob for w in christian_forbidden), False)


if __name__ == "__main__":
    sys.exit(main())
