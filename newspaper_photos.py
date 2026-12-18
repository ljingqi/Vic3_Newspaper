# -*- coding: utf-8 -*-
"""报纸历史黑白配图引擎 (newspaper_photos.py)
=============================================
在 htmlview.py 渲染期确定性为每期报纸挑选 2 张公有领域历史黑白照片，
通过五维标签（文化圈/地域/heritage、时代与科技防穿越门禁、主题、板块、
正文关键词）及跨期滑动窗口防连撞机制自动匹配，零 LLM 成本、存量立生效。
"""

import hashlib
import html as _html
import json
import os
import re

import style

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_CATALOG_PATH = os.path.join(SCRIPT_DIR, "data", "photo_catalog.json")
DEFAULT_PHOTOS_DIR = os.path.join(SCRIPT_DIR, "assets", "photos")
CULTURE_TRAITS_PATH = os.path.join(SCRIPT_DIR, "data", "culture_traits.json")

_CATALOG_CACHE = {"path": None, "mtime": None, "photos": []}
_TRAITS_CACHE = None
_TITLE_TO_KEY = None

# 排除自带独立装饰框的板块（信笺框 / 双线广告框）
_EXCLUDED_PHOTO_SECTIONS = frozenset({"letters", "ads"})

# 上半版 / 下半版双槽位候选板块
_UPPER_SECTIONS = ("headline", "war", "epidemic", "diplo", "econ", "politics")
_LOWER_SECTIONS = ("society", "family", "peer", "unemployed", "epidemic", "politics", "econ", "stock", "comment")

# 常见国家 TAG → heritage/region 兜底映射（当 raw 中无 culture_key 时补位）
_TAG_HERITAGE_HINTS = {
    "JAP": (["heritage_japanese"], ["japan", "east_asia"]),
    "SHG": (["heritage_japanese"], ["japan", "east_asia"]),
    "CHI": (["heritage_han"], ["china", "east_asia"]),
    "QNG": (["heritage_han", "heritage_manchu"], ["china", "east_asia"]),
    "KOR": (["heritage_korean"], ["korea", "east_asia"]),
    "DAI": (["heritage_vietnamese"], ["southeast_asia", "east_asia"]),
    "GBR": (["heritage_british"], ["western_europe", "britain"]),
    "FRA": (["heritage_gallic"], ["western_europe", "france"]),
    "PRU": (["heritage_germanic"], ["western_europe", "germany"]),
    "GER": (["heritage_germanic"], ["western_europe", "germany"]),
    "NGF": (["heritage_germanic"], ["western_europe", "germany"]),
    "AUS": (["heritage_germanic"], ["western_europe", "central_europe"]),
    "USA": (["heritage_north_american_settler"], ["north_america"]),
    "RUS": (["heritage_east_slavic"], ["eastern_europe", "russia"]),
    "SPA": (["heritage_iberian"], ["western_europe"]),
    "ITA": (["heritage_italic"], ["western_europe"]),
    "PAP": (["heritage_italic"], ["western_europe"]),
    "SIC": (["heritage_italic"], ["western_europe"]),
    "BEL": (["heritage_gallic", "heritage_netherlandish"], ["western_europe"]),
    "NET": (["heritage_netherlandish"], ["western_europe"]),
    "TUR": (["heritage_anatolian"], ["middle_east", "ottoman"]),
    "EGY": (["heritage_arab"], ["middle_east", "north_africa"]),
    "PER": (["heritage_iranian"], ["middle_east"]),
    "BIC": (["heritage_gangetic"], ["south_asia", "india"]),
    "EIC": (["heritage_gangetic"], ["south_asia", "india"]),
    "HND": (["heritage_gangetic"], ["south_asia", "india"]),
    "BRZ": (["heritage_latin_american_settler"], ["latin_america"]),
    "MEX": (["heritage_latin_american_settler"], ["latin_america"]),
    "ARG": (["heritage_latin_american_settler"], ["latin_america"]),
    "UCA": (["heritage_latin_american_settler"], ["latin_america"]),
    "HAI": (["heritage_african_diaspora"], ["latin_america", "caribbean"]),
    "MAD": (["heritage_east_african"], ["africa"]),
    "ETH": (["heritage_abyssinian"], ["africa"]),
    "SIA": (["heritage_tai"], ["southeast_asia"]),
}

