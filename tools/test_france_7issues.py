#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""法兰西测试集七项优化综合离线回归测试。

覆盖:
  1. Heritage 共享菜池三级查表 (breton→heritage_gallic 等, 零意菜串味)
  2. 全球 100 文化遗产菜品池覆盖与静态审计
  3. 文化语言特质 / 国家官方语言与多板块 (同化/社会/采访/宪法) 接入
  4. 州法令读取 (decree_manager) 与按主题路由 (政令/经济/社会/战事/后方)
  5. 污染治理百分比改定性短语 (小部分/一半/大部分影响已被消除, 零 %)
  6. 杂志首板块指令去「空一行」与 _normalize_section 兜底防线
  7. 角色宗教提取与跨国公司总裁身份锁定 (防随机小族 POP 串台)
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

import constitution  # noqa: E402
import journal  # noqa: E402
import journal_save as js  # noqa: E402
import magazine  # noqa: E402
from tools.audit_life_db import audit_shard  # noqa: E402

PASS = 0
FAIL = []


def check(cond, msg):
    global PASS
    if cond:
        PASS += 1
        print(f"  [OK ] {msg}")
    else:
        FAIL.append(msg)
        print(f"  [FAIL] {msg}")


def test_1_2_heritage_food_pools():
    print("\n== 1 & 2. Heritage 共享菜池与全球 100 遗产池 ==")
    journal._FOOD_JSON_CACHE = None
    journal._CULTURE_TRAITS_JSON_CACHE = None

    ct = journal._load_culture_traits_json()
    check(len(ct.get("cultures") or {}) == 322, f"culture_traits 收录 322 文化")
    check(journal.culture_heritage_key("breton") == "heritage_gallic", "breton -> heritage_gallic")
    check(journal.culture_heritage_key("french") == "heritage_gallic", "french -> heritage_gallic")
    check(journal.culture_heritage_key("occitan") == "heritage_gallic", "occitan -> heritage_gallic")
    check(journal.culture_heritage_key("south_german") == "heritage_germanic", "south_german -> heritage_germanic")
    check(journal.culture_heritage_key("flemish") == "heritage_netherlandish", "flemish -> heritage_netherlandish")

    fh_path = os.path.join(ROOT, "data", "food_heritages.json")
    errs, warns = audit_shard(fh_path)
    check(len(errs) == 0, f"food_heritages.json 静态审计 0 error (got {len(errs)})")
    with open(fh_path, encoding="utf-8") as fp:
        fh = json.load(fp).get("heritages") or {}
    check(len(fh) == 100, f"food_heritages.json 覆盖全部 100 个现实 heritage (got {len(fh)})")

    goods = [
        {"key": k, "name": k, "weight": 0.15}
        for k in ("grain", "meat", "fish", "groceries", "fruit", "tea", "wine", "liquor", "sugar")
    ]
    italian_bad = ("米兰藏红花", "热那亚罗勒", "巴马干酪", "阿尔巴白松露", "威尼斯墨鱼汁", "西西里番茄", "佛罗伦萨炭烤", "维也纳金黄炸小牛排")
    bad_hits = []
    empty_hits = 0
    for ck in ("breton", "south_german", "flemish", "basque", "maghrebi", "berber", "afro_antillean"):
        for sol in (4, 8, 12, 17, 22, 35):
            for month in (1, 4, 7, 10):
                ls = journal._food_flavor_lines(
                    goods, year=1863, religion="catholic",
                    seed_key=f"h7|{ck}|{sol}|{month}", sol=sol,
                    culture_key=ck, region_key="STATE_BRITTANY", month=month,
                )
                food_ln = next((l for l in (ls or []) if l.startswith("- 饭食：")), "")
                if not food_ln:
                    empty_hits += 1
                if any(b in food_ln for b in italian_bad):
                    bad_hits.append((ck, sol, food_ln))
    check(empty_hits == 0, f"7 个法兰西战役其余民系全档无空饭食行 (empty={empty_hits})")
    check(len(bad_hits) == 0, f"7 个民系在温带州零意奥专名串味 (hits={bad_hits[:2]})")


