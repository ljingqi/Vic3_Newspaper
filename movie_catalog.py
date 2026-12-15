#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""电影剧本互动工坊元素词库、协同评算与当年 V3 史料锚点抽取模块。

本模块零网络/LLM 依赖，供以下三方共同复用：
- `htmlview.py`：把词库与每一年份的 `extract_year_studio_context` 注入阅读页；
- `movie_bible.py`：把玩家配方与勾选的当年史料编译为自定义 `StoryBible`；
- `movie_server.py`：支持前端实时蓝图预览与一键智能凑局。
"""

import json
import os
import random
import re

import journal as J

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
CATALOG_PATH = os.path.join(SCRIPT_DIR, "data", "movie_elements.json")

_CATALOG_CACHE = None


def load_catalog():
    """加载 data/movie_elements.json 并附带索引字典。"""
    global _CATALOG_CACHE
    if _CATALOG_CACHE is not None:
        return _CATALOG_CACHE
    with open(CATALOG_PATH, encoding="utf-8") as f:
        data = json.load(f)
    by_id = {e["id"]: e for e in data.get("elements", [])}
    by_cat = {}
    for c in data.get("categories", []):
        by_cat[c["key"]] = []
    for e in data.get("elements", []):
        by_cat.setdefault(e["category"], []).append(e)
    data["_by_id"] = by_id
    data["_by_cat"] = by_cat
    _CATALOG_CACHE = data
    return data


def public_catalog_payload():
    """返回可安全序列化注入前端的纯词库结构（剔除内部索引键）。"""
    cat = load_catalog()
    return {
        "version": cat.get("version", "1.0"),
        "categories": cat.get("categories", []),
        "elements": cat.get("elements", []),
        "golden_combos": cat.get("golden_combos", []),
        "clashes": cat.get("clashes", []),
        "trait_synergies": cat.get("trait_synergies", []),
    }


def _safe_dict(v):
    return v if isinstance(v, dict) else {}


def _safe_list(v):
    return v if isinstance(v, list) else []


def _clean_text(v):
    if v is None:
        return ""
    return re.sub(r"\s+", " ", str(v)).strip()


# ---------------------------------------------------------------------------
# 配方归一化
# ---------------------------------------------------------------------------

def _balance_genre_pcts(genres):
    """将 1–3 个类型的占比规整为整数且总和恒为 100。"""
    if not genres:
        return []
    cleaned = []
    for g in genres[:3]:
        if isinstance(g, str):
            cleaned.append({"id": g, "pct": 0})
        elif isinstance(g, dict) and g.get("id"):
            try:
                pct = int(round(float(g.get("pct", 0))))
            except (TypeError, ValueError):
                pct = 0
            cleaned.append({"id": str(g["id"]), "pct": max(0, pct)})
    # 去重保序
    seen = set()
    uniq = []
    for g in cleaned:
        if g["id"] not in seen:
            seen.add(g["id"])
            uniq.append(g)
    if not uniq:
        return []
    total = sum(g["pct"] for g in uniq)
    if total <= 0:
        base = 100 // len(uniq)
        for i, g in enumerate(uniq):
            g["pct"] = base + (100 - base * len(uniq) if i == 0 else 0)
        return uniq
    # 按比例归一化到 100，保证每项至少 10%
    scaled = [max(10, int(round(g["pct"] * 100.0 / total))) for g in uniq]
    diff = 100 - sum(scaled)
    scaled[0] = max(10, scaled[0] + diff)
    for g, p in zip(uniq, scaled):
        g["pct"] = p
    return uniq


def normalize_recipe(recipe, year_ctx=None):
    """校验并规整前端传入或预设的剧本配方。"""
    cat = load_catalog()
    by_id = cat["_by_id"]
    r = _safe_dict(recipe)

    def _valid_ids(val, category, limit):
        raw_list = val if isinstance(val, list) else ([val] if isinstance(val, str) and val else [])
        out = []
        for item in raw_list:
            eid = item.get("id") if isinstance(item, dict) else item
            if isinstance(eid, str) and eid in by_id and by_id[eid]["category"] == category and eid not in out:
                out.append(eid)
                if len(out) >= limit:
                    break
        return out

    raw_genres = r.get("genres")
    if not raw_genres and r.get("genre"):
        raw_genres = r.get("genre")
    valid_genres = []
    for g in (raw_genres if isinstance(raw_genres, list) else ([raw_genres] if raw_genres else [])):
        gid = g.get("id") if isinstance(g, dict) else g
        if isinstance(gid, str) and gid in by_id and by_id[gid]["category"] == "genre":
            pct = g.get("pct", 0) if isinstance(g, dict) else 0
            valid_genres.append({"id": gid, "pct": pct})
    genres = _balance_genre_pcts(valid_genres[:3])

    setting = _valid_ids(r.get("setting"), "setting", 2)
    protagonist = (_valid_ids(r.get("protagonist"), "protagonist", 1) or [""])[0]
    antagonist = (_valid_ids(r.get("antagonist"), "antagonist", 1) or [""])[0]
    supporting = _valid_ids(r.get("supporting"), "supporting", 3)
    theme = _valid_ids(r.get("theme"), "theme", 3)
    event = _valid_ids(r.get("event"), "event", 3)
    twist = _valid_ids(r.get("twist"), "twist", 2)
    macguffin = (_valid_ids(r.get("macguffin"), "macguffin", 1) or [""])[0]
    structure = (_valid_ids(r.get("structure"), "structure", 1) or ["st_classic"])[0]
    tone = _valid_ids(r.get("tone"), "tone", 2)
    finale = (_valid_ids(r.get("finale"), "finale", 1) or [""])[0]

    med_ov = str(r.get("medium_override") or "auto")
    if med_ov not in ("auto", "stage", "silent", "sound"):
        med_ov = "auto"

    anchor_state = _clean_text(r.get("anchor_state"))
    year_events = [str(x) for x in _safe_list(r.get("year_events")) if str(x).strip()][:5]
    year_figures = [str(x) for x in _safe_list(r.get("year_figures")) if str(x).strip()][:2]
    director_note = _clean_text(r.get("director_note"))[:120]

    if year_ctx:
        if not anchor_state and year_ctx.get("states"):
            anchor_state = year_ctx["states"][0]["name"]
        valid_ev = {ev["id"] for ev in _safe_list(year_ctx.get("events"))}
        year_events = [eid for eid in year_events if eid in valid_ev]
        valid_fg = {fg["id"] for fg in _safe_list(year_ctx.get("figures"))}
        year_figures = [fid for fid in year_figures if fid in valid_fg]

    return {
        "genres": genres,
        "setting": setting,
        "protagonist": protagonist,
        "antagonist": antagonist,
        "supporting": supporting,
        "theme": theme,
        "event": event,
        "twist": twist,
        "macguffin": macguffin,
        "structure": structure,
        "tone": tone,
        "finale": finale,
        "anchor_state": anchor_state,
        "year_events": year_events,
        "year_figures": year_figures,
        "medium_override": med_ov,
        "director_note": director_note,
    }


def collect_selected_ids(recipe):
    """汇总配方中全部已选通用元素 ID（去重保序）。"""
    ids = []
    for g in recipe.get("genres") or []:
        gid = g.get("id") if isinstance(g, dict) else g
        if gid and gid not in ids:
            ids.append(gid)
    for k in ("setting", "supporting", "theme", "event", "twist", "tone"):
        for eid in (recipe.get(k) or []):
            if eid and eid not in ids:
                ids.append(eid)
    for k in ("protagonist", "antagonist", "macguffin", "structure", "finale"):
        eid = recipe.get(k)
        if eid and eid not in ids:
            ids.append(eid)
    return ids


# ---------------------------------------------------------------------------
# HAC 启发式实时协同评算引擎（与前端 JS 算法口径完全一致）
# ---------------------------------------------------------------------------

def evaluate_recipe(recipe, year_ctx=None):
    """计算配方的综合潜力分(0–9.9)、艺术/商业双轴、黄金组合、冲突与审检预警。"""
    cat = load_catalog()
    by_id = cat["_by_id"]
    norm = normalize_recipe(recipe, year_ctx=year_ctx)
    sel_ids = collect_selected_ids(norm)
    sel_set = set(sel_ids)
    elems = [by_id[eid] for eid in sel_ids if eid in by_id]

    # 1. 必填检查
    missing = []
    if not norm["genres"]:
        missing.append("类型与配比")
    if not norm["setting"]:
        missing.append("舞台场景")
    if not norm["protagonist"]:
        missing.append("主角原型")
    if not norm["antagonist"]:
        missing.append("核心对手")
    if not norm["finale"]:
        missing.append("结局原型")

    # 2. 丰满度评分封顶 (类 HAC 机制)
    total_n = len(elems)
    if total_n <= 4:
        cap = 6.2
    elif total_n <= 6:
        cap = 7.4
    elif total_n <= 8:
        cap = 8.4
    elif total_n <= 10:
        cap = 9.2
    else:
        cap = 9.9

    # 3. 元素两两相性均值 (1.0 - 5.0)
    syn_pairs = set()
    for a, b in cat.get("trait_synergies", []):
        syn_pairs.add((a, b))
        syn_pairs.add((b, a))

    pair_scores = []
    strongest_pair = None
    weakest_pair = None
    for i in range(len(elems)):
        ti = set(elems[i].get("traits") or [])
        for j in range(i + 1, len(elems)):
            tj = set(elems[j].get("traits") or [])
            shared = len(ti & tj)
            syn_hit = sum(1 for x in ti for y in tj if (x, y) in syn_pairs)
            ps = min(5.0, 2.4 + shared * 0.85 + min(syn_hit, 3) * 0.4)
            pair_scores.append(ps)
            if strongest_pair is None or ps > strongest_pair[0]:
                strongest_pair = (ps, elems[i]["name"], elems[j]["name"])
            if weakest_pair is None or ps < weakest_pair[0]:
                weakest_pair = (ps, elems[i]["name"], elems[j]["name"])

    avg_synergy = round(sum(pair_scores) / len(pair_scores), 2) if pair_scores else 3.0

    # 4. 黄金化学反应 & 冲突警告
    golden_hits = []
    golden_bonus = 0.0
    for gc in cat.get("golden_combos", []):
        groups = gc.get("any_groups") or []
        if groups and all(any(gid in sel_set for gid in grp) for grp in groups):
            golden_hits.append({"id": gc["id"], "name": gc["name"], "desc": gc["desc"], "bonus": gc["bonus"]})
            golden_bonus += float(gc.get("bonus", 0.7))

    clash_hits = []
    clash_penalty = 0.0
    for cl in cat.get("clashes", []):
        if any(x in sel_set for x in cl.get("a", [])) and any(y in sel_set for y in cl.get("b", [])):
            clash_hits.append({"id": cl["id"], "name": cl["name"], "desc": cl["desc"], "penalty": cl["penalty"]})
            clash_penalty += float(cl.get("penalty", 0.6))

    # 5. 艺术 / 商业双轴 (0-100)
    art_num = art_den = com_num = com_den = 0.0
    genre_pct_map = {g["id"]: g["pct"] / 100.0 for g in norm["genres"]}
    for e in elems:
        w = 2.2 * genre_pct_map[e["id"]] if e["id"] in genre_pct_map else 1.0
        art_num += float(e.get("art", 3)) * w
        art_den += w
        com_num += float(e.get("commercial", 3)) * w
        com_den += w
    art_score = int(round((art_num / art_den) * 20)) if art_den else 50
    com_score = int(round((com_num / com_den) * 20)) if com_den else 50
    art_score = max(10, min(100, art_score + int(len(golden_hits) * 4)))
    com_score = max(10, min(100, com_score + int(len(golden_hits) * 3) - int(len(clash_hits) * 5)))

    if clash_hits and art_score >= 65:
        positioning = "午夜邪典实验片"
    elif art_score >= 76 and com_score >= 76:
        positioning = "叫好又叫座 · 影史双料"
    elif art_score - com_score >= 12:
        positioning = "影评人宠儿 · 艺术佳作"
    elif com_score - art_score >= 12:
        positioning = "大众热捧 · 商业卖座片"
    else:
        positioning = "口碑与票房兼顾 · 均衡佳作"

    # 6. 本年历史契合度 (1-5 星)
    era_stars = 3
    era_note = "已融合当年基础时代风貌与器物质感"
    era_bonus = 0.0
    if year_ctx:
        chosen_ev_ids = set(norm.get("year_events") or [])
        all_ev_traits = set()
        for ev in _safe_list(year_ctx.get("events")):
            if ev["id"] in chosen_ev_ids:
                all_ev_traits.update(ev.get("traits") or [])
        elem_traits = set()
        for e in elems:
            elem_traits.update(e.get("traits") or [])
        overlap = len(all_ev_traits & elem_traits)
        ev_n = len(chosen_ev_ids)
        fig_n = len(norm.get("year_figures") or [])
        if ev_n == 0 and fig_n == 0:
            era_stars = 2
            era_note = "仅取基础时代底色；勾选上方本年大事件可大幅提升历史沉浸感"
        elif overlap >= 4 or (overlap >= 2 and fig_n >= 1):
            era_stars = 5
            era_bonus = 0.45
            era_note = "构思与本年核心时局高度共振，极具时代代表性"
        elif overlap >= 2 or ev_n >= 2:
            era_stars = 4
            era_bonus = 0.25
            era_note = "自然揉合了本年多项真实时事与社会气氛"
        else:
            era_stars = 3
            era_bonus = 0.1
            era_note = "将虚构戏剧稳妥安放在本年历史舞台之上"

    # 7. 官署审检风险预警（联动 free_speech_law，绝不锁死选择）
    risk_pts = sum(int(e.get("censor_risk", 0)) for e in elems)
    fsl = str((year_ctx or {}).get("free_speech_law") or "")
    censor_level = "none"
    censor_msg = "言论环境宽松，剧作可自由针砭时弊"
    censor_tag = (year_ctx or {}).get("censorship_tag") or "当季剧场演出本"
    if fsl in ("law_outlawed_dissent", "law_censorship"):
        law_nm = "禁止异见" if fsl == "law_outlawed_dissent" else "新闻审查"
        thresh_hi = 6 if fsl == "law_outlawed_dissent" else 8
        thresh_md = 3 if fsl == "law_outlawed_dissent" else 4
        if risk_pts >= thresh_hi:
            censor_level = "high"
            censor_tag = "民间密传删节本 · 暗讽时局"
            censor_msg = f"本年实行《{law_nm}》，当前尖锐题材触发高审检预警，将化作地下传抄与曲笔暗讽风味"
        elif risk_pts >= thresh_md:
            censor_level = "watch"
            censor_tag = "官署审检删改本"
            censor_msg = f"本年实行《{law_nm}》，审检官紧盯本片敏感桥段，戏里戏外更具张力"
        else:
            censor_msg = f"本年实行《{law_nm}》，当前选题稳妥，可顺利通过官署核准"

    # 8. 综合潜力总分 (0.0 - 9.9)
    overload = total_n > 16
    overload_pen = (total_n - 16) * 0.25 if overload else 0.0
    raw_score = (
        4.2
        + (avg_synergy - 2.4) * 1.45
        + min(golden_bonus, 2.2)
        + era_bonus
        - min(clash_penalty, 1.8)
        - overload_pen
        - len(missing) * 0.6
    )
    score = round(max(1.0, min(cap, raw_score)), 1)

    if missing:
        grade = "立项筹备中"
    elif score >= 9.0:
        grade = "影史留名 · 殿堂级"
    elif score >= 8.0:
        grade = "院线王牌 · 必看佳作"
    elif score >= 7.0:
        grade = "口碑上乘 · 精良制作"
    elif score >= 5.8:
        grade = "中规中矩 · 稳健商业"
    else:
        grade = "奇趣实验 · 挑人邪典"

    return {
        "score": score,
        "cap": cap,
        "grade": grade,
        "art": art_score,
        "commercial": com_score,
        "positioning": positioning,
        "avg_synergy": avg_synergy,
        "era_stars": era_stars,
        "era_note": era_note,
        "golden_hits": golden_hits,
        "clash_hits": clash_hits,
        "censorship": {
            "level": censor_level,
            "tag": censor_tag,
            "message": censor_msg,
            "risk_points": risk_pts,
        },
        "strongest_pair": (
            {"score": round(strongest_pair[0], 1), "a": strongest_pair[1], "b": strongest_pair[2]}
            if strongest_pair else None
        ),
        "weakest_pair": (
            {"score": round(weakest_pair[0], 1), "a": weakest_pair[1], "b": weakest_pair[2]}
            if weakest_pair else None
        ),
        "missing_required": missing,
        "total_count": total_n,
        "overload": overload,
    }


def optimize_recipe(recipe, locked_ids=None, year_ctx=None, seed=None):
    """仿 HAC 120 轮爬山优化：固定已锁定元素，优化未锁定槽位以提升协同与时代契合。"""
    cat = load_catalog()
    by_cat = cat["_by_cat"]
    locked = set(locked_ids or [])
    rnd = random.Random(seed if seed is not None else random.randrange(1, 10**9))

    cur = normalize_recipe(recipe, year_ctx=year_ctx)

    # 先补齐必填与推荐基础丰满度
    if not cur["genres"]:
        cur["genres"] = [{"id": rnd.choice(by_cat["genre"])["id"], "pct": 100}]
    if not cur["setting"]:
        cur["setting"] = [rnd.choice(by_cat["setting"])["id"]]
    if not cur["protagonist"]:
        cur["protagonist"] = rnd.choice(by_cat["protagonist"])["id"]
    if not cur["antagonist"]:
        cur["antagonist"] = rnd.choice(by_cat["antagonist"])["id"]
    if not cur["finale"]:
        cur["finale"] = rnd.choice(by_cat["finale"])["id"]
    if not cur["supporting"]:
        cur["supporting"] = [rnd.choice(by_cat["supporting"])["id"]]
    if not cur["theme"]:
        cur["theme"] = [rnd.choice(by_cat["theme"])["id"]]
    if not cur["event"]:
        cur["event"] = [rnd.choice(by_cat["event"])["id"]]
    if not cur["twist"]:
        cur["twist"] = [rnd.choice(by_cat["twist"])["id"]]
    if not cur["macguffin"]:
        cur["macguffin"] = rnd.choice(by_cat["macguffin"])["id"]
    if not cur["tone"]:
        cur["tone"] = [rnd.choice(by_cat["tone"])["id"]]

    def _obj(rec):
        ev = evaluate_recipe(rec, year_ctx=year_ctx)
        return ev["score"] + ev["era_stars"] * 0.25 + len(ev["golden_hits"]) * 0.35 - len(ev["clash_hits"]) * 0.8

    best = dict(cur)
    best_val = _obj(best)
    single_slots = ("protagonist", "antagonist", "macguffin", "structure", "finale")
    multi_slots = ("setting", "supporting", "theme", "event", "twist", "tone")

    for _ in range(120):
        cand = {k: (list(v) if isinstance(v, list) else v) for k, v in best.items()}
        cand["genres"] = [dict(g) for g in best["genres"]]
        pick_type = rnd.choice(["genre", "single", "multi", "multi"])

        if pick_type == "genre":
            unlocked_idx = [i for i, g in enumerate(cand["genres"]) if g["id"] not in locked]
            if unlocked_idx:
                idx = rnd.choice(unlocked_idx)
                existing = {g["id"] for g in cand["genres"]}
                pool = [e["id"] for e in by_cat["genre"] if e["id"] not in existing]
                if pool:
                    cand["genres"][idx]["id"] = rnd.choice(pool)
            elif len(cand["genres"]) < 2 and rnd.random() < 0.4:
                existing = {g["id"] for g in cand["genres"]}
                pool = [e["id"] for e in by_cat["genre"] if e["id"] not in existing]
                if pool:
                    cand["genres"].append({"id": rnd.choice(pool), "pct": 40})
                    cand["genres"] = _balance_genre_pcts(cand["genres"])
        elif pick_type == "single":
            slot = rnd.choice(single_slots)
            if cand.get(slot) not in locked:
                cand[slot] = rnd.choice(by_cat[slot])["id"]
        else:
            slot = rnd.choice(multi_slots)
            arr = list(cand.get(slot) or [])
            unlocked_idx = [i for i, x in enumerate(arr) if x not in locked]
            if unlocked_idx:
                idx = rnd.choice(unlocked_idx)
                pool = [e["id"] for e in by_cat[slot] if e["id"] not in arr]
                if pool:
                    arr[idx] = rnd.choice(pool)
                    cand[slot] = arr

        val = _obj(cand)
        if val > best_val:
            best = cand
            best_val = val

    return best, evaluate_recipe(best, year_ctx=year_ctx)


# ---------------------------------------------------------------------------
# 当年 V3 历史锚点抽取器（供前端零区勾选与 3 套本年预设）
# ---------------------------------------------------------------------------

def _detect_medium_local(year, tech_keys):
    y = int(year or 1836)
    tk = set(tech_keys or ())
    if y >= 1927 and ("film" in tk or "radio" in tk or y >= 1930):
        return "sound", "有声电影"
    if (y >= 1895 and "film" in tk) or (1905 <= y <= 1926):
        return "silent", "默片影戏"
    return "stage", "舞台新剧"


def _censorship_tag_local(fsl):
    return {
        "law_outlawed_dissent": "民间抄本·闭门排演",
        "law_censorship": "官署审检核准本",
        "law_right_of_assembly": "剧社公开排演本",
        "law_protected_speech": "自由剧社首映本",
    }.get(str(fsl or ""), "当季剧场演出本")


def _extract_slogan(movement_dict, raw):
    try:
        import movement_slogans as MS
        res = MS.movement_slogans(movement_dict, raw, max_count=1, seed_tag="movie_studio")
        if isinstance(res, tuple) and len(res) == 2 and res[1]:
            sl = res[1][0] if isinstance(res[1], (list, tuple)) else str(res[1])
            return _clean_text(sl)
        if isinstance(res, list) and res:
            return _clean_text(res[0])
    except Exception:
        pass
    return ""


def _build_year_presets(year_ctx):
    """按当年真实事件信号生成 3 套风格迥异的一键开局配方。"""
    evs = _safe_list(year_ctx.get("events"))
    figs = _safe_list(year_ctx.get("figures"))
    states = _safe_list(year_ctx.get("states"))
    cap_state = states[0]["name"] if states else ""
    alt_state = states[1]["name"] if len(states) > 1 else cap_state

    def _ev_ids_by_tags(*tags, limit=2):
        picked = [e["id"] for e in evs if e.get("tag") in tags]
        if not picked:
            picked = [e["id"] for e in evs if e.get("default_checked")]
        return picked[:limit]

    has_war = any(e.get("tag") == "war" for e in evs)
    has_epi = any(e.get("tag") == "epidemic" for e in evs)
    has_law = any(e.get("tag") == "law" for e in evs)
    has_stock = any(e.get("tag") == "stock" for e in evs)
    fsl = str(year_ctx.get("free_speech_law") or "")
    has_censor = fsl in ("law_censorship", "law_outlawed_dissent")
    first_fig = [figs[0]["id"]] if figs else []

    presets = []

    # 预设 1：强时局焦点局（战争/疫情/法案/审检优先）
    if has_war:
        presets.append({
            "id": "preset_focus",
            "name": "战地与家书（当年战事）",
            "badge": "时局推荐",
            "recipe": normalize_recipe({
                "genres": [{"id": "g_historical", "pct": 55}, {"id": "g_drama", "pct": 45}],
                "setting": ["s_frontline", "s_train"],
                "protagonist": "p_veteran",
                "antagonist": "a_colonel",
                "supporting": ["c_officer", "c_lover"],
                "theme": ["th_antiwar", "th_betrayal"],
                "event": ["ev_wrong_cable", "ev_siege"],
                "twist": ["tw_late_cable"],
                "macguffin": "mg_letter",
                "structure": "st_trial",
                "tone": ["tn_gritty", "tn_humane"],
                "finale": "fn_pyrrhic",
                "anchor_state": cap_state,
                "year_events": _ev_ids_by_tags("war", "ruler", "movement", limit=3),
                "year_figures": first_fig,
            }, year_ctx),
        })
    elif has_epi:
        presets.append({
            "id": "preset_focus",
            "name": "封城仁心（当年公卫危机）",
            "badge": "时局推荐",
            "recipe": normalize_recipe({
                "genres": [{"id": "g_thriller", "pct": 55}, {"id": "g_drama", "pct": 45}],
                "setting": ["s_quarantine", "s_harbor"],
                "protagonist": "p_doctor",
                "antagonist": "a_calamity",
                "supporting": ["c_backdoc", "c_newsboy"],
                "theme": ["th_truth", "th_class"],
                "event": ["ev_quarantine_run"],
                "twist": ["tw_pivot_turn"],
                "macguffin": "mg_medicine",
                "structure": "st_countdown",
                "tone": ["tn_tense", "tn_humane"],
                "finale": "fn_pyrrhic",
                "anchor_state": cap_state,
                "year_events": _ev_ids_by_tags("epidemic", "law", "ruler", limit=3),
                "year_figures": first_fig,
            }, year_ctx),
        })
    elif has_law:
        presets.append({
            "id": "preset_focus",
            "name": "议会法案暗战（政坛讽刺）",
            "badge": "时局推荐",
            "recipe": normalize_recipe({
                "genres": [{"id": "g_satire", "pct": 60}, {"id": "g_thriller", "pct": 40}],
                "setting": ["s_parliament", "s_press" if has_censor else "s_salon"],
                "protagonist": "p_journalist",
                "antagonist": "a_politician",
                "supporting": ["c_swing_mp", "c_newsboy"],
                "theme": ["th_censorship" if has_censor else "th_truth", "th_class"],
                "event": ["ev_vote", "ev_secret_print" if has_censor else "ev_march"],
                "twist": ["tw_history_shift"],
                "macguffin": "mg_petition",
                "structure": "st_countdown",
                "tone": ["tn_satiric", "tn_tense"],
                "finale": "fn_ironic",
                "anchor_state": cap_state,
                "year_events": _ev_ids_by_tags("law", "movement", "ruler", limit=3),
                "year_figures": first_fig,
            }, year_ctx),
        })
    else:
        presets.append({
            "id": "preset_focus",
            "name": "墨迹未干的号外（时代暗涌）",
            "badge": "时局推荐",
            "recipe": normalize_recipe({
                "genres": [{"id": "g_noir", "pct": 55}, {"id": "g_thriller", "pct": 45}],
                "setting": ["s_press", "s_salon"],
                "protagonist": "p_typesetter",
                "antagonist": "a_censor" if has_censor else "a_bureaucrat",
                "supporting": ["c_newsboy", "c_informer"],
                "theme": ["th_censorship" if has_censor else "th_truth", "th_betrayal"],
                "event": ["ev_secret_print", "ev_theft_doc"],
                "twist": ["tw_mole"],
                "macguffin": "mg_proof",
                "structure": "st_countdown",
                "tone": ["tn_gritty", "tn_tense"],
                "finale": "fn_defiance",
                "anchor_state": cap_state,
                "year_events": _ev_ids_by_tags("movement", "ruler", "diplomacy", limit=3),
                "year_figures": first_fig,
            }, year_ctx),
        })

    # 预设 2：资本与社会商战/悬疑局
    if has_stock:
        presets.append({
            "id": "preset_market",
            "name": "交易所风暴（金融商战）",
            "badge": "商战悬疑",
            "recipe": normalize_recipe({
                "genres": [{"id": "g_finance", "pct": 60}, {"id": "g_noir", "pct": 40}],
                "setting": ["s_exchange", "s_factory"],
                "protagonist": "p_accountant",
                "antagonist": "a_tycoon",
                "supporting": ["c_pawnbroker", "c_foreman"],
                "theme": ["th_greed", "th_class"],
                "event": ["ev_crash", "ev_strike"],
                "twist": ["tw_swap"],
                "macguffin": "mg_stock",
                "structure": "st_parallel",
                "tone": ["tn_tense", "tn_satiric"],
                "finale": "fn_breakthrough",
                "anchor_state": cap_state,
                "year_events": _ev_ids_by_tags("stock", "law", "movement", limit=3),
                "year_figures": [],
            }, year_ctx),
        })
    else:
        presets.append({
            "id": "preset_market",
            "name": "午夜列车奇案（侦探推理）",
            "badge": "硬核推理",
            "recipe": normalize_recipe({
                "genres": [{"id": "g_detective", "pct": 65}, {"id": "g_noir", "pct": 35}],
                "setting": ["s_train", "s_harbor"],
                "protagonist": "p_detective",
                "antagonist": "a_mastermind",
                "supporting": ["c_femme", "c_dragoman"],
                "theme": ["th_truth", "th_disguise"],
                "event": ["ev_manhunt", "ev_theft_doc"],
                "twist": ["tw_real_culprit"],
                "macguffin": "mg_watch",
                "structure": "st_journey",
                "tone": ["tn_tense", "tn_gritty"],
                "finale": "fn_truth",
                "anchor_state": alt_state,
                "year_events": _ev_ids_by_tags("ruler", "diplomacy", "migration", limit=2),
                "year_figures": [],
            }, year_ctx),
        })

    # 预设 3：轻快浪漫 / 沙龙市民风俗喜剧局（调和基调）
    presets.append({
        "id": "preset_salon",
        "name": "沙龙假面夜（浪漫轻喜剧）",
        "badge": "风俗轻喜",
        "recipe": normalize_recipe({
            "genres": [{"id": "g_comedy", "pct": 55}, {"id": "g_romance", "pct": 45}],
            "setting": ["s_salon", "s_opera"],
            "protagonist": "p_poet",
            "antagonist": "a_suitor",
            "supporting": ["c_lover", "c_maid"],
            "theme": ["th_disguise", "th_climbing"],
            "event": ["ev_ball_plot", "ev_elope"],
            "twist": ["tw_double_id"],
            "macguffin": "mg_will",
            "structure": "st_playinplay",
            "tone": ["tn_witty", "tn_poetic"],
            "finale": "fn_union",
            "anchor_state": cap_state,
            "year_events": _ev_ids_by_tags("ruler", "stock", "law", limit=2),
            "year_figures": [],
        }, year_ctx),
    })

    return presets


def extract_year_studio_context(raw, mag=None):
    """从单年 raw_<年>.json + 可选 magazine_data_<年>.json 抽取供小游戏使用的史料锚点包。"""
    raw = _safe_dict(raw)
    mag = _safe_dict(mag)
    if "data" in mag and isinstance(mag["data"], dict) and "state_flavors" in mag["data"]:
        mag = mag["data"]

    year = int(raw.get("year") or 1836)
    country = _clean_text(raw.get("player_full") or raw.get("player") or "本国")
    govt = _clean_text(raw.get("govt") or "现行体制")
    capital = _clean_text(raw.get("capital") or "都城")
    cap_reg = _clean_text(raw.get("capital_region") or capital)
    currency = _clean_text(raw.get("currency") or J.DEFAULT_CURRENCY)
    tech_keys = _safe_list(raw.get("tech_keys"))
    fsl = str(raw.get("free_speech_law") or "")
    wlaw = str(raw.get("women_law") or "")
    med, med_label = _detect_medium_local(year, tech_keys)

    # 1. 可选主舞台州列表（首都置顶 + 州风味与访谈州优先）
    flavors = _safe_dict(mag.get("state_flavors"))
    flavor_by_state = {}
    for fl in flavors.values():
        if isinstance(fl, dict) and fl.get("state"):
            lines = [ln for ln in _safe_list(fl.get("lines")) if isinstance(ln, str)]
            if lines:
                flavor_by_state[fl["state"]] = re.sub(r"^-\s*州情·[^：]+：", "", lines[0]).strip()

    hub_by_state = {cap_reg: capital}
    for key in ("family_interview", "top_sol_peer", "unemployed_interview"):
        obj = _safe_dict(raw.get(key))
        if obj.get("region_name") and obj.get("hub_name"):
            hub_by_state.setdefault(obj["region_name"], obj["hub_name"])
    for pk in ("civilians", "elites", "families", "soldiers"):
        for p in _safe_list(mag.get(pk)):
            if isinstance(p, dict):
                sn = p.get("state_name") or p.get("state")
                if sn and p.get("hub_name"):
                    hub_by_state.setdefault(sn, p["hub_name"])

    states_out = []
    seen_st = set()

    def _add_state(sname):
        sn = _clean_text(sname)
        if not sn or sn in seen_st:
            return
        seen_st.add(sn)
        states_out.append({
            "name": sn,
            "hub": hub_by_state.get(sn) or sn,
            "flavor": flavor_by_state.get(sn, ""),
        })

    _add_state(cap_reg)
    fi = _safe_dict(raw.get("family_interview"))
    if fi.get("region_name"):
        _add_state(fi["region_name"])
    for st in _safe_list(raw.get("states")):
        if isinstance(st, dict) and st.get("name"):
            _add_state(st["name"])
            if len(states_out) >= 12:
                break

    # 2. 本年真实大事件卡牌池
    events = []

    # 2a. 政局与统治者活动
    ruler_title = _clean_text(raw.get("ruler_title"))
    ruler = _clean_text(raw.get("ruler"))
    ruler_act = _clean_text(raw.get("ruler_activity"))
    if ruler_act:
        events.append({
            "id": "yr_ruler_act",
            "tag": "ruler",
            "badge": "庙堂动态",
            "title": f"{ruler_title}{ruler}本年动向" if ruler else "国家元首动态",
            "detail": ruler_act,
            "traits": ["political", "high_society", "historical"],
            "default_checked": True,
        })

    # 2b. 法案变革（审议中 / 新颁 / 废除）
    for idx, item in enumerate(_safe_list(raw.get("laws_in_progress"))[:2]):
        if isinstance(item, dict) and item.get("law"):
            lname = J.law_zh(str(item["law"]))
            ph = _clean_text(item.get("phase_zh") or "审议")
            events.append({
                "id": f"yr_law_prog_{idx}",
                "tag": "law",
                "badge": "议会激辩",
                "title": f"激辩《{lname}》",
                "detail": f"议会与朝堂正就《{lname}》展开{ph}辩论，各方党团与报端针锋相对。",
                "traits": ["political", "satire", "social", "historical"],
                "default_checked": idx == 0,
            })
    for idx, lk in enumerate(_safe_list(raw.get("laws_enacted"))[:2]):
        lname = J.law_zh(str(lk))
        events.append({
            "id": f"yr_law_new_{idx}",
            "tag": "law",
            "badge": "新法落地",
            "title": f"新颁《{lname}》",
            "detail": f"本年新颁《{lname}》，旧规松动，城中各行各业正忙着适应新制度。",
            "traits": ["political", "social", "historical"],
            "default_checked": idx == 0,
        })
    for idx, lk in enumerate(_safe_list(raw.get("laws_repealed"))[:1]):
        lname = J.law_zh(str(lk))
        events.append({
            "id": f"yr_law_rep_{idx}",
            "tag": "law",
            "badge": "旧法废止",
            "title": f"废止《{lname}》",
            "detail": f"旧法《{lname}》本年废除，守旧势力与新派力量在街头与沙龙暗中角力。",
            "traits": ["political", "historical", "drama"],
            "default_checked": False,
        })

    # 2c. 活跃政治运动 + 真实街头标语
    moves = [m for m in _safe_list(raw.get("political_movements")) if isinstance(m, dict)]
    moves.sort(key=lambda m: -((m.get("radicalism") or 0) + (m.get("support") or 0)))
    for idx, mv in enumerate(moves[:3]):
        mname = _clean_text(mv.get("name") or mv.get("type") or "政治运动")
        sl = _extract_slogan(mv, raw)
        detail = f"街头活跃着「{mname}」，巷尾传单与墙头可见标语：「{sl}」。" if sl else f"坊间正热议「{mname}」，酒馆与工坊暗流涌动。"
        events.append({
            "id": f"yr_move_{idx}",
            "tag": "movement",
            "badge": "街头思潮",
            "title": mname,
            "detail": detail,
            "traits": ["political", "press", "working_class", "social"],
            "default_checked": idx == 0,
        })

    # 2d. 股市公司与行情事件
    sm = _safe_dict(raw.get("stock_market"))
    sm_events = [e for e in _safe_list(sm.get("events")) if isinstance(e, dict)]
    used_comp = set()
    for idx, ev in enumerate(sm_events[:2]):
        cname = _clean_text(ev.get("name") or ev.get("company") or ev.get("target"))
        if not cname or cname in used_comp:
            continue
        used_comp.add(cname)
        ev_zh = {"ipo": "挂牌上市", "merger": "并购重组", "delisting": "退市清盘", "crash": "股价重挫"}.get(ev.get("type") or "", "行情剧震")
        events.append({
            "id": f"yr_smev_{idx}",
            "tag": "stock",
            "badge": "股市异动",
            "title": f"「{cname}」{ev_zh}",
            "detail": f"交易所与茶楼议论焦点：上市公司「{cname}」本年出现{ev_zh}。",
            "traits": ["finance", "high_society", "thriller"],
            "default_checked": idx == 0,
        })
    comps = [c for c in _safe_list(sm.get("companies")) if isinstance(c, dict) and c.get("name")]
    comps.sort(key=lambda c: -abs(c.get("change_pct") or 0))
    for idx, c in enumerate(comps[:3]):
        cname = _clean_text(c["name"])
        if cname in used_comp:
            continue
        used_comp.add(cname)
        chg = c.get("change_pct")
        ind = _clean_text(c.get("industries") or c.get("goods_basket") or "实业")
        trend = "行情走俏" if (isinstance(chg, (int, float)) and chg >= 0) else "承压震荡"
        events.append({
            "id": f"yr_comp_{idx}",
            "tag": "stock",
            "badge": "本地企业",
            "title": f"实业巨头「{cname}」",
            "detail": f"本国上市公司「{cname}」（主营{ind}）本年{trend}，牵动城中商界银根与工人生计。",
            "traits": ["finance", "industry", "working_class"],
            "default_checked": (idx == 0 and not sm_events),
        })

    # 2e. 战事 / 战役 / 外交
    battles = [b for b in _safe_list(mag.get("battles")) if isinstance(b, dict)]
    p_wars = [w for w in _safe_list(raw.get("wars")) if isinstance(w, dict) and w.get("player_involved")]
    g_wars = [w for w in _safe_list(raw.get("wars")) if isinstance(w, dict) and not w.get("player_involved")]
    if battles:
        b0 = battles[0]
        place = _clean_text(b0.get("place") or "前线")
        atk = _clean_text(_safe_dict(b0.get("attacker")).get("country"))
        dfd = _clean_text(_safe_dict(b0.get("defender")).get("country"))
        pair = f"{atk}与{dfd}" if atk and dfd else "前线"
        events.append({
            "id": "yr_battle_0",
            "tag": "war",
            "badge": "本国战事",
            "title": f"{place}战事硝烟",
            "detail": f"{place}一带正爆发{pair}战事，车站满是送别家属与赶工军需的紧张气氛。",
            "traits": ["war", "epic", "action", "tragedy"],
            "default_checked": True,
        })
    elif p_wars:
        parts = [p.get("name") for p in _safe_list(p_wars[0].get("participants")) if isinstance(p, dict) and p.get("name")]
        who = "、".join(parts[:3]) if parts else "战事各方"
        events.append({
            "id": "yr_pwar_0",
            "tag": "war",
            "badge": "本国战事",
            "title": f"国家涉战（{who}）",
            "detail": f"本国正卷入涉及{who}的武装冲突，征兵告示、军邮与战时税负牵动家家户户。",
            "traits": ["war", "epic", "action", "humanist"],
            "default_checked": True,
        })
    elif g_wars:
        parts = [p.get("name") for p in _safe_list(g_wars[0].get("participants")) if isinstance(p, dict) and p.get("name")]
        if len(parts) >= 2:
            events.append({
                "id": "yr_gwar_0",
                "tag": "diplomacy",
                "badge": "国际风云",
                "title": f"域外战事：{parts[0]}与{parts[1]}",
                "detail": f"欧洲与域外传来{parts[0]}与{parts[1]}交兵战报，使馆酒会与报端热议局势走向。",
                "traits": ["espionage", "political", "historical"],
                "default_checked": False,
            })

    rivals = _safe_list(raw.get("rivals"))
    if rivals:
        r0 = _clean_text(rivals[0].get("name") if isinstance(rivals[0], dict) else rivals[0])
        if r0:
            events.append({
                "id": "yr_rival_0",
                "tag": "diplomacy",
                "badge": "宿敌暗流",
                "title": f"与{r0}关系紧绷",
                "detail": f"本国与宿敌{r0}暗流涌动，边关稽查趋严，使馆区密电频传。",
                "traits": ["espionage", "political", "thriller"],
                "default_checked": False,
            })

    # 2f. 疫情 / 罪案 / 移民
    epi = _safe_dict(raw.get("epidemic"))
    if epi.get("active"):
        dname = _clean_text(epi.get("name") or epi.get("disease") or "时疫")
        events.append({
            "id": "yr_epidemic",
            "tag": "epidemic",
            "badge": "疫情告急",
            "title": f"「{dname}」蔓延",
            "detail": f"城邑传出「{dname}」疫情，药房抢购频发，检疫关卡与仁心救护牵动人心。",
            "traits": ["epidemic", "thriller", "humanist", "horror"],
            "default_checked": True,
        })

    if mag.get("crime") or mag.get("crime_big"):
        events.append({
            "id": "yr_crime",
            "tag": "crime",
            "badge": "奇案轰动",
            "title": "本年轰动城邑的刑事大案",
            "detail": "本年一桩扑朔迷离的刑事要案登上报端，街头巷尾热议法网与阶级公道。",
            "traits": ["crime", "mystery", "noir"],
            "default_checked": True,
        })

    migs = _safe_list(mag.get("migrations")) or _safe_list(raw.get("migrations"))
    if migs:
        events.append({
            "id": "yr_migration",
            "tag": "migration",
            "badge": "人口迁徙",
            "title": "本年跨州与远洋迁徙潮",
            "detail": "码头与车站挤满携带藤箱、奔赴新土谋生的迁徙家庭与手艺人。",
            "traits": ["frontier", "family", "humanist"],
            "default_checked": False,
        })

    # 控制默认勾选最多 3 条（避免信息过载）
    checked_cnt = 0
    for ev in events:
        if ev["default_checked"]:
            checked_cnt += 1
            if checked_cnt > 3:
                ev["default_checked"] = False

    # 3. 当年真实人物 / 微史背景客串池
    figures = []
    for idx, g in enumerate(_safe_list(raw.get("interest_groups"))[:8]):
        if not isinstance(g, dict) or J.is_marginal_ig(g) or not g.get("leader_name"):
            continue
        ig_zh = J.ig_zh(g.get("name"), g.get("definition"))
        status = "执政集团" if g.get("in_government") else "在野集团"
        figures.append({
            "id": f"fig_ig_{idx}",
            "kind": "leader",
            "name": _clean_text(g["leader_name"]),
            "label": f"{_clean_text(g['leader_name'])}（{ig_zh} · {status}）",
            "ig": ig_zh,
            "in_government": bool(g.get("in_government")),
            "culture": _clean_text(g.get("leader_culture") or ""),
        })
    if ruler:
        figures.append({
            "id": "fig_ruler",
            "kind": "ruler",
            "name": ruler,
            "label": f"{ruler_title}{ruler}（最高统治者 · 幕后大人物）",
            "ig": govt,
            "in_government": True,
            "culture": _clean_text(raw.get("ruler_culture") or ""),
        })

    # 4. 汇总并生成 3 套本年推荐预设
    import movie_bible as MB
    ctx = {
        "year": year,
        "date": _clean_text(raw.get("date") or f"{year}"),
        "country_name": country,
        "govt": govt,
        "capital": capital,
        "capital_region": cap_reg,
        "currency": currency,
        "recommended_medium": med,
        "medium_label": med_label,
        "free_speech_law": fsl,
        "censorship_tag": _censorship_tag_local(fsl),
        "women_law": wlaw,
        "artifacts_line": MB.build_artifacts_line(tech_keys, year),
        "states": states_out,
        "events": events,
        "figures": figures,
    }
    ctx["presets"] = _build_year_presets(ctx)
    return ctx
