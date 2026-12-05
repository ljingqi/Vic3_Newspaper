# -*- coding: utf-8 -*-
"""Victoria 3 政治运动动态口号引擎（程序确定性生成，离线可用）。

设计依据见 `docs/调研_政治运动动态口号体系.md`：
- P0（最高优先）：立法动态碰撞（正在颁布 / 改废支持法 / 本年新颁废 / 本年政府撤回）
- P1（次高优先）：反对当前政体（打倒<政体>！）、至上主义（<国名>是<主体民族人>的<国名>！）、
                  少数民族 / 宗教多数少数 / 泛民族统一 / 奴隶起义 / 内战临界态
- P2（静态缺口）：按意识形态 lawgroup 立场分值计算现行恶法与理想目标法缺口
- P3（分级控制）：按活跃度（消极/不满/抗议/武斗）与言论法控制条数与载体标签
- 防错层：26 条否定制与特殊语义法律自然口号映射，覆盖全部 41 种政治运动。
"""
import hashlib
import json
import os
import random
import re

_STANCES_CACHE = None

STANCE_SCORE = {
    "strongly_approve": 2,
    "approve": 1,
    "neutral": 0,
    "disapprove": -1,
    "strongly_disapprove": -2,
}

# 26 条否定制与特殊语义法律的自然口号映射
# 值格式: (support_slogan, oppose_slogan_or_callable)
# callable 签名: (ideal_law_key) -> str
SPECIAL_LAW_SLOGANS = {
    "law_no_schools": (
        "教育归于民间，勿由官府包办！",
        "广开学堂，国民要有学上！",
    ),
    "law_no_police": (
        "解散警察，不需要警棍与牢狱！",
        "设立警务，整顿地方治安！",
    ),
    "law_no_home_affairs": (
        "裁撤内务秘探，还民以安宁！",
        "设立内务机构，严防动乱！",
    ),
    "law_no_health_system": (
        "反对官办医政，减少摊派！",
        "兴办公共医疗，救治病弱百姓！",
    ),
    "law_no_workers_rights": (
        "反对官府干涉工坊雇佣！",
        "立劳工法，保障工人权益！",
    ),
    "law_no_social_security": (
        "削减官办救济，反对养懒！",
        "建立社会保障，老有所养！",
    ),
    "law_no_migration_controls": (
        "开放国门，自由迁徙！",
        "严控外来移民，守住国门！",
    ),
    "law_no_colonial_affairs": (
        "停止海外殖民扩张！",
        "开拓海外殖民，扬威域外！",
    ),
    "law_no_womens_rights": (
        "恪守家庭伦常，维系传统礼法！",
        "废除法定监护，还妇女独立人格！",
    ),
    "law_slavery_banned": (
        "彻底禁止蓄奴，还人以自由！",
        "恢复蓄奴权，保卫庄园传统！",
    ),
    "law_industry_banned": (
        "抵制机器工厂，回归田园农耕！",
        "破除禁工令，兴办实业机器！",
    ),
    "law_child_labor_allowed": (
        "维持工坊自由雇工！",
        "禁止童工，送孩子进学堂！",
    ),
    "law_restricted_child_labor": (
        "严限童工，护佑孩童！",
        lambda ideal: (
            "不止限制童工，要实行义务小学！"
            if ideal == "law_compulsory_primary_school"
            else "取消用工限制！"
        ),
    ),
    "law_outlawed_dissent": (
        "严禁逆党异端，肃清一切异议！",
        "废除言禁，言论无罪！",
    ),
    "law_closed_borders": (
        "封锁国门，严守疆界！",
        "重开国门，废除闭关锁国！",
    ),
    "law_combination_acts": (
        "严禁私结工党，维护工坊秩序！",
        "废除禁结社恶法，还工人组织工会权！",
    ),
    "law_anti_strike_laws": (
        "严禁罢工怠工，保障生产秩序！",
        "废除反罢工法，罢工无罪！",
    ),
    "law_total_separation": (
        "政教完全分离！",
        "反对政教分离，护持国教圣统！",
    ),
    "law_state_atheism": (
        "破除神权迷信，科学理性万岁！",
        "反对国家无神论，保卫信仰！",
    ),
    "law_anarchy": (
        "打碎国家机器，公社自治万岁！",
        "反对无政府暴乱，保卫国家秩序！",
    ),
    "law_peasant_levies": (
        "恪守旧制兵役，勿弃祖宗军法！",
        "废除农兵征召，建设近代新军！",
    ),
    "law_subjecthood": (
        "天下皆为王臣，忠于陛下！",
        "不做顺民臣民，要做平等公民！",
    ),
    "law_women_in_the_workplace": (
        "妇女走出家门，平等就业！",
        lambda ideal: (
            "不止就业，更要妇女选举权！"
            if ideal == "law_womens_suffrage"
            else "妇女当回归家庭！"
        ),
    ),
    "law_women_own_property": (
        "承认妇女财产权！",
        lambda ideal: (
            "不止财产权，要彻底的男女平权！"
            if ideal == "law_womens_suffrage"
            else "恪守旧制家法！"
        ),
    ),
    "law_hindu_caste_not_enforced": (
        "破除种姓樊篱，众生平等！",
        "重申种姓圣序，勿毁古法！",
    ),
    "law_strict_edo_system": (
        "严明士农工商，恪守旧格！",
        "废除门第枷锁，四民平等！",
    ),
    "law_lax_edo_system": (
        "打破门第等级，四民平等！",
        "整肃纲纪，不可废弛等级！",
    ),
}

