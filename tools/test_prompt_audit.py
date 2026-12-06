#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""提示词硬门槛 (2026-09): 扫描全部**发给模型的提示词字符串**, 命中禁用语即 FAIL。

覆盖范围:
  · journal.SECTION_DEFS 的板块要求 (15 条);
  · journal 的 *_HINT / FACT_GUIDE 常量与币制/数字规则;
  · style.py 的 voice / masthead / econ_guide / ads_guide / number_guide /
    section_titles / MATERIAL_HEAD / FREE_SPEECH_FLAVOR (全文化圈 × 全档位);
  · magazine.py 的 ARTICLES req 与规则常量 (用 AST 取字符串字面量, 不 import,
    避免拉进配置与游戏目录依赖);
  · 运行时实际拼出的 system/user 消息 (build_masthead_messages /
    build_section_messages / magazine 规则拼接) 抽样。

禁用语分三类 (对照 docs/方案_v1 §2.3 与 no-negative-prompts):
  A. 数据管道词/考据腔: 以资料为准|以资料为限|以资料给出为准|照抄资料|资料未给出|
     资料未写明|资料未保留|数据缺失|史料|见载|档案|册上|客观平实
  B. 元指令残留: 风格化估算|当地死亡情形|按当地死亡情形|程序端|提示词|提示行|
     档位可查|数据未载
  C. 负向措辞: 不要|请勿|禁止|避免|切勿|不得|严禁|不可|不再|勿|不另

误报豁免: 注释与 docstring 不扫 (只扫提示词字符串); 「资料」单独出现不算
(「资料给出的机构名」是事实描述, 不是「以资料为限」式限制宣言)。

