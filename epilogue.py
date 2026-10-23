# -*- coding: utf-8 -*-
"""封档总评: 一个存档会话的国史总评, 按历史教科书体分卷写作, 末附《同龄人》人物志。

数据只取 `output/<国名>/data/raw_<年份>.json` 与 `history.json`, 不读存档、不熔化 melt,
因此任何一台留有 output/ 的机器都能离线封档。

分工遵循 prompt-last 铁律: 分期、事件账本、逐年指标、年表、统计表、人物档案、人生节点、
姓名、字数与标题层级全部由程序确定性生成; 模型只负责把已给的事实写成段落。
"""
import datetime
import glob
import hashlib
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor

import journal as J
import style

KIND_DIR = "封档总评"
EVENT_CAP = 15            # 单卷事件账本上限
TIMELINE_CAP = 40         # 同龄人国史时间线行数上限
BIO_MIN_SPAN = 25         # 达到此年数写完整一生
BIO_SHORT_SPAN = 10       # 低于此年数只写童年片段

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


def _war_facts(w, player_tag):
    """一条战争记录 → 程序可用的精简事实。"""
    start_y, _m, _d = _date_parts(w.get("start_date"))
    peace_y, _pm, _pd = _date_parts(w.get("peace_date"))
    if peace_y == 1:
        peace_y = None
    parts = w.get("participants") or []
    side = None
    for p in parts:
        if player_tag and p.get("definition") == player_tag:
            side = p.get("side")
            break
    by_side = w.get("casualties_by_side") or {}
    dead = (w.get("casualties_total") or 0) * 100000
    player_dead = (by_side.get(side) or 0) * 100000 if side else 0
    init = [p.get("name") for p in parts if p.get("side") == "initiator"]
    targ = [p.get("name") for p in parts if p.get("side") == "target"]
    if side == "initiator":
        others = targ
        allies = [p.get("name") for p in parts
                  if p.get("side") == "initiator" and p.get("definition") != player_tag]
    elif side == "target":
        others = init
        allies = [p.get("name") for p in parts
                  if p.get("side") == "target" and p.get("definition") != player_tag]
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