def test_3_language_traits():
    print("\n== 3. 文化语言特质与国家官方语言全板块接入 ==")
    fr_off = journal.official_languages_from_cultures(["french"])
    check([x["zh"] for x in fr_off] == ["法语"], f"法兰西官方语言=法语 (got {fr_off})")

    be_off = journal.official_languages_from_cultures(["flemish", "wallonian"])
    check([x["zh"] for x in be_off] == ["荷兰语", "法语"], f"比利时双官方语言=荷兰语、法语 (got {be_off})")

    ru_off = journal.official_languages_from_cultures(["russian"])
    check([x["zh"] for x in ru_off] == ["俄语"], f"俄国自然语名=俄语而非东斯拉夫语支 (got {ru_off})")

    check(journal.language_relation_text("french", fr_off, show_same=False) == "",
          "同语人群 show_same=False 零冗余")
    check("一致" in journal.language_relation_text("french", fr_off, show_same=True),
          "同语人群 show_same=True 显式说明一致")
    rel_occ = journal.language_relation_text("occitan", fr_off)
    check("奥克语" in rel_occ and "罗曼语族" in rel_occ, f"奥克语同属罗曼语族: {rel_occ}")
    rel_bre = journal.language_relation_text("breton", fr_off)
    check("布列塔尼语" in rel_bre and "凯尔特语族" in rel_bre and "不同语系" in rel_bre,
          f"布列塔尼语分属不同语系: {rel_bre}")
    rel_mag = journal.language_relation_text("maghrebi", fr_off)
    check("阿拉伯语" in rel_mag and "闪语族" in rel_mag, f"马格里布母语阿拉伯语: {rel_mag}")

    # 报纸社会民生板块
    soc_txt = journal.render_society({
        "primary_cultures": ["法兰西"],
        "official_languages": [{"key": "language_francophone", "zh": "法语", "group": "language_group_romance", "group_zh": "罗曼语族"}],
        "pop_cultures": [
            {"key": "french", "name": "法兰西", "pct": 43.8, "count": 438},
            {"key": "occitan", "name": "奥克", "pct": 21.1, "count": 211},
            {"key": "maghrebi", "name": "马格里布", "pct": 5.3, "count": 53},
        ],
    })
    check("- 国家官方语言：法语" in soc_txt, f"render_society 输出官方语言:\n{soc_txt}")
    check("奥克人（母语奥克语，占人口21.1%）" in soc_txt, "render_society 标注奥克语母语")
    check("马格里布人（母语阿拉伯语，占人口5.3%）" in soc_txt, "render_society 标注阿拉伯语母语")
    check("法兰西人（占人口43.8%）" in soc_txt, "主体文化同语不赘述母语")

    # 报纸民生访谈: 非官方语言输出语言行, 同语不输出
    fam_bre = journal.render_family({
        "primary_cultures": ["法兰西"],
        "official_languages": [{"key": "language_francophone", "zh": "法语", "group": "language_group_romance", "group_zh": "罗曼语族"}],
        "family_interview": {
            "region_name": "布列塔尼", "pop_type": "laborers",
            "culture": "布列塔尼", "culture_key": "breton", "religion": "catholic",
        },
    })
    check("- 语言：母语为布列塔尼语" in fam_bre, f"布列塔尼受访者输出语言行")
    fam_fr = journal.render_family({
        "primary_cultures": ["法兰西"],
        "official_languages": [{"key": "language_francophone", "zh": "法语", "group": "language_group_romance", "group_zh": "罗曼语族"}],
        "family_interview": {
            "region_name": "法兰西岛", "pop_type": "laborers",
            "culture": "法兰西", "culture_key": "french", "religion": "catholic",
        },
    })
    check("- 语言：" not in fam_fr, "法兰西同语受访者不输出冗余语言行")

    # 杂志同化板块直出 migration_pkg.assimilation.lines
    asim_txt = magazine._facts_assimilation(
        {"migration_pkg": {"assimilation": {
            "state_ids": [], "culture_key": "breton",
            "lines": [
                "国家官方语言：法语。",
                "- 布列塔尼布列塔尼语天主教劳工人群，母语布列塔尼语，与官方语言分属不同语系，正同化为法兰西人（改习法语）。",
            ],
        }}},
        {"primary_cultures": ["法兰西"]},
    )
    check("国家官方语言：法语" in asim_txt and "布列塔尼语" in asim_txt and "改习法语" in asim_txt,
          f"同化板块带官方语言与改习目标语: {asim_txt}")

    # 宪法悬浮窗载荷
    cp = constitution.build_constitution_payload({
        "year": 1863, "player": "法兰西共和国", "govt": "议会制共和国",
        "govt_law": "law_parliamentary_republic", "dop_law": "law_landed_voting",
        "women_law": "law_no_womens_rights",
        "official_languages": [{"key": "language_francophone", "zh": "法语"}],
        "active_laws": ["law_parliamentary_republic"],
    })
    check(cp.get("official_languages") == ["法语"], f"宪法悬浮窗载荷含官方语言: {cp.get('official_languages')}")


