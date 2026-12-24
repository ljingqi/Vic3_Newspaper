#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""合订本功能离线验证测试 (tools/test_anthology_view.py)
=====================================================
验证:
  1. 报纸跨时代板块归类与覆盖率 (针对 output/大南);
  2. 杂志文章池专题关联 (magazine_<年>.json + H3/H2 优雅回退) 与覆盖率;
  3. 历史国号提取、首次出现顺序与多段起止区间;
  4. 缺 raw JSON / 缺 magazine JSON / 社会与法专版 (crime_special) 边界场景;
  5. rebuild 后 output/大南/index.html 的静态资源复制、内嵌 JSON 合法性、
     离线无 fetch/XHR 规范以及 JS 语法校验 (node --check 或括号配对检查)。
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(SCRIPT_DIR)
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import htmlview  # noqa: E402


DANAN_DIR = os.path.join(ROOT_DIR, "output", "大南")


def _assert(cond, msg):
    if not cond:
        raise AssertionError(msg)


def test_danan_anthology_extraction():
    _assert(os.path.isdir(DANAN_DIR), f"缺少测试会话目录: {DANAN_DIR}")
    entries = htmlview._collect_entries(DANAN_DIR)
    news_entries = [e for e in entries if e["type"] == "报纸"]
    mag_entries = [e for e in entries if e["type"] == "杂志"]
    _assert(len(news_entries) >= 70, f"预期大南报纸 >=70 期, 实际 {len(news_entries)}")
    _assert(len(mag_entries) >= 70, f"预期大南杂志 >=70 期, 实际 {len(mag_entries)}")

    anth = htmlview._collect_anthology_data(DANAN_DIR, "大南", entries)

    # 1. 国号提取与历史沿革
    country_names = [c["name"] for c in anth["countries"]]
    _assert(
        country_names == ["大南王国", "大南共和国", "大南人民公社"],
        f"大南国号顺序不符: {country_names}",
    )
    c_map = {c["name"]: c for c in anth["countries"]}
    _assert(c_map["大南王国"]["range_text"] == "1836–1877、1883–1889", f"大南王国区间异常: {c_map['大南王国']}")
    _assert(c_map["大南共和国"]["range_text"] == "1878–1882、1891–1907", f"大南共和国区间异常: {c_map['大南共和国']}")
    _assert(c_map["大南人民公社"]["range_text"] == "1890", f"大南人民公社区间异常: {c_map['大南人民公社']}")
    _assert(len(anth["year_country"]) == len(news_entries), "年份国号映射未覆盖全部年份")

    # 2. 报纸板块覆盖率 & 跨时代聚合
    np_secs = {s["key"]: s for s in anth["newspaper_sections"]}
    _assert("other" not in np_secs, f"大南存在未归类报纸板块: {np_secs.get('other')}")
    _assert(len(np_secs) >= 12, f"大南报纸逻辑板块数偏少: {len(np_secs)}")

    # 跨时代典型聚合校验
    diplo = np_secs["diplo"]
    _assert("邦交纪要" in diplo["aliases"] and "世界大势" in diplo["aliases"],
            f"外交板块跨时代聚合缺失: {diplo['aliases']}")
    family = np_secs["family"]
    _assert("乡里访谈" in family["aliases"] and "凡人列传" in family["aliases"],
            f"民生访谈跨时代聚合缺失: {family['aliases']}")
    comment = np_secs["comment"]
    _assert("本馆评说" in comment["aliases"] and "主编评论" in comment["aliases"],
            f"社论板块跨时代聚合缺失: {comment['aliases']}")

    # 验证每个报纸条目的 h2_index 与原 HTML 严格对齐
    news_by_year = {e["year"]: e for e in news_entries}
    total_np_h2 = sum(len(htmlview._split_html_h2_blocks(e["html"])) for e in news_entries)
    total_np_items = sum(len(s["items"]) for s in anth["newspaper_sections"])
    _assert(total_np_items == total_np_h2,
            f"报纸归类条目数 ({total_np_items}) != 原始 H2 总数 ({total_np_h2})")
    for s in anth["newspaper_sections"]:
        for it in s["items"]:
            blocks = htmlview._split_html_h2_blocks(news_by_year[it["year"]]["html"])
            _assert(0 <= it["h2_index"] < len(blocks), f"h2_index 越界: {it}")
            _assert(blocks[it["h2_index"]][1] == it["orig_title"],
                    f"h2_index 标题错位: {blocks[it['h2_index']][1]!r} vs {it['orig_title']!r}")

    # 3. 杂志文章池专题关联 & 覆盖率
    mag_topics = {t["key"]: t for t in anth["magazine_topics"]}
    _assert("other" not in mag_topics, f"大南存在未归类杂志文章: {mag_topics.get('other')}")
    _assert("war_front" in mag_topics and "war_garrison" in mag_topics,
            f"战时前线/和平驻军未正确区分: {list(mag_topics.keys())}")
    _assert(len(mag_topics["war_front"]["items"]) == 7,
            f"战时前线篇数预期 7, 实际 {len(mag_topics['war_front']['items'])}")
    _assert(len(mag_topics["war_garrison"]["items"]) == 19,
            f"和平驻军篇数预期 19, 实际 {len(mag_topics['war_garrison']['items'])}")

    mag_by_year = {e["year"]: e for e in mag_entries}
    total_mag_h2 = sum(len(htmlview._split_html_h2_blocks(e["html"])) for e in mag_entries)
    total_mag_items = sum(len(t["items"]) for t in anth["magazine_topics"])
    _assert(total_mag_items == total_mag_h2,
            f"杂志归类条目数 ({total_mag_items}) != 原始 H2 总数 ({total_mag_h2})")
    for t in anth["magazine_topics"]:
        for it in t["items"]:
            blocks = htmlview._split_html_h2_blocks(mag_by_year[it["year"]]["html"])
            _assert(0 <= it["h2_index"] < len(blocks), f"杂志 h2_index 越界: {it}")
            _assert(blocks[it["h2_index"]][1] == it["orig_title"],
                    f"杂志 h2_index 标题错位: {blocks[it['h2_index']][1]!r} vs {it['orig_title']!r}")

    return anth


