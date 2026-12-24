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
import legal_status as LS

EVENTS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "peer_events")

ALLOWED_PLACEHOLDERS = frozenset({
    "year", "age", "from_place", "to_place", "cur_place", "cur_state", "home_place",
    "enemy", "war_summary", "colony_name", "colony_loss_reason", "role", "workplace",
    "job_verb", "law_name", "tech_name", "company_name", "merger_desc", "movement_name",
    "disease_name", "inflation_text", "stock_text", "living_diff", "new_govt", "capital",
    "birth_rate_text", "death_rate_text",
    "guardian", "legal_status_label", "women_law_name", "slavery_mode_name",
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
    "women_law_any", "women_law_not", "slavery_mode_any", "slavery_mode_not",
    "min_death_rate", "min_hazard", "min_sol_ratio", "max_sol_ratio",
})

ALLOWED_LEGAL_MODES = frozenset({"universal", "mediated", "independent", "male_or_institution"})
ALLOWED_LEGAL_DOMAINS = frozenset({
    "person", "family", "property", "contract", "labor", "migration", "voting",
    "public_office", "movement", "health", "care", "education", "finance",
    "inheritance", "marriage", "custody", "other",
})
ALLOWED_CAPABILITIES = frozenset({
    "property", "contract", "wage_work", "field_work", "family_field_work", "vote",
    "independent_move", "office", "gentry", "finance",
})
ALLOWED_WORK_CONTEXT = frozenset({
    "any", "child", "student", "family", "bonded", "unemployed", "wage",
    "self_employed", "field", "factory", "office", "shop", "home", "military", "retired",
})
ALLOWED_ASSET_CONTEXT = frozenset({
    "any", "none", "small_savings", "shop", "land", "home", "property", "finance", "inheritance",
})
ALLOWED_FAMILY_CONTEXT = frozenset({
    "any", "child", "unmarried", "married", "widowed", "parent", "has_children",
    "caregiver", "orphan",
})
ALLOWED_TONES = frozenset({"positive", "neutral", "mixed", "setback"})
ALLOWED_REQUIRES_KEYS = frozenset({
    "gender", "tiers", "place_kind_in", "health_none", "health_any", "tags_all", "tags_none",
    "married", "has_children", "min_literacy", "macro", "legal_status_in", "legal_status_not",
    "ever_enslaved", "household_debt_bonded", "women_law_in", "women_law_not",
    "marital_status_in", "min_children", "max_children", "min_savings_mhc", "max_savings_mhc",
    "home_tenure_in", "work_status_in", "pop_type_in", "capabilities_all", "capabilities_any",
    "serf_origin", "legal_transition_in",
})
ALLOWED_EFFECT_KEYS = frozenset({
    "add_health", "add_tags", "children_delta", "mark_note", "move_to", "parent_lost",
    "remove_tags", "schedule_chain", "set_married", "set_role_kind", "sol_perm_delta",
    "sol_temp_delta", "temp_years", "tier_shift", "savings_mhc_delta", "set_savings_mhc",
    "set_work_status", "home_tenure_set", "set_marital_status",
    "set_household_debt_bonded", "set_legal_status",
})
ALLOWED_WORK_STATUS = frozenset({
    "child", "student", "family", "wage", "self_employed", "bonded", "unemployed", "retired",
})
ALLOWED_HOME_TENURE = frozenset({
    "kin", "spouse_family", "rented", "employer", "owned_small", "owned_courtyard",
})
_EXPANSION_PREFIXES = ("rts_", "famx_", "ecox_", "hlth_", "migx_", "warx_", "care_",
                       "colx_", "lawx_", "polx_", "techx_", "persx_")
