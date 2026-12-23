# -*- coding: utf-8 -*-
"""法权身份单一事实源回归测试（独立运行，不调用 LLM，不写项目文件）。

运行： python -X utf8 tools/test_legal_status.py
"""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import legal_status as LS  # noqa: E402

PROFILE_PATH = ROOT / "data" / "legal_status_profiles.json"

# ---- 独立的口径（不从被测模块反抄） ----
CAPS = (
    "property", "contract", "wage_work", "field_work", "family_field_work",
    "vote", "independent_move", "office", "gentry", "finance",
)
MODE_LAWS = {
    "legacy": "law_legacy_slavery",
    "trade": "law_slave_trade",
    "colonial": "law_colonial_slavery",
    "debt": "law_debt_slavery",
}
MODE_NAMES = {
    "legacy": "遗留奴隶制",
    "trade": "奴隶贸易",
    "colonial": "殖民地奴隶制",
    "debt": "债务奴隶制",
}
WOMEN_KEYS = (
    "law_no_womens_rights",
    "law_women_in_the_fields",
    "law_women_own_property",
    "law_women_in_the_workplace",
    "law_womens_suffrage",
)
WOMEN_NAMES = {
    "law_no_womens_rights": "法定监护",
    "law_women_in_the_fields": "女性耕作",
    "law_women_own_property": "有产妇女",
    "law_women_in_the_workplace": "女性工作",
    "law_womens_suffrage": "妇女选举权",
}
ENSL_BASE = frozenset({"field_work", "family_field_work"})
SERF_BASE = frozenset({"property", "contract", "field_work", "family_field_work", "finance"})
WOMEN_TRUE = {
    "law_no_womens_rights": frozenset({"family_field_work"}),
    "law_women_in_the_fields": frozenset({"field_work", "family_field_work"}),
    "law_women_own_property": frozenset(
        {"property", "contract", "field_work", "family_field_work", "finance"}),
    "law_women_in_the_workplace": frozenset(
        {"property", "contract", "wage_work", "field_work", "family_field_work",
         "independent_move", "finance"}),
    "law_womens_suffrage": frozenset(CAPS),
}
IDENTITY_FIELDS = (
    "legal_status", "enslaved_mode", "ever_enslaved", "freed_year", "freed_from",
    "household_debt_bonded", "household_debt_released_year", "parent_enslaved_mode",
    "legal_origin", "serf_freed_year",
)
TRANSITION_FIELDS = (
    "kind", "year", "prev_status", "new_status", "prev_mode", "new_mode",
    "prev_law_mode", "new_law_mode", "banned", "label",
)
FORBIDDEN_IN_PROMPT_FACTS = (
    "奴隶月入", "月入", "工资", "不要", "请勿", "避免", "切勿", "不得",
    "严禁", "不再", "不可",
)

CHECKS = 0
GROUPS = 0
FAILURES: list[str] = []


def check(cond: bool, msg: str) -> None:
    global CHECKS
    CHECKS += 1
    if not cond:
        FAILURES.append(msg)
        print(f"    FAIL: {msg}")


def run_group(name: str, fn) -> None:
    global GROUPS
    GROUPS += 1
    before = len(FAILURES)
    try:
        fn()
    except Exception as exc:  # noqa: BLE001 - 测试脚本要给出可定位的失败
        FAILURES.append(f"{name}: {type(exc).__name__}: {exc}")
        print(f"    ERROR: {type(exc).__name__}: {exc}")
    if len(FAILURES) == before:
        print(f"PASS {name}")
    else:
        print(f"FAIL {name} ({len(FAILURES) - before} failed check(s))")


def expected(keys) -> dict:
    return {k: (k in keys) for k in CAPS}


def ident(laws, pop_type, *, newborn=True, gender="female", women="law_no_womens_rights"):
    return LS.initial_identity(
        laws, women, gender=gender, pop_type=pop_type, is_newborn=newborn)


def no_forbidden(text: str) -> list[str]:
    scrub = text.replace("禁止蓄奴", "")
    return [w for w in FORBIDDEN_IN_PROMPT_FACTS if w in scrub]


# ---------------------------------------------------------------------------


def test_profiles() -> None:
    raw = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
    check(isinstance(raw, dict) and isinstance(raw.get("schema_version"), int),
          "profile: JSON 顶层/schema_version 有效")
    check(LS.load_profiles() == raw, "profile: load_profiles 与磁盘 JSON 一致")
    check(LS.load_profiles() is LS.load_profiles(), "profile: load_profiles 使用缓存")
    LS.clear_profiles_cache()
    p1 = LS.load_profiles()
    p2 = LS.load_profiles(PROFILE_PATH)
    check(p1 is p2, "profile: clear 后按同一绝对路径重新缓存")

    modes = raw["slavery"]["modes"]
    check(set(modes) == set(MODE_LAWS), "profile: 恰好四种蓄奴模式")
    check(raw["slavery"]["priority"] == ["legacy", "trade", "colonial", "debt"],
          "profile: 蓄奴模式优先级")
    for mode, law in MODE_LAWS.items():
        rec = modes[mode]
        check(rec["law_key"] == law, f"profile: {mode} 法键")
        check(rec["name"] == MODE_NAMES[mode], f"profile: {mode} 名称")
        check(rec["hereditary"] is (mode != "debt"), f"profile: {mode} 世袭标志")
    check(raw["slavery"]["ban_law"] == "law_slavery_banned", "profile: 禁止蓄奴法键")
    check(raw["slavery"]["banned"]["name"] == "禁止蓄奴", "profile: 禁止蓄奴名称")
    check(raw["serfdom"]["law_key"] == "law_serfdom", "profile: 农奴制法键")
    check(raw["serfdom"]["status"] == "serf", "profile: 农奴制状态")

    wlaws = raw["women_laws"]["laws"]
    check(set(wlaws) == set(WOMEN_KEYS), "profile: 恰好五档妇女法")
    check(raw["women_laws"]["default"] == "law_no_womens_rights", "profile: 默认妇女法")
    for key in WOMEN_KEYS:
        check(wlaws[key]["name"] == WOMEN_NAMES[key], f"profile: {key} 名称")
        check(set(wlaws[key]["capabilities"]) == set(CAPS), f"profile: {key} 十项能力键")
        check(all(isinstance(v, bool) for v in wlaws[key]["capabilities"].values()),
              f"profile: {key} 能力值为布尔")
    check(tuple(raw["capabilities"]["keys"]) == CAPS, "profile: 能力键顺序")
    check(tuple(LS.CAPABILITY_KEYS) == CAPS, "profile: CAPABILITY_KEYS 导出")
    check(set(raw["statuses"]) == {"free", "freed", "enslaved", "serf"},
          "profile: 四类法权身份")
    check(set(raw["transitions"]["kinds"]) == {
        "emancipated", "debt_household_released", "serf_emancipated", "enserfed", "mode_changed"},
        "profile: 五类转换 kind")

    # 读取接口必须返回副本，调用方改坏返回值不能污染缓存。
    wp = LS.women_profile("law_womens_suffrage")
    wp["capabilities"]["vote"] = False
    wp["name"] = "损坏"
    check(LS.women_profile("law_womens_suffrage")["capabilities"]["vote"] is True,
          "profile: women_profile 返回深拷贝")
    check(LS.women_profile("law_womens_suffrage")["name"] == "妇女选举权",
          "profile: women_profile 名称不被污染")
    si = LS.slavery_info("debt")
    si["summary"] = "损坏"
    check("债务奴隶制" in LS.slavery_info("debt")["summary"],
          "profile: slavery_info 返回深拷贝")