def test_4_state_decrees():
    print("\n== 4. 州法令读取与多板块路由 ==")
    raw_melt = json.dumps({
        "decree_manager": {
            "database": {
                "1": {"owner": 100, "state": 449, "type": "decree_promote_national_values"},
                "2": "none",
                "3": {"owner": 100, "state": 450, "type": "decree_road_maintenance"},
                "4": {"owner": 100, "state": 451, "type": "decree_enlistment_efforts_tsarpoints"},
                "5": {"owner": 100, "state": 452, "type": "decree_encourage_manufacturing_industry"},
                "6": {"owner": 200, "state": 999, "type": "decree_violent_suppression"},
            }
        }
    }).encode("utf-8")

    class _FakeCtx:
        def state_zh(self, sid):
            return {449: "阿尔萨斯-洛林", 450: "法兰西岛", 451: "勃艮第", 452: "罗讷"}.get(sid)

    decs = js._parse_state_decrees(raw_melt, player_cid=100, ctx=_FakeCtx(), loc={
        "decree_enlistment_efforts_tsarpoints": "颁布征兵改革",
    })
    check(len(decs) == 4, f"只读取玩家国 4 条州法令 (got {len(decs)})")
    check(all(d["state_id"] != 999 for d in decs), "排除他国州法令")
    tsar = next(d for d in decs if d["type"] == "decree_enlistment_efforts_tsarpoints")
    check(tsar["name"] == "颁布征兵改革" and tsar["category"] == "military",
          f"_tsarpoints 变体兼容中文名与分类: {tsar}")

    d_all = {"state_decrees": decs, "primary_cultures": ["法兰西"]}
    pol = journal.render_politics(d_all)
    check("各州现行法令" not in pol and "弘扬国家价值" not in pol,
          "render_politics 不再倾倒全局各州现行法令")
    econ = journal.render_econ(d_all)
    check("经济与基建州法令" not in econ and "鼓励制造业" not in econ,
          "render_econ 不再倾倒全局州法令")
    soc = journal.render_society(d_all)
    check("民生与教化州法令" not in soc and "弘扬国家价值" not in soc,
          "render_society 不再倾倒全局州法令")
    war = journal.render_war({
        "state_decrees": decs,
        "last_year_wars": [{"id": 1, "player_involved": True, "participants": [
            {"id": 100, "definition": "FRA", "name": "法兰西", "side": "initiator"}
        ]}],
    })
    check("战时相关州法令" not in war and "颁布征兵改革" not in war,
          "render_war 不再倾倒全局州法令")
    mdec = magazine._facts_decrees({}, d_all)
    check("各州现行法令" not in mdec and "弘扬国家价值" not in mdec,
          "杂志政令与朝局板块不再倾倒全局各州现行法令")
    # 按州精准挂载仍可用: format_state_decrees_line(state_ids={449}) 只出该州法令
    st_only = journal.format_state_decrees_line(d_all, state_ids={449})
    check(st_only and "弘扬国家价值" in st_only and "道路养护" not in st_only,
          f"按 state_ids 仅输出目标州法令: {st_only}")


def test_5_pollution_phrases():
    print("\n== 5. 污染治理去百分比改定性短语 ==")
    check(js._pollution_mitigation_phrase(0) == "", "0% -> 空")
    check(js._pollution_mitigation_phrase(10) == "小部分影响已被消除", "10% -> 小部分")
    check(js._pollution_mitigation_phrase(30) == "小部分影响已被消除", "30% -> 小部分")
    check(js._pollution_mitigation_phrase(40) == "一半影响已被消除", "40% -> 一半")
    check(js._pollution_mitigation_phrase(55) == "一半影响已被消除", "55% -> 一半")
    check(js._pollution_mitigation_phrase(60) == "大部分影响已被消除", "60% -> 大部分")
    check(js._pollution_mitigation_phrase(85) == "大部分影响已被消除", "85% -> 大部分")

    for pct, expect in ((10, "小部分影响已被消除"), (55, "一半影响已被消除"), (85, "大部分影响已被消除")):
        tier = "basic" if pct <= 30 else ("moderate" if pct <= 59 else "strong")
        ln = js._format_pollution_state_line(35.0, {
            "reduction_pct": pct, "reduction_ratio": pct / 100.0,
            "tier": tier, "measures_zh": "现代排水系统与公共医疗保险",
        })
        check(expect in ln and "%" not in ln, f"州情污染行({pct}%)无百分比且含「{expect}」")
        vs = "\n".join(journal._render_vital_stats({
            "incorporation": 1.0, "pollution_pct": 35.0,
            "pollution_effective": 35.0 * (1 - pct / 100.0),
            "pollution_reduction_pct": pct,
            "pollution_mitigation_measures": "现代排水系统与公共医疗保险",
        }))
        check(expect in vs and "%" not in vs, f"民生访谈污染行({pct}%)无百分比且含「{expect}」")


