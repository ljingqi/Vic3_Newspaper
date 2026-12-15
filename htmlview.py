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
    ind = c.get("industries") or c.get("goods_basket") or "未知行业"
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


# 加粗回显板块标题行 (如 **《乡里访谈》** / **头版导语：**) 的渲染兜底:
# 生成端 (journal.py/magazine.py) 已归一化, 此处处理存量 md (未重生成的年份),
# 避免「板块名出现在正文」。
_BOLD_ONLY_RE = re.compile(r"^\*\*(.+?)[:：]?\*\*[:：]?\s*$")


def _norm_title(t):
    t = (t or "").strip().strip("《》「」").strip().rstrip("：:")
    if t.endswith("导语"):
        t = t[:-2]
    return t.strip()


# 存量 md 的报头/栏目/日期元信息条回显 (与 journal._is_section_meta_echo_line 同口径)
_MD_HEADER_INFO_RE = re.compile(
    r"^(?:\*{0,2}国名[：:]\*{0,2}\s*)?[^｜|\n]{1,36}\s*[｜|]\s*"
    r"\*{0,2}都城[：:]\*{0,2}\s*[^｜|\n]{1,24}\s*[｜|]\s*"
    r"(?:\*{0,2}政体[：:]\*{0,2}\s*[^｜|\n]{1,24}\s*[｜|]\s*)?"
    r"\*{0,2}年份[：:]\*{0,2}\s*\d{4}年?\*{0,2}\s*$"
)
_MD_COLUMN_ECHO_RE = re.compile(
    r"^(?:#{1,6}\s*|\*{1,2}|——\s*|—\s*)?"
    r"(?:(?:\d{4}年\d{1,2}月\d{1,2}日|[^。！？；，,：:\n]{1,16})\s*[｜|·・，, \t]\s*)?"
    r"\*{0,2}栏目[：:]\*{0,2}\s*.*$"
)
_MD_DATELINE_BAR_RE = re.compile(
    r"^\*{1,2}(?:本报编辑部|本刊编辑部|本刊|本报)\*{0,2}"
    r"(?:\s*[｜|·・，,]\s*\*{0,2}[^*。！？\n]{1,28}\*{0,2}){0,3}\*{0,2}\s*$"
)
_MD_DATE_META_BAR_RE = re.compile(
    r"^\*{1,2}\d{4}年\d{1,2}月\d{1,2}日\s*[｜|·・，,]\s*[^。！？\n]{1,36}\*{1,2}\s*$"
)


def _is_md_meta_echo_line(line):
    s = (line or "").strip()
    if not s:
        return False
    return bool(
        _MD_COLUMN_ECHO_RE.match(s)
        or _MD_HEADER_INFO_RE.match(s)
        or _MD_DATELINE_BAR_RE.match(s)
        or _MD_DATE_META_BAR_RE.match(s)
    )