def test_modes_and_ban() -> None:
    for mode, law in MODE_LAWS.items():
        check(LS.active_slavery_modes([law]) == [mode], f"mode: {mode} 单法生效")
        check(LS.slavery_mode([law]) == mode, f"mode: {mode} 主模式")
        info = LS.slavery_info(mode)
        check(info["name"] == MODE_NAMES[mode], f"mode: info({mode}).name")
        check(info["law_key"] == law, f"mode: info({mode}).law_key")
        check(info["hereditary"] is (mode != "debt"), f"mode: info({mode}).hereditary")
        check(LS.slavery_info(law)["mode"] == mode, f"mode: info 接受法键 ({mode})")
        check(LS.slavery_info(MODE_NAMES[mode])["mode"] == mode,
              f"mode: info 接受中文名 ({mode})")

    check(LS.active_slavery_modes(list(MODE_LAWS.values()))
          == ["legacy", "trade", "colonial", "debt"], "mode: 四法并存按优先级")
    check(LS.active_slavery_modes(
        ["law_debt_slavery", "law_colonial_slavery", "law_slave_trade"])
        == ["trade", "colonial", "debt"], "mode: 三法并存按优先级")
    check(LS.active_slavery_modes(["law_debt_slavery", "law_slave_trade"]) == ["trade", "debt"],
          "mode: 贸易压过债务")
    check(LS.active_slavery_modes(["law_debt_slavery", "law_legacy_slavery"])
          == ["legacy", "debt"], "mode: 遗留压过债务")
    check(LS.active_slavery_modes(None) == [], "mode: None -> 无模式")
    check(LS.slavery_mode(None) is None, "mode: None 主模式为 None")
    check(LS.active_slavery_modes([]) == [], "mode: 空列表 -> 无模式")
    check(LS.active_slavery_modes("law_debt_slavery") == ["debt"],
          "mode: 单个字符串按一条法处理（非逐字符）")
    check(LS.active_slavery_modes(" law_slave_trade ") == ["trade"],
          "mode: 法键去空白")
    check(LS.active_slavery_modes([x for x in ["law_debt_slavery"]]) == ["debt"],
          "mode: 接受生成器")
    check(LS.active_slavery_modes(["law_debt_slavery", 7, None, ""]) == ["debt"],
          "mode: 忽略非法项")
    check(LS.slavery_info(None)["name"] == "无蓄奴法", "mode: info(None) 为无蓄奴法")
    check(LS.slavery_info("banned")["name"] == "禁止蓄奴", "mode: info('banned')")
    check(LS.slavery_info("law_slavery_banned")["name"] == "禁止蓄奴",
          "mode: info 接受禁止蓄奴法键")

    cur = ["law_slavery_banned", "law_legacy_slavery", "law_debt_slavery"]
    check(LS.active_slavery_modes(cur) == [], "ban: 禁止蓄奴压下全部蓄奴模式")
    check(LS.slavery_mode(cur) is None, "ban: 禁止蓄奴时主模式为 None")
    check(LS.slavery_summary(cur) == LS.slavery_info("banned")["summary"],
          "ban: summary 取禁止蓄奴档案")
    check("禁止蓄奴" in LS.slavery_summary(cur), "ban: summary 含禁止蓄奴")

    check("债务奴隶制" in LS.slavery_summary(["law_debt_slavery"])
          and "不世袭" in LS.slavery_summary(["law_debt_slavery"])
          and "自由民" in LS.slavery_summary(["law_debt_slavery"])
          and "不入奴籍" in LS.slavery_summary(["law_debt_slavery"]),
          "summary: 债务奴隶制不世袭、子女自由且不入奴籍")
    for mode in ("legacy", "trade", "colonial"):
        s = LS.slavery_summary([MODE_LAWS[mode]])
        check(MODE_NAMES[mode] in s and "子女出生即为奴隶" in s,
              f"summary: {mode} 世袭事实")
    check("未设蓄奴制度" in LS.slavery_summary([]), "summary: 无蓄奴法")
    check("禁止蓄奴" in LS.slavery_summary(["law_slavery_banned"]), "summary: 禁止蓄奴")
    check(LS.slavery_summary(["law_slavery_banned", "law_debt_slavery"])
          == LS.slavery_info("banned")["summary"], "summary: ban 优先于 debt")


def test_initial_identity() -> None:
    for mode in ("legacy", "trade", "colonial"):
        i = ident([MODE_LAWS[mode]], "slaves", newborn=True)
        check(i["legal_status"] == "enslaved", f"initial: {mode} 新生儿为奴隶")
        check(i["enslaved_mode"] == mode, f"initial: {mode} 新生儿 mode")
        check(i["ever_enslaved"] is True, f"initial: {mode} ever_enslaved")
        check(i["legal_origin"] == "hereditary", f"initial: {mode} origin 世袭")
        check(i["household_debt_bonded"] is False, f"initial: {mode} 非债户")
        check(i["parent_enslaved_mode"] == mode, f"initial: {mode} 父辈模式")
        check(i["freed_year"] is None and i["freed_from"] == "", f"initial: {mode} 无获释记录")
        check(i["serf_freed_year"] is None, f"initial: {mode} 无农奴获释年")

    d = ident(["law_debt_slavery"], "slaves", newborn=True)
    check(d["legal_status"] == "free", "initial: 债务奴隶制新生儿为自由民")
    check(d["ever_enslaved"] is False, "initial: 债奴新生儿 ever_enslaved=False")
    check(d["enslaved_mode"] is None, "initial: 债奴新生儿无 mode")
    check(d["legal_origin"] == "debtor_household", "initial: 债奴新生儿 origin=debtor_household")
    check(d["household_debt_bonded"] is True, "initial: 债奴新生儿 household_debt_bonded")
    check(d["parent_enslaved_mode"] == "debt", "initial: 债奴新生儿 parent_enslaved_mode=debt")
    check(d["freed_year"] is None and d["freed_from"] == "", "initial: 债奴新生儿不是获释者")
    check(d["household_debt_released_year"] is None, "initial: 未释放年份为空")

    adult = ident(["law_debt_slavery"], "slaves", newborn=False)
    check(adult["legal_status"] == "enslaved" and adult["enslaved_mode"] == "debt",
          "initial: 非新生儿债奴在册")
    check(adult["ever_enslaved"] is True and adult["legal_origin"] == "debt_bond",
          "initial: 非新生儿债奴 ever/origin")
    check(adult["household_debt_bonded"] is True, "initial: 非新生儿债奴 bonded")
    check(adult["parent_enslaved_mode"] is None, "initial: 非新生儿债奴 parent=None")

    for mode in ("legacy", "trade", "colonial"):
        a = ident([MODE_LAWS[mode]], "slaves", newborn=False)
        check(a["legal_status"] == "enslaved" and a["enslaved_mode"] == mode,
              f"initial: 非新生儿 {mode} 在册")
        check(a["legal_origin"] == "hereditary" and a["household_debt_bonded"] is False,
              f"initial: 非新生儿 {mode} 世袭非债户")
        check(a["parent_enslaved_mode"] is None, f"initial: 非新生儿 {mode} parent=None")

    gone = ident(["law_slavery_banned", "law_debt_slavery"], "slaves", newborn=True)
    check(gone["legal_status"] == "free" and gone["ever_enslaved"] is False
          and gone["legal_origin"] == "freeborn", "initial: 禁止蓄奴下奴隶子女自由出生")
    check(gone["household_debt_bonded"] is False and gone["parent_enslaved_mode"] is None,
          "initial: 禁止蓄奴下无债户关系")

    s = ident(["law_serfdom"], "peasants")
    check(s["legal_status"] == "serf" and s["enslaved_mode"] is None, "initial: 农户入农奴")
    check(s["ever_enslaved"] is False and s["legal_origin"] == "serf", "initial: 农奴 ever/origin")
    check(s["household_debt_bonded"] is False, "initial: 农奴非债户")
    check(s["freed_year"] is None and s["serf_freed_year"] is None, "initial: 农奴无获释年")
    check(set(s) == set(IDENTITY_FIELDS), "initial: 身份字段集合完整")

    sd = ident(["law_debt_slavery", "law_serfdom"], "peasants")
    check(sd["legal_status"] == "serf", "initial: 农奴制优先于债务奴隶制（农户仍为农奴）")
    check(ident([], "peasants")["legal_status"] == "free", "initial: 无农奴法农户自由")
    check(ident(["law_serfdom"], "clerks")["legal_status"] == "free",
          "initial: 非农户不受农奴制")
    check(ident(["law_serfdom"], "slaves")["legal_status"] == "free",
          "initial: 奴隶人口在仅农奴法下不自动成农奴")
    check(ident(["law_slavery_banned"], "slaves", newborn=False)["legal_status"] == "free",
          "initial: 禁止蓄奴下非新生儿奴隶为自由民")

    # 性别与妇女法不改变初始身份（只影响能力/监护）。
    a = LS.initial_identity(["law_debt_slavery"], "law_no_womens_rights",
                            gender="female", pop_type="slaves", is_newborn=True)
    b = LS.initial_identity(["law_debt_slavery"], "law_womens_suffrage",
                            gender="male", pop_type="slaves", is_newborn=True)
    check(a == b, "initial: 身份不随 gender/women_law 改变")
    check(ident(["law_debt_slavery"], "slaves") == a, "initial: is_newborn 默认 True")


