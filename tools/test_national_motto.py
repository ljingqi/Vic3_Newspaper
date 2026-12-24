#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""国家格言系统与阅读页渲染单测 (tools/test_national_motto.py)
============================================================
覆盖：
  1. Layer 1 全部历史国别×政体预设及条件守卫（govt_laws / dop_laws / exclude_* /
     require_laws / exclude_laws / religions / flavor / require_no_slavery）；
  2. Layer 2 全治理法 × 全权力分配 × 4 文化圈动态组合矩阵（三词去重、14 语义簇互斥、
     非中华文化圈不漏中华古语、确定性、输入不变性）；
  3. 反矛盾硬过滤（无神论禁信仰、禁止异见或蓄奴禁自由、民族至上/纯一禁博爱大同、
     委员会/无政府禁王权）及残缺/未知 Mod 法律保底；
  4. 槽位 3 执政利益集团 <=0.5 平局决胜稳定性；
  5. 跨年变化检测（compare_mottos / motto_change_note）；
  6. 大南 1836 与 1907 真实 raw/snapshot 一致性与合理性；
  7. htmlview.md_to_html 格言眉条渲染、第 2 行元数据隐藏不回归、非 <p> 隔离、
     _extract_pub_meta 旧期自动回填、CSS/JS 结构完整性。
