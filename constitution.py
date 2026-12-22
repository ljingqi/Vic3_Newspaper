#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""多文体宪法引擎与修正案正文融合模块 (constitution.py)

架构分层:
  1. 文体路由 (resolve_constitution_style):
     依 (文化圈, 政体类别, 权力分配, 时代档位, 一党意识形态) 确定性路由至 7 大宪政文体:
       - modern_statute        近代/现代宪政法典体 (法国宪章/拿破仑法典/欧美现代宪法)
       - classical_imperial    中华律令钦定体 (大清会典/钦定宪法大纲/武家法度)
       - royal_edict           王廷敕令体 (欧陆旧制王家敕令/奥斯曼御前敕令, 零中式官署词)
       - theocratic_canon      神权教法体 (教宗国宗座宪章/宗教教法典章)
       - revolutionary_charter 革命根本法体 (委员会共和国/公社根本法)
       - organic_state         法团国家纲领体 (法团国家/右翼一党国家纲领)
       - tribal_custom         部族盟约祖制体 (酋邦/长老议事传统惯例)
  2. 动态宪政词槽 (resolve_constitution_lexicon):
     确定性派生 {SUBJECT}(人民/公民/臣民/教民/部众/国民)、{COUNTRY}、{STATE}、
     {RULER}、{GOVERNMENT}、{AUTHORITY}、{UPPER_CHAMBER}、{LOWER_CHAMBER}、
     {STATE_RELIGION}、{GENDER_QUAL}、{FREE_QUAL}、{VOTER_GROUP} 等 17 槽位。
  3. 跨法条联动 + 三层修正案融合 (render_law_clause):
     - 跨法条: 选举法 × 妇女权利法 (law_womens_suffrage) × 奴隶制; 君主制 × 专制/立宪; 政教 × 具体国教。
     - Tier 1 (rewrite): 槽位覆写或主句重铸 (200法郎选举权、投票年龄、11条一党主导、两级间接选举、法团提名偏向)。
     - Tier 2 (inline): 同文体第二款/但书自然续接进正文 (53条实体修正案)。
     - Tier 3 (standalone): 独立增修专条、政治让步、局势附注及第三方 Mod 未知修正案后置呈现。
  4. 输出字段:
     与 journal.constitution_payload / constitution_sections / write_constitution_json
     对接，含中文日期格式 (1836年1月1日)、动态总题与融合溯源标记。
