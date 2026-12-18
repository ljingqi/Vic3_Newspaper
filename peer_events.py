# -*- coding: utf-8 -*-
"""《同龄人》生命事件库与逐年确定性状态机引擎 (peer_events.py)

借鉴 1in8b.life 的核心机制（真实统计驱动抽签 + 持久化个人状态 + 多阶段连锁事件链），
严格遵守 prompt-last（程序优先）与 no-negative-prompts（零负向提示词）铁律：
  1. build_campaign_signals(camp): 离线汇总逐年真实战役信号（战事/内战/殖民地/失地/
     附属脱幅/城市化/铁路/电车/跨州移民/破产/通胀/股市/兼并/污染/荒废/疫病/运动/法律/科技）；
  2. load_event_library(): 加载 data/peer_events/*.json 并提供 Schema/占位符白名单校验；
  3. simulate_peer_life(camp, person, limit, ...): 确定性哈希种子逐年演化 PeerState
     （居住地、职业、阶层、SoL、身体伤残、家庭生死、身份标签、连锁事件队列）；
  4. compose_life_nodes(...): 骨架槽位（支持 ±1–2 岁错峰避让）+ 命运事件槽位协同编排，
     彻底根治同年覆写与地域锁死，并与 epilogue._peer_living_at 联动刷新衣食住行。
"""
import glob
import hashlib
import json
import math
import os
import re

import journal as J

EVENTS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "peer_events")

ALLOWED_PLACEHOLDERS = frozenset({
    "year", "age", "from_place", "to_place", "cur_place", "cur_state", "home_place",
    "enemy", "war_summary", "colony_name", "colony_loss_reason", "role", "workplace",
    "job_verb", "law_name", "tech_name", "company_name", "merger_desc", "movement_name",
    "disease_name", "inflation_text", "stock_text", "living_diff", "new_govt", "capital",
    "birth_rate_text", "death_rate_text",
})

ALLOWED_MACRO_KEYS = frozenset({
    "player_war_active", "player_war_ended", "civil_war_active", "min_war_dead",
    "has_colony_target", "colony_lost_or_independent", "colony_incorporated",
    "any_state_lost", "any_subject_lost", "has_higher_urban_state", "min_target_urban_lv",
    "has_emigration", "capital_moved", "bankruptcy_active", "bankruptcy_declared",
    "min_inflation", "max_inflation", "stock_open", "min_stock_chg", "max_stock_chg",
    "has_company_merger", "epidemic_active", "min_pollution", "min_devastation",
    "min_radicals", "min_loyalists", "has_movement", "regime_changed", "has_election",
    "has_rail", "has_tram", "has_harvest_disaster", "any_laws", "exclude_laws",
    "enacted_any", "any_techs", "new_techs_any", "any_decrees", "women_rights_open",
    "min_death_rate", "min_hazard", "min_sol_ratio", "max_sol_ratio",
})

_PLACEHOLDER_RE = re.compile(r"\{([a-zA-Z0-9_]+)\}")
_EVENTS_CACHE = None

_TIER_ORDER = ("lower", "middle", "upper")
_TIER_FACTOR = {"lower": 0.85, "middle": 1.28, "upper": 1.95}
_TIER_FLOOR = {"lower": 1.0, "middle": 8.0, "upper": 18.0}

_ROLE_KIND_POP = {
    "soldier": ("soldiers", "军人"),
    "officer": ("officers", "军官"),
    "clerk": ("clerks", "职员"),
    "machinist": ("machinists", "技工"),
    "shopkeeper": ("shopkeepers", "店主"),
    "light_job": ("clerks", "文书差役"),
    "pioneer": ("farmers", "垦殖户"),
    "repatriate": ("laborers", "返乡散工"),
    "laborer": ("laborers", "劳工"),
    "craftsman": ("machinists", "手艺匠人"),
    "unemployed": ("laborers", "待业者"),
}

_HEALTH_LABELS = {
    "missing_leg": "左腿战伤截肢，拄拐行路",
    "missing_arm": "右臂残伤，无力重役",
    "blind_one_eye": "左目失明",
    "chronic_lung": "长年煤烟咳喘",
    "work_scar": "早年工伤留残",
}