_GOVT_LAW_FALLBACK_NAME = {
    "law_monarchy": "君主专制",
    "law_social_monarchy": "君主专制",
    "law_theocracy": "神权统治",
    "law_corporate_state": "法团专制",
    "law_council_republic": "委员会政权",
    "law_presidential_republic": "腐朽共和政府",
    "law_parliamentary_republic": "腐朽共和政府",
    "law_chiefdom": "旧酋邦体制",
}

_IDEAL_POLITY_SLOGANS = {
    "law_monarchy": "拥立君主，恢复君主制！",
    "law_social_monarchy": "君民共治，社会君主制万岁！",
    "law_parliamentary_republic": "建立议会共和！",
    "law_presidential_republic": "建立共和国，共和万岁！",
    "law_council_republic": "一切权力归委员会！",
    "law_corporate_state": "建立法团国家，重塑国家秩序！",
    "law_theocracy": "回归圣统，以神圣律法治国！",
}

# 41 种政治运动归入 10 族后的专属风味口号（兜底与身份宣言）
_MOVEMENT_FLAVOR_DECLARATIONS = {
    "movement_radical": "实行宪政共和，还政于公民！",
    "movement_liberal": "恪守宪政法治，保障公民自由！",
    "movement_labor": "保障劳动者权利，工友团结起来！",
    "movement_socialist": "劳动者当家作主，建设公正社会！",
    "movement_communist": "一切权力归委员会，无产者联合起来！",
    "movement_anarchist": "打碎国家机器，公社自由联合！",
    "movement_reactionary": "恪守祖宗法度，抵制激进乱政！",
    "movement_royalist_absolutist": "国王万岁，恢复正统王权！",
    "movement_royalist_constitutional": "拥戴立宪王权，维系国家秩序！",
    "movement_legitimist": "还我正统王权，复兴旧朝法统！",
    "movement_orleanist": "宪政王权与自由商贸万岁！",
    "movement_bonapartist": "重振帝国荣光，皇帝万岁！",
    "movement_carlist": "上帝、祖国与正统国王万岁！",
    "movement_miguelist": "护持正统王位与祖宗旧制！",
    "movement_tokugawa_loyalist": "护持幕府公仪，严明旧格！",
    "movement_cossack": "保卫自由哥萨克土地与旧例！",
    "movement_anti_communist": "保卫私有财产，粉碎赤色阴谋！",
    "movement_fascist": "一切为了国家，建立铁腕秩序！",
    "movement_corporatist": "劳资协和，共筑法团秩序！",
    "movement_cultural_majority": "守住国门，维护主体民族主导地位！",
    "movement_cultural_minority": "废除民族歧视，保障少数民族平等权利！",
    "movement_minority_rights": "民族平等，保障各族公民权！",
    "movement_anti_slavery": "彻底禁止蓄奴，人人皆为自由身！",
    "movement_pro_slavery": "保卫蓄奴传统与庄园生计！",
    "movement_slave_revolt": "砸碎铁链，宁死不为奴！",
    "movement_feminist": "妇女也要选票，男女平权万岁！",
    "movement_land_reform": "耕者有其田，废除重赋与农奴！",
    "movement_modernizer": "富国强兵，兴办实业与近代新军！",
    "movement_meiji_restorationist": "尊王维新，变革旧制图强！",
    "movement_positivist": "秩序与进步，以理性科学治国！",
    "movement_utilitarian": "以实用立法增进国民福祉！",
    "movement_nihilist": "推翻一切旧偶像，彻底革新！",
}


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
    path = os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "data",
        "movement_ideology_stances.json",
    )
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
    # 1) 新快照直接存储的 ideology_key
    ikey = mv.get("ideology_key")
    if ikey and ikey in ideologies:
        return ikey
    mtype = mv.get("type") or ""
    ideo_zh = (mv.get("ideology") or "").strip()
    # 2) 按本地化中文思潮名反查，并按 mtype 关键词优选（精准区分动态变体如国有社会主义者）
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
    # 3) 兜底取该运动类型的默认意识形态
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