def test_debt_1862() -> None:
    banned = ["law_slavery_banned"]
    debt = ["law_debt_slavery"]

    # 在册债奴：1862 禁止蓄奴 -> 获释自由民
    adult = ident(debt, "slaves", newborn=False)
    before = copy.deepcopy(adult)
    new, tr = LS.advance_identity(adult, debt, banned, year=1862,
                                  gender="male", pop_type="slaves", age=30)
    check(new["legal_status"] == "freed", "debt1862: 债奴获释为 freed")
    check(new["enslaved_mode"] is None, "debt1862: 获释后无 mode")
    check(new["ever_enslaved"] is True, "debt1862: 债奴 ever_enslaved=True")
    check(new["freed_year"] == 1862 and new["freed_from"] == "law_slavery_banned",
          "debt1862: freed_year/freed_from=banned")
    check(new["household_debt_bonded"] is False, "debt1862: 债奴获释后不再 bonded")
    check(new["legal_origin"] == "freed", "debt1862: 获释后 origin=freed")
    check(tr is not None and tr["kind"] == "emancipated", "debt1862: 债奴 kind=emancipated")
    check(tr["year"] == 1862 and tr["prev_status"] == "enslaved"
          and tr["new_status"] == "freed", "debt1862: 债奴转换状态")
    check(tr["prev_mode"] == "debt" and tr["new_mode"] is None
          and tr["new_law_mode"] is None and tr["banned"] is True,
          "debt1862: 债奴转换模式字段")
    check("禁止蓄奴" in tr["label"] and "债务奴隶制" in tr["label"] and "1862" in tr["label"],
          "debt1862: 债奴 label 含法名/旧制/年份")
    check(adult == before, "debt1862: advance 不修改传入身份")

    # 债奴子女：同一年解除债户关系，仍为自由民，不写成获释
    child = ident(debt, "slaves", newborn=True)
    new_c, tr_c = LS.advance_identity(child, debt, banned, year=1862,
                                      gender="female", pop_type="slaves", age=26)
    check(new_c["legal_status"] == "free", "debt1862: 债奴子女仍为 free")
    check(new_c["ever_enslaved"] is False, "debt1862: 债奴子女 ever_enslaved=False")
    check(new_c["freed_year"] is None and new_c["freed_from"] == "",
          "debt1862: 债奴子女没有 freed_year/freed_from，不是获释者")
    check(new_c["enslaved_mode"] is None, "debt1862: 债奴子女无 mode")
    check(new_c["household_debt_bonded"] is False, "debt1862: 债户关系解除")
    check(new_c["household_debt_released_year"] == 1862, "debt1862: 记录 household_debt_released_year")
    check(new_c["parent_enslaved_mode"] == "debt"
          and new_c["legal_origin"] == "debtor_household", "debt1862: 保留债户来源标记")
    check(tr_c is not None and tr_c["kind"] == "debt_household_released",
          "debt1862: 子女 kind=debt_household_released")
    check(tr_c["prev_status"] == "free" and tr_c["new_status"] == "free",
          "debt1862: 子女转换前后均为 free")
    check(tr_c["prev_mode"] == "debt" and tr_c["new_mode"] is None,
          "debt1862: 子女 prev_mode=debt, new_mode=None")
    check(tr_c["household_debt_released_year"] == 1862, "debt1862: 转换附带释放年份")
    check("债户子女仍为自由民" in tr_c["label"] and "解除" in tr_c["label"],
          "debt1862: 子女 label 说明仍自由、关系解除")
    check("获释" not in tr_c["label"], "debt1862: 子女 label 不称获释")

    # 模拟 peer_events 的 _identity_view：上年释放年份不随 view 传入，state 也不应被清空
    state = copy.deepcopy(new_c)
    view_keys = ("legal_status", "enslaved_mode", "ever_enslaved", "freed_year",
                 "freed_from", "household_debt_bonded", "parent_enslaved_mode",
                 "legal_origin", "serf_freed_year")
    view = {k: state.get(k) for k in view_keys}
    n2, t2 = LS.advance_identity(view, banned, banned, year=1863,
                                 gender="female", pop_type="slaves", age=27)
    check(t2 is None, "debt1862: 释放后次年无新转换")
    state.update(n2)
    check(state["household_debt_released_year"] == 1862,
          "debt1862: state 保留释放年份（peer_events 视图遗漏该键也不清空）")
    check(state["legal_status"] == "free" and state["ever_enslaved"] is False
          and state["freed_year"] is None, "debt1862: 释放后次年身份稳定为 free")

    # 债务法仍有效：债户子女保持 bonded，无转换
    stay, tr_stay = LS.advance_identity(child, debt, debt, year=1850,
                                        gender="female", pop_type="slaves", age=14)
    check(stay["legal_status"] == "free" and stay["ever_enslaved"] is False
          and stay["household_debt_bonded"] is True, "debt1862: 债法延续时子女仍自由且 bonded")
    check(stay["household_debt_released_year"] is None, "debt1862: 未释放年份仍为空")
    check(tr_stay is None, "debt1862: 债法延续无转换")

    # 债务法被世袭制取代：债户子女不追溯入奴籍，只解除关系
    repl, tr_repl = LS.advance_identity(child, debt, ["law_legacy_slavery"], year=1860,
                                        gender="female", pop_type="slaves", age=24)
    check(repl["legal_status"] == "free" and repl["ever_enslaved"] is False
          and repl["enslaved_mode"] is None, "debt1862: 改行遗留制不追溯奴役债户子女")
    check(repl["household_debt_bonded"] is False
          and repl["household_debt_released_year"] == 1860, "debt1862: 改行遗留制仍解除债户关系")
    check(tr_repl is not None and tr_repl["kind"] == "debt_household_released",
          "debt1862: 改行遗留制子女为释放转换")
    check("改行遗留奴隶制" in tr_repl["label"] and "债户子女仍为自由民" in tr_repl["label"],
          "debt1862: 改行遗留制 label 说明子女仍自由")

    # 无禁止蓄奴的单纯废法：freed_from=law_repealed
    rep, tr_rep = LS.advance_identity(adult, debt, [], year=1858,
                                      gender="male", pop_type="slaves", age=26)
    check(rep["legal_status"] == "freed" and rep["freed_from"] == "law_repealed"
          and rep["freed_year"] == 1858, "debt1862: 单纯废债务法 -> freed_from=law_repealed")
    check(tr_rep["kind"] == "emancipated" and tr_rep["banned"] is False,
          "debt1862: 单纯废债务法 kind/banned")
    rep_child, tr_rep_child = LS.advance_identity(child, debt, [], year=1858,
                                                 gender="female", pop_type="slaves", age=22)
    check(rep_child["legal_status"] == "free" and rep_child["ever_enslaved"] is False
          and rep_child["household_debt_bonded"] is False
          and rep_child["household_debt_released_year"] == 1858,
          "debt1862: 单纯废债务法子女解除关系仍自由")
    check(tr_rep_child["kind"] == "debt_household_released",
          "debt1862: 单纯废债务法子女 kind")

    # 禁止蓄奴与债务法同刻在册：禁止蓄奴压倒债务法，债奴获释
    mix, tr_mix = LS.advance_identity(adult, debt, ["law_debt_slavery", "law_slavery_banned"],
                                      year=1862, gender="male", pop_type="slaves", age=30)
    check(mix["legal_status"] == "freed" and mix["freed_from"] == "law_slavery_banned"
          and tr_mix["banned"] is True, "debt1862: 禁止蓄奴与债务法并存时仍获释")