_EXPANSION_CHAIN_IDS = ("C13", "C14", "C15", "C16", "C17", "C18")
_EMPLOYMENT_ROLE_KINDS = frozenset({
    "soldier", "officer", "clerk", "machinist", "shopkeeper", "pioneer",
    "repatriate", "laborer", "craftsman", "light_job", "unemployed",
})
_WAGE_ROLE_KINDS = frozenset({
    "soldier", "officer", "clerk", "machinist", "repatriate", "laborer", "light_job",
})
_SELF_ROLE_KINDS = frozenset({"shopkeeper", "pioneer", "craftsman"})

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
    """离线校验事件库完整性（schema v2 + 旧 96 兼容）。

    基础检查对所有事件生效：必填键、链目标、占位符、macro 白名单、零负向词。
    对 `generation=="expansion"` 的新事件追加 v2 约束：legal_mode/legal_domain/
    capabilities/work_context/asset_context/family_context/tone、独立行为能力门、
    禁止无条件 tier_shift、法权与职业/迁徙/居住效果一致、负向词全字段扫描。
    """
    if events is None:
        events, by_id = load_event_library(force_reload=True)
    else:
        by_id = {e["id"]: e for e in events if isinstance(e, dict) and e.get("id")}
    errs = []
    neg_re = re.compile(r"不要|请勿|勿|禁止|避免|切勿|不得|别 |严禁|不可|不再|除非")
    seen = set()

    def _scan_text(eid, where, txt):
        txt = str(txt or "")
        for ph in _PLACEHOLDER_RE.findall(txt):
            if ph not in ALLOWED_PLACEHOLDERS:
                errs.append(f"{eid}.{where}: 越权占位符 {{{ph}}}")
        if txt and neg_re.search(txt):
            errs.append(f"{eid}.{where} 含负向词: {txt[:80]}")

    for ev in events:
        eid = ev.get("id", "?")
        if eid in seen:
            errs.append(f"{eid}: id 重复")
        seen.add(eid)
        for req_k in ("category", "title", "age_range", "node_template"):
            if req_k not in ev:
                errs.append(f"{eid}: 缺少必填键 {req_k}")
        req = ev.get("requires") or {}
        if not isinstance(req, dict):
            errs.append(f"{eid}: requires 必须是对象")
            req = {}
        macro = req.get("macro") or {}
        if not isinstance(macro, dict):
            errs.append(f"{eid}: macro 必须是对象")
            macro = {}
        for mk in macro:
            if mk not in ALLOWED_MACRO_KEYS:
                errs.append(f"{eid}: 非法 macro 键 {mk}")
        eff = ev.get("effects") or {}
        if not isinstance(eff, dict):
            errs.append(f"{eid}: effects 必须是对象")
            eff = {}
        for ch in (eff.get("schedule_chain") or []):
            nid = ch.get("next_event_id")
            if nid not in by_id:
                errs.append(f"{eid}: schedule_chain 目标不存在 {nid}")
        nt = ev.get("node_template") or {}
        for fld in ("role", "event", "link"):
            _scan_text(eid, f"node_template.{fld}", nt.get(fld))
        _scan_text(eid, "brief_cue", ev.get("brief_cue"))
        _scan_text(eid, "mark_note", eff.get("mark_note"))
        _scan_text(eid, "title", ev.get("title"))

        expansion = (ev.get("generation") == "expansion"
                     or str(eid).startswith(_EXPANSION_PREFIXES))
        mode = ev.get("legal_mode")
        if mode is not None and mode not in ALLOWED_LEGAL_MODES:
            errs.append(f"{eid}: 非法 legal_mode {mode}")
        if not expansion:
            continue

        required = ("schema_version", "generation", "legal_domain", "legal_mode",
                    "severity", "priority", "tone", "capabilities", "work_context",
                    "asset_context", "family_context", "requires", "weight", "effects",
                    "brief_cue")
        for rk in required:
            if rk not in ev:
                errs.append(f"{eid}: 缺少 v2 必填键 {rk}")
        if ev.get("schema_version") != 2:
            errs.append(f"{eid}: schema_version 应为 2")
        if mode not in ALLOWED_LEGAL_MODES:
            errs.append(f"{eid}: legal_mode 缺失或非法")
        if ev.get("legal_domain") not in ALLOWED_LEGAL_DOMAINS:
            errs.append(f"{eid}: 非法 legal_domain {ev.get('legal_domain')}")
        if ev.get("severity") not in ("light", "medium", "heavy"):
            errs.append(f"{eid}: 非法 severity {ev.get('severity')}")
        if ev.get("priority") not in ("normal", "high", "critical"):
            errs.append(f"{eid}: 非法 priority {ev.get('priority')}")
        if ev.get("tone") not in ALLOWED_TONES:
            errs.append(f"{eid}: 非法 tone {ev.get('tone')}")
        if ev.get("category") not in ("war", "migration", "colony", "economy", "family",
                                      "health", "law", "tech", "politics", "personal",
                                      "rights", "care"):
            errs.append(f"{eid}: 非法 category {ev.get('category')}")
        caps = ev.get("capabilities")
        if not isinstance(caps, list):
            errs.append(f"{eid}: capabilities 必须是数组")
            caps = []
        for c in caps:
            if c not in ALLOWED_CAPABILITIES:
                errs.append(f"{eid}: 非法 capability {c}")
        if mode == "independent" and not caps:
            errs.append(f"{eid}: independent 事件必须至少声明一项 capability")
        for field, allowed in (("work_context", ALLOWED_WORK_CONTEXT),
                               ("asset_context", ALLOWED_ASSET_CONTEXT),
                               ("family_context", ALLOWED_FAMILY_CONTEXT)):
            val = ev.get(field)
            if not isinstance(val, list) or not val:
                errs.append(f"{eid}: {field} 必须是非空数组")
                continue
            for v in val:
                if v not in allowed:
                    errs.append(f"{eid}: 非法 {field} 值 {v}")
        for rk in req:
            if rk not in ALLOWED_REQUIRES_KEYS:
                errs.append(f"{eid}: 非法 requires 键 {rk}")
        # 独立事件的 legal_domain 与 capability 对齐
        dom = ev.get("legal_domain")
        need_caps = {
            "property": {"property", "contract", "finance"},
            "contract": {"contract", "property", "finance"},
            "finance": {"finance", "property", "contract"},
            "inheritance": {"property", "contract", "finance"},
            "voting": {"vote"},
            "public_office": {"office", "gentry"},
            "migration": {"independent_move"},
            "labor": {"wage_work", "contract", "property"},
        }.get(dom)
        if mode == "independent" and need_caps and not (set(caps) & need_caps):
            errs.append(f"{eid}: 独立 {dom} 事件缺少匹配 capability {sorted(need_caps)}")
        # effects 合法性 + 法权一致性
        for ek in eff:
            if ek not in ALLOWED_EFFECT_KEYS:
                errs.append(f"{eid}: 非法 effect 键 {ek}")
        if int(eff.get("tier_shift") or 0) != 0:
            errs.append(f"{eid}: 新事件禁止 tier_shift")
        if mode in ("universal", "mediated"):
            if eff.get("move_to"):
                errs.append(f"{eid}: {mode} 事件不可 move_to")
            if eff.get("set_role_kind") in _EMPLOYMENT_ROLE_KINDS:
                errs.append(f"{eid}: {mode} 事件不可设置受雇/独立角色 {eff.get('set_role_kind')}")
            if eff.get("home_tenure_set") in ("owned_small", "owned_courtyard"):
                errs.append(f"{eid}: {mode} 事件不可设置自有产权居住 {eff.get('home_tenure_set')}")
        if mode == "independent":
            if eff.get("move_to") and "independent_move" not in caps:
                errs.append(f"{eid}: move_to 需要 independent_move capability")
            rk0 = eff.get("set_role_kind")
            if (rk0 in _WAGE_ROLE_KINDS or rk0 == "unemployed") and "wage_work" not in caps:
                errs.append(f"{eid}: 设置受雇/失业状态需要 wage_work capability")
            if rk0 in ("shopkeeper", "craftsman") and not (set(caps) & {"property", "contract", "finance"}):
                errs.append(f"{eid}: 设置自营/手艺角色需要 property/contract/finance capability")
            if rk0 in ("pioneer", "repatriate") and "independent_move" not in caps:
                errs.append(f"{eid}: 迁徙/拓殖角色需要 independent_move capability")
            if eff.get("home_tenure_set") in ("owned_small", "owned_courtyard") and not (
                    set(caps) & {"property", "finance"}):
                errs.append(f"{eid}: 自有产权居住需要 property/finance capability")
        rk = eff.get("set_role_kind")
        if rk and rk not in _ROLE_KIND_POP:
            errs.append(f"{eid}: 非法 set_role_kind {rk}")
        if eff.get("set_work_status") and eff["set_work_status"] not in ALLOWED_WORK_STATUS:
            errs.append(f"{eid}: 非法 set_work_status {eff['set_work_status']}")
        if eff.get("home_tenure_set") and eff["home_tenure_set"] not in ALLOWED_HOME_TENURE:
            errs.append(f"{eid}: 非法 home_tenure_set {eff['home_tenure_set']}")
        if eff.get("set_marital_status") and eff["set_marital_status"] not in ("unmarried", "married", "widowed"):
            errs.append(f"{eid}: 非法 set_marital_status {eff['set_marital_status']}")
        for nk in ("savings_mhc_delta", "set_savings_mhc"):
            if nk in eff and not isinstance(eff[nk], (int, float)):
                errs.append(f"{eid}: {nk} 必须是数字")
        if "set_household_debt_bonded" in eff and not isinstance(eff["set_household_debt_bonded"], bool):
            errs.append(f"{eid}: set_household_debt_bonded 必须是布尔")
        # 扩展事件 references 的 laws 必须真实存在
        for mk in ("any_laws", "exclude_laws", "enacted_any"):
            for lk in (macro.get(mk) or []):
                if lk not in J.LAW_NAMES:
                    errs.append(f"{eid}: 未知法律 key {lk}")
        # variants：只允许覆盖文案，不含 effects；占位符/负向词同样扫描
        variants = ev.get("variants")
        if variants is not None:
            if not isinstance(variants, list):
                errs.append(f"{eid}: variants 必须是数组")
            else:
                for vi, var in enumerate(variants):
                    if not isinstance(var, dict) or not var.get("when"):
                        errs.append(f"{eid}.variants[{vi}]: 缺少 when")
                        continue
                    if "effects" in var:
                        errs.append(f"{eid}.variants[{vi}]: variant 不可覆盖 effects")
                    vnt = var.get("node_template") or {}
                    for fld in ("role", "event", "link"):
                        _scan_text(eid, f"variants[{vi}].node_template.{fld}", vnt.get(fld))
                    _scan_text(eid, f"variants[{vi}].brief_cue", var.get("brief_cue"))
        if not (eff.get("mark_note") or any(k != "mark_note" for k in eff)):
            errs.append(f"{eid}: effects 至少包含一项实际效果")

    # 新链 C13–C18 结构校验（如果已出现）：5 阶段，stage k 的 schedule_chain 指向 stage k+1
    for cid in _EXPANSION_CHAIN_IDS:
        rows = [e for e in events if e.get("chain_id") == cid
                and (e.get("generation") == "expansion" or str(e.get("id", "")).startswith(_EXPANSION_PREFIXES))]
        if not rows:
            continue
        rows.sort(key=lambda e: int(e.get("chain_stage") or 0))
        stages = [int(e.get("chain_stage") or 0) for e in rows]
        if stages != [1, 2, 3, 4, 5]:
            errs.append(f"{cid}: 新链应恰为 stage 1–5，当前 {stages}")
            continue
        for i, e in enumerate(rows[:-1]):
            nxt = rows[i + 1]
            nxt_ids = {ch.get("next_event_id") for ch in ((e.get("effects") or {}).get("schedule_chain") or [])}
            if nxt["id"] not in nxt_ids:
                errs.append(f"{cid}: {e['id']} 的 schedule_chain 未指向下一阶段 {nxt['id']}")
        last_sched = {ch.get("next_event_id") for ch in ((rows[-1].get("effects") or {}).get("schedule_chain") or [])}
        if last_sched:
            errs.append(f"{cid}: 链尾 {rows[-1]['id']} 仍有 schedule_chain")
    return errs