def md_to_html(text):
    """整篇 Markdown → HTML 片段 (不含 <html> 外壳)。"""
    lines = text.split("\n")
    out = []
    seen_headings = set()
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
        if re.fullmatch(r"-{3,}", s):
            out.append("<hr>")
            i += 1
            continue
        if _MD_COLUMN_ECHO_RE.match(s):
            i += 1
            continue
        m = re.match(r"^(#{1,6})\s+(.*)$", ln)
        if m:
            level = len(m.group(1))
            cls = ' class="masthead"' if level == 1 else ""
            out.append(f"<h{level}{cls}>{_inline(m.group(2))}</h{level}>")
            seen_headings.add(_norm_title(m.group(2)))
            i += 1
            continue
        m_bold = _BOLD_ONLY_RE.match(s)
        if m_bold and _norm_title(m_bold.group(1)) in seen_headings:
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
        # 普通段落: 收集连续非空行, 直至遇到其它块级语法
        para = []
        while i < n:
            s2 = lines[i].strip()
            if (not s2 or s2.startswith("<!--")
                    or s2.startswith("#") or re.fullmatch(r"-{3,}", s2)
                    or _is_table_row(s2) or _is_ul(s2) or _is_ol(s2)
                    or s2.startswith(">")):
                break
            para.append(s2)
            i += 1
        if not para:
            # 空段落(如单独一行的 "###")会阻塞外层循环, 直接跳过该行
            i += 1
            continue
        text_p = " ".join(para)
        # 存量 md 的报头抬头行 / 栏目回显条 / 日期编辑部元信息条不在阅读页展示
        if len(para) == 1 and _is_md_meta_echo_line(text_p):
            continue
        # 记者署名行 (*本报记者 xxx* / *本刊记者 xxx*): 右对齐楷体署名条, 不做首行缩进
        if (len(para) == 1
                and re.fullmatch(r"\*(?:本[报刊]记者|本[报刊]访员|本[报刊]通讯员|特派记者|本[报刊]特派)[^*\n]{1,36}\*", text_p.strip())):
            out.append(f'<p class="byline">{_inline(text_p)}</p>')
            continue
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
  --body-size:17px;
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
#toolbar,#toc,#constitution,#back-top,.map-tip,.candle-tip,.stock-btns,.macro-btns,.chart svg text{user-select:none;-webkit-user-select:none;-moz-user-select:none}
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
/* 个股年K线: TradingView 风格坐标轴/网格/悬停 */
.stock-chart{position:relative;margin:0 0 16px}
.chart svg .grid{stroke:#d8cba7;stroke-width:1}
.chart svg .grid-v{stroke:#e6dbbd;stroke-width:1}
.chart svg .axis-line{stroke:#b7a67e;stroke-width:1.2}
.chart svg .candle{cursor:crosshair}
.candle-tip{position:absolute;display:none;pointer-events:none;background:rgba(38,32,22,.94);color:#f0e6d2;font-size:12px;line-height:1.7;padding:6px 10px;border-radius:4px;z-index:5;white-space:nowrap;box-shadow:0 2px 8px rgba(30,22,8,.35)}
.candle-tip b{color:var(--gold)}
.candle-tip .up{color:var(--up-soft,#7fd4a2)}
.candle-tip .down{color:var(--down-soft,#f0a49a)}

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
.view-newspaper h2{font-family:"STKaiti","KaiTi",serif;text-align:center;font-size:24px;font-weight:700;color:var(--accent);margin:30px 0 12px;letter-spacing:3px}
.view-newspaper h3{font-size:18px;color:var(--ink);margin:20px 0 8px}
.view-newspaper p{text-indent:2em}

/* 杂志版式 */
.view-magazine .masthead{font-family:"STXingkai","KaiTi","SimSun",serif;text-align:center;font-size:36px;letter-spacing:6px;color:var(--mag-accent);margin:0 0 6px;font-weight:700}
.view-magazine h2{font-size:25px;color:var(--mag-accent);margin:32px 0 12px;padding-left:12px;border-left:5px solid var(--gold)}
.view-magazine h3{font-size:18px;color:var(--mag-sub);margin:22px 0 8px}
.view-magazine p{line-height:2.1}

/* 电影剧本版式 (兼容旧期散文 + 新版标准分场剧本 .script-mode) */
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
.view-movie .script-slugline{display:flex;align-items:baseline;gap:10px;background:var(--script-slug-bg);border-left:3px solid var(--script-accent);padding:6px 12px;margin:22px 0 12px;font-size:16px;letter-spacing:.04em;color:#2c241b}
.view-movie .script-slugline .slug-no{font-weight:700;color:var(--script-accent);white-space:nowrap}
.view-movie .script-action{margin:10px 0;color:#2b2520}
.view-movie .script-dialogue{margin:12px 26px 12px 34px;padding-left:14px;border-left:2px solid rgba(0,0,0,.1)}
.view-movie .script-cue{margin-bottom:2px}
.view-movie .script-speaker{font-weight:700;color:#111;letter-spacing:.05em}
.view-movie .script-paren{font-size:.9em;color:#666;font-style:italic;margin-left:3px}
.view-movie .script-speech{margin:2px 0 0;color:#1a1a1a}
.view-movie .script-intertitle{margin:18px 34px;padding:14px 20px;background:#1b1917;color:#f4efe6;border:3px double #b9a98b;text-align:center;font-family:"Songti SC","SimSun",serif;letter-spacing:.08em;border-radius:2px}
.view-movie .script-intertitle blockquote{margin:0;padding:0;border:none;background:none;color:inherit;font-style:normal}
.view-movie .script-transition{text-align:right;font-size:13.5px;color:#6b655c;letter-spacing:.06em;margin:12px 0;font-style:italic}
.view-movie .script-stage-dir{text-align:left;font-size:14px;color:#5a5248;margin:10px 0;padding:4px 10px;border-left:2px dotted rgba(0,0,0,.18);font-style:italic;line-height:1.85}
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

/* 宪法悬浮窗 (2026-09): 报纸政界动态不再插《现行宪法要览》附刊, 改在页面右侧
   固定悬浮呈现; 修正案 (法律附则/政治让步) 紧贴其所属法条之下。数据源 =
   会话 data/constitution_<年份>.json (journal.write_constitution_json 落盘)。 */
#const-btn[hidden]{display:none}
#const-btn.active{background:var(--gold);border-color:var(--gold);color:#211a0c;font-weight:700}
#constitution{position:fixed;top:62px;right:14px;width:320px;max-height:calc(100vh - 86px);overflow:auto;background:var(--paper);border:1px solid var(--paper-edge);border-radius:5px;box-shadow:0 10px 28px rgba(60,45,20,.3);padding:16px 16px 20px;z-index:30;font-size:13.5px;line-height:1.8}
#constitution.hidden{display:none}
#constitution .c-title{font-family:"STKaiti","KaiTi",serif;font-size:19px;font-weight:700;color:var(--accent);letter-spacing:2px;border-bottom:2px double #3a2c16;padding-bottom:6px;margin:0 0 4px;text-align:center}
#constitution .c-sub{text-align:center;color:var(--ink-soft);font-size:12px;margin:0 0 10px}
#constitution .c-chapter{border-top:1px solid var(--rule);padding:10px 0 4px}
#constitution .c-head{font-weight:700;color:var(--ink)}
#constitution .c-law{font-weight:400;color:var(--accent);font-size:12.5px;margin-left:6px}
#constitution .c-clause{color:var(--ink-soft);margin:2px 0 0;text-indent:2em;font-size:13px}
#constitution .c-amend{margin:6px 0 0;padding:6px 9px;background:var(--card-bg);border-left:3px solid var(--gold);font-size:12.5px;line-height:1.75}
#constitution .c-amend b{color:var(--accent)}
#constitution .c-amend-note{margin:5px 0 0;padding:4px 8px;background:rgba(243,236,216,.55);border-left:2px solid #b8a57a;font-size:12px;line-height:1.65;color:var(--ink-soft)}
body.theme-dark #constitution .c-amend-note{background:rgba(60,52,38,.55)}
#constitution .c-amend-note b{color:var(--ink)}
#constitution .c-merged{margin:3px 0 0;padding-left:2em;font-size:11.5px;line-height:1.55;color:#8a7a55}
#constitution .c-merged-tag{cursor:help;border-bottom:1px dotted #b8a57a}
#constitution .c-date{color:#8a7a55;font-size:12px;margin-left:4px}
#constitution .c-none{color:#8a7a55;font-size:12.5px;text-align:center;padding:14px 0}
#constitution .c-law-row{margin:7px 0 2px}
#constitution .c-law-name{font-weight:700;color:var(--ink)}
#constitution .c-count{text-align:center;color:#8a7a55;font-size:12px;margin:0 0 10px}
#constitution .c-close{position:absolute;top:7px;right:9px;border:none;background:none;font-size:15px;color:var(--ink-soft);cursor:pointer;line-height:1;padding:2px 4px}
#constitution .c-close:hover{color:var(--accent)}
/* 正文列布局防重叠: 仅开宪法 / 仅开目录 / 双栏同开三种情况均保证居中且不重叠 */
@media (min-width:1240px){
  body.const-open:not(.toc-open) #stage{max-width:min(880px, calc(100vw - 700px))}
  body.toc-open:not(.const-open) #stage{max-width:min(880px, calc(100vw - 490px))}
  body.toc-open.const-open #stage{max-width:min(860px, calc(100vw - 590px));margin-left:max(244px, calc((100vw - 860px) / 2 - 48px));margin-right:auto}
}

@media (max-width:640px){
  .paper{padding:22px 16px}
  .view-newspaper .masthead{font-size:27px;letter-spacing:3px}
  .view-magazine .masthead{font-size:26px;letter-spacing:2px}
  .view-movie .masthead{font-size:26px;letter-spacing:3px}
  .view-newspaper .pub-banner{justify-content:center;text-align:center}
  .view-newspaper .pub-banner .pub-place{text-align:center}
  .view-movie .script-dialogue{margin:10px 4px 10px 10px}
  .view-movie .script-intertitle{margin:14px 6px}
  .years{margin-left:0;width:100%}
  .reader-tools{margin-left:0;padding-left:0;border-left:none}
}
@media print{
  #toolbar,#toc,#constitution,#back-top,#read-progress{display:none!important}
  body{background:#fff!important;color:#000!important}
  .paper{box-shadow:none!important;border:none!important;padding:0!important;background:#fff!important}
  #stage{max-width:none!important;margin:0!important}
}
</style>
<link rel="stylesheet" href="assets/movie_studio.css">
</head>
<body>
<div id="read-progress" aria-hidden="true"></div>
<div id="toolbar">
  <span class="session">__FOLDER__</span>
  <div id="tabs"></div>
  <button id="toc-btn" class="nav-btn" type="button" hidden>目录</button>
  <button id="const-btn" class="nav-btn" type="button" hidden>宪法</button>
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
<aside id="constitution" class="hidden" aria-label="现行宪法">
  <button id="const-close" class="c-close" type="button" title="收起">✕</button>
  <div id="const-body"></div>
</aside>
<button id="back-top" type="button" title="返回报头">↑</button>
<!-- 行情图库 (TradingView Lightweight Charts, Apache-2.0): 由 rebuild 复制到
     会话目录的 assets/ 下, 与 index.html 同级, 离线 file:// 亦可加载 -->
<script src="assets/lightweight-charts.standalone.production.js"></script>
<script src="assets/movie_studio.js"></script>
<script>
const ARTICLES = __ARTICLES__;
const CHARTS = __CHARTS__;
const MAPS = __MAPS__;
const CONSTITUTIONS = __CONSTITUTIONS__;
const MOVIE_STUDIO = __MOVIE_STUDIO__;
const kinds = ["封档总评", "报纸", "杂志", "电影剧本"];
const TAB_LABELS = {"电影剧本": "电影梗概"};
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
  let html = '<div class="macro-head"><span class="chart-title">宏观经济历年走势</span></div>';
  html += '<div class="stock-btns">';
  series.forEach(s => {
    const last = s.points[s.points.length - 1];
    const badge = last ? `<span class="macro-last">${s.fmt(last.raw)}</span>` : "";
    html += `<button type="button" class="stock-btn${s.label === curMacro ? " active" : ""}"`
      + ` data-macro="${esc(s.label)}">${esc(s.label)}${badge}</button>`;
  });
  html += '</div><div class="macro-pane-wrap"></div>';
  div.innerHTML = html;
  const paneWrap = div.querySelector(".macro-pane-wrap");
  const draw = () => {
    const s = series.find(x => x.label === curMacro);
    paneWrap.innerHTML = s ? macroLineSvg(s) : "";
  };
  draw();
  div.querySelectorAll(".stock-btn[data-macro]").forEach(b => b.addEventListener("click", () => {
    curMacro = b.dataset.macro;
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

function candleGeom(rows) {
  // 只保留左侧股价轴 (需求: K线图两侧竖轴太丑), 右留白收窄让蜡烛区更宽
  const W = 470, H = 232, ml = 54, mr = 16, mt = 22, mb = 30;
  const pw = W - ml - mr, ph = H - mt - mb;
  const years = [];
  for (let y = rows[0].year; y <= rows[rows.length - 1].year; y++) years.push(y);
  let lo = Math.min.apply(null, rows.map(r => r.low));
  let hi = Math.max.apply(null, rows.map(r => r.high));
  if (hi === lo) { hi += 1; lo -= 1; }
  const padY = (hi - lo) * 0.12;
  lo -= padY; hi += padY;
  const span = (years.length - 1) || 1;
  const X = y => ml + pw * (y - years[0]) / span;
  const Y = v => mt + ph - (v - lo) / (hi - lo) * ph;
  return { W, H, ml, mr, mt, mb, pw, ph, years, lo, hi, X, Y };
}

function candleChartSvg(rows, palette) {
  const g = candleGeom(rows);
  const { W, H, ml, mr, mt, mb, pw, years, lo, hi, X, Y } = g;
  const pal = palette || { up: "#1e7d46", down: "#b03a2e" };
  const fmt = v => Number(v).toFixed(0);
  const step = niceStep(hi - lo, 4);
  const t0 = Math.ceil(lo / step) * step;
  let grid = "", labels = "";
  for (let v = t0; v <= hi + 1e-9; v += step) {
    const y = Y(v);
    grid += `<line class="grid" x1="${ml}" y1="${y}" x2="${W - mr}" y2="${y}"/>`;
    labels += `<text class="axis" x="${ml - 8}" y="${y + 4}" text-anchor="end">${fmt(v)}</text>`;
  }
  const band = pw / years.length;
  const cw = Math.max(4, Math.min(20, band * 0.55));
  // 年份标签抽稀: 每点需约 36px (首年/末年必标); 竖网格线仍逐年保留
  const yearEvery = Math.max(1, Math.ceil(36 / band));
  years.forEach((y, i) => {
    const x = X(y);
    grid += `<line class="grid-v" x1="${x}" y1="${mt}" x2="${x}" y2="${H - mb}"/>`;
    if (i % yearEvery === 0 || i === years.length - 1)
      labels += `<text class="axis" x="${x}" y="${H - 10}" text-anchor="middle">${y}</text>`;
  });
  grid += `<line class="axis-line" x1="${ml}" y1="${mt}" x2="${ml}" y2="${H - mb}"/>`;
  grid += `<line class="axis-line" x1="${ml}" y1="${H - mb}" x2="${W - mr}" y2="${H - mb}"/>`;
  let candles = "";
  rows.forEach(r => {
    const x = X(r.year);
    const col = r.close >= r.open ? pal.up : pal.down;
    const y1 = Y(Math.max(r.open, r.close));
    const y2 = Y(Math.min(r.open, r.close));
    const h = Math.max(2, y2 - y1);
    candles += `<g class="candle" data-year="${r.year}" data-o="${r.open}" data-h="${r.high}" data-l="${r.low}" data-c="${r.close}">`;
    candles += `<line x1="${x}" y1="${Y(r.high)}" x2="${x}" y2="${Y(r.low)}" stroke="${col}" stroke-width="1"/>`;
    candles += `<rect x="${x - cw / 2}" y="${y1}" width="${cw}" height="${h}" fill="${col}" rx="0.5"/>`;
    candles += `</g>`;
  });
  return `<svg viewBox="0 0 ${W} ${H}" xmlns="http://www.w3.org/2000/svg" role="img" class="candle-svg">${grid}${labels}${candles}</svg>`;
}
function attachCandleTip(svg, rows) {
  const wrap = svg.closest(".stock-chart");
  if (!wrap) return;
  let tip = wrap.querySelector(".candle-tip");
  if (!tip) {
    tip = document.createElement("div");
    tip.className = "candle-tip";
    wrap.appendChild(tip);
  }
  const g = candleGeom(rows);
  const band = g.pw / g.years.length;
  const cw = Math.max(4, Math.min(20, band * 0.55));
  svg.addEventListener("mousemove", ev => {
    const rect = svg.getBoundingClientRect();
    const sx = g.W / rect.width, sy = g.H / rect.height;
    const mx = (ev.clientX - rect.left) * sx;
    const my = (ev.clientY - rect.top) * sy;
    let best = null, bestD = 1e18;
    rows.forEach(r => {
      const d = Math.abs(g.X(r.year) - mx);
      if (d < bestD) { bestD = d; best = r; }
    });
    if (!best || bestD > cw / 2 + 8) { tip.style.display = "none"; return; }
    const chg = best.change_pct == null
      ? "<span class='up'>新设上市</span>"
      : `<span class="${best.change_pct >= 0 ? 'up' : 'down'}">${best.change_pct >= 0 ? "涨" : "跌"} ${Math.abs(best.change_pct).toFixed(1)}%</span>`;
    tip.innerHTML = `<b>${best.year}年</b> 开 ${best.open} · 收 ${best.close} · 高 ${best.high} · 低 ${best.low}　${chg}`;
    tip.style.display = "block";
    tip.style.left = Math.min(mx / sx + 14, wrap.clientWidth - 200) + "px";
    tip.style.top = Math.max(6, my / sy - 8) + "px";
  });
  svg.addEventListener("mouseleave", () => { tip.style.display = "none"; });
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
  return [s.kind === "national" ? "国家级公司" : "地方企业",
          s.scope || (s.state + (s.industries ? " · 主营" + s.industries : ""))]
    .filter(Boolean).join(" · ") || s.name;
}

function stockTitle(s) {
  return s.orig && s.orig !== s.name ? `${esc(s.name)}（前身${esc(s.orig)}）` : esc(s.name);
}

/* ---------------------------------------------------------------------------
 * 股市图 (2026-09): 改用 TradingView Lightweight Charts (本地 assets/ 下的
 * lightweight-charts.standalone.production.js, 离线可用), 月K + 均线 +
 * 波幅副图 + 十字光标读数 —— 与真实行情软件同构。
 * 月K 取自 raw JSON 的 stock_market.*.monthly (journal_save 落在快照里);
 * 旧会话无月K时回退下面的手写年K SVG (candleChartSvg / attachCandleTip)。
 * 波幅副图 = 月内高−低 (由给定行情推导, 不引入任何编造数字)。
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
  if (!LW || !monthlySeries(rows).length) {
    // 旧会话无月K / 库缺失: 回退手写年K SVG + 自带悬停提示
    host.innerHTML = candleChartSvg(rows, pal);
    attachCandleTip(host.querySelector(".candle-svg"), rows);
    return;
  }
  buildMarketChart(host, rows, pal);
}

function renderOneStock(s, pal) {
  const unit = CHARTS.unit || "";
  const title = stockTitle(s) + (unit ? "（" + unit + "）" : "");
  return `<div class="stock-chart"><div class="chart-title">${title}</div>`
       + '<div class="lw-host"></div></div>';
}

function renderStockChart(div, curYear) {
  // 重绘前销毁旧实例: 不限定范围, 因为换年时整个 stage 会被替换, 旧宿主已脱离文档,
  // 按范围匹配会漏掉它们而留下永不销毁的实例与 ResizeObserver。
  disposeCharts();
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
  if (stocks.length) {
    if (curStock == null || !stocks.some(s => s.name === curStock)) {
      curStock = stocks[0].name;   // 默认选开市最早者 (stocks 已按首年排序)
    }
    html += '<div class="stock-btns">';
    stocks.forEach(s => {
      const r = s.rows[s.rows.length - 1];
      const chg = r ? r.change_pct : null;
      const badge = chg == null
        ? '<span class="chg new">新</span>'
        : `<span class="chg ${chg >= 0 ? "chg-up" : "chg-down"}">`
          + (chg >= 0 ? "+" : "-") + Math.abs(chg).toFixed(1) + "%</span>";
      html += `<button type="button" class="stock-btn${s.name === curStock ? " active" : ""}"`
        + ` data-name="${esc(s.name)}" title="${esc(stockSub(s))}">`
        + esc(s.name) + badge + "</button>";
    });
    html += "</div>";
    const cur = stocks.find(s => s.name === curStock);
    if (cur) html += '<div class="stock-pane">' + renderOneStock(cur, pal) + "</div>";
  }
  div.innerHTML = html;
  // 建图必须在元素入文档之后 (Lightweight Charts 按容器实际宽度绘制);
  // 旧实例 (含上一年的) 已在函数开头统一销毁。
  mountMarket(div.querySelector(".stock-exchange .lw-host"), exRows, pal);
  const cur0 = stocks.find(s => s.name === curStock);
  mountMarket(div.querySelector(".stock-pane .lw-host"), cur0 ? cur0.rows : null, pal);
  div.querySelectorAll(".stock-btn").forEach(b => b.addEventListener("click", () => {
    curStock = b.dataset.name;
    const pane = div.querySelector(".stock-pane");
    const s = stocks.find(x => x.name === curStock);
    if (s && pane) {
      disposeCharts(pane);          // 只销毁个股窗格的图, 指数图保留
      pane.innerHTML = renderOneStock(s, pal);
      mountMarket(pane.querySelector(".lw-host"), s.rows, pal);
    }
    div.querySelectorAll(".stock-btn").forEach(x =>
      x.classList.toggle("active", x === b));
  }));
}

function renderCharts(root) {
  root.querySelectorAll(".chart").forEach(div => {
    const kind = div.dataset.chart;
    if (kind === "macro") renderMacroChart(div, year);
    else if (kind === "stock") renderStockChart(div, year);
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

function bindMapTips(root) {
  root.querySelectorAll(".map-figure").forEach(fig => {
    const svg = fig.querySelector("svg");
    if (!svg) return;
    const data = (MAPS && MAPS[year]) || {};
    // 州 GDP 悬浮提示口径: 存档只提供州间分布代理 (州内建筑利润合计), 绝对量按
    // 该年国家 GDP × 州占比得出, 与正文/图表同一币种与同一总额 (旧数据同样适用)。
    const macroRow = (CHARTS.macro || []).find(r => r.year === year);
    const natGdp = (macroRow && typeof macroRow.gdp === "number") ? macroRow.gdp : null;
    svg.querySelectorAll("[id^='STATE_']").forEach(g => {
      const rk = g.getAttribute("id");
      const det = data[rk];
      if (!det) return;
      const stateGdp = (natGdp != null && det.gdp_pct != null)
        ? natGdp * det.gdp_pct / 100 : det.gdp;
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
function yearsOf(k) {
  if (k === "电影剧本") return movieStudioYears();
  return ARTICLES.filter(a => a.type === k).map(a => a.year).sort((x, y) => x - y);
}
function has(k) {
  if (k === "电影剧本") return movieStudioYears().length > 0;
  return ARTICLES.some(a => a.type === k);
}
function labelOf(k, y) {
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
  type = k;
  document.querySelectorAll(".tab-btn").forEach(b =>
    b.classList.toggle("active", b.dataset.kind === k));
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

// ---- 宪法悬浮窗 (2026-09) ----
const constBtn = document.getElementById("const-btn");
const constPanel = document.getElementById("constitution");
const constBody = document.getElementById("const-body");
const constYears = Object.keys(CONSTITUTIONS).sort();

function fmtZhDate(s) {
  const txt = String(s || "").trim();
  if (!txt) return "";
  const m = txt.match(/^(\\d{4})[.\\-/](\\d{1,2})[.\\-/](\\d{1,2})/);
  return m ? `${Number(m[1])}年${Number(m[2])}月${Number(m[3])}日` : txt;
}

function amendHtml(a, inChapter) {
  const isNote = a.kind === "concession" || a.display_kind === "note";
  const cls = isNote ? "c-amend-note" : "c-amend";
  const head = a.kind === "concession"
    ? `<b>${esc(a.name || "政治让步")}</b>`
    : `<b>《${esc(a.name || "法律附则")}》</b>`;
  const where = inChapter
    ? (isNote ? "（附注）" : "（增修条款）")
    : (a.law_zh ? `（附于《${esc(a.law_zh)}》）` : "");
  const zhDate = a.added_date_zh || fmtZhDate(a.added_date);
  const date = zhDate
    ? `<span class="c-date">自${esc(zhDate)}起施行</span>` : "";
  const desc = a.desc ? `：${esc(a.desc)}` : "";
  return `<div class="${cls}">${head}${where}${desc}${date}</div>`;
}

function mergedTagsHtml(list) {
  if (!list || !list.length) return "";
  const parts = list.map(a => {
    const zhDate = a.added_date_zh || fmtZhDate(a.added_date);
    const label = esc(a.name || "法律附则") + (zhDate ? `（${esc(zhDate)}）` : "");
    const tip = a.desc ? ` title="${esc(a.desc)}"` : "";
    return `<span class="c-merged-tag"${tip}>${label}</span>`;
  });
  return `<div class="c-merged">已并入：${parts.join(" · ")}</div>`;
}

function renderConstitution() {
  if (!constYears.length) return;
  const p = (year == null) ? null : CONSTITUTIONS[String(year)];
  if (!p) {
    constBody.innerHTML = '<div class="c-title">现行宪法</div>'
      + '<p class="c-none">该年无宪法数据。</p>';
    return;
  }
  const titleText = p.doc_title || "现行宪法";
  const titleTip = p.style_name ? ` title="文体：${esc(p.style_name)}"` : "";
  let html = `<div class="c-title"${titleTip}>${esc(titleText)}</div>`
    + `<div class="c-sub">${esc(p.country || "")}`
    + (p.govt ? `｜${esc(p.govt)}` : "") + `｜${esc(p.year)}年</div>`;
  const metaBits = [];
  if (p.official_languages && p.official_languages.length) {
    metaBits.push(`官方语言：${esc(p.official_languages.join("、"))}`);
  }
  if (p.law_count) metaBits.push(`现行法律共 ${esc(p.law_count)} 条`);
  if (metaBits.length) html += `<div class="c-count">${metaBits.join("｜")}</div>`;
  // 新版数据用 groups (全部现行法条按法律组归集); 旧数据回退到 chapters (仅五章)
  const groups = p.groups || (p.chapters || []).map(c => ({
    title: c.title, chapter: c.cn_no,
    laws: [{zh: c.law_zh, clause: c.clause, amendments: c.amendments}],
  }));
  groups.forEach(g => {
    html += `<div class="c-chapter"><div class="c-head">`
      + (g.chapter ? `第${esc(g.chapter)}章 ` : "") + `${esc(g.title)}</div>`;
    (g.laws || []).forEach(law => {
      html += '<div class="c-law-row">'
        + `<span class="c-law-name">《${esc(law.zh)}》</span>`;
      if (law.clause) html += `<p class="c-clause">${esc(law.clause)}</p>`;
      const allAms = law.amendments || [];
      const mergedAms = allAms.filter(a => a && a.merged);
      const standaloneAms = allAms.filter(a => a && !a.merged);
      if (mergedAms.length) html += mergedTagsHtml(mergedAms);
      standaloneAms.forEach(a => { html += amendHtml(a, true); });
      html += "</div>";
    });
    html += "</div>";
  });
  const others = p.other_amendments || [];
  if (others.length) {
    html += '<div class="c-chapter"><div class="c-head">其他现行附则</div>';
    others.forEach(a => { html += amendHtml(a, false); });
    html += "</div>";
  }
  constBody.innerHTML = html;
}

function showConstitution(on) {
  if (on && window.innerWidth < 1380) showToc(false);
  constPanel.classList.toggle("hidden", !on);
  document.body.classList.toggle("const-open", on);
  constBtn.classList.toggle("active", on);
}

constBtn.addEventListener("click", () => {
  showConstitution(constPanel.classList.contains("hidden"));
});
document.getElementById("const-close").addEventListener("click", () => {
  showConstitution(false);
});

// ---- 左侧本期目录 (TOC) + 报眉出版日期/期号 + 阅读增强 ----
const tocBtn = document.getElementById("toc-btn");
const tocPanel = document.getElementById("toc");
const tocList = document.getElementById("toc-list");
const readProgress = document.getElementById("read-progress");
const backTopBtn = document.getElementById("back-top");
let tocObserver = null;

function showToc(on) {
  if (on && window.innerWidth < 1380) showConstitution(false);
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

function enhanceArticleLayout(paperEl, art) {
  if (!paperEl) return;
  const mh = paperEl.querySelector("h1.masthead");
  const bannerHtml = buildPubBannerHtml(art);
  if (mh && bannerHtml) {
    mh.insertAdjacentHTML("afterend", bannerHtml);
  }
  if (art.type === "杂志") {
    // 卷首语精排卡: 刊眉与第一条 <hr> 之间的导言段落
    const anchor = paperEl.querySelector(".pub-banner") || mh;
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
      while (cur && cur.tagName !== "HR" && cur.tagName !== "H2") {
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

function updateNavButtons() {
  const years = type == null ? [] : yearsOf(type);
  const i = years.indexOf(year);
  const prevBtn = document.querySelector('.years .nav-btn[data-dir="prev"]');
  const nextBtn = document.querySelector('.years .nav-btn[data-dir="next"]');
  if (prevBtn) prevBtn.disabled = !(i > 0);
  if (nextBtn) nextBtn.disabled = !(i >= 0 && i < years.length - 1);
}

// 字号三档 + 日间/暗夜煤油灯模式 (localStorage 持久化)
const FONT_STEPS = [15.5, 17, 19];
let fontIdx = 1;
try {
  const savedF = Number(localStorage.getItem("v3j_font_idx"));
  if (savedF >= 0 && savedF < FONT_STEPS.length) fontIdx = savedF;
} catch (e) {}
function applyFont() {
  document.documentElement.style.setProperty("--body-size", FONT_STEPS[fontIdx] + "px");
  try { localStorage.setItem("v3j_font_idx", String(fontIdx)); } catch (e) {}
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

// 全文复制拦截: Ctrl+A / Cmd+A 时仅选中正文 .paper, 彻底排除顶栏/TOC/宪法窗等 UI
document.addEventListener("keydown", ev => {
  const tag = (ev.target && ev.target.tagName) || "";
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || (ev.target && ev.target.isContentEditable)) return;
  if ((ev.ctrlKey || ev.metaKey) && !ev.altKey && ev.key.toLowerCase() === "a") {
    const paperEl = stage.querySelector(".paper");
    if (paperEl && type !== "电影剧本") {
      ev.preventDefault();
      const range = document.createRange();
      range.selectNodeContents(paperEl);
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

let constSavedOpen = null;
let tocInitDone = false;

function render() {
  const isMovie = type === "电影剧本";
  document.body.classList.toggle("movie-studio-mode", isMovie);
  if (isMovie) {
    if (constSavedOpen === null) {
      constSavedOpen = !constPanel.classList.contains("hidden");
    }
    if (!constPanel.classList.contains("hidden")) {
      showConstitution(false);
    }
    showToc(false);
    tocBtn.hidden = true;
  } else if (constSavedOpen !== null) {
    if (constSavedOpen && constYears.length) {
      showConstitution(true);
    }
    constSavedOpen = null;
  }
  renderConstitution();
  updateNavButtons();
  if (isMovie && window.MovieStudio && MOVIE_STUDIO && MOVIE_STUDIO.catalog) {
    if (year == null) {
      stage.innerHTML = '<p class="empty">当前战役暂无可用年份数据</p>';
      return;
    }
    window.MovieStudio.mount(stage, year);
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

// 初始化剧本工坊互动引擎
if (window.MovieStudio && MOVIE_STUDIO && MOVIE_STUDIO.catalog) {
  window.MovieStudio.init(MOVIE_STUDIO);
}
// 默认始终锚定最新「报纸」(即使已生成封档总评), 无报纸时再按页签顺序回退
const firstKind = has("报纸") ? "报纸" : kinds.find(k => has(k));
if (firstKind) {
  buildTabs();
  selectType(firstKind);
}
// 宪法悬浮窗: 有宪法数据的会话才显示入口; 宽屏 (不与正文列重叠) 默认展开
if (constYears.length) {
  constBtn.hidden = false;
  showConstitution(window.innerWidth >= 1380);
  renderConstitution();
}
</script>
</body>
</html>
"""


# 宪法附刊 (2026-09 前): 报纸「政界动态」正文末尾由程序端插入的《现行宪法要览》
# 块。宪法现已改由阅读页右侧悬浮窗呈现 (data/constitution_<年份>.json), 存量 md
# 里的该块在生成 HTML 时确定性剔除: 从「附：现行宪法要览」前的 <hr> 起, 摘到
# 下一个 <hr> (或文章结束) 之前。
_CONSTITUTION_ANNEX_RE = re.compile(
    r"<hr>\s*<p><strong>附：现行宪法要览（节选）</strong></p>.*?(?=<hr>|\Z)",
    re.S)


def _strip_constitution_annex(html):
    """剔除存量报纸 HTML 里的《现行宪法要览》附刊块 (改由悬浮窗呈现)。"""
    return _CONSTITUTION_ANNEX_RE.sub("", html or "")


_SCRIPT_SLUG_DETECT_RE = re.compile(r"^###\s+场\s*\d+\s*·", re.M)
_SCRIPT_DLG_DETECT_RE = re.compile(r"^\*\*[^*]+\*\*(?:（[^）]+）)?：", re.M)
_SYNOPSIS_HEAD_DETECT_RE = re.compile(r"^>\s*\*\*体裁\*\*｜", re.M)
_SYNOPSIS_ACT_DETECT_RE = re.compile(r"^##\s+第一幕", re.M)
_SCRIPT_META_MEDIUM_RE = re.compile(r"媒介:\s*(stage|silent|sound)")
_SCRIPT_DLG_LINE_RE = re.compile(r"^\*\*([^*]+)\*\*(?:（([^）]+)）)?：(.+)$")
_SCRIPT_SLUG_LINE_RE = re.compile(r"^###\s+(场\s*\d+)\s*·\s*(.+)$")
_SCRIPT_IT_LINE_RE = re.compile(r"^>\s*【字幕卡】(.+)$")
_SCRIPT_TR_LINE_RE = re.compile(r"^\*【(.+)】\*$")


def _inline_md_html(text):
    """行内 Markdown 转义与粗斜体渲染（用于梗概/剧本结构化块内文本）。"""
    s = html.escape(text or "")
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"\*(.+?)\*", r"<em>\1</em>", s)
    return s


def render_movie_html(md_text):
    """电影梗概/剧本三模式渲染:
    1) 存量分场剧本 (命中 ### 场N + **角色**：台词) → .script-wrap 剧场模式 (旧期零破坏);
    2) 新版电影梗概 (命中 > **体裁**｜ + ## 第一幕, 无分场台词) → .script-wrap.synopsis-mode 梗概精排;
    3) 早期散文旧稿 → 自动回退 md_to_html。"""
    raw = str(md_text or "").replace("\r\n", "\n").replace("\r", "\n")
    is_script = bool(_SCRIPT_SLUG_DETECT_RE.search(raw) and _SCRIPT_DLG_DETECT_RE.search(raw))
    is_synopsis = (not is_script) and bool(
        _SYNOPSIS_HEAD_DETECT_RE.search(raw) and _SYNOPSIS_ACT_DETECT_RE.search(raw)
    )
    if not is_script and not is_synopsis:
        return md_to_html(raw)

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
    wrap_cls = "script-wrap synopsis-mode" if is_synopsis else "script-wrap"
    out = [f'<div class="{wrap_cls}" data-medium="{medium}">']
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
        if s in ("## 登场人物", "## 主要人物"):
            cast_title = s[3:].strip()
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
                f'<section class="script-cast-box"><h2>{html.escape(cast_title)}</h2>'
                f'<ul>{"".join(cast_items)}</ul></section>'
            )
            continue
        if s.startswith("## "):
            out.append(f'<h2 class="script-act">{_inline_md_html(s[3:].strip())}</h2>')
            i += 1
            continue
        if is_script:
            m_slug = _SCRIPT_SLUG_LINE_RE.match(s)
            if m_slug:
                out.append(
                    '<h3 class="script-slugline">'
                    f'<span class="slug-no">{html.escape(m_slug.group(1))}</span>'
                    f'<span class="slug-meta">{_inline_md_html(m_slug.group(2))}</span></h3>'
                )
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
        if is_script:
            m_tr = _SCRIPT_TR_LINE_RE.match(s)
            if m_tr:
                cue = m_tr.group(1).strip()
                cls = "script-transition" if len(cue) <= 24 else "script-stage-dir"
                out.append(f'<div class="{cls}">【{_inline_md_html(cue)}】</div>')
                i += 1
                continue
            m_dlg = _SCRIPT_DLG_LINE_RE.match(s)
            if m_dlg:
                who = html.escape(m_dlg.group(1).strip())
                paren = (m_dlg.group(2) or "").strip()
                speech = _inline_md_html(m_dlg.group(3).strip())
                paren_html = f'<span class="script-paren">（{html.escape(paren)}）</span>' if paren else ""
                out.append(
                    '<div class="script-dialogue">'
                    f'<div class="script-cue"><span class="script-speaker">{who}</span>{paren_html}</div>'
                    f'<p class="script-speech">{speech}</p></div>'
                )
                i += 1
                continue
        if s == "---":
            out.append("<hr>")
            i += 1
            continue
        if s in ("*— 全剧终 —*", "— 全剧终 —", "—— 剧终 ——", "*— 剧情梗概完 —*", "— 剧情梗概完 —"):
            out.append(f'<div class="script-end">{html.escape(s.strip("*"))}</div>')
            i += 1
            continue
        p_cls = "synopsis-para" if is_synopsis else "script-action"
        out.append(f'<p class="{p_cls}">{_inline_md_html(s)}</p>')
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
    if not m and isinstance(raw, dict):
        rd = str(raw.get("date") or "")
        m = re.match(r"(\d{4})\.(\d{1,2})\.(\d{1,2})", rd)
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
    return {
        "date": date_zh,
        "weekday": weekday,
        "issue_no": issue_no,
        "issue_short": issue_short,
        "place": place,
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
            rendered = render_movie_html(text) if kind == "电影剧本" else md_to_html(text)
            entry = {
                "type": kind,
                "year": year,
                "html": _strip_constitution_annex(rendered),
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


def _collect_constitution_data(base_dir):
    """读取会话 data/constitution_<年份>.json (右侧宪法悬浮窗的数据源)。

    由 journal.write_constitution_json 每年落盘一份; 旧会话无该文件时返回空表,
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
        if isinstance(payload, dict) and payload.get("chapters"):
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
    """月K 序列 → [{m, open, high, low, close, turnover}, …] (只留四值齐全的月份)。

    数据来自 journal_save._stock_monthly_ohlc: 每年 12 根, 开=上月收、收=链式
    价格; turnover 为月换手率 (程序模拟口径, 见 journal_save._attach_turnover),
    阅读页乘公司股本即成交量。旧快照 (缓存版本 < 11) 无该字段时返回空列表,
    页面回退年K单蜡烛。"""
    out = []
    for mo in monthly or []:
        if not isinstance(mo, dict):
            continue
        if not all(isinstance(mo.get(k), (int, float))
                   for k in ("open", "high", "low", "close")):
            continue
        tn = mo.get("turnover")
        out.append({"m": int(mo.get("m") or (len(out) + 1)),
                    "open": mo["open"], "high": mo["high"],
                    "low": mo["low"], "close": mo["close"],
                    "turnover": tn if isinstance(tn, (int, float)) else None})
    return out


def _collect_chart_data(base_dir):
    """读取会话 data/raw_*.json, 汇总图表历史:
    macro: 逐年 GDP/人口/生活水平/识字率;
    stock: 各标的逐年开收高低 (按 enterprise_id 分组, 兼容旧格式按 name;
           同名标的合并为一只, 兼容并购/退市后同名重新上市的历史数据);
    exchange: 交易所指数逐年开收高低 (自开市年连续);
    market: 逐年大盘概况 (涨跌家数/均值/领涨领跌/市场事件)。
    附带 player/capital (交易所指数命名用: 市场中心州首府 hub 名) 与
    palette ("east" 红涨绿跌 / "west" 绿涨红跌, 由玩家国名判定)。
    个股价格与宏观 GDP/实际GDP 均按「当年汇率」换算为主币 (游戏镑 × 1英镑兑
    X主币, 与报纸正文 format_money 同口径); 旧年份无汇率数据时回退首个有汇率
    年份的汇率, 保持口径一致; 交易所指数是点数, 不换算。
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
        # 当年汇率 (1英镑兑主币): 个股价格换算用; 无数据年份留空 (回退策略见下)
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
                key = name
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
                    # 月K (12 根/年, journal_save._stock_monthly_ohlc 产出):
                    # 供阅读页画真实月线图; 旧快照无该字段时为空, 页面回退年K。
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
    # 写 34.97亿里拉而图里画 918.2万。旧年份无汇率数据时回退首个有汇率年份,
    # 保证同一币种口径 (页面不再标注折算说明)。
    first_rate = next((rates[y] for y in sorted(rates)), None)
    for r in macro:
        rate = rates.get(r["year"]) or first_rate
        if rate and rate != 1.0:
            for k in ("gdp", "gdp_real"):
                if isinstance(r.get(k), (int, float)):
                    r[k] = round(r[k] * rate, 2)
    for rec in stock.values():
        for r in rec["rows"]:
            rate = rates.get(r["year"]) or first_rate
            if rate and rate != 1.0:
                r["open"] = round(r["open"] * rate, 2)
                r["high"] = round(r["high"] * rate, 2)
                r["low"] = round(r["low"] * rate, 2)
                r["close"] = round(r["close"] * rate, 2)
                for mo in r.get("monthly") or []:
                    for k in ("open", "high", "low", "close"):
                        mo[k] = round(mo[k] * rate, 2)
    # 交易所指数是点数, 年线与月线都不乘汇率 (与个股/宏观的金额口径不同)
    # 同名标的合并为一只 (兼容历史数据), 同名同年以较后企业为准 (确定性)
    merged = {}
    for rec in sorted(stock.values(),
                      key=lambda r: (r["rows"][0]["year"] if r["rows"] else 9999,
                                     r["id"])):
        nm = rec["name"]
        base = merged.get(nm)
        if base is None:
            merged[nm] = rec
            continue
        by_year = {r["year"]: r for r in base["rows"]}
        for r in rec["rows"]:
            by_year[r["year"]] = r
        base["rows"] = [by_year[y] for y in sorted(by_year)]
        for k in ("kind", "state", "industries", "orig"):
            if base.get(k) is None:
                base[k] = rec.get(k)
        if rec.get("scope"):
            base["scope"] = rec["scope"]
    stocks_out = list(merged.values())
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


def _copy_assets(base):
    """把阅读页用到的本地静态资源复制到会话目录 (与 index.html 同级)。

    目前只有 TradingView Lightweight Charts (股市月K图, Apache-2.0):
    页面用相对路径 `<script src="assets/…">` 加载, 离线 file:// 打开同样有效
    (浏览器允许同目录 script 标签, 不允许 XHR/fetch)。库缺失时返回 False,
    页面自动回退到手写年K SVG (_collect_chart_data 仍在, 不报错)。"""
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
        _copy_assets(base)
        # 社论疆域图: 逐篇报纸注入 map SVG + 收集悬浮数据
        entries, map_data = _inject_map_figures(base, entries)
        title = folder
        out = (TEMPLATE
               .replace("__TITLE__", html.escape(title))
               .replace("__FOLDER__", html.escape(folder))
               .replace("__ARTICLES__", json.dumps(entries, ensure_ascii=False).replace("</", "<\\/"))
               .replace("__CHARTS__", json.dumps(charts, ensure_ascii=False).replace("</", "<\\/"))
               .replace("__CONSTITUTIONS__", json.dumps(constitutions, ensure_ascii=False).replace("</", "<\\/"))
               .replace("__MAPS__", json.dumps(map_data, ensure_ascii=False).replace("</", "<\\/"))
               .replace("__MOVIE_STUDIO__", json.dumps(movie_studio, ensure_ascii=False).replace("</", "<\\/")))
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


def migrate_folder(journal_dir, folder):
    """把散落在会话根目录的 报纸_*.md / 杂志_*.md 移入 报纸/ 杂志/ 子目录。
    返回移动的文件数。"""
    base = os.path.join(journal_dir, folder)
    if not os.path.isdir(base):
        return 0
    moved = 0
    for kind in KINDS:
        sub = os.path.join(base, kind)
        targets = [fn for fn in os.listdir(base)
                   if (m := FILE_RE.match(fn)) and m.group(1) == kind]
        if not targets:
            continue
        try:
            os.makedirs(sub, exist_ok=True)
        except OSError:
            continue
        for fn in targets:
            src = os.path.join(base, fn)
            if os.path.isfile(src):
                shutil.move(src, os.path.join(sub, fn))
                moved += 1
    return moved


def cmd_rebuild(args):
    journal_dir = _journal_dir()
    if not os.path.isdir(journal_dir):
        print(f"输出目录不存在: {journal_dir}")
        return 1
    if args:
        targets = list(args)
    else:
        targets = sorted(os.listdir(journal_dir))
    total_moved = total_pages = 0
    for name in targets:
        base = os.path.join(journal_dir, name)
        if not os.path.isdir(base):
            continue
        if name == "Archive" and not args:
            continue
        moved = migrate_folder(journal_dir, name)
        path = rebuild_session(journal_dir, name)
        if moved:
            print(f"[{name}] 迁移 {moved} 个文件")
        if path:
            print(f"[{name}] 阅读页已生成: {path}")
            total_pages += 1
        total_moved += moved
    print(f"完成: 迁移 {total_moved} 个文件, 生成 {total_pages} 个阅读页")
    return 0


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "rebuild"
    if cmd != "rebuild":
        print("用法: python htmlview.py rebuild [国家名 ...]")
        return 1
    return cmd_rebuild(sys.argv[2:])


if __name__ == "__main__":
    sys.exit(main())