def test_legacy_fallbacks_and_edge_cases():
    # 1. 模拟旧期杂志无 magazine_<年>.json 时，验证 H3/H2 回退在大南 216 篇上的高准确率
    entries = htmlview._collect_entries(DANAN_DIR)
    mag_entries = [e for e in entries if e["type"] == "杂志"]
    anth_exact = htmlview._collect_anthology_data(DANAN_DIR, "大南", entries)
    exact_map = {}
    for t in anth_exact["magazine_topics"]:
        for it in t["items"]:
            exact_map[(it["year"], it["h2_index"])] = t["key"]

    hit = 0
    total = 0
    for e in mag_entries:
        yr = e["year"]
        for h2_idx, h2_title, h3_titles in htmlview._split_html_h2_blocks(e["html"]):
            total += 1
            pred = htmlview._classify_magazine_block(h2_title, h3_titles)
            if pred == exact_map[(yr, h2_idx)]:
                hit += 1
    acc = hit / max(total, 1)
    _assert(acc >= 0.95, f"无 JSON 优雅回退准确率偏低: {hit}/{total} ({acc:.1%})")

    # 2. 模拟缺失 raw JSON (从报头提取国名) + crime_special 一年三篇 + 缺失 pool.picked 走 pool.selected
    with tempfile.TemporaryDirectory() as tmp:
        os.makedirs(os.path.join(tmp, "报纸"), exist_ok=True)
        os.makedirs(os.path.join(tmp, "杂志"), exist_ok=True)
        os.makedirs(os.path.join(tmp, "data"), exist_ok=True)

        news_md = (
            "<!-- 数据来源: 测试 | 报告日期: 1850.5.1 -->\n\n"
            "# 《测试公报》\n"
            "国名：测试第一共和国｜都城：新都｜年份：1850\n\n"
            "---\n\n"
            "## 邦交纪要\n\n测试外交正文。\n"
        )
        with open(os.path.join(tmp, "报纸", "报纸_1850.md"), "w", encoding="utf-8") as f:
            f.write(news_md)

        mag_md = (
            "<!-- 数据来源: 测试 | 报告日期: 1850.5.1 -->\n\n"
            "# 《新都月刊》\n"
            "国名：测试第一共和国｜都城：新都｜年份：1850\n\n"
            "卷首语。\n\n"
            "---\n\n"
            "## 码头谋杀大案\n\n### 案件卷宗\n正文。\n\n"
            "## 粮行失窃案\n\n### 案件简报\n正文。\n\n"
            "## 钱庄伪钞案\n\n### 案件简报\n正文。\n"
        )
        with open(os.path.join(tmp, "杂志", "杂志_1850.md"), "w", encoding="utf-8") as f:
            f.write(mag_md)

        with open(os.path.join(tmp, "data", "magazine_1850.json"), "w", encoding="utf-8") as f:
            json.dump({
                "year": 1850,
                "magazine": {
                    "pool": {
                        "selected": ["crime_big", "crime_small_a", "crime_small_b"]
                    }
                }
            }, f, ensure_ascii=False)

        t_entries = htmlview._collect_entries(tmp)
        t_anth = htmlview._collect_anthology_data(tmp, "测试", t_entries)
        _assert(t_anth["year_country"].get("1850") == "测试第一共和国",
                f"报头国号回退失败: {t_anth['year_country']}")
        crime_list = [t for t in t_anth["magazine_topics"] if t["key"] == "crime"]
        _assert(len(crime_list) == 1 and len(crime_list[0]["items"]) == 3,
                f"crime_special 三篇归类异常: {crime_list}")
        sub_tags = [it.get("sub_tag") for it in crime_list[0]["items"]]
        _assert("社会与法专版·头版大案" in sub_tags, f"缺少专版大案 sub_tag: {sub_tags}")

    return hit, total


