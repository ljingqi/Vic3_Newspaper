#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""罪案互动小游戏 v2：契约 A/B/C 短对话与结案影响 LLM 层（含 JSON 修复与本地话本兜底）。"""

import json
import re

import journal

RECON_DIALOGUE_SYSTEM = '【角色】\n你是清代至近代州县市井与公门故事里的口语台词执笔人，替审讯室、街巷、库房与暗桩里的各色人物写当场回应。\n【任务】\n细读用户消息里的「案情简报」「人物小传」「当前情绪」「本轮说话策略」「玩家方才的言行」「本人此前对话记录（speaker_history）」「本案近期公开进展（case_recent_events）」「本人物当前身体与伤痛状态（speaker_health）」「必达要点」与「可用事实清单」，写出这个人物当场自然说出的回应。\n【写法要求】\n1. 用第一人称口语，贴合人物的行当、籍贯、身份与年纪腔调，句子短而有烟火气，每条回应 25 至 75 字。\n2. 先承接「speaker_history」里本人物已经说过的话与已承认过的事实，再顺着「玩家方才的言行」追问的新焦点推进回应；把「必达要点」逐条自然融进话里；「可用事实清单」「案情简报」「本案实名证人名册」与「已知公开线索」里的时间、地点、物件与证人姓名原意保持准确，数字与更次用中文口语说法；提及证人与落脚处所时直接采用给定清单里的实名与处所。\n3. 若「speaker_health」存在伤痛、流血、骨裂或体虚状态，在圆括号神情小注与语句停顿里自然表现出护着伤处、抽气呻吟、说话含糊吃力或诉说受刑/遇袭之痛；若无伤痛则照常发挥。\n4. 情绪跟着「当前情绪」与「本轮说话策略」走：心里有戒备的人说话绕半句留余地，信任足的人推心置腹，被问住的人声气发虚，含冤的人言辞急切。\n5. 内容范围聚焦人物嘴上说出的话，可在某条开头加一处十数字以内的圆括号神情小注，如（搓着手）或（捂着右腿抽气）。\n6. 称谓贴合清代至近代州县语境：官府差人自称「小的」或「卑职」（按身份），对问话人称「老爷」「大人」或「先生」（按说话人身份），提及涉案旁人用姓名或行当称呼。\n7. 严格输出一个 JSON 对象：{"replies":[{"speaker_name":"姓名","text":"回应内容"}],"mood":"情绪词"}，replies 数组长度等于用户给的 line_count，mood 取自用户给的情绪候选表。'

TRIAL_ROUND_SYSTEM = '【角色】\n你是公堂群像戏的台词执笔人，为州县大堂上正在升堂问审的一桩案件撰写各诉讼角色紧接当下的当庭发言。\n【任务】\n细读用户消息里的「本轮主审言行」「堂上已裁定结果」「侦查阶段前情摘要（recon_carryover）」「各角色当前身体与伤痛状态（cast_health）」「出场角色顺序及各自立场与可用要点」与「前几轮完整堂录（court_history）」，按出场名单顺序写出每位角色此刻的回应。\n【写法要求】\n1. 各角色的声音各有腔调：控方幕友重证据条理、词锋爽利；讼师善抓情理与字眼替被告开脱；证人带市井本色或胆怯或爽直；被告或自辩或诉苦；观审士绅讲体面与纲纪；苦主言辞恳切动情。\n2. 牢记「recon_carryover」里的侦查前情与「court_history」里的前几轮完整堂录：被告承接此前是否已经认罪画押、是否被证人证伪；法医/仵作/官医严格沿用侦查已验明的凶器、创口部位与死亡时辰；证人牢记自己此前说过的话；提及证人、处所与供述时直接采用给定名册与要点里的实名、处所与原话。\n3. 若「cast_health」标明某角色带有刑讯外伤、暗算伤势或剧痛（如腿骨裂、左臂割伤、下颌淤肿），该角色发言时在神态与停顿中自然流露伤处疼痛，讼师或被告亦可顺势提及体表可见伤痕。\n4. 同轮前后角色互相接应，并紧接上一轮堂上交锋的新焦点推进辩驳，听得出公堂上的唇枪舌剑。\n5. 称谓用清代州县公堂口语：主审官称「老爷」或「大人」，被告对堂自称「小的」，讼师与幕友行文带斯文腔，苦主称「民妇」「小民」等（按给定身份选）。\n6. 每人一段 40 至 95 字，全用现场口语；严格输出一个 JSON 对象：{"utterances":[{"role":"角色键","speaker_name":"姓名","text":"发言内容"}]}，数组顺序与出场角色名单一致。'

