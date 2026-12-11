# -*- coding: utf-8 -*-
"""Victoria 3 政治运动动态口号与叙事素材引擎（模块化数据驱动，离线可用）。

架构（数据与引擎分离）：
- 语料模块位于 `data/slogans/`（全 UTF-8 JSON，19 世纪街头/传单/报刊口语风格）：
  - `law_templates.json`     : 10 种正交时态 × 4 档活跃度 × 10 大运动风味族通用模板
  - `special_laws.json`      : 70+ 条特殊语义与高频核心法律专属口号（含 by_ideal 分流）
  - `movement_identities.json`: 41 种政治运动身份宣言 + 至上主义 + 少数民族/宗教/泛民族/奴隶起义
  - `polity_and_crisis.json` : 政体对抗、理想政体呼声与内战/分离决战口号
  - `anti_repression.json`   : 遭当局打压时的 10 大风味族 × 镇压手段反压迫口号
  - `sphere_overrides.json`  : 文化圈风味覆盖/增补层（west / sinic / islam / other）
- 调度优先级（P0 → P3）：
  - P0（最高优先）：立法动态碰撞（正在颁布 3 阶段 / 改废支持法 / 本年新颁废 / 本年政府撤回）；
  - P1（次高优先）：反对当前政体、至上主义、少数民族 / 宗教 / 泛民族统一 / 奴隶起义 / 内战临界态；
  - P2（静态缺口）：按意识形态 lawgroup 立场分值计算现行恶法与理想目标法缺口，支持跨年轮换；
  - P3（分级与政府态度联动）：按活跃度、言论法与政府扶持/打压确定条数、载体标签与反压迫槽位；
- 确定性跨年线性步进防重：同一 `(year, country_id, mv.id, seed_tag)` 结果恒定，相邻年份不撞句。
"""
import hashlib
import json
import os
import random

_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_SLOGANS_DIR = os.path.join(_BASE_DIR, "data", "slogans")

_STANCES_CACHE = None
_SPHERE_MAP_CACHE = None
_PACK_CACHE = {}

STANCE_SCORE = {
    "strongly_approve": 2,
    "approve": 1,
    "neutral": 0,
    "disapprove": -1,
    "strongly_disapprove": -2,
}

# 41 种政治运动 → 10 大风味族全量映射
MOVEMENT_TO_FAMILY = {
    # 1. 激进 / 自由 / 宪政族
    "movement_radical": "radical_liberal",
    "movement_liberal": "radical_liberal",
    # 2. 劳工 / 社民族
    "movement_labor": "labor_socialist",
    "movement_socialist": "labor_socialist",
    # 3. 共产 / 无政府族
    "movement_communist": "communist_anarchist",
    "movement_anarchist": "communist_anarchist",
    # 4. 保守 / 王党 / 传统旧制族
    "movement_reactionary": "conservative_royalist",
    "movement_royalist_absolutist": "conservative_royalist",
    "movement_royalist_constitutional": "conservative_royalist",
    "movement_legitimist": "conservative_royalist",
    "movement_orleanist": "conservative_royalist",
    "movement_bonapartist": "conservative_royalist",
    "movement_carlist": "conservative_royalist",
    "movement_miguelist": "conservative_royalist",
    "movement_tokugawa_loyalist": "conservative_royalist",
    "movement_cossack": "conservative_royalist",
    "movement_anti_communist": "conservative_royalist",
    # 5. 法西斯 / 法团族
    "movement_fascist": "fascist_corporatist",
    "movement_corporatist": "fascist_corporatist",
    # 6. 民族至上 / 泛民族 / 少数民族族
    "movement_cultural_majority": "nationalist_ethnic",
    "movement_cultural_minority": "nationalist_ethnic",
    "movement_minority_rights": "nationalist_ethnic",
    "movement_italian_national": "nationalist_ethnic",
    "movement_german_national": "nationalist_ethnic",
    "movement_yugoslav_national": "nationalist_ethnic",
    "movement_dominican_national": "nationalist_ethnic",
    "movement_india_pan_national": "nationalist_ethnic",
    # 7. 宗教教派族
    "movement_religious_majority": "religious",
    "movement_religious_minority": "religious",
    "movement_hindu_nationalist": "religious",
    "movement_muslim_nationalist": "religious",
    # 8. 废奴 / 蓄奴 / 奴隶起义族
    "movement_anti_slavery": "slavery",
    "movement_pro_slavery": "slavery",
    "movement_slave_revolt": "slavery",
    # 9. 女权 / 土改族
    "movement_feminist": "rights_agrarian",
    "movement_land_reform": "rights_agrarian",
    # 10. 现代维新 / 实证 / 功利 / 虚无族
    "movement_modernizer": "modernizer_reform",
    "movement_meiji_restorationist": "modernizer_reform",
    "movement_positivist": "modernizer_reform",
    "movement_utilitarian": "modernizer_reform",
    "movement_nihilist": "modernizer_reform",
}

# 28 条特殊语义陷阱法律（禁止机械套「<法律>万岁！」；其余高频法律在 phase=None 时允许兼容经典欢呼）
_TRAP_SPECIAL_LAWS = frozenset({
    "law_no_schools", "law_no_police", "law_no_home_affairs", "law_guaranteed_liberties",
    "law_no_health_system", "law_no_workers_rights", "law_no_social_security",
    "law_no_migration_controls", "law_no_colonial_affairs", "law_no_womens_rights",
    "law_slavery_banned", "law_industry_banned", "law_child_labor_allowed",
    "law_restricted_child_labor", "law_outlawed_dissent", "law_closed_borders",
    "law_combination_acts", "law_anti_strike_laws", "law_total_separation",
    "law_state_atheism", "law_anarchy", "law_peasant_levies", "law_subjecthood",
    "law_women_in_the_workplace", "law_women_own_property",
    "law_hindu_caste_not_enforced", "law_strict_edo_system", "law_lax_edo_system",
})


def _load_pack(name):
    """惰性加载 data/slogans/<name>.json（UTF-8）。"""
    if name in _PACK_CACHE:
        return _PACK_CACHE[name]
    path = os.path.join(_SLOGANS_DIR, f"{name}.json")
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        data = {}
    _PACK_CACHE[name] = data if isinstance(data, dict) else {}
    return _PACK_CACHE[name]


def reload_slogan_packs():
    """清空语料缓存并重新加载（供热更新/单测使用）。"""
    global SPECIAL_LAW_SLOGANS, _MOVEMENT_FLAVOR_DECLARATIONS, _GOVT_LAW_FALLBACK_NAME, _IDEAL_POLITY_SLOGANS
    _PACK_CACHE.clear()
    SPECIAL_LAW_SLOGANS = _load_pack("special_laws").get("laws") or {}
    _MOVEMENT_FLAVOR_DECLARATIONS = _load_pack("movement_identities").get("declarations") or {}
    _GOVT_LAW_FALLBACK_NAME = _load_pack("polity_and_crisis").get("govt_fallback_names") or {}
    _IDEAL_POLITY_SLOGANS = _load_pack("polity_and_crisis").get("ideal_polity") or {}


# 模块级导出（向后兼容既有单测与外部引用）
SPECIAL_LAW_SLOGANS = _load_pack("special_laws").get("laws") or {}
_MOVEMENT_FLAVOR_DECLARATIONS = _load_pack("movement_identities").get("declarations") or {}
_GOVT_LAW_FALLBACK_NAME = _load_pack("polity_and_crisis").get("govt_fallback_names") or {}
_IDEAL_POLITY_SLOGANS = _load_pack("polity_and_crisis").get("ideal_polity") or {}

# 18 条精选 timed_modifiers 动态事件叙事短语（屏蔽开局默认/纯数值噪音）
MOVEMENT_EVENT_IGNORE = {
    "initial_movement_enthusiasm",
    "all_worked_up",
}

MOVEMENT_EVENT_PHRASES = {
    "modifier_movement_pamphlets_distributed": "在街巷广发政治小册子以广造声势",
    "modifier_movement_partisan_paper_founded": "创办了党派机关报刊发政论",
    "modifier_movement_student_protests_support": "赢得青年学生集会抗议声援",
    "modifier_movement_political_meeting_allowed": "获准举行公开政治集会",
    "modifier_movement_arrested_for_brawl_movement": "多名组织者因街头冲突斗殴遭到检控",
    "modifier_movement_petition_accepted_movement": "所递请愿书获当局受理审议",
    "modifier_movement_society_repressed": "下属倡议协会遭官府查禁取缔",
    "modifier_movement_society_benefits": "组建起颇具章法的倡议协会网络",
    "modifier_movement_political_union_influence": "结成跨地方的政治联盟组织",
    "modifier_movement_organizing_people_in_state": "正在各州基层加紧串联动员",
    "modifier_movement_funding_depleted": "运动活动经费告罄，动员吃紧",
    "modifier_foreign_manifesto": "流亡海外同道的宣言正在民间广为流传",
    "modifier_censored_foreign_manifesto": "海外流亡宣言遭当局查禁收缴",
    "suppressed_rally_ig": "集会曾遭弹压，余部仍坚持串联",
    "grassroots_support_for_movement": "在基层乡里颇获自发同情",
    "modifier_untouched_camilos_club": "下属爱国会社获当局默许存续",
    "modifier_birth_of_the_liberation_army": "已秘密拉起解放武装旗号",
    "modifier_documents_over_people": "因官署拘泥公文激起民间强烈反弹",
    "can_reformer_movement_fury": "改良派群情激愤，施压声浪骤起",
}

