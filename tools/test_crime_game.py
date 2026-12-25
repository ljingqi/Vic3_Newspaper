# -*- coding: utf-8 -*-
"""罪案与法网 v2 契约离线回归（tools/test_crime_game.py）

覆盖：v2 卷宗编译契约、八房侦察与行动点/幂等/CAS 409、离线/程序/线上三档对话模式、
法官强权与法律门禁、12 轮堂期延长上限、四场景量刑评分与封顶、三节成稿（前两节 0 LLM、
整次恰 1 次 LLM）、幂等落印与单案重置隔离、普通杂志罪案互斥。

全程 mock journal.call_deepseek / journal.log / journal._log_prompt 与 htmlview.rebuild_session，
会话与杂志文件只写临时目录，不载 melt、不调外部模型，真实日志零字节增长。
"""
import copy
import json
import os
import shutil
import sys
import tempfile
from unittest import mock

sys.dont_write_bytecode = True
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
os.chdir(ROOT)

JLOG = os.path.join(ROOT, "logs", "journal.log")
PLOG = os.path.join(ROOT, "logs", "prompts.log")


def _fsize(p):
    return os.path.getsize(p) if os.path.exists(p) else 0


SIZES0 = (_fsize(JLOG), _fsize(PLOG))

import journal  # noqa: E402
import crime_rooms as CR  # noqa: E402
import crime_trial as CT  # noqa: E402
import crime_llm as CL  # noqa: E402
import crime_game as CG  # noqa: E402
import crime_service as CS  # noqa: E402
import magazine  # noqa: E402
import htmlview  # noqa: E402

CHECKS = []


def check(cond, msg):
    CHECKS.append((bool(cond), msg))
    if not cond:
        raise AssertionError("FAIL: " + msg)
    print("PASS " + msg)


class FakeLLM:
    def __init__(self):
        self.calls = []

    def __call__(self, messages, cfg, *a, **kw):
        self.calls.append(messages)
        sys_txt = messages[0]["content"] if messages and messages[0].get("role") == "system" else ""
        user_txt = messages[-1]["content"] if messages else "{}"
        if sys_txt == CL.RECON_DIALOGUE_SYSTEM:
            n = int((json.loads(user_txt) or {}).get("line_count") or 1)
            return json.dumps({
                "replies": [{"speaker_name": "答话人", "text": f"测试回话第{len(self.calls)}次第{i+1}句，句句有据。"} for i in range(n)],
                "mood": "沉稳",
            }, ensure_ascii=False)
        if sys_txt == CL.TRIAL_ROUND_SYSTEM:
            u = json.loads(user_txt) or {}
            n = int(u.get("utterance_count") or len(u.get("cast_list") or []) or 1)
            return json.dumps({
                "utterances": [{"text": f"堂上回话第{len(self.calls)}轮第{i+1}句，请大人明察。"} for i in range(n)]
            }, ensure_ascii=False)
        if sys_txt == CL.CASE_IMPACT_SYSTEM:
            paras = [
                "衙门外贴出告示那天，苦主家门口围满了看榜的街坊，有人低声念着判词，也有人替被告家里叹气。巷口茶摊一连几日都在说这桩案子，米价柴价仿佛也跟着议论起落，寻常百姓过日子的心思全被牵了进去。苦主家里老小领到抚恤与发还的财物，总算把拖欠的房租还上，只是逢人问起那几天的情形，仍要抹一阵眼泪。",
                "县衙里的刑名幕友把卷宗重新装订入柜，差役班头当差比往日更守规矩，唯恐下个轮到自家挨板子。士绅们在会馆里评点主审官的断案路数，有赞明断的，也有摇头嫌用刑太急的，风向一时难以定论。几位乡约把新出的告示抄回去贴在村口，叮嘱佃户与脚夫平日里少惹口舌是非，免得吃了官司连累亲邻。",
                "商帮与地方团体各自盘算此事对往后生意与规矩的影响，巡警与衙门之间的权责边界又被重新提起。这一纸判词落到州县的土壤里，像一块石头压进池塘，涟漪一圈圈推到远处，许久才慢慢平复下来。往后同行签契约、雇脚夫都多了几分谨慎，更愿意把字据与保人写得周全些，免得一旦发生纠葛，公堂之上各执一词。",
            ]
            return json.dumps({"impact_text": "\n\n".join(paras)}, ensure_ascii=False)
        if sys_txt == CL.ASSISTANT_SYSTEM:
            return json.dumps({"reply": "大人可先前往街巷茶肆核实口供里的具名证人，再到证物库房印证合卷。"}, ensure_ascii=False)
        raise AssertionError("未预期的 LLM system prompt: " + sys_txt[:50])


def _prepare_v2_cases(snap, raw_bundle):
    cases = []
    for raw in raw_bundle.get("cases") or []:
        c = copy.deepcopy(raw)
        c["version"] = 2
        c["law_context"] = CG.build_law_context(snap, case_dict=c)
        cases.append(c)
    return cases


def _mbody(sess, extra):
    body = {
        "folder": "大清",
        "year": 1852,
        "case_id": sess["case_id"],
        "session_id": sess["session_id"],
        "seq": sess["seq"],
        "turn_request_id": "req-" + str(extra.get("_rid", "")),
    }
    extra = {k: v for k, v in extra.items() if not k.startswith("_")}
    body.update(extra)
    if not body["turn_request_id"] or body["turn_request_id"] == "req-":
        body.pop("turn_request_id")
    return body