def _seed(*parts):
    h = hashlib.md5("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()
    return int(h[:8], 16)


def load_event_library(events_dir=None, force_reload=False):
    """加载 data/peer_events/*.json；返回 (events_list, events_by_id)。"""
    global _EVENTS_CACHE
    d = events_dir or EVENTS_DIR
    if not force_reload and events_dir is None and _EVENTS_CACHE is not None:
        return _EVENTS_CACHE
    events = []
    by_id = {}
    if os.path.isdir(d):
        for path in sorted(glob.glob(os.path.join(d, "*.json"))):
            try:
                with open(path, "r", encoding="utf-8") as fp:
                    rows = json.load(fp)
            except (OSError, ValueError):
                continue
            if not isinstance(rows, list):
                continue
            for ev in rows:
                if not isinstance(ev, dict) or not ev.get("id"):
                    continue
                eid = str(ev["id"])
                if eid in by_id:
                    continue
                events.append(ev)
                by_id[eid] = ev
    res = (events, by_id)
    if events_dir is None:
        _EVENTS_CACHE = res
    return res


def validate_event_library(events=None):
    """离线校验事件库完整性：id 唯一、chain 目标存在、占位符白名单、macro 键白名单、零负向词。"""
    if events is None:
        events, by_id = load_event_library(force_reload=True)
    else:
        by_id = {e["id"]: e for e in events if isinstance(e, dict) and e.get("id")}
    errs = []
    neg_re = re.compile(r"不要|请勿|勿|禁止|避免|切勿|不得|别 |严禁|不可|不再|除非")
    for ev in events:
        eid = ev.get("id", "?")
        for req_k in ("category", "title", "age_range", "node_template"):
            if req_k not in ev:
                errs.append(f"{eid}: 缺少必填键 {req_k}")
        macro = (ev.get("requires") or {}).get("macro") or {}
        for mk in macro:
            if mk not in ALLOWED_MACRO_KEYS:
                errs.append(f"{eid}: 非法 macro 键 {mk}")
        eff = ev.get("effects") or {}
        for ch in (eff.get("schedule_chain") or []):
            nid = ch.get("next_event_id")
            if nid not in by_id:
                errs.append(f"{eid}: schedule_chain 目标不存在 {nid}")
        nt = ev.get("node_template") or {}
        for fld in ("role", "event", "link"):
            txt = str(nt.get(fld) or "")
            for ph in _PLACEHOLDER_RE.findall(txt):
                if ph not in ALLOWED_PLACEHOLDERS:
                    errs.append(f"{eid}.{fld}: 越权占位符 {{{ph}}}")
        for fld in ("brief_cue", "mark_note"):
            txt = str(ev.get(fld) or (eff.get(fld) if fld == "mark_note" else "") or "")
            for ph in _PLACEHOLDER_RE.findall(txt):
                if ph not in ALLOWED_PLACEHOLDERS:
                    errs.append(f"{eid}.{fld}: 越权占位符 {{{ph}}}")
            if fld == "brief_cue" and txt and neg_re.search(txt):
                errs.append(f"{eid}.brief_cue 含负向词: {txt}")
    return errs


# ---------------------------------------------------------------------------
# 一、战役逐年信号差分器
# ---------------------------------------------------------------------------

def _fmt_people(n):
    if not isinstance(n, (int, float)) or n <= 0:
        return "无记录"
    if n >= 1e4:
        return f"{n / 1e4:.2f}万人"
    return f"{n:,.0f}人"


def _join(names, limit=2):
    names = [n for n in (names or []) if n]
    if not names:
        return "敌军"
    if len(names) <= limit:
        return "、".join(names)
    return "、".join(names[:limit]) + f"等 {len(names)} 国"


def build_campaign_signals(camp, urban_loader=None, all_wars_fn=None):
    """把整场战役的 raw/snapshot 事实转为按年索引的信号字典 {year: {...}}。"""
    years = camp.get("years") or []
    facts = camp.get("facts") or {}
    wars = all_wars_fn(camp) if all_wars_fn else []
    avg0 = float((camp.get("first") or {}).get("sol") or 10.0) or 10.0
    signals = {}

    # 预构建每年活跃我方战争 & 结束我方战争
    active_wars_by_y = {}
    ended_wars_by_y = {}
    for w in wars:
        if not w.get("player") or not w.get("start_year"):
            continue
        sy = w["start_year"]
        ey = w.get("peace_year") or w.get("last_year") or camp["end"]
        for wy in range(sy, min(camp["end"], ey) + 1):
            active_wars_by_y.setdefault(wy, []).append(w)
        if ey and ey < camp["end"]:
            ended_wars_by_y.setdefault(ey, []).append(w)
            ended_wars_by_y.setdefault(ey + 1, []).append(w)
        elif w.get("peace_year"):
            ended_wars_by_y.setdefault(w["peace_year"], []).append(w)

    prev_f = None
    for y in years:
        f = facts.get(y) or {}
        u_list = urban_loader(camp, y) if urban_loader else []
        u_by_name = {u["name"]: u for u in u_list if u.get("name")}
        u_by_reg = {u["region"]: u for u in u_list if u.get("region")}

        # 州级明细索引（名称/代码 → 详情）
        sdet = f.get("state_details") or []
        sdet_by_name = {s["name"]: s for s in sdet if s.get("name")}
        sdet_by_code = {s["code"]: s for s in sdet if s.get("code")}

        # 州与附属国年度增减
        sm_a = (prev_f.get("state_map") or {}) if prev_f else {}
        sm_b = f.get("state_map") or {}
        sub_a = (prev_f.get("subject_map") or {}) if prev_f else {}
        sub_b = f.get("subject_map") or {}
        states_gained = [(c, nm) for c, nm in sm_b.items() if prev_f and c not in sm_a]
        states_lost = [(c, nm) for c, nm in sm_a.items() if prev_f and c not in sm_b]
        subjects_lost = [(k, nm) for k, nm in sub_a.items() if prev_f and k not in sub_b]

        # 未整合殖民地州 & 附属国候选目标
        uninc_states = [
            {"kind": "state", "key": s["code"], "name": s["name"], "region": s["code"]}
            for s in sdet if s.get("incorporation", 1.0) < 0.99
        ]
        subject_targets = [
            {"kind": "subject", "key": k, "name": nm, "region": ""}
            for k, nm in sub_b.items() if nm
        ]
        colony_targets = uninc_states + subject_targets

        # 最高城市化州列表（按 urban_lv 降序）
        top_urban = sorted(u_list, key=lambda x: -x.get("urban_lv", 0))
        max_urban = top_urban[0]["urban_lv"] if top_urban else int(f.get("max_urban_lv") or 0)

        # 战争汇总
        ywars = active_wars_by_y.get(y) or []
        top_war = max(ywars, key=lambda w: (w.get("player_dead") or 0, w.get("dead") or 0)) if ywars else None
        civil_active = any(w.get("civil_war") for w in ywars)
        war_dead = max((w.get("player_dead") or 0.0 for w in ywars), default=0.0)

        # 股市 / 通胀 / 破产 / 运动 / 科技增量
        sm = f.get("stock_market") or {}
        pi = f.get("price_index") or {}
        bk = f.get("bankruptcy") or {}
        mergers = [ev.get("desc") for ev in (sm.get("events") or [])
                   if isinstance(ev, dict) and ev.get("type") == "merger" and ev.get("desc")]
        prev_tkeys = set((prev_f or {}).get("tech_keys") or [])
        cur_tkeys = set(f.get("tech_keys") or [])
        new_tkeys = cur_tkeys - prev_tkeys if prev_f else set()
        prev_techs = set((prev_f or {}).get("techs") or [])
        new_techs_zh = [t for t in (f.get("techs") or []) if t not in prev_techs] if prev_f else []

        # 疫病
        epr = f.get("epidemic") or {}
        outbreaks = epr.get("outbreaks") or []

        # 政体/国号/迁都变化
        regime_changed = bool(prev_f and (
            prev_f.get("govt_key") != f.get("govt_key")
            or prev_f.get("full_name") != f.get("full_name")
        ))
        capital_moved = bool(prev_f and f.get("capital") and prev_f.get("capital") != f.get("capital"))

        # 选举是否落在本年
        el = f.get("election") or {}
        has_election = False
        if el.get("date"):
            m_el = re.match(r"^(\d{4})", str(el["date"]))
            if m_el and int(m_el.group(1)) in (y, y - 1):
                if not prev_f or (prev_f.get("election") or {}).get("date") != el["date"]:
                    has_election = True

        # 家庭统计（出生率/死亡率/工伤风险）
        fam = f.get("family") or {}
        avg_sol = float(f.get("sol") or avg0)

        signals[y] = {
            "year": y,
            "avg_sol": avg_sol,
            "sol_ratio": avg_sol / avg0 if avg0 > 0 else 1.0,
            "laws": set(f.get("laws") or ()),
            "enacted": list(f.get("enacted") or ()),
            "repealed": list(f.get("repealed") or ()),
            "tech_keys": cur_tkeys,
            "new_tech_keys": new_tkeys,
            "new_techs_zh": new_techs_zh,
            "women_law": f.get("women_law") or "",
            "women_rights_open": (f.get("women_law") or "") not in ("", "law_no_womens_rights"),
            "free_speech_law": f.get("free_speech_law") or "",
            "player_war_active": bool(ywars),
            "player_war_ended": bool(ended_wars_by_y.get(y)),
            "civil_war_active": civil_active,
            "top_war": top_war,
            "war_player_dead": war_dead,
            "states_gained": states_gained,
            "states_lost": states_lost,
            "subjects_lost": subjects_lost,
            "state_map": sm_b,
            "subject_map": sub_b,
            "sdet_by_name": sdet_by_name,
            "sdet_by_code": sdet_by_code,
            "urban_by_name": u_by_name,
            "urban_by_reg": u_by_reg,
            "top_urban": top_urban,
            "max_urban_lv": max_urban,
            "colony_targets": colony_targets,
            "emigration": list(f.get("emigration") or ()),
            "capital": f.get("capital") or "",
            "capital_moved": capital_moved,
            "regime_changed": regime_changed,
            "govt": f.get("govt") or "",
            "full_name": f.get("full_name") or "",
            "bankruptcy_active": bool(bk.get("active") or bk.get("declared_this_year")),
            "bankruptcy_declared": bool(bk.get("declared_this_year")),
            "inflation": pi.get("inflation"),
            "stock_open": bool(sm.get("open")),
            "stock_idx": sm.get("idx"),
            "stock_chg": sm.get("chg"),
            "companies": list(sm.get("companies") or ()),
            "mergers": mergers,
            "epidemic_active": bool(epr.get("active") and outbreaks),
            "outbreaks": outbreaks,
            "radicals_pct": float(f.get("radicals") or 0.0),
            "loyalists_pct": float(f.get("loyalists") or 0.0),
            "movements": list(f.get("movements") or ()),
            "has_election": has_election,
            "state_decrees": list(f.get("state_decrees") or ()),
            "harvest_conditions": list(f.get("harvest_conditions") or ()),
            "birth_rate": fam.get("birth_rate_pct"),
            "death_rate": fam.get("death_rate_pct"),
            "hazard": fam.get("hazard_excess_pct"),
        }
        prev_f = f
    return signals


# ---------------------------------------------------------------------------
# 二、条件评估器（纯确定性、零 eval）
# ---------------------------------------------------------------------------

def _cur_state_metrics(state, sig):
    """取人物当前所在州的污染/荒废/城市化/铁路/电车实时指标。"""
    st_nm = state.get("state") or ""
    rk = state.get("region_key") or ""
    sdet = sig["sdet_by_code"].get(rk) or sig["sdet_by_name"].get(st_nm) or {}
    ub = sig["urban_by_reg"].get(rk) or sig["urban_by_name"].get(st_nm) or {}
    return {
        "pollution": float(sdet.get("pollution") or 0.0),
        "devastation": float(sdet.get("devastation") or 0.0),
        "incorporation": float(sdet.get("incorporation", 1.0)),
        "urban_lv": int(ub.get("urban_lv") or 0),
        "has_rail": bool(ub.get("rail_key")) or ("railways" in sig["tech_keys"]),
        "has_tram": bool(ub.get("tram")),
    }


def _is_colony_lost(state, sig):
    if state.get("place_kind") != "colony":
        return False
    ck = state.get("colony_key") or ""
    ckind = state.get("colony_kind") or ""
    if ckind == "state":
        return bool(ck and ck not in sig["state_map"])
    if ckind == "subject":
        return bool(ck and ck not in sig["subject_map"])
    return bool(sig["states_lost"] or sig["subjects_lost"])


def _is_colony_incorporated(state, sig):
    if state.get("place_kind") != "colony" or state.get("colony_kind") != "state":
        return False
    ck = state.get("colony_key") or ""
    sdet = sig["sdet_by_code"].get(ck)
    return bool(sdet and sdet.get("incorporation", 0.0) >= 0.99)


def _eval_atom_cond(expr, state, sig, m):
    expr = expr.strip()
    if not expr or expr == "always":
        return True
    if expr.startswith("law_present:"):
        return expr.split(":", 1)[1].strip() in sig["laws"]
    if expr.startswith("law_absent:"):
        return expr.split(":", 1)[1].strip() not in sig["laws"]
    if expr.startswith("tech_present:"):
        return expr.split(":", 1)[1].strip() in sig["tech_keys"]
    if expr.startswith("tag_present:"):
        return expr.split(":", 1)[1].strip() in state["tags"]
    if expr.startswith("tag_absent:"):
        return expr.split(":", 1)[1].strip() not in state["tags"]

    cm = re.match(r"^([a-zA-Z0-9_]+)\s*(>=|<=|>|<)\s*(-?\d+(?:\.\d+)?)$", expr)
    if cm:
        k, op, raw_v = cm.groups()
        rhs = float(raw_v)
        num_map = {
            "war_player_dead": sig["war_player_dead"],
            "inflation": sig["inflation"],
            "stock_chg": sig["stock_chg"],
            "pollution": m["pollution"],
            "devastation": m["devastation"],
            "radicals_pct": sig["radicals_pct"],
            "loyalists_pct": sig["loyalists_pct"],
            "death_rate": sig["death_rate"],
            "hazard": sig["hazard"],
            "urban_lv": m["urban_lv"],
            "target_urban_lv": sig["max_urban_lv"],
            "sol": state["sol"],
            "avg_sol": sig["avg_sol"],
            "age": state["age"],
            "literacy": state["literacy"],
        }
        lhs = num_map.get(k)
        if lhs is None:
            return False
        lhs = float(lhs)
        if op == ">=":
            return lhs >= rhs
        if op == "<=":
            return lhs <= rhs
        if op == ">":
            return lhs > rhs
        return lhs < rhs

    bool_map = {
        "player_war_active": sig["player_war_active"],
        "player_war_ended": sig["player_war_ended"],
        "civil_war_active": sig["civil_war_active"],
        "colony_lost_or_independent": _is_colony_lost(state, sig),
        "colony_incorporated": _is_colony_incorporated(state, sig),
        "any_state_lost": bool(sig["states_lost"]),
        "any_subject_lost": bool(sig["subjects_lost"]),
        "bankruptcy_active": sig["bankruptcy_active"],
        "stock_open": sig["stock_open"],
        "epidemic_active": sig["epidemic_active"],
        "has_rail": m["has_rail"],
        "has_tram": m["has_tram"],
        "has_movement": bool(sig["movements"]),
        "regime_changed": sig["regime_changed"],
        "has_election": sig["has_election"],
        "women_rights_open": sig["women_rights_open"],
        "has_emigration": bool(sig["emigration"]),
        "has_higher_urban_state": sig["max_urban_lv"] >= max(8, m["urban_lv"] + 4),
        "has_colony_target": bool(sig["colony_targets"]),
        "has_company_merger": bool(sig["mergers"]),
        "has_harvest_disaster": bool(sig["harvest_conditions"]),
        "is_literate": state["literacy"] >= 30.0,
        "is_disabled": bool(state["health"] & {"missing_leg", "missing_arm", "blind_one_eye"}),
        "is_married": bool(state["married"]),
    }
    return bool(bool_map.get(expr, False))


def eval_cond(expr, state, sig, m=None):
    """支持 `a and b` / `a or b` 组合的安全布尔条件评估器。"""
    if not expr:
        return True
    m = m or _cur_state_metrics(state, sig)
    for or_part in str(expr).split(" or "):
        and_parts = [p.strip() for p in or_part.split(" and ") if p.strip()]
        if and_parts and all(_eval_atom_cond(ap, state, sig, m) for ap in and_parts):
            return True
    return False


def _match_requires(ev, state, sig, m):
    lo_a, hi_a = ev.get("age_range") or [0, 99]
    if not (lo_a <= state["age"] <= hi_a):
        return False
    req = ev.get("requires") or {}
    if req.get("gender") and state["gender"] not in req["gender"]:
        return False
    if req.get("tiers") and state["tier"] not in req["tiers"]:
        return False
    if req.get("place_kind_in") and state["place_kind"] not in req["place_kind_in"]:
        return False
    if req.get("health_none") and (state["health"] & set(req["health_none"])):
        return False
    if req.get("health_any") and not (state["health"] & set(req["health_any"])):
        return False
    if req.get("tags_all") and not set(req["tags_all"]).issubset(state["tags"]):
        return False
    if req.get("tags_none") and (state["tags"] & set(req["tags_none"])):
        return False
    if req.get("married") is True and not state["married"]:
        return False
    if req.get("married") is False and state["married"]:
        return False
    if req.get("has_children") is True and state["children"] <= 0:
        return False
    if req.get("has_children") is False and state["children"] > 0:
        return False
    if req.get("min_literacy") is not None and state["literacy"] < float(req["min_literacy"]):
        return False

    mac = req.get("macro") or {}
    if mac.get("player_war_active") and not sig["player_war_active"]:
        return False
    if mac.get("player_war_ended") and not sig["player_war_ended"]:
        return False
    if mac.get("civil_war_active") and not sig["civil_war_active"]:
        return False
    if mac.get("min_war_dead") is not None and sig["war_player_dead"] < float(mac["min_war_dead"]):
        return False
    if mac.get("has_colony_target") and not sig["colony_targets"]:
        return False
    if mac.get("colony_lost_or_independent") and not _is_colony_lost(state, sig):
        return False
    if mac.get("colony_incorporated") and not _is_colony_incorporated(state, sig):
        return False
    if mac.get("any_state_lost") and not sig["states_lost"]:
        return False
    if mac.get("any_subject_lost") and not sig["subjects_lost"]:
        return False
    if mac.get("has_higher_urban_state") and sig["max_urban_lv"] < max(8, m["urban_lv"] + 4):
        return False
    if mac.get("min_target_urban_lv") is not None and sig["max_urban_lv"] < int(mac["min_target_urban_lv"]):
        return False
    if mac.get("has_emigration") and not sig["emigration"]:
        return False
    if mac.get("capital_moved") and not sig["capital_moved"]:
        return False
    if mac.get("bankruptcy_active") and not sig["bankruptcy_active"]:
        return False
    if mac.get("bankruptcy_declared") and not sig["bankruptcy_declared"]:
        return False
    if mac.get("min_inflation") is not None:
        if sig["inflation"] is None or sig["inflation"] < float(mac["min_inflation"]):
            return False
    if mac.get("max_inflation") is not None:
        if sig["inflation"] is None or sig["inflation"] > float(mac["max_inflation"]):
            return False
    if mac.get("stock_open") and not sig["stock_open"]:
        return False
    if mac.get("min_stock_chg") is not None:
        if sig["stock_chg"] is None or sig["stock_chg"] < float(mac["min_stock_chg"]):
            return False
    if mac.get("max_stock_chg") is not None:
        if sig["stock_chg"] is None or sig["stock_chg"] > float(mac["max_stock_chg"]):
            return False
    if mac.get("has_company_merger") and not sig["mergers"]:
        return False
    if mac.get("epidemic_active") and not sig["epidemic_active"]:
        return False
    if mac.get("min_pollution") is not None and m["pollution"] < float(mac["min_pollution"]):
        return False
    if mac.get("min_devastation") is not None and m["devastation"] < float(mac["min_devastation"]):
        return False
    if mac.get("min_radicals") is not None and sig["radicals_pct"] < float(mac["min_radicals"]):
        return False
    if mac.get("min_loyalists") is not None and sig["loyalists_pct"] < float(mac["min_loyalists"]):
        return False
    if mac.get("has_movement") and not sig["movements"]:
        return False
    if mac.get("regime_changed") and not sig["regime_changed"]:
        return False
    if mac.get("has_election") and not sig["has_election"]:
        return False
    if mac.get("has_rail") and not m["has_rail"]:
        return False
    if mac.get("has_tram") and not m["has_tram"]:
        return False
    if mac.get("has_harvest_disaster") and not sig["harvest_conditions"]:
        return False
    if mac.get("any_laws") and not (sig["laws"] & set(mac["any_laws"])):
        return False
    if mac.get("exclude_laws") and (sig["laws"] & set(mac["exclude_laws"])):
        return False
    if mac.get("enacted_any") and not (set(sig["enacted"]) & set(mac["enacted_any"])):
        return False
    if mac.get("any_techs") and not (sig["tech_keys"] & set(mac["any_techs"])):
        return False
    if mac.get("new_techs_any") and not (sig["new_tech_keys"] & set(mac["new_techs_any"])):
        return False
    if mac.get("any_decrees"):
        dnames = " ".join(dn for _, dn in sig["state_decrees"])
        if not any(kw in dnames for kw in mac["any_decrees"]):
            return False
    if mac.get("women_rights_open") and not sig["women_rights_open"]:
        return False
    if mac.get("min_death_rate") is not None:
        if sig["death_rate"] is None or float(sig["death_rate"]) < float(mac["min_death_rate"]):
            return False
    if mac.get("min_hazard") is not None:
        if sig["hazard"] is None or float(sig["hazard"]) < float(mac["min_hazard"]):
            return False
    if mac.get("min_sol_ratio") is not None and sig["sol_ratio"] < float(mac["min_sol_ratio"]):
        return False
    if mac.get("max_sol_ratio") is not None and sig["sol_ratio"] > float(mac["max_sol_ratio"]):
        return False
    return True


def _calc_weight(ev, state, sig, m, cat_counts, bonus=0.0):
    wcfg = ev.get("weight") or {}
    w = float(wcfg.get("base", 20))
    for mod in (wcfg.get("modifiers") or []):
        if eval_cond(mod.get("cond"), state, sig, m):
            w *= float(mod.get("mul", 1.0))
    cat = ev.get("category") or ""
    cnt = cat_counts.get(cat, 0)
    if cnt > 0 and bonus <= 0:
        w *= (0.45 ** cnt)
    return max(0.1, w + bonus)


# ---------------------------------------------------------------------------
# 三、逐年状态机模拟与事件渲染
# ---------------------------------------------------------------------------

def _pick_destination(move_to, state, sig, seed):
    """按 move_to 指令挑出真实的目的地 (state_name, region_key, place_name, place_kind, colony_info)。"""
    if move_to == "hometown":
        return (state["birth_state"], state["birth_region_key"], state["birth_place"], "hometown", None)
    if move_to == "capital":
        cap = sig["capital"] or state["birth_place"]
        # 优先按首年或当前最大城市州匹配首都州
        st_nm = state["birth_state"]
        rk = state["birth_region_key"]
        for u in sig["top_urban"]:
            if cap and (cap in u["name"] or u["name"] in cap):
                st_nm, rk = u["name"], u["region"]
                break
        return (st_nm, rk, cap, "big_city", None)
    if move_to == "big_city":
        cands = [u for u in sig["top_urban"] if u.get("urban_lv", 0) >= 6]
        diff = [u for u in cands if u["name"] != state["state"]]
        pick_pool = diff or cands
        if pick_pool:
            chosen = pick_pool[seed % min(2, len(pick_pool))]
            place = sig["capital"] if (sig["capital"] and chosen["name"] == state["birth_state"]) else chosen["name"]
            return (chosen["name"], chosen["region"], place, "big_city", None)
        cap = sig["capital"] or state["birth_place"]
        return (state["state"], state["region_key"], cap, "big_city", None)
    if move_to == "colony":
        cands = sig["colony_targets"]
        if cands:
            chosen = cands[seed % len(cands)]
            return (chosen["name"], chosen["region"], chosen["name"], "colony", chosen)
        return None
    if move_to == "emigration_dest":
        # 优先本州出发的移民目的地
        from_cur = [dests for src, dests in sig["emigration"] if src == state["state"] and dests]
        pool = [d for ds in from_cur for d in ds]
        if not pool:
            pool = [d for _s, ds in sig["emigration"] for d in ds]
        if pool:
            dest_nm = pool[seed % len(pool)]
            ub = sig["urban_by_name"].get(dest_nm) or {}
            sdet = sig["sdet_by_name"].get(dest_nm) or {}
            rk = ub.get("region") or sdet.get("code") or ""
            pk = "colony" if sdet.get("incorporation", 1.0) < 0.99 else "big_city"
            cinfo = {"kind": "state", "key": rk, "name": dest_nm, "region": rk} if pk == "colony" else None
            return (dest_nm, rk, dest_nm, pk, cinfo)
        return None
    if move_to == "repatriate_dest":
        # 若原籍州仍在治下可回原籍或都城，否则落脚都城
        home_ok = (not state["birth_region_key"]) or (state["birth_region_key"] in sig["state_map"])
        if home_ok and (seed % 2 == 0):
            return (state["birth_state"], state["birth_region_key"], state["birth_place"], "hometown", None)
        cap = sig["capital"] or state["birth_place"]
        st_nm = state["birth_state"] if home_ok else (next(iter(sig["state_map"].values()), state["birth_state"]))
        rk = state["birth_region_key"] if home_ok else (next(iter(sig["state_map"].keys()), state["birth_region_key"]))
        return (st_nm, rk, cap, "big_city", None)
    return None


def _render_template(tpl, ctx):
    """严格白名单模板渲染；若残留未替换占位符返回 None。"""
    if not tpl:
        return ""
    out = tpl
    for k, v in ctx.items():
        token = "{" + k + "}"
        if token in out:
            out = out.replace(token, str(v if v is not None else ""))
    if _PLACEHOLDER_RE.search(out):
        return None
    return out.strip()


def _build_event_ctx(ev, state, sig, from_place, to_place, living_diff_txt):
    w = sig.get("top_war")
    enemy = _join(w.get("opponents"), 2) if w else "敌军"
    if w:
        if w.get("civil_war") and w.get("self_name"):
            war_summary = (
                f"{w['start_year']}年{w['self_name']}与{enemy}爆发内战，"
                f"我国阵亡{_fmt_people(w.get('player_dead'))}"
            )
        else:
            war_summary = (
                f"{w['start_year']}年与{enemy}交战，"
                f"我国阵亡{_fmt_people(w.get('player_dead'))}"
            )
    else:
        war_summary = f"{sig['year']}年战事"

    # 新法 / 科技 / 公司 / 运动 / 疫病名提取
    mac = (ev.get("requires") or {}).get("macro") or {}
    law_key = None
    for lk in (mac.get("enacted_any") or []):
        if lk in sig["enacted"]:
            law_key = lk
            break
    if not law_key:
        for lk in (mac.get("any_laws") or []):
            if lk in sig["laws"]:
                law_key = lk
                break
    if not law_key and sig["enacted"]:
        law_key = sig["enacted"][0]
    law_name = J._law_with_suffix(J.law_zh(law_key)) if law_key else "新法"

    tech_name = (sig["new_techs_zh"][0] if sig["new_techs_zh"] else "新式工艺")
    company_name = (sig["companies"][0] if sig["companies"] else "本地商号")
    merger_desc = (sig["mergers"][0].rstrip("。") if sig["mergers"] else f"{company_name}改组易主")
    mv = sig["movements"][0] if sig["movements"] else {}
    movement_name = mv.get("name") or "地方请愿风潮"
    ob = sig["outbreaks"][0] if sig["outbreaks"] else {}
    disease_name = ob.get("disease") or "时疫"

    infl = sig.get("inflation")
    inflation_text = f"{infl:+.1f}%" if isinstance(infl, (int, float)) else "波动"
    schg = sig.get("stock_chg")
    stock_text = f"{schg:+.1f}%" if isinstance(schg, (int, float)) else "震荡"

    col_name = state.get("colony_name") or (sig["colony_targets"][0]["name"] if sig["colony_targets"] else "边疆")
    col_loss_reason = "脱离治下"
    if state.get("colony_kind") == "subject":
        col_loss_reason = "独立脱幅"
    elif sig.get("civil_war_active"):
        col_loss_reason = "内战易帜失治"
    elif sig.get("states_lost"):
        col_loss_reason = "割让易主"

    br = sig.get("birth_rate")
    dr = sig.get("death_rate")
    age_role = state["role"]
    if state["age"] < 7:
        age_role = "幼童"
    elif state["age"] < 14:
        age_role = "学童"
    return {
        "year": sig["year"],
        "age": state["age"],
        "from_place": from_place or state["place"],
        "to_place": to_place or state["place"],
        "cur_place": state["place"],
        "cur_state": state["state"] or state["place"],
        "home_place": state["birth_place"],
        "enemy": enemy,
        "war_summary": war_summary,
        "colony_name": col_name,
        "colony_loss_reason": col_loss_reason,
        "role": age_role,
        "workplace": state["workplace"],
        "job_verb": state["job_verb"],
        "law_name": law_name,
        "tech_name": tech_name,
        "company_name": company_name,
        "merger_desc": merger_desc,
        "movement_name": movement_name,
        "disease_name": disease_name,
        "inflation_text": inflation_text,
        "stock_text": stock_text,
        "living_diff": living_diff_txt or "家计随之更易",
        "new_govt": sig.get("govt") or "新政体",
        "capital": sig.get("capital") or state["place"],
        "birth_rate_text": f"{br}%" if br is not None else "—",
        "death_rate_text": f"{dr}%" if dr is not None else "—",
    }


def simulate_peer_life(
    camp,
    person,
    limit,
    *,
    bio_mode="truncate",
    urban_loader=None,
    all_wars_fn=None,
    pick_workplace_fn=None,
    job_verb_fn=None,
    living_diff_fn=None,
    events_dir=None,
):
    """逐年确定性模拟同龄人生平，返回完整轨迹与触发事件。"""
    events, by_id = load_event_library(events_dir=events_dir)
    signals = build_campaign_signals(camp, urban_loader=urban_loader, all_wars_fn=all_wars_fn)

    fy = person["birth_year"]
    seed = int(person.get("seed") or 0)
    span = max(1, limit - fy)
    # 现实重创预算：每 30 年至多 2 条 heavy 事件链（克制现实档）
    heavy_budget = max(1, min(3, int(math.ceil(span / 20.0))))

    init_pop = person.get("pop_type") or "laborers"
    init_tier = person.get("tier_start") or "lower"
    init_role = J.POP_TYPE_NAMES.get(init_pop, person.get("father_job") or "劳工")
    init_wp = person.get("workplace") or "本地产业"
    avg0 = float((camp.get("first") or {}).get("sol") or 10.0) or 10.0
    birth_sol = float(person.get("sol") if isinstance(person.get("sol"), (int, float))
                      else avg0 * _TIER_FACTOR[init_tier])

    state = {
        "year": fy,
        "age": 0,
        "gender": person.get("gender") or "male",
        "birth_state": person.get("state") or "",
        "birth_region_key": person.get("region_key") or "",
        "birth_place": person.get("place") or person.get("state") or "故乡",
        "state": person.get("state") or "",
        "region_key": person.get("region_key") or "",
        "place": person.get("place") or person.get("state") or "故乡",
        "place_kind": "hometown",
        "colony_key": "",
        "colony_name": "",
        "colony_kind": "",
        "pop_type": init_pop,
        "role": init_role,
        "workplace": init_wp,
        "job_verb": job_verb_fn(init_pop) if job_verb_fn else "做",
        "tier": init_tier,
        "sol": birth_sol,
        "sol_perm_delta": 0.0,
        "sol_temp_delta": 0.0,
        "sol_temp_until": fy - 1,
        "literacy": float(person.get("literacy") or 20.0),
        "health": set(),
        "tags": set(),
        "married": False,
        "children": 0,
        "parents_alive": True,
    }

    fired_ids = set()
    fired_events = []
    cat_counts = {}
    pending_chains = []   # [{next_event_id, earliest, latest, trigger_cond, priority_bonus}]
    migration_trail = [(fy, state["place"], "出生")]
    life_marks = []
    family_marks = []
    heavy_used = 0
    last_event_year = fy - 10
    state_by_year = {}
    sol_by_year = {}

    # 若原 mobility 存在，作为温和参考，事件库有升/降则以状态机为准
    orig_mob = person.get("mobility")

    for y in range(fy, limit + 1):
        age = y - fy
        state["year"] = y
        state["age"] = age
        sig = signals.get(y) or signals.get(camp["end"]) or {}
        if not sig:
            continue

        # 1. 更新当年个人 SoL
        avg_y = sig["avg_sol"]
        factor = _TIER_FACTOR.get(state["tier"], 1.0)
        target = avg_y * factor
        base = birth_sol * (1.0 - age / 15.0) + target * (age / 15.0) if age < 15 else target
        wave = 0.08 * math.sin(age * 0.43 + (seed % 97))
        shock = 0.0
        if sig["player_war_active"]:
            shock -= 0.4 if state["tier"] == "upper" else 0.6
        if sig["epidemic_active"]:
            shock -= 0.8
        temp_d = state["sol_temp_delta"] if y <= state["sol_temp_until"] else 0.0
        val = base * (1.0 + wave) + shock + state["sol_perm_delta"] + temp_d
        floor = _TIER_FLOOR.get(state["tier"], 1.0) if age >= 15 else 1.0
        state["sol"] = round(birth_sol if age == 0 else max(floor, val), 1)
        sol_by_year[y] = state["sol"]

        # 若原 mobility 恰好落在今年且人物尚未自行经历过阶层变动，同步更新识字率
        cur_lit = (camp["facts"].get(y) or {}).get("literacy")
        if isinstance(cur_lit, (int, float)):
            state["literacy"] = max(state["literacy"], float(cur_lit) * 0.85)

        # short 模式下仅允许童年/家庭/通胀类轻量事件（年龄 2..limit-fy）
        if bio_mode == "short" and age < 2:
            state_by_year[y] = _snapshot_state(state)
            continue

        m = _cur_state_metrics(state, sig)

        # 2. 扫描到期事件链 + 常规候选池
        chain_due = []
        still_pending = []
        for ch in pending_chains:
            if y > ch["latest"]:
                continue
            nid = ch["next_event_id"]
            if nid in fired_ids:
                continue
            ev = by_id.get(nid)
            if not ev:
                continue
            if y >= ch["earliest"] and eval_cond(ch.get("trigger_cond"), state, sig, m) and _match_requires(ev, state, sig, m):
                chain_due.append((ev, float(ch.get("priority_bonus", 50.0))))
            else:
                still_pending.append(ch)
        pending_chains = still_pending

        chosen = None
        if chain_due:
            # 事件链到期优先触发（确保前因必有后果）
            chain_due.sort(key=lambda x: -x[1])
            chosen = chain_due[0][0]
        elif age >= 2 and events:
            # 检查是否有 critical 级历史冲击可突破冷却
            in_cooldown = (y - last_event_year) < (2 if span <= 35 else 3)
            cands = []
            for ev in events:
                eid = ev["id"]
                if ev.get("once", True) and eid in fired_ids:
                    continue
                # 链条中继/收尾事件（stage >= 2）仅由 pending_chains 驱动，不凭空裸抽
                if int(ev.get("chain_stage") or 0) >= 2:
                    continue
                if bio_mode == "short" and ev.get("severity") == "heavy":
                    continue
                if ev.get("severity") == "heavy" and heavy_used >= heavy_budget:
                    continue
                if in_cooldown and ev.get("priority") != "critical":
                    continue
                if not _match_requires(ev, state, sig, m):
                    continue
                w = _calc_weight(ev, state, sig, m, cat_counts)
                cands.append((ev, w))
            if cands:
                # 决定本年是否触发事件：有 critical 或超过冷却即较高概率触发
                has_crit = any(e.get("priority") == "critical" for e, _ in cands)
                roll = (_seed(camp["folder"], "peer_roll", y, seed) % 100) / 100.0
                fire_prob = 0.92 if has_crit else (0.58 if (y - last_event_year) >= 3 else 0.38)
                if roll < fire_prob:
                    total_w = sum(w for _, w in cands)
                    pick_r = (_seed(camp["folder"], "peer_pick", y, seed, len(fired_events)) % 100000) / 100000.0 * total_w
                    acc = 0.0
                    for ev, w in cands:
                        acc += w
                        if pick_r <= acc:
                            chosen = ev
                            break
                    if chosen is None:
                        chosen = cands[-1][0]

        if chosen is not None:
            ok_rec = _apply_event(
                chosen, state, sig, camp, person, seed,
                pick_workplace_fn=pick_workplace_fn,
                job_verb_fn=job_verb_fn,
                living_diff_fn=living_diff_fn,
                migration_trail=migration_trail,
                life_marks=life_marks,
                family_marks=family_marks,
                pending_chains=pending_chains,
            )
            if ok_rec is not None:
                fired_ids.add(chosen["id"])
                fired_events.append(ok_rec)
                cat = chosen.get("category") or ""
                cat_counts[cat] = cat_counts.get(cat, 0) + 1
                if chosen.get("severity") == "heavy":
                    heavy_used += 1
                last_event_year = y

        # 同步原有阶级跨越（仅当人物尚未由事件库发生阶层升降或遣返时）
        if orig_mob and y == orig_mob.get("year") and not any(
                e.get("tier_shifted") for e in fired_events) and "repatriated" not in state["tags"]:
            state["tier"] = orig_mob["to_tier"]
            state["pop_type"] = orig_mob.get("new_pop_type") or state["pop_type"]
            state["role"] = orig_mob.get("new_role") or state["role"]
            if orig_mob.get("workplace"):
                state["workplace"] = orig_mob["workplace"]
            if job_verb_fn:
                state["job_verb"] = job_verb_fn(state["pop_type"])

        state_by_year[y] = _snapshot_state(state)

    return {
        "state_by_year": state_by_year,
        "sol_by_year": sol_by_year,
        "fired_events": fired_events,
        "migration_trail": migration_trail,
        "life_marks": life_marks,
        "family_marks": family_marks,
        "health_flags": sorted(state["health"]),
        "final_tier": state["tier"],
        "final_place": state["place"],
        "final_state": state["state"],
        "final_role": state["role"],
        "final_workplace": state["workplace"],
    }


def _snapshot_state(state):
    return {
        "year": state["year"],
        "age": state["age"],
        "state": state["state"],
        "region_key": state["region_key"],
        "place": state["place"],
        "place_kind": state["place_kind"],
        "role": state["role"],
        "pop_type": state["pop_type"],
        "workplace": state["workplace"],
        "tier": state["tier"],
        "sol": state["sol"],
        "health": sorted(state["health"]),
        "tags": sorted(state["tags"]),
    }


def _apply_event(
    ev, state, sig, camp, person, seed, *,
    pick_workplace_fn, job_verb_fn, living_diff_fn,
    migration_trail, life_marks, family_marks, pending_chains,
):
    eff = ev.get("effects") or {}
    from_place = state["place"]
    to_place = state["place"]
    y = sig["year"]

    # 1. 迁徙效果
    move_to = eff.get("move_to")
    prev_colony_name = state.get("colony_name")
    if move_to:
        dest = _pick_destination(move_to, state, sig, seed + y * 31)
        if dest is None:
            return None
        d_state, d_rk, d_place, d_kind, cinfo = dest
        state["state"] = d_state
        state["region_key"] = d_rk
        state["place"] = d_place
        state["place_kind"] = d_kind
        to_place = d_place
        if cinfo:
            state["colony_key"] = cinfo.get("key") or ""
            state["colony_name"] = cinfo.get("name") or d_place
            state["colony_kind"] = cinfo.get("kind") or ""
        elif d_kind != "colony":
            # 离开殖民地后保留 colony_name 供本条事件模板渲染，链后清除 key
            state["colony_key"] = ""
            state["colony_kind"] = ""
        if d_place and d_place != from_place:
            migration_trail.append((y, d_place, ev.get("title") or "迁居"))

    # 2. 阶层、职业与场所变更
    tshift = int(eff.get("tier_shift") or 0)
    if tshift != 0:
        cur_i = _TIER_ORDER.index(state["tier"]) if state["tier"] in _TIER_ORDER else 0
        new_i = max(0, min(len(_TIER_ORDER) - 1, cur_i + tshift))
        state["tier"] = _TIER_ORDER[new_i]

    rk_kind = eff.get("set_role_kind")
    if rk_kind and rk_kind in _ROLE_KIND_POP:
        new_pt, fallback_role = _ROLE_KIND_POP[rk_kind]
        state["pop_type"] = new_pt
        state["role"] = fallback_role
        if job_verb_fn:
            state["job_verb"] = job_verb_fn(new_pt)
        if pick_workplace_fn:
            fake_p = dict(person, region_key=state["region_key"], state=state["state"], workplace=state["workplace"])
            picked_wp = pick_workplace_fn(camp, fake_p, new_pt, y, seed + y)
        else:
            picked_wp = state["workplace"]
        if rk_kind in ("repatriate", "laborer") and state["place_kind"] == "big_city":
            if any(k in (picked_wp or "") for k in ("伐木", "农场", "自给", "渔村", "牧场")):
                urban_wps = ("码头货栈", "城中作坊", "货行杂役")
                picked_wp = urban_wps[(seed + y) % len(urban_wps)]
        state["workplace"] = picked_wp
        if rk_kind in ("repatriate", "laborer", "unemployed") and tshift == 0 and "repatriated" in state["tags"]:
            state["tier"] = "lower"

    # 3. 标签、健康、家庭、SoL 调整
    for t in (eff.get("add_tags") or []):
        state["tags"].add(t)
    for t in (eff.get("remove_tags") or []):
        state["tags"].discard(t)
    for h in (eff.get("add_health") or []):
        state["health"].add(h)
    if eff.get("set_married") is True:
        state["married"] = True
    elif eff.get("set_married") is False:
        state["married"] = False
    if eff.get("children_delta"):
        state["children"] = max(0, state["children"] + int(eff["children_delta"]))
    if eff.get("parent_lost"):
        state["parents_alive"] = False
    if eff.get("sol_perm_delta"):
        state["sol_perm_delta"] += float(eff["sol_perm_delta"])
    if eff.get("sol_temp_delta"):
        state["sol_temp_delta"] = float(eff["sol_temp_delta"])
        state["sol_temp_until"] = y + int(eff.get("temp_years") or 2)

    # 4. 构造模板上下文并渲染
    living_txt = living_diff_fn(y, state) if living_diff_fn else ""
    ctx = _build_event_ctx(ev, state, sig, from_place, to_place, living_txt)
    if prev_colony_name and not state.get("colony_name"):
        ctx["colony_name"] = prev_colony_name

    nt = ev.get("node_template") or {}
    r_role = _render_template(nt.get("role") or state["role"], ctx)
    r_event = _render_template(nt.get("event") or "", ctx)
    r_link = _render_template(nt.get("link") or "", ctx)
    if r_role is None or r_event is None or r_link is None or not r_event:
        return None

    r_cue = _render_template(ev.get("brief_cue") or "", ctx) or ""
    r_mark = _render_template(eff.get("mark_note") or "", ctx) or ""
    if r_mark:
        if ev.get("category") == "family":
            family_marks.append(r_mark)
        else:
            life_marks.append(r_mark)

    # 5. 注册后续事件链
    for ch in (eff.get("schedule_chain") or []):
        nid = ch.get("next_event_id")
        if not nid:
            continue
        pending_chains.append({
            "next_event_id": nid,
            "earliest": y + int(ch.get("min_delay", 1)),
            "latest": y + int(ch.get("max_delay", 10)),
            "trigger_cond": ch.get("trigger_cond") or "always",
            "priority_bonus": float(ch.get("priority_bonus", 55.0)),
        })

    return {
        "id": ev["id"],
        "category": ev.get("category") or "",
        "chain_id": ev.get("chain_id"),
        "chain_stage": int(ev.get("chain_stage") or 0),
        "severity": ev.get("severity") or "light",
        "priority": ev.get("priority") or "normal",
        "tier_shifted": tshift != 0,
        "year": y,
        "age": state["age"],
        "place": state["place"],
        "role": r_role,
        "event": r_event,
        "link": r_link,
        "source": f"event_{ev.get('category') or 'life'}",
        "func": nt.get("func") or "命运转折",
        "brief_cue": r_cue,
    }


def merge_skeleton_and_events(skeleton_nodes, fired_events, fy, limit, max_nodes=12):
    """协同编排骨架节点与事件库命运节点：
    - 必留出生（fy）与收束/终老（limit）；
    - 事件库命运节点按优先级保留 4–7 条（完整事件链优先保底）；
    - 当骨架节点与命运事件同年撞车时，骨架节点自动 ±1~2 岁错峰避让（绝不静默丢弃婚育/战事）；
    - 严守婚育时序：生子骨架必在成婚之后，且事件库已发生阶层变动时移除旧静态阶级跨越骨架。"""
    birth_node = next((n for n in skeleton_nodes if n["age"] == 0), None)
    end_node = next((n for n in reversed(skeleton_nodes) if n.get("func") in ("收尾", "收束") and n["age"] > 0), None)

    mid_skel = [n for n in skeleton_nodes if n is not birth_node and n is not end_node]

    # 命运事件按权重与时间分段保底挑出（事件链、阶层跨越与 critical/heavy 优先，且避免中晚年空窗）
    def _ev_score(e):
        sc = 0
        if e.get("chain_id"):
            sc += 30 + e.get("chain_stage", 0) * 10
        if e.get("tier_shifted"):
            sc += 20
        if e.get("priority") == "critical":
            sc += 25
        elif e.get("priority") == "high":
            sc += 12
        if e.get("severity") == "heavy":
            sc += 15
        elif e.get("severity") == "medium":
            sc += 8
        return sc

    # 若事件库已经触发了婚恋/生子/阶层变动，保持时序一致并去掉重复静态骨架
    marriage_evs = [e for e in fired_events
                    if e["id"] in ("fam_ordinary_marriage", "fam_wartime_hasty_marriage", "fam_delayed_marriage")]
    has_ev_marriage = bool(marriage_evs)
    marriage_year = min((e["year"] for e in marriage_evs), default=None)
    has_ev_child = any(e["id"] == "fam_first_child" for e in fired_events)
    has_ev_tier = any(e.get("tier_shifted") for e in fired_events)
    filtered_skel = []
    for s in mid_skel:
        if has_ev_marriage and s.get("source") == "birth_rate_pct":
            continue
        if has_ev_child and s.get("source") == "children_count":
            continue
        if has_ev_tier and s.get("source") == "mobility":
            continue
        # 若事件库成婚晚于静态生子年，自动把静态生子挪至婚后 1–2 年（越界则跳过）
        if s.get("source") == "children_count" and marriage_year is not None and s["year"] <= marriage_year:
            if marriage_year + 1 < limit:
                s = dict(s, year=marriage_year + 1, age=(marriage_year + 1) - fy)
            else:
                continue
        filtered_skel.append(s)

    ev_cap = max(3, min(9, max_nodes - 4))
    span_len = max(1, limit - fy)
    if len(fired_events) <= ev_cap:
        picked_evs = list(fired_events)
    elif span_len >= 20:
        # 三段式时间保底（早/中/晚）：每段先锁高分事件（晚段保底 2 席防后十余年空白），余席按全局高分补齐
        t1 = fy + span_len / 3.0
        t2 = fy + (span_len * 2.0) / 3.0
        bands = ([], [], [])
        for e in fired_events:
            ey = e["year"]
            if ey <= t1:
                bands[0].append(e)
            elif ey <= t2:
                bands[1].append(e)
            else:
                bands[2].append(e)
        picked_evs = []
        picked_ids = set()

        def _take(ev_item):
            if ev_item["id"] not in picked_ids and len(picked_evs) < ev_cap:
                picked_ids.add(ev_item["id"])
                picked_evs.append(ev_item)

        band_quotas = (1, 1, 2)
        for band_evs, quota in zip(bands, band_quotas):
            for e in sorted(band_evs, key=_ev_score, reverse=True)[:quota]:
                _take(e)
        for e in sorted(fired_events, key=_ev_score, reverse=True):
            if len(picked_evs) >= ev_cap:
                break
            _take(e)
    else:
        picked_evs = sorted(fired_events, key=_ev_score, reverse=True)[:ev_cap]
    picked_evs.sort(key=lambda e: e["year"])

    by_year = {}
    if birth_node:
        by_year[birth_node["year"]] = birth_node
    if end_node:
        by_year[end_node["year"]] = end_node

    # 先落命运事件（若正好撞上末年，允许命运事件占该年并把收束信息融入其 link）
    for e in picked_evs:
        ey = e["year"]
        if ey == fy:
            continue
        if ey == limit and end_node is not None and ey in by_year:
            merged_end = dict(e)
            merged_end["event"] = e["event"].rstrip("。") + "；" + end_node["event"]
            by_year[ey] = merged_end
            continue
        if ey not in by_year:
            by_year[ey] = e

    # 再落骨架节点：个人里程碑遇同年撞车可错峰 ±1~2 岁；绑定确切国史年份的旧骨架不挪年
    flex_sources = {"professions", "birth_rate_pct", "children_count", "education_law", "literacy_pct"}
    for s in filtered_skel:
        if len(by_year) >= max_nodes:
            break
        sy = s["year"]
        deltas = (0, 1, -1, 2, -2) if s.get("source") in flex_sources else (0,)
        placed_y = None
        for delta in deltas:
            cand_y = sy + delta
            if fy < cand_y < limit and cand_y not in by_year:
                placed_y = cand_y
                break
        if placed_y is not None:
            s2 = dict(s, year=placed_y, age=placed_y - fy)
            by_year[placed_y] = s2

    return sorted(by_year.values(), key=lambda n: n["year"])[:max_nodes]