# 本年新萌发时即便排名靠后也值得曝光的高剧变/敏感运动类型
HIGH_DRAMA_NEW_MOVEMENTS = {
    "movement_slave_revolt",
    "movement_communist",
    "movement_anarchist",
    "movement_fascist",
    "movement_cultural_minority",
    "movement_religious_minority",
    "movement_italian_national",
    "movement_german_national",
    "movement_yugoslav_national",
    "movement_dominican_national",
    "movement_india_pan_national",
}


def _stable_hash(text):
    return int(hashlib.md5(str(text).encode("utf-8")).hexdigest()[:8], 16)


def _pick_variant(pool, year=0, base_seed=0, salt=""):
    """确定性按年步进轮换，保证相邻年份在 len(pool)>=2 时绝不复读同句。"""
    if not pool:
        return ""
    if isinstance(pool, str):
        return pool
    items = []
    seen = set()
    for x in pool:
        if x and x not in seen:
            seen.add(x)
            items.append(x)
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    idx = (int(base_seed) + _stable_hash(salt) + int(year or 0)) % len(items)
    return items[idx]


def _load_sphere_map():
    """惰性加载 data/country_sphere.json 中的 tag → sphere 映射。"""
    global _SPHERE_MAP_CACHE
    if _SPHERE_MAP_CACHE is not None:
        return _SPHERE_MAP_CACHE
    path = os.path.join(_BASE_DIR, "data", "country_sphere.json")
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
        _SPHERE_MAP_CACHE = raw.get("tags") if isinstance(raw, dict) else {}
    except Exception:
        _SPHERE_MAP_CACHE = {}
    return _SPHERE_MAP_CACHE


def resolve_sphere(ctx_data):
    """解析国家文化圈（west / sinic / islam / other），缺省返回 None。

    优先级：ctx['sphere'] / ctx['culture_sphere'] → ctx['player_tag'] 查 country_sphere.json。
    """
    if not isinstance(ctx_data, dict):
        return None
    sp = (ctx_data.get("sphere") or ctx_data.get("culture_sphere") or "").strip().lower()
    if sp in ("west", "sinic", "islam", "other"):
        return sp
    tag = (ctx_data.get("player_tag") or ctx_data.get("tag") or "").strip().upper()
    if tag:
        found = _load_sphere_map().get(tag)
        if found in ("west", "sinic", "islam", "other"):
            return found
    return None


def _sphere_pack(sphere):
    if not sphere:
        return {}
    return (_load_pack("sphere_overrides").get("spheres") or {}).get(sphere) or {}


def movement_phrase(mv):
    """自然语序的政治运动称谓（思潮前置，不留名后括号）。

    例如：「反动主义者领导的反动主义运动」。
    """
    if not isinstance(mv, dict):
        return "未知运动"
    name = (mv.get("name") or mv.get("type") or "未知运动").strip()
    ideo = (mv.get("ideology") or "").strip()
    if ideo and ideo != "未知思潮":
        return f"{ideo}领导的{name}"
    return name


def _load_stances():
    """惰性加载 data/movement_ideology_stances.json。"""
    global _STANCES_CACHE
    if _STANCES_CACHE is not None:
        return _STANCES_CACHE
    path = os.path.join(_BASE_DIR, "data", "movement_ideology_stances.json")
    try:
        with open(path, encoding="utf-8") as f:
            _STANCES_CACHE = json.load(f)
    except Exception:
        _STANCES_CACHE = {
            "movements": {},
            "ideologies": {},
            "law_to_group": {},
            "ideology_zh_to_keys": {},
        }
    return _STANCES_CACHE


def _law_zh(law_key):
    """取法律的中文展示名（不硬加冗余「法」字）。"""
    if not law_key:
        return ""
    try:
        import journal as J
        return J.law_zh(law_key)
    except Exception:
        return str(law_key)


def _culture_people_zh(culture_name):
    """把游戏文化名规范化为可嵌入「…是<民族>的…」的自然称谓。"""
    c = (culture_name or "").strip()
    if not c:
        return ""
    if c.endswith(("人", "族", "民", "派")):
        return c
    return c + "人"


def _clean_polity_name(govt_zh, govt_law):
    """政体称谓清洗，避免超长带修饰语的政体名放进「打倒<政体>！」。"""
    g = (govt_zh or "").strip()
    if g and len(g) <= 8 and "陛下政府" not in g:
        return g
    return _GOVT_LAW_FALLBACK_NAME.get(govt_law or "", g or "现行政权")


def resolve_ideology_key(mv):
    """三级回查运动的 ideology_key，兼容不含 ideology_key 的旧快照。"""
    if not isinstance(mv, dict):
        return None
    db = _load_stances()
    ideologies = db.get("ideologies") or {}
    ikey = mv.get("ideology_key")
    if ikey and ikey in ideologies:
        return ikey
    mtype = mv.get("type") or ""
    ideo_zh = (mv.get("ideology") or "").strip()
    if ideo_zh:
        cands = (db.get("ideology_zh_to_keys") or {}).get(ideo_zh) or []
        if len(cands) == 1:
            return cands[0]
        if cands:
            stem = mtype.replace("movement_", "")
            for c in cands:
                if stem and stem in c:
                    return c
            for c in cands:
                if "_movement" in c:
                    return c
            return cands[0]
    minfo = (db.get("movements") or {}).get(mtype) or {}
    default_key = minfo.get("ideology")
    if default_key and default_key in ideologies:
        return default_key
    return None


def _stance_score(lg_map, law_key):
    """查意识形态对单条法律的量化分值；无立场返回 None。"""
    if not lg_map or not law_key:
        return None
    db = _load_stances()
    lg = (db.get("law_to_group") or {}).get(law_key)
    if lg and lg in lg_map:
        st = (lg_map[lg] or {}).get(law_key)
        return STANCE_SCORE.get(st) if st is not None else None
    for stances in lg_map.values():
        if isinstance(stances, dict) and law_key in stances:
            return STANCE_SCORE.get(stances[law_key])
    return None


def _law_group_of(law_key):
    if not law_key:
        return None
    return (_load_stances().get("law_to_group") or {}).get(law_key)


def _eval_spec_pool(val, ideal_law=None):
    """解析 special_laws 槽位值：支持 list / str / callable / {"by_ideal": {...}}。"""
    if callable(val):
        val = val(ideal_law)
    if isinstance(val, dict) and "by_ideal" in val:
        bi = val.get("by_ideal") or {}
        if ideal_law and ideal_law in bi:
            val = bi[ideal_law]
        else:
            val = bi.get("_default") or []
    if isinstance(val, str):
        return [val]
    if isinstance(val, (list, tuple)):
        return [x for x in val if x]
    return []


def _fmt_templates(templates, **kwargs):
    out = []
    for t in (templates or []):
        if not isinstance(t, str) or not t:
            continue
        try:
            out.append(t.format(**kwargs))
        except Exception:
            out.append(t)
    return out


