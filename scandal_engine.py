# -*- coding: utf-8 -*-
"""Victoria 3 人物负面新闻与模块化花边新闻池引擎（scandal_engine.py，离线数据驱动）。

架构（数据与引擎分离，与 movement_slogans.py 同范式）：
- 语料包位于 `data/scandals/`（全 UTF-8 JSON）：
  - `traits_catalog.json`          : V3 负面特质分级（A/B/C/D/E）、角色/IG 丑闻修正、打压信号、4 文化圈报刊表达
  - `law_policy.json`              : 5 档 free_speech_law 权限矩阵、笔法标签与概率权重
  - `slots_frames.json`            : S1 信源引子、S2 时机契机、S7 舆论收束
  - `slots_venues.json`            : S4 地下/私密场所模块库（含文化圈、科技门控、宗教禁忌）
  - `motifs_<name>.json` (×6)      : 6 大独立母题的 S5 动作谓语模板与 S6 对象/物证池
- 核心规则：
  1. 新闻法（free_speech_law）决定能批谁、必批谁、护着谁，以及报道笔法；
  2. 双落点：政治板块（政客：统治者 + IG 领袖）与政治运动（鼓动者）；
  3. 领袖或运动被打压时必定生成花边新闻，且不要求人物具备负面特质；
  4. 被打压运动无挂名鼓动者（leaders 为空）时不虚构人物、不强写花边；
  5. 全部确定性伪随机 + 跨人防撞 + 跨年线性步进，同存档 regen 100% 幂等。
"""
import hashlib
import json
import os

_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_SCANDALS_DIR = os.path.join(_BASE_DIR, "data", "scandals")

_MOTIF_NAMES = (
    "romance_boudoir",
    "vice_den",
    "bribery_ledger",
    "hypocrisy_double",
    "shady_liaison",
    "public_fiasco",
)

_PACK_CACHE = {}
_ZH_TO_KEY_CACHE = None


def _load_pack(name):
    """惰性加载 data/scandals/<name>.json（UTF-8）。"""
    if name in _PACK_CACHE:
        return _PACK_CACHE[name]
    path = os.path.join(_SCANDALS_DIR, f"{name}.json")
    try:
        with open(path, encoding="utf-8") as f:
            obj = json.load(f)
    except Exception:
        obj = {}
    _PACK_CACHE[name] = obj if isinstance(obj, dict) else {}
    return _PACK_CACHE[name]


def reload_scandal_packs():
    """清空缓存（供单测与热更新）。"""
    global _ZH_TO_KEY_CACHE
    _PACK_CACHE.clear()
    _ZH_TO_KEY_CACHE = None


def _zh_to_trait_key():
    """由 traits_catalog 构建 {中文特质名: trait_key} 逆查表，兼容存量旧 raw_*.json。"""
    global _ZH_TO_KEY_CACHE
    if _ZH_TO_KEY_CACHE is None:
        cat = _load_pack("traits_catalog").get("traits") or {}
        _ZH_TO_KEY_CACHE = {
            str(meta.get("zh")): k
            for k, meta in cat.items()
            if isinstance(meta, dict) and meta.get("zh")
        }
    return _ZH_TO_KEY_CACHE


def _det_int(seed_str):
    return int(hashlib.md5(seed_str.encode("utf-8")).hexdigest()[:12], 16)


def _det_float(seed_str):
    return (_det_int(seed_str) % 1000000) / 1000000.0


def _pick_stepped(pool, seed_str, year=1836, exclude_ids=None, id_fn=None):
    """确定性跨年线性步进选择：相邻年份不撞条，同时避开同年已用项。"""
    if not pool:
        return None
    excl = set(exclude_ids or ())
    if excl and id_fn:
        avail = [x for x in pool if id_fn(x) not in excl]
        if avail:
            pool = avail
    idx = (_det_int(seed_str) + int(year or 1836) * 7) % len(pool)
    return pool[idx]


def _resolve_sphere(data):
    try:
        import style as _style
        sp = _style.style_sphere_from_data(data)
        if sp in ("west", "sinic", "islam", "other"):
            return sp
    except Exception:
        pass
    return "other"


def _is_islamic_context(data, sphere):
    if sphere == "islam":
        return True
    rel = str((data or {}).get("religion") or (data or {}).get("state_religion") or "").lower()
    return any(w in rel for w in ("sunni", "shiite", "shia", "ibadi", "islam", "逊尼", "什叶", "伊斯兰"))