def _expansion_shard_of(eid):
    """按 ID 前缀把新增事件归入 8 个写手分片（用于配额审计）。"""
    if eid.startswith("rts_"):
        return "S1"
    if eid.startswith("famx_"):
        return "S2"
    if eid.startswith("ecox_"):
        return "S3"
    if eid.startswith("hlth_"):
        return "S4"
    if eid.startswith(("migx_", "warx_")):
        return "S5"
    if eid.startswith(("care_", "colx_")):
        return "S6"
    if eid.startswith(("lawx_", "polx_")):
        return "S7"
    if eid.startswith(("techx_", "persx_")):
        return "S8"
    return None


def _age_bucket_of(lo):
    for lo_b, hi_b, label in ((0, 13, "0-13"), (14, 17, "14-17"), (18, 24, "18-24"),
                              (25, 34, "25-34"), (35, 49, "35-49"), (50, 64, "50-64"),
                              (65, 99, "65+")):
        if lo_b <= int(lo) <= hi_b:
            return label
    return None


def validate_expansion_quota(events=None):
    """校验新增 192 条的 8×24 配额、年龄起点、legal_mode、类别与链；最终验收用。"""
    if events is None:
        events, _ = load_event_library(force_reload=True)
    mf_path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "data", "peer_events_manifest_v2.json")
    try:
        with open(mf_path, "r", encoding="utf-8") as fp:
            mf = json.load(fp)
    except (OSError, ValueError) as exc:
        return [f"无法读取 manifest: {exc}"]
    errs = []
    exp = [e for e in events if _expansion_shard_of(str(e.get("id", ""))) is not None]
    legacy = [e for e in events if e not in exp]
    if len(exp) != int(mf.get("target_new_events", 192)):
        errs.append(f"新增事件总数应为 {mf.get('target_new_events', 192)}，当前 {len(exp)}")
    by_shard = {}
    for e in exp:
        by_shard.setdefault(_expansion_shard_of(e["id"]), []).append(e)
    for sid, spec in (mf.get("shards") or {}).items():
        rows = by_shard.get(sid) or []
        if len(rows) != 24:
            errs.append(f"{sid}: 应为 24 条，当前 {len(rows)}")
        cats = {}
        modes = {}
        ages = {}
        tones = {}
        for e in rows:
            cats[e.get("category")] = cats.get(e.get("category"), 0) + 1
            modes[e.get("legal_mode")] = modes.get(e.get("legal_mode"), 0) + 1
            tones[e.get("tone")] = tones.get(e.get("tone"), 0) + 1
            lo = (e.get("age_range") or [None])[0]
            b = _age_bucket_of(lo) if lo is not None else None
            ages[b] = ages.get(b, 0) + 1
        if cats != {k: v for k, v in (spec.get("category_counts") or {}).items() if v}:
            errs.append(f"{sid}: 类别配额不符 {cats} != {spec.get('category_counts')}")
        if {k: modes.get(k, 0) for k in ("universal", "mediated", "independent", "male_or_institution")} != spec.get("legal_mode"):
            errs.append(f"{sid}: legal_mode 配额不符 {modes} != {spec.get('legal_mode')}")
        if {k: ages.get(k, 0) for k in mf.get("age_buckets")} != spec.get("age_buckets"):
            errs.append(f"{sid}: 年龄起点配额不符 {ages} != {spec.get('age_buckets')}")
        if tones.get("setback", 0) < 1:
            errs.append(f"{sid}: 缺少 setback 事件")
        if tones.get("positive", 0) + tones.get("neutral", 0) < 1:
            errs.append(f"{sid}: 缺少 positive/neutral 事件")
        # 子类别数量（如 S5 migration/war）
        for ck, cv in (spec.get("category_counts") or {}).items():
            if cv and cats.get(ck) != cv:
                errs.append(f"{sid}: {ck} 应为 {cv} 条，当前 {cats.get(ck)}")
        # 指定新链
        if spec.get("new_chain"):
            cid = spec["new_chain"]
            chain_rows = [e for e in rows if e.get("chain_id") == cid]
            if len(chain_rows) != 5:
                errs.append(f"{sid}: 新链 {cid} 应有 5 条，当前 {len(chain_rows)}")
    totals_mode = {}
    totals_age = {}
    for e in exp:
        totals_mode[e.get("legal_mode")] = totals_mode.get(e.get("legal_mode"), 0) + 1
        lo = (e.get("age_range") or [None])[0]
        b = _age_bucket_of(lo) if lo is not None else None
        totals_age[b] = totals_age.get(b, 0) + 1
    for k, want in (mf.get("legal_mode_total") or {}).items():
        if totals_mode.get(k, 0) != want:
            errs.append(f"新增 legal_mode 总数 {k}: 应 {want}，当前 {totals_mode.get(k, 0)}")
    for k, want in (mf.get("age_total_min") or {}).items():
        if totals_age.get(k, 0) < want:
            errs.append(f"新增年龄起点 {k}: 应 ≥{want}，当前 {totals_age.get(k, 0)}")
    if len(legacy) < 96:
        errs.append(f"旧事件不足 96: {len(legacy)}")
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
        active_laws = set(f.get("laws") or ())
        women_law = LS.women_law_key(active_laws)
        women_work_open = women_law in ("law_women_in_the_workplace", "law_womens_suffrage")
        women_property_open = women_law in ("law_women_own_property", "law_women_in_the_workplace",
                                            "law_womens_suffrage")
        women_field_open = women_law != "law_no_womens_rights"
        smodes = LS.active_slavery_modes(active_laws)
        sprimary = LS.slavery_mode(active_laws)

        signals[y] = {
            "year": y,
            "avg_sol": avg_sol,
            "sol_ratio": avg_sol / avg0 if avg0 > 0 else 1.0,
            "laws": active_laws,
            "enacted": list(f.get("enacted") or ()),
            "repealed": list(f.get("repealed") or ()),
            "tech_keys": cur_tkeys,
            "new_tech_keys": new_tkeys,
            "new_techs_zh": new_techs_zh,
            "women_law": women_law,
            "women_rights_open": bool(women_work_open),
            "women_work_open": bool(women_work_open),
            "women_property_open": bool(women_property_open),
            "women_field_open": bool(women_field_open),
            "slavery_modes": list(smodes),
            "slavery_mode": sprimary,
            "slavery_banned": "law_slavery_banned" in active_laws,
            "serfdom_active": "law_serfdom" in active_laws,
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
    if expr.startswith("legal_status:"):
        return state.get("legal_status") == expr.split(":", 1)[1].strip()
    if expr.startswith("has_capability:"):
        return bool((state.get("capabilities") or {}).get(expr.split(":", 1)[1].strip()))
    if expr.startswith("women_law:"):
        return state.get("women_law") == expr.split(":", 1)[1].strip()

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
            "savings_mhc": state.get("savings_mhc", 0.0),
            "children": state.get("children", 0),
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
        "is_unmarried": not bool(state["married"]),
        "is_widowed": (state.get("marital_status") == "widowed")
                       or ("widowed" in state.get("tags", set())),
        "household_debt_bonded": bool(state.get("household_debt_bonded")),
        "ever_enslaved": bool(state.get("ever_enslaved")),
        "has_savings": float(state.get("savings_mhc", 0.0) or 0.0) >= 1.0,
        "women_property_open": bool(sig.get("women_property_open", False)),
        "women_work_open": bool(sig.get("women_work_open", sig.get("women_rights_open", False))),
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
    if req.get("legal_status_in") and state.get("legal_status") not in req["legal_status_in"]:
        return False
    if req.get("legal_status_not") and state.get("legal_status") in req["legal_status_not"]:
        return False
    if req.get("ever_enslaved") is not None and bool(state.get("ever_enslaved")) != bool(req["ever_enslaved"]):
        return False
    if req.get("household_debt_bonded") is not None and bool(state.get("household_debt_bonded")) != bool(req["household_debt_bonded"]):
        return False
    if req.get("serf_origin") is not None:
        _serf_origin = (state.get("legal_status") == "serf"
                        or bool(state.get("serf_freed_year")))
        if _serf_origin != bool(req["serf_origin"]):
            return False
    if req.get("legal_transition_in") and state.get("legal_transition_kind") not in req["legal_transition_in"]:
        return False
    if req.get("women_law_in") and state.get("women_law") not in req["women_law_in"]:
        return False
    if req.get("women_law_not") and state.get("women_law") in req["women_law_not"]:
        return False
    if req.get("marital_status_in") and state.get("marital_status") not in req["marital_status_in"]:
        return False
    if req.get("min_children") is not None and state.get("children", 0) < int(req["min_children"]):
        return False
    if req.get("max_children") is not None and state.get("children", 0) > int(req["max_children"]):
        return False
    if req.get("min_savings_mhc") is not None and float(state.get("savings_mhc", 0.0) or 0.0) < float(req["min_savings_mhc"]):
        return False
    if req.get("max_savings_mhc") is not None and float(state.get("savings_mhc", 0.0) or 0.0) > float(req["max_savings_mhc"]):
        return False
    if req.get("home_tenure_in") and state.get("home_tenure") not in req["home_tenure_in"]:
        return False
    if req.get("work_status_in") and state.get("work_status") not in req["work_status_in"]:
        return False
    if req.get("pop_type_in") and state.get("pop_type") not in req["pop_type_in"]:
        return False
    # capability gates：顶层 capabilities 与 requires.capabilities_all 合并；_any 至少一项
    caps_now = state.get("capabilities") or {}
    need_caps = list(ev.get("capabilities") or []) + list(req.get("capabilities_all") or [])
    for c in need_caps:
        if not caps_now.get(c):
            return False
    any_caps = req.get("capabilities_any") or []
    if any_caps and not any(caps_now.get(c) for c in any_caps):
        return False
    # 法权模式的通用最低约束（新事件主要靠 capabilities/显式 requires 精确约束）
    ev_mode = ev.get("legal_mode")
    if ev_mode == "independent" and state.get("legal_status") == "enslaved":
        return False
    if ev_mode == "male_or_institution" and state.get("legal_status") == "enslaved":
        req_status = req.get("legal_status_in") or []
        if "enslaved" not in req_status:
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
    if mac.get("women_law_any") and state.get("women_law") not in mac["women_law_any"]:
        return False
    if mac.get("women_law_not") and state.get("women_law") in mac["women_law_not"]:
        return False
    if mac.get("slavery_mode_any") and (sig.get("slavery_mode") or "") not in mac["slavery_mode_any"]:
        return False
    if mac.get("slavery_mode_not") and (sig.get("slavery_mode") or "") in mac["slavery_mode_not"]:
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
    if cnt > 0 and bonus <= 0 and not wcfg.get("no_decay"):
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


_GUARDIAN_LABELS = {
    "self": "本人", "father": "父亲", "mother": "母亲", "husband": "丈夫",
    "adult_son": "成年子女", "owner": "主家", "lord": "领主",
}


def _guardian_label(state):
    kind = state.get("guardian_kind") or "self"
    if kind == "owner" and state.get("enslaved_mode") == "debt":
        return "债主"
    return _GUARDIAN_LABELS.get(kind, "家中长辈")


def _slavery_mode_label(sig, state):
    if sig.get("slavery_banned"):
        return "禁止蓄奴"
    mode = sig.get("slavery_mode") or state.get("enslaved_mode")
    if not mode:
        return "无蓄奴法"
    return (LS.slavery_info(mode) or {}).get("name") or mode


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
    women_law = state.get("women_law") or sig.get("women_law") or "law_no_womens_rights"
    women_name = (LS.women_profile(women_law) or {}).get("name") or "现行妇女法"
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
        "guardian": _guardian_label(state),
        "legal_status_label": LS.status_label(state.get("legal_status") or "free"),
        "women_law_name": women_name,
        "slavery_mode_name": _slavery_mode_label(sig, state),
    }