def run_all():
    snap_path = os.path.join(ROOT, "output", "大清", "data", "snapshot_1852.json")
    bundle_path = os.path.join(ROOT, "output", "大清", "data", "crime_case_1852.json")
    if not (os.path.isfile(snap_path) and os.path.isfile(bundle_path)):
        print("SKIP: 缺少本机快照/卷宗样本 output/大清/data/*_1852.json")
        return True

    snap = json.load(open(snap_path, encoding="utf-8"))
    raw_b = json.load(open(bundle_path, encoding="utf-8"))
    cases = _prepare_v2_cases(snap, raw_b)
    check(len(cases) >= 1, "样本卷宗至少含 1 桩可升级案件")
    case0 = cases[0]
    lc0 = case0["law_context"]
    cfg_base = dict(journal.DEFAULT_CONFIG)
    cfg_base.update({
        "prompt_log_enabled": False,
        "deepseek_api_key": "",
        "crime_dialogue_llm_mode": "rich",
        "crime_iron_proof_threshold": 60,
    })

    # ---------- 1. 编译与公开投影契约 ----------
    comp = CG.compile_bundle({"version": 2, "year": 1852, "cases": cases}, cfg=cfg_base)
    check(comp.get("version") == 2 and comp.get("cases"), "compile_bundle 输出 version=2 编译卷宗包")
    pc = comp["cases"][0]
    check(pc.get("version") == 2 and 6 <= pc["ap_preview"]["max_ap"] <= 18, "compile_case 行动点预览在 6..18 区间")
    blob = json.dumps(comp, ensure_ascii=False)
    for bad in ("truth_b64", '"is_culprit"', '"variants"', "points_to", "motive_hint", "犯罪嫌疑人"):
        check(bad not in blob, "编译卷宗包不泄露真值/内部词：" + bad)
    check(sum(pc["grading_rubric"]["weights"].values()) == 100, "评分权重合计 100")
    check(pc["ui"]["riders"] == CG.riders_for_case(case0), "riders 白名单与公开事实一致")
    try:
        CG._validate_riders(case0, {"riders": ["不存在的裁量项"]})
        check(False, "非法裁量项应被拒绝")
    except ValueError:
        check(True, "非法裁量项被 ValueError 拒绝")
    check(not hasattr(magazine, "generate_appendix_article") and not hasattr(magazine, "rewrite_crime_coverage")
          and "CRIME_PLAYER_RULE" not in dir(magazine), "magazine 旧玩家特稿与补写链路已移除")

    # ---------- 2. 引擎层庭审/法官强权/量刑评分 ----------
    culprit = CT.find_culprit(case0)
    innocent = next(s for s in case0["people"]["suspects"] if not s.get("is_culprit"))
    st = CR.init_recon_state(case0, lc0, cfg_base)
    init_rooms = CR.public_recon_state(st, case0, lc0, cfg_base)["rooms"]
    check(len(init_rooms) >= 5, f"侦察按案型动态装配场所（本案 {len(init_rooms)} 处）")
    st, _ = CT.init_court_state(st, case0, lc0, culprit["id"], cfg_base)
    check(not CT.verdict_status(st, cfg_base)["can_verdict"], "开庭初始未满落槌轮次不可宣判")
    st_lib = copy.deepcopy(lc0)
    st_lib["active_laws"] = ["law_guaranteed_liberties"]
    check(all(not CT.trial_action_availability(sp, st, case0, st_lib, cfg_base)["enabled"]
              for sp in CT.TRIAL_SPECS if sp.get("judge_power")), "保障自由法下法官强权全锁")

    pw = CT.judge_power_availability(case0, lc0)
    st_pow = CR.init_recon_state(case0, lc0, cfg_base)
    st_pow, _ = CT.init_court_state(st_pow, case0, lc0, culprit["id"], cfg_base)
    if pw.get("gag", (False,))[0]:
        st_pow, r_gag = CT.step_trial(st_pow, {"action_id": "t_judge_gag_defense"}, case0, lc0, cfg_base)
        check(r_gag["ok"] and st_pow["court"]["authoritarian_used"] and CT.early_verdict_turn(st_pow["court"], cfg_base) == 4,
              "行使法官禁言强权后最早落槌提前到第 4 轮")
        st_pow, r_gag2 = CT.step_trial(st_pow, {"action_id": "t_judge_gag_defense"}, case0, lc0, cfg_base)
        check(r_gag2["ok"], "禁言在次数上限内第二次可用")
        st_pow, r_gag3 = CT.step_trial(st_pow, {"action_id": "t_judge_gag_defense"}, case0, lc0, cfg_base)
        check(not r_gag3["ok"], "禁言超过 2 次上限后被拒绝")

    st_ext = CR.init_recon_state(case0, lc0, cfg_base)
    st_ext, _ = CT.init_court_state(st_ext, case0, lc0, culprit["id"], cfg_base)
    check(CT.max_court_turns(st_ext["court"], cfg_base) == 12, "庭审基准 12 轮")
    st_ext, r_ext = CT.step_trial(st_ext, {"action_id": "t_extend_court"}, case0, lc0, cfg_base)
    check(r_ext["ok"] and CT.max_court_turns(st_ext["court"], cfg_base) == 14, "延长堂期一次后上限 14 轮")
    st_ext, r_ext2 = CT.step_trial(st_ext, {"action_id": "t_extend_court"}, case0, lc0, cfg_base)
    check(not r_ext2["ok"], "延长堂期仅限一次")

    def _to_early(st_in, accused_id, extra_present=False):
        s = CR.init_recon_state(case0, lc0, cfg_base)
        if extra_present:
            for i, ax in enumerate(["time", "means", "motive"]):
                CR._new_evidence(s, ax, f"实证{i}", f"第{i}件关键物证", 3, subject_id=accused_id, tag="tool_binding", lawful=True, reliability=92)
        s, _ = CT.init_court_state(s, case0, lc0, accused_id, cfg_base)
        g = 0
        while s["court"]["turns_done"] < CT.early_verdict_turn(s["court"], cfg_base) and g < 20:
            g += 1
            if extra_present and s["evidence_list"]:
                req = {"action_id": "t_present_evidence", "evidence_id": s["evidence_list"][(g - 1) % len(s["evidence_list"])]["eid"]}
            else:
                req = {"action_id": "t_question_defendant", "topic": "案发当夜行踪"}
            sn, r = CT.step_trial(s, req, case0, lc0, cfg_base)
            assert r["ok"], r
            s = sn
            CT.append_court_turn(s, r, r["local_replies"], fallback=True, ts="2026-12-24 12:00:00")
        return s

    s_acq = _to_early(st, culprit["id"])
    _, out_acq = CT.adjudicate_session(s_acq, case0, lc0, {"accused_id": culprit["id"], "guilty": False, "tier": "standard", "reasons": ["疑罪从轻"]}, cfg_base)
    check(out_acq["ok"] and out_acq["solve_tier"] == "acquitted" and out_acq["evaluation"]["breakdown"]["sentence"] == 0, "放走真凶判无罪且量刑分为 0")

    s_w = _to_early(st, innocent["id"])
    _, out_w = CT.adjudicate_session(s_w, case0, lc0, {"accused_id": innocent["id"], "guilty": True, "tier": "harsh", "reasons": ["依律常例"]}, cfg_base)
    check(out_w["solve_tier"] == "wrongful" and out_w["evaluation"]["score"] <= 45 and "wrongful_conviction" in out_w["evaluation"]["flags"], "错判无辜触发冤案标记与 45 分封顶")
    check(len(out_w["evaluation"]["items"]) == 7 and out_w["evaluation"]["raw_score"] == sum(it["score"] for it in out_w["evaluation"]["items"]), "评分卡 7 项小分与原始总分一致")
    check(out_w["evaluation"]["grade"] in "甲乙丙丁" and isinstance(out_w["evaluation"]["grade_lines"], dict), "评分等级与分数线字典结构符合契约")

    s_solid = _to_early(st, culprit["id"], extra_present=True)
    rs = CG._reference_sentence_for(case0, culprit)
    _, out_solid = CT.adjudicate_session(s_solid, case0, lc0, {"accused_id": culprit["id"], "guilty": True, "tier": rs["tier"], "reasons": ["证据确凿", "依律常例"], "riders": []}, cfg_base)
    check(out_solid["solve_tier"] == "convicted" and out_solid["culprit_name"] and out_solid["evaluation"]["score"] > out_w["evaluation"]["score"], "铁案定罪得分高于错判且揭晓真凶")

    # ---------- 3. 服务层会话/幂等/CAS/模式/成稿/重置（全部在临时目录） ----------
    tmp = tempfile.mkdtemp(prefix="cg_v2_test_")
    jdir = os.path.join(tmp, "output")
    folder = "大清"
    base = os.path.join(jdir, folder)
    os.makedirs(os.path.join(base, "data"), exist_ok=True)
    os.makedirs(os.path.join(base, "杂志"), exist_ok=True)
    cases_sub = cases[:2]
    with open(os.path.join(base, "data", "crime_case_1852.json"), "w", encoding="utf-8") as f:
        json.dump({"version": 2, "year": 1852, "player": snap.get("player"), "country_id": snap.get("country_id"), "cases": cases_sub}, f, ensure_ascii=False)
    mag_path = os.path.join(base, "杂志", "杂志_1852.md")
    with open(mag_path, "w", encoding="utf-8") as f:
        f.write("# 《测试杂志》\n\n## 原有特稿\n\n原有正文保留。\n")

    llm = FakeLLM()
    cfg = dict(cfg_base, journal_dir=jdir)
    try:
        with mock.patch("journal.call_deepseek", side_effect=llm), \
             mock.patch("journal.log"), mock.patch("journal._log_prompt"), \
             mock.patch("htmlview.rebuild_session", return_value=True):
            code, st_res = CS.get_state(jdir, folder, 1852, case_id=cases_sub[0]["case_id"], cfg=cfg)
            check(code == 200 and st_res.get("protocol") == 2 and st_res.get("bundle") and st_res["bundle"]["version"] == 2, "get_state 返回 v2 协议与编译 bundle")

            cid1 = cases_sub[0]["case_id"]
            code, s1 = CS.session_start(jdir, folder, 1852, {"folder": folder, "year": 1852, "case_id": cid1}, cfg=cfg)
            check(code == 200 and s1["ok"] and s1["session"]["phase"] == "recon", "session_start 新建侦察会话")
            sess_pub = s1["session"]
            code, s1b = CS.session_start(jdir, folder, 1852, {"folder": folder, "year": 1852, "case_id": cid1}, cfg=cfg)
            check(code == 200 and s1b.get("resumed") and s1b["session"]["session_id"] == sess_pub["session_id"], "非 force_new 重复开启恢复原会话")

            # CAS 409 与 session_id 校验
            bad_move = dict(_mbody(sess_pub, {"room_id": "room_cells"}), seq=sess_pub["seq"] + 99)
            code, r_bad = CS.do_move(jdir, folder, 1852, bad_move, cfg=cfg)
            check(code == 409 and r_bad.get("seq_conflict") and r_bad.get("session") and not r_bad.get("ok"), "seq 过期返回 409 并附最新 session")
            code, r_sid = CS.do_move(jdir, folder, 1852, dict(_mbody(sess_pub, {"room_id": "room_cells"}), session_id="wrong-sid"), cfg=cfg)
            check(code == 409 and not r_sid.get("ok"), "session_id 不符返回 409")

            # 换房 0 AP 0 LLM + turn_request_id 幂等（先于 CAS）
            room0 = sess_pub["recon"]["room_id"]
            room_target = next(rm["room_id"] for rm in sess_pub["recon"]["rooms"] if not rm["locked"] and rm["room_id"] != room0)
            ap0 = sess_pub["recon"]["ap"]
            llm0 = len(llm.calls)
            mv_body = _mbody(sess_pub, {"room_id": room_target, "_rid": "mv-dup-1"})
            code, r_mv = CS.do_move(jdir, folder, 1852, mv_body, cfg=cfg)
            check(code == 200 and r_mv["ok"] and r_mv["session"]["recon"]["ap"] == ap0 and len(llm.calls) == llm0, "换房 0 AP 且 0 LLM")
            dup_body = dict(mv_body, seq=mv_body["seq"] - 1)  # 带旧 seq 重发同 turn_request_id
            code, r_dup = CS.do_move(jdir, folder, 1852, dup_body, cfg=cfg)
            check(code == 200 and r_dup.get("duplicate") and r_dup["session"]["seq"] == r_mv["session"]["seq"], "同 turn_request_id 重发幂等返回且优先于 CAS")

            sess_pub = r_mv["session"]
            # 程序类行动 0 LLM；offline 模式对话 0 LLM 且 fallback=True；rich 模式对话走 LLM
            cur_room = next(rm for rm in sess_pub["recon"]["rooms"] if rm["room_id"] == sess_pub["recon"]["room_id"])
            prog_act = next((a for a in cur_room["actions"] if a.get("kind") == "program" and a.get("enabled")), None)
            if prog_act:
                llm0 = len(llm.calls)
                code, r_ps = CS.do_step(jdir, folder, 1852, _mbody(sess_pub, {"action_id": prog_act["id"]}), cfg=cfg)
                check(code == 200 and r_ps["ok"] and len(llm.calls) == llm0, "程序类侦察行动 0 LLM 完成")
                sess_pub = r_ps["session"]

            dlg_room = None
            for rm in sess_pub["recon"]["rooms"]:
                if rm.get("locked"):
                    continue
                da = next((a for a in rm["actions"] if a.get("kind") == "dialogue" and a.get("enabled") and (a.get("cost_ap") or 0) <= sess_pub["recon"]["ap"]), None)
                if da:
                    dlg_room = (rm, da)
                    break
            check(dlg_room is not None, "找到可执行的对话类侦察行动")
            if dlg_room:
                rm_d, da_d = dlg_room
                if sess_pub["recon"]["room_id"] != rm_d["room_id"]:
                    code, r_m2 = CS.do_move(jdir, folder, 1852, _mbody(sess_pub, {"room_id": rm_d["room_id"]}), cfg=cfg)
                    sess_pub = r_m2["session"]
                cfg_off = dict(cfg, crime_dialogue_llm_mode="offline")
                llm0 = len(llm.calls)
                code, r_off = CS.do_step(jdir, folder, 1852, _mbody(sess_pub, {"action_id": da_d["id"], "topic": "行踪", "tone": "宽言", "free_text": "慢慢说"}), cfg=cfg_off)
                turns_off = r_off["session"]["recon"]["investigation_turns"]
                check(code == 200 and len(llm.calls) == llm0 and turns_off[-1]["fallback"] and turns_off[-1]["mode"] == "offline", "offline 模式对话 0 LLM 且标记本地兜底")
                sess_pub = r_off["session"]

                # rich 模式重说此句 force=True 触发 1 次 LLM 且原地替换
                ts_seq = turns_off[-1]["turn_seq"]
                code, r_rich = CS.do_step(jdir, folder, 1852, _mbody(sess_pub, {"action_id": da_d["id"], "topic": "财货", "tone": "官腔"}), cfg=cfg)
                sess_pub = r_rich["session"]
                turns_before = len(sess_pub["recon"]["investigation_turns"])
                llm0 = len(llm.calls)
                code, r_rt = CS.do_retry_line(jdir, folder, 1852, _mbody(sess_pub, {"turn_seq": ts_seq}), cfg=cfg)
                turns_after = r_rt["session"]["recon"]["investigation_turns"]
                check(code == 200 and r_rt["ok"] and len(turns_after) == turns_before and len(llm.calls) == llm0 + 1, "retry_line 原地替换台词且笔录段数不变并调用模型")
                sess_pub = r_rt["session"]

            # 缉拿开庭 -> 庭审行动 -> 强制参数过滤 -> 宣判 0 LLM
            sus0 = sess_pub["recon"]["suspects"][0]["id"]
            code, r_ar = CS.do_arrest(jdir, folder, 1852, _mbody(sess_pub, {"arrest_id": sus0}), cfg=cfg)
            check(code == 200 and r_ar["session"]["phase"] == "trial", "service 缉拿后进入 trial 阶段")
            sess_pub = r_ar["session"]
            code, r_ts = CS.do_trial_step(jdir, folder, 1852, _mbody(sess_pub, {"action_id": "t_question_defendant", "topic": "案发当夜行踪"}), cfg=cfg)
            check(code == 200 and r_ts["session"]["court"]["court_turns"][-1].get("turn_seq") is not None, "trial_step 写入带 turn_seq 的法庭回合")
            sess_pub = r_ts["session"]

            llm0 = len(llm.calls)
            code, r_v_early = CS.do_verdict(jdir, folder, 1852, _mbody(sess_pub, {"verdict": {"accused_id": sus0, "guilty": True, "tier": "standard", "step": 0}}), cfg=cfg)
            check(code == 400 and len(llm.calls) == llm0, "未满轮次对被告落槌返回 400 且 0 LLM")

            # 循环推进到可落槌
            guard = 0
            while sess_pub["phase"] == "trial" and not sess_pub["verdict"]["can_verdict"] and guard < 20:
                guard += 1
                code, r_t = CS.do_trial_step(jdir, folder, 1852, _mbody(sess_pub, {"action_id": "t_question_defendant", "topic": "财物去向"}), cfg=cfg)
                if code != 200:
                    break
                sess_pub = r_t["session"]
            check(sess_pub["phase"] == "trial" and sess_pub["verdict"]["can_verdict"], "庭审推进后满足落槌条件")

            llm0 = len(llm.calls)
            menu = sess_pub["court"]["sentencing_menu"].get(sus0, {})
            tier_pick = next((tk for tk in sess_pub["public_case"]["allowed_tiers"] if tk in menu), sess_pub["public_case"]["allowed_tiers"][0])
            n_steps = len(menu.get(tier_pick, {}).get("steps") or [{}])
            v_payload = {
                "accused_id": sus0, "guilty": True, "tier": tier_pick,
                "step": min(1, max(0, n_steps - 1)), "reasons": ["依律常例"], "riders": [],
                "_force_test": True, "is_culprit": True, "truth": "forged",
            }
            code, r_v = CS.do_verdict(jdir, folder, 1852, _mbody(sess_pub, {"verdict": v_payload}), cfg=cfg)
            check(code == 200 and r_v["session"]["phase"] == "verdict" and r_v["outcome"]["evaluation"]["grade"] in "甲乙丙丁", "宣判成功并返回完整评分 outcome")
            check(len(llm.calls) == llm0, "落槌宣判过程 0 LLM 调用")
            sess_pub = r_v["session"]

            # 落印入志：前两节程序拼装，整次恰新增 1 次 LLM
            code, r_g = CS.do_generate(jdir, folder, 1852, _mbody(sess_pub, {}), cfg=cfg)
            check(code == 200 and r_g["ok"] and r_g["article_md"].startswith("## "), "落印入志返回完整增刊 Markdown")
            check(r_g["article_md"].count("### ") == 3 and all(h in r_g["article_md"] for h in ("### 侦讯笔录", "### 法庭记录", "### 案件影响")), "成稿恰含侦讯笔录/法庭记录/案件影响三节标题")
            check(r_g["article_md"].count("堂谕判词") == 1 and "得分" not in r_g["article_md"], "成稿含唯一堂谕判词且无分数词")
            check(len(llm.calls) == llm0 + 1, "整次落印入志恰新增 1 次 LLM 调用（仅案件影响）")
            md_after_gen = open(mag_path, encoding="utf-8").read()
            check("原有正文保留。" in md_after_gen and "crime_game:begin" in md_after_gen and md_after_gen.count(f"crime_game:begin id={cid1}") == 1, "杂志写入唯一增刊块且保留原有正文")

            code, r_g2 = CS.do_generate(jdir, folder, 1852, _mbody(r_g["session"], {}), cfg=cfg)
            check(code == 200 and r_g2.get("already") and len(llm.calls) == llm0 + 1, "重复落印幂等 already 且不重复调模型")
            code, r_g3 = CS.do_generate(jdir, folder, 1852, _mbody(r_g["session"], {"force_new_article": True}), cfg=cfg)
            md_after_force = open(mag_path, encoding="utf-8").read()
            check(code == 200 and md_after_force.count(f"crime_game:begin id={cid1}") == 1, "覆写成稿后杂志仍只保留该案一个标记块")

            # 第二案独立成稿后重置第一案，不影响第二案
            cid2 = cases_sub[1]["case_id"] if len(cases_sub) > 1 else None
            if cid2:
                code, s2 = CS.session_start(jdir, folder, 1852, {"folder": folder, "year": 1852, "case_id": cid2}, cfg=cfg)
                s2p = s2["session"]
                code, v2r = CS.do_verdict(jdir, folder, 1852, _mbody(s2p, {"verdict": {"accused_id": "unsolved"}}), cfg=cfg)
                check(code == 200 and v2r["session"]["phase"] == "verdict" and v2r["outcome"]["solve_tier"] == "unsolved", "侦察阶段直接以存疑悬案收束")
                code, g2r = CS.do_generate(jdir, folder, 1852, _mbody(v2r["session"], {}), cfg=cfg)
                check(code == 200 and g2r["ok"], "第二案悬案增刊落印成功")
                md_both = open(mag_path, encoding="utf-8").read()
                check(f"crime_game:begin id={cid1}" in md_both and f"crime_game:begin id={cid2}" in md_both, "两案增刊标记块在杂志内并存")

                code, r_del = CS.do_reset(jdir, folder, 1852, {"folder": folder, "year": 1852, "case_id": cid1}, cfg=cfg)
                md_after_del = open(mag_path, encoding="utf-8").read()
                check(code == 200 and r_del["ok"] and f"crime_game:begin id={cid1}" not in md_after_del and f"crime_game:begin id={cid2}" in md_after_del, "reset 精确移除本案增刊块并保留他案")
                recs_after = CG.publicize_records(CG.load_game_records(base, 1852))
                check(cid1 not in recs_after and cid2 in recs_after and recs_after[cid2].get("article_md"), "reset 后本案记录移除且他案记录保留 article_md")

            # 杂志普通罪案卡片互斥：普通罪案稿不混入小游戏玩家记录
            card_fn = getattr(magazine, "_build_crime_card", None)
            check(callable(card_fn), "magazine 保留普通罪案卡片函数 _build_crime_card")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    # 第2轮回归：短身份、law_* 键清洗、内部编号清洗、宣判 accused_id 回退、未定义变量与卷宗缓存
    bio_w = {"id": "w0", "name": "邱宝", "role_zh": "邱宝，汉儒教教士，居住在湖南，生活水平富足安乐", "job_zh": "邱宝，汉儒教教士，居住在湖南"}
    check(CR.short_role_zh(bio_w) == "教士", "第2轮：证人履历 role_zh 归一为短身份教士")
    dirty_turn = {"speaker_name": "邱宝", "speaker_role_zh": bio_w["role_zh"], "target_id": "w0", "target_name": "w0",
                  "player_said": "（请茶叙话，对象：w0） 郑重问道：「说。」"}
    clean_t = CR.clean_role_text_for_turn(dirty_turn, [bio_w], [])
    check(clean_t["speaker_role_zh"] == "教士" and clean_t["target_name"] == "邱宝" and "w0" not in clean_t["player_said"],
          "第2轮：历史回合对象编号 w0 与长身份清洗")

    _c_mini = {
        "case_id": "ut_r2", "case": {"crime_zh": "绑架", "crime_type": "kidnapping", "variant": "ransom", "place": "测试县", "scene": "渡口"},
        "police": {"policing_law": "law_dedicated_police", "internal_law": "law_secret_police"},
        "law_context": {"policing_law": "law_dedicated_police", "internal_law": "law_secret_police", "active_laws": ["law_dedicated_police"], "law_names_zh": {}},
        "people": {"victim": {"name": "张某", "role_body": "张某，汉儒教贵族，居住在湖南"}, "suspects": [
            {"id": "s0", "name": "林某", "job_zh": "劳工", "is_culprit": True},
            {"id": "s1", "name": "张某二", "job_zh": "劳工", "is_culprit": False},
        ]},
    }
    _st_r = CR.init_recon_state(case0, lc0, cfg=cfg_base)
    _st_r["room_id"] = "room_cells"
    _st_r["ap"] = 20
    _st_r["suspects_state"][culprit["id"]]["arrested"] = True
    _st_r["arrested_ids"] = [culprit["id"]]
    _fake_txt = json.dumps({"replies": [{"speaker_name": culprit["name"], "text": "小人那日在渡口帮工。"}], "speaker_mood": "戒备"}, ensure_ascii=False)
    with mock.patch("journal.call_deepseek", return_value=_fake_txt), mock.patch("journal.log"), mock.patch("journal._log_prompt"):
        _st_c, _r_c = CR.step_recon(_st_r, {"action_id": "cell_question", "target_id": culprit["id"], "topic": "行踪", "free_text": "当夜何在"}, case0, lc0, cfg=cfg_base)
    check(_r_c.get("ok") and "w0" not in str(_r_c.get("target_name")) and "对象：w0" not in _r_c.get("player_said", ""), "第2轮：牢房例行讯问 cell_question 无未定义变量且对象名正常")

    _st_ct, _r_ct = CT.init_court_state(_st_c, case0, lc0, culprit["id"], cfg=cfg_base)
    check(_r_ct.get("ok") and bool(_st_ct["court"]["defendant_role_zh"]), "第2轮：开庭被告短身份")
    _nst_c, _out_c = CT.adjudicate_session(_st_ct, case0, lc0, {"accused_id": "", "guilty": True, "tier": "harsh", "_force_test": True}, cfg=cfg_base)
    _nst_u, _out_u = CT.adjudicate_session(_st_ct, case0, lc0, {"accused_id": "unsolved", "_force_test": True}, cfg=cfg_base)
    check(_out_c.get("solve_tier") == "convicted" and _out_c.get("guilty") and _out_c.get("declared_sentence") != "当庭宣告无罪，当堂开释。",
          "第2轮：accused_id 空值回退已缉拿被告并按有罪科刑")
    check(_out_u.get("solve_tier") == "unsolved" and "无罪" not in _out_u.get("declared_sentence", ""),
          "第2轮：显式 unsolved 仍判悬案且宣告刑不矛盾")
    check(isinstance(CG._suspect_matches_witness(_c_mini, _c_mini["people"]["suspects"][1], _c_mini["people"]["suspects"][0]), bool),
          "第2轮：_suspect_matches_witness 无未定义 scul")

    _md_t, _md_s = CG.render_dossier_head_and_logs(_c_mini, {"investigation_turns": []}, {"verdict_line": "判词：测试"}, cfg={})
    check("现行警政（专职警察部队）" in _md_s and "law_" not in _md_s, "第2轮：增刊小引警政中文且无 law_* 泄露")
    check("law_" not in json.dumps(CG._build_impact_facts(_c_mini, {}, {"final_sentence": "x"}), ensure_ascii=False), "第2轮：契约 C facts 无法律英文键")

    import journal_save as JS_UT
    JS_UT._CRIME_TARGET_CHARS_CACHE.clear()
    _cc = {"n": 0}
    def _fake_unc(data, cid):
        _cc["n"] += 1
        return [{"name": "要员", "roles": ["ruler"]}]
    _blob = b"z" * 512
    with mock.patch.object(JS_UT, "_crime_target_chars_uncached", side_effect=_fake_unc):
        _o1 = JS_UT._crime_target_chars(_blob, 77)
        _o1[0]["name"] = "改"
        _o2 = JS_UT._crime_target_chars(_blob, 77)
    check(_cc["n"] == 1 and _o2[0]["name"] == "要员", "第2轮：_crime_target_chars 记忆化缓存生效且深拷贝隔离")

    import htmlview as HV
    tpl = HV.TEMPLATE
    check('"罪案侦审"' in tpl and '"审案小游戏"' in tpl, "阅读页左上角 tabs 含「审案小游戏」菜单项")
    check("window.CrimeGame.mountCard(paperEl, art.year)" not in tpl and "window.CrimeGame.mountCard(wrap, year)" in tpl,
          "小游戏入口挂载到菜单页签舞台，不再插入杂志文章正文")

    # 第3轮回归：有效线索闭环、arc_audit_ledger、真凶/清白区分、refute_tags对质、库房≤1次无走水、笔录分行
    st3 = CR.init_recon_state(case0, lc0, cfg=cfg_base)
    st3["ap"] = 30
    st3["funds"] = 200
    st3["mandate"] = 200
    w0 = st3["witnesses"][0]
    w_own_ev = ((case0.get("people") or {}).get("witness") or {}).get("evidence") or ""
    cul_ev = culprit.get("evidence") or ""
    if w_own_ev and w_own_ev != cul_ev:
        check(w_own_ev not in w0["base_fact"], "第3轮：主证人 w0 不再错用自身消费物证误指旁人")
    check(any(w.get("clears_sid") == innocent["id"] or (w.get("clears_sid") and w.get("clears_sid") != culprit["id"])
              for w in st3["witnesses"][1:]), "第3轮：次要证人提供清白嫌疑人排除线索")

    st3, r_led = CR.step_recon(st3, {"action_id": "arc_audit_ledger"}, case0, lc0, cfg=cfg_base)
    check(r_led["ok"] and len(r_led["eids_gained"]) >= 1, "第3轮：arc_audit_ledger 正常产出账目异常证物")
    led_eid = r_led["eids_gained"][0]

    # 对质真凶命中矛盾，对质清白不误判矛盾
    st3, r_cf_cul = CR.step_recon(st3, {"action_id": "cell_confront", "target_id": culprit["id"], "evidence_id": led_eid}, case0, lc0, cfg=cfg_base)
    check(r_cf_cul["ok"] and st3["suspects_state"][culprit["id"]]["contra"] >= 1, "第3轮：账目证物对质真凶命中矛盾")
    contra_inn0 = st3["suspects_state"][innocent["id"]]["contra"]
    st3, r_cf_inn = CR.step_recon(st3, {"action_id": "cell_confront", "target_id": innocent["id"], "evidence_id": led_eid}, case0, lc0, cfg=cfg_base)
    check(r_cf_inn["ok"] and st3["suspects_state"][innocent["id"]]["contra"] == contra_inn0, "第3轮：通用证物对质清白嫌疑人不误判矛盾")

    # bar_logistics 区分真凶与清白 + 手打自由提问 0 额外 AP 升格 dialogue
    ap_pre = st3["ap"]
    st3, r_bar_cul = CR.step_recon(st3, {"action_id": "bar_logistics", "target_id": culprit["id"], "free_text": "此人当夜在不在营？"}, case0, lc0, cfg=cfg_base)
    check(r_bar_cul["ok"] and (ap_pre - st3["ap"]) == 1 and r_bar_cul["llm_mode"] == "dialogue", "第3轮：手打提问 0 额外 AP 且 rich 模式升格对话")
    st3, r_bar_inn = CR.step_recon(st3, {"action_id": "bar_logistics", "target_id": innocent["id"]}, case0, lc0, cfg=cfg_base)
    check(r_bar_inn["ok"] and st3["suspects_state"][innocent["id"]]["alibi_verified"], "第3轮：bar_logistics 核查清白人给出排除证明")

    # 连续多步侦查验证库房意外最多 1 次且不含「走水」
    wh_notes = []
    for _step_i in range(12):
        st3, r_loop = CR.step_recon(st3, {"action_id": "scene_sweep"}, case0, lc0, cfg=cfg_base)
        if r_loop.get("ok"):
            wh_notes.append(r_loop.get("program_note") or "")
    check(int(st3.get("warehouse_incident_count") or 0) <= 1, "第3轮：单案库房意外封顶至多 1 次")
    check(all("走水" not in n for n in wh_notes), "第3轮：库房意外文案不再出现「走水」")

    # 笔录分行：.md 硬换行 + md_to_html 产出 <br> 且无重复移步
    _turns_sample = [
        {"room_id": "room_barracks", "room_zh": "巡防军营", "action_zh": "查营伍轮值名册",
         "player_said": "（查营伍轮值名册，对象：林某） 官腔问道：「当夜何在？」",
         "replies": [{"speaker_name": "巡防营书吏", "text": "回老爷，名册记着其人夜归。"}],
         "program_note": "已录单带回。"},
    ]
    _, _md_tr = CG.render_dossier_head_and_logs(_c_mini, {"investigation_turns": _turns_sample, "evidence_list": []}, {"verdict_line": "判词：测试"}, cfg={})
    check("移步至巡防军营" not in _md_tr and "**问（办案官）**：" in _md_tr and "**答（巡防营书吏）**：" in _md_tr,
          "第3轮：笔录无重复移步且按问/答格式化")
    _html_tr = HV.md_to_html(_md_tr)
    check("<br>**问（办案官）**" not in _html_tr and "<br><strong>问（办案官）</strong>" in _html_tr and "<br><strong>答（巡防营书吏）</strong>" in _html_tr,
          "第3轮：md_to_html 将笔录问答渲染为逐行 <br> 分行")

    # 第4轮回归：三态伤害动态装配、实名证人闭环、真推理印证合卷、5档刑讯与真情报、0AP师爷、动态专家
    def _clone_case(crime_type, variant, harm_level, subtype=None):
        cc = copy.deepcopy(case0)
        cc["case"]["crime_type"] = crime_type
        cc["case"]["variant"] = variant
        cc["case"]["subtype"] = subtype
        cc["case"]["has_corpse"] = harm_level == "corpse"
        cc["case"]["has_bodily_harm"] = harm_level != "none"
        cc["case"]["harm_level"] = harm_level
        cc["case"]["fatal"] = harm_level == "corpse"
        cc["case"]["nonviolent"] = harm_level == "none"
        return cc

    c_murder = _clone_case("murder", "homicide", "corpse")
    c_assault = _clone_case("assault", "scene_trace", "injury")
    c_forgery = _clone_case("forgery", "document", "none")
    c_smuggle = _clone_case("smuggling", "port_trade", "none")
    c_theft = _clone_case("theft", "scene_trace", "none")
    c_ransom = _clone_case("kidnapping", "ransom", "none")
    c_arson = _clone_case("arson", "scene_trace", "none")

    r_murder = CR.resolve_active_room_ids(c_murder, lc0, cfg_base)
    r_assault = CR.resolve_active_room_ids(c_assault, lc0, cfg_base)
    r_forgery = CR.resolve_active_room_ids(c_forgery, lc0, cfg_base)
    r_smuggle = CR.resolve_active_room_ids(c_smuggle, lc0, cfg_base)
    r_theft = CR.resolve_active_room_ids(c_theft, lc0, cfg_base)
    r_ransom = CR.resolve_active_room_ids(c_ransom, lc0, cfg_base)
    r_arson = CR.resolve_active_room_ids(c_arson, lc0, cfg_base)

    check("room_coroner" in r_murder and "room_infirmary" not in r_murder, "第4轮：命案装配仵作房且不含官医验伤所")
    check("room_infirmary" in r_assault and "room_coroner" not in r_assault, "第4轮：活体伤案装配官医验伤所且不含仵作房")
    for label, rids, want in (
        ("伪造文书", r_forgery, "room_chancery"),
        ("走私", r_smuggle, "room_customs"),
        ("盗窃", r_theft, "room_pawnshop"),
        ("绑架", r_ransom, "room_ransom_ops"),
        ("纵火", r_arson, "room_fire_bureau"),
    ):
        check("room_coroner" not in rids and "room_infirmary" not in rids and want in rids,
              f"第4轮：{label}案无验尸/验伤房且装配 {want}")

    st_f = CR.init_recon_state(c_forgery, lc0, cfg_base)
    _, mv_bad = CR.move_room(st_f, "room_coroner", c_forgery, lc0, cfg_base)
    _, act_bad = CR.step_recon(st_f, {"action_id": "coroner_autopsy"}, c_forgery, lc0, cfg_base)
    check((not mv_bad["ok"]) and (not act_bad["ok"]), "第4轮：非伤案强行进验尸房或验尸被服务端硬拦截")

    # 实名证人双向对齐
    st_w = CR.init_recon_state(c_murder, lc0, cfg_base)
    wit_names = {w["name"] for w in st_w["witnesses"]}
    cul_m = CT.find_culprit(c_murder)
    for sx in c_murder["people"]["suspects"]:
        tr_x = st_w["suspects_state"][sx["id"]]["_truth"]
        check(tr_x["alibi_witness_name"] in wit_names and tr_x["alibi_witness_name"] in tr_x["slots"][0]["claim_text"],
              f"第4轮：嫌疑人 {sx['name']} 口供绑定真实具名证人")
    lie_w = next(w for w in st_w["witnesses"] if w.get("refutes_culprit_sid") == cul_m["id"])
    st_w, r_lw = CR.step_recon(st_w, {"action_id": "tea_witness_talk", "target_id": lie_w["id"]}, c_murder, lc0, cfg_base)
    check(r_lw["ok"] and any(e["tag"] == "timeline_conflict" and e["subject_id"] == cul_m["id"] for e in st_w["evidence_list"]),
          "第4轮：寻访反驳证人直接产出指向真凶的 timeline_conflict")

    # 真推理证物印证合卷
    st_c = CR.init_recon_state(c_murder, lc0, cfg_base)
    st_c["ap"] = 12
    inn_m = next(s for s in c_murder["people"]["suspects"] if s["id"] != cul_m["id"])
    st_c, r_oq = CR.step_recon(st_c, {"action_id": "cell_question", "target_id": inn_m["id"], "topic": "行踪"}, c_murder, lc0, cfg_base)
    e_oral_inn = r_oq["eids_gained"][0]
    w_inn = next(w for w in st_c["witnesses"] if w.get("clears_sid") == inn_m["id"])
    st_c, r_wi = CR.step_recon(st_c, {"action_id": "tea_witness_talk", "target_id": w_inn["id"]}, c_murder, lc0, cfg_base)
    e_wit_inn = r_wi["eids_gained"][0]
    e_dummy = CR._new_evidence(st_c, "means", "不相干杂记", "一段不相干的街市记录", 1, subject_id="", tag="scene_trace")
    ap_before_bad = st_c["ap"]
    st_c, r_bad_comb = CR.step_recon(st_c, {"action_id": "ev_lab_chain", "evidence_id": e_oral_inn, "evidence_id2": e_dummy["eid"]}, c_murder, lc0, cfg_base)
    check(r_bad_comb["ok"] and r_bad_comb["ap_cost"] == 0 and st_c["ap"] == ap_before_bad and not r_bad_comb["eids_gained"],
          "第4轮：不相干证物组合退还 AP 且不产假合卷")
    st_c, r_ok_alibi = CR.step_recon(st_c, {"action_id": "ev_lab_chain", "evidence_id": e_oral_inn, "evidence_id2": e_wit_inn}, c_murder, lc0, cfg_base)
    check(r_ok_alibi["ok"] and st_c["suspects_state"][inn_m["id"]]["alibi_verified"],
          "第4轮：清白口供与具名证人合卷直接排除嫌疑")
    st_c, r_oc = CR.step_recon(st_c, {"action_id": "cell_question", "target_id": cul_m["id"], "topic": "行踪"}, c_murder, lc0, cfg_base)
    e_oral_cul = r_oc["eids_gained"][0]
    st_c, r_ref = CR.step_recon(st_c, {"action_id": "tea_witness_talk", "target_id": lie_w["id"]}, c_murder, lc0, cfg_base)
    e_ref_cul = r_ref["eids_gained"][0]
    st_c, r_ok_con = CR.step_recon(st_c, {"action_id": "ev_lab_chain", "evidence_id": e_oral_cul, "evidence_id2": e_ref_cul}, c_murder, lc0, cfg_base)
    check(r_ok_con["ok"] and st_c["suspects_state"][cul_m["id"]]["contra"] >= 1 and any(e["tag"] == "contradiction_chain" for e in st_c["evidence_list"]),
          "第4轮：真凶口供与反驳证物合成 3 级戳谎矛盾卷")

    # 5档刑讯逼供与真情报 + 威胁家人(秘密警察) + 无痕暗审不封顶84
    lc_nosec = copy.deepcopy(lc0)
    lc_nosec["internal_law"] = "law_no_home_affairs"
    lc_nosec["active_laws"] = [x for x in (lc_nosec.get("active_laws") or []) if x not in CR.DEFAULT_SECRET_POLICE_LAWS] + ["law_guaranteed_liberties"]
    lc_sec = copy.deepcopy(lc0)
    lc_sec["internal_law"] = "law_secret_police"
    lc_sec["active_laws"] = list(set((lc_sec.get("active_laws") or []) + ["law_secret_police"]))

    st_t1 = CR.init_recon_state(c_murder, lc_nosec, cfg_base)
    st_t1["funds"], st_t1["mandate"] = 80, 80
    _, r_fam_no = CR.step_recon(st_t1, {"action_id": "torture", "target_id": cul_m["id"], "torture_method": "threaten_family"}, c_murder, lc_nosec, cfg_base)
    check(not r_fam_no["ok"], "第4轮：非秘密警察法下「威胁家人」被拒")
    st_t1, r_trl = CR.step_recon(st_t1, {"action_id": "torture", "target_id": cul_m["id"], "torture_method": "traceless"}, c_murder, lc_nosec, cfg_base)
    check(r_trl["ok"] and st_t1["funds"] < 80 and st_t1["mandate"] < 80 and st_t1["torture_marks_count"] == 0,
          "第4轮：保障自由法下无痕暗审可用且扣除经费与手谕、零外伤")
    check(st_t1["torture_stash_lead_sid"] == cul_m["id"], "第4轮：无痕逼供真凶产出藏匿点线索并解锁起赃")
    st_t1, r_raid = CR.step_recon(st_t1, {"action_id": "emg_raid_confessed_stash"}, c_murder, lc_nosec, cfg_base)
    check(r_raid["ok"] and any(e["tag"] == "confessed_stash" and e["lawful"] and e["strength"] == 3 for e in st_t1["evidence_list"]),
          "第4轮：顺供起赃获得合法 3 级硬物证")

    st_t2 = CR.init_recon_state(c_murder, lc_sec, cfg_base)
    st_t2["funds"], st_t2["mandate"] = 80, 80
    st_t2, r_fam_ok = CR.step_recon(st_t2, {"action_id": "torture", "target_id": inn_m["id"], "torture_method": "threaten_family"}, c_murder, lc_sec, cfg_base)
    check(r_fam_ok["ok"] and any(e["tag"] == "alibi_lead" and e["subject_id"] == inn_m["id"] for e in st_t2["evidence_list"]),
          "第4轮：秘密警察法下「威胁家人」解锁并撬出清白人具名证人情报")

    # 仅无痕暗审撬线索 + 公堂纯合法铁证定罪 → 不触发 84 分封顶
    st_sc = CR.init_recon_state(c_murder, lc_sec, cfg_base)
    st_sc["funds"], st_sc["mandate"] = 80, 80
    st_sc, _ = CR.step_recon(st_sc, {"action_id": "torture", "target_id": cul_m["id"], "torture_method": "traceless"}, c_murder, lc_sec, cfg_base)
    for i, ax in enumerate(["time", "means", "motive"]):
        CR._new_evidence(st_sc, ax, f"合法铁证{i}", f"独立起获第{i}件物证", 3, subject_id=cul_m["id"], tag="tool_binding", lawful=True, reliability=94)
    st_sc, _ = CT.init_court_state(st_sc, c_murder, lc_sec, cul_m["id"], cfg_base)
    for e_i in [e for e in st_sc["evidence_list"] if e.get("tag") == "tool_binding"]:
        st_sc, _ = CT.step_trial(st_sc, {"action_id": "t_present_evidence", "evidence_id": e_i["eid"]}, c_murder, lc_sec, cfg_base)
    while st_sc["court"]["turns_done"] < CT.early_verdict_turn(st_sc["court"], cfg_base):
        st_sc, _ = CT.step_trial(st_sc, {"action_id": "t_cross_examine"}, c_murder, lc_sec, cfg_base)
    rs_m = CG._reference_sentence_for(c_murder, cul_m)
    _, out_trl = CT.adjudicate_session(st_sc, c_murder, lc_sec, {"accused_id": cul_m["id"], "guilty": True, "tier": rs_m["tier"], "reasons": ["证据确凿", "依律常例"]}, cfg_base)
    check("torture_used" not in out_trl["evaluation"]["flags"] and out_trl["evaluation"]["score"] > 84,
          f"第4轮：无痕暗审+合法定罪不触发 84 分封顶（实得 {out_trl['evaluation']['score']} 分）")

    # 科技房间 & 公堂动态专家传唤
    lc_tech = copy.deepcopy(lc0)
    lc_tech["tech_keys"] = list(set((lc_tech.get("tech_keys") or []) + ["electric_telegraph", "banking", "camera"]))
    r_tech = CR.resolve_active_room_ids(c_forgery, lc_tech, cfg_base)
    check("room_telegraph_bank" in r_tech, "第4轮：电报/银行科技动态挂载电报房与汇兑票号")
    st_fg = CR.init_recon_state(c_forgery, lc_tech, cfg_base)
    st_fg, _ = CT.init_court_state(st_fg, c_forgery, lc_tech, cul_m["id"], cfg_base)
    cp_fg = CT.public_court_state(st_fg, c_forgery, lc_tech, cfg_base)
    check(all("仵作" not in t["label"] for t in cp_fg["summon_targets"]) and any("笔帖式" in t["label"] for t in cp_fg["summon_targets"]),
          "第4轮：伪造文书案公堂传唤动态专家（无仵作到堂）")

    # 0 AP 贴身师爷接口 + 零真值泄露
    tmp2 = tempfile.mkdtemp(prefix="cg_v4_ast_")
    try:
        base2 = os.path.join(tmp2, folder)
        os.makedirs(os.path.join(base2, "data"), exist_ok=True)
        with open(os.path.join(base2, "data", "crime_case_1852.json"), "w", encoding="utf-8") as f:
            json.dump({"version": 2, "year": 1852, "player": snap.get("player"), "country_id": snap.get("country_id"), "cases": [c_forgery]}, f, ensure_ascii=False)
        llm2 = FakeLLM()
        cfg2 = dict(cfg_base, journal_dir=tmp2)
        with mock.patch("journal.call_deepseek", side_effect=llm2), mock.patch("journal.log"), mock.patch("journal._log_prompt"):
            _, s_a = CS.session_start(tmp2, folder, 1852, {"folder": folder, "year": 1852, "case_id": c_forgery["case_id"]}, cfg=cfg2)
            sp2 = s_a["session"]
            ap0, funds0, mand0, aseq0 = sp2["recon"]["ap"], sp2["recon"]["funds"], sp2["recon"]["mandate"], sp2["recon"]["action_seq"]
            for qmode in ("suspects", "next_step", "combine"):
                c_q, r_q = CS.do_assistant(tmp2, folder, 1852, _mbody(sp2, {"mode": qmode, "_rid": "ast-" + qmode}), cfg=cfg2)
                check(c_q == 200 and r_q["ok"] and r_q["llm_mode"] == "program", f"第4轮：师爷快捷 {qmode} 0 API 秒回")
                sp2 = r_q["session"]
            c_f, r_f = CS.do_assistant(tmp2, folder, 1852, _mbody(sp2, {"mode": "ask", "question": "下一步先查哪个证人？", "_rid": "ast-ask"}), cfg=cfg2)
            sp2 = r_f["session"]
            check(c_f == 200 and r_f["ok"] and r_f["llm_mode"] == "llm", "第4轮：师爷自由提问调用 LLM")
            check(sp2["recon"]["ap"] == ap0 and sp2["recon"]["funds"] == funds0 and sp2["recon"]["mandate"] == mand0 and sp2["recon"]["action_seq"] == aseq0,
                  "第4轮：师爷全部提问 0 AP / 0 经费 / 0 手谕 / 不推进 action_seq")
            ast_prompt = json.dumps(llm2.calls[-1], ensure_ascii=False)
            check("is_culprit" not in ast_prompt and "_truth" not in ast_prompt, "第4轮：师爷 LLM 上下文零真值泄露")
    finally:
        shutil.rmtree(tmp2, ignore_errors=True)

    # 第5轮回归：tuple|set 崩溃根治、第一/二幕能力元数据、当庭震慑施压对象、按需参数与悬案守卫
    st5 = CR.init_recon_state(c_murder, lc0, cfg_base)
    st5["ap"] = 10
    e_gen5 = CR._new_evidence(st5, "means", "现场物证残片", "与作案手法相合的残片", 2, subject_id="", tag="scene_trace")
    e_cul5 = CR._new_evidence(st5, "motive", "指向真凶专项硬证", "确凿指向真凶的物证", 3, subject_id=cul_m["id"], tag="hidden_stash")
    e_excl5 = CR._new_evidence(st5, "identity", "无关排除单", "无关人的排除记录", 1, subject_id=inn_m["id"], tag="alibi_verified", kind="alibi_verified")
    st5, r_comb3 = CR.step_recon(st5, {"action_id": "ev_lab_chain", "evidence_id": e_gen5["eid"], "evidence_id2": e_cul5["eid"]}, c_murder, lc0, cfg_base)
    check(r_comb3["ok"] and any(e["tag"] == "evidence_chain" for e in st5["evidence_list"]),
          "第5轮：ev_lab_chain 分支3合成3级 evidence_chain 且无 tuple|set 崩溃")
    ap_pre_ref = st5["ap"]
    st5, r_comb_ref = CR.step_recon(st5, {"action_id": "ev_lab_chain", "evidence_id": e_cul5["eid"], "evidence_id2": e_excl5["eid"], "free_text": "强行合卷"}, c_murder, lc0, cfg_base)
    check(r_comb_ref["ok"] and r_comb_ref["ap_cost"] == 0 and st5["ap"] == ap_pre_ref and r_comb_ref["llm_mode"] == "program",
          "第5轮：ev_lab_chain 不相干退 AP 且附带 free_text 不升格 dialogue")
    adv_comb = CR.assistant_quick_advice(st5, c_murder, lc0, mode="combine", cfg=cfg_base)
    check("师爷看证物印证" in adv_comb, "第5轮：师爷 combine 快捷提示无 tuple|set 崩溃")

    rooms_meta = CR.public_rooms(c_murder, lc0, st5, cfg_base)
    rm_acts = {a["id"]: a for rm in rooms_meta for a in rm["actions"]}
    check(rm_acts["cell_question"]["uses_topic"] and all(not a["uses_topic"] for aid, a in rm_acts.items() if aid != "cell_question"),
          "第5轮：第一幕仅 cell_question 标记 uses_topic=True")
    check(rm_acts["cell_question"]["uses_tone"] and rm_acts["cell_empathy"]["uses_tone"]
          and all(not a["uses_tone"] for aid, a in rm_acts.items() if aid not in ("cell_question", "cell_empathy")),
          "第5轮：第一幕仅 cell_question/cell_empathy 标记 uses_tone=True")
    check(rm_acts["ev_lab_chain"]["uses_free_text"] is False, "第5轮：第一幕 ev_lab_chain 标记 uses_free_text=False")

    st5_esc = CR.init_recon_state(c_murder, lc0, cfg_base)
    st5_esc["witnesses"][0]["fear"] = 20
    st5_esc["witnesses"][1]["fear"] = 75
    scared_name = st5_esc["witnesses"][1]["name"]
    st5_esc, r_esc = CR.step_recon(st5_esc, {"action_id": "emg_safe_escort"}, c_murder, lc0, cfg_base)
    check(r_esc["ok"] and scared_name in r_esc["program_note"] and st5_esc["witnesses"][1]["fear"] == 10,
          "第5轮：emg_safe_escort 未传 target_id 时准确选中受惊证人")

    st5_t = CR.init_recon_state(c_murder, lc0, cfg_base)
    e_t5 = CR._new_evidence(st5_t, "means", "瑕疵证物", "未获令状所获", 2, subject_id=cul_m["id"], tag="hidden_stash", lawful=False)
    st5_t, _ = CT.init_court_state(st5_t, c_murder, lc0, cul_m["id"], cfg_base)
    cp5 = CT.public_court_state(st5_t, c_murder, lc0, cfg_base)
    ct_acts = {a["id"]: a for a in cp5["actions"]}
    for pid in ("t_gentry_sound", "t_recess_check", "t_extend_court", "t_open_court", "t_objection_rule"):
        check(ct_acts[pid]["uses_topic"] is False and ct_acts[pid]["uses_free_text"] is False,
              f"第5轮：纯程序庭审行动 {pid} 不展示讯问方向与自由对话")
    check(ct_acts["t_question_defendant"]["uses_topic"] and ct_acts["t_induce"]["uses_topic"]
          and all(not a["uses_topic"] for aid, a in ct_acts.items() if aid not in ("t_question_defendant", "t_induce")),
          "第5轮：第二幕仅 t_question_defendant/t_induce 标记 uses_topic=True")
    check(all(ct_acts[pid]["quick_exec"] for pid in ("t_gentry_sound", "t_recess_check", "t_extend_court")),
          "第5轮：垂询士绅/休庭核验/延审支持一键执行")
    check(ct_acts["t_pressure"]["target_kind"] == "pressure" and cp5["pressure_targets"][0]["id"] == cul_m["id"]
          and len(cp5["pressure_targets"]) == 1 + len(st5_t["witnesses"]),
          "第5轮：t_pressure 提供被告+全量证人选项列表")
    check(ct_acts["t_objection_rule"]["evidence_kind"] == "ruling" and ct_acts["t_objection_rule"]["enabled"],
          "第5轮：t_objection_rule 标记 evidence_kind=ruling")

    # 推进 1 轮以满足 t_pressure min_turn=1
    st5_t, _ = CT.step_trial(st5_t, {"action_id": "t_gentry_sound"}, c_murder, lc0, cfg_base)
    st5_t, r_pr_def = CT.step_trial(st5_t, {"action_id": "t_pressure", "target_id": cul_m["id"]}, c_murder, lc0, cfg_base)
    check(r_pr_def["ok"] and r_pr_def["speaker_role"] == "defendant" and cul_m["name"] in r_pr_def["player_said"],
          "第5轮：t_pressure 传被告 id 命中被告且写明姓名")
    w0_nm = st5_t["witnesses"][0]["name"]
    st5_t, r_pr_wit = CT.step_trial(st5_t, {"action_id": "t_pressure", "target_id": "w0"}, c_murder, lc0, cfg_base)
    check(r_pr_wit["ok"] and r_pr_wit["speaker_role"] == "witness" and w0_nm in r_pr_wit["player_said"],
          "第5轮：t_pressure 传 w0 命中证人且写明姓名")
    st5_t, r_pe_def = CT.step_trial(st5_t, {"action_id": "t_present_evidence", "evidence_id": e_t5["eid"], "target_id": "defense"}, c_murder, lc0, cfg_base)
    check(r_pe_def["ok"] and r_pe_def["speaker_role"] == "defense" and "刑名讼师" in r_pe_def["player_said"],
          "第5轮：t_present_evidence 传 defense 由讼师应答")
    st5_t, r_pe_wit = CT.step_trial(st5_t, {"action_id": "t_present_evidence", "evidence_id": e_t5["eid"], "target_id": "w0"}, c_murder, lc0, cfg_base)
    check(r_pe_wit["ok"] and r_pe_wit["speaker_role"] == "witness" and w0_nm in r_pe_wit["player_said"],
          "第5轮：t_present_evidence 传证人 id 由证人应答")
    st5_t, r_obj_ex = CT.step_trial(st5_t, {"action_id": "t_objection_rule", "evidence_id": e_t5["eid"], "mode": "exclude"}, c_murder, lc0, cfg_base)
    check(r_obj_ex["ok"] and e_t5["eid"] in st5_t["court"]["excluded_eids"], "第5轮：t_objection_rule 显式 exclude 生效")
    st5_t, r_obj_ad = CT.step_trial(st5_t, {"action_id": "t_objection_rule", "evidence_id": e_t5["eid"], "mode": "admit"}, c_murder, lc0, cfg_base)
    check(r_obj_ad["ok"] and e_t5["eid"] not in st5_t["court"]["excluded_eids"], "第5轮：t_objection_rule 显式 admit 生效")

    # 悬案开庭守卫与无证物裁定禁用
    st5_u = CR.init_recon_state(c_murder, lc0, cfg_base)
    st5_u, _ = CT.init_court_state(st5_u, c_murder, lc0, "unsolved", cfg_base)
    cp5_u = CT.public_court_state(st5_u, c_murder, lc0, cfg_base)
    ct_u = {a["id"]: a for a in cp5_u["actions"]}
    check(not ct_u["t_objection_rule"]["enabled"] and not ct_u["t_question_defendant"]["enabled"]
          and not ct_u["t_induce"]["enabled"] and not ct_u["t_judge_burden_shift"]["enabled"]
          and all(t["id"] != cul_m["id"] for t in cp5_u["pressure_targets"]),
          "第5轮：悬案开庭禁用依赖被告行动、无证物禁用裁定且 pressure_targets 仅含证人")

    # crime_llm expert 角色映射
    t_msgs = CL.build_trial_messages({
        "action_zh": "传唤专家", "player_said": "请专家到堂", "turn_no": 1,
        "local_replies": [{"speaker_role": "expert", "speaker_name": "周先生", "text": "勘验相合。"}],
    }, state=st5_t, case_dict=c_forgery, cfg=cfg_base)
    t_user = json.loads(t_msgs[-1]["content"])
    check(t_user["cast_list"][0]["role_zh"] == "专业鉴验官", "第5轮：crime_llm expert 角色映射为专业鉴验官")

    # 第6轮回归：公堂与侦讯嫌疑人所说证人与实际证人严格一致、无硬编码路人/舅家
    st6 = CR.init_recon_state(c_murder, lc0, cfg_base)
    tr6_cul = st6["suspects_state"][cul_m["id"]]["_truth"]
    tr6_inn = st6["suspects_state"][inn_m["id"]]["_truth"]
    cul_w_nm = tr6_cul["alibi_witness_name"]
    cul_w_id = tr6_cul["alibi_witness_id"]
    inn_w_nm = tr6_inn["alibi_witness_name"]
    inn_w_id = tr6_inn["alibi_witness_id"]
    other_w = next(w for w in st6["witnesses"] if w.get("clears_sid") and w.get("clears_sid") != cul_m["id"])

    # 侦讯重复讯问仍带实名证人且下发 witness_roster
    st6["ap"] = 10
    st6, r6_q1 = CR.step_recon(st6, {"action_id": "cell_question", "target_id": cul_m["id"], "topic": "行踪"}, c_murder, lc0, cfg_base)
    st6, r6_q2 = CR.step_recon(st6, {"action_id": "cell_question", "target_id": cul_m["id"], "topic": "行踪"}, c_murder, lc0, cfg_base)
    check(r6_q1["ok"] and r6_q2["ok"] and cul_w_nm in "".join(x["text"] for x in r6_q2["local_replies"])
          and any(w["name"] == cul_w_nm for w in r6_q2["witness_roster"]),
          "第6轮：cell_question 重复讯问仍绑定实名证人并附 witness_roster")
    r6_msgs = CL.build_recon_messages(r6_q2, state=st6, case_dict=c_murder, cfg=cfg_base)
    r6_user = json.loads(r6_msgs[-1]["content"])
    check(any(w["name"] == cul_w_nm for w in r6_user["witness_roster"]), "第6轮：build_recon_messages 下发 witness_roster")

    # 开庭 init_court_state auto_present 仅选针对在押被告或通用证物
    CR._new_evidence(st6, "identity", "旁人排除单", "指向旁人的线索", 3, subject_id=inn_m["id"], tag="tool_binding", lawful=True, reliability=99)
    st6_ct, _ = CT.init_court_state(st6, c_murder, lc0, cul_m["id"], cfg_base)
    by_eid6 = {e["eid"]: e for e in st6_ct["evidence_list"]}
    check(all(by_eid6[eid].get("subject_id") in ("", cul_m["id"]) for eid in st6_ct["court"]["presented_eids"]),
          "第6轮：init_court_state auto_present 仅选当前被告或通用证物")

    # T1 讯问真凶被告：引用真实绑定证人，不含「铺子里盘点账目」「王掌柜」
    st6_ct, r6_t1 = CT.step_trial(st6_ct, {"action_id": "t_question_defendant", "topic": "案发当夜行踪"}, c_murder, lc0, cfg_base)
    t1_txt = r6_t1["local_replies"][0]["text"]
    check(r6_t1["ok"] and cul_w_nm in t1_txt and "铺子里盘点账目" not in t1_txt and "街坊都能作证" not in t1_txt,
          "第6轮：t_question_defendant 引用真凶绑定实名证人而非硬编码模板")
    t1_msgs = CL.build_trial_messages(r6_t1, state=st6_ct, case_dict=c_murder, cfg=cfg_base)
    t1_user = json.loads(t1_msgs[-1]["content"])
    check(cul_w_nm in t1_user["defendant_alibi"] and any(w["name"] == cul_w_nm for w in t1_user["witness_roster"]),
          "第6轮：build_trial_messages 下发 defendant_alibi 与 witness_roster")

    # 传唤证明旁人清白的证人：明确未见被告且不塞入 prosecution presented_eids
    pres_before = set(st6_ct["court"]["presented_eids"])
    st6_ct, r6_wo = CT.step_trial(st6_ct, {"action_id": "t_summon_witness", "target_id": other_w["id"]}, c_murder, lc0, cfg_base)
    wo_ev = by_eid6.get(r6_wo["eids_used"][0]) if r6_wo["eids_used"] else None
    wo_ev = next((e for e in st6_ct["evidence_list"] if e["eid"] == r6_wo["eids_used"][0]), {})
    check(r6_wo["ok"] and "未曾见过" in " ".join(r6_wo["allowed_facts"])
          and wo_ev.get("tag") == "alibi_hint" and wo_ev.get("subject_id") == other_w["clears_sid"]
          and wo_ev["eid"] not in st6_ct["court"]["presented_eids"],
          "第6轮：传唤旁人证人写明未见被告且证词归入 alibi_hint")

    # 传唤反驳真凶证人：证词标记 timeline_conflict 且绑定被告 id
    st6_ct, r6_wr = CT.step_trial(st6_ct, {"action_id": "t_summon_witness", "target_id": cul_w_id}, c_murder, lc0, cfg_base)
    wr_ev = next((e for e in st6_ct["evidence_list"] if e["eid"] == r6_wr["eids_used"][0]), {})
    check(r6_wr["ok"] and "否认" in " ".join(r6_wr["allowed_facts"])
          and wr_ev.get("tag") == "timeline_conflict" and wr_ev.get("subject_id") == cul_m["id"],
          "第6轮：传唤证伪证人明确否认见过被告并标 timeline_conflict")

    # 推进至第5轮辩方反证：引用真实证人，绝无「城外舅家」
    while st6_ct["court"]["turns_done"] < 4:
        st6_ct, _ = CT.step_trial(st6_ct, {"action_id": "t_gentry_sound"}, c_murder, lc0, cfg_base)
    st6_ct, r6_reb = CT.step_trial(st6_ct, {"action_id": "t_question_defendant", "topic": "案发当夜行踪"}, c_murder, lc0, cfg_base)
    reb_txt = " ".join(x["text"] for x in r6_reb.get("extra_replies") or [])
    check(r6_reb["rebuttal_triggered"] and cul_w_nm in reb_txt and "城外舅家" not in reb_txt,
          "第6轮：第5轮辩方反证引用真凶绑定实名证人而非「城外舅家」")

    # 清白被告：t_question_defendant、t_judge_burden_shift、第5轮反证均引用真实证人与处所
    st6_inn = CR.init_recon_state(c_murder, lc0, cfg_base)
    st6_inn, _ = CT.init_court_state(st6_inn, c_murder, lc0, inn_m["id"], cfg_base)
    st6_inn, r6_it1 = CT.step_trial(st6_inn, {"action_id": "t_question_defendant", "topic": "案发当夜行踪"}, c_murder, lc0, cfg_base)
    check(inn_w_nm in r6_it1["local_replies"][0]["text"], "第6轮：清白被告讯问引用绑定实名证人")
    if CT.judge_power_availability(c_murder, lc0)["burden_shift"][0]:
        st6_inn, r6_bs = CT.step_trial(st6_inn, {"action_id": "t_judge_burden_shift"}, c_murder, lc0, cfg_base)
        check(inn_w_nm in r6_bs["local_replies"][0]["text"] and "在家中安歇" not in r6_bs["local_replies"][0]["text"],
              "第6轮：清白被告面对举证倒置引用绑定实名证人而非在家中安歇")
    while st6_inn["court"]["turns_done"] < 4:
        st6_inn, _ = CT.step_trial(st6_inn, {"action_id": "t_gentry_sound"}, c_murder, lc0, cfg_base)
    st6_inn, r6_ireb = CT.step_trial(st6_inn, {"action_id": "t_question_defendant", "topic": "案发当夜行踪"}, c_murder, lc0, cfg_base)
    ireb_txt = " ".join(x["text"] for x in r6_ireb.get("extra_replies") or [])
    check(r6_ireb["rebuttal_triggered"] and inn_w_nm in ireb_txt and "更夫口供" not in ireb_txt,
          "第6轮：清白被告第5轮辩方反证引用绑定实名证人而非更夫口供")

    # =========================================================================
    # 第7轮：五项升级回归（上下文记忆 / RimWorld 健康 / 证人暗算 / 自由判刑双模式 / 并行回调）
    # =========================================================================
    import crime_health as CH

    # 7.1 RimWorld 健康系统核心边界
    hp = CH.new_health_profile(dead=False)
    CH.add_hediff(hp, "right_leg", "bruise", severity=10, pain=0.45, cause="重杖")
    ev_h = CH.evaluate_health(hp)
    check(ev_h["pain_pct"] == 45 and ev_h["pain_label"] == "严重" and ev_h["status"] == "impaired" and ev_h["capacities"]["talking"] < 100,
          "第7轮：健康系统疼痛严重等级与语言/意识级联扣减正确")
    CH.add_hediff(hp, "left_leg", "crack", severity=12, pain=0.40, cause="夹棍")
    ev_shock = CH.evaluate_health(hp)
    check(ev_shock["pain_shock"] and ev_shock["status"] == "pain_shock",
          "第7轮：疼痛达 80% 触发 RimWorld 疼痛休克")

    hp_unc = CH.new_health_profile(dead=False)
    CH.add_hediff(hp_unc, "whole_body", "sedated", severity=80, pain=0.0, cap_mods={"consciousness": -0.78})
    ev_unc = CH.evaluate_health(hp_unc)
    check(ev_unc["status"] == "unconscious" and ev_unc["capacities"]["talking"] == 0,
          "第7轮：意识低于 30% 进入失去意识且语言归零")

    # 7.2 验尸前后受害者健康卡可见性 + 刑讯外伤与无痕暗审差异
    st7 = CR.init_recon_state(c_murder, lc0, cfg_base)
    st7["ap"], st7["funds"], st7["mandate"] = 14, 80, 80
    pub7_pre = CR.public_recon_state(st7, c_murder, lc0, cfg_base)
    check(pub7_pre["victim_health"] is not None and not pub7_pre["victim_health"]["inspected"] and pub7_pre["victim_health"]["status"] == "uninspected",
          "第7轮：命案受害者验尸前健康卡显示未勘验")
    st7, r7_aut = CR.step_recon(st7, {"action_id": "coroner_autopsy"}, c_murder, lc0, cfg_base)
    pub7_post = CR.public_recon_state(st7, c_murder, lc0, cfg_base)
    check(pub7_post["victim_health"]["inspected"] and pub7_post["victim_health"]["dead"] and len(pub7_post["victim_health"]["groups"]) >= 1,
          "第7轮：验尸后解锁受害者完整死亡伤痕部位图谱")
    st7_wound_sum = CH.health_forensic_summary(st7["health"]["victim"])
    check(bool(st7_wound_sum) and st7_wound_sum[:12] in " ".join(r7_aut.get("allowed_facts") or []),
          "第7轮：验尸格目 factual 内容与受害者健康卡部位伤痕一致")

    # 明刑重杖 vs 无痕暗审
    lc_beat = copy.deepcopy(lc0)
    lc_beat["active_laws"] = [x for x in (lc_beat.get("active_laws") or []) if x != "law_guaranteed_liberties"]
    st7_b = CR.init_recon_state(c_murder, lc_beat, cfg_base)
    st7_b["ap"], st7_b["funds"], st7_b["mandate"] = 12, 80, 80
    st7_b, r7_beat = CR.step_recon(st7_b, {"action_id": "torture", "target_id": cul_m["id"], "torture_method": "beating"}, c_murder, lc_beat, cfg_base)
    beat_ev = CH.evaluate_health(st7_b["health"]["suspects"][cul_m["id"]])
    check(r7_beat["ok"] and beat_ev["has_external_marks"] and beat_ev["pain_pct"] >= 35 and beat_ev["capacities"]["moving"] < 80
          and "右腿" in (r7_beat.get("speaker_health") or ""),
          "第7轮：明刑重杖在腿部留明显外伤、疼痛上升并注入说话人健康摘要")
    st7_t = CR.init_recon_state(c_murder, lc_nosec, cfg_base)
    st7_t["ap"], st7_t["funds"], st7_t["mandate"] = 12, 80, 80
    st7_t, r7_trl = CR.step_recon(st7_t, {"action_id": "torture", "target_id": cul_m["id"], "torture_method": "traceless"}, c_murder, lc_nosec, cfg_base)
    trl_ev = CH.evaluate_health(st7_t["health"]["suspects"][cul_m["id"]])
    check(r7_trl["ok"] and not trl_ev["has_external_marks"] and trl_ev["pain_pct"] >= 15,
          "第7轮：无痕暗审体表零外伤但内部产生疼痛与缺氧惊悸")

    # 7.3 silence_witness 暗算与拦截 + 护送包扎止血
    c_sw = copy.deepcopy(c_murder)
    c_sw["trick"] = {"key": "silence_witness", "name": "威吓堵口", "desc": "威胁证人"}
    st7_sw = CR.init_recon_state(c_sw, lc0, cfg_base)
    st7_sw["ap"], st7_sw["funds"], st7_sw["mandate"] = 14, 80, 80
    for _i in range(5):
        st7_sw, _ = CR.step_recon(st7_sw, {"action_id": "arc_registry"}, c_sw, lc0, cfg_base)
    sw_info = st7_sw.get("witness_attack_info") or {}
    check(st7_sw.get("witness_attack_resolved") and not sw_info.get("intercepted"),
          "第7轮：silence_witness 未护卫时在第 5 步触发证人遭暗算负伤")
    sw_wid = sw_info.get("witness_id")
    sw_ev_before = CH.evaluate_health(st7_sw["health"]["witnesses"][sw_wid])
    check(sw_ev_before["bleed_pct_day"] > 0 and sw_ev_before["pain_pct"] >= 20,
          "第7轮：暗算后证人产生流血割伤与疼痛")
    st7_sw, r7_esc = CR.step_recon(st7_sw, {"action_id": "emg_safe_escort", "target_id": sw_wid}, c_sw, lc0, cfg_base)
    sw_ev_after = CH.evaluate_health(st7_sw["health"]["witnesses"][sw_wid])
    check(r7_esc["ok"] and sw_ev_after["bleed_pct_day"] < sw_ev_before["bleed_pct_day"] and sw_ev_after["pain_pct"] < sw_ev_before["pain_pct"],
          "第7轮：护送受惊负伤证人后完成包扎止血与镇痛")

    st7_int = CR.init_recon_state(c_sw, lc0, cfg_base)
    st7_int["ap"], st7_int["funds"], st7_int["mandate"] = 14, 80, 80
    st7_int, _ = CR.step_recon(st7_int, {"action_id": "scene_cordon"}, c_sw, lc0, cfg_base)
    for _i in range(4):
        st7_int, _ = CR.step_recon(st7_int, {"action_id": "arc_registry"}, c_sw, lc0, cfg_base)
    check(st7_int.get("witness_attack_resolved") and (st7_int.get("witness_attack_info") or {}).get("intercepted"),
          "第7轮：提前封锁现场护卫成功拦截 silence_witness 暗算")

    # 7.4 对话记忆完整性 + 认罪状态推进 + Recon->Trial 跨阶段衔接
    st7_mem = CR.init_recon_state(c_murder, lc0, cfg_base)
    st7_mem["ap"], st7_mem["funds"], st7_mem["mandate"] = 14, 80, 80
    st7_mem, r7_a1 = CR.step_recon(st7_mem, {"action_id": "coroner_autopsy"}, c_murder, lc0, cfg_base)
    CR.append_recon_turn(st7_mem, r7_a1, r7_a1["local_replies"], "平静", True)
    st7_mem, r7_q1 = CR.step_recon(
        st7_mem, {"action_id": "cell_question", "target_id": cul_m["id"], "topic": "行踪", "free_text": "你昨晚到底有没有去过村口后巷那棵老槐树下面？"},
        c_murder, lc0, cfg_base,
    )
    CR.append_recon_turn(
        st7_mem, r7_q1,
        [{"speaker_name": cul_m["name"], "text": "第一句答复。"}, {"speaker_name": cul_m["name"], "text": "第二句关键补充绝对不能丢。"}],
        "戒备", True,
    )
    # 模拟合法认罪
    st7_mem["suspects_state"][cul_m["id"]]["confessed"] = True
    st7_mem, r7_q2 = CR.step_recon(st7_mem, {"action_id": "cell_question", "target_id": cul_m["id"], "topic": "行踪"}, c_murder, lc0, cfg_base)
    rec_msgs = CL.build_recon_messages(r7_q2, st7_mem, c_murder, cfg_base)
    rec_u = json.loads(rec_msgs[1]["content"])
    check(any("第二句关键补充" in (h.get("npc") or "") for h in rec_u.get("speaker_history") or [])
          and any("老槐树" in (h.get("player") or "") for h in rec_u.get("speaker_history") or [])
          and "已经合法认罪" in " ".join(r7_q2.get("allowed_facts") or []),
          "第7轮：侦查保留完整玩家问话与全部回复且认罪后不再复读旧谎")

    # 开庭：检查 recon_carryover 带入认罪与法医验尸伤痕，且 t_present_evidence 不丢 replies[1]
    st7_mem, _ = CT.init_court_state(st7_mem, c_murder, lc0, cul_m["id"], cfg_base)
    st7_mem, r7_ct_def = CT.step_trial(st7_mem, {"action_id": "t_question_defendant", "topic": "案发当夜行踪"}, c_murder, lc0, cfg_base)
    ct_msgs_d = CL.build_trial_messages(r7_ct_def, st7_mem, c_murder, cfg_base)
    ct_ud = json.loads(ct_msgs_d[1]["content"])
    check(any("侦查认罪" in x for x in ct_ud.get("recon_carryover") or [])
          and "画押全认了" in r7_ct_def["local_replies"][0]["text"],
          "第7轮：公堂被告承接侦查认罪前情不再矢口否认")
    st7_mem, r7_ct_cor = CT.step_trial(st7_mem, {"action_id": "t_summon_witness", "target_id": "expert"}, c_murder, lc0, cfg_base)
    ct_msgs_c = CL.build_trial_messages(r7_ct_cor, st7_mem, c_murder, cfg_base)
    ct_uc = json.loads(ct_msgs_c[1]["content"])
    check(any("验尸部位伤痕" in x for x in ct_uc.get("recon_carryover") or []),
          "第7轮：公堂法医带入侦查阶段验尸部位伤痕与凶器")
    ev_any = st7_mem["evidence_list"][0]["eid"]
    st7_mem, r7_pe = CT.step_trial(st7_mem, {"action_id": "t_present_evidence", "evidence_id": ev_any, "target_id": cul_m["id"]}, c_murder, lc0, cfg_base)
    CT.append_court_turn(
        st7_mem, r7_pe,
        [{"speaker_role": "clerk", "speaker_name": "刑房书办", "text": "书办套话。"},
         {"speaker_role": "defendant", "speaker_name": cul_m["name"], "text": "被告真实慌张反应绝不丢弃。"}],
    )
    hist_ct = CT._recent_court_exchanges(st7_mem["court"], 8)
    check(any("被告真实慌张反应" in (h.get("reply") or "") for h in hist_ct),
          "第7轮：公堂历史完整保留同轮全部气泡（修复 replies[0] 截断 bug）")

    # 7.5 自由判刑双模式 + lynching 允许死刑 + overreach / undue_leniency
    c_lynch = copy.deepcopy(c_murder)
    c_lynch["case"]["crime_type"] = "lynching"
    c_lynch["case"]["crime_zh"] = "私刑（宗族公议）"
    c_lynch["case"]["fatal"] = True
    c_lynch["case"]["harm_level"] = "corpse"
    check("capital" in CG._allowed_verdict_tiers(c_lynch),
          "第7轮：lynching 私刑致死案已纳入极刑资格")
    sc_l = CG.build_sentencing_config(c_lynch)
    check("structured" in sc_l["modes"] and "custom" in sc_l["modes"] and any(f["id"] == "death" and not f["extra_legal"] for f in sc_l["forms"]),
          "第7轮：build_sentencing_config 下发双模式且私刑致死死刑标合律")

    st7_v = copy.deepcopy(st7_mem)
    while st7_v["court"]["turns_done"] < CT.early_verdict_turn(st7_v["court"], cfg_base):
        st7_v, r_adv = CT.step_trial(st7_v, {"action_id": "t_question_defendant", "topic": "财物去向"}, c_lynch, lc0, cfg_base)
        assert r_adv["ok"], f"adv failed: {r_adv}"
    st7_v1, oc_struct = CT.adjudicate_session(
        st7_v, c_lynch, lc0,
        {"accused_id": cul_m["id"], "guilty": True, "sentence_mode": "structured",
         "sentence_form": "death", "death_method": "斩决", "extra_fine_months": 6, "reasons": ["依律常例"]},
        cfg=cfg_base,
    )
    check(oc_struct["ok"] and "斩决" in oc_struct["declared_sentence"] and "罚金" in oc_struct["declared_sentence"]
          and oc_struct["verdict_tier"] == "capital" and "overreach_sentence" not in oc_struct["evaluation"]["flags"],
          "第7轮：结构化自由组合支持私刑致死判斩决并处罚金")

    st7_v2, oc_custom = CT.adjudicate_session(
        st7_v, c_lynch, lc0,
        {"accused_id": cul_m["id"], "guilty": True, "sentence_mode": "custom",
         "custom_sentence": "判处刺配伊犁永充苦差，家产酌情赔付苦主。", "custom_severity": 80, "reasons": ["依律常例"]},
        cfg=cfg_base,
    )
    check(oc_custom["ok"] and "伊犁" in oc_custom["declared_sentence"] and oc_custom["sentence_mode"] == "custom"
          and oc_custom["evaluation"]["breakdown"]["sentence"] == 15,
          "第7轮：手写自由判词原样写入堂谕并按严厉度给满分")

    c_theft = copy.deepcopy(c_murder)
    c_theft["case"]["crime_type"] = "theft"
    c_theft["case"]["fatal"] = False
    c_theft["case"]["harm_level"] = "none"
    cul_t = next(s for s in c_theft["people"]["suspects"] if s.get("is_culprit"))
    st7_tv = CR.init_recon_state(c_theft, lc0, cfg_base)
    st7_tv, _ = CT.init_court_state(st7_tv, c_theft, lc0, cul_t["id"], cfg_base)
    while st7_tv["court"]["turns_done"] < CT.early_verdict_turn(st7_tv["court"], cfg_base):
        st7_tv, r_adv2 = CT.step_trial(st7_tv, {"action_id": "t_question_defendant", "topic": "财物去向"}, c_theft, lc0, cfg_base)
        assert r_adv2["ok"], f"adv2 failed: {r_adv2}"
    _, oc_over = CT.adjudicate_session(
        st7_tv, c_theft, lc0,
        {"accused_id": cul_t["id"], "guilty": True, "sentence_mode": "structured",
         "sentence_form": "death", "death_method": "绞刑", "reasons": ["依律常例"]},
        cfg=cfg_base,
    )
    check("overreach_sentence" in oc_over["evaluation"]["flags"] and oc_over["sentence_deviation"] == "越制酷刑"
          and oc_over["evaluation"]["breakdown"]["conduct"] <= 3,
          "第7轮：非致命轻罪强判死刑触发越制酷刑标记并扣操守分")

    check((_fsize(JLOG), _fsize(PLOG)) == SIZES0, "全程真实 journal.log 与 prompts.log 零字节增长")
    return all(ok for ok, _ in CHECKS)


if __name__ == "__main__":
    ok = run_all()
    print(f"\nTEST_CRIME_GAME_V2 {'ALL PASS' if ok else 'FAILED'} ({sum(1 for k, _ in CHECKS if k)}/{len(CHECKS)})")
    sys.exit(0 if ok else 1)