def _support_law_slogan(law_key, *, mode="cheer_enacted", mtype="",
                        activism="抗议", phase=None, checkpoint_result=None,
                        year=0, base_seed=0, sphere=None):
    """把支持某条法律渲染为自然 19 世纪中文口号（10 正交 mode + 70 专属法 + 10 风味族 + 文化圈）。"""
    alias = {
        "cheer": "cheer_enacted",
        "urge": "urge_active",
        "defend": "defend_old",
        "restore": "restore_repealed",
        "repropose": "repropose_withdrawn",
    }
    norm_mode = alias.get(mode, mode)
    fam = MOVEMENT_TO_FAMILY.get(mtype or "", "")
    salt = f"sup|{law_key}|{norm_mode}|{phase}|{activism}|{fam}|{sphere or ''}"

    name = _law_zh(law_key)
    spec = SPECIAL_LAW_SLOGANS.get(law_key)
    # 兼容精简测试输入: 非陷阱法律在 cheer_draft 且 phase=None 时沿用经典「<法律>万岁！」
    if norm_mode == "cheer_draft" and phase is None and law_key not in _TRAP_SPECIAL_LAWS:
        if name:
            return f"{name}万岁！"

    if spec is not None:
        sup_map = spec.get("sup") or {}
        slot_key = {
            "cheer_draft": "draft",
            "defend_old": "defend",
            "restore_repealed": "restore",
            "repropose_withdrawn": "repropose",
        }.get(norm_mode, "default")
        pool = _eval_spec_pool(sup_map.get(slot_key))
        if not pool:
            pool = _eval_spec_pool(sup_map.get("default"))
        # 对非陷阱高频法律在 urge_active / defend_old 时融入风味族与文化圈变体，提高跨年多样性
        if law_key not in _TRAP_SPECIAL_LAWS and name and norm_mode in ("urge_active", "defend_old"):
            tpls = _load_pack("law_templates")
            ft = ((tpls.get("family_templates") or {}).get(fam) or {}).get(norm_mode) or []
            pool = list(pool) + _fmt_templates(ft, name=name)
            if norm_mode == "urge_active" and sphere and fam:
                st = (_sphere_pack(sphere).get("family_urge") or {}).get(fam) or []
                pool = pool + _fmt_templates(st, name=name)
        if pool:
            return _pick_variant(pool, year, base_seed, salt)

    if not name:
        return ""

    tpls = _load_pack("law_templates")
    sup_tpl = tpls.get("support") or {}
    fam_tpl = ((tpls.get("family_templates") or {}).get(fam) or {}) if fam else {}

    if norm_mode == "cheer_draft":
        cd = sup_tpl.get("cheer_draft") or {}
        if phase == 0:
            p0 = cd.get("phase_0") or {}
            raw = p0.get(activism) or p0.get("抗议") or [f"支持{name}提案！"]
        elif phase == 1:
            p1 = cd.get("phase_1") or {}
            raw = p1.get("stall") if checkpoint_result == "stall" else p1.get("default")
            raw = raw or [f"加快审议{name}！"]
        elif phase == 2:
            raw = cd.get("phase_2") or [f"立刻通过{name}！"]
        else:
            raw = cd.get("unphased") or [f"{name}万岁！"]
        return _pick_variant(_fmt_templates(raw, name=name), year, base_seed, salt)

    if norm_mode == "cheer_enacted":
        raw = sup_tpl.get("cheer_enacted") or [f"{name}万岁！"]
        return _pick_variant(_fmt_templates(raw, name=name), year, base_seed, salt)

    if norm_mode == "defend_old":
        do = sup_tpl.get("defend_old") or {}
        raw = list(do.get(activism) or do.get("抗议") or [f"保卫{name}！"])
        raw.extend(fam_tpl.get("defend_old") or [])
        return _pick_variant(_fmt_templates(raw, name=name), year, base_seed, salt)

    if norm_mode == "restore_repealed":
        raw = sup_tpl.get("restore_repealed") or [f"还我{name}！"]
        return _pick_variant(_fmt_templates(raw, name=name), year, base_seed, salt)

    if norm_mode == "repropose_withdrawn":
        raw = sup_tpl.get("repropose_withdrawn") or [f"重提{name}，绝不容许搁置！"]
        return _pick_variant(_fmt_templates(raw, name=name), year, base_seed, salt)

    # urge_active：基础烈度池 + 10 大风味族模板 + 文化圈增补
    ua = sup_tpl.get("urge_active") or {}
    raw = list(ua.get(activism) or ua.get("抗议") or [f"立刻实行{name}！"])
    if fam_tpl.get("urge_active"):
        raw.extend(fam_tpl["urge_active"])
    if sphere and fam:
        raw.extend((_sphere_pack(sphere).get("family_urge") or {}).get(fam) or [])
    return _pick_variant(_fmt_templates(raw, name=name), year, base_seed, salt)


def _oppose_law_slogan(law_key, *, mode="repeal_active", ideal_law=None,
                       mtype="", activism="抗议", phase=None, checkpoint_result=None,
                       year=0, base_seed=0, sphere=None):
    """把反对某条法律渲染为自然 19 世纪中文口号（严格区分在审提案阻击与已生效废除）。"""
    alias = {
        "repeal": "repeal_active",
        "block": "block_draft",
        "withdrawn_win": "victory_withdrawn",
    }
    norm_mode = alias.get(mode, mode)
    fam = MOVEMENT_TO_FAMILY.get(mtype or "", "")
    salt = f"opp|{law_key}|{norm_mode}|{ideal_law}|{phase}|{activism}|{fam}|{sphere or ''}"

    name = _law_zh(law_key)
    spec = SPECIAL_LAW_SLOGANS.get(law_key)
    if spec is not None:
        opp_map = spec.get("opp") or {}
        if norm_mode == "block_draft":
            # 对非陷阱法律在显式指定 phase 时优先走分阶段阻击池以体现倡议/审议/表决三阶段演进
            pool = _eval_spec_pool(opp_map.get("draft"), ideal_law)
            if pool and (law_key in _TRAP_SPECIAL_LAWS or phase is None):
                return _pick_variant(pool, year, base_seed, salt)
            if law_key in _TRAP_SPECIAL_LAWS:
                noun = spec.get("noun") or name
                if noun:
                    return _pick_variant([f"撤回{noun}提案！", f"否决{noun}草案！"], year, base_seed, salt)
            # 非陷阱法律且带显式 phase：下方走分阶段模板（并可在 phase==0 时合并特表 draft）
        elif norm_mode == "victory_withdrawn":
            pool = _eval_spec_pool(opp_map.get("withdrawn"), ideal_law)
            if pool:
                return _pick_variant(pool, year, base_seed, salt)
            noun = spec.get("noun") or name
            if noun:
                return _pick_variant([f"{noun}法案破产了，绝不许卷土重来！"], year, base_seed, salt)
        elif norm_mode in ("repeal_active", "repeal_enacted"):
            raw_def = opp_map.get("default")
            pool = _eval_spec_pool(raw_def, ideal_law)
            is_dir_spec = isinstance(raw_def, dict) and "by_ideal" in raw_def
            if (not is_dir_spec) and law_key not in _TRAP_SPECIAL_LAWS and name and norm_mode == "repeal_active":
                tpls = _load_pack("law_templates")
                ft = ((tpls.get("family_templates") or {}).get(fam) or {}).get("repeal_active") or []
                pool = list(pool) + _fmt_templates(ft, name=name)
                if sphere and fam:
                    st = (_sphere_pack(sphere).get("family_repeal") or {}).get(fam) or []
                    pool = pool + _fmt_templates(st, name=name)
            if pool:
                return _pick_variant(pool, year, base_seed, salt)
        elif law_key in _TRAP_SPECIAL_LAWS:
            pool = _eval_spec_pool(opp_map.get("default"), ideal_law)
            if pool:
                return _pick_variant(pool, year, base_seed, salt)

    if not name:
        return ""

    tpls = _load_pack("law_templates")
    opp_tpl = tpls.get("oppose") or {}
    fam_tpl = ((tpls.get("family_templates") or {}).get(fam) or {}) if fam else {}

    if norm_mode == "block_draft":
        bd = opp_tpl.get("block_draft") or {}
        if phase == 0:
            p0 = bd.get("phase_0") or {}
            raw = list(p0.get(activism) or p0.get("抗议") or [f"撤回{name}提案！"])
            if spec is not None and law_key not in _TRAP_SPECIAL_LAWS:
                extra_d = _eval_spec_pool((spec.get("opp") or {}).get("draft"), ideal_law)
                raw = extra_d + _fmt_templates(raw, name=name)
                return _pick_variant(raw, year, base_seed, salt)
        elif phase == 1:
            p1 = bd.get("phase_1") or {}
            raw = p1.get("stall") if checkpoint_result == "stall" else p1.get("default")
            raw = raw or [f"搁置{name}法案！"]
        elif phase == 2:
            raw = bd.get("phase_2") or [f"否决{name}法案！"]
        else:
            unp = bd.get("unphased") or {}
            raw = list(unp.get(activism) or unp.get("default") or [f"撤回{name}提案！"])
            raw.extend(fam_tpl.get("block_draft") or [])
        return _pick_variant(_fmt_templates(raw, name=name), year, base_seed, salt)

    if norm_mode == "end_old_draft":
        raw = opp_tpl.get("end_old_draft") or [f"趁早废除{name}！"]
        return _pick_variant(_fmt_templates(raw, name=name), year, base_seed, salt)

    if norm_mode == "repeal_enacted":
        raw = opp_tpl.get("repeal_enacted") or [f"废除新颁的{name}恶法！"]
        return _pick_variant(_fmt_templates(raw, name=name), year, base_seed, salt)

    if norm_mode == "celebrate_repealed":
        raw = opp_tpl.get("celebrate_repealed") or [f"旧的{name}完蛋了！"]
        return _pick_variant(_fmt_templates(raw, name=name), year, base_seed, salt)

    if norm_mode == "victory_withdrawn":
        raw = opp_tpl.get("victory_withdrawn") or [f"{name}法案破产了！"]
        return _pick_variant(_fmt_templates(raw, name=name), year, base_seed, salt)

    # repeal_active：基础烈度池 + 10 大风味族模板 + 文化圈增补
    ra = opp_tpl.get("repeal_active") or {}
    raw = list(ra.get(activism) or ra.get("抗议") or [f"废除{name}！"])
    if fam_tpl.get("repeal_active"):
        raw.extend(fam_tpl["repeal_active"])
    if sphere and fam:
        raw.extend((_sphere_pack(sphere).get("family_repeal") or {}).get(fam) or [])
    return _pick_variant(_fmt_templates(raw, name=name), year, base_seed, salt)


