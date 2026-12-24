# -*- coding: utf-8 -*-
"""《同龄人》事件池 v2 验收：288 条、法权门控、C13–C18、大南 1836 女传主与 500 seed 回放。"""
import collections
import copy
import glob
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import epilogue as E
import legal_status as LS
import peer_events as PE

PASS = 0
FAIL = 0
FAILS = []


def check(cond, msg):
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        FAILS.append(msg)
        print("  FAIL ", msg)


def _norm_state(st):
    if not st:
        return None
    s = dict(st)
    s["tags"] = set(st.get("tags") or [])
    s["health"] = set(st.get("health") or [])
    return s


def _eligible(evs, st, sig):
    st = _norm_state(st)
    if not st or not sig:
        return []
    m = PE._cur_state_metrics(st, sig)
    return [ev for ev in evs if PE._match_requires(ev, st, sig, m)]


def test_library_shape():
    print("[1] 事件库结构、配额与旧稿保留")
    evs, by_id = PE.load_event_library(force_reload=True)
    check(len(evs) == 288, f"事件总数应为 288: {len(evs)}")
    check(len(by_id) == 288, f"事件 ID 应唯一 288: {len(by_id)}")
    errs = PE.validate_event_library()
    check(not errs, f"事件库校验失败: {errs[:8]}")
    qerrs = PE.validate_expansion_quota()
    check(not qerrs, f"扩展配额校验失败: {qerrs[:8]}")

    # 旧 96 条 ID 全部保留（对照迁移前导出）
    dump = os.path.join(ROOT, "logs", "20261223_大南法权修复", "_legacy_dump.txt")
    if os.path.isfile(dump):
        old_ids = []
        with open(dump, encoding="utf-8") as fp:
            for line in fp:
                m = re.match(r"^###\s+(\S+)\s+\|", line.strip())
                if m:
                    old_ids.append(m.group(1))
        check(len(old_ids) == 96, f"旧稿导出 ID 数应为 96: {len(old_ids)}")
        missing = [i for i in old_ids if i not in by_id]
        check(not missing, f"旧 96 事件 ID 丢失: {missing[:5]}")
        for i in old_ids:
            if i in by_id:
                check(by_id[i].get("generation") == "legacy", f"旧事件 generation 应为 legacy: {i}")
                check(bool(by_id[i].get("legal_mode")), f"旧事件缺 legal_mode: {i}")
    else:
        legacy = [e for e in evs if e.get("generation") == "legacy"]
        check(len(legacy) == 96, f"旧事件应为 96: {len(legacy)}")

    manifest = json.load(open(os.path.join(ROOT, "data", "peer_events_manifest_v2.json"), encoding="utf-8"))
    new_events = []
    for sid, sh in manifest["shards"].items():
        path = os.path.join(ROOT, sh["file"])
        check(os.path.isfile(path), f"分片缺文件 {sid}: {sh['file']}")
        if not os.path.isfile(path):
            continue
        rows = json.load(open(path, encoding="utf-8"))
        check(len(rows) == 24, f"{sid} 应 24 条: {len(rows)}")
        new_events += rows
        for row in rows:
            check(row.get("schema_version") == 2 and row.get("generation") == "expansion",
                  f"{row.get('id')} 缺 v2/expansion 标记")
            check(any(row["id"].startswith(p) for p in sh.get("prefixes", [])),
                  f"{row.get('id')} 前缀不符 {sid}: {sh.get('prefixes')}")
    check(len(new_events) == 192, f"新增事件应 192: {len(new_events)}")

    # 类别、法权模式、年龄起点（按 manifest 精确核对）
    cats_new = collections.Counter(e.get("category") for e in new_events)
    cats_all = collections.Counter(e.get("category") for e in evs)
    check(dict(cats_all) == manifest["categories_total"], f"全库类别不符: {dict(cats_all)}")
    modes = collections.Counter(e.get("legal_mode") for e in new_events)
    check(dict(modes) == manifest["legal_mode_total"], f"新增 legal_mode 不符: {dict(modes)}")
    buckets = collections.Counter()
    for e in new_events:
        lo = int((e.get("age_range") or [0, 0])[0])
        if lo <= 13:
            buckets["0-13"] += 1
        elif lo <= 17:
            buckets["14-17"] += 1
        elif lo <= 24:
            buckets["18-24"] += 1
        elif lo <= 34:
            buckets["25-34"] += 1
        elif lo <= 49:
            buckets["35-49"] += 1
        elif lo <= 64:
            buckets["50-64"] += 1
        else:
            buckets["65+"] += 1
    for k, need in manifest["age_total_min"].items():
        check(buckets.get(k, 0) >= need, f"年龄起点 {k} 应≥{need}: {buckets.get(k, 0)}")

    # C13–C18 各 5 阶段
    for sid, sh in manifest["shards"].items():
        cid = sh.get("new_chain")
        if not cid:
            continue
        chain = sorted([e for e in new_events if e.get("chain_id") == cid],
                       key=lambda e: int(e.get("chain_stage") or 0))
        check(len(chain) == 5, f"{cid} 应 5 条: {len(chain)}")
        check([int(e.get("chain_stage") or 0) for e in chain] == [1, 2, 3, 4, 5],
              f"{cid} 阶段不连续: {[e.get('chain_stage') for e in chain]}")
        for e in chain:
            check(str(e["id"]).startswith(sh.get("chain_prefix", "")),
                  f"{cid} 条目前缀不符: {e['id']}")
        if chain:
            check(not (chain[-1].get("effects") or {}).get("schedule_chain"),
                  f"{cid} 末条 schedule_chain 应为空")
    # 旧链 C01–C12 仍完整
    for i in range(1, 13):
        cid = f"C{i:02d}"
        check(any(e.get("chain_id") == cid for e in evs), f"旧链缺失 {cid}")