_IDENTITY_KEYS = (
    "legal_status", "enslaved_mode", "ever_enslaved", "freed_year", "freed_from",
    "household_debt_bonded", "household_debt_released_year", "parent_enslaved_mode",
    "legal_origin", "serf_freed_year",
)


def _identity_view(state):
    return {k: state.get(k) for k in _IDENTITY_KEYS}


def _sync_legal_state(state, sig=None):
    """根据当前法况/婚姻/子女状态重算 capabilities 与 guardian_kind，写回 state。"""
    sig = sig or {}
    wl = sig.get("women_law") or state.get("women_law") or "law_no_womens_rights"
    state["women_law"] = wl
    marital = state.get("marital_status") or ("married" if state.get("married") else "unmarried")
    state["marital_status"] = marital
    ident = _identity_view(state)
    caps = LS.capabilities_for(ident, wl, gender=state.get("gender") or "male",
                               marital_status=marital, children=int(state.get("children") or 0))
    state["capabilities"] = caps
    state["guardian_kind"] = LS.guardian_kind(
        ident, wl, gender=state.get("gender") or "male",
        marital_status=marital, children=int(state.get("children") or 0))
    return state


def _ledger_seed(person, tier):
    """用家庭访谈的年收入/年支出比（MHC=月均家庭消费当量）初始化账本。

    数据缺失或为零时一律 0，不凭空给穷人存款；有净结余才按年积累。
    """
    inc = person.get("income")
    exp = person.get("expense")
    try:
        inc_f, exp_f = float(inc), float(exp)
    except (TypeError, ValueError):
        inc_f, exp_f = 0.0, 0.0
    if exp_f <= 0.0 or inc_f <= 0.0:
        return 0.0, 0.0, 0.0
    income_mhc = inc_f / exp_f
    saving_rate = min(0.5, max(0.0, (inc_f - exp_f) / exp_f))
    return round(income_mhc, 3), round(saving_rate, 4), 0.0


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
    # 现实重创预算：按 29 年上限 3 条 heavy；长跨度最多 4 条，避免整段童年/晚年被重创占满
    heavy_budget = max(2, min(4, int(math.ceil(span / 12.0))))
    target_min = 16 if span >= 22 else max(6, span - 2)
    target_max = 22 if span >= 22 else max(8, span - 1)

    init_pop = person.get("pop_type") or "laborers"
    init_tier = person.get("tier_start") or "lower"
    init_role = J.POP_TYPE_NAMES.get(init_pop, person.get("father_job") or "劳工")
    init_wp = person.get("workplace") or "本地产业"
    avg0 = float((camp.get("first") or {}).get("sol") or 10.0) or 10.0
    birth_sol = float(person.get("sol") if isinstance(person.get("sol"), (int, float))
                      else avg0 * _TIER_FACTOR[init_tier])
    sig0 = signals.get(fy) or signals.get(camp["end"]) or {}
    gender0 = person.get("gender") or "male"
    wl0 = sig0.get("women_law") or "law_no_womens_rights"
    ident0 = LS.initial_identity(sig0.get("laws") or (), wl0, gender=gender0,
                                 pop_type=init_pop, is_newborn=True)
    # 债务奴役只及负债本人，子女是自由身；但家庭 pop_type 仍是 origin 的 "slaves"。
    # 此时不能用“奴隶”作人物角色，改记为“债奴子女”，法权状态仍由 legal_status=free 表达。
    if ident0.get("legal_status") == "free" and ident0.get("household_debt_bonded") \
            and ident0.get("parent_enslaved_mode") == "debt":
        init_role = "债奴子女"
    elif ident0.get("legal_status") == "serf":
        init_role = "农奴"
    elif ident0.get("legal_status") == "free" and init_pop == "slaves":
        init_role = "自由民"
    income_mhc, saving_rate_mhc, savings_mhc = _ledger_seed(person, init_tier)
    work_status0 = "child"
    if ident0.get("legal_status") == "enslaved":
        work_status0 = "bonded"
    elif ident0.get("legal_status") == "serf":
        work_status0 = "family"
    home_tenure0 = person.get("home_tenure") or "kin"

    state = {
        "year": fy,
        "age": 0,
        "gender": gender0,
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
        "marital_status": "unmarried",
        "children": 0,
        "parents_alive": True,
        "women_law": wl0,
        "slavery_mode": sig0.get("slavery_mode"),
        "slavery_banned": bool(sig0.get("slavery_banned")),
        "legal_status": ident0.get("legal_status") or "free",
        "enslaved_mode": ident0.get("enslaved_mode"),
        "ever_enslaved": bool(ident0.get("ever_enslaved")),
        "freed_year": ident0.get("freed_year"),
        "freed_from": ident0.get("freed_from") or "",
        "household_debt_bonded": bool(ident0.get("household_debt_bonded")),
        "parent_enslaved_mode": ident0.get("parent_enslaved_mode"),
        "legal_origin": ident0.get("legal_origin") or "freeborn",
        "serf_freed_year": ident0.get("serf_freed_year"),
        "work_status": work_status0,
        "home_tenure": home_tenure0,
        "savings_mhc": round(savings_mhc, 2),
        "income_mhc": income_mhc,
        "saving_rate_mhc": saving_rate_mhc,
        "years_positive_saving": 0,
        "servant_count": 0,
        "livestock": 0,
        "legal_transition_kind": None,
    }
    _sync_legal_state(state, sig0)

    fired_ids = set()
    fired_events = []
    cat_counts = {}
    chain_counts = {}
    pending_chains = []   # [{next_event_id, earliest, latest, trigger_cond, priority_bonus}]
    migration_trail = [(fy, state["place"], "出生")]
    life_marks = []
    family_marks = []
    heavy_used = 0
    last_event_year = fy - 10
    last_by_sev = {"heavy": fy - 10, "medium": fy - 10, "light": fy - 10}
    state_by_year = {}
    sol_by_year = {}
    legal_transitions = {}

    # 若原 mobility 存在，作为温和参考，事件库有升/降则以状态机为准
    orig_mob = person.get("mobility")

    for y in range(fy, limit + 1):
        age = y - fy
        state["year"] = y
        state["age"] = age
        sig = signals.get(y) or signals.get(camp["end"]) or {}
        if not sig:
            continue

        # 0. 年初先按 prev_laws→cur_laws 应用法权转换，再进入本年度事件匹配
        #    (债务奴役只及负债本人；1862 废债奴时，债奴家庭子女仍是 free，只解除家中债役)
        if y > fy:
            prev_sig = signals.get(y - 1) or {}
            new_ident, trans = LS.advance_identity(
                _identity_view(state), prev_sig.get("laws") or set(), sig.get("laws") or set(),
                year=y, gender=state["gender"], pop_type=state["pop_type"], age=age,
            )
            state.update(new_ident)
            if trans:
                legal_transitions[y] = trans
                tr_kind = trans.get("kind") if isinstance(trans, dict) else str(trans)
                if tr_kind == "debt_household_released" and state.get("role") == "债奴子女":
                    state["role"] = "自由农妇" if state.get("gender") == "female" else "自由农"
                elif tr_kind in ("emancipated", "serf_emancipated") and state.get("role") in ("奴隶", "债奴", "农奴"):
                    state["role"] = "自由民"
            state["legal_transition_kind"] = (trans.get("kind") if isinstance(trans, dict)
                                              else (str(trans) if trans else None))
        if y == fy:
            state["legal_transition_kind"] = None
        state["women_law"] = sig.get("women_law") or state.get("women_law") or "law_no_womens_rights"
        state["slavery_mode"] = sig.get("slavery_mode")
        state["slavery_banned"] = bool(sig.get("slavery_banned"))
        _sync_legal_state(state, sig)

        # 年度账本：只有家庭年收入大于年支出时，才按净结余累积储蓄（MHC 月数）
        if y > fy and state.get("saving_rate_mhc", 0.0) > 0:
            state["savings_mhc"] = round(float(state.get("savings_mhc") or 0.0)
                                         + float(state["saving_rate_mhc"]), 2)
            state["years_positive_saving"] = int(state.get("years_positive_saving") or 0) + 1
        # 16 岁起由“孩童”过渡到家庭/受雇/债役等工作状态（受法权与家计约束）
        if age == 16 and state.get("work_status") == "child":
            caps16 = state.get("capabilities") or {}
            if state.get("legal_status") == "enslaved":
                state["work_status"] = "bonded"
            elif state.get("legal_status") == "serf":
                state["work_status"] = "family"
            elif state.get("pop_type") == "shopkeepers":
                state["work_status"] = "self_employed"
            elif state.get("gender") == "female":
                state["work_status"] = "wage" if caps16.get("wage_work") else "family"
            elif state.get("pop_type") in ("clerks", "machinists", "engineers", "officers"):
                state["work_status"] = "wage"
            elif state.get("pop_type") in ("laborers", "farmers", "peasants", "slaves"):
                state["work_status"] = "wage"
            else:
                state["work_status"] = "family"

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

        # 2. 扫描到期事件链 + 常规候选池（main 槽）
        # 若名下仍有将要在未来被废除的奴役/农奴身份，预留 1 席给法权转折节点：
        # 普通事件（含链式后续）在 21 条即收手，1862 废奴/废农奴法（critical）仍可在 22 条上限内出现。
        pending_liberation = False
        if y < limit and (state.get("legal_status") in ("enslaved", "serf")
                          or state.get("slavery_mode")
                          or state.get("household_debt_bonded")):
            for ty in range(y + 1, limit + 1):
                laws2 = (signals.get(ty) or {}).get("laws") or set()
                if ("law_slavery_banned" in laws2
                        or any(l in laws2 for l in ("law_tenant_farmers", "law_homesteading",
                                                    "law_commercialized_agriculture",
                                                    "law_collectivized_agriculture"))):
                    pending_liberation = True
                    break
        # 长跨度（≥50年）分期配额保护：防止前中段长事件链把 target_max=22 提前耗尽，
        # 为中晚年时代变迁（工业化/电气化/共和立法）预留充足席位；同时保持单链 ≤4 条防一家独大。
        progress = (y - fy) / float(max(1, span))
        if span >= 50:
            if progress < 0.35:
                stage_ord_cap = 9
                stage_chain_cap = 11
            elif progress < 0.65:
                stage_ord_cap = 15
                stage_chain_cap = 16
            else:
                stage_ord_cap = target_max
                stage_chain_cap = target_max
        else:
            stage_ord_cap = target_max
            stage_chain_cap = target_max
        chain_cap = min(target_max - 1 if pending_liberation else target_max, stage_chain_cap)
        ord_cap = min(target_max - 1 if pending_liberation else target_max, stage_ord_cap)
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
                # 单链上限 4 条（保持多线索平衡、避免单条链吞掉 >20% 席位）
                cid_ev = ev.get("chain_id")
                if cid_ev and chain_counts.get(cid_ev, 0) >= 4 and ev.get("priority") != "critical":
                    continue
                # 到量上限后，非 critical 的链式后续暂缓一年；仍留在 pending 中等待下一窗口。
                if len(fired_events) >= chain_cap and ev.get("priority") != "critical":
                    still_pending.append(ch)
                else:
                    chain_due.append((ev, float(ch.get("priority_bonus", 50.0))))
            else:
                still_pending.append(ch)
        pending_chains = still_pending

        chosen = None
        if chain_due:
            # 命运级 critical 事件（废奴、废农奴制等法权转折）优先于普通链式后续，
            # 避免同年的旧链收尾把历史性法权事件挤掉。
            crits = []
            for ev in events:
                if ev.get("priority") != "critical":
                    continue
                if ev.get("once", True) and ev["id"] in fired_ids:
                    continue
                if int(ev.get("chain_stage") or 0) >= 2:
                    continue
                if _match_requires(ev, state, sig, m):
                    crits.append(ev)
            if crits:
                # 法权转折节点优先于其他 critical（同一年可能有疫病/战争节点）。
                crits.sort(key=lambda e: 0 if e["id"] in (
                    "law_slavery_emancipated", "law_serfdom_abolished", "rts_emancipation_notice") else 1)
                chosen = crits[0]
                # 被命运节点挤后的链式后续放回待办，下一年再触发。
                for cev, cbonus in chain_due:
                    if cev["id"] not in fired_ids:
                        pending_chains.append({
                            "next_event_id": cev["id"], "earliest": y + 1, "latest": y + 2,
                            "trigger_cond": "always", "priority_bonus": cbonus,
                        })
            else:
                # 事件链到期优先触发（确保前因必有后果）
                chain_due.sort(key=lambda x: -x[1])
                chosen = chain_due[0][0]
        elif age >= 2 and events:
            cands = []
            for ev in events:
                eid = ev["id"]
                if ev.get("once", True) and eid in fired_ids:
                    continue
                # 链条中继/收尾事件（stage >= 2）仅由 pending_chains 驱动，不凭空裸抽
                if int(ev.get("chain_stage") or 0) >= 2:
                    continue
                if bio_mode == "short" and ev.get("severity") == "heavy" and ev.get("priority") != "critical":
                    continue
                if ev.get("severity") == "heavy" and heavy_used >= heavy_budget and ev.get("priority") != "critical":
                    continue
                sev = ev.get("severity") or "light"
                cooldown = {"heavy": 3, "medium": 2, "light": 1}.get(sev, 1)
                if (ev.get("priority") != "critical"
                        and (y - last_by_sev.get(sev, fy - 10)) < cooldown):
                    continue
                if not _match_requires(ev, state, sig, m):
                    continue
                w = _calc_weight(ev, state, sig, m, cat_counts)
                # 中晚年适度向科技/制度/医疗/城建事件倾斜，让工业化、电气化与新法真正落入后半生
                if progress >= 0.45 and ev.get("category") in ("tech", "law", "rights"):
                    w *= 1.5
                elif progress >= 0.45 and ev["id"] in (
                    "urban_tram_commute", "health_modern_clinic", "health_sewer_clean",
                ):
                    w *= 1.5
                cands.append((ev, w))
            if cands:
                # 决定本年是否触发事件：critical 高概率；否则按事件间隔提高概率
                has_crit = any(e.get("priority") == "critical" for e, _ in cands)
                roll = (_seed(camp["folder"], "peer_roll", y, seed) % 100) / 100.0
                # 事件密度按跨度自适应：29 年目标约 17–20 条，长跨度按三段均摊不前倾
                base_fire = min(0.62, max(0.28, 20.0 / max(1, span)))
                fire_prob = 1.0 if has_crit else (
                    base_fire if (y - last_event_year) >= 2 else base_fire * 0.67)
                # 总量护栏：受分期配额 ord_cap 约束，末段才开放全部 target_max；
                # 达到上限后仅允许 critical 命运节点（如废奴/废农奴法）继续触发。
                fired_now = len(fired_events)
                can_fire = (fired_now < ord_cap) or (
                    has_crit and fired_now < target_max and not pending_liberation)
                if fired_now < target_min:
                    need = target_min - fired_now
                    years_left = max(1, camp["end"] - y + 1)
                    if need >= years_left:
                        fire_prob = 1.0
                    elif need >= years_left - 2:
                        fire_prob = max(fire_prob, 0.9)
                    elif need >= years_left - 4:
                        fire_prob = max(fire_prob, 0.75)
                if can_fire and roll < fire_prob:
                    if has_crit:
                        # critical 命运节点必选，不参与普通加权抽取（否则仍可能被生活事件挤掉）。
                        crit_list = [e for e, _ in cands if e.get("priority") == "critical"]
                        crit_list.sort(key=lambda e: 0 if e["id"] in (
                            "law_slavery_emancipated", "law_serfdom_abolished", "rts_emancipation_notice") else 1)
                        chosen = crit_list[0] if crit_list else None
                    else:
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

        def _apply_and_record(ev):
            """应用一条事件并记账；返回是否成功。"""
            nonlocal heavy_used, last_event_year
            ok_rec = _apply_event(
                ev, state, sig, camp, person, seed,
                pick_workplace_fn=pick_workplace_fn,
                job_verb_fn=job_verb_fn,
                living_diff_fn=living_diff_fn,
                migration_trail=migration_trail,
                life_marks=life_marks,
                family_marks=family_marks,
                pending_chains=pending_chains,
            )
            if ok_rec is not None:
                fired_ids.add(ev["id"])
                fired_events.append(ok_rec)
                cat = ev.get("category") or ""
                cat_counts[cat] = cat_counts.get(cat, 0) + 1
                cid_ev = ev.get("chain_id")
                if cid_ev:
                    chain_counts[cid_ev] = chain_counts.get(cid_ev, 0) + 1
                sev = ev.get("severity") or "light"
                last_by_sev[sev] = y
                if sev == "heavy":
                    heavy_used += 1
                last_event_year = y
                return True
            return False

        if chosen is not None:
            _apply_and_record(chosen)

        # 3. minor 槽：同年可再触发 1 条 light 生活纹理事件（等价 fate+texture 双槽）。
        #    只抽 light、不抽链中继/收尾、不抽重复事件；heavy/medium 仍走 main 槽与预算。
        minor_chosen = None
        if bio_mode != "short" and age >= 2 and events and (y - last_by_sev.get("light", fy - 10)) >= 1:
            minor_cands = []
            for ev in events:
                eid = ev["id"]
                if ev.get("severity") != "light" or ev.get("priority") == "critical":
                    continue
                if ev.get("once", True) and eid in fired_ids:
                    continue
                if int(ev.get("chain_stage") or 0) >= 2:
                    continue
                if eid == (chosen or {}).get("id"):
                    continue
                if not _match_requires(ev, state, sig, m):
                    continue
                w = _calc_weight(ev, state, sig, m, cat_counts)
                minor_cands.append((ev, w))
            if minor_cands:
                mroll = (_seed(camp["folder"], "peer_minor_roll", y, seed) % 100) / 100.0
                minor_prob = min(0.22, max(0.06, 3.0 / max(1, span)))
                minor_cap = min(target_max - 1 if pending_liberation else target_max, ord_cap)
                if mroll < minor_prob and len(fired_events) < minor_cap:
                    total_w = sum(w for _, w in minor_cands)
                    mpick = (_seed(camp["folder"], "peer_minor_pick", y, seed,
                                   len(fired_events)) % 100000) / 100000.0 * total_w
                    acc = 0.0
                    for ev, w in minor_cands:
                        acc += w
                        if mpick <= acc:
                            minor_chosen = ev
                            break
                    if minor_chosen is None:
                        minor_chosen = minor_cands[-1][0]
                    _apply_and_record(minor_chosen)

        # 同步原有阶级跨越（仅当人物尚未由事件库发生阶层升降或遣返时）
        if orig_mob and y == orig_mob.get("year") and not any(
                e.get("tier_shifted") for e in fired_events) and "repatriated" not in state["tags"] \
                and state.get("legal_status") in ("free", "freed") \
                and (state.get("capabilities") or {}).get("wage_work"):
            state["tier"] = orig_mob["to_tier"]
            state["pop_type"] = orig_mob.get("new_pop_type") or state["pop_type"]
            state["role"] = orig_mob.get("new_role") or state["role"]
            if orig_mob.get("workplace"):
                state["workplace"] = orig_mob["workplace"]
            if job_verb_fn:
                state["job_verb"] = job_verb_fn(state["pop_type"])

        _sync_legal_state(state, sig)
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
        "legal_transitions": legal_transitions,
        "initial_legal_status": ident0.get("legal_status") or "free",
        "final_legal_status": state.get("legal_status"),
        "final_capabilities": dict(state.get("capabilities") or {}),
        "final_guardian_kind": state.get("guardian_kind"),
        "final_savings_mhc": state.get("savings_mhc"),
        "final_home_tenure": state.get("home_tenure"),
    }


