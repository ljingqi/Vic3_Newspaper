/* 罪案与法网 · 互动侦审小游戏前端 (assets/crime_game.js)
 * 支持：
 * 1. 纯离线（file://）游玩两幕侦审（捕头侦办 → 主审公堂 → 真相与评价）；
 * 2. 同一年多案池（默认 5 桩各不相同的案件），按模板与难度呈现不同行动组；
 * 3. 前端镜像诡计反制与线索变体规则，显示证据可靠性、独立实证进度与控辩冲突；
 * 4. 连接本地服务（127.0.0.1:18360）后按杂志原管线生成 5 板块特稿并刷新阅读页。
 */
(function () {
  "use strict";

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  function decodeTruth(b64) {
    try {
      const bin = atob(b64 || "");
      const bytes = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
      return JSON.parse(new TextDecoder("utf-8").decode(bytes));
    } catch (e) {
      return {};
    }
  }

  const TIER_ZH = {
    lenient: "从轻处置",
    standard: "常规刑罚",
    harsh: "从重严惩",
    capital: "极刑（死刑）",
  };

  const TIER_ORDER = { lenient: 0, standard: 1, harsh: 2, capital: 3 };

  const SOLVE_ZH = {
    convicted: "破案定罪",
    acquitted: "无罪开释",
    unsolved: "悬案收束",
  };

  const FLAG_ZH = {
    torture_used: "曾用刑讯（口供须与独立实证互证）",
    wrongful_conviction: "误拿无辜并定罪（错判）",
    insufficient_evidence: "独立实证未达门槛",
    trick_misled: "受嫌疑人诡计误导",
  };

  const FIXED_PROBE = {
    forensics: true,
    re_inspect: true,
    interview_witness: true,
    protect_witness: true,
    trace_tip: true,
    audit_yamen: true,
    check_railway: true,
  };

  function actionIdOf(item) {
    if (typeof item === "string") return item;
    if (item && typeof item === "object") {
      return String(item.action_id || item.id || "");
    }
    return "";
  }

  function actionIds(actions) {
    return (actions || []).map(actionIdOf).filter(Boolean);
  }

  function actionMapOf(c) {
    const map = {};
    ((c && c.actions) || []).forEach(function (a) { map[a.id] = a; });
    return map;
  }

  function actionCost(tm, aid) {
    const a = tm[aid];
    if (a) return Number(a.cost || 0);
    return aid === "inspect_scene" ? 0 : 1;
  }

  function silenceTimely(c, actions) {
    const tm = actionMapOf(c);
    let spent = 0;
    const list = actionIds(actions);
    for (let i = 0; i < list.length; i++) {
      if (list[i] === "protect_witness") return spent < 2;
      spent += actionCost(tm, list[i]);
    }
    return false;
  }

  function isProbeSource(c, aid) {
    if (!aid || aid === "inspect_scene") return false;
    const a = actionMapOf(c)[aid];
    if (!a) return false;
    return a.group_id === "scene" || a.group_id === "witness" || a.group_id === "special";
  }

  function counterRuleMet(c, actions, kind, culpritId, frameDecoy, hasForensics, hasRailway) {
    if (kind === "none") return true;
    const acts = {};
    actionIds(actions).forEach(function (a) { acts[a] = true; });
    if (kind === "evidence") return hasForensics ? Boolean(acts.forensics) : Boolean(acts.re_inspect);
    if (kind === "audit") return Boolean(acts.audit_yamen);
    if (kind === "tip") {
      if (acts.trace_tip) return true;
      return Boolean(frameDecoy
        && acts["canvass:" + frameDecoy]
        && acts["alibi:" + frameDecoy]);
    }
    if (kind === "disguise") {
      return Boolean(culpritId && acts.interview_witness && acts["canvass:" + culpritId]);
    }
    if (kind === "bells_alibi") {
      return Boolean(culpritId && acts["alibi:" + culpritId] && acts["canvass:" + culpritId]);
    }
    if (kind === "train_alibi") {
      return Boolean(culpritId && acts["alibi:" + culpritId]
        && acts.check_railway && hasRailway);
    }
    if (kind === "silence_witness") return silenceTimely(c, actions);
    const evAct = hasForensics ? "forensics" : "re_inspect";
    if (acts[evAct]) return true;
    return Boolean(culpritId && acts["canvass:" + culpritId] && acts["alibi:" + culpritId]);
  }

  function counterActionsForKind(c, actions, kind, culpritId, frameDecoy,
                                 hasForensics, hasRailway) {
    const acts = {};
    actionIds(actions).forEach(function (a) { acts[a] = true; });
    if (kind === "evidence") {
      const a = hasForensics ? "forensics" : "re_inspect";
      return acts[a] ? [a] : [];
    }
    if (kind === "audit") return acts.audit_yamen ? ["audit_yamen"] : [];
    if (kind === "tip") {
      if (acts.trace_tip) return ["trace_tip"];
      if (frameDecoy && acts["canvass:" + frameDecoy] && acts["alibi:" + frameDecoy]) {
        return ["canvass:" + frameDecoy, "alibi:" + frameDecoy];
      }
      return [];
    }
    if (kind === "disguise") {
      const need = ["interview_witness"];
      if (culpritId) need.push("canvass:" + culpritId);
      return need.every(function (a) { return acts[a]; }) ? need : [];
    }
    if (kind === "bells_alibi") {
      if (!culpritId) return [];
      const need = ["alibi:" + culpritId, "canvass:" + culpritId];
      return need.every(function (a) { return acts[a]; }) ? need : [];
    }
    if (kind === "train_alibi") {
      if (!culpritId || !hasRailway) return [];
      const need = ["alibi:" + culpritId, "check_railway"];
      return need.every(function (a) { return acts[a]; }) ? need : [];
    }
    if (kind === "silence_witness") {
      return silenceTimely(c, actions) ? ["protect_witness"] : [];
    }
    const evAct = hasForensics ? "forensics" : "re_inspect";
    if (acts[evAct]) return [evAct];
    if (culpritId) {
      const need = ["canvass:" + culpritId, "alibi:" + culpritId];
      if (need.every(function (a) { return acts[a]; })) return need;
    }
    return [];
  }

  function trickEval(c, actions) {
    const truth = decodeTruth(c && c.truth_b64) || {};
    const pf = (c && c.public_facts) || {};
    let active = false;
    if (truth.trick_active === true) active = true;
    else if (truth.trick_active === undefined && truth.trick_key && truth.trick_key !== "none") active = true;
    let kind = active ? (truth.trick_kind || "generic") : "none";
    if (kind === "none") active = false;
    const culpritId = truth.culprit_id || null;
    const frameDecoy = truth.frame_decoy_id || null;
    const hasForensics = Boolean(pf.forensics);
    const hasRailway = Boolean(pf.has_railway);
    const list = actionIds(actions);
    const countered = active
      ? counterRuleMet(c, list, kind, culpritId, frameDecoy, hasForensics, hasRailway)
      : true;
    let failedStep = null;
    let counteredBy = [];
    if (active && countered) {
      for (let i = 1; i <= list.length; i++) {
        if (counterRuleMet(c, list.slice(0, i), kind, culpritId,
                           frameDecoy, hasForensics, hasRailway)) {
          failedStep = i;
          break;
        }
      }
      counteredBy = counterActionsForKind(c, list, kind, culpritId,
                                         frameDecoy, hasForensics, hasRailway);
    }
    return {
      trick: active ? {
        key: truth.trick_key || null,
        name: truth.trick_name || truth.trick_key || "隐情",
        kind: kind,
      } : null,
      key: active ? (truth.trick_key || null) : null,
      name: active ? (truth.trick_name || truth.trick_key || "隐情") : null,
      kind: kind,
      active: active,
      countered: Boolean(countered),
      countered_by: counteredBy,
      failed_step: failedStep,
      has_anonymous_letter: kind === "tip",
      has_first_witness: false,
    };
  }

  function clueViewFor(c, aid, prefixActions) {
    const cl = (c.clues || {})[aid];
    if (!cl) return null;
    const prefix = actionIds(prefixActions);
    let before = prefix.slice();
    if (before.length && before[before.length - 1] === aid) before = before.slice(0, -1);
    const te = trickEval(c, prefix);
    const countered = Boolean(te.active && te.countered);
    let crossed = false;
    if (aid.indexOf("canvass:") === 0) {
      crossed = before.some(function (a) { return isProbeSource(c, a); });
    } else if (aid.indexOf("alibi:") === 0) {
      const sid = aid.split(":")[1];
      crossed = before.indexOf("canvass:" + sid) >= 0
        || before.some(function (a) { return isProbeSource(c, a); });
    }
    const vkey = crossed
      ? (countered ? "crossed_countered" : "crossed")
      : (countered ? "countered" : "default");
    const variants = cl.variants || {};
    const v = variants[vkey] || variants.default || {
      text: cl.text || "",
      status: cl.status || "",
    };
    const isCounterStep = Boolean(countered && te.countered_by.indexOf(aid) >= 0);
    return {
      title: cl.title || aid,
      tag: cl.tag || "线索",
      status: v.status || cl.status || "",
      text: v.text || cl.text || "",
      summary: cl.summary || v.text || cl.text || "",
      variant: vkey,
      countered: countered,
      crossed: crossed,
      counterStep: isCounterStep,
    };
  }

  function allClueViews(c, actions) {
    const ids = actionIds(actions);
    const out = [];
    for (let i = 0; i < ids.length; i++) {
      const v = clueViewFor(c, ids[i], ids.slice(0, i + 1));
      if (!v) continue;
      const a = actionMapOf(c)[ids[i]] || { id: ids[i], label: ids[i], cost: 0 };
      out.push({
        seq: i + 1,
        action_id: ids[i],
        action: a.label || ids[i],
        group: a.group || "",
        cost: a.cost || 0,
        clue: v,
      });
    }
    return out;
  }

  function jobGroupOf(c, s) {
    const pf = c.public_facts || {};
    const map = pf.job_groups || {};
    return map[s && s.job_zh] || "普通行当";
  }

  function suspectMatchesWitness(c, s, culprit) {
    if (!s || !culprit) return false;
    if (s.id === culprit.id) return true;
    const scul = s.culture_zh || "";
    const ccul = culprit.culture_zh || "";
    if (scul && ccul && scul !== ccul) return false;
    const cg = jobGroupOf(c, culprit);
    const sg = jobGroupOf(c, s);
    if (cg !== "普通行当" && sg !== cg) return false;
    const scls = s.class_key || "";
    const ccls = culprit.class_key || "";
    if (scls && ccls && scls !== ccls) return false;
    return true;
  }

  function categoryFromText(text) {
    const t = text || "";
    const m = /归入「([^」]+)」/.exec(t);
    if (m) return m[1];
    const m2 = /货类「([^」]+)」/.exec(t);
    if (m2) return m2[1];
    const m3 = /与「([^」]+)」相关物证/.exec(t);
    if (m3) return m3[1];
    return "";
  }

  function goodsCategoryOfText(text, pf) {
    const t = text || "";
    const map = (pf && pf.goods_categories) || {};
    const m = /平日惯购([^。]+)。/.exec(t);
    if (m && map[m[1]]) return map[m[1]];
    const m2 = /与「([^」]+)」相关/.exec(t);
    if (m2 && map[m2[1]]) return map[m2[1]];
    const keys = Object.keys(map).sort(function (a, b) { return b.length - a.length; });
    for (let i = 0; i < keys.length; i++) {
      if (keys[i] && t.indexOf(keys[i]) >= 0) return map[keys[i]];
    }
    return "";
  }

  function supportDetails(c, actions, accusedId) {
    const ids = actionIds(actions);
    const acts = {};
    ids.forEach(function (a) { acts[a] = true; });
    const te = trickEval(c, ids);
    const pf = c.public_facts || {};
    const truth = decodeTruth(c.truth_b64) || {};
    const culpritId = truth.culprit_id || null;
    const suspects = c.suspects || [];
    let culpritSuspect = null;
    suspects.forEach(function (s) { if (s.id === culpritId) culpritSuspect = s; });
    const hasForensics = Boolean(pf.forensics);
    const evAct = hasForensics ? "forensics" : "re_inspect";
    const witnessPolluted = te.kind === "silence_witness" && !te.countered;
    const witnessOk = (Boolean(acts.interview_witness) || Boolean(acts.protect_witness))
      && !witnessPolluted;
    const extraIds = [];
    ids.forEach(function (aid) {
      const a = actionMapOf(c)[aid];
      if (!a) return;
      if (a.group_id === "scene" || a.group_id === "witness" || a.group_id === "special") {
        if (!FIXED_PROBE[aid] && aid !== "inspect_scene") extraIds.push(aid);
      }
    });
    const templateOk = extraIds.some(function (aid) { return aid !== "protect_family"; })
      && !(te.kind === "evidence" && !te.countered);
    const materialOk = (Boolean(acts[evAct]) || templateOk)
      && !(te.kind === "evidence" && !te.countered);

    const viewAt = function (aid) {
      if (!aid) return null;
      const idx = ids.indexOf(aid);
      if (idx < 0) return null;
      return clueViewFor(c, aid, ids.slice(0, idx + 1));
    };

    // 案发物类：有实质进展时由已获物证书证线索给出，否则从预编译现场记录读取
    let cCat = "";
    const catSources = [];
    if (acts.inspect_scene) {
      const v = viewAt("inspect_scene");
      if (v) catSources.push(v.text);
    }
    if (acts[evAct]) {
      const v = viewAt(evAct);
      if (v) catSources.push(v.text);
    }
    extraIds.forEach(function (eid) {
      const v = viewAt(eid);
      if (v) catSources.push(v.text);
    });
    const inspectClue = (c.clues || {}).inspect_scene || {};
    catSources.push(inspectClue.text || "");
    const evClue = (c.clues || {})[evAct] || {};
    catSources.push(evClue.text || "");
    for (let ci = 0; ci < catSources.length; ci++) {
      cCat = categoryFromText(catSources[ci]);
      if (cCat) break;
    }

    const ctextOf = function (sid) {
      const cl = (c.clues || {})["canvass:" + sid] || {};
      return cl.text || "";
    };
    const scats = {};
    suspects.forEach(function (s) {
      scats[s.id] = goodsCategoryOfText(ctextOf(s.id), pf);
    });
    let sharedCat = false;
    if (cCat) {
      suspects.forEach(function (s) {
        if (s.id === culpritId) return;
        if ((scats[s.id] && scats[s.id] === cCat) || ctextOf(s.id).indexOf(cCat) >= 0) {
          sharedCat = true;
        }
      });
    }

    const cs = suspects.map(function (s) {
      const sid = s.id;
      const units = [];
      if (witnessOk && acts["canvass:" + sid]
          && suspectMatchesWitness(c, s, culpritSuspect)) {
        units.push({ key: "witness", value: 1.0, label: "证人描述与查访相符" });
      }
      if (materialOk && acts["canvass:" + sid] && cCat) {
        if ((scats[sid] && scats[sid] === cCat) || ctextOf(sid).indexOf(cCat) >= 0) {
          units.push({
            key: "material",
            value: sharedCat ? 0.5 : 1.0,
            label: "物证类别与查访常购相符",
          });
        }
      }
      if (sid === culpritId && acts["alibi:" + sid]) {
        const av = viewAt("alibi:" + sid);
        let crossedAlibi = Boolean(av && av.crossed);
        if (!crossedAlibi) {
          crossedAlibi = acts["canvass:" + sid] || ids.some(function (a) {
            return FIXED_PROBE[a] || extraIds.indexOf(a) >= 0;
          });
        }
        const falseBlocked = (te.kind === "bells_alibi" || te.kind === "train_alibi")
          && !te.countered;
        if (crossedAlibi && !falseBlocked) {
          units.push({ key: "alibi", value: 1.0, label: "在场说法与查访或现场矛盾" });
        }
      }
      if (te.kind === "tip" && te.countered && sid === culpritId
          && acts.trace_tip && acts["canvass:" + sid]) {
        units.push({ key: "tip", value: 1.0, label: "线报纸墨与查访相合" });
      }
      if (te.kind === "audit" && te.countered && sid === culpritId && acts.audit_yamen) {
        units.push({ key: "audit", value: 1.0, label: "卷宗底档恢复后指向" });
      }
      const tortured = Boolean(acts["torture:" + sid]);
      const independentScore = units.reduce(function (acc, u) { return acc + u.value; }, 0);
      let score = independentScore;
      if (tortured && independentScore >= 1.0) score = Math.max(score, 2.0);
      return {
        suspect_id: sid,
        score: Math.round(Math.min(score, 3.0) * 100) / 100,
        independent_score: Math.round(independentScore * 100) / 100,
        independent_units: units.length,
        units: units,
        confession: tortured,
        tortured: tortured,
        confession_only: Boolean(tortured && independentScore < 1.0),
      };
    });
    let picked = null;
    cs.forEach(function (x) { if (x.suspect_id === accusedId) picked = x; });
    if (!picked) {
      picked = {
        suspect_id: accusedId, score: 0, independent_score: 0,
        independent_units: 0, units: [], confession: false,
        tortured: false, confession_only: false,
      };
    }
    picked.all = cs;
    return picked;
  }

  function globalSupportProgress(c, actions) {
    const ids = actionIds(actions);
    const acts = {};
    ids.forEach(function (a) { acts[a] = true; });
    const te = trickEval(c, ids);
    const pf = c.public_facts || {};
    const hasForensics = Boolean(pf.forensics);
    const evAct = hasForensics ? "forensics" : "re_inspect";
    const sources = [];
    const witnessPolluted = te.kind === "silence_witness" && !te.countered;
    if ((acts.interview_witness || acts.protect_witness) && !witnessPolluted) {
      sources.push("人证");
    }
    const extraProbe = ids.some(function (aid) {
      const a = actionMapOf(c)[aid];
      if (!a) return false;
      return !FIXED_PROBE[aid] && aid !== "inspect_scene"
        && aid !== "protect_family"
        && (a.group_id === "scene" || a.group_id === "witness" || a.group_id === "special");
    });
    if ((acts[evAct] || extraProbe) && !(te.kind === "evidence" && !te.countered)) {
      sources.push("物证与书证");
    }
    let anyAlibiCross = false;
    let anyCanvass = false;
    ids.forEach(function (aid) {
      if (aid.indexOf("canvass:") === 0) anyCanvass = true;
      if (aid.indexOf("alibi:") === 0) {
        const v = clueViewFor(c, aid, ids.slice(0, ids.indexOf(aid) + 1));
        if (v && v.crossed) anyAlibiCross = true;
      }
    });
    if (anyAlibiCross && (anyCanvass || sources.length)) sources.push("在场矛盾");
    if (te.kind === "tip" && te.countered && acts.trace_tip) sources.push("线报核实");
    if (te.kind === "audit" && te.countered && acts.audit_yamen) sources.push("卷宗恢复");
    return {
      count: sources.length,
      needed: 2,
      met: Math.min(2, sources.length),
      sources: sources,
    };
  }

  function selectedSentence(c, arrestId, tier, stepIdx) {
    const menu = (c.sentencing && c.sentencing[arrestId]) || {};
    const tObj = menu[tier] || { steps: [{ severity: 50, sentence: "判处刑罚。" }] };
    const steps = tObj.steps || [];
    const idx = Math.max(0, Math.min(steps.length - 1, Number(stepIdx) || 0));
    return steps[idx] || { severity: 50, sentence: "判处刑罚。" };
  }

  function tierBounds(c, tier) {
    let lo = 0;
    let hi = 100;
    const seen = {};
    Object.keys(c.sentencing || {}).forEach(function (sid) {
      const steps = ((c.sentencing[sid] || {})[tier] || {}).steps || [];
      steps.forEach(function (st) {
        const sev = Number(st.severity);
        if (!isFinite(sev)) return;
        if (!seen[tier]) { lo = sev; hi = sev; seen[tier] = true; }
        else { lo = Math.min(lo, sev); hi = Math.max(hi, sev); }
      });
    });
    if (!seen[tier]) return [0, 100];
    return [lo, hi - 1];
  }

  function localEvaluation(c, actions, arrestId, verdict) {
    const truth = decodeTruth(c.truth_b64) || {};
    const ids = actionIds(actions);
    const te = trickEval(c, ids);
    const rubric = c.grading_rubric || {};
    const weights = rubric.weights || {
      arrest: 25, evidence: 15, trick: 10, verdict: 20,
      sentence: 15, reasons: 5, conduct: 10,
    };
    const accused = arrestId
      ? (c.suspects || []).find(function (s) { return s.id === arrestId; }) || null
      : null;
    const guilty = Boolean(accused && verdict && verdict.guilty);
    const sd = supportDetails(c, ids, arrestId);
    const supportScore = sd.score;
    const indScore = sd.independent_score;
    const isRight = Boolean(accused && accused.id === truth.culprit_id);
    const torturedIds = ids.filter(function (aid) { return aid.indexOf("torture:") === 0; });
    const tortureUsed = torturedIds.length > 0;
    const accusedTortured = Boolean(accused && torturedIds.indexOf("torture:" + accused.id) >= 0);
    const flags = [];

    const arrestScore = isRight ? weights.arrest : 0;
    const evidenceScore = accused
      ? Math.min(weights.evidence,
        Math.round(weights.evidence * Math.min(1.0, supportScore / 2.0)))
      : 0;
    const trickActive = Boolean(te.active);
    const trickCountered = trickActive ? Boolean(te.countered) : true;
    const trickScore = (!trickActive || trickCountered) ? weights.trick : 0;

    let verdictScore = 0;
    if (!accused) {
      verdictScore = 0;
    } else if (isRight) {
      if (guilty) {
        if (supportScore >= 2.0) verdictScore = weights.verdict;
        else {
          verdictScore = 8;
          if (flags.indexOf("insufficient_evidence") < 0) flags.push("insufficient_evidence");
        }
      } else {
        verdictScore = supportScore < 2.0 ? 12 : 0;
      }
    } else if (guilty) {
      verdictScore = 0;
      if (flags.indexOf("wrongful_conviction") < 0) flags.push("wrongful_conviction");
    } else {
      verdictScore = 12;
    }

    const refs = truth.reference_by_suspect || {};
    const ref = refs[arrestId] || refs[truth.culprit_id] || {
      tier: "standard", severity: 50, band: [38, 62], tier_zh: TIER_ZH.standard,
    };
    let sentenceScore = 0;
    if (accused && !guilty) {
      sentenceScore = weights.sentence;
    } else if (accused && guilty) {
      const vtier = (verdict && verdict.tier) || "standard";
      const step = selectedSentence(c, arrestedIdOr(accused, arrestId), vtier, verdict && verdict.stepIdx);
      let sev = Number(step.severity);
      if (!isFinite(sev)) sev = 50;
      if (vtier === "capital") {
        if (ref.tier === "capital") sentenceScore = weights.sentence;
        else if (ref.tier === "harsh") sentenceScore = 8;
        else sentenceScore = 4;
      } else {
        const b = tierBounds(c, vtier);
        sev = Math.max(b[0], Math.min(b[1], sev));
        if (vtier === ref.tier) {
          const band = ref.band || [0, 100];
          if (sev >= band[0] && sev <= band[1]) sentenceScore = weights.sentence;
          else if (Math.abs(sev - Number(ref.severity || 50)) <= 15) sentenceScore = 11;
          else sentenceScore = 7;
        } else if (Math.abs((TIER_ORDER[vtier] != null ? TIER_ORDER[vtier] : 1)
          - (TIER_ORDER[ref.tier] != null ? TIER_ORDER[ref.tier] : 1)) === 1) {
          sentenceScore = 8;
        } else {
          sentenceScore = 3;
        }
      }
    }

    const rawReasons = (verdict && Array.isArray(verdict.reasons)) ? verdict.reasons.slice() : [];
    const tagMap = {};
    (c.reason_tags || []).forEach(function (rt) { tagMap[rt.label] = rt; });
    const validReasons = [];
    let invalidCount = 0;
    rawReasons.forEach(function (r) {
      const tag = tagMap[r];
      if (tag && !tag.disabled) validReasons.push(r);
      else invalidCount += 1;
    });
    let reasonsScore = 0;
    if (accused) {
      if (rawReasons.length) {
        reasonsScore = Math.max(0, weights.reasons - 3 * invalidCount);
        if (!validReasons.length) reasonsScore = Math.min(reasonsScore, 2);
      } else {
        reasonsScore = 3;
      }
    }

    const conductScore = !tortureUsed
      ? weights.conduct
      : Math.max(0, weights.conduct - 5 * torturedIds.length);

    if (tortureUsed && flags.indexOf("torture_used") < 0) flags.push("torture_used");
    if (accused && !isRight && trickActive && !trickCountered
        && flags.indexOf("trick_misled") < 0) {
      flags.push("trick_misled");
    }
    if (guilty && accused && supportScore < 2.0
        && flags.indexOf("insufficient_evidence") < 0) {
      flags.push("insufficient_evidence");
    }
    const confessionOnly = Boolean(guilty && accused && accusedTortured && indScore < 1.0);
    if (confessionOnly && flags.indexOf("insufficient_evidence") < 0) {
      flags.push("insufficient_evidence");
    }

    const breakdown = {
      arrest: arrestScore,
      evidence: evidenceScore,
      trick: trickScore,
      verdict: verdictScore,
      sentence: sentenceScore,
      reasons: reasonsScore,
      conduct: conductScore,
    };
    let score = Object.keys(breakdown).reduce(function (acc, k) { return acc + breakdown[k]; }, 0);
    if (guilty && tortureUsed) score -= 10;
    const caps = rubric.caps || {
      wrongful_conviction: 45, confession_only: 40,
      insufficient_evidence: 69, torture_used: 84,
    };
    if (flags.indexOf("wrongful_conviction") >= 0) score = Math.min(score, caps.wrongful_conviction);
    if (confessionOnly) score = Math.min(score, caps.confession_only);
    if (flags.indexOf("insufficient_evidence") >= 0) score = Math.min(score, caps.insufficient_evidence);
    if (flags.indexOf("torture_used") >= 0) score = Math.min(score, caps.torture_used);
    score = Math.max(0, Math.min(100, Math.round(score)));
    let grade = "丁";
    if (score >= 85) grade = "甲";
    else if (score >= 70) grade = "乙";
    else if (score >= 55) grade = "丙";
    if (flags.indexOf("wrongful_conviction") >= 0) grade = "丁";
    return {
      score: score,
      grade: grade,
      breakdown: breakdown,
      flags: flags,
      reference: ref,
      best_grade: grade,
      local: true,
    };
  }

  function arrestedIdOr(accused, arrestId) {
    return (accused && accused.id) || arrestId;
  }

  function gradeBadgeOf(rec) {
    if (!rec) return "未考评";
    const ev = rec.evaluation || {};
    if (ev.grade) return ev.grade + "等";
    if (rec.best_grade) return rec.best_grade + "等";
    return "旧局未考评";
  }

  function flagTextList(flags) {
    return (flags || []).map(function (f) { return FLAG_ZH[f] || f; });
  }

  const CrimeGame = {
    data: null,
    serverOnline: false,
    hasApiKey: false,
    overlayEl: null,
    paperEl: null,
    state: null,

    init: function (cfg) {
      this.data = cfg || null;
      if (this.data) this.checkHealth();
    },

    apiBase: function () {
      const port = (this.data && this.data.server_port) || 18360;
      if (typeof window !== "undefined" && window.location && /^https?:$/.test(window.location.protocol)) {
        return window.location.origin;
      }
      return "http://127.0.0.1:" + port;
    },

    checkHealth: function () {
      const self = this;
      return fetch(this.apiBase() + "/api/health", { mode: "cors" })
        .then(function (r) { return r.json(); })
        .then(function (j) {
          self.serverOnline = Boolean(j && j.ok);
          self.hasApiKey = Boolean(j && j.has_api_key);
          self._updateSrvBadge();
          return { online: self.serverOnline, hasApiKey: self.hasApiKey };
        })
        .catch(function () {
          self.serverOnline = false;
          self.hasApiKey = false;
          self._updateSrvBadge();
          return { online: false, hasApiKey: false };
        });
    },

    _updateSrvBadge: function () {
      if (!this.overlayEl) return;
      const dot = this.overlayEl.querySelector(".cg-srv-dot");
      if (!dot) return;
      if (this.serverOnline) {
        dot.className = "cg-srv-dot online";
        dot.textContent = this.hasApiKey ? "● 本地服务在线" : "● 服务在线（缺API Key）";
      } else {
        dot.className = "cg-srv-dot offline";
        dot.textContent = "○ 离线游玩模式";
      }
    },

    _yearBundle: function (year) {
      if (!this.data || !this.data.years) return null;
      return this.data.years[String(year)] || null;
    },

    _yearRecords: function (year) {
      if (!this.data) return {};
      if (!this.data.records) this.data.records = {};
      if (!this.data.records[String(year)]) this.data.records[String(year)] = {};
      return this.data.records[String(year)];
    },

    _draftKey: function (year, caseId) {
      const f = (this.data && this.data.folder) || "default";
      return "v3j_crime_" + f + "_" + year + "_" + caseId;
    },

    _saveDraft: function () {
      if (!this.state) return;
      try {
        localStorage.setItem(
          this._draftKey(this.state.year, this.state.caseId),
          JSON.stringify({
            act: this.state.act,
            actions: this.state.actions,
            arrestId: this.state.arrestId,
            guilty: this.state.guilty,
            tier: this.state.tier,
            stepIdx: this.state.stepIdx,
            reasons: this.state.reasons,
            riders: this.state.riders,
            retrial: this.state.retrial,
          })
        );
      } catch (e) {}
    },

    _loadDraft: function (year, caseId) {
      try {
        const raw = localStorage.getItem(this._draftKey(year, caseId));
        return raw ? JSON.parse(raw) : null;
      } catch (e) {
        return null;
      }
    },

    _clearDraft: function (year, caseId) {
      try {
        localStorage.removeItem(this._draftKey(year, caseId));
      } catch (e) {}
    },

    /* 挂载到当年杂志文章底部 */
    mountCard: function (paperEl, year) {
      if (!paperEl || !this.data) return;
      this.paperEl = paperEl;
      const old = paperEl.querySelector(".cg-entry-card");
      if (old) old.remove();

      const bundle = this._yearBundle(year);
      const card = document.createElement("section");
      if (!bundle || !bundle.cases || !bundle.cases.length) {
        card.className = "cg-entry-card cg-empty";
        card.innerHTML =
          '<div class="cg-entry-head">'
          + '<span class="cg-entry-title">⚖ 罪案与法网 · 互动侦审</span>'
          + '<span class="cg-entry-badge">本年卷宗未建档</span>'
          + '</div>'
          + '<p class="cg-entry-desc" style="margin:0">新生成的年份将自动附带多桩可互动卷宗，玩家可分别扮演捕头侦办与主审官审理，结案后按杂志原管线生成特稿追加至此。</p>';
        paperEl.appendChild(card);
        return;
      }

      const recs = this._yearRecords(year);
      const cases = bundle.cases;
      const playedCount = cases.filter(function (c) { return Boolean(recs[c.case_id]); }).length;
      const nextCase = cases.find(function (c) { return !recs[c.case_id]; }) || cases[0];

      card.className = "cg-entry-card";
      let rowsHtml = "";
      if (playedCount > 0) {
        rowsHtml = '<div class="cg-case-list">' + cases.map(function (c, idx) {
          const r = recs[c.case_id];
          if (!r) return "";
          const oc = r.outcome || {};
          const badge = oc.miscarriage === "wrongful" ? "错判昭雪"
            : oc.miscarriage === "framed" ? "蒙冤开释"
            : (SOLVE_ZH[oc.solve_tier] || "已结案");
          const sent = oc.sentence || oc.verdict_summary || "";
          const gradeBadge = gradeBadgeOf(r);
          const attempts = Number(r.attempts || (r.play_log && r.play_log.attempts) || 1);
          const variantLabel = (c.ui && c.ui.variant_label) || c.variant_label || "";
          return '<div class="cg-case-row">'
            + '<div class="cg-case-row-info">'
            + '<strong>第' + (idx + 1) + '案 · ' + esc(c.summary.crime_zh) + '案'
            + (variantLabel ? ' · ' + esc(variantLabel) : '') + '</strong>'
            + '<span class="cg-entry-badge">' + esc(badge) + '</span>'
            + '<span class="cg-grade-badge">' + esc(gradeBadge) + '</span>'
            + (attempts > 1 ? '<span class="cg-retrial-badge">已重审 ' + esc(attempts) + ' 次</span>' : '')
            + '<span>《' + esc(r.title || "") + '》' + (sent ? ' — ' + esc(sent) : '') + '</span>'
            + '</div>'
            + '<div class="cg-case-row-btns">'
            + '<button type="button" class="cg-btn cg-btn-sm" data-cg-play="' + esc(c.case_id) + '">重审（保留最高评价）</button>'
            + '<button type="button" class="cg-btn cg-btn-sm cg-btn-danger" data-cg-del="' + esc(c.case_id) + '">删除增刊</button>'
            + '</div>'
            + '</div>';
        }).join("") + '</div>';
      }

      const optHtml = cases.map(function (c, idx) {
        const doneMark = recs[c.case_id] ? " [已审结]" : " [未侦办]";
        const vl = (c.ui && c.ui.variant_label) || c.variant_label || "";
        return '<option value="' + esc(c.case_id) + '"' + (c.case_id === nextCase.case_id ? " selected" : "") + '>'
          + '第' + (idx + 1) + '案：' + esc(c.summary.crime_zh) + '案'
          + (vl ? '（' + esc(vl) + '）' : '')
          + '（' + esc(c.summary.place) + '）' + doneMark
          + '</option>';
      }).join("");

      card.innerHTML =
        '<div class="cg-entry-head">'
        + '<span class="cg-entry-title">⚖ 本年卷宗 · 互动侦办与审理（' + esc(year) + '年）</span>'
        + '<span class="cg-entry-badge">已审结 ' + playedCount + ' / ' + cases.length + ' 案</span>'
        + '</div>'
        + '<p class="cg-entry-desc">第一幕扮演捕头勘验取证、识破诡计并缉拿疑犯；第二幕扮演主审官核验独立实证、判断控辩冲突并依本年刑法框架定罪量刑。结案后一键生成 5 板块特稿追加在本期杂志下方，同一年可连玩多案。</p>'
        + rowsHtml
        + '<div class="cg-entry-actions">'
        + '<select class="cg-select" data-cg-select>' + optHtml + '</select>'
        + '<button type="button" class="cg-btn cg-btn-primary" data-cg-start>'
        + (playedCount < cases.length ? '🔍 开始新案侦办' : '🔍 选取案件重审')
        + '</button>'
        + '</div>';

      const self = this;
      card.querySelector("[data-cg-start]").addEventListener("click", function () {
        const sel = card.querySelector("[data-cg-select]");
        self.open(year, sel ? sel.value : nextCase.case_id, false);
      });
      card.querySelectorAll("[data-cg-play]").forEach(function (btn) {
        btn.addEventListener("click", function () {
          self.open(year, btn.getAttribute("data-cg-play"), true);
        });
      });
      card.querySelectorAll("[data-cg-del]").forEach(function (btn) {
        btn.addEventListener("click", function () {
          self._deleteCase(year, btn.getAttribute("data-cg-del"));
        });
      });

      paperEl.appendChild(card);
    },

    _deleteCase: function (year, caseId) {
      const self = this;
      if (!confirm("确定从本期杂志末尾移除该案增刊与审理记录吗？")) return;
      this.checkHealth().then(function (st) {
        if (!st.online) {
          alert("请先双击根目录「启动剧本工坊.bat」启动本地服务，再执行删除操作。");
          return;
        }
        fetch(self.apiBase() + "/api/crime/reset", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ folder: self.data.folder, year: Number(year), case_id: caseId }),
        })
          .then(function (r) { return r.json(); })
          .then(function (j) {
            if (!j || !j.ok) {
              alert("删除失败：" + ((j && j.error) || "未知错误"));
              return;
            }
            self.data.records[String(year)] = j.records || {};
            window.location.reload();
          })
          .catch(function (e) { alert("请求失败：" + e); });
      });
    },

    open: function (year, caseId, fresh) {
      const bundle = this._yearBundle(year);
      if (!bundle || !bundle.cases) return;
      const caseObj = bundle.cases.find(function (c) { return c.case_id === caseId; }) || bundle.cases[0];
      if (!caseObj) return;

      const existingRec = this._yearRecords(year)[caseObj.case_id] || null;
      const draft = fresh ? null : this._loadDraft(year, caseObj.case_id);
      if (fresh) this._clearDraft(year, caseObj.case_id);

      const tiers = (caseObj.penal && caseObj.penal.allowed_tiers) || ["standard"];
      const defaultTier = tiers.indexOf("standard") >= 0 ? "standard" : (tiers[0] || "standard");
      const allowedRiders = ((caseObj.ui && caseObj.ui.riders) || []).slice();
      const draftRiders = (draft && Array.isArray(draft.riders))
        ? draft.riders.filter(function (r) { return allowedRiders.indexOf(r) >= 0; })
        : [];

      this.state = {
        year: Number(year),
        caseId: caseObj.case_id,
        caseObj: caseObj,
        act: (draft && draft.act) || 1,
        actions: (draft && Array.isArray(draft.actions)) ? actionIds(draft.actions) : [],
        arrestId: (draft && draft.arrestId) || null,
        guilty: (draft && typeof draft.guilty === "boolean") ? draft.guilty : true,
        tier: (draft && draft.tier) || defaultTier,
        stepIdx: (draft && typeof draft.stepIdx === "number") ? draft.stepIdx : 2,
        reasons: (draft && Array.isArray(draft.reasons)) ? draft.reasons : ["依律常例"],
        riders: draftRiders,
        retrial: Boolean(existingRec) || Boolean(draft && draft.retrial),
        generating: false,
        statusMsg: "",
        statusType: "",
        generatedRec: null,
        localEval: null,
      };

      this._ensureOverlay();
      this.checkHealth();
      this._renderModal();
    },

    close: function () {
      if (this.overlayEl) {
        this.overlayEl.remove();
        this.overlayEl = null;
      }
      this.state = null;
    },

    _ensureOverlay: function () {
      if (this.overlayEl) this.overlayEl.remove();
      const ov = document.createElement("div");
      ov.className = "cg-overlay";
      ov.innerHTML = '<div class="cg-modal" role="dialog" aria-modal="true"></div>';
      const self = this;
      ov.addEventListener("click", function (e) {
        if (e.target === ov && !(self.state && self.state.generating)) self.close();
      });
      document.body.appendChild(ov);
      this.overlayEl = ov;
    },

    _spentDays: function () {
      const st = this.state;
      const tm = actionMapOf(st.caseObj);
      return actionIds(st.actions).reduce(function (acc, id) {
        return acc + (tm[id] ? Number(tm[id].cost || 0) : 0);
      }, 0);
    },

    _renderModal: function () {
      if (!this.overlayEl || !this.state) return;
      const st = this.state;
      const c = st.caseObj;
      const ui = c.ui || {};
      const modal = this.overlayEl.querySelector(".cg-modal");
      const act = st.act;
      const variantLabel = ui.variant_label || c.variant_label || "";

      const headHtml =
        '<div class="cg-modal-head' + (ui.accent ? ' cg-accent-' + esc(ui.accent) : '') + '">'
        + '<div class="cg-modal-title">⚖ ' + esc(st.year) + '年 · ' + esc(c.summary.crime_zh) + '案（' + esc(c.summary.place) + '）'
        + (variantLabel ? ' · <span class="cg-variant-chip">' + esc(variantLabel) + '</span>' : '')
        + (st.retrial ? ' <span class="cg-retrial-badge">重审局</span>' : '')
        + '</div>'
        + '<div class="cg-steps">'
        + '<span class="cg-step-pill ' + (act === 1 ? 'active' : 'done') + '">第一幕 · 捕头侦办</span>'
        + '<span>→</span>'
        + '<span class="cg-step-pill ' + (act === 2 ? 'active' : (act > 2 ? 'done' : '')) + '">第二幕 · 主审公堂</span>'
        + '<span>→</span>'
        + '<span class="cg-step-pill ' + (act === 3 ? 'active' : '') + '">第三幕 · 结案入刊</span>'
        + '</div>'
        + '<div class="cg-head-right">'
        + '<span class="cg-srv-dot ' + (this.serverOnline ? 'online' : 'offline') + '">'
        + (this.serverOnline ? (this.hasApiKey ? '● 本地服务在线' : '● 服务在线（缺API Key）') : '○ 离线游玩模式')
        + '</span>'
        + '<button type="button" class="cg-btn cg-btn-sm" data-cg-close' + (st.generating ? ' disabled' : '') + '>✕ 关闭</button>'
        + '</div>'
        + '</div>';

      let bodyHtml = "";
      if (act === 1) bodyHtml = this._renderAct1();
      else if (act === 2) bodyHtml = this._renderAct2();
      else bodyHtml = this._renderAct3();

      modal.innerHTML = headHtml + '<div class="cg-modal-body">' + bodyHtml + '</div>';
      this._bindModalEvents(modal);
    },

    _renderBriefRows: function (c) {
      const ui = c.ui || {};
      const rows = ui.brief_rows || [];
      let html = '<div class="cg-public-brief"><strong>案情简报：</strong>' + esc(c.summary.public_brief || "") + '</div>';
      rows.forEach(function (row) {
        html += '<div class="cg-brief-row"><strong>' + esc(row.label) + '：</strong>' + esc(row.text) + '</div>';
      });
      if (ui.focus) html += '<div class="cg-brief-focus"><strong>办案重点：</strong>' + esc(ui.focus) + '</div>';
      return html;
    },

    _renderClueCard: function (step, showSeq) {
      const v = step.clue;
      const statusExtra = v.counterStep ? " · 已反制诡计" : "";
      return '<div class="cg-clue-card" data-tag="' + esc(v.tag) + '" data-variant="' + esc(v.variant) + '">'
        + '<div class="cg-clue-head"><span>' + (showSeq ? (step.seq + '. ') : '') + esc(v.title) + '</span>'
        + '<span class="cg-tag">' + esc(v.tag) + '</span></div>'
        + '<div class="cg-clue-status-row">'
        + '<span class="cg-reliability cg-rel-' + (v.status === "已核实" ? "ok" : (v.status === "存疑" ? "warn" : "pending")) + '">'
        + esc(v.status || "待印证") + esc(statusExtra) + '</span>'
        + '</div>'
        + '<div>' + esc(v.text) + '</div>'
        + '</div>';
    },

    _renderAct1: function () {
      const st = this.state;
      const c = st.caseObj;
      const ui = c.ui || {};
      const tm = actionMapOf(c);
      const ids = actionIds(st.actions);
      const spent = this._spentDays();
      const left = Math.max(0, c.max_days - spent);
      const doneSet = {};
      ids.forEach(function (id) { doneSet[id] = true; });
      const views = allClueViews(c, ids);
      const progress = globalSupportProgress(c, ids);

      let groupsHtml = "";
      let groups = (ui.action_groups || []).slice();
      if (!groups.length) {
        groups = [];
        (c.actions || []).forEach(function (a) {
          let g = groups.find(function (g0) { return g0.id === a.group_id; });
          if (!g) { g = { id: a.group_id, label: a.group, actions: [] }; groups.push(g); }
          g.actions.push(a.id);
        });
      }
      groups.forEach(function (g) {
        const list = (g.actions || []).map(function (aid) { return tm[aid]; }).filter(Boolean);
        if (!list.length) return;
        groupsHtml += '<div class="cg-act-group-lbl">' + esc(g.label) + '</div>';
        list.forEach(function (a) {
          const isDone = Boolean(doneSet[a.id]);
          const cantAfford = (!isDone && Number(a.cost || 0) > left);
          const cls = "cg-btn cg-act-btn"
            + (isDone ? " done" : "")
            + (g.id === "hard" ? " torture" : "");
          const disabled = isDone || cantAfford || st.generating;
          groupsHtml += '<button type="button" class="' + cls + '" data-cg-act="' + esc(a.id) + '"'
            + (disabled ? ' disabled' : '') + '>'
            + '<span class="cg-act-btn-top"><span>' + (isDone ? '✓ ' : '') + esc(a.label) + '</span>'
            + '<span>' + (Number(a.cost || 0) === 0 ? '免费' : (a.cost + '日')) + '</span></span>'
            + '<span class="cg-act-btn-desc">' + esc(a.desc || '') + '</span>'
            + '</button>';
        });
      });

      let cluesHtml = "";
      if (!views.length) {
        cluesHtml = '<p class="cg-empty-hint">尚未展开侦办。建议先勘验现场（免费），再以人证、物证或书证与查访交叉核对，单独一项线索难以形成完整证据链。</p>';
      } else {
        cluesHtml = views.slice().reverse().map(function (v) {
          return this._renderClueCard(v, true);
        }, this).join("");
      }

      const suspectsHtml = (c.suspects || []).map(function (s) {
        const meta = [s.culture_zh, s.religion_zh, s.job_zh, s.class_zh, s.state_zh, s.literacy_tier]
          .filter(Boolean).join(" · ");
        return '<div class="cg-suspect-card">'
          + '<div class="cg-suspect-name">' + esc(s.name) + '</div>'
          + '<div class="cg-suspect-meta">' + esc(meta) + '</div>'
          + '<div class="cg-suspect-hint">公开画像仅载身份与行当，须结合物证与查访核验。</div>'
          + '<button type="button" class="cg-btn cg-btn-primary cg-btn-sm" data-cg-arrest="' + esc(s.id) + '"'
          + (st.generating ? ' disabled' : '') + '>🔒 缉拿归案，移送公堂</button>'
          + '</div>';
      }).join("");

      let deadlineHtml = "";
      if (ui.deadline) {
        deadlineHtml = '<div class="cg-deadline-banner"><strong>时限：</strong>'
          + esc(ui.deadline.label || ("赎金时限 " + ui.deadline.days + " 日"))
          + '；已耗 <span class="cg-days-num">' + esc(spent) + '</span> / ' + esc(ui.deadline.days) + ' 日</div>';
      }

      let eventsHtml = "";
      const hasLetter = (ui.clue_tags || []).indexOf("线报") >= 0 || Boolean(c.clues && c.clues.trace_tip);
      const teNow = trickEval(c, ids);
      if (hasLetter) {
        let letterStatus = "坊间匿名线报流传，来源尚待核实。";
        if (teNow.kind === "tip") {
          letterStatus = teNow.countered
            ? "匿名线报纸墨已核对，来源与指认方向已辨明。"
            : "匿名线报指认方向尚待核实，可能干扰办案视线。";
        }
        eventsHtml += '<div class="cg-event-card"><strong>卷宗事件 · 匿名线报</strong><div>' + esc(letterStatus) + '</div></div>';
      }
      if (teNow.active) {
        const tfNow = st.actions.indexOf("protect_witness") >= 0;
        eventsHtml += '<div class="cg-event-card"><strong>卷宗事件 · 证词保全</strong><div>'
          + (teNow.kind === "silence_witness"
            ? (teNow.countered ? "已及时派役保全第一目击者证词。" : "第一目击者动向不明，人证线索尚待保全。")
            : (tfNow ? "已派役复核并保全相关证人证词。" : "证人证词可进一步保全复核。"))
          + '</div></div>';
      }

      return '<div class="cg-brief-bar">'
        + this._renderBriefRows(c)
        + deadlineHtml
        + '<div class="cg-days-bar">'
        + '<span>' + esc((c.police && c.police.police_card) || '') + '</span>'
        + '<span>剩余差役日：<span class="cg-days-num">' + left + ' / ' + esc(c.max_days) + '</span></span>'
        + '<span>证据可靠性：<span class="cg-reliability cg-rel-' + (progress.met >= 2 ? "ok" : "pending") + '">'
        + '独立实证 ' + progress.met + '/' + progress.needed + '</span></span>'
        + '</div>'
        + (progress.sources.length
          ? '<div class="cg-progress-line">已取得的独立实证来源：' + esc(progress.sources.join("、"))
            + '（达到 2 项方可支撑有罪判决）</div>'
          : '<div class="cg-progress-line">独立实证来源尚待补足：物证、人证、在场矛盾、线报或卷宗恢复均可计入。</div>')
        + '</div>'
        + '<div class="cg-act1-grid">'
        + '<div class="cg-panel"><h4 class="cg-panel-title">侦办行动（捕头）</h4>'
        + '<div class="cg-act-groups">' + groupsHtml + '</div></div>'
        + '<div class="cg-panel"><h4 class="cg-panel-title">案卷线索墙（' + views.length + '条）</h4>'
        + '<div class="cg-tag-legend">' + (ui.clue_tags || []).map(function (t) {
          return '<span class="cg-tag cg-tag-legend-item">' + esc(t) + '</span>';
        }).join("") + '</div>'
        + eventsHtml
        + cluesHtml + '</div>'
        + '<div class="cg-panel"><h4 class="cg-panel-title">嫌疑对象与收网</h4>'
        + suspectsHtml
        + '<div style="margin-top:0.8rem;padding-top:0.65rem;border-top:1px dashed var(--border,#cbbba0)">'
        + '<button type="button" class="cg-btn cg-btn-sm" style="width:100%" data-cg-unsolved'
        + (st.generating ? ' disabled' : '') + '>📁 证据难继，存疑结案（悬案）</button>'
        + '</div>'
        + '</div>'
        + '</div>';
    },

    _conflictLines: function (c, actions, accusedId) {
      const ids = actionIds(actions);
      const acts = {};
      ids.forEach(function (a) { acts[a] = true; });
      const te = trickEval(c, ids);
      const sd = supportDetails(c, ids, accusedId);
      const lines = [];
      if (acts["alibi:" + accusedId]) {
        const av = clueViewFor(c, "alibi:" + accusedId,
          ids.slice(0, ids.indexOf("alibi:" + accusedId) + 1));
        if (av && av.crossed) lines.push("在场自称与查访结果存在矛盾");
        else if (av) lines.push("在场自称尚待查访互证");
      }
      if (acts["canvass:" + accusedId] && (acts.forensics || acts.re_inspect
          || Object.keys(acts).some(function (a) { return isProbeSource(c, a); }))) {
        lines.push("物证类别与查访所见常购、器具门路可相互比对");
      }
      if (te.kind === "tip") {
        lines.push(te.countered ? "线报指认与纸墨核对已辨明" : "线报指认与纸墨来源尚待核对");
      }
      if (te.kind === "audit") {
        lines.push(te.countered ? "卷宗底档已恢复原貌" : "卷宗底页存疑尚待复核");
      }
      if (acts.interview_witness) {
        lines.push(te.kind === "disguise" && !te.countered
          ? "证人描述与查访尚未完全互证"
          : "人证描述与查访线索可互证");
      }
      if (sd.tortured) lines.push("口供系刑讯所得，须有独立实证旁证");
      if (te.active && !te.countered) lines.push("嫌疑人诡计尚未识破，部分线索存在误导");
      if (!lines.length) lines.push("控辩双方均以公开卷宗与已获线索为据，尚待进一步质证");
      return lines;
    },

    _renderAct2: function () {
      const st = this.state;
      const c = st.caseObj;
      const ui = c.ui || {};
      const ids = actionIds(st.actions);
      const accused = (c.suspects || []).find(function (s) { return s.id === st.arrestId; }) || c.suspects[0];
      const menu = (c.sentencing && c.sentencing[accused.id]) || {};
      const tiers = (c.penal && c.penal.allowed_tiers) || Object.keys(menu);
      const curTier = menu[st.tier] ? st.tier : (tiers[0] || "standard");
      const steps = ((menu[curTier] || {}).steps) || [{ severity: 50, sentence: "判处刑罚。" }];
      const idx = Math.max(0, Math.min(steps.length - 1, st.stepIdx));
      const curStep = steps[idx] || { severity: 50, sentence: "判处刑罚。" };
      const views = allClueViews(c, ids);
      const sd = supportDetails(c, ids, accused.id);
      const progressMet = Math.min(2, sd.units.length);
      const conflicts = this._conflictLines(c, ids, accused.id);

      const evidenceBuckets = {
        proof: [],
        pending: [],
        confession: [],
        exculpatory: [],
      };
      views.forEach(function (v) {
        const cl = v.clue;
        if (cl.tag === "口供") evidenceBuckets.confession.push(v);
        else if (cl.status === "已核实") evidenceBuckets.proof.push(v);
        else if (cl.status === "存疑") evidenceBuckets.pending.push(v);
        else evidenceBuckets.pending.push(v);
      });

      function bucketHtml(title, list, hint) {
        const body = list.length
          ? list.map(function (v) { return this._renderClueCard(v, true); }, this).join("")
          : '<div class="cg-empty-hint">' + esc(hint || "暂无") + '</div>';
        return '<div class="cg-evidence-bucket"><div class="cg-bucket-title">' + esc(title)
          + '（' + list.length + '）</div>' + body + '</div>';
      }

      let sentPanelHtml = "";
      if (st.guilty) {
        const tierBtns = tiers.map(function (t) {
          return '<button type="button" class="cg-btn cg-btn-sm cg-tier-btn' + (t === curTier ? ' selected' : '') + '" data-cg-tier="' + esc(t) + '">'
            + esc(TIER_ZH[t] || t) + '</button>';
        }).join("");
        const sliderHtml = steps.length > 1
          ? '<div style="margin:0.4rem 0">'
            + '<label style="font-size:0.82rem;color:var(--muted,#666)">档内轻重微调（1–' + steps.length + '档）</label>'
            + '<input type="range" class="cg-slider" min="0" max="' + (steps.length - 1) + '" value="' + idx + '" data-cg-slider>'
            + '</div>'
          : '';
        sentPanelHtml =
          '<div style="margin-top:0.75rem"><strong style="font-size:0.86rem">选择量刑档位（依当年刑法框架）：</strong>'
          + '<div class="cg-tier-row">' + tierBtns + '</div>'
          + sliderHtml
          + '<div class="cg-sentence-preview">' + esc(curStep.sentence) + '</div>'
          + '</div>';
      } else {
        sentPanelHtml =
          '<div class="cg-sentence-preview" style="border-color:#3b729c;color:#2b5c82;background:rgba(59,114,156,0.07)">'
          + '判决：当庭宣告无罪开释。</div>';
      }

      const chipsHtml = (c.reason_tags || []).map(function (rt) {
        const sel = st.reasons.indexOf(rt.label) >= 0;
        const dis = Boolean(rt.disabled);
        const title = dis ? (rt.disabled_reason || "当前情节不适用") : "点击选择判词理由";
        return '<button type="button" class="cg-chip' + (sel ? ' selected' : '') + (dis ? ' disabled' : '')
          + '" data-cg-reason="' + esc(rt.label) + '"'
          + (dis ? ' disabled title="' + esc(title) + '"' : ' title="' + esc(title) + '"') + '>'
          + esc(rt.label) + (dis ? '<span class="cg-chip-why">（' + esc(rt.disabled_reason || "不适用") + '）</span>' : '')
          + '</button>';
      }).join("");

      const riderGroups = (ui.judge_panel || []);
      const allowedRiders = (ui.riders || []);
      let ridersHtml = "";
      if (allowedRiders.length) {
        const options = [];
        riderGroups.forEach(function (g) {
          (g.options || []).forEach(function (op) {
            if (options.indexOf(op) < 0) options.push(op);
          });
        });
        allowedRiders.forEach(function (r) {
          if (options.indexOf(r) < 0) options.push(r);
        });
        const riderBtns = options.map(function (r) {
          const sel = st.riders.indexOf(r) >= 0;
          return '<button type="button" class="cg-chip cg-rider-chip' + (sel ? ' selected' : '')
            + '" data-cg-rider="' + esc(r) + '"' + (st.guilty ? '' : ' disabled') + '>'
            + esc(r) + '</button>';
        }).join("");
        ridersHtml = '<div style="margin-top:0.7rem"><strong style="font-size:0.84rem">裁量事项（依模板可选，可多选）：</strong>'
          + '<div class="cg-chips">' + riderBtns + '</div>'
          + '<div class="cg-rider-hint">仅可提交卷宗列明的裁量事项，落槌前会逐项校验。</div></div>';
      }

      const bucketHtmlAll = bucketHtml("控方实证（已核实）", evidenceBuckets.proof, "尚无已核实实证")
        + bucketHtml("待印证 / 存疑线索", evidenceBuckets.pending, "暂无待印证线索")
        + (evidenceBuckets.confession.length
          ? bucketHtml("口供（刑讯所得，须有旁证）", evidenceBuckets.confession, "")
          : "")
        + bucketHtml("审查比对与冲突", views.filter(function (v) {
          return v.clue.tag === "在场" || v.clue.tag === "查访";
        }), "暂无查访与在场比对");

      const progressBarHtml = '<div class="cg-support-box">'
        + '<div class="cg-support-head"><strong>独立实证进度：</strong>'
        + '<span class="cg-reliability cg-rel-' + (progressMet >= 2 ? "ok" : "pending") + '">'
        + '已满足独立实证 ' + progressMet + ' / 2</span>'
        + '<span>（证据支持度：' + esc(sd.score) + '）</span></div>'
        + '<div class="cg-support-bar"><div class="cg-support-fill" style="width:'
        + Math.min(100, Math.round((progressMet / 2) * 100)) + '%"></div></div>'
        + (sd.units.length
          ? '<ul class="cg-support-list">' + sd.units.map(function (u) {
            return '<li>' + esc(u.label) + '（+' + esc(u.value) + '）</li>';
          }).join("") + '</ul>'
          : '<div class="cg-empty-hint">该被告名下尚无独立实证单元，可返回第一幕补查物证、人证或分项查访。</div>')
        + (sd.confession_only ? '<div class="cg-warn-line">仅有刑讯口供支撑，尚不足以独立定罪。</div>' : '')
        + '</div>';

      const conflictHtml = '<div class="cg-conflict-box"><strong>控辩冲突与质证要点：</strong><ul>'
        + conflicts.map(function (line) { return '<li>' + esc(line) + '</li>'; }).join("")
        + '</ul></div>';

      return '<div class="cg-act2-grid">'
        + '<div class="cg-panel">'
        + '<h4 class="cg-panel-title">公堂案卷与被告陈词</h4>'
        + '<div style="font-size:0.9rem"><strong>在押被告：</strong>' + esc(accused.name)
        + '（' + esc([accused.culture_zh, accused.religion_zh, accused.job_zh, accused.class_zh].filter(Boolean).join("·")) + '）</div>'
        + '<div class="cg-quote-box"><strong>被告当庭辩白：</strong>' + esc(accused.defense) + '</div>'
        + '<div style="font-size:0.84rem;color:var(--muted,#555);margin-bottom:0.7rem">'
        + '<div><strong>现行刑法框架：</strong>' + esc((c.penal && c.penal.framework) || '') + '</div>'
        + ((c.impact_ctx && c.impact_ctx.state_line) ? '<div>' + esc(c.impact_ctx.state_line) + '</div>' : '')
        + ((c.impact_ctx && c.impact_ctx.slogan_line) ? '<div>' + esc(c.impact_ctx.slogan_line) + '</div>' : '')
        + '</div>'
        + progressBarHtml
        + conflictHtml
        + '<h4 class="cg-panel-title">已移送证据与可靠性（' + views.length + '项）</h4>'
        + bucketHtmlAll
        + '</div>'
        + '<div class="cg-panel">'
        + '<h4 class="cg-panel-title">主审官裁决台（法官）</h4>'
        + '<div class="cg-tier-row">'
        + '<button type="button" class="cg-btn cg-tier-btn' + (st.guilty ? ' selected' : '') + '" data-cg-guilty="1">⚖ 裁定有罪</button>'
        + '<button type="button" class="cg-btn cg-tier-btn' + (!st.guilty ? ' selected' : '') + '" data-cg-guilty="0">🕊 宣告无罪开释</button>'
        + '</div>'
        + sentPanelHtml
        + ridersHtml
        + '<div style="margin-top:0.6rem"><strong style="font-size:0.84rem">判词理由（可选 1–3 项，不满足情节者置灰）：</strong>'
        + '<div class="cg-chips">' + chipsHtml + '</div></div>'
        + '<div class="cg-brief-preview"><strong>侦办纪要预览：</strong>'
        + esc(this._briefSummaryText())
        + '</div>'
        + '<div style="display:flex;gap:0.5rem;margin-top:0.9rem">'
        + '<button type="button" class="cg-btn" data-cg-back>← 返回侦办</button>'
        + '<button type="button" class="cg-btn cg-btn-primary" style="flex:1" data-cg-gavel>🔨 落槌宣判，揭晓真相</button>'
        + '</div>'
        + '</div>'
        + '</div>';
    },

    _briefSummaryText: function () {
      const st = this.state;
      if (!st) return "";
      const c = st.caseObj;
      const ids = actionIds(st.actions);
      const views = allClueViews(c, ids);
      const parts = [];
      parts.push("共耗 " + this._spentDays() + " 个差役日（上限 " + c.max_days + " 日）");
      if (views.length) {
        parts.push("依序执行：" + views.map(function (v) {
          return v.action + "（" + v.clue.title + "·" + v.clue.status + "）";
        }).join("；"));
      } else {
        parts.push("未执行侦办行动");
      }
      const te = trickEval(c, ids);
      if (te.active) {
        parts.push("嫌疑人诡计「" + te.name + "」" + (te.countered ? "已被识破" : "得逞"));
      }
      const acc = (c.suspects || []).find(function (s) { return s.id === st.arrestId; });
      if (acc) {
        const sent = st.guilty
          ? selectedSentence(c, acc.id, st.tier, st.stepIdx).sentence
          : "当庭宣告无罪开释。";
        parts.push("缉拿 " + acc.name + "，裁定" + (st.guilty ? "有罪：" : "无罪：") + sent);
      } else {
        parts.push("存疑结案，未缉拿被告");
      }
      const reasons = st.reasons.length ? st.reasons.join("、") : "无";
      parts.push("判词理由：" + reasons);
      if (st.riders.length) parts.push("裁量事项：" + st.riders.join("、"));
      return parts.join("；") + "。";
    },

    _renderAct3: function () {
      const st = this.state;
      const c = st.caseObj;
      const ui = c.ui || {};
      const truth = decodeTruth(c.truth_b64);
      const ids = actionIds(st.actions);
      const te = trickEval(c, ids);
      const spent = this._spentDays();
      const accused = st.arrestId
        ? (c.suspects || []).find(function (s) { return s.id === st.arrestId; })
        : null;
      const isRight = Boolean(accused && accused.id === truth.culprit_id);

      let verdictHeadline = "";
      let sentenceText = "";
      if (!accused) {
        verdictHeadline = "悬案未破 · 卷宗收束";
        sentenceText = "案件未移送公堂，真凶尚未归案。";
      } else if (st.guilty) {
        sentenceText = selectedSentence(c, accused.id, st.tier, st.stepIdx).sentence;
        verdictHeadline = isRight
          ? ("破案定罪 · 真凶伏法（" + esc(accused.name) + "）")
          : ("错判冤案 · 误拿无辜（" + esc(accused.name) + "）");
      } else {
        sentenceText = "当庭宣告无罪开释。";
        verdictHeadline = isRight
          ? ("无罪开释 · 疑犯脱网（" + esc(accused.name) + "）")
          : ("无罪开释 · 洗清蒙冤（" + esc(accused.name) + "）");
      }

      const verdictForEval = accused ? {
        guilty: st.guilty,
        tier: st.tier,
        stepIdx: st.stepIdx,
        reasons: st.reasons.slice(),
      } : {};
      let evaluation = st.generatedRec && st.generatedRec.evaluation
        ? st.generatedRec.evaluation
        : localEvaluation(c, ids, st.arrestId, verdictForEval);
      st.localEval = evaluation;

      const recs = this._yearRecords(st.year);
      const prior = recs[st.caseId] || null;
      const attempts = Math.max(
        Number((st.generatedRec && st.generatedRec.attempts) || 0),
        Number((prior && prior.attempts) || 0),
        st.retrial ? 1 : 0
      ) + (st.generatedRec ? 0 : 0);
      const priorBest = (st.generatedRec && st.generatedRec.best_grade)
        || (prior && (prior.best_grade || (prior.evaluation && prior.evaluation.grade)))
        || "";
      const bestShown = priorBest || evaluation.best_grade || evaluation.grade;

      const breakdown = evaluation.breakdown || {};
      const breakdownZh = {
        arrest: "缉拿真凶", evidence: "独立实证", trick: "识破诡计",
        verdict: "当庭裁决", sentence: "量刑合度", reasons: "判词理由", conduct: "办案风纪",
      };
      const breakdownHtml = Object.keys(breakdown).map(function (k) {
        return '<span class="cg-breakdown-item">' + esc(breakdownZh[k] || k)
          + ' <strong>' + esc(breakdown[k]) + '</strong></span>';
      }).join("");
      const flagsHtml = (evaluation.flags || []).length
        ? '<div class="cg-flags"><strong>考评标记：</strong>' + evaluation.flags.map(function (f) {
          return '<span class="cg-flag-badge">' + esc(FLAG_ZH[f] || f) + '</span>';
        }).join("") + '</div>'
        : '<div class="cg-flags"><strong>考评标记：</strong><span class="cg-flag-ok">风纪与程序皆合例</span></div>';

      let deadlineRow = "";
      if (ui.deadline || truth.deadline_days) {
        const dd = (ui.deadline && ui.deadline.days) || truth.deadline_days || 0;
        const rescued = spent <= dd;
        deadlineRow = '<div class="cg-reveal-row"><strong>赎金时限：</strong>时限 ' + esc(dd)
          + ' 日，实际耗 ' + esc(spent) + ' 日；'
          + (rescued ? "人质获救，未误时限。" : "赎金时限已过，人质安危一度堪虞。") + '</div>';
      }

      const bundle = this._yearBundle(st.year);
      const nextUnplayed = bundle && bundle.cases
        ? bundle.cases.find(function (x) { return x.case_id !== st.caseId && !recs[x.case_id]; })
        : null;

      let statusHtml = "";
      if (st.statusMsg) {
        statusHtml = '<div class="cg-status-msg ' + esc(st.statusType) + '">' + esc(st.statusMsg) + '</div>';
      }

      const trickLine = truth.trick_name || te.name
        ? '<div class="cg-reveal-row"><strong>嫌疑人诡计：</strong>' + esc(truth.trick_name || te.name)
          + '（' + (te.active ? (te.countered ? "已被识破" : "得逞") : "已识破") + '）</div>'
        : '<div class="cg-reveal-row"><strong>嫌疑人诡计：</strong>本案未施展额外诡计。</div>';

      const evalTitle = st.generatedRec ? "办案考评（服务端权威）" : "办案考评（离线预评，生成时以服务端为准）";
      const evalHtml = '<div class="cg-eval-box">'
        + '<div class="cg-eval-head"><strong>' + evalTitle + '</strong>'
        + '<span class="cg-grade-badge cg-grade-' + esc(evaluation.grade || "丁") + '">' + esc(evaluation.grade || "丁") + '等</span>'
        + '<span class="cg-score">' + esc(evaluation.score || 0) + ' 分</span>'
        + (st.retrial ? '<span class="cg-retrial-badge">重审成绩另记</span>' : '')
        + '</div>'
        + '<div class="cg-breakdown">' + breakdownHtml + '</div>'
        + flagsHtml
        + '<div class="cg-record-line">历史最高评价：<strong>' + esc(bestShown || "未考评")
        + '</strong>；已审次数：' + esc(Math.max(1, attempts)) + ' 次</div>'
        + '</div>';

      const previewHtml = '<details class="cg-brief-preview" open><summary><strong>侦办纪要与模型实录预览</strong></summary>'
        + '<div class="cg-brief-text">' + esc(this._briefSummaryText()) + '</div>'
        + '<div class="cg-cover-hint">生成特稿时将把本局行动顺序、线索、判词与诡计成败写入【玩家侦办与审理实录】，并对成文逐项校验覆盖；若有缺漏会自动定向补写一次。</div>'
        + '</details>';

      return '<div class="cg-reveal-box">'
        + '<div class="cg-reveal-verdict">' + verdictHeadline + '</div>'
        + '<div class="cg-reveal-row"><strong>你的判决：</strong>' + esc(sentenceText) + '</div>'
        + '<div class="cg-reveal-row"><strong>卷宗真相：</strong>真凶实为 <strong>' + esc(truth.culprit_name || "未知")
        + '</strong>；作案动机：' + esc(truth.motive_text || "—") + '</div>'
        + trickLine
        + deadlineRow
        + '<div class="cg-reveal-row"><strong>量刑参考：</strong>'
        + esc((evaluation.reference && evaluation.reference.tier_zh) || TIER_ZH[(evaluation.reference && evaluation.reference.tier)] || "—")
        + (evaluation.reference && evaluation.reference.band
          ? '（参考幅度 ' + esc(evaluation.reference.band[0]) + '–' + esc(evaluation.reference.band[1]) + '）'
          : '')
        + '</div>'
        + evalHtml
        + previewHtml
        + statusHtml
        + '<div style="display:flex;flex-wrap:wrap;gap:0.6rem;margin-top:1.1rem">'
        + '<button type="button" class="cg-btn cg-btn-primary" data-cg-generate' + (st.generating ? ' disabled' : '') + '>'
        + (st.generating ? '⏳ 正在按杂志管线撰写 5 板块特稿…' : '📰 生成本案特稿并加入 ' + esc(st.year) + ' 年杂志')
        + '</button>'
        + (!st.generatedRec
          ? '<button type="button" class="cg-btn" data-cg-replay' + (st.generating ? ' disabled' : '') + '>↺ 重新侦办此案</button>'
          : '')
        + (nextUnplayed
          ? '<button type="button" class="cg-btn" data-cg-next="' + esc(nextUnplayed.case_id) + '"' + (st.generating ? ' disabled' : '') + '>▶ 再接本年下一案（' + esc(nextUnplayed.summary.crime_zh) + '案）</button>'
          : '')
        + '</div>'
        + '</div>';
    },

    _validateRiders: function () {
      const st = this.state;
      if (!st) return { ok: true, riders: [] };
      const allowed = ((st.caseObj.ui && st.caseObj.ui.riders) || []).slice();
      const chosen = [];
      for (let i = 0; i < (st.riders || []).length; i++) {
        const r = String(st.riders[i] || "").trim();
        if (!r) continue;
        if (allowed.indexOf(r) < 0) {
          return { ok: false, error: "裁量事项不在本案允许范围内：" + r };
        }
        if (chosen.indexOf(r) < 0) chosen.push(r);
      }
      return { ok: true, riders: chosen };
    },

    _bindModalEvents: function (modal) {
      const self = this;
      const st = this.state;

      const closeBtn = modal.querySelector("[data-cg-close]");
      if (closeBtn) closeBtn.addEventListener("click", function () { self.close(); });

      modal.querySelectorAll("[data-cg-act]").forEach(function (btn) {
        btn.addEventListener("click", function () {
          const aid = btn.getAttribute("data-cg-act");
          if (st.generating || actionIds(st.actions).indexOf(aid) >= 0) return;
          st.actions.push(aid);
          self._saveDraft();
          self._renderModal();
        });
      });

      modal.querySelectorAll("[data-cg-arrest]").forEach(function (btn) {
        btn.addEventListener("click", function () {
          if (st.generating) return;
          st.arrestId = btn.getAttribute("data-cg-arrest");
          st.act = 2;
          self._saveDraft();
          self._renderModal();
        });
      });

      const unBtn = modal.querySelector("[data-cg-unsolved]");
      if (unBtn) {
        unBtn.addEventListener("click", function () {
          if (st.generating) return;
          st.arrestId = null;
          st.act = 3;
          self._saveDraft();
          self._renderModal();
        });
      }

      modal.querySelectorAll("[data-cg-guilty]").forEach(function (btn) {
        btn.addEventListener("click", function () {
          st.guilty = btn.getAttribute("data-cg-guilty") === "1";
          if (!st.guilty) st.riders = [];
          self._saveDraft();
          self._renderModal();
        });
      });

      modal.querySelectorAll("[data-cg-tier]").forEach(function (btn) {
        btn.addEventListener("click", function () {
          st.tier = btn.getAttribute("data-cg-tier");
          st.stepIdx = 2;
          self._saveDraft();
          self._renderModal();
        });
      });

      const slider = modal.querySelector("[data-cg-slider]");
      if (slider) {
        slider.addEventListener("input", function () {
          st.stepIdx = Number(slider.value);
          self._saveDraft();
          const c = st.caseObj;
          const acc = (c.suspects || []).find(function (s) { return s.id === st.arrestId; }) || c.suspects[0];
          const steps = ((c.sentencing[acc.id] || {})[st.tier] || {}).steps || [];
          const prev = modal.querySelector(".cg-sentence-preview");
          if (prev && steps[st.stepIdx]) prev.textContent = steps[st.stepIdx].sentence;
        });
      }

      modal.querySelectorAll("[data-cg-reason]").forEach(function (btn) {
        btn.addEventListener("click", function () {
          if (btn.disabled) return;
          const r = btn.getAttribute("data-cg-reason");
          const rt = (st.caseObj.reason_tags || []).find(function (x) { return x.label === r; });
          if (rt && rt.disabled) return;
          const i = st.reasons.indexOf(r);
          if (i >= 0) st.reasons.splice(i, 1);
          else if (st.reasons.length < 3) st.reasons.push(r);
          self._saveDraft();
          self._renderModal();
        });
      });

      modal.querySelectorAll("[data-cg-rider]").forEach(function (btn) {
        btn.addEventListener("click", function () {
          if (btn.disabled) return;
          const r = btn.getAttribute("data-cg-rider");
          const allowed = ((st.caseObj.ui && st.caseObj.ui.riders) || []);
          if (allowed.indexOf(r) < 0) {
            alert("该项裁量事项不在本案卷宗允许范围内。");
            return;
          }
          const i = st.riders.indexOf(r);
          if (i >= 0) st.riders.splice(i, 1);
          else st.riders.push(r);
          self._saveDraft();
          self._renderModal();
        });
      });

      const backBtn = modal.querySelector("[data-cg-back]");
      if (backBtn) {
        backBtn.addEventListener("click", function () {
          if (st.generating) return;
          st.act = 1;
          self._saveDraft();
          self._renderModal();
        });
      }

      const gavelBtn = modal.querySelector("[data-cg-gavel]");
      if (gavelBtn) {
        gavelBtn.addEventListener("click", function () {
          if (st.generating) return;
          const rv = self._validateRiders();
          if (!rv.ok) {
            alert(rv.error);
            return;
          }
          st.riders = rv.riders;
          // 过滤掉已失效（置灰）的判词理由
          const tagMap = {};
          (st.caseObj.reason_tags || []).forEach(function (rt) { tagMap[rt.label] = rt; });
          st.reasons = st.reasons.filter(function (r) {
            return tagMap[r] && !tagMap[r].disabled;
          });
          if (!st.reasons.length) st.reasons = ["依律常例"];
          st.act = 3;
          self._saveDraft();
          self._renderModal();
        });
      }

      const replayBtn = modal.querySelector("[data-cg-replay]");
      if (replayBtn) {
        replayBtn.addEventListener("click", function () {
          self.open(st.year, st.caseId, true);
        });
      }

      const nextBtn = modal.querySelector("[data-cg-next]");
      if (nextBtn) {
        nextBtn.addEventListener("click", function () {
          self.open(st.year, nextBtn.getAttribute("data-cg-next"), true);
        });
      }

      const genBtn = modal.querySelector("[data-cg-generate]");
      if (genBtn) {
        genBtn.addEventListener("click", function () { self._submitGenerate(); });
      }
    },

    _payloadActions: function (actions) {
      const ids = actionIds(actions);
      return ids.map(function (aid, idx) {
        const item = { seq: idx + 1, action_id: aid };
        if (aid.indexOf(":") >= 0) item.target_id = aid.split(":")[1];
        return item;
      });
    },

    _submitGenerate: function () {
      const self = this;
      const st = this.state;
      if (!st || st.generating) return;

      const rv = this._validateRiders();
      if (!rv.ok) {
        st.statusMsg = rv.error;
        st.statusType = "err";
        this._renderModal();
        return;
      }
      st.riders = rv.riders;

      st.generating = true;
      st.statusMsg = "正在连接本地服务并按杂志原管线撰写 5 板块特稿（拟题 → 案件卷宗 → 事实卡与要点提取 → 4节并发），请稍候约 30–90 秒…";
      st.statusType = "";
      this._renderModal();

      this.checkHealth().then(function (h) {
        if (!h.online) {
          st.generating = false;
          st.statusMsg = "未检测到本地服务（127.0.0.1:" + ((self.data && self.data.server_port) || 18360)
            + "）。请双击根目录「启动剧本工坊.bat」或保持「启动监控.bat」运行后再点击生成。";
          st.statusType = "err";
          self._renderModal();
          return;
        }
        let sev = 50;
        if (st.arrestId && st.guilty) {
          const step = selectedSentence(st.caseObj, st.arrestId, st.tier, st.stepIdx);
          if (step) sev = step.severity;
        }
        const payload = {
          folder: self.data.folder,
          year: st.year,
          case_id: st.caseId,
          actions: self._payloadActions(st.actions),
          arrest_id: st.arrestId,
          verdict: st.arrestId ? {
            guilty: st.guilty,
            tier: st.tier,
            severity: sev,
            reasons: st.reasons,
            riders: st.riders,
          } : {},
        };
        fetch(self.apiBase() + "/api/crime/generate", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        })
          .then(function (r) { return r.json(); })
          .then(function (j) {
            st.generating = false;
            if (!j || !j.ok) {
              st.statusMsg = "生成失败：" + String((j && j.error) || "未知错误").replace(/^生成失败\s*[:：]\s*/, "");
              st.statusType = "err";
              self._renderModal();
              return;
            }
            self.data.records[String(st.year)] = j.records || {};
            st.generatedRec = j.record;
            if (st.generatedRec && st.generatedRec.evaluation) {
              st.localEval = st.generatedRec.evaluation;
            }
            self._clearDraft(st.year, st.caseId);
            const cov = st.generatedRec && st.generatedRec.coverage;
            const covNote = cov && cov.ok === false
              ? "（成文覆盖校验仍有缺项，已记录待复核）"
              : ((cov && cov.ok) ? "（玩家实录覆盖校验通过）" : "");
            st.statusMsg = "特稿《" + ((j.record && j.record.title) || "罪案增刊")
              + "》已追加至 " + st.year + " 年杂志末尾并重建阅读页！" + covNote
              + (j.warning ? "（提示：" + j.warning + "）" : "");
            st.statusType = "ok";

            if (j.article_html && self.paperEl) {
              const card = self.paperEl.querySelector(".cg-entry-card");
              const oldWrap = self.paperEl.querySelector('[data-cg-appended="' + st.caseId + '"]');
              if (oldWrap) oldWrap.remove();
              const wrap = document.createElement("div");
              wrap.setAttribute("data-cg-appended", st.caseId);
              wrap.innerHTML = "<hr>" + j.article_html;
              if (card) self.paperEl.insertBefore(wrap, card);
              else self.paperEl.appendChild(wrap);
              self.mountCard(self.paperEl, st.year);
            }
            self._renderModal();
          })
          .catch(function (e) {
            st.generating = false;
            st.statusMsg = "请求异常：" + e;
            st.statusType = "err";
            self._renderModal();
          });
      });
    },

    /* 供离线测试/诊断读取的规则镜像 */
    mirror: {
      trickEval: trickEval,
      clueViewFor: clueViewFor,
      allClueViews: allClueViews,
      supportDetails: supportDetails,
      localEvaluation: localEvaluation,
      globalSupportProgress: globalSupportProgress,
    },
  };

  if (typeof window !== "undefined") window.CrimeGame = CrimeGame;
  if (typeof module !== "undefined" && module.exports) module.exports = CrimeGame;
})();
