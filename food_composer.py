# -*- coding: utf-8 -*-
"""购物篮驱动的自由组合配餐引擎 (food_composer.py)。

从家庭实际消费篮子 (goods) 出发，按文化圈 × 食物档位 (SoL) × 时代/科技 ×
时令 × 宗教忌口动态组合自然通顺的菜名 (<做法><食材1>佐<食材2> /
<辅料><做法><主料> / <主料><做法><辅料>)，并与 data/food_heritages.json
既有地方经典菜池有机融合。

所有随机调用严格依赖调用方传入的 rnd (random.Random 实例)，绝不使用全局 random。
"""
import json
import os
import random
import re

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_PATH = os.path.join(SCRIPT_DIR, "data", "food_composer.json")

# 与 journal.py 保持完全一致的宗教忌口规则 (独立声明，零循环导入)
_RELIGION_BANS = {
    "pork": {
        "sunni", "shiite", "ibadi", "ismaili", "alawi", "druze",
        "jewish", "jewish_orthodox", "jewish_reform", "sikh",
    },
    "beef": {"hindu", "sikh"},
    "alcohol": {"sunni", "shiite", "ibadi", "ismaili", "alawi", "druze"},
}

_DIET_FORBIDDEN_TOKENS = {
    "pork": (
        "猪", "豕", "豚", "火腿", "培根", "腊肉", "腊肠", "香肠",
        "咸肉", "腌肉", "熏肉", "肉肠", "肉冻", "午餐肉",
    ),
    "beef": ("牛肉", "牛腩", "牛腱", "牛排", "牛骨", "小牛肉", "犊肉", "和牛"),
    "alcohol": (
        "酒", "白兰地", "香槟", "朗姆", "威士忌", "伏特加",
        "雪莉", "波特", "苦艾", "杜松子", "利口", "干邑",
        "勃艮第", "波尔多", "艾尔", "塔菲亚", "啤酒", "清酒", "烧酒",
    ),
}

_RELIGION_GOODS_BANS = {
    "alcohol": {"wine", "liquor"},
}

_FOOD_KEYS = frozenset((
    "grain", "meat", "fish", "groceries", "fruit",
    "tea", "coffee", "liquor", "wine", "sugar",
))

# T3+ (SoL >= 8) 严禁抽中的赤贫/下水/纯素豆糊词根 (仅池空兜底)
_POVERTY_OR_OFFAL_RE = re.compile(
    r"杂粮粥|粗粮粥|稀粥|玉米糊|黑麦粥|燕麦糊|窝窝头|糠|野菜|腌萝卜|咸菜|"
    r"羊杂|牛杂|猪血|鸭血|鸡血|血肠|血旺|猪皮|杂碎|下水|猪肺|羊肺|田鼠|"
    r"扁豆泥|豆糊|木豆糊|鹰嘴豆炖糊|肥膘|猪耳|鸡骨|羊骨|肉骨|鸡架骨|碎肉末|碎米"
)

# 经典肉槽中必须是真肉才允许从 pool_fn("meat") 借用
_MEAT_REAL_RE = re.compile(
    r"肉|猪|牛|羊|鸡|鸭|鹅|兔|鹿|排骨|五花|里脊|牛排|牛腩|羊排|火鸡|鸽|禽|狮子头|叉烧|白切"
)

_DB_CACHE = None


def _load_db():
    """惰性读取 data/food_composer.json (UTF-8)。"""
    global _DB_CACHE
    if _DB_CACHE is None:
        try:
            with open(DATA_PATH, encoding="utf-8") as fp:
                _DB_CACHE = json.load(fp) or {}
        except Exception:
            _DB_CACHE = {}
    return _DB_CACHE


def food_tier_of(sol):
    """食物专用生活水平档位 1..6 (SoL=9 落 T3 正常家常)。

    sol < 5  -> 1 (赤贫糊口)
    5..7.99  -> 2 (温饱初阶)
    8..11.99 -> 3 (正常家常)
    12..16.99 -> 4 (殷实小康)
    17..22.99 -> 5 (富足优渥)
    >= 23    -> 6 (豪门盛宴)
    """
    if not isinstance(sol, (int, float)) or isinstance(sol, bool):
        return 2
    if sol < 5:
        return 1
    if sol < 8:
        return 2
    if sol < 12:
        return 3
    if sol < 17:
        return 4
    if sol < 23:
        return 5
    return 6


def food_tier_weight(entry, tier):
    """食物专用档位贴合权重。

    - 支持传入词条 dict (读取 tier / tier_max) 或直接传入整型 entry_tier。
    - tier >= 3 时，entry_tier == 1 的赤贫菜权重归 0.0 (仅池空兜底)。
    - tier < entry_tier 或 tier > tier_max 时权重为 0.0。
    """
    if isinstance(entry, dict):
        et = entry.get("tier") or 1
        tmax = entry.get("tier_max")
    elif isinstance(entry, (int, float)) and not isinstance(entry, bool):
        et = int(entry)
        tmax = None
    else:
        et = 1
        tmax = None

    if tier < et:
        return 0.0
    if isinstance(tmax, (int, float)) and not isinstance(tmax, bool) and tier > tmax:
        return 0.0
    if tier >= 3 and et == 1:
        return 0.0

    gap = tier - et
    if gap <= 0:
        return 3.5
    if gap == 1:
        return 1.2
    if gap == 2:
        return 0.25
    return 0.0