def _has_parliament(data):
    dop = str((data or {}).get("dop_law") or "")
    if dop in ("law_autocracy", "law_oligarchy", "law_elder_council"):
        return False
    if (data or {}).get("election"):
        return True
    return dop in (
        "law_landed_voting", "law_wealth_voting", "law_census_voting",
        "law_universal_suffrage", "law_single_party_state", "law_technocracy",
    )


def _effective_free_speech_law(data):
    """返回有效言论自由法律键；一党制按异议非法口径运行。"""
    data = data or {}
    active = set(data.get("active_laws") or [])
    dop = str(data.get("dop_law") or "")
    if dop == "law_single_party_state" or "law_single_party_state" in active:
        return "law_outlawed_dissent"
    fs = data.get("free_speech_law")
    policy = _load_pack("law_policy")
    laws_map = policy.get("laws") or {}
    if fs in laws_map:
        return fs
    for lk in (data.get("laws") or []):
        if lk in laws_map:
            return lk
    return policy.get("default_law") or "law_right_of_assembly"


def detect_scandal_tone(data):
    """返回当前新闻法对应的批评笔法档位: smear | veiled | balanced | sharp | tabloid。"""
    fs = _effective_free_speech_law(data)
    laws_map = _load_pack("law_policy").get("laws") or {}
    return str((laws_map.get(fs) or {}).get("tone") or "balanced")


def _is_monarchy_or_theocracy(data):
    gl = str((data or {}).get("govt_law") or "")
    if gl in ("law_monarchy", "law_theocracy"):
        return True
    gk = str((data or {}).get("govt_key") or "").lower()
    return any(w in gk for w in ("monarchy", "empire", "kingdom", "shogunate", "theocracy", "caliphate", "papacy"))


def _normalize_trait_keys(trait_keys=None, traits_zh=None):
    """合并英文 trait_keys 与中文 traits（旧快照逆查），返回去重后的 trait_key 列表。"""
    out = []
    seen = set()
    for tk in (trait_keys or []):
        if isinstance(tk, str) and tk and tk not in seen:
            seen.add(tk)
            out.append(tk)
    rev = _zh_to_trait_key()
    for tz in (traits_zh or []):
        if isinstance(tz, str) and tz in rev:
            tk = rev[tz]
            if tk not in seen:
                seen.add(tk)
                out.append(tk)
    return out


def has_movement_leaders(mv):
    """该政治运动是否存在至少一名具名挂名鼓动者/领袖。"""
    if not isinstance(mv, dict):
        return False
    for ld in (mv.get("leaders") or []):
        if isinstance(ld, dict) and str(ld.get("name") or "").strip():
            return True
    return False


def is_movement_suppressed(mv):
    """判定政治运动当前是否处于被打压状态（不含多年前残留的永久殉道者徽记）。"""
    if not isinstance(mv, dict):
        return False
    if mv.get("managed_status") == "suppressed":
        return True
    if mv.get("status_change") in ("newly_suppressed", "still_suppressed", "flipped_to_suppressed"):
        return True
    cat = _load_pack("traits_catalog")
    sup_evs = set(cat.get("suppression_mv_events") or ())
    for ev in (mv.get("events") or []):
        if isinstance(ev, dict) and ev.get("key") in sup_evs and ev.get("is_new", True):
            return True
    for ld in (mv.get("leaders") or []):
        if isinstance(ld, dict):
            for mk in (ld.get("timed_modifiers") or []):
                if mk == "agitator_exiled_modifier":
                    return True
    return False


def is_politician_suppressed(ig, data, suppressed_mv_ids=None, suppressed_leader_ids=None):
    """判定某利益集团领袖当前是否处于被打压状态。"""
    if not isinstance(ig, dict):
        return False
    cat = _load_pack("traits_catalog")
    sup_ig = set(cat.get("suppression_ig_modifiers") or ())
    for mk in (ig.get("ig_timed_modifiers") or []):
        if mk in sup_ig:
            return True
    for mk in (ig.get("leader_timed_modifiers") or []):
        if mk == "agitator_exiled_modifier":
            return True
    lid = ig.get("leader_id")
    if lid is not None and suppressed_leader_ids and lid in suppressed_leader_ids:
        return True
    if not ig.get("in_government"):
        fs = _effective_free_speech_law(data)
        if fs == "law_outlawed_dissent" and ig.get("approval_state") == "angry":
            return True
    return False


