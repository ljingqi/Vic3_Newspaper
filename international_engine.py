# -*- coding: utf-8 -*-
"""Victoria 3 后期国际思潮与三池轮抽引擎（international_engine.py，离线数据驱动）。

核心机制：
1. 三大后期政治新闻池：
   - `scandal`          : 人物负面花边池（scandal_engine.py，全时期可用）
   - `second_intl`      : 第二国际池（由游戏全局日志 je_reform_or_revolution 激活/刚结案触发）
   - `reactionary_intl` : 反动主义国际池（由法团主义科技 corporatism 解锁）
2. 池子轮抽规则（每次三个池子抽俩）：
   - 仅 1 池可用（前中期）→ 全额走 scandal，与历史行为 100% 一致；
   - 2 池可用 → 两池同选，scandal 让出 1 席常规配额（`scandal_mode="yield_one"`）；
   - 3 池全开（后期）→ 确定性按年步进在三组二元组合间轮换：
       (scandal, second_intl) → (scandal, reactionary_intl) → (second_intl, reactionary_intl)
     当抽中 (second_intl, reactionary_intl) 时，常规非打压花边该期轮休
     （`scandal_mode="suppressed_only"`），由左右两大国际正面交锋唱主角！
   - 特例：若 `je_reform_or_revolution` 本年刚结案（`just_ended=True`），必保留 `second_intl`
     以报道历史性大分裂，再与其余两池之一配对。
3. 所有文案与抽选均基于存档数据确定性生成，同存档 regen 100% 幂等。
"""
import hashlib
import json
import os

_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_DATA_PATH = os.path.join(_BASE_DIR, "data", "international_movements.json")
_PACK_CACHE = None

_SOCIALIST_PARTY_KEYS = ("party_socialist", "party_communist", "party_social_democrat", "party_anarchist")
_SOCIALIST_PARTY_KW = (
    "社会民主", "社会党", "共产党", "工党", "无政府", "革命党", "劳工党",
    "party_socialist", "party_communist", "party_social_democrat", "party_anarchist",
)
_NON_SOCIALIST_PARTY_KW = (
    "自由党", "自由贸易", "激进党", "保守党", "农夫党", "天主教", "基督教",
    "法西斯", "爱国党", "托利", "民主党", "共和党",
)
_SOCIALIST_LEADER_IDEOLOGIES = (
    "共产主义", "社会主义", "社会民主", "无政府主义", "先锋派", "工团主义",
    "communist", "social_democrat", "anarchist", "vanguardist", "syndicalist",
)
_REACTIONARY_PARTY_KW = (
    "法西斯", "法团", "祖国阵线", "秩序党", "反革命", "托利", "保守",
    "天主教", "基督教", "爱国", "皇道", "帝政", "宗社", "信仰",
)
_LEFT_EXCLUDED_GOVTS = ("council_republic", "anarchy")
_LEFT_EXCLUDED_LAWS = frozenset(("law_council_republic", "law_anarchy"))
_CONSERVATIVE_GOVS = (
    "gov_corporate_state", "gov_corporate_state_austrofascist",
    "gov_falangist_state", "gov_social_monarchy", "gov_austria_social_monarchy",
    "gov_monarchy", "gov_absolute_monarchy", "gov_theocracy", "gov_military_dictatorship",
)
_NON_ELECTORAL_RIGHT_GOVTS = (
    "corporate", "fascist", "falangist", "monarchy", "kingdom", "empire",
    "kaiser", "tsar", "sultan", "shogun", "theocracy", "autocracy",
    "dictatorship", "junta", "chiefdom", "regency", "absolut",
)

_SECOND_MOTIFS_NON_CONGRESS = ("polemic", "mayday", "bureau", "police_watch")
_REACTIONARY_MOTIFS = ("congress", "charter", "anti_red_pact", "tradition_rally", "employers_league")

_DRIVER_LABELS = {
    "socialist_parties_in_government": "社会党入阁执政",
    "insurrectionary_movements": "激进起义与街头冲突",
    "activism_movements": "劳工运动动员浪潮",
    "workplace_safety": "职场安全与工时立法",
    "social_security": "社会保障扩张",
    "health": "公共医疗覆盖",
    "trade_unions_pro": "工厂委员会工团路线",
    "trade_unions_anti": "传统工会与政党纪律之争",
    "council_republic_confrontation": "委员会共和国体制对峙",
}

_CN_NUM = ("零", "一", "二", "三", "四", "五", "六", "七", "八", "九", "十",
           "十一", "十二", "十三", "十四", "十五", "十六", "十七", "十八", "十九", "二十")


def _load_pack():
    global _PACK_CACHE
    if _PACK_CACHE is None:
        try:
            with open(_DATA_PATH, encoding="utf-8") as f:
                _PACK_CACHE = json.load(f) or {}
        except Exception:
            _PACK_CACHE = {}
    return _PACK_CACHE


def reload_pack():
    global _PACK_CACHE
    _PACK_CACHE = None
    return _load_pack()


def _det_int(seed_str):
    return int(hashlib.md5(str(seed_str).encode("utf-8")).hexdigest()[:12], 16)


def _cn_ordinal(n):
    if 1 <= n < len(_CN_NUM):
        return _CN_NUM[n]
    return str(n)


