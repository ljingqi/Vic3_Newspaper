#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""维多利亚3 电影剧本 / 时代新剧生成模块 (movie.py)
====================================================
单次 LLM 调用一次性生成完整三幕标准分场剧本：
- 上游由 `movie_bible.py` 确定性构建「故事圣经 (StoryBible)」与 100% 纯正向提示词；
- 本模块负责单次调用模型（`max_tokens=8000`）、7 步确定性后处理与格式归一化、
  三幕完整性门禁、落盘 `电影剧本_<年份>.md`、更新跨年防重台账 `movie_history.json`
  并刷新阅读页 (`htmlview.rebuild_session`)。

命令行单年生成/重生成用法：
    python movie.py 1935 --folder 美利坚合众国
"""

import argparse
from dataclasses import dataclass, field
import datetime
import json
import os
import re
import sys

import journal
import movie_bible as MB


# ---------------------------------------------------------------------------
# 后处理结果结构
# ---------------------------------------------------------------------------

@dataclass
class ScriptResult:
    title: str
    logline: str
    body: str
    markdown: str
    scene_count: int
    char_count: int
    passed_gate: bool
    issues: list = field(default_factory=list)


# ---------------------------------------------------------------------------
# 7 步确定性后处理与拼装流水线
# ---------------------------------------------------------------------------

_ACT_HEAD_RE = re.compile(
    r"^(?:#{1,4}\s*|\*\*\s*)?(第[一二三123]幕)(?:\s*[：:·—\-－]\s*(.+?))?(?:\s*\*\*)?\s*$"
)
_ACT_NUM_MAP = {"第1幕": "第一幕", "第2幕": "第二幕", "第3幕": "第三幕"}

_SLUG_RE = re.compile(
    r"^(?:#{2,5}\s*|\*\*\s*)?(?:第\s*([一二三四五六七八九十\d]+)\s*场|场\s*([一二三四五六七八九十\d]+))"
    r"\s*[·•\-—:：/／\s]+\s*(.+?)(?:\s*\*\*)?\s*$"
)
_INTERTITLE_RE = re.compile(
    r"^(?:>\s*)?(?:\*?\s*)?(?:【字幕卡】|字幕卡\s*[：:])\s*(.+?)(?:\s*\*)?\s*$"
)
_TRANSITION_RE = re.compile(
    r"^(?:\*|_)?\s*[【\[（(]\s*((?:淡入|淡出|黑屏|切至|快切|化入|化出|叠化|转场|幕启|幕落|暗场|追光|配乐|画外声|音效)[^】\]）)]*)\s*[】\]）)]\s*(?:\*|_)?\s*$"
)
_END_LINE_RE = re.compile(r"^(?:[-—─=*#\s]*)(?:全剧终|剧终|完)(?:[-—─=*#\s]*)$")

_BOLD_DIALOGUE_RE = re.compile(
    r"^\*\*([^*：:]+?)\*\*\s*(?:[（(]([^）)]+)[）)])?\s*[：:]\s*(.+)$"
)


def _extract_title_and_logline(raw_text, bible):
    """步骤 1: 多级容错提取剧名与一句话梗概。"""
    text = str(raw_text or "").replace("\r\n", "\n").replace("\r", "\n")
    head_lines = text.split("\n")[:25]
    title = ""
    logline = ""

    for ln in head_lines:
        s = ln.strip()
        if not s:
            continue
        if not title:
            m = re.match(r"^(?:\*\*)?【剧名】(?:\*\*)?\s*[：:]?\s*(.+)$", s)
            if not m:
                m = re.match(r"^(?:剧名|片名|标题)\s*[：:]\s*(.+)$", s)
            if not m:
                m = re.match(r"^#\s+(.+)$", s)
            if m:
                cand = m.group(1).strip().strip("《》「」『』\"'“”* ")
                if 2 <= len(cand) <= 18:
                    title = cand
                    continue
        if not logline:
            m = re.match(r"^(?:\*\*)?【(?:一句话)?梗概】(?:\*\*)?\s*[：:]?\s*(.+)$", s)
            if not m:
                m = re.match(r"^(?:一句话梗概|梗概|故事梗概)\s*[：:]\s*(.+)$", s)
            if m:
                cand = m.group(1).strip().strip("「」\"'“” ")
                if len(cand) >= 10:
                    logline = cand
                    continue

    return (title or bible.fallback_title), (logline or bible.conflict_one_liner)


def _slice_from_first_act(raw_text):
    """步骤 2: 从首个「第一幕」标题起切片，丢弃前置杂讯与模型自造人物表。"""
    text = str(raw_text or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    for idx, ln in enumerate(lines):
        s = ln.strip()
        m = _ACT_HEAD_RE.match(s)
        if m and m.group(1) in ("第一幕", "第1幕"):
            return "\n".join(lines[idx:])
    # 兜底: 若未找到第一幕，从首个场次头起切
    for idx, ln in enumerate(lines):
        if _SLUG_RE.match(ln.strip()):
            return "\n".join(lines[idx:])
    return text.strip()


def _known_speakers(bible):
    """构建已知角色全名与简称集合（按长度倒序，优先匹配全名）。"""
    names = set()
    for c in (bible.cast or []):
        nm = (c.name or "").strip()
        if not nm:
            continue
        names.add(nm)
        if "·" in nm:
            for part in nm.split("·"):
                if len(part.strip()) >= 2:
                    names.add(part.strip())
    return sorted(names, key=len, reverse=True)


def _normalize_dialogue_line(line, speakers):
    """步骤 4: 将台词行统一规范为 `**角色**（神态）：台词` 或 `**角色**：台词`。"""
    s = line.strip()
    m = _BOLD_DIALOGUE_RE.match(s)
    if m:
        who = m.group(1).strip()
        paren = (m.group(2) or "").strip()
        speech = m.group(3).strip()
        # 处理角色名内部已附带半角括号的情况: **阿瑟(画外音)**
        who = who.replace("(", "（").replace(")", "）")
        if paren:
            return f"**{who}**（{paren}）：{speech}"
        return f"**{who}**：{speech}"

    for sp in speakers:
        if not s.startswith(sp):
            continue
        rest = s[len(sp):]
        # 允许 `角色（画外音）（低声）：台词` 或 `角色（低声）：台词` 或 `角色：台词`
        m2 = re.match(
            r"^\s*(?:[（(](画外音|旁白|电话音|广播声)[）)])?\s*"
            r"(?:[（(]([^）)]+)[）)])?\s*[：:]\s*(.+)$",
            rest,
        )
        if m2:
            tag = (m2.group(1) or "").strip()
            paren = (m2.group(2) or "").strip()
            speech = m2.group(3).strip()
            who = f"{sp}（{tag}）" if tag else sp
            if paren:
                return f"**{who}**（{paren}）：{speech}"
            return f"**{who}**：{speech}"
    return s


def _normalize_slug_body(body_text, medium):
    """规整场次头分隔符为 `·`，保持景别/地点/时段清爽统一。"""
    parts = [p.strip() for p in re.split(r"\s*[·•—\-/／]+\s*", body_text.strip()) if p.strip()]
    if medium == "stage":
        joined = " · ".join(parts)
        if not joined.startswith("舞台布景"):
            joined = "舞台布景：" + joined
        return joined
    return " · ".join(parts) if parts else body_text.strip()


def _normalize_script_body(sliced_text, bible):
    """步骤 3–6: 幕标题、场次序号、台词块、字幕卡、转场与排版清洗。"""
    speakers = _known_speakers(bible)
    out_lines = []
    scene_seq = 0

    for raw_ln in sliced_text.split("\n"):
        s = raw_ln.strip()
        if not s:
            out_lines.append("")
            continue
        if _END_LINE_RE.match(s):
            continue

        # 幕标题归一化
        m_act = _ACT_HEAD_RE.match(s)
        if m_act:
            act_cn = _ACT_NUM_MAP.get(m_act.group(1), m_act.group(1))
            sub = (m_act.group(2) or "").strip().strip("《》「」* ")
            out_lines.append(f"## {act_cn}：{sub}" if sub else f"## {act_cn}")
            continue

        # 场次头归一化与顺序重排
        m_slug = _SLUG_RE.match(s)
        if m_slug:
            scene_seq += 1
            norm_body = _normalize_slug_body(m_slug.group(3), bible.medium)
            out_lines.append(f"### 场{scene_seq} · {norm_body}")
            continue

        # 默片字幕卡归一化
        m_it = _INTERTITLE_RE.match(s)
        if m_it:
            quote = m_it.group(1).strip().strip("「」『』\"'“”")
            out_lines.append(f"> 【字幕卡】「{quote}」")
            continue

        # 转场与声画提示归一化
        m_tr = _TRANSITION_RE.match(s)
        if m_tr:
            cue = m_tr.group(1).strip()
            out_lines.append(f"*【{cue}】*")
            continue

        # 台词块归一化
        norm_ln = _normalize_dialogue_line(s, speakers)
        out_lines.append(norm_ln)

    body = "\n".join(out_lines)
    # 压缩多余空行，确保块间留单空行
    body = re.sub(r"\n{3,}", "\n\n", body).strip()
    try:
        body = journal.clean_number_spaces(body)
    except Exception:
        pass
    return body, scene_seq


def _assemble_header_and_cast(title, logline, bible):
    """程序端 100% 确定性拼装剧名、片头元信息卡与登场人物表。"""
    loc_str = (
        f"{bible.country_name}·{bible.anchor_state}（{bible.anchor_hub}）"
        if bible.anchor_hub and bible.anchor_hub != bible.anchor_state
        else f"{bible.country_name}·{bible.anchor_state}"
    )
    parts = [
        f"# 《{title}》",
        (
            f"> **体裁**｜{bible.medium_label}（{bible.medium_subtitle} · {bible.censorship_tag}）"
            f"　|　**年份**｜{bible.year} 年\n"
            f"> **背景**｜{loc_str}　|　**类型**｜{bible.primary_genre} / {bible.secondary_genre}\n"
            f"> **梗概**｜{logline}"
        ),
        "## 登场人物",
    ]
    cast_lines = []
    for c in bible.cast:
        cast_lines.append(
            f"- **{c.name}**（{c.age_band}，{c.identity}｜{c.life_texture}）：{c.want}。"
        )
    parts.append("\n".join(cast_lines))
    return "\n\n".join(parts)


def parse_and_assemble_script(raw_text, bible):
    """执行完整 7 步后处理、拼装最终 Markdown 并通过质量门禁校验。"""
    title, logline = _extract_title_and_logline(raw_text, bible)
    sliced = _slice_from_first_act(raw_text)
    body, scene_count = _normalize_script_body(sliced, bible)

    header_block = _assemble_header_and_cast(title, logline, bible)
    markdown = (
        f"{header_block}\n\n"
        f"{body}\n\n"
        "---\n\n"
        "*— 全剧终 —*"
    )

    cjk_chars = len(re.findall(r"[\u4e00-\u9fff]", body))
    issues = []
    for act in ("## 第一幕", "## 第二幕", "## 第三幕"):
        if act not in body:
            issues.append(f"缺少{act}")
    if scene_count < 4:
        issues.append(f"场次数不足 ({scene_count}<4)")
    if cjk_chars < 1800:
        issues.append(f"正文中文字数不足 ({cjk_chars}<1800)")

    return ScriptResult(
        title=title,
        logline=logline,
        body=body,
        markdown=markdown,
        scene_count=scene_count,
        char_count=cjk_chars,
        passed_gate=(len(issues) == 0),
        issues=issues,
    )


# ---------------------------------------------------------------------------
# 消息构建与单次生成编排
# ---------------------------------------------------------------------------

def build_messages(raw, mag=None, history=None, seed=None):
    """构建单次生成所需的 DeepSeek messages 与对应 StoryBible。"""
    bible = MB.build_story_bible(raw, mag=mag, history=history, seed=seed)
    sys_msg, user_msg = MB.render_movie_prompts(bible)
    messages = [
        {"role": "system", "content": sys_msg},
        {"role": "user", "content": user_msg},
    ]
    return messages, bible


def _load_mag_cache(base_dir, year):
    """若调用方未传入 magazine_data，按年尝试加载 data/magazine_data_<年>.json。"""
    p = os.path.join(base_dir, "data", f"magazine_data_{year}.json")
    if not os.path.isfile(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _check_cast_mentions(bible, body):
    """软校验: 核对登场人物是否均在正文出现，缺失仅记日志。"""
    missing = []
    for c in bible.cast:
        nm = c.name or ""
        short = nm.split("·")[0] if "·" in nm else nm
        if nm and (nm not in body) and (short not in body):
            missing.append(nm)
    if missing:
        journal.log(f"[movie] 人名校验(软): 以下角色未在正文出现: {missing}")


def generate_movie(data, cfg, force=True, mag_data=None):
    """生成单年电影剧本 / 时代新剧并刷新阅读页；返回落盘路径或 None。"""
    year = (data or {}).get("year")
    if not year:
        journal.log("[movie] 缺少年份字段，已跳过电影剧本生成")
        return None
    if not cfg.get("movie_script_enabled", True):
        journal.log(f"[{year}年] 电影剧本已按配置禁用 (movie_script_enabled=false)，跳过生成")
        return None

    folder = data.get("output_dir") or journal.SESSION.get("folder") or ""
    if not folder:
        journal.log(f"[{year}年] 缺少会话目录名，无法确定电影剧本落盘路径")
        return None
    base_dir = os.path.join(cfg["journal_dir"], folder)
    data_dir = os.path.join(base_dir, "data")
    movie_dir = os.path.join(base_dir, "电影剧本")
    os.makedirs(movie_dir, exist_ok=True)
    path = os.path.join(movie_dir, f"电影剧本_{year}.md")

    if os.path.exists(path) and not force:
        journal.log(f"[{year}年] 电影剧本已存在，跳过 (加 --force 重新生成): {path}")
        return path

    key = (cfg.get("deepseek_api_key") or "").strip()
    if not key or "sk-" not in key or "这里" in key or "填写" in key:
        journal.log(f"[{year}年] 未配置 DeepSeek API Key，已跳过电影剧本生成。")
        return None

    mag = mag_data if mag_data is not None else (data.get("magazine") or _load_mag_cache(base_dir, year))
    history = MB.load_movie_history(data_dir)
    messages, bible = build_messages(data, mag=mag, history=history)

    sec_cfg = dict(cfg)
    sec_cfg["max_tokens"] = min(max(int(cfg.get("max_tokens") or 8000), 8000), 8000)

    try:
        result = None
        for attempt in range(2):
            raw_out = journal.call_deepseek(messages, sec_cfg).strip()
            result = parse_and_assemble_script(raw_out, bible)
            if result.passed_gate:
                break
            journal.log(
                f"[{year}年] 电影剧本第 {attempt + 1} 次生成未通过完整性门禁 "
                f"({', '.join(result.issues)})"
                + ("，准备重试一次" if attempt == 0 else "，按当前成品落盘")
            )

        _check_cast_mentions(bible, result.body)
        header = (
            f"<!-- 数据来源: 维多利亚3 报纸Mod 电影剧本 | 媒介: {bible.medium} "
            f"| 冲突轴: {bible.conflict_axis} | 报告日期: {data.get('date', '未知')} "
            f"| 生成时间: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M')} -->\n\n"
        )
        with open(path, "w", encoding="utf-8") as f:
            f.write(header + result.markdown.rstrip() + "\n")

        MB.save_movie_history(data_dir, MB.history_entry_from_bible(bible, result.title))
        journal.log(
            f"[{year}年] {bible.medium_label}《{result.title}》已生成 "
            f"({result.scene_count} 场 / {result.char_count} 字): {path}"
        )
        try:
            import htmlview
            page = htmlview.rebuild_session(cfg["journal_dir"], folder)
            if page:
                journal.log(f"[{year}年] 阅读页已更新: {page}")
        except Exception as e:
            journal.log(f"[{year}年] 更新阅读页失败: {e}")
        return path
    except Exception as e:
        journal.log(f"[{year}年] 电影剧本生成失败: {e}")
        return None


# ---------------------------------------------------------------------------
# 命令行入口：单年离线预览故事圣经或直接单年生成
# ---------------------------------------------------------------------------

def main(argv=None):
    parser = argparse.ArgumentParser(description="维多利亚3 单年电影剧本 / 时代新剧生成器")
    parser.add_argument("year", type=int, help="要生成的存档年份（如 1935）")
    parser.add_argument("--folder", required=True, help="会话目录名（如 美利坚合众国）")
    parser.add_argument("--dry-run", action="store_true", help="仅构建并打印故事圣经与提示词，不调用 LLM")
    args = parser.parse_args(argv)

    cfg = journal.load_config()
    base_dir = os.path.join(cfg["journal_dir"], args.folder)
    raw_path = os.path.join(base_dir, "data", f"raw_{args.year}.json")
    if not os.path.isfile(raw_path):
        print(f"未找到当年数据文件: {raw_path}")
        return 1
    with open(raw_path, encoding="utf-8") as f:
        raw = json.load(f)
    raw["output_dir"] = args.folder
    mag = _load_mag_cache(base_dir, args.year)
    if args.dry_run:
        history = MB.load_movie_history(os.path.join(base_dir, "data"))
        msgs, bible = build_messages(raw, mag=mag, history=history)
        print(f"=== StoryBible ({bible.year} · {bible.medium_label} · {bible.conflict_name}) ===")
        print("\n--- SYSTEM ---\n" + msgs[0]["content"])
        print("\n--- USER ---\n" + msgs[1]["content"])
        return 0
    cfg_run = dict(cfg)
    cfg_run["movie_script_enabled"] = True
    out = generate_movie(raw, cfg_run, force=True, mag_data=mag)
    return 0 if out else 1


if __name__ == "__main__":
    sys.exit(main())