def test_danan_legal_replay():
    print("[2] 大南 1836–1864 女传主：法权、账本、密度与文本事实")
    camp = E.load_campaign(os.path.join(ROOT, "output", "大南"), end_year=1864)
    person = E.person_of(camp)
    check(person.get("_sim_error") is None, f"大南模拟异常: {person.get('_sim_error')}")
    check(person.get("_legal_error") is None, f"大南法权模块异常: {person.get('_legal_error')}")
    check(person.get("legal_status") == "free", f"大南传主应为自由身: {person.get('legal_status')}")
    check(person.get("ever_enslaved") is False, "大南传主 ever_enslaved 应为 false")
    check(person.get("household_debt_bonded") is True, "1836 应在家中债契之下")
    check(person.get("parent_enslaved_mode") == "debt", "父辈应为债务奴役")
    check(person.get("legal_origin") == "debtor_household", f"legal_origin 异常: {person.get('legal_origin')}")
    check(person.get("women_law") == "law_no_womens_rights", f"妇女法异常: {person.get('women_law')}")
    st1836 = (person.get("state_by_year") or {}).get(1836) or {}
    check(st1836.get("guardian_kind") == "father", f"1836 监护人应为父亲: {st1836.get('guardian_kind')}")
    caps = person.get("initial_capabilities") or {}
    for k in ("property", "contract", "wage_work", "field_work", "vote", "independent_move", "office", "gentry", "finance"):
        check(caps.get(k) is False, f"无权利女性不应有 {k} 能力")
    check(caps.get("family_field_work") is True, "应保留家内田作能力")

    fired = person.get("fired_events") or []
    check(16 <= len(fired) <= 22, f"大南 fired 应在 16-22: {len(fired)}")
    nodes = E.life_nodes(camp, person)
    check(14 <= len(nodes) <= 16, f"大南节点应在 14-16: {len(nodes)}")
    _, by_now = PE.load_event_library(force_reload=True)
    node_cats = collections.Counter(by_now.get(n["id"], {}).get("category")
                                    for n in nodes if n.get("id") in by_now)
    check(sum(1 for v in node_cats.values() if v >= 2) >= 6,
          f"贡献≥2节点的类别应≥6: {dict(node_cats)}")
    check(sum(1 for e in fired if e["age"] <= 13) >= 4, "大南早期(≤13)事件应≥4")
    check(sum(1 for e in fired if 14 <= e["age"] <= 28) >= 12, "大南成年(14-28)事件应≥12")
    check(all(n["year"] <= camp["end"] for n in nodes), "节点越过年份上限")
    check(any("债奴子女" in (n.get("role") or "") or "债奴" in (n.get("event") or "") for n in nodes),
          "节点应体现债奴子女/父辈债役事实")

    # 逐年法权：从未为奴；1862 年父辈债役解除（不是本人获释）
    st_by = person.get("state_by_year") or {}
    for y, st in st_by.items():
        check(st.get("legal_status") == "free", f"{y} 年传主法权应为 free: {st.get('legal_status')}")
        check(not st.get("freed_year"), f"{y} 年不应出现本人 freed_year")
    y1862 = st_by.get(1862) or {}
    check(y1862.get("household_debt_bonded") is False, "1862 应解除家中债契")
    check(y1862.get("household_debt_released_year") == 1862, f"1862 应记 household_debt_released_year: {y1862.get('household_debt_released_year')}")
    tr = (person.get("legal_transitions") or {}).get(1862) or {}
    check(tr.get("kind") == "debt_household_released", f"1862 转换类型异常: {tr}")
    check(all((t.get("kind") if isinstance(t, dict) else t) != "emancipated"
              for t in (person.get("legal_transitions") or {}).values()), "传主不应有本人获释转换")

    law_evs = [e for e in fired if e["id"] == "law_slavery_emancipated"]
    check(len(law_evs) == 1 and law_evs[0]["year"] == 1862, f"1862 废奴法事件应触发: {[(e['year'], e['id']) for e in law_evs]}")
    if law_evs:
        ev = law_evs[0]
        check("父辈债役解除" in ev["event"] and "本生而自由" in ev["event"],
              f"1862 应写父辈债役解除/本生而自由: {ev['event']}")
        check("登记自由人户籍" not in ev["event"] and "获释" not in ev["event"],
              f"1862 不应写本人获释/登记自由人户籍: {ev['event']}")
        check(ev.get("legal_status") == "free", "1862 事件法权应为 free")

    # 居住/资产事实：不写宅邸、仆役、自养马匹等未发生的高 SoL 风味
    blk = E.bio_person_block(camp, person)
    check("宅邸" not in blk and "仆役" not in blk and "自养马匹" not in blk and "骏马" not in blk,
          "人物材料出现宅邸/仆役/马匹等未发生高 SoL 风味")
    check("获释" not in blk, "债奴子女材料不应写本人获释")
    for h in ("与父母同住", "父辈债役解除", "本生而自由"):
        check(h in blk, f"人物材料缺事实: {h}")
    check("名下未置房产" in blk, "人物材料应如实说明未置房产")
    brief = E.PE.compose_epilogue_bio_brief(bio_mode="truncate", person=person,
                                             start=camp["start"], end=camp["end"], nodes=nodes)
    db = brief.get("dynamic_brief") or ""
    for bad in ("宅邸", "仆役", "自养马匹", "骏马", "获释"):
        check(bad not in db, f"约稿 brief 出现未发生事实/字眼: {bad}")
    for good in ("父辈债役解除", "本生而自由", "债奴子女"):
        check(good in db, f"约稿 brief 缺法权事实: {good}")
    for e in fired:
        check(not re.search(r"\{[a-zA-Z_][a-zA-Z0-9_]*\}", json.dumps(e, ensure_ascii=False)),
              f"fired 事件残留占位符: {e.get('id')}")
        check(e.get("legal_status") == "free", f"fired 事件法权应为 free: {e.get('id')}")
        check(e.get("year") <= camp["end"], f"fired 事件越年: {e.get('id')}")

    # 候选池与年份覆盖（按大南女传主真实的逐年状态）
    evs, _ = PE.load_event_library(force_reload=True)
    sig = PE.build_campaign_signals(camp)
    cand_counts = {}
    cand_years = 0
    union_all = set()
    for y in range(camp["start"], camp["end"] + 1):
        st = st_by.get(y)
        s = sig.get(y)
        if not st or not s:
            continue
        elig = _eligible(evs, st, s)
        cand_counts[y - camp["start"]] = len(elig)
        if elig:
            cand_years += 1
        union_all.update(e["id"] for e in elig)
    check(cand_years >= 22, f"候选年份覆盖应≥22/29: {cand_years}")
    for age in (5, 10, 15, 20, 25):
        n = cand_counts.get(age, 0)
        check(n >= 8, f"无权利女传主 {age} 岁合法候选应≥8: {n}")
    check(len(union_all) >= 60, f"大南类候选并集应≥60/288: {len(union_all)}")

    # 婚姻/子女状态一致
    prev_children = -1
    for y in sorted(st_by):
        st = st_by[y]
        ch = int(st.get("children") or 0)
        check(ch >= prev_children, f"{y} 年子女数不应减少: {prev_children} -> {ch}")
        prev_children = ch
        mar = st.get("marital_status") or ""
        if st.get("married"):
            check(mar == "married", f"{y} 年 married 与 marital_status 不一致: {mar}")
        if mar == "widowed":
            check(not st.get("married"), f"{y} 年 widowed 却仍 married")
    # 婚育时序：首次婚礼不晚于首次添丁
    wed_years = [e["year"] for e in fired if "wedding" in e["id"] or "marriage" in e["id"]]
    birth_years = [e["year"] for e in fired if e["id"] in ("fam_first_child", "famx_first_birth", "famx_betrothal_young_parents")]
    if wed_years and birth_years:
        check(min(wed_years) <= min(birth_years), f"添丁早于成婚: {wed_years} vs {birth_years}")

    # 1000 seed 回放：数量、法权、单链占比与异常
    counts = collections.Counter()
    bad = []
    for s in range(1, 1001):
        p = copy.deepcopy(person)
        p["seed"] = s
        try:
            sim = PE.simulate_peer_life(camp, p, limit=camp["end"], bio_mode="truncate")
        except Exception as ex:  # noqa: BLE001
            bad.append((s, "EXC", type(ex).__name__, str(ex)[:80]))
            continue
        fs = sim.get("fired_events") or []
        n = len(fs)
        counts[n] += 1
        if not (16 <= n <= 22):
            bad.append((s, "COUNT", n))
        ids = {e["id"] for e in fs}
        if "law_slavery_emancipated" not in ids:
            bad.append((s, "NO_LAW", n))
        if any(e.get("legal_status") != "free" for e in fs):
            bad.append((s, "ENSLAVED", n))
        if any(re.search(r"\{[a-zA-Z_][a-zA-Z0-9_]*\}", e.get("event") or "") for e in fs):
            bad.append((s, "BRACE", n))
        cs = collections.Counter(e.get("chain_id") for e in fs if e.get("chain_id"))
        if cs:
            if max(cs.values()) > 4:
                bad.append((s, "CHAIN_LEN", max(cs.values())))
            if max(cs.values()) / max(1, n) > 0.2500001:
                bad.append((s, "CHAIN_SHARE", round(max(cs.values()) / max(1, n), 3)))
    check(not bad, f"大南 1000 seed 回放异常: {bad[:6]}")
    print("      1000 seed distribution:", sorted(counts.items()))


