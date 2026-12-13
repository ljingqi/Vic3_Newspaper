#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 Victoria 3 游戏目录构建 data/culture_traits.json。

解析:
  - game/common/cultures/*.txt -> 每个文化的 heritage / language / traditions
  - game/common/discrimination_traits/00_cultural_heritages.txt -> heritage -> heritage_group
  - game/common/discrimination_traits/01_languages.txt -> language -> language_group
  - data/localization_zh.json -> 中文译名

用法:
  python -X utf8 tools/build_culture_traits.py
"""
import glob
import json
import os
import pathlib
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# 多文化共享语支的自然中文语名覆盖 (底层亲缘判定仍严格以 V3 原始 language / language_group 为准)
CULTURE_LANGUAGE_DISPLAY_ZH = {
    "breton": "布列塔尼语",
    "welsh": "威尔士语",
    "russian": "俄语",
    "byelorussian": "白俄罗斯语",
    "ukrainian": "乌克兰语",
    "romanian": "罗马尼亚语",
    "uzbek": "乌兹别克语",
    "uighur": "维吾尔语",
    "bambara": "班巴拉语",
    "dyula": "迪乌拉语",
    "panjabi": "旁遮普语",
    "sindi": "信德语",
    "catalan": "加泰罗尼亚语",
    "occitan": "奥克语",
    "chuvash": "楚瓦什语",
    "turkish": "土耳其语",
    "azerbaijani": "阿塞拜疆语",
    "turkmen": "土库曼语",
    "swedish": "瑞典语",
    "danish": "丹麦语",
    "norwegian": "挪威语",
    "icelandic": "冰岛语",
    "croat": "克罗地亚语",
    "serb": "塞尔维亚语",
    "bosniak": "波斯尼亚语",
    "sinhala": "僧伽罗语",
    "marathi": "马拉地语",
    "ugrian": "乌戈尔语",
    "chechen": "车臣语",
    "polish": "波兰语",
    "czech": "捷克语",
    "slovak": "斯洛伐克语",
    "sorb": "索布语",
    "rajput": "拉贾斯坦语",
    "gujarati": "古吉拉特语",
    "champa": "占语",
    "kannada": "卡纳达语",
    "malayalam": "马拉雅拉姆语",
    "tamil": "泰米尔语",
    "irish": "爱尔兰语",
    "scottish_gaelic": "苏格兰盖尔语",
    "lithuanian": "立陶宛语",
    "latvian": "拉脱维亚语",
    "finnish": "芬兰语",
    "estonian": "爱沙尼亚语",
    "karelian": "卡累利阿语",
    "kazak": "哈萨克语",
    "kirgiz": "吉尔吉斯语",
    "tatar": "鞑靼语",
    "crimean_tatar": "克里米亚鞑靼语",
    "bashkir": "巴什基尔语",
    "bihari": "比哈尔语",
    "oriya": "奥里亚语",
    "bengali": "孟加拉语",
    "javan": "爪哇语",
    "balinese": "巴厘语",
    "tagalog": "他加禄语",
    "visayan": "米沙鄢语",
    "ilocano": "伊洛卡诺语",
    "galician": "加利西亚语",
    "corsican": "科西嘉语",
}


def _parse_blocks(text):
    lines = []
    for l in text.splitlines():
        if "#" in l:
            l = l.split("#", 1)[0]
        lines.append(l)
    s = "\n".join(lines)
    res = []
    i, n = 0, len(s)
    while i < n:
        m = re.search(r"([a-zA-Z0-9_]+)\s*=\s*\{", s[i:])
        if not m:
            break
        name = m.group(1)
        start = i + m.end() - 1
        depth = 0
        j = start
        while j < n:
            if s[j] == "{":
                depth += 1
            elif s[j] == "}":
                depth -= 1
                if depth == 0:
                    res.append((name, s[start + 1:j]))
                    i = j + 1
                    break
            j += 1
        else:
            break
    return res


def _load_game_dir():
    cfg_p = os.path.join(ROOT, "config.json")
    if os.path.exists(cfg_p):
        with open(cfg_p, encoding="utf-8") as fp:
            cfg = json.load(fp)
        gd = cfg.get("game_dir")
        if gd and os.path.isdir(gd):
            return gd
    return r"F:\SteamLibrary\steamapps\common\Victoria 3"


def _load_loc():
    p = os.path.join(ROOT, "data", "localization_zh.json")
    if not os.path.exists(p):
        return {}
    with open(p, encoding="utf-8") as fp:
        raw = json.load(fp)
    return raw.get("table") or raw


def build():
    game_dir = _load_game_dir()
    loc = _load_loc()
    common = os.path.join(game_dir, "game", "common")

    # 1. discrimination_traits: heritage -> group, language -> group
    heritages = {}
    h_path = os.path.join(common, "discrimination_traits", "00_cultural_heritages.txt")
    if os.path.exists(h_path):
        txt = pathlib.Path(h_path).read_text(encoding="utf-8-sig", errors="replace")
        for key, blk in _parse_blocks(txt):
            mg = re.search(r"\btrait_group\s*=\s*([a-z0-9_]+)", blk)
            grp = mg.group(1) if mg else None
            heritages[key] = {
                "zh": loc.get(key) or key,
                "group": grp,
                "group_zh": (loc.get(grp) or grp) if grp else "",
            }

    languages = {}
    l_path = os.path.join(common, "discrimination_traits", "01_languages.txt")
    if os.path.exists(l_path):
        txt = pathlib.Path(l_path).read_text(encoding="utf-8-sig", errors="replace")
        for key, blk in _parse_blocks(txt):
            mg = re.search(r"\btrait_group\s*=\s*([a-z0-9_]+)", blk)
            grp = mg.group(1) if mg else None
            languages[key] = {
                "zh": loc.get(key) or key,
                "group": grp,
                "group_zh": (loc.get(grp) or grp) if grp else "",
            }

    # 2. cultures
    cultures = {}
    cdir = os.path.join(common, "cultures")
    for fn in sorted(glob.glob(os.path.join(cdir, "*.txt"))):
        txt = pathlib.Path(fn).read_text(encoding="utf-8-sig", errors="replace")
        for cname, blk in _parse_blocks(txt):
            mh = re.search(r"\bheritage\s*=\s*([a-z0-9_]+)", blk)
            ml = re.search(r"\blanguage\s*=\s*([a-z0-9_]+)", blk)
            mt = re.search(r"\btraditions\s*=\s*\{([^}]*)\}", blk)
            her = mh.group(1) if mh else None
            lang = ml.group(1) if ml else None
            trads = sorted(re.findall(r"[a-z0-9_]+", mt.group(1))) if mt else []
            if not (her or lang or trads):
                continue
            lang_zh = CULTURE_LANGUAGE_DISPLAY_ZH.get(cname) or (
                (languages.get(lang) or {}).get("zh") if lang else ""
            )
            cultures[cname] = {
                "zh": loc.get(cname) or cname,
                "heritage": her,
                "language": lang,
                "lang_zh": lang_zh,
                "traditions": trads,
            }
            if her and her not in heritages:
                heritages[her] = {"zh": loc.get(her) or her, "group": None, "group_zh": ""}
            if lang and lang not in languages:
                languages[lang] = {"zh": loc.get(lang) or lang, "group": None, "group_zh": ""}

    out = {
        "schema": 1,
        "source": "Victoria 3 common/cultures + common/discrimination_traits",
        "cultures": dict(sorted(cultures.items())),
        "heritages": dict(sorted(heritages.items())),
        "languages": dict(sorted(languages.items())),
    }
    out_p = os.path.join(ROOT, "data", "culture_traits.json")
    with open(out_p, "w", encoding="utf-8") as fp:
        json.dump(out, fp, ensure_ascii=False, indent=2)
    print(f"Built {out_p}: {len(cultures)} cultures, {len(heritages)} heritages, {len(languages)} languages")


if __name__ == "__main__":
    build()