def _evaluate_signals(trait_keys, char_mods, ig_mods, *, allow_e_tier=False):
    """评估人物的全部负面特质与活跃丑闻修正，按分数降序返回命中项。"""
    cat = _load_pack("traits_catalog")
    traits_db = cat.get("traits") or {}
    cmods_db = cat.get("char_modifiers") or {}
    igmods_db = cat.get("ig_scandal_modifiers") or {}

    hits = []
    for mk in (char_mods or []):
        meta = cmods_db.get(mk)
        if isinstance(meta, dict):
            hits.append({"key": mk, "source": "char_mod", **meta})
    for mk in (ig_mods or []):
        meta = igmods_db.get(mk)
        if isinstance(meta, dict):
            hits.append({"key": mk, "source": "ig_mod", **meta})
    for tk in (trait_keys or []):
        meta = traits_db.get(tk)
        if not isinstance(meta, dict):
            continue
        if meta.get("tier") == "E" and not allow_e_tier:
            continue
        hits.append({"key": tk, "source": "trait", **meta})

    hits.sort(key=lambda h: -(h.get("score") or 0))
    return hits


def _phrase_for_sphere(phrases_map, sphere):
    if not isinstance(phrases_map, dict):
        return ""
    return str(phrases_map.get(sphere) or phrases_map.get("other") or phrases_map.get("west") or "")


def _permission_allows(perm, top_hit, *, radicalism=0.0, is_suppressed=False):
    """校验新闻法权限是否允许报道该目标及最高命中等级。"""
    if is_suppressed:
        return True
    if perm == "protect":
        return False
    tier = (top_hit or {}).get("tier")
    if perm == "mandatory":
        return True
    if perm == "veiled_high":
        return tier in ("A+", "A")
    if perm == "allow_ab":
        return tier in ("A+", "A", "B")
    if perm == "allow_radical":
        return (tier in ("A+", "A", "B", "E")) or (radicalism >= 0.25)
    if perm == "allow_trait_or_high_rad":
        return (tier in ("A+", "A", "B", "C", "E")) or (radicalism >= 0.50)
    if perm == "allow_ab_or_high_rad":
        return (tier in ("A+", "A", "B")) or (radicalism >= 0.50)
    return perm in ("allow", "priority")


def _select_motif(role, hits, virtue_traits, sphere, seed_base, year, used_motifs, *, is_islamic=False):
    """综合人物特质亲和、美德反差与防撞，确定性挑选花边母题。"""
    cand_scores = {m: 10 for m in _MOTIF_NAMES}
    hit_keys = [h["key"] for h in (hits or [])]
    for h in (hits or []):
        for m in (h.get("motifs") or []):
            if m in cand_scores:
                cand_scores[m] += int(h.get("score") or 50)
    if virtue_traits:
        cand_scores["hypocrisy_double"] += 45
    if is_islamic and "alcoholic" in hit_keys:
        cand_scores["vice_den"] += 80
    if role == "agitator" and not hits:
        # 无特质打压/抹黑鼓动者偏重钱权私吞、密会外邦、地下赌窟与伪善
        cand_scores["shady_liaison"] += 25
        cand_scores["bribery_ledger"] += 22
        cand_scores["vice_den"] += 18
        cand_scores["hypocrisy_double"] += 15

    # 已用过的母题降权，确保同年多条不撞母题
    for um in (used_motifs or ()):
        if um in cand_scores:
            cand_scores[um] = max(1, cand_scores[um] - 50)

    max_sc = max(cand_scores.values())
    top_group = [m for m, sc in cand_scores.items() if sc >= max_sc - 15]
    top_group.sort()
    return _pick_stepped(top_group, f"{seed_base}|motif", year=year) or "vice_den"


def _select_venue(motif, sphere, role, techs_set, is_islamic, seed_base, year, used_venues, city):
    venues_all = _load_pack("slots_venues").get("venues") or []

    def _ok(v, strict_motif=True, strict_sphere=True):
        if strict_motif and motif not in (v.get("motifs") or []):
            return False
        if strict_sphere and sphere not in (v.get("spheres") or []):
            return False
        if role not in (v.get("roles") or []):
            return False
        req_t = v.get("require_techs") or []
        if req_t and not all(t in techs_set for t in req_t):
            return False
        taboos = set(v.get("taboo_tags") or [])
        if is_islamic and (taboos & {"alcohol_open", "western_opera", "pork"}):
            return False
        return True

    pool = [v for v in venues_all if _ok(v, True, True)]
    if not pool:
        pool = [v for v in venues_all if _ok(v, False, True)]
    if not pool:
        pool = [v for v in venues_all if _ok(v, False, False)]
    chosen = _pick_stepped(pool, f"{seed_base}|venue", year=year,
                           exclude_ids=used_venues, id_fn=lambda v: v.get("id"))
    if not chosen:
        return None, f"在{city}一处隐秘私室中"
    text = str(chosen.get("text") or "").replace("{city}", city)
    return chosen.get("id"), text


