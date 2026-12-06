#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""维多利亚3 年度杂志附带的电影剧本生成 (movie.py)
=====================================================
每次杂志生成时, 按固定 7 槽叙事骨架生成一部剧本。骨架参考
Hollywood-Animal-Calculator (https://callon84.github.io/Hollywood-Animal-Calculator/)
的 Genre/Setting/Protagonist/Antagonist/Supporting/Theme&Event/Finale 结构,
类型体系采用其 11 种体裁 + 双体裁配比机制 (V3 化中文名, 见 journal_save.MOVIE_GENRES)。

分工:
- 槽位全部由 journal_save._movie_data 确定性选值 (种子=年份, 同年可复现),
  人物/地点/事件/数字全部来自真实存档;
- 本模块只负责把槽位值扩写成剧本散文: 片名 1 次 + 分幕 3 次调用 (full 模式),
  或 片名 1 次 + 全剧 1 次 (compact 模式);
- 输出独立文件 电影剧本_<年份>.md, 阅读页 (htmlview) 增加「电影剧本」页签。

电影技术判定 (B2 决策): 存档已研发 film 发明或年份达 1895 → 称「电影剧本」,
否则称「新剧」(7 槽骨架与生成流程不变, 仅称谓与格式微调)。
"""

import datetime
import os
import re

import journal
import prompt_engine


# ---------------------------------------------------------------------------
# 提示词规则 (全部正向表述, 零工程腔、零红线词)
# ---------------------------------------------------------------------------

WORLD_FRAME_RULE = (
    "剧本所演为一个自成一体的世界，时间、疆域与社会制度悉依本期世事展开。"
    "文中的单位一律采用公制单位书写。"
)

SCREENPLAY_RULE = (
    "全剧取材本期实际发生的政局、战事、商情或市井风波，所涉国名、人名、地名、公历纪年与各项数目悉依实情落笔。"
    "行文以具体场景、人物动作、精练贴合身份的对白和场面调度推动冲突，让戏剧张力从人物交锋与道具细节中自然生发。"
)


def _currency_rule(data):
    base = data.get("currency") or journal.DEFAULT_CURRENCY
    return f"货币口径：剧中涉及金额统一采用{base}体系，数额依循本期所记。"


# 分幕结构: 每幕只发相关槽位资料 (分板块思路, 让每幕聚焦自己的数据)
# 槽位映射: 序幕与第一幕=人物登场; 第二幕=主题事件推进; 第三幕与尾声=结局收束
ACTS = (
    ("序幕与第一幕",
     "立起人物与情境：以背景、主角、配角、反派展开开场与第一次冲突，交代时代与处境。",
     ("setting", "protagonist", "supporting", "antagonist")),
    ("第二幕",
     "事件展开与冲突升级：以主题/事件为核心推进情节，人物在事件中抉择与行动。",
     ("themes", "protagonist", "antagonist")),
    ("第三幕与尾声",
     "收束与结局：按既定结局推向高潮并稳妥收束，交代人物去向。",
     ("finale", "protagonist")),
)


# ---------------------------------------------------------------------------
# 槽位文本渲染与存量工程词清洗 (prompt-last: 程序端根治「样本」污染)
# ---------------------------------------------------------------------------

def _sanitize_slot_text(text):
    """清洗旧缓存 raw JSON 可能固化的「档案/样本/详见杂志」等工程词。"""
    s = str(text or "").strip()
    if not s:
        return ""
    s = re.sub(
        r"档案有(\d+)个正在改信/同化的人群样本",
        r"境内多处社区正经历改信与文化同化的冲击（涉及\1支群体）",
        s,
    )
    s = re.sub(
        r"档案记录一宗(.+?)案（详见杂志罪案报道）",
        r"地方突发一宗\1案，震动街巷",
        s,
    )
    s = s.replace("（详见杂志罪案报道）", "")
    s = s.replace("人群样本", "当地民众").replace("人物样本", "当地人物")
    s = re.sub(r"档案记录|档案有", "近期", s)
    return s.strip()


def _genre_text(movie):
    gs = movie.get("genre") or []
    if not gs:
        return "正剧"
    return " + ".join(
        f"{g.get('zh') or g.get('id')}（{g.get('percent')}%）" for g in gs)


def _char_fact(card, data=None):
    """角色卡 → 一行事实 (数值一律转自然语言: 生活水平/识字率用档名,
    月收支按币种主辅币格式化, 与杂志样本同口径)。"""
    if not card or not isinstance(card, dict):
        return "（待定）"
    name = card.get("name")
    role = card.get("role") or "当地人士"
    bits = []
    if card.get("culture"):
        bits.append(f"{card['culture']}人")
    if card.get("religion"):
        bits.append(card["religion"])
    if card.get("state"):
        bits.append(f"居于{card['state']}")
    if card.get("place"):
        bits.append(card["place"])
    if isinstance(card.get("sol"), (int, float)):
        band = journal.sol_band(card["sol"])
        bits.append(f"生活水平{band}" if band else f"生活水平{card['sol']}")
    if isinstance(card.get("literacy"), (int, float)):
        band = journal.literacy_band(card["literacy"])
        bits.append(f"识字率{band}")
    if card.get("family"):
        bits.append(f"家庭：{card['family']}")
    if (isinstance(card.get("income"), (int, float))
            and isinstance(card.get("expense"), (int, float))):
        unit = (data or {}).get("currency") or journal.DEFAULT_CURRENCY
        rate = journal._fx_rate(data, unit) if data else None
        bits.append("月收入约" + journal.format_money(
            journal._monthly(card["income"]), unit, rate)
            + "、月支出约" + journal.format_money(
                journal._monthly(card["expense"]), unit, rate))
    body = "，".join(bits)
    if name:
        return f"{name}（{role}）" + (f"，{body}" if body else "")
    return f"（{role}）" + (f"，{body}" if body else "")


def _setting_text(st):
    st = st or {}
    base = f"{st.get('capital') or '都城'}" + (
        f"，{st['state']}" if st.get("state") else "")
    if st.get("era"):
        base += f"；{_sanitize_slot_text(st['era'])}"
    return base


def _slots_block(movie, keys=None, data=None):
    """按槽位渲染戏剧设定块; keys 为 None 时渲染全部槽位。"""
    lines = []
    all_keys = ("setting", "protagonist", "antagonist", "supporting",
                "themes", "finale", "genre", "term")
    keys = all_keys if keys is None else keys
    if "term" in keys:
        lines.append("【剧种】" + str(movie.get("term") or "新剧"))
    if "genre" in keys:
        lines.append("【体裁】" + _genre_text(movie))
    if "setting" in keys:
        lines.append("【背景】" + _setting_text(movie.get("setting")))
    if "protagonist" in keys:
        lines.append("【主角】" + _char_fact(movie.get("protagonist"), data))
    if "antagonist" in keys:
        lines.append("【反派】" + _char_fact(movie.get("antagonist"), data))
    if "supporting" in keys:
        sup = movie.get("supporting") or []
        if sup:
            lines.append("【配角】" + "；".join(_char_fact(c, data) for c in sup))
    if "themes" in keys:
        th = movie.get("themes") or []
        clean_th = [_sanitize_slot_text(t.get("facts")) for t in th if t.get("facts")]
        if clean_th:
            lines.append("【时代事件】" + "；".join(clean_th))
    if "finale" in keys:
        fn = movie.get("finale") or {}
        lines.append("【结局】" + f"{fn.get('zh') or '未尽之约'}（{fn.get('desc') or ''}）")
    return "\n".join(lines)


def _cast_names(movie):
    """登场人物名单块。"""
    lines = ["【登场人物】"]
    p = movie.get("protagonist") or {}
    a = movie.get("antagonist") or {}
    for label, c in (("主角", p), ("反派", a)):
        if c.get("name"):
            lines.append(f"- {label}：{c['name']}")
        else:
            lines.append(f"- {label}：{c.get('role') or '当地人士'}（以身份自然代称）")
    for i, c in enumerate((movie.get("supporting") or [])[:3], 1):
        if c.get("name"):
            lines.append(f"- 配角{i}：{c['name']}")
        else:
            lines.append(f"- 配角{i}：{c.get('role') or '当地人士'}（以身份自然代称）")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 消息构建 (接入 prompt_engine 11 体裁戏剧笔调 + 弹性篇幅)
# ---------------------------------------------------------------------------

def _screenplay_system_msg(data):
    """分幕与全剧共用同一 system，最大化前缀缓存命中。"""
    return (
        "你是活跃于当世舞台与银幕的剧作家，擅长从年度世事与市井风云中提炼戏剧冲突，"
        "为戏院与影棚写出可排可演的近代新剧与电影剧本。\n\n"
        + SCREENPLAY_RULE + "\n" + WORLD_FRAME_RULE + "\n" + _currency_rule(data)
    )


def build_title_messages(movie, data):
    slots = _slots_block(movie, data=data)
    sig = prompt_engine.extract_movie_signals(movie, slots_text=slots)
    tone = prompt_engine.compose_movie_full_brief(sig)["tone_guide"]
    sys_msg = (
        "你是本刊特约剧作家。\n\n"
        + SCREENPLAY_RULE + "\n" + WORLD_FRAME_RULE
        + "\n为本期剧作拟定一个凝练贴切、富有戏剧感的正式剧名（2 至 12 字），直接写出剧名一行。"
    )
    user_msg = f"{slots}\n\n【体裁气质】\n{tone}"
    return [{"role": "system", "content": sys_msg},
            {"role": "user", "content": user_msg}]


def build_act_messages(act_name, act_req, slot_keys, movie, data, title,
                       prev=None, act_idx=None):
    slots = _slots_block(movie, slot_keys, data=data)
    if act_idx is None:
        act_idx = next((i for i, a in enumerate(ACTS) if a[0] == act_name), 0)
    sig = prompt_engine.extract_movie_signals(movie, act_idx=act_idx, slots_text=slots)
    brief = prompt_engine.compose_movie_act_brief(act_name, sig)
    sys_msg = _screenplay_system_msg(data)
    prev_block = f"【前幕脉络】\n{prev}\n\n" if prev else ""
    user_msg = (
        f"【剧名】《{title}》·「{act_name}」\n\n"
        f"{prev_block}"
        f"【本幕设定】\n{slots}\n\n"
        f"{_cast_names(movie)}\n\n"
        "【编剧说明】\n"
        f"笔调：{brief['tone_guide']}\n"
        f"写法：{brief['dynamic_brief']}\n"
        f"篇幅：{brief['length_guide']}\n"
        f"直切「{act_name}」正文落笔，以空行自然分段。"
    )
    return [{"role": "system", "content": sys_msg},
            {"role": "user", "content": user_msg}]


def build_full_messages(movie, data, title):
    """compact 模式: 一次生成全剧。"""
    slots = _slots_block(movie, data=data)
    sig = prompt_engine.extract_movie_signals(movie, slots_text=slots)
    brief = prompt_engine.compose_movie_full_brief(sig)
    sys_msg = _screenplay_system_msg(data)
    user_msg = (
        f"【剧名】《{title}》（全剧）\n\n"
        f"【全剧设定】\n{slots}\n\n"
        f"{_cast_names(movie)}\n\n"
        "【编剧说明】\n"
        f"笔调：{brief['tone_guide']}\n"
        f"写法：{brief['dynamic_brief']}\n"
        f"篇幅：{brief['length_guide']}\n"
        "直切正文展开，各幕以二级标题分隔、段间空行。"
    )
    return [{"role": "system", "content": sys_msg},
            {"role": "user", "content": user_msg}]


# ---------------------------------------------------------------------------
# 生成
# ---------------------------------------------------------------------------

def _normalize_act(text, act_name=None):
    """清洗模型输出: 剥离开头重复的幕标题/加粗标题/空行，单换行统一为空行段落。"""
    lines = [ln.rstrip() for ln in (text or "").split("\n")]
    bold_re = re.compile(r"^\*\*(.+?)\*\*[:：]?\s*$")
    while lines:
        s = lines[0].strip()
        if not s:
            lines.pop(0)
            continue
        if re.match(r"^#{1,4}\s*", s):
            lines.pop(0)
            continue
        m = bold_re.match(s)
        if m and (not act_name or act_name in m.group(1) or "幕" in m.group(1) or "尾声" in m.group(1)):
            lines.pop(0)
            continue
        if act_name and s.strip("《》「」【】 ：:") == act_name:
            lines.pop(0)
            continue
        break
    # 剔除正文中偶发重复输出与本幕同名的二级标题行
    if act_name:
        lines = [
            ln for ln in lines
            if not re.match(rf"^#{{1,4}}\s*{re.escape(act_name)}\s*$", ln.strip())
        ]
    body = "\n".join(lines).strip()
    body = re.sub(r"(?<!\n)\n(?!\n)", "\n\n", body)
    return body


def _generate_title(movie, data, cfg):
    try:
        msg = build_title_messages(movie, data)
        text = journal.call_deepseek(msg, cfg).strip()
        lines = [ln.strip() for ln in text.split("\n") if ln.strip()]
        if not lines:
            return "未名之作"
        cand = re.sub(r"^[#\s]*", "", lines[0])
        cand = re.sub(r"^(?:片名[：:]|标题[：:]|剧名[：:])?\s*", "", cand).strip("《》 \t")
        if 2 <= len(cand) <= 12:
            return cand
    except Exception as e:
        journal.log(f"片名预生成失败: {e}")
    return "未名之作"


def _generate_full(movie, data, cfg, title):
    sec_cfg = dict(cfg)
    sec_cfg["max_tokens"] = min(cfg.get("max_tokens", 8000), 4000)
    acts = {}
    prev = None
    for idx, (act_name, act_req, slot_keys) in enumerate(ACTS):
        msg = build_act_messages(act_name, act_req, slot_keys, movie, data,
                                 title, prev=prev, act_idx=idx)
        text = journal.call_deepseek(msg, sec_cfg).strip()
        body = _normalize_act(text, act_name=act_name)
        acts[act_name] = body
        prev = body[-300:]
    return acts


def _generate_compact(movie, data, cfg, title):
    sec_cfg = dict(cfg)
    sec_cfg["max_tokens"] = min(cfg.get("max_tokens", 8000), 6000)
    msg = build_full_messages(movie, data, title)
    text = journal.call_deepseek(msg, sec_cfg).strip()
    return {"序幕与第一幕／第二幕／第三幕与尾声": _normalize_act(text)}


def _char_line(prefix, card):
    """登场人物表一行。"""
    if not card or not isinstance(card, dict):
        return f"- {prefix}（待定人物）"
    name = card.get("name")
    role = card.get("role") or "未知身份"
    bits = []
    if card.get("culture"):
        bits.append(f"{card['culture']}族")
    if card.get("religion"):
        bits.append(card["religion"])
    if card.get("state"):
        bits.append(f"居于{card['state']}")
    if isinstance(card.get("sol"), (int, float)):
        band = journal.sol_band(card["sol"])
        bits.append(f"生活水平{band}" if band else f"生活水平{card['sol']}")
    if card.get("desc"):
        return f"- {prefix} {name or role}：{card['desc']}"
    head = f"{prefix} {name}" if name else f"{prefix}（{role}）"
    return "- " + head + ("，" + "，".join(bits) if bits else "")


def _assemble(movie, data, title, acts):
    st = movie.get("setting") or {}
    parts = [f"# 《{title}》",
             (f"国名：{data.get('player', '未知')}｜都城：{st.get('capital') or data.get('capital', '未知')}"
              f"｜年份：{data.get('year', '?')}"),
             (f"剧种：{movie.get('term') or '新剧'}｜体裁：{_genre_text(movie)}"
              f"｜结局：{(movie.get('finale') or {}).get('zh') or '未知'}"),
             "## 登场人物",
             _char_line("主角", movie.get("protagonist")),
             _char_line("反派", movie.get("antagonist"))]
    for i, c in enumerate((movie.get("supporting") or [])[:3], 1):
        parts.append(_char_line(f"配角{i}", c))
    if st.get("flavor"):
        parts.append("## 场景")
        parts.extend(list(st["flavor"]))
    for act_name, body in acts.items():
        parts.append(f"## {act_name}")
        parts.append(body)
    parts.append("—— 剧终 ——")
    return "\n\n".join(parts)


def _check_names(movie, acts):
    """人名校验 (软): 给定姓名 (全名或其「名」部分) 应在正文出现; 缺失仅记日志。"""
    given = {}
    for c in ([movie.get("protagonist"), movie.get("antagonist")]
              + list((movie.get("supporting") or [])[:3])):
        if c and isinstance(c, dict) and c.get("name"):
            name = c["name"]
            given[name] = name.split("·")[-1] if "·" in name else name
    if not given:
        return
    text = "\n".join(str(v) for v in (acts or {}).values())
    missing = [n for n, given_part in given.items()
               if n not in text and given_part not in text]
    if missing:
        journal.log(f"[movie] 人名校验(软): 以下给定姓名未在正文出现: {missing}")


def generate_movie(data, cfg, force=True):
    year = data.get("year")
    if not cfg.get("movie_script_enabled", True):
        journal.log(f"[{year}年] 电影剧本已按配置禁用 (movie_script_enabled=false)，跳过生成")
        return
    m = data.get("magazine") or {}
    movie = m.get("movie") or data.get("movie") or {}
    if not movie or movie.get("error"):
        journal.log(f"[{year}年] 电影剧本数据缺失, 已跳过")
        return
    folder = data.get("output_dir") or journal.SESSION.get("folder") or ""
    base_dir = os.path.join(cfg["journal_dir"], folder)
    movie_dir = os.path.join(base_dir, "电影剧本")
    try:
        os.makedirs(movie_dir, exist_ok=True)
    except Exception:
        pass
    path = os.path.join(movie_dir, f"电影剧本_{year}.md")
    if os.path.exists(path) and not force:
        journal.log(f"[{year}年] 电影剧本已存在, 跳过 (加 --force 重新生成): {path}")
        return
    key = (cfg.get("deepseek_api_key") or "").strip()
    if not key or "sk-" not in key or "这里" in key or "填写" in key:
        journal.log(f"[{year}年] 未配置 DeepSeek API Key, 已跳过电影剧本生成。")
        return
    try:
        title_cfg = dict(cfg)
        title_cfg["max_tokens"] = min(cfg.get("max_tokens", 8000), 400)
        title = _generate_title(movie, data, title_cfg)
        movie["title"] = title
        if cfg.get("movie_script_mode", "full") == "compact":
            acts = _generate_compact(movie, data, cfg, title)
        else:
            acts = _generate_full(movie, data, cfg, title)
        movie["acts"] = acts
        _check_names(movie, acts)
        text = _assemble(movie, data, title, acts)
        header = (f"<!-- 数据来源: 维多利亚3 报纸Mod 电影剧本 | 报告日期: {data.get('date', '未知')} | "
                  f"生成时间: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M')} -->\n\n")
        with open(path, "w", encoding="utf-8") as f:
            f.write(header + text.rstrip() + "\n")
        journal.log(f"[{year}年] 电影剧本已生成: {path}")
        try:
            import htmlview
            page = htmlview.rebuild_session(cfg["journal_dir"], folder)
            if page:
                journal.log(f"[{year}年] 阅读页已更新: {page}")
        except Exception as e:
            journal.log(f"[{year}年] 更新阅读页失败: {e}")
    except Exception as e:
        journal.log(f"[{year}年] 电影剧本生成失败: {e}")
