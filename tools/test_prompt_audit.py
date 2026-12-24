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
        r"样本州|人群样本|人物样本|工人样本|受访样本|兵源样本|（主角）|（对照）|"
        r"依现行言论法口径|突出本年新订条约|仅列主要参加者|互相敌对的国家|"
        r"按国际位次排序|详见政界动态|可据人口与文化构成|国内政潮："),
    "E 现实特定报社品牌绑定": re.compile(
        r"新华报|新华电讯|新华时评|泰晤士报|泰晤士纪事"),
    "F 游戏数值/元注释词": re.compile(
        r"扣分|加分|加成|减成|debuff|buff|投入档位|掉分|得分|宗教分(?![布裂化支])|文化分(?![布裂化支])"),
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
    check(len(journal.SECTION_DEFS) == 14,
          f"SECTION_DEFS 条数 {len(journal.SECTION_DEFS)} != 14")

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
                 "CRIME_TERM_RULE", "CRIME_PLAYER_RULE", "STATE_FLAVOR_RULE"):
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

    print("[6] movie_bible.py / movie.py 新版单次剧本提示词与后处理审计")
    import movie
    import movie_bible as MB
    scan("movie_bible.SYSTEM_PROMPT", MB.SYSTEM_PROMPT)
    for m_k, m_txt in MB.MEDIUM_ADDONS.items():
        scan(f"movie_bible.MEDIUM_ADDONS[{m_k}]", m_txt)
    for yr, tks, tag in (
        (1842, [], "stage"),
        (1908, ["film", "railways", "electrical_generation"], "silent"),
        (1935, ["film", "radio", "telephone", "electrical_generation"], "sound"),
    ):
        sample_raw = {
            "year": yr, "player": "美利坚合众国", "player_full": "美利坚合众国",
            "govt": "共和国", "capital": "华盛顿", "capital_region": "哥伦比亚特区",
            "currency": "美元", "sol": 18.0, "tech_keys": tks,
            "states": [{"name": "哥伦比亚特区", "top_culture": "扬基"}],
            "primary_cultures": ["扬基"], "religion": "protestant",
        }
        msgs, _bible = movie.build_messages(sample_raw, mag={})
        for msg in msgs:
            scan(f"movie.{tag}.{msg['role']}", msg["content"])
            check("样本" not in msg["content"], f"[movie.{tag}] 含「样本」污染")
    dirty_out = (
        "【剧名】《铁轨微光》\n【一句话梗概】风暴夜里，两位旧友围绕一张车票展开角力。\n\n"
        "## 第一幕：风起\n#### 第一场 - 内景 - 站台 - 夜\n雨夜站台上，阿瑟紧攥车票等待发车。\n"
        "## 第二幕：转折\n### 场 5：外景·广场·晨\n> 字幕卡：天快亮了\n两人再度交锋，真相浮出水面。\n"
        "## 第三幕：落幕\n### 场 9 · 内景 · 账房 · 暮\n黎明到来，众人各自踏上新路。\n（淡出）\n"
    )
    res = movie.parse_and_assemble_script(dirty_out, _bible)
    check(res.title == "铁轨微光"
          and "## 第一幕：风起" in res.body
          and "## 第二幕：转折" in res.body
          and "## 第三幕：落幕" in res.body
          and "### 场" not in res.body
          and "淡出" not in res.body
          and "> 【字幕卡】「天快亮了」" in res.body,
          f"[movie.parse_and_assemble_script] 归一化异常: {res.title!r} / {res.body[:120]!r}")

    print("[7] 工程流水线腔全仓防回退检查")
    import prompt_engine
    eng_re = re.compile(
        r"按原样书写|按原样使用|照录|照写|照抄|按资料给出|按数据给出|以资料给出|"
        r"以本提示词给出|相关数据如下|本篇文章标题已定为|本期剧本片名已定为|"
        r"篇幅要求|输出格式|一字不改|紧贴行首|须与开篇呼应"
    )
    eng_targets = [
        ("style.MATERIAL_HEAD", style.MATERIAL_HEAD),
        ("movie_bible.SYSTEM_PROMPT", MB.SYSTEM_PROMPT),
        ("magazine.NONFICTION_RULE", magazine.NONFICTION_RULE),
        ("magazine.WORLD_FRAME_RULE", magazine.WORLD_FRAME_RULE),
        ("magazine.CRIME_TERM_RULE", magazine.CRIME_TERM_RULE),
        ("magazine.STATE_FLAVOR_RULE", magazine.STATE_FLAVOR_RULE),
    ]
    for m_k, m_txt in MB.MEDIUM_ADDONS.items():
        eng_targets.append((f"movie_bible.MEDIUM_ADDONS[{m_k}]", m_txt))
    for k, _t, req in journal.SECTION_DEFS:
        eng_targets.append((f"journal.SECTION_DEFS[{k}]", req))
    for art in magazine.ARTICLES:
        for sec in art["sections"]:
            eng_targets.append((f"magazine.ARTICLES[{art['key']}].{sec['key']}", sec["req"]))
    for pk, art in magazine.POOL.items():
        for sec in art["sections"]:
            eng_targets.append((f"magazine.POOL[{pk}].{sec['key']}", sec["req"]))
    for where, text in eng_targets:
        m = eng_re.search(text or "")
        check(not m, f"[D 工程腔回退] {where}: 命中「{m.group(0) if m else ''}」")

    print("[8] 提示词英文键与未展开占位符硬门禁")
    # 抽检杂志非首节线索、罪案英文案型、战役状态与报头 XX 占位符
    leak_re = re.compile(
        r"\$[a-zA-Z0-9_]+\$|"
        r"《(?:service|price|railway|multinational|letters|turmoil|voting|shelf|crime)》|"
        r"这宗(?:murder|arson|robbery|theft|forgery|embezzlement|grave_robbery|smuggling|kidnapping)|"
        r"《XX|"
        r"(?:battle发生于|，fighting）)"
    )
    sample_mag_data = dict(d)
    sample_mag_data["magazine"] = {
        "battles": [{"type": "battle", "status": "fighting", "place": "南海",
                     "start_date": "1841.6.1", "end_date": "1841.6.5",
                     "attacker": {"country": "奥斯曼帝国", "commander": "阿里"},
                     "defender": {"country": "希腊", "commander": "尼科斯"}}],
        "crime": {"crime_type": "grave_robbery", "sections": {"case": "案发坟场。"}},
        "service": {"sections": {"lead": "国家机构投入示例。"}},
        "letters": {"sections": {"lead": "海外属地：阿尔及尔（尚未完全并入本土）。",
                                 "harbor": "港口建筑：渔业码头（位于阿尔及尔），采用风帆拖网渔船，消耗帆船每年255艘。"}},
    }
    audit_samples = [
        ("magazine._intro_framework", magazine._intro_framework(sample_mag_data)),
        ("magazine._fmt_battle", magazine._fmt_battle(sample_mag_data["magazine"]["battles"][0])),
        ("magazine._lead_bridge_digest[service]",
         magazine._lead_bridge_digest("", dict(magazine.POOL["service"], key="service"), sample_mag_data)),
        ("magazine._lead_bridge_digest[letters]",
         magazine._lead_bridge_digest("", dict(magazine.POOL["letters"], key="letters"), sample_mag_data)),
    ]
    crime_sig = prompt_engine.extract_magazine_signals("crime", "case", sample_mag_data, "案发坟场。")
    crime_brief = prompt_engine.compose_magazine_brief("crime", "case", crime_sig)
    audit_samples.append(("prompt_engine.crime_brief", crime_brief["dynamic_brief"]))
    harbor_sig = prompt_engine.extract_magazine_signals(
        "letters", "harbor", sample_mag_data,
        sample_mag_data["magazine"]["letters"]["sections"]["harbor"],
    )
    harbor_brief = prompt_engine.compose_magazine_brief("letters", "harbor", harbor_sig)
    audit_samples.append(("prompt_engine.harbor_voice", harbor_brief["voice_guide"]))
    for where, text in audit_samples:
        m = leak_re.search(text or "")
        check(not m, f"[F 英文键/占位符泄露] {where}: 命中「{m.group(0) if m else ''}」")
    check("1841年" in audit_samples[3][1],
          f"[时空坐标] letters 非首节线索缺少当前年份: {audit_samples[3][1]!r}")
    check("帆船航程" in harbor_brief["voice_guide"] and "铁道线路" not in harbor_brief["voice_guide"],
          f"[帆船港笔调] 未适配帆船港: {harbor_brief['voice_guide']!r}")
    for msg in journal.build_masthead_messages(d, st):
        m = leak_re.search(msg["content"] or "")
        check(not m, f"[F 报头占位符] masthead.{msg['role']}: 命中「{m.group(0) if m else ''}」")

    print("[9] 法律/选民规则与杂志动态导引去游戏化门禁")
    import journal_save as JS
    for church_k in ("law_state_atheism", "law_state_religion", "law_freedom_of_conscience", "law_total_separation"):
        scan(f"journal_save._pool_church_rule_text[{church_k}]",
             JS._pool_church_rule_text(church_k, "sunni"))
    scan("journal_save._pool_discrimination_reason[atheism]",
         JS._pool_discrimination_reason(
             {"religion": "sunni", "acceptance_data": {"culture_score": 20, "religion_score": -10}},
             "law_racial_segregation", "law_state_atheism", "atheist"))
    for ak, sk, body_txt in (
        ("service", "classroom", "教育法律：私立学校；卫生法律：慈善医院。"),
        ("service", "grassroots", "教育法律：私立学校；卫生法律：慈善医院。"),
        ("turmoil", "institutions", "基层受访者：某甲。\n【官僚体制｜军事官僚】"),
        ("voting", "lead", "现行权力分配法：财产投票。"),
        ("voting", "gate", "该州政治活跃人口70,411人。"),
        ("voting", "ballot", "记者本次探访祖鲁兰。"),
        ("voting", "future", "下届大选定于1862年4月7日。"),
    ):
        sig = prompt_engine.extract_magazine_signals(ak, sk, sample_mag_data, body_txt)
        br = prompt_engine.compose_magazine_brief(ak, sk, sig)
        scan(f"prompt_engine.{ak}.{sk}.dynamic_brief", br["dynamic_brief"])
    for _vm in ("gate_split", "all_barred", "gender_gap", "single_party", "party_clash"):
        _sig_v = prompt_engine.extract_magazine_signals(
            "voting", "ballot", {"magazine": {"voting": {"contrast_mode": _vm}}}, "记者本次探访东开普。")
        _br_v = prompt_engine.compose_magazine_brief("voting", "ballot", _sig_v)
        scan(f"prompt_engine.voting.ballot.{_vm}", _br_v["dynamic_brief"])
    # 投票判定去游戏术语防回退 (零财富达到15/25、零接纳度过低/受排斥群体)
    _game_jargon_re = re.compile(r"财富达到\s*\d+|接纳度过低|受排斥群体|公开歧视档")
    for _lbl, _pop_v, _dop_v in (
        ("wealth_fail", {"type": "clerks", "wealth": 10, "acceptance_data": {"acceptance_status": "full_acceptance"}}, "law_wealth_voting"),
        ("census_fail", {"type": "laborers", "wealth": 10, "acceptance_data": {"acceptance_status": "full_acceptance"}}, "law_census_voting"),
        ("slave_fail", {"type": "slaves", "wealth": 5, "acceptance_data": {"acceptance_status": "second_rate_citizen"}}, "law_wealth_voting"),
        ("origin_fail", {"type": "clerks", "wealth": 10, "religion": "protestant",
                         "acceptance_data": {"acceptance_status": "violent_hostility", "culture_score": 0, "religion_score": -15}}, "law_wealth_voting"),
        ("open_ok", {"type": "clerks", "wealth": 30,
                     "acceptance_data": {"acceptance_status": "open_prejudice", "culture_score": 60, "religion_score": -15}}, "law_wealth_voting"),
    ):
        _, _vr = JS._pool_vote_verdict(
            _pop_v, _dop_v, "law_racial_segregation", church="law_state_religion", state_religion="animist")
        check(not _game_jargon_re.search(_vr), f"[投票判定去游戏化] {_lbl}: {_vr}")

    print("[10] 玩家实录驱动罪案提示词审计")
    import crime_game as CG
    _pl = {
        "version": 2, "case_id": "case_1",
        "transcript": [
            {"seq": 1, "action_id": "inspect_scene", "action": "勘验现场",
             "day_cost": 0, "day_after": 0,
             "clue": {"title": "现场勘验笔录", "tag": "物证", "status": "待印证",
                      "text": "现场留有物证。", "summary": "现场留有物证。"}},
            {"seq": 2, "action_id": "canvass:s1", "action": "查访 赵六",
             "day_cost": 1, "day_after": 1,
             "clue": {"title": "查访·赵六", "tag": "查访", "status": "待印证",
                      "text": "街坊称其常购木材。", "summary": "街坊称其常购木材。"}},
        ],
        "trick": {"key": "destroy_evidence", "name": "毁灭证据", "success": False,
                  "countered": True, "countered_by": ["forensics"], "failed_step": 2},
        "arrest": {"id": "s1", "name": "赵六", "role": "嫌疑对象"},
        "verdict": {"guilty": True, "tier": "standard", "tier_zh": "常规刑罚",
                    "severity": 50, "reasons": ["依律常例"], "sentence": "判处杖刑。",
                    "outcome": "convicted", "miscarriage": None,
                    "wrongful": False, "framed": False},
        "riders": ["公开审理"],
        "spent_days": 1, "max_days": 4, "remaining_days": 3,
        "investigation_summary": "侦办期间先后执行了勘验现场、查访 赵六，识破了嫌疑人「毁灭证据」之计。",
        "trial_summary": "主审官当庭审理赵六一案，裁定有罪，判处杖刑。",
        "actions": ["inspect_scene", "canvass:s1"],
    }
    _oc = {
        "solve_tier": "convicted", "sentence": "判处杖刑。",
        "verdict_tier": "standard", "severity": 50, "miscarriage": None,
        "riders": ["公开审理"], "trick": _pl["trick"], "player_driven": True,
        "template_id": "homicide", "verdict_reasons": ["依律常例"],
        "evaluation": {"score": 80, "grade": "乙", "breakdown": {}, "flags": []},
    }
    _crime_secs = {
        "case": ("一桩凶杀案。案发地：京师；案发现场为受害者家中。\n"
                 "全篇三角色身份固定：\n- 【受害者】张三，汉儒教劳工。\n"
                 "- 【犯罪嫌疑人】赵六，客家儒教农民。\n- 【证人】李四，汉儒教文员。\n"
                 "动机：经济落差引起私怨。"),
        "victim": "一桩凶杀案。案发地：京师；案发现场为受害者家中。",
        "perpetrator": "一桩凶杀案。案发地：京师；案发现场为受害者家中。\n动机：经济落差引起私怨。",
        "justice": "一桩凶杀案。案发地：京师；案发现场为受害者家中。",
        "impact": "判决：判处杖刑。",
    }
    _d_crime = dict(d)
    _d_crime["magazine"] = {
        "crime": {
            "sections": _crime_secs,
            "crime_type": "murder", "fatal": True,
            "outcome": _oc, "verdict": _pl["verdict"],
            "play_log": _pl, "player_driven": True,
            "player_model_block": CG.format_model_transcript(
                None, _oc, _pl["trick"], _pl),
        }
    }
    _art = dict(magazine.POOL["crime"])
    _art["key"] = "crime"
    scan("magazine._crime_player_material_block",
         magazine._crime_player_material_block(_d_crime, "crime"))
    _card = magazine._build_crime_card(_d_crime, key="crime")
    check(len(_card.splitlines()) == 6 and "侦办与审理：" in _card,
          f"[玩家驱动事实卡] 应为 6 行含侦办与审理: {len(_card.splitlines())} 行")
    scan("magazine._build_crime_card", _card)
    _sys = magazine._article_system_msg(_art, _d_crime, section_key="case")
    check(magazine.CRIME_PLAYER_RULE in _sys,
          "[玩家驱动系统提示] 缺少 CRIME_PLAYER_RULE")
    scan("magazine._article_system_msg[crime]", _sys)
    for _msg in magazine.build_lead_messages(_art, _d_crime, "# 《测试刊》\n导言。"):
        scan(f"magazine.crime_lead.{_msg['role']}", _msg["content"])
    for _sec in _art["sections"][1:]:
        for _msg in magazine.build_section_messages(
                _art, _sec, _d_crime, "# 《测试刊》\n导言。", "开篇正文。",
                article_title="公堂悬案录", crime_card=_card,
                lead_facts="1. 案情摘要。\n\n【玩家侦办与审理实录（权威）】\n玩家侦办节点（依序）："):
            scan(f"magazine.crime.{_sec['key']}.{_msg['role']}", _msg["content"])
    for _sec in _art["sections"]:
        _facts = magazine.render_facts("crime", _sec["key"], _d_crime)
        _sig = prompt_engine.extract_magazine_signals(
            "crime", _sec["key"], _d_crime, _facts,
            is_lead=(_sec["key"] == "case"))
        _br = prompt_engine.compose_magazine_brief("crime", _sec["key"], _sig)
        check(_sig.get("has_player_log") and _sig.get("has_player_evaluation"),
              f"[玩家驱动信号] {_sec['key']} 缺少实录/评价信号")
        scan(f"prompt_engine.crime.{_sec['key']}.dynamic_brief", _br["dynamic_brief"])
        scan(f"prompt_engine.crime.{_sec['key']}.bridge_guide", _br["bridge_guide"])

    _orig_call = journal.call_deepseek
    _captured = []

    def _audit_fake_llm(msgs, cfg):
        _captured.append(msgs)
        return "1. 案情摘要。"

    try:
        journal.call_deepseek = _audit_fake_llm
        _lf = magazine._extract_crime_lead_facts(
            "开篇正文。", _card, {"max_tokens": 2000},
            data=_d_crime, key="crime")
        _rev = magazine.rewrite_crime_coverage(
            _d_crime, {"max_tokens": 2000}, article_key="crime",
            article_md="## 增刊·标题\n### 案件卷宗\n正文。",
            coverage={"ok": False, "missing": ["行动1：勘验现场"]},
            play_log=_pl)
    finally:
        journal.call_deepseek = _orig_call
    check(_lf and "【玩家侦办与审理实录（权威）】" in _lf,
          "[权威实录要点] 未追加权威实录块")
    check(_rev and "## 增刊·标题" in _rev,
          "[定向重写] 未保留原标题")
    for _i, _msgs in enumerate(_captured):
        for _msg in _msgs:
            scan(f"magazine.player_prompt[{_i}].{_msg['role']}", _msg["content"])

    print()
    if FAIL:
        print(f"共 {len(FAIL)} 项失败")
        return 1
    print("全部通过 (全仓 6 文件无数据管道词 / 无元指令 / 无负向措辞 / 无工程腔)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