"""

from __future__ import annotations

import copy
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import htmlview  # noqa: E402
import legal_status  # noqa: E402
import national_motto as nm  # noqa: E402
import style  # noqa: E402

DANAN_DIR = ROOT_DIR / "output" / "大南"

# 仅限中华文化圈使用的古典词汇集合（非中华文化圈动态输出不得包含）
SINIC_ONLY_WORDS = frozenset({
    "天命", "王道", "礼法", "仁政", "敬天", "法祖", "勤民", "宗法",
    "纲纪", "礼教", "怀柔", "经世", "厚生", "社稷", "黎民", "守成",
    "传薪", "宗邦", "家国", "协和", "大同", "君宪",
})


def _assert(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def _word_clusters_index(cfg: dict) -> dict[str, set[str]]:
    idx: dict[str, set[str]] = {}
    for rec in cfg["concepts"].values():
        cl = rec["cluster"]
        for w in rec["words"].values():
            idx.setdefault(w, set()).add(cl)
    return idx


def test_presets_coverage_and_guards() -> None:
    cfg = nm.load_mottos_config()
    presets = cfg["presets"]
    _assert(len(presets) >= 25, f"历史预设条目数不足: {len(presets)}")

    # 覆盖提示词中全部关键国家×政体组合
    cases = [
        ("fra_republic", {"tag": "FRA", "govt_law": "law_parliamentary_republic", "dop_law": "law_universal_suffrage"}, ("自由", "平等", "博爱")),
        ("fra_corporatist", {"tag": "FRA", "govt_law": "law_corporate_state", "dop_law": "law_organic_regulation"}, ("劳动", "家庭", "祖国")),
        ("fra_right_single_party", {"tag": "FRA", "govt_law": "law_presidential_republic", "dop_law": "law_single_party_state", "govt_key": "gov_fascist_state"}, ("劳动", "家庭", "祖国")),
        ("fra_monarchy", {"tag": "FRA", "govt_law": "law_monarchy", "dop_law": "law_wealth_voting"}, ("上帝", "国王", "荣耀")),
        ("fra_council", {"tag": "FRA", "govt_law": "law_council_republic", "dop_law": "law_universal_suffrage"}, ("自由", "平等", "公社")),
        ("pru_monarchy", {"tag": "PRU", "govt_law": "law_monarchy", "dop_law": "law_autocracy"}, ("上帝", "国王", "祖国")),
        ("ger_republic", {"tag": "GER", "govt_law": "law_parliamentary_republic", "dop_law": "law_universal_suffrage"}, ("统一", "法权", "自由")),
        ("ger_empire", {"tag": "GER", "govt_law": "law_monarchy", "dop_law": "law_wealth_voting"}, ("统一", "法权", "荣光")),
        ("ger_empire", {"tag": "NGF", "govt_law": "law_monarchy", "dop_law": "law_wealth_voting"}, ("统一", "法权", "荣光")),
        ("gbr_monarchy", {"tag": "GBR", "govt_law": "law_monarchy", "dop_law": "law_wealth_voting"}, ("上帝", "王权", "法统")),
        ("rus_tsardom_autocracy", {"tag": "RUS", "govt_law": "law_monarchy", "dop_law": "law_autocracy", "religion": "orthodox"}, ("东正", "专制", "民族")),
        ("rus_tsardom_state_religion", {"tag": "RUS", "govt_law": "law_monarchy", "dop_law": "law_landed_voting", "religion": "orthodox", "active_laws": ["law_state_religion"]}, ("东正", "专制", "民族")),
        ("rus_council", {"tag": "RUS", "govt_law": "law_council_republic", "dop_law": "law_single_party_state"}, ("和平", "土地", "面包")),
        ("usa_republic", {"tag": "USA", "govt_law": "law_presidential_republic", "dop_law": "law_universal_suffrage", "active_laws": ["law_slavery_banned"]}, ("自由", "合众", "正义")),
        ("brz_republic", {"tag": "BRZ", "govt_law": "law_presidential_republic", "dop_law": "law_census_voting"}, ("秩序", "进步", "合众")),
        ("chi_monarchy", {"tag": "CHI", "govt_law": "law_monarchy", "dop_law": "law_autocracy"}, ("敬天", "法祖", "勤民")),
        ("chi_monarchy", {"tag": "QNG", "govt_law": "law_monarchy", "dop_law": "law_autocracy"}, ("敬天", "法祖", "勤民")),
        ("chi_republic", {"tag": "CHI", "govt_law": "law_presidential_republic", "dop_law": "law_census_voting"}, ("民族", "民权", "民生")),
        ("jap_bakufu", {"tag": "JAP", "govt_law": "law_monarchy", "dop_law": "law_bakufu"}, ("忠义", "武备", "安民")),
        ("jap_imperial", {"tag": "JAP", "govt_law": "law_monarchy", "dop_law": "law_autocracy"}, ("富国", "强兵", "维新")),
        ("tur_sultanate", {"tag": "TUR", "govt_law": "law_monarchy", "dop_law": "law_autocracy", "religion": "sunni"}, ("信仰", "国家", "正统")),
        ("tur_constitutional", {"tag": "TUR", "govt_law": "law_monarchy", "dop_law": "law_census_voting", "religion": "sunni"}, ("自由", "平等", "正义")),
        ("tur_constitutional", {"tag": "TUR", "govt_law": "law_parliamentary_republic", "dop_law": "law_universal_suffrage", "religion": "sunni"}, ("自由", "平等", "正义")),
        ("pap_theocracy", {"tag": "PAP", "govt_law": "law_theocracy", "dop_law": "law_autocracy", "religion": "catholic"}, ("信仰", "公义", "救赎")),
        ("pol_const_republic", {"tag": "POL", "govt_law": "law_parliamentary_republic", "dop_law": "law_universal_suffrage"}, ("上帝", "荣誉", "祖国")),
        ("aus_monarchy", {"tag": "AUS", "govt_law": "law_monarchy", "dop_law": "law_autocracy"}, ("正统", "法度", "皇权")),
        ("bel_const_republic", {"tag": "BEL", "govt_law": "law_monarchy", "dop_law": "law_wealth_voting"}, ("团结", "力量", "宪政")),
        ("spa_monarchy", {"tag": "SPA", "govt_law": "law_monarchy", "dop_law": "law_landed_voting"}, ("王权", "远征", "荣光")),
        ("spa_republic", {"tag": "SPA", "govt_law": "law_parliamentary_republic", "dop_law": "law_universal_suffrage"}, ("自由", "宪政", "共和")),
        ("ita_monarchy", {"tag": "ITA", "govt_law": "law_monarchy", "dop_law": "law_wealth_voting"}, ("统一", "王权", "复兴")),
        ("ita_republic", {"tag": "ITA", "govt_law": "law_parliamentary_republic", "dop_law": "law_universal_suffrage"}, ("劳动", "共和", "统一")),
        ("mex_republic", {"tag": "MEX", "govt_law": "law_presidential_republic", "dop_law": "law_universal_suffrage"}, ("祖国", "土地", "自由")),
        ("mex_empire", {"tag": "MEX", "govt_law": "law_monarchy", "dop_law": "law_autocracy"}, ("独立", "信仰", "统一")),
        ("eth_monarchy", {"tag": "ETH", "govt_law": "law_monarchy", "dop_law": "law_autocracy"}, ("信仰", "正统", "尊严")),
        ("swi_republic", {"tag": "SWI", "govt_law": "law_parliamentary_republic", "dop_law": "law_universal_suffrage"}, ("团结", "互助", "自主")),
        ("net_monarchy", {"tag": "NET", "govt_law": "law_monarchy", "dop_law": "law_wealth_voting"}, ("坚忍", "法统", "通商")),
        ("kor_monarchy", {"tag": "KOR", "govt_law": "law_monarchy", "dop_law": "law_autocracy"}, ("崇礼", "敬天", "安民")),
        ("per_monarchy", {"tag": "PER", "govt_law": "law_monarchy", "dop_law": "law_autocracy", "religion": "shiite"}, ("正教", "君权", "法度")),
        ("hai_republic", {"tag": "HAI", "govt_law": "law_presidential_republic", "dop_law": "law_universal_suffrage", "active_laws": ["law_slavery_banned"]}, ("团结", "自由", "独立")),
    ]

    covered_ids = set()
    for want_id, payload, want_words in cases:
        res = nm.resolve_motto(payload)
        _assert(res["source"] == "preset", f"{want_id} 应命中 preset, 实际 {res}")
        _assert(res["preset_id"] == want_id, f"期望 preset_id={want_id}, 实际 {res}")
        _assert(res["words"] == want_words, f"{want_id} 词组不符: {res['words']} != {want_words}")
        _assert(res["text"] == " · ".join(want_words), f"{want_id} text 格式不符: {res['text']}")
        _assert(res["prose"] == "、".join(want_words), f"{want_id} prose 格式不符: {res['prose']}")
        covered_ids.add(want_id)

    all_preset_ids = {p["id"] for p in presets}
    missing = all_preset_ids - covered_ids
    _assert(not missing, f"存在未被单测覆盖的预设: {missing}")

    # 守卫负例测试：条件不满足时回退 Layer 2 动态引擎
    # 1. USA 蓄奴未废时不得命中「自由·合众·正义」，且不得出现「自由」
    usa_slave = nm.resolve_motto({
        "tag": "USA",
        "govt_law": "law_presidential_republic",
        "dop_law": "law_universal_suffrage",
        "active_laws": ["law_legacy_slavery"],
    })
    _assert(usa_slave["source"] == "dynamic", f"蓄奴美国应回退动态: {usa_slave}")
    _assert("自由" not in usa_slave["words"], f"蓄奴美国不得含自由: {usa_slave}")

    # 2. FRA 无神论君主制不得命中「上帝·国王·荣耀」
    fra_ath = nm.resolve_motto({
        "tag": "FRA",
        "govt_law": "law_monarchy",
        "dop_law": "law_wealth_voting",
        "active_laws": ["law_state_atheism"],
    })
    _assert(fra_ath["source"] == "dynamic", f"无神论法兰西王国应回退动态: {fra_ath}")
    _assert("上帝" not in fra_ath["words"], f"无神论不得含上帝: {fra_ath}")

    # 3. RUS 改信天主教时不得命中「东正·专制·民族」
    rus_cath = nm.resolve_motto({
        "tag": "RUS",
        "govt_law": "law_monarchy",
        "dop_law": "law_autocracy",
        "religion": "catholic",
    })
    _assert(rus_cath["source"] == "dynamic", f"天主教俄国不应命中东正预设: {rus_cath}")

    # 4. FRA 禁止异见或民族纯一时不得命中「自由·平等·博爱」
    fra_ethno = nm.resolve_motto({
        "tag": "FRA",
        "govt_law": "law_parliamentary_republic",
        "dop_law": "law_universal_suffrage",
        "active_laws": ["law_ethnostate"],
    })
    _assert(fra_ethno["source"] == "dynamic", f"民族纯一法国应回退动态: {fra_ethno}")
    _assert("博爱" not in fra_ethno["words"], f"民族纯一不得含博爱: {fra_ethno}")


def test_dynamic_matrix_all_govts_dops_spheres() -> None:
    cfg = nm.load_mottos_config()
    word_clusters = _word_clusters_index(cfg)

    sphere_probes = {
        "sinic": {"player_tag": "DAI", "religion": "confucian", "primary_cultures": ["京"]},
        "west": {"player_tag": "ARG", "religion": "catholic", "primary_cultures": ["普拉塔"]},
        "islam": {"player_tag": "EGY", "religion": "sunni", "primary_cultures": ["阿拉伯"]},
        "other": {"player_tag": "SIA", "religion": "theravada", "primary_cultures": ["泰"]},
    }

    total_checked = 0
    for sphere, base in sphere_probes.items():
        _assert(style.style_sphere_from_data(base) == sphere, f"探针文化圈不符: {sphere}")
        for gl in style.GOVT_LAWS:
            for dop in style.DOP_LAWS:
                payload = {
                    **base,
                    "govt_law": gl,
                    "dop_law": dop,
                    "active_laws": [gl, dop, "law_interventionism", "law_cultural_exclusion"],
                }
                before = copy.deepcopy(payload)
                res = nm.resolve_motto(payload)
                _assert(payload == before, "resolve_motto 不得修改输入字典")
                _assert(res["source"] == "dynamic" and res["preset_id"] is None, f"动态矩阵应为 dynamic: {res}")

                words = res["words"]
                _assert(isinstance(words, tuple) and len(words) == 3, f"必须输出 3 词元组: {res}")
                _assert(all(isinstance(w, str) and w.strip() for w in words), f"存在空词: {res}")
                _assert(len(set(words)) == 3, f"存在重复词 ({sphere}/{gl}/{dop}): {res}")

                # 14 语义簇互斥校验（检查三词可映射到 3 个不同簇）
                cluster_sets = [word_clusters.get(w, set()) for w in words]
                _assert(all(cluster_sets), f"存在未归簇词: {words}")
                # 回溯确认存在三两互异的簇分配
                distinct_ok = any(
                    len({c1, c2, c3}) == 3
                    for c1 in cluster_sets[0]
                    for c2 in cluster_sets[1]
                    for c3 in cluster_sets[2]
                )
                _assert(distinct_ok, f"语义簇冲突 ({sphere}/{gl}/{dop}): {words} -> {cluster_sets}")

                # 非中华文化圈绝不漏出中华古语
                if sphere != "sinic":
                    leaked = set(words) & SINIC_ONLY_WORDS
                    _assert(not leaked, f"非中华文化圈 ({sphere}/{gl}/{dop}) 漏出中华古语 {leaked}: {words}")

                # 确定性校验
                _assert(nm.resolve_motto(payload) == res, f"同一输入结果不稳定: {payload}")
                total_checked += 1

    _assert(total_checked == len(style.GOVT_LAWS) * len(style.DOP_LAWS) * 4,
            f"矩阵覆盖数异常: {total_checked}")


def test_anti_contradiction_and_fallbacks() -> None:
    cfg = nm.load_mottos_config()
    cluster_words: dict[str, set[str]] = {}
    for rec in cfg["concepts"].values():
        cluster_words.setdefault(rec["cluster"], set()).update(rec["words"].values())

    # 1. law_state_atheism 禁信仰簇
    r_ath = nm.resolve_motto({
        "tag": "ARG",
        "govt_law": "law_theocracy",
        "dop_law": "law_autocracy",
        "religion": "atheist",
        "active_laws": ["law_theocracy", "law_state_atheism", "law_religious_schools"],
    })
    _assert(not (set(r_ath["words"]) & cluster_words["faith"]), f"无神论仍含信仰簇: {r_ath}")

    # 2. law_outlawed_dissent 禁自由簇
    r_od = nm.resolve_motto({
        "tag": "ARG",
        "govt_law": "law_presidential_republic",
        "dop_law": "law_universal_suffrage",
        "active_laws": ["law_presidential_republic", "law_universal_suffrage", "law_outlawed_dissent", "law_slavery_banned", "law_no_migration_controls"],
    })
    _assert(not (set(r_od["words"]) & cluster_words["liberty"]), f"禁止异见仍含自由簇: {r_od}")

    # 3. legal_status.slavery_mode 非空（四类蓄奴法）禁自由簇
    for sl_law in ("law_legacy_slavery", "law_slave_trade", "law_colonial_slavery", "law_debt_slavery"):
        _assert(legal_status.slavery_mode([sl_law]) is not None, f"蓄奴模式应非空: {sl_law}")
        r_sl = nm.resolve_motto({
            "tag": "ARG",
            "govt_law": "law_presidential_republic",
            "dop_law": "law_universal_suffrage",
            "active_laws": ["law_presidential_republic", "law_universal_suffrage", "law_free_speech", "law_guaranteed_liberties", sl_law],
        })
        _assert(not (set(r_sl["words"]) & cluster_words["liberty"]), f"{sl_law} 仍含自由簇: {r_sl}")

    # 4. law_ethnostate / law_national_supremacy 禁博爱大同（fraternity 簇）
    for nat_law in ("law_ethnostate", "law_national_supremacy"):
        r_nat = nm.resolve_motto({
            "tag": "DAI",
            "govt_law": "law_council_republic",
            "dop_law": "law_universal_suffrage",
            "active_laws": ["law_council_republic", nat_law, "law_no_migration_controls", "law_slavery_banned"],
        })
        _assert(not (set(r_nat["words"]) & cluster_words["fraternity"]), f"{nat_law} 仍含博爱簇: {r_nat}")

    # 5. law_council_republic / law_anarchy 禁王权簇
    for anti_mon in (
        {"tag": "DAI", "govt_law": "law_council_republic", "dop_law": "law_autocracy"},
        {"tag": "DAI", "govt_law": "law_monarchy", "dop_law": "law_anarchy"},
    ):
        r_am = nm.resolve_motto(anti_mon)
        _assert(not (set(r_am["words"]) & cluster_words["monarchy"]), f"委员会/无政府仍含王权簇: {r_am}")

    # 6. 四重反矛盾同时生效 + 未知 Mod 法律 + 残缺/空输入全文化圈保底
    for edge in (
        {},
        None,
        {"tag": "ZZZ", "govt_law": "law_mod_custom_regime", "dop_law": "law_mod_custom_dop", "active_laws": ["law_mod_x", "law_state_atheism", "law_outlawed_dissent", "law_ethnostate", "law_anarchy", "law_debt_slavery"]},
        {"religion": "sunni", "active_laws": ["law_state_atheism", "law_outlawed_dissent", "law_national_supremacy", "law_council_republic"]},
        {"primary_cultures": ["京"], "active_laws": ["law_state_atheism", "law_outlawed_dissent", "law_ethnostate", "law_council_republic"]},
    ):
        res = nm.resolve_motto(edge)
        _assert(len(res["words"]) == 3 and len(set(res["words"])) == 3, f"保底三词失败: {edge} -> {res}")


def test_ig_tiebreaker_stability() -> None:
    # 强法律信号（law_ethnostate +2.6）下，更换执政利益集团不得翻转槽位 3 格言
    base = {
        "tag": "ARG",
        "govt_law": "law_presidential_republic",
        "dop_law": "law_census_voting",
        "active_laws": ["law_presidential_republic", "law_census_voting", "law_ethnostate", "law_interventionism"],
    }
    m1 = nm.resolve_motto({**base, "interest_groups": [{"name": "ig_intelligentsia", "in_government": True, "clout_pct": 60}]})
    m2 = nm.resolve_motto({**base, "interest_groups": [{"name": "ig_trade_unions", "in_government": True, "clout_pct": 60}]})
    _assert(m1["words"] == m2["words"], f"强法律信号下内阁改组不应翻转格言: {m1} vs {m2}")

    # 无槽位 3 法律信号时，执政利益集团可作为 <=0.5 决胜信号生效
    neutral = {
        "tag": "ARG",
        "govt_law": "law_presidential_republic",
        "dop_law": "law_wealth_voting",
        "active_laws": ["law_presidential_republic", "law_wealth_voting", "law_dedicated_police"],
    }
    ig_mil = nm.resolve_motto({**neutral, "interest_groups": [{"name": "ig_armed_forces", "in_government": True, "clout_pct": 50}]})
    ig_ind = nm.resolve_motto({**neutral, "interest_groups": [{"name": "ig_industrialists", "in_government": True, "clout_pct": 50}]})
    _assert(ig_mil["words"][2] != ig_ind["words"][2], f"无槽位 3 法律时执政集团应可平局决胜: {ig_mil} vs {ig_ind}")


def test_change_detection() -> None:
    _assert(nm.format_motto(("自由", "平等", "博爱")) == "自由 · 平等 · 博爱", "format_motto 默认分隔符异常")
    _assert(nm.format_motto(("自由", "平等", "博爱"), "、") == "自由、平等、博爱", "format_motto 正文分隔符异常")
    _assert(nm.compare_mottos("自由 · 平等 · 博爱", "自由 · 平等 · 博爱") == "", "同格言应返回空串")
    _assert(
        nm.compare_mottos("上帝 · 国王 · 荣耀", "自由 · 平等 · 博爱")
        == "由「上帝 · 国王 · 荣耀」改为「自由 · 平等 · 博爱」",
        "compare_mottos 输出格式异常",
    )

    y1847 = {"year": 1847, "tag": "FRA", "govt_law": "law_monarchy", "dop_law": "law_wealth_voting"}
    y1848 = {"year": 1848, "tag": "FRA", "govt_law": "law_presidential_republic", "dop_law": "law_universal_suffrage"}
    _assert(
        nm.motto_change_note(y1848, [y1847])
        == "由「上帝 · 国王 · 荣耀」改为「自由 · 平等 · 博爱」",
        "跨年变动文案异常",
    )
    # 含当年条目在内时应自动忽略当年，对比最近的前一年
    _assert(
        nm.motto_change_note(y1848, [y1847, y1848])
        == "由「上帝 · 国王 · 荣耀」改为「自由 · 平等 · 博爱」",
        "history 含当年时应与前一年比对",
    )
    # 无变化返回空串
    y1849 = {**y1848, "year": 1849}
    _assert(nm.motto_change_note(y1849, [y1847, y1848]) == "", "无变化应返回空串")
    # history 中已有 national_motto 字段时直接复用
    _assert(
        nm.motto_change_note(y1848, [{"year": 1847, "national_motto": "上帝 · 国王 · 荣耀"}])
        == "由「上帝 · 国王 · 荣耀」改为「自由 · 平等 · 博爱」",
        "读取已存 national_motto 异常",
    )
    _assert(nm.motto_change_note(y1848, []) == "", "空 history 应返回空串")


def test_danan_real_snapshots() -> None:
    if not DANAN_DIR.is_dir():
        return
    data_dir = DANAN_DIR / "data"
    raw_1836 = json.loads((data_dir / "raw_1836.json").read_text(encoding="utf-8"))
    snap_1836 = json.loads((data_dir / "snapshot_1836.json").read_text(encoding="utf-8"))
    raw_1907 = json.loads((data_dir / "raw_1907.json").read_text(encoding="utf-8"))
    snap_1907 = json.loads((data_dir / "snapshot_1907.json").read_text(encoding="utf-8"))

    m_r36 = nm.resolve_motto(raw_1836)
    m_s36 = nm.resolve_motto(snap_1836)
    _assert(m_r36 == m_s36, f"大南 1836 raw 与 snapshot 结果不一致: {m_r36} vs {m_s36}")
    _assert(m_r36["source"] == "dynamic", f"大南 1836 应走动态引擎: {m_r36}")
    _assert("自由" not in m_r36["words"], f"大南 1836 债务奴隶制下不得含自由: {m_r36}")

    m_r07 = nm.resolve_motto(raw_1907)
    m_s07 = nm.resolve_motto(snap_1907)
    _assert(m_r07 == m_s07, f"大南 1907 raw 与 snapshot 结果不一致: {m_r07} vs {m_s07}")
    _assert(m_r07["source"] == "dynamic", f"大南 1907 应走动态引擎: {m_r07}")
    _assert(m_r07["words"] != m_r36["words"], f"大南 1836 与 1907 政体巨变格言应有显著变化: {m_r36} vs {m_r07}")
    _assert("天命" not in m_r07["words"] and "王权" not in m_r07["words"], f"1907 委员会共和国不得含王权: {m_r07}")
    _assert("敬天" not in m_r07["words"] and "信仰" not in m_r07["words"], f"1907 国家无神论不得含信仰: {m_r07}")

    note = nm.motto_change_note(raw_1907, [raw_1836])
    _assert(note == f"由「{m_r36['text']}」改为「{m_r07['text']}」", f"大南跨期变动文案异常: {note}")


def test_htmlview_motto_rendering_and_backfill() -> None:
    # 1. 紧邻第 2 行（无空行）与隔空行两种写法，均须隐藏第 2 行并输出 .masthead-motto div
    md_adjacent = (
        "<!-- 数据来源: 维多利亚3 报纸Mod | 报告日期: 1848.6.15 -->\n\n"
        "# 《巴黎共和日报》\n"
        "国名：法兰西共和国｜都城：巴黎｜年份：1848\n"
        "国家格言：自由 · 平等 · 博爱\n\n"
        "---\n\n"
        "## 今日要闻\n\n"
        "巴黎议会通过新法案。\n"
    )
    out_adj = htmlview.md_to_html(md_adjacent, is_newspaper=True)
    _assert("国名：法兰西共和国" not in out_adj, f"第 2 行元数据未隐藏: {out_adj}")
    _assert("国家格言" not in out_adj, f"不应保留「国家格言：」字样: {out_adj}")
    expected_div = (
        '<div class="masthead-motto"><span class="motto-words">'
        '自由<span class="motto-sep">·</span>平等<span class="motto-sep">·</span>博爱'
        '</span></div>'
    )
    _assert(expected_div in out_adj, f"格言眉条 HTML 不符: {out_adj}")
    _assert("<p>自由" not in out_adj, f"格言不得落入 <p>: {out_adj}")

    # 2. 杂志含格言行：卷首语段落紧随格言 div，确保格言是 div 而非 <p>
    md_mag = (
        "<!-- 数据来源: 维多利亚3 报纸Mod 杂志版 | 报告日期: 1848.6.15 -->\n\n"
        "# 《巴黎纪事》\n"
        "国名：法兰西共和国｜都城：巴黎｜年份：1848\n\n"
        "国家格言: 自由 · 平等 · 博爱\n\n"
        "这是卷首语第一段。\n\n"
        "---\n\n"
        "## 专题报道\n\n"
        "正文内容。\n"
    )
    out_mag = htmlview.md_to_html(md_mag, is_newspaper=False)
    _assert("国名：法兰西共和国" not in out_mag, f"杂志第 2 行元数据未隐藏: {out_mag}")
    _assert(expected_div in out_mag, f"杂志格言眉条缺失: {out_mag}")
    _assert("<p>这是卷首语第一段。</p>" in out_mag, f"杂志卷首语段落受损: {out_mag}")
    _assert(
        out_mag.index('<h1 class="masthead">') < out_mag.index(expected_div) < out_mag.index("<p>这是卷首语第一段。</p>"),
        f"杂志 DOM 顺序异常: {out_mag}",
    )

    # 3. _extract_pub_meta 存量旧期自动回填
    if DANAN_DIR.is_dir():
        raw_cache: dict = {}
        np_1836 = (DANAN_DIR / "报纸" / "报纸_1836.md").read_text(encoding="utf-8")
        pub_36 = htmlview._extract_pub_meta("报纸", 1836, np_1836, str(DANAN_DIR), raw_cache)
        _assert(pub_36 is not None and pub_36.get("motto") == "天命 · 礼法 · 安民",
                f"1836 存量报纸格言回填异常: {pub_36}")

        mag_1907 = (DANAN_DIR / "杂志" / "杂志_1907.md").read_text(encoding="utf-8")
        pub_07 = htmlview._extract_pub_meta("杂志", 1907, mag_1907, str(DANAN_DIR), raw_cache)
        _assert(pub_07 is not None and pub_07.get("motto") == "劳动 · 民生 · 大同",
                f"1907 存量杂志格言回填异常: {pub_07}")

    # 4. 缺失 raw_<year>.json 时安全降级为空串
    with tempfile.TemporaryDirectory() as tmp:
        pub_empty = htmlview._extract_pub_meta(
            "报纸", 1899, "<!-- 报告日期: 1899.5.1 -->\n# 《某报》\n国名：某国｜都城：某城｜年份：1899",
            tmp, {},
        )
        _assert(pub_empty is not None and pub_empty.get("motto") == "",
                f"缺 raw 时应安全降级为空串: {pub_empty}")

    # 5. CSS 与 JS 结构检查 + Node 语法校验（若系统有 node）
    tpl = htmlview.TEMPLATE
    for token in (
        ".view-newspaper .masthead-motto",
        ".view-magazine .masthead-motto",
        ".masthead-motto .motto-sep",
        "body.theme-dark .view-newspaper .masthead-motto",
        "body.theme-dark .view-magazine .masthead-motto",
        "function buildMottoHtml",
        'const bannerAnchor = mottoEl || mh;',
    ):
        _assert(token in tpl, f"htmlview.TEMPLATE 缺少必要片段: {token}")

    # 抽取主 <script> 用 node --check 验证 JS 语法（如 node 可用）
    scripts = re.findall(r"<script>([\s\S]*?)</script>", tpl)
    _assert(bool(scripts), "未找到内嵌 <script>")
    js_body = scripts[-1]
    for ph in ("__ARTICLES__", "__CHARTS__", "__MAPS__", "__CONSTITUTIONS__", "__MOVIE_STUDIO__", "__ANTHOLOGY__"):
        js_body = js_body.replace(ph, "{}")
    try:
        proc = subprocess.run(
            ["node", "--check", "-"],
            input=js_body,
            text=True,
            encoding="utf-8",
            capture_output=True,
            timeout=10,
        )
        _assert(proc.returncode == 0, f"htmlview 内嵌 JS 语法错误:\n{proc.stderr}")
    except FileNotFoundError:
        pass


def test_journal_and_prompt_engine_wave2() -> None:
    import journal
    import prompt_engine

    # 构造 1847 君主制 -> 1848 共和制 法兰西历史样本（覆盖预设 + 跨年格言更易）
    d_1847 = {
        "year": 1847,
        "date": "1847.6.15",
        "player": "法兰西",
        "player_tag": "FRA",
        "tag": "FRA",
        "capital": "巴黎",
        "govt": "君主立宪国",
        "govt_key": "gov_fra_constitutional_monarchy_orleanist",
        "govt_law": "law_monarchy",
        "dop_law": "law_wealth_voting",
        "religion": "catholic",
        "primary_cultures": ["法兰西"],
        "active_laws": ["law_monarchy", "law_wealth_voting", "law_freedom_of_conscience"],
        "currency": "法郎",
        "gdp": 50000000,
        "pop": 35000000,
        "sol": 11.2,
        "literacy": "52.0%",
    }
    d_1848 = {
        **d_1847,
        "year": 1848,
        "date": "1848.6.15",
        "govt": "议会共和国",
        "govt_key": "gov_parliamentary_democracy",
        "govt_law": "law_parliamentary_republic",
        "dop_law": "law_universal_suffrage",
        "active_laws": [
            "law_parliamentary_republic",
            "law_universal_suffrage",
            "law_total_separation",
            "law_slavery_banned",
        ],
    }

    # 1. _normalize_masthead 严格保持 2 行契约；_format_masthead_with_motto 附格言且与第 2 行空一行
    mh2 = journal._normalize_masthead("# 《巴黎共和日报》\n法兰西｜巴黎｜1848", d_1848)
    _assert(len(mh2.splitlines()) == 2, f"_normalize_masthead 必须严格输出 2 行: {mh2!r}")
    _assert("国家格言" not in mh2, f"_normalize_masthead 不得写入格言: {mh2!r}")

    mh_full = journal._format_masthead_with_motto(mh2, d_1848)
    _assert(
        mh_full == f"{mh2}\n\n国家格言：自由 · 平等 · 博爱",
        f"_format_masthead_with_motto 格式不符: {mh_full!r}",
    )
    _assert(
        journal._format_masthead_with_motto(mh_full, d_1848) == mh_full,
        "_format_masthead_with_motto 必须幂等",
    )
    # 与 htmlview.md_to_html 联调：隐藏第 2 行，输出 .masthead-motto div
    html_mh = htmlview.md_to_html(mh_full + "\n\n---\n\n## 头版\n\n正文。", is_newspaper=True)
    _assert("国名：" not in html_mh, f"报头第 2 行未隐藏: {html_mh}")
    _assert(
        '<div class="masthead-motto"><span class="motto-words">'
        '自由<span class="motto-sep">·</span>平等<span class="motto-sep">·</span>博爱'
        '</span></div>' in html_mh,
        f"报头格言眉条未正确渲染: {html_mh}",
    )

    # 2. _is_section_meta_echo_line & _normalize_section_text 剔除独立格言回显，保留正文内叙述
    for echo in (
        "国家格言：自由 · 平等 · 博爱",
        "**国家格言：自由 · 平等 · 博爱**",
        "**国家格言**：自由 · 平等 · 博爱",
        "【国家格言】自由 · 平等 · 博爱",
    ):
        _assert(journal._is_section_meta_echo_line(echo), f"应识别格言回显行: {echo!r}")
    _assert(
        not journal._is_section_meta_echo_line("本年政制更迭，国家格言改为「自由、平等、博爱」。"),
        "正文句内提及国家格言不得误判为回显",
    )
    normed = journal._normalize_section_text(
        "## 政界动态\n\n国家格言：自由 · 平等 · 博爱\n\n议会改选后，国家格言改为「自由、平等、博爱」。",
        "政界动态",
        data=d_1848,
    )
    _assert("国家格言：自由" not in normed, f"独立格言回显未被剔除: {normed!r}")
    _assert("议会改选后，国家格言改为" in normed, f"正文内格言叙述被误删: {normed!r}")

    # 3. build_masthead_messages 轻参考【国家格言】，同时保持两行输出要求
    st_fra = style.resolve_newspaper_style(d_1848)
    mh_msgs = journal.build_masthead_messages(d_1848, st_fra)
    _assert("【国家格言】自由 · 平等 · 博爱" in mh_msgs[1]["content"],
            f"build_masthead_messages 缺少国家格言轻参考: {mh_msgs[1]['content']}")
    _assert("直接输出两行 Markdown 报头" in mh_msgs[0]["content"],
            "build_masthead_messages system 不得破坏两行输出契约")

    # 4. 板块事实分级注入：仅 headline / comment / politics / society 4 板块注入，其余 9 板块不注入
    for sec_key in ("headline", "comment", "politics", "society"):
        f_txt = journal.render_section_facts(sec_key, d_1848, history=[d_1847], style=st_fra)
        _assert("- 国家格言：自由 · 平等 · 博爱" in f_txt, f"{sec_key} 缺少国家格言注入: {f_txt}")
        if sec_key in ("headline", "comment", "politics"):
            _assert(
                "- 国家格言更易：随政制变迁，由「上帝 · 国王 · 荣耀」改为「自由 · 平等 · 博爱」" in f_txt,
                f"{sec_key} 跨年变动时缺少更易行: {f_txt}",
            )
            f_same = journal.render_section_facts(sec_key, d_1848, history=[{**d_1848, "year": 1847}], style=st_fra)
            _assert("国家格言更易" not in f_same, f"{sec_key} 无变动时不得出现更易行: {f_same}")

    # 9 个非注入板块（使用真实大南 1907 数据覆盖所有板块实料路径）
    probe_9 = (
        json.loads((DANAN_DIR / "data" / "raw_1907.json").read_text(encoding="utf-8"))
        if DANAN_DIR.is_dir() else d_1848
    )
    st_9 = style.resolve_newspaper_style(probe_9)
    for sec_key in ("war", "diplo", "econ", "stock", "epidemic", "family", "peer", "unemployed", "ads"):
        f_other = journal.render_section_facts(sec_key, probe_9, history=[], style=st_9)
        _assert("国家格言" not in f_other, f"非目标板块 {sec_key} 不得注入国家格言: {f_other[:300]}")

    # 5. prompt_engine: has_motto_change 信号与 politics / comment 条件引导
    f_pol_chg = journal.render_section_facts("politics", d_1848, history=[d_1847], style=st_fra)
    f_pol_same = journal.render_section_facts("politics", d_1848, history=[{**d_1848, "year": 1847}], style=st_fra)
    sig_chg = prompt_engine.extract_newspaper_signals("politics", d_1848, st_fra, f_pol_chg)
    sig_same = prompt_engine.extract_newspaper_signals("politics", d_1848, st_fra, f_pol_same)
    _assert(sig_chg["has_motto_change"] is True, "变动事实应触发 has_motto_change=True")
    _assert(sig_same["has_motto_change"] is False, "无变动事实应为 has_motto_change=False")

    brief_pol_chg = prompt_engine.compose_newspaper_brief("politics", sig_chg, st_fra)["brief"]
    brief_pol_same = prompt_engine.compose_newspaper_brief("politics", sig_same, st_fra)["brief"]
    _assert("国家格言" in brief_pol_chg, f"politics 变动时应注入正向引导: {brief_pol_chg}")
    _assert("国家格言" not in brief_pol_same, f"politics 无变动时应零输出: {brief_pol_same}")

    f_cmt_chg = journal.render_section_facts("comment", d_1848, history=[d_1847], style=st_fra)
    sig_cmt_chg = prompt_engine.extract_newspaper_signals("comment", d_1848, st_fra, f_cmt_chg)
    sig_cmt_same = prompt_engine.extract_newspaper_signals("comment", d_1848, st_fra, "普通概览")
    brief_cmt_chg = prompt_engine.compose_newspaper_brief("comment", sig_cmt_chg, st_fra)["brief"]
    brief_cmt_same = prompt_engine.compose_newspaper_brief("comment", sig_cmt_same, st_fra)["brief"]
    _assert("国家格言" in brief_cmt_chg, f"comment 变动时应注入正向引导: {brief_cmt_chg}")
    _assert("国家格言" not in brief_cmt_same, f"comment 无变动时应零输出: {brief_cmt_same}")

    # headline / society 即使 has_motto_change=True 也不触发该句
    sig_hl_chg = prompt_engine.extract_newspaper_signals("headline", d_1848, st_fra, f_pol_chg)
    brief_hl_chg = prompt_engine.compose_newspaper_brief("headline", sig_hl_chg, st_fra)["brief"]
    _assert("国家格言" not in brief_hl_chg, f"headline 不应注入格言更易引导句: {brief_hl_chg}")

    # 6. constitution_payload 挂载 national_motto
    cp = journal.constitution_payload(d_1848)
    _assert(cp.get("national_motto") == "自由 · 平等 · 博爱", f"constitution_payload 缺失 national_motto: {cp.get('national_motto')!r}")


def test_magazine_wave2() -> None:
    import magazine

    d = (
        json.loads((DANAN_DIR / "data" / "raw_1907.json").read_text(encoding="utf-8"))
        if DANAN_DIR.is_dir()
        else {
            "year": 1848,
            "date": "1848.6.15",
            "player": "法兰西",
            "player_tag": "FRA",
            "capital": "巴黎",
            "govt": "议会共和国",
            "govt_law": "law_parliamentary_republic",
            "dop_law": "law_universal_suffrage",
            "religion": "catholic",
            "active_laws": ["law_parliamentary_republic", "law_universal_suffrage", "law_slavery_banned"],
            "magazine": {},
        }
    )
    want_motto = nm.resolve_motto(d)["text"]

    # 1. _inject_magazine_masthead_motto 在 2 行刊头后、正文前确定性插入空行+格言行，且幂等
    raw_intro = (
        "# 《顺化纪事》\n"
        "国名：大南共和国｜都城：顺化｜年份：1907\n\n"
        "卷首语第一段。\n\n"
        "卷首语第二段。"
    )
    injected = magazine._inject_magazine_masthead_motto(raw_intro, d)
    expected_intro = (
        "# 《顺化纪事》\n"
        "国名：大南共和国｜都城：顺化｜年份：1907\n\n"
        f"国家格言：{want_motto}\n\n"
        "卷首语第一段。\n\n"
        "卷首语第二段。"
    )
    _assert(injected == expected_intro, f"杂志刊头插格言不符:\n{injected!r}\n!=\n{expected_intro!r}")
    _assert(
        magazine._inject_magazine_masthead_motto(injected, d) == injected,
        "_inject_magazine_masthead_motto 必须幂等",
    )

    # 与 _assemble + htmlview.md_to_html 联调
    dummy_art = {"key": "price", "default_title": "米价观察", "sections": [{"key": "s1", "title": "一"}]}
    assembled = magazine._assemble(raw_intro, {"price": "### 一\n\n正文。"}, {}, d, articles=[dummy_art])
    html_mag = htmlview.md_to_html(assembled, is_newspaper=False)
    _assert("国名：大南共和国" not in html_mag, f"杂志第 2 行元数据未隐藏: {html_mag}")
    _assert('<div class="masthead-motto"><span class="motto-words">' in html_mag, f"杂志格言眉条缺失: {html_mag}")
    _assert("<p>卷首语第一段。</p>" in html_mag, f"杂志卷首语段落受损: {html_mag}")

    # 2. build_intro_messages 含 - 国家格言：...
    intro_msgs = magazine.build_intro_messages(d)
    _assert(f"- 国家格言：{want_motto}" in intro_msgs[1]["content"],
            f"build_intro_messages 缺少国家格言行: {intro_msgs[1]['content'][:400]}")

    # 3. 仅 court_household / voting / turmoil 3 篇特稿在 build_lead_messages 中注入，其余不注入
    clean_intro = "# 《顺化纪事》\n国名：大南共和国｜都城：顺化｜年份：1907\n\n卷首语。"

    def _get_mag_art(ak: str):
        if ak in magazine.POOL:
            return {"key": ak, **magazine.POOL[ak]}
        return next((a for a in magazine.ARTICLES if a["key"] == ak), None)

    for ak in ("court_household", "voting", "turmoil"):
        art = _get_mag_art(ak)
        _assert(art is not None, f"未找到特稿定义: {ak}")
        lead_msgs = magazine.build_lead_messages(art, d, clean_intro)
        _assert(f"- 国家格言：{want_motto}" in lead_msgs[1]["content"],
                f"特稿 {ak} 应注入国家格言: {lead_msgs[1]['content'][:400]}")

    for ak in ("price", "railway", "shelf", "multinational", "service", "disease", "war_family", "migration_change"):
        art = _get_mag_art(ak)
        if art is None:
            continue
        lead_msgs = magazine.build_lead_messages(art, d, clean_intro)
        _assert("国家格言" not in lead_msgs[1]["content"],
                f"非目标特稿 {ak} 不得注入国家格言: {lead_msgs[1]['content'][:400]}")


def main() -> int:
    tests = [
        ("历史国别×政体预设与条件守卫", test_presets_coverage_and_guards),
        ("动态三槽位全治理法×权力分配×4文化圈矩阵", test_dynamic_matrix_all_govts_dops_spheres),
        ("反矛盾硬过滤与残缺输入保底", test_anti_contradiction_and_fallbacks),
        ("执政利益集团 <=0.5 平局决胜稳定性", test_ig_tiebreaker_stability),
        ("格言格式化与跨年变化检测", test_change_detection),
        ("大南 1836/1907 真实快照验证", test_danan_real_snapshots),
        ("htmlview 格言眉条渲染与旧期自动回填", test_htmlview_motto_rendering_and_backfill),
        ("Wave 2b 报纸接入 + 提示词信号与宪法面板", test_journal_and_prompt_engine_wave2),
        ("Wave 2b 杂志接入与特稿分级注入", test_magazine_wave2),
    ]
    for name, fn in tests:
        fn()
        print(f"[PASS] {name}")
    print(f"\nALL {len(tests)} TEST GROUPS PASSED.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