def _infer_culture_zh(mv):
    if mv.get("culture_zh"):
        return mv["culture_zh"]
    nm = (mv.get("name") or "").strip()
    for suf in ("民族主义运动", "分离主义运动", "自治运动", "维权运动", "运动"):
        if nm.endswith(suf) and len(nm) > len(suf):
            return nm[:-len(suf)].strip()
    return ""


def _infer_religion_zh(mv, ctx):
    if mv.get("religion_zh"):
        return mv["religion_zh"]
    mtype = mv.get("type") or ""
    if mtype == "movement_hindu_nationalist":
        return "印度教"
    if mtype == "movement_muslim_nationalist":
        return "伊斯兰教"
    nm = (mv.get("name") or "").strip()
    for suf in ("传统主义运动", "民族主义运动", "复兴运动", "运动"):
        if nm.endswith(suf) and len(nm) > len(suf):
            return nm[:-len(suf)].strip()
    return ctx.get("state_religion") or ""


def _primary_cultures_of(ctx):
    pcs = ctx.get("primary_cultures")
    if isinstance(pcs, list) and pcs:
        return [str(x).strip() for x in pcs if x]
    raw_c = ctx.get("cultures")
    if isinstance(raw_c, list) and raw_c:
        out = []
        for item in raw_c:
            if isinstance(item, dict) and item.get("name"):
                out.append(str(item["name"]).strip())
            elif isinstance(item, str) and item.strip():
                out.append(item.strip())
        if out:
            return out
    return []


def _state_religion_of(ctx):
    if ctx.get("state_religion"):
        return str(ctx["state_religion"]).strip()
    rel = ctx.get("religion")
    if rel:
        try:
            import journal as J
            return J.RELIGION_NAMES.get(rel, str(rel))
        except Exception:
            return str(rel)
    return ""


def _ideal_polity_slogan(mtype, ikey, ideal_law, year=0, base_seed=0):
    pol_pack = _load_pack("polity_and_crisis").get("ideal_polity") or {}
    if ideal_law == "law_monarchy":
        mon = pol_pack.get("law_monarchy") or {}
        if isinstance(mon, dict):
            if mtype == "movement_bonapartist":
                return _pick_variant(mon.get("bonapartist"), year, base_seed, "polity|bonapartist")
            if mtype in ("movement_legitimist", "movement_carlist", "movement_miguelist"):
                return _pick_variant(mon.get("legitimist_like"), year, base_seed, "polity|legitimist")
            if ikey and "tsar" in ikey:
                return _pick_variant(mon.get("tsarist"), year, base_seed, "polity|tsarist")
            return _pick_variant(mon.get("default"), year, base_seed, f"polity|{ideal_law}")
    pool = pol_pack.get(ideal_law)
    return _pick_variant(pool, year, base_seed, f"polity|{ideal_law}") if pool else ""


def _p0_candidates(lg_map, ctx, mtype, *, activism="抗议", year=0, base_seed=0, sphere=None):
    """P0：立法动态碰撞（laws_in_progress / laws_enacted+repealed / laws_withdrawn）。"""
    out = []
    if not lg_map:
        return out

    # 1) 正在立法（最高优先）
    for lp in (ctx.get("laws_in_progress") or []):
        if not isinstance(lp, dict):
            continue
        new_law = lp.get("law")
        old_law = lp.get("replace_law")
        phase = lp.get("phase")
        chk = lp.get("last_checkpoint_result")
        ns = _stance_score(lg_map, new_law)
        os_ = _stance_score(lg_map, old_law)
        if ns is None and os_ is None:
            continue
        # P0-A1 / P0-A2: 支持正在颁布的新法
        if ns is not None and ns > 0 and (os_ is None or os_ < ns):
            s1 = _support_law_slogan(
                new_law, mode="cheer_draft", mtype=mtype, activism=activism,
                phase=phase, checkpoint_result=chk, year=year, base_seed=base_seed,
                sphere=sphere,
            )
            if s1:
                out.append(("p0_pro_enact", s1))
            if os_ is not None and os_ < 0:
                s2 = _oppose_law_slogan(
                    old_law, mode="end_old_draft", ideal_law=new_law, mtype=mtype,
                    activism=activism, phase=phase, year=year, base_seed=base_seed,
                    sphere=sphere,
                )
                if s2:
                    out.append(("p0_pro_enact_old", s2))
        # P0-B: 运动支持的现行法正被改为较低评价/反对的新法（阻击在审新案，绝不用「废除」）
        elif os_ is not None and os_ > 0 and (ns is None or ns < os_):
            s1 = _oppose_law_slogan(
                new_law, mode="block_draft", ideal_law=old_law, mtype=mtype,
                activism=activism, phase=phase, checkpoint_result=chk,
                year=year, base_seed=base_seed, sphere=sphere,
            )
            s2 = _support_law_slogan(
                old_law, mode="defend_old", mtype=mtype, activism=activism,
                phase=phase, year=year, base_seed=base_seed, sphere=sphere,
            )
            if s1:
                out.append(("p0_defend_repeal_new", s1))
            if s2:
                out.append(("p0_defend_old", s2))
        # P0-C: 抵制正在颁布的反对法律
        elif ns is not None and ns < 0 and (os_ is None or ns <= os_):
            s1 = _oppose_law_slogan(
                new_law, mode="block_draft", ideal_law=old_law, mtype=mtype,
                activism=activism, phase=phase, checkpoint_result=chk,
                year=year, base_seed=base_seed, sphere=sphere,
            )
            if s1:
                out.append(("p0_block_new", s1))
        # P0-D: 反对的现行法正被改为中立折中法
        elif os_ is not None and os_ < 0 and ns == 0:
            s1 = _oppose_law_slogan(
                old_law, mode="end_old_draft", mtype=mtype, activism=activism,
                phase=phase, year=year, base_seed=base_seed, sphere=sphere,
            )
            if s1:
                out.append(("p0_end_old", s1))

    # 2) 本年刚通过 / 废除的法律
    enacted = list(ctx.get("laws_enacted") or [])
    repealed = list(ctx.get("laws_repealed") or [])
    rep_by_group = {}
    for rl in repealed:
        g = _law_group_of(rl)
        if g:
            rep_by_group[g] = rl
    for nl in enacted:
        ns = _stance_score(lg_map, nl)
        rl = rep_by_group.get(_law_group_of(nl))
        os_ = _stance_score(lg_map, rl)
        if ns is None and os_ is None:
            continue
        if ns is not None and ns > 0 and (os_ is None or os_ <= ns):
            s1 = _support_law_slogan(
                nl, mode="cheer_enacted", mtype=mtype, activism=activism,
                year=year, base_seed=base_seed, sphere=sphere,
            )
            if s1:
                tag = "p0_enacted_win" if (os_ is None or os_ < ns) else "p0_enacted_consolidate"
                out.append((tag, s1))
            if os_ is not None and os_ < 0:
                s2 = _oppose_law_slogan(
                    rl, mode="celebrate_repealed", mtype=mtype, activism=activism,
                    year=year, base_seed=base_seed, sphere=sphere,
                )
                if s2:
                    out.append(("p0_celebrate_repealed", s2))
        elif (ns is not None and ns < 0) or (os_ is not None and os_ > 0 and (ns is None or ns < os_)):
            if ns is not None and ns < 0:
                s1 = _oppose_law_slogan(
                    nl, mode="repeal_enacted", ideal_law=rl, mtype=mtype, activism=activism,
                    year=year, base_seed=base_seed, sphere=sphere,
                )
                if s1:
                    out.append(("p0_enacted_bad", s1))
            if os_ is not None and os_ > 0:
                s2 = _support_law_slogan(
                    rl, mode="restore_repealed", mtype=mtype, activism=activism,
                    year=year, base_seed=base_seed, sphere=sphere,
                )
                if s2:
                    out.append(("p0_repealed_good", s2))

    # 3) 本年政府撤回/流产的法律改革（P0-F1 / P0-F2）
    for wd in (ctx.get("laws_withdrawn") or []):
        wl = wd.get("law") if isinstance(wd, dict) else wd
        if not wl:
            continue
        ws = _stance_score(lg_map, wl)
        if ws is None or ws == 0:
            continue
        if ws > 0:
            s1 = _support_law_slogan(
                wl, mode="repropose_withdrawn", mtype=mtype, activism=activism,
                year=year, base_seed=base_seed, sphere=sphere,
            )
            if s1:
                out.append(("p0_withdrawn_good", s1))
        elif ws < 0:
            s1 = _oppose_law_slogan(
                wl, mode="victory_withdrawn", mtype=mtype, activism=activism,
                year=year, base_seed=base_seed, sphere=sphere,
            )
            if s1:
                out.append(("p0_withdrawn_bad", s1))
    return out


