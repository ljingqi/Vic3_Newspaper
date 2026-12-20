# -*- coding: utf-8 -*-
"""法兰西测试集四项优化专项回归测试:
1. 国家破产 (declared_bankruptcy) 仅在破产当年多板块联动 + 违约 (in_default) 预警;
2. 头版 (render_overview) 移除议会席位与立法进行中, 政界 (render_politics) 完整保留;
3. 列强判定直读 country_rankings (排除大清与东印度公司) + 外交板块列强运动/破产/位次变动;
4. 元首活动修复 (本土已整合州/排除自给建筑/严禁宿敌与附庸) + 新活动池与跨年去重。
"""
import os
import sys
import random

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import journal
import journal_save as js
import prompt_engine as pe


def check(cond, msg):
    if not cond:
        raise AssertionError(msg)


def _sample_france_data(**over):
    d = {
        "player": "法兰西",
        "player_tag": "FRA",
        "player_country_id": 5,
        "capital": "巴黎",
        "capital_region": "法兰西岛",
        "govt": "立宪帝国",
        "govt_key": "gov_constitutional_empire",
        "govt_law": "law_monarchy",
        "dop_law": "law_wealth_voting",
        "date": "1847.9.6",
        "year": 1847,
        "currency": "法郎",
        "gdp": 15_000_000_000,
        "pop": 40_000_000,
        "sol": 10.67,
        "literacy": "48.07%",
        "infamy": 0.0,
        "radicals_pct": 18.15,
        "loyalists_pct": 0.02,
        "religion": "catholic",
        "active_laws": ["law_monarchy", "law_wealth_voting", "law_poor_laws"],
        "interest_groups": [
            {"name": "地主", "definition": "ig_landowners", "clout_pct": 25.0,
             "in_government": True, "leader_name": "维克托·德·布罗意", "party_zh": "秩序党"},
            {"name": "知识分子", "definition": "ig_intelligentsia", "clout_pct": 25.0,
             "in_government": True, "leader_name": "阿道夫·梯也尔", "party_zh": "共和党"},
            {"name": "实业家", "definition": "ig_industrialists", "clout_pct": 25.0,
             "in_government": False, "leader_name": "让·多尔菲斯", "party_zh": "共和党"},
            {"name": "乡村民众", "definition": "ig_rural_folk", "clout_pct": 25.0,
             "in_government": False, "leader_name": "雨果·迪博克"},
        ],
        "election": {
            "last_election": "1845.11.4",
            "parties": [
                {"name": "共和党", "votes": 500000},
                {"name": "秩序党", "votes": 300000},
            ],
        },
        "laws_in_progress": [
            {"law": "law_slavery_banned", "phase": 2, "phase_zh": "表决"},
        ],
        "laws_enacted": ["law_public_schools"],
        "fiscal": {
            "annual": {"revenue": 6_958_049.8, "expense": 13_199_815.2, "balance": -6_241_765.4},
            "balance_pct_gdp": -19.7,
            "revenue_shares": {"poll_tax": 36.9, "minting": 29.0},
            "spending_shares": {"army": 24.5, "interest": 18.8},
        },
        "stock_market": {
            "year": 1847,
            "exchange_index": {"close": 262.8, "change_pct": -8.5},
            "companies": [
                {"name": "施耐德公司", "kind": "national", "state": "勃艮第",
                 "goods": ["钢"], "price": 8143, "change_pct": -5.0},
            ],
        },
        "wars": [],
        "last_year_wars": [],
        "prev_year_wars": [],
        "ruler_activity": "皇帝路易‑拿破仑视察了位于勃艮第省的炼钢厂",
    }
    d.update(over)
    return d