def _pick_group_item(groups_map, group_name, sphere, techs_set, seed_base, year):
    grp = (groups_map or {}).get(group_name) or {}
    cands = []
    # 科技解锁专属物证优先合入候选池
    if "camera" in techs_set and grp.get("late_camera"):
        cands.extend(grp["late_camera"])
    if "telephone" in techs_set and grp.get("late_telephone"):
        cands.extend(grp["late_telephone"])
    if "electric_telegraph" in techs_set and grp.get("late_telegraph"):
        cands.extend(grp["late_telegraph"])
    if grp.get(sphere):
        cands.extend(grp[sphere])
    if grp.get("common"):
        cands.extend(grp["common"])
    if not cands:
        for v in grp.values():
            if isinstance(v, list):
                cands.extend(v)
    return _pick_stepped(cands, seed_base, year=year) or ""


def compose_tabloid_story(
    *,
    subject_name,
    role,
    framing,
    sphere,
    data,
    hits,
    is_female=False,
    virtue_traits=None,
    seed_base="",
    used_state=None,
):
    """按 7 槽位组合文法合成一条完整、语义自洽的 19 世纪花边新闻事实句。"""
    used = used_state if isinstance(used_state, dict) else {}
    used_venues = used.setdefault("venues", set())
    used_tpls = used.setdefault("templates", set())
    used_motifs = used.setdefault("motifs", set())
    used_s1 = used.setdefault("s1", set())
    used_s7 = used.setdefault("s7", set())

    year = int((data or {}).get("year") or 1836)
    city = str((data or {}).get("capital") or "都城").strip() or "都城"
    techs_set = set((data or {}).get("tech_keys") or [])
    is_islamic = _is_islamic_context(data, sphere)
    has_parl = _has_parliament(data)
    gender_tag = "female" if is_female else "male"
    hit_keys = {h["key"] for h in (hits or [])}

    motif = _select_motif(role, hits, virtue_traits, sphere, seed_base, year, used_motifs, is_islamic=is_islamic)
    motif_pack = _load_pack(f"motifs_{motif}")
    frames = _load_pack("slots_frames")

    # S1 信源引子
    s1_map = (frames.get("s1_sources") or {}).get(framing) or (frames.get("s1_sources") or {}).get("balanced_critique") or {}
    s1_pool = list(s1_map.get(sphere) or []) + list(s1_map.get("common") or [])
    s1 = _pick_stepped(s1_pool, f"{seed_base}|s1", year=year, exclude_ids=used_s1, id_fn=lambda x: x) or "坊间近日盛传"
    used_s1.add(s1)

    # S2 时机
    t_pool = [
        t for t in (frames.get("s2_timings") or [])
        if role in (t.get("roles") or [])
        and sphere in (t.get("spheres") or [])
        and (not t.get("require_parliament") or has_parl)
    ]
    t_obj = _pick_stepped(t_pool, f"{seed_base}|s2", year=year)
    s2 = (t_obj or {}).get("text") or "日前深夜"

    # S4 场所
    vid, s4 = _select_venue(motif, sphere, role, techs_set, is_islamic, seed_base, year, used_venues, city)
    if vid:
        used_venues.add(vid)

    # S5 动作谓语模板（带性别、文化圈、特质亲和与科技门控）
    tpls = motif_pack.get("templates") or []

    def _tpl_ok(tp, strict_sphere=True):
        if role not in (tp.get("roles") or []):
            return False
        if strict_sphere and sphere not in (tp.get("spheres") or []):
            return False
        sg = tp.get("subject_gender") or "any"
        if sg != "any" and sg != gender_tag:
            return False
        req_t = tp.get("require_techs") or []
        if req_t and not all(t in techs_set for t in req_t):
            return False
        return True

    cand_tpls = [tp for tp in tpls if _tpl_ok(tp, True)]
    if not cand_tpls:
        cand_tpls = [tp for tp in tpls if _tpl_ok(tp, False)]
    # 特质亲和优先（如 syphilis 锁定秘医，islam+alcoholic 锁定违禁饮酒）
    boosted = [tp for tp in cand_tpls if set(tp.get("trait_boost") or []) & hit_keys]
    if boosted:
        cand_tpls = boosted
    chosen_tpl = _pick_stepped(cand_tpls, f"{seed_base}|s5", year=year,
                               exclude_ids=used_tpls, id_fn=lambda tp: tp.get("id"))
    if chosen_tpl:
        used_tpls.add(chosen_tpl.get("id"))
        obj_txt = _pick_group_item(motif_pack.get("objects"), chosen_tpl.get("obj_group"),
                                   sphere, techs_set, f"{seed_base}|obj", year)
        ev_txt = _pick_group_item(motif_pack.get("evidences"), chosen_tpl.get("evidence_group"),
                                  sphere, techs_set, f"{seed_base}|ev", year)
        s56 = (str(chosen_tpl.get("verb_tpl") or "")
               .replace("{obj}", obj_txt or "不明人物")
               .replace("{evidence}", ev_txt or "可疑凭据"))
    else:
        s56 = "与身份不明者密谈甚久并留下可疑凭据"

    used_motifs.add(motif)

    # S7 舆论收束（跨人去重，防止同一年多条花边尾句撞车）
    s7_map = (frames.get("s7_closings") or {}).get(framing) or (frames.get("s7_closings") or {}).get("balanced_critique") or {}
    s7_pool = list(s7_map.get(sphere) or []) + list(s7_map.get("common") or [])
    s7 = _pick_stepped(s7_pool, f"{seed_base}|s7", year=year, exclude_ids=used_s7, id_fn=lambda x: x) or "一时坊间议论纷纷"
    used_s7.add(s7)

    # 若命中真实美德反差（pious/honorable + 伪善母题）
    virtue_pre = ""
    if virtue_traits and motif == "hypocrisy_double":
        vc = _load_pack("traits_catalog").get("virtue_contrast_traits") or {}
        vp = _phrase_for_sphere(vc.get(virtue_traits[0]), sphere)
        if vp:
            virtue_pre = f"（{vp}）"

    return motif, f"{s1}，{subject_name}{virtue_pre}{s2}{s4}{s56}；{s7}。"


