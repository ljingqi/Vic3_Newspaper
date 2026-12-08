#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
维多利亚3 存档直读分支 (journal_save.py)
===========================================
不依赖 debug_log, 直接用 Rakaly melter 熔化 .v3 存档, 提取**精确**数据
(GDP / 生活水平 / 识字率 / 人口 / 法律 / 统治者 / 首都), 并复用
journal.py 的分板块报纸生成管线。

依赖:
  - rakaly.exe  (https://github.com/rakaly/cli/releases, 解压到
                <项目目录>/tools/rakaly.exe)
  - python -m pip install ijson

用法:
  python journal_save.py check             检测存档格式与 rakaly 是否就绪
  python journal_save.py melt              熔化最新存档 → tools/melt.json (缓存)
  python journal_save.py sniff             从熔化结果提取玩家国家精确数据
  python journal_save.py newspaper <年份>  用存档数据生成一份报纸 (复用 journal.py)
  python journal_save.py magazine <年份>   用存档数据生成一份杂志 (magazine.py)
  python journal_save.py watch             监控 autosave, 每年生成报纸
  python journal_save.py continue          续传: 沿用该国家最新文件夹(海地→海地2),
                                           停止后重启不再新建文件夹; 缺当年报纸则先补生成
  python journal_save.py build-loc         重建本地化缓存 data/localization_zh.json
                                           (游戏升级/启停 Mod 后运行 重建本地化表.bat)
  python journal_save.py loc-status        只读查看本地化缓存是否与当前游戏/playset 一致
"""
import hashlib
import io
import json
import math
import os
import random
import re
import subprocess
import sys
import threading
import time
import zipfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from currency import (currency_unit, format_money, currency_system_text,
                      FX_ANCHOR, FX_ANCHOR_TAG, CURRENCY_GROUPS,
                      DEFAULT_CURRENCY)
import journal as _journal
from movement_slogans import (
    format_movement_slogan_line as _format_movement_slogan_line,
    movement_phrase as _movement_phrase,
)

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

# 目录设定全部来自 config.json (见 journal.DEFAULT_CONFIG / load_config),
# 导入期读取一次; 修改 config.json 后重启生效。
_CFG_PATHS = _journal.load_config()

TOOLS_DIR = _CFG_PATHS["tools_dir"]
RAKALY = os.path.join(TOOLS_DIR, "rakaly.exe")
MELT_CACHE = os.path.join(TOOLS_DIR, "melt.json")
MELT_LOCK_PATH = os.path.join(TOOLS_DIR, "melt.lock")
SAVE_DIR = _CFG_PATHS["save_dir"]

try:
    import msvcrt
except ImportError:  # 非 Windows 环境降级为无锁
    msvcrt = None

class _MeltLock:
    """跨进程互斥锁: 熔化/读取 melt.json 前获取, 防止多终端并发读写同一缓存
    导致读到半写文件 (states.database 缺失 → 全州「未知州」)。

    Windows 用 msvcrt.locking (阻塞等待, 最多约 10 秒), 其它平台降级为无操作。
    """

    def __init__(self):
        self._f = None

    def __enter__(self):
        try:
            self._f = open(MELT_LOCK_PATH, "a+b")
            if msvcrt is not None:
                self._f.seek(0)
                msvcrt.locking(self._f.fileno(), msvcrt.LK_LOCK, 1)
        except OSError:
            pass  # 锁不可用时降级继续, 完整性校验仍会兜底
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            if self._f is not None:
                if msvcrt is not None:
                    self._f.seek(0)
                    msvcrt.locking(self._f.fileno(), msvcrt.LK_UNLCK, 1)
                self._f.close()
        except OSError:
            pass
        self._f = None
        return False


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

def _skip_string(data, j):
    """跳过 JSON 字符串, 返回字符串结束后的位置。"""
    j += 1
    n = len(data)
    while True:
        q = data.find(b'"', j, n)
        if q < 0:
            return n
        bs = 0
        k = q - 1
        while k >= j and data[k] == 0x5c:
            bs += 1
            k -= 1
        if bs % 2 == 0:
            return q + 1
        j = q + 1

def extract_json_object(data, open_brace_idx):
    """从 '{' 起匹配完整 JSON 对象, 返回 (bytes, end_idx)。"""
    end = _object_end(data, open_brace_idx)
    if end <= open_brace_idx + 1:
        return None, len(data)
    return data[open_brace_idx:end], end

def _object_end(data, brace_idx):
    """只计算 '{' 起完整 JSON 对象的结束位置 (不复制数据)。"""
    depth = 0
    j = brace_idx
    n = len(data)
    while True:
        lb = data.find(b'{', j, n)
        rb = data.find(b'}', j, n)
        q = data.find(b'"', j, n)
        cand = [x for x in (lb, rb, q) if x >= 0]
        if not cand:
            return n
        nxt = min(cand)
        c = data[nxt]
        if c == 0x22:
            j = _skip_string(data, nxt)
            continue
        if c == 0x7b:
            depth += 1
        else:
            depth -= 1
            if depth == 0:
                return nxt + 1
        j = nxt + 1

def find_latest_v3():
    if not os.path.isdir(SAVE_DIR):
        return None
    v3s = [os.path.join(SAVE_DIR, f) for f in os.listdir(SAVE_DIR) if f.endswith(".v3")]
    return max(v3s, key=os.path.getmtime) if v3s else None

# ---------------------------------------------------------------------------
# Rakaly 熔化
# ---------------------------------------------------------------------------

def melt_with_rakaly(v3_path, force=False):
    """用 rakaly 把二进制存档熔化为 JSON, 缓存到 MELT_CACHE。"""
    if not os.path.exists(RAKALY):
        return None, f"未找到 {RAKALY}, 请下载 rakaly-cli 并解压"
    if os.path.exists(MELT_CACHE) and not force:
        return MELT_CACHE, None
    print(f"熔化存档: {v3_path}")
    # 重写熔件前解除 mmap, Windows 下被映射的文件无法截断
    _close_melt_view()
    with open(MELT_CACHE, "wb") as out:
        try:
            proc = subprocess.run([RAKALY, "json", v3_path], stdout=out,
                                  stderr=subprocess.PIPE, timeout=600)
        except FileNotFoundError:
            return None, f"无法执行 {RAKALY}"
    if proc.returncode != 0:
        return None, proc.stderr.decode("utf-8", "replace")[:300]
    print(f"熔化完成: {MELT_CACHE} ({os.path.getsize(MELT_CACHE)/1e6:.0f} MB)")
    return MELT_CACHE, None

# ---------------------------------------------------------------------------
# 国家名映射 (游戏本地化 → TAG)
# ---------------------------------------------------------------------------

GAME_DIR = _CFG_PATHS.get("game_dir") or ""
WORKSHOP_DIR = _CFG_PATHS.get("workshop_dir") or ""
GAME_LOCALIZATION = (os.path.join(GAME_DIR, "game", "localization", "simp_chinese")
                     if GAME_DIR else "")
GOVERNMENT_TYPES_DIR = (os.path.join(GAME_DIR, "game", "common", "government_types")
                        if GAME_DIR else "")
CHARACTER_TEMPLATES_DIR = (os.path.join(GAME_DIR, "game", "common", "character_templates")
                           if GAME_DIR else "")
PARTIES_DIR = os.path.join(GAME_DIR, "game", "common", "parties") if GAME_DIR else ""
SOCIAL_CLASSES_DIR = (os.path.join(GAME_DIR, "game", "common", "social_classes")
                      if GAME_DIR else "")
COUNTRY_DEFINITIONS_DIR = (os.path.join(GAME_DIR, "game", "common",
                                        "country_definitions")
                           if GAME_DIR else "")
MAP_EDITOR_STATUS = (os.path.join(GAME_DIR, "game", "tools", "mapeditor",
                                  "map_editor_status.txt") if GAME_DIR else "")
STATE_REGIONS_DIR = os.path.join(GAME_DIR, "game", "map_data", "state_regions") if GAME_DIR else ""

_NAME_CACHE = None
_LOC_ALL = None
LOC_CACHE_PATH = os.path.join(SCRIPT_DIR, "data", "localization_zh.json")
LOC_CACHE_SCHEMA = 1
_LOC_CACHE_LOCK = threading.Lock()
_LOC_FP_CACHE = None
_LOC_PLACEHOLDER_RE = re.compile(r"\$[A-Za-z_][A-Za-z_0-9-]*\$")
_PROVINCE_ID_BY_COLOR = None
_REGION_HUB_KEYS = None
_PROVINCE_HUB_TYPES = None
# 特许公司名映射缓存: {"key": (id(data), len(data)), "map": {公司id: 显示名}}
_COMPANY_NAMES_CACHE = {"key": None, "map": {}}

def _loc_roots():
    """本地化来源根目录 (游戏 → 启用 mod, playset 顺序)。

    游戏根是 <GAME_DIR>/game (其下有 localization/); mod 根是 mod 目录本身。
    读不到启用 playset 时退回扫描已安装 mod, 与旧行为一致。
    """
    roots = []
    if GAME_DIR:
        roots.append(("game", os.path.join(GAME_DIR, "game")))
    enabled = _enabled_mod_dirs()
    if enabled:
        for i, base in enumerate(enabled):
            roots.append((f"mod{i}", base))
        return roots
    for i, base in enumerate((WORKSHOP_DIR,
                              os.path.join(_CFG_PATHS["v3_user_dir"], "mod"))):
        if not os.path.isdir(base):
            continue
        for d in sorted(os.listdir(base)):
            p = os.path.join(base, d)
            if os.path.isdir(os.path.join(p, "localization")):
                roots.append((f"all{i}_{d}", p))
    return roots


def _loc_lang_dirs(root, lang):
    """一个根目录下某语言的本地化目录, 按加载顺序:
    localization/<lang> (增补) → localization/replace/<lang> (覆盖)。"""
    out = []
    for sub in ("", "replace"):
        p = (os.path.join(root, "localization", sub, lang) if sub
             else os.path.join(root, "localization", lang))
        if os.path.isdir(p):
            out.append(p)
    return out


def _loc_signature(root, lang):
    """一个根目录某语言的来源签名: [文件数, 总字节, 最新 mtime_ns]。"""
    n = 0
    size = 0
    newest = 0
    for d in _loc_lang_dirs(root, lang):
        for dp, _dn, fns in os.walk(d):
            for fn in sorted(fns):
                if not fn.endswith(".yml"):
                    continue
                try:
                    st = os.stat(os.path.join(dp, fn))
                except OSError:
                    continue
                n += 1
                size += int(st.st_size)
                newest = max(newest, int(st.st_mtime_ns))
    return [n, size, newest]


def _loc_dirs():
    """本地化目录列表: 游戏原版 + 当前 playset 已启用的 mod (mod 覆盖原版)。

    只读取 content_load.json 里的 enabledMods, 避免把已安装但未启用的 mod
    (例如 Divergences CN) 的本地化混入, 导致国名与游戏内不一致。
    """
    dirs = []
    for _name, root in _loc_roots():
        dirs.extend(_loc_lang_dirs(root, "simp_chinese"))
    return dirs


def _enabled_mod_dirs():
    """读取启动器当前 playset 的 enabledMods → 已启用 mod 根目录列表。"""
    doc_root = _CFG_PATHS["v3_user_dir"]
    content = os.path.join(doc_root, "content_load.json")
    dirs = []
    try:
        with open(content, encoding="utf-8") as fp:
            obj = json.load(fp)
        for mod in (obj.get("enabledMods") or []):
            p = mod.get("path") if isinstance(mod, dict) else None
            if not p:
                continue
            p = os.path.normpath(p)
            if not os.path.isabs(p):
                p = os.path.join(doc_root, p)
            dirs.append(p)
    except Exception:
        pass
    return dirs


def _loc_fingerprint():
    """当前游戏与 playset 的本地化来源指纹 (进程内缓存)。"""
    global _LOC_FP_CACHE
    if _LOC_FP_CACHE is not None:
        return _LOC_FP_CACHE
    roots = _loc_roots()
    detail = {
        "lang": "simp_chinese",
        "fallback_lang": "english",
        "roots": [[name, path,
                   _loc_signature(path, "simp_chinese"),
                   _loc_signature(path, "english")]
                  for name, path in roots],
    }
    blob = json.dumps(detail, ensure_ascii=False, sort_keys=True)
    _LOC_FP_CACHE = {
        "hash": hashlib.sha1(blob.encode("utf-8")).hexdigest(),
        "roots": detail["roots"],
        "mods": [path for name, path in roots if name != "game"],
        "game": (roots[0][1] if roots else ""),
    }
    return _LOC_FP_CACHE


def _loc_parse_yml(path):
    out = {}
    try:
        with open(path, encoding="utf-8-sig", errors="replace") as fp:
            for line in fp:
                s = line.strip()
                if not s or s.startswith("#") or s.startswith("l_"):
                    continue
                m = re.match(r'^([^:#\s][^:]*?):(?:\d+)?\s*"(.*)"\s*(?:#.*)?$', s)
                if m:
                    out[m.group(1).strip()] = (
                        m.group(2).replace(r"\\", "\\").replace(r"\"", '"'))
    except Exception:
        pass
    return out


def _build_loc_table():
    """扫描游戏+启用 mod 的 english 与 simp_chinese → ({key: 中文}, 指纹)。

    语言外层、根目录内层: 任意根的中文覆盖任意根的英文; 同语言内 mod 覆盖原版。
    同时扫描 localization/<lang> 与 localization/replace/<lang>。
    """
    table = {}
    for lang in ("english", "simp_chinese"):
        for _name, root in _loc_roots():
            for d in _loc_lang_dirs(root, lang):
                for dp, _dn, fns in os.walk(d):
                    for fn in sorted(fns):
                        if not fn.endswith(".yml"):
                            continue
                        table.update(_loc_parse_yml(os.path.join(dp, fn)))
    return table, _loc_fingerprint()


def _read_loc_cache():
    """读取缓存; 返回 (table, fingerprint) 或 None。"""
    try:
        with open(LOC_CACHE_PATH, encoding="utf-8") as fp:
            data = json.load(fp)
        table = data.get("table")
        if data.get("schema") != LOC_CACHE_SCHEMA or not isinstance(table, dict):
            return None
        return table, data.get("fingerprint") or {}
    except Exception:
        return None


def _save_loc_cache(table, fingerprint):
    """原子写入本地化缓存。"""
    try:
        os.makedirs(os.path.dirname(LOC_CACHE_PATH), exist_ok=True)
        tmp = LOC_CACHE_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fp:
            json.dump({
                "schema": LOC_CACHE_SCHEMA,
                "lang": "simp_chinese",
                "fallback_lang": "english",
                "keys": len(table),
                "built_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "fingerprint": fingerprint,
                "table": table,
            }, fp, ensure_ascii=False)
        os.replace(tmp, LOC_CACHE_PATH)
        return True
    except Exception as e:
        print(f"写入本地化缓存失败: {e}")
        return False


def _load_loc_all():
    """加载本地化 → {key: 中文} (英文回退)。

    优先读 data/localization_zh.json; 指纹不符时沿用旧表并提示手动重建。
    缓存缺失时不自动落盘, 仅本轮现场扫描 (与旧行为兼容) 并提示运行 bat。
    """
    global _LOC_ALL
    if _LOC_ALL is not None:
        return _LOC_ALL
    with _LOC_CACHE_LOCK:
        if _LOC_ALL is not None:
            return _LOC_ALL
        cached = _read_loc_cache()
        fp = _loc_fingerprint()
        if cached:
            table, old_fp = cached
            if (old_fp or {}).get("hash") == (fp or {}).get("hash"):
                _LOC_ALL = table
            else:
                print("[localization] 本地化来源已变化, 本轮沿用旧缓存; "
                      "请运行 重建本地化表.bat (或 python journal_save.py build-loc)。")
                _LOC_ALL = table
            return _LOC_ALL
        table, _fp = _build_loc_table()
        print("[localization] 未找到缓存, 本轮现场扫描; "
              "建议运行 重建本地化表.bat (或 python journal_save.py build-loc) 生成缓存。")
        _LOC_ALL = table
        return _LOC_ALL

def _clean_loc_name(value, loc=None):
    """清理本地化名: 解析 $KEY$ 引用并去掉运行时占位符($NAME$/$ADJECTIVE$ 等)。
    例: '卡洛斯派$NAME$' → '卡洛斯派'; '$generic_revolt_unions$' → '无产阶级起义'。"""
    if not isinstance(value, str) or "$" not in value:
        return value
    loc = _load_loc_all() if loc is None else loc
    v = value.strip()
    # 整串是 $key$ 引用(游戏内未解析的动态名): 反查本地化后再清理
    if v.startswith("$") and v.endswith("$") and _LOC_PLACEHOLDER_RE.fullmatch(v):
        v = loc.get(v[1:-1], v)
    v = _LOC_PLACEHOLDER_RE.sub("", v)
    v = re.sub(r"\$+", "", v)
    return v.strip()


def _is_company_building_type(bt):
    """公司建筑类型: 公司总部 (building_company_X) 与区域公司总部
    (building_regional_company_X) 同属公司持有语义, 显示名都回退查
    company_X (游戏定义公司建筑显示名键为 company_<名>, 存档带 building_ 前缀)。"""
    return bool(bt and (bt.startswith("building_company_")
                        or bt.startswith("building_regional_company_")))


def _building_type_zh(btype, loc=None):
    """建筑类型中文名: 先查原键; 公司建筑 (building_company_X /
    building_regional_company_X) 回退查 company_X
    (如 building_company_john_cockerill → company_john_cockerill,
    building_regional_company_basic_agriculture_2 → company_basic_agriculture_2);
    均查不到时回退原始键 (与旧行为一致, 避免空名)。"""
    if not btype:
        return btype
    loc = _load_loc_all() if loc is None else loc
    zh = loc.get(btype)
    if not zh:
        for prefix in ("building_company_", "building_regional_company_"):
            if btype.startswith(prefix):
                zh = loc.get("company_" + btype[len(prefix):])
                if zh:
                    break
    return zh or btype

_COMPANY_OF_BUILDING_CACHE = {"key": None, "map": {}}


def _company_of_building(melted, ob):
    """建筑 id → (归属公司对象, 母国中文名)。

    公司总部 (company.building == ob) 与区域公司总部 (ob ∈ regional_hqs)
    都解析; 供所有权展示「业主为X国X公司」与外国公司判定。
    按 (id(data), len(data)) 缓存: 同一熔解缓存对象内只解析一次。"""
    if not melted or ob is None:
        return None, None
    key = (id(melted), len(melted))
    if _COMPANY_OF_BUILDING_CACHE.get("key") != key:
        mp = {}
        names = {}
        try:
            index, _gp, _dp = _build_indexes(melted)
            names = build_country_id_names(melted, index)
        except Exception:
            names = {}
        for _cid, cobj in _companies_database(melted).items():
            ctry = cobj.get("country")
            entry = (cobj, names.get(ctry) if isinstance(ctry, int) else None)
            hq = cobj.get("building")
            if isinstance(hq, int):
                mp.setdefault(hq, entry)
            for rh in (cobj.get("regional_hqs") or []):
                if isinstance(rh, int):
                    mp.setdefault(rh, entry)
        _COMPANY_OF_BUILDING_CACHE["key"] = key
        _COMPANY_OF_BUILDING_CACHE["map"] = mp
    return _COMPANY_OF_BUILDING_CACHE["map"].get(ob, (None, None))


def load_country_names():
    """从本地化(含 mod 覆盖)加载 {TAG: 中文名} 映射。"""
    global _NAME_CACHE
    if _NAME_CACHE is not None:
        return _NAME_CACHE
    names = {}
    for k, v in _load_loc_all().items():
        if re.fullmatch(r"[A-Z]{3}", k) and len(v) <= 12:
            names[k] = _clean_loc_name(v)
    _NAME_CACHE = names
    return names

def _company_display_names_map(melted, loc=None):
    """companies.database → {公司id: 显示名} (custom_name 优先, 复用公司解析)。

    供特许公司附庸国名解析使用: 存档国对象 founding_company 指向公司 id,
    游戏内特许公司附庸国显示公司名, 但国对象本身不持久化该名。
    按 (id(data), len(data)) 缓存: 同一熔解缓存对象内只解析一次。"""
    if not melted:
        return {}
    key = (id(melted), len(melted))
    if _COMPANY_NAMES_CACHE.get("key") == key:
        return _COMPANY_NAMES_CACHE["map"]
    loc = _load_loc_all() if loc is None else loc
    out = {}
    for cid, cobj in _companies_database(melted).items():
        nm = _company_display_name(cobj, loc)
        if nm and nm != "未知公司":
            out[cid] = nm
    _COMPANY_NAMES_CACHE["key"] = key
    _COMPANY_NAMES_CACHE["map"] = out
    return out


def load_current_country_names(data, index=None):
    """加载 {TAG: 当前中文名}: 默认本地化名 + 存档中 dynamic_name 覆盖。
    存档国家对象带 dynamic_name.dynamic_country_name (如 dyn_c_great_qing),
    本地化映射到当前名 (如 大清), 覆盖默认名 (如 中华)。
    特许公司附庸国 (D00-D99, government=gov_chartered_company, 带 founding_company)
    用公司显示名覆盖 (游戏内即公司名, 如 达能食品), 不再落入「文化+革命」兜底。
    另对动态内战国 (D00-D99) 兜底: 存档无 dynamic_name 且本地化无该标签时,
    用主文化名 + 革命 (如 英格兰革命)。游戏内此类国家显示为「XX革命/叛乱」,
    实测存档不持久化其名字 (D00 无 dynamic_name 字段), 故按文化名兜底。"""
    names = dict(load_country_names())
    if index is None:
        index, _, _ = _build_indexes(data)
    loc = _load_loc_all()
    for entry in index.values():
        tag = entry.get("definition")
        dyn_key = entry.get("dyn_name")
        if not entry.get("is_main_tag"):
            continue
        if tag and dyn_key and loc.get(dyn_key):
            names[tag] = _resolve_country_dyn_name(tag, dyn_key, loc) or names[tag]
    # 特许公司附庸国: 公司名覆盖 (须在 D00 兜底之前, 且仅对有有效 founding_company 者;
    # V3 存档中非公司国写入无符号 32 位哨兵 4294967295, 必须过滤)
    fc_ids = {entry.get("founding_company")
              for entry in index.values()
              if isinstance(entry.get("founding_company"), int)
              and 0 <= entry.get("founding_company") < 4294967295}
    company_names = {}
    if fc_ids:
        try:
            company_names = _company_display_names_map(data)
        except Exception:
            pass
    for entry in index.values():
        fc = entry.get("founding_company")
        if not (isinstance(fc, int) and 0 <= fc < 4294967295):
            continue
        tag = entry.get("definition")
        cn = company_names.get(fc)
        if tag and cn:
            names[tag] = cn
    for entry in index.values():
        tag = entry.get("definition")
        if not tag or not re.fullmatch(r"D\d{2}", tag):
            continue
        if tag in names:
            continue
        # 特许公司附庸国 (无公司名可解析时) 不再兜底成「文化+革命」
        fc = entry.get("founding_company")
        if entry.get("government") == "gov_chartered_company" \
                or (isinstance(fc, int) and 0 <= fc < 4294967295):
            continue
        cults = entry.get("cultures") or []
        cname = culture_id_to_name(cults[0]) if cults else None
        if cname:
            names[tag] = f"{cname}起义"
    return names

# ---------------------------------------------------------------------------
# 玩家国家提取
# ---------------------------------------------------------------------------

def _country_adjective_zh(tag, loc, dyn_key=None):
    """国家形容词 (如 奥匈/奥斯曼): 动态国名优先 (dyn_c_*_adj), 其次 {TAG}_ADJ。"""
    if dyn_key:
        v = loc.get(f"{dyn_key}_adj")
        if v:
            return _clean_loc_name(v, loc)
    if not tag:
        return None
    v = loc.get(f"{tag}_ADJ")
    if not v:
        return None
    return _clean_loc_name(v, loc)


# 殖民地行政区动态名规范覆盖: V3 殖民地决议创建西非殖民地时沿用
# colonial_admin_senegal (本地化字面为"塞内加尔"), 统一规范为"西非"
# (配合 use_overlord_prefix 渲染为"意属西非"/"英属西非")。
_COLONIAL_DYN_NAME_OVERRIDES = {
    "colonial_admin_senegal": "西非",
}

# 宗主国殖民前缀简称 (use_overlord_prefix=true 时拼出 "<简称>属<殖民地名>")
_OVERLORD_SHORT_PREFIX = {
    "GBR": "英", "FRA": "法", "ITA": "意", "PRU": "德", "GER": "德",
    "NGF": "德", "SGF": "德", "RUS": "俄", "SPA": "西", "POR": "葡",
    "NET": "荷", "BEL": "比", "USA": "美", "JAP": "日", "AUS": "奥",
    "KUK": "奥", "SWE": "瑞", "DEN": "丹", "TUR": "奥斯曼", "CHI": "中",
    "PAP": "教宗国", "SAR": "撒丁", "SIC": "两西西里", "BRZ": "巴西",
    "MEX": "墨西哥", "ARG": "阿根廷", "EGY": "埃及", "PER": "波斯",
}

# 动态独立国 (D## 非叛乱政权) 政体后缀
_DYN_GOV_SUFFIX = {
    "gov_republic": "共和国",
    "gov_presidential_republic": "共和国",
    "gov_parliamentary_republic": "共和国",
    "gov_council_republic": "苏维埃共和国",
    "gov_monarchy": "王国",
    "gov_empire": "帝国",
    "gov_theocracy": "神权国",
    "gov_chiefdom": "酋长国",
    "gov_military_dictatorship": "军政府",
    "gov_fascist_state": "国家",
}


def _resolve_country_dyn_name(tag, dyn_key, loc):
    if not dyn_key:
        return None
    if dyn_key in _COLONIAL_DYN_NAME_OVERRIDES:
        return _COLONIAL_DYN_NAME_OVERRIDES[dyn_key]
    v = loc.get(dyn_key)
    if not v:
        return None
    if "$ADJECTIVE$" in v:
        adj = _country_adjective_zh(tag, loc)
        if adj:
            v = v.replace("$ADJECTIVE$", adj)
        else:
            v = _LOC_PLACEHOLDER_RE.sub("", v)
            v = re.sub(r"\$+", "", v)
            return v.strip() or None
    return _clean_loc_name(v, loc)


def _overlord_prefix_zh(ov_cid, index, base_names):
    """返回宗主国用于殖民地前缀的称谓 (如 '意'/'英'/'教宗国')。"""
    ov_entry = index.get(ov_cid) or {}
    ov_tag = ov_entry.get("definition")
    if ov_tag in _OVERLORD_SHORT_PREFIX:
        return _OVERLORD_SHORT_PREFIX[ov_tag]
    ov_nm = base_names.get(ov_cid) or ""
    if ov_nm:
        for suf in ("帝国", "王国", "共和国", "联邦", "合众国"):
            if ov_nm.endswith(suf) and len(ov_nm) > len(suf):
                return ov_nm[:-len(suf)]
        return ov_nm
    return None


def build_country_id_names(data, index=None, dp_index=None):
    if index is None:
        index, _, _ = _build_indexes(data)
    tag_names = load_current_country_names(data, index)
    loc = _load_loc_all()

    # 特许公司附庸国: 按 cid 查公司名
    fc_ids = {e.get("founding_company") for e in index.values()
              if isinstance(e.get("founding_company"), int)
              and 0 <= e.get("founding_company") < 4294967295}
    company_names = {}
    if fc_ids:
        try:
            company_names = _company_display_names_map(data)
        except Exception:
            pass

    # 若存在带 use_overlord_prefix 的殖民地行政区, 扫 pacts 拿 附庸cid→宗主cid
    subject_overlord = {}
    if any(e.get("use_overlord_prefix") for e in index.values()):
        try:
            for pact in _iter_pacts(data):
                if pact.get("action") in SUBJECT_ACTIONS:
                    tg = pact.get("targets") or {}
                    f, s = tg.get("first"), tg.get("second")
                    if isinstance(f, int) and isinstance(s, int):
                        subject_overlord[s] = f
        except Exception:
            pass

    # 活跃外交博弈中的起义/革命发起方角色
    dp_role_by_cid = {}
    if isinstance(dp_index, dict):
        for dp in dp_index.values():
            if not isinstance(dp, dict):
                continue
            ini = dp.get("initiator")
            dtype = dp.get("type")
            if isinstance(ini, int) and isinstance(dtype, str):
                dp_role_by_cid[ini] = dtype

    # 第一轮: 先解非前缀基础名 (供宗主前缀查表)
    out = {}
    for cid, e in index.items():
        tag = e.get("definition")
        dyn = e.get("dyn_name")
        nm = None
        if dyn and (dyn in _COLONIAL_DYN_NAME_OVERRIDES or loc.get(dyn)):
            nm = _resolve_country_dyn_name(tag, dyn, loc)
        if not nm:
            fc = e.get("founding_company")
            if isinstance(fc, int) and 0 <= fc < 4294967295:
                nm = company_names.get(fc)
        if not nm and tag and re.fullmatch(r"D\d{2}", tag):
            cults = e.get("cultures") or []
            cname = culture_id_to_name(cults[0]) if cults else None
            dp_type = dp_role_by_cid.get(cid)
            gov = e.get("government") or ""
            ctype = e.get("country_type") or ""
            if dp_type == "dp_revolution":
                nm = f"{cname}革命军" if cname else None
            elif dp_type in ("dp_secession", "dp_native_uprising", "dp_cultural_secession"):
                nm = f"{cname}起义" if cname else None
            elif ctype in ("recognized", "colonial") or gov in _DYN_GOV_SUFFIX:
                suf = _DYN_GOV_SUFFIX.get(gov, "政权")
                if cname:
                    nm = f"{cname}{suf}"
            elif cname:
                nm = f"{cname}起义"
            # 文化不可解析时按首都州名兜底 (避免退回裸 D##)
            if not nm and isinstance(e.get("capital"), int):
                try:
                    cap_zh = _state_zh_cached(data, e["capital"])
                except Exception:
                    cap_zh = None
                if cap_zh:
                    if dp_type == "dp_revolution":
                        nm = f"{cap_zh}革命军"
                    elif ctype in ("recognized", "colonial") or gov in _DYN_GOV_SUFFIX:
                        nm = f"{cap_zh}{_DYN_GOV_SUFFIX.get(gov, '政权')}"
                    else:
                        nm = f"{cap_zh}起义"
            if not nm:
                nm = "地方起义军"
        if not nm:
            nm = tag_names.get(tag) if tag else None
        if not nm or (isinstance(nm, str) and re.fullmatch(r"D\d{2}", nm)):
            nm = _fallback_country_name(tag, cid)
        out[cid] = nm

    # 第二轮: 对 use_overlord_prefix=true 的殖民地行政区补上 "<宗主>属" 前缀
    if subject_overlord:
        for cid, e in index.items():
            if not e.get("use_overlord_prefix"):
                continue
            ov_cid = subject_overlord.get(cid)
            if ov_cid is None:
                continue
            nm = out.get(cid) or ""
            if not nm or "属" in nm:
                continue
            prefix = _overlord_prefix_zh(ov_cid, index, out)
            if prefix:
                out[cid] = f"{prefix}属{nm}"
    return out


def _country_full_names(snap):
    """他国正式全称对照 {中文国名: 正式全称}。

    只收录能按政体补出后缀的国家 (如 普鲁士→普鲁士王国); 政体键缺失或
    后缀无从判定 (英王陛下政府/行省等) 的国家不入表, 保持原国名。
    """
    from journal import full_country_name
    names = snap.get("country_names") or {}
    govts = snap.get("country_govts") or {}
    out = {}
    for cid, nm in names.items():
        gov_key = govts.get(cid) or govts.get(str(cid))
        if not nm or not gov_key:
            continue
        full = full_country_name(nm, gov_to_name(gov_key), None, gov_key)
        if full != nm:
            out[nm] = full
    return out


def _first_player_name(raw):
    """从熔化的 JSON 开头提取 meta_data.name。"""
    m = re.search(rb'"name":"([^"]+)"', raw[:200000])
    return m.group(1).decode("utf-8", "replace") if m else None

def _autosave_player(v3):
    """从存档信封头读玩家名(快速, 不熔化)。"""
    try:
        with open(v3, "rb") as fp:
            head = fp.read(400000)
        m = re.search(rb'"name":"([^"]+)"', head)
        return m.group(1).decode("utf-8", "replace") if m else None
    except Exception:
        return None

# 熔件按 (路径, 大小, mtime) 缓存为整读 bytes (P2):
# 同一进程内只读一次, 段落偏移表/解析结果随同一对象复用。
# 注: 曾试过 mmap 只读视图, 实测 Windows 上随机切片扫描慢 25%-45%
# (逐页缺页), 完整快照 12.5s -> 18.0s; 156 MB 顺序读只要 0.03s (页缓存),
# 因此这里保留整读 + 进程内缓存, 不用 mmap。
_MELT_VIEW = {"key": None, "data": None}
_MELT_VIEW_LOCK = threading.Lock()


def _melt_view_key():
    try:
        st = os.stat(MELT_CACHE)
    except OSError:
        return None
    return (st.st_size, st.st_mtime_ns)


def _reset_melt_caches():
    """熔件对象换代时清空所有按其 id 建立的缓存。"""
    _STATES_DB_BOUNDS.clear()
    _REGION_STATE_IDS_CACHE.clear()
    _STATE_FIELDS_CACHE.clear()
    _STATE_ZH_CACHE.clear()
    _STATE_SPLIT_ZH_CACHE.clear()
    _LAWS_INDEX_CACHE.clear()
    _SECTION_BOUNDS_CACHE.clear()
    _GOODS_CACHE.clear()
    global _GOODS_COUNT
    _GOODS_COUNT = 0


def _open_melt_view():
    """读熔件: 命中进程内缓存直接复用, 否则整读一次并缓存。"""
    key = _melt_view_key()
    cur = _MELT_VIEW.get("data")
    if cur is not None and key is not None and _MELT_VIEW.get("key") == key:
        return cur
    with _MELT_VIEW_LOCK:
        cur = _MELT_VIEW.get("data")
        if cur is not None and key is not None and _MELT_VIEW.get("key") == key:
            return cur
        _close_melt_view()
        with open(MELT_CACHE, "rb") as fp:
            data = fp.read()
        _MELT_VIEW["key"] = key
        _MELT_VIEW["data"] = data
        set_goods_count_from_melt(data)
        return data


def _close_melt_view():
    """丢弃进程内熔件缓存 (熔件即将被重写/截断时调用)。"""
    _MELT_VIEW["data"] = None
    _MELT_VIEW["key"] = None
    _reset_melt_caches()


# 段落偏移表 (P2): id(data) -> (data, {key 路径: (start, end)}), miss 也缓存
_SECTION_BOUNDS_CACHE = {}


def _braces_after_key(data, token, start):
    """从 start 起找 `"key": {` 的对象起始 `{`; 跳过同名但非对象的值。"""
    n = len(data)
    pos = start
    while True:
        idx = data.find(token, pos)
        if idx < 0:
            return None
        j = idx + len(token)
        while j < n and data[j] in b" \t\r\n":
            j += 1
        if j < n and data[j] == 0x3a:  # ':'
            j += 1
            while j < n and data[j] in b" \t\r\n":
                j += 1
            if j < n and data[j] == 0x7b:  # '{'
                return j
        pos = idx + len(token)


def _section_bounds(data, *path):
    """按 key 路径定位嵌套对象, 返回 (start, end); 未找到返回 None。

    与 Roman 的 `_MeltSectionIndex` 同思路: 每份熔件只做一次字节定位,
    后续查询直接用偏移切片, 不再从头 `find` + `_object_end`。
    只对最后一级求对象结束位置, 中间层只做键定位, 避免对超大段落重复扫描。
    """
    if data is None or not path:
        return None
    key = id(data)
    entry = _SECTION_BOUNDS_CACHE.get(key)
    if entry is None or entry[0] is not data:
        if len(_SECTION_BOUNDS_CACHE) >= 4:
            _SECTION_BOUNDS_CACHE.pop(next(iter(_SECTION_BOUNDS_CACHE)))
        entry = (data, {})
        _SECTION_BOUNDS_CACHE[key] = entry
    table = entry[1]
    if path in table:
        return table[path]
    span = None
    pos = 0
    brace = None
    for name in path:
        brace = _braces_after_key(data, b'"' + name.encode("utf-8") + b'"', pos)
        if brace is None:
            span = None
            break
        pos = brace
    if brace is not None:
        end = _object_end(data, brace)
        span = (brace, end) if end > brace + 1 else None
    table[path] = span
    return span


def load_melted(auto_melt=True):
    """读取熔化的 JSON; 若 autosave 玩家与缓存不一致(新开局/换国), 自动重新熔化。
    读入后校验完整性 (含 states.database), 缓存损坏/截断时自动重熔一次。

    P2: 命中进程内缓存时返回同一份只读 mmap 视图, 段落偏移/解析结果随之复用;
    重新熔化前先解除映射, 避免 Windows 下占用文件。"""
    v3 = find_latest_v3()
    with _MeltLock():
        if v3 and os.path.exists(MELT_CACHE):
            try:
                with open(MELT_CACHE, "rb") as fp:
                    cache_head = fp.read(200000)
                cache_player = _first_player_name(cache_head)
                save_player = _autosave_player(v3)
                if (save_player and cache_player and save_player != cache_player
                        and auto_melt):
                    print(f"[存档] 检测到玩家变化 {cache_player} -> {save_player}, 重新熔化...")
                    _close_melt_view()
                    path, err = melt_with_rakaly(v3, force=True)
                    if err:
                        return None, err
            except Exception:
                pass
        if not os.path.exists(MELT_CACHE):
            return None, "尚未熔化存档, 请先运行 melt"
        try:
            data = _open_melt_view()
        except Exception as e:
            return None, f"读取失败: {e}"
        if _melt_ok(data):
            return data, None
        # 缓存损坏: 有存档则重熔一次, 仍失败才报错
        if auto_melt and v3:
            print("[警告] 熔化缓存不完整 (缺少 states.database 或 JSON 截断), 重新熔化...")
            _close_melt_view()
            path, err = melt_with_rakaly(v3, force=True)
            if err:
                return None, err
            try:
                data = _open_melt_view()
            except Exception as e:
                return None, f"读取失败: {e}"
            if _melt_ok(data):
                return data, None
        return None, "熔化缓存不完整: 缺少 states.database 或 JSON 截断"

def _parse_meta(data):
    md_start = data.find(b'"meta_data"')
    if md_start < 0:
        return {}
    ob = data.find(b'{', md_start)
    raw, _end = extract_json_object(data, ob)
    try:
        meta = json.loads(raw)
    except Exception:
        return {}
    # playthrough_id 位于 gamestate 顶层 (meta_data 的兄弟键), 不在 meta_data
    # 内; 并入返回表以标识「同一局」, 供改名后会话接续。
    if isinstance(meta, dict) and "playthrough_id" not in meta:
        i = data.find(b'"playthrough_id"')
        if i >= 0:
            m = re.match(rb'"playthrough_id"\s*:\s*"([^"]+)"', data[i:i + 256])
            if m:
                meta["playthrough_id"] = m.group(1).decode("ascii", "replace")
    return meta

def _find_country_by_definition(data, tag):
    """在 country_manager.database 中按 definition 找国家对象, 返回 (obj, id)。
    用精确 '"数字":{' 遍历 (rfind 回溯在数据库以 '"0":"none"' 开头/嵌套对象时不可靠)。"""
    cm = data.find(b'"country_manager"')
    if cm < 0:
        return None, None
    cm_brace = data.find(b'{', cm)
    cm_end = _object_end(data, cm_brace)
    db = data.find(b'"database"', cm)
    j = data.find(b'{', db)
    _IDOBJ = re.compile(rb'"(\d+)":\{')
    while True:
        m = _IDOBJ.search(data, j, cm_end - 1)
        if not m:
            return None, None
        ob2 = m.start() + len(m.group(0)) - 1
        raw, end = extract_json_object(data, ob2)
        if not raw:
            return None, None
        try:
            obj = json.loads(raw)
        except Exception:
            j = end
            continue
        if isinstance(obj, dict) and obj.get("definition") == tag:
            return obj, int(m.group(1))
        j = end


def _find_country_by_id(data, cid):
    """在 country_manager.database 中按国家 id 找国家对象, 返回 obj 或 None。"""
    if cid is None:
        return None
    cm = data.find(b'"country_manager"')
    if cm < 0:
        return None
    cm_brace = data.find(b'{', cm)
    cm_end = _object_end(data, cm_brace)
    db = data.find(b'"database"', cm)
    if db < 0 or db > cm_end:
        return None
    j = data.find(b'{', db)
    _IDOBJ = re.compile(rb'"(\d+)":\{')
    while True:
        m = _IDOBJ.search(data, j, cm_end - 1)
        if not m:
            return None
        ob2 = m.start() + len(m.group(0)) - 1
        raw, end = extract_json_object(data, ob2)
        if not raw:
            return None
        if int(m.group(1)) != cid:
            j = end
            continue
        try:
            obj = json.loads(raw)
        except Exception:
            return None
        return obj if isinstance(obj, dict) else None


def _find_country_by_dynamic_name(data, dyn_key):
    """在 country_manager.database 中按 dynamic_name.dynamic_country_name 找国家对象。
    用于 meta.name 是 mod 动态名(如 dyn_c_papal_states → "教宗国")的情况。"""
    cm = data.find(b'"country_manager"')
    if cm < 0:
        return None, None
    cm_brace = data.find(b'{', cm)
    cm_end = _object_end(data, cm_brace)
    db = data.find(b'"database"', cm)
    j = data.find(b'{', db)
    pat = ('"' + dyn_key + '"').encode()
    _IDOBJ = re.compile(rb'"(\d+)":\{')
    while True:
        m = _IDOBJ.search(data, j, cm_end - 1)
        if not m:
            return None, None
        ob2 = m.start() + len(m.group(0)) - 1
        raw, end = extract_json_object(data, ob2)
        if not raw:
            return None, None
        try:
            obj = json.loads(raw)
        except Exception:
            j = end
            continue
        if isinstance(obj, dict):
            dn = obj.get("dynamic_name") or {}
            if dn.get("dynamic_country_name") == dyn_key:
                return obj, int(m.group(1))
        j = end

def _manager_player_ids(data):
    """原生 player_manager.database 里的玩家国 id 列表 (无 mod 依赖)。

    单机存档恰好一个槽位: {"0":{"user":"...","country":25}}; 多人存档会有多个
    槽位, 调用方据此退回旧识别链。槽位里的 country 是 country_manager 的国家
    id, 与国家是否改名、是否动态国名无关。字段缺失/JSON 截断时返回 []。"""
    pm = data.find(b'"player_manager"')
    if pm < 0:
        return []
    db = data.find(b'"database"', pm)
    if db < 0:
        return []
    j = data.find(b'{', db)
    if j < 0:
        return []
    raw, _ = extract_json_object(data, j)
    if not raw:
        return []
    try:
        obj = json.loads(raw)
    except Exception:
        return []
    entries = obj if isinstance(obj, dict) else None
    if not isinstance(entries, dict):
        return []
    ids = []
    for rec in entries.values():
        if not isinstance(rec, dict):
            continue
        cid = rec.get("country")
        if isinstance(cid, str) and cid.isdigit():
            cid = int(cid)
        if isinstance(cid, int) and cid > 0 and cid not in ids:
            ids.append(cid)
    return ids


def _find_player_by_manager(data):
    """按原生 player_manager 找玩家国家对象, 返回 (obj, country_id)。

    单机存档只有一个玩家槽位, 这是引擎自己的玩家归属, 不需要 mod 标记,
    也不依赖 meta_data.name 的本地化反查; 多人存档 (多个槽位) 返回 (None, None)
    让 find_player_country 回退旧链。国家对象找不到时同样回退。"""
    ids = _manager_player_ids(data)
    if len(ids) != 1:
        return None, None
    country = _find_country_by_id(data, ids[0])
    if not country:
        return None, None
    return country, ids[0]


def _find_player_by_flag(data):
    """存档中找带 v3journal_player 标记的国家对象 (v3journal_player_flag mod 开局打标记)。
    标记存为国家对象 variables.data 里的 flag, 100% 可靠, 不依赖国名。
    保留为可选回退: 原生 player_manager 优先, 老存档或多人存档仍可用本标记。"""
    cm = data.find(b'"country_manager"')
    if cm < 0:
        return None, None
    cm_brace = data.find(b'{', cm)
    cm_end = _object_end(data, cm_brace)
    db = data.find(b'"database"', cm)
    j = data.find(b'{', db)
    _IDOBJ = re.compile(rb'"(\d+)":\{')
    while True:
        m = _IDOBJ.search(data, j, cm_end - 1)
        if not m:
            return None, None
        ob2 = m.start() + len(m.group(0)) - 1
        raw, end = extract_json_object(data, ob2)
        if not raw:
            return None, None
        try:
            obj = json.loads(raw)
        except Exception:
            j = end
            continue
        if isinstance(obj, dict) and obj.get("v3journal_player"):
            return obj, int(m.group(1))
        vars_data = (obj.get("variables") or {}).get("data") or []
        if any(isinstance(v, dict) and v.get("flag") == "v3journal_player" for v in vars_data):
            return obj, int(m.group(1))
        j = end

def find_player_country(data):
    """定位玩家国家对象, 四级识别:
    0. 存档原生 player_manager.database 的玩家国 id → country_manager 对象 — 单机
       不需要 mod, 也不依赖国名; 多人存档有多个槽位时本层跳过
    1. 存档国家对象带 v3journal_player 标记 (v3journal_player_flag mod) — 可选回退
    2. meta_data.name 反查本地化 → TAG → definition 匹配 (原版国家名)
    3. meta_data.name 反查本地化 → 动态名 key → dynamic_name 匹配 (mod/动态命名改名, 如 dyn_c_papal_states)
    匹配失败不再猜 is_main_tag (会误认成英国等首个大国), 返回 None 让上层明确报错。"""
    md_obj = _parse_meta(data)
    player_name = md_obj.get("name", "")
    country, country_id = _find_player_by_manager(data)
    if country:
        return country, md_obj, country.get("definition"), country_id
    country, country_id = _find_player_by_flag(data)
    if country:
        return country, md_obj, country.get("definition"), country_id
    loc = _load_loc_all()
    # 收集 meta.name 对应的所有 key (可能多个: 原版名 + 动态名)
    keys = [k for k, v in loc.items() if v == player_name]
    tag = None
    for key in keys:
        if re.fullmatch(r"[A-Z]{3}", key):
            tag = key
            country, country_id = _find_country_by_definition(data, key)
        elif key.startswith("dyn_"):
            country, country_id = _find_country_by_dynamic_name(data, key)
        if country:
            return country, md_obj, tag, country_id
    if keys:
        print(f"(警告: 本地化匹配 {player_name!r} 的 key {keys} 在存档中未找到对应国家)")
    else:
        print(f"(警告: 无法用本地化匹配玩家名 {player_name!r})")
    return None, md_obj, tag, None

def snapshot_from_country(country, meta):
    """从玩家国家对象提取报纸所需精确数据。"""
    snap = {}
    if meta:
        snap["date"] = meta.get("game_date", "")
        m = re.match(r"(\d{4})", str(meta.get("game_date", "")))
        snap["year"] = int(m.group(1)) if m else None
        # 报告月 (1-12): 存档恒为 1.1 自动存档时=1; 年中手工存档如实取 (如 1836.7.1)
        m2 = re.match(r"\d{4}\.(\d{1,2})", str(meta.get("game_date", "")))
        snap["report_month"] = int(m2.group(1)) if m2 else 1
        # 真实存档日期另存一份: 出版日期随机化后 date 会被改写, 法律窗口/
        # 战争和约判定/报告年度一律读 save_date
        snap["save_date"] = snap["date"]
        snap["save_month"] = snap["report_month"]
        snap["player"] = meta.get("name", "未知")
        snap["game_version"] = meta.get("version")
        # 稳定会话身份: 同一局改名 (国名/TAG 变化) 后仍据此接回原会话
        snap["playthrough_id"] = meta.get("playthrough_id")
    if not country:
        return snap
    snap["govt"] = country.get("government", "other")
    snap["ruler_id"] = country.get("ruler")
    snap["capital_id"] = country.get("capital")
    snap["religion"] = country.get("religion")
    snap["country_type"] = country.get("country_type")
    infamy = country.get("infamy")
    # V3 存档省略值为 0 的字段: 恶名为 0 时 country 对象没有 infamy 键,
    # 缺省按 0 处理, 避免渲染层收到 None
    snap["infamy"] = round(infamy, 1) if isinstance(infamy, (int, float)) else 0.0
    # 精确数值: gdp/prestige/literacy/avgsoltrend 是时序, 取最后值
    for key, field in [("gdp", "gdp"), ("prestige", "prestige"),
                       ("literacy", "literacy"), ("sol", "avgsoltrend")]:
        series = country.get(field)
        if isinstance(series, dict):
            chans = series.get("channels", {})
            if chans:
                last = None
                for ch in chans.values():
                    vals = ch.get("values") or []
                    if vals:
                        last = vals[-1]
                if last is not None:
                    # 注意：这里全部用回 snap[field]
                    if key == "literacy":
                        snap[field] = f"{round(last * 100, 2)}%" if isinstance(last, (int, float)) else last
                    elif key == "gdp" or key == "prestige":
                        # GDP 和 威望：舍去小数
                        snap[field] = int(round(last)) if isinstance(last, (int, float)) else last
                    else:
                        # 其他（包括 avgsoltrend / sol）：保留两位小数
                        snap[field] = round(last, 2) if isinstance(last, (int, float)) else last
    snap["fiscal"] = _extract_country_fiscal(country)
    # 人口
    ps = country.get("pop_statistics") or {}
    raw_pop = sum(v for k, v in ps.items()
                  if k.startswith("population_") and "workforce" not in k and
                  "radicals" not in k and "participants" not in k and
                  "eligible" not in k and "wealth" not in k and
                  "by_strata" not in k and "accepted" not in k
                  and isinstance(v, (int, float)))
                  
    # 注意：这里用回 snap["total_population"]，只强制转为整数
    snap["total_population"] = int(round(raw_pop))
    
    snap["population_radicals"] = ps.get("population_radicals")
    snap["population_loyalists"] = ps.get("population_loyalists")
    snap["population_participants"] = ps.get("population_political_participants")
    # cultures 是 culture id 列表 → 转成 journal 兼容格式 (用本地化转中文名)
    raw_cultures = country.get("cultures") or []
    if isinstance(raw_cultures, list) and raw_cultures and isinstance(raw_cultures[0], int):
        snap["cultures"] = [{"rank": str(i + 1),
                             "key": culture_id_to_key(c),
                             "name": culture_id_to_name(c),
                             "share": None} for i, c in enumerate(raw_cultures)]
    else:
        snap["cultures"] = raw_cultures
    return snap

def _budget_sum(node):
    """Sum a country budget detail node.

    The save format represents detail buckets as plain numbers, lists, or
    ``{"values": {...}}`` wrappers; this helper accepts all three shapes.
    """
    if isinstance(node, (int, float)):
        return float(node)
    if isinstance(node, list):
        return sum(_budget_sum(v) for v in node)
    if isinstance(node, dict):
        if "values" in node:
            return _budget_sum(node["values"])
        return sum(_budget_sum(v) for v in node.values())
    return 0.0


def _budget_items(node):
    """Split a budget detail node into ``{building_type: amount}``.

    Government goods/wages buckets carry one amount per state building,
    sometimes wrapped in ``{"values": {...}}``; empty buckets arrive as lists.
    """
    if isinstance(node, dict):
        if "values" in node:
            return _budget_items(node["values"])
        out = {}
        for key, value in node.items():
            for sub_key, sub_amount in _budget_items(value).items():
                out[sub_key] = out.get(sub_key, 0.0) + sub_amount
            if isinstance(value, (int, float)):
                out[key] = out.get(key, 0.0) + float(value)
        return out
    return {}


def _country_gdp_last(country):
    """Return the last GDP sample from a country object, or None."""
    channels = ((country or {}).get("gdp") or {}).get("channels") or {}
    last = None
    for channel in channels.values():
        values = channel.get("values") or []
        if values:
            last = values[-1]
    return last


def _extract_country_fiscal(country):
    """Extract national fiscal facts from ``country.budget``.

    The returned block keeps both weekly and annual amounts in game pounds.
    Construction is part of total expenditure: players build every year, so
    excluding it would make the army/government shares depend on the construction
    cycle. The matching construction transfer is included in gross revenue,
    therefore the balance is identical to the in-game weekly balance.

    The government payroll is not one item but three: administration offices,
    universities and art academies each book their wages and goods separately,
    so the block keeps them apart for the reader instead of one "civil" lump.
    The military splits the same way into land and sea forces, and the
    diplomatic-pact line (tribute or access fees) is taken from its own slot.
    """
    budget = (country or {}).get("budget") or {}
    weekly_income = budget.get("weekly_income") or []
    weekly_expenses = budget.get("weekly_expenses") or []
    if not weekly_income or not weekly_expenses:
        return None
    gdp = _country_gdp_last(country)
    if not isinstance(gdp, (int, float)) or gdp <= 0:
        return None

    gross_income = sum(float(v) for v in weekly_income
                       if isinstance(v, (int, float)))
    gross_expense = sum(float(v) for v in weekly_expenses
                        if isinstance(v, (int, float)))
    if gross_income <= 0 or gross_expense <= 0:
        return None

    detail = budget.get("country_building_budget") or {}
    incomes = detail.get("incomes") or {}
    expenses = detail.get("expenses") or {}

    def income_slot(index):
        if len(weekly_income) > index and isinstance(weekly_income[index],
                                                      (int, float)):
            return float(weekly_income[index])
        return 0.0

    tax = {
        "tariff": _budget_sum(incomes.get("tariffs")),
        "poll": _budget_sum(incomes.get("poll_taxes")),
        "income": _budget_sum(incomes.get("income_taxes")),
        "dividend": _budget_sum(incomes.get("dividends_taxes")),
        # 消费税只在开征消费类商品税时非零, 明细桶未必落盘, 以周预算槽为准
        "consumption": income_slot(3),
    }
    tax_total = sum(tax.values())

    # 岁入分项: 周预算槽位对应游戏预算面板的收入条目 (顺序见
    # game/gui/budget_panel.gui): 铸币 8、国有建筑分红 10、条约 11 是玩家
    # 最常见的非税岁入; 投资池划转 7 与外交协定 5 偶有发生; 其余槽位
    # (战争赔款、事件收入等) 合为「其他收入」, 保证分项合计等于岁入。
    revenue_items = {
        "income_tax": tax["income"],
        "poll_tax": tax["poll"],
        "consumption_tax": tax["consumption"],
        "dividend_tax": tax["dividend"],
        "tariff": tax["tariff"],
        "minting": income_slot(8),
        "government_dividends": _budget_sum(
            incomes.get("government_share_dividends")),
        "investment_pool": income_slot(7),
        "diplomatic_pacts": income_slot(5),
        "treaty": income_slot(11),
    }
    revenue_items["other"] = max(0.0, gross_income - sum(revenue_items.values()))

    # Construction is a dedicated budget slot in both arrays. Keep it as a
    # spending category and include it in the denominator.
    construction = (float(weekly_expenses[7])
                    if len(weekly_expenses) > 7
                    and isinstance(weekly_expenses[7], (int, float))
                    and weekly_expenses[7] > 0
                    else _budget_sum(expenses.get("construction_goods")))
    # Military spending is booked per building as well: barracks, conscription
    # centres and army logistics are the land forces; naval administration,
    # fortifications and naval logistics are the sea forces. Fleet upkeep lives
    # outside the building budget, in its own weekly slot.
    mil_items = {}
    for bucket in ("military_goods", "military_wages", "military_slaves"):
        for building, amount in _budget_items(expenses.get(bucket)).items():
            mil_items[building] = mil_items.get(building, 0.0) + amount
    navy = sum(v for k, v in mil_items.items() if "naval" in k)
    army = sum(v for k, v in mil_items.items() if "naval" not in k)
    mil_total = (_budget_sum(expenses.get("military_goods"))
                 + _budget_sum(expenses.get("military_wages"))
                 + _budget_sum(expenses.get("military_slaves")))
    army += max(0.0, mil_total - army - navy)
    navy += (float(weekly_expenses[20])
             if len(weekly_expenses) > 20
             and isinstance(weekly_expenses[20], (int, float))
             else 0.0)
    # Government spending is booked per state building. The three standing
    # payrolls are administration offices (bureaucracy), universities and art
    # academies; the state-owned construction sector sits in the same bucket,
    # so its wages are moved to construction instead of the civil payroll.
    gov_items = {}
    for bucket in ("government_goods", "government_wages",
                   "government_slaves"):
        for building, amount in _budget_items(expenses.get(bucket)).items():
            gov_items[building] = gov_items.get(building, 0.0) + amount
    construction += gov_items.pop("building_construction_sector", 0.0)
    bureaucracy = gov_items.get("building_government_administration", 0.0)
    university = gov_items.get("building_university", 0.0)
    arts = (gov_items.get("building_art_academy", 0.0)
            + gov_items.get("building_arts_academy", 0.0))
    subsidies = (_budget_sum(expenses.get("subsidies"))
                 + _budget_sum(expenses.get("subventions")))
    interest = (float(weekly_expenses[10])
                if len(weekly_expenses) > 10
                and isinstance(weekly_expenses[10], (int, float))
                else 0.0)
    # Weekly slot 11 is the diplomatic-pact line: the tribute a subject pays
    # its overlord, and access fees for everyone else.
    pacts = (float(weekly_expenses[11])
             if len(weekly_expenses) > 11
             and isinstance(weekly_expenses[11], (int, float))
             else 0.0)
    # Weekly slot 13 is national welfare payments (Poor Laws / Wage Subsidies /
    # Old Age Pension / Chiefs Distribute Aid).
    welfare = (float(weekly_expenses[13])
               if len(weekly_expenses) > 13
               and isinstance(weekly_expenses[13], (int, float))
               and weekly_expenses[13] > 0
               else 0.0)
    known = (army + navy + bureaucracy + university + arts + construction
             + subsidies + welfare + interest + pacts)
    other = max(0.0, gross_expense - known)
    balance = gross_income - gross_expense

    def pct(part, total):
        return round(part / total * 100, 2) if total else 0.0

    spending = {
        "army": army,
        "navy": navy,
        "bureaucracy": bureaucracy,
        "university": university,
        "arts": arts,
        "construction": construction,
        "subsidies": subsidies,
        "welfare": welfare,
        "interest": interest,
        "pacts": pacts,
        "other": other,
    }
    weekly = {
        "revenue": round(gross_income, 2),
        "expense": round(gross_expense, 2),
        "balance": round(balance, 2),
        "tax_total": round(tax_total, 2),
        "tax": {k: round(v, 2) for k, v in tax.items()},
        "revenue_items": {k: round(v, 2) for k, v in revenue_items.items()},
        "spending": {k: round(v, 2) for k, v in spending.items()},
    }
    annual = {k: round(v * 52, 2) for k, v in weekly.items()
              if isinstance(v, (int, float))}
    annual["tax"] = {k: round(v * 52, 2) for k, v in weekly["tax"].items()}
    annual["revenue_items"] = {k: round(v * 52, 2)
                               for k, v in weekly["revenue_items"].items()}
    annual["spending"] = {k: round(v * 52, 2)
                          for k, v in weekly["spending"].items()}
    revenue_shares = {k: pct(v, gross_income) for k, v in revenue_items.items()}
    return {
        "weekly": weekly,
        "annual": annual,
        "gdp": gdp,
        "balance_pct_gdp": round(balance * 52 / gdp * 100, 2),
        "revenue": round(gross_income, 2),
        "revenue_items": {k: round(v, 2) for k, v in revenue_items.items()},
        "revenue_shares": revenue_shares,
        "tax_shares": {k: pct(v, tax_total) for k, v in tax.items()},
        "spending_shares": {k: pct(v, gross_expense) for k, v in spending.items()},
        "tax_to_revenue": pct(tax_total, gross_income),
    }


def query_laws_by_player(data, country_id):
    """便捷包装。"""
    return query_laws(data, country_id)

CULTURE_FILES = os.path.join(GAME_DIR, "game", "common", "cultures") if GAME_DIR else ""
# 本土定义: 州域 → 本土文化, 见 common/history/states/00_states.txt 的 add_homeland
HOMELAND_STATES_DIR = (os.path.join(GAME_DIR, "game", "common", "history", "states")
                       if GAME_DIR else "")
# 商品定义: 用于消费权重聚合与市价对比
GOODS_DIR = os.path.join(GAME_DIR, "game", "common", "goods") if GAME_DIR else ""
_CULTURE_MAP = None
_HOMELAND_CACHE = None
_GOODS_CACHE = {}
_GOODS_GAME_TABLE = None
# 当前存档的商品数: 1.13/1.14 为 53 (无 copper), 1.15 起为 54。
# 0 表示尚未从存档判定, build_goods_map() 此时按完整游戏表输出。
_GOODS_COUNT = 0

# 需求条目顺序 (与 common/pop_needs/00_pop_needs.txt 及存档 pop_needs 完全一致)
_NEED_KEYS = (
    "popneed_simple_clothing", "popneed_crude_items", "popneed_basic_food",
    "popneed_heating", "popneed_household_items", "popneed_standard_clothing",
    "popneed_services", "popneed_intoxicants", "popneed_luxury_drinks",
    "popneed_free_movement", "popneed_communication", "popneed_luxury_food",
    "popneed_luxury_items", "popneed_leisure", "popneed_stimulants",
)
# 恩格尔系数估算: 计入"糊口类"的需求条目下标 (基础食品=2, 加热供暖=3, 简朴衣物=0)
_ENGEL_NEED_INDEXES = (2, 3, 0)
# SoL 档位 → 该档位已消费的需求条目数 (近似, 只用于把奢侈品挡在穷人画像外)
_NEEDS_BY_SOL = ((10, 4), (20, 8), (999, 15))
# 消费篮子条目上限/权重下限随 SoL 分档 (2026-08-27, 问题7):
# 低 SoL 只列主食+基本生活必需 (6 项), 温饱/小康 8 项, 富裕才放开奢侈/服务 (10 项);
# 权重下限同步提高, 把零星商品 (低 SoL 的电力/服务等) 挡在穷人画像外。
_BASKET_CAP_BY_SOL = ((8, 6), (14, 8), (999, 10))
_BASKET_MINW_BY_SOL = ((8, 0.08), (14, 0.06), (999, 0.04))
# hub 名顺序: 存档 naming_data.localized_hub_names 固定为 city/port/farm/mine/wood
HUB_ORDER = ("city", "port", "farm", "mine", "wood")

def build_culture_map():
    """建立 culture id → 中文名 映射。
    wiki 确认: culture id 从 0 开始, north_german=0, 按 /common/cultures/ 文件顺序递增。
    id → key: 解析 culture 文件行首 'key = {'。
    key → 中文: 从 simp_chinese 本地化 'key: "中文名"'。
    """
    global _CULTURE_MAP
    if _CULTURE_MAP is not None:
        return _CULTURE_MAP
    keys = []
    try:
        import glob
        for fn in sorted(glob.glob(os.path.join(CULTURE_FILES, "*.txt"))):
            with open(fn, encoding="utf-8-sig") as fp:
                for m in re.finditer(r"^([a-z_]+)\s*=\s*\{", fp.read(), re.M):
                    k = m.group(1)
                    if k not in keys:
                        keys.append(k)
    except Exception:
        pass
    # key → 中文名 (本地化; 兼容数字/连字符 key, 并含 mod 覆盖)
    zh = {}
    for loc_dir in _loc_dirs():
        try:
            for fn in os.listdir(loc_dir):
                if not fn.endswith(".yml"):
                    continue
                with open(os.path.join(loc_dir, fn), encoding="utf-8-sig",
                          errors="replace") as fp:
                    for line in fp:
                        m = re.match(
                            r"\s*([a-z0-9_-]+):\s*\"([^\"]+)\"\s*(?:#.*)?$", line)
                        if m:
                            zh[m.group(1)] = m.group(2).strip()
        except Exception:
            pass
    _CULTURE_MAP = {i: (keys[i] if i < len(keys) else None) for i in range(500)}
    _CULTURE_MAP["_zh"] = zh
    return _CULTURE_MAP

def culture_id_to_name(cid):
    """culture 数字 id → 中文名。"""
    m = build_culture_map()
    key = m.get(int(cid))
    if not key:
        return None
    return m.get("_zh", {}).get(key, key)

def culture_id_to_key(cid):
    """culture 数字 id → 游戏 culture key (如 hausa), 供本土判定。"""
    if cid is None:
        return None
    m = build_culture_map()
    return m.get(int(cid))


_MELT_CULTURE_HOMELANDS = {}


def _populate_culture_map_from_melt(data):
    """当 GAME_DIR 不可读 (离线/沙盒) 时, 从存档 cultures.database 补齐 id → key 映射
    与中文名 (走本地化缓存 loc_cache.json), 并采集动态 core_states 作本土兜底。"""
    global _CULTURE_MAP, _MELT_CULTURE_HOMELANDS
    if not data:
        return
    m = build_culture_map()
    if m.get(0) is not None:
        return
    idx = data.find(b'"cultures":{"database"')
    if idx < 0:
        idx = data.find(b'"cultures"')
    if idx < 0:
        return
    db = data.find(b'"database"', idx)
    if db < 0:
        return
    ob = data.find(b'{', db)
    if ob < 0:
        return
    c_end = _object_end(data, ob)
    zh = m.get("_zh") or {}
    if not zh:
        try:
            zh = dict(_load_loc_all())
        except Exception:
            zh = {}
        m["_zh"] = zh
    _CID_RE = re.compile(rb'"(\d+)":\{')
    j = ob + 1
    while j < c_end:
        mt = _CID_RE.search(data, j, c_end)
        if not mt:
            break
        cid = int(mt.group(1))
        ob2 = mt.end() - 1
        raw, end = extract_json_object(data, ob2)
        if not raw:
            break
        try:
            obj = json.loads(raw)
        except Exception:
            j = end
            continue
        if isinstance(obj, dict):
            ctype = obj.get("type")
            if isinstance(ctype, str) and ctype:
                m[cid] = ctype
                for rk in (obj.get("core_states") or []):
                    if isinstance(rk, str):
                        _MELT_CULTURE_HOMELANDS.setdefault(rk, set()).add(ctype)
        j = end


# ---------------------------------------------------------------------------
# V3 1.15 POP 接受度确定性推断 (1.15 存档移除逐 POP acceptance_data 后的精确还原)
# ---------------------------------------------------------------------------
_CULTURE_TRAITS_CACHE = None
_RELIGION_TRAITS_CACHE = None

# 离线/无 GAME_DIR 兜底表: (heritage, language, traditions_tuple)
_FALLBACK_CULTURE_TRAITS = {
    # 北美/英联邦
    "yankee": ("european_heritage", "anglophone", ()),
    "dixie": ("european_heritage", "anglophone", ()),
    "british": ("european_heritage", "anglophone", ()),
    "scottish": ("european_heritage", "anglophone", ()),
    "irish": ("european_heritage", "celtic_people", ()),
    "anglo_canadian": ("european_heritage", "anglophone", ()),
    "franco_canadian": ("european_heritage", "francophone", ()),
    "australian": ("european_heritage", "anglophone", ()),
    "boer": ("european_heritage", "low_countries", ()),
    "afro_american": ("african_heritage", "anglophone", ()),
    "afro_caribbean": ("african_heritage", "anglophone", ()),
    "afro_antillean": ("african_heritage", "francophone", ()),
    "afro_caribeno": ("african_heritage", "hispanophone", ()),
    "afro_brazilian": ("african_heritage", "lusophone", ()),
    # 欧洲大陆
    "north_german": ("european_heritage", "german_speaking", ()),
    "south_german": ("european_heritage", "german_speaking", ()),
    "alemannic": ("european_heritage", "german_speaking", ()),
    "french": ("european_heritage", "francophone", ()),
    "occitan": ("european_heritage", "francophone", ()),
    "francoprovencal": ("european_heritage", "francophone", ()),
    "breton": ("european_heritage", "celtic_people", ()),
    "welsh": ("european_heritage", "celtic_people", ()),
    "spanish": ("european_heritage", "hispanophone", ()),
    "catalan": ("european_heritage", "hispanophone", ()),
    "galician": ("european_heritage", "hispanophone", ()),
    "basque": ("european_heritage", "hispanophone", ()),
    "portuguese": ("european_heritage", "lusophone", ()),
    "north_italian": ("european_heritage", "italophone", ()),
    "south_italian": ("european_heritage", "italophone", ()),
    "corsican": ("european_heritage", "italophone", ()),
    "sardinian": ("european_heritage", "italophone", ()),
    "maltese": ("european_heritage", "italophone", ()),
    "dutch": ("european_heritage", "low_countries", ()),
    "flemish": ("european_heritage", "low_countries", ()),
    "wallonian": ("european_heritage", "francophone", ()),
    "swedish": ("european_heritage", "scandinavian", ()),
    "norwegian": ("european_heritage", "scandinavian", ()),
    "danish": ("european_heritage", "scandinavian", ()),
    "icelandic": ("european_heritage", "scandinavian", ()),
    "finnish": ("european_heritage", "finnic", ()),
    "estonian": ("european_heritage", "finnic", ()),
    "sami": ("european_heritage", "finnic", ()),
    "latvian": ("european_heritage", "baltic", ()),
    "lithuanian": ("european_heritage", "baltic", ()),
    "russian": ("european_heritage", "east_slavic", ()),
    "ukrainian": ("european_heritage", "east_slavic", ()),
    "byelorussian": ("european_heritage", "east_slavic", ()),
    "polish": ("european_heritage", "west_slavic", ()),
    "czech": ("european_heritage", "west_slavic", ()),
    "slovak": ("european_heritage", "west_slavic", ()),
    "sorbian": ("european_heritage", "west_slavic", ()),
    "swiss": ("european_heritage", "german_speaking", ()),
    "romansh": ("european_heritage", "italophone", ()),
    "cajun": ("european_heritage", "francophone", ()),
    "chechen": ("european_heritage", "caucasian", ()),
    "circassian": ("european_heritage", "caucasian", ()),
    "hungarian": ("european_heritage", "hungarian", ()),
    "romanian": ("european_heritage", "romanian", ()),
    "serb": ("european_heritage", "jugoslav", ()),
    "croat": ("european_heritage", "jugoslav", ()),
    "slovene": ("european_heritage", "jugoslav", ()),
    "bulgarian": ("european_heritage", "jugoslav", ()),
    "bosniak": ("european_heritage", "jugoslav", ()),
    "greek": ("european_heritage", "greek_culture", ()),
    "albanian": ("european_heritage", "albanian", ()),
    "ashkenazi": ("european_heritage", "jewish_group", ()),
    "sephardic": ("middle_eastern_heritage", "jewish_group", ()),
    # 拉丁美洲
    "mexican": ("european_heritage", "hispanophone", ()),
    "central_american": ("european_heritage", "hispanophone", ()),
    "caribeno": ("european_heritage", "hispanophone", ()),
    "colombian": ("european_heritage", "hispanophone", ()),
    "venezuelan": ("european_heritage", "hispanophone", ()),
    "ecuadorian": ("european_heritage", "hispanophone", ()),
    "peruvian": ("european_heritage", "hispanophone", ()),
    "bolivian": ("european_heritage", "hispanophone", ()),
    "chilean": ("european_heritage", "hispanophone", ()),
    "platinean": ("european_heritage", "hispanophone", ()),
    "south_andean": ("european_heritage", "hispanophone", ()),
    "north_andean": ("european_heritage", "hispanophone", ()),
    "brazilian": ("european_heritage", "lusophone", ()),
    # 美洲原住民
    "algonquian": ("indigenous_american_heritage", "native_north_american", ()),
    "dakota": ("indigenous_american_heritage", "native_north_american", ()),
    "siouan": ("indigenous_american_heritage", "native_north_american", ()),
    "iroquoian": ("indigenous_american_heritage", "native_north_american", ()),
    "cherokee": ("indigenous_american_heritage", "native_north_american", ()),
    "muskogean": ("indigenous_american_heritage", "native_north_american", ()),
    "caddoan": ("indigenous_american_heritage", "native_north_american", ()),
    "athabaskan": ("indigenous_american_heritage", "native_north_american", ()),
    "apache": ("indigenous_american_heritage", "native_north_american", ()),
    "navajo": ("indigenous_american_heritage", "native_north_american", ()),
    "comanche": ("indigenous_american_heritage", "native_north_american", ()),
    "nez_perce": ("indigenous_american_heritage", "native_north_american", ()),
    "salish": ("indigenous_american_heritage", "native_north_american", ()),
    "hokan": ("indigenous_american_heritage", "native_north_american", ()),
    "paiute": ("indigenous_american_heritage", "native_north_american", ()),
    "pueblo": ("indigenous_american_heritage", "native_north_american", ()),
    "metis": ("indigenous_american_heritage", "francophone", ()),
    "inuit": ("indigenous_american_heritage", "native_north_american", ()),
    "nahua": ("indigenous_american_heritage", "native_mesoamerican", ()),
    "mayan": ("indigenous_american_heritage", "native_mesoamerican", ()),
    "quechua": ("indigenous_american_heritage", "native_south_american", ()),
    "aimara": ("indigenous_american_heritage", "native_south_american", ()),
    "guarani": ("indigenous_american_heritage", "native_south_american", ()),
    # 东亚 / 东南亚 / 南亚
    "han": ("east_asian_heritage", "han_chinese", ()),
    "manchu": ("east_asian_heritage", "tungusic", ()),
    "yue": ("east_asian_heritage", "han_chinese", ()),
    "min": ("east_asian_heritage", "han_chinese", ()),
    "hakka": ("east_asian_heritage", "han_chinese", ()),
    "japanese": ("east_asian_heritage", "yamato", ()),
    "korean": ("east_asian_heritage", "korean_language", ()),
    "vietnamese": ("southeast_asian_heritage", "vietic", ()),
    "thai": ("southeast_asian_heritage", "tai", ()),
    "burmese": ("southeast_asian_heritage", "burmese_language", ()),
    "khmer": ("southeast_asian_heritage", "khmer_language", ()),
    "malay": ("southeast_asian_heritage", "malay_language", ()),
    "javan": ("southeast_asian_heritage", "malay_language", ()),
    "filipino": ("southeast_asian_heritage", "hispanophone", ()),
    "tagalog": ("southeast_asian_heritage", "malay_language", ()),
    "bengali": ("south_asian_heritage", "indo_aryan", ()),
    "avadhi": ("south_asian_heritage", "indo_aryan", ()),
    "bihari": ("south_asian_heritage", "indo_aryan", ()),
    "marathi": ("south_asian_heritage", "indo_aryan", ()),
    "panjabi": ("south_asian_heritage", "indo_aryan", ()),
    "tamil": ("south_asian_heritage", "dravidian", ()),
    "telugu": ("south_asian_heritage", "dravidian", ()),
    # 中东 / 非洲 / 中亚
    "turkish": ("middle_eastern_heritage", "turkic", ()),
    "persian": ("middle_eastern_heritage", "iranian_turanian", ()),
    "mashriqi": ("middle_eastern_heritage", "arab_speaking", ()),
    "misri": ("middle_eastern_heritage", "arab_speaking", ()),
    "maghrebi": ("middle_eastern_heritage", "arab_speaking", ()),
    "bedouin": ("middle_eastern_heritage", "arab_speaking", ()),
    "kurdish": ("middle_eastern_heritage", "iranian_turanian", ()),
    "armenian": ("middle_eastern_heritage", "caucasian", ()),
    "georgian": ("european_heritage", "caucasian", ()),
    "mande": ("african_heritage", "west_african", ()),
    "yoruba": ("african_heritage", "west_african", ()),
    "hausa": ("african_heritage", "west_african", ()),
    "akan": ("african_heritage", "west_african", ()),
    "fulbe": ("african_heritage", "west_african", ()),
    "bassa": ("african_heritage", "west_african", ()),
    "ovimbundu": ("african_heritage", "southern_african", ()),
    "equatorial_bantu": ("african_heritage", "central_african", ()),
    "amhara": ("african_heritage", "east_african", ()),
    "somali": ("african_heritage", "east_african", ()),
    "zulu": ("african_heritage", "southern_african", ()),
    "hawaiian": ("indigenous_oceanic_heritage", "polynesian", ()),
    "maori": ("indigenous_oceanic_heritage", "polynesian", ()),
}

_FALLBACK_RELIGION_HERITAGE = {
    "protestant": "heritage_christian",
    "catholic": "heritage_christian",
    "orthodox": "heritage_christian",
    "oriental_orthodox": "heritage_christian",
    "sunni": "heritage_islamic",
    "shiite": "heritage_islamic",
    "ibadi": "heritage_islamic",
    "mahayana": "heritage_eastern",
    "theravada": "heritage_eastern",
    "gelugpa": "heritage_eastern",
    "shinto": "heritage_eastern",
    "confucian": "heritage_eastern",
    "hindu": "heritage_eastern",
    "sikh": "heritage_eastern",
    "jewish": "heritage_jewish",
    "animist": "heritage_indigenous",
    "atheist": "heritage_atheist",
}


def _load_culture_traits():
    """解析 game/common/cultures/*.txt → {culture_key: (heritage, language, traditions_set)}。
    离线/无 GAME_DIR 时自动合并 _FALLBACK_CULTURE_TRAITS。"""
    global _CULTURE_TRAITS_CACHE
    if _CULTURE_TRAITS_CACHE is not None:
        return _CULTURE_TRAITS_CACHE
    out = {k: (h, l, set(tr)) for k, (h, l, tr) in _FALLBACK_CULTURE_TRAITS.items()}
    try:
        import glob
        for fn in sorted(glob.glob(os.path.join(CULTURE_FILES, "*.txt"))):
            with open(fn, "rb") as fp:
                raw = fp.read()
            for cname, block in _clausewitz_blocks(raw):
                her, lang, trads = None, None, set()
                mh = re.search(rb'\bheritage\s*=\s*([a-z0-9_]+)', block)
                if mh:
                    her = mh.group(1).decode()
                ml = re.search(rb'\blanguage\s*=\s*([a-z0-9_]+)', block)
                if ml:
                    lang = ml.group(1).decode()
                mt = re.search(rb'\btraditions\s*=\s*\{([^}]*)\}', block)
                if mt:
                    for tok in re.findall(rb'[a-z0-9_]+', mt.group(1)):
                        trads.add(tok.decode())
                # 兼容旧版 traits = { ... } 写法
                mtr = re.search(rb'\btraits\s*=\s*\{([^}]*)\}', block)
                if mtr:
                    for tok in re.findall(rb'[a-z0-9_]+', mtr.group(1)):
                        t = tok.decode()
                        if t.endswith("_heritage") and not her:
                            her = t
                        elif not lang:
                            lang = t
                        else:
                            trads.add(t)
                if her or lang or trads:
                    out[cname] = (her, lang, trads)
    except Exception:
        pass
    _CULTURE_TRAITS_CACHE = out
    return out


def _load_religion_traits():
    """解析 game/common/religions/*.txt → {religion_key: heritage}。"""
    global _RELIGION_TRAITS_CACHE
    if _RELIGION_TRAITS_CACHE is not None:
        return _RELIGION_TRAITS_CACHE
    out = dict(_FALLBACK_RELIGION_HERITAGE)
    try:
        import glob
        rdir = os.path.join(GAME_DIR, "game", "common", "religions") if GAME_DIR else ""
        if rdir and os.path.isdir(rdir):
            for fn in sorted(glob.glob(os.path.join(rdir, "*.txt"))):
                with open(fn, "rb") as fp:
                    raw = fp.read()
                for rname, block in _clausewitz_blocks(raw):
                    mh = re.search(rb'\bheritage\s*=\s*([a-z0-9_]+)', block)
                    if mh:
                        out[rname] = mh.group(1).decode()
                    else:
                        mtr = re.search(rb'\btraits\s*=\s*\{([^}]*)\}', block)
                        if mtr:
                            toks = [t.decode() for t in re.findall(rb'[a-z0-9_]+', mtr.group(1))]
                            if toks:
                                out[rname] = toks[0]
    except Exception:
        pass
    _RELIGION_TRAITS_CACHE = out
    return out


def _parse_cultural_communities(data, state_ids=None):
    """扫描 cultural_communities.database (按 state_ids 过滤)。
    返回 (delta_map, by_state):
      delta_map: {(state_id, culture_id): acceptance_delta}
      by_state:  {state_id: [{"culture_id", "state", "date", "acceptance_delta"}, ...]}。"""
    delta_map = {}
    by_state = {}
    if not data:
        return delta_map, by_state
    idx = data.find(b'"cultural_communities"')
    if idx < 0:
        return delta_map, by_state
    db = data.find(b'"database"', idx)
    if db < 0:
        return delta_map, by_state
    ob = data.find(b'{', db)
    if ob < 0:
        return delta_map, by_state
    end_all = _object_end(data, ob)
    sid_set = set(state_ids) if state_ids is not None else None
    _CC_RE = re.compile(rb'"\d+":\{')
    _ST_RE = re.compile(rb'"state":(\d+)')
    j = ob + 1
    while j < end_all:
        mt = _CC_RE.search(data, j, end_all)
        if not mt:
            break
        ob2 = mt.end() - 1
        head = data[ob2:min(ob2 + 240, end_all)]
        if sid_set is not None:
            ms = _ST_RE.search(head)
            if not ms or int(ms.group(1)) not in sid_set:
                nxt = data.find(b'}', ob2)
                j = (nxt + 1) if nxt >= 0 else end_all
                continue
        raw, end = extract_json_object(data, ob2)
        if not raw:
            break
        try:
            obj = json.loads(raw)
        except Exception:
            j = end
            continue
        if isinstance(obj, dict):
            st = obj.get("state")
            cul = obj.get("culture")
            if st is not None and cul is not None:
                if sid_set is None or st in sid_set:
                    delta = obj.get("acceptance_delta") or 0
                    if isinstance(delta, (int, float)):
                        delta_map[(st, cul)] = delta
                    by_state.setdefault(st, []).append({
                        "culture_id": cul,
                        "state": st,
                        "date": obj.get("date"),
                        "acceptance_delta": delta,
                    })
        j = end
    return delta_map, by_state


def _acceptance_status_from_score(score):
    """V3 1.8+/1.15 接受度分数 (0~100) → 五档枚举 key (对齐 journal.ACCEPTANCE_NAMES)。"""
    if score >= 80:
        return "full_acceptance"
    if score >= 60:
        return "second_rate_citizen"
    if score >= 40:
        return "open_prejudice"
    if score >= 20:
        return "cultural_erasure"
    return "violent_hostility"


def _infer_pop_acceptance(pop, active_laws=None, primary_culture_keys=None,
                          state_religion=None, is_homeland=False,
                          cc_delta=0, culture_key=None):
    """V3 1.15 POP 接受度确定性推断 (兼容旧存档 acceptance_data)。

    若 pop 自带非推断的 acceptance_data.acceptance_status 则优先保留;
    否则按现行公民权法 × 政教法 × 文化/宗教亲缘 × 本土加成(+10) + 社区偏置
    计算 0~100 接受度分并返回 (status, score, culture_score, religion_score)。"""
    existing = pop.get("acceptance_data") or {}
    if existing.get("acceptance_status") and not existing.get("inferred"):
        return (existing.get("acceptance_status"),
                existing.get("acceptance_value"),
                existing.get("culture_score"),
                existing.get("religion_score"))
    law_set = set(active_laws or [])
    citizenship = next((l for l in _POOL_CITIZENSHIP_LAWS if l in law_set),
                       "law_national_supremacy")
    church = next((l for l in _POOL_CHURCH_LAWS if l in law_set),
                  "law_freedom_of_conscience")
    prim_keys = set(k for k in (primary_culture_keys or ()) if k)
    ck = culture_key or culture_id_to_key(pop.get("culture"))
    ctraits = _load_culture_traits()
    rtraits = _load_religion_traits()

    # 1) 文化基础分
    is_prim = bool(ck and ck in prim_keys)
    if is_prim:
        c_score = 100
    else:
        same_heritage = False
        share_non_heritage = False
        if ck and ck in ctraits and prim_keys:
            ch, cl, ct = ctraits[ck]
            for pk in prim_keys:
                pt = ctraits.get(pk)
                if not pt:
                    continue
                ph, pl, ptr = pt
                if ch and ph and ch == ph:
                    same_heritage = True
                if (cl and pl and cl == pl) or (ct and ptr and (ct & ptr)):
                    share_non_heritage = True
        if citizenship == "law_ethnostate":
            c_score = 0
        elif citizenship in ("law_national_supremacy", "law_official_nationality"):
            if same_heritage and share_non_heritage:
                c_score = 60
            elif same_heritage or share_non_heritage:
                c_score = 20
            else:
                c_score = 0
        elif citizenship == "law_racial_segregation":
            if same_heritage:
                c_score = 60
            elif share_non_heritage:
                c_score = 20
            else:
                c_score = 0
        elif citizenship == "law_cultural_exclusion":
            if same_heritage and share_non_heritage:
                c_score = 80
            elif same_heritage or share_non_heritage:
                c_score = 60
            else:
                c_score = 20
        elif citizenship == "law_multicultural":
            c_score = 80 if (same_heritage or share_non_heritage) else 75
        elif citizenship == "law_subjecthood":
            if same_heritage and share_non_heritage:
                c_score = 60
            elif same_heritage or share_non_heritage:
                c_score = 50
            else:
                c_score = 40
        else:
            c_score = 40

    homeland_bonus = 10 if (is_homeland and not is_prim) else 0
    c_total = c_score + homeland_bonus

    # 2) 宗教修正分
    pop_rel = pop.get("religion")
    eff_state_rel = "atheist" if church == "law_state_atheism" else state_religion
    if church == "law_state_atheism":
        r_score = 15 if pop_rel == "atheist" else -10
    elif church == "law_total_separation":
        r_score = 10
    elif church == "law_state_religion":
        if pop_rel and eff_state_rel and pop_rel == eff_state_rel:
            r_score = 25
        elif (pop_rel and eff_state_rel
              and rtraits.get(pop_rel) and rtraits.get(pop_rel) == rtraits.get(eff_state_rel)):
            r_score = 5
        else:
            r_score = -15
    elif church == "law_freedom_of_conscience":
        if pop_rel and eff_state_rel and pop_rel == eff_state_rel:
            r_score = 15
        elif (pop_rel and eff_state_rel
              and rtraits.get(pop_rel) and rtraits.get(pop_rel) == rtraits.get(eff_state_rel)):
            r_score = 5
        else:
            r_score = -5
    else:
        r_score = 0

    delta = int(round(cc_delta)) if isinstance(cc_delta, (int, float)) else 0
    score = max(0, min(100, int(round(c_total + delta + r_score))))
    status = _acceptance_status_from_score(score)
    return status, score, c_total, r_score

def _matching_brace(text, open_idx):
    """返回与 text[open_idx] 处左花括号配对的右花括号下标。"""
    depth = 0
    for i in range(open_idx, len(text)):
        ch = text[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
    return len(text)

# 国家旗帜色缓存: {TAG: (r, g, b)}; 来源 game/common/country_definitions/*.txt
_COUNTRY_COLOR_CACHE = None


def build_country_color_map():
    """建立 TAG → (r,g,b) 国家色映射 (数据源 country_definitions 的 color = {...})。
    解析失败/目录缺失返回 {}; 动态国家 (D00-D99) 多无固定 color, 由调用方兜底。"""
    global _COUNTRY_COLOR_CACHE
    if _COUNTRY_COLOR_CACHE is not None:
        return _COUNTRY_COLOR_CACHE
    out = {}
    base = (os.path.join(GAME_DIR, "game", "common", "country_definitions")
            if GAME_DIR else "")
    if base and os.path.isdir(base):
        try:
            for fn in sorted(os.listdir(base)):
                if not fn.endswith(".txt"):
                    continue
                txt = open(os.path.join(base, fn), encoding="utf-8-sig",
                           errors="replace").read()
                for m in re.finditer(r"(?:^|\n)([A-Z]{3})\s*=\s*\{", txt):
                    tag = m.group(1)
                    head = txt[m.start():m.start() + 600]
                    cm = re.search(r"\bcolor\s*=\s*\{\s*(\d+)\s+(\d+)\s+(\d+)",
                                   head)
                    if cm:
                        out[tag] = tuple(int(x) for x in cm.groups())
        except Exception:
            pass
    _COUNTRY_COLOR_CACHE = out
    return out


def _country_color(tag):
    """TAG → (r,g,b); 无固定色的动态国 (D00-D99) 用确定性哈希兜底色,
    保证同年结果稳定可复现。"""
    c = build_country_color_map().get(tag)
    if c:
        return c
    # 确定性兜底: 把 TAG 哈希到一组低饱和色板
    _FALLBACK = ((120, 120, 130), (140, 120, 100), (110, 135, 120),
                 (135, 125, 145), (125, 140, 150), (150, 130, 130))
    h = sum(ord(ch) for ch in str(tag or "?")) if tag else 0
    return _FALLBACK[h % len(_FALLBACK)]

def _homeland_dirs():
    """本土定义目录: 原版 + 当前 playset 已启用的 mod (mod 覆盖原版)。
    只读取 content_load.json 的 enabledMods, 避免把已安装但未启用的 mod
    (如 Divergences) 的本土定义混入, 导致与游戏内实际生效不一致。"""
    dirs = [HOMELAND_STATES_DIR]
    for base in _enabled_mod_dirs():
        p = os.path.join(base, "common", "history", "states")
        if os.path.isdir(p):
            dirs.append(p)
    return dirs

def build_homeland_map():
    """建立 州域 key → 该州域视为本土的 culture key 集合。
    数据源: common/history/states/*.txt 的 s:STATE_X = { ... add_homeland = cu:xxx ... }。
    后加载的 mod 覆盖原版同名州域条目。"""
    global _HOMELAND_CACHE
    if _HOMELAND_CACHE is not None:
        return _HOMELAND_CACHE
    hm = {}
    for base in _homeland_dirs():
        for fn in sorted(os.listdir(base)):
            if not fn.endswith(".txt"):
                continue
            try:
                with open(os.path.join(base, fn), encoding="utf-8-sig") as fp:
                    text = fp.read()
            except Exception:
                continue
            for m in re.finditer(r"s:([A-Z][A-Z0-9_]*)\s*=\s*\{", text):
                end = _matching_brace(text, m.end() - 1)
                block = text[m.end():end]
                cults = set(re.findall(r"add_homeland\s*=\s*cu:([a-z_]+)", block))
                if cults:
                    hm[m.group(1)] = cults
    _HOMELAND_CACHE = hm
    return hm

def _load_game_goods_table():
    """游戏 1.15 的完整商品表 (54 种, copper 在 lead 之后)。"""
    global _GOODS_GAME_TABLE
    if _GOODS_GAME_TABLE is not None:
        return _GOODS_GAME_TABLE
    order, cost, zh, cat, tq = [], {}, {}, {}, {}
    try:
        import glob
        for fn in sorted(glob.glob(os.path.join(GOODS_DIR, "*.txt"))):
            cur = None
            with open(fn, encoding="utf-8-sig") as fp:
                for line in fp:
                    m = re.match(r"^([a-z_]+)\s*=\s*\{", line)
                    if m:
                        cur = m.group(1)
                        if cur not in order:
                            order.append(cur)
                        continue
                    mc = re.match(r"^\s*cost\s*=\s*([0-9.]+)", line)
                    if mc and cur:
                        cost[cur] = float(mc.group(1))
                    mcat = re.match(r"^\s*category\s*=\s*([a-z_]+)", line)
                    if mcat and cur:
                        cat[cur] = mcat.group(1)
                    mt = re.match(r"^\s*traded_quantity\s*=\s*([0-9.]+)", line)
                    if mt and cur:
                        tq[cur] = float(mt.group(1))
    except Exception:
        pass
    for loc_dir in _loc_dirs():
        try:
            for fn in os.listdir(loc_dir):
                if not fn.endswith(".yml"):
                    continue
                with open(os.path.join(loc_dir, fn), encoding="utf-8-sig",
                          errors="replace") as fp:
                    for line in fp:
                        m = re.match(
                            r"\s*([a-z0-9_-]+):\s*\"([^\"]+)\"\s*(?:#.*)?$", line)
                        if m and m.group(1) in order:
                            zh[m.group(1)] = m.group(2).strip()
        except Exception:
            pass
    _GOODS_GAME_TABLE = {"order": order, "cost": cost, "zh": zh, "cat": cat,
                         "tq": tq}
    return _GOODS_GAME_TABLE


def _save_goods_count(data):
    """存档商品数: price report 的 goods 条数 (旧档 53 / 1.15 起 54)。"""
    try:
        idx = data.find(b'"current_price_report"')
        if idx < 0:
            return 0
        ob = data.find(b'{', idx)
        raw, _ = extract_json_object(data, ob)
        obj = json.loads(raw)
        return len(obj.get("goods") or {})
    except Exception:
        return 0


def set_goods_count_from_melt(data):
    """按熔件判定商品序 (旧档 53 / 新档 54), 供 build_goods_map 选择映射。"""
    global _GOODS_COUNT
    n = _save_goods_count(data)
    if n:
        _GOODS_COUNT = n


def build_goods_map(count=None):
    """建立 商品id → key / key → 基准价(cost) / key → 中文名 / key → 分类(cat)
    / key → traded_quantity 映射。
    商品 id 按 common/goods 文件顺序递增, 与存档 price report / pop_needs 权重一致。

    count 为存档商品数: 53 时剔除 1.15 新增的 copper (插在 lead 之后, 会使旧档
    id 27 以后整体错位); 54 或未判定时用完整游戏表。"""
    table = _load_game_goods_table()
    n = _GOODS_COUNT if count is None else count
    key = n if n in (53, 54) else 0
    cached = _GOODS_CACHE.get(key)
    if cached is not None:
        return cached
    order = list(table["order"])
    if key == 53 and "copper" in order:
        order.remove("copper")
    out = {"order": order, "cost": table["cost"],
           "zh": table["zh"], "cat": table["cat"], "tq": table["tq"]}
    _GOODS_CACHE[key] = out
    return out


# ---------------------------------------------------------------------------
# 工业品产业链 (游戏 common 数据): 建筑 → PM组 → 生产方法 → 投入/产出商品。
# 供「从货架里长出来的」只选「至少经过两个环节」的加工品,
# 保证有上游原料建筑可写 (如 铁矿→铁→工具 / 谷物→加工食品)。
# ---------------------------------------------------------------------------

BUILDINGS_DIR = os.path.join(GAME_DIR, "game", "common", "buildings") if GAME_DIR else ""
PM_DIR = (os.path.join(GAME_DIR, "game", "common", "production_methods")
          if GAME_DIR else "")
PMG_DIR = (os.path.join(GAME_DIR, "game", "common", "production_method_groups")
           if GAME_DIR else "")
INDUSTRIAL_BUILDING_GROUPS = ("bg_manufacturing", "bg_light_industry",
                              "bg_heavy_industry", "bg_military_industry")

_GOODS_CHAIN_CACHE = None
_CONSUMER_GOODS_CACHE = None
_PM_EMPLOYMENT_CACHE = None
POP_NEEDS_DIR = os.path.join(GAME_DIR, "game", "common", "pop_needs") if GAME_DIR else ""


def _parse_braced_blocks(text):
    """把 paradox 文本里 name = { ... } 顶层块拆成 (name, 块内文本)。"""
    n = len(text)
    i = 0
    while i < n:
        m = re.search(r"^([a-z0-9_]+)\s*=\s*\{", text[i:], re.M)
        if not m:
            break
        name = m.group(1)
        start = i + m.end() - 1
        depth = 0
        j = start
        while j < n:
            c = text[j]
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        yield name, text[start + 1:j]
        i = j + 1


def _game_dirs(vanilla, sub):
    """解析游戏数据时扫描的目录: 原版 + 已启用 mod 的对应子目录 (mod 覆盖原版)。"""
    dirs = [vanilla]
    for base in _enabled_mod_dirs():
        p = os.path.join(base, sub)
        if os.path.isdir(p):
            dirs.append(p)
    return dirs


def _load_goods_chain():
    """解析建筑/生产方法 → ({good: {producers, inputs}}, industrial_goods)。
    只统计工业分组建筑的生产方法; industrial_goods = 有原料投入的产出品。"""
    global _GOODS_CHAIN_CACHE
    if _GOODS_CHAIN_CACHE is not None:
        return _GOODS_CHAIN_CACHE
    import glob as _glob
    building_groups = {}
    for d in _game_dirs(BUILDINGS_DIR, "common/buildings"):
        for fn in _glob.glob(os.path.join(d, "*.txt")):
            try:
                text = open(fn, encoding="utf-8-sig", errors="replace").read()
            except Exception:
                continue
            for name, body in _parse_braced_blocks(text):
                if not name.startswith("building_"):
                    continue
                group = re.search(r"\bbuilding_group\s*=\s*([a-z0-9_]+)", body)
                pmgs = re.search(r"\bproduction_method_groups\s*=\s*\{(.*?)\}",
                                 body, re.S)
                building_groups[name] = {
                    "group": group.group(1) if group else "",
                    "pmgs": re.findall(r"([a-z0-9_]+)", pmgs.group(1))
                            if pmgs else [],
                }
    pmg_to_pms = {}
    for d in _game_dirs(PMG_DIR, "common/production_method_groups"):
        for fn in _glob.glob(os.path.join(d, "*.txt")):
            try:
                text = open(fn, encoding="utf-8-sig", errors="replace").read()
            except Exception:
                continue
            for name, body in _parse_braced_blocks(text):
                m = re.search(r"\bproduction_methods\s*=\s*\{(.*?)\}", body, re.S)
                if m:
                    pmg_to_pms[name] = re.findall(r"([a-z0-9_]+)", m.group(1))
    pm_io = {}
    for d in _game_dirs(PM_DIR, "common/production_methods"):
        for fn in _glob.glob(os.path.join(d, "*.txt")):
            try:
                text = open(fn, encoding="utf-8-sig", errors="replace").read()
            except Exception:
                continue
            for name, body in _parse_braced_blocks(text):
                ins, outs = set(), set()
                for m in re.finditer(r"goods_input_([a-z0-9_]+)_add\s*=\s*(-?[0-9.]+)",
                                     body):
                    try:
                        if float(m.group(2)) > 0:
                            ins.add(m.group(1))
                    except ValueError:
                        pass
                for m in re.finditer(r"goods_output_([a-z0-9_]+)_add\s*=\s*(-?[0-9.]+)",
                                     body):
                    try:
                        if float(m.group(2)) > 0:
                            outs.add(m.group(1))
                    except ValueError:
                        pass
                if ins or outs:
                    pm_io[name] = {"inputs": ins, "outputs": outs}
    chain = {}
    for bname, b in building_groups.items():
        if b["group"] not in INDUSTRIAL_BUILDING_GROUPS:
            continue
        ins, outs = set(), set()
        for pmg in b["pmgs"]:
            for pm in pmg_to_pms.get(pmg, []):
                io = pm_io.get(pm)
                if io:
                    ins |= io["inputs"]
                    outs |= io["outputs"]
        for g in outs:
            chain.setdefault(g, {"producers": set(), "inputs": set()})
            chain[g]["producers"].add(bname)
            chain[g]["inputs"] |= ins
    industrial = {g for g, info in chain.items() if info["inputs"]}
    _GOODS_CHAIN_CACHE = (chain, industrial)
    return _GOODS_CHAIN_CACHE


def _load_consumer_goods():
    """pop 可直接消费的商品集合 (common/pop_needs 的 goods/default 字段)。"""
    global _CONSUMER_GOODS_CACHE
    if _CONSUMER_GOODS_CACHE is not None:
        return _CONSUMER_GOODS_CACHE
    goods = set()
    import glob as _glob
    for d in _game_dirs(POP_NEEDS_DIR, "common/pop_needs"):
        for fn in _glob.glob(os.path.join(d, "*.txt")):
            try:
                text = open(fn, encoding="utf-8-sig", errors="replace").read()
            except Exception:
                continue
            goods |= set(re.findall(r"(?:^|\s)(?:goods|default)\s*=\s*([a-z_]+)",
                                    text))
    _CONSUMER_GOODS_CACHE = goods
    return goods


def _pool_is_consumer_good(good_key):
    """商品是否可直接被 POP 消费；游戏文件缺失时按已知需求表兜底。"""
    if not good_key:
        return False
    try:
        goods = _load_consumer_goods()
    except Exception:
        goods = set()
    if goods:
        return good_key in goods
    return good_key in _POOL_NEED_INFO or good_key in _POOL_SHELF_FALLBACK_GOODS


def _load_pm_employment():
    """生产方法 → {职业: 每级雇佣数}: 解析 building_modifiers.level_scaled 中
    building_employment_<type>_add (每级满编雇佣, 游戏文件口径)。"""
    global _PM_EMPLOYMENT_CACHE
    if _PM_EMPLOYMENT_CACHE is not None:
        return _PM_EMPLOYMENT_CACHE
    out = {}
    import glob as _glob
    for d in _game_dirs(PM_DIR, "common/production_methods"):
        for fn in _glob.glob(os.path.join(d, "*.txt")):
            try:
                text = open(fn, encoding="utf-8-sig", errors="replace").read()
            except Exception:
                continue
            for name, body in _parse_braced_blocks(text):
                m = re.search(r"\blevel_scaled\s*=\s*\{(.*?)\}", body, re.S)
                if not m:
                    continue
                emp = {}
                for e in re.finditer(r"building_employment_([a-z]+)_add\s*=\s*([0-9.]+)",
                                     m.group(1)):
                    emp[e.group(1)] = emp.get(e.group(1), 0.0) + float(e.group(2))
                if emp:
                    out[name] = emp
    _PM_EMPLOYMENT_CACHE = out
    return out


def _pool_building_employment(obj, pm_emp, pops=None, bid=None):
    """建筑 → ({职业: 雇佣数}, 是否满编口径)。
    建筑信息默认统计实际在该建筑工作的 POP (按职业汇总 workforce);
    无 POP 数据时退回按活跃生产方法每级雇佣 × 等级计算满编人数
    (游戏文件口径, 逻辑保留)。"""
    if pops and bid is not None:
        agg = {}
        for _pid, o in pops.items():
            if o.get("workplace") != bid:
                continue
            t = o.get("type")
            wf = o.get("workforce")
            if t and isinstance(wf, (int, float)):
                agg[t] = agg.get(t, 0.0) + wf
        if agg:
            return agg, False
    lv = obj.get("levels")
    if isinstance(lv, (int, float)) and lv > 0:
        out = {}
        for pm in (obj.get("production_methods") or []):
            e = pm_emp.get(pm) or {}
            for t, v in e.items():
                out[t] = out.get(t, 0.0) + v
        if out:
            return {t: v * lv for t, v in out.items()}, True
    return {}, False


def _pool_btype_kind(bts):
    """建筑类型列表 → 上游/生产环节形态 (mine/field/forest/fishing/None)。"""
    for t in bts:
        if "_mine" in (t or ""):
            return "mine"
    for t in bts:
        if any(x in (t or "") for x in ("_plantation", "_farm", "_ranch",
                                        "_orchard", "_pasture")):
            return "field"
    for t in bts:
        if "_logging" in (t or ""):
            return "forest"
    for t in bts:
        if "_fishing" in (t or "") or "_whaling" in (t or ""):
            return "fishing"
    return None


def _resolve_loc_template(value, loc, depth=0):
    """解析本地化模板值中的 $KEY$ 引用 (如 $HUB_NAME_STATE_X_city$)。"""
    if not isinstance(value, str) or "$" not in value or depth > 5:
        return value
    def repl(m):
        key = m.group(1)
        if key in loc:
            return _resolve_loc_template(loc[key], loc, depth + 1)
        return m.group(0)
    return re.sub(r"\$([A-Za-z_][A-Za-z_0-9]*)\$", repl, value)


def _resolve_loc_prose(value, loc=None):
    """展开 V3 本地化散文文本中的宏/引用/格式标签, 返回干净中文散文。

    处理顺序:
      1. 裁去 '\\n\\n@information!...' 游戏机制提示后缀;
      2. 展开 [GetLawType/GetCulture/GetInstitutionType/GetAmendmentType('key').GetName*]、
         [Concept('key', 'text')] 与 [concept_xxx];
      3. 递归展开 $KEY$ (兼容 $KEY|flag$ 修饰符);
      4. 清除 Paradox 格式标签 (#STYLE / #!) 与图标标签 (@icon!)。
    """
    if not isinstance(value, str) or not value:
        return value or ""
    s = value.replace("\\n", "\n")
    s = re.sub(r"\n{2,}@information!.*$", "", s, flags=re.S)
    if loc is None:
        loc = _load_loc_all() or {}
    def _repl_get(m):
        key = m.group(1)
        return str(loc.get(key) or key)
    s = re.sub(
        r"\[Get(?:LawType|Culture|InstitutionType|AmendmentType|InterestGroupVariant|PartyType)\('([^']+)'\)\.GetName(?:NoFormatting)?\]",
        _repl_get,
        s,
    )
    s = re.sub(r"\[Concept\('[^']+',\s*'([^']*)'\)\]", r"\1", s)
    def _repl_concept(m):
        key = m.group(1)
        return str(loc.get(key) or key)
    s = re.sub(r"\[(concept_[A-Za-z_0-9]+)\]", _repl_concept, s)
    for _ in range(6):
        if "$" not in s:
            break
        prev = s
        def _repl_dollar(m):
            key = m.group(1)
            val = loc.get(key)
            if val is not None:
                return str(val)
            return m.group(0)
        s = re.sub(r"\$([A-Za-z_][A-Za-z_0-9]*)(?:\|[^$]*)?\$", _repl_dollar, s)
        if s == prev:
            break
    s = re.sub(r"\[(concept_[A-Za-z_0-9]+)\]", _repl_concept, s)
    s = re.sub(r"@[A-Za-z_0-9]+!", "", s)
    s = re.sub(r"#(?:!|[A-Za-z_][A-Za-z_0-9;]*\s)", "", s)
    return s.strip()

def _brace_block(text, open_idx):
    """返回从 '{' 下标开始的配对大括号内容 (含两端); 不配对返回 ""。"""
    depth = 0
    for i in range(open_idx, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return text[open_idx:i + 1]
    return ""


def _load_province_id_by_color():
    """省份颜色 (十进制, 如 xF080A0 → 15761568) → 存档省份 id。

    数据源: 游戏 tools/mapeditor/map_editor_status.txt 首个 completed 块,
    其条目按省份 id 升序导出, 即条目顺序就是省份 id。
    """
    global _PROVINCE_ID_BY_COLOR
    if _PROVINCE_ID_BY_COLOR is not None:
        return _PROVINCE_ID_BY_COLOR
    mapping = {}
    try:
        with open(MAP_EDITOR_STATUS, encoding="utf-8-sig") as fp:
            txt = fp.read()
        i = txt.find("completed={")
        if i >= 0:
            body = _brace_block(txt, txt.find("{", i))
            for j, n in enumerate(re.findall(r"\b(\d+)\s*=", body)):
                mapping[int(n)] = j
    except Exception:
        pass
    _PROVINCE_ID_BY_COLOR = mapping
    return mapping


def _region_hub_keys():
    """州域 key → hub 省份键: {STATE_XXX: {city/port/farm/mine/wood: 'xHEX'}}。

    解析 map_data/state_regions/*.txt 的 city/port/farm/mine/wood 字段;
    目录缺失/解析失败返回 {}。
    """
    global _REGION_HUB_KEYS
    if _REGION_HUB_KEYS is not None:
        return _REGION_HUB_KEYS
    out = {}
    try:
        if not os.path.isdir(STATE_REGIONS_DIR):
            _REGION_HUB_KEYS = out
            return out
        for fn in sorted(os.path.join(STATE_REGIONS_DIR, n)
                         for n in os.listdir(STATE_REGIONS_DIR)
                         if n.endswith(".txt")):
            with open(fn, encoding="utf-8-sig") as fp:
                txt = fp.read()
            for m in re.finditer(r"\b(STATE_[A-Z0-9_]+)\s*=\s*\{", txt):
                body = _brace_block(txt, m.end() - 1)
                hubs = {}
                for hub in HUB_ORDER:
                    hm = re.search(r"\b" + hub +
                                   r'\s*=\s*"(x[0-9A-Fa-f]{6})"', body)
                    if hm:
                        hubs[hub] = hm.group(1)
                if hubs:
                    out[m.group(1)] = hubs
    except Exception:
        pass
    _REGION_HUB_KEYS = out
    return out


def _province_hub_types():
    """存档省份 id → hub 类型 (city/port/farm/mine/wood); 仅 hub 省份有映射。

    由 state_regions 的 hub 省份键 + 颜色→id 表拼出; 同一省份兼作多类 hub
    (如城市兼农场) 时按 HUB_ORDER 优先取首个 (city)。
    """
    global _PROVINCE_HUB_TYPES
    if _PROVINCE_HUB_TYPES is not None:
        return _PROVINCE_HUB_TYPES
    pid_by_color = _load_province_id_by_color()
    out = {}
    for hubs in _region_hub_keys().values():
        for hub, key in hubs.items():
            try:
                pid = pid_by_color.get(int(key[1:], 16))
            except ValueError:
                pid = None
            if pid is not None and pid not in out:
                out[pid] = hub
    _PROVINCE_HUB_TYPES = out
    return out


def _owned_state_provinces(state_obj):
    """州对象 provinces 字段 → 占有省份 id 列表 (多个 [起点, 额外数] 区间对)。"""
    provs = (state_obj.get("provinces") or {}).get("provinces") or []
    out = []
    for i in range(0, len(provs) - 1, 2):
        first, extra = provs[i], provs[i + 1]
        out.extend(range(first, first + extra + 1))
    return out


def _hub_province_owned(state_obj, hub_type):
    """hub 类型对应的州域 hub 省份是否在本州占有省份内。
    州对象缺失 / hub 键缺失 / 省份映射失败时按 True 处理 (沿用原取名, 不误伤普通州)。"""
    if not state_obj or hub_type not in HUB_ORDER:
        return True
    key = (_region_hub_keys().get(state_obj.get("region") or "") or {}).get(hub_type)
    if not key:
        return True
    try:
        prov = _load_province_id_by_color().get(int(key[1:], 16))
    except ValueError:
        return True
    if prov is None:
        return True
    return prov in _owned_state_provinces(state_obj)


def _hub_name_for(state_obj, hub_type):
    """州内某 hub 类型的显示名 (分治州校正)。

    普通州 (hub 省份归本州): 与原逻辑一致。分治州: 若该 hub 类型的省份
    属别国 (如卢卡的伐木营地 → wood hub 在帕尔马), 回退到本州首都省所在
    hub 名 (该国自己那块地的 hub); 本州不占有任何 hub 省份时返回 None
    (不把别国 hub 名安在别国分治州的建筑上)。
    """
    if not state_obj or hub_type not in HUB_ORDER:
        return None
    hubs = _hub_names(state_obj)
    idx = HUB_ORDER.index(hub_type)
    if not (0 <= idx < len(hubs)) or not hubs[idx]:
        return None
    if _hub_province_owned(state_obj, hub_type):
        return hubs[idx]
    cap = state_obj.get("capital")
    if cap is not None:
        cap_hub = _province_hub_types().get(cap)
    if cap_hub in HUB_ORDER:
        i2 = HUB_ORDER.index(cap_hub)
        if i2 < len(hubs) and hubs[i2]:
            return hubs[i2]
    return None


def _hub_name_bad(v):
    """hub 名解析失败判定: 空 / 含未替换占位符 / 仍是本地化键或全大写 key。"""
    return (not isinstance(v, str) or not v or "$" in v
            or v.startswith(("HUB_NAME_", "STATE_"))
            or re.fullmatch(r"[A-Z][A-Z0-9_]*", v))


def _state_naming_key(sobj):
    """州对象命名数据 → 当前显示名的本地化 key (如 STATE_SANTO_DOMINGO_french_haiti_whole);
    无命名数据 / 键无效返回 None。

    Victoria 3 1.13+ 开启动态命名 (allow_dynamic_naming) 时, 存档每个州对象
    在 naming_data.localized_name 写入当前显示的州名 key (随所有者文化/命名组变化,
    如海地占有东部时 = 东海地); 旧存档无此字段 → None, 由调用方回退州域静态名。"""
    if not isinstance(sobj, dict):
        return None
    nd = sobj.get("naming_data")
    if not isinstance(nd, dict):
        return None
    k = nd.get("localized_name")
    return k if isinstance(k, str) and k else None


def _resolve_dyn_state_zh(key, loc=None):
    """本地化 key → 动态州名中文; 解析不出 / 仍是键 → None (回退静态名)。"""
    if not key:
        return None
    if loc is None:
        loc = _load_loc_all()
    v = _resolve_loc_template(loc.get(key, key), loc)
    if _hub_name_bad(v):
        return None
    return v


def _state_naming_zh(sobj, loc=None):
    """州对象 → 动态州名中文 (naming_data.localized_name); 无/无效返回 None。"""
    return _resolve_dyn_state_zh(_state_naming_key(sobj), loc)


def _hub_names(state_obj):
    """州对象 → 5 个 hub 名 (city/port/farm/mine/wood 顺序); 缺失项为 None。
    优先 custom_hub_names(玩家改名), 其次 localized_hub_names(动态命名州, 带后缀),
    最后回退默认本地化 key HUB_NAME_<STATE_REGION>_<hub> —— 存档里普通州不写 hub key。"""
    if not state_obj:
        return [None] * 5
    nd = state_obj.get("naming_data") or {}
    keys = nd.get("localized_hub_names") or []
    custom = nd.get("custom_hub_names") or []
    loc = _load_loc_all()
    region = state_obj.get("region") or ""
    out = []
    for i, hub in enumerate(HUB_ORDER):
        c = custom[i] if i < len(custom) else ""
        if c:
            out.append(c)
            continue
        k = keys[i] if i < len(keys) else ""
        if not k and region:
            k = f"HUB_NAME_{region}_{hub}"
        if not k:
            out.append(None)
            continue
        v = _resolve_loc_template(loc.get(k, k), loc)
        if _hub_name_bad(v) and region:
            k2 = f"HUB_NAME_{region}_{hub}"
            if k2 != k:
                v = _resolve_loc_template(loc.get(k2, k2), loc)
        out.append(v if not _hub_name_bad(v) else None)
    return out

def _hub_for_building(btype):
    """建筑类型 key → hub 类别 (city/port/farm/mine/wood); 无法归类返回 None。
    归类规则: 矿山/油井→mine, 伐木场→wood, 港口/船坞/渔业/海军→port,
    农场/种植园/牧场→farm, 其余(城市/工业/政府/铁路等)→city。"""
    if not btype:
        return None
    if btype.endswith("_mine") or btype in ("gold_field", "oil_rig"):
        return "mine"
    if btype.endswith("_logging_camp"):
        return "wood"
    if (btype.endswith(("_wharf", "_whaling_station", "_port", "_shipyard"))
            or "_naval" in btype or "_fishing_village" in btype
            or btype in ("port", "shipyard")):
        return "port"
    if (btype.endswith(("_farm", "_plantation", "_ranch"))
            or "_orchard" in btype or "_pasture" in btype
            or btype == "vineyard"):
        return "farm"
    return "city"

def _consumption_profile(pop_needs_entry, sol, top=None):
    """从州 pop_needs[文化id] 聚合该家庭消费画像。
    返回 {"goods": [{"id","key","name","weight"}], "engel": 0~100}
    方法: 每条需求内部按最大权重归一化使各需求等权, 只统计该 SoL 档位已消费的需求;
    恩格尔系数按 基础食品+加热供暖+简朴衣物 的权重占比估算。
    top 覆盖 config 的 interview_consumption_goods_max (默认 10);
    权重低于 interview_consumption_goods_min_weight (默认 0.05) 的零星商品
    (如低 SoL 人群的电力/服务) 直接剔除, 不展示。
    2026-08-27 (问题7): top/min_weight 随 SoL 分档 (低 SoL 只列主食+生活必需,
    高 SoL 才放开奢侈/服务), 避免穷人家报出十项消费篮子的「统计局」感;
    显式传入 top 时以传参为准 (调用方覆盖)。"""
    gm = build_goods_map()
    order, zh = gm["order"], gm["zh"]
    try:
        _cfg = _journal.load_config()
        if top is None:
            # SoL 分档条目上限 (绝对上限仍受 interview_consumption_goods_max 约束)
            top = 10
            sol_v = sol if isinstance(sol, (int, float)) else None
            for sol_th, n in _BASKET_CAP_BY_SOL:
                if sol_v is None or sol_v < sol_th:
                    top = n
                    break
            cfg_max = _cfg.get("interview_consumption_goods_max")
            if cfg_max not in (None, ""):
                top = min(top, int(cfg_max))
        min_weight = 0.05
        sol_v = sol if isinstance(sol, (int, float)) else None
        for sol_th, w in _BASKET_MINW_BY_SOL:
            if sol_v is None or sol_v < sol_th:
                min_weight = w
                break
        cfg_minw = _cfg.get("interview_consumption_goods_min_weight")
        if cfg_minw not in (None, ""):
            min_weight = max(min_weight, float(cfg_minw))
    except Exception:
        top = 10
        min_weight = 0.05
    entries = (pop_needs_entry or {}).get("pop_need_entry_data") or []
    n_consume = len(entries)
    for sol_th, n in _NEEDS_BY_SOL:
        if sol is None or sol < sol_th:
            n_consume = n
            break
    n_consume = min(n_consume, len(entries))
    agg = {}
    engel_num = 0.0
    engel_den = 0.0
    # Victoria 3 中 popneed_simple_clothing(0) 与 popneed_crude_items(1) 仅属低 SoL 需求,
    # 高 SoL (≥15) 已转为 standard_clothing / household_items; 若继续累加会导致 wood 在
    # crude_items + heating 两项叠加后权重超过 1.0, 反压并挤出 coal/oil/electricity。
    skip_low_needs = isinstance(sol, (int, float)) and sol >= 15
    for idx in range(n_consume):
        if skip_low_needs and idx in (0, 1):
            continue
        ws = entries[idx].get("weights") or {}
        if not ws:
            continue
        mx = max(ws.values()) or 1
        for gid, w in ws.items():
            gid = int(gid)
            v = w / mx
            agg[gid] = agg.get(gid, 0.0) + v
            if idx in _ENGEL_NEED_INDEXES:
                engel_num += v
            engel_den += v
    engel = round(engel_num / engel_den * 100) if engel_den else None
    goods = []
    for gid, w in sorted(agg.items(), key=lambda kv: -kv[1]):
        if w < min_weight:
            break
        if top and len(goods) >= top:
            break
        key = order[gid] if gid < len(order) else None
        goods.append({"id": gid, "key": key,
                      "name": zh.get(key, key or str(gid)) if key else str(gid),
                      "weight": round(w, 3)})
    return {"goods": goods, "engel": engel}

def _price_report_to_map(report):
    """price report 对象 → {商品id: 市价}。"""
    out = {}
    for gid, g in ((report or {}).get("goods") or {}).items():
        if isinstance(g, dict) and isinstance(g.get("value"), (int, float)):
            out[int(gid)] = g["value"]
    return out

def _market_price_map(data, country):
    """玩家所在市场的商品市价 {id: 价格}。
    优先取玩家国家 budget.current_price_report; 缺失时回退 previous_price_report;
    若玩家无本市场报告(附庸/关税同盟), 找市场拥有者的报告。"""
    budget = (country or {}).get("budget") or {}
    prices = _price_report_to_map(budget.get("current_price_report"))
    if not prices:
        prices = _price_report_to_map(budget.get("previous_price_report"))
    if prices:
        return prices
    market_id = (country or {}).get("market")
    if market_id is None:
        return {}
    cm = data.find(b'"country_manager"')
    if cm < 0:
        return {}
    db = data.find(b'"database"', cm)
    ob = data.find(b'{', db)
    cm_end = _object_end(data, ob)
    _IDOBJ = re.compile(rb'"(\d+)":\{')
    pat = ('"market":' + str(market_id) + ',').encode()
    j = ob
    while True:
        m = _IDOBJ.search(data, j, cm_end - 1)
        if not m:
            break
        ob2 = m.start() + len(m.group(0)) - 1
        head = data[ob2:min(ob2 + 800, len(data))]
        if pat in head:
            raw, _ = extract_json_object(data, ob2)
            if raw:
                try:
                    c = json.loads(raw)
                    prices = _price_report_to_map(
                        (c.get("budget") or {}).get("current_price_report")) or \
                        _price_report_to_map(
                            (c.get("budget") or {}).get("previous_price_report"))
                    if prices:
                        return prices
                except Exception:
                    pass
        j = data.find(b'}', ob2) + 1
    return {}

def _extract_trade_summary(ctx, state_ids, price_map, top_n=4, min_share=3.0):
    """玩家各州对外贸易: 出超/入超、年化贸易差额与主要进出口商品占比。

    存档口径: 州对象 trade.goods.<商品id>.value 是「贸易单位」, 1 贸易单位 =
    traded_quantity 个商品单位 (游戏 common/goods 定义), 故商品数量 = value ×
    traded_quantity。排序与占比按「数量 × 当年市价」; 顺逆差额沿用 value × 市价。
    项目对贸易/产出统一按每年 52 周年化,
    因此 balance_value = |出口-进口| × 52 (游戏镑/年), 供报纸写顺差/逆差额。
    """
    gm = build_goods_map()
    order, zh, cost, tq = gm["order"], gm["zh"], gm["cost"], gm["tq"]
    totals = {}
    for sid in state_ids or []:
        obj = ctx.state_object(sid) or {}
        goods = (obj.get("trade") or {}).get("goods") or {}
        if not isinstance(goods, dict):
            continue
        for gid_s, entry in goods.items():
            try:
                gid = int(gid_s)
            except (TypeError, ValueError):
                continue
            val = entry.get("value") if isinstance(entry, dict) else entry
            if not isinstance(val, (int, float)) or not val:
                continue
            key = order[gid] if 0 <= gid < len(order) else str(gid)
            price = price_map.get(gid) or cost.get(key) or 0
            if not price:
                continue
            totals[key] = totals.get(key, 0.0) + val * price
    export = sum(v for v in totals.values() if v > 0)
    imported = -sum(v for v in totals.values() if v < 0)
    if export <= 0 and imported <= 0:
        return None

    def _top(sign):
        pool = sorted(((k, abs(v) * (tq.get(k) or 1.0))
                       for k, v in totals.items() if v * sign > 0),
                      key=lambda kv: -kv[1])
        base = sum(v for _, v in pool)
        out = []
        for k, v in pool[:top_n]:
            share = round(100 * v / base, 1) if base else 0
            if share >= min_share:
                out.append({"name": zh.get(k, k), "share": share})
        return out

    return {
        "status": "出超" if export >= imported else "入超",
        # 年化贸易差额 (游戏镑/年): 报纸只写顺差/逆差额, 不再写倍数。
        "balance_value": round(abs(export - imported) * 52.0, 2),
        # 出口额/进口额之比: 仅作内部分析, 不作金额展示
        "ratio": round(export / imported, 2) if imported else None,
        "exports": _top(1),
        "imports": _top(-1),
    }

_GOV_CACHE = None

def build_gov_map():
    """建立 gov_key → 中文名 映射 (从游戏+已启用 mod 的 simp_chinese 本地化
    读取 gov_ 开头的 key; 兼容数字 key 如 gov_french_2nd_republic_parliamentary
    与版本后缀如 gov_xxx:0)。"""
    global _GOV_CACHE
    if _GOV_CACHE is not None:
        return _GOV_CACHE
    gov = {}
    for loc_dir in _loc_dirs():
        try:
            for fn in os.listdir(loc_dir):
                if not fn.endswith(".yml"):
                    continue
                with open(os.path.join(loc_dir, fn), encoding="utf-8-sig",
                          errors="replace") as fp:
                    for line in fp:
                        m = re.match(
                            r"\s*(gov_[a-z0-9_]+)(?::\d+)?:\s*\"([^\"]+)\"\s*(?:#.*)?$",
                            line)
                        if m:
                            gov[m.group(1)] = m.group(2).strip()
        except Exception:
            pass
    _GOV_CACHE = gov
    return gov

def gov_to_name(gov_key):
    """政体键 → 中文名, 失败则去掉前缀; 值含 $KEY$ 引用时解析到底。"""
    if not gov_key:
        return "未知"
    g = build_gov_map()
    zh = g.get(gov_key, gov_key.replace("gov_", ""))
    if "$" in zh:
        zh = _resolve_loc_template(zh, _load_loc_all())
    return zh

def _get_primary_cultures(data, state_ids):
    """从全局州对象收集 culture key 列表(用于把 pop 的 culture id 映射成可读 key)。
    存档里 pop 用 culture 数字 id, 州用 culture_types_present(key)。此处收集所有出现过的
    key, 按出现频率降序, 供 top culture 匹配。"""
    state_ids = set(state_ids or [])
    keys = []
    # 先精确找玩家州
    for m in re.finditer(rb'"culture_types_present":\[([^\]]*)\]', data):
        pre = data[max(0, m.start() - 300):m.start()]
        m_id = re.findall(rb'"(\d+)":\{', pre)
        if m_id and int(m_id[-1].group(1)) in state_ids:
            for k in re.findall(rb'"([a-z_]+)"', m.group(1)):
                if k.decode() not in keys:
                    keys.append(k.decode())
    return keys

# ---------------------------------------------------------------------------
# Pop 统计: 民族/宗教/职业占比
# ---------------------------------------------------------------------------

def _aggregate_pops(data, state_ids, pops=None):
    """遍历 pops.database, 统计给定州内的民族/宗教/职业占比。
    pop 对象: {type, workforce, dependents, location, culture, religion, ...}
    返回 {cultures, religions, professions, total} 各为 [{"name","count","pct"}]。
    pct 为占总人口的百分比。
    pops 可选: 已解析的 {pid: pop对象} (SaveContext.player_pops), 传入时直接
    复用, 不再扫描 pops.database。"""
    state_ids = set(state_ids or [])
    if not state_ids:
        return {"cultures": [], "religions": [], "professions": []}

    def _top3(d):
        out = []
        for k, v in sorted(d.items(), key=lambda x: -x[1])[:3]:
            out.append({"name": str(k), "count": round(v),
                        "pct": round(v / total * 100, 1) if total else 0})
        return out

    if pops is not None:
        cult = {}
        reli = {}
        prof = {}
        for obj in pops.values():
            if not isinstance(obj, dict):
                continue
            wf = obj.get("workforce") or 0
            dep = obj.get("dependents") or 0
            ptotal = wf + dep
            t = obj.get("type")
            if t:
                prof[t] = prof.get(t, 0) + ptotal
            c = obj.get("culture")
            if isinstance(c, int):
                cult[c] = cult.get(c, 0) + ptotal
            r = obj.get("religion")
            if r:
                reli[r] = reli.get(r, 0) + ptotal
        total = sum(cult.values()) or sum(reli.values()) or sum(prof.values()) or 1
        return {"cultures": _top3(cult), "religions": _top3(reli),
                "professions": _top3(prof), "total": round(total)}

    pop_db = data.find(b'"pops"')
    if pop_db < 0:
        return {"cultures": [], "religions": [], "professions": []}
    db = data.find(b'"database"', pop_db)
    ob = data.find(b'{', db)
    # 逐个 pop 对象 (头 600 字节快速筛州, 命中才完整解析)
    cult = {}
    reli = {}
    prof = {}
    j = ob
    while True:
        i = data.find(b'":{', j)
        if i < 0:
            break
        ob2 = data.find(b'{', i)
        head = data[ob2:min(ob2 + 600, len(data))]
        m_loc = re.search(rb'"location":(\d+)', head)
        if not m_loc or int(m_loc.group(1)) not in state_ids:
            j = data.find(b'}', ob2) + 1
            continue
        m_type = re.search(rb'"type":"([^"]+)"', head)
        m_cult = re.search(rb'"culture":(\d+)', head)
        m_reli = re.search(rb'"religion":"([^"]+)"', head)
        m_wf = re.search(rb'"workforce":([\d.]+)', head)
        m_dep = re.search(rb'"dependents":([\d.]+)', head)
        wf = float(m_wf.group(1)) if m_wf else 0
        dep = float(m_dep.group(1)) if m_dep else 0
        total = wf + dep
        if m_type:
            prof[m_type.group(1).decode()] = prof.get(m_type.group(1).decode(), 0) + total
        if m_cult:
            cult[int(m_cult.group(1))] = cult.get(int(m_cult.group(1)), 0) + total
        if m_reli:
            reli[m_reli.group(1).decode()] = reli.get(m_reli.group(1).decode(), 0) + total
        j = data.find(b'}', ob2) + 1
    total = sum(cult.values()) or sum(reli.values()) or sum(prof.values()) or 1
    return {"cultures": _top3(cult), "religions": _top3(reli),
            "professions": _top3(prof), "total": round(total)}

# ---------------------------------------------------------------------------
# 家庭采访: 随机选一个玩家州的一个 POP, 提取其生活水平/收支/消费结构
# ---------------------------------------------------------------------------

# weekly_budget 13 分量的经验含义 (存档引擎内部顺序, 2026-08-25 全库实采校准):
#   收入: 0=工资, 1=自给产出(农民为主), 2=眷属收入,
#         3=福利救济 (Social Security: 工资低于门槛者的政府补贴),
#         4=分红/投资收入, 5=杂项收入, 6=政府转移支付
#   支出: 7=商品消费, 8=(未用), 9=所得税, 10=人头税, 11=红利税, 12=消费税
#   第10槽=人头税 (Poll Taxes 总称, 含土地税变体: 土地税向农民/农户征收,
#   人均税向非农民征收, 二者并入同一槽位; 任何税收法律下都随税级征收),
#   按总人口征收 (实采: 槽10 与总人口相关 0.908 > 与劳动力相关 0.889)。
#   第12槽=消费税, 仅当存档 taxed_goods 非空 (玩家对指定商品开征) 才征收,
#   按劳动力均摊; taxed_goods 缺失时槽12恒为0, 提示词不得出现「消费税」。
_FAMILY_INCOME_SLOTS = ((0, "工资"), (1, "自给收入"), (2, "眷属收入"),
                        (3, "福利救济"), (4, "分红/投资收入"),
                        (5, "杂项收入"), (6, "政府转移支付"))
_FAMILY_EXPENSE_SLOTS = ((7, "商品消费"), (9, "所得税"), (10, "人头税"),
                         (11, "红利税"), (12, "消费税"))

# 游戏出生/死亡率基础公式常数 (00_defines.txt, NPops 段, 按月)
_GROWTH_MIN_BIRTH = 0.00060
_GROWTH_MAX_BIRTH = 0.00450
_GROWTH_MIN_MORT = 0.00045
_GROWTH_MAX_MORT = 0.00550
_GROWTH_EQ_SOL = 5      # 增长平衡点: 从这起净增长转正
_GROWTH_TRANS_SOL = 10  # 出生率开始下降的 SoL
_GROWTH_MAX_SOL = 15    # 净增长最高点 (仅影响死亡率)
_GROWTH_STABLE_SOL = 25 # 出生/死亡率触底

def _estimate_growth_rates(sol):
    """按游戏定义的分段线性公式, 由生活水平估算每月基础出生率/死亡率。
    返回 (birth_per_month, death_per_month); sol 缺失时返回 (None, None)。
    注意: 这是未含修正器(modifier)的基础率, 仅供报纸行文参考。"""
    if sol is None or not isinstance(sol, (int, float)):
        return None, None
    b_trans = _GROWTH_MAX_BIRTH * 1.0
    r_eq = (_GROWTH_EQ_SOL * (b_trans - _GROWTH_MAX_BIRTH) / _GROWTH_TRANS_SOL
            + _GROWTH_MAX_BIRTH)
    b_growth_max = ((_GROWTH_MAX_SOL - _GROWTH_TRANS_SOL)
                    * (_GROWTH_MIN_BIRTH - b_trans)
                    / (_GROWTH_STABLE_SOL - _GROWTH_TRANS_SOL) + b_trans)
    m_growth_max = b_growth_max * 0.35
    # 出生率
    if sol < _GROWTH_TRANS_SOL:
        birth = _GROWTH_MAX_BIRTH
    elif sol < _GROWTH_STABLE_SOL:
        slope = (_GROWTH_MIN_BIRTH - b_trans) / (_GROWTH_STABLE_SOL - _GROWTH_TRANS_SOL)
        birth = sol * slope - slope * _GROWTH_STABLE_SOL + _GROWTH_MIN_BIRTH
    else:
        birth = _GROWTH_MIN_BIRTH
    # 死亡率
    if sol < _GROWTH_EQ_SOL:
        slope = (r_eq - _GROWTH_MAX_MORT) / _GROWTH_EQ_SOL
        death = sol * slope + _GROWTH_MAX_MORT
    elif sol < _GROWTH_MAX_SOL:
        slope = (m_growth_max - r_eq) / (_GROWTH_MAX_SOL - _GROWTH_EQ_SOL)
        death = sol * slope - slope * _GROWTH_EQ_SOL + r_eq
    elif sol < _GROWTH_STABLE_SOL:
        slope = (_GROWTH_MIN_MORT - m_growth_max) / (_GROWTH_STABLE_SOL - _GROWTH_MAX_SOL)
        death = sol * slope - slope * _GROWTH_STABLE_SOL + _GROWTH_MIN_MORT
    else:
        death = _GROWTH_MIN_MORT
    return round(birth, 6), round(death, 6)


# ---------------------------------------------------------------------------
# 出生/死亡率修正: 污染 / 荒废度 / 卫生与教育机构 / 相关法律 / 生产方式 / 工作条件
# 数值来源: 游戏本体文件
#   - common/static_modifiers/00_code_static_modifiers.txt
#     (state_region_pollution_health / state_region_devastation / working_conditions)
#   - common/laws/00_health_system.txt, 00_rights_of_women.txt,
#     00_childrens_rights.txt, 00_education_system.txt, 00_labor_rights.txt
#   - common/institutions/00_institutions.txt
#   - common/technology/technologies/30_society.txt (modern_sewerage)
#   - common/production_methods/*.txt (生产方式死亡修正)
# ---------------------------------------------------------------------------

# 污染健康影响: 每 1% 污染影响 +0.5% 死亡率 (state_region_pollution_health)
_MORT_PER_POLLUTION_PCT = 0.005
# 荒废度: 每 1 点 +1% 死亡率 (state_region_devastation)
_MORT_PER_DEVASTATION = 0.01
# 卫生机构每级削减污染健康影响 (state_pollution_reduction_health_mult, 按卫生法)
_HEALTH_POLLUTION_REDUCTION = {
    "law_charitable_health_system": -0.10,
    "law_private_health_insurance": -0.10,
    "law_public_health_insurance": -0.15,
}
# 卫生机构直接死亡率修正 (每级, institution_modifier)
_HEALTH_MORTALITY_PER_LEVEL = {
    "law_charitable_health_system": -0.03,
    "law_public_health_insurance": -0.05,
}
# 私人医保: 死亡率随 POP 财富缩放 (每级每财富)
_HEALTH_MORTALITY_WEALTH = -0.002
# 女性权利法对出生率的修正 (state_birth_rate_mult)
_WOMEN_RIGHTS_BIRTH_MULT = {
    "law_no_womens_rights": 0.05,
    "law_women_in_the_fields": -0.10,
    "law_women_in_the_workplace": -0.05,
    "law_womens_suffrage": -0.05,
}
# 童工法对相应职业的死亡率修正 (state_<职业>_mortality_mult)
_CHILD_LABOR_MORTALITY = {
    "law_child_labor_allowed": (("laborers", "machinists", "farmers", "peasants"), 0.05),
    "law_restricted_child_labor": (("laborers", "farmers", "peasants"), 0.02),
}
# 识字率对出生率的惩罚: -0.1 × 识字率, 最高 -0.05 (识字率 >= 50% 封顶)
_LITERACY_BIRTH_PENALTY_SCALE = 0.1
_LITERACY_BIRTH_PENALTY_MAX = 0.05
# 工作安全机构每级削减工作条件死亡率 (building_working_conditions_mult)
_WORKPLACE_SAFETY_PER_LEVEL = -0.2
# 现代下水道科技削减污染健康影响
_SEWERAGE_POLLUTION_REDUCTION = -0.10
# 生产方式死亡率贡献达到该值(≥10%)即视为"高危生产方式" (硝化甘油/剥削压榨等)
_HAZARD_PM_THRESHOLD = 0.10

# 工作条件死亡修正 (来源: working_conditions, 按建筑组 × POP 职业)
_WORKING_CONDITIONS_MORT = {
    ("bg_mining", "laborers"): 0.10, ("bg_mining", "machinists"): 0.05,
    ("bg_mining", "engineers"): 0.02, ("bg_mining", "slaves"): 0.20,
    ("bg_plantations", "laborers"): 0.05, ("bg_plantations", "slaves"): 0.10,
    ("bg_rubber", "laborers"): 0.05, ("bg_rubber", "slaves"): 0.10,
    ("bg_logging", "laborers"): 0.10, ("bg_logging", "machinists"): 0.05,
    ("bg_logging", "engineers"): 0.02, ("bg_logging", "slaves"): 0.20,
    ("bg_oil_extraction", "laborers"): 0.10, ("bg_oil_extraction", "machinists"): 0.05,
    ("bg_oil_extraction", "engineers"): 0.02,
    ("bg_light_industry", "laborers"): 0.05, ("bg_light_industry", "machinists"): 0.02,
    ("bg_heavy_industry", "laborers"): 0.10, ("bg_heavy_industry", "machinists"): 0.05,
    ("bg_heavy_industry", "engineers"): 0.02,
    ("bg_military_industry", "laborers"): 0.10, ("bg_military_industry", "machinists"): 0.05,
    ("bg_military_industry", "engineers"): 0.02,
    ("bg_infrastructure", "laborers"): 0.10, ("bg_infrastructure", "machinists"): 0.05,
    ("bg_infrastructure", "engineers"): 0.02,
    ("bg_whaling", "laborers"): 0.10, ("bg_whaling", "machinists"): 0.05,
    ("bg_fishing", "laborers"): 0.05, ("bg_fishing", "machinists"): 0.02,
    ("bg_fishing", "engineers"): 0.02,
}

BUILDINGS_DIR = os.path.join(GAME_DIR, "game", "common", "buildings") if GAME_DIR else ""
PRODUCTION_METHODS_DIR = (os.path.join(GAME_DIR, "game", "common", "production_methods")
                          if GAME_DIR else "")
LAWS_DIR = os.path.join(GAME_DIR, "game", "common", "laws") if GAME_DIR else ""

_BG_CACHE = None
_LAW_GROUP_CACHE = None
_PM_MORT_CACHE = None


def _clausewitz_blocks(text):
    """浅解析 Clausewitz 文本, 产出 (块名, 块文本) 序列 (仅顶层 'name = {' 块)。"""
    pos = 0
    while True:
        m = re.search(rb'([A-Za-z0-9_]+)\s*=\s*\{', text[pos:])
        if not m:
            return
        name = m.group(1).decode()
        start = pos + m.end() - 1
        depth = 1
        j = start + 1
        while j < len(text) and depth:
            c = text[j:j + 1]
            if c == b'{':
                depth += 1
            elif c == b'}':
                depth -= 1
            j += 1
        yield name, text[start:j]
        pos = j


def _load_building_groups():
    """建筑类型 → 建筑组 (bg_*) 映射, 读取 game/common/buildings/*.txt。"""
    global _BG_CACHE
    if _BG_CACHE is None:
        _BG_CACHE = {}
        if os.path.isdir(BUILDINGS_DIR):
            for fn in os.listdir(BUILDINGS_DIR):
                if not fn.endswith(".txt"):
                    continue
                with open(os.path.join(BUILDINGS_DIR, fn), "rb") as f:
                    text = f.read()
                for name, block in _clausewitz_blocks(text):
                    m = re.search(rb'building_group\s*=\s*"?([a-z0-9_]+)"?', block)
                    if m:
                        _BG_CACHE[name] = m.group(1).decode()
    return _BG_CACHE


def _load_law_groups():
    """法律 → 法律组 (lawgroup_*) 映射, 读取 game/common/laws/*.txt。
    用于推断进行中的法律将替代同组的哪条现行法。"""
    global _LAW_GROUP_CACHE
    if _LAW_GROUP_CACHE is None:
        _LAW_GROUP_CACHE = {}
        if os.path.isdir(LAWS_DIR):
            for fn in os.listdir(LAWS_DIR):
                if not fn.endswith(".txt"):
                    continue
                with open(os.path.join(LAWS_DIR, fn), "rb") as f:
                    text = f.read()
                for name, block in _clausewitz_blocks(text):
                    if not name.startswith("law_"):
                        continue
                    m = re.search(rb'group\s*=\s*"?([a-z0-9_]+)"?', block)
                    if m:
                        _LAW_GROUP_CACHE[name] = m.group(1).decode()
    return _LAW_GROUP_CACHE


def _load_pm_mortality():
    """生产方式 key → {POP职业: 死亡率修正}, 读取 game/common/production_methods/*.txt。"""
    global _PM_MORT_CACHE
    if _PM_MORT_CACHE is None:
        _PM_MORT_CACHE = {}
        if os.path.isdir(PRODUCTION_METHODS_DIR):
            for fn in os.listdir(PRODUCTION_METHODS_DIR):
                if not fn.endswith(".txt"):
                    continue
                with open(os.path.join(PRODUCTION_METHODS_DIR, fn), "rb") as f:
                    text = f.read()
                for name, block in _clausewitz_blocks(text):
                    mort = {}
                    for m in re.finditer(
                            rb'building_(laborers|machinists|engineers|slaves|farmers|peasants)'
                            rb'_mortality_mult\s*=\s*(-?\d+(?:\.\d+)?)', block):
                        mort[m.group(1).decode()] = float(m.group(2))
                    if mort:
                        _PM_MORT_CACHE[name] = mort
    return _PM_MORT_CACHE


def _state_region_pollution_map(data):
    """一次扫描 state_region_manager.database → {州域模板key: 污染影响百分比}。"""
    out = {}
    srm = data.find(b'"state_region_manager"')
    if srm < 0:
        return out
    srm_end = _object_end(data, data.find(b'{', srm))
    db = data.find(b'"database"', srm)
    if db < 0:
        return out
    _IDOBJ = re.compile(rb'"(\d+)":\{')
    j = data.find(b'{', db)
    while True:
        m = _IDOBJ.search(data, j, srm_end - 1)
        if not m:
            break
        ob2 = m.start() + len(m.group(0)) - 1
        raw, end = extract_json_object(data, ob2)
        if not raw:
            break
        try:
            obj = json.loads(raw)
        except Exception:
            j = end
            continue
        if isinstance(obj, dict) and obj.get("template"):
            out[obj["template"]] = obj.get("pollution") or 0.0
        j = end
    return out


def _country_institution_levels(data, country_id):
    """国家 id → {机构key: 投资等级}, 读取 institutions.database。"""
    insts = {}
    if not country_id:
        return insts
    idx = data.find(b'"institutions"')
    if idx < 0:
        return insts
    inst_end = _object_end(data, data.find(b'{', idx))
    db = data.find(b'"database"', idx)
    if db < 0:
        return insts
    _IDOBJ = re.compile(rb'"(\d+)":\{')
    j = data.find(b'{', db)
    while True:
        m = _IDOBJ.search(data, j, inst_end - 1)
        if not m:
            break
        ob2 = m.start() + len(m.group(0)) - 1
        raw, end = extract_json_object(data, ob2)
        if not raw:
            break
        try:
            obj = json.loads(raw)
        except Exception:
            j = end
            continue
        if isinstance(obj, dict) and obj.get("institution") and obj.get("country") == country_id:
            insts[obj["institution"]] = obj.get("investment") or 0
        j = end
    return insts


_POLLUTION_HEALTH_LAW_ZH = {
    "law_charitable_health_system": "慈善医院",
    "law_private_health_insurance": "私人医疗保险",
    "law_public_health_insurance": "公共医疗保险",
}
_CN_INST_LEVEL = {1: "一级", 2: "二级", 3: "三级", 4: "四级", 5: "五级"}


def _pollution_mitigation(laws=None, health_inv=0, sewerage=False,
                          incorporation=1.0):
    """计算州级污染健康影响治理削减 (对齐 V3 卫生机构 + 现代排水公式)。

    卫生机构 (慈善/私保 -10%/级, 公保 -15%/级) 仅对完全并入本土的州生效;
    现代排水系统 (modern_sewerage, -10%) 对全国所有州生效。
    返回 {reduction_pct, reduction_ratio, tier, measures_zh, health_law,
          health_inv, sewerage, incorporated, unincorporated_gap}。"""
    law_set = set(laws or [])
    incorporated = (incorporation is None or incorporation >= 1.0)
    health_law = next((l for l in _HEALTH_POLLUTION_REDUCTION if l in law_set),
                      None)
    inv = int(health_inv or 0)
    sew = bool(sewerage)
    health_red = (abs(_HEALTH_POLLUTION_REDUCTION[health_law]) * inv
                  if (incorporated and health_law and inv > 0) else 0.0)
    sew_red = abs(_SEWERAGE_POLLUTION_REDUCTION) if sew else 0.0
    red_ratio = min(0.95, health_red + sew_red)
    red_pct = int(round(red_ratio * 100))
    if red_pct <= 0:
        tier = "none"
    elif red_pct <= 25:
        tier = "basic"
    elif red_pct <= 55:
        tier = "moderate"
    else:
        tier = "strong"
    measures = []
    if sew:
        measures.append("现代排水系统")
    if incorporated and health_law and inv > 0:
        lv_zh = _CN_INST_LEVEL.get(inv, f"{inv}级")
        measures.append(f"{_POLLUTION_HEALTH_LAW_ZH[health_law]}（{lv_zh}）")
    return {
        "reduction_pct": red_pct,
        "reduction_ratio": round(red_ratio, 4),
        "tier": tier,
        "measures_zh": "与".join(measures),
        "health_law": health_law,
        "health_inv": inv,
        "sewerage": sew,
        "incorporated": incorporated,
        "unincorporated_gap": (not incorporated) and bool(health_law and inv > 0),
    }


def _effective_pollution(raw_poll, mit=None):
    """原始污染影响百分比经治理削减后的实际健康影响百分比。"""
    if not isinstance(raw_poll, (int, float)) or raw_poll <= 0:
        return 0.0
    ratio = (mit or {}).get("reduction_ratio") or 0.0
    return round(max(0.0, float(raw_poll) * (1.0 - ratio)), 2)


def _format_pollution_state_line(raw_poll, mit=None, div="州"):
    """州情·环境单行描述: 视觉烟尘(原始值) × 治理等级与措施 × 实际危害(有效值)。"""
    raw_band = _state_pollution_band(raw_poll)
    raw_phrase = _STATE_POLLUTION_PHRASES.get(raw_band, "")
    mit = mit or _pollution_mitigation()
    eff_poll = _effective_pollution(raw_poll, mit)
    eff_band = _state_pollution_band(eff_poll)
    if raw_poll < 5:
        return (f"- {div}情·环境：{raw_phrase}，污染影响{eff_band}。"
                if raw_phrase else f"- {div}情·环境：污染影响{eff_band}。")
    tier = mit.get("tier") or "none"
    red_pct = mit.get("reduction_pct") or 0
    measures_zh = mit.get("measures_zh") or ""
    uninc_gap = bool(mit.get("unincorporated_gap"))
    lead = f"{raw_phrase}，" if raw_phrase else ""
    if tier == "none":
        if uninc_gap:
            return (f"- {div}情·环境：{lead}该{div}尚未完全并入本土，"
                    f"本土卫生机构尚未覆盖，污染影响{eff_band}。")
        return (f"- {div}情·环境：{lead}当地尚未建立排污与公卫治理体系，"
                f"污染影响{eff_band}。")
    if tier == "basic":
        if uninc_gap:
            return (f"- {div}情·环境：{lead}已有{measures_zh}疏浚排污，"
                    f"因该{div}尚未完全并入本土、卫生机构尚未覆盖，"
                    f"实际污染影响仍属{eff_band}。")
        return (f"- {div}情·环境：{lead}已推行{measures_zh}，"
                f"烟尘治理初见成效（压减约{red_pct}%危害），"
                f"实际健康影响属{eff_band}。")
    if tier == "moderate":
        if eff_band == raw_band:
            return (f"- {div}情·环境：{lead}依托{measures_zh}治理已压减约{red_pct}%烟尘危害，"
                    f"惟当地工业烟尘过于浓重，实际健康影响仍属{eff_band}。")
        return (f"- {div}情·环境：{lead}依托{measures_zh}治理已压减约{red_pct}%烟尘危害，"
                f"实际健康影响缓和至{eff_band}。")
    if eff_band == raw_band:
        return (f"- {div}情·环境：{lead}完备的{measures_zh}已压减约{red_pct}%烟尘致病危害，"
                f"惟当地重工业过于密集，实际健康影响仍属{eff_band}。")
    return (f"- {div}情·环境：{lead}完备的{measures_zh}已压减约{red_pct}%烟尘致病危害，"
            f"市民所受实际污染影响已受控于{eff_band}。")


def _growth_law_bits(laws, health_inv, safety_inv, sewerage):
    """从现行法律 + 机构等级提取出生/死亡修正所需参数。"""
    laws = set(laws or [])
    bits = {
        "health_law": None,
        "education_law": None,
        "birth_law_mult": 0.0,
        "child_labor": None,
        "safety_level": 0,
        "sewerage": bool(sewerage),
        "health_inv": health_inv or 0,
    }
    for l in ("law_charitable_health_system", "law_private_health_insurance",
              "law_public_health_insurance", "law_no_health_system"):
        if l in laws:
            bits["health_law"] = l
            break
    for l in ("law_public_schools", "law_private_schools", "law_religious_schools",
              "law_no_schools", "law_public_schools_only", "law_terakoya"):
        if l in laws:
            bits["education_law"] = l
            break
    for l, mult in _WOMEN_RIGHTS_BIRTH_MULT.items():
        if l in laws:
            bits["birth_law_mult"] = mult
            break
    for l in _CHILD_LABOR_MORTALITY:
        if l in laws:
            bits["child_labor"] = l
            break
    if "law_regulatory_bodies" in laws or "law_worker_protections" in laws:
        bits["safety_level"] = safety_inv or 0
    return bits


def _growth_rates_with_modifiers(sol, literacy_pct, wealth, pop_type, pollution_pct,
                                 devastation, bits, building_group=None, active_pms=None,
                                 institutions_active=True):
    """基础出生/死亡率 × 污染/荒废度/法律/机构/生产方式/工作条件修正。
    返回 (年化出生率%, 年化死亡率%, 高危死亡率增幅%, 高危生产方式key列表);
    sol 缺失时返回 (None, None, None, [])。
    高危增幅 = 生产方式+工作条件带来的死亡率相对增幅 (相对无高危劳动条件的同类人群)。
    修正项为同类型百分比相加后乘到基础率上 (与游戏 modifier 系统一致)。
    institutions_active=False 时 (殖民地/未完全并入州) 不套用卫生机构与卫生法律修正:
    机构只对完全并入的州生效, 其余修正 (污染/荒废度/童工法/生产方式/工作条件) 照常。"""
    birth_m, death_m = _estimate_growth_rates(sol)
    if birth_m is None:
        return None, None, None, []
    bits = bits or {}
    # 非高危死亡率修正 (污染/荒废度/卫生机构/童工法)
    poll_red = 0.0
    if institutions_active:
        poll_red = (_HEALTH_POLLUTION_REDUCTION.get(bits.get("health_law"), 0.0)
                    * (bits.get("health_inv") or 0))
    if bits.get("sewerage"):
        poll_red += _SEWERAGE_POLLUTION_REDUCTION
    death_mult = 1.0
    death_mult += _MORT_PER_POLLUTION_PCT * (pollution_pct or 0.0) * (1.0 + poll_red)
    death_mult += _MORT_PER_DEVASTATION * (devastation or 0.0)
    if institutions_active:
        death_mult += _HEALTH_MORTALITY_PER_LEVEL.get(bits.get("health_law"), 0.0) \
            * (bits.get("health_inv") or 0)
        if bits.get("health_law") == "law_private_health_insurance":
            death_mult += _HEALTH_MORTALITY_WEALTH * (wealth or 0) * (bits.get("health_inv") or 0)
    child_labor = bits.get("child_labor")
    if child_labor and pop_type:
        types, mult = _CHILD_LABOR_MORTALITY[child_labor]
        if pop_type in types:
            death_mult += mult
    # 高危死亡率修正: 工作条件(按建筑组) + 生产方式
    hazard_mort = 0.0
    if building_group and pop_type:
        wc = _WORKING_CONDITIONS_MORT.get((building_group, pop_type))
        if wc:
            hazard_mort += wc * (1.0 + _WORKPLACE_SAFETY_PER_LEVEL * (bits.get("safety_level") or 0))
    pm_mort = _load_pm_mortality()
    hazard_pms = []
    for pm in (active_pms or []):
        m = pm_mort.get(pm, {}).get(pop_type, 0.0)
        if not m and pop_type == "slaves":
            # 奴隶填充劳工岗位: 无显式 slaves 修正时直接套用劳工倍率
            m = pm_mort.get(pm, {}).get("laborers", 0.0)
        if m:
            hazard_mort += m
            if m >= _HAZARD_PM_THRESHOLD:
                hazard_pms.append(pm)
    death_mult += hazard_mort
    # 出生率修正
    lit_pen = min(_LITERACY_BIRTH_PENALTY_MAX,
                  _LITERACY_BIRTH_PENALTY_SCALE * (literacy_pct or 0.0) / 100.0)
    birth_mult = 1.0 + (bits.get("birth_law_mult") or 0.0) - lit_pen
    base_mult = death_mult - hazard_mort
    hazard_excess_pct = (hazard_mort / base_mult * 100
                         if hazard_mort > 0 and base_mult > 0 else None)
    return (birth_m * 12 * 100 * birth_mult,
            death_m * 12 * 100 * max(death_mult, 0.0),
            hazard_excess_pct, hazard_pms)


def _building_production_methods(data, bid):
    """建筑 id → 当前生产方式 key 列表 (存档建筑对象 production_methods 字段)。"""
    idx = data.find(b'"building_manager"')
    if idx < 0:
        return []
    bm_end = _object_end(data, data.find(b'{', idx))
    db = data.find(b'"database"', idx)
    if db < 0:
        return []
    pat = ('"' + str(bid) + '":{').encode()
    i = data.find(pat, db, bm_end)
    if i < 0:
        return []
    ob2 = i + len(pat) - 1
    raw, _end = extract_json_object(data, ob2)
    if not raw:
        return []
    try:
        obj = json.loads(raw)
    except Exception:
        return []
    pms = obj.get("production_methods") if isinstance(obj, dict) else None
    return [p for p in pms if isinstance(p, str)] if isinstance(pms, list) else []


# 「否定态」生产方式 (如 无冷藏/无飞艇/无灯街道): 描述缺省/未采用状态, 不构成
# 生产方式事实, 一律不传给模型, 以免模型注意力被「无」字带偏。判定须同时满足
# 键名符合游戏缺省约定 (pm_no_*/pm_unrefrigerated/*_no_effect) 与中文名以「无」
# 开头; 无花果园(无花果=fig)、无线电生产、国家无神论(pm_no_urban_clergy)等
# 语义真实的生产方式不受影响。
_ABSENT_PM_KEY_RE = re.compile(r"(?:^pm_no_|_no_effect|^pm_unrefrigerated)")
_ABSENT_PM_ZH_RE = re.compile(r"^无")


def _is_absent_pm(pm_key, zh_name):
    """判定某生产方式是否为「否定态」(缺省/未采用) 项。"""
    if not _ABSENT_PM_KEY_RE.search(str(pm_key or "")):
        return False
    return bool(zh_name and _ABSENT_PM_ZH_RE.match(str(zh_name)))


def _drop_absent_pms(pairs):
    """按 (pm_key, 中文名) 对剔除否定态生产方式, 返回保留的中文名列表。"""
    if not pairs:
        return pairs
    return [nm for pk, nm in pairs if not _is_absent_pm(pk, nm)]


def _pm_names_zh(pms, drop_raw=False):
    """生产方式 key 列表 → 中文名列表 (本地化, 含 $引用$ 解析)。
    drop_raw=True 时丢弃未本地化的 key (与杂志 shelf 口径一致), 否则保留原 key。
    返回 None 表示无有效生产方式。"""
    if not pms:
        return None
    loc = _load_loc_all()
    pairs = []
    for pm in pms:
        nm = loc.get(pm) or pm
        seen = {pm}
        while isinstance(nm, str) and nm.startswith("$") and nm.endswith("$"):
            ref = nm[1:-1]
            if ref in seen or ref not in loc:
                break
            seen.add(ref)
            nm = loc[ref]
        if drop_raw and (nm == pm or "$" in str(nm)
                         or str(nm).startswith("pm_")):
            continue
        if nm and all(n != nm for _pk, n in pairs):
            pairs.append((pm, nm))
    names = _drop_absent_pms(pairs)
    return names or None


def _state_object(data, state_id):
    """州 id → 完整 state 对象 (含 region/incorporation 等字段); 找不到返回 None。

    注意: states.database 内嵌其他数字键对象 (如某州对象 trade.goods 的商品 id
    映射, 键形如 "13":{value, prestige_goods}), 不能直接返回第一个 'N':{ 匹配;
    须解析后校验对象像州 (含 capital/region 字段) 才返回, 否则继续往后找。"""
    sob, so_end = _states_db_bounds(data)
    if so_end <= sob:
        return None
    pat = ('"' + str(state_id) + '":{').encode()
    idx = data.find(pat, sob, so_end)
    while idx >= 0:
        ob2 = data.find(b'{', idx)
        raw, _end = extract_json_object(data, ob2)
        if raw:
            try:
                obj = json.loads(raw)
            except Exception:
                obj = None
            if isinstance(obj, dict) and ("capital" in obj or "region" in obj):
                return obj
        idx = data.find(pat, idx + 1, so_end)
    return None


_STATES_DB_BOUNDS = {}  # id(data) -> (data, (sob, so_end))
# 只缓存「仍持有原对象引用」的条目: 若 bytes 对象被释放后 id 被新熔化数据复用,
# 同一性校验 (m[0] is data) 会判定失效并重算, 杜绝旧存档边界串到新存档。
# 每次重新熔化/读取新数据时也会整体清空, 避免长期驻留大对象引用。


def _states_db_bounds(data):
    """states.database 起始/结束字节位 (按 bytes 对象 id + 同一性缓存)。"""
    key = id(data)
    m = _STATES_DB_BOUNDS.get(key)
    if m is not None and m[0] is data:
        return m[1]
    span = _section_bounds(data, "states", "database")
    if span is None:
        # 段落偏移表未命中时回退旧定位 (紧凑 JSON 之外的格式)
        sd = data.find(b'"states":{"database"')
        if sd < 0:
            span = (0, 0)
        else:
            db = data.find(b'"database"', sd)
            sob = data.find(b'{', db)
            span = (sob, _object_end(data, sob))
    _STATES_DB_BOUNDS[key] = (data, span)
    return span


def _melt_ok(data):
    """熔化产物完整性校验: JSON 结构完整、含 states.database 且边界有效。

    在喂给解析/生成之前拦截「截断/半写/串档」的缓存, 避免静默产出
    州N/未知州 等脏数据。"""
    if not isinstance(data, (bytes, bytearray)) or len(data) < 100000:
        return False
    tail = bytes(data[-65536:]).rstrip(b" \t\r\n")
    if not tail.endswith((b"}", b"]")):
        return False
    sob, so_end = _states_db_bounds(data)
    return so_end > sob


_REGION_STATE_IDS_CACHE = {}  # id(data) -> (data, {region_key: [state_id, ...]})

_STATE_ID_REGION_CACHE = {}  # id(data) -> (data, {state_id: region_key})


def _state_region_by_id(data):
    """全库「州 id → 州域键」表 (一次扫描 states.database, 含外国州)。

    供疆域图把外国首都州 id 映射为州域键 (STATE_XXX) 以取几何/质心。
    按 bytes 对象同一性缓存 (同 _states_db_bounds)。"""
    key = id(data)
    m = _STATE_ID_REGION_CACHE.get(key)
    if m is not None and m[0] is data:
        return m[1]
    out = {}
    sob, so_end = _states_db_bounds(data)
    if so_end > sob:
        pat = re.compile(rb'"(\d+)":\{')
        j = sob
        while j < so_end:
            m2 = pat.search(data, j, so_end - 1)
            if not m2:
                break
            ob3 = m2.start() + len(m2.group(0)) - 1
            raw2, nxt = extract_json_object(data, ob3)
            if raw2:
                try:
                    o = json.loads(raw2)
                except Exception:
                    o = None
                if isinstance(o, dict) and o.get("region"):
                    out[int(m2.group(1))] = o["region"]
            j = nxt
    _STATE_ID_REGION_CACHE[key] = (data, out)
    return out

def _state_ids_by_region(data):
    """全库「州域键 → 州 id 列表」表 (一次扫描 states.database, 含外国州)。

    供战役发生地 (STATE_REGION_NAME) 解析外国战场州: 玩家只在本国州里挑
    战场州, 登陆战/远征发生在外国领土时 (如墨西哥登陆贝宁) 该州不在玩家
    州表, 需按州域反查州 id。按 bytes 对象同一性缓存 (同 _states_db_bounds)。"""
    key = id(data)
    m = _REGION_STATE_IDS_CACHE.get(key)
    if m is not None and m[0] is data:
        return m[1]
    out = {}
    sob, so_end = _states_db_bounds(data)
    if so_end > sob:
        pat = re.compile(rb'"(\d+)":\{')
        j = sob
        while j < so_end:
            m2 = pat.search(data, j, so_end - 1)
            if not m2:
                break
            ob3 = m2.start() + len(m2.group(0)) - 1
            raw2, nxt = extract_json_object(data, ob3)
            if raw2:
                try:
                    o = json.loads(raw2)
                except Exception:
                    o = None
                if isinstance(o, dict) and o.get("region"):
                    out.setdefault(o["region"], []).append(int(m2.group(1)))
            j = nxt
    _REGION_STATE_IDS_CACHE[key] = (data, out)
    return out


def _state_incorporation(data, state_id):
    """州合并进度 (0~1 浮点); 未合并殖民地 (无 incorporation 字段) 记作 0。"""
    obj = _state_object(data, state_id)
    if not obj:
        return None
    incorp = obj.get("incorporation")
    if incorp is None:
        return 0.0
    try:
        return float(incorp)
    except (TypeError, ValueError):
        return 0.0


def _state_division(incorporation, govt_key=None):
    """州 → 行政区划称谓: 未建制 (incorporation < 1 或缺失) → 殖民地;
    已建制按政体分州/省。"""
    inc = None
    if incorporation is not None:
        try:
            inc = float(incorporation)
        except (TypeError, ValueError):
            inc = None
    if inc is None or inc < 1.0:
        return "殖民地"
    try:
        from journal import _division_label
        return _division_label(govt_key) or "州"
    except Exception:
        return "州"


def _state_region_key(data, state_id):
    """州 id → 州域 key (如 STATE_HAUSALAND), 供本地化转中文名。"""
    obj = _state_object(data, state_id)
    return obj.get("region") if obj else None

def _capital_name(data, country, ctx=None):
    """首都 state → 中文名: 优先首都省所在 hub 名(本地化/玩家改名),
    其次城市 hub 名, 失败回退州域名。

    分治州域 (如艾米利亚被卢卡/帕尔马/摩德纳拆分) 里, 小国首都省可能不是
    city hub (卢卡 = port hub), 故先按州 capital 省份定位 hub 类型再取对应名。
    ctx 可选: SaveContext, 传入时州对象走一次解析缓存, 避免重复扫描 states 库。"""
    cap_id = (country or {}).get("capital")
    if not cap_id:
        return ""
    sobj = ctx.state_object(cap_id) if ctx else _state_object(data, cap_id)
    if sobj:
        hubs = _hub_names(sobj)
        cap_prov = sobj.get("capital")
        if cap_prov is not None:
            hub_type = _province_hub_types().get(cap_prov)
            if hub_type in HUB_ORDER:
                idx = HUB_ORDER.index(hub_type)
                if idx < len(hubs) and hubs[idx]:
                    return hubs[idx]
        if hubs and hubs[0]:
            return hubs[0]
    rk = ctx.state_region_key(cap_id) if ctx else _state_region_key(data, cap_id)
    if rk:
        loc = _load_loc_all()
        return loc.get(rk, "") or ""
    return ""

def _harvest_conditions_for(data, region_key):
    """返回该州域当前活跃的收成条件 type 列表 (如 drought/heatwave); 无则 []。
    数据源: 存档 harvest_condition_manager.database 的 state_region_template 匹配。"""
    if not region_key:
        return []
    idx = data.find(b'"harvest_condition_manager"')
    if idx < 0:
        return []
    ob = data.find(b'{', idx)
    raw, _end = extract_json_object(data, ob)
    if not raw:
        return []
    try:
        mgr = json.loads(raw)
    except Exception:
        return []
    types = []
    for v in (mgr.get("database") or {}).values():
        if isinstance(v, dict) and v.get("state_region_template") == region_key and v.get("type"):
            t = v["type"]
            if t not in types:
                types.append(t)
    return types

# 利益集团支持数组的槽位顺序：与游戏内 8 大利益集团类型一致（存档按此顺序存储）
IG_TYPE_ORDER = [
    "ig_armed_forces", "ig_devout", "ig_industrialists", "ig_intelligentsia",
    "ig_landowners", "ig_petty_bourgeoisie", "ig_rural_folk", "ig_trade_unions",
]

# 自由言论(Free Speech)法律组（含当前版本的 law_right_of_assembly）
FREE_SPEECH_LAWS = ("law_outlawed_dissent", "law_censorship",
                    "law_right_of_assembly", "law_free_speech",
                    "law_protected_speech")

# 投票权(Distribution of Power)法律组: 供新文风系统做投票权加权
DOP_LAWS = (
    "law_autocracy", "law_neo_absolutism", "law_bakufu",
    "law_technocracy", "law_oligarchy", "law_organic_regulation",
    "law_elder_council", "law_landed_voting", "law_wealth_voting",
    "law_census_voting", "law_universal_suffrage", "law_labour_suffrage",
    "law_anarchy", "law_single_party_state",
)

# 治理原则(Governance Principles)法律组: 供新文风系统判定政体类别
GOVT_LAWS = (
    "law_chiefdom", "law_monarchy", "law_social_monarchy",
    "law_presidential_republic", "law_parliamentary_republic",
    "law_theocracy", "law_council_republic", "law_corporate_state",
    "law_colonial_administration",
)

def _country_ig_slots(data, country_id):
    """解析存档 interest_groups.database，返回该国的 {槽位: IG key}。

    每个国家的 8 个利益集团实例按固定类型顺序落槽(0~7)，
    与 pop 的 interest_group_support_array 索引一一对应。
    """
    slots = {}
    if not country_id:
        return slots
    idx = data.find(b'"interest_groups"')
    if idx < 0:
        return slots
    ig_end = _object_end(data, data.find(b'{', idx))
    db = data.find(b'"database"', idx)
    if db < 0:
        return slots
    _IDOBJ = re.compile(rb'"(\d+)":\{')
    j = data.find(b'{', db)
    while True:
        m = _IDOBJ.search(data, j, ig_end - 1)
        if not m:
            break
        ob2 = m.start() + len(m.group(0)) - 1
        raw, end = extract_json_object(data, ob2)
        if not raw:
            break
        try:
            obj = json.loads(raw)
        except Exception:
            j = end
            continue
        if isinstance(obj, dict) and obj.get("country") == country_id:
            definition = obj.get("definition")
            if definition in IG_TYPE_ORDER:
                slots[IG_TYPE_ORDER.index(definition)] = obj.get("name") or definition
        j = end
    return slots

def _movement_type_names(data):
    """扫描 political_movement_manager.database → {运动id: {type, religion?, culture?}}。"""
    names = {}
    idx = data.find(b'"political_movement_manager"')
    if idx < 0:
        return names
    mgr_brace = data.find(b'{', idx)
    mgr_end = _object_end(data, mgr_brace)
    db = data.find(b'"database"', idx)
    if db < 0:
        return names
    _IDOBJ = re.compile(rb'"(\d+)":\{')
    j = data.find(b'{', db)
    while True:
        m = _IDOBJ.search(data, j, mgr_end - 1)
        if not m:
            break
        ob2 = m.start() + len(m.group(0)) - 1
        raw, end = extract_json_object(data, ob2)
        if not raw:
            break
        try:
            obj = json.loads(raw)
        except Exception:
            j = end
            continue
        if isinstance(obj, dict):
            ident = obj.get("identity")
            if isinstance(ident, dict) and str(ident.get("type", "")).startswith("movement_"):
                names[int(m.group(1))] = {"type": ident["type"],
                                          "religion": ident.get("religion"),
                                          "culture": ident.get("culture")}
        j = end
    return names

# 游戏 custom loc: key → (触发文化, 命中键, 否则键)。
_MOVEMENT_CUSTOM_LOC = {
    "absolutist_or_tsarist_movement":
        ("russian", "tsarist_movement", "absolutist_movement"),
    "royalist_or_tsarist_movement":
        ("russian", "tsarist_movement", "royalist_movement"),
    "illyrian_or_yugoslav_movement":
        ("croat", "illyrian_movement", "yugoslav_movement"),
}


def _resolve_movement_custom_loc(val, loc, primary_culture_keys=None):
    """解析运动名里的 [COUNTRY.GetCustom('…')], 按国家主流文化选分支。"""
    if not val or "COUNTRY.GetCustom(" not in val:
        return val
    keys = set(primary_culture_keys or [])
    for custom, (culture, hit_key, miss_key) in _MOVEMENT_CUSTOM_LOC.items():
        token = f"[COUNTRY.GetCustom('{custom}')]"
        if token in val:
            chosen = hit_key if culture in keys else miss_key
            val = val.replace(token, _clean_loc_name(loc.get(chosen, chosen), loc))
    return val


def _movement_display_name(mtype, ident, loc, player_tag=None,
                           primary_culture_keys=None):
    """政治运动显示名: 游戏面板取 <类型>_name 本地化键并解析动态占位符
    ([COUNTRY.GetAdjectiveNoFormatting] / [RELIGION.GetNameNoFormatting] /
    [CULTURE.GetNameNoFormatting] / [COUNTRY.GetCustom('…')]), 无该键时回退
    基础类型名或短名。例: movement_cultural_majority_name → "旁遮普至上主义运动"。"""
    key = f"{mtype}_name"
    val = loc.get(key) or loc.get(mtype, mtype)
    val = _clean_loc_name(val, loc)
    if isinstance(ident, dict):
        rel = ident.get("religion")
        if rel:
            val = val.replace("[RELIGION.GetNameNoFormatting]",
                              _clean_loc_name(loc.get(rel, rel), loc))
        cul = ident.get("culture")
        if cul:
            val = val.replace("[CULTURE.GetNameNoFormatting]",
                              _clean_loc_name(loc.get(cul, cul), loc))
    if "[COUNTRY.GetAdjectiveNoFormatting]" in val:
        adj = ""
        if player_tag:
            adj = (loc.get(f"{player_tag}_ADJ")
                   or loc.get(f"{player_tag}_ADJ_NO_FORMAT") or "")
        val = val.replace("[COUNTRY.GetAdjectiveNoFormatting]", adj)
    val = _resolve_movement_custom_loc(val, loc, primary_culture_keys)
    val = _clean_loc_name(val, loc)
    if "[" in val:
        # 未知动态占位符: 退回短名, 保证任何情况下不把 key 传给模型。
        short = loc.get(f"{mtype}_short")
        if short:
            val = _clean_loc_name(short, loc)
    val = re.sub(r"\[[^\]]+\]", "", val)
    return val.strip() or _clean_loc_name(loc.get(mtype, mtype), loc)

def _movement_names_zh(data, player_tag=None, primary_culture_keys=None):
    """所有政治运动 id → 中文显示名（<类型>_name 本地化 + 动态占位符解析）。"""
    loc = _load_loc_all()
    return {mid: _movement_display_name(
                info.get("type"), info, loc, player_tag,
                primary_culture_keys=primary_culture_keys)
            for mid, info in _movement_type_names(data).items()}

def _civil_war_progress(data, country_id):
    """civil_war.database 中该国运动的内战/分离进程 → {运动id: {"type","progress"}}。"""
    out = {}
    key = b'"civil_war"'
    pos = 0
    found = None
    while True:
        idx = data.find(key, pos)
        if idx < 0:
            break
        j = idx + len(key)
        if j < len(data) and data[j:j + 1] == b':':
            j += 1
        while j < len(data) and data[j:j + 1] in b" \t\r\n":
            j += 1
        if data[j:j + 1] == b'{':
            brace = j
            mgr_end = _object_end(data, brace)
            if data.find(b'"database"', brace, mgr_end) >= 0:
                found = (idx, brace, mgr_end)
                break
        pos = idx + 1
    if not found:
        return out
    idx, mgr_brace, mgr_end = found
    db = data.find(b'"database"', idx, mgr_end)
    if db < 0:
        return out
    _IDOBJ = re.compile(rb'"(\d+)":\{')
    j = data.find(b'{', db)
    while True:
        m = _IDOBJ.search(data, j, mgr_end - 1)
        if not m:
            break
        ob2 = m.start() + len(m.group(0)) - 1
        raw, end = extract_json_object(data, ob2)
        if not raw:
            break
        try:
            obj = json.loads(raw)
        except Exception:
            j = end
            continue
        if isinstance(obj, dict) and obj.get("origin_country") == country_id:
            mid = obj.get("political_movement")
            if mid is not None:
                out[int(mid)] = {"type": obj.get("type"),
                                 "progress": round(obj.get("progress") or 0.0, 4)}
        j = end
    return out

# 中文语境下连写(不带分隔符)的姓前名后文化: 汉字名之间不加空格/中点 (如 李昪、伊藤博文)
_CJK_JOIN_CULTURES = {
    "han", "manchu", "zhuang", "shan", "yuanzhumin",
    "japanese", "korean", "vietnamese",
    # 与上表一致: 粤/闽/客家/彝/苗也按 姓+名 连写 (李陈), 不带分隔符
    "yue", "min", "hakka", "yi", "miao",
}


def _is_cjk_text(s):
    """是否含 CJK 汉字 (用于决定名/姓之间是否连写)。"""
    return bool(s) and any("\u4e00" <= ch <= "\u9fff" for ch in s)


def _localize_character_name(first, last, loc, culture_key=None):
    """角色名中文化: 存档存英文名, 游戏 names_l 本地化提供英文名→中文表。
    优先整词匹配 (如 Karam_Singh→卡拉姆·辛格、Gyu-ho→奎镐), 否则按空格/下划线
    拆词逐个查表, 查不到保留原文。本地化文件同时存在连字符与下划线两种 key 形式,
    故先试原始 key, 再分别试连字符/下划线归一 (如 d-Oilliamson→德·奥扬松)。
    姓前/名前文化 (东亚/匈牙利等) 按文化键值重排为 姓+名 (李昪、元奎镐);
    汉字文化连写不带分隔符, 其余用「·」连接 (吉塔·巴尔加瓦、文卡特吉·辛迪亚)。"""
    def _one(raw):
        if not raw:
            return None
        if raw in loc:
            return loc[raw]
        cand = raw.replace("-", "_")
        if cand in loc:
            return loc[cand]
        cand2 = raw.replace("_", "-")
        if cand2 in loc:
            return loc[cand2]
        return "".join(loc.get(tok, tok) for tok in re.split(r"[ _]+", raw))

    first_zh = _one(first)
    last_zh = _one(last)
    if culture_key in _SURNAME_FIRST_CULTURES:
        a, b = last_zh, first_zh
    else:
        a, b = first_zh, last_zh
    if not a:
        return b or ""
    if not b:
        return a
    if culture_key in _CJK_JOIN_CULTURES and _is_cjk_text(a) and _is_cjk_text(b):
        return a + b
    return a + "·" + b


def surname_from_name(name, culture_key=None, raw_last=None):
    """从中文姓名中提取姓 (供「子女随受访大臣姓」等场景使用)。
    提取顺序: ① raw_last (原版拉丁姓, 未被子名表覆盖的文化) 本地化 → 中文姓,
    可正确保留复姓 (如伊藤博文→伊藤); ② 该文化中文姓池最长前缀 (如 佐藤保美→
    佐藤、李伟→李), 修复「汉字连写取首字」误伤复姓的 Bug (佐藤保美→佐);
    ③ 回退: 姓前文化取开头段/首字, 名前文化取「·」后的末段。
    无姓可提取返回 None (调用方维持不固定姓的原行为)。"""
    if not name:
        return None
    if raw_last and culture_key not in _CJK_SURNAME_OVERRIDES:
        try:
            zh_last = _localize_character_name("", raw_last, _load_loc_all(),
                                               culture_key)
        except Exception:
            zh_last = None
        if zh_last and _is_cjk_text(zh_last):
            return zh_last
    # ② 姓池最长前缀 (覆盖汉字直接入池的文化, 含 CK3 重建后的东亚姓池):
    #    取 name 前缀中最长的姓 (佐藤保美→佐藤), 避免「取首字」误伤复姓。
    if culture_key:
        try:
            data = build_culture_names().get(culture_key)
        except Exception:
            data = None
        if data:
            best = ""
            for cand in (data.get("last") or []):
                if name.startswith(cand) and len(cand) > len(best):
                    best = cand
            if best:
                return best
    if culture_key in _SURNAME_FIRST_CULTURES or (
            _is_cjk_text(name) and "·" not in name):
        head = name.split("·")[0]
        if not head:
            return None
        # 汉字连写且无分隔符时, 本套姓池为单字姓, 取首字; 有点分隔时整段即姓
        if "·" not in name and _is_cjk_text(name):
            return head[0]
        return head
    parts = name.split("·")
    return parts[-1] or None


def _character_regnal_number(obj):
    """角色世次: 1.15 存档的 regnal_number 在 rakaly 未识别 token 中写作
    add_liberty_desire; 只接受正整数, 缺失返回 None。"""
    for key in ("regnal_number", "add_liberty_desire"):
        v = obj.get(key)
        if type(v) is int and v > 0:
            return v
    return None


def _zh_regnal_number(n):
    """1–9999 → 中文世次数字 (16→十六, 21→二十一, 101→一百零一)。"""
    if type(n) is not int or n < 1 or n > 9999:
        return str(n)
    digits = "零一二三四五六七八九"
    if n < 10:
        return digits[n]
    if n < 20:
        return "十" + (digits[n - 10] if n > 10 else "")
    parts = []
    pending_zero = False
    for unit, suffix in ((1000, "千"), (100, "百"), (10, "十"), (1, "")):
        d = n // unit % 10
        if d:
            if pending_zero and parts:
                parts.append("零")
            parts.append(digits[d] + suffix)
            pending_zero = False
        elif parts:
            pending_zero = True
    return "".join(parts)


def _player_characters(data, country_id):
    """character_manager.database 该国角色 → {id: {"name"(中文), "ideology", "template",
    "culture"(中文), "religion"(中文), "home_region"(中文), 及对应原始 key/id}}。"""
    chars = {}
    if not country_id:
        return chars
    loc = _load_loc_all()
    idx = data.find(b'"character_manager"')
    if idx < 0:
        return chars
    mgr_brace = data.find(b'{', idx)
    mgr_end = _object_end(data, mgr_brace)
    db = data.find(b'"database"', idx)
    if db < 0:
        return chars
    _IDOBJ = re.compile(rb'"(\d+)":\{')
    j = data.find(b'{', db)
    while True:
        m = _IDOBJ.search(data, j, mgr_end - 1)
        if not m:
            break
        ob2 = m.start() + len(m.group(0)) - 1
        raw, end = extract_json_object(data, ob2)
        if not raw:
            break
        try:
            obj = json.loads(raw)
        except Exception:
            j = end
            continue
        if isinstance(obj, dict) and obj.get("country") == country_id:
            nm = _localize_character_name(str(obj.get("first_name") or ""),
                                          str(obj.get("last_name") or ""), loc,
                                          culture_id_to_key(obj.get("culture")))
            culture = obj.get("culture")
            religion = obj.get("religion")
            home_region = obj.get("home_region")
            raw_traits = obj.get("traits") or []
            traits_zh = []
            for tk in raw_traits:
                if not isinstance(tk, str) or tk == "trait_child":
                    continue
                tz = _clean_loc_name(loc.get(tk, ""), loc) if loc.get(tk) else ""
                if tz and any("\u4e00" <= ch <= "\u9fff" for ch in tz) and tz not in traits_zh:
                    traits_zh.append(tz)
            chars[int(m.group(1))] = {
                "name": nm or None,
                "first_name": str(obj.get("first_name") or "") or None,
                "last_name": str(obj.get("last_name") or "") or None,
                # 1.15 将世次写入 add_liberty_desire (rakaly token 名未随版本更新)
                "regnal_number": _character_regnal_number(obj),
                "ideology": obj.get("ideology"),
                "template": obj.get("template"),
                "culture_id": culture,
                "culture": culture_id_to_name(culture) if isinstance(culture, int) else None,
                "religion_key": religion,
                "religion": _clean_loc_name(loc.get(religion, religion), loc) if religion else None,
                "home_region_key": home_region,
                "home_region": _clean_loc_name(loc.get(home_region, home_region), loc) if home_region else None,
                "traits": traits_zh,
                "roles": list(obj.get("character_roles") or []),
                "birth_date": obj.get("birth_date"),
            }
        j = end
    return chars


_RULER_TITLES_CACHE = None
_FEMALE_TEMPLATES_CACHE = None

_RULER_TITLE_FALLBACK = [
    # (gov key 关键字, 男头衔, 女头衔) — 用于 gov 键在游戏文件里查不到时的兜底
    ("shogun", "征夷大将军", "征夷大将军"),
    ("empire", "皇帝", "女皇"),
    ("emperor", "皇帝", "女皇"),
    ("kingdom", "国王", "女王"),
    ("monarchy", "国王", "女王"),
    ("president", "总统", "总统"),
    ("republic", "总统", "总统"),
    ("dictator", "独裁者", "独裁者"),
    ("theocracy", "教宗", "教宗"),
    ("pope", "教宗", "教宗"),
    ("caliph", "哈里发", "哈里发"),
    ("chiefdom", "酋长", "女酋长"),
    ("council", "主席", "主席"),
]


def _gov_block_body(txt, key):
    """在政府类型文本里定位 gov_xxx = { ... } 并返回块内内容(含嵌套)。"""
    m = re.search(r"\b" + re.escape(key) + r"\s*=\s*\{", txt)
    if not m:
        return None
    i = txt.find("{", m.start())
    depth = 0
    j = i
    while j < len(txt):
        c = txt[j]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return txt[i + 1:j]
        j += 1
    return None


def _load_ruler_titles():
    """解析游戏 government_types → {gov_key: {"male": 中文头衔, "female": 中文头衔}}。
    头衔原文取自游戏 simp_chinese 本地化 (government_l_simp_chinese.yml 的 RULER_TITLE_* 等)。"""
    global _RULER_TITLES_CACHE
    if _RULER_TITLES_CACHE is not None:
        return _RULER_TITLES_CACHE
    loc = _load_loc_all()
    out = {}
    try:
        for fn in os.listdir(GOVERNMENT_TYPES_DIR):
            if not fn.endswith(".txt"):
                continue
            with open(os.path.join(GOVERNMENT_TYPES_DIR, fn), encoding="utf-8",
                      errors="replace") as fp:
                txt = fp.read()
            for m in re.finditer(r"\b(gov_[a-z0-9_]+)\s*=\s*\{", txt):
                key = m.group(1)
                body = _gov_block_body(txt, key)
                if not body:
                    continue
                mm = re.search(r"male_ruler\s*=\s*\"([^\"]*)\"", body)
                mf = re.search(r"female_ruler\s*=\s*\"([^\"]*)\"", body)
                male_key = mm.group(1) if mm else ""
                female_key = mf.group(1) if mf else male_key
                out[key] = {
                    "male": loc.get(male_key, "") if male_key else "",
                    "female": loc.get(female_key, "") if female_key else "",
                    "uses_regnal": bool(re.search(
                        r"\buses_regnal_numbers\s*=\s*yes\b", body)),
                    "hereditary": bool(re.search(
                        r"\btransfer_of_power\s*=\s*hereditary\b", body)),
                }
    except Exception:
        pass
    _RULER_TITLES_CACHE = out
    return out


def _load_female_templates():
    """历史角色模板中 female = yes 的模板名集合 (用于识别女王/女皇等)。"""
    global _FEMALE_TEMPLATES_CACHE
    if _FEMALE_TEMPLATES_CACHE is not None:
        return _FEMALE_TEMPLATES_CACHE
    names = set()
    try:
        for fn in os.listdir(CHARACTER_TEMPLATES_DIR):
            if not fn.endswith(".txt"):
                continue
            with open(os.path.join(CHARACTER_TEMPLATES_DIR, fn), encoding="utf-8",
                      errors="replace") as fp:
                txt = fp.read()
            for m in re.finditer(r"\b([a-z0-9_]+)\s*=\s*\{", txt):
                key = m.group(1)
                i = txt.find("{", m.start())
                depth = 0
                j = i
                while j < len(txt):
                    c = txt[j]
                    if c == "{":
                        depth += 1
                    elif c == "}":
                        depth -= 1
                        if depth == 0:
                            body = txt[i + 1:j]
                            if re.search(r"\bfemale\s*=\s*yes\b", body):
                                names.add(key)
                            break
                    j += 1
    except Exception:
        pass
    _FEMALE_TEMPLATES_CACHE = names
    return names


def _ruler_title(gov_key, is_female=False):
    """政体键 → 统治者中文头衔 (男/女), 查不到游戏数据时按关键字兜底。"""
    if not gov_key:
        return ""
    t = _load_ruler_titles().get(gov_key)
    if t:
        title = (t.get("female") or t.get("male")) if is_female else (t.get("male") or t.get("female"))
        if title:
            return title
    low = gov_key.lower()
    for kw, male, female in _RULER_TITLE_FALLBACK:
        if kw in low:
            return female if is_female else male
    return ""


def _ruler_info(data, country_id, ruler_id, gov_key, chars=None):
    """用与利益集团首领相同的方式解析统治者: 姓名 / 意识形态 / 在位状态 / 头衔,
    以及文化 / 宗教 / 家乡(均中文, 供政界动态按非主流背景介绍)。
    头衔由政体键决定; 性别仅对历史角色模板可判 (存档无性别字段, 随机角色默认男性)。"""
    if ruler_id is None:
        return None
    if chars is None:
        chars = _player_characters(data, country_id)
    ch = chars.get(ruler_id)
    if not ch:
        return None
    loc = _load_loc_all()
    lideo = ch.get("ideology")
    is_female = (ch.get("template") or "") in _load_female_templates()
    title = _ruler_title(gov_key, is_female=is_female)
    name = ch.get("name") or None
    regnal = ch.get("regnal_number")
    gov = _load_ruler_titles().get(gov_key) or {}
    display_name = name
    regnal_applied = False
    if (name and isinstance(regnal, int) and regnal >= 2
            and (gov.get("uses_regnal") or gov.get("hereditary"))):
        first_zh = _localize_character_name(
            ch.get("first_name") or "", "", loc,
            culture_id_to_key(ch.get("culture_id")))
        if first_zh:
            display_name = f"{first_zh}{_zh_regnal_number(regnal)}世"
            regnal_applied = True
    return {
        "name": name,
        "display_name": display_name,
        "regnal_number": regnal,
        "regnal": regnal_applied,
        "ideology": (_clean_loc_name(loc.get(lideo, lideo), loc) if lideo else None),
        "status": "在位",
        "title": title,
        "is_female": is_female,
        "culture": ch.get("culture"),
        "religion": ch.get("religion"),
        "home_region": ch.get("home_region"),
    }

def _iter_pops_in_states(data, state_ids):
    """单次扫描 pops.database，产出位于指定州集合内的全部 POP 对象。
    先用对象头 600 字节快速筛州 (与 _pops_by_state 相同), 命中才做完整解析,
    避免对存档里全部 POP 逐个 json.loads 后再丢弃 (政治运动提取的旧热点)。"""
    state_ids = set(state_ids or [])
    if not state_ids:
        return
    pop_db = data.find(b'"pops"')
    if pop_db < 0:
        return
    db = data.find(b'"database"', pop_db)
    if db < 0:
        return
    ob = data.find(b'{', db)
    j = ob
    while True:
        i = data.find(b'":{', j)
        if i < 0:
            break
        ob2 = data.find(b'{', i)
        head = data[ob2:min(ob2 + 600, len(data))]
        m_loc = re.search(rb'"location":(\d+)', head)
        if not m_loc:
            j = data.find(b'}', ob2) + 1
            continue
        sid = int(m_loc.group(1))
        if sid not in state_ids:
            j = data.find(b'}', ob2) + 1
            continue
        raw, end = extract_json_object(data, ob2)
        if not raw:
            break
        try:
            obj = json.loads(raw)
        except Exception:
            j = end
            continue
        if isinstance(obj, dict) and obj.get("location") == sid:
            yield obj
        j = end

def _extract_movement_events(obj, loc, report_year=None):
    """从政治运动对象的 timed_modifiers.modifiers 提取去噪后的动态事件列表。"""
    import movement_slogans as _ms
    tm = obj.get("timed_modifiers")
    if isinstance(tm, dict):
        raw_list = tm.get("modifiers") or []
    elif isinstance(tm, list):
        raw_list = tm
    else:
        raw_list = []
    out = []
    seen = set()
    for item in raw_list:
        if not isinstance(item, dict):
            continue
        mkey = item.get("modifier")
        if not isinstance(mkey, str) or not mkey or mkey in _ms.MOVEMENT_EVENT_IGNORE:
            continue
        if mkey in seen:
            continue
        zh = _clean_loc_name(loc.get(mkey, ""), loc) if loc.get(mkey) else ""
        phrase = _ms.MOVEMENT_EVENT_PHRASES.get(mkey)
        if not phrase:
            # 兜底：仅当本地化能查到非空、含中文且 <=14 字时纳入，避免英文 key 泄漏
            if zh and len(zh) <= 14 and any("\u4e00" <= ch <= "\u9fff" for ch in zh):
                phrase = zh
            else:
                continue
        seen.add(mkey)
        sd = item.get("start_date")
        is_new = False
        if report_year and isinstance(sd, str):
            try:
                sy = int(sd.split(".")[0])
                is_new = (sy >= report_year - 1)
            except (TypeError, ValueError):
                pass
        out.append({
            "key": mkey,
            "zh": zh or phrase,
            "phrase": phrase,
            "start_date": sd,
            "is_new": is_new,
        })
    out.sort(key=lambda e: (0 if e.get("is_new") else 1))
    return out


def _extract_movement_leaders(obj, chars, loc):
    """从政治运动对象的 characters 列表反查关联鼓动家/代表人物（最多 2 人）。"""
    if not chars or not isinstance(chars, dict):
        return []
    cids = obj.get("characters") or []
    if not isinstance(cids, list):
        return []
    out = []
    for cid in cids:
        try:
            ci = int(cid)
        except (TypeError, ValueError):
            continue
        ch = chars.get(ci)
        if not isinstance(ch, dict) or not ch.get("name"):
            continue
        ikey = ch.get("ideology")
        ideo_zh = (_clean_loc_name(loc.get(ikey, ""), loc)
                   if (ikey and loc.get(ikey)) else None)
        if ideo_zh and not any("\u4e00" <= c <= "\u9fff" for c in ideo_zh):
            ideo_zh = None
        out.append({
            "id": ci,
            "name": ch["name"],
            "ideology": ideo_zh,
            "traits": list(ch.get("traits") or [])[:2],
            "home_region": ch.get("home_region"),
            "roles": list(ch.get("roles") or []),
        })
        if len(out) >= 2:
            break
    return out


def _extract_political_movements(data, country_id, state_ids, pop_stats, player_tag=None,
                                 pops=None, primary_culture_keys=None,
                                 chars=None, report_year=None):
    """提取玩家政治运动列表（按支持度降序）。

    存档字段口径（经实测校准，与游戏面板一致）：
      - POP 的 political_movement_support 为“每 10 万人的支持人数”：
        支持者人数 = Σ(比例) × 100000；军人支持数 = Σ(军人POP比例) × 100000。
      - 大众支持% = 支持者/全国政治参与人口；
        军人支持% = 军人支持数/(军队政治力量×10000)；
        财富支持% = Σ(财富×比例)×100000/(国家总财富×100000)。
      - 支持度 = 0.34×大众% + 0.33×军人% + 0.33×财富%。
    """
    moves = []
    if not country_id:
        return moves
    loc = _load_loc_all()
    idx = data.find(b'"political_movement_manager"')
    if idx < 0:
        return moves
    mgr_brace = data.find(b'{', idx)
    mgr_end = _object_end(data, mgr_brace)
    db = data.find(b'"database"', idx)
    if db < 0:
        return moves
    _IDOBJ = re.compile(rb'"(\d+)":\{')
    objs = {}
    j = data.find(b'{', db)
    while True:
        m = _IDOBJ.search(data, j, mgr_end - 1)
        if not m:
            break
        ob2 = m.start() + len(m.group(0)) - 1
        raw, end = extract_json_object(data, ob2)
        if not raw:
            break
        try:
            obj = json.loads(raw)
        except Exception:
            j = end
            continue
        if isinstance(obj, dict) and obj.get("country") == country_id:
            ident = obj.get("identity")
            if isinstance(ident, dict) and str(ident.get("type", "")).startswith("movement_"):
                objs[int(m.group(1))] = obj
        j = end
    if not objs:
        return moves
    sums = {mid: [0.0, 0.0, 0.0] for mid in objs}  # [Σ比例, Σ军人比例, Σ财富×比例]
    pop_iter = (pops.values() if pops is not None
                else _iter_pops_in_states(data, state_ids))
    for obj in pop_iter:
        wl = obj.get("wealth") or 0
        ismil = obj.get("type") in ("officers", "soldiers")
        pms = obj.get("political_movement_support") or {}
        for k, v in pms.items():
            try:
                mid = int(k)
            except (TypeError, ValueError):
                continue
            if mid in sums and isinstance(v, (int, float)):
                sums[mid][0] += v
                if ismil:
                    sums[mid][1] += v
                sums[mid][2] += wl * v
    participants = pop_stats.get("population_political_participants") or 0
    wealth_total = (pop_stats.get("total_wealth") or 0) * 100000
    army_total = (pop_stats.get("military_political_strength") or 0) * 10000
    cw = _civil_war_progress(data, country_id)
    for mid, obj in objs.items():
        ident = obj.get("identity") or {}
        mtype = ident.get("type") if isinstance(ident, dict) else None
        rad = obj.get("radicalism") or 0.0
        if rad < 0.25:
            tier = "消极"
        elif rad < 0.5:
            tier = "不满"
        elif rad < 0.75:
            tier = "抗议"
        else:
            tier = "武斗"
        s = sums[mid]
        supporters = s[0] * 100000
        popular_pct = supporters / participants * 100 if participants else None
        military_pct = (s[1] * 100000 / army_total * 100) if army_total else None
        wealth_pct = (s[2] * 100000 / wealth_total * 100) if wealth_total else None
        if popular_pct is not None and military_pct is not None and wealth_pct is not None:
            support_pct = 0.34 * popular_pct + 0.33 * military_pct + 0.33 * wealth_pct
        else:
            support_pct = None
        ideology = obj.get("ideology")
        cul_key = ident.get("culture") if isinstance(ident, dict) else None
        rel_key = ident.get("religion") if isinstance(ident, dict) else None
        cul_zh = (_clean_loc_name(loc.get(cul_key, cul_key), loc)
                  if cul_key else None)
        rel_zh = (_clean_loc_name(loc.get(rel_key, rel_key), loc)
                  if rel_key else None)
        # 只有抗议(50)及以上档位的运动才允许附带内战/分离进程,
        # 避免存档里存在进程对象但运动活跃度不足时误导模型。
        mov_cw = cw.get(mid) if rad >= 0.5 else None
        managed_st = obj.get("managed_status")
        if managed_st not in ("promoted", "suppressed"):
            managed_st = None
        moves.append({
            "id": mid,
            "type": mtype,
            "name": _movement_display_name(
                mtype, ident, loc, player_tag,
                primary_culture_keys=primary_culture_keys) if mtype else None,
            "ideology": (_clean_loc_name(loc.get(ideology, ideology), loc)
                         if ideology else None),
            "ideology_key": ideology,
            "culture": cul_key,
            "culture_zh": cul_zh,
            "religion": rel_key,
            "religion_zh": rel_zh,
            "radicalism": round(rad, 4),
            "activism": tier,
            "supporters": int(round(supporters)),
            "popular_pct": round(popular_pct, 2) if popular_pct is not None else None,
            "military_supporters": int(round(s[1] * 100000)),
            "military_pct": round(military_pct, 2) if military_pct is not None else None,
            "wealth_support": int(round(s[2] * 100000)),
            "wealth_pct": round(wealth_pct, 2) if wealth_pct is not None else None,
            "support_pct": round(support_pct, 2) if support_pct is not None else None,
            "civil_war": mov_cw,
            "managed_status": managed_st,
            "start_date": obj.get("start_date"),
            "leaders": _extract_movement_leaders(obj, chars, loc),
            "events": _extract_movement_events(obj, loc, report_year=report_year),
        })
    moves.sort(key=lambda m: -(m.get("support_pct") or 0))
    return moves

def _building_type_map(data, state_ids):
    """解析 building_manager.database，返回 {建筑id: 建筑类型key}（仅玩家州内）。"""
    _bs, btype_map, _objs = _buildings_index(data, state_ids)
    return btype_map

def _country_technologies(data, country_id):
    """返回该国已研发科技 key 列表。

    存档只记录 acquired_technologies（全部已研发），没有逐项完成日期，
    无法区分“去年完成研发”，由上层回退为随机抽取已研发科技。
    """
    techs = []
    if not country_id:
        return techs
    idx = data.find(b'"technology"')
    if idx < 0:
        return techs
    tech_end = _object_end(data, data.find(b'{', idx))
    db = data.find(b'"database"', idx)
    if db < 0:
        return techs
    _IDOBJ = re.compile(rb'"(\d+)":\{')
    j = data.find(b'{', db)
    while True:
        m = _IDOBJ.search(data, j, tech_end - 1)
        if not m:
            break
        ob2 = m.start() + len(m.group(0)) - 1
        raw, end = extract_json_object(data, ob2)
        if not raw:
            break
        try:
            obj = json.loads(raw)
        except Exception:
            j = end
            continue
        if isinstance(obj, dict) and obj.get("country") == country_id:
            techs = obj.get("acquired_technologies") or []
            break
        j = end
    return list(dict.fromkeys(techs))


def _family_children_count(rng, birth_rate_pct=None):
    """按出生率分档随机生成受访家庭的存活子女数 (0~7)。
    19 世纪人口结构下高生育高夭折, 存活子女以 2~5 为众数;
    birth_rate_pct 为游戏年化出生率 (%), 越高子女分布越右移。"""
    br = birth_rate_pct if isinstance(birth_rate_pct, (int, float)) else None
    if br is None:
        weights = [0.04, 0.12, 0.20, 0.26, 0.20, 0.12, 0.05, 0.01]
    elif br < 2.0:
        weights = [0.10, 0.20, 0.28, 0.22, 0.12, 0.06, 0.02, 0.00]
    elif br < 4.0:
        weights = [0.04, 0.12, 0.20, 0.26, 0.20, 0.12, 0.05, 0.01]
    else:
        weights = [0.01, 0.05, 0.12, 0.22, 0.26, 0.20, 0.10, 0.04]
    return rng.choices(range(8), weights=weights)[0]


def _pop_budget_rates(wb, wf, dep):
    """weekly_budget 槽位 → 家庭账本口径月人均率 (家庭采访/餐桌账本共用)。
    支出按劳动力均摊, 唯人头税 (槽10, 含土地税变体) 按总人口征收 (实采校验);
    槽12 为消费税, 仅 taxed_goods 非空时非零。返回未取整 dict。"""
    wf_f = float(wf) if wf else 0.0
    dep_f = float(dep) if dep else 0.0
    pop_f = wf_f + dep_f
    _m = 52 / 12

    def _slot_rate(idx, denom):
        v = wb[idx] if idx < len(wb) and isinstance(wb[idx], (int, float)) else 0.0
        return v / denom * _m if denom > 0 else 0.0

    def _exp_rate(idx, denom):
        v = wb[idx] if idx < len(wb) and isinstance(wb[idx], (int, float)) else 0.0
        return abs(v) / denom * _m if denom > 0 else 0.0

    return {
        "wage": _slot_rate(0, wf_f),
        "subsistence": _slot_rate(1, wf_f),
        "dependent": _slot_rate(2, dep_f),
        "welfare": _slot_rate(3, wf_f),
        "dividends": _slot_rate(4, wf_f),
        "other": _slot_rate(5, wf_f),
        "transfers": _slot_rate(6, wf_f),
        "goods": _exp_rate(7, wf_f),
        "income_tax": _exp_rate(9, wf_f),
        "consumption_tax": _exp_rate(12, wf_f),
        "dividend_tax": _exp_rate(11, wf_f),
        "poll_tax": _exp_rate(10, pop_f),
    }


def _family_from_pop(pop, region_name, region_key=None, ig_slots=None,
                     building_map=None, incorporation=None, division=None,
                     harvest_conditions=None,
                     pop_needs=None, hub_names=None, price_map=None, vital=None,
                     movement_names=None, workplace_ownership=None,
                     state_obj=None, building_ctx=None,
                     children_seed=None, wife_works=False, welfare_law=None):
    """把单个 pop 对象整理成「家庭采访」数据块。"""
    wf = pop.get("workforce") or 0
    dep = pop.get("dependents") or 0
    total = wf + dep
    def _grp_pct(n):
        return round(min(100.0, n / total * 100), 2) if total else None
    # 识字率口径与游戏一致: 存档 num_literate 是按劳动力统计的识字人数,
    # Pop.GetLiteracyRate = num_literate / workforce (不含被抚养人口)。
    num_lit = pop.get("num_literate") or 0
    literacy = round(num_lit / wf * 100, 2) if wf else None
    sol = pop.get("previous_quality_of_life")
    vital = vital or {}
    birth_pct, death_pct, hazard_excess_pct, hazard_pms = _growth_rates_with_modifiers(
        sol, literacy, pop.get("wealth"), pop.get("type"),
        vital.get("pollution_pct"), vital.get("devastation"),
        vital.get("bits"),
        building_group=vital.get("building_group"),
        active_pms=vital.get("active_pms"),
        institutions_active=vital.get("institutions_active", True))
    # 高危生产方式的中文名 (本地化, 含 $引用$ 解析)
    hazard_pms_zh = _pm_names_zh(hazard_pms)
    wb = pop.get("weekly_budget") or []
    income = sum(v for v in wb if isinstance(v, (int, float)) and v > 0)
    expense = -sum(v for v in wb if isinstance(v, (int, float)) and v < 0)
    welf_label = _journal.welfare_labels(welfare_law)[0]
    income_parts = []
    for idx, name in _FAMILY_INCOME_SLOTS:
        if idx < len(wb) and isinstance(wb[idx], (int, float)) and wb[idx]:
            lbl = welf_label if idx == 3 else name
            income_parts.append(f"{lbl} {wb[idx]:.2f}")
    expense_parts = []
    for idx, name in _FAMILY_EXPENSE_SLOTS:
        if idx < len(wb) and isinstance(wb[idx], (int, float)) and wb[idx]:
            expense_parts.append(f"{name} {abs(wb[idx]):.2f}")
    lr = pop.get("loyalists_and_radicals")
    loy_n = round(max(0.0, lr) * 100000) if isinstance(lr, (int, float)) else 0
    rad_n = round(max(0.0, -lr) * 100000) if isinstance(lr, (int, float)) else 0
    mov_list = []
    pms = pop.get("political_movement_support") or {}
    if isinstance(pms, dict) and pms:
        items = sorted(((int(k), v) for k, v in pms.items()
                        if isinstance(k, str) and k.isdigit() and isinstance(v, (int, float))),
                       key=lambda kv: -kv[1])[:2]
        for mid, v in items:
            nm = (movement_names or {}).get(mid)
            mov_list.append({"id": mid, "name": nm or f"运动{mid}",
                             "pct": _grp_pct(v * 100000)})
    food = pop.get("food_security") or {}
    # 家庭子女数: 按 (年|国家|板块|建筑) 播种, 同年稳定; 出生率高则子女偏多
    n_child = 0
    if children_seed:
        br = birth_pct if isinstance(birth_pct, (int, float)) else None
        n_child = _family_children_count(
            random.Random(children_seed), birth_rate_pct=br)
    # 家庭收支人均率 (月): 工资/劳动力, 眷属收入/受抚养人口,
    # 分红/投资/自给/补贴与全部支出分项均按劳动力均摊 (家庭账本口径:
    # 「支出除以劳动力人数」); 唯人头税按总人口征收 (实采校验)。游戏中妇女
    # 默认计入受抚养人口, 是否计入劳动力由女权法律决定 (wife_works 由上层判定)。
    budget_rates = {k: round(v, 4)
                    for k, v in _pop_budget_rates(wb, wf, dep).items()}
    # 社会阶层与合成分红 (2026-08-24, 测试集六): 中上阶级人群无论是否有真实
    # 分红都给一个股票标的; 真实分红为 0 时按月收入比例合成一份「分红/投资
    # 收入」 (股息率按阶级取 中产6%/上等9%, 19 世纪地方企业合理区间), 供
    # 报纸访谈账本行与投资行情联动 (journal.investment_outcome_lines) 使用。
    social_class = _pool_pop_class(pop)
    # 方案D2 (2026-08-27): 下层阶级无论游戏数据如何一律不显示分红/投资收入
    # (穷 pop 没有钱投资); 中上阶级保留真实或合成的分红/投资收入 (无科技门槛)。
    if social_class == "lower_class":
        budget_rates["dividends"] = 0.0
    synthetic_dividend_yield = None
    if social_class in ("middle_class", "upper_class") and budget_rates["dividends"] <= 0:
        inc_rate = sum(v for k, v in budget_rates.items()
                       if k in ("wage", "subsistence", "dependent",
                                "welfare", "other", "transfers"))
        if inc_rate <= 0:
            # 无工资等收入的中上阶级 (如零收入的贵族): 按家底估算月收入率
            # (财富 × 年息率 ÷ 12 ÷ 劳动力), 使合成股息仍为正数。
            wealth = pop.get("wealth")
            if isinstance(wealth, (int, float)) and wealth > 0 and wf_f > 0:
                inc_rate = wealth * (52.0 / 12.0) / 100.0 / wf_f
        if inc_rate > 0:
            share = 0.08 if social_class == "middle_class" else 0.15
            budget_rates["dividends"] = round(inc_rate * share, 4)
            synthetic_dividend_yield = 6 if social_class == "middle_class" else 9
    culture = culture_id_to_name(pop.get("culture")) if pop.get("culture") is not None else None
    # 本土判定: 该 pop 所在州域是否是其 culture 的 add_homeland
    culture_key = culture_id_to_key(pop.get("culture"))
    is_homeland = None
    if region_key and culture_key:
        hm = build_homeland_map()
        is_homeland = culture_key in hm.get(region_key, ())
    # 社会地位(Acceptance)与职业满意度：存档可见时一并带出
    acc = pop.get("acceptance_data") or {}
    job_sat = pop.get("job_satisfaction")
    # 利益集团：存档的 interest_group_support_array 存的是每 10 万人的支持人数,
    # 一个 POP 的政治倾向按吸引力分散在多个 IG 上 (其余为无政治阵营)。
    # 取吸引力前三的 IG, 并算出无政治阵营人数 = 劳动力 - 全部 IG 支持人数。
    ig_support = (pop.get("interest_group_support_data") or {}).get("interest_group_support_array") or []
    ig_items = []
    if isinstance(ig_support, list) and len(ig_support) >= 2:
        for d in ig_support[1:]:
            if not isinstance(d, dict):
                continue
            for k, v in d.items():
                if isinstance(k, str) and k.isdigit() and isinstance(v, (int, float)) and v > 0:
                    ig_items.append((int(k), v))
    ig_items.sort(key=lambda kv: -kv[1])
    wf_i = int(round(wf))
    top_igs = []
    for idx, val in ig_items[:3]:
        name = (ig_slots or {}).get(idx)
        if name:
            n = round(val * 100000)
            top_igs.append({"name": name, "supporters": n,
                            "pct_of_workforce": round(n / wf_i * 100, 1) if wf_i else None})
    ig_aligned = sum(round(v * 100000) for _, v in ig_items)
    unaff = max(0, wf_i - ig_aligned) if wf_i else None
    # 兼容旧字段: interest_group 仍为吸引力最高者 (share_pct 为其占全部 IG 支持的比例)
    top_ig = None
    if top_igs:
        top_ig = {"name": top_igs[0]["name"],
                  "share_pct": round(top_igs[0]["supporters"] / ig_aligned * 100, 1)
                  if ig_aligned else None}
    # 工作建筑：POP 有 workplace 时按建筑id查类型并本地化；无 workplace 视为失业
    wp_id = pop.get("workplace")
    btype = (building_map or {}).get(wp_id)
    if wp_id is None:
        workplace, unemployed = None, True
    else:
        unemployed = False
        workplace = (building_ctx or {}).get("workplace")
        if not workplace and btype:
            workplace = _building_type_zh(btype)
    # 消费画像: 州 pop_needs 按该 pop 文化 id 取需求权重
    profile = _consumption_profile((pop_needs or {}).get(str(pop.get("culture"))), sol)
    # 消费商品市价对比 (市价 vs 商品基准价 cost)
    gm = build_goods_map()
    for g in profile["goods"]:
        base = gm["cost"].get(g["key"]) if g.get("key") else None
        price = (price_map or {}).get(g.get("id"))
        if base and price is not None:
            g["dev_pct"] = round((price - base) / base * 100)
        else:
            g["dev_pct"] = None
    # 访谈地点: 优先用工作建筑所属 hub 的城市名 (建筑级上下文已按州预取一次)
    hub_name = (building_ctx or {}).get("hub_name")
    if not hub_name:
        hub_cat = _hub_for_building(btype)
        if hub_cat:
            if state_obj is not None:
                hub_name = _hub_name_for(state_obj, hub_cat)
            elif hub_names:
                hub_name = hub_names[HUB_ORDER.index(hub_cat)]
    _poll_raw = vital.get("pollution_pct") or 0.0
    _vbits = vital.get("bits") or {}
    _poll_mit = _pollution_mitigation(
        [_vbits.get("health_law")] if _vbits.get("health_law") else [],
        _vbits.get("health_inv") or 0,
        bool(_vbits.get("sewerage")),
        incorporation,
    )
    _poll_eff = _effective_pollution(_poll_raw, _poll_mit)
    return {
        "welfare_law": welfare_law,
        "location": pop.get("location"),
        "workplace_id": pop.get("workplace"),
        "region_name": region_name,
        "region_key": region_key,
        "hub_name": hub_name,
        "pop_type": pop.get("type"),
        "culture": culture,
        "culture_key": culture_key,
        "religion": pop.get("religion"),
        "is_homeland": is_homeland,
        "incorporation": incorporation,
        "division": division,
        "harvest_conditions": harvest_conditions or [],
        "workplace_pms_zh": ((building_ctx or {}).get("pms_zh")
                             if not unemployed else None),
        "consumption_goods": profile["goods"],
        "engel_coefficient": profile["engel"],
        "sol": pop.get("previous_quality_of_life"),
        "wealth": pop.get("wealth"),
        "literacy_pct": literacy,
        "acceptance_status": acc.get("acceptance_status"),
        "interest_group": top_ig,
        "interest_groups": top_igs,
        "politically_unaffiliated": unaff,
        "unaffiliated_pct": round(unaff / wf_i * 100, 1) if wf_i and unaff is not None else None,
        "job_satisfaction": round(job_sat, 2) if isinstance(job_sat, (int, float)) else None,
        "workplace": workplace,
        "workplace_ownership": workplace_ownership if workplace else None,
        "unemployed": unemployed,
        "birth_rate_pct": round(birth_pct, 2) if birth_pct is not None else None,
        "death_rate_pct": round(death_pct, 2) if death_pct is not None else None,
        "pollution_pct": round(_poll_raw, 2),
        "pollution_effective": _poll_eff,
        "pollution_reduction_pct": _poll_mit["reduction_pct"],
        "pollution_mitigation_tier": _poll_mit["tier"],
        "pollution_mitigation_measures": _poll_mit["measures_zh"],
        "devastation": round(vital.get("devastation") or 0.0, 2),
        "health_law": vital.get("bits", {}).get("health_law"),
        "education_law": vital.get("bits", {}).get("education_law"),
        "health_investment": vital.get("bits", {}).get("health_inv"),
        "schools_investment": vital.get("schools_inv"),
        "sewerage": bool(vital.get("bits", {}).get("sewerage")),
        "hazard_excess_pct": round(hazard_excess_pct, 1) if hazard_excess_pct is not None else None,
        "hazard_pms_zh": hazard_pms_zh,
        "workforce": int(round(wf)),
        "dependents": int(round(dep)),
        "dependent_ratio": round(dep / total, 3) if total else None,
        "income": round(income, 2),
        "expense": round(expense, 2),
        "income_parts": income_parts,
        "expense_parts": expense_parts,
        "children_count": int(n_child),
        "wife_works": bool(wife_works),
        "budget_rates": budget_rates,
        "loyalists_and_radicals": round(lr, 4) if isinstance(lr, (int, float)) else None,
        "loyalists": loy_n or None,
        "radicals": rad_n or None,
        "loyalists_pct": _grp_pct(loy_n),
        "radicals_pct": _grp_pct(rad_n),
        "political_movements": mov_list,
        "food_security": food.get("state"),
        "social_class": social_class,
        "synthetic_dividend_yield": synthetic_dividend_yield,
    }

def _pops_in_state(data, state_id):
    """迭代玩家指定州内的全部 POP 原始对象 (含 location/workplace/SoL 等字段)。"""
    pop_db = data.find(b'"pops"')
    if pop_db < 0:
        return
    db = data.find(b'"database"', pop_db)
    ob = data.find(b'{', db)
    j = ob
    while True:
        i = data.find(b'":{', j)
        if i < 0:
            break
        ob2 = data.find(b'{', i)
        head = data[ob2:min(ob2 + 600, len(data))]
        m_loc = re.search(rb'"location":(\d+)', head)
        if not m_loc or int(m_loc.group(1)) != state_id:
            j = data.find(b'}', ob2) + 1
            continue
        raw, end = extract_json_object(data, ob2)
        if not raw:
            break
        try:
            obj = json.loads(raw)
        except Exception:
            j = end
            continue
        if isinstance(obj, dict) and obj.get("location") == state_id:
            yield obj
        j = end

def _extract_player_states(data, state_ids, ctx=None, laws=None, insts=None,
                           techs=None):
    """提取玩家每个州的 [州id, 州域名(中文), 主要居民文化(中文)]。
    单次扫描 pops 按州聚合各族人口, 取人口最多的文化; 州内完全无人时
    回退州域本土文化(add_homeland)。返回按州 id 升序的
    [{id, name, top_culture, empty}]。
    ctx 可选: SaveContext, 传入时复用其 POP 解析与州对象缓存。"""
    state_ids = set(state_ids or [])
    if not state_ids:
        return []
    cult_by_state = {sid: {} for sid in state_ids}
    if ctx is not None:
        for obj in ctx.player_pops(state_ids).values():
            counts = cult_by_state.get(obj.get("location"))
            if counts is None:
                continue
            c = obj.get("culture")
            if isinstance(c, int):
                wf = obj.get("workforce") or 0
                dep = obj.get("dependents") or 0
                counts[c] = counts.get(c, 0) + wf + dep
    else:
        pop_db = data.find(b'"pops"')
        if pop_db >= 0:
            db = data.find(b'"database"', pop_db)
            ob = data.find(b'{', db)
            j = ob
            while True:
                i = data.find(b'":{', j)
                if i < 0:
                    break
                ob2 = data.find(b'{', i)
                head = data[ob2:min(ob2 + 600, len(data))]
                m_loc = re.search(rb'"location":(\d+)', head)
                if not m_loc:
                    j = data.find(b'}', ob2) + 1
                    continue
                sid = int(m_loc.group(1))
                counts = cult_by_state.get(sid)
                if counts is None:
                    j = data.find(b'}', ob2) + 1
                    continue
                m_cult = re.search(rb'"culture":(\d+)', head)
                if m_cult:
                    m_wf = re.search(rb'"workforce":([\d.]+)', head)
                    m_dep = re.search(rb'"dependents":([\d.]+)', head)
                    wf = float(m_wf.group(1)) if m_wf else 0
                    dep = float(m_dep.group(1)) if m_dep else 0
                    cid = int(m_cult.group(1))
                    counts[cid] = counts.get(cid, 0) + wf + dep
                j = data.find(b'}', ob2) + 1
    zh_map = (build_culture_map() or {}).get("_zh") or {}
    hm = build_homeland_map()
    pmap = ctx.pollution_map() if ctx is not None else _state_region_pollution_map(data)
    _health_inv = (insts or {}).get("institution_health_system", 0)
    _sewerage = "modern_sewerage" in (techs or ())
    state_zh = (lambda sid: ctx.state_zh(sid)) if ctx else (
        lambda sid: _state_zh(data, sid))
    result = []
    for sid in sorted(state_ids):
        sobj = ctx.state_object(sid) if ctx else _state_object(data, sid)
        if ctx is not None:
            rk = ctx.state_region_key(sid)
        else:
            rk = (sobj or {}).get("region") if sobj else _state_region_key(data, sid)
        # 州显示名: 动态命名 (naming_data.localized_name) 优先, 回退州域静态名;
        # 分属州同州域重名时带所有者前缀 (如 比利时属海尔雷)。
        name = state_zh(sid)
        counts = cult_by_state.get(sid) or {}
        top = None
        empty = True
        if counts:
            empty = False
            top = culture_id_to_name(max(counts, key=counts.get))
        elif rk and hm.get(rk):
            keys = sorted(hm[rk])
            top = "、".join(zh_map.get(k, k) for k in keys)
        entry = {"id": sid, "name": name or "",
                 "top_culture": top, "empty": empty}
        if sobj:
            incorp = sobj.get("incorporation")
            try:
                entry["incorporation"] = (float(incorp)
                                          if incorp is not None else 0.0)
            except (TypeError, ValueError):
                entry["incorporation"] = 0.0
            dev = sobj.get("devastation")
            if isinstance(dev, (int, float)):
                entry["devastation"] = round(float(dev), 3)
            pol = pmap.get(rk) if rk else None
            if pol is None:
                pol = sobj.get("pollution")
            if isinstance(pol, (int, float)):
                entry["pollution"] = round(float(pol), 3)
                if laws is not None or insts is not None or techs is not None:
                    _mit = _pollution_mitigation(
                        laws, _health_inv, _sewerage, entry.get("incorporation"))
                    entry["pollution_effective"] = _effective_pollution(pol, _mit)
                    entry["pollution_reduction_pct"] = _mit["reduction_pct"]
                    entry["pollution_mitigation_tier"] = _mit["tier"]
                    entry["pollution_mitigation_measures"] = _mit["measures_zh"]
            buckets = _state_migration_buckets(sobj)
            if buckets:
                total = sum(r.get("num") or 0 for r in buckets
                            if isinstance(r.get("num"), (int, float)))
                dest = {}
                for r in buckets:
                    tname = state_zh(r.get("target_state"))
                    if not tname:
                        continue
                    dest[tname] = dest.get(tname, 0) + (r.get("num") or 0)
                top_dest = sorted(dest.items(), key=lambda kv: -kv[1])[:3]
                entry["migration_out"] = {
                    "bucket_count": len(buckets),
                    "total": round(total, 3),
                    "top_destinations": [{"state": k, "num": round(v, 3)}
                                         for k, v in top_dest],
                }
            em = (sobj.get("last_week_pop_migration_statistics")
                  or sobj.get("pop_migration_statistics"))
            if isinstance(em, dict):
                iw = em.get("weekly_immigration")
                if isinstance(iw, (int, float)):
                    entry["immigration"] = {
                        "weekly": round(float(iw), 4),
                        "annual_people": int(round(float(iw) * _POP_SCALE * 52)),
                        "from_states": [{"state": s, "name": state_zh(s)}
                                        for s in (em.get("immigration_states") or [])
                                        if s is not None and state_zh(s)],
                    }
                ew = em.get("weekly_emigration")
                if isinstance(ew, (int, float)):
                    entry["emigration"] = {
                        "weekly": round(float(ew), 4),
                        "annual_people": int(round(float(ew) * _POP_SCALE * 52)),
                        "to_states": [{"state": s, "name": state_zh(s)}
                                      for s in (em.get("emigration_states") or [])
                                      if s is not None and state_zh(s)],
                    }
            mm = sobj.get("mass_migration")
            if isinstance(mm, dict) and mm.get("culture") is not None:
                entry["mass_migration"] = {
                    "culture_id": mm.get("culture"),
                    "culture_zh": culture_id_to_name(mm.get("culture")),
                    "culture_key": culture_id_to_key(mm.get("culture")),
                    "origin_country_id": mm.get("country"),
                }
        result.append(entry)
    return result

def _buildings_in_state(data, state_id):
    """building_manager.database 中属于该州的建筑 id 迭代器。"""
    idx = data.find(b'"building_manager"')
    if idx < 0:
        return
    bm_end = _object_end(data, data.find(b'{', idx))
    db = data.find(b'"database"', idx)
    if db < 0:
        return
    _IDOBJ = re.compile(rb'"(\d+)":\{')
    j = data.find(b'{', db)
    while True:
        m = _IDOBJ.search(data, j, bm_end - 1)
        if not m:
            return
        ob2 = m.start() + len(m.group(0)) - 1
        head = data[ob2:min(ob2 + 400, len(data))]
        m_st = re.search(rb'"state":(\d+)', head)
        if not m_st or int(m_st.group(1)) != state_id:
            j = data.find(b'}', ob2) + 1
            continue
        raw, end = extract_json_object(data, ob2)
        if not raw:
            return
        try:
            obj = json.loads(raw)
        except Exception:
            j = end
            continue
        if isinstance(obj, dict) and obj.get("state") == state_id and obj.get("building"):
            yield int(m.group(1))
        j = end


def _buildings_by_state(data, state_ids):
    """单次扫描 building_manager → {state_id: [建筑id]} (仅玩家州)。
    供家庭采访与统治者活动多次取用, 避免每个州反复整文件扫描。"""
    by_state, _bt, _objs = _buildings_index(data, state_ids)
    return by_state


def _buildings_index(data, state_ids):
    """单次扫描 building_manager.database → (州→[建筑id], 建筑id→类型, 建筑id→完整对象)。

    合并原 _buildings_by_state 与 _building_type_map 的两次整段扫描, 顺带保留
    levels/owners/production_methods 等字段, 供所有权解析与访谈复用。"""
    state_ids = set(state_ids or [])
    by_state = {s: [] for s in state_ids}
    btype_map = {}
    objs = {}
    if not state_ids:
        return by_state, btype_map, objs
    idx = data.find(b'"building_manager"')
    if idx < 0:
        return by_state, btype_map, objs
    bm_end = _object_end(data, data.find(b'{', idx))
    db = data.find(b'"database"', idx)
    if db < 0:
        return by_state, btype_map, objs
    _BUILDING_MANAGER_BOUNDS[id(data)] = (data.find(b'{', db), bm_end)
    _IDOBJ = re.compile(rb'"(\d+)":\{')
    j = data.find(b'{', db)
    while True:
        m = _IDOBJ.search(data, j, bm_end - 1)
        if not m:
            break
        ob2 = m.start() + len(m.group(0)) - 1
        head = data[ob2:min(ob2 + 400, len(data))]
        m_st = re.search(rb'"state":(\d+)', head)
        if not m_st or int(m_st.group(1)) not in state_ids:
            j = data.find(b'}', ob2) + 1
            continue
        raw, end = extract_json_object(data, ob2)
        if not raw:
            break
        try:
            obj = json.loads(raw)
        except Exception:
            j = end
            continue
        if isinstance(obj, dict) and obj.get("state") in state_ids and obj.get("building"):
            bid = int(m.group(1))
            by_state[int(obj["state"])].append(bid)
            btype_map[bid] = obj["building"]
            objs[bid] = obj
        j = end
    return by_state, btype_map, objs


# ---------------------------------------------------------------------------
# 建筑物所有权解析 (存档 building_ownership_manager)
# 分类与游戏一致: 国有 / 外国投资(外国政府+外国私人) / 公司所有 / 外国公司持有
# / 私有 / 当地劳动力。
#
# 性能: building_ownership_manager.database 每次熔化只做一次整体解析 (约 0.2s),
# 之后按建筑/条目内存查找, 避免旧实现逐条 data.find 的 O(n) 扫描。
#
# 自持份额 (identity.building == 自身) 的语义按建筑类型区分:
# - 庄园宅邸/金融区/贸易中心/城镇中心/铁路等「资本/服务类建筑」的自持份额 =
#   本楼从业者 (庄园→贵族/教士, 金融区→资本家), 明细用 kind=workforce;
# - 普通生产建筑的自持份额 = 合作社所有制下的当地劳动力, kind=laborer;
# - 公司建筑的自持份额 = 公司自身持有, kind=company。
# 三类在六类统计口径中同属 laborer/company 桶, 仅文案与明细不同。
# ---------------------------------------------------------------------------

_OWNERSHIP_ZH = {
    "state": "国有",
    "foreign": "外国投资",
    "company": "公司所有",
    "foreign_company": "外国公司持有",
    "private": "私有",
    "laborer": "当地劳动力",
}
_OWNERSHIP_HOLDER = {
    "state": "国家",
    "foreign": "外国投资",
    "company": "公司",
    "foreign_company": "外国公司",
    "private": "私人",
    "laborer": "当地劳动力",
    "workforce": "本楼从业者",
}
_OWNERSHIP_ORDER = ("state", "foreign", "company", "foreign_company",
                    "private", "laborer")
_OWNERSHIP_ORDER_ALL = ("state", "foreign", "company", "foreign_company",
                        "private", "workforce", "laborer")

# 自持份额视为「本楼从业者」(而非合作社劳工) 的资本/服务类建筑
_WORKFORCE_SELF_OWNED_TYPES = frozenset((
    "building_manor_house", "building_financial_district",
    "building_trade_center", "building_urban_center", "building_railway",
    "building_art_academy", "building_cossack_host",
))
_WORKFORCE_SELF_OWNED_PREFIXES = ("building_subsistence_",)

_STATE_FIELDS_CACHE = {}   # id(data) -> (data, {sid: {"country","region","dyn_key"}})
_STATE_ZH_CACHE = {}       # id(data) -> (data, {sid: 中文州名})
_STATE_SPLIT_ZH_CACHE = {} # id(data) -> (data, {sid: 带所有者前缀的中文州名})


def _state_fields(data, sid):
    """州 id → 轻量字段 {country, region, dyn_key} (按熔化 bytes 惰性缓存)。
    dyn_key = 州对象 naming_data.localized_name (动态州名 key), 无则 None。"""
    key = id(data)
    m = _STATE_FIELDS_CACHE.get(key)
    if m is None or m[0] is not data:
        m = _STATE_FIELDS_CACHE[key] = (data, {})
    hit = m[1].get(sid)
    if hit is not None:
        return hit
    obj = _state_object(data, sid)
    hit = {"country": (obj or {}).get("country"),
           "region": (obj or {}).get("region"),
           "dyn_key": _state_naming_key(obj)}
    m[1][sid] = hit
    return hit


def _state_fields_seed(data, sid, obj):
    """把已解析的州对象同步进轻量字段缓存, 避免所有权解析重复整对象解析。"""
    if not isinstance(obj, dict):
        return
    key = id(data)
    m = _STATE_FIELDS_CACHE.get(key)
    if m is None or m[0] is not data:
        m = _STATE_FIELDS_CACHE[key] = (data, {})
    m[1].setdefault(sid, {"country": obj.get("country"),
                          "region": obj.get("region"),
                          "dyn_key": _state_naming_key(obj)})


def _split_state_zh_map(data):
    """同一州域内重名的州对象 → 「所有者属+州名」显示名。

    Victoria 3 的分属州 (如 1836 年 Gelre 分属比利时/尼德兰) 是同一州域下的
    多个 state 对象, 动态州名往往相同; 只在同州域重名时加所有者前缀, 名字
    本已不同的分属州 (如瓦隆尼亚/瓦隆宁) 保留游戏给的动态名。
    """
    key = id(data)
    m = _STATE_SPLIT_ZH_CACHE.get(key)
    if m is not None and m[0] is data:
        return m[1]
    loc = _load_loc_all()
    names = build_country_id_names(data)
    out = {}
    for region, sids in (_state_ids_by_region(data) or {}).items():
        if len(sids) < 2:
            continue
        entries = []
        for sid in sids:
            sobj = _state_object(data, sid)
            base = _state_naming_zh(sobj, loc)
            if not base:
                base = loc.get(region) if region else None
            if base:
                entries.append((sid, sobj, base))
        groups = {}
        for sid, sobj, base in entries:
            groups.setdefault(base, []).append((sid, sobj))
        for base, grp in groups.items():
            if len(grp) < 2:
                continue
            for sid, sobj in grp:
                owner = (sobj or {}).get("country")
                owner_zh = names.get(owner) if owner is not None else None
                if owner_zh:
                    out[sid] = (f"{owner_zh}{base}" if "属" in owner_zh
                                else f"{owner_zh}属{base}")
    _STATE_SPLIT_ZH_CACHE[key] = (data, out)
    return out


def _state_zh_cached(data, sid):
    """州 id → 中文州名 (动态命名优先, 回退州域静态名; 按熔化 bytes 惰性缓存)。"""
    key = id(data)
    m = _STATE_ZH_CACHE.get(key)
    if m is None or m[0] is not data:
        m = _STATE_ZH_CACHE[key] = (data, {})
    hit = m[1].get(sid)
    if hit is not None:
        return hit
    f = _state_fields(data, sid)
    zh = _resolve_dyn_state_zh(f.get("dyn_key"))
    if not zh:
        rk = f.get("region")
        zh = _load_loc_all().get(rk) if rk else None
    zh = _split_state_zh_map(data).get(sid) or zh
    m[1][sid] = zh
    return zh


_BUILDING_MANAGER_BOUNDS = {}


def _building_manager_bounds(data):
    """building_manager.database 的起始/结束字节位 (按熔化 bytes id 缓存)。"""
    key = id(data)
    m = _BUILDING_MANAGER_BOUNDS.get(key)
    if m:
        return m
    idx = data.find(b'"building_manager"')
    if idx < 0:
        _BUILDING_MANAGER_BOUNDS[key] = (0, 0)
        return (0, 0)
    ob = data.find(b'{', idx)
    ob_end = _object_end(data, ob)
    db = data.find(b'"database"', idx, ob_end)
    if db < 0:
        _BUILDING_MANAGER_BOUNDS[key] = (0, 0)
        return (0, 0)
    _BUILDING_MANAGER_BOUNDS[key] = (data.find(b'{', db), ob_end)
    return _BUILDING_MANAGER_BOUNDS[key]


_BUILDING_HEAD_CACHE = {}


def _building_head(data, bid):
    """按需读取单栋建筑的 (类型key, 州id) 头部字段, 供所有权解析; 带缓存。"""
    cache = _BUILDING_HEAD_CACHE.get(id(data))
    if cache is None:
        cache = _BUILDING_HEAD_CACHE[id(data)] = {}
    hit = cache.get(bid)
    if hit is not None:
        return hit
    db, db_end = _building_manager_bounds(data)
    if db_end <= db:
        return None, None
    pat = ('"' + str(bid) + '":{').encode()
    i = data.find(pat, db, db_end)
    if i < 0:
        cache[bid] = (None, None)
        return None, None
    ob2 = i + len(pat) - 1
    head = data[ob2:min(ob2 + 400, len(data))]
    m_bt = re.search(rb'"building":"([a-z0-9_]+)"', head)
    m_st = re.search(rb'"state":(\d+)', head)
    bt = m_bt.group(1).decode() if m_bt else None
    st = int(m_st.group(1)) if m_st else None
    cache[bid] = (bt, st)
    return bt, st


def _building_object(data, bid):
    """按需解析单栋建筑的完整对象; 找不到返回 None。"""
    db, db_end = _building_manager_bounds(data)
    if db_end <= db:
        return None
    pat = ('"' + str(bid) + '":{').encode()
    i = data.find(pat, db, db_end)
    if i < 0:
        return None
    ob2 = i + len(pat) - 1
    raw, _end = extract_json_object(data, ob2)
    if not raw:
        return None
    try:
        obj = json.loads(raw)
    except Exception:
        return None
    return obj if isinstance(obj, dict) else None


_OWNERSHIP_DB_BOUNDS = {}
_OWNERSHIP_INDEX_CACHE = {}  # id(data) -> (data, {"by_oid","by_building"})


def _ownership_db_bounds(data):
    """building_ownership_manager.database 的起始/结束字节位 (按熔化 bytes id 缓存)。"""
    key = id(data)
    m = _OWNERSHIP_DB_BOUNDS.get(key)
    if m:
        return m
    idx = data.find(b'"building_ownership_manager"')
    if idx < 0:
        _OWNERSHIP_DB_BOUNDS[key] = (0, 0)
        return (0, 0)
    ob = data.find(b'{', idx)
    # 该管理器后紧跟 "decree_manager" 管理器, 用精确边界 "},"decree_manager"" 快速定位段尾,
    # 避免对整段做逐字节括号匹配; 找不到时回退旧逻辑。
    nxt = data.find(b'"},"decree_manager"', idx)
    ob_end = nxt + 1 if nxt > ob else _object_end(data, ob)
    db = data.find(b'"database"', idx, ob_end)
    if db < 0:
        _OWNERSHIP_DB_BOUNDS[key] = (0, 0)
        return (0, 0)
    _OWNERSHIP_DB_BOUNDS[key] = (data.find(b'{', db), ob_end)
    return _OWNERSHIP_DB_BOUNDS[key]


def _ownership_index(data):
    """一次性解析 building_ownership_manager.database (按熔化 bytes 缓存)。

    返回 {"by_oid": {oid: 条目}, "by_building": {owned_building_id: [条目]}}。
    条目字段: building / employed_levels / identity / levels / privatization。
    """
    key = id(data)
    m = _OWNERSHIP_INDEX_CACHE.get(key)
    if m is not None and m[0] is data:
        return m[1]
    by_oid = {}
    by_building = {}
    db, db_end = _ownership_db_bounds(data)
    if db_end > db:
        _IDOBJ = re.compile(rb'"(\d+)":\{')
        j = db
        while True:
            mm = _IDOBJ.search(data, j, db_end - 1)
            if not mm:
                break
            ob2 = mm.start() + len(mm.group(0)) - 1
            raw, end = extract_json_object(data, ob2)
            if not raw:
                break
            try:
                obj = json.loads(raw)
            except Exception:
                j = end
                continue
            if isinstance(obj, dict):
                oid = int(mm.group(1))
                by_oid[oid] = obj
                b = obj.get("building")
                if b is not None:
                    by_building.setdefault(b, []).append(obj)
            j = end
    out = {"by_oid": by_oid, "by_building": by_building}
    _OWNERSHIP_INDEX_CACHE[key] = (data, out)
    return out


def _ownership_entry(data, oid):
    """读取单条所有权实体 {levels, identity, building}; 走一次性索引。"""
    return _ownership_index(data)["by_oid"].get(oid)


def _company_asset_buildings(melted, hq, hq_bid):
    """公司总部 assets → [(资产条目id, 实际建筑id, 条目)]，按实际建筑去重。

    V3 的 hq.assets 存 building_ownership_manager 的条目 id；当条目的
    identity.building 等于公司总部建筑 id 时，条目里的 building 才是真正被持有的
    建筑。旧会话若直接存建筑 id，则按原 id 读取。
    """
    out = []
    seen = set()
    for aid in (hq or {}).get("assets") or []:
        try:
            aid = int(aid)
        except (TypeError, ValueError):
            continue
        oe = _ownership_entry(melted, aid) or {}
        ident = oe.get("identity") or {}
        if hq_bid is not None and ident.get("building") == hq_bid:
            bid = oe.get("building")
        else:
            bid = aid
        if not isinstance(bid, int) or bid in seen:
            continue
        seen.add(bid)
        out.append((aid, bid, oe))
    return out


def _building_ownership(data, bid, player_id=None, building_obj=None):
    """返回 ({类别: 等级数}, 总等级数); 类别见 _OWNERSHIP_ORDER。

    规则(与游戏一致):
    - identity.country == 本州所属国 → 国有; 否则 → 外国投资(外国政府);
    - identity.building == 自身 → 当地劳动力;
    - identity.building 为公司建筑 → 公司所有; 公司所在州属外国 → 外国公司持有;
    - 其余 → 私有; 所有者建筑所在州属外国 → 外国投资(外国私人)。
    """
    if building_obj is None:
        building_obj = _building_object(data, bid) or {}
    owners = building_obj.get("owners") or []
    total = building_obj.get("levels") or 0
    dist = {k: 0 for k in _OWNERSHIP_ORDER}
    if not owners:
        return dist, total
    st = building_obj.get("state")
    owner_ctry = None
    if st is not None and player_id is None:
        owner_ctry = _state_fields(data, st).get("country")
    if owner_ctry is None:
        owner_ctry = player_id
    btype = building_obj.get("building")
    idx = _ownership_index(data)
    for oid in owners:
        oe = idx["by_oid"].get(oid)
        if not oe:
            continue
        lv = oe.get("levels") or 0
        ident = oe.get("identity") or {}
        if "country" in ident:
            c = ident["country"]
            dist["state" if c == owner_ctry else "foreign"] += lv
            continue
        ob = ident.get("building")
        if ob == bid:
            if _is_company_building_type(btype):
                dist["company"] += lv
            else:
                dist["laborer"] += lv
            continue
        ob_bt, ob_st = _building_head(data, ob)
        octry = None
        if ob_st is not None:
            octry = _state_fields(data, ob_st).get("country")
        if _is_company_building_type(ob_bt):
            # 公司/区域公司总部: 外国公司判定用公司母国 (区域总部可设在别国),
            # 解析不到公司时回退按总部所在国判定
            _comp, _cn = _company_of_building(data, ob)
            _home = _comp.get("country") if _comp is not None else None
            _ref = _home if _home is not None else octry
            if _ref is not None and _ref != owner_ctry:
                dist["foreign_company"] += lv
            else:
                dist["company"] += lv
        else:
            if octry is not None and octry != owner_ctry:
                dist["foreign"] += lv
            else:
                dist["private"] += lv
    return dist, total


def _self_owned_kind(btype):
    """自持份额 (identity==自身) 按建筑类型的持有人语义。"""
    if not btype:
        return "laborer", "当地劳动力"
    if _is_company_building_type(btype):
        return "company", "公司"
    if btype.startswith("building_subsistence_"):
        return "workforce", "当地农户"
    if (btype in _WORKFORCE_SELF_OWNED_TYPES
            or btype.startswith(_WORKFORCE_SELF_OWNED_PREFIXES)):
        return "workforce", "本处从业者"
    return "laborer", "当地劳动力"


def _workforce_by_building(pops):
    """POP 集合 → {building_id: {pop_type: 劳动力}}。

    pops 可为 {pid: pop对象} (SaveContext.player_pops) 或
    {state_id: [pop对象,...]} (pops_by_state), 仅统计有 workplace 的从业 POP。
    """
    out = {}
    if isinstance(pops, dict):
        if not pops:
            return out
        first = next(iter(pops.values()))
        if isinstance(first, list):
            objs = (o for lst in pops.values() for o in lst)
        else:
            objs = pops.values()
    else:
        objs = pops or []
    for obj in objs:
        if not isinstance(obj, dict):
            continue
        w = obj.get("workplace")
        if w is None:
            continue
        wf = obj.get("workforce")
        if not isinstance(wf, (int, float)) or wf <= 0:
            continue
        t = obj.get("type")
        d = out.setdefault(w, {})
        d[t] = d.get(t, 0) + wf
    return out


def _workforce_summary(workforce_map, bid, limit=3):
    """建筑 id → 从业职业摘要 [{pop_type, zh, workforce, pct}] (按劳动力降序)。"""
    wf = (workforce_map or {}).get(bid)
    if not wf:
        return []
    try:
        from journal import POP_TYPE_NAMES
    except Exception:
        POP_TYPE_NAMES = {}
    total = float(sum(wf.values())) or 1.0
    out = []
    for pt, n in sorted(wf.items(), key=lambda kv: -kv[1])[:limit]:
        out.append({"pop_type": pt,
                    "zh": POP_TYPE_NAMES.get(pt, pt),
                    "workforce": int(round(n)),
                    "pct": round(n / total * 100, 1)})
    return out


def _owner_building_info(data, ob, objs=None, workforce=None):
    """私有/公司份额的持有建筑信息 (含从业职业摘要); 找不到返回 None。
    公司/区域公司总部建筑附归属公司信息 (company_name 自定义名优先 /
    company_country_zh 母国 / hq_kind 总部或区域总部)。"""
    if objs is not None and ob in objs:
        bt = objs[ob].get("building")
        st = objs[ob].get("state")
    else:
        bt, st = _building_head(data, ob)
    loc = _load_loc_all()
    bzh = _building_type_zh(bt, loc) if bt else None
    info = {
        "building_id": ob,
        "building_type": bt,
        "building_zh": bzh,
        "state_id": st,
        "state_zh": _state_zh_cached(data, st) if st is not None else None,
    }
    if _is_company_building_type(bt):
        comp, cname_zh = _company_of_building(data, ob)
        if comp is not None:
            cn = _company_display_name(comp, loc)
            if cn and cn != "未知公司":
                info["company_name"] = cn
            info["company_country_zh"] = cname_zh
            info["hq_kind"] = ("区域总部"
                               if bt.startswith("building_regional_company_")
                               else "总部")
    wf = _workforce_summary(workforce, ob)
    if wf:
        info["workforce"] = wf
    return info


def _ownership_holders(data, bid, player_id=None, building_obj=None,
                       objs=None, workforce=None):
    """结构化所有权持有人列表 → (holders, total_levels)。

    holder 字段:
      kind     : state/foreign/company/foreign_company/private/laborer/workforce
      zh       : 中文持有人词 (如「本楼从业者」「当地劳动力」)
      levels   : 该持有人份额等级数
      pct      : 占该建筑总等级百分比 (无总等级时为 None)
      owner    : 私有/公司/外国公司份额的持有建筑
                 {building_id, building_type, building_zh, state_zh, workforce}
      workforce: 自持份额的本楼从业职业 [{pop_type, zh, workforce, pct}]
    """
    if building_obj is None:
        building_obj = (objs or {}).get(bid) or _building_object(data, bid) or {}
    owners = building_obj.get("owners") or []
    total = building_obj.get("levels") or 0
    if not owners:
        return [], total
    st = building_obj.get("state")
    owner_ctry = None
    if st is not None and player_id is None:
        owner_ctry = _state_fields(data, st).get("country")
    if owner_ctry is None:
        owner_ctry = player_id
    btype = building_obj.get("building")
    self_kind, self_zh = _self_owned_kind(btype)
    idx = _ownership_index(data)
    by_kind = {}   # kind -> {"levels": n, "owner_bids": {ob: levels}, "owner_ctrys": {c: levels}}
    for oid in owners:
        oe = idx["by_oid"].get(oid)
        if not oe:
            continue
        lv = oe.get("levels") or 0
        ident = oe.get("identity") or {}
        if "country" in ident:
            c = ident["country"]
            k = "state" if c == owner_ctry else "foreign"
            d = by_kind.setdefault(k, {"levels": 0, "owner_bids": {}, "owner_ctrys": {}})
            d["levels"] += lv
            if k == "foreign" and c is not None:
                d["owner_ctrys"][c] = d["owner_ctrys"].get(c, 0) + lv
            continue
        ob = ident.get("building")
        if ob == bid:
            d = by_kind.setdefault(self_kind, {"levels": 0, "owner_bids": {}, "owner_ctrys": {}})
            d["levels"] += lv
            continue
        ob_bt, ob_st = _building_head(data, ob)
        octry = None
        if ob_st is not None:
            octry = _state_fields(data, ob_st).get("country")
        if _is_company_building_type(ob_bt):
            # 公司/区域公司总部: 外国公司判定用公司母国 (区域总部可设在别国),
            # 解析不到公司时回退按总部所在国判定
            _comp, _cn = _company_of_building(data, ob)
            _home = _comp.get("country") if _comp is not None else None
            _ref = _home if _home is not None else octry
            k = ("foreign_company"
                 if (_ref is not None and _ref != owner_ctry) else "company")
        else:
            k = "foreign" if (octry is not None and octry != owner_ctry) else "private"
        d = by_kind.setdefault(k, {"levels": 0, "owner_bids": {}, "owner_ctrys": {}})
        d["levels"] += lv
        d["owner_bids"][ob] = d["owner_bids"].get(ob, 0) + lv
    ctry_names = None
    holders = []
    for k, v in sorted(by_kind.items(),
                       key=lambda kv: (-kv[1]["levels"],
                                       _OWNERSHIP_ORDER_ALL.index(kv[0]))):
        lv = v["levels"]
        if not lv:
            continue
        zh_label = self_zh if k == self_kind else _OWNERSHIP_HOLDER.get(k, k)
        h = {"kind": k,
             "zh": zh_label,
             "levels": int(round(lv)),
             "pct": round(lv / total * 100, 1) if total else None}
        if k in ("workforce", "laborer"):
            wf = _workforce_summary(workforce, bid)
            if wf:
                h["workforce"] = wf
        elif k in ("private", "company", "foreign_company", "foreign"):
            owner_list = []
            for ob, olv in sorted(v["owner_bids"].items(),
                                  key=lambda kv: -kv[1]):
                info = _owner_building_info(data, ob, objs=objs,
                                            workforce=workforce)
                if info:
                    info = dict(info,
                                levels=int(round(olv)),
                                pct=round(olv / total * 100, 1) if total else None)
                    owner_list.append(info)
            if k == "foreign" and v["owner_ctrys"]:
                if ctry_names is None:
                    try:
                        _idx, _gp, _dp = _build_indexes(data)
                        ctry_names = build_country_id_names(data, _idx)
                    except Exception:
                        ctry_names = {}
                for oc, olv in sorted(v["owner_ctrys"].items(),
                                      key=lambda kv: -kv[1]):
                    owner_list.append({
                        "country_id": oc,
                        "country_zh": ctry_names.get(oc),
                        "levels": int(round(olv)),
                        "pct": round(olv / total * 100, 1) if total else None,
                    })
            if owner_list:
                owner_list.sort(key=lambda x: -(x.get("levels") or 0))
                h["owner"] = owner_list[0]
                h["owners"] = owner_list
        holders.append(h)
    return holders, total


def _local_division_label(where_or_div):
    """按州/省/殖民地后缀自适应当地称谓: 州→本州, 省→本省, 其余→本地。"""
    s = (where_or_div or "").strip()
    if s.endswith("州"):
        return "本州"
    if s.endswith("省"):
        return "本省"
    return "本地"


def _strip_div_suffix(name):
    return re.sub(r"(?:州|省|殖民地)$", "", (name or "").strip())


def _ownership_entities(holders):
    """将按 kind 聚合的 holders 展开为具体持有人实体列表 (按份额降序)。"""
    entities = []
    for h in (holders or []):
        k = h.get("kind")
        owners = h.get("owners")
        if owners:
            for ow in owners:
                entities.append({
                    "kind": k,
                    "zh": h.get("zh"),
                    "levels": ow.get("levels") or h.get("levels") or 0,
                    "pct": ow.get("pct") if ow.get("pct") is not None else (h.get("pct") or 0),
                    "owner": ow,
                })
        elif h.get("owner"):
            entities.append({
                "kind": k,
                "zh": h.get("zh"),
                "levels": h.get("levels") or 0,
                "pct": h.get("pct") or 0,
                "owner": h["owner"],
            })
        else:
            entities.append({
                "kind": k,
                "zh": h.get("zh"),
                "levels": h.get("levels") or 0,
                "pct": h.get("pct") or 0,
                "owner": None,
            })
    entities.sort(key=lambda e: (-(e.get("pct") or 0), -(e.get("levels") or 0)))
    return entities


def _format_holder_entity(ent, local_state_id=None, local_state_zh=None,
                          local_label="本州"):
    """单个持有人实体 → 自然中文称谓 (当地用本州/本省/本地, 外地用州名)。"""
    kind = ent.get("kind")
    ow = ent.get("owner") or {}
    if kind == "state":
        return "国家"
    if kind == "foreign_company":
        cname = ow.get("company_name") or ow.get("building_zh")
        ctry = ow.get("company_country_zh")
        if ctry and cname:
            return f"{ctry}的{cname}"
        return cname or "外国公司"
    if kind in ("private", "company"):
        name = ow.get("company_name") or ow.get("building_zh")
        if name:
            ow_sid = ow.get("state_id")
            ow_szh = ow.get("state_zh")
            is_local = (
                (local_state_id is not None and ow_sid is not None
                 and ow_sid == local_state_id)
                or (local_state_zh and ow_szh
                    and _strip_div_suffix(ow_szh) == _strip_div_suffix(local_state_zh))
            )
            if is_local:
                return f"{local_label}{name}"
            if ow_szh:
                return f"{ow_szh}的{name}"
            return name
        return ent.get("zh") or ("公司" if kind == "company" else "私人")
    if kind == "foreign":
        if ow.get("country_zh"):
            return f"{ow['country_zh']}政府"
        if ow.get("building_zh"):
            if ow.get("state_zh"):
                return f"{ow['state_zh']}的{ow['building_zh']}"
            return f"外国{ow['building_zh']}"
        return "外国"
    if kind in ("workforce", "laborer"):
        zh = ent.get("zh")
        if zh == "本楼从业者":
            return "本处从业者"
        return zh or ("当地劳动力" if kind == "laborer" else "本处从业者")
    return ent.get("zh") or kind or "未知持有人"


def _formatted_holder_names(holders, local_state_id=None, local_state_zh=None,
                            local_label="本州"):
    """holders → 去重后的具体持有人称谓列表 (按份额降序)。"""
    names = []
    for ent in _ownership_entities(holders):
        nm = _format_holder_entity(
            ent, local_state_id=local_state_id,
            local_state_zh=local_state_zh, local_label=local_label)
        if nm and nm not in names:
            names.append(nm)
    return names


def _ownership_sentence(holders, local_state_id=None, local_state_zh=None,
                        local_label="本州"):
    """按具体持有人生成单层自然句 (消除双层括号); 无数据返回 None。"""
    if not holders:
        return None
    names = _formatted_holder_names(
        holders, local_state_id=local_state_id,
        local_state_zh=local_state_zh, local_label=local_label)
    if not names:
        return None
    if len(names) == 1:
        return f"该建筑物由{names[0]}完全持有"
    joined = "、".join(names[:3]) + ("等" if len(names) > 3 else "")
    return f"该建筑物由{joined}共同持有"


def _pops_by_state(data, state_ids, pops_index=None):
    """单次扫描 pops → {state_id: [POP对象]} (仅玩家州)。
    供家庭采访随机重试时直接取样, 避免每次尝试都整文件重扫 pops。
    pops_index 可选: 已按州分组的 {state_id: [POP对象]} (SaveContext.pops_by_state),
    传入时直接复用。"""
    out = {s: [] for s in (state_ids or [])}
    if not out:
        return out
    if pops_index is not None:
        for sid, lst in pops_index.items():
            if sid in out:
                out[sid] = lst
        return out
    state_ids = set(out)
    pop_db = data.find(b'"pops"')
    if pop_db < 0:
        return out
    db = data.find(b'"database"', pop_db)
    ob = data.find(b'{', db)
    j = ob
    while True:
        i = data.find(b'":{', j)
        if i < 0:
            break
        ob2 = data.find(b'{', i)
        head = data[ob2:min(ob2 + 600, len(data))]
        m_loc = re.search(rb'"location":(\d+)', head)
        if not m_loc:
            j = data.find(b'}', ob2) + 1
            continue
        sid = int(m_loc.group(1))
        if sid not in state_ids:
            j = data.find(b'}', ob2) + 1
            continue
        raw, end = extract_json_object(data, ob2)
        if not raw:
            break
        try:
            obj = json.loads(raw)
        except Exception:
            j = end
            continue
        if isinstance(obj, dict) and obj.get("location") == sid:
            out[sid].append(obj)
        j = end
    return out


def _interview_cands_in_building(sid, bid, pops_index):
    """某州某建筑内的合格 POP 候选 (劳动力>MIN_POP_WORKFORCE 且有有效 SoL)。
    返回 [(sol, 家庭规模, POP对象)]; 供家庭采访随机抽取与审核脚本复用。"""
    cands = []
    for obj in pops_index.get(sid) or []:
        if obj.get("workplace") != bid:
            continue
        if not _pool_workforce_ok(obj):
            continue
        sz = (obj.get("workforce") or 0) + (obj.get("dependents") or 0)
        sol = obj.get("previous_quality_of_life")
        if sol is None or not isinstance(sol, (int, float)):
            continue
        cands.append((sol, sz, obj))
    return cands


def _eligible_interview_pool(state_ids, pops_index, buildings_index):
    """A: 全国候选池 = 所有玩家州中满足「同建筑 ≥2 合格 POP」的建筑。
    返回 [(sid, bid, cands)]; cands 已按 (sol, 规模) 升序。
    等价于「先按州内合格建筑数加权选州, 再州内等概率选合格建筑」,
    避免边疆小州与发达州同权, 也不再只考察某州前 3 栋建筑。"""
    pool = []
    for sid in sorted(state_ids):
        for bid in buildings_index.get(sid) or []:
            cands = _interview_cands_in_building(sid, bid, pops_index)
            if len(cands) >= 2:
                cands.sort(key=lambda x: (x[0], x[1]))
                pool.append((sid, bid, cands))
    return pool


def _apply_interview_prev_filter(pool, prev_interview, state_ids):
    """C: 防连年重复 — 排除上一年已用过的州(含其全部建筑)。
    排除后无可选时回退全池 (单州国家等场景), 保证不因去重而丢样本。"""
    if not prev_interview:
        return pool
    ex_sid = prev_interview.get("location")
    if ex_sid not in state_ids:
        return pool
    filtered = [item for item in pool if item[0] != ex_sid]
    return filtered if filtered else pool


def _pick_interview_set(data, state_ids, ig_slots=None, building_map=None, price_map=None,
                        cid=None, player_tag=None,
                        preferred_state=None, ruler_visited=False,
                        pops_index=None, buildings_index=None,
                        forced_family=None, rnd=None, building_objs=None,
                        prev_interview=None, seed_year=None, govt_key=None,
                        primary_culture_keys=None):
    """在全国候选池中随机选一栋建筑 → 取建筑内 SoL 最低与最高两个 POP
    (劳动力>MIN_POP_WORKFORCE, 与杂志各文章池同一门槛)
    分别作为「民生访谈」与「邻里富户」数据块。
    候选池 (A): 所有玩家州中满足「同建筑 ≥2 合格 POP」的建筑等概率抽取,
    等价于「按州内合格建筑数加权选州, 再州内等概率选合格建筑」。
    prev_interview (C): 传入上一年家庭采访样本时排除其所在州 (防连年重复),
    排除后无可选建筑时回退全池。
    preferred_state: 优先在该州取材 (统治者走访联动); ruler_visited=True 且确实用到
    该州时, 在民生访谈块上打 ruler_visited 标记, 供渲染时让受访者提及统治者到访。
    若该州失业率(失业POP劳动力/该州总人口)>5%, 再附加「失业民生」块:
    该州人口最多的失业 POP + 失业率。全国无合格建筑时返回兜底
    (无采访样本, 渲染层输出兜底文本)。
    forced_family: 指定家庭采访 POP(统治者走访联动时使用), 不再随机选州/建筑。
    返回 {"family_interview", "top_sol_peer", "unemployed_interview"} (缺失为 None)。"""
    state_ids = set(state_ids or [])
    result = {"family_interview": None, "top_sol_peer": None, "unemployed_interview": None}
    if not state_ids:
        return result
    rnd = rnd or random
    # 一次性索引 (单文件扫描), 之后所有随机重试只从内存取样
    if pops_index is None:
        pops_index = _pops_by_state(data, state_ids)
    if buildings_index is None:
        buildings_index = _buildings_by_state(data, state_ids)
    sid = None
    lowest = highest = None
    if forced_family is not None:
        sid = forced_family.get("location")
        bid = forced_family.get("workplace")
        if sid not in state_ids or bid is None:
            return result
        cands = _interview_cands_in_building(sid, bid, pops_index)
        if not cands:
            return result
        cands.sort(key=lambda x: (x[0], x[1]))
        lowest = forced_family
        highest = cands[-1][2]
    else:
        # A: 全国候选池等概率抽取 (合格建筑不足 2 个即不入选)。
        pool = _eligible_interview_pool(state_ids, pops_index, buildings_index)
        pool = _apply_interview_prev_filter(pool, prev_interview, state_ids)
        if not pool:
            return result
        sid, bid, cands = rnd.choice(pool)
        # SoL 升序; 基层样本优先从占该建筑劳动力>=5%或人数>=100的代表性POP中取最低SoL
        # (防止几千人现代工厂里仅15名新迁入赤贫碎片代表全厂基层), 无满足者回退 cands[0]
        total_work = sum(max(0, c[1]) for c in cands)
        rep_cands = [c for c in cands if c[1] >= 100 or (total_work > 0 and c[1] / total_work >= 0.05)]
        lowest = (rep_cands[0][2] if rep_cands else cands[0][2])
        highest = cands[-1][2]
        if lowest is None or highest is None:
            return result
    if lowest is None or highest is None:
        return result
    # 州级上下文
    region_key = _state_region_key(data, sid)
    state_obj = _state_object(data, sid)
    # 州显示名: 动态命名 (naming_data.localized_name) 优先, 回退州域静态名;
    # 分属州重名时带所有者前缀 (与报纸/杂志其他地名同口径)。
    region_name = _state_zh_cached(data, sid)
    if not region_name and region_key:
        region_name = _load_loc_all().get(region_key)
    incorporation = state_obj.get("incorporation") if state_obj else None
    if incorporation is None and state_obj:
        # 未合并殖民地: 存档不写 incorporation, 以 colony_progress 等字段标记 → 记作 0
        incorporation = 0.0
    division = _state_division(incorporation, govt_key)
    harvest_conditions = _harvest_conditions_for(data, region_key)
    pop_needs = (state_obj or {}).get("pop_needs") or {}
    hub_names = _hub_names(state_obj)
    # 出生/死亡修正上下文: 州污染/荒废度 + 全国机构/法律/科技 + 建筑生产方式
    pollution_pct = (_state_region_pollution_map(data).get(region_key, 0.0)
                     if region_key else 0.0)
    devastation = (state_obj.get("devastation") or 0.0) if state_obj else 0.0
    laws = query_laws(data, cid)
    welfare_law = next((l for l in (laws or ())
                        if l in _journal._WELFARE_LAW_LABELS), None)
    # 游戏中妇女默认计入受抚养人口; 有「女性工作/妇女选举权」法律时才计入劳动力
    wife_works = bool(set(laws or []) & {"law_women_in_the_workplace",
                                         "law_womens_suffrage"})
    insts = _country_institution_levels(data, cid)
    health_inv = insts.get("institution_health_system", 0)
    schools_inv = insts.get("institution_schools", 0)
    safety_inv = insts.get("institution_workplace_safety", 0)
    sewerage = "modern_sewerage" in _country_technologies(data, cid)
    bits = _growth_law_bits(laws, health_inv, safety_inv, sewerage)
    btype = (building_map or {}).get(bid)
    bobj = (building_objs or {}).get(bid)
    if isinstance(bobj, dict) and isinstance(bobj.get("production_methods"), list):
        active_pms = [p for p in bobj["production_methods"] if isinstance(p, str)]
    else:
        active_pms = _building_production_methods(data, bid)
    building_group = (_load_building_groups().get(btype) if btype else None)
    # 建筑级上下文只提取一次: 民生访谈/邻里富户/失业板块共用同一建筑与州,
    # 生产方式中文名、建筑名与 hub 名不在每次 _family_from_pop 里重复计算。
    building_ctx = {}
    if btype:
        building_ctx["workplace"] = _building_type_zh(btype)
        hub_cat = _hub_for_building(btype)
        if hub_cat:
            if state_obj is not None:
                building_ctx["hub_name"] = _hub_name_for(state_obj, hub_cat)
            elif hub_names:
                building_ctx["hub_name"] = hub_names[HUB_ORDER.index(hub_cat)]
    building_ctx["pms_zh"] = _pm_names_zh(active_pms, drop_raw=True) if bid is not None else None
    movement_names = _movement_names_zh(
        data, player_tag, primary_culture_keys=primary_culture_keys)
    own_block = None
    if bid is not None and cid is not None:
        holders, _own_total = _ownership_holders(
            data, bid, cid, building_obj=bobj, objs=building_objs,
            workforce=_workforce_by_building(pops_index))
        summary = _ownership_sentence(
            holders, local_state_id=sid, local_state_zh=region_name,
            local_label=_local_division_label(division or ""))
        if holders:
            own_block = {"summary": summary, "holders": holders}
    common = dict(region_name=region_name, region_key=region_key, ig_slots=ig_slots,
                  building_map=building_map, incorporation=incorporation,
                  division=division,
                  harvest_conditions=harvest_conditions, pop_needs=pop_needs,
                  hub_names=hub_names, price_map=price_map,
                  state_obj=state_obj, building_ctx=building_ctx,
                  vital=dict(pollution_pct=pollution_pct, devastation=devastation,
                             bits=bits, schools_inv=schools_inv,
                             building_group=building_group, active_pms=active_pms,
                             institutions_active=bool(incorporation and incorporation >= 1)),
                  movement_names=movement_names, workplace_ownership=own_block,
                  welfare_law=welfare_law)
    family = _family_from_pop(
        lowest,
        children_seed=f"{seed_year or '?'}|{cid}|family|{bid or sid}",
        wife_works=wife_works, **common)
    if ruler_visited and preferred_state is not None and sid == preferred_state:
        family["ruler_visited"] = True
    result["family_interview"] = family
    result["top_sol_peer"] = _family_from_pop(
        highest,
        children_seed=f"{seed_year or '?'}|{cid}|peer|{bid or sid}",
        wife_works=wife_works, **common)
    # 失业率: (该州失业POP的劳动力) / (该州总人口)
    total_pop = 0
    unemployed_work = 0
    unemployed_big = None
    unemployed_big_sz = 0
    for obj in pops_index.get(sid) or []:
        wf = obj.get("workforce") or 0
        dep = obj.get("dependents") or 0
        total_pop += wf + dep
        if obj.get("workplace") is None:
            unemployed_work += wf
            sz = wf + dep
            if _pool_workforce_ok(obj) and sz > unemployed_big_sz:
                unemployed_big_sz = sz
                unemployed_big = obj
    rate = unemployed_work / total_pop if total_pop else 0.0
    if rate > 0.05 and unemployed_big is not None:
        uni = _family_from_pop(
            unemployed_big,
            children_seed=f"{seed_year or '?'}|{cid}|unemployed|{sid}",
            wife_works=wife_works, **common)
        uni["unemployment_rate_pct"] = round(rate * 100, 2)
        result["unemployed_interview"] = uni
    return result

# ---------------------------------------------------------------------------
# 战争解析
# ---------------------------------------------------------------------------

def _build_indexes(data):
    """一次遍历构建三种索引, 供列强判定与战争解析共用:
      index   : {cid: {"definition", "prestige"(最后值), "is_main_tag"}}
      gp_ids  : 列强国家 id 集合 (prestige 排名前 8)
      dp_index: {dp_id: dp对象} (diplomatic_plays.database, 含伤亡/花费数据)
    """
    index = {}
    _IDOBJ = re.compile(rb'"(\d+)":\{')
    cm = data.find(b'"country_manager"')
    if cm >= 0:
        # 只遍历 country_manager 对象内部 (其后是 pops/states 等, 数字对象可能混入)
        cm_brace = data.find(b'{', cm)
        cm_end = _object_end(data, cm_brace)
        db = data.find(b'"database"', cm)
        ob = data.find(b'{', db)
        j = ob
        while True:
            # 精确匹配 '"数字":{' (database 里可能有 '"0":"none"' 等字符串值, 不能用范围取 id)
            m = _IDOBJ.search(data, j, cm_end - 1)
            if not m:
                break
            ob2 = m.start() + len(m.group(0)) - 1
            raw, end = extract_json_object(data, ob2)
            if not raw:
                break
            try:
                obj = json.loads(raw)
            except Exception:
                j = end
                continue
            if isinstance(obj, dict) and (obj.get("definition") or obj.get("is_main_tag")):
                entry = {"definition": obj.get("definition"),
                         "is_main_tag": bool(obj.get("is_main_tag"))}
                cults = obj.get("cultures")
                if isinstance(cults, list) and cults:
                    entry["cultures"] = cults
                dn = obj.get("dynamic_name") or {}
                if isinstance(dn, dict):
                    dyn_name = dn.get("dynamic_country_name")
                    if dyn_name:
                        entry["dyn_name"] = dyn_name
                    if dn.get("use_overlord_prefix"):
                        entry["use_overlord_prefix"] = True
                # 特许公司附庸国: 存档国对象带 founding_company (公司id) 与
                # government=gov_chartered_company; 非公司国存档写入无符号 32 位哨兵 4294967295
                fc = obj.get("founding_company")
                if isinstance(fc, int) and 0 <= fc < 4294967295:
                    entry["founding_company"] = fc
                gov = obj.get("government")
                if isinstance(gov, str):
                    entry["government"] = gov
                cap = obj.get("capital")
                if isinstance(cap, int) and 0 <= cap < 4294967295:
                    entry["capital"] = cap
                ctype = obj.get("type")
                if isinstance(ctype, str):
                    entry["country_type"] = ctype
                pre = obj.get("prestige")
                if isinstance(pre, dict):
                    chans = pre.get("channels") or {}
                    last = None
                    for ch in chans.values():
                        vals = ch.get("values") or []
                        if vals:
                            last = vals[-1]
                    if last is not None:
                        entry["prestige"] = last
                index[int(m.group(1))] = entry
            j = end
    # 列强 = prestige 排名前 8 (V3 无 rank 字段, 列强由声望动态决定)
    ranked = sorted([cid for cid, e in index.items()
                     if e.get("prestige") is not None],
                    key=lambda c: -index[c]["prestige"])
    gp_ids = set(ranked[:8])
    # diplomatic_plays.database: war 的伤亡/花费存在关联的 dp 对象里
    dp_index = {}
    dm = data.find(b'"diplomatic_plays":{"database"')
    if dm >= 0:
        dp_brace = data.find(b'{', dm)
        dp_end = _object_end(data, dp_brace)
        dob = data.find(b'{', data.find(b'"database"', dm))
        j = dob
        while True:
            m = _IDOBJ.search(data, j, dp_end - 1)
            if not m:
                break
            ob2 = m.start() + len(m.group(0)) - 1
            raw, end = extract_json_object(data, ob2)
            if not raw:
                break
            try:
                obj = json.loads(raw)
            except Exception:
                j = end
                continue
            if isinstance(obj, dict) and ("war" in obj or "casualties" in obj):
                dp_index[int(m.group(1))] = obj
            j = end
    return index, gp_ids, dp_index

def _dp_casualties(dp_obj):
    """从 diplomatic_play 对象提取伤亡: {cid: 总伤亡}。
    只累加死亡(不含 wounded)，优先使用 *_by_front 汇总值，避免同一伤亡在
    *_by_culture 与 *_by_front 中重复计算；存档值为浮点，原样保留。"""
    cas = {}
    for c in dp_obj.get("casualties") or []:
        if not isinstance(c, dict):
            continue
        cid = c.get("country")
        if cid is None:
            continue
        total = _sum_casualty_fields(c, (
            "casualties_from_battles_by_front",
            "casualties_from_attrition_by_front",
        ))
        if total == 0.0:
            total = _sum_casualty_fields(c, (
                "casualties_from_battles_by_culture",
                "casualties_from_attrition_by_culture",
            ))
        if total:
            cas[cid] = round(cas.get(cid, 0) + total, 6)
    return cas


def _dp_wounded(dp_obj):
    """从 diplomatic_play 对象提取负伤: {cid: 总负伤} (不含死亡)。
    与 _dp_casualties 同口径: 优先 *_by_front 汇总, 避免与 *_by_culture 重复计算。"""
    wnd = {}
    for c in dp_obj.get("casualties") or []:
        if not isinstance(c, dict):
            continue
        cid = c.get("country")
        if cid is None:
            continue
        total = _sum_casualty_fields(c, (
            "wounded_from_battles_by_front",
            "wounded_from_attrition_by_front",
        ))
        if total == 0.0:
            total = _sum_casualty_fields(c, (
                "wounded_from_battles_by_culture",
                "wounded_from_attrition_by_culture",
            ))
        if total:
            wnd[cid] = round(wnd.get(cid, 0) + total, 6)
    return wnd


def _sum_casualty_fields(entry, keys):
    """累加某国 casualties 对象中指定字段的数值之和。"""
    total = 0.0
    for key in keys:
        value = entry.get(key)
        if isinstance(value, dict):
            total += sum(x for x in value.values() if isinstance(x, (int, float)))
        elif isinstance(value, (int, float)):
            total += value
    return total


def _country_record_cost(record):
    """计算一个国家 country_record 的战争花费。"""
    if not isinstance(record, dict):
        return 0.0
    cost = 0.0
    goods = ((record.get("materiel_cost_of_war") or {}).get("goods")) or {}
    if isinstance(goods, dict):
        for g in goods.values():
            if isinstance(g, dict) and isinstance(g.get("value"), (int, float)):
                cost += g["value"]
    wage = record.get("wage_cost_of_war")
    if isinstance(wage, (int, float)):
        cost += wage
    return cost


def _dp_costs_by_country(dp_obj):
    """从 diplomatic_play 的 country_records 提取各国战争花费: {cid: cost}。"""
    costs = {}
    for r in dp_obj.get("country_records") or []:
        if not isinstance(r, dict):
            continue
        cid = r.get("country")
        if cid is None:
            continue
        costs[cid] = round(costs.get(cid, 0.0) + _country_record_cost(r), 2)
    return costs


def _dp_costs(dp_obj):
    """总战争花费：各国花费之和。"""
    return round(sum(_dp_costs_by_country(dp_obj).values()), 2)


def _fallback_country_name(tag, cid=None):
    """Readable placeholder for a country whose name is not in the save.
    A D## TAG means a revolutionary/rebel country that has already been
    removed from country_manager; any other bare TAG is an unnamed country."""
    if isinstance(tag, str):
        t = tag.strip()
        if re.fullmatch(r"D\d{2}", t):
            return "地方起义军"
        if re.fullmatch(r"[A-Z][A-Z0-9]{1,3}", t):
            return "无名国家"
    return "地方起义军" if isinstance(cid, int) else "未知国家"


def _infer_dead_war_country_name(cid, dp, id_names, loc):
    """为已从 country_manager 抹去的战败起义/革命参战方推断可读名称。

    优先顺序:
      1. dp.casualties 中该国伤亡最多的文化名 + 「起义」/「革命军」;
      2. dp.type == dp_revolution 且对手国名已知 → 「<对手国>革命军」;
      3. dp.strategic_region 本地化中文名 + 「起义」;
      4. dp.target 对手国名 + 「分离起义」。
    """
    if not isinstance(dp, dict):
        return None
    dp_type = dp.get("type") or ""
    if dp_type == "dp_revolution":
        suffix = "革命军"
    elif dp_type in ("dp_secession", "dp_native_uprising", "dp_cultural_secession"):
        suffix = "起义"
    else:
        suffix = "起义"

    # 1. 从 dp.casualties[*].casualties_from_*_by_culture 找该国主伤亡文化
    best_cult_id = None
    best_val = 0.0
    for c in dp.get("casualties") or []:
        if not isinstance(c, dict) or c.get("country") != cid:
            continue
        for fld in ("casualties_from_battles_by_culture",
                    "casualties_from_attrition_by_culture"):
            by_c = c.get(fld)
            if not isinstance(by_c, dict):
                continue
            for k, v in by_c.items():
                if isinstance(v, (int, float)) and v > best_val:
                    try:
                        best_cult_id = int(k)
                        best_val = float(v)
                    except (TypeError, ValueError):
                        pass
    if best_cult_id is not None:
        cname = culture_id_to_name(best_cult_id)
        if cname:
            return f"{cname}{suffix}"

    # 2. 内战革命方 → <母国>革命军
    tgt = dp.get("target")
    tgt_nm = id_names.get(tgt) if isinstance(tgt, int) and tgt != cid else None
    if dp_type == "dp_revolution" and tgt_nm:
        return f"{tgt_nm}革命军"

    # 3. 战略区名 + 起义
    sr = dp.get("strategic_region")
    if isinstance(sr, str) and sr:
        sr_zh = _clean_loc_name(loc.get(sr), loc) if loc.get(sr) else None
        if sr_zh:
            return f"{sr_zh}{suffix}"

    # 4. 分离目标母国 + 分离起义
    if tgt_nm:
        return f"{tgt_nm}分离起义"
    return None


def _months_between(start, end):
    """两个 V3 日期之间的整月数 (供战事迁延/僵局判定)。"""
    a, b = _v3_date_tuple(start), _v3_date_tuple(end)
    if not a or not b:
        return None
    return (b[0] - a[0]) * 12 + (b[1] - a[1])


def _war_leader_support(parts, dp_initiator, dp_target):
    """战争双方主帅 (dp 发起方/应战方) 的当前战争支持 {side: 0-100}。"""
    out = {}
    for side, cid in (("initiator", dp_initiator), ("target", dp_target)):
        if cid is None:
            continue
        for p in parts:
            if p.get("id") == cid and isinstance(p.get("war_support"), (int, float)):
                out[side] = p["war_support"]
                break
    return out


def parse_wars(data, names, player_id=None, index=None, gp_ids=None, dp_index=None,
               save_date=None):
    """解析 war_manager.database 中的战争, 只保留玩家或列强参与的。
    伤亡/花费从关联的 diplomatic_play 对象读取(war.diplomatic_play → dp)。
    返回 [{start_date, peace_date, participants:[{id,definition,name,side,rank}],
           casualties, casualties_total, total_cost, ended, player_involved,
           dp_initiator, dp_target}]

    ended 判定: peace_date 存在且不晚于存档日期(save_date)才算已结束;
    和平日期晚于存档日期时, 该日期只是 AI 向玩家提出的和约计划,
    玩家未接受前不构成和平, 直接视为不存在和平(peace_date 置空)。"""
    if index is None or gp_ids is None or dp_index is None:
        index, gp_ids, dp_index = _build_indexes(data)
    id_names = build_country_id_names(data, index, dp_index=dp_index)
    loc = _load_loc_all()
    save_tuple = _v3_date_tuple(save_date) if save_date else None
    wars = []
    wm = data.find(b'"war_manager"')
    if wm < 0:
        return wars
    wm_brace = data.find(b'{', wm)
    wm_end = _object_end(data, wm_brace)
    db = data.find(b'"database"', wm)
    ob = data.find(b'{', db)
    j = ob
    _IDOBJ = re.compile(rb'"(\d+)":\{')
    while True:
        m = _IDOBJ.search(data, j, wm_end - 1)
        if not m:
            break
        wid = m.group(1).decode()
        ob2 = m.start() + len(m.group(0)) - 1
        raw, end = extract_json_object(data, ob2)
        if not raw:
            break
        try:
            wobj = json.loads(raw)
        except Exception:
            j = end
            continue
        if not isinstance(wobj, dict) or "war_participants" not in wobj:
            j = end
            continue
        # 关联的外交博弈: 提供双方阵营(side)与主要方(initiator/target)
        dp_id = wobj.get("diplomatic_play")
        dp = dp_index.get(dp_id) if dp_id is not None else None
        side_by_cid = {}
        primary_ids = set()
        dp_initiator = None
        dp_target = None
        if player_id is not None:
            primary_ids.add(player_id)
        if dp:
            side_by_cid = {r.get("country"): r.get("side", "")
                           for r in dp.get("country_records") or [] if isinstance(r, dict)}
            dp_initiator = dp.get("initiator")
            dp_target = dp.get("target")
            for v in (dp_initiator, dp_target):
                if isinstance(v, int):
                    primary_ids.add(v)
        parts = []
        for p in wobj.get("war_participants", []):
            if isinstance(p, dict):
                cid = p.get("country")
                entry = index.get(cid) or {}
                tag = entry.get("definition")
                ws = p.get("war_support")
                is_gp = cid in gp_ids
                side = side_by_cid.get(cid, p.get("side", ""))
                # 外交博弈主方不在 country_records 时, 用 dp 的 initiator/target 补全阵营
                if not side:
                    if cid == dp_initiator:
                        side = "initiator"
                    elif cid == dp_target:
                        side = "target"
                nm = id_names.get(cid)
                if not nm and tag and not re.fullmatch(r"D\d{2}", tag):
                    nm = names.get(tag)
                if not nm:
                    nm = _infer_dead_war_country_name(cid, dp, id_names, loc)
                if not nm:
                    # The country object may be gone from country_manager
                    # (the save stores "none" for it), so only the TAG is left.
                    nm = _fallback_country_name(tag, cid)
                parts.append({
                    "id": cid, "definition": tag,
                    "name": nm,
                    "side": side,
                    "rank": "great_power" if is_gp else "minor_power",
                    "prestige": entry.get("prestige"),
                    "war_support": round(ws, 1) if isinstance(ws, (int, float)) else None,
                    "primary": is_gp or cid in primary_ids,
                })
        # 伤亡/花费: 关联的 diplomatic_play (dp id 4294967295 = 无关联)
        cas_by_cid = _dp_casualties(dp) if dp else {}
        wnd_by_cid = _dp_wounded(dp) if dp else {}
        cost_by_cid = _dp_costs_by_country(dp) if dp else {}
        total_cost = round(sum(cost_by_cid.values()), 2) if cost_by_cid else None
        casualties_by_side = {}
        wounded_by_side = {}
        costs_by_side = {}
        for cid, val in cas_by_cid.items():
            side = side_by_cid.get(cid)
            if side:
                casualties_by_side[side] = round(casualties_by_side.get(side, 0.0) + val, 6)
        for cid, val in wnd_by_cid.items():
            side = side_by_cid.get(cid)
            if side:
                wounded_by_side[side] = round(wounded_by_side.get(side, 0.0) + val, 6)
        for cid, val in cost_by_cid.items():
            side = side_by_cid.get(cid)
            if side:
                costs_by_side[side] = round(costs_by_side.get(side, 0.0) + val, 2)
        player_involved = player_id is not None and any(p.get("id") == player_id for p in parts)
        has_great_power = any(p.get("rank") == "great_power" for p in parts)
        # 只保留玩家参与 或 有列强参与的战争
        if not (player_involved or has_great_power):
            j = end
            continue
        # 1.15 拉锯/僵局判定: 双方主帅支持均跌破四分之一 (危险区间) 且战事
        # 已逾半年 (游戏 WAR_STALEMATE_MONTHS=6); 支持均不足半数则记作迁延。
        leader_support = _war_leader_support(parts, dp_initiator, dp_target)
        war_months = _months_between(wobj.get("start_date"), save_date)
        ls = list(leader_support.values())
        both_led = len(ls) == 2 and war_months is not None and war_months >= 6
        stalemate_watch = bool(both_led and all(v <= 25 for v in ls))
        attrition = bool(both_led and all(v <= 50 for v in ls))
        # 和平日期判定: 晚于存档日期的和约只是计划, 视作不存在和平
        peace = wobj.get("peace_date")
        ended = False
        if peace and peace != "1.1.1":
            p_tuple = _v3_date_tuple(peace)
            if save_tuple and p_tuple:
                ended = p_tuple <= save_tuple
            else:
                ended = True
            if not ended:
                peace = None
        wars.append({
            "id": wid,
            "start_date": wobj.get("start_date"),
            "peace_date": peace,
            "ended": ended,
            "player_involved": player_involved,
            "war_months": war_months,
            "leader_support": leader_support,
            "stalemate_watch": stalemate_watch,
            "attrition": attrition,
            "casualties": cas_by_cid,
            "casualties_total": round(sum(cas_by_cid.values()), 3) if cas_by_cid else None,
            "casualties_by_side": casualties_by_side,
            "wounded": wnd_by_cid,
            "wounded_total": round(sum(wnd_by_cid.values()), 3) if wnd_by_cid else None,
            "wounded_by_side": wounded_by_side,
            "total_cost": total_cost,
            "costs_by_side": costs_by_side,
            "participants": parts,
            "dp_initiator": dp_initiator,
            "dp_target": dp_target,
        })
        j = end
    return wars

def _prev_year_player_wars(wars, year):
    """筛选「前一年玩家国家发生的战争」及其结果。
    战争区间与上一历年 [year-1.1.1, year.1.1) 有交集且玩家参战即保留:
      - 上一历年开战且仍进行中的战争(本年继续)也会保留;
      - 上一历年之前就已结束的战争不保留。
    返回原 wars 条目的子集。"""
    if not year or not wars:
        return []
    prev_start = (year - 1, 1, 1)
    cur_start = (year, 1, 1)
    out = []
    for w in wars:
        if not w.get("player_involved"):
            continue
        start = _v3_date_tuple(w.get("start_date"))
        if not start:
            continue
        peace = w.get("peace_date")
        w_end = _v3_date_tuple(peace) if peace and peace != "1.1.1" else (9999, 12, 31)
        # 开始于本年之前, 且结束不早于上一历年年初 → 与上一历年有交集
        if start < cur_start and w_end >= prev_start:
            out.append(w)
    return out


def _last_year_wars(wars, year):
    """筛选去年(上一历年)发生的战争: 区间与 [year-1.1.1, year.1.1) 有交集。
    输入 wars 已由 parse_wars 限定为玩家参战或列强参战的战争;
    此处只保留主要参加者(玩家 / 列强 / 外交博弈的主要方 initiator+target,
    去掉英方一长串附庸等非主要参与者), 并按开始日期排序。
    返回含 participants(已过滤) 的 wars 子集, 供「战事专电」渲染。"""
    if not year or not wars:
        return []
    prev_start = (year - 1, 1, 1)
    cur_start = (year, 1, 1)
    out = []
    for w in wars:
        start = _v3_date_tuple(w.get("start_date"))
        if not start:
            continue
        peace = w.get("peace_date")
        w_end = _v3_date_tuple(peace) if peace and peace != "1.1.1" else (9999, 12, 31)
        # 开始于本年之前, 且结束不早于上一历年年初 → 与上一历年有交集
        if not (start < cur_start and w_end >= prev_start):
            continue
        ps = [p for p in w.get("participants", []) if p.get("primary")]
        if not ps:
            continue
        w2 = dict(w)
        w2["participants"] = ps
        out.append(w2)
    out.sort(key=lambda x: _v3_date_tuple(x.get("start_date")) or (0, 0, 0))
    return out


# ===========================================================================
# 杂志数据层: 战役 / 移民 / 同化改信 / 士兵POP / 跨年指纹比对
# ===========================================================================

POP_FP_TYPES = {
    "peasants", "laborers", "farmers", "aristocrats", "officers",
    "clergymen", "capitalists", "bureaucrats", "clerks", "engineers",
    "machinists", "shopkeepers", "soldiers", "slaves", "academics",
}


def _state_zh(data, state_id):
    """州 id → 中文名 (动态命名优先, 回退州域静态名; 均失败 None)。"""
    return _state_zh_cached(data, state_id)


def _state_zh_from_sobj(sobj):
    """已解析州对象 → 中文名 (动态命名优先, 回退州域静态名)。"""
    zh = _state_naming_zh(sobj)
    if zh:
        return zh
    rk = (sobj or {}).get("region")
    if not rk:
        return None
    return _load_loc_all().get(rk) or rk


def _state_migration_buckets(sobj):
    """从州对象提取迁移桶列表。
    存档结构: migration_buckets = [身份对象{culture,religion,type,is_slave},
    数据对象{num_to_migrate,target_state,pops{pop_id:数量},expiration_date}, ...交替]。"""
    buckets = (sobj or {}).get("migration_buckets") or []
    if not isinstance(buckets, list):
        return []
    out = []
    identity = {}
    for b in buckets:
        if not isinstance(b, dict):
            continue
        if "culture" in b or "religion" in b:
            identity = {
                "culture_id": b.get("culture"),
                "religion": b.get("religion"),
                "type": b.get("type"),
                "is_slave": bool(b.get("is_slave")),
            }
            continue
        if "target_state" not in b:
            continue
        rec = dict(identity)
        rec.update({
            "num": b.get("num_to_migrate"),
            "expiration_date": b.get("expiration_date"),
            "target_state": b.get("target_state"),
            "pops": b.get("pops") or {},
        })
        out.append(rec)
    return out


# V3 存档 5 位小数人口计数的统一量纲: 1.00000 = 100,000 人 (0.00001 = 1 人)
_POP_SCALE = 100000


def _fmt_mig_people(n):
    """自然中文人口数格式化 (≥1 万按「X.X万」，以下千位逗号；不含工程词)。"""
    if not isinstance(n, (int, float)) or n <= 0:
        return "0"
    if n >= 10000:
        return f"{n / 10000:.1f}万"
    return f"{int(round(n)):,}"


def _migration_records_zh(data, sobj, ctx=None, origin_sid=None):
    """迁移桶 → 带中文州名/文化/宗教的完整记录 (单位按 _POP_SCALE = 100,000 换算)。
    换算后不足 1 人的微量记录直接丢弃, 避免「约0人」进提示词。"""
    out = []
    origin_zh = (ctx.state_zh(origin_sid)
                 if (ctx is not None and origin_sid is not None)
                 else _state_zh_from_sobj(sobj))
    for r in _state_migration_buckets(sobj):
        rec = dict(r)
        rec["origin_state"] = origin_zh
        if origin_sid is not None:
            rec["origin_state_id"] = origin_sid
        tsid = r.get("target_state")
        target_name = (ctx.state_zh(tsid) if ctx is not None
                       else _state_zh(data, tsid))
        if not target_name:
            # 运行时州 id 已释放/重排且无上一年映射: 省略该条, 不写裸 id。
            continue
        rec["target_name"] = target_name
        cid = r.get("culture_id")
        rec["culture_zh"] = culture_id_to_name(cid) if cid is not None else None
        rec["culture_key"] = culture_id_to_key(cid) if cid is not None else None
        rec["religion_zh"] = _religion_zh(r.get("religion"))
        num = r.get("num")
        rec["num_people"] = (int(round(num * _POP_SCALE))
                             if isinstance(num, (int, float)) else None)
        if (rec["num_people"] or 0) < 1:
            continue
        rec["kind"] = "bucket_pending"
        rec.pop("pops", None)
        out.append(rec)
    out.sort(key=lambda x: -(x.get("num_people") or 0))
    return out


def _scan_outbound_mass_migrations(data, ctx, player_cid, player_sids,
                                   country_names):
    """快速检索外国州上以本国为来源国 (country == player_cid) 的大规模移民潮。"""
    out = []
    if not data or player_cid is None:
        return out
    sm = data.find(b'"states":{"database"')
    if sm < 0:
        return out
    s_ob = data.find(b'{', data.find(b'"database"', sm))
    if s_ob < 0:
        return out
    s_end = _object_end(data, s_ob)
    pos = s_ob
    needle = b'"mass_migration":{'
    while True:
        idx = data.find(needle, pos, s_end)
        if idx < 0:
            break
        mm_ob = idx + len(needle) - 1
        raw_mm, mm_end = extract_json_object(data, mm_ob)
        pos = mm_end if mm_end > idx else (idx + len(needle))
        if not raw_mm:
            continue
        try:
            mm = json.loads(raw_mm)
        except Exception:
            continue
        if not isinstance(mm, dict) or mm.get("country") != player_cid:
            continue
        # 向前找该州 id 与所有者
        pre = data[max(s_ob, idx - 8000):idx]
        m_ids = list(re.finditer(rb'"(\d+)":\{"region":', pre))
        if not m_ids:
            continue
        tsid = int(m_ids[-1].group(1))
        if tsid in player_sids:
            continue
        tsobj = ctx.state_object(tsid) or {}
        tcid = tsobj.get("country")
        if tcid == player_cid:
            continue
        em = (tsobj.get("last_week_pop_migration_statistics")
              or tsobj.get("pop_migration_statistics") or {})
        wi = em.get("weekly_immigration") or 0.0
        cul_id = mm.get("culture")
        out.append({
            "direction": "outbound",
            "target_state_id": tsid,
            "target_state": ctx.state_zh(tsid) or f"州{tsid}",
            "target_country_id": tcid,
            "target_country": (country_names or {}).get(tcid) or str(tcid or ""),
            "culture_id": cul_id,
            "culture_zh": culture_id_to_name(cul_id),
            "culture_key": culture_id_to_key(cul_id),
            "origin_country_id": player_cid,
            "origin_country": (country_names or {}).get(player_cid) or "",
            "weekly_in_people": int(round(wi * _POP_SCALE)),
            "annual_in_people": int(round(wi * _POP_SCALE * 52)),
        })
    return out


def _collect_migration_overview(melted, ctx, state_ids, player_cid,
                                country_names, country=None, report_year=None):
    """三层人口流动总账采集:
      1) mass_migrations: 活跃大规模移民目标 (本国迁入 + 国民大批迁出);
      2) migration_summary: 基于 last_week_pop_migration_statistics 的全美年化总流向、
         热门迁入/迁出州与跨国来源国/去向国明细;
      3) recent_communities: 近期在玩家州新设立的非主体文化社区。"""
    ctx.ensure_culture_map()
    player_sids = set(state_ids or [])
    cnames = country_names or {}
    mass_migrations = []
    inbound_states = []
    outbound_states = []
    foreign_origins = {}      # cid -> {"country_id", "country", "states": set, "hits": int}
    foreign_dests = {}        # cid -> {"country_id", "country", "states": set, "hits": int}
    total_wi = 0.0
    total_we = 0.0

    # 缓存涉及的外州所有者, 避免重复查询
    owner_cache = {}
    def _state_owner(sid):
        if sid not in owner_cache:
            o = ctx.state_object(sid)
            owner_cache[sid] = (o.get("country") if isinstance(o, dict) else None)
        return owner_cache[sid]

    for sid in state_ids:
        sobj = ctx.state_object(sid)
        if not sobj:
            continue
        st_zh = ctx.state_zh(sid) or f"州{sid}"
        em = (sobj.get("last_week_pop_migration_statistics")
              or sobj.get("pop_migration_statistics") or {})
        wi = float(em.get("weekly_immigration") or 0.0)
        we = float(em.get("weekly_emigration") or 0.0)
        total_wi += wi
        total_we += we
        ann_in = int(round(wi * _POP_SCALE * 52))
        ann_out = int(round(we * _POP_SCALE * 52))

        mm = sobj.get("mass_migration")
        is_mm = isinstance(mm, dict) and mm.get("culture") is not None
        if is_mm:
            cul_id = mm.get("culture")
            src_cid = mm.get("country")
            mass_migrations.append({
                "direction": "inbound",
                "target_state_id": sid,
                "target_state": st_zh,
                "culture_id": cul_id,
                "culture_zh": culture_id_to_name(cul_id),
                "culture_key": culture_id_to_key(cul_id),
                "origin_country_id": src_cid,
                "origin_country": cnames.get(src_cid) or str(src_cid or ""),
                "weekly_in_people": int(round(wi * _POP_SCALE)),
                "annual_in_people": ann_in,
            })

        f_src_countries, f_src_states, d_src_states = [], [], []
        for s_in in (em.get("immigration_states") or []):
            if s_in is None:
                continue
            sname = ctx.state_zh(s_in)
            scid = _state_owner(s_in)
            if scid is not None and scid != player_cid:
                cname = cnames.get(scid) or ""
                if cname and cname not in f_src_countries:
                    f_src_countries.append(cname)
                if sname:
                    f_src_states.append({"state_id": s_in, "state": sname,
                                         "country_id": scid, "country": cname})
                if cname:
                    fo = foreign_origins.setdefault(
                        scid, {"country_id": scid, "country": cname,
                               "states": set(), "hits": 0})
                    if sname:
                        fo["states"].add(sname)
                    fo["hits"] += 1
            elif sname:
                d_src_states.append({"state_id": s_in, "state": sname})

        f_dst_countries, d_dst_states = [], []
        for s_out in (em.get("emigration_states") or []):
            if s_out is None:
                continue
            sname = ctx.state_zh(s_out)
            dcid = _state_owner(s_out)
            if dcid is not None and dcid != player_cid:
                cname = cnames.get(dcid) or ""
                if cname and cname not in f_dst_countries:
                    f_dst_countries.append(cname)
                if cname:
                    fd = foreign_dests.setdefault(
                        dcid, {"country_id": dcid, "country": cname,
                               "states": set(), "hits": 0})
                    if sname:
                        fd["states"].add(sname)
                    fd["hits"] += 1
            elif sname:
                d_dst_states.append({"state_id": s_out, "state": sname})

        if ann_in >= 500:
            inbound_states.append({
                "state_id": sid,
                "state": st_zh,
                "weekly_in": int(round(wi * _POP_SCALE)),
                "annual_in": ann_in,
                "annual_out": ann_out,
                "foreign_countries": f_src_countries[:5],
                "foreign_states": f_src_states[:5],
                "domestic_states": d_src_states[:5],
                "domestic_count": len(d_src_states),
                "is_mass_migration": is_mm,
            })
        if ann_out >= 500:
            outbound_states.append({
                "state_id": sid,
                "state": st_zh,
                "weekly_out": int(round(we * _POP_SCALE)),
                "annual_out": ann_out,
                "foreign_countries": f_dst_countries[:5],
                "domestic_states": d_dst_states[:5],
            })

    # 补充本国国民对外大规模移民
    mass_migrations.extend(_scan_outbound_mass_migrations(
        melted, ctx, player_cid, player_sids, cnames))
    mass_migrations.sort(key=lambda x: (0 if x.get("direction") == "inbound" else 1,
                                        -(x.get("annual_in_people") or 0)))

    inbound_states.sort(key=lambda x: -x["annual_in"])
    outbound_states.sort(key=lambda x: -x["annual_out"])
    top_fo = [
        {"country_id": v["country_id"], "country": v["country"],
         "states": sorted(v["states"])[:4], "hits": v["hits"]}
        for v in sorted(foreign_origins.values(),
                        key=lambda x: (-x["hits"], -len(x["states"])))[:6]
    ]
    top_fd = [
        {"country_id": v["country_id"], "country": v["country"],
         "states": sorted(v["states"])[:4], "hits": v["hits"]}
        for v in sorted(foreign_dests.values(),
                        key=lambda x: (-x["hits"], -len(x["states"])))[:5]
    ]

    total_weekly_in = int(round(total_wi * _POP_SCALE))
    total_weekly_out = int(round(total_we * _POP_SCALE))
    total_annual_in = int(round(total_wi * _POP_SCALE * 52))
    total_annual_out = int(round(total_we * _POP_SCALE * 52))
    summary = {
        "total_weekly_in": total_weekly_in,
        "total_weekly_out": total_weekly_out,
        "total_annual_in": total_annual_in,
        "total_annual_out": total_annual_out,
        "net_annual": total_annual_in - total_annual_out,
        "top_inbound_states": inbound_states[:6],
        "top_outbound_states": outbound_states[:4],
        "top_foreign_origins": top_fo,
        "top_foreign_destinations": top_fd,
    }

    # 近期新建的非主体文化社区 (供杂志新家园/移民落脚点风味)
    prim_ids = set((country or {}).get("cultures") or [])
    _, cc_by_state = ctx.cultural_communities(state_ids)
    recent_cc = []
    for sid, items in cc_by_state.items():
        st_zh = ctx.state_zh(sid) or f"州{sid}"
        for c in items:
            cid_c = c.get("culture_id")
            if cid_c in prim_ids:
                continue
            dstr = str(c.get("date") or "")
            yr = int(dstr.split(".", 1)[0]) if dstr[:4].isdigit() else None
            if report_year and yr is not None and yr < report_year - 2:
                continue
            recent_cc.append({
                "state_id": sid,
                "state": st_zh,
                "culture_id": cid_c,
                "culture_zh": culture_id_to_name(cid_c),
                "culture_key": culture_id_to_key(cid_c),
                "date": dstr,
                "acceptance_delta": c.get("acceptance_delta") or 0,
            })
    recent_cc.sort(key=lambda x: x.get("date") or "", reverse=True)
    return mass_migrations, summary, recent_cc[:20]


def _character_index(data, ids, ctx=None):
    """批量读取角色 (带可选 SaveContext 缓存)。
    ctx 传入时按 id 集合记忆化结果, 重复扫描 (如陆战/海战将领) 只解析一次。"""
    if ctx is not None:
        idset = tuple(sorted({int(x) for x in ids if x is not None}))
        if idset in ctx.char_cache:
            return ctx.char_cache[idset]
        out = _character_index_scan(data, ids)
        ctx.char_cache[idset] = out
        return out
    return _character_index_scan(data, ids)


def _character_index_scan(data, ids):
    """批量读取角色: 单次扫描 character_manager.database, 返回 {id: 信息}。
    只扫 database 子对象, 不扫同 manager 里的 deaths / previous_deaths;
    无姓名字段的对象(死亡记录/占位符)跳过, 已读到的角色不被后续重复条目覆盖。"""
    ids = {int(x) for x in ids if x is not None}
    ids.discard(4294967295)
    if not ids:
        return {}
    cm = data.find(b'"character_manager"')
    if cm < 0:
        return {}
    ob = data.find(b'{', cm)
    end = _object_end(data, ob)
    db = data.find(b'"database"', cm)
    if db < 0 or db > end:
        return {}
    dob = data.find(b'{', db)
    db_end = _object_end(data, dob)
    pat = re.compile(rb'"(\d+)":\{')
    loc = _load_loc_all()
    out = {}
    j = dob

    while True:
        m = pat.search(data, j, db_end - 1)
        if not m:
            break
        cid = int(m.group(1))
        ob2 = m.start() + len(m.group(0)) - 1
        if cid not in ids:
            j = _object_end(data, ob2)
            continue
        raw, nxt = extract_json_object(data, ob2)
        if not raw:
            break
        try:
            obj = json.loads(raw)
        except Exception:
            j = nxt
            continue
        if not isinstance(obj, dict):
            j = nxt
            continue
        # 死亡记录/占位对象没有姓名字段, 跳过
        if not (obj.get("first_name") or obj.get("last_name")
                or obj.get("character_roles")):
            j = nxt
            continue
        if cid in out:
            j = nxt
            continue
        nm = _localize_character_name(str(obj.get("first_name") or ""),
                                      str(obj.get("last_name") or ""), loc,
                                      culture_id_to_key(obj.get("culture")))
        hr = obj.get("home_region")
        ideo = obj.get("ideology")
        out[cid] = {
            "name": nm or None,
            "culture": (culture_id_to_name(obj.get("culture"))
                        if obj.get("culture") is not None else None),
            "culture_key": (culture_id_to_key(obj.get("culture"))
                            if obj.get("culture") is not None else None),
            "home_region": (_clean_loc_name(loc.get(hr, hr), loc) if hr else None),
            "ideology": (_clean_loc_name(loc.get(ideo, ideo), loc) if ideo else None),
            "roles": obj.get("character_roles") or [],
        }
        if len(out) == len(ids):
            break
        j = nxt
    return out


def _country_zh_map(data):
    """国家 id → 中文名 + 列强国 id 集合 (供战役解析复用)。"""
    index, gp_ids, _dp = _build_indexes(data)
    return build_country_id_names(data, index), gp_ids


def parse_battles(data, player_id=None, wars=None, zh=None, gp_ids=None, ctx=None):
    """解析 battle_manager.database 的战役对象。

    战役含: 战争/前线/发生地(州域本地化名)/起止日期/胜负/攻守双方(国家、将领、
    编成、营数、兵力、CE、士气)/占领州。存档无逐营→POP 映射, 营仅为数量字段。
    兵力字段为满编比例(0~1), 此处换算为实际人数: 比例×营数×1000。
    过滤: 只保留玩家参战战役 (杂志只写与玩家有关的战事, 列强互殴不入杂志)。
    返回按日期倒序 ≤12 场。
    """
    bm = data.find(b'"battle_manager"')
    if bm < 0:
        return []
    ob = data.find(b'{', bm)
    end = _object_end(data, ob)
    db = data.find(b'"database"', bm)
    if db < 0 or db > end:
        return []
    dob = data.find(b'{', db)
    if zh is None or gp_ids is None:
        zh, gp_ids = _country_zh_map(data)
    war_by_id = {str(w.get("id")): w for w in (wars or [])}
    loc = _load_loc_all()
    pat = re.compile(rb'"(\d+)":\{')
    battles = []
    commander_ids = []
    pending = []
    j = dob
    while True:
        m = pat.search(data, j, end - 1)
        if not m:
            break
        bid = m.group(1).decode()
        ob2 = m.start() + len(m.group(0)) - 1
        raw, nxt = extract_json_object(data, ob2)
        if not raw:
            break
        try:
            obj = json.loads(raw)
        except Exception:
            j = nxt
            continue
        if not isinstance(obj, dict) or "type" not in obj:
            j = nxt
            continue
        bd = obj.get("battle_data") or {}
        atk = bd.get("attacker") or {}
        dfd = bd.get("defender") or {}
        pids = [x for x in (atk.get("country"), dfd.get("country"),
                            obj.get("capturing_country"),
                            obj.get("lost_provinces_country"))
                if x is not None]
        player_involved = player_id is not None and player_id in pids
        has_gp = bool(gp_ids) and any(c in gp_ids for c in pids)
        occ = []
        for o in obj.get("occupation_data") or []:
            if isinstance(o, dict) and o.get("state") is not None:
                occ.append({
                    "state": o["state"],
                    "name": (ctx.state_zh(o["state"]) if ctx
                             else _state_zh(data, o["state"])),
                    "fraction": round(float(o.get("fraction") or 0), 3),
                })
        nv = obj.get("name") or {}
        var = {}
        for v in (nv.get("variables") or []):
            if isinstance(v, dict):
                var[v.get("key")] = v.get("value")
        place_key = var.get("STATE_REGION_NAME")
        place = loc.get(place_key) if place_key else None
        if not place:
            ck = var.get("CITY_NAME")
            if ck:
                place = _clean_loc_name(loc.get(ck, ck), loc)
        if not place and occ:
            place = occ[0].get("name")
        war = war_by_id.get(str(obj.get("war")))
        for d in (atk, dfd):
            if d.get("commander") is not None:
                commander_ids.append(d.get("commander"))
        pending.append((bid, obj, atk, dfd, occ, place, place_key, war,
                        player_involved, has_gp, pids))
        j = nxt

    chars = _character_index(data, commander_ids, ctx=ctx)

    def _side(d, prefix):
        if not d:
            return None
        ch = chars.get(d.get("commander"))
        cid = d.get("country")
        b_start = obj.get(prefix + "_start_battalions")
        b_end = obj.get(prefix + "_ending_battalions")
        init_size = (d.get("initial_battle_size") or {}).get("script_value_data_result")

        def _men(fraction, battalions):
            """存档兵力为满编比例(0~1): 实际人数 = 比例 × 参战营数 × 1000。"""
            if not isinstance(fraction, (int, float)) or not isinstance(battalions, (int, float)):
                return None
            if battalions <= 0:
                return None
            return int(round(fraction * battalions * 1000))

        return {
            "country_id": cid,
            "country": zh.get(cid) if cid is not None else None,
            "commander": (ch or {}).get("name"),
            "commander_home": (ch or {}).get("home_region"),
            "formation": d.get("formation"),
            "condition": d.get("battle_condition"),
            "order_type": d.get("order_type"),
            "initial_size": init_size,
            "battalions_start": b_start,
            "battalions_end": b_end,
            "manpower_start": _men(obj.get(prefix + "_starting_manpower"),
                                   b_start if isinstance(b_start, (int, float)) else init_size),
            "manpower_end": _men(obj.get(prefix + "_ending_manpower"),
                                 b_end if isinstance(b_end, (int, float)) else b_start),
            "ce_start": obj.get(prefix + "_start_ce"),
            "ce_end": obj.get(prefix + "_end_ce"),
            "morale_start": obj.get(prefix + "_starting_morale"),
            "morale_end": obj.get(prefix + "_ending_morale"),
        }

    for bid, obj, atk, dfd, occ, place, place_key, war, pi, hgp, _pids in pending:
        entry = {
            "id": bid,
            "type": obj.get("type"),
            "war": obj.get("war"),
            "front": obj.get("front"),
            "place": place,
            "place_key": place_key,
            "start_date": obj.get("start_date"),
            "end_date": obj.get("end_date"),
            "status": obj.get("status"),
            "attacker": _side(atk, "attacker"),
            "defender": _side(dfd, "defender"),
            "occupation": occ,
            "captured_provinces": obj.get("num_captured_provinces"),
            "player_involved": bool(pi),
            "has_gp": bool(hgp),
        }
        if war:
            entry["war_participants"] = [p.get("name")
                                         for p in (war.get("participants") or [])]
            entry["war_start"] = war.get("start_date")
        battles.append(entry)

    # 杂志只写玩家参战的战事; 玩家未参战的列强战役一律不进杂志
    if player_id is not None:
        battles = [b for b in battles if b.get("player_involved")]
    battles.sort(key=lambda b: str(b.get("start_date") or ""), reverse=True)
    return battles[:12]


def parse_naval_battles(data, player_id=None, wars=None, zh=None, gp_ids=None, ctx=None):
    """解析 naval_battle_manager.database 的海战对象。

    海战与陆战结构不同: attacker/defender 位于对象顶层(而非 battle_data),
    起止日期在 battle_record 内; 这里映射成与 parse_battles 相同的 entry 结构,
    并额外标记 naval=True 供下游区分。"""
    nb = data.find(b'"naval_battle_manager"')
    if nb < 0:
        return []
    ob = data.find(b'{', nb)
    end = _object_end(data, ob)
    db = data.find(b'"database"', nb)
    if db < 0 or db > end:
        return []
    dob = data.find(b'{', db)
    if zh is None or gp_ids is None:
        zh, gp_ids = _country_zh_map(data)
    war_by_id = {str(w.get("id")): w for w in (wars or [])}
    loc = _load_loc_all()
    pat = re.compile(rb'"(\d+)":\{')
    battles = []
    commander_ids = []
    pending = []
    j = dob
    while True:
        m = pat.search(data, j, end - 1)
        if not m:
            break
        bid = m.group(1).decode()
        ob2 = m.start() + len(m.group(0)) - 1
        raw, nxt = extract_json_object(data, ob2)
        if not raw:
            break
        try:
            obj = json.loads(raw)
        except Exception:
            j = nxt
            continue
        if not isinstance(obj, dict) or "type" not in obj:
            j = nxt
            continue
        atk = obj.get("attacker") or {}
        dfd = obj.get("defender") or {}
        pids = [x for x in (atk.get("country"), dfd.get("country"))
                if x is not None]
        player_involved = player_id is not None and player_id in pids
        has_gp = bool(gp_ids) and any(c in gp_ids for c in pids)
        nv = obj.get("name") or {}
        var = {}
        for v in (nv.get("variables") or []):
            if isinstance(v, dict):
                var[v.get("key")] = v.get("value")
        place_key = var.get("STATE_REGION_NAME")
        place = loc.get(place_key) if place_key else None
        if not place:
            ck = var.get("CITY_NAME")
            if ck:
                place = _clean_loc_name(loc.get(ck, ck), loc)
        war = war_by_id.get(str(obj.get("war")))
        for d in (atk, dfd):
            if d.get("commander") is not None:
                commander_ids.append(d.get("commander"))
        rec = obj.get("battle_record") or {}
        pending.append((bid, obj, atk, dfd, place, place_key, war, rec,
                        player_involved, has_gp, pids))
        j = nxt

    chars = _character_index(data, commander_ids, ctx=ctx)

    def _ship_count(rec_side, key):
        # 主力舰(priority)与屏卫舰(screening)合计
        total = 0
        for k in (key, key.replace("priority", "screening")):
            v = (rec_side or {}).get(k) or {}
            if isinstance(v, dict):
                n = v.get("ships")
                if isinstance(n, (int, float)):
                    total += n
        return total if total else None

    def _side(d, rec_side, condition):
        if not d:
            return None
        ch = chars.get(d.get("commander"))
        cid = d.get("country")
        init_size = (d.get("initial_battle_size") or {}).get("script_value_data_result")
        return {
            "country_id": cid,
            "country": zh.get(cid) if cid is not None else None,
            "commander": (ch or {}).get("name"),
            "commander_home": (ch or {}).get("home_region"),
            "formation": d.get("formation"),
            "condition": condition,
            "order_type": None,
            "initial_size": init_size,
            "battalions_start": None,
            "battalions_end": None,
            "manpower_start": None,
            "manpower_end": None,
            "ce_start": None,
            "ce_end": None,
            "morale_start": None,
            "morale_end": None,
            "ships_start": _ship_count(rec_side, "start_priority_stats"),
            "ships_end": _ship_count(rec_side, "end_priority_stats"),
        }

    for bid, obj, atk, dfd, place, place_key, war, rec, pi, hgp, _pids in pending:
        ra = (rec.get("attacker") or {}) if isinstance(rec, dict) else {}
        rd = (rec.get("defender") or {}) if isinstance(rec, dict) else {}
        entry = {
            "id": bid,
            "type": obj.get("type"),
            "war": obj.get("war"),
            "front": obj.get("front"),
            "place": place,
            "place_key": place_key,
            "start_date": rec.get("start_date") if isinstance(rec, dict) else None,
            "end_date": rec.get("end_date") if isinstance(rec, dict) else None,
            "status": obj.get("status"),
            "attacker": _side(atk, ra, obj.get("battle_condition")),
            "defender": _side(dfd, rd, obj.get("battle_condition")),
            "occupation": [],
            "captured_provinces": obj.get("num_captured_provinces"),
            "player_involved": bool(pi),
            "has_gp": bool(hgp),
            "naval": True,
        }
        if war:
            entry["war_participants"] = [p.get("name")
                                         for p in (war.get("participants") or [])]
            entry["war_start"] = war.get("start_date")
        battles.append(entry)

    # 与陆战一致: 只保留玩家参战的海战
    if player_id is not None:
        battles = [b for b in battles if b.get("player_involved")]
    battles.sort(key=lambda b: str(b.get("start_date") or ""), reverse=True)
    return battles[:12]


def _mix_land_naval_battles(land, naval, year):
    """合并陆战/海战: 两池各以 50% 概率被抽取(按年份固定随机种子),
    各自保持日期倒序, 最终整体仍按开始日期倒序, 上限 12 场。"""
    rnd = random.Random(year or 0)
    land = list(land or [])
    naval = list(naval or [])
    out = []
    li = ni = 0
    while li < len(land) and ni < len(naval) and len(out) < 12:
        if rnd.random() < 0.5:
            out.append(land[li])
            li += 1
        else:
            out.append(naval[ni])
            ni += 1
    while li < len(land) and len(out) < 12:
        out.append(land[li])
        li += 1
    while ni < len(naval) and len(out) < 12:
        out.append(naval[ni])
        ni += 1
    out.sort(key=lambda b: str(b.get("start_date") or ""), reverse=True)
    return out


# ===========================================================================
# 战争目的 / 军团 / 营 / 舰船 解析 (供杂志战争上下文)
# ===========================================================================

def _unification_demand_zh(typ, target_zh=None, st=None, form_zh=None):
    """统一类战争目标的「要求」后措辞 (parse 与存量修复脚本共用)。

    unification (1.15 目标精确到州): 「统一某州」;
    unification_leadership: 「某国放弃统一<国家形成>的野心」,
    形成名取不到时回退「放弃统一领导权之争」。
    """
    if typ == "unification":
        return f"统一{st}" if st else (f"统一{target_zh}" if target_zh else "统一")
    if target_zh and form_zh:
        return f"{target_zh}放弃统一{form_zh}的野心"
    if target_zh:
        return f"{target_zh}放弃统一领导权之争"
    return "放弃统一领导权之争"


def _war_goal_demand_zh(typ, target_zh=None, other_zh=None, holder_zh=None,
                        state_zh=None, region_zh=None, cd_zh=None,
                        form_zh=None, target_adj=None, type_zh=None,
                        article_zh=None, article_nl=None):
    """42 类战争目标的「要求」后措辞 (parse_war_goals 与存量修复脚本共用)。

    措辞以游戏 war_goal_<type> 模板为准: GetAdjective 取国家形容词,
    GetTargetState 取州名, GetCountryCreation 取被释放/被解放的国家;
    存档未提供对应字段时回退国名或「该国」。region_zh 是战略大区
    (如 西欧), 只有征服/归还/统一三类在州名缺失时才用它兜底。
    """
    t = target_zh or "该国"
    ta = target_adj or t
    st = state_zh or region_zh
    if typ == "annex_country":
        return f"吞并{t}"
    if typ == "ban_slavery":
        return f"废除{t}的奴隶制"
    if typ == "break_enforced_treaties":
        return f"废除{ta}的强制条约"
    if typ == "colonization_rights":
        return f"索取{t}的殖民权"
    if typ == "conquer_state":
        if state_zh and target_zh:
            return f"征服{target_zh}的{state_zh}"
        return f"征服{st}" if st else "征服该地区"
    if typ == "contain_threat":
        return f"削减{t}的多余领土"
    if typ == "demand_no_strait_closure":
        return f"使{ta}的海峡保持开放"
    if typ == "demand_no_tolls":
        return f"使{ta}废除通行费"
    if typ == "demand_strait_access":
        return f"取得{t}控制的海峡通行权" if target_zh else "取得海峡通行权"
    if typ == "demand_toll_exemption":
        return f"取得{t}的通行费豁免" if target_zh else "取得通行费豁免"
    if typ == "enforce_treaty_article":
        if article_nl:
            return article_nl
        return f"在{t}强制执行{article_zh or '条约'}"
    if typ == "force_nationalization":
        if holder_zh and target_zh:
            return f"国有化{holder_zh}在{target_zh}的所有建筑"
        return f"国有化{holder_zh or t}的所有建筑"
    if typ == "force_recognition":
        if holder_zh and target_zh:
            return f"使{target_zh}认可{holder_zh}"
        return f"取得{t}的认可"
    if typ == "foreign_investment_rights":
        return f"取得对{t}的外国投资权"
    if typ == "humiliation":
        return f"羞辱{t}"
    if typ == "increase_autonomy":
        return f"自{target_zh}取得更多自治权" if target_zh else "提高自治权"
    if typ == "independence":
        return f"自{other_zh}独立" if other_zh else "独立"
    if typ == "join_power_bloc":
        if holder_zh and target_zh:
            return f"使{target_zh}加入{holder_zh}的国家集团"
        return f"使{t}加入国家集团"
    if typ == "leave_power_bloc":
        return f"使{t}退出国家集团" if target_zh else "退出国家集团"
    if typ == "liberate_subject":
        if other_zh and target_zh and other_zh != target_zh:
            return f"从{other_zh}解放附属国{target_zh}"
        return f"解放附属国{target_zh or '该国'}"
    if typ == "liberate_country":
        if cd_zh and target_zh:
            return f"从{target_zh}解放{cd_zh}"
        if cd_zh:
            return f"解放{cd_zh}"
        if target_zh:
            return f"从{target_zh}解放其故土"
        return "解放该国"
    if typ == "make_chartered_company":
        return f"将{t}变为特许公司"
    if typ == "make_crown_land":
        return f"将{t}变为王冠领地"
    if typ == "make_dominion":
        return f"使{t}成为自治领"
    if typ == "make_personal_union":
        return f"与{t}建立共主邦联"
    if typ == "make_protectorate":
        return f"将{t}建立为受保护国"
    if typ == "make_tributary":
        return f"使{t}成为朝贡国"
    if typ == "open_market":
        return f"开放{ta}的市场"
    if typ == "reduce_autonomy":
        return f"削减{t}的自治权"
    if typ == "regime_change":
        return f"{t}发生政权更迭"
    if typ == "release_as_subject":
        if cd_zh and target_zh:
            return f"{target_zh}释放{cd_zh}为附属国"
        if cd_zh:
            return f"释放{cd_zh}为附属国"
        return f"释放{t}为附属国"
    if typ == "restore_union":
        return f"恢复与{t}的共主邦联"
    if typ == "return_state":
        if state_zh and target_zh:
            return f"归还{target_zh}的{state_zh}"
        return f"归还{st}" if st else "归还地区"
    if typ == "revoke_all_claims":
        return f"放弃对{ta}的所有宣称"
    if typ == "revoke_claim":
        return f"放弃对{state_zh or t}的宣称"
    if typ == "revolution":
        return f"镇压{ta}的革命"
    if typ == "secession":
        return f"粉碎{ta}的分离运动"
    if typ == "take_treaty_port":
        return f"夺取{state_zh or t}的条约港"
    if typ == "transfer_subject":
        if other_zh and target_zh:
            return f"{other_zh}转让属国{target_zh}"
        return f"转让属国{target_zh or '该国'}"
    if typ in ("unification", "unification_leadership"):
        return _unification_demand_zh(typ, target_zh, st, form_zh)
    if typ == "war_reparations":
        return f"向{t}索取战争赔款"
    return f"{type_zh}{t}" if type_zh else f"对{t}提出要求"


def parse_war_goals(data, wars=None, player_id=None, zh=None, gp_ids=None,
                    dp_index=None, tag_names=None, index=None):
    """解析 war_goal_manager.database 的战争目的。
    返回 [{war, diplomatic_play, holder, holder_zh, target, target_zh,
           other, other_zh, state, state_zh, region, region_zh, type,
           type_zh, demand_type, demand_type_zh, status, nl, article_zh,
           country_definition, liberated_zh}]。
    nl 为完整自然语言句 (如「巴西要求大不列颠转让属国大南」)。
    liberate_country 的 target.country 是「被要求放手的国家」, 真正被解放的
    国家记在 target.country_definition (国家 TAG), 经 tag_names 解析为中文名,
    nl 形如「大不列颠要求从美利坚合众国解放霍迪诺肖尼」。"""
    if zh is None or gp_ids is None:
        zh, gp_ids = _country_zh_map(data)
    if index is None or dp_index is None:
        _i, _g, _dp = _build_indexes(data)
        index = index if index is not None else _i
        dp_index = dp_index if dp_index is not None else _dp
    if tag_names is None:
        tag_names = load_current_country_names(data, index)
    dp_to_war = {}
    for dpid, dp in dp_index.items():
        w = dp.get("war") if isinstance(dp, dict) else None
        if w is not None:
            dp_to_war[str(dpid)] = w
    loc = _load_loc_all()
    i = data.find(b'"war_goal_manager"')
    if i < 0:
        return []
    db = data.find(b'"database"', i)
    ob = data.find(b'{', db)
    raw, _end = extract_json_object(data, ob)
    if not raw:
        return []
    try:
        wg = json.loads(raw)
    except Exception:
        return []
    out = []
    for _wid, v in wg.items():
        if not isinstance(v, dict) or v.get("status") not in ("active", "executed"):
            continue
        typ = v.get("type")
        if not typ:
            continue
        target = v.get("target") or {}
        tcid = target.get("country")
        other_id = target.get("other")
        state_id = target.get("state")
        region = target.get("region")
        dp = v.get("diplomatic_play")
        war_id = dp_to_war.get(str(dp)) if dp is not None else None
        state_zh = _state_zh(data, state_id) if state_id is not None else None
        region_zh = loc.get(region) if region else None
        target_zh = zh.get(tcid) if tcid is not None else None
        other_zh = zh.get(other_id) if other_id is not None else None
        holder_zh = zh.get(v.get("holder")) if v.get("holder") is not None else None
        # liberate_country: target.country 是被要求放手的国家, 被解放的国家
        # 由 target.country_definition (TAG) 指定, 用 tag_names 解析中文名。
        cd = target.get("country_definition")
        cd_zh = tag_names.get(cd) if cd else None
        type_zh = loc.get(f"war_goal_{typ}_type_name") or str(typ)
        if "$" in type_zh:
            type_zh = _resolve_loc_template(type_zh, loc)
        demand = v.get("demand_type") or ""
        demand_zh = ("主战目的" if demand == "primary_demand"
                     else "次生目的" if demand == "secondary_demand" else demand)
        article_zh = None
        article_meta = None
        article_detail = None
        opts = target.get("options") or {}
        art = opts.get("article")
        if art:
            article_zh = _article_zh(art)
            art_inputs = opts.get("inputs") or []
            if art_inputs:
                article_detail, article_meta = _article_detail(
                    {"article": art, "inputs": art_inputs},
                    data=data, country_names=tag_names, country_id_names=zh)
        article_nl = None
        if art and article_meta:
            article_nl = _article_natural(
                art, target_zh or "该国", holder_zh or "本国", article_meta)
        # 国家形容词 (模板里的 GetAdjective): 动态国名优先, 其次 {TAG}_ADJ
        t_entry = index.get(tcid) or {}
        target_adj = _country_adjective_zh(
            t_entry.get("definition"), loc, t_entry.get("dyn_name"))
        # 统一领导权: 目标国家 + 国家形成 (formation 键同 TAG, 如 ITA→意大利)
        form = (target.get("country_formation")
                or v.get("country_formation")
                or target.get("formation") or v.get("formation"))
        form_zh = tag_names.get(form) if isinstance(form, str) else None
        demand_nl = _war_goal_demand_zh(
            typ, target_zh=target_zh, other_zh=other_zh, holder_zh=holder_zh,
            state_zh=state_zh, region_zh=region_zh, cd_zh=cd_zh,
            form_zh=form_zh, target_adj=target_adj, type_zh=type_zh,
            article_zh=article_zh, article_nl=article_nl)
        nl = f"{holder_zh}要求{demand_nl}" if holder_zh else demand_nl
        out.append({
            "war": war_id, "diplomatic_play": dp, "holder": v.get("holder"),
            "holder_zh": holder_zh, "target": tcid, "target_zh": target_zh,
            "other": other_id, "other_zh": other_zh,
            "state": state_id, "state_zh": state_zh, "region": region,
            "region_zh": region_zh, "type": typ, "type_zh": type_zh,
            "demand_type": demand, "demand_type_zh": demand_zh,
            "country_definition": cd, "liberated_zh": cd_zh,
            "status": v.get("status"), "nl": nl, "article_zh": article_zh,
            "article": art, "article_detail": article_detail,
            "article_meta": article_meta,
        })
    return out


def parse_formations(data, country_ids=None):
    """解析 military_formation_manager 的军团/舰队对象。
    返回 [{id, type(army/fleet), country, name(自定义或本地化名, 可空),
           ordinal_number, units_name_type, home_hq, supply_hub, origin,
           current_location, flags, creation_date}]。"""
    want = {int(x) for x in country_ids} if country_ids else None
    i = data.find(b'"military_formation_manager"')
    if i < 0:
        return []
    db = data.find(b'"database"', i)
    ob = data.find(b'{', db)
    raw, _end = extract_json_object(data, ob)
    if not raw:
        return []
    try:
        fm = json.loads(raw)
    except Exception:
        return []
    loc = _load_loc_all()
    out = []
    for fid, v in fm.items():
        if not isinstance(v, dict) or v.get("type") not in ("army", "fleet"):
            continue
        cid = v.get("country")
        if want is not None and cid not in want:
            continue
        name = v.get("name") or ""
        if not name and v.get("localizable_name"):
            ln = v["localizable_name"]
            if isinstance(ln, dict):
                ln = ln.get("name")
            if ln:
                name = loc.get(ln, "") or ""
        out.append({
            "id": str(fid),
            "type": v.get("type"),
            "country": cid,
            "name": name,
            "ordinal_number": v.get("ordinal_number"),
            "units_name_type": v.get("units_name_type"),
            "home_hq": v.get("home_hq"),
            "supply_hub": v.get("supply_hub"),
            "origin": v.get("origin"),
            "current_location": v.get("current_location"),
            "flags": v.get("flags") or [],
            "active_mobilization_options": v.get("active_mobilization_options") or [],
            "creation_date": v.get("creation_date"),
        })
    return out


_BUILDING_STATE_CACHE = {}


def _building_state_map(data):
    """building id → state id (按熔化 bytes id 缓存, 单次扫描)。"""
    key = id(data)
    m = _BUILDING_STATE_CACHE.get(key)
    if m is not None:
        return m
    out = {}
    i = data.find(b'"building_manager"')
    if i >= 0:
        db = data.find(b'"database"', i)
        ob = data.find(b'{', db)
        raw, _end = extract_json_object(data, ob)
        if raw:
            try:
                bm = json.loads(raw)
                for bid, v in bm.items():
                    if isinstance(v, dict) and v.get("state") is not None:
                        out[str(bid)] = v["state"]
            except Exception:
                pass
    _BUILDING_STATE_CACHE[key] = out
    return out


def parse_combat_units(data, country_id, formations=None):
    """解析 new_combat_unit_manager 中某国的营。
    营名按游戏命名规则重建: 第{name_number}{文化名}{兵种名}营。
    返回 [{id, name, name_number, type, type_zh, culture, culture_zh,
           formation, formation_name, building, building_state, manpower,
           veterancy, mobilization}]。"""
    i = data.find(b'"new_combat_unit_manager"')
    if i < 0:
        return []
    db = data.find(b'"database"', i)
    ob = data.find(b'{', db)
    raw, _end = extract_json_object(data, ob)
    if not raw:
        return []
    try:
        units = json.loads(raw)
    except Exception:
        return []
    loc = _load_loc_all()
    bmap = _building_state_map(data)
    fm_by_id = {f.get("id"): f for f in (formations or [])}
    out = []
    for uid, v in units.items():
        if not isinstance(v, dict) or v.get("country") != country_id:
            continue
        t = v.get("type")
        cult = v.get("culture")
        cult_zh = culture_id_to_name(cult) if cult is not None else None
        type_zh = loc.get(t, t) if t else None
        fid = v.get("formation")
        formation_name = ""
        if fid is not None:
            formation_name = (fm_by_id.get(str(fid)) or {}).get("name") or ""
        out.append({
            "id": str(uid),
            "name": f"第{v.get('name_number')}{cult_zh or ''}{type_zh or ''}营",
            "name_number": v.get("name_number"),
            "type": t,
            "type_zh": type_zh,
            "culture": cult,
            "culture_zh": cult_zh,
            "formation": fid,
            "formation_name": formation_name,
            "building": v.get("building"),
            "building_state": bmap.get(str(v.get("building"))) if v.get("building") is not None else None,
            "manpower": v.get("current_manpower"),
            "veterancy": v.get("current_veterancy_level"),
            "mobilization": bool(v.get("mobilization")),
        })
    return out


_SHIP_DEFS_CACHE = None


def _ship_name_definitions():
    """解析游戏 common/ship_name_definitions: {def_key: {"prefixes", "name_lists"}}。
    name_lists 为按定义内出现顺序的若干名字数组 (属性顺序与存档 dynamic_name 对齐)。"""
    global _SHIP_DEFS_CACHE
    if _SHIP_DEFS_CACHE is not None:
        return _SHIP_DEFS_CACHE
    base = (os.path.join(GAME_DIR, "game", "common", "ship_name_definitions")
            if GAME_DIR else "")
    dirs = [base] if os.path.isdir(base) else []
    defs = {}
    pat = re.compile(rb'ship_names_([a-zA-Z0-9_]+)\s*=\s*\{')
    for d in dirs:
        try:
            files = sorted(os.listdir(d))
        except Exception:
            continue
        for fn in files:
            if not fn.endswith(".txt"):
                continue
            try:
                b = open(os.path.join(d, fn), "rb").read()
            except Exception:
                continue
            for m in pat.finditer(b):
                key = m.group(1).decode()
                start = m.end() - 1  # 定义块的开括号 (正则已含 = {)
                depth = 0
                k = start
                while k < len(b):
                    c = b[k:k + 1]
                    if c == b'{':
                        depth += 1
                    elif c == b'}':
                        depth -= 1
                        if depth == 0:
                            break
                    k += 1
                block = b[start:k + 1]
                block = re.sub(rb'#[^\r\n]*', b'', block)
                prefixes = [x.decode()
                            for x in re.findall(rb'custom_text\s*=\s*"([^"]+)"', block)]
                name_lists = []
                for nlm in re.finditer(rb'name_list\s*=\s*\{([^}]*)\}', block):
                    names = [x.decode()
                             for x in re.findall(rb'\bsn_[A-Za-z0-9_]+', nlm.group(1))]
                    if names:
                        name_lists.append(names)
                defs[key] = {"prefixes": prefixes, "name_lists": name_lists}
    _SHIP_DEFS_CACHE = defs
    return defs


def _resolve_ship_name(ship, loc, defs):
    """舰船 name 字段 → 中文舰名 (prefix + 舰名), 无法解析返回 None。"""
    nm = ship.get("name")
    if isinstance(nm, str) and nm.strip():
        return nm.strip()
    if not isinstance(nm, dict):
        return None
    cust = nm.get("custom_name")
    if isinstance(cust, str) and cust.strip():
        return cust.strip()
    if isinstance(cust, dict) and cust.get("custom_name"):
        return str(cust["custom_name"]).strip()
    ln = nm.get("localizable_name")
    if isinstance(ln, dict) and ln.get("name"):
        return loc.get(ln["name"], ln["name"])
    dyn = nm.get("dynamic_name")
    if not isinstance(dyn, dict):
        return None
    defkey = dyn.get("definition") or ""
    if not defkey.startswith("ship_names_"):
        return None
    d = defs.get(defkey[len("ship_names_"):])
    if not d:
        return None
    prefix = ""
    name_key = None
    nl_seen = 0
    prefix_done = False
    for pr in (dyn.get("properties") or []):
        if not isinstance(pr, dict):
            continue
        if "text" in pr:
            tv = (pr.get("text") or {}).get("value")
            if tv and not prefix_done:
                prefix = loc.get(tv, "")
                prefix_done = True
        elif "name_list" in pr:
            idx = (pr.get("name_list") or {}).get("name", 0)
            lists = d.get("name_lists") or []
            if not lists:
                return None
            lst = lists[nl_seen] if nl_seen < len(lists) else lists[-1]
            nl_seen += 1
            if isinstance(idx, int) and 0 <= idx < len(lst):
                name_key = lst[idx]
    if not name_key:
        return None
    return prefix + loc.get(name_key, name_key)


_SHIP_NAMES_CACHE = {"key": None, "map": {}}


def _ship_display_name(data, sid):
    """ship_manager.database → 按舰船 id 取中文舰名 (按熔化 bytes 缓存)。"""
    if not data or sid is None:
        return None
    key = (id(data), len(data))
    if _SHIP_NAMES_CACHE.get("key") != key:
        mp = {}
        i = data.find(b'"ship_manager"')
        if i >= 0:
            db = data.find(b'"database"', i)
            ob = data.find(b'{', db)
            raw, _end = extract_json_object(data, ob)
            if raw:
                try:
                    ships = json.loads(raw)
                    if isinstance(ships, dict) and "database" in ships:
                        ships = ships["database"]
                    if isinstance(ships, dict):
                        defs = _ship_name_definitions()
                        loc = _load_loc_all()
                        for k, s in ships.items():
                            if isinstance(s, dict):
                                nm = _resolve_ship_name(s, loc, defs)
                                if nm:
                                    mp[str(k)] = nm
                except Exception:
                    pass
        _SHIP_NAMES_CACHE["key"] = key
        _SHIP_NAMES_CACHE["map"] = mp
    return _SHIP_NAMES_CACHE["map"].get(str(sid))


def parse_ships(data, country_ids=None, formations=None):
    """解析 ship_manager 的舰船: 舰队→国家、模板版本→舰种、舰名本地化。
    返回 [{id, fleet, country, name(中文), type, type_zh, hit_points,
           veterancy, flags}]。"""
    want = {int(x) for x in country_ids} if country_ids else None
    if formations is None:
        formations = parse_formations(data)
    fleet_country = {str(f.get("id")): f.get("country")
                     for f in formations if f.get("type") == "fleet"}
    i = data.find(b'"ship_manager"')
    if i < 0:
        return []
    db = data.find(b'"database"', i)
    ob = data.find(b'{', db)
    raw, _end = extract_json_object(data, ob)
    if not raw:
        return []
    try:
        ships = json.loads(raw)
        if isinstance(ships, dict) and "database" in ships:
            ships = ships["database"]
    except Exception:
        return []
    ver_type = {}
    ti = data.find(b'"ship_templates_manager"')
    if ti >= 0:
        tdb = data.find(b'"database"', ti)
        tob = data.find(b'{', tdb)
        traw, _ = extract_json_object(data, tob)
        if traw:
            try:
                tmpl = json.loads(traw)
                for v in tmpl.values():
                    if isinstance(v, dict):
                        for ver in (v.get("versions") or []):
                            ver_type[str(ver)] = v.get("type")
            except Exception:
                pass
    defs = _ship_name_definitions()
    loc = _load_loc_all()
    out = []
    for sid, s in ships.items():
        if not isinstance(s, dict):
            continue
        cid = fleet_country.get(str(s.get("fleet")))
        if want is not None and cid not in want:
            continue
        typ = ver_type.get(str(s.get("version")))
        out.append({
            "id": str(sid),
            "fleet": s.get("fleet"),
            "country": cid,
            "name": _resolve_ship_name(s, loc, defs),
            "type": typ,
            "type_zh": loc.get(typ, typ) if typ else None,
            "hit_points": s.get("hit_points"),
            "veterancy": s.get("veterancy_experience"),
            "flags": s.get("flags") or [],
        })
    return out


def build_pop_fingerprint(pops):
    """{pop_id: pop对象} → 紧凑指纹 {id: [type, state, culture, religion, workforce]}。"""
    fp = {}
    for pid, obj in (pops or {}).items():
        t = obj.get("type")
        if t in POP_FP_TYPES:
            fp[pid] = [t, obj.get("location"), obj.get("culture"),
                       obj.get("religion"), obj.get("workforce")]
    return fp


def export_pop_fingerprint(pops, folder, year):
    """把玩家州 POP 指纹写入 <folder>/data/pops_<year>.json。"""
    fp = build_pop_fingerprint(pops)
    rd = os.path.join(folder, "data")
    try:
        os.makedirs(rd, exist_ok=True)
    except Exception:
        pass
    path = os.path.join(rd, f"pops_{year}.json")
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(fp, f, ensure_ascii=False)
    except Exception as e:
        print(f"写入 POP 指纹失败: {e}")
        return None
    return path


def load_pop_fingerprint(folder, year):
    """读取 <folder>/data/pops_<year>.json, 缺失返回 None。"""
    path = os.path.join(folder, "data", f"pops_{year}.json")
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def diff_pop_fingerprints(prev, cur):
    """跨年指纹比对。
    同 id 类型变化 = 升职/降职 (如劳工→技工), 同 id 所在州变化 = 迁移。
    返回 (promotions, migrations) 两个列表, 均含真实职业 POP 信息。"""
    prev = prev or {}
    promotions, migrations = [], []
    for pid, c in (cur or {}).items():
        p = prev.get(pid)
        if (not p or not isinstance(p, list) or len(p) < 5
                or not isinstance(c, list) or len(c) < 5):
            continue
        if p[0] != c[0] and p[0] in POP_FP_TYPES and c[0] in POP_FP_TYPES:
            promotions.append({
                "pop_id": pid,
                "state": c[1],
                "old_state": p[1],
                "old_type": p[0],
                "new_type": c[0],
                "culture": c[2],
                "religion": c[3],
                "workforce": c[4],
            })
        elif p[1] != c[1] and c[0] in POP_FP_TYPES:
            migrations.append({
                "pop_id": pid,
                "old_state": p[1],
                "state": c[1],
                "old_type": p[0],
                "new_type": c[0],
                "culture": c[2],
                "religion": c[3],
                "workforce": c[4],
            })
    return promotions, migrations


def _player_pops_with_id(data, state_ids, social_hierarchy=None):
    """单次扫描 pops.database, 返回玩家州内 {pop_id: pop对象}。
    仅收录含 workforce 字段的真实 POP。供指纹与杂志样本共用, 避免重复整文件扫描。
    1.15 POP 缺 social_class 时按职业与 country 的社会阶层体系补全。"""
    state_set = set(state_ids or [])
    out = {}
    pop_db = data.find(b'"pops"')
    if pop_db < 0:
        return out
    db = data.find(b'"database"', pop_db)
    ob = data.find(b'{', db)
    j = ob
    while True:
        i = data.find(b'":{', j)
        if i < 0:
            break
        ob2 = data.find(b'{', i)
        head = data[ob2:min(ob2 + 600, len(data))]
        m_loc = re.search(rb'"location":(\d+)', head)
        if not m_loc:
            j = data.find(b'}', ob2) + 1
            continue
        sid = int(m_loc.group(1))
        if sid not in state_set:
            j = data.find(b'}', ob2) + 1
            continue
        raw, end = extract_json_object(data, ob2)
        if not raw:
            break
        try:
            obj = json.loads(raw)
        except Exception:
            j = end
            continue
        if isinstance(obj, dict) and obj.get("location") == sid and "workforce" in obj:
            cls = _infer_pop_social_class(obj, social_hierarchy)
            if cls:
                obj["social_class"] = cls
            q = data.rfind(b'"', max(0, i - 120), i)
            pid = data[q + 1:i].decode("utf-8", "replace")
            out[pid] = obj
        j = end
    return out


class SaveContext:
    """进程内共享的存档读取上下文 (阶段1)。

    把 extract_full_snapshot 与 build_magazine_data 都要用到的整文件扫描
    记忆化, 解析一次、多处复用:
      - 国家索引/列强/dp 只建一次 (旧流程两个函数各建一次);
      - 玩家州 POP 只扫描解析一次, 供占比统计/按州索引/政治运动/杂志样本共用;
      - states.database 只解析一次, 供州对象/州域名/首都名等反复查询。
    调用方 (watch/continue) 创建一次后传给两个生成函数, 即可消除跨函数重复遍历。
    """

    def __init__(self, data):
        self.data = data
        self._index = None
        self._pops = {}            # state_ids_tuple -> {pid: obj}
        self._state_obj_cache = {} # sid -> obj (按州惰性缓存)
        self._state_zh_cache = {}
        # 上一年快照的 state_id_map: 运行时州 id 重排后, 仍能按旧 id 回查
        # 州域与所有者, 避免把已释放的 id 写成「州480」。
        self.prev_state_map = {}
        self._buildings = {}       # state_ids_tuple -> (by_state, btype_map, objs)
        self.char_cache = {}       # ids_tuple -> {cid: info}
        self._formations = None
        self.social_hierarchy = None
        self._pollution_map = None
        self._inst_levels = {}
        self._techs = {}
        self._cc_cache = {}
        self._culture_map_ready = False

    def set_social_hierarchy(self, tag):
        """按玩家 TAG 设定 POP 阶层推断体系; 变化时丢弃已解析 POP 缓存。"""
        hierarchy = _country_social_hierarchy(tag)
        if hierarchy != self.social_hierarchy:
            self.social_hierarchy = hierarchy
            self._pops.clear()

    def index(self):
        """(国家index, 列强gp_ids, diplomatic_plays dp_index) 只建一次。"""
        if self._index is None:
            self._index = _build_indexes(self.data)
        return self._index

    def laws_index(self):
        """laws.database 共享视图只解析一次 (与模块级 _laws_index 同一份缓存)。"""
        return _laws_index(self.data)

    def player_pops(self, state_ids):
        """玩家州 {pid: pop对象} 只扫描解析一次。"""
        key = tuple(sorted(state_ids or []))
        if key not in self._pops:
            self._pops[key] = _player_pops_with_id(
                self.data, list(key), social_hierarchy=self.social_hierarchy)
        return self._pops[key]

    def pops_by_state(self, state_ids):
        """由 player_pops 派生 {state_id: [pop对象]}。"""
        out = {s: [] for s in (state_ids or [])}
        for _pid, obj in self.player_pops(state_ids).items():
            loc = obj.get("location")
            if loc in out:
                out[loc].append(obj)
        return out

    def aggregate_pops(self, state_ids):
        """由 player_pops 派生民族/宗教/职业占比。"""
        return _aggregate_pops(self.data, state_ids,
                               pops=self.player_pops(state_ids))

    def state_object(self, sid):
        """州对象按 id 惰性缓存: 每个州只在首次访问时做一次带边界查找,
        避免整库一次 json.loads (约 5.5s) 以及旧代码的重复线性扫描。"""
        if sid not in self._state_obj_cache:
            obj = _state_object(self.data, sid)
            self._state_obj_cache[sid] = obj
            _state_fields_seed(self.data, sid, obj)
        return self._state_obj_cache[sid]

    def state_region_key(self, sid):
        obj = self.state_object(sid)
        return obj.get("region") if obj else None

    def state_zh(self, sid):
        """州 id → 中文名 (动态命名优先, 回退州域静态名; 按州缓存)。

        州对象已被运行时重排/释放时, 用上一年 state_id_map 的州域与所有者
        找回当前同名州; 仍找不到返回 None, 由调用方省略该地名。"""
        if sid not in self._state_zh_cache:
            obj = self.state_object(sid)
            zh = _state_naming_zh(obj)
            if not zh:
                rk = obj.get("region") if obj else None
                zh = (_load_loc_all().get(rk) or rk) if rk else None
            if not zh:
                zh = self._state_zh_from_prev(sid)
            else:
                zh = _split_state_zh_map(self.data).get(sid) or zh
            self._state_zh_cache[sid] = zh
        return self._state_zh_cache[sid]

    def _state_zh_from_prev(self, sid):
        """失效州 id → 上一年同州域、同所有者的当前州名; 无匹配返回旧名。"""
        rec = (self.prev_state_map or {}).get(str(sid))
        if not isinstance(rec, dict):
            return None
        region = rec.get("region")
        want = rec.get("country")
        candidates = []
        if region:
            candidates = list((_state_ids_by_region(self.data) or {}).get(region) or [])
        # 优先同所有者 (分属州的两半不会串名), 其次同州域任一当前州
        for cand in candidates:
            if cand == sid:
                continue
            cobj = self.state_object(cand)
            if cobj and want is not None and cobj.get("country") == want:
                czh = _state_naming_zh(cobj) or _load_loc_all().get(region)
                return czh
        for cand in candidates:
            if cand == sid:
                continue
            cobj = self.state_object(cand)
            czh = _state_naming_zh(cobj) or _load_loc_all().get(region)
            if czh:
                return czh
        return rec.get("name")

    def player_states(self, state_ids, laws=None, insts=None, techs=None):
        """玩家州摘要列表 (复用本上下文的 POP 与州对象缓存)。"""
        return _extract_player_states(self.data, state_ids, ctx=self,
                                      laws=laws, insts=insts, techs=techs)

    def pollution_map(self):
        """州域模板 key → 原始污染影响百分比 (单次扫描缓存)。"""
        if self._pollution_map is None:
            self._pollution_map = _state_region_pollution_map(self.data)
        return self._pollution_map

    def institution_levels(self, cid):
        """国家 id → {机构key: 投资等级} (按 cid 缓存)。"""
        if cid is None:
            return {}
        if cid not in self._inst_levels:
            self._inst_levels[cid] = _country_institution_levels(self.data, cid)
        return self._inst_levels[cid]

    def technologies(self, cid):
        """国家 id → 已解锁科技列表 (按 cid 缓存)。"""
        if cid is None:
            return []
        if cid not in self._techs:
            self._techs[cid] = _country_technologies(self.data, cid)
        return self._techs[cid]

    def ensure_culture_map(self):
        """确保 culture id → key 映射可用 (无 GAME_DIR 时从 melt.json 补齐)。"""
        if not self._culture_map_ready:
            _populate_culture_map_from_melt(self.data)
            self._culture_map_ready = True

    def cultural_communities(self, state_ids=None):
        """缓存指定州集合的 (delta_map, by_state)。"""
        key = tuple(sorted(state_ids)) if state_ids is not None else None
        if key not in self._cc_cache:
            self._cc_cache[key] = _parse_cultural_communities(self.data, state_ids)
        return self._cc_cache[key]

    def enrich_pops_acceptance(self, pops, country, active_laws, state_ids=None):
        """为缺少 acceptance_data (V3 1.15+) 的 POP 批量补齐确定性推断接受度。"""
        if not pops or not country:
            return pops
        self.ensure_culture_map()
        prim_keys = []
        for cid_c in (country.get("cultures") or []):
            ck = culture_id_to_key(cid_c)
            if ck:
                prim_keys.append(ck)
        state_rel = country.get("religion")
        hm = build_homeland_map() or _MELT_CULTURE_HOMELANDS
        sids = state_ids if state_ids is not None else list({
            o.get("location") for o in pops.values() if o.get("location") is not None
        })
        delta_map, _ = self.cultural_communities(sids)
        region_cache = {}
        for o in pops.values():
            if not isinstance(o, dict):
                continue
            acc = o.get("acceptance_data") or {}
            if acc.get("acceptance_status"):
                continue
            sid = o.get("location")
            if sid not in region_cache:
                region_cache[sid] = self.state_region_key(sid) if sid is not None else None
            rk = region_cache[sid]
            ck = culture_id_to_key(o.get("culture"))
            is_home = bool(rk and ck and ck in (hm.get(rk) or ()))
            cc_d = delta_map.get((sid, o.get("culture")), 0)
            st, sc, cs, rs = _infer_pop_acceptance(
                o, active_laws=active_laws, primary_culture_keys=prim_keys,
                state_religion=state_rel, is_homeland=is_home,
                cc_delta=cc_d, culture_key=ck)
            o["acceptance_data"] = {
                "acceptance_status": st,
                "acceptance_value": sc,
                "culture_score": cs,
                "religion_score": rs,
                "inferred": True,
            }
        return pops

    def capital_name(self, country):
        """首都中文名 (复用州对象缓存)。"""
        return _capital_name(self.data, country, ctx=self)

    def buildings_index(self, state_ids):
        """(by_state, btype_map, objs) 建筑索引只建一次。"""
        key = tuple(sorted(state_ids or []))
        if key not in self._buildings:
            self._buildings[key] = _buildings_index(self.data, list(key))
        return self._buildings[key]

    def formations(self):
        """军团/编成索引只建一次。"""
        if self._formations is None:
            self._formations = parse_formations(self.data)
        return self._formations


# ---------------------------------------------------------------------------
# 杂志文章池 (pool): 每期从候选文章随机抽取 3 篇
# 候选: railway(帝国铁道纪行) / turmoil(在光辉以外的地方) /
#       shelf(从货架里长出来的) / service(为人民服务) /
#       voting(神圣庄严的权利) / price(餐桌上的价格) / letters(海外来信) /
#       crime(罪案与法网)
# 判定「数据可用性」后抽取 (种子=年份, 同年稳定), 只对选中的文章懒构建事实。
# 数据不足时用兜底文章补位 (court/migration/war, 数据永远可用)。
# ---------------------------------------------------------------------------

MAGAZINE_POOL_KEYS = ("railway", "turmoil", "shelf", "multinational", "service",
                      "voting", "price", "letters", "crime", "war_family",
                      "court_household", "migration_change")

MAGAZINE_POOL_FALLBACK = ("court_household", "migration_change", "war_family")

_POOL_CITIZENSHIP_LAWS = (
    "law_ethnostate", "law_national_supremacy", "law_racial_segregation",
    "law_multicultural", "law_subjecthood", "law_cultural_exclusion",
    "law_official_nationality",
)
_POOL_SECURITY_LAWS = (
    "law_national_guard", "law_secret_police", "law_guaranteed_liberties",
    "law_third_section", "law_okhrana", "law_extraordinary_commission",
)
_POOL_CHURCH_LAWS = (
    "law_state_religion", "law_freedom_of_conscience", "law_total_separation",
    "law_state_atheism", "law_caesaropapism", "law_millet_system",
    "law_people_of_the_book",
)
_POOL_SPEECH_LAWS = (
    "law_outlawed_dissent", "law_censorship", "law_right_of_assembly",
    "law_protected_speech", "law_free_speech",
)
_POOL_EDUCATION_LAWS = (
    "law_public_schools", "law_private_schools", "law_religious_schools",
    "law_no_schools",
)
_POOL_HEALTH_LAWS = (
    "law_charitable_health_system", "law_private_health_insurance",
    "law_public_health_insurance", "law_no_health_system",
)
_POOL_DOP_LAWS = (
    "law_autocracy", "law_neo_absolutism", "law_bakufu", "law_technocracy",
    "law_oligarchy", "law_organic_regulation", "law_elder_council",
    "law_landed_voting", "law_wealth_voting", "law_census_voting",
    "law_universal_suffrage", "law_anarchy", "law_single_party_state",
    "law_labour_suffrage",
)
# 神圣庄严的权利入池资格: 实行四类选举法律之一, 或实行一党制 (游戏内
# 一党制国家带 country_voting_power_base_add, 依 country_has_voting_franchise
# 判定必有选举, 惟参选政党仅执政党一家; 实采: 一党制墨西哥各州存在
# population_eligible_voters 数据)。
_POOL_VOTE_LAWS = _journal.VOTING_LAWS

# 罪案与法网: 警察机构(Policing)法律组 / 国内安全(Internal Security)法律组
_POOL_POLICING_LAWS = (
    "law_no_police", "law_local_police", "law_dedicated_police",
    "law_militarized_police",
)
_POOL_INTERNAL_SECURITY_LAWS = (
    "law_no_home_affairs", "law_national_guard", "law_secret_police",
    "law_shinsengumi", "law_guaranteed_liberties",
    "law_third_section", "law_okhrana", "law_extraordinary_commission",
)
# 为人民服务: 其余机构的现行法组 (福利/劳工权利/殖民事务)
_POOL_WELFARE_LAWS = (
    "law_no_social_security", "law_chiefs_distribute_aid", "law_poor_laws",
    "law_wage_subsidies", "law_old_age_pension",
)
_POOL_LABOR_RIGHTS_LAWS = (
    "law_no_workers_rights", "law_regulatory_bodies", "law_worker_protections",
)


def _labor_union_line(melted, cid, loc=None):
    """现行工会法一行 (法律名 + 介绍): 介绍优先读游戏本地化 law_*_desc,
    未命中回退 journal.LABOR_LAW_NOTES; 未施行工会法时返回 None。
    供杂志下层人群采访板块注入 (与报纸 journal._labor_law_line 同口径)。"""
    laws = query_laws(melted, cid)
    hit = next((l for l in _journal.LABOR_LAW_ORDER if l in laws), None)
    if not hit:
        return None
    loc = _load_loc_all() if loc is None else loc
    name = _resolve_loc_prose(loc.get(hit) or _journal.law_zh(hit), loc)
    intro = _resolve_loc_prose(loc.get(hit + "_desc") or "", loc) \
        or _journal.LABOR_LAW_NOTES.get(hit) or ""
    if not intro:
        return f"现行工会法：{name}。"
    return f"现行工会法：{name}——{intro.rstrip('。')}。"


_POOL_COLONIAL_LAWS = (
    "law_no_colonial_affairs", "law_frontier_colonization",
    "law_colonial_resettlement", "law_colonial_exploitation",
    "law_internal_colonization",
)
# 机构 → (法律称谓, 该机构对应的法律组): 国家机构投入须点出当下施行的具体法律
# (如内务法律为秘密警察), 否则模型不知道法律细节而写作失真。
_POOL_INSTITUTION_LAW_GROUPS = {
    "institution_home_affairs": ("内务法律", _POOL_INTERNAL_SECURITY_LAWS),
    "institution_police": ("警务法律", _POOL_POLICING_LAWS),
    "institution_schools": ("教育法律", _POOL_EDUCATION_LAWS),
    "institution_health_system": ("卫生法律", _POOL_HEALTH_LAWS),
    "institution_social_security": ("福利法律", _POOL_WELFARE_LAWS),
    "institution_workplace_safety": ("劳工权利法律", _POOL_LABOR_RIGHTS_LAWS),
    "institution_colonial_affairs": ("殖民法律", _POOL_COLONIAL_LAWS),
}

# 机构投资等级 → 自然语言档位 (单一来源在 journal.py, 经 _journal 复用,
# 提示词不传 1级/2级 这类裸数字)

# 游戏文件解析失败时的选品兜底清单: 有生产链条 + pop 可直接消费的制成品
_POOL_SHELF_FALLBACK_GOODS = {
    "groceries", "clothes", "luxury_clothes", "furniture", "luxury_furniture",
    "glass", "paper", "porcelain", "liquor", "silk", "small_arms",
    "aeroplanes", "automobiles", "radios", "telephones",
}


def _pool_state_ids(snap):
    return [s.get("id") for s in (snap.get("states") or [])
            if s.get("id") is not None]


def _pool_goods_text(go, gm):
    """建筑 input/output_goods → 自然语言「商品约数量」串 (带商品量词, 年化)。

    v4 (2026): 产出/消耗按年化读数 (每周×52×per×prod), 显式「每年约X」,
    杜绝「产出黄金约18千克」式裸数字被误读为年度 (实为每周)。"""
    goods = (go or {}).get("goods") or {}
    order, zh = gm["order"], gm["zh"]
    items = []
    for gid, gv in goods.items():
        try:
            idx = int(gid)
        except (TypeError, ValueError):
            continue
        key = order[idx] if 0 <= idx < len(order) else None
        v = (gv or {}).get("value")
        if isinstance(v, (int, float)) and abs(v) > 1e-9:
            items.append((abs(v), key, zh.get(key, key or str(gid)), v))
    parts = []
    for _a, key, name, v in sorted(items, reverse=True)[:4]:
        qs = _goods_prod_text(key, v)
        # 聚合文本自带「每年约」/「约每N年1」, 不再重复前缀
        parts.append(f"{name}{qs}")
    return "、".join(parts)


def _pool_building_text(melted, ctx, cid, bid, obj, loc, gm, pops=None, place=None):
    """一栋建筑 → 自然语言: 类型/州/生产方法/所有权/雇佣/投入产出。
    place 非空时用它替代州名 (如贸易中心改用 Hub 名)。"""
    btype = obj.get("building") or ""
    zh = _building_type_zh(btype, loc) or "未知建筑"
    state = place or ctx.state_zh(obj.get("state")) or "未知州"
    bits = [f"{zh}（位于{state}）"]
    pms = obj.get("production_methods") or []
    pms_zh = []
    for p in pms:
        v = loc.get(p)
        if v and "$" not in v and v != p and not str(v).startswith("pm_"):
            if not _is_absent_pm(p, v):
                pms_zh.append(v)
    if pms_zh:
        bits.append("采用" + "、".join(pms_zh))
    try:
        holders, _t = _ownership_holders(
            melted, bid, cid, building_obj=obj,
            workforce=_workforce_by_building(pops))
        own = _ownership_sentence(
            holders, local_state_id=obj.get("state"),
            local_state_zh=state, local_label=_local_division_label(state))
        if own:
            bits.append(own)
    except Exception:
        pass
    emp, is_full = _pool_building_employment(obj, _load_pm_employment(),
                                             pops=pops, bid=bid)
    if emp:
        try:
            from journal import POP_TYPE_NAMES
        except Exception:
            POP_TYPE_NAMES = {}
        parts = []
        for t, v in sorted(emp.items(), key=lambda kv: -kv[1])[:5]:
            parts.append(f"约{int(round(v))}名{POP_TYPE_NAMES.get(t, t)}")
        if parts:
            bits.append(("满编雇佣" if is_full else "实际雇佣") + "、".join(parts))
    else:
        st = obj.get("staffing")
        if isinstance(st, (int, float)):
            bits.append(f"当前雇佣约{round(st, 1)}单位劳动力")
    outs = _pool_goods_text(obj.get("output_goods"), gm)
    if outs:
        bits.append("产出" + outs)
    ins = _pool_goods_text(obj.get("input_goods"), gm)
    if ins:
        bits.append("消耗" + ins)
    return "，".join(bits) + "。"


def _pool_pop_identity(culture, rel, pop_type, compact=False):
    """把文化、宗教、职业拼成自然语序的身份短语（统一紧凑写法，不留名后括号）。

    例如：「瓦隆天主教贵族」。
    """
    culture = culture or ""
    rel = rel or ""
    pop_type = pop_type or "未知职业"
    if culture and rel:
        return f"{culture}{rel}{pop_type}"
    if culture:
        return f"{culture}{pop_type}"
    if rel:
        return f"{rel}信徒中的{pop_type}"
    return pop_type


def _pool_pop_text(pid, obj, ctx, loc, unit=None, literacy_band=False,
                   snap=None, compact_identity=False):
    """一个 POP → 自然语言: 身份/州/人数/生活水平/识字/接受度/月收支。
    unit 为货币单位字样 (如「比索」), 缺省不显示。
    snap 提供时金额按汇率换算为主辅币格式 (format_money)。
    literacy_band=True 时识字率显示为区间+档名 (罪案人物用),
    其余文章保持数字 (默认)。
    compact_identity=True 时身份写成「瓦隆天主教贵族」。"""
    try:
        from journal import POP_TYPE_NAMES, sol_band
    except Exception:
        POP_TYPE_NAMES, sol_band = {}, None
    t = POP_TYPE_NAMES.get(obj.get("type"), obj.get("type") or "未知职业")
    state = ctx.state_zh(obj.get("location")) or "未知州"
    culture = culture_id_to_name(obj.get("culture")) or ""
    rel = _religion_zh(obj.get("religion")) or ""
    who = _pool_pop_identity(culture, rel, t, compact=compact_identity)
    bits = [f"{who}，居住在{state}"]
    wf = obj.get("workforce")
    if isinstance(wf, (int, float)) and wf > 0:
        bits.append(f"劳动力约{format(int(round(wf)), ',')}人")
    sol = obj.get("previous_quality_of_life")
    if isinstance(sol, (int, float)) and sol_band:
        band = sol_band(sol)
        if band:
            bits.append(f"生活水平{band}")
    nl = obj.get("num_literate")
    if isinstance(nl, (int, float)) and isinstance(wf, (int, float)) and wf > 0:
        if literacy_band:
            tier_name, _base, _lit = _crime_literacy_tier(obj)
            bits.append(f"识字程度：{tier_name}")
        else:
            bits.append(f"识字率约{min(100, int(round(nl / wf * 100)))}%")
    acc = (obj.get("acceptance_data") or {}).get("acceptance_status")
    if acc:
        try:
            from journal import ACCEPTANCE_NAMES
        except Exception:
            ACCEPTANCE_NAMES = {}
        bits.append(f"当地接受度为{ACCEPTANCE_NAMES.get(acc, acc)}")
    inc = _crime_pop_weekly_income(obj)
    if inc is not None:
        # weekly_budget 是 POP 总额 (非人均), 与家庭采访/州平均月薪同口径:
        # 展示时按劳动力均摊, 避免大 POP 被当成单人的千元月薪。
        rate = _fx_rate(snap, unit) if snap is not None else None
        if isinstance(wf, (int, float)) and wf > 0:
            bits.append("人均月收支约" + format_money(
                inc * 52 / 12 / wf, unit or DEFAULT_CURRENCY, rate))
        else:
            bits.append("该人群每月收支约" + format_money(
                inc * 52 / 12, unit or DEFAULT_CURRENCY, rate))
    return "，".join(bits) + "。"


def _pool_consumption_basket_lines(snap, ctx, pop_obj, unit, seed_key,
                                   prices=None, gm=None, flavor=False):
    """杂志样本池消费篮子 (与报纸民生访谈同口径): 下层人群样本附每月消费量 +
    每显示单位市价 (「主要消费商品月消费：谷物每月约X千克…」), 供涉及日常生活的
    文章池 (餐桌上的账本/疫区人物样本/货架/服务/铁道/海外来信) 复用。
    数据不足 (无 pop_needs / 无消费画像) 返回 []。prices 为市价表 {gid: 价格},
    缺省从快照 stock_market.goods_prices 取 (与 price 池同源); seed_key 保证
    同年同人群子女数可复现。flavor=True 时在篮子行后附「舌尖上的风味」素材行
    (灶火/饭食, 确定性种子, 与报纸采访同口径)。"""
    try:
        sid = pop_obj.get("location")
        sobj = ctx.state_object(sid) if sid is not None else None
        pn = (sobj or {}).get("pop_needs") or {}
        culture = pop_obj.get("culture")
        entry = None
        if isinstance(pn, dict) and culture is not None:
            entry = pn.get(str(culture)) or pn.get(culture)
        if not entry:
            return []
        prof = _consumption_profile(
            entry, pop_obj.get("previous_quality_of_life"))
        if not prof or not prof.get("goods"):
            return []
        gm = gm or build_goods_map()
        if prices is None:
            prices = ((snap.get("stock_market") or {}).get("goods_prices")
                      or {})
        basket = {
            "budget_rates": _pop_budget_rates(
                pop_obj.get("weekly_budget") or [], pop_obj.get("workforce"),
                pop_obj.get("dependents")),
            "consumption_goods": prof.get("goods") or [],
            "engel_coefficient": prof.get("engel"),
            "sol": pop_obj.get("previous_quality_of_life"),
            "wife_works": snap.get("women_law") in (
                "law_women_in_the_workplace", "law_womens_suffrage"),
            "children_count": _family_children_count(random.Random(
                f"{seed_key}|family")),
        }
        for _g in basket["consumption_goods"]:
            _b0 = gm["cost"].get(_g.get("key")) if _g.get("key") else None
            _p0 = None
            if _g.get("id") is not None:
                _p0 = prices.get(str(_g.get("id")))
                if _p0 is None:
                    _p0 = prices.get(_g.get("id"))
            if _b0 and _p0 is not None:
                _g["dev_pct"] = round((_p0 - _b0) / _b0 * 100)
            else:
                _g["dev_pct"] = None
        _life_on = bool(flavor) and _journal._life_flavor_on()
        _gq = {}
        lines = _journal._consumption_breakdown_lines(
            basket, unit, _fx_rate(snap, unit),
            regroup=_life_on, grouped_out=(_gq if _life_on else None))
        if _life_on:
            try:
                # 民系键: 常规为数字 culture id; 已是中文名/键时走反查 (旧样本兼容),
                # 反查失败也不影响素材行 (民系表缺该键时回落 zone 生态池)。
                _ck = None
                try:
                    _ck = culture_id_to_key(pop_obj.get("culture"))
                except Exception:
                    _ck = None
                if not _ck:
                    try:
                        _ck = culture_key_from_zh(
                            str(pop_obj.get("culture") or ""))
                    except Exception:
                        _ck = None
                _facts = None
                _sf = ((snap.get("state_facts") or {}).get(str(sid))
                       if sid is not None else None)
                if _sf:
                    _facts = _sf
                else:
                    for _k2 in ("family_interview", "top_sol_peer",
                                "unemployed_interview"):
                        _sm = snap.get(_k2) or {}
                        if _sm.get("location") == sid:
                            _facts = (_sm.get("state_flavor") or {}).get("facts")
                            break
                lines.extend(_journal._living_flavor_lines(
                    basket["consumption_goods"], year=snap.get("year"),
                    religion=pop_obj.get("religion"),
                    sol=pop_obj.get("previous_quality_of_life"),
                    culture_key=_ck,
                    region_key=(ctx.state_region_key(sid)
                                if sid is not None else None),
                    month=snap.get("report_month"),
                    tech_keys=snap.get("tech_keys"),
                    state_facts=_facts, grouped=_gq, seed_key=seed_key))
            except Exception:
                pass
        # 每显示单位市价 (与报纸「主要消费品市价」同口径): 谷物每千克约X分…
        price_bits = []
        for _g in basket["consumption_goods"]:
            _t = _journal._goods_unit_price_text(snap, _g, unit)
            if _t:
                price_bits.append(_t)
        if price_bits:
            lines.append("- 主要消费品市价：" + "、".join(price_bits) + "。")
        if flavor and not _life_on:
            try:
                _ff = _journal._food_flavor_lines(
                    basket["consumption_goods"], year=snap.get("year"),
                    religion=pop_obj.get("religion"),
                    sol=pop_obj.get("previous_quality_of_life"),
                    culture_key=culture_id_to_key(pop_obj.get("culture")),
                    region_key=(ctx.state_region_key(sid)
                                if sid is not None else None),
                    month=snap.get("report_month"),
                    tech_keys=snap.get("tech_keys"),
                    state_facts=_facts,
                    seed_key=seed_key)
                if _ff:
                    lines.extend(_ff)
            except Exception:
                pass
        return lines
    except Exception:
        return []


def _pop_dividend_rate(obj):
    """一个 POP 的分红/投资月人均率: weekly_budget 槽位4 ÷ 劳动力 × 52/12,
    与家庭采访 budget_rates.dividends 同口径 (游戏槽位: 4=分红/投资收入)。
    无分红或数据缺失返回 0.0。"""
    wb = (obj or {}).get("weekly_budget") or []
    wf = (obj or {}).get("workforce")
    if not isinstance(wb, list) or len(wb) <= 4:
        return 0.0
    v = wb[4] if isinstance(wb[4], (int, float)) else 0.0
    if v <= 0 or not isinstance(wf, (int, float)) or wf <= 0:
        return 0.0
    return v / wf * (52.0 / 12.0)


def _pool_investment_lines(snap, st_zh, pop_obj, seed_key):
    """杂志文章池共用 (2026-08-23): 中上阶级人群无论是否有真实分红都附一家
    地方企业本年行情作为其投资结果 (优先同州); 真实分红为 0 时按月收入比例
    合成一份分红/投资收入 (与家庭采访 _family_from_pop 同口径: 中产8%/上等
    15%, 股息率 中产6%/上等9%)。条件不满足返回空列表。"""
    unit = snap.get("currency") or currency_unit(
        tag=snap.get("player_tag"))
    dividends = _pop_dividend_rate(pop_obj)
    yield_pct = None
    cls = _pool_pop_class(pop_obj)
    if dividends <= 0 and cls in ("middle_class", "upper_class"):
        wb = (pop_obj or {}).get("weekly_budget") or []
        wf = (pop_obj or {}).get("workforce")
        if isinstance(wf, (int, float)) and wf > 0:
            inc_rate = sum(v for v in wb[:7]
                           if isinstance(v, (int, float)) and v > 0) / wf * (52.0 / 12.0)
            if inc_rate <= 0:
                # 零收入中上阶级: 按家底估算月收入率 (与 _family_from_pop 同口径)
                wealth = (pop_obj or {}).get("wealth")
                if isinstance(wealth, (int, float)) and wealth > 0:
                    inc_rate = wealth * (52.0 / 12.0) / 100.0 / wf
            if inc_rate > 0:
                share = 0.08 if cls == "middle_class" else 0.15
                dividends = inc_rate * share
                yield_pct = 6 if cls == "middle_class" else 9
    return _journal.investment_outcome_lines(
        snap.get("tech_keys"), snap.get("stock_market"), st_zh, dividends,
        "%s|investment|%s|%s" % (snap.get("year"), seed_key, st_zh),
        unit=unit, rate=_fx_rate(snap, unit), yield_pct=yield_pct)


# 存档 social_class 的 strata_* 格式 → 三阶级 (2026-08-27): 本 mod 存档多数
# pop 的 social_class 为 strata_* 字符串 (strata_commoners_peasants 等) 而非
# lower/middle/upper_class, 导致按阶级过滤的人物抽取只命中少数孤例 pop。
# 按日本身份制语义映射: 百姓/町人→下层/中层, 武士(上·下)→上层, 寺社→中层。
_STRATA_TO_CLASS = {
    "strata_commoners_peasants": "lower_class",
    "strata_commoners_townspeople": "middle_class",
    "strata_samurai_high": "upper_class",
    "strata_samurai_low": "upper_class",
    "strata_religious": "middle_class",
    "strata_royal": "upper_class",
}

# 1.15 存档 POP 不再写 social_class, 只留职业 type; 阶层由游戏数据决定。
# 默认体系兜底 (游戏目录不可读时仍能按职业粗分)。
_DEFAULT_PROFESSION_CLASS = {
    "aristocrats": "upper_class", "capitalists": "upper_class",
    "academics": "middle_class", "bureaucrats": "middle_class",
    "clergymen": "middle_class", "engineers": "middle_class",
    "farmers": "middle_class", "officers": "middle_class",
    "shopkeepers": "middle_class",
    "clerks": "lower_class", "laborers": "lower_class",
    "machinists": "lower_class", "peasants": "lower_class",
    "slaves": "lower_class", "soldiers": "lower_class",
}
_SOCIAL_CLASS_MAP_CACHE = None
_TAG_HIERARCHY_CACHE = None


def _parse_tag_blocks(text):
    """国家定义文件的顶格 TAG = { ... } 块; 缩进字段不参与匹配。"""
    n = len(text)
    i = 0
    while i < n:
        m = re.search(r"^([A-Z][A-Z0-9_]+)\s*=\s*\{", text[i:], re.M)
        if not m:
            break
        name = m.group(1)
        start = i + m.end() - 1
        depth = 0
        j = start
        while j < n:
            c = text[j]
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        yield name, text[start + 1:j]
        i = j + 1


def _load_social_class_maps():
    """social_classes/*.txt → {hierarchy: {profession: 三阶级}} (mod 覆盖原版)。"""
    global _SOCIAL_CLASS_MAP_CACHE
    if _SOCIAL_CLASS_MAP_CACHE is not None:
        return _SOCIAL_CLASS_MAP_CACHE
    maps = {}
    if SOCIAL_CLASSES_DIR:
        import glob as _glob
        strata_names = {"upper": "upper_class", "middle": "middle_class",
                        "lower": "lower_class"}
        for d in _game_dirs(SOCIAL_CLASSES_DIR, "common/social_classes"):
            for fn in _glob.glob(os.path.join(d, "*.txt")):
                try:
                    text = open(fn, encoding="utf-8-sig",
                                errors="replace").read()
                except Exception:
                    continue
                for _name, body in _parse_braced_blocks(text):
                    hier = re.search(
                        r"\bsocial_hierarchy\s*=\s*([a-z0-9_]+)", body)
                    strata = re.search(
                        r"\bstrata\s*=\s*(upper|middle|lower)\b", body)
                    profs = re.search(
                        r"\ballowed_professions\s*=\s*\{([^}]*)\}", body, re.S)
                    if not (hier and strata and profs):
                        continue
                    cls = strata_names[strata.group(1)]
                    hmap = maps.setdefault(hier.group(1), {})
                    for prof in re.findall(r"[a-z0-9_]+", profs.group(1)):
                        hmap[prof] = cls
    if "default_social_hierarchy" not in maps:
        maps["default_social_hierarchy"] = dict(_DEFAULT_PROFESSION_CLASS)
    _SOCIAL_CLASS_MAP_CACHE = maps
    return maps


def _load_tag_hierarchies():
    """country_definitions/*.txt → {TAG: social_hierarchy} (mod 覆盖原版)。"""
    global _TAG_HIERARCHY_CACHE
    if _TAG_HIERARCHY_CACHE is not None:
        return _TAG_HIERARCHY_CACHE
    out = {}
    if COUNTRY_DEFINITIONS_DIR:
        import glob as _glob
        for d in _game_dirs(COUNTRY_DEFINITIONS_DIR,
                            "common/country_definitions"):
            for fn in _glob.glob(os.path.join(d, "*.txt")):
                try:
                    text = open(fn, encoding="utf-8-sig",
                                errors="replace").read()
                except Exception:
                    continue
                for tag, body in _parse_tag_blocks(text):
                    m = re.search(r"\bsocial_hierarchy\s*=\s*([a-z0-9_]+)",
                                  body)
                    out[tag] = (m.group(1) if m
                                else "default_social_hierarchy")
    _TAG_HIERARCHY_CACHE = out
    return out


def _country_social_hierarchy(tag):
    return _load_tag_hierarchies().get(tag or "", "default_social_hierarchy")


def _profession_social_class(profession, hierarchy=None):
    maps = _load_social_class_maps()
    hmap = (maps.get(hierarchy or "")
            or maps.get("default_social_hierarchy") or {})
    return hmap.get(profession)


def _infer_pop_social_class(obj, hierarchy=None):
    v = obj.get("social_class")
    if isinstance(v, dict):
        v = v.get("social_class")
    if isinstance(v, str) and v:
        return _STRATA_TO_CLASS.get(v, v)
    prof = obj.get("type")
    if isinstance(prof, dict):
        prof = prof.get("type")
    if not isinstance(prof, str):
        return None
    return _profession_social_class(prof, hierarchy)


def _pool_pop_class(obj):
    """存档 social_class 归一化为 lower/middle/upper_class;
    1.15 缺该字段时按职业与所属国社会阶层体系推断。"""
    return _infer_pop_social_class(obj)



# 所有「抽取 POP 作为文章样本」的统一最小劳动力门槛 (劳动力须 > 该值)。
# 报纸访谈、杂志战争样本与各文章池一律从该常量读取, 避免各模块口径不一。
MIN_POP_WORKFORCE = 10


def _pool_workforce_ok(obj):
    """POP 是否达到统一最小劳动力门槛 (workforce > MIN_POP_WORKFORCE)。"""
    wf = obj.get("workforce")
    return isinstance(wf, (int, float)) and wf > MIN_POP_WORKFORCE


def dominant_acceptance_status(pops, weight_key=None):
    """样本POP → 接受度众数; 可选按 weight_key (如 workforce) 加权。
    无有效样本返回 None。"""
    cnt = {}
    for p in pops or []:
        s = p.get("acceptance_status")
        if not s:
            continue
        w = 1
        if weight_key is not None:
            v = p.get(weight_key)
            if isinstance(v, (int, float)) and v > 0:
                w = v
        cnt[s] = cnt.get(s, 0) + w
    if not cnt:
        return None
    return max(cnt.items(), key=lambda kv: kv[1])[0]


def _pool_pick_pops(pops, bid=None, classes=None, n=1, rnd=None,
                    min_workforce=None):
    """按建筑/阶层过滤 POP 并随机抽 n 个; classes 为 social_class 值集合。
    min_workforce 缺省取全局常量 MIN_POP_WORKFORCE (劳动力须 > 该值)。"""
    if min_workforce is None:
        min_workforce = MIN_POP_WORKFORCE
    cand = []
    for pid, obj in pops.items():
        if bid is not None and obj.get("workplace") != bid:
            continue
        if classes and _pool_pop_class(obj) not in classes:
            continue
        wf = obj.get("workforce")
        if not isinstance(wf, (int, float)) or wf <= min_workforce:
            continue
        cand.append((pid, obj))
    if not cand:
        return []
    if rnd is None:
        return cand[:n]
    idxs = rnd.sample(range(len(cand)), min(n, len(cand)))
    return [cand[i] for i in idxs]


def _pool_flavor_lines(melted, ctx, snap, country, price_map, pops,
                       buildings, sids):
    """多个州的州情速写行 (去重), 供文章池并入板块事实。"""
    out = []
    seen = set()
    for sid in sids or []:
        if sid is None:
            continue
        try:
            f = build_state_flavor(melted, ctx, snap, sid, pops=pops,
                                   buildings=buildings, country=country,
                                   price_map=price_map)
        except Exception:
            continue
        for ln in f.get("lines") or []:
            if ln not in seen:
                seen.add(ln)
                out.append(ln)
    return out


def _pool_railway_data(melted, snap, ctx, rnd, country, cid, data):
    """帝国铁道纪行: 铁路州/城市Hub + 两个乡村Hub建筑 + 中上层/下层 POP。"""
    loc = _load_loc_all()
    gm = build_goods_map()
    state_ids = _pool_state_ids(snap)
    by_state, btype_map, objs = ctx.buildings_index(state_ids)
    railways = [(b, objs[b]) for b, t in btype_map.items()
                if t == "building_railway" and (objs[b].get("staffing") or 0) > 0]
    if not railways:
        return None
    rb, robj = rnd.choice(railways)
    sid = robj.get("state")
    hub_names = _hub_names(ctx.state_object(sid))
    city_hub = hub_names[0] if hub_names else None
    st_name = ctx.state_zh(sid) or "未知州"
    _st_entry = next((s for s in (snap.get("states") or [])
                      if s.get("id") == sid), {})
    div = _st_entry.get("division") or _pool_division_label(snap)
    if div and city_hub:
        main = f"本期铁道主线：{st_name}{div}{city_hub}。"
    else:
        main = f"本期铁道主线：{st_name}（城市名：{city_hub or '未知'}）。"
    pops = ctx.player_pops(state_ids)
    unit = currency_unit(country_obj=country)
    lead = [
        main,
        _pool_building_text(melted, ctx, cid, rb, robj, loc, gm, pops=pops),
        "这条铁路连接城镇与乡村，运送旅客与货物，并拉动沿线农矿产品外运。",
    ]
    rural = []
    for hub_cat in ("farm", "mine", "wood", "port"):
        cand = [(b, o) for b, o in objs.items()
                if (o.get("staffing") or 0) > 0
                and o.get("building") != "building_railway"
                and _hub_for_building(o.get("building")) == hub_cat]
        if cand:
            rural.append(rnd.choice(cand))
    rural = rural[:2]
    rural_lines = []
    if rural:
        rural_lines.append("本期随线走访两座乡村聚落：")
        for b, o in rural:
            hub_cat = _hub_for_building(o.get("building"))
            hub_n = _hub_name_for(ctx.state_object(o.get("state")), hub_cat) \
                if hub_cat in HUB_ORDER else None
            rural_lines.append(
                f"【{hub_n or '乡村聚落'}】"
                + _pool_building_text(melted, ctx, cid, b, o, loc, gm, pops=pops))
    ups = _pool_pick_pops(pops, bid=rb, classes=("middle_class", "upper_class"),
                          n=1, rnd=rnd)
    low_rail = _pool_pick_pops(pops, bid=rb, classes=("lower_class",),
                               n=1, rnd=rnd)
    workers_lines = ["铁路车站与机车库里的从业者："]
    ups_ck = (
        (culture_id_to_key(ups[0][1].get("culture"))
         if ups and ups[0][1].get("culture") is not None
         else (culture_id_to_key(low_rail[0][1].get("culture"))
               if low_rail and low_rail[0][1].get("culture") is not None
               else None)))
    if ups:
        workers_lines.append("- " + _pool_pop_text(
            ups[0][0], ups[0][1], ctx, loc, unit=unit, snap=snap))
        workers_lines.extend(_pool_consumption_basket_lines(
            snap, ctx, ups[0][1], unit, f"{snap.get('year')}|{cid}|railway|workers"))
    if low_rail:
        workers_lines.append("- " + _pool_pop_text(
            low_rail[0][0], low_rail[0][1], ctx, loc, unit=unit, snap=snap))
        workers_lines.extend(_pool_consumption_basket_lines(
            snap, ctx, low_rail[0][1], unit, f"{snap.get('year')}|{cid}|railway|workers"))
    if not ups and not low_rail:
        workers_lines.append("（该铁路建筑当前缺少足量从业者记录，按雇佣与产出情形从容落笔。）")
    _blk = person_names_block(f"{snap.get('year')}|{cid}|railway",
                              [("站台人物代表", ups_ck)],
                              female_pct=women_law_female_pct(snap.get("women_law")))
    if _blk:
        workers_lines.append(_blk)
    _blk = person_names_block(f"{snap.get('year')}|{cid}|railway",
                              [("旅途人物代表", ups_ck)],
                              female_pct=women_law_female_pct(snap.get("women_law")))
    if _blk:
        lead.append(_blk)
    life_lines = []
    life_ck = None
    if rural:
        rb2, robj2 = rural[0]
        lows = _pool_pick_pops(pops, bid=rb2, classes=("lower_class",),
                               n=2, rnd=rnd)
        life_lines.append("乡村建筑里的劳动者：")
        for pid, o in lows:
            life_lines.append("- " + _pool_pop_text(pid, o, ctx, loc,
                                                    unit=unit, snap=snap))
            life_lines.extend(_pool_consumption_basket_lines(
                snap, ctx, o, unit, f"{snap.get('year')}|{cid}|railway|life",
                flavor=True))
        _lab = _labor_union_line(melted, cid, loc)
        if _lab:
            life_lines.append("- " + _lab)
        if lows and lows[0][1].get("culture") is not None:
            life_ck = culture_id_to_key(lows[0][1].get("culture"))
        if not lows:
            life_lines.append("（该乡村建筑当前缺少足量劳动者记录，按雇佣与产出情形从容落笔。）")
    _blk = person_names_block(f"{snap.get('year')}|{cid}|railway",
                              [("乡村劳动者代表", life_ck)],
                              female_pct=women_law_female_pct(snap.get("women_law")))
    if _blk:
        life_lines.append(_blk)
    _rail_fl = _pool_flavor_lines(melted, ctx, snap, country, None, pops,
                                  (by_state, btype_map, objs), [robj.get("state")])
    _rur_fl = _pool_flavor_lines(melted, ctx, snap, country, None, pops,
                                 (by_state, btype_map, objs),
                                 [o.get("state") for _b, o in rural])
    return {"sections": {
        "lead": "\n".join(lead),
        "rural": ("\n".join(rural_lines) if rural_lines
                  else "（本期沿线乡村聚落记录较简，按铁路沿线情形从容落笔。）"),
        "workers": "\n".join(workers_lines),
        "life": ("\n".join(life_lines) if life_lines
                 else "（沿线乡村民众记录较简，从容收束。）"),
    }, "state_flavor": {
        "lead": _rail_fl, "life": _rur_fl,
    }}


def _pool_turmoil_data(melted, snap, ctx, rnd, country, cid, data):
    """在光辉以外的地方: 动乱州(激进派占比≥25%) + 政治运动 + 机构法律。"""
    loc = _load_loc_all()
    states = snap.get("states") or []
    rows = []
    for s in states:
        sid = s.get("id")
        sobj = ctx.state_object(sid) if sid is not None else None
        ps = (sobj or {}).get("pop_statistics") or {}
        tot = sum(ps.get(k) or 0 for k in (
            "population_lower_strata", "population_middle_strata",
            "population_upper_strata"))
        rad = ps.get("population_radicals") or 0
        if tot > 0 and rad / tot * 100 >= 25:
            rows.append({"sid": sid, "pct": rad / tot * 100, "tot": tot,
                         "rad": rad, "ps": ps})
    if not rows:
        return None
    pick = rnd.choice(rows)
    sid, pct, tot, rad, ps = (pick["sid"], pick["pct"], pick["tot"],
                              pick["rad"], pick["ps"])
    st = next((s for s in states if s.get("id") == sid), {})
    state_zh = ctx.state_zh(sid) or st.get("name") or "未知州"
    lead = [
        f"记者本次探访{state_zh}（激进派占比约{pct:.1f}%，"
        f"州总人口约{format(int(round(tot)), ',')}人，"
        f"其中激进派约{format(int(round(rad)), ',')}人）。",
    ]
    nat_rad = snap.get("population_radicals")
    nat_tot = snap.get("total_population")
    if nat_rad and nat_tot:
        lead.append(f"全国激进派占比约{round(nat_rad / nat_tot * 100, 1)}%，"
                    "该州明显高于全国水平。")
    lower, middle, upper = (ps.get("population_lower_strata"),
                            ps.get("population_middle_strata"),
                            ps.get("population_upper_strata"))
    if lower is not None:
        lead.append(f"阶层构成：下层约{format(int(round(lower)), ',')}人、"
                    f"中层约{format(int(round(middle or 0)), ',')}人、"
                    f"上层约{format(int(round(upper or 0)), ',')}人。")
    pops = ctx.player_pops(_pool_state_ids(snap))
    laws = query_laws(melted, cid)
    mov_info = {mv.get("id"): mv for mv in (snap.get("political_movements") or [])}
    top = _state_top_movement(pops, sid, mov_info)
    movement_lines = []
    if top:
        import movement_slogans as _ms
        _new_tag = _ms.describe_movement_new_tag(top)
        movement_lines.append(
            f"该州支持度最高的政治运动：{_movement_phrase(top)}"
            + (f"（{_new_tag}）" if _new_tag else "") + "。")
        if top.get("activism"):
            movement_lines.append(
                f"运动当前处于「{top.get('activism')}」状态。")
        _g_st = _ms.describe_govt_stance(top, laws)
        if _g_st:
            movement_lines.append(f"当局态度：{_g_st}。")
        if top.get("supporters"):
            movement_lines.append(
                f"全国支持者约{format(int(round(top['supporters'])), ',')}人，"
                f"大众支持率{round(top.get('popular_pct') or 0, 1)}%、"
                f"军人支持率{round(top.get('military_pct') or 0, 1)}%、"
                f"有产者支持率{round(top.get('wealth_pct') or 0, 1)}%。")
        _tension = _ms.describe_movement_tension(top)
        _yoy = _ms.describe_movement_yoy(top)
        _base = _ms.describe_movement_base(top)
        if _tension:
            movement_lines.append(f"局势张力：{_tension}。")
        elif _yoy:
            movement_lines.append(f"声势变化：{_yoy}。")
        if _base:
            movement_lines.append(f"拥护者结构特征：{_base}。")
        _ld_txt = _ms.describe_movement_leaders(top, compact=False)
        if _ld_txt:
            movement_lines.append(f"{_ld_txt}。")
        _evs = _ms.format_movement_events(top, limit=2)
        if _evs:
            movement_lines.append("近期动态：" + "；".join(_evs) + "。")
        if top.get("civil_war"):
            movement_lines.append("该运动已出现内战/分离倾向。")
        _sl = _format_movement_slogan_line(top, snap, seed_tag=f"turmoil|{sid}")
        if _sl:
            movement_lines.append(_sl)
    else:
        movement_lines.append("（该州当前暂无显著政治运动。）")
    law_lines = []
    sel = {}
    for grp, keys in (("公民权", _POOL_CITIZENSHIP_LAWS),
                      ("内部安全", _POOL_SECURITY_LAWS),
                      ("教会与国家", _POOL_CHURCH_LAWS),
                      ("言论", _POOL_SPEECH_LAWS)):
        hit = next((l for l in keys if l in laws), None)
        if hit:
            sel[grp] = hit
    if sel:
        law_lines.append("与冲突相关的现行法律：" + "；".join(
            f"{g}法为{loc.get(k, k)}" for g, k in sel.items()) + "。")
    else:
        law_lines.append("（相关法律数据不足。）")
    insts = _country_institution_levels(melted, cid)
    if insts:
        law_lines.append("全国机构投入：" + "；".join(
            f"{loc.get(k, k)}：{_journal._institution_level_zh(v)}"
            for k, v in sorted(insts.items())) + "。")
    else:
        law_lines.append("（该国暂无机构投入记录，机构均按未设立处理。）")
    incorp = (ctx.state_object(sid) or {}).get("incorporation")
    if incorp is not None and incorp < 1:
        law_lines.append(f"该州尚未完全并入本土（并入进度约{round(incorp * 100)}%），机构覆盖有限。")
    unit = currency_unit(country_obj=country)
    st_pops = {pid: obj for pid, obj in pops.items()
               if obj.get("location") == sid} or pops
    # 1) movement 节：优先挑激进/下层劳作者作为运动支持者样本
    mov_cand = [
        (pid, obj) for pid, obj in sorted(st_pops.items())
        if obj.get("type") in ("laborers", "machinists", "peasants", "farmers", "clerks")
    ] or sorted(st_pops.items())
    mov_cand.sort(key=lambda kv: (
        0 if (kv[1].get("loyalists_and_radicals") or 0) < 0 else 1,
        -(kv[1].get("workforce") or 0),
    ))
    rep_pid, rep = mov_cand[0] if mov_cand else (None, None)
    if rep is not None:
        movement_lines.append(
            "当地运动支持者："
            + _pool_pop_text(rep_pid, rep, ctx, loc, unit=unit, snap=snap)
        )
    rep_ck = culture_id_to_key(rep.get("culture")) if rep is not None and rep.get("culture") is not None else None
    _blk = person_names_block(f"{snap.get('year')}|{cid}|turmoil",
                              [("运动支持者代表", rep_ck)],
                              female_pct=women_law_female_pct(snap.get("women_law")))
    if _blk:
        movement_lines.append(_blk)
    # 2) institutions 节：补当地基层经办人员（公职/教士/书吏）观察视角
    inst_cand = [
        (pid, obj) for pid, obj in sorted(st_pops.items())
        if obj.get("type") in ("clerks", "clergymen", "bureaucrats")
    ] or [
        (pid, obj) for pid, obj in sorted(pops.items())
        if obj.get("type") in ("clerks", "clergymen", "bureaucrats")
    ]
    if inst_cand:
        inst_pid, inst_obj = rnd.choice(inst_cand[:8])
        law_lines.append(
            "当地基层经办人物："
            + _pool_pop_text(inst_pid, inst_obj, ctx, loc, unit=unit, snap=snap)
        )
        inst_ck = (culture_id_to_key(inst_obj.get("culture"))
                   if inst_obj.get("culture") is not None else rep_ck)
        _iblk = person_names_block(
            f"{snap.get('year')}|{cid}|turmoil|inst",
            [("当地基层经办人员", inst_ck)],
            female_pct=women_law_female_pct(snap.get("women_law")),
        )
        if _iblk:
            law_lines.append(_iblk)
    # 3) clash 节：补当地铺户 + 困顿下层家庭双声部切片
    clash_lines = [
        f"政府立场素材：本刊按现行{snap.get('govt_zh') or '未知'}政体"
        f"与言论法报道；该州激进派占比约{pct:.1f}%，"
        "执政集团直面街头抗争与议会压力。"
    ]
    shop_cand = [
        (pid, obj) for pid, obj in sorted(st_pops.items())
        if obj.get("type") in ("shopkeepers", "clerks") and pid != rep_pid
    ]
    clash_roles = []
    if shop_cand:
        sp_pid, sp_obj = rnd.choice(shop_cand[:8])
        clash_lines.append(
            "当地铺户代表："
            + _pool_pop_text(sp_pid, sp_obj, ctx, loc, unit=unit, snap=snap)
        )
        sp_ck = (culture_id_to_key(sp_obj.get("culture"))
                 if sp_obj.get("culture") is not None else rep_ck)
        clash_roles.append(("当地铺户掌柜", sp_ck))
    low_cand = [
        (pid, obj) for pid, obj in sorted(st_pops.items())
        if _pool_pop_class(obj) == "lower_class" and pid != rep_pid
    ]
    if low_cand:
        low_cand.sort(key=lambda kv: (
            kv[1].get("previous_quality_of_life")
            if isinstance(kv[1].get("previous_quality_of_life"), (int, float))
            else 99.0,
            -(kv[1].get("dependents") or 0),
        ))
        lw_pid, lw_obj = low_cand[0]
        clash_lines.append(
            "当地困顿家庭代表："
            + _pool_pop_text(lw_pid, lw_obj, ctx, loc, unit=unit, snap=snap)
        )
        lw_ck = (culture_id_to_key(lw_obj.get("culture"))
                 if lw_obj.get("culture") is not None else rep_ck)
        clash_roles.append(("困顿家庭户主", lw_ck))
    if not clash_roles:
        clash_roles.append(("街垒边的人", rep_ck))
    _blk = person_names_block(f"{snap.get('year')}|{cid}|turmoil",
                              clash_roles,
                              female_pct=women_law_female_pct(snap.get("women_law")))
    if _blk:
        clash_lines.append(_blk)
    _fl = _pool_flavor_lines(melted, ctx, snap, country, None, pops, None, [sid])
    return {"sections": {
        "lead": "\n".join(lead),
        "movement": "\n".join(movement_lines),
        "institutions": "\n".join(law_lines),
        "clash": "\n".join(clash_lines),
    }, "state_flavor": {
        "lead": _fl,
    }}


def _pool_shelf_hub_zh(tsid, ctx):
    """贸易中心所在州的 Hub 名: 有 port 优先取 port, 内陆省份取 city;
    解析失败返回 None (调用方回退州名)。"""
    sobj = ctx.state_object(tsid) if tsid is not None else None
    if not sobj:
        return None
    for hub_type in ("port", "city"):
        name = _hub_name_for(sobj, hub_type)
        if name:
            return name
    return None


def _pool_shelf_data(melted, snap, ctx, rnd, country, cid, data):
    """从货架里长出来的: 贸易中心最大交易商品 → 生产链 POP → 顾客。"""
    if country is None:
        return None
    loc = _load_loc_all()
    gm = build_goods_map()
    order, zh, cost = gm["order"], gm["zh"], gm["cost"]
    state_ids = _pool_state_ids(snap)
    by_state, btype_map, objs = ctx.buildings_index(state_ids)
    tcs = [(b, objs[b]) for b, t in btype_map.items()
           if t == "building_trade_center" and (objs[b].get("staffing") or 0) > 0]
    if not tcs:
        return None
    prices = _market_price_map(melted, country) or {}
    unit = currency_unit(country_obj=country)
    chain, industrial = _load_goods_chain()
    if not industrial:
        industrial = set(_POOL_SHELF_FALLBACK_GOODS)
    consumer = _load_consumer_goods()
    world_prices = _pool_world_prices(melted)

    def _supply_ok(gk):
        """世界市场供应代理: 有世界市场价格通道且 价/基准价 < 1.6。
        存档无逐商品供应量; 价格贴顶 (1.75×) 表示卖单远小于买单、供应近乎为零,
        这类后期商品 (电话机/无线电/汽车/飞机) 直接排除。"""
        gid2 = order.index(gk) if gk in order else None
        p = world_prices.get(gid2) if gid2 is not None else None
        c = cost.get(gk)
        if not world_prices:
            return True  # 世界价格解析失败时不误杀
        if gid2 is None or gid2 not in world_prices:
            return False
        if not isinstance(p, (int, float)) or not isinstance(c, (int, float)) or c <= 0:
            return False
        return p / c < _POOL_SUPPLY_PRICE_RATIO

    eligible_goods = {g for g in industrial
                      if g in consumer and _supply_ok(g)}

    def _local_producers(gid):
        """本地 (玩家各州) 产出该商品的生产建筑; 无则返回空列表。"""
        if gid is None:
            return []
        return [(b, o) for b, o in objs.items()
                if str(gid) in ((o.get("output_goods") or {}).get("goods") or {})]

    def _rank(gk):
        if gk not in zh:
            return None
        gid = order.index(gk) if gk in order else None
        p = prices.get(gid) if gid is not None else None
        return {"key": gk, "zh": zh[gk], "gid": gid, "price": p,
                "cost": cost.get(gk)}

    def _pick_qualified(cands):
        """逐个检定「本地有生产建筑」: 不合格换下一种, 返回 (商品, 生产建筑列表)。"""
        for c in cands:
            prod = _local_producers(c["gid"])
            if prod:
                return c, prod
        return None, []

    # 贸易中心按年份种子打乱顺序逐个检定: 优先该州交易记录里的合格制成品
    # (市价降序, 无本地生产建筑就换下一种), 全部不合格再换下一个贸易中心。
    tc_order = list(tcs)
    rnd.shuffle(tc_order)
    good = None
    producers = []
    tb = tobj = None
    tsid = tstate_zh = None
    source = None
    for tb, tobj in tc_order:
        tsid = tobj.get("state")
        tstate_zh = ctx.state_zh(tsid) or "未知州"
        traded = (ctx.state_object(tsid) or {}).get("traded_goods") or []
        ranked = [r for r in (_rank(gk) for gk in traded if gk in eligible_goods) if r]
        ranked.sort(key=lambda r: -(r["price"] if isinstance(r["price"], (int, float))
                                    else 0))
        good, producers = _pick_qualified(ranked)
        if good:
            source = "traded"
            break
    if good is None and tc_order:
        # 所有贸易中心都没有本地可产的交易商品 → 放宽到市场有价的制成品;
        # 按商品名排序迭代, 避免 set 顺序跨进程随机导致同种子选出不同商品。
        tb, tobj = tc_order[0]
        tsid = tobj.get("state")
        tstate_zh = ctx.state_zh(tsid) or "未知州"
        ranked = [r for r in (_rank(gk) for gk in sorted(eligible_goods)) if r]
        good, producers = _pick_qualified(ranked)
        if good:
            source = "fallback"
    if good is None:
        # 本地确实没有任何可产出的合格制成品 → 数据不足, 交文章池兜底。
        return None
    gid = good["gid"]
    chain_info = chain.get(good["key"]) or {}
    producers_zh = [loc.get(b, b) for b in sorted(chain_info.get("producers") or [])]
    inputs_zh = [zh.get(i, i) for i in sorted(chain_info.get("inputs") or [])]
    # 导读「主要原料」优先取本地生产建筑的实际投入 (与作坊段口径一致, 反映在用 PM);
    # 本地无生产建筑时才回落静态产业链 (该建筑所有 PM 的并集, 含未启用的电力等)。
    lead_inputs_zh = inputs_zh
    if producers:
        _real_input_keys = []
        for _b, o in producers:
            for kg in ((o.get("input_goods") or {}).get("goods") or {}):
                try:
                    kid = int(kg)
                except (TypeError, ValueError):
                    continue
                kkey = order[kid] if 0 <= kid < len(order) else None
                if kkey is not None and kkey not in _real_input_keys:
                    _real_input_keys.append(kkey)
        if _real_input_keys:
            lead_inputs_zh = [zh.get(k, k) for k in sorted(_real_input_keys)]
    pops = ctx.player_pops(state_ids)

    # 出口去向必须在 lead 之前算好: lead 直接写真实进口国, 不写「世界市场」。
    importer = None
    market_prices = {}
    laws_by_cid = {}
    try:
        laws_by_cid = _pool_all_laws(melted)
        countries, market_prices = _pool_country_objects(melted)
        importer = _pool_shelf_importer(melted, ctx, snap, rnd, countries,
                                        market_prices, world_prices, gid, cid,
                                        data.get("player") or "", good["key"],
                                        laws_by_cid=laws_by_cid)
    except Exception:
        importer = None

    hub_zh = _pool_shelf_hub_zh(tsid, ctx)
    focus_zh = hub_zh or tstate_zh
    if source == "traded":
        active_line = (
            f"这里交易最活跃的商品是{good['zh']}"
            + (f"，{_fm_goods_unit_price(snap, good.get('key'), good['price'])}"
               if isinstance(good["price"], (int, float)) else "") + "。")
    else:
        active_line = (
            f"我国可自产的制成品中，{good['zh']}的市价居于前列"
            + (f"，{_fm_goods_unit_price(snap, good.get('key'), good['price'])}"
               if isinstance(good["price"], (int, float)) else "") + "。")
    if importer:
        export_bits = [f"{good['zh']}经我国贸易中心出口至{importer['country']}"]
        if importer.get("state_zh"):
            export_bits.append(f"目的地商埠为{importer['state_zh']}")
        if isinstance(importer.get("market_price"), (int, float)):
            imp_cur = importer.get("currency") or unit
            gkey = good.get("key")
            imp_price = _fm_goods_unit_price(snap, gkey,
                                             importer["market_price"], imp_cur)
            if imp_cur != unit:
                imp_price += ("（折合约"
                              + _fm_goods_unit_money(snap, gkey,
                                                      importer["market_price"])
                              + "）")
            export_bits.append(f"当地{imp_price}")
        export_line = "，".join(export_bits) + "。"
    else:
        export_line = "（出口去向资料不足，本期按本地市场情况写作。）"
    lead = [
        f"本期走访{focus_zh}的贸易中心。",
        _pool_building_text(melted, ctx, cid, tb, tobj, loc, gm, pops=pops,
                            place=hub_zh),
        active_line,
        (f"{good['zh']}是可直接被居民消费的制成品，从原料到成品"
         "至少经过两个环节"
         + (f"（主要原料：{'、'.join(lead_inputs_zh[:4])}）"
            if lead_inputs_zh else "")
         + (f"，通常由{'、'.join(producers_zh[:3])}加工"
            if producers_zh else "") + "。"),
        export_line,
    ]
    workshop_lines = [f"生产{good['zh']}的本地建筑："]
    wk_ck = None
    if producers:
        for b, o in producers[:2]:
            workshop_lines.append("- " + _pool_building_text(
                melted, ctx, cid, b, o, loc, gm, pops=pops))
            picked = _pool_pick_pops(pops, bid=b,
                                     classes=("lower_class", "middle_class"),
                                     n=1, rnd=rnd)
            for pid, po in picked:
                workshop_lines.append("  受访工人：" + _pool_pop_text(
                    pid, po, ctx, loc, unit=unit, snap=snap))
                workshop_lines.extend(_pool_consumption_basket_lines(
                    snap, ctx, po, unit, f"{snap.get('year')}|{cid}|shelf|workshop"))
                if wk_ck is None and po.get("culture") is not None:
                    wk_ck = culture_id_to_key(po.get("culture"))
        _lab = _labor_union_line(melted, cid, loc)
        if _lab:
            workshop_lines.append("- " + _lab)
    else:
        workshop_lines.append(
            "（该商品本地暂未设生产厂坊；按产业链，此类商品通常由"
            + ("、".join(producers_zh[:3]) if producers_zh else "工业建筑")
            + (f"以{'、'.join(inputs_zh[:4])}为原料加工"
               if inputs_zh else "") + "，可据此写外地输入与商路。）")
    _blk = person_names_block(f"{snap.get('year')}|{cid}|shelf",
                              [("车间工人代表", wk_ck)],
                              female_pct=women_law_female_pct(snap.get("women_law")))
    if _blk:
        workshop_lines.append(_blk)
    _fl = _pool_flavor_lines(melted, ctx, snap, country, prices, pops,
                             (by_state, btype_map, objs), [tsid])
    # 原材料链条: 每个上游生产建筑单独一个板块 (mine0/mine1/...), 避免整条
    # 产业链的建筑+工人+消费篮子+州情挤在一个板块里, 模型注意力跟不上。
    # 每个板块只带该建筑所在州的州情速写, 不再铺开全部生产商所在州。
    up_chain = []
    for b, o in producers[:2]:
        ig = (o.get("input_goods") or {}).get("goods") or {}
        for kg, _kv in ig.items():
            try:
                kid = int(kg)
            except (TypeError, ValueError):
                continue
            kkey = order[kid] if 0 <= kid < len(order) else None
            if kkey is None:
                continue
            upb = [(b2, o2) for b2, o2 in objs.items()
                   if str(kid) in ((o2.get("output_goods") or {}).get("goods") or {})]
            for b2, o2 in upb[:1]:
                up_chain.append((zh.get(kkey, kkey), b2, o2))
    mine_sections = {}
    mine_flavor = {}
    mine_titles = {}
    if up_chain:
        for mi, (name, b2, o2) in enumerate(up_chain[:2]):
            mkey = f"mine{mi}"
            price_txt = (f"（{_fm_goods_unit_price(snap, good.get('key'), good['price'])}）"
                         if isinstance(good.get("price"), (int, float)) else "")
            lines = [f"主线商品：{good['zh']}{price_txt}，"
                     f"其原料「{name}」产自该建筑。",
                     f"- 上游{name}：" + _pool_building_text(
                         melted, ctx, cid, b2, o2, loc, gm, pops=pops)]
            up_kind = _pool_btype_kind([o2.get("building")])
            up_label = {"mine": "受访矿工", "field": "受访农工",
                        "forest": "受访林工", "fishing": "受访渔工"}.get(
                up_kind, "受访工人")
            picked = _pool_pick_pops(pops, bid=b2, classes=("lower_class",),
                                     n=1, rnd=rnd)
            for pid, po in picked:
                lines.append(f"  {up_label}：" + _pool_pop_text(
                    pid, po, ctx, loc, unit=unit, snap=snap))
                lines.extend(_pool_consumption_basket_lines(
                    snap, ctx, po, unit, f"{snap.get('year')}|{cid}|shelf|{mkey}"))
            if mi == 0:
                _lab = _labor_union_line(melted, cid, loc)
                if _lab:
                    lines.append("- " + _lab)
            _blk = person_names_block(
                f"{snap.get('year')}|{cid}|shelf|{mkey}",
                [("上游工人代表", (culture_id_to_key(picked[0][1].get("culture"))
                                   if picked and picked[0][1].get("culture") is not None
                                   else None))],
                female_pct=women_law_female_pct(snap.get("women_law")))
            if _blk:
                lines.append(_blk)
            mine_sections[mkey] = "\n".join(lines)
            mine_titles[mkey] = {
                "mine": "矿脉的尽头", "field": "田垄的尽头",
                "forest": "林场的尽头", "fishing": "渔场的尽头"}.get(
                up_kind, "原料的来处")
            mine_flavor[mkey] = _pool_flavor_lines(
                melted, ctx, snap, country, prices, pops,
                (by_state, btype_map, objs), [o2.get("state")]) or _fl
    else:
        price_txt = (f"（{_fm_goods_unit_price(snap, good.get('key'), good['price'])}）"
                     if isinstance(good.get("price"), (int, float)) else "")
        mine_sections["mine"] = "\n".join([
            f"主线商品：{good['zh']}{price_txt}。",
            ("（本地暂未设上游生产厂坊；该商品的主要原料为"
             + "、".join(inputs_zh[:4])
             + "，多依赖外地输入。）" if inputs_zh
             else "（本地暂未设上游生产厂坊，原料多依赖外地输入。）")])
        mine_titles["mine"] = "原料的来处"
        mine_flavor["mine"] = _fl
    price_txt = (f"（{_fm_goods_unit_price(snap, good.get('key'), good['price'])}）"
                 if isinstance(good.get("price"), (int, float)) else "")
    cust_lines = [f"主线商品：{good['zh']}{price_txt}，"
                  "以下为顾客买到它后的场景。"]
    cu_ck = None
    if importer:
        cu_ck = importer.get("pop_culture")
        tariff_txt = ""
        if importer.get("tariff"):
            if importer["tariff"] < 0:
                tariff_txt = f"，进口补贴约{-importer['tariff']}%"
            else:
                tariff_txt = f"，进口关税约{importer['tariff']}%"
        policy_txt = (f"，贸易政策为{loc.get(importer['policy'], importer['policy'])}"
                      if importer.get("policy") else "")
        cust_lines.append(
            f"该商品被出口到{importer['country']}"
            f"{tariff_txt}{policy_txt}。")
        if importer.get("state_zh"):
            cust_lines.append(f"该国商埠：{importer['state_zh']}。")
        if importer.get("pop"):
            cust_lines.append("当地买主：" + importer["pop"])
        else:
            cust_lines.append("（该国商埠买主记录较简，从容落笔。）")
        # 终端花费 = 出厂价 + 出口关税 + 进口关税 (关税按出厂价计)。
        # 出厂价取贸易中心所在市场的当地市价, 与 render_unemployed 同源:
        # _market_price_map 读国家预算价格报告 (缺失回退市场拥有者报告);
        # 该市场在存档中无价格报告时 (AI 市场常见), 回落世界市场参考价。
        wp = importer.get("world_price")
        gate = prices.get(gid) if isinstance(prices.get(gid), (int, float)) else wp
        exporter_laws = laws_by_cid.get(cid) or []
        exporter_policy = next((l for l in _POOL_TRADE_POLICY_MULT
                                if l in exporter_laws), None)
        er = _pool_tariff_rate((country or {}).get("export_tariffs"), gid,
                               "export", exporter_policy)
        ir = importer.get("tariff") or 0.0
        # 出口侧金额按我国币种, 消费者侧金额按进口国币种
        # (与 lead 段「当地市价」同口径, 币种不同时附折合说明)。
        imp_cur = importer.get("currency") or unit

        def _imp_fmt(v):
            """消费者侧金额: 进口国币种 + (币种不同时)折合我国币种说明。
            商品单价口径 (与 lead 段同源): 每显示单位 (÷量词) + 汇率÷S,
            见 _fm_goods_unit_price。"""
            s = _fm_goods_unit_price(snap, good.get("key"), v, imp_cur)
            if imp_cur != unit:
                s += ("（折合约"
                      + _fm_goods_unit_money(snap, good.get("key"), v) + "）")
            return s

        if isinstance(gate, (int, float)) and gate > 0:
            # 现实口径: 出口关税/补贴按出厂价计税; 进口关税按
            # 「出厂价 + 出口关税/补贴金额」(到岸价值) 计税。
            export_duty = gate * er / 100.0
            import_base = gate + export_duty
            import_duty = import_base * ir / 100.0
            total = gate + export_duty + import_duty
            bits = [f"出厂价{_fm_goods_unit_price(snap, good.get('key'), gate)}"]
            if abs(er) >= 1e-9:
                bits.append(
                    f"出口补贴约{abs(er):g}%" if er < 0
                    else f"出口关税约{abs(er):g}%")
            if abs(ir) >= 1e-9:
                bits.append(
                    f"进口补贴约{abs(ir):g}%" if ir < 0
                    else f"进口关税约{abs(ir):g}%")
            cust_lines.append(
                f"该消费者购买时{_imp_fmt(total)}，"
                + "，".join(bits) + "。")
        else:
            cust_lines.append("（当地价格资料不足，请据终端顾客收支含蓄写作。）")
    else:
        picked = _pool_pick_pops(pops, classes=("lower_class", "middle_class"),
                                 n=2, rnd=rnd)
        for pid, po in picked:
            cust_lines.append("- " + _pool_pop_text(pid, po, ctx, loc,
                                                    unit=unit, snap=snap))
            cust_lines.extend(_pool_consumption_basket_lines(
                snap, ctx, po, unit, f"{snap.get('year')}|{cid}|shelf|customer"))
            if cu_ck is None and po.get("culture") is not None:
                cu_ck = culture_id_to_key(po.get("culture"))
        cust_lines.append("（出口去向资料不足，按本地市场情况写目的地顾客。）")
    _blk = person_names_block(f"{snap.get('year')}|{cid}|shelf",
                              [("顾客家庭代表", cu_ck)],
                              female_pct=women_law_female_pct(snap.get("women_law")))
    if _blk:
        cust_lines.append(_blk)
    if not importer and isinstance(good["price"], (int, float)):
        cust_lines.append(
            f"{good['zh']}当前{_fm_goods_unit_price(snap, good.get('key'), good['price'])}，"
            "可作为家庭账本的一笔支出参照。")

    # 动态板块标题: 按生产/上游环节实际形态命名,
    # 避免「生产染料却写矿井」之类的错位 (生产→田垄/作坊, 上游→田垄/矿脉/林场)
    prod_bts = [objs[b].get("building") for b, _ in producers]
    if not prod_bts:
        prod_bts = list(chain_info.get("producers") or [])
    wk = _pool_btype_kind(prod_bts)
    section_titles = {
        "workshop": {"mine": "矿场里的手", "field": "田垄上的手",
                     "forest": "林场里的手", "fishing": "渔场里的手"}.get(
            wk, "工场里的手"),
    }
    section_titles.update(mine_titles)
    # 本文涉及的币种列表 (我国币种 + 出口目的地币种, 供杂志货币规则提示词用)
    _units = [unit]
    if importer:
        imp_cur = importer.get("currency")
        if imp_cur and imp_cur != unit and imp_cur not in _units:
            _units.append(imp_cur)
    sections = {"lead": "\n".join(lead),
                "workshop": "\n".join(workshop_lines)}
    sections.update(mine_sections)
    sections["customer"] = "\n".join(cust_lines)
    flavor = {"lead": _fl}
    flavor.update(mine_flavor)
    return {"sections": sections, "section_titles": section_titles,
            "state_flavor": flavor, "units": _units,
            "focus_good": good.get("zh")}


def _pool_service_data(melted, snap, ctx, rnd, country, cid, data):
    """为人民服务: 教育/医疗/执法机构 + 随机州随机 POP。"""
    loc = _load_loc_all()
    insts = _country_institution_levels(melted, cid) or {}
    unit = currency_unit(country_obj=country)
    laws = query_laws(melted, cid)
    state_ids = _pool_state_ids(snap)
    states = snap.get("states") or []
    if insts:
        lead = ["国家机构投入：" + "；".join(
            f"{loc.get(k, k)}：{_journal._institution_level_zh(v)}"
            for k, v in sorted(insts.items())) + "。"]
        # 机构对应法律组的现行法 (如 内务法律为秘密警察): 机构与法律一一对应,
        # 让模型按实际法律写作, 不再凭机构档位空猜。
        for k, v in sorted(insts.items()):
            grp = _POOL_INSTITUTION_LAW_GROUPS.get(k)
            if not grp:
                continue
            label, law_group = grp
            law = next((l for l in law_group if l in laws), None)
            if law:
                lead.append(f"{label}为{loc.get(law, law)}。")
    else:
        lead = ["（该国暂无机构投入记录，机构均按未设立处理。）"]
    if not insts:
        lead.append("（机构数据不足，请据法律与民情含蓄写作。）")
    pops = ctx.player_pops(state_ids)
    state_pops = {}
    for pid, obj in pops.items():
        state_pops.setdefault(obj.get("location"), []).append((pid, obj))
    cand_states = [s for s in states if state_pops.get(s.get("id"))]
    st = rnd.choice(cand_states) if cand_states else (states[0] if states else {})
    sid = st.get("id")
    st_zh = ctx.state_zh(sid) or st.get("name") or "未知州"
    sps = state_pops.get(sid) or []
    wf_tot = sum((o.get("workforce") or 0) for _p, o in sps)
    lit_tot = sum((o.get("num_literate") or 0) for _p, o in sps)
    classroom = [f"记者本次探访{st_zh}。"]
    if wf_tot > 0:
        classroom.append(f"该州识字率约{min(100, int(round(lit_tot / wf_tot * 100)))}%。")
    gov_wf = (ctx.state_object(sid) or {}).get("pop_statistics") or {}
    g = gov_wf.get("population_government_workforce")
    if g is not None:
        classroom.append(f"该州政府雇员约{format(int(round(g)), ',')}人。")
    staff = _pool_pick_pops(pops, classes=("middle_class", "upper_class"),
                            n=2, rnd=rnd)
    state_pool = {pid: o for pid, o in sps}
    staff = (_pool_pick_pops(state_pool, classes=("middle_class", "upper_class"),
                             n=2, rnd=rnd)
             or staff)
    if staff:
        classroom.append("当地基层公职与教员：")
        for pid, o in staff:
            classroom.append("- " + _pool_pop_text(pid, o, ctx, loc,
                                                   unit=unit, snap=snap))
            classroom.extend(_pool_consumption_basket_lines(
                snap, ctx, o, unit, f"{snap.get('year')}|{cid}|service|staff"))
    st_ck = (culture_id_to_key(staff[0][1].get("culture"))
             if staff and staff[0][1].get("culture") is not None else None)
    _blk = person_names_block(f"{snap.get('year')}|{cid}|service",
                              [("基层公职/教员代表", st_ck)],
                              female_pct=women_law_female_pct(snap.get("women_law")))
    if _blk:
        classroom.append(_blk)
    grassroots_pop = (_pool_pick_pops(state_pool, classes=("lower_class",),
                                      n=1, rnd=rnd)
                      or _pool_pick_pops(pops, classes=("lower_class",),
                                         n=1, rnd=rnd))
    grassroots = ["当地基层民众："]
    if grassroots_pop:
        pid, o = grassroots_pop[0]
        grassroots.append(_pool_pop_text(pid, o, ctx, loc, unit=unit, snap=snap))
        grassroots.extend(_pool_consumption_basket_lines(
            snap, ctx, o, unit, f"{snap.get('year')}|{cid}|service|grassroots",
            flavor=True))
        _lab = _labor_union_line(melted, cid, loc)
        if _lab:
            grassroots.append(_lab)
        grassroots.extend(_pool_investment_lines(snap, st_zh, o, "mag_service"))
    else:
        grassroots.append("（当地基层民众记录较简，从容落笔。）")
    gr_ck = (culture_id_to_key(grassroots_pop[0][1].get("culture"))
             if grassroots_pop and grassroots_pop[0][1].get("culture") is not None
             else None)
    _blk = person_names_block(f"{snap.get('year')}|{cid}|service",
                              [("基层民众代表", gr_ck)],
                              female_pct=women_law_female_pct(snap.get("women_law")))
    if _blk:
        grassroots.append(_blk)
    lights = []
    if snap.get("literacy"):
        lights.append(f"全国识字率约{snap.get('literacy')}。")
    if snap.get("population_radicals") and snap.get("total_population"):
        lights.append(f"全国激进派占比约"
                      f"{round(snap['population_radicals'] / snap['total_population'] * 100, 1)}%。")
    if not lights:
        lights.append("（收束数据不足，请据机构与法律含蓄展望。）")
    _fl = _pool_flavor_lines(melted, ctx, snap, country, None, pops, None, [sid])
    return {"sections": {
        "lead": "\n".join(lead),
        "classroom": "\n".join(classroom),
        "grassroots": "\n".join(grassroots),
        "lights": "\n".join(lights),
    }, "state_flavor": {
        "lead": _fl,
    }}


_POOL_VOTE_RULES = {
    "law_universal_suffrage": ("普选制", "全体成年公民均可投票"),
    "law_labour_suffrage": ("劳工普选", "下层与中层受接纳劳动者依法拥有投票权，贵族与资本家等上层人群不参与投票"),
    "law_census_voting": ("资格性选举制", "有产与识字者投票，下层劳动者多数被排除"),
    "law_wealth_voting": ("财产投票", "达到财产门槛者投票，无产者被排除"),
    "law_landed_voting": ("地产投票", "贵族、军官、教士与资本家等显贵投票"),
    "law_oligarchy": ("寡头制", "普通民众不参与选举"),
    "law_technocracy": ("技术官僚制", "普通民众不参与选举"),
    "law_organic_regulation": ("有机体规制", "普通民众不参与选举"),
    "law_elder_council": ("长老会议", "普通民众不参与选举"),
    "law_autocracy": ("独裁制", "不设选举"),
    "law_neo_absolutism": ("新专制", "不设选举"),
    "law_bakufu": ("幕府制", "不设选举"),
    "law_single_party_state": ("一党制", "选举依法举行，参选政党仅执政党一家"),
    "law_anarchy": ("无政府", "无正式选举程序"),
}


_POOL_CITIZENSHIP_RULES = {
    "law_ethnostate": "仅主体文化人群享有完整公民权，一切非主体文化人群受排斥",
    "law_national_supremacy": "主体文化及同源同语文化获接纳，其余异族文化在政治上受排斥",
    "law_racial_segregation": "同血统源流文化获接纳，异源流族群被挡在政治门外",
    "law_cultural_exclusion": "凡与主体文化共有血统源流或语言传统的族群获不同程度接纳，全无共源者受压制",
    "law_multicultural": "各文化族群一律获法律接纳，文化差异不构成投票门槛",
    "law_subjecthood": "各族群依臣属身份享一定接纳，主体文化仍居优位",
    "law_official_nationality": "主体文化及同源同语文化获接纳，其余异族受限",
}


def _pool_church_rule_text(church, state_religion=None):
    """政教关系法律的白话生效规则 (正向表述, 明确国家无神论的真实含义)。"""
    rel_zh = _religion_zh(state_religion) or "国教"
    if church == "law_state_atheism":
        return ("国家以无神论为官方立场，无神论者享宗教完全接纳；"
                "新教、天主教等各类传统宗教信徒在制度上承受宗教扣分")
    if church == "law_state_religion":
        return f"以{rel_zh}为法定国教，国教信徒享宗教优待，异教信徒在制度上受压制"
    if church == "law_freedom_of_conscience":
        return f"以{rel_zh}为主流并允许同源教派并行，异源宗教信徒略受限制"
    if church == "law_total_separation":
        return "政教完全分离，所有宗教与无神论在法律面前一律平等"
    return ""


def _pool_discrimination_reason(pop, citizenship, church, state_religion,
                                culture_score=None, religion_score=None):
    """接受度不足投票门槛 (<40) 时, 按实际文化分/宗教分与现行法给出准确排除维度。"""
    acc = pop.get("acceptance_data") or {}
    if culture_score is None:
        culture_score = acc.get("culture_score")
    if religion_score is None:
        religion_score = acc.get("religion_score")
    rel = pop.get("religion")
    if culture_score is not None or religion_score is not None:
        c_low = (culture_score is not None and culture_score < 40)
        r_low = (religion_score is not None and religion_score < 0)
        if c_low and r_low:
            if church == "law_state_atheism" and rel != "atheist":
                return "文化差异与传统宗教信仰（现行国家无神论对有神论信徒施加宗教扣分）"
            return "文化与宗教"
        if r_low:
            if church == "law_state_atheism" and rel != "atheist":
                return "传统宗教信仰（现行国家无神论仅完全接纳无神论者）"
            return "宗教"
        if c_low:
            return "文化"
    culture_cause = citizenship in ("law_ethnostate", "law_national_supremacy",
                                    "law_racial_segregation", "law_cultural_exclusion",
                                    "law_official_nationality")
    if church == "law_state_atheism":
        religion_cause = bool(rel and rel != "atheist")
    elif church == "law_state_religion":
        religion_cause = bool(rel and state_religion and rel != state_religion)
    else:
        religion_cause = False
    if culture_cause and religion_cause:
        if church == "law_state_atheism":
            return "文化差异与传统宗教信仰（现行国家无神论对有神论信徒施加宗教扣分）"
        return "文化与宗教"
    if religion_cause:
        if church == "law_state_atheism":
            return "传统宗教信仰（现行国家无神论仅完全接纳无神论者）"
        return "宗教"
    if culture_cause:
        return "文化"
    return "文化"


def _state_eligible_voter_stats(ps):
    """将 state.pop_statistics 中的合格选民与接纳统计换算为真实人数与百分比。

    存档中 population_eligible_voters 与 fully_accepted_population_by_strata
    均以「十万人」(×100,000) 为单位, 而 population_political_participants 与
    population_*_strata 直接以「人」为单位。"""
    ps = ps or {}
    ev_raw = ps.get("population_eligible_voters")
    parts = ps.get("population_political_participants")
    total_pop = sum((ps.get(k) or 0) for k in _POP_STRATA_KEYS)
    ev_people = (int(round(ev_raw * 100000))
                 if isinstance(ev_raw, (int, float)) else None)
    pct_parts = (min(100.0, round(ev_people / parts * 100, 1))
                 if (ev_people is not None and isinstance(parts, (int, float))
                     and parts > 0) else None)
    pct_pop = (min(100.0, round(ev_people / total_pop * 100, 1))
               if (ev_people is not None and total_pop > 0) else None)
    # 分阶层完全接纳人数 (×100,000) 与占比
    # 存档为 Paradox 稀疏数组 [3, {"0": low}, {"1": mid}, {"2": up}], 亦兼容普通列表 [low, mid, up]
    fa_raw = ps.get("fully_accepted_population_by_strata")
    fa_pct_total = None
    fa_strata_pct = {}
    if isinstance(fa_raw, list) and fa_raw:
        fa_vals = {}
        if any(isinstance(x, dict) for x in fa_raw):
            for item in fa_raw:
                if isinstance(item, dict):
                    for k, v in item.items():
                        if str(k).isdigit() and isinstance(v, (int, float)):
                            fa_vals[int(k)] = float(v)
        else:
            for idx, v in enumerate(fa_raw[:3]):
                if isinstance(v, (int, float)):
                    fa_vals[idx] = float(v)
        strata_keys = ("population_lower_strata", "population_middle_strata",
                       "population_upper_strata")
        fa_sum = 0
        for idx, sk in enumerate(strata_keys):
            v = fa_vals.get(idx)
            sp = ps.get(sk) or 0
            if isinstance(v, (int, float)):
                ppl = int(round(v * 100000))
                fa_sum += ppl
                if sp > 0:
                    fa_strata_pct[sk] = min(100.0, round(ppl / sp * 100, 1))
        if total_pop > 0 and fa_vals:
            fa_pct_total = min(100.0, round(fa_sum / total_pop * 100, 1))
    return {
        "eligible_people": ev_people,
        "participants": int(round(parts)) if isinstance(parts, (int, float)) else None,
        "total_pop": int(round(total_pop)) if total_pop > 0 else None,
        "pct_of_participants": pct_parts,
        "pct_of_total": pct_pop,
        "fully_accepted_pct": fa_pct_total,
        "fully_accepted_by_strata": fa_strata_pct,
    }


def _pool_vote_verdict(pop, dop, citizenship, church=None, state_religion=None,
                       incorporation=1.0, active_laws=None,
                       primary_culture_keys=None, is_homeland=False,
                       cc_delta=0):
    """按 V3 1.15 真实机制检定 POP 是否拥有投票权。

    规则:
    1) 未完全并入本土 (incorporation < 1) 无全国选举投票权;
    2) 接受度: 仅「暴力敌视(0–19)」「文化抹除(20–39)」无投票权,
       「公开歧视(40–59)」以上依法拥有投票权 (附注政治分量偏低);
    3) 权力分配法: 普选制/一党制全员, 财产投票 wealth>=25, 资格选举 wealth>=15,
       地产投票限显贵职业, 寡头/独裁等无选举。"""
    if incorporation is not None and incorporation < 1.0:
        return False, "该人群位于尚未完全并入本土的领地，依法无全国选举投票权"
    acc_data = pop.get("acceptance_data") or {}
    acc = acc_data.get("acceptance_status") or ""
    c_score = acc_data.get("culture_score")
    r_score = acc_data.get("religion_score")
    if not acc and active_laws is not None:
        acc, _sc, c_score, r_score = _infer_pop_acceptance(
            pop, active_laws=active_laws,
            primary_culture_keys=primary_culture_keys,
            state_religion=state_religion, is_homeland=is_homeland,
            cc_delta=cc_delta)
    if acc in ("violent_hostility", "cultural_erasure"):
        reason = _pool_discrimination_reason(
            pop, citizenship, church, state_religion,
            culture_score=c_score, religion_score=r_score)
        return False, f"该人群因{reason}接纳度过低（属受排斥群体），依法不拥有投票权"
    open_note = ("（虽处于公开歧视档、政治分量偏低，依法仍保留投票资格）"
                 if acc == "open_prejudice" else "")
    if dop == "law_universal_suffrage":
        return True, f"该人群拥有投票权——普选制下全体受接纳成年公民均可投票{open_note}"
    if dop == "law_labour_suffrage":
        cls = _pool_pop_class(pop)
        ptype = pop.get("type")
        if ptype == "slaves":
            return False, "该人群为奴隶身份，依法不拥有投票权"
        if cls == "upper_class" or ptype in ("aristocrats", "capitalists"):
            return False, "该人群属上层阶层，在劳工普选法下不拥有投票权"
        return True, f"该人群拥有投票权——劳工普选下中下层受接纳劳动者均可投票{open_note}"
    if dop == "law_wealth_voting":
        w = pop.get("wealth")
        ok = (w >= 25) if isinstance(w, (int, float)) else (
            _pool_pop_class(pop) in ("middle_class", "upper_class"))
        if ok:
            return True, f"该人群拥有投票权——财富达到财产投票门槛{open_note}"
        return False, "该人群因财富未达财产投票门槛（需财富达到 25 以上）而不拥有投票权"
    if dop == "law_census_voting":
        w = pop.get("wealth")
        ok = (w >= 15) if isinstance(w, (int, float)) else (
            _pool_pop_class(pop) in ("middle_class", "upper_class"))
        if ok:
            return True, f"该人群拥有投票权——达到资格性选举门槛{open_note}"
        return False, "该人群因财富未达资格性选举门槛（需财富达到 15 以上）而不拥有投票权"
    if dop == "law_landed_voting":
        ok = pop.get("type") in ("aristocrats", "capitalists", "clergymen",
                                 "officers")
        if ok:
            return True, f"该人群拥有投票权——属于地产投票认可的显贵阶层{open_note}"
        return False, "该人群因为职业不在地产投票显贵之列而不拥有投票权"
    if dop == "law_single_party_state":
        return True, f"该人群拥有投票权——一党制下选举照常举行，惟参选政党仅执政党一家{open_note}"
    rule = _POOL_VOTE_RULES.get(dop)
    if rule:
        return False, f"该人群不拥有投票权——{rule[1]}"
    return False, "该人群不拥有投票权——现行权力分配法未提供普选程序"


def _parse_sparse_float_map(raw):
    """解析 Paradox 稀疏数组 [N, {"k": v}, ...] 或普通 dict → {str(k): float(v)}。"""
    out = {}
    if isinstance(raw, dict):
        for k, v in raw.items():
            if isinstance(v, (int, float)):
                out[str(k)] = float(v)
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                for k, v in item.items():
                    if isinstance(v, (int, float)):
                        out[str(k)] = float(v)
    return out


def _pop_ig_party_info(pop, ig_slots, igs):
    """从 POP 的 interest_group_support_data 反查最高支持利益集团、对应政党与执政身份。"""
    ig_support = ((pop.get("interest_group_support_data") or {})
                  .get("interest_group_support_array") or [])
    ig_items = []
    if isinstance(ig_support, list) and len(ig_support) >= 2:
        for d in ig_support[1:]:
            if not isinstance(d, dict):
                continue
            for k, v in d.items():
                if str(k).isdigit() and isinstance(v, (int, float)) and v > 0:
                    ig_items.append((int(k), float(v)))
    if not ig_items:
        return None
    ig_items.sort(key=lambda kv: -kv[1])
    ig_by_name = {}
    for g in (igs or []):
        if g.get("name"):
            ig_by_name[g["name"]] = g
    wf = pop.get("workforce") or 0
    for idx, val in ig_items:
        nm = (ig_slots or {}).get(idx)
        if not nm:
            continue
        g = ig_by_name.get(nm) or {}
        n = int(round(val * _POP_SCALE))
        pct = min(100.0, round(n / wf * 100, 1)) if wf > 0 else None
        nm_zh = (_journal.IG_NAMES.get(g.get("definition"))
                 or _journal.IG_NAMES.get(nm)
                 or _load_loc_all().get(nm, nm))
        return {
            "ig_name": nm_zh,
            "pct": pct,
            "party_zh": g.get("party_zh") or g.get("party_name"),
            "in_government": bool(g.get("in_government")),
            "leader_name": g.get("leader_name"),
        }
    return None


def _state_pol_str_contrast(sobj, loc):
    """提取州内按文化/宗教的政治力量首尾对照，直指名义权利与实际话语权落差。"""
    ps = (sobj or {}).get("pop_statistics") or {}
    lines = []
    # 按文化政力对照
    cult_ps = _parse_sparse_float_map(ps.get("total_pol_str_by_culture"))
    cult_pop = _parse_sparse_float_map(ps.get("population_by_culture"))
    c_rows = []
    for k, val in cult_ps.items():
        if not k.isdigit() or val <= 0:
            continue
        czh = culture_id_to_name(int(k))
        if not czh:
            continue
        pop_n = int(round((cult_pop.get(k) or 0) * _POP_SCALE))
        c_rows.append((val, czh, pop_n))
    c_rows.sort(key=lambda x: -x[0])
    if len(c_rows) >= 2 and c_rows[0][0] >= c_rows[-1][0] * 2.0:
        hi = c_rows[0]
        lo = c_rows[-1]
        hi_p = f"（约{_fmt_mig_people(hi[2])}人）" if hi[2] >= 500 else ""
        lo_p = f"（约{_fmt_mig_people(lo[2])}人）" if lo[2] >= 500 else ""
        ratio = round(hi[0] / max(lo[0], 0.01), 1)
        lines.append(
            f"同州族群话语权落差：{hi[1]}人{hi_p}居主导，其政治影响力约为"
            f"{lo[1]}人{lo_p}的{ratio}倍。")
    # 按宗教政力对照
    rel_ps = _parse_sparse_float_map(ps.get("total_pol_str_by_religion"))
    r_rows = []
    for k, val in rel_ps.items():
        if val <= 0:
            continue
        rzh = _religion_zh(k)
        if rzh and rzh != k:
            r_rows.append((val, rzh))
    r_rows.sort(key=lambda x: -x[0])
    if len(r_rows) >= 2 and r_rows[0][0] >= r_rows[1][0] * 1.5:
        top2 = "、".join(f"{r[1]}" for r in r_rows[:2])
        tail = r_rows[-1][1]
        if tail not in (r_rows[0][1], r_rows[1][1]):
            lines.append(f"州内教派政力格局：{top2}占主流，{tail}信徒政治声量居末。")
        else:
            lines.append(f"州内教派政力格局：{r_rows[0][1]}声量显著高于{r_rows[1][1]}。")
    return lines


def _state_culture_gap_lines(sobj, target_cul_id, primary_cul_ids):
    """同州主流文化 vs 指定移民文化的人口、生活水平与政治力量实测对照。"""
    ps = (sobj or {}).get("pop_statistics") or {}
    c_pop = _parse_sparse_float_map(ps.get("population_by_culture"))
    c_sol = _parse_sparse_float_map(ps.get("standard_of_living_by_culture"))
    c_ps = _parse_sparse_float_map(ps.get("total_pol_str_by_culture"))
    if not c_pop:
        return []
    prim_set = {str(x) for x in (primary_cul_ids or ())}
    # 主流文化取本州人口最多的主体文化 (若无主体文化则取全州第一大文化)
    prim_cands = [(c_pop[k], k) for k in c_pop if k in prim_set and c_pop[k] > 0]
    if not prim_cands:
        prim_cands = [(v, k) for k, v in c_pop.items() if v > 0]
    if not prim_cands:
        return []
    prim_cands.sort(reverse=True)
    main_k = prim_cands[0][1]
    tgt_k = str(target_cul_id) if target_cul_id is not None else None
    if not tgt_k or tgt_k == main_k or (c_pop.get(tgt_k) or 0) <= 0:
        # 挑一个非主体文化中人口最多的群体作对照
        alt = [(v, k) for k, v in c_pop.items() if k != main_k and k not in prim_set and v > 0]
        if not alt:
            return []
        alt.sort(reverse=True)
        tgt_k = alt[0][1]
    main_zh = culture_id_to_name(int(main_k)) if main_k.isdigit() else None
    tgt_zh = culture_id_to_name(int(tgt_k)) if tgt_k.isdigit() else None
    if not main_zh or not tgt_zh:
        return []
    mp = int(round(c_pop[main_k] * _POP_SCALE))
    tp = int(round(c_pop[tgt_k] * _POP_SCALE))
    msol = (c_sol[main_k] / c_pop[main_k]) if (main_k in c_sol and c_pop[main_k] > 0) else None
    tsol = (c_sol[tgt_k] / c_pop[tgt_k]) if (tgt_k in c_sol and c_pop[tgt_k] > 0) else None
    mps = c_ps.get(main_k) or 0.0
    tps = c_ps.get(tgt_k) or 0.0
    parts = [f"本州{main_zh}人约{_fmt_mig_people(mp)}人"]
    if msol is not None:
        parts[-1] += f"（平均生活水平约{msol:.1f}）"
    parts.append(f"{tgt_zh}人约{_fmt_mig_people(tp)}人")
    if tsol is not None:
        parts[-1] += f"（平均生活水平约{tsol:.1f}）"
    line = "同州族群境遇对照：" + "，对比".join(parts)
    if mps > 0 and tps > 0 and mps >= tps * 2.0:
        line += f"；前者政治影响力约为后者的{round(mps / tps, 1)}倍"
    return [line + "。"]


def _pool_voting_data(melted, snap, ctx, rnd, country, cid, data):
    """神圣庄严的权利: 宪制选战格局 + 样本州选民门槛 + 双人投票日对照 + 选潮与立法前瞻。"""
    loc = _load_loc_all()
    unit = currency_unit(country_obj=country)
    laws = snap.get("active_laws") or query_laws(melted, cid)
    dop = next((l for l in _POOL_DOP_LAWS if l in laws), None)
    # 硬守卫: 无选举制度的权力分配法绝不生成《神圣庄严的权利》
    if dop not in _POOL_VOTE_LAWS:
        return None
    citizenship = next((l for l in _POOL_CITIZENSHIP_LAWS if l in laws), None)
    church = next((l for l in _POOL_CHURCH_LAWS if l in laws), None)
    women_law = snap.get("women_law") or next((l for l in WOMEN_LAW_ORDER if l in laws), None)
    speech_law = snap.get("free_speech_law") or next((l for l in FREE_SPEECH_LAWS if l in laws), None)
    sec_law = next((l for l in _POOL_SECURITY_LAWS if l in laws), None)
    state_ids = _pool_state_ids(snap)
    states = snap.get("states") or []
    pops = ctx.player_pops(state_ids)
    ctx.enrich_pops_acceptance(pops, country, laws, state_ids=state_ids)
    by_state, bmap, bobjs = ctx.buildings_index(state_ids)
    gm = build_goods_map()
    igs = snap.get("interest_groups") or []
    ig_slots = _country_ig_slots(melted, cid)
    el = snap.get("election") or {}
    const_corpus = _journal._load_constitution_corpus()

    state_pops = {}
    for pid, obj in pops.items():
        if not _pool_workforce_ok(obj):
            continue
        state_pops.setdefault(obj.get("location"), []).append((pid, obj))
    cand_all = [s for s in states if state_pops.get(s.get("id"))]
    cand_inc = [s for s in cand_all
                if s.get("incorporation") is None or s.get("incorporation") >= 1.0]
    cand_pool = cand_inc or cand_all
    # 优先挑选门槛张力或族群接纳落差明显的已并入州
    scored = []
    for s in cand_pool:
        _sobj = ctx.state_object(s.get("id")) or {}
        _evs = _state_eligible_voter_stats(_sobj.get("pop_statistics"))
        _pct = _evs.get("pct_of_participants")
        _fa = _evs.get("fully_accepted_pct")
        _has_tension = bool(
            (_pct is not None and 20.0 <= _pct <= 95.0)
            or (_fa is not None and _fa < 75.0)
        )
        scored.append((_has_tension, s, _evs))
    tension_states = [s for t, s, _ in scored if t]
    st = (rnd.choice(tension_states) if tension_states
          else (rnd.choice(cand_pool) if cand_pool else (states[0] if states else {})))
    sid = st.get("id")
    st_zh = ctx.state_zh(sid) or st.get("name") or "未知州"
    sobj = ctx.state_object(sid) or {}
    ps = sobj.get("pop_statistics") or {}
    incorp = sobj.get("incorporation")
    evs = _state_eligible_voter_stats(ps)

    # ---------- 1. lead: 宪制与选战格局卡 ----------
    rule = _POOL_VOTE_RULES.get(dop)
    lead = [f"记者本次探访{st_zh}。现行权力分配法：{loc.get(dop, dop) if dop else '未知'}。"]
    if rule:
        lead.append(rule[1] + "。")
    if citizenship:
        c_rule = _POOL_CITIZENSHIP_RULES.get(citizenship)
        lead.append(f"公民权法律为{loc.get(citizenship, citizenship)}"
                    + (f"（{c_rule}）" if c_rule else "") + "。")
    if church:
        ch_rule = _pool_church_rule_text(church, snap.get("religion"))
        lead.append(f"教会与国家关系法律为{loc.get(church, church)}"
                    + (f"（{ch_rule}）" if ch_rule else "") + "。")
    women_suffrage = (women_law == "law_womens_suffrage")
    if women_law:
        w_zh = loc.get(women_law, _journal.law_zh(women_law))
        w_note = "妇女依法享有选举权" if women_suffrage else "妇女依法尚无选举权"
        lead.append(f"妇女权利法律为{w_zh}（{w_note}）。")
    extra_laws = []
    for lk, lbl in ((speech_law, "言论与集会法"), (sec_law, "内务安全法")):
        if lk:
            lz = loc.get(lk, _journal.law_zh(lk))
            cl = const_corpus.get(lk)
            extra_laws.append(f"{lbl}为{lz}" + (f"（{cl.rstrip('。')}）" if cl else ""))
    if extra_laws:
        lead.append("；".join(extra_laws) + "。")
    # 两院称谓与席位
    try:
        ch_names = _journal.chamber_names(snap)
        if ch_names and (ch_names.get("lower") or ch_names.get("upper")):
            ch_bits = []
            if ch_names.get("upper"):
                us = snap.get("upper_house_seats")
                ch_bits.append(f"{ch_names['upper']}" + (f"（约{us}席）" if us else ""))
            if ch_names.get("lower") and _journal.has_elections(snap):
                ls = snap.get("legislature_seats")
                ch_bits.append(f"{ch_names['lower']}" + (f"（约{ls}席）" if ls else ""))
            if ch_bits:
                lead.append("代议机构：" + "与".join(ch_bits) + "。")
    except Exception:
        pass
    # 文化圈官署/舆论机构风味
    try:
        import style as _st_mod
        _sp = _st_mod.style_sphere_from_data(snap)
        _gc = _st_mod.govt_category(snap)
        _src_lbl = _journal.section_source_label(
            snap, {"sphere": _sp, "govt_category": _gc}, "politics",
            year=snap.get("year"))
        if _src_lbl:
            lead.append(f"政情公报口径：{ _src_lbl }。")
    except Exception:
        pass
    # 选举周期、政党格局与执政/在野领袖
    el_parties = el.get("parties") or []
    if el_parties:
        last_d = _journal._v3_date_zh(el.get("last_election")) if el.get("last_election") else ""
        next_d = _journal._v3_date_zh(el.get("next_election")) if el.get("next_election") else ""
        camp_txt = "当前正值大选竞选期，" if el.get("campaign_period") else ""
        el_head = f"选举周期：{camp_txt}"
        t_bits = []
        if last_d:
            t_bits.append(f"上届大选于{last_d}举行")
        if next_d:
            t_bits.append(f"下届大选定于{next_d}")
        if t_bits:
            lead.append(el_head + "，".join(t_bits) + "。")
        gov_defs = {g.get("definition") for g in igs if g.get("in_government")}
        p_descs = []
        for p in el_parties[:4]:
            mems = p.get("members") or []
            in_gov = any(m in gov_defs for m in mems)
            tag_g = "执政" if in_gov else "在野"
            mom = p.get("momentum")
            mom_s = f"，竞选势头{mom:.2f}" if isinstance(mom, (int, float)) else ""
            p_descs.append(f"{p.get('name')}（{tag_g}，得票{p.get('vote_pct')}%{mom_s}）")
        lead.append("参选政党格局：" + "；".join(p_descs) + "。")
    gov_igs = [g for g in igs if g.get("in_government") and g.get("leader_name")]
    opp_igs = [g for g in igs if not g.get("in_government") and g.get("leader_name")]
    ldr_bits = []
    if gov_igs:
        g0 = gov_igs[0]
        g0_ig = (_journal.IG_NAMES.get(g0.get("definition"))
                 or _journal.IG_NAMES.get(g0.get("name"))
                 or loc.get(g0.get("name"), g0.get("name")))
        ldr_bits.append(
            f"执政集团代表{g0['leader_name']}（{g0_ig}，"
            f"{g0.get('leader_ideology') or '温和'}，势力约{g0.get('clout_pct')}%）")
    if opp_igs:
        o0 = opp_igs[0]
        o0_ig = (_journal.IG_NAMES.get(o0.get("definition"))
                 or _journal.IG_NAMES.get(o0.get("name"))
                 or loc.get(o0.get("name"), o0.get("name")))
        ldr_bits.append(
            f"在野集团代表{o0['leader_name']}（{o0_ig}，"
            f"{o0.get('leader_ideology') or '温和'}，势力约{o0.get('clout_pct')}%）")
    if ldr_bits:
        lead.append("庙堂党争人物：" + "；".join(ldr_bits) + "。")
    amends = [a.get("name") for a in (snap.get("active_amendments") or []) if a.get("name")]
    if amends:
        lead.append("现行宪法附则：" + "、".join(amends[:3]) + "。")

    # ---------- 2. gate: 选民门槛与族群政力卡 ----------
    gate = [f"记者本次探访{st_zh}。"]
    if evs["eligible_people"] is not None and evs["participants"]:
        _g = (f"该州政治活跃人口约{format(evs['participants'], ',')}人，"
              f"其中合格选民约{format(evs['eligible_people'], ',')}人"
              f"（占政治活跃人口{evs['pct_of_participants']}%")
        if evs["pct_of_total"] is not None:
            _g += f"，占全州总人口约{evs['pct_of_total']}%"
        _g += "）。"
        gate.append(_g)
    elif evs["eligible_people"] is not None:
        gate.append(f"该州合格选民约{format(evs['eligible_people'], ',')}人。")
    elif evs["participants"] is not None:
        gate.append(f"该州政治活跃人口约{format(evs['participants'], ',')}人。")
    if evs["fully_accepted_pct"] is not None:
        fa_line = f"全州完全接纳人口占比约{evs['fully_accepted_pct']}%"
        sb = evs.get("fully_accepted_by_strata") or {}
        sb_bits = []
        for sk, slbl in (("population_lower_strata", "下层"),
                         ("population_middle_strata", "中层"),
                         ("population_upper_strata", "上层")):
            if sk in sb:
                sb_bits.append(f"{slbl}{sb[sk]}%")
        if sb_bits:
            fa_line += f"（分阶层：{'、'.join(sb_bits)}）"
        gate.append(fa_line + "。")
    lit_pct, unemp_pct = _crime_state_stats(pops, sid)
    _band_n, rad_pct = _crime_turmoil_band(sobj)
    st_bits = []
    if lit_pct is not None:
        st_bits.append(f"识字率约{lit_pct:.0f}%")
    if unemp_pct is not None and unemp_pct >= 0.5:
        st_bits.append(f"失业率约{unemp_pct:.1f}%")
    if rad_pct >= 0.5:
        st_bits.append(f"激进派占比约{rad_pct:.1f}%")
    if st_bits:
        gate.append("当地社会底色：" + "，".join(st_bits) + "。")
    gate.extend(_state_pol_str_contrast(sobj, loc))

    # ---------- 3. ballot: 投票站双人对照卡 (4 模式自动分流) ----------
    sps = state_pops.get(sid) or []
    ballot = [f"记者本次探访{st_zh}。"]
    contrast_mode = "party_clash"
    if sps:
        evals = []
        for pid, o in sps:
            ok, reason = _pool_vote_verdict(
                o, dop, citizenship, church=church,
                state_religion=snap.get("religion"),
                incorporation=incorp)
            ig_inf = _pop_ig_party_info(o, ig_slots, igs)
            evals.append((pid, o, ok, reason, ig_inf))
        elig_pool = [e for e in evals if e[2]]
        inelig_pool = [e for e in evals if not e[2]]

        def _describe_voter_card(tag_lbl, item, include_flavor=False):
            pid, o, ok, reason, ig_inf = item
            out_l = [f"【{tag_lbl}】" + _pool_pop_text(pid, o, ctx, loc, unit=unit, snap=snap)]
            wp = o.get("workplace")
            if wp is not None and wp in bobjs:
                try:
                    hub = _hub_name_for(sobj, _hub_for_building(bmap.get(wp))) if bmap.get(wp) else None
                    out_l.append("工作场所：" + _pool_building_text(
                        melted, ctx, cid, wp, bobjs[wp], loc, gm, pops=pops, place=hub))
                except Exception:
                    pass
            if ig_inf:
                p_txt = f"（归属{ig_inf['party_zh']}，{'执政阵营' if ig_inf['in_government'] else '在野阵营'}）" if ig_inf.get("party_zh") else f"（{'执政集团' if ig_inf['in_government'] else '在野集团'}）"
                pct_s = f"约{ig_inf['pct']}%" if ig_inf.get("pct") else ""
                out_l.append(f"政治倾向：主要支持{ig_inf['ig_name']}{pct_s}{p_txt}。")
            if include_flavor:
                out_l.extend(_pool_consumption_basket_lines(
                    snap, ctx, o, unit, f"{snap.get('year')}|{cid}|voting|{pid}",
                    flavor=True))
            out_l.extend(_pool_investment_lines(snap, st_zh, o, "mag_voting"))
            out_l.append(f"资格判定：{reason}。")
            return out_l

        primary = None
        secondary = None
        if dop == "law_single_party_state":
            contrast_mode = "single_party"
            officials = [e for e in evals if e[1].get("type") in ("bureaucrats", "officers", "clerks")]
            grassroots = [e for e in evals if e[1].get("type") in ("laborers", "farmers", "peasants", "machinists")]
            primary = rnd.choice(officials or elig_pool or evals)
            sec_cands = [e for e in (grassroots or evals) if e[0] != primary[0]]
            secondary = rnd.choice(sec_cands) if sec_cands else None
        elif elig_pool and inelig_pool:
            contrast_mode = "gate_split"
            primary = rnd.choice(elig_pool)
            # 优先挑劳动力较大的无票群体作鲜明对照
            inelig_sorted = sorted(inelig_pool, key=lambda e: -(e[1].get("workforce") or 0))
            secondary = rnd.choice(inelig_sorted[:min(5, len(inelig_sorted))])
        elif (dop in ("law_universal_suffrage", "law_labour_suffrage")
              and not women_suffrage and elig_pool
              and (rnd.random() < 0.5 or not any(e[4] and not e[4]["in_government"] for e in elig_pool))):
            contrast_mode = "gender_gap"
            primary = rnd.choice(elig_pool)
            mid_up = [e for e in elig_pool if e[0] != primary[0]
                      and _pool_pop_class(e[1]) in ("middle_class", "upper_class")]
            sec_cands = mid_up or [e for e in elig_pool if e[0] != primary[0]]
            secondary = rnd.choice(sec_cands) if sec_cands else None
        elif elig_pool:
            gov_v = [e for e in elig_pool if e[4] and e[4]["in_government"]]
            opp_v = [e for e in elig_pool if e[4] and not e[4]["in_government"]]
            if gov_v and opp_v:
                contrast_mode = "party_clash"
                primary = rnd.choice(gov_v)
                secondary = rnd.choice(opp_v)
            else:
                contrast_mode = "party_clash"
                primary = rnd.choice(elig_pool)
                sec_cands = [e for e in elig_pool if e[0] != primary[0]]
                secondary = rnd.choice(sec_cands) if sec_cands else None
        else:
            contrast_mode = "gate_split"
            primary = rnd.choice(evals)
            sec_cands = [e for e in evals if e[0] != primary[0]]
            secondary = rnd.choice(sec_cands) if sec_cands else None

        p_ck = culture_id_to_key(primary[1].get("culture"))
        s_ck = culture_id_to_key(secondary[1].get("culture")) if secondary else None
        roles = []
        genders = {}
        if contrast_mode == "gender_gap":
            r1, r2 = "男性选民", "同城女性居民"
            roles = [(r1, p_ck)] + ([(r2, s_ck)] if secondary else [])
            genders = {r1: "male", r2: "female"}
            ballot.extend(_describe_voter_card(r1, primary, include_flavor=True))
            if secondary:
                w_zh = loc.get(women_law, _journal.law_zh(women_law)) if women_law else "现行妇女法"
                ballot.append(
                    f"【{r2}】" + _pool_pop_text(secondary[0], secondary[1], ctx, loc, unit=unit, snap=snap)
                    + f"现行{w_zh}下妇女尚未获授选举权，她可旁听演讲或参与家产经营，投票日只能立于票站门外。")
        else:
            r1 = "进站选民" if primary[2] else "受访居民"
            roles = [(r1, p_ck)]
            if not women_suffrage and primary[2]:
                genders[r1] = "male"
            ballot.extend(_describe_voter_card(r1, primary, include_flavor=True))
            if secondary:
                if contrast_mode == "gate_split":
                    r2 = "门外居民" if not secondary[2] else "同城选民"
                elif contrast_mode == "party_clash":
                    r2 = "在野阵营选民"
                else:
                    r2 = "基层选民"
                roles.append((r2, s_ck))
                if not women_suffrage and secondary[2]:
                    genders[r2] = "male"
                ballot.extend(_describe_voter_card(r2, secondary, include_flavor=False))
        _blk = person_names_block(
            f"{snap.get('year')}|{cid}|voting", roles,
            female_pct=women_law_female_pct(women_law),
            genders=genders or None)
        if _blk:
            ballot.append(_blk)
    else:
        ballot.append("（该州居民记录较简。）")

    # ---------- 4. future: 选潮与立法前瞻卡 ----------
    future = [f"记者本次探访{st_zh}。"]
    if el.get("next_election"):
        nd = _journal._v3_date_zh(el["next_election"])
        if el.get("campaign_period"):
            future.append(f"大选竞选期正在全境铺开，投票日定于{nd}。")
        else:
            future.append(f"下届大选定于{nd}。")
    if el_parties:
        moms = [(p.get("momentum"), p.get("name")) for p in el_parties
                if isinstance(p.get("momentum"), (int, float))]
        if len(moms) >= 2:
            moms.sort(reverse=True)
            future.append(
                f"各党势头对照：{moms[0][1]}势头占先（{moms[0][0]:.2f}），"
                f"{moms[-1][1]}相对承压（{moms[-1][0]:.2f}）。")
    # 优先挑选与选举/平权/女权/公民权/政教/言论相关的政治运动
    movs = snap.get("political_movements") or []
    _VOTE_MOV_KEYS = ("liberal", "radical", "feminist", "labor", "socialist",
                      "cultural", "religious", "royalist", "republican", "fascist")
    picked_mov = None
    for mv in movs:
        mk = str(mv.get("type") or mv.get("name") or "").lower()
        if any(k in mk for k in _VOTE_MOV_KEYS):
            picked_mov = mv
            break
    if picked_mov is None and movs:
        picked_mov = movs[0]
    if picked_mov:
        import movement_slogans as _ms
        _v_extras = []
        _vg = _ms.describe_govt_stance(picked_mov, snap.get("active_laws"), include_means=False)
        if _vg:
            _v_extras.append(_vg)
        _vy = _ms.describe_movement_yoy(picked_mov)
        if _vy:
            _v_extras.append(_vy)
        _vt = _ms.describe_movement_tension(picked_mov)
        if _vt:
            _v_extras.append(_vt)
        future.append(
            f"核心政治运动：{_movement_phrase(picked_mov)}，大众支持率"
            f"{round(picked_mov.get('popular_pct') or 0, 1)}%"
            + ("；" + "，".join(_v_extras) if _v_extras else "") + "。")
        _vldr = _ms.describe_movement_leaders(picked_mov)
        if _vldr:
            future.append(_vldr.rstrip("。") + "。")
        _vevs = _ms.format_movement_events(picked_mov, limit=2)
        if _vevs:
            future.append(f"近期动态：{_vevs[0]}。")
        _vsl = _format_movement_slogan_line(
            picked_mov, snap, max_count=2, seed_tag=f"voting|{sid}")
        if _vsl:
            future.append(_vsl)
    if dop == "law_single_party_state":
        pname = _player_legal_party_name(melted, cid, loc)
        if pname:
            future.append(f"现行一党制下，唯一合法政党为{pname}。")
    if snap.get("laws_in_progress"):
        lp_bits = []
        for x in snap["laws_in_progress"][:3]:
            lnm = str(loc.get(x.get("law"), _journal.law_zh(x.get("law"))))
            rep = x.get("replace_law")
            rep_s = f"（拟替代{loc.get(rep, _journal.law_zh(rep))}）" if rep else ""
            ph_s = f"，现处{x['phase_zh']}阶段" if x.get("phase_zh") else ""
            lp_bits.append(f"{lnm}{rep_s}{ph_s}")
        future.append("立法进行中：" + "；".join(lp_bits) + "。")
    if len(future) <= 1:
        future.append("各党正围绕下届议席与民意动向暗自蓄势。")

    _fl = _pool_flavor_lines(melted, ctx, snap, country, None, pops, None, [sid])
    return {
        "sections": {
            "lead": "\n".join(lead),
            "gate": "\n".join(gate),
            "ballot": "\n".join(ballot),
            "future": "\n".join(future),
        },
        "state_flavor": {
            "lead": _fl,
            "gate": _fl,
        },
        "focus_state": st_zh,
        "contrast_mode": contrast_mode,
        "campaign_period": bool(el.get("campaign_period")),
    }


def _pool_price_data(melted, snap, ctx, rnd, country, cid, data):
    """餐桌上的价格: 市价涨落 + 一户人家的餐桌账本。"""
    if country is None:
        return None
    loc = _load_loc_all()
    gm = build_goods_map()
    order, zh, cost = gm["order"], gm["zh"], gm["cost"]
    prices = _market_price_map(melted, country) or {}
    rows = []
    for gid, p in prices.items():
        key = order[gid] if 0 <= gid < len(order) else None
        if not key or key not in zh:
            continue
        c = cost.get(key)
        if not isinstance(c, (int, float)) or c <= 0:
            continue
        rows.append({"key": key, "zh": zh[key], "gid": gid, "price": p,
                     "cost": c, "ratio": p / c})
    if not rows:
        return None
    # 只保留市价与基准价有实际差异的商品, 避免默认价(未交易)混入榜单
    rows_dev = [r for r in rows if abs(r["ratio"] - 1) > 1e-6]
    if rows_dev:
        rows = rows_dev
    # 价格下限守卫: 市价贴近游戏价格下限 (ratio ≤ 0.3, V3 市价区间下限为
    # 0.25×基准价) 的商品视为未形成有效市价 (典型: 新商品产能过剩触底, 如
    # 1880 年 aeroplanes 市价 20 镑 = 基准价 80 的 25%), 与「未交易」同类,
    # 剔除出榜单——避免「一架飞机才66比索」式失真读数, 也消除未交易→触底
    # 产生的虚假同比 (上年 80 未交易 → 本年 20 → 假「下跌75%」)。
    rows_floor = [r for r in rows if r["ratio"] > 0.3]
    if rows_floor:
        rows = rows_floor
    # 较上年市价: 供「上涨/下跌最明显」排行与市场段同比 (快照附加层缓存)。
    # 无上年数据 (首年) 时改报「市价最高/最低」, 不写涨跌幅度, 避免凭空断言。
    prev_gp = snap.get("_prev_goods_prices") or {}
    have_prev = any(isinstance(prev_gp.get(str(r["gid"])), (int, float))
                    for r in rows)

    def _yoy_pct(r):
        pv = prev_gp.get(str(r["gid"]))
        if isinstance(pv, (int, float)) and pv > 0 \
                and isinstance(r["price"], (int, float)):
            c0 = cost.get(r["key"])
            # 同比守卫: 上年市价为基准价 (未交易, 价格报告显示默认价) 时不报
            # 涨跌幅度, 防止「未交易→已交易」的虚假同比。
            if isinstance(c0, (int, float)) and c0 > 0 and abs(pv - c0) < 1e-6:
                return None
            return (r["price"] - pv) / pv
        return None

    def _yoy_txt(r):
        """商品较上年涨落文本; 无上年数据返回空串。"""
        y = _yoy_pct(r)
        if y is None:
            return ""
        if abs(y) < 1e-9:
            return "，与上年基本持平"
        return f"，较上年{'上涨' if y > 0 else '下跌'}约{abs(y) * 100:.0f}%"

    def _fm_unit_price(r):
        """市价行: 每显示单位市价 + 量词 (动态量词体系, 与报纸访谈同口径)。
        每游戏单位市价 ÷ ppu → 每显示单位市价 (谷物→每千克、轻武器→每支、
        飞机→每架), 模型与读者由此直接拿到单件价格; 无有效量词 (单位) 时
        退回整单位写法。与货架板块共用 _fm_goods_unit_price 同一实现。"""
        t = _fm_goods_unit_price(snap, r["key"], r["price"])
        return t if t.startswith("每") else f"市价{t}"

    lead = []
    if have_prev:
        up = sorted(rows, key=lambda r: -(_yoy_pct(r) if _yoy_pct(r) is not None else -1e9))[:3]
        down = sorted(rows, key=lambda r: (_yoy_pct(r) if _yoy_pct(r) is not None else 1e9))[:3]
        lead.append("本年度市场物价涨落：")
        lead.append("上涨最明显：" + "、".join(
            f"{r['zh']}（{_fm_unit_price(r)}{_yoy_txt(r)}）"
            for r in up) + "。")
        lead.append("下跌最明显：" + "、".join(
            f"{r['zh']}（{_fm_unit_price(r)}{_yoy_txt(r)}）"
            for r in down) + "。")
    else:
        hi = sorted(rows, key=lambda r: -(r["price"] if isinstance(r["price"], (int, float)) else 0))[:3]
        lo = sorted(rows, key=lambda r: r["price"] if isinstance(r["price"], (int, float)) else float("inf"))[:3]
        lead.append("本年度市场物价：")
        lead.append("市价最高：" + "、".join(
            f"{r['zh']}（{_fm_unit_price(r)}）" for r in hi) + "。")
        lead.append("市价最低：" + "、".join(
            f"{r['zh']}（{_fm_unit_price(r)}）" for r in lo) + "。")
    state_ids = _pool_state_ids(snap)
    pops = ctx.player_pops(state_ids)
    states = snap.get("states") or []
    locs = {p.get("location") for p in pops.values()}
    cand = [s for s in states if s.get("id") in locs]
    st = rnd.choice(cand) if cand else (states[0] if states else {})
    sid = st.get("id")
    st_zh = ctx.state_zh(sid) or st.get("name") or "未知州"
    household = [f"记者本次探访{st_zh}的一户普通人家。"]
    # 平均月薪: 复用 crime 板块口径 (ΣPOP周收入 / Σ劳动力, 再折算月),
    # 不用原生 pop_statistics.wage (游戏内部量级, 与物价/叙事货币不在一个尺度)。
    _state_avg_w = _crime_state_avg_weekly_income(pops, sid)
    wage = (_state_avg_w * 52 / 12
            if _state_avg_w is not None else None)
    unit = currency_unit(country_obj=country)
    if wage is not None:
        household.append(f"该州劳动力人均月薪约{_fm_pounds(snap, wage)}。")
    state_pool = {pid: o for pid, o in pops.items()
                  if o.get("location") == sid}
    lows = (_pool_pick_pops(state_pool, classes=("lower_class",), n=1, rnd=rnd)
            or _pool_pick_pops(pops, classes=("lower_class",), n=1, rnd=rnd))
    if lows:
        pid, o = lows[0]
        household.append("受访主妇一家：" + _pool_pop_text(
            pid, o, ctx, loc, unit=unit, snap=snap))
        _lab = _labor_union_line(melted, cid, loc)
        if _lab:
            household.append(_lab)
        hh_ck = (culture_id_to_key(o.get("culture"))
                 if o.get("culture") is not None else None)
        _blk = person_names_block(f"{snap.get('year')}|{cid}|price",
                                  [("受访主妇", hh_ck)],
                                  female_pct=women_law_female_pct(snap.get("women_law")),
                                  genders={"受访主妇": "female"})
        if _blk:
            household.append(_blk)
        # 消费画像: pop_needs 一律按「被抽中 pop 实际所在州」取 (2026-08-27 修复:
        # 旧代码用样本州 sid 按 pop 文化查, 样本州与被抽中 pop 所在州不一致时
        # (如样本州关东/四国、pop 在虾夷的阿伊努劳工) 查不到 → 画像/恩格尔/
        # 篮子静默缺失), 样本州无该文化时回退样本州兜底。
        pop_sid = o.get("location")
        sobj = ctx.state_object(pop_sid) if pop_sid is not None else None
        pn = (sobj or {}).get("pop_needs") or {}
        entry = None
        prof = None
        if isinstance(pn, dict):
            entry = pn.get(str(o.get("culture"))) or pn.get(o.get("culture"))
        if not entry and sid != pop_sid:
            sobj = ctx.state_object(sid)
            pn = (sobj or {}).get("pop_needs") or {}
            if isinstance(pn, dict):
                entry = pn.get(str(o.get("culture"))) or pn.get(o.get("culture"))
        if entry:
            try:
                prof = _consumption_profile(entry, o.get("previous_quality_of_life"))
                if prof and prof.get("goods"):
                    household.append("家庭消费画像：" + "、".join(
                        _journal._consumption_goods_name(g.get("name"))
                        for g in prof["goods"][:10]) + "。")
                if prof and prof.get("engel") is not None:
                    household.append(f"恩格尔系数约{prof['engel']}%。")
                # 将本年涨幅榜/高溢价商品与该户篮子求交集，定向标出灶头痛点
                if prof and prof.get("goods"):
                    hh_keys = {g.get("key") for g in prof["goods"] if g.get("key")}
                    hits = []
                    for r in (up if have_prev else hi):
                        if r.get("key") in hh_keys:
                            yp = _yoy_pct(r) if have_prev else None
                            if yp is not None and yp > 0:
                                hits.append(f"{r['zh']}（本年涨价约{yp:.0f}%）")
                            elif not have_prev:
                                hits.append(f"{r['zh']}（市价居高）")
                    if hits:
                        household.append(
                            "其中该户常买的" + "、".join(hits[:2])
                            + "直接推高灶头开销。"
                        )
            except Exception:
                pass
        # 家庭分项账本 (与人群采访同口径): 抽出该下层人群的月人均收支率,
        # 按代表家庭构成 (户主+配偶+子女) 折算成分项月收入/支出/结余。
        try:
            _fi = {
                "budget_rates": _pop_budget_rates(
                    o.get("weekly_budget") or [], o.get("workforce"),
                    o.get("dependents")),
                "children_count": _family_children_count(random.Random(
                    f"{snap.get('year')}|{cid}|price|family")),
                "wife_works": snap.get("women_law") in (
                    "law_women_in_the_workplace", "law_womens_suffrage"),
                "sol": o.get("previous_quality_of_life"),
                "wealth": o.get("wealth"),
                "social_class": _pool_pop_class(o),
                "consumption_goods": (prof.get("goods") if prof else []),
            }
            # 方案D2: 下层阶级不显示分红/投资收入
            if _fi.get("social_class") == "lower_class":
                _fi["budget_rates"]["dividends"] = 0.0
            _fx = _fx_rate(snap, unit)
            _bl = _journal._family_budget_lines(
                _fi, unit, _fx, laws=snap.get("active_laws"))
            household.extend(_bl)
            household.extend(_journal._household_tension_lines(_fi, unit, _fx))
        except Exception:
            pass
        # 每月消费篮子 (与报纸民生访谈同口径): 主要消费商品月消费量 +
        # 每显示单位市价 (谷物每月约X千克、每千克约X分…), 使餐桌账本与
        # 人群采访完全一致。
        if prof and prof.get("goods"):
            household.extend(_pool_consumption_basket_lines(
                snap, ctx, o, unit,
                f"{snap.get('year')}|{cid}|price|household",
                prices=prices, gm=gm, flavor=True))
        household.extend(_pool_investment_lines(snap, st_zh, o, "mag_price"))
    market = ["本刊关注的几件商品与市价："]
    for r in rows[:5]:
        market.append(f"- {r['zh']}：{_fm_unit_price(r)}{_yoy_txt(r)}")
    street = ["街市与生计现场素材："]
    if wage is not None:
        street.append(f"{st_zh}劳动力人均月薪约{_fm_pounds(snap, wage)}，"
                      "可作家庭支出参照。")
    hh_pid = lows[0][0] if lows else None
    hh_ck = (culture_id_to_key(lows[0][1].get("culture"))
             if lows and lows[0][1].get("culture") is not None else None)
    st_pool = state_pool or pops
    shop_cand = [
        (pid, obj) for pid, obj in sorted(st_pool.items())
        if obj.get("type") in ("shopkeepers", "clerks") and pid != hh_pid
    ] or [
        (pid, obj) for pid, obj in sorted(pops.items())
        if obj.get("type") in ("shopkeepers", "clerks") and pid != hh_pid
    ]
    buyer_cand = [
        (pid, obj) for pid, obj in sorted(st_pool.items())
        if _pool_pop_class(obj) == "lower_class" and pid != hh_pid
    ] or [
        (pid, obj) for pid, obj in sorted(pops.items())
        if _pool_pop_class(obj) == "lower_class" and pid != hh_pid
    ]
    street_roles = []
    if shop_cand:
        sp_pid, sp_obj = rnd.choice(shop_cand[:8])
        street.append(
            "街面铺户代表（小店主/账房）："
            + _pool_pop_text(sp_pid, sp_obj, ctx, loc, unit=unit, snap=snap)
        )
        sp_ck = (culture_id_to_key(sp_obj.get("culture"))
                 if sp_obj.get("culture") is not None else hh_ck)
        street_roles.append(("街面小铺掌柜", sp_ck))
    if buyer_cand:
        by_pid, by_obj = rnd.choice(buyer_cand[:8])
        street.append(
            "街市买主代表（普通劳工）："
            + _pool_pop_text(by_pid, by_obj, ctx, loc, unit=unit, snap=snap)
        )
        by_ck = (culture_id_to_key(by_obj.get("culture"))
                 if by_obj.get("culture") is not None else hh_ck)
        street_roles.append(("街市劳工买主", by_ck))
    if not street_roles:
        street_roles.append(("街市百姓代表", hh_ck))
    _blk = person_names_block(f"{snap.get('year')}|{cid}|price",
                              street_roles,
                              female_pct=women_law_female_pct(snap.get("women_law")))
    if _blk:
        street.append(_blk)
    _fl = _pool_flavor_lines(melted, ctx, snap, country, prices, pops, None, [sid])
    return {"sections": {
        "lead": "\n".join(lead),
        "household": "\n".join(household),
        "market": "\n".join(market),
        "street": "\n".join(street),
    }, "state_flavor": {
        "lead": _fl,
    }}


def _pool_letters_data(melted, snap, ctx, rnd, country, cid, data):
    """海外来信: 未并入本土的海外属地 + 本土首都对照。"""
    loc = _load_loc_all()
    unit = currency_unit(country_obj=country)
    state_ids = _pool_state_ids(snap)
    states = snap.get("states") or []
    pops = ctx.player_pops(state_ids)
    state_pops = {}
    for pid, obj in pops.items():
        if not _pool_workforce_ok(obj):
            continue
        state_pops.setdefault(obj.get("location"), []).append((pid, obj))
    colonies = []
    for s in states:
        sid = s.get("id")
        sobj = ctx.state_object(sid) if sid is not None else None
        incorp = (sobj or {}).get("incorporation")
        if incorp is not None and incorp < 1 and state_pops.get(sid):
            colonies.append(s)
    if not colonies:
        return None
    st = rnd.choice(colonies)
    sid = st.get("id")
    st_zh = ctx.state_zh(sid) or st.get("name") or "未知州"
    sobj = ctx.state_object(sid)
    hs = _hub_names(sobj)
    lead = [
        f"海外属地：{st_zh}（尚未完全并入本土，"
        f"并入进度约{round(((sobj or {}).get('incorporation') or 0) * 100)}%）。",
    ]
    cap_hub = (_province_hub_types().get(sobj.get("capital"))
               if sobj and sobj.get("capital") is not None else None)
    local_cap = (_hub_name_for(sobj, cap_hub)
                 if cap_hub in HUB_ORDER
                 else (hs[0] if hs else None))
    if local_cap:
        lead.append(f"当地首府：{local_cap}。")
    if st.get("top_culture"):
        lead.append(f"当地主要文化：{st.get('top_culture')}。")
    harbor = []
    by_state, btype_map, objs = ctx.buildings_index(state_ids)
    gm = build_goods_map()
    in_state = [objs[b] for b in by_state.get(sid, []) if b in objs]
    port = next((o for o in in_state
                 if _hub_for_building(o.get("building")) == "port"), None)
    if port:
        bid = next(b for b, o in objs.items() if o is port)
        harbor.append("港口建筑：" + _pool_building_text(
            melted, ctx, cid, bid, port, loc, gm, pops=pops))
    traded = (sobj or {}).get("traded_goods") or []
    if traded:
        harbor.append("该州交易商品：" + "、".join(
            str(gm["zh"].get(k, k)) for k in traded[:8]) + "。")
    island = ["属地受访居民："]
    sps = state_pops.get(sid) or []
    isl_ck = None
    if sps:
        sampled = rnd.sample(sps, min(2, len(sps)))
        for pid, o in sampled:
            island.append("- " + _pool_pop_text(pid, o, ctx, loc,
                                                unit=unit, snap=snap))
            island.extend(_pool_consumption_basket_lines(
                snap, ctx, o, unit, f"{snap.get('year')}|{cid}|letters|island",
                flavor=True))
        if sampled and sampled[0][1].get("culture") is not None:
            isl_ck = culture_id_to_key(sampled[0][1].get("culture"))
    else:
        island.append("（属地居民记录较简。）")
    _blk = person_names_block(f"{snap.get('year')}|{cid}|letters",
                              [("海外写信人", isl_ck)],
                              female_pct=women_law_female_pct(snap.get("women_law")))
    if _blk:
        island.append(_blk)
    home = [f"本土故乡：首都{snap.get('capital') or '未知'}。"]
    cap_pops = [(pid, o) for pid, o in pops.items()
                if o.get("location") == snap.get("capital_id")
                and _pool_workforce_ok(o)]
    home_ck = None
    if cap_pops:
        home.append("本土受访家庭：" + _pool_pop_text(
            cap_pops[0][0], cap_pops[0][1], ctx, loc, unit=unit, snap=snap))
        home.extend(_pool_consumption_basket_lines(
            snap, ctx, cap_pops[0][1], unit,
            f"{snap.get('year')}|{cid}|letters|home", flavor=True))
        if cap_pops[0][1].get("culture") is not None:
            home_ck = culture_id_to_key(cap_pops[0][1].get("culture"))
    _blk = person_names_block(f"{snap.get('year')}|{cid}|letters",
                              [("故乡回信人", home_ck)],
                              female_pct=women_law_female_pct(snap.get("women_law")))
    if _blk:
        home.append(_blk)
    _fl = _pool_flavor_lines(melted, ctx, snap, country, None, pops, None, [sid])
    _home_fl = _pool_flavor_lines(melted, ctx, snap, country, None, pops, None,
                                  [snap.get("capital_id")])
    return {"sections": {
        "lead": "\n".join(lead),
        "harbor": "\n".join(harbor) if harbor else "（该属地港口数据不足。）",
        "island": "\n".join(island),
        "home": "\n".join(home),
    }, "state_flavor": {
        "lead": _fl, "home": _home_fl,
    }}


# ---------------------------------------------------------------------------
# 罪案与法网: 每期一桩案件 (受害者/犯罪嫌疑人/证人 3 POP) + 法律与机构
# ---------------------------------------------------------------------------

CRIME_TYPES = (
    "murder", "arson", "assault", "blackmail", "robbery", "theft",
    "kidnapping", "terrorism",
    # 方案B扩充 (2026-08-19): 智识/经济/习俗/军事类新罪种
    "counterfeiting", "smuggling", "embezzlement", "famine_theft",
    "piracy", "lynching", "heresy", "desertion",
    "grave_robbery", "marriage_fraud", "forgery",
)
CRIME_TYPE_ZH = {
    "murder": "凶杀",
    "arson": "纵火",
    "assault": "故意伤害",
    "blackmail": "勒索",
    "robbery": "抢劫",
    "theft": "盗窃",
    "kidnapping": "绑架",
    "terrorism": "恐怖主义（激进派）",
    "counterfeiting": "伪造货币",
    "smuggling": "走私",
    "embezzlement": "官仓贪腐",
    "famine_theft": "饥年盗粮",
    "piracy": "海盗劫掠",
    "lynching": "私刑（宗族公议）",
    "heresy": "异端审判",
    "desertion": "逃兵军纪案",
    "grave_robbery": "坟场盗掘",
    "marriage_fraud": "骗婚",
    "forgery": "伪造文书",
}
CRIME_SCENES_ZH = ("受害者工作建筑内", "路上", "受害者家中")

# 案件类型 → 案发现场池 (普通案也按类型给场景, 避免每期三个场景轮换重复)
CRIME_SCENES_BY_TYPE = {
    "murder": ("受害者工作建筑内", "路上", "受害者家中"),
    "arson": ("受害者工作建筑内", "仓库", "街巷"),
    "assault": ("路上", "市集", "酒馆门前"),
    "blackmail": ("衙门", "商铺", "家中"),
    "robbery": ("路上", "商铺", "银号门前"),
    "theft": ("商铺", "库房", "家中"),
    "kidnapping": ("路上", "城外", "宅邸门前"),
    "terrorism": ("官署门前", "市集", "车站"),
    "counterfeiting": ("钱庄", "银号", "印刷作坊"),
    "smuggling": ("港埠", "夜船", "岸边仓库"),
    "embezzlement": ("衙署", "库房", "账房"),
    "famine_theft": ("粮仓", "夜路", "田间"),
    "piracy": ("港外海面", "商船甲板", "港湾"),
    "lynching": ("村口", "祠堂", "荒郊"),
    "heresy": ("教堂", "教会堂", "刑场"),
    "desertion": ("兵营", "驿路", "关卡"),
    "grave_robbery": ("坟场", "停柩房", "义冢"),
    "marriage_fraud": ("旅店", "宅邸", "茶楼"),
    "forgery": ("衙门", "票号", "书铺"),
}

# 恐怖主义细分 (方案B.1): 按数据门槛自上而下尝试 (刺杀要员 > 炸弹袭击 >
# 冲击政府机构 > 政治绑架 > 街头骚乱), 全部不满足时退化为普通恐怖主义。
CRIME_TERROR_SUBTYPES = (
    "assassination", "bomb", "gov_building", "political_kidnapping", "riot",
)
CRIME_TERROR_SUBTYPE_ZH = {
    "assassination": "刺杀要员",
    "bomb": "炸弹袭击",
    "gov_building": "冲击政府机构",
    "political_kidnapping": "政治绑架",
    "riot": "街头骚乱",
}
CRIME_TERROR_SCENES = {
    "assassination": ("要员府邸门前", "官署门前", "校场", "赴宴途中"),
    "bomb": ("车站", "市集", "官署门前", "教堂前"),
    "gov_building": ("官署门前", "衙门内", "府库前"),
    "political_kidnapping": ("途中", "宅邸", "城外"),
    "riot": ("街市", "官署前", "城门口"),
}

# 非暴力罪种: 正文不得写流血/死亡, 判决亦无极刑资格
CRIME_NONVIOLENT = frozenset((
    "theft", "blackmail", "counterfeiting", "smuggling", "embezzlement",
    "famine_theft", "marriage_fraud", "forgery", "grave_robbery",
))
# 致死/涉尸罪种: 仅这些案型 (或刺杀/炸弹恐袭) 才走验尸/仵作口径
CRIME_FATAL_TYPES = frozenset((
    "murder", "lynching", "serial_murder", "poison_series", "dismemberment",
))
CRIME_CORPSE_TYPES = CRIME_FATAL_TYPES | frozenset((
    "grave_robbery", "body_snatching",
))


def _crime_is_fatal(crime_type, subtype=None):
    return (crime_type in CRIME_FATAL_TYPES
            or subtype in ("assassination", "bomb"))


def _crime_has_corpse(crime_type, subtype=None):
    return (crime_type in CRIME_CORPSE_TYPES
            or subtype in ("assassination", "bomb"))
# 传统罪种: 沿用「无动机不成案」的既有判定
CRIME_STANDARD_TYPES = frozenset((
    "murder", "arson", "assault", "blackmail", "robbery", "theft",
    "kidnapping",
))

# 商品 → (物证演绎, 在场证明地点): 方案A 证据卡静态表
_CRIME_GOOD_EVIDENCE = {
    "tobacco": ("烟斗与烟丝袋", "烟铺"),
    "liquor": ("酒坛与酒气", "酒馆"),
    "opium": ("烟枪与药铺方单", "烟馆药铺"),
    "tea": ("茶盏与茶渣", "茶馆"),
    "coffee": ("咖啡杯盏", "咖啡馆"),
    "wine": ("酒瓶与封蜡", "酒铺"),
    "fabric": ("布头与衣角纤维", "布庄"),
    "clothes": ("衣料纤维与当票", "成衣铺"),
    "luxury_clothes": ("华服衬里与衣庄票据", "高档衣庄"),
    "furniture": ("木屑与柜角", "木作铺"),
    "luxury_furniture": ("雕花家具残片", "木器行"),
    "wood": ("柴担与木屑", "柴市"),
    "paper": ("纸屑与书信残页", "文具铺"),
    "services": ("跑腿钱与号牌", "街市"),
    "transportation": ("车票与轿钱", "马车行"),
    "groceries": ("口粮袋与油渍", "饭铺"),
    "grain": ("粮袋与谷屑", "粮市"),
    "fish": ("鱼鳞与水渍", "鱼市"),
    "meat": ("肉案油渍", "肉铺"),
    "fruit": ("果皮与果篮", "果市"),
    "sugar": ("糖纸与糖渍", "杂货铺"),
    "porcelain": ("碎瓷与器底印", "古玩铺"),
    "glass": ("碎玻璃与瓶罐", "玻璃作坊"),
    "silk": ("丝线头", "绸缎庄"),
    "dye": ("染渍", "染坊"),
    "small_arms": ("枪管与弹壳", "铁匠铺"),
    "ammunition": ("火药与弹丸", "铁匠铺"),
    "explosives": ("炸药包与引信", "矿场"),
    "tools": ("撬棍与铁器", "铁匠铺"),
    "coal": ("煤灰与煤渣", "煤栈"),
    "fine_art": ("画框与画布", "画铺"),
}
# 签名商品排除的糊口基础品 (穷国画像同质化的主要来源)
_CRIME_BASIC_GOODS = frozenset(("wood", "clothes", "grain", "furniture"))

# 角色角色 → 中文职务 (刺杀/政治绑架候选要员)
_CRIME_ROLE_ZH = {
    "character_role_ruler": "当国君主",
    "character_role_heir": "王储",
    "character_role_ig_leader": "政党领袖",
    "character_role_general": "陆军将领",
    "character_role_admiral": "海军将领",
    "character_role_politician": "政界要员",
    "character_role_magnate": "权贵",
    "character_role_executive": "执事大臣",
    "character_role_agitator": "鼓动家",
    "character_role_emperor_of_japan": "幕府将军",
}
_CRIME_TARGET_ROLES = tuple(_CRIME_ROLE_ZH)
# 要员优先级: 数值越小越优先 (刺杀目标先取当权者)
_CRIME_CHAR_PRIORITY = {
    "character_role_ruler": 0,
    "character_role_heir": 1,
    "character_role_ig_leader": 2,
    "character_role_general": 3,
    "character_role_admiral": 3,
    "character_role_politician": 4,
    "character_role_magnate": 4,
    "character_role_executive": 4,
    "character_role_agitator": 5,
}

# 方案C 取数常量
_CRIME_TECH_FORENSICS = ("medical_degrees", "empiricism", "law_enforcement")
_CRIME_TECH_BANKING = ("banking", "currency_standards")
_CRIME_TECH_MEDIA = ("mass_communication", "electric_telegraph")
_CRIME_TECH_EXPLOSIVES = ("nitroglycerin", "dynamite")
_CRIME_STATE_RELIGION_LAWS = ("law_state_religion", "law_people_of_the_book")
_CRIME_TIMES = ("晨钟时分", "正午", "黄昏", "入夜", "子夜")
# 走私货物候选池 (高关税/违禁/奢侈品)
_CRIME_SMUGGLE_GOODS = frozenset((
    "opium", "tobacco", "liquor", "wine", "silk", "tea", "coffee",
    "sugar", "porcelain", "dye", "small_arms", "explosives",
))
_CRIME_INCOME_SLOT_NAMES = ("工资", "自给产出", "眷属收入", "福利救济",
                            "分红/投资", "杂项收入", "政府转移支付")
# 建筑类型关键词 → 产业风味 (案发州主导产业用)
_CRIME_INDUSTRY_FLAVOR = (
    ("textile", "纺织业"), ("clothing", "成衣业"), ("furniture", "木器业"),
    ("paper", "造纸业"), ("glass", "玻璃业"), ("porcelain", "瓷器业"),
    ("food", "食品加工业"), ("liquor", "酿酒业"), ("tobacco", "烟草业"),
    ("arms", "军械业"), ("explosives", "火药/炸药业"), ("sulfur", "硫磺业"),
    ("coal", "采煤业"), ("iron", "冶铁业"), ("steel", "炼钢业"),
    ("lead", "铅矿业"), ("tool", "工具业"), ("engine", "机械业"),
    ("ship", "造船业"), ("port", "港口航运"), ("railway", "铁路"),
    ("plantation", "种植园"), ("farm", "农牧业"), ("ranch", "畜牧业"),
    ("mine", "矿业"), ("logging", "林业"), ("university", "文教"),
    ("government_administration", "政务"), ("barrack", "军事"),
    ("conscription", "军事"), ("financial", "金融"), ("trade_center", "商贸"),
    ("urban_center", "城邑"), ("manor", "庄园"), ("subsistence", "自给农业"),
)

# 社会与法专版·大案: 独特类型 (以 19 世纪真实案件为素材, 平行世界规则:
# 只取结构特征, 生成文本不出现现实人物/地名/案件)
CRIME_BIG_TYPES = (
    "serial_murder", "poison_series", "body_snatching",
    "double_life", "dismemberment",
)
CRIME_BIG_TYPE_ZH = {
    "serial_murder": "连环杀人",
    "poison_series": "连环毒杀",
    "body_snatching": "可疑盗尸",
    "double_life": "双重生活",
    "dismemberment": "分尸弃尸",
}
# 大案类型 → 案发现场池 (独立于普通案的 CRIME_SCENES_ZH)
CRIME_BIG_SCENES_BY_TYPE = {
    "serial_murder": ("贫民街巷", "城墙根", "夜巷", "荒郊"),
    "poison_series": ("病榻", "家中", "药铺门前"),
    "body_snatching": ("坟场", "停柩房", "解剖室", "医学院"),
    "double_life": ("旅馆", "别宅", "教会堂"),
    "dismemberment": ("解剖室", "河渠", "谷仓地板下"),
}
# 大案类型 → 动机池 (骗保/私奔/丑闻/神秘学献祭/卖尸牟利/遗产债务)
CRIME_BIG_TYPE_MOTIVES = {
    "serial_murder": ("insurance_fraud", "occult", "scandal"),
    "poison_series": ("insurance_fraud", "inheritance", "scandal"),
    "body_snatching": ("body_trade", "occult"),
    "double_life": ("elopement", "scandal", "insurance_fraud"),
    "dismemberment": ("scandal", "inheritance"),
}
# 大案结局基础值 (普通案沿用 _CRIME_SOLVE_BASE / _CRIME_VERDICT_BASE)
_CRIME_BIG_SOLVE_BASE = {
    "serial_murder": 45, "poison_series": 40, "body_snatching": 35,
    "double_life": 40, "dismemberment": 42,
}
_CRIME_BIG_VERDICT_BASE = {
    "serial_murder": 85, "poison_series": 85, "body_snatching": 75,
    "double_life": 80, "dismemberment": 82,
}

# Hub 类别 → 中文语境用词 (提示词不出现 Hub 这类元词汇)
_HUB_CATEGORY_ZH = {
    "city": "城邑",
    "port": "港埠",
    "farm": "村落",
    "mine": "矿镇",
    "wood": "林场",
}

# 姓在前、名在后的文化 (按文化键值判定; 东亚/匈牙利等传统姓氏在前)
_SURNAME_FIRST_CULTURES = {
    "han", "manchu", "zhuang", "shan", "yuanzhumin",
    "japanese", "korean", "vietnamese", "hungarian",
    # 原版游戏同为 last_first 的中华文化 (粤/闽/客家/彝/苗)
    "yue", "min", "hakka", "yi", "miao",
}

# 女性配偶姓氏政策 (按文化):
#   double  = 双姓: 妻保留本姓并冠夫姓 (伊比利亚/拉美/西化菲律宾, 如 名·妻姓·夫姓)
#   own     = 保留女方本姓 (朝鲜/越南/穆斯林世界/南亚/东南亚/非洲等)
#   其他文化 = 冠夫姓 (随夫姓, 默认)
_SPOUSE_DOUBLE_SURNAME = {
    "spanish", "iberian", "aragonese", "asturleonese", "basque", "catalan",
    "galician", "portuguese", "brazilian", "mexican", "central_american",
    "caribeno", "afro_caribeno", "argentine", "bolivian", "chilean",
    "colombian", "ecuadorian", "paraguayan", "peruvian", "uruguayan",
    "venezuelan", "platinean", "north_andean", "south_andean",
    "paulista", "nordestino", "sulista",
    "filipino_mestizo", "filipino_hispanophone",
}
_SPOUSE_KEEP_MAIDEN = {
    # 东亚: 朝鲜/越南婚后不改姓
    "korean", "vietnamese", "champa", "ryukyuan",
    # 穆斯林世界与西亚
    "arab", "bedouin", "mashriqi", "misri", "yemenite", "maghrebi",
    "berber", "tuareg", "haratin", "persian", "mazanderani", "luri",
    "kurdish", "turkish", "azerbaijani", "kazak", "kirgiz", "uzbek",
    "turkmen", "tajik", "uighur", "mongol", "tibetan",
    # 南亚
    "baluchi", "pashtun", "pathan", "sindi", "panjabi", "hindustani",
    "avadhi", "bundeli", "chhattisgarhi", "bengali", "bihari", "oriya",
    "assamese", "nepali", "pahari", "rajput", "gujarati", "marathi",
    "telegu", "tamil", "kannada", "malayalam", "sinhala", "kashmiri",
    "hazara", "deccani", "gondi", "naga", "manipuri",
    # 东南亚
    "burmese", "karen", "kachin", "khmu", "mon", "shan", "khmer", "lao",
    # 非洲主要文化 (普遍不改姓)
    "amhara", "tigray", "oromo", "somali", "afar", "sidama", "swahili",
    "nyamwezi", "sukuma", "ruanda", "rundi", "kikuyu", "maasai", "luo",
    "ganda", "baganda", "akan", "ewe", "fon", "ibo", "igbo",
    "yoruba", "hausa", "kanuri", "fulbe", "mande", "bambara", "dyula",
    "songhai", "mossi", "wolof", "kru", "bassa", "senufo",
    "azande", "dinka", "nuer", "sara", "baguirmi",
    "fur", "teda", "ovimbundu", "mbundu",
    "bakongo", "luba", "lunda", "chewa", "sena", "shona",
    "nguni", "zulu", "xhosa", "sotho", "tswana", "herero",
    "khoisan", "malagasy",
}


def spouse_surname_policy(culture_key):
    """女性配偶姓氏政策: "double"(双姓) / "own"(保留本姓) / "husband"(冠夫姓)。"""
    if culture_key in _SPOUSE_DOUBLE_SURNAME:
        return "double"
    if culture_key in _SPOUSE_KEEP_MAIDEN:
        return "own"
    return "husband"


# 政治动机的「政府直属建筑」: 存档中无所有权记录、由国家直接拥有 (政府行政/大学/艺术学院等)
_GOVERNMENT_BUILDING_TYPES = (
    "building_government_administration",
    "building_university",
    "building_skyscraper",
    "building_art_academy",
    "building_arts_academy",
)

# 接受度状态 → 等级 (数值越大越差): 完全接纳 < 公开歧视 < 二等公民 < 文化抹除 < 暴力敌视
_CRIME_ACCEPTANCE_RANK = {
    "full_acceptance": 0,
    "open_prejudice": 1,
    "second_rate_citizen": 2,
    "cultural_erasure": 3,
    "violent_hostility": 4,
}


# ---------------------------------------------------------------------------
# 诡计系统: 嫌疑人识字率解锁 → 动乱度 × 警察机构等级决定是否生效。
# 识字档只作门槛; 生效概率 = 基础(识字档) + 0.05×动乱档 − 0.08×警察等级,
# clamp 0.05~0.92。种子 (年|crime|trick|国家) 保证同年同国稳定。
# ---------------------------------------------------------------------------

_CRIME_LITERACY_ORDER = {"目不识丁": 0, "粗通文字": 1,
                         "识字明理": 2, "饱学多识": 3}

CRIME_TRICKS = (
    {"key": "silence_witness", "name": "灭口目击者", "min_tier": "粗通文字",
     "types": ("murder", "assault", "robbery", "kidnapping",
               "serial_murder", "poison_series", "double_life",
               "dismemberment", "lynching"),
     "need_railway": False, "solve_delta": -38, "severity_delta": 0,
     "keywords": ("灭口", "目击者"),
     "desc": "灭口目击者：嫌疑人灭口一名第一目击者（与证人同文化宗教的人名；"
             "生效时该人已死亡，失败时死里逃生），固定证人仍存活。"},
    {"key": "destroy_evidence", "name": "毁灭证据", "min_tier": "目不识丁",
     "types": ("murder", "arson", "assault", "robbery", "kidnapping",
               "terrorism", "serial_murder", "poison_series",
               "body_snatching", "double_life", "dismemberment",
               "counterfeiting", "smuggling", "embezzlement",
               "famine_theft", "piracy", "lynching", "heresy", "desertion",
               "grave_robbery", "marriage_fraud", "forgery"),
     "need_railway": False, "solve_delta": -25, "severity_delta": 0,
     "keywords": ("毁灭证据", "物证", "证据"),
     "desc": "毁灭证据：物证缺失，现场勘验受阻。"},
    {"key": "moved_body", "name": "错位尸体", "min_tier": "粗通文字",
     "types": ("murder", "body_snatching", "dismemberment", "grave_robbery"),
     "need_railway": False, "solve_delta": -32,
     "severity_delta": 0, "keywords": ("错位", "移尸", "尸体"),
     "desc": "错位尸体：死者被移尸误认，案发地一度错位。"},
    {"key": "fake_suicide", "name": "伪造自杀现场", "min_tier": "饱学多识",
     "types": ("murder", "serial_murder", "poison_series"),
     "need_railway": False, "solve_delta": -40,
     "severity_delta": 0, "keywords": ("自杀", "遗书"),
     "desc": "伪造自杀现场：一度以自杀结案，可能因此"
             "破案未定罪。"},
    {"key": "train_alibi", "name": "火车时刻表诡计", "min_tier": "饱学多识",
     "types": ("murder", "robbery", "kidnapping", "double_life",
               "smuggling", "counterfeiting", "forgery", "marriage_fraud"),
     "need_railway": True,
     "solve_delta": -34, "severity_delta": 0,
     "keywords": ("火车", "时刻表", "列车", "班次"),
     "desc": "火车时刻表诡计：借列车班次伪造不在场证明；识破时铁路证词反成"
             "铁证。"},
    {"key": "frame_report", "name": "匿名举报嫁祸", "min_tier": "粗通文字",
     "types": ("murder", "arson", "assault", "robbery", "theft", "blackmail",
               "kidnapping", "terrorism", "counterfeiting", "smuggling",
               "embezzlement", "famine_theft", "piracy", "lynching",
               "heresy", "desertion", "grave_robbery", "marriage_fraud",
               "forgery"),
     "need_railway": False, "solve_delta": -26, "severity_delta": 0,
     "keywords": ("匿名", "举报", "嫁祸", "匿名信"),
     "desc": "匿名举报嫁祸：缉凶方向被匿名信带偏，多一名嫌犯。"},
    {"key": "bribe_clerks", "name": "收买衙门胥吏", "min_tier": "粗通文字",
     "types": ("theft", "blackmail", "kidnapping", "embezzlement",
               "counterfeiting", "forgery", "smuggling"),
     "need_railway": False,
     "solve_delta": -30, "severity_delta": -10,
     "keywords": ("收买", "胥吏", "贿赂"),
     "desc": "收买衙门胥吏：卷宗被压、判决偏轻；识破时胥吏反水。"},
    {"key": "disguise", "name": "化装易容冒名", "min_tier": "粗通文字",
     "types": ("robbery", "kidnapping", "theft", "smuggling",
               "marriage_fraud", "forgery"),
     "need_railway": False,
     "solve_delta": -28, "severity_delta": 0,
     "keywords": ("化装", "易容", "冒名", "乔装"),
     "desc": "化装易容冒名：目击描述失真，人海难寻。"},
    {"key": "bells_alibi", "name": "钟声/市集伪证", "min_tier": "目不识丁",
     "types": ("murder", "theft", "robbery", "famine_theft", "grave_robbery"),
     "need_railway": False,
     "solve_delta": -22, "severity_delta": 0,
     "keywords": ("钟声", "市集", "礼拜", "不在场"),
     "desc": "钟声/市集伪证：借礼拜钟声与集市人流作伪不在场证明。"},
    {"key": "sink_body", "name": "沉尸灭迹", "min_tier": "目不识丁",
     "types": ("murder",), "need_railway": False, "solve_delta": -30,
     "severity_delta": 0, "keywords": ("沉尸", "弃尸", "灭迹"),
     "desc": "沉尸灭迹：尸体迟现甚至不现。"},
    {"key": "arson_fire", "name": "纵火焚证", "min_tier": "目不识丁",
     "types": ("arson", "murder"), "need_railway": False, "solve_delta": -27,
     "severity_delta": 0, "keywords": ("纵火", "焚证"),
     "desc": "纵火焚证：现场毁坏，勘验受阻。"},
    {"key": "destroy_ledger", "name": "销毁账册文书", "min_tier": "粗通文字",
     "types": ("theft", "blackmail", "kidnapping", "embezzlement",
               "counterfeiting", "forgery", "smuggling", "marriage_fraud"),
     "need_railway": False,
     "solve_delta": -24, "severity_delta": 0,
     "keywords": ("账册", "文书", "销毁"),
     "desc": "销毁账册文书：金钱线索中断。"},
    # ---- 社会与法专版·大案专属诡计 (19 世纪真实案件结构特征, 平行世界规则) ----
    {"key": "press_letters", "name": "致报馆匿名信", "min_tier": "粗通文字",
     "types": ("serial_murder",), "need_railway": False, "solve_delta": -20,
     "severity_delta": 0, "keywords": ("匿名信", "报馆", "挑衅"),
     "desc": "致报馆匿名信：嫌疑人以化名向报馆投递挑衅信，舆论哗然，"
             "缉凶方向一度被带偏。"},
    {"key": "poison_food", "name": "毒入日常饮食", "min_tier": "粗通文字",
     "types": ("poison_series",), "need_railway": False, "solve_delta": -25,
     "severity_delta": 0, "keywords": ("下毒", "饮食", "汤药"),
     "desc": "毒入日常饮食：毒药混入可可/汤药/酒食，中毒症状酷似急病，"
             "报案被延误。"},
    {"key": "tamper_recipe", "name": "药方调换", "min_tier": "识字明理",
     "types": ("poison_series",), "need_railway": False, "solve_delta": -28,
     "severity_delta": 0, "keywords": ("药方", "药剂", "处方"),
     "desc": "药方调换：嫌疑人经手处方或药包，毒药以药剂之名入腹。"},
    {"key": "body_to_anatomy", "name": "尸体流入解剖房", "min_tier": "目不识丁",
     "types": ("body_snatching",), "need_railway": False, "solve_delta": -30,
     "severity_delta": 0, "keywords": ("解剖", "医学院", "尸体"),
     "desc": "尸体流入解剖房：尸体被售与医学院解剖，死因与身份一度无从查证。"},
    {"key": "alias_identity", "name": "化名冒籍", "min_tier": "粗通文字",
     "types": ("double_life",), "need_railway": False, "solve_delta": -25,
     "severity_delta": 0, "keywords": ("化名", "冒籍", "重婚"),
     "desc": "化名冒籍：嫌疑人在另一城以别名另立门户（或重婚），缉访一度扑空。"},
    {"key": "forge_papers", "name": "伪造身份文书", "min_tier": "识字明理",
     "types": ("double_life",), "need_railway": False, "solve_delta": -28,
     "severity_delta": 0, "keywords": ("伪造", "文书", "身份"),
     "desc": "伪造身份文书：嫌疑人伪造契据/文书冒充身份，卷宗一度被带偏。"},
    {"key": "burn_letters", "name": "毁信灭迹", "min_tier": "粗通文字",
     "types": ("double_life", "poison_series"), "need_railway": False,
     "solve_delta": -22, "severity_delta": 0,
     "keywords": ("焚信", "情书", "书信"),
     "desc": "毁信灭迹：嫌疑人与受害人的往来书信被焚毁，情由线索中断。"},
    {"key": "herbal_cover", "name": "草药驱邪遮掩", "min_tier": "目不识丁",
     "types": ("serial_murder", "body_snatching", "dismemberment"),
     "need_railway": False, "solve_delta": -20, "severity_delta": 0,
     "keywords": ("草药", "驱邪", "符咒"),
     "desc": "草药驱邪遮掩：嫌疑人以驱邪/献祭之说行事，邻人一度被瞒过。"},
)

# 职业 → (常见工具, 物证): 案卷勘验的风味线索 (纯静态表, 不涉数据)
_CRIME_TOOL_HINTS = {
    "peasants": ("锄头", "麻袋"),
    "laborers": ("斧头", "麻绳"),
    "farmers": ("镰刀", "绳索"),
    "aristocrats": ("佩剑", "信笺"),
    "officers": ("佩剑", "令旗"),
    "clergymen": ("烛台", "经卷"),
    "capitalists": ("怀表", "票据"),
    "bureaucrats": ("印章", "文书"),
    "clerks": ("账册", "鹅毛笔"),
    "engineers": ("量尺", "图纸"),
    "machinists": ("扳手", "铁器"),
    "shopkeepers": ("秤锤", "货账"),
    "soldiers": ("刺刀", "弹壳"),
    "slaves": ("木棍", "麻绳"),
    "academics": ("眼镜", "手稿"),
}


def _crime_literacy_tier(pop):
    """POP 识字率 → (档位名, 基础成功率, 识字率)。"""
    wf = (pop or {}).get("workforce")
    nl = (pop or {}).get("num_literate")
    if isinstance(wf, (int, float)) and isinstance(nl, (int, float)) and wf > 0:
        lit = min(100.0, nl / wf * 100)
    else:
        lit = 0.0
    if lit >= 75:
        return "饱学多识", 0.75, lit
    if lit >= 50:
        return "识字明理", 0.60, lit
    if lit >= 25:
        return "粗通文字", 0.45, lit
    return "目不识丁", 0.25, lit


def _crime_turmoil_band(sobj):
    """案发州动乱度档位: 州激进派占比代理 (0太平/1微澜/2暗流/3动荡)。
    返回 (档位, 激进派占比%)。"""
    ps = (sobj or {}).get("pop_statistics") or {}
    tot = sum(ps.get(k) or 0 for k in ("population_lower_strata",
                                       "population_middle_strata",
                                       "population_upper_strata"))
    rad = ps.get("population_radicals") or 0
    pct = rad / tot * 100 if tot > 0 else 0.0
    if pct >= 25:
        return 3, pct
    if pct >= 15:
        return 2, pct
    if pct >= 5:
        return 1, pct
    return 0, pct


_CRIME_TURMOIL_ZH = ("太平", "微澜", "暗流", "动荡")


def _crime_first_witness(case, snap, cid=None, female_pct=None):
    """「灭口目击者」专用: 以证人 POP 的同一文化 + 同一宗教生成人名。
    返回 {"name", "identity", "status"} 或 None (文化缺失)。"""
    witness = (case.get("witness") or (None, {}))[1] or {}
    ck = culture_id_to_key(witness.get("culture"))
    if not ck:
        return None
    rnd = random.Random(f"{snap.get('year') or 0}|crime|first_witness|{cid}")
    gender = ("female" if (female_pct is not None and rnd.random() < female_pct)
              else "male")
    rel = _religion_zh(witness.get("religion")) or ""
    cul = culture_id_to_name(witness.get("culture")) or ""
    identity = f"{rel}{cul}".strip() or "当地居民"
    # 避免与三角色姓名撞名: 收集三角色已用名后重试
    used = set()
    for rp in (case.get("victim"), case.get("murderer")):
        pop2 = rp[1] if isinstance(rp, tuple) else rp
        rk = culture_id_to_key((pop2 or {}).get("culture"))
        if not rk:
            continue
        n = _crime_make_name(rk, rnd)
        if n[0]:
            used.add(n[0])
        if n[1]:
            used.add(n[1])
    rk = culture_id_to_key(witness.get("culture"))
    if rk:
        n = _crime_make_name(rk, rnd)
        if n[0]:
            used.add(n[0])
        if n[1]:
            used.add(n[1])
    for _ in range(12):
        latin, zh = _crime_make_name(ck, rnd, gender=gender)
        if zh is None:
            zh = latin
        if zh and zh not in used:
            return {"name": zh, "identity": f"{identity}的街坊",
                    "status": "已死亡"}
    return None


def _crime_pick_trick(case, murderer, snap, ctx, cid, insts, btype_map, objs,
                      chance=0.6, female_pct=None):
    """掷诡计: 识字档解锁 → 案件类型/环境过滤 → 出现率 → 生效判定。
    返回 trick dict (含 success / solve_delta / severity_delta) 或 None。"""
    tier_name, base, lit = _crime_literacy_tier(murderer)
    order = _CRIME_LITERACY_ORDER[tier_name]
    rail = any(t == "building_railway"
               and (objs.get(b) or {}).get("staffing", 0) > 0
               for b, t in btype_map.items())
    pool = [t for t in CRIME_TRICKS
            if order >= _CRIME_LITERACY_ORDER[t["min_tier"]]
            and case["crime_type"] in t["types"]
            and (not t.get("need_railway") or rail)]
    if not pool:
        return None
    rnd = random.Random(f"{snap.get('year') or 0}|crime|trick|{cid}")
    if rnd.random() >= chance:
        return None
    # 偏好与嫌疑人识字档同档的诡计, 避免饱学之徒用最粗笨的伎俩
    weights = []
    for t in pool:
        d = min(order - _CRIME_LITERACY_ORDER[t["min_tier"]], 3)
        weights.append((2.0, 1.4, 1.0, 0.7)[d])
    trick = dict(rnd.choices(pool, weights=weights)[0])
    sobj = ctx.state_object(case["victim"][1].get("location"))
    band, pct = _crime_turmoil_band(sobj)
    police = (insts or {}).get("institution_police") or 0
    prob = max(0.05, min(0.92, base + 0.05 * band - 0.08 * police))
    success = rnd.random() < prob
    trick.update({
        "tier": tier_name,
        "literacy": round(lit, 1),
        "turmoil_band": band,
        "turmoil_pct": round(pct, 2),
        "police_level": police,
        "success": success,
        "solve_delta": (trick["solve_delta"] if success
                        else min(15, max(5, -trick["solve_delta"] // 3))),
        "severity_delta": (trick.get("severity_delta") or 0) if success else 0,
    })
    if trick["key"] == "silence_witness":
        fw = _crime_first_witness(case, snap, cid=cid, female_pct=female_pct)
        if fw:
            fw["status"] = "已死亡" if success else "死里逃生"
            trick["first_witness"] = fw
    return trick


def _crime_state_stats(pops, sid):
    """案发州识字率/失业率 (POP 聚合): 返回 (识字率%, 失业率%) 或 None。"""
    tot = lit = unemp = 0.0
    for _pid, obj in (pops or {}).items():
        if obj.get("location") != sid:
            continue
        wf = obj.get("workforce")
        if not isinstance(wf, (int, float)) or wf <= 0:
            continue
        tot += wf
        nl = obj.get("num_literate")
        if isinstance(nl, (int, float)):
            lit += nl
        if not obj.get("workplace"):
            unemp += wf
    if tot <= 0:
        return None, None
    return (min(100.0, lit / tot * 100),
            min(100.0, unemp / tot * 100))


def _crime_ransom_amount(victim, rnd, unit, rate=None):
    """绑架赎金: 受害者人均月收入 × 2~6 个月 (复用罚金口径)。"""
    wf = (victim or {}).get("workforce")
    inc = _crime_pop_weekly_income(victim)
    if not isinstance(inc, (int, float)) or not isinstance(wf, (int, float)) \
            or wf <= 0:
        return None
    monthly = inc * 52 / 12 / wf
    months = rnd.randint(2, 6)
    amount = max(1, int(round(monthly * months)))
    return (f"赎金要求约{format_money(amount, unit, rate)}"
            f"（约合受害者{months}个月入息）。")


def _crime_impact_direction(outcome, trick):
    """判决之后的社会影响方向词 (确定性, 不生成事件/人名/数字)。"""
    parts = []
    tier = outcome.get("solve_tier")
    if tier == "convicted":
        parts.append("街巷多以为法网可畏、公道昭彰")
    elif tier == "acquitted":
        parts.append("舆论哗然，疑议未平")
    else:
        parts.append("人心惶惶，怨衙门无能")
    vt = outcome.get("verdict_tier")
    if vt == "lenient":
        parts.append("宽贷之论与不平之声并存")
    elif vt == "standard":
        parts.append("舆论大多视作常例")
    elif vt == "harsh":
        parts.append("震慑与怜悯并生")
    elif vt == "capital":
        parts.append("刑场观者如堵，死刑存废之议尤烈")
    fw = outcome.get("framework") or ""
    if "罚金" in fw:
        parts.append("贫者尤苦，罚金之议渐起")
    elif "监禁" in fw:
        parts.append("牢狱之议渐起")
    elif "流放" in fw:
        parts.append("流徙千里，家破人散之叹")
    elif "死刑" in fw or "身体刑" in fw:
        parts.append("威刑与仁刑之争")
    elif "宗族" in fw or "公议" in fw:
        parts.append("村社自了，官法鲜问")
    if trick:
        parts.append("作案手法竟一度瞒过衙门，坊间暗传"
                     if trick.get("success")
                     else "嫌疑人使计被勘破，官府声威反涨")
    return "；".join(dict.fromkeys(parts))


def _state_top_movement(pops, sid, mov_info):
    """州内政治运动支持度聚合 → 支持度最高的运动 dict (无则 None)。"""
    mov_sum = {}
    for obj in (pops or {}).values():
        if obj.get("location") != sid:
            continue
        for mid, ratio in (obj.get("political_movement_support") or {}).items():
            try:
                mid_i = int(mid)
            except (TypeError, ValueError):
                continue
            if isinstance(ratio, (int, float)):
                mov_sum[mid_i] = mov_sum.get(mid_i, 0.0) + ratio
    if not mov_sum:
        return None
    return (mov_info or {}).get(max(mov_sum, key=mov_sum.get))


def _crime_acceptance_rank(pop):
    """接受度状态 → 等级(越大越差); 缺失返回 None。"""
    acc = (pop.get("acceptance_data") or {}).get("acceptance_status")
    return _CRIME_ACCEPTANCE_RANK.get(acc)


# ---------------------------------------------------------------------------
# 女权法律 → 女性人物概率: 依据现行 lawgroup_rights_of_women 法律, 调整报纸/杂志
# 随机人名的男女名池抽取概率 (士兵文章除外, 军人/军官角色强制男名池)。
# 档位仅作默认值, 可在 config.json 用 female_pct_by_women_law 覆盖。
# ---------------------------------------------------------------------------
WOMEN_LAW_ORDER = (
    "law_no_womens_rights",        # 法定监护
    "law_women_in_the_fields",     # 女性耕作 (黑山专属)
    "law_women_own_property",      # 有产妇女
    "law_women_in_the_workplace",  # 女性工作
    "law_womens_suffrage",         # 妇女选举权
)
DEFAULT_WOMEN_LAW_FEMALE_PCT = {
    "law_no_womens_rights": 0.05,
    "law_women_in_the_fields": 0.05,
    "law_women_own_property": 0.15,
    "law_women_in_the_workplace": 0.30,
    "law_womens_suffrage": 0.45,
}
_WOMEN_PCT_OVERRIDE = None


def _women_pct_override():
    """config.json 的 female_pct_by_women_law 覆盖表 (一次性读取并缓存)。"""
    global _WOMEN_PCT_OVERRIDE
    if _WOMEN_PCT_OVERRIDE is None:
        override = dict(_journal.load_config().get("female_pct_by_women_law") or {})
        _WOMEN_PCT_OVERRIDE = override
    return _WOMEN_PCT_OVERRIDE


def women_law_female_pct(law_key):
    """女权法律 key → 女性人物概率 (0~1); 法律未知/缺失返回 None (维持合并池现行为)。"""
    if not law_key:
        return None
    pct = _women_pct_override().get(law_key)
    if pct is None:
        pct = DEFAULT_WOMEN_LAW_FEMALE_PCT.get(law_key)
    if pct is None:
        return None
    try:
        pct = float(pct)
    except (TypeError, ValueError):
        return None
    return min(1.0, max(0.0, pct))


_CULTURE_NAMES = None


# ---------------------------------------------------------------------------
# 中华文化随机人名「名/姓表」覆盖 (汉字直接入池, 不依赖拉丁转写)。
# 原版游戏中 han/yue/min/zhuang/hakka 的 male_common_first_names 基本都是
# 姓氏字 (Chen→陈、Li→李、Zhang→张…), 随机组合「姓池+名池」会生成
# 「姓+姓」(如 李陈、张李); 且 min/hakka 的 common_last_names 是历史人物名
# (Zexu→则徐、Yatsen→逸仙…), zhuang 的姓池也混有非姓字 (Phach→珀、Den→登…),
# 无法直接当姓用。故此处统一用维护好的常见中文名/姓表覆盖其池子。
# 名表按 1830s 清代语境选取, 单双字混合; 姓表为常见中国姓。
# 同处中华文化圈的少数民族文化一并覆盖:
#   - manchu(满): 名池是满语/旗人名 (Oboi、Songgotu…), 姓池混入名 (Kang_an、
#     Linge…), 名、姓两池均需替换;
#   - yi(彝): 与 han/yue 同样的问题——男名池是姓氏字 (Chen、Li、Zhang…),
#     随机组合生成「姓+姓」, 仅需换名池 (彝姓池本身是规范中国姓);
#   - miao(苗): 姓池混有历史人物名 (Congwen→从文、Liangyu→梁宇、Zhiming→志明),
#     同 zhuang 的「姓池混入非姓字」问题, 名、姓两池一并替换。
# ---------------------------------------------------------------------------
_CJK_GIVEN_NAMES = {
    "male": [
        "伟", "强", "明", "亮", "刚", "勇", "毅", "忠", "孝", "仁",
        "义", "礼", "智", "信", "德", "才", "文", "武", "斌", "杰",
        "俊", "豪", "魁", "元", "亨", "康", "泰", "安", "宁", "平",
        "和", "顺", "祥", "瑞", "福", "禄", "寿", "贵", "荣", "华",
        "富", "达", "兴", "隆", "昌", "盛", "全", "宝", "玉", "金",
        "财", "广", "高", "升", "山", "海", "江", "河", "松", "柏",
        "云", "雷", "霖", "涛", "渊", "泽", "浩", "宇", "辰", "旭",
        "阳", "昭", "承", "继", "绍", "宗", "业", "功", "声", "诚",
        "勤", "学", "志", "远", "鹏", "龙", "鹤", "麟",
        "志远", "志强", "志高", "志学", "永康", "永福", "永贵", "永昌",
        "国安", "国泰", "国栋", "国梁", "家兴", "家祥", "世昌", "世隆",
        "继祖", "继宗", "承业", "承恩", "光宗", "耀祖", "守仁", "守义",
        "文达", "文成", "文明", "文远", "武成", "建功", "立业", "朝贵",
        "朝栋", "天佑", "天祥", "天成", "云龙", "云鹏", "金贵", "金宝",
        "玉堂", "玉成", "春生", "秋生", "有德", "有福", "有才", "进宝",
        "万全", "百顺", "常安", "明德", "明远", "明理", "宗元", "宗仁",
        "学文", "学礼", "学义", "克勤", "克俭", "安邦", "定国", "兴邦",
        "宏业", "宏图", "鹏程", "万里", "春华", "秋实", "正邦", "正国",
        "正阳", "保国", "卫国", "振邦", "振国", "景春", "景秋", "德福",
        "德贵", "德润", "恩泽", "泽民", "惠民", "崇文", "崇武", "尚贤",
        "尚德", "怀仁", "怀德", "秉忠", "秉义", "全忠", "全孝", "守业",
        "世恩", "承宗", "光祖", "继业", "绍祖", "显祖", "立功", "立言",
        "立德", "天赐", "朝恩", "廷玉", "廷贵", "文翰", "文澜", "文韬",
        "武略", "忠良", "忠义", "仁义", "礼义", "智勇", "诚信", "敦厚",
        "朴诚", "静山", "静安", "存义", "存忠", "自新", "自强", "思齐",
        "思贤", "学成", "学道", "经世", "济民", "兴华", "荣昌", "永泰",
        "永和", "泰安", "恒升", "吉祥", "如意", "长顺", "长春", "玉树",
        "金城", "锦堂", "锦程", "鸿升", "鸿运", "鹏飞", "龙翔", "凤鸣",
        "麒麟", "瑞麟", "祥麟", "松龄", "鹤年", "鹤寿", "南山", "中正",
        "守正", "秉正", "清源", "明山",
    ],
    "female": [
        "芳", "芬", "英", "兰", "香", "玉", "梅", "桂", "莲", "荷",
        "菊", "芝", "蓉", "薇", "慧", "敏", "静", "淑", "娴", "雅",
        "丽", "娟", "珍", "珠", "凤", "鸾", "燕", "云", "霞", "雪",
        "月", "春", "秋", "翠", "秀", "巧", "爱", "喜", "瑞", "贞",
        "端", "庄", "竹", "桃", "杏", "棠", "馨", "萱", "蘅", "芷",
        "秀英", "秀兰", "秀珍", "秀莲", "秀华", "秀芳", "玉兰", "玉梅",
        "玉英", "玉芳", "玉珍", "桂英", "桂兰", "桂芳", "桂香", "春梅",
        "冬梅", "红梅", "腊梅", "荷花", "莲香", "凤英", "凤兰", "淑珍",
        "淑英", "淑兰", "淑芳", "淑华", "丽华", "丽珍", "丽英", "慧兰",
        "慧英", "慧芳", "静兰", "静芳", "素珍", "素英", "素芳", "文娟",
        "玉娟", "秀娟", "丽娟", "春兰", "秋兰", "秋香", "月英", "月娥",
        "云英", "云香", "雪梅", "雪英", "瑞兰", "瑞英", "金凤", "银凤",
        "彩凤", "彩云", "彩霞", "碧云", "碧霞", "翠兰", "翠英", "翠莲",
        "玉娥", "玉凤", "瑞凤", "桂娥", "桂凤", "梅英", "梅香", "菊英",
        "菊香", "莲英", "荷香", "杏花", "桃花", "梅花", "菊花", "秋菊",
        "春桃", "冬雪", "明珠", "明霞", "秀云", "彩萍", "秋月", "玉环",
        "玉簪", "秀姑", "文秀", "文静", "文英", "书香", "咏梅", "咏兰",
        "思梅", "念慈", "怀玉", "爱莲", "爱菊", "秀竹", "翠竹", "碧桃",
        "金莲", "玉莲", "银莲", "春香", "冬香", "夏荷", "晓月", "晓云",
        "晓霞", "晚晴", "清荷", "清莲", "素心", "冰心", "婉贞", "婉如",
        "惠贞", "惠英", "慧贞", "静贞", "秀贞", "淑贞", "瑞贞", "凤贞",
        "兰贞", "桂贞", "云贞", "月贞",
    ],
}

# 常见中国姓 (与 han/yue 原版姓池同源, 直接以汉字给出, 免去本地化依赖)
_CJK_COMMON_SURNAMES = [
    "崔", "李", "聂", "张", "董", "方", "胡", "江", "金", "吕",
    "马", "彭", "邱", "沈", "孙", "田", "丁", "韦", "吴", "叶",
    "赵", "陈", "林", "黄", "郑", "王", "刘", "杨", "徐", "谢",
    "朱", "梁", "何", "高", "罗", "谭", "邓", "冯", "曹", "周",
]

# 名池覆盖: 上述中华文化及同圈的满/彝/苗统一用维护好的中文名表
_CJK_GIVEN_OVERRIDES = {
    "han": _CJK_GIVEN_NAMES,
    "yue": _CJK_GIVEN_NAMES,
    "min": _CJK_GIVEN_NAMES,
    "zhuang": _CJK_GIVEN_NAMES,
    "hakka": _CJK_GIVEN_NAMES,
    "manchu": _CJK_GIVEN_NAMES,
    "yi": _CJK_GIVEN_NAMES,
    "miao": _CJK_GIVEN_NAMES,
}

# 姓池覆盖: min/hakka/manchu/miao 原版姓池混有历史人物名或旗人名,
# zhuang 姓池混有非姓字, 统一换常见姓 (yi 的姓池本身规范, 不覆盖)
_CJK_SURNAME_OVERRIDES = {
    "min": _CJK_COMMON_SURNAMES,
    "zhuang": _CJK_COMMON_SURNAMES,
    "hakka": _CJK_COMMON_SURNAMES,
    "manchu": _CJK_COMMON_SURNAMES,
    "miao": _CJK_COMMON_SURNAMES,
}

# ---------------------------------------------------------------------------
# CK3 东亚姓名表覆盖 (2026-08-27): Vic3 原版东亚人名池多为历史人物
# (德川庆喜、佐藤保美…), 改用 CK3 name_lists 重建的东亚表。
# 表由 tools/build_ck3_ea_names.py 一次性生成到 data/ck3_ea_names.json
# (池内为中文名/姓, 姓前名后), 运行时只读项目内 JSON, 不再读取 CK3 目录。
# 映射: japanese→yamato, korean→korean, vietnamese→vietnamese,
#       ainu→ainu, ryukyuan→ryukyuan, han 系→han (config 开关可选启用)。
# ---------------------------------------------------------------------------
_CK3_EA = None


def _ck3_ea_enabled():
    try:
        return bool(_journal.load_config().get("ck3_ea_names_enabled", True))
    except Exception:
        return True


def _ck3_ea_han_enabled():
    try:
        return bool(_journal.load_config().get("ck3_ea_han_enabled", False))
    except Exception:
        return False


def _load_ck3_ea_names():
    """项目内 CK3 东亚姓名表 (data/ck3_ea_names.json) → {list_name: {male, female, last}};
    文件缺失/损坏返回空 dict (调用方维持原池)。"""
    global _CK3_EA
    if _CK3_EA is not None:
        return _CK3_EA
    out = {}
    try:
        path = os.path.join(SCRIPT_DIR, "data", "ck3_ea_names.json")
        with open(path, encoding="utf-8") as fp:
            out = (json.load(fp).get("lists") or {})
    except Exception:
        out = {}
    _CK3_EA = out
    return out


def _ck3_ea_override_for(key):
    """Vic3 文化键 → CK3 表覆盖 {male, female, last} 或 None。
    japanese/korean/vietnamese/ainu/ryukyuan 默认启用; han 系默认保留手工表,
    由 config ck3_ea_han_enabled 开启 CK3 han。"""
    ck3 = _load_ck3_ea_names()
    if not ck3 or not _ck3_ea_enabled():
        return None
    _H = ("han", "yue", "min", "zhuang", "hakka", "manchu", "yi", "miao")
    if key in ("japanese", "korean", "vietnamese", "ainu", "ryukyuan"):
        lst = "yamato" if key == "japanese" else key
        return ck3.get(lst)
    if key in _H and _ck3_ea_han_enabled():
        return ck3.get("han")
    return None


def build_culture_names():
    """culture key → {first: [合并名池], male: [男名池], female: [女名池], last: [姓池]}。
    解析 game/common/cultures/*.txt 中每个文化内联的
    male/female_common_first_names 与 common/noble_last_names (一次性缓存)。
    token 保留原始下划线/连字符形式 (如 Hari_Singh、Ch_ok), 供本地化整词查表;
    东亚文化 (日/韩/越/阿伊努/琉球, han 系可选) 用项目内 CK3 姓名表覆盖 (见上);
    解析失败返回空 dict (调用方不命名)。"""
    global _CULTURE_NAMES
    if _CULTURE_NAMES is not None:
        return _CULTURE_NAMES
    out = {}
    try:
        import glob
        for fn in sorted(glob.glob(os.path.join(CULTURE_FILES, "*.txt"))):
            with open(fn, encoding="utf-8-sig", errors="replace") as fp:
                text = fp.read()
            for m in re.finditer(r"(?m)^([a-z_]+)\s*=\s*\{", text):
                key = m.group(1)
                body = text[m.end():]
                nxt = re.search(r"(?m)^[a-z_]+\s*=\s*\{", body)
                block = body[:nxt.start()] if nxt else body
                male_first = []
                female_first = []
                for lm in re.finditer(
                        r"\bmale_common_first_names\s*=\s*\{(.*?)\}",
                        block, re.S):
                    male_first += [t for t in lm.group(1).split()
                                   if re.fullmatch(r"[A-Za-z][A-Za-z'\-_]*", t)]
                for lm in re.finditer(
                        r"female_common_first_names\s*=\s*\{(.*?)\}",
                        block, re.S):
                    female_first += [t for t in lm.group(1).split()
                                     if re.fullmatch(r"[A-Za-z][A-Za-z'\-_]*", t)]
                male_first = list(dict.fromkeys(male_first))
                female_first = list(dict.fromkeys(female_first))
                # 中华文化用维护好的中文名表覆盖原版名池 (汉字直接入池)
                if key in _CJK_GIVEN_OVERRIDES:
                    ov = _CJK_GIVEN_OVERRIDES[key]
                    male_first = list(dict.fromkeys(ov["male"]))
                    female_first = list(dict.fromkeys(ov["female"]))
                # CK3 东亚姓名表覆盖 (日/韩/越/阿伊努/琉球默认, han 系可选)
                ck3_ov = _ck3_ea_override_for(key)
                if ck3_ov:
                    male_first = list(dict.fromkeys(ck3_ov["male"]))
                    female_first = list(dict.fromkeys(ck3_ov["female"]))
                # 合并池保持 男→女 的原文顺序, 未指定性别时行为与旧版完全一致
                first = list(dict.fromkeys(male_first + female_first))
                last = []
                for lm in re.finditer(
                        r"(?:common|noble)_last_names\s*=\s*\{(.*?)\}",
                        block, re.S):
                    last += [t for t in lm.group(1).split()
                             if re.fullmatch(r"[A-Za-z][A-Za-z'\-_]*", t)]
                if key in _CJK_SURNAME_OVERRIDES:
                    last = list(dict.fromkeys(_CJK_SURNAME_OVERRIDES[key]))
                if ck3_ov:
                    last = list(dict.fromkeys(ck3_ov["last"]))
                first = list(dict.fromkeys(first))
                last = list(dict.fromkeys(last))
                if first and last:
                    out[key] = {
                        "first": first,
                        "last": last,
                        "male": male_first or first,
                        "female": female_first or first,
                    }
    except Exception:
        out = {}
    _CULTURE_NAMES = out
    return out


def _crime_make_name_full(culture_key, rnd, gender=None, fixed_last=None):
    """同 _crime_make_name, 额外返回原始名/姓 token (供姓氏提取与唯一性判定)。
    返回 (latin, zh, first_raw, last_raw); 无该文化姓名数据返回 (None, None, None, None)。"""
    if not culture_key:
        return None, None, None, None
    data = build_culture_names().get(culture_key)
    if not data:
        return None, None, None, None
    if gender in ("male", "female"):
        first = rnd.choice(data.get(gender) or data["first"])
    else:
        first = rnd.choice(data["first"])
    last = fixed_last or rnd.choice(data["last"])
    if culture_key in _SURNAME_FIRST_CULTURES:
        latin = f"{last} {first}"
    else:
        latin = f"{first} {last}"
    # 展示用拉丁名把下划线还原为空格 (如 Ch_ok→Ch ok)
    latin = " ".join(p.replace("_", " ") for p in latin.split())
    zh = _localize_character_name(first, last, _load_loc_all(), culture_key)
    return latin, (zh or None), first, last


def _crime_make_name(culture_key, rnd, gender=None, fixed_last=None):
    """按文化随机组合 姓+名 → (拉丁原名, 中译名); 姓前/名前由文化键值判定;
    gender 为 "male"/"female" 时从对应名池取, None 用合并池 (现行为);
    fixed_last 给定时固定使用该姓 (不再从姓池随机), 用于「子女随父姓」等场景;
    无该文化姓名数据返回 (None, None)。拉丁名仅用于内部身份/唯一性判断,
    对外一律用中译名 (经 names_l 本地化查表)。"""
    latin, zh, _f, _l = _crime_make_name_full(
        culture_key, rnd, gender=gender, fixed_last=fixed_last)
    return latin, zh


def _crime_role_names(case, rnd, female_pct=None):
    """受害者/犯罪嫌疑人/证人三人姓名 → {role: (拉丁名, 中译名)}。
    按各自文化生成; 三人拉丁名、中译名与「名」均互不相同。
    female_pct 给出时三人各自按该概率先掷性别再取名; 性别在重试循环外一次性
    掷定, 保证同一角色重试时性别不变。"""
    roles = (("受害者", case["victim"][1]),
             ("犯罪嫌疑人", case["murderer"][1]),
             ("证人", case["witness"][1]))
    genders = {}
    if female_pct is not None:
        for role, _pop in roles:
            genders[role] = "female" if rnd.random() < female_pct else "male"

    def _given_part(culture_key, name):
        if not name:
            return None
        parts = name.split()
        if culture_key in _SURNAME_FIRST_CULTURES:
            return parts[-1]
        return parts[0]

    names = {}
    for _ in range(20):
        names = {role: _crime_make_name(
                     culture_id_to_key(pop.get("culture")), rnd,
                     gender=genders.get(role))
                 for role, pop in roles}
        latins = [n[0] for n in names.values() if n[0]]
        zhs = [n[1] for n in names.values() if n[1]]
        givens = [_given_part(culture_id_to_key(case[k][1].get("culture")), n[0])
                  for k, n in (("victim", names["受害者"]),
                               ("murderer", names["犯罪嫌疑人"]),
                               ("witness", names["证人"]))]
        givens = [g for g in givens if g]
        if (len(set(latins)) == len(latins)
                and len(set(zhs)) == len(zhs)
                and len(set(givens)) == len(givens)):
            break
    return names


def culture_person_name_full(culture_key, seed=None, gender=None, female_pct=None,
                             fixed_last=None):
    """按文化生成一个确定性中文人名, 并返回原始名/姓 token。
    返回 (zh, latin, first_raw, last_raw) 或 None (无姓名池/查不到译名时)。
    供需要回传拉丁姓的场景 (家庭受访名单子女随父姓) 使用;
    seed/gender/female_pct/fixed_last 语义同 culture_person_name。"""
    if not culture_key:
        return None
    rnd = random.Random(seed) if seed is not None else random.Random()
    if gender is None and female_pct is not None:
        gender = "female" if rnd.random() < female_pct else "male"
    latin, zh, first_raw, last_raw = _crime_make_name_full(
        culture_key, rnd, gender=gender, fixed_last=fixed_last)
    if not zh:
        return None
    return zh, latin, first_raw, last_raw


def culture_person_name(culture_key, seed=None, gender=None, female_pct=None,
                        fixed_last=None):
    """按文化生成一个确定性中文人名 (经 names_l 本地化查表)。
    seed 推荐用 f"{year}|{country}|{article}|{section}|{role}" 保证同年稳定;
    gender 显式指定男/女名池; 未指定且 female_pct 给出时, 先按该概率掷性别再
    取名 (同一 seed 结果稳定); 两者皆无时维持合并池现行为。
    fixed_last 固定姓 (如子女沿用受访大臣之姓); 无该文化姓名池或查不到译名时
    返回 None (调用方不得自行命名)。"""
    res = culture_person_name_full(culture_key, seed=seed, gender=gender,
                                   female_pct=female_pct, fixed_last=fixed_last)
    return res[0] if res else None


def person_names(seed, roles, female_pct=None, genders=None, fixed_last=None):
    """roles: [(角色名, culture_key|None), ...] → {角色: 中文名}。
    各角色姓名互不相同; 文化无名池的角色不出现在结果里。
    genders: {角色: "male"/"female"} 显式强制性别; 其余角色在 female_pct 给出时
    按该概率各自掷性别, 否则维持合并池现行为。
    fixed_last: 所有角色共用同一固定姓 (如一家子女随父姓)。"""
    out = {}
    used = set()
    genders = genders or {}
    for i, (role, ck) in enumerate(roles):
        nm = None
        if ck:
            for _ in range(20):
                g = genders.get(role)
                nm = culture_person_name(
                    ck, seed=f"{seed}|{i}|{role}|{_}",
                    gender=g,
                    female_pct=None if g else female_pct,
                    fixed_last=fixed_last)
                if nm and nm not in used:
                    break
        if nm:
            out[role] = nm
            used.add(nm)
    return out


def person_names_block(seed, roles, female_pct=None, genders=None,
                       fixed_last=None):
    """人名名单提示块: 姓名已由数据给定, 全文必须原样使用。无姓名返回空串。
    fixed_last: 所有角色共用同一固定姓 (如一家子女随父姓)。"""
    names = person_names(seed, roles, female_pct=female_pct, genders=genders,
                         fixed_last=fixed_last)
    if not names:
        return ""
    lines = ["人物名单："]
    for role, _ck in roles:
        if role in names:
            lines.append(f"- {role}：{names[role]}")
    return "\n".join(lines)


_ZH_CULTURE_INDEX = None


def culture_key_from_zh(zh_name):
    """中文文化名 → culture key (本地化反向查表); 找不到返回 None。"""
    global _ZH_CULTURE_INDEX
    if not zh_name:
        return None
    if _ZH_CULTURE_INDEX is None:
        idx = {}
        for k, v in (build_culture_map().get("_zh") or {}).items():
            # 形容词/传承键与真实文化同译名时, 优先真实文化键 (如「希腊」→greek)
            if k.startswith(("dyn_c_", "heritage_")):
                continue
            idx.setdefault(v, k)
        _ZH_CULTURE_INDEX = idx
    return _ZH_CULTURE_INDEX.get(zh_name)


def _crime_hub_label(cat):
    """Hub 类别 → 中文语境用词; 未知类别回退「聚落」。"""
    return _HUB_CATEGORY_ZH.get(cat, "聚落")


def _crime_state_owned(melted, cid, bid, obj):
    """建筑是否由国家(政府)直接拥有:
    1) 所有权记录中份额最大者为国有 (identity.country == 本国);
    2) 政府直属建筑无所有权记录 (政府行政机构/大学/艺术学院等) 直接视为国有。"""
    owners = obj.get("owners") or []
    if not owners:
        return (obj.get("building") or "") in _GOVERNMENT_BUILDING_TYPES
    try:
        dist, total = _building_ownership(melted, bid, cid, building_obj=obj)
    except Exception:
        return False
    if not total or not dist.get("state"):
        return False
    top = max(dist, key=lambda k: (dist[k], _OWNERSHIP_ORDER.index(k)))
    return top == "state"


def _crime_workplace_ctx(ctx, obj):
    """工作建筑对象 → (建筑中文名, 聚落名, 州中文名, 聚落类别)。"""
    loc = _load_loc_all()
    btype = obj.get("building") or ""
    bzh = _building_type_zh(btype, loc) or "未知建筑"
    state = ctx.state_zh(obj.get("state")) or "未知州"
    hub = None
    cat = _hub_for_building(btype)
    if cat:
        sobj = ctx.state_object(obj.get("state")) if obj.get("state") is not None else None
        if sobj:
            hub = _hub_name_for(sobj, cat)
    return bzh, hub, state, cat


def _crime_candidates(pops, objs, require_workplace=False, classes=None):
    """可作案件角色的 POP: 劳动力超过统一最小门槛、阶层可识别、
    (可选)工作建筑在本国州内。"""
    out = []
    for pid, obj in pops.items():
        if not _pool_workforce_ok(obj):
            continue
        cls = _pool_pop_class(obj)
        if cls not in ("lower_class", "middle_class", "upper_class"):
            continue
        if classes and cls not in classes:
            continue
        if require_workplace and obj.get("workplace") not in objs:
            continue
        out.append((pid, obj))
    return out


def _crime_pick_witness(rest, victim, rnd):
    """证人抽取: 同州优先 → 同建筑 → 任意剩余 POP。"""
    if not rest:
        return None
    same_state = [x for x in rest
                  if x[1].get("location") == victim[1].get("location")]
    same_bld = [x for x in rest
                if x[1].get("workplace") == victim[1].get("workplace")]
    if same_state:
        return rnd.choice(same_state)
    if same_bld:
        return rnd.choice(same_bld)
    return rnd.choice(rest)


def _crime_movement_of(pop, mov_info, protest_mids):
    """该 POP 参与的抗议/武斗政治运动 (取首个支持度>0)。"""
    for mid, v in (pop.get("political_movement_support") or {}).items():
        mv = mov_info.get(_safe_int(mid))
        if mv and mv.get("activism") in ("抗议", "武斗") and v > 0:
            return mv
    return None


def _crime_target_chars(data, cid):
    """刺杀/政治绑架候选要员: 该国带名字的角色 (君主/王储/IG领袖/将领/政要)。
    返回 [{name, role_zh, ideology, culture, religion, home_region,
    home_region_key, roles}]。"""
    out = []
    if not cid:
        return out
    loc = _load_loc_all()
    cm = data.find(b'"character_manager"')
    if cm < 0:
        return out
    ob = data.find(b'{', cm)
    mgr_end = _object_end(data, ob)
    db = data.find(b'"database"', cm)
    if db < 0:
        return out
    dob = data.find(b'{', db)
    db_end = _object_end(data, dob)
    _IDOBJ = re.compile(rb'"(\d+)":\{')
    j = dob
    while True:
        m = _IDOBJ.search(data, j, db_end - 1)
        if not m:
            break
        ob2 = m.start() + len(m.group(0)) - 1
        raw, end = extract_json_object(data, ob2)
        if not raw:
            break
        try:
            obj = json.loads(raw)
        except Exception:
            j = end
            continue
        if not isinstance(obj, dict) or obj.get("country") != cid:
            j = end
            continue
        roles = obj.get("character_roles") or []
        if not any(r in _CRIME_TARGET_ROLES for r in roles):
            j = end
            continue
        nm = _localize_character_name(str(obj.get("first_name") or ""),
                                      str(obj.get("last_name") or ""), loc,
                                      culture_id_to_key(obj.get("culture")))
        if not nm:
            j = end
            continue
        hr = obj.get("home_region")
        ideo = obj.get("ideology")
        rel = obj.get("religion")
        out.append({
            "name": nm,
            "roles": roles,
            "role_zh": "、".join(dict.fromkeys(
                _CRIME_ROLE_ZH.get(r, r) for r in roles)),
            "ideology": (_clean_loc_name(loc.get(ideo, ideo), loc)
                         if ideo else None),
            "culture": (culture_id_to_name(obj.get("culture"))
                        if obj.get("culture") is not None else None),
            "religion": _religion_zh(rel) if rel else None,
            "home_region": (_clean_loc_name(loc.get(hr, hr), loc)
                            if hr else None),
            "home_region_key": hr,
        })
        j = end
    return out


def _crime_char_priority(ch):
    """要员优先级 (数值越小越优先); 未知角色取 9。"""
    roles = ch.get("roles") or []
    if not roles:
        return 9
    return min(_CRIME_CHAR_PRIORITY.get(r, 9) for r in roles)


def _crime_at_war(snap):
    """玩家是否正在交战 (进行中且玩家参战)。"""
    return any(w.get("player_involved") and not w.get("ended")
               for w in (snap.get("wars") or []))


def _crime_consumption_profile(ctx, pop, price_map=None):
    """罪案角色消费画像: 州 pop_needs 按文化 + SoL 档 (复用家庭采访口径),
    并附每商品市价偏离率。返回 {goods:[{id,key,name,weight,dev_pct}], engel}。"""
    sid = pop.get("location")
    sobj = ctx.state_object(sid) if sid is not None else None
    pn = (sobj or {}).get("pop_needs") or {}
    profile = _consumption_profile(pn.get(str(pop.get("culture"))),
                                   pop.get("previous_quality_of_life"))
    gm = build_goods_map()
    for g in profile.get("goods") or []:
        base = gm["cost"].get(g.get("key")) if g.get("key") else None
        price = (price_map or {}).get(g.get("id"))
        if base and price is not None:
            g["dev_pct"] = round((price - base) / base * 100)
        else:
            g["dev_pct"] = None
    return profile


def _crime_good_freq(pops, ctx, price_map=None):
    """全样本商品出现频率 {商品key: 次数} (签名商品用)。"""
    freq = {}
    for _pid, obj in (pops or {}).items():
        prof = _crime_consumption_profile(ctx, obj, price_map)
        for g in (prof.get("goods") or []):
            k = g.get("key")
            if k:
                freq[k] = freq.get(k, 0) + 1
    return freq


def _crime_signature_good(profile, freq, min_weight=0.4):
    """签名商品: 画像内「非糊口基础品 + 权重达标 + 全州最罕见」的商品。
    无合适候选时回退为权重最高的商品。"""
    goods = profile.get("goods") or []
    pool = [g for g in goods
            if g.get("weight", 0) >= min_weight
            and g.get("key") not in _CRIME_BASIC_GOODS]
    if not pool:
        pool = [g for g in goods if g.get("weight", 0) >= 0.6]
    if not pool:
        pool = goods[:1]
    if not pool:
        return None
    return min(pool, key=lambda g: (freq.get(g.get("key"), 0),
                                    -g.get("weight", 0)))


def _crime_related_top_good(profiles):
    """案件相关者最常购买的商品: 三角色 (含其余受害者) 消费画像权重聚合,
    取总权重最高者; 并列时取出现人数多者, 再按 key 字典序 (确定性)。
    供「只有嫌疑人的常购行, 且商品取相关者最常购买的那类」使用。"""
    agg = {}
    cnt = {}
    for _k, prof in (profiles or {}).items():
        for g in (prof.get("goods") or []):
            k = g.get("key")
            if not k:
                continue
            w = g.get("weight", 0) or 0
            agg[k] = agg.get(k, 0.0) + w
            cnt[k] = cnt.get(k, 0) + 1
    if not agg:
        return None
    return max(sorted(agg), key=lambda k: (agg[k], cnt[k]))


def _crime_good_evidence_text(gkey, gm):
    """商品 → (物证演绎, 在场证明地点); 未知商品给通用占位。"""
    if not gkey:
        return None, None
    hit = _CRIME_GOOD_EVIDENCE.get(gkey)
    if hit:
        return hit
    return f"与{ gm['zh'].get(gkey, gkey) }有关的物证痕迹", None


def _crime_income_main(pop, laws=None):
    """入息主来源 (weekly_budget 收入分量 0~6 取最大)。"""
    wb = (pop or {}).get("weekly_budget")
    if not isinstance(wb, list) or not wb:
        return None
    best = max(((i, v) for i, v in enumerate(wb[:7])
                if isinstance(v, (int, float)) and v > 0),
               key=lambda kv: kv[1], default=None)
    if not best:
        return None
    if best[0] == 3 and laws:
        return _journal.welfare_labels(laws)[0]
    return _CRIME_INCOME_SLOT_NAMES[best[0]]


def _crime_state_food_share(pops, sid):
    """州内口粮不敷(中/饥荒)的劳动力占比% → 0~100; 无样本 None。"""
    tot = bad = 0.0
    for _pid, obj in (pops or {}).items():
        if obj.get("location") != sid:
            continue
        wf = obj.get("workforce")
        if not isinstance(wf, (int, float)) or wf <= 0:
            continue
        tot += wf
        st = ((obj.get("food_security") or {}).get("state"))
        if st in ("moderate", "starvation"):
            bad += wf
    if tot <= 0:
        return None
    return round(bad / tot * 100, 1)


def _crime_state_industry_zh(ctx, sid, objs):
    """案发州主导产业: 按州内建筑类型关键词计数取最多者。"""
    cnt = {}
    for _bid, o in objs.items():
        if o.get("state") != sid:
            continue
        bt = o.get("building") or ""
        for kw, name in _CRIME_INDUSTRY_FLAVOR:
            if kw in bt:
                cnt[name] = cnt.get(name, 0) + 1
                break
    if not cnt:
        return None
    return max(cnt.items(), key=lambda kv: kv[1])[0]


def _crime_top_price_dev(price_map):
    """本季物价异动最大商品 → 自然语言行 (只写方向, 不带百分比, 防止
    模型借人物之口报出「较基准低X%」这类破墙数字)。"""
    gm = build_goods_map()
    best = None
    for gid, price in (price_map or {}).items():
        if not isinstance(price, (int, float)):
            continue
        try:
            idx = int(gid)
        except (TypeError, ValueError):
            continue
        if idx < 0 or idx >= len(gm["order"]):
            continue
        key = gm["order"][idx]
        base = gm["cost"].get(key)
        if not base:
            continue
        dev = round((price - base) / base * 100)
        if best is None or abs(dev) > abs(best[1]):
            best = (key, dev)
    if not best:
        return None
    name = gm["zh"].get(best[0], best[0])
    d = best[1]
    if d > 0:
        return f"本季物价：{name}市价走高。"
    if d < 0:
        return f"本季物价：{name}市价走低。"
    return None


def _crime_top_smuggle_good(price_map):
    """走私货物: 走私候选池内市价偏离绝对值最大的商品 (只写方向, 不带百分比)。"""
    gm = build_goods_map()
    best = None
    for gid, price in (price_map or {}).items():
        if not isinstance(price, (int, float)):
            continue
        try:
            idx = int(gid)
        except (TypeError, ValueError):
            continue
        if idx < 0 or idx >= len(gm["order"]):
            continue
        key = gm["order"][idx]
        if key not in _CRIME_SMUGGLE_GOODS:
            continue
        base = gm["cost"].get(key)
        if not base:
            continue
        dev = round((price - base) / base * 100)
        if best is None or abs(dev) > abs(best[1]):
            best = (key, dev)
    if not best:
        return None
    name = gm["zh"].get(best[0], best[0])
    d = best[1]
    return (f"私运货物：{name}（市价"
            + ("偏高" if d >= 0 else "偏低") + "）。")


def _crime_type_motive_text(crime_type, victim, murderer, rnd, unit=None):
    """方案B新罪种动机文案 (确定性, 模型照写)。"""
    if crime_type == "counterfeiting":
        return "动机（图利）：坊间私铸/私印货币，以假币充市，谋取暴利。"
    if crime_type == "smuggling":
        return "动机（图利）：借港埠水道私运违禁或重税货物，牟取差价。"
    if crime_type == "embezzlement":
        return "动机（侵吞）：经手府库钱粮者以账目勾销、虚报冒领中饱私囊。"
    if crime_type == "famine_theft":
        return "动机（生存）：年成不济、口粮不敷，疑为活命而铤而走险。"
    if crime_type == "piracy":
        return "动机（劫掠）：海路不靖，贼船劫商船货物。"
    if crime_type == "lynching":
        return "动机（私刑）：村社疑其有罪，不告于官而以公议私刑处置。"
    if crime_type == "heresy":
        rel = _religion_zh(victim.get("religion")) or "异教"
        return f"动机（教争）：{rel}教众被指为异端，官府与教门兴狱问罪。"
    if crime_type == "desertion":
        return "动机（畏战/逃役）：军纪废弛，兵丁私逃，沿途劫夺资粮。"
    if crime_type == "grave_robbery":
        return "动机（图利）：掘冢开棺，盗取随葬或转卖尸身牟利。"
    if crime_type == "marriage_fraud":
        return "动机（骗婚）：以婚约为饵，骗财骗色，事败即遁。"
    if crime_type == "forgery":
        return "动机（图利）：伪造文书契据，冒名取利。"
    return "动机：从嫌疑人的职业、处境与来往冲突中写出一处可信动机。"


def _crime_terror_motive_text(subtype, ch=None):
    """恐怖主义细分政治动机文案。"""
    if subtype == "assassination" and ch:
        return (f"政治动机：刺客意欲除掉要员{ch.get('name') or ''}"
                f"（{ch.get('role_zh') or ''}）以震慑当局。")
    if subtype == "bomb":
        return "政治动机：以爆炸制造恐慌，向当局示威。"
    if subtype == "gov_building":
        return "政治动机：以冲击官府机构泄愤、示威。"
    if subtype == "political_kidnapping":
        return "政治动机：绑架要员以要挟当局，提出政治条件。"
    if subtype == "riot":
        return "政治动机：街头骚乱，宣泄对时局的不满。"
    return "政治动机：以暴力手段胁迫当局、宣泄政治怨愤。"


def _crime_nonviolence_note(crime_type, subtype=None):
    """非暴力/绑架案正文约束后缀 (动态, 替代写死的勒索/盗窃清单)。"""
    if crime_type == "kidnapping" or subtype == "political_kidnapping":
        return "绑架案受害者获救或放归、安然无恙。"
    if crime_type in CRIME_NONVIOLENT:
        return "本案按非暴力性质写（图财/欺诈类，以谈判与骗局推进）。"
    return ""


def _crime_evidence_outcome(outcome, trick, forensics, crime_type=None,
                            subtype=None):
    """证据与勘验结局联动行 (方案A.3)。蒙冤/错判结局切换物证口径，按案型分流勘验方式。"""
    parts = []
    if outcome:
        tier = outcome.get("solve_tier")
        misc = outcome.get("miscarriage")
        if tier == "convicted":
            if misc == "wrongful":
                parts.append("物证虽曾定罪，后证另有真凶")
            else:
                parts.append("物证为定罪依据")
        elif tier == "acquitted":
            if misc == "framed":
                parts.append("物证存疑、指向他人")
            else:
                parts.append("物证不足以定罪")
        elif tier == "unsolved":
            parts.append("物证成为未解线索")
    if trick:
        if trick.get("key") == "destroy_evidence":
            parts.append("嫌疑人毁证"
                         + ("得逞，物证缺失" if trick.get("success")
                            else "未遂，物证保全"))
        elif trick.get("success"):
            parts.append(f"嫌疑人使计（{trick['name']}）得逞")
        else:
            parts.append(f"嫌疑人使计（{trick['name']}）被识破")
    if _crime_has_corpse(crime_type, subtype):
        parts.append("官府验尸化验" if forensics else "仵作粗验")
    elif (crime_type in (CRIME_NONVIOLENT - {"grave_robbery"})
          or crime_type == "kidnapping"
          or subtype == "political_kidnapping"):
        parts.append("官府账目查核与物证比对" if forensics else "官署查账核证")
    else:
        parts.append("官府现场勘验与物证化验" if forensics else "官署现场勘验")
    return "；".join(dict.fromkeys(parts))


def _crime_evidence_lines(case, profiles, freq, price_map, objs, vbid, ctx,
                          techs, laws, outcome, trick, gm, scope="full"):
    """方案A 组合证据卡: 常购商品/物证/在场证明/现场实物/勘验结局。
    scope: full=三角色全卡 (开篇/简报), suspect=仅嫌疑人+现场 (其余板块),
    impact=仅现场实物+结局 (判决之后)。"""
    lines = ["物证与在场证明："] if scope != "impact" else []
    role_map = (("受害者", "victim"), ("犯罪嫌疑人", "murderer"),
                ("证人", "witness"))
    roles_used = (role_map if scope == "full"
                  else (("犯罪嫌疑人", "murderer"),) if scope == "suspect"
                  else ())
    # 常购商品只给嫌疑人, 且取相关者最常购买的那类 (不再每人一行、不再带
    # 市价偏离百分比, 避免模型借人物之口报「较基准低X%」式价格, 打破第四面墙)
    rel_top_key = _crime_related_top_good(profiles)
    rel_top_name = (gm["zh"].get(rel_top_key, rel_top_key)
                    if rel_top_key else None)
    for role, key in roles_used:
        if key == "murderer":
            gkey = rel_top_key
            name = rel_top_name
        else:
            prof = profiles.get(key) or {}
            goods = prof.get("goods") or []
            if not goods:
                continue
            sig = _crime_signature_good(prof, freq)
            if not sig:
                continue
            gkey = sig.get("key")
            name = sig.get("name") or gm["zh"].get(gkey, gkey)
        if not gkey:
            continue
        ev, place = _crime_good_evidence_text(gkey, gm)
        bits = []
        if key == "murderer" and name:
            bits.append(f"常购{name}")
        if ev:
            bits.append(f"可作物证：{ev}")
        if place:
            if role == "犯罪嫌疑人":
                bits.append(f"案发时自称在{place}")
            elif role == "证人":
                bits.append(f"案发前后常出入{place}")
            else:
                bits.append(f"常出入{place}")
        lines.append(f"- 【{role}】{'，'.join(bits)}。")
    if vbid in objs:
        o = objs[vbid]
        loc = _load_loc_all()
        bzh = loc.get(o.get("building") or "",
                      o.get("building") or "该建筑")
        phys = _pool_goods_text(o.get("output_goods"), gm)
        if phys:
            lines.append(f"- 案发现场实物：{bzh}产出{phys}。")
        else:
            phys = _pool_goods_text(o.get("input_goods"), gm)
            if phys:
                lines.append(f"- 案发现场实物：{bzh}消耗{phys}。")
    forensics = bool(set(techs or []) & set(_CRIME_TECH_FORENSICS))
    out = _crime_evidence_outcome(
        outcome, trick, forensics,
        crime_type=(case or {}).get("crime_type"),
        subtype=(case or {}).get("subtype"),
    )
    if out:
        lines.append(f"- 勘验与结局：{out}。")
    return lines


def _crime_role_extra_lines(case, snap, ctx):
    """方案C 角色层补充: 宗教与国教异同 / 入息主来源 / 是否本土文化。"""
    lines = ["角色补充："]
    state_rel = snap.get("religion")
    hm = build_homeland_map()
    for role, key in (("受害者", "victim"), ("犯罪嫌疑人", "murderer"),
                      ("证人", "witness")):
        pop = case[key][1]
        bits = []
        rel = pop.get("religion")
        if rel:
            if state_rel and str(rel).lower() == str(state_rel).lower():
                bits.append("信奉国教")
            elif state_rel:
                bits.append("信奉异于国教的"
                            + (_religion_zh(rel) or "教门"))
        main = _crime_income_main(pop)
        if main:
            bits.append("入息以" + main + "为主")
        ck = culture_id_to_key(pop.get("culture"))
        sid = pop.get("location")
        rk = None
        if sid is not None:
            sobj = ctx.state_object(sid)
            if sobj:
                rk = sobj.get("region")
        if ck and rk:
            if ck not in hm.get(rk, ()):
                bits.append("非本土文化")
        if bits:
            lines.append(f"- 【{role}】{'；'.join(bits)}。")
    return lines


def _crime_case_flavor_lines(case, pops, ctx, price_map, snap, unit=None):
    """方案C 案件层: 时节/州产业/物价异动/粮食/战事 + 类型专属 note。"""
    lines = []
    if case.get("season"):
        lines.append(f"案发时节：{case['season']}"
                     f"（{case.get('month')}月，{case.get('time') or '日间'}）。")
    if case.get("industry"):
        lines.append(f"案发州经济：以{case['industry']}为主。")
    dev = _crime_top_price_dev(price_map)
    if dev:
        lines.append(dev)
    fs = _crime_state_food_share(pops, case["victim"][1].get("location"))
    if fs is not None and fs >= 15:
        lines.append(f"州内约{fs}%劳动力口粮不敷。")
    if _crime_at_war(snap):
        lines.append("时值战事，市面惊扰。")
    for n in (case.get("note") or []):
        lines.append(n)
    return lines


def _crime_motive(melted, cid, victim, murderer, objs):
    """按数据判定动机: 经济(受害者SoL更高) > 文化(受害者接受度更差) > 政治(政府建筑)。
    返回 (key, 自然语言说明) 或 None。"""
    from journal import sol_band
    v_sol = victim.get("previous_quality_of_life")
    m_sol = murderer.get("previous_quality_of_life")
    if isinstance(v_sol, (int, float)) and isinstance(m_sol, (int, float)) and v_sol > m_sol:
        vb = sol_band(v_sol) or f"约{v_sol}"
        mb = sol_band(m_sol) or f"约{m_sol}"
        return "economic", f"经济动机：受害者生活水平（{vb}）高于犯罪嫌疑人（{mb}）。"
    v_acc = _crime_acceptance_rank(victim)
    m_acc = _crime_acceptance_rank(murderer)
    if v_acc is not None and m_acc is not None and v_acc > m_acc:
        return "cultural", "文化动机：受害者在当地受到歧视。"
    bid = victim.get("workplace")
    if bid in objs and _crime_state_owned(melted, cid, bid, objs[bid]):
        return "political", "政治动机：受害者工作于国家所有的建筑。"
    return None


# 财产类案件 (抢劫/盗窃/绑架) 的阶层差组合: 嫌疑人比受害人低 1~2 级
# (差1级: 下→中、中→上; 差2级: 下→上, 用户点名放开)
_CRIME_CLASS_PAIRS = (
    ("lower_class", "middle_class"),
    ("lower_class", "upper_class"),
    ("middle_class", "upper_class"),
)


def _crime_pick_terror_case(melted, snap, ctx, rnd, cid, pops, objs,
                            all_cand, victims, used_pids, mov_info,
                            protest_mids, laws, techs):
    """恐怖主义细分抽取: 刺杀要员/炸弹袭击/冲击政府机构/政治绑架/街头骚乱。
    按数据门槛自上而下尝试; 全部不满足返回 None (由调用方退化普通恐怖主义)。
    返回完整 case dict (含 victim/murderer/witness/victims/char_target/
    subtype/scene/motive/motive_text/movement/note) 或 None。"""
    chars = _crime_target_chars(melted, cid)
    gov_bids = [bid for bid, o in objs.items()
                if _crime_state_owned(melted, cid, bid, o)]
    expl_tech = bool(set(techs or []) & set(_CRIME_TECH_EXPLOSIVES))
    expl_factory = any(o.get("building") == "building_explosives_factory"
                       and (o.get("staffing") or 0) > 0
                       for o in objs.values())
    sulfur_ok = any(o.get("building") == "building_sulfur_mine"
                    and (o.get("staffing") or 0) > 0
                    for o in objs.values())
    bombers = [x for x in all_cand
               if any(v > 0 and _safe_int(mid) in protest_mids
                      for mid, v
                      in (x[1].get("political_movement_support") or {}).items())]
    if not bombers:
        return None
    prio = {}
    for ch in chars:
        p = _crime_char_priority(ch)
        prio.setdefault(p, []).append(ch)
    best_chars = prio.get(min(prio)) if prio else []
    state_by_region = {}
    for _pid, obj in pops.items():
        sid = obj.get("location")
        if sid is None or sid in state_by_region:
            continue
        sobj = ctx.state_object(sid)
        rk = sobj.get("region") if sobj else None
        if rk:
            state_by_region.setdefault(rk, sid)
    loc = _load_loc_all()
    for _ in range(30):
        subtype = rnd.choice(CRIME_TERROR_SUBTYPES)
        victim = murderer = witness = None
        extra_victims = []
        char_target = None
        note = []
        scene = None
        if subtype in ("assassination", "political_kidnapping"):
            if not best_chars:
                continue
            ch = rnd.choice(best_chars)
            sid = (state_by_region.get(ch.get("home_region_key"))
                   or snap.get("capital_id"))
            vpool = [x for x in victims
                     if sid is None or x[1].get("location") == sid]
            if not vpool:
                vpool = victims
            if not vpool:
                continue
            victim = rnd.choice(vpool)
            mpool = [x for x in bombers if x[0] != victim[0]]
            if not mpool:
                continue
            murderer = rnd.choice(mpool)
            rest = [x for x in all_cand
                    if x[0] not in (victim[0], murderer[0])]
            witness = _crime_pick_witness(rest, victim, rnd)
            if not witness:
                continue
            char_target = ch
            scene = rnd.choice(CRIME_TERROR_SCENES[subtype])
            if subtype == "political_kidnapping":
                note.append("政治绑架：受害者获救或放归、安然无恙，"
                            "绑匪另提政治条件。")
        elif subtype == "bomb":
            if not (sulfur_ok or (expl_tech and expl_factory)):
                continue
            target_pool = list(dict.fromkeys(
                list(gov_bids)
                + [bid for bid, o in objs.items()
                   if o.get("building") == "building_railway"]))
            if not target_pool:
                target_pool = list(objs.keys())
            bid = rnd.choice(target_pool)
            tobj = objs.get(bid) or {}
            bzh = loc.get(tobj.get("building") or "",
                          tobj.get("building") or "公共建筑")
            vpool = [x for x in victims
                     if x[1].get("workplace") == bid]
            if not vpool:
                vpool = [x for x in victims
                         if x[1].get("location") == tobj.get("state")]
            if not vpool:
                vpool = victims
            if not vpool:
                continue
            victim = rnd.choice(vpool)
            mpool = [x for x in bombers if x[0] != victim[0]]
            if not mpool:
                continue
            murderer = rnd.choice(mpool)
            rest = [x for x in all_cand
                    if x[0] not in (victim[0], murderer[0])]
            witness = _crime_pick_witness(rest, victim, rnd)
            if not witness:
                continue
            scene = rnd.choice(CRIME_TERROR_SCENES["bomb"])
            expl = "炸药" if (expl_tech and expl_factory) else "土制火药"
            note.append(f"遭袭目标：{bzh}；爆炸物为{expl}。")
        elif subtype == "gov_building":
            if not gov_bids:
                continue
            bid = rnd.choice(gov_bids)
            tobj = objs.get(bid) or {}
            bzh = loc.get(tobj.get("building") or "",
                          tobj.get("building") or "官署")
            vpool = [x for x in victims
                     if x[1].get("workplace") == bid]
            if not vpool:
                vpool = [x for x in victims
                         if x[1].get("location") == tobj.get("state")]
            if not vpool:
                vpool = victims
            if not vpool:
                continue
            victim = rnd.choice(vpool)
            mpool = [x for x in bombers if x[0] != victim[0]]
            if not mpool:
                continue
            murderer = rnd.choice(mpool)
            rest = [x for x in all_cand
                    if x[0] not in (victim[0], murderer[0])]
            witness = _crime_pick_witness(rest, victim, rnd)
            if not witness:
                continue
            scene = rnd.choice(CRIME_TERROR_SCENES["gov_building"])
            note.append(f"遭冲击的政府机构：{bzh}。")
        elif subtype == "riot":
            band_states = {}
            for _pid, obj in pops.items():
                sid = obj.get("location")
                if sid is None or sid in band_states:
                    continue
                band, _pct = _crime_turmoil_band(ctx.state_object(sid))
                if band >= 1:
                    band_states[sid] = True
            if not band_states:
                continue
            sid = rnd.choice(list(band_states.keys()))
            vpool = [x for x in victims if x[1].get("location") == sid]
            if not vpool:
                continue
            victim = rnd.choice(vpool)
            extras = [x for x in vpool if x[0] != victim[0]]
            extra_victims = (rnd.sample(extras, min(2, len(extras)))
                             if extras else [])
            mpool = [x for x in bombers if x[0] != victim[0]]
            if not mpool:
                continue
            murderer = rnd.choice(mpool)
            rest = [x for x in all_cand
                    if x[0] not in {victim[0], murderer[0]}
                    and x[0] not in {v[0] for v in extra_victims}]
            witness = _crime_pick_witness(rest, victim, rnd)
            if not witness:
                continue
            scene = rnd.choice(CRIME_TERROR_SCENES["riot"])
            note.append("街头骚乱：打砸街市，多人与官差对峙。")
        else:
            continue
        movement = _crime_movement_of(murderer[1], mov_info, protest_mids)
        motive_text = _crime_terror_motive_text(subtype, char_target)
        return {"victim": victim, "murderer": murderer, "witness": witness,
                "victims": [victim] + extra_victims,
                "crime_type": "terrorism", "subtype": subtype,
                "char_target": char_target, "scene": scene,
                "motive": "political", "motive_text": motive_text,
                "movement": movement, "note": note}
    return None


def _crime_pick_ordinary_case(crime_type, melted, snap, ctx, rnd, cid, pops,
                              objs, all_cand, victims, used_pids, laws, techs,
                              at_war, ports, gov_bids, state_rel_law,
                              state_religion, barrack_ok, paper_ok):
    """普通罪种 (非恐怖主义) 抽取: 按类型门槛选角色与场景。
    返回 dict (victim/murderer/witness/scene/note/extra_victims) 或 None。"""
    victim = murderer = witness = None
    extra_victims = []
    note = []
    scene = None
    if crime_type in ("robbery", "theft", "kidnapping"):
        # 财产类: 嫌疑人阶层比受害人低 1~2 级 (赎金/图财动机)
        mcls, vcls = rnd.choice(_CRIME_CLASS_PAIRS)
        mpool = [x for x in all_cand if _pool_pop_class(x[1]) == mcls]
        vpool = [x for x in victims if _pool_pop_class(x[1]) == vcls]
        if not mpool or not vpool:
            return None
        murderer = rnd.choice(mpool)
        vpool = [x for x in vpool if x[0] != murderer[0]]
        if not vpool:
            return None
        victim = rnd.choice(vpool)
    elif crime_type in ("counterfeiting", "forgery", "marriage_fraud"):
        if crime_type == "counterfeiting" and not paper_ok:
            return None
        if crime_type == "forgery":
            mpool = [x for x in all_cand
                     if _crime_literacy_tier(x[1])[0] in
                     ("识字明理", "饱学多识")]
            if not mpool:
                return None
        elif crime_type == "marriage_fraud":
            mpool = [x for x in all_cand
                     if _crime_literacy_tier(x[1])[0] in
                     ("粗通文字", "识字明理", "饱学多识")]
            if not mpool:
                return None
        else:
            mpool = all_cand
        victim = rnd.choice(victims)
        mpool = [x for x in mpool if x[0] != victim[0]]
        if not mpool:
            return None
        murderer = rnd.choice(mpool)
        if crime_type == "counterfeiting":
            note.append("伪钞以铅字/刻版私印，混入市面流通。")
    elif crime_type in ("smuggling", "piracy"):
        if not ports:
            return None
        vpool = [x for x in victims if x[1].get("location") in ports]
        if not vpool:
            return None
        victim = rnd.choice(vpool)
        mpool = [x for x in all_cand if x[0] != victim[0]]
        if not mpool:
            return None
        murderer = rnd.choice(mpool)
        if crime_type == "piracy":
            note.append("贼船于港外海面拦劫商船。")
    elif crime_type == "embezzlement":
        if not gov_bids:
            return None
        vpool = [x for x in victims
                 if x[1].get("workplace") in gov_bids]
        if not vpool:
            return None
        victim = rnd.choice(vpool)
        mpool = [x for x in all_cand if x[0] != victim[0]]
        if not mpool:
            return None
        murderer = rnd.choice(mpool)
        note.append("受损方为府库公帑，账目亏空待查。")
    elif crime_type == "famine_theft":
        vpool = [x for x in victims
                 if (_crime_state_food_share(pops, x[1].get("location")) or 0)
                 >= 25
                 or ((x[1].get("food_security") or {}).get("state")
                     in ("moderate", "starvation"))]
        if not vpool:
            return None
        victim = rnd.choice(vpool)
        mpool = [x for x in all_cand if x[0] != victim[0]]
        if not mpool:
            return None
        murderer = rnd.choice(mpool)
        note.append("盗粮以粮仓与夜路为多，颗粒皆为活命之资。")
    elif crime_type == "lynching":
        pairs = []
        for v in victims:
            for m2 in all_cand:
                if m2[0] == v[0]:
                    continue
                if ((_crime_acceptance_rank(v[1]) or 0)
                        > (_crime_acceptance_rank(m2[1]) or 0)):
                    pairs.append((v, m2))
        if not pairs:
            return None
        victim, murderer = rnd.choice(pairs)
        note.append("私刑由村社公议发动，不告于官。")
    elif crime_type == "heresy":
        if not (state_rel_law and state_religion):
            return None
        vpool = [x for x in victims
                 if (x[1].get("religion") or "").lower()
                 != (state_religion or "").lower()]
        if not vpool:
            return None
        victim = rnd.choice(vpool)
        mpool = [x for x in all_cand if x[0] != victim[0]]
        if not mpool:
            return None
        murderer = rnd.choice(mpool)
    elif crime_type == "desertion":
        if not (at_war and barrack_ok):
            return None
        vpool = [x for x in victims
                 if x[1].get("type") in ("soldiers", "officers")] or victims
        victim = rnd.choice(vpool)
        mpool = [x for x in all_cand
                 if x[0] != victim[0]
                 and x[1].get("type") in ("soldiers", "officers")]
        if not mpool:
            mpool = [x for x in all_cand if x[0] != victim[0]]
        murderer = rnd.choice(mpool)
        note.append("兵丁私逃，沿途劫夺资粮，军纪荡然。")
    elif crime_type == "grave_robbery":
        victim = rnd.choice(victims)
        mpool = [x for x in all_cand if x[0] != victim[0]]
        if not mpool:
            return None
        murderer = rnd.choice(mpool)
    else:
        victim = rnd.choice(victims)
        mpool = [x for x in all_cand if x[0] != victim[0]]
        if not mpool:
            return None
        murderer = rnd.choice(mpool)
    rest = [x for x in all_cand if x[0] not in (victim[0], murderer[0])]
    witness = _crime_pick_witness(rest, victim, rnd)
    if not witness:
        return None
    if scene is None:
        scene = rnd.choice(CRIME_SCENES_BY_TYPE.get(crime_type,
                                                    CRIME_SCENES_ZH))
    return {"victim": victim, "murderer": murderer, "witness": witness,
            "victims": [victim] + extra_victims, "scene": scene,
            "note": note}


def _crime_pick_case(melted, snap, ctx, rnd, cid, pops, objs, used_pids=None,
                     laws=None, techs=None):
    """抽取一桩案件: 随机案件类型 → 按类型约束选受害者/犯罪嫌疑人 → 判定动机
    → 补证人。used_pids 为专版内已占用 POP 集合 (排除并写入), 普通路径为 None。
    laws/techs 由调用方预取 (避免重复扫描存档), 缺省惰性读取。
    返回 dict 或 None (数据不足以成案时让兜底文章补位)。"""
    mov_info = {mv.get("id"): mv for mv in (snap.get("political_movements") or [])}
    protest_mids = {mid for mid, mv in mov_info.items()
                    if mv.get("activism") in ("抗议", "武斗")}
    all_cand = [x for x in _crime_candidates(pops, objs)
                if not used_pids or x[0] not in used_pids]
    victims = [x for x in _crime_candidates(pops, objs, require_workplace=True)
               if not used_pids or x[0] not in used_pids]
    if len(all_cand) < 3 or not victims:
        return None
    if laws is None:
        laws = query_laws(melted, cid)
    if techs is None:
        techs = _country_technologies(melted, cid)
    at_war = _crime_at_war(snap)
    ports = {o.get("state") for o in objs.values()
             if (o.get("building") or "").startswith("building_port")}
    gov_bids = [bid for bid, o in objs.items()
                if _crime_state_owned(melted, cid, bid, o)]
    state_rel_law = any(l in laws for l in _CRIME_STATE_RELIGION_LAWS)
    state_religion = snap.get("religion")
    barrack_ok = any(o.get("building") in
                     ("building_barrack", "building_conscription_center")
                     and (o.get("staffing") or 0) > 0
                     for o in objs.values())
    paper_ok = (bool(set(techs or []) & set(_CRIME_TECH_BANKING))
                or any(o.get("building") == "building_paper_mill"
                       and (o.get("staffing") or 0) > 0
                       for o in objs.values()))
    for _ in range(80):
        crime_type = rnd.choice(CRIME_TYPES)
        if crime_type == "terrorism":
            case = _crime_pick_terror_case(
                melted, snap, ctx, rnd, cid, pops, objs,
                all_cand, victims, used_pids, mov_info, protest_mids,
                laws, techs)
            if not case:
                continue
        else:
            case = _crime_pick_ordinary_case(
                crime_type, melted, snap, ctx, rnd, cid, pops, objs,
                all_cand, victims, used_pids, laws, techs,
                at_war, ports, gov_bids, state_rel_law,
                state_religion, barrack_ok, paper_ok)
            if not case:
                continue
            base = _crime_motive(melted, cid, case["victim"][1],
                                 case["murderer"][1], objs)
            if crime_type in CRIME_STANDARD_TYPES:
                if not base:
                    continue
                case["motive"] = base[0]
                case["motive_text"] = base[1]
            else:
                if crime_type == "lynching":
                    case["motive"] = "cultural"
                elif crime_type == "heresy":
                    case["motive"] = "cultural"
                else:
                    case["motive"] = (base[0] if base else "economic")
                txt = _crime_type_motive_text(crime_type, case["victim"][1],
                                              case["murderer"][1], rnd)
                case["motive_text"] = ((base[1] + "；" + txt)
                                       if base else txt)
            movement = _crime_movement_of(case["murderer"][1],
                                          mov_info, protest_mids)
            case["movement"] = movement
            case["subtype"] = None
            case["char_target"] = None
        # 案发时节/时辰/州主导产业 (方案C, 确定性种子)
        victim_pop = case["victim"][1]
        case.setdefault("crime_type", crime_type)
        month = rnd.randint(1, 12)
        case["month"] = month
        case["season"] = ("春" if month <= 3
                          else "夏" if month <= 6
                          else "秋" if month <= 9 else "冬")
        case["time"] = rnd.choice(_CRIME_TIMES)
        case["industry"] = _crime_state_industry_zh(
            ctx, victim_pop.get("location"), objs)
        case.setdefault("note", [])
        case.setdefault("scene", rnd.choice(
            CRIME_SCENES_BY_TYPE.get(crime_type, CRIME_SCENES_ZH)))
        case.setdefault("victims", [case["victim"]])
        if used_pids is not None:
            used_pids.update({case["victim"][0], case["murderer"][0],
                              case["witness"][0]}
                             | {v[0] for v in case["victims"][1:]})
        return case
    return None


def _crime_big_motive_pick(btype, rnd):
    """大案动机: 按类型取动机池 (确定性掷取)。"""
    pool = CRIME_BIG_TYPE_MOTIVES.get(btype) or ()
    return rnd.choice(pool) if pool else None


def _crime_big_motive_text(mkey, victim, murderer, rnd, unit=None):
    """大案动机 → 自然语言风味 (全部由程序确定性生成, 模型照写)。"""
    if mkey == "insurance_fraud":
        inc = _crime_pop_weekly_income(victim)
        wf = (victim or {}).get("workforce")
        if isinstance(inc, (int, float)) and isinstance(wf, (int, float)) and wf > 0:
            months = rnd.randint(12, 120)
            amount = max(1, int(round(inc / wf * 52 / 12 * months)))
            return (f"动机（骗保）：卷宗显示嫌疑人曾为受害人在保险公司投保，"
                    f"保单赔付约{amount}{unit or ''}。")
        return "动机（骗保）：卷宗显示嫌疑人曾为受害人投保，疑图赔付。"
    if mkey == "elopement":
        vc, mc = _pool_pop_class(victim), _pool_pop_class(murderer)
        if vc and mc and vc != mc:
            return ("动机（私奔）：嫌疑人许诺与受害人私奔成婚，两家身份悬殊、"
                    "家族反对，遂生杀心。")
        return "动机（私奔）：嫌疑人许诺与受害人私奔成婚，事到临头反悔，遂生杀心。"
    if mkey == "scandal":
        return ("动机（丑闻）：受害人握有嫌疑人不可告人的秘密"
                "（私情/账目/出身），疑为灭口保名。")
    if mkey == "occult":
        rel = _religion_zh((murderer or {}).get("religion")) or "当地"
        return (f"动机（神秘学献祭）：按{rel}教门与当地民俗的献祭/驱邪之说，"
                "疑以受害人为祭行事（叙述克制，暴力只作侧写）。")
    if mkey == "body_trade":
        return ("动机（卖尸牟利）：医学院与解剖房高价收购尸体，"
                "嫌疑人疑以活人充尸售卖。")
    if mkey == "inheritance":
        return "动机（遗产/债务）：疑为图财害命，夺产或灭债主。"
    return "动机：从嫌疑人的职业、处境与来往冲突中写出一处可信动机。"


def _crime_pick_big_case(melted, snap, ctx, rnd, cid, pops, objs,
                         used_pids=None, unit=None):
    """社会与法专版·大案抽取: 随机大案类型 → 按类型取 1~3 名受害者/嫌疑人/
    证人 → 掷大案动机 → 补证人。返回 dict (含 victims 全列表) 或 None。"""
    mov_info = {mv.get("id"): mv for mv in (snap.get("political_movements") or [])}
    all_cand = [x for x in _crime_candidates(pops, objs)
                if not used_pids or x[0] not in used_pids]
    victims = [x for x in _crime_candidates(pops, objs, require_workplace=True)
               if not used_pids or x[0] not in used_pids]
    if len(all_cand) < 3 or not victims:
        return None
    for _ in range(60):
        btype = rnd.choice(CRIME_BIG_TYPES)
        if btype == "serial_murder":
            v1 = rnd.choice(victims)
            same_state = [x for x in victims if x[0] != v1[0]
                          and x[1].get("location") == v1[1].get("location")]
            if len(same_state) < 2:
                continue
            extra = rnd.sample(same_state, 2)
            big_victims = [v1] + list(extra)
            victim = v1
            taken = {v[0] for v in big_victims}
            mpool = [x for x in all_cand if x[0] not in taken]
            if not mpool:
                continue
            murderer = rnd.choice(mpool)
        elif btype == "poison_series":
            v1 = rnd.choice(victims)
            same_bld = [x for x in victims if x[0] != v1[0]
                        and x[1].get("workplace") == v1[1].get("workplace")]
            same_state = [x for x in victims if x[0] != v1[0]
                          and x[1].get("location") == v1[1].get("location")]
            extra_pool = same_bld or same_state
            if not extra_pool:
                continue
            extra = (rnd.sample(extra_pool, 2) if len(extra_pool) >= 2
                     else [rnd.choice(extra_pool)])
            big_victims = [v1] + list(extra)
            victim = v1
            taken = {v[0] for v in big_victims}
            mpool = [x for x in all_cand if x[0] not in taken]
            if not mpool:
                continue
            murderer = rnd.choice(mpool)
        else:
            victim = rnd.choice(victims)
            big_victims = [victim]
            mpool = [x for x in all_cand if x[0] != victim[0]]
            if not mpool:
                continue
            murderer = rnd.choice(mpool)
        mkey = _crime_big_motive_pick(btype, rnd)
        if mkey is None:
            continue
        base = _crime_motive(melted, cid, victim[1], murderer[1], objs)
        base_text = base[1] if base else ""
        flavor = _crime_big_motive_text(mkey, victim[1], murderer[1], rnd,
                                        unit=unit)
        motive_text = (base_text + "；" + flavor) if base_text else flavor
        rest = [x for x in all_cand
                if x[0] not in {victim[0], murderer[0]}
                and x[0] not in {v[0] for v in big_victims[1:]}]
        same_state = [x for x in rest
                      if x[1].get("location") == victim[1].get("location")]
        same_bld = [x for x in rest
                    if x[1].get("workplace") == victim[1].get("workplace")]
        if same_state:
            witness = rnd.choice(same_state)
        elif same_bld:
            witness = rnd.choice(same_bld)
        elif rest:
            witness = rnd.choice(rest)
        else:
            continue
        movement = None
        for mid, v in (murderer[1].get("political_movement_support") or {}).items():
            mv = mov_info.get(_safe_int(mid))
            if mv and mv.get("activism") in ("抗议", "武斗") and v > 0:
                movement = mv
                break
        if used_pids is not None:
            used_pids.update({victim[0], murderer[0], witness[0]}
                             | {v[0] for v in big_victims[1:]})
        return {"victim": victim, "victims": big_victims,
                "murderer": murderer, "witness": witness,
                "crime_type": btype,
                "scene": rnd.choice(CRIME_BIG_SCENES_BY_TYPE[btype]),
                "motive": mkey, "motive_text": motive_text,
                "movement": movement}
    return None


def _safe_int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# 罪案与法网 · 刑法框架 / 破案判定 / 判决判定 三层引擎
# 全部为纯函数: 输入均来自已播种稳定的数据 (案件/角色/法律/机构), 不调用 rnd,
# 同一年同一国结果恒定。config.json 的 crime_outcome_engine=false 可整体关闭。
# ---------------------------------------------------------------------------

# 刑罚体系五取向: 死刑/身体刑 / 监禁 / 流放 / 罚金 / 宗族村社习惯法
_PENAL_ORIENTATIONS = ("death_corporal", "imprisonment", "exile", "fine",
                       "customary")
_PENAL_ORIENTATION_ZH = {
    "death_corporal": "以死刑/身体刑为主",
    "imprisonment": "以监禁为主",
    "exile": "以流放为主",
    "fine": "以罚金为主",
    "customary": "以宗族村社公议、习惯法为主",
}
_PENAL_ORIENTATION_SHORT = {
    "death_corporal": "死刑/身体刑",
    "imprisonment": "监禁",
    "exile": "流放",
    "fine": "罚金",
    "customary": "宗族村社公议",
}

# 法律 → 各取向加分。同一法律组只命中一条现行法律 (权重=该取向得分贡献)。
_PENAL_FRAMEWORK_WEIGHTS = (
    # 权力分配 (主因子): 谁的意志决定惩罚
    (("law_autocracy", "law_neo_absolutism", "law_bakufu",
      "law_single_party_state"),
     {"death_corporal": 40, "imprisonment": 10, "exile": 10}),
    (("law_oligarchy", "law_wealth_voting"),
     {"death_corporal": 10, "imprisonment": 15, "fine": 35}),
    (("law_landed_voting",),
     {"death_corporal": 5, "imprisonment": 15, "exile": 10, "fine": 20}),
    (("law_census_voting", "law_universal_suffrage"),
     {"death_corporal": -15, "imprisonment": 30, "exile": 5, "fine": 15}),
    (("law_elder_council",),
     {"death_corporal": 15, "imprisonment": 5, "exile": 15, "customary": 25}),
    (("law_technocracy",),
     {"death_corporal": 5, "imprisonment": 35, "exile": 5, "fine": 15}),
    (("law_organic_regulation",),
     {"death_corporal": 20, "imprisonment": 10, "fine": 10, "customary": 10}),
    (("law_anarchy",),
     {"death_corporal": -10, "imprisonment": -10, "customary": 50}),
    # 治理原则: 谁执裁判之权
    (("law_theocracy",),
     {"death_corporal": 20, "imprisonment": 5, "fine": 10, "customary": 5}),
    (("law_monarchy", "law_social_monarchy"),
     {"death_corporal": 5, "imprisonment": 10, "exile": 15, "fine": 5}),
    (("law_corporate_state",), {"imprisonment": 10, "fine": 20}),
    (("law_presidential_republic", "law_parliamentary_republic",
      "law_council_republic"),
     {"death_corporal": -10, "imprisonment": 20, "fine": 10}),
    (("law_chiefdom",),
     {"death_corporal": 20, "exile": 10, "fine": 5, "customary": 15}),
    (("law_colonial_administration",),
     {"imprisonment": 5, "exile": 20, "fine": 5}),
    # 殖民机构: 有殖民地 → 流放有处可去
    (("law_colonial_resettlement", "law_colonial_exploitation"),
     {"exile": 20}),
    (("law_no_colonial_affairs",), {"exile": -10}),
    # 公民权: 异族重罚 / 放逐倾向
    (("law_ethnostate", "law_national_supremacy"),
     {"death_corporal": 5, "exile": 20}),
    (("law_racial_segregation", "law_cultural_exclusion"),
     {"death_corporal": 5, "exile": 10}),
    # 言论自由: 政治罪的轻重
    (("law_outlawed_dissent",),
     {"death_corporal": 10, "exile": 15, "customary": 5}),
    (("law_censorship",), {"death_corporal": 5, "exile": 10}),
    # 教会与国家: 宗教法庭 / 悔罪金倾向
    (("law_state_religion", "law_people_of_the_book"),
     {"death_corporal": 10, "fine": 10, "customary": 5}),
    (("law_state_atheism",), {"imprisonment": 5, "exile": 10}),
    # 警察机构
    (("law_militarized_police",), {"death_corporal": 15, "imprisonment": 5}),
    (("law_dedicated_police", "law_local_police"),
     {"imprisonment": 5, "fine": 5}),
    # 国内安全
    (("law_secret_police", "law_shinsengumi"),
     {"death_corporal": 10, "imprisonment": 5, "exile": 10}),
    (("law_guaranteed_liberties",),
     {"death_corporal": -20, "imprisonment": 15, "fine": 10}),
    # 奴隶制: 把人当财产 → 体罚常见、对奴隶不适用常规审判
    (("law_legacy_slavery", "law_debt_slavery", "law_slave_trade",
      "law_colonial_slavery"),
     {"death_corporal": 15, "fine": -5, "customary": 10}),
    # 移民: 关闭边境 / 限制移民 → 流放无处可去
    (("law_closed_borders",), {"exile": -15}),
    (("law_migration_controls",), {"exile": -5}),
)

# 破案判定: 基础难度 (按案件类型) 与法律/机构/身份修正
# 结局门槛 (2026-10 调整): 定罪 55、无罪 35, 让「破案未定罪」只留给证据薄弱
# 或贵势庇护的案件, 避免无罪开释成为多数结局。
_CRIME_CONVICT_SCORE = 55
_CRIME_ACQUIT_SCORE = 35
# 破案基础分整体上移: 19 世纪案卷的「破案」多指锁定嫌疑人, 不等于定罪;
# 上移后定罪线更贴近实际侦办能力, 避免多数案件停在悬案。
_CRIME_SOLVE_BONUS = 8
_CRIME_SOLVE_BASE = {
    "theft": 35, "blackmail": 40, "arson": 45, "robbery": 50,
    "assault": 55, "murder": 60, "kidnapping": 42, "terrorism": 30,
    # 方案B扩充 (2026-08-19)
    "counterfeiting": 45, "smuggling": 40, "embezzlement": 42,
    "famine_theft": 30, "piracy": 35, "lynching": 38, "heresy": 40,
    "desertion": 45, "grave_robbery": 30, "marriage_fraud": 45,
    "forgery": 42,
}
_CRIME_SOLVE_BASE.update(_CRIME_BIG_SOLVE_BASE)
_POLICE_LAW_SOLVE = {
    "law_no_police": -25, "law_local_police": 0,
    "law_dedicated_police": 10, "law_militarized_police": 15,
}
_INTERNAL_LAW_SOLVE = {
    "law_no_home_affairs": 0, "law_national_guard": 5,
    "law_secret_police": 15, "law_shinsengumi": 15,
    "law_guaranteed_liberties": -10,
}
_CLASS_SOLVE_VICTIM = {"upper_class": 10, "middle_class": 2, "lower_class": -4}
_CLASS_SOLVE_MURDERER = {"upper_class": -12, "middle_class": -3,
                         "lower_class": 3}

# 判决判定: 基础刑量 (按案件类型) 与身份/法律/政体修正
_CRIME_VERDICT_BASE = {
    "theft": 30, "blackmail": 45, "robbery": 50, "arson": 55,
    "assault": 50, "murder": 80, "kidnapping": 70, "terrorism": 90,
    # 方案B扩充: 伪钞接近叛国从重; 其余按欺诈/习俗/军纪分层
    "counterfeiting": 80, "smuggling": 45, "embezzlement": 55,
    "famine_theft": 30, "piracy": 60, "lynching": 45, "heresy": 65,
    "desertion": 50, "grave_robbery": 45, "marriage_fraud": 35,
    "forgery": 40,
}
_CRIME_VERDICT_BASE.update(_CRIME_BIG_VERDICT_BASE)
_CLASS_VERDICT_MURDERER = {"upper_class": -10, "middle_class": 0,
                           "lower_class": 10}
_CLASS_VERDICT_VICTIM = {"upper_class": 10, "middle_class": 2,
                         "lower_class": -5}
_POLICE_LAW_VERDICT = {
    "law_no_police": -10, "law_local_police": 0,
    "law_dedicated_police": 5, "law_militarized_police": 10,
}
_INTERNAL_LAW_VERDICT = {
    "law_no_home_affairs": 0, "law_national_guard": 5,
    "law_secret_police": 10, "law_shinsengumi": 10,
    "law_guaranteed_liberties": -15,
}
_HARSH_GOVT_LAWS = (
    "law_autocracy", "law_neo_absolutism", "law_bakufu",
    "law_single_party_state", "law_theocracy", "law_elder_council",
    "law_chiefdom",
)

# 档位→数字体系: 各刑种基准区间 (分档低分→高分线性插值);
# life_at 为触发"终身"的判决得分下限。罚金栏为"当地劳动力人均月收入的月数"
# (2026-08-17 实采 10 州: 1853 年全球各州人均月收入约 0.35~1.0 英镑,
#  倍率 2~6/6~18/24~72 个月既成比例又不至于写成天文数字);
# 判决时按 月数 × 人均月收入 换算为金额 (币种随国家动态取) 直接入判词。
_PENAL_NUMERIC = {
    "监禁": {"lenient": (1, 3, None), "standard": (5, 12, None),
             "harsh": (15, 25, 84)},
    "苦役": {"lenient": (1, 2, None), "standard": (4, 10, None),
             "harsh": (12, 20, 84)},
    "流放": {"lenient": (3, 5, None), "standard": (8, 15, None),
             "harsh": (18, 25, 80)},
    "鞭笞": {"lenient": (20, 40, None), "standard": (50, 80, None),
             "harsh": (100, 150, None)},
    "罚金": {"lenient": (2, 6, None), "standard": (6, 18, None),
             "harsh": (24, 72, None)},
}
# 各体系在各档位的默认刑种; customary 体系不产生数字刑期
_PENAL_FORM_BY_ORIENTATION = {
    "death_corporal": {"lenient": "鞭笞", "standard": "苦役",
                       "harsh": "苦役", "capital": "死刑"},
    "imprisonment": {"lenient": "罚金", "standard": "监禁",
                     "harsh": "监禁", "capital": "死刑"},
    "exile": {"lenient": "罚金", "standard": "流放",
              "harsh": "流放", "capital": "死刑"},
    "fine": {"lenient": "罚金", "standard": "罚金",
             "harsh": "罚金", "capital": "死刑"},
    "customary": {"lenient": "赔偿了结", "standard": "鞭笞或放逐",
                  "harsh": "放逐出籍", "capital": None},
}
# 档位分数边界 (用于插值)
_PENAL_TIER_BOUNDS = {"lenient": (0, 40), "standard": (40, 65),
                      "harsh": (65, 85)}
_CRIME_SOLVE_TIER_ZH = {
    "convicted": "破案定罪",
    "acquitted": "破案未定罪",
    "unsolved": "悬案未破",
}
_VERDICT_TIER_ZH = {
    "lenient": "从轻处置", "standard": "常规刑罚",
    "harsh": "从重严惩", "capital": "极刑（死刑）",
}


def _crime_penal_framework(laws):
    """现行法律 → 刑罚体系取向 (主导 + 辅取向 + 死刑可用性 + 依据法律)。
    纯函数; 得分全 0 时给中立默认「监禁为主」。"""
    from journal import law_zh
    laws = set(laws or [])
    scores = {k: 0 for k in _PENAL_ORIENTATIONS}
    contrib = []
    for keys, weights in _PENAL_FRAMEWORK_WEIGHTS:
        hit = next((l for l in keys if l in laws), None)
        if hit is None:
            continue
        for k, w in weights.items():
            scores[k] += w
        contrib.append((hit, sum(abs(w) for w in weights.values())))
    order = sorted(scores.items(), key=lambda kv: (kv[1], kv[0]),
                   reverse=True)
    dominant = order[0][0]
    secondary = None
    for k, v in order[1:]:
        if v > 0 and v >= order[0][1] * 0.6:
            secondary = k
            break
    if order[0][1] <= 0:
        dominant = "imprisonment"
        secondary = None
    contrib.sort(key=lambda x: x[1], reverse=True)
    basis = "、".join(law_zh(l) for l, _w in contrib[:4])
    return {
        "dominant": dominant,
        "secondary": secondary,
        "scores": scores,
        # 死刑可用性: 19 世纪大部分国家保留死刑, 默认可用, 仅少数条件禁用:
        #   - 无政府 (无刑可执);
        #   - 共和制 + 普选/普查投票 + 保障自由 (完备废死改革组合)。
        "death_available": not (
            "law_anarchy" in laws
            or (("law_presidential_republic" in laws
                 or "law_parliamentary_republic" in laws
                 or "law_council_republic" in laws)
                and ("law_universal_suffrage" in laws
                     or "law_census_voting" in laws)
                and "law_guaranteed_liberties" in laws)
        ),
        "basis": basis,
    }


def _penal_orientation_text(fw):
    """框架 → 自然语言取向, 如「以监禁为主，辅以罚金」。"""
    txt = _PENAL_ORIENTATION_ZH[fw["dominant"]]
    if fw["secondary"]:
        txt += "，辅以" + _PENAL_ORIENTATION_SHORT[fw["secondary"]]
    return txt


def _crime_is_slave(pop):
    return (pop or {}).get("type") == "slaves"


def _crime_pop_weekly_income(pop):
    """POP 每周收入: weekly_budget 正分量之和 (与家庭采访同口径,
    journal_save.py 家庭采访注释: 收入分量 0/2/4/5/6 及补充收入分量)。
    旧存档标量 (正数) 兼容; 无收入返回 None。"""
    wb = (pop or {}).get("weekly_budget")
    if isinstance(wb, list):
        vals = [v for v in wb if isinstance(v, (int, float)) and v > 0]
        return sum(vals) if vals else None
    if isinstance(wb, (int, float)) and wb > 0:
        return wb
    return None


def _crime_state_avg_weekly_income(pops, state_id):
    """该州劳动力人均每周收入 = Σ(POP周收入) / Σ(POP劳动力)。
    weekly_budget 是 POP 总额 (非人均), 故不再按劳动力二次加权;
    州内无有效收入样本返回 None。"""
    total_inc = 0.0
    total_wf = 0.0
    for _pid, obj in (pops or {}).items():
        if obj.get("location") != state_id:
            continue
        wf = obj.get("workforce")
        inc = _crime_pop_weekly_income(obj)
        if not isinstance(wf, (int, float)) or wf <= 0 or not inc:
            continue
        total_wf += wf
        total_inc += inc
    if total_wf <= 0:
        return None
    return total_inc / total_wf


def _crime_slavery_active(laws):
    laws = set(laws or [])
    return bool(laws & {"law_legacy_slavery", "law_debt_slavery",
                        "law_slave_trade", "law_colonial_slavery"})


def _crime_solve_assessment(case, laws, insts, victim, murderer, witness):
    """破案判定: 0~100 分 → 破案定罪 / 破案未定罪 / 悬案未破。"""
    laws = set(laws or [])
    crime = case["crime_type"]
    political = (crime == "terrorism" or case.get("motive") == "political")
    score = _CRIME_SOLVE_BASE.get(crime, 40)
    score += _POLICE_LAW_SOLVE.get(
        next((l for l in _POLICE_LAW_SOLVE if l in laws), None), 0)
    intl = next((l for l in _INTERNAL_LAW_SOLVE if l in laws), None)
    if intl:
        score += _INTERNAL_LAW_SOLVE[intl] * (1.5 if political else 0.5)
    score += (insts.get("institution_police") or 0) * 3
    score += (insts.get("institution_home_affairs") or 0) * 1.5
    score += _CLASS_SOLVE_VICTIM.get(_pool_pop_class(victim), 0)
    score += _CLASS_SOLVE_MURDERER.get(_pool_pop_class(murderer), 0)
    v_acc = _crime_acceptance_rank(victim)
    m_acc = _crime_acceptance_rank(murderer)
    if v_acc is not None:
        score -= v_acc * 4
    if m_acc is not None:
        score += m_acc * 4
    if witness.get("location") == victim.get("location"):
        score += 8
    if witness.get("workplace") == victim.get("workplace"):
        score += 12
    if _crime_is_slave(murderer) and _crime_slavery_active(laws):
        score += 10
    if crime == "terrorism":
        rad = (case.get("movement") or {}).get("radicalism")
        if isinstance(rad, (int, float)):
            score += -5 if rad >= 60 else (5 if rad <= 30 else 0)
    score += _CRIME_SOLVE_BONUS
    score = max(0, min(100, score))
    tier = ("convicted" if score >= _CRIME_CONVICT_SCORE
            else "acquitted" if score >= _CRIME_ACQUIT_SCORE else "unsolved")
    return {"score": round(score, 1), "tier": tier}


def _crime_outcome_reason(tier, police_lv, outcome=None):
    """破案结果的一句话说明 (以执法机构档位点缀, 其余模板化)。
    outcome 带 miscarriage (framed=蒙冤开释 / wrongful=错判昭雪) 时切换对应口径。"""
    misc = (outcome or {}).get("miscarriage")
    cname = (outcome or {}).get("culprit_name")
    if tier == "unsolved":
        return "线索寥寥，侦办乏力，案件悬而未决，真凶逍遥法外。"
    if tier == "acquitted":
        if misc == "framed":
            return (f"犯罪嫌疑人虽被锁定，然实系无辜蒙冤——真凶{cname or '另有其人'}"
                    "仍逍遥法外，或有攀诬顶罪、屈打成招之弊。")
        return "犯罪嫌疑人虽被锁定，然证据不足或贵势庇护，法庭宣告无罪开释。"
    if misc == "wrongful":
        return (f"执法机构{police_lv}，案件告破，犯罪嫌疑人缉拿归案并移送审判；"
                f"然后查真凶{cname or '另有其人'}落网，原判系错判，冤案昭雪。")
    return f"执法机构{police_lv}，案件告破，犯罪嫌疑人缉拿归案并移送审判。"


def _crime_pick_culprit(case, pops, rnd, used_pids=None):
    """蒙冤/错判结局的真凶 (第四人): 与嫌疑人同州, 排除三角色与专版已占用 POP。
    无候选时返回 None (结局不点名真凶, 写「真凶身份未明」)。"""
    used = set(used_pids or set())
    for key in ("victim", "murderer", "witness"):
        p = case.get(key)
        if p:
            used.add(p[0])
    for vp in (case.get("victims") or []):
        used.add(vp[0])
    sid = ((case.get("murderer") or ({}, {}))[1] or {}).get("location")
    pool = [(pid, o) for pid, o in (pops or {}).items()
            if pid not in used and o.get("location") == sid]
    if not pool:
        pool = [(pid, o) for pid, o in (pops or {}).items() if pid not in used]
    if not pool:
        return None
    return rnd.choice(pool)


def _crime_culprit_name(culprit, female_pct, seed):
    """真凶中文姓名 (确定性种子; 无名池或失败返回 None, 结局以「真凶身份未明」兜底)。"""
    if not culprit:
        return None
    ck = culture_id_to_key(culprit[1].get("culture"))
    if not ck:
        return None
    try:
        return culture_person_name(ck, seed=seed, female_pct=female_pct)
    except Exception:
        return None


def _crime_framing_chance(cfg, laws, insts, case, victim, murderer):
    """蒙冤开释概率: config 默认 0.55, 侦办能力弱/嫌疑人受歧视或下层/无目击物证案件上浮。
    纯函数 (全部来自已播种数据与配置), 同案恒定。"""
    chance = float(cfg.get("crime_framing_chance", 0.55) or 0.55)
    police = next((l for l in _POLICE_LAW_SOLVE if l in (laws or [])), None)
    if police in ("law_no_police", "law_local_police"):
        chance += 0.15
    elif police in ("law_dedicated_police", "law_militarized_police"):
        chance -= 0.1
    chance -= ((insts or {}).get("institution_police") or 0) * 0.03
    m_acc = _crime_acceptance_rank(murderer)
    if m_acc is not None and m_acc >= 2:
        chance += 0.15
    if _pool_pop_class(murderer) == "lower_class":
        chance += 0.1
    if _pool_pop_class(victim) == "upper_class":
        chance += 0.05
    if case.get("crime_type") in ("theft", "robbery", "arson", "smuggling",
                                  "forgery", "counterfeiting"):
        chance += 0.05
    return max(0.35, min(0.9, chance))


def _crime_miscarriage_chance(cfg, laws, insts, case, victim, murderer):
    """错判入狱概率: config 默认 0.16, 侦办能力弱/嫌疑人受歧视或下层时上浮。
    纯函数, 同案恒定。"""
    chance = float(cfg.get("crime_miscarriage_chance", 0.16) or 0.16)
    police = next((l for l in _POLICE_LAW_SOLVE if l in (laws or [])), None)
    if police in ("law_no_police", "law_local_police"):
        chance += 0.08
    m_acc = _crime_acceptance_rank(murderer)
    if m_acc is not None and m_acc >= 2:
        chance += 0.08
    if _pool_pop_class(murderer) == "lower_class":
        chance += 0.06
    if _pool_pop_class(victim) == "upper_class":
        chance += 0.04
    return max(0.02, min(0.5, chance))


def _crime_verdict_severity(case, laws, victim, murderer):
    """判决轻重: 0~100 分 (越高越重)。纯函数。"""
    laws = set(laws or [])
    crime = case["crime_type"]
    score = _CRIME_VERDICT_BASE.get(crime, 40)
    score += _CLASS_VERDICT_MURDERER.get(_pool_pop_class(murderer), 0)
    score += _CLASS_VERDICT_VICTIM.get(_pool_pop_class(victim), 0)
    v_acc = _crime_acceptance_rank(victim)
    m_acc = _crime_acceptance_rank(murderer)
    if v_acc is not None:
        score -= v_acc * 4
    if m_acc is not None:
        score += m_acc * 5
    score += _POLICE_LAW_VERDICT.get(
        next((l for l in _POLICE_LAW_VERDICT if l in laws), None), 0)
    score += _INTERNAL_LAW_VERDICT.get(
        next((l for l in _INTERNAL_LAW_VERDICT if l in laws), None), 0)
    if any(l in laws for l in _HARSH_GOVT_LAWS):
        score += 8
    elif any(l in laws for l in ("law_monarchy", "law_social_monarchy")):
        score += 3
    if case.get("motive") == "political":
        score += 10
    if crime == "terrorism":
        score += 15
    return max(0, min(100, score))


def _crime_verdict_tier(severity, fw, case, laws):
    """判决得分 → 档位。极刑闸门: 须死刑可用 (或异议非法下的政治案),
    且案件为凶杀/恐怖主义 (异议非法下的政治案可突破罪种限制)。"""
    laws = set(laws or [])
    if severity >= 85:
        political = (case.get("motive") == "political"
                     or case["crime_type"] == "terrorism")
        outlawed = "law_outlawed_dissent" in laws
        death_ok = fw["death_available"] or (political and outlawed)
        eligible = (case["crime_type"] in ("murder", "terrorism")
                    or case["crime_type"] in CRIME_BIG_TYPES
                    or (political and outlawed))
        if death_ok and eligible:
            return "capital"
        return "harsh"
    if severity >= 65:
        return "harsh"
    if severity >= 40:
        return "standard"
    return "lenient"


def _crime_verdict_reason(case, tier, murderer):
    """判决理由一行 (身份/政治因素点缀)。"""
    bits = []
    cls = _pool_pop_class(murderer)
    if cls == "upper_class":
        bits.append("犯罪嫌疑人出身上层，有势可倚")
    elif cls == "lower_class":
        bits.append("犯罪嫌疑人出身下层，无势可倚")
    m_acc = _crime_acceptance_rank(murderer)
    if m_acc is not None and m_acc >= 2:
        bits.append("犯罪嫌疑人在当地备受歧视")
    if case.get("motive") == "political" or case["crime_type"] == "terrorism":
        bits.append("案涉政治")
    zh = {"lenient": "轻", "standard": "常例", "harsh": "重",
          "capital": "极"}[tier]
    why = "、".join(bits[:2]) if bits else "本案情节"
    return f"依据现行刑法框架，综合考虑{why}，从{zh}判决。"


def _crime_sentence(case, laws, fw, severity, tier, murderer, victim,
                    fine_monthly=None, unit="英镑", rate=None):
    """破案定罪后的最终判决: 档位 × 刑种 × 数字 (基准区间按得分插值)。
    奴隶/习惯法体系走特别条款, 不产生程序化刑期。"""
    laws = set(laws or [])
    if _crime_is_slave(murderer) and _crime_slavery_active(laws):
        return "犯罪嫌疑人身为奴隶，不受常规审判，交由主人或官府体罚处置。"
    if fw["dominant"] == "customary":
        form = ("放逐出籍" if tier == "capital"
                else _PENAL_FORM_BY_ORIENTATION["customary"][tier])
        return f"依宗族村社公议，判处{form}。"
    if tier == "capital":
        return "判处死刑。"
    form = _PENAL_FORM_BY_ORIENTATION[fw["dominant"]][tier]
    # 赎买条款: 罚金主导或寡头/财产投票/地产投票体系下, 上层嫌疑人可罚金折赎
    redemption = (tier in ("lenient", "standard")
                  and _pool_pop_class(murderer) == "upper_class"
                  and (fw["dominant"] == "fine"
                       or bool(laws & {"law_oligarchy", "law_wealth_voting",
                                       "law_landed_voting"})))
    suffix = "（罚金折赎）" if redemption else ""
    if redemption:
        form = "罚金"
    lo, hi, life_at = _PENAL_NUMERIC[form][tier]
    tlo, thi = _PENAL_TIER_BOUNDS[tier]
    pos = max(0.0, min(1.0, (severity - tlo) / (thi - tlo)))
    if life_at is not None and severity >= life_at:
        head = {"监禁": "终身监禁", "苦役": "终身苦役",
                "流放": "终身流放"}.get(form)
        if head:
            return f"判处{head}{suffix}。"
    if form == "罚金":
        months = int(round(lo + pos * (hi - lo)))
        amount = None
        if fine_monthly is not None and fine_monthly > 0:
            amount = fine_monthly * months
        else:
            own = _crime_pop_weekly_income(murderer)
            if own is not None:
                # weekly_budget 是 POP 总额, 罚金基准按人均月收入折算,
                # 与 fine_monthly (州人均月薪) 口径一致。
                mwf = (murderer or {}).get("workforce")
                if isinstance(mwf, (int, float)) and mwf > 0:
                    own = own / mwf
                amount = own * 52 / 12 * months
        if amount is not None:
            return f"判处罚金{format_money(amount, unit, rate)}{suffix}。"
        return f"判处罚金，数额以家资折抵{suffix}。"
    if form == "鞭笞":
        n = int(round(lo + pos * (hi - lo)))
        return f"判处鞭笞{n}下{suffix}。"
    n = int(round(lo + pos * (hi - lo)))
    return f"判处{form}{n}年{suffix}。"


def _pool_crime_data(melted, snap, ctx, rnd, country, cid, data):
    """罪案与法网: 每期一桩案件 + 3个居民(受害者/犯罪嫌疑人/证人) + 法律机构。
    案件类型: 凶杀/纵火/故意伤害/勒索/抢劫/盗窃/绑架/恐怖主义(激进派);
    案发地为受害者工作建筑所在聚落; 法律与机构等级一律自然语言。
    (原入口, 输出 5 板块; 保持与历史版本一致的种子与板块结构)"""
    return _pool_crime_case(melted, snap, ctx, rnd, country, cid, data,
                            profile="full")


def _pool_crime_big_data(melted, snap, ctx, rnd, country, cid, data):
    """社会与法专版·大案: 大案类型/动机/案发现场/诡计 + 5 板块素材。"""
    return _pool_crime_case(melted, snap, ctx, rnd, country, cid, data,
                            profile="big",
                            used_pids=data.setdefault("_crime_used_pids", set()))


def _pool_crime_small_data(melted, snap, ctx, rnd, country, cid, data):
    """社会与法专版·小案: 3 板块素材 (案件简报/街头反响/法网收束)。
    同一专版内两个小案以 data["_crime_small_index"] 区分种子, 保证各异。"""
    n = data.get("_crime_small_index", 0)
    small_key = ("crime_small_a", "crime_small_b")[n % 2]
    data["_crime_small_index"] = n + 1
    return _pool_crime_case(melted, snap, ctx, rnd, country, cid, data,
                            profile="small", small_key=small_key,
                            used_pids=data.setdefault("_crime_used_pids", set()))


def _pool_crime_case(melted, snap, ctx, rnd, country, cid, data,
                     profile="full", small_key=None, used_pids=None):
    """罪案与法网数据核心: 按 profile 产出板块素材。
    profile:
      "full"  → 原罪案与法网 5 板块 (case/victim/perpetrator/justice/impact);
      "big"   → 社会与法专版·大案 5 板块 (同 key, 大案类型/动机/场景/诡计);
      "small" → 社会与法专版·小案 3 板块 (brief/street/close)。
    种子: full=(年|crime|国), big=(年|crime_big|国), small=(年|small_key|国),
    同年同国恒定。used_pids 为专版已占用 POP 集合 (构建期写入, 防三案重叠)。"""
    if not cid:
        return None
    from journal import law_zh
    year = snap.get("year") or 0
    if profile == "big":
        rnd = random.Random(f"{year}|crime_big|{cid}")
    elif profile == "small":
        rnd = random.Random(f"{year}|{small_key or 'crime_small_a'}|{cid}")
    else:
        rnd = random.Random(f"{year}|crime|{cid}")
    loc = _load_loc_all()
    state_ids = _pool_state_ids(snap)
    pops = ctx.player_pops(state_ids)
    _bs, _bmap, objs = ctx.buildings_index(state_ids)
    unit = currency_unit(country_obj=country)
    # 法律/科技/市价 预取一次, 案件抽取与三层引擎共用, 避免重复扫描存档
    laws = query_laws(melted, cid)
    techs = _country_technologies(melted, cid)
    price_map = _market_price_map(melted, country)
    if profile == "big":
        case = _crime_pick_big_case(melted, snap, ctx, rnd, cid, pops, objs,
                                    used_pids=used_pids, unit=unit)
    else:
        case = _crime_pick_case(melted, snap, ctx, rnd, cid, pops, objs,
                                used_pids=used_pids, laws=laws, techs=techs)
    if not case:
        return None
    victim, murderer, witness = (case["victim"], case["murderer"],
                                 case["witness"])
    extra_victims = case.get("victims") or []
    if extra_victims and extra_victims[0][0] == victim[0]:
        extra_victims = extra_victims[1:]
    # 大案/专版路径没有在抽取期播种时节/产业, 这里补齐 (方案C)
    if case.get("season") is None:
        month = rnd.randint(1, 12)
        case["month"] = month
        case["season"] = ("春" if month <= 3
                          else "夏" if month <= 6
                          else "秋" if month <= 9 else "冬")
        case["time"] = rnd.choice(_CRIME_TIMES)
        case["industry"] = _crime_state_industry_zh(
            ctx, victim[1].get("location"), objs)
    vbid = victim[1].get("workplace")
    vobj = objs.get(vbid) or {}
    bzh, vhub, vstate, vcat = (_crime_workplace_ctx(ctx, vobj) if vbid in objs
                               else ("未知建筑", None,
                                     ctx.state_zh(victim[1].get("location")),
                                     None))
    place = vhub or vstate or "本地"
    hub_label = _crime_hub_label(vcat)
    if profile == "big":
        crime_zh = CRIME_BIG_TYPE_ZH.get(case["crime_type"],
                                         case["crime_type"])
    else:
        crime_zh = CRIME_TYPE_ZH.get(case["crime_type"], case["crime_type"])
        if case.get("subtype"):
            crime_zh += ("（" + CRIME_TERROR_SUBTYPE_ZH.get(
                case["subtype"], case["subtype"]) + "）")
    scene = case["scene"]
    female_pct = women_law_female_pct(snap.get("women_law"))
    names = _crime_role_names(case, rnd, female_pct=female_pct)
    # 刺杀/政治绑架: 受害者用存档角色真名, 不再程序取名
    char_t = case.get("char_target")
    if char_t and char_t.get("name"):
        names["受害者"] = (None, char_t["name"])
    # 其余受害者姓名 (独立种子, 与三角色姓名互不干扰, 同年稳定)
    if profile == "big":
        extra_seed = f"{year}|crime_big|extra|{cid}"
    elif profile == "small":
        extra_seed = f"{year}|{small_key or 'crime_small_a'}|extra|{cid}"
    else:
        extra_seed = f"{year}|crime|extra|{cid}"
    extra_names = []
    if extra_victims:
        rnd2 = random.Random(extra_seed)
        for vp in extra_victims:
            ck = culture_id_to_key(vp[1].get("culture"))
            if not ck:
                extra_names.append((None, None))
                continue
            gender = ("female" if (female_pct is not None
                                   and rnd2.random() < female_pct)
                      else "male")
            extra_names.append(_crime_make_name(ck, rnd2, gender=gender))
    mov_line = ""
    mv = case.get("movement")
    if mv and mv.get("name"):
        import movement_slogans as _ms
        act = (f"，当前处于「{mv['activism']}」状态"
               if mv.get("activism") else "")
        mov_line = (f"犯罪嫌疑人参与的抗议政治运动：{_movement_phrase(mv)}{act}。")
        _bg = []
        _cg = _ms.describe_govt_stance(mv, laws, include_means=False)
        if _cg:
            _bg.append(f"该运动{_cg}")
        _cevs = _ms.format_movement_events(mv, limit=1)
        if _cevs:
            _bg.append(f"近期动态：{_cevs[0]}")
        _cld = _ms.describe_movement_leaders(mv, compact=False)
        if _cld:
            _bg.append(_cld)
        if _bg:
            mov_line += "\n" + "；".join(_bg) + "。"
        _msl = _format_movement_slogan_line(
            mv, snap, max_count=2, seed_tag=f"crime_susp|{case.get('state_id') or ''}")
        if _msl:
            mov_line += f"\n{_msl}"
    # 法律与机构 (需求: Policing / Internal Security 法律 + 两机构自然语言等级)
    policing = next((l for l in _POOL_POLICING_LAWS if l in laws), None)
    internal = next((l for l in _POOL_INTERNAL_SECURITY_LAWS if l in laws), None)
    insts = _country_institution_levels(melted, cid) or {}
    # 存档无该机构条目即未投入, 按 0 级「尚未设立」处理
    police_lv = _journal._institution_level_zh(insts.get("institution_police", 0))
    home_lv = _journal._institution_level_zh(insts.get("institution_home_affairs", 0))
    # 罚金基准线: 案发地所在州劳动力人均月收入 (weekly_budget 正分量 / 劳动力)
    _state_avg_w = _crime_state_avg_weekly_income(
        pops, victim[1].get("location"))
    fine_monthly = (_state_avg_w * 52 / 12
                    if _state_avg_w is not None else None)
    # 刑法框架 / 破案 / 判决 三层引擎 (config crime_outcome_engine=false 关闭)
    outcome = None
    trick = None
    culprit = None        # 蒙冤/错判结局的第四人「真凶」 (引擎外初始化, 供角色表使用)
    culprit_name = None
    miscarriage = None
    try:
        from journal import load_config
        _cfg = load_config()
    except Exception:
        _cfg = {}
    if _cfg.get("crime_outcome_engine", True):
        # 诡计: 识字档解锁, 生效与否由案发州动乱度 × 警察机构等级决定
        if _cfg.get("crime_trick_enabled", True):
            try:
                trick = _crime_pick_trick(
                    case, murderer[1], snap, ctx, cid, insts, _bmap, objs,
                    chance=float(_cfg.get("crime_trick_chance", 0.6) or 0.6),
                    female_pct=female_pct)
            except Exception as e:
                print(f"[crime-trick] 诡计生成失败, 按无诡计处理: {e}")
                trick = None
        fw = _crime_penal_framework(laws)
        solve = _crime_solve_assessment(case, laws, insts, victim[1],
                                        murderer[1], witness[1])
        if trick:
            solve["score"] = max(0.0, min(100.0,
                                          solve["score"] + trick["solve_delta"]))
            solve["tier"] = ("convicted" if solve["score"] >= _CRIME_CONVICT_SCORE
                             else "acquitted" if solve["score"] >= _CRIME_ACQUIT_SCORE
                             else "unsolved")
        outcome = {
            "framework": _penal_orientation_text(fw),
            "basis": fw["basis"],
            "death_available": fw["death_available"],
            "fine_baseline_monthly": round(fine_monthly, 3)
            if fine_monthly is not None else None,
            "solve_score": solve["score"],
            "solve_tier": solve["tier"],
            "sentence": None,
        }
        # 蒙冤结局 (2026): 无罪开释中抽「无辜蒙冤被诬」, 定罪中抽「错判入狱」;
        # 两种结局都带出第四人「真凶」 (独立种子, 不扰动主 rnd 序列, 同年恒定)
        culprit = None
        culprit_name = None
        miscarriage = None
        if (_cfg.get("crime_framing_enabled", True)
                and _cfg.get("crime_miscarriage_enabled", True)):
            misc_seed = f"{year}|crime_misc|{cid}|{profile}"
            if small_key:
                misc_seed += f"|{small_key}"
            misc_rnd = random.Random(misc_seed)
            if solve["tier"] == "acquitted":
                if misc_rnd.random() < _crime_framing_chance(
                        _cfg, laws, insts, case, victim[1], murderer[1]):
                    miscarriage = "framed"
                    culprit = _crime_pick_culprit(case, pops, misc_rnd, used_pids)
            elif solve["tier"] == "convicted":
                if misc_rnd.random() < _crime_miscarriage_chance(
                        _cfg, laws, insts, case, victim[1], murderer[1]):
                    miscarriage = "wrongful"
                    culprit = _crime_pick_culprit(case, pops, misc_rnd, used_pids)
        if culprit:
            culprit_name = _crime_culprit_name(
                culprit, female_pct,
                f"{misc_seed}|name|{culprit[0]}")
        outcome["miscarriage"] = miscarriage
        outcome["culprit_name"] = culprit_name
        if solve["tier"] == "convicted":
            severity = _crime_verdict_severity(case, laws, victim[1],
                                               murderer[1])
            if trick:
                severity = max(0, min(100,
                                      severity + trick["severity_delta"]))
            if extra_victims:
                # 大案多名受害者: 每多 1 名受害者量刑 +4 (连环/毒杀系列案更重)
                severity = max(0, min(100,
                                      severity + 4 * len(extra_victims)))
            tier = _crime_verdict_tier(severity, fw, case, laws)
            sentence = _crime_sentence(case, laws, fw, severity, tier,
                                       murderer[1], victim[1],
                                       fine_monthly=fine_monthly, unit=unit, rate=_fx_rate(snap, unit))
            outcome["severity"] = severity
            outcome["verdict_tier"] = tier
            outcome["sentence"] = sentence
            if miscarriage == "wrongful":
                verdict_line = (f"判决：{sentence}（后查真凶另有其人："
                                f"{culprit_name or '身份未明'}，原判系错判，"
                                "冤情昭雪）")
                verdict_reason = (_crime_verdict_reason(case, tier, murderer[1])
                                  + "后经复查，真凶另有其人，原判撤销、冤案昭雪。")
            else:
                verdict_line = f"判决：{sentence}"
                verdict_reason = _crime_verdict_reason(case, tier, murderer[1])
        elif solve["tier"] == "acquitted":
            outcome["verdict_tier"] = "acquitted"
            if miscarriage == "framed":
                outcome["verdict_summary"] = (
                    f"无罪开释（蒙冤被诬，真凶{culprit_name or '身份未明'}仍在逃）"
                )
                verdict_line = (f"判决：无罪开释（犯罪嫌疑人实系无辜蒙冤——"
                                f"真凶另有其人：{culprit_name or '身份未明'}，"
                                "仍逍遥法外）。")
                verdict_reason = ("依据现行刑法框架，真凶另有其人，"
                                  "犯罪嫌疑人系被诬陷、攀诬顶罪的无辜者。")
            else:
                outcome["verdict_summary"] = "无罪开释（证据不足或贵势庇护）"
                verdict_line = ("判决：无罪开释（犯罪嫌疑人身份已查明，"
                                "然证据不足或贵势庇护）。")
                verdict_reason = "依据现行刑法框架，证据不足以定罪。"
        else:
            outcome["verdict_tier"] = "unsolved"
            outcome["verdict_summary"] = "案件未破，悬案收束"
            verdict_line = "判决：无（案件未破，悬案收束）。"
            verdict_reason = "案件未破，无从审理。"
        if trick:
            outcome["trick"] = trick

    # 结局行: 开篇/受害者/犯罪嫌疑人板块都带上, 避免模型自行了结案件
    outcome_line = ""
    if outcome:
        outcome_line = (
            f"本案结局：{_CRIME_SOLVE_TIER_ZH[outcome['solve_tier']]}"
            f"——{_crime_outcome_reason(outcome['solve_tier'], police_lv, outcome)}；"
            "正文按此结局收束，庭审与判决详情由《法网与衙门》板块叙述。"
        )

    # 方案A 证据卡 + 方案C 风味素材 (确定性: 全部来自已播种的 case/pops/市价)
    gm = build_goods_map()
    freq = _crime_good_freq(pops, ctx, price_map)
    profiles = {k: _crime_consumption_profile(ctx, pop[1], price_map)
                for k, pop in (("victim", victim), ("murderer", murderer),
                               ("witness", witness))}
    for i, vp in enumerate(extra_victims):
        profiles[f"extra{i}"] = _crime_consumption_profile(
            ctx, vp[1], price_map)
    ev_full = _crime_evidence_lines(case, profiles, freq, price_map, objs,
                                    vbid, ctx, techs, laws, outcome, trick,
                                    gm, scope="full")
    ev_suspect = _crime_evidence_lines(case, profiles, freq, price_map, objs,
                                       vbid, ctx, techs, laws, outcome, trick,
                                       gm, scope="suspect")
    ev_impact = _crime_evidence_lines(case, profiles, freq, price_map, objs,
                                      vbid, ctx, techs, laws, outcome, trick,
                                      gm, scope="impact")
    role_extra = _crime_role_extra_lines(case, snap, ctx)
    flavor = _crime_case_flavor_lines(case, pops, ctx, price_map, snap,
                                      unit=unit)
    if case.get("crime_type") == "smuggling":
        sm = _crime_top_smuggle_good(price_map)
        if sm:
            flavor.append(sm)
    nv_note = _crime_nonviolence_note(case["crime_type"], case.get("subtype"))

    def _role_line(pop, role):
        if role == "受害者" and char_t and char_t.get("name"):
            bits = [char_t["name"]]
            if char_t.get("role_zh"):
                bits.append(char_t["role_zh"])
            if char_t.get("ideology"):
                bits.append(char_t["ideology"])
            if char_t.get("culture"):
                bits.append(char_t["culture"])
            if char_t.get("home_region"):
                bits.append("家乡" + char_t["home_region"])
            return f"- 【受害者】{'，'.join(bits)}。"
        txt = _pool_pop_text(pop[0], pop[1], ctx, loc, unit=unit,
                             literacy_band=True, snap=snap)
        nm = (names.get(role) or (None, None))[1]
        return f"- 【{role}】{nm}，{txt}" if nm else f"- 【{role}】{txt}"

    # 案件概要: 每个板块都重述案件类型/案发地/场景, 避免后续板块只看摘要而写串
    if profile == "big":
        case_head = (
            f"本期罪案特稿：一桩{crime_zh}案（社会与法专版·头版大案）。"
            f"案发地：{place}；"
            f"案发现场为{scene}。"
            "案件发生在本刊的平行世界中，与现实人物、地名无关。"
        )
    elif profile == "small":
        case_head = (
            f"本期罪案特稿：一桩{crime_zh}案（社会与法专版·案情简报）。"
            f"案发地：{place}；"
            f"案发现场为{scene}。"
            + (nv_note if nv_note else "")
        )
    else:
        case_head = (
            f"本期罪案特稿：一桩{crime_zh}案。"
            f"案发地：{place}；案发现场为{scene}。"
            + (nv_note if nv_note else "")
        )
    name_rule = ""
    if profile != "big":
        if not all((names.get(r) or (None, None))[1]
                   for r in ("受害者", "犯罪嫌疑人", "证人")):
            name_rule = ("姓名未给出时，以「受害者」「犯罪嫌疑人」「证人」"
                         "及职业身份代称。")
    # 蒙冤/错判结局: 第四人「真凶」(蒙冤开释案为逍遥法外的真凶, 错判昭雪案为
    # 后来落网的真凶); 真凶姓名已给定, 全篇须原样使用并体现其下落
    culprit_line = ""
    if culprit:
        ctxt = _pool_pop_text(culprit[0], culprit[1], ctx, loc, unit=unit,
                              literacy_band=True, snap=snap)
        if culprit_name:
            culprit_line = f"\n- 【真凶】{culprit_name}，{ctxt}"
        else:
            culprit_line = f"\n- 【真凶】{ctxt}"
            name_rule += "真凶姓名未给出时以「真凶」代称。"
    # 全角色表: 每个板块都原样附带, 防止模型在分板块写作时互换角色
    role_table = (
        "全篇" + ("四角色身份固定" if culprit else "三角色身份固定")
        + (("；" + name_rule) if name_rule else "")
        + "：\n"
        + _role_line(victim, "受害者") + "\n"
        + _role_line(murderer, "犯罪嫌疑人") + "\n"
        + _role_line(witness, "证人")
        + culprit_line
    )
    extra_victim_lines = []
    for i, (vp, nm) in enumerate(zip(extra_victims, extra_names), 1):
        txt = _pool_pop_text(vp[0], vp[1], ctx, loc, unit=unit,
                             literacy_band=True, snap=snap)
        nm_zh = (nm or (None, None))[1]
        label = f"受害者{'甲乙丙'[i - 1]}"
        extra_victim_lines.append(
            f"- 【{label}】{nm_zh}，{txt}" if nm_zh
            else f"- 【{label}】{txt}")
    if profile == "small":
        brief_lines = [case_head, role_table]
        if extra_victim_lines:
            brief_lines.append("其余受害者：")
            brief_lines.extend(extra_victim_lines)
        brief_lines.append(f"动机：{case['motive_text']}")
        if mov_line:
            brief_lines.append(mov_line)
        if case["crime_type"] == "kidnapping" \
                or case.get("subtype") == "political_kidnapping":
            ransom = _crime_ransom_amount(victim[1], rnd, unit, _fx_rate(snap, unit))
            if ransom:
                brief_lines.append(ransom)
                if case.get("subtype") == "political_kidnapping":
                    brief_lines.append("绑匪另提政治条件，以要员安全为质。")
        brief_lines.extend(ev_full)
        brief_lines.extend(role_extra)
        brief_lines.extend(flavor)
        if outcome_line:
            brief_lines.append(outcome_line)
        brief_lines.append(
            "开篇以《案件简报》体例立起案件：按案件类型简述案发经过。"
        )
        sid2 = victim[1].get("location")
        st_zh = vstate or ctx.state_zh(sid2)
        band_n, band_pct = _crime_turmoil_band(ctx.state_object(sid2))
        lit_pct, unemp_pct = _crime_state_stats(pops, sid2)
        st_line = ((f"案发州：{st_zh}；" if st_zh else "")
                   + f"动乱度：{_CRIME_TURMOIL_ZH[band_n]}"
                   + (f"（激进派占比约{band_pct:.1f}%）" if band_pct >= 0.05 else "")
                   + f"；执法机构投入：{police_lv}；")
        if lit_pct is not None:
            st_line += f"州识字率约{lit_pct:.0f}%"
            if unemp_pct is not None and unemp_pct >= 0.5:
                st_line += f"，州失业率约{unemp_pct:.0f}%"
            st_line += "。"
        mov_info = {mv2.get("id"): mv2
                    for mv2 in (snap.get("political_movements") or [])}
        state_top = _state_top_movement(pops, sid2, mov_info)
        direction = (_crime_impact_direction(outcome, trick)
                     if outcome else None)
        street_lines = [
            "本板块为小案《街头反响》素材：",
            st_line,
        ]
        if outcome:
            street_lines.append(verdict_line)
            street_lines.append(f"判决理由：{verdict_reason}")
            if trick:
                street_lines.append(
                    f"嫌疑人使计：{trick['name']}（嫌疑人识字档：{trick['tier']}），"
                    f"结果：{'诡计得逞' if trick['success'] else '诡计被识破'}。")
        if direction:
            street_lines.append(f"社会舆论方向：{direction}。")
        street_lines.extend(ev_full)
        if state_top and state_top.get("name"):
            _st_ms = ("（正遭当局打压）" if state_top.get("managed_status") == "suppressed"
                      else ("（正获当局扶持）" if state_top.get("managed_status") == "promoted" else ""))
            street_lines.append(
                f"案发州内支持度最高的运动：{_movement_phrase(state_top)}{_st_ms}。")
            _ssl = _format_movement_slogan_line(
                state_top, snap, max_count=1, seed_tag=f"crime_street|{sid}")
            if _ssl:
                street_lines.append(_ssl)
        street_lines.append(
            "写案发后街巷的即时反响：结合本地动乱度、识字率、失业率与舆论方向，"
            "写邻里议论、受害与加害两方家庭的情形。"
        )
        close_lines = [case_head, role_table]
        if policing:
            close_lines.append(f"现行警察机构法律：{law_zh(policing)}。")
        if internal:
            close_lines.append(f"现行国内安全法律：{law_zh(internal)}。")
        close_lines.extend([
            f"执法机构投入：{police_lv}。",
            f"内务机构投入：{home_lv}。",
        ])
        close_lines.extend(ev_full)
        if outcome:
            fw_line = f"现行刑法框架：{outcome['framework']}"
            if outcome.get("basis"):
                fw_line += f"（依据：{outcome['basis']}）"
            close_lines.append(fw_line + "。")
            close_lines.append(
                f"破案结果：{_CRIME_SOLVE_TIER_ZH[outcome['solve_tier']]}——"
                f"{_crime_outcome_reason(outcome['solve_tier'], police_lv, outcome)}")
            close_lines.append(verdict_line)
            close_lines.append(f"判决理由：{verdict_reason}")
            if trick:
                close_lines.append(
                    f"嫌疑人使计：{trick['name']}（嫌疑人识字档：{trick['tier']}），"
                    f"结果：{'诡计得逞' if trick['success'] else '诡计被识破'}。")
        else:
            close_lines.append(
                "本板块写案件进入法网后的收束，写出判决与刑期。"
            )
        close_lines.append(
            "本板块以简报体例收束：刑种、刑期与金额沿用案情所载。"
        )
        ret = {
            "sections": {
                "brief": "\n".join(brief_lines),
                "street": "\n".join(street_lines),
                "close": "\n".join(close_lines),
            },
            "crime_type": case.get("crime_type"),
            "fatal": _crime_is_fatal(case.get("crime_type"), case.get("subtype")),
        }
        if case.get("subtype"):
            ret["subtype"] = case["subtype"]
        if outcome:
            ret["outcome"] = outcome
        return ret

    case_lines = [
        case_head,
        f"受害者工作建筑：{bzh}（位于{place}）。",
        role_table,
        f"动机：{case['motive_text']}",
    ]
    if extra_victim_lines:
        case_lines.append("大案多名受害者：")
        case_lines.extend(extra_victim_lines)
    if mov_line:
        case_lines.append(mov_line)
    if case["crime_type"] == "kidnapping" \
            or case.get("subtype") == "political_kidnapping":
        ransom = _crime_ransom_amount(victim[1], rnd, unit, _fx_rate(snap, unit))
        if ransom:
            case_lines.append(ransom)
            if case.get("subtype") == "political_kidnapping":
                case_lines.append("绑匪另提政治条件，以要员安全为质。")
    tool = _CRIME_TOOL_HINTS.get(murderer[1].get("type"))
    if tool:
        from journal import POP_TYPE_NAMES
        tzh = POP_TYPE_NAMES.get(murderer[1].get("type"),
                                 murderer[1].get("type") or "未知职业")
        case_lines.append(
            f"犯罪嫌疑人职业线索：{tzh}出身，行迹常与{tool[0]}、"
            f"{tool[1]}等物相伴。")
    if trick and trick.get("first_witness"):
        fw2 = trick["first_witness"]
        case_lines.append(
            f"第一目击者：{fw2['name']}（{fw2['identity']}），"
            f"结局：{fw2['status']}。")
    if outcome_line:
        case_lines.append(outcome_line)
    case_lines.extend(ev_full)
    case_lines.extend(role_extra)
    case_lines.extend(flavor)
    if profile == "big":
        case_lines.append(
            f"开篇请立起案发地（{hub_label}）的场景与人物，按大案类型还原案发经过"
            "与多名受害者的先后遭遇。"
        )
    else:
        case_lines.append(
            f"开篇请立起案发地（{hub_label}）的场景与人物，可按案件类型还原案发经过。"
        )
    victim_lines = [
        case_head,
        role_table,
        f"受害者工作建筑：{bzh}（位于{place}）。",
    ]
    if extra_victim_lines:
        victim_lines.append("大案多名受害者：")
        victim_lines.extend(extra_victim_lines)
    victim_lines.extend(ev_full)
    if profile == "big":
        victim_lines.append(
            "本板块从【受害者】与【证人】两位的视角写案发前后的生活、现场与听闻，"
            "多名受害者逐个交代结局（名单中未注明死亡的人物均按安好书写）；"
            "以名单所列的职业/文化/宗教/生活水平塑造人物。"
        )
    else:
        victim_lines.append(
            "本板块从【受害者】与【证人】两位的视角写案发前后的生活、现场与听闻，"
            "以名单所列的职业/文化/宗教/生活水平塑造人物。"
        )
    if outcome_line:
        victim_lines.append(outcome_line)
    perp_lines = [
        case_head,
        role_table,
        f"动机：{case['motive_text']}",
    ]
    if mov_line:
        perp_lines.append(mov_line)
    if profile == "big":
        perp_lines.append(
            "本板块从【犯罪嫌疑人】一人的视角写犯罪嫌疑人的处境与动机："
            "骗保/私奔/丑闻/神秘学献祭/卖尸牟利/遗产债务按上文动机展开；"
            "双重生活案写其公开身份与秘密生活（别名、重婚与第二处住所）。"
        )
    elif case.get("crime_type") == "terrorism":
        _leader_clause = (
            "运动代表人物与具体行动细节用上文所列。"
            if ("运动代表人物" in mov_line)
            else "结合上文所列政治运动主张、口号与具体行动形式展开。"
        )
        perp_lines.append(
            "本板块从【犯罪嫌疑人】一人的视角写犯罪嫌疑人的处境与动机，"
            f"交代其投身的政治运动背景与具体行动形式，{_leader_clause}"
        )
    else:
        perp_lines.append(
            "本板块从【犯罪嫌疑人】一人的视角写犯罪嫌疑人的处境与动机，"
            "经济落差、文化隔阂或个人积怨均按上文动机展开。"
        )
    perp_lines.extend(ev_full)
    if outcome_line:
        perp_lines.append(outcome_line)
    justice_lines = [case_head, role_table]
    if policing:
        justice_lines.append(f"现行警察机构法律：{law_zh(policing)}。")
    if internal:
        justice_lines.append(f"现行国内安全法律：{law_zh(internal)}。")
    justice_lines.extend([
        f"执法机构投入：{police_lv}。",
        f"内务机构投入：{home_lv}。",
    ])
    justice_lines.extend(ev_full)
    if outcome:
        fw_line = f"现行刑法框架：{outcome['framework']}"
        if outcome.get("basis"):
            fw_line += f"（依据：{outcome['basis']}）"
        justice_lines.append(fw_line + "。")
        justice_lines.append(
            f"破案结果：{_CRIME_SOLVE_TIER_ZH[outcome['solve_tier']]}——"
            f"{_crime_outcome_reason(outcome['solve_tier'], police_lv, outcome)}")
        justice_lines.append(verdict_line)
        justice_lines.append(f"判决理由：{verdict_reason}")
        if trick:
            justice_lines.append(
                f"嫌疑人使计：{trick['name']}（嫌疑人识字档：{trick['tier']}），"
                f"结果：{'诡计得逞' if trick['success'] else '诡计被识破'}。")
            if trick.get("first_witness"):
                fw2 = trick["first_witness"]
                justice_lines.append(
                    f"第一目击者：{fw2['name']}（{fw2['identity']}），"
                    f"结局：{fw2['status']}。")
        justice_lines.append(
            "本板块请写案件进入法网后的后续——侦办、缉凶、庭审或悬案收束，"
            "尺度落在上文所列法律与机构之内。"
        )
    else:
        justice_lines.append(
            "本板块请写案件进入法网后的后续——侦办、缉凶、庭审或悬案收束，"
            "尺度落在上文所列法律与机构之内，写出判决与刑期。"
        )
    # ---- 判决之后 (impact): 案件了结后的社会余波素材 ----
    sid2 = victim[1].get("location")
    st_zh = vstate or ctx.state_zh(sid2)
    impact_lines = [
        "本期为案件了结后的社会余波报道：",
    ]
    if outcome:
        impact_lines.append(verdict_line)
        impact_lines.append(f"判决理由：{verdict_reason}")

    if trick:
        impact_lines.append(
            f"嫌疑人使计：{trick['name']}（嫌疑人识字档：{trick['tier']}，"
            f"结果：{'诡计得逞' if trick['success'] else '诡计被识破'}）。")
        if trick.get("first_witness"):
            fw2 = trick["first_witness"]
            impact_lines.append(
                f"第一目击者：{fw2['name']}（{fw2['identity']}），"
                f"结局：{fw2['status']}。")
    band_n, band_pct = _crime_turmoil_band(ctx.state_object(sid2))
    lit_pct, unemp_pct = _crime_state_stats(pops, sid2)
    st_line = ((f"案发州：{st_zh}；" if st_zh else "")
               + f"动乱度：{_CRIME_TURMOIL_ZH[band_n]}"
               + (f"（激进派占比约{band_pct:.1f}%）" if band_pct >= 0.05 else "")
               + f"；执法机构投入：{police_lv}；")
    if lit_pct is not None:
        st_line += f"州识字率约{lit_pct:.0f}%"
        if unemp_pct is not None and unemp_pct >= 0.5:
            st_line += f"，州失业率约{unemp_pct:.0f}%"
        st_line += "。"
    impact_lines.append(st_line)
    nat_parts = []
    rp = snap.get("radicals_pct")
    lp = snap.get("loyalists_pct")
    if rp is not None and rp:
        nat_parts.append(f"全国激进派占比约{rp}%")
    if lp is not None and lp:
        nat_parts.append(f"效忠派约{lp}%")
    fsl = snap.get("free_speech_law")
    if fsl:
        nat_parts.append(f"言论法：{law_zh(fsl)}")
    nlit = snap.get("literacy")
    if nlit is not None:
        nat_parts.append(f"全国识字率约{nlit}")
    if nat_parts:
        impact_lines.append("；".join(nat_parts) + "。")
    mov_info = {mv2.get("id"): mv2
                for mv2 in (snap.get("political_movements") or [])}
    nat_top = (snap.get("political_movements") or [None])[0]
    if nat_top and nat_top.get("name"):
        bits = [_movement_phrase(nat_top)]
        if nat_top.get("activism"):
            bits.append(f"处于「{nat_top['activism']}」")
        if nat_top.get("managed_status") == "suppressed":
            bits.append("正遭当局打压")
        elif nat_top.get("managed_status") == "promoted":
            bits.append("正获当局扶持")
        bits.append(f"支持度{round(nat_top.get('support_pct') or 0, 1)}%")
        impact_lines.append(
            "全国支持度最高的政治运动：" + "，".join(bits) + "。")
    state_top = _state_top_movement(pops, sid2, mov_info)
    if state_top and state_top.get("name"):
        _st_ms2 = ("（正遭当局打压）" if state_top.get("managed_status") == "suppressed"
                   else ("（正获当局扶持）" if state_top.get("managed_status") == "promoted" else ""))
        impact_lines.append(
            f"案发州内支持度最高的运动：{_movement_phrase(state_top)}{_st_ms2}。")
        _isl = _format_movement_slogan_line(
            state_top, snap, max_count=1, seed_tag=f"crime_impact|{sid2}")
        if _isl:
            impact_lines.append(_isl)
    elif nat_top and nat_top.get("name"):
        _isl = _format_movement_slogan_line(
            nat_top, snap, max_count=1, seed_tag=f"crime_impact_nat|{sid2}")
        if _isl:
            impact_lines.append(_isl)
    if outcome:
        impact_lines.append(
            f"社会舆论方向：{_crime_impact_direction(outcome, trick)}。")
    impact_lines.extend(ev_impact)
    impact_lines.append(
        "本板块写案件了结后的社会余波，围绕上文判决、诡计、机构与动乱数据展开；"
        "非暴力案（盗窃/勒索/欺诈/走私等）按非暴力性质写，"
        "绑架/政治绑架案受害者获救或放归、安然无恙。"
    )
    ret = {
        "sections": {
            "case": "\n".join(case_lines),
            "victim": "\n".join(victim_lines),
            "perpetrator": "\n".join(perp_lines),
            "justice": "\n".join(justice_lines),
            "impact": "\n".join(impact_lines),
        },
        "crime_type": case.get("crime_type"),
        "fatal": _crime_is_fatal(case.get("crime_type"), case.get("subtype")),
    }
    if case.get("subtype"):
        ret["subtype"] = case["subtype"]
    if outcome:
        ret["outcome"] = outcome
    return ret


# ---------------------------------------------------------------------------
# 货架文章: 世界市场出口去向模拟 (按 Victoria 3 Wiki 贸易优势口径近似)
# 存档不保存逐国贸易路线, 用可得的国家级数据模拟:
#   出口 → 世界市场 (world_market 每商品价格) → 按「贸易优势代理权重」
#   (价格差 + 市场准入 + 贸易能力 − 进口关税, 再乘贸易政策修正) 加权抽取进口国
#   → 进口国市场中心州 (market_capital/首都) 随机 POP 作为终端顾客。
# ---------------------------------------------------------------------------

# 关税/补贴率(%) = 贸易政策法案的基础税率(按进出口方向) × 档位系数。
# 法案 modifier 见 common/laws/01_trade_policy.txt; 档位系数见 00_defines.txt
# TARIFF_LEVEL_EFFECT_LOW/HIGH/MAXIMUM = 0.25/0.5/1.0。
# 存档 tariffs 字典只保存显式设置的档位, 未设置的走游戏默认档位
# DEFAULT_EXPORT_TARIFFS / DEFAULT_IMPORT_TARIFFS = low_tariffs。
_POOL_TARIFF_LAW_BASE = {
    "law_mercantilism": {"import": 0.50, "export": 0.20,
                         "import_sub": 0.20, "export_sub": 0.50},
    "law_protectionism": {"import": 0.50, "export": 0.50,
                          "import_sub": 0.50, "export_sub": 0.50},
    "law_canton_system": {"import": 0.50, "export": 0.50,
                          "import_sub": 0.20, "export_sub": 0.20},
    "law_sakoku": {"import": 0.50, "export": 0.50,
                   "import_sub": 0.20, "export_sub": 0.20},
    "law_free_trade": {"import": 0.0, "export": 0.0,
                       "import_sub": 0.50, "export_sub": 0.50},
    "law_isolationism": {"import": 0.0, "export": 0.0,
                         "import_sub": 0.0, "export_sub": 0.0},
}
_POOL_TARIFF_LEVEL_FRACTION = {
    "no_tariffs_or_subventions": 0.0,
    "low_tariffs": 0.25,
    "high_tariffs": 0.5,
    "max_tariffs": 1.0,
    "low_subventions": -0.25,
    "high_subventions": -0.5,
    "max_subventions": -1.0,
}
_POOL_TRADE_POLICY_MULT = {
    "law_free_trade": 1.25,
    "law_protectionism": 1.0,
    "law_mercantilism": 0.75,
    "law_isolationism": 0.0,
    "law_canton_system": 0.0,
}

# 世界市场供应代理阈值: 存档无逐商品供应量字段, 用「世界市场价/基准价」代替。
# 价格贴顶 (1.75×基准价) 表示卖单远小于买单、供应近乎为零 —— 这类后期商品
# (电话机/无线电/汽车/飞机) 直接排除; 实际有供应的商品通常 ≤1.5×。
_POOL_SUPPLY_PRICE_RATIO = 1.6

# 商品 → (需求类别, 最低消费 SoL)
# 按 Needs Wiki (1.13) 需求档位表: 需求类别首次被消费的财富档位下界;
# 商品跨多类别时取最小阈值 (如 groceries 属基本食物, SoL 1 即可消费)。
_POOL_NEED_INFO = {
    "groceries": ("基本食物", 1),
    "clothes": ("简朴衣物", 1),
    "liquor": ("酒类饮品", 1),
    "furniture": ("粗制品", 5),
    "glass": ("家用物品", 10),
    "paper": ("家用物品", 10),
    "luxury_clothes": ("奢侈品", 15),
    "luxury_furniture": ("奢侈品", 15),
    "porcelain": ("奢侈品", 15),
    "silk": ("奢侈品", 15),
    "radios": ("奢侈品", 15),
    "automobiles": ("自由出行", 10),
    "small_arms": ("休闲", 20),
    "telephones": ("通讯", 20),
    "aeroplanes": ("休闲", 20),
}


def _pool_tariff_rate(tariffs, gid, direction="import", law=None):
    """某商品关税/补贴率(%): 贸易政策法案基础税率 × 档位系数。
    tariffs 为存档国家 tariffs 字典 (商品id字符串键 → {level}); 该商品未显式
    设置时回落游戏默认档位 low_tariffs (00_defines DEFAULT_*_TARIFFS)。
    direction 为 "import"/"export", law 为该国现行贸易政策法案。"""
    if gid is None:
        return 0.0
    entry = (tariffs or {}).get(str(gid)) or {}
    level = entry.get("level") or "low_tariffs"
    frac = _POOL_TARIFF_LEVEL_FRACTION.get(level, 0.0)
    bases = _POOL_TARIFF_LAW_BASE.get(law) or {}
    key = ("import_sub" if direction == "import" else "export_sub") \
        if "subvention" in level else direction
    return bases.get(key, 0.0) * frac * 100.0


def _pool_division_label(snap):
    """政体 → 行政区划后缀 (省/州), 与报纸口径一致 (journal._division_label)。"""
    try:
        from journal import _division_label
    except Exception:
        return None
    return _division_label(snap.get("govt") or snap.get("govt_key") or "")


def _pool_series_last(obj, key):
    """国家对象里 gdp/prestige 等时序字段的当前值 (最后一个通道最后一个值)。"""
    ch = ((obj or {}).get(key) or {}).get("channels") or {}
    last = None
    for v in ch.values():
        vals = v.get("values") or []
        if vals:
            last = vals[-1]
    return last


def _pool_country_objects(melted):
    """单次扫描 country_manager → ({cid: 国家对象}, {市场id: {商品id: 价格}})。"""
    out = {}
    prices_by_market = {}
    cm = melted.find(b'"country_manager"')
    if cm < 0:
        return out, prices_by_market
    cm_end = _object_end(melted, melted.find(b'{', cm))
    db = melted.find(b'"database"', cm)
    if db < 0:
        return out, prices_by_market
    _IDOBJ = re.compile(rb'"(\d+)":\{')
    j = melted.find(b'{', db)
    while True:
        m = _IDOBJ.search(melted, j, cm_end - 1)
        if not m:
            break
        ob2 = m.start() + len(m.group(0)) - 1
        raw, end = extract_json_object(melted, ob2)
        if not raw:
            break
        try:
            obj = json.loads(raw)
        except Exception:
            j = end
            continue
        if isinstance(obj, dict) and obj.get("definition") and obj.get("states"):
            cid = int(m.group(1))
            out[cid] = obj
            pm = _price_report_to_map((obj.get("budget") or {}).get("current_price_report"))
            if not pm:
                pm = _price_report_to_map((obj.get("budget") or {}).get("previous_price_report"))
            mid = obj.get("market")
            if pm and mid is not None and mid not in prices_by_market:
                prices_by_market[mid] = pm
        j = end
    return out, prices_by_market


# ---------------------------------------------------------------------------
# 汇率体系 (2026-08-23): 人均GDP(国家总人口口径) + 贸易开放度代理 + 历史锚。
# rate = 1 英镑兑 X 主币 = 基准锚 × 相对人均GDP因子 × 贸易开放因子 × 扰动,
# 较上年漂移钳制 ±30%、较基准锚总偏离 ±60%; 汇率只作用于显示,
# GDP 同比/股市演化等计算仍走游戏镑原值。玩家币种用玩家本国数据,
# 其余币种用锚定国 (currency.FX_ANCHOR_TAG) 数据。
# 人均GDP 分母 = 国家总人口 (trend_population/州三阶层人口合计, 无并入进度加权;
# 2026-08-24 由「已合并人口」口径改为「总人口」)。
# ---------------------------------------------------------------------------

_FX_IDOBJ = re.compile(rb'"(\d+)":\{')
_FX_PAT_COUNTRY = re.compile(rb'"country":(\d+)')
_FX_PAT_INCORP = re.compile(rb'"incorporation":([\d.]+)')
_FX_PAT_POP = re.compile(
    rb'"pop_statistics":\{"population_lower_strata":([\d.]+),'
    rb'"population_middle_strata":([\d.]+),"population_upper_strata":([\d.]+)')
_FX_PAT_TCU = re.compile(rb'"trade_capacity_usage":([\d.]+)')

_FX_ALPHA = 0.35        # 人均GDP 指数 (巴拉萨-萨缪尔森式 PPP 锚)
_FX_BETA = 0.15         # 贸易开放度指数 (经常账户需求)
_FX_G_CLAMP = (0.70, 1.45)
_FX_T_CLAMP = (0.85, 1.18)
_FX_YOY_CLAMP = 0.30    # 较上年汇率 ±30%
_FX_TOTAL_CLAMP = 0.60  # 较基准锚 ±60%
_FX_NOISE = 0.02        # 确定性年度扰动 ±2%


def _fx_scan_state_data(melted):
    """一次扫描 states.database → {cid: {pop, pop_inc, tcu}}。
    pop = 三阶层人口合计 (国家总人口口径, 人均GDP 分母);
    pop_inc = Σ(pop × incorporation) (已合并人口口径, fx_pop_scope=incorporated
    时才启用, 2026-08-24 起默认总人口口径);
    tcu = Σ trade_capacity_usage (自由贸易下海关收入信号失效时的贸易量回退代理)。"""
    si = melted.find(b'"states":{"database":{')
    if si < 0:
        return {}
    db = melted.find(b'{', si)
    end = _object_end(melted, db)
    out = {}
    j = db
    while True:
        m = _FX_IDOBJ.search(melted, j, end - 1)
        if not m:
            break
        ob2 = m.start() + len(m.group(0)) - 1
        oend = _object_end(melted, ob2)
        if oend <= ob2 + 1:
            break
        seg = melted[ob2:oend]
        mc = _FX_PAT_COUNTRY.search(seg)
        if not mc:
            j = oend
            continue
        cid = int(mc.group(1))
        mi = _FX_PAT_INCORP.search(seg)
        incorp = float(mi.group(1)) if mi else 1.0
        mp = _FX_PAT_POP.search(seg)
        pop = (float(mp.group(1)) + float(mp.group(2))
               + float(mp.group(3))) if mp else 0.0
        mt = _FX_PAT_TCU.search(seg)
        tcu = float(mt.group(1)) if mt else 0.0
        e = out.setdefault(cid, {"pop": 0.0, "pop_inc": 0.0, "tcu": 0.0})
        e["pop"] += pop
        e["pop_inc"] += pop * incorp
        e["tcu"] += tcu
        j = oend
    return out


def _fx_trade_law(laws):
    """法律列表 → 现行贸易政策法案 (无则 None)。"""
    for l in (laws or []):
        if l in _POOL_TRADE_POLICY_MULT:
            return l
    return None


def _fx_effective_tariff_rate(laws):
    """贸易法 → 有效进口关税率 (默认档位 low_tariffs 系数 0.25)。
    自由贸易/孤立主义为 0 → 调用方回退贸易容量代理 (海关收入信号失效)。"""
    law = _fx_trade_law(laws)
    base = (_POOL_TARIFF_LAW_BASE.get(law) or {}).get("import", 0.0)
    return base * _POOL_TARIFF_LEVEL_FRACTION.get("low_tariffs", 0.25)


def _fx_country_metrics(cid, countries, state_scan, laws_by_cid=None, cfg=None):
    """锚定国/玩家经济指标: (gdp, pop_eff, trade_open)。
    gdp = 国家 GDP 时序当前值 (游戏镑);
    pop_eff = 国家总人口 (人均GDP 分母, 2026-08-24 起默认总人口口径;
    fx_pop_scope=incorporated 时用已合并人口 Σ(pop×incorporation));
    trade_open = 贸易量代理/GDP: 关税收入反推 (有效税率≥1%时),
    否则回退 Σtrade_capacity_usage —— 自由贸易法下依然可用。"""
    cfg = cfg or {}
    c = countries.get(cid) or {}
    gdp = _pool_series_last(c, "gdp")
    pop = _pool_series_last(c, "trend_population")
    st = state_scan.get(cid) or {}
    if not isinstance(pop, (int, float)) or pop <= 0:
        pop = st.get("pop") or 0.0
    pop_eff = pop
    if cfg.get("fx_pop_scope", "incorporated") == "incorporated" \
            and st.get("pop_inc"):
        pop_eff = st["pop_inc"]
    openv = None
    if isinstance(gdp, (int, float)) and gdp > 0:
        customs = 0.0
        tariffs = ((c.get("budget") or {}).get("tariffs") or {}).get("values") or {}
        if isinstance(tariffs, dict):
            customs = sum(v for v in tariffs.values()
                          if isinstance(v, (int, float)) and v > 0)
        rate = _fx_effective_tariff_rate(laws_by_cid.get(cid)
                                         if laws_by_cid else None)
        if rate >= 0.01 and customs > 0:
            vol = customs * 52.0 / rate          # 海关收入反推年化进口额
        else:
            vol = st.get("tcu") or 0.0           # 自由贸易/低关税回退
        openv = vol / gdp
    return gdp, pop_eff, openv


def _currency_group_tags(currency):
    """币种 → 该币种名下的国家 TAG 列表 (回退锚定国用)。"""
    for unit, tags in CURRENCY_GROUPS:
        if unit == currency:
            return tags
    return []


def _exchange_rates_data(melted, snap, ctx, country, cid, prev_snap=None,
                         journal_dir=None):
    """汇率体系: {币种: {rate, base, g, t, yoy}} (rate = 1 英镑兑 X 主币)。
    玩家币种用玩家本国数据, 其余币种用锚定国数据; 锚定国无 GDP 数据时
    回退到该币种名下任一有 GDP 的国家, 再无则纯锚×扰动。
    首年 = 锚×因子×扰动; 次年按上年汇率漂移钳制 ±30% (快照缓存续算)。
    确定性: 同存档同年结果一致, regen 可复现。"""
    try:
        cfg = _journal.load_config()
    except Exception:
        cfg = {}
    if not cfg.get("exchange_rate_enabled", True):
        return {}
    year = snap.get("year") or 0
    countries, _ = _pool_country_objects(melted)
    if not countries:
        return {}
    state_scan = _fx_scan_state_data(melted)
    laws_by_cid = _pool_all_laws(melted)
    tag_by_cid = {}
    for ccid, c in countries.items():
        d = c.get("definition")
        if d and d not in tag_by_cid:
            tag_by_cid[d] = ccid
    player_cur = currency_unit(country_obj=country) \
        or snap.get("currency") or DEFAULT_CURRENCY
    scale = float(cfg.get("currency_base_scale", 1.0) or 1.0)
    alpha = float(cfg.get("fx_gdp_alpha", _FX_ALPHA) or _FX_ALPHA)
    beta = float(cfg.get("fx_trade_beta", _FX_BETA) or _FX_BETA)
    yoy_clamp = float(cfg.get("fx_yoy_clamp", _FX_YOY_CLAMP) or _FX_YOY_CLAMP)
    total_clamp = float(cfg.get("fx_total_clamp", _FX_TOTAL_CLAMP)
                        or _FX_TOTAL_CLAMP)
    gbr_metrics = None
    gbr_cid = tag_by_cid.get("GBR")
    if gbr_cid is not None:
        gbr_metrics = _fx_country_metrics(gbr_cid, countries, state_scan,
                                          laws_by_cid, cfg)
    prev_rates = (((prev_snap or {}).get("exchange_rates") or {})
                  .get("rates") or {})
    rnd_cache = {}
    rates = {}
    for currency in FX_ANCHOR:
        base = FX_ANCHOR[currency] * scale
        g = t = 1.0
        prev = (prev_rates.get(currency) or {}).get("rate")
        if currency == DEFAULT_CURRENCY:
            # 英镑: 本位。v4 (2026) 起随 currency_base_scale 放大金额
            # (1 游戏镑 = S 显示镑, 与其余币种一致), 汇率行展示时再除以 S
            # 显示为 1:1。
            rate = scale
        else:
            metrics = None
            if currency == player_cur:
                metrics = _fx_country_metrics(cid, countries, state_scan,
                                              laws_by_cid, cfg)
            else:
                anchor_cid = None
                for tag in FX_ANCHOR_TAG.get(currency, []):
                    ac = tag_by_cid.get(tag)
                    if ac is not None:
                        anchor_cid = ac
                        break
                if anchor_cid is None:
                    for tag in _currency_group_tags(currency):
                        ac = tag_by_cid.get(tag)
                        if ac is not None:
                            anchor_cid = ac
                            break
                if anchor_cid is not None:
                    metrics = _fx_country_metrics(
                        anchor_cid, countries, state_scan, laws_by_cid, cfg)
            if metrics is not None and gbr_metrics is not None:
                gdp_x, pop_x, open_x = metrics
                gdp_g, pop_g, open_g = gbr_metrics
                if (isinstance(gdp_x, (int, float)) and gdp_x > 0
                        and isinstance(pop_x, (int, float)) and pop_x > 0
                        and isinstance(gdp_g, (int, float)) and gdp_g > 0
                        and isinstance(pop_g, (int, float)) and pop_g > 0):
                    rel = (gdp_g / pop_g) / (gdp_x / pop_x)
                    g = max(_FX_G_CLAMP[0],
                            min(_FX_G_CLAMP[1], rel ** alpha))
                if open_x is not None and open_g is not None and open_g > 0 \
                        and open_x > 0:
                    t = max(_FX_T_CLAMP[0],
                            min(_FX_T_CLAMP[1], (open_g / open_x) ** beta))
            rnd = rnd_cache.get(currency)
            if rnd is None:
                rnd = random.Random(f"{year}|fx|{currency}")
                rnd_cache[currency] = rnd
            n = 1.0 + (rnd.random() * 2.0 - 1.0) * _FX_NOISE
            target = base * g * t * n
            lo = base * (1.0 - total_clamp)
            hi = base * (1.0 + total_clamp)
            if isinstance(prev, (int, float)) and prev > 0:
                yoy_lo = prev * (1.0 - yoy_clamp)
                yoy_hi = prev * (1.0 + yoy_clamp)
                # 年际钳制优先 (2026-08-27, 方案E1): 贫穷闭关国家 (g/t 双双饱和,
                # 如日本的两/清国的银两) 因子上限乘积超过总钳制, 总钳制上/下界
                # 会等于上年汇率把 rate 钉死, 导致 yoy 恒 0.0 的「贬值约0.0%」;
                # 此时改用年际钳制放开移动, 总钳制仅约束首次定锚。
                if hi <= prev * (1.0 + 1e-12):
                    hi = yoy_hi
                if lo >= prev * (1.0 - 1e-12):
                    lo = yoy_lo
                lo = max(lo, yoy_lo)
                hi = min(hi, yoy_hi)
            rate = max(lo, min(hi, target))
        rates[currency] = {
            "rate": round(rate, 4),
            "base": round(base, 4),
            "g": round(g, 4),
            "t": round(t, 4),
            "yoy": (round((rate / prev - 1.0) * 100.0, 2)
                    if isinstance(prev, (int, float)) and prev > 0 else None),
        }
    return {"year": year, "rates": rates}


def _fx_rate(snap, currency=None):
    """快照/数据字典 → 汇率 (1英镑=X主币); 无汇率数据回退 1.0。"""
    unit = currency or snap.get("currency") or DEFAULT_CURRENCY
    r = (((snap.get("exchange_rates") or {}).get("rates") or {})
         .get(unit) or {}).get("rate")
    return r if isinstance(r, (int, float)) and r > 0 else 1.0


def _fm_pounds(snap, v, currency=None):
    """游戏镑数值 → 主辅币文本 (按快照中该币种汇率换算)。"""
    return format_money(v, currency or snap.get("currency") or DEFAULT_CURRENCY,
                        _fx_rate(snap, currency))


def _fm_goods_price(snap, v, currency=None):
    """商品单价 → 主辅币文本 (史实单价口径, v4 2026 动态物价体系)。

    全局金额放大 currency_base_scale (S) 只作用于收入/总价等「金额」,
    商品单价按 goods_measure.json 重标定 (per = base×S÷目标史实单价),
    显示换算用 汇率÷S, 与 journal._goods_unit_price_text 同口径, 避免
    「一桶烈酒 4,514 古尔登」式把 S 放大重复计入单价而离谱。
    每游戏单位显示价 = 游戏镑 × 锚定汇率×g×t (S 相消)。"""
    rate = _fx_rate(snap, currency)
    try:
        scale = float(_journal.load_config().get("currency_base_scale", 1.0) or 1.0)
    except (TypeError, ValueError):
        scale = 1.0
    if scale <= 0:
        scale = 1.0
    return format_money(v, currency or snap.get("currency") or DEFAULT_CURRENCY,
                        rate / scale)


def _goods_unit_ppu(key):
    """商品 key → (量词, ppu); 抽象「单位」或无有效换算时返回 (None, None)。

    ppu 为「每游戏单位折合多少显示单位」(goods_measure.json 的 per/ppu),
    量词体系的价格行与消费数量行共用它。"""
    unit_, _per, _dec, ppu, prod = _goods_measure(key)
    if unit_ == "单位" or not isinstance(ppu, (int, float)) or ppu <= 0:
        return None, None
    return unit_, ppu


def _fm_goods_unit_money(snap, key, price, currency=None):
    """商品「每游戏单位」市价 → 「一个显示单位」的主辅币金额文本。

    例: 轻武器市价 52.7 游戏镑/单位、量词 per=17.1429 支/单位 →
    3.07 游戏镑/支 折 73里拉24分。抽象单位商品按整单位金额返回。"""
    _unit, ppu = _goods_unit_ppu(key)
    return _fm_goods_price(snap, price / (ppu or 1.0), currency)


def _fm_goods_unit_price(snap, key, price, currency=None):
    """商品「每游戏单位」市价 → 「每支约73里拉24分」/「约1,255里拉」文本。

    量词体系的价格行统一走本函数: 游戏存档里商品价格以「游戏单位」计价
    (1 游戏单位 = per 个显示单位, 如轻武器 1 单位 = 17.1429 支), 直接输出
    整单位价格会把一箱枪的价钱写成一支枪的价钱 (物价板块与报纸访谈均按
    每显示单位书写, 货架板块由此同口径)。"""
    unit_, _ppu = _goods_unit_ppu(key)
    money = _fm_goods_unit_money(snap, key, price, currency)
    return f"每{unit_}约{money}" if unit_ else f"约{money}"


# ---------------------------------------------------------------------------
# 价格指数 / 实际GDP / 通胀率 (问题3, v4 2026): 12 商品等权拉氏指数,
# 纯游戏镑口径 (与金额放大/汇率无关, 名义/实际同乘 S)。
# ---------------------------------------------------------------------------
_PRICE_INDEX_BASKET = ("grain", "fish", "groceries", "meat", "fabric",
                       "clothes", "furniture", "wood", "coal", "iron",
                       "tools", "steel")


def _goods_prices_by_key(raw, gm=None):
    """raw/snapshot 的 stock_market.goods_prices {gid: 游戏镑/单位} → {key: 价格}。"""
    gm = gm or build_goods_map()
    order = gm.get("order") or []
    gp = ((raw.get("stock_market") or {}).get("goods_prices") or {})
    out = {}
    for gid_s, p in gp.items():
        try:
            gid = int(gid_s)
        except (TypeError, ValueError):
            continue
        if 0 <= gid < len(order):
            k = order[gid]
            if k in _PRICE_INDEX_BASKET and isinstance(p, (int, float)) and p > 0:
                out[k] = p
    return out


def _price_index_value(prices_now, prices_base):
    """等权拉氏价格指数: index = Σ(p_now/p_base)/n × 100 (缺失商品跳过;
    有效商品不足半数时返回 None)。"""
    vals = []
    for k in _PRICE_INDEX_BASKET:
        p0 = prices_base.get(k)
        p1 = prices_now.get(k)
        if isinstance(p0, (int, float)) and p0 > 0 \
                and isinstance(p1, (int, float)) and p1 > 0:
            vals.append(p1 / p0)
    if len(vals) < max(3, len(_PRICE_INDEX_BASKET) // 2):
        return None
    return round(sum(vals) / len(vals) * 100.0, 1)


def compute_price_index(raw, base_raw=None, prev_index=None, gdp=None):
    """计算单年价格指数块 {index, inflation, real_gdp} (游戏镑口径)。

    base_raw 提供基准年价格 (缺省用商品基准价 cost);
    prev_index 提供上年指数 → inflation = index/prev − 1;
    gdp 为当年名义GDP (游戏镑, 缺省取 raw.gdp) → real_gdp = gdp÷(index/100)。"""
    gm = build_goods_map()
    prices_now = _goods_prices_by_key(raw, gm)
    if base_raw is not None:
        prices_base = _goods_prices_by_key(base_raw, gm)
    else:
        cost = gm.get("cost") or {}
        prices_base = {k: cost.get(k) for k in _PRICE_INDEX_BASKET
                       if isinstance(cost.get(k), (int, float)) and cost[k] > 0}
    idx = _price_index_value(prices_now, prices_base)
    if idx is None:
        return None
    out = {"index": idx}
    if base_raw is not None and isinstance(base_raw.get("year"), int):
        out["base_year"] = base_raw["year"]
    if isinstance(prev_index, (int, float)) and prev_index > 0:
        out["inflation"] = round((idx / prev_index - 1.0) * 100.0, 2)
    g = gdp if gdp is not None else raw.get("gdp")
    if isinstance(g, (int, float)) and g > 0:
        out["real_gdp"] = round(g / (idx / 100.0), 2)
    return out


def _load_price_base_raw(journal_dir, player, year):
    """读取会话最早的 raw (基准年价格) 与 上年 raw (上年指数)。
    返回 (base_raw, prev_index)。会话文件夹按玩家名前缀匹配 (同
    _prev_year_candidates 策略, 取最新会话)。"""
    base_raw = None
    prev_index = None
    if not journal_dir:
        return base_raw, prev_index
    try:
        entries = sorted(os.listdir(journal_dir))
    except OSError:
        return base_raw, prev_index
    best = None
    best_key = None
    for folder in entries:
        if not _same_session_folder(str(player), folder):
            continue
        rd = os.path.join(journal_dir, folder, "data")
        if not os.path.isdir(rd):
            continue
        files = []
        for fn in os.listdir(rd):
            m = re.fullmatch(r"raw_(\d{4})\.json", fn)
            if m:
                files.append((int(m.group(1)), os.path.join(rd, fn)))
        if not files:
            continue
        files.sort()
        m2 = re.match(r"^(.*?)(\d+)$", str(folder))
        key = (m2.group(1), int(m2.group(2))) if m2 else (str(folder), 0)
        if best_key is None or key > best_key:
            best_key = key
            best = files
    if not best:
        return base_raw, prev_index
    for y, p in best:
        try:
            with open(p, encoding="utf-8") as f:
                r = json.load(f)
        except (OSError, ValueError):
            continue
        if base_raw is None:
            base_raw = r
        if y == year - 1:
            pi = r.get("price_index") or {}
            if isinstance(pi.get("index"), (int, float)):
                prev_index = pi["index"]
    return base_raw, prev_index


def _pool_world_prices(melted):
    """世界市场每商品价格: world_market.price_trend.channels[商品id].values[-1]。"""
    i = melted.find(b'"world_market":{')
    if i < 0:
        return {}
    ob = melted.find(b'{', i)
    end = _object_end(melted, ob)
    seg = melted[ob:min(end, ob + 600000)]
    out = {}
    for m in re.finditer(rb'"(\d+)":\{.*?"values":\[(.*?)\]', seg, re.S):
        vals = m.group(2).decode("utf-8", "replace").split(",")
        if not vals:
            continue
        try:
            out[int(m.group(1))] = float(vals[-1].strip())
        except ValueError:
            pass
    return out


def _pool_world_market_hubs(melted, ctx):
    """世界市场中心 (每个有港口的市场区域一个): [{state, country, trade_centers}]。"""
    i = melted.find(b'"active_world_market_hubs":[')
    if i < 0:
        return []
    start = melted.find(b'[', i)
    depth, end, n = 0, start, len(melted)
    while end < n:
        c = melted[end]
        if c == 91:
            depth += 1
        elif c == 93:
            depth -= 1
            if depth == 0:
                break
        end += 1
    try:
        arr = json.loads(melted[start:end + 1])
    except Exception:
        return []
    out = []
    for e in arr:
        sid = e.get("state")
        if sid is None:
            continue
        sobj = ctx.state_object(sid)
        out.append({"state": sid, "country": (sobj or {}).get("country"),
                    "trade_centers": e.get("trade_centers") or []})
    return out


class _LawsIndex:
    """laws.database 一次解析后的只读视图 (P1)。

    存档里 laws.database 约 57k 条实例 / 3.6 MB, 六个查询原先各扫一遍
    (每遍逐对象 json.loads), 合计约 3.8 s。这里整段解析一次, 派生出各查询
    需要的紧凑视图, 后续查询只读字典:
      - active      {cid: [law_key]}          现行法律 (数据库顺序)
      - in_progress {cid: [dict]}             正在制定的法律
      - instances   {实例id: (law_key, cid)}  修正案回指法条
      - baseline    {cid: (y, m, d)}          开局默认法基线日期
      - rows        {cid: [(sort, (y,m,d), law, replace)]}  现行且带施行日期

    只保留查询真正用到的字段, 不驻留 57k 个原始 dict。
    """

    __slots__ = ("active", "in_progress", "stopped", "instances", "baseline", "rows")

    def __init__(self):
        self.active = {}
        self.in_progress = {}
        self.stopped = {}
        self.instances = {}
        self.baseline = {}
        self.rows = {}


_LAWS_INDEX_CACHE = {}  # id(data) -> (data, _LawsIndex)
_LAWS_INDEX_LOCK = threading.Lock()
_LAWS_INDEX_EMPTY = _LawsIndex()


def _laws_db_bounds(data):
    """laws.database 的 (start, end) 字节边界; 缺失返回 None。

    走段落偏移表: 每份熔件只定位一次, 供整段解析与后续扩展复用。
    """
    if data is None:
        return None
    span = _section_bounds(data, "laws", "database")
    if span is not None:
        return span
    # 偏移表未命中时回退旧定位
    idx = data.find(b'"laws"')
    if idx < 0:
        return None
    db = data.find(b'"database"', idx)
    if db < 0:
        return None
    sob = data.find(b'{', db)
    if sob < 0:
        return None
    end = _object_end(data, sob)
    if end <= sob + 1:
        return None
    return sob, end


def _build_laws_index(data):
    """整段 json.loads 一次 → _LawsIndex; 结构异常时返回 None (走旧扫描回退)。"""
    span = _laws_db_bounds(data)
    if span is None:
        return _LAWS_INDEX_EMPTY
    try:
        parsed = json.loads(bytes(data[span[0]:span[1]]))
    except Exception:
        return None
    if not isinstance(parsed, dict):
        return None
    idx = _LawsIndex()
    intern = sys.intern
    for key, obj in parsed.items():
        if not isinstance(obj, dict):
            continue
        law = obj.get("law")
        if not isinstance(law, str) or not law:
            continue
        law = intern(law)
        cid = obj.get("country")
        active = bool(obj.get("active"))
        ad = obj.get("activation_date")
        if isinstance(ad, str):
            ad = intern(ad)
        else:
            ad = None
        if cid is not None:
            if active:
                idx.active.setdefault(cid, []).append(law)
                if ad:
                    t = _v3_date_tuple(ad)
                    if t:
                        rep = obj.get("replace")
                        if isinstance(rep, str) and rep:
                            rep = intern(rep)
                        else:
                            rep = None
                        idx.rows.setdefault(cid, []).append((ad, t, law, rep))
                        best = idx.baseline.get(cid)
                        if best is None or t < best:
                            idx.baseline[cid] = t
            elif obj.get("enactment_start_date"):
                idx.in_progress.setdefault(cid, []).append({
                    "law": law,
                    "phase": obj.get("phase") or 0,
                    "progress": obj.get("progress"),
                    "start_date": obj.get("enactment_start_date"),
                    "last_checkpoint_result": obj.get("enactment_last_checkpoint_result"),
                    "last_checkpoint_date": obj.get("enactment_last_checkpoint_or_stop_date"),
                })
            elif obj.get("enactment_last_checkpoint_or_stop_date"):
                sd = obj.get("enactment_last_checkpoint_or_stop_date")
                if isinstance(sd, str) and sd:
                    st_t = _v3_date_tuple(sd)
                    if st_t:
                        rep = obj.get("replace")
                        rep = intern(rep) if isinstance(rep, str) and rep else None
                        idx.stopped.setdefault(cid, []).append((intern(sd), st_t, law, rep))
        try:
            idx.instances[int(key)] = (law, cid)
        except (TypeError, ValueError):
            pass
    return idx


def _laws_index(data):
    """按熔件对象同一性缓存 _LawsIndex (同 _STATES_DB_BOUNDS 口径)。"""
    if data is None:
        return _LAWS_INDEX_EMPTY
    key = id(data)
    m = _LAWS_INDEX_CACHE.get(key)
    if m is not None and m[0] is data:
        return m[1]
    with _LAWS_INDEX_LOCK:
        m = _LAWS_INDEX_CACHE.get(key)
        if m is not None and m[0] is data:
            return m[1]
        idx = _build_laws_index(data)
        if idx is None:
            # 整段解析失败: 不缓存, 交给旧逐对象扫描, 下次仍可重试
            return _LAWS_INDEX_EMPTY
        # 只保留最近两份熔件, 防止历史回溯时缓存无限增长
        while len(_LAWS_INDEX_CACHE) >= 2:
            _LAWS_INDEX_CACHE.pop(next(iter(_LAWS_INDEX_CACHE)))
        _LAWS_INDEX_CACHE[key] = (data, idx)
        return idx


def _pool_all_laws(melted):
    """laws.database → {cid: [法律key]} (active 且带 country)。"""
    idx = _laws_index(melted)
    return {cid: list(keys) for cid, keys in idx.active.items()}


def _pool_shelf_importer(melted, ctx, snap, rnd, countries, market_prices,
                         world_prices, gid, player_cid, player_name, good_key,
                         laws_by_cid=None):
    """按贸易优势代理权重抽取进口国, 返回事实 dict; 无候选返回 None。"""
    if gid is None:
        return None
    hubs = _pool_world_market_hubs(melted, ctx)
    # 1.15 允许一国拥有多个世界市场枢纽: 贸易中心数累加, 州取中心最多者。
    cand = {}
    for h in hubs:
        cid = h.get("country")
        if cid is None or cid == player_cid:
            continue
        n_tc = len(h.get("trade_centers") or [])
        info = cand.get(cid)
        if info is None:
            cand[cid] = {"state": h["state"], "tcs": n_tc, "best": n_tc}
        else:
            info["tcs"] += n_tc
            if n_tc > info["best"]:
                info["state"], info["best"] = h["state"], n_tc
    if not cand:
        return None
    at_war = set()
    for w in (snap.get("wars") or []):
        if w.get("player_involved"):
            for p in (w.get("participants") or []):
                c = p.get("country_id") or p.get("id")
                if c is not None:
                    at_war.add(c)
    if laws_by_cid is None:
        laws_by_cid = _pool_all_laws(melted)
    world_p = world_prices.get(gid)
    if not isinstance(world_p, (int, float)) or world_p <= 0:
        return None
    rows = []
    for cid, info in cand.items():
        c = countries.get(cid)
        if not c or cid in at_war:
            continue
        laws = laws_by_cid.get(cid) or []
        policy = next((l for l in _POOL_TRADE_POLICY_MULT if l in laws), None)
        mult = _POOL_TRADE_POLICY_MULT.get(policy, 0.0)
        if mult <= 0:
            continue
        mid = c.get("market")
        local_p = (market_prices.get(mid) or {}).get(gid) if mid is not None else None
        if not isinstance(local_p, (int, float)):
            local_p = world_p
        price_bonus = max(0.0, (local_p - world_p) / world_p) * 200
        tariff = _pool_tariff_rate(c.get("import_tariffs"), gid, "import", policy)
        capacity = min(info["tcs"], 10) * 8
        sobj = ctx.state_object(info["state"])
        incorp = (sobj or {}).get("incorporation")
        access = 100.0 if (incorp is None or incorp >= 1) else max(0.0, incorp * 100)
        gdp = _pool_series_last(c, "gdp")
        gdp_w = 1.0
        if isinstance(gdp, (int, float)) and gdp > 0:
            gdp_w = min(2.0, 1.0 + 0.05 * (gdp / 1000000.0))
        w = (100 + price_bonus + access + capacity - tariff) * mult * gdp_w
        if w <= 0:
            continue
        rows.append({"cid": cid, "obj": c, "state": info["state"],
                     "market_price": local_p, "world_price": world_p,
                     "tariff": tariff, "policy": policy,
                     "tcs": info["tcs"], "weight": w})
    if not rows:
        return None
    pick = rnd.choices(rows, weights=[r["weight"] for r in rows], k=1)[0]
    index, _, _ = ctx.index()
    imp_tag = (index.get(pick["cid"]) or {}).get("definition")
    imp_unit = currency_unit(tag=imp_tag)
    try:
        names = build_country_id_names(melted, index)
    except Exception:
        names = {}
    cname = names.get(pick["cid"]) or str(pick["cid"])
    tsid = pick["obj"].get("market_capital") or pick["obj"].get("capital")
    tsid = tsid if isinstance(tsid, int) and tsid > 0 else None
    need = _POOL_NEED_INFO.get(good_key)
    need_name = need[0] if need else None
    need_sol = need[1] if need else None
    pop_text = None
    sol_note = None
    pop_culture = None
    pop_obj = None
    pop_id = None
    if tsid is not None:
        pops = ctx.player_pops([tsid])
        loc = _load_loc_all()
        if need_sol:
            qualified = [(pid, o) for pid, o in pops.items()
                         if isinstance(o.get("previous_quality_of_life"), (int, float))
                         and o["previous_quality_of_life"] >= need_sol
                         and _pool_workforce_ok(o)]
            if qualified:
                pid, o = rnd.choice(qualified)
                pop_id, pop_obj = pid, o
                pop_text = _pool_pop_text(pid, o, ctx, loc, unit=imp_unit, snap=snap)
                pop_culture = (culture_id_to_key(o.get("culture"))
                               if o.get("culture") is not None else None)
                sol_note = (f"该商品属{need_name}需求，通常由生活水平{need_sol}及以上"
                            "的家庭消费，该受访家庭达到这一门槛。")
            else:
                best = None
                for _pid, o in pops.items():
                    v = o.get("previous_quality_of_life")
                    if isinstance(v, (int, float)) and (best is None or v > best):
                        best = v
                top = [(pid, o) for pid, o in pops.items()
                       if isinstance(o.get("previous_quality_of_life"), (int, float))
                       and o["previous_quality_of_life"] == best
                       and _pool_workforce_ok(o)]
                if top:
                    pid, o = rnd.choice(top)
                    pop_id, pop_obj = pid, o
                    pop_text = _pool_pop_text(pid, o, ctx, loc, unit=imp_unit, snap=snap)
                    pop_culture = (culture_id_to_key(o.get("culture"))
                                   if o.get("culture") is not None else None)
                sol_note = (
                    f"该商品属{need_name}需求，通常由生活水平{need_sol}及以上的家庭消费；"
                    + (f"当地生活水平最高的一户约{best}，略低于这一门槛。"
                       if best is not None else "当地消费记录较简。"))
        else:
            picked = _pool_pick_pops(pops, classes=("lower_class", "middle_class"),
                                     n=1, rnd=rnd)
            if picked:
                pid, o = picked[0]
                pop_id, pop_obj = pid, o
                pop_text = _pool_pop_text(pid, o, ctx, loc,
                                          unit=imp_unit, snap=snap)
                pop_culture = (culture_id_to_key(o.get("culture"))
                               if o.get("culture") is not None else None)
    total_w = sum(r["weight"] for r in rows)
    return {
        "country": cname,
        "state": tsid,
        "state_zh": ctx.state_zh(tsid) if tsid else None,
        "market_price": pick["market_price"],
        "world_price": pick["world_price"],
        "currency": imp_unit,
        "tariff": pick["tariff"],
        "policy": pick["policy"],
        "pop": pop_text,
        "pop_culture": pop_culture,
        "pop_obj": pop_obj,
        "pop_id": pop_id,
        "basket_prices": market_prices.get(pick["obj"].get("market")),
        "need": need_name,
        "need_sol": need_sol,
        "sol_note": sol_note,
        "weight_share": round(pick["weight"] / total_w * 100, 1),
    }


def _magazine_pool_eligibility(melted, snap, ctx, country):
    """便宜判定 8 篇文章的数据可用性 (复用 ctx 缓存, 不新增整文件扫描)。"""
    state_ids = _pool_state_ids(snap)
    states = snap.get("states") or []
    by_state, btype_map, objs = ctx.buildings_index(state_ids)
    railway = any(t == "building_railway" and (objs.get(b) or {}).get("staffing", 0) > 0
                  for b, t in btype_map.items())
    shelf = any(t == "building_trade_center" and (objs.get(b) or {}).get("staffing", 0) > 0
                for b, t in btype_map.items())
    turmoil = False
    for s in states:
        sid = s.get("id")
        sobj = ctx.state_object(sid) if sid is not None else None
        ps = (sobj or {}).get("pop_statistics") or {}
        tot = sum(ps.get(k) or 0 for k in (
            "population_lower_strata", "population_middle_strata",
            "population_upper_strata"))
        rad = ps.get("population_radicals") or 0
        if tot > 0 and rad / tot * 100 >= 25:
            turmoil = True
            break
    pops = ctx.player_pops(state_ids)
    letters = False
    for s in states:
        sid = s.get("id")
        if sid is None:
            continue
        sobj = ctx.state_object(sid)
        incorp = (sobj or {}).get("incorporation")
        if (incorp is not None and incorp < 1
                and any(p.get("location") == sid for p in pops.values())):
            letters = True
            break
    prices = False
    if country is not None:
        prices = bool(_market_price_map(melted, country))
    # 罪案与法网: 有 POP 在国家建筑中工作即可 (成案细节构建期再判定, 失败走兜底)
    crime = any(obj.get("workplace") in objs
                for obj in pops.values())
    # 神圣庄严的权利只在真正举行选举时入池: 游戏 00_distribution_of_power.txt 中
    # 地产/财产/资格/普选四法带 inherit_free_elections_effect; 一党制虽无
    # 自由竞选, 但依游戏机制照常举行选举 (参选政党仅执政党一家), 故一并入池;
    # 幕府/独裁/寡头/技术官僚等治理法不设选举, 不入池。
    laws = query_laws(melted, snap.get("country_id") or snap.get("player_country_id"))
    voting = bool(set(laws or []) & _POOL_VOTE_LAWS)
    pcid = snap.get("player_country_id") or (country or {}).get("id")
    try:
        companies = _companies_database(melted)
        multinational = any(
            c.get("country") == pcid and isinstance(c.get("building"), int)
            for c in companies.values())
    except Exception:
        multinational = False
    return {
        "railway": railway,
        "turmoil": turmoil,
        "shelf": shelf,
        "multinational": multinational,
        "service": True,
        "voting": voting,
        "price": prices,
        "letters": letters,
        "crime": crime,
        "war_family": True,
        "court_household": True,
        "migration_change": True,
        "disease": bool((snap.get("epidemic") or {}).get("active")),
    }


_TRADE_POOL_TWINS = ("shelf", "multinational")


def _drop_trade_twin(picked, candidates, size, year):
    """货架文与跨国企业文互斥: 同一期只保留其中一篇, 缺位用下一候选补足。"""
    out = list(picked)
    twins = [k for k in out if k in _TRADE_POOL_TWINS]
    if len(twins) < 2:
        return out
    keep = random.Random(f"pool|{year}|trade-twin").choice(twins)
    out = [k for k in out if k not in _TRADE_POOL_TWINS or k == keep]
    for k in candidates:
        if len(out) >= size:
            break
        if k not in out and k not in _TRADE_POOL_TWINS:
            out.append(k)
    return out


def _select_magazine_pool(melted, snap, ctx, country, pool_override=None, size=3):
    """抽取本期文章: 种子=年份 (同年稳定); pool_override 可固定组合调试。
    crime 抽中后另有 crime_special_chance (默认 15%) 概率触发
    「社会与法专版」(1 大案 + 2 小案), 整期 3 篇文章整体替换。"""
    elig = _magazine_pool_eligibility(melted, snap, ctx, country)
    year = snap.get("year") or 0
    candidates = [k for k in MAGAZINE_POOL_KEYS if elig.get(k)]
    if pool_override:
        picked = [k for k in pool_override if k in MAGAZINE_POOL_KEYS and elig.get(k)]
        picked = list(dict.fromkeys(picked))
    else:
        rnd = random.Random(f"pool|{year}")
        picked = (rnd.sample(candidates, min(size, len(candidates)))
                  if candidates else [])
    picked = _drop_trade_twin(picked, candidates, size, year)
    normal_picked = list(picked)
    special = None
    if "crime" in picked:
        try:
            from journal import load_config
            _cfg = load_config()
        except Exception:
            _cfg = {}
        enabled = _cfg.get("crime_special_enabled", True)
        force = bool(_cfg.get("crime_special_force"))
        chance = float(_cfg.get("crime_special_chance", 0.15) or 0.15)
        if enabled and (force or random.Random(
                f"pool|{year}|crime_special").random() < chance):
            special = ["crime_big", "crime_small_a", "crime_small_b"]
            picked = list(special)
    fallback = []
    for k in MAGAZINE_POOL_FALLBACK:
        if len(picked) + len(fallback) >= size:
            break
        if k not in picked and k not in fallback:
            fallback.append(k)
    # 疫情活跃年: 疫情特稿作为第 4 篇文章加入 (需求6), 其余年份仍 3 篇
    if (snap.get("epidemic") or {}).get("active") and "disease" not in picked:
        picked.append("disease")
    return {
        "seed": year,
        "size": size,
        "candidates": candidates,
        "eligibility": elig,
        "picked": picked,
        "fallback": fallback,
        "special": special,
        "normal_picked": normal_picked,
    }


def _pool_epidemic_data(melted, snap, ctx, rnd, country, cid, data):
    """疫情特稿事实: 四板块 (疫起之地/医者与众生/门户与街巷/疫尽或未)。
    全部数字来自 snap['epidemic'] (程序推演, 提示词以资料为限);
    人物样本取疫区真实 POP (按生活水平取最高与最低各一, 确定性)。"""
    ep = snap.get("epidemic") or {}
    ob = (ep.get("outbreaks") or [None])[0]
    if not ob or not ob.get("states"):
        return None
    resp = ep.get("response") or {}
    states = ob.get("states") or []
    top = max(states, key=lambda s: s.get("deaths") or 0)
    origin = next((s for s in states if s.get("since") == ob.get("since")),
                  states[0])
    nat = ep.get("national") or {}
    # 行政区划称谓随政体 (州/省), 与报纸疫情专电同口径
    div = _pool_division_label(snap) or "州"

    def _fmt(n):
        return format(int(round(n or 0)), ",")

    # 疫区真实 POP 采样: 生活水平最高 (医者/富者) 与最低 (贫者) 各一
    pop_lines = []
    try:
        sid_pool = [s.get("sid") for s in states if s.get("sid") is not None]
        pops = ctx.player_pops(sid_pool)
        cands = sorted((p for p in pops.values()
                        if p.get("location") in sid_pool),
                       key=lambda p: p.get("previous_quality_of_life") or 0)
        chosen = []
        if cands:
            chosen.append(cands[-1])
        if len(cands) > 1:
            chosen.append(cands[0])
        # 币种与杂志其余文章池同口径 (墨西哥→比索); 漏传 unit 会回退英镑
        unit = snap.get("currency") or currency_unit(country_obj=country)
        for p in chosen:
            pop_lines.append(_pool_pop_text(
                p.get("id"), p, ctx, _load_loc_all(), unit=unit, snap=snap))
            pop_lines.extend(_pool_consumption_basket_lines(
                snap, ctx, p, unit,
                f"{snap.get('year')}|{cid}|disease|{p.get('location')}"))
        # 疫区人物姓名 (与其余文章池同口径): 姓名已由数据给定, 全文直接使用。
        roles = []
        for idx, p in enumerate(chosen):
            ck = (culture_id_to_key(p.get("culture"))
                  if p.get("culture") is not None else None)
            roles.append((("疫区富户代表" if idx == 0 else "疫区贫户代表"), ck))
        _blk = person_names_block(f"{snap.get('year')}|{cid}|disease", roles,
                                  female_pct=women_law_female_pct(
                                      snap.get("women_law")))
        if _blk:
            pop_lines.append(_blk)
    except Exception as e:
        print(f"[magazine-pool] disease 人物采样失败: {e}")
    # 拼接: pop 文本与人物名单行自带前缀, 篮子行自带「- 」前缀,
    # 统一不再重复加前缀, 避免「- - 消费结构：」式双短横。
    pop_txt = "\n".join(
        t if t.lstrip().startswith("- ") else f"- {t}" for t in pop_lines)

    state_rows = "\n".join(
        f"- {_journal._region_with_division(s.get('name'), s.get('division') or div)}"
        f"{s.get('status')}："
        f"累计染病{_fmt(s.get('infected'))}人"
        f"（约占该{s.get('division') or div}人口{s.get('infection_rate_pct')}%）、"
        f"死亡{_fmt(s.get('deaths'))}人"
        for s in states[:5])
    extra_states = (f"\n- 另有{len(states) - 5}处州与殖民地情形从略。"
                    if len(states) > 5 else "")
    waves_txt = "分多波袭来" if (ob.get("waves") or 1) > 1 else "一波未平"
    techs_txt = "、".join(resp.get("techs") or []) or "（未掌握相关科技）"
    abroad_txt = ""
    if ob.get("spread_abroad"):
        abroad_txt = "；".join(
            f"今年{ob.get('disease') or '疫病'}疫情外溢至邻国{x.get('country')}的"
            f"{_journal._region_with_division(x.get('region'), div)}"
            for x in ob["spread_abroad"][:2])

    sec = {
        "outbreak": (
            f"- 疫情：{ob.get('disease')}（俗称{ob.get('alias')}），自{ob.get('since')}年起"
            f"在我国流行，本年已是第{ob.get('age')}年，预计持续{ob.get('total_duration')}年"
            f"（{waves_txt}）。\n"
            f"- 传播途径：{ob.get('trans')}；本时代应对此病的通行手段：{ob.get('measures')}。\n"
            f"- 首发与蔓延：疫情首发于"
            f"{_journal._region_with_division(origin.get('name'), origin.get('division') or div)}，"
            f"本年波及{len(states)}个州与殖民地。\n"
            f"{state_rows}{extra_states}\n"
            f"- 全国累计染病{_fmt(nat.get('infected'))}人、死亡{_fmt(nat.get('deaths'))}人。"),
        "healers": (
            f"- 本国应对疫病的部署：卫生法律为{resp.get('health_law')}，"
            f"卫生机构{resp.get('health_institution')}，相关科技：{techs_txt}。\n"
            f"- 疫区受访居民：\n{pop_txt}"),
        "households": (
            f"- 疫区实况：最重疫区"
            f"{_journal._region_with_division(top.get('name'), top.get('division') or div)}"
            f"累计染病{_fmt(top.get('infected'))}人"
            f"（约占该{top.get('division') or div}人口{top.get('infection_rate_pct')}%）、"
            f"死亡{_fmt(top.get('deaths'))}人。\n"
            + (f"- 本年疫情新传至："
               f"{'、'.join(_journal._region_with_division(x, div) for x in ob.get('spread_to'))}。\n"
               if ob.get('spread_to') else "- 本年疫情尚无扩散。\n")
            + (f"- {abroad_txt}。\n" if abroad_txt else "")
            + (f"- 疫区受访居民：\n{pop_txt}" if pop_txt else "")),
        "aftermath": (
            f"- 伤亡结算：全国累计染病{_fmt(nat.get('infected'))}人、"
            f"死亡{_fmt(nat.get('deaths'))}人；疫情最重的州为"
            f"{_journal._region_with_division(top.get('name'), top.get('division') or div)}"
            f"（死亡{_fmt(top.get('deaths'))}人）。\n"
            + ("- 本年已是疫期最后一年，疫情渐入尾声，善后与反思方兴未艾。"
               if ob.get("age") >= ob.get("total_duration")
               else f"- 疫情仍将持续约{ob.get('total_duration') - ob.get('age')}年，来年势态未明。")),
    }
    data["disease"] = {
        "sections": sec,
        "section_titles": {"outbreak": "疫起之地", "healers": "医者与众生",
                           "households": "门户与街巷", "aftermath": "疫尽或未"},
    }
    return data["disease"]


def _pool_input_facility(ctx, countries, hub_cids, gid, player_cid,
                         exclude_cids=()):
    """在有市场枢纽的外国中，找一栋以 gid 为投入的生产建筑。

    只选仍在雇佣的建筑；按产出销售额、雇佣规模、建筑 id 确定性排序。
    返回 (建筑id, 建筑对象, 国家id)；找不到返回 None。
    """
    exclude = {player_cid}
    exclude.update(c for c in (exclude_cids or ()) if c is not None)
    hub_cids = {c for c in (hub_cids or ()) if c is not None and c not in exclude}
    if not hub_cids:
        return None
    state_ids = []
    for hcid in sorted(hub_cids):
        cobj = countries.get(hcid) or {}
        state_ids.extend(cobj.get("states") or [])
    if not state_ids:
        return None
    _by_state, _btype_map, objs = ctx.buildings_index(state_ids)
    best = None
    for bid, o in objs.items():
        if (o.get("staffing") or 0) <= 0:
            continue
        ins = (o.get("input_goods") or {}).get("goods") or {}
        if str(gid) not in ins:
            continue
        sobj = ctx.state_object(o.get("state")) or {}
        fcid = sobj.get("country")
        if fcid in exclude or fcid not in hub_cids:
            continue
        key = (-(o.get("goods_sales") or 0), -(o.get("staffing") or 0), bid)
        if best is None or key < best[0]:
            best = (key, bid, o, fcid)
    if best is None:
        return None
    return best[1], best[2], best[3]


def _pool_multinational_data(melted, snap, ctx, rnd, country, cid, data):
    """跨国企业: 本国总部 → 海外工厂 → 一件出口商品与目的地。

    公司、总部、行业、海外资产与商品来自存档; 出口目的地沿用货架文章的
    贸易优势代理 (_pool_shelf_importer), 不声称是存档实录商路。
    """
    if country is None or cid is None:
        try:
            _country, _meta, _tag, cid = find_player_country(melted)
            if country is None:
                country = _country
        except Exception:
            pass
    if country is None or cid is None:
        return None
    loc = _load_loc_all()
    gm = build_goods_map()
    order, zh = gm["order"], gm["zh"]
    unit = snap.get("currency") or currency_unit(country_obj=country)
    comps = _companies_database(melted)
    charters = _company_charters_map(melted)
    player_sids = set(_pool_state_ids(snap))
    index, _gp, _dp = ctx.index()
    try:
        cnames = build_country_id_names(melted, index)
    except Exception:
        cnames = {}

    candidates = []
    for comp_id, cobj in comps.items():
        if cobj.get("country") != cid:
            continue
        bid = cobj.get("building")
        if not isinstance(bid, int):
            continue
        hq = _building_object(melted, bid) or {}
        hq_state = hq.get("state")
        if hq_state not in player_sids:
            continue
        asset_rows = _company_asset_buildings(melted, hq, bid)
        foreign = []
        for _oid, aid, _oe in asset_rows:
            b = _building_object(melted, aid) or {}
            stid = b.get("state")
            if stid is None or stid in player_sids:
                continue
            if not (b.get("output_goods") or {}).get("goods"):
                continue
            sobj = ctx.state_object(stid) or {}
            host = sobj.get("country")
            if host is None or host == cid:
                continue
            foreign.append((aid, b, stid, host))
        if not foreign:
            continue
        name = _company_display_name(cobj, loc)
        if not name:
            continue
        candidates.append({
            "id": comp_id, "obj": cobj, "name": name,
            "hq_state": hq_state, "hq": hq, "assets": asset_rows,
            "foreign": foreign,
        })
    if not candidates:
        return None
    candidates.sort(key=lambda c: (-len(c["foreign"]), c["id"]))
    pick = candidates[0]
    cobj = pick["obj"]
    name = pick["name"]
    hq_state = pick["hq_state"]
    hq_state_zh = ctx.state_zh(hq_state) or "未知州"
    hq_place = hq_state_zh

    industries = _company_industries_zh(cobj, loc, charters)
    est = cobj.get("establishment_date")
    if isinstance(est, dict):
        est = est.get("year") or est.get("date")
    m_est = re.search(r"(1[6-9]\d{2}|20\d{2})", str(est or ""))
    est_year = int(m_est.group(1)) if m_est else None
    ceo_name = None
    ceo_ck = None
    ceo_id = cobj.get("ceo")
    if isinstance(ceo_id, int):
        info = _character_index(melted, [ceo_id], ctx).get(ceo_id) or {}
        ceo_name = info.get("name")
        ceo_ck = info.get("culture_key")
    hq_lines = [
        f"- 公司名称：{name}",
        f"- 总部：{hq_place}",
        f"- 主营行业：{industries or '多种经营'}",
    ]
    if est_year:
        hq_lines.append(f"- 创立年份：{est_year}年")
    if ceo_name:
        hq_lines.append(f"- 总裁：{ceo_name}")
    hq_lines.append(
        f"- 名下资产：{len(pick['assets'])}处，"
        f"其中海外生产建筑{len(pick['foreign'])}处；下列销售额最高的3处。")

    # 总裁一家的生活素材: 总部所在州的上层家庭样本 + 确定性姓名。
    family_sample = None
    try:
        fam_pops = ctx.player_pops([hq_state])
        fam_rnd = random.Random(f"{snap.get('year')}|multinational|family")
        fam = _pool_pick_pops(fam_pops, classes=("upper_class",), n=1, rnd=fam_rnd)
        if not fam:
            fam = _pool_pick_pops(fam_pops, classes=("middle_class",), n=1, rnd=fam_rnd)
        if fam:
            family_sample = fam[0]
    except Exception:
        family_sample = None
    family_pop = family_sample[1] if family_sample else None
    fam_ck = ceo_ck or (
        culture_id_to_key(family_pop.get("culture"))
        if family_pop is not None and family_pop.get("culture") is not None else None)
    ceo_surname = (surname_from_name(ceo_name, ceo_ck)
                   if ceo_name else None)
    fam_roles = [("总裁夫人", fam_ck), ("总裁长子", fam_ck),
                 ("总裁次子", fam_ck), ("总裁幼女", fam_ck)]
    fam_names = person_names(
        f"{snap.get('year')}|{cid}|multinational|family", fam_roles,
        female_pct=women_law_female_pct(snap.get("women_law")),
        genders={"总裁夫人": "female", "总裁长子": "male",
                 "总裁次子": "male", "总裁幼女": "female"},
        fixed_last=ceo_surname) if fam_ck else {}
    fam_bits = []
    for role, label in (("总裁夫人", "夫人"), ("总裁长子", "长子"),
                        ("总裁次子", "次子"), ("总裁幼女", "幼女")):
        if fam_names.get(role):
            fam_bits.append(f"{label}{fam_names[role]}")
    if fam_bits:
        hq_lines.append(
            f"- 总裁一家：{'、'.join(fam_bits)}，一家居住在{hq_place}。")
    if family_sample:
        pid, po = family_sample
        try:
            from journal import POP_TYPE_NAMES
        except Exception:
            POP_TYPE_NAMES = {}
        _fam_type = POP_TYPE_NAMES.get(po.get("type"), po.get("type") or "未知职业")
        hq_lines.append("- 家庭身份：" + _pool_pop_identity(
            culture_id_to_name(po.get("culture")) or "",
            _religion_zh(po.get("religion")) or "",
            _fam_type, compact=True))
        hq_lines.append(
            "- 总部所在州的上层人家："
            + _pool_pop_text(pid, po, ctx, loc, unit=unit,
                             snap=snap, compact_identity=True).rstrip("。"))
        for _ln in _pool_consumption_basket_lines(
                snap, ctx, po, unit,
                f"{snap.get('year')}|{cid}|multinational|family", flavor=True):
            if _ln.startswith("- 主要消费品市价"):
                continue
            hq_lines.append(_ln)

    foreign = sorted(
        pick["foreign"],
        key=lambda x: -(x[1].get("goods_sales") or 0))[:3]
    plant_lines = ["- 海外厂矿（按销售额列出三处）："]
    for aid, b, stid, host in foreign:
        host_zh = cnames.get(host) or str(host)
        state_zh = ctx.state_zh(stid) or "未知州"
        btxt = _pool_building_text(
            melted, ctx, host, aid, b, loc, gm, place=state_zh)
        btxt = re.sub(r"，该建筑物[^。]*", "", btxt).rstrip("。")
        plant_lines.append(f"- {host_zh}：{btxt}。")

    best = max(foreign, key=lambda x: (x[1].get("goods_sales") or 0))
    _bid, best_b, best_stid, best_host = best
    goods = ((best_b.get("output_goods") or {}).get("goods") or {})
    good = None
    for gid_s, val in goods.items():
        if isinstance(val, dict):
            val = val.get("value")
        if not isinstance(val, (int, float)) or val <= 0:
            continue
        try:
            gid = int(gid_s)
        except (TypeError, ValueError):
            continue
        key = order[gid] if 0 <= gid < len(order) else None
        if not key:
            continue
        if good is None or val > good["qty"]:
            good = {"gid": gid, "key": key, "qty": val,
                    "zh": zh.get(key, key)}
    if not good:
        return None
    best_host_zh = cnames.get(best_host) or str(best_host)
    best_state_zh = ctx.state_zh(best_stid) or "未知州"
    src_type = _building_type_zh(best_b.get("building"), loc) or "厂矿"
    cargo_lines = [
        f"- 出口商品：{good['zh']}（{name}在{best_host_zh}·{best_state_zh}的{src_type}出产）",
        "- 货运批次：一批",
    ]
    try:
        countries, market_prices = _pool_country_objects(melted)
    except Exception:
        countries, market_prices = {}, {}
    world_prices = _pool_world_prices(melted)
    world_p = world_prices.get(good["gid"])
    is_consumer = _pool_is_consumer_good(good["key"])

    if is_consumer:
        # POP 直接消费品：目的地是外国消费者，事实附其衣食住行。
        try:
            importer = _pool_shelf_importer(
                melted, ctx, snap, rnd, countries, market_prices, world_prices,
                good["gid"], cid, snap.get("player") or "", good["key"],
                laws_by_cid=_pool_all_laws(melted))
        except Exception:
            importer = None
        if not importer:
            return None
        imp_cur = importer.get("currency") or snap.get("currency")
        dest = importer.get("country") or "未知国家"
        if importer.get("state_zh"):
            dest += f"，商埠{importer['state_zh']}"
        cargo_lines.append(f"- 出口去向：{dest}")
        if isinstance(importer.get("market_price"), (int, float)):
            cargo_lines.append(
                "- 当地市价：" + _fm_goods_unit_price(
                    snap, good["key"], importer["market_price"], imp_cur))
        if isinstance(importer.get("tariff"), (int, float)) and importer["tariff"] > 0:
            cargo_lines.append(f"- 进口关税：{importer['tariff']:.1f}%")
        if importer.get("pop"):
            buyer_name = None
            buyer_ck = importer.get("pop_culture")
            if buyer_ck:
                buyer_name = person_names(
                    f"{snap.get('year')}|{cid}|multinational|buyer",
                    [("目的地买主", buyer_ck)],
                    genders={"目的地买主": "male"}).get("目的地买主")
            pop_txt = importer["pop"].rstrip("。")
            cargo_lines.append(
                f"- 目的地买主：{buyer_name}，{pop_txt}。"
                if buyer_name else f"- 目的地买主：{pop_txt}。")
            if importer.get("pop_obj"):
                for _ln in _pool_consumption_basket_lines(
                        snap, ctx, importer["pop_obj"], imp_cur,
                        f"{snap.get('year')}|{cid}|multinational|buyer",
                        prices=importer.get("basket_prices"), flavor=True):
                    if _ln.startswith("- 主要消费品市价"):
                        continue
                    cargo_lines.append(_ln)
        cargo_lines.append("- 货物用途：供当地居民直接消费。")
        if isinstance(importer.get("weight_share"), (int, float)):
            cargo_lines.append(
                f"- 贸易权重：该市场占本商品出口权重的{importer['weight_share']}%")
    else:
        # 生产原料/工具：目的地是实际消耗该商品的外国生产设施。
        try:
            hubs = _pool_world_market_hubs(melted, ctx)
            hub_cids = {h.get("country") for h in hubs}
            facility = _pool_input_facility(
                ctx, countries, hub_cids, good["gid"], cid,
                exclude_cids=(best_host,))
        except Exception:
            facility = None
        if not facility:
            return None
        fbid, fobj, fcid = facility
        cobj = countries.get(fcid) or {}
        fstate = fobj.get("state")
        fstate_zh = ctx.state_zh(fstate) or "未知州"
        cap = cobj.get("market_capital") or cobj.get("capital")
        hub_zh = _pool_shelf_hub_zh(cap, ctx) or ctx.state_zh(cap) or fstate_zh
        cname = cnames.get(fcid) or str(fcid)
        cargo_lines.append(f"- 出口去向：{cname}，商埠{hub_zh}")
        mid = cobj.get("market")
        local_p = (market_prices.get(mid) or {}).get(good["gid"]) if mid is not None else None
        if not isinstance(local_p, (int, float)):
            local_p = world_p if isinstance(world_p, (int, float)) else None
        index, _gp, _dp = ctx.index()
        imp_tag = (index.get(fcid) or {}).get("definition")
        imp_cur = currency_unit(tag=imp_tag) or snap.get("currency")
        if isinstance(local_p, (int, float)):
            cargo_lines.append(
                "- 到厂价：" + _fm_goods_unit_price(
                    snap, good["key"], local_p, imp_cur))
        try:
            laws = _pool_all_laws(melted).get(fcid) or []
            policy = next((l for l in _POOL_TRADE_POLICY_MULT if l in laws), None)
            tariff = _pool_tariff_rate(cobj.get("import_tariffs"), good["gid"],
                                       "import", policy)
        except Exception:
            tariff = 0.0
        if isinstance(tariff, (int, float)) and tariff > 0:
            cargo_lines.append(f"- 进口关税：{tariff:.1f}%")
        fac_text = _pool_building_text(
            melted, ctx, fcid, fbid, fobj, loc, gm, place=fstate_zh)
        cargo_lines.append(f"- 收货工厂：{fac_text}")
        cargo_lines.append("- 货物用途：整批交付该厂，作为生产投入。")
    return {"sections": {
        "hq": "\n".join(hq_lines),
        "plants": "\n".join(plant_lines),
        "cargo": "\n".join(cargo_lines),
    }, "section_titles": {
        "hq": "总部与总裁一家",
        "plants": "海外的厂矿",
        "cargo": "一船货的去处",
    }}


_POOL_BUILDERS = {
    "railway": _pool_railway_data,
    "turmoil": _pool_turmoil_data,
    "shelf": _pool_shelf_data,
    "multinational": _pool_multinational_data,
    "service": _pool_service_data,
    "voting": _pool_voting_data,
    "price": _pool_price_data,
    "letters": _pool_letters_data,
    "crime": _pool_crime_data,
    "crime_big": _pool_crime_big_data,
    "crime_small_a": _pool_crime_small_data,
    "crime_small_b": _pool_crime_small_data,
    "disease": _pool_epidemic_data,
}


# ---------------------------------------------------------------------------
# 每期电影剧本: 固定 7 槽叙事骨架 (参考 Hollywood-Animal-Calculator 的
# Genre/Setting/Protagonist/Antagonist/Supporting/Theme&Event/Finale 结构;
# 类型体系采用该工具的 11 种体裁 + 双体裁配比机制)
# 全部槽位由程序确定性选值 (种子=年份), LLM 只负责把槽位值扩写成剧本散文。
# ---------------------------------------------------------------------------

# HAC 11 体裁 (V3 化中文名 + 一句描述)
MOVIE_GENRES = (
    ("drama", "正剧", "以人物命运与时代沉浮为核心，悲喜交织"),
    ("comedy", "喜剧", "以误会与机趣制造笑料，结局圆满"),
    ("action", "动作", "以激烈冲突、追逐与搏斗推进情节"),
    ("romance", "爱情", "以男女情愫与聚散离合为主线"),
    ("detective", "侦探", "以命案疑云与抽丝剥茧的侦查为主线"),
    ("adventure", "冒险", "以远行、探险与异域遭遇为主线"),
    ("thriller", "惊悚", "以步步紧逼的危机与悬念压迫人心"),
    ("historical", "历史", "以真实年代与家国大事为舞台"),
    ("horror", "恐怖", "以灾祸、未知与恐惧笼罩全篇"),
    ("scifi", "科幻", "以未来科技与奇想为题材"),
    ("slapstick", "闹剧", "以夸张动作与错位笑料取胜"),
)
MOVIE_GENRE_ZH = {k: zh for k, zh, _d in MOVIE_GENRES}
MOVIE_GENRE_DESC = {k: (zh, desc) for k, zh, desc in MOVIE_GENRES}
# 双体裁搭档表 (30% 概率 50/50 配比, 参考 HAC GenrePairs 兼容体裁表)
MOVIE_GENRE_PARTNERS = {
    "action": ["historical", "adventure", "thriller"],
    "drama": ["romance", "historical", "detective"],
    "comedy": ["adventure", "romance", "slapstick"],
    "romance": ["drama", "comedy", "historical"],
    "detective": ["thriller", "drama", "historical"],
    "adventure": ["action", "historical", "comedy"],
    "thriller": ["detective", "action", "horror"],
    "historical": ["drama", "action", "adventure"],
    "horror": ["thriller", "drama"],
    "scifi": ["adventure", "thriller"],
    "slapstick": ["comedy", "adventure"],
}
# 结局库 (参考 HAC Finale 槽语义, V3 化; 每项: id/名称/一句描述)
MOVIE_FINALES = (
    ("victory", "主角凯旋", "历经艰险，主角得偿所愿，光耀门楣"),
    ("sacrifice", "英雄牺牲", "主角为家国大义献身，身后之名长存"),
    ("relief", "苦尽甘来", "灾厄退去，主角与家人重获安稳"),
    ("true_love", "有情人终成眷属", "跨越阻隔，恋人终成眷属"),
    ("truth", "真相大白", "疑云散尽，真相水落石出"),
    ("justice", "反派伏法", "恶行败露，罪有应得"),
    ("reunion", "大团圆", "离散重聚，皆大欢喜"),
    ("parting", "悲欢离合", "聚散有时，怅惘而真实"),
    ("dream_shattered", "梦碎", "满怀希望终成泡影，令人扼腕"),
    ("redemption", "救赎", "迷途知返，浪子回头"),
    ("hope", "希望犹存", "时局艰难，仍见微光"),
    ("changeful", "物是人非", "岁月流转，故人不再，山河依旧"),
    ("reconcile", "重归于好", "恩怨消解，握手言和"),
    ("departure", "远走他乡", "主角带着行囊与回忆走向远方"),
    ("merry", "皆大欢喜", "误会冰释，人人得其所愿"),
    ("open_ending", "未尽之约", "故事暂告段落，来日方长"),
)
MOVIE_FINALE_ZH = {k: zh for k, zh, _d in MOVIE_FINALES}
MOVIE_FINALE_DESC = {k: (zh, desc) for k, zh, desc in MOVIE_FINALES}


def _movie_int(v):
    """数字 → 千分位字符串; 无效返回「未知」。"""
    try:
        return f"{int(round(float(v))):,}"
    except (TypeError, ValueError):
        return "未知"


def _movie_term(snap, year=None):
    """电影技术判定 (B2 决策): film 发明已研发或年份达 1895 → 电影剧本, 否则新剧。
    year 传入生成年份 (快照年份同值); 回退 1895 供缺 tech_keys 的旧数据兜底。"""
    techs = snap.get("tech_keys") or []
    if "film" in techs:
        return "电影剧本"
    y = year if year is not None else (snap.get("year") or 0)
    if y >= 1895:
        return "电影剧本"
    return "新剧"


def _movie_ledger_load(folder):
    try:
        with open(os.path.join(folder, "data", "movie_ledger.json"),
                  encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []


def _movie_ledger_update(folder, year, movie):
    ledger = _movie_ledger_load(folder)
    if not isinstance(ledger, list):
        ledger = []
    ledger = [r for r in ledger
              if isinstance(r, dict) and r.get("year") != year]
    ledger.append({
        "year": year,
        "genres": [g.get("zh") for g in (movie.get("genre") or [])],
        "protagonist": (movie.get("protagonist") or {}).get("name"),
        "finale": (movie.get("finale") or {}).get("zh"),
    })
    try:
        os.makedirs(os.path.join(folder, "data"), exist_ok=True)
        with open(os.path.join(folder, "data", "movie_ledger.json"),
                  "w", encoding="utf-8") as f:
            json.dump(ledger, f, ensure_ascii=False, indent=1)
    except Exception:
        pass
    return ledger


def _movie_genre_pick(rnd, data, snap, ledger, year=None):
    """体裁加权选择: 本年情势给权重, 种子掷定; 30% 概率双体裁 50/50;
    往年已用体裁降权 (参考 HAC 元素新鲜度机制; 同年条目不计, 保证 regen 稳定)。"""
    weights = {"drama": 1, "historical": 1, "romance": 1,
               "comedy": 1, "adventure": 1}
    if data.get("player_at_war"):
        weights.update({"historical": 3, "action": 3, "drama": 2,
                        "thriller": 1, "adventure": 1})
    epi = snap.get("epidemic") or {}
    if epi.get("active"):
        weights.update({"horror": 3, "drama": 2, "thriller": 2, "adventure": 1})
    if data.get("crime") or data.get("crime_big"):
        weights.update({"detective": 3, "thriller": 3, "drama": 2})
    if (data.get("migrations") or data.get("conversions")
            or data.get("promotions")):
        weights.update({"romance": 2, "adventure": 2, "drama": 2, "comedy": 1})
    sm = snap.get("stock_market") or {}
    if isinstance(sm.get("avg_change"), (int, float)) and sm["avg_change"] < -1:
        weights.update({"drama": 2, "thriller": 2})
    prev_genres = set()
    if isinstance(ledger, list):
        for r in ledger:
            if isinstance(r, dict) and r.get("year") != year:
                prev_genres |= set(r.get("genres") or [])
    for g in list(weights):
        if MOVIE_GENRE_ZH.get(g) in prev_genres:
            weights[g] = max(weights.get(g, 0) // 2, 0)
    genres = [g for g in weights if weights.get(g, 0) > 0]
    if not genres:
        genres = list(MOVIE_GENRE_ZH.keys())
        weights = {g: 1 for g in genres}
    ws = [weights.get(g, 1) for g in genres]
    g1 = rnd.choices(genres, weights=ws, k=1)[0]
    if rnd.random() < 0.30:
        partners = [p for p in MOVIE_GENRE_PARTNERS.get(g1, [])
                    if MOVIE_GENRE_ZH.get(p) not in prev_genres]
        if not partners:
            partners = MOVIE_GENRE_PARTNERS.get(g1, [])
        if partners:
            g2 = rnd.choice(partners)
            return [{"id": g1, "zh": MOVIE_GENRE_ZH[g1], "percent": 50},
                    {"id": g2, "zh": MOVIE_GENRE_ZH[g2], "percent": 50}]
    return [{"id": g1, "zh": MOVIE_GENRE_ZH[g1], "percent": 100}]


def _movie_setting(rnd, data, snap):
    """背景: 都城 + 剧情相关州 + 州情风味行 (场景素材)。"""
    capital = snap.get("capital") or "未知都城"
    flavors = data.get("state_flavors") or {}
    cand_sids = []
    for b in (data.get("battles") or [])[:4]:
        for o in b.get("occupation") or []:
            if o.get("state") is not None:
                cand_sids.append(o["state"])
    epi = snap.get("epidemic") or {}
    for ob in (epi.get("outbreaks") or [])[:2]:
        for st in (ob.get("states") or [])[:4]:
            if st.get("sid") is not None:
                cand_sids.append(st["sid"])
    fi = snap.get("family_interview") or {}
    if fi.get("location") is not None:
        cand_sids.append(fi["location"])
    cand_sids = [sid for sid in cand_sids if sid in flavors]
    state = None
    flavor_lines = []
    if cand_sids:
        fl = flavors.get(rnd.choice(cand_sids)) or {}
        state = fl.get("state")
        flavor_lines = fl.get("lines") or []
    elif flavors:
        fl = flavors.get(rnd.choice(list(flavors.keys()))) or {}
        state = fl.get("state")
        flavor_lines = fl.get("lines") or []
    pref = [ln for ln in flavor_lines
            if any(k in ln for k in ("城邑", "人群", "路网", "环境", "民生"))]
    pick = pref[:3] if pref else flavor_lines[:3]
    govt = snap.get("govt_zh") or snap.get("govt") or ""
    techs = snap.get("tech_keys") or []
    era = f"{snap.get('year')}年，{govt}" + (
        f"，已研发科技{len(techs)}项" if techs else "")
    return {"capital": capital, "state": state, "flavor": pick, "era": era}


def _movie_pop_key(p):
    """POP 身份指纹 (州id, 职业键, 文化, 生活水平)。
    池样本 (state/type/culture/sol) 与访谈快照 (location/pop_type/culture/sol)
    同口径可比, 供选角去重 (主角/配角不取自同一 POP)。无法识别返回 None。"""
    if not p or not isinstance(p, dict):
        return None
    sid = p.get("state") if p.get("state") is not None else p.get("location")
    tk = p.get("type") or p.get("pop_type")
    cul = p.get("culture")
    sol = p.get("sol")
    sol = round(float(sol), 2) if isinstance(sol, (int, float)) else None
    if sid is None and tk is None and cul is None and sol is None:
        return None
    return (sid, tk, cul, sol)


def _movie_pop_card(p, source):
    """POP 样本 (soldiers/families/elites/civilians/访谈) → 角色卡 (姓名待生成)。
    同时兼容池字段 (state/type) 与访谈快照字段 (location/pop_type/region_name),
    并携带 pop_key 身份指纹供选角去重。"""
    if not p or not isinstance(p, dict):
        return None
    tk = p.get("type") or p.get("pop_type")
    t = _journal.POP_TYPE_NAMES.get(tk, tk or "平民")
    rel = _religion_zh(p.get("religion")) or p.get("religion") or "未知信仰"
    return {
        "name": None, "role": t,
        "culture": p.get("culture") or "未知文化",
        "religion": rel,
        "state": p.get("state_name") or p.get("state") or p.get("region_name"),
        "place": p.get("hub_name"),
        "sol": p.get("sol"), "literacy": p.get("literacy_pct"),
        "income": None, "expense": None, "family": None,
        "source": source,
        "pop_id": p.get("pop_id"),
        "pop_key": _movie_pop_key(p),
    }


def _movie_protagonist(rnd, data, snap, year):
    """主角: 从真实人物样本取 1 名 (姓名由程序按文化+种子生成, 与杂志文章同机制)。
    优先: 民生访谈家庭 > 战争年士兵 > 失业者/殷实之家 > 平民/精英样本。"""
    player = snap.get("player") or "未知"
    cands = []
    fi = snap.get("family_interview") or {}
    if fi:
        t = _journal.POP_TYPE_NAMES.get(fi.get("pop_type"),
                                        fi.get("pop_type") or "平民")
        rel = _religion_zh(fi.get("religion")) or "未知信仰"
        family_bits = []
        cc = fi.get("children_count")
        if isinstance(cc, int) and cc > 0:
            family_bits.append(f"子女{cc}人")
        if fi.get("wife_works"):
            family_bits.append("配偶在外做工")
        cands.append({
            "name": None, "role": t,
            "culture": fi.get("culture") or "未知文化",
            "religion": rel,
            "state": fi.get("region_name") or "未知州",
            "place": fi.get("hub_name"),
            "sol": fi.get("sol"), "literacy": fi.get("literacy_pct"),
            "income": fi.get("income"), "expense": fi.get("expense"),
            "family": ("，".join(family_bits)) or None,
            "source": "民生访谈家庭",
            "pop_id": fi.get("pop_id"),
            "pop_key": _movie_pop_key(fi),
        })
    if data.get("player_at_war"):
        for p in (data.get("soldiers") or [])[:3]:
            card = _movie_pop_card(p, "士兵样本")
            if card:
                cands.append(card)
    for key, src in (("unemployed_interview", "失业者访谈"),
                     ("top_sol_peer", "殷实之家")):
        p = snap.get(key) or {}
        if p:
            card = _movie_pop_card(p, src)
            if card:
                cands.append(card)
    for grp, src in (("civilians", "平民样本"), ("families", "后方家庭样本"),
                     ("elites", "精英样本")):
        for p in (data.get(grp) or [])[:2]:
            card = _movie_pop_card(p, src)
            if card:
                cands.append(card)
    if not cands:
        return {"name": None, "role": "无名氏", "source": "暂无存档人物样本"}
    # 家庭卡加权优先 (家庭/收支数据最全, 最像「主角」); 其余样本等权
    w = [9 if c.get("source") == "民生访谈家庭" else 1 for c in cands]
    card = rnd.choices(cands, weights=w, k=1)[0]
    ck = None
    if card.get("culture"):
        ck = culture_key_from_zh(str(card["culture"]))
    try:
        nm = person_names(f"{year}|{player}|movie|protagonist",
                          [("主角", ck)], genders={"主角": "male"})
        card["name"] = nm.get("主角")
    except Exception:
        card["name"] = None
    return card


def _movie_antagonist(rnd, data, snap):
    """反派: 战争年敌国+敌将 / 敌对利益集团领袖 / 罪案人物 / 时疫 / 宿敌。"""
    battles = data.get("battles") or []
    if data.get("player_at_war") and battles:
        b = rnd.choice(battles[:4])
        atk, dfd = b.get("attacker") or {}, b.get("defender") or {}
        for sd in (atk, dfd):
            if sd.get("country"):
                return {
                    "name": sd.get("commander") or sd.get("country"),
                    "role": f"{sd['country']}统帅",
                    "culture": None, "religion": None,
                    "state": b.get("place"), "place": None,
                    "sol": None, "literacy": None,
                    "income": None, "expense": None, "family": None,
                    "source": "战役数据",
                    "desc": (f"在{b.get('place') or '未知地点'}与{atk.get('country') or '攻方'}"
                             f"、{dfd.get('country') or '守方'}交战的敌方统帅"),
                }
    igs = snap.get("interest_groups") or []
    opps = [g for g in igs
            if g.get("leader_name") and not g.get("in_government")]
    if opps:
        g = rnd.choice(opps[:5])
        ig_nm = _journal.ig_zh(g.get("name"), g.get("definition"))
        names = _journal.chamber_names(data)
        seat = _journal.ig_seat_text(
            g, _journal.ig_seat_map(igs, _journal.upper_house_seats(data.get("pop"))),
            names["upper"])
        return {
            "name": g.get("leader_name"),
            "role": f"{ig_nm}领袖",
            "culture": g.get("leader_culture") or "未知文化",
            "religion": g.get("leader_religion") or "未知信仰",
            "state": g.get("leader_home_region"), "place": None,
            "sol": None, "literacy": None,
            "income": None, "expense": None, "family": None,
            "source": "利益集团",
            "desc": (f"{ig_nm}领袖，意识形态为{g.get('leader_ideology') or '未知'}"
                     + (f"，{seat}" if seat else "")),
        }
    crime = data.get("crime") or data.get("crime_big") or {}
    if crime:
        name = None
        for ln in str((crime.get("sections") or {}).get("case") or "").split("\n"):
            m = re.match(r"- 【(犯罪嫌疑人|真凶)】([^，,]+)", ln)
            if m:
                name = m.group(2).strip()
                break
        if name:
            return {"name": name, "role": "犯罪嫌疑人", "culture": None,
                    "religion": None, "state": None, "place": None,
                    "sol": None, "literacy": None, "income": None,
                    "expense": None, "family": None,
                    "source": "罪案档案",
                    "desc": "本年度档案罪案中的被控加害人"}
    epi = snap.get("epidemic") or {}
    if epi.get("active"):
        ob = (epi.get("outbreaks") or [{}])[0]
        tot = ob.get("totals") or {}
        return {
            "name": ob.get("disease") or "时疫",
            "role": "时疫", "culture": None, "religion": None,
            "state": ob.get("alias"), "place": None,
            "sol": None, "literacy": None, "income": None,
            "expense": None, "family": None,
            "source": "疫情台账",
            "desc": (f"{ob.get('disease') or '时疫'}肆虐，全国染病"
                     f"{_movie_int(tot.get('infected'))}人、病亡"
                     f"{_movie_int(tot.get('deaths'))}人"),
        }
    rivals = snap.get("rivals") or []
    if rivals:
        r0 = rivals[0]
        nm = r0.get("name") or r0.get("country") or "宿敌"
        return {"name": nm, "role": "宿敌", "culture": None, "religion": None,
                "state": None, "place": None, "sol": None, "literacy": None,
                "income": None, "expense": None, "family": None,
                "source": "外交档案", "desc": f"与我国互为宿敌的{nm}"}
    return {"name": None, "role": "未知对手", "source": "暂无存档对手数据"}


def _movie_supporting(rnd, data, snap, protagonist, year):
    """配角 0~2 名: 全部取自与主角不同的 POP 样本 (街坊/邻里/乡绅/同乡,
    每组至多取 1 名, 跨组去重), 保证卡司来自不同 POP, 职业/州/生活水平
    自然拉开差异。池子耗尽时配角为空 (「暂无」), 不复制家人当配角。"""
    out = []
    player = snap.get("player") or "未知"
    used = set()
    pk0 = (protagonist or {}).get("pop_key")
    if pk0 is not None:
        used.add(pk0)
    pools = (("civilians", "街坊"), ("families", "邻里"),
             ("elites", "乡绅"), ("soldiers", "同乡"))
    for grp, label in pools:
        if len(out) >= 2:
            break
        cands = []
        for p in (data.get(grp) or []):
            if not isinstance(p, dict):
                continue
            k = _movie_pop_key(p)
            if k is not None and k in used:
                continue
            cands.append(p)
        if not cands:
            continue
        p = rnd.choice(cands)
        k = _movie_pop_key(p)
        if k is not None:
            used.add(k)
        ck = p.get("culture_key")
        nm = {}
        if ck:
            try:
                nm = person_names(f"{year}|{player}|movie|supporting2|{grp}",
                                  [("配角", ck)])
            except Exception:
                nm = {}
        card = _movie_pop_card(p, label)
        card["name"] = nm.get("配角")
        out.append(card)
    return out[:2]


def _movie_battle_line(b):
    atk, dfd = b.get("attacker") or {}, b.get("defender") or {}
    status = {"attacker_victory": "攻方获胜",
              "defender_victory": "守方获胜"}.get(
        b.get("status"), b.get("status") or "结果未知")
    return (f"{b.get('place') or '地点未知'}之战，自{b.get('start_date') or '未知'}起，"
            f"{atk.get('country') or '攻方'}对{dfd.get('country') or '守方'}，"
            f"以{status}告终")


def _movie_themes(rnd, data, snap):
    """主题/事件 1~2 张事件卡 (全部来自真实存档)。"""
    candidates = []
    battles = data.get("battles") or []
    if battles:
        candidates.append(("战役", _movie_battle_line(battles[0])))
    laws = snap.get("laws_enacted") or []
    if laws:
        candidates.append(("法律变革", "本年新施行法律：" + "、".join(
            _journal.law_zh(str(x)) for x in laws[:3])))
    epi = snap.get("epidemic") or {}
    if epi.get("active"):
        ob = (epi.get("outbreaks") or [{}])[0]
        tot = ob.get("totals") or {}
        candidates.append(("疫情", f"{ob.get('disease') or '时疫'}"
                                  f"（{ob.get('alias') or ''}）自{ob.get('since') or '未知'}年"
                                  f"起蔓延，全国染病{_movie_int(tot.get('infected'))}人、"
                                  f"病亡{_movie_int(tot.get('deaths'))}人"))
    crime = data.get("crime") or data.get("crime_big") or {}
    if crime:
        ct = crime.get("type") or crime.get("crime_type") or "罪案"
        candidates.append(("罪案", f"地方突发一宗{ct}案，震动街巷"))
    migs = data.get("migrations") or []
    if migs:
        m0 = migs[0]
        fr = (m0.get("origin_state") or m0.get("source")
              or m0.get("from_state") or "一地")
        to = (m0.get("target_name") or m0.get("to_state")
              or m0.get("target_state") or "他处")
        n = (m0.get("num_people") or m0.get("count")
             or m0.get("total") or m0.get("people") or "若干")
        candidates.append(("移民", f"人口迁移：{fr}至{to}，人数{n}"))
    convs = data.get("conversions") or []
    if convs:
        candidates.append(("改信", f"境内多处社区正经历改信与文化同化的冲击（涉及{len(convs)}支群体）"))
    sm = snap.get("stock_market") or {}
    if isinstance(sm.get("avg_change"), (int, float)):
        candidates.append(("股市", f"本年度股市平均涨跌{sm['avg_change']}%"))
    if data.get("ruler") and data["ruler"].get("activity"):
        candidates.append(("朝局", f"统治者活动：{data['ruler']['activity']}"))
    if not candidates:
        return []
    # 情势主卡优先: 战争年战役卡、疫情年疫情卡 先入
    order = []
    if data.get("player_at_war"):
        order.append("战役")
    if epi.get("active"):
        order.append("疫情")
    used = set(order)
    picks = [(k, t) for k, t in candidates if k in used]
    rest = [(k, t) for k, t in candidates if k not in used]
    if rest and rnd.random() < 0.5:
        picks.append(rnd.choice(rest))
    if not picks and rest:
        picks.append(rnd.choice(rest))
    if not picks and candidates:
        picks.append(candidates[0])
    return [{"kind": k, "title": k, "facts": t} for k, t in picks[:2]]


def _movie_finale(rnd, data, snap, genre):
    """结局: 按 题材 × 本年情势 加权, 种子掷定 (程序给定, 模型照写)。
    与题材/情势相冲突的结局权重归零 (如无罪案年份的「反派伏法」)。"""
    gids = [g.get("id") for g in genre]
    weights = {fid: 1 for fid, _z, _d in MOVIE_FINALES}
    if data.get("player_at_war"):
        weights.update({"victory": 3, "sacrifice": 2, "hope": 2, "parting": 1})
    epi = snap.get("epidemic") or {}
    if epi.get("active"):
        weights.update({"relief": 3, "hope": 3, "parting": 1, "sacrifice": 1})
    has_crime = bool(data.get("crime") or data.get("crime_big"))
    if has_crime:
        weights.update({"justice": 3, "truth": 3, "redemption": 1})
    if "romance" in gids:
        weights.update({"true_love": 3, "parting": 2, "open_ending": 1})
    if "comedy" in gids or "slapstick" in gids:
        weights.update({"reunion": 3, "merry": 3, "reconcile": 2})
    if any(g in ("detective", "thriller", "horror") for g in gids):
        weights.update({"truth": 2, "justice": 2, "hope": 2})
    if any(g in ("action", "historical", "adventure") for g in gids):
        weights.update({"victory": 2, "sacrifice": 2, "departure": 1})
    # 冲突结局归零: 罪案向结局只在有罪案或侦探/惊悚/恐怖题材时可取
    if not has_crime and not any(g in ("detective", "thriller", "horror")
                                 for g in gids):
        weights["justice"] = 0
        weights["truth"] = 0
    # 爱情向结局只在爱情题材时可取
    if "romance" not in gids:
        weights["true_love"] = 0
    # 喜剧向结局只在喜剧/闹剧题材时可取
    if not ("comedy" in gids or "slapstick" in gids):
        weights["merry"] = 0
    # 凯旋结局只在战争年或动作/历史/冒险题材时可取
    if not data.get("player_at_war") and not any(
            g in ("action", "historical", "adventure") for g in gids):
        weights["victory"] = 0
    items = [k for k in weights if weights[k] > 0]
    if not items:
        items = list(weights.keys())
    ws = [max(weights[k], 1) for k in items]
    fid = rnd.choices(items, weights=ws, k=1)[0]
    zh, desc = MOVIE_FINALE_DESC[fid]
    return {"id": fid, "zh": zh, "desc": desc}


def _movie_data(melted, snap, ctx, data, year, folder=None):
    """每期电影剧本 7 槽数据 (确定性, 种子=年份)。全部取自真实存档,
    LLM 只负责把槽位值扩写成剧本散文。"""
    try:
        rnd = random.Random(f"{year or 0}|movie")
        ledger = _movie_ledger_load(folder) if folder else []
        movie = {"seed": year or 0, "term": _movie_term(snap, year or 0)}
        genre = _movie_genre_pick(rnd, data, snap, ledger, year or 0)
        movie["genre"] = genre
        movie["setting"] = _movie_setting(rnd, data, snap)
        prot = _movie_protagonist(rnd, data, snap, year or 0)
        movie["protagonist"] = prot
        movie["antagonist"] = _movie_antagonist(rnd, data, snap)
        movie["supporting"] = _movie_supporting(rnd, data, snap, prot, year or 0)
        movie["themes"] = _movie_themes(rnd, data, snap)
        movie["finale"] = _movie_finale(rnd, data, snap, genre)
        if folder:
            _movie_ledger_update(folder, year or 0, movie)
        return movie
    except Exception as e:
        print(f"[movie] 剧本数据构建失败: {e}")
        return {"seed": year or 0, "term": _movie_term(snap, year or 0),
                "error": str(e)}


_POOL_MIGRATION_LAWS = (
    "law_no_migration_controls", "law_migration_controls", "law_closed_borders",
)


def _prev_magazine_routes(folder, year):
    """读取上一年 magazine_{year-1}.json 中已报道过的移民路线键, 防连年撞车。"""
    used = set()
    if not folder or not year:
        return used
    path = os.path.join(folder, f"magazine_{year - 1}.json")
    if not os.path.isfile(path):
        return used
    try:
        with open(path, encoding="utf-8") as fp:
            prev = json.load(fp)
    except Exception:
        return used
    if not isinstance(prev, dict):
        return used
    pkg = prev.get("migration_pkg") or {}
    if pkg.get("featured_route_key"):
        used.add(pkg["featured_route_key"])
    for r in (prev.get("migrations") or [])[:3]:
        if isinstance(r, dict):
            used.add(f"bucket|{r.get('origin_state')}|{r.get('target_state')}|{r.get('culture_id')}")
    return used


def _state_arrival_and_employer(melted, ctx, cid, sid, sobj, by_state, bmap, bobjs, loc, gm, pops):
    """提炼迁入州的抵达方式 (海港/铁路) 与最大招工生产建筑。"""
    has_port = False
    has_rail = False
    best_bid = None
    best_staff = -1
    _NON_EMPLOYERS = ("building_urban_center", "building_port", "building_railway",
                      "building_barracks", "building_naval_base", "building_conscription_center",
                      "building_government_administration", "building_trade_center",
                      "building_financial_district", "building_manor_house")
    for bid in (by_state.get(sid) or []):
        bt = bmap.get(bid)
        bo = bobjs.get(bid) or {}
        stf = bo.get("staffing") or 0
        if bt == "building_port" and stf > 0:
            has_port = True
        elif bt == "building_railway" and stf > 0:
            has_rail = True
        elif (bt and bt not in _NON_EMPLOYERS
              and not bt.startswith("building_subsistence")
              and stf > best_staff):
            best_staff = stf
            best_bid = bid
    arrival = []
    if has_port:
        p_hub = _hub_name_for(sobj, "port")
        arrival.append(f"经由{p_hub}港乘船抵岸" if p_hub else "经由海港乘船抵岸")
    if has_rail:
        c_hub = _hub_name_for(sobj, "city")
        arrival.append(f"沿铁路干线入{c_hub}" if c_hub else "沿铁路干线抵达")
    emp_line = None
    if best_bid is not None and best_bid in bobjs:
        try:
            bt = bmap.get(best_bid)
            hub = _hub_name_for(sobj, _hub_for_building(bt)) if bt else None
            emp_line = _pool_building_text(
                melted, ctx, cid, best_bid, bobjs[best_bid], loc, gm,
                pops=pops, place=hub)
        except Exception:
            emp_line = None
    return "、".join(arrival), emp_line


def _fp_unpack(rec):
    """兼容 pops_<year>.json 紧凑列表 [type, state, culture, religion, workforce] 与 dict 格式。"""
    if isinstance(rec, (list, tuple)) and len(rec) >= 5:
        return rec[0], rec[1], rec[2], rec[3], rec[4]
    if isinstance(rec, dict):
        return (rec.get("type"), rec.get("state"), rec.get("culture"),
                rec.get("religion"), rec.get("workforce"))
    return None, None, None, None, 0


def _state_level_occ_shifts(prev_fp, cur_fp, ctx):
    """对比上年与本年 POP 指纹, 按 (state, type) 汇总跨年州级职业大转型。"""
    if not prev_fp or not cur_fp:
        return []
    prev_agg = {}
    for rec in prev_fp.values():
        tp, st, _c, _r, wf = _fp_unpack(rec)
        if st is not None and tp and isinstance(wf, (int, float)) and wf > 0:
            prev_agg[(st, tp)] = prev_agg.get((st, tp), 0) + wf
    cur_agg = {}
    for rec in cur_fp.values():
        tp, st, _c, _r, wf = _fp_unpack(rec)
        if st is not None and tp and isinstance(wf, (int, float)) and wf > 0:
            cur_agg[(st, tp)] = cur_agg.get((st, tp), 0) + wf
    by_state = {}
    for key in set(prev_agg) | set(cur_agg):
        st, tp = key
        delta = cur_agg.get(key, 0) - prev_agg.get(key, 0)
        if abs(delta) >= 200:
            by_state.setdefault(st, []).append((delta, tp, prev_agg.get(key, 0), cur_agg.get(key, 0)))
    shifts = []
    for sid, items in by_state.items():
        outs = sorted([x for x in items if x[0] < 0], key=lambda x: x[0])
        ins = sorted([x for x in items if x[0] > 0], key=lambda x: -x[0])
        if not outs or not ins:
            continue
        score = min(abs(outs[0][0]), ins[0][0])
        if score < 300:
            continue
        shifts.append({
            "score": score,
            "state_id": sid,
            "state_name": ctx.state_zh(sid) or f"州{sid}",
            "out_top": outs[:2],
            "in_top": ins[:3],
        })
    shifts.sort(key=lambda x: -x["score"])
    return shifts


def _yoy_religion_shift_line(prev_fp, cur_fp):
    """跨年全国劳动力信仰净消长摘要 (供改信与同化节)。"""
    if not prev_fp or not cur_fp:
        return None
    p_rel, c_rel = {}, {}
    for rec in prev_fp.values():
        _tp, _st, _c, r, wf = _fp_unpack(rec)
        if r and isinstance(wf, (int, float)) and wf > 0:
            p_rel[r] = p_rel.get(r, 0) + wf
    for rec in cur_fp.values():
        _tp, _st, _c, r, wf = _fp_unpack(rec)
        if r and isinstance(wf, (int, float)) and wf > 0:
            c_rel[r] = c_rel.get(r, 0) + wf
    deltas = []
    for r in set(p_rel) | set(c_rel):
        d = int(round(c_rel.get(r, 0) - p_rel.get(r, 0)))
        if abs(d) >= 1000:
            deltas.append((d, _religion_zh(r) or r))
    if not deltas:
        return None
    gainers = sorted([x for x in deltas if x[0] > 0], key=lambda x: -x[0])[:2]
    losers = sorted([x for x in deltas if x[0] < 0], key=lambda x: x[0])[:2]
    bits = []
    for d, rzh in gainers:
        bits.append(f"{rzh}净增约{_fmt_mig_people(d)}名劳动力")
    for d, rzh in losers:
        bits.append(f"{rzh}净减约{_fmt_mig_people(abs(d))}名劳动力")
    if not bits:
        return None
    return "跨年全国信仰消长：" + "，".join(bits) + "。"


def _build_migration_pkg(melted, snap, ctx, rnd, country, cid, data,
                         pops, state_ids, prev_fp, cur_fp, folder, year):
    """构建《迁徙与蜕变》4 节高风味结构化素材包 (data["migration_pkg"])。"""
    loc = _load_loc_all()
    unit = currency_unit(country_obj=country)
    laws = snap.get("active_laws") or query_laws(melted, cid)
    insts = ctx.institution_levels(cid) or {}
    by_state, bmap, bobjs = ctx.buildings_index(state_ids)
    gm = build_goods_map()
    hm = build_homeland_map() or _MELT_CULTURE_HOMELANDS
    const_corpus = _journal._load_constitution_corpus()
    prev_routes = _prev_magazine_routes(folder, year)
    prim_ids = set((country or {}).get("cultures") or [])
    flavor_sids = set()

    # ---------- 1. migrants: 三级优先级漏斗 + 跨年去重 ----------
    mig_lines = []
    focus_sid = None
    focus_state_zh = None
    focus_cul_id = None
    focus_cul_key = None
    focus_cul_zh = None
    featured_route_key = None
    is_mass_migration = False
    has_compare = False

    mm_in = [x for x in (snap.get("mass_migrations") or [])
             if x.get("direction") == "inbound"]
    msum = snap.get("migration_summary") or {}
    top_in = msum.get("top_inbound_states") or []

    picked_mm = None
    if mm_in:
        fresh_mm = [x for x in mm_in
                    if f"mass|{x.get('target_state_id')}|{x.get('culture_id')}" not in prev_routes]
        cand_mm = fresh_mm or mm_in
        picked_mm = cand_mm[0]
        is_mass_migration = True
        focus_sid = picked_mm.get("target_state_id")
        focus_state_zh = picked_mm.get("target_state") or ctx.state_zh(focus_sid)
        focus_cul_id = picked_mm.get("culture_id")
        focus_cul_key = picked_mm.get("culture_key")
        focus_cul_zh = picked_mm.get("culture_zh") or "外邦"
        featured_route_key = f"mass|{focus_sid}|{focus_cul_id}"
        oc = picked_mm.get("origin_country") or "海外"
        ann_in = picked_mm.get("annual_in_people") or 0
        mig_lines.append(
            f"【跨国大规模移民潮】大批{focus_cul_zh}人正自{oc}涌向{focus_state_zh}，"
            f"该州全年迁入约{_fmt_mig_people(ann_in)}人。")
        if len(mm_in) >= 2:
            o2 = mm_in[1] if mm_in[0] is picked_mm else mm_in[0]
            mig_lines.append(
                f"同期另一股大规模移民潮：{o2.get('culture_zh') or '外邦'}人自"
                f"{o2.get('origin_country') or '海外'}涌入{o2.get('target_state')}，"
                f"全年迁入约{_fmt_mig_people(o2.get('annual_in_people') or 0)}人。")
    elif top_in:
        fresh_in = [x for x in top_in
                    if f"inbound|{x.get('state_id')}" not in prev_routes]
        st_in = (fresh_in or top_in)[0]
        focus_sid = st_in.get("state_id")
        focus_state_zh = st_in.get("state") or ctx.state_zh(focus_sid)
        featured_route_key = f"inbound|{focus_sid}"
        ann_in = st_in.get("annual_in") or 0
        src_parts = []
        if st_in.get("foreign_countries"):
            src_parts.append(f"海外来自{'、'.join(st_in['foreign_countries'][:3])}")
        if st_in.get("domestic_states"):
            dnames = [d.get("state") for d in st_in["domestic_states"][:3] if d.get("state")]
            if dnames:
                src_parts.append(f"国内自{'、'.join(dnames)}等{st_in.get('domestic_count') or len(dnames)}州迁入")
        src_txt = f"（{'；'.join(src_parts)}）" if src_parts else ""
        mig_lines.append(
            f"【热门迁入潮】{focus_state_zh}全年迁入约{_fmt_mig_people(ann_in)}人{src_txt}。")
        # 挑一个来源州做推拉对比
        origin_sid = None
        if st_in.get("domestic_states"):
            origin_sid = st_in["domestic_states"][0].get("state_id")
        elif st_in.get("foreign_states"):
            origin_sid = st_in["foreign_states"][0].get("state_id")
        if origin_sid is not None:
            o_sobj = ctx.state_object(origin_sid) or {}
            t_sobj = ctx.state_object(focus_sid) or {}
            o_ps = o_sobj.get("pop_statistics") or {}
            t_ps = t_sobj.get("pop_statistics") or {}
            ow, tw = o_ps.get("wage"), t_ps.get("wage")
            ou = o_ps.get("population_unemployed_workforce")
            tu = t_ps.get("population_unemployed_workforce")
            o_zh = ctx.state_zh(origin_sid) or "迁出地"
            cmp_bits = []
            if isinstance(ow, (int, float)) and isinstance(tw, (int, float)) and ow > 0:
                cmp_bits.append(f"工钱水平：{o_zh}工资指数约{ow:.0f}，{focus_state_zh}约{tw:.0f}")
            if isinstance(ou, (int, float)) and isinstance(tu, (int, float)):
                cmp_bits.append(f"失业劳动力：{o_zh}约{int(round(ou)):,}人，{focus_state_zh}约{int(round(tu)):,}人")
            o_evs = _state_eligible_voter_stats(o_ps)
            t_evs = _state_eligible_voter_stats(t_ps)
            if o_evs.get("fully_accepted_pct") is not None and t_evs.get("fully_accepted_pct") is not None:
                cmp_bits.append(
                    f"完全接纳人口占比：{o_zh}约{o_evs['fully_accepted_pct']}%，"
                    f"{focus_state_zh}约{t_evs['fully_accepted_pct']}%")
            if cmp_bits:
                has_compare = True
                mig_lines.append("迁出地与迁入地推拉对照：" + "；".join(cmp_bits) + "。")
    else:
        # 兜底: 去重后的大额迁出桶
        raw_migs = [r for r in (data.get("migrations") or [])
                    if f"bucket|{r.get('origin_state')}|{r.get('target_state')}|{r.get('culture_id')}" not in prev_routes]
        raw_migs = raw_migs or (data.get("migrations") or [])
        if raw_migs:
            r0 = raw_migs[0]
            focus_sid = r0.get("target_state")
            focus_state_zh = r0.get("target_name") or ctx.state_zh(focus_sid)
            focus_cul_id = r0.get("culture_id")
            focus_cul_key = r0.get("culture_key")
            focus_cul_zh = r0.get("culture_zh")
            featured_route_key = f"bucket|{r0.get('origin_state')}|{focus_sid}|{focus_cul_id}"
            for r in raw_migs[:3]:
                cul = r.get("culture_zh") or ""
                rel = r.get("religion_zh") or ""
                who = f"的{rel}{cul}人" if (rel and cul) else (f"的{cul}人" if cul else "")
                acc = _journal.ACCEPTANCE_NAMES.get(r.get("target_acceptance_status"), "")
                acc_s = f"，在新家园接受度为{acc}" if acc else ""
                mig_lines.append(
                    f"- 从{r.get('origin_state')}迁入{r.get('target_name')}{who}，"
                    f"约{_fmt_mig_people(r.get('num_people') or 0)}人{acc_s}。")

    # 补充全国移民总势与迁入州抵达方式/招工建筑/代表移民 POP + 衣食住行
    if msum.get("total_annual_in", 0) >= 1000:
        net = msum.get("net_annual") or 0
        net_s = (f"，跨国净{'迁入' if net > 0 else '迁出'}约{_fmt_mig_people(abs(net))}人"
                 if abs(net) >= 1000 else "")
        mig_lines.append(
            f"全国人口流动背景：各州全年合计迁入约{_fmt_mig_people(msum['total_annual_in'])}人、"
            f"迁出约{_fmt_mig_people(msum.get('total_annual_out') or 0)}人{net_s}。")

    mig_pop = None
    if focus_sid is not None:
        flavor_sids.add(focus_sid)
        f_sobj = ctx.state_object(focus_sid) or {}
        f_ps = f_sobj.get("pop_statistics") or {}
        arr_txt, emp_line = _state_arrival_and_employer(
            melted, ctx, cid, focus_sid, f_sobj, by_state, bmap, bobjs, loc, gm, pops)
        if arr_txt:
            mig_lines.append(f"抵达通道：{focus_state_zh}交通条件允许移民{arr_txt}。")
        if emp_line:
            mig_lines.append(f"当地主要招工去处：{emp_line}")
        if is_mass_migration:
            tw = f_ps.get("wage")
            tu = f_ps.get("population_unemployed_workforce")
            t_evs = _state_eligible_voter_stats(f_ps)
            f_bits = []
            if isinstance(tw, (int, float)) and tw > 0:
                f_bits.append(f"州工资指数约{tw:.0f}")
            if isinstance(tu, (int, float)):
                f_bits.append(f"失业劳动力仅约{int(round(tu)):,}人")
            if t_evs.get("fully_accepted_pct") is not None:
                f_bits.append(f"完全接纳人口占比约{t_evs['fully_accepted_pct']}%")
            if f_bits:
                has_compare = True
                mig_lines.append(f"{focus_state_zh}拉力条件：" + "，".join(f_bits) + "。")
        # 从迁入州挑选代表移民 POP (优先同文化或非主体文化)
        st_pops = [(pid, o) for pid, o in pops.items()
                   if o.get("location") == focus_sid and _pool_workforce_ok(o)]
        if focus_cul_id is not None:
            same_c = [x for x in st_pops if x[1].get("culture") == focus_cul_id]
        else:
            same_c = []
        non_prim = [x for x in st_pops if x[1].get("culture") not in prim_ids]
        cand_mp = same_c or non_prim or st_pops
        if cand_mp:
            cand_mp.sort(key=lambda x: -(x[1].get("workforce") or 0))
            mig_pop = cand_mp[0]
            mpid, mpo = mig_pop
            if focus_cul_id is None:
                focus_cul_id = mpo.get("culture")
                focus_cul_key = culture_id_to_key(focus_cul_id)
                focus_cul_zh = culture_id_to_name(focus_cul_id)
            mig_lines.append("【移民代表切片】" + _pool_pop_text(mpid, mpo, ctx, loc, unit=unit, snap=snap))
            mig_lines.extend(_pool_consumption_basket_lines(
                snap, ctx, mpo, unit, f"{year}|{cid}|mig_rep|{mpid}", flavor=True))

    # ---------- 2. transformed: 同 ID 转变 + 州级职业大转型双轨 ----------
    trans_lines = []
    trans_track = None
    trans_sid = None
    trans_cul_key = None
    trans_has_up = False
    trans_has_down = False
    pros = sorted(data.get("promotions") or [], key=lambda x: -(x.get("workforce") or 0))
    big_pros = [p for p in pros if (p.get("workforce") or 0) >= 50]
    shifts = _state_level_occ_shifts(prev_fp, cur_fp, ctx)
    _SRANK = {"slaves": 0, "peasants": 0, "laborers": 0,
              "farmers": 1, "soldiers": 1, "machinists": 1, "clerks": 1,
              "shopkeepers": 2, "clergymen": 2, "officers": 2,
              "academics": 2, "bureaucrats": 2, "engineers": 2,
              "aristocrats": 3, "capitalists": 3}

    if shifts and (not big_pros or shifts[0]["score"] >= 1000):
        trans_track = "state_shift"
        sh = shifts[0]
        trans_sid = sh["state_id"]
        flavor_sids.add(trans_sid)
        out_txt = "、".join(
            f"{_journal.POP_TYPE_NAMES.get(tp, tp)}减少约{_fmt_mig_people(abs(d))}人"
            for d, tp, _p, _c in sh["out_top"])
        in_txt = "、".join(
            f"{_journal.POP_TYPE_NAMES.get(tp, tp)}增加约{_fmt_mig_people(d)}人"
            for d, tp, _p, _c in sh["in_top"])
        trans_lines.append(
            f"【年度产业转型潮】{sh['state_name']}本年出现大规模转行潮："
            f"{out_txt}；与此同时，{in_txt}。")
        in_tp = sh["in_top"][0][1]
        out_tp = sh["out_top"][0][1]
        if _SRANK.get(in_tp, 1) > _SRANK.get(out_tp, 0):
            trans_has_up = True
            trans_lines.append(f"整体流向：由{_journal.POP_TYPE_NAMES.get(out_tp, out_tp)}转向"
                               f"{_journal.POP_TYPE_NAMES.get(in_tp, in_tp)}（阶层跃升）。")
        elif _SRANK.get(in_tp, 1) < _SRANK.get(out_tp, 0):
            trans_has_down = True
            trans_lines.append(f"整体流向：由{_journal.POP_TYPE_NAMES.get(out_tp, out_tp)}转向"
                               f"{_journal.POP_TYPE_NAMES.get(in_tp, in_tp)}（生计下沉）。")
        # 抽一个新职业 POP + 一个旧职业对照 POP
        in_pops = [(pid, o) for pid, o in pops.items()
                   if o.get("location") == trans_sid and o.get("type") == in_tp and _pool_workforce_ok(o)]
        out_pops = [(pid, o) for pid, o in pops.items()
                    if o.get("location") == trans_sid and o.get("type") == out_tp and _pool_workforce_ok(o)]
        if in_pops:
            in_pops.sort(key=lambda x: -(x[1].get("workforce") or 0))
            ipid, io = in_pops[0]
            trans_cul_key = culture_id_to_key(io.get("culture"))
            trans_lines.append("【转入新行当代表】" + _pool_pop_text(ipid, io, ctx, loc, unit=unit, snap=snap))
            wp = io.get("workplace")
            if wp is not None and wp in bobjs:
                try:
                    tsobj = ctx.state_object(trans_sid) or {}
                    hub = _hub_name_for(tsobj, _hub_for_building(bmap.get(wp))) if bmap.get(wp) else None
                    trans_lines.append("新行当工作场所：" + _pool_building_text(
                        melted, ctx, cid, wp, bobjs[wp], loc, gm, pops=pops, place=hub))
                except Exception:
                    pass
            jsat = io.get("job_satisfaction")
            if isinstance(jsat, (int, float)):
                sat_zh = "颇为满意" if jsat > 0.2 else ("尚算安稳" if jsat >= -0.1 else "怨言颇多")
                trans_lines.append(f"职业满意度：{sat_zh}。")
            trans_lines.extend(_pool_consumption_basket_lines(
                snap, ctx, io, unit, f"{year}|{cid}|mig_trans|{ipid}", flavor=True))
        if out_pops:
            out_pops.sort(key=lambda x: -(x[1].get("workforce") or 0))
            opid, oo = out_pops[0]
            trans_lines.append("【旧行当对照】" + _pool_pop_text(opid, oo, ctx, loc, unit=unit, snap=snap))
    elif pros:
        trans_track = "promotions"
        for p in pros[:3]:
            old_k, new_k = p.get("old_type"), p.get("new_type")
            old = _journal.POP_TYPE_NAMES.get(old_k, old_k or "未知职业")
            new = _journal.POP_TYPE_NAMES.get(new_k, new_k or "未知职业")
            st_nm = p.get("state_name") or p.get("state") or "未知州"
            if trans_sid is None and p.get("state") is not None:
                trans_sid = p.get("state")
                flavor_sids.add(trans_sid)
            if trans_cul_key is None and p.get("culture_key"):
                trans_cul_key = p.get("culture_key")
            orank, nrank = _SRANK.get(old_k), _SRANK.get(new_k)
            if orank is not None and nrank is not None:
                if nrank > orank:
                    shift_s, trans_has_up = "（阶层跃升）", True
                elif nrank < orank:
                    shift_s, trans_has_down = "（生计下沉）", True
                else:
                    shift_s, trans_has_down = "（同行当转换）", True
            else:
                shift_s = ""
            who = f"{p.get('religion_zh') or ''}{p.get('culture_zh') or ''}人群中的" if (p.get("culture_zh") or p.get("religion_zh")) else ""
            wf = p.get("workforce")
            wf_s = f"{int(round(wf)):,}名劳动力" if isinstance(wf, (int, float)) else "部分劳动力"
            trans_lines.append(f"- {st_nm}的{who}{wf_s}由{old}转为{new}{shift_s}。")

    # ---------- 3. assimilation: 改信与同化生态卡 ----------
    assim_lines = []
    assim_sids = []
    assim_cul_key = None
    assim_homeland = False
    cit_l = next((l for l in _POOL_CITIZENSHIP_LAWS if l in laws), None)
    ch_l = next((l for l in _POOL_CHURCH_LAWS if l in laws), None)
    edu_l = next((l for l in _POOL_EDUCATION_LAWS if l in laws), None)
    mig_l = next((l for l in _POOL_MIGRATION_LAWS if l in laws), None)
    law_bits = []
    if cit_l:
        cr = _POOL_CITIZENSHIP_RULES.get(cit_l) or const_corpus.get(cit_l) or ""
        law_bits.append(f"公民权法：{loc.get(cit_l, _journal.law_zh(cit_l))}" + (f"（{cr.rstrip('。')}）" if cr else ""))
    if ch_l:
        chr_s = _pool_church_rule_text(ch_l, snap.get("religion")) or const_corpus.get(ch_l) or ""
        law_bits.append(f"政教关系：{loc.get(ch_l, _journal.law_zh(ch_l))}" + (f"（{chr_s.rstrip('。')}）" if chr_s else ""))
    if edu_l:
        sch_lv = insts.get("institution_schools")
        lv_s = f"，教育机构投入{_journal._institution_level_zh(sch_lv)}" if sch_lv else ""
        law_bits.append(f"教育制度：{loc.get(edu_l, _journal.law_zh(edu_l))}{lv_s}")
    if mig_l:
        law_bits.append(f"移民控制：{loc.get(mig_l, _journal.law_zh(mig_l))}")
    if law_bits:
        assim_lines.append("【现行制度背景】" + "；".join(law_bits) + "。")
    yoy_rel = _yoy_religion_shift_line(prev_fp, cur_fp)
    if yoy_rel:
        assim_lines.append(yoy_rel)
    # 挑出劳动力较大且具代表性的改信/同化 POP
    conv_pops = [(pid, o) for pid, o in pops.items()
                 if _pool_workforce_ok(o) and (o.get("conversion_religion") or o.get("assimilation_culture"))]
    conv_pops.sort(key=lambda x: (1 if x[1].get("workplace") is not None else 0,
                                  1 if (x[1].get("conversion_religion") and x[1].get("assimilation_culture")) else 0,
                                  x[1].get("workforce") or 0), reverse=True)
    if conv_pops:
        assim_lines.append("正在改信或同化的具体人群：")
        for pid, o in conv_pops[:3]:
            csid = o.get("location")
            if csid is not None:
                assim_sids.append(csid)
                flavor_sids.add(csid)
            ck = culture_id_to_key(o.get("culture"))
            if assim_cul_key is None and ck:
                assim_cul_key = ck
            rk = ctx.state_region_key(csid) if csid is not None else None
            is_hl = bool(rk and ck and ck in (hm.get(rk) or ()))
            if is_hl:
                assim_homeland = True
            hl_tag = "（世居本土族群）" if is_hl else "（外来移居族群）"
            dirs = []
            if o.get("conversion_religion"):
                dirs.append(f"正改信{_religion_zh(o['conversion_religion'])}")
            if o.get("assimilation_culture") is not None:
                ac_zh = culture_id_to_name(o["assimilation_culture"])
                if ac_zh:
                    dirs.append(f"正同化为{ac_zh}人")
            wp = o.get("workplace")
            wp_zh = _building_type_zh(bmap.get(wp)) if (wp is not None and bmap.get(wp)) else None
            wp_s = f"，供职于{wp_zh}" if wp_zh else ""
            base = _pool_pop_text(pid, o, ctx, loc, unit=unit, snap=snap).rstrip("。")
            assim_lines.append(f"- {base}{hl_tag}{wp_s}，{'、'.join(dirs)}。")
        # 附首个改信州的教派/族群政力背景
        if assim_sids:
            c_sobj = ctx.state_object(assim_sids[0]) or {}
            assim_lines.extend(_state_pol_str_contrast(c_sobj, loc)[:1])

    # ---------- 4. newhome: 新家园与乡愁对照卡 ----------
    nh_lines = []
    nh_has_nativist = False
    if focus_state_zh:
        nh_lines.append(f"【新家园落脚州】{focus_state_zh}"
                        + (f"（聚焦{focus_cul_zh}移民族群）" if focus_cul_zh else "") + "。")
    if focus_sid is not None:
        f_sobj = ctx.state_object(focus_sid) or {}
        nh_lines.extend(_state_culture_gap_lines(f_sobj, focus_cul_id, prim_ids))
        # 本州文化社区现状
        _, cc_by_st = ctx.cultural_communities([focus_sid])
        ccs = [c for c in (cc_by_st.get(focus_sid) or []) if c.get("culture_id") not in prim_ids]
        if ccs:
            cc_names = []
            for c in ccs[:6]:
                cn = culture_id_to_name(c.get("culture_id"))
                if cn and cn not in cc_names:
                    cc_names.append(cn)
            if cc_names:
                nh_lines.append(f"本州已形成的外来文化聚居社区包括：{'、'.join(cc_names[:5])}等。")
    if mig_l:
        nh_lines.append(f"现行移民控制法：{loc.get(mig_l, _journal.law_zh(mig_l))}。")
    # 排外/多元族群政治运动
    id_movs = [mv for mv in (snap.get("political_movements") or [])
               if any(k in str(mv.get("type") or "") for k in ("cultural", "religious"))]
    if id_movs:
        nh_has_nativist = True
        import movement_slogans as _ms
        m0 = id_movs[0]
        nh_lines.append(
            f"当地涉族群与身份的政治运动：{_movement_phrase(m0)}，"
            f"大众支持率{round(m0.get('popular_pct') or 0, 1)}%。")
        _sl = _format_movement_slogan_line(m0, snap, max_count=1, seed_tag=f"newhome|{focus_sid}")
        if _sl:
            nh_lines.append(_sl)
    # 若有第二位同州移民家庭切片, 补灶火饭食与居所出行
    if focus_sid is not None:
        nh_cands = [(pid, o) for pid, o in pops.items()
                    if o.get("location") == focus_sid and _pool_workforce_ok(o)
                    and o.get("culture") not in prim_ids
                    and (mig_pop is None or pid != mig_pop[0])]
        if nh_cands:
            nh_cands.sort(key=lambda x: -(x[1].get("workforce") or 0))
            npid, npo = nh_cands[0]
            nh_lines.append("【异乡门户生活切片】" + _pool_pop_text(npid, npo, ctx, loc, unit=unit, snap=snap))
            nh_lines.extend(_pool_consumption_basket_lines(
                snap, ctx, npo, unit, f"{year}|{cid}|newhome|{npid}", flavor=True))

    return {
        "focus_state_id": focus_sid,
        "focus_state_name": focus_state_zh,
        "focus_culture_id": focus_cul_id,
        "focus_culture_key": focus_cul_key,
        "focus_culture_zh": focus_cul_zh,
        "featured_route_key": featured_route_key,
        "is_mass_migration": is_mass_migration,
        "has_compare": has_compare,
        "migrants_lines": mig_lines,
        "transformed": {
            "track": trans_track,
            "state_id": trans_sid,
            "culture_key": trans_cul_key,
            "has_up": trans_has_up,
            "has_down": trans_has_down,
            "lines": trans_lines,
        } if trans_lines else None,
        "assimilation": {
            "state_ids": assim_sids,
            "culture_key": assim_cul_key,
            "homeland": assim_homeland,
            "has_law": bool(law_bits),
            "lines": assim_lines,
        } if assim_lines else None,
        "newhome": {
            "state_id": focus_sid,
            "culture_key": focus_cul_key,
            "has_nativist": nh_has_nativist,
            "lines": nh_lines,
        } if nh_lines else None,
        "flavor_sids": sorted(flavor_sids),
    }


def build_magazine_data(melted, snap, folder, year, ctx=None,
                        pool_override=None, pool_size=3):
    """汇总杂志数据 (全部来自真实存档, 采样由 year 播种保证同年稳定)。
    返回 dict: battles / migrations / promotions / pop_migrations / conversions /
    soldiers / families / elites / civilians / war_states / cabinet / ruler。
    ctx 可选: SaveContext, 传入时复用快照提取已建好的索引/POP/州对象 (阶段1),
    不再重复整文件扫描。"""
    if ctx is None:
        ctx = SaveContext(melted)
    ctx.set_social_hierarchy(snap.get("player_tag"))
    rnd = random.Random(year or 0)
    state_ids = [s.get("id") for s in (snap.get("states") or [])
                 if s.get("id") is not None]
    data = {}

    # 国家名/列强/外交博弈索引: 战役、战争目的共用一份
    index0, gp_ids0, dp_index0 = ctx.index()
    zh = build_country_id_names(melted, index0)

    # 战役 (仅玩家参战, ≤12 场; 玩家未参战的列强战役不进杂志)
    # 陆战与海战各自独立解析, 合并时两池各以 50% 概率被抽取
    data["battles"] = _mix_land_naval_battles(
        parse_battles(melted, player_id=snap.get("country_id"),
                      wars=snap.get("wars"), zh=zh, gp_ids=gp_ids0, ctx=ctx),
        parse_naval_battles(melted, player_id=snap.get("country_id"),
                            wars=snap.get("wars"), zh=zh, gp_ids=gp_ids0, ctx=ctx),
        snap.get("year"))
    # 报告年度: 存档在年初(1月)时报道上一历年, 否则报道本年度至今。
    # 战役州只取报告年度内的战役, 避免把前几年的战场/遗留荒废度误报为当前战乱。
    # 一律按真实存档日期 save_date 判定 (date 可能已被随机出版日期覆盖)。
    report_year = _journal._report_year_of(snap)

    def _battle_year(b):
        try:
            return int(str(b.get("start_date") or "").split(".")[0])
        except (ValueError, TypeError):
            return None

    recent_battles = [b for b in data["battles"] if _battle_year(b) == report_year]
    battle_state_ids = set()
    battle_place_names = set()
    for b in recent_battles:
        for o in b.get("occupation") or []:
            battle_state_ids.add(o.get("state"))
        if b.get("place"):
            battle_place_names.add(b.get("place"))
        # 战役发生地州域键 (STATE_REGION_NAME): 反查全库州 id,
        # 覆盖登陆战/远征发生在外国领土的情形 (如墨西哥登陆贝宁)。
        pk = b.get("place_key")
        if pk:
            for sid in _state_ids_by_region(melted).get(pk, ()):
                battle_state_ids.add(sid)
    # 战役发生地(州名)同样计入战场州, 供士兵/平民样本排序与 in_battle_state 标记
    state_name_to_id = {str(s.get("name")): s.get("id")
                        for s in (snap.get("states") or [])
                        if s.get("name") and s.get("id") is not None}
    for name in battle_place_names:
        sid = state_name_to_id.get(str(name))
        if sid is not None:
            battle_state_ids.add(sid)

    # 玩家相关战争: 去年/前年玩家参战 + 当前仍在进行的玩家战争。
    # player_at_war 供杂志第一篇文章切换「战地报道 / 和平年驻地训练」结构。
    player_wars = []
    seen_war_ids = set()
    for w in (snap.get("last_year_wars") or []) + \
             (snap.get("prev_year_wars") or []) + \
             (snap.get("wars") or []):
        if not w.get("player_involved"):
            continue
        wid = w.get("id")
        if wid is not None and wid in seen_war_ids:
            continue
        if wid is not None:
            seen_war_ids.add(wid)
        player_wars.append(w)
    data["player_wars"] = player_wars
    # 只有「进行中」的玩家战争才算战争年; 已结束的战争(含跨年合并回填的
    # 旧战事)不再触发战地报道结构, 避免模型对着陈年战事编造战斗细节。
    data["player_at_war"] = bool(data["battles"]) or any(
        not w.get("ended") for w in player_wars)

    # 战争目的 (主战+次生, 自然语言, 不含地区 ID)
    # 优先复用快照中已解析的一次性结果 (extract_full_snapshot 已解析),
    # 旧快照/直接传入的 snap 无该字段时才各自补解析
    if snap.get("war_goals") is not None:
        data["war_goals"] = snap["war_goals"]
    else:
        data["war_goals"] = parse_war_goals(
            melted, wars=snap.get("wars"), player_id=snap.get("country_id"),
            zh=zh, gp_ids=gp_ids0, dp_index=dp_index0, index=index0,
            tag_names=load_current_country_names(melted, index0))

    # 军团 / 营 / 舰船
    cid = snap.get("country_id") or snap.get("player_country_id")
    formations = ctx.formations()
    data["formations"] = [f for f in formations if f.get("country") == cid]
    data["units"] = parse_combat_units(melted, cid, formations=formations)
    naval_cids = set()
    for b in data["battles"]:
        if b.get("naval"):
            for side in ("attacker", "defender"):
                scid = (b.get(side) or {}).get("country_id")
                if scid is not None:
                    naval_cids.add(scid)
    data["ships"] = (parse_ships(melted, country_ids=naval_cids,
                                 formations=formations) if naval_cids else [])

    # 玩家州迁移记录 (migration_buckets 降级为细粒度参考, 按人数降序)
    mig = []
    for sid in state_ids:
        sobj = ctx.state_object(sid)
        if not sobj:
            continue
        mig.extend(_migration_records_zh(melted, sobj, ctx=ctx, origin_sid=sid))
    mig.sort(key=lambda x: -(x.get("num_people") or 0))
    data["migrations"] = mig

    # POP 单次扫描: 指纹导出 + 跨年比对 + 分类样本 + 1.15 接受度推断
    pops = ctx.player_pops(state_ids)
    try:
        _c_obj = _find_country_by_id(melted, cid) if cid is not None else None
        ctx.enrich_pops_acceptance(
            pops, _c_obj, snap.get("active_laws") or query_laws(melted, cid),
            state_ids=state_ids)
    except Exception:
        pass
    export_pop_fingerprint(pops, folder, year)

    # 新家园接受度: 按 (目标州, 文化id) 汇总同文化POP的接受状态,
    # 供移民板块以区间文字描述「在新家园的接受度」; 目标州无同文化样本时整句不写。
    acc_by_state_culture = {}
    for _pid, obj in pops.items():
        st = obj.get("location")
        cul = obj.get("culture")
        acc = (obj.get("acceptance_data") or {}).get("acceptance_status")
        if st is None or cul is None or not acc:
            continue
        acc_by_state_culture.setdefault((st, cul), []).append(acc)
    target_acc = {}
    for key, accs in acc_by_state_culture.items():
        target_acc[key] = Counter(accs).most_common(1)[0][0]
    for r in data["migrations"]:
        key = (r.get("target_state"), r.get("culture_id"))
        r["target_acceptance_status"] = target_acc.get(key)
    cur_fp = build_pop_fingerprint(pops)
    prev_fp = load_pop_fingerprint(folder, year - 1) if year else None
    promotions, pop_migrations = diff_pop_fingerprints(prev_fp, cur_fp)
    for p in promotions:
        p["state_name"] = ctx.state_zh(p.get("state"))
        p["old_state_name"] = ctx.state_zh(p.get("old_state"))
        p["culture_zh"] = (culture_id_to_name(p.get("culture"))
                           if p.get("culture") is not None else None)
        p["culture_key"] = (culture_id_to_key(p.get("culture"))
                            if p.get("culture") is not None else None)
        p["religion_zh"] = _religion_zh(p.get("religion"))
        p["type_zh"] = p.get("new_type")
        p["old_type_zh"] = p.get("old_type")
    for p in pop_migrations:
        p["state_name"] = ctx.state_zh(p.get("state"))
        p["old_state_name"] = ctx.state_zh(p.get("old_state"))
        p["culture_zh"] = (culture_id_to_name(p.get("culture"))
                           if p.get("culture") is not None else None)
        p["culture_key"] = (culture_id_to_key(p.get("culture"))
                            if p.get("culture") is not None else None)
        p["religion_zh"] = _religion_zh(p.get("religion"))
    data["promotions"] = promotions
    data["pop_migrations"] = pop_migrations

    soldiers, elites, civilians, convs = [], [], [], []
    civ_by_state = {}
    for pid, obj in pops.items():
        if not _pool_workforce_ok(obj):
            continue
        t = obj.get("type")
        if t in ("soldiers", "officers"):
            soldiers.append((pid, obj))
        if t in ("aristocrats", "capitalists", "bureaucrats"):
            elites.append((pid, obj))
        if t in ("laborers", "farmers", "peasants", "clerks", "machinists",
                 "shopkeepers", "slaves"):
            civilians.append((pid, obj))
            civ_by_state.setdefault(obj.get("location"), []).append((pid, obj))
        if obj.get("conversion_religion") or obj.get("assimilation_culture"):
            convs.append((pid, obj))
    # 战役州 POP 优先: 士兵/平民样本贴近真实战场与前线后方
    soldiers.sort(key=lambda x: x[1].get("location") in battle_state_ids, reverse=True)
    civilians.sort(key=lambda x: x[1].get("location") in battle_state_ids, reverse=True)

    # 驻军州: 军团/舰队当前驻地 (current_location); 无则回退士兵样本所在州。
    # 不采用单位 building_state——那是兵营/驻地建筑所在州, 可能是本土征兵点而非现驻地。
    garrison_state_ids = set()
    for f in data.get("formations") or []:
        loc = f.get("current_location") or {}
        if isinstance(loc, dict) and loc.get("type") == "state":
            ident = loc.get("identity")
            if ident is not None:
                garrison_state_ids.add(ident)
    if not garrison_state_ids:
        garrison_state_ids = {obj.get("location") for _pid, obj in soldiers
                              if obj.get("location") is not None}

    # 驻地军民关系基调: 逐驻军州直接读取游戏文件定义的本土文化
    # (common/history/states/*.txt 的 add_homeland), 取这些文化在该州的
    # POP 按劳动力加权的接受度众数; 州内无本土文化样本时回退该州全体平民
    # 加权众数; 跨州再取「最差」档——本土大州人口不会淹没殖民地驻地的
    # 敌意, 也不美化任何存在暴力敌视的驻军州 (士兵自身不参与)。
    # 供 magazine.py 的驻地板块提示词使用。
    def _tone_flat(obj):
        acc = obj.get("acceptance_data") or {}
        return {"acceptance_status": acc.get("acceptance_status"),
                "workforce": obj.get("workforce")}

    hm = build_homeland_map()
    state_statuses = []
    for sid in garrison_state_ids:
        rk = ctx.state_region_key(sid)
        home_cults = (hm.get(rk) or set()) if rk else set()
        pool = []
        if home_cults:
            pool = [_tone_flat(obj) for _pid, obj in pops.items()
                    if (obj.get("location") == sid
                        and _pool_workforce_ok(obj)
                        and culture_id_to_key(obj.get("culture")) in home_cults)]
        if not pool:
            pool = [_tone_flat(obj) for _pid, obj in civilians
                    if obj.get("location") == sid and _pool_workforce_ok(obj)]
        st = dominant_acceptance_status(pool, weight_key="workforce")
        if st:
            state_statuses.append(st)
    if state_statuses:
        # 档位顺序与罪案接受度一致: 完全接纳 < 公开歧视 < 二等公民 < 文化抹除 < 暴力敌视
        data["garrison_tone_status"] = max(
            state_statuses,
            key=lambda s: _CRIME_ACCEPTANCE_RANK.get(s, 0))
    else:
        data["garrison_tone_status"] = dominant_acceptance_status(
            [_tone_flat(obj) for _pid, obj in civilians
             if _pool_workforce_ok(obj)],
            weight_key="workforce")

    def _pick(lst, n):
        if not lst:
            return []
        return [lst[i] for i in sorted(rnd.sample(range(len(lst)), min(n, len(lst))))]

    def _info(pid, obj, extra=None):
        acc = obj.get("acceptance_data") or {}
        d = {
            "pop_id": pid,
            "state": obj.get("location"),
            "state_name": ctx.state_zh(obj.get("location")),
            "type": obj.get("type"),
            "culture": (culture_id_to_name(obj.get("culture"))
                        if obj.get("culture") is not None else None),
            "culture_key": (culture_id_to_key(obj.get("culture"))
                            if obj.get("culture") is not None else None),
            "religion": _religion_zh(obj.get("religion")),
            "workforce": obj.get("workforce"),
            "sol": obj.get("previous_quality_of_life"),
            "wealth": obj.get("wealth"),
            "in_battle_state": obj.get("location") in battle_state_ids,
            "acceptance_status": acc.get("acceptance_status"),
            "acceptance_value": acc.get("acceptance_value"),
        }
        if extra:
            d.update(extra)
        return d

    soldier_samples = _pick(soldiers, 6)
    data["soldiers"] = [_info(pid, obj) for pid, obj in soldier_samples]
    data["elites"] = [_info(pid, obj) for pid, obj in _pick(elites, 6)]
    # 当地平民样本优先驻军州, 保证「驻军所在州居民」名副其实
    civ_pool = [x for x in civilians if x[1].get("location") in garrison_state_ids]
    data["civilians"] = [_info(pid, obj) for pid, obj
                         in _pick(civ_pool or civilians, 6)]

    fam = []
    for pid, obj in soldier_samples:
        cand = civ_by_state.get(obj.get("location")) or []
        if cand:
            fam.append(_info(*_pick(cand, 1)[0], extra={
                "soldier_state": obj.get("location"),
                "soldier_state_name": ctx.state_zh(obj.get("location")),
            }))
    data["families"] = fam

    conv_out = []
    for pid, obj in _pick(convs, 8):
        extra = {}
        cr = obj.get("conversion_religion")
        if cr:
            extra["converting_to_religion"] = _religion_zh(cr)
        ac = obj.get("assimilation_culture")
        if ac is not None:
            extra["assimilating_to_culture"] = culture_id_to_name(ac)
        conv_out.append(_info(pid, obj, extra))
    data["conversions"] = conv_out

    # 迁移/升职样本: 保持记录本身完整, 仅截取前若干条供提示词
    data["migrations"] = _pick(data["migrations"], 6)
    data["promotions"] = _pick(promotions, 6)
    data["pop_migrations"] = _pick(pop_migrations, 6)

    # 战乱州民生: 仅报告年度内有战役的州 (战役发生地或占领州)。
    # 荒废度为历史战争遗留, 不作为入选条件, 避免停战多年后仍被误报。
    # 战役发生在玩家领土之外的 (如登陆战发生在贝宁), 该外国战场州一并列出,
    # 供「战火余烬」板块报道战区民生 (熔化数据中各州对象均含荒废度/污染)。
    war_states = []
    player_sids = set()
    for s in (snap.get("states") or []):
        if s.get("id") is not None:
            player_sids.add(s["id"])
        if s.get("id") in battle_state_ids or s.get("name") in battle_place_names:
            war_states.append(s)
    if battle_state_ids:
        have = {s.get("id") for s in war_states}
        for sid in sorted(battle_state_ids):
            if sid is None or sid in have or sid in player_sids:
                continue
            sobj = ctx.state_object(sid)
            if not sobj:
                continue
            entry = {"id": sid, "name": ctx.state_zh(sid) or f"州{sid}"}
            dev = sobj.get("devastation")
            if isinstance(dev, (int, float)):
                entry["devastation"] = round(float(dev), 3)
            pol = ctx.pollution_map().get(sobj.get("region"))
            if pol is None:
                pol = sobj.get("pollution")
            if isinstance(pol, (int, float)):
                entry["pollution"] = round(float(pol), 3)
            war_states.append(entry)
    data["war_states"] = war_states

    # 大臣 (执政利益集团) 与统治者
    igs = snap.get("interest_groups") or []
    data["cabinet"] = [g for g in igs if g.get("in_government")]
    ri = snap.get("ruler_info") or {}
    data["ruler"] = {
        "name": ri.get("display_name") or ri.get("name"),
        "full_name": ri.get("name"),
        "regnal": ri.get("regnal"),
        "title": ri.get("title"),
        "ideology": ri.get("ideology"),
        "status": ri.get("status"),
        "culture": ri.get("culture"),
        "religion": ri.get("religion"),
        "home_region": ri.get("home_region"),
        "company": ri.get("company"),
        "activity": snap.get("ruler_activity"),
    }

    # 文章池: 抽取本期 3 篇, 只对选中的文章懒构建事实
    try:
        country_obj = _find_country_by_id(melted, cid)
    except Exception:
        country_obj = None
    # 《迁徙与蜕变》高风味素材包 (大规模移民/推拉对比/跨年州级转型/改信生态/新家园对照)
    try:
        data["migration_pkg"] = _build_migration_pkg(
            melted, snap, ctx, rnd, country_obj, cid, data,
            pops, state_ids, prev_fp, cur_fp, folder, year)
    except Exception as _e:
        print(f"[magazine] migration_pkg 构建失败: {_e}")
        data["migration_pkg"] = None
    # 州情风味层: 为抽样州构建州情档案 (兜底文章/各文章池共用口径)
    try:
        price_map2 = _market_price_map(melted, country_obj)
    except Exception:
        price_map2 = None
    flavor_sids = set()
    for _grp in (data.get("soldiers") or [], data.get("elites") or [],
                 data.get("civilians") or [], data.get("families") or [],
                 data.get("conversions") or []):
        for r in _grp:
            if isinstance(r, dict) and r.get("state") is not None:
                flavor_sids.add(r["state"])
    for _grp in (data.get("promotions") or [], data.get("pop_migrations") or []):
        for r in _grp:
            if isinstance(r, dict) and r.get("state") is not None:
                flavor_sids.add(r["state"])
    for r in data.get("migrations") or []:
        if isinstance(r, dict) and r.get("target_state") is not None:
            flavor_sids.add(r["target_state"])
    for _fsid in ((data.get("migration_pkg") or {}).get("flavor_sids") or []):
        if _fsid is not None:
            flavor_sids.add(_fsid)
    for st2 in data.get("war_states") or []:
        # 只对玩家州建州情档案: 外国战场州无玩家 POP/建筑上下文, 风味层跳过
        if st2.get("id") is not None and st2["id"] in player_sids:
            flavor_sids.add(st2["id"])
    data["state_flavors"] = {}
    for sid in flavor_sids:
        try:
            data["state_flavors"][sid] = build_state_flavor(
                melted, ctx, snap, sid, pops=pops, country=country_obj,
                price_map=price_map2)
        except Exception:
            continue
    pool = _select_magazine_pool(melted, snap, ctx, country_obj,
                                 pool_override=pool_override, size=pool_size)
    # 社会与法专版: 三个专版 key 全部构建成功才成立; 任一失败整期回退普通组合
    if pool.get("special"):
        special_ok = True
        for key in list(pool["picked"]):
            fn = _POOL_BUILDERS.get(key)
            if not fn:
                continue
            try:
                facts = fn(melted, snap, ctx,
                           random.Random(f"{year or 0}|{key}"),
                           country_obj, cid, data)
            except Exception as e:
                print(f"[magazine-pool] {key} 数据构建失败: {e}")
                facts = None
            if facts:
                data[key] = facts
            else:
                special_ok = False
                break
        if not special_ok:
            for k in ("crime_big", "crime_small_a", "crime_small_b"):
                data.pop(k, None)
            data.pop("_crime_used_pids", None)
            data.pop("_crime_small_index", None)
            pool["picked"] = list(pool.get("normal_picked") or [])
            pool["fallback"] = []
            pool["special"] = None
    for key in list(pool["picked"]):
        fn = _POOL_BUILDERS.get(key)
        if not fn:
            continue
        if key in data:
            continue
        try:
            facts = fn(melted, snap, ctx, random.Random(f"{year or 0}|{key}"),
                       country_obj, cid, data)
        except Exception as e:
            print(f"[magazine-pool] {key} 数据构建失败: {e}")
            facts = None
        if facts:
            data[key] = facts
        else:
            # 构建期才发现不可用: 从本期剔除, 用兜底文章补位
            pool["picked"].remove(key)
            for k in MAGAZINE_POOL_FALLBACK:
                if len(pool["picked"]) + len(pool["fallback"]) >= pool["size"]:
                    break
                if k not in pool["picked"] and k not in pool["fallback"]:
                    pool["fallback"].append(k)
    data.pop("_crime_used_pids", None)
    data.pop("_crime_small_index", None)
    data["movie"] = _movie_data(melted, snap, ctx, data, year or 0,
                                folder=folder)
    data["pool"] = pool
    return data


def _merge_prev_year_wars(snap, journal_dir, folder):
    """存档层落盘: 生成本年快照时, 把上一年存档中仍在进行的战争并入
    last_year_wars / prev_year_wars, 补回 V3 war_manager 只保留进行中战争
    而丢失的「去年战争」。仅并入报告字段, 不改 wars, 避免影响基于进行中
    战争的列强交战状态等判定。
    上一年存档中仍在进行的战争若已不在本年 war_manager, 说明在本年初已结束,
    并入时标记 ended=True (和约日期未知), 避免战事专电误报「仍在进行」。"""
    year = snap.get("year")
    if not year:
        return
    prev_dirs = []
    if folder:
        prev_dirs.append(os.path.join(journal_dir, folder, "data"))
    def _norm_country_names(tbl):
        """JSON 往返后 cid 键会变成字符串, 归一化为 int 以便按参与者 cid 查找。"""
        out = {}
        for _k, _v in (tbl or {}).items():
            try:
                out[int(_k)] = _v
            except (TypeError, ValueError):
                out[_k] = _v
        return out

    prev_wars = []
    prev_cn, prev_tn = {}, {}
    prev_raw_path = None
    for rd in prev_dirs:
        p = os.path.join(rd, f"raw_{year - 1}.json")
        if not os.path.exists(p):
            continue
        try:
            with open(p, "r", encoding="utf-8") as fp:
                prev = json.load(fp)
        except Exception:
            continue
        prev_wars = prev.get("wars") or []
        prev_cn = _norm_country_names(prev.get("country_names"))
        prev_tn = prev.get("tag_names") or {}
        prev_raw_path = p
        if prev_wars:
            break
    if not prev_wars:
        return
    if not prev_cn and not prev_tn:
        print(f"[警告] {prev_raw_path} 未携带国家名解析表(name_table_version), "
              f"跨年战争将沿用烘焙名; 建议用 tools/regen_data.py 重新生成上一年数据")
    cur_cn = _norm_country_names(snap.get("country_names"))
    cur_tn = snap.get("tag_names") or {}

    def _resolve_name(p):
        """跨年合并时按 cid/tag 重新解析参与者中文名: 优先当年名字表,
        再上一年名字表, 避免 raw 中烘焙的旧名(如动态国家 D00)泄漏。"""
        if not isinstance(p, dict):
            return p.get("name") if isinstance(p, dict) else None
        cid = p.get("id")
        tag = p.get("definition")
        nm = None
        if isinstance(cid, int):
            nm = cur_cn.get(cid)
            if not nm:
                nm = prev_cn.get(cid)
        if not nm and tag:
            nm = cur_tn.get(tag)
            if not nm:
                nm = prev_tn.get(tag)
        if nm:
            return nm
        old = p.get("name")
        if old and old != tag:
            return old
        if tag and re.fullmatch(r"D\d{2}", str(tag)):
            return "未名革命政权"
        return old

    # 本年仍在进行的战争 (war_manager 只保留进行中战争)
    ongoing_ids = {w.get("id") for w in (snap.get("wars") or [])
                   if w.get("id") is not None and not w.get("ended")}
    def _as_merged(w):
        w2 = dict(w)
        wid = w2.get("id")
        if (wid is not None and wid not in ongoing_ids
                and not w2.get("ended")):
            w2["ended"] = True
            w2["peace_date"] = None
        return w2
    lyw = list(snap.get("last_year_wars") or [])
    lyw_seen = {w.get("id") for w in lyw if w.get("id") is not None}
    for w in prev_wars:
        wid = w.get("id")
        if wid is not None and wid in lyw_seen:
            continue
        ps = [p for p in (w.get("participants") or []) if p.get("primary")]
        if not ps:
            continue
        w2 = _as_merged(w)
        w2["participants"] = [
            dict(p, name=_resolve_name(p)) if isinstance(p, dict) else p
            for p in ps
        ]
        lyw.append(w2)
        if wid is not None:
            lyw_seen.add(wid)
    snap["last_year_wars"] = lyw
    pyw = list(snap.get("prev_year_wars") or [])
    pyw_seen = {w.get("id") for w in pyw if w.get("id") is not None}
    for w in prev_wars:
        wid = w.get("id")
        if not w.get("player_involved"):
            continue
        if wid is not None and wid in pyw_seen:
            continue
        w2 = _as_merged(w)
        ps2 = w2.get("participants") or []
        if ps2:
            w2["participants"] = [
                dict(p, name=_resolve_name(p)) if isinstance(p, dict) else p
                for p in ps2
            ]
        pyw.append(w2)
        if wid is not None:
            pyw_seen.add(wid)
    snap["prev_year_wars"] = pyw

# ---------------------------------------------------------------------------
# 法律查询 (laws.database)
# ---------------------------------------------------------------------------

def query_laws(data, country_id):
    """从 laws.database 找该国的法律。每项 {law, country, ...}
    走 _laws_index 的共享视图 (整段只解析一次), 不再逐对象扫描。"""
    if not country_id:
        return []
    idx = _laws_index(data)
    return list(dict.fromkeys(idx.active.get(country_id) or []))


def _enactment_phase_suffix(laws):
    """按游戏 common/customizable_localization/03_misc.txt 的触发链, 由现行
    治理法律决定立法阶段名的后缀 (tec/courep/autocracy/demrep/conmon/mon/generic)。
    has_law_or_variant 以基础 law key 近似判断 (相关法律变体极少)。"""
    laws = set(laws or [])
    if "law_technocracy" in laws:
        return "tec"
    if "law_council_republic" in laws:
        return "courep"
    if "law_autocracy" in laws:
        return "autocracy"
    if ({"law_parliamentary_republic", "law_presidential_republic"} & laws
            and {"law_landed_voting", "law_census_voting", "law_wealth_voting",
                 "law_universal_suffrage"} & laws):
        return "demrep"
    if ({"law_monarchy", "law_social_monarchy"} & laws
            and {"law_census_voting", "law_wealth_voting",
                 "law_universal_suffrage"} & laws):
        return "conmon"
    if ({"law_monarchy", "law_social_monarchy"} & laws
            and {"law_landed_voting", "law_oligarchy",
                 "law_single_party_state"} & laws):
        return "mon"
    return "generic"


def _enactment_phase_names_zh(suffix):
    """阶段名后缀 → 三个立法阶段的中文名列表; 缺失时回退 generic。"""
    loc = _load_loc_all()
    names = []
    for i in range(3):
        nm = (loc.get(f"enactment_phase_{i}_{suffix}")
              or loc.get(f"enactment_phase_{i}_generic"))
        names.append(nm or f"阶段{i}")
    return names


def query_laws_in_progress(data, country_id):
    """从 laws.database 提取该国**正在制定**的法律。

    进行中: 带 enactment_start_date 且未生效 (无 active) 的条目。
    返回 [{law, phase, progress, start_date, last_checkpoint_result,
    last_checkpoint_date}], 按 phase/progress 语义: phase 0~2 对应政体专属的
    三个立法阶段 (存档在 phase=0 时不写该字段, 缺省按 0 处理),
    progress 为当前阶段立法周期 (检查点间隔) 内的 0~1 进度。"""
    out = []
    if not country_id:
        return out
    idx = _laws_index(data)
    return [dict(item) for item in (idx.in_progress.get(country_id) or [])]


def _law_instance_map(data):
    """laws.database → {实例id: (law_key, country_id)} (含未生效候选实例)。"""
    if data is None:
        return {}
    return dict(_laws_index(data).instances)


def _ig_instances_of(data, country_id):
    """interest_groups.database → 该国 {实例id: (name, definition)}。"""
    out = {}
    if data is None or not country_id:
        return out
    idx = data.find(b'"interest_groups"')
    if idx < 0:
        return out
    end = _object_end(data, data.find(b'{', idx))
    db = data.find(b'"database"', idx)
    if db < 0:
        return out
    _IDOBJ = re.compile(rb'"(\d+)":\{')
    j = data.find(b'{', db)
    while True:
        m = _IDOBJ.search(data, j, end - 1)
        if not m:
            break
        ob2 = m.start() + len(m.group(0)) - 1
        raw, e2 = extract_json_object(data, ob2)
        if not raw:
            break
        try:
            obj = json.loads(raw)
        except Exception:
            j = e2
            continue
        if (isinstance(obj, dict) and obj.get("country") == country_id
                and (obj.get("name") or obj.get("definition"))):
            out[int(m.group(1))] = (obj.get("name") or obj.get("definition"),
                                    obj.get("definition"))
        j = e2
    return out


def query_amendments(data, country_id):
    """从 amendment_manager.database 提取该国修正案条目 (含赞助方解析)。

    条目形如 {type: amendment_*, law: <laws.database 实例id>, sponsor: <IG id>}。
    归属: amendment.law → laws 实例的 country/law; sponsor → 该国利益集团。
    返回 [{type, law_key, sponsor_name, sponsor_definition, cooldown,
    cooldown_end_date}]。"""
    out = []
    if data is None or not country_id:
        return out
    law_map = _law_instance_map(data)
    ig_map = _ig_instances_of(data, country_id)
    idx = data.find(b'"amendment_manager"')
    if idx < 0:
        return out
    end = _object_end(data, data.find(b'{', idx))
    db = data.find(b'"database"', idx)
    if db < 0:
        return out
    _IDOBJ = re.compile(rb'"(\d+)":\{')
    j = data.find(b'{', db)
    while True:
        m = _IDOBJ.search(data, j, end - 1)
        if not m:
            break
        ob2 = m.start() + len(m.group(0)) - 1
        raw, e2 = extract_json_object(data, ob2)
        if not raw:
            break
        try:
            obj = json.loads(raw)
        except Exception:
            j = e2
            continue
        if isinstance(obj, dict) and obj.get("type"):
            lid = obj.get("law")
            if isinstance(lid, int) and lid in law_map:
                law_key, cid = law_map[lid]
                if cid == country_id and law_key:
                    item = {"type": str(obj["type"]), "law_key": law_key}
                    # 冷却字段: cooldown(月) + cooldown_end_date → 添加日期,
                    # 供区分"开局即有的既有附则"与"本报告年新增" (见 _amendments_snapshot_items)
                    cd = obj.get("cooldown")
                    if isinstance(cd, (int, float)):
                        item["cooldown"] = cd
                    if obj.get("cooldown_end_date"):
                        item["cooldown_end_date"] = str(obj["cooldown_end_date"])
                    sp = obj.get("sponsor")
                    if isinstance(sp, int) and sp in ig_map:
                        ig_name, ig_def = ig_map[sp]
                        item["sponsor_name"] = ig_name
                        item["sponsor_definition"] = ig_def
                    out.append(item)
        j = e2
    return out


def _law_baseline_tuple(data, country_id):
    """该国现行法律中最早的 activation_date 元组 (开局默认法的基线日期)。

    走 _laws_index 预先算好的 per-country 基线; 用于把"开局即有的附则"
    (添加日期 = 开局日) 排除在"本报告年新增"之外。无数据返回 None。"""
    if data is None or not country_id:
        return None
    return _laws_index(data).baseline.get(country_id)


def _amendment_added_date(am):
    """修正案添加日期 'Y.M.D' (由 cooldown_end_date 回退 cooldown 个月推算)。

    游戏 amendment_manager 条目含 cooldown(月) 与 cooldown_end_date; 冷却结束日
    回退 cooldown 个月即该附则附入法条的日期。开局即有的附则回退后落在开局日
    (1836.1.1)。字段缺失/无法解析 (如政治让步的哨兵值) 返回 None。"""
    m = re.match(r"^(\d{4})\.(\d{1,2})\.(\d{1,2})",
                 str(am.get("cooldown_end_date") or ""))
    if not m:
        return None
    y, mo, d = (int(x) for x in m.groups())
    cd = am.get("cooldown")
    cd = int(cd) if isinstance(cd, (int, float)) else 0
    t = (y * 12 + (mo - 1)) - cd
    return f"{t // 12}.{t % 12 + 1}.{max(1, min(28, d))}"


def _amendments_snapshot_items(data, country_id, report_year=None, save_date=None):
    """query_amendments → 快照 active_amendments 条目 (中文名/被修正法律中文/
    官方描述或政治让步效果句已烘焙, 供报纸与杂志渲染直接使用)。

    每条附 added_date (推算的添加日期, 见 _amendment_added_date) 与 is_new
    (添加日期落在报告年内 → 本报告年新增)。报告年判定与 build_magazine_data
    同口径: save_date 在 1 月时报告上一历年, 否则报告本年度至今; 缺参时
    is_new 一律 False (旧调用方按"既有附则"处理)。"""
    from journal import (POLITICAL_CONCESSION_KEYS,
                         POLITICAL_CONCESSION_TEXT, ig_zh, law_zh)
    loc = _load_loc_all()
    save_tuple = _v3_date_tuple(save_date) if save_date else None
    baseline = _law_baseline_tuple(data, country_id)
    items = []
    for am in query_amendments(data, country_id):
        typ = am.get("type") or ""
        lzh = law_zh(am.get("law_key"))
        sp_name = am.get("sponsor_name")
        sp_def = am.get("sponsor_definition")
        ig = None
        if sp_name or sp_def:
            ig = ig_zh(sp_name, sp_def)
        added = _amendment_added_date(am)
        is_new = False
        if added and report_year is not None:
            at = _v3_date_tuple(added)
            # 开局即有的附则 (添加日期 = 现行法基线日) 一律算既有
            is_new = bool(at and at[0] == report_year
                          and (save_tuple is None or at < save_tuple)
                          and (baseline is None or at > baseline))
        if typ in POLITICAL_CONCESSION_KEYS:
            tpl = POLITICAL_CONCESSION_TEXT.get(typ) or ""
            desc = tpl.format(ig=ig or "赞助该法的利益集团")
            items.append({
                "type": typ, "kind": "concession",
                "name": _resolve_loc_prose(loc.get(typ, "政治让步"), loc),
                "law_key": am.get("law_key"),
                "law_zh": lzh, "desc": desc,
                "added_date": added, "is_new": is_new,
            })
            continue
        name = _resolve_loc_prose(loc.get(typ) or "", loc) or typ.replace("amendment_", "")
        desc = _resolve_loc_prose(loc.get(typ + "_desc") or "", loc)
        items.append({"type": typ, "name": name, "law_key": am.get("law_key"),
                      "law_zh": lzh, "desc": desc,
                      "added_date": added, "is_new": is_new})
    return items


def _v3_date_tuple(s):
    """'Y.M.D' → (y, m, d) 元组, 用于日期比较; 无法解析返回 None。"""
    try:
        return tuple(int(x) for x in str(s).split(".")[:3])
    except Exception:
        return None

def query_laws_changed(data, country_id, report_date=None):
    """从 laws.database 提取**本年度内发生变化**的法律。

    存档中每个法律对象带有 activation_date (施行日期); 现行法律 active=true。
    本年度窗口取 [报告年份-1 的 1 月 1 日, 报告日期):
      - enacted (新施行) : active 且 activation_date 落在窗口内、且晚于该国
                           现行法律的基线日期(开局默认法, 如 1836.1.1);
      - repealed (废除)  : 上述新施行法律 replace 掉的旧法。
    返回 (enacted, repealed) 两个 law key 列表。"""
    enacted, repealed = [], []
    if not country_id:
        return enacted, repealed
    idx = _laws_index(data)
    rows = idx.rows.get(country_id)
    if not rows:
        return enacted, repealed
    baseline = idx.baseline.get(country_id)
    if baseline is None:
        return enacted, repealed
    rdate = _v3_date_tuple(report_date) or (9999, 12, 30)
    window_start = (rdate[0] - 1, 1, 1)
    active_laws = set(idx.active.get(country_id) or [])
    for _ad, ad, law, rep in sorted(rows, key=lambda r: r[0]):
        if ad <= baseline or not (window_start <= ad < rdate):
            continue
        if law not in enacted:
            enacted.append(law)
        if rep and rep not in active_laws and rep not in repealed:
            repealed.append(rep)
    return enacted, repealed


def query_laws_withdrawn(data, country_id, report_date=None, *,
                         prev_snap=None, active_laws=None,
                         laws_in_progress=None, laws_enacted=None):
    """检测本报告年度内曾发起改革但被政府撤回/流产的法律。

    双源互补：
      1. 存档原生 `enactment_last_checkpoint_or_stop_date`（非 active 且非立法中，
         止期落在 [报告年-1 的 1 月 1 日, 报告日期) 窗口内，可捕获同年发起同年撤回）；
      2. 跨年 `prev_snap.laws_in_progress` 差分（上年在审、今年既未在审也未生效的法案）。
    返回 `[{"law": ..., "replace_law": ..., "stop_date": ...}, ...]`。
    """
    out = []
    seen = set()
    active_set = set(active_laws or ())
    if not active_set and data is not None and country_id:
        active_set = set(_laws_index(data).active.get(country_id) or ())
    ip_set = {x.get("law") for x in (laws_in_progress or ())
              if isinstance(x, dict) and x.get("law")}
    enacted_set = set(laws_enacted or ())
    try:
        law_groups = _load_law_groups()
    except Exception:
        law_groups = {}
    if not law_groups:
        try:
            import movement_slogans as _ms_mod
            law_groups = _ms_mod._load_stances().get("law_to_group") or {}
        except Exception:
            law_groups = {}
    active_by_group = {}
    for l in active_set:
        g = law_groups.get(l)
        if g:
            active_by_group.setdefault(g, []).append(l)

    def _infer_replace(law_key, given_rep=None):
        if given_rep:
            return given_rep
        g = law_groups.get(law_key)
        cands = active_by_group.get(g) or []
        return cands[0] if len(cands) == 1 else None

    # 1) 存档原生停止日期窗口检测
    if data is not None and country_id:
        idx = _laws_index(data)
        stopped_rows = idx.stopped.get(country_id) or []
        if stopped_rows:
            rdate = _v3_date_tuple(report_date) or (9999, 12, 30)
            window_start = (rdate[0] - 1, 1, 1)
            for sd_str, sd_t, law, rep in sorted(stopped_rows, key=lambda r: r[0]):
                if not (window_start <= sd_t < rdate):
                    continue
                if law in active_set or law in ip_set or law in enacted_set or law in seen:
                    continue
                seen.add(law)
                out.append({
                    "law": law,
                    "replace_law": _infer_replace(law, rep),
                    "stop_date": sd_str,
                })

    # 2) 跨年 prev_snap.laws_in_progress 差分兜底
    for lp in ((prev_snap or {}).get("laws_in_progress") or []):
        if not isinstance(lp, dict):
            continue
        law = lp.get("law")
        if not law or law in active_set or law in ip_set or law in enacted_set or law in seen:
            continue
        seen.add(law)
        out.append({
            "law": law,
            "replace_law": _infer_replace(law, lp.get("replace_law")),
            "start_date": lp.get("start_date"),
            "stop_date": None,
        })
    return out

# ---------------------------------------------------------------------------
# 对接报纸生成 (复用 journal.py)
# ---------------------------------------------------------------------------

_RULER_ACTIVITY_POOL = [
    # (权重, 活动类型)
    (25, "inspect_building"),
    (25, "cabinet_meeting"),
    (20, "visit_pop"),
    (15, "receive_envoys"),
    (10, "review_troops"),
    (5, "religious_ceremony"),
]

# 视察这些建筑时不追加所有权说明: 自持份额天然归本楼从业者, 说明只是同义反复
_RULER_NO_OWNERSHIP_TYPES = frozenset((
    "building_manor_house", "building_financial_district",
))


def _pick_state(snap, rnd=None, prefer_capital=True):
    """从玩家州里挑一个: 优先首都所在州, 其次任一非空州。"""
    states = snap.get("states") or []
    if not states:
        return None
    rnd = rnd or random
    if prefer_capital:
        cap = snap.get("capital") or ""
        for s in states:
            if cap and s.get("name") and cap in (s.get("name") or ""):
                return s
    nonempty = [s for s in states if not s.get("empty")]
    return rnd.choice(nonempty or states)


def _pick_building(melted, state_id, rnd=None, buildings_index=None, building_type_map=None,
                   building_objs=None):
    """随机挑一个该州建筑, 返回 (本地化中文名, 建筑id, 建筑类型); 挑不到返回 (None, None, None)。"""
    if state_id is None:
        return None, None, None
    rnd = rnd or random
    if buildings_index is None:
        bids = list(_buildings_in_state(melted, state_id))
    else:
        bids = buildings_index.get(state_id) or []
    loc = _load_loc_all()
    pairs = []
    for b in bids:
        if building_objs is not None:
            obj = building_objs.get(b)
            t = (obj or {}).get("building") if isinstance(obj, dict) else None
        else:
            if building_type_map is None:
                building_type_map = _building_type_map(melted, [state_id])
            t = building_type_map.get(b)
        if t and (loc.get(t) or "") not in ("", t) \
                and not _is_company_building_type(t) \
                and not t.startswith("building_port"):
            pairs.append((b, t))
    if not pairs:
        return None, None, None
    bid, t = rnd.choice(pairs)
    return loc.get(t), bid, t


def _religion_zh(key):
    """宗教 key → 中文名 (复用 journal.py 的映射表)。"""
    if not key:
        return ""
    try:
        from journal import RELIGION_NAMES
        return RELIGION_NAMES.get(key, key)
    except Exception:
        return key


def _pick_envoy_country(snap, rnd):
    """选「接见外国使节」的对象国:
    优先有外交关系(非附庸、非宿敌、非玩家)的国家, 在候选中随机取一个;
    没有则回退为随机非玩家列强; 再不行从条约里取非玩家对方国。
    """
    player = snap.get("player") or ""
    subs = {s.get("name") for s in (snap.get("subjects") or []) if s.get("name")}

    def partner_of(first, second):
        if not first or not second:
            return None
        if first == player:
            return second
        if second == player:
            return first
        return None

    rels = []
    for t in snap.get("treaties") or []:
        p = partner_of(t.get("first_name"), t.get("second_name"))
        if p and p != player and p not in subs and p not in rels:
            rels.append(p)
    for p in snap.get("pacts") or []:
        if p.get("action") in SUBJECT_ACTIONS or p.get("action") == "rivalry":
            continue
        pn = partner_of(p.get("first_name"), p.get("second_name"))
        if pn and pn != player and pn not in subs and pn not in rels:
            rels.append(pn)
    if rels:
        return rnd.choice(rels)
    others = [p.get("name") for p in (snap.get("powers") or [])
              if not p.get("is_player") and p.get("name")]
    others = [o for o in dict.fromkeys(others) if o != player]
    if others:
        return rnd.choice(others)
    for t in snap.get("treaties") or []:
        if t.get("first_name") and t.get("first_name") != player:
            return t["first_name"]
        if t.get("second_name") and t.get("second_name") != player:
            return t["second_name"]
    return ""


def _pick_visit_pop(snap, capital_id, pops_index=None):
    """为「统治者走访居民家中」挑选首都州内的实际 POP。

    优先 top_culture + 国教、职业为 farmers/peasants，且同一工作建筑还有合格
    对照 POP 的人群；没有时退回同文化同宗教、就业且非奴隶的人群。"""
    states = snap.get("states") or []
    cap_state = next((s for s in states if s.get("id") == capital_id), None)
    if not cap_state:
        return None
    top_culture = cap_state.get("top_culture")
    state_religion = snap.get("religion")
    pops = pops_index.get(capital_id) if pops_index else []
    if not pops:
        return None

    def _culture_name(obj):
        cid = obj.get("culture")
        return culture_id_to_name(cid) if cid is not None else None

    def _size(obj):
        return (obj.get("workforce") or 0) + (obj.get("dependents") or 0)

    def _has_peer_in_building(obj):
        bid = obj.get("workplace")
        if bid is None:
            return False
        for other in pops:
            if other is obj or other.get("workplace") != bid:
                continue
            if (not _pool_workforce_ok(other)
                    or not isinstance(other.get("previous_quality_of_life"), (int, float))):
                continue
            return True
        return False

    def _is_poorest_in_building(obj):
        bid = obj.get("workplace")
        if bid is None:
            return False
        sols = [
            o.get("previous_quality_of_life")
            for o in pops
            if o.get("workplace") == bid
            and _pool_workforce_ok(o)
            and isinstance(o.get("previous_quality_of_life"), (int, float))
        ]
        if not sols:
            return False
        return obj.get("previous_quality_of_life") == min(sols)

    valid = [
        o for o in pops
        if o.get("workplace") is not None
        and o.get("type") != "slaves"
        and _pool_workforce_ok(o)
        and _culture_name(o) == top_culture
        and o.get("religion") == state_religion
    ]
    if not valid:
        return None
    type_rank = {"farmers": 0, "peasants": 1}
    with_peer = [o for o in valid if _has_peer_in_building(o)]
    building_min = [o for o in with_peer if _is_poorest_in_building(o)]
    candidates = building_min or with_peer or valid
    candidates.sort(key=lambda o: (
        o.get("previous_quality_of_life")
        if isinstance(o.get("previous_quality_of_life"), (int, float)) else 1e18,
        type_rank.get(o.get("type"), 2),
        -_size(o),
    ))
    return candidates[0]


def _assemble_ruler_activity(melted, snap, country_id, buildings_index=None,
                             building_type_map=None, visit_pop_obj=None,
                             building_objs=None, workforce_map=None):
    """按概率拼装一条「统治者活动」事实 (程序侧完成, 直接作为数据传给模型)。

    活动池: 视察某地建筑 / 召集内阁会议 / 走访某州某文化某宗教的 POP 家庭 /
    接见外国使节 / 检阅驻军 / 出席宗教典礼。以年份为随机种子, 同年重生成结果稳定。
    任一素材缺失时自动换下一候选, 全部不可用返回 (None, None, None)。
    返回 (事实文本, 活动类型, 走访州id); 走访类返回的州id供家庭采访联动取材。
    """
    ri = snap.get("ruler_info") or {}
    name = ri.get("display_name") or ri.get("name")
    title = ri.get("title") or ""
    if not name:
        return None, None, None
    ruler = (title + name) if title else name
    rnd = random.Random(snap.get("year") or 0)
    states = snap.get("states") or []
    capital = snap.get("capital") or ""
    igs = snap.get("interest_groups") or []
    # 行政区划后缀 (省/州, 随政体): 引用州名时拼在州名后, 如「走访了西海地省…」
    div = _pool_division_label(snap)

    def _place(state_name, is_state, division=None):
        """州名 + 行政区划后缀 (如 西海地省/贝宁殖民地); 首都等非州名原样返回。"""
        d = division or div
        return f"{state_name}{d}" if (is_state and d) else state_name

    pool = list(_RULER_ACTIVITY_POOL)
    tried = set()
    while pool:
        kind = rnd.choices(pool, weights=[w for w, _t in pool])[0][1]
        pool = [p for p in pool if p[1] != kind]
        if kind in tried:
            continue
        tried.add(kind)
        if kind == "inspect_building":
            st = _pick_state(snap, rnd=rnd) or {}
            bld, bid, btype = _pick_building(
                melted, st.get("id"), rnd=rnd,
                buildings_index=buildings_index,
                building_type_map=building_type_map,
                building_objs=building_objs)
            if bld:
                where = _place(st.get("name"), bool(st.get("name")),
                               st.get("division")) \
                    if st.get("name") else (capital or "某地")
                # 金融区/庄园的自持份额天然属于本楼从业者, 追加所有权说明只是同义反复
                if bid is not None and btype not in _RULER_NO_OWNERSHIP_TYPES:
                    bobj = (building_objs or {}).get(bid)
                    holders, _t = _ownership_holders(
                        melted, bid, country_id, building_obj=bobj,
                        objs=building_objs, workforce=workforce_map)
                    local_label = _local_division_label(where)
                    names = _formatted_holder_names(
                        holders, local_state_id=st.get("id"),
                        local_state_zh=st.get("name"),
                        local_label=local_label)
                    if len(names) == 1:
                        return (f"{ruler}视察了位于{where}，由{names[0]}完全持有的{bld}",
                                kind, None)
                    if len(names) >= 2:
                        joined = ("、".join(names[:3])
                                  + ("等" if len(names) > 3 else ""))
                        return (f"{ruler}视察了位于{where}的{bld}"
                                f"（该建筑物由{joined}共同持有）", kind, None)
                return f"{ruler}视察了位于{where}的{bld}", kind, None
        elif kind == "cabinet_meeting":
            leaders = [g.get("leader_name") for g in igs
                       if g.get("in_government") and g.get("leader_name")]
            if leaders:
                names = "、".join(list(dict.fromkeys(leaders))[:3])
                where = capital or "宫中"
                return f"{ruler}在{where}召集内阁会议，与{names}等共商国是", kind, None
            if capital:
                return f"{ruler}在{capital}召集内阁会议，与各部大臣共商国是", kind, None
        elif kind == "visit_pop":
            if not visit_pop_obj:
                continue
            sid = visit_pop_obj.get("location")
            st = next((s for s in states if s.get("id") == sid), {})
            stname = _place(st.get("name"), bool(st.get("name")),
                            st.get("division")) \
                if st.get("name") else (capital or "某地")
            culture = culture_id_to_name(visit_pop_obj.get("culture")) or ""
            rel_zh = _religion_zh(visit_pop_obj.get("religion"))
            try:
                from journal import POP_TYPE_NAMES
            except Exception:
                POP_TYPE_NAMES = {}
            pop_type = visit_pop_obj.get("type")
            profession = POP_TYPE_NAMES.get(pop_type, pop_type or "")
            if stname and culture and profession and rel_zh:
                return (f"{ruler}走访了{stname}的{culture}人{profession}家庭，"
                        f"在信奉{rel_zh}的居民家中体察民情", kind, sid)
            if stname and culture:
                return f"{ruler}走访了{stname}的{culture}人家，体察民情", kind, sid
        elif kind == "receive_envoys":
            foreign = _pick_envoy_country(snap, rnd)
            if foreign:
                where = capital or "宫中"
                return f"{ruler}在{where}接见了{foreign}的使节，就两国邦交交换意见", kind, None
        elif kind == "review_troops":
            where = capital or "京师"
            return f"{ruler}检阅了驻防{where}的禁卫部队", kind, None
        elif kind == "religious_ceremony":
            rel_zh = _religion_zh(snap.get("religion"))
            if rel_zh:
                where = capital or "国都"
                return f"{ruler}在{where}出席了{rel_zh}的宗教典礼", kind, None
    return None, None, None


# ---------------------------------------------------------------------------
# 疆域图数据 (报纸社论板块): 每年快照期提取一次, 随 raw_<年>.json 持久化
# ---------------------------------------------------------------------------

# 四色原则色板 (ColorBrewer Pastel1 前四色); 第五色起为同色板延伸兜底
MAP_PALETTE = [
    (251, 180, 174),  # Pastel1 #FBB4AE
    (179, 205, 227),  # Pastel1 #B3CDE3
    (204, 235, 197),  # Pastel1 #CCEBC5
    (222, 203, 228),  # Pastel1 #DECBE4
    (255, 255, 179),  # 延伸: 更浅的暖黄 (与四色区分)
    (179, 222, 210),  # 延伸: 浅青
    (255, 217, 179),  # 延伸: 浅橙
    (191, 191, 191),  # 延伸: 浅灰
]
_FALLBACK_COLOR = (160, 160, 160)


def _dsatur_color(regions, adj):
    """对玩家州邻接子图做 DSATUR+回溯染色, 返回 {region: color_idx}。
    四色原则: 相邻州不同色; 少量州回溯失败时延用色板第 5+ 色。"""
    rs = sorted(regions)
    idx = {r: i for i, r in enumerate(rs)}
    n = len(rs)
    nb = {}
    for r in rs:
        nb[idx[r]] = [idx[x] for x in adj.get(r, ()) if x in idx]
    color = [-1] * n

    def pick():
        best, bestkey = None, (-1, -1, -1)
        for i in range(n):
            if color[i] == -1:
                sat = len({color[j] for j in nb[i] if color[j] >= 0})
                key = (sat, len([j for j in nb[i] if color[j] == -1]),
                       -i)
                if key > bestkey:
                    best, bestkey = i, key
        return best

    def backtrack(i, limit):
        if i is None:
            return True
        used = {color[j] for j in nb[i] if color[j] >= 0}
        for c in range(limit):
            if c in used:
                continue
            color[i] = c
            if backtrack(pick(), limit):
                return True
            color[i] = -1
        return False

    # 先试 4 色, 失败逐档放宽 (最多 8 色)
    limit = 4
    while not backtrack(pick(), limit) and limit < len(MAP_PALETTE):
        color = [-1] * n
        limit += 1
    if any(c < 0 for c in color):
        # 理论不可达: 极端图给每州独立色
        color = list(range(n))
    return {rs[i]: color[i] for i in range(n)}


def _extract_map_data(melted, snap, ctx, cid, state_ids, names=None,
                      index=None):
    """提取报纸社论疆域图所需数据 (落盘进 raw JSON 的 "map" 字段):
      - main: 与首都能连起来的玩家州 (州域键列表);
      - overseas: 连不起来的海外省 (州域键列表);
      - colors: 州域键 → 四色索引 (相邻州不同色);
      - foreign_capitals: 主图视野内各国首都 [{tag, name, region, color}]。
      - railways: 有运营铁路的玩家州 (州域键列表, 可空);
      - rail_links: 相邻且都有铁路的玩家州对 (供连线, 可空)。
    几何缓存 state_shapes.json 缺失时返回 None (htmlview 侧显示提示)。
    """
    shapes = _state_shapes()
    if not shapes:
        return None
    adj = _state_adjacency()
    loc = _load_loc_all()
    if names is None:
        names = load_current_country_names(melted, index=index)

    # 1. 玩家州 → 州域键
    owned = {}
    for sid in (state_ids or []):
        rk = ctx.state_region_key(sid)
        if rk:
            owned.setdefault(rk, sid)
    if not owned:
        return None
    cap_rk = snap.get("capital_region_key") or ""
    if cap_rk not in owned:
        # 兜底: 首都州不在玩家州列表时取玩家任一州
        cap_rk = sorted(owned)[0]

    # 2. 连通划分: 以首都为起点沿相邻表 BFS (仅玩家州)
    reach = set()
    stack = [cap_rk] if cap_rk else []
    while stack:
        r = stack.pop()
        if r in reach:
            continue
        reach.add(r)
        for nb in adj.get(r, ()):
            if nb in owned and nb not in reach:
                stack.append(nb)
    main_r = [r for r in owned if r in reach]
    overseas_r = [r for r in owned if r not in reach]

    # 2b. 近海州并入主图: V3 里台湾/海南等与大陆无陆地/海峡相邻 (只隔海域),
    # BFS 连不上会进附图。凡与主图任一州「内陆代表点距离 ≤ 阈值」的玩家州
    # 并入主图 (阈值 = 地图宽度 1.2%, 全分辨率约 98px, 对应约 4.3° 经度,
    # 覆盖台湾海峡~87px / 琼州海峡等近海距离)。
    points = shapes.get("points") or {}
    if points and overseas_r:
        near_thr = (shapes.get("width") or 2048) * 0.012
        merged = True
        while merged:
            merged = False
            for r in [x for x in overseas_r if x not in reach]:
                pr = points.get(r)
                if not pr:
                    continue
                for m in reach:
                    pm = points.get(m)
                    if not pm:
                        continue
                    if ((pr[0] - pm[0]) ** 2 + (pr[1] - pm[1]) ** 2
                            <= near_thr * near_thr):
                        reach.add(r)
                        merged = True
                        break
    main_r = [r for r in owned if r in reach]
    overseas_r = [r for r in owned if r not in reach]

    # 3. 四色: 主图与海外省分开染色 (互不相邻, 可复用色号)
    colors = {}
    colors.update(_dsatur_color(main_r, adj))
    colors.update(_dsatur_color(overseas_r, adj))

    # 4. 主图视野框: 主图州轮廓 bbox 外扩 15% (像素, 降采样坐标系)
    x0 = y0 = 1 << 30
    x1 = y1 = -(1 << 30)
    for r in main_r:
        for poly in shapes.get("shapes", {}).get(r, ()):
            for x, y in poly:
                x0 = min(x0, x); y0 = min(y0, y)
                x1 = max(x1, x); y1 = max(y1, y)
    if x1 <= x0 or y1 <= y0:
        return None
    dx, dy = (x1 - x0) * 0.15, (y1 - y0) * 0.15
    vx0, vy0, vx1, vy1 = x0 - dx, y0 - dy, x1 + dx, y1 + dy

    # 5. 外国首都: 首都州域键内陆代表点落在视野框内的国家
    sid_region = _state_region_by_id(melted)
    cent = shapes.get("points") or {}
    foreign = []
    try:
        countries, _ = _pool_country_objects(melted)
    except Exception:
        countries = {}
    if index is not None:
        ranked = sorted([cid2 for cid2, e in index.items()
                         if e.get("prestige") is not None],
                        key=lambda c: -index[c]["prestige"])
    else:
        ranked = []
    seen = set()
    for cid2 in ranked:
        e = index[cid2]
        tag = e.get("definition")
        if not tag or not e.get("is_main_tag") or cid2 == cid:
            continue
        cap_sid = (countries.get(cid2) or {}).get("capital")
        rk = sid_region.get(cap_sid) if cap_sid is not None else None
        if not rk or rk in seen:
            continue
        cx, cy = cent.get(rk, (None, None))
        if cx is None or not (vx0 <= cx <= vx1 and vy0 <= cy <= vy1):
            continue
        seen.add(rk)
        foreign.append({
            "tag": tag,
            "name": names.get(tag, tag),
            "region": rk,
            "color": list(_country_color(tag)),
        })
        if len(foreign) >= 25:
            break

    # 6. 铁路: 玩家州内有运营铁路建筑者; rail_links = 相邻且均有铁路的州对
    rail = set()
    try:
        _by_state, btype_map, objs = ctx.buildings_index(state_ids)
        for bid, btype in btype_map.items():
            if btype == "building_railway" and (objs[bid].get("active")):
                sid = objs[bid].get("state")
                rk = ctx.state_region_key(sid)
                if rk in owned:
                    rail.add(rk)
    except Exception:
        pass
    rail_links = []
    for r in sorted(rail):
        for nb in adj.get(r, ()):
            if nb in rail and nb > r:
                rail_links.append([r, nb])

    # 7. 州详情 (悬浮提示用): 州名/hub 首府名/GDP 占比/文化宗教饼图。
    #    GDP 代理 = 州内建筑 profit_after_reserves 合计 (无独立州GDP字段), 代理只
    #    提供州间分布; 展示值按全国 GDP 总量与当年汇率换算为主币 (与报纸正文同
    #    口径), 使「州 GDP + 占比」与正文的国家 GDP 自洽。
    #    文化/宗教按州内 POP workforce+dependents 聚合, 取前 4 项。
    pops = ctx.pops_by_state(state_ids)
    gdp_sum = 0.0
    state_gdp = {}
    try:
        _by_state, _bt, objs = ctx.buildings_index(state_ids)
        for sid in state_ids:
            inc = 0.0
            for bid in _by_state.get(sid, []):
                v = objs.get(bid, {}).get("profit_after_reserves")
                if isinstance(v, (int, float)):
                    inc += v
            state_gdp[sid] = inc
        gdp_sum = sum(state_gdp.values())
    except Exception:
        pass
    _map_unit = snap.get("currency") or DEFAULT_CURRENCY
    _map_rate = _fx_rate(snap, _map_unit)
    _map_nat_gdp = snap.get("gdp")

    culture_map = build_culture_map()
    zh_cult = culture_map.get("_zh") or {}

    def _hub_city_name(sid):
        sobj = ctx.state_object(sid)
        if not sobj:
            return None
        for kind in ("city", "port", "farm", "mine", "wood"):
            name = _hub_name_for(sobj, kind)
            if name:
                return name
        return None

    states_detail = {}
    for sid in state_ids:
        rk = ctx.state_region_key(sid)
        if not rk or rk not in owned:
            continue
        st_name = ctx.state_zh(sid) or f"州{sid}"
        cult = {}
        rel = {}
        for p in pops.get(sid, []):
            wf = p.get("workforce") or 0
            dep = p.get("dependents") or 0
            n = wf + dep
            if n <= 0:
                continue
            c = p.get("culture")
            if c is not None:
                ckey = culture_id_to_key(c)
                cult[zh_cult.get(ckey, ckey or f"c{c}")] = \
                    cult.get(zh_cult.get(ckey, ckey or f"c{c}"), 0) + n
            rv = p.get("religion")
            if rv is not None:
                rname = _religion_zh(rv) or str(rv)
                rel[rname] = rel.get(rname, 0) + n
        cult_top = [{"name": k, "pct": round(v / sum(cult.values()) * 100, 1)}
                    for k, v in sorted(cult.items(), key=lambda kv: -kv[1])[:4]] \
            if sum(cult.values()) else []
        rel_top = [{"name": k, "pct": round(v / sum(rel.values()) * 100, 1)}
                   for k, v in sorted(rel.items(), key=lambda kv: -kv[1])[:4]] \
            if sum(rel.values()) else []
        gdp = state_gdp.get(sid, 0.0)
        # 展示口径: 代理值按全国 GDP 份额放大 (总量=国家 GDP), 再乘当年汇率换主币
        gdp_disp = gdp
        if gdp_sum and isinstance(_map_nat_gdp, (int, float)) and _map_nat_gdp > 0:
            gdp_disp = _map_nat_gdp * (gdp / gdp_sum)
        sobj = ctx.state_object(sid)
        provs = (sobj.get("provinces") or {}).get("provinces") if sobj else None
        det_item = {
            "name": st_name,
            "hub": _hub_city_name(sid),
            "gdp": round(gdp_disp * _map_rate, 0),
            "gdp_pct": round(gdp / gdp_sum * 100, 1) if gdp_sum else 0.0,
            "culture": cult_top,
            "religion": rel_top,
        }
        if isinstance(provs, list) and provs:
            det_item["provs"] = provs
        states_detail[rk] = det_item

    return {
        "year": snap.get("year"),
        "player": snap.get("player"),
        "capital_region": cap_rk,
        "main": sorted(main_r),
        "overseas": sorted(overseas_r),
        "colors": colors,
        "foreign_capitals": foreign,
        "railways": sorted(rail),
        "rail_links": rail_links,
        "states": states_detail,
    }


def build_journal_data(snap):
    """把存档快照转成 journal.py 兼容的 data dict。"""
    data = {}
    data["date"] = snap.get("date", "")
    # 真实存档日期 (出版日期随机化后 date 为随机出版日, 供诊断/口径对照)
    data["save_date"] = snap.get("save_date") or snap.get("date", "")
    data["report_month"] = snap.get("report_month")
    data["report_date_rolled"] = snap.get("report_date_rolled")
    data["report_date_salt"] = snap.get("report_date_salt")
    data["year"] = snap.get("year")
    data["player"] = snap.get("player", "未知")
    # 玩家国家标识: 供 render_overview 从战争参与者中识别「我国」,
    # 避免把列强之间的战事误报成本国参战
    data["tag"] = snap.get("tag")
    data["player_tag"] = snap.get("player_tag")
    data["currency"] = snap.get("currency") or currency_unit(
        tag=snap.get("player_tag"))
    # 汇率体系: 随 raw_<年>.json 持久化, 供跨年对照表按各年汇率换算
    data["exchange_rates"] = snap.get("exchange_rates") or {}
    data["player_country_id"] = snap.get("player_country_id")
    # 稳定会话身份: 随 raw 持久化, 供跨年匹配/改名接续 (同一 playthrough)
    data["playthrough_id"] = snap.get("playthrough_id")
    data["govt"] = snap.get("govt_zh") or gov_to_name(snap.get("govt", "other"))
    # 政体原始键 (如 gov_constitutional_empire), 供采访地点按政体标注"省/州"
    data["govt_key"] = snap.get("govt")
    # 正式国名: 国名+政体 合并 (大清+专制帝国→大清帝国; 军政府→墨西哥共和国),
    # 供抬头/报头使用; 军事独裁政府按共和法判断拼接
    from journal import full_country_name
    data["player_full"] = full_country_name(data["player"], data["govt"],
                                            snap.get("govt_law"),
                                            data["govt_key"])
    # 他国正式全称对照 {中文国名: 正式全称}, 供板块提示词约束模型用词
    data["country_full_names"] = _country_full_names(snap)
    # 首都: 由首都 state 的 hub 名(城市)解析, 失败回退州域名; 不再让模型凭空猜测
    data["capital"] = snap.get("capital") or ""
    data["gdp"] = snap.get("gdp", "未知")
    data["pop"] = snap.get("total_population", "未知")
    data["sol"] = snap.get("avgsoltrend", "未知")
    data["literacy"] = snap.get("literacy", "未知")
    data["prestige"] = snap.get("prestige", "未知")
    data["infamy"] = snap.get("infamy")
    data["religion"] = snap.get("religion", "未知")
    # 国教中文名: 供政界动态判断领袖宗教是否非国教
    data["state_religion"] = _religion_zh(snap.get("religion")) or None
    # 首都州(区域)中文名/key: 供判断领袖家乡是否非首都州
    data["capital_region"] = snap.get("capital_region")
    data["capital_region_key"] = snap.get("capital_region_key")
    # 统治者: 姓名/头衔/意识形态/在位状态来自 character_manager 解析(见 ruler_info);
    # 首都名已由存档 state hub 解析(见 data["capital"])
    ri = snap.get("ruler_info") or {}
    data["ruler"] = ri.get("name") or ""
    data["ruler_display"] = ri.get("display_name") or data["ruler"]
    data["ruler_title"] = ri.get("title") or ""
    data["ruler_ideology"] = ri.get("ideology")
    data["ruler_status"] = ri.get("status")
    data["ruler_activity"] = snap.get("ruler_activity")
    data["ruler_culture"] = ri.get("culture")
    data["ruler_religion"] = ri.get("religion")
    data["ruler_home_region"] = ri.get("home_region")
    data["ruler_company"] = ri.get("company")
    # 主流文化(国族): 来自国家对象的 primary cultures 列表(本地化中文名),
    # 与按人口占比排序的 pop_cultures 分开传递, 供社会板块提示词使用
    prim = []
    for c in (snap.get("cultures") or []):
        if isinstance(c, dict) and c.get("name"):
            prim.append(c["name"])
    data["primary_cultures"] = prim or None
    # 存档直读: laws 只含本年度变化的法律 (新施行 + 废除), 另附 enacted/repealed 明细
    data["laws"] = snap.get("laws") or []
    data["laws_enacted"] = snap.get("laws_enacted") or []
    data["laws_repealed"] = snap.get("laws_repealed") or []
    data["laws_in_progress"] = snap.get("laws_in_progress") or []
    data["laws_withdrawn"] = snap.get("laws_withdrawn") or []
    # 现行全部法律 + 全部现行法律附则 (程序端宪法要览附则段用)
    data["active_laws"] = snap.get("active_laws") or []
    data["active_amendments"] = snap.get("active_amendments") or []
    # 本报告年新增修正案 (新闻素材用; 既有附则只进程序端附刊)
    data["new_amendments"] = snap.get("new_amendments") or []
    data["free_speech_law"] = snap.get("free_speech_law")
    data["dop_law"] = snap.get("dop_law")
    data["govt_law"] = snap.get("govt_law")
    data["women_law"] = snap.get("women_law")
    data["techs"] = snap.get("techs") or []
    data["tech_keys"] = snap.get("tech_keys") or []
    data["powers"] = snap.get("powers") or []
    data["treaties"] = snap.get("treaties") or []
    data["subjects"] = snap.get("subjects") or []
    data["rivals"] = snap.get("rivals") or []
    data["pacts"] = snap.get("pacts") or []
    data["interest_groups"] = snap.get("interest_groups") or []
    # 元首所属利益集团: 按 IG 领袖姓名匹配(优先执政集团), 供「X集团的某某」句式
    data["ruler_ig"] = ""
    for only_govt in (True, False):
        for g in data["interest_groups"]:
            if only_govt and not g.get("in_government"):
                continue
            if g.get("leader_name") and g.get("leader_name") == data.get("ruler"):
                data["ruler_ig"] = _journal.ig_zh(g.get("name"), g.get("definition"))
                break
        if data["ruler_ig"]:
            break
    data["election"] = snap.get("election")
    data["political_movements"] = snap.get("political_movements") or []
    data["states"] = snap.get("states") or []
    # 本国各州迁出记录: 移民动向逐条抽取具体流向 (迁出州→迁入地)
    data["migrations"] = snap.get("migrations") or []
    # 州 id → 州域/所有者/显示名: 供下一年解析已被运行时重排的旧 id
    data["state_id_map"] = snap.get("state_id_map") or {}
    # 疫情专题: 当年疫情状态 (active=false 时各板块不发送)
    data["epidemic"] = snap.get("epidemic") or {}
    data["events"] = []
    # 存档直读扩展字段
    data["literacy"] = snap.get("literacy")
    data["prestige"] = snap.get("prestige")
    data["pop_cultures"] = snap.get("pop_cultures")
    data["pop_religions"] = snap.get("pop_religions")
    data["professions"] = snap.get("professions")
    data["wars"] = snap.get("wars")
    # 新增: 激进派/效忠派占比 (占总人群), 家庭采访样本, 前一年本国战事
    data["radicals_pct"] = snap.get("radicals_pct")
    data["loyalists_pct"] = snap.get("loyalists_pct")
    data["family_interview"] = snap.get("family_interview")
    data["top_sol_peer"] = snap.get("top_sol_peer")
    data["unemployed_interview"] = snap.get("unemployed_interview")
    data["prev_year_wars"] = snap.get("prev_year_wars")
    data["last_year_wars"] = snap.get("last_year_wars")
    # 战争目的: 随快照解析一次, 供报纸战事专电与杂志共用
    data["war_goals"] = snap.get("war_goals") or []
    # 州情风味层 + 股市动态 (报纸板块消费)
    data["stock_market"] = snap.get("stock_market")
    # 价格指数/实际GDP/通胀率 (问题3, v4 2026): 游戏镑口径, 随 raw 持久化
    data["price_index"] = snap.get("price_index")
    # 国家财政块 (岁入/岁出/税收与支出结构): 报纸经济要闻与杂志导言共用;
    # 旧快照没有该字段时为 None, 相关板块自动省略财政行
    data["fiscal"] = snap.get("fiscal")
    # 对外贸易: 当年各州进出口的商品占比与出超/入超 (封档总评贸易段用)
    data["trade"] = snap.get("trade")
    data["society_flavor_lines"] = snap.get("society_flavor_lines") or []
    # 国家名解析表: 供跨年战争合并时按 cid/tag 重新解析参与者名,
    # 避免上一年烘焙的旧名(如动态国家 D00)原样泄漏到今年
    data["tag_names"] = snap.get("tag_names") or {}
    data["country_names"] = snap.get("country_names") or {}
    data["name_table_version"] = NAME_TABLE_VERSION
    # 疆域图数据 (报纸社论板块); None 时不落盘, htmlview 侧显示提示
    if snap.get("map") is not None:
        data["map"] = snap["map"]
    return data

def extract_full_snapshot(melted, cid=None, ctx=None, prev_interview=None,
                          journal_dir=None):
    """从熔化数据提取完整快照 (精确数值 + 本年度法律变化 + pop占比 + 战争 + 政体中文)。
    journal_dir 可选: 传入时附加州情风味层/股市动态 (含上年快照同比续算)。
    cid 为 None 时取玩家国; 指定 cid 时可提取任意国家 (供 test 等批量生成复用)。
    ctx 可选: SaveContext, 传入时复用已建索引/已解析 POP 与州对象 (阶段1),
    否则内部新建一个, 保证无上下文调用 (test 脚本等) 行为不变。
    prev_interview 可选: 上一年家庭采访样本 (含 location/workplace_id), 传入时
    家庭采访抽选会排除其所在州 (防连年重复)。"""
    if ctx is None:
        ctx = SaveContext(melted)
    set_goods_count_from_melt(melted)
    if cid is None:
        country, meta, tag, cid = find_player_country(melted)
    else:
        country = _find_country_by_id(melted, cid)
        meta = _parse_meta(melted)
        tag = (country or {}).get("definition")
    snap = snapshot_from_country(country, meta)
    snap["goods_count"] = _GOODS_COUNT or None
    if not country:
        return snap
    snap["tag"] = tag
    snap["country_id"] = cid
    player_tag = tag or (country or {}).get("definition")
    snap["player_tag"] = player_tag
    ctx.set_social_hierarchy(player_tag)
    snap["currency"] = currency_unit(tag=player_tag)
    snap["govt_zh"] = gov_to_name(snap.get("govt"))
    snap["capital"] = ctx.capital_name(country)
    # 首都州(区域)键与中文名: 供领袖/统治者「家乡非首都州」判定
    cap_rk = ctx.state_region_key((country or {}).get("capital"))
    snap["capital_region_key"] = cap_rk
    snap["capital_region"] = _load_loc_all().get(cap_rk) if cap_rk else None
    # 法律: 只保留本年度内发生变化的法律 (新施行 + 废除), 不再输出全部现行法
    enacted, repealed = query_laws_changed(
        melted, cid, snap.get("save_date") or snap.get("date"))
    snap["laws_enacted"] = enacted
    snap["laws_repealed"] = repealed
    snap["laws"] = list(dict.fromkeys(enacted + repealed))
    active_laws = query_laws(melted, cid)
    snap["free_speech_law"] = next(
        (l for l in active_laws if l in FREE_SPEECH_LAWS), None)
    snap["dop_law"] = next(
        (l for l in active_laws if l in DOP_LAWS), None)
    snap["govt_law"] = next(
        (l for l in active_laws if l in GOVT_LAWS), None)
    snap["women_law"] = next(
        (l for l in WOMEN_LAW_ORDER if l in active_laws), None)
    # 立法进行中: 法律 + 当前阶段(政体专属本地化) + 提交日期
    laws_ip = query_laws_in_progress(melted, cid)
    phase_names = _enactment_phase_names_zh(_enactment_phase_suffix(active_laws))
    try:
        law_groups = _load_law_groups()
    except Exception:
        law_groups = {}
    if not law_groups:
        try:
            import movement_slogans as _ms_mod
            law_groups = _ms_mod._load_stances().get("law_to_group") or {}
        except Exception:
            law_groups = {}
    active_by_group = {}
    for l in active_laws:
        g = law_groups.get(l)
        if g:
            active_by_group.setdefault(g, []).append(l)
    for item in laws_ip:
        ph = item.get("phase")
        if isinstance(ph, int) and 0 <= ph < len(phase_names):
            item["phase_zh"] = phase_names[ph]
        else:
            item["phase_zh"] = f"阶段{ph}"
        # 被替代的现行法: 同一法律组中当前生效的那条
        g = law_groups.get(item["law"])
        cands = active_by_group.get(g) or []
        if len(cands) == 1:
            item["replace_law"] = cands[0]
    snap["laws_in_progress"] = laws_ip
    # 现行全部法律 (供程序端拼宪法要览等): 随 raw 持久化
    snap["active_laws"] = active_laws
    # 现行法律附则 (修正案, 含政治让步), 中文已烘焙; 程序端附刊与杂志法律相关池共用。
    # 每条带 added_date/is_new: 只有本报告年新增的附则进新闻素材 (new_amendments),
    # 开局即有的既有附则只留在附刊, 避免被年年写成本年新立法。
    _report_year = _journal._report_year_of(snap)
    snap["active_amendments"] = _amendments_snapshot_items(
        melted, cid, report_year=_report_year,
        save_date=snap.get("save_date") or snap.get("date"))
    snap["new_amendments"] = [a for a in snap["active_amendments"]
                              if a.get("is_new")]
    snap["player_country_id"] = cid
    index, gp_ids, dp_index = ctx.index()
    names = load_current_country_names(melted, index)
    # 国家名解析表: cid→中文名 与 tag→中文名 (含动态国家 D00-D99 兜底),
    # 随快照/raw 落盘, 供 _merge_prev_year_wars 跨年合并时重新解析参与者名。
    snap["tag_names"] = names
    snap["country_names"] = build_country_id_names(melted, index)
    # 他国政体键 (cid → gov_key), 供 build_journal_data 拼他国正式全称
    snap["country_govts"] = {str(cid): e["government"]
                             for cid, e in index.items()
                             if e.get("government")}
    if cid is not None and tag:
        # 非玩家国: 用国家名覆盖 meta.name(玩家名), 供杂志/报纸以该国名义写作
        snap["player"] = (build_country_id_names(melted, index).get(cid)
                          or names.get(tag, tag))
    state_ids = (country or {}).get("states") or []
    # 上一年快照: 州情/股市同比与失效州 id 回退共用, 只读一次。
    prev_snap = None
    if journal_dir and snap.get("year") and snap.get("year") > 1:
        prev_snap = _load_prev_year_snapshot(
            journal_dir, snap.get("year"), snap.get("player"), tag=player_tag,
            playthrough_id=snap.get("playthrough_id"))
    ctx.prev_state_map = ((prev_snap or {}).get("state_id_map") or {})
    snap["laws_withdrawn"] = query_laws_withdrawn(
        melted, cid, snap.get("save_date") or snap.get("date"),
        prev_snap=prev_snap, active_laws=active_laws,
        laws_in_progress=laws_ip, laws_enacted=enacted)
    ctx.ensure_culture_map()
    _player_pops = ctx.player_pops(state_ids)
    ctx.enrich_pops_acceptance(_player_pops, country, active_laws,
                               state_ids=state_ids)
    pops = ctx.aggregate_pops(state_ids)
    prim_cultures = _get_primary_cultures(melted, state_ids)
    _insts = ctx.institution_levels(cid)
    _techs = ctx.technologies(cid)
    snap["states"] = ctx.player_states(
        state_ids, laws=active_laws, insts=_insts, techs=_techs)
    # 本国人口流动三层采集: 大规模移民 + 年化主账 + 待迁零头桶明细
    _mm_list, _mig_sum, _rec_cc = _collect_migration_overview(
        melted, ctx, state_ids, cid, snap.get("country_names"),
        country=country, report_year=_report_year)
    snap["mass_migrations"] = _mm_list
    snap["migration_summary"] = _mig_sum
    snap["recent_communities"] = _rec_cc
    _migrations = []
    for _sid in state_ids:
        _sobj = ctx.state_object(_sid)
        if _sobj:
            _migrations.extend(_migration_records_zh(
                melted, _sobj, ctx=ctx, origin_sid=_sid))
    _migrations.sort(key=lambda x: -(x.get("num_people") or 0))
    snap["migrations"] = _migrations
    # 行政区划称谓随「该州是否已建制」而非全国政体: 殖民地一律称殖民地。
    for _st in snap["states"]:
        _st["division"] = _state_division(_st.get("incorporation"),
                                          snap.get("govt"))
    # 州 id → 州域/所有者/显示名: 供下一年解析已被运行时重排的旧 id。
    _state_map = dict(ctx.prev_state_map or {})
    for _st in snap["states"]:
        _obj = ctx.state_object(_st.get("id"))
        _reg = (_obj or {}).get("region")
        if _reg and not _st.get("region"):
            _st["region"] = _reg
        _state_map[str(_st.get("id"))] = {
            "region": _reg,
            "country": (_obj or {}).get("country"),
            "name": _st.get("name"),
        }
    snap["state_id_map"] = _state_map
    mapped = []
    for i, c in enumerate(pops["cultures"]):
        cname = culture_id_to_name(c["name"])
        if cname:
            name = cname
        elif i < len(prim_cultures):
            name = prim_cultures[i]
        else:
            name = "（据国名常识补填）"
        mapped.append({"rank": str(i + 1), "name": name,
                       "count": c.get("count"), "pct": c.get("pct")})
    snap["pop_total"] = pops.get("total")
    snap["pop_cultures"] = mapped
    snap["pop_religions"] = pops["religions"]
    snap["professions"] = pops["professions"]
    snap["wars"] = parse_wars(melted, names, cid, index=index, gp_ids=gp_ids,
                              dp_index=dp_index,
                              save_date=snap.get("save_date") or snap.get("date"))
    # 前一年玩家国家发生的战争及结果
    snap["prev_year_wars"] = _prev_year_player_wars(snap.get("wars") or [], snap.get("year"))
    # 去年发生的战争(玩家/列强参战, 仅主要参加者), 供战事专电
    snap["last_year_wars"] = _last_year_wars(snap.get("wars") or [], snap.get("year"))
    # 战争目的: 与报纸/杂志共用的快照字段, 只在提取快照时解析一次,
    # 杂志不再各自重扫 war_goal_manager (见 build_magazine_data)
    snap["war_goals"] = parse_war_goals(
        melted, wars=snap.get("wars"), player_id=cid,
        zh=build_country_id_names(melted, index), gp_ids=gp_ids,
        dp_index=dp_index, index=index, tag_names=names)
    # 单文件扫描一次建索引: 角色 / 建筑 / POP, 供首领、统治者与家庭采访复用
    chars = _player_characters(melted, cid)
    buildings_index, building_map, building_objs = ctx.buildings_index(state_ids)
    pops_index = ctx.pops_by_state(state_ids)
    ig_slots = _country_ig_slots(melted, cid)
    price_map = _market_price_map(melted, country)
    snap["interest_groups"] = _extract_interest_groups(melted, cid, chars=chars)
    snap["election"] = _extract_election(melted, cid, snap["interest_groups"])
    snap["powers"] = _extract_powers(melted, names, index=index, gp_ids=gp_ids,
                                     player_id=cid, player_tag=player_tag)
    # 统治者: 用与利益集团首领相同的方式解析姓名/意识形态, 再据政体键读游戏头衔;
    # 程序侧拼装统治者活动；走访类先从首都州选真实 POP，供家庭采访复用同一 POP。
    snap["ruler_info"] = _ruler_info(melted, cid, (country or {}).get("ruler"),
                                     snap.get("govt"), chars=chars)
    # 统治者兼公司总裁联动 (2026-08-25): 统治者角色 id 恰为某国家级公司 CEO 时,
    # 在 ruler_info 记下公司名, 供报纸/杂志政界动态引用 (如「另任蒙特雷钢铁总裁」)。
    _ri = snap.get("ruler_info") or {}
    _ruler_cid = (country or {}).get("ruler")
    if _ri and isinstance(_ruler_cid, int):
        try:
            for _cid2, _cobj in _companies_database(melted).items():
                if _cobj.get("country") == cid and _cobj.get("ceo") == _ruler_cid:
                    _cn = _company_display_name(_cobj, _load_loc_all())
                    if _cn and _cn != "未知公司":
                        _ri["company"] = _cn
                    break
        except Exception:
            pass
    capital_id = (country or {}).get("capital")
    visit_pop_obj = _pick_visit_pop(snap, capital_id, pops_index=pops_index)
    ruler_act, act_kind, visit_state = _assemble_ruler_activity(
        melted, snap, cid, buildings_index=buildings_index,
        building_type_map=building_map, visit_pop_obj=visit_pop_obj,
        building_objs=building_objs,
        workforce_map=_workforce_by_building(pops_index))
    snap["ruler_activity"] = ruler_act
    # 家庭采访样本: 走访活动必须与统治者访问的家庭完全一致;
    # 其它活动按年份确定性随机，避免同年重生成结果漂移。
    # 上一年访谈样本 (防连年重复): 未显式传入时按玩家 TAG 内部补算 (改名兼容)。
    if prev_interview is None and journal_dir:
        prev_interview = _load_prev_year_interview(
            journal_dir, snap.get("year") or 0, snap.get("player"),
            tag=snap.get("player_tag"),
            playthrough_id=snap.get("playthrough_id"))
    forced_family = visit_pop_obj if (act_kind == "visit_pop" and visit_pop_obj is not None) else None
    primary_culture_keys = [c.get("key") for c in (snap.get("cultures") or [])
                            if isinstance(c, dict) and c.get("key")]
    interview_rnd = random.Random(snap.get("year") or 0)
    interview = _pick_interview_set(melted, state_ids, ig_slots, building_map, price_map,
                                    cid=cid, player_tag=player_tag,
                                    preferred_state=(forced_family.get("location")
                                                     if forced_family is not None else None),
                                    ruler_visited=forced_family is not None,
                                    pops_index=pops_index, buildings_index=buildings_index,
                                    forced_family=forced_family, rnd=interview_rnd,
                                    building_objs=building_objs,
                                    prev_interview=prev_interview,
                                    seed_year=snap.get("year"),
                                    govt_key=snap.get("govt"),
                                    primary_culture_keys=primary_culture_keys)
    snap["family_interview"] = interview.get("family_interview")
    snap["top_sol_peer"] = interview.get("top_sol_peer")
    snap["unemployed_interview"] = interview.get("unemployed_interview")
    # 已研发科技 (单份存档无完成日期, 无法识别去年新研发; 上层用逐年 raw JSON 对比
    # 得出本年新增, 无新增时随机抽取; 本地化后供广告板块使用; 原始 key 供新文风系统计分)
    loc = _load_loc_all()
    tech_keys = _country_technologies(melted, cid)
    snap["tech_keys"] = tech_keys
    snap["techs"] = [loc.get(t, t) for t in tech_keys]
    # 激进派/效忠派占全国人口比例
    tot = snap.get("total_population") or 0
    ps = (country.get("pop_statistics") or {})
    if tot:
        snap["radicals_pct"] = round((ps.get("population_radicals") or 0) / tot * 100, 2)
        snap["loyalists_pct"] = round((ps.get("population_loyalists") or 0) / tot * 100, 2)
    snap["treaties"] = _extract_treaties(melted, names, index=index, gp_ids=gp_ids, player_id=cid)
    # pacts.database 只扫描一次, 附庸/宿敌/其他外交行动共用同一份结果
    pact_list = _extract_pacts(melted, cid, names, index=index)
    snap["pacts"] = pact_list
    snap["subjects"] = _extract_subjects(melted, cid, names, index=index, pacts=pact_list)
    snap["rivals"] = _extract_rivals(melted, cid, names, index=index, pacts=pact_list)
    snap["political_movements"] = _extract_political_movements(
        melted, cid, state_ids, (country.get("pop_statistics") or {}),
        player_tag=player_tag, pops=ctx.player_pops(state_ids),
        primary_culture_keys=primary_culture_keys,
        chars=chars, report_year=snap.get("year"))
    try:
        import movement_slogans as _ms
        _ms.compute_movement_yoy_fields(
            snap["political_movements"],
            (prev_snap or {}).get("political_movements") if isinstance(prev_snap, dict) else None,
            report_year=snap.get("year"),
        )
    except Exception:
        pass
    # 列强交战状态: 依据进行中战争的参与者
    gp_war_ids = {p.get("id") for w in snap["wars"] if not w.get("ended")
                  for p in w.get("participants", []) if p.get("rank") == "great_power"}
    tag_to_id = {e.get("definition"): cid for cid, e in index.items() if e.get("definition")}
    for pw in snap["powers"]:
        if tag_to_id.get(pw["definition"]) in gp_war_ids:
            pw["war"] = True
    # 州情风味层 + 股市动态 (幂等; 无 journal_dir 时仍计算当前年, 不做同比)
    try:
        _attach_snapshot_extras(melted, snap, ctx, country, cid,
                                journal_dir=journal_dir, prev_snap=prev_snap)
    except Exception as e:
        print(f"[snapshot-extras] 州情/股市附加层失败, 跳过: {e}")
    # 疆域图 (报纸社论板块): 几何缓存缺失或解析失败时 snap["map"] 为 None,
    # build_journal_data 不落盘, htmlview 侧对旧数据/无缓存显示提示。
    try:
        snap["map"] = _extract_map_data(melted, snap, ctx, cid, state_ids,
                                        names=names, index=index)
    except Exception as e:
        print(f"[snapshot-map] 疆域图数据提取失败, 跳过: {e}")
        snap["map"] = None
    # 出版日期随机化: 放在全部依赖真实存档日期的解析之后 (法律窗口/战争和约/
    # 报告年度/疫情/股市均已按 save_date 算完), 只改 date/report_month 供
    # 时令风味与显示使用; 每存档年抽一次, 随快照/raw 持久化。
    _journal.roll_report_date(snap)
    return snap

def _extract_powers(data, names, index=None, gp_ids=None, player_id=None, player_tag=None):
    """提取列强名单: prestige 排名前 8 (V3 列强由声望动态决定)。
    player_id/player_tag 用于标注玩家所在国 (is_player=True)。"""
    if index is None or gp_ids is None:
        index, gp_ids, _ = _build_indexes(data)
    powers = []
    ranked = sorted([cid for cid, e in index.items()
                     if e.get("prestige") is not None],
                    key=lambda c: -index[c]["prestige"])
    for cid in ranked[:8]:
        entry = index[cid]
        tag = entry.get("definition")
        if not tag:
            continue
        powers.append({"name": names.get(tag, tag), "definition": tag,
                       "war": False, "prestige": entry.get("prestige"),
                       "is_player": (player_id is not None and cid == player_id)
                                    or bool(player_tag and tag == player_tag)})
    return powers

# 附庸关系类型: pacts.database 中 first=宗主, second=附庸
SUBJECT_ACTIONS = {"colony", "dominion", "protectorate", "puppet", "tributary",
                   "vassal", "crown_land", "chartered_company", "personal_union"}

def _iter_pacts(data):
    """迭代 pacts.database 中的所有 pact 对象 (限制在 pacts manager 范围内)。"""
    pc = data.find(b'"pacts"')
    if pc < 0:
        return
    pact_end = _object_end(data, data.find(b'{', pc))
    pdb = data.find(b'"database"', pc)
    j = data.find(b'{', pdb)
    _IDOBJ = re.compile(rb'"(\d+)":\{')
    while True:
        m = _IDOBJ.search(data, j, pact_end - 1)
        if not m:
            return
        ob2 = m.start() + len(m.group(0)) - 1
        raw, end = extract_json_object(data, ob2)
        if not raw:
            return
        try:
            obj = json.loads(raw)
        except Exception:
            j = end
            continue
        if isinstance(obj, dict) and obj.get("targets"):
            yield obj
        j = end

# ---------------------------------------------------------------------------
# 条约 (treaty_manager.database)
# ---------------------------------------------------------------------------

_TREATY_ZH = None

def _load_treaty_names():
    """加载 treaty_name_* 本地化 → 中文条约名 (游戏+mod, 后加载覆盖)。"""
    global _TREATY_ZH
    if _TREATY_ZH is not None:
        return _TREATY_ZH
    zh = {}
    for base in _loc_dirs():
        if not os.path.isdir(base):
            continue
        for root, _sub, files in os.walk(base):
            for fn in files:
                if not fn.endswith(".yml"):
                    continue
                try:
                    with open(os.path.join(root, fn), encoding="utf-8-sig",
                              errors="replace") as fp:
                        for line in fp:
                            # 允许行尾带注释 (如 "$SIGNING_LOCATION$妥协" # 备注)
                            m = re.match(
                                r"\s*(treaty_name_[a-z_0-9]+):\s*\"([^\"]+)\"\s*(?:#.*)?$",
                                line)
                            if m:
                                zh[m.group(1)] = m.group(2).strip()
                except Exception:
                    continue
    _TREATY_ZH = zh
    return zh

def _v3_num_date(n):
    """V3 内部数字日期(自纪元起小时数) → "Y.M.D" 字符串。
    格式: n = ((Y-1)*365 + (M-1)*30 + (D-1) + 1825365) * 24
    实测: 1372.1.1→55818720, 1554.1.1→57413040, 1604.1.15→57851376。"""
    try:
        days = int(n) // 24 - 1825365
        y = days // 365 + 1
        rem = days % 365
        m = rem // 30 + 1
        d = rem % 30 + 1
        return f"{y}.{m}.{d}"
    except Exception:
        return str(n)

# 条款类型 → 中文 (优先加载本地化 concept_*, 缺的硬编码兜底; 覆盖原版全部条款)
ARTICLE_ZH_FALLBACK = {
    "alliance": "同盟",
    "defensive_pact": "共同防御条约",
    "military_assistance": "军事援助",
    "foreign_investment_rights": "外国投资权",
    "trade_privilege": "贸易特权",
    "goods_transfer": "货物移交",
    "guarantee_independence": "保证独立",
    "military_access": "军事通行权",
    "transit_rights": "过境权",
    "treaty_port": "条约港",
    "money_transfer": "金钱移交",
    "law_commitment": "法律承诺",
    "support_independence": "支持独立",
    "host_power_bloc_embassy": "东道国集团使馆",
    "no_tolls": "免通行费",
    "free_text": "备注",
    "take_on_debt": "承担债务",
    "state_transfer": "领土移交",
    "join_power_bloc": "加入势力集团",
    "offer_embassy": "设立大使馆",
    "non_colonization_agreement": "不殖民协议",
    "prohibit_trade_with_global_market": "禁止与世界市场贸易",
    "acquire_monopoly_for_company": "公司垄断",
    "no_tariffs": "禁止关税",
    "no_subventions": "禁止补助金",
    "amend_succession": "修改继承",
    "recognize_independence": "承认独立",
    "transfer_subject": "转让附庸",
    "ship_transfer": "舰船移交",
    "toll_exemption": "免除通行费",
    "strait_access": "海峡通行权",
    "no_strait_closure": "不封闭海峡",
    "non_piracy_agreement": "禁止海盗协议",
    "abandon_piracy": "放弃海盗行为",
    "enforce_embargo": "强制禁运",
    "daoyu_treaty_articles": "强制条约",
}

# 条款类型 → 官方自然语言模板本地化键 (diplomacy_l_simp_chinese.yml 的 *_article_short_desc)
ARTICLE_TEMPLATE_KEYS = {
    "alliance": "alliance_article_short_desc",
    "defensive_pact": "defensive_pact_article_short_desc",
    "military_assistance": "military_assistance_article_short_desc",
    "foreign_investment_rights": "foreign_investment_rights_article_short_desc",
    "trade_privilege": "trade_privilege_article_short_desc",
    "goods_transfer": "goods_transfer_article_short_desc",
    "guarantee_independence": "guarantee_independence_article_short_desc",
    "military_access": "military_access_article_short_desc",
    "transit_rights": "transit_rights_article_short_desc",
    "treaty_port": "treaty_port_article_short_desc",
    "money_transfer": "money_transfer_article_short_desc",
    "law_commitment": "law_commitment_article_short_desc",
    "support_independence": "support_independence_article_short_desc",
    "host_power_bloc_embassy": "host_power_bloc_embassy_article_short_desc",
    "no_tolls": "no_tolls_article_short_desc",
    "take_on_debt": "take_on_debt_article_short_desc",
    "state_transfer": "state_transfer_article_short_desc",
    "join_power_bloc": "join_power_bloc_article_short_desc",
    "offer_embassy": "offer_embassy_article_short_desc",
    "non_colonization_agreement": "non_colonization_agreement_article_short_desc",
    "prohibit_trade_with_global_market": "prohibit_trade_with_global_market_article_short_desc",
    "acquire_monopoly_for_company": "acquire_monopoly_for_company_article_short_desc",
    "no_tariffs": "no_tariffs_article_short_desc",
    "no_subventions": "no_subventions_article_short_desc",
    "amend_succession": "amend_succession_article_short_desc",
    "recognize_independence": "recognize_independence_article_short_desc",
    "transfer_subject": "transfer_subject_article_short_desc",
    "ship_transfer": "ship_transfer_article_short_desc",
    "toll_exemption": "toll_exemption_article_short_desc",
    "strait_access": "strait_access_article_short_desc",
    "no_strait_closure": "no_strait_closure_article_short_desc",
    "non_piracy_agreement": "non_piracy_agreement_article_short_desc",
    "abandon_piracy": "abandon_piracy_article_short_desc",
    "enforce_embargo": "enforce_embargo_article_short_desc",
}
ARTICLE_CONCEPT_MAP = {
    "defensive_pact": "concept_defensive_pact",
    "military_assistance": "concept_military_assistance",
    "foreign_investment_rights": "concept_foreign_investment",
    "trade_privilege": "concept_trade_privilege",
    "guarantee_independence": "concept_guarantee_independence",
    "treaty_port": "concept_treaty_port",
    "military_access": "concept_military_access",
}
ARTICLE_GOODS = {
    # 原版 54 商品 (官方简体中文译名, 与游戏内一致; 1.15 起含 copper)
    "ammunition": "弹药", "small_arms": "轻武器", "artillery": "火炮",
    "tanks": "坦克", "aeroplanes": "飞机", "manowars": "风帆战舰",
    "ironclads": "铁甲舰",
    "grain": "谷物", "fish": "鱼类", "fabric": "织物", "wood": "木材",
    "groceries": "加工食品", "clothes": "衣物", "furniture": "家具",
    "paper": "纸张", "services": "服务", "transportation": "运力",
    "electricity": "电力", "merchant_marine": "商船", "clippers": "帆船",
    "steamers": "蒸汽船", "silk": "丝绸", "dye": "染料", "sulfur": "硫磺",
    "coal": "煤炭", "iron": "铁", "lead": "铅", "copper": "铜", "hardwood": "硬木",
    "rubber": "橡胶", "oil": "油", "engines": "发动机", "steel": "钢",
    "glass": "玻璃", "fertilizer": "肥料", "tools": "工具",
    "explosives": "炸药", "porcelain": "瓷器", "meat": "肉类",
    "fruit": "水果", "liquor": "烈酒", "wine": "葡萄酒", "tea": "茶叶",
    "coffee": "咖啡", "sugar": "糖", "tobacco": "烟草", "opium": "鸦片",
    "automobiles": "汽车", "telephones": "电话机", "radios": "无线电",
    "luxury_clothes": "高档衣物", "luxury_furniture": "高档家具",
    "gold": "黄金", "fine_art": "艺术品",
    # mod/旧版商品 (journal mod 清单, 保留以免译名空缺)
    "livestock": "牲畜", "food": "食物", "cotton": "棉花", "wool": "羊毛",
    "cloth": "布料", "ships": "船舶",
}

_CONCEPT_ZH = None

# $concept_xxx$ 占位符兜底: 本地化缺失时保证模板仍可读
_CONCEPT_FALLBACK = {
    "concept_money": "金钱", "concept_goods": "商品", "concept_good": "商品",
    "concept_state": "州", "concept_tariffs": "关税", "concept_subventions": "补助金",
    "concept_trade_privilege": "贸易特权", "concept_trade_privileges": "贸易特权",
    "concept_military_access": "军事通行权", "concept_military_assistance": "军事援助",
    "military_assistance": "军事援助",
    "concept_world_market": "国际市场", "concept_company_monopoly": "公司垄断",
    "concept_strait": "海峡", "concept_straits": "海峡", "concept_tolls": "通行费",
    "concept_loans": "贷款", "concept_power_bloc": "势力集团", "concept_armies": "陆军",
    "concept_law": "法律", "concept_colonize": "殖民", "concept_strategic_region": "战略区域",
    "concept_ship": "舰船", "concept_treaty_port": "条约港", "concept_subject": "附庸国",
    "concept_article": "条款", "concept_treaty": "条约", "concept_alliance": "同盟",
    "concept_defensive_pact": "共同防御条约", "host_power_bloc_embassy": "东道国集团使馆",
}

def _goods_zh(key):
    """商品 key → 中文名 (硬编码表优先, 回退游戏本地化, 再回退原 key 保证非空)。"""
    zh = ARTICLE_GOODS.get(key)
    if zh:
        return zh
    try:
        return build_goods_map()["zh"].get(key, key)
    except Exception:
        return key


# ---------------------------------------------------------------------------
# 动态商品量词系统 (2026-08-24): 游戏商品数量为抽象单位 (1 单位 ≈ 基准价 1£
# 对应价值量), 模型与读者无法理解「48单位发动机」的体量。量词表
# tools/goods_measure.json 为每商品配 19 世纪中文语境量词 (谷物→石、煤炭→吨、
# 织物→匹、发动机→台、舰船→艘…) 与换算系数 per (游戏单位/量词单位);
# 未收录商品按游戏 category 兜底 (military/staple/industrial/luxury →
# 件/担/吨/箱), 完全未知维持「单位」。数量级自动分级: ≥1亿 → X.X亿,
# ≥1万 → X.X万。
# ---------------------------------------------------------------------------
_GOODS_MEASURE_PATH = os.path.join(SCRIPT_DIR, "tools", "goods_measure.json")
_GOODS_MEASURE_CACHE = None


def _goods_measure_table():
    """量词表 {key: {unit, per, dec}} + 分类兜底 (懒加载 + 缓存)。"""
    global _GOODS_MEASURE_CACHE
    if _GOODS_MEASURE_CACHE is not None:
        return _GOODS_MEASURE_CACHE
    table, fb = {}, {}
    try:
        with open(_GOODS_MEASURE_PATH, encoding="utf-8") as fp:
            d = json.load(fp)
        for k, v in (d or {}).items():
            if k.startswith("_"):
                continue
            if isinstance(v, dict):
                table[k] = v
            elif isinstance(v, str):
                table[k] = {"unit": v, "per": 1, "dec": 0}
        fb = d.get("_category_fallback") or {}
    except Exception:
        pass
    _GOODS_MEASURE_CACHE = (table, fb)
    return _GOODS_MEASURE_CACHE


def _goods_measure(key):
    """商品 key → (量词, per=每游戏单位显示单位数(乘数), dec=显示小数位,
    ppu=价格显示换算(缺省同 per), prod=生产数量放大系数(缺省 1))。

    v4 (2026): per 按史实单价重标定 (per = base×S÷目标史实单价, 纯显示常量);
    ppu 为价格显示专用换算 (如黄金: per 500 克/单位 保数量读数, ppu 12.8 千克/单位
    保 505 比索/千克 的史实金价); prod 为生产数量放大系数 (如黄金 3)。"""
    table, fb = _goods_measure_table()
    m = table.get(key)
    if m:
        per = float(m.get("per") or 1.0) or 1.0
        return (m.get("unit") or "单位",
                per,
                int(m.get("dec", 0)),
                float(m.get("ppu") or per),
                float(m.get("prod") or 1.0) or 1.0)
    try:
        cat = build_goods_map().get("cat") or {}
        c = fb.get(cat.get(key)) or {}
    except Exception:
        c = {}
    if c:
        per = float(c.get("per") or 1.0) or 1.0
        return (c.get("unit") or "单位",
                per,
                int(c.get("dec", 0)),
                float(c.get("ppu") or per),
                float(c.get("prod") or 1.0) or 1.0)
    return ("单位", 1.0, 0, 1.0, 1.0)


def _fmt_qty(x, dec):
    """数量格式: dec=0 取整 (四舍六入五成双, 银行家舍入, 与 journal 同规则),
    否则保留 dec 位小数。"""
    if dec > 0:
        return f"{x:.{dec}f}"
    return str(int(round(x)))


# 公制量纲自动升格: 显示数值过大时把基本量词升级为更大的公制单位
# (千克→吨、米→千米、克→千克、升→立方米), 避免「12.5万千克」式长串。
_UNIT_SCALE_UP = (
    ("千克", 1000.0, "吨"),
    ("米", 1000.0, "千米"),
    ("克", 1000.0, "千克"),
    ("升", 1000.0, "立方米"),
)


def _scale_up_unit(unit, v):
    """按公制升格表把 (单位, 数值) 逐级放大 (可多级: 克→千克→吨), 返回 (新单位, 新数值)。"""
    for _ in range(len(_UNIT_SCALE_UP)):
        moved = False
        for u, k, up in _UNIT_SCALE_UP:
            if unit == u and abs(v) >= k:
                unit, v = up, v / k
                moved = True
                break
        if not moved:
            break
    return unit, v


def _goods_qty_text(key, qty):
    """商品数量 → 带量词自然语言 (如「48台」「约123.4吨」「1.2万辆」)。

    换算 (v3, SI 公制): qty_display = qty_game × per (per 为每游戏单位显示单位数,
    见 tools/goods_measure.json); 公制量纲自动升格 (千克≥1000→吨、米≥1000→千米、
    克≥1000→千克、升≥1000→立方米); 数量级分级: ≥1亿 → X.X亿, ≥1万 → X.X万;
    其余按 dec 取整 (0) / 保留小数 (1)。
    周度数量 <1 时自动聚合时间粒度: 每月量 ≥1 → 「每月约X」; 年量 ≥1 →
    「每年约X」; 年量仍 <1 → 「约每N个月1/约每N年1」, 避免
    「几百贵族一周只消费0.5辆汽车」式离谱小读数 (昂贵耐用品周量天然 <1,
    属游戏 1 单位≈基准价 1£ 抽象价值的正常现象, 聚合后读数自然)。"""
    unit, per, dec, _ppu, _prod = _goods_measure(key)
    try:
        v = float(qty) * per
    except (TypeError, ValueError):
        v = 0.0
    sign = "-" if v < 0 else ""
    a = abs(v)
    unit, a = _scale_up_unit(unit, a)
    if a >= 1e8:
        return f"{sign}{a / 1e8:.1f}亿{unit}"
    if a >= 1e4:
        return f"{sign}{a / 1e4:.1f}万{unit}"
    if a >= 1:
        return f"{sign}{_fmt_qty(a, dec)}{unit}"
    if a <= 0:
        return f"{sign}0{unit}"
    # 每周不足 1: 按月/年聚合
    monthly = a * 52 / 12
    if monthly >= 1:
        return f"{sign}每月约{_fmt_qty(monthly, dec)}{unit}"
    annual = a * 52
    if annual >= 1:
        return f"{sign}每年约{_fmt_qty(annual, dec)}{unit}"
    months = 12.0 / annual  # 每 1 单位所需月数
    n = max(1, round(months))
    if n >= 24:
        return f"{sign}约每{max(1, round(n / 12))}年1{unit}"
    return f"{sign}约每{n}个月1{unit}"


def _goods_prod_text(key, qty):
    """生产/消耗数量 → 年化带量词自然语言 (「每年约2.8吨」「约每3年1千克」)。

    v4 (2026): 建筑产出/消耗的存档值为周度量, 旧版对周量≥1显示单位时输出裸数字
    (如「产出黄金约18千克」, 实际为每周, 模型误读为年度 → 18kg/年 荒谬感)。
    本函数一律显式年化: annual = qty_game × per × prod × 52 (prod 为生产放大
    系数, 如黄金 3), 并带「每年约X」时间词; 年量仍 <1 时输出「约每N年1单位」。
    公制量纲升格与 万/亿 分级同 _goods_qty_text。"""
    unit, per, dec, _ppu, prod = _goods_measure(key)
    try:
        v = float(qty) * per * prod * 52.0
    except (TypeError, ValueError):
        v = 0.0
    sign = "-" if v < 0 else ""
    a = abs(v)
    unit, a = _scale_up_unit(unit, a)
    if a >= 1e8:
        return f"{sign}每年约{a / 1e8:.1f}亿{unit}"
    if a >= 1e4:
        return f"{sign}每年约{a / 1e4:.1f}万{unit}"
    if a >= 1:
        return f"{sign}每年约{_fmt_qty(a, dec)}{unit}"
    if a <= 0:
        return f"{sign}每年0{unit}"
    n = max(1, round(1.0 / a))  # 每 1 单位所需年数
    return f"{sign}约每{max(1, n)}年1{unit}"


_QTY_PERIOD_RE = re.compile(r"约每(\d+)(年|个月)1")


def _qty_period_sentence(s, qs):
    """把固定「每周运送」句式按聚合后的时间词改写成 每年/每月/约每N个月,
    并去掉量词串里重复的时间词。
    例: 「每周向对方运送0.5辆汽车」→ qs=「每年约26辆」→ 「每年向对方运送约26辆汽车」;
        「每周向对方运送0.02辆汽车」→ qs=「约每23个月1辆」→
        「约每23个月向对方运送1辆汽车」。"""
    if not qs or "每周" not in s:
        return s
    if "每年" in qs:
        s = s.replace("每周", "每年", 1)
        return s.replace(qs, qs.replace("每年约", "约", 1), 1)
    if "每月" in qs:
        s = s.replace("每周", "每月", 1)
        return s.replace(qs, qs.replace("每月约", "约", 1), 1)
    m = _QTY_PERIOD_RE.match(qs)
    if m:
        span = f"约每{m.group(1)}{m.group(2)}"
        s = re.sub(r"每周向([^，。；]*?)运送",
                   f"{span}向\\1运送", s, count=1)
        if s != qs:
            s = s.replace(qs, qs[len(span):], 1)
    return s


_GOODS_KEY_BY_ZH = None


def _goods_key_by_zh(zh):
    """商品中文名 → key (反查, 旧数据 meta 只存中文名时用; 惰性构建)。"""
    global _GOODS_KEY_BY_ZH
    if _GOODS_KEY_BY_ZH is None:
        m = {}
        for k, v in ARTICLE_GOODS.items():
            m.setdefault(v, k)
        try:
            for k, v in (build_goods_map().get("zh") or {}).items():
                m.setdefault(v, k)
        except Exception:
            pass
        _GOODS_KEY_BY_ZH = m
    return _GOODS_KEY_BY_ZH.get(zh)

def _concept_zh():
    """加载本地化 concept_* 中文名 (游戏+已启用 mod)。"""
    global _CONCEPT_ZH
    if _CONCEPT_ZH is not None:
        return _CONCEPT_ZH
    zh = {}
    for loc_dir in _loc_dirs():
        try:
            for fn in os.listdir(loc_dir):
                if not fn.endswith(".yml"):
                    continue
                with open(os.path.join(loc_dir, fn), encoding="utf-8-sig",
                          errors="replace") as fp:
                    for line in fp:
                        m = re.match(
                            r"\s*(concept_[a-z0-9_-]+):\s*\"([^\"]+)\"\s*$", line)
                        if m and "$" not in m.group(2) and "[" not in m.group(2):
                            zh[m.group(1)] = m.group(2).strip()
        except Exception:
            pass
    _CONCEPT_ZH = zh
    return zh


def _article_concept_zh(key):
    """$concept_xxx$ → 中文名; 本地化缺失时用兜底表, 再回退原 key。"""
    zh = _concept_zh().get(key)
    if zh:
        return zh
    return _CONCEPT_FALLBACK.get(key, key)


_ARTICLE_TEMPLATE_CACHE = None


def _article_templates():
    """加载本地化 *_article_short_desc → 自然语言模板 (游戏原版+mod, 后者覆盖)。"""
    global _ARTICLE_TEMPLATE_CACHE
    if _ARTICLE_TEMPLATE_CACHE is not None:
        return _ARTICLE_TEMPLATE_CACHE
    loc = _load_loc_all()
    out = {}
    for key in ARTICLE_TEMPLATE_KEYS.values():
        v = loc.get(key)
        if v:
            out[key] = v
    _ARTICLE_TEMPLATE_CACHE = out
    return out


_ARTICLE_LOC_RE = re.compile(r"\$([A-Za-z_][A-Za-z_0-9]*)\$")


def _clean_loc_markup(s):
    """去掉本地化富文本标记 (#bold_black ... #! / @icon) 并归一空白。"""
    s = re.sub(r"#bold_black\s*", "", s)
    s = re.sub(r"#[A-Za-z_][A-Za-z_0-9]*", "", s)
    s = re.sub(r"#!", "", s)
    s = re.sub(r"@[A-Za-z_][A-Za-z_0-9]*", "", s)
    s = re.sub(r"\s+", " ", s)
    return s.strip(" \t-–—")


def _render_article_template(tmpl, fname, sname):
    """模板占位符 → 国名, $concept_xxx$ → 中文, 去标记。"""
    s = tmpl
    for ph, v in (
            ("[SOURCE_COUNTRY.GetNameNoFormatting]", fname),
            ("[TARGET_COUNTRY.GetNameNoFormatting]", sname),
            ("[SOURCE_COUNTRY.GetAdjectiveNoFormatting]", fname),
            ("[TARGET_COUNTRY.GetAdjectiveNoFormatting]", sname),
            ("[FIRST_COUNTRY.GetNameNoFormatting]", fname),
            ("[SECOND_COUNTRY.GetNameNoFormatting]", sname),
            ("[FIRST_COUNTRY.GetAdjectiveNoFormatting]", fname),
            ("[SECOND_COUNTRY.GetAdjectiveNoFormatting]", sname)):
        s = s.replace(ph, v)
    s = _ARTICLE_LOC_RE.sub(lambda m: _article_concept_zh(m.group(1)), s)
    return _clean_loc_markup(s)


def _article_zh(article_type):
    """条款类型 → 中文名; 未知类型回退原 key, 不再输出"下文略"。"""
    concept = ARTICLE_CONCEPT_MAP.get(article_type)
    if concept:
        zh = _concept_zh().get(concept)
        if zh:
            return zh
    return ARTICLE_ZH_FALLBACK.get(article_type) or article_type

def _iter_treaty_articles(data):
    """迭代 treaty_article_manager.database 的所有条款对象 (限范围)。"""
    ta = data.find(b'"treaty_article_manager"')
    if ta < 0:
        return
    ta_end = _object_end(data, data.find(b'{', ta))
    tdb = data.find(b'"database"', ta)
    j = data.find(b'{', tdb)
    _IDOBJ = re.compile(rb'"(\d+)":\{')
    while True:
        m = _IDOBJ.search(data, j, ta_end - 1)
        if not m:
            return
        ob2 = m.start() + len(m.group(0)) - 1
        raw, end = extract_json_object(data, ob2)
        if not raw:
            return
        try:
            obj = json.loads(raw)
        except Exception:
            j = end
            continue
        if isinstance(obj, dict) and obj.get("article") is not None:
            yield obj
        j = end

def _resolve_treaty_state_zh(data, sid, article_type=None):
    """条款里的州 id → 中文名 (条约港优先港口 hub 名, 其余取州域名)。"""
    try:
        sid = int(sid)
    except (TypeError, ValueError):
        return None
    sobj = _state_object(data, sid)
    if article_type == "treaty_port":
        hubs = _hub_names(sobj) if sobj else []
        for h in (hubs[1] if len(hubs) > 1 else None,
                  hubs[0] if hubs else None):
            if h:
                return h
    if sobj:
        zh = _state_naming_zh(sobj)
        if zh:
            return zh
        if sobj.get("region"):
            return _load_loc_all().get(sobj["region"]) or sobj["region"]
    rk = _state_region_key(data, sid)
    if rk:
        return _load_loc_all().get(rk) or rk
    return None


def _article_detail(a, data=None, country_names=None, index=None,
                    country_id_names=None, company_names=None,
                    ship_names=None):
    """条款附加数据 → (展示文本, 结构化信息)。
    inputs 为键值对列表(如 [{"goods": X}, {"quantity": N}]), 成对拼成"轻武器15支";
    结构化信息供渲染层拼自然语句 (如"巴西向奥地利移交27袋咖啡")。
    覆盖全部带 required_inputs 的条约条款:
      goods / quantity / law_type / state / strategic_region / text /
      company + building_type (公司垄断) / country (转让属国/禁运) / ship (移交舰船)。
    商品数量走动态量词系统 (_goods_qty_text): 量词+换算系数见 tools/goods_measure.json。"""
    inputs = (a.get("inputs") or [])
    if not inputs:
        return None, None
    goods = qty = law = state = text = sr = None
    company = bld_type = country = ship = None
    for it in inputs:
        if not isinstance(it, dict):
            continue
        if "goods" in it:
            goods = it["goods"]
        elif "quantity" in it:
            qty = it["quantity"]
        elif "law_type" in it:
            law = it["law_type"]
        elif "state" in it:
            state = it["state"]
        elif "strategic_region" in it:
            sr = it["strategic_region"]
        elif "text" in it:
            text = it["text"]
        elif "company" in it:
            company = it["company"]
        elif "building_type" in it:
            bld_type = it["building_type"]
        elif "country" in it:
            country = it["country"]
        elif "ship" in it:
            ship = it["ship"]

    def _resolve_country(cval):
        if cval is None:
            return None
        if isinstance(cval, int) or (isinstance(cval, str) and cval.lstrip("-").isdigit()):
            cid = int(cval)
            if country_id_names and cid in country_id_names:
                return country_id_names[cid]
            if index and cid in index:
                tag = (index.get(cid) or {}).get("definition")
                if tag:
                    if country_names and tag in country_names:
                        return country_names[tag]
                    return load_country_names().get(tag, tag)
            return None
        if isinstance(cval, str):
            if country_names and cval in country_names:
                return country_names[cval]
            return load_country_names().get(cval) or _load_loc_all().get(cval) or cval
        return None

    if company is not None or bld_type is not None:
        comp_zh = None
        if company is not None:
            cmap = company_names
            if cmap is None and data is not None:
                try:
                    cmap = _company_display_names_map(data)
                except Exception:
                    cmap = {}
            if isinstance(cmap, dict):
                comp_zh = cmap.get(company)
                if not comp_zh and isinstance(company, str) and company.isdigit():
                    comp_zh = cmap.get(int(company))
                if not comp_zh and isinstance(company, int):
                    comp_zh = cmap.get(str(company))
            if not comp_zh and isinstance(company, str) and not company.isdigit():
                comp_zh = _load_loc_all().get(company, company)
        bld_zh = _building_type_zh(bld_type) if bld_type else None
        meta = {
            "kind": "monopoly",
            "company": comp_zh,
            "company_id": company,
            "building": bld_zh,
            "building_key": bld_type,
        }
        if comp_zh and bld_zh:
            return f"{comp_zh}垄断{bld_zh}", meta
        if bld_zh:
            return f"垄断{bld_zh}", meta
        if comp_zh:
            return comp_zh, meta
        return None, meta

    if ship is not None:
        ship_zh = None
        if isinstance(ship_names, dict):
            ship_zh = ship_names.get(ship) or ship_names.get(str(ship))
        elif data is not None:
            ship_zh = _ship_display_name(data, ship)
        if not ship_zh and isinstance(ship, str) and not ship.isdigit():
            ship_zh = _load_loc_all().get(ship, ship)
        meta = {"kind": "ship", "ship": ship_zh, "ship_id": ship}
        return ship_zh, meta

    if goods is not None:
        gz = _goods_zh(goods)
        meta = {"kind": "goods", "goods": gz, "quantity": qty, "key": goods}
        if country is not None:
            ctry_zh = _resolve_country(country)
            meta["country"] = ctry_zh
            meta["country_key"] = country
        if qty is not None:
            return f"{gz}{_goods_qty_text(goods, qty)}", meta
        return gz, meta

    if country is not None:
        subj_zh = _resolve_country(country)
        meta = {"kind": "subject", "country": subj_zh, "country_key": country}
        return subj_zh, meta

    if sr is not None:
        # 非殖民化协议条款: 存档 inputs 为 {"strategic_region": "region_great_plains"},
        # 查本地化得「大平原」; 解析不了回退去除前缀的键名, 再不济「战略区域」。
        sr_zh = _load_loc_all().get(sr)
        if not sr_zh:
            sr_zh = re.sub(r"^region_", "", str(sr)).replace("_", "")
        if not sr_zh or sr_zh == str(sr):
            sr_zh = "战略区域"
        return sr_zh, {"kind": "strategic_region", "region": sr_zh,
                       "region_key": sr}
    if text is not None:
        return text, {"kind": "free_text", "text": text}
    if law is not None:
        law_zh = _load_loc_all().get(law, law.replace("law_", ""))
        return f"施行法律{law_zh}", {"kind": "law", "law": law_zh, "law_key": law}
    if state is not None:
        art_type = a.get("article")
        if isinstance(state, str) and not state.lstrip("-").isdigit():
            state_zh = _load_loc_all().get(state, state.replace("STATE_", ""))
        elif data is not None:
            state_zh = _resolve_treaty_state_zh(data, state, art_type) or str(state)
        else:
            state_zh = str(state)
        detail_str = state_zh if art_type == "treaty_port" else f"州{state_zh}"
        return detail_str, {"kind": "state", "state": state_zh, "state_key": state}
    if qty is not None:
        return f"{qty}单位", {"kind": "quantity", "quantity": qty}
    return None, None


def _article_natural(article_type, fname, sname, meta, f_tag=None, t_tag=None):
    """条款 → 一句自然语言描述 (方向=source→target, 均为中文国名)。
    优先用游戏官方 *_article_short_desc 模板填国名/商品/数量/州/法律;
    无法识别时兜底为"{from}对{to}实施{条款名}", 保证永不出现"下文略"。
    金额类条款 (money_transfer) 的币种一律按付款方国家 TAG 取 (2026-08-27:
    中文国名不稳定, 合并政体/改名后查不到会静默回退英镑)。"""
    fname = fname or "？"
    sname = sname or "？"
    if article_type == "free_text":
        return None
    if article_type == "daoyu_treaty_articles":
        # 刀鱼作弊条款: 含义为"强制对方接受该条约"
        return f"{fname}强制{sname}接受该条约"
    meta = meta or {}
    kind = meta.get("kind")
    if article_type == "acquire_monopoly_for_company":
        comp = meta.get("company")
        bld = meta.get("building")
        if comp and bld:
            return f"{fname}授予{sname}所属{comp}在本国经营{bld}的垄断权"
        if bld:
            return f"{fname}授予{sname}公司在本国经营{bld}的垄断权"
        if comp:
            return f"{fname}授予{sname}所属{comp}在本国的垄断权"
    if article_type == "transfer_subject":
        subj = meta.get("country")
        if subj:
            return f"{fname}将属国{subj}转让给{sname}"
    if article_type == "ship_transfer":
        ship = meta.get("ship")
        if ship:
            return f"{fname}将「{ship}」号舰船移交给{sname}"
        return f"{fname}将一艘舰船移交给{sname}"
    if article_type == "enforce_embargo":
        ctry = meta.get("country")
        gz = meta.get("goods")
        if ctry and gz:
            return f"{fname}对{ctry}实施{gz}禁运"
        if ctry:
            return f"{fname}对{ctry}实施禁运"
        if gz:
            return f"{fname}实施{gz}禁运"
    if article_type == "non_colonization_agreement" and kind == "strategic_region":
        # 非殖民化协议: 模板占位 $concept_strategic_region$ 填区域名 (如「大平原」),
        # 避免通用词「战略区域」丢失具体区域。
        region = meta.get("region") or "战略区域"
        tmpl = _article_templates().get(ARTICLE_TEMPLATE_KEYS.get(article_type))
        if tmpl:
            return _render_article_template(
                tmpl.replace("$concept_strategic_region$", region), fname, sname)
        return f"{fname}同意不在{region}进行殖民"
    if article_type == "money_transfer" and kind == "quantity":
        # 游戏内实际逻辑: 每周转移固定数额, 币种按付款方国家 TAG 取
        # (汇率换算由渲染层 render_diplo 按当年汇率完成)
        qty = meta.get("quantity")
        if qty is not None:
            qty_txt = ("%g" % qty) if isinstance(qty, float) else str(qty)
            return (f"{fname}每周向{sname}转移{qty_txt}"
                    f"{currency_unit(tag=f_tag)}")
    tmpl_key = ARTICLE_TEMPLATE_KEYS.get(article_type)
    tmpl = _article_templates().get(tmpl_key) if tmpl_key else None
    if tmpl:
        s = tmpl
        if kind == "goods":
            gz = meta.get("goods") or "货物"
            if article_type == "goods_transfer":
                qty = meta.get("quantity")
                if qty is not None:
                    # 动态量词: 48单位发动机 → 48台发动机 (key 优先, 旧数据按中文名反查)
                    gk = meta.get("key") or _goods_key_by_zh(gz)
                    qs = _goods_qty_text(gk or gz, qty)
                    s = s.replace("$concept_goods$", f"{qs}{gz}")
                    # 每周数量 <1 已按月/年聚合 (如「约每年26辆」), 同步改写固定句式
                    s = _qty_period_sentence(s, qs)
                else:
                    s = s.replace("$concept_goods$", gz)
            elif article_type in ("no_tariffs", "no_subventions",
                                  "prohibit_trade_with_global_market"):
                s = s.replace("$concept_good$", gz)
        elif kind == "state" and article_type == "treaty_port":
            st = meta.get("state") or "该州"
            s = s.replace("$concept_treaty_port$", f"{st}（条约港）")
        elif kind == "state" and article_type == "state_transfer":
            s = s.replace("将一个$concept_state$", f"将{meta.get('state') or '一个州'}")
        elif kind == "law" and article_type == "law_commitment":
            lw = meta.get("law") or "该法律"
            s = s.replace("$concept_law$", f"{lw}法律")
        return _render_article_template(s, fname, sname)
    if kind == "state" and article_type == "state_transfer":
        return f"{fname}将{meta.get('state') or '该州'}转让给{sname}"
    zh = ARTICLE_ZH_FALLBACK.get(article_type) or article_type
    return f"{fname}对{sname}实施{zh}"


def _region_hub_names(data):
    """扫描 states.database → {州域key: [hub名×5]} (city/port/farm/mine/wood 顺序)。
    同一州域多个州对象时, 优先 hub 名非空者, 同况取较小州 id (确定性)。"""
    out = {}
    sd = data.find(b'"states":{"database"')
    if sd < 0:
        return out
    db = data.find(b'"database"', sd)
    sob = data.find(b'{', db)
    so_end = _object_end(data, sob)
    _IDOBJ = re.compile(rb'"(\d+)":\{')
    j = sob
    while True:
        m = _IDOBJ.search(data, j, so_end - 1)
        if not m:
            break
        sid = int(m.group(1))
        ob2 = m.start() + len(m.group(0)) - 1
        raw, end = extract_json_object(data, ob2)
        if not raw:
            break
        try:
            obj = json.loads(raw)
        except Exception:
            j = end
            continue
        if isinstance(obj, dict) and isinstance(obj.get("region"), str):
            rk = obj["region"]
            names = _hub_names(obj)
            cur = out.get(rk)
            if cur is None:
                out[rk] = [sid, names]
            else:
                cur_sid, cur_names = cur
                cur_ok = any(n for n in cur_names)
                new_ok = any(n for n in names)
                if new_ok and (not cur_ok or sid < cur_sid):
                    out[rk] = [sid, names]
        j = end
    return {rk: names for rk, (_sid, names) in out.items()}


def _signing_location(region_hubs, region, hub):
    """$SIGNING_LOCATION$ → 签约地中文名; 解析不了返回 None。
    优先该州域对应 hub 名 (玩家改名/本地化), 回退州域名 (如 莫斯科)。"""
    if not region:
        return None
    idx = HUB_ORDER.index(hub) if hub in HUB_ORDER else 0
    names = (region_hubs or {}).get(region) or []
    if idx < len(names) and names[idx]:
        loc = names[idx]
        # 个别 hub 名是未解析的本地化键 (如 HUB_NAME_STATE_X_city_southern_bantu), 跳过
        if not loc.startswith(("HUB_NAME_", "STATE_")) \
                and not re.fullmatch(r"[A-Z][A-Z0-9_]*", loc):
            return loc
    return _load_loc_all().get(region)


def _render_treaty_name(data, treaty_obj, fname, sname, get_region_hubs):
    """条约 name 对象 → 中文名 (无则 None)。
    custom 字面直出; scripted/dynamic 查本地化并渲染占位符:
      $SIGNING_LOCATION$ (签约地) / $SIGNING_MONTH$ (签约月)
      [FIRST/SECOND_COUNTRY.GetName/GetAdjectiveNoFormatting] (缔约方中文名)
      [FIRST_COUNTRY.GetRuler.GetPrimaryRoleTitle] (略去)
    地点名每次熔化时按当时州 hub 数据现读, 不做跨存档定格。"""
    nm = treaty_obj.get("name") or {}
    cust = (nm.get("custom") or {}).get("custom_name")
    if cust:
        return cust
    dyn = nm.get("dynamic") or {}
    key = ((nm.get("scripted") or {}).get("scripted_name")
           or dyn.get("dynamic_name") or "")
    if not key:
        return None
    zh = _load_treaty_names().get(key, "")
    if not zh:
        return None
    ctx = dyn.get("context") or {}
    if "$SIGNING_LOCATION$" in zh:
        region_hubs = get_region_hubs()
        loc = _signing_location(region_hubs, ctx.get("region"), ctx.get("hub"))
        if not loc:
            return None
        zh = zh.replace("$SIGNING_LOCATION$", loc)
    if "$SIGNING_MONTH$" in zh:
        parts = str(ctx.get("date", "")).split(".")
        if len(parts) > 1 and parts[1].isdigit():
            zh = zh.replace("$SIGNING_MONTH$", f"{int(parts[1])}月")
        else:
            zh = zh.replace("$SIGNING_MONTH$", "")
    for ph, v in (
            ("[FIRST_COUNTRY.GetNameNoFormatting]", fname),
            ("[SECOND_COUNTRY.GetNameNoFormatting]", sname),
            ("[FIRST_COUNTRY.GetAdjectiveNoFormatting]", fname),
            ("[SECOND_COUNTRY.GetAdjectiveNoFormatting]", sname),
            ("[FIRST_COUNTRY.GetRuler.GetPrimaryRoleTitle]", ""),
            ("[SECOND_COUNTRY.GetRuler.GetPrimaryRoleTitle]", "")):
        zh = zh.replace(ph, v)
    zh = zh.replace("\u2011", "-").strip(" \t-‐")
    if not zh or "$" in zh or "[" in zh or "]" in zh:
        return None
    return zh


def _extract_treaties(data, names, index=None, gp_ids=None, player_id=None):
    """从 treaty_manager.database 提取**与玩家有关**的条约及条款内容。
    返回 [{id, name(中文), first_name, second_name, date,
           articles:[{zh, from, to, detail, meta, natural(自然语言句)}]}]。
    name 由 custom/scripted/dynamic 渲染; 地点类条约 (如"莫斯科公约") 按当时州 hub
    数据现读, 国名/城市名随存档变化不跨存档定格。
    只保留玩家参与(任一方是玩家)的条约; 其余世界条约(中葡/日荷等)不输出。
    条款来自 treaty_article_manager (article类型 + source/target方向 + goods_transfer 等数据)。"""
    if index is None or gp_ids is None:
        index, gp_ids, _ = _build_indexes(data)
    treaties = []
    # 州域→hub名 映射: 仅在遇到 $SIGNING_LOCATION$ 模板时惰性构建一次
    _region_hubs = {}
    _hubs_loaded = [False]

    def get_region_hubs():
        if not _hubs_loaded[0]:
            _region_hubs.update(_region_hub_names(data))
            _hubs_loaded[0] = True
        return _region_hubs

    def resolve_state_zh(sid, article_type):
        """条款里的州 id → 中文名。

        条约港优先取该州港口 hub 名 (游戏内条约港即显示港口名, 如 STATE_LARISTAN
        的「伦格港」), 回退城市 hub 名; 其余条款取州域名。数字 id 一律解析,
        不再把「805」这类裸 id 漏进正文。"""
        try:
            sid = int(sid)
        except (TypeError, ValueError):
            return None
        sobj = _state_object(data, sid)
        if article_type == "treaty_port":
            hubs = _hub_names(sobj) if sobj else []
            for h in (hubs[1] if len(hubs) > 1 else None,
                      hubs[0] if hubs else None):
                if h:
                    return h
        # 州显示名: 动态命名 (naming_data.localized_name) 优先, 回退州域静态名
        if sobj:
            zh = _state_naming_zh(sobj)
            if zh:
                return zh
            if sobj.get("region"):
                return _load_loc_all().get(sobj["region"]) or sobj["region"]
        rk = _state_region_key(data, sid)
        if rk:
            return _load_loc_all().get(rk) or rk
        return None

    tm = data.find(b'"treaty_manager"')
    if tm < 0:
        return treaties
    tm_end = _object_end(data, data.find(b'{', tm))
    tdb = data.find(b'"database"', tm)
    j = data.find(b'{', tdb)
    _IDOBJ = re.compile(rb'"(\d+)":\{')
    # 先收集玩家条约 id
    player_tids = set()
    while True:
        m = _IDOBJ.search(data, j, tm_end - 1)
        if not m:
            break
        ob2 = m.start() + len(m.group(0)) - 1
        raw, end = extract_json_object(data, ob2)
        if not raw:
            break
        try:
            obj = json.loads(raw)
        except Exception:
            j = end
            continue
        if isinstance(obj, dict) and "first_country" in obj:
            f, s = obj.get("first_country"), obj.get("second_country")
            if player_id is not None and player_id in (f, s):
                player_tids.add(int(m.group(1)))
        j = end
    if not player_tids:
        return treaties
    # 收集条款: treaty_id → [articles]
    tarticles = {}
    for a in _iter_treaty_articles(data):
        tid = a.get("treaty")
        if tid in player_tids:
            tarticles.setdefault(tid, []).append(a)
    # 第二次遍历提取玩家条约
    j = data.find(b'{', tdb)
    while True:
        m = _IDOBJ.search(data, j, tm_end - 1)
        if not m:
            break
        ob2 = m.start() + len(m.group(0)) - 1
        raw, end = extract_json_object(data, ob2)
        if not raw:
            break
        try:
            obj = json.loads(raw)
        except Exception:
            j = end
            continue
        if not isinstance(obj, dict) or "first_country" not in obj:
            j = end
            continue
        f, s = obj.get("first_country"), obj.get("second_country")
        if player_id is None or player_id not in (f, s):
            j = end
            continue
        # 草拟条约 (未进入生效期, 如谈判遗留/draft_treaties) 一律不输出,
        # 避免模型把未生效条约当成真实条约报道。
        if not obj.get("entered_into_force_on"):
            j = end
            continue
        fname = names.get((index.get(f) or {}).get("definition"),
                          (index.get(f) or {}).get("definition") or str(f))
        sname = names.get((index.get(s) or {}).get("definition"),
                          (index.get(s) or {}).get("definition") or str(s))
        tname = _render_treaty_name(data, obj, fname, sname, get_region_hubs)
        raw_date = obj.get("entered_into_force_on", "")
        date = _v3_num_date(raw_date) if isinstance(raw_date, (int, float)) else str(raw_date)
        tid = int(m.group(1))
        articles = []
        for a in tarticles.get(tid, []):
            article_type = a.get("article")
            azh = _article_zh(article_type)
            src = a.get("source_country")
            tgt = a.get("target_country")
            detail, meta = _article_detail(
                a, data=data, country_names=names, index=index)
            # 数字州 id 条款: 兜底解析 (已在 _article_detail 中优先走 _resolve_treaty_state_zh)
            if meta and meta.get("kind") == "state":
                sk = meta.get("state_key")
                if isinstance(sk, (int, str)) and str(sk).lstrip("-").isdigit() and str(meta.get("state")) == str(sk):
                    zh = resolve_state_zh(sk, article_type)
                    if zh:
                        meta = dict(meta, state=zh)
                        detail = (zh if article_type == "treaty_port"
                                  else f"州{zh}")
            # Bilateral articles (defensive pacts, alliances) store the "none"
            # sentinel for both endpoints; fall back to the two treaty parties
            # so the renderer never sees a directionless article.
            if (not src or src == 4294967295) and (not tgt or tgt == 4294967295):
                src, tgt = f, s
            f_a = (names.get((index.get(src) or {}).get("definition"), str(src))
                   if src and src != 4294967295 else None)
            t_a = (names.get((index.get(tgt) or {}).get("definition"), str(tgt))
                   if tgt and tgt != 4294967295 else None)
            f_tag = ((index.get(src) or {}).get("definition")
                     if src and src != 4294967295 else None)
            t_tag = ((index.get(tgt) or {}).get("definition")
                     if tgt and tgt != 4294967295 else None)
            articles.append({
                "article": article_type,
                "zh": azh,
                "from": f_a,
                "to": t_a,
                "from_tag": f_tag,
                "to_tag": t_tag,
                "detail": detail,
                "meta": meta,
                "natural": _article_natural(article_type, f_a, t_a, meta,
                                            f_tag=f_tag, t_tag=t_tag),
            })
        treaties.append({
            "id": str(tid),
            "name": tname or f"{fname}与{sname}之条约",
            "first_name": fname, "second_name": sname,
            "date": date,
            "articles": articles,
        })
        j = end
    return treaties


def _pact_country_name(cid, names, index, id_names=None):
    """pact 中国家 id → 中文名 (优先按 cid 查 id_names, 再经 definition 查本地化,
    对缺失的动态国/裸 TAG 走安全兜底)。"""
    if isinstance(id_names, dict) and cid in id_names and id_names[cid]:
        return id_names[cid]
    entry = index.get(cid) or {}
    tag = entry.get("definition")
    if tag and not re.fullmatch(r"D\d{2}", tag):
        nm = names.get(tag)
        if nm:
            return nm
    return _fallback_country_name(tag, cid)


def _extract_pacts(data, player_id, names, index=None, id_names=None):
    """从 pacts.database 一次性提取与玩家相关的全部 pact (任一方是玩家)。
    返回 [{action, first, second, first_name, second_name, start_date}],
    first=发起方/宗主, second=对象/附庸 (与存档 targets 字段一致)。"""
    pacts = []
    if not player_id:
        return pacts
    if index is None:
        index, _, _ = _build_indexes(data)
    if id_names is None:
        id_names = build_country_id_names(data, index)
    for pact in _iter_pacts(data):
        tg = pact.get("targets") or {}
        f, s = tg.get("first"), tg.get("second")
        if f != player_id and s != player_id:
            continue
        if f is None or s is None:
            continue
        pacts.append({
            "action": pact.get("action"),
            "first": f, "second": s,
            "first_name": _pact_country_name(f, names, index, id_names=id_names),
            "second_name": _pact_country_name(s, names, index, id_names=id_names),
            "start_date": pact.get("start_date"),
        })
    return pacts


def _extract_subjects(data, player_id, names, index=None, pacts=None):
    """从 pacts.database 提取玩家的附庸国 (first=宗主, second=附庸)。
    返回 [{name, type, country_id}]。pacts 为 _extract_pacts 的结果时可复用, 避免重复扫描。"""
    subs = []
    if not player_id:
        return subs
    if index is None:
        index, _, _ = _build_indexes(data)
    for pact in (pacts if pacts is not None else _extract_pacts(data, player_id, names, index)):
        act = pact.get("action")
        if act not in SUBJECT_ACTIONS or pact.get("first") != player_id:
            continue
        sub_id = pact.get("second")
        if sub_id is None:
            continue
        subs.append({"name": pact.get("second_name") or str(sub_id),
                     "type": act, "country_id": sub_id})
    return subs


def _extract_rivals(data, player_id, names, index=None, pacts=None):
    """从 pacts.database 提取玩家的宿敌 (rivalry pact, 任一方是玩家)。
    返回 [{name, definition, country_id}]，按 pact 出现顺序去重。
    pacts 为 _extract_pacts 的结果时可复用, 避免重复扫描。"""
    rivals = []
    if not player_id:
        return rivals
    if index is None:
        index, _, _ = _build_indexes(data)
    seen = set()
    for pact in (pacts if pacts is not None else _extract_pacts(data, player_id, names, index)):
        if pact.get("action") != "rivalry":
            continue
        f, s = pact.get("first"), pact.get("second")
        other = s if f == player_id else f
        if other in seen or other is None:
            continue
        seen.add(other)
        entry = index.get(other) or {}
        tag = entry.get("definition")
        rivals.append({
            "name": pact.get("second_name" if f == player_id else "first_name")
                    or str(other),
            "definition": tag,
            "country_id": other,
        })
    return rivals


def _ig_approval_band(approval):
    """利益集团对政府的支持度档位 (游戏官方中文名)。
    阈值同 common/defines/00_defines.txt: <=-10 愤怒, <=-5 不满, <5 中立,
    >=5 满意, >=10 忠诚。存档 approval_state 在中立时不写, 故一律按数值推算。"""
    if not isinstance(approval, (int, float)):
        return None
    if approval <= -10:
        return "愤怒"
    if approval <= -5:
        return "不满"
    if approval < 5:
        return "中立"
    if approval < 10:
        return "满意"
    return "忠诚"


# ---------------------------------------------------------------------------
# 政党解析 (问题11): 存档不持久化政党名, 党派由 common/parties/*.txt 模板生成。
# 存档 interest_groups 带 party 字段 (党 id), parties 结构给出各国党派块
# (potential 列表), 块内索引 → 12 型模板 (按文件名字母序) → parties_l_*.yml 中文名。
# 实测: 墨西哥一党制唯一党 (块内索引0) = agrarian_party = 农业党, 与游戏内一致;
# 大不列颠 (1836) active=[3,5,6,11] = 保守/自由贸易/自由/社民, 亦自洽。
# ---------------------------------------------------------------------------
_PARTY_TEMPLATE_ORDER = (
    "agrarian_party", "anarchist_party", "communist_party", "conservative_party",
    "fascist_party", "free_trade_party", "liberal_party", "military_party",
    "radical_party", "religious_party", "revolutionary_party",
    "social_democrats_party",
)
# 1.15 将第 12 个模板 social_democrats_party 改名为 socialist_party, 索引不变。
_PARTY_TEMPLATE_ORDER_115 = (
    "agrarian_party", "anarchist_party", "communist_party", "conservative_party",
    "fascist_party", "free_trade_party", "liberal_party", "military_party",
    "radical_party", "religious_party", "revolutionary_party",
    "socialist_party",
)
_PARTY_ORDER_CACHE = {"key": None, "order": None}


def _party_template_order(melted):
    """按存档版本选择政党模板名: 1.15 起第 12 党为 socialist_party。"""
    key = (id(melted), len(melted)) if melted is not None else None
    if _PARTY_ORDER_CACHE.get("key") == key:
        return _PARTY_ORDER_CACHE["order"]
    ver = (str((_parse_meta(melted) or {}).get("version") or "")
           if melted is not None else "")
    m = re.match(r"(\d+)\.(\d+)", ver)
    order = (_PARTY_TEMPLATE_ORDER_115
             if m and (int(m.group(1)), int(m.group(2))) >= (1, 15)
             else _PARTY_TEMPLATE_ORDER)
    _PARTY_ORDER_CACHE["key"] = key
    _PARTY_ORDER_CACHE["order"] = order
    return order

_PARTIES_CACHE = {"key": None, "obj": None}  # id(data) -> 解析后的 parties 对象


def _parties_object(melted):
    """存档 "parties" 结构 → {"countries": [{country, potential, active, ...}]}。"""
    if not melted:
        return None
    key = (id(melted), len(melted))
    if _PARTIES_CACHE.get("key") == key:
        return _PARTIES_CACHE["obj"]
    obj = None
    try:
        idx = melted.find(b'"parties"')
        if idx >= 0:
            brace = melted.find(b'{', idx)
            if brace >= 0:
                raw, _end = extract_json_object(melted, brace)
                if raw:
                    obj = json.loads(raw)
    except Exception:
        obj = None
    _PARTIES_CACHE["key"] = key
    _PARTIES_CACHE["obj"] = obj
    return obj


def _party_template_map(melted):
    """parties 结构 → {party_id: 模板 key} (全国家, 按国家块内索引映射)。"""
    out = {}
    order = _party_template_order(melted)
    obj = _parties_object(melted) or {}
    for c in obj.get("countries") or []:
        pot = c.get("potential") or []
        for i, pid in enumerate(pot):
            if i < len(order):
                out[int(pid)] = order[i]
    return out


_PARTY_NAME_FALLBACK = {
    "radical_party": "激进党",
    "revolutionary_party": "革命党",
}

_PARTY_BRANCH_CACHE = None
_PARTY_COUNTRY_CACHE = {}
_PARTY_CONTEXT_CACHE = {}


def _pdx_tokens(text):
    """Paradox 脚本 → token 列表 (忽略注释; 保留 ?= / >= / <= / !=)。"""
    text = re.sub(r"#[^\n]*", "", text)
    return re.findall(r'"[^"]*"|\?=|>=|<=|!=|[{}<>=]|[^\s{}=<>!]+', text)


def _pdx_parse_block(tokens, pos):
    """递归解析 `key = value` 列表; 返回 ([(key, op, value|list)], 新位置)。"""
    items = []
    while pos < len(tokens):
        tok = tokens[pos]
        if tok == "}":
            return items, pos + 1
        if tok in ("{", "="):
            pos += 1
            continue
        key = tok
        pos += 1
        if pos < len(tokens) and tokens[pos] in ("=", "?=", ">", ">=", "<", "<=", "!="):
            op = tokens[pos]
            pos += 1
            if pos < len(tokens) and tokens[pos] == "{":
                val, pos = _pdx_parse_block(tokens, pos + 1)
            else:
                val = tokens[pos] if pos < len(tokens) else None
                pos += 1
            items.append((key, op, val))
        else:
            items.append((key, None, None))
    return items, pos


def _pdx_parse(text):
    items, _ = _pdx_parse_block(_pdx_tokens(text), 0)
    return items


def _party_or_value(items, ctx):
    vals = [_party_eval_one(k, op, v, ctx) for k, op, v in items]
    if any(v is True for v in vals):
        return True
    if any(v is None for v in vals):
        return None
    return False


def _party_and_value(items, ctx):
    vals = [_party_eval_one(k, op, v, ctx) for k, op, v in items]
    if any(v is False for v in vals):
        return False
    if any(v is None for v in vals):
        return None
    return True


def _party_date_tuple(value):
    try:
        return tuple(int(x) for x in str(value).strip('"').split(".")[:3])
    except Exception:
        return None


def _party_eval_one(key, op, value, ctx):
    """三值求值: True/False/None(条件未建模)。未知一律 None, 由调用方跳过分支。"""
    if op == "=" and isinstance(value, list):
        if key == "OR":
            return _party_or_value(value, ctx)
        if key == "AND":
            return _party_and_value(value, ctx)
        if key == "NOT":
            r = _party_and_value(value, ctx)
            return None if r is None else (not r)
        if key == "NOR":
            r = _party_or_value(value, ctx)
            return None if r is None else (not r)
        if key == "NAND":
            r = _party_and_value(value, ctx)
            return None if r is None else (not r)
    if key == "always":
        return str(value).lower() == "yes"
    if key.startswith("c:") and op in ("=", "?="):
        return key[2:].upper() == (ctx.get("tag") or "").upper()
    raw = str(value or "").strip('"')
    if key == "country_has_primary_culture":
        culture = raw.split(":", 1)[1] if ":" in raw else raw
        return culture in ctx["cultures"] if ctx.get("cultures") is not None else None
    if key == "country_has_state_religion":
        religion = raw.split(":", 1)[1] if ":" in raw else raw
        return religion == ctx.get("religion")
    if key in ("has_law", "has_law_or_variant"):
        law = raw.split(":", 1)[1] if ":" in raw else raw
        return law in ctx.get("laws", set())
    if key == "has_global_variable":
        gv = ctx.get("global_vars")
        return (raw in gv) if gv is not None else None
    if key == "has_variable":
        cv = ctx.get("vars")
        return (raw in cv) if cv is not None else None
    if key == "has_technology_researched":
        techs = ctx.get("techs")
        if techs is None:
            return None
        tech = raw.split(":", 1)[1] if ":" in raw else raw
        return tech in techs
    if key == "game_date":
        other = _party_date_tuple(raw)
        cur = ctx.get("date")
        if not other or not cur:
            return None
        if op == ">":
            return cur > other
        if op == ">=":
            return cur >= other
        if op == "<":
            return cur < other
        if op == "<=":
            return cur <= other
        if op == "=":
            return cur == other
    return None


def _party_triggered_branches(tmpl):
    """解析模板的 name.first_valid.triggered_desc → [(desc, trigger_ast)]。
    同一模板在 mod 中覆盖原版时, 后扫描到的文件整体覆盖前一份。"""
    global _PARTY_BRANCH_CACHE
    if _PARTY_BRANCH_CACHE is None:
        _PARTY_BRANCH_CACHE = {}
    if tmpl in _PARTY_BRANCH_CACHE:
        return _PARTY_BRANCH_CACHE[tmpl]
    branches = []
    for d in _game_dirs(PARTIES_DIR, "common/parties"):
        path = os.path.join(d, tmpl + ".txt")
        if not d or not os.path.isfile(path):
            continue
        try:
            with open(path, encoding="utf-8-sig", errors="replace") as fp:
                text = fp.read()
        except Exception:
            continue
        body = _gov_block_body(text, tmpl)
        name_body = _gov_block_body(body, "name") if body else None
        first = _gov_block_body(name_body, "first_valid") if name_body else None
        if not first:
            continue
        branches = []
        pos = 0
        while True:
            m = re.search(r"\btriggered_desc\s*=\s*\{", first[pos:])
            if not m:
                break
            brace = pos + m.end() - 1
            end = _matching_brace(first, brace)
            block = first[brace + 1:end]
            dm = re.search(r"\bdesc\s*=\s*([A-Za-z0-9_]+)", block)
            tm = re.search(r"\btrigger\s*=\s*\{", block)
            if dm and tm:
                tb = _matching_brace(block, tm.end() - 1)
                branches.append((dm.group(1), _pdx_parse(block[tm.end():tb])))
            pos = end + 1
    _PARTY_BRANCH_CACHE[tmpl] = branches
    return branches


def _party_country_id(party_id, melted):
    """党 id → 所属国家 id (由 parties.countries 的 potential/active 反查)。"""
    pid = int(party_id)
    key = (id(melted), len(melted), pid)
    if key in _PARTY_COUNTRY_CACHE:
        return _PARTY_COUNTRY_CACHE[key]
    cid = None
    for c in (_parties_object(melted) or {}).get("countries") or []:
        pot = c.get("potential") or []
        act = c.get("active") or []
        if pid in pot or pid in act or c.get("only_legal_party") == pid:
            cid = c.get("country")
            break
    _PARTY_COUNTRY_CACHE[key] = cid
    return cid


_GLOBAL_VARS_CACHE = {"key": None, "vars": None}


def _extract_variable_flags(var_obj):
    """从存档 variables 对象 (顶层或国家内) 提取所有 flag 名集合。"""
    out = set()
    if not isinstance(var_obj, dict):
        return out
    for item in var_obj.get("data") or []:
        if isinstance(item, dict):
            flag = item.get("flag")
            if isinstance(flag, str) and flag:
                out.add(flag)
    return out


def _global_variables(melted):
    """提取存档顶层 variables.data 的全部全局 flag 集合 (缓存)。"""
    if not melted:
        return set()
    key = (id(melted), len(melted))
    if _GLOBAL_VARS_CACHE.get("key") == key:
        return _GLOBAL_VARS_CACHE["vars"]
    out = set()
    try:
        idx = melted.find(b'"variables":{', 0, 524288)
        if idx != -1:
            brace = melted.find(b"{", idx)
            raw, _ = extract_json_object(melted, brace)
            if raw:
                out = _extract_variable_flags(json.loads(raw))
    except Exception:
        out = set()
    _GLOBAL_VARS_CACHE["key"] = key
    _GLOBAL_VARS_CACHE["vars"] = out
    return out


def _party_context(melted, country_id):
    """政党求值上下文: 国家 TAG / 主流文化键 / 国教 / 现行法律 / 变量 / 科技 / 游戏日期。"""
    key = (id(melted), len(melted), country_id)
    if key in _PARTY_CONTEXT_CACHE:
        return _PARTY_CONTEXT_CACHE[key]
    obj = _find_country_by_id(melted, country_id) or {}
    cultures = set()
    for cid in obj.get("cultures") or []:
        ck = culture_id_to_key(cid)
        if ck:
            cultures.add(ck)
    try:
        laws = set(query_laws(melted, country_id))
    except Exception:
        laws = set()
    try:
        techs = set(_country_technologies(melted, country_id))
    except Exception:
        techs = set()
    ctx = {
        "tag": obj.get("definition") or "",
        "cultures": cultures,
        "religion": obj.get("religion"),
        "laws": laws,
        "global_vars": _global_variables(melted),
        "vars": _extract_variable_flags(obj.get("variables")),
        "techs": techs,
        "date": _party_date_tuple((_parse_meta(melted) or {}).get("game_date")),
    }
    _PARTY_CONTEXT_CACHE[key] = ctx
    return ctx


def _party_resolve_desc(tmpl, party_id, melted):
    """按 first_valid 顺序找第一个确定为真的分支; 未建模条件一律跳过。"""
    branches = _party_triggered_branches(tmpl)
    if not branches:
        return None
    cid = _party_country_id(party_id, melted)
    if cid is None:
        return None
    ctx = _party_context(melted, cid)
    for desc, ast in branches:
        if _party_and_value(ast, ctx) is True:
            return desc
    return None


def _party_name_zh(party_id, melted, loc=None):
    """党 id → 中文名: 先按国家上下文求值 triggered_desc, 再回退模板兜底名。"""
    if party_id is None:
        return None
    tmpl = _party_template_map(melted).get(int(party_id))
    if not tmpl:
        return None
    loc = _load_loc_all() if loc is None else loc
    desc = _party_resolve_desc(tmpl, party_id, melted)
    if desc and loc.get(desc):
        return loc[desc]
    key = "party_" + tmpl[: -len("_party")]
    return loc.get(key) or _PARTY_NAME_FALLBACK.get(tmpl) or None


def _player_legal_party_name(melted, country_id, loc=None):
    """玩家国唯一/首选合法政党中文名 (一党制用); 解析不到返回 None。"""
    obj = _parties_object(melted) or {}
    for c in obj.get("countries") or []:
        if c.get("country") != country_id:
            continue
        pid = None
        if isinstance(c.get("only_legal_party"), int):
            pid = c["only_legal_party"]
        elif c.get("active"):
            pid = c["active"][0]
        if pid is not None:
            return _party_name_zh(pid, melted, loc)
    return None


_ELECTION_CACHE = {"key": None, "obj": None}  # id(data) -> 解析后的选举库


def _election_object(melted):
    """存档 election_manager.database → {条目键: 国家选举块}。"""
    if not melted:
        return None
    key = (id(melted), len(melted))
    if _ELECTION_CACHE.get("key") == key:
        return _ELECTION_CACHE["obj"]
    obj = None
    try:
        idx = melted.find(b'"election_manager"')
        if idx >= 0:
            dbpos = melted.find(b'"database"', idx)
            brace = melted.find(b'{', dbpos)
            if brace >= 0:
                raw, _end = extract_json_object(melted, brace)
                if raw:
                    obj = json.loads(raw)
    except Exception:
        obj = None
    _ELECTION_CACHE["key"] = key
    _ELECTION_CACHE["obj"] = obj
    return obj


def _election_vote_count(vote, last_election):
    """选举日得票: 通道 values[0] 优先, 按通道起始日与采样率取下标。"""
    votes = vote.get("votes")
    if not isinstance(votes, dict):
        return None
    channels = votes.get("channels") or {}
    channel = channels.get("0") if isinstance(channels, dict) else None
    if not isinstance(channel, dict):
        return None
    values = channel.get("values") or []
    if not values:
        return None
    idx = 0
    start = channel.get("date")
    if start and last_election:
        try:
            d0 = datetime.strptime(str(start), "%Y.%m.%d")
            d1 = datetime.strptime(str(last_election), "%Y.%m.%d")
            rate = int(votes.get("sample_rate") or 1) or 1
            idx = max(0, min(len(values) - 1, (d1 - d0).days // rate))
        except (TypeError, ValueError):
            idx = 0
    value = values[idx]
    return value if isinstance(value, (int, float)) and value > 0 else None


def _extract_election(melted, cid, igs):
    """上次选举: 选举日各党得票、得票率与成员利益集团; 无选举返回 None。"""
    if not melted or not cid:
        return None
    obj = _election_object(melted) or {}
    entry = next((v for v in obj.values()
                  if isinstance(v, dict) and v.get("country") == cid), None)
    if not entry:
        return None
    party_db = (_parties_object(melted) or {}).get("database") or {}
    loc = _load_loc_all()
    id_to_def = {str(g.get("id")): g.get("definition")
                 for g in igs or [] if g.get("id") is not None}
    rows = []
    for vote in entry.get("votes") or []:
        if not isinstance(vote, dict):
            continue
        pid = vote.get("party")
        pobj = party_db.get(str(pid)) or party_db.get(pid) or {}
        count = _election_vote_count(vote, entry.get("last_election"))
        if not isinstance(count, (int, float)) or count <= 0:
            count = pobj.get("votes")
        if not isinstance(count, (int, float)) or count <= 0:
            continue
        members = []
        for mid in pobj.get("members") or []:
            definition = id_to_def.get(str(mid))
            if definition and definition not in members:
                members.append(definition)
        if not members:
            members = [g.get("definition") for g in igs or []
                       if g.get("party_id") == pid and g.get("definition")]
        definition = pobj.get("definition")
        mom = pobj.get("momentum")
        nv = pobj.get("last_num_voters")
        rows.append({
            "party_id": pid,
            "definition": definition,
            "name": (_party_name_zh(pid, melted, loc)
                     or _PARTY_NAME_FALLBACK.get(definition)
                     or definition or "政党"),
            "votes": int(round(count)),
            "members": members,
            "momentum": round(float(mom), 2) if isinstance(mom, (int, float)) else None,
            "num_voters": int(round(float(nv) * _POP_SCALE)) if isinstance(nv, (int, float)) else None,
        })
    if not rows:
        return None
    rows.sort(key=lambda r: -r["votes"])
    total = sum(r["votes"] for r in rows)
    for row in rows:
        row["vote_pct"] = round(100.0 * row["votes"] / total, 1)
    return {
        "last_election": entry.get("last_election"),
        "next_election": entry.get("next_election"),
        "confidence": entry.get("electoral_confidence"),
        "campaign_period": bool(entry.get("campaign_period")),
        "government_reform": bool(entry.get("government_reform")),
        "total_votes": total,
        "parties": rows,
    }


def _extract_interest_groups(data, player_id, chars=None):
    """从 interest_groups.database 提取玩家全部利益集团。
    返回按 clout 降序的 [{name, definition, clout_pct, in_government, approval_state,
    approval_band, leader_name, leader_ideology, leader_culture, leader_religion,
    leader_home_region}]。chars 可由调用方复用 _player_characters 结果,
    避免与统治者解析重复扫描 character_manager。
    in_government=True 的即当前执政(组阁)利益集团。"""
    groups = []
    if not player_id:
        return groups
    if chars is None:
        chars = _player_characters(data, player_id)
    loc = _load_loc_all()
    idx = data.find(b'"interest_groups"')
    if idx < 0:
        return groups
    ig_end = _object_end(data, data.find(b'{', idx))
    db = data.find(b'"database"', idx)
    if db < 0:
        return groups
    _IDOBJ = re.compile(rb'"(\d+)":\{')
    j = data.find(b'{', db)
    while True:
        m = _IDOBJ.search(data, j, ig_end - 1)
        if not m:
            break
        ob2 = m.start() + len(m.group(0)) - 1
        raw, end = extract_json_object(data, ob2)
        if not raw:
            break
        try:
            obj = json.loads(raw)
        except Exception:
            j = end
            continue
        if (isinstance(obj, dict) and obj.get("country") == player_id
                and obj.get("definition")):
            clout = obj.get("clout")
            leader = chars.get(obj.get("leader")) if obj.get("leader") is not None else None
            lideo = (leader or {}).get("ideology")
            approval = obj.get("approval")
            groups.append({
                "id": int(m.group(1)),
                "name": obj.get("name") or obj.get("definition"),
                "definition": obj.get("definition"),
                "clout_pct": round(clout * 100, 1) if isinstance(clout, (int, float)) else None,
                "in_government": bool(obj.get("in_government")),
                "approval_state": obj.get("approval_state"),
                "approval_band": _ig_approval_band(approval),
                # 党派: 存档 ig.party 字段 → parties 结构块内索引 → 模板中文名
                "party_id": obj.get("party"),
                "party_zh": _party_name_zh(obj.get("party"), data, loc),
                "leader_name": (leader or {}).get("name"),
                "leader_last_name": (leader or {}).get("last_name"),
                "leader_ideology": (_clean_loc_name(loc.get(lideo, lideo), loc)
                                    if lideo else None),
                "leader_culture": (leader or {}).get("culture"),
                "leader_culture_key": (
                    culture_id_to_key((leader or {}).get("culture_id"))
                    if (leader or {}).get("culture_id") is not None else None),
                "leader_religion": (leader or {}).get("religion"),
                "leader_home_region": (leader or {}).get("home_region"),
            })
        j = end
    groups.sort(key=lambda g: -(g.get("clout_pct") or 0))
    return groups

# ---------------------------------------------------------------------------
# 州情风味层: 基础设施→路网 / 行政力→行政覆盖 / 社会演进指标
# 报纸采访板块与杂志各文章池共用同一份「州情速写」, 保证口径一致。
# ---------------------------------------------------------------------------

# 路网档位: 道路 4 级按「基础设施 ≥ 阈值」判定; 铁路另起 4 级按运营铁路建筑
# 的生产方法判定, 道路与铁路双维度并存, 不再用铁路整体覆盖道路档位。
_STATE_ROAD_BANDS = (
    (10,  "road_trail",    "荒径野道", "无像样官道，商旅多行土路，雨季泥泞难行"),
    (25,  "road_post",     "驿路初通", "驿路土道初通，骡马车队是主要运力"),
    (60,  "road_highway",  "商路纵横", "大道纵横，车马络绎，沿途驿站货栈渐多"),
    (100, "road_turnpike", "通衢大道", "官道宽阔，码头货栈相连，人流货流不断"),
)
# 铁路 4 级 (对应游戏生产方法 pm_early_trains / pm_steam_trains /
# pm_electric_trains / pm_diesel_trains, common/production_methods/
# 11_private_infrastructure.txt); 州档取该州运营铁路建筑的最高一级。
_STATE_RAIL_BANDS = (
    ("pm_early_trains",    "rail_early",    "铁轨初通",   "蒸汽机车初现，站台与货栈尚简"),
    ("pm_steam_trains",    "rail_steam",    "蒸汽干线",   "蒸汽机车干线贯穿，客货运输繁忙"),
    ("pm_electric_trains", "rail_electric", "电气化干线", "电气化铁路干线，机车牵引力大增"),
    ("pm_diesel_trains",   "rail_diesel",   "柴油干线",   "柴油机车干线，运力与里程居先"),
)
# 城镇中心公共交通生产方法 → 风味 (06_urban_center.txt 的
# pm_no_public_transport / pm_public_trams / pm_public_motor_carriages)
# 注: 早期 trams 实为马拉公交, 电力未发明前不得写成「电车」, 故用公共马车口径。
_STATE_URBAN_TRAM_PMS = (
    ("pm_public_trams", "公共马车穿行"),
    ("pm_public_motor_carriages", "公共马车与汽车穿行"),
)
_STATE_ROAD_SAT_BANDS = (
    (0.6,  "sat_open", "通衢", "车马畅行无阻"),
    (0.9,  "sat_busy", "繁忙", "大道繁忙，时有拥堵"),
    (1.05, "sat_full", "满荷", "道路近满荷，货运积压"),
)
_STATE_ROAD_SAT_JAM = ("sat_jam", "壅塞", "壅塞不堪，市价受运力拖累")

# 行政覆盖档位: 覆盖比 = 行政产出 / 行政需求
_STATE_ADMIN_BANDS = (
    (0.4, "admin_none",     "政令不出都门", "国家行政触角几乎不到州县，各地各行其是"),
    (0.7, "admin_local",    "州县自治",     "基层由士绅宗族把持，衙门只管催科与刑名"),
    (1.0, "admin_strained", "勉强敷用",     "衙门照章办事，但书吏短缺、力不从心"),
    (1.3, "admin_ok",       "令行禁止",     "政令可下州县，公文驿递通畅"),
)
_STATE_ADMIN_MAX = ("admin_full", "无远弗届", "书吏遍布，政策直抵村野")

# 政府行政建筑生产方法 → 每千劳动力官僚产出 (common/production_methods/07_government.txt)
_ADMIN_PM_BUREAUCRACY = {
    "pm_simple_organization": 10,
    "pm_horizontal_drawer_cabinets": 50,
    "pm_vertical_filing_cabinets": 65,
    "pm_switch_boards": 100,
}
_ADMIN_PM_DEFAULT = 10

_STATE_LITERACY_BANDS = (
    (20, "目不识丁之乡"), (40, "蒙学初开"), (60, "书声渐起"), (80, "民多识字"),
)
_STATE_LITERACY_MAX = "知书达理"
_STATE_UNEMP_BANDS = ((5, "就业尚稳"), (15, "生计艰难"))
_STATE_UNEMP_MAX = "流民四起"
_STATE_TURMOIL_ZH = ("太平", "微澜", "暗流", "动荡")


def _state_literacy_band(pct):
    for th, zh in _STATE_LITERACY_BANDS:
        if pct < th:
            return zh
    return _STATE_LITERACY_MAX


def _state_unemp_band(pct):
    for th, zh in _STATE_UNEMP_BANDS:
        if pct < th:
            return zh
    return _STATE_UNEMP_MAX


def _state_pollution_band(pct):
    if pct < 5:
        return "轻微"
    if pct < 15:
        return "中等"
    if pct < 30:
        return "严重"
    return "极重"


# 污染/荒废度档位 → 一句自然短语 (供州情速写, 2026-08-25):
# 与路网档位同口径, 一句短语描述环境状况, 不另开括号。
_STATE_POLLUTION_PHRASES = {
    "轻微": "烟气尚稀",
    "中等": "烟囱渐密",
    "严重": "浓烟蔽日",
    "极重": "黑烟遮天",
}
_STATE_DEVASTATION_PHRASES = {
    "轻微": "偶见残垣断壁",
    "明显": "房舍多毁",
    "严重": "村镇凋敝",
    "近乎废墟": "满目疮痍",
}


def _admin_cover(melted, ctx, snap, cid, state_ids):
    """国家行政产出/需求近似比 → 档位 (缓存在 snap["_admin_cover"])。

    产出: Σ行政建筑 (staffing/1000 × PM官僚系数 × 1000 折算为每级口径);
    需求: 并入州数×10 + 人口/10万×4 + 行政建筑自耗(每级1) + 机构投入档折算。
    存档无净官僚值, 此口径只服务叙事档位, 与游戏 defines 常量对应。
    """
    cached = snap.get("_admin_cover")
    if cached:
        return cached
    by_state, bmap, objs = ctx.buildings_index(state_ids)
    output = 0.0
    admin_levels = 0
    for b, o in objs.items():
        if bmap.get(b) != "building_government_administration":
            continue
        lv = o.get("levels") or 0
        staffing = o.get("staffing")
        if not isinstance(staffing, (int, float)):
            staffing = lv or 0
        pm = next((x for x in (o.get("production_methods") or [])
                   if x in _ADMIN_PM_BUREAUCRACY), None)
        coef = _ADMIN_PM_BUREAUCRACY.get(pm, _ADMIN_PM_DEFAULT)
        output += float(staffing or 0) * 0.5 * coef
        admin_levels += int(lv or 0)
    demand = 0.0
    inc_states = 0
    pop_total = 0.0
    for sid in state_ids:
        sobj = ctx.state_object(sid)
        if not sobj:
            continue
        incorp = sobj.get("incorporation")
        if incorp is not None and incorp >= 1:
            inc_states += 1
        ps = sobj.get("pop_statistics") or {}
        pop_total += sum(ps.get(k) or 0 for k in (
            "population_lower_strata", "population_middle_strata",
            "population_upper_strata"))
    demand += inc_states * 10.0
    demand += pop_total / 100000.0 * 4.0
    demand += admin_levels * 1.0
    try:
        insts = _country_institution_levels(melted, cid) or {}
        demand += sum(v for v in insts.values()
                      if isinstance(v, (int, float))) * 2.0
    except Exception:
        pass
    ratio = (output / demand) if demand > 0 else 1.0
    ab = _STATE_ADMIN_MAX
    for th, k, z, d in _STATE_ADMIN_BANDS:
        if ratio < th:
            ab = (k, z, d)
            break
    cover = {"ratio": round(ratio, 3), "band": ab}
    snap["_admin_cover"] = cover
    return cover


def _state_pop_mosaic(pops, sid):
    """州内具体人群速写: 主要职业/文化/宗教 + 接纳度。

    接纳度按前两大宗教分别取劳动力加权众数: 两教一致时用「整体」表述,
    不一致时逐一分列 (如「什叶派完全接纳、泛灵信仰暴力敌视」),
    避免"整体完全接纳"掩盖州内少数宗教人群遭暴力敌视的事实。"""
    from journal import POP_TYPE_NAMES, ACCEPTANCE_NAMES
    prof, cult, rel, accs = {}, {}, {}, []
    rel_acc = {}   # 宗教名 -> {接受度: 劳动力}
    wf = 0.0
    for _pid, o in (pops or {}).items():
        if o.get("location") != sid:
            continue
        w = o.get("workforce") or 0
        if w <= 0:
            continue
        wf += w
        t = o.get("type")
        if t:
            prof[t] = prof.get(t, 0) + w
        c = culture_id_to_name(o.get("culture"))
        if c:
            cult[c] = cult.get(c, 0) + w
        r = _religion_zh(o.get("religion"))
        if r:
            rel[r] = rel.get(r, 0) + w
        acc = (o.get("acceptance_data") or {}).get("acceptance_status")
        if acc:
            accs.append({"acceptance_status": acc, "workforce": w})
            if r:
                rc = rel_acc.setdefault(r, {})
                rc[acc] = rc.get(acc, 0) + w
    if wf <= 0:
        return None
    top_prof = [k for k, _ in sorted(prof.items(), key=lambda kv: -kv[1])[:2]]
    top_cult = [k for k, _ in sorted(cult.items(), key=lambda kv: -kv[1])[:2]]
    top_rel = [k for k, _ in sorted(rel.items(), key=lambda kv: -kv[1])[:2]]
    parts = [f"以{'、'.join(POP_TYPE_NAMES.get(t, t) for t in top_prof)}居多"]
    if top_cult:
        parts.append(f"多为{'、'.join(top_cult)}裔")
    if top_rel:
        parts.append(f"信仰以{'、'.join(top_rel)}为主")
    rel_doms = {}
    for r in top_rel:
        cnt = rel_acc.get(r) or {}
        if cnt:
            rel_doms[r] = max(cnt.items(), key=lambda kv: kv[1])[0]
    if len(rel_doms) >= 2 and len(set(rel_doms.values())) > 1:
        parts.append("本地对各族接纳度：" + "、".join(
            f"{r}{ACCEPTANCE_NAMES.get(s, s)}" for r, s in rel_doms.items()))
    elif rel_doms:
        dom = next(iter(rel_doms.values()))
        parts.append(f"本地对各族接纳度整体{ACCEPTANCE_NAMES.get(dom, dom)}")
    else:
        dom = dominant_acceptance_status(accs, weight_key="workforce")
        if dom:
            parts.append(f"本地对各族接纳度整体{ACCEPTANCE_NAMES.get(dom, dom)}")
    return "，".join(parts)


def _state_pop_avg_sol(pops, sid):
    """州内全部 pop 的劳动力加权平均生活水平 (previous_quality_of_life)。

    替代存档 state.pop_statistics.primary_cultures_standard_of_living:
    该游戏字段量纲失真 (实测同国各州 0.28~139.9 乱跳, 如伊拉克阿杰米 139.9
    而其 pop 实际均值约 10), 与采访板块同源的 pop 生活水平才可信。
    无有效样本返回 None (调用方回退原字段)。"""
    w = ws = 0.0
    for _pid, o in (pops or {}).items():
        if o.get("location") != sid:
            continue
        sol = o.get("previous_quality_of_life")
        wf = o.get("workforce") or 0
        if isinstance(sol, (int, float)) and wf > 0:
            w += wf
            ws += wf * sol
    return (ws / w) if w > 0 else None


def _state_social_prev(snap, prev_snap=None):
    """同比用上年州级社会指标 (attach 时缓存到 snap["_prev_state_social"])。"""
    if prev_snap is not None:
        return (prev_snap.get("state_social") or {})
    return (snap.get("_prev_state_social") or {})


def _state_infra_facts(sobj, sid, by_state, bmap, objs):
    """州级基础设施档位 → 结构化 facts (路网/饱和/铁路/城邑/公共马车)。

    2026-09 抽出: 州情速写用它出自然语言行, 人群采访「衣食住行」素材层用它
    作州级信号门 (驿车/火车/电车/公共马车/公寓楼一类条目需本地基础设施背书)。"""
    infra = sobj.get("infrastructure") or 0
    usage = sobj.get("infrastructure_usage") or 0
    rb_key, rb_zh, rb_desc = _STATE_ROAD_BANDS[0][1:]
    for th, k, z, d in _STATE_ROAD_BANDS:
        if infra >= th:
            rb_key, rb_zh, rb_desc = k, z, d
    # 铁路档位: 州内运营铁路建筑的最高生产方法级 (无运营铁路则不写铁路)
    rail = None
    for b in by_state.get(sid, []):
        if bmap.get(b) != "building_railway":
            continue
        o = objs.get(b) or {}
        if not (o.get("staffing") or 0) > 0:
            continue
        pms = set(o.get("production_methods") or [])
        for idx, (pm, _k, _z, _d) in enumerate(_STATE_RAIL_BANDS):
            if pm in pms and (rail is None or idx > rail[0]):
                rail = (idx, _k, _z, _d)
    sat_ratio = (usage / infra) if infra > 0 else 99.0
    if sat_ratio > 1.05:
        sat_key, sat_zh, sat_desc = _STATE_ROAD_SAT_JAM
    else:
        sat_key, sat_zh, sat_desc = _STATE_ROAD_SAT_BANDS[0][1:]
        for th, k, z, d in _STATE_ROAD_SAT_BANDS:
            if sat_ratio >= th:
                sat_key, sat_zh, sat_desc = k, z, d
    urban_lv = sum(int((objs.get(b) or {}).get("levels") or 0)
                   for b in by_state.get(sid, [])
                   if bmap.get(b) == "building_urban_center")
    tram_txt = ""
    tram_has = False
    for b in by_state.get(sid, []):
        if bmap.get(b) != "building_urban_center":
            continue
        pms = set((objs.get(b) or {}).get("production_methods") or [])
        for pm, zh2 in _STATE_URBAN_TRAM_PMS:
            if pm in pms:
                tram_txt = f"；城中已有{zh2}"
                tram_has = True
                break
        if tram_txt:
            break
    return {
        "road_key": rb_key, "road_zh": rb_zh, "road_desc": rb_desc,
        "sat_key": sat_key, "sat_zh": sat_zh, "sat_desc": sat_desc,
        "rail_key": (rail[1] if rail else None),
        "rail_txt": (f"；{rail[3]}" if rail else ""),
        "urban_lv": urban_lv, "tram": tram_has, "tram_txt": tram_txt,
        "infrastructure": infra, "infrastructure_usage": usage,
    }


def build_state_flavor(melted, ctx, snap, sid, pops=None, buildings=None,
                       country=None, price_map=None, prev_snap=None):
    """单个州 → 州情档案 dict (含 lines 自然语言速写)。

    路网: state.infrastructure / infrastructure_usage + 铁路建筑;
    行政: _admin_cover 国家覆盖比 + 州级修正 (并入度/首府/行政机构数);
    社会演进: 识字/失业/动乱/生活水平/迁移/污染/城邑/人群马赛克 + 同比。
    """
    sobj = ctx.state_object(sid)
    state_zh = ctx.state_zh(sid) or "未知州"
    if not sobj:
        return {"state": state_zh, "sid": sid, "lines": []}
    state_ids = _pool_state_ids(snap)
    if pops is None:
        ctx.set_social_hierarchy(snap.get("player_tag"))
        pops = ctx.player_pops(state_ids)
        if country is not None:
            ctx.enrich_pops_acceptance(
                pops, country, snap.get("active_laws") or [],
                state_ids=state_ids)
    if buildings is None:
        buildings = ctx.buildings_index(state_ids)
    by_state, bmap, objs = buildings
    cid = snap.get("country_id")
    lines = []
    # ---- 路网 / 城邑档位: 结构化 facts (同时供「衣食住行」素材层取用) ----
    infra_f = _state_infra_facts(sobj, sid, by_state, bmap, objs)
    rb_key, rb_zh, rb_desc = (infra_f["road_key"], infra_f["road_zh"],
                              infra_f["road_desc"])
    sat_key, sat_zh, sat_desc = (infra_f["sat_key"], infra_f["sat_zh"],
                                 infra_f["sat_desc"])
    rail_txt = infra_f["rail_txt"]
    incorp = sobj.get("incorporation")
    div = _state_division(incorp, snap.get("govt"))
    # 路网自然语句: 档位名与描述以逗号衔接, 饱和度/铁路只留描述, 不套括号
    if incorp is not None and incorp < 1:
        lines.append(f"- {div}情·路网：{state_zh}尚未完全并入本土，{rb_zh}，{rb_desc}；"
                     f"{sat_desc}{rail_txt}。")
    else:
        lines.append(f"- {div}情·路网：{state_zh}{rb_zh}，{rb_desc}；"
                     f"{sat_desc}{rail_txt}。")
    # ---- 行政 ----
    cover = _admin_cover(melted, ctx, snap, cid, state_ids)
    ab_key, ab_zh, ab_desc = cover["band"]
    admin_bits = [f"- {div}情·行政：{state_zh}{ab_zh}，{ab_desc}"]
    if incorp is not None and incorp < 1:
        admin_bits.append(f"该{div}并入进度约{round(incorp * 100)}%，政令多经殖民衙门中转")
    elif snap.get("capital_id") == sid:
        admin_bits.append("首府所在，衙门文书最为齐全")
    n_admin = sum(1 for b in by_state.get(sid, [])
                  if bmap.get(b) == "building_government_administration")
    if n_admin:
        admin_bits.append(f"{div}内设行政机构约{n_admin}处")
    lines.append("；".join(admin_bits) + "。")
    # ---- 社会演进 ----
    lit_pct, unemp_pct = _crime_state_stats(pops, sid)
    band_n, rad_pct = _crime_turmoil_band(sobj)
    prev_soc = _state_social_prev(snap, prev_snap)
    pv = prev_soc.get(str(sid)) or {}
    if lit_pct is not None:
        lit_txt = f"{div}识字率约{lit_pct:.0f}%（{_state_literacy_band(lit_pct)}）"
        if isinstance(pv.get("literacy"), (int, float)):
            dv = lit_pct - pv["literacy"]
            if abs(dv) >= 0.5:
                lit_txt += f"，较上年{'提高' if dv > 0 else '下降'}约{abs(dv):.1f}个百分点"
        lines.append(f"- {div}情·识字：{lit_txt}。")
    ps = sobj.get("pop_statistics") or {}
    sol = _state_pop_avg_sol(pops, sid)
    if sol is None:
        sol = ps.get("primary_cultures_standard_of_living")
    if isinstance(sol, (int, float)):
        try:
            from journal import sol_band
            band = sol_band(sol)
        except Exception:
            band = None
        lines.append(f"- {div}情·民生：当地民众生活水平{band or '档位数据缺'}。")
    if unemp_pct is not None and unemp_pct >= 0.5:
        lines.append(f"- {div}情·生计：失业率约{unemp_pct:.0f}%"
                     f"（{_state_unemp_band(unemp_pct)}）。")
    if rad_pct >= 0.05:
        lines.append(f"- {div}情·政情：激进派占比约{rad_pct:.1f}%，"
                     f"属「{_STATE_TURMOIL_ZH[min(band_n, 3)]}」。")
    # 州情·迁移: 优先大规模移民潮 → 年化迁入/迁出主账 → 较大待迁桶兜底
    _mm_s = sobj.get("mass_migration")
    _em_s = (sobj.get("last_week_pop_migration_statistics")
             or sobj.get("pop_migration_statistics") or {})
    _wi_s = float(_em_s.get("weekly_immigration") or 0.0) if isinstance(_em_s, dict) else 0.0
    _we_s = float(_em_s.get("weekly_emigration") or 0.0) if isinstance(_em_s, dict) else 0.0
    _ann_in_s = int(round(_wi_s * _POP_SCALE * 52))
    _ann_out_s = int(round(_we_s * _POP_SCALE * 52))
    if isinstance(_mm_s, dict) and _mm_s.get("culture") is not None:
        _cul_s = culture_id_to_name(_mm_s.get("culture")) or "外邦"
        _cnames_s = snap.get("country_names") or {}
        _src_c = (_cnames_s.get(_mm_s.get("country"))
                  or _cnames_s.get(str(_mm_s.get("country"))) or "海外")
        _in_part = f"，全年迁入约{_fmt_mig_people(_ann_in_s)}人" if _ann_in_s >= 500 else ""
        lines.append(f"- {div}情·迁移：{state_zh}正值大规模移民潮，"
                     f"大批{_cul_s}人自{_src_c}涌入{_in_part}。")
    elif _ann_in_s >= 1000 or _ann_out_s >= 1000:
        _mbits = []
        if _ann_in_s >= 1000:
            _srcs = []
            for _s0 in (_em_s.get("immigration_states") or [])[:4]:
                _sn = ctx.state_zh(_s0)
                if _sn and _sn not in _srcs:
                    _srcs.append(_sn)
            _src_s = f"（来自{'、'.join(_srcs[:3])}等地）" if _srcs else ""
            _mbits.append(f"全年迁入约{_fmt_mig_people(_ann_in_s)}人{_src_s}")
        if _ann_out_s >= 1000:
            _dsts = []
            for _s0 in (_em_s.get("emigration_states") or [])[:3]:
                _sn = ctx.state_zh(_s0)
                if _sn and _sn not in _dsts:
                    _dsts.append(_sn)
            _dst_s = f"（主要流向{'、'.join(_dsts[:2])}）" if _dsts else ""
            _mbits.append(f"全年迁出约{_fmt_mig_people(_ann_out_s)}人{_dst_s}")
        lines.append(f"- {div}情·迁移：{state_zh}{'，'.join(_mbits)}。")
    else:
        _mig_flows = {}
        for _r in _migration_records_zh(melted, sobj, ctx=ctx, origin_sid=sid):
            _t = _r.get("target_name")
            _n = _r.get("num_people")
            if _t and isinstance(_n, (int, float)) and _n >= 100:
                _mig_flows[_t] = _mig_flows.get(_t, 0) + int(_n)
        if _mig_flows:
            _top = sorted(_mig_flows.items(), key=lambda kv: -kv[1])[:2]
            _txt = "、".join(f"{_fmt_mig_people(n)}人移居{t}" for t, n in _top)
            lines.append(f"- {div}情·迁移：{state_zh}有{_txt}。")
    try:
        poll = ctx.pollution_map().get(sobj.get("region"))
        if isinstance(poll, (int, float)):
            _laws = snap.get("active_laws") or []
            _insts = ctx.institution_levels(cid)
            _techs = snap.get("tech_keys") or ctx.technologies(cid)
            _mit = _pollution_mitigation(
                _laws,
                _insts.get("institution_health_system", 0),
                "modern_sewerage" in _techs,
                incorp,
            )
            lines.append(_format_pollution_state_line(poll, _mit, div=div))
    except Exception:
        pass
    # 荒废度: 一句短语 + 档位 (与路网同口径; 仅在有实际荒废时写)
    dev = sobj.get("devastation")
    if isinstance(dev, (int, float)) and dev >= 1:
        try:
            from journal import _devastation_band
            dev_band = _devastation_band(dev)
        except Exception:
            dev_band = None
        if dev_band:
            dphrase = _STATE_DEVASTATION_PHRASES.get(dev_band, "")
            lines.append(f"- {div}情·荒废：{dphrase}，荒废度{dev_band}。"
                         if dphrase else f"- {div}情·荒废：荒废度{dev_band}。")
    urban_lv = infra_f["urban_lv"]
    hubs = _hub_names(sobj) or []
    tram_txt = infra_f["tram_txt"]
    if urban_lv <= 0:
        lines.append(f"- {div}情·城邑：多为乡村聚落，城邑寥落。")
    elif urban_lv < 5 and not any(hubs):
        lines.append(f"- {div}情·城邑：城邑初兴，街巷渐次成形{tram_txt}。")
    elif urban_lv < 10:
        lines.append(f"- {div}情·城邑：市镇渐成规模，街巷纵横、商旅往来{tram_txt}。")
    elif urban_lv < 20:
        lines.append(f"- {div}情·城邑：城邑繁盛，市廛栉比、商贾辐辏{tram_txt}。")
    else:
        lines.append(f"- {div}情·城邑：都会气象，楼宇连云、人烟辐辏{tram_txt}。")
    mosaic = _state_pop_mosaic(pops, sid)
    if mosaic:
        lines.append(f"- {div}情·人群：{mosaic}。")
    # 结构化州情档位 (2026-09): 供「衣食住行」素材层作州级信号门 (路网/铁路/
    # 城邑/公共马车), 不必从自然语言行反解。旧快照无此字段时该层自动不开槽。
    facts = {k: infra_f[k] for k in ("road_key", "sat_key", "rail_key",
                                     "urban_lv", "tram")}
    return {"state": state_zh, "sid": sid, "lines": lines, "facts": facts}


def _build_state_social(melted, ctx, snap, state_ids, pops=None):
    """各州社会指标摘要 (识字/失业/动乱/生活水平), 供同比与快照缓存。"""
    if pops is None:
        pops = ctx.player_pops(state_ids)
    out = {}
    for sid in state_ids:
        sobj = ctx.state_object(sid)
        lit, unemp = _crime_state_stats(pops, sid)
        ps = (sobj or {}).get("pop_statistics") or {}
        tot = sum(ps.get(k) or 0 for k in (
            "population_lower_strata", "population_middle_strata",
            "population_upper_strata"))
        rad = ps.get("population_radicals") or 0
        sol = _state_pop_avg_sol(pops, sid)
        if sol is None:
            sol = ps.get("primary_cultures_standard_of_living")
        out[str(sid)] = {
            "literacy": round(lit, 2) if lit is not None else None,
            "unemployment": round(unemp, 2) if unemp is not None else None,
            "radicals_pct": round(rad / tot * 100, 2) if tot else None,
            "sol": round(sol, 2) if isinstance(sol, (int, float)) else None,
        }
    return out


def _society_flavor_lines(snap, prev_snap=None):
    """全国社会演进两三行 (供报纸民族宗教与社会板块)。"""
    lines = []
    lit = snap.get("literacy")
    lit_v = None
    if isinstance(lit, str) and lit.endswith("%"):
        try:
            lit_v = float(lit[:-1])
        except ValueError:
            lit_v = None
    if lit_v is not None:
        lit_txt = f"全国识字率约{lit}"
        pv = (prev_snap or {}).get("literacy")
        if isinstance(pv, str) and pv.endswith("%"):
            try:
                dv = lit_v - float(pv[:-1])
                if abs(dv) >= 0.5:
                    lit_txt += f"，较上年{'提高' if dv > 0 else '下降'}约{abs(dv):.1f}个百分点"
            except ValueError:
                pass
        lines.append(lit_txt + "。")
    rp, lp = snap.get("radicals_pct"), snap.get("loyalists_pct")
    bits = []
    if rp is not None and rp:
        bits.append(f"激进派约{rp}%")
    if lp is not None and lp:
        bits.append(f"效忠派约{lp}%")
    if bits:
        lines.append("全国政情：" + "、".join(bits) + "。")
    ss = snap.get("state_social") or {}
    sols = [v.get("sol") for v in ss.values()
            if isinstance(v.get("sol"), (int, float))]
    if sols:
        avg_sol = sum(sols) / len(sols)
        try:
            from journal import sol_band
            band = sol_band(avg_sol)
        except Exception:
            band = None
        lines.append(f"各州民众生活水平均值约{round(avg_sol, 1)}"
                     + (f"（{band}）" if band else "") + "。")
    return lines


def _folder_base(folder):
    """会话文件夹基底名 (去掉尾部数字): 比利时2 → 比利时。"""
    return re.sub(r"\d+$", "", str(folder))


def _same_session_folder(player, folder):
    """folder 是否属于 player 的同一会话 (玩家改名兼容)。

    原名场景: folder 以玩家名开头 (比利时/比利时2 ⊂ 玩家「比利时」);
    改名场景: 玩家名以 folder 基底开头 (玩家「比利时合众国」⊃ 基底「比利时」,
    即该国从「比利时」改名为「比利时合众国」后仍能续接同一会话)。
    """
    if not player:
        return True
    if str(folder).startswith(str(player)):
        return True
    base = _folder_base(folder)
    return bool(base) and str(player).startswith(base)


def _prev_year_candidates(journal_dir, year, player=None, tag=None,
                          playthrough_id=None):
    """列出上一年快照候选 [(folder, snap)], 按会话新旧降序。

    匹配规则 (玩家改名不断链):
      1) 双方 playthrough_id 都非空时以它为准 (同一局改名的稳定键);
      2) 快照无 pid (旧版本) 时按 player_tag 匹配 (TAG 跨改名稳定);
      3) 玩家名前缀兼容双保险 (比利时 ↔ 比利时合众国)。
    不校验 mtime: 只按年份 + 会话归属匹配 (供股市指数/州情同比/访谈防重复续算)。
    """
    if not year or year <= 1:
        return []
    prev_year = year - 1
    try:
        entries = sorted(os.listdir(journal_dir))
    except OSError:
        return []
    out = []
    for folder in entries:
        path = _snapshot_cache_path(journal_dir, folder, prev_year)
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as fp:
                snap = json.load(fp)
        except Exception:
            continue
        if not isinstance(snap, dict):
            continue
        meta = snap.get("_meta") or {}
        if not isinstance(meta, dict):
            continue
        if meta.get("year") not in (None, prev_year):
            continue
        snap_pid = snap.get("playthrough_id")
        if playthrough_id and snap_pid:
            if snap_pid != playthrough_id:
                continue
        else:
            if not tag and not player:
                continue
            snap_tag = snap.get("player_tag")
            if tag:
                if snap_tag and snap_tag != tag:
                    continue
                if not snap_tag and not player:
                    continue
            if player and not _same_session_folder(player, folder):
                continue
            mp = meta.get("player")
            if player and mp and mp != player \
                    and not str(player).startswith(mp) \
                    and not mp.startswith(str(player)):
                continue
        m = re.match(r"^(.*?)(\d+)$", str(folder))
        key = (m.group(1), int(m.group(2))) if m else (str(folder), 0)
        out.append((folder, snap, key))
    out.sort(key=lambda x: x[2], reverse=True)
    return [(f, s) for f, s, _k in out]


def _load_prev_year_snapshot(journal_dir, year, player=None, tag=None,
                             playthrough_id=None):
    """尽力读取上一年整份快照 (供股市指数/州情同比续算)。

    与 _load_prev_year_interview 同策略: 不校验 mtime, 只按年份 + 会话归属匹配。
    playthrough_id 优先 (同一局改名), 缺失时回退玩家国家 TAG。
    """
    if not year or year <= 1:
        return None
    cands = _prev_year_candidates(journal_dir, year, player, tag,
                                  playthrough_id=playthrough_id)
    return cands[0][1] if cands else None


def _latest_session_folder_by_tag(journal_dir, tag=None, player=None,
                                  playthrough_id=None):
    """按玩家身份找该会话最新文件夹 (玩家改名兼容, 供 continue/续传沿用)。

    先按 playthrough_id 匹配各文件夹的最新年份快照 (同一局改名的稳定键,
    按快照年份 + 文件夹数字后缀取最新); 没有 pid 命中再按 player_tag
    (或玩家名前缀) 回退。找不到返回 None。
    """
    if not journal_dir:
        return None
    try:
        entries = sorted(os.listdir(journal_dir))
    except OSError:
        return None

    def _collect(pid_pass):
        best = None
        best_key = None
        for folder in entries:
            data_dir = os.path.join(journal_dir, folder, "data")
            if not os.path.isdir(data_dir):
                continue
            try:
                fns = [fn for fn in os.listdir(data_dir)
                       if re.fullmatch(r"snapshot_\d{4}\.json", fn)]
            except OSError:
                continue
            if not fns:
                continue
            years = sorted(int(re.match(r"snapshot_(\d{4})\.json", fn).group(1))
                           for fn in fns)
            latest = years[-1]
            path = _snapshot_cache_path(journal_dir, folder, latest)
            try:
                with open(path, "r", encoding="utf-8") as fp:
                    snap = json.load(fp)
            except Exception:
                continue
            if not isinstance(snap, dict):
                continue
            snap_pid = snap.get("playthrough_id")
            if snap_pid and playthrough_id:
                if snap_pid != playthrough_id:
                    continue
            else:
                if pid_pass:
                    continue
                if not tag and not player:
                    continue
                snap_tag = snap.get("player_tag")
                if tag:
                    if snap_tag and snap_tag != tag:
                        continue
                    if not snap_tag and not player:
                        continue
                if player and not _same_session_folder(player, folder):
                    continue
            m = re.match(r"^(.*?)(\d+)$", str(folder))
            num = int(m.group(2)) if m else 0
            if snap_pid and playthrough_id:
                # 同一局可跨文件夹名 (教宗国2 → 天国): 年份优先, 同年比编号
                key = (latest, num)
            else:
                key = ((m.group(1), num, latest) if m
                       else (str(folder), 0, latest))
            if best_key is None or key > best_key:
                best_key = key
                best = folder
        return best

    if playthrough_id:
        hit = _collect(pid_pass=True)
        if hit:
            return hit
        if not tag and not player:
            return None
    if not tag and not player:
        return None
    return _collect(pid_pass=False)


# ---------------------------------------------------------------------------
# 股市动态: 国家级公司 (玩家创建/特许公司) + 地方企业 (按商品生产量生成)
# 每股为真实股价: 发行价 = 家乡州产出规模×系数÷发行股数 (确定性种子);
# 年涨跌 = 商品篮子 + 公司景气 + 扰动, 钳制 ±45%, 现价在发行价上逐年续算;
# 交易所指数 = 市值加权链式 (开市年 100, 自开市年起连续);
# 跨年用快照缓存续算, 企业名按东亚/西方两套模板生成后不再变化。
# ---------------------------------------------------------------------------

# 商品 → 地方企业后缀 (州名+后缀 = 企业名, 如 山西煤业 / 路易斯安那农垦集团)
_LOCAL_ENTERPRISE_SUFFIX = {
    "grain": "农垦集团", "wheat": "农垦集团", "rice": "农垦集团",
    "maize": "农垦集团", "rye": "农垦集团", "livestock": "畜牧集团",
    "fish": "渔业", "meat": "屠宰", "fruit": "果业", "sugar": "糖业",
    "cotton": "棉业", "silk": "丝业", "wool": "毛业", "dye": "染业",
    "tobacco": "烟业", "tea": "茶业", "coffee": "咖啡", "opium": "烟土",
    "liquor": "酿酒", "wine": "酿酒", "groceries": "食品",
    "wood": "林业", "hardwood": "硬木业", "furniture": "木器",
    "luxury_furniture": "木器", "paper": "造纸", "glass": "玻璃",
    "porcelain": "瓷器", "clothes": "成衣", "luxury_clothes": "成衣",
    "fabric": "纺织", "coal": "煤业", "iron": "冶铁", "steel": "钢铁",
    "lead": "铅矿", "sulfur": "硫磺", "gold": "金矿", "oil": "石油",
    "stone": "石料", "clay": "陶土", "salt": "盐业", "tools": "工具",
    "engines": "机械", "ships": "造船", "small_arms": "军械",
    "ammunition": "弹药", "explosives": "火药", "automobiles": "汽车",
    "aeroplanes": "航空", "radios": "无线电", "telephones": "电话",
    "fertilizer": "化肥", "electricity": "电力",
}
_LOCAL_ENTERPRISE_SUFFIX_DEFAULT = "公司"

# 股价年度涨跌档位词
_STOCK_BAND_ZH = ((-15, "大跌"), (-5, "下跌"), (5, "平盘"), (15, "上涨"))
_STOCK_BAND_MAX = "大涨"
# 年度涨跌钳制 ±45% (需求: 每年波动幅度 45%)
_STOCK_YOY_CLAMP = 0.45

# ---------------------------------------------------------------------------
# 地方企业命名模板 (两套风格, 确定性播种, 创始年确定后跨年稳定):
#   东亚风格 (east, 玩家为东亚国家时使用, 即原「现在这套」):
#     shophao 商号体: 吉祥字号×2 + 行业字号 (如 恒昌粮行 / 聚丰铁号)
#     family  家族体: 商户姓氏 + 行业字号 (如 巴扎尔绸庄 / 米尔扎盐号)
#     state   州名体: 州名 + 行业后缀 (如 马赞达兰林业, 两套通用)
#   西方风格 (west, 非东亚国家默认):
#     west_family 姓氏体: 西式姓氏 + 公司尾缀 (如 史密斯父子公司 / 罗伯茨商行)
#     west_company 字号体: 西式字号 + 行业公司 (如 联合谷物公司 / 皇家煤炭公司)
#     state   州名体: 同东亚 (如 路易斯安那农垦集团)
#   group 集团体: 兼并/扩张后升级 (东亚: 恒昌粮行 → 恒昌实业; 西方: 史密斯商行 → 史密斯联合公司)
# 风格判定依据玩家国名, 见 _country_enterprise_style; 东亚风格沿用旧种子格式,
# 保证已生成的东亚国家企业名跨版本不变。
# ---------------------------------------------------------------------------
# 东亚国家名单 (简体中文本地化国名, 子串命中任一即用东亚风格; 可扩充)
_EAST_ASIAN_NAME_HINTS = ("大清", "日本", "德川", "朝鲜", "韩国", "大韩", "越南",
                          "大南", "安南", "琉球", "西藏", "蒙古", "中华", "中国")
_ENT_TPL_EAST = ("shophao", "family", "state")
_ENT_TPL_WEST = ("west_family", "west_company", "state")


def _country_enterprise_style(player_name):
    """按玩家国名判定地方企业命名风格: 东亚国家 → "east", 其余 → "west" (默认)。"""
    if player_name:
        for hint in _EAST_ASIAN_NAME_HINTS:
            if hint in player_name:
                return "east"
    return "west"


_ENTERPRISE_AUSPICIOUS = (
    "恒昌", "聚丰", "永盛", "广源", "同泰", "和顺", "福隆", "宝兴",
    "泰和", "祥瑞", "万隆", "兴隆", "天益", "德昌", "茂记", "元亨",
    "裕丰", "义和", "震泰", "隆昌", "晋丰", "瑞丰")
_ENTERPRISE_STYLE_TAILS = {
    "grain": "粮行", "wheat": "粮行", "rice": "米行", "maize": "粮行", "rye": "粮行",
    "livestock": "牧号", "fish": "渔行", "meat": "肉铺", "fruit": "果行",
    "sugar": "糖行", "cotton": "棉行", "silk": "丝行", "wool": "毛行", "dye": "染坊",
    "tobacco": "烟行", "tea": "茶庄", "coffee": "咖行", "opium": "烟土行",
    "liquor": "酒坊", "wine": "酒坊", "groceries": "杂货行",
    "wood": "木行", "hardwood": "硬木行", "furniture": "木器行",
    "luxury_furniture": "木器行", "paper": "纸行", "glass": "玻璃行",
    "porcelain": "瓷行", "clothes": "成衣行", "luxury_clothes": "成衣行",
    "fabric": "布行", "coal": "煤号", "iron": "铁号", "steel": "钢号",
    "lead": "铅行", "sulfur": "硫行", "gold": "金行", "oil": "油行",
    "stone": "石行", "clay": "陶行", "salt": "盐号", "tools": "铁器行",
    "engines": "机器行", "ships": "船行", "small_arms": "军械行",
    "ammunition": "弹药行", "explosives": "火药行", "automobiles": "车行",
    "aeroplanes": "飞行器行", "radios": "无线电行", "telephones": "电话行",
    "fertilizer": "肥行", "electricity": "电行",
}
_ENTERPRISE_STYLE_TAIL_DEFAULT = "商号"
_ENTERPRISE_FAMILY = (
    "巴扎尔", "米尔扎", "哈吉", "阿迦", "卡里姆", "礼萨", "侯赛因",
    "阿里", "马哈茂德", "法特赫", "贾法尔", "伊斯梅尔", "纳赛尔", "苏莱曼")
_ENTERPRISE_FAMILY_TAILS = {
    "silk": "绸庄", "wool": "毛庄", "cotton": "棉庄", "tea": "茶庄",
    "grain": "粮庄", "iron": "铁号", "coal": "煤号", "salt": "盐号",
    "fish": "渔行", "liquor": "酒坊", "wine": "酒坊", "porcelain": "瓷号",
    "fabric": "布庄", "wood": "木号", "livestock": "牧庄", "fruit": "果庄",
}
_ENTERPRISE_FAMILY_TAIL_DEFAULT = "商号"
_ENTERPRISE_GROUP_TAILS = ("实业", "工商联合", "控股", "集团", "联合商号")
# 西方风格素材: 姓氏体 / 字号体 / 行业公司尾缀 / 集团升级尾缀
_ENTERPRISE_WEST_SURNAMES = (
    "史密斯", "约翰逊", "威廉姆斯", "布朗", "琼斯", "米勒", "戴维斯",
    "罗伯茨", "威尔逊", "泰勒", "安德森", "托马斯", "杰克逊", "怀特",
    "哈里斯", "马丁", "汤普森", "罗宾逊", "克拉克", "刘易斯", "沃克",
    "霍尔", "艾伦", "扬", "金", "赖特", "斯科特", "格林", "贝克",
    "亚当斯", "纳尔逊", "卡特", "米切尔", "特纳", "菲利普斯", "坎贝尔",
    "帕克", "埃文斯", "爱德华兹", "柯林斯", "斯图尔特", "莫里斯",
    "墨菲", "库克", "罗杰斯", "摩根", "彼得森", "库珀", "里德", "贝利",
    "贝尔", "凯利", "霍华德", "沃德", "考克斯", "理查德森", "伍德",
    "沃森", "布鲁克斯", "贝内特", "格雷", "詹姆斯", "休斯", "普赖斯",
    "迈尔斯", "朗", "福斯特", "桑德斯", "罗斯", "鲍威尔", "沙利文",
    "拉塞尔", "奥布莱恩", "汉密尔顿", "格雷厄姆", "麦克唐纳", "弗莱明",
)
_ENTERPRISE_WEST_FAMILY_TAILS = ("父子公司", "兄弟公司", "商行", "公司", "父子商行")
_ENTERPRISE_WEST_PREFIXES = (
    "皇家", "帝国", "联合", "通用", "中央", "北方", "大西洋", "西方",
    "商业", "国家", "统一", "大陆", "东方",
)
_ENTERPRISE_WEST_TAILS = {
    "grain": "谷物公司", "wheat": "谷物公司", "rice": "米业公司", "maize": "谷物公司",
    "rye": "谷物公司", "livestock": "畜牧公司", "fish": "渔业公司", "meat": "肉业公司",
    "fruit": "果品公司", "sugar": "糖业公司", "cotton": "棉业公司", "silk": "丝业公司",
    "wool": "毛纺公司", "dye": "染料公司", "tobacco": "烟草公司", "tea": "茶叶公司",
    "coffee": "咖啡公司", "opium": "鸦片公司", "liquor": "酿酒公司", "wine": "酿酒公司",
    "groceries": "食品公司", "wood": "木材公司", "hardwood": "硬木公司",
    "furniture": "家具公司", "luxury_furniture": "家具公司", "paper": "造纸公司",
    "glass": "玻璃公司", "porcelain": "瓷器公司", "clothes": "成衣公司",
    "luxury_clothes": "成衣公司", "fabric": "纺织公司", "coal": "煤炭公司",
    "iron": "冶铁公司", "steel": "钢铁公司", "lead": "铅业公司", "sulfur": "硫磺公司",
    "gold": "金矿公司", "oil": "石油公司", "stone": "石材公司", "clay": "陶土公司",
    "salt": "盐业公司", "tools": "工具公司", "engines": "机械公司", "ships": "造船公司",
    "small_arms": "军械公司", "ammunition": "弹药公司", "explosives": "火药公司",
    "automobiles": "汽车公司", "aeroplanes": "航空工业公司", "radios": "无线电公司",
    "telephones": "电话公司", "fertilizer": "化肥公司", "electricity": "电力公司",
}
_ENTERPRISE_WEST_TAIL_DEFAULT = "公司"
_ENTERPRISE_WEST_GROUP_TAILS = ("联合公司", "综合公司", "控股公司", "总公司")


def _state_homeland_surnames(melted, ctx, snap):
    """地方企业所在州 → 本土文化姓氏池 (西方风格姓氏体用)。

    州 → 州域 → add_homeland 本土文化 → 该文化 common/noble_last_names 姓池,
    经 names_l 本地化为中文 (仅保留能中文化的姓, 保证报纸可读)。
    返回 {州中文名: [(culture_key, [姓氏中文…]), …]}; 无本土文化/无姓池/无中译
    的州缺席 (调用方回退固定姓池)。"""
    out = {}
    try:
        hm = build_homeland_map()
        names = build_culture_names()
        loc = _load_loc_all()
    except Exception:
        return out
    for sid in _pool_state_ids(snap):
        rk = ctx.state_region_key(sid)
        zh = ctx.state_zh(sid)
        if not rk or not zh:
            continue
        pools = []
        for ck in sorted(hm.get(rk) or ()):
            lasts = (names.get(ck) or {}).get("last") or []
            if not lasts:
                continue
            zh_pool = []
            for s in lasts:
                try:
                    z = _localize_character_name("", s, loc, ck)
                except Exception:
                    z = None
                if z and _is_cjk_text(z) and z not in zh_pool:
                    zh_pool.append(z)
            if zh_pool:
                pools.append((ck, zh_pool))
        if pools:
            out[zh] = pools
    return out


def _west_style_surname(state_surnames, state_zh, good_key, founded_year,
                        salt=0):
    """西方姓氏体基础词: 从地方企业所在州的本土文化姓氏池确定性抽取
    (种子含 州/商品/创始年, 跨年稳定); 州无本土文化/姓池/中译时回退固定西方姓池。
    返回 (姓氏中文, culture_key 或 None)。"""
    rnd = random.Random("ent-surname|west|%s|%s|%s|%s"
                        % (state_zh, good_key, founded_year, salt))
    pools = (state_surnames or {}).get(state_zh)
    if pools:
        ck, zpool = rnd.choice(pools)
        return rnd.choice(zpool), ck
    return rnd.choice(_ENTERPRISE_WEST_SURNAMES), None


def _enterprise_tpl(style, state_zh, good_key, founded_year):
    """确定性挑选命名模板 (创始年确定后不变, 跨年稳定)。
    东亚风格沿用旧种子格式 (ent-tpl|州|商品|年), 保证旧会话企业名不变。"""
    if style == "east":
        rnd = random.Random(f"ent-tpl|{state_zh}|{good_key}|{founded_year}")
        return rnd.choice(_ENT_TPL_EAST)
    rnd = random.Random(f"ent-tpl|west|{state_zh}|{good_key}|{founded_year}")
    return rnd.choice(_ENT_TPL_WEST)


def _enterprise_style_name(style, state_zh, good_key, founded_year, group=False,
                           salt=0, state_surnames=None, tpl=None):
    """按模板生成企业名; group=True 时用集团体尾缀 (兼并扩张后升级)。
    salt 用于同名冲突时的确定性换名重试。
    tpl 显式指定模板 (同名冲突重试用); 缺省按 _enterprise_tpl 确定性派生,
    保证创始年确定后名称不变 (旧会话兼容)。
    state_surnames 供西方姓氏体: 从所在州本土文化姓池抽取姓氏。"""
    if tpl is None:
        tpl = _enterprise_tpl(style, state_zh, good_key, founded_year)
    rnd = random.Random("ent-name|%s|%s|%s|%s|%s|%s"
                        % (style, tpl, state_zh, good_key, founded_year, salt))
    if tpl == "shophao":
        base = rnd.choice(_ENTERPRISE_AUSPICIOUS)
        if group:
            g = random.Random("ent-group|shophao|%s|%s|%s|%s"
                              % (state_zh, good_key, founded_year, salt))
            return base + g.choice(_ENTERPRISE_GROUP_TAILS)
        return base + _ENTERPRISE_STYLE_TAILS.get(good_key, _ENTERPRISE_STYLE_TAIL_DEFAULT)
    if tpl == "family":
        base = rnd.choice(_ENTERPRISE_FAMILY)
        if group:
            g = random.Random("ent-group|family|%s|%s|%s|%s"
                              % (state_zh, good_key, founded_year, salt))
            return base + g.choice(_ENTERPRISE_GROUP_TAILS)
        return base + _ENTERPRISE_FAMILY_TAILS.get(good_key, _ENTERPRISE_FAMILY_TAIL_DEFAULT)
    if tpl == "west_family":
        base, _ck = _west_style_surname(state_surnames, state_zh, good_key,
                                        founded_year, salt)
        if group:
            g = random.Random("ent-group|west_family|%s|%s|%s|%s"
                              % (state_zh, good_key, founded_year, salt))
            return base + g.choice(_ENTERPRISE_WEST_GROUP_TAILS)
        return base + rnd.choice(_ENTERPRISE_WEST_FAMILY_TAILS)
    if tpl == "west_company":
        base = rnd.choice(_ENTERPRISE_WEST_PREFIXES)
        if group:
            g = random.Random("ent-group|west_company|%s|%s|%s|%s"
                              % (state_zh, good_key, founded_year, salt))
            return base + g.choice(_ENTERPRISE_WEST_GROUP_TAILS)
        return base + _ENTERPRISE_WEST_TAILS.get(good_key, _ENTERPRISE_WEST_TAIL_DEFAULT)
    suffix = _LOCAL_ENTERPRISE_SUFFIX.get(good_key, _LOCAL_ENTERPRISE_SUFFIX_DEFAULT)
    if group:
        return "%s%s" % (state_zh, _ENTERPRISE_GROUP_TAILS[0])
    return "%s%s" % (state_zh, suffix)


def _unique_enterprise_name(style, state_zh, good_key, founded_year, used_names,
                            group=False, state_surnames=None):
    """按模板生成企业名并保证在 used_names 中唯一 (冲突时换模板/换种子重试)。"""
    base = _enterprise_style_name(style, state_zh, good_key, founded_year,
                                  group=group, state_surnames=state_surnames)
    if base not in used_names:
        return base
    pool = _ENT_TPL_EAST if style == "east" else _ENT_TPL_WEST
    for k in range(1, 60):
        rnd = random.Random("ent-name|retry|%s|%s|%s|%s|%s"
                            % (style, state_zh, good_key, founded_year, k))
        tpl = rnd.choice(pool)
        nm = _enterprise_style_name(style, state_zh, good_key, founded_year,
                                    group=group, salt=k,
                                    state_surnames=state_surnames, tpl=tpl)
        if nm not in used_names:
            return nm
    return "%s%s" % (state_zh, _LOCAL_ENTERPRISE_SUFFIX.get(good_key, "公司"))


def _registry_home_asset(c):
    """地方企业登记簿无 assets 字段时, 以家乡 (州×商品) 补默认资产 (旧会话兼容)。"""
    return {"state": c.get("state") or "?", "gid": c.get("gid"),
            "good": c.get("good") or "?", "zh": c.get("goods_basket")
            or c.get("good") or "?"}


def _coerce_local_registry(c, fallback_year=None):
    """补齐地方企业登记簿字段 (兼容旧格式快照: 无 enterprise_id/founded_year 时补)。"""
    if not c.get("enterprise_id"):
        c["enterprise_id"] = "local|%s|%s" % (c.get("state") or "?", c.get("good") or "?")
    if not c.get("founded_year"):
        c["founded_year"] = fallback_year
    c.setdefault("name_history", [])
    c.setdefault("merges", [])
    c.setdefault("assets", [_registry_home_asset(c)])
    return c


def _ev_local_delisting(c, year, country_name):
    """退市事件文案 (确定性原因)。"""
    rnd = random.Random(f"ent-delist|{year}|{c.get('name')}")
    reason = rnd.choice(("经营不善", "产业萎缩", "资不抵债", "股东纷争"))
    return {"year": year, "type": "delisting", "name": c.get("name"),
            "state": c.get("state"), "good": c.get("good"),
            "reason": reason,
            "desc": "%s（%s，主营%s）因%s退出市场。"
                    % (c.get("name"), c.get("state") or "未知州",
                       c.get("industries") or c.get("goods_basket") or "地方产业",
                       reason)}


def _apply_local_merger(acquirer, target, year, country_name, events,
                        used_names=None, style="east", state_surnames=None):
    """收购方吸收被并方: 商品篮/行业合并 + 名下资产 (州×商品) 并入, 可升级集团体名。

    资产并入 (价值模型): 被并方资产清单 (家乡+其历次兼并) 并入收购方 assets,
    并以 _merged_assets 单独登记本年新并入者 (供有机增长/兼并有界溢价计算,
    行情续算后即丢弃, 不随登记簿持久化)。"""
    target["merged_into"] = acquirer.get("name")
    target["delisted_year"] = year
    target["delisted_reason"] = "被兼并"
    merges = acquirer.setdefault("merges", [])
    merges.append({"year": year, "role": "acquirer", "other": target.get("name"),
                   "state": target.get("state"), "good": target.get("good")})
    # 资产并入: 被并方名下 (州×商品) 生产资产归收购方
    t_assets = target.get("assets") or [_registry_home_asset(target)]
    a_assets = acquirer.setdefault("assets", [])
    new_merged = acquirer.setdefault("_merged_assets", [])
    seen = {(a.get("state"), a.get("good"))
            for a in a_assets if a.get("state") and a.get("good")}
    for a in t_assets:
        k = (a.get("state"), a.get("good"))
        if not k[0] or not k[1] or k in seen:
            continue
        a_assets.append({"state": a.get("state"), "gid": a.get("gid"),
                         "good": a.get("good"), "zh": a.get("zh")})
        new_merged.append(a_assets[-1])
        seen.add(k)
    old_basket = acquirer.get("goods_basket") or ""
    tgt_basket = target.get("goods_basket") or ""
    merged = "、".join(dict.fromkeys(
        [x for x in (old_basket + "、" + tgt_basket).split("、") if x]))
    if merged:
        acquirer["goods_basket"] = merged
        acquirer["industries"] = merged + "产销"
    if year != acquirer.get("founded_year") and not acquirer.get("merged_renamed"):
        rnd = random.Random(f"ent-merge-rename|{year}|{acquirer.get('name')}")
        if rnd.random() < 0.7:
            banned = set(used_names or ())
            banned.discard(acquirer.get("name"))
            banned.discard(target.get("name"))
            new_name = _unique_enterprise_name(
                style, acquirer.get("state") or "未知州",
                acquirer.get("good") or "grain",
                acquirer.get("founded_year") or year, banned, group=True,
                state_surnames=state_surnames)
            if new_name and new_name != acquirer.get("name"):
                nh = acquirer.setdefault("name_history", [])
                nh.append({"year": year, "name": new_name})
                acquirer["merged_renamed"] = True
                acquirer["renamed_year"] = year
                acquirer["name"] = new_name
    events.append({"year": year, "type": "merger",
                   "acquirer": acquirer.get("name"), "target": target.get("name"),
                   "desc": "%s被%s兼并，%s退出市场，其经营并入%s。"
                           % (target.get("name"), acquirer.get("name"),
                              target.get("name"), acquirer.get("name"))})


def _ipo_params(name, sid, state_scale, cfg, min_scale=50000.0):
    """上市发行参数 (确定性): 发行价 = 家乡州产出规模×系数 ÷ 发行股数。

    state_scale: {sid: 州建筑产出价值合计} (存档无州级GDP, 以其为代理;
    原始为周度口径, 按×52 年化); sid 缺失或规模过小时用 min_scale 兜底;
    发行股数为种子随机 (可控区间见 config: stock_ipo_shares_min/max)。
    返回 (issue_price, shares, market_cap)。"""
    rnd = random.Random(f"ipo|{name}")
    if state_scale and sid is not None:
        scale = float(state_scale.get(sid) or 0.0)
    else:
        scale = 0.0
    scale = max(scale * 52.0, float(min_scale))
    factor = float(cfg.get("stock_ipo_mcap_factor", 3.0) or 3.0)
    shares_min = int(cfg.get("stock_ipo_shares_min", 10000) or 10000)
    shares_max = int(cfg.get("stock_ipo_shares_max", 100000) or 100000)
    if shares_max < shares_min:
        shares_max = shares_min
    shares = rnd.randint(shares_min, shares_max)
    market_cap = round(scale * factor, 2)
    price = round(max(market_cap / shares, 0.01), 2)
    return price, shares, market_cap


def _local_names_history(journal_dir, year, player, tag=None):
    """历史上用过的本地企业名 (含已退市/被并购者), 供新设/改名避让。

    仅当快照 stock_market 尚未持久化 used_names 时作扫描回退 (旧会话升级):
    名称来源 = 历年 raw_*.json 中 kind=local 的 companies.name
             + 年度事件 (新设上市/退市/并购) 里出现的名称。
    返回 set[str]。"""
    names = set()
    if not journal_dir or not year:
        return names
    base = None
    try:
        for folder in sorted(os.listdir(journal_dir)):
            if player and not _same_session_folder(player, folder):
                continue
            cand = os.path.join(journal_dir, folder, "data")
            if os.path.isdir(cand):
                base = cand
                break
    except OSError:
        return names
    if not base:
        return names
    try:
        fns = os.listdir(base)
    except OSError:
        return names
    for fn in fns:
        m = re.fullmatch(r"raw_(\d{4})\.json", fn)
        if not m or int(m.group(1)) >= year:
            continue
        try:
            with open(os.path.join(base, fn), encoding="utf-8") as f:
                raw = json.load(f)
        except (OSError, ValueError):
            continue
        sm = raw.get("stock_market") or {}
        for c in sm.get("companies") or []:
            if c.get("kind") == "local" and c.get("name"):
                names.add(c["name"])
        for ev in sm.get("events") or []:
            for k in ("name", "acquirer", "target"):
                v = ev.get(k)
                if isinstance(v, str) and v:
                    names.add(v)
    return names


def _evolve_local_market(cands, prev_locals, target, year, country_name, cfg,
                         price_delta=None, prices=None, prev_goods=None, gm=None,
                         keep_quotes=False, style="east", state_scale=None,
                         raw_override=None, state_surnames=None,
                         used_extra=None, macro_ret=None):
    """地方企业年度演化 (确定性): 退市 → 并购 → 新设补足 → 行情续算。

    cands      本年 (州×商品) 产量候选行 (按产量降序, 含 value/profit);
    prev_locals 上年地方企业 (已 _coerce_local_registry);
    keep_quotes=True 时保留上年行情数值 (历史数据回填用), 仅重组名称/登记簿/事件;
    style      命名风格 ("east"/"west");
    state_scale 州产出规模 {sid: 值}, 供新设上市发行定价;
    raw_override {(state, good): 年涨跌小数} 时, 该企业本年 raw 直接取给定值
                (历史回填用, 保证与旧行情口径一致), 否则按价值模型计算;
    state_surnames 州本土文化姓氏池 (西方姓氏体用), 见 _state_homeland_surnames;
    used_extra 历史上用过的企业名集合 (含已退市/被并购者), 新设与并购改名均避让,
                防止同名个股跨年重现;
    macro_ret  宏观经济年化收益 (小数, _stock_macro_return), 缺省 0;
    开市之年 (prev_locals 为空) 不发生并购, 全部按新设上市处理。
    价值模型: 企业名下资产 (家乡 + 历次兼并的 (州×商品)) 的当年营收与利润
    决定基本面 (asset_gdp=Σgoods_sales, asset_profit=Σprofit_after_reserves),
    内在价值 fair 逐年续算, 现价向 fair×盈利水平加成 均值回归;
    商品价格只作短期情绪 (权重见 config)。
    返回 (companies, events)。"""
    events = []
    for c in prev_locals:
        _coerce_local_registry(c)
    cand_keys = {(r["state"], r["good"]) for r in cands}
    active = []
    for c in prev_locals:
        key = (c.get("state"), c.get("good"))
        if key not in cand_keys and not c.get("merges"):
            events.append(_ev_local_delisting(c, year, country_name))
            continue
        active.append(c)
    merged_keys = set()
    if prev_locals and len(active) >= 2:
        merger_p = float(cfg.get("stock_merger_chance", 0.5) or 0.5)
        ev_rng = random.Random("stock|events|%s|%s" % (year, country_name))
        all_names = ({c.get("name") for c in active if c.get("name")}
                     | set(used_extra or ()))

        def _pick_acquirer(pool):
            """收购方须为成立满一年的企业 (创始年当年不并购), 取现价最高者。"""
            eligible = [c for c in pool
                        if c.get("founded_year") not in (None, 0)
                        and c.get("founded_year") < year]
            if not eligible:
                return None, None
            ranked = sorted(eligible,
                            key=lambda c: -(float(c.get("price") or 0.0)))
            tgt = min(pool, key=lambda c: float(c.get("price") or 0.0))
            if ranked[0] is tgt and len(pool) > 1:
                tgt = sorted(pool, key=lambda c: float(c.get("price") or 0.0))[1]
            return ranked[0], tgt

        if ev_rng.random() < merger_p:
            acquirer, tgt = _pick_acquirer(active)
            if acquirer is not None and acquirer is not tgt:
                merged_keys.add((tgt.get("state"), tgt.get("good")))
                _apply_local_merger(acquirer, tgt, year, country_name, events,
                                    used_names=all_names, style=style,
                                    state_surnames=state_surnames)
                active.remove(tgt)
                if ev_rng.random() < 0.4 and len(active) >= 2:
                    a2, t2 = _pick_acquirer(active)
                    if a2 is not None and a2 is not t2:
                        merged_keys.add((t2.get("state"), t2.get("good")))
                        _apply_local_merger(a2, t2, year, country_name, events,
                                            used_names=all_names, style=style,
                                            state_surnames=state_surnames)
                        active.remove(t2)
    listed_keys = {(c.get("state"), c.get("good")) for c in active}
    used_names = ({c.get("name") for c in active if c.get("name")}
                  | set(used_extra or ()))
    new_rows = []
    for r in cands:
        if len(active) + len(new_rows) >= target:
            break
        key = (r["state"], r["good"])
        # 本年刚被兼并/退市的 (州×商品) 不再同年新设, 避免同名重复上市
        if key in listed_keys or key in merged_keys:
            continue
        nm = _unique_enterprise_name(style, r["state"], r["good"], year,
                                     used_names, state_surnames=state_surnames)
        used_names.add(nm)
        listed_keys.add(key)
        new_rows.append(dict(r, name=nm))
        if prev_locals:   # 开市之年的新设由总起行统一说明, 不单列事件
            goods_zh = r.get("zh") or r["good"]
            events.append({"year": year, "type": "new_listing", "name": nm,
                           "state": r["state"], "good": r["good"],
                           "desc": "%s（%s，主营%s产销）新设上市。"
                                   % (nm, r["state"], goods_zh)})

    def _new_listing_dict(r):
        """新设上市公司 dict: 按家乡州产出规模定发行价, 现价=发行价,
        资产清单=家乡 (州×商品), 内在价值=发行价。"""
        ip, shares, mcap = _ipo_params(r["name"], r.get("sid"), state_scale, cfg)
        ohlc, monthly = _stock_monthly_ohlc(r["name"], year, ip, ip, cfg)
        home = {"state": r["state"], "gid": r["gid"], "good": r["good"],
                "zh": r.get("zh") or r["good"]}
        return {
            "kind": "local", "name": r["name"], "state": r["state"],
            "industries": "%s产销" % (r.get("zh") or r["good"]),
            "goods_basket": r.get("zh") or r["good"],
            "gid": r["gid"], "good": r["good"],
            "enterprise_id": "local|%s|%s|%s" % (r["state"], r["good"], year),
            "founded_year": year,
            "name_history": [{"year": year, "name": r["name"]}],
            "merges": [],
            "assets": [home],
            "asset_gdp": round(r.get("sales") or 0.0, 2),
            "asset_profit": round(r.get("profit") or 0.0, 2),
            "fair_value": ip,
            "issue_price": ip, "shares": shares, "market_cap": mcap,
            "price": ip, "change_pct": None, "band": "新设上市",
            "note": "新设上市",
            "open": ohlc["open"] if ohlc else None,
            "high": ohlc["high"] if ohlc else None,
            "low": ohlc["low"] if ohlc else None,
            "close": ohlc["close"] if ohlc else None,
            "monthly": monthly,
        }

    comps = []
    if keep_quotes:
        for c in active:
            c.pop("_merged_assets", None)
            if all(c.get(k) is not None for k in ("open", "high", "low", "close")):
                ohlc = {k: c.get(k) for k in ("open", "high", "low", "close")}
                # 历史回填: 月K由 (年, 名称, 开, 收) 确定性重算
                _m_ohlc, monthly = _stock_monthly_ohlc(
                    c.get("name"), year, ohlc.get("open"), ohlc.get("close"), cfg)
            else:
                prev_price = float(c.get("price") or c.get("issue_price") or 100.0)
                ohlc, monthly = _stock_monthly_ohlc(
                    c.get("name"), year, prev_price, prev_price, cfg)
            comps.append(_local_company_dict(c, year, ohlc, monthly=monthly))
        for r in new_rows:
            comps.append(_new_listing_dict(r))
        return comps, events
    cand_sales = {(r["state"], r["good"]): r.get("sales", 0.0) for r in cands}
    cand_profit = {(r["state"], r["good"]): r.get("profit", 0.0) for r in cands}
    for c in active:
        gid = c.get("gid")
        key = (c.get("state"), c.get("good"))
        # ---- 价值模型基本面: 名下资产 (家乡 + 历次兼并的 (州×商品)) 的营收与利润 ----
        assets = c.get("assets") or [_registry_home_asset(c)]
        merged_now = c.get("_merged_assets") or []
        merged_keys = {(a.get("state"), a.get("good"))
                       for a in merged_now if a.get("state") and a.get("good")}
        asset_gdp_t = asset_profit_t = common_gdp = common_profit = 0.0
        for a in assets:
            if not a.get("state") or not a.get("good"):
                continue
            ak = (a["state"], a["good"])
            asset_gdp_t += cand_sales.get(ak, 0.0)
            asset_profit_t += cand_profit.get(ak, 0.0)
            if ak not in merged_keys:      # 有机口径: 不含本年新并入资产
                common_gdp += cand_sales.get(ak, 0.0)
                common_profit += cand_profit.get(ak, 0.0)
        prev_gdp = c.get("asset_gdp")
        prev_profit = c.get("asset_profit")
        prev_price = float(c.get("price") or c.get("issue_price") or 0.0)
        if prev_price <= 0:
            prev_price = float(c.get("issue_price") or 1.0)
        merger_value = asset_gdp_t - common_gdp
        g_fund = _stock_fund_growth(common_gdp, common_profit, prev_gdp,
                                    prev_profit, cfg, merger_value=merger_value,
                                    prev_total=float(prev_gdp or 0.0))
        margin = (asset_profit_t / asset_gdp_t) if asset_gdp_t > 0 else None
        fair_prev = float(c.get("fair_value") or prev_price)
        fair, fair_target = _stock_fair_value(fair_prev, g_fund, margin, cfg)
        c.pop("_merged_assets", None)      # 本年临时登记, 不随登记簿持久化
        d = price_delta(gid) if price_delta else 0.0
        rnd = random.Random("%s|stock|local|%s" % (year, c.get("name")))
        noise = rnd.uniform(-_STOCK_NOISE_SPREAD, _STOCK_NOISE_SPREAD)
        if raw_override and key in raw_override:
            raw = max(-_STOCK_YOY_CLAMP, min(_STOCK_YOY_CLAMP,
                                             float(raw_override[key])))
            # 回填年 (无基本面数据): fair 跟随市价, 避免次年价值模型对陈旧
            # fair 产生虚假均值回归
            fair = prev_price * (1.0 + raw)
            fair_target = fair
        else:
            raw = _stock_value_return(fair_target, prev_price, macro_ret, d,
                                      noise, cfg)
        price = prev_price * (1.0 + raw)
        ohlc, monthly = _stock_monthly_ohlc(c.get("name"), year,
                                            prev_price, price, cfg)
        note = None
        if c.get("renamed_year") == year:
            note = "本年改名%s" % c.get("name")
        comps.append(_local_company_dict(
            c, year, ohlc, monthly=monthly, price=round(price, 2),
            change_pct=round(raw * 100.0, 1), note=note,
            assets=assets, asset_gdp=round(asset_gdp_t, 2),
            asset_profit=round(asset_profit_t, 2),
            fair_value=round(fair, 2)))
    for r in new_rows:
        comps.append(_new_listing_dict(r))
    return comps, events


def _local_company_dict(c, year, ohlc, monthly=None, price=None, change_pct=None,
                        note=None, assets=None, asset_gdp=None,
                        asset_profit=None, fair_value=None):
    """把登记簿里的地方企业行转为输出 company dict。
    note 只用于本年新设/本年改名等一次性信息, 不沿用上年 note
    (修复「新设上市」跨年携带问题)。"""
    return {
        "kind": "local", "name": c.get("name"), "state": c.get("state"),
        "industries": c.get("industries") or c.get("goods_basket") or "地方产业",
        "goods_basket": c.get("goods_basket"), "gid": c.get("gid"),
        "good": c.get("good"),
        "enterprise_id": c.get("enterprise_id"),
        "founded_year": c.get("founded_year"),
        "name_history": c.get("name_history"),
        "merges": c.get("merges"),
        "assets": assets if assets is not None
                  else (c.get("assets") or [_registry_home_asset(c)]),
        "asset_gdp": asset_gdp if asset_gdp is not None else c.get("asset_gdp"),
        "asset_profit": asset_profit if asset_profit is not None
                        else c.get("asset_profit"),
        "fair_value": fair_value if fair_value is not None else c.get("fair_value"),
        "issue_price": c.get("issue_price"),
        "shares": c.get("shares"),
        "market_cap": c.get("market_cap"),
        "price": round(price, 2) if price is not None
                 else (round(float(c.get("price")
                                   or c.get("issue_price") or 0.0), 2)),
        "change_pct": change_pct if change_pct is not None else c.get("change_pct"),
        "band": _stock_band(change_pct if change_pct is not None
                            else c.get("change_pct")),
        "note": note,
        "open": ohlc["open"] if ohlc else None,
        "high": ohlc["high"] if ohlc else None,
        "low": ohlc["low"] if ohlc else None,
        "close": ohlc["close"] if ohlc else None,
        "monthly": monthly if monthly is not None else (c.get("monthly") or []),
    }


def _trend_last(trend):
    """趋势通道最后值; 无数据返回 None。"""
    if not isinstance(trend, dict):
        return None
    for _k, ch in (trend.get("channels") or {}).items():
        v = ch.get("values") if isinstance(ch, dict) else None
        if v:
            try:
                return float(v[-1])
            except (TypeError, ValueError, IndexError):
                return None
    return None


def _trend_yoy(trend):
    """趋势通道内「最近值 vs 约一年前采样点」同比 (%); 无数据返回 None。"""
    if not isinstance(trend, dict):
        return None
    vals = None
    for _k, ch in (trend.get("channels") or {}).items():
        v = ch.get("values") if isinstance(ch, dict) else None
        if v:
            vals = v
            break
    if not vals or len(vals) < 2:
        return None
    sr = trend.get("sample_rate") or 0
    step = max(1, int(round(365 / sr))) if sr else 13
    try:
        last = float(vals[-1])
        prev = float(vals[-1 - step]) if len(vals) > step else float(vals[0])
    except (TypeError, ValueError, IndexError):
        return None
    if last == 0 or prev == 0:
        return None
    return (last - prev) / abs(prev) * 100.0


_BUILDING_GOODS_CACHE = None


def _load_building_goods_map():
    """建筑类型 → 产出/消耗商品 (解析全部建筑生产方法, 含原料/农业, 缓存)。"""
    global _BUILDING_GOODS_CACHE
    if _BUILDING_GOODS_CACHE is not None:
        return _BUILDING_GOODS_CACHE
    import glob as _glob
    building_types = {}
    for d in _game_dirs(BUILDINGS_DIR, "common/buildings"):
        for fn in _glob.glob(os.path.join(d, "*.txt")):
            try:
                text = open(fn, encoding="utf-8-sig", errors="replace").read()
            except Exception:
                continue
            for name, body in _parse_braced_blocks(text):
                if not name.startswith("building_"):
                    continue
                pmgs = re.search(r"\bproduction_method_groups\s*=\s*\{(.*?)\}",
                                 body, re.S)
                building_types[name] = (re.findall(r"([a-z0-9_]+)", pmgs.group(1))
                                        if pmgs else [])
    pmg_to_pms = {}
    for d in _game_dirs(PMG_DIR, "common/production_method_groups"):
        for fn in _glob.glob(os.path.join(d, "*.txt")):
            try:
                text = open(fn, encoding="utf-8-sig", errors="replace").read()
            except Exception:
                continue
            for name, body in _parse_braced_blocks(text):
                m = re.search(r"\bproduction_methods\s*=\s*\{(.*?)\}", body, re.S)
                if m:
                    pmg_to_pms[name] = re.findall(r"([a-z0-9_]+)", m.group(1))
    pm_io = {}
    for d in _game_dirs(PM_DIR, "common/production_methods"):
        for fn in _glob.glob(os.path.join(d, "*.txt")):
            try:
                text = open(fn, encoding="utf-8-sig", errors="replace").read()
            except Exception:
                continue
            for name, body in _parse_braced_blocks(text):
                ins, outs = set(), set()
                for m in re.finditer(r"goods_input_([a-z0-9_]+)_add\s*=\s*(-?[0-9.]+)",
                                     body):
                    try:
                        if float(m.group(2)) > 0:
                            ins.add(m.group(1))
                    except ValueError:
                        pass
                for m in re.finditer(r"goods_output_([a-z0-9_]+)_add\s*=\s*(-?[0-9.]+)",
                                     body):
                    try:
                        if float(m.group(2)) > 0:
                            outs.add(m.group(1))
                    except ValueError:
                        pass
                if ins or outs:
                    pm_io[name] = {"inputs": ins, "outputs": outs}
    out = {}
    for bname, pms in building_types.items():
        ins, outs = set(), set()
        for pmg in pms:
            for pm in pmg_to_pms.get(pmg, []):
                io2 = pm_io.get(pm)
                if io2:
                    ins |= io2["inputs"]
                    outs |= io2["outputs"]
        if ins or outs:
            out[bname] = {"inputs": sorted(ins), "outputs": sorted(outs)}
    _BUILDING_GOODS_CACHE = out
    return out


def _companies_database(melted):
    """companies.database → {公司id: 公司对象}。

    存档里 "companies" 字符串可能先出现在 UI 状态对象里 (假阳性, 如
    "companies"},"flags":...), 故优先匹配真正的结构键 "companies":{"database"
    (rakaly 输出为紧凑 JSON, 与下方 _IDOBJ 无空格假设一致)。"""
    out = {}
    idx = melted.find(b'"companies":{"database"')
    if idx < 0:
        idx = melted.find(b'"companies"')
    if idx < 0:
        return out
    end = _object_end(melted, melted.find(b'{', idx))
    db = melted.find(b'"database"', idx)
    if db < 0:
        return out
    _IDOBJ = re.compile(rb'"(\d+)":\{')
    j = melted.find(b'{', db)
    while True:
        m = _IDOBJ.search(melted, j, end - 1)
        if not m:
            break
        ob2 = m.start() + len(m.group(0)) - 1
        raw, e2 = extract_json_object(melted, ob2)
        if not raw:
            break
        try:
            obj = json.loads(raw)
        except Exception:
            j = e2
            continue
        if isinstance(obj, dict) and obj.get("company_type"):
            out[int(m.group(1))] = obj
        j = e2
    return out


def _company_charters_map(melted):
    """company_charters.database → {特许状id: 对象}。

    公司对象内的 "company_charters" 字段 (列表) 会先于数据库出现, 故优先匹配
    真正的结构键 "company_charters":{"database"。"""
    out = {}
    idx = melted.find(b'"company_charters":{"database"')
    if idx < 0:
        idx = melted.find(b'"company_charters"')
    if idx < 0:
        return out
    end = _object_end(melted, melted.find(b'{', idx))
    db = melted.find(b'"database"', idx)
    if db < 0:
        return out
    _IDOBJ = re.compile(rb'"(\d+)":\{')
    j = melted.find(b'{', db)
    while True:
        m = _IDOBJ.search(melted, j, end - 1)
        if not m:
            break
        ob2 = m.start() + len(m.group(0)) - 1
        raw, e2 = extract_json_object(melted, ob2)
        if not raw:
            break
        try:
            obj = json.loads(raw)
        except Exception:
            j = e2
            continue
        if isinstance(obj, dict) and obj.get("company"):
            out[int(m.group(1))] = obj
        j = e2
    return out


def _company_goods_basket(company_obj, gm):
    """公司商品篮子: {gid: 权重}。产出 +1, 消耗 -0.3, 按建筑类型规模加权。"""
    order = gm.get("order") or []
    gid_of = {g: i for i, g in enumerate(order)}
    bmap = _load_building_goods_map()
    types = []
    for t in (company_obj.get("building_type_trensds") or []):
        if isinstance(t, dict) and t.get("type"):
            scale = _trend_last(t.get("trend"))
            types.append((t["type"], scale if scale and scale > 0 else 1.0))
    if not types:
        return None
    weights = {}
    for btype, scale in types:
        info = bmap.get(btype) or {}
        for g in info.get("outputs") or []:
            gid = gid_of.get(g)
            if gid is not None:
                weights[gid] = weights.get(gid, 0.0) + 1.0 * scale
        for g in info.get("inputs") or []:
            gid = gid_of.get(g)
            if gid is not None:
                weights[gid] = weights.get(gid, 0.0) - 0.3 * scale
    if not weights:
        return None
    return weights


_COMPANY_NAME_TEMPLATE_RE = re.compile(r"[\[\]$]|GetName|GetAdjective|DYNAMIC_NAME|TYPE_NAME")

def _company_display_name(cobj, loc):
    """公司显示名解析 (优先级): 玩家自定义名 custom_name → 存档 name 字段
    (仅当能在本地化中解析出无运行时占位符的干净名字) → company_type 本地化名。

    V3 玩家自建公司时 name 存的是动态名模板键 (如 dynamic_company_name_state_2,
    本地化值形如 [STATE_REGION.GetNameNoFormatting]$DYNAMIC_NAME_TAG$$TYPE_NAME$,
    含脚本占位符, 静态不可解析, 须跳过); 玩家在游戏内改名后存档写入
    custom_name (原样字符串, 如 达能集团), 应优先采用。"""
    custom = cobj.get("custom_name")
    if isinstance(custom, str) and custom.strip():
        return custom.strip()
    ctype = cobj.get("company_type")
    fallback = loc.get(ctype, ctype) if ctype else "未知公司"
    nm = cobj.get("name")
    if isinstance(nm, str) and nm.strip() and nm != ctype:
        resolved = loc.get(nm.strip(), nm.strip())
        if not _COMPANY_NAME_TEMPLATE_RE.search(resolved):
            return resolved
    return fallback


def _company_industries_zh(company_obj, loc, charters):
    """公司主营行业中文名 (特许行业建筑类型 + 经营建筑类型, 取前 3)。"""
    names = []
    seen = set()
    for cid in (company_obj.get("company_charters") or []):
        ch = charters.get(cid) or {}
        ident = ch.get("identity") or {}
        bt = ident.get("building_type")
        if bt and bt not in seen:
            seen.add(bt)
            names.append(loc.get(bt, bt))
    for t in (company_obj.get("building_type_trensds") or []):
        if isinstance(t, dict) and t.get("type") and t["type"] not in seen:
            seen.add(t["type"])
            names.append(loc.get(t["type"], t["type"]))
    return "、".join(names[:3]) if names else None


def _prosperity_band(prosperity):
    if not isinstance(prosperity, (int, float)):
        return None
    if prosperity >= 80:
        return "景气鼎盛"
    if prosperity >= 60:
        return "经营兴旺"
    if prosperity >= 40:
        return "景气平平"
    if prosperity >= 20:
        return "经营艰难"
    return "景气萎靡"


def _stock_band(pct):
    if pct is None:
        return "新设上市"
    for lo, zh in _STOCK_BAND_ZH:
        if pct < lo:
            return zh
    return _STOCK_BAND_MAX


def _price_delta(gid, prices, prev_goods, gm):
    """商品价格年变动 (回退市价/基准价-1 作为首年动量代理)。"""
    if gid is None:
        return 0.0
    p_now = prices.get(gid)
    p_prev = prev_goods.get(str(gid))
    if isinstance(p_now, (int, float)) and isinstance(p_prev, (int, float)) and p_prev:
        return (p_now - p_prev) / p_prev
    order = gm.get("order") or []
    if 0 <= gid < len(order):
        cost = gm.get("cost", {}).get(order[gid])
        if isinstance(p_now, (int, float)) and cost:
            return (p_now - cost) / cost
    return 0.0


def _local_enterprise_candidates(melted, ctx, snap, gm):
    """按 (州×商品) 产量排序的地方企业候选 (确定性: 平手按州名+商品名)。
    同时返回州级产出规模 {sid: 建筑产出价值合计} (存档无州级GDP, 作发行定价代理)。
    候选行附带该 (州×商品) 的建筑营收合计 (sales=goods_sales) 与利润合计
    (profit=profit_after_reserves, 均按各产出商品价值占比分摊), 供股市价值
    模型作「资产GDP/盈利能力」口径: 营收为收入代理, 利润率 = profit/sales。"""
    order = gm.get("order") or []
    zh = gm.get("zh") or {}
    state_ids = _pool_state_ids(snap)
    by_state, bmap, objs = ctx.buildings_index(state_ids)
    rows = []
    state_scale = {}
    for sid in state_ids:
        prod = {}
        sales = {}
        profit = {}
        scale = 0.0
        for bid in by_state.get(sid, []):
            obj = objs.get(bid) or {}
            og = ((obj.get("output_goods") or {}).get("goods") or {})
            items = []
            total = 0.0
            for gid_s, v in og.items():
                try:
                    gid = int(gid_s)
                    val = float((v or {}).get("value") or 0)
                except (TypeError, ValueError):
                    continue
                if val <= 0:
                    continue
                items.append((gid, val))
                total += val
            if not items:
                continue
            scale += total
            gs = obj.get("goods_sales")
            bsales = float(gs) if isinstance(gs, (int, float)) else 0.0
            bp = obj.get("profit_after_reserves")
            bprofit = float(bp) if isinstance(bp, (int, float)) else 0.0
            for gid, val in items:
                if not (0 <= gid < len(order)) or order[gid] not in zh:
                    continue
                prod[gid] = prod.get(gid, 0.0) + val
                share = (val / total) if total > 0 else 0.0
                sales[gid] = sales.get(gid, 0.0) + bsales * share
                profit[gid] = profit.get(gid, 0.0) + bprofit * share
        state_scale[sid] = scale
        st_zh = ctx.state_zh(sid) or "未知州"
        for gid, val in prod.items():
            key = order[gid]
            rows.append({"state": st_zh, "sid": sid, "gid": gid,
                         "good": key, "zh": zh.get(key, key), "value": val,
                         "sales": round(sales.get(gid, 0.0), 2),
                         "profit": round(profit.get(gid, 0.0), 2)})
    rows.sort(key=lambda r: (-r["value"], r["state"], r["zh"]))
    return rows, state_scale


def _local_enterprise_name(state_zh, good_key):
    suffix = _LOCAL_ENTERPRISE_SUFFIX.get(good_key, _LOCAL_ENTERPRISE_SUFFIX_DEFAULT)
    return f"{state_zh}{suffix}"


_STOCK_OHLC_SPREAD = 0.10  # 兼容旧口径: 年K线影线最大随机幅度 (±10%, 仅旧路径回退用)
_STOCK_NOISE_SPREAD = 0.05   # 价值模型年度确定性扰动 (±5%)
_STOCK_MARGIN_REF = 0.10     # 盈利水平加成基准利润率 (10%)
_STOCK_FUND_CLAMP = 0.45     # 基本面年增长钳制 (与年涨跌同宽 ±45%)
_STOCK_MONTHLY_NOISE = 0.06  # 月K月度噪声幅度 (±6%, 用户拍板: 年内路径较颠簸)
_STOCK_MONTHLY_WICK = 0.05   # 月K影线最大随机幅度 (±5%, 用户拍板)
# 月换手率模型 (2026-09, 股市图成交量副图用): 游戏存档只提供公司股本与年度行情,
# 没有成交记录, 与价格路径同属「程序模拟口径」(见 _stock_monthly_ohlc 文档)。
# 换手率 = base × (1 + k×|当月涨跌|) × (1 + 噪声), 与价格路径同源、同年同股稳定;
# 阅读页再乘公司股本得「成交量(股)」, 交易所指数按在册公司股本合计。
_STOCK_TURNOVER_BASE = 0.02   # 平常月换手率 (2%)
_STOCK_TURNOVER_K = 3.0       # 波动放大系数 (当月涨跌 10% → 换手约 1.3 倍)
_STOCK_TURNOVER_NOISE = 0.35  # 换手率月度噪声 (±35%)


def _stock_monthly_ohlc(name, year, open_, close_, cfg=None):
    """12 根月K线 → 年K线聚合 (可控随机数, 确定性种子, 2026-08-23 新增)。

    年涨跌 raw = close_/open_-1 不再一次性外扩影线, 而是拆成 12 个月的路径:
      1) 种子取 12 个噪声 ε_i ∈ U(-noise, +noise) (月K噪声, 可配置);
      2) 对数价格布朗桥: log c_i = log open + (i/12)·log(1+raw) + B_i,
         B_i = W_i - (i/12)·W_12, W 为 ε 的累积和 → B_0 = B_12 = 0,
         **末月收盘恒等于 close_, 月因子复利合成精确等于年涨跌** (望远镜求和);
      3) 月K线: 开=上月收, 收=c_i, 影线在开收外 ±wick 种子外扩;
      4) 年K聚合: open=首月开(=上年收盘), close=末月收(=现价, 取整 1 位小数
         后与原 round(close_,1) 逐位一致), high=max(月高), low=min(月低)。
    返回 (annual_dict, monthly_list); open/close 缺失或非正时返回 (None, [])。
    行情本身是程序模拟口径, 月K与年K均由种子决定, 同年同股稳定可复现。
    每月另带 "turnover" 月换手率 (同为程序模拟口径, 见 _STOCK_TURNOVER_BASE):
    阅读页乘公司股本即为成交量(股); 游戏存档本身不含成交记录。"""
    if open_ is None or close_ is None or open_ <= 0 or close_ <= 0:
        return None, []
    if cfg is None:
        try:
            cfg = _journal.load_config()
        except Exception:
            cfg = {}
    noise = float(cfg.get("stock_monthly_noise",
                          _STOCK_MONTHLY_NOISE) or _STOCK_MONTHLY_NOISE)
    wick = float(cfg.get("stock_monthly_wick_spread",
                         _STOCK_MONTHLY_WICK) or _STOCK_MONTHLY_WICK)
    rnd = random.Random(f"{year}|stock|monthly|{name}")
    eps = [rnd.uniform(-noise, noise) for _ in range(12)]
    w = [0.0]
    for e in eps:
        w.append(w[-1] + e)
    w12 = w[12]
    span = math.log(close_ / open_)
    log_open = math.log(open_)
    monthly = []
    prev = open_
    for i in range(1, 13):
        bridge = w[i] - (i / 12.0) * w12
        c = math.exp(log_open + span * (i / 12.0) + bridge)
        wup = rnd.uniform(0.0, wick)
        wdn = rnd.uniform(0.0, wick)
        hi = max(prev, c) * (1.0 + wup)
        lo = min(prev, c) * (1.0 - wdn)
        monthly.append({
            "m": i,
            "open": round(prev, 2),
            "high": round(hi, 2),
            "low": round(lo, 2),
            "close": round(c, 2),
        })
        prev = c
    _attach_turnover(name, year, monthly, cfg)
    annual = {
        "open": round(open_, 1),
        "close": round(close_, 1),
        "high": round(max(x["high"] for x in monthly), 1),
        "low": round(min(x["low"] for x in monthly), 1),
    }
    return annual, monthly


def _attach_turnover(name, year, monthly, cfg=None):
    """给月K序列补月换手率 (程序模拟口径, 就地写 "turnover")。

    公式: turnover_i = base × (1 + k×|当月涨跌|) × (1 + 噪声), 钳制 0.2%~60%;
    噪声取种子 `{年}|stock|turnover|{名称}` 的同一序列。
    只依赖月K的收盘路径, 因此**已落盘的月K也能用本函数补算** (见
    tools/backfill_stock_turnover.py), 与快照抽取期算出的值一致。
    游戏存档不含成交记录: 成交量 = 本换手率 × 公司股本, 由阅读页换算显示。"""
    if not monthly:
        return monthly
    if cfg is None:
        try:
            cfg = _journal.load_config()
        except Exception:
            cfg = {}
    to_base = float(cfg.get("stock_monthly_turnover_base",
                            _STOCK_TURNOVER_BASE) or _STOCK_TURNOVER_BASE)
    to_k = float(cfg.get("stock_monthly_turnover_k",
                         _STOCK_TURNOVER_K) or _STOCK_TURNOVER_K)
    to_noise = float(cfg.get("stock_monthly_turnover_noise",
                             _STOCK_TURNOVER_NOISE) or _STOCK_TURNOVER_NOISE)
    trnd = random.Random(f"{year}|stock|turnover|{name}")
    prev = monthly[0].get("open") or 0.0
    for mo in monthly:
        c = mo.get("close")
        ret = abs(c - prev) / prev if (prev and c is not None) else 0.0
        turn = (to_base * (1.0 + to_k * ret)
                * (1.0 + trnd.uniform(-to_noise, to_noise)))
        mo["turnover"] = round(min(0.6, max(0.002, turn)), 5)
        if c is not None:
            prev = c
    return monthly


def _stock_ohlc(name, year, open_, close_):
    """兼容旧接口: 仅返回年K四值 (由月K聚合而来, 与 _stock_monthly_ohlc 一致)。"""
    annual, _monthly = _stock_monthly_ohlc(name, year, open_, close_)
    return annual


def _safe_growth(cur, prev, fallback=0.0):
    """同比相对变化 (cur/prev-1); 数据缺失/不可比时回退 fallback (确定性)。"""
    if isinstance(cur, (int, float)) and isinstance(prev, (int, float)) \
            and prev > 0 and cur > 0:
        return cur / prev - 1.0
    return fallback


def _stock_macro_return(snap, prev_snap, prices, prev_goods):
    """宏观经济年化收益 (小数): 0.5×国家GDP同比 + 0.3×生活水平变动 + 0.2×市场通胀,
    钳制 ±30%。prev_snap 缺失 (开市年) 时全为 0。"""
    gdp_yoy = 0.0
    gdp = snap.get("gdp")
    prev_gdp = (prev_snap or {}).get("gdp")
    if isinstance(gdp, (int, float)) and isinstance(prev_gdp, (int, float)) \
            and prev_gdp > 0:
        gdp_yoy = (gdp - prev_gdp) / prev_gdp
    sol_ret = 0.0
    sol = snap.get("sol")
    prev_sol = (prev_snap or {}).get("sol")
    if isinstance(sol, (int, float)) and isinstance(prev_sol, (int, float)):
        # 生活水平每 +1 视为 +5% 宏观顺风, 钳制 ±15%
        sol_ret = max(-0.15, min(0.15, (sol - prev_sol) * 0.05))
    infl = 0.0
    ds = []
    for k, v in (prices or {}).items():
        pv = (prev_goods or {}).get(str(k))
        if isinstance(v, (int, float)) and isinstance(pv, (int, float)) and pv:
            ds.append((v - pv) / pv)
    if ds:
        infl = sum(ds) / len(ds)
    return max(-0.30, min(0.30, 0.5 * gdp_yoy + 0.3 * sol_ret + 0.2 * infl))


def _company_asset_financials(melted, cobj):
    """国家级公司名下资产: 总部建筑 (cobj.building) 的 assets 列表 → 旗下生产建筑,
    汇总营收 (asset_gdp = Σ goods_sales) 与净利润 (asset_profit,
    profit_after_reserves)。无总部建筑/无资产/全无数据时返回 (None, None),
    由调用方回退旧口径。"""
    bid = cobj.get("building")
    if not isinstance(bid, int):
        return None, None
    hq = _building_object(melted, bid) or {}
    rows = _company_asset_buildings(melted, hq, bid)
    if not rows:
        return None, None
    gdp = profit = 0.0
    for _oid, aid, _oe in rows:
        b = _building_object(melted, aid) or {}
        gs = b.get("goods_sales")
        if isinstance(gs, (int, float)) and gs > 0:
            gdp += gs
        pv = b.get("profit_after_reserves")
        if isinstance(pv, (int, float)):
            profit += pv
    if gdp <= 0 and profit == 0:
        return None, None
    return gdp, profit


def _stock_fund_growth(organic_gdp, organic_profit, prev_gdp, prev_profit, cfg,
                       merger_value=None, prev_total=None):
    """基本面年增长 g_fund (小数, 价值模型核心):
    有机口径 (不含本年新并入资产) 的 资产GDP同比×权重 + 资产利润同比×(1-权重),
    数据不可比时以另一项/0 回退; 兼并当年另加有界资产扩张溢价
    权重×min(新并入资产/上年资产, 1); 钳制 ±45%。"""
    w = float(cfg.get("stock_fund_gdp_weight", 0.6) or 0.6)
    w = max(0.0, min(1.0, w))
    gdp_g = _safe_growth(organic_gdp, prev_gdp, 0.0)
    prof_g = _safe_growth(organic_profit, prev_profit, gdp_g)
    g = w * gdp_g + (1.0 - w) * prof_g
    boost_w = float(cfg.get("stock_merger_boost_weight", 0.25) or 0.25)
    if merger_value is not None and prev_total and prev_total > 0 \
            and merger_value > 0:
        g += boost_w * min(merger_value / prev_total, 1.0)
    return max(-_STOCK_FUND_CLAMP, min(_STOCK_FUND_CLAMP, g))


def _stock_fair_value(fair_prev, g_fund, margin, cfg):
    """内在价值 (fair) 与均值回归目标 (target)。

    fair = fair_prev×(1+g_fund): 资产GDP+盈利驱动的基本面价值;
    target = fair×[1 + 权重×(利润率-基准10%)]: 盈利水平加成只作「水平」调整
    (P/E 效应: 高利润率企业永久享受溢价), 不参与复利, 价格经均值回归向其靠拢。"""
    fair = fair_prev * (1.0 + g_fund)
    prem = 0.0
    if isinstance(margin, (int, float)):
        margin_w = float(cfg.get("stock_margin_weight", 1.0) or 1.0)
        prem = margin_w * (margin - _STOCK_MARGIN_REF)
    return fair, fair * (1.0 + prem)


def _stock_value_return(target, prev_price, macro_ret, price_delta, noise, cfg):
    """价值模型年涨跌 (小数): 均值回归×权重 + 宏观×权重 + 商品价格×权重 + 扰动,
    钳制 ±45%。商品价格仅作短期情绪, 非主驱动。"""
    revert_w = float(cfg.get("stock_revert_weight", 0.3) or 0.3)
    macro_w = float(cfg.get("stock_macro_weight", 0.25) or 0.25)
    price_w = float(cfg.get("stock_price_weight", 0.10) or 0.10)
    raw = revert_w * (target / prev_price - 1.0) if prev_price > 0 else 0.0
    raw += macro_w * (macro_ret or 0.0)
    raw += price_w * (price_delta or 0.0)
    raw += noise or 0.0
    return max(-_STOCK_YOY_CLAMP, min(_STOCK_YOY_CLAMP, raw))


def _exchange_index_ohlc(comps, prev_stock, year, cfg=None):
    """市值加权链式交易所指数 + 年K线 (开市年 100, 此后逐年链式, 自开市起连续)。

    指数_t = 指数_{t-1} × Σ(现价×股数)[两市共存] / Σ(上年现价×股数)[两市共存];
    新上市标的按发行价并入次年起权重, 退市剔除; 某年无共存标的时持平 (保连续)。
    年K高/低由 12 根月K聚合 (与个股同口径), 另附 monthly 月K序列。
    返回 {"open","high","low","close","change_pct","monthly"}。"""
    prev_comps = (prev_stock or {}).get("companies") or []
    prev_price = {c.get("name"): (c.get("price") or c.get("close"))
                  for c in prev_comps if c.get("name")}
    prev_ex = (prev_stock or {}).get("exchange_index") or {}
    prev_close = prev_ex.get("close") if isinstance(prev_ex, dict) else None
    num = den = 0.0
    for c in comps:
        nm = c.get("name")
        pp = prev_price.get(nm)
        pn = c.get("price")
        sh = c.get("shares")
        if nm and pp and pn and sh:
            num += pn * sh
            den += pp * sh
    if not prev_stock:
        idx = 100.0
    elif prev_close and den > 0 and num > 0:
        idx = prev_close * num / den
    else:
        idx = prev_close if prev_close else 100.0
    change = ((idx / prev_close) - 1.0) * 100.0 if prev_close else None
    ohlc, monthly = _stock_monthly_ohlc("exchange_index", year,
                                        prev_close or 100.0, idx, cfg)
    return {
        "open": ohlc["open"] if ohlc else None,
        "high": ohlc["high"] if ohlc else None,
        "low": ohlc["low"] if ohlc else None,
        "close": round(idx, 2),
        "change_pct": round(change, 2) if change is not None else None,
        "monthly": monthly,
    }


def _stock_market_data(melted, snap, ctx, country, cid, prev_snap=None,
                       journal_dir=None):
    """股市动态数据 (国家级公司 + 地方企业), 无科技/无公司时返回 None。

    国家级公司: companies.database 中属于本国的公司 (玩家创建/特许公司);
    地方企业: 按 (州×商品) 生产量生成, 上年已创建者保留;
    价值模型 (v10): 企业名下资产 (地方企业=家乡+历次兼并的 (州×商品);
    国家级公司=总部 building.assets 旗下建筑) 的营收 (asset_gdp=Σgoods_sales)
    与净利润 (asset_profit) 决定基本面增长, 内在价值 fair 逐年续算,
    现价向 fair×盈利水平加成 均值回归; 宏观 (GDP/生活水平/市场通胀) 与
    商品价格只作次要影响, 年涨跌钳制 ±45%;
    每股为真实股价: 新设上市按家乡州产出规模定价
    (发行价 = 州产出规模×系数 ÷ 发行股数), 现价按年涨跌续算;
    交易所指数为市值加权链式 (开市年 100, 自开市年起逐年连续)。
    journal_dir 提供时, 新设/改名避让历史上用过的本地企业名 (防同名个股);
    结果携带 used_names (全部用过的本地企业名), 随快照/raw 跨年持久化。
    """
    try:
        _cfg = _journal.load_config()
    except Exception:
        _cfg = {}
    if not _cfg.get("stock_market_enabled", True):
        return None
    if "stock_exchange" not in (snap.get("tech_keys") or []):
        return None
    year = snap.get("year") or 0
    loc = _load_loc_all()
    gm = build_goods_map()
    order = gm.get("order") or []
    zh = gm.get("zh") or {}
    prices = _market_price_map(melted, country) or {}
    prev_stock = (prev_snap or {}).get("stock_market") or {}
    prev_goods = prev_stock.get("goods_prices") or {}
    macro_ret = _stock_macro_return(snap, prev_snap, prices, prev_goods)
    prev_quote = {}
    for c in prev_stock.get("companies") or []:
        if c.get("name"):
            prev_quote[c["name"]] = c
        if c.get("cid") is not None:
            prev_quote.setdefault(str(c["cid"]), c)
    country_name = (country or {}).get("name") or snap.get("player") or "未知"
    style = _country_enterprise_style(country_name)
    # 地方企业候选 + 州产出规模 (先算, 供国家级公司新设上市定价共用)
    target = int(_cfg.get("stock_local_enterprise_count", 6) or 6)
    cands, state_scale = _local_enterprise_candidates(melted, ctx, snap, gm)
    # 西方姓氏体: 州本土文化姓氏池 (仅非东亚国家需要)
    state_surnames = (_state_homeland_surnames(melted, ctx, snap)
                      if style == "west" else None)
    comps = []
    charters = _company_charters_map(melted)
    # 国家级公司 CEO: 公司对象 ceo 字段 (角色id) → 中文名, 批量解析一次。
    # 供股市动态「总裁为X」与政界动态「统治者兼某公司总裁」联动 (2026-08-25)。
    _all_comps = _companies_database(melted)
    ceo_names = {}
    _ceo_ids = [cobj.get("ceo") for cobj in _all_comps.values()
                if cobj.get("country") == cid and isinstance(cobj.get("ceo"), int)]
    if _ceo_ids:
        _chars = _character_index(melted, _ceo_ids, ctx)
        for _cid2, _cobj in _all_comps.items():
            if _cobj.get("country") != cid:
                continue
            _ceo = _cobj.get("ceo")
            if isinstance(_ceo, int) and (_chars.get(_ceo) or {}).get("name"):
                ceo_names[_cid2] = _chars[_ceo]["name"]
    for cid2, cobj in _all_comps.items():
        if cobj.get("country") != cid:
            continue
        ctype = cobj.get("company_type")
        name = _company_display_name(cobj, loc)
        weights = _company_goods_basket(cobj, gm)
        deltas = []
        for gid, w in (weights or {}).items():
            deltas.append((w, _price_delta(gid, prices, prev_goods, gm)))
        total_w = sum(abs(w) for w, _ in deltas)
        basket_delta = (sum(w * d for w, d in deltas) / total_w) if total_w else 0.0
        biz = _trend_yoy(cobj.get("profit_trend"))
        if biz is None:
            prosperity = cobj.get("prosperity")
            biz = ((prosperity - 50) / 2.0
                   if isinstance(prosperity, (int, float)) else 0.0)
        else:
            biz = biz / 100.0
        rnd = random.Random(f"{year}|stock|{cid2}")
        prev_q = (prev_quote.get(str(cid2))
                  or prev_quote.get(name)
                  or prev_quote.get(loc.get(ctype, ctype) if ctype else None)
                  or {})
        home_sid = None
        st_region = cobj.get("state_region")
        if st_region is not None and str(st_region).strip().isdigit():
            home_sid = int(st_region)
        elif st_region:
            # state_region 是区域模板键 (如 STATE_WALLONIA): 在本国州中按 region 反查
            for s in (snap.get("states") or []):
                if ctx.state_region_key(s.get("id")) == st_region:
                    home_sid = s.get("id")
                    break
        if home_sid is None:
            home_sid = snap.get("capital_id")
        prev_price = prev_q.get("price")
        if isinstance(prev_price, (int, float)) and prev_price > 0:
            # ---- 价值模型: 基本面 (旗下资产产出+利润) 决定 fair, 价格均值回归 ----
            asset_gdp, asset_profit = _company_asset_financials(melted, cobj)
            if asset_gdp is not None and asset_gdp > 0:
                g_fund = _stock_fund_growth(
                    asset_gdp, asset_profit, prev_q.get("asset_gdp"),
                    prev_q.get("asset_profit"), _cfg)
                margin = (asset_profit / asset_gdp) if asset_gdp > 0 else None
            else:
                # 无资产数据 (总部缺失/无旗下建筑): 回退景气+商品篮子口径
                g_fund = max(-_STOCK_FUND_CLAMP, min(_STOCK_FUND_CLAMP,
                                                     0.5 * biz + 0.3 * basket_delta))
                margin = None
            fair_prev = prev_q.get("fair_value")
            if not isinstance(fair_prev, (int, float)) or fair_prev <= 0:
                fair_prev = prev_price
            fair, fair_target = _stock_fair_value(fair_prev, g_fund, margin, _cfg)
            raw = _stock_value_return(
                fair_target, prev_price, macro_ret, basket_delta,
                rnd.uniform(-_STOCK_NOISE_SPREAD, _STOCK_NOISE_SPREAD), _cfg)
            price = prev_price * (1.0 + raw)
            change = raw * 100.0
            note = None
            issue_price = prev_q.get("issue_price")
            shares = prev_q.get("shares")
            mcap = prev_q.get("market_cap")
        else:
            # 新设上市: 按家乡州产出规模定价, fair=发行价
            issue_price, shares, mcap = _ipo_params(name, home_sid, state_scale,
                                                    _cfg)
            price = issue_price
            change = None
            note = "新设上市"
            asset_gdp, asset_profit = _company_asset_financials(melted, cobj)
            margin = (asset_profit / asset_gdp) if (asset_gdp or 0) > 0 else None
            fair, _target = _stock_fair_value(issue_price, 0.0, margin, _cfg)
        st_zh = ctx.state_zh(home_sid) if home_sid else "未知州"
        ind = _company_industries_zh(cobj, loc, charters)
        gids = sorted((weights or {}).keys())
        basket_zh = "、".join(zh.get(order[g], g) for g in gids[:4]) if gids else None
        note2 = _prosperity_band(cobj.get("prosperity"))
        open_ = prev_price if isinstance(prev_price, (int, float)) and prev_price > 0 \
            else issue_price
        ohlc, monthly = _stock_monthly_ohlc(name, year, open_, price, _cfg)
        comps.append({
            "kind": "national", "name": name, "state": st_zh,
            "cid": cid2,
            "industries": ind or basket_zh or "未知行业",
            "goods_basket": basket_zh, "gid": None, "good": None,
            "issue_price": issue_price, "shares": shares, "market_cap": mcap,
            "asset_gdp": round(asset_gdp, 2) if isinstance(asset_gdp, (int, float)) else None,
            "asset_profit": round(asset_profit, 2) if isinstance(asset_profit, (int, float)) else None,
            "fair_value": round(fair, 2),
            "price": round(price, 2),
            "change_pct": (round(change, 1) if change is not None else None),
            "band": _stock_band(change),
            "note": (note + "；" + note2) if (note and note2) else (note or note2 or ""),
            "ceo_name": ceo_names.get(cid2),
            "open": ohlc["open"] if ohlc else None,
            "high": ohlc["high"] if ohlc else None,
            "low": ohlc["low"] if ohlc else None,
            "close": ohlc["close"] if ohlc else None,
            "monthly": monthly,
        })
    # 地方企业: 年度演化 (退市/并购/新设补足), 见 _evolve_local_market
    prev_locals = [c for c in prev_stock.get("companies") or []
                   if c.get("kind") == "local" and c.get("name")]
    hist_names = set(prev_stock.get("used_names") or [])
    if journal_dir:
        hist_names |= _local_names_history(journal_dir, year, snap.get("player"),
                                           tag=snap.get("player_tag"))
    local_comps, events = _evolve_local_market(
        cands, prev_locals, target, year, country_name, _cfg,
        price_delta=(lambda gid: _price_delta(gid, prices, prev_goods, gm)),
        style=style, state_scale=state_scale, state_surnames=state_surnames,
        used_extra=hist_names, macro_ret=macro_ret)
    comps.extend(local_comps)
    if not comps:
        return None
    goods_prices = {str(k): v for k, v in prices.items()
                    if isinstance(v, (int, float))}
    chgs = [c["change_pct"] for c in comps if c.get("change_pct") is not None]
    adv = sum(1 for x in chgs if x > 0)
    dec = sum(1 for x in chgs if x < 0)
    avg = round(sum(chgs) / len(chgs), 1) if chgs else None
    top_gainer = top_loser = None
    with_chg = [c for c in comps if c.get("change_pct") is not None]
    if with_chg:
        # 领涨/领跌仅在确实存在上涨/下跌个股时给出; 全部上涨时无领跌,
        # 全部下跌时无领涨 (避免「0 家下跌却写领跌」类矛盾)
        if adv > 0:
            top_gainer = max(with_chg, key=lambda c: c["change_pct"]).get("name")
        if dec > 0:
            top_loser = min(with_chg, key=lambda c: c["change_pct"]).get("name")
    exchange_index = _exchange_index_ohlc(comps, prev_stock, year, _cfg)
    hist_names |= {c.get("name") for c in comps if c.get("name")}
    return {
        "open": True, "year": year,
        "first_year": not bool(prev_stock),
        "used_names": sorted(hist_names),
        "goods_prices": goods_prices,
        "companies": comps,
        "events": events,
        "exchange_index": exchange_index,
        "advancers": adv, "decliners": dec, "avg_change": avg,
        "top_gainer": top_gainer, "top_loser": top_loser,
    }


def _attach_snapshot_extras(melted, snap, ctx, country, cid, journal_dir=None,
                            prev_snap=None):
    """快照附加层 (幂等): 州级社会指标 + 采访州情速写 + 全国演进 + 股市动态。"""
    try:
        _cfg = _journal.load_config()
    except Exception:
        _cfg = {}
    if not _cfg.get("state_flavor_enabled", True) \
            and not _cfg.get("stock_market_enabled", True) \
            and not _cfg.get("exchange_rate_enabled", True):
        return snap
    year = snap.get("year") or 0
    if journal_dir and snap.get("_extras_year") == year:
        return snap
    state_ids = _pool_state_ids(snap)
    ctx.set_social_hierarchy(snap.get("player_tag"))
    pops = ctx.player_pops(state_ids)
    buildings = ctx.buildings_index(state_ids)
    price_map = _market_price_map(melted, country)
    try:
        snap["trade"] = _extract_trade_summary(ctx, state_ids, price_map)
    except Exception:
        snap["trade"] = None
    if prev_snap is None and journal_dir and year and year > 1:
        prev_snap = _load_prev_year_snapshot(
            journal_dir, year, snap.get("player"), tag=snap.get("player_tag"),
            playthrough_id=snap.get("playthrough_id"))
    if _cfg.get("state_flavor_enabled", True):
        snap["state_social"] = _build_state_social(melted, ctx, snap, state_ids,
                                                   pops=pops)
        if prev_snap is not None:
            snap["_prev_state_social"] = (prev_snap.get("state_social") or {})
        for key in ("family_interview", "top_sol_peer", "unemployed_interview"):
            iv = snap.get(key)
            if isinstance(iv, dict) and iv.get("location") is not None:
                iv["state_flavor"] = build_state_flavor(
                    melted, ctx, snap, iv["location"], pops=pops,
                    buildings=buildings, country=country, price_map=price_map,
                    prev_snap=prev_snap)
        snap["society_flavor_lines"] = _society_flavor_lines(snap, prev_snap)
        # 州级基础设施档位 (2026-09): 与州情速写同源同 helper, 供杂志人群样本池
        # 的「衣食住行」素材层取州级信号 (驿车/火车/电车/公寓楼需本地设施背书)。
        try:
            _bys, _bmap, _objs = buildings
            snap["state_facts"] = {}
            for _sid in state_ids:
                _sobj = ctx.state_object(_sid)
                if not _sobj:
                    continue
                _f = _state_infra_facts(_sobj, _sid, _bys, _bmap, _objs)
                snap["state_facts"][str(_sid)] = {
                    k: _f[k] for k in ("road_key", "sat_key", "rail_key",
                                       "urban_lv", "tram")}
        except Exception:
            snap["state_facts"] = {}
    # 上年商品市价 {str(gid): 价格}: 杂志 price 主题「较上年涨落」与访谈
    # 「主要消费品市价」同比共用 (来自上年快照 stock_market.goods_prices)。
    if prev_snap is not None:
        snap["_prev_goods_prices"] = (
            (prev_snap.get("stock_market") or {}).get("goods_prices") or {})
    if _cfg.get("stock_market_enabled", True):
        sm = _stock_market_data(melted, snap, ctx, country, cid,
                                prev_snap=prev_snap, journal_dir=journal_dir)
        if sm:
            snap["stock_market"] = sm
    if _cfg.get("exchange_rate_enabled", True):
        snap["exchange_rates"] = _exchange_rates_data(
            melted, snap, ctx, country, cid, prev_snap=prev_snap,
            journal_dir=journal_dir)
    # 价格指数/实际GDP/通胀率 (问题3, v4 2026): 依赖 stock_market.goods_prices,
    # 在股市层之后计算; 基准年=会话最早 raw, 上年指数取前一年 raw 的落盘值。
    if _cfg.get("price_index_enabled", True) and snap.get("stock_market"):
        try:
            base_raw, prev_index = _load_price_base_raw(
                journal_dir, snap.get("player"), year)
            snap["price_index"] = compute_price_index(
                snap, base_raw=base_raw, prev_index=prev_index,
                gdp=snap.get("gdp"))
        except Exception as e:
            print(f"[price-index] 计算失败, 跳过: {e}")
    if journal_dir:
        snap["_extras_year"] = year
    return snap




# ---------------------------------------------------------------------------
# 快照缓存 (阶段2: 落盘缓存, 重复生成报纸/杂志时跳过熔化+提取)
# ---------------------------------------------------------------------------

# 版本 6: 快照增加 country_names/tag_names 国家名解析表
# (供跨年战争合并时重新解析参与者名, 修复动态国家 D00 名泄漏),
# 旧缓存需重新熔化提取。
# 版本 7: 快照增加州情风味层 (state_social/state_flavor/society_flavor_lines)
# 与股市动态 (stock_market)。
# 版本 8: 地方企业命名模板化 (商号体/家族体/州名体) + 企业登记簿
# (enterprise_id/founded_year/name_history/merges) + 年度并购/退市/新设事件
# (stock_market.events) + 修复 note 跨年携带「新设上市」问题,
# 旧缓存需重新熔化提取。
# 版本 9: 股市改为真实股价模型 (issue_price/shares/market_cap/price 取代 index,
# 发行价 = 州产出规模×系数÷发行股数) + 市值加权链式交易所指数
# (stock_market.exchange_index, 自开市年起连续) + 东亚/西方两套地方企业命名风格
# (非东亚国家默认西方风格), 旧缓存需重新熔化提取。
# 版本 10: 股市价值模型 (价值投资): 地方企业登记簿新增名下资产清单
# (assets, 家乡+历次兼并的 (州×商品)) 与 asset_gdp/asset_profit/fair_value;
# 年涨跌 = 均值回归(价格向 fair×盈利水平加成靠拢) + 宏观 + 商品价格 + 扰动,
# 核心驱动为企业名下资产产出额与利润 (国家级公司取总部 building.assets 旗下建筑),
# 旧缓存需重新熔化提取。
# 版本 11: 股市月K化: 个股/指数年K线由 12 根月K线聚合 (可控随机数, 对数价格
# 布朗桥, 末月收=现价精确成立), companies/exchange_index 新增 monthly 月K序列,
# 旧缓存需重新熔化提取。
# 版本 12: 修复 companies/company_charters 解析假阳性 (存档 UI 状态键先于真正
# 数据库出现), 国家级公司重新纳入股市统计; 国家级公司家乡州按 state_region
# 区域键在本国州中反查; 州情速写/全国演进/罪案事实/杂志政情去掉 0% 空值报告
# (失业率0%/激进派0.0%等, 没有就不报), 旧缓存需重新熔化提取。
# 版本 13: 汇率体系 (exchange_rates: 人均GDP+贸易开放度+历史锚, 快照跨年续算)
# 与主辅币制 (format_money), 旧缓存需重新熔化提取。
# 版本 14: 上年快照定位改按玩家国家 TAG 绑定 (玩家改名不断链, 修复政体变更后
# 股市/州情/访谈同比全部断链问题) + 公司建筑 workplace 本地化补 company_ 回退
# (修复 building_company_john_cockerill 键值泄漏), 旧缓存需重新熔化提取。
# 版本 15: 快照附加层缓存上年商品市价 (_prev_goods_prices, 取自上年
# stock_market.goods_prices), 供杂志 price 主题「较上年涨落」与访谈
# 「主要消费品市价」同比使用, 旧缓存需重新熔化提取。
# 版本 16: 家庭采访块新增 social_class / synthetic_dividend_yield 字段
# (中上阶级合成分红, 测试集六), 旧缓存需重新熔化提取。
# 版本 17: 战争目的 liberate_country / liberate_subject 修复——target.country
# 是「被要求放手的国家」: liberate_country 真正被解放的国家在
# target.country_definition (TAG), 经 tag_names 解析入 nl (如「大不列颠要求
# 从美利坚合众国解放霍迪诺肖尼」); liberate_subject 点名宗主国 (如「阿根廷
# 邦联要求从玻利维亚解放附属国伊基查」), 并新增 country_definition /
# liberated_zh 字段, 旧缓存需重新熔化提取。
# 版本 18: 利益集团新增 party_zh 党派字段 (存档 ig.party → parties 结构
# 块内索引 → 12 型政党模板中文名, 如 农业党), 旧缓存需重新熔化提取。
# 版本 19: 州情速写新增结构化 facts (road_key/sat_key/rail_key/urban_lv/tram),
# 供人群采访「衣食住行」素材层作州级信号门 (驿车/铁路/城邑/公共马车一类条目
# 需本地基础设施背书), 旧缓存需重新熔化提取。
# Version 20: add the national fiscal block (`fiscal`) extracted from
# country.budget (revenue, expenditure, tax and spending shares, balance/GDP).
# Version 21: split the government payroll into bureaucracy / university /
# arts, and move the state construction sector's wages into construction.
# Version 22: split the military into army / navy (fleet upkeep included) and
# name the diplomatic-pact line (subject tribute / access fees).
# Version 23: add the election block (last election date, party votes, member
# IGs) for the lower house.
# Version 24 (1.15): carry game_version / goods_count, and war support fields
# (leader_support / war_months / stalemate_watch / attrition).
# Version 25: treaty/war-goal article inputs full parsing (company monopoly,
# transfer_subject, ship_transfer, enforce_treaty_article) + ownership entities.
# Version 26 (1.15.3): POP records no longer carry social_class; infer it from
# profession + the country's social_hierarchy (default / edo / caste).
# Version 27: playthrough_id persisted for same-playthrough rename continuity.
SNAPSHOT_CACHE_VERSION = 28
# raw/snapshot 携带国家名解析表版本: 跨年合并时若上一年 raw 无此表,
# 只能沿用烘焙名, 提示用 tools/regen_data.py 重新生成。
NAME_TABLE_VERSION = 1
# 快照缓存写入锁: 报纸/杂志并行生成时两者会各自落盘同一 snapshot_<year>.json
# (内容相同), 加锁避免并发写同一文件交错。
_SNAP_CACHE_LOCK = threading.Lock()


def _current_save_stamp():
    """当前最新存档的 (文件名, mtime), 用于校验快照缓存; 无存档返回 (None, None)。"""
    v3 = find_latest_v3()
    if not v3:
        return None, None
    try:
        return os.path.basename(v3), os.path.getmtime(v3)
    except OSError:
        return None, None


def _snapshot_cache_path(journal_dir, folder, year):
    """快照缓存路径: <journal_dir>/<folder>/data/snapshot_<year>.json。"""
    return os.path.join(journal_dir, folder, "data", f"snapshot_{year}.json")


# 杂志事实层缓存 (P3): 首次构建后落盘, 重跑同一年时直接读几十 KB,
# 不再 load_melted + 重跑约 7s 的 build_magazine_data。
# 版本 4 (1.15): 战争对象新增支持率与拉锯/僵局判定, 战争目的含 executed。
# 版本 5-6: 州情速写单段化与逐池去重; 版本 7: 1.15 POP 阶层推断。
# 版本 8: 1.15 统一战争目标精确到州 (nl 措辞更新)。
MAGAZINE_DATA_CACHE_VERSION = 8
_MAGAZINE_DATA_KEYS = ("country_id", "year", "save_date", "wars",
                       "last_year_wars", "prev_year_wars", "war_goals",
                       "epidemic")


def _magazine_data_cache_path(session_dir, year):
    return os.path.join(session_dir, "data", f"magazine_data_{year}.json")


# JSON 往返会丢两类类型: 元组变成数组、整数键变成字符串。杂志事实层里
# state_flavors 用州 id(int) 作键、movie.pop_key 是元组, 因此用一个极小的
# 标记编码保证往返后与内存对象完全相等 (保存前会自校验, 不等则不落盘)。
_MAG_TAG = "\u0001$"
_MAG_TUPLE = "\u0001t"


def _magazine_json_encode(obj):
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if isinstance(k, str):
                nk = k
            elif isinstance(k, bool):
                nk = "\u0001b:" + ("1" if k else "0")
            elif isinstance(k, int):
                nk = "\u0001i:" + str(k)
            elif isinstance(k, float):
                nk = "\u0001f:" + repr(k)
            else:
                raise TypeError(f"不支持的键类型: {type(k).__name__}")
            out[nk] = _magazine_json_encode(v)
        return out
    if isinstance(obj, list):
        return [_magazine_json_encode(v) for v in obj]
    if isinstance(obj, tuple):
        return {_MAG_TAG: _MAG_TUPLE,
                "v": [_magazine_json_encode(v) for v in obj]}
    if isinstance(obj, (str, int, float, bool)) or obj is None:
        return obj
    raise TypeError(f"不支持的值类型: {type(obj).__name__}")


def _magazine_json_decode(obj):
    if isinstance(obj, list):
        return [_magazine_json_decode(v) for v in obj]
    if isinstance(obj, dict):
        if obj.get(_MAG_TAG) == _MAG_TUPLE:
            return tuple(_magazine_json_decode(v) for v in (obj.get("v") or []))
        out = {}
        for k, v in obj.items():
            if k.startswith("\u0001i:"):
                out[int(k[3:])] = _magazine_json_decode(v)
            elif k.startswith("\u0001f:"):
                out[float(k[3:])] = _magazine_json_decode(v)
            elif k.startswith("\u0001b:"):
                out[k[3:] == "1"] = _magazine_json_decode(v)
            else:
                out[k] = _magazine_json_decode(v)
        return out
    return obj


def _magazine_data_digest(snap):
    """杂志事实层依赖的快照字段摘要 (战争/疫情/年份/玩家)。"""
    payload = {k: snap.get(k) for k in _MAGAZINE_DATA_KEYS}
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()


def _load_magazine_data_cache(session_dir, year, cfg, snap):
    """读杂志事实层缓存; 存档/快照/参数任一变化则视为失效返回 None。"""
    if not session_dir or not year:
        return None
    path = _magazine_data_cache_path(session_dir, year)
    try:
        with open(path, "r", encoding="utf-8") as fp:
            payload = json.load(fp)
    except (OSError, ValueError):
        return None
    meta = payload.get("_meta") if isinstance(payload, dict) else None
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(meta, dict) or not isinstance(data, dict):
        return None
    save_name, save_mtime = _current_save_stamp()
    mt = meta.get("save_mtime")
    mt_ok = isinstance(mt, (int, float)) and abs(mt - save_mtime) < 1e-6
    if not (meta.get("version") == MAGAZINE_DATA_CACHE_VERSION
            and meta.get("year") == year
            and meta.get("save_name") == save_name
            and mt_ok
            and meta.get("digest") == _magazine_data_digest(snap)
            and meta.get("pool_override") == cfg.get("magazine_pool_override")
            and meta.get("pool_size") == cfg.get("magazine_pool_size", 3)):
        return None
    return _magazine_json_decode(data)


def _save_magazine_data_cache(session_dir, year, data, cfg, snap):
    """把杂志事实层落盘 (原子替换), 供同年重跑直接复用。"""
    if not session_dir or not year or not isinstance(data, dict):
        return
    try:
        encoded = _magazine_json_encode(data)
        if _magazine_json_decode(encoded) != data:
            print("杂志事实层缓存跳过: 类型往返不自洽")
            return
    except (TypeError, ValueError) as e:
        print(f"杂志事实层缓存跳过: {e}")
        return
    save_name, save_mtime = _current_save_stamp()
    payload = {
        "_meta": {
            "version": MAGAZINE_DATA_CACHE_VERSION,
            "year": year,
            "save_name": save_name,
            "save_mtime": save_mtime,
            "digest": _magazine_data_digest(snap),
            "pool_override": cfg.get("magazine_pool_override"),
            "pool_size": cfg.get("magazine_pool_size", 3),
        },
        "data": encoded,
    }
    path = _magazine_data_cache_path(session_dir, year)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fp:
            json.dump(payload, fp, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception as e:
        print(f"写入杂志事实层缓存失败: {e}")


def _save_snapshot_cache(snap, journal_dir, folder, year,
                         save_name=None, save_mtime=None):
    """把完整快照落盘, 附带 _meta 存档校验信息 (存档名+mtime+玩家+会话文件夹)。
    只缓存 extract_full_snapshot 的纯提取结果, 不含 _merge_prev_year_wars
    补回的跨年战争, 使缓存与上一年 raw JSON 解耦, 读取后每次重新合并结果一致。
    save_name/save_mtime 可显式传入(历史存档重提取时用), 缺省取当前最新存档。"""
    if not folder or not year:
        return
    if save_name is None or save_mtime is None:
        save_name, save_mtime = _current_save_stamp()
    snap2 = dict(snap)
    snap2["_meta"] = {
        "version": SNAPSHOT_CACHE_VERSION,
        "year": year,
        "player": snap.get("player"),
        "playthrough_id": snap.get("playthrough_id"),
        "save_name": save_name,
        "save_mtime": save_mtime,
        "session_folder": folder,
    }
    path = _snapshot_cache_path(journal_dir, folder, year)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with _SNAP_CACHE_LOCK:
            with open(path, "w", encoding="utf-8") as fp:
                json.dump(snap2, fp, ensure_ascii=False)
    except Exception as e:
        print(f"写入快照缓存失败: {e}")


def _load_snapshot_cache(journal_dir, year):
    """按年份在一级会话文件夹中查找快照缓存。
    校验: 缓存必须来自当前最新存档 (save_name + mtime 一致) 且年份匹配,
    否则视为失效返回 (None, None), 由调用方重新熔化提取。
    只扫描 <journal_dir>/<folder>/data/snapshot_<year>.json 一级深度,
    不会误取 test*/ 等子目录下的测试缓存。"""
    if not year:
        return None, None
    save_name, save_mtime = _current_save_stamp()
    if not save_name:
        return None, None
    try:
        entries = sorted(os.listdir(journal_dir))
    except OSError:
        return None, None
    matches = []
    for folder in entries:
        path = _snapshot_cache_path(journal_dir, folder, year)
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as fp:
                snap = json.load(fp)
        except Exception:
            continue
        meta = snap.get("_meta") or {}
        if not isinstance(meta, dict):
            continue
        mt = meta.get("save_mtime")
        mt_ok = isinstance(mt, (int, float)) and abs(mt - save_mtime) < 1e-6
        if (meta.get("version") == SNAPSHOT_CACHE_VERSION
                and meta.get("year") == year
                and meta.get("save_name") == save_name
                and mt_ok):
            # 返回物理文件夹而非 _meta.session_folder: 快照被移动/会话改名后,
            # meta 里的旧文件夹名已失效, 若照用会把后续产物写进不存在的目录。
            matches.append((snap, folder))
    if not matches:
        return None, None
    # 多个有效缓存(极少见)时优先取最新会话: 文件夹名为 玩家名 或 玩家名N, N 大者最新
    def _session_key(item):
        folder = str(item[1] or "")
        m = re.match(r"^(.*?)(\d+)$", folder)
        return (m.group(1), int(m.group(2))) if m else (folder, 0)
    matches.sort(key=_session_key, reverse=True)
    return matches[0][0], matches[0][1]


def _load_prev_year_interview(journal_dir, year, player=None, tag=None,
                              playthrough_id=None):
    """尽力读取上一年快照中的家庭采访样本 (供防连年重复)。

    快照缓存带「当前存档 mtime」校验, 跨年会因存档更新而失效, 因此这里不校验
    mtime: 只按年份 + 会话归属匹配 (玻利维亚 / 玻利维亚2...), 取最新会话。
    playthrough_id 优先 (同一局改名), 缺失时回退玩家国家 TAG。
    找不到、年份无效或玩家不匹配时返回 None。"""
    if not year or year <= 1:
        return None
    for _folder, snap in _prev_year_candidates(
            journal_dir, year, player, tag, playthrough_id=playthrough_id):
        fi = snap.get("family_interview") or {}
        if not isinstance(fi, dict) or fi.get("workplace_id") is None:
            continue
        return fi
    return None


_STATE_FALLBACK_RE = re.compile(r"^州\d+$")


def _snap_states_health(snap):
    """快照州名健康检查: 大量州退化为占位名(州N)说明熔化数据不完整。

    返回告警文案, 正常返回 None。调用方据此中止生成, 避免把脏数据喂给 LLM。
    """
    states = snap.get("states") or []
    if not states:
        return None
    bad = [s for s in states
           if isinstance(s.get("name"), str) and _STATE_FALLBACK_RE.match(s["name"])]
    if len(bad) / len(states) < 0.5:
        return None
    sample = [s.get("id") for s in bad[:10]]
    return (f"[警告] 州名解析异常: {len(bad)}/{len(states)} 个州退化为占位名"
            f" (示例 id: {sample}), 熔化数据疑似不完整, 中止本次生成")


def ensure_fresh_melt():
    """强制用最新存档重新熔化, 返回 (melted_bytes, err)。

    熔化+读取全程持有跨进程锁; 对熔化产物做完整性校验, 截断/损坏时
    间隔重试一次, 仍失败则报错, 不再返回脏数据。"""
    v3 = find_latest_v3()
    if not v3:
        return None, "未找到存档"
    last_err = None
    for attempt in (1, 2):
        with _MeltLock():
            _STATES_DB_BOUNDS.clear()
            _REGION_STATE_IDS_CACHE.clear()
            path, err = melt_with_rakaly(v3, force=True)
            if err:
                last_err = err
                continue
            try:
                with open(MELT_CACHE, "rb") as fp:
                    data = fp.read()
            except Exception as e:
                last_err = f"读取失败: {e}"
                continue
            if _melt_ok(data):
                return data, None
            last_err = "熔化结果不完整: 缺少 states.database 或 JSON 截断"
            print(f"[警告] {last_err} (第 {attempt} 次), 2 秒后重试...")
        time.sleep(2)
    return None, last_err


# ---------------------------------------------------------------------------
# 疫情专题 (2026): 模拟 + 台账
# 触发: 游戏收成条件 disease_outbreak / 城市化 / 污染 / 时代窗口, 被卫生
#       机构·卫生法·科技·识字率缓解 (需求2/5);
# 扩散: 确定性掷骰向相邻州 (data/state_adjacency.json, 需求4);
# 台账: 每会话 data/epidemics.json (跨年) + data/epidemic_<年>.json (当年,
#       供 regen 与手动命令), 全部数字由程序算出, 提示词以资料为限 (需求4);
# 时长: 普通疫情 1~3 年封顶, 特别严重 (severity>=4) 可至 5 年;
# 1918-1919 西班牙流感为强制高概率高烈度事件 (三波)。
# ---------------------------------------------------------------------------

EPIDEMIC_BASE_PROB = 0.015            # 每州每年基础触发概率
EPIDEMIC_HARVEST_MULT = 4.0           # 州正处于游戏 disease_outbreak 收成条件
EPIDEMIC_SPREAD_BASE = 0.25           # 向相邻州扩散基础概率
EPIDEMIC_SPREAD_ABROAD_BASE = 0.18    # 越境传入邻国基础概率 (外交板块风味)
EPIDEMIC_URBAN_MULT = {0: 0.6, 1: 1.0, 2: 1.5, 3: 2.2}
EPIDEMIC_MITIG_CAP = 0.5              # 缓解系数上限
EPIDEMIC_MAX_DURATION = 3             # 普通疫情时长封顶 (年)
EPIDEMIC_MAX_DURATION_SEVERE = 5      # 特别严重疫情时长封顶 (年)
EPIDEMIC_SEVERITY_THRESHOLD = 4       # severity >= 4 视为特别严重
EPIDEMIC_INST_PER_LEVEL = 0.02        # 卫生机构每级缓解
# 全部可作疫情应对的科技 (键与游戏科技定义一致; 中文名在模拟处本地化)。
EPIDEMIC_ALL_TECHS = ("modern_sewerage", "modern_nursing", "quinine",
                      "pharmaceuticals")
# 病种 → 对该病种有效的防治科技 (医学史 + 游戏本体科技定义):
#   奎宁只抗疟疾 (30_society.txt: quinine 仅用于疟疾区殖民); 下水道/清洁供水只对
#   粪口传播病有效 (霍乱/伤寒/痢疾/脊灰); 制药与现代护理为通用支持治疗。
#   猩红热/天花/麻疹等无特效药可用的病种, 只列通用科技, 不再出现无效药物。
EPIDEMIC_DISEASE_TECHS = {
    "malaria": ("quinine", "pharmaceuticals", "modern_nursing"),
    "cholera": ("modern_sewerage", "pharmaceuticals", "modern_nursing"),
    "typhoid": ("modern_sewerage", "pharmaceuticals", "modern_nursing"),
    "dysentery": ("modern_sewerage", "pharmaceuticals", "modern_nursing"),
    "polio": ("modern_sewerage", "pharmaceuticals", "modern_nursing"),
}
_EPIDEMIC_DEFAULT_TECHS = ("pharmaceuticals", "modern_nursing")
_EPIDEMIC_TECH_MITIG = {"modern_sewerage": 0.08, "modern_nursing": 0.04,
                        "quinine": 0.03, "pharmaceuticals": 0.03}
_EPIDEMIC_LAW_MITIG = {
    "law_no_health_system": 0.0,
    "law_charitable_health_system": 0.05,
    "law_private_health_insurance": 0.08,
    "law_public_health_insurance": 0.12,
}
FLU_FORCE_YEARS = (1918, 1919)
EPIDEMIC_FLU_FORCE_PROB = 0.55        # 1918/1919 每州触发概率下限
_POP_STRATA_KEYS = ("population_lower_strata", "population_middle_strata",
                    "population_upper_strata")
_POP_WORKFORCE_KEYS = ("population_salaried_workforce",
                       "population_subsisting_workforce",
                       "population_government_workforce",
                       "population_military_workforce",
                       "population_laborer_workforce")
_EPIDEMIC_STATUS_BY_AGE = {1: "新发", 2: "蔓延", 3: "趋缓", 4: "反复", 5: "反复"}

# 疾病表: 19 世纪至 20 世纪初, R0/CFR/攻击率为现代回顾性估计 (见
# 疫情专题_流行病学数据_1836-1936.md, 全部带来源); 仅用于程序内推演,
# 不给模型灌输 R0 术语。
DISEASES = {
    "cholera": {"zh": "霍乱", "alias": "虎烈拉", "r0": (2.0, 6.0),
                "cfr": (0.30, 0.50), "attack": (0.10, 0.35), "duration": (1, 2),
                "era": (1836, 1936), "trans": "粪口（污染水源）",
                "measures": "检疫隔离、清洁供水与排污"},
    "smallpox": {"zh": "天花", "alias": "痘疮", "r0": (3.5, 6.0),
                 "cfr": (0.20, 0.30), "attack": (0.30, 0.60), "duration": (1, 2),
                 "era": (1836, 1936), "trans": "空气飞沫与接触",
                 "measures": "牛痘接种、隔离检疫"},
    "plague": {"zh": "鼠疫", "alias": "黑死病", "r0": (1.5, 3.0),
               "cfr": (0.40, 0.60), "attack": (0.05, 0.20), "duration": (1, 3),
               "era": (1894, 1936), "trans": "鼠蚤叮咬、肺鼠疫经飞沫",
               "measures": "检疫、灭鼠、口罩、火化"},
    "typhoid": {"zh": "伤寒", "alias": "肠热症", "r0": (1.5, 3.5),
                "cfr": (0.10, 0.20), "attack": (0.10, 0.30), "duration": (1, 2),
                "era": (1836, 1936), "trans": "粪口（污水与食物）",
                "measures": "供水过滤、防疫接种"},
    "typhus": {"zh": "斑疹伤寒", "alias": "营房热", "r0": (2.0, 4.0),
               "cfr": (0.10, 0.60), "attack": (0.15, 0.40), "duration": (1, 2),
               "era": (1836, 1936), "trans": "体虱传播",
               "measures": "灭虱、隔离"},
    "tuberculosis": {"zh": "肺结核", "alias": "肺痨", "r0": (1.0, 4.0),
                     "cfr": (0.10, 0.20), "attack": (0.05, 0.20),
                     "duration": (2, 3), "era": (1836, 1936),
                     "trans": "空气飞沫核", "measures": "疗养院、通风与宣教"},
    "measles": {"zh": "麻疹", "alias": "痧子", "r0": (12.0, 18.0),
                "cfr": (0.03, 0.10), "attack": (0.40, 0.80), "duration": (1, 2),
                "era": (1836, 1936), "trans": "空气飞沫",
                "measures": "隔离、对症护理"},
    "flu1918": {"zh": "西班牙流感", "alias": "三日热", "r0": (1.4, 2.8),
                "cfr": (0.025, 0.05), "attack": (0.25, 0.50), "duration": (2, 3),
                "era": (1918, 1920), "trans": "空气飞沫",
                "measures": "隔离、停市、佩戴口罩"},
    "yellow_fever": {"zh": "黄热病", "alias": "黄杰克", "r0": (1.5, 6.0),
                     "cfr": (0.20, 0.50), "attack": (0.10, 0.30),
                     "duration": (1, 2), "era": (1836, 1936),
                     "trans": "埃及伊蚊叮咬", "measures": "灭蚊、隔离检疫"},
    "malaria": {"zh": "疟疾", "alias": "瘴气热", "r0": (2.0, 10.0),
                "cfr": (0.10, 0.30), "attack": (0.20, 0.50), "duration": (1, 3),
                "era": (1836, 1936), "trans": "按蚊叮咬",
                "measures": "奎宁、灭蚊"},
    "dysentery": {"zh": "痢疾", "alias": "赤痢", "r0": (1.5, 3.5),
                  "cfr": (0.10, 0.30), "attack": (0.15, 0.40), "duration": (1, 2),
                  "era": (1836, 1936), "trans": "粪口（污水与食物）",
                  "measures": "清洁供水、营地卫生"},
    "diphtheria": {"zh": "白喉", "alias": "喉锁", "r0": (6.0, 7.0),
                   "cfr": (0.10, 0.40), "attack": (0.20, 0.40),
                   "duration": (1, 2), "era": (1836, 1936),
                   "trans": "空气飞沫与接触", "measures": "抗毒素救治、隔离"},
    "whooping_cough": {"zh": "百日咳", "alias": "顿咳", "r0": (12.0, 17.0),
                       "cfr": (0.01, 0.05), "attack": (0.30, 0.60),
                       "duration": (1, 2), "era": (1836, 1936),
                       "trans": "空气飞沫", "measures": "隔离护理"},
    "scarlet_fever": {"zh": "猩红热", "alias": "烂喉痧", "r0": (2.0, 5.0),
                      "cfr": (0.05, 0.15), "attack": (0.10, 0.30),
                      "duration": (1, 2), "era": (1836, 1920),
                      "trans": "空气飞沫与接触", "measures": "隔离消毒"},
    "polio": {"zh": "脊髓灰质炎", "alias": "小儿麻痹", "r0": (5.0, 7.0),
              "cfr": (0.02, 0.10), "attack": (0.05, 0.15), "duration": (1, 2),
              "era": (1880, 1936), "trans": "粪口", "measures": "隔离、清洁饮水"},
}

_ADJ_CACHE = None
_SHAPES_CACHE = None


def _state_shapes():
    """州域几何缓存 (state_geojson.json, 由 tools/build_state_shapes.py 在
    QGIS Python 环境一次性生成, 含 GDAL Polygonize + shapely):
    {width, height, features: [{id, polys: [[[x,y],...], ...],
    point: [x,y](内陆代表点)}]}。纯海域州已在构建时剔除。
    返回兼容结构 {shapes: {id: [[x,y],...], ...}, points: {id: [x,y]},
    width, height}; 文件缺失时返回 None 并提示。"""
    global _SHAPES_CACHE
    if _SHAPES_CACHE is not None:
        return _SHAPES_CACHE
    path = os.path.join(SCRIPT_DIR, "state_geojson.json")
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                raw = json.load(f)
            shapes = {}
            points = {}
            for feat in raw.get("features") or []:
                rid = feat.get("id")
                if not rid:
                    continue
                polys = [p for p in (feat.get("polys") or []) if len(p) >= 4]
                if polys:
                    shapes[rid] = polys
                pt = feat.get("point")
                if pt and len(pt) == 2:
                    points[rid] = pt
            _SHAPES_CACHE = {"shapes": shapes, "points": points,
                             "width": raw.get("width") or 2048,
                             "height": raw.get("height") or 904}
            return _SHAPES_CACHE
        except Exception:
            pass
    print("[警告] state_geojson.json 缺失: 报纸社论疆域图将不绘制。"
          "运行 tools/build_state_shapes.py (QGIS Python 环境) 生成该缓存。")
    _SHAPES_CACHE = None
    return None


def _state_adjacency():
    """州域相邻表 (data/state_adjacency.json, 由 tools/build_state_adjacency.py
    从地图一次性生成); 文件缺失时返回空表并提示。"""
    global _ADJ_CACHE
    if _ADJ_CACHE is not None:
        return _ADJ_CACHE
    path = os.path.join(SCRIPT_DIR, "state_adjacency.json")
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                _ADJ_CACHE = json.load(f)
                return _ADJ_CACHE
        except Exception:
            pass
    print("[警告] state_adjacency.json 缺失: 疫情扩散将不跨州传播。"
          "运行 python tools/build_state_adjacency.py 生成该缓存。")
    _ADJ_CACHE = {}
    return _ADJ_CACHE


_REGION_OWNER_CACHE = {}


def _region_owner_map(data):
    """全库「州域键 → 属主国 id」表 (一次扫描 states.database, 含外国州)。
    供疫情越境外传判定邻国。按 bytes 对象同一性缓存。"""
    key = id(data)
    m = _REGION_OWNER_CACHE.get(key)
    if m is not None and m[0] is data:
        return m[1]
    out = {}
    sob, so_end = _states_db_bounds(data)
    pat = re.compile(rb'"(\d+)":\{')
    j = sob
    while j < so_end:
        m2 = pat.search(data, j, so_end - 1)
        if not m2:
            break
        ob3 = m2.start() + len(m2.group(0)) - 1
        raw2, nxt = extract_json_object(data, ob3)
        if raw2:
            try:
                o = json.loads(raw2)
            except Exception:
                o = None
            if isinstance(o, dict) and o.get("region") and o.get("country"):
                out[o["region"]] = o["country"]
        j = nxt
    _REGION_OWNER_CACHE[key] = (data, out)
    return out


_MALARIA_REGIONS = None


def _malaria_regions():
    """州域 key 集合: 历史州文件标注 state_trait_malaria 的州域 (疟疾高发)。
    游戏文件缺失/解析失败时返回空集, 仅影响疾病选取权重, 无害。"""
    global _MALARIA_REGIONS
    if _MALARIA_REGIONS is not None:
        return _MALARIA_REGIONS
    out = set()
    base = os.path.join(GAME_DIR, "game", "common", "history", "states")
    try:
        for fn in sorted(os.listdir(base)):
            if not fn.endswith(".txt"):
                continue
            txt = open(os.path.join(base, fn), encoding="utf-8",
                       errors="replace").read()
            for m in re.finditer(r"(STATE_[A-Z0-9_]+)\s*=\s*\{", txt):
                start = m.end() - 1
                depth = 1
                i = start + 1
                while depth and i < len(txt):
                    if txt[i] == "{":
                        depth += 1
                    elif txt[i] == "}":
                        depth -= 1
                    i += 1
                if "state_trait_malaria" in txt[start:i]:
                    out.add(m.group(1))
    except Exception:
        pass
    _MALARIA_REGIONS = out
    return out


def _epidemic_urban_band(by_state, btype_map, objs, sid, workforce):
    """城市化档位 0~3: 城邑建筑就业 ÷ 州劳动力。无劳动力时按 0 档。"""
    if not workforce:
        return 0
    urban = sum(int((objs.get(b) or {}).get("staffing") or 0)
                for b in (by_state.get(sid) or [])
                if btype_map.get(b) == "building_urban_center")
    ratio = urban / workforce
    if ratio < 0.03:
        return 0
    if ratio < 0.10:
        return 1
    if ratio < 0.25:
        return 2
    return 3


def _epidemic_mitigation_bits(health_law, health_inv, techs, literacy,
                              disease_key=None):
    """(m_base, m_inst, mitig_techs, mitigation_pct)。
    m_base: 法律+科技+识字率的全国性缓解; m_inst: 卫生机构的全国性缓解
    (殖民地州不享受机构缓解, 由调用方按并入状态扣减)。
    disease_key 给定时只统计对该病种有效的科技 (EPIDEMIC_DISEASE_TECHS),
    供提示词「相关科技/缓解力度」按病种展示; 缺省统计全部缓解科技
    (疫情模拟的通用缓解口径, 保证跨病种扩散动力学不变)。"""
    m = _EPIDEMIC_LAW_MITIG.get(health_law, 0.0)
    tech_set = set(techs or [])
    if disease_key is not None:
        cand = set(EPIDEMIC_DISEASE_TECHS.get(disease_key,
                                              _EPIDEMIC_DEFAULT_TECHS))
        mitig_techs = [t for t in EPIDEMIC_ALL_TECHS
                       if t in cand and t in tech_set]
    else:
        mitig_techs = [t for t in EPIDEMIC_ALL_TECHS if t in tech_set]
    for t in mitig_techs:
        m += _EPIDEMIC_TECH_MITIG.get(t, 0.0)
    if isinstance(literacy, (int, float)) and literacy >= 40:
        m += 0.03
    m_inst = min(int(health_inv or 0), 5) * EPIDEMIC_INST_PER_LEVEL
    return min(m, EPIDEMIC_MITIG_CAP), m_inst, mitig_techs


def _pick_epidemic_disease(rnd, year, malaria, techs):
    """按时代窗口 + 州特点选疾病; 1918/1919 流感权重压倒性。"""
    tech_set = set(techs or [])
    weights = {}
    for k, d in DISEASES.items():
        if not (d["era"][0] <= year <= d["era"][1]):
            continue
        w = 1.0
        if k == "flu1918":
            if year in FLU_FORCE_YEARS:
                w = 1000.0
            else:
                w = 1.0
        if k == "plague" and year < 1894:
            w = 0.05
        if k in ("malaria", "yellow_fever"):
            w *= 3.0 if malaria else 0.4
        if k == "malaria" and "quinine" in tech_set:
            w *= 0.15
        if k == "smallpox" and year >= 1880:
            w *= 0.6
        if k == "smallpox" and year >= 1900:
            w *= 0.3
        if k == "scarlet_fever" and year >= 1900:
            w *= 0.5
        if k in ("cholera", "typhoid", "dysentery") and "modern_sewerage" in tech_set:
            w *= 0.5
        weights[k] = w
    if not weights:
        return None
    return rnd.choices(list(weights), weights=list(weights.values()))[0]


def _new_epidemic_outbreak(rnd, year, sid, dk, severity=None):
    """新建一次疫情: 掷 R0/CFR/攻击率/烈度/时长 (时长普通 1~3 年,
    特别严重可至 5 年)。"""
    d = DISEASES[dk]
    # 1918-1919 西班牙流感为强制高烈度事件 (用户决策1)
    if dk == "flu1918" and year in FLU_FORCE_YEARS:
        severity = rnd.randint(4, 5)
    else:
        severity = severity if severity is not None else rnd.randint(1, 5)
    total = rnd.randint(d["duration"][0], d["duration"][1])
    if severity >= EPIDEMIC_SEVERITY_THRESHOLD:
        total = rnd.randint(total, EPIDEMIC_MAX_DURATION_SEVERE)
    total = min(total, EPIDEMIC_MAX_DURATION_SEVERE)
    r0 = rnd.uniform(d["r0"][0], d["r0"][1])
    cfr = rnd.uniform(d["cfr"][0], d["cfr"][1])
    attack = rnd.uniform(d["attack"][0], d["attack"][1])
    sev_mult = 0.7 + severity * 0.15
    return {
        "id": f"epi-{year}-{sid}",
        "disease": d["zh"], "alias": d["alias"], "disease_key": dk,
        "since": year, "age": 1, "total_duration": total,
        "severity": severity, "waves": 3 if dk == "flu1918" else 1,
        "trans": d["trans"], "measures": d["measures"],
        "r0": round(r0, 2), "cfr": round(cfr, 4), "attack": round(attack, 4),
        "sev_mult": round(sev_mult, 3),
        "origin_sid": sid, "states": {}, "spread_abroad": [],
    }


def _simulate_epidemic_year(melted, snap, ctx, year, ledger):
    """由台账 + 当前存档确定性推演当年疫情 (种子=年份, 顺序固定)。
    返回 (report, carry):
      report — epidemic 状态 dict (报纸/杂志消费, 落盘 epidemic_<year>.json);
      carry  — 内部延续状态 (疫情 id/烈度/R0/各州累计, 落盘 epidemics.json)。
    无熔化数据时返回 (inactive, []) (只读既有台账)。"""
    empty = {"active": False, "year": year, "outbreaks": [], "response": {}}
    if melted is None:
        return empty, []
    state_ids = sorted(s.get("id") for s in (snap.get("states") or [])
                       if s.get("id") is not None)
    if not state_ids:
        return empty, []
    cid = snap.get("player_country_id")
    adj = _state_adjacency()
    owners = _region_owner_map(melted)
    loc = _load_loc_all()
    pollution_map = ctx.pollution_map()
    laws = query_laws(melted, cid) or []
    insts = ctx.institution_levels(cid) or {}
    techs = ctx.technologies(cid) or []
    health_law = next((l for l in laws if l in _POOL_HEALTH_LAWS), None)
    health_inv = insts.get("institution_health_system", 0)
    m_base, m_inst, mitig_techs = _epidemic_mitigation_bits(
        health_law, health_inv, techs, snap.get("literacy"))
    by_state, btype_map, objs = ctx.buildings_index(state_ids)
    malaria_regions = _malaria_regions()
    tech_keys = list(snap.get("tech_keys") or [])
    tech_zh = list(snap.get("techs") or [])
    tech_zh_map = {k: (tech_zh[i] if i < len(tech_zh) else k)
                   for i, k in enumerate(tech_keys)}

    # 州风险上下文
    state_ctx = {}
    region_of = {}
    name_of = {}
    harvest_cache = {}
    for sid in state_ids:
        rk = ctx.state_region_key(sid)
        region_of[sid] = rk
        sobj = ctx.state_object(sid)
        ps = (sobj or {}).get("pop_statistics") or {}
        pop = sum(ps.get(k) or 0 for k in _POP_STRATA_KEYS)
        workforce = sum(ps.get(k) or 0 for k in _POP_WORKFORCE_KEYS)
        pollution_raw = pollution_map.get(rk) or 0.0
        if rk not in harvest_cache:
            harvest_cache[rk] = _harvest_conditions_for(melted, rk)
        incorporation = (sobj or {}).get("incorporation")
        incorporated = incorporation is None or incorporation >= 1.0
        _poll_mit = _pollution_mitigation(
            laws, health_inv, "modern_sewerage" in techs, incorporation)
        pollution = _effective_pollution(pollution_raw, _poll_mit)
        m_state = m_base + (m_inst if incorporated else 0.0)
        name_of[sid] = ctx.state_zh(sid) or loc.get(rk) or ""
        state_ctx[sid] = {
            "pop": pop, "pollution": pollution,
            "division": _state_division(incorporation, snap.get("govt")),
            "band": _epidemic_urban_band(by_state, btype_map, objs, sid, workforce),
            "harvest_disease": "disease_outbreak" in harvest_cache.get(rk, []),
            "malaria": rk in malaria_regions,
            "mitigation": min(m_state, EPIDEMIC_MITIG_CAP),
            "region": rk,
        }

    # 上一年疫情延续 (台账按年份键存)
    prev = None
    if ledger:
        py = str(year - 1)
        prev = ledger.get(py)
        if prev is None:
            keys = sorted((int(k) for k in ledger if str(k).isdigit()
                           and int(k) < year))
            if keys:
                prev = ledger[str(keys[-1])]
    outbreaks = []
    for ob in (prev or {}).get("outbreaks") or []:
        if ob.get("age", 0) >= ob.get("total_duration", 1):
            continue
        ob = dict(ob)
        ob["states"] = {str(s): dict(st) for s, st in ob["states"].items()
                        if int(s) in state_ctx}
        if not ob["states"]:
            continue
        ob["age"] = ob.get("age", 0) + 1
        outbreaks.append(ob)

    rnd = random.Random(f"epi|{year}")
    # 新增触发
    for sid in state_ids:
        if any(str(sid) in ob["states"] for ob in outbreaks):
            continue
        sc = state_ctx[sid]
        if sc["pop"] <= 0:
            continue
        p = EPIDEMIC_BASE_PROB
        if sc["harvest_disease"]:
            p *= EPIDEMIC_HARVEST_MULT
        p *= EPIDEMIC_URBAN_MULT[sc["band"]]
        p *= (1.0 + sc["pollution"] * 0.005)
        p *= (1.0 - sc["mitigation"])
        if year in FLU_FORCE_YEARS:
            p = max(p, EPIDEMIC_FLU_FORCE_PROB)
        p = min(p, 0.8)
        if rnd.random() < p:
            dk = _pick_epidemic_disease(rnd, year, sc["malaria"], techs)
            if dk:
                ob = _new_epidemic_outbreak(rnd, year, sid, dk)
                ob["states"][str(sid)] = {"since": year, "infected": 0,
                                          "deaths": 0}
                outbreaks.append(ob)
    # 1918 保底: 仍无流感疫情时在人口最多州强制触发
    if year == 1918 and not any(o["disease_key"] == "flu1918"
                                for o in outbreaks):
        sid = max(state_ids, key=lambda s: state_ctx[s]["pop"])
        ob = _new_epidemic_outbreak(rnd, year, sid, "flu1918", severity=5)
        ob["states"][str(sid)] = {"since": year, "infected": 0, "deaths": 0}
        outbreaks.append(ob)

    # 本年推进: 先扩散, 后伤亡 (新传入州当年计半个年度的感染)
    for ob in outbreaks:
        d = DISEASES[ob["disease_key"]]
        r0f = min(1.0 + (ob["r0"] - 2.0) * 0.2, 1.8)
        affected = sorted(ob["states"].keys(), key=int)
        # 扩散: 向玩家相邻州
        for sid_str in affected:
            sid = int(sid_str)
            rk = region_of[sid]
            for nb in adj.get(rk, []):
                tgt = next((t for t in state_ids if region_of.get(t) == nb),
                           None)
                if tgt is None or str(tgt) in ob["states"]:
                    continue
                tsc = state_ctx[tgt]
                if tsc["pop"] <= 0:
                    continue
                spread_p = (EPIDEMIC_SPREAD_BASE * r0f
                            * EPIDEMIC_URBAN_MULT[tsc["band"]]
                            * (1.0 + tsc["pollution"] * 0.005)
                            * (1.0 - tsc["mitigation"]))
                if rnd.random() < min(spread_p, 0.9):
                    ob["states"][str(tgt)] = {"since": year, "infected": 0,
                                              "deaths": 0}
        # 越境外传 (外交板块风味)
        foreign = {}
        for sid_str in affected:
            rk = region_of[int(sid_str)]
            for nb in adj.get(rk, []):
                owner = owners.get(nb)
                if not owner or owner == cid or nb in region_of.values():
                    continue
                if rnd.random() < EPIDEMIC_SPREAD_ABROAD_BASE:
                    foreign[(owner, nb)] = True
        ob["spread_abroad"] = [
            {"country": (snap.get("country_names") or {}).get(cid2, str(cid2)),
             "region": loc.get(nb) or nb}
            for (cid2, nb) in sorted(foreign)[:3]]
        # 伤亡 (对本年所有受袭州)
        for sid_str in sorted(ob["states"].keys(), key=int):
            sid = int(sid_str)
            sc = state_ctx[sid]
            st = ob["states"][sid_str]
            years_active = year - st["since"] + 1
            if years_active == 1:
                mult = 1.0
            elif years_active == 2:
                mult = 0.6
            elif years_active == 3:
                mult = 0.35
            else:
                mult = 0.25
            atk = ob["attack"] * ob["sev_mult"] * mult
            atk = min(atk, 0.9)
            new_inf = int(sc["pop"] * atk * (1.0 - sc["mitigation"]))
            st["infected"] += new_inf
            st["deaths"] += int(new_inf * ob["cfr"]
                                * (1.0 - sc["mitigation"] * 0.5))
            cap = int(sc["pop"] * 0.9)
            if st["infected"] > cap:
                st["infected"] = cap

    # 汇总输出
    active = False
    out_outbreaks = []
    for ob in sorted(outbreaks, key=lambda o: (o["since"], o["id"])):
        d = DISEASES[ob["disease_key"]]
        state_rows = []
        spread_to = []
        for sid_str in sorted(ob["states"].keys(), key=int):
            sid = int(sid_str)
            sc = state_ctx[sid]
            st = ob["states"][sid_str]
            years_active = year - st["since"] + 1
            status = _EPIDEMIC_STATUS_BY_AGE.get(years_active, "反复")
            if years_active >= ob["total_duration"]:
                status = "渐息"
            state_rows.append({
                "sid": sid, "name": name_of[sid], "status": status,
                "division": sc["division"],
                "since": st["since"],
                "infected": st["infected"], "deaths": st["deaths"],
                "infection_rate_pct": round(
                    st["infected"] / sc["pop"] * 100, 2) if sc["pop"] else 0.0,
                "death_rate_pct": round(
                    st["deaths"] / sc["pop"] * 100, 2) if sc["pop"] else 0.0,
            })
            if st["since"] == year:
                spread_to.append(name_of[sid])
        tot_inf = sum(r["infected"] for r in state_rows)
        tot_death = sum(r["deaths"] for r in state_rows)
        active = active or bool(state_rows)
        out_outbreaks.append({
            "id": ob["id"], "disease": ob["disease"], "alias": ob["alias"],
            "disease_key": ob["disease_key"], "since": ob["since"],
            "age": ob["age"], "total_duration": ob["total_duration"],
            "severity": ob["severity"], "waves": ob["waves"],
            "trans": ob["trans"], "measures": ob["measures"],
            "states": state_rows,
            "totals": {"infected": tot_inf, "deaths": tot_death},
            "spread_to": spread_to, "spread_abroad": ob["spread_abroad"],
        })
    nat_inf = sum(o["totals"]["infected"] for o in out_outbreaks)
    nat_death = sum(o["totals"]["deaths"] for o in out_outbreaks)
    # 应对展示口径: 按本期主导疫情 (最早爆发) 的病种, 只列对该病种有效的
    # 防治科技与对应缓解力度, 避免把奎宁等特效药写到不适用病种上。
    dom_dk = next((o.get("disease_key") for o in out_outbreaks), None)
    if dom_dk:
        m_base_dis, _mi, mitig_techs_dis = _epidemic_mitigation_bits(
            health_law, health_inv, techs, snap.get("literacy"),
            disease_key=dom_dk)
    else:
        m_base_dis, mitig_techs_dis = m_base, mitig_techs
    response = {
        "health_law": (_journal.law_zh(health_law) if health_law
                       else "未建立卫生法律"),
        "health_institution": _journal._institution_level_zh(health_inv),
        "techs": [tech_zh_map.get(t, t) for t in mitig_techs_dis],
        "mitigation_pct": round(min(m_base_dis + m_inst, EPIDEMIC_MITIG_CAP)
                                * 100),
    }
    return {
        "active": active, "year": year, "outbreaks": out_outbreaks,
        "national": {"infected": nat_inf, "deaths": nat_death},
        "response": response,
    }, outbreaks


def simulate_epidemic(melted, snap, ctx, session_dir, year):
    """当年疫情状态: 幂等——epidemic_<year>.json 已存在则直接读取;
    否则由台账 + 存档确定性推演并落盘 (epidemics.json 跨年台账 +
    epidemic_<year>.json 当年快照)。"""
    if not year or not session_dir:
        return {"active": False, "year": year, "outbreaks": [],
                "response": {}}
    ep_path = os.path.join(session_dir, "data", f"epidemic_{year}.json")
    if os.path.exists(ep_path):
        try:
            with open(ep_path, encoding="utf-8") as f:
                ep = json.load(f)
            if ep.get("year") == year:
                return ep
        except Exception:
            pass
    ledger_path = os.path.join(session_dir, "data", "epidemics.json")
    ledger = {}
    if os.path.exists(ledger_path):
        try:
            with open(ledger_path, encoding="utf-8") as f:
                ledger = json.load(f)
        except Exception:
            ledger = {}
    report, carry = _simulate_epidemic_year(melted, snap, ctx, year, ledger)
    os.makedirs(os.path.dirname(ep_path), exist_ok=True)
    with open(ep_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)
    ledger[str(year)] = {"outbreaks": carry}
    with open(ledger_path, "w", encoding="utf-8") as f:
        json.dump(ledger, f, ensure_ascii=False, indent=1)
    return report


def _attach_epidemic(snap, melted, ctx, session_dir):
    """把当年疫情状态挂到快照上 (供 build_journal_data / build_magazine_data
    消费); 快照已有则原样返回, 否则按幂等 simulate_epidemic 计算。"""
    ep = snap.get("epidemic")
    if ep is not None:
        return ep
    ep = simulate_epidemic(melted, snap, ctx, session_dir, snap.get("year"))
    snap["epidemic"] = ep
    return ep

def make_newspaper(year=None, force=True, melted=None, snap=None, ctx=None,
                   folder=None):
    """用存档数据生成报纸 (复用 journal.py)。
    melted/snap 由调用方已熔化/解析时可直接传入, 避免同一年份重复熔化解析。
    未传入 snap 时优先读取当年快照缓存 (snapshot_<year>.json); 缓存命中则
    跳过熔化与完整提取, 只读 JSON (~30KB), 大幅加快重复生成。
    ctx 可选: SaveContext, 由 watch/continue 创建一次并传给报纸与杂志,
    使两个生成函数共享索引/POP/州对象解析 (阶段1)。
    folder 可选: 调用方(后台生成线程)已捕获本次会话文件夹时传入, 全程使用
    该文件夹, 不再读全局 SESSION (换国/新局时不被改走); 缺省沿用原逻辑。"""
    import journal
    cfg = journal.load_config()
    snap_from_cache = False
    cache_folder = None
    if snap is None:
        if melted is None:
            cached = _load_snapshot_cache(cfg["journal_dir"], year)
            if cached[0] is not None:
                snap, cache_folder = cached
                snap_from_cache = True
                print(f"使用快照缓存: "
                      f"{_snapshot_cache_path(cfg['journal_dir'], cache_folder, year)}")
            else:
                data = ensure_fresh_melt()
                if data[1]:
                    print(data[1])
                    return 1
                melted, _ = data
                if ctx is None:
                    ctx = SaveContext(melted)
                snap = extract_full_snapshot(melted, ctx=ctx,
                                            journal_dir=cfg["journal_dir"])
        else:
            if ctx is None:
                ctx = SaveContext(melted)
            # 上一年访谈样本 (防连年重复) 由 extract_full_snapshot 按玩家 TAG
            # 内部补算 (改名兼容), 这里不再预取。
            snap = extract_full_snapshot(melted, ctx=ctx,
                                         journal_dir=cfg["journal_dir"])
    if year and snap.get("year") != year:
        print(f"存档年份 {snap.get('year')} 与请求 {year} 不符")
    bad = _snap_states_health(snap)
    if bad:
        print(bad)
        return 1
    # 首次确定文件夹: 检查根目录同名文件夹, 有则加数字(大南、大南2...); 同局沿用
    if folder is None:
        if not journal.SESSION["folder"]:
            with journal._FOLDER_LOCK:
                if not journal.SESSION["folder"]:
                    if snap_from_cache and cache_folder:
                        journal.SESSION["folder"] = cache_folder
                    else:
                        pid = snap.get("playthrough_id")
                        pid_folder = (_latest_session_folder_by_tag(
                            cfg["journal_dir"], playthrough_id=pid)
                            if pid else None)
                        journal.SESSION["folder"] = pid_folder or \
                            journal.determine_folder(
                                snap.get("player") or "未知名国家",
                                cfg["journal_dir"])
        folder = journal.SESSION["folder"]
    else:
        # 调用方(后台生成线程)已捕获本次会话文件夹: 锁定同步, 换国时不被改走
        with journal._FOLDER_LOCK:
            journal.SESSION["folder"] = folder
    # 疫情台账: 手动命令时快照可能没有 epidemic, 幂等补算/读取
    session_dir = os.path.join(cfg["journal_dir"], folder)
    if cfg.get("epidemic_enabled", True):
        _attach_epidemic(snap, melted, ctx, session_dir)
    # 出版日期随机化: 缓存命中时旧快照可能未抽签 (无 save_date/report_date_rolled),
    # 在此补抽并回写缓存; 已抽过的年份 (salt 未变) 保持不变。
    rolled = journal.roll_report_date(snap, cfg)
    # 快照落盘缓存: 只缓存纯提取结果, 跨年战争由 _merge_prev_year_wars 每次重算
    if not snap_from_cache or rolled:
        _save_snapshot_cache(snap, cfg["journal_dir"], folder, snap.get("year"))
    # 存档层落盘: 补回上一年存档中的「去年战争」(V3 war_manager 只保留进行中战争)
    _merge_prev_year_wars(snap, cfg["journal_dir"], folder)
    jdata = build_journal_data(snap)
    jdata["output_dir"] = folder
    journal.on_block_complete(jdata, cfg, force=force)
    print("报纸生成完成")
    return 0


def make_magazine(year=None, force=True, melted=None, snap=None, cfg=None,
                  ctx=None, folder=None):
    """用存档数据生成杂志 (magazine.py), 复用 make_newspaper 的熔化/快照/
    会话文件夹逻辑, 避免同一年份重复熔化解析。
    cfg 可传入覆盖(如 test 目录), 缺省重新读取 config.json。
    未传入 snap 时优先读取当年快照缓存; 命中后只需读 melt 缓存即可构建杂志数据
    (跳过约 41s 的完整提取, 保留约 10s 的杂志数据构建)。
    ctx 可选: SaveContext, 与 make_newspaper 共享索引/POP/州对象解析 (阶段1)。
    folder 可选: 调用方(后台生成线程)已捕获本次会话文件夹时传入, 全程使用
    该文件夹, 不再读全局 SESSION (换国/新局时不被改走); 缺省沿用原逻辑。"""
    import journal
    cfg = cfg or journal.load_config()
    snap_from_cache = False
    cache_folder = None
    if snap is None:
        if melted is None:
            cached = _load_snapshot_cache(cfg["journal_dir"], year)
            if cached[0] is not None:
                snap, cache_folder = cached
                snap_from_cache = True
                print(f"使用快照缓存: "
                      f"{_snapshot_cache_path(cfg['journal_dir'], cache_folder, year)}")
            else:
                data = ensure_fresh_melt()
                if data[1]:
                    print(data[1])
                    return 1
                melted, _ = data
                if ctx is None:
                    ctx = SaveContext(melted)
                snap = extract_full_snapshot(melted, ctx=ctx,
                                            journal_dir=cfg["journal_dir"])
        else:
            if ctx is None:
                ctx = SaveContext(melted)
            # 上一年访谈样本 (防连年重复) 由 extract_full_snapshot 按
            # playthrough_id/TAG 内部补算 (改名兼容), 这里不再预取。
            snap = extract_full_snapshot(melted, ctx=ctx,
                                        journal_dir=cfg["journal_dir"])
    if year and snap.get("year") != year:
        print(f"存档年份 {snap.get('year')} 与请求 {year} 不符")
    bad = _snap_states_health(snap)
    if bad:
        print(bad)
        return 1
    if folder is None:
        if not journal.SESSION["folder"]:
            with journal._FOLDER_LOCK:
                if not journal.SESSION["folder"]:
                    if snap_from_cache and cache_folder:
                        journal.SESSION["folder"] = cache_folder
                    else:
                        pid = snap.get("playthrough_id")
                        pid_folder = (_latest_session_folder_by_tag(
                            cfg["journal_dir"], playthrough_id=pid)
                            if pid else None)
                        journal.SESSION["folder"] = pid_folder or \
                            journal.determine_folder(
                                snap.get("player") or "未知名国家",
                                cfg["journal_dir"])
        folder = journal.SESSION["folder"]
    else:
        # 调用方(后台生成线程)已捕获本次会话文件夹: 锁定同步, 换国时不被改走
        with journal._FOLDER_LOCK:
            journal.SESSION["folder"] = folder
    # 疫情台账: 手动命令时快照可能没有 epidemic, 幂等补算/读取
    session_dir = os.path.join(cfg["journal_dir"], folder)
    if (cfg.get("epidemic_enabled", True) and snap.get("epidemic") is None
            and melted is None):
        # 旧快照未带疫情: 必须先读熔件补算 (P3 缓存命中路径通常不需要)
        melted, err = load_melted()
        if err:
            melted, err = ensure_fresh_melt()
            if err:
                print(err)
                return 1
        if ctx is None:
            ctx = SaveContext(melted)
    if cfg.get("epidemic_enabled", True):
        _attach_epidemic(snap, melted, ctx, session_dir)
    # 出版日期随机化: 缓存命中时旧快照可能未抽签, 在此补抽并回写缓存
    rolled = journal.roll_report_date(snap, cfg)
    if not snap_from_cache or rolled:
        _save_snapshot_cache(snap, cfg["journal_dir"], folder, snap.get("year"))
    _merge_prev_year_wars(snap, cfg["journal_dir"], folder)
    # P3: 杂志事实层缓存命中时直接复用, 不载熔件、不重建数据
    data_year = snap.get("year") or year
    mag_data = None
    if cfg.get("magazine_data_cache_enabled", True):
        mag_data = _load_magazine_data_cache(session_dir, data_year, cfg, snap)
        if mag_data is not None:
            print(f"使用杂志事实层缓存: "
                  f"{_magazine_data_cache_path(session_dir, data_year)}")
    if mag_data is None:
        # 缺事实层缓存: 读熔件 (约 0.5s) 并构建 (约 7s), 随后落盘
        if melted is None:
            melted, err = load_melted()
            if err:
                melted, err = ensure_fresh_melt()
                if err:
                    print(err)
                    return 1
            if ctx is None:
                ctx = SaveContext(melted)
        mag_data = build_magazine_data(
            melted, snap, session_dir, data_year, ctx=ctx,
            pool_override=cfg.get("magazine_pool_override"),
            pool_size=cfg.get("magazine_pool_size", 3))
        if cfg.get("magazine_data_cache_enabled", True):
            _save_magazine_data_cache(session_dir, data_year, mag_data, cfg, snap)
    jdata = build_journal_data(snap)
    jdata["output_dir"] = folder
    jdata["magazine"] = mag_data
    import magazine
    magazine.generate_magazine(jdata, cfg, force=force)
    print("杂志生成完成")
    return 0


def _generate_async(year, snap, melted=None):
    """后台线程: 并行生成某年报纸与杂志(同一快照 + 同一 SaveContext,
    不重复熔化解析, 也不重复扫描索引/POP/州对象), 不阻塞监控。

    报纸与杂志的 LLM 请求相互独立: 报纸只消费 snap+往年 raw JSON, 杂志只消费
    melted+snap, 两边不读对方输出, 因此顶层并行使总耗时约等于两者较长者,
    而非顺序相加。DeepSeek 官方对 deepseek-v4-flash 的账号级并发上限为 2500,
    本项目两边同时打满也仅约 23 个并发请求, 远低于限流, 并行安全。
    前置步骤(定会话文件夹/落快照缓存/合并去年战争)在线程启动前只做一次:
    - 避免两线程并发写同一 snapshot_<year>.json (已另加 _SNAP_CACHE_LOCK 兜底);
    - 避免两线程并发改写 snap 的 last_year_wars/prev_year_wars (幂等但应只算一次)。"""
    import journal
    cfg = journal.load_config()
    ctx = SaveContext(melted) if melted is not None else None
    # 前置步骤只做一次 (与 make_newspaper/make_magazine 内部的重复步骤幂等)
    # 捕获本次会话文件夹: 主循环在换国/新局时会改 SESSION 全局, 这里锁定
    # 本局全部产物(快照缓存/raw/报纸/杂志/阅读页)的去向, 防止串到别的会话
    folder = journal.SESSION["folder"]
    if not folder:
        with journal._FOLDER_LOCK:
            if not journal.SESSION["folder"]:
                pid = snap.get("playthrough_id")
                pid_folder = (_latest_session_folder_by_tag(
                    cfg["journal_dir"], playthrough_id=pid) if pid else None)
                journal.SESSION["folder"] = pid_folder or \
                    journal.determine_folder(
                        snap.get("player") or "未知名国家", cfg["journal_dir"])
            folder = journal.SESSION["folder"]
    # 疫情台账只在此处算一次: 幂等 + 确定性 (种子=年份), 报纸与杂志两线程
    # 共用同一 snap["epidemic"], 不重复推演、不互相覆盖
    session_dir = os.path.join(cfg["journal_dir"], folder)
    if cfg.get("epidemic_enabled", True):
        _attach_epidemic(snap, melted, ctx, session_dir)
    # 出版日期随机化: 报纸与杂志两线程共用同一 snap, 一次抽签即同年同日期
    journal.roll_report_date(snap, cfg)
    _save_snapshot_cache(snap, cfg["journal_dir"], folder, snap.get("year"))
    _merge_prev_year_wars(snap, cfg["journal_dir"], folder)

    def _run(name, enabled_key, fn):
        try:
            if cfg.get(enabled_key, True):
                fn()
            else:
                print(f"[{datetime.now().strftime('%H:%M:%S')}] {year} 年{name}已在配置中禁用 "
                      f"({enabled_key}=false), 跳过")
        except Exception as e:
            print(f"[{datetime.now().strftime('%H:%M:%S')}] {year} 年{name}生成失败: {e}")

    newspaper_job = lambda: make_newspaper(year=year, force=True, snap=snap,
                                           ctx=ctx, folder=folder)
    magazine_job = lambda: make_magazine(year=year, force=True,
                                         melted=melted, snap=snap, ctx=ctx,
                                         folder=folder)
    if cfg.get("parallel_generation_enabled", True):
        with ThreadPoolExecutor(max_workers=2) as ex:
            futures = [
                ex.submit(_run, "报纸", "newspaper_enabled", newspaper_job),
                ex.submit(_run, "杂志", "magazine_enabled", magazine_job),
            ]
            for f in futures:
                f.result()
    else:
        # 串行模式: 关闭并行开关时按顺序生成, 便于排查限流/报错
        _run("报纸", "newspaper_enabled", newspaper_job)
        _run("杂志", "magazine_enabled", magazine_job)

# ---------------------------------------------------------------------------
# 命令行
# ---------------------------------------------------------------------------

def cmd_check():
    v3 = find_latest_v3()
    if not v3:
        print("未找到存档。"); return 1
    print(f"存档: {v3}")
    print(f"  rakaly: {'已就绪 ' + RAKALY if os.path.exists(RAKALY) else '未找到, 请下载到 ' + RAKALY}")
    if os.path.exists(MELT_CACHE):
        print(f"  melt 缓存: {MELT_CACHE} ({os.path.getsize(MELT_CACHE)/1e6:.0f} MB)")
    else:
        print("  melt 缓存: 无 (运行 'melt' 生成)")
    return 0

def cmd_melt():
    v3 = find_latest_v3()
    if not v3: print("未找到存档。"); return 1
    with _MeltLock():
        _STATES_DB_BOUNDS.clear()
        _REGION_STATE_IDS_CACHE.clear()
        path, err = melt_with_rakaly(v3, force=True)
        if err:
            print(f"熔化失败: {err}")
            return 1
        try:
            with open(MELT_CACHE, "rb") as fp:
                data = fp.read()
        except Exception as e:
            print(f"读取失败: {e}")
            return 1
        if not _melt_ok(data):
            print("熔化结果不完整: 缺少 states.database 或 JSON 截断, 请重试")
            return 1
    return 0

def cmd_sniff():
    melted, err = ensure_fresh_melt()
    if err: print(err); return 1
    snap = extract_full_snapshot(melted)
    print(json.dumps(snap, ensure_ascii=False, indent=2, default=str))
    return 0

def _wait_save_stable(path, seconds=2.0, attempts=4):
    """等待存档文件大小/修改时间连续稳定, 避免在游戏写入中途熔化。"""
    try:
        prev = None
        for _ in range(attempts):
            st = os.stat(path)
            sig = (st.st_size, st.st_mtime_ns)
            if prev is not None and sig == prev:
                return True
            prev = sig
            time.sleep(seconds)
    except OSError:
        return False
    return False


def _rebind_session_folder(cfg, player, player_tag, continue_mode,
                           playthrough_id=None):
    """玩家变化/换国时重定输出文件夹 (SESSION 全局在锁内更新)。

    continue 模式: 沿用同一 playthrough 的最新会话文件夹 (pid 优先,
    TAG/姓名回退); 没有历史会话时新建编号文件夹。
    watch 模式: 先按 playthrough_id 找回同一局已有文件夹 (程序重启/
    存档晚于改名时接回原会话), 找不到才新建 (determine_folder)。
    """
    import journal
    with journal._FOLDER_LOCK:
        if continue_mode:
            folder = _latest_session_folder_by_tag(
                cfg["journal_dir"], player_tag, player,
                playthrough_id=playthrough_id)
            if folder:
                journal.SESSION["folder"] = folder
                print(f"  输出文件夹: [{folder}] (沿用该国历史会话)")
                return
        if playthrough_id:
            folder = _latest_session_folder_by_tag(
                cfg["journal_dir"], playthrough_id=playthrough_id)
            if folder:
                journal.SESSION["folder"] = folder
                print(f"  输出文件夹: [{folder}] (沿用同一局会话)")
                return
        journal.SESSION["folder"] = journal.determine_folder(
            player or "未知名国家", cfg["journal_dir"])
        print(f"  输出文件夹: [{journal.SESSION['folder']}] (新会话)")


def cmd_watch(continue_mode=False):
    import journal
    cfg = journal.load_config()
    print("监控存档中 (只处理本程序启动后保存的存档)...")
    print("启动时记录基准, 之后检测到存档更新才处理; 玩家变化视为新局。")
    # 启动基准: 忽略已有的旧存档, 只处理之后写入的
    baseline = None
    try:
        v0 = find_latest_v3()
        if v0:
            baseline = os.path.getmtime(v0)
            print(f"  基准存档: {os.path.basename(v0)} ({datetime.fromtimestamp(baseline).strftime('%H:%M:%S')})")
            print("  之后保存的新存档才会被处理(避免读老存档)。")
    except Exception:
        pass
    # continue 模式: 沿用该国家最新会话文件夹; 当前年份报纸缺失则先用当前存档补生成
    if continue_mode:
        melted, err = ensure_fresh_melt()
        if err:
            print(err)
            return 1
        ctx = SaveContext(melted)
        meta0 = _parse_meta(melted)
        m_year = re.match(r"(\d{4})", str(meta0.get("game_date", "")))
        year_hint = int(m_year.group(1)) if m_year else None
        # 上一年访谈样本 (防连年重复) 由 extract_full_snapshot 按玩家 TAG 内部补算
        snap = extract_full_snapshot(melted, ctx=ctx,
                                     journal_dir=cfg["journal_dir"])
        bad = _snap_states_health(snap)
        if bad:
            print(bad)
            print("续传模式中止: 快照州名异常, 请检查存档/熔化数据后重试。")
            return 1
        player = snap.get("player") or "未知名国家"
        folder = _latest_session_folder_by_tag(
            cfg["journal_dir"], snap.get("player_tag"), player,
            playthrough_id=snap.get("playthrough_id"))
        if folder:
            journal.SESSION["folder"] = folder
            print(f"续传模式: 沿用最新文件夹 [{folder}]")
        else:
            journal.SESSION["folder"] = journal.determine_folder(player, cfg["journal_dir"])
            print(f"续传模式: 未找到 {player} 的历史文件夹, 将新建 [{journal.SESSION['folder']}]")
        year = snap.get("year")
        if year:
            md_path = os.path.join(cfg["journal_dir"], journal.SESSION["folder"],
                                   "报纸", f"报纸_{year}.md")
            mg_path = os.path.join(cfg["journal_dir"], journal.SESSION["folder"],
                                   "杂志", f"杂志_{year}.md")
            if not os.path.exists(md_path) and cfg.get("newspaper_enabled", True):
                print(f"续传模式: {year} 年报纸缺失, 先用当前存档补生成")
                make_newspaper(year=year, force=True, melted=melted, snap=snap, ctx=ctx)
            if cfg.get("magazine_enabled", True) and not os.path.exists(mg_path):
                print(f"续传模式: {year} 年杂志缺失, 先用当前存档补生成")
                make_magazine(year=year, force=True, melted=melted, snap=snap, ctx=ctx)
            if os.path.exists(md_path) and os.path.exists(mg_path):
                print(f"续传模式: {year} 年报纸与杂志均存在, 进入监控等待下一年。")
    last_mtime = None
    # continue 模式: 以启动快照的玩家/年份为基准, 避免把同局的第一个新存档
    # 误判为「新局或换国」/「新年份」; 换国时再由 _rebind_session_folder 重定
    last_year = snap.get("year") if continue_mode else None
    last_player = snap.get("player") if continue_mode else None
    last_pid = snap.get("playthrough_id") if continue_mode else None
    while True:
        try:
            v3 = find_latest_v3()
            if v3:
                mt = os.path.getmtime(v3)
                if mt != last_mtime and (baseline is None or mt > baseline + 3):
                    if not _wait_save_stable(v3):
                        print(f"[{datetime.now().strftime('%H:%M:%S')}] "
                              f"存档仍在写入, 5 秒后重新检测...")
                        time.sleep(5)
                        continue
                    last_mtime = mt
                    print(f"[{datetime.now().strftime('%H:%M:%S')}] 检测到新存档, 重新熔化...")
                    melted = ensure_fresh_melt()
                    if melted[1]:
                        print(f"  熔化失败: {melted[1]}")
                    else:
                        meta0 = _parse_meta(melted[0])
                        m_year = re.match(r"(\d{4})", str(meta0.get("game_date", "")))
                        year_hint = int(m_year.group(1)) if m_year else None
                        # 上一年访谈样本 (防连年重复) 由 extract_full_snapshot
                        # 按玩家 TAG 内部补算 (改名兼容)
                        snap = extract_full_snapshot(melted[0],
                                                     journal_dir=cfg["journal_dir"])
                        bad = _snap_states_health(snap)
                        if bad:
                            print(bad)
                            time.sleep(30)
                            continue
                        player = snap.get("player")
                        year = snap.get("year")
                        pid = snap.get("playthrough_id")
                        if player and player != last_player:
                            if pid and last_pid and pid == last_pid:
                                # 同一局改名 (如教宗国→天国): 沿用原文件夹,
                                # 且不重置 last_year —— 改名当年已出版的不再重生成
                                print(f"  玩家: {player} (同一局改名, 沿用文件夹 "
                                      f"[{journal.SESSION['folder']}])")
                            else:
                                print(f"  玩家: {player} (新局或换国)")
                                last_year = None
                                _rebind_session_folder(cfg, player,
                                                       snap.get("player_tag"),
                                                       continue_mode, pid)
                            last_player = player
                        if pid:
                            last_pid = pid
                        if year is not None and year != last_year:
                            print(f"  新年份 {year}, 后台生成报纸+杂志 (不阻塞监控)")
                            threading.Thread(target=_generate_async,
                                             args=(year, snap, melted[0]),
                                             daemon=True).start()
                            last_year = year
                        else:
                            print(f"  年份 {year} 未变, 跳过(避免重复)")
            time.sleep(30)
        except KeyboardInterrupt:
            print("已停止。"); return 0
        except Exception as e:
            print(f"出错: {e}"); time.sleep(30)

def cmd_continue():
    return cmd_watch(continue_mode=True)


def cmd_build_loc():
    """强制重建本地化缓存 (游戏升级/启停 Mod 后手动运行)。"""
    t0 = time.time()
    table, fp = _build_loc_table()
    if not table:
        print("本地化重建未取到任何键: 请检查 config.json 的 game_dir 与游戏安装。")
        return 1
    cached = _read_loc_cache()
    if cached and len(table) < len(cached[0]) * 0.6:
        print(f"重建结果偏小 ({len(table)} 键 < 旧表 {len(cached[0])} 键的六成), "
              f"疑游戏目录不可用; 未覆盖 {LOC_CACHE_PATH}。")
        return 1
    if not _save_loc_cache(table, fp):
        return 1
    print(f"本地化表已重建: {len(table)} 键, 用时 {time.time() - t0:.2f}s")
    print(f"输出: {LOC_CACHE_PATH}")
    print(f"来源: 游戏 + {len(fp.get('mods') or [])} 个启用 Mod")
    return 0


def cmd_loc_status():
    """只读比对缓存指纹, 不重建。"""
    cached = _read_loc_cache()
    if not cached:
        print(f"本地化表缺失或不可解析: {LOC_CACHE_PATH}")
        print("请运行 重建本地化表.bat (或 python journal_save.py build-loc)。")
        return 1
    table, old_fp = cached
    fp = _loc_fingerprint()
    print(f"缓存: {LOC_CACHE_PATH}")
    print(f"键数: {len(table)}")
    if (old_fp or {}).get("hash") == (fp or {}).get("hash"):
        print("指纹一致: 缓存与当前游戏/playset 一致。")
        return 0
    print("指纹不一致: 游戏或启用 Mod 已变化, 请运行 重建本地化表.bat 更新。")
    return 1


def main():
    cmds = {"check": cmd_check, "melt": cmd_melt, "sniff": cmd_sniff,
            "newspaper": make_newspaper, "magazine": make_magazine,
            "watch": cmd_watch,
            "continue": cmd_continue,
            "build-loc": cmd_build_loc, "loc-status": cmd_loc_status}
    cmd = sys.argv[1] if len(sys.argv) > 1 else "check"
    args = sys.argv[2:] if len(sys.argv) > 2 else []
    if cmd not in cmds:
        print("可用: check | melt | sniff | newspaper [年份] | magazine [年份] | "
              "watch | continue | build-loc | loc-status"); return 1
    kwargs = {}
    if cmd in ("newspaper", "magazine") and args:
        kwargs["year"] = int(args[0]) if args[0].isdigit() else None
    return cmds[cmd](**kwargs)

if __name__ == "__main__":
    sys.exit(main())