def test_bankruptcy_extraction_and_rendering():
    print("[1] test_bankruptcy_extraction_and_rendering")
    c_new = {
        "last_bankruptcy_date": "1841.8.18.6",
        "timed_modifiers": {"modifiers": [
            {"modifier": "declared_bankruptcy", "start_date": "1841.8.18.6",
             "end_date": "1851.8.18.6", "decay": "linear"},
        ]},
        "budget": {"credit": 10000000, "principal": 0},
    }
    bk_1842 = js._extract_country_bankruptcy(c_new, save_date="1842.1.1")
    check(bk_1842 and bk_1842["declared_this_year"] is True and bk_1842["active"] is True,
          f"破产当年判定异常: {bk_1842}")
    check(bk_1842["start_date"] == "1841.8.18", f"破产日期标准化异常: {bk_1842}")

    bk_1847 = js._extract_country_bankruptcy(c_new, save_date="1847.1.1")
    check(bk_1847 and bk_1847["declared_this_year"] is False and bk_1847["active"] is True,
          f"破产善后期判定异常: {bk_1847}")

    c_def = {"budget": {"credit": 1000000, "principal": 1000000}}
    bk_def = js._extract_country_bankruptcy(c_def, save_date="1847.1.1")
    check(bk_def and bk_def["in_default"] is True and bk_def["declared_this_year"] is False,
          f"违约判定异常: {bk_def}")

    # 破产当年: 多板块均须体现破产与强制私有化
    d_new = _sample_france_data(
        bankruptcy=bk_1842,
        last_year_wars=[{
            "id": 99, "player_involved": True, "start_date": "1841.5.1", "ended": False,
            "participants": [
                {"id": 5, "name": "法兰西", "definition": "FRA", "side": "initiator", "primary": True, "rank": "great_power"},
                {"id": 6, "name": "普鲁士", "definition": "PRU", "side": "target", "primary": True, "rank": "great_power"},
            ],
        }],
    )
    ov_new = journal.render_overview(d_new)
    ec_new = journal.render_econ(d_new)
    st_new = journal.render_stock(d_new)
    po_new = journal.render_politics(d_new)
    so_new = journal.render_society(d_new)
    wa_new = journal.render_war(d_new)
    for label, txt in (("头版", ov_new), ("经济", ec_new), ("股市", st_new),
                       ("政界", po_new), ("社会", so_new), ("战事", wa_new)):
        check("破产" in txt, f"破产当年 {label} 缺少破产描写: {txt}")
    check("强制私有化" in ov_new and "强制私有化" in ec_new and "强制私有化" in st_new and "强制私有化" in po_new,
          "破产当年缺少强制私有化描写")
    check("建筑现金储备" in ec_new, "经济栏缺少建筑现金储备清空描写")
    check("福利停发" in so_new and "移民" in so_new, "社会栏缺少福利停发与移民冲击描写")
    for label, txt in (("经济", ec_new), ("政界", po_new), ("社会", so_new), ("战事", wa_new)):
        for bad in ("-75%", "-95%", "+50%", "-10%", "-100%", "攻防战力", "进攻"):
            check(bad not in txt, f"破产当年 {label} 不应含游戏数值腔「{bad}」: {txt}")

    # 提示词正向信号检查
    sig_ec = pe.extract_newspaper_signals("econ", d_new, {}, ec_new)
    check(sig_ec["has_bankruptcy_new"] is True, "prompt_engine 未识别 has_bankruptcy_new")
    brief_ec = pe.compose_newspaper_brief("econ", sig_ec, {})["brief"]
    check("强制私有化" in brief_ec and "破产" in brief_ec, f"经济栏 brief 未联动破产: {brief_ec}")

    # 破产后第 6 年 (declared_this_year=False): 全报不再提破产
    d_old = _sample_france_data(bankruptcy=bk_1847)
    for label, txt in (("头版", journal.render_overview(d_old)),
                       ("经济", journal.render_econ(d_old)),
                       ("股市", journal.render_stock(d_old)),
                       ("政界", journal.render_politics(d_old)),
                       ("社会", journal.render_society(d_old))):
        check("破产" not in txt, f"非破产当年 {label} 不应再提破产: {txt}")