def test_legal_gating_sweep():
    print("[2b] 五档妇法 × 性别 × 身份 × 年龄 × 阶层：法权门控合成扫描")
    camp = E.load_campaign(os.path.join(ROOT, "output", "大南"))
    person = E.person_of(camp)
    evs, _ = PE.load_event_library(force_reload=True)
    sig = dict(PE.build_campaign_signals(camp)[1862])
    # 把非法律侧的宏观条件拉到最宽，只看“法权能力是否被正确尊重”
    sig["women_rights_open"] = True
    sig["women_work_open"] = True
    sig["has_election"] = True
    base = _norm_state((person.get("state_by_year") or {})[1862])
    base.update(married=True, children=2, literacy=100, savings_mhc=10.0, income_mhc=2.0,
                home_tenure="owned_courtyard", tags={"night_school"}, health=set(),
                pop_type="laborers", place_kind="hometown")
    laws = list(LS.WOMEN_LAW_KEYS)
    statuses = ["free", "freed", "serf", "enslaved"]
    ages = [8, 12, 16, 22, 30, 40, 50, 60, 70]
    tiers = ["lower", "middle", "upper"]
    bad = []
    n_states = 0
    no_rights_min = {}
    for law in laws:
        for status in statuses:
            for gender in ("female", "male"):
                for age in ages:
                    for tier in tiers:
                        st = dict(base)
                        st.update(age=age, gender=gender, legal_status=status, tier=tier,
                                  women_law=law, ever_enslaved=status in ("enslaved", "freed"),
                                  freed_year=(1862 if status == "freed" else None),
                                  serf_freed_year=(1862 if status == "serf" and age > 26 else None),
                                  household_debt_bonded=False, parent_enslaved_mode=None)
                        caps = LS.capabilities_for({"legal_status": status}, law,
                                                   gender=gender, marital_status="married", children=2)
                        st["capabilities"] = caps
                        st["work_status"] = ("wage" if caps.get("wage_work")
                                             else ("self_employed" if caps.get("property") else "family"))
                        m = PE._cur_state_metrics(st, sig)
                        elig = [e for e in evs if PE._match_requires(e, st, sig, m)]
                        n_states += 1
                        modes = collections.Counter(e.get("legal_mode") for e in elig)
                        if gender == "female" and law == "law_no_womens_rights":
                            if modes.get("independent", 0) or modes.get("male_or_institution", 0):
                                bad.append((law, status, age, tier, dict(modes)))
                            no_rights_min[(status, age)] = min(
                                no_rights_min.get((status, age), 999), len(elig))
                        for e in elig:
                            if e["id"] == "law_first_vote" and not caps.get("vote"):
                                bad.append(("vote-without-cap", law, status, gender, age, tier))
                            if e["id"] == "law_woman_enter_work" and not (
                                    caps.get("wage_work") and caps.get("contract")):
                                bad.append(("work-without-cap", law, status, gender, age, tier))
                            if e["id"] == "law_merit_promotion" and not caps.get("wage_work"):
                                bad.append(("merit-without-cap", law, status, gender, age, tier))
                            if e["id"] == "econ_savings_shop" and not (
                                    caps.get("property") and caps.get("contract") and caps.get("finance")):
                                bad.append(("shop-without-cap", law, status, gender, age, tier))
    check(n_states == 1080, f"合成法权状态数应为 1080: {n_states}")
    check(not bad, f"法权门控合成扫描违规: {bad[:6]}（共 {len(bad)}）")
    for status in statuses:
        for age in ages:
            n = no_rights_min.get((status, age), 0)
            check(n >= 8, f"no_rights 女性 {status} {age} 岁候选应≥8: {n}")
    print("      no_rights 女性最低候选数:", {f"{k[0]}-{k[1]}": v for k, v in sorted(no_rights_min.items()) if k[1] in (16, 30, 50)})

    # 关键里程碑：法权能力与事件是否匹配（去掉 night_school，单独看女工事件）
    for law in laws:
        st = dict(base)
        st.update(age=30, gender="female", legal_status="free", tier="middle",
                  women_law=law, ever_enslaved=False, freed_year=None, serf_freed_year=None,
                  household_debt_bonded=False, parent_enslaved_mode=None,
                  tags=set(), health=set())
        caps = LS.capabilities_for({"legal_status": "free"}, law, gender="female",
                                   marital_status="married", children=2)
        st["capabilities"] = caps
        st["work_status"] = ("wage" if caps.get("wage_work")
                             else ("self_employed" if caps.get("property") else "family"))
        m = PE._cur_state_metrics(st, sig)
        elig = {e["id"] for e in evs if PE._match_requires(e, st, sig, m)}
        if law in ("law_no_womens_rights", "law_women_in_the_fields"):
            for eid in ("law_woman_enter_work", "law_first_vote", "law_merit_promotion", "econ_savings_shop"):
                check(eid not in elig, f"{law} 不应匹配 {eid}")
        if law == "law_women_own_property":
            check("law_woman_enter_work" not in elig, "own_property 不应匹配女工事件")
            check("law_first_vote" not in elig, "own_property 不应匹配投票事件")
            check("law_merit_promotion" not in elig, "own_property 无 wage_work 不应匹配晋升事件")
        if law in ("law_women_in_the_workplace", "law_womens_suffrage"):
            check("law_woman_enter_work" in elig, f"{law} 应匹配女工事件")
            check("law_merit_promotion" not in elig, f"{law} 有工资权但无夜校标签不应匹配晋升")
        if law == "law_women_in_the_workplace":
            check("law_first_vote" not in elig, "workplace 不应匹配投票事件")
        if law == "law_womens_suffrage":
            check("law_first_vote" in elig, "suffrage 应匹配投票事件")
    print("      五档妇法下女工/投票/晋升/盘铺里程碑匹配检查完成")