def _diet_banned(text, ban, religion):
    """两层宗教忌口拦截: ban 标注 + 关键词硬闸。"""
    rel = religion or ""
    if not rel:
        return False
    if ban and rel in _RELIGION_BANS.get(ban, set()):
        return True
    raw = str(text or "")
    if not raw:
        return False
    for key, tokens in _DIET_FORBIDDEN_TOKENS.items():
        if rel not in _RELIGION_BANS.get(key, set()):
            continue
        if any(t in raw for t in tokens):
            return True
    return False


def _filter_diet_goods(goods, religion):
    """剔除被宗教禁止的篮内商品 (如伊斯兰教剔除 wine/liquor)。"""
    if not goods:
        return []
    rel = religion or ""
    if not rel:
        return list(goods)
    banned_keys = set()
    for ban_type, rels in _RELIGION_BANS.items():
        if rel in rels:
            banned_keys.update(_RELIGION_GOODS_BANS.get(ban_type, ()))
    if not banned_keys:
        return list(goods)
    return [g for g in goods if (g.get("key") or "") not in banned_keys]


def _era_tech_ok(entry, year, tech_set):
    """渐进时代/科技解锁判定。

    - 若条目同时缺 since_year/since 与 tech_any: 传统期，恒放行。
    - 若标注 since_year 或 tech_any: 满足 (year >= since_year) 或 (科技命中 tech_any) 即解锁。
    - 兼容经典池条目仅有 since 字段: 需 year >= since。
    """
    since_year = entry.get("since_year")
    tech_any = entry.get("tech_any")
    if since_year is not None or tech_any:
        by_year = (since_year is not None and year >= since_year)
        by_tech = bool(tech_any and tech_set and any(t in tech_set for t in tech_any))
        return by_year or by_tech
    since = entry.get("since")
    if since is not None and year < since:
        return False
    return True


def _season_ok(entry, season):
    seas = entry.get("season") or "*"
    if seas == "*" or not season or season == "*":
        return True
    return seas == season


def resolve_circle(heritage_key=None, culture_key=None, zone=None):
    """按 heritage_key -> culture_key -> zone 顺序路由到 9 大饮食文化圈。"""
    db = _load_db()
    rt = db.get("routing") or {}
    if heritage_key and heritage_key in (rt.get("heritage_to_circle") or {}):
        return rt["heritage_to_circle"][heritage_key]
    if culture_key and culture_key in (rt.get("culture_overrides") or {}):
        return rt["culture_overrides"][culture_key]
    if zone and zone in (rt.get("zone_to_circle") or {}):
        return rt["zone_to_circle"][zone]
    return "west_europe"


def _weighted_pick(rnd, items, weight_fn):
    """确定性按权抽 1 项；若全零权重则均匀兜底。"""
    if not items:
        return None
    ws = [max(0.0, float(weight_fn(it))) for it in items]
    total = sum(ws)
    if total <= 0.0:
        return rnd.choice(items)
    x = rnd.random() * total
    acc = 0.0
    for it, w in zip(items, ws):
        acc += w
        if x <= acc:
            return it
    return items[-1]


def _filter_items(entries, *, year, tier, season, religion, tech_set,
                  circle_key=None, avoid_poverty=True):
    """按时代/科技/季节/宗教/文化圈/档位过滤词条，返回带正权重或兜底列表。"""
    eligible = []
    for e in entries or []:
        if not isinstance(e, dict):
            continue
        name = e.get("n") or e.get("name") or e.get("d") or ""
        if not name:
            continue
        circles = e.get("circles")
        if circles and circle_key and circle_key not in circles:
            continue
        if not _era_tech_ok(e, year, tech_set):
            continue
        if not _season_ok(e, season):
            continue
        if _diet_banned(name, e.get("ban"), religion):
            continue
        et = e.get("tier") or 1
        if tier < et:
            continue
        eligible.append(e)

    if not eligible:
        return []

    # 优先取档位权重大于 0 且非赤贫词的条目
    strict = []
    for e in eligible:
        name = e.get("n") or e.get("name") or e.get("d") or ""
        if food_tier_weight(e, tier) <= 0.0:
            continue
        if avoid_poverty and tier >= 3 and _POVERTY_OR_OFFAL_RE.search(name):
            continue
        strict.append(e)
    if strict:
        return strict

    # 次级兜底: 放宽 tier_max，但仍挡赤贫词 (仅当仍非空)
    non_pov = [
        e for e in eligible
        if not (avoid_poverty and tier >= 3 and _POVERTY_OR_OFFAL_RE.search(e.get("n") or e.get("name") or e.get("d") or ""))
    ]
    return non_pov or eligible


def _item_weight(e, tier, modern_boost=False):
    base_w = e.get("w")
    base_w = float(base_w) if isinstance(base_w, (int, float)) and base_w > 0 else 1.0
    tw = food_tier_weight(e, tier)
    if tw <= 0.0:
        tw = 0.2
    if modern_boost and (e.get("since_year") is not None or e.get("tech_any")):
        base_w *= 1.35
    return base_w * tw