def _build_single_item(
    *,
    entity_key,
    name,
    role,
    role_desc,
    target_kind,
    trait_keys,
    char_mods,
    ig_mods,
    is_female,
    is_suppressed,
    radicalism,
    data,
    sphere,
    fs_law,
    policy,
    prob_scale,
    prev_reported_keys,
    used_state,
):
    """评估单个政客或鼓动者是否触发负面/花边新闻；未触发返回 None。"""
    perm = (policy.get("permissions") or {}).get(target_kind, "protect")
    allow_e = bool(policy.get("allow_e_tier"))
    hits = _evaluate_signals(trait_keys, char_mods, ig_mods, allow_e_tier=allow_e)
    top_hit = hits[0] if hits else None

    if not _permission_allows(perm, top_hit, radicalism=radicalism, is_suppressed=is_suppressed):
        return None

    year = int((data or {}).get("year") or 1836)
    cid = (data or {}).get("player_country_id") or (data or {}).get("player") or "X"
    seed_base = f"{cid}|{year}|{role}|{entity_key}"

    # 确定触发概率
    tier_probs = _load_pack("law_policy").get("tier_base_prob") or {}
    delta = float(policy.get("trait_prob_delta") or 0.0)
    top_tier = (top_hit or {}).get("tier")
    mandatory = is_suppressed or (top_tier == "A+")

    if mandatory:
        prob = 1.0
    elif top_hit:
        base_p = float(tier_probs.get(top_tier, 0.35)) + delta
        if perm == "priority":
            base_p += 0.12
        # 跨年冷静期：去年已报道同一人物的静态特质时大幅降权，自然轮转焦点
        if prev_reported_keys and (entity_key in prev_reported_keys) and top_tier not in ("A+",):
            base_p *= 0.35
        prob = max(0.05, min(0.96, base_p * prob_scale))
    else:
        base_p = float((policy.get("traitless_prob") or {}).get(target_kind, 0.0))
        if base_p <= 0.0:
            return None
        prob = max(0.0, min(0.90, base_p * prob_scale))

    roll = _det_float(f"{seed_base}|roll")
    if roll >= prob:
        return None

    # 决定笔法与标签
    framing = str(policy.get("framing") or "balanced_critique")
    if is_suppressed and framing not in ("tabloid_expose", "sharp_expose"):
        framing = "official_smear"
    elif target_kind == "ruler" and _is_monarchy_or_theocracy(data) and fs_law in ("law_right_of_assembly", "law_protected_speech"):
        framing = "veiled_hint"
    elif fs_law == "law_censorship" and target_kind == "ruling_ig":
        framing = "veiled_hint"

    labels = policy.get("tone_labels") or {}
    if role == "agitator":
        if is_suppressed and labels.get("agitator_suppressed"):
            tone_label = labels["agitator_suppressed"]
        else:
            tone_label = labels.get("agitator") or "人物风闻"
    else:
        if fs_law == "law_censorship" and target_kind == "opp_ig" and labels.get("politician_opp"):
            tone_label = labels["politician_opp"]
        else:
            tone_label = labels.get("politician") or "政坛风闻"

    # 判定是否配花边池剧情
    # 规则：① 被打压必出花边；② 无特质命中必出花边；③ 特质允许且（强制花边 / 高自由度 / 掷骰命中）则融合花边
    allow_tabloid = True
    if top_hit and not is_suppressed:
        allow_tabloid = bool(top_hit.get("allow_tabloid", True))
    if framing == "veiled_hint" and target_kind in ("ruler", "ruling_ig") and not is_suppressed:
        # 审查制下对当权者曲笔点到即止，不配低俗花边
        allow_tabloid = False

    virtue_db = _load_pack("traits_catalog").get("virtue_contrast_traits") or {}
    virtue_traits = [tk for tk in (trait_keys or []) if tk in virtue_db]

    need_tabloid = False
    if is_suppressed or not top_hit:
        need_tabloid = True
    elif allow_tabloid:
        if top_hit.get("force_tabloid") or framing in ("tabloid_expose", "official_smear"):
            need_tabloid = True
        elif top_tier in ("A+", "A", "B") and _det_float(f"{seed_base}|tabloid") < 0.72:
            need_tabloid = True
        elif top_tier == "C" and _det_float(f"{seed_base}|tabloid") < 0.35:
            need_tabloid = True

    # 拼装自然语言事实句
    trait_lead = _phrase_for_sphere((top_hit or {}).get("phrases"), sphere) if top_hit else ""
    motif = None

    if need_tabloid:
        motif, story = compose_tabloid_story(
            subject_name=name,
            role=role,
            framing=framing,
            sphere=sphere,
            data=data,
            hits=hits,
            is_female=is_female,
            virtue_traits=virtue_traits,
            seed_base=seed_base,
            used_state=used_state,
        )
        if trait_lead:
            text = f"（{role_desc}，{trait_lead}）：{story}"
        elif is_suppressed:
            sup_tag = "正遭当局打压" if role == "agitator" else "近遭官府高压掣肘"
            text = f"（{role_desc}，{sup_tag}）：{story}"
        else:
            text = f"（{role_desc}）：{story}"
    else:
        # 纯严肃真实特质批评（如战犯、隐疾/衰老、审查制对执政高官的曲笔）
        frames = _load_pack("slots_frames")
        s7_map = (frames.get("s7_closings") or {}).get(framing) or {}
        s7_pool = list(s7_map.get(sphere) or []) + list(s7_map.get("common") or [])
        s7 = _pick_stepped(s7_pool, f"{seed_base}|s7_plain", year=year) or "朝野议论纷纷"
        text = f"（{role_desc}）：{trait_lead}；{s7}。"

    priority_score = (
        (1000 if is_suppressed else 0)
        + (500 if top_tier == "A+" else 0)
        + int((top_hit or {}).get("score") or 20)
        + (40 if perm == "priority" else 0)
    )
    return {
        "entity_key": entity_key,
        "name": name,
        "role": role,
        "role_desc": role_desc,
        "tone_label": tone_label,
        "text": text,
        "is_suppressed": is_suppressed,
        "motif": motif,
        "tier": top_tier or ("SUPPRESSED" if is_suppressed else "GOSSIP"),
        "priority_score": priority_score,
    }