def test_headline_no_parliament():
    print("[2] test_headline_no_parliament")
    d = _sample_france_data()
    ov = journal.render_overview(d)
    for forbidden in ("参议院", "立法团", "上院", "下院", "众议院", "贵族院", "当前执政利益集团", "立法进行中", "席"):
        check(forbidden not in ov, f"头版 render_overview 不应出现议会字样「{forbidden}」:\n{ov}")
    # 新施行法律与元首动向仍保留
    check("本年度新施行法律" in ov and "国家元首动向" in ov, f"头版和平要务丢失:\n{ov}")
    # 政界动态完整保留两院席位与立法进行中
    pol = journal.render_politics(d)
    check("参议院" in pol and "立法团" in pol and "立法进行中" in pol,
          f"政界动态应完整保留议会信息:\n{pol}")


def test_great_powers_and_diplo_expansion():
    print("[3] test_great_powers_and_diplo_expansion")
    # 3a-1. 合成数据验证: 排名前 8, 排除未受认可(CHI/EGY)与非独立附庸(BIC), 向下顺延
    import json
    mock_save = json.dumps({
        "country_manager": {"database": {
            "1": {"definition": "GBR", "is_main_tag": True, "country_type": "recognized"},
            "2": {"definition": "FRA", "is_main_tag": True, "country_type": "recognized"},
            "3": {"definition": "RUS", "is_main_tag": True, "country_type": "recognized"},
            "4": {"definition": "USA", "is_main_tag": True, "country_type": "recognized"},
            "5": {"definition": "CHI", "is_main_tag": True, "country_type": "unrecognized"},
            "6": {"definition": "BIC", "is_main_tag": True, "country_type": "company"},
            "7": {"definition": "SPA", "is_main_tag": True, "country_type": "recognized"},
            "8": {"definition": "BRZ", "is_main_tag": True, "country_type": "recognized"},
            "9": {"definition": "NET", "is_main_tag": True, "country_type": "recognized"},
            "10": {"definition": "AUS", "is_main_tag": True, "country_type": "recognized"},
            "11": {"definition": "TUR", "is_main_tag": True, "country_type": "recognized"},
        }},
        "pacts": {"database": {
            "100": {"action": "chartered_company", "targets": {"first": 1, "second": 6}},
        }},
        "country_rankings": {"country_rankings": [
            {"country": 1, "rank": "great_power", "score": 1, "prestige": 1097},
            {"country": 2, "rank": "great_power", "score": 2, "prestige": 1078},
            {"country": 3, "rank": "great_power", "score": 3, "prestige": 445},
            {"country": 4, "rank": "great_power", "score": 4, "prestige": 353},
            {"country": 5, "rank": "unrecognized_major_power", "score": 5, "prestige": 807},
            {"country": 6, "rank": "minor_power", "score": 6, "prestige": 531},
            {"country": 7, "rank": "major_power", "score": 7, "prestige": 139},
            {"country": 8, "rank": "major_power", "score": 8, "prestige": 102},
            {"country": 9, "rank": "major_power", "score": 9, "prestige": 99},
            {"country": 10, "rank": "major_power", "score": 10, "prestige": 97},
            {"country": 11, "rank": "major_power", "score": 11, "prestige": 96},
        ]},
    }, separators=(",", ":")).encode("utf-8")
    m_idx, m_gp, _ = js._build_indexes(mock_save)
    m_powers = js._extract_powers(mock_save, {}, index=m_idx, gp_ids=m_gp,
                                  player_id=2, player_tag="FRA", id_names={})
    m_tags = [p["definition"] for p in m_powers]
    check(m_tags == ["GBR", "FRA", "RUS", "USA", "SPA", "BRZ", "NET", "AUS"],
          f"前8向下顺延异常 (应排除 CHI/BIC 并顺延至 AUS): got={m_tags}")

    # 3a-2. 真实 tools/melt.json 验证 (兼容任意存档年份)
    melt_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools", "melt.json")
    if os.path.exists(melt_path):
        with open(melt_path, "rb") as f:
            melted = f.read()
        index, gp_ids, _dp = js._build_indexes(melted)
        names = js.load_current_country_names(melted, index)
        powers = js._extract_powers(melted, names, index=index, gp_ids=gp_ids,
                                    player_id=5, player_tag="FRA", id_names={})
        tags = [p["definition"] for p in powers]
        check(len(tags) == 8, f"受认可独立列强应顺延取满8国, got={len(tags)} {tags}")
        check("CHI" not in tags and "BIC" not in tags, f"大清/东印度公司不应在列强中: {tags}")
        scores = [p.get("score") for p in powers if p.get("score") is not None]
        check(scores == sorted(scores), f"列强未按官方排名排序: {tags} {scores}")
        gp_mvs = js._extract_gp_movements(melted, gp_ids, 5, index,
                                           save_date=js._extract_save_date_fast(melted))
        check(all(len(v) <= 2 for v in gp_mvs.values()), f"每列强运动上限应<=2: {gp_mvs}")
        print(f"    melt.json 前8列强={tags}, 命中列强运动={ {k: [m['name'] for m in v] for k, v in gp_mvs.items()} }")

    # 3b. render_diplo 渲染扩充验证
    d = _sample_france_data(
        treaties=[
            {"name": "布鲁塞尔条约", "first": 5, "second": 21, "first_name": "法兰西",
             "second_name": "比利时", "date": "1847.2.10", "articles": []},
            {"name": "旧约", "first": 5, "second": 31, "first_name": "法兰西",
             "second_name": "葡萄牙", "date": "1834.4.22", "articles": []},
        ],
        powers=[
            {"id": 1, "name": "大不列颠", "definition": "GBR", "rank": "great_power", "war": False,
             "movements": [{"name": "劳工运动", "activism": "不满", "managed_status": "suppressed"}]},
            {"id": 5, "name": "法兰西", "definition": "FRA", "rank": "great_power", "war": False, "is_player": True},
            {"id": 9, "name": "奥地利", "definition": "AUS", "rank": "great_power", "war": False,
             "bankruptcy": {"declared_this_year": True, "start_date": "1846.11.3"},
             "movements": [{"name": "塞尔维亚民族运动", "activism": "抗议", "radicalism": 0.66}]},
            {"id": 6, "name": "普鲁士", "definition": "PRU", "rank": "great_power", "war": False},
        ],
        partner_bankruptcies=[
            {"id": 457, "name": "西班牙", "relation": "条约缔约国", "start_date": "1846.9.5"},
        ],
    )
    prev_hist = [{"powers": [
        {"name": "大不列颠", "definition": "GBR", "rank": "great_power"},
        {"name": "法兰西", "definition": "FRA", "rank": "great_power"},
        {"name": "奥地利", "definition": "AUS", "rank": "great_power"},
        {"name": "奥斯曼帝国", "definition": "TUR", "rank": "great_power"},
    ]}]
    txt = journal.render_diplo(d, history=prev_hist)
    check("世界列强格局与动向（共4国" in txt and "世界前八强" not in txt, f"列强抬头未更新:\n{txt}")
    check("【本年新订】布鲁塞尔条约" in txt and "【本年新订】旧约" not in txt, f"新旧条约区分异常:\n{txt}")
    check("普鲁士新晋列强" in txt and "奥斯曼帝国跌出列强" in txt, f"列强位次变动缺失:\n{txt}")
    check("塞尔维亚民族运动引发街头抗议" in txt and "劳工运动遭当局严厉镇压" in txt, f"列强政治运动缺失:\n{txt}")
    check("列强奥地利于1846年11月3日宣布国家破产" in txt, f"列强当年破产通报缺失:\n{txt}")
    check("我国条约缔约国西班牙于1846年9月5日宣布国家破产" in txt, f"条约国当年破产简讯缺失:\n{txt}")
    check("国内政潮：" not in txt, f"列强行仍含冗余前缀「国内政潮：」:\n{txt}")
    check("按国际位次排序" not in txt, f"列强抬头仍含排序元注:\n{txt}")
    sig = pe.extract_newspaper_signals("diplo", d, {}, txt)
    check(sig["has_power_bankruptcy"] and sig["has_power_movements"] and sig["has_power_rank_change"],
          f"外交栏信号抽取不完整: {sig}")
    check(sig["has_new_treaty"], f"本年新订条约信号未检出: {sig}")
    brief_new = pe.compose_newspaper_brief("diplo", sig, {})["brief"]
    check("突出本年新订条约" not in brief_new and "重点报道本年新订条约" in brief_new,
          f"外交栏新约约稿异常: {brief_new}")
    sig_old = pe.extract_newspaper_signals("diplo", dict(d, treaties=[]), {}, "- 条约：旧约")
    check(not sig_old["has_new_treaty"], f"无新约时误报 has_new_treaty: {sig_old}")
    brief_old = pe.compose_newspaper_brief("diplo", sig_old, {})["brief"]
    check("本年新订条约" not in brief_old, f"无新约时仍索取新订条约: {brief_old}")