def _year_facts(data):
    """单年 raw_*.json → 精简事实 (丢弃原始大字典, 长会话也省内存)。"""
    player_tag = data.get("player_tag")
    wars = {}
    for key in ("wars", "prev_year_wars", "last_year_wars"):
        for w in data.get(key) or []:
            if not isinstance(w, dict):
                continue
            wf = _war_facts(w, player_tag)
            old = wars.get(wf["id"])
            if old is None or wf["dead"] >= old["dead"]:
                wars[wf["id"]] = wf
    laws = set(data.get("active_laws") or data.get("laws") or [])
    states = [s.get("name") for s in (data.get("states") or []) if s.get("name")]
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
    return {
        "year": data.get("year"),
        "date": data.get("date") or "",
        "report_date": data.get("date") or data.get("save_date") or "",
        "govt": data.get("govt") or "",
        "govt_key": data.get("govt_key") or "",
        "govt_law": data.get("govt_law") or "",
        "full_name": data.get("player_full") or data.get("player") or "",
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
        "subjects": [s.get("name") for s in (data.get("subjects") or []) if s.get("name")],
        "rivals": [s.get("name") for s in (data.get("rivals") or []) if s.get("name")],
        "powers": [(p.get("name") or "?", p.get("prestige") or 0)
                   for p in (data.get("powers") or [])],
        "states": states,
        "emigration": _emigration(data.get("states")),
        "epidemic": {"active": bool(epr.get("active")), "outbreaks": outbreaks},
        "techs": list(data.get("techs") or []),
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


def load_campaign(folder_dir):
    """读一个会话的全部逐年事实; 返回 {folder, years, facts, span, ...}。"""
    years = data_years(folder_dir)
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
        if abs(len(fb["states"]) - len(fa["states"])) >= 2:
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
    """会话内出现过的全部战争, 同一战事取伤亡最完整的一条。"""
    seen = {}
    for y in camp["years"]:
        for w in camp["facts"][y]["wars"]:
            old = seen.get(w["id"])
            if old is None or w["dead"] >= old["dead"]:
                seen[w["id"]] = w
    return list(seen.values())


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
        if fa["govt_key"] != fb["govt_key"]:
            rows.append((cur, "制度", f"政体由{fa['govt']}改为{fb['govt']}", 0))
        if fa["ruler"] != fb["ruler"] and fb["ruler"]:
            title = fb["ruler_title"] or "元首"
            rows.append((cur, "人物", f"{_ruler_ig_prefix(fb)}{fb['ruler']}"
                                      f"{_ruler_takes_office(fb['govt_key'])}{title}", 0))
        if fa["capital"] != fb["capital"] and fb["capital"]:
            rows.append((cur, "建制", f"都城由{fa['capital']}迁至{fb['capital']}", 0))
        gained = [s for s in fb["states"] if s not in fa["states"]]
        lost = [s for s in fa["states"] if s not in fb["states"]]
        if gained:
            rows.append((cur, "疆域", f"并入{'、'.join(gained)}", 1))
        if lost:
            rows.append((cur, "疆域", f"失去{'、'.join(lost)}", 1))
        sub_gain = [s for s in fb["subjects"] if s not in fa["subjects"]]
        sub_lost = [s for s in fa["subjects"] if s not in fb["subjects"]]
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
        for t in fb["treaties"]:
            name, date, a, b = t
            if _date_parts(date)[0] == cur and camp["folder"] in (a, b):
                other = b if camp["folder"] == a else a
                rows.append((cur, "外交", f"与{other}签订《{name}》", 1))
    for w in wars:
        if w["player"] and w["start_year"]:
            opp = _join(w["opponents"], 3)
            rows.append((w["start_year"], "战争", f"与{opp}开战", 0))
        if w["player"] and w["peace_year"]:
            rows.append((w["peace_year"], "战争", f"与{_join(w['opponents'], 3)}停战", 0))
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


def _polity_suffix(govt, govt_law):
    try:
        return J._polity_suffix(govt, govt_law)
    except Exception:
        return None


def shared_block(camp, periods):
    first, last = camp["first"], camp["last"]
    gdp0 = _money_units(first, first["gdp"])
    gdp1 = _money_units(last, last["gdp"])
    period_line = "｜".join(
        f"第{cn_no(p['no'])}卷 {p['start']}—{p['end']}" for p in periods)
    ruler = last["ruler"] or first["ruler"]
    ruler_title = last["ruler_title"] or first["ruler_title"]
    ruler_ig = last.get("ruler_ig") or first.get("ruler_ig") or ""
    ruler_note = "，".join(x for x in (ruler_title, f"{ruler_ig}集团" if ruler_ig else "")
                           if x)
    trade = _trade_digest(camp)
    trade_line = f"【贸易】{trade}\n" if trade else ""
    return (
        f"【国名】{camp['full_name']}\n"
        f"【纪年】{camp['start']}—{camp['end']}年（共{camp['span']}年）\n"
        f"【政体】{first['govt']}（{camp['start']} 年）；{last['govt']}（{camp['end']} 年）\n"
        f"【元首】{ruler}（{ruler_note}）\n"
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
            f"{y}  GDP {_fmt_money(f, gdp)}  人口 {_fmt_pop(f['pop'])}  "
            f"生活水平 {f['sol']}  识字率 {_pct_text(f['literacy'], 2)}  "
            f"激进派 {_pct_text(f['radicals'], 1)}  战事 {wars}")
    return "\n".join(lines)


def _fiscal_lines(camp, period):
    """Render the national fiscal block for one volume.

    All amounts come from the save-extracted `fiscal` block; percentages are
    computed there as well, so the model only has to copy them into prose.
    """
    rows = []
    last = None
    last_year = None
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
        last = fiscal
        last_year = y
        pct = abs(fiscal.get("balance_pct_gdp") or 0)
        word = "盈余" if balance > 0 else ("赤字" if balance < 0 else "收支相抵")
        tail = f"{word}{_fmt_money(f, _money_units(f, abs(balance)))}" if balance else word
        rows.append(
            f"{y}年：岁入{_fmt_money(f, _money_units(f, revenue))}，"
            f"岁出{_fmt_money(f, _money_units(f, expense))}，"
            f"{tail}，占GDP{pct:.1f}%。")
    if not rows or not last:
        return ""
    revenue_bits = J.revenue_share_bits(last)
    if revenue_bits:
        rows.append(f"岁入（{last_year}年）：" + "、".join(revenue_bits) + "。")
        tax_share = last.get("tax_to_revenue")
        if isinstance(tax_share, (int, float)):
            rows.append(f"税收占岁入：{tax_share:.1f}%。")
    else:
        tax = last.get("tax_shares") or {}
        tax_bits = []
        for key, label in (("tariff", "关税"), ("poll", "人头税"),
                           ("income", "所得税"), ("dividend", "股息税")):
            value = tax.get(key)
            if isinstance(value, (int, float)) and (value > 0 or key in ("tariff", "poll")):
                tax_bits.append(f"{label}{value:.1f}%")
        if tax_bits:
            rows.append(f"税项（{last_year}年）：" + "、".join(tax_bits) + "。")
    spending = last.get("spending_shares") or {}
    spend_bits = []
    for key, label in (("army", "陆军支出"), ("navy", "海军支出"),
                       ("bureaucracy", "官僚"), ("university", "大学"),
                       ("arts", "艺术学院"), ("construction", "建设"),
                       ("subsidies", "补贴"), ("interest", "国债利息"),
                       ("pacts", "外交协定"), ("other", "其他")):
        value = spending.get(key)
        if isinstance(value, (int, float)) and value > 0:
            spend_bits.append(f"{label}{value:.1f}%")
    if spend_bits:
        rows.append(f"支出（{last_year}年）：" + "、".join(spend_bits) + "。")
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


def _war_lines(camp, period):
    lines = []
    for w in all_wars(camp):
        if not w["player"]:
            continue
        s = w["start_year"] or period["start"]
        e = w["peace_year"] or camp["end"]
        if s > period["end"] or e < period["start"]:
            continue
        cost = _money_units(camp["facts"].get(s) or camp["first"], w["cost"])
        span = f"{s}—{e}" if w["peace_year"] else f"{s} 年起"
        lines.append(
            f"{span}｜对手：{_join(w['opponents'], 4)}｜我国阵亡 {_fmt_people(w['player_dead'])}，"
            f"对方 {_fmt_people(w['enemy_dead'])}｜耗资 {_fmt_money(camp['facts'].get(s) or camp['first'], cost)}"
            f"｜参战方 {w['participant_count']} 国")
    return "\n".join(lines) if lines else "本期无我国参战的战事。"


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
    return "；".join(bits) if bits else "本期法律框架沿袭前制，无增废。"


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
        return "本期无新技术投入使用。"
    return "本期投入使用：" + "、".join(new[:12])


def _world_lines(camp, period):
    wars = [w for w in all_wars(camp)
            if not w["player"] and w["great_power"]
            and period["start"] <= (w["start_year"] or 0) <= period["end"]]
    lines = []
    for w in wars[:3]:
        lines.append(f"{w['start_year']} 年：{_join(w['opponents'], 2)}与{_join(w['allies'], 2)}交战")
    return "\n".join(lines) if lines else "本期天下无大战。"


def subsections(camp, period):
    """本期有材料的子目 (顺序固定)。"""
    out = ["政治与制度", "经济与财政", "社会与人口"]
    f0 = camp["facts"].get(period["start"] - 1) or camp["facts"][period["start"]]
    f1 = camp["facts"][period["end"]]
    has_foreign = bool(
        [w for w in all_wars(camp) if w["player"] and
         period["start"] <= (w["start_year"] or 0) <= period["end"]]
        or f1["subjects"] or f1["rivals"]
        or f1["treaties"] != f0["treaties"]
        or f1["prestige"] != f0["prestige"])
    if has_foreign:
        out.append("对外关系与战争")
    new_tech = [t for t in f1["techs"] if t not in f0["techs"]]
    if new_tech or abs((f1["literacy"] or 0) - (f0["literacy"] or 0)) >= 1.0:
        out.append("技术与文化")
    return out


def volume_block(camp, period, subsecs):
    lo = min(1800, max(900, int(period["years"] * 150)))
    hi = min(2200, lo + 450)
    sub_lines = "\n".join(f"### {'一二三四五六'[i]}、{name}" for i, name in enumerate(subsecs))
    fiscal = _fiscal_lines(camp, period)
    fiscal_part = f"\n\n【财政】\n{fiscal}" if fiscal else ""
    trade = _trade_lines(camp, period)
    trade_part = f"\n\n【贸易】\n{trade}" if trade else ""
    return (
        f"【本卷】第{period['no']}卷｜{period['start']} 年至 {period['end']} 年"
        f"（{period['years']} 年）\n"
        f"【子目】\n{sub_lines}\n\n"
        f"【逐年国情】\n{_indicator_lines(camp, period)}{fiscal_part}{trade_part}\n\n"
        f"【大事记】\n{ledger_text(camp, period['start'], period['end'], EVENT_CAP)}\n\n"
        f"【战争】\n{_war_lines(camp, period)}\n\n"
        f"【法制】\n{_law_lines(camp, period)}\n\n"
        f"【社会】\n{_society_lines(camp, period)}\n\n"
        f"【技术】\n{_tech_lines(camp, period)}\n\n"
        f"【天下大势】\n{_world_lines(camp, period)}\n\n"
        f"【字数】{lo} 至 {hi} 字；每节 {max(180, lo // max(1, len(subsecs)))} 至 "
        f"{max(260, hi // max(1, len(subsecs)))} 字"
    )


def volumes_digest(camp, parts):
    """各卷卷题与卷首判断句, 供导言/结语引用。"""
    lines = []
    for p in parts:
        title = p.get("title") or _volume_title_fallback(p["no"])
        first = _first_sentence(p.get("text") or "")
        lines.append(f"第{cn_no(p['no'])}卷《{title}》（{p['start']}—{p['end']}）"
                     f"｜首句：{first}")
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
    while i < len(lines) and (not lines[i].strip() or lines[i].lstrip().startswith("#")):
        i += 1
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
        "place": fi.get("hub_name") or first["capital"] or folder,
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
        out["assim_note"] = "属主体文化，姓名与语言无需改换"
    else:
        out["assim_note"] = (
            f"{first['year']} 年国法未载公民权法，族裔按当时惯例处理")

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
        out["rel_note"] = f"与国教同为{state_rel}，无改宗之事"
    else:
        out["rel_note"] = f"{first['year']} 年国法未载宗教法，信仰按家中旧例"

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
    suffix = _polity_suffix(camp["first"]["govt"], camp["first"]["govt_law"])
    noun = BIO_POLITY.get(suffix or "")
    name = noun or camp["folder"]
    return f"《{name}的同龄人》"


def _bio_change_line(camp):
    first, last = camp["first"], camp["last"]
    if first["govt"] != last["govt"]:
        return f"{camp['start']}—{camp['end']} 年为{first['govt']}，其间政体改为{last['govt']}"
    return ""


def _goods_line(person):
    goods = [g for g in person.get("goods") or [] if g]
    if not goods:
        return "家里按日采买口粮与柴火"
    return "家里常买" + "、".join(goods[:4])


def life_nodes(camp, person):
    """人生节点表: 10—14 行, 每行一个可叙述的动作; 年龄越出存档跨度时整条跳过。"""
    fy = person["birth_year"]
    end = camp["end"]
    truncate = camp["span"] < BIO_MIN_SPAN
    limit = end if truncate else min(person["death_year"], end + 5)
    max_age = limit - fy
    nodes = []

    def add(age, place, role, event, link, source, func):
        if age < 0 or age > max_age:
            return
        nodes.append({
            "year": fy + age, "age": age, "place": place, "role": role,
            "event": event, "link": link, "source": source, "func": func,
        })

    def sol_at(age):
        f = camp["facts"].get(fy + age)
        return (f or {}).get("sol") or person["sol"]

    fi = camp["first"].get("family") or {}
    add(0, person["place"], "婴儿",
        f"出生在{person['place']}的{person['father_job']}人家，排行第{person['rank_in_family']}",
        f"当年全国人口 {_fmt_pop(camp['first']['pop'])}",
        "family_interview", "立人物")
    add(1, person["place"], "幼儿",
        "断奶，母亲回到作坊上工，由姐姐背着",
        f"家里 {person['children_count']} 个孩子，靠一份工资过活",
        "children_count", "立人物")
    add(2, person["place"], "幼儿",
        "会走路，在巷子里跟着大孩子捡柴",
        _goods_line(person),
        "consumption_goods", "立人物")
    add(3, person["place"], "幼儿",
        _goods_line(person),
        f"家庭生活水平 {person['sol']}，恩格尔系数 {person['engel'] or '—'}",
        "consumption_goods", "立人物")
    school = person.get("education_law") not in ("", "law_no_schools")
    white_collar = fi.get("pop_type") in (
        "clergymen", "bureaucrats", "officers", "aristocrats", "academics",
        "capitalists", "shopkeepers", "clerks", "engineers", "machinists")
    if school and (person.get("literacy") or 0) >= 15:
        add(8, person["place"], "学生",
            f"进{'教会' if 'religious' in (person.get('education_law') or '') else ''}学堂，"
            f"课本与教义问答各一册",
            f"{_law_text(J.law_zh(person['education_law']))}下的初等教育",
            "education_law", "转身份")
    elif white_collar or (person.get("literacy") or 0) >= 25:
        add(8, person["place"], "学生",
            "在家中随父亲识字，抄写教区名册与账目",
            f"家庭识字率 {_pct_text(person['literacy'], 2)}，本地无公立学校",
            "literacy_pct", "转身份")
    else:
        add(9, person["workplace"] or person["place"], "童工",
            f"到{person['workplace'] or '作坊'}做童工，工钱按日结算",
            f"{_law_text(J.law_zh(person['education_law']))}与家中 {person['children_count']} 个孩子",
            "education_law", "立人物")
    add(15, person["place"], J.POP_TYPE_NAMES.get(fi.get("pop_type") or "", "劳工"),
        f"在{person['place']}做{person['father_job']}，第一次自己领工钱",
        f"当年生活水平 {sol_at(15)}",
        "professions", "转身份")
    add(22, person["place"], "丈夫" if person["gender"] == "male" else "妻子",
        f"与同教的一个{'洗衣妇' if person['gender'] == 'male' else '织工'}成婚，另租一间屋",
        f"当年全国出生率 {person['birth_rate'] or '—'}%，死亡率 {person['death_rate'] or '—'}%",
        "birth_rate_pct", "转身份")
    birth_mille = ""
    if isinstance(person.get("birth_rate"), (int, float)):
        birth_mille = f"，每千人约 {person['birth_rate'] * 10:.0f} 人"
    add(26, person["place"], "父亲" if person["gender"] == "male" else "母亲",
        "第一个孩子出生，家里添一张床",
        f"当年全国出生率 {person['birth_rate'] or '—'}%{birth_mille}",
        "children_count", "压时代")

    for w in all_wars(camp):
        if not w["player"] or not w["start_year"]:
            continue
        age = w["start_year"] - fy
        if 16 <= age <= 45:
            role = "士兵" if person["father_job"] in ("军人", "军官") else "军需工"
            add(age, person["place"], role,
                "随征兵名册入伍" if role == "士兵" else f"转到{person['workplace'] or '工场'}赶制军需",
                f"{w['start_year']} 年与{_join(w['opponents'], 2)}开战，我国阵亡 "
                f"{_fmt_people(w['player_dead'])}",
                "wars", "压时代")
            break
    for y in camp["years"]:
        epr = camp["facts"][y]["epidemic"]
        if not epr["active"] or not epr["outbreaks"]:
            continue
        age = y - fy
        if not (4 <= age <= 60):
            continue
        o = epr["outbreaks"][0]
        if person["state"] and o["states"] and person["state"] not in o["states"]:
            continue
        add(age, person["place"], "病愈者",
            f"{o['disease']}传到{person['state'] or person['place']}，邻家有人病殁",
            f"{y} 年疫情，全境病殁 {_fmt_people(o['deaths'])}",
            "epidemic", "压时代")
        break
    for y in camp["years"]:
        age = y - fy
        if not (20 <= age <= max_age):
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
                f"{_law_text(J.law_zh(law))}施行，家里的文书与课本随之更换",
                f"{y} 年立法",
                "laws", "压时代")
            break
    if person["gender"] == "male" and person["father_job"] in ("劳工", "农民", "自给农"):
        add(47, person["place"], "老工人",
            "腰伤之后改做零工，工钱按件计",
            f"当年生活水平 {sol_at(47)}",
            "hazard_excess_pct", "收束")
    add(60, person["place"], "祖母" if person["gender"] == "female" else "祖父",
        "搬去子女家，随身带一口旧箱子",
        f"当年生活水平 {sol_at(60)}",
        "sol", "收束")
    if truncate and max_age >= 5 and not any(n["age"] == max_age for n in nodes):
        add(max_age, person["place"], "学徒",
            f"在{person['workplace'] or '作坊'}当学徒，跟着师傅记账",
            f"{camp['end']} 年，本志止于此",
            "professions", "收束")
    if not truncate:
        add(person["death_age"], person["place"], "死者",
            f"死于{person['place']}，年 {person['death_age']}",
            f"当年死亡率 {person['death_rate'] or '—'}%，高危劳动 {person['hazard'] or '—'}%",
            "death_rate_pct", "收尾")
    nodes.sort(key=lambda n: n["year"])
    return nodes[:14]


