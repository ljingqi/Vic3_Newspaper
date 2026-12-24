#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""需求 3（笔调/制度/设施失配全量 P0+P1+P2）与需求 4（元首自晤去重）回归测试套件。

覆盖:
  1. price 餐桌价格解耦 + 奴隶户视角切换 (含大南 1903/1905 实测回放);
  2. turmoil 独立声部入口 (含大南 1904 实测回放);
  3. service 按 school_law × health_law 精确映射 + 无学校 lights 标题降级;
  4. disease 按 health_law 精确映射 + 无卫生法/单州不硬写;
  5. war_family 战时/和平二分 + court_household 独立庙堂声部 (含大南 1904/1905);
  6. railway / shelf / multinational / letters 四支独立 + 帆船全 4 节门控;
  7. voting 一党制 vs 多党制 + 竞选期 + 立法进度门控 (含大南 1903/1907);
  8. crime 警政法门控 + 角色视角去自相矛盾 + 悬案去法庭宣判;
  9. migration_change 分节解耦 + assim_homeland 本土同化 (含大南 1907);
 10. 杂志共享规则 + 报纸一党制/文化圈/设施/极权机关报/读者来信门控 (含大南 1836/1904/1907);
 11. 封档总评细粒度信号拆分 + bio_system / bio_brief 去硬编码;
 12. 需求 4: 元首自晤去重 (ID + 带/去头衔姓名双重过滤 + meet_tycoon + 历史缓存兜底 + 杂志大臣去重);
 13. 全量负向提示词零容忍扫描。

