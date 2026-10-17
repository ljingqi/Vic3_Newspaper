#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""宪法数据回填器 (2026-09)
==========================
报纸「政界动态」正文里的《现行宪法要览》附刊已废止, 宪法改由阅读页右侧悬浮窗
呈现, 数据源为每会话 `data/constitution_<年份>.json`。新生成的年份由
`journal.save_raw_data` 自动落盘; 本脚本为**存量 output 目录**补齐该文件:

    python tools/backfill_constitution.py                  # 处理 config.json 的 journal_dir
    python tools/backfill_constitution.py 奥斯曼帝国        # 只处理指定会话文件夹
    python tools/backfill_constitution.py --dry-run        # 只统计, 不写盘

数据完全来自 `data/raw_<年份>.json` 的 active_laws / active_amendments,
不需要存档、不需要游戏本地化文件, 也不调用 LLM。
"""
import io
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import journal  # noqa: E402


def _journal_dir():
    try:
        with io.open(os.path.join(ROOT, "config.json"), encoding="utf-8") as f:
            cfg = json.load(f)
        d = cfg.get("journal_dir")
        if d:
            return d if os.path.isabs(d) else os.path.join(ROOT, d)
    except Exception:
        pass
    return os.path.join(ROOT, "output")


def main(argv):
    args = [a for a in argv if not a.startswith("-")]
    dry = "--dry-run" in argv
    base = _journal_dir()
    folders = args or sorted(
        d for d in os.listdir(base) if os.path.isdir(os.path.join(base, d)))
    written = skipped = 0
    for folder in folders:
        data_dir = os.path.join(base, folder, "data")
        if not os.path.isdir(data_dir):
            continue
        for fn in sorted(os.listdir(data_dir)):
            m = re.fullmatch(r"raw_(\d{4})\.json", fn)
            if not m:
                continue
            try:
                with io.open(os.path.join(data_dir, fn), encoding="utf-8") as f:
                    data = json.load(f)
            except Exception as e:
                print(f"  跳过 {folder}/{fn}: 读取失败 {e}")
                continue
            payload = journal.constitution_payload(data)
            if not payload.get("chapters"):
                skipped += 1
                continue
            if dry:
                written += 1
                print(f"  [dry] {folder} {m.group(1)}年: "
                      f"{len(payload['chapters'])} 章 / "
                      f"{len(payload['other_amendments'])} 条其他附则")
                continue
            path = journal.write_constitution_json(data, data_dir)
            if path:
                written += 1
                print(f"  写出 {os.path.relpath(path, ROOT)}")
            else:
                skipped += 1
    print(f"完成: 写出 {written} 份, 跳过 {skipped} 份 (无现行法律数据)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
