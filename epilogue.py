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
import prompt_engine as PE
import style

KIND_DIR = "封档总评"
EVENT_CAP = 15            # 单卷事件账本上限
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


def _war_facts(w, player_tag, player_id=None, player_name=""):
    """一条战争记录 → 程序可用的精简事实（优先按 country_id / 国名锚定玩家阵营，兼容内战同 TAG 双方）。"""
    start_y, _m, _d = _date_parts(w.get("start_date"))
    peace_y, _pm, _pd = _date_parts(w.get("peace_date"))
    if peace_y == 1:
        peace_y = None
    parts = w.get("participants") or []
    me = None
    if player_id is not None:
        me = next((p for p in parts if p.get("id") == player_id), None)
    if me is None and player_name:
        me = next((p for p in parts if p.get("name") == player_name), None)
    if me is None and player_tag:
        tag_hits = [p for p in parts if p.get("definition") == player_tag]
        hit_sides = {p.get("side") for p in tag_hits if p.get("side")}
        if len(tag_hits) == 1 or len(hit_sides) == 1:
            me = tag_hits[0]
    side = me.get("side") if me else None
    by_side = w.get("casualties_by_side") or {}
    dead = (w.get("casualties_total") or 0) * 100000
    player_dead = (by_side.get(side) or 0) * 100000 if side else 0
    init = [p.get("name") for p in parts if p.get("side") == "initiator"]
    targ = [p.get("name") for p in parts if p.get("side") == "target"]

    def _is_me(p):
        if me is not None:
            if me.get("id") is not None and p.get("id") is not None:
                return p.get("id") == me.get("id")
            return p is me
        return bool(player_tag and p.get("definition") == player_tag)

    civil_war = False
    if side == "initiator":
        others = targ
        allies = [p.get("name") for p in parts
                  if p.get("side") == "initiator" and not _is_me(p)]
        civil_war = bool(player_tag and any(
            p.get("definition") == player_tag for p in parts if p.get("side") == "target"))
    elif side == "target":
        others = init
        allies = [p.get("name") for p in parts
                  if p.get("side") == "target" and not _is_me(p)]
        civil_war = bool(player_tag and any(
            p.get("definition") == player_tag for p in parts if p.get("side") == "initiator"))
    else:                       # 我国未参战: 按攻守双方列出
        others = init
        allies = targ
    return {
        "id": str(w.get("id")),
        "start": w.get("start_date") or "",
        "start_year": start_y,
        "peace": w.get("peace_date") or "",
        "peace_year": peace_y,
        "player": bool(w.get("player_involved")),
        "civil_war": civil_war,
        "dead": dead,
        "player_dead": player_dead,
        "enemy_dead": max(0.0, dead - player_dead) if player_dead else dead,
        "cost": w.get("total_cost") or 0,
        "opponents": others,
        "allies": allies,
        "participant_count": len(parts),
        "great_power": any(p.get("rank") == "great_power" for p in parts),
    }


def _ruler_ig_of(data):
    """元首所属利益集团中文名: 优先读 raw 的 ruler_ig, 旧存档按 IG 领袖姓名现算。"""
    ig = data.get("ruler_ig")
    if ig:
        return ig
    ruler = data.get("ruler")
    if not ruler:
        return ""
    groups = [g for g in (data.get("interest_groups") or []) if isinstance(g, dict)]
    for only_govt in (True, False):
        for g in groups:
            if only_govt and not g.get("in_government"):
                continue
            if g.get("leader_name") == ruler:
                return J.ig_zh(g.get("name"), g.get("definition"))
    return ""


def _state_map_of(fact):
    sm = fact.get("state_map")
    if isinstance(sm, dict):
        return sm
    return {name: name for name in (fact.get("states") or []) if name}


def _subject_map_of(fact):
    sm = fact.get("subject_map")
    if isinstance(sm, dict):
        return sm
    return {name: name for name in (fact.get("subjects") or []) if name}