_HERITAGE_TO_REGIONS = {
    "heritage_japanese": ["japan", "east_asia"],
    "heritage_han": ["china", "east_asia"],
    "heritage_manchu": ["china", "east_asia"],
    "heritage_korean": ["korea", "east_asia"],
    "heritage_vietnamese": ["southeast_asia", "east_asia"],
    "heritage_british": ["western_europe", "britain"],
    "heritage_gallic": ["western_europe", "france"],
    "heritage_germanic": ["western_europe", "germany"],
    "heritage_italic": ["western_europe"],
    "heritage_iberian": ["western_europe"],
    "heritage_netherlandish": ["western_europe"],
    "heritage_nordic": ["western_europe"],
    "heritage_east_slavic": ["eastern_europe", "russia"],
    "heritage_west_slavic": ["eastern_europe"],
    "heritage_north_american_settler": ["north_america"],
    "heritage_latin_american_settler": ["latin_america"],
    "heritage_anatolian": ["middle_east", "ottoman"],
    "heritage_arab": ["middle_east", "north_africa"],
    "heritage_iranian": ["middle_east"],
    "heritage_berber": ["north_africa", "middle_east"],
    "heritage_gangetic": ["south_asia", "india"],
    "heritage_deccani": ["south_asia", "india"],
    "heritage_indusine": ["south_asia", "india"],
    "heritage_gujarati": ["south_asia", "india"],
    "heritage_rajasthani": ["south_asia", "india"],
    "heritage_abyssinian": ["africa"],
    "heritage_east_african": ["africa"],
    "heritage_somali": ["africa"],
    "heritage_african_diaspora": ["latin_america", "caribbean"],
}


def _load_culture_traits():
    global _TRAITS_CACHE
    if _TRAITS_CACHE is not None:
        return _TRAITS_CACHE
    try:
        with open(CULTURE_TRAITS_PATH, encoding="utf-8") as f:
            _TRAITS_CACHE = (json.load(f) or {}).get("cultures") or {}
    except (OSError, json.JSONDecodeError):
        _TRAITS_CACHE = {}
    return _TRAITS_CACHE


def _build_title_map():
    global _TITLE_TO_KEY
    if _TITLE_TO_KEY is not None:
        return _TITLE_TO_KEY
    mapping = {}
    for spec in (getattr(style, "MODERNITY_TIERS", None) or {}).values():
        for k, v in (spec.get("section_titles") or {}).items():
            if v:
                mapping[v.strip()] = k
    for sp_dict in (getattr(style, "SPHERE_TIERS", None) or {}).values():
        if isinstance(sp_dict, dict):
            for spec in sp_dict.values():
                if isinstance(spec, dict):
                    for k, v in (spec.get("section_titles") or {}).items():
                        if v:
                            mapping[v.strip()] = k
    _TITLE_TO_KEY = mapping
    return _TITLE_TO_KEY


def resolve_section_key(heading_text):
    """把报纸 <h2> 标题还原为标准板块键（headline/war/diplo/econ/...）。"""
    t = re.sub(r"<[^>]+>", "", heading_text or "").strip()
    if not t or re.fullmatch(r"[一二三四五六七八九十\d]+", t):
        return ""
    tmap = _build_title_map()
    if t in tmap:
        return tmap[t]
    # 模糊兜底，覆盖自定义或新档位标题
    if re.search(r"来信|来函|投书", t):
        return "letters"
    if re.search(r"广告|启事|启示|告白", t):
        return "ads"
    if re.search(r"疫情|疫病|瘟疫", t):
        return "epidemic"
    if re.search(r"战争|战事|军事|军务|兵事", t):
        return "war"
    if re.search(r"股市|市况|行情|市价", t):
        return "stock"
    if re.search(r"失业|就业|流民", t):
        return "unemployed"
    if re.search(r"富户|富室|先富|资本观察", t):
        return "peer"
    if re.search(r"访谈|民生|凡人列传|人民生活", t):
        return "family"
    if re.search(r"外交|邦交|国际|世界大势|万国", t):
        return "diplo"
    if re.search(r"经济|度支|财税", t):
        return "econ"
    if re.search(r"政论|政界|时政|朝政", t):
        return "politics"
    if re.search(r"社会|思潮|风俗|教化|民族宗教", t):
        return "society"
    if re.search(r"评论|社论|评说|时评", t):
        return "comment"
    if re.search(r"头版|焦点|要闻", t):
        return "headline"
    return ""


