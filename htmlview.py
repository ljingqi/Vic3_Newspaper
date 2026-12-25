#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""阅读页生成器 (htmlview.py)
=============================
把 <项目目录>/output/<国名>/ 下的报纸/杂志/电影剧本 Markdown 汇总成一个自包含的
index.html 阅读页:
  - 同一页面内可切换「报纸 / 杂志 / 电影剧本」三种版式(三套 CSS 主题);
  - 同一页面内可按年份切换当期文章;
  - 全部样式与脚本内嵌, 不依赖任何外部资源, 离线双击即可阅读。

用法:
  python htmlview.py rebuild                迁移存量 md 并按会话生成阅读页
  python htmlview.py rebuild 古巴           只处理指定会话文件夹(可多个)

目录约定 (写入/迁移后):
  output/<国名>/报纸/报纸_<年份>.md   + 由本模块生成 index.html
  output/<国名>/杂志/杂志_<年份>.md
  output/<国名>/电影剧本/电影剧本_<年份>.md
  output/<国名>/data/               原始数据, 保持不动
"""

import datetime
import hashlib
import html
import json
import os
import re
import shutil
import sys
import threading
import time

import numpy as np

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
KINDS = ("封档总评", "报纸", "杂志", "电影剧本")
FILE_RE = re.compile(r"^(报纸|杂志|电影剧本)_(\d{4})\.md$")
EPILOGUE_FILE_RE = re.compile(r"^.+_封档总评_(\d{4})_(\d{4})\.md$")


def _journal_dir():
    """读取 config.json 的 journal_dir, 缺省用仓库内 output。"""
    try:
        with open(os.path.join(SCRIPT_DIR, "config.json"), encoding="utf-8") as f:
            cfg = json.load(f)
        d = (cfg.get("journal_dir") or "").strip()
        if d:
            return os.path.normpath(d)
    except Exception:
        pass
    return os.path.join(SCRIPT_DIR, "output")


# ---------------------------------------------------------------------------
# Markdown → HTML (覆盖现有输出实际用到的语法子集)
# ---------------------------------------------------------------------------


def _stock_scope_text(c):
    """企业经营范围描述 (与 journal._company_scope_text 同口径, htmlview 自持以免
    循环依赖): 跨州资产时按州分组输出, 否则回退「家乡州，主营行业」。"""
    home = c.get("state") or "未知州"
    ind = c.get("industries") or "未知行业"
    assets = c.get("assets") or []
    by_state = {}
    order = []
    for a in assets:
        st = a.get("state")
        good = (a.get("zh") or a.get("good") or "").strip()
        if not st or not good:
            continue
        goods = by_state.get(st)
        if goods is None:
            goods = by_state[st] = []
            order.append(st)
        if good not in goods:
            goods.append(good)
    if len(order) <= 1:
        return f"{home}，主营{ind}"
    if home in order:
        order.remove(home)
        order.insert(0, home)
    clauses = [f"在{st}主营{'、'.join(by_state[st])}产销" for st in order]
    return "；".join(clauses)


def _inline(text):
    """行内语法: 先转义 HTML, 再处理粗体/斜体/行内代码。"""
    t = html.escape(text)
    t = re.sub(r"\*\*\*(.+?)\*\*\*", r"<strong><em>\1</em></strong>", t)
    t = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", t)
    t = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"<em>\1</em>", t)
    t = re.sub(r"`([^`\n]+)`", r"<code>\1</code>", t)
    return t


def _is_table_row(ln):
    s = ln.strip()
    return s.startswith("|") and s.endswith("|")


def _render_table(rows):
    parsed = [[c.strip() for c in r.strip().strip("|").split("|")] for r in rows]
    if len(parsed) < 2:
        return ""
    sep = parsed[1]
    if all(re.fullmatch(r"\s*:?-{1,}:?\s*", c) for c in sep):
        header, body = parsed[0], parsed[2:]
    else:
        header, body = parsed[0], parsed[1:]
    ncol = max(len(header), max((len(r) for r in body), default=0))

    def row_html(cells, tag):
        cells = list(cells) + [""] * (ncol - len(cells))
        return "<tr>" + "".join(f"<{tag}>{_inline(c)}</{tag}>" for c in cells) + "</tr>"

    out = ["<table>"]
    out.append("<thead>" + row_html(header, "th") + "</thead>")
    out.append("<tbody>" + "".join(row_html(r, "td") for r in body) + "</tbody>")
    out.append("</table>")
    return "\n".join(out)


def _is_ul(ln):
    return bool(re.match(r"^\s*[-*]\s+", ln))


def _is_ol(ln):
    return bool(re.match(r"^\s*\d+[.)]\s+", ln))


# 报头元信息行与板块回显短条 (与 journal._is_section_meta_echo_line 同口径):
# 阅读页顶部已由 .pub-banner 统一呈现期号/出版日期/出版地, md 中面向独立阅读
# 保留的报头第 2 行及模型回显的抬头/干支日期短条不在 HTML 正文重复展示。
_MD_HEADER_INFO_RE = re.compile(
    r"^\*{0,2}(?:\*{0,2}国名[：:]\*{0,2}\s*)?[^｜|\n]{1,36}\s*[｜|]\s*"
    r"\*{0,2}都城[：:]\*{0,2}\s*[^｜|\n]{1,24}\s*[｜|]\s*"
    r"(?:\*{0,2}政体[：:]\*{0,2}\s*[^｜|\n]{1,24}\s*[｜|]\s*)?"
    r"\*{0,2}年份[：:]\*{0,2}\s*\d{4}年?"
    r"(?:\s*[（(][^）)\n]{1,16}[）)])?"
    r"(?:[\s　｜|]+岁次[^\s。！？；，,\n]{2,10})?\*{0,2}\s*$"
)
_MD_HEADER_BARE_RE = re.compile(
    r"^\*{0,2}[^｜|。！？；，,\n]{1,36}\s*[｜|]\s*"
    r"[^｜|。！？；，,\n]{1,24}\s*[｜|]\s*"
    r"(?:\*{0,2}年份[：:]\*{0,2}\s*)?\d{4}年?"
    r"(?:\s*[（(][^）)\n]{1,16}[）)])?"
    r"(?:[\s　｜|]+岁次[^\s。！？；，,\n]{2,10})?\*{0,2}\s*$"
)
_MD_GANZHI_DATELINE_RE = re.compile(
    r"^\*{0,2}岁次[甲乙丙丁戊己庚辛壬癸][子丑寅卯辰巳午未申酉戌亥]年?"
    r"(?:\s*[（(][^）)\n]{1,14}[）)])?"
    r"(?:\s*[正冬腊一二三四五六七八九十\d]{1,3}月[初十廿卅一二三四五六七八九\d]{1,3}日)"
    r"(?:"
    r"\s*[｜|·・]\s*[^。！？\n]{1,36}"
    r"|\s*[，,｜|　 ]\s*西历\s*\d{4}年\d{1,2}月\d{1,2}日"
    r"|\s*[　 ]+[^，。！？\n]{1,20}(?:刊行|出版|印行|发刊|报馆|邸报|官报|公报)"
    r"){0,3}[。.]?\*{0,2}\s*$"
)
_MD_SECTION_META_TAG_RE = re.compile(
    r"^(?:\*{1,2}|[^。！？\n]{0,36}[\s　｜|])*"
    r"\*{0,2}【(?:本栏要旨|本期采写材料|本篇板块)】"
)


def _is_md_meta_echo_line(line):
    s = (line or "").strip()
    if not s:
        return False
    return bool(
        _MD_HEADER_INFO_RE.match(s)
        or _MD_HEADER_BARE_RE.match(s)
        or _MD_GANZHI_DATELINE_RE.match(s)
        or _MD_SECTION_META_TAG_RE.match(s)
    )


_MD_MOTTO_LINE_RE = re.compile(r"^\*{0,2}国家格言\s*[：:]\s*(.+?)\*{0,2}\s*$")


def _render_motto_html(motto_text):
    """将格言文本渲染为报头/刊头格言眉条（不含「国家格言：」字样）。"""
    raw = (motto_text or "").strip().strip("*").strip()
    if not raw:
        return ""
    parts = [p.strip() for p in re.split(r"\s*[·・]\s*", raw) if p.strip()]
    if not parts:
        return ""
    inner = '<span class="motto-sep">·</span>'.join(html.escape(p) for p in parts)
    return f'<div class="masthead-motto"><span class="motto-words">{inner}</span></div>'


_NP_TITLE_PREFIX_RE = re.compile(
    r"^(读者来信与争鸣|读者来信|读者来函|读者投书|民情投书|来函照登|"
    r"本报访问|本报专访|民生访谈|乡里访谈|民生一线|人民生活|民间专访|"
    r"富室访问|富户见闻|富室纪闻|邻里富户|殷实之家访问|殷实之家|先富观察|邻里观察|"
    r"本报评论|本社时评|主编评论|社论|社评)\s*[：:｜|]\s*(.+)$"
)
_NP_LETTER_SUB_RE = re.compile(
    r"^(?:(?:[（(][一二三四五六七八九十]+[）)]|第[一二三四五六七八九十]+|[一二三四五六七八九十]+[、.．])\s*)?"
    r"(?:跨期回响与追问|时局初评|政局新法与政坛风闻反响|国际思潮与政局新法反响|"
    r"物价、税负与灶台生计|地方公用与民情建言|市况商情与小股东议论|市况商情与商贾议论)"
    r"(?:\s*[—\-：:｜|].*)?$"
)


_NP_LETTERS_H2_RE = re.compile(r"^(?:读者来信|读者来函|来函照登|读者投书|民情投书)")
_TRANSCRIPT_LINE_RE = re.compile(
    r"^(?:\*\*第\d+[询轮]|问[：:（(]|\*\*问[：:（(]|主审[：:]|\*\*主审[：:]|"
    r"答[：:（(]|\*\*答[：:（(]|笔录附记[：:]|\*笔录附记[：:]|堂录附记[：:]|\*堂录附记[：:]|"
    r"[\u4e00-\u9fff]{2,8}[：:])"
)


def md_to_html(text, is_newspaper=False):
    """整篇 Markdown → HTML 片段 (不含 <html> 外壳)。
    is_newspaper=True 时按 --- 分块兜底规范存量报纸标题层级:
    每块仅首个 h2 作为一级板块标题, 同块后续 h2 自动降为 h3, 并拆分「板块名：/｜副标题」。"""
    lines = text.split("\n")
    out = []
    last_h2 = ""
    block_has_h2 = False
    seen_letters_h2 = False
    i, n = 0, len(lines)
    while i < n:
        ln = lines[i]
        s = ln.strip()
        m_chart = re.fullmatch(r"<!--CHART\s+([a-z_]+)\s*-->", s)
        if m_chart:
            out.append(f'<div class="chart" data-chart="'
                       f'{html.escape(m_chart.group(1))}"></div>')
            i += 1
            continue
        if not s or s.startswith("<!--"):
            i += 1
            continue
        if s.startswith("```"):
            # 跳过模型偶发泄露的围栏代码块 (如 ```json ... ```), 保障存量成稿阅读页洁净
            i += 1
            while i < n and not lines[i].strip().startswith("```"):
                i += 1
            if i < n:
                i += 1
            continue
        if re.fullmatch(r"-{3,}", s):
            out.append("<hr>")
            block_has_h2 = False
            i += 1
            continue
        m = re.match(r"^(#{1,6})\s+(.*)$", ln)
        if m:
            level = len(m.group(1))
            htxt = m.group(2).strip()
            # 清理「## 【本篇板块】邦交纪要」前缀; 若紧随同名板块标题则去重跳过
            m_tag = re.match(r"^【(?:本篇板块|本栏要旨|本期采写材料)】\s*(.*)$", htxt)
            if m_tag:
                htxt = m_tag.group(1).strip()
                if not htxt or (level == 2 and htxt == last_h2):
                    i += 1
                    continue
            if is_newspaper:
                if level == 2:
                    if block_has_h2:
                        level = 3
                    elif _NP_LETTER_SUB_RE.match(htxt):
                        if not seen_letters_h2:
                            out.append("<h2>来函照登</h2>")
                            last_h2 = "来函照登"
                            seen_letters_h2 = True
                        block_has_h2 = True
                        level = 3
                    else:
                        m_pre = _NP_TITLE_PREFIX_RE.match(htxt)
                        if m_pre:
                            p_title = m_pre.group(1).strip()
                            p_sub = m_pre.group(2).strip()
                            is_dup_let = bool(_NP_LETTERS_H2_RE.match(p_title) and seen_letters_h2)
                            if p_title != last_h2 and not is_dup_let:
                                out.append(f"<h2>{_inline(p_title)}</h2>")
                                last_h2 = p_title
                                if _NP_LETTERS_H2_RE.match(p_title):
                                    seen_letters_h2 = True
                            block_has_h2 = True
                            if p_sub:
                                out.append(f"<h3>{_inline(p_sub)}</h3>")
                            i += 1
                            continue
                elif level == 3 and not block_has_h2 and _NP_LETTER_SUB_RE.match(htxt):
                    if not seen_letters_h2:
                        out.append("<h2>来函照登</h2>")
                        last_h2 = "来函照登"
                        seen_letters_h2 = True
                    block_has_h2 = True
            cls = ' class="masthead"' if level == 1 else ""
            out.append(f"<h{level}{cls}>{_inline(htxt)}</h{level}>")
            if level == 2:
                last_h2 = htxt
                block_has_h2 = True
                if _NP_LETTERS_H2_RE.match(htxt):
                    seen_letters_h2 = True
            i += 1
            continue
        if _is_table_row(ln):
            rows = []
            while i < n and _is_table_row(lines[i]):
                rows.append(lines[i])
                i += 1
            out.append(_render_table(rows))
            continue
        if _is_ul(ln):
            items = []
            while i < n and _is_ul(lines[i]):
                items.append(re.sub(r"^\s*[-*]\s+", "", lines[i]).strip())
                i += 1
            out.append("<ul>" + "".join(f"<li>{_inline(x)}</li>" for x in items) + "</ul>")
            continue
        if _is_ol(ln):
            items = []
            while i < n and _is_ol(lines[i]):
                items.append(re.sub(r"^\s*\d+[.)]\s+", "", lines[i]).strip())
                i += 1
            out.append("<ol>" + "".join(f"<li>{_inline(x)}</li>" for x in items) + "</ol>")
            continue
        if s.startswith(">"):
            quotes = []
            while i < n and lines[i].strip().startswith(">"):
                quotes.append(re.sub(r"^\s*>\s?", "", lines[i]))
                i += 1
            body = _inline(" ".join(q.strip() for q in quotes))
            out.append(f"<blockquote>{body}</blockquote>")
            continue
        if _is_md_meta_echo_line(s):
            i += 1
            continue
        m_motto = _MD_MOTTO_LINE_RE.match(s)
        if m_motto:
            motto_html = _render_motto_html(m_motto.group(1))
            if motto_html:
                out.append(motto_html)
            i += 1
            continue
        # 普通段落: 收集连续非空行, 直至遇到其它块级语法
        para = []
        raw_para = []
        while i < n:
            raw_ln = lines[i]
            s2 = raw_ln.strip()
            if (not s2 or s2.startswith("<!--") or s2.startswith("```")
                    or s2.startswith("#") or re.fullmatch(r"-{3,}", s2)
                    or _is_table_row(s2) or _is_ul(s2) or _is_ol(s2)
                    or s2.startswith(">")
                    or _is_md_meta_echo_line(s2)
                    or _MD_MOTTO_LINE_RE.match(s2)):
                break
            para.append(s2)
            raw_para.append(raw_ln)
            i += 1
        if not para:
            # 空段落(如单独一行的 "###")会阻塞外层循环, 直接跳过该行
            i += 1
            continue
        text_p = " ".join(para)
        if len(para) == 1 and _is_md_meta_echo_line(text_p):
            continue
        # 记者署名行 (*本报记者 xxx* / *本刊记者 xxx*): 右对齐楷体署名条, 不做首行缩进
        if (len(para) == 1
                and re.fullmatch(r"\*(?:本[报刊]记者|本[报刊]访员|本[报刊]通讯员|特派记者|本[报刊]特派)[^*\n]{1,36}\*", text_p.strip())):
            out.append(f'<p class="byline">{_inline(text_p)}</p>')
            continue
        # 支持 Markdown 双空格硬换行及侦讯/法庭笔录问答逐行分行
        has_breaks = len(para) > 1 and any(
            raw_para[k].endswith("  ")
            or _TRANSCRIPT_LINE_RE.match(para[k])
            or _TRANSCRIPT_LINE_RE.match(para[k + 1])
            for k in range(len(para) - 1)
        )
        if has_breaks:
            parts = []
            for k, seg in enumerate(para):
                parts.append(_inline(seg))
                if k < len(para) - 1:
                    if (raw_para[k].endswith("  ")
                            or _TRANSCRIPT_LINE_RE.match(para[k])
                            or _TRANSCRIPT_LINE_RE.match(para[k + 1])):
                        parts.append("<br>")
                    else:
                        parts.append(" ")
            out.append(f"<p>{''.join(parts)}</p>")
        else:
            out.append(f"<p>{_inline(text_p)}</p>")
    return "\n".join(out)


# ---------------------------------------------------------------------------
# 会话阅读页 (index.html)
# ---------------------------------------------------------------------------

TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
:root{
  --paper:#fbf6e9; --paper-edge:#d9cba8; --ink:#2a2118; --ink-soft:#5a4b32;
  --rule:#b7a67e; --accent:#8a3b22; --bar:#262016; --bar-ink:#f0e6d2; --gold:#c8a24a;
  --page-bg:#e9e0cb; --card-bg:#f3ecd8; --th-bg:#efe6cd; --mag-accent:#1f3a5f; --mag-sub:#33506e;
  --body-size:19px;
}
body.theme-dark{
  --paper:#262119; --paper-edge:#443929; --ink:#e7dec9; --ink-soft:#b5a788;
  --rule:#66573e; --accent:#df8962; --bar:#17130e; --bar-ink:#ede3cc; --gold:#d4ae55;
  --page-bg:#1a1611; --card-bg:#2f2920; --th-bg:#332c22; --mag-accent:#8ab4e3; --mag-sub:#a7c5e4;
}
*{box-sizing:border-box;margin:0;padding:0}
html,body{min-height:100%}
body{font-family:"Songti SC","Noto Serif CJK SC","Source Han Serif SC","SimSun",serif;background:var(--page-bg);color:var(--ink);transition:background .2s,color .2s}
/* 顶部极细阅读进度条 & 非正文 UI 均禁用文本选中, 确保全文复制(Ctrl+A/拖选)只复制报纸/杂志正文 */
#read-progress{position:fixed;top:0;left:0;height:2.5px;width:0;background:linear-gradient(90deg,var(--gold),var(--accent));z-index:45;pointer-events:none;transition:width .08s linear;user-select:none;-webkit-user-select:none}
#toolbar,#toc,#back-top,.map-tip,.candle-tip,.stock-btns,.macro-btns,.chart svg text,.news-photo{user-select:none;-webkit-user-select:none;-moz-user-select:none}
#toolbar{position:sticky;top:0;z-index:20;display:flex;flex-wrap:wrap;align-items:center;gap:8px 12px;padding:10px 18px;background:var(--bar);color:var(--bar-ink);box-shadow:0 2px 10px rgba(30,22,8,.35)}
#toolbar .session{font-weight:700;letter-spacing:2px;font-size:17px}
#tabs{display:flex;gap:6px}
#tabs button,#toolbar button.nav-btn{font:inherit;padding:5px 13px;border:1px solid #8f7d55;background:#3a3121;color:var(--bar-ink);border-radius:5px;cursor:pointer;transition:background .15s,border-color .15s,opacity .15s}
#tabs button:hover,#toolbar button.nav-btn:hover:not(:disabled){border-color:var(--gold);background:#4a3f2b}
#toolbar button.nav-btn:disabled{opacity:.42;cursor:not-allowed}
#tabs button.active,#toolbar button.nav-btn.active{background:var(--gold);border-color:var(--gold);color:#211a0c;font-weight:700}
#toolbar select{font:inherit;padding:5px 8px;border-radius:5px;background:#f6efdd;color:#2a2118;border:1px solid #8f7d55}
.years{margin-left:auto;display:flex;gap:6px;align-items:center;flex-wrap:wrap}
.reader-tools{display:inline-flex;gap:4px;align-items:center;margin-left:4px;padding-left:8px;border-left:1px solid rgba(200,162,74,.35)}
.reader-tools button.nav-btn{padding:4px 9px;font-size:13px}
#stage{max-width:880px;margin:28px auto 34px;padding:0 14px;transition:max-width .18s}
.paper{background:var(--paper);background-image:radial-gradient(ellipse at 50% 0%,rgba(255,250,235,.45),transparent 65%);border:1px solid var(--paper-edge);box-shadow:0 6px 24px rgba(60,45,20,.18),inset 0 0 36px rgba(155,130,85,.08);padding:38px 48px 48px;border-radius:2px}
body.theme-dark .paper{background-image:radial-gradient(ellipse at 50% 0%,rgba(212,174,85,.05),transparent 65%);box-shadow:0 8px 28px rgba(0,0,0,.5),inset 0 0 28px rgba(0,0,0,.2)}
.empty{color:#8a7a55;text-align:center;padding:60px 0}
p{line-height:2.05;text-align:justify;margin:0 0 14px;font-size:var(--body-size)}
strong{font-weight:700}
em{font-style:italic}
hr{border:none;border-top:1px solid var(--rule);margin:26px 0;position:relative;overflow:visible;height:0}
.view-newspaper hr::after,.view-magazine hr::after{content:"✦";position:absolute;left:50%;top:-10px;transform:translateX(-50%);background:var(--paper);padding:0 10px;color:var(--rule);font-size:12px;line-height:1.6}
table{border-collapse:collapse;margin:16px auto 18px;font-size:15px;max-width:100%}
th,td{border:1px solid #b9a883;padding:7px 12px;text-align:center}
body.theme-dark th,body.theme-dark td{border-color:#5a4d37}
th{background:var(--th-bg);font-weight:700}
ul,ol{margin:0 0 14px;padding-left:2em;line-height:2;font-size:var(--body-size)}
li{margin-bottom:4px}
blockquote{margin:0 0 14px;padding:10px 18px;border-left:4px solid var(--gold);background:var(--card-bg);color:var(--ink-soft)}
code{background:var(--th-bg);border-radius:3px;padding:1px 5px;font-family:Consolas,monospace;font-size:.9em}
/* 报头/刊头国家格言眉条 */
.masthead-motto{text-align:center;line-height:1.5}
.masthead-motto .motto-words{display:inline-flex;align-items:center;justify-content:center;flex-wrap:wrap}
.masthead-motto .motto-sep{display:inline-block;margin:0 10px;color:var(--gold);font-weight:700;opacity:.9}
.view-newspaper .masthead-motto{font-family:"STKaiti","KaiTi","SimSun",serif;font-size:15px;letter-spacing:4px;color:var(--ink-soft);padding:6px 12px 7px;margin:-4px 0 8px;border-bottom:1px solid var(--rule)}
.view-newspaper .masthead-motto .motto-words::before,.view-newspaper .masthead-motto .motto-words::after{content:"—";color:var(--rule);margin:0 10px;letter-spacing:0;font-weight:400}
body.theme-dark .view-newspaper .masthead-motto{color:var(--ink-soft);border-bottom-color:var(--rule)}
body.theme-dark .masthead-motto .motto-sep{color:var(--gold)}
.view-magazine .masthead-motto{font-family:"STKaiti","KaiTi","SimSun",serif;font-size:14.5px;letter-spacing:4.5px;color:var(--mag-sub);padding:4px 10px 6px;margin:2px 0 4px}
body.theme-dark .view-magazine .masthead-motto{color:var(--mag-sub)}
/* 报头/刊头出版日期与期号眉栏 */
.pub-banner{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:6px 14px;font-size:13.5px;letter-spacing:1.2px;color:var(--ink-soft);font-variant-numeric:tabular-nums}
.pub-banner .pub-issue{font-weight:700;color:var(--ink)}
.pub-banner .pub-date{text-align:center;flex:1 1 auto}
.pub-banner .pub-place{text-align:right}
.view-newspaper .pub-banner{border-bottom:1px solid #3a2c16;padding:6px 4px 8px;margin:-4px 0 18px}
body.theme-dark .view-newspaper .pub-banner{border-bottom-color:var(--rule)}
.view-magazine .pub-banner{justify-content:center;gap:8px 18px;border-top:1px solid var(--gold);border-bottom:2px solid var(--mag-accent);padding:7px 10px;margin:8px 0 20px;color:var(--mag-sub)}
.view-magazine .pub-banner .pub-date{flex:0 1 auto}
.view-magazine .pub-banner .pub-issue{color:var(--mag-accent)}
.view-magazine .pub-banner .pub-sep{color:var(--gold);opacity:.85}
/* 记者署名条 */
.paper p.byline{text-indent:0;text-align:right;font-family:"STKaiti","KaiTi",serif;font-size:14.5px;color:var(--ink-soft);margin:-6px 0 14px;letter-spacing:1px}
/* 杂志卷首语精排卡 */
.view-magazine .mag-editorial{background:var(--card-bg);border-left:4px solid var(--gold);border-top:1px solid var(--paper-edge);border-bottom:1px solid var(--paper-edge);padding:16px 22px 10px;margin:0 0 22px;border-radius:2px}
.view-magazine .mag-editorial p{font-size:calc(var(--body-size) - 0.5px);line-height:2;color:var(--ink)}
.view-magazine .mag-editorial p:last-child{margin-bottom:4px}
/* 读者来信复古信笺框 & 广告古典双线报栏框 */
.view-newspaper .section-letters-box{background:var(--card-bg);border:1px solid var(--paper-edge);border-left:4px double var(--accent);padding:18px 24px 12px;margin:14px 0 8px;border-radius:2px}
.view-newspaper .section-letters-box p{text-indent:2em;font-size:calc(var(--body-size) - 0.5px)}
.view-newspaper .section-ads-box{border:3px double var(--rule);background:rgba(200,162,74,.05);padding:16px 22px 10px;margin:14px 0 8px;border-radius:2px}
.view-newspaper .section-ads-box p{text-indent:0;font-size:calc(var(--body-size) - 1px);line-height:1.95}
.chart{margin:18px 0 22px}
.chart-hint{color:#8a7a55;text-align:center;font-size:14px;padding:18px 0;border:1px dashed #c9b98f;border-radius:4px}
.chart-title{font-weight:700;color:var(--accent);margin:0 0 4px;font-size:15px}
.chart-sub{color:var(--ink-soft);font-size:12px;margin:0 0 8px}
.chart svg{display:block;margin:0 auto;max-width:100%;height:auto}
.chart svg text{font-family:inherit;fill:var(--ink-soft)}
.chart svg text.val{fill:var(--ink);font-size:10px}
.chart svg text.axis{font-size:11px}
.chart svg text.legend{font-size:12px;font-weight:700}
/* 社论疆域图 (服务端 matplotlib 渲染, 内嵌 SVG) */
.map-figure{margin:18px 0 22px;text-align:center}
.map-figure .map-caption{font-weight:700;color:var(--accent);margin:0 0 6px;font-size:15px}
.map-figure svg{display:block;margin:0 auto;max-width:100%;height:auto;border:1px solid #d9cba8;border-radius:4px;background:#fbf6e9}
.map-figure svg [id^="STATE_"]{cursor:pointer;transition:filter .12s}
.map-figure svg [id^="STATE_"]:hover{filter:brightness(1.12)}
.map-tip{position:fixed;z-index:50;pointer-events:none;min-width:190px;max-width:260px;background:rgba(38,32,22,.96);color:#f0e6d2;font-size:13px;line-height:1.65;padding:10px 12px;border-radius:6px;box-shadow:0 3px 12px rgba(20,14,4,.45);text-align:left;display:none}
.map-tip b{color:var(--gold);font-size:14px}
.map-tip .tip-row{display:flex;justify-content:space-between;gap:10px}
.map-tip .tip-row span:last-child{color:#e8d9a8}
.map-tip .tip-pies{display:flex;gap:10px;margin-top:8px}
.map-tip .tip-pie{text-align:center;font-size:11px;color:#cbbf9c}
.map-tip .tip-pie svg{display:block;margin:0 auto 2px}
.map-tip .pie-legend{font-size:10.5px;color:#d8cdab;line-height:1.5;margin-top:2px}
/* 个股行情图宿主: TradingView Lightweight Charts 月K */
.stock-chart{position:relative;margin:0 0 16px}
.chart svg .grid{stroke:#d8cba7;stroke-width:1}

/* 股市板块: 指数置顶 + 个股按钮切换 + 涨跌图例 (颜色随国家约定翻转) */
.stock-head{display:flex;align-items:baseline;gap:10px;margin:0 0 6px}
.stock-head .chart-title{margin:0}
.stock-legend{font-size:12px;color:var(--ink-soft);display:inline-flex;align-items:center;gap:5px;margin-left:auto}
.stock-legend i{width:11px;height:11px;border-radius:2px;display:inline-block;border:1px solid rgba(0,0,0,.18)}
.stock-chart.stock-exchange{margin:0 0 14px}
.stock-chart.stock-exchange .chart-title{margin:0 0 4px}
/* 月K行情图 (TradingView Lightweight Charts, canvas): 宿主固定高度, 宽度撑满 */
.lw-chart{display:block}
.lw-host{width:100%;height:460px}
.lw-host .tv-lightweight-charts{width:100%}
.lw-host table{margin:0;border-collapse:separate;max-width:none}
.lw-host th,.lw-host td{border:none;padding:0;background:transparent;text-align:left}
.lw-legend{display:flex;flex-wrap:wrap;align-items:baseline;gap:4px 12px;font-size:12.5px;color:var(--ink-soft);margin:0 0 6px}
.lw-legend .lw-period{color:var(--accent);font-weight:700}
.lw-legend .lw-quote{font-variant-numeric:tabular-nums}
.lw-legend .lw-ma{display:inline-flex;align-items:center;gap:5px;margin-left:auto}
.lw-legend .lw-ma i{width:11px;height:3px;border-radius:1px;display:inline-block;margin-left:6px}
.chg-badge{font-size:12px;font-weight:700;margin-left:6px}
.chg-up{color:var(--up,#1e7d46)}
.chg-down{color:var(--down,#b03a2e)}
.stock-btns{display:flex;flex-wrap:wrap;gap:6px;margin:0 0 10px}
.stock-btn{font:inherit;padding:4px 12px;border:1px solid #c4b58c;background:#f3ecd8;color:var(--ink);border-radius:14px;cursor:pointer;font-size:13px;line-height:1.5}
.stock-btn:hover{border-color:var(--accent)}
.stock-btn.active{background:var(--accent);border-color:var(--accent);color:#fdf8ea;font-weight:700}
.stock-btn .chg{font-weight:700;margin-left:5px}
.stock-btn .chg.new{color:#9a8a5f}
.stock-pane .stock-chart{margin:0}

/* 社论宏观经济图: 指标按钮 + 单图窗格 (v2, 字小看不清 → 仿股票交互) */
.macro-head{display:flex;align-items:baseline;gap:10px;margin:0 0 6px}
.macro-head .chart-title{margin:0}
.macro-last{font-weight:700;margin-left:5px;color:var(--ink-soft)}
.macro-pane .chart-title{margin:0 0 6px}
.macro-pane svg text.val{font-size:13px}
.macro-pane svg text.axis{font-size:13px}
.macro-pane svg .grid{stroke:#d8cba7;stroke-width:1}

/* 报纸版式 */
.view-newspaper .masthead{font-family:"STKaiti","KaiTi","SimSun",serif;text-align:center;font-size:42px;letter-spacing:8px;font-weight:700;border-top:3px double #3a2c16;border-bottom:3px double #3a2c16;padding:16px 0 12px;margin:0 0 12px}
.view-newspaper h2{font-family:"STKaiti","KaiTi",serif;text-align:center;font-size:24px;font-weight:700;color:var(--accent);margin:30px 0 12px;letter-spacing:3px;clear:both}
.view-newspaper hr{clear:both}
.view-newspaper h3{font-size:18px;color:var(--ink);margin:20px 0 8px}
.view-newspaper p{text-indent:2em}
.view-newspaper .news-photo{background:var(--card-bg);border:3px double var(--rule);padding:8px 8px 6px;box-shadow:0 2px 8px rgba(42,33,24,.10);text-align:center;break-inside:avoid}
.view-newspaper .news-photo img{display:block;width:100%;height:auto;max-height:360px;object-fit:cover;border:1px solid var(--paper-edge);filter:grayscale(100%) sepia(16%) contrast(1.06)}
body.theme-dark .view-newspaper .news-photo img{filter:grayscale(100%) sepia(14%) contrast(1.02) brightness(.88)}
.view-newspaper .news-photo figcaption{margin-top:6px;font-family:"STKaiti","KaiTi","SimSun",serif;font-size:13.5px;line-height:1.5;color:var(--ink-soft);letter-spacing:.6px;text-indent:0}
.view-newspaper .news-photo-wide{max-width:76%;margin:18px auto 20px}
.view-newspaper .news-photo-side{float:right;width:44%;margin:6px 0 14px 22px}
.view-newspaper .news-photo-side img{max-height:270px}

/* 杂志版式 */
.view-magazine .masthead{font-family:"STXingkai","KaiTi","SimSun",serif;text-align:center;font-size:36px;letter-spacing:6px;color:var(--mag-accent);margin:0 0 6px;font-weight:700}
.view-magazine h2{font-size:25px;color:var(--mag-accent);margin:32px 0 12px;padding-left:12px;border-left:5px solid var(--gold)}
.view-magazine h3{font-size:18px;color:var(--mag-sub);margin:22px 0 8px}
.view-magazine p{line-height:2.1}

/* 电影梗概版式 (.script-wrap.synopsis-mode) */
.view-movie .masthead{font-family:"STKaiti","KaiTi","SimSun",serif;text-align:center;font-size:40px;letter-spacing:8px;color:#3c2a1a;margin:0 0 6px;font-weight:700}
.view-movie h2{font-size:26px;color:#4a3220;margin:34px 0 12px;padding-left:12px;border-left:5px solid #b08d57}
.view-movie h3{font-size:18px;color:#5c4630;margin:22px 0 8px}
.view-movie p{line-height:2.1;text-indent:2em}
.view-movie ul,.view-movie ol{margin:12px 0 12px 2em}
.view-movie .script-wrap{--script-accent:#7a2e2e;--script-slug-bg:#f1eadc;max-width:780px;margin:0 auto}
.view-movie .script-wrap[data-medium="silent"]{--script-accent:#2f2d2a;--script-slug-bg:#e9e5dc}
.view-movie .script-wrap[data-medium="sound"]{--script-accent:#224466;--script-slug-bg:#eaeff4}
.view-movie .script-wrap p{text-indent:0;line-height:1.9}
.view-movie .script-wrap.synopsis-mode p.synopsis-para{text-indent:2em;line-height:2.05;margin:12px 0;color:#26201a}
.view-movie .script-header-card{border:1px solid rgba(0,0,0,.14);border-left:4px solid var(--script-accent);background:var(--script-slug-bg);padding:12px 16px;margin:14px 0 22px;font-size:14.5px;line-height:1.85;border-radius:3px}
.view-movie .script-header-card p{margin:2px 0}
.view-movie .script-cast-box{background:rgba(0,0,0,.025);border:1px solid rgba(0,0,0,.09);padding:10px 16px 12px;margin:0 0 24px;border-radius:3px}
.view-movie .script-cast-box h2{font-size:19px;margin:0 0 8px;padding-left:10px;border-left:4px solid var(--script-accent);color:var(--script-accent)}
.view-movie .script-cast-box ul{margin:4px 0 0 1.4em}
.view-movie .script-cast-box li{margin:5px 0;line-height:1.8}
.view-movie .script-act{text-align:center;font-size:23px;letter-spacing:.14em;border:none;border-top:1px solid rgba(0,0,0,.18);border-bottom:1px solid rgba(0,0,0,.18);padding:9px 0;margin:34px 0 16px;color:var(--script-accent)}
.view-movie .script-intertitle{margin:18px 34px;padding:14px 20px;background:#1b1917;color:#f4efe6;border:3px double #b9a98b;text-align:center;font-family:"Songti SC","SimSun",serif;letter-spacing:.08em;border-radius:2px}
.view-movie .script-intertitle blockquote{margin:0;padding:0;border:none;background:none;color:inherit;font-style:normal}
.view-movie .script-end{text-align:center;letter-spacing:.2em;color:#6b655c;margin:28px 0 6px;font-style:italic}

/* 左侧可折叠本期目录 (TOC) 浮动导览 + 回到顶部按钮 */
#toc-btn[hidden]{display:none}
#toc{position:fixed;top:62px;left:14px;width:214px;max-height:calc(100vh - 86px);overflow:auto;background:var(--paper);border:1px solid var(--paper-edge);border-radius:5px;box-shadow:0 8px 24px rgba(60,45,20,.24);padding:14px 12px 16px;z-index:30;font-size:13px;line-height:1.65}
#toc.hidden{display:none}
#toc .t-title{font-family:"STKaiti","KaiTi",serif;font-size:17px;font-weight:700;color:var(--accent);letter-spacing:2px;border-bottom:2px double var(--rule);padding-bottom:5px;margin:0 0 8px;text-align:center}
#toc .t-close{position:absolute;top:6px;right:8px;border:none;background:none;font-size:14px;color:var(--ink-soft);cursor:pointer;line-height:1;padding:2px 4px}
#toc .t-close:hover{color:var(--accent)}
#toc ul{list-style:none;margin:0;padding:0;font-size:13px;line-height:1.55}
#toc li{margin:2px 0}
#toc a{display:block;padding:4px 7px;border-radius:3px;color:var(--ink);text-decoration:none;border-left:2px solid transparent;transition:background .12s,color .12s,border-color .12s}
#toc a:hover{background:var(--card-bg);color:var(--accent)}
#toc a.active{background:var(--card-bg);color:var(--accent);border-left-color:var(--gold);font-weight:700}
#toc li.toc-sub a{padding-left:18px;font-size:12px;color:var(--ink-soft)}
#back-top{position:fixed;right:20px;bottom:22px;z-index:25;width:38px;height:38px;border-radius:50%;border:1px solid var(--gold);background:var(--bar);color:var(--bar-ink);font-size:16px;cursor:pointer;box-shadow:0 3px 12px rgba(20,14,4,.35);opacity:0;pointer-events:none;transition:opacity .2s,transform .2s}
#back-top.show{opacity:.9;pointer-events:auto}
#back-top:hover{opacity:1;transform:translateY(-2px);background:var(--gold);color:#211a0c}

/* 正文列布局防重叠: 开启本期目录时居中且不重叠 */
@media (min-width:1240px){
  body.toc-open #stage{max-width:min(880px, calc(100vw - 490px))}
}

@media (max-width:640px){
  .paper{padding:22px 16px}
  .view-newspaper .masthead{font-size:27px;letter-spacing:3px}
  .view-magazine .masthead{font-size:26px;letter-spacing:2px}
  .view-movie .masthead{font-size:26px;letter-spacing:3px}
  .view-newspaper .masthead-motto,.view-magazine .masthead-motto{font-size:13.5px;letter-spacing:2.5px;padding:5px 6px}
  .masthead-motto .motto-sep{margin:0 6px}
  .view-newspaper .masthead-motto .motto-words::before,.view-newspaper .masthead-motto .motto-words::after{margin:0 6px}
  .view-newspaper .pub-banner{justify-content:center;text-align:center}
  .view-newspaper .pub-banner .pub-place{text-align:center}
  .view-newspaper .news-photo-wide,.view-newspaper .news-photo-side{float:none;width:100%;max-width:100%;margin:14px 0 16px}
  .view-movie .script-dialogue{margin:10px 4px 10px 10px}
  .view-movie .script-intertitle{margin:14px 6px}
  .years{margin-left:0;width:100%}
  .reader-tools{margin-left:0;padding-left:0;border-left:none}
}
@media print{
  #toolbar,#toc,#back-top,#read-progress,.lf-sidebar,.lf-banner-actions,.lf-article-tools{display:none!important}
  body{background:#fff!important;color:#000!important}
  .paper{box-shadow:none!important;border:none!important;padding:0!important;background:#fff!important}
  #stage{max-width:none!important;margin:0!important}
}
</style>
<link rel="stylesheet" href="assets/movie_studio.css">
<link rel="stylesheet" href="assets/constitution_view.css">
<link rel="stylesheet" href="assets/anthology_view.css">
<link rel="stylesheet" href="assets/crime_game.css">
</head>
<body>
<div id="read-progress" aria-hidden="true"></div>
<div id="toolbar">
  <span class="session">__FOLDER__</span>
  <div id="tabs"></div>
  <button id="toc-btn" class="nav-btn" type="button" hidden>目录</button>
  <div class="years">
    <select id="year-select"></select>
    <button class="nav-btn" data-dir="prev" type="button" title="上一年 (←)">‹ 上一年</button>
    <button class="nav-btn" data-dir="next" type="button" title="下一年 (→)">下一年 ›</button>
    <span class="reader-tools">
      <button id="font-dec" class="nav-btn" type="button" title="缩小字号">A-</button>
      <button id="font-inc" class="nav-btn" type="button" title="放大字号">A+</button>
      <button id="theme-btn" class="nav-btn" type="button" title="切换日间/暗夜煤油灯模式">☽</button>
    </span>
  </div>
</div>
<aside id="toc" class="hidden" aria-label="本期目录">
  <button id="toc-close" class="t-close" type="button" title="收起">✕</button>
  <div class="t-title">本期目录</div>
  <ul id="toc-list"></ul>
</aside>
<div id="stage"></div>
<button id="back-top" type="button" title="返回报头">↑</button>
<!-- 行情图库 (TradingView Lightweight Charts, Apache-2.0): 由 rebuild 复制到
     会话目录的 assets/ 下, 与 index.html 同级, 离线 file:// 亦可加载 -->
<script src="assets/lightweight-charts.standalone.production.js"></script>
<script src="assets/movie_studio.js"></script>
<script src="assets/constitution_view.js"></script>
<script src="assets/anthology_view.js"></script>
<script src="assets/crime_game.js"></script>
<script>
const ARTICLES = __ARTICLES__;
const CHARTS = __CHARTS__;
const MAPS = __MAPS__;
const CONSTITUTIONS = __CONSTITUTIONS__;
const MOVIE_STUDIO = __MOVIE_STUDIO__;
const ANTHOLOGY = __ANTHOLOGY__;
const CRIME_GAME = __CRIME_GAME__;
const kinds = ["封档总评", "报纸", "杂志", "罪案侦审", "宪法", "电影剧本", "合订本"];
const TAB_LABELS = {"电影剧本": "电影梗概", "罪案侦审": "审案小游戏"};
const tabsEl = document.getElementById("tabs");
const yearSelect = document.getElementById("year-select");
const stage = document.getElementById("stage");
let type = null, year = null;

function esc(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g,
    c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
}

// 大数分级缩写: ≥1亿 → X.X亿; ≥1万 → X.X万; 其余千分位取整
function shortNum(v) {
  const a = Math.abs(v);
  if (a >= 1e8) return (v / 1e8).toFixed(1) + "亿";
  if (a >= 1e4) return (v / 1e4).toFixed(1) + "万";
  return Math.round(v).toLocaleString("en-US");
}

function macroLineSvg(s) {
  // 单指标大图 (v2): 约 460~920 宽 × 300 高, 字体放大, 数值/年份标签抽稀
  const pts = s.points;
  const n = pts.length;
  const W = Math.max(460, Math.min(920, n * 64)), H = 300,
        ml = 70, mr = 20, mt = 30, mb = 42;
  const pw = W - ml - mr, ph = H - mt - mb;
  const ys = pts.map(p => p.y);
  let lo = Math.min.apply(null, ys), hi = Math.max.apply(null, ys);
  if (hi === lo) { hi += 1; lo -= 1; }
  const padY = (hi - lo) * 0.12;
  lo -= padY; hi += padY;
  const X = i => pts.length === 1 ? ml + pw / 2 : ml + pw * i / (pts.length - 1);
  const Y = v => mt + ph - (v - lo) / (hi - lo) * ph;
  const step = niceStep(hi - lo, 4);
  let grid = "";
  for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-9; v += step) {
    const y = Y(v);
    grid += `<line class="grid" x1="${ml}" y1="${y}" x2="${W - mr}" y2="${y}"/>`;
    grid += `<text class="axis" x="${ml - 8}" y="${y + 5}" text-anchor="end">${s.fmt(v)}</text>`;
  }
  let line = "", dots = "", vals = "", years = "";
  const stepX = pts.length > 1 ? pw / (pts.length - 1) : pw;
  const valEvery = Math.max(1, Math.ceil(64 / stepX));
  const yearEvery = Math.max(1, Math.ceil(48 / stepX));
  pts.forEach((p, i) => {
    const x = X(i), y = Y(p.y);
    const last = i === pts.length - 1;
    line += (i ? "L" : "M") + x + "," + y;
    dots += `<circle cx="${x}" cy="${y}" r="4" fill="${s.color}"/>`;
    if (i % valEvery === 0 || last)
      vals += `<text class="val" x="${x}" y="${y - 10}" text-anchor="middle">${s.fmt(p.raw)}</text>`;
    if (i % yearEvery === 0 || last)
      years += `<text class="axis" x="${x}" y="${H - 12}" text-anchor="middle">${p.x}</text>`;
  });
  const poly = `<path d="${line}" fill="none" stroke="${s.color}" stroke-width="2.4"/>`;
  return `<div class="macro-pane"><div class="chart-title">${esc(s.label)}${s.unit ? "（" + esc(s.unit) + "）" : ""}</div>`
       + `<svg viewBox="0 0 ${W} ${H}" xmlns="http://www.w3.org/2000/svg" role="img">${grid}${poly}${dots}${vals}${years}</svg></div>`;
}

let curMacro = null;   // 当前选中的指标 (跨年份保持)

function renderMacroChart(div, curYear) {
  const macro = (CHARTS.macro || [])
    .filter(r => r.year <= curYear).sort((a, b) => a.year - b.year);
  if (macro.length < 2) {
    div.innerHTML = '<p class="chart-hint">本馆历年数据不足（需两年以上），图表自第二年起显示。</p>';
    return;
  }
  const currency = CHARTS.currency || "";
  const num = shortNum;
  const series = [
    { label: "GDP", unit: currency, color: "#7a3b2e", fmt: num,
      points: macro.map(r => ({ x: r.year, y: r.gdp, raw: r.gdp })) },
    { label: "人口", unit: "人", color: "#2f5d50", fmt: num,
      points: macro.map(r => ({ x: r.year, y: r.pop, raw: r.pop })) },
    { label: "生活水平", unit: "", color: "#8c6d1f",
      fmt: v => Number(v).toFixed(2),
      points: macro.map(r => ({ x: r.year, y: r.sol, raw: r.sol })) },
    { label: "识字率", unit: "%", color: "#4a6f8a",
      fmt: v => Number(v).toFixed(2) + "%",
      points: macro.map(r => ({ x: r.year, y: r.literacy, raw: r.literacy })) },
  ].filter(s => s.points.every(p => p.y != null));
  if (!series.length) {
    div.innerHTML = '<p class="chart-hint">本馆历年宏观数据不足。</p>';
    return;
  }
  if (curMacro == null || !series.some(s => s.label === curMacro)) {
    curMacro = series[0].label;   // 默认 GDP
  }
  let localMacro = curMacro;
  let html = '<div class="macro-head"><span class="chart-title">宏观经济历年走势</span></div>';
  html += '<div class="stock-btns">';
  series.forEach(s => {
    const last = s.points[s.points.length - 1];
    const badge = last ? `<span class="macro-last">${s.fmt(last.raw)}</span>` : "";
    html += `<button type="button" class="stock-btn${s.label === localMacro ? " active" : ""}"`
      + ` data-macro="${esc(s.label)}">${esc(s.label)}${badge}</button>`;
  });
  html += '</div><div class="macro-pane-wrap"></div>';
  div.innerHTML = html;
  const paneWrap = div.querySelector(".macro-pane-wrap");
  const draw = () => {
    const s = series.find(x => x.label === localMacro);
    paneWrap.innerHTML = s ? macroLineSvg(s) : "";
  };
  draw();
  div.querySelectorAll(".stock-btn[data-macro]").forEach(b => b.addEventListener("click", () => {
    localMacro = b.dataset.macro;
    curMacro = localMacro;
    div.querySelectorAll(".stock-btn[data-macro]").forEach(x =>
      x.classList.toggle("active", x === b));
    draw();
  }));
}

function niceStep(range, target) {
  if (!(range > 0)) return 1;
  const rough = range / target;
  const mag = Math.pow(10, Math.floor(Math.log10(rough)));
  const norm = rough / mag;
  const n = norm < 1.5 ? 1 : norm < 3 ? 2 : norm < 7 ? 5 : 10;
  return n * mag;
}

const PALETTES = {
  east: { up: "#b03a2e", down: "#1e7d46" },
  west: { up: "#1e7d46", down: "#b03a2e" },
};
const PALETTE_SOFT = {
  east: { up: "#f0a49a", down: "#7fd4a2" },
  west: { up: "#7fd4a2", down: "#f0a49a" },
};
let curStock = null;   // 当前选中的个股名 (跨年份保持)

function stockSub(s) {
  return [s.kind === "national" ? "国家级公司" : "地方企业", s.scope]
    .filter(Boolean).join(" · ") || s.name;
}

function stockTitle(s) {
  return s.orig && s.orig !== s.name ? `${esc(s.name)}（前身${esc(s.orig)}）` : esc(s.name);
}

/* ---------------------------------------------------------------------------
 * 股市图: TradingView Lightweight Charts (本地 assets/ 下的
 * lightweight-charts.standalone.production.js, 离线可用), 月K + 均线 +
 * 成交量副图 + 十字光标读数 —— 与真实行情软件同构。
 * 月K 取自 raw JSON 的 stock_market.*.monthly (journal_save 落在数据里)。
 * --------------------------------------------------------------------------- */
const LW = (typeof window !== "undefined" && window.LightweightCharts) || null;
// 已创建的图表实例 [{chart, host}]: 销毁时按宿主范围定位, 切换个股只销毁个股窗格,
// 指数图 (与个股同一 div 内的另一个宿主) 不受影响 —— 否则点个股会把指数图清空。
let lwCharts = [];

function disposeCharts(within) {
  const keep = [];
  lwCharts.forEach(rec => {
    if (within && !within.contains(rec.host)) { keep.push(rec); return; }
    if (rec.onResize) {
      try { window.removeEventListener("resize", rec.onResize); } catch (e) {}
    }
    try { rec.chart.remove(); } catch (e) { /* 已销毁 */ }
    const lg = rec.host.previousElementSibling;
    if (lg && lg.classList && lg.classList.contains("lw-legend")) lg.remove();
  });
  lwCharts = keep;
}

// 月K数据 → 序列 [{time,open,high,low,close,vol,year,month}]
// vol = 月换手率 × 股本 (成交量, 股; 股本缺失时退化为换手率百分数)
function monthlySeries(rows) {
  const out = [];
  (rows || []).forEach(r => {
    const mo = r.monthly || [];
    if (!mo.length) return;
    const sh = r.shares;
    mo.forEach(m => {
      const tn = m.turnover;
      out.push({
        time: { year: r.year, month: m.m, day: 1 },
        year: r.year, month: m.m,
        open: m.open, high: m.high, low: m.low, close: m.close,
        vol: tn == null ? null : (sh ? tn * sh : tn * 100),
        chg: m.open ? (m.close - m.open) / m.open * 100 : null,
      });
    });
  });
  // 递增且唯一 (Lightweight Charts 要求): 按 (年,月) 排序并去重
  out.sort((a, b) => a.year - b.year || a.month - b.month);
  return out.filter((p, i) => i === 0
    || p.year !== out[i - 1].year || p.month !== out[i - 1].month);
}

function maOf(pts, n) {
  const out = [];
  let sum = 0;
  pts.forEach((p, i) => {
    sum += p.close;
    if (i >= n) sum -= pts[i - n].close;
    if (i >= n - 1) out.push({ time: p.time, value: sum / n });
  });
  return out;
}

function fmtPrice(v) {
  if (v == null) return "—";
  return Number(v).toLocaleString("zh-CN", { maximumFractionDigits: 0 });
}

function fmtVolume(v) {
  if (v == null) return "—";
  const a = Math.abs(v);
  if (a >= 1e8) return (v / 1e8).toFixed(2) + "亿";
  if (a >= 1e4) return (v / 1e4).toFixed(1) + "万";
  return Math.round(v).toLocaleString("zh-CN");
}

// 时间轴刻度 / 十字光标竖线标签 (两者都必须返回非空字符串, 否则标签框空着)
function axisTickLabel(t, type) {
  if (!t || typeof t !== "object" || t.year == null) return "";
  if (type === LW.TickMarkType.Year) return t.year + "年";
  if (t.month == null) return String(t.year);
  return t.month + "月";
}

function crosshairTimeLabel(t) {
  if (!t || typeof t !== "object" || t.year == null) return "";
  return t.month == null ? t.year + "年" : `${t.year}年${t.month}月`;
}

// 单只标的的行情图 (挂进 host: 月K + 6/12月均线 + 成交量副图 + 十字光标读数)
// shares: 成交量口径的股本 (个股传自身股本, 指数传在册公司股本合计)
function buildMarketChart(host, rows, pal) {
  const pts = monthlySeries(rows);
  if (!LW || pts.length < 2) return null;
  host.classList.add("lw-chart");
  // 读数条放在图表宿主之外 (宿主高度写死在 CSS, 图表按测得尺寸绘制)
  const legend = document.createElement("div");
  legend.className = "lw-legend";
  host.insertAdjacentElement("beforebegin", legend);

  const first = pts[0], last = pts[pts.length - 1];
  const period = `月K · ${first.year}年${first.month}月起至${last.year}年${last.month}月`;
  const unit = CHARTS.unit || "";
  const hasVol = pts.some(p => p.vol != null && p.vol > 0);
  // 显式宽高 (不用 autoSize): 容器尺寸即画布尺寸, 时间轴不会再被裁掉半行
  const H = 460;
  const W = Math.max(320, Math.round(host.clientWidth || host.offsetWidth || 820));

  const chart = LW.createChart(host, {
    width: W,
    height: H,
    layout: {
      background: { type: "solid", color: "#fbf6e9" },
      textColor: "#5a4b32",
      fontFamily: '"Microsoft YaHei","Songti SC","SimSun",serif',
      fontSize: 12,
    },
    grid: {
      vertLines: { color: "#e6dbbd" },
      horzLines: { color: "#d8cba7" },
    },
    // 有成交量副图时蜡烛区留出下方 26%, 否则占满整高
    rightPriceScale: {
      borderColor: "#b7a67e",
      scaleMargins: { top: 0.08, bottom: hasVol ? 0.30 : 0.08 },
    },
    leftPriceScale: { visible: false },
    timeScale: {
      borderColor: "#b7a67e", timeVisible: false, rightOffset: 2,
      tickMarkFormatter: axisTickLabel,
    },
    crosshair: {
      mode: LW.CrosshairMode.Normal,
      vertLine: { color: "#8a3b22", width: 1, style: LW.LineStyle.Dashed,
                  labelBackgroundColor: "#8a3b22" },
      horzLine: { color: "#8a3b22", width: 1, style: LW.LineStyle.Dashed,
                  labelBackgroundColor: "#8a3b22" },
    },
    localization: {
      locale: "zh-CN",
      priceFormatter: v => fmtPrice(v),
      // 十字光标竖线底部标签 (红底) 的文本: 不设时库走默认 dateFormat, 会留空框
      timeFormatter: crosshairTimeLabel,
    },
  });
  const candles = chart.addCandlestickSeries({
    upColor: pal.up, downColor: pal.down,
    borderUpColor: pal.up, borderDownColor: pal.down,
    wickUpColor: pal.up, wickDownColor: pal.down,
    priceFormat: { type: "price", precision: 0, minMove: 1 },
    priceLineColor: "#8a3b22",
  });
  candles.setData(pts.map(p => ({
    time: p.time, open: p.open, high: p.high, low: p.low, close: p.close })));
  const ma6 = chart.addLineSeries({
    color: "#c8a24a", lineWidth: 1, priceLineVisible: false,
    lastValueVisible: false, crosshairMarkerVisible: false,
  });
  ma6.setData(maOf(pts, 6));
  const ma12 = chart.addLineSeries({
    color: "#1f3a5f", lineWidth: 1, priceLineVisible: false,
    lastValueVisible: false, crosshairMarkerVisible: false,
  });
  ma12.setData(maOf(pts, 12));
  if (hasVol) {
    // 成交量副图: 值 = 月换手率 × 股本 (数据来自 raw JSON 的 monthly.turnover,
    // 与价格路径同属程序模拟口径; 存档不含成交记录, 故图例注明「模拟」)。
    const vol = chart.addHistogramSeries({
      priceScaleId: "volume",
      priceFormat: { type: "volume" },
      priceLineVisible: false, lastValueVisible: false,
    });
    vol.setData(pts.map(p => ({
      time: p.time,
      value: p.vol,
      color: (p.close >= p.open ? pal.up : pal.down) + "b0",
    })));
    chart.priceScale("volume").applyOptions({
      scaleMargins: { top: 0.76, bottom: 0 }, borderColor: "#d8cba7",
    });
  }

  const renderLegend = p => {
    const row = p || last;
    const cls = row.close >= row.open ? "chg-up" : "chg-down";
    const chg = row.chg == null ? "" :
      ` <span class="${cls}">${row.chg >= 0 ? "涨" : "跌"}${Math.abs(row.chg).toFixed(1)}%</span>`;
    const volbit = (hasVol && row.vol != null)
      ? ` · 量 ${fmtVolume(row.vol)}` : "";
    legend.innerHTML = `<span class="lw-period">${esc(period)}</span>`
      + `<span class="lw-quote">${row.year}年${row.month}月　开 ${fmtPrice(row.open)}`
      + ` · 高 ${fmtPrice(row.high)} · 低 ${fmtPrice(row.low)}`
      + ` · 收 ${fmtPrice(row.close)}${unit ? " " + esc(unit) : ""}</span>${chg}`
      + `<span class="lw-ma"><i style="background:#c8a24a"></i>6月均线`
      + `<i style="background:#1f3a5f"></i>12月均线`
      + (hasVol ? `<i style="background:${pal.up}"></i>成交量（模拟）` : "")
      + `</span>`;
  };
  renderLegend(last);
  chart.subscribeCrosshairMove(param => {
    if (!param || !param.time || !param.seriesData) { renderLegend(last); return; }
    const d = param.seriesData.get(candles);
    if (!d) { renderLegend(last); return; }
    const hit = pts.find(p => p.year === param.time.year && p.month === param.time.month);
    renderLegend(hit ? { ...hit, ...d } : null);
  });
  chart.timeScale().fitContent();
  // 窗口尺寸变化时同步画布宽度 (显式宽高, 不用 autoSize): 只在宽度真的变化时重设
  host.__lwW = W;
  const onResize = () => {
    const w = Math.max(320, Math.round(host.clientWidth || 0));
    if (w > 0 && w !== host.__lwW) {
      host.__lwW = w;
      chart.applyOptions({ width: w });
    }
  };
  window.addEventListener("resize", onResize);
  lwCharts.push({ chart, host, onResize });
  return chart;
}

// 把行情图挂到已在文档中的宿主元素 (Lightweight Charts 需要元素有实际宽度,
// 因此必须先插入 HTML 再建图, 不能用 outerHTML 拼字符串)。
function mountMarket(host, rows, pal) {
  if (!host) return;
  buildMarketChart(host, rows, pal);
}

function renderOneStock(s, pal) {
  const unit = CHARTS.unit || "";
  const title = stockTitle(s) + (unit ? "（" + unit + "）" : "");
  return `<div class="stock-chart"><div class="chart-title">${title}</div>`
       + '<div class="lw-host"></div></div>';
}

function renderStockChart(div, curYear, opts) {
  const keepExisting = !!(opts && opts.keepExisting);
  // 重绘前销毁旧实例: 单期视图清空全部旧实例, 合订本多年度同屏只清理当前容器内部。
  if (keepExisting) disposeCharts(div);
  else disposeCharts();
  // 退市年份映射: 当年被并购(target)/退市(name) 的企业当年仍可点击查看最后一根K线,
  // 次年该企业仅存于 data/raw_*.json, 不再出现在个股列表中
  const delistYear = {};
  (CHARTS.market || []).forEach(m => (m.events || []).forEach(ev => {
    if (ev.type === "merger" && ev.target) delistYear[ev.target] = m.year;
    if (ev.type === "delisting" && ev.name) delistYear[ev.name] = m.year;
  }));
  const stocks = (CHARTS.stock || [])
    .map(s => ({ ...s, rows: s.rows.filter(r => r.year <= curYear) }))
    .filter(s => s.rows.length && (s.rows[s.rows.length - 1].year === curYear
      || delistYear[s.name] === curYear));
  const exRows = (CHARTS.exchange || []).filter(r => r.year <= curYear);
  if (!stocks.length && !exRows.length) {
    div.innerHTML = '<p class="chart-hint">本期无个股行情数据，图表自交易所开市次年起显示。</p>';
    return;
  }
  const mode = CHARTS.palette === "east" ? "east" : "west";
  const pal = PALETTES[mode];
  div.style.setProperty("--up", pal.up);
  div.style.setProperty("--down", pal.down);
  div.style.setProperty("--up-soft", PALETTE_SOFT[mode].up);
  div.style.setProperty("--down-soft", PALETTE_SOFT[mode].down);

  // 板块标题 + 涨跌图例 (颜色随国家约定)
  let html = '<div class="stock-head"><span class="chart-title">股市'
    + (CHARTS.unit ? "（" + esc(CHARTS.unit) + "）" : "") + '</span>'
    + '<span class="stock-legend"><i style="background:' + pal.up + '"></i>涨'
    + '<i style="background:' + pal.down + '"></i>跌</span></div>';
  // 交易所指数置顶 (动态名: 市场中心州首府 hub 名 + 交易所指数)
  if (exRows.length) {
    const last = exRows[exRows.length - 1];
    const chg = last.change_pct;
    const hub = CHARTS.capital ? esc(CHARTS.capital) : "";
    const badge = chg == null ? ""
      : `<span class="chg-badge ${chg >= 0 ? "chg-up" : "chg-down"}">`
        + (chg >= 0 ? "+" : "") + chg.toFixed(2) + "%</span>";
    html += `<div class="stock-chart stock-exchange"><div class="chart-title">`
      + hub + "交易所指数" + badge + '</div><div class="lw-host"></div></div>';
  }
  // 个股按钮条 + 当前选中个股视图
  let localStock = curStock;
  if (stocks.length) {
    if (localStock == null || !stocks.some(s => s.name === localStock)) {
      localStock = stocks[0].name;   // 默认选开市最早者 (stocks 已按首年排序)
      if (!keepExisting) curStock = localStock;
    }
    html += '<div class="stock-btns">';
    stocks.forEach(s => {
      const r = s.rows[s.rows.length - 1];
      const chg = r ? r.change_pct : null;
      const badge = chg == null
        ? '<span class="chg new">新</span>'
        : `<span class="chg ${chg >= 0 ? "chg-up" : "chg-down"}">`
          + (chg >= 0 ? "+" : "-") + Math.abs(chg).toFixed(1) + "%</span>";
      html += `<button type="button" class="stock-btn${s.name === localStock ? " active" : ""}"`
        + ` data-name="${esc(s.name)}" title="${esc(stockSub(s))}">`
        + esc(s.name) + badge + "</button>";
    });
    html += "</div>";
    const cur = stocks.find(s => s.name === localStock);
    if (cur) html += '<div class="stock-pane">' + renderOneStock(cur, pal) + "</div>";
  }
  div.innerHTML = html;
  // 建图必须在元素入文档之后 (Lightweight Charts 按容器实际宽度绘制);
  // 旧实例 (含上一年的) 已在函数开头统一销毁。
  mountMarket(div.querySelector(".stock-exchange .lw-host"), exRows, pal);
  const cur0 = stocks.find(s => s.name === localStock);
  mountMarket(div.querySelector(".stock-pane .lw-host"), cur0 ? cur0.rows : null, pal);
  div.querySelectorAll(".stock-btn").forEach(b => b.addEventListener("click", () => {
    localStock = b.dataset.name;
    curStock = localStock;
    const pane = div.querySelector(".stock-pane");
    const s = stocks.find(x => x.name === localStock);
    if (s && pane) {
      disposeCharts(pane);          // 只销毁个股窗格的图, 指数图保留
      pane.innerHTML = renderOneStock(s, pal);
      mountMarket(pane.querySelector(".lw-host"), s.rows, pal);
    }
    div.querySelectorAll(".stock-btn").forEach(x =>
      x.classList.toggle("active", x === b));
  }));
}

function renderCharts(root, targetYear, keepExisting) {
  const y = targetYear != null ? targetYear : year;
  root.querySelectorAll(".chart").forEach(div => {
    const kind = div.dataset.chart;
    if (kind === "macro") renderMacroChart(div, y);
    else if (kind === "stock") renderStockChart(div, y, { keepExisting: !!keepExisting });
  });
}

// ---- 疆域图悬浮提示 ----
const mapTip = document.createElement("div");
mapTip.className = "map-tip";
document.body.appendChild(mapTip);

const PIE_COLORS = ["#e8a87c", "#9ec9e0", "#a8d5a2", "#d7b7e0", "#e5cf86",
                    "#b8b0a0", "#e0a0b0", "#8fb8c8"];

function pieSvg(parts, size) {
  // parts: [{name, pct}] 前 4 项; 画实心圆环饼图
  const total = parts.reduce((s, p) => s + p.pct, 0) || 1;
  // 单扇区 (≈100%) 时起点=终点, 扇形路径退化为零面积楔形, 直接画整圆
  if (parts.length === 1 || parts[0].pct >= total - 0.05) {
    return `<svg width="64" height="64" viewBox="0 0 100 100">`
         + `<circle cx="50" cy="50" r="${size / 2}" fill="${PIE_COLORS[0]}"/>`
         + `</svg>`;
  }
  let ang = -90, segs = "";
  parts.forEach((p, i) => {
    // 最后一个扇区强制收口到整圆, 避免四舍五入留下尾缝
    const a2 = (i === parts.length - 1) ? 270 : ang + p.pct / total * 360;
    const x1 = 50 + size / 2 * Math.cos(ang * Math.PI / 180);
    const y1 = 50 + size / 2 * Math.sin(ang * Math.PI / 180);
    const x2 = 50 + size / 2 * Math.cos(a2 * Math.PI / 180);
    const y2 = 50 + size / 2 * Math.sin(a2 * Math.PI / 180);
    const large = (a2 - ang) > 180 ? 1 : 0;
    segs += `<path d="M50 50 L${x1.toFixed(1)} ${y1.toFixed(1)} `
          + `A${size / 2} ${size / 2} 0 ${large} 1 ${x2.toFixed(1)} ${y2.toFixed(1)} Z" `
          + `fill="${PIE_COLORS[i % PIE_COLORS.length]}"/>`;
    ang = a2;
  });
  return `<svg width="64" height="64" viewBox="0 0 100 100">${segs}</svg>`;
}

function fmtPct(v) {
  return (v == null ? 0 : Number(v).toFixed(1)) + "%";
}

function bindMapTips(root, targetYear) {
  const y = targetYear != null ? targetYear : year;
  root.querySelectorAll(".map-figure").forEach(fig => {
    const svg = fig.querySelector("svg");
    if (!svg) return;
    const data = (MAPS && MAPS[y]) || {};
    // 州 GDP 悬浮提示口径: 存档只提供州间分布代理 (州内建筑利润合计), 绝对量按
    // 该年国家 GDP × 州占比得出, 与正文/图表同一币种与同一总额。
    const macroRow = (CHARTS.macro || []).find(r => r.year === y);
    const natGdp = (macroRow && typeof macroRow.gdp === "number") ? macroRow.gdp : null;
    svg.querySelectorAll("[id^='STATE_']").forEach(g => {
      const rk = g.getAttribute("id");
      const det = data[rk];
      if (!det) return;
      const stateGdp = (natGdp != null && det.gdp_pct != null)
        ? natGdp * det.gdp_pct / 100 : null;
      g.addEventListener("mouseenter", ev => {
        const cult = (det.culture || []).map(c => c.name + " " + fmtPct(c.pct)).join("、") || "—";
        const rel = (det.religion || []).map(r => r.name + " " + fmtPct(r.pct)).join("、") || "—";
        const hub = det.hub ? `（首府${det.hub}）` : "";
        mapTip.innerHTML =
          `<div class="tip-row"><b>${esc(det.name || rk)}</b>${hub}</div>`
          + `<div class="tip-row"><span>GDP${CHARTS.unit ? "（" + esc(CHARTS.unit) + "）" : ""}</span>`
          + `<span>${esc(stateGdp == null ? "—" : shortNum(stateGdp))}`
          + `（占${fmtPct(det.gdp_pct)}）</span></div>`
          + `<div class="tip-pies">`
          + `<div class="tip-pie">${pieSvg(det.culture || [], 100)}<div>文化</div>`
          + `<div class="pie-legend">${esc(cult)}</div></div>`
          + `<div class="tip-pie">${pieSvg(det.religion || [], 100)}<div>宗教</div>`
          + `<div class="pie-legend">${esc(rel)}</div></div>`
          + `</div>`;
        mapTip.style.display = "block";
        moveTip(ev);
      });
      g.addEventListener("mousemove", moveTip);
      g.addEventListener("mouseleave", () => { mapTip.style.display = "none"; });
    });
  });
}

function moveTip(ev) {
  const pad = 14;
  let x = ev.clientX + pad, y = ev.clientY + pad;
  const r = mapTip.getBoundingClientRect();
  if (x + r.width > window.innerWidth - 8) x = ev.clientX - r.width - pad;
  if (y + r.height > window.innerHeight - 8) y = ev.clientY - r.height - pad;
  mapTip.style.left = x + "px";
  mapTip.style.top = y + "px";
}

function movieStudioYears() {
  const s = new Set();
  if (MOVIE_STUDIO && MOVIE_STUDIO.years) {
    Object.keys(MOVIE_STUDIO.years).forEach(y => s.add(Number(y)));
  }
  if (MOVIE_STUDIO && MOVIE_STUDIO.scripts) {
    Object.keys(MOVIE_STUDIO.scripts).forEach(y => s.add(Number(y)));
  }
  ARTICLES.filter(a => a.type === "电影剧本").forEach(a => s.add(a.year));
  return Array.from(s).filter(y => !isNaN(y)).sort((x, y) => x - y);
}
function constitutionYears() {
  return Object.keys(CONSTITUTIONS || {})
    .map(y => Number(y))
    .filter(y => !isNaN(y))
    .sort((x, y) => x - y);
}
function crimeYears() {
  const s = new Set();
  if (CRIME_GAME && CRIME_GAME.years) {
    Object.keys(CRIME_GAME.years).forEach(y => {
      const n = Number(y);
      if (!isNaN(n)) s.add(n);
    });
  }
  return Array.from(s).sort((x, y) => x - y);
}
function yearsOf(k) {
  if (k === "合订本") return [];
  if (k === "罪案侦审") return crimeYears();
  if (k === "电影剧本") return movieStudioYears();
  if (k === "宪法") return constitutionYears();
  return ARTICLES.filter(a => a.type === k).map(a => a.year).sort((x, y) => x - y);
}
function has(k) {
  if (k === "罪案侦审") return crimeYears().length > 0;
  if (k === "合订本") {
    return !!(window.AnthologyView && window.AnthologyView.hasData());
  }
  if (k === "电影剧本") return movieStudioYears().length > 0;
  if (k === "宪法") return constitutionYears().length > 0;
  return ARTICLES.some(a => a.type === k);
}
function labelOf(k, y) {
  if (k === "宪法") {
    const p = CONSTITUTIONS[String(y)];
    return (p && p.doc_title) ? `${y} 年` : `${y} 年`;
  }
  const a = ARTICLES.find(a => a.type === k && a.year === y);
  if (a && a.label) return a.label;
  if (a && a.pub && a.pub.issue_short) return `${y} 年（${a.pub.issue_short}）`;
  return y + " 年";
}

function buildTabs() {
  tabsEl.innerHTML = "";
  kinds.forEach(k => {
    if (!has(k)) return;
    const b = document.createElement("button");
    b.className = "tab-btn" + (k === type ? " active" : "");
    b.dataset.kind = k;
    b.textContent = TAB_LABELS[k] || k;
    b.addEventListener("click", () => selectType(k));
    tabsEl.appendChild(b);
  });
}

function selectType(k) {
  if (type === "合订本" && k !== "合订本" && window.AnthologyView) {
    window.AnthologyView.unmount();
  }
  type = k;
  document.querySelectorAll(".tab-btn").forEach(b =>
    b.classList.toggle("active", b.dataset.kind === k));
  if (k === "合订本") {
    render();
    return;
  }
  const years = yearsOf(k);
  yearSelect.innerHTML = years.map(y => `<option value="${y}">${labelOf(k, y)}</option>`).join("");
  if (years.includes(year)) {
    yearSelect.value = year;
  } else {
    year = years.length ? years[years.length - 1] : null;
    if (yearSelect.options.length) yearSelect.value = year;
  }
  render();
}

// ---- 左侧本期目录 (TOC) + 报眉出版日期/期号 + 阅读增强 ----
const tocBtn = document.getElementById("toc-btn");
const tocPanel = document.getElementById("toc");
const tocList = document.getElementById("toc-list");
const readProgress = document.getElementById("read-progress");
const backTopBtn = document.getElementById("back-top");
let tocObserver = null;

function showToc(on) {
  tocPanel.classList.toggle("hidden", !on);
  document.body.classList.toggle("toc-open", on);
  tocBtn.classList.toggle("active", on);
}
tocBtn.addEventListener("click", () => showToc(tocPanel.classList.contains("hidden")));
document.getElementById("toc-close").addEventListener("click", () => showToc(false));

function buildPubBannerHtml(art) {
  const p = art && art.pub;
  if (!p) return "";
  if (art.type === "报纸") {
    const dateStr = p.date + (p.weekday ? ` · ${p.weekday}` : "");
    const placeStr = p.place ? `${p.place}出版` : "";
    return `<div class="pub-banner">`
      + `<span class="pub-issue">${esc(p.issue_no || "")}</span>`
      + `<span class="pub-date">${esc(dateStr)}</span>`
      + `<span class="pub-place">${esc(placeStr)}</span>`
      + `</div>`;
  }
  if (art.type === "杂志") {
    const bits = [];
    if (p.date) bits.push(`<span class="pub-date">${esc(p.date)}</span>`);
    if (p.issue_no) bits.push(`<span class="pub-issue">${esc(p.issue_no)}</span>`);
    if (p.place) bits.push(`<span class="pub-place">${esc(p.place)}</span>`);
    return `<div class="pub-banner">${bits.join('<span class="pub-sep">｜</span>')}</div>`;
  }
  return "";
}

function buildMottoHtml(mottoText) {
  const raw = String(mottoText || "").trim();
  if (!raw) return "";
  const parts = raw.split(/\\s*[·・]\\s*/).filter(Boolean);
  if (!parts.length) return "";
  const inner = parts.map(esc).join('<span class="motto-sep">·</span>');
  return `<div class="masthead-motto"><span class="motto-words">${inner}</span></div>`;
}

function enhanceArticleLayout(paperEl, art) {
  if (!paperEl) return;
  const mh = paperEl.querySelector("h1.masthead");
  let mottoEl = paperEl.querySelector(".masthead-motto");
  if (mh && !mottoEl && art && art.pub && art.pub.motto) {
    const mottoHtml = buildMottoHtml(art.pub.motto);
    if (mottoHtml) {
      mh.insertAdjacentHTML("afterend", mottoHtml);
      mottoEl = paperEl.querySelector(".masthead-motto");
    }
  }
  const bannerAnchor = mottoEl || mh;
  const bannerHtml = buildPubBannerHtml(art);
  if (bannerAnchor && bannerHtml) {
    bannerAnchor.insertAdjacentHTML("afterend", bannerHtml);
  }
  if (art.type === "杂志") {
    // 卷首语精排卡: 刊眉与第一条 <hr> 之间的导言段落
    const anchor = paperEl.querySelector(".pub-banner") || mottoEl || mh;
    if (anchor) {
      const introNodes = [];
      let cur = anchor.nextElementSibling;
      while (cur && cur.tagName === "P") {
        introNodes.push(cur);
        cur = cur.nextElementSibling;
      }
      if (introNodes.length && cur && cur.tagName === "HR") {
        const box = document.createElement("div");
        box.className = "mag-editorial";
        introNodes[0].parentNode.insertBefore(box, introNodes[0]);
        introNodes.forEach(n => box.appendChild(n));
      }
    }
  } else if (art.type === "报纸") {
    // 读者来信复古信笺框 & 广告古典双线报栏框
    const h2s = Array.from(paperEl.querySelectorAll("h2"));
    h2s.forEach(h => {
      const t = (h.textContent || "").trim();
      let cls = "";
      if (/^(?:读者来信|读者来函|来函照登|读者投书|民情投书)/.test(t)) cls = "section-letters-box";
      else if (/(?:广告|启示|启事|告白)$/.test(t)) cls = "section-ads-box";
      if (!cls) return;
      const bodyNodes = [];
      let cur = h.nextElementSibling;
      while (cur && cur.tagName !== "H2") {
        if (cur.tagName === "HR") {
          const nxt = cur.nextElementSibling;
          if (!nxt || nxt.tagName === "H2" || cls !== "section-letters-box") break;
        }
        bodyNodes.push(cur);
        cur = cur.nextElementSibling;
      }
      if (bodyNodes.length) {
        const box = document.createElement("div");
        box.className = cls;
        bodyNodes[0].parentNode.insertBefore(box, bodyNodes[0]);
        bodyNodes.forEach(n => box.appendChild(n));
      }
    });
  }
}

function buildToc(paperEl, artType) {
  if (tocObserver) { tocObserver.disconnect(); tocObserver = null; }
  const titleEl = tocPanel.querySelector(".t-title");
  if (titleEl) titleEl.textContent = "本期目录";
  tocList.innerHTML = "";
  if (!paperEl || artType === "电影剧本") {
    tocBtn.hidden = true;
    showToc(false);
    return;
  }
  const sel = artType === "杂志" ? "h2, h3" : "h2";
  const heads = Array.from(paperEl.querySelectorAll(sel)).filter(h => {
    const txt = (h.textContent || "").trim();
    // 跳过极短罗马/中文序号小节标题 (如 "一"、"二") 免得目录杂乱
    return txt && !/^[一二三四五六七八九十]+$/.test(txt);
  });
  if (heads.length < 2) {
    tocBtn.hidden = true;
    showToc(false);
    return;
  }
  tocBtn.hidden = false;
  const links = [];
  heads.forEach((h, idx) => {
    const id = "sec-" + idx;
    h.id = id;
    const li = document.createElement("li");
    if (h.tagName === "H3") li.className = "toc-sub";
    const a = document.createElement("a");
    a.href = "#" + id;
    a.textContent = (h.textContent || "").trim();
    a.addEventListener("click", ev => {
      ev.preventDefault();
      const top = h.getBoundingClientRect().top + window.scrollY - 64;
      window.scrollTo({ top: Math.max(0, top), behavior: "smooth" });
      links.forEach(x => x.classList.toggle("active", x === a));
    });
    li.appendChild(a);
    tocList.appendChild(li);
    links.push(a);
  });
  if ("IntersectionObserver" in window && heads.length) {
    tocObserver = new IntersectionObserver(entries => {
      const vis = entries.filter(e => e.isIntersecting)
        .sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top);
      if (!vis.length) return;
      const idx = heads.indexOf(vis[0].target);
      if (idx >= 0) links.forEach((a, i) => a.classList.toggle("active", i === idx));
    }, { rootMargin: "-64px 0px -70% 0px", threshold: 0 });
    heads.forEach(h => tocObserver.observe(h));
  }
}

function clearToc() {
  if (tocObserver) { tocObserver.disconnect(); tocObserver = null; }
  tocList.innerHTML = "";
  tocBtn.hidden = true;
  showToc(false);
}

function buildCustomToc(titleText, items) {
  if (tocObserver) { tocObserver.disconnect(); tocObserver = null; }
  const titleEl = tocPanel.querySelector(".t-title");
  if (titleEl) titleEl.textContent = titleText || "合订本目录";
  tocList.innerHTML = "";
  if (!items || !items.length) {
    tocBtn.hidden = true;
    showToc(false);
    return;
  }
  tocBtn.hidden = false;
  const links = [];
  const targets = [];
  items.forEach(item => {
    if (!item || !item.el) return;
    const li = document.createElement("li");
    const a = document.createElement("a");
    a.href = "#" + item.id;
    a.textContent = item.label || "";
    a.addEventListener("click", ev => {
      ev.preventDefault();
      const top = item.el.getBoundingClientRect().top + window.scrollY - 64;
      window.scrollTo({ top: Math.max(0, top), behavior: "smooth" });
      links.forEach(x => x.classList.toggle("active", x === a));
    });
    li.appendChild(a);
    tocList.appendChild(li);
    links.push(a);
    targets.push(item.el);
  });
  if (links.length) links[0].classList.add("active");
  if ("IntersectionObserver" in window && targets.length) {
    tocObserver = new IntersectionObserver(entries => {
      const vis = entries.filter(e => e.isIntersecting)
        .sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top);
      if (!vis.length) return;
      const idx = targets.indexOf(vis[0].target);
      if (idx >= 0) links.forEach((a, i) => a.classList.toggle("active", i === idx));
    }, { rootMargin: "-64px 0px -70% 0px", threshold: 0 });
    targets.forEach(t => tocObserver.observe(t));
  }
  if (window.innerWidth >= 1460) showToc(true);
}

function updateNavButtons() {
  const years = type == null ? [] : yearsOf(type);
  const i = years.indexOf(year);
  const prevBtn = document.querySelector('.years .nav-btn[data-dir="prev"]');
  const nextBtn = document.querySelector('.years .nav-btn[data-dir="next"]');
  if (prevBtn) prevBtn.disabled = !(i > 0);
  if (nextBtn) nextBtn.disabled = !(i >= 0 && i < years.length - 1);
}

// 字号三档 + 日间/暗夜煤油灯模式 (localStorage 持久化)
// 注: 升级键名 v3j_font_idx_v2 并显式判空, 修复旧版 Number(null)===0 导致首次打开落到最小档的问题
const FONT_STEPS = [17, 19, 21];
const FONT_KEY = "v3j_font_idx_v2";
let fontIdx = 1;
try {
  const rawF = localStorage.getItem(FONT_KEY);
  if (rawF !== null && rawF !== "") {
    const savedF = Number(rawF);
    if (Number.isInteger(savedF) && savedF >= 0 && savedF < FONT_STEPS.length) fontIdx = savedF;
  }
} catch (e) {}
function applyFont() {
  document.documentElement.style.setProperty("--body-size", FONT_STEPS[fontIdx] + "px");
  try { localStorage.setItem(FONT_KEY, String(fontIdx)); } catch (e) {}
}
applyFont();
document.getElementById("font-dec").addEventListener("click", () => {
  if (fontIdx > 0) { fontIdx--; applyFont(); }
});
document.getElementById("font-inc").addEventListener("click", () => {
  if (fontIdx < FONT_STEPS.length - 1) { fontIdx++; applyFont(); }
});

const themeBtn = document.getElementById("theme-btn");
function applyTheme(dark) {
  document.body.classList.toggle("theme-dark", !!dark);
  themeBtn.textContent = dark ? "☀" : "☽";
  try { localStorage.setItem("v3j_dark", dark ? "1" : "0"); } catch (e) {}
}
try { applyTheme(localStorage.getItem("v3j_dark") === "1"); } catch (e) {}
themeBtn.addEventListener("click", () => applyTheme(!document.body.classList.contains("theme-dark")));

// 顶部金色阅读进度条 + 返回报头按钮
function updateScrollUi() {
  const docH = document.documentElement.scrollHeight - window.innerHeight;
  const pct = docH > 0 ? Math.min(100, Math.max(0, window.scrollY / docH * 100)) : 0;
  if (readProgress) readProgress.style.width = pct.toFixed(1) + "%";
  if (backTopBtn) backTopBtn.classList.toggle("show", window.scrollY > 420);
}
window.addEventListener("scroll", updateScrollUi, { passive: true });
backTopBtn.addEventListener("click", () => window.scrollTo({ top: 0, behavior: "smooth" }));

// 全文复制拦截: Ctrl+A / Cmd+A 时选中当前正文 (.paper 或宪法法典正文), 排除顶栏与侧边目录
document.addEventListener("keydown", ev => {
  const tag = (ev.target && ev.target.tagName) || "";
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || (ev.target && ev.target.isContentEditable)) return;
  if ((ev.ctrlKey || ev.metaKey) && !ev.altKey && ev.key.toLowerCase() === "a") {
    let targetEl = null;
    if (type === "宪法" && window.ConstitutionView) {
      targetEl = window.ConstitutionView.selectAllNode(stage);
    } else if (type === "合订本" && window.AnthologyView) {
      targetEl = window.AnthologyView.selectAllNode(stage);
    } else if (type !== "电影剧本") {
      targetEl = stage.querySelector(".paper");
    }
    if (targetEl) {
      ev.preventDefault();
      const range = document.createRange();
      range.selectNodeContents(targetEl);
      const sel = window.getSelection();
      if (sel) { sel.removeAllRanges(); sel.addRange(range); }
    }
    return;
  }
  if (!ev.ctrlKey && !ev.metaKey && !ev.altKey) {
    if (ev.key === "ArrowLeft") {
      const b = document.querySelector('.years .nav-btn[data-dir="prev"]');
      if (b && !b.disabled) b.click();
    } else if (ev.key === "ArrowRight") {
      const b = document.querySelector('.years .nav-btn[data-dir="next"]');
      if (b && !b.disabled) b.click();
    }
  }
});

let tocInitDone = false;

function render() {
  const isMovie = type === "电影剧本";
  const isConst = type === "宪法";
  const isAnth = type === "合订本";
  const isCrime = type === "罪案侦审";
  document.body.classList.toggle("movie-studio-mode", isMovie);
  document.body.classList.toggle("constitution-mode", isConst);
  document.body.classList.toggle("anthology-mode", isAnth);
  document.body.classList.toggle("crime-game-mode", isCrime);
  mapTip.style.display = "none";
  if (isMovie || isConst || isCrime) {
    disposeCharts();
    showToc(false);
    tocBtn.hidden = true;
  }
  updateNavButtons();
  if (isAnth) {
    if (!window.AnthologyView || !window.AnthologyView.hasData()) {
      stage.innerHTML = '<p class="empty">当前战役暂无可用合订本数据</p>';
      clearToc();
      return;
    }
    window.AnthologyView.mount(stage);
    updateScrollUi();
    return;
  }
  if (isMovie) {
    if (year == null) {
      stage.innerHTML = '<p class="empty">当前战役暂无可用年份数据</p>';
      return;
    }
    window.MovieStudio.mount(stage, year);
    updateScrollUi();
    return;
  }
  if (isConst) {
    if (year == null || !window.ConstitutionView) {
      stage.innerHTML = '<p class="empty">当前战役暂无可用宪法数据</p>';
      return;
    }
    window.ConstitutionView.mount(stage, year);
    updateScrollUi();
    return;
  }
  if (isCrime) {
    stage.innerHTML = "";
    const wrap = document.createElement("div");
    wrap.className = "paper cg-menu-panel";
    stage.appendChild(wrap);
    if (year != null && window.CrimeGame && typeof window.CrimeGame.mountCard === "function") {
      window.CrimeGame.mountCard(wrap, year);
    } else {
      wrap.innerHTML = '<p class="empty">当前战役暂无可用审案小游戏卷宗</p>';
    }
    clearToc();
    updateScrollUi();
    return;
  }
  const art = ARTICLES.find(a => a.type === type && a.year === year);
  if (!art) {
    stage.innerHTML = '<p class="empty">本期暂无内容</p>';
    buildToc(null, type);
    return;
  }
  const theme = type === "报纸" ? "newspaper" : (type === "电影剧本" ? "movie" : "magazine");
  stage.innerHTML = `<article class="paper view-${theme}">${art.html}</article>`;
  const paperEl = stage.querySelector(".paper");
  enhanceArticleLayout(paperEl, art);
  buildToc(paperEl, type);
  if (!tocInitDone && !tocBtn.hidden) {
    tocInitDone = true;
    if (window.innerWidth >= 1460) showToc(true);
  }
  renderCharts(stage);
  bindMapTips(stage);
  updateScrollUi();
}

document.querySelectorAll(".years .nav-btn[data-dir]").forEach(b => b.addEventListener("click", () => {
  if (type == null) return;
  const years = yearsOf(type);
  const i = years.indexOf(year);
  const n = b.dataset.dir === "prev" ? i - 1 : i + 1;
  if (n >= 0 && n < years.length) {
    year = years[n];
    yearSelect.value = year;
    render();
    window.scrollTo({ top: 0 });
  }
}));

yearSelect.addEventListener("change", () => {
  year = parseInt(yearSelect.value, 10);
  render();
  window.scrollTo({ top: 0 });
});

// 初始化剧本工坊与宪法专页引擎
if (window.MovieStudio && MOVIE_STUDIO && MOVIE_STUDIO.catalog) {
  window.MovieStudio.init(MOVIE_STUDIO);
}
if (window.CrimeGame && CRIME_GAME) {
  window.CrimeGame.init(CRIME_GAME);
}
if (window.ConstitutionView) {
  window.ConstitutionView.init(CONSTITUTIONS, {
    onSelectYear: y => {
      year = Number(y);
      if (yearSelect) yearSelect.value = String(year);
      render();
    }
  });
}
if (window.AnthologyView) {
  window.AnthologyView.init(ANTHOLOGY, ARTICLES, {
    renderChartsForYear: (root, yr, keep) => renderCharts(root, yr, keep),
    bindMapTipsForYear: (root, yr) => bindMapTips(root, yr),
    disposeCharts: within => disposeCharts(within),
    hideMapTip: () => { mapTip.style.display = "none"; },
    buildCustomToc: (title, items) => buildCustomToc(title, items),
    clearToc: () => clearToc(),
    updateScrollUi: () => updateScrollUi(),
  });
}
// 默认始终锚定最新「报纸」(即使已生成封档总评), 无报纸时再按页签顺序回退
const firstKind = has("报纸") ? "报纸" : kinds.find(k => has(k));
if (firstKind) {
  buildTabs();
  selectType(firstKind);
}
</script>
</body>
</html>
"""