def _no_conflict(main_e, side_e, used_bases, target_kind, allow_meat_side=False):
    """检查主料与辅料是否存在同类重复、字面包含或不合理肉肉互配。"""
    mb = main_e.get("b") or main_e.get("n")
    sb = side_e.get("b") or side_e.get("n")
    mn = main_e.get("n") or ""
    sn = side_e.get("n") or ""
    if not mn or not sn:
        return False
    if sb == mb:
        return False
    if sb in used_bases:
        return False
    if mn in sn or sn in mn:
        return False
    if target_kind in ("meat", "fish") and side_e.get("is_meat") and not allow_meat_side:
        return False
    return True


def _method_name_clean(method_name, main_n, side_n=""):
    """防止做法动词与食材名出现重叠字 (如 炭烤+烤鸭 / 清蒸+蒸鱼)。"""
    if not method_name:
        return True
    last_ch = method_name[-1]
    if main_n.startswith(last_ch) or method_name in main_n:
        return False
    if side_n and (method_name in side_n or side_n.startswith(last_ch)):
        return False
    return True


def _render_composed_dish(rnd, method, main_e, side_e, target_kind):
    """按做法支持的句式将 (method, main, side) 拼装为自然中文菜名。"""
    m_name = method["name"]
    m_short = method.get("short") or ""
    main_n = main_e["n"]
    if side_e is None:
        return f"{m_name}{main_n}"

    side_n = side_e["n"]
    raw_pats = list(method.get("patterns") or ["m_main_zuo_side"])
    usable = []
    for pat in raw_pats:
        if pat == "side_short_main":
            if side_e.get("pre_ok", True) and m_short and len(side_n) <= 3:
                usable.append((pat, 3.0))
        elif pat == "main_short_side":
            if m_short and target_kind in ("meat", "fish") and len(main_n) <= 4:
                # 若辅料是罐头类 (pre_ok=False)，<主料><单字做法><罐头> 如「里脊炒青豆罐头」尤为地道
                w = 4.0 if not side_e.get("pre_ok", True) else 2.2
                usable.append((pat, w))
        elif pat == "m_main_zuo_side":
            usable.append((pat, 3.5))
        elif pat == "m_main_pei_side":
            usable.append((pat, 2.5))

    if not usable:
        return f"{m_name}{main_n}佐{side_n}"

    pat = _weighted_pick(rnd, usable, lambda x: x[1])[0]
    if pat == "side_short_main":
        return f"{side_n}{m_short}{main_n}"
    if pat == "main_short_side":
        return f"{main_n}{m_short}{side_n}"
    if pat == "m_main_pei_side":
        return f"{m_name}{main_n}配{side_n}"
    return f"{m_name}{main_n}佐{side_n}"


def _filter_methods(entries, *, year, tier, religion, tech_set):
    """过滤烹饪做法: 做法不因高档位跨档归零 (富户同样吃红烧/清蒸/香煎)。"""
    out = []
    for e in entries or []:
        if not isinstance(e, dict) or not e.get("name"):
            continue
        if not _era_tech_ok(e, year, tech_set):
            continue
        if _diet_banned(e["name"], e.get("ban"), religion):
            continue
        et = e.get("tier") or 1
        tmax = e.get("tier_max")
        if tier < et:
            continue
        if isinstance(tmax, (int, float)) and not isinstance(tmax, bool) and tier > tmax:
            continue
        out.append(e)
    return out


def _method_weight(md, tier):
    base_w = md.get("w")
    base_w = float(base_w) if isinstance(base_w, (int, float)) and base_w > 0 else 1.0
    et = md.get("tier") or 1
    # 略微偏好高档做法，但绝不把红烧/清蒸/香煎归零
    bonus = 1.25 if et == tier else 1.0
    return base_w * bonus