def _support_law_slogan(law_key, *, mode="cheer", mtype=""):
    """把支持某条法律渲染为自然中文口号（先查 26 条特殊语义表）。"""
    spec = SPECIAL_LAW_SLOGANS.get(law_key)
    if spec is not None:
        sup = spec[0]
        return sup() if callable(sup) else sup
    name = _law_zh(law_key)
    if not name:
        return ""
    if mode == "cheer":
        return f"{name}万岁！"
    if mode == "urge":
        return f"立刻实行{name}！"
    if mode == "defend":
        return f"保卫{name}！"
    if mode == "restore":
        return f"还我{name}！"
    if mode == "repropose":
        return f"重提{name}，绝不容许搁置！"
    return f"实行{name}！"


def _oppose_law_slogan(law_key, *, mode="repeal", ideal_law=None):
    """把反对某条法律渲染为自然中文口号（先查 26 条特殊语义表）。"""
    spec = SPECIAL_LAW_SLOGANS.get(law_key)
    if spec is not None:
        opp = spec[1]
        return opp(ideal_law) if callable(opp) else opp
    name = _law_zh(law_key)
    if not name:
        return ""
    if mode == "repeal":
        return f"废除{name}！"
    if mode == "block":
        return f"反对{name}！"
    if mode == "withdrawn_win":
        return f"{name}已告破产，绝不许卷土重来！"
    return f"废除{name}！"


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
    # 兼容 snap 结构: snap["cultures"] = [{"name": ..., ...}]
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


def _ideal_polity_slogan(mtype, ikey, ideal_law):
    if ideal_law == "law_monarchy":
        if mtype == "movement_bonapartist":
            return "重振帝国荣光，皇帝万岁！"
        if mtype in ("movement_legitimist", "movement_carlist", "movement_miguelist"):
            return "还我正统王权！"
        if ikey and "tsar" in ikey:
            return "沙皇万岁！"
        return "拥立君主，国王万岁！"
    return _IDEAL_POLITY_SLOGANS.get(ideal_law, "")