def bio_person_block(camp, person):
    """传主档案: 程序判定的事实, 一行一项。"""
    title = _bio_title(camp)
    change = _bio_change_line(camp)
    lines = [
        f"{title}" + (f"（{change}）" if change else ""),
        f"姓名：{person['name']}（{person['gender_zh']}，{person['birth_year']} 年生，"
        f"生于{person['state'] or '—'}的{person['place']}，家中排行第{person['rank_in_family']}）",
        f"家世：父为{person['father_job']}，{'供职于' if person['father_job'] in ('教士', '官僚', '军官', '学者') else '受雇于'}"
        f"{person['workplace'] or '本地作坊'}；"
        f"全家 {person['children_count']} 个孩子；家庭识字率 {_pct_text(person['literacy'], 2)}；"
        f"生活水平 {person['sol']}；恩格尔系数 {person['engel'] or '—'}",
        f"族裔：{person['culture']}（{camp['start']} 年占全国人口 {person['culture_pct']:.1f}%）"
        + (f"｜公民权法：{person['cit_law_zh']}"
           if person['cit_law_zh'] else f"｜{camp['start']} 年国法未载公民权法"),
        f"宗教：{person['religion']}（{camp['start']} 年占 {person['religion_pct']:.1f}%）"
        + (f"｜宗教法：{person['rel_law_zh']}"
           if person['rel_law_zh'] else f"｜{camp['start']} 年国法未载宗教法"),
        f"同化：{person['assim_note']}",
        f"信仰：{person['rel_note']}",
    ]
    if person["culture_changed"]:
        lines.append(f"登记名：{person['official_name']}（本名 {person['name']} 留在家中）")
    if camp["span"] >= BIO_MIN_SPAN:
        lines.append(f"卒年：{person['death_year']}，年 {person['death_age']}")
    else:
        lines.append(f"本志止于 {camp['end']} 年，时年 {camp['end'] - person['birth_year']} 岁")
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
            bits = ([f"国情｜人口 {_fmt_pop(f['pop'])}，生活水平 {f['sol']}"] if f else ["国情｜—"])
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
    """把模型输出拆成 (卷题, 正文); 卷题是首行短句, 缺失时用回退题。"""
    text = (text or "").strip()
    lines = text.split("\n")
    title = ""
    i = 0
    while i < len(lines) and not lines[i].strip():
        i += 1
    if i < len(lines):
        head = lines[i].strip().lstrip("#").strip()
        head = re.sub(r"^第[一二三四五六七八九十\d]+卷[　\s、.．:：]*", "", head).strip()
        if head and len(head) <= 24 and not re.search(r"[。！？，、；：]", head):
            title = head
            lines = lines[i + 1:]
    body = "\n".join(lines).strip()
    return title or _volume_title_fallback(no), body