def test_hereditary_and_modes() -> None:
    for mode in ("legacy", "trade", "colonial"):
        law = MODE_LAWS[mode]
        base = ident([law], "slaves", newborn=True)

        freed, tr = LS.advance_identity(base, [law], ["law_slavery_banned"], year=1862,
                                        gender="male", pop_type="slaves", age=26)
        check(freed["legal_status"] == "freed" and freed["ever_enslaved"] is True
              and freed["enslaved_mode"] is None, f"hered: {mode}->禁止蓄奴获释")
        check(freed["freed_year"] == 1862 and freed["freed_from"] == "law_slavery_banned",
              f"hered: {mode}->禁止蓄奴 freed_from")
        check(freed["legal_origin"] == "freed" and freed["household_debt_bonded"] is False,
              f"hered: {mode}->禁止蓄奴 origin/bonded")
        check(tr is not None and tr["kind"] == "emancipated" and tr["prev_mode"] == mode
              and tr["new_mode"] is None and tr["banned"] is True,
              f"hered: {mode}->禁止蓄奴转换")
        check("禁止蓄奴" in tr["label"] and MODE_NAMES[mode] in tr["label"],
              f"hered: {mode}->禁止蓄奴 label")

        freed2, tr2 = LS.advance_identity(base, [law], [], year=1859,
                                          gender="female", pop_type="slaves", age=23)
        check(freed2["legal_status"] == "freed" and freed2["freed_from"] == "law_repealed"
              and tr2["kind"] == "emancipated" and tr2["banned"] is False,
              f"hered: {mode} 单纯废法获释")
        check("废止" in tr2["label"] and "获释" in tr2["label"],
              f"hered: {mode} 单纯废法 label")

        # 世袭制 -> 债务制：旧奴隶获释，不变成债奴
        to_debt, tr_d = LS.advance_identity(base, [law], ["law_debt_slavery"], year=1840,
                                            gender="male", pop_type="slaves", age=4)
        check(to_debt["legal_status"] == "freed" and to_debt["enslaved_mode"] is None,
              f"hered: {mode}->债务制 旧奴隶获释而非债奴")
        check(to_debt["freed_year"] == 1840 and to_debt["freed_from"] == "law_repealed"
              and to_debt["household_debt_bonded"] is False,
              f"hered: {mode}->债务制 释放字段")
        check(tr_d["kind"] == "emancipated" and tr_d["new_law_mode"] == "debt",
              f"hered: {mode}->债务制 转换字段")
        check(tr_d["label"] == "1840年：遗留奴隶制废止，改行债务奴隶制；原在册奴隶获释，身份转为自由民（freed）。"
              or "改行债务奴隶制" in tr_d["label"],
              f"hered: {mode}->债务制 label 有改行说明")

    # 世袭模式间切换：仍为奴隶，仅改 mode；kind=mode_changed
    pairs = [("legacy", "trade"), ("trade", "colonial"), ("colonial", "legacy")]
    for old, newm in pairs:
        base = ident([MODE_LAWS[old]], "slaves", newborn=True)
        n, tr = LS.advance_identity(base, [MODE_LAWS[old]], [MODE_LAWS[newm]], year=1840,
                                    gender="male", pop_type="slaves", age=4)
        check(n["legal_status"] == "enslaved" and n["enslaved_mode"] == newm,
              f"mode_changed: {old}->{newm} 仍为奴隶并更新 mode")
        check(n["ever_enslaved"] is True and n["freed_year"] is None
              and n["freed_from"] == "" and n["household_debt_bonded"] is False,
              f"mode_changed: {old}->{newm} 无获释/债户字段")
        check(tr is not None and tr["kind"] == "mode_changed"
              and tr["prev_status"] == "enslaved" and tr["new_status"] == "enslaved",
              f"mode_changed: {old}->{newm} 转换")
        check(tr["prev_mode"] == old and tr["new_mode"] == newm
              and tr["prev_law_mode"] == old and tr["new_law_mode"] == newm,
              f"mode_changed: {old}->{newm} 模式字段")
        check(MODE_NAMES[old] in tr["label"] and MODE_NAMES[newm] in tr["label"]
              and old in tr["label"] and newm in tr["label"],
              f"mode_changed: {old}->{newm} label")
        check(n["parent_enslaved_mode"] == old, f"mode_changed: {old}->{newm} 保留出生父辈标记")

    # 同制延续：无转换
    base = ident(["law_legacy_slavery"], "slaves", newborn=True)
    n, tr = LS.advance_identity(base, ["law_legacy_slavery"], ["law_legacy_slavery"],
                                year=1850, gender="male", pop_type="slaves", age=14)
    check(tr is None and n["legal_status"] == "enslaved" and n["enslaved_mode"] == "legacy",
          "hered: 同制延续无转换")
    # 禁止蓄奴压在遗留制之上：cur 同时含二者 -> 获释
    n, tr = LS.advance_identity(base, ["law_legacy_slavery"],
                                ["law_legacy_slavery", "law_slavery_banned"],
                                year=1862, gender="male", pop_type="slaves", age=26)
    check(n["legal_status"] == "freed" and tr["banned"] is True, "hered: 遗留制+禁止蓄奴仍获释")

    # 债奴在改行世袭制时不追溯为奴，直接获释
    adult = ident(["law_debt_slavery"], "slaves", newborn=False)
    n, tr = LS.advance_identity(adult, ["law_debt_slavery"], ["law_legacy_slavery"],
                                year=1848, gender="male", pop_type="slaves", age=30)
    check(n["legal_status"] == "freed" and n["enslaved_mode"] is None
          and n["ever_enslaved"] is True, "hered: 债奴->遗留制 获释而非在册")
    check(n["freed_from"] == "law_repealed" and n["freed_year"] == 1848
          and n["household_debt_bonded"] is False, "hered: 债奴->遗留制 释放字段")
    check(tr["kind"] == "emancipated" and tr["new_law_mode"] == "legacy",
          "hered: 债奴->遗留制 转换字段")

    # 获释者永不再被奴役（即使现行法恢复世袭制并重新行农奴制）
    freed = ident(["law_legacy_slavery"], "slaves", newborn=True)
    freed, _ = LS.advance_identity(freed, ["law_legacy_slavery"], ["law_slavery_banned"],
                                   year=1862, gender="male", pop_type="slaves", age=26)
    for cur in (["law_legacy_slavery"], ["law_legacy_slavery", "law_serfdom"],
                ["law_serfdom"], []):
        n2, t2 = LS.advance_identity(freed, ["law_slavery_banned"], cur, year=1870,
                                     gender="male", pop_type="peasants", age=34)
        check(n2["legal_status"] == "freed" and n2["enslaved_mode"] is None
              and n2["ever_enslaved"] is True and n2["freed_year"] == 1862
              and n2["freed_from"] == "law_slavery_banned", f"freed: 获释者保持 freed ({cur})")
        check(t2 is None, f"freed: 获释者无再奴役/再入农奴转换 ({cur})")
        check(LS.capabilities_for(n2, "law_womens_suffrage", gender="male")["vote"] is True,
              f"freed: 获释者能力按自由民处理 ({cur})")