def _p0_candidates(lg_map, ctx, mtype):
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
        ns = _stance_score(lg_map, new_law)
        os_ = _stance_score(lg_map, old_law)
        if ns is None and os_ is None:
            continue
        # P0-A1 / P0-A2: 支持正在颁布的新法
        if ns is not None and ns > 0 and (os_ is None or os_ < ns):
            s1 = _support_law_slogan(new_law, mode="cheer", mtype=mtype)
            if s1:
                out.append(("p0_pro_enact", s1))
            if os_ is not None and os_ < 0:
                s2 = _oppose_law_slogan(old_law, mode="repeal", ideal_law=new_law)
                if s2:
                    out.append(("p0_pro_enact_old", s2))
        # P0-B: 运动支持的现行法正被改为较低评价/反对的新法
        elif os_ is not None and os_ > 0 and (ns is None or ns < os_):
            s1 = _oppose_law_slogan(new_law, mode="repeal", ideal_law=old_law)
            s2 = _support_law_slogan(old_law, mode="defend", mtype=mtype)
            if s1:
                out.append(("p0_defend_repeal_new", s1))
            if s2:
                out.append(("p0_defend_old", s2))
        # P0-C: 抵制正在颁布的反对法律
        elif ns is not None and ns < 0 and (os_ is None or ns <= os_):
            s1 = _oppose_law_slogan(new_law, mode="block")
            if s1:
                out.append(("p0_block_new", s1))
        # P0-D: 反对的现行法正被改为中立折中法
        elif os_ is not None and os_ < 0 and ns == 0:
            s1 = _oppose_law_slogan(old_law, mode="repeal")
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
        # P0-E1: 刚通过运动支持的法律
        if ns is not None and ns > 0 and (os_ is None or os_ < ns):
            s1 = _support_law_slogan(nl, mode="cheer", mtype=mtype)
            if s1:
                out.append(("p0_enacted_win", s1))
        # P0-E2: 刚通过反对法或废除支持法
        elif (ns is not None and ns < 0) or (os_ is not None and os_ > 0 and (ns is None or ns < os_)):
            if ns is not None and ns < 0:
                s1 = _oppose_law_slogan(nl, mode="repeal", ideal_law=rl)
                if s1:
                    out.append(("p0_enacted_bad", s1))
            if os_ is not None and os_ > 0:
                s2 = _support_law_slogan(rl, mode="restore", mtype=mtype)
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
            s1 = _support_law_slogan(wl, mode="repropose", mtype=mtype)
            if s1:
                out.append(("p0_withdrawn_good", s1))
        elif ws < 0:
            s1 = _oppose_law_slogan(wl, mode="withdrawn_win")
            if s1:
                out.append(("p0_withdrawn_bad", s1))
    return out