SECTION_RE = re.compile(r"^#{1,4}\s*(?:[一二三四五六]、)?\s*(.+?)\s*$")
CLOSING_RE = re.compile(r"^#{1,4}\s*(本卷之变|本期之变)\s*[:：]?\s*$")


def _normalize_subsections(body, subsecs):
    """把模型写的子目标题规范成 ### 一、政治与制度; 卷末「本卷之变」并回正文。"""
    lines = (body or "").split("\n")
    out = []
    i = 0
    while i < len(lines):
        s = lines[i].strip()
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
            for k, sub in enumerate(subsecs):
                if name == sub or name.endswith(sub):
                    out.append(f"### {'一二三四五六'[k]}、{sub}")
                    break
            else:
                out.append(lines[i])
            i += 1
            continue
        out.append(lines[i])
        i += 1
    return "\n".join(out).strip()


def _assemble(camp, periods, intro, parts, outro, bio_text, person):
    first, last = camp["first"], camp["last"]
    gdp0 = _money_units(first, first["gdp"])
    gdp1 = _money_units(last, last["gdp"])
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    body = [
        f"<!-- 篇目: 封档总评 | 国名: {camp['folder']} | 起止: {camp['start']}-{camp['end']} | "
        f"生成时间: {now} -->",
        "",
        f"# 《{camp['full_name']}封档总评（{camp['start']}—{camp['end']}）》",
        "",
        f"> {camp['start']}—{camp['end']}年｜政体：{last['govt']}｜"
        f"元首：{last['ruler'] or first['ruler']}｜人口：{_fmt_pop(first['pop'])} → "
        f"{_fmt_pop(last['pop'])}｜疆域：{len(last['states'])} 州｜编者：V3 Journal",
        "",
        "## 导言",
        "",
        intro.strip(),
        "",
    ]
    for p in parts:
        body += [f"## 第{cn_no(p['no'])}卷　{p['title']}（{p['start']}—{p['end']}）", "",
                 _normalize_subsections(p["text"], p["subsections"]), ""]
    body += ["## 结语", "", outro.strip(), "", "---", ""]
    if bio_text:
        body += [f"## {_bio_title(camp)}", ""]
        change = _bio_change_line(camp)
        if change:
            body += [f"> {change}", ""]
        body += [bio_text.strip(), ""]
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
            print(f"  {i}. {c['folder']}｜{c['start']}—{c['end']}｜{c['span']} 年｜"
                  f"{c['govt']}｜最新存档 {c['report_date']}｜"
                  f"{'已封档' if c['done'] else '待封档'}")
        try:
            pick = int(input("选择会话（序号，回车取消）: ").strip() or "0")
        except (EOFError, ValueError):
            return None
        return cands[pick - 1] if 1 <= pick <= len(cands) else None
    idx = 0
    while True:
        os.system("cls")
        print("===== 封档总评：选择存档会话 =====")
        print("  ↑/↓ 选择 · 回车开始撰写 · Q 退出\n")
        for i, c in enumerate(cands):
            mark = "▶" if i == idx else " "
            state = "已封档" if c["done"] else "待封档"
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
    """共用块 + 各卷材料; 返回 (shared, {卷号: {...}})。"""
    shared = shared_block(camp, periods)
    vols = {}
    for p in periods:
        subs = subsections(camp, p)
        sub_lines = "\n".join(f"### {'一二三四五六'[i]}、{name}" for i, name in enumerate(subs))
        lo = min(1800, max(900, int(p["years"] * 150)))
        vols[p["no"]] = {
            "block": volume_block(camp, p, subs),
            "subsections": subs,
            "sub_block": sub_lines,
            "lo": lo,
            "hi": min(2200, lo + 450),
        }
    return shared, vols