def _snapshot_state(state):
    return {
        "year": state["year"],
        "age": state["age"],
        "gender": state.get("gender") or "male",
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
        "married": bool(state.get("married")),
        "marital_status": state.get("marital_status") or ("married" if state.get("married") else "unmarried"),
        "children": int(state.get("children") or 0),
        "parents_alive": bool(state.get("parents_alive", True)),
        "literacy": round(float(state.get("literacy") or 0.0), 1),
        "legal_status": state.get("legal_status") or "free",
        "enslaved_mode": state.get("enslaved_mode"),
        "ever_enslaved": bool(state.get("ever_enslaved")),
        "freed_year": state.get("freed_year"),
        "freed_from": state.get("freed_from") or "",
        "household_debt_bonded": bool(state.get("household_debt_bonded")),
        "household_debt_released_year": state.get("household_debt_released_year"),
        "parent_enslaved_mode": state.get("parent_enslaved_mode"),
        "legal_origin": state.get("legal_origin") or "freeborn",
        "serf_freed_year": state.get("serf_freed_year"),
        "women_law": state.get("women_law") or "law_no_womens_rights",
        "slavery_mode": state.get("slavery_mode"),
        "legal_transition_kind": state.get("legal_transition_kind"),
        "capabilities": dict(state.get("capabilities") or {}),
        "guardian_kind": state.get("guardian_kind") or "self",
        "work_status": state.get("work_status") or "child",
        "home_tenure": state.get("home_tenure") or "kin",
        "savings_mhc": round(float(state.get("savings_mhc") or 0.0), 2),
        "income_mhc": state.get("income_mhc", 0.0),
        "saving_rate_mhc": state.get("saving_rate_mhc", 0.0),
        "years_positive_saving": int(state.get("years_positive_saving") or 0),
        "servant_count": int(state.get("servant_count") or 0),
        "livestock": int(state.get("livestock") or 0),
    }


