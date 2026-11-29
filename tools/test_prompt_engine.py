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


def main():
    test_synthetic_epilogue_matrix()
    test_real_campaigns()
    print()
    if FAIL:
        print(f"共 {len(FAIL)} 项失败")
        return 1
    print("全部通过 (条件引擎全排列 + 真实存档回归 + 零负向/工程腔/罐头句)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