def load_catalog(catalog_path=None, photos_dir=None, force_reload=False):
    """加载 data/photo_catalog.json 并过滤出磁盘上真实存在的照片条目。"""
    cpath = catalog_path or DEFAULT_CATALOG_PATH
    pdir = photos_dir or DEFAULT_PHOTOS_DIR
    if not os.path.isfile(cpath):
        return []
    try:
        mtime = os.path.getmtime(cpath)
    except OSError:
        return []
    if (not force_reload and catalog_path is None and photos_dir is None
            and _CATALOG_CACHE["path"] == cpath and _CATALOG_CACHE["mtime"] == mtime):
        return _CATALOG_CACHE["photos"]
    try:
        with open(cpath, encoding="utf-8") as f:
            data = json.load(f) or {}
    except (OSError, json.JSONDecodeError):
        return []
    raw_list = data.get("photos") if isinstance(data, dict) else (data if isinstance(data, list) else [])
    valid = []
    for item in (raw_list or []):
        if not isinstance(item, dict):
            continue
        fn = (item.get("file") or "").strip()
        if not fn or not os.path.isfile(os.path.join(pdir, fn)):
            continue
        valid.append(item)
    if catalog_path is None and photos_dir is None:
        _CATALOG_CACHE.update({"path": cpath, "mtime": mtime, "photos": valid})
    return valid


def _parse_pct(v):
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        m = re.search(r"-?\d+(?:\.\d+)?", v)
        if m:
            try:
                return float(m.group(0))
            except ValueError:
                return 0.0
    return 0.0


def extract_issue_context(raw, folder="", year=0):
    """从 raw_<年>.json 提取文化圈、heritage、地域、已研发科技与当期结构信号。"""
    raw = raw if isinstance(raw, dict) else {}
    y = int(raw.get("year") or year or 1860)
    try:
        sphere = style.style_sphere_from_data(raw) if raw else style.SPHERE_OTHER
    except Exception:
        sphere = style.SPHERE_OTHER

    traits = _load_culture_traits()
    heritages = []
    regions = []

    def _add_h(h):
        if h and h not in heritages:
            heritages.append(h)
        for r in _HERITAGE_TO_REGIONS.get(h, ()):
            if r not in regions:
                regions.append(r)

    # 1) 从 family_interview / top_sol_peer / ruler_culture 取精确 culture_key
    for ck in (
        (raw.get("family_interview") or {}).get("culture_key"),
        (raw.get("top_sol_peer") or {}).get("culture_key"),
        raw.get("ruler_culture"),
    ):
        if ck and ck in traits:
            _add_h(traits[ck].get("heritage"))

    # 2) 按 tag 兜底补充主文化 heritage 与区域
    tag = (raw.get("tag") or raw.get("player_tag") or "").upper()
    if tag in _TAG_HERITAGE_HINTS:
        th, tr = _TAG_HERITAGE_HINTS[tag]
        for h in th:
            _add_h(h)
        for r in tr:
            if r not in regions:
                regions.append(r)

    # 3) 按国家中文名/文件夹名补充日本/中国等常见识别
    pname = str(raw.get("player") or folder or "")
    if any(k in pname for k in ("德川", "日本", "萨长", "幕府")):
        _add_h("heritage_japanese")
    elif any(k in pname for k in ("大清", "中华", "太平", "明")):
        _add_h("heritage_han")

    tech_keys = set(raw.get("tech_keys") or [])
    signals = set()

    # 当期实况主题信号
    wars = raw.get("wars") or raw.get("last_year_wars") or []
    if any(isinstance(w, dict) and w.get("player_involved", True) for w in wars) or wars:
        signals.add("war_land")
        signals.add("war_navy")
    epi = raw.get("epidemic") or {}
    if isinstance(epi, dict) and (epi.get("active") or epi.get("outbreaks")):
        signals.add("epidemic")
    if raw.get("election") or raw.get("laws_enacted") or raw.get("laws_in_progress"):
        signals.add("politics")
    if _parse_pct(raw.get("radicals_pct")) >= 5 or raw.get("political_movements"):
        signals.add("protest")
    if raw.get("trade"):
        signals.add("trade")
        signals.add("maritime")
    if raw.get("stock_market"):
        signals.add("finance")
    if "railways" in tech_keys:
        signals.add("rail")
    if tech_keys & {"atmospheric_engine", "mechanical_tools", "bessemer_process", "mechanized_workshops"}:
        signals.add("industry")
    if _parse_pct(raw.get("literacy")) >= 40:
        signals.add("education")
    if raw.get("subjects") or any("属" in str((s or {}).get("name") or "") for s in (raw.get("states") or []) if isinstance(s, dict)):
        signals.add("colonial")

    return {
        "year": y,
        "sphere": sphere,
        "heritages": set(heritages),
        "regions": set(regions),
        "tech_keys": tech_keys,
        "has_tech_info": bool(raw.get("tech_keys") is not None),
        "signals": signals,
        "capital": str(raw.get("capital") or "").strip(),
        "player": str(raw.get("player") or folder or "").strip(),
    }