def _is_marginal_ig(g):
    """判定利益集团是否为边缘集团（边缘 IG 影响力过低，不进入政客花边池）。"""
    if not isinstance(g, dict):
        return True
    if g.get("in_government"):
        return False
    if "is_marginal" in g:
        return bool(g["is_marginal"])
    it = g.get("influence_type")
    if it is not None:
        return it == "marginal"
    clout = g.get("clout_pct")
    return isinstance(clout, (int, float)) and clout < 5.0


def _prev_year_scandal_entities(history, data, cfg):
    """粗略识别上一年若带同类静态高危特质的领袖，供跨年冷静期使用（纯只读）。"""
    if not history or not isinstance(history, list):
        return set()
    prev = history[-1]
    if not isinstance(prev, dict):
        return set()
    # 只记录上一年高优先级带 A/B 特质的非边缘政客 id/姓名，避免无限递归
    out = set()
    for g in (prev.get("interest_groups") or []):
        if _is_marginal_ig(g):
            continue
        if isinstance(g, dict) and (g.get("leader_trait_keys") or g.get("leader_traits")):
            tks = _normalize_trait_keys(g.get("leader_trait_keys"), g.get("leader_traits"))
            hits = _evaluate_signals(tks, g.get("leader_timed_modifiers"), g.get("ig_timed_modifiers"))
            if hits and hits[0].get("tier") in ("A", "B"):
                ek = str(g.get("leader_id") or g.get("leader_name") or "")
                if ek:
                    out.add(ek)
    return out