def _year_of(data):
    try:
        return int((data or {}).get("year") or 1836)
    except (TypeError, ValueError):
        return 1836


def _extract_year(v3_date):
    if not v3_date:
        return None
    parts = str(v3_date).split(".")
    if parts and parts[0].isdigit():
        return int(parts[0])
    return None


def _second_intl_data(data):
    ror = (data or {}).get("reform_or_revolution")
    if isinstance(ror, dict) and (ror.get("active") or ror.get("just_ended")):
        return ror
    return None


def _is_left_excluded_govt(govt, active_laws=None):
    """委员会共和国或无政府政体：属左翼革命体制，绝不参与或主办反动国际。"""
    g = str(govt or "").lower()
    if any(k in g for k in _LEFT_EXCLUDED_GOVTS):
        return True
    laws = set(active_laws or ())
    return bool(laws & _LEFT_EXCLUDED_LAWS)


def _has_socialist_tech(data):
    """玩家是否已研发社会主义或无政府主义科技（旧快照无 tech_keys 时返回 None）。"""
    tks = (data or {}).get("tech_keys")
    if tks is None:
        return None
    return bool(set(tks) & {"socialism", "anarchism"})


def _is_socialist_or_anarchist_gov(data):
    """判定本国当前是否由真正的社会主义/社民/共产/无政府政党或左翼领袖执政。

    明确排除仅凭 ig_trade_unions 挂靠自由党/激进党执政的误判（如 1878 未解锁社会主义时的自由党工会）。"""
    govt = str((data or {}).get("govt_key") or (data or {}).get("govt") or "").lower()
    if _is_left_excluded_govt(govt, (data or {}).get("active_laws")):
        return True
    for g in ((data or {}).get("interest_groups") or []):
        if not isinstance(g, dict) or not g.get("in_government"):
            continue
        party = str(g.get("party") or g.get("party_zh") or "").strip()
        ideo = str(g.get("leader_ideology") or "").strip().lower()
        party_is_left = (
            bool(party)
            and any(k in party for k in _SOCIALIST_PARTY_KW)
            and not any(k in party for k in _NON_SOCIALIST_PARTY_KW)
        )
        ideo_is_left = bool(ideo) and any(k in ideo for k in _SOCIALIST_LEADER_IDEOLOGIES)
        if party_is_left or ideo_is_left:
            return True
    return False


def _player_has_ruling_right_party(data):
    """本国执政集团是否存在保守/法团/宗教/爱国/法西斯政党。"""
    for g in ((data or {}).get("interest_groups") or []):
        if not isinstance(g, dict) or not g.get("in_government"):
            continue
        party = str(g.get("party") or g.get("party_zh") or "").strip()
        if party and any(k in party for k in _REACTIONARY_PARTY_KW):
            return True
    return False


def _player_is_reactionary_eligible(data, reac=None):
    """判定玩家本国是否具备参与/主办反动主义国际的资格（法团科技 + 非公社/非左翼主导）。"""
    if not isinstance(data, dict):
        return False
    govt = str(data.get("govt_key") or data.get("govt") or "").lower()
    if _is_left_excluded_govt(govt, data.get("active_laws")):
        return False
    if _is_socialist_or_anarchist_gov(data):
        return False
    tks = set(data.get("tech_keys") or [])
    has_corp = bool((reac or {}).get("player_has_corporatism")) or ("corporatism" in tks)
    return has_corp


def _eligible_reactionary_members(reac, data=None):
    """消费层过滤反动国际参与国：剔除委员会共和国/无政府政体及不合格的玩家/无党共和回退项。"""
    raw = (reac or {}).get("countries") or []
    out = []
    for c in raw:
        if not isinstance(c, dict):
            continue
        cg = str(c.get("govt") or "").lower()
        if _is_left_excluded_govt(cg):
            continue
        if c.get("is_player") and isinstance(data, dict):
            if not _player_is_reactionary_eligible(data, reac=reac):
                continue
        # 若共和/民主制国家并无活跃右翼政党（party_active 显式为 False），不拼装虚拟保守党参会
        if c.get("party_active") is False and cg and not any(k in cg for k in _NON_ELECTORAL_RIGHT_GOVTS):
            continue
        out.append(c)
    return out


def _reactionary_intl_data(data):
    """获取反动主义国际（法团主义科技解锁）数据块；兼容未重熔的旧 raw（玩家已研发 corporatism 时自动回退）。"""
    ri = (data or {}).get("reactionary_international")
    if isinstance(ri, dict) and ri.get("active"):
        if _eligible_reactionary_members(ri, data):
            return ri
        return None
    tks = set((data or {}).get("tech_keys") or [])
    if "corporatism" in tks:
        # 存量 raw 兜底: 玩家已研发法团主义，用合格都城与现有列强拼出最小参与列表
        countries = []
        if _player_is_reactionary_eligible(data):
            cap = (data or {}).get("capital") or (data or {}).get("player") or "首都"
            p_nm = (data or {}).get("player") or "本国"
            countries.append({
                "id": (data or {}).get("player_country_id"),
                "name": p_nm,
                "tag": (data or {}).get("player_tag"),
                "capital": cap,
                "rank": "great_power",
                "govt": (data or {}).get("govt_key") or (data or {}).get("govt") or "",
                "is_player": True,
            })
        for pw in ((data or {}).get("powers") or [])[:5]:
            if not isinstance(pw, dict) or pw.get("is_player"):
                continue
            nm = pw.get("name")
            if nm:
                pw_cap = pw.get("capital")
                countries.append({
                    "id": pw.get("id"),
                    "name": nm,
                    "tag": pw.get("definition"),
                    "capital": pw_cap if (pw_cap and pw_cap != nm) else None,
                    "rank": "great_power",
                    "govt": "",
                    "is_player": False,
                })
        if not countries:
            return None
        return {
            "active": True,
            "player_has_corporatism": True,
            "countries_count": max(1, len(countries)),
            "countries": countries,
        }
    return None


