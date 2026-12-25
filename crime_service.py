#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""互动侦审小游戏会话服务层 (crime_service.py)
=====================================================
为 movie_server 与离线测试共用：
- 外层按会话文件路径加锁（串行化同案并发写），内层 _LLM_LOCK 仅包裹模型调用；
- 先幂等去重（turn_request_id，保留最近 64 个），再做 session_id 与 seq CAS（冲突 409）；
- 客户端提交的 action_id / target_id / free_text 之外的真值字段一律忽略，会话真值只取磁盘卷宗。
"""

import copy
import os
import threading

import crime_game as CG
import crime_llm as CL
import crime_rooms as CR
import crime_trial as CT
import journal
import journal_save as JS

_LLM_LOCK = threading.Lock()
_LOCKS_GUARD = threading.Lock()
_SESSION_LOCKS = {}


def _session_lock(base_dir, year, case_id):
    key = os.path.normcase(os.path.abspath(CG._session_path(base_dir, year, case_id)))
    with _LOCKS_GUARD:
        lk = _SESSION_LOCKS.get(key)
        if lk is None:
            lk = threading.Lock()
            _SESSION_LOCKS[key] = lk
        return lk


def _resolve_folder(jdir, folder):
    f = str(folder or "").strip()
    if not f or "/" in f or "\\" in f or ".." in f:
        return None, None
    base = os.path.join(jdir, f)
    if not os.path.isdir(base):
        return None, None
    return f, base


def _find_case(bundle, case_id=None):
    cases = (bundle or {}).get("cases") or []
    if not cases:
        return None
    cid = str(case_id or "").strip()
    if cid:
        for c in cases:
            if c.get("case_id") == cid:
                return copy.deepcopy(c)
        return None
    return copy.deepcopy(cases[0])


def _get_case_from_bundle(base_dir, year, case_id, cfg):
    bundle = JS.load_crime_case_bundle(base_dir, year)
    if not bundle or not bundle.get("cases"):
        raise FileNotFoundError(f"未找到 {year} 年侦审卷宗包（data/crime_case_{year}.json）")
    case = _find_case(bundle, case_id)
    if case is None:
        raise ValueError(f"卷宗包中无该案件: {case_id}")
    return CG.ensure_case_law_context(case, base_dir=base_dir, year=year, cfg=cfg)


def get_state(jdir, folder, year, case_id=None, cfg=None):
    cfg = cfg or journal.load_config()
    folder, base = _resolve_folder(jdir, folder)
    if not folder:
        return 400, {"ok": False, "error": "缺少有效的 folder 参数"}
    bundle = JS.load_crime_case_bundle(base, int(year))
    compiled = None
    stale_bundle = False
    if bundle:
        raw_cases = bundle.get("cases") or []
        stale_bundle = any(not (c.get("law_context") or {}).get("active_laws") for c in raw_cases)
        enriched = copy.deepcopy(bundle)
        for c in enriched["cases"]:
            CG.ensure_case_law_context(c, base_dir=base, year=int(year), cfg=cfg)
        try:
            compiled = CG.compile_bundle(enriched, cfg=cfg)
        except Exception:
            compiled = None
    sess = None
    cid = str(case_id or "").strip()
    if cid:
        loaded = CG.load_crime_session(base, int(year), cid)
        if loaded:
            sess = CG.public_session(loaded, cfg=cfg)
    records = CG.publicize_records(CG.load_game_records(base, int(year)))
    return 200, {
        "ok": True,
        "folder": folder,
        "year": int(year),
        "bundle": compiled,
        "stale_bundle": stale_bundle,
        "records": records,
        "session": sess,
        "protocol": 2,
    }


def _load_and_check(sess_holder_base, year, case_id, body, require_existing=True):
    sess = CG.load_crime_session(sess_holder_base, year, case_id)
    if sess is None:
        if require_existing:
            return None, (404, {"ok": False, "error": "尚未开启本局会话，请先开始侦讯"})
        return None, None
    return sess, None


def _check_identity(sess, body):
    sid = str(body.get("session_id") or "").strip()
    if sid and sid != sess.get("session_id"):
        return 409, {"ok": False, "error": "会话标识不符（本局已在别处重开）", "session": None}
    return None


def _check_cas(sess, body):
    seq = body.get("seq")
    if seq is None or seq == "":
        return None
    try:
        want = int(seq)
    except (TypeError, ValueError):
        return 400, {"ok": False, "error": "seq 参数须为整数"}
    cur = int((sess.get("state") or {}).get("seq") or 0)
    if want != cur:
        return 409, {"ok": False, "error": f"回合序号不一致（当前 {cur}，提交 {want}），已返回最新进度", "seq_conflict": True}
    return None


def _attach_session_err(sess, cfg, code, err):
    out = dict(err)
    out["ok"] = False
    out["session"] = CG.public_session(sess, cfg=cfg)
    return code, out


def _trim_llm_cache(sess, limit=24):
    cache = sess.setdefault("llm_cache", {})
    keys = sorted(cache.keys(), key=lambda x: int(x) if str(x).isdigit() else -1)
    while len(keys) > limit:
        old = keys.pop(0)
        cache.pop(old, None)


def _run_mutation(jdir, folder, year, body, cfg, fn):
    cfg = cfg or journal.load_config()
    folder, base = _resolve_folder(jdir, folder)
    if not folder:
        return 400, {"ok": False, "error": "缺少有效的 folder 参数"}
    year = int(year)
    cid = str(body.get("case_id") or "").strip()
    if not cid:
        return 400, {"ok": False, "error": "缺少 case_id"}
    with _session_lock(base, year, cid):
        sess = CG.load_crime_session(base, year, cid)
        if sess is None:
            return 404, {"ok": False, "error": "尚未开启本局会话，请先开始侦讯"}
        chk = _check_identity(sess, body)
        if chk:
            return _attach_session_err(sess, cfg, chk[0], chk[1])
        rid = body.get("turn_request_id")
        if CG.is_duplicate_request(sess, rid):
            out = {"ok": True, "duplicate": True, "session": CG.public_session(sess, cfg=cfg)}
            return 200, out
        chk = _check_cas(sess, body)
        if chk:
            return _attach_session_err(sess, cfg, chk[0], chk[1])

        st = sess["state"]
        new_st = copy.deepcopy(st)
        sess["state"] = new_st

        code, err, extra = fn(sess, cfg)
        if code != 200:
            sess["state"] = st
            return _attach_session_err(sess, cfg, code, err or {"error": "操作未完成"})

        CG.remember_request(sess, rid)
        CG.save_crime_session(base, year, sess)
        out = dict(extra or {})
        out["ok"] = True
        out["session"] = CG.public_session(sess, cfg=cfg)
        return 200, out


def session_start(jdir, folder, year, body, cfg=None):
    cfg = cfg or journal.load_config()
    folder, base = _resolve_folder(jdir, folder)
    if not folder:
        return 400, {"ok": False, "error": "缺少有效的 folder 参数"}
    year = int(year)
    cid = str(body.get("case_id") or "").strip()
    with _session_lock(base, year, cid):
        existing = CG.load_crime_session(base, year, cid) if cid else None
        force_new = bool(body.get("force_new"))
        if existing and not force_new:
            return 200, {
                "ok": True, "resumed": True,
                "session": CG.public_session(existing, cfg=cfg),
                "records": CG.publicize_records(CG.load_game_records(base, year)),
            }
        try:
            case = _get_case_from_bundle(base, year, cid or None, cfg)
        except FileNotFoundError as e:
            return 404, {"ok": False, "error": str(e)}
        except ValueError as e:
            return 400, {"ok": False, "error": str(e)}
        cid = case.get("case_id")
        lc = copy.deepcopy(case.get("law_context") or CG.load_law_context(base, year, case, cfg))
        sess = CG.create_crime_session(case, lc, base, year, folder, cfg=cfg)
        if body.get("turn_request_id") is not None:
            CG.remember_request(sess, body.get("turn_request_id"))
        CG.save_crime_session(base, year, sess)
        return 200, {
            "ok": True, "resumed": False,
            "session": CG.public_session(sess, cfg=cfg),
            "records": CG.publicize_records(CG.load_game_records(base, year)),
        }


def do_move(jdir, folder, year, body, cfg=None):
    room_id = str(body.get("room_id") or "").strip()

    def _fn(sess, c):
        st = sess["state"]
        if st.get("phase") != "recon":
            return 400, {"error": "当前已不在侦察阶段，无法换房"}, None
        new_st, r = CR.move_room(st, room_id, sess["case_dict"], sess["law_context"], c)
        if not r.get("ok"):
            return 400, {"error": r.get("error") or "换房失败"}, None
        sess["state"] = new_st
        return 200, None, {"move": r}

    return _run_mutation(jdir, folder, year, body, cfg, _fn)


def do_step(jdir, folder, year, body, cfg=None):
    req = {k: body.get(k) for k in ("action_id", "target_id", "evidence_id", "evidence_id2", "topic", "tone", "torture_method", "free_text") if body.get(k) is not None}

    def _fn(sess, c):
        st = sess["state"]
        if st.get("phase") != "recon":
            return 400, {"error": "当前不在侦察阶段"}, None
        new_st, res = CR.step_recon(st, req, sess["case_dict"], sess["law_context"], c)
        if not res.get("ok"):
            return 400, {"error": res.get("error") or "行动未能执行"}, None
        with _LLM_LOCK:
            out = CL.generate_recon_dialogue(res, state=new_st, case_dict=sess["case_dict"], cfg=c)
        turn = CR.append_recon_turn(new_st, res, out["replies"], out["mood"], out["fallback"], ts=CG._now_str())
        turn["turn_seq"] = int(new_st["seq"])
        turn["mode"] = out.get("mode") or ""
        sess["state"] = new_st
        cache = sess.setdefault("llm_cache", {})
        cache[str(turn["turn_seq"])] = {"kind": "recon", "index": len(new_st["investigation_turns"]) - 1, "res": res}
        _trim_llm_cache(sess)
        pub_turn = next((t for t in (CR.public_recon_state(new_st, sess["case_dict"], sess["law_context"], c)["investigation_turns"]) if t.get("turn_seq") == turn["turn_seq"]), None)
        return 200, None, {"last_turn": pub_turn or turn, "llm_mode": out.get("mode"), "fallback": bool(out["fallback"])}

    return _run_mutation(jdir, folder, year, body, cfg, _fn)


def do_arrest(jdir, folder, year, body, cfg=None):
    raw_aid = body.get("arrest_id")
    arrest_id = str(raw_aid or "unsolved").strip() or "unsolved"
    if arrest_id in ("none", "null", "None"):
        arrest_id = "unsolved"

    def _fn(sess, c):
        st = sess["state"]
        if st.get("phase") == "trial" and st.get("arrest_id") == arrest_id:
            return 200, None, {"arrest_id": arrest_id}
        if st.get("phase") != "recon":
            return 400, {"error": "当前阶段不可重复缉拿"}, None
        new_st, r = CT.init_court_state(st, sess["case_dict"], sess["law_context"], arrest_id, c)
        if not r.get("ok"):
            return 400, {"error": r.get("error") or "缉拿未能执行"}, None
        sess["state"] = new_st
        return 200, None, {"arrest_id": arrest_id}

    return _run_mutation(jdir, folder, year, body, cfg, _fn)


def do_trial_step(jdir, folder, year, body, cfg=None):
    req = {k: body.get(k) for k in ("action_id", "evidence_id", "target_id", "topic", "free_text", "open_court", "mode", "ruling") if body.get(k) is not None}

    def _fn(sess, c):
        st = sess["state"]
        if st.get("phase") != "trial":
            return 400, {"error": "尚未开庭或已宣判"}, None
        new_st, res = CT.step_trial(st, req, sess["case_dict"], sess["law_context"], c)
        if not res.get("ok"):
            return 400, {"error": res.get("error") or "庭审行动未能执行"}, None
        with _LLM_LOCK:
            out = CL.generate_trial_dialogue(res, state=new_st, case_dict=sess["case_dict"], cfg=c)
        turn = CT.append_court_turn(new_st, res, out["replies"], out["fallback"], ts=CG._now_str())
        proof_now, _pl = CT.compute_proof(new_st, new_st["court"], c)
        turn["proof_after"] = proof_now
        turn["mood"] = out.get("mood") or turn.get("mood")
        turn["turn_seq"] = int(new_st["seq"])
        turn["mode"] = out.get("mode") or ""
        sess["state"] = new_st
        cache = sess.setdefault("llm_cache", {})
        cache[str(turn["turn_seq"])] = {"kind": "trial", "index": len(new_st["court"]["court_turns"]) - 1, "res": res}
        _trim_llm_cache(sess)
        return 200, None, {"last_turn": CT.public_court_turn(turn), "llm_mode": out.get("mode"), "fallback": bool(out["fallback"])}

    return _run_mutation(jdir, folder, year, body, cfg, _fn)


def do_retry_line(jdir, folder, year, body, cfg=None):
    turn_seq = body.get("turn_seq")

    def _fn(sess, c):
        cache = sess.get("llm_cache") or {}
        key = str(turn_seq or "").strip()
        entry = cache.get(key)
        if entry is None and not key and cache:
            key = sorted(cache.keys(), key=lambda x: int(x) if str(x).isdigit() else -1)[-1]
            entry = cache.get(key)
        if entry is None:
            return 400, {"error": "未找到该段问答的原记录，无法重说"}, None
        st = copy.deepcopy(sess["state"])
        res = copy.deepcopy(entry.get("res") or {})
        kind = entry.get("kind")
        if kind == "recon":
            turns = st.get("investigation_turns") or []
            idx = int(entry.get("index") or 0)
            if idx < 0 or idx >= len(turns):
                return 400, {"error": "该段笔录已超出范围"}, None
            with _LLM_LOCK:
                out = CL.generate_recon_dialogue(res, state=st, case_dict=sess["case_dict"], cfg=c, force=True)
            turns[idx]["replies"] = [
                {"speaker_name": r.get("speaker_name") or turns[idx].get("speaker_name") or "当事人", "text": r.get("text") or ""}
                for r in (out.get("replies") or [])
            ]
            turns[idx]["mood"] = out.get("mood") or turns[idx].get("mood")
            turns[idx]["fallback"] = bool(out.get("fallback"))
            turns[idx]["mode"] = out.get("mode") or ""
            st["seq"] = int(st.get("seq") or 0) + 1
        else:
            turns = ((st.get("court") or {}).get("court_turns")) or []
            idx = int(entry.get("index") or 0)
            if idx < 0 or idx >= len(turns):
                return 400, {"error": "该段堂录已超出范围"}, None
            with _LLM_LOCK:
                out = CL.generate_trial_dialogue(res, state=st, case_dict=sess["case_dict"], cfg=c, force=True)
            turns[idx]["replies"] = [
                {"speaker_role": r.get("speaker_role"), "speaker_name": r.get("speaker_name"), "text": r.get("text")}
                for r in (out.get("replies") or [])
            ]
            turns[idx]["mood"] = out.get("mood") or turns[idx].get("mood")
            turns[idx]["fallback"] = bool(out.get("fallback"))
            turns[idx]["mode"] = out.get("mode") or ""
            st["seq"] = int(st.get("seq") or 0) + 1
        sess["state"] = st
        return 200, None, {"retried_turn_seq": int(key) if key.isdigit() else key, "replies": turns[idx]["replies"]}

    return _run_mutation(jdir, folder, year, body, cfg, _fn)


def do_verdict(jdir, folder, year, body, cfg=None):
    _v_keys = (
        "accused_id", "guilty", "tier", "step", "severity", "reasons", "riders",
        "sentence_mode", "sentence_form", "sentence_amount", "sentence_life",
        "death_method", "extra_fine_months", "custom_sentence", "custom_severity",
    )
    verdict_payload = body.get("verdict") if isinstance(body.get("verdict"), dict) else {
        k: body[k] for k in _v_keys if k in body
    }
    verdict_payload = {k: v for k, v in verdict_payload.items() if not str(k).startswith("_")}

    def _fn(sess, c):
        st = sess["state"]
        if st.get("phase") == "verdict":
            cur = st.get("outcome") or {}
            return 200, None, {"outcome": CG._public_outcome_v2(cur, reveal=True), "already": True}
        if st.get("phase") == "recon":
            raw_acc = verdict_payload.get("accused_id")
            if raw_acc not in (None, "", "unsolved", "none"):
                return 400, {"error": "请先缉拿嫌疑人开庭，或选择存疑悬案收束"}, None
            st_init, r = CT.init_court_state(st, sess["case_dict"], sess["law_context"], "unsolved", c)
            if not r.get("ok"):
                return 400, {"error": r.get("error") or "开庭失败"}, None
            st = st_init
        new_st, outcome = CT.adjudicate_session(st, sess["case_dict"], sess["law_context"], verdict_payload, c)
        if not outcome.get("ok"):
            return 400, {"error": outcome.get("error") or "尚不满足落槌条件"}, None
        sess["state"] = new_st
        return 200, None, {"outcome": CG._public_outcome_v2(outcome, reveal=True)}

    return _run_mutation(jdir, folder, year, body, cfg, _fn)


def do_generate(jdir, folder, year, body, cfg=None):
    cfg = cfg or journal.load_config()
    folder, base = _resolve_folder(jdir, folder)
    if not folder:
        return 400, {"ok": False, "error": "缺少有效的 folder 参数"}
    year = int(year)
    cid = str(body.get("case_id") or "").strip()
    if not cid:
        return 400, {"ok": False, "error": "缺少 case_id"}
    with _session_lock(base, year, cid):
        sess = CG.load_crime_session(base, year, cid)
        if sess is None:
            return 404, {"ok": False, "error": "尚未开启本局会话"}
        chk = _check_identity(sess, body)
        if chk:
            return _attach_session_err(sess, cfg, chk[0], chk[1])
        chk = _check_cas(sess, body)
        if chk:
            return _attach_session_err(sess, cfg, chk[0], chk[1])
        rid = body.get("turn_request_id")
        already_final = isinstance(sess.get("result"), dict) and bool(sess.get("article_md"))
        if (already_final and not body.get("force_new_article")) or (CG.is_duplicate_request(sess, rid) and already_final):
            rec = sess["result"]
            return 200, {
                "ok": True, "already": True,
                "record": CG.public_record(rec),
                "records": CG.publicize_records(CG.load_game_records(base, year)),
                "article_md": sess.get("article_md") or rec.get("article_md") or "",
                "article_html": _md_html_safe(sess.get("article_md") or rec.get("article_md") or ""),
                "session": CG.public_session(sess, cfg=cfg),
            }
        try:
            res = CG.finalize_crime_session(sess, base, folder, cfg=cfg, rebuild_html=True)
        except ValueError as e:
            return 400, {"ok": False, "error": str(e)}
        CG.remember_request(sess, rid)
        CG.save_crime_session(base, year, sess)
        resp = {
            "ok": True,
            "record": res["record"],
            "records": res["records"],
            "article_md": res["article_md"],
            "article_html": res.get("article_html") or _md_html_safe(res["article_md"]),
            "session": CG.public_session(sess, cfg=cfg),
        }
        if res.get("warning"):
            resp["warning"] = res["warning"]
        return 200, resp


def _md_html_safe(md):
    try:
        import htmlview
        return htmlview.md_to_html(md or "")
    except Exception:
        return ""


def do_reset(jdir, folder, year, body, cfg=None):
    cfg = cfg or journal.load_config()
    folder, base = _resolve_folder(jdir, folder)
    if not folder:
        return 400, {"ok": False, "error": "缺少有效的 folder 参数"}
    cid = str(body.get("case_id") or "").strip()
    if not cid:
        return 400, {"ok": False, "error": "缺少 case_id"}
    year = int(year)
    with _session_lock(base, year, cid):
        removed = CG.reset_crime_session_and_article(base, folder, year, cid, cfg=cfg, rebuild_html=True)
        recs = CG.publicize_records(CG.load_game_records(base, year))
    return 200, {"ok": True, "removed": removed, "records": recs}


def do_assistant(jdir, folder, year, body, cfg=None):
    """0 AP 贴身师爷问诊：suspects / next_step / combine（0 API 秒回）或 ask（轻量 LLM，无真值）。"""
    mode = str(body.get("mode") or "next_step").strip()
    question = str(body.get("question") or "").strip()

    def _fn(sess, c):
        st = sess["state"]
        case_dict = sess["case_dict"]
        lc = sess["law_context"]
        mode_labels = {
            "suspects": "梳理嫌疑人",
            "next_step": "下一步查啥",
            "combine": "证物组合提示",
            "ask": "自由请教",
        }
        if mode in ("suspects", "next_step", "combine"):
            reply_txt = CR.assistant_quick_advice(st, case_dict, lc, mode=mode, cfg=c)
            q_label = question or mode_labels[mode]
            turn = CR.append_assistant_turn(st, q_label, reply_txt, mode_label=mode_labels[mode], ts=CG._now_str())
            return 200, None, {"assistant_turn": turn, "llm_mode": "program", "fallback": False}
        if not question:
            return 400, {"error": "请写下你想向师爷请教的问题"}, None
        ctx = CR.build_assistant_llm_context(st, case_dict, lc, question)
        fb = CR.assistant_quick_advice(st, case_dict, lc, mode="next_step", cfg=c)
        with _LLM_LOCK:
            out = CL.generate_assistant_reply(ctx, fallback_text=fb, cfg=c)
        turn = CR.append_assistant_turn(st, question, out["reply"], mode_label="自由请教", ts=CG._now_str())
        return 200, None, {"assistant_turn": turn, "llm_mode": out.get("mode"), "fallback": bool(out.get("fallback"))}

    return _run_mutation(jdir, folder, year, body, cfg, _fn)
