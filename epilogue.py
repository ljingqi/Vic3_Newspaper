# -*- coding: utf-8 -*-
"""封档总评: 一个存档会话的国史总评, 按现代通史著作体分卷写作, 末附社会微史《同龄人》人物志。

数据只取 `output/<国名>/data/raw_<年份>.json` 与 `history.json`, 不读存档、不熔化 melt,
因此任何一台留有 output/ 的机器都能离线封档。

分工遵循 prompt-last 铁律: 分期、政体沿革、指标走势方向、旧战活跃区间、事件编年、
年表、统计表、人物生平与时间上限、姓名、篇幅档位与标题层级全部由程序确定性生成;
模型只负责以史家笔法将史实写成通史与人物志正文。
"""
import datetime
import glob
import hashlib
import json
import math
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor

import journal as J
import legal_status as LS
import peer_events as PEV
import prompt_engine as PE
import style

KIND_DIR = "封档总评"
EVENT_CAP = 22            # 单卷事件账本上限
TIMELINE_CAP = 40         # 同龄人国史时间线行数上限
BIO_MIN_SPAN = 25         # 达到此年数写完整一生
BIO_SHORT_SPAN = 10       # 低于此年数只写童年片段

# person 字段 → family_interview 原始键 (节点链接按当年取值)
_FAMILY_RATE_KEYS = {
    "birth_rate": "birth_rate_pct",
    "death_rate": "death_rate_pct",
    "hazard": "hazard_excess_pct",
}

# 政体国体后缀 → 《…的同龄人》标题用词
BIO_POLITY = {
    "共和国": "共和国", "合众国": "共和国", "联邦": "共和国", "邦联": "共和国",
    "帝国": "帝国", "苏丹国": "帝国", "沙皇国": "帝国", "哈里发国": "帝国",
    "埃米尔国": "帝国", "凯撒国": "帝国", "汗国": "帝国", "酋邦": "王国",
    "王国": "王国", "大公国": "王国", "公国": "王国", "伯国": "王国", "君主国": "王国",
}

# 公民权法: 数值越高, 非主体文化受到的法律接纳越宽
CITIZENSHIP_ORDER = (
    "law_ethnostate", "law_racial_segregation", "law_cultural_exclusion",
    "law_national_supremacy", "law_subjecthood", "law_multicultural",
)
CITIZENSHIP_RANK = {
    "law_ethnostate": 0, "law_racial_segregation": 0, "law_cultural_exclusion": 1,
    "law_national_supremacy": 2, "law_subjecthood": 3, "law_multicultural": 4,
}
# 宗教法: 国教体制下非国教信仰承受皈依压力, 其余体制允许保留
RELIGION_ORDER = (
    "law_state_religion", "law_state_atheism", "law_millet_system",
    "law_people_of_the_book", "law_freedom_of_conscience", "law_total_separation",
)
RELIGION_TOLERANT = {
    "law_state_atheism", "law_millet_system", "law_people_of_the_book",
    "law_freedom_of_conscience", "law_total_separation",
}

# 值得写进年表的技术 (游戏内中文名)
NOTABLE_TECHS = {
    "铁路", "蒸汽机", "大气式蒸汽机", "电报", "电话", "电力", "内燃机", "贝塞麦转炉炼钢法",
    "机械化农业", "集约农业", "化肥", "疫苗", "细菌学", "证券交易所", "有限责任公司",
    "大众传播", "公共卫生", "现代护理", "化学工业", "炼钢", "机械工具", "工厂制",
}

VOLUME_FALLBACK_TITLES = (
    "起点与旧秩序", "变革的年月", "扩张与震荡", "新的秩序", "成熟与隐忧", "延续与转折",
)


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------

def _pct(v):
    return J._pct_value(v)


def _fx(fact):
    """年份事实里的币制上下文, 供 journal._fx_rate 使用。"""
    return {"currency": fact.get("currency") or "", "exchange_rates": fact.get("exchange_rates")}


def _money_units(fact, v):
    """游戏镑数值 → 主币数值。"""
    if not isinstance(v, (int, float)):
        return None
    try:
        return v * J._fx_rate(_fx(fact), fact.get("currency"))
    except Exception:
        return v


def _fmt_money(fact, units, digits=2):
    """主币数值 → 「18.81亿里拉」/「4,120万里拉」。"""
    if units is None:
        return "—"
    cur = fact.get("currency") or ""
    if abs(units) >= 1e8:
        return f"{units / 1e8:.{digits}f}亿{cur}"
    if abs(units) >= 1e4:
        return f"{units / 1e4:.0f}万{cur}"
    return f"{units:,.0f}{cur}"


def _fmt_pop(n):
    if not isinstance(n, (int, float)) or n <= 0:
        return "—"
    if n >= 1e8:
        return f"{n / 1e8:.2f}亿人"
    return f"{n / 1e4:.2f}万人"


def _fmt_people(n):
    """人数 (真实人数, 非游戏内小数) → 「4.37 万人」。"""
    if not isinstance(n, (int, float)) or n <= 0:
        return "无记录"
    if n >= 1e4:
        return f"{n / 1e4:.2f}万人"
    return f"{n:,.0f}人"


def _pct_text(v, digits=1):
    return "—" if v is None else f"{v:.{digits}f}%"


def _delta_text(a, b, digits=1, suffix=""):
    """a → b (相对变化)。"""
    if a is None or b is None:
        return "—"
    if a == 0:
        return f"{b:.{digits}f}{suffix}"
    return f"{(b - a) / abs(a) * 100:+.{digits}f}%"


def _join(names, limit=3):
    names = [n for n in names if n]
    if not names:
        return "—"
    if len(names) <= limit:
        return "、".join(names)
    return "、".join(names[:limit]) + f"等 {len(names)} 国"


def _date_parts(game_date):
    """'1839.2.28' → (1839, 2, 28); 非法返回 (None, None, None)。"""
    m = re.match(r"^(\d{1,4})\.(\d{1,2})\.(\d{1,2})", str(game_date or ""))
    if not m:
        return None, None, None
    y, mo, d = (int(x) for x in m.groups())
    return (y or None), (mo or None), (d or None)


def _date_cn(game_date):
    y, mo, _d = _date_parts(game_date)
    if not y:
        return "—"
    return f"{y} 年 {mo} 月" if mo else f"{y} 年"