def select_late_game_pools(data, history=None, cfg=None):
    """三池轮抽（负面花边 / 第二国际 / 反动主义国际），3 池全开时按年轮换三抽二。

    返回:
      {
        "available": [...],
        "selected": [...],
        "scandal_mode": "full" | "yield_one" | "suppressed_only",
        "second_intl_available": bool,
        "reactionary_intl_available": bool,
        "pair_label": str,
      }
    """
    cfg = cfg or {}
    scandal_on = bool(cfg.get("scandal_news_enabled", True))
    intl_on = bool(cfg.get("international_news_enabled", True))
    ror = _second_intl_data(data) if intl_on else None
    reac = _reactionary_intl_data(data) if intl_on else None

    avail = []
    if scandal_on:
        avail.append("scandal")
    if ror is not None:
        avail.append("second_intl")
    if reac is not None:
        avail.append("reactionary_intl")

    year = _year_of(data)
    seed_base = f"{(data or {}).get('playthrough_id') or (data or {}).get('player') or 'v3'}|intl_pool"

    if len(avail) <= 2:
        selected = list(avail)
    else:
        # 三池全开: 固定 3 对轮换, 保证相邻年份绝不重样
        pairs = (
            ("scandal", "second_intl"),
            ("scandal", "reactionary_intl"),
            ("second_intl", "reactionary_intl"),
        )
        if ror and ror.get("just_ended"):
            # 第二国际历史性决裂当年必保 second_intl，在另两池中确定性挑其一
            partner = "reactionary_intl" if (_det_int(f"{seed_base}|{year}|end") % 2 == 0) else "scandal"
            selected = [partner, "second_intl"] if partner == "scandal" else ["second_intl", partner]
        else:
            offset = _det_int(seed_base) % 3
            selected = list(pairs[(year + offset) % 3])

    has_intl_sel = any(p in ("second_intl", "reactionary_intl") for p in selected)
    if "scandal" not in selected:
        scandal_mode = "suppressed_only"
    elif has_intl_sel:
        scandal_mode = "yield_one"
    else:
        scandal_mode = "full"

    label_map = {
        "scandal": "政坛花边",
        "second_intl": "第二国际",
        "reactionary_intl": "反动国际",
    }
    pair_label = " + ".join(label_map.get(p, p) for p in selected)
    return {
        "available": avail,
        "selected": selected,
        "scandal_mode": scandal_mode,
        "second_intl_available": ror is not None,
        "reactionary_intl_available": reac is not None,
        "pair_label": pair_label,
    }


def _player_second_intl_perspective(data, ror=None):
    """判定本国对第二国际的报道视角（政体/科技/执政党/言论法）。

    仅当本国确实入局第二国际或已解锁社会主义/无政府科技，且执政阵营确属
    社会主义/社民/共产/无政府政党或左翼领袖时，才走 socialist_gov（派团与会）；
    自由党/激进党名下的工会执政或未解锁科技时，按言论法作域外观察报道。"""
    govt = str((data or {}).get("govt_key") or (data or {}).get("govt") or "").lower()
    if _is_left_excluded_govt(govt, (data or {}).get("active_laws")):
        return "council_republic"
    if ror is None:
        ror = _second_intl_data(data)
    has_tech = _has_socialist_tech(data)
    player_inv = ror.get("player_involved") if isinstance(ror, dict) else None
    tech_ok = (has_tech is True) or (has_tech is None and bool(player_inv))
    inv_ok = (player_inv is True) or (player_inv is None and bool(has_tech))
    if tech_ok and inv_ok and _is_socialist_or_anarchist_gov(data):
        return "socialist_gov"
    fs = str((data or {}).get("free_speech_law") or "")
    if fs in ("law_outlawed_dissent", "law_censorship"):
        return "censored_conservative"
    if fs == "law_protected_speech":
        return "free_press"
    return "balanced"


def _player_reactionary_perspective(data, reac=None):
    """判定本国对反动主义国际的报道视角（须核验法团科技与政体/执政阵营）。"""
    govt = str((data or {}).get("govt_key") or (data or {}).get("govt") or "").lower()
    if _is_left_excluded_govt(govt, (data or {}).get("active_laws")) or _is_socialist_or_anarchist_gov(data):
        return "socialist_or_council"
    if reac is None:
        reac = _reactionary_intl_data(data)
    if _player_is_reactionary_eligible(data, reac=reac) and (
        any(k in govt for k in _NON_ELECTORAL_RIGHT_GOVTS)
        or _player_has_ruling_right_party(data)
    ):
        return "corporatist_conservative"
    fs = str((data or {}).get("free_speech_law") or "")
    if fs in ("law_outlawed_dissent", "law_censorship"):
        return "censored_state"
    if fs == "law_protected_speech":
        return "free_press"
    return "balanced"


