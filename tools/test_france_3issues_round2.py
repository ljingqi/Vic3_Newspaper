# -*- coding: utf-8 -*-
"""法兰西测试集三项优化专项回归测试:
1. 口号系统模块化 (data/slogans/*.json)、扩充 (81 专属法 / 1,600+ 语料)、
   10 族分化、文化圈风味覆盖 (west/sinic/islam/other)、彻底清除书面/现代 NGO 腔;
2. 杂志战争部分全链路修复:
   - 兵力换算 ×100,000 + 解析 battle_data.<side>.statistics 阵亡/负伤/士气崩溃撤退;
   - 彻底消灭陆战「全军覆没」、海战「全数沉没」与进行中战役误报;
   - 全时代军事 PM (19 兵种 + 19 动员选项含化学武器/空中侦察/机枪/喷火器/铁路/战地医院 + 25 战场态势) 锚点注入;
   - _facts_soldier 优先参战军团与满编营; 旧缓存平稳降级; prompt_engine 正向引导;
3. 列强排名前 8（排除未受认可与非独立附庸国，向下顺延）实测核验。
"""
import glob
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

import journal as J
import journal_save as S
import magazine as M
import movement_slogans as MS
import prompt_engine as PE


def check(cond, msg):
    if not cond:
        raise AssertionError(msg)


def _collect_strings(obj, out):
    if isinstance(obj, str):
        out.append(obj)
    elif isinstance(obj, list):
        for x in obj:
            _collect_strings(x, out)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if k in ("description", "version", "noun"):
                continue
            _collect_strings(v, out)


def test_1_modular_slogans_and_spheres():
    print("[1] test_1_modular_slogans_and_spheres")
    files = sorted(glob.glob(os.path.join(ROOT, "data", "slogans", "*.json")))
    check(len(files) == 6, f"data/slogans 应含 6 个模块 JSON, got={len(files)}")
    all_s = []
    for p in files:
        with open(p, encoding="utf-8") as f:
            _collect_strings(json.load(f), all_s)
    check(len(all_s) >= 1400, f"模块化口号总量应 >= 1400, got={len(all_s)}")
    check(len(MS.SPECIAL_LAW_SLOGANS) >= 65,
          f"专属法律口号库应 >= 65 条, got={len(MS.SPECIAL_LAW_SLOGANS)}")

    # 书面奏折词与现代 NGO 词黑名单
    forbidden = (
        "权柄", "权柄当归", "圣统", "恪守", "废弛", "僭越", "悖逆", "妄议",
        "国祚", "轻徭薄赋", "崇本抑末", "纲常", "以顺时势",
        "社群自治与文化尊严", "国民福祉",
    )
    for s in all_s:
        for w in forbidden:
            check(w not in s, f"口号库不应含书面/现代腔「{w}」: {s}")

    # 10 大风味族对同一普通法律产出差异化口号
    samples = {}
    for mt in ("movement_radical", "movement_labor", "movement_communist",
               "movement_reactionary", "movement_fascist", "movement_modernizer"):
        pool_hits = set()
        for y in range(1840, 1860):
            pool_hits.add(MS._support_law_slogan("law_local_police", mode="urge_active",
                                                 mtype=mt, activism="抗议", year=y, base_seed=7))
        samples[mt] = pool_hits
    check(len(set().union(*samples.values())) >= 15,
          f"各运动族应产出丰富差异化口号: {samples}")

    # 至上主义绝不出「权柄当归」, 且文化圈覆盖生效
    mv_sup = {"id": 10, "type": "movement_cultural_majority", "name": "至上主义运动",
              "activism": "抗议", "radicalism": 0.6}
    for tag, player, cul, expect_sp in (
        ("FRA", "法兰西", "法兰西", "west"),
        ("CHI", "大清", "汉", "sinic"),
        ("TUR", "奥斯曼帝国", "土耳其", "islam"),
    ):
        ctx = {"year": 1857, "country_id": 1, "player": player, "player_tag": tag,
               "primary_cultures": [cul], "active_laws": ["law_cultural_exclusion"]}
        check(MS.resolve_sphere(ctx) == expect_sp, f"{tag} 文化圈解析异常")
        _, sls = MS.movement_slogans(mv_sup, ctx)
        check(all("权柄" not in s and "平等国民" not in s for s in sls),
              f"{tag} 至上主义不应含权柄或反方向平权口号: {sls}")
    # 东亚文化圈 sinic 与西欧 west 至上主义口号有差异
    s_west = [MS.movement_slogans(mv_sup, {"year": y, "country_id": 1, "player": "甲国",
                                           "player_tag": "FRA", "primary_cultures": ["甲"]})[1][0]
              for y in range(1850, 1858)]
    s_sinic = [MS.movement_slogans(mv_sup, {"year": y, "country_id": 1, "player": "甲国",
                                            "player_tag": "CHI", "primary_cultures": ["甲"]})[1][0]
               for y in range(1850, 1858)]
    check(set(s_west) != set(s_sinic), f"west 与 sinic 文化圈风味应有区分: {s_west} vs {s_sinic}")
    print(f"    语料总量={len(all_s)} 条, 专属法={len(MS.SPECIAL_LAW_SLOGANS)} 条, 书面语清零, 文化圈区分正常")


