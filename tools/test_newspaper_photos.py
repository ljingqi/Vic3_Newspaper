# -*- coding: utf-8 -*-
"""报纸历史黑白配图库与五维 Tag 匹配引擎离线回归测试 (test_newspaper_photos.py)"""

import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from PIL import Image
import htmlview as HV
import newspaper_photos as NP

FAILS = 0


def check(cond, msg):
    global FAILS
    if not cond:
        print(f"  FAIL  {msg}")
        FAILS += 1


def test_catalog_integrity():
    print("[1] 照片库与 data/photo_catalog.json 完整性、版权与防穿越门禁校验")
    cpath = NP.DEFAULT_CATALOG_PATH
    pdir = NP.DEFAULT_PHOTOS_DIR
    check(os.path.isfile(cpath), f"缺少目录文件: {cpath}")
    check(os.path.isdir(pdir), f"缺少照片目录: {pdir}")
    if not os.path.isfile(cpath):
        return []
    with open(cpath, encoding="utf-8") as f:
        data = json.load(f)
    photos = data.get("photos") or []
    check(len(photos) >= 80, f"照片库数量不足 80 张: {len(photos)}")

    seen_ids = set()
    seen_files = set()
    sphere_counts = {}
    early_sinic = 0
    early_west = 0
    valid_spheres = {"sinic", "west", "islam", "other", "global"}
    pd_re = re.compile(r"public\s*domain|^pd\b|pd-|cc0", re.I)

    for ph in photos:
        pid = ph.get("id") or ""
        fn = ph.get("file") or ""
        check(bool(pid) and pid not in seen_ids, f"重复或空 id: {pid}")
        seen_ids.add(pid)
        check(bool(fn) and fn not in seen_files, f"重复或空文件名: {fn}")
        seen_files.add(fn)

        fpath = os.path.join(pdir, fn)
        check(os.path.isfile(fpath), f"照片文件缺失: {fn}")
        if os.path.isfile(fpath):
            sz = os.path.getsize(fpath)
            check(5_000 <= sz <= 350_000, f"文件体积异常 ({sz}B): {fn}")
            try:
                with Image.open(fpath) as im:
                    im.verify()
            except Exception as e:
                check(False, f"图片损坏 {fn}: {e}")

        cap = (ph.get("caption") or "").strip()
        check(4 <= len(cap) <= 36, f"图注长度异常 ({pid}): {cap!r}")
        check(not re.search(r"[A-Za-z]{3,}", cap), f"图注不应含英文词 ({pid}): {cap!r}")

        lic = (ph.get("license") or "").strip()
        check(bool(pd_re.search(lic)), f"非公有领域版权 ({pid}): {lic!r}")
        check(str(ph.get("source_url") or "").startswith("http"), f"缺少来源 URL ({pid})")

        spheres = ph.get("spheres") or []
        check(bool(spheres) and set(spheres) <= valid_spheres, f"非法 spheres ({pid}): {spheres}")
        for sp in spheres:
            sphere_counts[sp] = sphere_counts.get(sp, 0) + 1

        era = ph.get("era") or []
        check(len(era) == 2 and era[0] <= era[1], f"非法 era ({pid}): {era}")
        check(bool(ph.get("topics")), f"缺少 topics ({pid})")
        check(bool(ph.get("sections")), f"缺少 sections ({pid})")
        check(not (set(ph.get("sections") or []) & {"letters", "ads"}),
              f"sections 不应包含 letters/ads ({pid}): {ph.get('sections')}")
        check(len(ph.get("keywords") or []) >= 4, f"keywords 过少 ({pid})")

        if not ph.get("tech_requires") and len(era) == 2 and era[0] <= 1850:
            if "sinic" in spheres or "global" in spheres:
                early_sinic += 1
            if "west" in spheres or "global" in spheres:
                early_west += 1

    print(f"      总计 {len(photos)} 张，文化圈分布: {sphere_counts}")
    for sp in ("sinic", "west", "islam", "other", "global"):
        check(sphere_counts.get(sp, 0) >= 6, f"文化圈 {sp} 照片过少: {sphere_counts.get(sp, 0)}")
    check(early_sinic >= 10, f"1836-1850 早期中华圈可用照片过少: {early_sinic}")
    check(early_west >= 10, f"1836-1850 早期西方可用照片过少: {early_west}")
    return NP.load_catalog(force_reload=True)


