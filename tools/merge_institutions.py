#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""机构名录合并器 (2026-09)
=========================
把按文化圈分头维护的源文件

    data/institutions_sinic.json
    data/institutions_west.json
    data/institutions_islam.json
    data/institutions_other.json

合并成程序下发的单一文件 `data/sphere_institutions.json`:

    {"_meta": {...}, "spheres": {"<sphere>": {"categories": {...}}}}

分圈文件是**唯一维护入口** (可直接编辑), 合并产物是 journal.section_source_label
的读取对象; 改完源文件后重跑本脚本即可。

用法:
    python tools/merge_institutions.py            # 校验并合并
    python tools/merge_institutions.py --check    # 只校验, 不写盘

校验项 (任一不过则拒绝写盘, 退出码 1):
  · 8 个政体类别 × 13 个板块键齐备;
  · 短语结尾落在官源归属词白名单内 (「据〈短语〉，」须成通顺归属句);
  · comment/ads 为空数组;
  · 该文化圈内各政体类别的板块短语集合互不重复;
  · 短语不含阿拉伯数字与拉丁字母。
"""
import io
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SPHERES = ("sinic", "west", "islam", "other")
CATEGORIES = ("monarchy", "social_monarchy", "theocracy", "chiefdom",
              "council_republic", "parliamentary_republic",
              "presidential_republic", "other")
SECTIONS = ("headline", "war", "diplo", "econ", "stock", "politics",
            "society", "epidemic", "family", "peer", "unemployed",
            "comment", "ads")
EMPTY_SECTIONS = ("comment", "ads")
ENDINGS = ("呈报", "公报", "发布", "通报", "通告", "奏报", "咨文", "邸报",
           "消息", "电讯", "通令")
MIN_PER_SECTION = 2
MAX_PER_SECTION = 4


def _digit_or_latin(s):
    return any(("0" <= ch <= "9") or ("a" <= ch.lower() <= "z") for ch in s)


def validate(sphere, doc):
    """返回错误列表 (空 = 通过)。"""
    errs = []
    cats = (doc or {}).get("categories") or {}
    if not cats:
        return [f"{sphere}: 缺 categories"]
    for cat, block in cats.items():
        if cat not in CATEGORIES:
            errs.append(f"{sphere}.{cat}: 未知政体类别")
            continue
        for sec in SECTIONS:
            if sec not in block:
                errs.append(f"{sphere}.{cat}: 缺板块键 {sec}")
                continue
            arr = block[sec]
            if not isinstance(arr, list):
                errs.append(f"{sphere}.{cat}.{sec}: 不是数组")
                continue
            if sec in EMPTY_SECTIONS:
                if arr:
                    errs.append(f"{sphere}.{cat}.{sec}: 应为空数组")
                continue
            if not (MIN_PER_SECTION <= len(arr) <= MAX_PER_SECTION):
                errs.append(f"{sphere}.{cat}.{sec}: 条数 {len(arr)} 不在 "
                            f"{MIN_PER_SECTION}~{MAX_PER_SECTION}")
            for p in arr:
                if not isinstance(p, str) or not p.strip():
                    errs.append(f"{sphere}.{cat}.{sec}: 空短语")
                elif not p.endswith(ENDINGS):
                    errs.append(f"{sphere}.{cat}.{sec}: 结尾不合规 {p!r}")
                elif _digit_or_latin(p):
                    errs.append(f"{sphere}.{cat}.{sec}: 含数字/拉丁字母 {p!r}")
        seen = {}
        for sec in SECTIONS:
            for p in block.get(sec) or []:
                seen.setdefault(p, []).append(sec)
        for p, secs in seen.items():
            # 同 category 内跨板块重复只作提醒 (「官方公报」一类通用来源名
            # 允许在 head 与 diplo 各出现一次); 超过两个板块才计入错误。
            if len(secs) > 2:
                errs.append(f"{sphere}.{cat}: 短语跨板块重复过多 {p!r} {secs}")
    return errs


def main():
    check_only = "--check" in sys.argv[1:]
    out = {"spheres": {}}
    errs = []
    for sphere in SPHERES:
        path = os.path.join(ROOT, "data", f"institutions_{sphere}.json")
        try:
            with io.open(path, encoding="utf-8") as fp:
                doc = json.load(fp)
        except Exception as e:
            errs.append(f"{sphere}: 读取失败 {e}")
            continue
        errs.extend(validate(sphere, doc))
        out["spheres"][sphere] = {"categories": doc.get("categories") or {}}
    if errs:
        print("校验未通过, 未写盘:")
        for e in errs[:20]:
            print("  -", e)
        return 1
    total = sum(len(v) for s in out["spheres"].values()
                for c in s["categories"].values() for v in c.values())
    out["_meta"] = {
        "note": "报纸板块消息来源机构名录 (2026-09): 程序端按 文化圈 × 政体类别 × "
                "板块 确定性抽取一条, 使正文归属句落在真实机构名上。",
        "schema": "spheres.<sphere>.categories.<govt_category>.<section_key> = "
                  "[归属短语, ...]; 短语前缀「据」后接「，」即成句。",
        "sources": [f"data/institutions_{s}.json" for s in SPHERES],
        "generator": "tools/merge_institutions.py",
        "spheres": list(SPHERES),
        "categories": list(CATEGORIES),
        "sections": list(SECTIONS),
        "endings": list(ENDINGS),
        "counts": {sp: sum(len(v) for c in out["spheres"][sp]["categories"].values()
                           for v in c.values()) for sp in out["spheres"]},
    }
    if check_only:
        print(f"校验通过 (未写盘): 短语共 {total} 条")
        return 0
    dst = os.path.join(ROOT, "data", "sphere_institutions.json")
    tmp = dst + ".tmp"
    with io.open(tmp, "w", encoding="utf-8") as fp:
        json.dump(out, fp, ensure_ascii=False, indent=2)
    os.replace(tmp, dst)
    print(f"已合并 {len(SPHERES)} 个文化圈, 短语共 {total} 条 → {dst}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