def _pick_host(candidates, seed_str, step_idx, *, exclude_cities=None, prefer_peaceful=True, top_limit=8):
    """确定性按届次轮换不重复的东道国与真实首都城市名（优先列强/重要强国及玩家都城）。"""
    excl = set(exclude_cities or ())
    clean = []
    for c in (candidates or []):
        if not isinstance(c, dict):
            continue
        cap = str(c.get("capital") or "").strip()
        nm = str(c.get("name") or "").strip()
        if not cap or not nm:
            continue
        clean.append(c)
    if not clean:
        return None, None
    # 候选已按玩家/列强地位/威望降序排列，优先取前 top_limit 个重要都城承办国际大会
    major = clean[:top_limit] if len(clean) > top_limit else clean
    pool = [c for c in major if c["capital"] not in excl] or [c for c in clean if c["capital"] not in excl] or major
    if prefer_peaceful:
        peaceful = [c for c in pool if not c.get("in_war_with_involved")]
        if peaceful:
            pool = peaceful
    idx = (_det_int(seed_str) + int(step_idx) * 5) % len(pool)
    chosen = pool[idx]
    return chosen["capital"], chosen["name"]


def _choose_second_agenda(ror, year):
    """由 je_reform_or_revolution 的实时变量选出最贴切的大会议题键与主导因子短语。"""
    if ror.get("war_between_involved"):
        return "war_crisis", "参会列强战火与反战立场分裂"
    drv = ror.get("drivers") or {}
    # 按绝对拉动力排序
    soc_gov = abs(float(drv.get("socialist_parties_in_government") or 0.0))
    insur = abs(float(drv.get("insurrectionary_movements") or 0.0))
    welfare = (abs(float(drv.get("workplace_safety") or 0.0))
               + abs(float(drv.get("social_security") or 0.0))
               + abs(float(drv.get("health") or 0.0)))
    fc_union = (abs(float(drv.get("trade_unions_pro") or 0.0))
                + abs(float(drv.get("trade_unions_anti") or 0.0))
                + abs(float(drv.get("council_republic_confrontation") or 0.0)))
    ranked = [
        ("socialist_in_gov", soc_gov, "社会党入阁执政之争"),
        ("insurrection", insur * 2.5, "激进起义与总罢工路线"),
        ("factory_councils", fc_union * 1.4, "工厂委员会与工会路线"),
        ("welfare_reform", welfare * 2.0, "劳工安全与社保改良立法"),
    ]
    ranked.sort(key=lambda x: -x[1])
    top_k, top_v, top_desc = ranked[0]
    if top_v < 0.05:
        return "general", "改良与革命纲领之争"
    # 避免多年连续钉死同一议题: 若次强因子也超过首因子的 25%，奇数届轮换次强因子
    if len(ranked) >= 2 and ranked[1][1] >= max(0.08, top_v * 0.25) and (year % 2 == 1):
        return ranked[1][0], ranked[1][2]
    return top_k, top_desc


def _balance_phrase(ror):
    ref_p = ror.get("reform_pct")
    rev_p = ror.get("revolution_pct")
    delta = ror.get("progress_delta")
    if not isinstance(ref_p, (int, float)) or not isinstance(rev_p, (int, float)):
        return "改革派与革命派势均力敌、反复拉锯"
    if ref_p >= 60:
        base = f"改革派占据明显优势（改革倾向约{ref_p:.0f}%，革命倾向约{rev_p:.0f}%）"
    elif rev_p >= 60:
        base = f"革命派声势高涨（革命倾向约{rev_p:.0f}%，改革倾向约{ref_p:.0f}%）"
    elif ref_p >= 52:
        base = f"改革派略占上风（约{ref_p:.0f}%对{rev_p:.0f}%）"
    elif rev_p >= 52:
        base = f"革命派略占上风（约{rev_p:.0f}%对{ref_p:.0f}%）"
    else:
        base = f"改革派与革命派旗鼓相当（约{ref_p:.0f}%对{rev_p:.0f}%）"
    if isinstance(delta, (int, float)) and abs(delta) >= 5.0:
        shift = "较上年更趋向革命路线" if delta > 0 else "较上年更趋向议会改良"
        return f"{base}，且{shift}"
    return base


_COUNTRY_SHORT_ALIASES = {
    "大不列颠": ("英国", "大不列颠", "英格兰"),
    "美利坚合众国": ("美国", "美利坚"),
    "法兰西共和国": ("法兰西", "法国"),
    "法兰西": ("法兰西", "法国"),
    "法兰西帝国": ("法兰西", "法国"),
    "普鲁士": ("德意志", "普鲁士"),
    "德意志帝国": ("德意志", "德国"),
    "北德意志邦联": ("德意志",),
    "奥地利": ("奥地利",),
    "奥匈帝国": ("奥地利", "奥匈"),
    "俄罗斯": ("俄罗斯", "俄国"),
    "俄罗斯帝国": ("俄罗斯", "俄国"),
    "意大利": ("意大利",),
    "西班牙": ("西班牙",),
    "比利时": ("比利时",),
    "尼德兰": ("尼德兰", "荷兰"),
    "尼德兰联省": ("尼德兰", "荷兰"),
    "斯堪的纳维亚": ("斯堪的纳维亚",),
    "芬兰": ("芬兰",),
    "希腊": ("希腊",),
    "葡萄牙": ("葡萄牙",),
    "日本": ("日本", "大日本", "东洋"),
    "德川幕府": ("日本", "大日本", "东洋"),
    "巴西": ("巴西",),
    "阿根廷": ("阿根廷",),
    "保加利亚": ("保加利亚",),
}


