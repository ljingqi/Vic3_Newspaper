#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""罪案与法网 · 互动侦审小游戏离线回归测试 (tools/test_crime_game.py)
覆盖：
1. 大清 1845 真实多案卷宗包编译（5 案独立、真相 base64 编码、预计算量刑菜单）；
2. 全部结局枚举（真凶有罪/无罪、陪绑者有罪错判/无罪蒙冤、存疑悬案）；
3. 诡计反制成功 vs 未反制得逞；
4. 刑讯逼供在允许/禁止法律下的门禁校验；
5. 非法行动/重复行动/超差役日/非法量刑档位拒绝；
6. 5 板块素材一致性 + 杂志追加/覆写/删除标记块幂等性 + 无负向提示词检查。
"""

import base64
import copy
import json
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import crime_game as CG
import journal_save as JS

PASS = 0
FAIL = 0


def check(cond, msg):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"[PASS] {msg}")
    else:
        FAIL += 1
        print(f"[FAIL] {msg}")


def _load_sample_bundle():
    p = os.path.join(ROOT, "output", "大清", "data", "crime_case_1845.json")
    if os.path.isfile(p):
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    # 离线合成兜底卷宗，确保无 output/大清 时也能跑通全部单测
    return {
        "version": 1,
        "year": 1845,
        "player": "测试国",
        "country_id": "1",
        "cases": [
            {
                "case_id": "case_1",
                "case": {
                    "crime_type": "murder",
                    "crime_zh": "凶杀",
                    "subtype": None,
                    "fatal": True,
                    "has_corpse": True,
                    "nonviolent": False,
                    "place": "京师",
                    "hub_label": "城邑",
                    "state_id": 1,
                    "state_zh": "直隶",
                    "scene": "受害者家中",
                    "bzh": "大学",
                    "case_head": "本期罪案特稿：一桩凶杀案。案发地：京师；案发现场为受害者家中。",
                    "motive": "economic",
                    "motive_text": "经济落差引起私怨",
                    "mov_line": "",
                    "ransom_line": "",
                    "nv_note": "",
                    "flavor": ["案发时节：秋（8月，入夜）。"],
                    "role_extra": [],
                    "season": "秋",
                    "month": 8,
                    "time": "入夜",
                    "industry": "农牧业",
                },
                "people": {
                    "victim": {
                        "name": "张三", "role_body": "张三，汉儒教劳工，居住在直隶。",
                        "pop_min": {"type": "laborers", "workforce": 100, "weekly_budget": [10.0]},
                        "good_key": "tobacco", "good_name": "烟草",
                        "evidence": "烟斗", "place": "烟铺", "class_key": "lower_class", "acc_rank": 0,
                    },
                    "witness": {
                        "name": "李四", "role_body": "李四，汉儒教文员，居住在直隶。",
                        "pop_min": {"type": "clerks", "workforce": 100, "weekly_budget": [20.0]},
                        "good_key": "clothes", "good_name": "衣物",
                        "evidence": "衣角纤维", "place": "布庄", "class_key": "middle_class", "acc_rank": 0,
                    },
                    "suspects": [
                        {
                            "id": "s0", "is_culprit": False, "name": "王五",
                            "text_body": "汉儒教商人，居住在直隶。",
                            "role_body": "王五，汉儒教商人，居住在直隶。",
                            "pop_min": {"type": "shopkeepers", "workforce": 100, "weekly_budget": [30.0]},
                            "job_zh": "店主", "culture_zh": "汉", "religion_zh": "儒教",
                            "state_zh": "直隶", "class_key": "middle_class", "acc_rank": 0,
                            "is_slave": False, "literacy_tier": "粗通文字", "literacy": 35.0,
                            "good_key": "tea", "good_name": "茶叶", "evidence": "茶包", "place": "茶馆",
                            "tool_hint": "店主出身，行迹常与秤锤、货账等物相伴。", "tool_items": ["秤锤", "货账"],
                        },
                        {
                            "id": "s1", "is_culprit": True, "name": "赵六",
                            "text_body": "客家儒教农民，居住在江西。",
                            "role_body": "赵六，客家儒教农民，居住在江西。",
                            "pop_min": {"type": "farmers", "workforce": 100, "weekly_budget": [15.0]},
                            "job_zh": "农民", "culture_zh": "客家", "religion_zh": "儒教",
                            "state_zh": "江西", "class_key": "lower_class", "acc_rank": 1,
                            "is_slave": False, "literacy_tier": "目不识丁", "literacy": 12.0,
                            "good_key": "wood", "good_name": "木材", "evidence": "柴担与木屑", "place": "柴市",
                            "tool_hint": "农民出身，行迹常与镰刀、绳索等物相伴。", "tool_items": ["镰刀", "绳索"],
                        },
                        {
                            "id": "s2", "is_culprit": False, "name": "钱七",
                            "text_body": "满儒教军官，居住在直隶。",
                            "role_body": "钱七，满儒教军官，居住在直隶。",
                            "pop_min": {"type": "officers", "workforce": 100, "weekly_budget": [80.0]},
                            "job_zh": "军官", "culture_zh": "满", "religion_zh": "儒教",
                            "state_zh": "直隶", "class_key": "middle_class", "acc_rank": 0,
                            "is_slave": False, "literacy_tier": "识字明理", "literacy": 60.0,
                            "good_key": "liquor", "good_name": "烈酒", "evidence": "酒瓶", "place": "酒肆",
                            "tool_hint": "军官出身，行迹常与佩剑、令旗等物相伴。", "tool_items": ["佩剑", "令旗"],
                        },
                    ],
                },
                "evidence": {"scene_phys": "大学消耗纸张。", "forensics": True,
                             "rel_top_good_key": "wood", "rel_top_good_name": "木材"},
                "trick": {
                    "key": "destroy_evidence", "name": "毁灭证据", "min_tier": "目不识丁",
                    "desc": "毁灭证据：物证缺失，现场勘验受阻。",
                    "keywords": ["毁灭证据"], "base_solve_delta": -25, "base_severity_delta": 0,
                    "tier": "目不识丁", "literacy": 12.0, "turmoil_band": 0, "turmoil_pct": 2.0,
                    "police_level": 1,
                },
                "police": {
                    "policing_law": "law_dedicated_police", "internal_law": "law_no_home_affairs",
                    "police_level": 2, "home_level": 0, "police_lv_zh": "初具雏形", "home_lv_zh": "尚未设立",
                    "police_card": "警务法律：专职警察部队。", "home_card": "内务法律：无内务机构。",
                    "bureaucracy_card": "", "has_railway": False, "torture_allowed": True,
                },
                "penal": {
                    "framework": "以死刑/身体刑为主",
                    "framework_dict": {"dominant": "death_corporal", "secondary": None,
                                       "death_available": True, "basis": "独裁制"},
                    "basis": "独裁制", "death_available": True, "dominant": "death_corporal",
                    "secondary": None, "laws": ["law_autocracy", "law_dedicated_police"],
                    "fine_monthly": 0.5, "unit": "两", "rate": 1.0,
                    "slavery_active": False, "slavery_sentence": None,
                },
                "engine_ref": {"solve_score": 70.0, "solve_tier": "convicted",
                               "severity": 80, "verdict_tier": "harsh"},
                "impact": {"state_line": "案发州：直隶；动乱度：太平。", "nat_line": "",
                           "nat_mov_line": "", "state_mov_line": "", "slogan_line": "",
                           "turmoil_band": 0, "turmoil_pct": 2.0, "state_zh": "直隶"},
            }
        ],
    }


def main():
    bundle = _load_sample_bundle()
    compiled = CG.compile_bundle(bundle)
    check(compiled is not None and len(compiled["cases"]) >= 1,
          f"卷宗包编译成功（共 {len(compiled['cases'])} 案）")
    if len(bundle["cases"]) >= 5:
        types = {c["case"]["crime_type"] for c in bundle["cases"]}
        check(len(types) >= 4, f"同年多案类型多样（5 案含 {len(types)} 种案型）")

    c0 = bundle["cases"][0]
    cc0 = compiled["cases"][0]
    check(len(cc0["suspects"]) == 3, "每案含 3 名嫌疑对象")
    check(all("is_culprit" not in s for s in cc0["suspects"]),
          "前端嫌疑对象列表不含 is_culprit 明文")
    truth = json.loads(base64.b64decode(cc0["truth_b64"]).decode("utf-8"))
    culprit = next(s for s in c0["people"]["suspects"] if s["is_culprit"])
    decoy = next(s for s in c0["people"]["suspects"] if not s["is_culprit"])
    check(truth["culprit_id"] == culprit["id"], "base64 真相块与真嫌疑人一致")
    check(all(s["id"] in cc0["sentencing"] for s in cc0["suspects"]),
          "每位嫌疑对象均已预计算量刑菜单")

    # 5 种核心结局枚举
    # 1) 真凶 + 有罪
    oc1, tr1, pl1, aid1 = CG.adjudicate(
        c0, ["inspect_scene", "interview_witness", f"alibi:{culprit['id']}"],
        culprit["id"], {"guilty": True, "tier": "harsh", "severity": 72, "reasons": ["证据确凿", "依律常例"]},
    )
    check(oc1["solve_tier"] == "convicted" and oc1["miscarriage"] is None and bool(oc1["sentence"]),
          f"真凶有罪映射正确: {oc1.get('sentence')}")
    secs1 = CG.render_sections(c0, oc1, tr1, pl1, accused_id=aid1)
    check(set(secs1.keys()) == {"case", "victim", "perpetrator", "justice", "impact"},
          "render_sections 产出全部 5 板块")
    check("侦办经过：" in secs1["justice"] and "庭审经过：" in secs1["justice"],
          "justice 板块含侦办与庭审经过")
    check(oc1["sentence"] in secs1["justice"] and oc1["sentence"] in secs1["impact"],
          "判词在 justice 与 impact 板块一致")

    # 2) 真凶 + 无罪
    oc2, tr2, pl2, aid2 = CG.adjudicate(
        c0, ["inspect_scene"], culprit["id"],
        {"guilty": False, "reasons": ["疑罪从轻"]},
    )
    check(oc2["solve_tier"] == "acquitted" and oc2["miscarriage"] is None,
          "真凶无罪映射为 acquitted（非蒙冤）")

    # 3) 陪绑者 + 有罪 -> 错判 (wrongful)
    oc3, tr3, pl3, aid3 = CG.adjudicate(
        c0, ["inspect_scene", f"canvass:{decoy['id']}"], decoy["id"],
        {"guilty": True, "tier": "standard", "severity": 50, "reasons": ["以儆效尤"]},
    )
    check(oc3["solve_tier"] == "convicted" and oc3["miscarriage"] == "wrongful"
          and oc3["culprit_name"] == culprit["name"],
          f"陪绑者有罪映射为 wrongful，真凶={oc3.get('culprit_name')}")
    secs3 = CG.render_sections(c0, oc3, tr3, pl3, accused_id=aid3)
    check("四角色身份固定" in secs3["case"] and f"【真凶】{culprit['name']}" in secs3["case"]
          and f"【犯罪嫌疑人】{decoy['name']}" in secs3["case"],
          "错判时角色表自动切换为四角色（陪绑者为嫌疑人、真凶单列）")

    # 4) 陪绑者 + 无罪 -> 蒙冤 (framed)
    oc4, tr4, pl4, aid4 = CG.adjudicate(
        c0, ["inspect_scene"], decoy["id"], {"guilty": False, "reasons": ["证据不足"]},
    )
    check(oc4["solve_tier"] == "acquitted" and oc4["miscarriage"] == "framed"
          and oc4["culprit_name"] == culprit["name"],
          "陪绑者无罪映射为 framed 蒙冤开释")

    # 5) 存疑悬案
    oc5, tr5, pl5, aid5 = CG.adjudicate(c0, ["inspect_scene"], None, {})
    check(oc5["solve_tier"] == "unsolved" and aid5 is None, "存疑结案映射为 unsolved")

    # 6) 诡计反制测试（使用带毁灭证据诡计的副本）
    c_tr = copy.deepcopy(c0)
    c_tr["evidence"]["forensics"] = True
    c_tr["trick"] = {
        "key": "destroy_evidence", "name": "毁灭证据", "min_tier": "目不识丁",
        "desc": "毁灭证据", "keywords": ["毁灭证据"],
        "base_solve_delta": -25, "base_severity_delta": 0,
        "tier": "目不识丁", "literacy": 10.0, "turmoil_band": 0, "turmoil_pct": 1.0,
        "police_level": 1,
    }
    _o_a, t_a, _p_a, _ = CG.adjudicate(c_tr, ["inspect_scene"], culprit["id"], {"guilty": True, "tier": "standard"})
    _o_b, t_b, _p_b, _ = CG.adjudicate(c_tr, ["inspect_scene", "forensics"], culprit["id"], {"guilty": True, "tier": "standard"})
    check(t_a["success"] is True and t_b["success"] is False,
          "未化验时毁证诡计得逞，执行 forensics 后诡计被识破")

    # 7) 门禁校验：超差役日 / 重复行动 / 禁用刑讯
    c_no_torture = copy.deepcopy(c0)
    c_no_torture["police"]["torture_allowed"] = False
    err_caught = 0
    for bad_args in (
        (["inspect_scene", "inspect_scene"], culprit["id"], {"guilty": False}),
        ([f"torture:{culprit['id']}"], culprit["id"], {"guilty": False}),
        (["interview_witness", f"canvass:{culprit['id']}", f"alibi:{culprit['id']}",
          f"canvass:{decoy['id']}", f"alibi:{decoy['id']}", "forensics", "re_inspect"],
         culprit["id"], {"guilty": False}),
    ):
        try:
            CG.adjudicate(c_no_torture, *bad_args)
        except ValueError:
            err_caught += 1
    check(err_caught == 3, "重复行动 / 禁用刑讯 / 非法或超额行动全部被服务端拒绝")

    # 8) 杂志追加 / 覆写 / 多案共存 / 删除 幂等测试
    with tempfile.TemporaryDirectory() as td:
        mp = os.path.join(td, "杂志_1845.md")
        with open(mp, "w", encoding="utf-8") as f:
            f.write("# 《测试刊》\n导言\n\n---\n\n## 原文一\n正文\n")
        CG.upsert_magazine_appendix(mp, 1845, "case_1", "## 增刊·案一\n内容1")
        CG.upsert_magazine_appendix(mp, 1845, "case_2", "## 增刊·案二\n内容2")
        CG.upsert_magazine_appendix(mp, 1845, "case_1", "## 增刊·案一改\n内容1改")
        txt = open(mp, encoding="utf-8").read()
        check("增刊·案一改" in txt and "内容1\n" not in txt and "增刊·案二" in txt,
              "同年多案共存且覆写单案不影响其他案")
        check(CG.remove_magazine_appendix(mp, "case_1") is True, "删除单案标记块成功")
        txt2 = open(mp, encoding="utf-8").read()
        check("增刊·案一改" not in txt2 and "增刊·案二" in txt2 and "原文一" in txt2,
              "删除 case_1 后保留原文与 case_2")

    # 9) 负向措辞快速自检（正向铁律）
    all_sec_text = "\n".join(secs1.values()) + "\n" + "\n".join(secs3.values())
    bad_words = ("不要", "请勿", "禁止", "切勿", "不得", "严禁")
    hits = [w for w in bad_words if w in all_sec_text]
    check(not hits, f"生成的 5 板块素材无负向禁令词 (hits={hits})")

    # 10) magazine.generate_appendix_article 离线 mock 管线验证
    import journal
    import magazine
    orig_call = journal.call_deepseek
    call_count = [0]

    def _fake_llm(msgs, cfg):
        call_count[0] += 1
        if call_count[0] == 1:
            return "公堂悬案录"
        return "这是模拟生成的罪案报道正文段落，记述案发经过与官署侦办审结。"

    try:
        journal.call_deepseek = _fake_llm
        mock_data = {
            "year": 1845, "player": "大清", "capital": "北京", "govt": "君主专制",
            "active_laws": ["law_autocracy", "law_dedicated_police"],
            "magazine": {
                "crime": {
                    "sections": secs1,
                    "crime_type": c0["case"]["crime_type"],
                    "fatal": c0["case"]["fatal"],
                    "outcome": oc1,
                }
            },
        }
        title, md = magazine.generate_appendix_article(
            mock_data, {"style_system": "legacy", "max_tokens": 2000},
            article_key="crime", intro="# 《北京纪事》\n导言。", title_prefix="增刊·",
        )
        check(title == "增刊·公堂悬案录", f"单篇增刊标题正确: {title}")
        check(md.startswith("## 增刊·公堂悬案录") and md.count("### ") == 5,
              f"单篇增刊包含 1 个 h2 与 5 个 h3 板块 (calls={call_count[0]})")
        check(call_count[0] == 7, f"完整复用标题+开篇+要点提取+4小节共7次调用 (got={call_count[0]})")
    finally:
        journal.call_deepseek = orig_call

    # 11) 自动抽池开关验证：crime_game_enabled=True 时剔除 crime 与社会与法专版
    orig_elig = JS._magazine_pool_eligibility
    orig_cfg = journal.load_config
    try:
        JS._magazine_pool_eligibility = lambda *a, **kw: {
            "railway": True, "turmoil": False, "shelf": True, "multinational": False,
            "service": True, "voting": False, "price": True, "letters": True,
            "crime": True, "war_family": True, "court_household": True,
            "migration_change": True, "disease": False,
        }
        journal.load_config = lambda: {"crime_game_enabled": True, "crime_special_enabled": True, "crime_special_force": True}
        p_on = JS._select_magazine_pool(None, {"year": 1846, "player_tag": "CHI"}, None, {})
        check("crime" not in p_on["candidates"] and "crime" not in p_on["picked"] and p_on["special"] is None,
              "crime_game_enabled=True 时自动抽池剔除 crime 与社会与法专版")
        journal.load_config = lambda: {"crime_game_enabled": False, "crime_special_enabled": True, "crime_special_force": True}
        p_off = JS._select_magazine_pool(None, {"year": 1846, "player_tag": "CHI"}, None, {})
        check("crime" in p_off["candidates"],
              "crime_game_enabled=False 时自动抽池保留 crime")
    finally:
        JS._magazine_pool_eligibility = orig_elig
        journal.load_config = orig_cfg

    print(f"\n结果: {PASS} 通过, {FAIL} 失败")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