_SCRIPT_META_MEDIUM_RE = re.compile(r"媒介:\s*(stage|silent|sound)")
_SCRIPT_IT_LINE_RE = re.compile(r"^>\s*【字幕卡】(.+)$")


def _inline_md_html(text):
    """行内 Markdown 转义与粗斜体渲染（用于梗概/剧本结构化块内文本）。"""
    s = html.escape(text or "")
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"\*(.+?)\*", r"<em>\1</em>", s)
    return s


def render_movie_html(md_text):
    """电影剧情梗概渲染: .script-wrap.synopsis-mode 梗概精排。"""
    raw = str(md_text or "").replace("\r\n", "\n").replace("\r", "\n")
    medium = "sound"
    m_med = _SCRIPT_META_MEDIUM_RE.search(raw[:400])
    if m_med:
        medium = m_med.group(1)
    elif "默片影戏" in raw[:600]:
        medium = "silent"
    elif "舞台新剧" in raw[:600]:
        medium = "stage"

    # 剥离顶层 HTML 注释
    body = re.sub(r"^<!--.*?-->\s*", "", raw, flags=re.S)
    lines = body.split("\n")
    out = [f'<div class="script-wrap synopsis-mode" data-medium="{medium}">']
    i = 0
    n = len(lines)
    header_done = False

    while i < n:
        s = lines[i].strip()
        if not s:
            i += 1
            continue
        if s.startswith("# "):
            out.append(f'<h1 class="masthead">{_inline_md_html(s[2:].strip())}</h1>')
            i += 1
            continue
        if not header_done and s.startswith("> "):
            card_lines = []
            while i < n and lines[i].strip().startswith("> "):
                card_lines.append(lines[i].strip()[2:].strip())
                i += 1
            header_done = True
            inner = "".join(f"<p>{_inline_md_html(cl)}</p>" for cl in card_lines)
            out.append(f'<section class="script-header-card">{inner}</section>')
            continue
        if s == "## 登场人物":
            i += 1
            cast_items = []
            while i < n:
                cur = lines[i].strip()
                if not cur:
                    i += 1
                    continue
                if cur.startswith("- "):
                    cast_items.append(f"<li>{_inline_md_html(cur[2:].strip())}</li>")
                    i += 1
                else:
                    break
            out.append(
                '<section class="script-cast-box"><h2>登场人物</h2>'
                f'<ul>{"".join(cast_items)}</ul></section>'
            )
            continue
        if s.startswith("## "):
            out.append(f'<h2 class="script-act">{_inline_md_html(s[3:].strip())}</h2>')
            i += 1
            continue
        m_it = _SCRIPT_IT_LINE_RE.match(s)
        if m_it:
            out.append(
                '<figure class="script-intertitle">'
                f'<blockquote>{_inline_md_html(m_it.group(1).strip())}</blockquote></figure>'
            )
            i += 1
            continue
        if s == "---":
            out.append("<hr>")
            i += 1
            continue
        if s in ("*— 剧情梗概完 —*", "— 剧情梗概完 —"):
            out.append(f'<div class="script-end">{html.escape(s.strip("*"))}</div>')
            i += 1
            continue
        out.append(f'<p class="synopsis-para">{_inline_md_html(s)}</p>')
        i += 1

    out.append("</div>")
    return "\n".join(out)