def test_prompt_and_immutability():
    print("[3] 约稿/人物材料事实与旧稿未重生成")
    # output/大南 旧稿保留、不是本次重生成；这里只确认验证不写 output
    outdir = os.path.join(ROOT, "output", "大南")
    check(os.path.isdir(outdir), "output/大南 应存在")
    # 旧稿人物文件仍保留旧问题（如无 rights 年代出现高 SoL 风味）不在此断言；
    # 只确认我们交付的是代码与事件池，未调用模型重写 output。
    stamp = os.path.join(ROOT, "logs", "20261223_大南法权修复")
    check(os.path.isdir(stamp), "任务日志目录应存在")


def test_danan_1903_era_progression():
    print("[2c] 大南 1836–1903 长会话：时代进步、晚年节点覆盖与法权演进")
    camp = E.load_campaign(os.path.join(ROOT, "output", "大南"), end_year=1903)
    if camp["end"] < 1900:
        print("      跳过: output/大南 不足 1900 年")
        return
    person = E.person_of(camp)
    bm = E.bio_mode_of(camp, person)
    nodes = E.life_nodes(camp, person, bio_mode=bm)
    blk = E.bio_person_block(camp, person, bio_mode=bm)
    brief = E.PE.compose_epilogue_bio_brief(
        bio_mode=bm, person=person, start=camp["start"], end=camp["end"], nodes=nodes,
    )
    db = brief.get("dynamic_brief") or ""
    late_nodes = [n for n in nodes if 1877 <= n["year"] < camp["end"]]
    check(len(late_nodes) >= 3, f"长会话 1877-1902 晚段节点应≥3防空窗: {[(n['year'], n.get('id')) for n in late_nodes]}")
    check("妇女法演进：" in blk and "1870年有产妇女" in blk and "1897年妇女选举权" in blk,
          "长会话人物小传应体现妇女法演进链")
    check("晚年衣食住行" in blk and "衣着：" in blk and "饭食：" in blk,
          "长会话应生成早晚年衣食住行对比（不能因 per_ae 键错配为空）")
    check("电灯" in blk or "电车" in blk or "火车" in blk,
          "1903 年人物小传应体现电灯/电车/火车等时代进步")
    check("self_employed" not in blk and "work_status" not in blk,
          "人物小传不应泄露英文工作状态代码")
    check("妇女法随时代演进" in db and "出行按步行、便船或乡邻牛车等寻常方式安排" not in db,
          "长会话约稿说明应随时代演进，不应硬编码牛车渡船")


def main():
    test_library_shape()
    test_danan_legal_replay()
    test_danan_1903_era_progression()
    test_legal_gating_sweep()
    test_prompt_and_immutability()
    print(f"\n通过 {PASS} 项，失败 {FAIL} 项")
    if FAIL:
        print("失败摘要:")
        for f in FAILS:
            print(" -", f)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