def _p1_candidates(mv, lg_map, ikey, ctx, rnd):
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

    # P1-B: 至上主义运动（优先核心标识口号）
    if mtype == "movement_cultural_majority" and player:
        pcs = _primary_cultures_of(ctx)
        if pcs:
            chosen = _culture_people_zh(rnd.choice(pcs))
            if chosen:
                out.append(("p1_supremacist", f"{player}是{chosen}的{player}！"))

    # P1-A: 反对当前政体（仅在 lawgroup_governance_principles 明确 < 0 时触发）
    gp_stances = (lg_map or {}).get("lawgroup_governance_principles") or {}
    if govt_law and govt_law in gp_stances:
        gscore = STANCE_SCORE.get(gp_stances.get(govt_law))
        if gscore is not None and gscore < 0:
            polity = _clean_polity_name(govt_zh, govt_law)
            out.append(("p1_anti_regime", f"打倒{polity}！"))
            # 找理想政体法补强
            best_gp = sorted(
                ((STANCE_SCORE.get(st, 0), lk) for lk, st in gp_stances.items()
                 if STANCE_SCORE.get(st, 0) > 0),
                key=lambda x: (-x[0], x[1]),
            )
            if best_gp:
                s_ideal = _ideal_polity_slogan(mtype, ikey, best_gp[0][1])
                if s_ideal:
                    out.append(("p1_ideal_regime", s_ideal))

    # P1-C: 特殊非纯立法运动
    if mtype in ("movement_cultural_minority", "movement_minority_rights"):
        c_zh = _culture_people_zh(_infer_culture_zh(mv))
        if c_zh:
            if cw and cw.get("type") == "secession":
                if player:
                    out.append(("p1_secession", f"脱离{player}，{c_zh}独立自由！"))
                else:
                    out.append(("p1_secession", f"{c_zh}独立万岁！"))
            elif active_laws & {"law_ethnostate", "law_national_supremacy", "law_racial_segregation"}:
                out.append(("p1_minority_eq", f"废除民族歧视，{c_zh}要平等公民权！"))
            else:
                out.append(("p1_minority_cul", f"承认{c_zh}文化与语言权利！"))

    elif mtype == "movement_religious_majority":
        rel = _state_religion_of(ctx) or "国教"
        if active_laws & {"law_state_atheism", "law_total_separation"}:
            out.append(("p1_rel_maj", f"保卫{rel}信仰，恢复国教地位！"))
        elif "law_religious_schools" not in active_laws:
            out.append(("p1_rel_school", f"兴办教会学堂，以{rel}教义教化国民！"))
        else:
            out.append(("p1_rel_keep", f"恪守{rel}传统，护持礼法！"))

    elif mtype in ("movement_religious_minority", "movement_hindu_nationalist", "movement_muslim_nationalist"):
        rel = _infer_religion_zh(mv, ctx) or "本教"
        if mtype == "movement_hindu_nationalist":
            out.append(("p1_hindu", "护持印度教传统，还印度教社群以尊严！"))
        elif mtype == "movement_muslim_nationalist":
            out.append(("p1_muslim", "保障穆斯林社群自治与信仰尊严！"))
        elif active_laws & {"law_state_religion", "law_state_atheism"}:
            out.append(("p1_rel_min", f"废除宗教压迫，保障{rel}信众平等权利！"))
        else:
            out.append(("p1_rel_min", f"政教分离，保障{rel}信仰自由！"))

    elif mtype == "movement_italian_national":
        out.append(("p1_pan_ita", "驱逐外侮，建立自由统一的意大利！"))
    elif mtype == "movement_german_national":
        out.append(("p1_pan_ger", "破除邦国割据，建立统一自由的德意志！"))
    elif mtype == "movement_yugoslav_national":
        nm = mv.get("name") or ""
        if "伊利里亚" in nm:
            out.append(("p1_pan_yug", "挣脱异邦枷锁，统一伊利里亚各族！"))
        else:
            out.append(("p1_pan_yug", "南斯拉夫各族联合起来，建立统一国家！"))
    elif mtype == "movement_dominican_national":
        out.append(("p1_pan_dom", "多米尼加独立统一万岁！"))
    elif mtype == "movement_india_pan_national":
        out.append(("p1_pan_ind", "印度归印度人自己治理，还我主权！"))
    elif mtype == "movement_slave_revolt":
        out.append(("p1_slave", "砸碎铁链，宁死不为奴！"))
        out.append(("p1_slave2", "焚毁契约，解放一切奴隶！"))

    # 维新派按 ideology_key 区分攘夷(shojoi)与开国(daijoi)
    if mtype == "movement_meiji_restorationist":
        if ikey and "shojoi" in ikey:
            out.append(("p1_meiji", "尊王攘夷，整顿新军，严守国门！"))
        elif ikey and "daijoi" in ikey:
            out.append(("p1_meiji", "殖产兴业，变法维新，打破等级旧格！"))

    # 内战 / 分离临界态烈度放大器（仅抗议/武斗）
    if cw and rad >= 0.5 and activism in ("抗议", "武斗"):
        prog = float(cw.get("progress") or 0.0)
        if cw.get("type") == "secession":
            if prog > 0.35:
                out.append(("p1_cw_sec", "宁为自由战死，绝不做顺民！"))
            else:
                out.append(("p1_cw_sec", "我们要自治，绝不屈服！"))
        else:
            if prog > 0.35:
                out.append(("p1_cw_rev", "推翻旧政权，用枪杆子改写国法！"))
            else:
                out.append(("p1_cw_rev", "武装起来，决不退让！"))

    return out