def _compose_dish(rnd, target_kind, main_pool, side_pool, method_pool,
                  tier, used_bases, religion, *, modern_boost=False,
                  allow_meat_side=False, used_methods=None):
    """从主料 × 做法 × 辅料自由组合成一道自然菜名。

    返回 (dish_name, main_entry, side_entry) 或 None。
    """
    cand_mains = [e for e in main_pool if (e.get("b") or e.get("n")) not in used_bases] or list(main_pool)
    if not cand_mains:
        return None

    # 优先挑选在当前做法库中有匹配做法的主料
    valid_mains = []
    for me in cand_mains:
        m_styles = set(me.get("styles") or ())
        if any(target_kind in (md.get("targets") or ()) and md.get("style") in m_styles
               for md in method_pool):
            valid_mains.append(me)
    cand_mains = valid_mains or cand_mains

    main_e = _weighted_pick(rnd, cand_mains, lambda e: _item_weight(e, tier, modern_boost))
    if not main_e:
        return None

    main_styles = set(main_e.get("styles") or ())
    m_cands = [
        md for md in method_pool
        if target_kind in (md.get("targets") or ())
        and (not main_styles or md.get("style") in main_styles)
        and _method_name_clean(md["name"], main_e["n"])
    ]
    if not m_cands:
        m_cands = [
            md for md in method_pool
            if target_kind in (md.get("targets") or ())
            and _method_name_clean(md["name"], main_e["n"])
        ]
    if not m_cands:
        return None

    # 同餐多道菜时尽量避开重复做法名 (如两道菜全用葱烧)
    if used_methods:
        fresh_m = [md for md in m_cands if md["name"] not in used_methods]
        if fresh_m:
            m_cands = fresh_m

    # 若提供了辅料池，优先选择存在兼容辅料的做法，确保食材联动落桌
    if side_pool:
        m_with_side = [
            md for md in m_cands
            if any(
                md.get("style") in (se.get("styles") or ())
                and _no_conflict(main_e, se, used_bases, target_kind, allow_meat_side)
                and _method_name_clean(md["name"], main_e["n"], se["n"])
                for se in side_pool
            )
        ]
        if m_with_side:
            m_cands = m_with_side

    method = _weighted_pick(rnd, m_cands, lambda md: _method_weight(md, tier))
    if not method:
        return None

    side_e = None
    if side_pool:
        s_cands = [
            se for se in side_pool
            if method.get("style") in (se.get("styles") or ())
            and _no_conflict(main_e, se, used_bases, target_kind, allow_meat_side)
            and _method_name_clean(method["name"], main_e["n"], se["n"])
        ]
        if not s_cands:
            # 次级放宽: 只要无冲突即可用「佐/配」形式衔接
            s_cands = [
                se for se in side_pool
                if _no_conflict(main_e, se, used_bases, target_kind, allow_meat_side)
                and _method_name_clean(method["name"], main_e["n"], se["n"])
            ]
        if s_cands:
            side_e = _weighted_pick(rnd, s_cands, lambda se: _item_weight(se, tier, modern_boost))

    dish = _render_composed_dish(rnd, method, main_e, side_e, target_kind)
    if _diet_banned(dish, None, religion):
        return None

    if main_e.get("b"):
        used_bases.add(main_e["b"])
    if side_e and side_e.get("b"):
        used_bases.add(side_e["b"])
    if used_methods is not None:
        used_methods.add(method["name"])
    return dish, main_e, side_e


def _pick_classic(rnd, pool_fn, slot, *, year, tier, religion, tech_set,
                  used_bases, require_real_meat=False):
    """从外部 pool_fn (遗产/生态经典池) 过滤并按 food_tier_weight 抽取一道经典菜。"""
    if not callable(pool_fn):
        return None
    try:
        raw_pool = pool_fn(slot) or []
    except Exception:
        return None

    cands = []
    for e in raw_pool:
        if not isinstance(e, dict):
            continue
        d = str(e.get("d") or "").strip()
        if not d:
            continue
        if e.get("b") and e["b"] in used_bases:
            continue
        if _diet_banned(d, e.get("ban"), religion):
            continue
        if not _era_tech_ok(e, year, tech_set):
            continue
        tw = food_tier_weight(e, tier)
        if tw <= 0.0:
            continue
        if tier >= 3 and _POVERTY_OR_OFFAL_RE.search(d):
            continue
        if require_real_meat and not _MEAT_REAL_RE.search(d):
            continue
        cands.append(e)

    if not cands:
        return None
    picked = _weighted_pick(rnd, cands, lambda e: _item_weight(e, tier))
    if picked and picked.get("b"):
        used_bases.add(picked["b"])
    return picked


def _build_groceries_pools(db, circle, *, year, tier, season, religion, tech_set, circle_key):
    """合并本文化圈传统加工料 + 已解锁的近代工业加工料 (罐头/巧克力/炼乳等)。"""
    mod = db.get("modern_groceries") or {}
    cook_raw = list(circle.get("groceries_cook") or []) + list(mod.get("cook") or [])
    treat_raw = list(circle.get("groceries_treat") or []) + list(mod.get("treat") or [])

    cook = _filter_items(
        cook_raw, year=year, tier=tier, season=season,
        religion=religion, tech_set=tech_set, circle_key=circle_key,
    )
    treat = _filter_items(
        treat_raw, year=year, tier=tier, season=season,
        religion=religion, tech_set=tech_set, circle_key=circle_key,
    )
    return cook, treat


def _pick_unique_phrase(rnd, options, used_prefixes):
    """挑选句式，尽量避免与前文重复相同引导词。"""
    fresh = [p for p in options if p[:2] not in used_prefixes]
    chosen = rnd.choice(fresh or options)
    used_prefixes.add(chosen[:2])
    return chosen