def test_ruler_activity_fixes_and_expansion():
    print("[4] test_ruler_activity_fixes_and_expansion")
    states = [
        {"id": 456, "name": "法兰西岛", "incorporation": 1.0, "empty": False, "division": "省"},
        {"id": 449, "name": "勃艮第", "incorporation": 1.0, "empty": False, "division": "省"},
        {"id": 16777784, "name": "法兰西属撒哈拉", "incorporation": 0.0, "empty": False, "division": "殖民地"},
        {"id": 286, "name": "法兰西属圭亚那", "incorporation": 0.0, "empty": False, "division": "殖民地"},
        {"id": 525, "name": "法兰西属卡纳提克", "incorporation": 0.0, "empty": False, "division": "殖民地"},
    ]
    snap = {
        "player": "法兰西",
        "player_tag": "FRA",
        "capital": "巴黎",
        "capital_region": "法兰西岛",
        "religion": "catholic",
        "year": 1847,
        "states": states,
        "ruler_info": {"display_name": "路易‑拿破仑·波拿巴", "title": "皇帝"},
        "interest_groups": [
            {"in_government": True, "leader_name": "阿道夫·梯也尔"},
        ],
        "rivals": [{"country_id": 1, "name": "大不列颠", "definition": "GBR"}],
        "subjects": [{"country_id": 88, "name": "穆阿斯凯尔", "type": "protectorate"}],
        "wars": [{
            "id": 10, "ended": False, "player_involved": True,
            "participants": [
                {"id": 5, "name": "法兰西", "definition": "FRA", "side": "initiator"},
                {"id": 9, "name": "奥地利", "definition": "AUS", "side": "target"},
            ],
        }],
        "treaties": [
            {"first": 5, "second": 1, "first_name": "法兰西", "second_name": "大不列颠", "articles": []},
            {"first": 5, "second": 21, "first_name": "法兰西", "second_name": "比利时",
             "articles": [{"article": "trade_privilege"}]},
        ],
        "pacts": [
            {"action": "rivalry", "first": 5, "second": 1, "first_name": "法兰西", "second_name": "大不列颠"},
            {"action": "expel_diplomats", "first": 5, "second": 6, "first_name": "法兰西", "second_name": "普鲁士"},
        ],
        "powers": [
            {"id": 1, "name": "大不列颠", "definition": "GBR", "is_player": False},
            {"id": 9, "name": "奥地利", "definition": "AUS", "is_player": False},
            {"id": 219, "name": "东印度公司", "definition": "BIC", "is_player": False},
            {"id": 6, "name": "普鲁士", "definition": "PRU", "is_player": False},
        ],
    }

    # 4a. 选州 200 次绝不落入未整合殖民地
    rnd = random.Random(42)
    for _ in range(200):
        st = js._pick_state(snap, rnd=rnd, prefer_capital=True, capital_id=456,
                            state_weights={456: 20, 449: 15})
        check(st["id"] in (456, 449), f"选州落入未整合殖民地: {st}")

    # 4b. 选建筑彻底排除自给/容器/空壳建筑
    b_index = {449: [1, 2, 3, 4, 5, 6]}
    b_objs = {
        1: {"building": "building_subsistence_pasture", "levels": 50},
        2: {"building": "building_subsistence_farm", "levels": 50},
        3: {"building": "building_manor_house", "levels": 40},
        4: {"building": "building_urban_center", "levels": 10},
        5: {"building": "building_textile_mill", "levels": 0},
        6: {"building": "building_steel_mill", "levels": 5},
    }
    for _ in range(100):
        nm, bid, bt = js._pick_building(b"", 449, rnd=rnd, buildings_index=b_index, building_objs=b_objs)
        check(bt == "building_steel_mill" and bid == 6, f"选建筑未排除自给/容器/空壳: {(nm, bid, bt)}")

    # 4c. 接见使节严禁宿敌、交战国、驱逐外交官国、本国附庸与他国附庸
    for _ in range(50):
        fnm, topic = js._pick_envoy_country(snap, rnd, all_subject_ids={88, 219}, player_id=5)
        check(fnm == "比利时", f"接见使节选中了禁用国: {fnm}")
        check("通商" in topic, f"条约主题未识别: {topic}")

    # 4d. 全部对象都在黑名单时返回空串 (绝不回退宿敌/附庸)
    snap_isolated = dict(snap, treaties=[])
    fnm2, _ = js._pick_envoy_country(snap_isolated, rnd, all_subject_ids={88, 219}, player_id=5)
    check(fnm2 == "", f"四面树敌时仍错误选中使节国: {fnm2}")

    # 4e. 危机处置活动 (破产当年) 正常生成
    snap_bk = dict(snap, bankruptcy={"declared_this_year": True, "start_date": "1846.8.18"})
    hit_crisis = False
    for yr in range(1840, 1860):
        s_y = dict(snap_bk, year=yr)
        txt, kind, _ = js._assemble_ruler_activity(
            b"", s_y, 5, buildings_index={456: [10, 11], 449: [6, 12]},
            building_objs={
                6: {"building": "building_steel_mill", "levels": 5},
                10: {"building": "building_railway", "levels": 3},
                11: {"building": "building_university", "levels": 5},
                12: {"building": "building_barrack", "levels": 10},
            },
            capital_id=456, all_subject_ids={88, 219},
            chars={777: {"name": "欧仁·施奈德"}},
            companies_db={1: {"country": 5, "ceo": 777, "company_type": "company_schneider_creusot"}},
        )
        check(txt and "殖民地" not in txt and "自给" not in txt and "大不列颠" not in txt and "东印度" not in txt,
              f"元首活动出现禁项 (year={yr}): {txt}")
        if kind == "crisis_council":
            hit_crisis = True
    check(hit_crisis, "破产当年 20 次抽样未触发 crisis_council 危机处置活动")