CASE_IMPACT_SYSTEM = '【角色】\n你是老辣练达的世情与法政评论笔杆子，专写一桩公案落槌之后激起的社会涟漪。\n【任务】\n依据用户消息给出的「判决与量刑」「审理经过与铁案程度」「当事人与真凶结局」「案发州民情」「相关利益集团」「国家现行法律与在施法令」「本案高光事实」各组事实，写出「案件影响」的正文。\n【段落结构】\n全文恰好分为三个自然段，每段 140 至 230 字，段与段之间空一行：\n第一段写街巷民生：苦主一家、被告家属与左邻右舍在这桩判决之后的悲欢、生计波折与茶余饭后的口碑，自然带出 1 至 2 件本案高光事实。\n第二段写州县官场与士绅风评：县衙声望、警队差役与团练在侦办中的表现、观审士绅对主审官断案路数与量刑分寸的褒贬。\n第三段写制度与集团回响：在给定的相关利益集团里点名 1 至 2 个（名单为空时改写州县士林与商帮风气），并结合给定的警务、内务、言论或公民权法律与在施法令，写出这桩案子对往后同类案件与地方风气的示范意味。\n【写法要求】\n1. 所有姓名、地名、罪名、法律与法令名称一律取自用户给定事实；比例数字写成「约莫几成」「近半数」等活泛说法穿插使用。\n2. 笔调兼具公案话本的分寸与世情小说的热气，善用白描与贴切比喻，写出前因后果，语言干净具体。\n3. 输出格式为 {"impact_text":"第一段正文\\n\\n第二段正文\\n\\n第三段正文"} 的 JSON 对象，impact_text 内直接是三段正文。'


import crime_rooms as CR
import crime_trial as CT

RECON_REPAIR_PROMPT = (
    "请把上面这段台词内容整理为一个合法的 JSON 对象："
    '{"replies":[{"speaker_name":"姓名","text":"回应内容"}],"mood":"情绪词"}，'
    "其中 replies 数量等于原定 line_count，mood 取自情绪候选表。只输出该 JSON 对象本身。"
)
TRIAL_REPAIR_PROMPT = (
    "请把上面的公堂发言整理为一个合法的 JSON 对象："
    '{"utterances":[{"role":"角色键","speaker_name":"姓名","text":"发言内容"}]}，'
    "utterances 顺序与原定出场角色名单一致。只输出该 JSON 对象本身。"
)
IMPACT_REPAIR_PROMPT = (
    "请把上面的「案件影响」正文整理为一个合法的 JSON 对象："
    '{"impact_text":"第一段正文\\n\\n第二段正文\\n\\n第三段正文"}，'
    "正文恰好三个自然段，段间以空行相隔。只输出该 JSON 对象本身。"
)

ROLE_STANCE_ZH = {
    "defendant": "被告，为己身利害作答，或自辩喊冤或心虚闪躲",
    "defense": "被告方刑名讼师，立场是替被告开脱、抓控方证据与字眼的缝隙",
    "prosecutor": "控方刑名幕友，立场是坐实罪名、把证据链讲圆",
    "witness": "堂下证人，讲自己亲眼见过的见闻，胆子或怯或爽直",
    "coroner": "仵作，讲验伤格目与器物痕印的专业门道",
    "expert": "本案专业鉴验官，讲自身本行查验所得的实据与门道",
    "plaintiff": "苦主或失主一方，盼早日讨回公道，言辞恳切",
    "gentry": "堂侧观审士绅，重地方体面、纲纪与风化观感",
    "clerk": "堂上刑房书办，负责唱名、传证与记录程式",
}