def _variant_atom(cond, state):
    """极简 variant 条件原子：legal_status=free / women_law=... / has_capability:x / not:..."""
    cond = str(cond or "").strip()
    neg = False
    if cond.startswith("not:"):
        neg = True
        cond = cond[4:].strip()
    ok = False
    if cond.startswith("has_capability:"):
        ok = bool((state.get("capabilities") or {}).get(cond.split(":", 1)[1].strip()))
    elif "=" in cond:
        k, v = cond.split("=", 1)
        k, v = k.strip(), v.strip()
        if k in ("legal_status", "women_law", "gender", "marital_status",
                 "enslaved_mode", "home_tenure", "legal_transition_kind", "work_status"):
            ok = str(state.get(k) or "") == v
        elif k in ("household_debt_bonded", "ever_enslaved"):
            ok = bool(state.get(k)) == (v.lower() == "true")
    return (not ok) if neg else ok


def _pick_variant(ev, state):
    """返回 (node_template, brief_cue)；匹配第一个 when 全为 and 的 variant。"""
    nt = dict(ev.get("node_template") or {})
    cue = ev.get("brief_cue") or ""
    for var in (ev.get("variants") or []):
        when = str(var.get("when") or "")
        parts = [p.strip() for p in when.split(" and ") if p.strip()]
        if parts and all(_variant_atom(p, state) for p in parts):
            for k, v in (var.get("node_template") or {}).items():
                nt[k] = v
            if var.get("brief_cue"):
                cue = var["brief_cue"]
            break
    return nt, cue


