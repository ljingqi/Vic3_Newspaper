#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""电影剧本 / 时代新剧全离线自动化回归测试套件。

覆盖 7 项核心验收断言（零 LLM/网络依赖）：
1. test_zero_negative_prompts: 3 媒介 × 12 冲突轴全部提示词 0 禁令词与软否定词；
2. test_medium_era_and_artifacts: 1842 / 1908 / 1931 媒介分期与器物白名单防穿帮；
3. test_co_located_cast_and_names: 同域/同链 3 人三角关系网、姓名与去报表化；
4. test_anti_repetition_ledger: 8 年连跑冲突轴防连撞、5 年人名防重与单州场地轮换；
5. test_sparse_and_missing_mag: 极简 raw + mag=None 零异常降级；
6. test_postprocess_dirty_llm_output: 7 步后处理归一化脏输出并通过质量门禁；
7. test_htmlview_dual_mode: 新版剧场模式与旧版散文模式双模渲染互不干扰。

用法: python tools/test_movie_script.py
"""

import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

import htmlview  # noqa: E402
import movie  # noqa: E402
import movie_bible as MB  # noqa: E402

PASS = 0
FAIL = 0

HARD_NEG_RE = re.compile(
    r"不要|请勿|勿|禁止|避免|切勿|不得|别 |严禁|不可|不再|没有.*才|除非"
)
SOFT_NEG_RE = re.compile(
    r"无需|无须|杜绝|拒绝|防止|免得|不写|不加|不出现|不重复"
)


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"[OK ] {name}")
    else:
        FAIL += 1
        print(f"[FAIL] {name}" + (f" -> {detail}" if detail else ""))


def _sample_raw(year, techs=None, states=None, **kw):
    d = {
        "year": year,
        "date": f"{year}.6.15",
        "player": "美利坚合众国",
        "player_full": "美利坚合众国",
        "govt": "共和国",
        "capital": "华盛顿",
        "capital_region": "哥伦比亚特区",
        "currency": "美元",
        "sol": 18.5,
        "radicals_pct": 6.0,
        "loyalists_pct": 15.0,
        "tech_keys": list(techs or ()),
        "states": states if states is not None else [
            {"name": "纽约", "top_culture": "扬基", "pollution_effective": 30},
            {"name": "宾夕法尼亚", "top_culture": "扬基", "pollution_effective": 65},
            {"name": "哥伦比亚特区", "top_culture": "扬基", "pollution_effective": 20},
        ],
        "primary_cultures": ["扬基"],
        "religion": "protestant",
        "free_speech_law": "law_protected_speech",
        "women_law": "law_women_in_the_workplace",
    }
    d.update(kw)
    return d


def test_zero_negative_prompts():
    print("\n== 1. 纯正向提示词审计 (3 媒介 × 全冲突轴) ==")
    hard_hits = []
    soft_hits = []
    # 静态系统提示词与三媒介附加段
    for name, txt in [("SYSTEM_PROMPT", MB.SYSTEM_PROMPT)] + [
        (f"ADDON[{k}]", v) for k, v in MB.MEDIUM_ADDONS.items()
    ]:
        if HARD_NEG_RE.search(txt):
            hard_hits.append((name, HARD_NEG_RE.search(txt).group(0)))
        if SOFT_NEG_RE.search(txt):
            soft_hits.append((name, SOFT_NEG_RE.search(txt).group(0)))

    # 动态生成覆盖全部 12 个冲突轴 × 3 种媒介
    for yr, tks in ((1842, []), (1908, ["film"]), (1935, ["film", "radio"])):
        raw = _sample_raw(yr, techs=tks)
        for idx, axis in enumerate(MB.CONFLICT_AXES):
            bible = MB.build_story_bible(raw, mag={}, seed=f"neg|{yr}|{idx}")
            sys_m, usr_m = MB.render_movie_prompts(bible)
            for part, txt in (("sys", sys_m), ("usr", usr_m)):
                m1 = HARD_NEG_RE.search(txt)
                if m1:
                    hard_hits.append((f"{yr}/{axis}/{part}", m1.group(0)))
    check("系统提示词与全部媒介段零硬禁令词", not hard_hits, str(hard_hits[:5]))
    check("系统提示词与全部媒介段零软否定词", not soft_hits, str(soft_hits[:5]))


def test_medium_era_and_artifacts():
    print("\n== 2. 时代媒介分期与器物白名单防穿帮 ==")
    b1842 = MB.build_story_bible(_sample_raw(1842, techs=[]))
    b1908 = MB.build_story_bible(_sample_raw(1908, techs=["film", "railways"]))
    b1931 = MB.build_story_bible(_sample_raw(1931, techs=["film", "radio", "electrical_generation", "telephone"]))
    check("1842 无电无影判定为 stage (舞台新剧)", b1842.medium == "stage", b1842.medium)
    check("1908 有 film 判定为 silent (默片影戏)", b1908.medium == "silent", b1908.medium)
    check("1931 有 film+radio 判定为 sound (有声电影)", b1931.medium == "sound", b1931.medium)
    check("1842 器物列表不含电灯/电话/收音机",
          all(x not in b1842.artifacts_line for x in ("电灯", "电话", "收音机")),
          b1842.artifacts_line)
    check("1931 器物列表含白炽电灯、电话与收音机",
          all(x in b1931.artifacts_line for x in ("白炽电灯", "电话", "收音机")),
          b1931.artifacts_line)


def test_co_located_cast_and_names():
    print("\n== 3. 同域强关联三角人物网与去报表化 ==")
    raw = _sample_raw(
        1935,
        techs=["film", "radio", "electrical_generation"],
        family_interview={
            "region_name": "纽约", "hub_name": "纽约", "culture": "扬基",
            "religion": "protestant", "sol": 21.45, "literacy_pct": 94.2,
            "workplace": "钢铁厂",
        },
    )
    bible = MB.build_story_bible(raw, mag={}, seed="cast_check")
    check("核心卡司为 3 人", len(bible.cast) == 3, len(bible.cast))
    check("全部角色锚定同一主舞台城市",
          all(bible.anchor_hub in c.identity for c in bible.cast),
          [c.identity for c in bible.cast])
    check("人物关系边完整覆盖 3 条三角连线", len(bible.relationship_edges) == 3)
    check("角色名全部非空且互异",
          len({c.name for c in bible.cast if c.name}) == 3,
          [c.name for c in bible.cast])
    _sys, usr = MB.render_movie_prompts(bible)
    check("提示词不裸露浮点 SoL 原始数值", "21.45" not in usr and "94.2" not in usr)


def test_anti_repetition_ledger():
    print("\n== 4. 跨年防重滑窗与单州小国场地轮换 ==")
    hist = []
    axes = []
    seen_names = set()
    dup_names = []
    for y in range(1900, 1908):
        raw = _sample_raw(y, techs=["film", "railways"])
        b = MB.build_story_bible(raw, mag={}, history=hist, seed=f"run|{y}")
        axes.append(b.conflict_axis)
        for c in b.cast:
            if c.name in seen_names:
                dup_names.append((y, c.name))
            seen_names.add(c.name)
        hist.append(MB.history_entry_from_bible(b, f"剧{y}"))
    adj_same = sum(1 for a, b in zip(axes, axes[1:]) if a == b)
    check("8 年连跑冲突轴多样性 >= 4 种", len(set(axes)) >= 4, str(axes))
    check("8 年连跑相邻年份冲突轴极少连撞 (<=1)", adj_same <= 1, str(axes))
    check("8 年连跑角色姓名无近距撞名", len(dup_names) == 0, str(dup_names))

    # 单州小国（如海地）场地群组轮换
    h_hist = []
    vcs = []
    for y in range(1840, 1846):
        raw_small = _sample_raw(
            y, player="海地", player_full="海地共和国", capital="太子港",
            capital_region="海地",
            states=[{"name": "海地", "top_culture": "非裔安的列斯"}],
            primary_cultures=["非裔安的列斯"],
        )
        b = MB.build_story_bible(raw_small, mag={}, history=h_hist, seed=f"haiti|{y}")
        vcs.append(b.venue_cluster_id)
        h_hist.append(MB.history_entry_from_bible(b, f"海地{y}"))
    check("单州小国 6 年场地群组自动轮换 (>=3 种)", len(set(vcs)) >= 3, str(vcs))


def test_sparse_and_missing_mag():
    print("\n== 5. 极简稀疏数据与缺失 mag 降级 ==")
    minimal_raw = {"year": 1836, "player": "小邦", "states": [{"name": "本州"}]}
    bible = MB.build_story_bible(minimal_raw, mag=None)
    sys_m, usr_m = MB.render_movie_prompts(bible)
    check("极简 raw + mag=None 正常构建 StoryBible", bool(bible.cast) and len(bible.beats) == 7)
    check("极简 raw 正常拼装非空提示词", len(sys_m) > 200 and len(usr_m) > 300)


def test_postprocess_dirty_llm_output():
    print("\n== 6. 脏输出 7 步后处理归一化与质量门禁 ==")
    raw = _sample_raw(1908, techs=["film", "railways"])
    bible = MB.build_story_bible(raw, mag={}, seed="postproc")
    sp0 = bible.cast[0].name
    sp1 = bible.cast[1].name
    filler = "雨丝斜织，站台煤气灯在风里轻轻晃动，众人各自盘算着今夜的去路。" * 45
    dirty = (
        "好的，下面为您创作剧本：\n"
        "剧名：《铁轨空票》\n"
        "梗概：暴风雨夜，两股势力围绕一张车票展开殊死较量。\n\n"
        "## 登场人物\n- 模型自造多余角色（应被切掉）\n\n"
        "### 第1幕 - 煤烟初起\n"
        "#### 第一场 - 内景 - 站台账房 - 夜\n"
        "（淡入）\n"
        f"{filler}\n"
        f"{sp0}(低声): 票在我手里。\n"
        f"**{sp1}** (冷笑) : 你走出这道门试试。\n"
        "> 字幕卡：子夜的钟声敲响了。\n\n"
        "## 第二幕：风急浪高\n"
        "### 场 5：外景 / 货场 / 深夜\n"
        f"{filler}\n"
        "【切至：石桥雨夜】\n"
        "### 场 8 - 内景 - 茶座 - 黎明\n"
        f"{sp0}：账本已经送出去了。\n\n"
        "## 第三幕：天明之后\n"
        "### 场 12 · 内景 · 清算室 · 晨\n"
        f"{filler}\n"
        f"**{sp1}**：你赢了这一回。\n"
        "【幕落】\n"
        "—— 剧终 ——\n"
    )
    res = movie.parse_and_assemble_script(dirty, bible)
    check("剧名提取正确", res.title == "铁轨空票", res.title)
    check("模型自造多余人物表已切净", "模型自造多余角色" not in res.markdown)
    check("场次编号重排为 1, 2, 3, 4",
          all(f"### 场{i} ·" in res.body for i in (1, 2, 3, 4)),
          re.findall(r"^### .+$", res.body, re.M))
    check("台词归一化为全角加粗格式",
          f"**{sp0}**（低声）：票在我手里。" in res.body
          and f"**{sp1}**（冷笑）：你走出这道门试试。" in res.body)
    check("默片字幕卡归一化", "> 【字幕卡】「子夜的钟声敲响了。」" in res.body)
    check("转场提示归一化", "*【淡入】*" in res.body and "*【幕落】*" in res.body)
    check("通过三幕完整性质量门禁", res.passed_gate, str(res.issues))


def test_htmlview_dual_mode():
    print("\n== 7. htmlview.py 剧本双模式渲染 ==")
    new_md = (
        "<!-- 数据来源: 维多利亚3 报纸Mod 电影剧本 | 媒介: silent | 冲突轴: market_frenzy -->\n\n"
        "# 《铁轨空票》\n\n"
        "> **体裁**｜默片影戏（银盐胶片·配乐字幕本）　|　**年份**｜1908 年\n"
        "> **背景**｜美利坚合众国·纽约　|　**类型**｜金融商战 / 社会悬疑\n"
        "> **梗概**｜清盘前夜的一场账本攻防。\n\n"
        "## 登场人物\n\n"
        "- **阿瑟**（会计）：守住工友养老钱。\n\n"
        "## 第一幕：煤烟初起\n\n"
        "### 场 1 · 内景 · 账房 · 夜\n\n"
        "*【淡入】*\n\n"
        "煤气灯滋滋作响。\n\n"
        "**阿瑟**（低声）：账不能封。\n\n"
        "> 【字幕卡】「门外马车到了。」\n\n"
        "---\n\n"
        "*— 全剧终 —*\n"
    )
    new_html = htmlview.render_movie_html(new_md)
    check("新版剧本命中剧场容器与 silent 主题",
          'class="script-wrap" data-medium="silent"' in new_html)
    check("新版剧本生成片头卡、人物框、场次横幅、台词块与字幕卡",
          all(cls in new_html for cls in (
              "script-header-card", "script-cast-box", "script-act",
              "script-slugline", "script-dialogue", "script-intertitle",
              "script-transition",
          )))

    legacy_md = "# 《旧版散文剧》\n\n## 序幕与第一幕\n\n阿肯色河面浮着一层薄雾，查理从长桌后起身。\n"
    old_html = htmlview.render_movie_html(legacy_md)
    check("旧版散文剧本自动回退 md_to_html",
          "script-wrap" not in old_html and "阿肯色河面浮着一层薄雾" in old_html)


def main():
    test_zero_negative_prompts()
    test_medium_era_and_artifacts()
    test_co_located_cast_and_names()
    test_anti_repetition_ledger()
    test_sparse_and_missing_mag()
    test_postprocess_dirty_llm_output()
    test_htmlview_dual_mode()
    print(f"\n结果: {PASS} 通过, {FAIL} 失败")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