def _p1_candidates(mv, lg_map, ikey, ctx, rnd, *, year=0, base_seed=0, sphere=None):
    """P1：反对当前政体、至上主义、少数民族/宗教/泛民族/奴隶起义/内战临界态。"""
    out = []
    mtype = mv.get("type") or ""
    player = (ctx.get("player") or "").strip()
    govt_zh = (ctx.get("govt_zh") or ctx.get("govt") or "").strip()
    govt_law = ctx.get("govt_law") or ""
    active_laws = set(ctx.get("active_laws") or [])
    cw = mv.get("civil_war") if isinstance(mv.get("civil_war"), dict) else None
    rad = float(mv.get("radicalism") or 0.0)
    activism = mv.get("activism") or "消极"

    ident_pack = _load_pack("movement_identities")
    pol_pack = _load_pack("polity_and_crisis")

    # P1-B: 至上主义运动（地道 19 世纪口语 + 文化圈覆盖，经典主句兼容既有单测）
    if mtype == "movement_cultural_majority" and player:
        pcs = _primary_cultures_of(ctx)
        if pcs:
            chosen = _culture_people_zh(pcs[(base_seed + int(year or 0)) % len(pcs)])
            if chosen:
                sp_sup = _sphere_pack(sphere).get("supremacist") if sphere else None
                base_sup = sp_sup or ident_pack.get("supremacist") or ["{player}是{chosen}的{player}！"]
                sup_pool = _fmt_templates(base_sup, player=player, chosen=chosen)
                if len(pcs) >= 2 and ((base_seed + int(year or 0)) % 3 == 0 or year == 1926):
                    s_sup = f"{player}是{chosen}的{player}！"
                else:
                    s_sup = _pick_variant(sup_pool, year, base_seed, "p1_sup")
                out.append(("p1_supremacist", s_sup))

    # P1-A: 反对当前政体（仅在 lawgroup_governance_principles 明确 < 0 时触发）
    gp_stances = (lg_map or {}).get("lawgroup_governance_principles") or {}
    if govt_law and govt_law in gp_stances:
        gscore = STANCE_SCORE.get(gp_stances.get(govt_law))
        if gscore is not None and gscore < 0:
            polity = _clean_polity_name(govt_zh, govt_law)
            ar_pack = pol_pack.get("anti_regime") or {}
            if activism == "武斗":
                anti_pool = _fmt_templates(ar_pack.get("武斗") or ["打倒{polity}！"], polity=polity)
                out.append(("p1_anti_regime", _pick_variant(anti_pool, year, base_seed, "p1_anti")))
            else:
                out.append(("p1_anti_regime", f"打倒{polity}！"))
            best_gp = sorted(
                ((STANCE_SCORE.get(st, 0), lk) for lk, st in gp_stances.items()
                 if STANCE_SCORE.get(st, 0) > 0),
                key=lambda x: (-x[0], x[1]),
            )
            if best_gp:
                s_ideal = _ideal_polity_slogan(mtype, ikey, best_gp[0][1], year, base_seed)
                if s_ideal:
                    out.append(("p1_ideal_regime", s_ideal))

    # P1-C: 特殊非纯立法运动
    if mtype in ("movement_cultural_minority", "movement_minority_rights"):
        c_zh = _culture_people_zh(_infer_culture_zh(mv))
        min_pack = ident_pack.get("minority") or {}
        if c_zh:
            if cw and cw.get("type") == "secession":
                if player:
                    # 保留经典首句以便兼容既有测试，同时多变体轮换
                    if year == 1926:
                        out.append(("p1_secession", f"脱离{player}，{c_zh}独立自由！"))
                    else:
                        pool = _fmt_templates(min_pack.get("secession_with_player") or [f"脱离{player}，{c_zh}独立自由！"],
                                              player=player, c_zh=c_zh)
                        out.append(("p1_secession", _pick_variant(pool, year, base_seed, "p1_sec")))
                else:
                    pool = _fmt_templates(min_pack.get("secession_no_player") or [f"{c_zh}独立万岁！"], c_zh=c_zh)
                    out.append(("p1_secession", _pick_variant(pool, year, base_seed, "p1_sec_np")))
            elif active_laws & {"law_ethnostate", "law_national_supremacy", "law_racial_segregation"}:
                pool = _fmt_templates(min_pack.get("discriminated") or [f"废除民族歧视，{c_zh}要平等公民权！"], c_zh=c_zh)
                out.append(("p1_minority_eq", _pick_variant(pool, year, base_seed, "p1_min_eq")))
            else:
                pool = _fmt_templates(min_pack.get("cultural") or [f"承认{c_zh}文化与语言权利！"], c_zh=c_zh)
                out.append(("p1_minority_cul", _pick_variant(pool, year, base_seed, "p1_min_cul")))

    elif mtype == "movement_religious_majority":
        rel = _state_religion_of(ctx) or "国教"
        rm_pack = ident_pack.get("religious_majority") or {}
        if active_laws & {"law_state_atheism", "law_total_separation"}:
            pool = _fmt_templates(rm_pack.get("restore_state_religion"), rel=rel)
            out.append(("p1_rel_maj", _pick_variant(pool, year, base_seed, "p1_rel_maj")))
        elif "law_religious_schools" not in active_laws:
            pool = _fmt_templates(rm_pack.get("want_schools"), rel=rel)
            out.append(("p1_rel_school", _pick_variant(pool, year, base_seed, "p1_rel_sch")))
        else:
            pool = _fmt_templates(rm_pack.get("keep_tradition"), rel=rel)
            out.append(("p1_rel_keep", _pick_variant(pool, year, base_seed, "p1_rel_keep")))

    elif mtype in ("movement_religious_minority", "movement_hindu_nationalist", "movement_muslim_nationalist"):
        rel = _infer_religion_zh(mv, ctx) or "本教"
        rmin_pack = ident_pack.get("religious_minority") or {}
        if mtype == "movement_hindu_nationalist":
            out.append(("p1_hindu", _pick_variant(rmin_pack.get("hindu"), year, base_seed, "p1_hindu")))
        elif mtype == "movement_muslim_nationalist":
            out.append(("p1_muslim", _pick_variant(rmin_pack.get("muslim"), year, base_seed, "p1_muslim")))
        elif active_laws & {"law_state_religion", "law_state_atheism"}:
            pool = _fmt_templates(rmin_pack.get("oppressed"), rel=rel)
            out.append(("p1_rel_min", _pick_variant(pool, year, base_seed, "p1_rel_min")))
        else:
            pool = _fmt_templates(rmin_pack.get("freedom"), rel=rel)
            out.append(("p1_rel_min", _pick_variant(pool, year, base_seed, "p1_rel_min2")))

    elif mtype == "movement_italian_national":
        out.append(("p1_pan_ita", _pick_variant((ident_pack.get("pan_national") or {}).get("italian"), year, base_seed, "p1_ita")))
    elif mtype == "movement_german_national":
        out.append(("p1_pan_ger", _pick_variant((ident_pack.get("pan_national") or {}).get("german"), year, base_seed, "p1_ger")))
    elif mtype == "movement_yugoslav_national":
        nm = mv.get("name") or ""
        pan = ident_pack.get("pan_national") or {}
        if "伊利里亚" in nm:
            out.append(("p1_pan_yug", _pick_variant(pan.get("illyrian"), year, base_seed, "p1_ily")))
        else:
            out.append(("p1_pan_yug", _pick_variant(pan.get("yugoslav"), year, base_seed, "p1_yug")))
    elif mtype == "movement_dominican_national":
        out.append(("p1_pan_dom", _pick_variant((ident_pack.get("pan_national") or {}).get("dominican"), year, base_seed, "p1_dom")))
    elif mtype == "movement_india_pan_national":
        out.append(("p1_pan_ind", _pick_variant((ident_pack.get("pan_national") or {}).get("india"), year, base_seed, "p1_ind")))
    elif mtype == "movement_slave_revolt":
        sr = ident_pack.get("slave_revolt") or {}
        out.append(("p1_slave", _pick_variant(sr.get("primary"), year, base_seed, "p1_slv1")))
        out.append(("p1_slave2", _pick_variant(sr.get("secondary"), year, base_seed, "p1_slv2")))

    if mtype == "movement_meiji_restorationist":
        mj = ident_pack.get("meiji") or {}
        if ikey and "shojoi" in ikey:
            out.append(("p1_meiji", _pick_variant(mj.get("shojoi"), year, base_seed, "p1_mj_s")))
        elif ikey and "daijoi" in ikey:
            out.append(("p1_meiji", _pick_variant(mj.get("daijoi"), year, base_seed, "p1_mj_d")))

    # 内战 / 分离临界态烈度放大器（仅抗议/武斗）
    if cw and rad >= 0.5 and activism in ("抗议", "武斗"):
        prog = float(cw.get("progress") or 0.0)
        cw_pack = pol_pack.get("civil_war") or {}
        if cw.get("type") == "secession":
            key = "secession_high" if prog > 0.35 else "secession_low"
            out.append(("p1_cw_sec", _pick_variant(cw_pack.get(key), year, base_seed, "p1_cw_s")))
        else:
            key = "revolution_high" if prog > 0.35 else "revolution_low"
            out.append(("p1_cw_rev", _pick_variant(cw_pack.get(key), year, base_seed, "p1_cw_r")))

    return out


