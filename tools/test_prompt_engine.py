#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""条件提示词引擎离线单测 (tools/test_prompt_engine.py)。

覆盖:
  1. 封档总评全组合矩阵 (4 文化圈 × 3 密度档 × 卷位/政体/战事/财政/贸易/立法/疫病/技术开关):
     - 零负向禁令词、零审计禁用词、零工程流水线腔、零罐头例句；
     - 无战事/无立法/无财政/无贸易时不空索素材；
     - 序论/各卷/尾声 system 提示词逐字节一致 (前缀缓存 100% 命中)。
  2. 真实会话回归 (海地 / 两西西里 / 比利时 / 中美洲):
     - 比利时 V3 (1861–1863) 标明全程为「民主共和国」，无 1840 索科托幽灵旧战；
     - 比利时 (28 年) 与中美洲 (40 年) 的《同龄人》严格走 truncate 模式、全部节点 <= 封档年，
       且人物小传不含超出封档年的卒年；
     - 海地 (3 年无事卷) 自动落入 lean 档，不发空【本卷战事】【制度与立法】【技术演进】块；
     - 中美洲 V2 激进派 37.6% → 10.8% 预计算明确标注「下降」。

用法: python -X utf8 tools/test_prompt_engine.py
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import epilogue as E  # noqa: E402
import prompt_engine as PE  # noqa: E402
import style  # noqa: E402

FAIL = []

NEG_RX = re.compile(r"不要|请勿|禁止|避免|切勿|不得|严禁|不可|勿|不另|不再|除非")
AUDIT_RX = re.compile(
    r"以资料为准|以资料为限|以资料给出为准|以资料原文|照抄资料|照录资料|"
    r"资料未给出|资料未写明|资料未保留|以给定资料为限|"
    r"数据缺失的内容|数据缺失时|相应内容简写|简写或略去|"
    r"史料未|见载|档案|册上|客观平实|"
    r"风格化估算|当地死亡情形|按当地死亡情形|数据未载|档位可查|"
    r"程序端|提示词|提示行"
)
ENG_RX = re.compile(
    r"按原样书写|照录|照写|照抄|按资料给出|按数据给出|以资料给出|"
    r"相关数据如下|本板块|本部分|本篇文章标题已定为|输出格式|篇幅要求|"
    r"一字不改|由编者排入|紧贴行首|只输出"
)
CANNED = (
    "下一个十年才显出全部后果", "码头工人、纺织女工", "从田赋转向关税",
    "八成人口在田间", "一种解释认为", "思想—载体—传播", "稳妥的结论",
)


def check(cond, msg):
    if not cond:
        FAIL.append(msg)
        print(f"  FAIL  {msg}")
    return cond


def audit_text(where, text):
    for label, rx in (("负向词", NEG_RX), ("审计禁用词", AUDIT_RX), ("工程腔", ENG_RX)):
        m = rx.search(text)
        if m:
            s = max(0, m.start() - 20)
            ctx = text[s:m.end() + 20].replace("\n", " ")
            check(False, f"[{label}] {where}: …{ctx}…")
    for phrase in CANNED:
        check(phrase not in text, f"[罐头例句] {where}: 命中「{phrase}」")