def _volume_messages(camp, period, shared, v, prompt):
    fiscal = _fiscal_lines(camp, period)
    fiscal_section = f"【财政】\n{fiscal}\n\n" if fiscal else ""
    fiscal_rule = ("- 写财政时，按【财政】给出的岁入、岁出、盈余或赤字与各项占比行文；"
                   "数字照录，各项占比以上面的记载为准。\n") if fiscal else ""
    trade = _trade_lines(camp, period)
    trade_section = f"【贸易】\n{trade}\n\n" if trade else ""
    trade_rule = ("- 写对外贸易时，按【贸易】给出的出超或入超、出口与进口商品占比行文，"
                  "说明这个国家卖什么、买什么、贸易结构怎样变化。\n") if trade else ""
    return [{"role": "system", "content": prompt["system"]},
            {"role": "user", "content": prompt["volume_user"].format(
                shared=shared, no=period["no"], start=period["start"], end=period["end"],
                years=period["years"], subsections=v["sub_block"],
                indicators=_indicator_lines(camp, period),
                fiscal=fiscal_section, fiscal_rule=fiscal_rule,
                trade=trade_section, trade_rule=trade_rule,
                ledger=ledger_text(camp, period["start"], period["end"], EVENT_CAP),
                wars=_war_lines(camp, period),
                laws=_law_lines(camp, period),
                society=_society_lines(camp, period),
                tech=_tech_lines(camp, period),
                world=_world_lines(camp, period),
                lo=v["lo"], hi=v["hi"],
                sec_lo=max(180, v["lo"] // max(1, len(v["subsections"]))),
                sec_hi=max(260, v["hi"] // max(1, len(v["subsections"]))))}]


def run(cfg, folder=None, force=False, no_bio=False, dry_run=False):
    """撰写一个会话的封档总评; 返回写出的路径、None (取消) 或 False (找不到会话)。"""
    cands = candidates(cfg)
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
    camp = load_campaign(row["dir"])
    out_path = epilogue_path(camp)
    if os.path.exists(out_path) and not force and not dry_run:
        print(f"已存在, 跳过 (加 --force 重新撰写): {out_path}")
        return out_path

    periods = periodize(camp)
    shared, vols = build_materials(camp, periods)
    person = person_of(camp)
    nodes = life_nodes(camp, person)
    if no_bio:
        bio_mode = "off"
    elif camp["span"] >= BIO_MIN_SPAN:
        bio_mode = "full"
    elif camp["span"] < BIO_SHORT_SPAN:
        bio_mode = "short"
    else:
        bio_mode = "truncate"
    print(f"会话 {camp['folder']}：{camp['start']}—{camp['end']}（{camp['span']} 年），"
          f"分 {len(periods)} 卷，{camp['full_name']}", flush=True)
    print(f"材料：共用块 {len(shared)} 字，各卷 "
          + "、".join(f"第{p['no']}卷 {len(vols[p['no']]['block'])} 字" for p in periods)
          + f"；人物节点 {len(nodes)} 条", flush=True)
    if dry_run:
        print("\n===== 共用块 =====\n" + shared)
        for p in periods:
            print(f"\n===== 第{p['no']}卷材料 =====\n" + vols[p["no"]]["block"])
        if bio_mode != "off":
            print("\n===== 人物档案 =====\n" + bio_person_block(camp, person))
            print("\n===== 人生节点 =====\n" + bio_nodes_table(nodes))
            print("\n===== 国史时间线 =====\n" + bio_timeline(camp, person))
        print(f"\n输出路径（尚未写入）：{out_path}")
        return out_path

    J.check_api_key(cfg)
    prompt = style.EPILOGUE

    # 第一轮: 各卷 + 同龄人 (互不依赖)
    items = []
    for per in periods:
        v = vols[per["no"]]
        items.append((_volume_messages(camp, per, shared, v, prompt),
                      int(v["lo"] * 0.8), f"第{per['no']}卷", False))
    bio_block = bio_text = ""
    if bio_mode != "off":
        bio_block = bio_person_block(camp, person)
        timeline = bio_timeline(camp, person)
        bio_key = "bio_short_user" if bio_mode == "short" else "bio_user"
        if bio_mode == "short":
            bio_lo, bio_hi, n_lo, n_hi = 800, 1200, 3, 3
            mode_note = ""
        elif bio_mode == "full":
            bio_lo, bio_hi, n_lo, n_hi = 2200, 3200, 5, 7
            mode_note = "- 写到死亡；死亡年份与地点按上面列出的节点。\n"
        else:
            bio_lo, bio_hi, n_lo, n_hi = 1600, 2400, 5, 5
            mode_note = (f"- 写到 {camp['end']} 年为止；末节写到此年的一次日常，"
                         f"收在具体物件上。\n")
        bio_msgs = [{"role": "system", "content": prompt["bio_system"]},
                    {"role": "user", "content": prompt[bio_key].format(
                        shared=shared, person=bio_block, nodes=bio_nodes_table(nodes),
                        timeline=timeline, lo=bio_lo, hi=bio_hi, n_lo=n_lo, n_hi=n_hi,
                        birth_year=person["birth_year"], mode_note=mode_note)}]
        items.append((bio_msgs, bio_lo, "《同龄人》", True))
    print(f"撰写正文各卷与《同龄人》（{len(items)} 个请求）…", flush=True)
    texts = _draft_many(cfg, items)

    parts = []
    for i, per in enumerate(periods):
        title, body = _split_volume(texts[i], per["no"])
        parts.append({"no": per["no"], "start": per["start"], "end": per["end"],
                      "title": title, "text": body,
                      "subsections": vols[per["no"]]["subsections"]})
        print(f"  第{per['no']}卷《{title}》 {len(body)} 字", flush=True)
    if bio_mode != "off":
        bio_text = _normalize_bio_headings(texts[-1])
        print(f"  《同龄人》 {len(bio_text)} 字", flush=True)

    # 第二轮: 导言 + 结语 (需要各卷卷题与卷首判断句)
    digest = volumes_digest(camp, parts)
    intro_msgs = [{"role": "system", "content": prompt["front_system"]},
                  {"role": "user", "content": prompt["intro_user"].format(
                      shared=shared, volumes=digest, start=camp["start"], end=camp["end"],
                      n_volumes=len(parts))}]
    outro_msgs = [{"role": "system", "content": prompt["front_system"]},
                  {"role": "user", "content": prompt["outro_user"].format(
                      shared=shared, volumes=digest)}]
    print("撰写导言与结语…", flush=True)
    tail = _draft_many(cfg, [(intro_msgs, 320, "导言", True),
                             (outro_msgs, 240, "结语", True)])
    intro, outro = tail[0], tail[1]
    print(f"  导言 {len(intro)} 字，结语 {len(outro)} 字", flush=True)

    md = _assemble(camp, periods, intro, parts, outro, bio_text, person)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="") as f:
        f.write(md)
    J.log(f"封档总评已写出: {out_path}（导言 {len(intro)} 字，{len(parts)} 卷，"
          f"结语 {len(outro)} 字，同龄人 {len(bio_text)} 字）")
    print(f"已写出：{out_path}（共 {len(md)} 字）")
    # Refresh the reading page so the new epilogue can be opened right away.
    try:
        import htmlview
        page = htmlview.rebuild_session(cfg["journal_dir"], camp["folder"])
        if page:
            J.log(f"阅读页已更新: {page}")
    except Exception as e:
        J.log(f"阅读页更新失败: {e}")
    return out_path