def test_serfdom() -> None:
    free = ident([], "peasants", newborn=False)
    n, tr = LS.advance_identity(free, [], ["law_serfdom"], year=1836,
                                gender="female", pop_type="peasants", age=20)
    check(n["legal_status"] == "serf" and n["ever_enslaved"] is False
          and n["enslaved_mode"] is None, "serf: 自由农户入农奴")
    check(n["legal_origin"] == "serf" and n["freed_year"] is None
          and n["serf_freed_year"] is None, "serf: 入籍 origin/年份")
    check(tr is not None and tr["kind"] == "enserfed"
          and tr["prev_status"] == "free" and tr["new_status"] == "serf",
          "serf: enserfed 转换")
    check("农奴制颁行" in tr["label"] and "1836" in tr["label"], "serf: enserfed label")

    # 农奴制有效时，即使 pop_type 改变，在册农奴仍为农奴
    remain, tr_rem = LS.advance_identity(n, ["law_serfdom"], ["law_serfdom"], year=1837,
                                         gender="female", pop_type="clerks", age=21)
    check(remain["legal_status"] == "serf" and tr_rem is None,
          "serf: pop_type 改变不影响在册农奴")
    check(remain["ever_enslaved"] is False and remain["legal_origin"] == "serf",
          "serf: 在册农奴 ever/origin 不变")

    # 1843 农奴制废止 -> free，记 serf_freed_year / freed_from=law_serfdom_abolished
    freed, tr_f = LS.advance_identity(n, ["law_serfdom"], [], year=1843,
                                      gender="female", pop_type="clerks", age=27)
    check(freed["legal_status"] == "free" and freed["enslaved_mode"] is None,
          "serf: 农奴制废止转 free")
    check(freed["serf_freed_year"] == 1843
          and freed["freed_from"] == "law_serfdom_abolished", "serf: serf_freed_year/freed_from")
    check(freed["freed_year"] is None and freed["ever_enslaved"] is False,
          "serf: 农奴获释不写成奴隶获释")
    check(freed["household_debt_bonded"] is False
          and freed["legal_origin"] == "serf", "serf: 释放后无债户关系，保留农奴来源")
    check(tr_f is not None and tr_f["kind"] == "serf_emancipated"
          and tr_f["prev_status"] == "serf" and tr_f["new_status"] == "free",
          "serf: serf_emancipated 转换")
    check(tr_f["prev_mode"] is None and tr_f["new_mode"] is None
          and tr_f["serf_freed_year"] == 1843
          and tr_f["freed_from"] == "law_serfdom_abolished", "serf: 农奴释放转换字段")
    check("农奴制废止" in tr_f["label"] and "自由民" in tr_f["label"],
          "serf: 农奴释放 label")

    # 1843 组合：仅废农奴制，债务制仍在；三类人的身份各自正确
    debt_adult = ident(["law_debt_slavery", "law_serfdom"], "slaves", newborn=False)
    debt_child = ident(["law_debt_slavery", "law_serfdom"], "slaves", newborn=True)
    serf_n = ident(["law_debt_slavery", "law_serfdom"], "peasants")
    prev_both = ["law_debt_slavery", "law_serfdom"]
    cur_debt = ["law_debt_slavery"]
    a, t_a = LS.advance_identity(debt_adult, prev_both, cur_debt, year=1843,
                                 gender="male", pop_type="slaves", age=30)
    c, t_c = LS.advance_identity(debt_child, prev_both, cur_debt, year=1843,
                                 gender="male", pop_type="slaves", age=7)
    s, t_s = LS.advance_identity(serf_n, prev_both, cur_debt, year=1843,
                                 gender="male", pop_type="peasants", age=20)
    check(a["legal_status"] == "enslaved" and a["enslaved_mode"] == "debt"
          and a["household_debt_bonded"] is True and t_a is None,
          "serf: 1843 废农奴制不影响在册债奴")
    check(c["legal_status"] == "free" and c["ever_enslaved"] is False
          and c["household_debt_bonded"] is True and t_c is None,
          "serf: 1843 废农奴制不影响债户子女")
    check(s["legal_status"] == "free" and s["serf_freed_year"] == 1843
          and s["ever_enslaved"] is False and s["freed_year"] is None
          and t_s is not None and t_s["kind"] == "serf_emancipated",
          "serf: 1843 农奴获释但债务制仍在")

    # 非农户、无农奴法时不入籍；现行有蓄奴模式时不入农奴籍
    for pop in ("clerks", "laborers", "merchants"):
        x, t = LS.advance_identity(ident([], pop, newborn=False), [], ["law_serfdom"],
                                   year=1836, gender="male", pop_type=pop, age=30)
        check(x["legal_status"] == "free" and t is None, f"serf: 非农户 {pop} 不入农奴籍")
    x, t = LS.advance_identity(ident(["law_debt_slavery"], "peasants", newborn=False),
                               ["law_debt_slavery"], ["law_debt_slavery", "law_serfdom"],
                               year=1836, gender="male", pop_type="peasants", age=30)
    check(x["legal_status"] == "free" and t is None,
          "serf: 现行仍有蓄奴模式时自由农户不转农奴")

    # 已获释的前农奴不再被重新入籍（only if not already freed）
    x, t = LS.advance_identity(freed, [], ["law_serfdom"], year=1850,
                               gender="female", pop_type="peasants", age=34)
    check(x["legal_status"] == "free" and x["serf_freed_year"] == 1843 and t is None,
          "serf: 曾获释的前农奴不再入农奴籍")
    # 全新未曾获释的自由农户在重新行农奴法时会入籍
    x, t = LS.advance_identity(ident([], "peasants", newborn=False), [], ["law_serfdom"],
                               year=1850, gender="male", pop_type="peasants", age=20)
    check(x["legal_status"] == "serf" and t is not None and t["kind"] == "enserfed",
          "serf: 未曾获释的自由农户可入农奴籍")
    # pop_type 非农户的free-born 不入籍
    x, t = LS.advance_identity(ident([], "peasants", newborn=False), [], ["law_serfdom"],
                               year=1850, gender="male", pop_type="clerks", age=20)
    check(x["legal_status"] == "free" and t is None, "serf: 入籍时按当前 pop_type 判断")


def test_capabilities() -> None:
    free_i = {"legal_status": "free"}
    freed_i = {"legal_status": "freed"}

    for key in WOMEN_KEYS:
        c = LS.capabilities_for(free_i, key, gender="female")
        check(c == expected(WOMEN_TRUE[key]), f"caps: 女性 {key} 矩阵正确")
        check(set(c) == set(CAPS) and all(isinstance(v, bool) for v in c.values()),
              f"caps: {key} 返回恰好十项布尔")
        check("guardian_kind" not in c, f"caps: {key} 不含 guardian_kind")
        cm = LS.capabilities_for(free_i, key, gender="male")
        check(cm == expected(set(CAPS)), f"caps: 男性 {key} 全基线")
        cf = LS.capabilities_for(freed_i, key, gender="female")
        check(cf == expected(WOMEN_TRUE[key]), f"caps: freed 女性 {key} 与 free 同矩阵")
        cfr = LS.capabilities_for(freed_i, key, gender="male")
        check(cfr == expected(set(CAPS)), f"caps: freed 男性 {key} 全基线")
        ce_f = LS.capabilities_for({"legal_status": "enslaved"}, key, gender="female")
        ce_m = LS.capabilities_for({"legal_status": "enslaved"}, key, gender="male")
        check(ce_f == expected(ENSL_BASE) and ce_m == expected(ENSL_BASE),
              f"caps: 奴隶（女/男）{key} 仅 field/family")
        csm = LS.capabilities_for({"legal_status": "serf"}, key, gender="male")
        check(csm == expected(SERF_BASE), f"caps: 男性农奴 {key} 基线")
        csf = LS.capabilities_for({"legal_status": "serf"}, key, gender="female")
        check(csf == expected(SERF_BASE & WOMEN_TRUE[key]),
              f"caps: 女性农奴 {key} 为农奴基线∩妇女矩阵")

    # 农奴 + 受限妇女法的显著交集
    nr_serf = LS.capabilities_for({"legal_status": "serf"}, "law_no_womens_rights",
                                  gender="female")
    check(nr_serf["property"] is False and nr_serf["contract"] is False
          and nr_serf["finance"] is False and nr_serf["family_field_work"] is True
          and nr_serf["field_work"] is False, "caps: no_rights 女性农奴交集合")
    wp_serf = LS.capabilities_for({"legal_status": "serf"}, "law_women_in_the_workplace",
                                  gender="female")
    check(wp_serf["wage_work"] is False and wp_serf["independent_move"] is False
          and wp_serf["property"] is True and wp_serf["contract"] is True,
          "caps: workplace 女性农奴交集（仍无领薪/迁徙权）")
    check(LS.capabilities_for({"legal_status": "serf"}, "law_womens_suffrage",
                              gender="female")["vote"] is False,
          "caps: 女性农奴即使选举权法也不能投票")

    # 未知妇女法回退默认 no_rights；None 同理
    for unknown in ("nonsense", None, "", "不存在"):
        c = LS.capabilities_for(free_i, unknown, gender="female")
        check(c == expected(WOMEN_TRUE["law_no_womens_rights"]),
              f"caps: 未知妇女法 {unknown!r} 回退 no_rights")
        check(LS.women_profile(unknown)["law_key"] == "law_no_womens_rights",
              f"caps: women_profile 未知 {unknown!r} 回退默认")
    check(LS.capabilities_for(free_i, "law_womens_suffrage", gender="bogus")["vote"] is True,
          "caps: 非女性值走男性基线")
    check(LS.capabilities_for({"legal_status": "wat"}, "law_no_womens_rights",
                              gender="female")["family_field_work"] is True
          and LS.capabilities_for({"legal_status": "wat"}, "law_no_womens_rights",
                                  gender="female")["property"] is False,
          "caps: 未知身份按基线且女性仍受妇女矩阵")
    check(LS.capabilities_for({"legal_status": "wat"}, "law_no_womens_rights",
                              gender="male") == expected(set(CAPS)),
          "caps: 未知身份男性回退全基线")

    # 多档妇女法并存时取最高档
    check(LS.women_law_key(["law_no_womens_rights", "law_womens_suffrage"])
          == "law_womens_suffrage", "caps: 多档妇女法取最高档")
    check(LS.women_law_key(["law_women_in_the_fields", "law_women_own_property"])
          == "law_women_own_property", "caps: fields+own_property 取 own_property")
    check(LS.women_law_key(["law_women_in_the_workplace", "law_women_own_property"])
          == "law_women_in_the_workplace", "caps: workplace 高于 own_property")
    check(LS.women_law_key(None) == "law_no_womens_rights", "caps: 无妇女法默认 no_rights")
    check(LS.women_law_key("law_womens_suffrage") == "law_womens_suffrage",
          "caps: 单个字符串妇女法键")
    check(LS.women_profile("女性工作")["law_key"] == "law_women_in_the_workplace",
          "caps: women_profile 接受中文名")
    check(LS.women_profile("law_womens_suffrage")["capabilities"] == expected(set(CAPS)),
          "caps: women_profile 的 capabilities 与预期一致")

    # capabilities_for 不修改 identity
    mutable = {"legal_status": "serf", "extra": 1}
    before = copy.deepcopy(mutable)
    LS.capabilities_for(mutable, "law_no_womens_rights", gender="female",
                        marital_status="married", children=2)
    check(mutable == before, "caps: capabilities_for 不修改 identity")


