#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""重算存量数据里统一类战争目标的自然语言措辞 (nl)。

1.15 的统一目标精确到州, 旧代码把 nl 写成「某国要求统一<目标国>」。
本脚本按已存的结构化字段 (state_zh/region_zh/target_zh/holder_zh)
重算 unification / unification_leadership 两条的 nl, 其余类型原样保留。

用法:
  python tools/repair_war_goal_nl.py [--dry-run] [--folder 教宗国2]

幂等: 已是新措辞的文件不会重写; 缺州名的统一目标保持原样。
扫描 <journal_dir>/<folder>/data 下的 raw_*.json / snapshot_*.json /
magazine_data_*.json。
"""
import argparse
import glob
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

import journal_save as js  # noqa: E402


def _recompute(goal):
    """返回新 nl; 无法确定时返回 None (保持原值)。"""
    typ = goal.get("type")
    if typ not in ("unification", "unification_leadership"):
        return None
    st = goal.get("state_zh") or goal.get("region_zh")
    if typ == "unification" and not st:
        return None
    demand = js._unification_demand_zh(
        typ, goal.get("target_zh"), st, goal.get("formation_zh"))
    holder = goal.get("holder_zh")
    return f"{holder}要求{demand}" if holder else demand


def _goal_lists(obj):
    """raw/snapshot 顶层与 magazine_data 的 data 层都可能有 war_goals。"""
    if not isinstance(obj, dict):
        return []
    out = []
    if isinstance(obj.get("war_goals"), list):
        out.append(obj["war_goals"])
    data = obj.get("data")
    if isinstance(data, dict) and isinstance(data.get("war_goals"), list):
        out.append(data["war_goals"])
    return out


def _repair_file(path, dry_run):
    try:
        with open(path, "r", encoding="utf-8") as fp:
            obj = json.load(fp)
    except (OSError, ValueError) as e:
        print(f"跳过 {path}: {e}")
        return 0
    changed = 0
    for goals in _goal_lists(obj):
        for g in goals:
            if not isinstance(g, dict):
                continue
            new = _recompute(g)
            if new and new != g.get("nl"):
                if dry_run and changed < 3:
                    print(f"  {g.get('type')}: {g.get('nl')!r} -> {new!r}")
                g["nl"] = new
                changed += 1
    if changed and not dry_run:
        indent = 2 if os.path.basename(path).startswith("raw_") else None
        with open(path, "w", encoding="utf-8") as fp:
            json.dump(obj, fp, ensure_ascii=False, indent=indent)
    return changed


def main():
    ap = argparse.ArgumentParser(description="重算统一类战争目标的 nl")
    ap.add_argument("--dry-run", action="store_true", help="只统计, 不写文件")
    ap.add_argument("--folder", help="只处理指定会话文件夹 (缺省全部)")
    args = ap.parse_args()

    cfg = js._journal.load_config()
    journal_dir = cfg["journal_dir"]
    if args.folder:
        folders = [args.folder]
    else:
        try:
            folders = sorted(
                fn for fn in os.listdir(journal_dir)
                if os.path.isdir(os.path.join(journal_dir, fn, "data")))
        except OSError as e:
            print(f"无法读取输出目录: {e}")
            return 1
    total_files = total_goals = 0
    for folder in folders:
        data_dir = os.path.join(journal_dir, folder, "data")
        files = []
        for pat in ("raw_*.json", "snapshot_*.json", "magazine_data_*.json"):
            files.extend(glob.glob(os.path.join(data_dir, pat)))
        folder_goals = folder_files = 0
        for path in sorted(set(files)):
            n = _repair_file(path, args.dry_run)
            if n:
                folder_goals += n
                folder_files += 1
                print(f"{'[dry-run] ' if args.dry_run else ''}"
                      f"{os.path.relpath(path, journal_dir)}: {n} 条")
        if folder_goals:
            print(f"== {folder}: {folder_files} 个文件, {folder_goals} 条目标")
        total_files += folder_files
        total_goals += folder_goals
    print(f"完成: {total_files} 个文件, {total_goals} 条目标"
          + (" (dry-run, 未写入)" if args.dry_run else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