_H2_RE = re.compile(r"<h2(?:\s[^>]*)?>(.*?)</h2>", re.S | re.I)
_TAG_STRIP_RE = re.compile(r"<[^>]+>")


def extract_html_sections(html_text):
    """切分报纸 HTML 中的各个真实 <h2> 板块，返回位置与纯文本内容。"""
    matches = list(_H2_RE.finditer(html_text or ""))
    sections = []
    # 只保留真实板块标题（跳过章节内的 "一"/"二" 等短序号 h2）
    real_h2s = []
    for m in matches:
        title = _TAG_STRIP_RE.sub("", m.group(1)).strip()
        if not title or re.fullmatch(r"[一二三四五六七八九十\d]+", title):
            continue
        real_h2s.append((m, title))

    total_len = len(html_text or "")
    for idx, (m, title) in enumerate(real_h2s):
        sec_key = resolve_section_key(title)
        end_pos = real_h2s[idx + 1][0].start() if idx + 1 < len(real_h2s) else total_len
        block = (html_text or "")[m.end():end_pos]
        # 若板块末尾有 <hr>，截到 <hr> 前
        hr_idx = block.rfind("<hr>")
        if hr_idx != -1 and hr_idx > len(block) - 40:
            end_pos = m.end() + hr_idx
            block = block[:hr_idx]
        plain = _html.unescape(_TAG_STRIP_RE.sub(" ", block))
        sections.append({
            "index": idx,
            "h2_start": m.start(),
            "h2_end": m.end(),
            "block_end": end_pos,
            "title": title,
            "section_key": sec_key,
            "plain_text": plain,
        })
    return sections


def _det_jitter(folder, year, sec_key, photo_id):
    h = hashlib.md5(f"{folder}:{year}:{sec_key}:{photo_id}".encode("utf-8")).digest()
    return (h[0] % 40) / 10.0  # 0.0 ~ 3.9


# 东亚文化圈内部视觉高度迥异的 heritage 互斥组（防日本报刊混入清廷牌楼/汉城街景）
_DISTINCT_SINIC_GROUPS = (
    frozenset({"heritage_japanese"}),
    frozenset({"heritage_han", "heritage_manchu"}),
    frozenset({"heritage_korean"}),
    frozenset({"heritage_vietnamese"}),
)


def _sinic_group_of(heritages):
    for idx, grp in enumerate(_DISTINCT_SINIC_GROUPS):
        if heritages & grp:
            return idx
    return None