def test_guardians() -> None:
    free_i = {"legal_status": "free"}
    freed_i = {"legal_status": "freed"}
    serf_i = {"legal_status": "serf"}
    ens_i = {"legal_status": "enslaved"}
    restricted = ("law_no_womens_rights", "law_women_in_the_fields")
    autonomous = ("law_women_own_property", "law_women_in_the_workplace",
                  "law_womens_suffrage")

    for w in restricted:
        check(LS.guardian_kind(free_i, w, gender="female") == "father",
              f"guardian: {w} 未婚女 -> father")
        check(LS.guardian_kind(free_i, w, gender="female", marital_status="married") == "husband",
              f"guardian: {w} 已婚女 -> husband")
        check(LS.guardian_kind(free_i, w, gender="female", marital_status="married",
                               children=3) == "husband", f"guardian: {w} 已婚有子仍 husband")
        check(LS.guardian_kind(free_i, w, gender="female", marital_status="widowed",
                               children=0) == "father", f"guardian: {w} 丧偶无子 -> father")
        check(LS.guardian_kind(free_i, w, gender="female", marital_status="widowed",
                               children=1) == "adult_son", f"guardian: {w} 丧偶有子 -> adult_son")
        check(LS.guardian_kind(free_i, w, gender="female", marital_status="widowed",
                               children=4) == "adult_son", f"guardian: {w} 丧偶多子 -> adult_son")
        check(LS.guardian_kind(free_i, w, gender="female", marital_status="single") == "father",
              f"guardian: {w} 未知婚姻 -> father")
        check(LS.guardian_kind(freed_i, w, gender="female", marital_status="married") == "husband",
              f"guardian: freed+{w} 已婚仍 husband")
        check(LS.guardian_kind(serf_i, w, gender="female", marital_status="married") == "husband",
              f"guardian: 女农奴+{w} 已婚 husband")
        check(LS.guardian_kind(serf_i, w, gender="female") == "father",
              f"guardian: 女农奴+{w} 未婚 father")
    for w in autonomous:
        for status, obj in (("free", free_i), ("freed", freed_i), ("serf", serf_i)):
            for marital, kids in (("unmarried", 0), ("married", 2), ("widowed", 0),
                                  ("widowed", 1)):
                check(LS.guardian_kind(obj, w, gender="female", marital_status=marital,
                                       children=kids) == "self",
                      f"guardian: {status}+{w} 女性 {marital}/{kids} -> self")
    for status, obj in (("free", free_i), ("freed", freed_i), ("serf", serf_i)):
        for w in (*restricted, *autonomous):
            check(LS.guardian_kind(obj, w, gender="male", marital_status="married",
                                   children=3) == "self", f"guardian: {status} 男性 {w} -> self")
    # 奴隶不论性别、婚姻、妇女法都是 owner
    for w in WOMEN_KEYS:
        for marital, kids in (("unmarried", 0), ("married", 2), ("widowed", 1)):
            check(LS.guardian_kind(ens_i, w, gender="female", marital_status=marital,
                                   children=kids) == "owner",
                  f"guardian: 女奴+{w} -> owner")
        check(LS.guardian_kind(ens_i, w, gender="male", marital_status="married",
                               children=2) == "owner", f"guardian: 男奴+{w} -> owner")
    # 未知妇女法回退法定监护
    check(LS.guardian_kind(free_i, "nonsense", gender="female", marital_status="married")
          == "husband", "guardian: 未知妇女法按法定监护 -> husband")
    check(LS.guardian_kind(free_i, None, gender="female") == "father",
          "guardian: 妇女法 None 按法定监护 -> father")
    check(LS.guardian_kind(freed_i, "nonsense", gender="female") == "father",
          "guardian: freed+未知妇女法 -> father")
    # children 参数宽容
    check(LS.guardian_kind(free_i, "law_no_womens_rights", gender="female",
                           marital_status="widowed", children="2") == "adult_son",
          "guardian: children 字符串数字")
    check(LS.guardian_kind(free_i, "law_no_womens_rights", gender="female",
                           marital_status="widowed", children=[1, 2]) == "adult_son",
          "guardian: children 列表")
    check(LS.guardian_kind(free_i, "law_no_womens_rights", gender="female",
                           marital_status="widowed", children=None) == "father",
          "guardian: children None")


def test_transition_contract_and_immutability() -> None:
    debt = ["law_debt_slavery"]
    cases = []
    # (name, input, prev_laws, cur_laws, year, pop_type, expected_kind)
    cases.append((
        "emancipated", ident(debt, "slaves", newborn=False), debt,
        ["law_slavery_banned"], 1862, "slaves", "emancipated"))
    cases.append((
        "debt_household_released", ident(debt, "slaves", newborn=True), debt,
        ["law_slavery_banned"], 1862, "slaves", "debt_household_released"))
    cases.append((
        "serf_emancipated", ident(["law_serfdom"], "peasants"), ["law_serfdom"],
        [], 1843, "peasants", "serf_emancipated"))
    cases.append((
        "enserfed", ident([], "peasants", newborn=False), [], ["law_serfdom"],
        1836, "peasants", "enserfed"))
    cases.append((
        "mode_changed", ident(["law_legacy_slavery"], "slaves"), ["law_legacy_slavery"],
        ["law_slave_trade"], 1840, "slaves", "mode_changed"))

    for name, inp, prev, cur, year, pop, kind in cases:
        inp["custom_marker"] = {"keep": [1, 2]}
        before = copy.deepcopy(inp)
        prev_before = copy.deepcopy(prev)
        cur_before = copy.deepcopy(cur)
        new, tr = LS.advance_identity(inp, prev, cur, year=year, gender="female",
                                      pop_type=pop, age=30)
        check(inp == before, f"transition {name}: 输入 identity 未被修改（含额外键）")
        check(prev == prev_before and cur == cur_before, f"transition {name}: laws 入参未被修改")
        check(new is not inp, f"transition {name}: 返回新 dict")
        check(new.get("custom_marker") == {"keep": [1, 2]},
              f"transition {name}: 保留未知额外键")
        check(tr is not None and tr["kind"] == kind, f"transition {name}: kind={kind}")
        check(all(k in tr for k in TRANSITION_FIELDS), f"transition {name}: 固定键齐全")
        check(isinstance(tr["label"], str) and tr["label"] and "{" not in tr["label"]
              and "}" not in tr["label"], f"transition {name}: label 已渲染")
        check(str(year) in tr["label"] and "年" in tr["label"],
              f"transition {name}: label 含年份")
        check(tr["year"] == year, f"transition {name}: year 字段")
        check(tr["prev_status"] in ("free", "freed", "enslaved", "serf")
              and tr["new_status"] in ("free", "freed", "enslaved", "serf"),
              f"transition {name}: 状态字段合法")
        new["legal_status"] = "MUTATED"
        check(inp["legal_status"] != "MUTATED", f"transition {name}: 修改返回值不影响输入")

    # 状态集合稳定：无转换时也返回新 dict，不修改输入
    base = ident(["law_legacy_slavery"], "slaves")
    before = copy.deepcopy(base)
    new, tr = LS.advance_identity(base, ["law_legacy_slavery"], ["law_legacy_slavery"],
                                  year=1850, gender="male", pop_type="slaves", age=14)
    check(tr is None and new is not base and base == before, "transition: 无转换时仍返回新 dict")
    check(tr is None or tr["kind"] in ("emancipated", "debt_household_released",
                                       "serf_emancipated", "enserfed", "mode_changed"),
          "transition: kind 在五类之内")

    # 未知状态不臆造转换
    u, tr_u = LS.advance_identity({"legal_status": "wat"}, [], ["law_legacy_slavery"],
                                  year=1840, gender="male", pop_type="slaves", age=30)
    check(u["legal_status"] == "wat" and tr_u is None, "transition: 未知状态保持且无转换")
    # None / 空输入防御
    z, tr_z = LS.advance_identity(None, None, None, year=1840, gender="male",
                                  pop_type="", age=0)
    check(z["legal_status"] == "free" and tr_z is None, "transition: None 身份防御为自由民")
    # year 可为 None：label 使用「本年」
    n, tr_n = LS.advance_identity(ident(debt, "slaves", newborn=True), debt,
                                  ["law_slavery_banned"], year=None,
                                  gender="female", pop_type="slaves", age=20)
    check(tr_n["year"] is None and "本年" in tr_n["label"],
          "transition: year=None 时 label 用「本年」")