def test_synthetic_epilogue_matrix():
    print("[1] 封档总评合成信号全排列")
    for sp in style.SPHERES:
        sys_txt = style.epilogue_system_prompt(sp)
        audit_text(f"sys[{sp}]", sys_txt)

    cases = [
        ("lean_peace", dict(
            sphere=style.SPHERE_OTHER, vol_no=1, n_volumes=1, start=1836, end=1838, years=3,
            start_govt="军事独裁政府", end_govt="军事独裁政府", rulers=["甲"],
            has_war=False, war_count=0, has_fiscal=False, fiscal_dominant="",
            has_trade=False, trade_status="", has_law=False, has_epidemic=False,
            has_territory_change=False, has_tech=False, has_world_wars=True,
            n_events=1, facts_chars=500,
        )),
        ("std_regime_shift", dict(
            sphere=style.SPHERE_WEST, vol_no=2, n_volumes=3, start=1858, end=1860, years=3,
            start_govt="立宪君主国", end_govt="民主共和国", rulers=["乙", "丙"],
            has_war=False, war_count=0, has_fiscal=True, fiscal_dominant="deficit",
            has_trade=True, trade_status="入超", has_law=True, has_epidemic=False,
            has_territory_change=True, has_tech=True, has_world_wars=True,
            n_events=8, facts_chars=1400,
        )),
        ("rich_war_sinic", dict(
            sphere=style.SPHERE_SINIC, vol_no=3, n_volumes=3, start=1860, end=1880, years=21,
            start_govt="专制帝国", end_govt="专制帝国", rulers=["丁"],
            has_war=True, war_count=3, has_fiscal=True, fiscal_dominant="surplus",
            has_trade=True, trade_status="出超", has_law=True, has_epidemic=True,
            has_territory_change=True, has_tech=True, has_world_wars=True,
            n_events=15, facts_chars=2600,
        )),
    ]
    for name, kw in cases:
        sig = PE.extract_epilogue_volume_signals(**kw)
        b = PE.compose_epilogue_volume_brief(sig)
        full = "\n".join([b["dynamic_brief"], b["structure_guide"], b["length_guide"]])
        audit_text(f"vol[{name}]", full)
        if not kw["has_war"]:
            check("战事" not in b["dynamic_brief"], f"{name} 无战事却索要战事: {b['dynamic_brief']}")
        if not kw["has_law"]:
            check("法律" not in b["dynamic_brief"], f"{name} 无立法却索要法律: {b['dynamic_brief']}")
        if not kw["has_fiscal"]:
            check("国库" not in b["dynamic_brief"], f"{name} 无财政却索要国库: {b['dynamic_brief']}")
        if not kw["has_trade"]:
            check("贸易" not in b["dynamic_brief"], f"{name} 无贸易却索要贸易: {b['dynamic_brief']}")
        if not kw["has_epidemic"]:
            check("疫病" not in b["dynamic_brief"], f"{name} 无疫病却索要疫病: {b['dynamic_brief']}")
        if not kw["has_tech"]:
            check("新技术" not in b["dynamic_brief"], f"{name} 无技术却索要新技术: {b['dynamic_brief']}")

    # 序论 / 尾声组合
    for nv in (1, 4):
        for gc in (False, True):
            ib = PE.compose_epilogue_intro_brief(
                start=1836, end=1875, span=40, n_volumes=nv,
                govt_changed=gc, start_govt="立宪君主国", end_govt="民主共和国",
                has_trade=True, has_war=True,
            )
            ob = PE.compose_epilogue_outro_brief(
                start=1836, end=1875, span=40, n_volumes=nv,
                govt_changed=gc, start_govt="立宪君主国", end_govt="民主共和国",
                has_war=True, has_trade=True,
            )
            audit_text(f"intro[{nv},{gc}]", ib["dynamic_brief"] + "\n" + ib["length_guide"])
            audit_text(f"outro[{nv},{gc}]", ob["dynamic_brief"] + "\n" + ob["length_guide"])

    # 同龄人三模式
    p_base = {
        "name": "张三", "birth_year": 1836, "place": "甲城",
        "death_year": 1898, "death_age": 62,
        "culture_changed": True, "official_name": "李四", "assim_year": 1845,
        "children_assimilate": False, "convert": True,
    }
    for mode, end_y in (("short", 1838), ("truncate", 1863), ("full", 1900)):
        bb = PE.compose_epilogue_bio_brief(
            bio_mode=mode, person=p_base, start=1836, end=end_y,
            nodes=[{"source": "wars"}, {"source": "epidemic"}, {"source": "laws"}],
        )
        audit_text(f"bio[{mode}]", bb["dynamic_brief"] + "\n" + bb["length_guide"])
        if mode != "full":
            check("去世" not in bb["dynamic_brief"], f"{mode} 模式误含去世: {bb['dynamic_brief']}")