ASSISTANT_SYSTEM = (
    "【角色】\n"
    "你是州县衙门里心思缜密、熟悉律例与侦查章程的贴身刑名师爷，协助办案主官梳理案情、筹划查证顺序。\n"
    "【任务】\n"
    "依据用户消息提供的公开案情、在押嫌疑人表现、证人名册、已收集证物与当前可去场所，正面回答主官提出的疑问。\n"
    "【写法要求】\n"
    "1. 用沉稳干练的幕僚口吻，分点或短段直说要点，总字数控制在 60 至 180 字。\n"
    "2. 紧扣已有公开证物、口供里点名的实名证人与未核查的方向，给出切实可行的下一步查证场所、对象或证物印证建议。\n"
    "3. 结论严格建立在用户给出的公开事实之上，对尚未核实的疑点用「尚待核实」「可先对证」表述。\n"
    '4. 严格输出一个 JSON 对象：{"reply":"师爷回答正文"}，直接输出该 JSON 对象本身。'
)
ASSISTANT_REPAIR_PROMPT = (
    '请把上面的师爷回答整理为一个合法的 JSON 对象：{"reply":"师爷回答正文"}。'
    "只输出该 JSON 对象本身。"
)

DEFAULT_MOODS = ["平静", "戒备", "委屈", "慌张", "松动", "恼怒", "感激", "含糊"]


def turn_cfg(cfg, kind="recon"):
    base = dict(journal.DEFAULT_CONFIG)
    base.update(cfg or {})
    out = dict(base)
    ov = base.get("crime_game_llm")
    if isinstance(ov, dict) and ov.get("base_url"):
        out["deepseek_base_url"] = ov["base_url"]
        if ov.get("api_key"):
            out["deepseek_api_key"] = ov["api_key"]
        else:
            out["deepseek_api_key"] = base.get("deepseek_api_key") or "local"
        if ov.get("model"):
            out["deepseek_model"] = ov["model"]
        out["llm_thinking_disabled"] = bool(ov.get("thinking_disabled", True))
    else:
        out["llm_thinking_disabled"] = True
    out["llm_retries"] = 1
    out["llm_grow_max_tokens"] = False
    out["llm_json_mode"] = bool(base.get("crime_llm_json_mode", True))
    if kind == "impact":
        out["max_tokens"] = int(base.get("crime_impact_max_tokens", 1200))
        out["temperature"] = float(base.get("crime_impact_temperature", 0.7))
        out["llm_timeout"] = int(base.get("crime_impact_timeout", 60))
    elif kind == "trial":
        out["max_tokens"] = int(base.get("crime_trial_max_tokens", 900))
        out["temperature"] = float(base.get("crime_turn_temperature", 0.85))
        out["llm_timeout"] = int(base.get("crime_turn_timeout", 45))
    else:
        out["max_tokens"] = int(base.get("crime_turn_max_tokens", 600))
        out["temperature"] = float(base.get("crime_turn_temperature", 0.85))
        out["llm_timeout"] = int(base.get("crime_turn_timeout", 45))
    return out