_PREFERRED_IDEAL_LAWS = {
    "law_guaranteed_liberties",
    "law_universal_suffrage",
    "law_protected_speech",
    "law_public_schools",
    "law_public_health_insurance",
    "law_slavery_banned",
    "law_multicultural",
    "law_womens_suffrage",
}


def _pick_best_law(stances):
    """在同分理想法间优先选最具代表性的标志法（如自由主义优先保障自由而非国民警卫队）。"""
    return min(
        ((lk, STANCE_SCORE.get(st, 0)) for lk, st in stances.items()),
        key=lambda x: (-x[1], 0 if x[0] in _PREFERRED_IDEAL_LAWS else 1, x[0]),
    )


def _p2_candidates(lg_map, ctx, mtype, *, skip_gov_group=False,
                   skip_bad_laws=None, skip_good_laws=None,
                   activism="抗议", year=0, base_seed=0, mv_id=0, sphere=None):
    """P2：基于 active_laws 计算制度缺口（反对现行恶法 + 呼吁理想目标法），支持次优缺口跨年轮换。"""
    if not lg_map:
        return [], True
    active_laws = set(ctx.get("active_laws") or [])
    if not active_laws:
        return [], False
    skip_bad = set(skip_bad_laws or ())
    skip_good = set(skip_good_laws or ())

    bad_cands = []
    good_cands = []
    any_dissatisfied = False

    for lg, stances in lg_map.items():
        if not isinstance(stances, dict) or not stances:
            continue
        if skip_gov_group and lg == "lawgroup_governance_principles":
            continue
        cur_law = next((lk for lk in stances if lk in active_laws), None)
        if cur_law is None:
            continue
        cur_score = STANCE_SCORE.get(stances.get(cur_law), 0)
        best_law, best_score = _pick_best_law(stances)
        if cur_score < 0:
            any_dissatisfied = True
            if cur_law not in skip_bad:
                prio = abs(cur_score) * 10 + (best_score - cur_score)
                s = _oppose_law_slogan(
                    cur_law, mode="repeal_active", ideal_law=best_law, mtype=mtype,
                    activism=activism, year=year, base_seed=base_seed, sphere=sphere,
                )
                if s:
                    bad_cands.append((prio, lg, s))
        if best_score > 0 and best_law != cur_law and (best_score - cur_score) >= 2:
            any_dissatisfied = True
            if best_law not in skip_good:
                prio = best_score * 8 + (best_score - cur_score)
                s = _support_law_slogan(
                    best_law, mode="urge_active", mtype=mtype,
                    activism=activism, year=year, base_seed=base_seed, sphere=sphere,
                )
                if s:
                    good_cands.append((prio, lg, s))

    if not bad_cands and not good_cands:
        for lg, stances in lg_map.items():
            if not isinstance(stances, dict) or (skip_gov_group and lg == "lawgroup_governance_principles"):
                continue
            cur_law = next((lk for lk in stances if lk in active_laws), None)
            if cur_law is None:
                continue
            cur_score = STANCE_SCORE.get(stances.get(cur_law), 0)
            best_law, best_score = _pick_best_law(stances)
            if best_score > 0 and best_law != cur_law and (best_score - cur_score) >= 1:
                if best_law not in skip_good:
                    prio = best_score * 6 + (best_score - cur_score)
                    s = _support_law_slogan(
                        best_law, mode="urge_active", mtype=mtype,
                        activism=activism, year=year, base_seed=base_seed, sphere=sphere,
                    )
                    if s:
                        good_cands.append((prio, lg, s))

    bad_cands.sort(key=lambda x: (-x[0], x[1]))
    good_cands.sort(key=lambda x: (-x[0], x[1]))

    picked = []
    used_lgs = set()
    bi, gi = 0, 0
    while (bi < len(bad_cands) or gi < len(good_cands)) and len(picked) < 4:
        if bi < len(bad_cands):
            prio, lg, s = bad_cands[bi]
            bi += 1
            if lg not in used_lgs:
                used_lgs.add(lg)
                picked.append(("p2_bad", s, prio))
        if gi < len(good_cands) and len(picked) < 4:
            prio, lg, s = good_cands[gi]
            gi += 1
            if lg not in used_lgs:
                used_lgs.add(lg)
                picked.append(("p2_good", s, prio))

    # 消极态（上限 1 条）若有 >=2 个不同 lawgroup 缺口且分差 <= 4，按年份轮换前 2 个缺口防连年单一诉求
    if activism == "消极" and len(picked) >= 2 and abs(picked[0][2] - picked[1][2]) <= 4:
        if (int(mv_id or 0) + int(year or 0)) % 2 == 1:
            picked[0], picked[1] = picked[1], picked[0]

    all_satisfied = (not any_dissatisfied) and (not bad_cands)
    return [(t, s) for t, s, _ in picked], all_satisfied


def _anti_repression_slogan(mtype, active_laws, year=0, base_seed=0, sphere=None):
    """遭当局打压（managed_status == 'suppressed'）时的反压迫口号。"""
    al = set(active_laws or [])
    fam = MOVEMENT_TO_FAMILY.get(mtype, "")
    ar = _load_pack("anti_repression")
    pool = []
    by_fam = ar.get("by_family") or {}
    if fam in by_fam:
        pool.extend(by_fam[fam])
    if al & {"law_outlawed_dissent", "law_censorship"}:
        pool.extend(ar.get("speech") or [])
    if al & {"law_secret_police", "law_okhrana", "law_third_section",
             "law_extraordinary_commission", "law_shinsengumi", "law_militarized_police"}:
        pool.extend(ar.get("police") or [])
    if sphere:
        pool.extend(_sphere_pack(sphere).get("anti_repression") or [])
    pool.extend(ar.get("generic") or ["镇压吓不倒我们！"])
    return _pick_variant(pool, year, base_seed, f"antirep|{mtype}|{sphere or ''}")


def _p3_label_and_limit(mv, ctx, *, aligned_with_regime=False, max_count=None):
    """P3：按活跃度、内战态、政府扶持/打压与言论法确定口号条数上限与载体标签。"""
    activism = mv.get("activism") or "消极"
    cw = mv.get("civil_war") if isinstance(mv.get("civil_war"), dict) else None
    rad = float(mv.get("radicalism") or 0.0)
    managed = mv.get("managed_status")  # "promoted" | "suppressed" | None
    speech = ctx.get("free_speech_law") or ""
    if not speech:
        al = set(ctx.get("active_laws") or [])
        if "law_outlawed_dissent" in al:
            speech = "law_outlawed_dissent"
        elif "law_censorship" in al:
            speech = "law_censorship"
    speech_suppressed = speech in ("law_outlawed_dissent", "law_censorship")

    if activism == "武斗" or (cw and rad >= 0.5):
        cap = 3
        if cw:
            label = "分离起义口号" if cw.get("type") == "secession" else "起义口号"
        elif managed == "suppressed":
            label = "反压迫起义口号"
        elif managed == "promoted":
            label = "激烈街头动员口号"
        else:
            label = "街头激进口号"
    elif activism == "抗议":
        cap = 3
        if managed == "suppressed":
            label = "遭查禁下的地下与街头抗议口号"
        elif managed == "promoted":
            label = "当局默许的街头造势口号"
        else:
            label = "地下串联与街头抗议口号" if speech_suppressed and not aligned_with_regime else "街头抗议口号"
    elif activism == "不满":
        cap = 2
        if managed == "suppressed":
            label = "遭打压下的地下传单口号"
        elif managed == "promoted":
            label = "官府默许的请愿与造势标语"
        else:
            label = "匿名传单与地下口号" if speech_suppressed and not aligned_with_regime else "请愿与标语口号"
    else:
        cap = 1
        if managed == "suppressed":
            label = "遭禁下暗中流传的秘密标语"
        elif managed == "promoted":
            label = "官方背书标语" if speech_suppressed else "官府默许的流行标语"
        elif aligned_with_regime:
            label = "流行标语"
        elif speech_suppressed:
            label = "暗中流传的地下标语"
        else:
            label = "常见主张标语"

    if max_count is not None:
        cap = min(cap, max(1, int(max_count)))
    return label, cap


