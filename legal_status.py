# -*- coding: utf-8 -*-
"""法权身份单一事实源（同龄人系统）。

本模块只负责把「现行法律 + 人物法权身份」确定性地翻译成：
  * 蓄奴制度（legacy / trade / colonial / debt，或禁止蓄奴）；
  * 农奴制与五档妇女法下的十项法权能力；
  * 监护人类别（guardian_kind，与能力分开）；
  * 个人法权身份的出生状态与年初转换（advance_identity）。

设计约束：
  * 全部名称、摘要、能力矩阵、监护规则、优先级、转换标签都在
    ``data/legal_status_profiles.json``；本模块不另存一份口径。
  * 纯标准库，不导入 peer_events / epilogue，避免循环依赖。
  * 不读写人物存档、不调用 LLM、不产生文件副作用（load_profiles 只读）。
  * 纯函数均不修改传入的 identity / active_laws；advance_identity 返回新 dict。

关键政策（与 data/legal_status_profiles.json 一致）：
  * 蓄奴法优先级：legacy > trade > colonial > debt；禁止蓄奴在册时压倒一切，
    不产生任何现行蓄奴模式。
  * 遗留、贸易、殖民地奴隶制世袭；债务奴隶制只及债务人本人，其子女出生即
    为自由民（随户挂有债户关系，不入奴籍）。债务奴隶制废止时只解除债户关系。
  * 奴隶／获释自由民、农奴、五档妇女法的能力矩阵由 JSON 定义；被奴役者仅保留
    下田耕作与家内田作，农奴与女性能力取交集。
  * 曾为奴者获释后身份为 freed，永不再被奴役；其能力与自由民相同，仍受妇女法
    矩阵约束。
"""

from __future__ import annotations

import copy
import json
import os
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path
from typing import Any

__all__ = [
    "load_profiles",
    "active_slavery_modes",
    "slavery_mode",
    "slavery_info",
    "women_law_key",
    "women_profile",
    "initial_identity",
    "capabilities_for",
    "guardian_kind",
    "advance_identity",
    "legal_context_lines",
    "slavery_article_facts",
    "slavery_role_label",
    "slavery_pop_note",
    "slavery_budget_note",
    "slavery_crime_sentence",
    "slavery_summary",
    "status_label",
    "clear_profiles_cache",
    "CAPABILITY_KEYS",
    "STATUS_KEYS",
    "SLAVERY_MODES",
    "WOMEN_LAW_KEYS",
]


_PROFILE_PATH = Path(__file__).resolve().parent / "data" / "legal_status_profiles.json"

# 仅用于校验档案是否被误删/误改；业务口径仍全部来自 JSON。
_REQUIRED_SLAVERY_MODES = ("legacy", "trade", "colonial", "debt")
_REQUIRED_CAPABILITIES = (
    "property",
    "contract",
    "wage_work",
    "field_work",
    "family_field_work",
    "vote",
    "independent_move",
    "office",
    "gentry",
    "finance",
)
_REQUIRED_WOMEN_LAWS = (
    "law_no_womens_rights",
    "law_women_in_the_fields",
    "law_women_own_property",
    "law_women_in_the_workplace",
    "law_womens_suffrage",
)
_REQUIRED_STATUSES = ("free", "freed", "enslaved", "serf")
_REQUIRED_TRANSITION_KINDS = (
    "emancipated",
    "debt_household_released",
    "serf_emancipated",
    "enserfed",
    "mode_changed",
)
_REQUIRED_TRANSITION_LABELS = (
    "emancipated_banned_debt",
    "emancipated_banned",
    "emancipated_repealed_debt",
    "emancipated_repealed",
    "emancipated_replaced_by_debt",
    "debt_household_released_banned",
    "debt_household_released_repealed",
    "debt_household_released_other",
    "serf_emancipated",
    "enserfed",
    "mode_changed",
)

_IDENTITY_DEFAULTS: dict[str, Any] = {
    "legal_status": "free",
    "enslaved_mode": None,
    "ever_enslaved": False,
    "freed_year": None,
    "freed_from": "",
    "household_debt_bonded": False,
    "parent_enslaved_mode": None,
    "legal_origin": "freeborn",
    "serf_freed_year": None,
}
# household_debt_released_year 只在已出现或本次释放时写入；这样 peer_events 的
# _identity_view 即使暂未携带该字段，也不会在次年把 state 中已记录的年份清空。

_POP_ALIASES = {"slave": "slaves", "peasant": "peasants"}
_STATUS_ALIASES = {
    "slave": "enslaved",
    "bonded": "enslaved",
    "freedman": "freed",
    "freeborn": "free",
}


# ---------------------------------------------------------------------------
# 档案加载与校验
# ---------------------------------------------------------------------------


