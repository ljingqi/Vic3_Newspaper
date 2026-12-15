#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""人物负面新闻与模块化花边新闻池回归测试 (tools/test_scandal_engine.py)。"""
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import scandal_engine as SE  # noqa: E402
import journal  # noqa: E402
import prompt_engine as PE  # noqa: E402

FAIL = []


def check(cond, msg):
    if cond:
        print(f"  PASS  {msg}")
    else:
        FAIL.append(msg)
        print(f"  FAIL  {msg}")
    return cond


def _base_data(**overrides):
    d = {
        "year": 1879,
        "player": "法兰西共和国",
        "player_tag": "FRA",
        "player_country_id": 33554899,
        "capital": "巴黎",
        "govt": "议会共和制",
        "govt_law": "law_parliamentary_republic",
        "dop_law": "law_universal_suffrage",
        "free_speech_law": "law_right_of_assembly",
        "religion": "catholic",
        "active_laws": ["law_parliamentary_republic", "law_universal_suffrage", "law_right_of_assembly"],
        "tech_keys": ["railways", "electric_telegraph", "mass_communication"],
        "ruler": "莱昂·高特尔斯",
        "ruler_display": "莱昂·高特尔斯",
        "ruler_title": "总理",
        "ruler_id": 1001,
        "ruler_traits": [],
        "ruler_trait_keys": [],
        "ruler_timed_modifiers": [],
        "ruler_is_female": False,
        "interest_groups": [
            {
                "id": 1, "name": "ig_devout", "definition": "ig_devout",
                "clout_pct": 12.0, "in_government": True, "approval_state": "happy",
                "leader_id": 2001, "leader_name": "查理·戴",
                "leader_trait_keys": ["scandalous"], "leader_traits": ["丑闻缠身"],
                "leader_timed_modifiers": ["embroiled_in_scandal"], "ig_timed_modifiers": [],
                "leader_is_female": False, "influencing_movements": [],
            },
            {
                "id": 2, "name": "ig_industrialists", "definition": "ig_industrialists",
                "clout_pct": 20.0, "in_government": True, "approval_state": "happy",
                "leader_id": 2002, "leader_name": "阿尔尚博·拉格朗日",
                "leader_trait_keys": ["alcoholic"], "leader_traits": ["酗酒"],
                "leader_timed_modifiers": [], "ig_timed_modifiers": [],
                "leader_is_female": False, "influencing_movements": [],
            },
            {
                "id": 3, "name": "ig_petty_bourgeoisie", "definition": "ig_petty_bourgeoisie",
                "clout_pct": 16.0, "in_government": False, "approval_state": "unhappy",
                "leader_id": 2003, "leader_name": "菲尔明·圣伯夫",
                "leader_trait_keys": ["ruthless"], "leader_traits": ["不择手段"],
                "leader_timed_modifiers": [], "ig_timed_modifiers": ["forced_disappearance_modifier"],
                "leader_is_female": False, "influencing_movements": [],
            },
        ],
        "political_movements": [
            {
                "id": 9001, "type": "movement_radical", "name": "激进主义运动",
                "ideology": "激进主义者", "radicalism": 0.65, "activism": "抗议",
                "support_pct": 9.5, "supporters": 1200000,
                "managed_status": "suppressed", "events": [],
                "leaders": [{"id": 3001, "name": "路易·布朗基", "traits": ["直率"], "trait_keys": ["direct"], "timed_modifiers": [], "is_female": False}],
            },
            {
                "id": 9002, "type": "movement_cultural_minority", "name": "非裔安的列斯民族主义运动",
                "ideology": "多元主义者", "radicalism": 0.80, "activism": "武斗",
                "support_pct": 0.5, "supporters": 20000,
                "managed_status": "suppressed", "events": [],
                "leaders": [],
            },
        ],
    }
    d.update(overrides)
    return d