def _apply_event(
    ev, state, sig, camp, person, seed, *,
    pick_workplace_fn, job_verb_fn, living_diff_fn,
    migration_trail, life_marks, family_marks, pending_chains,
):
    eff = ev.get("effects") or {}
    state_before = dict(state)
    from_place = state["place"]
    to_place = state["place"]
    y = sig["year"]
    caps_now = state.get("capabilities") or {}
    lmode = ev.get("legal_mode")
    if state.get("legal_status") == "enslaved" and lmode == "male_or_institution" \
            and "enslaved" not in ((ev.get("requires") or {}).get("legal_status_in") or []):
        return None

    # 1. 迁徙效果
    move_to = eff.get("move_to")
    if move_to and lmode == "independent" and not caps_now.get("independent_move"):
        return None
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
    if tshift and not (state.get("legal_status") in ("free", "freed")
                       and (caps_now.get("wage_work") or caps_now.get("property"))):
        return None
    if tshift != 0:
        cur_i = _TIER_ORDER.index(state["tier"]) if state["tier"] in _TIER_ORDER else 0
        new_i = max(0, min(len(_TIER_ORDER) - 1, cur_i + tshift))
        state["tier"] = _TIER_ORDER[new_i]

    rk_kind = eff.get("set_role_kind")
    if rk_kind and rk_kind in _ROLE_KIND_POP:
        if state.get("legal_status") == "enslaved" and rk_kind in _EMPLOYMENT_ROLE_KINDS:
            return None
        if lmode == "independent":
            if (rk_kind in _WAGE_ROLE_KINDS or rk_kind == "unemployed") and not caps_now.get("wage_work"):
                return None
            if rk_kind in ("shopkeeper", "craftsman") and not (
                    caps_now.get("property") or caps_now.get("contract") or caps_now.get("finance")):
                return None
            if rk_kind in ("pioneer", "repatriate") and not caps_now.get("independent_move"):
                return None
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
        if rk_kind == "unemployed":
            state["work_status"] = "unemployed"
        elif rk_kind in ("shopkeeper", "pioneer", "craftsman"):
            state["work_status"] = "self_employed"
        elif rk_kind in _EMPLOYMENT_ROLE_KINDS:
            state["work_status"] = "wage"

    # 3. 标签、健康、家庭、SoL 调整
    for t in (eff.get("add_tags") or []):
        state["tags"].add(t)
    for t in (eff.get("remove_tags") or []):
        state["tags"].discard(t)
    for h in (eff.get("add_health") or []):
        state["health"].add(h)
    if eff.get("set_married") is True:
        state["married"] = True
        state["marital_status"] = "married"
    elif eff.get("set_married") is False:
        state["married"] = False
        state["marital_status"] = "widowed" if "widowed" in state["tags"] else "unmarried"
    if eff.get("set_marital_status"):
        state["marital_status"] = eff["set_marital_status"]
        state["married"] = (eff["set_marital_status"] == "married")
    if eff.get("children_delta"):
        state["children"] = max(0, state["children"] + int(eff["children_delta"]))
    if eff.get("parent_lost"):
        state["parents_alive"] = False
    if eff.get("sol_perm_delta"):
        state["sol_perm_delta"] += float(eff["sol_perm_delta"])
    if eff.get("sol_temp_delta"):
        state["sol_temp_delta"] = float(eff["sol_temp_delta"])
        state["sol_temp_until"] = y + int(eff.get("temp_years") or 2)
    if eff.get("set_work_status"):
        state["work_status"] = eff["set_work_status"]
    if "set_savings_mhc" in eff:
        state["savings_mhc"] = round(max(0.0, float(eff["set_savings_mhc"] or 0.0)), 2)
    if "savings_mhc_delta" in eff:
        delta = float(eff.get("savings_mhc_delta") or 0.0)
        state["savings_mhc"] = round(max(0.0, float(state.get("savings_mhc") or 0.0) + delta), 2)
        if delta > 0:
            state["years_positive_saving"] = int(state.get("years_positive_saving") or 0) + 1
    if eff.get("home_tenure_set"):
        ht = eff["home_tenure_set"]
        if ht in ("owned_small", "owned_courtyard") and not (caps_now.get("property") or caps_now.get("finance")):
            pass
        else:
            state["home_tenure"] = ht
    if "set_household_debt_bonded" in eff:
        state["household_debt_bonded"] = bool(eff["set_household_debt_bonded"])
    # 事件可能改变工作/婚姻/债务状态：渲染前重算法权能力与监护人（供 {guardian} 等上下文使用）
    _sync_legal_state(state, sig)

    # 4. 构造模板上下文并渲染
    living_txt = living_diff_fn(y, state) if living_diff_fn else ""
    ctx = _build_event_ctx(ev, state, sig, from_place, to_place, living_txt)
    if prev_colony_name and not state.get("colony_name"):
        ctx["colony_name"] = prev_colony_name

    # 变体按事件发生前的法况/工作状态选（例如“失业后盘下小铺”不能因本事件已把 work_status
    # 改为 self_employed 而退回默认文案）。
    nt, cue_src = _pick_variant(ev, state_before)
    r_role = _render_template(nt.get("role") or state["role"], ctx)
    r_event = _render_template(nt.get("event") or "", ctx)
    r_link = _render_template(nt.get("link") or "", ctx)
    if r_role is None or r_event is None or r_link is None or not r_event:
        return None

    r_cue = _render_template(cue_src or "", ctx) or ""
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
        "legal_mode": lmode,
        "legal_status": state.get("legal_status"),
        "tone": ev.get("tone") or "neutral",
        "savings_mhc": state.get("savings_mhc"),
    }