def build_politics_scandals(data, history=None, cfg=None, *, ig_name_fn=None):
    """为报纸政论板块统一生成「政客池」与「政治运动/鼓动者池」负面与花边新闻。

    严格规则：
    - 受 config.scandal_news_enabled 开关控制（缺省 True）；
    - 被打压且**有挂名鼓动者**的政治运动 100% 必出花边新闻；无鼓动者（leaders=[]）时不虚构、不输出；
    - 被打压政客/IG 领袖 100% 必出花边新闻；
    - 常规政客最多 max_politicians 条（默认 2），常规运动最多 max_movements 条（默认 2，被打压且有鼓动者者不拦截、上限至多 3）。
    """
    cfg = cfg or {}
    if not bool(cfg.get("scandal_news_enabled", True)):
        return {"politicians": [], "movements": {}, "tone": detect_scandal_tone(data), "summary_items": []}

    data = data or {}
    fs_law = _effective_free_speech_law(data)
    laws_map = _load_pack("law_policy").get("laws") or {}
    policy = laws_map.get(fs_law) or laws_map.get("law_right_of_assembly") or {}
    tone = str(policy.get("tone") or "balanced")
    sphere = _resolve_sphere(data)
    try:
        max_pol = max(0, int(cfg.get("scandal_max_politicians", 2)))
    except (TypeError, ValueError):
        max_pol = 2
    try:
        max_mov = max(0, int(cfg.get("scandal_max_movements", 2)))
    except (TypeError, ValueError):
        max_mov = 2
    try:
        prob_scale = max(0.0, float(cfg.get("scandal_prob_scale", 1.0)))
    except (TypeError, ValueError):
        prob_scale = 1.0

    mvs = [mv for mv in (data.get("political_movements") or []) if isinstance(mv, dict)]
    suppressed_mv_ids = set()
    suppressed_leader_ids = set()
    for mv in mvs:
        if is_movement_suppressed(mv):
            if mv.get("id") is not None:
                suppressed_mv_ids.add(mv["id"])
            for ld in (mv.get("leaders") or []):
                if isinstance(ld, dict) and ld.get("id") is not None:
                    suppressed_leader_ids.add(ld["id"])

    prev_entities = _prev_year_scandal_entities(history, data, cfg)
    used_state = {"venues": set(), "templates": set(), "motifs": set(), "s1": set()}

    # 1. 政客池：统治者 + 全部主要 IG 领袖（去重：若统治者同时兼任某 IG 领袖，仅按统治者评估一次）
    pol_cands = []
    seen_pol_names = set()

    ruler_name = str(data.get("ruler_display") or data.get("ruler") or "").strip()
    if ruler_name and not ruler_name.startswith("（统治者 id"):
        r_title = str(data.get("ruler_title") or "元首").strip() or "元首"
        r_tks = _normalize_trait_keys(data.get("ruler_trait_keys"), data.get("ruler_traits"))
        r_mods = list(data.get("ruler_timed_modifiers") or [])
        r_item = _build_single_item(
            entity_key=str(data.get("ruler_id") or ruler_name),
            name=ruler_name,
            role="politician",
            role_desc=f"现任{r_title}",
            target_kind="ruler",
            trait_keys=r_tks,
            char_mods=r_mods,
            ig_mods=[],
            is_female=bool(data.get("ruler_is_female")),
            is_suppressed=False,
            radicalism=0.0,
            data=data,
            sphere=sphere,
            fs_law=fs_law,
            policy=policy,
            prob_scale=prob_scale,
            prev_reported_keys=prev_entities,
            used_state=used_state,
        )
        seen_pol_names.add(ruler_name)
        if data.get("ruler"):
            seen_pol_names.add(str(data["ruler"]).strip())
        if r_item:
            pol_cands.append(r_item)

    for g in (data.get("interest_groups") or [])[:8]:
        if _is_marginal_ig(g):
            continue
        lname = str(g.get("leader_name") or "").strip()
        if not lname or lname in seen_pol_names:
            continue
        seen_pol_names.add(lname)
        in_gov = bool(g.get("in_government"))
        t_kind = "ruling_ig" if in_gov else "opp_ig"
        ig_zh = ig_name_fn(g.get("name"), g.get("definition")) if callable(ig_name_fn) else str(g.get("name") or g.get("definition") or "集团")
        role_desc = f"{ig_zh}{'执政' if in_gov else '在野'}首领"
        tks = _normalize_trait_keys(g.get("leader_trait_keys"), g.get("leader_traits"))
        sup = is_politician_suppressed(g, data, suppressed_mv_ids, suppressed_leader_ids)
        item = _build_single_item(
            entity_key=str(g.get("leader_id") or lname),
            name=lname,
            role="politician",
            role_desc=role_desc,
            target_kind=t_kind,
            trait_keys=tks,
            char_mods=list(g.get("leader_timed_modifiers") or []),
            ig_mods=list(g.get("ig_timed_modifiers") or []),
            is_female=bool(g.get("leader_is_female")),
            is_suppressed=sup,
            radicalism=0.0,
            data=data,
            sphere=sphere,
            fs_law=fs_law,
            policy=policy,
            prob_scale=prob_scale,
            prev_reported_keys=prev_entities,
            used_state=used_state,
        )
        if item:
            pol_cands.append(item)

    pol_cands.sort(key=lambda x: -x["priority_score"])
    # 被打压政客全部保底，常规按 max_pol 截断
    sup_pols = [x for x in pol_cands if x["is_suppressed"]]
    norm_pols = [x for x in pol_cands if not x["is_suppressed"]]
    pol_cap = max(max_pol, len(sup_pols))
    selected_pols = (sup_pols + norm_pols)[:pol_cap]

    # 2. 政治运动/鼓动者池：仅对存在具名挂名鼓动者（leaders 非空）的运动评估
    mov_cands = []
    for mv in mvs:
        if not has_movement_leaders(mv):
            # 用户确认：被打压或普通运动无鼓动者时直接不写，不虚构人名
            continue
        sup = is_movement_suppressed(mv)
        ms = mv.get("managed_status")
        if sup:
            t_kind = "suppressed_agi"
        elif ms == "promoted":
            t_kind = "promoted_agi"
        else:
            t_kind = "normal_agi"

        # 从该运动挂名鼓动者中挑最具新闻价值的一位（优先有负面特质/丑闻修正者）
        leaders = [ld for ld in (mv.get("leaders") or []) if isinstance(ld, dict) and str(ld.get("name") or "").strip()]
        best_ld = None
        best_score = -1
        for ld in leaders:
            tks = _normalize_trait_keys(ld.get("trait_keys"), ld.get("traits"))
            hs = _evaluate_signals(tks, ld.get("timed_modifiers"), [], allow_e_tier=bool(policy.get("allow_e_tier")))
            sc = (hs[0]["score"] if hs else 0) + (30 if ld.get("timed_modifiers") else 0)
            if sc > best_score:
                best_score = sc
                best_ld = ld
        if not best_ld:
            continue

        ld_name = str(best_ld["name"]).strip()
        mv_name = str(mv.get("name") or mv.get("type") or "政治运动")
        tks = _normalize_trait_keys(best_ld.get("trait_keys"), best_ld.get("traits"))
        rad = float(mv.get("radicalism") or 0.0)
        mv_key = mv.get("id") if mv.get("id") is not None else mv_name

        item = _build_single_item(
            entity_key=str(best_ld.get("id") or f"{mv_key}:{ld_name}"),
            name=ld_name,
            role="agitator",
            role_desc=f"{mv_name}代表人物",
            target_kind=t_kind,
            trait_keys=tks,
            char_mods=list(best_ld.get("timed_modifiers") or []),
            ig_mods=[],
            is_female=bool(best_ld.get("is_female")),
            is_suppressed=sup,
            radicalism=rad,
            data=data,
            sphere=sphere,
            fs_law=fs_law,
            policy=policy,
            prob_scale=prob_scale,
            prev_reported_keys=prev_entities,
            used_state=used_state,
        )
        if item:
            item["mv_key"] = mv_key
            item["mv_name"] = mv_name
            mov_cands.append(item)

    mov_cands.sort(key=lambda x: -x["priority_score"])
    sup_movs = [x for x in mov_cands if x["is_suppressed"]]
    norm_movs = [x for x in mov_cands if not x["is_suppressed"]]
    mov_cap = min(3, max(max_mov, len(sup_movs))) if sup_movs else max_mov
    selected_movs = (sup_movs + norm_movs)[:mov_cap]
    movements_map = {x["mv_key"]: x for x in selected_movs}

    summary_items = [
        f"{x['name']}（{x['role_desc']}，{x['tone_label']}）：{x['text'].split('：', 1)[-1]}"
        for x in (selected_pols[:1] + selected_movs[:1])
    ]
    return {
        "politicians": selected_pols,
        "movements": movements_map,
        "tone": tone,
        "summary_items": summary_items,
    }