用法: python tools/test_prompt_mismatch.py
"""
import copy
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import epilogue
import journal
import journal_save as JS
import magazine
import prompt_engine as PE
import style

FAIL = []
NEG_RE = re.compile(r"不要|请勿|勿|禁止|避免|切勿|不得|严禁|不可|不再|没有[^，。；\n]{0,12}才|除非")
ALL_GENERATED_PROMPTS = []


def check(cond, msg):
    if not cond:
        FAIL.append(msg)
        print(f"  FAIL  {msg}")
    return cond


def _record(label, text):
    if isinstance(text, str) and text.strip():
        ALL_GENERATED_PROMPTS.append((label, text))


def _instruction_part(user_msg):
    """提取 user 消息中除实发事实素材块（【本节采写材料】/本期采写材料）外的全部约稿指令段，
    供负向提示词扫描（游戏法条原文等数据事实层不属于提示词）。"""
    s = str(user_msg or "")
    idx = s.find("【约稿说明】")
    if idx >= 0:
        return s[idx:]
    idx2 = s.find("本期采写材料：")
    if idx2 >= 0:
        return s[:idx2]
    return s


def _record_msgs(label, msgs):
    if not msgs:
        return
    _record(f"{label}.system", msgs[0].get("content") or "")
    if len(msgs) > 1:
        _record(f"{label}.instructions", _instruction_part(msgs[1].get("content") or ""))


def _load_danam(year):
    base = os.path.join(ROOT, "output", "大南", "data")
    raw_p = os.path.join(base, f"raw_{year}.json")
    mag_p = os.path.join(base, f"magazine_{year}.json")
    raw = json.load(open(raw_p, encoding="utf-8")) if os.path.isfile(raw_p) else None
    mag = json.load(open(mag_p, encoding="utf-8")) if os.path.isfile(mag_p) else None
    if raw and mag and isinstance(mag.get("magazine"), dict):
        merged = copy.deepcopy(raw)
        merged["magazine"] = copy.deepcopy(mag["magazine"])
        return merged
    return raw


def _mag_msgs_for_article(data, article_key, intro="本期导言示例。"):
    arts = magazine._build_article_list(data)
    art = next((a for a in arts if a["key"] == article_key), None)
    if art is None:
        return {}
    out = {}
    lead_sec = art["sections"][0]
    out[lead_sec["key"]] = magazine.build_lead_messages(art, data, intro)
    for sec in art["sections"][1:]:
        out[sec["key"]] = magazine.build_section_messages(
            art, sec, data, intro, "开篇正文示例。"
        )
    return out


# ---------------------------------------------------------------------------
# 1. price 餐桌价格解耦 + 奴隶户视角
# ---------------------------------------------------------------------------

def test_01_price():
    print("[1] price 餐桌价格笔调解耦 + 奴隶户视角")
    for yr in (1903, 1905):
        d = _load_danam(yr)
        if not d:
            continue
        msgs_map = _mag_msgs_for_article(d, "price")
        check(bool(msgs_map), f"大南 {yr} 缺少 price 板块")
        for sk, msgs in msgs_map.items():
            blob = msgs[0]["content"] + "\n" + msgs[1]["content"]
            _record_msgs(f"danam_{yr}.price.{sk}", msgs)
            for bad in ("动乱街区", "公立学堂与医局", "疫区巷陌"):
                check(bad not in blob, f"大南 {yr} price.{sk} 混入无关词「{bad}」")
            check("菜市米铺" in msgs[1]["content"], f"大南 {yr} price.{sk} 缺少餐桌价格专属笔调")

    # 奴隶户分支
    slave_facts = (
        "记者本次探访某州的一户债奴家庭。\n"
        "该州自由劳动力人均月薪约10两（仅作当地自由雇佣参照；本户为债奴，不领现金工钱）。\n"
        "其中该户常买的谷物（本年涨价约20%）直接推高灶头开销。"
    )
    sig = PE.extract_magazine_signals("price", "household", {"magazine": {"price": {"is_slave": True}}}, slave_facts)
    br = PE.compose_magazine_brief("price", "household", sig)
    _record("price.slave.voice", br["voice_guide"])
    _record("price.slave.brief", br["dynamic_brief"])
    check(sig["price_is_slave"] is True, "奴隶户信号未识别")
    check("主妇按斤两升斗算账" not in br["dynamic_brief"], f"奴隶户仍硬写主妇算账: {br['dynamic_brief']}")
    check("口粮" in br["voice_guide"] and "口粮" in br["dynamic_brief"],
          f"奴隶户未切为口粮配给视角: {br['voice_guide']} / {br['dynamic_brief']}")


# ---------------------------------------------------------------------------
# 2. turmoil 独立声部
# ---------------------------------------------------------------------------

def test_02_turmoil():
    print("[2] turmoil 独立声部 (turmoil_dispatch)")
    d = _load_danam(1904)
    if d:
        msgs_map = _mag_msgs_for_article(d, "turmoil")
        check(bool(msgs_map), "大南 1904 缺少 turmoil 板块")
        for sk, msgs in msgs_map.items():
            blob = msgs[0]["content"] + "\n" + msgs[1]["content"]
            _record_msgs(f"danam_1904.turmoil.{sk}", msgs)
            for bad in ("公立学堂与医局", "菜市米铺", "疫区巷陌", "粮价账单"):
                check(bad not in blob, f"大南 1904 turmoil.{sk} 混入无关词「{bad}」")
    sig = PE.extract_magazine_signals("turmoil", "lead", {}, "动乱高企之州。")
    check(sig["voice_key"] == "turmoil_dispatch", f"turmoil voice_key={sig['voice_key']!r}")


# ---------------------------------------------------------------------------
# 3. service 按 school_law × health_law 精确装配 + 无学校降级
# ---------------------------------------------------------------------------

def test_03_service():
    print("[3] service 按 school_law × health_law 精确映射 + 无学校降级")
    matrix = [
        ("law_public_schools", "law_public_health_insurance", ["公立学堂", "公立医局"], ["教会学堂", "私立学堂", "慈善医馆", "私立诊所"]),
        ("law_religious_schools", "law_charitable_health_system", ["教会学堂", "慈善医馆"], ["公立学堂", "公立医局"]),
        ("law_private_schools", "law_private_health_insurance", ["私立学堂", "私立诊所"], ["公立学堂", "公立医局"]),
        ("law_no_schools", "law_no_health_system", ["地方公署", "私塾", "药铺"], ["公立学堂", "教会学堂", "私立学堂", "公立医局", "慈善医馆", "私立诊所", "就学", "问诊"]),
        ("law_no_schools", "law_public_health_insurance", ["公立医局", "问诊"], ["公立学堂", "学堂", "就学"]),
        ("law_public_schools", "law_no_health_system", ["公立学堂", "就学"], ["公立医局", "医局", "问诊"]),
    ]
    for slaw, hlaw, wants, forbids in matrix:
        d = {
            "active_laws": [slaw, hlaw],
            "magazine": {"service": {
                "has_schools": slaw != "law_no_schools",
                "has_health": hlaw != "law_no_health_system",
                "sections": {"lead": "国家常设机构。", "classroom": "地方公署。", "grassroots": "基层民众。", "lights": "识字与民心。"},
            }},
        }
        sig = PE.extract_magazine_signals("service", "classroom", d, "地方公署。")
        br = PE.compose_magazine_brief("service", "classroom", sig)
        v = br["voice_guide"]
        _record(f"service.{slaw}.{hlaw}.voice", v)
        _record(f"service.{slaw}.{hlaw}.brief", br["dynamic_brief"])
        for bad in ("动乱街区", "菜市米铺", "疫区巷陌"):
            check(bad not in v, f"service({slaw},{hlaw}) 混入无关词「{bad}」")
        for w in wants:
            check(w in v, f"service({slaw},{hlaw}) 缺预期机构词「{w}」: {v}")
        for f in forbids:
            check(f not in v, f"service({slaw},{hlaw}) 不应含「{f}」: {v}")

    # 无学校时 lights 节标题降级为「灯火与民心」
    d_nosch = {
        "active_laws": ["law_no_schools", "law_no_health_system"],
        "magazine": {
            "pool": {"picked": ["service"], "fallback": []},
            "service": {
                "has_schools": False, "has_health": False,
                "sections": {"lead": "a", "classroom": "b", "grassroots": "c", "lights": "d"},
                "section_titles": {"classroom": "官署与巷陌"},
            },
        },
    }
    arts = magazine._build_article_list(d_nosch)
    lights_sec = next(s for s in arts[0]["sections"] if s["key"] == "lights")
    check(lights_sec["title"] == "灯火与民心", f"无学校 lights 标题未降级: {lights_sec['title']!r}")


# ---------------------------------------------------------------------------
# 4. disease 医疗法律映射 + 无卫生法/单州不硬写
# ---------------------------------------------------------------------------

def test_04_disease():
    print("[4] disease 医疗场所映射 + 无卫生法/单州不硬写")
    for hlaw, want, forbid in (
        ("law_no_health_system", "民间药铺与街坊自救", "公立医局"),
        ("law_public_health_insurance", "公立医局与隔离所", "民间药铺与街坊自救"),
        ("law_charitable_health_system", "慈善医馆与善堂", "公立医局"),
        ("law_private_health_insurance", "私立诊所与药铺", "公立医局"),
    ):
        d = {"active_laws": [hlaw], "magazine": {"disease": {"sections": {"healers": "疫区众生。", "households": "疫区单州街巷。"}}}}
        sig = PE.extract_magazine_signals("disease", "healers", d, "疫区众生。")
        br = PE.compose_magazine_brief("disease", "healers", sig)
        _record(f"disease.{hlaw}.voice", br["voice_guide"])
        _record(f"disease.{hlaw}.brief", br["dynamic_brief"])
        check(want in br["voice_guide"], f"disease({hlaw}) 缺「{want}」: {br['voice_guide']}")
        check(forbid not in br["voice_guide"], f"disease({hlaw}) 混入「{forbid}」: {br['voice_guide']}")
        if hlaw == "law_no_health_system":
            check("民间药铺" in br["dynamic_brief"], f"无卫生法 healers 未落民间药铺: {br['dynamic_brief']}")

    # households 单州不含「新波及之州」与「施粥」
    hh_req = next(s["req"] for s in magazine.POOL["disease"]["sections"] if s["key"] == "households")
    check("新波及之州" not in hh_req and "施粥" not in hh_req, f"disease.households 仍含硬写词: {hh_req}")


# ---------------------------------------------------------------------------
# 5. war_family 战时/和平二分 + court_household 独立庙堂声部
# ---------------------------------------------------------------------------

def test_05_war_and_court():
    print("[5] war_family 战时/和平二分 + court_household 独立庙堂声部")
    # 和平年 war_family
    sig_peace = PE.extract_magazine_signals("war_family", "garrison", {"magazine": {"player_at_war": False}}, "驻地操演。")
    br_peace = PE.compose_magazine_brief("war_family", "garrison", sig_peace)
    _record("war_family.peace.voice", br_peace["voice_guide"])
    for bad in ("战时", "前线", "军令", "兵站", "庙堂", "大臣门庭"):
        check(bad not in br_peace["voice_guide"], f"和平年 war_family 笔调含「{bad}」: {br_peace['voice_guide']}")

    # 战时 war_family (大南 1905)
    d1905 = _load_danam(1905)
    if d1905:
        msgs_map = _mag_msgs_for_article(d1905, "war_family")
        check(bool(msgs_map), "大南 1905 缺少 war_family 板块")
        for sk, msgs in msgs_map.items():
            _record_msgs(f"danam_1905.war_family.{sk}", msgs)
            for bad in ("庙堂", "大臣门庭"):
                check(bad not in msgs[1]["content"], f"大南 1905 war_family.{sk} 混入「{bad}」")

    # 和平年 court_household (大南 1904)
    d1904 = _load_danam(1904)
    if d1904:
        msgs_map = _mag_msgs_for_article(d1904, "court_household")
        check(bool(msgs_map), "大南 1904 缺少 court_household 板块")
        for sk, msgs in msgs_map.items():
            _record_msgs(f"danam_1904.court_household.{sk}", msgs)
            for bad in ("前线阵地", "前线军令", "军需清单", "后方兵站"):
                check(bad not in msgs[1]["content"], f"和平年大南 1904 court_household.{sk} 混入战时词「{bad}」")

    # 战时 court_household 且材料含战事调度
    sig_cw = PE.extract_magazine_signals("court_household", "decrees", {"magazine": {"player_at_war": True}}, "前线战事吃紧，统筹军务。")
    br_cw = PE.compose_magazine_brief("court_household", "decrees", sig_cw)
    _record("court_household.wartime.voice", br_cw["voice_guide"])
    check("军政统筹" in br_cw["voice_guide"], f"战时含军务 court_household 未激活军政统筹: {br_cw['voice_guide']}")


# ---------------------------------------------------------------------------
# 6. railway / shelf / multinational / letters 四支独立 + 帆船全 4 节
# ---------------------------------------------------------------------------

def test_06_four_feature_voices():
    print("[6] railway / shelf / multinational / letters 四支独立 + 帆船全 4 节")
    v_rail = PE.compose_magazine_voice("railway", "lead", PE.extract_magazine_signals("railway", "lead", {}, "铁路枢纽。"))
    v_shelf = PE.compose_magazine_voice("shelf", "lead", PE.extract_magazine_signals("shelf", "lead", {}, "丝绸货架。"))
    v_multi = PE.compose_magazine_voice("multinational", "hq", PE.extract_magazine_signals("multinational", "hq", {}, "跨国企业。"))
    _record("voice.railway", v_rail)
    _record("voice.shelf", v_shelf)
    _record("voice.multinational", v_multi)
    for bad in ("货轮", "越洋家书"):
        check(bad not in v_rail, f"railway 含「{bad}」: {v_rail}")
    for bad in ("铁道", "货轮", "越洋家书", "货箱批号"):
        check(bad not in v_shelf, f"shelf 含「{bad}」: {v_shelf}")
    check("越洋家书" not in v_multi, f"multinational 含越洋家书: {v_multi}")

    # letters 帆船时代: 全 4 节均切为帆船航程，零货轮/铁道/货箱批号
    sail_data = {
        "tech_keys": ["navigation"],
        "magazine": {
            "letters": {
                "sections": {
                    "lead": "海外属地：安南海外岛屿。",
                    "harbor": "商港码头，帆船往来。",
                    "island": "岛民日常生计。",
                    "home": "故乡亲人的回信。",
                },
            },
        },
    }
    for sk in ("lead", "harbor", "island", "home"):
        sig = PE.extract_magazine_signals("letters", sk, sail_data, sail_data["magazine"]["letters"]["sections"][sk])
        v = PE.compose_magazine_voice("letters", sk, sig)
        _record(f"letters.sail.{sk}", v)
        check("帆船航程" in v, f"帆船时代 letters.{sk} 未切为帆船航程: {v}")
        for bad in ("货轮", "铁道线路", "货箱批号"):
            check(bad not in v, f"帆船时代 letters.{sk} 含「{bad}」: {v}")

    # 大南 1903 shelf / 1904 & 1907 letters / 1905 multinational 实测回放
    for yr, akey, forbids in (
        (1903, "shelf", ("货箱批号", "铁道线路", "越洋家书")),
        (1904, "letters", ("货箱批号", "铁道线路")),
        (1905, "multinational", ("越洋家书",)),
        (1907, "letters", ("货箱批号", "铁道线路")),
    ):
        d = _load_danam(yr)
        if not d:
            continue
        msgs_map = _mag_msgs_for_article(d, akey)
        check(bool(msgs_map), f"大南 {yr} 缺少 {akey}")
        for sk, msgs in msgs_map.items():
            _record_msgs(f"danam_{yr}.{akey}.{sk}", msgs)
            for bad in forbids:
                check(bad not in msgs[1]["content"], f"大南 {yr} {akey}.{sk} 含「{bad}」")


# ---------------------------------------------------------------------------
# 7. voting 一党制 vs 多党制 + 立法进度门控
# ---------------------------------------------------------------------------

def test_07_voting():
    print("[7] voting 一党制 vs 多党制 + 立法进度门控 (大南 1903/1907)")
    d1907 = _load_danam(1907)
    if d1907:
        msgs_map = _mag_msgs_for_article(d1907, "voting")
        check(bool(msgs_map), "大南 1907 缺少 voting")
        for sk, msgs in msgs_map.items():
            blob = msgs[0]["content"] + "\n" + msgs[1]["content"]
            _record_msgs(f"danam_1907.voting.{sk}", msgs)
            for bad in ("各党助选", "党派角力", "朝野各党", "在野党", "各党势头"):
                check(bad not in blob, f"一党制大南 1907 voting.{sk} 仍含「{bad}」")
        fut_u = msgs_map["future"][1]["content"]
        if "立法进行中" not in fut_u:
            check("正在推进的法案" not in fut_u, f"无立法进行中时 future 仍硬写正在推进的法案: {fut_u[:200]}")

    d1903 = _load_danam(1903)
    if d1903:
        msgs_map = _mag_msgs_for_article(d1903, "voting")
        check(bool(msgs_map), "大南 1903 缺少 voting")
        lead_u = msgs_map["lead"][1]["content"]
        _record_msgs("danam_1903.voting.lead", msgs_map["lead"])
        check("各党助选" in lead_u, "多党大选竞选期大南 1903 voting.lead 缺少助选笔调")


# ---------------------------------------------------------------------------
# 8. crime 警政门控 + 视角隔离 + 悬案去宣判
# ---------------------------------------------------------------------------

def test_08_crime():
    print("[8] crime 警政门控 + 角色视角去自相矛盾 + 悬案去法庭宣判")
    d_nopol = {
        "active_laws": ["law_no_police"],
        "magazine": {"crime": {"crime_type": "theft", "outcome": {"solve_tier": "convicted", "sentence": "罚金"}}},
    }
    sig_c = PE.extract_magazine_signals("crime", "case", d_nopol, "无警察，地方官署查办。")
    br_c = PE.compose_magazine_brief("crime", "case", sig_c)
    _record("crime.nopol.case", br_c["voice_guide"])
    check("地方官署查办" in br_c["voice_guide"] and "警署侦办" not in br_c["voice_guide"],
          f"law_no_police 仍出现警署侦办: {br_c['voice_guide']}")

    sig_j = PE.extract_magazine_signals("crime", "justice", d_nopol, "无警察。")
    br_j = PE.compose_magazine_brief("crime", "justice", sig_j)
    _record("crime.nopol.justice", br_j["dynamic_brief"])
    check("地方官署" in br_j["dynamic_brief"] and "警政" not in br_j["dynamic_brief"],
          f"law_no_police justice 仍出现警政: {br_j['dynamic_brief']}")

    for sk in ("victim", "perpetrator"):
        sig_vp = PE.extract_magazine_signals("crime", sk, d_nopol, "案发经过。")
        br_vp = PE.compose_magazine_brief("crime", sk, sig_vp)
        _record(f"crime.{sk}.voice", br_vp["voice_guide"])
        check("法庭宣判" not in br_vp["voice_guide"], f"crime.{sk} 笔调仍含法庭宣判（与后文矛盾）: {br_vp['voice_guide']}")

    d_unsolved = {
        "active_laws": ["law_local_police"],
        "magazine": {"crime": {"crime_type": "murder", "outcome": {"solve_tier": "unsolved", "sentence": "悬案"}}},
    }
    sig_u = PE.extract_magazine_signals("crime", "case", d_unsolved, "悬而未决。")
    br_u = PE.compose_magazine_brief("crime", "case", sig_u)
    _record("crime.unsolved.voice", br_u["voice_guide"])
    check("法庭宣判" not in br_u["voice_guide"], f"悬案笔调仍含法庭宣判: {br_u['voice_guide']}")


# ---------------------------------------------------------------------------
# 9. migration_change 分节解耦 + assim_homeland
# ---------------------------------------------------------------------------

def test_09_migration():
    print("[9] migration_change 分节解耦 + assim_homeland (大南 1907)")
    v_tr = PE.compose_magazine_voice("migration_change", "transformed", PE.extract_magazine_signals("migration_change", "transformed", {}, "职业转换。"))
    _record("migration.transformed.voice", v_tr)
    for bad in ("出发故土", "途中车船", "汇寄老家"):
        check(bad not in v_tr, f"transformed 含迁徙词「{bad}」: {v_tr}")

    d_homeland = {"active_laws": ["law_no_schools"]}
    sig_ah = PE.extract_magazine_signals("migration_change", "assimilation", d_homeland, "世居本土族群，现行制度背景。")
    br_ah = PE.compose_magazine_brief("migration_change", "assimilation", sig_ah)
    _record("migration.assim_homeland.voice", br_ah["voice_guide"])
    _record("migration.assim_homeland.brief", br_ah["dynamic_brief"])
    for bad in ("出发故土", "途中车船", "汇寄老家", "学堂", "学校"):
        check(bad not in br_ah["voice_guide"] and bad not in br_ah["dynamic_brief"],
              f"assim_homeland(无学校) 含「{bad}」: {br_ah['voice_guide']} / {br_ah['dynamic_brief']}")

    d1907 = _load_danam(1907)
    if d1907:
        msgs_map = _mag_msgs_for_article(d1907, "migration_change")
        check(bool(msgs_map), "大南 1907 缺少 migration_change")
        for sk, msgs in msgs_map.items():
            _record_msgs(f"danam_1907.migration_change.{sk}", msgs)


# ---------------------------------------------------------------------------
# 10. 杂志共享规则 + 报纸一党制/场景/制度/极权机关报/读者来信门控
# ---------------------------------------------------------------------------

def test_10_shared_and_newspaper():
    print("[10] 共享规则 + 报纸一党制/场景/制度/极权机关报/来信门控 (大南 1836/1904/1907)")
    for bad in ("票站排队", "厂房声响", "庭审问答"):
        check(bad not in magazine.NONFICTION_RULE_SCENE, f"NONFICTION_RULE_SCENE 残留「{bad}」")
    for bad in ("货船", "议场辩论"):
        check(bad not in magazine.NONFICTION_RULE_MACRO, f"NONFICTION_RULE_MACRO 残留「{bad}」")
    for bad in ("车站", "街灯", "报摊"):
        check(bad not in magazine.STATE_FLAVOR_RULE, f"STATE_FLAVOR_RULE 残留「{bad}」")

    # 1836 大南: 专制君主 + 儒教 + 无学校 + 无医疗 + 无铁路 + law_right_of_assembly
    d1836 = _load_danam(1836)
    if d1836:
        pos = PE.free_speech_posture(d1836)
        _record("danam_1836.free_speech_posture", pos)
        check("议会" not in pos and "朝野议论" in pos, f"无议会国 1836 言论姿态仍含议会: {pos}")

        st1836 = style.resolve_newspaper_style(d1836)
        cfg_dyn = {"style_system": "dynamic"}
        mast = "# 《顺化邸报》\n国名：大南｜都城：顺化｜年份：1836年"
        soc_msgs = journal.build_section_messages("society", d1836, cfg_dyn, [], mast, style=st1836)
        soc_blob = soc_msgs[0]["content"] + "\n" + soc_msgs[1]["content"]
        _record_msgs("danam_1836.news.society", soc_msgs)
        for bad in ("礼拜堂", "车站", "乡间学堂"):
            check(bad not in soc_blob, f"1836 儒教无铁路无学校大南 society 含「{bad}」")

        pol_msgs = journal.build_section_messages("politics", d1836, cfg_dyn, [], mast, style=st1836)
        pol_blob = pol_msgs[0]["content"] + "\n" + pol_msgs[1]["content"]
        _record_msgs("danam_1836.news.politics", pol_msgs)
        upper_1836 = journal.chamber_names(d1836)["upper"]
        check(upper_1836 in pol_blob, f"1836 politics 缺政体上院专名「{upper_1836}」")
        check("各党派" not in pol_blob, "专制国 1836 politics 仍出现各党派")
        if not journal._has_law_activity(d1836, []):
            check("新颁法令" not in pol_msgs[0]["content"], "无法案变动时 1836 politics system 仍写新颁法令")

        # 疫情无医疗系统门控
        d1836_epi = copy.deepcopy(d1836)
        d1836_epi["epidemic"] = {"active": True, "outbreaks": [{
            "id": "e1", "disease": "霍乱", "alias": "虎烈拉", "since": 1836, "age": 1,
            "total_duration": 2, "waves": 1, "trans": "水源", "measures": "隔离",
            "states": [{"name": "中圻", "status": "流行中", "infected": 1000, "infection_rate_pct": 1.0, "deaths": 100}],
        }]}
        epi_msgs = journal.build_section_messages("epidemic", d1836_epi, cfg_dyn, [], mast, style=st1836)
        epi_blob = epi_msgs[0]["content"] + "\n" + epi_msgs[1]["content"]
        _record_msgs("danam_1836.news.epidemic", epi_msgs)
        check("医局救治" not in epi_blob, "无医疗系统大南 epidemic 仍写医局救治")

        # 读者来信: 连续 20 个年份种子抽样, 确认零学校/基督教/西方职业与学堂泄露
        d1836_censor = copy.deepcopy(d1836)
        d1836_censor["free_speech_law"] = "law_censorship"
        for offset in range(20):
            probe = copy.deepcopy(d1836_censor)
            probe["year"] = 1836 + offset
            lt_txt = journal.render_letters(probe)
            for bad in ("中学教员", "小学教习", "小学校长", "教区执事", "面包房主妇", "学堂事务", "学堂席位"):
                check(bad not in lt_txt, f"1836 儒教无学校大南(seed+{offset}) 来信含「{bad}」")

    # 1904/1907 大南: 一党制 + 国家无神论 + law_protected_speech
    for yr in (1904, 1907):
        d = _load_danam(yr)
        if not d:
            continue
        pos = PE.free_speech_posture(d)
        _record(f"danam_{yr}.free_speech_posture", pos)
        check(pos == style.FREE_SPEECH_FLAVOR["law_outlawed_dissent"],
              f"一党制大南 {yr} 言论姿态未对齐 law_outlawed_dissent: {pos}")

        st = style.resolve_newspaper_style(d)
        _record(f"danam_{yr}.ads_guide", st.get("ads_guide") or "")
        _record(f"danam_{yr}.econ_guide", st.get("econ_guide") or "")
        for bad in ("文艺沙龙", "都市沙龙质感", "话剧与音乐会", "影剧院新片"):
            check(bad not in (st.get("ads_guide") or ""), f"极权机关报大南 {yr} ads_guide 残留「{bad}」")

        soc_sig = PE.extract_newspaper_signals("society", d, st, "")
        soc_br = PE.compose_newspaper_brief("society", soc_sig, st)["brief"]
        _record(f"danam_{yr}.society_brief", soc_br)
        for bad in ("礼拜堂", "清真寺", "寺庙祠堂"):
            check(bad not in soc_br, f"无神论大南 {yr} society 含宗教场所「{bad}」: {soc_br}")

    # style.py 全量 ads_guide / econ_guide / voice 去硬编码检查
    ads_forbids = ("影剧院新片", "电影戏剧", "铁路客运时刻", "蒸汽轮船", "远洋航运", "电报挂号", "皇家剧场")
    econ_forbids = ("户部奏报", "漕运盐课", "户部", "证券交易所行情", "铁路投资", "海运运价")
    for k, sdict in list(style.NEWSPAPER_STYLES.items()) + list(style.MODERNITY_TIERS.items()):
        for bad in ads_forbids:
            check(bad not in (sdict.get("ads_guide") or ""), f"style[{k}].ads_guide 残留「{bad}」")
        for bad in econ_forbids:
            check(bad not in (sdict.get("econ_guide") or ""), f"style[{k}].econ_guide 残留「{bad}」")
    for sp, tiers in style.SPHERE_TIER_OVERRIDES.items():
        for tk, sdict in tiers.items():
            for bad in ads_forbids:
                check(bad not in (sdict.get("ads_guide") or ""), f"sphere[{sp}][{tk}].ads_guide 残留「{bad}」")
            for bad in econ_forbids:
                check(bad not in (sdict.get("econ_guide") or ""), f"sphere[{sp}][{tk}].econ_guide 残留「{bad}」")
            if tk == 2:
                v = sdict.get("voice") or ""
                for bad in ("议会", "政党交锋", "近代学堂", "铁路电报"):
                    check(bad not in v, f"sphere[{sp}][2].voice 残留「{bad}」")
    check("议会" not in style.NEWSPAPER_STYLES[4]["voice"] and "议院" not in style.NEWSPAPER_STYLES[4]["voice"],
          "NEWSPAPER_STYLES[4].voice 仍残留议会/议院")


# ---------------------------------------------------------------------------
# 11. 封档总评细粒度信号拆分 + bio_system / bio_brief
# ---------------------------------------------------------------------------

def test_11_epilogue_signals():
    print("[11] 封档总评细粒度信号拆分 + bio_system / bio_brief")
    sig = PE.extract_epilogue_volume_signals(
        sphere=style.SPHERE_SINIC, vol_no=1, n_volumes=2,
        start=1836, end=1850, years=15,
        start_govt="专制君主国", end_govt="专制帝国", rulers=["阮福胆"],
        has_war=False, war_count=0,
        has_fiscal=True, fiscal_dominant="surplus",
        has_trade=False, trade_status="",
        has_law=False, has_epidemic=False, has_territory_change=False,
        has_tech=False, has_world_wars=False,
        n_events=4, facts_chars=1200,
        has_elections=False,
        has_finance=True, has_stock_market=False, has_inflation_gdp=True,
        has_regions=True, has_urban=True, has_rail_or_tram=False, has_pollution=False, has_decrees=False,
        has_diplomacy=True, has_gp_rank=True, has_pacts=False, has_subjects=False,
    )
    br = PE.compose_epilogue_volume_brief(sig)
    txt = br["dynamic_brief"]
    _record("epilogue.volume.granular", txt)
    check("物价通胀与实际产出增速" in txt and "股市" not in txt, f"finance 细粒度拆分失灵: {txt}")
    check("核心州城镇化崛起" in txt and "铁路" not in txt and "电车" not in txt and "烟尘" not in txt and "政令" not in txt,
          f"regions 细粒度拆分失灵: {txt}")
    check("国际位次" in txt and "属国" not in txt and "外交阵线" not in txt,
          f"diplomacy 细粒度拆分失灵: {txt}")
    check("议会" not in txt, f"无选举政体变迁仍提议会: {txt}")

    bio_sys = style.EPILOGUE["bio_system"]
    _record("epilogue.bio_system", bio_sys)
    check("征兵告示" not in bio_sys and "新式学堂" not in bio_sys, f"bio_system 残留硬写词: {bio_sys}")
    check("官府告示" in bio_sys and "税单物价" in bio_sys, f"bio_system 缺正向替代表述: {bio_sys}")

    person = {
        "name": "阮文甲", "gender": "female", "birth_year": 1836, "place": "顺化",
        "education_law": "law_no_schools", "children_assimilate": True,
        "legal_status": "free", "women_law": "law_legal_guardianship",
        "state_by_year": {
            1836: {"legal_status": "free", "women_law": "law_legal_guardianship", "guardian_kind": "father",
                   "home_tenure": "kin", "savings_mhc": 1.0, "years_positive_saving": 1},
            1850: {"legal_status": "free", "women_law": "law_legal_guardianship", "guardian_kind": "husband",
                   "home_tenure": "kin", "savings_mhc": 2.0, "years_positive_saving": 4},
        },
    }
    bio_br = PE.compose_epilogue_bio_brief(
        bio_mode="truncate", person=person, start=1836, end=1850,
        nodes=[{"source": "laws", "text": "颁行税法"}],
    )
    bt = bio_br["dynamic_brief"]
    _record("epilogue.bio_brief.noschool", bt)
    for bad in ("学堂课本", "学堂语文", "堂区布告", "电灯", "电车", "铁路"):
        check(bad not in bt, f"无学校 bio_brief 残留「{bad}」: {bt}")


# ---------------------------------------------------------------------------
# 12. 需求 4: 元首自晤去重全覆盖单测
# ---------------------------------------------------------------------------

def test_12_ruler_self_meeting():
    print("[12] 需求 4: 元首自晤去重 (cabinet_meeting / meet_tycoon / 缓存兜底 / 大臣访谈)")
    snap_1907 = {
        "year": 1907,
        "capital": "顺化",
        "ruler": "荀阮",
        "ruler_id": 100667516,
        "ruler_info": {"id": 100667516, "name": "荀阮", "display_name": "荀阮", "title": "主席"},
        "interest_groups": [
            {"name": "ig_trade_unions", "in_government": True, "leader_name": "荀阮", "leader_id": 100667516},
            {"name": "ig_red_army", "in_government": True, "leader_name": "申阮", "leader_id": 83886169},
            {"name": "ig_intelligentsia", "in_government": True, "leader_name": "仲合尊室", "leader_id": 167777068},
        ],
        "laws_in_progress": [{"law": "law_cooperative_ownership"}],
        "states": [],
        "active_laws": [],
    }
    check(JS._is_same_as_ruler(100667516, "别人", snap_1907, "主席荀阮") is True, "ID 相同未判定为元首本人")
    check(JS._is_same_as_ruler(999999, "荀阮", snap_1907, "主席荀阮") is True, "无头衔姓名相同未判定为元首本人")
    check(JS._is_same_as_ruler(None, "主席荀阮", snap_1907, "主席荀阮") is True, "带头衔姓名相同未判定为元首本人")
    check(JS._is_same_as_ruler(83886169, "申阮", snap_1907, "主席荀阮") is False, "误伤其他大臣")

    # 强制仅抽 cabinet_meeting 验证 _assemble_ruler_activity
    orig_pool = list(JS._RULER_ACTIVITY_POOL)
    try:
        JS._RULER_ACTIVITY_POOL[:] = [(100, "cabinet_meeting")]
        act, kind, _sid = JS._assemble_ruler_activity({}, snap_1907, 1)
        check(kind == "cabinet_meeting" and act is not None, f"cabinet_meeting 生成失败: {act}")
        check("与荀阮" not in act and "申阮" in act and "仲合尊室" in act,
              f"cabinet_meeting 仍含元首自晤: {act}")

        # 执政利益集团领袖全为元首本人 (无其他大臣) → 自然回退「与各部大臣」
        snap_solo = copy.deepcopy(snap_1907)
        snap_solo["ruler_info"] = {"name": "阮福时", "display_name": "阮福时", "title": "皇帝"}
        snap_solo["ruler_id"] = 42
        snap_solo["ruler"] = "阮福时"
        snap_solo["interest_groups"] = [
            {"name": "ig_landowners", "in_government": True, "leader_name": "阮福时", "leader_id": 42},
            {"name": "ig_armed_forces", "in_government": True, "leader_name": "皇帝阮福时", "leader_id": 999},
        ]
        act_solo, _, _ = JS._assemble_ruler_activity({}, snap_solo, 1)
        check(act_solo and "各部大臣" in act_solo and "与阮福时" not in act_solo and "与皇帝阮福时" not in act_solo,
              f"独揽执政集团时未回退各部大臣: {act_solo}")

        # meet_tycoon: CEO 与元首同人 (即使 ID 不同但姓名一致) 应跳过
        JS._RULER_ACTIVITY_POOL[:] = [(100, "meet_tycoon")]
        cdb = {1: {"country": 1, "ceo": 777, "name": "test_co"}}
        chars = {777: {"name": "荀阮"}}
        act_tyc, _, _ = JS._assemble_ruler_activity({}, snap_1907, 1, chars=chars, companies_db=cdb)
        check(act_tyc is None, f"meet_tycoon 未过滤同名元首 CEO: {act_tyc}")
    finally:
        JS._RULER_ACTIVITY_POOL[:] = orig_pool

    # 历史缓存 raw_1907.json 中的自晤句式兜底清洗
    d1907 = _load_danam(1907)
    if d1907 and d1907.get("ruler_activity"):
        cleaned = journal._normalize_ruler_activity(d1907["ruler_activity"])
        check("与荀阮" not in cleaned and "申阮" in cleaned,
              f"历史缓存 1907 自晤句式未清洗: {cleaned}")

    # 杂志 _facts_minister: 1904 大南荀阮同时为主席与总工会领袖，不称作「大臣荀阮」
    d1904 = _load_danam(1904)
    if d1904:
        mf = magazine._facts_minister(d1904["magazine"], d1904)
        check("大臣荀阮" not in mf and "由统治者荀阮本人兼任该集团领袖" in mf,
              f"1904 大南 _facts_minister 仍把主席荀阮写为大臣: {mf}")


# ---------------------------------------------------------------------------
# 13. 全量负向提示词零容忍扫描
# ---------------------------------------------------------------------------

def test_13_zero_negative_prompts():
    print("[13] 全量负向提示词零容忍扫描")
    # 追加扫描所有 12 题材声部常量与共享规则
    for k, v in style.MAGAZINE_VOICES.items():
        _record(f"style.MAGAZINE_VOICES[{k}]", v)
    for k, v in style.SECTION_MATERIAL_GUIDES.items():
        _record(f"style.SECTION_MATERIAL_GUIDES[{k}]", v)
    for k, v in style.TOTALITARIAN_STYLES.items():
        for fld in ("voice", "masthead", "econ_guide", "ads_guide", "mag_voice"):
            _record(f"style.TOTALITARIAN_STYLES[{k}].{fld}", v.get(fld) or "")
    for nm in ("NONFICTION_RULE", "NONFICTION_RULE_SCENE", "NONFICTION_RULE_MACRO", "STATE_FLAVOR_RULE"):
        _record(f"magazine.{nm}", getattr(magazine, nm, ""))

    hits = 0
    for label, text in ALL_GENERATED_PROMPTS:
        m = NEG_RE.search(text)
        if m:
            hits += 1
            s = max(0, m.start() - 20)
            ctx = text[s:m.end() + 20].replace("\n", " ")
            check(False, f"[负向提示词] {label}: 命中「{m.group(0)}」 -> …{ctx}…")
    print(f"      共扫描 {len(ALL_GENERATED_PROMPTS)} 段提示词文本，负向词命中 {hits} 处")


def main():
    test_01_price()
    test_02_turmoil()
    test_03_service()
    test_04_disease()
    test_05_war_and_court()
    test_06_four_feature_voices()
    test_07_voting()
    test_08_crime()
    test_09_migration()
    test_10_shared_and_newspaper()
    test_11_epilogue_signals()
    test_12_ruler_self_meeting()
    test_13_zero_negative_prompts()

    print()
    if FAIL:
        print(f"共 {len(FAIL)} 项失败")
        return 1
    print("全部通过！(需求 3 全 11 类场景 + 需求 4 元首自晤去重 + 全量负向词零命中)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
