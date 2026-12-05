#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""同一局改名 (PAP→ITA / 教宗国→天国) 的会话匹配回归自检。

用法: python tools/test_rename_session.py
覆盖:
- snapshot_from_country / build_journal_data 落盘 playthrough_id
- _prev_year_candidates / _load_prev_year_snapshot / _load_prev_year_interview
  按 pid 跨 TAG/国名接续, 不同 pid 即便同 TAG 也排除
- _latest_session_folder_by_tag 先按 pid 取最新年份文件夹, 再回退 TAG/姓名

不读真实存档、不调 API, 秒级。
"""
import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

import journal_save as js

PASS = 0
FAIL = 0
PID_A = "472c937a-be44-4c6c-8e6a-8f15fee45615"


def check(name, got, want):
    global PASS, FAIL
    ok = got == want
    PASS += ok
    FAIL += not ok
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: got={got!r}"
          + ("" if ok else f" want={want!r}"))


def _write_snap(journal_dir, folder, year, player, tag, pid, interview=None):
    data_dir = os.path.join(journal_dir, folder, "data")
    os.makedirs(data_dir, exist_ok=True)
    snap = {"year": year, "player": player, "player_tag": tag,
            "playthrough_id": pid,
            "_meta": {"year": year, "player": player,
                      "playthrough_id": pid}}
    if interview is not None:
        snap["family_interview"] = interview
    with open(os.path.join(data_dir, f"snapshot_{year}.json"),
              "w", encoding="utf-8") as fp:
        json.dump(snap, fp, ensure_ascii=False)


def main():
    # 0) meta 解析: playthrough_id 在 gamestate 顶层 (meta_data 的兄弟键)
    blob = (b'{"meta_data":{"game_date":"1859.1.1","name":"\xe5\xa4\xa9\xe5\x9b\xbd"},'
            b'"playthrough_id":"pid-X","date":"1859.1.1"}')
    check("meta 解析顶层 playthrough_id",
          js._parse_meta(blob).get("playthrough_id"), "pid-X")

    tmp = tempfile.mkdtemp(prefix="journal_rename_")
    try:
        # 同一局: 教宗国2 (1856/1857, PAP) → 天国 (1858, ITA)
        _write_snap(tmp, "教宗国2", 1856, "教宗国", "PAP", PID_A)
        _write_snap(tmp, "教宗国2", 1857, "教宗国", "PAP", PID_A,
                    interview={"workplace_id": 7, "location": 1})
        _write_snap(tmp, "天国", 1858, "天国", "ITA", PID_A)
        # 另一局同 TAG 的干扰项
        _write_snap(tmp, "墨西哥", 1857, "墨西哥", "MEX", "pid-other")
        _write_snap(tmp, "墨西哥", 1858, "墨西哥", "MEX", "pid-other")

        # 1) 落盘
        snap = js.snapshot_from_country(
            None, {"playthrough_id": PID_A, "game_date": "1859.1.1",
                   "name": "天国", "version": "1.15.3"})
        check("快照落盘 playthrough_id", snap.get("playthrough_id"), PID_A)
        jdata = js.build_journal_data(
            {"playthrough_id": PID_A, "date": "1859.1.1", "year": 1859,
             "player": "天国", "player_tag": "ITA", "govt": "monarchy"})
        check("raw 落盘 playthrough_id", jdata.get("playthrough_id"), PID_A)

        # 2) 上一年快照: pid 优先, 跨 TAG/国名接续
        cands = js._prev_year_candidates(
            tmp, 1858, player="天国", tag="ITA", playthrough_id=PID_A)
        check("pid 跨 TAG 接续上年快照", [f for f, _s in cands], ["教宗国2"])
        check("无 pid 时按 TAG 不接续",
              js._prev_year_candidates(tmp, 1858, player="天国", tag="ITA"), [])
        check("不同 pid 同 TAG 排除",
              js._prev_year_candidates(
                  tmp, 1858, player="墨西哥", tag="MEX",
                  playthrough_id="pid-new"), [])
        prev = js._load_prev_year_snapshot(
            tmp, 1858, "天国", tag="ITA", playthrough_id=PID_A)
        check("上年快照取到 1857 版", (prev or {}).get("year"), 1857)
        iv = js._load_prev_year_interview(
            tmp, 1858, "天国", tag="ITA", playthrough_id=PID_A)
        check("上年访谈样本接续", (iv or {}).get("workplace_id"), 7)

        # 3) 最新会话: pid 命中按年份取最新 (天国 1858 > 教宗国2 1857)
        check("pid 找最新文件夹",
              js._latest_session_folder_by_tag(
                  tmp, tag="ITA", player="天国", playthrough_id=PID_A),
              "天国")
        check("pid-only 找最新文件夹",
              js._latest_session_folder_by_tag(tmp, playthrough_id=PID_A),
              "天国")
        check("无 pid 回退 TAG",
              js._latest_session_folder_by_tag(tmp, tag="ITA", player="天国"),
              "天国")

        # 4) 回归: 新开一局 (新 pid) + 存在无 pid/无 tag 的旧版目录 (如里奥格兰德共和国),
        #    只传 playthrough_id 绝不能错绑到旧版目录
        _write_snap(tmp, "里奥格兰德共和国", 1837, "里奥格兰德共和国", None, None)
        _write_snap(tmp, "大清", 1837, "大清", "CHI", None)
        check("新 pid-only 不误落无 pid 旧目录",
              js._latest_session_folder_by_tag(tmp, playthrough_id="pid-brand-new-usa"),
              None)
        check("全空参数不匹配任何目录",
              js._latest_session_folder_by_tag(tmp),
              None)
        check("tag-only 不误匹配 player_tag 为空的旧目录",
              js._latest_session_folder_by_tag(tmp, tag="USA"),
              None)
        check("tag-only 精确命中旧目录",
              js._latest_session_folder_by_tag(tmp, tag="CHI"),
              "大清")
        check("上年候选全空条件不误返回旧目录",
              js._prev_year_candidates(tmp, 1838, playthrough_id="pid-brand-new-usa"),
              [])
        check("上年候选 tag-only 不误返回 player_tag 为空旧目录",
              js._prev_year_candidates(tmp, 1838, tag="USA"),
              [])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\n结果: {PASS} 通过, {FAIL} 失败")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