def _player_live_party_name(data, camp):
    """从玩家本国当期快照 (interest_groups / election.parties) 提取对应阵营的真实政党中文名。"""
    if not isinstance(data, dict):
        return None
    if camp == "second_intl":
        want_kw = ("社会民主", "社会党", "共产党", "工党", "无政府")
    else:
        want_kw = ("法西斯", "法团", "祖国阵线", "秩序党", "反革命", "托利", "保守", "天主教", "基督教", "爱国", "皇道", "帝政", "宗社", "信仰")
    # 1. 优先从 interest_groups 找对应党派
    cands = []
    for g in (data.get("interest_groups") or []):
        if not isinstance(g, dict):
            continue
        pnm = str(g.get("party_zh") or "").strip()
        if pnm and any(k in pnm for k in want_kw):
            cands.append((0 if g.get("in_government") else 1, pnm))
    # 2. 再从 election.parties 找
    el = data.get("election") or {}
    for ep in (el.get("parties") or []):
        if not isinstance(ep, dict):
            continue
        pnm = str(ep.get("name") or ep.get("party_zh") or "").strip()
        if pnm and any(k in pnm for k in want_kw):
            cands.append((2, pnm))
    if cands:
        cands.sort(key=lambda x: x[0])
        return cands[0][1]
    return None


def _resolve_member_party_label(entry, data, camp, pack):
    """把参与国条目格式化为「国名 + 党派名」自然中文称呼，避免「西班牙西班牙工人社会党」式重复。"""
    if not isinstance(entry, dict):
        return ""
    cname = str(entry.get("name") or "").strip()
    if not cname:
        return ""
    tag = str(entry.get("tag") or "").strip()
    p_name = str(entry.get("party_name") or "").strip()
    p_spec = bool(entry.get("party_specific"))

    # 玩家国优先用本国实时快照里的政党名 (与 render_politics 100% 同步)
    if entry.get("is_player"):
        live_p = _player_live_party_name(data, camp)
        if live_p:
            p_name = live_p
            p_spec = True

    # 若存档未解析出特化党名 (如旧 raw 或未读取 game_dir), 按 TAG 补全 V3 官方史实党名
    if (not p_name) or (not p_spec and not entry.get("is_player")):
        fb = ((pack.get("tag_party_fallbacks") or {}).get(camp) or {}).get(tag)
        if fb:
            p_name = fb

    if not p_name:
        return cname

    # 党名本身已带国名或常见简称时 (如「英国社会党」「美国社会党」「西班牙工人社会党」), 直接出党名
    aliases = _COUNTRY_SHORT_ALIASES.get(cname) or (cname,)
    if any(a and a in p_name for a in aliases):
        return p_name
    return f"{cname}{p_name}"


_PARTY_ORG_SUFFIXES = ("党", "派", "同盟", "联盟", "会", "阵线", "组织", "党团")
_CN_SMALL_COUNT = {2: "两", 3: "三", 4: "四"}


def _format_party_roster_items(entries, data, camp, pack, limit=4):
    """将前 N 个主要参与国格式化为含各国党派名的顿号串并返回 (串, 展示数)。"""
    out = []
    seen = set()
    for c in (entries or []):
        lbl = _resolve_member_party_label(c, data, camp, pack)
        if lbl and lbl not in seen:
            seen.add(lbl)
            out.append(lbl)
        if len(out) >= limit:
            break
    return "、".join(out), len(out)


def _format_party_roster(entries, data, camp, pack, limit=4):
    """将前 N 个主要参与国格式化为含各国党派名的顿号串 (去重保序)。"""
    return _format_party_roster_items(entries, data, camp, pack, limit=limit)[0]


def _fmt_intl_group(desc, total_count, shown_count, noun, *, single_suffix="", fallback=""):
    """按参与国数量确定性拼装符合汉语语法的政党/国家群组短语：
      - total_count <= 1：不输出「等1国」；desc 已以党派词结尾时不再重复拼接政党泛称；
      - 2 <= total_count <= shown_count（已全量列出）：改写为「两国/三国/四国」去「等」；
      - total_count > shown_count：输出「...等N国{noun}」。
    """
    if not desc:
        return fallback or f"多国{noun}"
    if total_count <= 1:
        if any(desc.endswith(s) for s in _PARTY_ORG_SUFFIXES):
            return f"{desc}{single_suffix}"
        return f"{desc}{noun}"
    if shown_count >= total_count and total_count in _CN_SMALL_COUNT:
        return f"{desc}{_CN_SMALL_COUNT[total_count]}国{noun}"
    return f"{desc}等{total_count}国{noun}"