def _validate_profiles(profiles: Any, path: str) -> None:
    """对 JSON 档案做结构性校验；错误信息带路径，便于定位。

    此处只检查本模块会读取的键与类型，不限制额外说明字段。
    """

    def fail(message: str) -> None:
        raise ValueError(f"法权档案无效（{path}）：{message}")

    if not isinstance(profiles, dict):
        fail("顶层必须是 JSON 对象")
    if not isinstance(profiles.get("schema_version"), int):
        fail("schema_version 必须是整数")

    # --- 蓄奴法 ---
    slavery = profiles.get("slavery")
    if not isinstance(slavery, dict):
        fail("slavery 必须是对象")
    modes = slavery.get("modes")
    if not isinstance(modes, dict):
        fail("slavery.modes 必须是对象")
    for mode in _REQUIRED_SLAVERY_MODES:
        rec = modes.get(mode)
        if not isinstance(rec, dict):
            fail(f"slavery.modes.{mode} 缺失")
        if rec.get("mode") != mode:
            fail(f"slavery.modes.{mode}.mode 应为 {mode!r}")
        if not isinstance(rec.get("law_key"), str) or not rec["law_key"]:
            fail(f"slavery.modes.{mode}.law_key 缺失")
        for key in ("name", "summary", "detail", "newborn_status", "adult_status", "legal_origin"):
            if not isinstance(rec.get(key), str) or not rec[key]:
                fail(f"slavery.modes.{mode}.{key} 必须是非空字符串")
        if not isinstance(rec.get("hereditary"), bool):
            fail(f"slavery.modes.{mode}.hereditary 必须是布尔值")
        if not isinstance(rec.get("banned"), bool):
            fail(f"slavery.modes.{mode}.banned 必须是布尔值")
    priority = slavery.get("priority")
    if not isinstance(priority, list) or set(priority) != set(_REQUIRED_SLAVERY_MODES):
        fail("slavery.priority 必须恰好包含 legacy/trade/colonial/debt")
    laws = slavery.get("laws")
    if not isinstance(laws, dict):
        fail("slavery.laws 必须是对象")
    for mode in _REQUIRED_SLAVERY_MODES:
        law_key = modes[mode]["law_key"]
        if laws.get(law_key) != mode:
            fail(f"slavery.laws[{law_key!r}] 应映射到 {mode!r}")
    for key in ("banned", "none"):
        rec = slavery.get(key)
        if not isinstance(rec, dict):
            fail(f"slavery.{key} 必须是对象")
        for field in ("name", "summary", "detail"):
            if not isinstance(rec.get(field), str) or not rec[field]:
                fail(f"slavery.{key}.{field} 必须是非空字符串")
        if not isinstance(rec.get("hereditary"), bool):
            fail(f"slavery.{key}.hereditary 必须是布尔值")
    ban_law = slavery.get("ban_law")
    if not isinstance(ban_law, str) or not ban_law:
        fail("slavery.ban_law 缺失")
    if slavery["banned"].get("law_key") != ban_law:
        fail("slavery.banned.law_key 必须等于 slavery.ban_law")
    if not isinstance(slavery.get("ban_name"), str) or not slavery["ban_name"]:
        fail("slavery.ban_name 缺失")

    # --- 农奴制 ---
    serfdom = profiles.get("serfdom")
    if not isinstance(serfdom, dict):
        fail("serfdom 必须是对象")
    for key in ("law_key", "name", "status", "origin", "freed_status", "freed_from",
                "summary_active", "detail_active", "summary_inactive"):
        if not isinstance(serfdom.get(key), str) or not serfdom[key]:
            fail(f"serfdom.{key} 必须是非空字符串")
    eligible = serfdom.get("eligible_pop_types")
    if not isinstance(eligible, list) or not all(isinstance(x, str) for x in eligible):
        fail("serfdom.eligible_pop_types 必须是字符串数组")

    # --- 妇女法 ---
    women = profiles.get("women_laws")
    if not isinstance(women, dict):
        fail("women_laws 必须是对象")
    wlaws = women.get("laws")
    if not isinstance(wlaws, dict):
        fail("women_laws.laws 必须是对象")
    for key in _REQUIRED_WOMEN_LAWS:
        rec = wlaws.get(key)
        if not isinstance(rec, dict):
            fail(f"women_laws.laws.{key} 缺失")
        if rec.get("law_key") != key:
            fail(f"women_laws.laws.{key}.law_key 应为 {key!r}")
        for field in ("name", "detail", "summary"):
            if not isinstance(rec.get(field), str) or not rec[field]:
                fail(f"women_laws.laws.{key}.{field} 必须是非空字符串")
        caps = rec.get("capabilities")
        if not isinstance(caps, dict):
            fail(f"women_laws.laws.{key}.capabilities 必须是对象")
        if set(caps) != set(_REQUIRED_CAPABILITIES):
            fail(f"women_laws.laws.{key}.capabilities 的键必须恰好是十项法权")
        if any(not isinstance(caps[c], bool) for c in _REQUIRED_CAPABILITIES):
            fail(f"women_laws.laws.{key}.capabilities 的值必须全是布尔")
    if women.get("default") not in wlaws:
        fail("women_laws.default 必须指向已定义的妇女法")
    wprio = women.get("priority")
    if not isinstance(wprio, list) or set(wprio) != set(_REQUIRED_WOMEN_LAWS):
        fail("women_laws.priority 必须恰好包含五档妇女法")

    # --- 状态与能力 ---
    statuses = profiles.get("statuses")
    if not isinstance(statuses, dict):
        fail("statuses 必须是对象")
    for key in _REQUIRED_STATUSES:
        rec = statuses.get(key)
        if not isinstance(rec, dict) or not isinstance(rec.get("label"), str) or not rec["label"]:
            fail(f"statuses.{key}.label 缺失")

    caps_cfg = profiles.get("capabilities")
    if not isinstance(caps_cfg, dict):
        fail("capabilities 必须是对象")
    if tuple(caps_cfg.get("keys") or ()) != _REQUIRED_CAPABILITIES:
        fail("capabilities.keys 必须按既定顺序列出十项法权")
    if not isinstance(caps_cfg.get("labels"), dict):
        fail("capabilities.labels 必须是对象")
    if not isinstance(caps_cfg.get("female_gender_values"), list):
        fail("capabilities.female_gender_values 必须是字符串数组")
    baseline_maps = [("male_baseline", caps_cfg.get("male_baseline"))]
    status_baselines = caps_cfg.get("status_baselines")
    if not isinstance(status_baselines, dict):
        fail("capabilities.status_baselines 必须是对象")
    for status in _REQUIRED_STATUSES:
        baseline_maps.append((f"status_baselines.{status}", status_baselines.get(status)))
    for label, matrix in baseline_maps:
        if not isinstance(matrix, dict) or set(matrix) != set(_REQUIRED_CAPABILITIES):
            fail(f"capabilities.{label} 必须恰好包含十项法权")
        if any(not isinstance(matrix[c], bool) for c in _REQUIRED_CAPABILITIES):
            fail(f"capabilities.{label} 的值必须全是布尔")
    ignored = caps_cfg.get("women_matrix_ignored_statuses")
    if not isinstance(ignored, list):
        fail("capabilities.women_matrix_ignored_statuses 必须是数组")

    # --- 监护规则 ---
    guardian = profiles.get("guardian_rules")
    if not isinstance(guardian, dict):
        fail("guardian_rules 必须是对象")
    for key in ("enslaved", "male"):
        if not isinstance(guardian.get(key), str) or not guardian[key]:
            fail(f"guardian_rules.{key} 缺失")
    for key in ("female_autonomous_women_laws", "female_dependent_women_laws"):
        val = guardian.get(key)
        if not isinstance(val, list) or any(not isinstance(x, str) for x in val):
            fail(f"guardian_rules.{key} 必须是字符串数组")
    dep = guardian.get("female_dependent")
    if not isinstance(dep, dict):
        fail("guardian_rules.female_dependent 必须是对象")
    for key in ("married", "widowed_with_children", "default"):
        if not isinstance(dep.get(key), str) or not dep[key]:
            fail(f"guardian_rules.female_dependent.{key} 缺失")

    # --- 转换与身份规则 ---
    transitions = profiles.get("transitions")
    if not isinstance(transitions, dict):
        fail("transitions 必须是对象")
    if set(transitions.get("kinds") or ()) != set(_REQUIRED_TRANSITION_KINDS):
        fail("transitions.kinds 必须覆盖五类转换")
    labels = transitions.get("labels")
    if not isinstance(labels, dict):
        fail("transitions.labels 必须是对象")
    for key in _REQUIRED_TRANSITION_LABELS:
        if not isinstance(labels.get(key), str) or not labels[key]:
            fail(f"transitions.labels.{key} 缺失")
    freed_from = transitions.get("freed_from")
    if not isinstance(freed_from, dict) or not all(
        isinstance(freed_from.get(k), str) and freed_from[k] for k in ("banned", "repealed")
    ):
        fail("transitions.freed_from 必须给出 banned 与 repealed 的取值")
    if not isinstance(transitions.get("freed_origin"), str) or not transitions["freed_origin"]:
        fail("transitions.freed_origin 缺失")

    identity_rules = profiles.get("identity_rules")
    if not isinstance(identity_rules, dict):
        fail("identity_rules 必须是对象")
    for key in ("slave_pop_type", "serf_pop_type"):
        if not isinstance(identity_rules.get(key), str) or not identity_rules[key]:
            fail(f"identity_rules.{key} 缺失")
    origins = identity_rules.get("origins")
    if not isinstance(origins, dict) or any(
        not isinstance(origins.get(k), str) or not origins[k]
        for k in ("free", "debtor_household", "hereditary", "debt_bond", "serf", "freed")
    ):
        fail("identity_rules.origins 必须给出六类来源")