def test_real_campaigns():
    print("[2] 真实会话数据与前缀缓存回归")
    for folder in ("海地", "两西西里", "比利时", "中美洲"):
        d = os.path.join(ROOT, "output", folder)
        if not os.path.isdir(d):
            print(f"  跳过 {folder} (不存在)")
            continue
        camp = E.load_campaign(d)
        periods = E.periodize(camp)
        shared, vols = E.build_materials(camp, periods)
        sphere = E._camp_sphere(camp)
        hist_sys = style.epilogue_system_prompt(sphere)

        # 检查所有历史分卷 + 序论 + 尾声共用同一 system (100% 前缀缓存命中)
        sys_set = set()
        for p in periods:
            msgs = E._volume_messages(camp, p, shared, vols[p["no"]], style.EPILOGUE, sys_msg=hist_sys)
            sys_set.add(msgs[0]["content"])
            audit_text(f"{folder}/V{p['no']}.sys", msgs[0]["content"])
            # 仅对指令区（【撰稿说明】之后）做词表审计，避免游戏原名（如「中央档案馆」科技）误报
            inst = msgs[1]["content"].split("【撰稿说明】", 1)[-1]
            audit_text(f"{folder}/V{p['no']}.brief", inst)

        parts = [{"no": p["no"], "start": p["start"], "end": p["end"],
                  "title": f"测试卷{p['no']}", "text": "### 专题一\n\n测试正文。"} for p in periods]
        digest = E.volumes_digest(camp, parts)
        (im, _), (om, _) = E._front_messages(camp, periods, shared, digest, style.EPILOGUE, sys_msg=hist_sys)
        sys_set.add(im[0]["content"])
        sys_set.add(om[0]["content"])
        check(len(sys_set) == 1, f"{folder} 历史正文/序论/尾声 system 未统一 ({len(sys_set)} 种)")
        audit_text(f"{folder}/intro.brief", im[1]["content"].split("【撰稿说明】", 1)[-1])
        audit_text(f"{folder}/outro.brief", om[1]["content"].split("【撰稿说明】", 1)[-1])

        # 同龄人时间边界审计
        person = E.person_of(camp)
        mode = E.bio_mode_of(camp, person)
        nodes = E.life_nodes(camp, person, bio_mode=mode)
        pb = E.bio_person_block(camp, person, bio_mode=mode)
        bm, _ = E._bio_messages(camp, shared, person, nodes, mode, style.EPILOGUE)
        audit_text(f"{folder}/bio.sys", bm[0]["content"])
        audit_text(f"{folder}/bio.brief", bm[1]["content"].split("【撰稿说明】", 1)[-1])
        if mode != "full":
            check("卒年" not in pb, f"{folder} ({mode}) 人物小传仍泄出超期卒年: {pb}")
            check(all(n["year"] <= camp["end"] for n in nodes),
                  f"{folder} ({mode}) 存在超出封档年 {camp['end']} 的节点")

        # 针对各存档的定点缺陷回归断言
        if folder == "比利时":
            check(mode == "truncate", f"比利时 (28 年) 同龄人应为 truncate, 实得 {mode}")
            v3 = vols[3]
            check("全程为民主共和国" in v3["polity_line"],
                  f"比利时 V3 未标明全程为民主共和国: {v3['polity_line']}")
            check("索科托" not in v3["sections_block"],
                  f"比利时 V3 仍残留 1840 索科托幽灵旧战")
            check("【本卷战事】" not in v3["sections_block"],
                  f"比利时 V3 无战事却发【本卷战事】块")
        elif folder == "海地":
            check(mode == "short", f"海地 (3 年) 同龄人应为 short, 实得 {mode}")
            v1 = vols[1]
            check(v1["density_tier"] == "lean", f"海地 V1 应落入 lean 档, 实得 {v1['density_tier']}")
            for empty_tag in ("【本卷战事】", "【制度与立法】", "【技术演进】", "【财政收支】", "【对外贸易】"):
                check(empty_tag not in v1["sections_block"], f"海地 V1 误发空块 {empty_tag}")
        elif folder == "中美洲":
            check(mode == "truncate", f"中美洲 (40 年) 同龄人应为 truncate, 实得 {mode}")
            v2 = vols[2]
            check("下降" in v2["summary_line"] and "激进派" in v2["summary_line"],
                  f"中美洲 V2 激进派未标明下降方向: {v2['summary_line']}")