def main():
    print("[1] 语料包加载与组合文法无占位符泄漏")
    for sp in ("west", "sinic", "islam", "other"):
        for role in ("politician", "agitator"):
            for fem in (False, True):
                for framing in ("official_smear", "veiled_hint", "balanced_critique", "sharp_expose", "tabloid_expose"):
                    d = _base_data(
                        capital={"west": "巴黎", "sinic": "北京", "islam": "伊斯坦布尔", "other": "里约"}[sp],
                        religion={"west": "catholic", "sinic": "confucian", "islam": "sunni", "other": "catholic"}[sp],
                        tech_keys=[],
                    )
                    m, txt = SE.compose_tabloid_story(
                        subject_name="测试人物", role=role, framing=framing, sphere=sp,
                        data=d, hits=[], is_female=fem, virtue_traits=["pious"],
                        seed_base=f"test|{sp}|{role}|{fem}|{framing}",
                    )
                    assert "{" not in txt and "}" not in txt, f"占位符泄漏: {txt}"
                    if sp == "islam":
                        assert "歌剧院" not in txt and "酒馆" not in txt, f"伊斯兰场所禁忌泄漏: {txt}"
                    if fem:
                        assert "花旦" not in txt and "歌妓" not in txt and "歌剧女伶" not in txt, f"女性对象冲突: {txt}"
                    assert "底片" not in txt and "汽车" not in txt and "总机接线员" not in txt, f"早期科技越界: {txt}"
    check(True, "4文化圈 × 2身份 × 2性别 × 5立场共80组合成零占位符/禁忌/性别/科技越界")

    print("[2] 新闻法 5 档权限矩阵与一党制覆盖")
    # 异议非法：保护统治者与执政 IG 领袖，放行在野与被打压鼓动者
    d_out = _base_data(
        free_speech_law="law_outlawed_dissent",
        ruler_trait_keys=["syphilis", "scandalous"],
        ruler_timed_modifiers=["embroiled_in_scandal"],
    )
    res_out = SE.build_politics_scandals(d_out, cfg={"scandal_news_enabled": True})
    pol_names_out = [x["name"] for x in res_out["politicians"]]
    check("莱昂·高特尔斯" not in pol_names_out, "异议非法下豁免统治者")
    check("查理·戴" not in pol_names_out and "阿尔尚博·拉格朗日" not in pol_names_out, "异议非法下豁免执政IG领袖")
    check("菲尔明·圣伯夫" in pol_names_out, "异议非法下必批被打压在野领袖")
    check(9001 in res_out["movements"], "异议非法下被打压且有鼓动者运动必出花边")
    check(9002 not in res_out["movements"], "被打压但无鼓动者运动(leaders=[])坚决不写")

    # 一党制强制按异议非法口径
    d_sp = _base_data(
        free_speech_law="law_free_speech",
        dop_law="law_single_party_state",
        active_laws=["law_single_party_state", "law_free_speech"],
        ruler_trait_keys=["syphilis"],
    )
    check(SE.detect_scandal_tone(d_sp) == "smear", "一党制强制走官报抹黑口径")

    # 言论自由：执政领袖与元首均可被揭黑
    d_fs = _base_data(
        free_speech_law="law_free_speech",
        ruler_trait_keys=["syphilis"],
        ruler_timed_modifiers=["embroiled_in_scandal"],
    )
    res_fs = SE.build_politics_scandals(d_fs, cfg={"scandal_news_enabled": True, "scandal_max_politicians": 3})
    pol_names_fs = [x["name"] for x in res_fs["politicians"]]
    check("莱昂·高特尔斯" in pol_names_fs or "查理·戴" in pol_names_fs, "言论自由下当权者可被直批")

    print("[3] 无负面特质被打压必出花边 + 伊斯兰酗酒禁忌分支 + 科技解锁")
    # 路易·布朗基仅有正面特质 direct，因运动被打压仍必出花边
    mv_item = res_out["movements"][9001]
    check(mv_item["is_suppressed"] and mv_item["motif"] is not None, f"无负面特质被打压鼓动者必出花边 (motif={mv_item['motif']})")

    d_isl = _base_data(
        player="奥斯曼帝国", player_tag="TUR", capital="伊斯坦布尔", religion="sunni",
        free_speech_law="law_free_speech",
        interest_groups=[{
            "id": 10, "name": "ig_landowners", "definition": "ig_landowners",
            "clout_pct": 30.0, "in_government": True, "approval_state": "happy",
            "leader_id": 5001, "leader_name": "拉希德帕夏",
            "leader_trait_keys": ["alcoholic"], "leader_traits": ["酗酒"],
            "leader_timed_modifiers": ["embroiled_in_scandal"], "ig_timed_modifiers": [],
            "leader_is_female": False, "influencing_movements": [],
        }],
        political_movements=[],
    )
    res_isl = SE.build_politics_scandals(d_isl, cfg={"scandal_news_enabled": True})
    check(len(res_isl["politicians"]) == 1 and "违禁" in res_isl["politicians"][0]["text"],
          "伊斯兰圈酗酒政客触发违禁饮酒张力分支")

    d_auto = _base_data(dop_law="law_autocracy", election=None, free_speech_law="law_free_speech")
    for yr in range(1840, 1850):
        d_auto["year"] = yr
        _, t = SE.compose_tabloid_story(
            subject_name="测试政客", role="politician", framing="tabloid_expose",
            sphere="west", data=d_auto, hits=[], seed_base=f"auto|{yr}",
        )
        assert "议院散会" not in t and "预算辩论" not in t, f"独裁无议会不应出现议院时机: {t}"
    check(True, "无议会政体彻底屏蔽议院散会/预算辩论时机")

    print("[4] 幂等性与跨年防撞步进")
    r1 = SE.build_politics_scandals(_base_data(), cfg={"scandal_news_enabled": True})
    r2 = SE.build_politics_scandals(_base_data(), cfg={"scandal_news_enabled": True})
    check(r1 == r2, "同输入 100% 幂等")
    texts_yrs = set()
    for yr in range(1870, 1878):
        r = SE.build_politics_scandals(_base_data(year=yr), cfg={"scandal_news_enabled": True})
        texts_yrs.add(r["movements"][9001]["text"])
    check(len(texts_yrs) >= 5, f"连续8年被打压鼓动者跨年步进多样化 ({len(texts_yrs)}/8 种不重复)")

    print("[5] journal.render_politics 双落点 + prompt_engine 纯正向词检查")
    pol_facts = journal.render_politics(_base_data())
    check("- 政坛风闻与人物批评" in pol_facts, "render_politics 政客落点生效")
    check("路易·布朗基" in pol_facts and ("花边传闻" in pol_facts or "官署放风" in pol_facts), "render_politics 运动鼓动者落点生效")
    check("非裔安的列斯民族主义运动" in pol_facts and "让-巴蒂斯特" not in pol_facts, "无鼓动者被打压运动不虚构干事")

    st = journal.resolve_style(journal.load_config(), _base_data())
    sigs = PE.extract_newspaper_signals("politics", _base_data(), st, pol_facts)
    brief = PE.compose_newspaper_brief("politics", sigs, st)["brief"]
    forbid = re.compile(r"不要|请勿|禁止|避免|切勿|不得|严禁|不可|勿|不另")
    check(sigs["has_politician_scandal"] and sigs["has_agitator_scandal"], "prompt_engine 准确识别双落点信号")
    check(not forbid.search(brief), f"politics 写作要旨零负向词: {brief}")

    print("[5b] 边缘利益集团不进政客花边池（政治运动不受影响）")
    d_marg = _base_data(
        interest_groups=[
            {
                "id": 10, "name": "ig_landowners", "definition": "ig_landowners",
                "clout_pct": 68.5, "in_government": True, "influence_type": "influential",
                "is_marginal": False, "leader_id": 2010, "leader_name": "地主首领",
                "leader_trait_keys": [], "leader_traits": [],
                "leader_timed_modifiers": [], "ig_timed_modifiers": [],
                "leader_is_female": False, "influencing_movements": [],
            },
            {
                "id": 11, "name": "ig_trade_unions", "definition": "ig_trade_unions",
                "clout_pct": 0.4, "in_government": False, "influence_type": "marginal",
                "is_marginal": True, "leader_id": 2011, "leader_name": "边缘工会首领",
                "leader_trait_keys": ["scandalous", "hedonist"], "leader_traits": ["丑闻缠身", "享乐主义者"],
                "leader_timed_modifiers": ["embroiled_in_scandal"], "ig_timed_modifiers": ["forced_disappearance_modifier"],
                "leader_is_female": False, "influencing_movements": [9001],
            },
            {
                "id": 12, "name": "ig_petty_bourgeoisie", "definition": "ig_petty_bourgeoisie",
                "clout_pct": 0.7, "in_government": False,
                "influence_type": "marginal", "is_marginal": True,
                "leader_id": 2012, "leader_name": "边缘小市民首领",
                "leader_trait_keys": ["scandalous", "cruel"], "leader_traits": ["丑闻缠身", "残暴"],
                "leader_timed_modifiers": ["embroiled_in_scandal"], "ig_timed_modifiers": [],
                "leader_is_female": False, "influencing_movements": [],
            },
        ],
    )
    res_marg = SE.build_politics_scandals(d_marg, cfg={"scandal_news_enabled": True})
    pol_names_marg = {x["name"] for x in res_marg["politicians"]}
    check("边缘工会首领" not in pol_names_marg, "is_marginal=True 工会首领不得进政客花边池")
    check("边缘小市民首领" not in pol_names_marg, "is_marginal=True 且 clout_pct 极低的小市民首领不得进政客花边池")
    check(9001 in res_marg["movements"], "过滤边缘 IG 不影响政治运动鼓动者花边池")

    print("[6] 法兰西 44 年存量 raw_*.json 全量离线回放")
    fra_dir = os.path.join(ROOT, "output", "法兰西", "data")
    if os.path.isdir(fra_dir):
        files = sorted(f for f in os.listdir(fra_dir) if re.fullmatch(r"raw_\d{4}\.json", f))
        sup_no_leader_skipped = 0
        pol_hits = 0
        mov_hits = 0
        for fn in files:
            raw = json.load(open(os.path.join(fra_dir, fn), encoding="utf-8"))
            res = SE.build_politics_scandals(raw, cfg={"scandal_news_enabled": True})
            pol_hits += len(res["politicians"])
            mov_hits += len(res["movements"])
            for mv in (raw.get("political_movements") or []):
                if SE.is_movement_suppressed(mv) and not SE.has_movement_leaders(mv):
                    assert mv.get("id") not in res["movements"], f"{fn} 无鼓动者被打压运动不应产出花边"
                    sup_no_leader_skipped += 1
        check(len(files) >= 44, f"法兰西 {len(files)} 年存量快照回放零异常 (pol_hits={pol_hits}, mov_hits={mov_hits}, 无鼓动者打压跳过={sup_no_leader_skipped})")

    print(f"\n汇总: 失败 {len(FAIL)} 项")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