def compose_food_line(
    goods,
    *,
    year=1836,
    sol=None,
    religion=None,
    culture_key=None,
    heritage_key=None,
    zone=None,
    season="*",
    tech_keys=None,
    signals=None,
    self_layer=True,
    rnd=None,
    pool_fn=None,
):
    """根据购物篮动态组合完整的一餐描述行 ("- 饭食：……。")。

    参数:
      goods: [{key, name, weight}, ...] (与快照 consumption_goods 同构)
      year: 报告年份 (int)
      sol: 生活水平 (float/int)
      religion: 宗教键 (如 "sunni", "hindu", "catholic", "confucian")
      culture_key: 文化键 (如 "han", "zhuang", "manchu", "turkish")
      heritage_key: 遗产键 (如 "heritage_han", "heritage_tai")
      zone: 地理饮食圈键 (如 "east_asia_rice", "rumelia_anatolia")
      season: 季节 ("spring"|"summer"|"autumn"|"winter"|"*")
      tech_keys: 已研发科技集合 (set/list/None)
      signals: 州级信号集合 (保留扩展接口)
      self_layer: 是否允许自给层园蔬补位
      rnd: random.Random 实例 (确定性，缺省新建局部种子)
      pool_fn: 可选回调 pool_fn(slot) -> list[dict]，接入既有经典菜池

    返回:
      "- 饭食：……。" 字符串，或无饮食类消费时返回 None。
    """
    _ = signals  # 保留参数签名兼容后续州级扩展
    if not goods:
        return None
    filtered_goods = _filter_diet_goods(goods, religion)
    if not filtered_goods:
        return None

    present = sorted(
        (g for g in filtered_goods if (g.get("key") or "") in _FOOD_KEYS),
        key=lambda g: -(g.get("weight") or 0),
    )
    if not present:
        return None

    have = {g["key"] for g in present}
    weights = {g["key"]: float(g.get("weight") or 0.0) for g in present}
    year_val = int(year) if isinstance(year, (int, float)) and not isinstance(year, bool) else 1836
    tier = food_tier_of(sol)
    tech_set = set(tech_keys or ())
    if rnd is None:
        rnd = random.Random(f"{year_val}|composer|{culture_key}|{heritage_key}|{tier}")

    db = _load_db()
    circles = db.get("circles") or {}
    circle_key = resolve_circle(heritage_key, culture_key, zone)
    circle = circles.get(circle_key) or circles.get("west_europe")
    if not circle:
        return None

    food_techs = set(db.get("food_techs") or ())
    modern_unlocked = (year_val >= 1855) or bool(tech_set & food_techs)

    # 预先过滤本圈各食材与做法池
    grains = _filter_items(
        circle.get("grains"), year=year_val, tier=tier, season=season,
        religion=religion, tech_set=tech_set,
    )
    meats = _filter_items(
        circle.get("meats"), year=year_val, tier=tier, season=season,
        religion=religion, tech_set=tech_set,
    )
    fishes = _filter_items(
        circle.get("fishes"), year=year_val, tier=tier, season=season,
        religion=religion, tech_set=tech_set,
    )
    vegs = _filter_items(
        circle.get("veg"), year=year_val, tier=tier, season=season,
        religion=religion, tech_set=tech_set,
    )
    fruits = _filter_items(
        circle.get("fruits"), year=year_val, tier=tier, season=season,
        religion=religion, tech_set=tech_set,
    )
    methods = _filter_methods(
        circle.get("methods"), year=year_val, tier=tier,
        religion=religion, tech_set=tech_set,
    )
    groc_cook, groc_treat = _build_groceries_pools(
        db, circle, year=year_val, tier=tier, season=season,
        religion=religion, tech_set=tech_set, circle_key=circle_key,
    )
    teas = _filter_items(
        circle.get("teas"), year=year_val, tier=tier, season=season,
        religion=religion, tech_set=tech_set,
    )
    alc_drinks = _filter_items(
        circle.get("drinks_alcohol"), year=year_val, tier=tier, season=season,
        religion=religion, tech_set=tech_set,
    )
    sweet_accents = _filter_items(
        circle.get("sweet_accents"), year=year_val, tier=tier, season=season,
        religion=religion, tech_set=tech_set,
    )

    used_bases = set()
    used_methods = set()
    used_prefixes = set()
    segs = []

    has_grain = "grain" in have
    has_meat = "meat" in have
    has_fish = "fish" in have
    has_groc = "groceries" in have
    has_fruit = "fruit" in have
    has_sugar = "sugar" in have
    has_tea = "tea" in have
    has_coffee = "coffee" in have
    has_wine = "wine" in have
    has_liquor = "liquor" in have

    groceries_used = False
    veg_used = False
    composed_count = 0

    # ---- 1. 主食 (有 grain 或 groceries 必出主食) ----
    if has_grain or has_groc:
        staple_d = None
        if pool_fn and rnd.random() < 0.35:
            ce = _pick_classic(
                rnd, pool_fn, "grain", year=year_val, tier=tier,
                religion=religion, tech_set=tech_set, used_bases=used_bases,
            )
            if ce:
                staple_d = ce["d"]
        if not staple_d and grains:
            ge = _weighted_pick(rnd, grains, lambda e: _item_weight(e, tier))
            if ge:
                staple_d = ge["n"]
                if ge.get("b"):
                    used_bases.add(ge["b"])
        if staple_d:
            if tier <= 1:
                segs.append(_pick_unique_phrase(rnd, [f"主食为{staple_d}", f"{staple_d}作主食"], used_prefixes))
            else:
                segs.append(_pick_unique_phrase(
                    rnd,
                    [f"主食为{staple_d}", f"以{staple_d}为主食", f"{staple_d}端上桌作主食"],
                    used_prefixes,
                ))

    # ---- 2. 主菜 (meat / fish / groceries 联动组菜) ----
    # 辅助函数: 构造一道肉菜或鱼菜，按需优先融入 groceries_cook 或 veg
    def _make_protein_dish(kind, prefer_groc, allow_classic):
        nonlocal groceries_used, veg_used, composed_count
        pool_items = meats if kind == "meat" else fishes
        # 约 30% 穿插既有遗产经典菜 (前提是不破坏 groceries 融入机会)
        if allow_classic and pool_fn and rnd.random() < 0.30:
            ce = _pick_classic(
                rnd, pool_fn, kind, year=year_val, tier=tier,
                religion=religion, tech_set=tech_set, used_bases=used_bases,
                require_real_meat=(kind == "meat"),
            )
            if ce:
                return ce["d"], False

        # 选择配料池: 有 groceries 且尚未入菜时，高优先级用 groceries_cook
        side_pool = None
        picked_from_groc = False
        if prefer_groc and groc_cook:
            side_pool = groc_cook
            picked_from_groc = True
        elif vegs:
            side_pool = vegs
        elif groc_cook and has_groc:
            side_pool = groc_cook
            picked_from_groc = True

        res = _compose_dish(
            rnd, kind, pool_items, side_pool, methods, tier, used_bases, religion,
            modern_boost=modern_unlocked, used_methods=used_methods,
        )
        if res:
            dish_name, _, side_e = res
            composed_count += 1
            if side_e is not None:
                if picked_from_groc:
                    groceries_used = True
                else:
                    veg_used = True
            return dish_name, True

        # 兜底: 回退经典池
        ce = _pick_classic(
            rnd, pool_fn, kind, year=year_val, tier=tier,
            religion=religion, tech_set=tech_set, used_bases=used_bases,
            require_real_meat=(kind == "meat"),
        )
        return (ce["d"], False) if ce else (None, False)

    freq_pre = ""
    if tier <= 2 and max(weights.get("meat", 0.0), weights.get("fish", 0.0)) < 0.25:
        freq_pre = "间或"

    if has_meat and has_fish:
        # 双荤并存: 绝不丢鱼!
        # 决定哪一道优先融入 groceries_cook (若有)
        groc_on_meat = has_groc and (rnd.random() < 0.55)
        groc_on_fish = has_groc and not groc_on_meat

        # 至多一道走经典池，确保整桌至少有一道自由组合联动菜
        meat_dish, meat_comp = _make_protein_dish("meat", groc_on_meat, allow_classic=not groc_on_meat)
        fish_dish, fish_comp = _make_protein_dish(
            "fish",
            groc_on_fish or (has_groc and not groceries_used),
            allow_classic=(meat_comp and not groc_on_fish),
        )
        if meat_dish and fish_dish:
            if tier >= 3:
                # T3+ 双主菜并出
                segs.append(_pick_unique_phrase(
                    rnd,
                    [f"主菜是{meat_dish}", f"{meat_dish}是这一餐的主菜"],
                    used_prefixes,
                ))
                segs.append(_pick_unique_phrase(
                    rnd,
                    [f"另备一道{fish_dish}", f"又添一道{fish_dish}同上桌"],
                    used_prefixes,
                ))
            else:
                # T1-T2 按权重定主次，另一道作副菜，同样绝不丢鱼
                if weights.get("fish", 0.0) > weights.get("meat", 0.0):
                    primary, secondary = fish_dish, meat_dish
                else:
                    primary, secondary = meat_dish, fish_dish
                if freq_pre:
                    segs.append(f"{freq_pre}以{primary}作主菜")
                else:
                    segs.append(_pick_unique_phrase(rnd, [f"主菜是{primary}", f"{primary}作主菜"], used_prefixes))
                segs.append(_pick_unique_phrase(rnd, [f"另配一道{secondary}", f"佐以{secondary}"], used_prefixes))
        elif meat_dish or fish_dish:
            only = meat_dish or fish_dish
            segs.append(f"主菜是{only}")

    elif has_meat:
        # 仅有肉: 有 groceries 时优先直接融入肉菜 (如 里脊炒青豆罐头 / 五花肉焖粉条)
        prefer_groc = has_groc and (rnd.random() < 0.78)
        meat_dish, _ = _make_protein_dish("meat", prefer_groc, allow_classic=(not has_groc))
        if meat_dish:
            if freq_pre:
                segs.append(f"{freq_pre}以{meat_dish}作主菜")
            else:
                segs.append(_pick_unique_phrase(
                    rnd,
                    [f"主菜是{meat_dish}", f"{meat_dish}是这一餐的主菜"],
                    used_prefixes,
                ))

    elif has_fish:
        # 仅有鱼: 有 groceries 时优先组成 豆腐焖鲫鱼 / 豆豉蒸鲈鱼 / 香煎鲑鱼佐青豆罐头
        prefer_groc = has_groc and (rnd.random() < 0.78)
        fish_dish, _ = _make_protein_dish("fish", prefer_groc, allow_classic=(not has_groc))
        if fish_dish:
            if freq_pre:
                segs.append(f"{freq_pre}以{fish_dish}作主菜")
            else:
                segs.append(_pick_unique_phrase(
                    rnd,
                    [f"主菜是{fish_dish}", f"{fish_dish}是这一餐的主菜"],
                    used_prefixes,
                ))

    elif has_groc:
        # 无肉无鱼但有加工食品: 用实体 groceries_cook (非纯调味品) 组合热菜
        solid_groc = [e for e in groc_cook if not e.get("condiment")] or groc_cook
        meat_groc = [e for e in solid_groc if e.get("is_meat")]
        non_meat_groc = [e for e in solid_groc if not e.get("is_meat")]
        if tier >= 3 and meat_groc and rnd.random() < 0.55:
            g_main_pool = meat_groc
            g_target = "meat"
        else:
            g_main_pool = non_meat_groc or solid_groc
            g_target = "veg"
        res = _compose_dish(
            rnd, g_target, g_main_pool, vegs, methods, tier, used_bases, religion,
            modern_boost=modern_unlocked, allow_meat_side=False, used_methods=used_methods,
        )
        if res:
            g_dish, _, side_e = res
            groceries_used = True
            composed_count += 1
            if side_e is not None:
                veg_used = True
            if tier >= 3:
                segs.append(_pick_unique_phrase(
                    rnd,
                    [f"主菜是{g_dish}", f"以{g_dish}作主菜"],
                    used_prefixes,
                ))
            else:
                segs.append(_pick_unique_phrase(
                    rnd,
                    [f"佐以{g_dish}", f"配以{g_dish}", f"热菜为{g_dish}"],
                    used_prefixes,
                ))

    # ---- 3. 加工食品落桌保证 + 加工点心/零食 (groceries_treat) ----
    if has_groc:
        if not groceries_used and groc_cook:
            # 尚未入主菜，则用实体 groceries_cook (非纯调味品) 单独配一道热副菜或佐餐菜
            solid_g = [e for e in groc_cook if not e.get("condiment")] or groc_cook
            non_meat_g = [e for e in solid_g if not e.get("is_meat")] or solid_g
            res = _compose_dish(
                rnd, "veg", non_meat_g, vegs, methods, tier, used_bases, religion,
                modern_boost=modern_unlocked, used_methods=used_methods,
            )
            if res:
                gd, _, se = res
                groceries_used = True
                composed_count += 1
                if se is not None:
                    veg_used = True
                segs.append(_pick_unique_phrase(
                    rnd, [f"配以{gd}", f"佐以{gd}", f"另配一道{gd}"], used_prefixes
                ))
            else:
                gc = _weighted_pick(rnd, non_meat_g, lambda e: _item_weight(e, tier, modern_unlocked))
                if gc:
                    groceries_used = True
                    if gc.get("b"):
                        used_bases.add(gc["b"])
                    segs.append(_pick_unique_phrase(
                        rnd, [f"配以{gc['n']}", f"佐以{gc['n']}"], used_prefixes
                    ))

        # 加工点心 (巧克力/炼乳点心/酥脆饼干/酥饼/桂花糕): 绝不混入鱼肉锅，独立佐餐!
        treat_prob = 0.0
        if tier >= 2 and groc_treat:
            if weights.get("groceries", 0.0) >= 0.4 or tier >= 3:
                treat_prob = 0.72 if has_sugar else 0.62
            elif not groceries_used:
                treat_prob = 1.0
        if treat_prob > 0.0 and rnd.random() < treat_prob:
            t_cands = [e for e in groc_treat if (e.get("b") or e.get("n")) not in used_bases] or groc_treat
            te = _weighted_pick(rnd, t_cands, lambda e: _item_weight(e, tier, modern_unlocked))
            if te:
                groceries_used = True
                if te.get("b"):
                    used_bases.add(te["b"])
                phrases = list(te.get("phrases") or [f"配以{te['n']}", f"餐旁备着{te['n']}"])
                segs.append(_pick_unique_phrase(rnd, phrases, used_prefixes))

    # ---- 4. 自给层园蔬补位 (当篮内无肉鱼且无 groceries 菜，或经典菜后尚未有蔬菜时) ----
    if self_layer and not veg_used and not (has_meat and has_fish):
        need_veg = (not has_meat and not has_fish and not has_groc) or (composed_count == 0)
        if need_veg:
            v_dish = None
            if pool_fn and rnd.random() < 0.45:
                ve = _pick_classic(
                    rnd, pool_fn, "veg", year=year_val, tier=tier,
                    religion=religion, tech_set=tech_set, used_bases=used_bases,
                )
                if ve:
                    v_dish = ve["d"]
            if not v_dish and vegs:
                v_cands = [e for e in vegs if (e.get("b") or e.get("n")) not in used_bases] or vegs
                ve = _weighted_pick(rnd, v_cands, lambda e: _item_weight(e, tier))
                if ve:
                    if ve.get("b"):
                        used_bases.add(ve["b"])
                    v_dish = f"清炒{ve['n']}" if circle_key in ("sinic", "southeast_asia") else f"烩{ve['n']}"
            if v_dish:
                veg_used = True
                segs.append(_pick_unique_phrase(
                    rnd,
                    [f"佐以自家园中的{v_dish}", f"配以时令{v_dish}", f"就着{v_dish}下饭"],
                    used_prefixes,
                ))

    # ---- 5. 酒精饮品槽 (与茶/咖啡解耦，独立成槽!) ----
    if has_wine or has_liquor:
        want_type = "wine" if (has_wine and (not has_liquor or weights.get("wine", 0.0) >= weights.get("liquor", 0.0))) else "liquor"
        alc_name = None
        if pool_fn and rnd.random() < 0.40:
            ce = _pick_classic(
                rnd, pool_fn, "drink_fest", year=year_val, tier=tier,
                religion=religion, tech_set=tech_set, used_bases=used_bases,
            )
            if ce and ce.get("ban") == "alcohol":
                alc_name = ce["d"]
        if not alc_name and alc_drinks:
            typed = [e for e in alc_drinks if e.get("good_type") == want_type] or alc_drinks
            ae = _weighted_pick(rnd, typed, lambda e: _item_weight(e, tier))
            if ae:
                alc_name = ae["n"]
                if ae.get("b"):
                    used_bases.add(ae["b"])
        if alc_name and not _diet_banned(alc_name, "alcohol", religion):
            segs.append(_pick_unique_phrase(
                rnd,
                [f"席间佐以{alc_name}", f"佐以{alc_name}", f"小酌{alc_name}"],
                used_prefixes,
            ))

    # ---- 6. 水果槽 (有 fruit 100% 独立出水果，绝不被 groceries/veg 截胡!) ----
    fruit_emitted = False
    sweet_shown = False
    if has_fruit:
        fruit_name = None
        # T5+ 或含 sugar 时优先考虑糖渍/冰糖果盘，同时保留清晰水果名
        sweet_fruits = [e for e in fruits if e.get("sweet")]
        if (tier >= 5 or (has_sugar and tier >= 4)) and sweet_fruits and rnd.random() < 0.50:
            fe = _weighted_pick(rnd, sweet_fruits, lambda e: _item_weight(e, tier))
            if fe:
                fruit_name = fe["n"]
                sweet_shown = True
                if fe.get("b"):
                    used_bases.add(fe["b"])
        if not fruit_name and pool_fn and rnd.random() < 0.30:
            ce = _pick_classic(
                rnd, pool_fn, "fruit", year=year_val, tier=tier,
                religion=religion, tech_set=tech_set, used_bases=used_bases,
            )
            if ce:
                fruit_name = ce["d"]
        if not fruit_name and fruits:
            f_cands = [e for e in fruits if (e.get("b") or e.get("n")) not in used_bases] or fruits
            fe = _weighted_pick(rnd, f_cands, lambda e: _item_weight(e, tier))
            if fe:
                fruit_name = fe["n"]
                if fe.get("b"):
                    used_bases.add(fe["b"])
        if fruit_name:
            fruit_emitted = True
            segs.append(_pick_unique_phrase(
                rnd,
                [f"饭后吃{fruit_name}", f"饭后尝些{fruit_name}", f"餐后备有一盘{fruit_name}"],
                used_prefixes,
            ))

    # ---- 7. 茶/咖啡槽 (与酒类不互斥，同篮双显!) ----
    if has_tea or has_coffee:
        pick_coffee = has_coffee and (
            not has_tea or weights.get("coffee", 0.0) > weights.get("tea", 0.0)
        )
        if pick_coffee:
            if has_sugar and tier >= 3:
                drink_label = rnd.choice(["加糖热咖啡", "奶糖咖啡", "香甜热咖啡"])
                sweet_shown = True
            elif circle_key == "mena_steppe":
                drink_label = "浓煮土耳其咖啡"
            else:
                drink_label = rnd.choice(["热咖啡", "现煮黑咖啡"])
            segs.append(_pick_unique_phrase(
                rnd,
                [f"以{drink_label}润口", f"饭后饮一杯{drink_label}", f"末了来一杯{drink_label}"],
                used_prefixes,
            ))
        else:
            tea_name = None
            if pool_fn and rnd.random() < 0.40:
                ce = _pick_classic(
                    rnd, pool_fn, "tea", year=year_val, tier=tier,
                    religion=religion, tech_set=tech_set, used_bases=used_bases,
                )
                if ce:
                    tea_name = ce["d"]
            if not tea_name and teas:
                te = _weighted_pick(rnd, teas, lambda e: _item_weight(e, tier))
                if te:
                    tea_name = te["n"]
            if tea_name:
                if has_sugar and tier >= 3 and not sweet_shown and circle_key in ("west_europe", "east_europe", "mena_steppe", "americas"):
                    tea_name = f"加糖{tea_name}" if "甜" not in tea_name and "糖" not in tea_name else tea_name
                    sweet_shown = True
                segs.append(_pick_unique_phrase(
                    rnd,
                    [f"以{tea_name}润口", f"饭后饮{tea_name}", f"啜一盏{tea_name}"],
                    used_prefixes,
                ))

    # ---- 8. 糖类甜点补强 (含 sugar 且 T3+ 且前面尚未体现甜味) ----
    if has_sugar and tier >= 3 and not sweet_shown and sweet_accents:
        se = _weighted_pick(rnd, sweet_accents, lambda e: _item_weight(e, tier))
        if se and not _diet_banned(se["n"], se.get("ban"), religion):
            if fruit_emitted:
                segs.append(_pick_unique_phrase(
                    rnd, [f"末了奉上{se['n']}", f"另备一碗{se['n']}收尾"], used_prefixes
                ))
            else:
                segs.append(_pick_unique_phrase(
                    rnd, [f"饭后以{se['n']}收尾", f"末了佐以{se['n']}"], used_prefixes
                ))

    if not segs:
        return None
    line = "- 饭食：" + "，".join(segs) + "。"
    # 最终宗教违禁总闸 (防御性安全网)
    if _diet_banned(line, None, religion):
        return None
    return line