def _p2_candidates(lg_map, ctx, mtype, *, skip_gov_group=False):
    """P2：基于 active_laws 计算制度缺口（反对现行恶法 + 呼吁理想目标法）。"""
    if not lg_map:
        return [], True
    active_laws = set(ctx.get("active_laws") or [])
    if not active_laws:
        return [], False

    bad_cands = []   # (prio, lg, slogan)
    good_cands = []  # (prio, lg, slogan)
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
        best_law, best_score = max(
            ((lk, STANCE_SCORE.get(st, 0)) for lk, st in stances.items()),
            key=lambda x: (x[1], x[0]),
        )
        if cur_score < 0:
            any_dissatisfied = True
            prio = abs(cur_score) * 10 + (best_score - cur_score)
            s = _oppose_law_slogan(cur_law, mode="repeal", ideal_law=best_law)
            if s:
                bad_cands.append((prio, lg, s))
        if best_score > 0 and best_law != cur_law and (best_score - cur_score) >= 2:
            any_dissatisfied = True
            prio = best_score * 8 + (best_score - cur_score)
            s = _support_law_slogan(best_law, mode="urge", mtype=mtype)
            if s:
                good_cands.append((prio, lg, s))

    # 若无明显恶法或 gap>=2，但存在 gap==1 的更理想目标（非全满意），补 1 条温和理想呼吁
    if not bad_cands and not good_cands:
        for lg, stances in lg_map.items():
            if not isinstance(stances, dict) or (skip_gov_group and lg == "lawgroup_governance_principles"):
                continue
            cur_law = next((lk for lk in stances if lk in active_laws), None)
            if cur_law is None:
                continue
            cur_score = STANCE_SCORE.get(stances.get(cur_law), 0)
            best_law, best_score = max(
                ((lk, STANCE_SCORE.get(st, 0)) for lk, st in stances.items()),
                key=lambda x: (x[1], x[0]),
            )
            if best_score > 0 and best_law != cur_law and (best_score - cur_score) >= 1:
                prio = best_score * 6 + (best_score - cur_score)
                s = _support_law_slogan(best_law, mode="urge", mtype=mtype)
                if s:
                    good_cands.append((prio, lg, s))

    bad_cands.sort(key=lambda x: (-x[0], x[1]))
    good_cands.sort(key=lambda x: (-x[0], x[1]))

    picked = []
    used_lgs = set()
    # 交替挑选「破旧」与「立新」，同一 lawgroup 至多一条
    bi, gi = 0, 0
    while (bi < len(bad_cands) or gi < len(good_cands)) and len(picked) < 4:
        if bi < len(bad_cands):
            _, lg, s = bad_cands[bi]
            bi += 1
            if lg not in used_lgs:
                used_lgs.add(lg)
                picked.append(("p2_bad", s))
        if gi < len(good_cands) and len(picked) < 4:
            _, lg, s = good_cands[gi]
            gi += 1
            if lg not in used_lgs:
                used_lgs.add(lg)
                picked.append(("p2_good", s))

    all_satisfied = (not any_dissatisfied) and (not bad_cands)
    return picked, all_satisfied


def _p3_label_and_limit(mv, ctx, *, aligned_with_regime=False, max_count=None):
    """P3：按活跃度、内战态与言论法确定口号条数上限与载体标签。"""
    activism = mv.get("activism") or "消极"
    cw = mv.get("civil_war") if isinstance(mv.get("civil_war"), dict) else None
    rad = float(mv.get("radicalism") or 0.0)
    speech = ctx.get("free_speech_law") or ""
    if not speech:
        al = set(ctx.get("active_laws") or [])
        if "law_outlawed_dissent" in al:
            speech = "law_outlawed_dissent"
        elif "law_censorship" in al:
            speech = "law_censorship"
    suppressed = speech in ("law_outlawed_dissent", "law_censorship")

    if activism == "武斗" or (cw and rad >= 0.5):
        cap = 3
        if cw:
            label = "分离起义口号" if cw.get("type") == "secession" else "起义口号"
        else:
            label = "街头激进口号"
    elif activism == "抗议":
        cap = 3
        label = "地下串联与街头抗议口号" if suppressed and not aligned_with_regime else "街头抗议口号"
    elif activism == "不满":
        cap = 2
        label = "匿名传单与地下口号" if suppressed and not aligned_with_regime else "请愿与标语口号"
    else:
        cap = 1
        if aligned_with_regime:
            label = "流行标语"
        elif suppressed:
            label = "暗中流传的地下标语"
        else:
            label = "常见主张标语"

    if max_count is not None:
        cap = min(cap, max(1, int(max_count)))
    return label, cap


