#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""国家格言系统 (national_motto.py)
===================================
基于 Victoria 3 存档国别、政体、权力分配、现行法律、国教与文化圈，确定性推导
固定三词的国家格言（报头仪典分隔符为 `` · ``，正文叙述分隔符为 ``、``）。

架构分为两层：
  1. Layer 1 历史国别×政体预设表（``data/national_mottos.json`` 的 ``presets``），
     附带政体法、权力分配法、必含/排除法律、宗教、极权色彩、无蓄奴等条件守卫；
  2. Layer 2 动态三槽位组合引擎：
     - 槽位 1（政本权源）：治理法 + 权力分配法 + 政教法；
     - 槽位 2（法度与治理经济）：言论/内务/警务/军事/经济/贸易/土地/劳工/安全/福利/教育/医疗/妇女法；
     - 槽位 3（共同体与愿景）：公民权/蓄奴/移民/殖民/贸易法，执政利益集团仅作 ``<=0.5`` 平局决胜；
     - 14 语义簇互斥去重 + 反矛盾硬过滤 + 文化圈语域映射 + 全文化圈保底三词。

全部对外 API 均为纯函数，不修改输入字典，兼容 ``raw_<年>.json`` 与 ``snapshot_<年>.json``。
"""

from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import legal_status as _legal_status
import style as _style

__all__ = [
    "DEFAULT_SEP",
    "PROSE_SEP",
    "load_mottos_config",
    "clear_mottos_cache",
    "resolve_motto",
    "format_motto",
    "compare_mottos",
    "motto_change_note",
]

DEFAULT_SEP = " · "
PROSE_SEP = "、"

_CONFIG_PATH = Path(__file__).resolve().parent / "data" / "national_mottos.json"

_GOVT_LAW_SET = frozenset(_style.GOVT_LAWS)
_DOP_LAW_SET = frozenset(_style.DOP_LAWS)
_SPEECH_LAW_SET = frozenset({
    "law_outlawed_dissent",
    "law_censorship",
    "law_right_of_assembly",
    "law_protected_speech",
    "law_free_speech",
})
_CHURCH_LAW_SET = frozenset({
    "law_state_religion",
    "law_caesaropapism",
    "law_people_of_the_book",
    "law_freedom_of_conscience",
    "law_total_separation",
    "law_state_atheism",
})
_MODERN_SINIC_GOVT_LAWS = frozenset({
    "law_council_republic",
    "law_presidential_republic",
    "law_parliamentary_republic",
    "law_corporate_state",
})
_MODERN_SINIC_DOP_LAWS = frozenset({
    "law_single_party_state",
    "law_universal_suffrage",
    "law_labour_suffrage",
    "law_anarchy",
})

_FRATERNITY_BANNED_WORDS = frozenset({"博爱", "大同", "兼容", "包容", "四海", "友爱", "宽容"})
_IG_TIEBREAKER_CAP = 0.5


# ---------------------------------------------------------------------------
# 配置加载与缓存
# ---------------------------------------------------------------------------


@lru_cache(maxsize=None)
def _load_config_cached(path_str: str) -> dict:
    with open(path_str, "r", encoding="utf-8") as fh:
        cfg = json.load(fh)
    if not isinstance(cfg, dict) or not isinstance(cfg.get("concepts"), dict):
        raise ValueError(f"国家格言配置无效（{path_str}）")
    return cfg


def load_mottos_config(path: str | os.PathLike[str] | None = None) -> dict:
    """读取并缓存 ``data/national_mottos.json``。"""
    target = _CONFIG_PATH if path is None else Path(os.path.expanduser(os.fspath(path)))
    return _load_config_cached(os.path.abspath(os.fspath(target)))


def clear_mottos_cache() -> None:
    """清空配置缓存（测试或热更新时使用）。"""
    _load_config_cached.cache_clear()


# ---------------------------------------------------------------------------
# 输入规范化（兼容 raw_<年>.json 与 snapshot_<年>.json）
# ---------------------------------------------------------------------------


def _extract_govt_key(data: dict) -> str:
    gk = str(data.get("govt_key") or "").strip()
    if gk:
        return gk.lower()
    g = str(data.get("govt") or "").strip()
    if g.lower().startswith("gov_"):
        return g.lower()
    return ""


def _extract_primary_cultures(data: dict) -> list[str]:
    prim = data.get("primary_cultures")
    if isinstance(prim, list) and prim:
        return [str(c).strip() for c in prim if c]
    cultures = data.get("cultures")
    if isinstance(cultures, list) and cultures:
        out = []
        for item in cultures:
            if isinstance(item, dict) and item.get("name"):
                out.append(str(item["name"]).strip())
            elif isinstance(item, str) and item.strip():
                out.append(item.strip())
        if out:
            return out
    return []


def _extract_laws(data: dict) -> tuple[set[str], str, str, str, str]:
    laws: set[str] = set()
    raw_active = data.get("active_laws")
    if isinstance(raw_active, (list, tuple, set, frozenset)):
        for x in raw_active:
            if isinstance(x, str) and x.strip():
                laws.add(x.strip())

    govt_law = str(data.get("govt_law") or "").strip()
    dop_law = str(data.get("dop_law") or "").strip()
    speech_law = str(data.get("free_speech_law") or "").strip()
    women_law = str(data.get("women_law") or "").strip()

    for extra in (govt_law, dop_law, speech_law, women_law):
        if extra:
            laws.add(extra)

    if not govt_law:
        for lw in sorted(laws):
            if lw in _GOVT_LAW_SET:
                govt_law = lw
                break
    if not dop_law:
        for lw in sorted(laws):
            if lw in _DOP_LAW_SET:
                dop_law = lw
                break
    if not speech_law:
        for lw in sorted(laws):
            if lw in _SPEECH_LAW_SET:
                speech_law = lw
                break

    church_law = ""
    for lw in sorted(laws):
        if lw in _CHURCH_LAW_SET:
            church_law = lw
            break

    return laws, govt_law, dop_law, speech_law, church_law


def _resolve_flavor(norm_data: dict, govt_law: str, dop_law: str, laws: set[str]) -> str:
    flv = _style.totalitarian_flavor(norm_data)
    if flv in ("communist", "corporatist"):
        return flv
    if govt_law == "law_council_republic" or dop_law == "law_anarchy":
        return "communist"
    if (
        govt_law == "law_corporate_state"
        or dop_law == "law_organic_regulation"
        or "law_corporatized_unions" in laws
    ):
        return "corporatist"
    for am in norm_data.get("active_amendments") or []:
        if isinstance(am, dict):
            am_type = str(am.get("type") or "").lower()
            if "socialist" in am_type or "communist" in am_type:
                return "communist"
            if "fascist" in am_type or "corporat" in am_type:
                return "corporatist"
    return flv or "generic"


def _normalize_input(data: Any) -> dict:
    if not isinstance(data, dict):
        data = {}
    tag = str(data.get("player_tag") or data.get("tag") or "").strip().upper()
    govt_key = _extract_govt_key(data)
    religion = str(data.get("religion") or data.get("state_religion") or "").strip().lower()
    primary_cultures = _extract_primary_cultures(data)
    laws, govt_law, dop_law, speech_law, church_law = _extract_laws(data)

    style_view = {
        "player_tag": tag,
        "tag": tag,
        "govt_key": govt_key,
        "religion": religion,
        "primary_cultures": primary_cultures,
        "pop_cultures": data.get("pop_cultures") or [],
        "active_amendments": data.get("active_amendments") or [],
    }
    sphere = _style.style_sphere_from_data(style_view)
    flavor = _resolve_flavor(style_view, govt_law, dop_law, laws)
    slavery = _legal_status.slavery_mode(laws)

    # 提取执政利益集团（按 clout 降序，用于槽位 3 <=0.5 平局决胜）
    ruling_igs: list[tuple[float, str]] = []
    for ig in data.get("interest_groups") or []:
        if not isinstance(ig, dict) or not ig.get("in_government"):
            continue
        ig_key = str(
            ig.get("definition") or ig.get("key") or ig.get("type") or ig.get("name") or ""
        ).strip()
        if not ig_key:
            continue
        raw_clout = ig.get("clout_pct")
        if raw_clout is None:
            raw_clout = ig.get("clout")
        try:
            clout = float(raw_clout) if raw_clout is not None else 0.0
        except (TypeError, ValueError):
            clout = 0.0
        ruling_igs.append((clout, ig_key))
    ruling_igs.sort(key=lambda pair: (-pair[0], pair[1]))

    sinic_modern = (
        sphere == _style.SPHERE_SINIC
        and (govt_law in _MODERN_SINIC_GOVT_LAWS or dop_law in _MODERN_SINIC_DOP_LAWS)
    )

    return {
        "tag": tag,
        "govt_key": govt_key,
        "govt_law": govt_law,
        "dop_law": dop_law,
        "speech_law": speech_law,
        "church_law": church_law,
        "laws": laws,
        "religion": religion,
        "sphere": sphere,
        "register": "sinic_modern" if sinic_modern else sphere,
        "flavor": flavor,
        "slavery_mode": slavery,
        "ruling_igs": [k for _, k in ruling_igs],
    }


# ---------------------------------------------------------------------------
# Layer 1: 历史国别×政体预设匹配
# ---------------------------------------------------------------------------


def _preset_matches(preset: dict, ctx: dict) -> bool:
    tags = [str(t).upper() for t in (preset.get("tags") or [])]
    if ctx["tag"] not in tags:
        return False

    govt_laws = preset.get("govt_laws")
    if govt_laws and ctx["govt_law"] not in govt_laws:
        return False

    exclude_govt = preset.get("exclude_govt_laws")
    if exclude_govt and ctx["govt_law"] in exclude_govt:
        return False

    dop_laws = preset.get("dop_laws")
    if dop_laws and ctx["dop_law"] not in dop_laws:
        return False

    exclude_dop = preset.get("exclude_dop_laws")
    if exclude_dop and ctx["dop_law"] in exclude_dop:
        return False

    req_laws = preset.get("require_laws")
    if req_laws and not set(req_laws).issubset(ctx["laws"]):
        return False

    excl_laws = preset.get("exclude_laws")
    if excl_laws and (set(excl_laws) & ctx["laws"]):
        return False

    religions = preset.get("religions")
    if religions and ctx["religion"] not in [str(r).lower() for r in religions]:
        return False

    flavors = preset.get("flavor")
    if flavors and ctx["flavor"] not in flavors:
        return False

    if preset.get("require_no_slavery") and ctx["slavery_mode"] is not None:
        return False

    return True


def _match_preset(ctx: dict, cfg: dict) -> dict | None:
    if not ctx["tag"]:
        return None
    for preset in cfg.get("presets") or []:
        if _preset_matches(preset, ctx):
            words = tuple(str(w).strip() for w in (preset.get("words") or []) if str(w).strip())
            if len(words) == 3:
                return {
                    "id": str(preset.get("id") or ""),
                    "words": words,
                }
    return None


# ---------------------------------------------------------------------------
# Layer 2: 动态三槽位组合引擎
# ---------------------------------------------------------------------------


def _banned_constraints(ctx: dict) -> tuple[set[str], set[str]]:
    """根据现行法律返回 (禁用语义簇集合, 禁用词集合)。"""
    laws = ctx["laws"]
    banned_clusters: set[str] = set()
    banned_words: set[str] = set()

    if "law_state_atheism" in laws or ctx["religion"] == "atheist":
        banned_clusters.add("faith")

    if (
        "law_outlawed_dissent" in laws
        or ctx["speech_law"] == "law_outlawed_dissent"
        or ctx["slavery_mode"] is not None
    ):
        banned_clusters.add("liberty")

    if "law_ethnostate" in laws or "law_national_supremacy" in laws:
        banned_clusters.add("fraternity")
        banned_words.update(_FRATERNITY_BANNED_WORDS)

    if (
        ctx["govt_law"] in (
            "law_council_republic",
            "law_presidential_republic",
            "law_parliamentary_republic",
            "law_corporate_state",
        )
        or "law_council_republic" in laws
        or ctx["dop_law"] == "law_anarchy"
        or "law_anarchy" in laws
    ):
        banned_clusters.add("monarchy")

    return banned_clusters, banned_words


def _concept_word(concept_id: str, register: str, sphere: str, concepts: dict) -> tuple[str, str]:
    rec = concepts[concept_id]
    cluster = str(rec["cluster"])
    words_map = rec["words"]
    word = words_map.get(register) or words_map.get(sphere) or words_map.get("other") or ""
    return str(word).strip(), cluster


def _add_scores(target: dict[str, float], delta: dict[str, float] | None) -> None:
    if not delta:
        return
    for cid, val in delta.items():
        target[cid] = target.get(cid, 0.0) + float(val)


def _pick_from_scores(
    scores: dict[str, float],
    concept_order: dict[str, int],
    concepts: dict,
    register: str,
    sphere: str,
    used_clusters: set[str],
    used_words: set[str],
    banned_clusters: set[str],
    banned_words: set[str],
) -> tuple[str, str] | None:
    ranked = sorted(
        ((sc, cid) for cid, sc in scores.items() if sc > 0 and cid in concepts),
        key=lambda item: (-round(item[0], 6), concept_order.get(item[1], 9999), item[1]),
    )
    for _, cid in ranked:
        word, cluster = _concept_word(cid, register, sphere, concepts)
        if not word:
            continue
        if cluster in banned_clusters or cluster in used_clusters:
            continue
        if word in banned_words or word in used_words:
            continue
        return word, cluster
    return None


def _pick_fallback(
    cfg: dict,
    concepts: dict,
    register: str,
    sphere: str,
    used_clusters: set[str],
    used_words: set[str],
    banned_clusters: set[str],
    banned_words: set[str],
) -> tuple[str, str]:
    fallbacks_map = cfg.get("fallbacks") or {}
    pool = fallbacks_map.get(register) or fallbacks_map.get(sphere) or fallbacks_map.get("other") or []
    for cid in pool:
        if cid not in concepts:
            continue
        word, cluster = _concept_word(cid, register, sphere, concepts)
        if not word:
            continue
        if cluster in banned_clusters or cluster in used_clusters:
            continue
        if word in banned_words or word in used_words:
            continue
        return word, cluster
    # 极端兜底：遍历全概念表寻找任一不冲突项
    for cid in concepts:
        word, cluster = _concept_word(cid, register, sphere, concepts)
        if not word:
            continue
        if cluster in banned_clusters or cluster in used_clusters:
            continue
        if word in banned_words or word in used_words:
            continue
        return word, cluster
    raise RuntimeError("无法在国家格言词库中凑满三个不冲突的词")


def _resolve_dynamic(ctx: dict, cfg: dict) -> tuple[str, str, str]:
    concepts = cfg["concepts"]
    concept_order = {cid: idx for idx, cid in enumerate(concepts.keys())}
    register = ctx["register"]
    sphere = ctx["sphere"]
    laws = ctx["laws"]
    banned_clusters, banned_words = _banned_constraints(ctx)

    # --- 槽位 1：政本权源 ---
    s1_scores: dict[str, float] = {}
    _add_scores(s1_scores, (cfg.get("slot1_govt_scores") or {}).get(ctx["govt_law"]))
    _add_scores(s1_scores, (cfg.get("slot1_dop_scores") or {}).get(ctx["dop_law"]))
    _add_scores(s1_scores, (cfg.get("slot1_church_scores") or {}).get(ctx["church_law"]))

    # --- 槽位 2：法度与治理经济 ---
    s2_scores: dict[str, float] = {}
    s2_table = cfg.get("slot2_law_scores") or {}
    for lw in sorted(laws):
        _add_scores(s2_scores, s2_table.get(lw))

    # --- 槽位 3：共同体与愿景（执政利益集团仅作 <=0.5 平局决胜）---
    s3_scores: dict[str, float] = {}
    s3_table = cfg.get("slot3_law_scores") or {}
    for lw in sorted(laws):
        _add_scores(s3_scores, s3_table.get(lw))

    ig_table = cfg.get("slot3_ig_tiebreakers") or {}
    ig_bonus: dict[str, float] = {}
    for rank, ig_key in enumerate(ctx["ruling_igs"]):
        scale = 1.0 if rank == 0 else 0.5
        for cid, val in (ig_table.get(ig_key) or {}).items():
            ig_bonus[cid] = min(_IG_TIEBREAKER_CAP, ig_bonus.get(cid, 0.0) + float(val) * scale)
    for cid, bonus in ig_bonus.items():
        if bonus > 0:
            s3_scores[cid] = s3_scores.get(cid, 0.0) + min(_IG_TIEBREAKER_CAP, bonus)

    used_clusters: set[str] = set()
    used_words: set[str] = set()
    chosen: list[str] = []

    for slot_scores in (s1_scores, s2_scores, s3_scores):
        picked = _pick_from_scores(
            slot_scores,
            concept_order,
            concepts,
            register,
            sphere,
            used_clusters,
            used_words,
            banned_clusters,
            banned_words,
        )
        if picked is None:
            picked = _pick_fallback(
                cfg,
                concepts,
                register,
                sphere,
                used_clusters,
                used_words,
                banned_clusters,
                banned_words,
            )
        word, cluster = picked
        chosen.append(word)
        used_words.add(word)
        used_clusters.add(cluster)

    return chosen[0], chosen[1], chosen[2]


# ---------------------------------------------------------------------------
# 对外纯函数 API
# ---------------------------------------------------------------------------


def format_motto(words: Any, sep: str = DEFAULT_SEP) -> str:
    """将三词序列拼接为展示文本（报头默认 `` · ``，正文可用 ``、``）。"""
    if isinstance(words, str):
        parts = [p.strip() for p in words.replace("、", "·").split("·") if p.strip()]
        return sep.join(parts)
    if not words:
        return ""
    parts = [str(w).strip() for w in words if str(w).strip()]
    return sep.join(parts)


def resolve_motto(data: Any) -> dict:
    """解析给定年份快照/原始数据的国家格言。

    返回::
      {
          "words": (w1, w2, w3),
          "text": "w1 · w2 · w3",
          "prose": "w1、w2、w3",
          "source": "preset" | "dynamic",
          "preset_id": str | None,
      }
    """
    cfg = load_mottos_config()
    ctx = _normalize_input(data)
    sep = str(cfg.get("separator") or DEFAULT_SEP)
    prose_sep = str(cfg.get("prose_separator") or PROSE_SEP)

    preset = _match_preset(ctx, cfg)
    if preset is not None:
        words = preset["words"]
        return {
            "words": words,
            "text": format_motto(words, sep=sep),
            "prose": format_motto(words, sep=prose_sep),
            "source": "preset",
            "preset_id": preset["id"],
        }

    words = _resolve_dynamic(ctx, cfg)
    return {
        "words": words,
        "text": format_motto(words, sep=sep),
        "prose": format_motto(words, sep=prose_sep),
        "source": "dynamic",
        "preset_id": None,
    }


def _coerce_motto_text(val: Any) -> str:
    if not val:
        return ""
    if isinstance(val, str):
        return format_motto(val, sep=DEFAULT_SEP)
    if isinstance(val, dict):
        if val.get("text"):
            return format_motto(str(val["text"]), sep=DEFAULT_SEP)
        if val.get("words"):
            return format_motto(val["words"], sep=DEFAULT_SEP)
        return ""
    if isinstance(val, (list, tuple)):
        return format_motto(val, sep=DEFAULT_SEP)
    return ""


def compare_mottos(prev_motto: Any, curr_motto: Any) -> str:
    """直接比对新旧两项格言；有变动返回 ``由「旧格言」改为「新格言」``，否则返回空串。"""
    prev_text = _coerce_motto_text(prev_motto)
    curr_text = _coerce_motto_text(curr_motto)
    if not prev_text or not curr_text or prev_text == curr_text:
        return ""
    return f"由「{prev_text}」改为「{curr_text}」"


def _pick_prev_history_record(data: Any, history: Any) -> Any:
    if not history:
        return None
    if isinstance(history, (dict, str)):
        return history
    if not isinstance(history, (list, tuple)):
        return None

    cur_year = None
    if isinstance(data, dict) and data.get("year") is not None:
        try:
            cur_year = int(data["year"])
        except (TypeError, ValueError):
            cur_year = None

    dated: list[tuple[int, int, Any]] = []
    undated: list[Any] = []
    for idx, item in enumerate(history):
        if isinstance(item, dict) and item.get("year") is not None:
            try:
                yr = int(item["year"])
            except (TypeError, ValueError):
                undated.append(item)
                continue
            if cur_year is None or yr < cur_year:
                dated.append((yr, idx, item))
        elif item:
            undated.append(item)

    if dated:
        dated.sort(key=lambda t: (t[0], t[1]))
        return dated[-1][2]
    if undated:
        return undated[-1]
    return None


def _motto_text_from_record(rec: Any) -> str:
    if not rec:
        return ""
    if isinstance(rec, str):
        return _coerce_motto_text(rec)
    if isinstance(rec, dict):
        stored = rec.get("national_motto") or rec.get("motto")
        if stored:
            txt = _coerce_motto_text(stored)
            if txt:
                return txt
        # 仅当记录包含国家状态键时才现场推导
        if any(
            rec.get(k)
            for k in ("active_laws", "govt_law", "dop_law", "tag", "player_tag", "govt_key", "govt")
        ):
            return resolve_motto(rec)["text"]
    return ""


def motto_change_note(data: Any, history: Any) -> str:
    """对比当年与上一年的国家格言；若有变化返回 ``由「旧格言」改为「新格言」``，否则返回空串。"""
    if not isinstance(data, dict) or not data:
        return ""
    prev_rec = _pick_prev_history_record(data, history)
    if prev_rec is None:
        return ""
    prev_text = _motto_text_from_record(prev_rec)
    curr_text = _motto_text_from_record(data)
    return compare_mottos(prev_text, curr_text)