def score_photo(photo, ctx, sec_key, sec_text, history_tracker=None,
                used_ids=None, used_topics=None, folder=""):
    """对单张候选照片做硬门禁校验 + 五维软加权打分。返回 (eligible, score)。"""
    pid = photo.get("id") or ""
    if used_ids and pid in used_ids:
        return False, -9999.0

    # 1. 硬门禁：科技防穿越
    req_techs = photo.get("tech_requires") or []
    if req_techs:
        if not ctx["has_tech_info"]:
            return False, -9999.0
        if not all(t in ctx["tech_keys"] for t in req_techs):
            return False, -9999.0

    # 2. 硬门禁：时代区间防严重穿越
    year = ctx["year"]
    era = photo.get("era")
    if isinstance(era, (list, tuple)) and len(era) == 2:
        lo_y, hi_y = int(era[0]), int(era[1])
        if year < lo_y - 12 or year > hi_y + 30:
            return False, -9999.0

    # 3. 硬门禁：文化圈兼容（防跨文明穿帮）
    p_spheres = set(photo.get("spheres") or [])
    p_heritages = set(photo.get("heritages") or [])
    p_regions = set(photo.get("regions") or [])
    is_global = "global" in p_spheres
    sphere_match = ctx["sphere"] in p_spheres
    heritage_match = bool(p_heritages and (p_heritages & ctx["heritages"]))
    region_match = bool(p_regions and (p_regions & ctx["regions"]))
    if not (is_global or sphere_match or heritage_match):
        return False, -9999.0
    # 东亚内部互斥：日本 / 中华 / 朝鲜 / 越南各具鲜明建筑与服饰特征，彼此不混用
    if not is_global and p_heritages and ctx["heritages"]:
        pg = _sinic_group_of(p_heritages)
        cg = _sinic_group_of(ctx["heritages"])
        if pg is not None and cg is not None and pg != cg:
            return False, -9999.0

    # 4. 软评分
    score = 0.0
    if heritage_match:
        score += 42.0
    elif region_match:
        score += 28.0
    elif sphere_match:
        # 同文化圈但非本 heritage（如日本偶借清末通用东亚港口）给温和分
        score += 14.0 if p_heritages else 22.0
    elif is_global:
        score += 10.0

    # 板块契合度
    p_secs = set(photo.get("sections") or [])
    if sec_key and sec_key in p_secs:
        score += 28.0
    elif p_secs:
        score -= 18.0

    # 国情结构信号契合
    p_topics = set(photo.get("topics") or [])
    sig_hits = len(p_topics & ctx["signals"])
    score += min(24.0, sig_hits * 12.0)

    # 正文关键词命中（直接按当期报纸实际文字选图）
    kw_hits = 0
    if sec_text:
        for kw in (photo.get("keywords") or []):
            if kw and kw in sec_text:
                kw_hits += 1
    score += min(35.0, kw_hits * 7.0)

    # 拍摄年代贴近度
    yt = photo.get("year_taken")
    if isinstance(yt, (int, float)):
        score += max(0.0, 12.0 - abs(year - int(yt)) / 4.0)

    # 同期内避免两张图主题撞车
    if used_topics and (p_topics & used_topics):
        score -= 22.0

    # 跨期滑动窗口去重衰减（保证长战役 40+ 期轮换丰富）
    if history_tracker:
        last_y = (history_tracker.get("last_year") or {}).get(pid)
        uses = (history_tracker.get("use_count") or {}).get(pid, 0)
        if last_y is not None:
            gap = abs(year - last_y)
            if gap <= 3:
                score -= 120.0
            elif gap <= 8:
                score -= 55.0
            elif gap <= 15:
                score -= 26.0
            else:
                score -= 10.0
        score -= uses * 7.0

    score += _det_jitter(folder, year, sec_key, pid)
    return True, score


def _pick_best_for_slot(sections, preferred_keys, catalog, ctx, history_tracker,
                        used_sec_indices, used_ids, used_topics, folder):
    """在一个槽位的候选板块中挑出 (section, photo, score) 最佳组合。"""
    eligible_secs = [
        s for s in sections
        if s["index"] not in used_sec_indices
        and s["section_key"] not in _EXCLUDED_PHOTO_SECTIONS
    ]
    if not eligible_secs:
        return None

    # 优先选偏好列表里的板块，若本报不含则回退至其余板块
    pref_set = set(preferred_keys)
    pool = [s for s in eligible_secs if s["section_key"] in pref_set]
    if not pool:
        pool = eligible_secs

    best = None
    for s in pool:
        sk = s["section_key"]
        # 特殊重大板块在当期出现时微幅提权（战事/疫情优先配图）
        sec_bonus = 0.0
        if sk == "war" and ("war_land" in ctx["signals"] or "war_navy" in ctx["signals"]):
            sec_bonus += 8.0
        elif sk == "epidemic" and "epidemic" in ctx["signals"]:
            sec_bonus += 10.0
        elif sk == "headline":
            sec_bonus += 3.0

        for ph in catalog:
            ok, sc = score_photo(
                ph, ctx, sk, s["plain_text"],
                history_tracker=history_tracker,
                used_ids=used_ids,
                used_topics=used_topics,
                folder=folder,
            )
            if not ok:
                continue
            total = sc + sec_bonus
            if best is None or total > best[2]:
                best = (s, ph, total)
    return best