def test_6_magazine_blank_line_fix():
    print("\n== 6. 杂志「空一行」与重复标题修复 ==")
    art = {
        "key": "multinational", "title": "总部在此，工厂在彼",
        "default_title": "总部在此，工厂在彼",
        "sections": [{"key": "hq", "title": "总部与总裁一家", "req": "写总部日常。"}],
    }
    msgs = magazine.build_lead_messages(
        art,
        {"year": 1863, "player": "法兰西共和国", "magazine": {"multinational": {"sections": {"hq": "- 公司名称：DMC"}}}},
        "本期导言",
    )
    user_msg = msgs[1]["content"]
    check("空一行" not in user_msg and "首行写出文章题名" not in user_msg,
          "build_lead_messages 不再含「空一行」或要求首行回显题名")

    s1 = magazine._normalize_section(
        "空一行\n\n《总部与总裁一家》\n\n从第戎车站出来，沿林荫道走上一刻钟。",
        "总部与总裁一家", article_title="总部在此，工厂在彼",
    )
    check(s1 == "### 总部与总裁一家\n\n从第戎车站出来，沿林荫道走上一刻钟。",
          f"清理「空一行」+「《总部与总裁一家》」: {s1!r}")

    s2 = magazine._normalize_section(
        "空一行后直切《总部与总裁一家》正文：\n\n从第戎车站出来。",
        "总部与总裁一家", article_title="总部在此，工厂在彼",
    )
    check(s2 == "### 总部与总裁一家\n\n从第戎车站出来。",
          f"清理「空一行后直切…正文：」: {s2!r}")

    s3 = magazine._normalize_section(
        "### 总部在此，工厂在彼\n\n### 海外的厂矿\n\n从巴黎总号出发的账簿。",
        "海外的厂矿", article_title="总部在此，工厂在彼",
    )
    check(s3 == "### 海外的厂矿\n\n从巴黎总号出发的账簿。",
          f"清理后续板块回显的「### 文章标题」: {s3!r}")


def test_7_ceo_religion_and_identity():
    print("\n== 7. 角色宗教读取与跨国公司总裁身份锁定 ==")
    # 7a. _character_index_scan 读取 religion 与 culture_id
    fake_melt = json.dumps({
        "character_manager": {
            "database": {
                "67109663": {
                    "first_name": "Jean", "last_name": "Dollfus",
                    "culture": 25, "religion": "protestant",
                    "character_roles": ["character_role_executive"],
                    "ideology": "ideology_liberal_leader",
                    "home_region": "STATE_ALSACE_LORRAINE",
                }
            }
        }
    }, separators=(",", ":")).encode("utf-8")
    # 屏蔽外部目录扫描, 复用内置映射
    orig_loc = js._LOC_ALL
    orig_cmap = js._CULTURE_MAP
    try:
        js._LOC_ALL = {"ideology_liberal_leader": "自由派", "STATE_ALSACE_LORRAINE": "阿尔萨斯-洛林"}
        js._CULTURE_MAP = {25: "french", "_zh": {"french": "法兰西"}}
        cidx = js._character_index_scan(fake_melt, [67109663])
        rec = cidx.get(67109663) or {}
        check(rec.get("religion") == "protestant", f"读取到角色 religion=protestant: {rec}")
        check(rec.get("religion_zh") == "新教", f"本地化宗教=新教: {rec}")
        check(rec.get("culture_id") == 25 and rec.get("culture_key") == "french",
              f"读取到角色 culture_id=25/french: {rec}")
    finally:
        js._LOC_ALL = orig_loc
        js._CULTURE_MAP = orig_cmap


def main():
    test_1_2_heritage_food_pools()
    test_3_language_traits()
    test_4_state_decrees()
    test_5_pollution_phrases()
    test_6_magazine_blank_line_fix()
    test_7_ceo_religion_and_identity()
    print(f"\n结果: {PASS} 通过, {len(FAIL)} 失败")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
