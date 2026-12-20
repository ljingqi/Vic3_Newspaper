#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""正式国名后缀离线单测 (不调 API)。

覆盖:
  1. 法团国家/法西斯国家等 9 个法团政体键 → 共和国;
  2. 社会君主制按统治者头衔定级 (公国/王国/帝国/苏丹国/汗国…), 含法西斯化变体;
  3. 社会君主制变体键沿用文化基型政体名 (土邦/伊儿汗国/苏南国/邦联);
  4. 449 个政体键全部归类 (无「未归类」漏网), 白名单政体不拼后缀;
  5. 他国正式全称对照表只收录能补出后缀的国家, 且只列本期材料出现过的国家。

用法: python tools/test_govt_polity.py
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import journal as J  # noqa: E402
import journal_save as S  # noqa: E402

FAIL = []


def check(cond, msg):
    if not cond:
        FAIL.append(msg)
        print(f"  FAIL  {msg}")
    return cond


def test_corporate_states():
    print("[2] 法团国家 → 共和国")
    keys = [k for k in S._load_ruler_titles()
            if k in _gov_keys_of("06_corporate_states.txt")]
    check(len(keys) == 9, f"法团政体键 {len(keys)} 个, 期望 9")
    for k in keys:
        zh = S.gov_to_name(k)
        if zh == "多瑙联邦":
            continue  # 联邦政体名本身即正式国名, 不叠「共和国」
        got = J.full_country_name("意大利", zh, "law_corporate_state", k)
        check(got == "意大利共和国", f"{k} ({zh}) → {got!r}, 期望 意大利共和国")
    got = J.full_country_name("意大利", S.gov_to_name("gov_fascist_corporate_state"),
                              "law_corporate_state", "gov_fascist_corporate_state")
    check(got == "意大利共和国", f"法西斯法团国家 → {got!r}")


def _gov_keys_of(fname):
    import re
    path = os.path.join(S.GOVERNMENT_TYPES_DIR, fname)
    with open(path, encoding="utf-8", errors="replace") as fp:
        txt = fp.read()
    return {m.group(1) for m in re.finditer(r"\b(gov_[a-z0-9_]+)\s*=\s*\{", txt)}


def test_social_monarchy():
    print("[3] 社会君主制按头衔定级")
    cases = [
        ("gov_social_monarchy_duchy", "公国"),
        ("gov_social_monarchy_kingdom", "王国"),
        ("gov_social_monarchy_empire", "帝国"),
        ("gov_social_monarchy_grand_duchy", "大公国"),
        ("gov_social_monarchy_sultanate", "苏丹国"),
        ("gov_social_monarchy_khanate", "汗国"),
        ("gov_social_monarchy_caliphate", "哈里发国"),
        ("gov_social_monarchy_maharaja", "摩诃罗阇国"),
        ("gov_social_monarchy_shogunate", "幕府"),
        ("gov_social_monarchy_kingdom_fascist", "王国"),
        ("gov_social_monarchy_sultanate_fascist", "苏丹国"),
    ]
    for key, want in cases:
        got = J.full_country_name("测试", S.gov_to_name(key), None, key)
        check(got == "测试" + want,
              f"{key} → {got!r}, 期望 测试{want}")


def test_social_monarchy_base():
    print("[4] 社会君主制变体沿用文化基型政体名")
    cases = [
        ("gov_social_monarchy_princely_state_khanate", "土邦"),
        ("gov_social_monarchy_princely_state_sultan_fascist", "土邦"),
        ("gov_social_monarchy_ilkhanate", "伊儿汗国"),
        ("gov_social_monarchy_sunanate", "苏南国"),
        ("gov_social_monarchy_confederation_of_the_rhine", "邦联"),
        ("gov_social_monarchy_balinese_monarchy", "王国"),
    ]
    for key, want in cases:
        got = J.full_country_name("测试", S.gov_to_name(key), None, key)
        check(got == "测试" + want,
              f"{key} → {got!r}, 期望 测试{want}")


def _effective_zh(key):
    """社会君主制变体按文化基型政体名归类, 其余键取自身政体名。"""
    base = J._social_monarchy_base(key)
    return J._gov_facts(base or key)[0]


def test_all_gov_keys_classified():
    print("[5] 449 个政体键全部归类")
    titles = S._load_ruler_titles()
    check(len(titles) >= 449, f"政体键 {len(titles)} 个, 期望 ≥449")
    # 军事独裁政府的后缀取决于现行政体法, 单独由 [1] 覆盖
    law_dependent = {"军事独裁政府"}
    unclassified = []
    for key in titles:
        zh = _effective_zh(key)
        if not zh:
            unclassified.append(f"{key}(无中文名)")
            continue
        suffix = J._suffix_by_key(key)
        if suffix is None and zh not in J._POLITY_NO_SUFFIX \
                and zh not in J._POLITY_NO_RANK and zh not in law_dependent:
            unclassified.append(f"{key}({zh})")
    check(not unclassified,
          f"未归类政体键 {len(unclassified)} 个: {unclassified[:8]}")
    # 无等级信息的政体名清单必须与游戏数据一致 (新增政体时此断言会提示)
    no_rank = {_effective_zh(k) for k in titles
               if J._suffix_by_key(k) is None
               and _effective_zh(k) not in J._POLITY_NO_SUFFIX
               and _effective_zh(k) not in law_dependent}
    check(no_rank == set(J._POLITY_NO_RANK),
          f"无等级政体名 {sorted(no_rank)} 与清单 {sorted(J._POLITY_NO_RANK)} 不一致")
    # 归类结果必须落在已知国体后缀集合内
    known = set(J._POLITY_TAILS) | set(J._POLITY_TAIL_STD.values()) | {"共和国"}
    for key in titles:
        suffix = J._suffix_by_key(key)
        if suffix:
            check(suffix in known, f"{key} 后缀 {suffix!r} 不在国体后缀表内")