def test_context_lines() -> None:
    def validate(lines, label):
        check(isinstance(lines, list) and 1 <= len(lines) <= 3,
              f"context {label}: 返回 1–3 行")
        for i, line in enumerate(lines):
            check(isinstance(line, str) and line.startswith("- "),
                  f"context {label}[{i}]: 以 '- ' 开头")
            check(len(line) <= 160, f"context {label}[{i}]: 长度 <=160（实际 {len(line)}）")
            check(not no_forbidden(line), f"context {label}[{i}]: 无负面提示词/奴隶月入字样")
            check("{" not in line and "}" not in line, f"context {label}[{i}]: 无未渲染占位")
        check(len(lines) == 3, f"context {label}: 固定三行")

    # 当前债务制 + 农奴制 + 法定监护
    lines = LS.legal_context_lines(["law_debt_slavery", "law_serfdom"],
                                   "law_no_womens_rights", year=1836)
    validate(lines, "1836")
    check("债务奴隶制" in lines[0] and "不世袭" in lines[0]
          and "子女" in lines[0] and "自由民" in lines[0]
          and "不入奴籍" in lines[0] and "无薪" in lines[0],
          "context 1836: 债务制说明不世袭、子女自由、不入奴籍、无薪")
    check("农奴制" in lines[1] and "serf" in lines[1] and "peasants" in lines[1],
          "context 1836: 农奴制事实")
    check("法定监护" in lines[2] and "无独立财产权" in lines[2]
          and "家内田作" in lines[2], "context 1836: 法定监护事实")
    check(all("法改" not in x for x in lines), "context 1836: 无变动不写「法改」")

    # 1862 债务制 -> 禁止蓄奴
    lines = LS.legal_context_lines(["law_slavery_banned"], "law_no_womens_rights",
                                   prev_laws=["law_debt_slavery"], year=1862)
    validate(lines, "1862 debt->ban")
    check("1862年法改" in lines[0] and "禁止蓄奴" in lines[0]
          and "现行法律为《禁止蓄奴》" in lines[0], "context 1862: 明确现行禁止蓄奴")
    check("债务奴隶制" in lines[0] and "不世袭" in lines[0]
          and "子女" in lines[0] and "自由民" in lines[0] and "freed" in lines[0]
          and "在册债奴" in lines[0] and "转为自由民" in lines[0],
          "context 1862: 债务制不世袭、债户子女自由、在册债奴获释")
    check("法改" not in lines[1] and "法改" not in lines[2],
          "context 1862: 未变制度不写「法改」")

    # 1843 仅废农奴制：不能误报债务制被废
    lines = LS.legal_context_lines(["law_debt_slavery"], "law_no_womens_rights",
                                   prev_laws=["law_debt_slavery", "law_serfdom"], year=1843)
    validate(lines, "1843 serf repeal")
    check("1843年法改" in lines[1] and "农奴制废止" in lines[1]
          and "自由民" in lines[1] and "农奴" in lines[1], "context 1843: 农奴制废止行")
    check("法改" not in lines[0] and "现行蓄奴法为债务奴隶制" in lines[0],
          "context 1843: 蓄奴法未变，不误报法改")
    check("法改" not in lines[2], "context 1843: 妇女法未变，不误报法改")

    # 无变动年份
    same = ["law_debt_slavery", "law_serfdom"]
    lines = LS.legal_context_lines(same, "law_no_womens_rights", prev_laws=same, year=1857)
    validate(lines, "1857 unchanged")
    check(all("法改" not in x for x in lines), "context 1857: 无变动不写「法改」")

    # 禁止蓄奴 + 妇女选举权
    lines = LS.legal_context_lines(["law_slavery_banned"], "law_womens_suffrage")
    validate(lines, "banned+suffrage")
    check("禁止蓄奴" in lines[0] and "现行法律为《禁止蓄奴》" in lines[0],
          "context banned: 现行禁止蓄奴")
    check("妇女选举权" in lines[2] and "投票" in lines[2] and "公职" in lines[2],
          "context suffrage: 妇女选举权事实")

    # 无蓄奴法、无农奴法、法定监护
    lines = LS.legal_context_lines([], "law_no_womens_rights")
    validate(lines, "none")
    check("未设蓄奴制度" in lines[0] and "未行农奴制" in lines[1]
          and "法定监护" in lines[2], "context none: 现行各制度事实")
    check(all("法改" not in x for x in lines), "context none: 无变动不写「法改」")

    # 显式 enacted/repealed（未给 prev_laws）反推上一年
    lines = LS.legal_context_lines(["law_slavery_banned"], "law_no_womens_rights",
                                   enacted=["law_slavery_banned"], repealed=["law_debt_slavery"],
                                   year=1862)
    validate(lines, "explicit debt->ban")
    check("1862年法改" in lines[0] and "债务奴隶制" in lines[0]
          and "禁止蓄奴" in lines[0] and "不世袭" in lines[0] and "freed" in lines[0],
          "context explicit: enacted/repealed 推断债务制->禁止蓄奴")
    lines = LS.legal_context_lines(["law_serfdom"], "law_no_womens_rights",
                                   enacted=["law_serfdom"], year=1836)
    validate(lines, "explicit serf enacted")
    check("1836年法改" in lines[1] and "农奴制颁行" in lines[1],
          "context explicit: enacted 农奴法")
    lines = LS.legal_context_lines([], "law_no_womens_rights",
                                   repealed=["law_serfdom"], year=1843)
    validate(lines, "explicit serf repealed")
    check("1843年法改" in lines[1] and "农奴制废止" in lines[1],
          "context explicit: repealed 农奴法")
    # 单独字符串 enacted/repealed 也能工作
    lines = LS.legal_context_lines("law_slavery_banned", "law_no_womens_rights",
                                   enacted="law_slavery_banned", repealed="law_debt_slavery",
                                   year=1862)
    check("1862年法改" in lines[0] and "债务奴隶制" in lines[0],
          "context explicit: 单个字符串 enacted/repealed")

    # 妇女法变动：prev/current laws 带妇女法键 -> 报妇女法改
    lines = LS.legal_context_lines(["law_womens_suffrage"], "law_womens_suffrage",
                                   prev_laws=["law_no_womens_rights"], year=1862)
    validate(lines, "women change")
    check("1862年法改" in lines[2] and "妇女法由「法定监护」改为「妇女选举权」" in lines[2]
          and "投票" in lines[2], "context women: 妇女法改行行")
    check(all("法改" not in lines[0] for _ in [0]), "context women: 蓄奴法未变不误报")
    # 妇女法由 women_law 单独维护（不在 active_laws/prev_laws 内）：不误报
    lines = LS.legal_context_lines(["law_debt_slavery"], "law_womens_suffrage",
                                   prev_laws=["law_debt_slavery"], year=1850)
    validate(lines, "women separate")
    check("妇女选举权" in lines[2] and "法改" not in lines[2],
          "context women: 妇女法单独传参时不误报法改")
    # 显式 enacted 妇女法键（active_laws/prev_laws 都不含）时报告变动
    lines = LS.legal_context_lines(["law_debt_slavery"], "law_womens_suffrage",
                                   enacted=["law_womens_suffrage"],
                                   repealed=["law_no_womens_rights"], year=1862)
    validate(lines, "women explicit change")
    check("1862年法改" in lines[2] and "妇女法由「法定监护」改为「妇女选举权」" in lines[2],
          "context women: 显式 enacted/repealed 妇女法变动")

    # 覆盖所有现行制度 x 妇女法档位：行数、长度、禁用词
    for cur in ([], ["law_legacy_slavery"], ["law_slave_trade"],
                ["law_colonial_slavery"], ["law_debt_slavery"],
                ["law_slavery_banned"], ["law_serfdom"],
                ["law_slavery_banned", "law_debt_slavery"]):
        for w in WOMEN_KEYS:
            validate(LS.legal_context_lines(cur, w, year=1850), f"audit {cur}/{w}")

    # 覆盖所有制度转换（含年份与无年份）：不崩、不超长、不出现禁用词
    states = {
        "none": [], "legacy": ["law_legacy_slavery"], "trade": ["law_slave_trade"],
        "colonial": ["law_colonial_slavery"], "debt": ["law_debt_slavery"],
        "banned": ["law_slavery_banned"],
        "debt+ban": ["law_debt_slavery", "law_slavery_banned"],
    }
    max_len = 0
    for pname, plaws in states.items():
        for cname, claws in states.items():
            for w in ("law_no_womens_rights", "law_womens_suffrage"):
                lines = LS.legal_context_lines(claws, w, prev_laws=plaws, year=1862)
                max_len = max(max_len, max(len(x) for x in lines))
                check(len(lines) == 3 and all(x.startswith("- ") and len(x) <= 160 for x in lines),
                      f"context matrix {pname}->{cname}: 行数/前缀/长度")
                check(all(not no_forbidden(x) for x in lines),
                      f"context matrix {pname}->{cname}: 无禁用词")
    check(max_len <= 160, f"context matrix: 最长行 {max_len} <=160")
    # 无年份时变动行用「本年法改：」
    lines = LS.legal_context_lines(["law_slavery_banned"], "law_no_womens_rights",
                                   prev_laws=["law_debt_slavery"])
    check("本年法改" in lines[0], "context: year=None 时用「本年法改：」")


