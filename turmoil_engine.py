#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""动乱州治理、镇压手段、民间抗争与报纸简讯引擎 (turmoil_engine.py)。

设计约束：
- 零 LLM 依赖、零写盘副作用、纯函数可离线单测；
- 全部制度、针对群体、时代武备、街垒材质、后期游击与杂志声部规则存放于
  ``data/turmoil_profiles.json``（UTF-8）；
- 严守正向表述铁律（零负向禁令词）与程序优先铁律（科技 × 本地基建严格门控，
  零穿越、零英文内部键名泄露、零工程腔）。
"""

from __future__ import annotations

import json
import os
import re
from functools import lru_cache
from typing import Any, Callable, Iterable, Mapping

_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_PROFILES_PATH = os.path.join(_BASE_DIR, "data", "turmoil_profiles.json")
_CULTURE_TRAITS_PATH = os.path.join(_BASE_DIR, "data", "culture_traits.json")

# 与 journal.py / law_guide.py 保持一致的标准中文译名表
POP_TYPE_NAMES: dict[str, str] = {
    "peasants": "自给农",
    "laborers": "劳工",
    "farmers": "农民",
    "aristocrats": "贵族",
    "officers": "军官",
    "clergymen": "教士",
    "capitalists": "资本家",
    "bureaucrats": "官僚",
    "clerks": "职员",
    "engineers": "工程师",
    "machinists": "技工",
    "shopkeepers": "店主",
    "soldiers": "军人",
    "slaves": "奴隶",
    "academics": "学者",
}

RELIGION_NAMES: dict[str, str] = {
    "catholic": "天主教",
    "protestant": "新教",
    "orthodox": "东正教",
    "oriental_orthodox": "东方正统教会",
    "sunni": "逊尼派",
    "shiite": "什叶派",
    "ibadi": "伊巴德派",
    "jewish": "犹太教",
    "mahayana": "大乘佛教",
    "gelugpa": "格鲁派",
    "theravada": "上座部佛教",
    "confucian": "儒教",
    "hindu": "印度教",
    "shinto": "神道教",
    "sikh": "锡克教",
    "animist": "泛灵信仰",
    "atheist": "无神论",
}

ACCEPTANCE_NAMES: dict[str, str] = {
    "full_acceptance": "完全接纳",
    "open_prejudice": "公开歧视",
    "second_rate_citizen": "二等公民",
    "cultural_erasure": "文化抹除",
    "violent_hostility": "暴力敌视",
}

_LAW_ALIASES: dict[str, str] = {
    "law_free_speech": "law_free_speech",
}

_POLICE_LAW_KEYS = (
    "law_militarized_police",
    "law_dedicated_police",
    "law_local_police",
    "law_no_police",
)

_HOME_AFFAIRS_LAW_KEYS = (
    "law_extraordinary_commission",
    "law_okhrana",
    "law_secret_police",
    "law_third_section",
    "law_shinsengumi",
    "law_national_guard",
    "law_guaranteed_liberties",
    "law_no_home_affairs",
)

_CHURCH_LAW_KEYS = (
    "law_state_atheism",
    "law_state_religion",
    "law_caesaropapism",
    "law_freedom_of_conscience",
    "law_millet_system",
    "law_people_of_the_book",
    "law_total_separation",
)

_CITIZENSHIP_LAW_KEYS = (
    "law_ethnostate",
    "law_national_supremacy",
    "law_racial_segregation",
    "law_cultural_exclusion",
    "law_official_nationality",
    "law_subjecthood",
    "law_multicultural",
)

_LABOR_LAW_KEYS = (
    "law_combination_acts",
    "law_anti_strike_laws",
    "law_corporatized_unions",
    "law_guild_system",
    "law_factory_councils",
    "law_right_to_associate",
)

_LAND_SLAVERY_LAW_KEYS = (
    "law_serfdom",
    "law_slave_trade",
    "law_legacy_slavery",
    "law_colonial_slavery",
    "law_debt_slavery",
)

_SPEECH_LAW_KEYS = (
    "law_outlawed_dissent",
    "law_censorship",
    "law_right_of_assembly",
    "law_protected_speech",
    "law_free_speech",
)

_VOTING_LAW_KEYS = (
    "law_single_party_state",
)

_FACTORY_BUILDING_HINTS = (
    "factory",
    "mill",
    "works",
    "foundry",
    "steel",
    "tooling",
    "chemical",
    "munition",
    "arms_industry",
    "artillery_foundries",
    "motor_industry",
    "electrics_industry",
    "power_plant",
    "mine",
    "oil_rig",
    "synthetics",
    "explosives",
    "paper_mill",
    "textile",
    "furniture",
    "glassworks",
    "food_industry",
    "shipyard",
)

_AGRARIAN_BUILDING_HINTS = (
    "farm",
    "plantation",
    "ranch",
    "subsistence",
    "logging",
    "vineyard",
)

_PORT_BUILDING_HINTS = (
    "port",
    "trade_center",
    "whaling",
    "fishing",
    "naval_base",
)

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_ASCII_KEY_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


# ---------------------------------------------------------------------------
# 规则表与本地化加载
# ---------------------------------------------------------------------------


@lru_cache(maxsize=4)
def load_turmoil_profiles(path: str | None = None) -> dict[str, Any]:
    """读取并缓存 data/turmoil_profiles.json（UTF-8）。"""
    target = os.path.abspath(path or _PROFILES_PATH)
    with open(target, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError(f"动乱规则表无效：{target}")
    return data


@lru_cache(maxsize=1)
def _load_culture_zh_map() -> dict[str, str]:
    """从 data/culture_traits.json 读取文化键 → 中文名映射。"""
    try:
        with open(_CULTURE_TRAITS_PATH, "r", encoding="utf-8") as fh:
            raw = json.load(fh) or {}
        out: dict[str, str] = {}
        for ck, info in (raw.get("cultures") or {}).items():
            zh = (info or {}).get("zh")
            if zh:
                out[str(ck)] = str(zh)
        return out
    except Exception:
        return {}


def clear_turmoil_cache() -> None:
    """清空规则表与文化映射缓存（供单测使用）。"""
    load_turmoil_profiles.cache_clear()
    _load_culture_zh_map.cache_clear()


# ---------------------------------------------------------------------------
# 内部辅助工具
# ---------------------------------------------------------------------------


def _norm_set(items: Any) -> set[str]:
    if not items:
        return set()
    if isinstance(items, str):
        s = items.strip()
        return {s} if s else set()
    out: set[str] = set()
    for x in items:
        if isinstance(x, str):
            s = x.strip()
            if s:
                out.add(_LAW_ALIASES.get(s, s))
    return out


def _find_law(law_set: set[str], candidates: tuple[str, ...], default: str = "") -> str:
    for k in candidates:
        if k in law_set:
            return k
    return default


def _is_bad_label(val: Any) -> bool:
    if not isinstance(val, str):
        return True
    s = val.strip()
    if not s or "$" in s:
        return True
    if s.startswith(("HUB_NAME_", "STATE_", "law_", "building_", "movement_", "decree_", "institution_")):
        return True
    if _ASCII_KEY_RE.fullmatch(s):
        return True
    return False


def _dedup(items: Iterable[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for x in items:
        s = str(x or "").strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def _join_zh(items: Iterable[str], sep: str = "、", last_sep: str = "与") -> str:
    vals = _dedup(items)
    if not vals:
        return ""
    if len(vals) == 1:
        return vals[0]
    eff_last = last_sep
    if any(last_sep in v for v in vals):
        eff_last = "及" if not any("及" in v for v in vals) else sep
    if len(vals) == 2:
        return f"{vals[0]}{eff_last}{vals[1]}"
    return sep.join(vals[:-1]) + eff_last + vals[-1]


def _resolve_culture_name(raw_val: Any, loc_fn: Callable[[str], str | None] | None = None) -> str:
    if raw_val is None:
        return ""
    if isinstance(raw_val, str):
        s = raw_val.strip()
        if not s:
            return ""
        if _CJK_RE.search(s) and not _is_bad_label(s):
            return s
        if loc_fn is not None:
            try:
                res = loc_fn(s)
                if res and not _is_bad_label(res):
                    return str(res).strip()
            except Exception:
                pass
        cm = _load_culture_zh_map()
        if s in cm:
            return cm[s]
        return ""
    if loc_fn is not None:
        for probe in (f"culture:{raw_val}", str(raw_val)):
            try:
                res = loc_fn(probe)
                if res and not _is_bad_label(res):
                    return str(res).strip()
            except Exception:
                pass
    return ""


def _resolve_religion_name(raw_val: Any, loc_fn: Callable[[str], str | None] | None = None) -> str:
    if raw_val is None:
        return ""
    s = str(raw_val).strip()
    if not s:
        return ""
    if s in RELIGION_NAMES:
        return RELIGION_NAMES[s]
    if _CJK_RE.search(s) and not _is_bad_label(s):
        return s
    if loc_fn is not None:
        try:
            res = loc_fn(s)
            if res and not _is_bad_label(res):
                return str(res).strip()
        except Exception:
            pass
    return ""


def _format_culture_people(name: str) -> str:
    s = (name or "").strip()
    if not s:
        return ""
    if s.endswith(("人", "族", "民", "土著")):
        return s
    return f"{s}人"


def _iter_pops(st_pops: Any) -> list[dict[str, Any]]:
    if not st_pops:
        return []
    if isinstance(st_pops, Mapping):
        return [v for v in st_pops.values() if isinstance(v, Mapping)]
    if isinstance(st_pops, (list, tuple)):
        return [v for v in st_pops if isinstance(v, Mapping)]
    return []


def _pop_workforce(pop: Mapping[str, Any]) -> float:
    wf = pop.get("workforce")
    if isinstance(wf, (int, float)) and wf > 0:
        return float(wf)
    size = pop.get("size")
    if isinstance(size, (int, float)) and size > 0:
        return float(size)
    dep = pop.get("dependents")
    if isinstance(dep, (int, float)) and dep > 0:
        return float(dep)
    return 0.0


def _pop_radicals(pop: Mapping[str, Any]) -> float:
    lar = pop.get("loyalists_and_radicals")
    if isinstance(lar, (int, float)):
        return max(0.0, -float(lar))
    rad = pop.get("radicals")
    if isinstance(rad, (int, float)):
        return max(0.0, float(rad))
    return 0.0


def _normalize_mov_info(mov_info: Any) -> dict[int, dict[str, Any]]:
    out: dict[int, dict[str, Any]] = {}
    if isinstance(mov_info, Mapping):
        for k, v in mov_info.items():
            if not isinstance(v, Mapping):
                continue
            mid = v.get("id", k)
            try:
                mid_i = int(mid)
            except (TypeError, ValueError):
                continue
            out[mid_i] = dict(v)
    elif isinstance(mov_info, (list, tuple)):
        for v in mov_info:
            if not isinstance(v, Mapping):
                continue
            mid = v.get("id")
            try:
                mid_i = int(mid)
            except (TypeError, ValueError):
                continue
            out[mid_i] = dict(v)
    return out


# ---------------------------------------------------------------------------
# 1. 政治运动选择（修复裸加 ratio，激进/消极抗拒优先于消极建制运动）
# ---------------------------------------------------------------------------


def select_turmoil_movements(
    st_pops: Any,
    mov_info: Any,
    state_obstinance_entry: Mapping[str, Any] | None = None,
    *,
    state_id: int | None = None,
) -> dict[str, Any]:
    """按劳动力加权与激进支持度，选出动乱州的主导/次要政治运动。

    - 修复原 ``_state_top_movement`` 裸加 ``ratio`` 的缺陷，改用 ``workforce * ratio``
      与激进支持人数 ``max(0, -loyalists_and_radicals) * ratio``；
    - 正在本州制造消极抗拒、处于「武斗/抗议/不满」、``radicalism >= 0.25`` 或遭当局打压
      (``managed_status == "suppressed"``) 的活跃/激进运动，排在消极建制运动之前；
    - 返回 ``{"primary": dict|None, "secondary": dict|None, "ranked": list[dict]}``。
    """
    mov_map = _normalize_mov_info(mov_info)
    if not mov_map:
        return {"primary": None, "secondary": None, "ranked": []}

    obs = state_obstinance_entry if isinstance(state_obstinance_entry, Mapping) else {}
    obs_names = {str(m).strip() for m in (obs.get("movements") or []) if m}
    eff_sid = state_id if state_id is not None else obs.get("state_id")

    pops = _iter_pops(st_pops)
    weighted_by_mid: dict[int, float] = {}
    radical_by_mid: dict[int, float] = {}
    total_wf = 0.0

    for pop in pops:
        wf = _pop_workforce(pop)
        rad = _pop_radicals(pop)
        total_wf += wf
        supp_map = pop.get("political_movement_support")
        if not isinstance(supp_map, Mapping):
            continue
        for mid_raw, ratio in supp_map.items():
            try:
                mid_i = int(mid_raw)
            except (TypeError, ValueError):
                continue
            if mid_i not in mov_map or not isinstance(ratio, (int, float)) or ratio <= 0:
                continue
            r = float(ratio)
            weighted_by_mid[mid_i] = weighted_by_mid.get(mid_i, 0.0) + wf * r
            radical_by_mid[mid_i] = radical_by_mid.get(mid_i, 0.0) + rad * r

    # 若当前无 POP 明细（如纯 snapshot 语境），用 top_states 与 state_obstinance 回退估算
    if not weighted_by_mid:
        obs_sup = float(obs.get("supporters") or 0.0)
        for mid_i, mv in mov_map.items():
            mv_name = str(mv.get("name") or "").strip()
            rad_val = float(mv.get("radicalism") or 0.0)
            st_sup = 0.0
            st_pct = 0.0
            if eff_sid is not None:
                for ts in (mv.get("top_states") or []):
                    if isinstance(ts, Mapping) and ts.get("state_id") == eff_sid:
                        st_sup = float(ts.get("supporters") or 0.0)
                        st_pct = float(ts.get("state_workforce_pct") or 0.0)
                        break
            if st_sup <= 0.0 and mv_name in obs_names:
                st_sup = obs_sup if obs_sup > 0 else float(mv.get("supporters") or 1.0)
                st_pct = float(obs.get("pct") or 0.0)
            if st_sup > 0.0:
                weighted_by_mid[mid_i] = st_sup
                radical_by_mid[mid_i] = st_sup * max(rad_val, 0.25 if mv_name in obs_names else 0.0)
                if st_pct > 0 and total_wf <= 0:
                    total_wf = max(total_wf, st_sup / (st_pct / 100.0))

    # 极端兜底：仅存在国家层运动且无州归属
    if not weighted_by_mid and eff_sid is None:
        for mid_i, mv in mov_map.items():
            sup = float(mv.get("supporters") or 0.0)
            if sup > 0:
                weighted_by_mid[mid_i] = sup
                radical_by_mid[mid_i] = sup * float(mv.get("radicalism") or 0.0)

    if not weighted_by_mid:
        return {"primary": None, "secondary": None, "ranked": []}

    act_weights = {
        "武斗": 2.0,
        "抗议": 1.5,
        "不满": 1.15,
        "消极": 0.4,
    }

    ranked: list[dict[str, Any]] = []
    for mid_i, w_sup in weighted_by_mid.items():
        mv = mov_map[mid_i]
        mv_name = str(mv.get("name") or "").strip()
        activism = str(mv.get("activism") or "消极").strip()
        radicalism = float(mv.get("radicalism") or 0.0)
        managed = mv.get("managed_status")
        has_cw = bool(mv.get("civil_war"))
        is_obs = mv_name in obs_names
        is_active = (
            is_obs
            or activism in ("武斗", "抗议", "不满")
            or radicalism >= 0.25
            or managed == "suppressed"
            or has_cw
        )
        r_sup = radical_by_mid.get(mid_i, 0.0)
        act_w = act_weights.get(activism, 1.0)
        supp_mult = 1.25 if managed == "suppressed" else 1.0
        obs_mult = 1.8 if is_obs else 1.0
        score = (r_sup * 2.0 + w_sup) * act_w * supp_mult * obs_mult * (1.0 + radicalism)

        entry = dict(mv)
        entry.update({
            "state_weighted_supporters": round(w_sup, 1),
            "state_radical_supporters": round(r_sup, 1),
            "state_support_share": round(w_sup / total_wf, 4) if total_wf > 0 else 0.0,
            "is_obstinance": is_obs,
            "is_active": is_active,
            "turmoil_score": round(score, 2),
        })
        ranked.append(entry)

    ranked.sort(
        key=lambda e: (
            0 if e["is_active"] else 1,
            0 if e["is_obstinance"] else 1,
            -e["turmoil_score"],
            -e["state_weighted_supporters"],
            int(e.get("id") or 0),
        )
    )

    return {
        "primary": ranked[0] if ranked else None,
        "secondary": ranked[1] if len(ranked) > 1 else None,
        "ranked": ranked,
    }


# ---------------------------------------------------------------------------
# 2. 动乱州人口、驻军、温床类型与本地基建画像
# ---------------------------------------------------------------------------


def _extract_city_name(
    state_obj: Mapping[str, Any] | None,
    state_name: str,
    loc_fn: Callable[[str], str | None] | None = None,
) -> tuple[str, bool]:
    """提取州内真实城市/枢纽名，返回 (city_name, has_named_hub)。"""
    sobj = state_obj if isinstance(state_obj, Mapping) else {}
    # 1) 显式 city_name / hub_city
    for k in ("city_name", "hub_city"):
        v = sobj.get(k)
        if v and not _is_bad_label(v):
            return str(v).strip(), True
    # 2) hubs dict
    hubs = sobj.get("hubs")
    if isinstance(hubs, Mapping):
        for hk in ("city", "port"):
            v = hubs.get(hk)
            if v and not _is_bad_label(v):
                return str(v).strip(), True
    # 3) naming_data.custom_hub_names / localized_hub_names
    nd = sobj.get("naming_data")
    if isinstance(nd, Mapping):
        custom = nd.get("custom_hub_names") or []
        for idx in (0, 1):
            if idx < len(custom) and custom[idx] and not _is_bad_label(custom[idx]):
                return str(custom[idx]).strip(), True
        lkeys = nd.get("localized_hub_names") or []
        if loc_fn is not None:
            for idx in (0, 1):
                if idx < len(lkeys) and lkeys[idx]:
                    try:
                        res = loc_fn(str(lkeys[idx]))
                        if res and not _is_bad_label(res):
                            return str(res).strip(), True
                    except Exception:
                        pass
    # 4) region key -> HUB_NAME_<region>_city / _port
    region = str(sobj.get("region") or "").strip()
    if region and loc_fn is not None:
        for hub_kind in ("city", "port"):
            try:
                res = loc_fn(f"HUB_NAME_{region}_{hub_kind}")
                if res and not _is_bad_label(res):
                    return str(res).strip(), True
            except Exception:
                pass
    # 5) 回退到中文州名
    if state_name and not _is_bad_label(state_name):
        return state_name, False
    return "", False


def _unwrap_state_facts(state_facts: Any, sid: Any) -> dict[str, Any]:
    if not isinstance(state_facts, Mapping):
        return {}
    if sid is not None:
        if str(sid) in state_facts and isinstance(state_facts[str(sid)], Mapping):
            return dict(state_facts[str(sid)])
        if sid in state_facts and isinstance(state_facts[sid], Mapping):
            return dict(state_facts[sid])
    # 已是单州字典
    if any(k in state_facts for k in ("rail_key", "urban_lv", "tram", "road_key", "devastation")):
        return dict(state_facts)
    return {}


def _iter_buildings(buildings: Any) -> list[dict[str, Any]]:
    if not buildings:
        return []
    if isinstance(buildings, Mapping):
        return [dict(v) for v in buildings.values() if isinstance(v, Mapping)]
    if isinstance(buildings, (list, tuple)):
        return [dict(v) for v in buildings if isinstance(v, Mapping)]
    return []


def build_turmoil_demographic_profile(
    st_pops: Any,
    state_obj: Mapping[str, Any] | None,
    buildings: Any = None,
    state_facts: Any = None,
    loc_fn: Callable[[str], str | None] | None = None,
) -> dict[str, Any]:
    """汇总动乱州激进派人口结构、受歧视群体、本地驻军、动乱温床类型与实有基建。"""
    sobj = state_obj if isinstance(state_obj, Mapping) else {}
    sid = sobj.get("id")
    sf = _unwrap_state_facts(state_facts, sid)
    profiles = load_turmoil_profiles()

    # 州名与并入状态
    raw_name = sobj.get("name") or ""
    if _is_bad_label(raw_name) and sobj.get("region") and loc_fn is not None:
        try:
            raw_name = loc_fn(str(sobj["region"])) or ""
        except Exception:
            raw_name = ""
    state_name = str(raw_name).strip() if not _is_bad_label(raw_name) else "当地"

    incorp_raw = sobj.get("incorporation")
    if "incorporated" in sobj and isinstance(sobj.get("incorporated"), bool):
        incorporated = bool(sobj["incorporated"])
        incorp_pct = 100.0 if incorporated else round(float(incorp_raw or 0.0) * 100.0, 1)
    elif isinstance(incorp_raw, (int, float)):
        incorporated = float(incorp_raw) >= 1.0
        incorp_pct = round(min(100.0, max(0.0, float(incorp_raw) * 100.0)), 1)
    else:
        incorporated = True
        incorp_pct = 100.0

    city_name, has_named_hub = _extract_city_name(sobj, state_name, loc_fn=loc_fn)

    # 激进派人口统计
    pops = _iter_pops(st_pops)
    prof_rad: dict[str, float] = {}
    cul_rad: dict[str, float] = {}
    rel_rad: dict[str, float] = {}
    disc_cul_rad: dict[str, float] = {}
    disc_rel_rad: dict[str, float] = {}
    acc_rad: dict[str, float] = {}

    total_rad = 0.0
    disc_rad = 0.0
    total_wf = 0.0
    total_lit = 0.0
    soldier_wf = 0.0
    industrial_wf = 0.0
    agrarian_wf = 0.0

    for pop in pops:
        wf = _pop_workforce(pop)
        rad = _pop_radicals(pop)
        ptype = str(pop.get("type") or "").strip()
        total_wf += wf
        nl = pop.get("num_literate")
        if isinstance(nl, (int, float)) and nl > 0:
            total_lit += float(nl)
        if ptype in ("soldiers", "officers"):
            soldier_wf += wf
        elif ptype in ("laborers", "machinists", "engineers"):
            industrial_wf += wf
        elif ptype in ("peasants", "farmers"):
            agrarian_wf += wf

        if rad <= 0:
            continue
        total_rad += rad
        if ptype:
            prof_rad[ptype] = prof_rad.get(ptype, 0.0) + rad

        cname = (
            _resolve_culture_name(pop.get("culture_name") or pop.get("culture_zh"), loc_fn)
            or _resolve_culture_name(pop.get("culture_key"), loc_fn)
            or _resolve_culture_name(pop.get("culture"), loc_fn)
        )
        if cname:
            cul_rad[cname] = cul_rad.get(cname, 0.0) + rad

        rname = (
            _resolve_religion_name(pop.get("religion_zh"), loc_fn)
            or _resolve_religion_name(pop.get("religion"), loc_fn)
        )
        if rname:
            rel_rad[rname] = rel_rad.get(rname, 0.0) + rad

        acc_status = str(((pop.get("acceptance_data") or {}).get("acceptance_status")) or "").strip()
        if acc_status:
            acc_zh = ACCEPTANCE_NAMES.get(acc_status, "")
            if acc_zh:
                acc_rad[acc_zh] = acc_rad.get(acc_zh, 0.0) + rad
            if acc_status != "full_acceptance":
                disc_rad += rad
                if cname:
                    disc_cul_rad[cname] = disc_cul_rad.get(cname, 0.0) + rad
                if rname:
                    disc_rel_rad[rname] = disc_rel_rad.get(rname, 0.0) + rad

    def _top_list(counter: dict[str, float], name_map: dict[str, str] | None = None, limit: int = 2):
        items = sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]
        out = []
        for k, v in items:
            nm = name_map.get(k, k) if name_map else k
            if _is_bad_label(nm):
                continue
            out.append({
                "key": k,
                "name": nm,
                "radicals": int(round(v)),
                "share_pct": round(v / total_rad * 100.0, 1) if total_rad > 0 else 0.0,
            })
        return out

    top_radical_professions = _top_list(prof_rad, POP_TYPE_NAMES, limit=2)
    top_radical_cultures = _top_list(cul_rad, None, limit=2)
    top_radical_religions = _top_list(rel_rad, None, limit=2)
    discriminated_radical_pct = round(disc_rad / total_rad * 100.0, 1) if total_rad > 0 else 0.0
    discriminated_cultures = [
        k for k, _ in sorted(disc_cul_rad.items(), key=lambda kv: (-kv[1], kv[0]))[:3]
    ]
    discriminated_religions = [
        k for k, _ in sorted(disc_rel_rad.items(), key=lambda kv: (-kv[1], kv[0]))[:3]
    ]
    acceptance_breakdown = {
        k: round(v / total_rad * 100.0, 1)
        for k, v in sorted(acc_rad.items(), key=lambda kv: (-kv[1], kv[0]))
        if total_rad > 0
    }

    # 若无 POP 明细但州对象自带 top_culture，作保底主族群线索
    if not top_radical_cultures and sobj.get("top_culture") and not _is_bad_label(sobj.get("top_culture")):
        top_radical_cultures = [{
            "key": str(sobj["top_culture"]),
            "name": str(sobj["top_culture"]).strip(),
            "radicals": 0,
            "share_pct": 0.0,
        }]

    # 建筑、驻军与实有基建统计
    b_list = _iter_buildings(buildings)
    facilities = {str(x).strip().lower() for x in (sobj.get("facilities") or []) if x}

    barrack_levels = 0
    conscription_levels = 0
    garrison_b_troops = 0.0
    has_university = "university" in facilities
    has_rail = bool(sf.get("rail_key")) or ("railway" in facilities)
    has_port = "port" in facilities
    has_factory = ("factory" in facilities) or ("power_plant" in facilities)
    has_urban = (int(sf.get("urban_lv") or 0) > 0) or has_factory
    urban_lv = int(sf.get("urban_lv") or 0)
    factory_levels = 0
    agrarian_levels = 0
    port_levels = 0

    for b in b_list:
        btype = str(b.get("building") or b.get("type") or "").strip().lower()
        lv = int(b.get("levels") or b.get("level") or 0)
        if lv <= 0:
            continue
        emp = float(b.get("workforce") or b.get("employees") or b.get("staffing") or 0.0)
        if btype in ("building_barrack", "building_barracks"):
            barrack_levels += lv
            garrison_b_troops += emp
        elif btype == "building_conscription_center":
            conscription_levels += lv
            garrison_b_troops += emp
        elif btype == "building_university":
            has_university = True
        elif btype == "building_railway":
            has_rail = True
        elif btype == "building_urban_center":
            has_urban = True
            urban_lv = max(urban_lv, lv)
        if any(h in btype for h in _FACTORY_BUILDING_HINTS):
            has_factory = True
            factory_levels += lv
        if any(h in btype for h in _AGRARIAN_BUILDING_HINTS):
            agrarian_levels += lv
        if any(h in btype for h in _PORT_BUILDING_HINTS):
            has_port = True
            port_levels += lv

    garrison_levels = barrack_levels + conscription_levels
    garrison_troops = int(round(max(soldier_wf, garrison_b_troops)))
    if garrison_levels >= 10 or garrison_troops >= 10000:
        garrison_tier = "heavy"
    elif garrison_levels >= 3 or garrison_troops >= 2000:
        garrison_tier = "moderate"
    elif garrison_levels > 0 or garrison_troops > 0:
        garrison_tier = "light"
    else:
        garrison_tier = "none"

    has_tram = bool(sf.get("tram"))
    rail_key = sf.get("rail_key")

    # 识字率：优先州级显式识字率，次之 POP 加权
    lit_explicit = sobj.get("literacy")
    if isinstance(lit_explicit, str):
        try:
            lit_explicit = float(lit_explicit.rstrip("%").strip())
        except ValueError:
            lit_explicit = None
    if isinstance(lit_explicit, (int, float)):
        literacy = round(float(lit_explicit), 1)
    elif total_wf > 0:
        literacy = round(min(100.0, total_lit / total_wf * 100.0), 1)
    else:
        literacy = 0.0

    # 动乱温床分类
    arena_tags: list[str] = []
    ind_share = (industrial_wf / total_wf) if total_wf > 0 else 0.0
    if not incorporated:
        arena_tags.append("colonial")
    if has_factory or factory_levels >= 3 or urban_lv >= 10 or ind_share >= 0.25:
        arena_tags.append("industrial")
    if has_port or port_levels > 0:
        arena_tags.append("port_trade")
    if not arena_tags or (agrarian_levels > factory_levels and not has_factory and urban_lv < 5):
        arena_tags.append("agrarian")
    if has_university:
        arena_tags.append("university")

    if not incorporated:
        arena = "colonial"
    elif "industrial" in arena_tags:
        arena = "industrial"
    elif "port_trade" in arena_tags:
        arena = "port_trade"
    else:
        arena = "agrarian"

    arenas_cfg = (profiles.get("tactics") or {}).get("arenas") or {}
    arena_zh = (arenas_cfg.get(arena) or {}).get("zh") or "地方市镇"

    # 生成简明自然语言画像摘要
    summary_parts: list[str] = []
    if top_radical_professions:
        p_txt = _join_zh(f"{x['name']}（占激进派{x['share_pct']:.0f}%）" if x["share_pct"] > 0 else x["name"]
                         for x in top_radical_professions)
        summary_parts.append(f"该州激进人群以{p_txt}为骨干")
    if top_radical_cultures or top_radical_religions:
        cr_bits = []
        if top_radical_cultures:
            cr_bits.append("族群集中在" + _join_zh(_format_culture_people(x["name"]) for x in top_radical_cultures))
        if top_radical_religions:
            cr_bits.append("信仰集中在" + _join_zh(x["name"] for x in top_radical_religions))
        summary_parts.append("，".join(cr_bits))
    if discriminated_radical_pct >= 15.0:
        d_bits = []
        if discriminated_cultures:
            d_bits.append(_join_zh(_format_culture_people(c) for c in discriminated_cultures[:2]))
        if discriminated_religions:
            d_bits.append(_join_zh(f"{r}信徒" for r in discriminated_religions[:2]))
        d_who = f"（以{'、'.join(d_bits)}为主）" if d_bits else ""
        summary_parts.append(f"受歧视群体占当地激进派约{discriminated_radical_pct:.1f}%{d_who}")
    if garrison_levels > 0 or garrison_troops > 0:
        g_bits = []
        if barrack_levels > 0:
            g_bits.append(f"{barrack_levels}级兵营")
        if conscription_levels > 0:
            g_bits.append(f"{conscription_levels}级征兵中心")
        if garrison_troops > 0:
            g_bits.append(f"约{format(garrison_troops, ',')}名官兵")
        summary_parts.append("本地防务配置有" + "、".join(g_bits))
    hotbed_note = f"动乱温床属「{arena_zh}」格局" + ("，且设有高等学府，青年学子舆论活跃" if has_university else "")
    summary_parts.append(hotbed_note)

    return {
        "state_id": sid,
        "state_name": state_name,
        "city_name": city_name,
        "has_named_hub": has_named_hub,
        "incorporated": incorporated,
        "incorporation_pct": incorp_pct,
        "top_radical_professions": top_radical_professions,
        "top_radical_cultures": top_radical_cultures,
        "top_radical_religions": top_radical_religions,
        "discriminated_radical_pct": discriminated_radical_pct,
        "discriminated_cultures": discriminated_cultures,
        "discriminated_religions": discriminated_religions,
        "acceptance_breakdown": acceptance_breakdown,
        "barrack_levels": barrack_levels,
        "conscription_levels": conscription_levels,
        "garrison_levels": garrison_levels,
        "garrison_troops": garrison_troops,
        "garrison_tier": garrison_tier,
        "arena": arena,
        "arena_zh": arena_zh,
        "arena_tags": arena_tags,
        "has_university": has_university,
        "has_rail": has_rail,
        "rail_key": rail_key,
        "has_urban": has_urban,
        "urban_lv": urban_lv,
        "has_tram": has_tram,
        "has_port": has_port,
        "has_factory": has_factory,
        "literacy": literacy,
        "devastation": float(sf.get("devastation") or 0.0),
        "famine_active": bool(sf.get("famine_active")),
        "demographic_summary": "；".join(summary_parts) + "。" if summary_parts else "",
    }


# ---------------------------------------------------------------------------
# 3. 治理体系、针对群体与执法边界锚点
# ---------------------------------------------------------------------------


def _inst_tier_key(level: int) -> str:
    if level <= 0:
        return "0"
    if level <= 2:
        return "low"
    if level == 3:
        return "mid"
    return "high"


def build_turmoil_apparatus_facts(
    laws: Any,
    insts: Mapping[str, Any] | None,
    state_profile: Mapping[str, Any] | None,
    primary_mv: Mapping[str, Any] | None = None,
    has_suppression: bool = False,
) -> dict[str, Any]:
    """按并入状态 × 警务法 × 内务法 × 社会法 × 主导运动，确定性生成执法锚点。"""
    profiles = load_turmoil_profiles()
    app = profiles.get("apparatus") or {}
    law_set = _norm_set(laws)
    inst_map = insts if isinstance(insts, Mapping) else {}
    sp = state_profile if isinstance(state_profile, Mapping) else {}
    mv = primary_mv if isinstance(primary_mv, Mapping) else {}

    incorporated = bool(sp.get("incorporated", True))
    state_name = str(sp.get("state_name") or "当地").strip() or "当地"
    incorp_pct = sp.get("incorporation_pct")

    police_law = _find_law(law_set, _POLICE_LAW_KEYS, "law_no_police")
    home_law = _find_law(law_set, _HOME_AFFAIRS_LAW_KEYS, "law_no_home_affairs")
    church_law = _find_law(law_set, _CHURCH_LAW_KEYS, "")
    cit_law = _find_law(law_set, _CITIZENSHIP_LAW_KEYS, "")
    labor_law = _find_law(law_set, _LABOR_LAW_KEYS, "")
    land_slavery_law = _find_law(law_set, _LAND_SLAVERY_LAW_KEYS, "")
    speech_law = _find_law(law_set, _SPEECH_LAW_KEYS, "")
    voting_law = _find_law(law_set, _VOTING_LAW_KEYS, "")

    p_cfg = (app.get("police_laws") or {}).get(police_law) or (app.get("police_laws") or {}).get("law_no_police") or {}
    h_cfg = (app.get("home_affairs_laws") or {}).get(home_law) or (app.get("home_affairs_laws") or {}).get("law_no_home_affairs") or {}

    p_lv = int(inst_map.get("institution_police") or 0)
    h_lv = int(inst_map.get("institution_home_affairs") or 0)

    # 执法主体拼接（避免「A与B与C」叠词）
    base_enforcer = p_cfg.get("enforcer_incorp" if incorporated else "enforcer_unincorp") or "地方警备与防区驻军"
    h_name = h_cfg.get("name") or ""
    if h_cfg.get("is_secret_pol"):
        base_clean = base_enforcer.replace("与", "、")
        if incorporated:
            enforcer = f"{base_clean}及{h_name}"
        else:
            enforcer = f"{base_clean}及{h_name}派驻特派员"
    elif home_law == "law_national_guard" and incorporated:
        enforcer = f"{base_enforcer.replace('与', '、')}及国民警卫队"
    else:
        enforcer = base_enforcer

    # 1) 句一：执法主体与属地/机构格局
    p_method = p_cfg.get("suppression_method" if has_suppression else "normal_method") or ""
    p_lv_note = ((p_cfg.get("level_notes") or {}).get(_inst_tier_key(p_lv)) or "") if incorporated else ""
    if incorporated:
        s1 = f"{state_name}一线弹压与治安由{enforcer}主导，{p_method}"
        if p_lv_note and not has_suppression:
            s1 += f"（{p_lv_note}）"
        s1 += "。"
    else:
        inc_txt = f"（并入进度约{round(float(incorp_pct))}%）" if isinstance(incorp_pct, (int, float)) else ""
        s1 = f"{state_name}尚属未并入领地{inc_txt}，本土常设警政尚未铺满，当地由{enforcer}直接坐镇，{p_method}。"

    # 2) 句二：专门对付的重点群体
    targets: list[str] = []
    social_clauses: list[str] = []

    # 主导运动对应群体
    mv_type = str(mv.get("type") or "").strip()
    mv_rules = app.get("movement_target_rules") or {}
    if mv_type and mv_type in mv_rules:
        rel_zh = str(mv.get("religion_zh") or "").strip()
        if not rel_zh and sp.get("discriminated_religions"):
            rel_zh = sp["discriminated_religions"][0]
        cul_zh = str(mv.get("culture_zh") or "").strip()
        if not cul_zh and sp.get("discriminated_cultures"):
            cul_zh = sp["discriminated_cultures"][0]
        raw_t = mv_rules[mv_type].format(rel=rel_zh or "当地受压教派", cul=cul_zh or "当地少数")
        targets.append(raw_t)

    # 内务法默认盯防群体（尤其非常委员会盯旧富商铺、秘密警察盯地下结社）
    if h_cfg.get("is_secret_pol") or home_law == "law_national_guard":
        for t in (h_cfg.get("targets_default") or []):
            targets.append(str(t))

    # 关联社会法盯防群体与短句
    soc_tbl = app.get("social_law_targets") or {}
    for grp_key, active_lk in (
        ("church", church_law),
        ("citizenship", cit_law),
        ("labor_assoc", labor_law),
        ("land_slavery", land_slavery_law),
        ("voting", voting_law),
    ):
        rec = (soc_tbl.get(grp_key) or {}).get(active_lk)
        if not isinstance(rec, Mapping):
            continue
        t = str(rec.get("target") or "").strip()
        c = str(rec.get("clause") or "").strip()
        if t:
            # 若主导运动已具体点出同维度宗教/族群受压对象，省略泛称重复，保留对应制度说明句
            if grp_key == "church" and any(("教" in x and "信众" in x) for x in targets):
                pass
            elif grp_key == "citizenship" and any("族裔社群" in x for x in targets):
                pass
            else:
                if grp_key == "church" and sp.get("discriminated_religions"):
                    t = f"{_join_zh(sp['discriminated_religions'][:2])}僧侣信众社群"
                elif grp_key == "citizenship" and sp.get("discriminated_cultures"):
                    t = f"{_join_zh(_format_culture_people(c0) for c0 in sp['discriminated_cultures'][:2])}社群与地方乡老"
                targets.append(t)
        if c and (t or grp_key == "church"):
            social_clauses.append(c)

    # 补充言论法针对群体（仅严管言论法添入盯防对象）
    speech_rec = (soc_tbl.get("speech") or {}).get(speech_law) or {}
    if speech_rec.get("target"):
        targets.append(str(speech_rec["target"]))

    # 若仍无具体群体，回退内务默认
    if not targets:
        targets.extend(str(t) for t in (h_cfg.get("targets_default") or ["街头抗议骨干与抗税人群"]))

    target_groups = _dedup(targets)[:4]
    s2 = f"执法与盯防矛头重点指向{_join_zh(target_groups)}"
    if social_clauses:
        s2 += f"；{social_clauses[0]}"
    s2 += "。"

    # 3) 句三：执法边界与手段
    if has_suppression:
        h_bound = h_cfg.get("boundary_suppression") or h_cfg.get("boundary_normal") or ""
    elif not incorporated:
        h_bound = h_cfg.get("boundary_unincorporated") or h_cfg.get("boundary_normal") or ""
    else:
        h_bound = h_cfg.get("boundary_normal") or ""

    speech_clause = str(speech_rec.get("clause") or "").strip()
    bound_bits = [b for b in (h_bound, speech_clause) if b]
    if h_lv >= 4 and incorporated and h_cfg.get("is_secret_pol"):
        bound_bits.append(f"{h_name}编制庞大，情报与基层线人网已深植城镇街巷")
    elif h_lv >= 4 and incorporated and h_cfg.get("is_liberty_guard"):
        bound_bits.append("宪政护权机构覆及县乡，司法救济与议会质询对强力手段形成鲜明制衡")

    boundary_text = "；".join(_dedup(bound_bits)) + "。" if bound_bits else ""
    sentences = [s for s in (s1, s2, boundary_text) if s]

    return {
        "enforcer": enforcer,
        "target_groups": target_groups,
        "boundary_text": boundary_text,
        "sentences": sentences,
        "text": "\n".join(sentences),
        "police_law": police_law,
        "home_affairs_law": home_law,
        "speech_law": speech_law,
        "church_law": church_law,
        "citizenship_law": cit_law,
        "labor_law": labor_law,
        "incorporated": incorporated,
    }


# ---------------------------------------------------------------------------
# 4. 跨时代镇压手段、民间反镇压形态、街垒与后期游击门控
# ---------------------------------------------------------------------------


def _resolve_era_tier(tech_set: set[str], tech_sets_cfg: Mapping[str, Any]) -> str:
    modern_markers = set(tech_sets_cfg.get("modern_era_markers") or ())
    ind_markers = set(tech_sets_cfg.get("industrial_era_markers") or ())
    if tech_set & modern_markers:
        return "modern"
    if tech_set & ind_markers:
        return "industrial"
    return "preindustrial"


def _resolve_activism_tier(
    primary_mv: Mapping[str, Any] | None,
    has_suppression: bool,
    rad_pct: float,
    obstinance_pct: float,
) -> str:
    mv = primary_mv if isinstance(primary_mv, Mapping) else {}
    mv_act = str(mv.get("activism") or "").strip()
    mv_cw = bool(mv.get("civil_war"))
    if mv_act == "武斗" or mv_cw or (has_suppression and (rad_pct >= 50.0 or mv_act == "抗议")):
        return "violent"
    if mv_act == "抗议" or has_suppression or rad_pct >= 50.0:
        return "protest"
    if obstinance_pct >= 25.0 and rad_pct >= 45.0:
        return "protest"
    return "simmering"


def build_turmoil_tactics_facts(
    tech_keys: Any,
    laws: Any,
    state_profile: Mapping[str, Any] | None,
    primary_mv: Mapping[str, Any] | None = None,
    has_suppression: bool = False,
    obstinance_pct: float = 0.0,
    rad_pct: float = 0.0,
) -> dict[str, Any]:
    """严格按 tech_keys ∩ 本地实有基建，生成当世镇压、民间抗争与街垒/游击态势。"""
    profiles = load_turmoil_profiles()
    tcfg = profiles.get("tactics") or {}
    tech_sets = tcfg.get("tech_sets") or {}
    tech_set = _norm_set(tech_keys)
    law_set = _norm_set(laws)
    sp = state_profile if isinstance(state_profile, Mapping) else {}

    era_tier = _resolve_era_tier(tech_set, tech_sets)
    activism_tier = _resolve_activism_tier(primary_mv, bool(has_suppression), float(rad_pct or 0.0), float(obstinance_pct or 0.0))

    state_name = str(sp.get("state_name") or "当地").strip() or "当地"
    city_name = str(sp.get("city_name") or "").strip()
    has_named_hub = bool(sp.get("has_named_hub"))
    incorporated = bool(sp.get("incorporated", True))
    has_rail_local = bool(sp.get("has_rail"))
    has_urban = bool(sp.get("has_urban"))
    urban_lv = int(sp.get("urban_lv") or 0)
    has_tram = bool(sp.get("has_tram"))
    has_port = bool(sp.get("has_port"))
    has_factory = bool(sp.get("has_factory"))
    has_university = bool(sp.get("has_university"))
    literacy = float(sp.get("literacy") or 0.0)
    arena = str(sp.get("arena") or ("colonial" if not incorporated else "agrarian"))
    arenas_cfg = tcfg.get("arenas") or {}
    arena_zh = (arenas_cfg.get(arena) or {}).get("zh") or "地方市镇"
    arena_scene = (arenas_cfg.get(arena) or {}).get("scene") or ""

    # 科技与本地基建交集标记
    rail_tech_ok = bool(tech_set & set(tech_sets.get("rail_techs") or ()))
    can_rail_move = has_rail_local and rail_tech_ok
    has_telegraph = "electric_telegraph" in tech_set
    has_telephone = "telephone" in tech_set
    has_radio = "radio" in tech_set
    has_archives = "central_archives" in tech_set
    has_id_docs = "identification_documents" in tech_set
    has_camera = "camera" in tech_set
    has_mass_prop = ("mass_propaganda" in tech_set) or ("war_propaganda" in tech_set)
    has_print_tech = bool(tech_set & set(tech_sets.get("print_media_techs") or ()))
    has_motor = "combustion_engine" in tech_set
    has_armor = ("mobile_armor" in tech_set) or ("armored_division" in tech_set)
    has_auto_mg = "automatic_machine_guns" in tech_set
    has_bolt_rifle = "bolt_action_rifles" in tech_set
    has_chem_gas = "chemical_warfare" in tech_set
    has_hand_mg = "handcranked_machine_gun" in tech_set
    has_repeaters = "repeaters" in tech_set
    has_breech = ("breech_loading_artillery" in tech_set) or ("rifling" in tech_set)

    speech_law = _find_law(law_set, _SPEECH_LAW_KEYS, "")
    home_law = _find_law(law_set, _HOME_AFFAIRS_LAW_KEYS, "law_no_home_affairs")
    labor_law = _find_law(law_set, _LABOR_LAW_KEYS, "")
    is_tight_speech = speech_law in ("law_outlawed_dissent", "law_censorship")
    is_secret_pol = home_law in (
        "law_secret_police",
        "law_okhrana",
        "law_extraordinary_commission",
        "law_third_section",
        "law_shinsengumi",
    )
    is_open_speech = speech_law in ("law_protected_speech", "law_free_speech", "law_right_of_assembly")

    # ------------------------------------------------------------------
    # (1) 当世镇压组织与武备手段（指挥侦控轴 + 机动清场轴）
    # ------------------------------------------------------------------
    cmd_bits: list[str] = []
    if era_tier == "modern":
        comm_items = []
        if has_telephone:
            comm_items.append("电话专线")
        elif has_telegraph:
            comm_items.append("电报专线")
        if has_radio:
            comm_items.append("无线电台")
        if comm_items:
            cmd_bits.append(f"依托{'与'.join(comm_items)}实时调度警备防区")
        rec_items = []
        if has_archives:
            rec_items.append("中央密档")
        if has_id_docs:
            rec_items.append("身份证件查验")
        if has_camera:
            rec_items.append("嫌犯照相留档")
        if rec_items:
            cmd_bits.append("结合" + "、".join(rec_items) + "锁定重点人员")
        if has_mass_prop:
            cmd_bits.append("并以官办广播与大幅布告造势压阵")
    elif era_tier == "industrial":
        if has_telegraph:
            cmd_bits.append("依托电报线路即时通传各府县警讯")
        else:
            cmd_bits.append("依托驿递急报与城防哨卡串联讯息")
        rec_items = []
        if has_archives:
            rec_items.append("中央档案名册")
        if has_id_docs:
            rec_items.append("路引身份证件查验")
        if has_camera:
            rec_items.append("照相留档")
        if rec_items:
            cmd_bits.append("辅以" + "、".join(rec_items) + "稽查过往人等")
    else:
        cmd_bits.append("依靠驿马急递文书、保甲具结与城门渡口盘查维系警戒")

    mob_bits: list[str] = []
    if can_rail_move:
        mob_bits.append("借既有铁路干线迅速调运弹压兵力")
    elif has_port and not incorporated:
        mob_bits.append("依托官船水路与驿道调派防区兵勇")
    else:
        mob_bits.append("沿官道驿路徒步或乘马急行调兵弹压")

    heavy_mode = (activism_tier == "violent") or bool(has_suppression)
    if heavy_mode:
        if era_tier == "modern":
            gear = []
            if has_bolt_rifle:
                gear.append("栓动步枪")
            if has_auto_mg:
                gear.append("自动机枪火力点")
            if has_armor:
                gear.append("装甲车巡街")
            elif has_motor:
                gear.append("机动卡车运兵分队")
            if has_chem_gas:
                gear.append("催泪与防暴毒气")
            if not gear:
                gear.append("制式步枪与成建制武装队列")
            mob_bits.append("出动" + "、".join(gear) + "封控要冲并强力清场")
        elif era_tier == "industrial":
            gear = []
            if has_repeaters:
                gear.append("连发步枪")
            elif has_breech:
                gear.append("后膛线膛步枪")
            else:
                gear.append("制式步枪")
            if has_hand_mg:
                gear.append("手摇机枪")
            if "breech_loading_artillery" in tech_set:
                gear.append("后膛野炮")
            mob_bits.append("以" + "、".join(gear) + "及骑警队列封锁街口、强力驱散聚众")
        else:
            mob_bits.append("动用营兵步队齐射排枪、马队刀枪驱散并在要冲架设火炮威慑")
    else:
        if era_tier == "modern":
            mob_bits.append("以武装巡逻队、路口岗哨验照与重点盯防维持戒备")
        elif era_tier == "industrial":
            mob_bits.append("以巡警步巡、骑巡哨卡与逐户核查旅舍维持街面管控")
        else:
            mob_bits.append("以官署差役巡街、城门夜禁与乡保连坐盘查压制骚动")

    suppression_text = "，".join(cmd_bits + mob_bits) + "。"

    # ------------------------------------------------------------------
    # (2) 当世反镇压与民间抗争组织形态（识字率 × 传播科技 × 言论法 × 温床）
    # ------------------------------------------------------------------
    counter_bits: list[str] = []
    # 联络与动员载体（严守低识字/无大众传播不写油印小报）
    if literacy < 30.0 or not has_print_tech:
        mv_rel = str((primary_mv or {}).get("religion_zh") or "").strip()
        venue = "佛寺讲经堂、茶肆与乡间集市" if "佛" in mv_rel else "茶馆酒肆、乡间集市、宗祠与礼拜场所"
        counter_bits.append(f"民间联络主要依托{venue}口耳相传，间以手抄揭帖、木刻告示与乡约串联汇聚人心")
    elif literacy < 65.0 or era_tier == "industrial":
        if is_tight_speech or is_secret_pol:
            counter_bits.append("民间串联依托地下秘密印厂、暗夜散发的铅印或油印小报与茶馆暗语接头传递号召")
        else:
            counter_bits.append("民间动员借助地方报馆社论、铅印传单、广场街头演说与联署请愿书迅速扩散声势")
    else:
        if is_open_speech and is_secret_pol:
            counter_bits.append("民间一面借宪法保护的公开报刊、联署请愿与广场演讲发声，一面以单线联络与隐蔽聚会防范政保耳目追查")
        elif is_tight_speech or is_secret_pol:
            counter_bits.append("民间抗争依托隐蔽油印宣传网、单线秘密联络与伪造证件掩护骨干跨区串联")
        else:
            counter_bits.append("民间动员借助公开报刊传单、大众集会演讲与跨行业社团通电掀起持久声浪")

    # 抗争组织形态（结合温床、高校与劳工/内务法）
    org_items: list[str] = []
    if has_factory or arena == "industrial":
        if labor_law in ("law_combination_acts", "law_anti_strike_laws"):
            org_items.append("厂矿工人秘密推举代表组织停工罢工与暗中纠察")
        else:
            org_items.append("工会纠察队串联厂矿发起跨厂总罢工与厂门静坐")
    if has_port or arena == "port_trade":
        org_items.append("商埠码头脚夫与铺户以罢市歇业、拒运货箱声援抗议")
    if arena in ("agrarian", "colonial"):
        if obstinance_pct >= 15.0:
            org_items.append("乡里村社与地方社群借拖缴田赋商税、规避征调展开大面积消极抗拒")
        else:
            org_items.append("乡间佃户与村社结伴抗租抗税、围堵税卡施压官署")
    if has_university and literacy >= 25.0:
        org_items.append("本地高校学子借罢课演讲、散发传单串联市民声援")
    if is_secret_pol and has_id_docs and era_tier in ("industrial", "modern"):
        org_items.append("核心骨干采取单线联络与假证换宿以躲避耳目追查")

    if org_items:
        counter_bits.append("；".join(_dedup(org_items)[:3]))
    counter_text = "；".join(counter_bits) + "。"

    # ------------------------------------------------------------------
    # (3) 特色现场锚点：城市街垒 / 后期地区游击队 / 潜伏消极抗拒态
    # ------------------------------------------------------------------
    field_phenomena: list[str] = []
    if arena_scene:
        field_phenomena.append(f"地方动乱格局属{arena_zh}，{arena_scene}。")

    # A. 城市街垒门控
    has_city_node = bool(
        (urban_lv > 0)
        or has_urban
        or has_factory
        or has_port
        or (city_name and (has_named_hub or has_suppression or activism_tier == "violent"))
    )
    barricade_gate = has_city_node and (
        activism_tier == "violent"
        or bool(has_suppression)
        or (float(rad_pct or 0.0) >= 45.0 and activism_tier == "protest")
    )
    barricade_text = ""
    has_barricades = False
    if barricade_gate:
        has_barricades = True
        place = city_name or state_name
        mat_tbl = tcfg.get("barricade_materials") or {}
        if era_tier == "modern":
            if has_tram:
                mat = mat_tbl.get("modern_tram") or "铁丝网、沙袋工事与电车路障"
            elif has_motor:
                mat = mat_tbl.get("modern_truck") or "铁丝网、沙袋工事与倾覆卡车路障"
            else:
                mat = mat_tbl.get("modern_plain") or "铁丝网、沙袋工事与钢板路障"
        elif era_tier == "industrial":
            mat = (mat_tbl.get("industrial_rail") if has_rail_local else mat_tbl.get("industrial_norail")) or "枕木、钢板与沙袋"
        else:
            mat = mat_tbl.get("preindustrial") or "翻倒木板车、条石与土包"

        if activism_tier == "violent" or has_suppression:
            barricade_text = f"{place}多处街口出现由{mat}垒起的街垒，抗争人群与军警隔垒对峙、反复拉锯争夺街面。"
        else:
            barricade_text = f"{place}部分闹市街口与坊巷出现由{mat}仓促垒起的街垒路障，人群以此阻滞巡防入巷并声援罢市集会。"
        field_phenomena.append(barricade_text)

    # B. 后期地区游击队门控（严格限定后期科技门槛，杜绝前工业/早中期穿越）
    g_modern = set(tech_sets.get("guerrilla_modern_techs") or ())
    g_ideo = set(tech_sets.get("guerrilla_ideology_techs") or ())
    g_late_arms = set(tech_sets.get("guerrilla_late_firearms") or ())
    late_era_ok = bool(tech_set & g_modern) or (
        len(tech_set & g_ideo) >= 2 and bool(tech_set & g_late_arms)
    )
    guerrilla_intensity_ok = (
        bool(has_suppression)
        or activism_tier == "violent"
        or ((not incorporated) and float(rad_pct or 0.0) >= 40.0)
        or float(obstinance_pct or 0.0) >= 25.0
    )
    guerrilla_text = ""
    has_guerrillas = False
    if late_era_ok and guerrilla_intensity_ok:
        has_guerrillas = True
        line_target = "税卡、电线与补给线" if (has_telegraph or has_telephone) else "税卡、驿道与补给线"
        terrain = "乡野边地与外围村寨" if incorporated else "属地乡野、林莽边地与交通外围"
        guerrilla_text = (
            f"{state_name}{terrain}已有零星游击队出没，频频袭扰{line_target}，"
            "依托地形与民间掩护化整为零、与清剿军警周旋。"
        )
        field_phenomena.append(guerrilla_text)

    # C. 潜伏/消极抗拒态（simmering）：正向写明暗流、怠工抗税与揭帖
    if activism_tier == "simmering":
        field_phenomena.append(
            f"{state_name}当前整体处于暗流潜伏与消极抗拒状态，表现为坊间怠工、抗税拖缴、匿名揭帖与暗中串联，街面维持表面秩序而高压暗流持续积聚。"
        )
    elif obstinance_pct >= 15.0 and not has_suppression:
        field_phenomena.append(
            f"{state_name}民间消极抗拒面达{obstinance_pct:.1f}%，征税、征兵、文化同化与官署日常政令推行均遭软性抵制而步履维艰。"
        )

    full_lines = [
        f"当世弹压与布控：{suppression_text}",
        f"民间动员与抗争：{counter_text}",
    ] + [f"现场态势：{p}" for p in field_phenomena]

    return {
        "era_tier": era_tier,
        "activism_tier": activism_tier,
        "arena": arena,
        "arena_zh": arena_zh,
        "city_name": city_name or state_name,
        "has_barricades": has_barricades,
        "has_guerrillas": has_guerrillas,
        "barricade_text": barricade_text,
        "guerrilla_text": guerrilla_text,
        "suppression_text": suppression_text,
        "counter_text": counter_text,
        "field_phenomena": field_phenomena,
        "text": "\n".join(full_lines),
    }


# ---------------------------------------------------------------------------
# 5. 报纸轻量协同简讯（供 render_politics / render_society 调用）
# ---------------------------------------------------------------------------


def _collect_newspaper_hotspots(data: Mapping[str, Any]) -> list[dict[str, Any]]:
    states = data.get("states") or []
    state_by_id = {
        s.get("id"): s for s in states if isinstance(s, Mapping) and s.get("id") is not None
    }
    state_social = data.get("state_social") if isinstance(data.get("state_social"), Mapping) else {}
    state_facts = data.get("state_facts") if isinstance(data.get("state_facts"), Mapping) else {}
    state_obst = data.get("state_obstinance") if isinstance(data.get("state_obstinance"), Mapping) else {}

    supp_sids: set[int] = set()
    supp_names: dict[int, str] = {}
    for d in (data.get("state_decrees") or []):
        if isinstance(d, Mapping) and d.get("type") == "decree_violent_suppression":
            sid = d.get("state_id")
            if sid is not None:
                supp_sids.add(sid)
                if d.get("state"):
                    supp_names[sid] = str(d["state"]).strip()
    for sid, st in state_by_id.items():
        for d in (st.get("decrees") or []):
            if isinstance(d, Mapping) and d.get("type") == "decree_violent_suppression":
                supp_sids.add(sid)

    candidate_ids: set[int] = set(state_by_id.keys()) | set(supp_sids)
    for k in state_social.keys():
        try:
            candidate_ids.add(int(k))
        except (TypeError, ValueError):
            pass
    for k in state_obst.keys():
        try:
            candidate_ids.add(int(k))
        except (TypeError, ValueError):
            pass

    rows: list[dict[str, Any]] = []
    for sid in sorted(candidate_ids):
        st = dict(state_by_id.get(sid) or {"id": sid})
        soc = state_social.get(str(sid)) or state_social.get(sid) or {}
        obs = state_obst.get(str(sid)) or state_obst.get(sid) or {}
        sf = state_facts.get(str(sid)) or state_facts.get(sid) or {}

        rad_pct = float(soc.get("radicals_pct") or st.get("radicals_pct") or 0.0)
        obs_pct = float(obs.get("pct") or 0.0)
        has_supp = sid in supp_sids
        if not (rad_pct >= 35.0 or has_supp or obs_pct >= 15.0):
            continue

        if not st.get("name"):
            st["name"] = obs.get("name") or supp_names.get(sid) or ""
        if "literacy" not in st and isinstance(soc.get("literacy"), (int, float)):
            st["literacy"] = soc["literacy"]

        rows.append({
            "sid": sid,
            "state": st,
            "social": soc,
            "obstinance": obs,
            "facts": sf,
            "rad_pct": rad_pct,
            "obs_pct": obs_pct,
            "has_suppression": has_supp,
        })

    rows.sort(
        key=lambda r: (
            0 if r["has_suppression"] else 1,
            -max(r["rad_pct"], r["obs_pct"] * 1.4),
            -r["obs_pct"],
            r["sid"],
        )
    )
    return rows


def render_newspaper_turmoil_brief(
    snap_or_data: Mapping[str, Any] | None,
    tech_keys: Any = None,
) -> dict[str, Any]:
    """生成报纸政情与社会版的 1~2 行高动乱/暴力镇压州简讯（不增新板块）。

    触发门槛：存在激进占比 >= 35% 的高动乱州、施行「暴力镇压」令，或消极抗拒 >= 15%。
    """
    if not isinstance(snap_or_data, Mapping):
        return {
            "politics_lines": [],
            "society_lines": [],
            "has_hotspot": False,
            "has_suppression": False,
        }

    hotspots = _collect_newspaper_hotspots(snap_or_data)
    if not hotspots:
        return {
            "politics_lines": [],
            "society_lines": [],
            "has_hotspot": False,
            "has_suppression": False,
        }

    laws = snap_or_data.get("active_laws") or snap_or_data.get("laws") or []
    insts = snap_or_data.get("institution_levels") or snap_or_data.get("institutions") or {}
    tkeys = tech_keys if tech_keys is not None else (snap_or_data.get("tech_keys") or [])
    mvs = snap_or_data.get("political_movements") or []
    nat_lit = snap_or_data.get("literacy")
    if isinstance(nat_lit, str):
        try:
            nat_lit = float(nat_lit.rstrip("%").strip())
        except ValueError:
            nat_lit = 0.0

    top_items = hotspots[:2]
    has_any_supp = any(r["has_suppression"] for r in hotspots)
    pol_lines: list[str] = []
    soc_lines: list[str] = []

    for r in top_items:
        st = dict(r["state"])
        if not st.get("literacy") and isinstance(nat_lit, (int, float)):
            st["literacy"] = nat_lit
        sp = build_turmoil_demographic_profile(None, st, state_facts=r["facts"])
        mv_res = select_turmoil_movements(None, mvs, r["obstinance"], state_id=r["sid"])
        primary_mv = mv_res.get("primary")
        app = build_turmoil_apparatus_facts(
            laws, insts, sp, primary_mv=primary_mv, has_suppression=r["has_suppression"]
        )
        tac = build_turmoil_tactics_facts(
            tkeys,
            laws,
            sp,
            primary_mv=primary_mv,
            has_suppression=r["has_suppression"],
            obstinance_pct=r["obs_pct"],
            rad_pct=r["rad_pct"],
        )

        sname = sp["state_name"]
        stat_bits: list[str] = []
        if r["rad_pct"] > 0:
            stat_bits.append(f"激进派占比约{r['rad_pct']:.1f}%")
        if r["obs_pct"] >= 15.0:
            stat_bits.append(f"消极抗拒达{r['obs_pct']:.1f}%")
        if r["has_suppression"]:
            stat_bits.append("官府正施行「暴力镇压」")
        elif not sp["incorporated"]:
            stat_bits.append("尚属未并入领地")
        stat_txt = "（" + "，".join(stat_bits) + "）" if stat_bits else ""

        mv_txt = ""
        if primary_mv and primary_mv.get("name"):
            mv_act = primary_mv.get("activism") or ""
            act_tag = f"（{mv_act}）" if mv_act in ("武斗", "抗议", "不满") else ""
            mv_txt = f"，主导风潮为{primary_mv['name']}{act_tag}"

        tgt_txt = _join_zh(app["target_groups"][:2])
        pol_lines.append(
            f"- 地方动乱与弹压态势：{sname}{stat_txt}{mv_txt}；当地由{app['enforcer']}坐镇管控，"
            f"重点盯防{tgt_txt}。"
        )

        # 社会版聚焦街头/街垒/游击/消极抗拒实景
        soc_parts: list[str] = []
        if tac["has_barricades"]:
            soc_parts.append(tac["barricade_text"].rstrip("。"))
        if tac["has_guerrillas"]:
            soc_parts.append(tac["guerrilla_text"].rstrip("。"))
        if not soc_parts:
            if r["obs_pct"] >= 15.0:
                soc_parts.append(f"{sname}坊间抗税怠工与消极抗拒蔓延，官署政令与常规征调受阻")
            else:
                soc_parts.append(tac["counter_text"].rstrip("。"))
        soc_lines.append(f"- 地方社会动荡实景（{sname}）：" + "；".join(soc_parts) + "。")

    return {
        "politics_lines": pol_lines[:2],
        "society_lines": soc_lines[:2],
        "has_hotspot": True,
        "has_suppression": has_any_supp,
    }


# ---------------------------------------------------------------------------
# 6. 杂志声部构建器（供 Wave 2 对接 prompt_engine.compose_magazine_voice）
# ---------------------------------------------------------------------------


def build_turmoil_voice(
    section_key: str,
    *,
    activism_tier: str = "protest",
    has_suppression: bool = False,
    incorporated: bool = True,
    era_tier: str = "industrial",
    arena: str = "industrial",
    has_barricades: bool = False,
    has_guerrillas: bool = False,
    city_name: str = "",
    state_name: str = "",
    speech_law: str = "",
) -> dict[str, Any]:
    """按动乱烈度、时代与现场锚点装配杂志声部与单节写作引导（全正向表述）。"""
    profiles = load_turmoil_profiles()
    vcfg = profiles.get("voices") or {}
    tier = activism_tier if activism_tier in ("violent", "protest", "simmering") else "protest"
    if has_suppression and tier == "simmering":
        tier = "protest"

    base_voice = (vcfg.get("base_by_tier") or {}).get(tier) or (
        "将镜头沉入动乱街区与官署案头，如实记录各方诉求、执法边界与普通家庭的日常承压。"
    )
    sec_map = (vcfg.get("section_guidance") or {}).get(section_key) or {}
    clauses: list[str] = []
    if sec_map.get(tier):
        clauses.append(str(sec_map[tier]))

    if not incorporated and section_key in ("lead", "institutions"):
        u_tpl = vcfg.get("unincorporated_clause") or ""
        if u_tpl:
            clauses.append(u_tpl)

    if has_barricades and section_key in ("lead", "clash"):
        b_tpl = vcfg.get("barricade_clause") or ""
        if b_tpl:
            clauses.append(b_tpl.format(city=city_name or state_name or "当地城区"))

    if has_guerrillas and section_key in ("movement", "clash"):
        g_tpl = vcfg.get("guerrilla_clause") or ""
        if g_tpl:
            clauses.append(g_tpl.format(state=state_name or "当地"))

    if speech_law in ("law_protected_speech", "law_free_speech") and section_key == "institutions":
        clauses.append("写清宪制言论保护对官署与政保行动形成的公开舆论与程序边界")
    elif speech_law == "law_outlawed_dissent" and section_key in ("movement", "institutions"):
        clauses.append("写清异议非法高压下地下串联、密捕查抄与市井缄口的压抑日常")

    return {
        "voice_key": f"turmoil_{tier}",
        "voice_guide": base_voice,
        "section_clauses": _dedup(clauses),
        "era_tier": era_tier,
        "arena": arena,
        "activism_tier": tier,
    }


TURMOIL_VOICE_BUILDER = build_turmoil_voice

__all__ = [
    "POP_TYPE_NAMES",
    "RELIGION_NAMES",
    "ACCEPTANCE_NAMES",
    "load_turmoil_profiles",
    "clear_turmoil_cache",
    "select_turmoil_movements",
    "build_turmoil_demographic_profile",
    "build_turmoil_apparatus_facts",
    "build_turmoil_tactics_facts",
    "render_newspaper_turmoil_brief",
    "build_turmoil_voice",
    "TURMOIL_VOICE_BUILDER",
]