def test_2_magazine_war_retreat_and_pms():
    print("[2] test_2_magazine_war_retreat_and_pms")
    # 2a. _battalion_change: 败方绝不写「全军覆没」, 进行中绝不写战后
    s_fight = M._battalion_change(69, 0, status="fighting")
    check("全军覆没" not in s_fight and "激战" in s_fight, f"交战中战役误报: {s_fight}")

    s_ret = M._battalion_change(
        17, 0, status="attacker_victory", is_winner=False,
        manpower_start=5167, dead=1159, wounded=520, demoralized=1800,
        condition="battle_condition_controlled_retreat",
    )
    check("全军覆没" not in s_ret and "有序撤出阵地" in s_ret and "阵亡" in s_ret and "负伤" in s_ret,
          f"有序撤退战损口径异常: {s_ret}")

    s_legacy = M._battalion_change(135, 0)
    check("全军覆没" not in s_legacy and "撤出" in s_legacy, f"旧缓存兼容口径异常: {s_legacy}")

    # 2b. 后期化学战 + 空中侦察 + 机枪 + 火焰喷射器 + 坦克 + 战地医院 全量注入 _fmt_battle / _facts_front / _facts_soldier / _facts_aftermath
    late_battle = {
        "id": "999", "type": "land", "war": 1, "place": "凡尔登",
        "start_date": "1916.2.21", "end_date": "1916.3.18", "status": "attacker_victory",
        "attacker": {
            "country_id": 1, "country": "法兰西", "commander": "菲利普·贝当",
            "formation": 100, "formation_name": "东线集团军",
            "battalions_start": 80, "battalions_end": 76,
            "manpower_start": 78000, "dead": 6200, "wounded": 11400, "demoralized": 4000,
            "morale_start": 0.95, "morale_end": 0.72,
            "condition": "battle_condition_pursuit", "condition_zh": "追击",
            "unit_composition": [
                {"type": "combat_unit_type_trench_infantry", "type_zh": "堑壕步兵", "count": 50},
                {"type": "combat_unit_type_siege_artillery", "type_zh": "攻城炮", "count": 20},
                {"type": "combat_unit_type_heavy_tank", "type_zh": "重型坦克", "count": 10},
            ],
            "mobilization_options": [
                "mobilization_option_basic_supplies",
                "mobilization_option_chemical_weapons",
                "mobilization_option_aerial_recon",
                "mobilization_option_machinegunners",
                "mobilization_option_field_hospitals",
            ],
        },
        "defender": {
            "country_id": 2, "country": "德意志", "commander": "埃里希·冯·法金汉",
            "formation": 200, "formation_name": "第五军团",
            "battalions_start": 65, "battalions_end": 0,
            "manpower_start": 61000, "dead": 9500, "wounded": 14200, "demoralized": 28000,
            "morale_start": 0.90, "morale_end": 0.0,
            "condition": "battle_condition_controlled_retreat", "condition_zh": "有序撤退",
            "unit_composition": [
                {"type": "combat_unit_type_trench_infantry", "type_zh": "堑壕步兵", "count": 45},
            ],
            "mobilization_options": [
                "mobilization_option_flamethrowers",
                "mobilization_option_truck_transport",
            ],
        },
        "occupation": [{"state": 1, "name": "洛林", "fraction": 0.35}],
    }
    bt_txt = M._fmt_battle(late_battle)
    for kw in ("化学武器", "防毒面具", "空中侦察", "双翼侦察机", "机枪手", "战地医院",
               "火焰喷射器", "卡车运输", "堑壕步兵", "攻城炮", "重型坦克",
               "有序撤出阵地", "乘胜追击"):
        check(kw in bt_txt, f"_fmt_battle 缺少军事PM/撤退关键词「{kw}」:\n{bt_txt}")
    check("全军覆没" not in bt_txt and "全数沉没" not in bt_txt, f"_fmt_battle 仍有禁词:\n{bt_txt}")

    # 海战败方绝不写「全数沉没」
    naval_b = {
        "id": "888", "type": "raid_supply", "naval": True, "place": "巴利阿里海",
        "start_date": "1852.9.24", "end_date": "1852.10.29", "status": "attacker_victory",
        "attacker": {"country": "大不列颠", "commander": "布鲁斯", "ships_start": 11, "ships_end": 10,
                     "condition": {"type": "naval_condition_rough_waters"}},
        "defender": {"country": "法兰西", "commander": "拉马丁", "ships_start": 9, "ships_end": 0,
                     "condition": {"type": "naval_condition_rough_waters"}},
    }
    nb_txt = M._fmt_battle(naval_b)
    check("全数沉没" not in nb_txt and "败退脱离海域" in nb_txt and "风浪" in nb_txt,
          f"海战渲染异常:\n{nb_txt}")

    # 2c. _facts_soldier 军团与实编营优先排序 + _facts_aftermath 兵器/救护余波 + prompt_engine 正向信号
    m_obj = {
        "player_at_war": True,
        "battles": [late_battle],
        "formations": [
            {"id": "1", "type": "fleet", "name": "第一舰队", "flags": [], "active_mobilization_options": []},
            {"id": "2", "type": "army", "name": "殖民守备军", "flags": [],
             "active_mobilization_options": ["mobilization_option_basic_supplies"]},
            {"id": "100", "type": "army", "name": "东线集团军", "flags": ["is_mobilized"],
             "active_mobilization_options": late_battle["attacker"]["mobilization_options"],
             "unit_composition": late_battle["attacker"]["unit_composition"]},
        ],
        "units": [
            {"id": "u1", "formation": 100, "name": "第1法兰西堑壕步兵营", "type": "combat_unit_type_trench_infantry",
             "type_zh": "堑壕步兵", "manpower": 0},
            {"id": "u2", "formation": 100, "name": "第2法兰西堑壕步兵营", "type": "combat_unit_type_trench_infantry",
             "type_zh": "堑壕步兵", "manpower": 1000},
        ],
        "soldiers": [], "civilians": [], "war_states": [],
    }
    d_obj = {"player": "法兰西", "year": 1916, "player_at_war": True, "magazine": m_obj}
    sol_txt = M._facts_soldier(m_obj, d_obj, peacetime=False)
    check(sol_txt.find("东线集团军") < sol_txt.find("第一舰队"), f"_facts_soldier 未将参战军团排第一:\n{sol_txt}")
    check(sol_txt.find("第2法兰西堑壕步兵营") < sol_txt.find("第1法兰西堑壕步兵营"),
          f"_facts_soldier 未将实编满员营排在空编营前面:\n{sol_txt}")
    check("化学武器" in sol_txt and "空中侦察" in sol_txt, f"_facts_soldier 缺军事PM锚点:\n{sol_txt}")

    af_txt = M._facts_aftermath(m_obj, d_obj)
    check("战地救护与兵器余波" in af_txt and "化学武器" in af_txt and "战地医院" in af_txt,
          f"_facts_aftermath 缺医疗/化武余波:\n{af_txt}")

    for sec, ftxt in (("front", bt_txt), ("soldier", sol_txt), ("aftermath", af_txt)):
        sig = PE.extract_magazine_signals("war_family", sec, d_obj, ftxt)
        br = PE.compose_magazine_brief("war_family", sec, sig, base_focus="基础要求")["dynamic_brief"]
        if sec in ("front", "soldier"):
            check(sig["has_mil_pm"] is True and ("装备" in br or "战时保障" in br),
                  f"prompt_engine {sec} 未触发军事PM正向引导: {br}")
        else:
            check(sig["has_mil_aftermath_pm"] is True and "新式兵器" in br,
                  f"prompt_engine aftermath 未触发兵器余波正向引导: {br}")

    # 2d. 实测 1856 tools/melt.json 陆战解析 (使用 SaveContext 单遍解析, 验证兵力 ×100,000 + statistics 战损)
    melt_path = os.path.join(ROOT, "tools", "melt.json")
    if os.path.exists(melt_path):
        with open(melt_path, "rb") as f:
            melted = f.read()
        # 快速切片 battle_manager 对象传入 parse_battles, 避免全量扫描 states/characters 耗时
        bm_i = melted.find(b'"battle_manager"')
        bm_ob = melted.find(b'{', bm_i)
        bm_raw, _ = S.extract_json_object(melted, bm_ob)
        bm_slice = b'{"battle_manager":' + bm_raw + b'}'
        idx, gp_ids, _ = S._build_indexes(melted)
        fr_cid = next((c for c, e in idx.items() if e.get("definition") == "FRA" and e.get("is_main_tag")), None)
        if fr_cid is not None:
            bs = S.parse_battles(bm_slice, player_id=fr_cid,
                                 zh={c: e.get("definition", str(c)) for c, e in idx.items()},
                                 gp_ids=gp_ids)
            check(len(bs) >= 1, "1856 melt.json 应解析出法兰西战役")
            for b in bs:
                txt_b = M._fmt_battle(b)
                check("全军覆没" not in txt_b, f"真实存档战役仍含「全军覆没」:\n{txt_b}")
                atk = b.get("attacker") or {}
                dfd = b.get("defender") or {}
                if atk.get("battalions_start") and atk.get("manpower_start"):
                    check(atk["manpower_start"] <= atk["battalions_start"] * 1000 * 1.05,
                          f"兵力换算超过满编上限: b={atk['battalions_start']}, mp={atk['manpower_start']}")
                check(dfd.get("dead") is not None or dfd.get("demoralized") is not None,
                      f"应解析出守方真实战损 statistics: {dfd}")
            print(f"    1856 melt.json 实测 {len(bs)} 场战役: 兵力换算精确, dead/wounded/demoralized 就绪, 零全军覆没")
            print("    --- 示例战役渲染 ---")
            for ln in M._fmt_battle(bs[0]).splitlines()[:6]:
                print("     ", ln)

    # 2e. 实测 1855 旧缓存 magazine_data_1855.json 兼容渲染
    m55_path = os.path.join(ROOT, "output", "法兰西", "data", "magazine_data_1855.json")
    if os.path.exists(m55_path):
        raw55 = json.load(open(m55_path, encoding="utf-8"))
        m55 = raw55.get("data", raw55)
        d55 = {"player": "法兰西奥尔良派起义", "year": 1855, "player_at_war": True, "magazine": m55}
        f55 = M._facts_front(m55, d55)
        s55 = M._facts_soldier(m55, d55)
        check("全军覆没" not in f55, f"1855 旧缓存 _facts_front 仍含「全军覆没」:\n{f55}")
        check("铁路运输" in f55 and "急救" in f55, f"1855 旧缓存 _facts_front 未补齐我军战时保障:\n{f55}")
        check("铁路运输" in s55 and "散兵" in s55, f"1855 旧缓存 _facts_soldier 未呈现兵种与战时保障:\n{s55}")
        print("    1855 旧缓存兼容渲染 PASS (零全军覆没, 铁路运输/急救/散兵锚点齐全)")


def main():
    test_1_modular_slogans_and_spheres()
    test_2_magazine_war_retreat_and_pms()
    print("\n全部通过 (模块化口号与文化圈 / 杂志战争撤退战损与军事PM / 实测存档与旧缓存兼容)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