用法: python tools/test_prompt_audit.py
"""
import ast
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

FORBIDDEN = {
    "A 数据管道词/考据腔": re.compile(
        r"以资料为准|以资料为限|以资料给出为准|以资料原文|照抄资料|照录资料|"
        r"资料未给出|资料未写明|资料未保留|以给定资料为限|"
        r"数据缺失的内容|数据缺失时|相应内容简写|简写或略去|"
        r"史料未|见载|档案|册上|客观平实"),
    "B 元指令残留": re.compile(
        r"风格化估算|当地死亡情形|按当地死亡情形|数据未载|档位可查|"
        r"程序端|提示词|提示行"),
    "C 负向措辞": re.compile(
        r"不要|请勿|禁止|避免|切勿|不得|严禁|不可|勿|不另"),
    "D 样本工程词与元注释": re.compile(
        r"样本州|人群样本|人物样本|工人样本|受访样本|兵源样本|（主角）|（对照）"),
    "E 现实特定报社品牌绑定": re.compile(
        r"新华报|新华电讯|新华时评|泰晤士报|泰晤士纪事"),
}
FAIL = []


def check(cond, msg):
    if not cond:
        FAIL.append(msg)
        print(f"  FAIL  {msg}")
    return cond


def scan(where, text):
    if not isinstance(text, str) or not text.strip():
        return
    for label, rx in FORBIDDEN.items():
        for m in rx.finditer(text):
            s = max(0, m.start() - 24)
            ctx = text[s:m.end() + 24].replace("\n", " ")
            check(False, f"[{label}] {where}: …{ctx}…")


def _iter_article_reqs(node):
    """从 ARTICLES 的字面量结构里取出所有 req/section 标题 (只取真正进提示词的字段)。"""
    if isinstance(node, ast.Dict):
        for k, v in zip(node.keys, node.values):
            if isinstance(k, ast.Constant) and k.value in ("req", "title", "theme",
                                                           "default_title"):
                if isinstance(v, ast.Constant) and isinstance(v.value, str):
                    yield v.lineno, v.value
            yield from _iter_article_reqs(v)
    elif isinstance(node, (ast.List, ast.Tuple)):
        for e in node.elts:
            yield from _iter_article_reqs(e)
    elif isinstance(node, ast.BinOp):          # 字符串拼接 (req = "a" + CONST)
        for side in (node.left, node.right):
            if isinstance(side, ast.Constant) and isinstance(side.value, str):
                yield side.lineno, side.value
            else:
                yield from _iter_article_reqs(side)


def scan_articles(path):
    """只扫 ARTICLES 结构里的提示词字段 (跳过注释与 docstring, 免误报)。"""
    tree = ast.parse(open(path, encoding="utf-8").read(), path)
    n = 0
    for top in tree.body:
        if isinstance(top, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "ARTICLES" for t in top.targets):
            for lineno, text in _iter_article_reqs(top.value):
                scan(f"ARTICLES:{lineno}", text)
                n += 1
    return n


def main():
    import journal
    import style

    print("[1] journal.SECTION_DEFS 板块要求")
    for key, _title, req in journal.SECTION_DEFS:
        scan(f"SECTION_DEFS[{key}]", req)
    check(len(journal.SECTION_DEFS) == 13,
          f"SECTION_DEFS 条数 {len(journal.SECTION_DEFS)} != 13")

    print("[2] journal 提示常量")
    for name in ("FOOD_FLAVOR_HINT", "LIVING_FLAVOR_HINT", "FACT_GUIDE"):
        scan(name, getattr(journal, name, ""))

    print("[3] style.py 全文化圈 × 全档位 voice/masthead/guide")
    tiers = {
        1: (["rationalism", "democracy"], "law_autocracy"),
        2: (["rationalism", "democracy"], "law_landed_voting"),
        3: (["rationalism", "democracy"], "law_wealth_voting"),
        4: (["rationalism", "democracy", "mass_communication", "egalitarianism",
             "nationalism", "labor_movement", "organized_sports", "human_rights"],
            "law_landed_voting"),
        5: (list(style.RATIONALISM_BRANCH), "law_landed_voting"),
    }
    cases = [(tag, rel) for tag in ("PRU", "CHI", "TUR", "ZUL")
             for rel in ("protestant", "confucian", "sunni", "animist")]
    for tag, rel in cases:
        for tier, (tech, dop) in tiers.items():
            st = style.resolve_newspaper_style({
                "govt_key": "gov_test", "govt": "测试政体",
                "govt_law": "law_parliamentary_republic", "dop_law": dop,
                "tech_keys": tech, "player_tag": tag, "religion": rel,
                "primary_cultures": ["测试"]})
            for f in ("voice", "masthead", "econ_guide", "ads_guide", "number_guide"):
                scan(f"{tag}/{rel}/tier{tier}.{f}", st.get(f) or "")
            for k, v in (st.get("section_titles") or {}).items():
                scan(f"{tag}/{rel}/tier{tier}.title[{k}]", v)
    scan("MATERIAL_HEAD", style.MATERIAL_HEAD)
    for k, v in (getattr(style, "SECTION_MATERIAL_GUIDES", None) or {}).items():
        scan(f"SECTION_MATERIAL_GUIDES[{k}]", v)
    for k, v in style.FREE_SPEECH_FLAVOR.items():
        scan(f"FREE_SPEECH_FLAVOR[{k}]", v)

    print("[3b] style.EPILOGUE 封档总评提示词 (三脉史笔 + 心法 + 同龄人)")
    check(len(style.EPILOGUE) == 8, f"EPILOGUE 条数 {len(style.EPILOGUE)} != 8")
    for k, v in style.EPILOGUE.items():
        scan(f"EPILOGUE[{k}]", v)
    for sp, v in (getattr(style, "EPILOGUE_VOICES", None) or {}).items():
        scan(f"EPILOGUE_VOICES[{sp}]", v)
    for i, v in enumerate(getattr(style, "EPILOGUE_CRAFT_RULES", ()) or ()):
        scan(f"EPILOGUE_CRAFT_RULES[{i}]", v)
    # 罐头例句防回退检查 (2026-11 封档总评史书化)
    canned = ("下一个十年才显出全部后果", "码头工人、纺织女工", "从田赋转向关税",
              "八成人口在田间", "一种解释认为", "思想—载体—传播")
    ep_all = "\n".join(list(style.EPILOGUE.values())
                       + list((getattr(style, "EPILOGUE_VOICES", None) or {}).values())
                       + list(getattr(style, "EPILOGUE_CRAFT_RULES", ()) or ()))
    for phrase in canned:
        check(phrase not in ep_all, f"[罐头例句回退] EPILOGUE 含「{phrase}」")

    print("[4] 运行时实际拼出的提示词 (抽样)")
    d = {"player": "奥斯曼帝国", "capital": "科斯坦丁尼耶", "year": 1841,
         "govt": "君主制", "govt_zh": "君主制", "govt_key": "gov_monarchy",
         "govt_law": "law_monarchy", "dop_law": "law_autocracy",
         "tech_keys": ["rationalism", "democracy"], "player_tag": "TUR",
         "religion": "sunni", "primary_cultures": ["土耳其"], "currency": "库鲁什",
         "date": "1841.7.8", "free_speech_law": "law_censorship"}
    st = style.resolve_newspaper_style(d)
    for msg in journal.build_masthead_messages(d, st):
        scan(f"masthead.{msg['role']}", msg["content"])
    for key, _t, _r in journal.SECTION_DEFS:
        for msg in journal.build_section_messages(key, d, {}, [], "# 《X》", style=st):
            scan(f"section[{key}].{msg['role']}", msg["content"])

    print("[5] magazine.py 提示词字段 (ARTICLES + POOL + 规则常量)")
    n = scan_articles(os.path.join(ROOT, "magazine.py"))
    print(f"      AST 扫描 {n} 条 ARTICLES 要求/标题")
    import magazine
    for name in ("NONFICTION_RULE", "NONFICTION_RULE_SCENE",
                 "NONFICTION_RULE_MACRO", "WORLD_FRAME_RULE",
                 "CRIME_TERM_RULE", "STATE_FLAVOR_RULE"):
        scan(name, getattr(magazine, name, ""))
    for art in (magazine.ARTICLES or []):
        for sec in (art.get("sections") or []):
            scan(f"ARTICLES[{art.get('key')}].{sec.get('key')}.req",
                 sec.get("req") or "")
    for pk, art in (magazine.POOL or {}).items():
        for sec in (art.get("sections") or []):
            scan(f"POOL[{pk}].{sec.get('key')}.req", sec.get("req") or "")
    for k, v in (getattr(style, "DOP_NOTES", None) or {}).items():
        scan(f"DOP_NOTES[{k}]", v)
    for k, v in (getattr(style, "GOVT_WAR_LENS", None) or {}).items():
        scan(f"GOVT_WAR_LENS[{k}]", v)
    for k, v in (getattr(style, "MAGAZINE_VOICES", None) or {}).items():
        scan(f"MAGAZINE_VOICES[{k}]", v)

    print("[6] movie.py 提示词与样本词清洗审计")
    import movie
    for name in ("WORLD_FRAME_RULE", "SCREENPLAY_RULE"):
        scan(f"movie.{name}", getattr(movie, name, ""))
    sample_mv = {
        "term": "新剧",
        "genre": [{"id": "adventure", "zh": "冒险", "percent": 50},
                  {"id": "comedy", "zh": "喜剧", "percent": 50}],
        "setting": {"capital": "太子港", "state": "海地", "era": "1836年"},
        "protagonist": {"name": "让·皮埃尔", "role": "劳工", "culture": "非裔安的列斯"},
        "antagonist": {"name": "保罗·杜邦", "role": "地主"},
        "supporting": [{"name": "玛丽", "role": "农民"}],
        "themes": [{"facts": "档案有7个正在改信/同化的人群样本"},
                   {"facts": "档案记录一宗盗窃案（详见杂志罪案报道）"}],
        "finale": {"zh": "真相大白", "desc": "疑云散尽"},
    }
    for m_fn, label in (
        (movie.build_title_messages(sample_mv, d), "movie.title"),
        (movie.build_act_messages("序幕与第一幕", "", ("setting", "protagonist", "supporting", "antagonist"), sample_mv, d, "测试剧", act_idx=0), "movie.act0"),
        (movie.build_act_messages("第二幕", "", ("themes", "protagonist", "antagonist"), sample_mv, d, "测试剧", prev="前幕", act_idx=1), "movie.act1"),
        (movie.build_full_messages(sample_mv, d, "测试剧"), "movie.full"),
    ):
        for msg in m_fn:
            scan(f"{label}.{msg['role']}", msg["content"])
            check("样本" not in msg["content"], f"[{label}] 仍含「样本」污染: {msg['content'][:80]}")
    # 重复幕标题归一化检查
    normed = movie._normalize_act("\n## 序幕与第一幕\n**序幕与第一幕**\n\n幕启。\n\n## 序幕与第一幕\n场中。", act_name="序幕与第一幕")
    check("## 序幕与第一幕" not in normed and "**序幕与第一幕**" not in normed,
          f"[movie._normalize_act] 重复幕标题未清洗: {normed!r}")

    print("[7] 工程流水线腔全仓防回退检查")
    import prompt_engine
    eng_re = re.compile(
        r"按原样书写|按原样使用|照录|照写|照抄|按资料给出|按数据给出|以资料给出|"
        r"以本提示词给出|相关数据如下|本篇文章标题已定为|本期剧本片名已定为|"
        r"篇幅要求|输出格式|一字不改|紧贴行首|须与开篇呼应"
    )
    eng_targets = [
        ("style.MATERIAL_HEAD", style.MATERIAL_HEAD),
        ("movie.WORLD_FRAME_RULE", movie.WORLD_FRAME_RULE),
        ("movie.SCREENPLAY_RULE", movie.SCREENPLAY_RULE),
        ("magazine.NONFICTION_RULE", magazine.NONFICTION_RULE),
        ("magazine.WORLD_FRAME_RULE", magazine.WORLD_FRAME_RULE),
        ("magazine.CRIME_TERM_RULE", magazine.CRIME_TERM_RULE),
        ("magazine.STATE_FLAVOR_RULE", magazine.STATE_FLAVOR_RULE),
    ]
    for k, _t, req in journal.SECTION_DEFS:
        eng_targets.append((f"journal.SECTION_DEFS[{k}]", req))
    for art in magazine.ARTICLES:
        for sec in art["sections"]:
            eng_targets.append((f"magazine.ARTICLES[{art['key']}].{sec['key']}", sec["req"]))
    for pk, art in magazine.POOL.items():
        for sec in art["sections"]:
            eng_targets.append((f"magazine.POOL[{pk}].{sec['key']}", sec["req"]))
    for k, v in prompt_engine.MOVIE_GENRE_TONES.items():
        eng_targets.append((f"prompt_engine.MOVIE_GENRE_TONES[{k}]", v))
    for where, text in eng_targets:
        m = eng_re.search(text or "")
        check(not m, f"[D 工程腔回退] {where}: 命中「{m.group(0) if m else ''}」")

    print()
    if FAIL:
        print(f"共 {len(FAIL)} 项失败")
        return 1
    print("全部通过 (全仓 6 文件无数据管道词 / 无元指令 / 无负向措辞 / 无工程腔)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
