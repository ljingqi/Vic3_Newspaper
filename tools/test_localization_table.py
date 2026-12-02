#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本地化表缓存/指纹/目录发现回归单测。

用法: python tools/test_localization_table.py
"""
import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import journal_save as js

PASS = 0
FAIL = 0


def check(name, got, want):
    global PASS, FAIL
    ok = got == want
    PASS += ok
    FAIL += not ok
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: got={got!r}"
          + ("" if ok else f" want={want!r}"))


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fp:
        fp.write(text)


def setup_tree(tmp):
    game = os.path.join(tmp, "game")
    mod = os.path.join(tmp, "mod1")
    user = os.path.join(tmp, "user")
    write(os.path.join(game, "localization", "english", "game.yml"),
          'shared: "English"\n'
          'en_only_game: "English only"\n'
          'esc: "a\\"b"\n'
          'slash: "a\\\\b"\n')
    write(os.path.join(game, "localization", "simp_chinese", "game.yml"),
          'shared: "中文"\n'
          'cn_only: "中文专有"\n')
    write(os.path.join(game, "localization", "replace", "simp_chinese",
                       "replace.yml"),
          'shared: "游戏覆盖"\n'
          'replace_only: "覆盖专有"\n')
    write(os.path.join(mod, "localization", "simp_chinese", "mod.yml"),
          'shared: "Mod中文"\n'
          'mod_only: "模组专有"\n')
    write(os.path.join(mod, "localization", "english", "mod_en.yml"),
          'en_only_mod: "Mod English"\n')
    write(os.path.join(user, "content_load.json"),
          json.dumps({"enabledMods": [{"path": mod}]}, ensure_ascii=False))
    return game, mod, user


def main():
    tmp = tempfile.mkdtemp(prefix="journal_loc_test_")
    old = (js.GAME_DIR, js.WORKSHOP_DIR, js.GAME_LOCALIZATION,
           js._CFG_PATHS.get("v3_user_dir"), js.LOC_CACHE_PATH,
           js._LOC_ALL, js._LOC_FP_CACHE)
    try:
        game, mod, user = setup_tree(tmp)
        js.GAME_DIR = tmp
        js.GAME_LOCALIZATION = os.path.join(
            game, "localization", "simp_chinese")
        js.WORKSHOP_DIR = ""
        js._CFG_PATHS["v3_user_dir"] = user
        js.LOC_CACHE_PATH = os.path.join(tmp, "data", "localization_zh.json")
        js._LOC_ALL = None
        js._LOC_FP_CACHE = None

        roots = js._loc_roots()
        check("根目录顺序 游戏→Mod",
              [name for name, _p in roots], ["game", "mod0"])
        dirs = js._loc_dirs()
        check("中文目录含 replace",
              os.path.join(game, "localization", "replace", "simp_chinese")
              in dirs, True)

        table, fp = js._build_loc_table()
        check("中文覆盖英文", table.get("shared"), "Mod中文")
        check("英文回退", table.get("en_only_game"), "English only")
        check("Mod 英文回退", table.get("en_only_mod"), "Mod English")
        check("replace 目录生效", table.get("replace_only"), "覆盖专有")
        check("转义双引号", table.get("esc"), 'a"b')
        check("转义反斜杠", table.get("slash"), "a\\b")
        check("指纹含哈希", bool(fp.get("hash")), True)
        check("指纹列出启用 Mod", fp.get("mods"), [mod])

        check("缓存写入", js._save_loc_cache(table, fp), True)
        cached = js._read_loc_cache()
        check("缓存读取键数", len(cached[0]), len(table))
        check("缓存指纹一致", cached[1].get("hash"), fp.get("hash"))

        js._LOC_ALL = None
        js._LOC_FP_CACHE = None
        loaded = js._load_loc_all()
        check("运行期读缓存", loaded.get("shared"), "Mod中文")

        write(os.path.join(mod, "localization", "simp_chinese", "new.yml"),
              'new_key: "新键"\n')
        js._LOC_ALL = None
        js._LOC_FP_CACHE = None
        stale = js._load_loc_all()
        check("指纹不符沿用旧缓存", stale.get("new_key"), None)

        os.remove(js.LOC_CACHE_PATH)
        js._LOC_ALL = None
        js._LOC_FP_CACHE = None
        live = js._load_loc_all()
        check("无缓存现场扫描", live.get("new_key"), "新键")
        check("现场扫描不自动落盘", os.path.exists(js.LOC_CACHE_PATH), False)
    finally:
        (js.GAME_DIR, js.WORKSHOP_DIR, js.GAME_LOCALIZATION,
         js._CFG_PATHS["v3_user_dir"], js.LOC_CACHE_PATH,
         js._LOC_ALL, js._LOC_FP_CACHE) = old
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\n结果: {PASS} 通过, {FAIL} 失败")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