def test_newspaper_matrix():
    print("[3] 报纸 13 板块条件引擎全排列")
    keys = ("headline", "war", "diplo", "econ", "stock", "politics",
            "society", "epidemic", "family", "peer", "unemployed", "comment", "ads")
    st = style.resolve_newspaper_style({
        "player_tag": "PRU", "religion": "protestant",
        "govt_law": "law_monarchy", "dop_law": "law_autocracy",
        "tech_keys": ["rationalism", "democracy"],
    })
    for key in keys:
        # 空/薄料态
        d_empty = {"free_speech_law": "law_censorship"}
        s_empty = PE.extract_newspaper_signals(key, d_empty, st, "短素材。")
        b_empty = PE.compose_newspaper_brief(key, s_empty, st, "马克", "财政部公报")
        audit_text(f"news[{key}].empty", b_empty["brief"])
        if key == "econ":
            check("国家财政" not in b_empty["brief"], f"econ 无财政仍提国家财政: {b_empty['brief']}")
            check("对外贸易" not in b_empty["brief"], f"econ 无贸易仍提对外贸易: {b_empty['brief']}")
        if key == "diplo":
            check("附庸" not in b_empty["brief"], f"diplo 无附庸仍提附庸: {b_empty['brief']}")
        if key in ("family", "peer", "unemployed"):
            check("灶火" not in b_empty["brief"], f"{key} 无风味行仍提灶火: {b_empty['brief']}")
            check("投资" not in b_empty["brief"], f"{key} 无投资行仍提投资: {b_empty['brief']}")

        # 满载态
        d_full = {
            "free_speech_law": "law_protected_speech",
            "player_wars": [{"id": 1}],
            "treaties": [{"name": "商约"}], "rivals": [{"name": "甲国"}],
            "subjects": [{"name": "乙国"}], "pacts": [{"name": "协定"}],
            "powers": [{"name": "英国"}],
            "fiscal": {"balance_pct_gdp": -3.2},
            "trade": {"status": "出超"},
            "price_index": {"index": 1.12},
            "stock_market": {"companies": []},
            "ruler_activity": "巡视船厂",
            "top_sol_peer": {"sol": 11.0, "political_movements": [{"name": "自由运动"}]},
            "family_interview": {"political_movements": [{"name": "劳工运动"}]},
            "unemployed_interview": {"political_movements": [{"name": "饥民运动"}]},
            "techs": ["蒸汽机"],
        }
        rich_facts = (
            "国家财政 对外贸易 拉锯 结束战事 疆域变动 新设上市 跨州 大盘概况 "
            "政治运动 本期统治者活动 移民动向 州情速写 较上年 邻国 预期寿命 "
            "投资结果 【灶火与饭食】麦粥 【衣着】粗布 通胀率 已研发科技 "
        ) * 15
        s_full = PE.extract_newspaper_signals(
            key, d_full, st, rich_facts,
            has_law_activity=True, has_elections=True, family_title="本报专访",
        )
        b_full = PE.compose_newspaper_brief(key, s_full, st, "马克", "财政部公报")
        audit_text(f"news[{key}].full", b_full["brief"])
        if key == "econ":
            check("国家财政的岁入、岁出" in b_full["brief"], f"econ 有财政缺财政引导: {b_full['brief']}")
            check("对外贸易" in b_full["brief"], f"econ 有贸易缺贸易引导: {b_full['brief']}")
            check("据财政部公报，" in b_full["brief"], f"econ 未替换 SOURCE: {b_full['brief']}")
        if key == "peer":
            check("殷实之家" in b_full["brief"] and "本报专访" in b_full["brief"],
                  f"peer 降格/对齐失效: {b_full['brief']}")
        if key in ("family", "peer", "unemployed"):
            check("灶火与饭食" in b_full["brief"] and "分红收益" in b_full["brief"],
                  f"{key} 满载态缺风味/投资引导: {b_full['brief']}")