def test_gates_and_html_format(catalog):
    print("[2] 科技防穿越、跨文化隔离与无悬停来源 HTML 校验")
    if not catalog:
        check(False, "空照片库跳过门禁测试")
        return

    sample_html = (
        '<h1 class="masthead">测试日报</h1>'
        '<h2>本期焦点</h2>'
        '<p>本年度国家大力修建铁路、广设蒸汽机车与铁甲舰队，港口货栈往来不绝，商船满载货物出超甚巨。</p>'
        '<p>次段正文继续叙述海港与贸易局势。</p><hr>'
        '<h2>民族宗教与社会</h2>'
        '<p>坊间寺社学堂林立，商铺街巷热闹非凡，市井百姓纷纷入塾识字。</p><hr>'
        '<h2>读者来信</h2><p>一封读者来信。</p><hr>'
        '<h2>广告与启示</h2><p>一则商号告白。</p>'
    )

    # 1) 1836 德川幕府无铁路/铁甲舰科技: 不得选出含 railways/ironclad_tech/electrical_generation 或西欧专属图
    raw_1836 = {
        "year": 1836, "player": "德川幕府", "tag": "JAP",
        "primary_cultures": ["大和"],
        "family_interview": {"culture_key": "japanese"},
        "tech_keys": ["manufacturies", "urbanization", "navigation"],
        "trade": {"balance": -100},
    }
    p36 = NP.select_issue_photos(sample_html, raw_1836, catalog, folder="德川幕府", year=1836)
    check(len(p36) == 2, f"1836 德川应选出 2 张照片，实得 {len(p36)}")
    for p in p36:
        ph = p["photo"]
        reqs = set(ph.get("tech_requires") or [])
        check(not (reqs & {"railways", "ironclad_tech", "electrical_generation"}),
              f"1836 无铁路/电力却选中了穿越图: {ph['id']} requires={reqs}")
        check("sinic" in ph["spheres"] or "global" in ph["spheres"],
              f"1836 德川跨文化穿帮: {ph['id']} spheres={ph['spheres']}")
        check(p["section_key"] not in ("letters", "ads"), f"不应插入 letters/ads: {p['section_key']}")

    # 2) 1865 法兰西 (west): 不得选中 sinic 专属照片
    raw_fra = {
        "year": 1865, "player": "法兰西", "tag": "FRA",
        "primary_cultures": ["法兰西"],
        "family_interview": {"culture_key": "french"},
        "tech_keys": ["railways", "atmospheric_engine", "stock_exchange"],
    }
    pfra = NP.select_issue_photos(sample_html, raw_fra, catalog, folder="法兰西", year=1865)
    check(len(pfra) == 2, f"1865 法兰西应选出 2 张照片，实得 {len(pfra)}")
    for p in pfra:
        ph = p["photo"]
        check("west" in ph["spheres"] or "global" in ph["spheres"],
              f"1865 法兰西跨文化穿帮: {ph['id']} spheres={ph['spheres']}")

    # 3) HTML 注入格式：无 title= 悬停来源提示，含双槽位样式
    injected = NP.inject_photos_into_html(sample_html, p36)
    check(injected.count('<figure class="news-photo') == 2, "注入后应恰有 2 个 figure")
    check("news-photo-wide" in injected and "news-photo-side" in injected, "应同时含 wide 与 side 双版式")
    check(" title=" not in injected, f"不应包含悬停来源 title 属性: {injected}")
    check("Wikimedia" not in injected and "Public Domain" not in injected, "正文 HTML 不应泄出英文来源词")


def test_tokugawa_47_issues(catalog):
    print("[3] 真实德川幕府 47 期报纸 (1836—1882) 批量选图与跨期轮换回归")
    base = os.path.join(ROOT, "output", "德川幕府")
    news_dir = os.path.join(base, "报纸")
    raw_dir = os.path.join(base, "data")
    if not os.path.isdir(news_dir) or not catalog:
        print("      跳过: output/德川幕府/报纸 不存在或照片库为空")
        return

    files = sorted(f for f in os.listdir(news_dir) if re.fullmatch(r"报纸_\d{4}\.md", f))
    tracker = {"last_year": {}, "use_count": {}}
    prev_ids = []
    back_to_back = 0
    unique_used = set()

    for fn in files:
        year = int(re.search(r"(\d{4})", fn).group(1))
        with open(os.path.join(news_dir, fn), encoding="utf-8") as f:
            md = f.read()
        raw_p = os.path.join(raw_dir, f"raw_{year}.json")
        raw = json.load(open(raw_p, encoding="utf-8")) if os.path.isfile(raw_p) else None
        html_body = HV.md_to_html(md)
        picks = NP.select_issue_photos(html_body, raw, catalog, folder="德川幕府", year=year, history_tracker=tracker)
        check(len(picks) == 2, f"德川 {year} 年未选出 2 张照片: {len(picks)}")
        cur_ids = [p["photo"]["id"] for p in picks]
        for p in picks:
            ph = p["photo"]
            check(not (set(ph.get("heritages") or []) & {"heritage_han", "heritage_manchu", "heritage_korean"}),
                  f"德川 {year} 年混入中朝专属照片: {ph['id']} ({ph['caption']})")
        check(len(set(cur_ids)) == len(cur_ids), f"德川 {year} 年同期两张照片重复: {cur_ids}")
        if prev_ids and (set(prev_ids) & set(cur_ids)):
            back_to_back += 1
        prev_ids = cur_ids
        unique_used.update(cur_ids)

    print(f"      共测试 {len(files)} 期，累计轮换使用 {len(unique_used)} 张不重复照片，相邻期撞车 {back_to_back} 次")
    check(back_to_back == 0, f"相邻期出现照片连撞: {back_to_back} 次")
    check(len(unique_used) >= 20, f"47 期轮换覆盖照片过少: {len(unique_used)}")


if __name__ == "__main__":
    cat = test_catalog_integrity()
    test_gates_and_html_format(cat)
    test_tokugawa_47_issues(cat)
    if FAILS:
        print(f"\n共 {FAILS} 项失败")
        sys.exit(1)
    print("\n全部通过 (照片库完整性 / 版权门禁 / 防穿越 / 无悬停来源 / 德川 47 期零连撞轮换)")