def test_coup_extraction_and_rendering():
    print("[5] test_coup_extraction_and_rendering")
    import magazine as mag

    # 5a. 政变成功 (30 个月倒计时: 1848.3.26 -> 1850.9.25) + 发动集团匹配
    c_succ = {
        "timed_modifiers": {"modifiers": [
            {"modifier": "modifier_government_recently_couped",
             "start_date": "1848.3.26", "end_date": "1850.9.25", "decay": "linear"},
        ]},
    }
    igs_succ = [
        {"name": "军队", "definition": "ig_armed_forces", "leader_name": "弗里德里希·冯·弗兰格尔",
         "coup_modifiers": [{"modifier": "modifier_successful_coup",
                             "start_date": "1848.3.26", "end_date": "1850.9.25"}]},
    ]
    cp_1849 = js._extract_country_coup(c_succ, interest_groups=igs_succ, save_date="1849.1.1")
    check(cp_1849 and cp_1849["occurred_this_year"] is True and cp_1849["outcome"] == "succeeded",
          f"政变当年提取异常: {cp_1849}")
    check(cp_1849.get("instigator_ig") == "军队" and "弗兰格尔" in (cp_1849.get("instigator_leader") or ""),
          f"政变发动势力未匹配: {cp_1849}")

    # 次年 (1850.1.1): 仍在 30 个月期内 (active=True), 但距 start_date > 365 天, 不再重复当成本年新闻
    cp_1850 = js._extract_country_coup(c_succ, interest_groups=igs_succ, save_date="1850.1.1")
    check(cp_1850 and cp_1850["active"] is True and cp_1850["occurred_this_year"] is False,
          f"政变次年去重异常: {cp_1850}")

    # 5b. 政变未遂/挫败 (国家 coup_resisted 与 仅 IG failed_coup 两种路径)
    c_resisted = {"timed_modifiers": {"modifiers": [
        {"modifier": "coup_resisted", "start_date": "1848.2.27", "end_date": "1850.8.29"},
    ]}}
    cp_fail1 = js._extract_country_coup(c_resisted, save_date="1849.1.1")
    check(cp_fail1 and cp_fail1["occurred_this_year"] is True and cp_fail1["outcome"] == "failed",
          f"coup_resisted 提取异常: {cp_fail1}")

    igs_fail = [{"name": "地主", "definition": "ig_landowners", "leader_name": "容克首领",
                 "coup_modifiers": [{"modifier": "modifier_super_failed_coup",
                                     "start_date": "1848.6.10", "end_date": "1853.6.10"}]}]
    cp_fail2 = js._extract_country_coup({}, interest_groups=igs_fail, save_date="1849.1.1")
    check(cp_fail2 and cp_fail2["occurred_this_year"] is True and cp_fail2["outcome"] == "failed"
          and cp_fail2.get("instigator_ig") == "地主",
          f"IG 侧政变失败提取异常: {cp_fail2}")

    # 5c. 报纸头版/政界/列强外交 + 杂志《庙堂与门庭》联动 + prompt_engine 信号
    d_cp = _sample_france_data(
        coup=cp_1849,
        powers=[
            {"id": 5, "name": "法兰西", "definition": "FRA", "is_player": True, "war": False},
            {"id": 6, "name": "普鲁士", "definition": "PRU", "is_player": False, "war": False,
             "coup": {"active": True, "occurred_this_year": True, "outcome": "succeeded",
                      "start_date": "1848.3.26", "end_date": "1850.9.25"}},
        ],
    )
    ov = journal.render_overview(d_cp)
    po = journal.render_politics(d_cp)
    dp = journal.render_diplo(d_cp)
    check("1848年3月26日" in ov and "政变" in ov and "弗兰格尔" in ov, f"头版缺政变: {ov}")
    check("1848年3月26日" in po and "本年政变" in po and "军队" in po, f"政界缺政变: {po}")
    check("国际政局异动（政变通报）" in dp and "普鲁士" in dp, f"外交缺列强政变: {dp}")

    dec = mag._facts_decrees({}, d_cp)
    reg = mag._facts_regime({}, d_cp)
    check("本年政变" in dec and "本年政变" in reg, f"杂志庙堂与门庭缺政变: {dec}\n{reg}")

    sig_po = pe.extract_newspaper_signals("politics", d_cp, {}, po)
    check(sig_po["has_coup_new"] is True and sig_po["coup_outcome"] == "succeeded",
          f"prompt_engine 未识别政变信号: {sig_po}")
    brief_po = pe.compose_newspaper_brief("politics", sig_po, {})["brief"]
    check("政变" in brief_po, f"政界 brief 缺政变引导: {brief_po}")

    # 次年 (occurred_this_year=False): 各板块不再提政变
    d_old_cp = _sample_france_data(coup=cp_1850)
    check("政变" not in journal.render_overview(d_old_cp), "次年头版不应重复报道政变")
    check("政变" not in journal.render_politics(d_old_cp), "次年政界不应重复报道政变")
    check("政变" not in mag._facts_decrees({}, d_old_cp), "次年杂志不应重复报道政变")


def main():
    test_bankruptcy_extraction_and_rendering()
    test_headline_no_parliament()
    test_great_powers_and_diplo_expansion()
    test_ruler_activity_fixes_and_expansion()
    test_coup_extraction_and_rendering()
    print("\n全部通过 (破产联动 / 头版去议会 / 列强修复与外交扩充 / 元首活动修复与扩展 / 政变提取与渲染)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