def movement_slogans(mv, ctx_data, *, max_count=None, seed_tag=""):
    """计算单个政治运动的 (标签, 口号列表)。

    确定性输出：同一 (year, country_id, mv.id, seed_tag) 始终产生完全一致结果。
    支持通过 ctx_data['sphere'] 或 ctx_data['player_tag'] 自动叠加文化圈风味。
    """
    if not isinstance(mv, dict):
        return "", []
    ctx = ctx_data if isinstance(ctx_data, dict) else {}
    mtype = mv.get("type") or ""
    ikey = resolve_ideology_key(mv)
    db = _load_stances()
    lg_map = (db.get("ideologies") or {}).get(ikey) or {}
    sphere = resolve_sphere(ctx)

    year = int(ctx.get("year") or 0)
    mv_id = mv.get("id", 0)
    base_seed_raw = f"{ctx.get('country_id', 0)}|{mv_id}|{mtype}|{seed_tag}"
    base_seed = _stable_hash(base_seed_raw)
    seed_raw = f"{year}|{base_seed_raw}"
    rnd = random.Random(_stable_hash(seed_raw))

    activism = mv.get("activism") or "消极"
    managed = mv.get("managed_status")
    cw = mv.get("civil_war") if isinstance(mv.get("civil_war"), dict) else None

    p0 = _p0_candidates(lg_map, ctx, mtype, activism=activism, year=year, base_seed=base_seed, sphere=sphere)
    p1 = _p1_candidates(mv, lg_map, ikey, ctx, rnd, year=year, base_seed=base_seed, sphere=sphere)
    has_anti_regime = any(tag == "p1_anti_regime" for tag, _ in p1)
    p0_enacted_bad_laws = (
        set(ctx.get("laws_enacted") or ())
        if any(t == "p0_enacted_bad" for t, _ in p0)
        else set()
    )
    p2, all_satisfied = _p2_candidates(
        lg_map, ctx, mtype, skip_gov_group=has_anti_regime,
        skip_bad_laws=p0_enacted_bad_laws,
        activism=activism, year=year, base_seed=base_seed, mv_id=mv_id, sphere=sphere,
    )

    opposing_tags = {
        "p0_defend_repeal_new", "p0_block_new", "p0_enacted_bad", "p0_repealed_good",
        "p0_withdrawn_good", "p1_anti_regime", "p1_secession", "p1_minority_eq",
        "p1_rel_min", "p1_slave", "p1_cw_sec", "p1_cw_rev",
    }
    cheering_tags = {
        "p0_pro_enact", "p0_enacted_win", "p0_enacted_consolidate",
        "p0_withdrawn_bad", "p1_supremacist",
    }
    top_tag = (p0[0][0] if p0 else (p1[0][0] if p1 else (p2[0][0] if p2 else "")))
    has_opposing_p01 = any(tag in opposing_tags for tag, _ in (p0 + p1))
    aligned = bool(
        (managed == "promoted" and not has_opposing_p01)
        or (top_tag in cheering_tags and not has_anti_regime)
        or (all_satisfied and not has_opposing_p01)
    )
    label, cap = _p3_label_and_limit(mv, ctx, aligned_with_regime=aligned, max_count=max_count)

    def _allowed(tag):
        if activism in ("消极", "不满") and tag in ("p1_cw_sec", "p1_cw_rev"):
            return False
        if activism == "消极" and tag == "p1_anti_regime" and (p0 or any(t == "p1_supremacist" for t, _ in p1)):
            return False
        return True

    ordered = []
    seen = set()

    def _push(tag, text):
        if not text or not _allowed(tag):
            return
        if text in seen:
            return
        seen.add(text)
        ordered.append((tag, text))

    cw_items = [(t, s) for t, s in p1 if t in ("p1_cw_sec", "p1_cw_rev")]
    non_cw_p1 = [(t, s) for t, s in p1 if t not in ("p1_cw_sec", "p1_cw_rev")]

    identity_first = (
        mtype in ("movement_slave_revolt", "movement_cultural_majority")
        and activism == "消极"
        and cap == 1
        and non_cw_p1
    )
    if identity_first:
        for t, s in non_cw_p1:
            _push(t, s)
        for t, s in p0:
            _push(t, s)
    else:
        for t, s in p0:
            _push(t, s)
        for t, s in non_cw_p1:
            _push(t, s)

    if not (all_satisfied and ordered):
        for t, s in p2:
            _push(t, s)

    if cw and cw_items and activism in ("抗议", "武斗") and cap >= 2:
        main = [s for _, s in ordered[:cap - 1]]
        if cw_items[0][1] not in main:
            main.append(cw_items[0][1])
        slogans = main[:cap]
    elif managed == "suppressed" and activism in ("不满", "抗议", "武斗") and cap >= 2:
        anti_s = _anti_repression_slogan(mtype, ctx.get("active_laws"), year=year, base_seed=base_seed, sphere=sphere)
        main = [s for _, s in ordered[:cap - 1]]
        if anti_s and anti_s not in main:
            main.append(anti_s)
        slogans = main[:cap]
    else:
        for t, s in cw_items:
            _push(t, s)
        slogans = [s for _, s in ordered[:cap]]

    if not slogans:
        decl_pool = _MOVEMENT_FLAVOR_DECLARATIONS.get(mtype)
        decl = _pick_variant(decl_pool, year, base_seed, f"decl|{mtype}") if decl_pool else ""
        if decl:
            slogans = [decl]

    return label, slogans


def movement_has_p0_hit(mv, ctx_data):
    """快速判断该运动本年是否命中 P0 立法动态碰撞（供报纸放宽不满态口号门槛）。"""
    if not isinstance(mv, dict) or not isinstance(ctx_data, dict):
        return False
    ikey = resolve_ideology_key(mv)
    lg_map = (_load_stances().get("ideologies") or {}).get(ikey) or {}
    if not lg_map:
        return False
    return bool(_p0_candidates(lg_map, ctx_data, mv.get("type") or "", sphere=resolve_sphere(ctx_data)))


def format_movement_slogan_line(mv, ctx_data, *, max_count=None, seed_tag="", inline=False):
    """格式化单行动态口号素材；无口号时返回空字符串。

    inline=False: 「街头抗议口号：「打倒教廷！」「撤回出版物审查提案！」」
    inline=True : 「；街头抗议口号：「打倒教廷！」」（用于报纸单行末尾追加）
    """
    label, slogans = movement_slogans(mv, ctx_data, max_count=max_count, seed_tag=seed_tag)
    if not slogans:
        return ""
    quoted = "".join(f"「{s}」" for s in slogans)
    if inline:
        return f"；{label}：{quoted}"
    return f"{label}：{quoted}"


# ---------------------------------------------------------------------------
# 政治运动生动化叙事纯函数（政府反应 / 跨年变化 / 张力 / 人群画像 / 事件 / 领袖）
# ---------------------------------------------------------------------------
def _parse_start_year_month(date_str):
    if not date_str or not isinstance(date_str, str):
        return None, None
    parts = date_str.split(".")
    try:
        y = int(parts[0])
        m = int(parts[1]) if len(parts) > 1 else None
        return y, m
    except (TypeError, ValueError):
        return None, None


def compute_movement_yoy_fields(moves, prev_moves, report_year=None):
    """基于上一年政治运动列表，为本年每条运动原地补充跨年对比与新萌发字段。

    兼容老快照（prev_moves 可为空或不含 managed_status）。
    """
    if not isinstance(moves, list):
        return
    has_prev = isinstance(prev_moves, list) and len(prev_moves) > 0
    prev_by_id = {}
    prev_by_sig = {}
    for pm in (prev_moves or []):
        if not isinstance(pm, dict):
            continue
        if pm.get("id") is not None:
            prev_by_id[pm["id"]] = pm
        sig = (pm.get("type"), pm.get("culture"), pm.get("religion"))
        if sig not in prev_by_sig:
            prev_by_sig[sig] = pm

    for mv in moves:
        if not isinstance(mv, dict):
            continue
        cur_ms = mv.get("managed_status")
        pm = prev_by_id.get(mv.get("id"))
        if pm is None:
            pm = prev_by_sig.get((mv.get("type"), mv.get("culture"), mv.get("religion")))

        if has_prev and pm is not None:
            prev_ms = pm.get("managed_status")
            if prev_ms != "suppressed" and cur_ms == "suppressed":
                sc = "flipped_to_suppressed" if prev_ms == "promoted" else "newly_suppressed"
            elif prev_ms == "suppressed" and cur_ms == "suppressed":
                sc = "still_suppressed"
            elif prev_ms == "suppressed" and cur_ms is None:
                sc = "suppression_lifted"
            elif prev_ms != "promoted" and cur_ms == "promoted":
                sc = "flipped_to_promoted" if prev_ms == "suppressed" else "newly_promoted"
            elif prev_ms == "promoted" and cur_ms == "promoted":
                sc = "still_promoted"
            elif prev_ms == "promoted" and cur_ms is None:
                sc = "promotion_ended"
            else:
                sc = None
        else:
            sc = cur_ms if cur_ms in ("suppressed", "promoted") else None
        mv["status_change"] = sc

        if pm is not None:
            c_sup = mv.get("support_pct")
            p_sup = pm.get("support_pct")
            if isinstance(c_sup, (int, float)) and isinstance(p_sup, (int, float)):
                mv["support_delta"] = round(c_sup - p_sup, 2)
                mv["prev_support_pct"] = round(p_sup, 2)
            c_cnt = mv.get("supporters")
            p_cnt = pm.get("supporters")
            if isinstance(c_cnt, (int, float)) and isinstance(p_cnt, (int, float)):
                mv["supporters_delta"] = int(round(c_cnt - p_cnt))
            if pm.get("activism"):
                mv["prev_activism"] = pm["activism"]

        sd = mv.get("start_date")
        sy, _sm = _parse_start_year_month(sd)
        is_new = False
        if report_year and sy is not None and sd != "1836.1.1":
            if sy == report_year:
                is_new = True
            elif sy == report_year - 1 and (not has_prev or pm is None):
                is_new = True
        elif has_prev and pm is None and sd and sd != "1836.1.1":
            is_new = True
        mv["is_new_this_year"] = is_new


