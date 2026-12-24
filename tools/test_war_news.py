#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""战争新闻回归自检 (1.15 拉锯战口径)。

用法: python tools/test_war_news.py
覆盖:
- 战争支持 0-100% 行 (_war_support_lines): 主战方/危险区间/旧档 <=0
- 拉锯/僵局判定 (parse_wars): 双方主帅支持均跌破 25% 且战事逾半年
- 战争目的 executed 标注与互求吞并合并 (war_goal_lines)
- parse_war_goals 保留 active/executed, 剔除 discarded
- 杂志两个战争板块均接入支持行 (静态守卫)

不读存档、不调 API, 秒级。
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

import journal
import journal_save as js

PASS = 0
FAIL = 0


def check(name, got, want):
    global PASS, FAIL
    ok = got == want
    PASS += ok
    FAIL += not ok
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: got={got!r}" + ("" if ok else f" want={want!r}"))


def _part(name, ws, primary=True, definition="TST"):
    return {"name": name, "definition": definition, "war_support": ws, "primary": primary}


def _war_blob(wars):
    return json.dumps({"war_manager": {"database": wars}}, ensure_ascii=False,
                      separators=(",", ":")).encode("utf-8")


def _dp(side_pairs):
    return {
        "initiator": side_pairs[0][0],
        "target": side_pairs[1][0],
        "country_records": [{"country": c, "side": s} for c, s in side_pairs],
    }