def _seed(*parts):
    h = hashlib.md5("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()
    return int(h[:8], 16)


def _weighted(items, seed):
    """按 pct 权重抽一项; items = [(name, pct)]。"""
    items = [(n, p) for n, p in items if n and p and p > 0]
    if not items:
        return None, 0.0
    total = sum(p for _n, p in items)
    r = (seed % 100000) / 100000.0 * total
    acc = 0.0
    for name, p in items:
        acc += p
        if r <= acc:
            return name, p
    return items[-1]


# ---------------------------------------------------------------------------
# 读会话
# ---------------------------------------------------------------------------

def _load_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _pairs(rows, name_key="name", pct_key="pct"):
    out = []
    for r in rows or []:
        try:
            p = float(r.get(pct_key) or 0)
        except (TypeError, ValueError):
            p = 0.0
        out.append((r.get(name_key) or "?", p))
    return out


def _emigration(states):
    """各州人口流出方向: [(州名, [目的州名])]。"""
    out = []
    for s in states or []:
        dest = [t.get("name") for t in (s.get("emigration") or {}).get("to_states") or []
                if t.get("name")]
        if s.get("name") and dest:
            out.append((s.get("name"), dest))
    return out


def _war_facts(w, player_tag, player_id=None, war_name_map=None):
    """一条战争记录 → 程序可用的精简事实（按 country_id 锚定玩家阵营，兼容内战同 TAG 双方与战时国名缓存）。"""
    start_y, _m, _d = _date_parts(w.get("start_date"))
    peace_y, _pm, _pd = _date_parts(w.get("peace_date"))
    if peace_y == 1:
        peace_y = None
    wid = str(w.get("id"))
    cached_parts = ((war_name_map or {}).get(wid) or {}).get("participants") or {}
    raw_parts = []
    for p in (w.get("participants") or []):
        if not isinstance(p, dict):
            continue
        cid = p.get("id")
        cinfo = cached_parts.get(str(cid)) if cid is not None else None
        if isinstance(cinfo, dict) and cinfo.get("name"):
            raw_parts.append(dict(p, name=cinfo["name"]))
        else:
            raw_parts.append(p)
    parts = J.disambiguate_war_participants(
        raw_parts, dp_initiator=w.get("dp_initiator"), dp_target=w.get("dp_target")
    )
    me = None
    if player_id is not None:
        me = next((p for p in parts if p.get("id") == player_id), None)
    side = me.get("side") if me else None
    self_name = (me.get("name") or "") if me else ""
    by_side = w.get("casualties_by_side") or {}
    dead = (w.get("casualties_total") or 0) * 100000
    player_dead = (by_side.get(side) or 0) * 100000 if side else 0
    init = [p.get("name") for p in parts if p.get("side") == "initiator"]
    targ = [p.get("name") for p in parts if p.get("side") == "target"]

    def _is_me(p):
        return bool(me is not None and p.get("id") is not None
                    and p.get("id") == me.get("id"))

    civil_war = False
    ally_ids = []
    if side == "initiator":
        others = targ
        allies = [p.get("name") for p in parts
                  if p.get("side") == "initiator" and not _is_me(p)]
        ally_ids = [p.get("id") for p in parts
                    if p.get("side") == "initiator" and not _is_me(p)
                    and isinstance(p.get("id"), int) and not isinstance(p.get("id"), bool)]
        civil_war = bool(player_tag and any(
            p.get("definition") == player_tag for p in parts if p.get("side") == "target"))
    elif side == "target":
        others = init
        allies = [p.get("name") for p in parts
                  if p.get("side") == "target" and not _is_me(p)]
        ally_ids = [p.get("id") for p in parts
                    if p.get("side") == "target" and not _is_me(p)
                    and isinstance(p.get("id"), int) and not isinstance(p.get("id"), bool)]
        civil_war = bool(player_tag and any(
            p.get("definition") == player_tag for p in parts if p.get("side") == "initiator"))
    else:                       # 我国未参战: 按攻守双方列出
        others = init
        allies = targ
    return {
        "id": wid,
        "start": w.get("start_date") or "",
        "start_year": start_y,
        "peace": w.get("peace_date") or "",
        "peace_year": peace_y,
        "ended": bool(w.get("ended")),
        "player": bool(w.get("player_involved")),
        "civil_war": civil_war,
        "self_name": self_name,
        "self_side": side or "",
        "dead": dead,
        "player_dead": player_dead,
        "enemy_dead": max(0.0, dead - player_dead) if player_dead else dead,
        "cost": w.get("total_cost") or 0,
        "opponents": others,
        "allies": allies,
        "ally_ids": ally_ids,
        "participant_count": len(parts),
        "great_power": any(p.get("rank") == "great_power" for p in parts),
    }


def _state_map_of(fact):
    return fact.get("state_map") or {}


def _subject_map_of(fact):
    return fact.get("subject_map") or {}


_MAJOR_PACT_ZH = {
    "alliance": "同盟",
    "defensive_pact": "防御协定",
    "customs_union": "关税同盟",
    "trade_agreement": "通商协定",
    "rivalry": "宿敌",
    "embargo": "贸易禁运",
    "foreign_investment_rights": "投资权协定",
}
_INSTITUTION_ZH = {
    "institution_police": "警察机构",
    "institution_schools": "教育机构",
    "institution_health_system": "公共卫生",
    "institution_social_security": "社会保障",
    "institution_workplace_safety": "劳工安全",
    "institution_colonial_affairs": "殖民事务",
    "institution_home_affairs": "内务治安",
}


def _ig_zh(g):
    """利益集团对象 → 中文显示名（优先 IG_NAMES，兜底原名）。"""
    if not isinstance(g, dict):
        return ""
    nm = g.get("name") or ""
    defn = g.get("definition") or ""
    return J.IG_NAMES.get(nm) or J.IG_NAMES.get(defn) or nm


def _float_or_none(v):
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        try:
            return float(v.strip().rstrip("%"))
        except ValueError:
            return None
    return None


def _year_facts(data, war_name_map=None):
    """单年 raw_*.json → 精简事实 (丢弃原始大字典, 长会话也省内存)。"""
    player_tag = data.get("player_tag") or ""
    player_id = data.get("player_country_id")
    raw_player = data.get("player") or ""
    wars = {}
    for w in (data.get("wars") or []):
        if not isinstance(w, dict):
            continue
        wf = _war_facts(w, player_tag, player_id=player_id, war_name_map=war_name_map)
        old = wars.get(wf["id"])
        if old is None or wf["dead"] >= old["dead"]:
            wars[wf["id"]] = wf
    for w in (data.get("prev_year_wars") or []):
        if not isinstance(w, dict):
            continue
        wid = str(w.get("id"))
        if wid in wars:
            continue
        wf = _war_facts(w, player_tag, player_id=player_id, war_name_map=war_name_map)
        wars[wid] = wf
    laws = set(data.get("active_laws") or [])
    states = []
    state_map = {}
    state_details = []
    for s in (data.get("states") or []):
        if not isinstance(s, dict):
            continue
        sname = s.get("name")
        if not sname:
            continue
        states.append(sname)
        code = J.state_region_code(s, data) or sname
        state_map[code] = sname
        inc_raw = s.get("incorporation")
        if isinstance(inc_raw, bool):
            inc_val = 1.0 if inc_raw else 0.0
        elif isinstance(inc_raw, (int, float)):
            inc_val = float(inc_raw)
        else:
            inc_val = 1.0
        state_details.append({
            "name": sname,
            "code": code,
            "incorporation": inc_val,
            "pollution": float(s.get("pollution") or 0.0),
            "devastation": float(s.get("devastation") or 0.0),
            "top_culture": s.get("top_culture") or "",
        })
    subjects = []
    subject_map = {}
    subject_details = {}
    subject_cids = set()
    for s in (data.get("subjects") or []):
        if not isinstance(s, dict):
            continue
        sname = s.get("name")
        if not sname:
            continue
        subjects.append(sname)
        cid = s.get("country_id")
        valid_cid = isinstance(cid, int) and not isinstance(cid, bool)
        if valid_cid:
            skey = f"CID_{cid}"
            subject_cids.add(cid)
        elif s.get("tag"):
            skey = f"TAG_{s['tag']}"
        else:
            skey = sname
        subject_map[skey] = sname
        subject_details[skey] = {
            "name": sname,
            "type": s.get("type") or "",
            "country_id": cid if valid_cid else None,
            "tag": s.get("tag") or "",
            "states": [rc for rc in (s.get("states") or []) if isinstance(rc, str) and rc],
        }
    cn_raw = data.get("country_names")
    living_cids = {str(k) for k in cn_raw.keys()} if isinstance(cn_raw, dict) else set()
    epr = data.get("epidemic") or {}
    outbreaks = []
    for o in epr.get("outbreaks") or []:
        total = o.get("totals") or {}
        outbreaks.append({
            "disease": o.get("disease") or "疫病",
            "since": o.get("since"),
            "states": [s.get("name") for s in o.get("states") or [] if s.get("name")],
            "deaths": total.get("deaths") or 0,
            "infected": total.get("infected") or 0,
        })
    fi = data.get("family_interview") or {}
    govt = data.get("govt") or ""
    govt_key = data.get("govt_key") or ""
    govt_law = data.get("govt_law") or ""
    computed_full = J.full_country_name(raw_player, govt, govt_law, govt_key) if raw_player else ""
    if computed_full and (computed_full != raw_player or raw_player.endswith(J._COMPLETE_NAME_TAILS)):
        full_name = computed_full
    else:
        full_name = data.get("player_full") or computed_full or raw_player

    # 利益集团与执政联盟
    igs = []
    for g in (data.get("interest_groups") or []):
        if not isinstance(g, dict):
            continue
        gname = _ig_zh(g)
        if not gname:
            continue
        igs.append({
            "name": gname,
            "definition": g.get("definition") or "",
            "clout": round(float(g.get("clout_pct") or 0.0), 1),
            "in_gov": bool(g.get("in_government")),
            "marginal": bool(g.get("is_marginal")),
            "leader": g.get("leader_name") or "",
            "ideology": g.get("leader_ideology") or "",
            "party": g.get("party_zh") or "",
        })
    igs.sort(key=lambda x: -x["clout"])

    # 全国大选
    el_raw = data.get("election") or {}
    election = None
    if isinstance(el_raw, dict) and el_raw.get("parties"):
        eparties = []
        for ep in el_raw.get("parties") or []:
            if isinstance(ep, dict) and ep.get("name"):
                eparties.append((ep["name"], float(ep.get("votes") or 0.0)))
        eparties.sort(key=lambda x: -x[1])
        if eparties:
            election = {
                "date": el_raw.get("last_election") or "",
                "total_votes": float(el_raw.get("total_votes") or sum(v for _, v in eparties)),
                "parties": eparties,
            }

    # 政治运动（保留高能或酝酿内战的运动）
    movements = []
    for mv in (data.get("political_movements") or []):
        if not isinstance(mv, dict) or not mv.get("name"):
            continue
        cw = mv.get("civil_war") if isinstance(mv.get("civil_war"), dict) else None
        rad = _float_or_none(mv.get("radicalism")) or 0.0
        act = _float_or_none(mv.get("activism")) or 0.0
        cw_prog = _float_or_none(cw.get("progress")) if cw else None
        if cw or rad >= 0.35 or act >= 0.25 or act >= 25:
            movements.append({
                "name": mv.get("name"),
                "type": mv.get("type") or "",
                "ideology": mv.get("ideology") or "",
                "radicalism": rad,
                "activism": act,
                "cw_type": (cw.get("type") or "") if cw else "",
                "cw_progress": cw_prog,
            })

    # 国家破产
    bk_raw = data.get("bankruptcy")
    bankruptcy = None
    if isinstance(bk_raw, dict) and (bk_raw.get("active") or bk_raw.get("declared_this_year") or bk_raw.get("in_default")):
        bankruptcy = {
            "active": bool(bk_raw.get("active")),
            "declared_this_year": bool(bk_raw.get("declared_this_year")),
            "start_date": bk_raw.get("start_date") or "",
            "in_default": bool(bk_raw.get("in_default")),
        }

    # 股市与物价指数
    sm_raw = data.get("stock_market") or {}
    stock_market = None
    if isinstance(sm_raw, dict) and sm_raw.get("open"):
        ex = sm_raw.get("exchange_index") or {}
        comps = [c.get("name") for c in (sm_raw.get("companies") or [])
                 if isinstance(c, dict) and c.get("name")]
        sm_events = []
        for ev in (sm_raw.get("events") or []):
            if isinstance(ev, dict) and (ev.get("desc") or ev.get("title")):
                sm_events.append({
                    "type": ev.get("type") or "",
                    "desc": ev.get("desc") or ev.get("title") or "",
                })
        stock_market = {
            "open": True,
            "idx": _float_or_none(ex.get("close")),
            "chg": _float_or_none(ex.get("change_pct")),
            "companies": comps[:6],
            "events": sm_events[:4],
        }
    pi_raw = data.get("price_index") or {}
    price_index = {}
    if isinstance(pi_raw, dict) and any(pi_raw.get(k) is not None for k in ("index", "inflation", "real_gdp")):
        price_index = {
            "index": _float_or_none(pi_raw.get("index")),
            "inflation": _float_or_none(pi_raw.get("inflation")),
            "real_gdp": _float_or_none(pi_raw.get("real_gdp")),
        }

    # 玩家战争目的（按战争 id 精简归并）与涉及领土/附庸变动的外交博弈目标（含未开战屈服条款）
    _DIP_GOAL_TYPES = {
        "annex_country", "conquer_state", "return_state",
        "liberate_country", "liberate_subject", "transfer_subject",
        "independence", "secession",
    }
    _ANNEX_GOAL_TYPES = {"annex_country", "conquer_state"}
    player_wids = {str(wid) for wid, wf in wars.items() if wf.get("player")}
    war_goals = []
    wg_seen = set()
    diplomatic_goals = []
    dg_seen = set()
    valid_pid = isinstance(player_id, int) and not isinstance(player_id, bool)
    for g in (data.get("war_goals") or []):
        if not isinstance(g, dict):
            continue
        gtype = g.get("type") or ""
        holder = g.get("holder")
        target = g.get("target")
        other = g.get("other")
        # 吞并/征服目标全量保留 (单年仅数条), 防止本年刚被第三国吞并的附庸已不在 subject_cids 而漏判
        if gtype in _DIP_GOAL_TYPES and (
            gtype in _ANNEX_GOAL_TYPES
            or (valid_pid and (holder == player_id or target == player_id))
            or holder in subject_cids
            or target in subject_cids
            or other in subject_cids
        ):
            dg_key = (gtype, holder, target, g.get("state_zh") or "", g.get("status") or "")
            if dg_key not in dg_seen:
                dg_seen.add(dg_key)
                diplomatic_goals.append({
                    "type": gtype,
                    "status": g.get("status") or "",
                    "holder": holder if (isinstance(holder, int) and not isinstance(holder, bool)) else None,
                    "holder_zh": g.get("holder_zh") or "",
                    "target": target if (isinstance(target, int) and not isinstance(target, bool)) else None,
                    "target_zh": g.get("target_zh") or "",
                    "state_zh": g.get("state_zh") or "",
                })
        gwid = str(g.get("war"))
        if gwid not in player_wids:
            continue
        nl = g.get("nl") or ""
        st = g.get("status") or ""
        if not nl:
            continue
        key = (gwid, nl, st)
        if key in wg_seen:
            continue
        wg_seen.add(key)
        war_goals.append({"war": gwid, "nl": nl, "status": st})

    # 玩家列强位次
    gp_rank = None
    my_name_set = {n for n in (raw_player, full_name) if n}
    for rank_i, pw in enumerate(data.get("powers") or [], 1):
        if not isinstance(pw, dict):
            continue
        if (player_id is not None and pw.get("id") == player_id) or (pw.get("name") in my_name_set):
            gp_rank = {
                "pos": rank_i,
                "rank": pw.get("rank") or "",
                "prestige": pw.get("prestige"),
            }
            break

    # 重大外交协定/宿敌/禁运
    pacts = []
    pact_seen = set()
    for pk in (data.get("pacts") or []):
        if not isinstance(pk, dict):
            continue
        act = pk.get("action") or ""
        if act not in _MAJOR_PACT_ZH:
            continue
        a, b = pk.get("first_name") or "", pk.get("second_name") or ""
        if not (a and b):
            continue
        other = b if a in my_name_set else (a if b in my_name_set else "")
        if not other:
            continue
        key = (act, other)
        if key not in pact_seen:
            pact_seen.add(key)
            pacts.append((act, other))

    # 州法令与机构
    state_decrees = [
        (d.get("state") or "", d.get("name") or "")
        for d in (data.get("state_decrees") or [])
        if isinstance(d, dict) and d.get("state") and d.get("name")
    ]
    inst_levels = {
        k: v for k, v in (data.get("institution_levels") or {}).items()
        if isinstance(v, (int, float)) and v > 0
    }
    laws_in_prog = [
        x.get("law") for x in (data.get("laws_in_progress") or [])
        if isinstance(x, dict) and x.get("law")
    ]
    laws_withdrawn = [
        x.get("law") for x in (data.get("laws_withdrawn") or [])
        if isinstance(x, dict) and x.get("law")
    ]
    return {
        "year": data.get("year"),
        "date": data.get("date") or "",
        "report_date": data.get("date") or "",
        "player": raw_player,
        "govt": govt,
        "govt_key": govt_key,
        "govt_law": govt_law,
        "full_name": full_name,
        "capital": data.get("capital") or "",
        "gdp": data.get("gdp"),
        "pop": data.get("pop"),
        "sol": data.get("sol"),
        "literacy": _pct(data.get("literacy")),
        "prestige": data.get("prestige"),
        "infamy": data.get("infamy"),
        "radicals": data.get("radicals_pct"),
        "loyalists": data.get("loyalists_pct"),
        "ruler": data.get("ruler") or "",
        "ruler_title": data.get("ruler_title") or "",
        "ruler_ideology": data.get("ruler_ideology") or "",
        "ruler_ig": data.get("ruler_ig") or "",
        "laws": laws,
        "enacted": list(data.get("laws_enacted") or []),
        "repealed": list(data.get("laws_repealed") or []),
        "laws_in_progress": laws_in_prog,
        "laws_withdrawn": laws_withdrawn,
        "women_law": data.get("women_law") or "",
        "free_speech_law": data.get("free_speech_law") or "",
        "dop_law": data.get("dop_law") or "",
        "wars": list(wars.values()),
        "war_goals": war_goals,
        "diplomatic_goals": diplomatic_goals,
        "player_country_id": player_id if valid_pid else None,
        "living_cids": living_cids,
        "subjects": subjects,
        "subject_map": subject_map,
        "subject_details": subject_details,
        "rivals": [s.get("name") for s in (data.get("rivals") or []) if s.get("name")],
        "pacts": pacts,
        "gp_rank": gp_rank,
        "powers": [(p.get("name") or "?", p.get("prestige") or 0)
                   for p in (data.get("powers") or [])],
        "states": states,
        "state_map": state_map,
        "state_details": state_details,
        "max_urban_lv": data.get("max_urban_lv"),
        "state_decrees": state_decrees,
        "institution_levels": inst_levels,
        "interest_groups": igs,
        "election": election,
        "movements": movements,
        "bankruptcy": bankruptcy,
        "stock_market": stock_market,
        "price_index": price_index,
        "emigration": _emigration(data.get("states")),
        "migrations_count": len(data.get("migrations") or []),
        "harvest_conditions": list(fi.get("harvest_conditions") or []) if isinstance(fi, dict) else [],
        "epidemic": {"active": bool(epr.get("active")), "outbreaks": outbreaks},
        "techs": list(data.get("techs") or []),
        "tech_keys": list(data.get("tech_keys") or []),
        "professions": _pairs(data.get("professions")),
        "pop_cultures": _pairs(data.get("pop_cultures")),
        "pop_religions": _pairs(data.get("pop_religions")),
        "treaties": [(t.get("name") or "", t.get("date") or "",
                      t.get("first_name") or "", t.get("second_name") or "")
                     for t in (data.get("treaties") or [])],
        "primary_cultures": list(data.get("primary_cultures") or []),
        "state_religion": data.get("state_religion") or "",
        "religion_key": data.get("religion") or "",
        "currency": data.get("currency") or "",
        "exchange_rates": data.get("exchange_rates") or {},
        "fiscal": data.get("fiscal"),
        "trade": data.get("trade"),
        "family": fi,
        "peer_iv": data.get("top_sol_peer") or {},
        "player_tag": player_tag,
    }


def folder_path(cfg, folder):
    base = cfg.get("journal_dir") or "output"
    return os.path.join(base, folder)


def data_years(folder_dir):
    out = []
    for p in glob.glob(os.path.join(folder_dir, "data", "raw_*.json")):
        m = re.search(r"raw_(\d{4})\.json$", p)
        if m:
            out.append(int(m.group(1)))
    return sorted(out)


def load_campaign(folder_dir, end_year=None):
    """读一个会话的全部逐年事实; 可选 end_year 截断截止年份; 返回 {folder, years, facts, span, ...}。"""
    years = data_years(folder_dir)
    if end_year is not None:
        years = [y for y in years if y <= int(end_year)]
    if not years:
        raise ValueError(f"没有逐年数据: {folder_dir}")
    # 离线加载/回建战时国名缓存，确保跨年合并的已结束内战保留进行中时的真实国名
    war_name_map = {}
    try:
        from journal_save import rebuild_war_names_cache_from_dir
        cache = rebuild_war_names_cache_from_dir(os.path.join(folder_dir, "data"), persist=True)
        war_name_map = (cache or {}).get("wars") or {}
    except Exception:
        war_name_map = {}
    facts = {}
    for y in years:
        data = _load_json(os.path.join(folder_dir, "data", f"raw_{y}.json"))
        if not isinstance(data, dict):
            continue
        facts[y] = _year_facts(data, war_name_map=war_name_map)
    years = sorted(facts)
    first, last = facts[years[0]], facts[years[-1]]
    folder = os.path.basename(os.path.normpath(folder_dir))
    return {
        "folder": folder,
        "dir": folder_dir,
        "years": years,
        "facts": facts,
        "start": years[0],
        "end": years[-1],
        "span": years[-1] - years[0] + 1,
        "first": first,
        "last": last,
        "full_name": last.get("full_name") or folder,
        "folder_dir": folder_dir,
    }


def epilogue_path(camp):
    base = os.path.join(camp["dir"], KIND_DIR)
    name = f"{camp['folder']}_封档总评_{camp['start']}_{camp['end']}.md"
    return os.path.join(base, name)


def existing_epilogues(folder_dir):
    sub = os.path.join(folder_dir, KIND_DIR)
    if not os.path.isdir(sub):
        return []
    return sorted(fn for fn in os.listdir(sub) if fn.endswith(".md"))


# ---------------------------------------------------------------------------
# 分期
# ---------------------------------------------------------------------------

def _soft_score(fa, fb):
    """相邻两年的结构变化强度 (软边界), 0—3 分。"""
    s = 0
    g0, g1 = _money_units(fa, fa.get("gdp")), _money_units(fb, fb.get("gdp"))
    if g0 and g1 and abs((g1 - g0) / g0) >= 0.12:
        s += 1
    if fa.get("sol") is not None and fb.get("sol") is not None:
        if abs(fb["sol"] - fa["sol"]) >= 0.5:
            s += 1
    l0, l1 = fa.get("literacy"), fb.get("literacy")
    if l0 is not None and l1 is not None and int(l1 // 10) != int(l0 // 10):
        s += 1
    return s


def boundaries(camp):
    """硬边界: {年份: 优先级} (1 最强, 2 次之)。"""
    out = {}
    years = camp["years"]
    facts = camp["facts"]
    for prev, cur in zip(years, years[1:]):
        fa, fb = facts[prev], facts[cur]
        if fa["govt_key"] != fb["govt_key"]:
            out[cur] = 1
        if fa["ruler"] != fb["ruler"]:
            out.setdefault(cur, 1)
        if fa["capital"] != fb["capital"]:
            out.setdefault(cur, 1)
        if abs(len(_state_map_of(fb)) - len(_state_map_of(fa))) >= 2:
            out.setdefault(cur, 2)
        if len(fb["laws"] - fa["laws"]) >= 3:
            out.setdefault(cur, 2)
    for y in years:
        for w in facts[y]["wars"]:
            if not w["player"]:
                continue
            if w["start_year"] == y:
                out.setdefault(y, 1)
            if w["peace_year"] == y:
                out.setdefault(y, 1)
    return out


def _apply_cuts(start, end, cuts, min_len=3):
    segs, cur = [], start
    for y in sorted(cuts):
        if y - cur >= min_len and end - y + 1 >= min_len:
            segs.append((cur, y - 1))
            cur = y
    segs.append((cur, end))
    return segs


def periodize(camp):
    """把会话切成 1—6 卷: 硬边界优先, 每卷至少 3 年。"""
    years = camp["years"]
    start, end = camp["start"], camp["end"]
    if camp["span"] < 6:
        return [{"no": 1, "start": start, "end": end, "years": camp["span"]}]
    k = max(2, min(6, int(round(camp["span"] / 10.0))))
    bnd = boundaries(camp)
    cuts = sorted(bnd)
    segs = _apply_cuts(start, end, cuts)
    guard = 0
    while len(segs) > k and guard < 40:
        guard += 1
        drops = [(bnd.get(s, 3), s) for s in (seg[0] for seg in segs[1:])]
        drops.sort()
        cut = drops[-1][1]
        cuts = [c for c in cuts if c != cut]
        segs = _apply_cuts(start, end, cuts)
    soft = [y for y in years[1:] if _soft_score(camp["facts"][y - 1], camp["facts"][y]) >= 2]
    guard = 0
    while len(segs) < k and guard < 40:
        guard += 1
        idx = max(range(len(segs)), key=lambda i: segs[i][1] - segs[i][0])
        s, e = segs[idx]
        if e - s + 1 < 6:
            break
        mid = (s + e) // 2
        choices = [y for y in soft if s + 3 <= y <= e - 2]
        cut = min(choices, key=lambda y: abs(y - mid)) if choices else mid
        if cut in cuts:
            cut = mid
        cuts = sorted(set(cuts) | {cut})
        segs = _apply_cuts(start, end, cuts)
    return [{"no": i, "start": s, "end": e, "years": e - s + 1}
            for i, (s, e) in enumerate(segs, 1)]


# ---------------------------------------------------------------------------
# 事件账本
# ---------------------------------------------------------------------------

def all_wars(camp):
    """会话内出现过的全部战争, 同一战事取伤亡最完整的一条, 并记录实际活跃末年 last_year。
    内战战时名优先保留进行中 (ended=False) 年份记录的 self_name 与 opponents,
    不被战后改名年份的 merged 记录覆盖。"""
    seen = {}
    last_seen = {}
    for y in camp["years"]:
        for w in camp["facts"][y]["wars"]:
            wid = w["id"]
            if not w.get("ended") and y > last_seen.get(wid, 0):
                last_seen[wid] = y
            elif wid not in last_seen:
                last_seen[wid] = w.get("peace_year") or w.get("start_year") or y
            old = seen.get(wid)
            if old is None:
                seen[wid] = dict(w)
            else:
                # 优先保留进行中记录的战时双方名称；更新伤亡/花费/和约年
                keep_names = (not old.get("ended")) and bool(w.get("ended"))
                if w["dead"] >= old["dead"] or (old.get("ended") and not w.get("ended")):
                    merged = dict(w)
                    if keep_names:
                        merged["self_name"] = old.get("self_name") or merged.get("self_name")
                        merged["opponents"] = old.get("opponents") or merged.get("opponents")
                        merged["allies"] = old.get("allies") or merged.get("allies")
                        merged["civil_war"] = old.get("civil_war") or merged.get("civil_war")
                    if old.get("peace_year") and not merged.get("peace_year"):
                        merged["peace_year"] = old["peace_year"]
                        merged["peace"] = old.get("peace") or ""
                    seen[wid] = merged
    out = []
    for wid, w in seen.items():
        if w.get("peace_year"):
            w["last_year"] = w["peace_year"]
        elif last_seen.get(wid):
            w["last_year"] = max(last_seen[wid], w.get("start_year") or 0)
        else:
            w["last_year"] = w.get("start_year")
        out.append(w)
    return out


def _law_names(keys):
    return [J.law_zh(k) for k in keys if k]


def _law_text(name):
    """法律名进正文: 补通称后缀「法」; 法律不是书名, 不加书名号。"""
    return J._law_with_suffix(name)


def _ruler_takes_office(govt_key):
    """政体键 → 元首上任动词: 世袭政体「即位为」, 其余「当选为」。"""
    low = (govt_key or "").lower()
    for kw in ("monarchy", "empire", "kingdom", "principality", "duchy",
               "khanate", "sultanate", "caliphate", "tsardom"):
        if kw in low:
            return "即位为"
    return "当选为"


def _ruler_ig_prefix(fb):
    """元首所属利益集团 → 「地主集团的」; 无匹配返回空串。"""
    ig = fb.get("ruler_ig") or ""
    return f"{ig}集团的" if ig else ""


def _subject_details_of(fact):
    """返回 {skey: {name, type, country_id, tag, states}}; 兼容仅含 subject_map 的精简单测。"""
    det = fact.get("subject_details")
    if isinstance(det, dict) and det:
        return det
    out = {}
    for k, nm in _subject_map_of(fact).items():
        if not nm:
            continue
        cid = int(k[4:]) if isinstance(k, str) and k.startswith("CID_") and k[4:].isdigit() else None
        tag = k[4:] if isinstance(k, str) and k.startswith("TAG_") else ""
        out[k] = {"name": nm, "type": "", "country_id": cid, "tag": tag, "states": []}
    return out


def _territory_and_subject_rows(fa, fb, cur):
    """对比相邻两年 fa -> fb, 精确分流疆域盈缩与附庸吞并/脱离/殖民地移交事件。"""
    rows = []
    sm_a, sm_b = _state_map_of(fa), _state_map_of(fb)
    gained = [name for code, name in sm_b.items() if code not in sm_a]
    inc_a = {
        s["code"]: s.get("incorporation", 1.0)
        for s in (fa.get("state_details") or [])
        if isinstance(s, dict) and s.get("code")
    }
    lost_items = [
        (code, name, inc_a.get(code, 1.0), None)
        for code, name in sm_a.items() if code not in sm_b
    ]

    sub_det_a = _subject_details_of(fa)
    sub_det_b = _subject_details_of(fb)
    pid_a = fa.get("player_country_id")
    pid_b = fb.get("player_country_id")
    valid_pid_a = isinstance(pid_a, int) and not isinstance(pid_a, bool)
    valid_pid_b = isinstance(pid_b, int) and not isinstance(pid_b, bool)
    player_changed = valid_pid_a and valid_pid_b and pid_a != pid_b
    pid_set = {p for p, ok in ((pid_a, valid_pid_a), (pid_b, valid_pid_b)) if ok}

    had_active_war = any(
        w.get("player") and not w.get("ended")
        for w in (fa.get("wars") or [])
    ) or any(
        w.get("player") and (not w.get("ended") or w.get("peace_year") == cur or w.get("start_year") == cur)
        for w in (fb.get("wars") or [])
    )
    all_dgoals = list(fa.get("diplomatic_goals") or []) + list(fb.get("diplomatic_goals") or [])
    hostile_goals = [
        g for g in all_dgoals
        if g.get("type") in J._HOSTILE_TERRITORY_GOALS
        and pid_set and g.get("target") in pid_set and g.get("holder") not in pid_set
    ]

    transferred, truly_lost_items = J.classify_lost_states(
        lost_items,
        prev_subjects=list(sub_det_a.values()),
        cur_subjects=list(sub_det_b.values()),
        player_name=fb.get("player") or fa.get("player") or "",
        player_changed=player_changed,
        had_active_war=had_active_war,
        hostile_goals=hostile_goals,
    )
    truly_lost = [it[1] for it in truly_lost_items]

    # 兼容前后年份附庸键从 TAG_/name 切换为 CID_ 的次级对齐, 避免同一附庸同时报脱离与新增
    matched_a = set(sub_det_a) & set(sub_det_b)
    matched_b = set(matched_a)
    unmatched_b = [kb for kb in sub_det_b if kb not in matched_b]
    for ka, ia in sub_det_a.items():
        if ka in matched_a:
            continue
        for kb in list(unmatched_b):
            ib = sub_det_b[kb]
            if ia.get("country_id") is not None and ib.get("country_id") is not None:
                continue
            same_tag = bool(ia.get("tag") and ia.get("tag") == ib.get("tag"))
            same_name = bool(ia.get("name") and ia.get("name") == ib.get("name"))
            if same_tag or same_name:
                matched_a.add(ka)
                matched_b.add(kb)
                unmatched_b.remove(kb)
                break

    # 附庸消失分类: 存活→脱离; 已灭亡→区分我国吞并 / 他国吞并 / 并入他附庸 / 灭亡
    living_b = fb.get("living_cids") or set()
    player_annex_targets = {
        g.get("target") for g in all_dgoals
        if g.get("type") in ("annex_country", "conquer_state")
        and pid_set and g.get("holder") in pid_set and g.get("target") is not None
    }
    player_annex_target_names = {
        g.get("target_zh") for g in all_dgoals
        if g.get("type") in ("annex_country", "conquer_state")
        and pid_set and g.get("holder") in pid_set and g.get("target_zh")
    }
    third_party_annex = {}
    for g in all_dgoals:
        if g.get("type") not in ("annex_country", "conquer_state"):
            continue
        holder = g.get("holder")
        target = g.get("target")
        if target is not None and holder is not None and holder not in pid_set:
            third_party_annex.setdefault(target, g.get("holder_zh") or "他国")

    ally_in_foreign_war = set()
    for w in list(fa.get("wars") or []) + list(fb.get("wars") or []):
        if w.get("player") and not w.get("civil_war"):
            ally_in_foreign_war.update(w.get("ally_ids") or [])
    split_merged = any(
        code in sm_b and "属" in sm_a[code] and "属" not in sm_b[code]
        for code in sm_a
    )

    annexed_by_player = []
    annexed_by_other = {}
    merged_into_subject = {}
    extinguished = []
    detached = []
    cur_state_codes = set(sm_b.keys())

    for k, sinfo in sub_det_a.items():
        if k in matched_a:
            continue
        sname = sinfo["name"]
        cid = sinfo.get("country_id")
        s_states = set(sinfo.get("states") or [])
        if living_b and cid is not None:
            if str(cid) in living_b:
                detached.append(sname)
            elif cid in player_annex_targets:
                annexed_by_player.append(sname)
            elif cid in third_party_annex:
                annexed_by_other.setdefault(third_party_annex[cid], []).append(sname)
            elif s_states:
                if s_states & cur_state_codes:
                    annexed_by_player.append(sname)
                else:
                    merged_dst = None
                    for tinfo in sub_det_b.values():
                        if s_states & set(tinfo.get("states") or []):
                            merged_dst = tinfo["name"]
                            break
                    if merged_dst:
                        merged_into_subject.setdefault(merged_dst, []).append(sname)
                    else:
                        extinguished.append(sname)
            else:
                # 存量旧快照无附庸 states: 内战切边或外战盟友失陷(且无并州合拢迹象)保守记灭亡, 其余归因宗主吞并
                if player_changed:
                    extinguished.append(sname)
                elif cid in ally_in_foreign_war and not split_merged and sname not in gained:
                    extinguished.append(sname)
                else:
                    annexed_by_player.append(sname)
        else:
            if (cid is not None and cid in player_annex_targets) or (sname in player_annex_target_names):
                annexed_by_player.append(sname)
            else:
                detached.append(sname)

    if gained:
        rows.append((cur, "疆域", f"并入{'、'.join(gained)}", 1))
    if annexed_by_player:
        rows.append((cur, "疆域", f"吞并附属国{'、'.join(annexed_by_player)}", 1))
    covered_new_sub_keys = set()
    for grp in transferred:
        st_names = [it[1] for it in grp["items"]]
        tkey = grp.get("target_key") or ""
        tname = grp.get("target_name") or ""
        if grp.get("is_new") and tname:
            role = "殖民地政府" if grp.get("target_type") == "colony" else "附属国"
            rows.append((cur, "疆域", f"划出{'、'.join(st_names)}设立{role}{tname}", 1))
            if tkey:
                covered_new_sub_keys.add(tkey)
        elif grp.get("is_new"):
            rows.append((cur, "疆域", f"划出{'、'.join(st_names)}交由新设殖民地政府管辖", 1))
        elif tname:
            rows.append((cur, "疆域", f"将{'、'.join(st_names)}移交附属国{tname}", 1))
        else:
            rows.append((cur, "疆域", f"将{'、'.join(st_names)}移交殖民地附属国", 1))
    if truly_lost:
        rows.append((cur, "疆域", f"失去{'、'.join(truly_lost)}", 1))

    sub_gain = [
        sinfo["name"] for k, sinfo in sub_det_b.items()
        if k not in matched_b and k not in covered_new_sub_keys
    ]
    if sub_gain:
        rows.append((cur, "外交", f"{'、'.join(sub_gain)}成为附属国", 1))
    for dst, srcs in merged_into_subject.items():
        rows.append((cur, "外交", f"附属国{'、'.join(srcs)}并入{dst}", 1))
    for holder, srcs in annexed_by_other.items():
        rows.append((cur, "外交", f"附属国{'、'.join(srcs)}被{holder}吞并", 1))
    if extinguished:
        rows.append((cur, "外交", f"附属国{'、'.join(extinguished)}灭亡", 1))
    if detached:
        rows.append((cur, "外交", f"{'、'.join(detached)}脱离附属", 1))
    return rows


def _event_rows(camp):
    """全部事件: [(year, kind, text, weight)], 已按年份与权重排序。"""
    facts = camp["facts"]
    years = camp["years"]
    wars = all_wars(camp)
    rows = []
    first = facts[years[0]]
    rows.append((years[0], "国情",
                 f"人口 {_fmt_pop(first['pop'])}，GDP {_fmt_money(first, _money_units(first, first['gdp']))}，"
                 f"政体{first['govt']}", 0))
    for prev, cur in zip(years, years[1:]):
        fa, fb = facts[prev], facts[cur]
        if fa.get("full_name") and fb.get("full_name") and fa["full_name"] != fb["full_name"]:
            rows.append((cur, "制度", f"国名由{fa['full_name']}改为{fb['full_name']}", 0))
        if fa["govt_key"] != fb["govt_key"]:
            rows.append((cur, "制度", f"政体由{fa['govt']}改为{fb['govt']}", 0))
        if fa["ruler"] != fb["ruler"] and fb["ruler"]:
            title = fb["ruler_title"] or "元首"
            rows.append((cur, "人物", f"{_ruler_ig_prefix(fb)}{fb['ruler']}"
                                      f"{_ruler_takes_office(fb['govt_key'])}{title}", 0))
        if fa["capital"] != fb["capital"] and fb["capital"]:
            rows.append((cur, "建制", f"都城由{fa['capital']}迁至{fb['capital']}", 0))
        rows.extend(_territory_and_subject_rows(fa, fb, cur))
        new_laws = [J.law_zh(k) for k in fb["enacted"]]
        old_laws = [J.law_zh(k) for k in fb["repealed"]]
        if new_laws or old_laws:
            bits = []
            if new_laws:
                bits.append("颁行" + "、".join(_law_text(x) for x in new_laws))
            if old_laws:
                bits.append("废止" + "、".join(_law_text(x) for x in old_laws))
            rows.append((cur, "立法", "，".join(bits), 1))
        new_tech = [t for t in fb["techs"] if t not in fa["techs"] and t in NOTABLE_TECHS]
        if new_tech:
            rows.append((cur, "技术", f"{'、'.join(new_tech[:4])}投入使用", 2))
        my_names = {n for n in (camp["folder"], fb.get("player"), fb.get("full_name")) if n}
        for t in fb["treaties"]:
            name, date, a, b = t
            if _date_parts(date)[0] == cur and (a in my_names or b in my_names):
                other = b if a in my_names else a
                rows.append((cur, "外交", f"与{other}签订《{name}》", 1))
        # 列强位次跃迁（首晋列强或跃居世界前三）
        gpa, gpb = fa.get("gp_rank"), fb.get("gp_rank")
        if gpb and gpb.get("rank") == "great_power":
            pos_b = gpb.get("pos")
            if not gpa or gpa.get("rank") != "great_power":
                rows.append((cur, "外交", f"晋身世界第 {pos_b} 列强", 1))
            elif isinstance(pos_b, int) and pos_b <= 3 and (gpa.get("pos") or 99) > 3:
                rows.append((cur, "外交", f"跃居世界第 {pos_b} 列强", 1))
    # 国家破产、全国大选与高危革命运动
    seen_bk = set()
    seen_el = set()
    for y in years:
        fy = facts[y]
        bk = fy.get("bankruptcy") or {}
        if bk.get("declared_this_year") or (bk.get("active") and bk.get("start_date") not in seen_bk):
            sd = bk.get("start_date") or str(y)
            if sd not in seen_bk:
                seen_bk.add(sd)
                by, bm, _bd = _date_parts(sd)
                ev_y = by if (by and camp["start"] <= by <= camp["end"]) else y
                when_s = f"{by}年{bm}月" if (by and bm and ev_y != by) else ""
                rows.append((ev_y, "财政", f"{when_s}宣布国家破产，国债清零", 0))
        el = fy.get("election") or {}
        if el.get("date") and el["date"] not in seen_el and el.get("parties"):
            seen_el.add(el["date"])
            ey, em, _ed = _date_parts(el["date"])
            ev_y = ey if (ey and camp["start"] <= ey <= camp["end"]) else y
            tv = el.get("total_votes") or 1.0
            top_p = "、".join(f"{nm} {v / tv * 100:.1f}%" for nm, v in el["parties"][:3] if tv > 0)
            rows.append((ev_y, "政治", f"举行全国大选（{top_p}）", 1))
        for mv in (fy.get("movements") or []):
            prog = mv.get("cw_progress")
            if isinstance(prog, (int, float)) and prog >= 0.50:
                rows.append((y, "政局", f"{mv['name']}革命酝酿升至 {prog * 100:.0f}%", 1))
    def _war_event_phrase(w, y, is_peace=False):
        opp = _join(w["opponents"], 3)
        if not w.get("civil_war"):
            return f"与{opp}{'停战' if is_peace else '开战'}"
        verb = "结束内战" if is_peace else "爆发内战"
        self_nm = w.get("self_name") or ""
        fy = facts.get(y) or {}
        year_names = {n for n in (fy.get("player"), fy.get("full_name"), camp.get("full_name")) if n}
        if self_nm and (self_nm not in year_names or any(o in year_names for o in (w.get("opponents") or []))):
            return f"{self_nm}与{opp}{verb}"
        return f"与{opp}{verb}"

    for w in wars:
        if w["player"] and w["start_year"]:
            rows.append((w["start_year"], "战争", _war_event_phrase(w, w["start_year"], is_peace=False), 0))
        if w["player"] and w["peace_year"]:
            rows.append((w["peace_year"], "战争", _war_event_phrase(w, w["peace_year"], is_peace=True), 0))
    for y in years:
        for o in facts[y]["epidemic"]["outbreaks"]:
            if o["since"] == y:
                where = "、".join(o["states"][:3])
                death = f"，病殁 {_fmt_people(o['deaths'])}" if o["deaths"] else ""
                rows.append((y, "疫病", f"{o['disease']}在{where}爆发{death}", 0))
    for y in years:
        for w in facts[y]["wars"]:
            if w["player"] or not w["great_power"] or w["start_year"] != y:
                continue
            rows.append((y, "世界", f"{_join(w['opponents'], 2)}与"
                                    f"{_join(w['allies'], 2)}开战", 2))
    # 去重 (同一事件可能因多年记录重复出现)
    seen, out = set(), []
    for r in sorted(rows, key=lambda r: (r[0], r[3])):
        key = (r[0], r[1], r[2])
        if key in seen:
            continue
        seen.add(key)
        out.append(r)
    return out


def ledger_rows(camp, start=None, end=None, cap=None):
    lo = start if start is not None else camp["start"]
    hi = end if end is not None else camp["end"]
    rows = [r for r in _event_rows(camp) if lo <= r[0] <= hi]
    if cap:
        rows = sorted(rows, key=lambda r: (r[3], r[0]))[:cap]
        rows = sorted(rows, key=lambda r: (r[0], r[3]))
    return [f"{y}｜{kind}｜{text}" for y, kind, text, _w in rows]


def ledger_text(camp, start=None, end=None, cap=None):
    """事件账本的正文块 (一行一条)。"""
    rows = ledger_rows(camp, start, end, cap)
    return "\n".join(rows) if rows else "本期无重大事件记录。"


# ---------------------------------------------------------------------------
# 材料块
# ---------------------------------------------------------------------------

def _volume_title_fallback(no):
    return VOLUME_FALLBACK_TITLES[(no - 1) % len(VOLUME_FALLBACK_TITLES)]


_CN_DIGITS = "零一二三四五六七八九十"


def cn_no(n):
    """1—10 → 一…十; 用于卷次标题。"""
    return _CN_DIGITS[n] if 0 < n < len(_CN_DIGITS) else str(n)


def _polity_suffix(govt, govt_law, govt_key=None):
    try:
        return J._polity_suffix(govt, govt_law, govt_key)
    except Exception:
        return None


def _name_segments(camp):
    """返回全档完整国号沿革序列 [(start_year, full_name), ...]（连续相同国号自动合并）。"""
    segs = []
    for y in camp.get("years") or []:
        f = camp["facts"].get(y) or {}
        nm = f.get("full_name") or f.get("player") or ""
        if nm and (not segs or segs[-1][1] != nm):
            segs.append((y, nm))
    return segs


def _govt_segments(camp):
    """返回全档完整政体沿革序列 [(start_year, govt_zh), ...]（连续相同政体自动合并）。"""
    segs = []
    for y in camp.get("years") or []:
        g = (camp["facts"].get(y) or {}).get("govt") or ""
        if g and (not segs or segs[-1][1] != g):
            segs.append((y, g))
    return segs


def _ruler_phrase(name, title="", ig="", year=None):
    """自然语序的元首称谓（头衔与集团前置，不留名后括号）。"""
    name = (name or "").strip()
    title = (title or "").strip()
    ig = (ig or "").strip()
    core = f"{title}{name}" if title and name else (name or title)
    if ig and core:
        core = f"{ig}集团的{core}"
    if year is not None and core:
        return f"{year}年起为{core}"
    return core


def shared_block(camp, periods):
    first, last = camp["first"], camp["last"]
    gdp0 = _money_units(first, first["gdp"])
    gdp1 = _money_units(last, last["gdp"])
    period_line = "｜".join(
        f"第{cn_no(p['no'])}卷 {p['start']}—{p['end']}" for p in periods)
    ruler = last["ruler"]
    ruler_title = last["ruler_title"]
    ruler_ig = last.get("ruler_ig") or ""
    name_segs = _name_segments(camp)
    if len(name_segs) <= 1:
        name_text = camp["full_name"]
    else:
        name_text = " → ".join(f"{y}年{nm}" for y, nm in name_segs)
    segs = _govt_segments(camp)
    if len(segs) <= 1:
        polity_text = f"{first['govt']}（{camp['start']}—{camp['end']}年）"
    else:
        polity_text = " → ".join(f"{y}年{g}" for y, g in segs)
    trade = _trade_digest(camp)
    trade_line = f"【贸易】{trade}\n" if trade else ""
    return (
        f"【国名】{name_text}\n"
        f"【纪年】{camp['start']}—{camp['end']}年（共{camp['span']}年）\n"
        f"【政体】{polity_text}\n"
        f"【元首】{_ruler_phrase(ruler, ruler_title, ruler_ig)}\n"
        f"【都城】{last['capital']}｜【国教】{last['state_religion'] or '—'}"
        f"｜【主体文化】{'、'.join(first['primary_cultures']) or '—'}\n"
        f"【人口】{_fmt_pop(first['pop'])} → {_fmt_pop(last['pop'])}"
        f"（{_delta_text(first['pop'], last['pop'])}）\n"
        f"【经济】GDP {_fmt_money(first, gdp0)} → {_fmt_money(last, gdp1)}"
        f"（{_delta_text(gdp0, gdp1)}）｜人均 "
        f"{_fmt_money(first, gdp0 / first['pop'], 0) if first['pop'] else '—'} → "
        f"{_fmt_money(last, gdp1 / last['pop'], 0) if last['pop'] else '—'}\n"
        f"【社会】生活水平 {first['sol']} → {last['sol']}｜识字率 "
        f"{_pct_text(first['literacy'], 2)} → {_pct_text(last['literacy'], 2)}\n"
        f"【对外】威望 {first['prestige']} → {last['prestige']}\n"
        f"{trade_line}"
        f"【卷目】{period_line}"
    )


def _tick_years(camp, period):
    ys = [y for y in camp["years"] if period["start"] <= y <= period["end"]]
    if camp["span"] <= 25:
        return ys
    keep = {ys[0], ys[-1]}
    keep |= {y for y in ys if y % 5 == 0}
    extra = [y for y in ys if camp["facts"][y]["wars"]
             and any(w["player"] for w in camp["facts"][y]["wars"])]
    for y in extra[:2]:
        keep.add(y)
    out = sorted(keep)
    if len(out) > 8:
        head, tail = out[0], out[-1]
        mids = out[1:-1]
        step = max(1, (len(mids) + 5) // 6)
        out = sorted({head, tail} | set(mids[::step][:6]))
    return out


def _indicator_lines(camp, period):
    lines = []
    for y in _tick_years(camp, period):
        f = camp["facts"][y]
        gdp = _money_units(f, f["gdp"])
        wars = sum(1 for w in f["wars"] if w["player"])
        lines.append(
            f"{y}年｜GDP {_fmt_money(f, gdp)}｜人口 {_fmt_pop(f['pop'])}｜"
            f"生活水平 {f['sol']}｜识字率 {_pct_text(f['literacy'], 2)}｜"
            f"激进派 {_pct_text(f['radicals'], 1)}｜战事 {wars}")
    return "\n".join(lines)


def _fiscal_struct_line(item, laws):
    """格式化单个代表年份的赤字/盈余率 + 岁入结构 + 支出结构。"""
    y = item["y"]
    fiscal = item["fiscal"]
    bal = item["bal"]
    pct_gdp = abs(item["pct_gdp"])
    pct_rev = item["pct_rev"]
    if bal > 0:
        rate_text = f"盈余率占GDP{pct_gdp:.1f}%（占岁入{pct_rev:.1f}%）"
    elif bal < 0:
        rate_text = f"赤字率占GDP{pct_gdp:.1f}%（占岁入{pct_rev:.1f}%）"
    else:
        rate_text = "收支相抵（占GDP0.0%）"

    rev_bits = J.revenue_share_bits(fiscal)
    rev_str = ("岁入构成：" + "、".join(rev_bits)) if rev_bits else ""

    spending = fiscal.get("spending_shares") or {}
    _, welfare_spend_label = J.welfare_labels(laws)
    spend_pairs = []
    for key, label in (("army", "陆军支出"), ("navy", "海军支出"),
                       ("bureaucracy", "官僚"), ("university", "大学"),
                       ("arts", "艺术学院"), ("construction", "建设"),
                       ("subsidies", "补贴"), ("welfare", welfare_spend_label),
                       ("interest", "国债利息"),
                       ("pacts", "外交协定"), ("other", "其他")):
        value = spending.get(key)
        if isinstance(value, (int, float)) and value > 0:
            spend_pairs.append((value, f"{label}{value:.1f}%"))
    spend_pairs.sort(key=lambda x: -x[0])
    spend_str = ("支出构成：" + "、".join(lbl for _, lbl in spend_pairs)) if spend_pairs else ""

    parts = [p for p in (rate_text, rev_str, spend_str) if p]
    return f"{y}年：" + "；".join(parts) + "。"


def _fiscal_lines(camp, period):
    """Render the national fiscal block for one volume.

    Summarizes volume fiscal trajectory plus 1–3 representative years with
    deficit/surplus rate and revenue/spending structure instead of dumping
    every single year's raw absolute amounts.
    """
    items = []
    for y in camp["years"]:
        if not (period["start"] <= y <= period["end"]):
            continue
        f = camp["facts"][y]
        fiscal = f.get("fiscal") or {}
        annual = fiscal.get("annual") or {}
        revenue, expense = annual.get("revenue"), annual.get("expense")
        balance = annual.get("balance")
        if not all(isinstance(v, (int, float)) for v in (revenue, expense, balance)):
            continue
        pct_gdp = float(fiscal.get("balance_pct_gdp") or 0.0)
        pct_rev = (abs(balance) / revenue * 100.0) if revenue > 0 else 0.0
        items.append({
            "y": y, "f": f, "fiscal": fiscal,
            "rev": revenue, "exp": expense, "bal": balance,
            "pct_gdp": pct_gdp, "pct_rev": pct_rev,
        })
    if not items:
        return ""

    first, last = items[0], items[-1]
    surplus_n = sum(1 for it in items if it["bal"] > 0)
    deficit_n = sum(1 for it in items if it["bal"] < 0)
    if len(items) == 1:
        f0 = first["f"]
        head = (
            f"本卷财政概览（{first['y']}年）："
            f"岁入{_fmt_money(f0, _money_units(f0, first['rev']))}，"
            f"岁出{_fmt_money(f0, _money_units(f0, first['exp']))}。"
        )
    else:
        f0, f1 = first["f"], last["f"]
        bal_bits = []
        if surplus_n:
            bal_bits.append(f"{surplus_n}年盈余")
        if deficit_n:
            bal_bits.append(f"{deficit_n}年赤字")
        bal_summary = "、".join(bal_bits) if bal_bits else "收支相抵"
        head = (
            f"本卷财政概览（{first['y']}—{last['y']}年，共{len(items)}年）："
            f"岁入由{_fmt_money(f0, _money_units(f0, first['rev']))}"
            f"变至{_fmt_money(f1, _money_units(f1, last['rev']))}，"
            f"岁出由{_fmt_money(f0, _money_units(f0, first['exp']))}"
            f"变至{_fmt_money(f1, _money_units(f1, last['exp']))}；"
            f"其间{bal_summary}。"
        )

    picked = [first]
    if len(items) >= 3:
        mids = items[1:-1]
        neg_mids = [it for it in mids if it["bal"] < 0]
        cand_pool = neg_mids or mids
        ext = max(cand_pool, key=lambda it: abs(it["pct_gdp"]))
        sign_flip = (
            (ext["bal"] < 0 and first["bal"] >= 0 and last["bal"] >= 0)
            or (ext["bal"] > 0 and first["bal"] <= 0 and last["bal"] <= 0)
        )
        big_diff = (
            abs(abs(ext["pct_gdp"]) - abs(first["pct_gdp"])) >= 2.0
            and abs(abs(ext["pct_gdp"]) - abs(last["pct_gdp"])) >= 2.0
        )
        if sign_flip or big_diff:
            picked.append(ext)
    if len(items) >= 2:
        picked.append(last)

    rows = [head]
    for it in picked:
        laws = it["f"].get("laws") or set()
        rows.append(_fiscal_struct_line(it, laws))
    return "\n".join(rows)


def _trade_status(trade, fact=None):
    """「入超（逆差额…法郎，折合…英镑）」; 无金额时只写出超/入超。"""
    if not isinstance(trade, dict) or not trade.get("status"):
        return ""
    status = str(trade["status"])
    balance = trade.get("balance_value")
    if (isinstance(balance, (int, float)) and isinstance(fact, dict)
            and fact.get("currency")):
        kind = "顺差额" if status == "出超" else "逆差额"
        local = J._fm(fact, balance)
        if fact.get("currency") == "英镑":
            return f"{status}（{kind}{local}）"
        return f"{status}（{kind}{local}，折合{J._gbp_text(fact, balance)}）"
    return status


def _goods_share_text(items):
    return "、".join(f"{x.get('name')} {x.get('share')}%" for x in items or []
                    if x.get("name") and isinstance(x.get("share"), (int, float)))


def _trade_points(camp, start, end):
    """区间内可用的贸易记录 [(年, trade)]; 只回填过部分年份时自动跳过空年。"""
    out = []
    for y in range(start, end + 1):
        t = (camp["facts"].get(y) or {}).get("trade")
        if isinstance(t, dict) and t.get("status"):
            out.append((y, t))
    return out


def _trade_lines(camp, period):
    """本卷对外贸易材料: 起止年的出超/入超与主要进出口商品占比。"""
    pts = _trade_points(camp, period["start"] - 1, period["end"])
    if not pts:
        return ""
    yn, tn = pts[-1]
    lines = []
    if len(pts) > 1:
        y0, t0 = pts[0]
        lines.append(f"{y0} 年{_trade_status(t0, camp['facts'].get(y0))}；"
                     f"{yn} 年{_trade_status(tn, camp['facts'].get(yn))}。")
    else:
        lines.append(f"{yn} 年{_trade_status(tn, camp['facts'].get(yn))}。")
    exports = _goods_share_text(tn.get("exports"))
    imports = _goods_share_text(tn.get("imports"))
    if exports:
        lines.append(f"出口（{yn}年）：{exports}。")
    if imports:
        lines.append(f"进口（{yn}年）：{imports}。")
    return "\n".join(lines)


def _trade_digest(camp):
    """全期贸易一行摘要: 供共用块与导言引用。"""
    pts = _trade_points(camp, camp["start"], camp["end"])
    if not pts:
        return ""
    y0, t0 = pts[0]
    y1, t1 = pts[-1]
    if y0 == y1:
        head = f"{y1} 年{_trade_status(t1, camp['facts'].get(y1))}"
    else:
        head = (f"{y0} 年{_trade_status(t0, camp['facts'].get(y0))} → "
                f"{y1} 年{_trade_status(t1, camp['facts'].get(y1))}")
    exp = "、".join(x.get("name") for x in (t1 or {}).get("exports") or []
                   if x.get("name"))
    imp = "、".join(x.get("name") for x in (t1 or {}).get("imports") or []
                   if x.get("name"))
    tail = []
    if exp:
        tail.append(f"出口以{exp}为主")
    if imp:
        tail.append(f"进口以{imp}为主")
    return head + ("；" + "，".join(tail) if tail else "")


def _camp_sphere(camp):
    """按末年存档国情判定本国文化圈: sinic / west / islam / other。"""
    f = camp.get("last") or camp.get("first") or {}
    probe = {
        "player_tag": f.get("player_tag"),
        "religion": f.get("religion_key"),
        "primary_cultures": f.get("primary_cultures") or [],
        "pop_cultures": [{"name": n, "pct": p} for n, p in (f.get("pop_cultures") or [])],
    }
    return style.style_sphere_from_data(probe)


def _period_wars(camp, period):
    """本卷内实际活跃的我国参战战争列表 (过滤已结束旧战)。"""
    out = []
    for w in all_wars(camp):
        if not w["player"]:
            continue
        s = w["start_year"] or period["start"]
        e = w.get("last_year") or w["peace_year"] or s
        if s > period["end"] or e < period["start"]:
            continue
        out.append((s, e, w))
    return out


def _camp_urban_facts(camp, year):
    """惰性读取 snapshot_<year>.json 中各州城市化、铁路与电车信息（带缓存）。"""
    cache = camp.setdefault("_urban_cache", {})
    if year in cache:
        return cache[year]
    out = []
    fdir = camp.get("dir") or camp.get("folder_dir") or ""
    p = os.path.join(fdir, "data", f"snapshot_{year}.json") if fdir else ""
    if p and os.path.isfile(p):
        sn = _load_json(p) or {}
        sf_map = sn.get("state_facts") or {}
        sid_map = sn.get("state_id_map") or {}
        for sid, info in sid_map.items():
            if not isinstance(info, dict) or not info.get("name"):
                continue
            sf = sf_map.get(str(sid)) or {}
            out.append({
                "name": info["name"],
                "region": info.get("region") or "",
                "urban_lv": int(sf.get("urban_lv") or 0),
                "rail_key": sf.get("rail_key") or "",
                "tram": bool(sf.get("tram")),
            })
    cache[year] = out
    return out


def _camp_minor_laws(camp, year):
    """惰性读取 constitution_<year>.json 中的社会演进单行小法律列表 [(领域, 标题)]。"""
    cache = camp.setdefault("_minor_laws_cache", {})
    if year in cache:
        return cache[year]
    out = []
    fdir = camp.get("dir") or camp.get("folder_dir") or ""
    p = os.path.join(fdir, "data", f"constitution_{year}.json") if fdir else ""
    if p and os.path.isfile(p):
        c = _load_json(p) or {}
        for grp in (c.get("minor_law_groups") or []):
            if not isinstance(grp, dict):
                continue
            gtitle = grp.get("title") or ""
            for law in (grp.get("laws") or []):
                if isinstance(law, dict) and law.get("title"):
                    out.append((gtitle, law["title"]))
    cache[year] = out
    return out


def _camp_battles(camp, year):
    """惰性读取 magazine_data_<year>.json 中的玩家参战战役摘要。"""
    cache = camp.setdefault("_battles_cache", {})
    if year in cache:
        return cache[year]
    out = []
    fdir = camp.get("dir") or camp.get("folder_dir") or ""
    p = os.path.join(fdir, "data", f"magazine_data_{year}.json") if fdir else ""
    if p and os.path.isfile(p):
        md = _load_json(p) or {}
        for b in (md.get("battles") or []):
            if not isinstance(b, dict) or not b.get("place"):
                continue
            atk = b.get("attacker") or {}
            dfd = b.get("defender") or {}
            out.append({
                "war": str(b.get("war")) if b.get("war") is not None else "",
                "place": b.get("place") or "",
                "start_date": b.get("start_date") or "",
                "status": b.get("status") or "",
                "naval": bool(b.get("naval")),
                "atk": atk.get("country") or "",
                "atk_cmd": atk.get("commander") or "",
                "dfd": dfd.get("country") or "",
                "dfd_cmd": dfd.get("commander") or "",
                "dead": (atk.get("dead") or 0) + (dfd.get("dead") or 0),
            })
    cache[year] = out
    return out


def _politics_lines(camp, period):
    """【政局与权力变迁】：执政联盟沿革、利益集团势力消长、全国大选、激进运动与搁浅法案。"""
    ys = [y for y in camp["years"] if period["start"] <= y <= period["end"]]
    if not ys:
        return "", False, False
    lines = []
    # 1. 执政联盟历次变动（按集团集合比对，忽略同联盟内顺位微调）
    coalitions = []
    for y in ys:
        igs = camp["facts"][y].get("interest_groups") or []
        gov = [g["name"] for g in igs if g.get("in_gov")]
        if gov and (not coalitions or set(coalitions[-1][1]) != set(gov)):
            coalitions.append((y, gov))
    if coalitions:
        if len(coalitions) == 1:
            lines.append(f"执政联盟：全程由{'、'.join(coalitions[0][1])}联合执政。")
        else:
            chain = " → ".join(f"{y}年{'、'.join(gs)}" for y, gs in coalitions[:6])
            lines.append(f"执政联盟沿革：{chain}。")

    # 2. 利益集团势力起止对照（突出起止格局与显著消长）
    f0 = camp["facts"].get(period["start"] - 1) or camp["facts"][ys[0]]
    f1 = camp["facts"][ys[-1]]
    igs0 = {g["name"]: g for g in (f0.get("interest_groups") or [])}
    igs1 = {g["name"]: g for g in (f1.get("interest_groups") or [])}
    if igs1:
        top_end = [
            f"{g['name']} {g['clout']:.1f}%" + ("（执政）" if g["in_gov"] else "")
            for g in (f1.get("interest_groups") or [])[:4] if g["clout"] > 0
        ]
        if top_end:
            lines.append(f"期末势力格局（{ys[-1]}年）：" + "、".join(top_end) + "。")
        shifts = []
        for nm in set(igs0) | set(igs1):
            c0 = igs0[nm]["clout"] if nm in igs0 else 0.0
            c1 = igs1[nm]["clout"] if nm in igs1 else 0.0
            if abs(c1 - c0) >= 6.0:
                shifts.append((abs(c1 - c0), f"{nm} {c0:.1f}% → {c1:.1f}%"))
        shifts.sort(reverse=True)
        if shifts:
            lines.append("主要集团势力消长：" + "；".join(txt for _, txt in shifts[:4]) + "。")

    # 3. 本卷大选
    has_election = False
    seen_el = set()
    for y in ys:
        el = camp["facts"][y].get("election") or {}
        edate = el.get("date")
        if not edate or edate in seen_el or not el.get("parties"):
            continue
        ey, em, _ = _date_parts(edate)
        if ey and not (period["start"] - 1 <= ey <= period["end"]):
            continue
        seen_el.add(edate)
        has_election = True
        tv = el.get("total_votes") or 1.0
        tv_txt = f"{tv / 1e4:.2f}万票" if tv >= 1e4 else f"{tv:,.0f}票"
        p_txt = "、".join(f"{nm} {v / tv * 100:.1f}%" for nm, v in el["parties"][:4] if tv > 0)
        lines.append(f"全国大选（{_date_cn(edate)}，总票数 {tv_txt}）：{p_txt}。")

    # 4. 重大政治运动与革命暗流
    has_movement_crisis = False
    mv_peaks = {}
    for y in ys:
        for mv in (camp["facts"][y].get("movements") or []):
            prog = mv.get("cw_progress")
            rad = mv.get("radicalism") or 0.0
            if (isinstance(prog, (int, float)) and prog >= 0.15) or rad >= 0.65:
                key = mv["name"]
                score = (prog or 0.0) * 10 + rad
                old = mv_peaks.get(key)
                if old is None or score > old[0]:
                    mv_peaks[key] = (score, y, mv)
    if mv_peaks:
        mv_bits = []
        for _sc, my, mv in sorted(mv_peaks.values(), key=lambda x: -x[0])[:3]:
            prog = mv.get("cw_progress")
            if isinstance(prog, (int, float)) and prog >= 0.15:
                has_movement_crisis = True
                mv_bits.append(f"{my}年{mv['name']}（{mv['ideology'] or '政治运动'}，革命进程 {prog * 100:.0f}%）")
            else:
                mv_bits.append(f"{my}年{mv['name']}（激进度 {mv['radicalism'] * 100:.0f}%）")
        lines.append("政治运动与激进暗流：" + "；".join(mv_bits) + "。")

    # 5. 撤回或受阻法案
    withdrawn = []
    for y in ys:
        for lk in (camp["facts"][y].get("laws_withdrawn") or []):
            zh = J.law_zh(lk)
            if zh and zh not in withdrawn:
                withdrawn.append(zh)
    if withdrawn:
        lines.append("撤回改革法案：" + "、".join(_law_text(x) for x in withdrawn[:4]) + "。")
    return "\n".join(lines), has_election, has_movement_crisis


def _finance_lines(camp, period):
    """【金融、物价与实业】：国家破产、股市牛熊、通胀与实际 GDP、龙头企业演进。"""
    ys = [y for y in camp["years"] if period["start"] <= y <= period["end"]]
    if not ys:
        return "", False
    lines = []
    has_bk = False
    # 1. 国家破产
    bk_seen = set()
    for y in ys:
        bk = camp["facts"][y].get("bankruptcy") or {}
        if bk.get("declared_this_year") or (bk.get("active") and bk.get("start_date")):
            sd = bk.get("start_date") or str(y)
            by, _bm, _bd = _date_parts(sd)
            if sd not in bk_seen and (not by or period["start"] <= by <= period["end"] or bk.get("declared_this_year")):
                bk_seen.add(sd)
                has_bk = True
                pre_y = y - 1
                p0 = (camp["facts"].get(pre_y) or {}).get("prestige")
                p1 = camp["facts"][y].get("prestige")
                p_note = (f"，国家威望由 {p0} 跌至 {p1}" if p0 and p1 and p1 < p0 else "")
                lines.append(f"国家破产：{_date_cn(sd)}宣布破产，国债清零{p_note}。")

    # 2. 股市行情
    sm_pts = [(y, camp["facts"][y]["stock_market"]) for y in ys
              if (camp["facts"][y].get("stock_market") or {}).get("idx") is not None]
    if sm_pts:
        y0, s0 = sm_pts[0]
        y1, s1 = sm_pts[-1]
        if len(sm_pts) == 1:
            line = f"证券市场：{y1}年股指收报 {s1['idx']:.1f}"
        else:
            d = _dir_pct(s0["idx"], s1["idx"])
            line = f"证券市场：股指由{y0}年 {s0['idx']:.1f} 变至{y1}年 {s1['idx']:.1f}" + (f"（{d}）" if d else "")
        extremes = []
        crashes = [(y, s["chg"]) for y, s in sm_pts if isinstance(s.get("chg"), (int, float)) and s["chg"] <= -10.0]
        booms = [(y, s["chg"]) for y, s in sm_pts if isinstance(s.get("chg"), (int, float)) and s["chg"] >= 18.0]
        if crashes:
            cy, cc = min(crashes, key=lambda x: x[1])
            extremes.append(f"{cy}年大跌 {cc:+.1f}%")
        if booms:
            by2, bc = max(booms, key=lambda x: x[1])
            extremes.append(f"{by2}年大涨 {bc:+.1f}%")
        if extremes:
            line += "；其间" + "、".join(extremes)
        lines.append(line + "。")

        # 龙头企业与兼并
        c_end = s1.get("companies") or []
        c_start = s0.get("companies") or []
        if c_end:
            if c_start and set(c_start[:3]) != set(c_end[:3]):
                lines.append(f"龙头实业更迭：{y0}年代表企业为{'、'.join(c_start[:3])}；{y1}年为{'、'.join(c_end[:4])}。")
            else:
                lines.append(f"代表上市企业：{'、'.join(c_end[:4])}。")
        mergers = [ev["desc"] for _y, s in sm_pts for ev in (s.get("events") or [])
                   if ev.get("type") == "merger" and ev.get("desc")]
        if mergers:
            lines.append("企业并购：" + " ".join(mergers[:2]))

    # 3. 通胀与实际 GDP
    pi_pts = [(y, camp["facts"][y]["price_index"]) for y in ys
              if (camp["facts"][y].get("price_index") or {}).get("real_gdp") is not None]
    if len(pi_pts) >= 2:
        ry0, p0 = pi_pts[0]
        ry1, p1 = pi_pts[-1]
        rg0 = _money_units(camp["facts"][ry0], p0["real_gdp"])
        rg1 = _money_units(camp["facts"][ry1], p1["real_gdp"])
        rd = _dir_pct(p0["real_gdp"], p1["real_gdp"])
        infls = [(y, p["inflation"]) for y, p in pi_pts if isinstance(p.get("inflation"), (int, float))]
        hi_in = [x for x in infls if x[1] >= 6.0]
        lo_in = [x for x in infls if x[1] <= -6.0]
        in_bits = []
        if hi_in:
            iy, iv = max(hi_in, key=lambda x: x[1])
            in_bits.append(f"{iy}年通胀峰值 {iv:+.1f}%")
        if lo_in:
            dy, dv = min(lo_in, key=lambda x: x[1])
            in_bits.append(f"{dy}年通缩 {dv:+.1f}%")
        tail = ("；物价脉冲：" + "、".join(in_bits)) if in_bits else ""
        lines.append(
            f"扣除通胀实际产出（{ry0} → {ry1}年）：实际GDP由{_fmt_money(camp['facts'][ry0], rg0)}"
            f"增至{_fmt_money(camp['facts'][ry1], rg1)}" + (f"（{rd}）" if rd else "") + tail + "。"
        )
    return "\n".join(lines), has_bk


def _diplomacy_lines(camp, period):
    """【外交格局】：列强位次变化、重要盟约/宿敌/禁运与附属国动态。"""
    ys = [y for y in camp["years"] if period["start"] <= y <= period["end"]]
    if not ys:
        return ""
    lines = []
    # 列强位次
    gp_pts = [(y, camp["facts"][y]["gp_rank"]) for y in ys if camp["facts"][y].get("gp_rank")]
    if gp_pts:
        chain = []
        for y, g in gp_pts:
            lbl = f"第{g['pos']}列强" if g.get("rank") == "great_power" else f"位次{g['pos']}"
            if not chain or chain[-1][1] != lbl:
                chain.append((y, lbl))
        if chain:
            lines.append("国际位次：" + " → ".join(f"{y}年{lbl}" for y, lbl in chain[:4]) + "。")
    # 重要外交阵线（按类型汇总本卷出现过的对象）
    by_act = {}
    for y in ys:
        for act, other in (camp["facts"][y].get("pacts") or []):
            by_act.setdefault(act, [])
            if other not in by_act[act]:
                by_act[act].append(other)
    pact_bits = []
    for act in ("alliance", "defensive_pact", "customs_union", "trade_agreement", "rivalry", "embargo"):
        if by_act.get(act):
            pact_bits.append(f"{_MAJOR_PACT_ZH[act]}：{'、'.join(by_act[act][:4])}")
    if pact_bits:
        lines.append("外交阵线：" + "；".join(pact_bits) + "。")
    # 期末附属国
    f1 = camp["facts"][ys[-1]]
    if f1.get("subjects"):
        lines.append(f"期末附属国（{ys[-1]}年）：{'、'.join(f1['subjects'][:5])}。")
    return "\n".join(lines)


def _region_lines(camp, period):
    """【地方、城市化与治理】：城镇等级、铁路电车、工业污染、未整合疆域、重点州令与单行法规。"""
    ys = [y for y in camp["years"] if period["start"] <= y <= period["end"]]
    if not ys:
        return "", False
    lines = []
    y0_ref = (period["start"] - 1) if (period["start"] - 1) in camp["facts"] else ys[0]
    y1 = ys[-1]

    # 1. 城镇化与铁路/电车（来自 snapshot state_facts）
    u0 = {x["name"]: x for x in _camp_urban_facts(camp, y0_ref)}
    u1 = _camp_urban_facts(camp, y1)
    if u1:
        top_u = sorted(u1, key=lambda x: -x["urban_lv"])[:3]
        if top_u and top_u[0]["urban_lv"] >= 3:
            u_bits = []
            for st in top_u:
                if st["urban_lv"] < 2:
                    continue
                prev_lv = u0.get(st["name"], {}).get("urban_lv")
                if prev_lv is not None and prev_lv != st["urban_lv"]:
                    u_bits.append(f"{st['name']}（城镇规模 {prev_lv} → {st['urban_lv']}）")
                else:
                    u_bits.append(f"{st['name']}（城镇规模 {st['urban_lv']}）")
            if u_bits:
                lines.append("核心城市带：" + "、".join(u_bits) + "。")
        rail_sts = [st["name"] for st in u1 if st.get("rail_key")]
        tram_sts = [st["name"] for st in u1 if st.get("tram")]
        infra_bits = []
        if rail_sts:
            infra_bits.append(f"铁路通达 {len(rail_sts)} 州（如{'、'.join(rail_sts[:3])}）")
        if tram_sts:
            infra_bits.append(f"有轨电车覆盖 {len(tram_sts)} 州")
        if infra_bits:
            lines.append("交通市政：" + "，".join(infra_bits) + "。")

    # 2. 工业烟尘污染、战后荒废与未整合边疆/殖民地
    f1 = camp["facts"][y1]
    sdet = f1.get("state_details") or []
    hi_pol = sorted([(s["pollution"], s["name"]) for s in sdet if s["pollution"] >= 10.0], reverse=True)
    if hi_pol:
        lines.append("工业烟尘重镇：" + "、".join(f"{nm}（污染度 {val:.1f}）" for val, nm in hi_pol[:3]) + "。")
    hi_dev = []
    for y in ys:
        for s in (camp["facts"][y].get("state_details") or []):
            if s["devastation"] >= 15.0:
                hi_dev.append((s["devastation"], y, s["name"]))
    if hi_dev:
        hi_dev.sort(reverse=True)
        seen_d = []
        for val, dy, nm in hi_dev:
            if nm not in {x[0] for x in seen_d}:
                seen_d.append((nm, dy, val))
            if len(seen_d) >= 3:
                break
        lines.append("战乱荒废州份：" + "、".join(f"{dy}年{nm}（荒废 {val:.0f}%）" for nm, dy, val in seen_d) + "。")
    uninc = [s["name"] for s in sdet if s["incorporation"] < 0.99]
    if uninc:
        lines.append(f"未整合疆域/边疆：{'、'.join(uninc[:4])}。")

    # 3. 重点州令与国家机构
    dec_counts = {}
    for y in ys:
        for st_nm, d_nm in (camp["facts"][y].get("state_decrees") or []):
            dec_counts[(st_nm, d_nm)] = dec_counts.get((st_nm, d_nm), 0) + 1
    if dec_counts:
        top_dec = sorted(dec_counts.items(), key=lambda kv: -kv[1])[:4]
        lines.append("地方重点政令：" + "、".join(f"{st}「{dn}」" for (st, dn), _c in top_dec) + "。")
    inst = f1.get("institution_levels") or {}
    if inst:
        inst_bits = [f"{_INSTITUTION_ZH.get(k, k)} {int(v)} 级" for k, v in sorted(inst.items())]
        lines.append("国家治理机构：" + "、".join(inst_bits[:5]) + "。")

    # 4. 本卷新增单行社会法规（diff constitution_<start-1> vs constitution_<end>）
    ml0 = {t for _, t in _camp_minor_laws(camp, y0_ref)} if y0_ref != ys[0] else set()
    ml1 = _camp_minor_laws(camp, y1)
    new_ml = [t for _, t in ml1 if t not in ml0]
    has_minor = False
    if new_ml:
        has_minor = True
        picked = new_ml[:5]
        label = "本卷新增社会单行法规" if ml0 else "现行代表性社会单行法规"
        lines.append(f"{label}（共 {len(new_ml)} 部，择要）：" + "、".join(f"《{t}》" for t in picked) + "。")
    return "\n".join(lines), has_minor


def _turning_point_lines(camp, period):
    """【结构转折提要】：程序跨字段交叉提炼 2—4 条客观结构因果锚点。"""
    ys = [y for y in camp["years"] if period["start"] <= y <= period["end"]]
    if len(ys) < 2:
        return ""
    f0 = camp["facts"].get(period["start"] - 1) or camp["facts"][ys[0]]
    f1 = camp["facts"][ys[-1]]
    pts = []

    # 1. 赤字/利息峰值 → 破产链
    bk_year = None
    for y in ys:
        bk = camp["facts"][y].get("bankruptcy") or {}
        if bk.get("declared_this_year"):
            by, _, _ = _date_parts(bk.get("start_date") or "")
            bk_year = by or y
            break
    if bk_year:
        pre_ys = [y for y in ys if y <= bk_year]
        peak_int = 0.0
        peak_def = 0.0
        for y in pre_ys:
            fis = camp["facts"][y].get("fiscal") or {}
            iv = float((fis.get("spending_shares") or {}).get("interest") or 0.0)
            dv = float(fis.get("balance_pct_gdp") or 0.0)
            if iv > peak_int:
                peak_int = iv
            if dv < peak_def:
                peak_def = dv
        if peak_int >= 15.0 or peak_def <= -10.0:
            pts.append(
                f"财政破产因果：破产前赤字率最高达 GDP {abs(peak_def):.1f}%、国债利息吞噬岁出 {peak_int:.1f}%，"
                f"终致 {bk_year} 年宣布破产、债务归零而威望重挫。"
            )

    # 2. 工业化/职业结构拐点（自给农骤降 vs 劳工/技工跃升）
    p0 = dict(f0.get("professions") or [])
    p1 = dict(f1.get("professions") or [])
    peas0, peas1 = p0.get("peasants", 0.0), p1.get("peasants", 0.0)
    lab0, lab1 = p0.get("laborers", 0.0), p1.get("laborers", 0.0)
    if peas0 - peas1 >= 12.0 or lab1 - lab0 >= 12.0:
        pts.append(
            f"产业与职业转型：自给农占比由 {peas0:.1f}% 降至 {peas1:.1f}%，劳工由 {lab0:.1f}% 升至 {lab1:.1f}%，"
            "农村自给格局加速向雇佣劳动转型。"
        )

    # 3. 内战与危机叠加年（内战 + 股灾/高通胀/疆域剧变）
    for s, _e, w in _period_wars(camp, period):
        if w.get("civil_war"):
            cw_mvs = []
            for cy in range(max(period["start"], s - 1), s + 1):
                for mv in (camp["facts"].get(cy, {}).get("movements") or []):
                    if (mv.get("cw_progress") or 0) >= 0.40:
                        cw_mvs.append(f"{cy}年{mv['name']}（{mv['cw_progress'] * 100:.0f}%）")
            mv_note = f"战前{'、'.join(cw_mvs[:2])}酝酿已深；" if cw_mvs else ""
            shock_bits = []
            for cy in (s, s + 1):
                fc = camp["facts"].get(cy) or {}
                sm = fc.get("stock_market") or {}
                pi = fc.get("price_index") or {}
                if isinstance(sm.get("chg"), (int, float)) and sm["chg"] <= -10.0:
                    shock_bits.append(f"{cy}年股市暴跌 {sm['chg']:+.1f}%")
                if isinstance(pi.get("inflation"), (int, float)) and pi["inflation"] >= 8.0:
                    shock_bits.append(f"{cy}年战时通胀 {pi['inflation']:+.1f}%")
            sh_note = ("期间叠加" + "、".join(shock_bits)) if shock_bits else ""
            pts.append(
                f"内战冲击链：{mv_note}{s}年{w.get('self_name') or '内战方'}与{_join(w['opponents'], 2)}爆发内战"
                + (f"，{sh_note}" if sh_note else "") + "。"
            )
            break

    # 4. 总量扩张与民生改善落差
    g0, g1 = _money_units(f0, f0.get("gdp")), _money_units(f1, f1.get("gdp"))
    if g0 and g1 and f0.get("sol") and f1.get("sol"):
        gdp_pct = (g1 - g0) / abs(g0) * 100.0
        sol_diff = f1["sol"] - f0["sol"]
        if gdp_pct >= 50.0 and sol_diff <= 0.5:
            pts.append(
                f"增长与民生剪刀差：本卷GDP大增 {gdp_pct:.1f}%，但生活水平由 {f0['sol']} 变至 {f1['sol']}，"
                "产出扩张尚未同步兑现为普遍民生红利。"
            )
    return "\n".join(f"- {x}" for x in pts[:4])


def _war_lines(camp, period):
    lines = []
    # 汇总本卷内所有战争目的与战役，按 war_id 索引
    goals_by_war = {}
    battles_by_war = {}
    for y in camp["years"]:
        if not (period["start"] <= y <= period["end"]):
            continue
        for g in (camp["facts"][y].get("war_goals") or []):
            wid = str(g.get("war"))
            rec = goals_by_war.setdefault(wid, {})
            # 已实现覆盖进行中
            nl = g.get("nl") or ""
            if nl and (nl not in rec or g.get("status") == "executed"):
                rec[nl] = g.get("status") or ""
        for b in _camp_battles(camp, y):
            if b.get("war"):
                battles_by_war.setdefault(b["war"], []).append(b)
    for s, e, w in _period_wars(camp, period):
        cost = _money_units(camp["facts"].get(s) or camp["first"], w["cost"])
        if w["peace_year"]:
            span = f"{s}—{w['peace_year']}"
        elif e and e > s and e < camp["end"]:
            span = f"{s}—{e}"
        elif e and e == s and e < camp["end"]:
            span = f"{s} 年"
        else:
            span = f"{s} 年起"
        tag_txt = "（内战）" if w.get("civil_war") else ""
        self_nm = w.get("self_name") or ""
        fs = camp["facts"].get(s) or camp["first"]
        ref_names = {n for n in (fs.get("player"), fs.get("full_name"), camp.get("full_name")) if n}
        if w.get("civil_war") and self_nm and (
                self_nm not in ref_names or any(o in ref_names for o in (w.get("opponents") or []))):
            party_col = f"我方（{self_nm}）对 {_join(w['opponents'], 4)}"
        else:
            party_col = f"对手：{_join(w['opponents'], 4)}"
        lines.append(
            f"{span}{tag_txt}｜{party_col}｜我国阵亡 {_fmt_people(w['player_dead'])}，"
            f"对方 {_fmt_people(w['enemy_dead'])}｜耗资 {_fmt_money(fs, cost)}"
            f"｜参战方 {w['participant_count']} 国")
        gmap = goals_by_war.get(str(w["id"])) or {}
        if gmap:
            g_bits = [
                f"{nl}{'（已实现）' if st == 'executed' else ''}"
                for nl, st in list(gmap.items())[:4]
            ]
            lines.append("  战争目的：" + "；".join(g_bits))
        bs = battles_by_war.get(str(w["id"])) or []
        if bs:
            top_b = sorted(bs, key=lambda x: -x["dead"])[:2]
            b_bits = []
            for b in top_b:
                kind = "海战" if b["naval"] else "陆战"
                cmds = "/".join(x for x in (b["atk_cmd"], b["dfd_cmd"]) if x)
                b_bits.append(f"{_date_cn(b['start_date'])}{b['place']}{kind}" + (f"（将领：{cmds}）" if cmds else ""))
            lines.append("  代表战役：" + "；".join(b_bits))
    return "\n".join(lines)


def _law_lines(camp, period):
    new, old = [], []
    for y in camp["years"]:
        if not (period["start"] <= y <= period["end"]):
            continue
        f = camp["facts"][y]
        new.extend(J.law_zh(k) for k in f["enacted"])
        old.extend(J.law_zh(k) for k in f["repealed"])
    if not new and not old:
        f0 = camp["facts"].get(period["start"] - 1) or camp["facts"][period["start"]]
        f1 = camp["facts"][period["end"]]
        new = _law_names(f1["laws"] - f0["laws"])
        old = _law_names(f0["laws"] - f1["laws"])
    bits = []
    if new:
        bits.append("本期颁行：" + "、".join(_law_text(x) for x in new))
    if old:
        bits.append("本期废止：" + "、".join(_law_text(x) for x in old))
    return "；".join(bits)


def _society_lines(camp, period):
    f0 = camp["facts"].get(period["start"] - 1) or camp["facts"][period["start"]]
    f1 = camp["facts"][period["end"]]
    lines = []
    if f1["professions"]:
        top = f1["professions"][:4]
        lines.append("职业构成：" + "、".join(
            f"{J.POP_TYPE_NAMES.get(n, n)} {p:.1f}%" for n, p in top))
    if f1["pop_cultures"]:
        lines.append("文化构成：" + "、".join(
            f"{n} {p:.1f}%" for n, p in f1["pop_cultures"][:4]))
    if f1["pop_religions"]:
        lines.append("宗教构成：" + "、".join(
            f"{J.RELIGION_NAMES.get(n, n)} {p:.1f}%" for n, p in f1["pop_religions"][:3]))
    flows = []
    for y in (period["end"], period["start"]):
        for src, dest in camp["facts"][y].get("emigration") or []:
            item = f"{src} → {'、'.join(dest[:2])}"
            if item not in flows:
                flows.append(item)
    if flows:
        lines.append("人口流向：" + "；".join(flows[:3]))
    lines.append("识字率：" + f"{_pct_text(f0['literacy'], 2)} → {_pct_text(f1['literacy'], 2)}")
    lines.append("生活水平：" + f"{f0['sol']} → {f1['sol']}")
    epi = []
    for y in camp["years"]:
        if period["start"] <= y <= period["end"]:
            for o in camp["facts"][y]["epidemic"]["outbreaks"]:
                if o["since"] == y:
                    where = "、".join(o["states"][:3])
                    epi.append(f"{o['disease']}（{y} 年起，{where}，病殁 {_fmt_people(o['deaths'])}）")
    if epi:
        lines.append("疫病：" + "；".join(epi[:3]))
    return "\n".join(lines)


def _tech_lines(camp, period):
    f0 = camp["facts"].get(period["start"] - 1) or camp["facts"][period["start"]]
    f1 = camp["facts"][period["end"]]
    new = [t for t in f1["techs"] if t not in f0["techs"]]
    if not new:
        return ""
    return "本期投入使用：" + "、".join(new[:12])


def _world_lines(camp, period):
    wars = [w for w in all_wars(camp)
            if not w["player"] and w["great_power"]
            and period["start"] <= (w["start_year"] or 0) <= period["end"]]
    lines = []
    for w in wars[:4]:
        lines.append(f"{w['start_year']} 年：{_join(w['opponents'], 2)}与{_join(w['allies'], 2)}交战")
    return "\n".join(lines)


def _volume_name_span(camp, period):
    """返回本卷起止国号 (start_name, end_name) 与沿革列表 [(year, name), ...]。"""
    ys = [y for y in camp["years"] if period["start"] <= y <= period["end"]]
    names = []
    for y in ys:
        f = camp["facts"][y]
        nm = f.get("full_name") or f.get("player") or ""
        if nm and (not names or names[-1][1] != nm):
            names.append((y, nm))
    start_nm = names[0][1] if names else (camp.get("full_name") or "")
    end_nm = names[-1][1] if names else start_nm
    return start_nm, end_nm, names


def _volume_polity_and_rulers(camp, period):
    """本卷当期国名、政体与元首沿革 (根治改制更名后跨卷沿用错位称谓的问题)。"""
    ys = [y for y in camp["years"] if period["start"] <= y <= period["end"]]
    _sn, _en, names = _volume_name_span(camp, period)
    govts, rulers = [], []
    for y in ys:
        f = camp["facts"][y]
        g = f.get("govt") or ""
        if g and (not govts or govts[-1][1] != g):
            govts.append((y, g))
        r = f.get("ruler") or ""
        if r and (not rulers or rulers[-1][1] != r):
            rulers.append((y, r, f.get("ruler_title") or "", f.get("ruler_ig") or ""))
    if len(names) <= 1:
        n_name = names[0][1] if names else (camp.get("full_name") or "")
        name_part = f"本卷国名：全程为{n_name}" if n_name else ""
    else:
        name_part = "本卷国名沿革：" + " → ".join(f"{y}年起为{nm}" for y, nm in names)
    if len(govts) <= 1:
        g_name = govts[0][1] if govts else (camp["last"].get("govt") or "")
        polity_part = f"本卷政体：全程为{g_name}"
    else:
        polity_part = "本卷政体沿革：" + " → ".join(f"{y}年起为{g}" for y, g in govts)
    if rulers:
        r_bits = [_ruler_phrase(r, title, ig, year=y) for y, r, title, ig in rulers]
        ruler_part = "本卷元首：" + " → ".join(r_bits)
    else:
        ruler_part = ""
    parts_lines = [x for x in (name_part, polity_part, ruler_part) if x]
    line = "\n".join(parts_lines)
    start_govt = govts[0][1] if govts else ""
    end_govt = govts[-1][1] if govts else ""
    ruler_names = [r for _y, r, _t, _ig in rulers]
    return line, start_govt, end_govt, ruler_names


def _dir_pct(a, b):
    """相对增减方向文案，如「增长 51.4%」「下降 8.8%」「基本持平」。"""
    if not isinstance(a, (int, float)) or not isinstance(b, (int, float)) or a == 0:
        return ""
    pct = (b - a) / abs(a) * 100.0
    if abs(pct) < 0.05:
        return "基本持平"
    return f"增长 {pct:.1f}%" if pct > 0 else f"下降 {abs(pct):.1f}%"


def _dir_pp(a, b, digits=1, unit="个百分点"):
    """百分点/绝对差值方向文案，如「上升 21.18 个百分点」「下降 26.8 个百分点」。"""
    if not isinstance(a, (int, float)) or not isinstance(b, (int, float)):
        return ""
    diff = b - a
    if abs(diff) < 10 ** (-digits) * 0.5:
        return "基本持平"
    verb = "上升" if diff > 0 else "下降"
    return f"{verb} {abs(diff):.{digits}f} {unit}".strip()


def _volume_summary_line(camp, period):
    """预计算本卷核心指标起止变化及明确方向词 (杜绝模型把下降误写成上升)。"""
    f0 = camp["facts"][period["start"]]
    f1 = camp["facts"][period["end"]]
    y0, y1 = period["start"], period["end"]
    bits = []
    g0, g1 = _money_units(f0, f0.get("gdp")), _money_units(f1, f1.get("gdp"))
    if g0 and g1:
        d = _dir_pct(g0, g1)
        bits.append(f"GDP {_fmt_money(f0, g0)} → {_fmt_money(f1, g1)}" + (f"（{d}）" if d else ""))
    if f0.get("pop") and f1.get("pop"):
        d = _dir_pct(f0["pop"], f1["pop"])
        bits.append(f"人口 {_fmt_pop(f0['pop'])} → {_fmt_pop(f1['pop'])}" + (f"（{d}）" if d else ""))
    if f0.get("sol") is not None and f1.get("sol") is not None:
        d = _dir_pp(f0["sol"], f1["sol"], digits=2, unit="")
        bits.append(f"生活水平 {f0['sol']} → {f1['sol']}" + (f"（{d}）" if d else ""))
    if f0.get("literacy") is not None and f1.get("literacy") is not None:
        d = _dir_pp(f0["literacy"], f1["literacy"], digits=2)
        bits.append(f"识字率 {_pct_text(f0['literacy'], 2)} → {_pct_text(f1['literacy'], 2)}"
                    + (f"（{d}）" if d else ""))
    if f0.get("radicals") is not None and f1.get("radicals") is not None:
        d = _dir_pp(f0["radicals"], f1["radicals"], digits=1)
        bits.append(f"激进派 {_pct_text(f0['radicals'], 1)} → {_pct_text(f1['radicals'], 1)}"
                    + (f"（{d}）" if d else ""))
    if f0.get("prestige") is not None and f1.get("prestige") is not None:
        bits.append(f"威望 {f0['prestige']} → {f1['prestige']}")
    return f"本卷关键走势（{y0} → {y1} 年）：" + "｜".join(bits)


def _fiscal_dominant(camp, period):
    """判定本卷财政主势: deficit / surplus / mixed / ''。"""
    deficits = surpluses = 0
    for y in camp["years"]:
        if not (period["start"] <= y <= period["end"]):
            continue
        bal = ((camp["facts"][y].get("fiscal") or {}).get("annual") or {}).get("balance")
        if isinstance(bal, (int, float)):
            if bal < 0:
                deficits += 1
            elif bal > 0:
                surpluses += 1
    if not deficits and not surpluses:
        return ""
    if deficits and not surpluses:
        return "deficit"
    if surpluses and not deficits:
        return "surplus"
    return "deficit" if deficits >= surpluses * 2 else ("surplus" if surpluses >= deficits * 2 else "mixed")


def _trade_dominant_status(camp, period):
    pts = _trade_points(camp, period["start"] - 1, period["end"])
    return str(pts[-1][1].get("status") or "") if pts else ""


def _has_epidemic_in_period(camp, period):
    for y in camp["years"]:
        if period["start"] <= y <= period["end"]:
            for o in camp["facts"][y]["epidemic"]["outbreaks"]:
                if o["since"] == y:
                    return True
    return False


def _has_territory_change_in_period(camp, period):
    for y in camp["years"]:
        if period["start"] <= y <= period["end"] and (y - 1) in camp["facts"]:
            fa, fb = camp["facts"][y - 1], camp["facts"][y]
            if (set(_state_map_of(fa)) != set(_state_map_of(fb))
                    or set(_subject_map_of(fa)) != set(_subject_map_of(fb))):
                return True
    return False


def subsections(camp, period):
    """兼容旧接口: 返回本卷实有材料的专题维度名列表。"""
    out = ["政治与制度", "经济与财政", "社会与人口"]
    f0 = camp["facts"].get(period["start"] - 1) or camp["facts"][period["start"]]
    f1 = camp["facts"][period["end"]]
    has_foreign = bool(
        _period_wars(camp, period)
        or f1["subjects"] or f1["rivals"]
        or f1["treaties"] != f0["treaties"]
        or f1["prestige"] != f0["prestige"])
    if has_foreign:
        out.append("对外关系与战争")
    new_tech = [t for t in f1["techs"] if t not in f0["techs"]]
    if new_tech or abs((f1["literacy"] or 0) - (f0["literacy"] or 0)) >= 1.0:
        out.append("技术与文化")
    return out


def volume_sections_block(camp, period):
    """按「无则不发」原则组装本卷全部实有史料块，返回 (sections_txt, parts_dict)。"""
    indicators = _indicator_lines(camp, period)
    politics, has_election, has_movement_crisis = _politics_lines(camp, period)
    fiscal = _fiscal_lines(camp, period)
    finance, has_bankruptcy = _finance_lines(camp, period)
    trade = _trade_lines(camp, period)
    ledger_list = ledger_rows(camp, period["start"], period["end"], EVENT_CAP)
    ledger = "\n".join(ledger_list)
    wars = _war_lines(camp, period)
    diplomacy = _diplomacy_lines(camp, period)
    laws = _law_lines(camp, period)
    society = _society_lines(camp, period)
    regions, has_minor_laws = _region_lines(camp, period)
    tech = _tech_lines(camp, period)
    world = _world_lines(camp, period)
    turning = _turning_point_lines(camp, period)

    blocks = [f"【逐年国情】\n{indicators}"]
    if turning:
        blocks.append(f"【结构转折提要】\n{turning}")
    if politics:
        blocks.append(f"【政局与权力变迁】\n{politics}")
    if fiscal:
        blocks.append(f"【财政收支】\n{fiscal}")
    if finance:
        blocks.append(f"【金融、物价与实业】\n{finance}")
    if trade:
        blocks.append(f"【对外贸易】\n{trade}")
    if ledger:
        blocks.append(f"【大事编年】\n{ledger}")
    if wars:
        blocks.append(f"【本卷战事】\n{wars}")
    if diplomacy:
        blocks.append(f"【外交格局】\n{diplomacy}")
    if laws:
        blocks.append(f"【制度与立法】\n{laws}")
    if society:
        blocks.append(f"【人口与社会】\n{society}")
    if regions:
        blocks.append(f"【地方、城市化与治理】\n{regions}")
    if tech:
        blocks.append(f"【技术演进】\n{tech}")
    if world:
        blocks.append(f"【同期世界】\n{world}")
    ys_p = [y for y in camp["years"] if period["start"] <= y <= period["end"]]
    voting_laws = {
        "law_landed_voting", "law_wealth_voting", "law_census_voting",
        "law_universal_suffrage", "law_labour_suffrage", "law_single_party_state",
    }
    has_elections = bool(has_election) or any(
        bool((camp["facts"][y].get("laws") or set()) & voting_laws)
        for y in ys_p
    )
    has_stock_market = any(
        k in finance for k in ("证券市场：", "代表上市企业：", "龙头实业更迭：")
    )
    has_inflation_gdp = ("扣除通胀实际产出" in finance)
    has_urban = ("核心城市带：" in regions)
    has_rail = ("铁路通达" in regions)
    has_tram = ("有轨电车" in regions)
    has_rail_or_tram = ("交通市政：" in regions) or has_rail or has_tram
    has_pollution = ("工业烟尘重镇：" in regions)
    has_decrees = ("地方重点政令：" in regions)
    has_gp_rank = ("国际位次：" in diplomacy)
    has_pacts = ("外交阵线：" in diplomacy)
    has_subjects = ("期末附属国" in diplomacy)

    parts = {
        "indicators": indicators, "turning": turning,
        "politics": politics, "has_election": has_election,
        "has_elections": has_elections,
        "has_movement_crisis": has_movement_crisis,
        "fiscal": fiscal, "finance": finance, "has_bankruptcy": has_bankruptcy,
        "has_stock_market": has_stock_market,
        "has_inflation_gdp": has_inflation_gdp,
        "trade": trade, "ledger": ledger, "ledger_count": len(ledger_list),
        "wars": wars, "diplomacy": diplomacy,
        "has_gp_rank": has_gp_rank, "has_pacts": has_pacts, "has_subjects": has_subjects,
        "laws": laws,
        "society": society, "regions": regions, "has_minor_laws": has_minor_laws,
        "has_urban": has_urban, "has_rail": has_rail, "has_tram": has_tram,
        "has_rail_or_tram": has_rail_or_tram,
        "has_pollution": has_pollution, "has_decrees": has_decrees,
        "tech": tech, "world": world,
    }
    return "\n\n".join(blocks), parts


def volume_block(camp, period, subsecs=None):
    """兼容 dry_run 与单测: 输出本卷完整史料快照文本。"""
    polity_line, _sg, _eg, _rs = _volume_polity_and_rulers(camp, period)
    summary_line = _volume_summary_line(camp, period)
    sections_txt, parts = volume_sections_block(camp, period)
    tier = PE.epilogue_density_tier(len(sections_txt), parts["ledger_count"], period["years"])
    lo, hi, _guide = PE.epilogue_volume_length(tier)
    return (
        f"【本卷概览】\n第{cn_no(period['no'])}卷｜{period['start']}—{period['end']} 年"
        f"（共 {period['years']} 年）\n"
        f"{polity_line}\n"
        f"{summary_line}\n\n"
        f"{sections_txt}\n\n"
        f"【篇幅档位】{tier}（约 {lo}—{hi} 字）"
    )


def volumes_digest(camp, parts):
    """各卷卷题、卷内专题节题与卷首句, 供序论与尾声统筹全书脉络。"""
    lines = []
    for p in parts:
        title = p.get("title") or _volume_title_fallback(p["no"])
        body = p.get("text") or ""
        first = _first_sentence(body)
        headings = re.findall(r"^###\s+(.+?)\s*$", body, re.M)
        sec_part = ("｜专题：" + "、".join(headings[:5])) if headings else ""
        lines.append(f"第{cn_no(p['no'])}卷《{title}》（{p['start']}—{p['end']}）"
                     f"{sec_part}｜卷首：{first}")
    return "\n".join(lines)


def _first_sentence(text):
    """卷首第一句: 先剥掉开头的标题行与 Markdown 记号, 再取到第一个句末标点。

    取不到句末标点时整段返回 (不硬截断, 避免把句子切成半句)。"""
    t = _strip_lead_headings(text)
    t = " ".join(t.split()).lstrip("#*>-　 ")
    if not t:
        return ""
    m = re.match(r"[^。！？]{4,160}[。！？]", t)
    return m.group(0) if m else t


def _strip_lead_headings(text):
    lines = (text or "").strip().split("\n")
    i = 0
    while i < len(lines):
        s = lines[i].strip()
        if not s or s.startswith("#") or re.match(r"^【(?:序论|导言|尾声|结语)】$", s):
            i += 1
            continue
        break
    return "\n".join(lines[i:]).strip()


# ---------------------------------------------------------------------------
# 同龄人: 样本人物
# ---------------------------------------------------------------------------

def person_of(camp):
    """按开局人口比例抽一个 1836 年出生的样本人物, 并按公民权法/宗教法判定同化与皈依。"""
    first = camp["first"]
    fi = first.get("family") or {}
    seed = _seed(camp["folder"], "person", camp["start"])
    folder = camp["folder"]

    culture, culture_pct = _weighted(first["pop_cultures"], seed)
    culture = culture or (first["primary_cultures"] or [folder])[0]
    if not culture_pct and first["pop_cultures"]:
        culture_pct = first["pop_cultures"][0][1]
    religion_raw, religion_pct = _weighted(first["pop_religions"], seed >> 3)
    religion = J.RELIGION_NAMES.get(religion_raw, religion_raw) if religion_raw else \
        (first["state_religion"] or "天主教")
    gender = "male" if (seed >> 5) % 2 == 0 else "female"

    culture_key = fi.get("culture_key") or ""

    name = _person_name(culture_key, seed, gender, camp)
    children = max(1, int(fi.get("children_count") or 1))
    rank = seed % children + 1
    birth_year = camp["start"]
    death_pct = fi.get("death_rate_pct")
    hazard = fi.get("hazard_excess_pct")
    age_at_death = _death_age(death_pct, hazard, fi.get("sol"), seed)
    # 寿数下限对齐封档年: 长会话的传主须活到封档年, 否则《同龄人》会提前收束
    age_at_death = max(age_at_death, camp["end"] - birth_year)

    person = {
        "name": name,
        "gender": gender,
        "gender_zh": "男" if gender == "male" else "女",
        "birth_year": birth_year,
        "culture": culture,
        "culture_pct": culture_pct,
        "culture_key": culture_key,
        "religion": religion,
        "religion_pct": religion_pct,
        "state": fi.get("region_name") or "",
        "region_key": fi.get("region_key") or "",
        "place": fi.get("hub_name") or "",
        "pop_type": fi.get("pop_type") or "",
        "father_job": J.POP_TYPE_NAMES.get(fi.get("pop_type") or "", fi.get("pop_type") or ""),
        "workplace": fi.get("workplace") or "",
        "rank_in_family": rank,
        "children_count": children,
        "literacy": fi.get("literacy_pct"),
        "sol": fi.get("sol"),
        "income": fi.get("income"),
        "expense": fi.get("expense"),
        "acceptance": fi.get("acceptance_status") or "",
        "education_law": fi.get("education_law") or "",
        "health_law": fi.get("health_law") or "",
        "birth_rate": fi.get("birth_rate_pct"),
        "death_rate": death_pct,
        "hazard": hazard,
        "engel": fi.get("engel_coefficient"),
        "goods": [g.get("name") for g in (fi.get("consumption_goods") or [])[:5]],
        "death_age": age_at_death,
        "death_year": birth_year + age_at_death,
        "seed": seed,
    }
    person.update(_assimilation(camp, person))
    person.update(_compute_peer_trajectory(camp, person))
    # 初始法权身份（与状态机同源）：仅作人物小传/约稿的事实起点；未成年人按出生年法况判定。
    try:
        laws0 = set((camp["facts"].get(birth_year) or {}).get("laws") or ())
        wl0 = LS.women_law_key(laws0)
        ident0 = LS.initial_identity(laws0, wl0, gender=gender,
                                     pop_type=person.get("pop_type") or "",
                                     is_newborn=True)
        person.update(ident0)
        person["women_law"] = wl0
        person["slavery_mode"] = LS.slavery_mode(laws0)
        person["initial_capabilities"] = LS.capabilities_for(
            ident0, wl0, gender=gender, marital_status="unmarried", children=0)
    except Exception as exc:
        J.log(f"同龄人初始法权身份构建失败({folder}): {exc!r}")
        person["_legal_error"] = repr(exc)
    # 接入生命事件库与逐年状态机模拟（借鉴 1in8b.life）
    try:
        bm = bio_mode_of(camp, person)
        sim_limit = min(person["death_year"], camp["end"] + 3) if bm == "full" else camp["end"]
        birth_life_cache = [_peer_living_at(camp, person, person["birth_year"])]

        def _sim_living_diff(y_cur, st_cur):
            cur_l = _peer_living_at(camp, person, y_cur, state_override=st_cur)
            txt = _peer_life_diff(birth_life_cache[0], cur_l, person.get("sol"), st_cur.get("sol"))
            birth_life_cache[0] = cur_l
            return txt

        sim = PEV.simulate_peer_life(
            camp, person, sim_limit,
            bio_mode=bm,
            urban_loader=_camp_urban_facts,
            all_wars_fn=all_wars,
            pick_workplace_fn=_pick_workplace_for_pop_type,
            job_verb_fn=_job_verb,
            living_diff_fn=_sim_living_diff,
        )
        if sim and sim.get("state_by_year"):
            person["state_by_year"] = sim["state_by_year"]
            if sim.get("sol_by_year"):
                person["sol_by_year"].update(sim["sol_by_year"])
                end_ref_y = min(camp["end"], person["death_year"])
                if end_ref_y in person["sol_by_year"]:
                    person["end_sol"] = person["sol_by_year"][end_ref_y]
            person["fired_events"] = sim.get("fired_events") or []
            person["migration_trail"] = sim.get("migration_trail") or []
            person["life_marks"] = sim.get("life_marks") or []
            person["family_marks"] = sim.get("family_marks") or []
            person["health_flags"] = sim.get("health_flags") or []
            if sim.get("final_tier"):
                person["tier_end"] = sim["final_tier"]
            person["legal_transitions"] = sim.get("legal_transitions") or {}
            person["final_legal_status"] = sim.get("final_legal_status")
            person["final_savings_mhc"] = sim.get("final_savings_mhc")
            person["final_home_tenure"] = sim.get("final_home_tenure")
            person["final_guardian_kind"] = sim.get("final_guardian_kind")
            person["final_capabilities"] = sim.get("final_capabilities")
    except Exception as exc:
        J.log(f"同龄人状态机模拟失败({folder}): {exc!r}")
        person["_sim_error"] = repr(exc)
    return person


def _person_name(culture_key, seed, gender, camp):
    try:
        from journal_save import culture_person_name_full
        for bump in range(6):
            rec = culture_person_name_full(culture_key, seed=seed + bump * 7919, gender=gender)
            if rec and rec[0] and rec[0] not in (camp["first"].get("ruler"),
                                                 camp["last"].get("ruler")):
                return rec[0]
    except Exception:
        pass
    return "无名"


def _death_age(death_pct, hazard, sol, seed):
    d = float(death_pct)
    if d >= 6:
        base = 46
    elif d >= 4:
        base = 54
    elif d >= 2.5:
        base = 60
    elif d >= 1.5:
        base = 66
    elif d >= 0.8:
        base = 72
    else:
        base = 78
    if isinstance(hazard, (int, float)) and hazard >= 10:
        base -= 4
    if isinstance(sol, (int, float)) and sol < 6:
        base -= 3
    return max(30, base + (seed % 7) - 3)


def _assimilation(camp, person):
    """按公民权法与宗教法判定同化/皈依; 返回写进材料与节点表的字段。"""
    first = camp["first"]
    laws = first["laws"]
    cit = next((l for l in CITIZENSHIP_ORDER if l in laws), None)
    rel = next((l for l in RELIGION_ORDER if l in laws), None)
    primary = first["primary_cultures"]
    out = {
        "cit_law": cit, "cit_law_zh": J.law_zh(cit) if cit else "",
        "rel_law": rel, "rel_law_zh": J.law_zh(rel) if rel else "",
        "is_primary": person["culture"] in primary,
        "culture_changed": False, "children_assimilate": False,
        "convert": False, "assim_year": None, "official_name": "",
        "assim_note": "", "rel_note": "",
    }
    school = person.get("education_law") not in ("", "law_no_schools")
    age = 9 if school else 20
    if not out["is_primary"] and cit:
        rank = CITIZENSHIP_RANK.get(cit, 3)
        if rank <= 1:
            out["culture_changed"] = True
            out["assim_year"] = person["birth_year"] + age
            out["assim_note"] = (
                f"依{_law_text(out['cit_law_zh'])}，{out['assim_year']} 年"
                f"{'入学' if school else '登记户籍'}时改用主体文化的语文与登记名")
        elif rank == 2:
            out["children_assimilate"] = True
            out["assim_note"] = (
                f"依{_law_text(out['cit_law_zh'])}，本人在家中保留母语，子女在学校改用主体文化语文")
        else:
            out["assim_note"] = f"依{_law_text(out['cit_law_zh'])}，母语与姓氏在日常生活中沿用"
    elif out["is_primary"]:
        out["assim_note"] = "属主体文化，姓名与语言照旧"
    else:
        out["assim_note"] = "族裔与语言依当地旧例自处"

    state_rel = first["state_religion"]
    if rel and state_rel and person["religion"] != state_rel:
        if rel == "law_state_religion":
            out["convert"] = True
            year = person["birth_year"] + (16 if school else 22)
            out["rel_note"] = (
                f"依国教，{year} 年在{'学堂' if school else '婚配'}时改宗{state_rel}，"
                f"家中仍行旧礼")
        elif rel in RELIGION_TOLERANT:
            out["rel_note"] = f"依{_law_text(out['rel_law_zh'])}，信仰与礼仪照旧"
        else:
            out["rel_note"] = f"依{_law_text(out['rel_law_zh'])}，信仰与礼仪照旧"
    elif state_rel:
        out["rel_note"] = f"与国教同为{state_rel}，信仰照旧"
    else:
        out["rel_note"] = "信仰与礼仪依家中旧例"

    if out["culture_changed"]:
        try:
            from journal_save import culture_key_from_zh
            pkey = culture_key_from_zh(primary[0]) if primary else ""
        except Exception:
            pkey = ""
        out["official_name"] = _person_name(
            pkey, person["seed"] + 104729, person["gender"], camp)
    return out


def _bio_title(camp):
    suffix = _polity_suffix(camp["first"]["govt"], camp["first"]["govt_law"],
                            camp["first"].get("govt_key"))
    noun = BIO_POLITY.get(suffix or "")
    name = noun or camp["first"].get("full_name") or camp["folder"]
    return f"《{name}的同龄人》"


def _bio_change_line(camp):
    segs = _govt_segments(camp)
    if len(segs) <= 1:
        return ""
    chain = " → ".join(f"{y}年起为{g}" for y, g in segs)
    return f"{camp['start']}—{camp['end']}年政体沿革：{chain}"


def _goods_line(person):
    goods = [g for g in person.get("goods") or [] if g]
    if not goods:
        return "家里按日采买口粮与柴火"
    return "家里常买" + "、".join(goods[:4])


def bio_mode_of(camp, person, no_bio=False):
    """判定《同龄人》模式: 严守封档时间红线，杜绝越过封档年向未来编造。

    - off: 禁用人物志;
    - short: 跨度不足 10 年，只写童年与家计片段;
    - full: 传主预设寿终落在封档年（含宽限 3 年）以内，写完整一生;
    - truncate: 封档时传主尚在人世，严格写至封档年定格。
    """
    if no_bio:
        return "off"
    if camp["span"] < BIO_SHORT_SPAN:
        return "short"
    if camp["end"] <= person["death_year"] <= camp["end"] + 3:
        return "full"
    return "truncate"


_TIER_ZH = {"lower": "下层", "middle": "中产", "upper": "上层"}
_TIER_FACTOR = {"lower": 0.85, "middle": 1.28, "upper": 1.95}
_TIER_FLOOR = {"lower": 1.0, "middle": 8.0, "upper": 18.0}
_TIER_UP_POP_TYPES = {
    ("lower", "middle"): ("machinists", "shopkeepers", "clerks", "engineers"),
    ("middle", "upper"): ("capitalists", "aristocrats", "officers"),
}
_TIER_DOWN_POP_TYPES = {
    ("upper", "middle"): ("bureaucrats", "clerks", "shopkeepers"),
    ("middle", "lower"): ("laborers", "farmers", "peasants"),
}

_FARM_RGO_ZH = {
    "wheat": "小麦农场", "rye": "黑麦农场", "rice": "水稻农场",
    "maize": "玉米农场", "millet": "粟米农场", "livestock": "牧场",
    "cotton": "棉花种植园", "silk": "桑蚕种植园", "dye": "染料种植园",
    "tea": "茶园", "coffee": "咖啡种植园", "tobacco": "烟草种植园",
    "sugar": "甘蔗种植园", "banana": "香蕉种植园", "vineyard": "葡萄园",
    "opium": "罂粟种植园",
}
_SUBSISTENCE_RGO_ZH = {
    "farm": "自给农场", "rice_farm": "自给稻田", "pasture": "自给牧场",
    "orchard": "自给果园", "fishing_village": "渔村",
}
_PEER_GOODS_ZH = {
    "grain": "谷物", "food": "食品", "groceries": "杂货", "meat": "肉类",
    "fish": "鱼", "fruit": "水果", "livestock": "牲畜", "coal": "煤炭",
    "wood": "木材", "oil": "煤油", "electricity": "电力", "fabric": "布料",
    "clothes": "衣物", "luxury_clothes": "奢侈衣物", "furniture": "家具",
    "luxury_furniture": "奢侈家具", "sugar": "糖", "wine": "葡萄酒",
    "liquor": "烈酒", "coffee": "咖啡", "tea": "茶", "tobacco": "烟草",
    "opium": "鸦片", "paper": "纸张", "glass": "玻璃", "porcelain": "瓷器",
    "services": "服务", "transportation": "交通", "fine_art": "艺术品",
}
_FOOD_ZONES_CACHE = None


def _food_zones_states():
    global _FOOD_ZONES_CACHE
    if _FOOD_ZONES_CACHE is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "data", "food_zones.json")
        data = _load_json(path) or {}
        _FOOD_ZONES_CACHE = data.get("states") or {}
    return _FOOD_ZONES_CACHE


def _state_observed_workplaces(camp, region_key, state_name, max_year=None):
    """收集本会话截至 max_year 该州真实出现过的工作场所 [(pop_type, workplace), ...]。"""
    cache = camp.setdefault("_state_wp_cache", {})
    ckey = (region_key or "", state_name or "", max_year)
    if ckey in cache:
        return cache[ckey]
    seen = []
    seen_set = set()
    for y in camp.get("years") or []:
        if max_year is not None and y > max_year:
            continue
        f = camp["facts"].get(y) or {}
        for iv in (f.get("family") or {}, f.get("peer_iv") or {}):
            if not isinstance(iv, dict):
                continue
            wp = (iv.get("workplace") or "").strip()
            if not wp:
                continue
            rk = iv.get("region_key") or ""
            rn = iv.get("region_name") or ""
            if (region_key and rk == region_key) or (state_name and rn == state_name):
                pt = iv.get("pop_type") or ""
                pair = (pt, wp)
                if pair not in seen_set:
                    seen_set.add(pair)
                    seen.append(pair)
    cache[ckey] = seen
    return seen


def _state_rgo_list(region_key):
    """按 data/food_zones.json 列出该州域的真实农林渔种植园 RGO 名称。"""
    st = _food_zones_states().get(region_key or "") or {}
    rgos = []
    for k in st.get("farms") or []:
        zh = _FARM_RGO_ZH.get(k)
        if zh and zh not in rgos:
            rgos.append(zh)
    if st.get("fish") and "渔业码头" not in rgos:
        rgos.append("渔业码头")
    sub = _SUBSISTENCE_RGO_ZH.get(st.get("subsistence") or "")
    return rgos, (sub or "自给农场")


def _pick_workplace_for_pop_type(camp, person, pop_type, year, seed):
    """为指定游戏职业挑选该州真实存在的 RGO 或建筑场所（不泄漏未来年份建筑）。"""
    rk = person.get("region_key") or ""
    sn = person.get("state") or ""
    obs = _state_observed_workplaces(camp, rk, sn, max_year=year)
    rgos, sub_rgo = _state_rgo_list(rk)
    tech_keys = set((camp["facts"].get(year) or {}).get("tech_keys") or [])

    industrial_kw = ("厂", "铁", "钢", "煤", "矿", "船", "发电", "动力", "纺织", "造纸", "家具", "食品", "工具", "化工", "机械")
    obs_industrial = [wp for _, wp in obs if any(k in wp for k in industrial_kw)]
    obs_rgo = [wp for _, wp in obs if any(k in wp for k in ("矿", "农场", "种植园", "葡萄园", "牧场", "渔", "伐木", "茶园"))]

    # 1) 优先匹配截至当年该州同职业真实工作场所（技工/工程师优先厂矿铁路）
    exact = [wp for pt, wp in obs if pt == pop_type]
    if pop_type in ("machinists", "engineers"):
        ind_exact = [wp for wp in exact if any(k in wp for k in industrial_kw)]
        if ind_exact:
            return ind_exact[seed % len(ind_exact)]
    elif exact:
        return exact[seed % len(exact)]

    if pop_type == "peasants":
        return sub_rgo
    if pop_type == "farmers":
        pool = rgos or obs_rgo or [sub_rgo]
        return pool[seed % len(pool)]
    if pop_type == "laborers":
        pool = obs_rgo + rgos + obs_industrial
        if not pool:
            pool = ["伐木场", "煤矿", "码头"]
        return pool[seed % len(pool)]
    if pop_type in ("machinists", "engineers"):
        pool = list(obs_industrial)
        if "railways" in tech_keys and "铁路" not in pool:
            pool.append("铁路")
        if not pool:
            pool = exact or (["工具厂", "纺织厂", "机械制造厂"] if pop_type == "engineers" else ["纺织厂", "工具厂", "造纸厂", "家具制造厂"])
        return pool[seed % len(pool)]
    if pop_type == "shopkeepers":
        pool = [wp for _, wp in obs if any(k in wp for k in ("市中心", "贸易中心", "港口"))] or ["市中心", "贸易中心"]
        return pool[seed % len(pool)]
    if pop_type == "clerks":
        pool = [wp for _, wp in obs if any(k in wp for k in ("政府行政机构", "市中心", "贸易中心", "金融区"))] or ["政府行政机构", "市中心", "贸易中心"]
        return pool[seed % len(pool)]
    if pop_type == "bureaucrats":
        return "政府行政机构"
    if pop_type == "capitalists":
        pool = [wp for _, wp in obs if "金融区" in wp] + obs_industrial + ["金融区"]
        return pool[seed % len(pool)]
    if pop_type == "aristocrats":
        pool = rgos + obs_rgo + ["庄园"]
        return pool[seed % len(pool)]
    if pop_type in ("officers", "soldiers"):
        return "兵营"
    if pop_type == "clergymen":
        return "市中心"
    if pop_type == "academics":
        return "大学"
    return (rgos or [person.get("workplace") or "市中心"])[0]


def _job_verb(pop_type):
    if pop_type in ("bureaucrats", "officers", "clergymen", "academics", "engineers"):
        return "任"
    if pop_type in ("capitalists", "aristocrats"):
        return "执掌"
    return "做"


def _snap_state_facts_at(camp, year, region_key, state_name):
    """惰性读取 snapshot_<year>.json 中目标州的 state_facts（带缓存）。"""
    cache = camp.setdefault("_snap_sf_cache", {})
    ckey = (year, region_key or "", state_name or "")
    if ckey in cache:
        return cache[ckey]
    sf = {}
    fdir = camp.get("dir") or camp.get("folder_dir") or ""
    snap_path = os.path.join(fdir, "data", f"snapshot_{year}.json") if fdir else ""
    if snap_path and os.path.isfile(snap_path):
        snap = _load_json(snap_path) or {}
        sf_map = snap.get("state_facts") or {}
        sid_map = snap.get("state_id_map") or {}
        for sid, info in sid_map.items():
            if not isinstance(info, dict):
                continue
            if (region_key and info.get("region") == region_key) or (
                    state_name and info.get("name") == state_name):
                sf = sf_map.get(str(sid)) or {}
                break
    cache[ckey] = sf
    return sf


def _peer_synth_goods(sol, tech_keys):
    """按 data/household_basket_by_sol.json 插值出该 SoL 与科技下的商品篮子（统一中文名与燃料权重）。"""
    try:
        tbl = J._basket_table() or {}
    except Exception:
        tbl = {}
    anchors = tbl.get("anchors") or [4, 8, 12, 16, 20]
    per_ae = tbl.get("per_ae") or {}
    caps = tbl.get("cap_month") or {}
    if not per_ae:
        return [
            {"key": "grain", "name": "谷物", "weight": 10.0},
            {"key": "wood", "name": "木材", "weight": 8.0},
            {"key": "fabric", "name": "布料", "weight": 4.0},
        ]

    def _ae_row(ak):
        if ak in per_ae:
            return per_ae[ak] or {}
        try:
            fk = float(ak)
            if fk in per_ae:
                return per_ae[fk] or {}
            ik = str(int(fk))
            if ik in per_ae:
                return per_ae[ik] or {}
        except (TypeError, ValueError):
            pass
        return per_ae.get(str(ak)) or {}

    s = float(sol if isinstance(sol, (int, float)) else 8.0)
    lo_a, hi_a = anchors[0], anchors[-1]
    if s <= lo_a:
        w_lo, w_hi, k_lo, k_hi = 1.0, 0.0, lo_a, lo_a
    elif s >= hi_a:
        w_lo, w_hi, k_lo, k_hi = 0.0, 1.0, hi_a, hi_a
    else:
        k_lo, k_hi = lo_a, hi_a
        w_lo, w_hi = 1.0, 0.0
        for a, b in zip(anchors, anchors[1:]):
            if a <= s <= b:
                t = (s - a) / float(b - a)
                w_lo, w_hi, k_lo, k_hi = 1.0 - t, t, a, b
                break

    b_lo = _ae_row(k_lo)
    b_hi = _ae_row(k_hi)
    tks = set(tech_keys or ())
    out = []
    for k in set(b_lo) | set(b_hi):
        qty = float(b_lo.get(k) or 0.0) * w_lo + float(b_hi.get(k) or 0.0) * w_hi
        if qty <= 0.004:
            continue
        if k == "electricity" and (s < 14.0 or "electrical_generation" not in tks):
            continue
        if k in ("luxury_clothes", "luxury_furniture", "porcelain", "fine_art") and s < 12.0:
            continue
        if k == "transportation" and s < 10.0 and "railways" not in tks:
            continue
        if k == "oil" and s < 8.0:
            continue

        # 燃料跨单位归一化（避免煤 kg=12 压倒木 m3=0.05），保证低 SoL 烧柴、中 SoL 烧煤、高 SoL+电力用电
        if k == "wood":
            wt = 10.0 if s < 10.0 else (3.5 if s < 16.0 else 1.0)
        elif k == "coal":
            if s < 8.5:
                continue
            wt = 10.0 if s < 19.0 else 8.0
        elif k == "oil":
            wt = 2.0 if s < 14.0 else 4.0
        elif k == "electricity":
            wt = 12.0 if s >= 18.0 else 6.0
        else:
            cap = float(caps.get(k) or 10.0)
            wt = round(min(10.0, max(0.2, (qty / cap) * 20.0)), 3)
        out.append({"key": k, "name": _PEER_GOODS_ZH.get(k, k), "weight": wt})
    return out


def _peer_living_at(camp, person, year, state_override=None):
    """调衣食住行数据库生成该年份的 {衣着/灶火/饭食/居所/出行} 具象词条字典。
    支持随 PeerState 当年真实居住州动态切换地域气候、饮食圈与城市化设施。"""
    st = state_override or (person.get("state_by_year") or {}).get(year) or {}
    sol = st.get("sol") if isinstance(st.get("sol"), (int, float)) else (person.get("sol_by_year") or {}).get(year)
    f = camp["facts"].get(year) or {}
    tech_keys = f.get("tech_keys") or []
    rk = st.get("region_key") or person.get("region_key") or ""
    rn = st.get("state") or person.get("state") or ""
    sf = _snap_state_facts_at(camp, year, rk, rn)
    goods = _peer_synth_goods(sol, tech_keys)
    tier_b = J._tier_of(sol)
    seed_key = f"peer|{camp['folder']}|{person['seed']}|{rk or rn}|t{tier_b}|e{year // 15}"
    try:
        lines = J._living_flavor_lines(
            goods, year=year, religion=person.get("religion"),
            seed_key=seed_key, sol=sol,
            culture_key=person.get("culture_key"),
            region_key=rk or None, region_name=rn or None,
            month=6, tech_keys=tech_keys, state_facts=sf,
        ) or []
    except Exception:
        lines = []
    parsed = {}
    for ln in lines:
        m = re.match(r"^-\s*(衣着|灶火|饭食|居所|出行)：(.+)$", ln.strip())
        if m:
            parsed[m.group(1)] = m.group(2).rstrip("。")
    # 居住/出行事实门控：状态机未给自有庭院 + 仆役，就不能沿用高 SoL 风味里的宅邸/仆役/马；
    # 但同时按当年真实科技与州级基建（电灯、铁路、有轨电车）保留普通居民可享有的时代进步，
    # 不把 20 世纪初的城镇日常重新锁回 1836 年的旧屋与牛车。
    if st and ("home_tenure" in st or "legal_status" in st):
        ht = st.get("home_tenure") or "kin"
        has_courtyard = (ht == "owned_courtyard" and int(st.get("servant_count") or 0) >= 1)
        has_own_ride = (ht in ("owned_courtyard", "owned_small") and int(st.get("livestock") or 0) >= 1)
        tks = set(tech_keys or ())
        has_tram = bool(sf.get("tram")) or bool(f.get("has_tram"))
        has_rail = bool(sf.get("rail_key")) or ("railways" in tks) or ("electric_railway" in tks)
        has_elec = ("electrical_generation" in tks)
        if not has_courtyard:
            if tier_b >= 4 and has_elec:
                home_txt = {
                    "kin": "与父母同住整修过的砖瓦家屋，屋内通了电灯",
                    "spouse_family": "随夫家住进整修一新的砖木屋舍，夜里亮起电灯",
                    "rented": "租住城区砖砌楼房一间，夜里点着电灯",
                    "employer": "寄住雇主铺后的砖屋偏房，屋内通了电灯",
                    "owned_small": "守着自家通了电灯的小铺后屋",
                    "owned_courtyard": "住在自家通了电灯的砖瓦庭院",
                }.get(ht, "与家人同住整洁的砖瓦民居，夜里点着电灯")
            elif tier_b >= 3 and (has_rail or has_tram):
                home_txt = {
                    "kin": "与父母同住翻修过的家屋",
                    "spouse_family": "随夫家住进翻修过的砖木屋舍",
                    "rented": "租住城区一间整洁出租屋",
                    "employer": "寄住雇主家偏房",
                    "owned_small": "守着自家小铺后屋",
                    "owned_courtyard": "住在自家砖瓦庭院",
                }.get(ht, "与家人同住翻修过的砖木民居")
            else:
                home_txt = {
                    "kin": "与父母同住旧家屋",
                    "spouse_family": "随夫家住进夫家屋舍",
                    "rented": "租住城郊一间窄屋",
                    "employer": "寄住雇主家偏房",
                    "owned_small": "守着自家小铺后屋",
                    "owned_courtyard": "住在自家庭院",
                }.get(ht, "与家人同住旧屋")
            place = st.get("place") or rn or ""
            parsed["居所"] = (f"{home_txt}，在{place}" if place else home_txt)
        if not has_own_ride:
            if st.get("place_kind") == "colony" and not (has_rail or has_tram):
                parsed["出行"] = "出入靠双脚，远路搭移民车队或便船"
            elif has_tram and has_rail and tier_b >= 3:
                parsed["出行"] = "城内乘有轨电车或步行，远行买票坐火车"
            elif has_tram and tier_b >= 2:
                parsed["出行"] = "近路步行，城内搭有轨电车或公共马车"
            elif has_rail and tier_b >= 2:
                parsed["出行"] = "近处步行，远路乘火车或轮船"
            else:
                parsed["出行"] = "近处步行，远路搭渡船或乡邻的牛车"
    return parsed


def _compact_life_piece(text, max_clauses=1):
    """精简单条衣食住行词条，保留最具画面感的前 1—2 个分句。"""
    if not text:
        return ""
    segs = [s.strip() for s in re.split(r"[；;]", text) if s.strip()]
    return "，".join(segs[:max_clauses])


def _peer_life_summary(life_dict, cats=("衣着", "饭食", "居所", "出行"), max_items=3):
    """把单年衣食住行词条拼成紧凑的一句话。"""
    bits = []
    for k in cats:
        v = _compact_life_piece(life_dict.get(k) or "", 1)
        if v:
            bits.append(f"{k}：{v}")
        if len(bits) >= max_items:
            break
    return "；".join(bits)


def _peer_life_diff(prev_life, cur_life, sol_prev=None, sol_cur=None):
    """对比前后两节点衣食住行词条，突出饭食、出行、居所、衣着的具象变化。"""
    prev_life = prev_life or {}
    cur_life = cur_life or {}
    changed = []
    for k in ("饭食", "出行", "居所", "衣着", "灶火"):
        old_v = _compact_life_piece(prev_life.get(k) or "", 1)
        new_v = _compact_life_piece(cur_life.get(k) or "", 1)
        if new_v and new_v != old_v:
            changed.append((k, new_v))
    if changed:
        return "；".join(f"{k}：{v}" for k, v in changed[:3])
    # 若与上一节点词条未变，仍取当年的饭食+出行具象景致
    fallback = _peer_life_summary(cur_life, ("饭食", "出行", "居所"), max_items=2)
    if fallback:
        return "日子照旧，" + fallback
    band = J.sol_band(sol_cur)
    return f"家境{band}" if band else "家境如常"


def _family_tier(pop_type):
    if pop_type in ("aristocrats", "capitalists", "officers"):
        return "upper"
    if pop_type in ("clergymen", "bureaucrats", "academics", "shopkeepers",
                    "clerks", "engineers", "machinists"):
        return "middle"
    return "lower"


def _avg_sol_at(camp, year):
    """取指定年份的全国平均生活水平。"""
    f = camp["facts"].get(year)
    if f and isinstance(f.get("sol"), (int, float)):
        return float(f["sol"])
    return None


def _compute_peer_trajectory(camp, person):
    """按全国平均 SoL × 阶层系数 + 确定性波动 + 战疫冲击, 计算同龄人逐年 SoL 与阶级跨越。

    规则:
      - 0~14 岁由出身 SoL 平滑过渡至本阶层均值 (avg_sol × tier_factor);
      - 15 岁起随全国平均 SoL 与阶层系数上下波动 (±8%), 遇本国战事或本州疫情下挫;
      - 20~45 岁窗口内最多触发一次确定性「阶级跨越」:
          * 向上跨越 (下层→中产 / 中产→上层): 依托真实国势红利 (全国 SoL 攀升、教育/开放经济法律);
          * 向下跌落 (上层→中产 / 中产→下层): 遇国势显著衰落 (SoL 跌≥15%)、战疫叠加或上层遭政体改制冲击;
      - 跨越后个人 SoL 在 3 年内平滑过渡到新阶层基线, 后续身份随之切换。
    """
    fy = person["birth_year"]
    end_limit = min(camp["end"] + 3, max(camp["end"], person["death_year"]))
    fi = camp["first"].get("family") or {}
    start_tier = _family_tier(fi.get("pop_type") or "")
    seed = int(person.get("seed") or 0)
    avg0 = _avg_sol_at(camp, fy) or 10.0
    birth_sol = (float(person["sol"])
                 if isinstance(person.get("sol"), (int, float))
                 else round(avg0 * _TIER_FACTOR[start_tier], 1))
    # 自动阶级跨越必须以出生年的法权身份与能力为前提：
    # 受监护/在册奴籍/农奴（无工资工作权）不自动升职置产；只有自由身且具备工资工作权者进入自动轨道，
    # 其余人的职业与阶层变化交给事件库（事件自身再带能力门与账本/年龄约束）。
    _gender = person.get("gender") or "male"
    _laws0 = set((camp["facts"].get(fy) or {}).get("laws") or ())
    _wl0 = LS.women_law_key(_laws0)
    try:
        _ident0 = LS.initial_identity(_laws0, _wl0, gender=_gender,
                                      pop_type=person.get("pop_type") or "",
                                      is_newborn=True)
        _caps0 = LS.capabilities_for(_ident0, _wl0, gender=_gender,
                                     marital_status="unmarried", children=0)
    except Exception as exc:
        J.log(f"同龄人自动跨越法权判定失败: {exc!r}")
        _ident0 = {"legal_status": "free"}
        _caps0 = {}
    allow_auto = (_ident0.get("legal_status") in ("free", "freed")
                  and bool(_caps0.get("wage_work")))

    # 预收集玩家参战年份与本州疫情年份
    war_years = set()
    for w in all_wars(camp):
        if not w.get("player") or not w.get("start_year"):
            continue
        sy = w["start_year"]
        ey = w.get("end_year") or camp["end"]
        for y in range(sy, ey + 1):
            war_years.add(y)
    epi_years = set()
    for y in camp.get("years") or []:
        epr = (camp["facts"].get(y) or {}).get("epidemic") or {}
        if not epr.get("active"):
            continue
        outs = epr.get("outbreaks") or []
        if not outs:
            continue
        st = person.get("state") or ""
        if any((not st) or (not o.get("states")) or (st in o["states"]) for o in outs):
            epi_years.add(y)

    # 在 20~45 岁窗口判定是否触发一次阶级跨越
    mobility = None
    max_scan_age = min(45, max(0, camp["end"] - fy))
    if max_scan_age >= 22:
        up_min_age_lm = 24 + (seed % 10)
        up_min_age_mu = 28 + (seed % 10)
        for age in range(20, max_scan_age + 1):
            y = fy + age
            avg_y = _avg_sol_at(camp, y)
            if avg_y is None:
                continue
            sol_ratio = (avg_y / avg0) if avg0 > 0 else 1.0
            laws_y = (camp["facts"].get(y) or {}).get("laws") or set()
            has_school = bool(laws_y & {
                "law_public_schools", "law_private_schools", "law_religious_schools",
            })
            no_serfdom = ("law_serfdom" not in laws_y)
            open_econ = bool(laws_y & {
                "law_laissez_faire", "law_interventionism",
                "law_commercialized_agriculture", "law_cooperative_ownership",
            })
            lit_ok = (person.get("literacy") or 0) >= 15

            # 1) 向上跨越
            up_score = 0
            if sol_ratio >= 1.35:
                up_score += 2
            elif sol_ratio >= 1.18:
                up_score += 1
            if has_school or lit_ok:
                up_score += 1
            if no_serfdom and open_econ:
                up_score += 1
            if (start_tier == "lower" and avg_y >= 13.0) or (
                    start_tier == "middle" and avg_y >= 18.0):
                up_score += 1

            if allow_auto and start_tier == "lower" and age >= up_min_age_lm and up_score >= 3:
                ptypes = _TIER_UP_POP_TYPES[("lower", "middle")]
                if _gender == "female":
                    ptypes = tuple(p for p in ptypes if p in ("machinists", "clerks", "shopkeepers", "engineers"))
                if not ptypes:
                    ptypes = ("clerks",) if _caps0.get("wage_work") else ()
                new_pt = ptypes[seed % len(ptypes)]
                new_role = J.POP_TYPE_NAMES.get(new_pt, new_pt)
                new_wp = _pick_workplace_for_pop_type(camp, person, new_pt, y, seed)
                reason = ("受惠于国民生活改善与教育普及，凭技艺与勤勉站稳脚跟"
                          if (has_school or lit_ok)
                          else "乘实业扩张与市景走高之势，凭手艺与勤勉站稳脚跟")
                mobility = {
                    "year": y, "age": age, "direction": "up",
                    "from_tier": "lower", "to_tier": "middle",
                    "new_pop_type": new_pt, "new_role": new_role,
                    "workplace": new_wp, "reason": reason,
                }
                break
            if allow_auto and start_tier == "middle" and age >= up_min_age_mu and up_score >= 4 and avg_y >= 16.0:
                ptypes = _TIER_UP_POP_TYPES[("middle", "upper")]
                if _gender == "female":
                    ptypes = tuple(p for p in ptypes
                                   if p == "capitalists" or (p == "officers" and _caps0.get("office"))
                                   or (p == "aristocrats" and (_caps0.get("gentry") or _caps0.get("office"))))
                if not ptypes:
                    ptypes = ("capitalists",) if _caps0.get("finance") else ()
                new_pt = ptypes[seed % len(ptypes)]
                new_role = J.POP_TYPE_NAMES.get(new_pt, new_pt)
                new_wp = _pick_workplace_for_pop_type(camp, person, new_pt, y, seed)
                reason = "乘实业兴起与经济扩张之势，经营有成而跻身地方上层"
                mobility = {
                    "year": y, "age": age, "direction": "up",
                    "from_tier": "middle", "to_tier": "upper",
                    "new_pop_type": new_pt, "new_role": new_role,
                    "workplace": new_wp, "reason": reason,
                }
                break

            # 2) 向下跌落
            if allow_auto and start_tier == "upper":
                regime_hit = bool(laws_y & {
                    "law_council_republic", "law_collectivized_agriculture",
                    "law_command_economy",
                })
                if regime_hit or sol_ratio <= 0.85 or (y in war_years and y in epi_years):
                    ptypes = _TIER_DOWN_POP_TYPES[("upper", "middle")]
                    if _gender == "female" and not _caps0.get("office"):
                        ptypes = tuple(p for p in ptypes if p != "bureaucrats")
                    if not ptypes:
                        ptypes = ("shopkeepers",) if _caps0.get("property") else ()
                    new_pt = ptypes[seed % len(ptypes)]
                    new_role = J.POP_TYPE_NAMES.get(new_pt, new_pt)
                    new_wp = _pick_workplace_for_pop_type(camp, person, new_pt, y, seed)
                    reason = ("因政体改制与产业重整，旧业缩水难以为继"
                              if regime_hit else "逢时局动荡与年景衰敝，家业缩水难支")
                    mobility = {
                        "year": y, "age": age, "direction": "down",
                        "from_tier": "upper", "to_tier": "middle",
                        "new_pop_type": new_pt, "new_role": new_role,
                        "workplace": new_wp, "reason": reason,
                    }
                    break
            elif allow_auto and start_tier == "middle":
                if sol_ratio <= 0.85 or (y in war_years and y in epi_years):
                    ptypes = _TIER_DOWN_POP_TYPES[("middle", "lower")]
                    new_pt = ptypes[seed % len(ptypes)]
                    new_role = J.POP_TYPE_NAMES.get(new_pt, new_pt)
                    new_wp = _pick_workplace_for_pop_type(camp, person, new_pt, y, seed)
                    reason = "逢年景衰敝与战疫冲击，铺面与职事难以为继"
                    mobility = {
                        "year": y, "age": age, "direction": "down",
                        "from_tier": "middle", "to_tier": "lower",
                        "new_pop_type": new_pt, "new_role": new_role,
                        "workplace": new_wp, "reason": reason,
                    }
                    break

    # 逐年计算个人 SoL
    sol_by_year = {}
    tier_by_year = {}
    leap_y = mobility["year"] if mobility else None
    to_tier = mobility["to_tier"] if mobility else start_tier
    for y in range(fy, end_limit + 1):
        age = y - fy
        avg_y = _avg_sol_at(camp, y) or avg0
        if leap_y is not None and y >= leap_y:
            tier = to_tier
            t_blend = min(1.0, (y - leap_y + 1) / 3.0)
            factor = (_TIER_FACTOR[start_tier] * (1.0 - t_blend)
                      + _TIER_FACTOR[to_tier] * t_blend)
        else:
            tier = start_tier
            factor = _TIER_FACTOR[start_tier]
        tier_by_year[y] = tier
        if age == 0:
            sol_by_year[y] = round(birth_sol, 1)
            continue
        target = avg_y * factor
        if age < 15:
            w = age / 15.0
            base = birth_sol * (1.0 - w) + target * w
        else:
            base = target
        wave = 0.08 * math.sin(age * 0.43 + (seed % 97))
        shock = 0.0
        if y in war_years:
            shock -= 0.4 if tier == "upper" else 0.6
        if y in epi_years:
            shock -= 0.8
        val = base * (1.0 + wave) + shock
        floor = _TIER_FLOOR[tier] if age >= 15 else 1.0
        sol_by_year[y] = round(max(floor, val), 1)

    if mobility is not None:
        ly = mobility["year"]
        mobility["sol_before"] = sol_by_year.get(ly - 1, birth_sol)
        mobility["sol_after"] = sol_by_year.get(min(end_limit, ly + 2),
                                                sol_by_year.get(ly, birth_sol))

    end_ref_y = min(camp["end"], person["death_year"])
    return {
        "tier_start": start_tier,
        "tier_end": tier_by_year.get(end_ref_y, to_tier),
        "mobility": mobility,
        "sol_by_year": sol_by_year,
        "end_sol": sol_by_year.get(end_ref_y, birth_sol),
        "avg_sol_start": round(avg0, 1),
        "avg_sol_end": round(_avg_sol_at(camp, end_ref_y) or avg0, 1),
    }


def life_nodes(camp, person, bio_mode=None):
    """人生关键节点表: 通常 8—16 行；婚育/法权/账本以状态机为唯一事实源，不越过封档时间红线。"""
    fy = person["birth_year"]
    end = camp["end"]
    mode = bio_mode or bio_mode_of(camp, person)
    is_full = (mode == "full")
    limit = min(person["death_year"], end + 3) if is_full else end
    max_age = max(0, limit - fy)
    nodes = []

    def add(age, place, role, event, link, source, func):
        if age < 0 or age > max_age:
            return
        nodes.append({
            "year": fy + age, "age": age, "place": place, "role": role,
            "event": event, "link": link, "source": source, "func": func,
        })

    sol_map = person.get("sol_by_year") or {}
    mob = person.get("mobility")
    life_cache = {}

    def life_of(age):
        y = fy + age
        if y not in life_cache:
            life_cache[y] = _peer_living_at(camp, person, y)
        return life_cache[y]

    birth_life = life_of(0)
    last_life_ref = [birth_life, sol_map.get(fy, person.get("sol"))]

    def living_at(age, initial=False):
        y = fy + age
        cur_life = life_of(age)
        cur_sol = sol_map.get(y, person.get("sol"))
        if initial:
            txt = _peer_life_summary(cur_life, ("衣着", "饭食", "居所"), max_items=3)
            if not txt:
                band = J.sol_band(cur_sol)
                txt = f"家境{band}" if band else "家境寻常"
            last_life_ref[0] = cur_life
            last_life_ref[1] = cur_sol
            return txt
        txt = _peer_life_diff(last_life_ref[0], cur_life, last_life_ref[1], cur_sol)
        last_life_ref[0] = cur_life
        last_life_ref[1] = cur_sol
        return txt

    def rate_at(age, field):
        """节点链接取当年家庭访谈数值。"""
        key = _FAMILY_RATE_KEYS[field]
        return ((camp["facts"].get(fy + age) or {}).get("family") or {}).get(key)

    fi = camp["first"].get("family") or {}
    pop_type = fi.get("pop_type") or person.get("pop_type") or ""
    tier = person.get("tier_start") or _family_tier(pop_type)
    base_role = J.POP_TYPE_NAMES.get(pop_type, person["father_job"])
    base_wp = person.get("workplace") or _pick_workplace_for_pop_type(
        camp, person, pop_type or "laborers", fy, int(person.get("seed") or 0))

    sby = person.get("state_by_year") or {}
    st0 = sby.get(fy) or {}
    ls0 = st0.get("legal_status") or person.get("legal_status") or "free"
    parent_mode0 = st0.get("parent_enslaved_mode") or person.get("parent_enslaved_mode")
    hh_bond0 = bool(st0.get("household_debt_bonded") if "household_debt_bonded" in st0
                    else person.get("household_debt_bonded"))
    father_label = "债奴" if parent_mode0 == "debt" else person["father_job"]
    if parent_mode0 == "debt" and ls0 == "free":
        base_role = "债奴子女"
    elif ls0 == "serf":
        base_role = "农奴"
    elif ls0 == "free" and pop_type == "slaves":
        base_role = "自由民"
    else:
        base_role = J.POP_TYPE_NAMES.get(pop_type, person["father_job"])

    def place_at(age):
        st = sby.get(fy + age)
        return (st.get("place") or person["place"]) if st else person["place"]

    def role_at(age):
        st = sby.get(fy + age)
        if st and st.get("role"):
            return st["role"]
        if mob and age >= mob["age"]:
            return mob["new_role"]
        return base_role

    def wp_at(age):
        st = sby.get(fy + age)
        if st and st.get("workplace"):
            return st["workplace"]
        if mob and age >= mob["age"] and mob.get("workplace"):
            return mob["workplace"]
        return base_wp

    if parent_mode0 == "debt" and ls0 == "free":
        birth_ev = (f"出生在{person['place']}的债奴人家，父亲在{base_wp}做{father_label}抵债，"
                    f"家中排行第{person['rank_in_family']}；依现行法，父辈债役不及子女，她生而自由，家中债契仍在")
    elif ls0 == "enslaved":
        birth_ev = (f"出生在{person['place']}的奴籍人家，父亲在{base_wp}做{father_label}，"
                    f"家中排行第{person['rank_in_family']}；依现行法，身份随父母，生而为奴")
    elif ls0 == "serf":
        birth_ev = (f"出生在{person['place']}的农奴人家，父亲在{base_wp}做{father_label}，"
                    f"家中排行第{person['rank_in_family']}；依现行法，身份附着于土地")
    else:
        birth_ev = (f"出生在{person['place']}的{person['father_job']}人家，父在{base_wp}谋生，"
                    f"家中排行第{person['rank_in_family']}")
    add(0, person["place"], "初生",
        birth_ev,
        f"当年全国人口 {_fmt_pop(camp['first']['pop'])}；{living_at(0, initial=True)}",
        "family_interview", "立人物")

    if mode == "short":
        if tier == "upper" and ls0 in ("free", "freed"):
            child_ev = f"随父母居于{person['place']}府邸，家中账目与家产由管事与父亲打理"
        elif tier == "middle" and ls0 in ("free", "freed"):
            child_ev = f"在{person['place']}的书案与铺面间长大，耳濡目染父辈在{base_wp}做{person['father_job']}的营生"
        else:
            child_ev = f"在{person['place']}的街巷间长大，家里靠父亲在{base_wp}做{father_label}过活，{_goods_line(person)}"
        add(min(2, max_age), person["place"], "幼童",
            child_ev,
            f"全家 {person['children_count']} 个孩子，恩格尔系数 {person['engel'] or '—'}",
            "consumption_goods", "立人物")
        if max_age >= 3:
            add(max_age, person["place"], "幼童",
                f"{end} 年的寻常家景，家里照旧按时节采买日常用度",
                f"{end} 年全国人口 {_fmt_pop(camp['last']['pop'])}；{living_at(max_age)}",
                "sol", "收束")

    school = person.get("education_law") not in ("", "law_no_schools")
    if school and (person.get("literacy") or 0) >= 15:
        add(8, person["place"], "学童",
            f"入读{'教会' if 'religious' in (person.get('education_law') or '') else ''}学堂，习读写与算学",
            f"{_law_text(J.law_zh(person['education_law']))}下的初等教育",
            "education_law", "转身份")
    elif tier in ("upper", "middle") or (person.get("literacy") or 0) >= 25:
        add(8, person["place"], "蒙童",
            "在家中随父辈或家庭教师识字、理账",
            f"家庭识字率 {_pct_text(person['literacy'], 2)}",
            "literacy_pct", "转身份")
    else:
        caps0 = st0.get("capabilities") or person.get("initial_capabilities") or {}
        if ls0 == "enslaved":
            child_ev = f"在{base_wp}随父母做零活，所得归主家，家中 {person['children_count']} 个孩子早早分担生计"
            child_role = "奴籍孩童"
        elif ls0 == "serf":
            child_ev = f"在{base_wp}随父母做农活与家务，尚无独立工钱；家中 {person['children_count']} 个孩子"
            child_role = "农奴孩童"
        elif person.get("gender") == "female" and not caps0.get("wage_work"):
            child_ev = (f"在{base_wp}帮父母做家务、送饭、看弟妹，学着插秧与炊煮；"
                        f"家中 {person['children_count']} 个孩子，早早分担生计")
            child_role = "家中帮手"
        else:
            child_ev = f"到{base_wp}帮工，工钱按日结算；家中 {person['children_count']} 个孩子，早早分担生计"
            child_role = "童工"
        add(9, base_wp, child_role, child_ev,
            f"家中 {person['children_count']} 个孩子，早早分担生计",
            "education_law", "立人物")

    st15 = sby.get(fy + 15) or {}
    ls15 = st15.get("legal_status") or ls0
    caps15 = st15.get("capabilities") or st0.get("capabilities") or person.get("initial_capabilities") or {}
    if ls15 == "enslaved":
        youth_ev = (f"在{base_wp}随父母做债役零活，工钱抵债，尚无独立工钱"
                    if st15.get("enslaved_mode") == "debt"
                    else f"在{base_wp}随父母做工，所得归主家，尚无独立工钱")
    elif ls15 == "serf":
        youth_ev = f"在{base_wp}随父母做农活，尚无独立工钱"
    elif person.get("gender") == "female" and not caps15.get("wage_work"):
        youth_ev = (f"在{base_wp}帮父母做家务、送饭、看弟妹，学着插秧与炊煮，尚无独立工钱"
                    if not caps15.get("property")
                    else f"在{base_wp}帮父母照看农事与账目，学着理账，尚无独立工钱")
    elif tier == "upper" and ls15 in ("free", "freed"):
        youth_ev = f"开始接手家族在{person['place']}{base_wp}的产业事务或军政历练"
    elif tier == "middle":
        youth_ev = f"在{person['place']}的{base_wp}{_job_verb(pop_type)}{base_role}，初次独立领薪"
    else:
        youth_ev = f"在{person['place']}的{base_wp}做{base_role}，第一次自己领工钱"
    add(15, person["place"], role_at(15),
        youth_ev,
        living_at(15),
        "professions", "转身份")

    if mob and mob["age"] <= max_age:
        f_zh = _TIER_ZH[mob["from_tier"]]
        t_zh = _TIER_ZH[mob["to_tier"]]
        verb = "跨越至" if mob["direction"] == "up" else "滑落至"
        mob_wp = mob.get("workplace") or base_wp
        mob_pt = mob.get("new_pop_type") or ""
        head_tag = "家境跃升：" if mob["direction"] == "up" else "家境收紧："
        add(mob["age"], place_at(mob["age"]),
            mob["new_role"],
            f"{mob['reason']}，由{f_zh}{verb}{t_zh}，在{mob_wp}{_job_verb(mob_pt)}{mob['new_role']}",
            head_tag + living_at(mob["age"]),
            "mobility", "阶级跨越")

    for w in all_wars(camp):
        if not w["player"] or not w["start_year"]:
            continue
        age = w["start_year"] - fy
        if 14 <= age <= min(48, max_age):
            role = "军人" if person["father_job"] in ("军人", "军官") else "战时民众"
            ev = ("随征兵名册入伍" if role == "军人"
                  else f"战事起后，{person['place']}的{wp_at(age)}与市集随之紧绷，亲历征发与物价波动")
            if w.get("civil_war") and w.get("self_name"):
                war_link = (f"{w['start_year']} 年{w['self_name']}与{_join(w['opponents'], 2)}爆发内战，"
                            f"我国阵亡 {_fmt_people(w['player_dead'])}")
            else:
                war_link = (f"{w['start_year']} 年与{_join(w['opponents'], 2)}开战，"
                            f"我国阵亡 {_fmt_people(w['player_dead'])}")
            add(age, person["place"], role,
                ev,
                war_link,
                "wars", "压时代")
            break
    for y in camp["years"]:
        epr = camp["facts"][y]["epidemic"]
        if not epr["active"] or not epr["outbreaks"]:
            continue
        age = y - fy
        if not (4 <= age <= min(60, max_age)):
            continue
        o = epr["outbreaks"][0]
        if person["state"] and o["states"] and person["state"] not in o["states"]:
            continue
        add(age, person["place"], "疫后生还者",
            f"{o['disease']}传到{person['state'] or person['place']}，街巷闻钟，邻里有人病殁",
            f"{y} 年疫情，全境病殁 {_fmt_people(o['deaths'])}",
            "epidemic", "压时代")
        break
    for y in camp["years"]:
        age = y - fy
        if not (15 <= age <= max_age):
            continue
        f0 = camp["facts"].get(y - 1) or camp["facts"].get(y)
        f1 = camp["facts"].get(y)
        if not f0 or not f1:
            continue
        changed = f1["laws"] - f0["laws"]
        touched = ((changed & set(CITIZENSHIP_ORDER))
                   | (changed & set(RELIGION_ORDER))
                   | (changed & {person.get("education_law"), person.get("health_law")}))
        if touched:
            law = sorted(touched)[0]
            add(age, person["place"], "户主",
                f"{_law_text(J.law_zh(law))}施行，家里的文书、税单或课本随之更易",
                f"{y} 年立法",
                "laws", "压时代")
            break

    if is_full:
        cur_end_tier = person.get("tier_end") or tier
        if person["gender"] == "male" and cur_end_tier == "lower" and person["father_job"] in ("劳工", "农民", "自给农"):
            add(47, place_at(47), role_at(47),
                f"在{wp_at(47)}劳作多年后体力渐衰，改作轻省工计",
                living_at(47),
                "hazard_excess_pct", "收束")
        add(60, place_at(60), "祖母" if person["gender"] == "female" else "祖父",
            "年届花甲，与子女同住或守着旧家屋过日子",
            living_at(60),
            "sol", "收束")
        add(person["death_age"], place_at(person["death_age"]), "终老",
            f"在{place_at(person['death_age'])}去世，享年 {person['death_age']} 岁",
            f"{living_at(person['death_age'])}；当年死亡率 {rate_at(person['death_age'], 'death_rate') or '—'}%",
            "death_rate_pct", "收尾")
    elif mode == "truncate" and max_age >= 10:
        if not any(n["age"] == max_age for n in nodes):
            add(max_age, place_at(max_age), role_at(max_age),
                f"{end} 年时年 {max_age} 岁，仍在{place_at(max_age)}的{wp_at(max_age)}操持生计与家事，前路未尽",
                f"{end} 年全国人口 {_fmt_pop(camp['last']['pop'])}；{living_at(max_age)}",
                "sol", "收束")

    fired = [e for e in (person.get("fired_events") or []) if fy <= e.get("year", -1) <= limit]
    if fired:
        # 命运事件已覆盖战事/疫病/立法，过滤冗余静态骨架并用错峰编排防覆写
        fired_cats = {e.get("category") for e in fired}
        clean_skel = []
        for n in nodes:
            if n.get("source") == "wars" and "war" in fired_cats:
                continue
            if n.get("source") == "epidemic" and "health" in fired_cats:
                continue
            if n.get("source") == "laws" and "law" in fired_cats:
                continue
            clean_skel.append(n)
        cap = 4 if mode == "short" else (16 if (limit - fy + 1) >= 25 else 12)
        return PEV.merge_skeleton_and_events(clean_skel, fired, fy, limit, max_nodes=cap)

    # 无事件库命中时的兜底去重（含错峰保护）
    by_year = {}
    for n in nodes:
        if n.get("source") in ("birth_rate_pct", "children_count"):
            continue
        old = by_year.get(n["year"])
        if old is None or n["func"] in ("阶级跨越", "压时代", "收尾", "收束"):
            if old is not None and old["func"] == "阶级跨越" and n["func"] != "收尾":
                continue
            by_year[n["year"]] = n
    return sorted(by_year.values(), key=lambda n: n["year"])[:16]


def bio_person_block(camp, person, bio_mode=None):
    """人物小传: 程序判定的事实, 一行一项。"""
    mode = bio_mode or bio_mode_of(camp, person)
    title = _bio_title(camp)
    change = _bio_change_line(camp)
    cit_tail = f"｜公民权法：{person['cit_law_zh']}" if person['cit_law_zh'] else ""
    rel_tail = f"｜宗教法：{person['rel_law_zh']}" if person['rel_law_zh'] else ""
    t_start = _TIER_ZH.get(person.get("tier_start") or "lower", "下层")
    t_end = _TIER_ZH.get(person.get("tier_end") or "lower", t_start)
    end_ref_y = min(camp["end"], person["death_year"])
    final_st = (person.get("state_by_year") or {}).get(end_ref_y) or {}
    birth_st = (person.get("state_by_year") or {}).get(person["birth_year"]) or {}
    ident0 = {
        "legal_status": birth_st.get("legal_status") or person.get("legal_status") or "free",
        "enslaved_mode": birth_st.get("enslaved_mode") or person.get("enslaved_mode"),
        "ever_enslaved": birth_st.get("ever_enslaved", person.get("ever_enslaved", False)),
        "freed_year": birth_st.get("freed_year") or person.get("freed_year"),
        "freed_from": birth_st.get("freed_from") or person.get("freed_from") or "",
        "household_debt_bonded": birth_st.get("household_debt_bonded", person.get("household_debt_bonded", False)),
        "parent_enslaved_mode": birth_st.get("parent_enslaved_mode") or person.get("parent_enslaved_mode"),
        "legal_origin": birth_st.get("legal_origin") or person.get("legal_origin") or "freeborn",
        "serf_freed_year": birth_st.get("serf_freed_year") or person.get("serf_freed_year"),
    }
    wl0 = birth_st.get("women_law") or person.get("women_law") or LS.women_law_key(
        set((camp["facts"].get(person["birth_year"]) or {}).get("laws") or ()))
    work_status = final_st.get("work_status") or birth_st.get("work_status") or "child"
    home_tenure = final_st.get("home_tenure") or birth_st.get("home_tenure") or "kin"
    birth_life = _peer_living_at(camp, person, person["birth_year"])
    end_life = _peer_living_at(camp, person, end_ref_y)
    birth_desc = _peer_life_summary(birth_life, ("衣着", "饭食", "居所", "出行"), max_items=3)
    end_diff = _peer_life_diff(birth_life, end_life, person.get("sol"), person.get("end_sol"))
    birth_band = J.sol_band(person.get("sol")) or t_start
    end_band = J.sol_band(person.get("end_sol")) or t_end
    has_ev_tier = any(e.get("tier_shifted") for e in (person.get("fired_events") or []))
    mob = person.get("mobility")
    if has_ev_tier:
        final_role = final_st.get("role") or person.get("father_job") or ""
        final_place = final_st.get("place") or person.get("place") or ""
        traj_line = (
            f"阶层与日常变迁：出身{t_start}（{birth_band}），历人生起落，"
            f"至{end_ref_y}年在{final_place}作{final_role}，属{t_end}（家境{end_band}），{end_diff}"
        )
    elif mob:
        verb = "跨越至" if mob["direction"] == "up" else "滑落至"
        mob_wp = mob.get("workplace") or person.get("workplace") or "本地产业"
        mob_pt = mob.get("new_pop_type") or ""
        traj_line = (
            f"阶层与日常变迁：出身{t_start}（{birth_band}），"
            f"{mob['year']}年（{mob['age']}岁）{mob['reason']}，{verb}{t_end}，"
            f"在{mob_wp}{_job_verb(mob_pt)}{mob['new_role']}；"
            f"至{end_ref_y}年家境{end_band}，{end_diff}"
        )
    else:
        traj_line = (
            f"阶层与日常变迁：终身属{t_start}，随国势浮沉，"
            f"至{end_ref_y}年家境{end_band}，{end_diff}"
        )
    father_status = "债奴" if ident0.get("parent_enslaved_mode") == "debt" and ident0.get("legal_status") == "free" else person["father_job"]
    father_note = ""
    if ident0.get("parent_enslaved_mode") == "debt" and ident0.get("legal_status") == "free":
        father_note = "；父为在册债奴，家中债役在身；依现行法，债奴子女不世袭，本人本生而自由"
    elif ident0.get("legal_status") == "enslaved":
        father_note = f"；本人奴籍（{PEV._slavery_mode_label(camp['facts'].get(person['birth_year']) or {}, ident0)}），身份自出生取得"
    elif ident0.get("legal_status") == "serf":
        father_note = "；本人农奴身份附着于土地"
    lines = [
        f"{title}" + (f"（{change}）" if change else ""),
        f"姓名：{person['name']}（{person['gender_zh']}，{person['birth_year']} 年生，"
        f"生于{person['state'] or '—'}的{person['place']}，家中排行第{person['rank_in_family']}）",
        f"家世：父为{father_status}，在{person['workplace'] or '本地产业'}谋生{father_note}；"
        f"全家 {person['children_count']} 个孩子；家庭识字率 {_pct_text(person['literacy'], 2)}；"
        f"出身家境{birth_band}（{t_start}）；恩格尔系数 {person['engel'] or '—'}",
    ]
    # 法权、妇女法、账本、住居、工作状态：全部取自状态机逐年事实，并体现全生命周期的法权演进。
    wp0 = LS.women_profile(wl0) or {}
    sby_all = person.get("state_by_year") or {}
    wl_chain = []
    for y_k in sorted(sby_all):
        if y_k > end_ref_y:
            break
        wlk = (sby_all[y_k] or {}).get("women_law")
        if wlk and (not wl_chain or wl_chain[-1][1] != wlk):
            wl_chain.append((y_k, wlk))
    wl_end = (wl_chain[-1][1] if wl_chain else wl0)
    wp_end = LS.women_profile(wl_end) or wp0
    g_kind0 = birth_st.get("guardian_kind") or "self"
    g_kind_end = final_st.get("guardian_kind") or g_kind0
    cap_labels = {
        "property": "以自己名义置产", "contract": "立约", "wage_work": "受雇领薪",
        "field_work": "下田", "family_field_work": "帮家庭农活", "vote": "投票",
        "independent_move": "独立迁徙", "office": "任公职", "gentry": "取得士绅身份",
        "finance": "借贷理财",
    }
    caps0 = birth_st.get("capabilities") or person.get("initial_capabilities") or {}
    caps_end = final_st.get("capabilities") or person.get("final_capabilities") or caps0
    allowed_caps0 = [zh for k, zh in cap_labels.items() if caps0.get(k)]
    allowed_caps_end = [zh for k, zh in cap_labels.items() if caps_end.get(k)]
    cap_txt0 = "、".join(allowed_caps0) if allowed_caps0 else "无独立置产、立约、领薪或迁徙能力"
    cap_txt_end = "、".join(allowed_caps_end) if allowed_caps_end else "无独立置产、立约、领薪或迁徙能力"
    if len(wl_chain) > 1:
        wl_desc = " → ".join(
            f"{yk}年{(LS.women_profile(wk) or {}).get('name') or wk}"
            for yk, wk in wl_chain
        )
        women_bit = (
            f"妇女法演进：{wl_desc}；"
            f"早年监护：{PEV._guardian_label({'guardian_kind': g_kind0, 'enslaved_mode': ident0.get('enslaved_mode')}) if g_kind0 != 'self' else '本人'}（可行使：{cap_txt0}）；"
            f"至{end_ref_y}年监护：{PEV._guardian_label({'guardian_kind': g_kind_end, 'enslaved_mode': final_st.get('enslaved_mode')}) if g_kind_end != 'self' else '本人'}（可行使：{cap_txt_end}）"
        )
    else:
        women_bit = (
            f"妇女法：{wp0.get('name') or wl0}；"
            f"监护：{PEV._guardian_label({'guardian_kind': g_kind0, 'enslaved_mode': ident0.get('enslaved_mode')}) if g_kind0 != 'self' else '本人'}；"
            f"可行使：{cap_txt0}"
        )
    legal_bits = [
        f"法权身份：{LS.status_label(ident0.get('legal_status') or 'free')}"
        + (f"（父亲为在册债奴；家中债契在身，本人不具奴籍）"
           if ident0.get("parent_enslaved_mode") == "debt" and ident0.get("legal_status") == "free" else ""),
        women_bit,
    ]
    # 法权转换（只写状态机真实发生的事件）
    trans_bits = []
    for ty in sorted((person.get("legal_transitions") or {}), key=lambda x: int(x)):
        tr = (person.get("legal_transitions") or {})[ty]
        kind = tr.get("kind") if isinstance(tr, dict) else str(tr)
        if kind == "debt_household_released":
            trans_bits.append(f"{ty}年父辈债役解除、家中债契作废（本人本生而自由，身份从未入奴籍）")
        elif kind == "emancipated":
            trans_bits.append(f"{ty}年获释，奴籍除名")
        elif kind == "serf_emancipated":
            trans_bits.append(f"{ty}年农奴解放，身份转自由")
        elif kind == "enserfed":
            trans_bits.append(f"{ty}年沦为农奴")
        elif kind == "mode_changed":
            trans_bits.append(f"{ty}年奴役制法律变轨")
        else:
            trans_bits.append(f"{ty}年法权状态变更（{kind}）")
    if trans_bits:
        legal_bits.append("法权转换：" + "；".join(trans_bits))
    lines.append("法权与法况：" + "；".join(legal_bits))
    salary = float(final_st.get("savings_mhc", person.get("final_savings_mhc")) or 0.0)
    pos_years = int(final_st.get("years_positive_saving") or 0)
    home_zh = {
        "kin": "与父母同住旧家屋", "spouse_family": "随夫家居住", "rented": "租屋而居",
        "employer": "寄住雇主家", "owned_small": "住自家小店后屋", "owned_courtyard": "自有庭院",
    }.get(home_tenure, "与家人同住旧屋")
    assets_bits = [f"居住：{home_zh}", f"账本：可支配储蓄 {salary:.1f} 个月家庭消费（正结余年份 {pos_years} 年）"]
    if home_tenure not in ("owned_small", "owned_courtyard"):
        assets_bits.append("名下未置房产")
    if int(final_st.get("servant_count") or 0) > 0:
        assets_bits.append(f"仆役 {int(final_st.get('servant_count'))} 人")
    if int(final_st.get("livestock") or 0) > 0:
        assets_bits.append(f"自养马匹 {int(final_st.get('livestock'))} 头")
    lines.append("生计与账本：" + "；".join(assets_bits))
    if final_st:
        _ws_zh = {
            "child": "幼年", "bonded": "债役/奴役", "family": "持家务农",
            "wage": "受雇领薪", "self_employed": "自营谋生", "unemployed": "待业",
        }.get(final_st.get("work_status") or "", final_st.get("work_status") or "—")
        lines.append(f"年末状态：{end_ref_y}年在{final_st.get('place') or person['place']}，"
                     f"身份{final_st.get('role') or person['father_job']}，"
                     f"生计方式{_ws_zh}，"
                     f"法权{LS.status_label(final_st.get('legal_status') or 'free')}")
    if birth_desc:
        lines.append(f"早年衣食住行：{birth_desc}")
    end_desc = _peer_life_summary(end_life, ("衣着", "灶火", "饭食", "居所", "出行"), max_items=4)
    if end_desc and end_desc != birth_desc:
        lines.append(f"晚年衣食住行（{end_ref_y}年）：{end_desc}")
    lines += [
        traj_line,
        f"族裔：{person['culture']}（{camp['start']} 年占全国人口 {person['culture_pct']:.1f}%）{cit_tail}",
        f"宗教：{person['religion']}（{camp['start']} 年占 {person['religion_pct']:.1f}%）{rel_tail}",
        f"同化：{person['assim_note']}",
        f"信仰：{person['rel_note']}",
    ]
    trail = person.get("migration_trail") or []
    if len(trail) > 1:
        lines.append("迁徙轨迹：" + " → ".join(f"{ty}年{tp}（{tr}）" for ty, tp, tr in trail[:5]))
    marks = list(person.get("life_marks") or [])
    for hf in (person.get("health_flags") or []):
        lbl = PEV._HEALTH_LABELS.get(hf)
        if lbl and not any(lbl[:4] in mk for mk in marks):
            marks.append(lbl)
    if marks:
        lines.append("身体与境遇印记：" + "；".join(dict.fromkeys(marks[:4])))
    fmarks = person.get("family_marks") or []
    if fmarks:
        lines.append("家庭变故：" + "；".join(dict.fromkeys(fmarks[:4])))
    if person["culture_changed"] and person.get("official_name"):
        lines.append(f"登记名：{person['official_name']}（本名 {person['name']} 留在家中）")
    if mode == "full":
        lines.append(f"卒年：{person['death_year']} 年，享年 {person['death_age']} 岁")
    else:
        lines.append(
            f"截至 {camp['end']} 年：时年 {camp['end'] - person['birth_year']} 岁，仍在世"
        )
    return "\n".join(lines)


def bio_nodes_table(nodes):
    rows = ["| 年份 | 年龄 | 地点 | 身份 | 事件 | 与国史的联系 |",
            "| --- | --- | --- | --- | --- | --- |"]
    for n in nodes:
        rows.append(f"| {n['year']} | {n['age']} | {n['place']} | {n['role']} | "
                    f"{n['event']} | {n['link']} |")
    return "\n".join(rows)


def bio_timeline(camp, person):
    """国史时间线: 每年一行, 有事件写事件, 无事件写国情。"""
    fy = person["birth_year"]
    hi = min(camp["end"], person["death_year"])
    by_year = {}
    for y, kind, text, weight in _event_rows(camp):
        if weight <= 1 and fy <= y <= hi:
            by_year.setdefault(y, []).append(f"{kind}｜{text}")

    def line(y):
        bits = by_year.get(y) or []
        if not bits:
            f = camp["facts"].get(y)
            if f:
                band = J.sol_band(f.get("sol")) or "平稳"
                bits = [f"国情｜人口 {_fmt_pop(f['pop'])}，民生{band}"]
            else:
                bits = ["国情｜—"]
        return f"{y}｜" + "；".join(bits[:2])

    years = list(range(fy, hi + 1))
    if len(years) > TIMELINE_CAP:
        step = len(years) / float(TIMELINE_CAP)
        years = [years[min(len(years) - 1, int(i * step))] for i in range(TIMELINE_CAP)]
        if years[-1] != hi:
            years[-1] = hi
        years = sorted(set(years))
    return "\n".join(line(y) for y in years) if years else "（本期无年度记录）"


# ---------------------------------------------------------------------------
# 提示词与成稿
# ---------------------------------------------------------------------------

def _normalize_bio_headings(text):
    """同龄人一章内的节标题统一为三级, 与卷题错开层级。"""
    out = []
    for line in (text or "").split("\n"):
        m = re.match(r"^#{1,6}\s+(.+?)\s*$", line)
        out.append(f"### {m.group(1)}" if m else line)
    return "\n".join(out).strip()


def _draft(cfg, msgs, min_chars, label, strip=True):
    """生成一段; 偏短或未收尾时重写一次, 取较长的一稿。"""
    best = ""
    for i in range(2):
        text = J.clean_number_spaces(J.call_deepseek(msgs, cfg).strip())
        if strip:
            text = _strip_lead_headings(text)
        if len(text) > len(best):
            best = text
        if len(text) >= min_chars and text.rstrip()[-1:] in "。！？…」』）\"'":
            return text
        J.log(f"封档总评{label}第{i + 1}稿偏短或未收尾 ({len(text)} 字), 重写一次")
        print(f"  {label}第{i + 1}稿仅 {len(text)} 字且未收尾，重写一次…", flush=True)
    return best


def _draft_many(cfg, items):
    """并发生成多段; items = [(msgs, min_chars, label, strip)]; 顺序与输入一致。"""
    n = len(items)
    if n == 0:
        return []
    workers = min(n, max(1, int(cfg.get("llm_max_concurrency") or 4)))
    if workers <= 1:
        return [_draft(cfg, m, mc, lb, st) for m, mc, lb, st in items]
    out = [""] * n
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(_draft, dict(cfg), m, mc, lb, st) for m, mc, lb, st in items]
        for i, fut in enumerate(futs):
            try:
                out[i] = fut.result()
            except Exception as exc:                     # noqa: BLE001
                J.log(f"封档总评{items[i][2]}生成失败: {exc!r}")
    return out


def _split_volume(text, no):
    """把模型输出拆成 (卷题, 正文); 自动剥离卷号前缀、起止年括注与引号/书名号。"""
    text = (text or "").strip()
    lines = text.split("\n")
    title = ""
    i = 0
    while i < len(lines) and not lines[i].strip():
        i += 1
    if i < len(lines):
        head = lines[i].strip().lstrip("#").strip()
        head = re.sub(r"^(?:第[一二三四五六七八九十\d]+卷|卷[一二三四五六七八九十\d]+)[·•　\s、.．:：\-—]*", "", head).strip()
        head = re.sub(r"[（(]\s*\d{4}\s*[—–\-至~～]\s*\d{4}\s*年?\s*[）)]\s*$", "", head).strip()
        head = head.strip("《》「」\"' ")
        if head and len(head) <= 24 and not re.search(r"[。！？，；]", head):
            title = head
            lines = lines[i + 1:]
    body = "\n".join(lines).strip()
    return title or _volume_title_fallback(no), body


SECTION_RE = re.compile(r"^#{1,4}\s*(?:[一二三四五六]、)?\s*(.+?)\s*$")
_DROP_HEADING_RE = re.compile(r"^#{1,4}\s*(?:卷末总束|卷末收束|本卷总束|结语|小结)\s*[:：]?\s*$")
_LEAKED_BLOCK_TAG_RE = re.compile(
    r"【(?:逐年国情|结构转折提要|政局与权力变迁|财政收支|金融、物价与实业|对外贸易|"
    r"大事编年|本卷战事|外交格局|制度与立法|人口与社会|地方、城市化与治理|"
    r"技术演进|同期世界|天下大势|大事记|本卷概览|撰稿说明|序论|尾声|导言|结语)】"
)


def _clean_epilogue_prose(text):
    """确定性清洗偶发泄入正文的史料块标签（如【天下大势】【尾声】）。"""
    return _LEAKED_BLOCK_TAG_RE.sub("", text or "")


def _normalize_subsections(body, subsecs=None):
    """规范卷内节标题为 ### 级，清理偶发块标签，剥离机械总束小标。"""
    subsecs = list(subsecs or [])
    lines = _clean_epilogue_prose(body).split("\n")
    out = []
    i = 0
    while i < len(lines):
        s = lines[i].strip()
        if _DROP_HEADING_RE.match(s):
            i += 1
            continue
        m = SECTION_RE.match(s)
        if m:
            name = m.group(1).strip()
            matched = False
            for k, sub in enumerate(subsecs):
                if name == sub or name.endswith(sub):
                    out.append(f"### {'一二三四五六'[k]}、{sub}")
                    matched = True
                    break
            if not matched:
                # 史书专题节题统一归一化为三级标题 ###
                raw_name = re.sub(r"^#{1,6}\s*", "", s).strip()
                out.append(f"### {raw_name}")
            i += 1
            continue
        out.append(lines[i])
        i += 1
    return "\n".join(out).strip()


def _assemble(camp, periods, intro, parts, outro, bio_text, person):
    first, last = camp["first"], camp["last"]
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    name_segs = _name_segments(camp)
    name_meta = (
        f"国号沿革：{' → '.join(f'{y}年{nm}' for y, nm in name_segs)}｜"
        if len(name_segs) > 1 else ""
    )
    body = [
        f"<!-- 篇目: 封档总评 | 国名: {camp['folder']} | 起止: {camp['start']}-{camp['end']} | "
        f"生成时间: {now} -->",
        "",
        f"# 《{camp['full_name']}封档总评（{camp['start']}—{camp['end']}）》",
        "",
        f"> {camp['start']}—{camp['end']}年｜{name_meta}政体：{last['govt']}｜"
        f"元首：{_ruler_phrase(last['ruler'], last.get('ruler_title') or '')}｜人口：{_fmt_pop(first['pop'])} → "
        f"{_fmt_pop(last['pop'])}｜疆域：{len(last['states'])} 州｜编者：V3 Journal",
        "",
        "## 序论",
        "",
        _clean_epilogue_prose(intro).strip(),
        "",
    ]
    for p in parts:
        body += [f"## 第{cn_no(p['no'])}卷　{p['title']}（{p['start']}—{p['end']}）", "",
                 _normalize_subsections(p["text"], p.get("subsections")), ""]
    body += ["## 尾声", "", _clean_epilogue_prose(outro).strip(), "", "---", ""]
    if bio_text:
        body += [f"## {_bio_title(camp)}", ""]
        change = _bio_change_line(camp)
        if change:
            body += [f"> {change}", ""]
        body += [_clean_epilogue_prose(bio_text).strip(), ""]
    body += _appendix(camp)
    return J._strip_law_quotes("\n".join(body)).rstrip() + "\n"


def _appendix(camp):
    rows = _event_rows(camp)
    by_year = {}
    for y, kind, text, _w in rows:
        by_year.setdefault(y, []).append(text)
    out = ["---", "", "## 附一　大事年表", "", "| 年份 | 事件 |", "| --- | --- |"]
    for y in sorted(by_year):
        out.append(f"| {y} | {'；'.join(by_year[y][:4])} |")
    period = {"start": camp["start"], "end": camp["end"], "years": camp["span"], "no": 1}
    ticks = _tick_years(camp, period)
    has_sm_col = any((camp["facts"][y].get("stock_market") or {}).get("idx") is not None for y in ticks)
    has_pi_col = any((camp["facts"][y].get("price_index") or {}).get("inflation") is not None for y in ticks)
    has_gp_col = any(camp["facts"][y].get("gp_rank") for y in ticks)
    hdr = ["年份", "GDP", "人口", "生活水平", "识字率", "激进派", "我国参战"]
    if has_pi_col:
        hdr.append("通胀")
    if has_sm_col:
        hdr.append("股指")
    if has_gp_col:
        hdr.append("列强位次")
    out += ["", "## 附二　国情统计", "",
            "| " + " | ".join(hdr) + " |",
            "| " + " | ".join("---" for _ in hdr) + " |"]
    for y in ticks:
        f = camp["facts"][y]
        wars = sum(1 for w in f["wars"] if w["player"])
        cells = [
            str(y), _fmt_money(f, _money_units(f, f["gdp"])), _fmt_pop(f["pop"]),
            str(f["sol"]), _pct_text(f["literacy"], 2), _pct_text(f["radicals"], 1),
            str(wars),
        ]
        if has_pi_col:
            infl = (f.get("price_index") or {}).get("inflation")
            cells.append(f"{infl:+.1f}%" if isinstance(infl, (int, float)) else "—")
        if has_sm_col:
            idx = (f.get("stock_market") or {}).get("idx")
            cells.append(f"{idx:.1f}" if isinstance(idx, (int, float)) else "—")
        if has_gp_col:
            gp = f.get("gp_rank") or {}
            cells.append(f"第{gp['pos']}列强" if gp.get("rank") == "great_power" else "—")
        out.append("| " + " | ".join(cells) + " |")
    gaps = []
    if not any(camp["facts"][y]["epidemic"]["outbreaks"] for y in camp["years"]):
        gaps.append("本志所载年间，未有疫病大流行")
    if not any(camp["facts"][y]["wars"] for y in camp["years"]):
        gaps.append("本志所载年间，国家未与外国交战")
    if not any(camp["facts"][y]["enacted"] for y in camp["years"]):
        gaps.append("法律增废以现行法条与官报比对补足")
    out += ["", "## 附三　修史说明", "",
            f"- 本志纪年起于 {camp['start']} 年，止于 {camp['end']} 年，"
            f"共 {camp['span']} 年。",
            "- 国情数字取自每年岁末的户口、工价与海关册，币值按当年汇价折为主币。",
            "- 人物志为一代人的样本：姓名依本乡姓氏拟就，情节依当年户口、工价与物价推演，"
            "用以见普通人的处境。",
            "- 战争记伤亡、耗资、参战方与战事目的，胜负与终局条款以可核者为准。"]
    for g in gaps:
        out.append(f"- 修史补记：{g}。")
    out.append(f"- 本志所记止于 {camp['end']} 年，此后之事留待续修。")
    out.append("")
    return out


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------

def candidates(cfg):
    """有逐年数据的会话列表, 按末年倒序。"""
    base = cfg.get("journal_dir") or "output"
    out = []
    if not os.path.isdir(base):
        return out
    for folder in sorted(os.listdir(base)):
        d = os.path.join(base, folder)
        if not os.path.isdir(d):
            continue
        years = data_years(d)
        if not years:
            continue
        first = _load_json(os.path.join(d, "data", f"raw_{years[0]}.json")) or {}
        last = _load_json(os.path.join(d, "data", f"raw_{years[-1]}.json")) or {}
        eps = existing_epilogues(d)
        out.append({
            "folder": folder,
            "dir": d,
            "start": years[0],
            "end": years[-1],
            "span": years[-1] - years[0] + 1,
            "govt": last.get("govt") or "",
            "report_date": last.get("date") or "",
            "epilogue": eps[-1] if eps else "",
            "epilogue_count": len(eps),
            "done": any(f"_{years[0]}_{years[-1]}.md" in fn for fn in eps),
        })
    out.sort(key=lambda r: (-r["end"], r["folder"]))
    return out


def menu(cands):
    """方向键菜单 (↑/↓、回车、Q); 无控制台时退回数字序号。"""
    if not cands:
        print("output/ 下没有可封档的会话 (缺 data/raw_*.json)")
        return None
    try:
        import msvcrt
    except ImportError:
        msvcrt = None
    if msvcrt is None or not sys.stdin.isatty():
        for i, c in enumerate(cands, 1):
            n_ep = c.get("epilogue_count") or 0
            st_lbl = f"已封档 {n_ep} 篇" if n_ep else "待封档"
            print(f"  {i}. {c['folder']}｜{c['start']}—{c['end']}｜{c['span']} 年｜"
                  f"{c['govt']}｜最新存档 {c['report_date']}｜{st_lbl}")
        try:
            pick = int(input("选择会话（序号，回车取消）: ").strip() or "0")
        except (EOFError, ValueError):
            return None
        return cands[pick - 1] if 1 <= pick <= len(cands) else None
    idx = 0
    while True:
        os.system("cls")
        print("===== 封档总评：选择存档会话 =====")
        print("  ↑/↓ 选择 · 回车开始撰写（已封档可再次生成） · Q 退出\n")
        for i, c in enumerate(cands):
            mark = "▶" if i == idx else " "
            n_ep = c.get("epilogue_count") or 0
            state = f"已封档 {n_ep} 篇" if n_ep else "待封档"
            print(f" {mark} {c['folder']:<14}{c['start']}—{c['end']}  "
                  f"{c['span']:>3} 年  {c['govt']:<8} 最新存档 {c['report_date']:<11}[{state}]")
        key = msvcrt.getch()
        if key in (b"\x00", b"\xe0"):
            key = msvcrt.getch()
            if key == b"H":
                idx = (idx - 1) % len(cands)
            elif key == b"P":
                idx = (idx + 1) % len(cands)
        elif key in (b"\r", b"\n"):
            return cands[idx]
        elif key in (b"q", b"Q", b"\x1b"):
            return None
        elif key == b"k":
            idx = (idx - 1) % len(cands)
        elif key == b"j":
            idx = (idx + 1) % len(cands)
        elif key.isdigit() and 1 <= int(key) <= len(cands):
            idx = int(key) - 1


def build_materials(camp, periods):
    """共用块 + 各卷材料与条件信号; 返回 (shared, {卷号: {...}})。"""
    shared = shared_block(camp, periods)
    sphere = _camp_sphere(camp)
    n_vols = len(periods)
    vols = {}
    for p in periods:
        subs = subsections(camp, p)
        sub_lines = "\n".join(f"### {'一二三四五六'[i]}、{name}" for i, name in enumerate(subs))
        polity_line, start_govt, end_govt, rulers = _volume_polity_and_rulers(camp, p)
        start_name, end_name, _name_segs = _volume_name_span(camp, p)
        summary_line = _volume_summary_line(camp, p)
        sections_txt, parts = volume_sections_block(camp, p)
        wars = _period_wars(camp, p)
        sig = PE.extract_epilogue_volume_signals(
            sphere=sphere,
            vol_no=p["no"],
            n_volumes=n_vols,
            start=p["start"],
            end=p["end"],
            years=p["years"],
            start_govt=start_govt,
            end_govt=end_govt,
            rulers=rulers,
            has_war=bool(wars),
            war_count=len(wars),
            has_fiscal=bool(parts["fiscal"]),
            fiscal_dominant=_fiscal_dominant(camp, p),
            has_trade=bool(parts["trade"]),
            trade_status=_trade_dominant_status(camp, p),
            has_law=bool(parts["laws"]),
            has_epidemic=_has_epidemic_in_period(camp, p),
            has_territory_change=_has_territory_change_in_period(camp, p),
            has_tech=bool(parts["tech"]),
            has_world_wars=bool(parts["world"]),
            n_events=parts["ledger_count"],
            facts_chars=len(sections_txt),
            start_name=start_name,
            end_name=end_name,
            has_politics=bool(parts.get("politics")),
            has_election=bool(parts.get("has_election")),
            has_elections=bool(parts.get("has_elections")),
            has_movement_crisis=bool(parts.get("has_movement_crisis")),
            has_bankruptcy=bool(parts.get("has_bankruptcy")),
            has_finance=bool(parts.get("finance")),
            has_stock_market=bool(parts.get("has_stock_market")),
            has_inflation_gdp=bool(parts.get("has_inflation_gdp")),
            has_diplomacy=bool(parts.get("diplomacy")),
            has_gp_rank=bool(parts.get("has_gp_rank")),
            has_pacts=bool(parts.get("has_pacts")),
            has_subjects=bool(parts.get("has_subjects")),
            has_regions=bool(parts.get("regions")),
            has_urban=bool(parts.get("has_urban")),
            has_rail_or_tram=bool(parts.get("has_rail_or_tram")),
            has_rail=bool(parts.get("has_rail")),
            has_tram=bool(parts.get("has_tram")),
            has_pollution=bool(parts.get("has_pollution")),
            has_decrees=bool(parts.get("has_decrees")),
            has_minor_laws=bool(parts.get("has_minor_laws")),
        )
        brief = PE.compose_epilogue_volume_brief(sig)
        vols[p["no"]] = {
            "block": volume_block(camp, p, subs),
            "polity_line": polity_line,
            "summary_line": summary_line,
            "sections_block": sections_txt,
            "subsections": subs,
            "sub_block": sub_lines,
            "signals": sig,
            "brief": brief,
            "lo": brief["lo"],
            "hi": brief["hi"],
            "density_tier": brief["density_tier"],
        }
    return shared, vols


def _volume_messages(camp, period, shared, v, prompt=None, sys_msg=None):
    prompt = prompt or style.EPILOGUE
    system_text = sys_msg or style.epilogue_system_prompt(_camp_sphere(camp))
    brief = v.get("brief")
    if brief is None:
        _sh, vs = build_materials(camp, [period])
        v = vs[period["no"]]
        brief = v["brief"]
    user_text = prompt["volume_user"].format(
        shared=shared,
        cn_no=cn_no(period["no"]),
        start=period["start"],
        end=period["end"],
        years=period["years"],
        polity_line=v["polity_line"],
        summary_line=v["summary_line"],
        sections_block=v["sections_block"],
        dynamic_brief=brief["dynamic_brief"],
        structure_guide=brief["structure_guide"],
        length_guide=brief["length_guide"],
    )
    return [{"role": "system", "content": system_text},
            {"role": "user", "content": user_text}]


def _front_messages(camp, periods, shared, digest, prompt=None, sys_msg=None):
    """构建序论与尾声请求消息，与各卷共用同一 system 前缀缓存。"""
    prompt = prompt or style.EPILOGUE
    system_text = sys_msg or style.epilogue_system_prompt(_camp_sphere(camp))
    first, last = camp["first"], camp["last"]
    start_govt = first.get("govt") or ""
    end_govt = last.get("govt") or ""
    govt_changed = bool(start_govt and end_govt and start_govt != end_govt)
    has_war = any(w["player"] for w in all_wars(camp))
    has_trade = bool(_trade_points(camp, camp["start"], camp["end"]))

    start_name = first.get("full_name") or first.get("player") or camp["full_name"]
    end_name = last.get("full_name") or last.get("player") or camp["full_name"]
    intro_brief = PE.compose_epilogue_intro_brief(
        start=camp["start"], end=camp["end"], span=camp["span"],
        n_volumes=len(periods), govt_changed=govt_changed,
        start_govt=start_govt, end_govt=end_govt,
        has_trade=has_trade, has_war=has_war,
        start_name=start_name, end_name=end_name,
    )
    outro_brief = PE.compose_epilogue_outro_brief(
        start=camp["start"], end=camp["end"], span=camp["span"],
        n_volumes=len(periods), govt_changed=govt_changed,
        start_govt=start_govt, end_govt=end_govt,
        has_war=has_war, has_trade=has_trade,
        start_name=start_name, end_name=end_name,
    )
    intro_msgs = [
        {"role": "system", "content": system_text},
        {"role": "user", "content": prompt["intro_user"].format(
            shared=shared, volumes=digest, start=camp["start"], end=camp["end"],
            n_volumes=len(periods),
            dynamic_brief=intro_brief["dynamic_brief"],
            length_guide=intro_brief["length_guide"],
        )},
    ]
    outro_msgs = [
        {"role": "system", "content": system_text},
        {"role": "user", "content": prompt["outro_user"].format(
            shared=shared, volumes=digest,
            dynamic_brief=outro_brief["dynamic_brief"],
            length_guide=outro_brief["length_guide"],
        )},
    ]
    return (intro_msgs, intro_brief["min_chars"]), (outro_msgs, outro_brief["min_chars"])


def _bio_messages(camp, shared, person, nodes, bio_mode, prompt=None):
    """构建《同龄人》人物志请求消息。"""
    prompt = prompt or style.EPILOGUE
    bio_block = bio_person_block(camp, person, bio_mode=bio_mode)
    timeline = bio_timeline(camp, person)
    bio_key = "bio_short_user" if bio_mode == "short" else "bio_user"
    brief = PE.compose_epilogue_bio_brief(
        bio_mode=bio_mode, person=person,
        start=camp["start"], end=camp["end"], nodes=nodes,
    )
    msgs = [
        {"role": "system", "content": prompt["bio_system"]},
        {"role": "user", "content": prompt[bio_key].format(
            shared=shared, person=bio_block, nodes=bio_nodes_table(nodes),
            timeline=timeline,
            dynamic_brief=brief["dynamic_brief"],
            length_guide=brief["length_guide"],
        )},
    ]
    return msgs, int(brief["lo"] * 0.95)


def _prompt_end_year(row):
    """交互模式下可选指定截止年份（直接回车采用最新年份）。"""
    if not sys.stdin.isatty():
        return None
    s, e = row["start"], row["end"]
    while True:
        try:
            raw = input(
                f"\n已选 {row['folder']}（{s}—{e} 年）。"
                f"直接回车按 {e} 年截止，或输入截止年份（Q 取消）: "
            ).strip()
        except EOFError:
            return None
        if not raw:
            return None
        if raw.lower() == "q":
            return False
        if raw.isdigit():
            y = int(raw)
            if s <= y <= e:
                return y
        print(f"请输入 {s} 至 {e} 之间的年份，或直接回车使用 {e}。")


def run(cfg, folder=None, force=False, no_bio=False, dry_run=False,
        out_path=None, end_year=None):
    """撰写一个会话的封档总评; 返回写出的路径、None (取消) 或 False (找不到会话)。

    选择战役后允许再次生成：不同截止年份按 `{国名}_封档总评_{起始}_{截止}.md` 并存，
    同截止年份再次撰写则更新该文件，不再因已存在而跳过。"""
    cands = candidates(cfg)
    interactive = not bool(folder)
    if folder:
        row = next((c for c in cands if c["folder"] == folder), None)
        if row is None:
            print(f"没有找到会话: {folder}")
            print("可选: " + "、".join(c["folder"] for c in cands))
            return False
    else:
        row = menu(cands)
        if row is None:
            print("已取消")
            return None
        if end_year is None:
            picked_end = _prompt_end_year(row)
            if picked_end is False:
                print("已取消")
                return None
            end_year = picked_end
    camp = load_campaign(row["dir"], end_year=end_year)
    custom_out = bool(out_path)
    out_path = out_path or epilogue_path(camp)
    if os.path.exists(out_path) and not dry_run:
        print(f"将重新撰写并更新：{out_path}")

    periods = periodize(camp)
    shared, vols = build_materials(camp, periods)
    person = person_of(camp)
    bio_mode = bio_mode_of(camp, person, no_bio=no_bio)
    nodes = life_nodes(camp, person, bio_mode=bio_mode) if bio_mode != "off" else []
    sphere = _camp_sphere(camp)
    print(f"会话 {camp['folder']}：{camp['start']}—{camp['end']}（{camp['span']} 年），"
          f"分 {len(periods)} 卷，{camp['full_name']}（文化圈：{style.SPHERE_NAMES.get(sphere, sphere)}，"
          f"同龄人模式：{bio_mode}）", flush=True)
    print(f"材料：共用块 {len(shared)} 字，各卷 "
          + "、".join(f"第{p['no']}卷 {len(vols[p['no']]['sections_block'])} 字[{vols[p['no']]['density_tier']}]"
                      for p in periods)
          + f"；人物节点 {len(nodes)} 条", flush=True)
    if dry_run:
        print("\n===== 共用块 =====\n" + shared)
        for p in periods:
            print(f"\n===== 第{p['no']}卷材料 =====\n" + vols[p["no"]]["block"])
            print("\n----- 动态约稿说明 -----\n" + vols[p["no"]]["brief"]["dynamic_brief"])
        if bio_mode != "off":
            print("\n===== 人物小传 =====\n" + bio_person_block(camp, person, bio_mode=bio_mode))
            print("\n===== 人生节点 =====\n" + bio_nodes_table(nodes))
            print("\n===== 国史时间线 =====\n" + bio_timeline(camp, person))
        print(f"\n输出路径（尚未写入）：{out_path}")
        return out_path

    J.check_api_key(cfg)
    prompt = style.EPILOGUE
    hist_sys = style.epilogue_system_prompt(sphere)

    # 第一轮: 各卷 + 同龄人 (互不依赖; 所有历史分卷共享同一 hist_sys 前缀缓存)
    items = []
    for per in periods:
        v = vols[per["no"]]
        items.append((_volume_messages(camp, per, shared, v, prompt, sys_msg=hist_sys),
                      int(v["lo"] * 0.75), f"第{per['no']}卷", False))
    bio_text = ""
    if bio_mode != "off":
        bio_msgs, bio_min = _bio_messages(camp, shared, person, nodes, bio_mode, prompt)
        items.append((bio_msgs, bio_min, "《同龄人》", True))
    print(f"撰写正文各卷与《同龄人》（{len(items)} 个请求）…", flush=True)
    texts = _draft_many(cfg, items)

    parts = []
    for i, per in enumerate(periods):
        title, body = _split_volume(texts[i], per["no"])
        parts.append({"no": per["no"], "start": per["start"], "end": per["end"],
                      "title": title, "text": body,
                      "subsections": []})
        print(f"  第{per['no']}卷《{title}》 {len(body)} 字", flush=True)
    if bio_mode != "off":
        bio_text = _normalize_bio_headings(texts[-1])
        print(f"  《同龄人》 {len(bio_text)} 字", flush=True)

    # 第二轮: 序论 + 尾声 (与各卷共享同一 hist_sys 前缀缓存)
    digest = volumes_digest(camp, parts)
    (intro_msgs, intro_min), (outro_msgs, outro_min) = _front_messages(
        camp, periods, shared, digest, prompt, sys_msg=hist_sys
    )
    print("撰写序论与尾声…", flush=True)
    tail = _draft_many(cfg, [(intro_msgs, intro_min, "序论", True),
                             (outro_msgs, outro_min, "尾声", True)])
    intro, outro = tail[0], tail[1]
    print(f"  序论 {len(intro)} 字，尾声 {len(outro)} 字", flush=True)

    md = _assemble(camp, periods, intro, parts, outro, bio_text, person)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="") as f:
        f.write(md)
    J.log(f"封档总评已写出: {out_path}（序论 {len(intro)} 字，{len(parts)} 卷，"
          f"尾声 {len(outro)} 字，同龄人 {len(bio_text)} 字）")
    print(f"已写出：{out_path}（共 {len(md)} 字）")
    if not custom_out:
        try:
            import htmlview
            page = htmlview.rebuild_session(cfg["journal_dir"], camp["folder"])
            if page:
                J.log(f"阅读页已更新: {page}")
        except Exception as e:
            J.log(f"阅读页更新失败: {e}")
    return out_path