def select_issue_photos(html_text, raw, catalog, *, folder="", year=0,
                        history_tracker=None, count=2):
    """为单期报纸挑选至多 count 张（默认 2 张）黑白历史配图。"""
    if not catalog or not html_text or count <= 0:
        return []
    sections = extract_html_sections(html_text)
    if not sections:
        return []
    ctx = extract_issue_context(raw, folder=folder, year=year)
    if history_tracker is None:
        history_tracker = {"last_year": {}, "use_count": {}}
    history_tracker.setdefault("last_year", {})
    history_tracker.setdefault("use_count", {})

    used_sec_indices = set()
    used_ids = set()
    used_topics = set()
    placements = []

    slot_prefs = [_UPPER_SECTIONS, _LOWER_SECTIONS]
    for slot in range(count):
        prefs = slot_prefs[slot] if slot < len(slot_prefs) else _LOWER_SECTIONS
        picked = _pick_best_for_slot(
            sections, prefs, catalog, ctx, history_tracker,
            used_sec_indices, used_ids, used_topics, folder,
        )
        if picked is None:
            break
        sec, photo, sc = picked
        pid = photo["id"]
        used_sec_indices.add(sec["index"])
        used_ids.add(pid)
        used_topics.update(photo.get("topics") or [])
        history_tracker["last_year"][pid] = ctx["year"]
        history_tracker["use_count"][pid] = history_tracker["use_count"].get(pid, 0) + 1
        placements.append({
            "slot": slot,
            "section": sec,
            "section_key": sec["section_key"],
            "photo": photo,
            "caption": (photo.get("caption") or "").strip(),
            "score": round(sc, 2),
        })
    return placements


def build_photo_figure_html(photo, caption="", slot=0):
    """生成单张复古报刊黑白图 HTML（不添加悬停来源提示）。"""
    fn = _html.escape(photo["file"], quote=True)
    cap = (caption or photo.get("caption") or "").strip()
    alt_txt = _html.escape(cap, quote=True)
    cls = "news-photo news-photo-wide" if slot == 0 else "news-photo news-photo-side"
    cap_html = f'<figcaption>{_html.escape(cap)}</figcaption>' if cap else ""
    return (
        f'<figure class="{cls}">'
        f'<img src="assets/photos/{fn}" alt="{alt_txt}" loading="lazy">'
        f'{cap_html}</figure>'
    )


_PARA_RE = re.compile(r"<p(?:\s+class=\"([^\"]*)\")?[^>]*>.*?</p>", re.S | re.I)


def _find_insert_offset(html_text, sec):
    """在目标板块中找到首个正文段落（跳过 byline）的结束偏移，作为插图落点。"""
    body_start = sec["h2_end"]
    body_end = sec["block_end"]
    segment = html_text[body_start:body_end]
    last_byline_end = None
    for m in _PARA_RE.finditer(segment):
        cls = (m.group(1) or "").strip()
        if "byline" in cls:
            last_byline_end = body_start + m.end()
            continue
        # 跳过仅有粗体小标题/署名的极短段落（< 22 汉字）
        plain = _TAG_STRIP_RE.sub("", m.group(0)).strip()
        if len(plain) < 22 and not re.search(r"[。！？]", plain):
            last_byline_end = body_start + m.end()
            continue
        return body_start + m.end()
    return last_byline_end if last_byline_end is not None else body_start


def inject_photos_into_html(html_text, placements):
    """按选定的落位将配图 HTML 注入单期报纸，保持原文与图注安全转义。"""
    if not html_text or not placements:
        return html_text
    ops = []
    for p in placements:
        pos = _find_insert_offset(html_text, p["section"])
        fig = build_photo_figure_html(p["photo"], p.get("caption", ""), slot=p.get("slot", 0))
        ops.append((pos, fig))
    ops.sort(key=lambda x: x[0], reverse=True)
    out = html_text
    for pos, fig in ops:
        out = out[:pos] + "\n" + fig + "\n" + out[pos:]
    return out
