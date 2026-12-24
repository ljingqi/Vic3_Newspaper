#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""turmoil_engine 跨时代与全规则回归测试 (tools/test_turmoil_engine.py)。"""

from __future__ import annotations

import json
import os
import re
import sys
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import turmoil_engine as TE

FORBIDDEN_NEG_RE = re.compile(
    r"不要|请勿|勿|禁止|避免|切勿|不得|别 |严禁|不可|不再|没有[^\n。；]*才|除非"
)
ENGLISH_KEY_LEAK_RE = re.compile(
    r"\b(?:law|building|movement|decree|institution|STATE|HUB_NAME|pop|pm)_[A-Za-z0-9_]+\b"
    r"|full_acceptance|open_prejudice|second_rate_citizen|cultural_erasure|violent_hostility"
)


def _load_json(rel_path: str) -> dict:
    full = os.path.join(_ROOT, rel_path)
    with open(full, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _walk_strings(obj, path="root"):
    if isinstance(obj, str):
        yield path, obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from _walk_strings(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            yield from _walk_strings(v, f"{path}[{i}]")


class TestTurmoilEngine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.snap_1840 = _load_json("output/大南/data/snapshot_1840.json")
        cls.snap_1887 = _load_json("output/大南/data/snapshot_1887.json")
        cls.snap_1906 = _load_json("output/大南/data/snapshot_1906.json")
        cls.raw_1840 = _load_json("output/大南/data/raw_1840.json")
        cls.raw_1887 = _load_json("output/大南/data/raw_1887.json")
        cls.raw_1906 = _load_json("output/大南/data/raw_1906.json")
        cls.profiles = TE.load_turmoil_profiles()

    def _assert_clean_chinese(self, text: str, label: str = ""):
        self.assertIsInstance(text, str)
        m_neg = FORBIDDEN_NEG_RE.search(text)
        if m_neg is not None:
            self.fail(f"[{label}] 出现负向禁令词 {m_neg.group(0)!r}，文本：{text}")
        m_key = ENGLISH_KEY_LEAK_RE.search(text)
        if m_key is not None:
            self.fail(f"[{label}] 出现英文内部键名泄露 {m_key.group(0)!r}，文本：{text}")

    # ------------------------------------------------------------------
    # 1. 规则表正向表述与结构检查
    # ------------------------------------------------------------------
    def test_profiles_json_positive_only(self):
        for path, val in _walk_strings(self.profiles):
            # 规则表内的英文科技/法键列表本身跳过英文键检查，只校验含汉字的自然语言文案
            if re.search(r"[\u4e00-\u9fff]", val):
                self._assert_clean_chinese(val, label=f"turmoil_profiles:{path}")

    # ------------------------------------------------------------------
    # 2. select_turmoil_movements：修复裸加 ratio + 1906 曼谷必选上座部佛教
    # ------------------------------------------------------------------
    def test_select_turmoil_movements_1906_bangkok(self):
        mov_info = {mv["id"]: mv for mv in self.snap_1906["political_movements"]}
        obs_868 = self.snap_1906["state_obstinance"]["868"]

        # 构造模拟曼谷 POP：多个小桶支持消极的社会主义运动(50333030)，
        # 少数大激进桶支持上座部佛教信徒权利运动(100664629)
        # 按旧算法（裸加 ratio）50333030 得分 5*0.6=3.0 > 100664629 得分 2*0.4=0.8，会选错！
        st_pops = {
            "p1": {"workforce": 500, "loyalists_and_radicals": 200, "political_movement_support": {"50333030": 0.6}},
            "p2": {"workforce": 400, "loyalists_and_radicals": 100, "political_movement_support": {"50333030": 0.6}},
            "p3": {"workforce": 300, "loyalists_and_radicals": 50, "political_movement_support": {"50333030": 0.6}},
            "p4": {"workforce": 600, "loyalists_and_radicals": 120, "political_movement_support": {"50333030": 0.6}},
            "p5": {"workforce": 500, "loyalists_and_radicals": 80, "political_movement_support": {"50333030": 0.6}},
            "p6": {
                "workforce": 180000,
                "loyalists_and_radicals": -120000,
                "political_movement_support": {"100664629": 0.45, "50333030": 0.15},
            },
            "p7": {
                "workforce": 140000,
                "loyalists_and_radicals": -95000,
                "political_movement_support": {"100664629": 0.40},
            },
        }
        res = TE.select_turmoil_movements(st_pops, mov_info, obs_868)
        self.assertIsNotNone(res["primary"])
        self.assertIsNotNone(res["secondary"])
        self.assertEqual(res["primary"]["name"], "上座部佛教信徒权利运动")
        self.assertTrue(res["primary"]["is_obstinance"])
        self.assertTrue(res["primary"]["is_active"])
        self.assertEqual(res["secondary"]["name"], "社会主义运动")
        self.assertFalse(res["secondary"]["is_active"])

        # 即便社会主义运动总劳动力人数更多，只要其仍处于消极建制态，活跃/抗拒运动依然为 primary
        st_pops_heavy_passive = {
            "a": {"workforce": 500000, "loyalists_and_radicals": 100000, "political_movement_support": {"50333030": 0.8}},
            "b": {"workforce": 120000, "loyalists_and_radicals": -80000, "political_movement_support": {"100664629": 0.5}},
        }
        res2 = TE.select_turmoil_movements(st_pops_heavy_passive, mov_info, obs_868)
        self.assertEqual(res2["primary"]["name"], "上座部佛教信徒权利运动")
        self.assertEqual(res2["secondary"]["name"], "社会主义运动")

    def test_select_turmoil_movements_suppressed_beats_passive(self):
        mov_info = {
            1: {"id": 1, "name": "建制保皇运动", "type": "movement_royalist_constitutional", "activism": "消极", "radicalism": 0.0, "managed_status": None},
            2: {"id": 2, "name": "地下激进运动", "type": "movement_radical", "activism": "消极", "radicalism": 0.12, "managed_status": "suppressed"},
        }
        st_pops = {
            "p1": {"workforce": 50000, "loyalists_and_radicals": 10000, "political_movement_support": {"1": 0.8}},
            "p2": {"workforce": 15000, "loyalists_and_radicals": -6000, "political_movement_support": {"2": 0.5}},
        }
        res = TE.select_turmoil_movements(st_pops, mov_info)
        self.assertEqual(res["primary"]["name"], "地下激进运动")
        self.assertEqual(res["secondary"]["name"], "建制保皇运动")

    # ------------------------------------------------------------------
    # 3. build_turmoil_demographic_profile 完整画像
    # ------------------------------------------------------------------
    def test_demographic_profile_full(self):
        st_pops = {
            "1": {
                "type": "laborers",
                "culture": "thai",
                "religion": "theravada",
                "workforce": 60000,
                "num_literate": 42000,
                "loyalists_and_radicals": -40000,
                "acceptance_data": {"acceptance_status": "open_prejudice"},
            },
            "2": {
                "type": "peasants",
                "culture": "thai",
                "religion": "theravada",
                "workforce": 80000,
                "num_literate": 48000,
                "loyalists_and_radicals": -50000,
                "acceptance_data": {"acceptance_status": "second_rate_citizen"},
            },
            "3": {
                "type": "shopkeepers",
                "culture": "vietnamese",
                "religion": "atheist",
                "workforce": 15000,
                "num_literate": 14000,
                "loyalists_and_radicals": -10000,
                "acceptance_data": {"acceptance_status": "full_acceptance"},
            },
            "4": {
                "type": "soldiers",
                "culture": "vietnamese",
                "religion": "atheist",
                "workforce": 5000,
                "num_literate": 4500,
                "loyalists_and_radicals": 2000,
                "acceptance_data": {"acceptance_status": "full_acceptance"},
            },
        }
        state_obj = {
            "id": 868,
            "name": "曼谷",
            "region": "STATE_BANGKOK",
            "incorporation": 0.1722,
            "facilities": ["factory", "port", "railway", "university"],
            "naming_data": {"localized_hub_names": ["HUB_NAME_STATE_BANGKOK_city"]},
        }
        buildings = [
            {"building": "building_barrack", "levels": 5, "workforce": 4800},
            {"building": "building_conscription_center", "levels": 3, "workforce": 0},
            {"building": "building_university", "levels": 2},
            {"building": "building_railway", "levels": 4},
        ]
        loc_map = {
            "HUB_NAME_STATE_BANGKOK_city": "曼谷城",
            "thai": "泰",
            "vietnamese": "京",
        }
        prof = TE.build_turmoil_demographic_profile(
            st_pops,
            state_obj,
            buildings=buildings,
            state_facts=self.snap_1906["state_facts"],
            loc_fn=lambda k: loc_map.get(k),
        )
        self.assertEqual(prof["city_name"], "曼谷城")
        self.assertTrue(prof["has_named_hub"])
        self.assertFalse(prof["incorporated"])
        self.assertEqual(prof["arena"], "colonial")
        self.assertTrue(prof["has_university"])
        self.assertTrue(prof["has_rail"])
        self.assertTrue(prof["has_tram"])
        self.assertTrue(prof["has_urban"])
        self.assertEqual(prof["barrack_levels"], 5)
        self.assertEqual(prof["conscription_levels"], 3)
        self.assertEqual(prof["garrison_troops"], 5000)
        self.assertEqual(prof["top_radical_professions"][0]["name"], "自给农")
        self.assertEqual(prof["top_radical_professions"][1]["name"], "劳工")
        self.assertEqual(prof["top_radical_cultures"][0]["name"], "泰")
        self.assertEqual(prof["top_radical_religions"][0]["name"], "上座部佛教")
        self.assertAlmostEqual(prof["discriminated_radical_pct"], 90.0, places=1)
        self.assertIn("泰", prof["discriminated_cultures"])
        self.assertIn("上座部佛教", prof["discriminated_religions"])
        self._assert_clean_chinese(prof["demographic_summary"], "demographic_summary")

    # ------------------------------------------------------------------
    # 4. 跨时代对比：大南 1840（前工业+暴力镇压+专职警察+未并入）
    # ------------------------------------------------------------------
    def test_1840_preindustrial_no_anachronism(self):
        snap = self.snap_1840
        st_250 = next(s for s in snap["states"] if s["id"] == 250)
        st_250 = dict(st_250, literacy=snap["state_social"]["250"]["literacy"])
        sp = TE.build_turmoil_demographic_profile(None, st_250, state_facts=snap["state_facts"])
        mv_res = TE.select_turmoil_movements(None, snap["political_movements"], state_id=250)
        primary_mv = mv_res["primary"]

        app = TE.build_turmoil_apparatus_facts(
            snap["active_laws"], snap["institution_levels"], sp, primary_mv=primary_mv, has_suppression=True
        )
        tac = TE.build_turmoil_tactics_facts(
            snap["tech_keys"],
            snap["active_laws"],
            sp,
            primary_mv=primary_mv,
            has_suppression=True,
            obstinance_pct=0.0,
            rad_pct=snap["state_social"]["250"]["radicals_pct"],
        )

        self.assertEqual(tac["era_tier"], "preindustrial")
        self.assertEqual(tac["activism_tier"], "violent")
        self.assertFalse(tac["has_guerrillas"])
        self.assertTrue(tac["has_barricades"])
        self.assertIn("镇西城", tac["barricade_text"])

        combined = app["text"] + "\n" + tac["text"]
        self._assert_clean_chinese(combined, "1840_combined")
        # 严格零穿越断言
        for anachronism in ("无线电", "装甲车", "卡车", "游击", "铁路", "电话", "电报", "油印", "毒气", "自动机枪"):
            self.assertNotIn(anachronism, combined, f"1840 前工业期误出现穿越词：{anachronism}")
        self.assertIn("驿马", tac["suppression_text"])
        self.assertIn("口耳相传", tac["counter_text"])

    # ------------------------------------------------------------------
    # 5. 跨时代对比：大南 1887（近代工业+铁路+军事化警察+秘密警察+异议非法）
    # ------------------------------------------------------------------
    def test_1887_industrial_secret_police_and_rail(self):
        snap = self.snap_1887
        # 选取已并入的工业+铁路州（柬埔寨 sid=250，激进 36.66%，识字 78.53%）及暴力镇压州（桑给巴尔 sid=681，激进 54.52%）
        st_681 = next(s for s in snap["states"] if s["id"] == 681)
        st_681 = dict(st_681, literacy=snap["state_social"]["681"]["literacy"])
        sp_681 = TE.build_turmoil_demographic_profile(None, st_681, state_facts=snap["state_facts"])
        mv_socialist = next(m for m in snap["political_movements"] if m["type"] == "movement_socialist")

        app_681 = TE.build_turmoil_apparatus_facts(
            snap["active_laws"], snap["institution_levels"], sp_681, primary_mv=mv_socialist, has_suppression=True
        )
        tac_681 = TE.build_turmoil_tactics_facts(
            snap["tech_keys"],
            snap["active_laws"],
            sp_681,
            primary_mv=mv_socialist,
            has_suppression=True,
            obstinance_pct=0.0,
            rad_pct=snap["state_social"]["681"]["radicals_pct"],
        )

        self.assertEqual(tac_681["era_tier"], "industrial")
        self.assertEqual(tac_681["activism_tier"], "violent")
        self.assertTrue(tac_681["has_barricades"])
        self.assertFalse(tac_681["has_guerrillas"])

        combined = app_681["text"] + "\n" + tac_681["text"]
        self._assert_clean_chinese(combined, "1887_combined")
        self.assertIn("电报", tac_681["suppression_text"])
        self.assertIn("铁路", tac_681["suppression_text"])
        self.assertIn("地下秘密印厂", tac_681["counter_text"])
        self.assertIn("秘密警察", app_681["text"])
        self.assertIn("异议非法", app_681["text"])
        # 针对群体涵盖非主体族裔 / 秘密结社 / 厂矿工人或左翼骨干
        self.assertTrue(
            any(k in app_681["text"] for k in ("秘密结社", "非主体族裔", "厂矿串联工人", "社会主义")),
            f"1887 未体现对应针对群体：{app_681['text']}",
        )
        for modern_leak in ("无线电", "装甲车", "卡车", "自动机枪", "毒气", "游击"):
            self.assertNotIn(modern_leak, combined, f"1887 近代工业期误出现现代穿越词：{modern_leak}")

    # ------------------------------------------------------------------
    # 6. 跨时代对比：大南 1906 曼谷（未并入+国家无神论+非常委员会+言论保护+现代科技+30.7%消极抗拒）
    # ------------------------------------------------------------------
    def test_1906_bangkok_modern_atheism_cheka_protected_speech(self):
        snap = self.snap_1906
        st_868 = next(s for s in snap["states"] if s["id"] == 868)
        st_868 = dict(st_868, literacy=snap["state_social"]["868"]["literacy"])
        obs_868 = snap["state_obstinance"]["868"]
        sp = TE.build_turmoil_demographic_profile(None, st_868, state_facts=snap["state_facts"])

        mv_res = TE.select_turmoil_movements(None, snap["political_movements"], obs_868, state_id=868)
        primary_mv = mv_res["primary"]
        self.assertEqual(primary_mv["name"], "上座部佛教信徒权利运动")

        app = TE.build_turmoil_apparatus_facts(
            snap["active_laws"], snap["institution_levels"], sp, primary_mv=primary_mv, has_suppression=False
        )
        tac = TE.build_turmoil_tactics_facts(
            snap["tech_keys"],
            snap["active_laws"],
            sp,
            primary_mv=primary_mv,
            has_suppression=False,
            obstinance_pct=obs_868["pct"],
            rad_pct=snap["state_social"]["868"]["radicals_pct"],
        )

        self.assertEqual(tac["era_tier"], "modern")
        self.assertEqual(tac["activism_tier"], "protest")
        self.assertTrue(tac["has_barricades"])
        self.assertTrue(tac["has_guerrillas"])
        self.assertIn("曼谷", tac["barricade_text"])
        self.assertIn("曼谷", tac["guerrilla_text"])
        self.assertIn("游击队", tac["guerrilla_text"])

        combined = app["text"] + "\n" + tac["text"]
        self._assert_clean_chinese(combined, "1906_bangkok")
        self.assertIn("非常委员会", app["text"])
        self.assertIn("上座部佛教", app["text"])
        self.assertIn("旧富裕阶层", app["text"])
        self.assertIn("言论保护", app["text"])
        self.assertIn("国家无神论", app["text"])
        self.assertTrue(
            any(k in tac["suppression_text"] for k in ("电话", "无线电", "广播")),
            f"1906 现代期缺少现代通讯/宣传特征：{tac['suppression_text']}",
        )
        self.assertIn("消极抗拒", tac["text"])

    # ------------------------------------------------------------------
    # 7. 严格基建交集与潜伏态（simmering）合成测试
    # ------------------------------------------------------------------
    def test_no_rail_low_literacy_and_simmering_state(self):
        sp_rural = TE.build_turmoil_demographic_profile(
            None,
            {"id": 999, "name": "高原边省", "incorporation": 1.0, "facilities": [], "literacy": 14.0},
            state_facts={"rail_key": None, "urban_lv": 0, "tram": False},
        )
        mv_mild = {"id": 99, "name": "乡民减税运动", "type": "movement_land_reform", "activism": "不满", "radicalism": 0.28}
        tac = TE.build_turmoil_tactics_facts(
            ["railways", "electric_telegraph", "mass_communication", "political_agitation"],
            ["law_dedicated_police", "law_guaranteed_liberties", "law_protected_speech"],
            sp_rural,
            primary_mv=mv_mild,
            has_suppression=False,
            obstinance_pct=12.0,
            rad_pct=30.0,
        )
        self.assertEqual(tac["activism_tier"], "simmering")
        self.assertFalse(tac["has_barricades"])
        self.assertFalse(tac["has_guerrillas"])
        self.assertNotIn("铁路", tac["suppression_text"], "无铁路州不应出现铁路运兵")
        self.assertNotIn("油印", tac["counter_text"], "低识字州不应出现油印小报")
        self.assertIn("口耳相传", tac["counter_text"])
        self.assertIn("消极抗拒", tac["text"])
        self.assertIn("怠工", tac["text"])
        self._assert_clean_chinese(tac["text"], "simmering_rural")

        app = TE.build_turmoil_apparatus_facts(
            ["law_dedicated_police", "law_guaranteed_liberties", "law_protected_speech"],
            {"institution_police": 3, "institution_home_affairs": 4},
            sp_rural,
            primary_mv=mv_mild,
            has_suppression=False,
        )
        self.assertIn("保障自由", app["text"])
        self.assertIn("言论保护", app["text"])
        self._assert_clean_chinese(app["text"], "liberties_apparatus")

    # ------------------------------------------------------------------
    # 8. 报纸轻量简讯（平静态返回空、高动乱/镇压/抗拒返回 1~2 行）
    # ------------------------------------------------------------------
    def test_newspaper_brief_calm_and_active_years(self):
        calm_snap = {
            "states": [{"id": 1, "name": "京畿", "incorporation": 1.0, "facilities": ["factory"]}],
            "state_social": {"1": {"radicals_pct": 12.0, "literacy": 55.0}},
            "state_decrees": [],
            "state_obstinance": {},
            "active_laws": ["law_dedicated_police", "law_no_home_affairs"],
            "tech_keys": ["railways", "electric_telegraph"],
        }
        res_calm = TE.render_newspaper_turmoil_brief(calm_snap)
        self.assertFalse(res_calm["has_hotspot"])
        self.assertFalse(res_calm["has_suppression"])
        self.assertEqual(res_calm["politics_lines"], [])
        self.assertEqual(res_calm["society_lines"], [])

        for label, payload in (
            ("snap_1840", self.snap_1840),
            ("snap_1887", self.snap_1887),
            ("snap_1906", self.snap_1906),
            ("raw_1840", self.raw_1840),
            ("raw_1887", self.raw_1887),
            ("raw_1906", self.raw_1906),
        ):
            brief = TE.render_newspaper_turmoil_brief(payload)
            self.assertTrue(brief["has_hotspot"], f"{label} 应触发报纸动乱简讯")
            self.assertTrue(1 <= len(brief["politics_lines"]) <= 2, f"{label} politics_lines 应为 1~2 行")
            self.assertTrue(1 <= len(brief["society_lines"]) <= 2, f"{label} society_lines 应为 1~2 行")
            for ln in brief["politics_lines"] + brief["society_lines"]:
                self.assertTrue(ln.startswith("- "))
                self._assert_clean_chinese(ln, f"newspaper:{label}")

        # 1840 报纸简讯不得穿越
        b40 = TE.render_newspaper_turmoil_brief(self.snap_1840)
        b40_txt = "\n".join(b40["politics_lines"] + b40["society_lines"])
        self.assertTrue(b40["has_suppression"])
        self.assertIn("镇西城", b40_txt)
        for bad in ("无线电", "装甲车", "游击", "铁路"):
            self.assertNotIn(bad, b40_txt)

        # 1906 报纸简讯应呈现曼谷/那空叻差是玛的后期游击/抗拒/街垒态势
        b06 = TE.render_newspaper_turmoil_brief(self.snap_1906)
        b06_txt = "\n".join(b06["politics_lines"] + b06["society_lines"])
        self.assertIn("上座部佛教", b06_txt)
        self.assertIn("游击队", b06_txt)

    # ------------------------------------------------------------------
    # 9. TURMOIL_VOICE_BUILDER 接口与全正向检验
    # ------------------------------------------------------------------
    def test_turmoil_voice_builder(self):
        for tier in ("violent", "protest", "simmering"):
            for sec in ("lead", "movement", "institutions", "clash"):
                v = TE.TURMOIL_VOICE_BUILDER(
                    sec,
                    activism_tier=tier,
                    has_suppression=(tier == "violent"),
                    incorporated=False,
                    era_tier="modern",
                    arena="colonial",
                    has_barricades=(tier != "simmering"),
                    has_guerrillas=(tier != "simmering"),
                    city_name="曼谷",
                    state_name="曼谷",
                    speech_law="law_protected_speech",
                )
                self.assertEqual(v["voice_key"], f"turmoil_{tier}")
                self._assert_clean_chinese(v["voice_guide"], f"voice:{tier}:{sec}")
                for cl in v["section_clauses"]:
                    self._assert_clean_chinese(cl, f"clause:{tier}:{sec}")

    # ------------------------------------------------------------------
    # 10. 端到端集成：magazine.build_lead_messages / build_section_messages
    # ------------------------------------------------------------------
    def _build_turmoil_mag_data(self, raw_data: dict, snap: dict, sid: int, has_supp: bool) -> dict:
        st = dict(next(s for s in snap["states"] if s["id"] == sid))
        soc = (snap.get("state_social") or {}).get(str(sid)) or {}
        obs = (snap.get("state_obstinance") or {}).get(str(sid)) or {}
        if "literacy" in soc:
            st["literacy"] = soc["literacy"]
        sp = TE.build_turmoil_demographic_profile(None, st, state_facts=snap.get("state_facts"))
        mv_res = TE.select_turmoil_movements(None, snap.get("political_movements"), obs, state_id=sid)
        pmv = mv_res["primary"]
        app = TE.build_turmoil_apparatus_facts(
            snap.get("active_laws"), snap.get("institution_levels"), sp, primary_mv=pmv, has_suppression=has_supp
        )
        tac = TE.build_turmoil_tactics_facts(
            snap.get("tech_keys"),
            snap.get("active_laws"),
            sp,
            primary_mv=pmv,
            has_suppression=has_supp,
            obstinance_pct=float(obs.get("pct") or 0.0),
            rad_pct=float(soc.get("radicals_pct") or 0.0),
        )
        d = dict(raw_data)
        d["magazine"] = {
            "player_at_war": False,
            "turmoil": {
                "sections": {
                    "lead": f"记者本次探访{sp['state_name']}（激进派占比约{soc.get('radicals_pct', 0):.1f}%）。\n{sp['demographic_summary']}",
                    "movement": f"该州主导动乱的政治运动：{pmv['name'] if pmv else '无'}。\n【当世民间动员与抗争形态】{tac['counter_text']}"
                                + (f"\n【外围游击动向】{tac['guerrilla_text']}" if tac["has_guerrillas"] else ""),
                    "institutions": f"【治理体系与重点盯防群体】\n{app['text']}\n【当世警政侦控与弹压手段】{tac['suppression_text']}",
                    "clash": "政府立场素材：执政集团直面街头抗争与议会压力。"
                             + (f"\n【城市街垒实景】{tac['barricade_text']}" if tac["has_barricades"] else "")
                             + (f"\n【边地游击态势】{tac['guerrilla_text']}" if tac["has_guerrillas"] else ""),
                },
                "state_id": sid,
                "state_name": sp["state_name"],
                "city_name": sp["city_name"],
                "turmoil_pct": round(float(soc.get("radicals_pct") or 0.0), 1),
                "has_suppression": has_supp,
                "unincorporated": not sp["incorporated"],
                "has_obstinance": float(obs.get("pct") or 0.0) >= 10.0,
                "obstinance_pct": round(float(obs.get("pct") or 0.0), 1),
                "activism_tier": tac["activism_tier"],
                "era_tier": tac["era_tier"],
                "arena": sp["arena"],
                "has_target_profile": bool(app["target_groups"]),
                "has_tech_tactics": True,
                "has_barricades": tac["has_barricades"],
                "has_guerrillas": tac["has_guerrillas"],
                "speech_law": app["speech_law"],
            },
        }
        return d

    def test_e2e_magazine_turmoil_prompts_across_eras(self):
        import magazine
        import prompt_engine as PE

        art = dict(magazine.POOL["turmoil"])
        art["key"] = "turmoil"
        art["title"] = art["default_title"]
        art["lead"] = "lead"

        cases = [
            ("1840", self.raw_1840, self.snap_1840, 250, True, False, True),
            ("1887", self.raw_1887, self.snap_1887, 681, True, False, True),
            ("1906", self.raw_1906, self.snap_1906, 868, False, True, True),
        ]
        for yr, raw_d, snap_d, sid, has_supp, expect_guerrilla, expect_barricade in cases:
            mag_d = self._build_turmoil_mag_data(raw_d, snap_d, sid, has_supp)
            lead_msgs = magazine.build_lead_messages(art, mag_d, "本期杂志导言示例。")
            lead_blob = lead_msgs[0]["content"] + "\n" + lead_msgs[1]["content"]
            self._assert_clean_chinese(lead_msgs[1]["content"], f"mag_{yr}_lead_user")
            for bad in ("公立学堂与医局", "菜市米铺", "疫区巷陌", "粮价账单"):
                self.assertNotIn(bad, lead_blob)

            for sec in art["sections"][1:]:
                msgs = magazine.build_section_messages(
                    art, sec, mag_d, "本期杂志导言示例。", "开篇正文示例。"
                )
                user_txt = msgs[1]["content"]
                self._assert_clean_chinese(user_txt, f"mag_{yr}_{sec['key']}_user")
                for bad in ("公立学堂与医局", "菜市米铺", "疫区巷陌", "粮价账单"):
                    self.assertNotIn(bad, msgs[0]["content"] + "\n" + user_txt)

                if sec["key"] == "clash":
                    if expect_barricade:
                        self.assertIn("街垒", user_txt)
                    if expect_guerrilla:
                        self.assertIn("游击", user_txt)
                    else:
                        self.assertNotIn("游击", user_txt, f"{yr} 不应出现游击穿越")
                if yr == "1840":
                    for bad_tech in ("无线电", "装甲车", "卡车", "游击", "油印"):
                        self.assertNotIn(bad_tech, user_txt, f"1840 {sec['key']} 误出现 {bad_tech}")

            # 校验 simmering 潜伏态不诱导街垒/游击
            sig_sim = PE.extract_magazine_signals(
                "turmoil",
                "clash",
                {"magazine": {"turmoil": {
                    "activism_tier": "simmering",
                    "has_suppression": False,
                    "has_barricades": False,
                    "has_guerrillas": False,
                    "has_obstinance": True,
                }}},
                "【高压暗流与消极抗拒】坊间怠工、抗税拖缴、匿名揭帖与暗中串联。",
            )
            br_sim = PE.compose_magazine_brief("turmoil", "clash", sig_sim, base_focus=art["sections"][3]["req"])
            self.assertNotIn("街垒", br_sim["dynamic_brief"])
            self.assertNotIn("游击", br_sim["dynamic_brief"])
            self.assertIn("暗流", br_sim["dynamic_brief"])
            self._assert_clean_chinese(br_sim["voice_guide"], "simmering_voice")
            self._assert_clean_chinese(br_sim["dynamic_brief"], "simmering_brief")

    # ------------------------------------------------------------------
    # 11. 端到端集成：journal.render_politics / render_society 轻协同
    # ------------------------------------------------------------------
    def test_e2e_newspaper_politics_and_society_synergy(self):
        import journal as J
        import prompt_engine as PE

        # 平静年：无动乱热点，零简讯、零动乱写作引导
        calm_data = {
            "year": 1850,
            "govt": "monarchy",
            "active_laws": ["law_monarchy", "law_dedicated_police", "law_no_home_affairs"],
            "states": [{"id": 1, "name": "京畿", "incorporation": 1.0, "facilities": ["factory"]}],
            "state_social": {"1": {"radicals_pct": 8.0, "literacy": 40.0}},
            "state_decrees": [],
            "state_obstinance": {},
            "political_movements": [],
            "tech_keys": ["railways", "electric_telegraph"],
        }
        pol_calm = J.render_politics(calm_data)
        soc_calm = J.render_society(calm_data)
        self.assertNotIn("地方动乱与弹压态势", pol_calm)
        self.assertNotIn("地方社会动荡实景", soc_calm)
        sig_pol_calm = PE.extract_newspaper_signals("politics", calm_data, {}, pol_calm)
        sig_soc_calm = PE.extract_newspaper_signals("society", calm_data, {}, soc_calm)
        self.assertFalse(sig_pol_calm["has_turmoil_hotspot"])
        self.assertFalse(sig_soc_calm["has_turmoil_hotspot"])

        # 1840（暴力镇压，无游击）与 1906（曼谷消极抗拒 + 街垒 + 后期游击）
        for yr, raw_d, snap_d in (
            ("1840", self.raw_1840, self.snap_1840),
            ("1906", self.raw_1906, self.snap_1906),
        ):
            merged = dict(raw_d)
            merged["state_social"] = snap_d.get("state_social") or {}
            merged["state_facts"] = snap_d.get("state_facts") or {}
            pol_txt = J.render_politics(merged)
            soc_txt = J.render_society(merged)
            self.assertIn("地方动乱与弹压态势：", pol_txt)
            self.assertIn("地方社会动荡实景", soc_txt)

            sig_pol = PE.extract_newspaper_signals("politics", merged, {}, pol_txt)
            sig_soc = PE.extract_newspaper_signals("society", merged, {}, soc_txt)
            self.assertTrue(sig_pol["has_turmoil_hotspot"])
            self.assertTrue(sig_soc["has_turmoil_hotspot"])

            br_pol = PE.compose_newspaper_brief("politics", sig_pol)
            br_soc = PE.compose_newspaper_brief("society", sig_soc)
            self._assert_clean_chinese(br_pol["brief"], f"news_{yr}_pol_brief")
            self._assert_clean_chinese(br_soc["brief"], f"news_{yr}_soc_brief")

            if yr == "1840":
                self.assertTrue(sig_pol["has_violent_suppression_state"])
                self.assertIn("暴力镇压", br_pol["brief"])
                self.assertIn("街垒", br_soc["brief"])
                self.assertNotIn("游击", br_soc["brief"])
                self.assertNotIn("游击", soc_txt)
            else:
                self.assertIn("上座部佛教", pol_txt)
                self.assertIn("游击队", soc_txt)
                self.assertIn("游击", br_soc["brief"])


def _print_comparison_demo():
    """打印大南 1840 / 1887 / 1906 真实快照的跨时代输出对照。"""
    cases = [
        ("1840 镇西城（前工业+暴力镇压+专职警察）", "output/大南/data/snapshot_1840.json", 250, True),
        ("1887 桑给巴尔（近代工业+铁路+军事化警察+秘密警察+异议非法）", "output/大南/data/snapshot_1887.json", 681, True),
        ("1906 曼谷（现代科技+未并入+国家无神论+非常委员会+言论保护+消极抗拒）", "output/大南/data/snapshot_1906.json", 868, False),
    ]
    for title, path, sid, has_supp in cases:
        snap = _load_json(path)
        st = dict(next(s for s in snap["states"] if s["id"] == sid))
        soc = (snap.get("state_social") or {}).get(str(sid)) or {}
        obs = (snap.get("state_obstinance") or {}).get(str(sid)) or {}
        if "literacy" in soc:
            st["literacy"] = soc["literacy"]
        sp = TE.build_turmoil_demographic_profile(None, st, state_facts=snap.get("state_facts"))
        mv_res = TE.select_turmoil_movements(None, snap.get("political_movements"), obs, state_id=sid)
        pmv = mv_res["primary"]
        app = TE.build_turmoil_apparatus_facts(
            snap.get("active_laws"), snap.get("institution_levels"), sp, primary_mv=pmv, has_suppression=has_supp
        )
        tac = TE.build_turmoil_tactics_facts(
            snap.get("tech_keys"),
            snap.get("active_laws"),
            sp,
            primary_mv=pmv,
            has_suppression=has_supp,
            obstinance_pct=float(obs.get("pct") or 0.0),
            rad_pct=float(soc.get("radicals_pct") or 0.0),
        )
        nb = TE.render_newspaper_turmoil_brief(snap)
        print("=" * 72)
        print(title)
        print(f"  主导运动: {pmv['name'] if pmv else '无'} | 时代={tac['era_tier']} | 活跃档={tac['activism_tier']} | 街垒={tac['has_barricades']} | 游击={tac['has_guerrillas']}")
        print("[治理与执法]\n" + app["text"])
        print("[当世战术与现场]\n" + tac["text"])
        print("[报纸政情简讯]\n" + "\n".join(nb["politics_lines"]))
        print("[报纸社会简讯]\n" + "\n".join(nb["society_lines"]))


if __name__ == "__main__":
    if "--demo" in sys.argv:
        _print_comparison_demo()
    else:
        unittest.main(verbosity=2)