def test_labels_and_defensive() -> None:
    check(LS.status_label("free") == "自由民", "label: free")
    check(LS.status_label("freed") == "获释自由民", "label: freed")
    check(LS.status_label("enslaved") == "奴隶", "label: enslaved")
    check(LS.status_label("serf") == "农奴", "label: serf")
    check(LS.status_label("wat") == "未知身份", "label: 未知字符串")
    check(LS.status_label(None) == "未知身份", "label: None")
    check(LS.status_label("") == "未知身份", "label: 空字符串")

    # 宽容输入不崩
    c = LS.capabilities_for(None, None, gender=None, marital_status=None, children=None)
    check(set(c) == set(CAPS) and c["family_field_work"] is True,
          "defensive: capabilities_for(None) 可运行")
    check(LS.guardian_kind(None, None, gender=None) == "self",
          "defensive: guardian_kind(None) 默认男性规则 self")
    check(LS.guardian_kind(None, "law_no_womens_rights", gender="female") == "father",
          "defensive: guardian_kind(None 身份, 女性) 按自由民")
    check(LS.women_law_key(["law_women_in_the_fields"]) == "law_women_in_the_fields",
          "defensive: women_law_key 单档")
    check(LS.women_law_key(["bogus"]) == "law_no_womens_rights",
          "defensive: women_law_key 未知回退")
    check(LS.slavery_info("bogus")["name"] == "无蓄奴法",
          "defensive: slavery_info 未知回退无蓄奴法")
    # 字符串身份 / 空映射
    n, tr = LS.advance_identity("serf", ["law_serfdom"], [], year=1843,
                                gender="female", pop_type="peasants", age=20)
    check(n["legal_status"] == "free" and n["serf_freed_year"] == 1843,
          "defensive: 字符串身份 serf 可推进")
    # 额外字段保留
    n, tr = LS.advance_identity({"legal_status": "free", "custom": [1, 2]}, [], [],
                                year=1850, gender="male", pop_type="clerks", age=20)
    check(n["custom"] == [1, 2], "defensive: 未知字段保留")

    # 标签里的禁用词检查
    samples = [
        LS.slavery_summary(["law_debt_slavery"]),
        LS.slavery_summary(["law_slavery_banned"]),
        LS.women_profile("law_womens_suffrage")["summary"],
        LS.women_profile("law_no_womens_rights")["summary"],
    ]
    for text in samples:
        check(not no_forbidden(text), f"defensive: 文本无负面提示词（{text[:12]}…）")


def test_article_slavery_helpers() -> None:
    # 1. 无蓄奴无农奴时返回空（零噪音）
    check(LS.slavery_article_facts(["law_slavery_banned"]) == [],
          "article: 禁止蓄奴常年零输出")
    check(LS.slavery_article_facts(["law_tenant_farmers"]) == [],
          "article: 自由雇佣无农奴常年零输出")

    # 2. 1836 大南：债务奴隶制 + 农奴制并存，纯中文零英文代码词
    f36 = LS.slavery_article_facts(["law_debt_slavery", "law_serfdom"], year=1836)
    txt36 = "\n".join(f36)
    check(len(f36) == 2, f"article 1836: 期望2行，实际 {len(f36)}")
    check("债务奴隶制" in txt36 and "不世袭" in txt36 and "农奴制" in txt36,
          "article 1836: 含债奴不世袭与农奴分属两套制度")
    for bad in ("freed", "serf", "peasants", "enslaved"):
        check(bad not in txt36, f"article 1836: 不含英文代码词 {bad}")

    # 3. 1843 大南：废农奴制改佃农，蓄奴法组仍行债务奴隶制（不出现“在册在册债奴”）
    f43 = LS.slavery_article_facts(
        ["law_debt_slavery", "law_tenant_farmers"],
        enacted=["law_tenant_farmers"], repealed=["law_serfdom"], year=1843,
    )
    txt43 = "\n".join(f43)
    check("废止农奴制" in txt43 and "蓄奴法组仍行债务奴隶制" in txt43,
          "article 1843: 明确区分废农奴与债奴延续")
    check("在册在册" not in txt43, "article 1843: 不出现叠字在册在册")

    # 4. 1862 大南：颁禁止蓄奴废债务奴隶制
    f62 = LS.slavery_article_facts(
        ["law_slavery_banned", "law_tenant_farmers"],
        enacted=["law_slavery_banned"], repealed=["law_debt_slavery"], year=1862,
    )
    txt62 = "\n".join(f62)
    check("禁止蓄奴" in txt62 and "废止债务奴隶制" in txt62 and "freed" not in txt62,
          "article 1862: 纯中文废债奴声明")

    # 5. 个体称谓、身份口径、账本注记、刑事判决分化
    check(LS.slavery_role_label(["law_debt_slavery"]) == "在册债奴", "role_label debt")
    check(LS.slavery_role_label(["law_legacy_slavery"]) == "在册奴隶", "role_label legacy")
    check(LS.slavery_role_label(["law_colonial_slavery"], incorporation=0.0) == "殖民地在册奴隶",
          "role_label colonial")
    pn = LS.slavery_pop_note("slaves", ["law_debt_slavery"], pms_zh=["农奴制"])
    check(pn is not None and "在册债奴" in pn and "分属两套口径" in pn, "pop_note debt+serfdom pm")
    check(LS.slavery_pop_note("laborers", ["law_debt_slavery"]) is None, "pop_note non-slave None")
    bn = LS.slavery_budget_note("slaves", ["law_debt_slavery"])
    check(bn is not None and "债主" in bn and "现金" in bn, "budget_note debt")
    cs_debt = LS.slavery_crime_sentence(["law_debt_slavery"])
    cs_leg = LS.slavery_crime_sentence(["law_legacy_slavery"])
    check(cs_debt is not None and "债主" in cs_debt and "体罚" not in cs_debt, "crime_sentence debt")
    check(cs_leg is not None and "主人" in cs_leg and "体罚" in cs_leg, "crime_sentence legacy")
    check(LS.slavery_crime_sentence(["law_slavery_banned"]) is None, "crime_sentence banned None")


def main() -> int:
    tests = [
        ("01 profile data & caching", test_profiles),
        ("02 slavery modes & banned override", test_modes_and_ban),
        ("03 initial identity", test_initial_identity),
        ("04 1862 debt -> ban transition", test_debt_1862),
        ("05 hereditary, mode changes & freed permanence", test_hereditary_and_modes),
        ("06 serfdom enact/repeal", test_serfdom),
        ("07 capabilities & women-law matrices", test_capabilities),
        ("08 guardians", test_guardians),
        ("09 transition contract & immutability", test_transition_contract_and_immutability),
        ("10 legal context lines", test_context_lines),
        ("11 labels & defensive inputs", test_labels_and_defensive),
        ("12 article slavery helpers", test_article_slavery_helpers),
    ]
    for name, fn in tests:
        run_group(name, fn)

    print()
    if FAILURES:
        print(f"FAILED: {len(FAILURES)} failure(s) / {CHECKS} checks / {GROUPS} groups")
        for msg in FAILURES:
            print(f"  - {msg}")
        return 1
    print(f"PASS all {CHECKS} checks in {GROUPS} groups")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
