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
    js.build_country_id_names = lambda data, index=None: {1: "俄罗斯", 2: "奥斯曼"}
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

    # ---- 杂志两个战争板块接入支持行 (静态守卫) ----
    with open(os.path.join(ROOT, "magazine.py"), encoding="utf-8") as f:
        mag_src = f.read()
    check("杂志支持行至少两处", mag_src.count("_war_support_lines("), 2)

    print(f"\n结果: {PASS} 通过, {FAIL} 失败")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