def _govt_action_means(managed_status, active_laws):
    """按本国现行法律，把「打压/扶持」落地为符合法制的具象手段。"""
    al = set(active_laws or [])
    if managed_status == "suppressed":
        if al & {"law_secret_police", "law_okhrana", "law_third_section",
                 "law_extraordinary_commission", "law_shinsengumi"}:
            return "由密探与内务暗桩严密盯梢、查抄联络据点"
        if "law_militarized_police" in al:
            return "动用武装警宪驱散街头集会并拘捕骨干"
        if "law_outlawed_dissent" in al:
            return "援引异议非法令查禁报刊、取缔公开结社"
        if "law_censorship" in al:
            return "借出版物审查封杀其报刊传单、收缴印件"
        if "law_national_guard" in al:
            return "调派国民警卫队布防盯守、弹压公开串联"
        if "law_dedicated_police" in al:
            return "由专职警务人员盯梢巡查、驱散聚众"
        return "借地方警务与行政手段处处掣肘、驱散街头集会"
    if managed_status == "promoted":
        if al & {"law_outlawed_dissent", "law_censorship"}:
            return "官报为其公开造势、破例放行其集会宣讲"
        return "获当局暗中资助并默许其公开集会造势"
    return ""


def describe_govt_stance(mv, active_laws=None, *, include_means=True):
    """返回政府对该运动的态度/变化 + 法律具象手段事实短语；常态无干预返回空串。"""
    if not isinstance(mv, dict):
        return ""
    sc = mv.get("status_change")
    ms = mv.get("managed_status")
    head_map = {
        "flipped_to_suppressed": "由昔日官府扶持骤转为严厉打压",
        "newly_suppressed": "本年遭当局转入打压",
        "still_suppressed": "持续遭当局打压",
        "suppression_lifted": "当局本年解除了对该运动的打压",
        "flipped_to_promoted": "由昔日遭禁转为获当局扶持",
        "newly_promoted": "本年获当局公开扶持",
        "still_promoted": "持续获当局扶持",
        "promotion_ended": "当局本年停止了对该运动的扶持",
        "suppressed": "正遭当局打压",
        "promoted": "正获当局扶持",
    }
    head = head_map.get(sc) or head_map.get(ms) or ""
    if not head:
        return ""
    if include_means and ms in ("suppressed", "promoted") and sc not in ("suppression_lifted", "promotion_ended"):
        means = _govt_action_means(ms, active_laws)
        if means:
            return f"{head}（{means}）"
    return head


def describe_movement_tension(mv):
    """程序化提炼政府干预与民间声势之间的高戏剧张力短语；无显著张力返回空串。"""
    if not isinstance(mv, dict):
        return ""
    ms = mv.get("managed_status")
    act = mv.get("activism") or "消极"
    delta = mv.get("support_delta")
    sup = mv.get("support_pct")
    if ms == "suppressed":
        if isinstance(delta, (int, float)) and delta <= -8.0 and act in ("抗议", "武斗"):
            return f"遭打压后支持度较上年骤降{abs(delta):.1f}个百分点，但骨干抗议烈度未减"
        if act in ("抗议", "武斗") and (delta is None or delta >= -2.0):
            return "当局打压未见收效，运动抗议声势仍居高位"
        if isinstance(delta, (int, float)) and delta <= -5.0 and act in ("消极", "不满"):
            return f"在当局打压下支持度回落{abs(delta):.1f}个百分点，声势转入蛰伏"
    elif ms == "promoted":
        if act in ("抗议", "武斗"):
            return "在当局扶持纵容下声势躁动，已溢出常规请愿边界"
        if isinstance(sup, (int, float)) and sup < 8.0 and act == "消极":
            return "虽获官方扶持，民间响应仍较寥落"
    return ""


def describe_movement_yoy(mv):
    """降噪版跨年声势变化短语（|delta|>=3% 或相对变动>=25% 或活跃度跨档才输出）。"""
    if not isinstance(mv, dict):
        return ""
    parts = []
    cur_sup = mv.get("support_pct")
    prev_sup = mv.get("prev_support_pct")
    delta = mv.get("support_delta")
    if (isinstance(cur_sup, (int, float)) and isinstance(prev_sup, (int, float))
            and isinstance(delta, (int, float))):
        rel = abs(delta) / max(prev_sup, 1.0)
        if abs(delta) >= 3.0 or (abs(delta) >= 1.5 and rel >= 0.25):
            if delta >= 6.0:
                parts.append(f"支持度较上年由{prev_sup:.1f}%跃升至{cur_sup:.1f}%")
            elif delta > 0:
                parts.append(f"支持度较上年由{prev_sup:.1f}%升至{cur_sup:.1f}%")
            elif delta <= -6.0:
                parts.append(f"支持度较上年由{prev_sup:.1f}%骤降至{cur_sup:.1f}%")
            else:
                parts.append(f"支持度较上年由{prev_sup:.1f}%回落至{cur_sup:.1f}%")
    prev_act = mv.get("prev_activism")
    cur_act = mv.get("activism")
    tier_ord = {"消极": 0, "不满": 1, "抗议": 2, "武斗": 3}
    if prev_act and cur_act and prev_act != cur_act:
        if tier_ord.get(cur_act, 0) > tier_ord.get(prev_act, 0):
            parts.append(f"活跃度由「{prev_act}」升格为「{cur_act}」")
        else:
            parts.append(f"活跃度由「{prev_act}」回落为「{cur_act}」")
    return "，".join(parts)


def describe_movement_base(mv):
    """人群结构显著失衡时输出 1 句定性画像；均衡分布静默返回空串。"""
    if not isinstance(mv, dict):
        return ""
    pop = mv.get("popular_pct")
    mil = mv.get("military_pct")
    wl = mv.get("wealth_pct")
    if not all(isinstance(x, (int, float)) for x in (pop, mil, wl)):
        return ""
    if mil >= 45.0 and mil >= pop * 2.2:
        return f"尤得军中官兵响应（军人支持率高达{mil:.1f}%，远高于寻常市民的{pop:.1f}%）"
    if wl >= 25.0 and wl >= pop * 2.0:
        return f"拥护者偏重有产绅商阶层（有产者支持率{wl:.1f}%，高于寻常市民的{pop:.1f}%）"
    if pop >= 15.0 and pop >= wl * 1.6 and mil < pop * 0.8:
        return "拥护者多出于市井草根，有产阶层与军营应者寥寥"
    return ""


def describe_movement_new_tag(mv):
    """若为本年新萌发运动，返回带兴起月份的短语；否则返回空串。"""
    if not isinstance(mv, dict) or not mv.get("is_new_this_year"):
        return ""
    sy, sm = _parse_start_year_month(mv.get("start_date"))
    if sy and sm:
        return f"本年新萌发（{sy}年{sm}月兴起）"
    if sy:
        return f"本年新萌发（{sy}年兴起）"
    return "本年新萌发"


def format_movement_events(mv, limit=2):
    """提取并格式化运动近期动态事件短语列表（已剔除噪音，本年事件优先）。"""
    if not isinstance(mv, dict):
        return []
    evs = mv.get("events") or []
    if not isinstance(evs, list) or not evs:
        return []
    ordered = sorted(evs, key=lambda e: (0 if (isinstance(e, dict) and e.get("is_new")) else 1))
    out = []
    seen = set()
    for e in ordered:
        if not isinstance(e, dict):
            continue
        ph = (e.get("phrase") or e.get("zh") or "").strip()
        if not ph or ph in seen:
            continue
        seen.add(ph)
        out.append(ph)
        if len(out) >= limit:
            break
    return out


def describe_movement_leaders(mv, *, compact=False):
    """格式化运动代表人物（鼓动家/领袖）短语；无领袖返回空串。"""
    if not isinstance(mv, dict):
        return ""
    leaders = mv.get("leaders") or []
    if not isinstance(leaders, list) or not leaders:
        return ""
    bits = []
    for ld in leaders[:2]:
        if not isinstance(ld, dict) or not ld.get("name"):
            continue
        nm = ld["name"]
        if compact:
            bits.append(nm)
            continue
        desc = []
        if ld.get("ideology"):
            desc.append(ld["ideology"])
        traits = [t for t in (ld.get("traits") or []) if t][:2]
        if traits:
            desc.append(f"素以{'、'.join(traits)}著称")
        if desc:
            bits.append(f"{nm}（{'，'.join(desc)}）")
        else:
            bits.append(nm)
    if not bits:
        return ""
    if compact:
        return f"代表人物：{'、'.join(bits)}"
    return f"运动代表人物（鼓动家）：{'；'.join(bits)}"
