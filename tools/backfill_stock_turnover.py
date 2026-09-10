#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""给已落盘的 raw_*.json 月K补算「月换手率」(turnover, 2026-09)。

背景: 阅读页股市图新增成交量副图; 成交量 = 月换手率 × 公司股本。
换手率与价格路径同属「程序模拟口径」(存档不含成交记录), 由
journal_save._attach_turnover 按月K收盘路径 + 确定性种子算出 —— 因此
**不需要重新熔存档**, 直接对已有 raw JSON 补算即可, 且只新增 turnover 字段,
月K四值与其它字段一字不动。

用法:
    python tools/backfill_stock_turnover.py [会话名 ...]     # 省略则全部会话
    python tools/backfill_stock_turnover.py --check           # 只报差异, 不写入
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import journal_save as js  # noqa: E402

_OHLC = ("open", "high", "low", "close")


def _patch_monthly(monthly, name, year):
    """就地补 turnover; 返回 (是否改动, 旧四值指纹)。"""
    before = [[mo.get(k) for k in _OHLC] for mo in monthly]
    js._attach_turnover(name, year, monthly, None)
    after = [[mo.get(k) for k in _OHLC] for mo in monthly]
    return before != after, before, after


def patch_file(path, write=True):
    """返回 (标的数, 改动数, 月K被改动的标的列表)。"""
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    sm = raw.get("stock_market")
    if not isinstance(sm, dict):
        return 0, 0, []
    year = raw.get("year") or sm.get("year")
    n_series = n_changed = 0
    ohlc_changed = []
    ex = sm.get("exchange_index")
    targets = []
    if isinstance(ex, dict) and ex.get("monthly"):
        targets.append(("exchange_index", ex, ex["monthly"]))
    for c in sm.get("companies") or []:
        if c.get("monthly"):
            targets.append((c.get("name") or "", c, c["monthly"]))
    for name, holder, monthly in targets:
        n_series += 1
        need = any(not isinstance(mo.get("turnover"), (int, float))
                   for mo in monthly)
        if need:
            n_changed += 1
        changed, before, after = _patch_monthly(monthly, name, year)
        if changed:
            ohlc_changed.append(name)
    if write and n_changed:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(raw, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    return n_series, n_changed, ohlc_changed


def main():
    args = [a for a in sys.argv[1:]]
    write = "--check" not in args
    args = [a for a in args if not a.startswith("--")]
    base = os.path.join(ROOT, "output")
    sessions = args or [d for d in sorted(os.listdir(base))
                        if os.path.isdir(os.path.join(base, d))]
    tot_series = tot_changed = 0
    bad = []
    for sess in sessions:
        ddir = os.path.join(base, sess, "data")
        if not os.path.isdir(ddir):
            continue
        files = sorted(fn for fn in os.listdir(ddir)
                       if fn.startswith("raw_") and fn.endswith(".json"))
        s_series = s_changed = 0
        for fn in files:
            n_series, n_changed, ohlc_changed = patch_file(
                os.path.join(ddir, fn), write=write)
            s_series += n_series
            s_changed += n_changed
            if ohlc_changed:
                bad.append(f"{sess}/{fn}: {ohlc_changed[:3]}")
        if s_changed:
            print(f"[{sess}] {len(files)} 年, {s_series} 个标的, "
                  f"{s_changed} 个补 turnover{'（预演）' if not write else ''}")
        tot_series += s_series
        tot_changed += s_changed
    print(f"完成: {tot_series} 个标的, {tot_changed} 个需要补 turnover")
    if bad:
        print("警告: 以下标的的月K四值发生变化 (不应发生):")
        for b in bad[:10]:
            print("  ", b)
        return 1
    print("月K四值全部未改动" if write else "（--check 预演, 未写入）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