def main():
    # ---- 版本判定 ----
    check("1.15 存档判定", journal._save_version_at_least({"game_version": "1.15.0E2"}, 1, 15), True)
    check("1.14 存档判定", journal._save_version_at_least({"game_version": "1.14.0"}, 1, 15), False)
    check("无版本字段按旧档", journal._save_version_at_least({}, 1, 15), False)

    # ---- 1.15 支持率行 ----
    check("危险区间 17%",
          journal._war_support_lines({"participants": [_part("俄罗斯", 17.4)]}, True),
          ["俄罗斯战争支持约17%，厌战已入危险区间"])
    check("厌战渐长 45%",
          journal._war_support_lines({"participants": [_part("俄罗斯", 45.4)]}, True),
          ["俄罗斯战争支持约45%，厌战情绪渐长"])
    check("主战意志 81%",
          journal._war_support_lines({"participants": [_part("俄罗斯", 80.7)]}, True),
          ["俄罗斯战争支持约81%，主战意志尚坚"])
    check("中性 60%",
          journal._war_support_lines({"participants": [_part("俄罗斯", 60.0)]}, True),
          ["俄罗斯战争支持约60%"])
    check("非主战方高支持不刷屏",
          journal._war_support_lines({"participants": [_part("附庸国", 100.0, primary=False)]}, True),
          [])
    check("非主战方低支持仍报",
          journal._war_support_lines({"participants": [_part("附庸国", 20.0, primary=False)]}, True),
          ["附庸国战争支持约20%，厌战已入危险区间"])

    # ---- 旧档口径 (支持 <= 0 才算厌战) ----
    check("旧档 0 触发厌战",
          journal._war_support_lines({"participants": [_part("俄罗斯", 0)]}, False),
          ["俄罗斯国民当前十分厌战"])
    check("旧档 45 不误报",
          journal._war_support_lines({"participants": [_part("俄罗斯", 45)]}, False),
          [])

    # ---- 拉锯/僵局文案 ----
    check("僵局观察行",
          journal._war_support_lines(
              {"participants": [], "stalemate_watch": True, "ended": False}, True),
          ["双方主帅战争支持均已跌破四分之一，战局呈拉锯僵持；"
           "若低谷再持续半年，战事将以僵局收场，各自控制的战争目的被强制执行"])
    check("迁延拉锯行",
          journal._war_support_lines(
              {"participants": [], "attrition": True, "ended": False}, True),
          ["战事已逾半年，双方主帅战争支持均低于半数，战线呈拉锯之势"])
    check("已结束不写拉锯",
          journal._war_support_lines(
              {"participants": [], "attrition": True, "stalemate_watch": True, "ended": True}, True),
          [])

    # ---- 月份数 ----
    check("1836.7→1837.1 六个月", js._months_between("1836.7.1", "1837.1.1"), 6)
    check("整一年", js._months_between("1836.1.1", "1837.1.1"), 12)
    check("坏日期返回 None", js._months_between(None, "1837.1.1"), None)

    # ---- 双方主帅支持 ----
    parts = [
        {"id": 1, "war_support": 17.4},
        {"id": 2, "war_support": 45.4},
        {"id": 3, "war_support": 90.0},
    ]
    check("主帅支持映射", js._war_leader_support(parts, 1, 2),
          {"initiator": 17.4, "target": 45.4})

    # ---- parse_wars: 僵局/迁延判定 ----
    orig_names = js.build_country_id_names
    js.build_country_id_names = lambda data, index=None, **kw: {1: "俄罗斯", 2: "奥斯曼"}
    try:
        wars = {
            "1": {
                "war_participants": [
                    {"country": 1, "war_support": 17.4},
                    {"country": 2, "war_support": 45.4},
                ],
                "start_date": "1836.7.1",
                "diplomatic_play": 10,
            },
            "2": {
                "war_participants": [
                    {"country": 1, "war_support": 20.0},
                    {"country": 2, "war_support": 17.4},
                ],
                "start_date": "1836.6.1",
                "diplomatic_play": 11,
            },
            "3": {
                "war_participants": [
                    {"country": 1, "war_support": 10.0},
                    {"country": 2, "war_support": 12.0},
                ],
                "start_date": "1836.11.1",
                "diplomatic_play": 12,
            },
        }
        dp_index = {
            10: _dp([(1, "initiator"), (2, "target")]),
            11: _dp([(1, "initiator"), (2, "target")]),
            12: _dp([(1, "initiator"), (2, "target")]),
        }
        parsed = js.parse_wars(
            _war_blob(wars), {}, player_id=None,
            index={1: {"definition": "RUS"}, 2: {"definition": "TUR"}},
            gp_ids={1}, dp_index=dp_index, save_date="1837.1.1")
        by_id = {w["id"]: w for w in parsed}
        check("六个月迁延判 True", by_id["1"]["attrition"], True)
        check("45% 尚未僵局", by_id["1"]["stalemate_watch"], False)
        check("六个月计月", by_id["1"]["war_months"], 6)
        check("双方 <=25% 僵局", by_id["2"]["stalemate_watch"], True)
        check("双方 <=25% 亦迁延", by_id["2"]["attrition"], True)
        check("未逾半年不判僵局", by_id["3"]["stalemate_watch"], False)
        check("未逾半年不判迁延", by_id["3"]["attrition"], False)
    finally:
        js.build_country_id_names = orig_names

    # ---- 战争目的: executed 标注与合并 ----
    executed = {"type": "humiliation", "nl": "羞辱奥斯曼", "status": "executed"}
    check("已实现目的标注", journal.war_goal_lines([executed]), ["羞辱奥斯曼（已实现）"])
    merge = [
        {"type": "annex_country", "holder_zh": "甲", "target_zh": "乙",
         "holder": 1, "target": 2, "status": "executed", "nl": "甲吞并乙"},
        {"type": "annex_country", "holder_zh": "乙", "target_zh": "甲",
         "holder": 2, "target": 1, "status": "executed", "nl": "乙吞并甲"},
    ]
    check("同状态互求吞并合并",
          journal.war_goal_lines(merge), ["甲与乙互求吞并（已实现）"])
    mixed = [dict(merge[0]), dict(merge[1], status="active")]
    check("状态不同不合并",
          journal.war_goal_lines(mixed), ["甲吞并乙（已实现）", "乙吞并甲"])

    # ---- 1.15 统一目标: 州级措辞与同类型合并 ----
    check("统一目标州级措辞",
          js._unification_demand_zh("unification", "奥地利", "韦内廷"),
          "统一韦内廷")
    check("统一领导权回退",
          js._unification_demand_zh("unification_leadership", "奥地利", None, None),
          "奥地利放弃统一领导权之争")
    check("统一领导权带形成名",
          js._unification_demand_zh("unification_leadership", "奥地利", None, "意大利"),
          "奥地利放弃统一意大利的野心")

    uni_single = {"type": "unification", "holder_zh": "教宗国",
                  "target_zh": "奥地利", "state_zh": "韦内廷",
                  "status": "active", "nl": "教宗国要求统一韦内廷"}
    check("统一目标单州一行",
          journal.war_goal_lines([uni_single]), ["教宗国要求统一韦内廷"])

    uni_multi = [
        {"type": "unification", "holder_zh": "教宗国", "target_zh": "奥地利",
         "state_zh": st, "status": "active", "nl": "教宗国要求统一奥地利"}
        for st in ("屈斯滕兰", "伦巴第", "韦内廷", "南蒂罗尔")
    ]
    check("同目标多州合并一行",
          journal.war_goal_lines(uni_multi),
          ["教宗国要求统一奥地利（屈斯滕兰、伦巴第、韦内廷、南蒂罗尔）"])

    two_sicily = [
        {"type": "unification", "holder_zh": "教宗国", "target_zh": "两西西里",
         "state_zh": st, "status": "executed", "nl": "教宗国要求统一两西西里"}
        for st in ("卡拉布里亚", "西西里")
    ]
    check("不同目标不合并且标注已实现",
          journal.war_goal_lines(two_sicily + uni_multi[:1]),
          ["教宗国要求统一两西西里（卡拉布里亚、西西里）（已实现）",
           "教宗国要求统一屈斯滕兰"])

    # ---- 42 类「要求」措辞: 逐型断言 (旧实现只覆盖 13 型, 其余拼「类型名+国名」) ----
    loc = js._load_loc_all()
    types = sorted(k[len("war_goal_"):-len("_type_name")] for k in loc
                   if k.startswith("war_goal_") and k.endswith("_type_name"))
    check("游戏内战争目标型数", len(types), 42)
    kw = dict(target_zh="奥地利", other_zh="普鲁士", holder_zh="教宗国",
              state_zh="韦内廷", region_zh="西欧", cd_zh="克罗地亚",
              form_zh="意大利", target_adj="奥地利",
              type_zh=None, article_zh=None, article_nl=None)
    want_demand = {
        "annex_country": "吞并奥地利",
        "ban_slavery": "废除奥地利的奴隶制",
        "break_enforced_treaties": "废除奥地利的强制条约",
        "colonization_rights": "索取奥地利的殖民权",
        "conquer_state": "征服奥地利的韦内廷",
        "contain_threat": "削减奥地利的多余领土",
        "demand_no_strait_closure": "使奥地利的海峡保持开放",
        "demand_no_tolls": "使奥地利废除通行费",
        "demand_strait_access": "取得奥地利控制的海峡通行权",
        "demand_toll_exemption": "取得奥地利的通行费豁免",
        "enforce_treaty_article": "在奥地利强制执行条约",
        "force_nationalization": "国有化教宗国在奥地利的所有建筑",
        "force_recognition": "使奥地利认可教宗国",
        "foreign_investment_rights": "取得对奥地利的外国投资权",
        "humiliation": "羞辱奥地利",
        "increase_autonomy": "自奥地利取得更多自治权",
        "independence": "自普鲁士独立",
        "join_power_bloc": "使奥地利加入教宗国的国家集团",
        "leave_power_bloc": "使奥地利退出国家集团",
        "liberate_subject": "从普鲁士解放附属国奥地利",
        "liberate_country": "从奥地利解放克罗地亚",
        "make_chartered_company": "将奥地利变为特许公司",
        "make_crown_land": "将奥地利变为王冠领地",
        "make_dominion": "使奥地利成为自治领",
        "make_personal_union": "与奥地利建立共主邦联",
        "make_protectorate": "将奥地利建立为受保护国",
        "make_tributary": "使奥地利成为朝贡国",
        "open_market": "开放奥地利的市场",
        "reduce_autonomy": "削减奥地利的自治权",
        "regime_change": "奥地利发生政权更迭",
        "release_as_subject": "奥地利释放克罗地亚为附属国",
        "restore_union": "恢复与奥地利的共主邦联",
        "return_state": "归还奥地利的韦内廷",
        "revoke_all_claims": "放弃对奥地利的所有宣称",
        "revoke_claim": "放弃对韦内廷的宣称",
        "revolution": "镇压奥地利的革命",
        "secession": "粉碎奥地利的分离运动",
        "take_treaty_port": "夺取韦内廷的条约港",
        "transfer_subject": "普鲁士转让属国奥地利",
        "unification": "统一韦内廷",
        "unification_leadership": "奥地利放弃统一意大利的野心",
        "war_reparations": "向奥地利索取战争赔款",
    }
    check("措辞表覆盖全部型", sorted(want_demand), types)
    for typ in types:
        got = js._war_goal_demand_zh(typ, **kw)
        check(f"措辞 {typ}", got, want_demand.get(typ))
        if "$" in got:
            check(f"措辞 {typ} 无未解析引用", got, got.replace("$", ""))
    check("形容词代入 (奥斯曼)",
          js._war_goal_demand_zh("break_enforced_treaties", target_zh="奥斯曼帝国",
                                 target_adj="奥斯曼"),
          "废除奥斯曼的强制条约")
    check("形容词缺失回退国名",
          js._war_goal_demand_zh("break_enforced_treaties", target_zh="奥斯曼帝国"),
          "废除奥斯曼帝国的强制条约")

    # ---- parse_war_goals: active/executed 保留, discarded 剔除 ----
    orig_loc = js._load_loc_all
    orig_state_zh = js._state_zh
    js._load_loc_all = lambda: {}
    js._state_zh = lambda data, sid: "韦内廷" if sid == 10 else None
    try:
        goals_raw = {
            "1": {"type": "humiliation", "holder": 1, "target": {"country": 2},
                  "status": "executed"},
            "2": {"type": "humiliation", "holder": 1, "target": {"country": 2},
                  "status": "discarded"},
            "3": {"type": "humiliation", "holder": 1, "target": {"country": 2},
                  "status": "active"},
        }
        blob = json.dumps({"war_goal_manager": {"database": goals_raw}},
                          ensure_ascii=False).encode("utf-8")
        goals = js.parse_war_goals(
            blob, zh={1: "俄罗斯", 2: "奥斯曼"}, gp_ids=set(),
            dp_index={}, tag_names={})
        check("executed+active 两条", len(goals), 2)
        check("executed 在列", sorted(g["status"] for g in goals), ["active", "executed"])

        # 1.15 统一目标: nl 精确到州
        uni_raw = {"4": {"type": "unification", "holder": 1,
                         "target": {"country": 2, "state": 10},
                         "status": "active"}}
        blob = json.dumps({"war_goal_manager": {"database": uni_raw}},
                          ensure_ascii=False).encode("utf-8")
        goals = js.parse_war_goals(
            blob, zh={1: "教宗国", 2: "奥地利"}, gp_ids=set(),
            dp_index={}, tag_names={})
        check("统一目标 nl 到州", goals[0]["nl"], "教宗国要求统一韦内廷")
        check("统一目标保留州名", goals[0]["state_zh"], "韦内廷")

        # 统一领导权: 无形成名时回退领导权之争
        lead_raw = {"5": {"type": "unification_leadership", "holder": 1,
                          "target": {"country": 2}, "status": "active"}}
        blob = json.dumps({"war_goal_manager": {"database": lead_raw}},
                          ensure_ascii=False).encode("utf-8")
        goals = js.parse_war_goals(
            blob, zh={1: "教宗国", 2: "奥地利"}, gp_ids=set(),
            dp_index={}, tag_names={})
        check("统一领导权措辞", goals[0]["nl"],
              "教宗国要求奥地利放弃统一领导权之争")
    finally:
        js._load_loc_all = orig_loc
        js._state_zh = orig_state_zh

    # ---- parse_war_goals: 走真实本地化表 (形容词/类型名引用/被释放国) ----
    js._state_zh = lambda data, sid: "韦内廷" if sid == 10 else None
    try:
        index = {1: {"definition": "PAP"}, 2: {"definition": "AUS"},
                 3: {"definition": "PRU"}}
        zh = {1: "教宗国", 2: "奥地利", 3: "普鲁士"}
        tag_names = {"CRO": "克罗地亚"}

        raw = {
            # 1877 年报纸原句「普鲁士方面，要求废除强制条约奥地利」的目标
            "1": {"type": "break_enforced_treaties", "holder": 3,
                  "target": {"country": 2}, "status": "active"},
            # 天国释放克罗地亚为属国 (旧实现写成「解放奥地利」)
            "2": {"type": "release_as_subject", "holder": 1,
                  "target": {"country": 2, "country_definition": "CRO"},
                  "status": "active"},
            "3": {"type": "revoke_claim", "holder": 1,
                  "target": {"country": 2, "state": 10}, "status": "active"},
            "4": {"type": "leave_power_bloc", "holder": 1,
                  "target": {"country": 2}, "status": "active"},
        }
        blob = json.dumps({"war_goal_manager": {"database": raw}},
                          ensure_ascii=False).encode("utf-8")
        goals = {g["type"]: g for g in js.parse_war_goals(
            blob, zh=zh, gp_ids=set(), dp_index={}, tag_names=tag_names,
            index=index)}
        check("废除强制条约用形容词", goals["break_enforced_treaties"]["nl"],
              "普鲁士要求废除奥地利的强制条约")
        check("释放属国点名被释放国", goals["release_as_subject"]["nl"],
              "教宗国要求奥地利释放克罗地亚为附属国")
        check("释放属国保留被释放国名",
              goals["release_as_subject"]["liberated_zh"], "克罗地亚")
        check("放弃宣称带州名", goals["revoke_claim"]["nl"],
              "教宗国要求放弃对韦内廷的宣称")
        check("类型名引用已解析", goals["leave_power_bloc"]["type_zh"], "退出国家集团")
        check("nl 无未解析引用",
              [t for t, g in goals.items() if "$" in g["nl"]], [])
    finally:
        js._state_zh = orig_state_zh

    # ---- 放弃宣称/夺取条约港按州合并 (region 是战略大区, 不参与) ----
    revoke_multi = [
        {"type": "revoke_claim", "holder_zh": "教宗国", "target_zh": "奥地利",
         "state_zh": st, "region_zh": "西欧", "status": "active",
         "nl": "教宗国要求放弃对奥地利的宣称"}
        for st in ("莱茵兰", "北莱茵")
    ]
    check("放弃宣称按州合并", journal.war_goal_lines(revoke_multi),
          ["教宗国要求放弃对莱茵兰、北莱茵的宣称"])
    port_multi = [
        {"type": "take_treaty_port", "holder_zh": "教宗国", "target_zh": "奥地利",
         "state_zh": st, "status": "active", "nl": "教宗国要求夺取奥地利的条约港"}
        for st in ("广州", "厦门")
    ]
    check("夺取条约港按州合并", journal.war_goal_lines(port_multi),
          ["教宗国要求夺取广州、厦门的条约港"])
    revoke_region_only = [{"type": "revoke_claim", "holder_zh": "教宗国",
                           "target_zh": "奥地利", "region_zh": "西欧",
                           "status": "active", "nl": "教宗国要求放弃对奥地利的宣称"}]
    check("放弃宣称无州名回退首条",
          journal.war_goal_lines(revoke_region_only),
          ["教宗国要求放弃对奥地利的宣称"])

    # ---- 行数上限放宽: 1877 年普鲁士一场战争 8 条目的须全列 ----
    eight = [{"type": t, "holder_zh": "普鲁士", "target_zh": "奥地利",
              "holder": 3, "target": 2, "status": "active",
              "nl": f"普鲁士要求{t}奥地利"}
             for t in ("humiliation", "war_reparations", "open_market",
                       "reduce_autonomy", "revoke_all_claims", "ban_slavery",
                       "contain_threat", "annex_country")]
    check("八条目的全部列出", len(journal.war_goal_lines(eight)), 8)
    check("limit=None 不截断", len(journal.war_goal_lines(eight, limit=None)), 8)

    # ---- 杂志两个战争板块接入支持行 (静态守卫) ----
    with open(os.path.join(ROOT, "magazine.py"), encoding="utf-8") as f:
        mag_src = f.read()
    check("杂志支持行至少两处", mag_src.count("_war_support_lines("), 2)

    # ---- 已结束战争: 跨年回溯 war_goals + 实质胜负判定 (索科托1884防误报白和) ----
    ended_w = {
        "id": "50331674",
        "start_date": "1882.2.3",
        "peace_date": None,
        "ended": True,
        "player_involved": True,
        "dp_initiator": 479,
        "dp_target": 5,
        "participants": [
            {"id": 479, "definition": "SOK", "name": "索科托", "side": "initiator", "primary": True},
            {"id": 5, "definition": "FRA", "name": "法兰西共和国", "side": "target", "primary": True},
        ],
    }
    prev_hist = [{
        "year": 1883,
        "subjects": [
            {"name": "阿尔及利亚", "type": "protectorate", "country_id": 16777925},
            {"name": "索科托属西非", "type": "colony", "country_id": 16777836},
        ],
        "states": [{"id": 701, "name": "索科托属廷巴克图"}],
        "war_goals": [
            {"war": 50331674, "holder": 479, "holder_zh": "索科托", "target": 5, "target_zh": "法兰西共和国",
             "other": 5, "type": "release_as_subject", "liberated_zh": "阿尔及利亚",
             "status": "executed", "nl": "索科托要求法兰西共和国释放阿尔及利亚为附属国"},
            {"war": 50331674, "holder": 479, "holder_zh": "索科托", "target": 16777836, "target_zh": "索科托属西非",
             "other": 5, "type": "transfer_subject",
             "status": "executed", "nl": "索科托要求法兰西共和国转让属国索科托属西非"},
            {"war": 50331674, "holder": 5, "holder_zh": "法兰西共和国", "target": 16777925, "target_zh": "阿尔及利亚",
             "other": 16777925, "type": "annex_country",
             "status": "active", "nl": "法兰西共和国要求吞并阿尔及利亚"},
            {"war": 50331674, "holder": 5, "holder_zh": "法兰西共和国", "target": 479, "target_zh": "索科托",
             "other": 479, "state": 701, "state_zh": "索科托属廷巴克图", "type": "return_state",
             "status": "active", "nl": "法兰西共和国要求归还索科托的索科托属廷巴克图"},
        ],
    }]
    cur_data = {
        "year": 1884, "player": "索科托", "player_country_id": 479, "player_tag": "SOK",
        "currency": "英镑", "wars": [], "war_goals": [],
        "last_year_wars": [ended_w], "prev_year_wars": [ended_w],
        "subjects": prev_hist[0]["subjects"],
        "states": prev_hist[0]["states"],
    }
    rec_wgs = journal._resolve_war_goals_for_war(ended_w, cur_data, prev_hist)
    check("停战年从 history 回溯 war_goals", len(rec_wgs), 4)
    oc = journal._infer_ended_war_outcome(ended_w, rec_wgs, cur_data, prev_hist)
    check("已实现两项目标判发起方实质获胜", oc["winner_side"], "initiator")
    war_txt = journal.render_war(cur_data, history=prev_hist)
    check("render_war 补出战争目的与已实现标注", "阿尔及利亚为附属国（已实现）" in war_txt, True)
    check("render_war 全目标完胜直写大获全胜", "索科托大获全胜，既定战争目的悉数实现" in war_txt, True)
    check("render_war 单方完胜不写停火结案与实质", "停火结案" not in war_txt and "实质" not in war_txt, True)
    ov_txt = journal.render_overview(cur_data, history=prev_hist)
    check("render_overview 头版同步大获全胜", "索科托大获全胜，既定战争目的悉数实现" in ov_txt, True)

    # 部分目标达成单方获胜 (如 2 项中达成 1 项、对方落空) → 直写「获胜」而非「大获全胜」或「停火结案」
    partial_hist = [{
        "year": 1883,
        "subjects": [{"country_id": 100, "name": "占巴塞"}],
        "states": [{"id": 701, "name": "中圻"}],
        "war_goals": [
            {"war": 50331674, "holder": 479, "holder_zh": "大南", "target": 5, "target_zh": "暹罗",
             "other": 100, "liberated_zh": "占巴塞", "type": "transfer_subject",
             "status": "executed", "nl": "大南要求暹罗转让属国占巴塞"},
            {"war": 50331674, "holder": 479, "holder_zh": "大南", "target": 5, "target_zh": "暹罗",
             "type": "humiliation", "status": "active", "nl": "大南要求羞辱暹罗"},
            {"war": 50331674, "holder": 5, "holder_zh": "暹罗", "target": 479, "target_zh": "大南",
             "type": "humiliation", "status": "active", "nl": "暹罗要求羞辱大南"},
        ],
    }]
    partial_w = dict(ended_w, participants=[
        {"id": 479, "definition": "DAI", "name": "大南", "side": "initiator", "primary": True},
        {"id": 5, "definition": "SIA", "name": "暹罗", "side": "target", "primary": True},
    ])
    partial_cur = dict(cur_data, player="大南", player_tag="DAI",
                       last_year_wars=[partial_w], prev_year_wars=[partial_w],
                       subjects=partial_hist[0]["subjects"], states=partial_hist[0]["states"])
    p_oc = journal._infer_ended_war_outcome(partial_w, partial_hist[0]["war_goals"], partial_cur, partial_hist)
    check("部分目标单方获胜直写获胜", "大南获胜，实现战争目的" in p_oc["summary_long"], True)
    check("部分目标单方获胜不写大获全胜与停火结案",
          "大获全胜" not in p_oc["summary_long"] and "停火结案" not in p_oc["summary_long"], True)

    # 反向对照组: 双方均无已实现且领土属国无变化 → 不误判单方获胜
    no_exec_hist = [{
        "year": 1883, "subjects": [], "states": [{"id": 701, "name": "索科托属廷巴克图"}],
        "war_goals": [
            {"war": 50331674, "holder": 5, "holder_zh": "法兰西共和国", "target": 479, "target_zh": "索科托",
             "other": 479, "state": 701, "state_zh": "索科托属廷巴克图", "type": "return_state",
             "status": "active", "nl": "法兰西共和国要求归还索科托的索科托属廷巴克图"},
        ],
    }]
    oc_wp = journal._infer_ended_war_outcome(ended_w, no_exec_hist[0]["war_goals"],
                                             dict(cur_data, subjects=[]), no_exec_hist)
    check("双方零目标兑现时不误判获胜", oc_wp["winner_side"], "undecided")

    # ---- 灭国战争 (annex_country): 跨年清空 war_goal_manager + 目标国灭亡核验 (祖鲁1837巴苏陀兰) ----
    zulu_w7 = {
        "id": "7", "start_date": "1836.4.22", "peace_date": None,
        "ended": True, "player_involved": True,
        "dp_initiator": 484, "dp_target": 517,
        "participants": [
            {"id": 484, "definition": "ZUL", "name": "祖鲁", "side": "initiator", "primary": True},
            {"id": 517, "definition": "BST", "name": "巴苏陀兰", "side": "target", "primary": True},
        ],
        "carried_war_goals": [
            {"war": 7, "diplomatic_play": 7, "holder": 484, "holder_zh": "祖鲁",
             "target": 517, "target_zh": "巴苏陀兰", "other": 517, "state": 777,
             "state_zh": "巴苏陀兰属祖鲁兰", "type": "annex_country", "status": "active",
             "nl": "祖鲁要求吞并巴苏陀兰"},
            {"war": 7, "diplomatic_play": 7, "holder": 517, "holder_zh": "巴苏陀兰",
             "target": 484, "target_zh": "祖鲁", "other": 484, "state": 776,
             "state_zh": "祖鲁兰", "type": "conquer_state", "status": "active",
             "nl": "巴苏陀兰要求征服祖鲁的祖鲁兰"},
        ],
    }
    zulu_hist_36 = [{
        "year": 1836,
        "country_names": {"484": "祖鲁", "517": "巴苏陀兰", "477": "温堡"},
        "states": [{"id": 776, "name": "祖鲁兰"}],
        "subjects": [],
        "wars": [{"id": "7", "ended": False, "player_involved": True}],
        "war_goals": zulu_w7["carried_war_goals"],
    }]
    zulu_cur_37 = {
        "year": 1837, "player": "祖鲁", "player_country_id": 484, "player_tag": "ZUL",
        "currency": "英镑", "wars": [], "war_goals": [],
        "last_year_wars": [zulu_w7], "prev_year_wars": [zulu_w7],
        "country_names": {"484": "祖鲁", "477": "温堡"},
        "states": [{"id": 776, "name": "祖鲁兰"}, {"id": 780, "name": "外奥兰治"}],
        "subjects": [],
    }
    z_wg7 = journal._resolve_war_goals_for_war(zulu_w7, zulu_cur_37, zulu_hist_36)
    z_oc7 = journal._infer_ended_war_outcome(zulu_w7, z_wg7, zulu_cur_37, zulu_hist_36)
    check("灭国战争目标国消失判发起方获胜", z_oc7["winner_side"], "initiator")
    check("灭国战争记录吞并成果", z_oc7["init_achieved"], ["祖鲁要求吞并巴苏陀兰"])
    z_war_txt = journal.render_war(zulu_cur_37, history=zulu_hist_36)
    check("灭国战争目的行补标已实现", "祖鲁要求吞并巴苏陀兰（已实现）" in z_war_txt, True)
    check("灭国战争不误报停战结案未兑现", "未见兑现记录" not in z_war_txt, True)
    check("灭国战争不写停火结案", "停火结案" not in z_war_txt, True)
    check("灭国战争结局直写祖鲁大获全胜", "祖鲁大获全胜，既定战争目的悉数实现" in z_war_txt, True)
    z_ov_txt = journal.render_overview(zulu_cur_37, history=zulu_hist_36)
    check("灭国战争头版同步吞并大获全胜",
          "祖鲁要求吞并巴苏陀兰" in z_ov_txt and "祖鲁大获全胜" in z_ov_txt, True)

    # 灭国战白和对照: 巴苏陀兰仍在 country_names 中存活 → 仍判 undecided
    zulu_cur_37_alive = dict(zulu_cur_37, country_names={"484": "祖鲁", "517": "巴苏陀兰", "477": "温堡"})
    z_oc7_alive = journal._infer_ended_war_outcome(zulu_w7, z_wg7, zulu_cur_37_alive, zulu_hist_36)
    check("灭国战目标国存活时不误判获胜", z_oc7_alive["winner_side"], "undecided")

    # ---- diplomatic_play 断链回补 (祖鲁1838温堡: war=None executed 同步回 carried_war_goals) ----
    zulu_w11 = {
        "id": "11", "start_date": "1836.11.24", "peace_date": None,
        "ended": True, "player_involved": True,
        "dp_initiator": 484, "dp_target": 477,
        "participants": [
            {"id": 484, "definition": "ZUL", "name": "祖鲁", "side": "initiator", "primary": True},
            {"id": 477, "definition": "WIN", "name": "温堡", "side": "target", "primary": True},
            {"id": 1, "definition": "GBR", "name": "大不列颠", "side": "target", "primary": True},
        ],
        "carried_war_goals": [
            {"war": 11, "diplomatic_play": 16777217, "holder": 484, "holder_zh": "祖鲁",
             "target": 478, "target_zh": "开普殖民地", "other": 478, "state": 422,
             "state_zh": "东开普", "type": "conquer_state", "status": "active",
             "nl": "祖鲁要求征服开普殖民地的东开普"},
            {"war": 11, "diplomatic_play": 16777217, "holder": 484, "holder_zh": "祖鲁",
             "target": 477, "target_zh": "温堡", "other": 477, "state": 778,
             "state_zh": "自由邦", "type": "annex_country", "status": "active",
             "nl": "祖鲁要求吞并温堡"},
            {"war": 11, "diplomatic_play": 16777217, "holder": 477, "holder_zh": "温堡",
             "target": 484, "target_zh": "祖鲁", "other": 484, "state": 776,
             "state_zh": "祖鲁兰", "type": "conquer_state", "status": "active",
             "nl": "温堡要求征服祖鲁的祖鲁兰"},
        ],
    }
    zulu_cur_38 = {
        "year": 1838, "player": "祖鲁", "player_country_id": 484, "player_tag": "ZUL",
        "currency": "英镑", "wars": [],
        "war_goals": [
            # 1838 停战断链孤儿记录 (war=None, 温堡灭国导致 target_zh=None)
            {"war": None, "diplomatic_play": 16777217, "holder": 484, "holder_zh": "祖鲁",
             "target": 478, "target_zh": "开普殖民地", "state": 422, "state_zh": "东开普",
             "type": "conquer_state", "status": "executed", "nl": "祖鲁要求征服开普殖民地的东开普"},
            {"war": None, "diplomatic_play": 16777217, "holder": 484, "holder_zh": "祖鲁",
             "target": 477, "target_zh": None, "state": 778, "state_zh": None,
             "type": "annex_country", "status": "executed", "nl": "祖鲁要求吞并该国"},
        ] + zulu_w11["carried_war_goals"],
        "last_year_wars": [zulu_w11], "prev_year_wars": [zulu_w11],
        "country_names": {"484": "祖鲁", "1": "大不列颠", "478": "开普殖民地"},
        "states": [{"id": 776, "name": "祖鲁兰"}, {"id": 780, "name": "外奥兰治"}, {"id": 422, "name": "东开普"}],
        "subjects": [],
    }
    zulu_hist_37 = [{
        "year": 1837,
        "country_names": {"484": "祖鲁", "477": "温堡", "1": "大不列颠", "478": "开普殖民地"},
        "states": [{"id": 776, "name": "祖鲁兰"}, {"id": 780, "name": "外奥兰治"}],
        "subjects": [],
        "wars": [{"id": "11", "ended": False, "player_involved": True}],
        "war_goals": zulu_w11["carried_war_goals"],
    }]
    z_wg11 = journal._resolve_war_goals_for_war(zulu_w11, zulu_cur_38, zulu_hist_37)
    annex_11 = next(g for g in z_wg11 if g["type"] == "annex_country")
    check("dp 断链 executed 同步回吞并温堡", annex_11["status"], "executed")
    check("dp 同步保留原活国名不退化为该国", annex_11["nl"], "祖鲁要求吞并温堡")
    z_oc11 = journal._infer_ended_war_outcome(zulu_w11, z_wg11, zulu_cur_38, zulu_hist_37)
    check("1838 温堡之战双目标均判实现",
          set(z_oc11["init_achieved"]),
          {"祖鲁要求征服开普殖民地的东开普", "祖鲁要求吞并温堡"})

    # ---- 内战互求吞并: 仅存活方获胜; 非玩家列强灭国战亦能判胜负 ----
    cw = {
        "id": "99", "start_date": "1840.2.1", "peace_date": None, "ended": True,
        "player_involved": False, "dp_initiator": 10, "dp_target": 20,
        "participants": [
            {"id": 10, "definition": "SPA", "name": "西班牙", "side": "initiator", "primary": True},
            {"id": 20, "definition": "SPA", "name": "卡洛斯派西班牙", "side": "target", "primary": True},
        ],
    }
    cw_goals = [
        {"war": 99, "holder": 10, "holder_zh": "西班牙", "target": 20, "target_zh": "卡洛斯派西班牙",
         "type": "annex_country", "status": "active", "nl": "西班牙要求吞并卡洛斯派西班牙"},
        {"war": 99, "holder": 20, "holder_zh": "卡洛斯派西班牙", "target": 10, "target_zh": "西班牙",
         "type": "annex_country", "status": "active", "nl": "卡洛斯派西班牙要求吞并西班牙"},
    ]
    cw_hist = [{"year": 1840, "country_names": {"10": "西班牙", "20": "卡洛斯派西班牙"},
                "wars": [{"id": "99", "ended": False}], "war_goals": cw_goals}]
    cw_cur = {"year": 1841, "player_country_id": 484, "country_names": {"10": "西班牙", "484": "祖鲁"}}
    cw_oc = journal._infer_ended_war_outcome(cw, cw_goals, cw_cur, cw_hist)
    check("内战互求吞并仅判存活方获胜", cw_oc["winner_side"], "initiator")
    check("内战胜方成果为吞并败方", cw_oc["init_achieved"], ["西班牙要求吞并卡洛斯派西班牙"])

    # ---- 审计加固边界: dp 哨兵 4294967295 拒绝、int/str 混用对齐、非 annex_country 不忽略 state ----
    sentinel_goals = [
        {"war": 88, "diplomatic_play": 4294967295, "holder": 1, "target": 2, "state": 10,
         "type": "conquer_state", "status": "active", "nl": "甲要求征服乙的州A"},
        {"war": 88, "diplomatic_play": 12, "holder": "1", "target": "2", "state": None,
         "type": "conquer_state", "status": "active", "nl": "甲要求征服乙的未知州"},
        {"war": 88, "diplomatic_play": "0", "holder": "1", "target": "2", "state": "77",
         "type": "annex_country", "status": "active", "nl": "甲要求吞并乙"},
    ]
    cur_detached = [
        {"war": None, "diplomatic_play": 4294967295, "holder": 1, "target": 2, "state": 10,
         "type": "conquer_state", "status": "executed"},
        {"war": None, "diplomatic_play": 12, "holder": 1, "target": 2, "state": 99,
         "type": "conquer_state", "status": "executed"},
        {"war": None, "diplomatic_play": 0, "holder": 1, "target": 2, "state": None,
         "type": "annex_country", "status": "executed"},
    ]
    synced = journal._sync_executed_war_goals_by_dp(sentinel_goals, cur_detached)
    check("dp 哨兵 4294967295 不触发跨战误同步", synced[0]["status"], "active")
    check("conquer_state state=None 不误匹配具体州 executed", synced[1]["status"], "active")
    check("dp=0 且 int/str 混用的 annex_country 正常同步 executed", synced[2]["status"], "executed")
    # holder/target 为 str 或 bool 的安全核验
    g_str_id = {"type": "annex_country", "holder": "484", "target": "517", "status": "active"}
    check("annex_country str 类型 id 正常判 enforced_at_peace",
          journal._goal_realized_status(g_str_id, zulu_cur_37, zulu_hist_36[0], 484),
          "enforced_at_peace")
    g_bool_id = {"type": "annex_country", "holder": True, "target": False, "status": "active"}
    check("annex_country bool 脏 id 不误判",
          journal._goal_realized_status(g_bool_id, zulu_cur_37, zulu_hist_36[0], 484),
          None)

    # ---- 政权更迭 (regime_change) 战争目的追踪 ----
    rc_w = {
        "id": "33554479", "start_date": "1900.5.13", "peace_date": None,
        "ended": True, "player_involved": True,
        "dp_initiator": 16777748, "dp_target": 5,
        "participants": [
            {"id": 16777748, "definition": "DAI", "name": "大南", "side": "initiator", "primary": True},
            {"id": 5, "definition": "FRA", "name": "法兰西王国", "side": "target", "primary": True},
        ],
    }
    rc_goals = [{
        "war": 33554479, "holder": 16777748, "holder_zh": "大南",
        "target": 5, "target_zh": "法兰西王国", "type": "regime_change",
        "status": "active", "nl": "大南要求法兰西王国发生政权更迭",
    }]
    rc_prev = {
        "year": 1901, "wars": [{"id": "33554479", "ended": False}],
        "country_names": {"16777748": "大南", "5": "法兰西王国"},
        "country_govts": {"16777748": "gov_council_republic", "5": "gov_fra_constitutional_monarchy_legitimist"},
        "war_goals": rc_goals,
    }
    rc_cur_ok = {
        "year": 1902, "player_country_id": 16777748,
        "country_names": {"16777748": "大南", "5": "法兰西公社"},
        "country_govts": {"16777748": "gov_council_republic", "5": "gov_council_republic"},
    }
    rc_oc = journal._infer_ended_war_outcome(rc_w, rc_goals, rc_cur_ok, [rc_prev])
    check("政权更迭跨年政体变化判发起方获胜", rc_oc["winner_side"], "initiator")
    check("政权更迭记录成果", rc_oc["init_achieved"], ["大南要求法兰西王国发生政权更迭"])
    # 引擎 forced_regime_change 修正器 (同政体键亦能判定)
    rc_cur_mod = {
        "year": 1902, "player_country_id": 16777748,
        "country_names": {"16777748": "大南", "5": "法兰西王国"},
        "country_govts": {"16777748": "gov_council_republic", "5": "gov_fra_constitutional_monarchy_legitimist"},
        "country_regime_changes": {"5": "1901.8.12.12"},
    }
    check("政权更迭 forced_regime_change 修正器判已实现",
          journal._goal_realized_status(rc_goals[0], rc_cur_mod, rc_prev, 16777748, war_start_date="1900.5.13"),
          "enforced_at_peace")
    # 政体未变且无修正器时不得误判
    rc_cur_same = {
        "year": 1902, "player_country_id": 16777748,
        "country_names": {"16777748": "大南", "5": "法兰西王国"},
        "country_govts": {"16777748": "gov_council_republic", "5": "gov_fra_constitutional_monarchy_legitimist"},
    }
    rc_oc_same = journal._infer_ended_war_outcome(rc_w, rc_goals, rc_cur_same, [rc_prev])
    check("政权更迭未变政体时不误判获胜", rc_oc_same["winner_side"], "undecided")

    # ---- 杂志战争排除运输船/补给船海战 (raid_supply + army 编成 + 补给船名录) ----
    import magazine as _mag
    sample_m = {
        "formations": [
            {"id": 318767571, "type": "army", "name": "东非工人旅"},
            {"id": 218104321, "type": "fleet", "name": "越南红海军"},
            {"id": 156, "type": "fleet", "name": "北美舰队"},
        ],
        "ships": [
            {"id": "1", "fleet": 218104321, "type": "ship_type_modern_ironclad", "type_zh": "现代铁甲舰"},
            {"id": "2", "fleet": 156, "type": "ship_type_supply_ship", "type_zh": "补给船"},
            {"id": "3", "fleet": 156, "type": "ship_type_troop_ship", "type_zh": "铁甲运兵船"},
        ],
        "battles": [
            {"id": "b1", "type": "raid_supply", "naval": True,
             "attacker": {"formation": 156, "commander": "赫特"},
             "defender": {"formation": 318767571, "commander": None}},
            {"id": "b2", "type": "naval_battle", "naval": True,
             "attacker": {"formation": 218104321, "commander": "彊陈"},
             "defender": {"formation": 318767571, "commander": None}},
            {"id": "b3", "type": "naval_battle", "naval": True,
             "attacker": {"formation": 218104321, "commander": "彊陈"},
             "defender": {"formation": 999, "commander": "敌将"}},
            {"id": "b4", "type": "land", "naval": False,
             "attacker": {"formation": 318767571, "commander": "陆将"},
             "defender": {"formation": 888, "commander": "敌陆将"}},
        ],
    }
    cb_ids = [b["id"] for b in _mag._combat_battles(sample_m)]
    check("杂志战役排除 raid_supply 与陆军渡海编成海战", cb_ids, ["b3", "b4"])
    cs_ids = [s["id"] for s in _mag._combat_ships(sample_m)]
    check("杂志舰船排除补给船与运兵船", cs_ids, ["1"])

    print(f"\n结果: {PASS} 通过, {FAIL} 失败")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