def _fmt_second_delegations(desc, total_count, shown_count):
    """格式化第二国际 congress[1] 参会代表团短语，避免单国出现「1国……（含……等）」。"""
    if not desc:
        if total_count <= 1:
            return "劳工与社会主义组织派出代表团列席"
        return f"{total_count}国劳工与社会主义组织派出代表团列席"
    if total_count <= 1:
        if any(desc.endswith(s) for s in _PARTY_ORG_SUFFIXES):
            return f"{desc}派出代表团列席"
        return f"{desc}劳工与社会主义组织派出代表团列席"
    if shown_count >= total_count and total_count in _CN_SMALL_COUNT:
        return f"{_CN_SMALL_COUNT[total_count]}国劳工与社会主义组织派出代表团列席（{desc}）"
    return f"{total_count}国劳工与社会主义组织派出代表团列席（含{desc}等）"


def _host_loc_paren(host_city, host_country):
    """地名与国名同名时 (如索科托/新加坡/卢森堡) 不重复括号。"""
    if not host_country or host_city == host_country:
        return host_city
    return f"{host_city}（{host_country}）"


def _host_loc_join(host_city, host_country):
    """地名与国名同名时不拼成「索科托索科托」。"""
    if not host_country or host_city == host_country:
        return host_city
    return f"{host_country}{host_city}"


def _host_capital_phrase(host_city, host_country):
    """「{host_country}都城{host_city}」同名去重为「{host_city}都城」。"""
    if not host_country or host_city == host_country:
        return f"{host_city}都城"
    return f"{host_country}都城{host_city}"