def merge_skeleton_and_events(skeleton_nodes, fired_events, fy, limit, max_nodes=16):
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

    # 婚育骨架不能再凭空写死：22 岁成婚/26 岁生子必须由状态机事件给出；
    # 状态机没有婚姻/子女事件时，静态婚育节点一律不落。事件库已发生阶层变动时同步移除旧移动骨架。
    marriage_evs = [e for e in fired_events
                    if e["id"] in ("fam_ordinary_marriage", "fam_wartime_hasty_marriage", "fam_delayed_marriage")]
    has_ev_marriage = bool(marriage_evs)
    marriage_year = min((e["year"] for e in marriage_evs), default=None)
    has_ev_child = any(e["id"] == "fam_first_child" for e in fired_events)
    has_ev_tier = any(e.get("tier_shifted") for e in fired_events)
    filtered_skel = []
    for s in mid_skel:
        # 静态婚育节点与状态机离婚育状态必须同源：状态机无对应事件时不再生成
        if s.get("source") in ("birth_rate_pct", "children_count"):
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

    # 16 行满编时最多 14 条事件节点 + 出生 + 收束；跨年同月事件合并后空位再由学龄/职业骨架补。
    ev_cap = max(4, min(14, max_nodes - 2))
    span_len = max(1, limit - fy)
    if len(fired_events) <= ev_cap:
        picked_evs = list(fired_events)
    else:
        picked_evs = []
        picked_ids = set()
        cat_taken = {}

        def _cat(e):
            return e.get("category") or "other"

        def _take(ev_item):
            if ev_item["id"] not in picked_ids and len(picked_evs) < ev_cap:
                picked_ids.add(ev_item["id"])
                picked_evs.append(ev_item)
                cat_taken[_cat(ev_item)] = cat_taken.get(_cat(ev_item), 0) + 1

        # 1) 必保：critical 命运节点与阶层跃升（不得被多样性裁掉）
        for e in sorted([e for e in fired_events
                         if e.get("priority") == "critical" or e.get("tier_shifted")],
                        key=_ev_score, reverse=True):
            _take(e)

        if span_len >= 20:
            # 2) 三段式时间保底（早/中/晚）：长跨度晚段保底 4 席、中段 3 席，防后二十年空白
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
            quotas = (2, 3, 4) if span_len >= 40 else (1, 1, 2)
            for band_evs, quota in zip(bands, quotas):
                for e in sorted(band_evs, key=_ev_score, reverse=True)[:quota]:
                    _take(e)

        # 3) 类别多样性：每个有命中事件的类别至少补到 2 条（最多 2 条），
        #    让 14–16 行的节点表不只被一条链/一个类别包场；其余名额仍按高分补齐。
        by_cat = {}
        for e in fired_events:
            by_cat.setdefault(_cat(e), []).append(e)
        cats_sorted = sorted(by_cat.items(), key=lambda kv: -max(_ev_score(x) for x in kv[1]))
        # 优先把“命中 ≥2 条”的类别补到各 2 条（凑出 ≥6 个贡献双节点的类别），
        # 再给只有 1 条命中的类别留 1 席；余席按高分补齐。
        for cat, rows in cats_sorted:
            if len(rows) < 2:
                continue
            for e in sorted(rows, key=_ev_score, reverse=True):
                if cat_taken.get(cat, 0) >= 2 or len(picked_evs) >= ev_cap:
                    break
                _take(e)
        for cat, rows in cats_sorted:
            if len(rows) >= 2 or cat_taken.get(cat, 0) >= 1:
                continue
            for e in sorted(rows, key=_ev_score, reverse=True):
                if len(picked_evs) >= ev_cap:
                    break
                _take(e)
                break

        # 4) 叙事连续性保底：若同表出现「守寡」与婚后「随夫迁居」，补回已触发的再嫁节点
        if ("famx_betrothal_widowed" in picked_ids
                and "migx_family_follow_spouse" in picked_ids
                and "famx_betrothal_remarry" not in picked_ids):
            remarry_ev = next((e for e in fired_events if e["id"] == "famx_betrothal_remarry"), None)
            if remarry_ev is not None:
                if len(picked_evs) >= ev_cap:
                    # 替换掉一条分值最低的非关键非晚段节点
                    t2_cut = fy + (span_len * 2.0) / 3.0
                    droppable = [
                        x for x in picked_evs
                        if x.get("priority") != "critical" and not x.get("tier_shifted")
                        and x["id"] not in ("famx_betrothal_widowed", "migx_family_follow_spouse")
                        and x["year"] <= t2_cut
                    ]
                    if droppable:
                        drop = min(droppable, key=_ev_score)
                        picked_evs.remove(drop)
                        picked_ids.discard(drop["id"])
                _take(remarry_ev)

        # 5) 余席按全局高分补齐
        for e in sorted(fired_events, key=_ev_score, reverse=True):
            if len(picked_evs) >= ev_cap:
                break
            _take(e)
    picked_evs.sort(key=lambda e: e["year"])

    by_year = {}
    if birth_node:
        by_year[birth_node["year"]] = birth_node
    if end_node:
        by_year[end_node["year"]] = end_node

    # 先落命运事件；同年多事件合并为一行（保留 all-fired 的 brief/摘要仍由 fired_events 提供）；
    # 若正好撞上末年，把收束信息融入该年节点。
    for e in picked_evs:
        ey = e["year"]
        if ey == fy:
            continue
        if ey in by_year:
            existing = by_year[ey]
            if existing is end_node or existing.get("func") in ("收尾", "收束"):
                merged_end = dict(e)
                merged_end["event"] = e["event"].rstrip("。") + "；" + existing["event"]
                merged_end["link"] = e["link"].rstrip("。") + "；" + existing["link"]
                merged_end["event_ids"] = list(e.get("event_ids") or [e["id"]]) + [existing.get("id")]
                by_year[ey] = merged_end
            else:
                merged = dict(existing)
                merged["event"] = existing["event"].rstrip("。") + "；" + e["event"]
                merged["link"] = existing["link"].rstrip("。") + "；" + e["link"]
                merged["event_ids"] = list(existing.get("event_ids") or [existing["id"]]) + [e["id"]]
                merged["brief_cue"] = "；".join(x for x in (existing.get("brief_cue"), e.get("brief_cue")) if x)
                merged["tier_shifted"] = bool(existing.get("tier_shifted") or e.get("tier_shifted"))
                by_year[ey] = merged
            continue
        by_year[ey] = dict(e)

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