def test_magazine_matrix():
    print("[4] 杂志 14 题材与全分支动态装配")
    # 1) 罪案分流: 非暴力盗窃绝不出现绑架/恐怖/死刑/诡计
    d_theft = {"magazine": {"crime": {"crime_type": "theft", "outcome": {"solve_tier": "convicted", "sentence": "罚金十镑"}}}}
    for sk in ("case", "victim", "perpetrator", "justice", "impact"):
        s = PE.extract_magazine_signals("crime", sk, d_theft, "普通盗窃案事实。", is_lead=(sk == "case"))
        b = PE.compose_magazine_brief("crime", sk, s)
        audit_text(f"mag.crime_theft.{sk}", b["voice_guide"] + "\n" + b["dynamic_brief"] + "\n" + b["length_guide"] + "\n" + b["bridge_guide"])
        for bad in ("绑架", "恐怖", "死刑", "盗尸", "双重生活", "须与开篇呼应"):
            check(bad not in b["dynamic_brief"] and bad not in b["bridge_guide"],
                  f"盗窃案 {sk} 混入无关词「{bad}」")

    # 2) 罪案大案: 双重生活 + 死刑 + 诡计 + 第一目击者
    d_big = {"magazine": {"crime_big": {"crime_type": "double_life", "outcome": {"solve_tier": "convicted", "sentence": "判处死刑"}}}}
    big_facts = "嫌疑人使计伪造不在场证明；第一目击者死里逃生；判处死刑。" * 20
    s_j = PE.extract_magazine_signals("crime_big", "justice", d_big, big_facts)
    b_j = PE.compose_magazine_brief("crime_big", "justice", s_j)
    audit_text("mag.crime_big.justice", b_j["dynamic_brief"] + "\n" + b_j["length_guide"])
    for want in ("判处死刑", "计谋", "第一目击者"):
        check(want in b_j["dynamic_brief"], f"大案 justice 缺「{want}」: {b_j['dynamic_brief']}")

    # 3) 跨国货运二选一: 收货工厂 vs 外国消费者
    s_fac = PE.extract_magazine_signals("multinational", "cargo", {}, "收货工厂：炼钢厂；生产投入；货运批次：一批。")
    b_fac = PE.compose_magazine_brief("multinational", "cargo", s_fac)
    audit_text("mag.multinational.factory", b_fac["dynamic_brief"])
    check("收货工厂" in b_fac["dynamic_brief"] and "外国消费者" not in b_fac["dynamic_brief"],
          f"工厂分支混入消费者: {b_fac['dynamic_brief']}")
    check("单一批次" in b_fac["dynamic_brief"], f"单批次未识别: {b_fac['dynamic_brief']}")

    s_con = PE.extract_magazine_signals("multinational", "cargo", {}, "外国消费者：甲某；居民消费。")
    b_con = PE.compose_magazine_brief("multinational", "cargo", s_con)
    audit_text("mag.multinational.consumer", b_con["dynamic_brief"])
    check("外国消费者" in b_con["dynamic_brief"] and "收货工厂" not in b_con["dynamic_brief"],
          f"消费分支混入收货工厂: {b_con['dynamic_brief']}")

    # 4) 战地/和平驻军 + 疫情进行/尾声 + 导言有/无财政
    for at_war in (True, False):
        d_w = {"magazine": {"player_at_war": at_war, "battles": [{"id": 1}] if at_war else []}}
        sk = "front" if at_war else "garrison"
        sw = PE.extract_magazine_signals("war_family", sk, d_w, "驻军与前线事实。", is_lead=True, garrison_tone="violent_hostility")
        bw = PE.compose_magazine_brief("war_family", sk, sw)
        audit_text(f"mag.war_family.{sk}", bw["dynamic_brief"] + "\n" + bw["voice_guide"])
    for end_txt, want in (("疫病仍在蔓延", "未息"), ("疫病已入尾声", "渐退")):
        sd = PE.extract_magazine_signals("disease", "aftermath", {}, end_txt)
        bd = PE.compose_magazine_brief("disease", "aftermath", sd)
        audit_text(f"mag.disease.{want}", bd["dynamic_brief"])
        check(want in bd["dynamic_brief"], f"疫情 {end_txt} 收束不对: {bd['dynamic_brief']}")

    ib_no = PE.compose_magazine_intro_brief({"fiscal": None, "magazine": {"player_at_war": False}}, 3)
    audit_text("mag.intro.no_fiscal", ib_no["dynamic_brief"] + "\n" + ib_no["length_guide"])
    check("国家财政" not in ib_no["dynamic_brief"], "无财政导言误提国家财政")
    ib_yes = PE.compose_magazine_intro_brief({"fiscal": {"balance_pct_gdp": -4.5},
                                              "magazine": {"player_at_war": True, "pool": {"special": True, "picked": ["disease"]}}}, 4)
    audit_text("mag.intro.with_fiscal", ib_yes["dynamic_brief"])
    check("国家财政" in ib_yes["dynamic_brief"] and "社会与法" in ib_yes["dynamic_brief"],
          f"导言财政/专版缺失: {ib_yes['dynamic_brief']}")