def _check_js_syntax(js_code, label):
    node = shutil.which("node")
    if node:
        with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as tf:
            tf.write(js_code)
            tpath = tf.name
        try:
            proc = subprocess.run([node, "--check", tpath], capture_output=True, text=True)
            _assert(proc.returncode == 0, f"node --check 失败 ({label}):\n{proc.stderr}")
            return "node --check"
        finally:
            try:
                os.remove(tpath)
            except OSError:
                pass

    # 若无 node，执行基础括号/字符串配对检查
    stack = []
    pairs = {")": "(", "]": "[", "}": "{"}
    in_str = None
    esc_next = False
    for ch in js_code:
        if in_str:
            if esc_next:
                esc_next = False
            elif ch == "\\":
                esc_next = True
            elif ch == in_str:
                in_str = None
            continue
        if ch in ("'", '"', "`"):
            in_str = ch
        elif ch in "([{":
            stack.append(ch)
        elif ch in pairs:
            _assert(stack and stack[-1] == pairs[ch], f"JS 括号不配对 ({label})")
            stack.pop()
    _assert(not stack, f"JS 存在未闭合括号 ({label})")
    return "bracket-check"


def test_generated_html_and_assets():
    index_path = os.path.join(DANAN_DIR, "index.html")
    css_dst = os.path.join(DANAN_DIR, "assets", "anthology_view.css")
    js_dst = os.path.join(DANAN_DIR, "assets", "anthology_view.js")
    _assert(os.path.isfile(index_path), f"缺少生成的阅读页: {index_path}")
    _assert(os.path.isfile(css_dst), f"缺少会话 CSS: {css_dst}")
    _assert(os.path.isfile(js_dst), f"缺少会话 JS: {js_dst}")

    with open(js_dst, encoding="utf-8") as f:
        anth_js = f.read()
    _assert("fetch(" not in anth_js and "XMLHttpRequest" not in anth_js,
            "anthology_view.js 包含非离线网络请求调用")
    js_method_1 = _check_js_syntax(anth_js, "assets/anthology_view.js")

    with open(index_path, encoding="utf-8") as f:
        html_text = f.read()

    _assert("__ANTHOLOGY__" not in html_text, "index.html 残留 __ANTHOLOGY__ 占位符")
    _assert('href="assets/anthology_view.css"' in html_text, "index.html 未引用 anthology_view.css")
    _assert('src="assets/anthology_view.js"' in html_text, "index.html 未引用 anthology_view.js")
    _assert('"合订本"' in html_text, "index.html 页签配置未包含 合订本")

    # 抽取并验证内嵌 const ANTHOLOGY = ...; JSON
    m_anth = re.search(r"const ANTHOLOGY = (\{.*?\});\r?\nconst kinds =", html_text, re.S)
    _assert(m_anth is not None, "未能从 index.html 提取 const ANTHOLOGY JSON")
    parsed_anth = json.loads(m_anth.group(1).replace("<\\/", "</"))
    _assert(len(parsed_anth.get("countries") or []) == 3, "内嵌 ANTHOLOGY.countries 数量不符")
    _assert(len(parsed_anth.get("newspaper_sections") or []) >= 12, "内嵌 ANTHOLOGY.newspaper_sections 偏少")
    _assert(len(parsed_anth.get("magazine_topics") or []) >= 12, "内嵌 ANTHOLOGY.magazine_topics 偏少")

    # 校验最后一个内嵌 <script> 块的语法
    scripts = re.findall(r"<script>(.*?)</script>", html_text, re.S)
    _assert(bool(scripts), "index.html 未找到内嵌 <script> 块")
    js_method_2 = _check_js_syntax(scripts[-1], "index.html inline script")

    return parsed_anth, js_method_1, js_method_2


def main():
    anth = test_danan_anthology_extraction()
    fb_hit, fb_total = test_legacy_fallbacks_and_edge_cases()
    parsed_anth, m1, m2 = test_generated_html_and_assets()

    print("PASS: 合订本全部离线测试通过！")
    print(f"  - 大南历史国号 ({len(anth['countries'])} 个): "
          + ", ".join(f"{c['name']}({c['range_text']})" for c in anth["countries"]))
    print(f"  - 大南报纸板块 ({len(anth['newspaper_sections'])} 个): "
          + ", ".join(f"{s['name']}({len(s['items'])})" for s in anth["newspaper_sections"]))
    print(f"  - 大南杂志专题 ({len(anth['magazine_topics'])} 个): "
          + ", ".join(f"{t['name']}({len(t['items'])})" for t in anth["magazine_topics"]))
    print(f"  - 无 JSON 旧期杂志回退准确率: {fb_hit}/{fb_total} ({fb_hit / max(fb_total, 1):.1%})")
    print(f"  - JS 语法校验方式: anthology_view.js={m1}, inline={m2}")
    print(f"  - 内嵌 ANTHOLOGY 体积: {len(json.dumps(parsed_anth, ensure_ascii=False)) / 1024:.1f} KB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