def test_foreign_names():
    print("[6] 他国正式全称对照")
    snap = {
        "country_names": {"1": "普鲁士", "2": "法兰西", "3": "英王陛下政府"},
        "country_govts": {"1": "gov_absolute_kingdom",
                          "2": "gov_french_3rd_republic_presidential",
                          "3": "gov_hm_gov"},
    }
    table = S._country_full_names(snap)
    check(table.get("普鲁士") == "普鲁士王国", f"普鲁士 → {table.get('普鲁士')!r}")
    check(table.get("法兰西") == "法兰西第三共和国", f"法兰西 → {table.get('法兰西')!r}")
    check("英王陛下政府" not in table, "白名单政体不应入表")
    line = J.foreign_full_names_line({"country_full_names": table},
                                     "普鲁士与法兰西缔约")
    check("普鲁士=普鲁士王国" in line and "法兰西=法兰西第三共和国" in line,
          f"对照行 {line!r}")
    check(J.foreign_full_names_line({"country_full_names": table}, "无相关国家") == "",
          "材料未涉他国时应返回空串")


def test_revolt_country_names():
    print("[7] 革命/内战政权可计算国名组合与防叠拼后缀")
    loc = {
        "PRU": "普鲁士", "PRU_ADJ": "普鲁士",
        "ALT": "阿尔托斯", "ALT_ADJ": "阿尔托斯",
        "TUR": "奥斯曼帝国", "TUR_ADJ": "奥斯曼",
        "BHT": "印度", "BHT_ADJ": "印度",
        "PAK": "巴基斯坦", "PAK_ADJ": "巴基斯坦",
        "generic_revolt_liberal": "$generic_revolt_intelligentsia$",
        "generic_revolt_intelligentsia": "$ADJECTIVE$自由主义者起义",
        "generic_revolt_1": "革命$NAME$",
    }
    tag_names = {"PRU": "普鲁士", "ALT": "阿尔托斯", "TUR": "奥斯曼帝国"}

    # 1. 嵌套 $KEY$ 本地化展开不丢母国名
    raw_dyn = S._resolve_country_dyn_name("PRU", "generic_revolt_liberal", loc)
    check(raw_dyn == "普鲁士自由主义者起义", f"嵌套展开异常: {raw_dyn!r}")
    raw_dyn1 = S._resolve_country_dyn_name("PRU", "generic_revolt_1", loc)
    check(raw_dyn1 == "革命普鲁士", f"$NAME$ 展开异常: {raw_dyn1!r}")

    # 2. 派系 × 政体可计算组合
    cases = [
        ("PRU", "generic_revolt_liberal", "gov_constitutional_kingdom", "普鲁士临时政府"),
        ("ALT", "generic_revolt_liberal", "gov_presidential_democracy", "阿尔托斯临时政府"),
        ("PRU", "generic_revolt_communist", "gov_council_republic", "普鲁士人民公社"),
        ("PRU", "generic_revolt_communist", "gov_presidential_democracy", "普鲁士工农临时政府"),
        ("PRU", "generic_revolt_military", "gov_military_dictatorship", "普鲁士临时军政府"),
        ("PRU", "generic_revolt_royalist", "gov_absolute_kingdom", "普鲁士保皇临时政府"),
        ("PRU", "generic_revolt_peasant", "gov_parliamentary_republic", "普鲁士农民临时政府"),
        ("PRU", "generic_revolt_anarchist", "gov_council_republic", "普鲁士自由公社"),
        ("TUR", "generic_revolt_liberal", "gov_constitutional_empire", "奥斯曼临时政府"),
        ("PRU", "generic_revolt_religious", "gov_theocracy", "普鲁士神权临时政府"),
        ("PRU", "generic_revolt_meiji_restorationist_satcho", "gov_absolute_kingdom", "萨长同盟"),
        ("PRU", None, "gov_constitutional_kingdom", "普鲁士临时政府"),
    ]
    for tag, dk, gk, want in cases:
        got = S._compose_revolt_country_name(tag, dk, gk, loc, tag_names=tag_names)
        check(got == want, f"({tag}, {dk}, {gk}) → {got!r}, 期望 {want!r}")
        full = J.full_country_name(got, S.gov_to_name(gk), None, gk)
        check(full == got, f"full_country_name({got!r}) 叠拼后缀 → {full!r}")

    # 3. 完整表 45 个键全部可渲染且不含残余占位符
    for dk in S._REVOLT_POLITY_TEMPLATES:
        for gk in ("gov_constitutional_kingdom", "gov_council_republic",
                   "gov_military_dictatorship", "gov_theocracy"):
            got = S._compose_revolt_country_name("PRU", dk, gk, loc, tag_names=tag_names)
            check(got and "{" not in got and "$" not in got,
                  f"模板异常: ({dk}, {gk}) → {got!r}")
            full = J.full_country_name(got, S.gov_to_name(gk), None, gk)
            check(full == got, f"革命名被叠拼后缀: {got!r} → {full!r}")

    # 4. 即使兜底出现「自由主义者起义」也不再变成「自由主义者起义王国」
    check(J.full_country_name("自由主义者起义", "立宪君主国", "law_monarchy",
                              "gov_constitutional_kingdom") == "自由主义者起义",
          "起义后缀兜底防叠拼失败")


def main():
    test_corporate_states()
    test_social_monarchy()
    test_social_monarchy_base()
    test_all_gov_keys_classified()
    test_foreign_names()
    test_revolt_country_names()
    print()
    if FAIL:
        print(f"共 {len(FAIL)} 项失败")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