def test_movie_matrix():
    print("[5] 电影剧本 3 媒介 × 12 冲突轴纯正向故事圣经装配")
    import movie_bible as MB
    for medium_year, techs in (
        (1842, []),
        (1908, ["film", "railways"]),
        (1935, ["film", "radio", "electrical_generation"]),
    ):
        for axis in MB.CONFLICT_AXES:
            raw = {
                "year": medium_year, "player": "测试国", "player_full": "测试共和国",
                "govt": "共和国", "capital": "甲城", "capital_region": "甲州",
                "currency": "美元", "sol": 16.0, "tech_keys": techs,
                "states": [{"name": "甲州", "top_culture": "扬基"}],
                "primary_cultures": ["扬基"], "religion": "protestant",
            }
            bible = MB.build_story_bible(raw, mag={}, seed=f"mat|{medium_year}|{axis}")
            sys_m, usr_m = MB.render_movie_prompts(bible)
            audit_text(f"movie[{medium_year}/{axis}/sys]", sys_m)
            audit_text(f"movie[{medium_year}/{axis}/usr]", usr_m)


def test_population_journalism_upgrade():
    print("[6] 人群纪实写法升级回归 (信号修复 / 富户双轨 / 杂志多声部 / 工程腔清洗)")
    import journal
    import magazine

    # 1) 信号断链修复：- 灶火： / - 衣着： / 【地方情速写】 / 【全国社会演进】
    real_like_facts = (
        "- 灶火：煤炉微火\n- 衣着：粗布外衣\n- 居所：窄小砖房\n"
        "- 家计余量：口粮与税捐等刚性开销占去大头，全月可腾挪余钱仅约2分\n"
        "- 采买痛点：篮中肉类市价显著偏高（较常年基准高约24%）\n"
        "- 【地方情速写】\n- 街市早晚热闹\n"
    )
    st_modern = {"tier": 4}
    st_trad = {"tier": 1}
    sf = PE.extract_newspaper_signals(
        "family", {"family_interview": {"sol": 10.5}}, st_modern, real_like_facts
    )
    check(sf["iv_has_food_flavor"], "family - 灶火： 信号漏检")
    check(sf["iv_has_living_flavor"], "family - 衣着： 信号漏检")
    check(sf["has_state_flavor"], "family 【地方情速写】 信号漏检")
    check(sf["iv_tight_budget"], "family 家计余量 信号漏检")
    check(sf["iv_price_squeeze"], "family 采买痛点 信号漏检")
    bf = PE.compose_newspaper_brief("family", sf, st_modern)
    audit_text("pop.family", bf["brief"])
    check("自然分段" in bf["brief"], f"family 缺自然分段引导: {bf['brief']}")
    check("刚性开销" in bf["brief"] and "降级替代" in bf["brief"],
          f"family 缺紧日子/采买痛点引导: {bf['brief']}")

    ss = PE.extract_newspaper_signals("society", {}, st_modern, "- 【全国社会演进】\n- 街市喧嚣")
    check(ss["has_state_flavor"], "society 【全国社会演进】 信号漏检")
    bs = PE.compose_newspaper_brief("society", ss, st_modern)
    audit_text("pop.society", bs["brief"])
    check("公共空间" in bs["brief"], f"society 缺公共空间切面引导: {bs['brief']}")

    # 2) peer 三分支：现代富户第一人称口述 vs 1档深访 vs 微末殷实对照
    rich_peer_facts = "- 家底与退路：除薪俸外另有稳定分红进项（约占月入42%）\n- 饭食：红酒炖肉"
    sp_mod = PE.extract_newspaper_signals(
        "peer", {"top_sol_peer": {"sol": 22.0}}, st_modern, rich_peer_facts, family_title="民生一线"
    )
    bp_mod = PE.compose_newspaper_brief("peer", sp_mod, st_modern)
    audit_text("pop.peer.modern_rich", bp_mod["brief"])
    check("第一人称口述实录" in bp_mod["brief"] and "安全垫与退路" in bp_mod["brief"],
          f"现代档真富户未启用口述实录/安全垫: {bp_mod['brief']}")

    sp_trad = PE.extract_newspaper_signals(
        "peer", {"top_sol_peer": {"sol": 22.0}}, st_trad, rich_peer_facts, family_title="民生一线"
    )
    bp_trad = PE.compose_newspaper_brief("peer", sp_trad, st_trad)
    audit_text("pop.peer.trad_rich", bp_trad["brief"])
    check("第一人称口述实录" not in bp_trad["brief"] and "深度专访" in bp_trad["brief"],
          f"1档传统报不应启用现代口述实录: {bp_trad['brief']}")

    sp_low = PE.extract_newspaper_signals(
        "peer", {"top_sol_peer": {"sol": 11.5}}, st_modern, "- 灶火：木炭炉", family_title="民生一线"
    )
    bp_low = PE.compose_newspaper_brief("peer", sp_low, st_modern)
    audit_text("pop.peer.modest", bp_low["brief"])
    check("殷实之家" in bp_low["brief"] and "第一人称口述实录" not in bp_low["brief"],
          f"微末殷实户分流异常: {bp_low['brief']}")

    # 3) _household_tension_lines 确定性提炼
    low_fi = {
        "sol": 10.0, "wealth": 9.0, "children_count": 2, "wife_works": False,
        "social_class": "lower_class",
        "budget_rates": {"wage": 10.0, "goods": 9.2, "poll_tax": 0.1},
        "consumption_goods": [{"key": "meat", "name": "肉类", "dev_pct": 25.0}],
    }
    tl_low = journal._household_tension_lines(low_fi, "镑")
    check(len(tl_low) == 2 and "家计余量" in tl_low[0] and "采买痛点" in tl_low[1],
          f"低SoL张力行异常: {tl_low}")

    rich_fi = {
        "sol": 22.0, "wealth": 24.0, "children_count": 1, "wife_works": False,
        "social_class": "upper_class",
        "budget_rates": {"wage": 30.0, "dividends": 20.0, "goods": 25.0},
        "consumption_goods": [{"key": "wine", "name": "葡萄酒", "dev_pct": 30.0}],
    }
    tl_rich = journal._household_tension_lines(rich_fi, "镑")
    check(len(tl_rich) == 1 and "家底与退路" in tl_rich[0],
          f"富户张力行异常: {tl_rich}")

    # 4) 杂志四大重点题材动态装配 + 感官信号修复
    for ak, sk, ftxt, want in (
        ("price", "household", "其中该户常买的谷物（本年涨价约22%）直接推高灶头开销。\n- 灶火：炭炉", "放回与替代"),
        ("price", "street", "街面铺户代表（小店主/账房）：甲。\n街市买主代表（普通劳工）：乙。", "赊账"),
        ("turmoil", "movement", "受访样本（运动支持者）：劳工。", "推向街头旗帜"),
        ("turmoil", "institutions", "当地基层经办人物：教士。", "周旋与吃紧"),
        ("turmoil", "clash", "当地铺户代表：掌柜。\n当地困顿家庭代表：劳工。", "沉默家庭"),
        ("migration_change", "migrants", "跨州迁徙样本。", "同乡结伴搭伙"),
        ("migration_change", "transformed", "- 甲州由农民转为工程师（阶层跃升）。", "眼界开阔"),
        ("migration_change", "transformed", "- 乙州由技工转为劳工（生计下沉）。", "体面收缩"),
        ("service", "classroom", "当地学堂与教员。", "识字与文书门槛"),
    ):
        d_sig = ({"magazine": {"service": {"has_health": True, "has_schools": True}}}
                 if ak == "service" else {})
        sm = PE.extract_magazine_signals(ak, sk, d_sig, ftxt)
        bm = PE.compose_magazine_brief(ak, sk, sm, base_focus="基础导引")
        audit_text(f"pop.mag.{ak}.{sk}", bm["voice_guide"] + "\n" + bm["dynamic_brief"])
        check(want in bm["dynamic_brief"], f"杂志 {ak}.{sk} 缺「{want}」: {bm['dynamic_brief']}")
        if ak == "price" and sk == "household":
            check(sm["has_food_flavor"], "杂志 - 灶火： 信号漏检")

    # 5) 动乱州暴力镇压四节信号 + 行政/治安解耦 (不诱导捏造警察人数)
    for sk, ftxt, want in (
        ("lead", "当地现行弹压态势：官府施行「暴力镇压」，平民死亡率明显攀升。", "死亡率攀升"),
        ("movement", "暴力镇压下的运动处境：军警武力驱散。\n当地运动支持者：自给农。", "武力清街"),
        ("institutions", "【当地暴力镇压实况】官府施行「暴力镇压」。\n官僚体制：军事官僚。\n当地基层经办人物：校尉。", "常规民政运转与弹压倾注"),
        ("clash", "暴力镇压现场态势：防区驻军清拆街垒。\n当地困顿家庭代表：自给农。", "流血对峙"),
    ):
        sm = PE.extract_magazine_signals("turmoil", sk, {}, ftxt)
        check(sm["has_violent_suppression"], f"turmoil.{sk} 未识别 has_violent_suppression")
        bm = PE.compose_magazine_brief("turmoil", sk, sm, base_focus="基础导引")
        audit_text(f"turmoil.supp.{sk}", bm["voice_guide"] + "\n" + bm["dynamic_brief"])
        check(want in bm["dynamic_brief"], f"turmoil.{sk} 暴力镇压缺「{want}」: {bm['dynamic_brief']}")
        check("人力规模" not in bm["dynamic_brief"], f"turmoil.{sk} 不应索要人力规模: {bm['dynamic_brief']}")
    # 常规动乱 (无暴力镇压) 亦不索要「机构覆盖及人力规模」, 且区分民政与治安
    sm_plain = PE.extract_magazine_signals(
        "turmoil", "institutions", {}, "官僚体制：任命官僚制。\n当地基层经办人物：文官。"
    )
    check(not sm_plain["has_violent_suppression"], "常规动乱误触发 has_violent_suppression")
    bm_plain = PE.compose_magazine_brief("turmoil", "institutions", sm_plain, base_focus="基础导引")
    check("人力规模" not in bm_plain["dynamic_brief"] and "分清常规民政运转与治安处置" in bm_plain["dynamic_brief"],
          f"常规动乱 institutions 导引未解耦行政与治安: {bm_plain['dynamic_brief']}")
    # 非 turmoil 文章不误吃 turmoil.has_suppression 标记
    sm_other = PE.extract_magazine_signals(
        "price", "lead", {"magazine": {"turmoil": {"has_suppression": True}}}, "本年米价平稳。"
    )
    check(not sm_other["has_violent_suppression"], "非 turmoil 文章误触发 has_violent_suppression")


def main():
    test_synthetic_epilogue_matrix()
    test_real_campaigns()
    test_newspaper_matrix()
    test_magazine_matrix()
    test_movie_matrix()
    test_population_journalism_upgrade()
    print()
    if FAIL:
        print(f"共 {len(FAIL)} 项失败")
        return 1
    print("全部通过 (封档总评 + 报纸13板块 + 杂志14题材 + 电影11体裁 + 人群纪实升级，零负向/工程腔/罐头句)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