def _year_facts(data):
    """单年 raw_*.json → 精简事实 (丢弃原始大字典, 长会话也省内存)。"""
    player_tag = data.get("player_tag") or data.get("tag")
    player_id = data.get("player_country_id")
    raw_player = data.get("player") or ""
    wars = {}
    for key in ("wars", "prev_year_wars", "last_year_wars"):
        for w in data.get(key) or []:
            if not isinstance(w, dict):
                continue
            wf = _war_facts(w, player_tag, player_id=player_id, player_name=raw_player)
            old = wars.get(wf["id"])
            if old is None or wf["dead"] >= old["dead"]:
                wars[wf["id"]] = wf
    laws = set(data.get("active_laws") or data.get("laws") or [])
    states = []
    state_map = {}
    for s in (data.get("states") or []):
        if not isinstance(s, dict):
            continue
        sname = s.get("name")
        if not sname:
            continue
        states.append(sname)
        code = J.state_region_code(s, data) or sname
        state_map[code] = sname
    subjects = []
    subject_map = {}
    for s in (data.get("subjects") or []):
        if not isinstance(s, dict):
            continue
        sname = s.get("name")
        if not sname:
            continue
        subjects.append(sname)
        cid = s.get("country_id")
        if cid is not None:
            skey = f"CID_{cid}"
        elif s.get("tag"):
            skey = f"TAG_{s['tag']}"
        else:
            skey = sname
        subject_map[skey] = sname
    epr = data.get("epidemic") or {}
    outbreaks = []
    for o in epr.get("outbreaks") or []:
        total = o.get("totals") or {}
        outbreaks.append({
            "disease": o.get("disease") or o.get("disease_key") or "疫病",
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
    return {
        "year": data.get("year"),
        "date": data.get("date") or "",
        "report_date": data.get("date") or data.get("save_date") or "",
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
        "ruler_ig": _ruler_ig_of(data),
        "laws": laws,
        "enacted": list(data.get("laws_enacted") or []),
        "repealed": list(data.get("laws_repealed") or []),
        "wars": list(wars.values()),
        "subjects": subjects,
        "subject_map": subject_map,
        "rivals": [s.get("name") for s in (data.get("rivals") or []) if s.get("name")],
        "powers": [(p.get("name") or "?", p.get("prestige") or 0)
                   for p in (data.get("powers") or [])],
        "states": states,
        "state_map": state_map,
        "emigration": _emigration(data.get("states")),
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
    facts = {}
    for y in years:
        data = _load_json(os.path.join(folder_dir, "data", f"raw_{y}.json"))
        if not isinstance(data, dict):
            continue
        facts[y] = _year_facts(data)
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
    """会话内出现过的全部战争, 同一战事取伤亡最完整的一条, 并记录实际活跃末年 last_year。"""
    seen = {}
    last_seen = {}
    for y in camp["years"]:
        for w in camp["facts"][y]["wars"]:
            wid = w["id"]
            if y > last_seen.get(wid, 0):
                last_seen[wid] = y
            old = seen.get(wid)
            if old is None or w["dead"] >= old["dead"]:
                seen[wid] = dict(w)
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
        sm_a, sm_b = _state_map_of(fa), _state_map_of(fb)
        gained = [name for code, name in sm_b.items() if code not in sm_a]
        lost = [name for code, name in sm_a.items() if code not in sm_b]
        if gained:
            rows.append((cur, "疆域", f"并入{'、'.join(gained)}", 1))
        if lost:
            rows.append((cur, "疆域", f"失去{'、'.join(lost)}", 1))
        sub_a, sub_b = _subject_map_of(fa), _subject_map_of(fb)
        sub_gain = [name for k, name in sub_b.items() if k not in sub_a]
        sub_lost = [name for k, name in sub_a.items() if k not in sub_b]
        if sub_gain:
            rows.append((cur, "外交", f"{'、'.join(sub_gain)}成为附属国", 1))
        if sub_lost:
            rows.append((cur, "外交", f"{'、'.join(sub_lost)}脱离附属", 1))
        new_laws = [J.law_zh(k) for k in fb["enacted"]]
        old_laws = [J.law_zh(k) for k in fb["repealed"]]
        if not new_laws and not old_laws:
            new_laws = _law_names(fb["laws"] - fa["laws"])
            old_laws = _law_names(fa["laws"] - fb["laws"])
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
    for w in wars:
        if w["player"] and w["start_year"]:
            opp = _join(w["opponents"], 3)
            verb = "爆发内战" if w.get("civil_war") else "开战"
            rows.append((w["start_year"], "战争", f"与{opp}{verb}", 0))
        if w["player"] and w["peace_year"]:
            opp = _join(w["opponents"], 3)
            verb = "结束内战" if w.get("civil_war") else "停战"
            rows.append((w["peace_year"], "战争", f"与{opp}{verb}", 0))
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
    ruler = last["ruler"] or first["ruler"]
    ruler_title = last["ruler_title"] or first["ruler_title"]
    ruler_ig = last.get("ruler_ig") or first.get("ruler_ig") or ""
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
        f"【都城】{last['capital'] or first['capital']}｜【国教】{last['state_religion'] or '—'}"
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
    if rev_bits:
        rev_str = "岁入构成：" + "、".join(rev_bits)
    else:
        tax = fiscal.get("tax_shares") or {}
        tax_bits = []
        for key, label in (("tariff", "关税"), ("poll", "人头税"),
                           ("income", "所得税"), ("dividend", "股息税")):
            value = tax.get(key)
            if isinstance(value, (int, float)) and (value > 0 or key in ("tariff", "poll")):
                tax_bits.append(f"{label}{value:.1f}%")
        rev_str = ("税项构成：" + "、".join(tax_bits)) if tax_bits else ""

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
        laws = it["f"].get("laws") or it["f"].get("active_laws")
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


def _war_lines(camp, period):
    lines = []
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
        lines.append(
            f"{span}{tag_txt}｜对手：{_join(w['opponents'], 4)}｜我国阵亡 {_fmt_people(w['player_dead'])}，"
            f"对方 {_fmt_people(w['enemy_dead'])}｜耗资 {_fmt_money(camp['facts'].get(s) or camp['first'], cost)}"
            f"｜参战方 {w['participant_count']} 国")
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
    fiscal = _fiscal_lines(camp, period)
    trade = _trade_lines(camp, period)
    ledger_list = ledger_rows(camp, period["start"], period["end"], EVENT_CAP)
    ledger = "\n".join(ledger_list)
    wars = _war_lines(camp, period)
    laws = _law_lines(camp, period)
    society = _society_lines(camp, period)
    tech = _tech_lines(camp, period)
    world = _world_lines(camp, period)

    blocks = [f"【逐年国情】\n{indicators}"]
    if fiscal:
        blocks.append(f"【财政收支】\n{fiscal}")
    if trade:
        blocks.append(f"【对外贸易】\n{trade}")
    if ledger:
        blocks.append(f"【大事编年】\n{ledger}")
    if wars:
        blocks.append(f"【本卷战事】\n{wars}")
    if laws:
        blocks.append(f"【制度与立法】\n{laws}")
    if society:
        blocks.append(f"【人口与社会】\n{society}")
    if tech:
        blocks.append(f"【技术演进】\n{tech}")
    if world:
        blocks.append(f"【同期世界】\n{world}")
    parts = {
        "indicators": indicators, "fiscal": fiscal, "trade": trade,
        "ledger": ledger, "ledger_count": len(ledger_list),
        "wars": wars, "laws": laws, "society": society,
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

    try:
        from journal_save import culture_key_from_zh
        culture_key = culture_key_from_zh(culture) or fi.get("culture_key") or ""
    except Exception:
        culture_key = fi.get("culture_key") or ""

    name = _person_name(culture_key, seed, gender, camp)
    children = fi.get("children_count") or 3
    try:
        children = max(1, int(children))
    except (TypeError, ValueError):
        children = 3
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
        "place": fi.get("hub_name") or first["capital"] or folder,
        "pop_type": fi.get("pop_type") or "",
        "father_job": J.POP_TYPE_NAMES.get(fi.get("pop_type") or "", fi.get("pop_type") or "劳工"),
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
    if not person["workplace"]:
        person["workplace"] = _pick_workplace_for_pop_type(
            camp, person, person.get("pop_type") or "laborers",
            person["birth_year"], seed)
    person.update(_compute_peer_trajectory(camp, person))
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
    try:
        d = float(death_pct) if death_pct is not None else None
    except (TypeError, ValueError):
        d = None
    if d is None:
        base = 62
    elif d >= 6:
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
    """惰性读取 snapshot_<year>.json 中目标州的 state_facts（带缓存，缺快照时按科技合成）。"""
    cache = camp.setdefault("_snap_sf_cache", {})
    ckey = (year, region_key or "", state_name or "")
    if ckey in cache:
        return cache[ckey]
    sf = None
    fdir = camp.get("dir") or camp.get("folder_dir") or ""
    snap_path = os.path.join(fdir, "data", f"snapshot_{year}.json") if fdir else ""
    if snap_path and os.path.isfile(snap_path):
        snap = _load_json(snap_path) or {}
        sf_map = snap.get("state_facts") or {}
        sid_map = snap.get("state_id_map") or {}
        target_sid = None
        for sid, info in sid_map.items():
            if not isinstance(info, dict):
                continue
            if (region_key and info.get("region") == region_key) or (
                    state_name and info.get("name") == state_name):
                target_sid = str(sid)
                break
        if target_sid and target_sid in sf_map:
            sf = sf_map[target_sid]
        elif sf_map:
            # 回退取首都州
            cap_id = str(snap.get("capital_id") or "")
            sf = sf_map.get(cap_id)
    if sf is None:
        tks = set((camp["facts"].get(year) or {}).get("tech_keys") or [])
        sf = {
            "road_key": "road_paved" if "paved_roads" in tks else ("road_turnpike" if year >= 1860 else "road_post"),
            "rail_key": "rail_modern" if "electric_railway" in tks else ("rail_early" if "railways" in tks else ""),
            "urban_lv": 6 if year >= 1880 else 2,
            "tram": bool("electrical_generation" in tks or "urban_planning" in tks and year >= 1875),
        }
    cache[ckey] = sf
    return sf


def _peer_synth_goods(sol, tech_keys):
    """按 data/household_basket_by_sol.json 插值出该 SoL 与科技下的商品篮子（统一中文名与燃料权重）。"""
    try:
        tbl = J._basket_table() or {}
    except Exception:
        tbl = {}
    anchors = tbl.get("anchors") or [4, 8, 12, 16, 20]
    per_ae = tbl.get("per_ae_month") or {}
    caps = tbl.get("cap_month") or {}
    if not per_ae:
        return [
            {"key": "grain", "name": "谷物", "weight": 10.0},
            {"key": "wood", "name": "木材", "weight": 8.0},
            {"key": "fabric", "name": "布料", "weight": 4.0},
        ]

    s = float(sol if isinstance(sol, (int, float)) else 8.0)
    lo_a, hi_a = anchors[0], anchors[-1]
    if s <= lo_a:
        w_lo, w_hi, k_lo, k_hi = 1.0, 0.0, str(lo_a), str(lo_a)
    elif s >= hi_a:
        w_lo, w_hi, k_lo, k_hi = 0.0, 1.0, str(hi_a), str(hi_a)
    else:
        k_lo, k_hi = str(lo_a), str(hi_a)
        w_lo, w_hi = 1.0, 0.0
        for a, b in zip(anchors, anchors[1:]):
            if a <= s <= b:
                t = (s - a) / float(b - a)
                w_lo, w_hi, k_lo, k_hi = 1.0 - t, t, str(a), str(b)
                break

    b_lo = per_ae.get(k_lo) or {}
    b_hi = per_ae.get(k_hi) or {}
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


def _peer_living_at(camp, person, year):
    """调衣食住行数据库生成该年份的 {衣着/灶火/饭食/居所/出行} 具象词条字典。"""
    sol = (person.get("sol_by_year") or {}).get(year)
    if sol is None:
        sol = person.get("sol") or _avg_sol_at(camp, year) or 8.0
    f = camp["facts"].get(year) or {}
    tech_keys = f.get("tech_keys") or []
    # 如果 raw_<year>.json 缺少 tech_keys，向最近有 tech_keys 的年份回退
    if not tech_keys:
        for y0 in reversed(camp.get("years") or []):
            if y0 <= year and (camp["facts"].get(y0) or {}).get("tech_keys"):
                tech_keys = camp["facts"][y0]["tech_keys"]
                break
    rk = person.get("region_key") or ""
    rn = person.get("state") or ""
    sf = _snap_state_facts_at(camp, year, rk, rn)
    goods = _peer_synth_goods(sol, tech_keys)
    tier_b = J._tier_of(sol)
    seed_key = f"peer|{camp['folder']}|{person['seed']}|t{tier_b}|e{year // 15}"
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
    """取指定年份的全国平均生活水平; 该年缺失时取最近有记录年份。"""
    f = camp["facts"].get(year)
    if f and isinstance(f.get("sol"), (int, float)):
        return float(f["sol"])
    years = camp.get("years") or []
    best = None
    best_dist = 10**9
    for y in years:
        v = (camp["facts"].get(y) or {}).get("sol")
        if isinstance(v, (int, float)):
            d = abs(y - year)
            if d < best_dist:
                best_dist = d
                best = float(v)
    return best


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

            if start_tier == "lower" and age >= up_min_age_lm and up_score >= 3:
                ptypes = _TIER_UP_POP_TYPES[("lower", "middle")]
                new_pt = ptypes[seed % len(ptypes)]
                new_role = J.POP_TYPE_NAMES.get(new_pt, new_pt)
                new_wp = _pick_workplace_for_pop_type(camp, person, new_pt, y, seed)
                reason = ("受惠于国民生活改善与教育普及，凭技艺与积蓄站稳脚跟"
                          if (has_school or lit_ok)
                          else "乘实业扩张与市景走高之势，凭手艺与积蓄站稳脚跟")
                mobility = {
                    "year": y, "age": age, "direction": "up",
                    "from_tier": "lower", "to_tier": "middle",
                    "new_pop_type": new_pt, "new_role": new_role,
                    "workplace": new_wp, "reason": reason,
                }
                break
            if start_tier == "middle" and age >= up_min_age_mu and up_score >= 4 and avg_y >= 16.0:
                ptypes = _TIER_UP_POP_TYPES[("middle", "upper")]
                new_pt = ptypes[seed % len(ptypes)]
                new_role = J.POP_TYPE_NAMES.get(new_pt, new_pt)
                new_wp = _pick_workplace_for_pop_type(camp, person, new_pt, y, seed)
                reason = "乘实业兴起与经济扩张之势，积资入股跻身地方上层"
                mobility = {
                    "year": y, "age": age, "direction": "up",
                    "from_tier": "middle", "to_tier": "upper",
                    "new_pop_type": new_pt, "new_role": new_role,
                    "workplace": new_wp, "reason": reason,
                }
                break

            # 2) 向下跌落
            if start_tier == "upper":
                regime_hit = bool(laws_y & {
                    "law_council_republic", "law_collectivized_agriculture",
                    "law_command_economy",
                })
                if regime_hit or sol_ratio <= 0.85 or (y in war_years and y in epi_years):
                    ptypes = _TIER_DOWN_POP_TYPES[("upper", "middle")]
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
            elif start_tier == "middle":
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
    """人生关键节点表: 6—12 行, 依阶层与实际史事生成, 严格不越过封档时间红线。"""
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
        """节点链接取当年家庭访谈数值, 该年缺失时回退开局年数值。"""
        key = _FAMILY_RATE_KEYS[field]
        v = ((camp["facts"].get(fy + age) or {}).get("family") or {}).get(key)
        return v if v is not None else person.get(field)

    fi = camp["first"].get("family") or {}
    pop_type = fi.get("pop_type") or person.get("pop_type") or ""
    tier = person.get("tier_start") or _family_tier(pop_type)
    base_role = J.POP_TYPE_NAMES.get(pop_type, person["father_job"])
    base_wp = person.get("workplace") or _pick_workplace_for_pop_type(
        camp, person, pop_type or "laborers", fy, int(person.get("seed") or 0))

    def role_at(age):
        if mob and age >= mob["age"]:
            return mob["new_role"]
        return base_role

    def wp_at(age):
        if mob and age >= mob["age"] and mob.get("workplace"):
            return mob["workplace"]
        return base_wp

    add(0, person["place"], "初生",
        f"出生在{person['place']}的{person['father_job']}人家，父在{base_wp}谋生，家中排行第{person['rank_in_family']}",
        f"当年全国人口 {_fmt_pop(camp['first']['pop'])}；{living_at(0, initial=True)}",
        "family_interview", "立人物")

    if mode == "short":
        if tier == "upper":
            child_ev = f"随父母居于{person['place']}府邸，家中账目与家产由管事与父亲打理"
        elif tier == "middle":
            child_ev = f"在{person['place']}的书案与铺面间长大，耳濡目染父辈在{base_wp}做{person['father_job']}的营生"
        else:
            child_ev = f"在{person['place']}的街巷间长大，家里靠父亲在{base_wp}做{person['father_job']}过活，{_goods_line(person)}"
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
        add(9, base_wp, "童工",
            f"到{base_wp}帮工，工钱按日结算",
            f"家中 {person['children_count']} 个孩子，早早分担生计",
            "education_law", "立人物")

    if tier == "upper":
        youth_ev = f"开始接手家族在{person['place']}{base_wp}的产业事务或军政历练"
    elif tier == "middle":
        youth_ev = f"在{person['place']}的{base_wp}{_job_verb(pop_type)}{base_role}，初次独立领薪"
    else:
        youth_ev = f"在{person['place']}的{base_wp}做{base_role}，第一次自己领工钱"
    add(15, person["place"], base_role,
        youth_ev,
        living_at(15),
        "professions", "转身份")

    if tier == "upper":
        spouse_desc = "门当户对的同教人家"
    elif tier == "middle":
        spouse_desc = "同教的商贾或职员人家"
    else:
        spouse_desc = "同教的寻常人家"
    add(22, person["place"], "丈夫" if person["gender"] == "male" else "妻子",
        f"与{spouse_desc}结亲，另立门户",
        f"当年全国出生率 {rate_at(22, 'birth_rate') or '—'}%，"
        f"死亡率 {rate_at(22, 'death_rate') or '—'}%",
        "birth_rate_pct", "转身份")

    birth_mille = ""
    if isinstance(rate_at(26, "birth_rate"), (int, float)):
        birth_mille = f"，每千人约 {rate_at(26, 'birth_rate') * 10:.0f} 人"
    add(26, person["place"], "父亲" if person["gender"] == "male" else "母亲",
        "长子或长女出生，家计添了一副碗筷",
        f"当年全国出生率 {rate_at(26, 'birth_rate') or '—'}%{birth_mille}",
        "children_count", "压时代")

    if mob and mob["age"] <= max_age:
        f_zh = _TIER_ZH[mob["from_tier"]]
        t_zh = _TIER_ZH[mob["to_tier"]]
        verb = "跨越至" if mob["direction"] == "up" else "滑落至"
        mob_wp = mob.get("workplace") or base_wp
        mob_pt = mob.get("new_pop_type") or ""
        head_tag = "家境跃升：" if mob["direction"] == "up" else "家境收紧："
        add(mob["age"], person["place"],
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
            add(age, person["place"], role,
                ev,
                f"{w['start_year']} 年与{_join(w['opponents'], 2)}开战，我国阵亡 "
                f"{_fmt_people(w['player_dead'])}",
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
            add(47, person["place"], role_at(47),
                f"在{wp_at(47)}劳作多年后体力渐衰，改作轻省工计",
                living_at(47),
                "hazard_excess_pct", "收束")
        add(60, person["place"], "祖母" if person["gender"] == "female" else "祖父",
            "年届花甲，与子女同住或守着旧宅过日子",
            living_at(60),
            "sol", "收束")
        add(person["death_age"], person["place"], "终老",
            f"在{person['place']}去世，享年 {person['death_age']} 岁",
            f"{living_at(person['death_age'])}；当年死亡率 {rate_at(person['death_age'], 'death_rate') or '—'}%",
            "death_rate_pct", "收尾")
    elif mode == "truncate" and max_age >= 10:
        if not any(n["age"] == max_age for n in nodes):
            add(max_age, person["place"], role_at(max_age),
                f"{end} 年时年 {max_age} 岁，仍在{person['place']}的{wp_at(max_age)}操持生计与家事，前路未尽",
                f"{end} 年全国人口 {_fmt_pop(camp['last']['pop'])}；{living_at(max_age)}",
                "sol", "收束")

    # 同一岁去重（保留更贴时代或阶级跨越的那一条），按年份排序
    by_year = {}
    for n in nodes:
        old = by_year.get(n["year"])
        if old is None or n["func"] in ("阶级跨越", "压时代", "收尾", "收束"):
            if old is not None and old["func"] == "阶级跨越" and n["func"] != "收尾":
                continue
            by_year[n["year"]] = n
    return sorted(by_year.values(), key=lambda n: n["year"])[:12]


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
    birth_life = _peer_living_at(camp, person, person["birth_year"])
    end_life = _peer_living_at(camp, person, end_ref_y)
    birth_desc = _peer_life_summary(birth_life, ("衣着", "饭食", "居所", "出行"), max_items=3)
    end_diff = _peer_life_diff(birth_life, end_life, person.get("sol"), person.get("end_sol"))
    birth_band = J.sol_band(person.get("sol")) or t_start
    end_band = J.sol_band(person.get("end_sol")) or t_end
    mob = person.get("mobility")
    if mob:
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
    lines = [
        f"{title}" + (f"（{change}）" if change else ""),
        f"姓名：{person['name']}（{person['gender_zh']}，{person['birth_year']} 年生，"
        f"生于{person['state'] or '—'}的{person['place']}，家中排行第{person['rank_in_family']}）",
        f"家世：父为{person['father_job']}，{'供职于' if person['father_job'] in ('教士', '官僚', '军官', '学者') else '受雇于'}"
        f"{person['workplace'] or '本地产业'}；"
        f"全家 {person['children_count']} 个孩子；家庭识字率 {_pct_text(person['literacy'], 2)}；"
        f"出身家境{birth_band}（{t_start}）；恩格尔系数 {person['engel'] or '—'}",
    ]
    if birth_desc:
        lines.append(f"早年衣食住行：{birth_desc}")
    lines += [
        traj_line,
        f"族裔：{person['culture']}（{camp['start']} 年占全国人口 {person['culture_pct']:.1f}%）{cit_tail}",
        f"宗教：{person['religion']}（{camp['start']} 年占 {person['religion_pct']:.1f}%）{rel_tail}",
        f"同化：{person['assim_note']}",
        f"信仰：{person['rel_note']}",
    ]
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
CLOSING_RE = re.compile(r"^#{1,4}\s*(本卷之变|本期之变)\s*[:：]?\s*$")
_DROP_HEADING_RE = re.compile(r"^#{1,4}\s*(?:卷末总束|卷末收束|本卷总束|结语|小结)\s*[:：]?\s*$")
_LEAKED_BLOCK_TAG_RE = re.compile(
    r"【(?:逐年国情|财政收支|对外贸易|大事编年|本卷战事|制度与立法|"
    r"人口与社会|技术演进|同期世界|天下大势|大事记|本卷概览|撰稿说明|序论|尾声|导言|结语)】"
)


def _clean_epilogue_prose(text):
    """确定性清洗偶发泄入正文的史料块标签（如【天下大势】【尾声】）。"""
    return _LEAKED_BLOCK_TAG_RE.sub("", text or "")


def _normalize_subsections(body, subsecs=None):
    """规范卷内节标题为 ### 级，清理偶发块标签，剥离机械总束小标，兼容旧式「本卷之变」。"""
    subsecs = list(subsecs or [])
    lines = _clean_epilogue_prose(body).split("\n")
    out = []
    i = 0
    while i < len(lines):
        s = lines[i].strip()
        if _DROP_HEADING_RE.match(s):
            i += 1
            continue
        m_close = CLOSING_RE.match(s)
        if m_close:
            j = i + 1
            while j < len(lines) and not lines[j].strip():
                j += 1
            para = []
            while j < len(lines) and lines[j].strip():
                para.append(lines[j].strip())
                j += 1
            out.append(f"**{m_close.group(1)}**：" + "".join(para))
            i = j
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
        f"元首：{_ruler_phrase(last['ruler'] or first['ruler'], last.get('ruler_title') or first.get('ruler_title') or '')}｜人口：{_fmt_pop(first['pop'])} → "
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
    out += ["", "## 附二　国情统计", "",
            "| 年份 | GDP | 人口 | 生活水平 | 识字率 | 激进派 | 我国参战 |",
            "| --- | --- | --- | --- | --- | --- | --- |"]
    period = {"start": camp["start"], "end": camp["end"], "years": camp["span"], "no": 1}
    for y in _tick_years(camp, period):
        f = camp["facts"][y]
        wars = sum(1 for w in f["wars"] if w["player"])
        out.append(f"| {y} | {_fmt_money(f, _money_units(f, f['gdp']))} | {_fmt_pop(f['pop'])} | "
                   f"{f['sol']} | {_pct_text(f['literacy'], 2)} | {_pct_text(f['radicals'], 1)} | "
                   f"{wars} |")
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
            "- 战争只记伤亡、耗资与参战方；和约条款与战事编号不同源，胜负以可核者为准。"]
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
            "govt": last.get("govt") or first.get("govt") or "",
            "report_date": last.get("date") or last.get("save_date") or "",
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
    return msgs, int(brief["lo"] * 0.85)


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