def movement_slogans(mv, ctx_data, *, max_count=None, seed_tag=""):
    """计算单个政治运动的 (标签, 口号列表)。

    确定性输出：同一 (year, country_id, mv.id, seed_tag) 始终产生完全一致结果。
    """
    if not isinstance(mv, dict):
        return "", []
    ctx = ctx_data if isinstance(ctx_data, dict) else {}
    mtype = mv.get("type") or ""
    ikey = resolve_ideology_key(mv)
    db = _load_stances()
    lg_map = (db.get("ideologies") or {}).get(ikey) or {}

    seed_raw = f"{ctx.get('year', 0)}|{ctx.get('country_id', 0)}|{mv.get('id', 0)}|{mtype}|{seed_tag}"
    seed_int = int(hashlib.md5(seed_raw.encode("utf-8")).hexdigest()[:8], 16)
    rnd = random.Random(seed_int)

    activism = mv.get("activism") or "消极"
    cw = mv.get("civil_war") if isinstance(mv.get("civil_war"), dict) else None

    p0 = _p0_candidates(lg_map, ctx, mtype)
    p1 = _p1_candidates(mv, lg_map, ikey, ctx, rnd)
    has_anti_regime = any(tag == "p1_anti_regime" for tag, _ in p1)
    p2, all_satisfied = _p2_candidates(lg_map, ctx, mtype, skip_gov_group=has_anti_regime)

    # 判断本条主口号是否与当局路线相合（不该被标为「暗中流传的地下标语」）
    opposing_tags = {
        "p0_defend_repeal_new", "p0_block_new", "p0_enacted_bad", "p0_repealed_good",
        "p0_withdrawn_good", "p1_anti_regime", "p1_secession", "p1_minority_eq",
        "p1_rel_min", "p1_slave", "p1_cw_sec", "p1_cw_rev",
    }
    cheering_tags = {"p0_pro_enact", "p0_enacted_win", "p0_withdrawn_bad", "p1_supremacist"}
    top_tag = (p0[0][0] if p0 else (p1[0][0] if p1 else (p2[0][0] if p2 else "")))
    has_opposing_p01 = any(tag in opposing_tags for tag, _ in (p0 + p1))
    aligned = bool(
        (top_tag in cheering_tags and not has_anti_regime)
        or (all_satisfied and not has_opposing_p01)
    )
    label, cap = _p3_label_and_limit(mv, ctx, aligned_with_regime=aligned, max_count=max_count)

    # 消极态过滤高烈度武装/决战口号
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

    # 若处于内战/分离激活态，确保至少保留 1 个决战/分离槽位
    cw_items = [(t, s) for t, s in p1 if t in ("p1_cw_sec", "p1_cw_rev")]
    non_cw_p1 = [(t, s) for t, s in p1 if t not in ("p1_cw_sec", "p1_cw_rev")]

    # 按 P0 → P1 → P2 填充
    for t, s in p0:
        _push(t, s)
    for t, s in non_cw_p1:
        _push(t, s)
    if not (all_satisfied and ordered):
        for t, s in p2:
            _push(t, s)

    # 裁切并保证内战激活时决战口号在槽位内
    if cw and cw_items and activism in ("抗议", "武斗") and cap >= 2:
        main = [s for _, s in ordered[:cap - 1]]
        if cw_items[0][1] not in main:
            main.append(cw_items[0][1])
        slogans = main[:cap]
    else:
        for t, s in cw_items:
            _push(t, s)
        slogans = [s for _, s in ordered[:cap]]

    # 兜底：若仍为空，使用运动族专属身份宣言（不硬编抗议）
    if not slogans:
        decl = _MOVEMENT_FLAVOR_DECLARATIONS.get(mtype)
        if decl:
            slogans = [decl]

    return label, slogans


def format_movement_slogan_line(mv, ctx_data, *, max_count=None, seed_tag="", inline=False):
    """格式化单行动态口号素材；无口号时返回空字符串。

    inline=False: 「街头抗议口号：「打倒教廷！」「废除出版物审查！」」
    inline=True : 「；街头抗议口号：「打倒教廷！」」（用于报纸单行末尾追加）
    """
    label, slogans = movement_slogans(mv, ctx_data, max_count=max_count, seed_tag=seed_tag)
    if not slogans:
        return ""
    quoted = "".join(f"「{s}」" for s in slogans)
    if inline:
        return f"；{label}：{quoted}"
    return f"{label}：{quoted}"