def _build_second_intl_item(data, ror, pack, *, exclude_cities=None):
    year = _year_of(data)
    sec_pack = pack.get("second_international") or {}
    persp_key = _player_second_intl_perspective(data, ror=ror)
    persp = (sec_pack.get("perspectives") or {}).get(persp_key) or {
        "tone_label": "国际思潮纪要", "player_angle": ""
    }
    tone_label = persp["tone_label"]
    player_angle_congress = persp.get("player_angle_congress") or persp.get("player_angle") or ""
    player_angle_general = persp.get("player_angle_general") or persp.get("player_angle") or ""

    involved = ror.get("involved_countries") or []
    inv_count = int(ror.get("involved_count") or len(involved) or 1)
    involved_raw, inv_shown = _format_party_roster_items(involved, data, "second_intl", pack, limit=4)
    involved_desc = involved_raw or "欧美及工业各国社会党"
    inv_left_parties = _fmt_intl_group(involved_raw, inv_count, inv_shown, "左翼政党", fallback="欧美及工业各国左翼政党")
    inv_left_camp = _fmt_intl_group(involved_raw, inv_count, inv_shown, "左翼阵营", single_suffix="等左翼阵营", fallback="欧美及工业各国左翼阵营")
    inv_worker_parties = _fmt_intl_group(involved_raw, inv_count, inv_shown, "工人政党", fallback="各国工人政党")
    inv_party_reps = _fmt_intl_group(involved_raw, inv_count, inv_shown, "政党代表", single_suffix="代表", fallback="各国左翼政党代表")
    inv_member_parties = _fmt_intl_group(involved_raw, inv_count, inv_shown, "第二国际成员党", fallback="各国第二国际成员党")
    inv_delegations = _fmt_second_delegations(involved_raw, inv_count, inv_shown)
    inv_parliaments = "相关议会" if inv_count <= 1 else f"{inv_count}国议会"

    start_yr = _extract_year(ror.get("date_added")) or year
    elapsed = max(0, year - start_yr)
    seed_root = f"{(data or {}).get('playthrough_id') or (data or {}).get('player') or 'v3'}|second_intl"

    host_city, host_country = _pick_host(
        involved, seed_root, elapsed, exclude_cities=exclude_cities, prefer_peaceful=True)
    if not host_city:
        host_city = (data or {}).get("capital") or "日内瓦"
        host_country = (data or {}).get("player") or "中立邦"

    balance_desc = _balance_phrase(ror)
    agenda_key, driver_short = _choose_second_agenda(ror, year)

    if ror.get("just_ended"):
        outcome = ror.get("outcome") or "reform"
        if outcome not in ("reform", "revolution", "war_split"):
            outcome = "reform"
        tpl = ((sec_pack.get("motifs") or {}).get("split_finale") or {}).get(outcome) or ""
        text = tpl.format(
            tone_label=tone_label,
            involved_count=inv_count,
            involved_desc=involved_desc,
            involved_parliaments=inv_parliaments,
            player_angle=player_angle_general,
        )
        inv_scope_note = f"（涉及{inv_count}国）" if inv_count >= 2 else ""
        return {
            "pool": "second_intl",
            "motif": f"split_finale:{outcome}",
            "title": "第二国际历史性分裂",
            "host_city": host_city,
            "host_country": host_country,
            "tone_label": tone_label,
            "text": text,
            "diplo_line": f"第二国际「改革或革命」多年路线之争终告决裂{inv_scope_note}，各国左翼政党与工会格局随之一分为二。",
            "letter_hook": f"第二国际围绕「改革或革命」爆发历史性分裂，国内工坊与报馆议论纷纷",
        }

    # 激活首年或每隔一年举办正式代表大会; 其余年份在 4 类衍生母题中确定性步进轮换
    is_congress = (elapsed == 0) or (elapsed % 2 == 0)
    if is_congress:
        session_no = (elapsed // 2) + 1
        session_label = "成立大会" if session_no == 1 else f"第{_cn_ordinal(session_no)}届代表大会"
        ag_pool = (sec_pack.get("congress_agendas") or {}).get(agenda_key) or (sec_pack.get("congress_agendas") or {}).get("general") or [""]
        agenda = ag_pool[(_det_int(f"{seed_root}|ag|{year}") % len(ag_pool))]
        tpls = (sec_pack.get("motifs") or {}).get("congress") or [""]
        tpl = tpls[(_det_int(f"{seed_root}|ctpl|{year}") % len(tpls))]
        text = tpl.format(
            tone_label=tone_label,
            session_label=session_label,
            host_city=host_city,
            host_country=host_country,
            host_loc_paren=_host_loc_paren(host_city, host_country),
            host_capital_phrase=_host_capital_phrase(host_city, host_country),
            involved_desc=involved_desc,
            involved_count=inv_count,
            involved_left_parties=inv_left_parties,
            involved_delegations_phrase=inv_delegations,
            agenda=agenda,
            balance_desc=balance_desc,
            player_angle=player_angle_congress,
        )
        title = f"第二国际{host_city}{session_label}"
        diplo_line = (
            f"第二国际{session_label}在{_host_loc_join(host_city, host_country)}举行（{inv_party_reps}与会），"
            f"议题直指{driver_short}，国际格局呈{balance_desc}。"
        )
        letter_hook = f"第二国际在{host_city}召开{session_label}并激辩{driver_short}，引来本国工农、商贾与教员热议"
        motif = "congress"
    else:
        # 威权/审查国家提高 police_watch 命中机会，其余在 polemic/mayday/bureau 轮换
        fs = str((data or {}).get("free_speech_law") or "")
        if fs in ("law_outlawed_dissent", "law_censorship") and (elapsed % 4 == 3):
            motif = "police_watch"
        else:
            pool_m = ("polemic", "mayday", "bureau")
            motif = pool_m[(_det_int(f"{seed_root}|m") + elapsed) % len(pool_m)]
        tpls = (sec_pack.get("motifs") or {}).get(motif) or [""]
        tpl = tpls[(_det_int(f"{seed_root}|{motif}|{year}") % len(tpls))]
        text = tpl.format(
            tone_label=tone_label,
            host_city=host_city,
            host_country=host_country,
            involved_desc=involved_desc,
            involved_count=inv_count,
            involved_left_parties=inv_left_parties,
            involved_left_camp=inv_left_camp,
            involved_worker_parties=inv_worker_parties,
            involved_party_reps=inv_party_reps,
            involved_member_parties=inv_member_parties,
            balance_desc=balance_desc,
            driver_short=driver_short,
            player_angle=player_angle_general,
        )
        title_map = {
            "polemic": "「改良与革命」跨国论战",
            "mayday": "国际劳动节跨国声援浪潮",
            "bureau": f"{host_city}国际社会主义执行局通报",
            "police_watch": "列强警务联动监控国际工运",
        }
        title = title_map.get(motif, "第二国际动态")
        diplo_line = f"{title}波及{inv_left_parties}，国际左翼运动内部呈{balance_desc}。"
        letter_hook = f"「{title}」见诸报端，民间围绕工时福利与改良革命路线展开热议"

    return {
        "pool": "second_intl",
        "motif": motif,
        "title": title,
        "host_city": host_city,
        "host_country": host_country,
        "tone_label": tone_label,
        "text": text,
        "diplo_line": diplo_line,
        "letter_hook": letter_hook,
    }


def _build_reactionary_intl_item(data, reac, pack, *, exclude_cities=None, paired_with_second=False):
    year = _year_of(data)
    reac_pack = pack.get("reactionary_international") or {}
    persp_key = _player_reactionary_perspective(data, reac=reac)
    persp = (reac_pack.get("perspectives") or {}).get(persp_key) or {
        "tone_label": "国际政潮纪要", "player_angle": ""
    }
    tone_label = persp["tone_label"]
    player_angle_congress = persp.get("player_angle_congress") or persp.get("player_angle") or ""
    player_angle_general = persp.get("player_angle_general") or persp.get("player_angle") or ""

    raw_members = reac.get("countries") or []
    members = _eligible_reactionary_members(reac, data)
    dropped_n = max(0, len(raw_members) - len(members))
    raw_count = int(reac.get("countries_count") or len(raw_members) or 1)
    m_count = max(len(members), raw_count - dropped_n) if members else 0
    members_raw, m_shown = _format_party_roster_items(members, data, "reactionary_intl", pack, limit=4)
    members_desc = members_raw or "多国保守与法团政党"
    m_cons_parties = _fmt_intl_group(members_raw, m_count, m_shown, "保守政党", fallback="多国保守政党")
    m_right_parties = _fmt_intl_group(members_raw, m_count, m_shown, "右翼政党", fallback="多国右翼政党")
    m_right_reps = _fmt_intl_group(members_raw, m_count, m_shown, "右翼政党代表", single_suffix="代表", fallback="多国右翼政党代表")
    m_cons_politicians = _fmt_intl_group(members_raw, m_count, m_shown, "保守与法团派政客", single_suffix="及法团派政客", fallback="多国保守与法团派政客")
    m_cons_caucus = _fmt_intl_group(members_raw, m_count, m_shown, "保守党团", fallback="多国保守党团")
    m_corp_parties = _fmt_intl_group(members_raw, m_count, m_shown, "保守与法团政党", fallback="多国保守与法团政党")

    seed_root = f"{(data or {}).get('playthrough_id') or (data or {}).get('player') or 'v3'}|reac_intl"
    host_city, host_country = _pick_host(
        members, seed_root, year, exclude_cities=exclude_cities, prefer_peaceful=False)
    if not host_city:
        if _player_is_reactionary_eligible(data, reac=reac):
            host_city = (data or {}).get("capital") or "维也纳"
            host_country = (data or {}).get("player") or "保守诸邦"
        else:
            host_city = "维也纳"
            host_country = "保守诸邦"

    # 选母题: 每 2 年偏重大会(congress), 若同年与第二国际同台则提高 congress / anti_red_pact 针锋相对感
    if paired_with_second and (year % 2 == 1):
        motif = "anti_red_pact"
    elif year % 2 == 0:
        motif = "congress"
    else:
        sub_pool = ("charter", "tradition_rally", "employers_league", "anti_red_pact")
        motif = sub_pool[(_det_int(f"{seed_root}|m") + year) % len(sub_pool)]

    tpls = (reac_pack.get("motifs") or {}).get(motif) or [""]
    tpl = tpls[(_det_int(f"{seed_root}|{motif}|{year}") % len(tpls))]
    text = tpl.format(
        tone_label=tone_label,
        host_city=host_city,
        host_country=host_country,
        host_capital_phrase=_host_capital_phrase(host_city, host_country),
        members_desc=members_desc,
        members_count=m_count,
        members_cons_parties=m_cons_parties,
        members_right_parties=m_right_parties,
        members_right_reps=m_right_reps,
        members_cons_politicians=m_cons_politicians,
        members_cons_caucus=m_cons_caucus,
        player_angle=player_angle_general,
    )
    title_map = {
        "congress": f"反动国际（国际法团联盟）{host_city}大会",
        "charter": f"{host_city}《国际法团宪章》风潮",
        "anti_red_pact": f"{host_city}多国「反赤化治安协定」磋商",
        "tradition_rally": f"{host_city}「王座、圣坛与秩序」国际论坛",
        "employers_league": f"{host_city}跨国实业家反罢工同盟",
    }
    title = title_map.get(motif, "国际法团与保守联盟动态")
    diplo_line = (
        f"{title}在{_host_loc_join(host_city, host_country)}拉开帷幕（{m_corp_parties}串联），"
        f"力主以阶级协作与国家权威抵御激进浪潮。"
    )
    letter_hook = f"「{title}」提出以国家法团调解劳资、强化秩序，引发本国商界、工匠与知识界激烈争论"

    return {
        "pool": "reactionary_intl",
        "motif": motif,
        "title": title,
        "host_city": host_city,
        "host_country": host_country,
        "tone_label": tone_label,
        "text": text,
        "diplo_line": diplo_line,
        "letter_hook": letter_hook,
    }


def build_international_news(data, history=None, cfg=None):
    """统一构建本期「三池轮抽（负面花边 / 第二国际 / 反动国际）」调度与国际思潮新闻包。"""
    sel_info = select_late_game_pools(data, history=history, cfg=cfg)
    selected = sel_info["selected"]
    scandal_mode = sel_info["scandal_mode"]

    pack = _load_pack()
    politics_items = []
    diplo_items = []
    letter_hooks = []
    used_cities = set()

    sec_item = None
    reac_item = None
    paired_dual = ("second_intl" in selected and "reactionary_intl" in selected)

    if "second_intl" in selected:
        ror = _second_intl_data(data)
        if ror:
            sec_item = _build_second_intl_item(data, ror, pack, exclude_cities=used_cities)
            if sec_item.get("host_city"):
                used_cities.add(sec_item["host_city"])
            politics_items.append(sec_item)
            diplo_items.append(sec_item["diplo_line"])
            letter_hooks.append(sec_item["letter_hook"])

    if "reactionary_intl" in selected:
        reac = _reactionary_intl_data(data)
        if reac:
            reac_item = _build_reactionary_intl_item(
                data, reac, pack, exclude_cities=used_cities,
                paired_with_second=paired_dual)
            if reac_item.get("host_city"):
                used_cities.add(reac_item["host_city"])
            politics_items.append(reac_item)
            diplo_items.append(reac_item["diplo_line"])
            letter_hooks.append(reac_item["letter_hook"])

    dual_clash_line = ""
    if sec_item and reac_item:
        clash_pool = pack.get("dual_clash_notes") or []
        if clash_pool:
            year = _year_of(data)
            tpl = clash_pool[_det_int(f"dual|{year}|{sec_item['host_city']}|{reac_item['host_city']}") % len(clash_pool)]
            dual_clash_line = tpl.format(
                sec_city=sec_item["host_city"],
                reac_city=reac_item["host_city"],
            )

    return {
        "available_pools": sel_info["available"],
        "selected_pools": selected,
        "pair_label": sel_info["pair_label"],
        "scandal_mode": scandal_mode,
        "politics_items": politics_items,
        "diplo_items": diplo_items,
        "letter_hooks": letter_hooks,
        "dual_clash_line": dual_clash_line,
    }