@lru_cache(maxsize=None)
def _load_profiles_cached(path_str: str) -> dict:
    with open(path_str, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    _validate_profiles(data, path_str)
    return data


def load_profiles(path=None) -> dict:
    """读取并缓存法权档案。

    ``path`` 缺省为模块同目录下的 ``data/legal_status_profiles.json``；给定路径时
    按该路径解析（相对路径以当前工作目录为基准），并按绝对路径分别缓存。
    返回缓存对象，调用方应视为只读；需要修改时请先 ``copy.deepcopy``。
    """

    target = _PROFILE_PATH if path is None else Path(os.path.expanduser(os.fspath(path)))
    path_str = os.path.abspath(os.fspath(target))
    return _load_profiles_cached(path_str)


def clear_profiles_cache() -> None:
    """清空档案缓存（测试或热更新档案时使用）。"""

    _load_profiles_cached.cache_clear()


def _profiles() -> dict:
    return load_profiles()


# ---------------------------------------------------------------------------
# 小型规范化工具（全部为内部函数，容忍 None / 单字符串 / 脏输入）
# ---------------------------------------------------------------------------


def _law_set(active_laws) -> set[str]:
    """把任意 laws 容器规范成去空白字符串集合；单个字符串视为一条法。"""

    if active_laws is None:
        return set()
    if isinstance(active_laws, str):
        text = active_laws.strip()
        return {text} if text else set()
    try:
        iterator = iter(active_laws)
    except TypeError:
        return set()
    out: set[str] = set()
    for item in iterator:
        if isinstance(item, str):
            text = item.strip()
            if text:
                out.add(text)
    return out


def _norm_pop_type(pop_type: Any) -> str:
    if not isinstance(pop_type, str):
        return ""
    text = pop_type.strip().lower()
    return _POP_ALIASES.get(text, text)


def _norm_status(status: Any) -> str:
    if status is None:
        return "free"
    if not isinstance(status, str):
        status = str(status)
    text = status.strip().lower()
    if not text:
        return "free"
    return _STATUS_ALIASES.get(text, text)


def _norm_mode(value: Any, cfg: dict | None = None) -> str | None:
    """规范蓄奴模式；接受模式键或法键，未知/空返回 None。"""

    cfg = cfg or _profiles()
    if not isinstance(value, str):
        return None
    text = value.strip().lower()
    if not text:
        return None
    modes = cfg["slavery"]["modes"]
    if text in modes:
        return text
    for mode, rec in modes.items():
        if rec.get("law_key") == text:
            return mode
    return None


def _match_women_key(value: Any, cfg: dict | None = None) -> str | None:
    """把妇女法键或中文名解析为键；未知返回 None（由调用方决定回退）。"""

    cfg = cfg or _profiles()
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    wcfg = cfg["women_laws"]
    if text in wcfg["laws"]:
        return text
    for key, rec in wcfg["laws"].items():
        if rec.get("name") == text:
            return key
    return None


def _as_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("1", "true", "yes", "y", "on", "是"):
            return True
        if text in ("0", "false", "no", "n", "off", "否", ""):
            return False
    return bool(value)


def _optional_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return int(text)
        except ValueError:
            return None
    return None


def _child_count(children: Any) -> int:
    """宽容地把 children 参数转为非负整数（也接受名单/元组）。"""

    if children is None or isinstance(children, bool):
        return int(children or 0)
    if isinstance(children, (int, float)):
        return max(0, int(children))
    if isinstance(children, (list, tuple, set, frozenset, dict)):
        return len(children)
    try:
        return max(0, int(str(children).strip()))
    except (TypeError, ValueError):
        return 0


def _is_female(gender: Any, cfg: dict | None = None) -> bool:
    cfg = cfg or _profiles()
    if not isinstance(gender, str):
        return False
    aliases = {str(v).strip().lower() for v in cfg["capabilities"]["female_gender_values"]}
    return gender.strip().lower() in aliases


def _hereditary_modes(cfg: dict | None = None) -> list[str]:
    cfg = cfg or _profiles()
    modes = cfg["slavery"]["modes"]
    return [m for m in cfg["slavery"]["priority"] if bool(modes[m]["hereditary"])]


def _mode_name(mode: str | None, cfg: dict | None = None) -> str:
    cfg = cfg or _profiles()
    if not mode:
        return ""
    rec = cfg["slavery"]["modes"].get(mode)
    return rec["name"] if rec else str(mode)


def _year_text(year: Any) -> str:
    if year is None:
        return "本年"
    text = str(year).strip()
    if not text:
        return "本年"
    return text if text.endswith("年") else f"{text}年"


def _year_prefix(year: Any) -> str:
    """法律变动行开头：有年份写「1862年法改：」，无年份写「本年法改：」。"""

    return f"{_year_text(year)}法改：" if year is not None else "本年法改："


# ---------------------------------------------------------------------------
# 蓄奴制度
# ---------------------------------------------------------------------------


def _mode_from_set(laws: set[str], cfg: dict | None = None) -> str | None:
    """从法键集合推导现行主要蓄奴模式；禁止蓄奴在册时返回 None。"""

    cfg = cfg or _profiles()
    scfg = cfg["slavery"]
    if scfg["ban_law"] in laws:
        return None
    for mode in scfg["priority"]:
        if scfg["modes"][mode]["law_key"] in laws:
            return mode
    return None


def active_slavery_modes(active_laws) -> list[str]:
    """返回现行有效的蓄奴模式，按 legacy > trade > colonial > debt 排序。

    禁止蓄奴法在册时返回空列表（禁止蓄奴压倒其余蓄奴法）；无蓄奴法同样返回空。
    """

    cfg = _profiles()
    laws = _law_set(active_laws)
    if cfg["slavery"]["ban_law"] in laws:
        return []
    modes = cfg["slavery"]["modes"]
    return [m for m in cfg["slavery"]["priority"] if modes[m]["law_key"] in laws]


def slavery_mode(active_laws) -> str | None:
    """现行主要蓄奴模式；禁止蓄奴在册或无蓄奴法时为 None。"""

    modes = active_slavery_modes(active_laws)
    return modes[0] if modes else None


def slavery_info(mode=None) -> dict:
    """返回某一蓄奴模式（或禁止蓄奴/无蓄奴法）的档案副本。

    参数可传模式键（legacy/trade/colonial/debt）、对应法键或中文名；None 返回
    「无蓄奴法」档案。``mode="banned"``（或 “prohibited”/禁止蓄奴法键）返回禁止
    蓄奴档案。未知参数回退到「无蓄奴法」档案，便于调用方安全取 name/summary。
    """

    cfg = _profiles()
    scfg = cfg["slavery"]
    if mode is None:
        return copy.deepcopy(scfg["none"])
    if isinstance(mode, str):
        text = mode.strip()
        lowered = text.lower()
        if lowered in scfg["modes"]:
            return copy.deepcopy(scfg["modes"][lowered])
        for key, rec in scfg["modes"].items():
            if text == rec.get("law_key") or text == rec.get("name"):
                return copy.deepcopy(rec)
        banned_names = {"banned", "prohibited", "ban", scfg["ban_law"].lower(), scfg["ban_name"]}
        if lowered in banned_names or text == scfg["ban_name"]:
            return copy.deepcopy(scfg["banned"])
        if lowered in {"none", "no_slavery", "no_slavery_law", "无蓄奴法"}:
            return copy.deepcopy(scfg["none"])
    return copy.deepcopy(scfg["none"])


def slavery_summary(active_laws) -> str:
    """现行蓄奴制度的一句话事实摘要（中文，供 facts / prompt 直接注入）。"""

    cfg = _profiles()
    scfg = cfg["slavery"]
    laws = _law_set(active_laws)
    if scfg["ban_law"] in laws:
        return scfg["banned"]["summary"]
    mode = _mode_from_set(laws, cfg)
    if mode:
        return scfg["modes"][mode]["summary"]
    return scfg["none"]["summary"]


# ---------------------------------------------------------------------------
# 妇女法
# ---------------------------------------------------------------------------


def women_law_key(active_laws) -> str:
    """返回现行妇女法键；无有效妇女法时回退到默认的法定监护。

    若 active_laws 同时含多档（数据脏或过渡年），取权限最高的一档：
    suffrage > workplace > own_property > fields > no_rights。
    """

    cfg = _profiles()
    wcfg = cfg["women_laws"]
    laws = _law_set(active_laws)
    for key in wcfg["priority"]:
        rec = wcfg["laws"][key]
        if key in laws or rec.get("name") in laws:
            return key
    return wcfg["default"]


def women_profile(women_law) -> dict:
    """返回妇女法档案副本（含 name/summary/detail/capabilities）。

    接受妇女法键或中文名；None/未知一律回退到默认的法定监护档案。
    """

    cfg = _profiles()
    wcfg = cfg["women_laws"]
    key = _match_women_key(women_law, cfg)
    if key is None and women_law is not None and not isinstance(women_law, str):
        # 容错：调用方误传 laws 容器时，按 women_law_key 取最高档。
        try:
            key = women_law_key(women_law)
        except Exception:  # pragma: no cover - 纯防御
            key = None
    if key is None:
        key = wcfg["default"]
    return copy.deepcopy(wcfg["laws"][key])


# ---------------------------------------------------------------------------
# 初始身份与能力
# ---------------------------------------------------------------------------


def _blank_identity() -> dict:
    return {
        "legal_status": "free",
        "enslaved_mode": None,
        "ever_enslaved": False,
        "freed_year": None,
        "freed_from": "",
        "household_debt_bonded": False,
        "household_debt_released_year": None,
        "parent_enslaved_mode": None,
        "legal_origin": "freeborn",
        "serf_freed_year": None,
    }


def initial_identity(active_laws, women_law=None, *, gender=None, pop_type="", is_newborn=True) -> dict:
    """按出生年（或初始年）法况构造个人法权身份。

    规则：
      * pop_type == "slaves" 且为新生儿：
          - 主模式为债务奴隶制：子女为自由民，ever_enslaved=False，
            household_debt_bonded=True，parent_enslaved_mode="debt"，
            legal_origin="debtor_household"；不入奴籍。
          - 主模式为 legacy/trade/colonial：世袭奴隶，ever_enslaved=True，
            legal_origin="hereditary"。
          - 禁止蓄奴或无蓄奴法：自由民。
      * pop_type == "slaves" 且非新生儿：
          - debt：在册债奴（household_debt_bonded=True，parent=None，
            legal_origin="debt_bond"）；
          - legacy/trade/colonial：世袭奴隶（parent=None）；
          - 禁止蓄奴或无蓄奴法：自由民。
      * pop_type == "peasants" 且 law_serfdom 有效：农奴（ever_enslaved=False）。
      * 其余：自由民（legal_origin="freeborn"）。

    ``gender`` 与 ``women_law`` 为与其他 API 对齐而保留，不改变身份字段；妇女法
    只在 ``capabilities_for`` / ``guardian_kind`` 中参与计算。
    """

    del gender, women_law  # 与签名对齐；初始法权身份本身不随性别变化
    cfg = _profiles()
    scfg = cfg["slavery"]
    serf_cfg = cfg["serfdom"]
    origins = cfg["identity_rules"]["origins"]
    laws = _law_set(active_laws)
    mode = _mode_from_set(laws, cfg)
    hereditary = _hereditary_modes(cfg)
    pop = _norm_pop_type(pop_type)
    newborn = bool(is_newborn)

    ident = _blank_identity()

    if pop == cfg["identity_rules"]["slave_pop_type"]:
        if newborn:
            if mode == "debt":
                ident.update({
                    "legal_status": "free",
                    "enslaved_mode": None,
                    "ever_enslaved": False,
                    "legal_origin": origins["debtor_household"],
                    "household_debt_bonded": True,
                    "parent_enslaved_mode": "debt",
                })
            elif mode in hereditary:
                ident.update({
                    "legal_status": "enslaved",
                    "enslaved_mode": mode,
                    "ever_enslaved": True,
                    "legal_origin": origins["hereditary"],
                    "household_debt_bonded": False,
                    "parent_enslaved_mode": mode,
                })
            else:
                ident.update({
                    "legal_status": "free",
                    "legal_origin": origins["free"],
                    "household_debt_bonded": False,
                })
        else:
            if mode == "debt":
                ident.update({
                    "legal_status": "enslaved",
                    "enslaved_mode": "debt",
                    "ever_enslaved": True,
                    "legal_origin": origins["debt_bond"],
                    "household_debt_bonded": True,
                    "parent_enslaved_mode": None,
                })
            elif mode in hereditary:
                ident.update({
                    "legal_status": "enslaved",
                    "enslaved_mode": mode,
                    "ever_enslaved": True,
                    "legal_origin": origins["hereditary"],
                    "household_debt_bonded": False,
                    "parent_enslaved_mode": None,
                })
            else:
                ident.update({
                    "legal_status": "free",
                    "legal_origin": origins["free"],
                })
    elif pop == cfg["identity_rules"]["serf_pop_type"] and serf_cfg["law_key"] in laws:
        ident.update({
            "legal_status": serf_cfg["status"],
            "enslaved_mode": None,
            "ever_enslaved": False,
            "legal_origin": serf_cfg["origin"],
            "household_debt_bonded": False,
        })
    else:
        ident.update({
            "legal_status": "free",
            "ever_enslaved": False,
            "legal_origin": origins["free"],
            "household_debt_bonded": False,
        })

    return ident


def _identity_status(identity: Any) -> str:
    if isinstance(identity, Mapping):
        return _norm_status(identity.get("legal_status"))
    if isinstance(identity, str):
        return _norm_status(identity)
    return "free"


def capabilities_for(identity, women_law, *, gender, marital_status="unmarried", children=0) -> dict:
    """返回十项法权能力的扁平字典（键见 CAPABILITY_KEYS，值全是布尔）。

    监护人类别不放在能力字典里，请调用 ``guardian_kind(...)`` 单独获取。

    计算：
      * 男性（及非女性值）：以身份基线为准——free/freed 全真；serf 保留
        财产、契约、理财、下田与家内田作；enslaved 仅保留后两项。
      * 女性：在身份基线之上再与现行妇女法矩阵逐项取交集；被奴役者不读妇女法
        （仅保留身份基线中的下田与家内田作）。因此 female serf + no_rights
        会失去财产/契约/理财；female freed 与 female free 同矩阵。
      * 未知妇女法按默认的法定监护（no_rights）处理；未知身份按自由民基线处理，
        女性仍受妇女法矩阵约束。

    ``marital_status`` 与 ``children`` 不改变十项能力（只影响 guardian_kind）。
    """

    del marital_status, children  # 能力只由身份、性别、妇女法决定
    cfg = _profiles()
    cap_cfg = cfg["capabilities"]
    keys = cap_cfg["keys"]
    status = _identity_status(identity)
    baseline = cap_cfg["status_baselines"].get(status) or cap_cfg["male_baseline"]
    ignored = set(cap_cfg.get("women_matrix_ignored_statuses") or ())
    apply_women = _is_female(gender, cfg) and status not in ignored
    wcaps = women_profile(women_law)["capabilities"] if apply_women else None

    out: dict[str, bool] = {}
    for key in keys:
        value = bool(baseline.get(key, False))
        if wcaps is not None:
            value = value and bool(wcaps.get(key, False))
        out[key] = value
    return out


def guardian_kind(identity, women_law, *, gender, marital_status="unmarried", children=0) -> str:
    """返回监护人类别（与十项法权能力分开）。

    规则：
      * 在册奴隶 -> "owner"，不论性别、婚姻与妇女法；
      * 女性且妇女法为法定监护/女性耕作 -> 已婚 "husband"；丧偶且有子女
        "adult_son"；其余（未婚、丧偶无子女或未知婚姻）"father"；
      * 女性且妇女法为有产妇女/女性工作/妇女选举权 -> "self"；
      * 男性 -> "self"（农奴身份不改变男性监护字段）。
    """

    cfg = _profiles()
    gr = cfg["guardian_rules"]
    status = _identity_status(identity)
    if status == "enslaved":
        return gr["enslaved"]

    if _is_female(gender, cfg):
        key = _match_women_key(women_law, cfg)
        if key is None and women_law is not None and not isinstance(women_law, str):
            try:
                key = women_law_key(women_law)
            except Exception:  # pragma: no cover - 纯防御
                key = None
        key = key or cfg["women_laws"]["default"]
        if key in set(gr.get("female_autonomous_women_laws") or ()):
            return gr["male"]  # 约定为 "self"
        # 其余（含法定监护、女性耕作与未知回退）按受限监护规则
        dependent = gr["female_dependent"]
        marital = marital_status.strip().lower() if isinstance(marital_status, str) else ""
        if marital == "married":
            return dependent["married"]
        if marital == "widowed" and _child_count(children) > 0:
            return dependent["widowed_with_children"]
        return dependent["default"]

    return gr["male"]


# ---------------------------------------------------------------------------
# 身份转换
# ---------------------------------------------------------------------------


def _normalize_identity(identity: Any) -> dict:
    """把传入 identity 规范为字段齐全的新 dict（绝不改原对象）。

    - 缺失字段按状态补齐；显式值尽量保留（年份转 int，布尔转 bool）。
    - 非 enslaved 状态下清空 enslaved_mode（获释/农奴/自由民不再有在册模式）。
    - ``household_debt_released_year`` 仅在输入已有该键时保留（见文件头说明）。
    """

    cfg = _profiles()
    origins = cfg["identity_rules"]["origins"]
    src: dict = {}
    if isinstance(identity, Mapping):
        src = copy.deepcopy(dict(identity))
    elif isinstance(identity, str):
        src = {"legal_status": identity}
    out: dict = src

    for key, default in _IDENTITY_DEFAULTS.items():
        if key not in out:
            out[key] = copy.deepcopy(default)

    status = _norm_status(out.get("legal_status"))
    out["legal_status"] = status

    raw_mode = _norm_mode(out.get("enslaved_mode"), cfg)
    mode = raw_mode if status == "enslaved" else None
    out["enslaved_mode"] = mode

    # bond 标志：缺失时按身份补齐；显式值保留给后续分支判断/释放。
    bonded_present = "household_debt_bonded" in out and out.get("household_debt_bonded") is not None
    if bonded_present:
        bonded = _as_bool(out.get("household_debt_bonded"))
    else:
        bonded = status == "enslaved" and mode == "debt"
    out["household_debt_bonded"] = bonded

    # ever_enslaved：在册奴隶与获释者必为 True；农奴必为 False。
    ever_present = "ever_enslaved" in out and out.get("ever_enslaved") is not None
    ever = _as_bool(out.get("ever_enslaved")) if ever_present else status in ("enslaved", "freed")
    if status in ("enslaved", "freed"):
        ever = True
    elif status == "serf":
        ever = False
    out["ever_enslaved"] = ever

    out["freed_year"] = _optional_int(out.get("freed_year"))
    freed_from = out.get("freed_from")
    out["freed_from"] = "" if freed_from is None else str(freed_from)
    out["serf_freed_year"] = _optional_int(out.get("serf_freed_year"))
    out["parent_enslaved_mode"] = _norm_mode(out.get("parent_enslaved_mode"), cfg)
    if "household_debt_released_year" in out:
        out["household_debt_released_year"] = _optional_int(out.get("household_debt_released_year"))

    origin = out.get("legal_origin")
    if not isinstance(origin, str) or not origin.strip():
        if status == "serf":
            origin = cfg["serfdom"]["origin"]
        elif status == "freed":
            origin = cfg["transitions"]["freed_origin"]
        elif status == "enslaved":
            origin = origins["debt_bond"] if mode == "debt" else origins["hereditary"]
        elif bonded:
            origin = origins["debtor_household"]
        else:
            origin = origins["free"]
        out["legal_origin"] = origin

    return out


def _transition(
    kind: str,
    *,
    year: Any,
    prev_status: str,
    new_status: str,
    prev_mode: str | None,
    new_mode: str | None,
    prev_law_mode: str | None,
    new_law_mode: str | None,
    banned: bool,
    label_key: str,
    extra_fmt: dict | None = None,
) -> dict:
    """构造转换记录：固定键 + 从 JSON 模板渲染的中文 label。"""

    cfg = _profiles()
    tcfg = cfg["transitions"]
    labels = tcfg["labels"]
    when = _year_text(year)
    fmt = {
        "when": when,
        "prev_name": _mode_name(prev_mode, cfg) or tcfg.get("freed_fallback_name", "蓄奴制"),
        "new_name": _mode_name(new_mode, cfg) or "",
        "prev_mode": prev_mode or "",
        "new_mode": new_mode or "",
    }
    if extra_fmt:
        fmt.update({k: ("" if v is None else v) for k, v in extra_fmt.items()})
    template = labels.get(label_key)
    if not isinstance(template, str):
        template = labels["emancipated_repealed"]
    try:
        label = template.format(**fmt)
    except (KeyError, IndexError, ValueError):
        label = f"{when}：{_mode_name(prev_mode, cfg) or '原身份'}结束，身份转为 {new_status}。"
    return {
        "kind": kind,
        "year": year,
        "prev_status": prev_status,
        "new_status": new_status,
        "prev_mode": prev_mode,
        "new_mode": new_mode,
        "prev_law_mode": prev_law_mode,
        "new_law_mode": new_law_mode,
        "banned": bool(banned),
        "label": label,
    }


def _do_emancipate(
    out: dict,
    *,
    cfg: dict,
    year: Any,
    old_mode: str | None,
    prev_law_mode: str | None,
    new_law_mode: str | None,
    cur_banned: bool,
):
    """把当前在册奴隶转为 freed，并返回 emancipated 转换。"""

    tcfg = cfg["transitions"]
    freed_from = tcfg["freed_from"]["banned"] if cur_banned else tcfg["freed_from"]["repealed"]
    out.update({
        "legal_status": "freed",
        "enslaved_mode": None,
        "ever_enslaved": True,
        "freed_year": year,
        "freed_from": freed_from,
        "household_debt_bonded": False,
        "legal_origin": tcfg["freed_origin"],
    })

    if cur_banned:
        label_key = "emancipated_banned_debt" if old_mode == "debt" else "emancipated_banned"
    elif new_law_mode == "debt":
        label_key = "emancipated_replaced_by_debt"
    else:
        label_key = "emancipated_repealed_debt" if old_mode == "debt" else "emancipated_repealed"

    # label 中用到旧制名称；new_law_mode 若为 debt，不应作为“新身份模式”传入。
    label_extra = None
    if label_key == "emancipated_replaced_by_debt":
        label_extra = {"prev_name": _mode_name(old_mode, cfg) or tcfg.get("freed_fallback_name", "蓄奴制")}
    tr = _transition(
        "emancipated",
        year=year,
        prev_status="enslaved",
        new_status="freed",
        prev_mode=old_mode,
        new_mode=None,
        prev_law_mode=prev_law_mode,
        new_law_mode=new_law_mode,
        banned=cur_banned,
        label_key=label_key,
        extra_fmt=label_extra,
    )
    tr["freed_from"] = freed_from
    tr["freed_year"] = year
    return tr


def _still_free_after_debt_release(
    out: dict,
    *,
    cfg: dict,
    year: Any,
    cur_law_mode: str | None,
    prev_law_mode: str | None,
    cur_banned: bool,
):
    """解除债户关系（自由民子女仍为自由民），返回释放转换。"""

    out.update({
        "legal_status": "free",
        "enslaved_mode": None,
        "ever_enslaved": False,
        "household_debt_bonded": False,
        "household_debt_released_year": year,
    })
    if cur_banned:
        label_key = "debt_household_released_banned"
    elif cur_law_mode is None:
        label_key = "debt_household_released_repealed"
    else:
        label_key = "debt_household_released_other"

    extra = None
    if label_key == "debt_household_released_other":
        extra = {"new_name": _mode_name(cur_law_mode, cfg)}

    tr = _transition(
        "debt_household_released",
        year=year,
        prev_status="free",
        new_status="free",
        prev_mode="debt",
        new_mode=None,
        prev_law_mode=prev_law_mode,
        new_law_mode=cur_law_mode,
        banned=cur_banned,
        label_key=label_key,
        extra_fmt=extra,
    )
    tr["household_debt_released_year"] = year
    return tr


def advance_identity(identity, prev_laws, cur_laws, *, year, gender, pop_type, age):
    """按年初法况（prev_laws -> cur_laws）推进个人法权身份。

    返回 ``(new_identity, transition_or_None)``；new_identity 是全新 dict，绝不修改
    传入的 identity。转换记录的固定键：kind / year / prev_status / new_status /
    prev_mode / new_mode / prev_law_mode / new_law_mode / banned / label；另按类型
    附带 freed_from、freed_year、serf_freed_year、household_debt_released_year。

    kind 取值与含义：
      * ``emancipated``：在册奴隶因禁止蓄奴、废法或改行债务奴隶制而获释，
        new_status="freed"；freed_from 为 "law_slavery_banned" 或 "law_repealed"。
      * ``debt_household_released``：原本自由的债户子女在债务奴隶制废止/被取代时
        解除 household_debt_bonded，仍为 free、ever_enslaved=False。
      * ``serf_emancipated``：农奴制废止，serf -> free，记 serf_freed_year。
      * ``enserfed``：农奴制有效、无现行蓄奴模式、pop_type=peasants 的未曾获释
        自由民转为 serf。
      * ``mode_changed``：世袭奴隶在世袭蓄奴模式间切换（legacy/trade/colonial），
        身份仍为 enslaved，仅 enslaved_mode 更新。

    prev_mode/new_mode 描述“人物自身的蓄奴模式”：在册奴隶取 enslaved_mode；
    债户子女解除关系时 prev_mode="debt"（户债模式）、new_mode=None；农奴与转
    自由民的记录为 None。prev_law_mode/new_law_mode 另记当年法况的主要模式。
    """

    del gender, age  # 当前政策无性别/年龄分支；保留参数以稳定接口
    cfg = _profiles()
    scfg = cfg["slavery"]
    serf_cfg = cfg["serfdom"]
    tcfg = cfg["transitions"]
    origins = cfg["identity_rules"]["origins"]

    out = _normalize_identity(identity)
    prev_set = _law_set(prev_laws)
    cur_set = _law_set(cur_laws)
    prev_law_mode = _mode_from_set(prev_set, cfg)
    cur_law_mode = _mode_from_set(cur_set, cfg)
    cur_banned = scfg["ban_law"] in cur_set
    cur_serfdom = serf_cfg["law_key"] in cur_set
    pop = _norm_pop_type(pop_type)
    hereditary = set(_hereditary_modes(cfg))
    prev_status = out["legal_status"]

    def prev_meta(fallback: str | None = None) -> str | None:
        # prev_laws 已给时用它推导；未给时用人物自身原模式兜底。
        if prev_laws is not None:
            return prev_law_mode
        return fallback

    # ---- 在册奴隶：按原模式处理世袭延续/改法/获释 ----
    if prev_status == "enslaved":
        out["ever_enslaved"] = True
        mode = out["enslaved_mode"]
        if mode is None:
            mode = prev_law_mode or cur_law_mode
            if mode is not None:
                out["enslaved_mode"] = mode

        if mode in hereditary:
            out["household_debt_bonded"] = False
            if cur_law_mode in hereditary:
                if cur_law_mode != mode:
                    out["enslaved_mode"] = cur_law_mode
                    tr = _transition(
                        "mode_changed",
                        year=year,
                        prev_status="enslaved",
                        new_status="enslaved",
                        prev_mode=mode,
                        new_mode=cur_law_mode,
                        prev_law_mode=prev_meta(mode),
                        new_law_mode=cur_law_mode,
                        banned=cur_banned,
                        label_key="mode_changed",
                    )
                    return out, tr
                return out, None
            if cur_law_mode == "debt":
                tr = _do_emancipate(
                    out,
                    cfg=cfg,
                    year=year,
                    old_mode=mode,
                    prev_law_mode=prev_meta(mode),
                    new_law_mode=cur_law_mode,
                    cur_banned=cur_banned,
                )
                return out, tr
            # cur_law_mode is None: 禁止蓄奴或旧法废止
            tr = _do_emancipate(
                out,
                cfg=cfg,
                year=year,
                old_mode=mode,
                prev_law_mode=prev_meta(mode),
                new_law_mode=cur_law_mode,
                cur_banned=cur_banned,
            )
            return out, tr

        if mode == "debt":
            out["household_debt_bonded"] = True
            if cur_law_mode == "debt":
                return out, None
            tr = _do_emancipate(
                out,
                cfg=cfg,
                year=year,
                old_mode="debt",
                prev_law_mode=prev_meta("debt"),
                new_law_mode=cur_law_mode,
                cur_banned=cur_banned,
            )
            return out, tr

        # 未知/缺失模式（防御性兜底）：当前仍无蓄奴模式则按获释处理；
        # 若现行法能给出明确模式，则沿用之，避免把人无故放成自由民。
        if cur_law_mode is None:
            tr = _do_emancipate(
                out,
                cfg=cfg,
                year=year,
                old_mode=None,
                prev_law_mode=prev_meta(None),
                new_law_mode=None,
                cur_banned=cur_banned,
            )
            return out, tr
        out["enslaved_mode"] = cur_law_mode
        return out, None

    # ---- 自由民：债户子女解除或农奴制入籍 ----
    if prev_status == "free":
        # 1) 债户子女：原本自由、ever_enslaved=False，家中挂有债户关系。
        if out["household_debt_bonded"]:
            if cur_law_mode == "debt" and not cur_banned:
                # 债务奴隶制仍行：子女保持自由，仅户债关系延续。
                out["ever_enslaved"] = False
                out["enslaved_mode"] = None
                out["legal_status"] = "free"
                return out, None
            tr = _still_free_after_debt_release(
                out,
                cfg=cfg,
                year=year,
                cur_law_mode=cur_law_mode,
                prev_law_mode=prev_meta("debt") or "debt",
                cur_banned=cur_banned,
            )
            return out, tr

        # 2) 农奴制入籍：未曾为奴/未曾获释、无现行蓄奴模式、pop_type=peasants。
        already_freed = bool(out["ever_enslaved"] or out.get("serf_freed_year") is not None
                             or out.get("freed_from"))
        eligible = pop in {_norm_pop_type(x) for x in serf_cfg["eligible_pop_types"]}
        if (not already_freed) and cur_serfdom and cur_law_mode is None and eligible:
            out.update({
                "legal_status": serf_cfg["status"],
                "enslaved_mode": None,
                "ever_enslaved": False,
                "freed_year": None,
                "freed_from": "",
                "household_debt_bonded": False,
                "legal_origin": origins["serf"],
                "serf_freed_year": None,
            })
            tr = _transition(
                "enserfed",
                year=year,
                prev_status="free",
                new_status=serf_cfg["status"],
                prev_mode=None,
                new_mode=None,
                prev_law_mode=prev_meta(None),
                new_law_mode=cur_law_mode,
                banned=cur_banned,
                label_key="enserfed",
            )
            return out, tr
        return out, None

    # ---- 农奴：法在则留（即使 pop_type 变为 clerks），法废则自由 ----
    if prev_status == "serf":
        out["enslaved_mode"] = None
        if cur_serfdom:
            out["ever_enslaved"] = False
            out["legal_status"] = serf_cfg["status"]
            return out, None
        out.update({
            "legal_status": serf_cfg["freed_status"],
            "enslaved_mode": None,
            "ever_enslaved": False,
            "freed_year": None,
            "freed_from": serf_cfg["freed_from"],
            "household_debt_bonded": False,
            "serf_freed_year": year,
        })
        tr = _transition(
            "serf_emancipated",
            year=year,
            prev_status="serf",
            new_status=serf_cfg["freed_status"],
            prev_mode=None,
            new_mode=None,
            prev_law_mode=prev_meta(None),
            new_law_mode=cur_law_mode,
            banned=cur_banned,
            label_key="serf_emancipated",
        )
        tr["freed_from"] = serf_cfg["freed_from"]
        tr["serf_freed_year"] = year
        return out, tr

    # ---- 获释者：永不再被奴役/再入农奴籍；保留空转换 ----
    if prev_status == "freed":
        out["enslaved_mode"] = None
        out["ever_enslaved"] = True
        out["household_debt_bonded"] = False
        return out, None

    # 未知状态：保持原样，不臆造转换。
    return out, None


# ---------------------------------------------------------------------------
# 事实行（供 facts / prompt 注入）
# ---------------------------------------------------------------------------


def _change_parts(added: set[str], removed: set[str], cfg: dict) -> list[str]:
    """把蓄奴法增减集合转成简短中文变更描述（按法组优先级排序）。"""

    scfg = cfg["slavery"]
    items: list[tuple[str, str]] = []
    ordered_laws = [scfg["ban_law"]] + [scfg["modes"][m]["law_key"] for m in scfg["priority"]]
    for law in ordered_laws:
        if law in added:
            name = scfg["ban_name"] if law == scfg["ban_law"] else _mode_name(
                scfg["laws"].get(law), cfg)
            items.append((law, f"颁行{name}"))
        elif law in removed:
            name = scfg["ban_name"] if law == scfg["ban_law"] else _mode_name(
                scfg["laws"].get(law), cfg)
            items.append((law, f"{name}废止"))
    return [text for _, text in items]


def _slavery_context_line(cur_set: set[str], prev_set: set[str], year: Any, cfg: dict) -> str:
    scfg = cfg["slavery"]
    modes = scfg["modes"]
    ban = scfg["ban_law"]
    cur_banned = ban in cur_set
    prev_banned = ban in prev_set
    cur_mode = _mode_from_set(cur_set, cfg)
    prev_mode = _mode_from_set(prev_set, cfg)
    hereditary = set(_hereditary_modes(cfg))
    prefix = _year_prefix(year)

    cur_rec = scfg["banned"] if cur_banned else (modes[cur_mode] if cur_mode else scfg["none"])
    cur_detail = cur_rec.get("detail") or cur_rec["summary"]
    cur_summary = cur_rec["summary"]
    debt_detail = modes["debt"]["detail"]

    all_laws = {ban} | {rec["law_key"] for rec in modes.values()}
    added = (cur_set - prev_set) & all_laws
    removed = (prev_set - cur_set) & all_laws
    regime_changed = (cur_mode != prev_mode) or (cur_banned != prev_banned)

    if not regime_changed:
        if not added and not removed:
            return "- " + cur_summary
        parts = "，".join(_change_parts(added, removed, cfg))
        return f"- {prefix}{parts}；{cur_summary}"

    # 现行禁止蓄奴
    if cur_banned:
        if prev_mode == "debt":
            return (
                f"- {prefix}蓄奴法由债务奴隶制改为禁止蓄奴，现行法律为《禁止蓄奴》；{debt_detail}"
                "在册债奴自本年转为自由民（freed）。"
            )
        if prev_mode:
            return (
                f"- {prefix}蓄奴法由{modes[prev_mode]['name']}改为禁止蓄奴，"
                "现行法律为《禁止蓄奴》；"
                "在册奴隶自本年获释，身份转为自由民（freed）。"
            )
        return f"- {prefix}颁行禁止蓄奴；{cur_summary}"

    # 现行无蓄奴法（禁止蓄奴已废止，或蓄奴法被直接废除）
    if cur_mode is None:
        if prev_banned:
            return f"- {prefix}禁止蓄奴废止；{cur_summary}"
        if prev_mode == "debt":
            return (
                f"- {prefix}债务奴隶制废止；{debt_detail}"
                f"原在册债奴自本年转为自由民（freed）；{cur_summary}"
            )
        if prev_mode:
            return (
                f"- {prefix}{modes[prev_mode]['name']}废止；"
                f"在册奴隶自本年获释，身份转为自由民（freed）；{cur_summary}"
            )
        return "- " + cur_summary

    # 现行有蓄奴模式
    cur_name = modes[cur_mode]["name"]
    if prev_banned:
        return f"- {prefix}禁止蓄奴废止，现行蓄奴法为{cur_name}：{cur_detail}"

    if prev_mode is None:
        return f"- {prefix}颁行{cur_name}；{cur_summary}"

    if prev_mode == "debt" and cur_mode == "debt":
        # 仅次要法变化、主模式不变，已在上面返回；此处不会到达。
        return "- " + cur_summary

    if prev_mode == cur_mode:
        parts = "，".join(_change_parts(added, removed, cfg))
        return f"- {prefix}{parts}；{cur_summary}"

    # 旧制债务奴隶制 -> 新世袭制：原债户子女仍自由，户债关系解除。
    if prev_mode == "debt" and cur_mode in hereditary:
        return (
            f"- {prefix}蓄奴法由债务奴隶制改为{cur_name}；"
            "债务奴隶制不世袭，原债户子女仍为自由民、债户关系解除；"
            f"现行蓄奴法为{cur_name}：{cur_detail}"
        )

    # 旧世袭制 -> 债务奴隶制：原在册奴隶获释；新制只及债务人本人。
    if prev_mode in hereditary and cur_mode == "debt":
        return (
            f"- {prefix}蓄奴法由{modes[prev_mode]['name']}改为债务奴隶制；"
            "原在册奴隶身份转为自由民（freed）；"
            f"现行蓄奴法为债务奴隶制：{debt_detail}"
        )

    # 世袭制之间切换：身份延续，子女仍世袭。
    if prev_mode in hereditary and cur_mode in hereditary:
        return f"- {prefix}蓄奴法由{modes[prev_mode]['name']}改为{cur_name}；{cur_summary}"

    return f"- {prefix}蓄奴法由{modes[prev_mode]['name']}改为{cur_name}；{cur_summary}"


def _serfdom_context_line(cur_set: set[str], prev_set: set[str], year: Any, cfg: dict) -> str:
    s = cfg["serfdom"]
    law = s["law_key"]
    prev_active = law in prev_set
    cur_active = law in cur_set
    prefix = _year_prefix(year)
    if cur_active and not prev_active:
        return f"- {prefix}{s['name']}颁行；{s['summary_active']}"
    if prev_active and not cur_active:
        return (
            f"- {prefix}{s['name']}废止，原农奴转为自由民（{s['freed_status']}）；"
            f"{s['summary_inactive']}"
        )
    return "- " + (s["summary_active"] if cur_active else s["summary_inactive"])


def _women_context_line(cur_key: str, prev_key: str, year: Any, cfg: dict) -> str:
    wcfg = cfg["women_laws"]
    cur = wcfg["laws"][cur_key]
    prev = wcfg["laws"][prev_key]
    if cur_key != prev_key:
        prefix = _year_prefix(year)
        return f"- {prefix}妇女法由「{prev['name']}」改为「{cur['name']}」；{cur['detail']}"
    return "- " + cur["summary"]


def legal_context_lines(
    active_laws,
    women_law=None,
    prev_laws=None,
    enacted=None,
    repealed=None,
    *,
    year=None,
) -> list[str]:
    """返回 1–3 条可直接注入 facts / prompt 的中文事实行（每条以 "- " 开头）。

    顺序固定为：蓄奴制度 / 农奴制 / 妇女法。每行控制在约 160 个汉字内。

    法律变动写法：
      * 给了 ``prev_laws``：对比 prev_laws 与 active_laws（禁止蓄奴压倒蓄奴模式）。
      * 未给 prev_laws：用 ``enacted`` / ``repealed`` 反推出上一年法况后同样对比；
        两者都没给则只述现行制度，不写「法改」。
      * 妇女法还可从 active_laws 内的妇女法键比较；若法条列表不含妇女法（由
        ``women_law`` 单独传入），则沿用传入值，并把显式 enacted/repealed 中的
        妇女法键视为变动证据，避免每年误报法改。
      * ``year`` 给出时写「1862年法改：」，否则写「本年法改：」。

    文本只陈述法律事实，不给模型下指令；债务奴隶制行会写明「不世袭、子女出生
    即为自由民」，禁止蓄奴行使用法名「禁止蓄奴」。
    """

    cfg = _profiles()
    cur_set = _law_set(active_laws)
    prev_set = _law_set(prev_laws) if prev_laws is not None else None
    enacted_set = _law_set(enacted)
    repealed_set = _law_set(repealed)
    if prev_set is None:
        # 没给上一年法况时，以当前法况减去本年颁行、加回本年废止来推断。
        prev_set = (cur_set - enacted_set) | repealed_set

    wcfg = cfg["women_laws"]
    women_all = set(wcfg["laws"])
    cur_has_women = bool(cur_set & women_all)
    explicit_women = bool((enacted_set | repealed_set) & women_all)
    passed_women = _match_women_key(women_law, cfg) if isinstance(women_law, str) else None
    if passed_women is not None:
        cur_women = passed_women
    elif cur_has_women:
        cur_women = women_law_key(cur_set)
    else:
        cur_women = wcfg["default"]

    if prev_laws is not None:
        if prev_set & women_all:
            prev_women = women_law_key(prev_set)
        elif explicit_women or cur_has_women:
            prev_women = women_law_key(prev_set)
        else:
            # 妇女法在 active_laws 之外单独维护，且没有显式变动证据：视为未变。
            prev_women = cur_women
    else:
        if explicit_women:
            prev_women = women_law_key(prev_set)
        else:
            prev_women = cur_women

    return [
        _slavery_context_line(cur_set, prev_set, year, cfg),
        _serfdom_context_line(cur_set, prev_set, year, cfg),
        _women_context_line(cur_women, prev_women, year, cfg),
    ]


def slavery_role_label(active_laws, *, incorporation=1.0) -> str:
    """报刊与采访用的纯中文奴隶法权称谓（零英文代码词）。"""
    mode = slavery_mode(active_laws)
    if mode == "debt":
        return "在册债奴"
    if mode == "colonial":
        if isinstance(incorporation, (int, float)) and incorporation < 1:
            return "殖民地在册奴隶"
        return "在册奴隶"
    if mode in ("legacy", "trade"):
        return "在册奴隶"
    return "奴隶"


def slavery_pop_note(
    pop_type,
    active_laws,
    *,
    incorporation=1.0,
    pms_zh=None,
) -> str | None:
    """面向报刊/采访单个人物样本的纯中文法权身份说明（非奴隶返回 None）。"""
    if _norm_pop_type(pop_type) != "slaves":
        return None
    mode = slavery_mode(active_laws)
    if mode == "debt":
        base = (
            "身份口径：在册债奴（现行债务奴隶制——本国赤贫或破产抵债者以身抵债、"
            "服无薪苦役，口粮与居所由债主按例支给；债务奴隶制不世袭，其子女出生即为自由民，不入奴籍）"
        )
    elif mode == "legacy":
        base = (
            "身份口径：在册奴隶（现行遗留奴隶制——存量蓄奴州奴籍世代相袭、禁新买卖；"
            "在册奴隶无现金工钱，口粮与居所由主家按例支给）"
        )
    elif mode == "trade":
        base = (
            "身份口径：在册奴隶（现行奴隶贸易——准许跨国购奴转运补充劳力，奴籍世代相袭；"
            "在册奴隶无现金工钱，口粮与居所由主家按例支给）"
        )
    elif mode == "colonial":
        if isinstance(incorporation, (int, float)) and incorporation < 1:
            base = (
                "身份口径：殖民地在册奴隶（现行殖民地奴隶制——仅海外未并入殖民地保留蓄奴且奴籍世代相袭；"
                "无现金工钱，口粮与居所由主家按例支给，凡踏入本土即脱奴籍）"
            )
        else:
            base = (
                "身份口径：在册奴隶（现行殖民地奴隶制——本土已并入州行自由雇佣，"
                "蓄奴仅限海外未并入殖民地）"
            )
    else:
        return None
    if pms_zh and any("农奴制" in str(p) for p in pms_zh):
        base += "；工作场所生产方式「农奴制」与蓄奴法身份分属两套口径"
    return base


def slavery_budget_note(pop_type, active_laws) -> str | None:
    """受访家庭为在册奴隶/债奴时，对账面零现金收支的纯中文注记。"""
    if _norm_pop_type(pop_type) != "slaves":
        return None
    mode = slavery_mode(active_laws)
    if mode == "debt":
        return "（在册债奴不领现金工钱，口粮与居所由债主按例以实物支给，故账面现金收支为零）"
    if mode in ("legacy", "trade", "colonial"):
        return "（在册奴隶不领现金工钱，口粮与居所由主家按例以实物支给，故账面现金收支为零）"
    return None


def slavery_crime_sentence(active_laws) -> str | None:
    """刑事案件涉在册奴隶/债奴时，按蓄奴法类型分化的纯中文判决口径。"""
    mode = slavery_mode(active_laws)
    if mode == "debt":
        return "犯罪嫌疑人系在册债奴，涉讼后由债主具保、官府依现行律例审断处置。"
    if mode in ("legacy", "trade", "colonial"):
        return "犯罪嫌疑人身为在册奴隶，依现行蓄奴法惯例不受常规审判，交由主人或官府体罚处置。"
    return None


def slavery_article_facts(
    active_laws,
    *,
    prev_laws=None,
    enacted=None,
    repealed=None,
    year=None,
    only_changes=False,
    include_unchanged_note=False,
) -> list[str]:
    """面向报纸与杂志正文的纯中文蓄奴/农奴法权事实行（零英文代码词）。

    无蓄奴法、无农奴制且本年无相关法改时返回空列表（对现代自由体制零噪音）。
    """
    cfg = _profiles()
    scfg = cfg["slavery"]
    modes = scfg["modes"]
    ban = scfg["ban_law"]
    serf_key = cfg["serfdom"]["law_key"]

    cur_set = _law_set(active_laws)
    enacted_set = _law_set(enacted)
    repealed_set = _law_set(repealed)
    if prev_laws is not None:
        prev_set = _law_set(prev_laws)
    else:
        prev_set = (cur_set - enacted_set) | repealed_set

    cur_banned = ban in cur_set
    prev_banned = ban in prev_set
    cur_mode = _mode_from_set(cur_set, cfg)
    prev_mode = _mode_from_set(prev_set, cfg)
    cur_serf = serf_key in cur_set
    prev_serf = serf_key in prev_set

    slavery_changed = (cur_mode != prev_mode) or (cur_banned != prev_banned)
    serf_changed = cur_serf != prev_serf

    if not cur_mode and not cur_serf and not slavery_changed and not serf_changed:
        return []

    prefix = _year_prefix(year)
    lines: list[str] = []

    if slavery_changed:
        if cur_banned:
            if prev_mode == "debt":
                lines.append(
                    f"- {prefix}颁行《禁止蓄奴》并废止债务奴隶制：原在册债奴解除债役、归为自由民，"
                    "全境劳作改以自由雇佣或自耕行之。"
                )
            elif prev_mode:
                lines.append(
                    f"- {prefix}颁行《禁止蓄奴》并废止{modes[prev_mode]['name']}：原在册奴隶获释归为自由民，"
                    "全境劳作改以自由雇佣或自耕行之。"
                )
            else:
                lines.append(
                    f"- {prefix}颁行《禁止蓄奴》：全境蓄奴与人口买卖明文废绝，一切劳作以自由雇佣或自耕行之。"
                )
        elif cur_mode is not None:
            cur_name = modes[cur_mode]["name"]
            if prev_mode == "debt":
                lines.append(
                    f"- {prefix}蓄奴法由债务奴隶制改为{cur_name}；原债务奴隶制不世袭，"
                    f"现行{cur_name}依新法施行。"
                )
            elif prev_mode:
                lines.append(f"- {prefix}蓄奴法由{modes[prev_mode]['name']}改为{cur_name}。")
            else:
                lines.append(f"- {prefix}颁行{cur_name}。")
        elif prev_mode is not None:
            if prev_mode == "debt":
                lines.append(f"- {prefix}债务奴隶制废止，原在册债奴解除债役、归为自由民。")
            else:
                lines.append(f"- {prefix}{modes[prev_mode]['name']}废止，原在册奴隶获释归为自由民。")

    if serf_changed:
        if prev_serf and not cur_serf:
            if cur_mode is not None:
                cur_name = modes[cur_mode]["name"]
                role = slavery_role_label(cur_set)
                lines.append(
                    f"- {prefix}废止农奴制后，原农奴解除庄园人身依附；"
                    f"蓄奴法组仍行{cur_name}（两套制度分属土地法与蓄奴法，{role}身份未变）。"
                )
            else:
                lines.append(f"- {prefix}农奴制废止，原农奴解除庄园田土依附、转为自由民。")
        elif cur_serf and not prev_serf:
            lines.append(f"- {prefix}土地法组颁行农奴制，在册农户人身依附庄园田土、服无偿劳役。")

    if only_changes:
        return lines

    _MODE_ARTICLE_LINES = {
        "debt": (
            "现行蓄奴法为债务奴隶制：本国赤贫或破产抵债者被债主收为债奴，服无薪苦役，"
            "口粮与居所由债主按例支给；债务奴隶制不世袭，子女出生即为自由民，仅随户记有债户关系"
        ),
        "legacy": (
            "现行蓄奴法为遗留奴隶制：既有蓄奴州奴籍世代相袭、禁新买卖；"
            "在册奴隶无现金工钱，口粮与居所由主家按例支给"
        ),
        "trade": (
            "现行蓄奴法为奴隶贸易：准许跨国购入并转运奴隶补充劳力，奴籍世代相袭；"
            "在册奴隶无现金工钱，口粮与居所由主家按例支给"
        ),
        "colonial": (
            "现行蓄奴法为殖民地奴隶制：本土已并入州行自由雇佣，"
            "唯海外未并入殖民地保留蓄奴且奴籍世代相袭，凡踏入本土即脱奴籍"
        ),
    }
    if cur_mode in _MODE_ARTICLE_LINES:
        tail = "（本年蓄奴法未变动）。" if (include_unchanged_note and not slavery_changed) else "。"
        lines.append("- " + _MODE_ARTICLE_LINES[cur_mode] + tail)
    if cur_serf and not serf_changed:
        lines.append("- 现行土地法组行农奴制：在册农户人身依附庄园田土、服无偿劳役，与蓄奴法组分属两套制度。")

    return lines


def status_label(status) -> str:
    """法权身份的显示名：free=自由民、freed=获释自由民、enslaved=奴隶、serf=农奴；未知回退「未知身份」。"""

    cfg = _profiles()
    if status is None or (isinstance(status, str) and not status.strip()):
        return cfg.get("unknown_status_label", "未知身份")
    key = _norm_status(status)
    rec = cfg["statuses"].get(key)
    if isinstance(rec, dict) and rec.get("label"):
        return rec["label"]
    return cfg.get("unknown_status_label", "未知身份")


# 常用元数据常量（从档案派生，供调用方遍历/校验；不改变档案缓存）。
CAPABILITY_KEYS = tuple(load_profiles()["capabilities"]["keys"])
STATUS_KEYS = tuple(load_profiles()["statuses"].keys())
SLAVERY_MODES = tuple(load_profiles()["slavery"]["priority"])
WOMEN_LAW_KEYS = tuple(load_profiles()["women_laws"]["priority"])