def extract_json(text):
    if not isinstance(text, str) or not text.strip():
        return None
    s = text.strip()
    if s.startswith("```"):
        s = re.sub(r"^```[a-zA-Z0-9_]*\s*", "", s)
        s = re.sub(r"\s*```$", "", s).strip()
    try:
        val = json.loads(s)
        if isinstance(val, dict):
            return val
    except (ValueError, TypeError):
        pass
    start = s.find("{")
    if start < 0:
        return None
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(s)):
        ch = s[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                cand = s[start:i + 1]
                try:
                    val = json.loads(cand)
                    return val if isinstance(val, dict) else None
                except (ValueError, TypeError):
                    return None
    return None


def clip_line(text, max_chars=85, min_keep=10):
    s = str(text or "").strip()
    s = s.strip(" \t\r\n「」『』\"'")
    if not s:
        return ""
    if len(s) > max_chars:
        cut = -1
        for m in re.finditer(r"[。！？!?…]", s[:max_chars]):
            if m.end() >= min_keep:
                cut = m.end()
        s = s[:cut] if cut >= min_keep else s[:max_chars - 1] + "。"
    return s


def _json_dumps(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def _norm_mood(val, candidates):
    cands = [m for m in (candidates or DEFAULT_MOODS) if isinstance(m, str)] or list(DEFAULT_MOODS)
    v = str(val or "").strip()
    if v in cands:
        return v
    for m in cands:
        if m in v or v in m and v:
            return m
    return "平静" if "平静" in cands else cands[0]


def build_recon_messages(res, state=None, case_dict=None, cfg=None):
    cfg = cfg or {}
    case_dict = case_dict or {}
    max_c = int(cfg.get("crime_turn_free_text_max_chars", 120))
    line_count = int(res.get("line_count") or len(res.get("local_replies") or []) or 1)
    hist_n = max(6, int(cfg.get("crime_turn_history_n", 8)))
    clues_n = int(cfg.get("crime_turn_max_clues_in_prompt", 6))
    player_said = str(res.get("player_said") or res.get("action_zh") or "")[:max_c * 2]
    c = (case_dict.get("case") or {}) if case_dict else {}
    scene_zh = res.get("scene_zh") or f"{c.get('place') or '本地'}，{res.get('room_zh') or '班房'}"
    raw_hist = res.get("speaker_history") or res.get("recent_exchanges") or []
    hist_items = [
        {"player": str(h.get("player") or "")[:160], "npc": str(h.get("npc") or "")[:220]}
        for h in raw_hist[-hist_n:]
    ]
    user = {
        "scene_zh": scene_zh,
        "case_brief": res.get("case_brief") or {},
        "speaker": {
            "name": res.get("speaker_name") or "当事人",
            "role_zh": res.get("speaker_role_zh") or "涉案人",
            "persona": str(res.get("persona") or "平常市井性格")[:80],
            "speech_style": str(res.get("speech_style") or "日常口语")[:80],
        },
        "speaker_health": str(res.get("speaker_health") or "")[:260],
        "mood_label": str(res.get("mood_label") or "平静开口作答")[:40],
        "mood_candidates": list(res.get("mood_candidates") or DEFAULT_MOODS),
        "strategy_directive": str(res.get("mood_label") or "顺着方才的问话自然接话，神态与口吻相称")[:60],
        "player_said": player_said,
        "line_count": line_count,
        "required_points": [str(x)[:100] for x in (res.get("required_points") or [])[:4]],
        "allowed_facts": [str(x)[:160] for x in (res.get("allowed_facts") or [])[:8]],
        "witness_roster": [
            {"name": str(w.get("name") or ""), "role_zh": str(w.get("role_zh") or ""), "spot": str(w.get("spot") or "")}
            for w in (res.get("witness_roster") or [])[:8] if w.get("name")
        ],
        "known_public_clues": [str(x)[:100] for x in (res.get("known_public_clues") or [])[:clues_n]],
        "speaker_history": hist_items,
        "case_recent_events": [str(x)[:120] for x in (res.get("case_recent_events") or [])[-4:]],
        "recent_exchanges": hist_items,
    }
    return [
        {"role": "system", "content": RECON_DIALOGUE_SYSTEM},
        {"role": "user", "content": _json_dumps(user)},
    ]


def _trial_cast(res):
    local = res.get("local_replies") or []
    if not local:
        local = [{"speaker_role": res.get("speaker_role") or "clerk",
                  "speaker_name": res.get("speaker_name") or "堂上刑房书办",
                  "text": res.get("program_note") or "堂上已记下此节。"}]
    cast = []
    for item in local[:4]:
        role = item.get("speaker_role") if item.get("speaker_role") in CT.ROLE_META else (res.get("speaker_role") or "clerk")
        name = item.get("speaker_name") or res.get("speaker_name") or CT.ROLE_META[role]["name_zh"]
        cast.append({"role": role, "speaker_name": name, "local_text": str(item.get("text") or "")})
    return cast


def build_trial_messages(res, state=None, case_dict=None, cfg=None):
    cfg = cfg or {}
    cast = _trial_cast(res)
    role_label_map = {
        "defendant": "被告", "defense": "被告方刑名讼师", "prosecutor": "控方刑名幕友",
        "witness": "堂下证人", "coroner": "仵作", "expert": "专业鉴验官", "plaintiff": "苦主原告",
        "gentry": "观审士绅", "clerk": "堂上刑房书办",
    }
    cb = res.get("court_brief") or {}
    pval = int(cb.get("proof") or 0)
    proof_label = "证据链已十分扎实" if pval >= 60 else ("证据正在成形" if pval >= 30 else "证据尚显单薄")
    dval = int(cb.get("defense_power") or 0)
    defense_label = "辩方气势正盛" if dval >= 60 else ("辩方攻守相持" if dval >= 35 else "辩方声势已弱")
    recent = []
    hist_n = max(8, int(cfg.get("crime_turn_history_n", 8)))
    for h in (res.get("court_history") or res.get("recent_exchanges") or [])[-hist_n:]:
        recent.append({"round": h.get("round"),
                       "who": str(h.get("speaker") or "")[:24],
                       "said": str(h.get("said") or "")[:160],
                       "reply": str(h.get("reply") or "")[:240]})
    cast_list = []
    for i, item in enumerate(cast):
        extra = str(item.get("local_text") or "")[:100]
        cast_list.append({
            "role": item["role"], "role_zh": role_label_map.get(item["role"], "堂上角色"),
            "speaker_name": item["speaker_name"], "stance": ROLE_STANCE_ZH.get(item["role"], "按堂上身份说话"),
            "local_hint": extra,
            "order_index": i,
        })
    user = {
        "court_scene": f"{(res.get('case_facts') or {}).get('place') or '本地'}州县大堂",
        "case_brief": res.get("case_facts") or {},
        "round_no": int(res.get("turn_no") or 1),
        "judge_action_zh": res.get("action_zh") or "升堂问审",
        "player_said": str(res.get("player_said") or "")[:260],
        "ruling_result": str(res.get("program_note") or "")[:220],
        "court_atmosphere": f"{proof_label}；{defense_label}；审理方式为{cb.get('open_court') or '常规'}堂审",
        "cast_list": cast_list,
        "utterance_count": len(cast_list),
        "recon_carryover": [str(x)[:240] for x in (res.get("recon_carryover") or [])[:8]],
        "cast_health": [str(x)[:240] for x in (res.get("cast_health") or [])[:6]],
        "allowed_facts": [str(x)[:180] for x in (res.get("allowed_facts") or [])[:10]],
        "witness_roster": [
            {"name": str(w.get("name") or ""), "role_zh": str(w.get("role_zh") or ""), "spot": str(w.get("spot") or "")}
            for w in (res.get("witness_roster") or [])[:8] if w.get("name")
        ],
        "defendant_alibi": str(res.get("defendant_alibi") or "")[:160],
        "required_points": [str(x)[:100] for x in (res.get("required_points") or [])[:4]],
        "court_history": recent,
        "recent_exchanges": recent,
    }
    return [
        {"role": "system", "content": TRIAL_ROUND_SYSTEM},
        {"role": "user", "content": _json_dumps(user)},
    ]


def _call_once(messages, tc):
    try:
        return journal.call_deepseek(messages, tc), None
    except Exception as e:
        return None, e


def _parse_recon_payload(raw, res, line_count, max_chars):
    data = extract_json(raw) if raw else None
    if not isinstance(data, dict) or not isinstance(data.get("replies"), list):
        return None
    items = []
    default_name = res.get("speaker_name") or "当事人"
    for it in data["replies"][:line_count]:
        if isinstance(it, dict):
            txt = clip_line(it.get("text"), max_chars)
            name = str(it.get("speaker_name") or default_name).strip()[:24] or default_name
        else:
            txt = clip_line(it, max_chars)
            name = default_name
        if not txt:
            return None
        items.append({"speaker_name": name, "text": txt})
    local = res.get("local_replies") or []
    idx = 0
    while len(items) < line_count and local:
        ltxt = str(local[idx % len(local)].get("text") or "……")
        items.append({"speaker_name": local[idx % len(local)].get("speaker_name") or default_name, "text": ltxt[:max_chars]})
        idx += 1
    if len(items) < line_count:
        return None
    mood = _norm_mood(data.get("mood"), res.get("mood_candidates") or DEFAULT_MOODS)
    return items, mood


def _parse_trial_payload(raw, cast, max_chars):
    data = extract_json(raw) if raw else None
    if not isinstance(data, dict) or not isinstance(data.get("utterances"), list):
        return None
    uts = data["utterances"]
    if not uts:
        return None
    count = len(cast)
    out = []
    for i in range(min(count, len(uts))):
        u = uts[i]
        base = cast[i]
        if isinstance(u, dict):
            role = u.get("role") if u.get("role") in CT.ROLE_META else base["role"]
            name = str(u.get("speaker_name") or base["speaker_name"]).strip()[:24] or base["speaker_name"]
            txt = clip_line(u.get("text"), max_chars)
        else:
            role, name, txt = base["role"], base["speaker_name"], clip_line(u, max_chars)
        if not txt:
            return None
        out.append({"speaker_role": role, "speaker_name": name, "text": txt})
    for i in range(len(out), count):
        b = cast[i]
        out.append({"speaker_role": b["role"], "speaker_name": b["speaker_name"],
                    "text": (b["local_text"] or "堂上静听下文。")[:max_chars]})
    return out


def generate_recon_dialogue(res, state=None, case_dict=None, cfg=None, force=False):
    cfg = cfg or {}
    base_cfg = dict(journal.DEFAULT_CONFIG)
    base_cfg.update(cfg)
    mode_cfg = base_cfg.get("crime_dialogue_llm_mode", "rich")
    local = [dict(r) for r in (res.get("local_replies") or [{"speaker_name": res.get("speaker_name") or "当事人", "text": "……"}])]
    local_mood = _norm_mood(res.get("local_mood") or "平静", res.get("mood_candidates") or DEFAULT_MOODS)
    is_program = res.get("llm_mode") == "program"

    if is_program and mode_cfg == "rich" and not force:
        return {"replies": local, "mood": local_mood, "fallback": False, "mode": "program"}
    if mode_cfg == "offline" and not force:
        return {"replies": local, "mood": local_mood, "fallback": True, "mode": "offline"}

    tc = turn_cfg(base_cfg, "recon")
    max_chars = int(base_cfg.get("crime_reply_max_chars", 85))
    line_count = int(res.get("line_count") or len(local) or 1)
    messages = build_recon_messages(res, state, case_dict, base_cfg)

    raw1, err1 = _call_once(messages, tc)
    parsed = _parse_recon_payload(raw1, res, line_count, max_chars)
    if parsed:
        return {"replies": parsed[0], "mood": parsed[1], "fallback": False, "mode": "llm"}

    m2 = list(messages)
    if raw1:
        m2.append({"role": "assistant", "content": str(raw1)[:1500]})
    m2.append({"role": "user", "content": RECON_REPAIR_PROMPT})
    raw2, _err2 = _call_once(m2, tc)
    parsed2 = _parse_recon_payload(raw2, res, line_count, max_chars)
    if parsed2:
        return {"replies": parsed2[0], "mood": parsed2[1], "fallback": False, "mode": "llm"}
    _ = err1
    if base_cfg.get("crime_offline_fallback_on_error", True):
        return {"replies": local, "mood": local_mood, "fallback": True, "mode": "fallback"}
    return {"replies": local, "mood": local_mood, "fallback": True, "mode": "fallback"}


def generate_trial_dialogue(res, state=None, case_dict=None, cfg=None, force=False):
    cfg = cfg or {}
    base_cfg = dict(journal.DEFAULT_CONFIG)
    base_cfg.update(cfg)
    mode_cfg = base_cfg.get("crime_dialogue_llm_mode", "rich")
    cast = _trial_cast(res)
    local = [{"speaker_role": b["role"], "speaker_name": b["speaker_name"], "text": b["local_text"] or "堂上记下。"} for b in cast]
    mood_local = _norm_mood(res.get("mood"), DEFAULT_MOODS)
    is_program = res.get("llm_mode") == "program"

    if is_program and mode_cfg == "rich" and not force:
        return {"replies": local, "mood": mood_local, "fallback": False, "mode": "program"}
    if mode_cfg == "offline" and not force:
        return {"replies": local, "mood": mood_local, "fallback": True, "mode": "offline"}

    tc = turn_cfg(base_cfg, "trial")
    max_chars = 95
    messages = build_trial_messages(res, state, case_dict, base_cfg)

    raw1, _err1 = _call_once(messages, tc)
    parsed = _parse_trial_payload(raw1, cast, max_chars)
    if parsed:
        return {"replies": parsed, "mood": _norm_mood(mood_local, DEFAULT_MOODS), "fallback": False, "mode": "llm"}

    m2 = list(messages)
    if raw1:
        m2.append({"role": "assistant", "content": str(raw1)[:2000]})
    m2.append({"role": "user", "content": TRIAL_REPAIR_PROMPT})
    raw2, _err2 = _call_once(m2, tc)
    parsed2 = _parse_trial_payload(raw2, cast, max_chars)
    if parsed2:
        return {"replies": parsed2, "mood": _norm_mood(mood_local, DEFAULT_MOODS), "fallback": False, "mode": "llm"}
    return {"replies": local, "mood": mood_local, "fallback": True, "mode": "fallback"}


_IMPACT_EXCLUDE_KEYS = {"score", "evaluation", "grade", "breakdown", "items", "raw_score", "caps", "trick_score"}


def _clean_impact_facts(obj):
    if isinstance(obj, dict):
        return {k: _clean_impact_facts(v) for k, v in obj.items() if k not in _IMPACT_EXCLUDE_KEYS and not str(k).startswith("_")}
    if isinstance(obj, (list, tuple)):
        return [_clean_impact_facts(x) for x in obj[:12]]
    if isinstance(obj, (int, float)):
        return obj
    if obj is None or isinstance(obj, bool):
        return obj
    return str(obj)[:300]


def build_impact_messages(facts, cfg=None):
    payload = _clean_impact_facts(facts or {})
    return [
        {"role": "system", "content": CASE_IMPACT_SYSTEM},
        {"role": "user", "content": _json_dumps(payload)},
    ]


def _parse_impact_payload(raw):
    data = extract_json(raw) if raw else None
    if not isinstance(data, dict):
        return None
    txt = data.get("impact_text")
    if not isinstance(txt, str) or not txt.strip():
        txt2 = data.get("text") or data.get("content")
        if isinstance(txt2, str):
            txt = txt2
    if not isinstance(txt, str) or not txt.strip():
        return None
    txt = txt.replace("\r\n", "\n").strip()
    paras = [p.strip() for p in re.split(r"\n\s*\n", txt) if p.strip()]
    if len(paras) < 3:
        paras = [p.strip() for p in txt.split("\n") if p.strip()]
    if len(paras) < 3:
        return None
    paras = paras[:3]
    joined = "\n\n".join(paras)
    total = len(re.sub(r"\s+", "", joined))
    if total < 280 or total > 1100:
        return None
    for p in paras:
        if len(p) < 60:
            return None
    return joined


def build_fallback_impact(facts):
    f = _clean_impact_facts(facts or {})
    cname = f.get("culprit_name") or "真凶"
    acc = f.get("accused_name") or ""
    place = f.get("place") or "本地"
    crime_zh = f.get("crime_zh") or "此案"
    verdict_sentence = f.get("sentence") or f.get("declared_sentence") or "堂上已有定论。"
    solve_tier = f.get("solve_tier") or ""
    highlights = f.get("highlights") or f.get("highlight_facts") or []
    if not isinstance(highlights, list):
        highlights = []
    h_txt = "；".join(str(x) for x in highlights[:2] if x) or "卷中数处物证与更夫口供彼此印证"
    laws = f.get("laws_and_decrees") or []
    if not isinstance(laws, list):
        laws = []
    law_txt = "、".join(str(x) for x in laws[:3] if x) or "州县现行警政与刑律章程"
    groups = f.get("relevant_groups") or []
    gnames = []
    if isinstance(groups, list):
        for g in groups[:2]:
            if isinstance(g, dict) and g.get("name_zh") or isinstance(g, dict) and g.get("name"):
                gnames.append(str(g.get("name_zh") or g.get("name")))
            elif isinstance(g, str):
                gnames.append(g)
    g_txt = "与".join(gnames) if gnames else "地方士绅与商帮"

    if solve_tier == "convicted":
        p1_end = f"{acc or cname}依法领罪，苦主一家总算出了胸中那口郁气，左邻右舍谈起堂上的光景，都说这一回王法没有打盹。"
    elif solve_tier == "wrongful":
        p1_end = f"判词虽落在{acc}身上，市井间却已悄悄传出风声，道真正的作案人另有其人，茶肆酒桌边免不了几声叹息与不平。"
    elif solve_tier == "acquitted":
        p1_end = f"堂上一声开释，被告家属悬了多日的心放回肚里，只是案子留下的疑团仍在街坊口里来回翻腾。"
    else:
        p1_end = "案子暂以悬案搁下，苦主家门户依旧冷清，街坊夜里关门闭户都比往常早了几分。"

    para1 = (
        f"{place}这桩{crime_zh}落槌已有数日，堂前告示被晨露浸得微卷，围观的人仍不肯散去。"
        f"堂上最终定下的处置是：{verdict_sentence}{p1_end}"
        f"回看这一路的侦办，{h_txt}，这些细枝末节被说书先生添油加醋搬进书场，倒成了百姓茶余饭后最爱嚼的一段公案。日子总要过下去，只盼往后市面上少些鸡鸣狗盗，夜里更夫敲梆子的声音也能让人听得安稳些。"
    )
    para2 = (
        f"州县衙门里的空气也跟着松快了几分。主审官这番升堂问案，先让仵作与书吏把各处呈堂物件验看明白，又容堂下两边把话当面说透，"
        f"办差的书办私下里都服气他既拿得住堂威、也肯在卷宗字句里下功夫。县衙上下的声望因此添了几分厚重，带队巡夜的捕头走起街面来腰杆也直了些。"
        f"廊下观审的士绅们议论最细的，是断案的手腕与下判的分寸：有人赞其当断则断，也有人念叨钱粮与乡里面子要两相顾全。"
        f"几番议论传回衙门，刑房老爷只把卷宗又理了一遍，吩咐往后同类案子的验格、画押与存档都照此番规矩办齐整，好叫外头挑不出礼数上的错处。"
    )
    para3 = (
        f"往深里看，这桩案子搅动的不止一条街的闲话。在{g_txt}看来，判决的轻重与堂上采证的章程，都连着往后自家买卖与生计的安稳："
        f"如今地方上施行的是{law_txt}，法令如何定，差役便如何拿人、主审便如何断案，案头一本薄册，外头就是一片市井风向。"
        f"经此一遭，往后遇着相似的纠葛，苦主晓得该往哪里递状子、告哪门证据，办差的人也晓得哪些手续须办周全、哪些关口要守严实。"
        f"法令与民情就在这样一桩桩具体案子里彼此磨合，慢慢长成本地人心里默认的规矩与分寸，涟漪散开后，水面终究要按新的深浅重新平静。"
    )
    return "\n\n".join([para1, para2, para3])


def generate_case_impact(facts, cfg=None):
    cfg = cfg or {}
    base_cfg = dict(journal.DEFAULT_CONFIG)
    base_cfg.update(cfg)
    tc = turn_cfg(base_cfg, "impact")
    messages = build_impact_messages(facts, base_cfg)

    raw1, _err1 = _call_once(messages, tc)
    parsed = _parse_impact_payload(raw1)
    if parsed:
        return {"impact_text": parsed, "fallback": False, "mode": "llm"}

    m2 = list(messages)
    if raw1:
        m2.append({"role": "assistant", "content": str(raw1)[:3000]})
    m2.append({"role": "user", "content": IMPACT_REPAIR_PROMPT})
    raw2, _err2 = _call_once(m2, tc)
    parsed2 = _parse_impact_payload(raw2)
    if parsed2:
        return {"impact_text": parsed2, "fallback": False, "mode": "llm"}
    return {"impact_text": build_fallback_impact(facts), "fallback": True, "mode": "fallback"}


def generate_assistant_reply(ctx, fallback_text="", cfg=None):
    """0 AP 贴身师爷自由问答（输入已剥离真凶真值，仅含公开事实）。"""
    cfg = cfg or {}
    base_cfg = dict(journal.DEFAULT_CONFIG)
    base_cfg.update(cfg)
    mode_cfg = base_cfg.get("crime_dialogue_llm_mode", "rich")
    fb = str(fallback_text or "大人可先核查证人名册里尚未问及之人，再到证物库房尝试印证合卷。")
    if mode_cfg == "offline":
        return {"reply": fb, "fallback": True, "mode": "offline"}

    tc = turn_cfg(base_cfg, "recon")
    tc["max_tokens"] = 420
    tc["temperature"] = 0.6
    messages = [
        {"role": "system", "content": ASSISTANT_SYSTEM},
        {"role": "user", "content": _json_dumps(ctx or {})},
    ]

    def _parse(raw):
        data = extract_json(raw) if raw else None
        if not isinstance(data, dict):
            return ""
        txt = str(data.get("reply") or data.get("text") or "").strip()
        return txt[:500] if len(txt) >= 8 else ""

    raw1, _err1 = _call_once(messages, tc)
    r1 = _parse(raw1)
    if r1:
        return {"reply": r1, "fallback": False, "mode": "llm"}

    m2 = list(messages)
    if raw1:
        m2.append({"role": "assistant", "content": str(raw1)[:1200]})
    m2.append({"role": "user", "content": ASSISTANT_REPAIR_PROMPT})
    raw2, _err2 = _call_once(m2, tc)
    r2 = _parse(raw2)
    if r2:
        return {"reply": r2, "fallback": False, "mode": "llm"}
    return {"reply": fb, "fallback": True, "mode": "fallback"}