_PUB_DATE_RE = re.compile(r"报告日期\s*[:：]\s*(\d{4})\.(\d{1,2})\.(\d{1,2})")
_PUB_CAP_RE = re.compile(r"都城\s*[:：]\s*([^｜\r\n]+)")
_WEEKDAYS_ZH = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")


def _extract_pub_meta(kind, year, text, base_dir, raw_cache):
    """解析报纸/杂志的出版日期、星期、期号与出版地 (不写入旧版页脚 meta 字段)。
    报纸期号取日历年内周数 `第 <年份>/<周数> 期` (1..53, 避免 ISO 跨年错位);
    杂志期号取月数 `第 <年份>/<月数> 期` (1..12)。"""
    if kind not in ("报纸", "杂志"):
        return None
    head = (text or "")[:600]
    m = _PUB_DATE_RE.search(head)
    raw = raw_cache.get(year)
    if raw is None:
        rp = os.path.join(base_dir, "data", f"raw_{year}.json")
        if os.path.isfile(rp):
            try:
                with open(rp, encoding="utf-8") as rf:
                    raw = json.load(rf)
            except (OSError, ValueError):
                raw = {}
        else:
            raw = {}
        raw_cache[year] = raw
    if not m:
        return None
    try:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        dt = datetime.date(y, mo, d)
    except ValueError:
        return None
    place = ""
    if isinstance(raw, dict) and raw.get("capital"):
        place = str(raw.get("capital")).strip()
    if not place:
        mc = _PUB_CAP_RE.search(head)
        if mc:
            place = mc.group(1).strip().strip("*")
    date_zh = f"{y}年{mo}月{d}日"
    weekday = _WEEKDAYS_ZH[dt.weekday()]
    if kind == "报纸":
        week = ((dt.timetuple().tm_yday - 1) // 7) + 1
        issue_no = f"第 {y}/{week:02d} 期"
        issue_short = f"{mo}月·第{week}期"
    else:
        issue_no = f"第 {y}/{mo:02d} 期"
        issue_short = f"{mo}月刊"
    motto = ""
    if isinstance(raw, dict) and any(
        raw.get(k) for k in ("active_laws", "govt_law", "dop_law", "tag", "player_tag", "govt_key", "govt")
    ):
        try:
            import national_motto as _national_motto
            motto = _national_motto.resolve_motto(raw).get("text", "")
        except Exception:
            motto = ""
    return {
        "date": date_zh,
        "weekday": weekday,
        "issue_no": issue_no,
        "issue_short": issue_short,
        "place": place,
        "motto": motto,
    }


def _collect_entries(base_dir):
    """扫描会话文件夹下的 封档总评/报纸/杂志/电影剧本 子目录, 汇总 (类型, 年份, 渲染HTML)。

    封档总评一篇覆盖多年, `year` 取末年, 另带 `label`（起—止年）供年份下拉显示。"""
    entries = []
    raw_cache = {}
    for kind in KINDS:
        sub = os.path.join(base_dir, kind)
        if not os.path.isdir(sub):
            continue
        for fn in sorted(os.listdir(sub)):
            if kind == "封档总评":
                m = EPILOGUE_FILE_RE.match(fn)
            else:
                m = FILE_RE.match(fn)
            if not m:
                continue
            if kind == "封档总评":
                year = int(m.group(2))
                label = f"{int(m.group(1))}—{year} 年"
            else:
                year = int(m.group(2))
                label = ""
            path = os.path.join(sub, fn)
            try:
                with open(path, encoding="utf-8") as f:
                    text = f.read()
            except OSError:
                continue
            rendered = (render_movie_html(text) if kind == "电影剧本"
                        else md_to_html(text, is_newspaper=(kind == "报纸")))
            entry = {
                "type": kind,
                "year": year,
                "html": rendered,
            }
            if label:
                entry["label"] = label
            pub = _extract_pub_meta(kind, year, text, base_dir, raw_cache)
            if pub:
                entry["pub"] = pub
            entries.append(entry)
    entries.sort(key=lambda e: (e["type"], e["year"]))
    return entries


def _collect_movie_studio_data(base_dir, folder):
    """汇总剧本工坊所需数据：12大类词库 + 每年 V3 史料锚点 + 已生成多版本剧本。"""
    port = 18360
    try:
        with open(os.path.join(SCRIPT_DIR, "config.json"), encoding="utf-8") as f:
            cfg = json.load(f)
        port = int(cfg.get("movie_server_port") or 18360)
    except Exception:
        pass

    try:
        import movie_catalog as MC
        import movie as MV
        catalog = MC.public_catalog_payload()
    except Exception:
        return {"folder": folder, "server_port": port, "catalog": None, "years": {}, "scripts": {}}

    data_dir = os.path.join(base_dir, "data")
    years_map = {}
    all_years = set()
    if os.path.isdir(data_dir):
        for fn in sorted(os.listdir(data_dir)):
            m = re.fullmatch(r"raw_(\d{4})\.json", fn)
            if not m:
                continue
            yr = int(m.group(1))
            all_years.add(yr)
            try:
                with open(os.path.join(data_dir, fn), encoding="utf-8") as f:
                    raw = json.load(f)
            except (OSError, ValueError):
                continue
            mag = None
            mp = os.path.join(data_dir, f"magazine_data_{yr}.json")
            if os.path.isfile(mp):
                try:
                    with open(mp, encoding="utf-8") as f:
                        mag = json.load(f)
                except (OSError, ValueError):
                    mag = None
            try:
                years_map[str(yr)] = MC.extract_year_studio_context(raw, mag)
            except Exception:
                continue

    movie_dir = os.path.join(base_dir, "电影剧本")
    if os.path.isdir(movie_dir):
        for fn in sorted(os.listdir(movie_dir)):
            m = MV.MOVIE_FILE_RE.match(fn)
            if m:
                all_years.add(int(m.group(1)))

    scripts_map = {}
    for yr in sorted(all_years):
        try:
            rows = MV.list_year_scripts(base_dir, yr, include_html=True)
            if rows:
                scripts_map[str(yr)] = rows
        except Exception:
            continue

    return {
        "folder": folder,
        "server_port": port,
        "catalog": catalog,
        "years": years_map,
        "scripts": scripts_map,
    }


def _collect_crime_game_data(base_dir, folder):
    """汇总互动罪案侦审小游戏数据：v2 多案卷宗包（编译态）+ v2 已审结记录 + 旧版卷宗年份告警。"""
    port = 18360
    cfg = {}
    try:
        with open(os.path.join(SCRIPT_DIR, "config.json"), encoding="utf-8") as f:
            cfg = json.load(f)
        port = int(cfg.get("movie_server_port") or 18360)
    except Exception:
        pass
    data_dir = os.path.join(base_dir, "data")
    years_map = {}
    records_map = {}
    stale_years = []
    base_ret = {"folder": folder, "server_port": port, "protocol": 2,
                "years": years_map, "records": records_map, "stale_years": stale_years}
    if not os.path.isdir(data_dir):
        return base_ret
    try:
        import crime_game as CG
    except Exception:
        return base_ret
    for fn in sorted(os.listdir(data_dir)):
        m = re.fullmatch(r"crime_case_(\d{4})\.json", fn)
        if not m:
            continue
        yr = int(m.group(1))
        try:
            with open(os.path.join(data_dir, fn), encoding="utf-8") as f:
                raw_b = json.load(f)
            cases = raw_b.get("cases") or []
            is_v2 = raw_b.get("version") == 2 and bool(cases) and all(
                isinstance(c, dict) and c.get("law_context") for c in cases
            )
            if not is_v2:
                stale_years.append(yr)
                try:
                    import journal
                    journal.log(f"[htmlview] {folder} {yr} 年罪案卷宗包为旧版或缺法律上下文，请在游戏内重新生成该年卷宗以启用 v2 侦审玩法")
                except Exception:
                    pass
                continue
            import copy as _copy
            enriched = _copy.deepcopy(raw_b)
            for c in enriched["cases"]:
                CG.ensure_case_law_context(c, base_dir=base_dir, year=yr, cfg=cfg)
            comp = CG.compile_bundle(enriched, cfg=cfg)
            if comp:
                years_map[str(yr)] = comp
        except Exception as e:
            stale_years.append(yr)
            try:
                import journal
                journal.log(f"[htmlview] {folder} {yr} 年罪案卷宗包编译失败（已跳过）：{e}")
            except Exception:
                pass
            continue
        try:
            recs = CG.load_game_records(base_dir, yr)
            if recs:
                records_map[str(yr)] = CG.publicize_records(recs)
        except Exception:
            pass
    return base_ret


def _collect_constitution_data(base_dir):
    """读取会话 data/constitution_<年份>.json (右侧宪法悬浮窗的数据源)。

    由 journal.write_constitution_json 每年落盘一份; 无该文件的会话返回空表,
    页面不显示悬浮窗。返回 {"1842": {...}, ...}。"""
    out = {}
    data_dir = os.path.join(base_dir, "data")
    if not os.path.isdir(data_dir):
        return out
    for fn in sorted(os.listdir(data_dir)):
        m = re.fullmatch(r"constitution_(\d{4})\.json", fn)
        if not m:
            continue
        try:
            with open(os.path.join(data_dir, fn), encoding="utf-8") as f:
                payload = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(payload, dict) and payload.get("groups"):
            out[m.group(1)] = payload
    return out


def _parse_literacy(v):
    """识字率字段 ("9.58%" 或数值) → 浮点; 失败返回 None。"""
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        try:
            return float(v.rstrip("%").strip())
        except ValueError:
            return None
    return None


# 东亚国家名单 (与 journal_save._EAST_ASIAN_NAME_HINTS 保持同步;
# 用于股市涨跌颜色约定: 东亚红涨绿跌, 其余绿涨红跌)
_EAST_ASIAN_NAME_HINTS = ("大清", "日本", "德川", "朝鲜", "韩国", "大韩", "越南",
                          "大南", "安南", "琉球", "西藏", "蒙古", "中华", "中国")


def _is_east_asian(name):
    """玩家国名是否东亚国家 (子串命中任一即算)。"""
    if not name:
        return False
    return any(h in name for h in _EAST_ASIAN_NAME_HINTS)


def _clean_monthly(monthly):
    """月K 序列 → [{m, open, high, low, close, turnover}, …]。

    数据来自 journal_save._stock_monthly_ohlc: 每年 12 根, 开=上月收、收=链式
    价格; turnover 为月换手率 (程序模拟口径, 见 journal_save._attach_turnover),
    阅读页乘公司股本即成交量。"""
    out = []
    for mo in monthly or []:
        if not isinstance(mo, dict):
            continue
        m = mo.get("m")
        tn = mo.get("turnover")
        if not isinstance(m, int) or isinstance(m, bool):
            continue
        if not all(isinstance(mo.get(k), (int, float))
                   for k in ("open", "high", "low", "close")):
            continue
        if not isinstance(tn, (int, float)):
            continue
        out.append({"m": m,
                    "open": mo["open"], "high": mo["high"],
                    "low": mo["low"], "close": mo["close"],
                    "turnover": tn})
    return out


def _collect_chart_data(base_dir):
    """读取会话 data/raw_*.json, 汇总图表历史:
    macro: 逐年 GDP/人口/生活水平/识字率;
    stock: 各标的逐年开收高低 (地方企业按 enterprise_id, 国家级公司按 cid 键控);
    exchange: 交易所指数逐年开收高低 (自开市年连续);
    market: 逐年大盘概况 (涨跌家数/均值/领涨领跌/市场事件)。
    附带 player/capital (交易所指数命名用: 市场中心州首府 hub 名) 与
    palette ("east" 红涨绿跌 / "west" 绿涨红跌, 由玩家国名判定)。
    个股价格与宏观 GDP/实际GDP 均按「当年汇率」换算为主币 (游戏镑 × 1英镑兑
    X主币, 与报纸正文 format_money 同口径); 交易所指数是点数, 不换算。
    返回 {"macro": [...], "stock": [...], "exchange": [...], "market": [...],
          "currency": "...", "player": "...", "capital": "...", "palette": "...",
          "unit": "..."}。
    结果同时落盘为 data/history.json (供程序直接读取)。"""
    data_dir = os.path.join(base_dir, "data")
    macro = []
    stock = {}
    exchange = []
    market = []
    currency = ""
    player = ""
    capital = ""
    rates = {}      # year → 1英镑兑主币 (当年汇率)
    if not os.path.isdir(data_dir):
        return {"macro": macro, "stock": [], "exchange": exchange,
                "market": market, "currency": currency, "player": player,
                "capital": capital, "unit": currency,
                "palette": "east" if _is_east_asian(
                    player or os.path.basename(base_dir)) else "west"}
    for fn in sorted(os.listdir(data_dir)):
        m = re.fullmatch(r"raw_(\d{4})\.json", fn)
        if not m:
            continue
        try:
            with open(os.path.join(data_dir, fn), encoding="utf-8") as f:
                raw = json.load(f)
        except (OSError, ValueError):
            continue
        year = int(m.group(1))
        currency = currency or (raw.get("currency") or "")
        # 当年汇率 (1英镑兑主币): 个股价格与宏观金额换算用
        _cur = raw.get("currency") or currency or ""
        if _cur:
            _r = (((raw.get("exchange_rates") or {}).get("rates") or {})
                  .get(_cur) or {}).get("rate")
            if isinstance(_r, (int, float)) and _r > 0:
                rates[year] = _r
        if raw.get("player"):
            player = raw["player"]       # 取最新年国名
        if raw.get("capital"):
            capital = raw["capital"]     # 取最新年首都 hub 名
        lit = _parse_literacy(raw.get("literacy"))
        pi = raw.get("price_index") or {}
        macro.append({
            "year": year,
            # 游戏镑原值, 循环后统一按当年汇率换算为主币 (与正文 GDP 同口径)
            "gdp": raw.get("gdp"),
            "pop": raw.get("pop"),
            "sol": raw.get("sol"),
            "literacy": lit,
            # 问题3 (v4 2026): 实际GDP/通胀率; 实际GDP 同为游戏镑, 循环后一并换算
            "gdp_real": pi.get("real_gdp") if isinstance(pi.get("real_gdp"), (int, float)) else None,
            "inflation": pi.get("inflation") if isinstance(pi.get("inflation"), (int, float)) else None,
        })
        sm = raw.get("stock_market") or {}
        market.append({
            "year": year,
            "advancers": sm.get("advancers"),
            "decliners": sm.get("decliners"),
            "avg_change": sm.get("avg_change"),
            "top_gainer": sm.get("top_gainer"),
            "top_loser": sm.get("top_loser"),
            "first_year": sm.get("first_year"),
            "events": sm.get("events") or [],
        })
        ex = sm.get("exchange_index") or {}
        if isinstance(ex, dict) and ex.get("close") is not None \
                and all(ex.get(k) is not None for k in ("open", "high", "low")):
            exchange.append({
                "year": year,
                "open": ex["open"], "high": ex["high"],
                "low": ex["low"], "close": ex["close"],
                "change_pct": ex.get("change_pct"),
                "monthly": _clean_monthly(ex.get("monthly")),
                # 指数成交量口径: 当年在册公司股本合计 × 指数换手率
                "shares": sum(c.get("shares") or 0
                              for c in (sm.get("companies") or [])
                              if isinstance(c.get("shares"), (int, float))),
            })
        for c in sm.get("companies") or []:
            name = c.get("name")
            if not name:
                continue
            if c.get("enterprise_id"):
                key = c["enterprise_id"]
            elif c.get("cid") is not None:
                key = "cid:%s" % c["cid"]   # 国家级公司按存档 id 键控, 改名不断链
            else:
                continue
            rec = stock.setdefault(key, {
                "id": key, "name": name, "orig": None,
                "kind": c.get("kind"),
                "state": c.get("state"), "industries": c.get("industries"),
                "scope": None,
                "rows": [],
            })
            rec["name"] = name   # 企业改名后图表沿用最新名
            # 企业改名后标注前身名
            nh = c.get("name_history") or []
            if nh and nh[0].get("name") != name and not rec.get("orig"):
                rec["orig"] = nh[0].get("name")
            if rec.get("kind") is None:
                rec["kind"] = c.get("kind")
            if rec.get("state") is None:
                rec["state"] = c.get("state")
            if rec.get("industries") is None:
                rec["industries"] = c.get("industries")
            rec["scope"] = _stock_scope_text(c)   # 经营范围随兼并逐年更新
            if all(c.get(k) is not None
                   for k in ("open", "high", "low", "close")):
                rec["rows"].append({
                    "year": year,
                    "open": c["open"], "high": c["high"],
                    "low": c["low"], "close": c["close"],
                    "change_pct": c.get("change_pct"),
                    "band": c.get("band"), "note": c.get("note"),
                    # 月K (12 根/年, journal_save._stock_monthly_ohlc 产出)
                    "monthly": _clean_monthly(c.get("monthly")),
                    # 股本/市值: 成交量与市值副图的口径 (游戏内数值, 同一年内不变)
                    "shares": c.get("shares"),
                    "market_cap": c.get("market_cap"),
                })
    macro.sort(key=lambda r: r["year"])
    market.sort(key=lambda r: r["year"])
    exchange.sort(key=lambda r: r["year"])
    for rec in stock.values():
        rec["rows"].sort(key=lambda r: r["year"])
    # 金额序列统一按「当年汇率」换算为主币 (游戏镑 × 1英镑兑X主币, 与报纸正文
    # format_money 同口径): 宏观 GDP/实际GDP 与个股价格同源同尺度, 避免正文
    # 写 34.97亿里拉而图里画 918.2万。
    for r in macro:
        rate = rates.get(r["year"])
        if rate and rate != 1.0:
            for k in ("gdp", "gdp_real"):
                if isinstance(r.get(k), (int, float)):
                    r[k] = round(r[k] * rate, 2)
    for rec in stock.values():
        for r in rec["rows"]:
            rate = rates.get(r["year"])
            if rate and rate != 1.0:
                r["open"] = round(r["open"] * rate, 2)
                r["high"] = round(r["high"] * rate, 2)
                r["low"] = round(r["low"] * rate, 2)
                r["close"] = round(r["close"] * rate, 2)
                for mo in r.get("monthly") or []:
                    for k in ("open", "high", "low", "close"):
                        mo[k] = round(mo[k] * rate, 2)
    # 交易所指数是点数, 年线与月线都不乘汇率 (与个股/宏观的金额口径不同)
    stocks_out = list(stock.values())
    stocks_out.sort(key=lambda r: (r["rows"][0]["year"] if r["rows"] else 9999,
                                   r["name"]))
    return {"macro": macro, "stock": stocks_out, "exchange": exchange,
            "market": market, "currency": currency, "player": player,
            "capital": capital, "unit": currency,
            "palette": "east" if _is_east_asian(
                player or os.path.basename(base_dir)) else "west"}


def _write_history_json(base_dir, charts):
    """把汇总图表历史落盘为 data/history.json, 供程序直接读取 (需求4)。"""
    import datetime
    data_dir = os.path.join(base_dir, "data")
    try:
        os.makedirs(data_dir, exist_ok=True)
    except OSError:
        return None
    out = dict(charts)
    out["stocks"] = out.pop("stock", [])   # 对外 API 用 stocks, 内部 JS 沿用 stock
    out["updated"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    path = os.path.join(data_dir, "history.json")
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except OSError:
        return None
    return path


# ---------------------------------------------------------------------------
# 社论疆域图 (报纸): 服务端 matplotlib 渲染 SVG, 内嵌进阅读页
# 优先加载 data/map_province_grid.npz + data/map_province_meta.json（由
# tools/build_province_grid.py 从游戏原生 8192x3616 provinces.png 构建，
# 支持分裂州区块级精度 + 拓扑共享弧 Chaikin 平滑）；若缺失则降级回仓库根
# state_geojson.json。
# ---------------------------------------------------------------------------

_MAP_SHAPES = None


def _expand_province_ranges(provs):
    """将 V3 存档游程编码 [start, extra, ...] 展开为区块 pid 列表。"""
    if not provs:
        return []
    out = []
    n = len(provs)
    i = 0
    while i + 1 < n:
        st = int(provs[i])
        ex = int(provs[i + 1])
        out.extend(range(st, st + ex + 1))
        i += 2
    return out


def _map_shapes():
    """加载地图几何数据:
    优先返回全分辨率区块栅格模式 ("mode": "grid")，缺失时回退到旧版
    state_geojson.json ("mode": "geojson")。均缺失或解析失败返回 None。"""
    global _MAP_SHAPES
    if _MAP_SHAPES is not None:
        return _MAP_SHAPES

    npz_p = os.path.join(SCRIPT_DIR, "data", "map_province_grid.npz")
    meta_p = os.path.join(SCRIPT_DIR, "data", "map_province_meta.json")
    if os.path.exists(npz_p) and os.path.exists(meta_p):
        try:
            with np.load(npz_p) as z:
                grid = z["grid"]
            with open(meta_p, encoding="utf-8") as f:
                meta = json.load(f)
            region_to_pids = meta.get("region_to_pids") or {}
            region_list = sorted(region_to_pids.keys())
            max_pid = 0
            for pids in region_to_pids.values():
                if pids:
                    mp = max(pids)
                    if mp > max_pid:
                        max_pid = mp
            base_lut = np.zeros(max_pid + 2, dtype=np.int32)
            for idx, rk in enumerate(region_list):
                lbl = 10000 + idx
                for pid in region_to_pids[rk]:
                    base_lut[pid + 1] = lbl
            _MAP_SHAPES = {
                "mode": "grid",
                "grid": grid,
                "width": int(meta.get("width") or grid.shape[1]),
                "height": int(meta.get("height") or grid.shape[0]),
                "region_to_pids": region_to_pids,
                "region_bbox": meta.get("region_bbox") or {},
                "region_point": meta.get("region_point") or {},
                "points": meta.get("region_point") or {},
                "region_list": region_list,
                "base_lut": base_lut,
            }
            return _MAP_SHAPES
        except (OSError, ValueError, KeyError):
            pass

    p = os.path.join(SCRIPT_DIR, "state_geojson.json")
    if os.path.exists(p):
        try:
            with open(p, encoding="utf-8") as f:
                raw = json.load(f)
            shapes = {}
            points = {}
            for feat in raw.get("features") or []:
                rid = feat.get("id")
                if not rid:
                    continue
                polys = [np.array(poly) for poly in (feat.get("polys") or [])
                         if len(poly) >= 4]
                if polys:
                    shapes[rid] = polys
                pt = feat.get("point")
                if pt and len(pt) == 2:
                    points[rid] = pt
            _MAP_SHAPES = {
                "mode": "geojson",
                "shapes": shapes,
                "points": points,
                "width": raw.get("width") or 2048,
                "height": raw.get("height") or 904,
            }
            return _MAP_SHAPES
        except (OSError, ValueError):
            pass
    _MAP_SHAPES = None
    return None


def _load_year_map_data(base_dir, year):
    """读 data/raw_<年>.json 的 "map" 字段; 无则返回 None。"""
    p = os.path.join(base_dir, "data", f"raw_{year}.json")
    if not os.path.exists(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            return (json.load(f) or {}).get("map")
    except (OSError, ValueError):
        return None


# 疆域图 SVG 落盘缓存: render_map_svg 只依赖 (map_data, shapes), 而 map_data 取自
# 当年 raw_<年>.json 的 map 字段、几何源是仓库内静态文件, 两者在两次重建之间不变。
# 缓存后每次重建只需渲染新增年份, 其余年份直接读盘。
_MAP_SVG_CACHE_VERSION = "1"
_MAP_SVG_SOURCE_FILES = (("data", "map_province_grid.npz"),
                         ("data", "map_province_meta.json"),
                         ("state_geojson.json",))


def _map_shapes_fingerprint():
    """几何源指纹: 栅格缓存/回退 geojson 的 size+mtime, 任一变化即失效。"""
    parts = []
    for rel in _MAP_SVG_SOURCE_FILES:
        try:
            st = os.stat(os.path.join(SCRIPT_DIR, *rel))
            parts.append(f"{'/'.join(rel)}:{st.st_size}:{st.st_mtime_ns}")
        except OSError:
            parts.append(f"{'/'.join(rel)}:-")
    return "|".join(parts)


def _map_svg_key(md, shapes_fp):
    payload = json.dumps(md, sort_keys=True, ensure_ascii=False)
    raw = f"{_MAP_SVG_CACHE_VERSION}|{shapes_fp}|{payload}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def _map_svg_cache_paths(base_dir, year):
    data_dir = os.path.join(base_dir, "data")
    return (os.path.join(data_dir, f"map_svg_{year}.svg"),
            os.path.join(data_dir, f"map_svg_{year}.key"))


def _read_cached_map_svg(base_dir, year, key):
    svg_p, key_p = _map_svg_cache_paths(base_dir, year)
    try:
        with open(key_p, encoding="utf-8") as f:
            if f.read().strip() != key:
                return None
        with open(svg_p, encoding="utf-8") as f:
            svg = f.read()
    except (OSError, ValueError):
        return None
    return svg or None


def _write_cached_map_svg(base_dir, year, key, svg):
    """先写 svg 再写 key: key 只在 svg 就位后才生效, 中途失败不会留下错配的缓存。"""
    svg_p, key_p = _map_svg_cache_paths(base_dir, year)
    tag = f"{os.getpid()}.{threading.get_ident()}"
    try:
        os.makedirs(os.path.dirname(svg_p), exist_ok=True)
    except OSError:
        return
    for path, text in ((svg_p, svg), (key_p, key)):
        tmp = f"{path}.{tag}.tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(text)
            os.replace(tmp, path)
        except OSError:
            try:
                os.remove(tmp)
            except OSError:
                pass
            return


def _chaikin_open(pts, iters=2):
    """端点固定的 Chaikin 切角平滑（保持共享弧拓扑节点不漂移）。"""
    if len(pts) <= 2:
        return pts
    cur = pts
    for _ in range(iters):
        nxt = [cur[0]]
        for i in range(len(cur) - 1):
            x0, y0 = cur[i]
            x1, y1 = cur[i + 1]
            nxt.append((0.75 * x0 + 0.25 * x1, 0.75 * y0 + 0.25 * y1))
            nxt.append((0.25 * x0 + 0.75 * x1, 0.25 * y0 + 0.75 * y1))
        nxt.append(cur[-1])
        cur = nxt
    return cur


def _chaikin_closed(pts, iters=2):
    """闭合环（无交点的独立岛屿/湖泊）Chaikin 平滑。"""
    n = len(pts)
    if n < 3:
        return pts
    cur = pts
    for _ in range(iters):
        nxt = []
        m = len(cur)
        for i in range(m):
            x0, y0 = cur[i]
            x1, y1 = cur[(i + 1) % m]
            nxt.append((0.75 * x0 + 0.25 * x1, 0.75 * y0 + 0.25 * y1))
            nxt.append((0.25 * x0 + 0.75 * x1, 0.25 * y0 + 0.75 * y1))
        cur = nxt
    return cur


def _rdp_simplify(pts, tol):
    """Ramer-Douglas-Peucker 折线简化（保持首尾端点不变）。"""
    if len(pts) <= 2 or tol <= 0:
        return pts
    tol2 = tol * tol
    stack = [(0, len(pts) - 1)]
    keep = [False] * len(pts)
    keep[0] = True
    keep[-1] = True
    while stack:
        a, b = stack.pop()
        if b - a <= 1:
            continue
        ax, ay = pts[a]
        bx, by = pts[b]
        dx, dy = bx - ax, by - ay
        d2 = dx * dx + dy * dy
        best_i = -1
        best_dist = -1.0
        for i in range(a + 1, b):
            px, py = pts[i]
            if d2 == 0.0:
                dist = (px - ax) ** 2 + (py - ay) ** 2
            else:
                t = ((px - ax) * dx + (py - ay) * dy) / d2
                if t < 0.0:
                    t = 0.0
                elif t > 1.0:
                    t = 1.0
                qx, qy = ax + t * dx, ay + t * dy
                dist = (px - qx) ** 2 + (py - qy) ** 2
            if dist > best_dist:
                best_dist = dist
                best_i = i
        if best_dist > tol2 and best_i >= 0:
            keep[best_i] = True
            stack.append((a, best_i))
            stack.append((best_i, b))
    return [pts[i] for i, k in enumerate(keep) if k]


def _extract_smooth_polygons(crop, vx0, vy0, stride=1, chaikin_iters=2, simplify_tol=0.55):
    """从标签栅格 crop (H, W) 提取拓扑无缝的平滑多边形环。
    返回 {label_id: [ring_ndarray, ...]}，其中每个 ring 是 Nx2 全局像素坐标；
    外环与内环（湖泊/飞地）保持相反绕向，可直接拼成 matplotlib Path 镂空渲染。"""
    H, W = crop.shape
    pad = np.zeros((H + 2, W + 2), dtype=crop.dtype)
    pad[1:-1, 1:-1] = crop

    # 1. 向量化找出所有不同标签间的水平/垂直边界微段
    top_diff = pad[1:-1, 1:-1] != pad[:-2, 1:-1]
    bot_diff = pad[1:-1, 1:-1] != pad[2:, 1:-1]
    left_diff = pad[1:-1, 1:-1] != pad[1:-1, :-2]
    right_diff = pad[1:-1, 1:-1] != pad[1:-1, 2:]

    # 2. 按标签收集有向边（保持当前标签区域在前进方向的右侧），同时建立全局无向边图
    #    用于识别三岔/多岔拓扑交点（deg != 2）
    dir_edges = {}
    undir_adj = {}

    def _add_undir(u, v):
        s = undir_adj.get(u)
        if s is None:
            undir_adj[u] = {v}
        else:
            s.add(v)
        s = undir_adj.get(v)
        if s is None:
            undir_adj[v] = {u}
        else:
            s.add(u)

    def _add_dir(lbl, u, v):
        d = dir_edges.get(lbl)
        if d is None:
            dir_edges[lbl] = {u: [v]}
        else:
            lst = d.get(u)
            if lst is None:
                d[u] = [v]
            else:
                lst.append(v)

    ys, xs = np.nonzero(top_diff)
    lbls = crop[ys, xs]
    for r, c, lbl in zip(ys.tolist(), xs.tolist(), lbls.tolist()):
        if lbl:
            u, v = (c, r), (c + 1, r)
            _add_dir(lbl, u, v)
            _add_undir(u, v)

    ys, xs = np.nonzero(bot_diff)
    lbls = crop[ys, xs]
    for r, c, lbl in zip(ys.tolist(), xs.tolist(), lbls.tolist()):
        if lbl:
            u, v = (c + 1, r + 1), (c, r + 1)
            _add_dir(lbl, u, v)
            _add_undir(u, v)

    ys, xs = np.nonzero(left_diff)
    lbls = crop[ys, xs]
    for r, c, lbl in zip(ys.tolist(), xs.tolist(), lbls.tolist()):
        if lbl:
            u, v = (c, r + 1), (c, r)
            _add_dir(lbl, u, v)
            _add_undir(u, v)

    ys, xs = np.nonzero(right_diff)
    lbls = crop[ys, xs]
    for r, c, lbl in zip(ys.tolist(), xs.tolist(), lbls.tolist()):
        if lbl:
            u, v = (c + 1, r), (c + 1, r + 1)
            _add_dir(lbl, u, v)
            _add_undir(u, v)

    junctions = {v for v, nbrs in undir_adj.items() if len(nbrs) != 2}
    arc_cache = {}

    def _smooth_arc(pts):
        # 用规范方向做缓存键，确保相邻两个州共享完全一致的平滑顶点序列
        fwd = pts[0] <= pts[-1]
        key = tuple(pts) if fwd else tuple(reversed(pts))
        cached = arc_cache.get(key)
        if cached is None:
            sm = _chaikin_open(list(key), chaikin_iters)
            sm = _rdp_simplify(sm, simplify_tol)
            arc_cache[key] = sm
            cached = sm
        return cached if fwd else list(reversed(cached))

    result = {}
    for lbl, emap in dir_edges.items():
        # 复制出边列表，追踪所有闭合环
        rem = {u: list(vs) for u, vs in emap.items()}
        rings = []
        for start_u in list(rem.keys()):
            while rem.get(start_u):
                u = start_u
                v = rem[u].pop()
                ring = [u, v]
                prev_u = u
                cur = v
                while cur != start_u:
                    outs = rem.get(cur)
                    if not outs:
                        break
                    if len(outs) == 1:
                        nxt = outs.pop()
                    else:
                        # 棋盘格对角交点消歧：优先向右转（顺时针紧贴本区域内部）
                        dx, dy = cur[0] - prev_u[0], cur[1] - prev_u[1]
                        pref = ((-dy, dx), (dx, dy), (dy, -dx))
                        pick_i = 0
                        best_rank = 99
                        for idx_o, cand in enumerate(outs):
                            cd = (cand[0] - cur[0], cand[1] - cur[1])
                            rank = pref.index(cd) if cd in pref else 3
                            if rank < best_rank:
                                best_rank = rank
                                pick_i = idx_o
                        nxt = outs.pop(pick_i)
                    ring.append(nxt)
                    prev_u, cur = cur, nxt
                if len(ring) < 4 or ring[-1] != ring[0]:
                    continue
                ring_v = ring[:-1]
                j_idx = [i for i, pt in enumerate(ring_v) if pt in junctions]
                if not j_idx:
                    sm = _chaikin_closed(ring_v, chaikin_iters)
                    sm = _rdp_simplify(sm + [sm[0]], simplify_tol)[:-1]
                    if len(sm) < 3:
                        continue
                    out_pts = sm
                else:
                    n = len(ring_v)
                    out_pts = []
                    for k in range(len(j_idx)):
                        a = j_idx[k]
                        b = j_idx[(k + 1) % len(j_idx)]
                        if a < b:
                            seg = ring_v[a : b + 1]
                        else:
                            seg = ring_v[a:] + ring_v[: b + 1]
                        sm = _smooth_arc(seg)
                        out_pts.extend(sm[:-1])
                    if len(out_pts) < 3:
                        continue
                arr = np.empty((len(out_pts) + 1, 2), dtype=np.float64)
                for idx_p, (px, py) in enumerate(out_pts):
                    arr[idx_p, 0] = vx0 + px * stride
                    arr[idx_p, 1] = vy0 + py * stride
                arr[-1] = arr[0]
                rings.append(arr)
        if rings:
            result[lbl] = rings
    return result


def _rings_to_path(rings):
    """将同一区域的若干闭合环（外环+内环）合成单个 matplotlib Path。"""
    from matplotlib.path import Path as MplPath

    verts = []
    codes = []
    for ring in rings:
        n = len(ring)
        if n < 4:
            continue
        verts.append(ring)
        c = np.full(n, MplPath.LINETO, dtype=np.uint8)
        c[0] = MplPath.MOVETO
        c[-1] = MplPath.CLOSEPOLY
        codes.append(c)
    if not verts:
        return None
    return MplPath(np.vstack(verts), np.concatenate(codes))


def _map_viewport(regions, shapes, pad=0.15, states_detail=None):
    """若干州域键 → 视野框 (x0,y0,x1,y1)（像素坐标, 外扩 pad）。"""
    if shapes.get("mode") == "grid":
        bboxes = shapes.get("region_bbox") or {}
        map_w = shapes.get("width") or 8192
        map_h = shapes.get("height") or 3616
        # 若包含分裂州，基于实际拥有的区块精确求 bbox；否则直接汇总 region_bbox
        has_split = bool(states_detail and any(
            (states_detail.get(r) or {}).get("provs") for r in regions
        ))
        x0 = y0 = float("inf")
        x1 = y1 = float("-inf")
        if has_split:
            grid = shapes["grid"]
            r2p = shapes.get("region_to_pids") or {}
            own_pids = set()
            for r in regions:
                provs = (states_detail.get(r) or {}).get("provs")
                if provs:
                    own_pids.update(_expand_province_ranges(provs))
                else:
                    own_pids.update(r2p.get(r) or ())
            if own_pids:
                # 先用粗略 region_bbox 限定扫描范围，避免全图扫描
                rx0, ry0, rx1, ry1 = map_w, map_h, 0, 0
                for r in regions:
                    bb = bboxes.get(r)
                    if bb:
                        rx0 = min(rx0, bb[0]); ry0 = min(ry0, bb[1])
                        rx1 = max(rx1, bb[2]); ry1 = max(ry1, bb[3])
                if rx1 > rx0 and ry1 > ry0:
                    sub = grid[ry0:ry1:2, rx0:rx1:2]
                    max_p = max(own_pids) + 2
                    mask_lut = np.zeros(max(max_p, int(sub.max()) + 2), dtype=np.bool_)
                    for p in own_pids:
                        if p + 1 < len(mask_lut):
                            mask_lut[p + 1] = True
                    ys, xs = np.nonzero(mask_lut[sub])
                    if len(xs):
                        x0 = float(rx0 + int(xs.min()) * 2)
                        x1 = float(rx0 + int(xs.max()) * 2 + 2)
                        y0 = float(ry0 + int(ys.min()) * 2)
                        y1 = float(ry0 + int(ys.max()) * 2 + 2)
        if x1 <= x0 or y1 <= y0:
            for r in regions:
                bb = bboxes.get(r)
                if not bb:
                    continue
                x0 = min(x0, bb[0]); y0 = min(y0, bb[1])
                x1 = max(x1, bb[2]); y1 = max(y1, bb[3])
        if x1 <= x0 or y1 <= y0:
            return None
        dx, dy = (x1 - x0) * pad, (y1 - y0) * pad
        return (
            max(0.0, x0 - dx),
            max(0.0, y0 - dy),
            min(float(map_w), x1 + dx),
            min(float(map_h), y1 + dy),
        )

    x0 = y0 = float("inf")
    x1 = y1 = float("-inf")
    for r in regions:
        for poly in shapes.get("shapes", {}).get(r, ()):
            for x, y in poly:
                x0 = min(x0, x); y0 = min(y0, y)
                x1 = max(x1, x); y1 = max(y1, y)
    if x1 <= x0 or y1 <= y0:
        return None
    dx, dy = (x1 - x0) * pad, (y1 - y0) * pad
    return (x0 - dx, y0 - dy, x1 + dx, y1 + dy)


def render_map_svg(map_data, shapes, fmt="svg"):
    """用 matplotlib 渲染疆域图 (中国地图风格: 米黄底/细边界/标题/图例/
    指北针/比例尺; 主图 + 海外附图; 四色填色; 外国首都圆点; 相邻铁路州连线)。
    优先使用全分辨率区块栅格 + 拓扑共享弧平滑（支持分裂州精确到区块）；
    若缺失栅格缓存则自动回退到 state_geojson.json。
    fmt="svg" 返回 <svg>...</svg> 字符串; fmt="png" 返回 PNG bytes; 失败返回 None。"""
    if not map_data or not shapes:
        return None
    try:
        import io
        import math
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib import font_manager
        from matplotlib.patches import PathPatch, Polygon as MplPolygon
    except Exception:
        return None

    # 中文字体: 优先楷体/宋体 (系统已装), 兜底任意 CJK 字体
    _CJK_FONTS = ("KaiTi", "SimHei", "SimSun", "Microsoft YaHei",
                  "Source Han Serif SC", "Source Han Sans CN", "Noto Sans CJK SC")
    available = {f.name for f in font_manager.fontManager.ttflist}
    fam = next((f for f in _CJK_FONTS if f in available), None)
    if fam:
        plt.rcParams["font.sans-serif"] = [fam]
    plt.rcParams["svg.fonttype"] = "none"
    plt.rcParams["axes.unicode_minus"] = False

    # ColorBrewer Pastel1 前四色 (与 journal_save.MAP_PALETTE 同源)
    _PALETTE = ["#FBB4AE", "#B3CDE3", "#CCEBC5", "#DECBE4"]
    _SEA = "#dceaf2"
    _LAND = "#efe6cf"
    _BORDER = "#c9bb9a"
    _OWN_BORDER = "#8a6d3b"

    main = map_data.get("main") or []
    overseas = map_data.get("overseas") or []
    colors = map_data.get("colors") or {}
    foreign = map_data.get("foreign_capitals") or []
    rail_links = map_data.get("rail_links") or []
    cap_rk = map_data.get("capital_region")
    player = map_data.get("player") or ""
    year = map_data.get("year")
    states_detail = map_data.get("states") or {}
    is_grid = shapes.get("mode") == "grid"
    points = dict(shapes.get("points") or {})

    view = _map_viewport(main, shapes, pad=0.15, states_detail=states_detail)
    if not view:
        return None
    vx0, vy0, vx1, vy1 = view
    data_w, data_h = vx1 - vx0, vy1 - vy0
    if data_w <= 0 or data_h <= 0:
        return None

    # 画布尺寸随视野纵横比自适应 (保持横向报纸版面, 纵向国家不至于压扁)
    target_w = 10.0
    target_h = min(8.2, max(4.6, target_w * data_h / data_w * 0.92))
    fig = plt.figure(figsize=(target_w, target_h), dpi=100)
    ax = fig.add_axes([0.02, 0.06, 0.92, 0.80])
    ax.set_xlim(vx0, vx1)
    ax.set_ylim(vy1, vy0)      # 数据 y 小=北 (图像行号向下), 反转让北朝上
    ax.set_aspect("equal")
    ax.axis("off")

    _CLIP = None

    def _clip_patch(patch):
        nonlocal _CLIP
        if _CLIP is None:
            _CLIP = plt.Rectangle((vx0, vy0), vx1 - vx0, vy1 - vy0,
                                  transform=ax.transData)
        patch.set_clip_path(_CLIP)

    # 海色背景
    ax.add_patch(MplPolygon([(vx0, vy0), (vx1, vy0), (vx1, vy1), (vx0, vy1)],
                            closed=True, facecolor=_SEA, edgecolor="none",
                            zorder=0))

    own_list = main + overseas
    own_set = set(own_list)
    map_w = shapes.get("width") or (8192 if is_grid else 2048)
    map_h = shapes.get("height") or (3616 if is_grid else 904)

    if is_grid:
        grid = shapes["grid"]
        r2p = shapes["region_to_pids"]
        lbl_lut = shapes["base_lut"].copy()
        own_id_to_rk = {}
        for idx, rk in enumerate(own_list, start=1):
            own_id_to_rk[idx] = rk
            provs = (states_detail.get(rk) or {}).get("provs")
            pids = _expand_province_ranges(provs) if provs else (r2p.get(rk) or ())
            for pid in pids:
                if 0 <= pid + 1 < len(lbl_lut):
                    lbl_lut[pid + 1] = idx

        def _render_grid_view(target_ax, x0, y0, x1, y1, clip_fn, lw_bg, lw_own, set_gids=False, update_points=False):
            ix0 = max(0, int(math.floor(x0)))
            iy0 = max(0, int(math.floor(y0)))
            ix1 = min(map_w, int(math.ceil(x1)))
            iy1 = min(map_h, int(math.ceil(y1)))
            if ix1 <= ix0 or iy1 <= iy0:
                return
            stride = 2 if max(ix1 - ix0, iy1 - iy0) > 1800 else 1
            crop = lbl_lut[grid[iy0:iy1:stride, ix0:ix1:stride]]
            polys_by_lbl = _extract_smooth_polygons(
                crop, ix0, iy0, stride=stride, chaikin_iters=2, simplify_tol=0.65
            )
            # 先画非本国州底色，再画本国州填色（确保本国深色边界压在最上）
            for lbl, rings in polys_by_lbl.items():
                if lbl < 10000:
                    continue
                path = _rings_to_path(rings)
                if path is None:
                    continue
                patch = PathPatch(path, facecolor=_LAND, edgecolor=_BORDER,
                                  linewidth=lw_bg, zorder=1)
                if clip_fn:
                    clip_fn(patch)
                target_ax.add_patch(patch)

            for lbl, rings in polys_by_lbl.items():
                if lbl >= 10000 or lbl not in own_id_to_rk:
                    continue
                rk = own_id_to_rk[lbl]
                path = _rings_to_path(rings)
                if path is None:
                    continue
                c = _PALETTE[colors.get(rk, 0) % len(_PALETTE)]
                patch = PathPatch(path, facecolor=c, edgecolor=_OWN_BORDER,
                                  linewidth=lw_own, zorder=2)
                if set_gids:
                    patch.set_gid(rk)
                if clip_fn:
                    clip_fn(patch)
                target_ax.add_patch(patch)

                # 分裂州/本国州代表点按实际渲染像素更新，保证标注和铁路落在己方实控区块上
                if update_points and (states_detail.get(rk) or {}).get("provs"):
                    ys_p, xs_p = np.nonzero(crop == lbl)
                    if len(xs_p):
                        gx = ix0 + xs_p.astype(np.float64) * stride
                        gy = iy0 + ys_p.astype(np.float64) * stride
                        cx, cy = float(gx.mean()), float(gy.mean())
                        best = int(np.argmin((gx - cx) ** 2 + (gy - cy) ** 2))
                        points[rk] = [float(gx[best]), float(gy[best])]

        _render_grid_view(ax, vx0, vy0, vx1, vy1, _clip_patch,
                          lw_bg=0.35, lw_own=0.95, set_gids=True, update_points=True)
    else:
        all_shapes = shapes.get("shapes") or {}

        def in_view(poly, v):
            xs = [p[0] for p in poly]
            ys = [p[1] for p in poly]
            return (max(xs) >= v[0] and min(xs) <= v[2]
                    and max(ys) >= v[1] and min(ys) <= v[3])

        for r, polys in all_shapes.items():
            if r in own_set:
                continue
            for poly in polys:
                if not in_view(poly, view):
                    continue
                xs0 = [p[0] for p in poly]
                if (max(xs0) - min(xs0)) > map_w * 0.5:
                    continue
                p = MplPolygon(poly, closed=True, facecolor=_LAND,
                               edgecolor=_BORDER, linewidth=0.3, zorder=1)
                _clip_patch(p)
                ax.add_patch(p)

        for r in own_list:
            c = _PALETTE[colors.get(r, 0) % len(_PALETTE)]
            for poly in all_shapes.get(r, ()):
                xs0 = [p[0] for p in poly]
                if (max(xs0) - min(xs0)) > map_w * 0.5:
                    continue
                p = MplPolygon(poly, closed=True, facecolor=c,
                               edgecolor=_OWN_BORDER, linewidth=1.0, zorder=2)
                p.set_gid(r)
                _clip_patch(p)
                ax.add_patch(p)

    def _pt_in_main(pt):
        return pt and vx0 <= pt[0] <= vx1 and vy0 <= pt[1] <= vy1

    # 州首府 hub 名标注 (city hub, 位于内陆代表点旁; 按视野高度比例偏移)
    hub_dy = data_h * 0.025
    for r in own_list:
        det = states_detail.get(r) or {}
        hub = det.get("hub")
        pt = points.get(r)
        if hub and _pt_in_main(pt):
            ax.text(pt[0], pt[1] + hub_dy, hub, fontsize=7, color="#2a1d0e",
                    ha="center", va="bottom", zorder=7)

    # 铁路连线: 相邻且均有铁路的玩家州, 二次贝塞尔曲线 + 黑白相间铁路样式
    if rail_links:
        min_dist = data_w * 0.012
        max_sag = data_w * 0.035
        for a, b in rail_links:
            pa, pb = points.get(a), points.get(b)
            if not (_pt_in_main(pa) and _pt_in_main(pb)):
                continue
            x1_, y1_ = pa[0], pa[1]
            x2_, y2_ = pb[0], pb[1]
            dx, dy = x2_ - x1_, y2_ - y1_
            dist = math.hypot(dx, dy)
            if dist < min_dist:
                continue
            sag = min(max_sag, dist * 0.18)
            mx, my = (x1_ + x2_) / 2, (y1_ + y2_) / 2
            nx, ny = -dy / dist, dx / dist
            cx_, cy_ = mx + nx * sag, my + ny * sag
            t = np.linspace(0, 1, 40)
            bx = (1 - t) ** 2 * x1_ + 2 * (1 - t) * t * cx_ + t ** 2 * x2_
            by = (1 - t) ** 2 * y1_ + 2 * (1 - t) * t * cy_ + t ** 2 * y2_
            ax.plot(bx, by, color="#1a1a1a", linewidth=2.0,
                    solid_capstyle="round", zorder=5)
            ax.plot(bx, by, color="#ffffff", linewidth=1.1,
                    linestyle=(0, (6, 6)), solid_capstyle="round", zorder=6)

    # 外国首都: 游戏色圆点 + 国名 (仅绘制主视野内; 靠右边界时文字左置)
    fc_dx = data_w * 0.012
    fc_dy = data_h * 0.008
    for fc in foreign:
        pt = points.get(fc.get("region"))
        if not _pt_in_main(pt):
            continue
        rgb = fc.get("color") or [120, 120, 120]
        ax.plot(pt[0], pt[1], "o", ms=4.5, color=tuple(v / 255 for v in rgb),
                mec="#222", mew=0.5, zorder=6)
        near_right = pt[0] > vx0 + data_w * 0.85
        tx = pt[0] - fc_dx if near_right else pt[0] + fc_dx
        ax.text(tx, pt[1] + fc_dy, fc.get("name", ""), fontsize=7.5,
                color="#2a1d0e", ha="right" if near_right else "left", zorder=6)

    # 本国首都: 红五角星 (内陆代表点)
    if cap_rk and _pt_in_main(points.get(cap_rk)):
        cx, cy = points[cap_rk]
        ax.plot(cx, cy, marker="*", ms=13, color="#d23b2e",
                mec="#7a1508", mew=0.8, zorder=7)

    # 附图 (海外省): 右上角小框, 奶油色面板底
    if overseas:
        ov = _map_viewport(overseas, shapes, pad=0.10, states_detail=states_detail)
        if ov:
            ox0, oy0, ox1, oy1 = ov
            iw, ih = 0.20, 0.24
            iax = fig.add_axes([0.78, 0.70, iw, ih])
            iax.set_xlim(ox0, ox1)
            iax.set_ylim(oy1, oy0)
            iax.set_aspect("equal")
            iax.axis("off")
            iax.patch.set_facecolor("#fbf6e9")
            iax.patch.set_edgecolor("#8a6d3b")
            iax.patch.set_linewidth(0.8)
            iax.add_patch(MplPolygon(
                [(ox0, oy0), (ox1, oy0), (ox1, oy1), (ox0, oy1)],
                closed=True, facecolor=_SEA, edgecolor="none", zorder=0))
            if is_grid:
                _OV_CLIP = plt.Rectangle((ox0, oy0), ox1 - ox0, oy1 - oy0,
                                         transform=iax.transData)
                _render_grid_view(iax, ox0, oy0, ox1, oy1,
                                  lambda p: p.set_clip_path(_OV_CLIP),
                                  lw_bg=0.22, lw_own=0.6, set_gids=False, update_points=False)
            else:
                all_shapes = shapes.get("shapes") or {}
                for r, polys in all_shapes.items():
                    if r in own_set:
                        continue
                    for poly in polys:
                        if not in_view(poly, (ox0, oy0, ox1, oy1)):
                            continue
                        iax.add_patch(MplPolygon(poly, closed=True, facecolor=_LAND,
                                                 edgecolor=_BORDER, linewidth=0.2))
                for r in overseas:
                    c = _PALETTE[colors.get(r, 0) % len(_PALETTE)]
                    for poly in all_shapes.get(r, ()):
                        iax.add_patch(MplPolygon(poly, closed=True, facecolor=c,
                                                 edgecolor=_OWN_BORDER,
                                                 linewidth=0.6))
            iax.set_title("海外省", fontsize=8, pad=2, color="#3a2c16")

    # 标题: 国名 + 年份
    title = f"{player}疆域图" + (f" · {year}年" if year else "")
    fig.suptitle(title, fontsize=17, y=0.965, color="#2a1d0e")

    # 指北针 (axes 分数坐标叠加, 不随数据缩放)
    ax.annotate("", xy=(0.045, 0.90), xytext=(0.045, 0.83),
                xycoords="axes fraction", textcoords="axes fraction",
                arrowprops=dict(arrowstyle="-|>", color="#2a1d0e", lw=1.5))
    ax.text(0.045, 0.78, "北", fontsize=10, color="#2a1d0e",
            ha="center", transform=ax.transAxes)

    # 图例 (axes 分数坐标, 左下角叠加)
    legend_items = [
        ("#FBB4AE", "本国省份（相邻异色）"),
        ("#d23b2e", "首都"),
        ("#555555", "外国首都"),
        ("#3a3a3a", "铁路"),
    ]
    lx, ly = 0.035, 0.075
    step = 0.052
    for i, (c, label) in enumerate(legend_items):
        y = ly + i * step
        ax.add_patch(plt.Rectangle((lx, y), 0.014, step * 0.55,
                                   facecolor=c, edgecolor="#6d5230",
                                   linewidth=0.6,
                                   transform=ax.transAxes, zorder=8))
        ax.text(lx + 0.022, y + step * 0.26, label, fontsize=8.5,
                color="#2a1d0e", va="center", transform=ax.transAxes,
                zorder=8)

    # 比例尺 (axes 分数坐标, 右下角; 经度每px × 中心纬度 cos 校正, 保证不越右框)
    km_per_deg = 111.32
    center_y = (vy0 + vy1) / 2
    lat = 70.0 - (center_y / map_h) * 140.0
    lon_per_px = 360.0 / map_w
    km_per_px = max(1e-6, km_per_deg * math.cos(math.radians(lat)) * lon_per_px)
    target_km = 50
    for t in (2000, 1000, 500, 250, 100, 50):
        frac = (t / km_per_px) / data_w * 0.92
        if 0.08 <= frac <= 0.28:
            target_km = t
            break
    seg_frac = min(0.32, (target_km / km_per_px) / data_w * 0.92)
    bx0 = 0.95 - seg_frac
    by = 0.075
    ax.plot([bx0, bx0 + seg_frac], [by, by], color="#2a1d0e", lw=1.5,
            transform=ax.transAxes)
    ax.plot([bx0, bx0], [by - 0.012, by + 0.012], color="#2a1d0e", lw=1.3,
            transform=ax.transAxes)
    ax.plot([bx0 + seg_frac, bx0 + seg_frac], [by - 0.012, by + 0.012],
            color="#2a1d0e", lw=1.3, transform=ax.transAxes)
    ax.text(bx0 + seg_frac / 2, by - 0.045, f"{target_km}公里", fontsize=8,
            color="#2a1d0e", ha="center", transform=ax.transAxes)

    buf = io.BytesIO() if fmt == "png" else io.StringIO()
    fig.savefig(buf, format=fmt, bbox_inches="tight", facecolor="#fbf6e9")
    plt.close(fig)
    if fmt == "png":
        return buf.getvalue()
    svg = buf.getvalue()
    i = svg.find("<svg")
    j = svg.rfind("</svg>")
    if i < 0 or j < 0:
        return None
    svg = svg[i:j + 6]
    # 压缩 SVG path 坐标小数位（matplotlib 默认 6 位小数，保留 1 位即可减半体积且肉眼无差）
    svg = re.sub(
        r'd="([^"]+)"',
        lambda m: 'd="' + re.sub(r"(-?\d+\.\d)\d+", r"\1", m.group(1)) + '"',
        svg,
    )
    return svg


def _inject_map_figures(base_dir, entries):
    """逐篇报纸把「地图占位 div」替换为渲染好的疆域图 SVG, 并收集悬浮提示
    数据。占位是 journal.py 在社论板块追加的 <!--CHART map--> (htmlview 转成
    <div class="chart" data-chart="map"></div>); 杂志/电影剧本不注入。
    返回 (entries, map_data_by_year): map_data_by_year = {年份: states详情},
    由 rebuild_session 注入 __MAPS__ 全局 (避免在 ARTICLES 里嵌 script,
    防止 </script> 提前闭合导致 JS 变纯文本)。"""
    shapes = _map_shapes()
    if not shapes:
        return entries, {}
    shapes_fp = _map_shapes_fingerprint()
    out = []
    map_data_by_year = {}
    for e in entries:
        html_text = e["html"]
        if e["type"] != "报纸" or 'data-chart="map"' not in html_text:
            out.append(e)
            continue
        md = _load_year_map_data(base_dir, e["year"])
        svg = None
        if md:
            key = _map_svg_key(md, shapes_fp)
            svg = _read_cached_map_svg(base_dir, e["year"], key)
            if svg is None:
                svg = render_map_svg(md, shapes)
                if svg:
                    _write_cached_map_svg(base_dir, e["year"], key, svg)
        if svg:
            fig = ('<div class="map-figure"><div class="map-caption">'
                   '本报疆域图</div>' + svg + "</div>")
            if md and md.get("states"):
                map_data_by_year[e["year"]] = md["states"]
        else:
            fig = ('<div class="map-figure"><div class="map-caption">'
                   '本报疆域图</div>'
                   '<p class="chart-hint">本期无疆域图数据'
                   '（几何缓存缺失或快照未含地图数据）</p></div>')
        e = dict(e)
        e["html"] = html_text.replace(
            '<div class="chart" data-chart="map"></div>', fig)
        out.append(e)
    return out, map_data_by_year


def _inject_newspaper_photos(base_dir, folder, entries):
    """为每期报纸按五维 Tag 与跨期去重自动挑选 2 张历史黑白照片并注入 HTML。
    返回 (entries, used_photo_files)。照片库缺失或为空时原样透传。"""
    try:
        import newspaper_photos as NP
    except ImportError:
        return entries, set()
    catalog = NP.load_catalog()
    if not catalog:
        return entries, set()

    # 按年份升序处理报纸，保证跨期滑动窗口按历史先后顺序轮换防连撞
    news_indices = [i for i, e in enumerate(entries) if e.get("type") == "报纸"]
    news_indices.sort(key=lambda i: int(entries[i].get("year") or 0))
    out = list(entries)
    tracker = {"last_year": {}, "use_count": {}}
    used_files = set()
    raw_dir = os.path.join(base_dir, "data")

    for idx in news_indices:
        e = out[idx]
        year = int(e.get("year") or 0)
        raw = None
        if year:
            rpath = os.path.join(raw_dir, f"raw_{year}.json")
            if os.path.isfile(rpath):
                try:
                    with open(rpath, encoding="utf-8") as f:
                        raw = json.load(f)
                except (OSError, json.JSONDecodeError):
                    raw = None
        placements = NP.select_issue_photos(
            e["html"], raw, catalog,
            folder=folder, year=year, history_tracker=tracker, count=2,
        )
        if not placements:
            continue
        new_html = NP.inject_photos_into_html(e["html"], placements)
        e_copy = dict(e)
        e_copy["html"] = new_html
        out[idx] = e_copy
        for p in placements:
            fn = (p.get("photo") or {}).get("file")
            if fn:
                used_files.add(fn)
    return out, used_files


def _copy_used_photos(base, used_files):
    """仅把本会话报纸实际用到的黑白照片复制到 output/<国名>/assets/photos/。"""
    if not used_files:
        return False
    src_dir = os.path.join(SCRIPT_DIR, "assets", "photos")
    if not os.path.isdir(src_dir):
        return False
    dst_dir = os.path.join(base, "assets", "photos")
    copied = False
    for fn in sorted(used_files):
        src = os.path.join(src_dir, fn)
        if not os.path.isfile(src):
            continue
        try:
            os.makedirs(dst_dir, exist_ok=True)
            dst = os.path.join(dst_dir, fn)
            if (not os.path.exists(dst)
                    or os.path.getsize(dst) != os.path.getsize(src)
                    or os.path.getmtime(src) > os.path.getmtime(dst)):
                shutil.copy2(src, dst)
            copied = True
        except OSError:
            continue
    # 清理不再被引用的旧照片副本，保持会话 assets/photos/ 精简
    if os.path.isdir(dst_dir):
        for existing in os.listdir(dst_dir):
            if existing not in used_files and existing.lower().endswith((".jpg", ".jpeg", ".webp", ".png")):
                try:
                    os.remove(os.path.join(dst_dir, existing))
                except OSError:
                    pass
    return copied


def _copy_assets(base):
    """把阅读页用到的本地静态资源复制到会话目录 (与 index.html 同级)。

    目前只有 TradingView Lightweight Charts (股市月K图, Apache-2.0):
    页面用相对路径 `<script src="assets/…">` 加载, 离线 file:// 打开同样有效
    (浏览器允许同目录 script 标签, 不允许 XHR/fetch)。库缺失时返回 False。"""
    src_dir = os.path.join(SCRIPT_DIR, "assets")
    if not os.path.isdir(src_dir):
        return False
    dst_dir = os.path.join(base, "assets")
    copied = False
    for fn in sorted(os.listdir(src_dir)):
        if not fn.endswith((".js", ".css")):
            continue          # README 等说明文件留在仓库, 不进会话目录
        src = os.path.join(src_dir, fn)
        if not os.path.isfile(src):
            continue
        try:
            os.makedirs(dst_dir, exist_ok=True)
            dst = os.path.join(dst_dir, fn)
            if (not os.path.exists(dst)
                    or os.path.getsize(dst) != os.path.getsize(src)
                    or os.path.getmtime(src) > os.path.getmtime(dst)):
                shutil.copy2(src, dst)
            copied = True
        except OSError:
            continue
    return copied


# 报纸/杂志/电影剧本/封档总评四个生成入口都会调 rebuild_session, 且可能同时在跑。
# 串行化后排队者醒来时重新收集, 自然包含等待期间新增的产物, 且不会有两个线程
# 同时写同一份临时文件 (Windows 下 os.replace 会因此抛 PermissionError)。
_REBUILD_LOCK = threading.Lock()
_REPLACE_ATTEMPTS = 6
_REPLACE_RETRY_DELAY = 0.5


# ---------------------------------------------------------------------------
# 合订本元数据索引 (Anthology): 跨时代报纸板块聚合 + 杂志文章池专题关联 + 历史国号
# ---------------------------------------------------------------------------

_ANTHOLOGY_NP_SECTIONS = (
    ("headline", "头版要闻", "年度头版导语与国事总纲"),
    ("war", "战事与军事", "前线战报、兵力耗费与战局进展"),
    ("diplo", "外交与国际", "条约邦交、属地往来与世界格局"),
    ("econ", "经济与财政", "国民生产总值、岁入岁出与贸易物价"),
    ("stock", "股市与商情", "交易所指数、挂牌商号与月K行情"),
    ("politics", "政局与朝政", "政体架构、内阁议会与党派博弈"),
    ("society", "社会与风尚", "族群宗教、识字教化与地方民情"),
    ("epidemic", "疫情通报", "疫病流行态势、染病统计与防疫实况"),
    ("family", "民生访谈", "下层家庭实地走访与日常家计"),
    ("peer", "富户观察", "殷实门户与资本阶层对照观察"),
    ("unemployed", "失业与就业", "失业情势与待业人群访谈"),
    ("comment", "社论与评论", "编辑部纵论国势、宏观图表与疆域图"),
    ("letters", "读者来信", "各州读者投书、跨期回响与编者简复"),
    ("ads", "广告与启事", "时代器物广告与商号分类启事"),
)

_ANTHOLOGY_NP_TITLE_TO_KEY = {
    # headline
    "头版": "headline", "今日要闻": "headline", "要闻": "headline",
    "头版要闻": "headline", "本期焦点": "headline", "头版公告": "headline",
    # war
    "军务专报": "war", "战事专电": "war", "军事报道": "war",
    "军事新闻": "war", "战争观察": "war", "战地报道": "war",
    "战事公报": "war", "战地通讯": "war", "战事通讯": "war",
    # diplo
    "邦交纪要": "diplo", "外交风云": "diplo", "国际要闻": "diplo",
    "国际新闻": "diplo", "世界大势": "diplo", "国际时讯": "diplo",
    "外交通报": "diplo", "国外消息": "diplo", "邦交通报": "diplo",
    # econ
    "度支要闻": "econ", "经济要闻": "econ", "经济建设": "econ",
    "经济新闻": "econ", "经济纵深": "econ", "财经报道": "econ",
    "财政与商务": "econ", "商务与金融": "econ", "国库与市集": "econ",
    "物产与市集": "econ", "商务与物产": "econ",
    # stock
    "市价行情": "stock", "股市动态": "stock", "财经行情": "stock",
    "市况观察": "stock", "行情公报": "stock", "行情": "stock",
    # politics
    "朝政动态": "politics", "政界动态": "politics", "时政要闻": "politics",
    "时政新闻": "politics", "政论": "politics", "政坛纪事": "politics",
    "宫廷与内阁": "politics", "议会与内阁": "politics", "王廷与迪万": "politics",
    "内阁与议会": "politics", "王廷与议事": "politics", "王廷与议会": "politics",
    "政府与内阁": "politics", "政府与议会": "politics",
    # society
    "风俗与教化": "society", "民族宗教与社会": "society", "民族与宗教": "society",
    "社会新闻": "society", "思潮与社会": "society", "社会万象": "society",
    "教会与社会": "society", "教团与社会": "society", "部族与社会": "society",
    # epidemic
    "疫情邸报": "epidemic", "疫情专电": "epidemic", "疫情报道": "epidemic",
    "疫情新闻": "epidemic", "疫情观察": "epidemic", "疫情专讯": "epidemic",
    "疫病通报": "epidemic",
    # family
    "乡里访谈": "family", "民生访谈": "family", "人民生活": "family",
    "民生一线": "family", "凡人列传": "family", "民间专访": "family",
    "本报访问": "family", "本报专访": "family",
    # peer
    "富室纪闻": "peer", "邻里富户": "peer", "先富观察": "peer",
    "富户见闻": "peer", "资本观察": "peer", "富室专访": "peer",
    "富室访问": "peer", "殷实之家": "peer", "殷实之家访问": "peer",
    "邻里观察": "peer",
    # unemployed
    "流民情形": "unemployed", "失业民生": "unemployed", "就业民生": "unemployed",
    "就业观察": "unemployed", "失业问题研究": "unemployed", "失业调查": "unemployed",
    # comment
    "本馆评说": "comment", "本报评论": "comment", "社论": "comment",
    "本社时评": "comment", "主编评论": "comment", "社评": "comment",
    # letters
    "来函照登": "letters", "读者来信": "letters", "读者投书": "letters",
    "读者来函": "letters", "读者来信与争鸣": "letters", "民情投书": "letters",
    # ads
    "告白与告示": "ads", "广告与启示": "ads", "广告启事": "ads",
    "分类广告": "ads", "文化启事": "ads", "启事与广告": "ads",
    "公告与广告": "ads", "广告": "ads", "公告与告白": "ads",
}

_ANTHOLOGY_NP_FALLBACK_RULES = (
    ("letters", re.compile(r"(?:来信|来函|投书|争鸣)")),
    ("ads", re.compile(r"(?:广告|启事|启示|告白|告示)")),
    ("epidemic", re.compile(r"(?:疫情|疫病|瘟疫)")),
    ("stock", re.compile(r"(?:股市|市况|行情)")),
    ("unemployed", re.compile(r"(?:失业|就业|流民)")),
    ("peer", re.compile(r"(?:富室|富户|先富|资本观察|殷实)")),
    ("family", re.compile(r"(?:民生|乡里|凡人|人民生活|专访|访问)")),
    ("war", re.compile(r"(?:战事|战争|战地|军事|军务)")),
    ("diplo", re.compile(r"(?:外交|邦交|国际|世界大势|国外消息)")),
    ("econ", re.compile(r"(?:经济|度支|财政|财经|商务|国库|物产)")),
    ("politics", re.compile(r"(?:政局|政界|朝政|时政|政论|政坛|内阁|议会|王廷|宫廷)")),
    ("society", re.compile(r"(?:社会|风俗|民族|宗教|教化|教会|教团|部族)")),
    ("comment", re.compile(r"(?:社论|社评|评论|时评|评说)")),
    ("headline", re.compile(r"(?:头版|要闻|焦点)")),
)

_ANTHOLOGY_MAG_TOPICS = (
    ("war_front", "战地与后方（战时前线）", "战时前线战役、兵营实景、后方家书与战火余烬"),
    ("war_garrison", "军营与家园（和平驻军）", "和平年代驻地操演、官兵日常与军民生活"),
    ("court_household", "庙堂与门庭（庙堂政治）", "大臣访谈、朝局决策、府邸起居与政局展望"),
    ("migration_change", "迁徙与蜕变（移民与同化）", "跨州移民、职业转换、文化同化与宗教改信"),
    ("railway", "帝国铁道纪行（铁路民生）", "铁路枢纽、乡村货厢、站台人物与沿线民生"),
    ("turmoil", "在光辉以外的地方（动乱州）", "动乱高企之州、街头政治运动与衙门应对"),
    ("shelf", "从货架里长出来的（商品产业链）", "商品从上游矿农、车间工坊到家庭餐桌的产业链"),
    ("service", "为人民服务（国家触角）", "教育、医疗与执法机构的基层治理与日常体验"),
    ("voting", "神圣庄严的权利（选举与投票）", "选举法律门槛、选民核验与投票日现场切片"),
    ("price", "餐桌上的价格（物价与家庭账本）", "商品价签涨跌、家庭恩格尔账本与市井生计"),
    ("letters", "海外来信（越洋家书）", "海外属地商港风物、异域日常与跨海家书往来"),
    ("crime", "罪案与法网（社会与法）", "案件卷宗、涉案各方口述、侦办审结与社会余波"),
    ("multinational", "跨国企业（公司出海）", "本国总部、海外厂矿与跨国货轮贸易"),
    ("disease", "疫海浮生（疫情特稿）", "瘟疫首发、医患众生、隔离街巷与疫后善后"),
)

_ANTHOLOGY_MAG_H3_SIGNATURES = {
    "war_front": ("战地报道", "战火余烬"),
    "war_garrison": ("驻地与训练", "营区与驻地民生"),
    "court_household": ("大臣访谈", "政令与朝局", "大臣之家", "体制与展望"),
    "migration_change": ("移民群像", "蜕变者", "同化与改信", "新家园与旧乡愁"),
    "railway": ("铁轨上的州", "乡村的货厢", "站台上的人", "车票的另一端"),
    "turmoil": ("阴影下的州", "旗帜与人群", "衙门与法律", "街垒与公文"),
    "shelf": ("货架上的商品", "车间里的手", "工场里的手", "矿脉的尽头", "原料的来处", "回家的路"),
    "service": ("国家的触角", "课堂与诊室", "最基层的一天", "灯火与课本"),
    "voting": ("权利的法律", "门槛与选票", "投票日", "来年的潮水"),
    "price": ("货架上的价签", "餐桌上的账本", "市场的涨落", "街市与生计"),
    "letters": ("海外的来信", "港口的抵达", "海外的日子", "故乡的回信"),
    "crime": ("案件卷宗", "受害者与证人", "受害人与现场", "嫌疑人与动机",
              "法网与衙门", "判决之后", "案件简报", "街头反响", "法网收束",
              "侦讯笔录", "法庭记录", "案件影响"),
    "multinational": ("总部与总裁一家", "海外的厂矿", "一船货的去处"),
    "disease": ("疫起之地", "医者与众生", "门户与街巷", "疫尽或未"),
}

_ANTHOLOGY_MAG_H2_FALLBACK = (
    ("crime", re.compile(r"(?:罪案|法网|刑案|社会与法|一案|一狱|案情)")),
    ("multinational", re.compile(r"(?:跨国|出海|总裁|海外厂矿|三张版图)")),
    ("disease", re.compile(r"(?:疫海|瘟疫|疫情|疫病)")),
    ("voting", re.compile(r"(?:选票|选举|投票|票箱|权利)")),
    ("railway", re.compile(r"(?:铁道|铁路|铁轨|蒸汽|货厢)")),
    ("turmoil", re.compile(r"(?:街垒|动乱|光辉以外)")),
    ("shelf", re.compile(r"(?:货架|车间|产业链|从车间到餐桌)")),
    ("price", re.compile(r"(?:价签|米价|物价|餐桌上的价格|账本|家计簿|菜篮)")),
    ("service", re.compile(r"(?:为人民服务|学堂|药局|诊室|触角)")),
    ("letters", re.compile(r"(?:海外来信|越洋家书|海上家书|远方家书|属地|家书)")),
    ("court_household", re.compile(r"(?:庙堂|门庭|大臣|朝局|丹墀)")),
    ("migration_change", re.compile(r"(?:迁徙|归化|移民|同化|蜕变)")),
    ("war_front", re.compile(r"(?:战地|战火|硝烟|前线)")),
    ("war_garrison", re.compile(r"(?:军营|营垒|驻地|太平营|承平营)")),
)

_CRIME_SUB_TAGS = {
    "crime_big": "社会与法专版·头版大案",
    "crime_small_a": "社会与法专版·案情简报（甲）",
    "crime_small_b": "社会与法专版·案情简报（乙）",
}

_HTML_H2_RE = re.compile(r"<h2[^>]*>(.*?)</h2>", re.S)
_HTML_H3_RE = re.compile(r"<h3[^>]*>(.*?)</h3>", re.S)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_MD_COUNTRY_RE = re.compile(r"国名\s*[:：]\s*([^｜|\r\n*]+)")


def _strip_html_text(fragment):
    return re.sub(r"\s+", " ", html.unescape(_HTML_TAG_RE.sub("", fragment or ""))).strip()


def _split_html_h2_blocks(html_text):
    """按顶层 <h2> 切分渲染后的 HTML，返回 [(h2_index, h2_title, h3_titles), ...]。"""
    matches = list(_HTML_H2_RE.finditer(html_text or ""))
    blocks = []
    for idx, m in enumerate(matches):
        title = _strip_html_text(m.group(1))
        start = m.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(html_text)
        seg = html_text[start:end]
        h3s = [_strip_html_text(x.group(1)) for x in _HTML_H3_RE.finditer(seg)]
        h3s = [h for h in h3s if h]
        blocks.append((idx, title, h3s))
    return blocks


def _classify_newspaper_h2(title):
    """把跨时代报纸 <h2> 标题归入统一逻辑板块 key。"""
    t = (title or "").strip()
    if not t:
        return "other"
    if t in _ANTHOLOGY_NP_TITLE_TO_KEY:
        return _ANTHOLOGY_NP_TITLE_TO_KEY[t]
    head = re.split(r"[：:｜|—\-]", t, maxsplit=1)[0].strip()
    if head in _ANTHOLOGY_NP_TITLE_TO_KEY:
        return _ANTHOLOGY_NP_TITLE_TO_KEY[head]
    for key, pat in _ANTHOLOGY_NP_FALLBACK_RULES:
        if pat.search(t):
            return key
    return "other"


def _resolve_war_family_key(h3_titles, at_war=None):
    """区分战时前线 (war_front) 与和平驻军 (war_garrison)。"""
    joined = " ".join(h3_titles or ())
    if any(k in joined for k in ("战地报道", "战火余烬")):
        return "war_front"
    if any(k in joined for k in ("驻地与训练", "营区与驻地民生")):
        return "war_garrison"
    return "war_front" if at_war else "war_garrison"


def _classify_magazine_block(h2_title, h3_titles, hint_keys=None, at_war=None):
    """杂志文章回退分类：先按 <h3> 特征标题精确打分，再按 <h2> 关键词兜底。"""
    h3_joined = " ".join(h3_titles or ())
    scores = {}
    for key, sigs in _ANTHOLOGY_MAG_H3_SIGNATURES.items():
        sc = sum(1 for s in sigs if s in h3_joined)
        if sc > 0:
            scores[key] = sc
    # 兼容 war_family 公共小节 (士兵与营 / 后方家书)
    if not scores and ("士兵与营" in h3_joined or "后方家书" in h3_joined):
        scores[_resolve_war_family_key(h3_titles, at_war=at_war)] = 1

    if scores:
        hint_norm = set()
        for hk in (hint_keys or ()):
            if hk == "war_family":
                hint_norm.add(_resolve_war_family_key(h3_titles, at_war=at_war))
            elif hk in _CRIME_SUB_TAGS:
                hint_norm.add("crime")
            else:
                hint_norm.add(hk)
        best = max(
            scores.keys(),
            key=lambda k: (scores[k], 1 if k in hint_norm else 0),
        )
        return best

    t = (h2_title or "").strip()
    for key, pat in _ANTHOLOGY_MAG_H2_FALLBACK:
        if pat.search(t):
            return key
    return "other"


def _format_year_ranges(years):
    """[1836, 1837, 1838, 1883, 1884] -> ([[1836, 1838], [1883, 1884]], '1836–1838、1883–1884')"""
    ys = sorted({int(y) for y in (years or ())})
    if not ys:
        return [], ""
    ranges = []
    start = prev = ys[0]
    for y in ys[1:]:
        if y == prev + 1:
            prev = y
        else:
            ranges.append([start, prev])
            start = prev = y
    ranges.append([start, prev])
    text = "、".join(f"{a}" if a == b else f"{a}–{b}" for a, b in ranges)
    return ranges, text


def _extract_year_country(base_dir, year, folder, raw_cache):
    """提取指定年份「当时的国号」：优先 data/raw_<年>.json 的 player_full/player，
    缺失时回退报纸/杂志 md 报头的 `国名：XXX`，再回退会话目录名。"""
    raw = raw_cache.get(year)
    if raw is None:
        rp = os.path.join(base_dir, "data", f"raw_{year}.json")
        if os.path.isfile(rp):
            try:
                with open(rp, encoding="utf-8") as f:
                    raw = json.load(f)
            except (OSError, ValueError):
                raw = {}
        else:
            raw = {}
        raw_cache[year] = raw
    if isinstance(raw, dict):
        name = (raw.get("player_full") or raw.get("player") or "").strip()
        if name:
            return name

    for kind in ("报纸", "杂志"):
        mp = os.path.join(base_dir, kind, f"{kind}_{year}.md")
        if not os.path.isfile(mp):
            continue
        try:
            with open(mp, encoding="utf-8") as f:
                head = f.read(600)
        except OSError:
            continue
        m = _MD_COUNTRY_RE.search(head)
        if m:
            cand = m.group(1).strip().strip("*")
            if cand:
                return cand
    return folder


def _load_magazine_pool_meta(base_dir, year):
    """读取 data/magazine_<年>.json 中的 pool 选篇元数据与战时标志。"""
    for fname in (f"magazine_{year}.json", f"magazine_data_{year}.json"):
        p = os.path.join(base_dir, "data", fname)
        if not os.path.isfile(p):
            continue
        try:
            with open(p, encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            continue
        if not isinstance(d, dict):
            continue
        mag = d.get("magazine")
        if not isinstance(mag, dict) and isinstance(d.get("data"), dict):
            mag = d["data"].get("magazine") or d["data"]
        if not isinstance(mag, dict):
            continue
        pool = mag.get("pool") if isinstance(mag.get("pool"), dict) else {}
        keys = list(pool.get("picked") or pool.get("selected") or [])
        fallback = list(pool.get("fallback") or [])
        if keys or fallback:
            return keys, fallback, bool(mag.get("player_at_war"))
    return [], [], None


def _collect_anthology_data(base_dir, folder, entries):
    """构建轻量级合订本索引（不复制 HTML 正文，仅存板块/专题元数据与 h2_index）。"""
    raw_cache = {}
    year_country = {}
    country_years = {}
    country_order = []

    relevant_years = sorted({
        int(e["year"]) for e in entries
        if e.get("type") in ("报纸", "杂志") and e.get("year") is not None
    })
    for yr in relevant_years:
        cname = _extract_year_country(base_dir, yr, folder, raw_cache)
        year_country[str(yr)] = cname
        if cname not in country_years:
            country_years[cname] = []
            country_order.append(cname)
        country_years[cname].append(yr)

    countries = []
    for cname in country_order:
        ys = sorted(set(country_years[cname]))
        ranges, range_text = _format_year_ranges(ys)
        countries.append({
            "name": cname,
            "years": ys,
            "ranges": ranges,
            "range_text": range_text,
        })

    # 1. 报纸板块聚合
    np_meta = {k: (name, desc) for k, name, desc in _ANTHOLOGY_NP_SECTIONS}
    np_buckets = {}   # key -> {"aliases": [], "items": []}
    for e in sorted((x for x in entries if x.get("type") == "报纸"), key=lambda x: x["year"]):
        yr = int(e["year"])
        cname = year_country.get(str(yr), folder)
        pub = e.get("pub") or {}
        for h2_idx, h2_title, h3_titles in _split_html_h2_blocks(e.get("html") or ""):
            key = _classify_newspaper_h2(h2_title)
            bucket = np_buckets.setdefault(key, {"aliases": [], "items": []})
            if h2_title and h2_title not in bucket["aliases"]:
                bucket["aliases"].append(h2_title)
            summary = " · ".join(h3_titles[:2])
            if len(summary) > 36:
                summary = summary[:35] + "…"
            bucket["items"].append({
                "year": yr,
                "country": cname,
                "h2_index": h2_idx,
                "orig_title": h2_title,
                "summary": summary,
                "issue_no": pub.get("issue_no") or "",
                "pub_date": pub.get("date") or "",
            })

    newspaper_sections = []
    ordered_np_keys = [k for k, _, _ in _ANTHOLOGY_NP_SECTIONS]
    if "other" in np_buckets:
        ordered_np_keys.append("other")
    for key in ordered_np_keys:
        bucket = np_buckets.get(key)
        if not bucket or not bucket["items"]:
            continue
        name, desc = np_meta.get(key, ("其他栏目", "未归类的报纸栏目"))
        newspaper_sections.append({
            "key": key,
            "name": name,
            "desc": desc,
            "aliases": bucket["aliases"],
            "items": bucket["items"],
        })

    # 2. 杂志文章池专题聚合
    mag_meta = {k: (name, theme) for k, name, theme in _ANTHOLOGY_MAG_TOPICS}
    mag_buckets = {}  # key -> {"items": []}
    for e in sorted((x for x in entries if x.get("type") == "杂志"), key=lambda x: x["year"]):
        yr = int(e["year"])
        cname = year_country.get(str(yr), folder)
        pub = e.get("pub") or {}
        blocks = _split_html_h2_blocks(e.get("html") or "")
        if not blocks:
            continue
        picked, fallback, at_war = _load_magazine_pool_meta(base_dir, yr)
        pool_keys = list(picked)
        if len(pool_keys) < len(blocks) and fallback:
            for fk in fallback:
                if fk not in pool_keys:
                    pool_keys.append(fk)
                if len(pool_keys) >= len(blocks):
                    break
        exact_match = len(pool_keys) == len(blocks)

        for pos, (h2_idx, h2_title, h3_titles) in enumerate(blocks):
            sub_tag = ""
            if exact_match:
                raw_key = pool_keys[pos]
                if raw_key == "war_family":
                    topic_key = _resolve_war_family_key(h3_titles, at_war=at_war)
                elif raw_key in _CRIME_SUB_TAGS:
                    topic_key = "crime"
                    sub_tag = _CRIME_SUB_TAGS[raw_key]
                elif raw_key in mag_meta:
                    topic_key = raw_key
                else:
                    topic_key = _classify_magazine_block(
                        h2_title, h3_titles, hint_keys=pool_keys, at_war=at_war
                    )
            else:
                topic_key = _classify_magazine_block(
                    h2_title, h3_titles, hint_keys=pool_keys, at_war=at_war
                )

            bucket = mag_buckets.setdefault(topic_key, {"items": []})
            summary = " · ".join(h3_titles[:2])
            if len(summary) > 36:
                summary = summary[:35] + "…"
            item = {
                "year": yr,
                "country": cname,
                "h2_index": h2_idx,
                "orig_title": h2_title,
                "summary": summary,
                "issue_no": pub.get("issue_no") or "",
                "pub_date": pub.get("date") or "",
            }
            if sub_tag:
                item["sub_tag"] = sub_tag
            bucket["items"].append(item)

    magazine_topics = []
    ordered_mag_keys = [k for k, _, _ in _ANTHOLOGY_MAG_TOPICS]
    if "other" in mag_buckets:
        ordered_mag_keys.append("other")
    for key in ordered_mag_keys:
        bucket = mag_buckets.get(key)
        if not bucket or not bucket["items"]:
            continue
        name, theme = mag_meta.get(key, ("其他专题", "未归类的杂志专题文章"))
        magazine_topics.append({
            "key": key,
            "name": name,
            "theme": theme,
            "items": bucket["items"],
        })

    return {
        "session": folder,
        "countries": countries,
        "year_country": year_country,
        "newspaper_sections": newspaper_sections,
        "magazine_topics": magazine_topics,
    }


def rebuild_session(journal_dir, folder):
    """为单个会话文件夹生成/更新 index.html 与 data/history.json; 无任何 md 时返回 None。"""
    base = os.path.join(journal_dir, folder)
    with _REBUILD_LOCK:
        entries = _collect_entries(base)
        if not entries:
            return None
        charts = _collect_chart_data(base)
        _write_history_json(base, charts)
        constitutions = _collect_constitution_data(base)
        movie_studio = _collect_movie_studio_data(base, folder)
        crime_game = _collect_crime_game_data(base, folder)
        _copy_assets(base)
        # 社论疆域图: 逐篇报纸注入 map SVG + 收集悬浮数据
        entries, map_data = _inject_map_figures(base, entries)
        # 报纸历史黑白配图: 逐篇精选 2 张照片并按需复制到会话 assets/photos/
        entries, used_photos = _inject_newspaper_photos(base, folder, entries)
        _copy_used_photos(base, used_photos)
        anthology = _collect_anthology_data(base, folder, entries)
        title = folder
        out = (TEMPLATE
               .replace("__TITLE__", html.escape(title))
               .replace("__FOLDER__", html.escape(folder))
               .replace("__ARTICLES__", json.dumps(entries, ensure_ascii=False).replace("</", "<\\/"))
               .replace("__CHARTS__", json.dumps(charts, ensure_ascii=False).replace("</", "<\\/"))
               .replace("__CONSTITUTIONS__", json.dumps(constitutions, ensure_ascii=False).replace("</", "<\\/"))
               .replace("__MAPS__", json.dumps(map_data, ensure_ascii=False).replace("</", "<\\/"))
               .replace("__MOVIE_STUDIO__", json.dumps(movie_studio, ensure_ascii=False).replace("</", "<\\/"))
               .replace("__ANTHOLOGY__", json.dumps(anthology, ensure_ascii=False).replace("</", "<\\/"))
               .replace("__CRIME_GAME__", json.dumps(crime_game, ensure_ascii=False).replace("</", "<\\/")))
        path = os.path.join(base, "index.html")
        tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(out)
            _replace_with_retry(tmp, path)
        finally:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass
    return path


def _replace_with_retry(src, dst):
    """index.html 被其它程序占用时短暂重试; 仍失败则抛出, 由调用方记日志。"""
    for attempt in range(_REPLACE_ATTEMPTS):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == _REPLACE_ATTEMPTS - 1:
                raise
            time.sleep(_REPLACE_RETRY_DELAY)


def cmd_rebuild(args):
    journal_dir = _journal_dir()
    if not os.path.isdir(journal_dir):
        print(f"输出目录不存在: {journal_dir}")
        return 1
    if args:
        targets = list(args)
    else:
        targets = sorted(os.listdir(journal_dir))
    total_pages = 0
    for name in targets:
        base = os.path.join(journal_dir, name)
        if not os.path.isdir(base):
            continue
        if name == "Archive" and not args:
            continue
        path = rebuild_session(journal_dir, name)
        if path:
            print(f"[{name}] 阅读页已生成: {path}")
            total_pages += 1
    print(f"完成: 生成 {total_pages} 个阅读页")
    return 0


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "rebuild"
    if cmd != "rebuild":
        print("用法: python htmlview.py rebuild [国家名 ...]")
        return 1
    return cmd_rebuild(sys.argv[2:])


if __name__ == "__main__":
    sys.exit(main())