"""

import json
import os
import re

_ROOT = os.path.dirname(os.path.abspath(__file__))
_DATA_DIR = os.path.join(_ROOT, "data", "constitution")
_STYLES_DIR = os.path.join(_DATA_DIR, "styles")

STYLE_IDS = (
    "modern_statute",
    "classical_imperial",
    "royal_edict",
    "theocratic_canon",
    "revolutionary_charter",
    "organic_state",
    "tribal_custom",
)

# 旧法键别名 (与 law_guide.py 保持一致)
_LAW_ALIASES = {
    "law_public_schools_only": "law_public_schools",
    "law_rights_of_workers": "law_worker_protections",
    "law_free_speech": "law_protected_speech",
    "law_child_labor_forbidden": "law_compulsory_primary_school",
}

_AUTOCRATIC_DOPS = frozenset({
    "law_autocracy",
    "law_neo_absolutism",
    "law_oligarchy",
    "law_bakufu",
    "law_elder_council",
    "law_technocracy",
    "law_organic_regulation",
})

_ELECTORAL_DOPS = frozenset({
    "law_landed_voting",
    "law_wealth_voting",
    "law_census_voting",
    "law_universal_suffrage",
    "law_labour_suffrage",
})

_ACTIVE_SLAVERY_LAWS = frozenset({
    "law_slave_trade",
    "law_legacy_slavery",
    "law_debt_slavery",
    "law_colonial_slavery",
})

_CITIZENSHIP_LAWS = frozenset({
    "law_ethnostate",
    "law_national_supremacy",
    "law_racial_segregation",
    "law_cultural_exclusion",
    "law_official_nationality",
    "law_subjecthood",
    "law_multicultural",
})

_CHURCH_LAWS = frozenset({
    "law_state_religion",
    "law_caesaropapism",
    "law_freedom_of_conscience",
    "law_millet_system",
    "law_people_of_the_book",
    "law_total_separation",
    "law_state_atheism",
})

_NON_ELECTORAL_DOPS = frozenset({
    "law_autocracy",
    "law_neo_absolutism",
    "law_bakufu",
    "law_oligarchy",
    "law_technocracy",
    "law_organic_regulation",
    "law_elder_council",
    "law_anarchy",
})

# 跨会话 150+ 快照实测标准 4 口户税前基准年入锚点 (游戏镑/年)
_W15_GAME_ANNUAL_BASE = 7.5
_W25_GAME_ANNUAL_BASE = 22.0
_DEFAULT_CURRENCY_SCALE = 16.0

_CN_NUM = ("", "一", "二", "三", "四", "五", "六", "七", "八", "九")

_LEXICON_CACHE = None
_STYLE_CACHE = {}
_AMENDMENTS_CACHE = None
_MINOR_LAWS_CACHE = None
_OFFLINE_GROUP_CACHE = None

_GUIDE_TO_LAWGROUP = {
    "governance": ("lawgroup_governance_principles", "治理原则"),
    "voting": ("lawgroup_distribution_of_power", "权力分配"),
    "citizenship": ("lawgroup_citizenship", "公民身份"),
    "church": ("lawgroup_church_and_state", "政教关系"),
    "speech": ("lawgroup_free_speech", "言论与集会"),
    "bureaucracy": ("lawgroup_bureaucracy", "官僚体制"),
    "institution_home_affairs": ("lawgroup_internal_security", "国内安全"),
    "institution_police": ("lawgroup_policing", "警察机构"),
    "army": ("lawgroup_army_model", "军队类型"),
    "navy": ("lawgroup_navy_model", "海军模式"),
    "economy": ("lawgroup_economic_system", "经济体制"),
    "trade": ("lawgroup_trade_policy", "贸易政策"),
    "taxation": ("lawgroup_taxation", "赋税"),
    "land": ("lawgroup_land_reform", "土地改革"),
    "institution_colonial_affairs": ("lawgroup_colonization", "殖民机构"),
    "institution_schools": ("lawgroup_education_system", "教育体制"),
    "institution_health_system": ("lawgroup_health_system", "卫生系统"),
    "institution_workplace_safety": ("lawgroup_labor_rights", "劳动者权益"),
    "labor_assoc": ("lawgroup_labour_associations", "劳工组织"),
    "children": ("lawgroup_childrens_rights", "儿童权利"),
    "women": ("lawgroup_rights_of_women", "女性权利"),
    "institution_social_security": ("lawgroup_welfare", "社会福利"),
    "migration": ("lawgroup_migration", "移民制度"),
    "slavery": ("lawgroup_slavery", "奴隶制"),
    "edo": ("lawgroup_edo_social_system", "身份秩序"),
    "caste": ("lawgroup_caste_hegemony", "社会等级"),
}


def _offline_law_group_fallback():
    """从 data/law_institution_guide.json 离线派生 (law_group, group_zh, law_name) 兜底表，
    确保游戏目录不可访问时全部 152 条原版/DLC 法律仍能按正确法律组归类。"""
    global _OFFLINE_GROUP_CACHE
    if _OFFLINE_GROUP_CACHE is not None:
        return _OFFLINE_GROUP_CACHE
    lg_map, gzh_map, name_map = {}, {}, {}
    try:
        path = os.path.join(_ROOT, "data", "law_institution_guide.json")
        with open(path, "r", encoding="utf-8") as fp:
            g = json.load(fp) or {}
        for lk, info in (g.get("institution_laws") or {}).items():
            inst = (info or {}).get("institution")
            if inst in _GUIDE_TO_LAWGROUP:
                gk, gtitle = _GUIDE_TO_LAWGROUP[inst]
                lg_map[lk] = gk
                gzh_map[gk] = gtitle
            if (info or {}).get("name"):
                name_map[lk] = info["name"]
        for lk, info in (g.get("general_laws") or {}).items():
            grp = (info or {}).get("group")
            if grp in _GUIDE_TO_LAWGROUP:
                gk, gtitle = _GUIDE_TO_LAWGROUP[grp]
                lg_map[lk] = gk
                gzh_map[gk] = gtitle
            if (info or {}).get("name"):
                name_map[lk] = info["name"]
    except Exception:
        pass
    _OFFLINE_GROUP_CACHE = (lg_map, gzh_map, name_map)
    return _OFFLINE_GROUP_CACHE


def clear_caches():
    """清空内存缓存 (便于离线测试与语料热重载)。"""
    global _LEXICON_CACHE, _AMENDMENTS_CACHE, _MINOR_LAWS_CACHE
    _LEXICON_CACHE = None
    _AMENDMENTS_CACHE = None
    _MINOR_LAWS_CACHE = None
    _STYLE_CACHE.clear()


def load_lexicon_config():
    global _LEXICON_CACHE
    if _LEXICON_CACHE is not None:
        return _LEXICON_CACHE
    path = os.path.join(_DATA_DIR, "lexicon.json")
    try:
        with open(path, "r", encoding="utf-8") as fp:
            _LEXICON_CACHE = json.load(fp) or {}
    except Exception:
        _LEXICON_CACHE = {}
    return _LEXICON_CACHE


def load_style_clauses(style_id):
    if style_id in _STYLE_CACHE:
        return _STYLE_CACHE[style_id]
    path = os.path.join(_STYLES_DIR, f"{style_id}.json")
    data = {}
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as fp:
                raw = json.load(fp) or {}
            if isinstance(raw, dict):
                data = raw.get("clauses") if isinstance(raw.get("clauses"), dict) else raw
        except Exception:
            data = {}
    _STYLE_CACHE[style_id] = data
    return data


def load_amendment_catalog():
    global _AMENDMENTS_CACHE
    if _AMENDMENTS_CACHE is not None:
        return _AMENDMENTS_CACHE
    path = os.path.join(_DATA_DIR, "amendments.json")
    data = {}
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as fp:
                raw = json.load(fp) or {}
            if isinstance(raw, dict):
                data = raw.get("amendments") if isinstance(raw.get("amendments"), dict) else raw
        except Exception:
            data = {}
    _AMENDMENTS_CACHE = data
    return data


def load_minor_laws_catalog():
    """读取社会与经济演变单行小法律语料库 (data/constitution/minor_laws.json)。"""
    global _MINOR_LAWS_CACHE
    if _MINOR_LAWS_CACHE is not None:
        return _MINOR_LAWS_CACHE
    path = os.path.join(_DATA_DIR, "minor_laws.json")
    data = {"categories": [], "chains": []}
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as fp:
                raw = json.load(fp) or {}
            if isinstance(raw, dict):
                data = {
                    "categories": list(raw.get("categories") or []),
                    "chains": list(raw.get("chains") or []),
                }
        except Exception:
            data = {"categories": [], "chains": []}
    _MINOR_LAWS_CACHE = data
    return data


def _parse_literacy_pct(val):
    if isinstance(val, (int, float)):
        return float(val * 100.0) if 0.0 <= val <= 1.0 else float(val)
    if isinstance(val, str):
        s = val.strip().rstrip("%")
        try:
            return float(s)
        except ValueError:
            return None
    return None


def _extract_society_metrics(data):
    """从 raw_<年>.json 或 snapshot_<年>.json 提取驱动单行小法律演进的社会经济指标。"""
    data = data or {}
    tech_keys = set(str(t) for t in (data.get("tech_keys") or []) if t)
    active_laws = set(str(l) for l in (data.get("active_laws") or []) if l)
    gdp = data.get("gdp")
    gdp_f = float(gdp) if isinstance(gdp, (int, float)) and gdp > 0 else None
    pop = data.get("total_population") or data.get("pop_total")
    if not isinstance(pop, (int, float)):
        p_raw = data.get("pop")
        pop = p_raw if isinstance(p_raw, (int, float)) else None
    pop_f = float(pop) if isinstance(pop, (int, float)) and pop > 0 else None
    gdp_pc = round(gdp_f / pop_f, 4) if (gdp_f and pop_f) else None
    lit = _parse_literacy_pct(data.get("literacy"))
    max_urban = data.get("max_urban_lv")
    if not isinstance(max_urban, (int, float)):
        sf = data.get("state_facts") or {}
        if isinstance(sf, dict) and sf:
            lvs = [v.get("urban_lv") for v in sf.values()
                   if isinstance(v, dict) and isinstance(v.get("urban_lv"), (int, float))]
            max_urban = max(lvs) if lvs else None
        else:
            max_urban = None
    inst = data.get("institution_levels") or {}
    if not isinstance(inst, dict):
        inst = {}
    return {
        "tech_keys": tech_keys,
        "active_laws": active_laws,
        "gdp": gdp_f,
        "pop_total": pop_f,
        "gdp_pc": gdp_pc,
        "literacy_pct": round(lit, 2) if lit is not None else None,
        "max_urban_lv": int(max_urban) if isinstance(max_urban, (int, float)) else None,
        "inst_levels": inst,
    }


def _match_minor_when(when, m):
    """判定单行法某阶段/分支的触发条件是否全部满足。"""
    if not isinstance(when, dict):
        return False
    all_t = when.get("all_techs") or []
    if any(t not in m["tech_keys"] for t in all_t):
        return False
    any_t = when.get("any_techs") or []
    if any_t and not any(t in m["tech_keys"] for t in any_t):
        return False
    exc_t = when.get("exclude_techs") or []
    if exc_t and any(t in m["tech_keys"] for t in exc_t):
        return False
    min_g = when.get("min_gdp_pc")
    if min_g is not None:
        if m["gdp_pc"] is None or m["gdp_pc"] < float(min_g):
            return False
    max_g = when.get("max_gdp_pc")
    if max_g is not None:
        if m["gdp_pc"] is not None and m["gdp_pc"] > float(max_g):
            return False
    min_l = when.get("min_literacy")
    if min_l is not None:
        if m["literacy_pct"] is None or m["literacy_pct"] < float(min_l):
            return False
    max_l = when.get("max_literacy")
    if max_l is not None:
        if m["literacy_pct"] is not None and m["literacy_pct"] > float(max_l):
            return False
    min_u = when.get("min_urban_lv")
    if min_u is not None:
        if m["max_urban_lv"] is None or m["max_urban_lv"] < int(min_u):
            return False
    max_u = when.get("max_urban_lv")
    if max_u is not None:
        if m["max_urban_lv"] is not None and m["max_urban_lv"] > int(max_u):
            return False
    all_laws = when.get("all_laws") or []
    if any(l not in m["active_laws"] for l in all_laws):
        return False
    any_laws = when.get("any_laws") or []
    if any_laws and not any(l in m["active_laws"] for l in any_laws):
        return False
    any_law_sets = when.get("any_law_sets") or []
    for group in any_law_sets:
        if group and not any(l in m["active_laws"] for l in group):
            return False
    exc_laws = when.get("exclude_laws") or []
    if exc_laws and any(l in m["active_laws"] for l in exc_laws):
        return False
    min_inst = when.get("min_inst") or {}
    if isinstance(min_inst, dict):
        for ik, lv in min_inst.items():
            if (m["inst_levels"].get(ik) or 0) < int(lv):
                return False
    max_inst = when.get("max_inst") or {}
    if isinstance(max_inst, dict):
        for ik, lv in max_inst.items():
            if (m["inst_levels"].get(ik) or 0) > int(lv):
                return False
    return True


def _pick_register_text(mapping, style_id):
    if isinstance(mapping, str):
        return mapping
    if not isinstance(mapping, dict):
        return ""
    if style_id in mapping:
        return mapping[style_id]
    reg = _style_register(style_id)
    if reg in mapping:
        return mapping[reg]
    for fb in ("modern", "classical", "solemn", "mobilized"):
        if fb in mapping:
            return mapping[fb]
    return next(iter(mapping.values()), "")


def build_minor_laws(data, *, style_id=None, lex=None):
    """按当年科技、经济与基本法状态，确定性求值并渲染全部生效的单行小法律。

    返回: (minor_law_groups: list[dict], minor_law_count: int, society_metrics: dict)
    """
    cat = load_minor_laws_catalog()
    metrics = _extract_society_metrics(data)
    pub_metrics = {
        "gdp": int(round(metrics["gdp"])) if metrics["gdp"] else None,
        "pop_total": int(round(metrics["pop_total"])) if metrics["pop_total"] else None,
        "gdp_pc": metrics["gdp_pc"],
        "literacy_pct": metrics["literacy_pct"],
        "max_urban_lv": metrics["max_urban_lv"],
        "tech_count": len(metrics["tech_keys"]),
    }
    chains = cat.get("chains") or []
    if not chains:
        return [], 0, pub_metrics

    if not style_id:
        style_id = resolve_constitution_style(data)
    if lex is None:
        lex = resolve_constitution_lexicon(data, style_id=style_id)

    cat_meta = {}
    for c in (cat.get("categories") or []):
        if isinstance(c, dict) and c.get("key"):
            cat_meta[c["key"]] = {
                "key": c["key"],
                "title": c.get("title") or c["key"],
                "order": int(c.get("order") or 99),
            }

    hits = []
    for ch in chains:
        if not isinstance(ch, dict):
            continue
        stages = sorted(
            (s for s in (ch.get("stages") or []) if isinstance(s, dict)),
            key=lambda s: (int(s.get("stage") or 0), int(s.get("priority") or 0)),
            reverse=True,
        )
        matched = None
        for st in stages:
            if _match_minor_when(st.get("when"), metrics):
                matched = st
                break
        if not matched:
            continue
        hits.append((ch, matched))

    # 链级互斥组 (exclusive_group): 同组仅保留优先级最高的一条
    ex_best = {}
    for idx, (ch, matched) in enumerate(hits):
        eg = ch.get("exclusive_group")
        if not eg:
            continue
        score = (
            int(ch.get("priority") or 0),
            int(matched.get("stage") or 0),
            int(matched.get("priority") or 0),
            -idx,
        )
        if eg not in ex_best or score > ex_best[eg][0]:
            ex_best[eg] = (score, idx)
    keep_idx = {v[1] for v in ex_best.values()}

    buckets = {}
    total = 0
    for idx, (ch, matched) in enumerate(hits):
        eg = ch.get("exclusive_group")
        if eg and idx not in keep_idx:
            continue
        title_tmpl = _pick_register_text(matched.get("titles"), style_id)
        clause_tmpl = _pick_register_text(matched.get("clauses"), style_id)
        title = _safe_format(title_tmpl, lex).strip()
        clause = _safe_format(clause_tmpl, lex).strip()
        if clause and not clause.endswith(("。", "！", "？", "”")):
            clause += "。"
        ck = ch.get("category") or "other"
        item = {
            "id": ch.get("id") or "",
            "chain_name": ch.get("name") or "",
            "stage": int(matched.get("stage") or 1),
            "title": title,
            "clause": clause,
            "trigger_zh": str(matched.get("trigger_zh") or "").strip(),
        }
        if matched.get("branch"):
            item["branch"] = str(matched["branch"])
        if matched.get("branch_zh"):
            item["branch_zh"] = str(matched["branch_zh"])
        buckets.setdefault(ck, []).append(item)
        total += 1

    groups = []
    for ck, items in sorted(
        buckets.items(),
        key=lambda kv: (cat_meta.get(kv[0], {}).get("order", 99), kv[0]),
    ):
        cm = cat_meta.get(ck) or {"key": ck, "title": ck, "order": 99}
        groups.append({
            "key": cm["key"],
            "title": cm["title"],
            "order": cm["order"],
            "laws": items,
        })
    return groups, total, pub_metrics


def format_zh_date(date_str):
    """'1836.1.1' / '1836-01-01' → '1836年1月1日'。已是中文或空串则原样返回。"""
    s = str(date_str or "").strip()
    if not s:
        return ""
    m = re.match(r"^(\d{4})[.\-/](\d{1,2})[.\-/](\d{1,2})", s)
    if m:
        return f"{int(m.group(1))}年{int(m.group(2))}月{int(m.group(3))}日"
    return s


def _govt_law_of(data):
    return str(data.get("govt_law") or "")


def _dop_law_of(data):
    return str(data.get("dop_law") or "")


def _women_law_of(data):
    return str(data.get("women_law") or "")


def _citizenship_law_of(data):
    v = str((data or {}).get("citizenship_law") or "")
    if v:
        return v
    for l in ((data or {}).get("active_laws") or ()):
        if l in _CITIZENSHIP_LAWS:
            return l
    return ""


def _church_law_of(data):
    v = str((data or {}).get("church_law") or "")
    if v:
        return v
    for l in ((data or {}).get("active_laws") or ()):
        if l in _CHURCH_LAWS:
            return l
    return ""


def _round_statutory(val):
    """将换算金额优雅取整为成文法典常用整数阶梯。"""
    v = float(val or 0.0)
    if v <= 0:
        return 1
    if v < 20:
        return max(1, int(round(v)))
    if v < 50:
        return max(5, int(round(v / 5.0)) * 5)
    if v < 200:
        return int(round(v / 10.0)) * 10
    if v < 1000:
        return int(round(v / 50.0)) * 50
    if v < 5000:
        return int(round(v / 100.0)) * 100
    if v < 20000:
        return int(round(v / 500.0)) * 500
    return int(round(v / 1000.0)) * 1000


def _fmt_statutory_money(amount, unit_short):
    return f"{int(amount):,}{unit_short}"


def compute_electoral_thresholds(data=None, *, currency_unit_override=None, scale=None):
    """依静态铸币平价锚将 V3 财富门槛 (W=15 / W=25) 确定性折算为本国币种法条金额。

    静态基准保证历年 constitution_<年>.json 条文不随年度汇率/CPI 波动而误触发修宪检测。
    """
    import currency as _cur

    d = data if isinstance(data, dict) else {}
    unit = (
        currency_unit_override
        or str(d.get("currency") or "").strip()
        or _cur.currency_unit(
            tag=d.get("player_tag"),
        )
        or _cur.DEFAULT_CURRENCY
    )
    unit_short = _cur._MAIN_SHORT.get(unit, unit)
    sc = float(scale) if isinstance(scale, (int, float)) and scale > 0 else _DEFAULT_CURRENCY_SCALE
    anchor = _cur.FX_ANCHOR.get(unit, _cur.FX_DEFAULT_RATE)
    fx_base = anchor * sc

    w15_inc = _round_statutory(_W15_GAME_ANNUAL_BASE * fx_base)
    w15_tax = _round_statutory(w15_inc * 0.10)
    w15_prop = _round_statutory(w15_inc * 5.0)
    w15_cand_inc = _round_statutory(w15_inc * 2.0)
    w15_cand_tax = _round_statutory(w15_cand_inc * 0.10)

    w25_inc = _round_statutory(_W25_GAME_ANNUAL_BASE * fx_base)
    w25_tax = _round_statutory(w25_inc * 0.10)
    w25_prop = _round_statutory(w25_inc * 5.0)
    w25_cand_inc = _round_statutory(w25_inc * 2.0)
    w25_cand_tax = _round_statutory(w25_cand_inc * 0.10)

    return {
        "unit": unit,
        "unit_short": unit_short,
        "fx_base": fx_base,
        "w15_income": w15_inc,
        "w15_tax": w15_tax,
        "w15_prop": w15_prop,
        "w15_cand_income": w15_cand_inc,
        "w15_cand_tax": w15_cand_tax,
        "w15_income_text": _fmt_statutory_money(w15_inc, unit_short),
        "w15_tax_text": _fmt_statutory_money(w15_tax, unit_short),
        "w15_prop_text": _fmt_statutory_money(w15_prop, unit_short),
        "w15_cand_income_text": _fmt_statutory_money(w15_cand_inc, unit_short),
        "w15_cand_tax_text": _fmt_statutory_money(w15_cand_tax, unit_short),
        "w25_income": w25_inc,
        "w25_tax": w25_tax,
        "w25_prop": w25_prop,
        "w25_cand_income": w25_cand_inc,
        "w25_cand_tax": w25_cand_tax,
        "w25_income_text": _fmt_statutory_money(w25_inc, unit_short),
        "w25_tax_text": _fmt_statutory_money(w25_tax, unit_short),
        "w25_prop_text": _fmt_statutory_money(w25_prop, unit_short),
        "w25_cand_income_text": _fmt_statutory_money(w25_cand_inc, unit_short),
        "w25_cand_tax_text": _fmt_statutory_money(w25_cand_tax, unit_short),
    }


def _with_blood_suffix(s):
    s = str(s or "").strip()
    if not s:
        return "主体血统"
    return s if s.endswith("血统") else f"{s}血统"


def _build_origin_clauses(citizenship, pc_zh, ph_zh, phg_zh, pl_zh, country_full, ruler, subject):
    """7 种公民权法 → (选举权籍贯条款, 被选举权籍贯条款, 籍贯否决短语)。"""
    pc = pc_zh or "主体民族"
    ph = _with_blood_suffix(ph_zh) if ph_zh else "主体血统"
    phg = _with_blood_suffix(phg_zh) if phg_zh else ph
    pl = pl_zh or "官方语言"
    cfull = country_full or "本国"
    rl = ruler or "国家元首"
    subj = subject or "公民"

    if citizenship == "law_ethnostate":
        return (
            f"父母均为{pc}且载入主体民族户籍",
            f"须三代祖籍均属{pc}且以{pl}为母语",
            f"依现行《族裔国家》条款，选民须父母均为{pc}且入主体民族户籍",
        )
    if citizenship == "law_national_supremacy":
        return (
            f"属{pc}，或属同{ph}源流且世操{pl}之近源族群",
            f"须属{pc}或经核准归化之同源同语上等籍民",
            f"依现行《民族至上》条款，选民须属{pc}或同{ph}且操{pl}之近源族群",
        )
    if citizenship == "law_racial_segregation":
        return (
            f"属{pc}及同{phg}源流之族群",
            f"须属{pc}或经审核具完全籍权之同{phg}源流籍民",
            f"依现行《种族隔离》条款，选民须属{pc}及同{phg}源流之族群",
        )
    if citizenship == "law_cultural_exclusion":
        return (
            f"与{pc}同属{ph}源流，或世操{pl}并习本邦礼俗",
            f"须属{pc}，或兼通{pl}且同源归化满十年",
            f"依现行《文化排斥》条款，选民须与{pc}共有{ph}源流或世操{pl}",
        )
    if citizenship == "law_official_nationality":
        return (
            f"属{pc}，或已奉官方教化、操{pl}之同源归化{subj}",
            f"须属{pc}或经官署核准彻底归化之近源籍民",
            f"依现行《官方民族性》条款，选民须属{pc}或奉官定教化、操{pl}之同源归化籍民",
        )
    if citizenship == "law_subjecthood":
        return (
            f"载入{cfull}本土版籍并宣誓效忠{rl}",
            f"须为宣誓效忠{rl}之本土世居籍民（主体{pc}及诸部显贵居优位）",
            f"依现行《臣民身份》条款，选民须载入{cfull}本土版籍并宣誓效忠{rl}",
        )
    if citizenship == "law_multicultural":
        return (
            f"取得{cfull}法定国籍并在本土定居，不分血统、祖籍与母语",
            "不分族裔与母语，在本土连续定居满五年",
            f"须取得{cfull}法定国籍并在本土已整合省区定居",
        )
    return (
        f"取得{cfull}法定籍贯并在本土在册定居",
        f"须具{cfull}完全籍贯并在本土连续定居",
        f"须符合{cfull}法定籍贯与本土定居要件",
    )


def _build_faith_clauses(church, rel_zh, rel_org, rel_ritual, rel_cert):
    """7 种政教法 × 17 宗教语汇 → (选举权信仰条款, 同源异教附注, 被选举权信仰条款, 信仰否决短语)。"""
    r = rel_zh or "国教"
    ritual = rel_ritual or f"定期参与{r}礼仪活动"
    cert = rel_cert or "地方神职或长老核证"

    if church == "law_state_religion":
        return (
            f"笃信法定国教{r}且{ritual}（由{cert}）",
            f"；非国教之同源籍民达法定要件者虽得附册投票，其选举权重与公职资格仍依法受限",
            f"须笃信法定国教{r}并{ritual}",
            f"依现行《国教》条款，选民须笃信{r}并{ritual}",
        )
    if church == "law_caesaropapism":
        return (
            f"隶属官辖{r}教籍且{ritual}（由{cert}）",
            "；非正教之同源籍民虽得附册登记，其选举权重与公职资格仍受官署限制",
            f"须隶属官辖{r}正教教籍且无违背教仪之记录",
            f"依现行《普世政教合一》条款，选民须隶属官辖{r}教籍并{ritual}",
        )
    if church == "law_freedom_of_conscience":
        return (
            f"信奉{r}或同源受容教派（异源教派须宣誓守法并受限列册）",
            "",
            f"须信奉{r}或同源受容教派并宣誓恪守宪章",
            f"依现行《信仰自由》条款，异源教派居民在公法选籍与参政上仍受限制",
        )
    if church == "law_millet_system":
        return (
            f"奉{r}正教，或属受认自治教团且按约纳赋守法",
            "",
            f"须奉{r}正教（受认自治教团代表仅依特例入席）",
            f"依现行《米勒特制》条款，非正教且不属受认有经自治教团者不得列公法选籍",
        )
    if church == "law_people_of_the_book":
        return (
            f"奉{r}正教，或属按约缴纳宗教赋税之有经教团",
            "",
            f"须奉{r}正教并恪守教法",
            f"依现行《有经人》条款，非正教且非受容有经教团者不得列公法选籍",
        )
    if church == "law_total_separation":
        return (
            "宗教信仰不作为选民审查条件，各教信徒与无信仰者一律平等",
            "",
            "不设宗教信仰限制",
            "",
        )
    if church == "law_state_atheism":
        return (
            "公开认同国家世俗无神论立场、不隶属任何宗教神职组织",
            "",
            "须公开宣誓恪守国家无神论与世俗理性纲领",
            "依现行《国家无神论》条款，公法选籍与公职仅向恪守世俗无神论立场者敞开，在册宗教信徒依法受限",
        )
    return (
        "恪守国家法定教化与公共礼俗",
        "",
        "须恪守国家公共礼俗与宪制",
        "须符合国家法定宗教与公法审查要件",
    )


def _build_conduct_clause(style_id):
    """7 大宪政文体品行、无重罪记录与本土常住要件。"""
    return {
        "modern_statute": "品行端正、未曾因重罪受剥夺公权之刑事处分，且在本土已整合省区连续常住满一年",
        "classical_imperial": "身家清白、品行端方、未犯重辟刑律，且隶本土正籍定居满岁",
        "royal_edict": "操行端谨、未负重罪案底，且在本土王领常住登记在册",
        "theocratic_canon": "德行端正、恪守圣戒且无重罪革除教籍之记录，在本土教区常住",
        "revolutionary_charter": "政治清白、未因反革命或重大刑事犯罪受剥夺公权处分，且在公社辖区在册居住",
        "organic_state": "品行恪谨、忠于国家秩序且无刑事犯罪记录，在本土法团辖区登记常住",
        "tribal_custom": "品行端正、守约无大过且未遭部族放逐，在本部领地定居",
    }.get(style_id, "品行端正、未曾因重罪受剥夺公权之刑事处分，且在本土连续常住满一年")


def _build_candidate_clause(
    dop, style_id, lower_ch, subject, free_qual, has_women_suffrage,
    cand_age, cand_origin, cand_faith, pl_zh,
    cand_income_txt, cand_tax_txt, cand_prop_txt,
    ruling_party, rel_clergy, overridden_200f=False,
):
    """生成与选举权配套的被选举权成文条款（严格遵守男女平等时零「男性」字样）。"""
    pl = pl_zh or "官方语言"
    if has_women_suffrage:
        cand_person = f"{free_qual}成年{subject}（男女平等）"
    else:
        cand_person = f"{free_qual}男性{subject}"
    co = cand_origin.lstrip("须") if cand_origin else ""
    cf = cand_faith.lstrip("须") if cand_faith else ""
    faith_seg = f"，{cf}" if cf and cf != "不设宗教信仰限制" else ""

    if overridden_200f:
        return (
            f"被选举权：凡竞选{lower_ch}议员者，须年满{cand_age}周岁，为{cand_person}，"
            f"{co}{faith_seg}，通晓{pl}，品行清白无破产及刑事案底，且年缴直接税不少于500法郎。"
        )
    if dop == "law_landed_voting":
        return (
            f"被选举权：凡出任或竞选{lower_ch}议员者，须年满{cand_age}周岁，为{cand_person}，"
            f"{co}{faith_seg}，属本国在册土地贵族、大型产业主、高级{rel_clergy}或校级以上军官，"
            f"品行清白无刑事案底，且名下世袭恒产或实业估值不低于{cand_prop_txt}。"
        )
    if dop == "law_wealth_voting":
        return (
            f"被选举权：凡竞选{lower_ch}议员者，须年满{cand_age}周岁，为{cand_person}，"
            f"{co}{faith_seg}，通晓{pl}读写，在本土连续常住满三年，品行清白无破产及刑事案底，"
            f"且经核定年收入满{cand_income_txt}（或年缴直接税满{cand_tax_txt}）。"
        )
    if dop == "law_census_voting":
        return (
            f"被选举权：凡竞选{lower_ch}议员者，须年满{cand_age}周岁，为{cand_person}，"
            f"{co}{faith_seg}，受过中等以上教育或通晓律例公文，在本土连续常住满三年，品行清白无刑事案底，"
            f"且年收入满{cand_income_txt}（或年缴直接税满{cand_tax_txt}）。"
        )
    if dop == "law_universal_suffrage":
        return (
            f"被选举权：凡竞选{lower_ch}议员者，须年满{cand_age}周岁，为{cand_person}，"
            f"{co}{faith_seg}，在本土连续常住满三年，通晓{pl}且品行清白、无剥夺公权之刑事案底。"
        )
    if dop == "law_labour_suffrage":
        return (
            f"被选举权：凡竞选{lower_ch}代表者，须年满{cand_age}周岁，为{cand_person}，"
            f"{co}{faith_seg}，具满三年以上劳动工龄或经基层工农团体推举，无剥削食利及刑事案底。"
        )
    if dop == "law_single_party_state":
        return (
            f"被选举权：凡经推举出任{lower_ch}议员者，须年满{cand_age}周岁，为{cand_person}，"
            f"{co}{faith_seg}，系{ruling_party}正式在册党员并经党务中央审查批准，忠于国家纲领且无刑事污点。"
        )
    return ""


def _age_from_amendments(ams, dop):
    """返回 (voter_min_age, has_explicit_age_amendment, local_age_prefix)。"""
    cfg = load_lexicon_config()
    age_map = cfg.get("voting_age_prefixes") or {}
    age_num_map = {
        "amendment_voting_age_18": 18,
        "amendment_voting_age_21": 21,
        "amendment_voting_age_25": 25,
    }
    for am in (ams or ()):
        if not isinstance(am, dict):
            continue
        t = str(am.get("type") or "")
        if t in age_num_map:
            return age_num_map[t], True, age_map.get(t, f"年满{age_num_map[t]}周岁的")
    if any(isinstance(am, dict) and am.get("type") == "amendment_200_franc_suffrage" for am in (ams or ())):
        return 25, False, ""
    default_age = 25 if dop in ("law_landed_voting", "law_wealth_voting") else 21
    return default_age, False, ""


def build_electoral_law_profile(data=None, *, style_id=None, lex=None, amendments=None, dop_override=None):
    """构建结构化选举资格法条包 (ElectoralLawProfile) —— 宪法正文与报刊文章共用单一事实源。"""
    import law_guide as _lg

    d = data if isinstance(data, dict) else {}
    active_set = set(d.get("active_laws") or ())
    dop = dop_override or _dop_law_of(d)
    if not dop:
        for l in active_set:
            if l in _ELECTORAL_DOPS or l == "law_single_party_state" or l in _NON_ELECTORAL_DOPS:
                dop = l
                break
    citizenship = _citizenship_law_of(d)
    church = _church_law_of(d)
    women_law = _women_law_of(d)
    has_women_suffrage = (women_law == "law_womens_suffrage")
    has_slavery = bool(active_set & _ACTIVE_SLAVERY_LAWS)
    has_elections = dop in _ELECTORAL_DOPS or dop == "law_single_party_state"

    if style_id is None:
        style_id = resolve_constitution_style(d)

    ams = list(amendments) if amendments is not None else [
        a for a in (d.get("active_amendments") or ()) if isinstance(a, dict)
    ]
    dop_ams = [a for a in ams if not a.get("law_key") or a.get("law_key") == dop]
    overridden_200f = any(a.get("type") == "amendment_200_franc_suffrage" for a in dop_ams)

    # 国家文化与宗教语汇复用 law_guide.build_law_context
    try:
        lctx = _lg.build_law_context(d)
    except Exception:
        lctx = {"slots": {}}
    lslots = lctx.get("slots") or {}
    pc_zh = lslots.get("PRIMARY_CULTURES") or ""
    ph_zh = lslots.get("PRIMARY_HERITAGE") or ""
    phg_zh = lslots.get("PRIMARY_HERITAGE_GROUP") or ""
    pl_zh = lslots.get("PRIMARY_LANG") or ""
    if not pl_zh:
        off_langs = d.get("official_languages") or []
        for x in off_langs:
            if isinstance(x, dict) and x.get("zh"):
                pl_zh = x["zh"]
                break
            if isinstance(x, str) and x.strip():
                pl_zh = x.strip()
                break

    state_rel = lslots.get("REL_NAME") or str(d.get("state_religion") or "").strip() or "国教"
    rel_org = lslots.get("REL_ORG") or (f"{state_rel}教团体系" if state_rel != "国教" else "国教教团体系")
    rel_venue = lslots.get("REL_VENUE") or "礼拜与祭祀场所"
    rel_clergy = lslots.get("REL_CLERGY") or "神职人员"
    rel_ritual = lslots.get("REL_RITUAL") or f"定期参与{state_rel}礼仪活动"
    rel_cert = lslots.get("REL_CERT") or "地方神职或长老核证"

    # 基础称谓
    country_full = (lex or {}).get("COUNTRY") or str(d.get("player_full") or d.get("player") or "本国")
    ruler = (lex or {}).get("RULER") or _resolve_ruler_title(d)
    subject = (lex or {}).get("SUBJECT") or "公民"
    lower_ch = (lex or {}).get("LOWER_CHAMBER") or "下议院"
    free_qual = "自由身" if has_slavery else ""
    ruling_party = (lex or {}).get("RULING_PARTY") or "法定执政党"
    cfg = load_lexicon_config()
    party_map = cfg.get("party_dominance_names") or {}
    for a in dop_ams:
        if a.get("type") in party_map:
            ruling_party = party_map[a["type"]]

    # 法定金额门槛
    th = compute_electoral_thresholds(d)
    if dop == "law_census_voting":
        wealth_game = 15
        v_inc, v_tax, v_prop = th["w15_income"], th["w15_tax"], th["w15_prop"]
        v_inc_txt, v_tax_txt, v_prop_txt = th["w15_income_text"], th["w15_tax_text"], th["w15_prop_text"]
        c_inc_txt, c_tax_txt = th["w15_cand_income_text"], th["w15_cand_tax_text"]
        c_prop_txt = th["w15_prop_text"]
    elif dop == "law_wealth_voting":
        wealth_game = 25
        v_inc, v_tax, v_prop = th["w25_income"], th["w25_tax"], th["w25_prop"]
        v_inc_txt, v_tax_txt, v_prop_txt = th["w25_income_text"], th["w25_tax_text"], th["w25_prop_text"]
        c_inc_txt, c_tax_txt = th["w25_cand_income_text"], th["w25_cand_tax_text"]
        c_prop_txt = th["w25_prop_text"]
    elif dop == "law_landed_voting":
        wealth_game = None
        v_inc, v_tax, v_prop = None, None, th["w25_prop"]
        v_inc_txt, v_tax_txt, v_prop_txt = th["w25_income_text"], th["w25_tax_text"], th["w25_prop_text"]
        c_inc_txt, c_tax_txt = th["w25_cand_income_text"], th["w25_cand_tax_text"]
        c_prop_txt = th["w25_prop_text"]
    else:
        wealth_game = None
        v_inc, v_tax, v_prop = None, None, None
        v_inc_txt, v_tax_txt, v_prop_txt = th["w15_income_text"], th["w15_tax_text"], th["w15_prop_text"]
        c_inc_txt, c_tax_txt = th["w15_cand_income_text"], th["w15_cand_tax_text"]
        c_prop_txt = th["w15_prop_text"]

    if overridden_200f:
        v_tax = 200
        v_tax_txt = "200法郎"
        c_tax_txt = "500法郎"

    voter_age, has_age_am, _ = _age_from_amendments(dop_ams, dop)
    cand_age = max(25, voter_age + 5)

    origin_qual, cand_origin_qual, origin_fail = _build_origin_clauses(
        citizenship, pc_zh, ph_zh, phg_zh, pl_zh, country_full, ruler, subject
    )
    faith_qual, faith_sub_note, cand_faith_qual, faith_fail = _build_faith_clauses(
        church, state_rel, rel_org, rel_ritual, rel_cert
    )
    conduct_qual = _build_conduct_clause(style_id)

    candidate_clause = _build_candidate_clause(
        dop, style_id, lower_ch, subject, free_qual, has_women_suffrage,
        cand_age, cand_origin_qual, cand_faith_qual, pl_zh,
        c_inc_txt, c_tax_txt, c_prop_txt,
        ruling_party, rel_clergy, overridden_200f=overridden_200f,
    )
    candidate_200f_clause = _build_candidate_clause(
        dop or "law_wealth_voting", style_id, lower_ch, subject, free_qual, has_women_suffrage,
        30, cand_origin_qual, cand_faith_qual, pl_zh,
        c_inc_txt, "500法郎", c_prop_txt,
        ruling_party, rel_clergy, overridden_200f=True,
    )

    # 权力分配法经济/职业短语与单行摘要
    gender_desc = f"{free_qual}成年{subject}（男女平等）" if has_women_suffrage else f"{free_qual}成年男性{subject}"
    if dop == "law_wealth_voting":
        if overridden_200f:
            econ_req = "年缴直接税不少于200法郎"
            cand_econ_brief = "年缴直接税不少于500法郎"
        else:
            econ_req = f"年收入满{v_inc_txt}（或年缴直接税满{v_tax_txt}、核定不动产估值满{v_prop_txt}）"
            cand_econ_brief = f"年收入满{c_inc_txt}（或年缴直接税满{c_tax_txt}）"
        dop_zh = "财产投票"
    elif dop == "law_census_voting":
        econ_req = f"通晓{pl_zh or '官方语言'}读写且年收入满{v_inc_txt}（或年缴直接税满{v_tax_txt}）"
        cand_econ_brief = f"受过中等教育且年收入满{c_inc_txt}（或年缴直接税满{c_tax_txt}）"
        dop_zh = "资格性选举制"
    elif dop == "law_landed_voting":
        econ_req = f"系在册土地贵族、产业主、{rel_clergy}或授衔军官"
        cand_econ_brief = f"属高级显贵阶层且恒产估值不低于{c_prop_txt}"
        dop_zh = "地产投票"
    elif dop == "law_universal_suffrage":
        econ_req = "不论财产多寡与职业高低，平等享有一票"
        cand_econ_brief = f"在本土连续常住满三年且通晓{pl_zh or '官方语言'}"
        dop_zh = "普选制"
    elif dop == "law_labour_suffrage":
        econ_req = "系以自身劳动谋生之中下层在册劳动者（贵族与资本家除外）"
        cand_econ_brief = "具满三年劳动工龄或经基层工农团体推举"
        dop_zh = "劳工普选"
    elif dop == "law_single_party_state":
        econ_req = f"由唯一法定执政党{ruling_party}统一审查提名候选人"
        cand_econ_brief = f"系{ruling_party}正式在册党员并经中央核准"
        dop_zh = "一党制"
    else:
        econ_req = "不设代议民选投票程序"
        cand_econ_brief = ""
        dop_zh = dop or "现行权力分配法"

    if has_elections:
        summary_line = (
            f"现行《{dop_zh}》法定门槛：选民须年满{voter_age}周岁、为{gender_desc}，{conduct_qual}，"
            f"{origin_qual}，{faith_qual}，且{econ_req}；被选举人须年满{cand_age}周岁，{cand_econ_brief}。"
        )
    else:
        summary_line = f"现行权力分配体制（{dop_zh}）不设代议民选投票程序。"

    # 供 _pool_vote_verdict 直接复用的零游戏腔否决短语
    origin_and_faith_fail = (
        f"{origin_fail}；同时{faith_fail}" if faith_fail else origin_fail
    )
    exclusion_phrases = {
        "slave": f"该居民系在册奴隶，不具自由民身份，依现行《{dop_zh}》法典不得列入选民名册",
        "unincorporated": "该居民所在地区尚未完全并入本土版图，依法不列本土选民名册",
        "origin_fail": origin_fail,
        "faith_fail": faith_fail or "不符现行国家宗教公法审查要件",
        "origin_and_faith_fail": origin_and_faith_fail,
        "wealth_req_short": (
            "年缴直接税不少于200法郎" if overridden_200f
            else f"年入满{v_inc_txt}或年缴直接税满{v_tax_txt}"
        ),
        "occupation_fail": f"依现行《地产投票》条款，选民限于土地贵族、产业主、{rel_clergy}与授衔军官",
        "upper_class_fail": "依现行《劳工普选》条款，选民限于中下层在册劳动者，贵族与资本食利阶层不列选册",
        "open_prejudice_note": "（虽因非主体籍贯或信仰在选权分量与被选举权上受限，依法仍列附册享有投票资格）",
    }

    return {
        "has_elections": has_elections,
        "dop_key": dop,
        "dop_zh": dop_zh,
        "citizenship_key": citizenship,
        "church_key": church,
        "women_law": women_law,
        "has_women_suffrage": has_women_suffrage,
        "has_slavery": has_slavery,
        "currency": th["unit"],
        "currency_short": th["unit_short"],
        "fx_base": th["fx_base"],
        "wealth_threshold_game": wealth_game,
        "income_threshold_annual": v_inc,
        "income_threshold_text": v_inc_txt,
        "tax_threshold_annual": v_tax,
        "tax_threshold_text": v_tax_txt,
        "property_threshold_text": v_prop_txt,
        "candidate_income_text": c_inc_txt,
        "candidate_tax_text": c_tax_txt,
        "candidate_property_text": c_prop_txt,
        "voter_min_age": voter_age,
        "candidate_min_age": cand_age,
        "has_age_amendment": has_age_am,
        "overridden_by_200_franc": overridden_200f,
        "official_language": pl_zh or "官方语言",
        "primary_cultures": pc_zh or "主体民族",
        "state_religion": state_rel,
        "clauses": {
            "franchise_requirement": econ_req,
            "origin_requirement": origin_qual,
            "candidate_origin_requirement": cand_origin_qual,
            "faith_requirement": faith_qual,
            "faith_sub_note": faith_sub_note,
            "conduct_requirement": conduct_qual,
            "candidate_clause": candidate_clause,
            "candidate_200f_clause": candidate_200f_clause,
            "summary_line": summary_line,
        },
        "exclusion_phrases": exclusion_phrases,
        "slots": {
            "VOTE_AGE": f"{voter_age}周岁",
            "VOTE_AGE_PHRASE": "" if has_age_am else f"年满{voter_age}周岁、",
            "CANDIDATE_AGE": f"{cand_age}周岁",
            "VOTE_INCOME": v_inc_txt,
            "VOTE_TAX": v_tax_txt,
            "VOTE_PROP": v_prop_txt,
            "CANDIDATE_INCOME": c_inc_txt,
            "CANDIDATE_TAX": c_tax_txt,
            "CANDIDATE_PROP": c_prop_txt,
            "ORIGIN_QUAL": origin_qual,
            "CANDIDATE_ORIGIN_QUAL": cand_origin_qual,
            "FAITH_QUAL": faith_qual,
            "FAITH_SUB_NOTE": faith_sub_note,
            "CONDUCT_QUAL": conduct_qual,
            "ELECTORAL_CANDIDATE_CLAUSE": candidate_clause.rstrip("。"),
            "CANDIDATE_200F_CLAUSE": candidate_200f_clause.rstrip("。"),
            "PRIMARY_CULTURES": pc_zh or "主体民族",
            "PRIMARY_HERITAGE": _with_blood_suffix(ph_zh) if ph_zh else "主体血统",
            "PRIMARY_HERITAGE_GROUP": _with_blood_suffix(phg_zh) if phg_zh else "主体血统",
            "PRIMARY_LANG": pl_zh or "官方语言",
            "REL_ORG": rel_org,
            "REL_VENUE": rel_venue,
            "REL_CLERGY": rel_clergy,
            "REL_RITUAL": rel_ritual,
            "REL_CERT": rel_cert,
        },
    }


def resolve_constitution_style(data):
    """按 (sphere, govt_category, dop_law, tier, 一党意识形态) 确定性路由至 7 大宪政文体。"""
    data = data or {}
    govt_law = _govt_law_of(data)
    dop = _dop_law_of(data)
    try:
        import style as _st
        sphere = _st.style_sphere_from_data(data)
        cat = _st.govt_category(data)
        tier = _st.style_tier_from_data(data)
    except Exception:
        sphere = "other"
        cat = "other"
        tier = 2
    if tier is None:
        tier = 2

    cfg = load_lexicon_config()
    left_parties = set(cfg.get("left_party_dominance") or ())
    ams = data.get("active_amendments") or []
    am_types = {str(a.get("type") or "") for a in ams if isinstance(a, dict)}

    # 1. 神权政体
    if cat == "theocracy" or govt_law == "law_theocracy":
        return "theocratic_canon"

    # 2. 委员会共和 / 无政府公社 / 左翼一党制
    if (cat == "council_republic"
            or govt_law == "law_council_republic"
            or dop == "law_anarchy"
            or (dop == "law_single_party_state" and bool(am_types & left_parties))):
        return "revolutionary_charter"

    # 3. 法团国家 / 非左翼一党极权 / 有机统合
    if (govt_law == "law_corporate_state"
            or dop == "law_single_party_state"
            or dop == "law_organic_regulation"):
        return "organic_state"

    # 4. 酋邦 / 长老议事
    if cat == "chiefdom" or govt_law == "law_chiefdom" or dop == "law_elder_council":
        return "tribal_custom"

    # 5. 中华文化圈 (传统/君主/幕府/早期立宪)
    is_monarch = cat in ("monarchy", "social_monarchy") or govt_law in ("law_monarchy", "law_social_monarchy")
    if sphere == "sinic" and (
        tier <= 2
        or is_monarch
        or dop == "law_bakufu"
    ):
        return "classical_imperial"

    # 6. 非中华传统王廷 / 专制君主国 (伊斯兰/其他低档非共和, 或西方低档专制/寡头君主)
    if sphere in ("islam", "other") and tier <= 2 and cat not in (
        "presidential_republic", "parliamentary_republic"
    ) and govt_law not in ("law_presidential_republic", "law_parliamentary_republic"):
        return "royal_edict"
    if (sphere == "west"
            and is_monarch
            and dop in _AUTOCRATIC_DOPS
            and tier <= 2):
        return "royal_edict"

    # 7. 默认: 近代/现代宪政法典体
    return "modern_statute"


def _extract_state_short(country_full, govt_zh, govt_law, style_id):
    """由正式国名与政体名提炼短称 (王国/帝国/共和国/联邦/苏丹国/教廷/幕府/汗国/本邦)。"""
    text = f"{country_full} {govt_zh}"
    for cand in (
        "合众国", "联邦", "苏丹国", "哈里发国", "埃米尔国", "沙阿国",
        "汗国", "玉兹", "幕府", "教廷", "教宗国", "大公国", "共和国", "帝国",
        "王国", "公国", "酋邦",
    ):
        if cand in text:
            if cand == "合众国":
                return "联邦"
            if cand == "教宗国":
                return "教廷"
            return cand
    by_law = {
        "law_monarchy": "王国",
        "law_social_monarchy": "王国",
        "law_presidential_republic": "共和国",
        "law_parliamentary_republic": "共和国",
        "law_council_republic": "共和国",
        "law_theocracy": "教廷",
        "law_chiefdom": "部族",
        "law_corporate_state": "国家",
        "law_colonial_administration": "属地",
    }
    if govt_law in by_law:
        return by_law[govt_law]
    if style_id == "tribal_custom":
        return "部族"
    if style_id == "classical_imperial":
        return "本朝"
    return "本国"


def _resolve_ruler_title(data):
    return str(data.get("ruler_title") or "").strip()


def _resolve_subject_term(style_id, cat, dop, active_set, govt_law=""):
    """动态主体称谓: 人民 / 教民 / 部众 / 臣民 / 国民 / 公民。"""
    if style_id == "revolutionary_charter" or cat == "council_republic" or govt_law == "law_council_republic" or dop == "law_anarchy":
        return "人民"
    if style_id == "theocratic_canon" or cat == "theocracy" or govt_law == "law_theocracy":
        return "教民"
    if style_id == "tribal_custom" or cat == "chiefdom" or govt_law == "law_chiefdom":
        return "部众"
    if "law_subjecthood" in active_set:
        return "臣民"
    is_monarch = (
        cat in ("monarchy", "social_monarchy")
        or govt_law in ("law_monarchy", "law_social_monarchy")
        or style_id == "royal_edict"
    )
    if is_monarch and (dop in _AUTOCRATIC_DOPS or not dop):
        return "臣民"
    if dop == "law_bakufu":
        return "臣民"
    if style_id == "organic_state":
        return "国民"
    return "公民"


def _resolve_doc_title(country_full, state_short, style_id, cat, dop, govt_zh):
    """按正式国名 × 文体 × 政体生成动态宪法总题。"""
    base = country_full or "本国"
    if style_id == "theocratic_canon":
        if "教宗" in base or "教廷" in str(govt_zh):
            return f"{base}宗座宪章"
        return f"{base}神圣教法宪章"
    if style_id == "revolutionary_charter":
        if dop == "law_anarchy":
            return f"{base}自由公社盟约"
        return f"{base}根本法"
    if style_id == "organic_state":
        return f"{base}国家宪章"
    if style_id == "tribal_custom":
        return f"{base}部族盟约"
    if style_id == "classical_imperial":
        if dop == "law_bakufu" or "幕府" in base:
            return f"{base}法度与国制"
        if dop in _ELECTORAL_DOPS or cat == "social_monarchy":
            return f"{base}钦定宪法大纲"
        return f"{base}会典国制"
    if style_id == "royal_edict":
        if "苏丹" in str(govt_zh) or "汗" in str(govt_zh) or "埃米尔" in str(govt_zh):
            return f"{base}御前法典"
        return f"{base}王家敕法"
    # modern_statute
    if cat in ("monarchy", "social_monarchy") and "帝国" not in base and "帝国" not in str(govt_zh):
        return f"{base}宪章"
    return f"{base}宪法"


def resolve_constitution_lexicon(data, style_id=None, active_amendments=None):
    """派生全套动态宪政词槽与文档标题。"""
    data = data or {}
    active_set = set(data.get("active_laws") or ())
    govt_law = _govt_law_of(data)
    dop = _dop_law_of(data)
    women_law = _women_law_of(data)
    if style_id is None:
        style_id = resolve_constitution_style(data)
    try:
        import style as _st
        sphere = _st.style_sphere_from_data(data)
        cat = _st.govt_category(data)
    except Exception:
        sphere = "other"
        cat = "other"

    # 正式国名与两院名称复用 journal.py
    country_raw = str(data.get("player") or "").strip()
    govt_raw = str(data.get("govt") or "").strip()
    country_full = str(data.get("player_full") or "").strip() or country_raw
    upper_ch = "上议院"
    lower_ch = "众议院"
    has_el = dop in _ELECTORAL_DOPS or dop == "law_single_party_state"
    try:
        import journal as _j
        fc = _j.full_country_name(
            country_raw, govt_raw,
            govt_law=govt_law,
            govt_key=data.get("govt_key"),
        )
        if fc:
            country_full = fc
    except Exception:
        pass
    try:
        import journal as _j
        ch = _j.chamber_names(data) or {}
        if ch.get("upper"):
            upper_ch = ch["upper"]
        if ch.get("lower"):
            lower_ch = ch["lower"]
    except Exception:
        pass

    state_short = _extract_state_short(country_full, govt_raw, govt_law, style_id)
    ruler = _resolve_ruler_title(data)
    subject = _resolve_subject_term(style_id, cat, dop, active_set, govt_law=govt_law)
    state_rel = str(data.get("state_religion") or "").strip() or "国教"

    # 行政中枢 {GOVERNMENT}
    if style_id == "classical_imperial":
        if dop == "law_bakufu" or "幕府" in country_full:
            government = "幕府"
        elif dop in _ELECTORAL_DOPS:
            government = "内阁朝廷"
        else:
            government = "朝廷"
    elif style_id == "royal_edict":
        government = "王廷与迪万" if sphere == "islam" else "王廷"
    elif style_id == "theocratic_canon":
        government = "教廷" if ("天主" in state_rel or "教宗" in country_full) else "教政中枢"
    elif style_id == "revolutionary_charter":
        government = "公社联席会" if dop == "law_anarchy" else "人民委员会"
    elif style_id == "tribal_custom":
        government = "长老议事会"
    elif style_id == "organic_state":
        government = "国家政府"
    else:
        government = f"{state_short}政府" if state_short not in ("本国", "本朝", "国家") else "政府"

    # 基层官署/行政机关 {AUTHORITY}
    authority_map = {
        "classical_imperial": "官府",
        "royal_edict": "官署",
        "theocratic_canon": "教区与官署",
        "tribal_custom": "部族头人",
        "revolutionary_charter": "国家机关",
        "organic_state": "国家主管机关",
        "modern_statute": "主管机关",
    }
    authority = authority_map.get(style_id, "主管机关")

    chambers = f"{upper_ch}、{lower_ch}" if has_el else upper_ch

    # 跨法条联动: 妇女选举权 & 奴隶制
    has_women_suffrage = (women_law == "law_womens_suffrage")
    gender_qual = "成年" if has_women_suffrage else "成年男性"
    gender_suffix = "（男女平等）" if has_women_suffrage else ""
    free_qual = "自由身" if bool(active_set & _ACTIVE_SLAVERY_LAWS) else ""

    # Tier 1 修正案联动槽位 (年龄 / 主导党 / 法团偏向)
    cfg = load_lexicon_config()
    age_map = cfg.get("voting_age_prefixes") or {}
    party_map = cfg.get("party_dominance_names") or {}
    corp_map = cfg.get("corporate_bias_names") or {}

    ams = active_amendments if active_amendments is not None else (data.get("active_amendments") or [])
    min_age_prefix = ""
    ruling_party = "法定执政党"
    corporate_bias = ""
    for am in ams:
        if not isinstance(am, dict):
            continue
        t = str(am.get("type") or "")
        if t in age_map and not min_age_prefix:
            min_age_prefix = age_map[t]
        if t in party_map:
            ruling_party = party_map[t]
        if t in corp_map:
            corporate_bias = corp_map[t]

    age_gender = ("" if has_women_suffrage else "男性") if min_age_prefix else gender_qual
    voter_group = f"{min_age_prefix}{free_qual}{age_gender}{subject}{gender_suffix}"
    doc_title = _resolve_doc_title(country_full, state_short, style_id, cat, dop, govt_raw)

    base_lex = {
        "COUNTRY": country_full or "本国",
        "STATE": state_short,
        "RULER": ruler,
        "SUBJECT": subject,
        "GOVERNMENT": government,
        "AUTHORITY": authority,
        "UPPER_CHAMBER": upper_ch,
        "LOWER_CHAMBER": lower_ch,
        "CHAMBERS": chambers,
        "STATE_RELIGION": state_rel,
        "GENDER_QUAL": gender_qual,
        "GENDER_SUFFIX": gender_suffix,
        "FREE_QUAL": free_qual,
        "MIN_AGE_PREFIX": min_age_prefix,
        "VOTER_GROUP": voter_group,
        "RULING_PARTY": ruling_party,
        "CORPORATE_BIAS": corporate_bias,
        "_doc_title": doc_title,
        "_style_id": style_id,
        "_has_elections": has_el,
        "_has_women_suffrage": has_women_suffrage,
        "_dop_law": dop,
        "_govt_law": govt_law,
        "_sphere": sphere,
        "_cat": cat,
    }
    el_profile = build_electoral_law_profile(
        data, style_id=style_id, lex=base_lex, amendments=ams
    )
    base_lex.update(el_profile["slots"])
    base_lex["_electoral_profile"] = el_profile
    return base_lex


def _safe_format(template, slots):
    """安全渲染 {SLOT} 模板; 未知占位符留空不崩溃, 清理多余标点与重复词。"""
    if not template:
        return ""
    def _repl(m):
        k = m.group(1)
        val = slots.get(k)
        return "" if val is None else str(val)
    text = re.sub(r"\{([A-Z0-9_]+)\}", _repl, str(template))
    # 清理相邻重复标点或空格
    text = re.sub(r"。。+", "。", text)
    text = re.sub(r"，，+", "，", text)
    text = re.sub(r"（\s*）", "", text)
    return text.strip()


def clean_amendment_prose(text, state_term="我国"):
    """清洗游戏本地化修正案里的第三人称游戏腔 ('该国家'/'该国') 与残余模板标记。"""
    s = str(text or "").strip()
    if not s:
        return ""
    # 去掉 Victoria 3 提示信息段落 (@information!...)
    s = re.sub(r"(?:\\n|\n)+@information!.*$", "", s, flags=re.S).strip()
    s = re.sub(r"@information!.*$", "", s, flags=re.S).strip()
    # 展开残余本地化占位符
    if "$" in s or "[" in s or "@" in s or "#" in s:
        try:
            from journal_save import _resolve_loc_prose
            s = _resolve_loc_prose(s)
        except Exception:
            pass
    # 第三人称游戏词转第一/本国视角
    s = s.replace("该国家", state_term).replace("该国", state_term)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _style_register(style_id):
    cfg = load_lexicon_config()
    info = (cfg.get("styles") or {}).get(style_id) or {}
    return info.get("register") or "modern"


def _pick_amendment_template(entry, style_id):
    """从修正案条目中选取最匹配当前文体的模板 (精确 style_id > register > default)。"""
    tmpls = entry.get("templates") or {}
    if isinstance(tmpls, str):
        return tmpls
    if style_id in tmpls:
        return tmpls[style_id]
    reg = _style_register(style_id)
    if reg in tmpls:
        return tmpls[reg]
    for fb in ("modern_statute", "modern", "default"):
        if fb in tmpls:
            return tmpls[fb]
    return next(iter(tmpls.values()), "") if tmpls else ""


def _law_variant_key(law_key, lex):
    """跨法条子变体键选择 (如君主制依专制/立宪二分)。"""
    if law_key in ("law_monarchy", "law_social_monarchy"):
        return f"{law_key}@constitutional" if lex.get("_has_elections") else f"{law_key}@autocratic"
    return law_key


def render_law_clause(law_key, data, *, amendments=None, style_id=None, lex=None, fallback_desc=""):
    """渲染单条法律的最终宪法条文，并完成三层修正案融合。

    返回:
        (final_clause: str, processed_amendments: list[dict])
    其中每条 processed_amendment 带:
        merged (bool): 是否已熔入正文
        display_kind ("merged"|"article"|"note"): 前端呈现层级
        added_date_zh (str): 中文施行日期 (如 '1836年1月1日')
    """
    canon_key = _LAW_ALIASES.get(law_key, law_key)
    if style_id is None:
        style_id = resolve_constitution_style(data)
    if lex is None:
        lex = resolve_constitution_lexicon(data, style_id=style_id)

    style_clauses = load_style_clauses(style_id)
    var_key = _law_variant_key(canon_key, lex)
    base_tmpl = (
        style_clauses.get(var_key)
        or style_clauses.get(canon_key)
        or load_style_clauses("modern_statute").get(var_key)
        or load_style_clauses("modern_statute").get(canon_key)
    )
    if not base_tmpl:
        # 回退旧扁平语料或游戏官方描述
        try:
            import journal as _j
            base_tmpl = _j._load_constitution_corpus().get(canon_key) or ""
        except Exception:
            base_tmpl = ""
    if not base_tmpl:
        base_tmpl = fallback_desc or ""

    # 针对挂在本法条上的修正案, 先构建本法条局部词槽 (避免其他法条的修正案串槽)
    local_slots = dict(lex)
    cfg = load_lexicon_config()
    age_map = cfg.get("voting_age_prefixes") or {}
    party_map = cfg.get("party_dominance_names") or {}
    corp_map = cfg.get("corporate_bias_names") or {}

    ams = list(amendments or [])
    am_catalog = load_amendment_catalog()

    # 检查本条法律上是否直接挂有投票年龄 / 主导党 / 法团偏向修正案
    local_age = ""
    for am in ams:
        t = str(am.get("type") or "")
        if t in age_map:
            local_age = age_map[t]
        if t in party_map:
            local_slots["RULING_PARTY"] = party_map[t]
        if t in corp_map:
            local_slots["CORPORATE_BIAS"] = corp_map[t]
    local_slots["MIN_AGE_PREFIX"] = local_age
    local_age_gender = (
        ("" if local_slots.get("_has_women_suffrage") else "男性")
        if local_age else local_slots["GENDER_QUAL"]
    )
    local_slots["VOTER_GROUP"] = (
        f"{local_age}{local_slots['FREE_QUAL']}{local_age_gender}"
        f"{local_slots['SUBJECT']}{local_slots['GENDER_SUFFIX']}"
    )
    # 针对挂在选举法上的局部年龄/主导党修正案同步刷新法定年龄与被选举权槽位
    if canon_key in _ELECTORAL_DOPS or canon_key == "law_single_party_state":
        loc_profile = build_electoral_law_profile(
            data, style_id=style_id, lex=local_slots, amendments=ams, dop_override=canon_key
        )
        local_slots.update(loc_profile["slots"])

    # ---- 三层修正案分流 ----
    # Tier 1: rewrite (replace_clause / slot_only / append_primary)
    # Tier 2: inline (续接进正文)
    # Tier 3: standalone (独立附款 / 政治让步附注 / 未知 Mod)
    clause_tmpl = base_tmpl
    tier1_appends = []
    tier2_appends = []
    processed = []

    for am in ams:
        item = dict(am)
        item["added_date_zh"] = format_zh_date(item.get("added_date"))
        typ = str(item.get("type") or "")
        entry = am_catalog.get(typ)

        # 政治让步固定走 Tier 3 轻量附注
        if item.get("kind") == "concession":
            item["desc"] = clean_amendment_prose(item.get("desc") or "", state_term=local_slots["STATE"])
            item["merged"] = False
            item["display_kind"] = "note"
            processed.append(item)
            continue

        if not entry:
            # 第三方 Mod 或未收录修正案: 清洗后安全兜底后置
            item["desc"] = clean_amendment_prose(item.get("desc") or "", state_term=local_slots["STATE"])
            item["merged"] = False
            item["display_kind"] = "article"
            processed.append(item)
            continue

        tier = entry.get("tier") or "standalone"
        action = entry.get("action") or "inline"
        tmpl = _pick_amendment_template(entry, style_id)

        if tier == "rewrite":
            if action == "replace_clause" and tmpl:
                clause_tmpl = tmpl
            elif action == "slot_only":
                # 槽位已由 local_slots 注入基础条文 (如投票年龄 18/21/25, 或一党制党名)
                # 若基础条文未包含对应槽位，则追加简短补充句兜底
                slot_name = entry.get("slot") or ""
                if slot_name and f"{{{slot_name}}}" not in clause_tmpl and tmpl:
                    tier1_appends.append(tmpl)
            elif tmpl:
                tier1_appends.append(tmpl)
            item["desc"] = _safe_format(tmpl, local_slots) if tmpl else clean_amendment_prose(
                item.get("desc") or "", state_term=local_slots["STATE"]
            )
            item["merged"] = True
            item["display_kind"] = "merged"
            processed.append(item)
        elif tier == "inline":
            if tmpl:
                tier2_appends.append(tmpl)
            item["desc"] = _safe_format(tmpl, local_slots) if tmpl else clean_amendment_prose(
                item.get("desc") or "", state_term=local_slots["STATE"]
            )
            item["merged"] = True
            item["display_kind"] = "merged"
            processed.append(item)
        else:
            # Tier 3: standalone (独立增修专条 / 局势附注)
            if tmpl:
                item["desc"] = _safe_format(tmpl, local_slots)
            else:
                item["desc"] = clean_amendment_prose(item.get("desc") or "", state_term=local_slots["STATE"])
            item["merged"] = False
            item["display_kind"] = entry.get("display_kind") or "article"
            processed.append(item)

    parts = [_safe_format(clause_tmpl, local_slots)]
    for t in tier1_appends + tier2_appends:
        rendered = _safe_format(t, local_slots)
        if rendered:
            parts.append(rendered)

    final_clause = "".join(
        p if p.endswith(("。", "！", "？", "”")) else (p + "。")
        for p in parts if p
    )
    return final_clause, processed


def build_constitution_groups(data):
    """构建完整宪法结构 (groups, other_amendments, meta)。

    替代 journal._constitution_law_groups 的核心实现，保持完全兼容的返回字段，
    并额外产出风格、动态总题、章节变体名与已融合条文。
    """
    import journal as _j

    active = [l for l in (data.get("active_laws") or []) if l]
    cat = _j._law_catalog()
    fb_gmap, fb_gzh, fb_names = _offline_law_group_fallback()
    gmap = dict(fb_gmap)
    gmap.update(cat.get("law_group") or {})
    gzh = dict(fb_gzh)
    gzh.update(cat.get("group_zh") or {})
    names = dict(fb_names)
    names.update(cat.get("law_name") or {})
    descs = cat.get("law_desc") or {}
    ams = [a for a in (data.get("active_amendments") or []) if isinstance(a, dict)]
    used = set()

    style_id = resolve_constitution_style(data)
    lex = resolve_constitution_lexicon(data, style_id=style_id, active_amendments=ams)
    cfg = load_lexicon_config()
    style_meta = (cfg.get("styles") or {}).get(style_id) or {}
    ch_title_map = (cfg.get("chapter_titles") or {}).get(style_id) or {}
    ch_title_default = (cfg.get("chapter_titles") or {}).get("default") or {}

    def take_amendments(law_key):
        mine = []
        for i, am in enumerate(ams):
            if i in used:
                continue
            if am.get("law_key") == law_key:
                mine.append(_j._constitution_amendment_item(am))
                used.add(i)
        return mine

    def law_item(key):
        name = names.get(key) or _j.law_zh(key)
        mine = take_amendments(key)
        clause, processed_ams = render_law_clause(
            key, data, amendments=mine, style_id=style_id, lex=lex,
            fallback_desc=descs.get(key) or "",
        )
        return {
            "key": key,
            "zh": name,
            "clause": clause,
            "amendments": processed_ams,
        }

    groups = []
    seen = set()
    for ch_key, default_title, laws in _j.CONSTITUTION_CHAPTERS:
        key = next((l for l in active if l in laws), None)
        if not key:
            continue
        seen.add(key)
        no = len(groups) + 1
        title = ch_title_map.get(ch_key) or ch_title_default.get(ch_key) or default_title
        groups.append({
            "key": gmap.get(key) or key,
            "title": title,
            "chapter": _CN_NUM[no] if no < len(_CN_NUM) else str(no),
            "no": no,
            "laws": [law_item(key)],
        })

    buckets = {}
    for key in active:
        if key in seen:
            continue
        buckets.setdefault(gmap.get(key) or "_other", []).append(key)

    order = [g for g in _j._LAW_GROUP_ORDER if g in buckets]
    order += sorted(g for g in buckets if g not in order and g != "_other")
    if "_other" in buckets:
        order.append("_other")

    for g in order:
        groups.append({
            "key": g,
            "title": gzh.get(g) or ("其他法律" if g == "_other" else g),
            "chapter": None,
            "no": None,
            "laws": [law_item(k) for k in buckets[g]],
        })

    others = []
    for i, am in enumerate(ams):
        if i in used:
            continue
        item = _j._constitution_amendment_item(am)
        item["added_date_zh"] = format_zh_date(item.get("added_date"))
        item["desc"] = clean_amendment_prose(item.get("desc") or "", state_term=lex["STATE"])
        item["merged"] = False
        item["display_kind"] = "note" if item.get("kind") == "concession" else "article"
        others.append(item)

    meta = {
        "doc_title": lex["_doc_title"],
        "style_id": style_id,
        "style_name": style_meta.get("name") or style_id,
        "lexicon": {
            "country": lex["COUNTRY"],
            "state": lex["STATE"],
            "ruler": lex["RULER"],
            "subject": lex["SUBJECT"],
            "government": lex["GOVERNMENT"],
            "upper_chamber": lex["UPPER_CHAMBER"],
            "lower_chamber": lex["LOWER_CHAMBER"],
            "state_religion": lex["STATE_RELIGION"],
            "women_suffrage": lex["_has_women_suffrage"],
        },
    }
    return groups, others, meta


def build_constitution_payload(data):
    """宪法专页与 constitution_<年>.json 的完整载荷 (含根本法、修正案融合与社会演变单行小法律)。"""
    import journal as _j

    groups, others, meta = build_constitution_groups(data)
    chapters = []
    for g in groups:
        if not g.get("chapter"):
            continue
        for law in g["laws"]:
            chapters.append({
                "no": g["no"],
                "cn_no": g["chapter"],
                "title": g["title"],
                "law_key": law["key"],
                "law_zh": law["zh"],
                "clause": law["clause"],
                "amendments": law["amendments"],
            })
    ams = [a for a in (data.get("active_amendments") or []) if isinstance(a, dict)]
    lex_full = resolve_constitution_lexicon(
        data, style_id=meta["style_id"], active_amendments=ams
    )
    minor_groups, minor_count, soc_metrics = build_minor_laws(
        data, style_id=meta["style_id"], lex=lex_full
    )
    off_langs = data.get("official_languages") or []
    off_lang_zh = [x["zh"] for x in off_langs if isinstance(x, dict) and x.get("zh")]
    el_prof = lex_full.get("_electoral_profile") or build_electoral_law_profile(
        data, style_id=meta["style_id"], lex=lex_full, amendments=ams
    )
    # 去除内部 slots 冗余字典，保留对外稳定结构化选举法摘要
    el_public = {k: v for k, v in el_prof.items() if k != "slots"}
    return {
        "year": data.get("year"),
        "country": meta["lexicon"]["country"] or (data.get("player") or ""),
        "player": data.get("player") or "",
        "govt": _j.GOVT_NAMES.get(data.get("govt", ""), data.get("govt", "")),
        "official_languages": off_lang_zh,
        "doc_title": meta["doc_title"],
        "style_id": meta["style_id"],
        "style_name": meta["style_name"],
        "lexicon": meta["lexicon"],
        "electoral_law": el_public,
        "law_count": sum(len(g["laws"]) for g in groups),
        "groups": groups,
        "chapters": chapters,
        "other_amendments": others,
        "minor_law_count": minor_count,
        "minor_law_groups": minor_groups,
        "society_metrics": soc_metrics,
    }


def _rebuild_session_constitutions(session_dir):
    """基于会话 data/raw_<年>.json (辅以 snapshot_<年>.json 的 state_facts) 重建全部 constitution_<年>.json。"""
    import journal as _j

    data_dir = os.path.join(session_dir, "data")
    if not os.path.isdir(data_dir):
        return 0
    count = 0
    for fn in sorted(os.listdir(data_dir)):
        m = re.fullmatch(r"raw_(\d{4})\.json", fn)
        if not m:
            continue
        yr = m.group(1)
        raw_path = os.path.join(data_dir, fn)
        try:
            with open(raw_path, "r", encoding="utf-8") as fp:
                d = json.load(fp)
        except Exception:
            continue
        if not isinstance(d, dict) or not d.get("active_laws"):
            continue
        # 补齐 state_facts (若 raw 未带则从同年份 snapshot 读取, 供城镇化等级门控)
        if "max_urban_lv" not in d and "state_facts" not in d:
            snap_path = os.path.join(data_dir, f"snapshot_{yr}.json")
            if os.path.isfile(snap_path):
                try:
                    with open(snap_path, "r", encoding="utf-8") as sfp:
                        sd = json.load(sfp) or {}
                    if isinstance(sd.get("state_facts"), dict):
                        d["state_facts"] = sd["state_facts"]
                except Exception:
                    pass
        if _j.write_constitution_json(d, data_dir):
            count += 1
    return count


def _cli():
    import sys
    args = sys.argv[1:]
    if not args or args[0] != "rebuild":
        print("用法: python constitution.py rebuild [国家名 ... | --all]")
        return 1
    out_root = os.path.join(_ROOT, "output")
    targets = args[1:]
    if not targets or "--all" in targets:
        folders = sorted(
            d for d in os.listdir(out_root)
            if os.path.isdir(os.path.join(out_root, d))
        ) if os.path.isdir(out_root) else []
    else:
        folders = targets
    total = 0
    for name in folders:
        sdir = os.path.join(out_root, name)
        if not os.path.isdir(sdir):
            print(f"跳过不存在的会话目录: {name}")
            continue
        n = _rebuild_session_constitutions(sdir)
        print(f"[{name}] 重建宪法 JSON {n} 份")
        total += n
    print(f"完成，共重建 {total} 份 constitution_<年>.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())


