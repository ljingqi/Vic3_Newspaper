/* 罪案与法网 · 互动侦审小游戏前端 v2 (assets/crime_game.js)
 * 三幕流程：第一幕 八房侦讯（房间移动 + 行动卡参数抽屉 + 短对话笔录）
 *          第二幕 公堂审理（角色配色堂录 + 铁案线四数值 + 14 项庭审行动 + 法官强权）
 *          第三幕 真相与评分卡 + 落印入志（侦讯笔录 / 法庭记录 / 案件影响 三节成稿）
 * 真值与评分全部在服务端会话计算；本地仅保存草稿（crime_draft_v3_<year>_<case_id>）。
 * 玩小游戏须双击根目录「启动审案游戏.bat」保持本地服务窗口开启；已成稿增刊支持纯离线阅读。
 */
(() => {
  "use strict";

  const SOLVE_ZH = {
    convicted: "破案定罪",
    acquitted: "无罪开释",
    unsolved: "悬案收束",
  };

  const ROLE_COLOR_CLASS = {
    ink: "cg-role-ink",
    teal: "cg-role-teal",
    crimson: "cg-role-crimson",
    ochre: "cg-role-ochre",
    indigo: "cg-role-indigo",
    brown: "cg-role-brown",
    violet: "cg-role-violet",
    gray: "cg-role-gray",
  };

  const ROLE_FALLBACK_COLOR = {
    defendant: "ink",
    defense: "teal",
    prosecutor: "crimson",
    witness: "ochre",
    coroner: "indigo",
    expert: "indigo",
    plaintiff: "brown",
    gentry: "violet",
    clerk: "gray",
  };

  const ROLE_FALLBACK_ZH = {
    defendant: "被告",
    defense: "刑名讼师",
    prosecutor: "控方幕友",
    witness: "证人",
    coroner: "仵作",
    expert: "专业鉴验官",
    plaintiff: "苦主",
    gentry: "观审士绅",
    clerk: "刑房书办",
  };

  const AXIS_ZH = {
    identity: "身份",
    time: "行踪",
    means: "手段物证",
    motive: "财货动机",
    network: "关系网络",
  };

  const TOPICS_RECON = ["行踪", "财货", "关系", "当日见闻"];
  const TOPICS_TRIAL = ["案发当夜行踪", "与事主旧怨", "财物去向", "供词前后出入"];
  const TONES = ["宽言", "官腔", "试探", "威吓"];
  const DRAFT_PREFIX = "crime_draft_v3_";

  const esc = (s) =>
    String(s == null ? "" : s).replace(/[&<>"']/g, (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])
    );

  const clampPct = (n) => Math.max(0, Math.min(100, Number(n) || 0));

  const genReqId = () =>
    Date.now().toString(36) + "-" + Math.random().toString(36).slice(2, 10);

  const mdInline = (s) =>
    esc(s)
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/\*([^*]+)\*/g, "<em>$1</em>");

  const mdToHtmlLite = (md) => {
    const lines = String(md || "").replace(/\r\n/g, "\n").split("\n");
    const out = [];
    let inList = false;
    const closeList = () => {
      if (inList) {
        out.push("</ul>");
        inList = false;
      }
    };
    lines.forEach((raw) => {
      const line = raw.trim();
      if (!line) {
        closeList();
        return;
      }
      if (/^###\s+/.test(line)) {
        closeList();
        out.push("<h3>" + mdInline(line.replace(/^###\s+/, "")) + "</h3>");
      } else if (/^##\s+/.test(line)) {
        closeList();
        out.push("<h2>" + mdInline(line.replace(/^##\s+/, "")) + "</h2>");
      } else if (/^####\s+/.test(line)) {
        closeList();
        out.push("<h4>" + mdInline(line.replace(/^####\s+/, "")) + "</h4>");
      } else if (/^-{3,}$/.test(line)) {
        closeList();
        out.push("<hr>");
      } else if (/^[-*]\s+/.test(line)) {
        if (!inList) {
          out.push("<ul>");
          inList = true;
        }
        out.push("<li>" + mdInline(line.replace(/^[-*]\s+/, "")) + "</li>");
      } else if (/^>\s?/.test(line)) {
        closeList();
        out.push("<blockquote>" + mdInline(line.replace(/^>\s?/, "")) + "</blockquote>");
      } else {
        closeList();
        out.push("<p>" + mdInline(line) + "</p>");
      }
    });
    closeList();
    return out.join("\n");
  };

  const splitDossierSections = (md) => {
    const txt = String(md || "");
    const out = { full: txt, "侦讯笔录": "", "法庭记录": "", "案件影响": "" };
    const re = /^###\s+(侦讯笔录|法庭记录|案件影响)\s*$/gm;
    const hits = [];
    let m = re.exec(txt);
    while (m) {
      hits.push({ title: m[1], start: m.index, headEnd: re.lastIndex });
      m = re.exec(txt);
    }
    hits.forEach((h, i) => {
      const end = i + 1 < hits.length ? hits[i + 1].start : txt.length;
      out[h.title] = txt.slice(h.headEnd, end).trim();
    });
    return out;
  };

  const barHtml = (label, val, max, cls, extraMark) => {
    const pct = max > 0 ? clampPct((Number(val) || 0) * 100 / max) : clampPct(val);
    const mark = extraMark != null
      ? '<span class="cg-bar-mark" style="left:' + clampPct(extraMark) + '%" title="刻度"></span>'
      : "";
    return (
      '<div class="cg-bar-row">' +
      '<span class="cg-bar-label">' + esc(label) + "</span>" +
      '<div class="cg-bar-track">' +
      '<div class="cg-bar-fill ' + esc(cls || "") + '" style="width:' + pct + '%"></div>' +
      mark +
      "</div>" +
      '<span class="cg-bar-val">' + esc(val) + (max && max !== 100 ? "/" + esc(max) : "") + "</span>" +
      "</div>"
    );
  };

  const G = {
    data: null,
    serverOnline: false,
    protocolOk: false,
    serverHint: "",
    checkingHealth: false,
    overlayEl: null,
    paperEl: null,
    sess: null,
    year: null,
    caseId: null,
    replayMode: false,
    replayMd: "",
    replayOutcome: null,
    replayTitle: "",
    activeRoomId: "room_scene",
    drawerActionId: null,
    drawer: { target_id: "", evidence_id: "", evidence_id2: "", topic: "", tone: "试探", torture_method: "", free_text: "" },
    rightTab: "turns",
    assistantInput: "",
    openHealthKey: "",
    courtLeftTab: "evidence",
    courtEvFilter: "all",
    expandedEvIds: {},
    arrestId: "",
    courtActionId: "t_question_defendant",
    courtDraft: {
      summon_target_id: "",
      pressure_target_id: "",
      present_target_id: "",
      evidence_id: "",
      ruling_mode: "exclude",
      topic: TOPICS_TRIAL[0],
      open_court: "公开",
      free_text: "",
    },
    verdictOpen: false,
    vDraft: {
      accused_id: "", guilty: true, tier: "standard", step: 0, reasons: ["依律常例"], riders: [],
      sentence_mode: "structured", sentence_form: "imprisonment", sentence_amount: 8,
      sentence_life: false, death_method: "斩决", extra_fine_months: 0,
      custom_sentence: "", custom_severity: 52,
    },
    vDraftTouched: false,
    docTab: "全文",
    articleMd: "",
    busy: false,
    pendingSkeleton: false,
    retryingTurnSeq: null,
    statusMsg: "",
    statusType: "",
    lastTones: {},
    reqToken: 0,
  };

  const draftKey = (year, caseId) => DRAFT_PREFIX + year + "_" + caseId;

  const readDraft = (year, caseId) => {
    try {
      const raw = localStorage.getItem(draftKey(year, caseId));
      return raw ? JSON.parse(raw) : null;
    } catch (e) {
      return null;
    }
  };

  const writeDraft = () => {
    if (!G.year || !G.caseId) return;
    try {
      localStorage.setItem(
        draftKey(G.year, G.caseId),
        JSON.stringify({
          session_id: (G.sess && G.sess.session_id) || "",
          draft_free_text: G.drawer.free_text || "",
          last_tones: G.lastTones || {},
        })
      );
    } catch (e) {}
  };

  const clearDraft = (year, caseId) => {
    try {
      localStorage.removeItem(draftKey(year, caseId));
    } catch (e) {}
  };

  const apiBase = () => {
    const port = (G.data && G.data.server_port) || 18360;
    if (typeof window !== "undefined" && window.location && /^https?:$/.test(window.location.protocol)) {
      return window.location.origin;
    }
    return "http://127.0.0.1:" + port;
  };

  const fetchJson = (url, opts, timeoutMs) => {
    const ctrl = typeof AbortController !== "undefined" ? new AbortController() : null;
    const timer = ctrl
      ? setTimeout(() => {
          try { ctrl.abort(); } catch (e) {}
        }, timeoutMs || 15000)
      : null;
    const o = Object.assign({ mode: "cors" }, opts || {});
    if (ctrl) o.signal = ctrl.signal;
    return fetch(url, o)
      .then((r) => r.json().then((j) => ({ status: r.status, body: j || {} })))
      .finally(() => {
        if (timer) clearTimeout(timer);
      });
  };

  const apiGet = (path) => fetchJson(apiBase() + path, { method: "GET" }, 6000);

  const apiPost = (path, payload, timeoutMs) =>
    fetchJson(
      apiBase() + path,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      },
      timeoutMs || 90000
    );

  const mutationBody = (extra) =>
    Object.assign(
      {
        folder: G.data && G.data.folder,
        year: G.year,
        case_id: G.caseId,
        session_id: G.sess && G.sess.session_id,
        seq: G.sess ? G.sess.seq : undefined,
        turn_request_id: genReqId(),
      },
      extra || {}
    );

  const checkHealth = () => {
    G.checkingHealth = true;
    return apiGet("/api/health")
      .then(({ body: j }) => {
        G.checkingHealth = false;
        G.serverOnline = Boolean(j && j.ok);
        G.protocolOk = Boolean(j && j.ok && Number(j.crime_protocol) === 2);
        G.serverHint = !G.serverOnline
          ? "未连接到本地服务"
          : (G.protocolOk ? "" : "本地服务仍在运行旧版脚本（缺少 v2 审案协议），需关闭旧窗口后重启");
        renderModalIfOpen();
        return G.protocolOk;
      })
      .catch(() => {
        G.checkingHealth = false;
        G.serverOnline = false;
        G.protocolOk = false;
        G.serverHint = "未连接到本地服务";
        renderModalIfOpen();
        return false;
      });
  };

  const applyMutationResult = (status, j, opts) => {
    G.busy = false;
    G.pendingSkeleton = false;
    G.retryingTurnSeq = null;
    if (j && j.session) {
      G.sess = j.session;
      if (G.sess.recon && G.sess.recon.room_id) G.activeRoomId = G.sess.recon.room_id;
      syncVerdictDraft();
    }
    if (status === 409) {
      G.statusMsg = (j && j.error) || "回合进度已与服务端同步为最新状态。";
      G.statusType = "warn";
      renderModalIfOpen();
      return false;
    }
    if (!j || !j.ok) {
      G.statusMsg = (j && j.error) || "操作未能完成，请调整参数后再试。";
      G.statusType = "err";
      renderModalIfOpen();
      return false;
    }
    if (j.already && j.article_md) G.articleMd = j.article_md;
    else if (j.article_md) G.articleMd = j.article_md;
    else if (G.sess && G.sess.result && G.sess.result.article_md) G.articleMd = G.sess.result.article_md;
    G.statusMsg = (opts && opts.okMsg) || "";
    G.statusType = "ok";
    writeDraft();
    renderModalIfOpen();
    if (opts && opts.onOk) opts.onOk(j);
    return true;
  };

  const runMutation = (path, extra, opts) => {
    if (G.busy) return Promise.resolve(false);
    if (!G.protocolOk) {
      G.statusMsg = "本地服务未就绪（" + (G.serverHint || "协议未就绪") + "），请双击「启动审案游戏.bat」后点击「重新连接」。";
      G.statusType = "err";
      renderModalIfOpen();
      return Promise.resolve(false);
    }
    const o = opts || {};
    G.busy = true;
    G.pendingSkeleton = Boolean(o.skeleton);
    G.retryingTurnSeq = o.retryTurnSeq || null;
    G.statusMsg = o.busyMsg || "正在处理，请稍候……";
    G.statusType = "";
    renderModalIfOpen();
    const token = G.reqToken;
    return apiPost(path, mutationBody(extra))
      .then(({ status, body: j }) => {
        if (token !== G.reqToken) return false;
        return applyMutationResult(status, j, o);
      })
      .catch((e) => {
        if (token !== G.reqToken) return false;
        G.busy = false;
        G.pendingSkeleton = false;
        G.retryingTurnSeq = null;
        G.serverOnline = false;
        G.protocolOk = false;
        G.serverHint = "本地服务连接中断";
        G.statusMsg = "与本地服务断开：" + e + "。请确认「启动审案游戏.bat」窗口保持开启。";
        G.statusType = "err";
        renderModalIfOpen();
        return false;
      });
  };

  const syncVerdictDraft = () => {
    const sess = G.sess;
    if (!sess || !sess.court) return;
    const court = sess.court;
    const pc = sess.public_case || {};
    if (!G.vDraftTouched || !G.vDraft.accused_id || G.vDraft.accused_id === "none") {
      G.vDraft.accused_id = court.arrest_id || "unsolved";
    }
    if (G.vDraft.accused_id !== "unsolved" && !(pc.suspects || []).some((s) => s.id === G.vDraft.accused_id)) {
      G.vDraft.accused_id = court.arrest_id || "unsolved";
    }
    const tiers = pc.allowed_tiers || ["standard"];
    if (tiers.indexOf(G.vDraft.tier) < 0) G.vDraft.tier = tiers.indexOf("standard") >= 0 ? "standard" : tiers[0];
  };

  const openCase = (year, caseId, forceNew) => {
    if (!G.data) return Promise.resolve(false);
    G.reqToken += 1;
    G.year = Number(year);
    G.caseId = String(caseId || "");
    const bundle = (G.data.years || {})[String(year)] || null;
    if (!G.caseId && bundle && bundle.cases && bundle.cases.length) G.caseId = bundle.cases[0].case_id;
    G.replayMode = false;
    G.articleMd = "";
    G.docTab = "全文";
    G.verdictOpen = false;
    G.drawerActionId = null;
    G.statusMsg = "";
    G.statusType = "";
    G.vDraft = {
      accused_id: "", guilty: true, tier: "standard", step: 0, reasons: ["依律常例"], riders: [],
      sentence_mode: "structured", sentence_form: "imprisonment", sentence_amount: 8,
      sentence_life: false, death_method: "斩决", extra_fine_months: 0,
      custom_sentence: "", custom_severity: 52,
    };
    G.vDraftTouched = false;
    G.openHealthKey = "";
    G.courtLeftTab = "evidence";
    G.courtEvFilter = "all";
    G.expandedEvIds = {};

    const draft = forceNew ? null : readDraft(year, G.caseId);
    G.drawer = {
      target_id: "",
      evidence_id: "",
      evidence_id2: "",
      topic: "",
      tone: "试探",
      torture_method: "",
      free_text: (draft && draft.draft_free_text) || "",
    };
    G.rightTab = "turns";
    G.assistantInput = "";
    G.courtActionId = "t_question_defendant";
    G.courtDraft = {
      summon_target_id: "",
      pressure_target_id: "",
      present_target_id: "",
      evidence_id: "",
      ruling_mode: "exclude",
      topic: TOPICS_TRIAL[0],
      open_court: "公开",
      free_text: "",
    };
    G.lastTones = (draft && draft.last_tones) || {};
    if (forceNew) clearDraft(year, G.caseId);

    ensureOverlay();
    renderModal();

    if (!G.protocolOk) {
      const rec = ((G.data.records || {})[String(year)] || {})[G.caseId];
      if (rec && rec.article_md) {
        openOfflineRecord(year, G.caseId);
        return Promise.resolve(true);
      }
      G.statusMsg = "侦审游玩需本地服务支持：" + (G.serverHint || "服务未连接");
      G.statusType = "err";
      renderModal();
      return Promise.resolve(false);
    }

    G.busy = true;
    G.statusMsg = forceNew ? "正在重开新局……" : "正在读取本局会话……";
    renderModal();
    return apiPost("/api/crime/session/start", {
      folder: G.data.folder,
      year: G.year,
      case_id: G.caseId,
      force_new: Boolean(forceNew),
      turn_request_id: genReqId(),
    })
      .then(({ status, body: j }) => {
        G.busy = false;
        if (!j || !j.ok || !j.session) {
          G.statusMsg = (j && j.error) || "开启会话失败";
          G.statusType = "err";
          renderModalIfOpen();
          return false;
        }
        G.sess = j.session;
        G.caseId = G.sess.case_id;
        if (G.sess.recon && G.sess.recon.room_id) G.activeRoomId = G.sess.recon.room_id;
        G.arrestId = (G.sess.recon && G.sess.recon.suspects && G.sess.recon.suspects[0] && G.sess.recon.suspects[0].id) || "";
        if (G.sess.result && G.sess.result.article_md) G.articleMd = G.sess.result.article_md;
        if (j.records) {
          if (!G.data.records) G.data.records = {};
          G.data.records[String(year)] = j.records;
        }
        syncVerdictDraft();
        G.statusMsg = j.resumed && !forceNew ? "已恢复本局上次的侦审进度。" : "新局已开启，先赴各处勘验讯问。";
        G.statusType = "ok";
        writeDraft();
        renderModalIfOpen();
        return true;
      })
      .catch((e) => {
        G.busy = false;
        G.serverOnline = false;
        G.protocolOk = false;
        G.serverHint = "本地服务连接中断";
        G.statusMsg = "连接本地服务失败：" + e + "，请检查「启动审案游戏.bat」窗口是否开启。";
        G.statusType = "err";
        renderModalIfOpen();
        return false;
      });
  };

  const openOfflineRecord = (year, caseId) => {
    const rec = ((G.data.records || {})[String(year)] || {})[caseId];
    if (!rec) return false;
    G.reqToken += 1;
    G.year = Number(year);
    G.caseId = caseId;
    G.replayMode = true;
    G.sess = null;
    G.replayMd = rec.article_md || "";
    G.articleMd = G.replayMd;
    G.replayOutcome = rec.outcome || {};
    G.replayTitle = rec.title || "罪案增刊";
    G.docTab = "全文";
    G.statusMsg = "正在离线阅读已落盘增刊（无需启动本地服务）。";
    G.statusType = "ok";
    ensureOverlay();
    renderModal();
    return true;
  };

  const roleMetaFor = (sess, roleKey) => {
    const court = (sess && sess.court) || {};
    const roster = court.court_roster || {};
    const entry = roster[roleKey];
    if (entry) {
      const color = entry.color || ROLE_FALLBACK_COLOR[roleKey] || "ink";
      return {
        colorClass: ROLE_COLOR_CLASS[color] || "cg-role-ink",
        label: entry.role_zh || ROLE_FALLBACK_ZH[roleKey] || roleKey,
      };
    }
    const color = ROLE_FALLBACK_COLOR[roleKey] || "ink";
    return { colorClass: ROLE_COLOR_CLASS[color] || "cg-role-ink", label: ROLE_FALLBACK_ZH[roleKey] || "堂上人员" };
  };

  const skeletonHtml = (text) =>
    '<div class="cg-skeleton-box">' +
    '<div class="cg-skel-line cg-skel-w60"></div>' +
    '<div class="cg-skel-line cg-skel-w90"></div>' +
    '<div class="cg-skel-line cg-skel-w75"></div>' +
    '<div class="cg-skel-note">' + esc(text || "模型正在斟酌台词，原句位置将自动替换……") + "</div>" +
    "</div>";

    const turnRepliesHtml = (replies) =>
    (replies || [])
      .map(
        (r) =>
          '<div class="cg-rep-line"><span class="cg-rep-name">' + esc(r.speaker_name || "当事人") + "</span>" +
          '<span class="cg-rep-text">' + esc(r.text || "") + "</span></div>"
      )
      .join("");

  const CAP_ZH = {
    consciousness: "意识",
    talking: "语言",
    moving: "移动",
    manipulation: "操作",
  };

  const healthCapColor = (pct) => {
    const v = Number(pct) || 0;
    if (v <= 0) return "cg-hc-dead";
    if (v < 40) return "cg-hc-poor";
    if (v < 80) return "cg-hc-warn";
    return "cg-hc-ok";
  };

  const healthPainColor = (pct) => {
    const v = Number(pct) || 0;
    if (v >= 80) return "cg-hc-dead";
    if (v >= 40) return "cg-hc-poor";
    if (v >= 15) return "cg-hc-warn";
    return "cg-hc-ok";
  };

  const renderHealthCard = (h, fallbackTitle) => {
    if (!h) return "";
    const title = h.name || fallbackTitle || "人物";
    const statusCls = "cg-hstat cg-hstat-" + esc(h.status || "healthy");
    if (!h.inspected) {
      return (
        '<div class="cg-rw-card cg-rw-uninspected">' +
        '<div class="cg-rw-head"><strong>' + esc(title) + (h.role_zh ? ' <small>' + esc(h.role_zh) + '</small>' : "") + '</strong>' +
        '<span class="' + statusCls + '">未勘验</span></div>' +
        '<p class="cg-muted">' + esc(h.note || "尚未开验格目，体表与体内创伤详情待验。") + "</p></div>"
      );
    }
    const caps = h.capacities || {};
    const capsHtml = h.dead
      ? '<div class="cg-rw-dead-note">生命体征已停止</div>'
      : ["consciousness", "talking", "moving", "manipulation"].map((ck) => {
          const val = caps[ck] != null ? Number(caps[ck]) : 100;
          return (
            '<div class="cg-rw-cap-row">' +
            '<span class="cg-rw-cap-lbl">' + esc(CAP_ZH[ck]) + '</span>' +
            '<div class="cg-rw-cap-bar"><div class="cg-rw-cap-fill ' + healthCapColor(val) + '" style="width:' + clampPct(val) + '%"></div></div>' +
            '<span class="cg-rw-cap-val">' + esc(val) + '%</span></div>'
          );
        }).join("");

    const groups = Array.isArray(h.groups) ? h.groups : [];
    const hediffHtml = groups.length
      ? groups.map((g) => {
          const itemsHtml = (g.items || []).map((it) => {
            const tagsHtml = (it.tags || []).map((tg) => {
              const tcls = tg === "致命伤" || tg === "流血" ? "cg-htag-red" : (tg === "已包扎" ? "cg-htag-ok" : (tg === "永久疤痕" ? "cg-htag-gray" : "cg-htag-warn"));
              return '<span class="cg-htag ' + tcls + '">' + esc(tg) + "</span>";
            }).join("");
            const meta = [it.cause ? "致伤源：" + it.cause : "", it.age_zh || "", it.pain_pct > 0 ? "痛+" + it.pain_pct + "%" : ""].filter(Boolean).join(" · ");
            return (
              '<div class="cg-rw-hediff cg-hcol-' + esc(it.color || "orange") + '">' +
              '<div class="cg-rw-hname"><span>' + esc(it.label) + '</span>' + tagsHtml + '</div>' +
              (meta ? '<div class="cg-rw-hmeta">' + esc(meta) + '</div>' : "") +
              '</div>'
            );
          }).join("");
          return (
            '<div class="cg-rw-group">' +
            '<div class="cg-rw-part">' + esc(g.part_zh || g.part) + '</div>' +
            '<div class="cg-rw-items">' + itemsHtml + '</div></div>'
          );
        }).join("")
      : '<div class="cg-muted cg-rw-clean">无活跃伤病与异常状况</div>';

    return (
      '<div class="cg-rw-card">' +
      '<div class="cg-rw-head"><strong>' + esc(title) + (h.role_zh ? ' <small>' + esc(h.role_zh) + '</small>' : "") + '</strong>' +
      '<span class="' + statusCls + '">' + esc(h.status_zh || "健康") + '</span></div>' +
      '<div class="cg-rw-cols">' +
      '<div class="cg-rw-left">' +
      '<div class="cg-rw-pain"><span>疼痛</span><strong class="' + healthPainColor(h.pain_pct) + '">' + esc(h.pain_label || "无") + (h.dead ? "" : " " + esc(h.pain_pct || 0) + "%") + '</strong></div>' +
      '<div class="cg-rw-caps">' + capsHtml + '</div>' +
      '<div class="cg-rw-bleed ' + (Number(h.bleed_pct_day) > 0 ? "is-bleeding" : "") + '">' + esc(h.bleed_label || "无流血") + '</div>' +
      '</div>' +
      '<div class="cg-rw-right">' + hediffHtml + '</div>' +
      '</div></div>'
    );
  };

  const healthBadgeChip = (h, key) => {
    if (!h) return "";
    const cls = "cg-hbadge cg-hstat-" + esc(h.status || "healthy");
    const isOpen = G.openHealthKey === key;
    return (
      '<button type="button" class="' + cls + '" data-cg-htoggle="' + esc(key) + '" title="点击展开/收起 RimWorld 风格健康卡">' +
      '🩺 ' + esc(h.short_badge || h.status_zh || "健康") + (isOpen ? " ▴" : " ▾") +
      "</button>"
    );
  };

  const previewStructuredSentence = (sc) => {
    const vd = G.vDraft;
    const form = vd.sentence_form || "imprisonment";
    const life = Boolean(vd.sentence_life);
    const amt = Number(vd.sentence_amount) || 0;
    const extraM = Number(vd.extra_fine_months) || 0;
    const fm = Number((sc && sc.fine_monthly) || 0);
    const unit = (sc && sc.unit) || "银两";
    const rate = Number((sc && sc.rate) || 1);
    const fmtFine = (m) => fm > 0 ? Math.max(1, Math.round(fm * m * rate)) + unit : "折合" + m + "个月薪资";
    let s = "";
    if (form === "death") s = "判处死刑（" + (vd.death_method || "斩决") + "）。";
    else if (form === "fine") s = "判处罚金" + fmtFine(Math.max(1, amt || 12)) + "。";
    else if (form === "corporal") s = "判处鞭笞杖责" + Math.max(10, amt || 50) + "下。";
    else if (form === "imprisonment") s = life ? "判处终身监禁。" : "判处监禁" + Math.max(1, amt || 8) + "年。";
    else if (form === "hard_labor") s = life ? "判处终身苦役。" : "判处苦役" + Math.max(1, amt || 6) + "年。";
    else if (form === "exile") s = life ? "判处终身流放。" : "判处流放" + Math.max(1, amt || 10) + "年。";
    else if (form === "customary_banish") s = "依宗族村社公议，判处放逐出籍。";
    else if (form === "slave_return") s = "交由主人或官府依奴律处置。";
    else s = "判处监禁" + Math.max(1, amt || 8) + "年。";
    if (extraM > 0 && form !== "fine") {
      s = s.replace(/。$/, "") + "，并处罚金" + fmtFine(extraM) + "。";
    }
    return s;
  };

  const renderServerBanner = () => {
    if (G.protocolOk) return "";
    return (
      '<div class="cg-srv-banner">' +
      "<div><strong>需启动本地服务才能游玩侦审</strong><br>" +
      esc(G.serverHint || "未连接到本地服务") +
      "。请双击项目根目录 <code>启动审案游戏.bat</code>，并在游玩期间保持该窗口开启（关闭窗口即停止服务）。" +
      (G.data && G.data.stale_years && G.data.stale_years.length
        ? "<br>另有旧版卷宗年份（" + esc(G.data.stale_years.join("、")) + "）需在存档生成新期报纸杂志后获得 v2 卷宗包。"
        : "") +
      "</div>" +
      '<button type="button" class="cg-btn cg-btn-sm cg-btn-primary" data-cg-act="reconnect" ' + (G.checkingHealth ? "disabled" : "") + ">" +
      (G.checkingHealth ? "连接中…" : "重新连接") +
      "</button></div>"
    );
  };

  const renderRecon = () => {
    const sess = G.sess;
    const r = sess.recon || {};
    const pc = sess.public_case || {};
    const summary = pc.summary || {};
    const rooms = r.rooms || [];
    const curRoom = rooms.find((rm) => rm.room_id === G.activeRoomId) || rooms.find((rm) => rm.room_id === r.room_id) || rooms[0];
    const evidence = r.evidence || [];
    const suspects = r.suspects || [];
    const witnesses = r.witnesses || [];
    const turns = r.investigation_turns || [];
    const moves = r.room_moves || [];

    const briefRows = ((pc.ui && pc.ui.brief_rows) || [])
      .slice(0, 4)
      .map((b) => '<div class="cg-brief-line"><b>' + esc(b.label) + "</b>：" + esc(b.text) + "</div>")
      .join("");

    const navHtml = rooms
      .map((rm) => {
        const isCur = curRoom && rm.room_id === curRoom.room_id;
        const cls = "cg-room-tab" + (isCur ? " active" : "") + (rm.locked ? " locked" : "");
        const dis = rm.locked || G.busy ? "disabled" : "";
        const emgBadge = rm.new_emergent_count > 0 ? ' <span class="cg-emg-dot">✨' + esc(rm.new_emergent_count) + "</span>" : "";
        return (
          '<button type="button" class="' + cls + '" data-cg-move="' + esc(rm.room_id) + '" ' + dis + ">" +
          '<span class="cg-room-ico">' + esc(rm.icon || "房") + "</span>" +
          '<span class="cg-room-txt"><strong>' + esc(rm.name) + emgBadge + "</strong>" +
          "<small>" + (rm.locked ? "灰锁 · " + esc(rm.lock_reason || "条件未满足") : esc(rm.subtitle || "")) + "</small></span>" +
          "</button>"
        );
      })
      .join("");

    let mainHtml = "";
    if (curRoom) {
      const visibleActs = (curRoom.actions || []).filter((a) => a.visible !== false);
      const cards = visibleActs
        .map((a) => {
          const open = G.drawerActionId === a.id;
          const isEmg = a.visibility === "emergent";
          const cls = "cg-act-card" + (!a.enabled ? " disabled" : "") + (open ? " open" : "") + (isEmg ? " cg-act-emergent" : "");
          const pills =
            '<span class="cg-pill">AP ' + esc(a.cost_ap) + "</span>" +
            (a.cost_funds ? '<span class="cg-pill">经费 ' + esc(a.cost_funds) + "</span>" : "") +
            (a.cost_mandate ? '<span class="cg-pill">手谕 ' + esc(a.cost_mandate) + "</span>" : "");
          const badgeHtml = a.badge
            ? '<span class="cg-tag ' + (isEmg ? "cg-badge-emergent" : "cg-badge-meta") + '">' + esc(isEmg ? "✨ " + a.badge : a.badge) + "</span>"
            : "";
          const canQuick = a.enabled && (a.target_kind || "none") === "none" && a.id !== "torture";
          const btnHtml = a.enabled
            ? '<div class="cg-act-btns">' +
              (canQuick ? '<button type="button" class="cg-btn cg-btn-sm cg-btn-primary" data-cg-quick-act="' + esc(a.id) + '" ' + (G.busy ? "disabled" : "") + ">一键执行</button>" : "") +
              '<button type="button" class="cg-btn cg-btn-sm ' + (canQuick || open ? "" : "cg-btn-primary") + '" data-cg-drawer="' + esc(a.id) + '" ' + (G.busy ? "disabled" : "") + ">" +
              (open ? "收起参数" : (canQuick ? "附问话" : "设定行动")) + "</button></div>"
            : '<div class="cg-lock-reason">🔒 ' + esc(a.lock_reason || "条件未满足") + "</div>";
          return (
            '<div class="' + cls + '">' +
            '<div class="cg-act-head"><strong>' + esc(a.name) + '</strong><span class="cg-act-tags">' + badgeHtml + '<span class="cg-tag">' + esc(a.kind === "program" ? "程序" : "对话") + "</span></span></div>" +
            '<p class="cg-act-desc">' + esc(a.desc) + "</p>" +
            '<div class="cg-act-meta">' + pills + '<span class="cg-unlock">' + esc(a.unlock_label || "") + "</span></div>" +
            btnHtml +
            "</div>"
          );
        })
        .join("");

      mainHtml += '<div class="cg-panel"><h4 class="cg-h4">' + esc(curRoom.name) + " · 可采行动（" + visibleActs.length + " 项）</h4>" +
        '<div class="cg-act-grid">' + cards + "</div>";

      const selAct = visibleActs.find((a) => a.id === G.drawerActionId);
      if (selAct) mainHtml += renderReconDrawer(selAct, r);
      mainHtml += "</div>";
    }

    const transcriptHtml = turns
      .map((t) => {
        const isRetrying = G.busy && G.retryingTurnSeq != null && Number(t.turn_seq) === Number(G.retryingTurnSeq);
        return (
          '<div class="cg-turn-card">' +
          '<div class="cg-turn-head"><span class="cg-turn-no">笔录 #' + esc(t.turn_seq != null ? t.turn_seq : t.seq) + "</span>" +
          "<span>" + esc(t.room_zh || "") + " · " + esc(t.action_zh || "") + "</span>" +
          (t.mood ? '<span class="cg-tag">神色：' + esc(t.mood) + "</span>" : "") +
          (t.mode === "program" ? '<span class="cg-tag">程序裁定</span>' : "") +
          (t.fallback ? '<span class="cg-tag cg-tag-warn">本地兜底</span>' : "") +
          '<button type="button" class="cg-btn-link" data-cg-retry="' + esc(t.turn_seq != null ? t.turn_seq : t.seq) + '" ' + (G.busy ? "disabled" : "") + ">重说此句</button>" +
          "</div>" +
          (isRetrying
            ? skeletonHtml("正在请当事人换一种说法……")
            : (t.player_said ? '<div class="cg-player-said">' + esc(t.player_said) + "</div>" : "") + turnRepliesHtml(t.replies)) +
          (t.program_note ? '<div class="cg-program-note">笔录附记：' + esc(t.program_note) + "</div>" : "") +
          "</div>"
        );
      })
      .join("");

    const skeletonTail = G.pendingSkeleton ? '<div class="cg-turn-card cg-turn-new">' + skeletonHtml() + "</div>" : "";

    const evHtml = evidence.length
      ? evidence
          .map(
            (e) =>
              '<div class="cg-ev-item"><strong>' + esc(e.label) + "</strong>" +
              '<span class="cg-tag">' + esc(AXIS_ZH[e.axis] || e.axis || "证物") + "</span>" +
              '<span class="cg-tag">强度 ' + esc(e.strength != null ? e.strength : 1) + "</span>" +
              '<span class="cg-tag ' + (e.lawful ? "" : "cg-tag-warn") + '">' + (e.lawful ? "合法取得" : "瑕疵取证") + "</span>" +
              (e.fact_text ? "<small>" + esc(e.fact_text) + "</small>" : "") +
              "</div>"
          )
          .join("")
      : '<p class="cg-muted">证物袋尚空，先到案发现场或库房取证。</p>';

    const vicHealthHtml = r.victim_health
      ? '<div class="cg-sus-mini cg-vic-mini"><strong>事主 · ' + esc((r.case_pub && r.case_pub.victim_name) || "受害者") + '</strong> ' +
        healthBadgeChip(r.victim_health, "victim") +
        (G.openHealthKey === "victim" ? renderHealthCard(r.victim_health, "事主健康") : "") +
        "</div>"
      : "";

    const susHtml = vicHealthHtml + suspects
      .map((s) => {
        const hk = "s:" + s.id;
        return (
          '<div class="cg-sus-mini"><strong>' + esc(s.name) + "</strong> <small>" + esc(s.job_zh || "") + "</small>" +
          '<div class="cg-sus-tags"><span class="cg-tag">心防：' + esc(s.open_label || "戒备") + "</span>" +
          (s.confessed ? '<span class="cg-tag cg-tag-ok">已招供</span>' : "") +
          (s.alibi_refuted ? '<span class="cg-tag cg-tag-warn">谎言被戳</span>' : "") +
          (s.surveilled ? '<span class="cg-tag">盯梢中</span>' : "") +
          (s.alibi_verified ? '<span class="cg-tag">行踪已核</span>' : "") +
          healthBadgeChip(s.health, hk) +
          "</div>" +
          (G.openHealthKey === hk ? renderHealthCard(s.health, s.name) : "") +
          "</div>"
        );
      })
      .join("");

    const assaultedWits = witnesses.filter((w) => w.assaulted || (w.health && w.health.status === "impaired"));
    const witHealthStrip = assaultedWits.length
      ? '<div class="cg-wit-alert-box"><strong>证人健康警示：</strong>' +
        assaultedWits.map((w) => {
          const hk = "w:" + w.id;
          return (
            '<div class="cg-sus-mini"><strong>' + esc(w.name) + '</strong> <small>' + esc(w.role_zh || "") + '</small> ' +
            healthBadgeChip(w.health, hk) +
            (G.openHealthKey === hk ? renderHealthCard(w.health, w.name) : "") +
            "</div>"
          );
        }).join("") +
        "</div>"
      : "";

    const arrestOpts = suspects
      .map(
        (s) =>
          '<option value="' + esc(s.id) + '"' + (G.arrestId === s.id ? " selected" : "") + ">" +
          esc(s.name) + "（" + esc(s.job_zh || "嫌疑人") + "）</option>"
      )
      .join("");

    const astTurns = r.assistant_turns || [];
    const astHtml = astTurns.length
      ? astTurns
          .map(
            (at) =>
              '<div class="cg-turn-card cg-ast-card">' +
              '<div class="cg-turn-head"><span class="cg-turn-no">' + esc(at.mode_label || "师爷参谋") + "</span>" +
              (at.ts ? '<span class="cg-muted">' + esc(String(at.ts).slice(11)) + "</span>" : "") + "</div>" +
              (at.question ? '<div class="cg-player-said">问：' + esc(at.question) + "</div>" : "") +
              '<div class="cg-ast-reply">' + esc(at.reply || "").replace(/\n/g, "<br>") + "</div></div>"
          )
          .join("")
      : '<p class="cg-muted">我是你的贴身刑名师爷，向我问话<b>不消耗行动点</b>。可点上方三个快捷按钮秒得分析，或在下方自由提问。</p>';

    const rightSideHtml = G.rightTab === "assistant"
      ? '<div class="cg-ast-quick">' +
        '<button type="button" class="cg-btn cg-btn-sm" data-cg-ast-mode="suspects" ' + (G.busy ? "disabled" : "") + ">理一理嫌疑人</button>" +
        '<button type="button" class="cg-btn cg-btn-sm" data-cg-ast-mode="next_step" ' + (G.busy ? "disabled" : "") + ">下一步查啥</button>" +
        '<button type="button" class="cg-btn cg-btn-sm" data-cg-ast-mode="combine" ' + (G.busy ? "disabled" : "") + ">证物组合提示</button>" +
        "</div>" +
        '<div class="cg-turns-list cg-chat-stream" data-cg-stream="assistant" data-turn-count="' + astTurns.length + '">' +
        astHtml + (G.pendingSkeleton ? skeletonHtml("师爷正在翻阅公开卷宗思考……") : "") + "</div>" +
        '<div class="cg-ast-input-bar">' +
        '<textarea class="cg-textarea" rows="2" maxlength="160" placeholder="向师爷自由提问（0 AP，如：谁的不在场最有疑问？）" data-cg-afield="question">' + esc(G.assistantInput || "") + "</textarea>" +
        '<button type="button" class="cg-btn cg-btn-sm cg-btn-primary" data-cg-act="ast-send" ' + (G.busy ? "disabled" : "") + ">请教师爷（0 AP）</button></div>"
      : '<div class="cg-turns-list cg-chat-stream" data-cg-stream="recon" data-turn-count="' + turns.length + '">' +
        (transcriptHtml || '<p class="cg-muted">尚未开问，先在中间选择一处行动。</p>') + skeletonTail + "</div>";

    return (
      '<div class="cg-brief-box">' +
      '<div class="cg-brief-main">' + esc(summary.public_brief || "") + "</div>" + briefRows +
      "</div>" +
      '<div class="cg-meters">' +
      barHtml("行动点 AP", r.ap, r.max_ap, "cg-fill-ap") +
      barHtml("经费", r.funds, 60, "cg-fill-funds") +
      barHtml("手谕额度", r.mandate, 70, "cg-fill-mandate") +
      barHtml("地方动荡", r.unrest, 100, "cg-fill-unrest") +
      "</div>" +
      '<div class="cg-recon-layout">' +
      '<aside class="cg-room-nav"><div class="cg-nav-title">本案场所（' + rooms.length + " 处 · 换房 0 AP）</div>" + navHtml + "</aside>" +
      '<div class="cg-recon-main">' + mainHtml +
      '<div class="cg-side-strip">' +
      '<div class="cg-side-box"><div class="cg-box-head"><h4>证物袋（' + evidence.length + "）</h4>" +
      (evidence.length >= 2 ? '<button type="button" class="cg-btn cg-btn-sm" data-cg-act="goto-combine" ' + (G.busy ? "disabled" : "") + ">证物印证合卷</button>" : "") +
      "</div>" + evHtml + "</div>" +
      '<div class="cg-side-box"><h4>在押与涉案人（点🩺看健康）</h4>' + susHtml + witHealthStrip + "</div>" +
      '<div class="cg-side-box cg-arrest-box"><h4>缉拿开庭</h4>' +
      '<p class="cg-muted">缉拿后将结束侦察，进入公堂审理。若线索不足也可存疑收束。</p>' +
      '<select class="cg-select" data-cg-field="arrest_id">' + arrestOpts + "</select>" +
      '<button type="button" class="cg-btn cg-btn-primary" data-cg-act="arrest" ' + (G.busy ? "disabled" : "") + ">缉拿此人并升堂</button>" +
      '<button type="button" class="cg-btn cg-btn-sm" data-cg-act="arrest-unsolved" ' + (G.busy ? "disabled" : "") + ">存疑不拿人（审悬案堂）</button>" +
      '<button type="button" class="cg-btn-link" data-cg-act="unsolved-direct" ' + (G.busy ? "disabled" : "") + ">直接以悬案收束归档（无需过堂）</button>" +
      (moves.length ? '<p class="cg-muted cg-moves-note">已换房 ' + moves.length + " 次</p>" : "") +
      "</div></div></div>" +
      '<aside class="cg-panel cg-chat-side"><div class="cg-chat-head">' +
      '<div class="cg-side-tabs">' +
      '<button type="button" class="cg-side-tab' + (G.rightTab !== "assistant" ? " active" : "") + '" data-cg-rtab="turns">侦讯笔录（' + turns.length + "）</button>" +
      '<button type="button" class="cg-side-tab' + (G.rightTab === "assistant" ? " active" : "") + '" data-cg-rtab="assistant">💬 问师爷（0 AP）</button>' +
      "</div>" +
      '<button type="button" class="cg-btn cg-btn-sm" data-cg-act="scroll-chat-bottom">最新</button></div>' +
      rightSideHtml + "</aside>" +
      "</div>"
    );
  };

  const renderReconDrawer = (act, r) => {
    const d = G.drawer;
    const tk = act.target_kind || "none";
    const evList = r.evidence || [];
    const susList = r.suspects || [];
    const witList = r.witnesses || [];
    let targetHtml = "";
    const needSuspect = tk === "suspect" || tk === "suspect_evidence" || tk === "suspect_opt";
    if (needSuspect) {
      if (tk !== "suspect_opt" && susList.length && !susList.some((s) => s.id === d.target_id)) {
        d.target_id = susList[0].id;
      }
      const optHead = tk === "suspect_opt" ? '<option value="">（全案通查 / 不指定特定人）</option>' : "";
      const opts = susList
        .map((s) => {
          const mark = act.id === "safe_ask_informant" && (s.surveilled || s.has_surveil_log) ? "（盯梢中）" : "";
          return '<option value="' + esc(s.id) + '"' + (d.target_id === s.id ? " selected" : "") + ">" + esc(s.name) + " · " + esc(s.job_zh || "") + mark + "</option>";
        })
        .join("");
      targetHtml =
        '<label class="cg-field"><span>讯问/行动对象（' + (tk === "suspect_opt" ? "可选" : "必选") + "）：</span>" +
        '<select class="cg-select" data-cg-field="target_id">' + optHead + opts + "</select></label>";
    } else if (tk === "witness") {
      if (witList.length && !witList.some((w) => w.id === d.target_id)) {
        d.target_id = witList[0].id;
      }
      const optHead = witList.length ? "" : '<option value="">（暂无证人）</option>';
      const opts = witList
        .map((w) => '<option value="' + esc(w.id) + '"' + (d.target_id === w.id ? " selected" : "") + ">" + esc(w.name) + " · " + esc(w.role_zh || w.job_zh || "") + (w.fear_label === "神色慌张" ? "（受惊）" : "") + "</option>")
        .join("");
      targetHtml =
        '<label class="cg-field"><span>寻访证人（必选）：</span>' +
        '<select class="cg-select" data-cg-field="target_id">' + optHead + opts + "</select></label>";
    }

    const evSelect = (field, label, optional) => {
      if (!optional && evList.length && !evList.some((e) => e.eid === d[field])) {
        d[field] = evList[0].eid;
      }
      const optHead = optional
        ? '<option value="">（由程序择优选取）</option>'
        : (evList.length ? "" : '<option value="">（暂无证物）</option>');
      return (
        '<label class="cg-field"><span>' + esc(label) + "：</span>" +
        '<select class="cg-select" data-cg-field="' + esc(field) + '">' + optHead +
        evList.map((e) => '<option value="' + esc(e.eid) + '"' + (d[field] === e.eid ? " selected" : "") + ">" + esc(e.label) + "</option>").join("") +
        "</select></label>"
      );
    };

    let evHtml = "";
    let sameEvWarn = false;
    if (tk === "suspect_evidence") {
      evHtml = evSelect("evidence_id", "对质证物（必选）", false);
    } else if (tk === "evidence_opt") {
      evHtml = evSelect("evidence_id", "送检证物", true);
    } else if (tk === "two_evidence_opt") {
      if (evList.length >= 2) {
        if (!evList.some((e) => e.eid === d.evidence_id)) d.evidence_id = evList[0].eid;
        if (!evList.some((e) => e.eid === d.evidence_id2) || d.evidence_id2 === d.evidence_id) {
          const other = evList.find((e) => e.eid !== d.evidence_id);
          if (other) d.evidence_id2 = other.eid;
        }
      }
      sameEvWarn = Boolean(d.evidence_id && d.evidence_id2 && d.evidence_id === d.evidence_id2);
      evHtml = evSelect("evidence_id", "第一件证物（必选）", false) + evSelect("evidence_id2", "第二件证物（必选）", false);
    }

    const usesTopic = Boolean(act.uses_topic || (Array.isArray(act.topics) && act.topics.length));
    const topics = Array.isArray(act.topics) && act.topics.length ? act.topics : TOPICS_RECON;
    const topicHtml = usesTopic
      ? '<label class="cg-field"><span>问点话题：</span><select class="cg-select" data-cg-field="topic">' +
        topics.map((t) => '<option value="' + esc(t) + '"' + (d.topic === t ? " selected" : "") + ">" + esc(t) + "</option>").join("") +
        "</select></label>"
      : "";

    let tortureHtml = "";
    if (act.id === "torture" && Array.isArray(act.methods)) {
      const firstOk = act.methods.find((m) => m.enabled);
      if (!d.torture_method || !act.methods.some((m) => m.id === d.torture_method && m.enabled)) {
        d.torture_method = firstOk ? firstOk.id : (act.methods[0] && act.methods[0].id) || "";
      }
      tortureHtml =
        '<div class="cg-field"><span>选择逼供方式（每次必撬出至少一条可核查真情报）：</span>' +
        '<div class="cg-torture-grid">' +
        act.methods
          .map((m) => {
            const sel = d.torture_method === m.id;
            const markTag = m.leaves_marks ? '<span class="cg-tag cg-tag-warn">留外伤</span>' : '<span class="cg-tag cg-tag-ok">无外伤</span>';
            const secTag = m.secret_only ? '<span class="cg-tag cg-badge-meta">秘密警察</span>' : "";
            const costStr = (m.funds ? "经费" + m.funds + " " : "") + (m.mandate ? "手谕" + m.mandate + " " : "") + "动荡+" + m.unrest;
            return (
              '<button type="button" class="cg-tmethod-btn' + (sel ? " active" : "") + (!m.enabled ? " disabled" : "") + '" data-cg-torture-method="' + esc(m.id) + '" ' + (!m.enabled ? "disabled" : "") + ">" +
              '<div class="cg-tmethod-top"><strong>' + esc(m.name) + "</strong><span>" + secTag + markTag + "</span></div>" +
              '<div class="cg-tmethod-desc">' + esc(m.desc) + "</div>" +
              '<div class="cg-tmethod-meta">' + esc(costStr) + (m.enabled ? "" : " · 🔒 " + esc(m.lock_reason || "未解锁")) + "</div>" +
              "</button>"
            );
          })
          .join("") +
        "</div></div>";
    }

    const usesTone = Boolean(act.uses_tone);
    const toneHtml = usesTone
      ? '<div class="cg-field"><span>问话语气：</span><div class="cg-tone-row">' +
        TONES.map(
          (t) =>
            '<button type="button" class="cg-tone-btn' + ((d.tone || "试探") === t ? " active" : "") + '" data-cg-tone="' + esc(t) + '">' + esc(t) + "</button>"
        ).join("") +
        "</div></div>"
      : "";

    const usesFreeText = act.uses_free_text !== false;
    const freeLabel = act.kind === "program"
      ? "自由补充问话（选填，留空则直接程序办结，≤120 字，已写 " + String(d.free_text || "").length + " 字）："
      : "自由补充问话（≤120 字，已写 " + String(d.free_text || "").length + " 字）：";
    const freeHtml = usesFreeText
      ? '<label class="cg-field"><span>' + freeLabel + "</span>" +
        '<textarea class="cg-textarea" rows="2" maxlength="120" placeholder="可写下具体追问、威吓措辞或安抚话术……" data-cg-field="free_text">' + esc(d.free_text || "") + "</textarea></label>"
      : "";

    const gridInner = targetHtml + evHtml + topicHtml;
    const runDisabled = G.busy || !act.enabled || sameEvWarn;
    return (
      '<div class="cg-drawer">' +
      '<div class="cg-drawer-head"><strong>' + esc(act.name) + ' 参数</strong><span class="cg-muted">AP ' + esc(act.cost_ap) + " · 经费 " + esc(act.cost_funds) + " · 手谕 " + esc(act.cost_mandate) + "</span></div>" +
      (gridInner ? '<div class="cg-drawer-grid">' + gridInner + "</div>" : "") +
      tortureHtml +
      toneHtml +
      freeHtml +
      (sameEvWarn ? '<div class="cg-lock-reason">请选择两件不同的证物后再印证合卷。</div>' : "") +
      '<div class="cg-drawer-btns"><button type="button" class="cg-btn cg-btn-primary" data-cg-act="run-recon" ' + (runDisabled ? "disabled" : "") + ">" + (usesFreeText ? "执行行动并听取回应" : "执行行动") + "</button>" +
      '<button type="button" class="cg-btn cg-btn-sm" data-cg-act="close-drawer">取消</button></div>' +
      "</div>"
    );
  };

  const renderCourt = () => {
    const sess = G.sess;
    const c = sess.court || {};
    const v = sess.verdict || {};
    const bars = c.bars || {};
    const flags = c.flags || {};
    const turns = c.court_turns || [];
    const acts = c.actions || [];
    const pc = sess.public_case || {};

    const barsHtml =
      '<div class="cg-panel"><h4 class="cg-h4">堂上局势与铁案线</h4>' +
      barHtml("呈堂证明力", bars.proof, 100, "cg-fill-proof", c.iron_proof) +
      barHtml("合法证明力", bars.proof_lawful, 100, "cg-fill-lawful", c.iron_proof) +
      barHtml("辩方声势", bars.defense_power, 100, "cg-fill-defense") +
      barHtml("士绅观感", bars.gentry, 100, "cg-fill-gentry") +
      barHtml("堂上秩序", bars.order, 100, "cg-fill-order") +
      '<div class="cg-iron-note">铁案线 = ' + esc(c.iron_proof) + "（红线刻度）；当前最早落槌第 " + esc(c.early_turn) + " 轮，堂期上限 " + esc(c.max_turns) + " 轮。</div>" +
      (flags.authoritarian_used ? '<div class="cg-flag-warn">本庭已动用法官强权：士绅观感受损，最早落槌提前至第 ' + esc(c.early_turn) + " 轮。</div>" : "") +
      "</div>";

    const normalActs = acts.filter((a) => !Object.prototype.hasOwnProperty.call(a, "power_reason"));
    const judgeActs = acts.filter((a) => Object.prototype.hasOwnProperty.call(a, "power_reason"));

    const actCardHtml = (a) => {
      const sel = G.courtActionId === a.id;
      const isQuick = Boolean(a.quick_exec);
      const isProg = Boolean(isQuick || a.extra_field === "open_court" || a.evidence_kind === "ruling" || a.uses_free_text === false);
      const typeTag = '<span class="cg-tag">' + (isProg ? "程序" : "对话") + "</span>";
      const btnArea = a.enabled
        ? (isQuick
            ? '<div class="cg-act-btns">' +
              '<button type="button" class="cg-btn cg-btn-sm cg-btn-primary" data-cg-quick-court="' + esc(a.id) + '" ' + (G.busy ? "disabled" : "") + ">一键执行</button>" +
              '<button type="button" class="cg-btn cg-btn-sm" data-cg-court-act="' + esc(a.id) + '" ' + (G.busy ? "disabled" : "") + ">" + (sel ? "已选中" : "查看说明") + "</button></div>"
            : '<button type="button" class="cg-btn cg-btn-sm ' + (sel ? "cg-btn-primary" : "") + '" data-cg-court-act="' + esc(a.id) + '" ' + (G.busy ? "disabled" : "") + ">" + (sel ? "已选中（见下方执行栏）" : "选此行动") + "</button>")
        : '<div class="cg-lock-reason">🔒 ' + esc(a.lock_reason || "暂不可用") + "</div>";
      return (
        '<div class="cg-t-act' + (!a.enabled ? " disabled" : "") + (sel ? " selected" : "") + '">' +
        '<div class="cg-act-head"><strong>' + esc(a.name) + '</strong><span class="cg-act-tags">' + typeTag + '<span class="cg-tag">第 ' + esc(a.min_turn) + " 轮起</span></span></div>" +
        '<p class="cg-act-desc">' + esc(a.desc) + "</p>" +
        btnArea +
        (Object.prototype.hasOwnProperty.call(a, "power_reason") && a.power_reason
          ? '<div class="cg-power-note">法源：' + esc(a.power_reason) + "</div>"
          : "") +
        "</div>"
      );
    };

    let curAct = acts.find((a) => a.id === G.courtActionId && a.enabled)
      || normalActs.find((a) => a.enabled)
      || acts.find((a) => a.enabled)
      || acts[0];
    if (curAct && G.courtActionId !== curAct.id) G.courtActionId = curAct.id;

    let execBarHtml = "";
    if (curAct) {
      const cd = G.courtDraft;
      const targetKind = curAct.target_kind || "none";
      const evKind = curAct.evidence_kind || "none";
      const extraField = curAct.extra_field || "";
      const usesTopic = Boolean(curAct.uses_topic);
      const usesFreeText = curAct.uses_free_text !== false;
      const allEvs = c.evidence || [];
      const evLabelOf = (e) => {
        const flagsArr = [];
        if (e.presented) flagsArr.push("已呈堂");
        if (e.unlawful_ev) flagsArr.push("瑕疵");
        if (e.ruled_excluded) flagsArr.push("已排除");
        return e.label + (flagsArr.length ? "（" + flagsArr.join("·") + "）" : "");
      };

      let fieldsHtml = "";
      if (targetKind === "pressure") {
        const pTargets = Array.isArray(c.pressure_targets) ? c.pressure_targets : [];
        if (pTargets.length && !pTargets.some((t) => t.id === cd.pressure_target_id)) {
          cd.pressure_target_id = pTargets[0].id;
        }
        fieldsHtml +=
          '<label class="cg-field"><span>震慑对象（必选）：</span><select class="cg-select" data-cg-cfield="pressure_target_id">' +
          pTargets.map((t) => '<option value="' + esc(t.id) + '"' + (cd.pressure_target_id === t.id ? " selected" : "") + ">" + esc(t.label) + "</option>").join("") +
          "</select></label>";
      } else if (targetKind === "summon") {
        const sTargets = Array.isArray(c.summon_targets) && c.summon_targets.length
          ? c.summon_targets
          : [{ id: "expert", label: "专业鉴验官到堂" }];
        if (sTargets.length && !sTargets.some((t) => t.id === cd.summon_target_id)) {
          cd.summon_target_id = sTargets[0].id;
        }
        fieldsHtml +=
          '<label class="cg-field"><span>传唤对象：</span><select class="cg-select" data-cg-cfield="summon_target_id">' +
          sTargets.map((st) => '<option value="' + esc(st.id) + '"' + (cd.summon_target_id === st.id ? " selected" : "") + ">" + esc(st.label) + "</option>").join("") +
          "</select></label>";
      } else if (targetKind === "present") {
        const prTargets = Array.isArray(c.present_targets) ? c.present_targets : [];
        if (prTargets.length && !prTargets.some((t) => t.id === cd.present_target_id)) {
          cd.present_target_id = prTargets[0].id;
        }
        fieldsHtml +=
          '<label class="cg-field"><span>指明对象：</span><select class="cg-select" data-cg-cfield="present_target_id">' +
          prTargets.map((t) => '<option value="' + esc(t.id) + '"' + (cd.present_target_id === t.id ? " selected" : "") + ">" + esc(t.label) + "</option>").join("") +
          "</select></label>";
      }

      if (evKind === "required") {
        if (allEvs.length && !allEvs.some((e) => e.eid === cd.evidence_id)) {
          const unp = allEvs.find((e) => !e.presented);
          cd.evidence_id = (unp || allEvs[0]).eid;
        }
        fieldsHtml +=
          '<label class="cg-field"><span>呈堂证物（必选）：</span><select class="cg-select" data-cg-cfield="evidence_id">' +
          (allEvs.length
            ? allEvs.map((e) => '<option value="' + esc(e.eid) + '"' + (cd.evidence_id === e.eid ? " selected" : "") + ">" + esc(evLabelOf(e)) + "</option>").join("")
            : '<option value="">（尚无证物）</option>') +
          "</select></label>";
      } else if (evKind === "optional") {
        fieldsHtml +=
          '<label class="cg-field"><span>选用证物（可选）：</span><select class="cg-select" data-cg-cfield="evidence_id"><option value="">（由程序择优匹配）</option>' +
          allEvs.map((e) => '<option value="' + esc(e.eid) + '"' + (cd.evidence_id === e.eid ? " selected" : "") + ">" + esc(evLabelOf(e)) + "</option>").join("") +
          "</select></label>";
      } else if (evKind === "ruling") {
        if (allEvs.length && !allEvs.some((e) => e.eid === cd.evidence_id)) {
          const flaw = allEvs.find((e) => e.unlawful_ev || e.ruled_excluded);
          cd.evidence_id = (flaw || allEvs[0]).eid;
        }
        const rm = cd.ruling_mode === "admit" ? "admit" : "exclude";
        cd.ruling_mode = rm;
        fieldsHtml +=
          '<label class="cg-field"><span>裁定证物（必选）：</span><select class="cg-select" data-cg-cfield="evidence_id">' +
          (allEvs.length
            ? allEvs.map((e) => '<option value="' + esc(e.eid) + '"' + (cd.evidence_id === e.eid ? " selected" : "") + ">" + esc(evLabelOf(e)) + "</option>").join("")
            : '<option value="">（尚无证物）</option>') +
          "</select></label>" +
          '<label class="cg-field"><span>裁定结果：</span><select class="cg-select" data-cg-cfield="ruling_mode">' +
          '<option value="admit"' + (rm === "admit" ? " selected" : "") + ">准予采信入卷</option>" +
          '<option value="exclude"' + (rm === "exclude" ? " selected" : "") + ">当庭排除堂外</option>" +
          "</select></label>";
      }

      if (extraField === "open_court") {
        fieldsHtml +=
          '<label class="cg-field"><span>审理方式：</span><select class="cg-select" data-cg-cfield="open_court">' +
          ["公开", "秘密"].map((m) => '<option value="' + m + '"' + (cd.open_court === m ? " selected" : "") + ">" + (m === "公开" ? "公开审理（允许街坊旁听）" : "秘密审理（闭门核证）") + "</option>").join("") +
          "</select></label>";
      }

      if (usesTopic) {
        const topics = (c.topics_court && c.topics_court.length ? c.topics_court : TOPICS_TRIAL);
        fieldsHtml +=
          '<label class="cg-field"><span>讯问方向：</span><select class="cg-select" data-cg-cfield="topic">' +
          topics.map((t) => '<option value="' + esc(t) + '"' + (cd.topic === t ? " selected" : "") + ">" + esc(t) + "</option>").join("") +
          "</select></label>";
      }

      let fixedTargetTag = "";
      if (curAct.id === "t_question_defendant" || curAct.id === "t_induce" || curAct.id === "t_judge_burden_shift") {
        if (c.arrested_name) fixedTargetTag = '<span class="cg-tag">对象：被告 · ' + esc(c.arrested_name) + "</span>";
      } else if (curAct.id === "t_judge_gag_defense") {
        const counsel = ((c.court_roster || {}).defense || {}).name || "刑名讼师";
        fixedTargetTag = '<span class="cg-tag">对象：刑名讼师 · ' + esc(counsel) + "</span>";
      }

      const freeHtml = usesFreeText
        ? '<label class="cg-field"><span>主审堂谕 / 补充指令（选填，≤120 字）：</span>' +
          '<textarea class="cg-textarea" rows="2" maxlength="120" placeholder="写下你对被告、讼师或证人的当庭问话……" data-cg-cfield="free_text">' + esc(cd.free_text || "") + "</textarea></label>"
        : "";

      const descOnlyHtml = (!fieldsHtml && !freeHtml)
        ? '<p class="cg-act-desc">' + esc(curAct.desc) + "</p>"
        : "";

      execBarHtml =
        '<div class="cg-drawer cg-court-exec">' +
        '<div class="cg-drawer-head"><strong>本轮执行：' + esc(curAct.name) + '</strong><span class="cg-act-tags">' + fixedTargetTag + '<span class="cg-tag">第 ' + esc((c.turns_done || 0) + 1) + " 轮 / 上限 " + esc(c.max_turns) + "</span></span></div>" +
        (fieldsHtml ? '<div class="cg-drawer-grid">' + fieldsHtml + "</div>" : "") +
        freeHtml +
        descOnlyHtml +
        '<div class="cg-drawer-btns"><button type="button" class="cg-btn cg-btn-primary" data-cg-act="run-trial" ' + (G.busy || !curAct.enabled ? "disabled" : "") + ">击鼓升堂 · 执行本轮</button></div>" +
        "</div>";
    }

    const turnsHtml = turns
      .map((t) => {
        const isRetrying = G.busy && G.retryingTurnSeq != null && Number(t.turn_seq) === Number(G.retryingTurnSeq);
        const bubbles = (t.replies || [])
          .map((r) => {
            const rm = roleMetaFor(sess, r.speaker_role);
            return (
              '<div class="cg-c-bubble ' + rm.colorClass + '">' +
              '<div class="cg-c-speaker"><strong>' + esc(r.speaker_name || rm.label) + "</strong><span>" + esc(rm.label) + "</span></div>" +
              '<div class="cg-c-text">' + esc(r.text || "") + "</div></div>"
            );
          })
          .join("");
        return (
          '<div class="cg-turn-card cg-court-card">' +
          '<div class="cg-turn-head"><span class="cg-turn-no">堂录 第 ' + esc(t.turn_no || t.seq) + " 轮</span>" +
          "<span>" + esc(t.action_zh || t.action_id || "") + "</span>" +
          (t.mood ? '<span class="cg-tag">' + esc(t.mood) + "</span>" : "") +
          (t.fallback ? '<span class="cg-tag cg-tag-warn">本地兜底</span>' : "") +
          '<button type="button" class="cg-btn-link" data-cg-retry="' + esc(t.turn_seq != null ? t.turn_seq : t.seq) + '" ' + (G.busy ? "disabled" : "") + ">重说此句</button></div>" +
          (t.player_said ? '<div class="cg-player-said cg-judge-said">' + esc(t.player_said) + "</div>" : "") +
          (isRetrying ? skeletonHtml("堂上各角色正在重新回应……") : bubbles) +
          '<div class="cg-c-foot">' +
          (t.proof_after != null ? '<span class="cg-tag cg-tag-proof">堂录证明力 ' + esc(t.proof_after) + "</span>" : "") +
          (t.program_note ? '<span class="cg-program-note">堂录附记：' + esc(t.program_note) + "</span>" : "") +
          "</div></div>"
        );
      })
      .join("");

    const skeletonTail = G.pendingSkeleton
      ? '<div class="cg-turn-card cg-court-card">' + skeletonHtml("堂上正在应答，落槌前请稍候……") + "</div>"
      : "";

    const rosterHtml = Object.keys(c.court_roster || {})
      .map((rk) => {
        const ent = c.court_roster[rk] || {};
        const color = ent.color || ROLE_FALLBACK_COLOR[rk] || "ink";
        const nm = ent.name || ent.elder || (ent.names && ent.names[0]) || ent.role_zh || "";
        return '<span class="cg-roster-chip ' + (ROLE_COLOR_CLASS[color] || "cg-role-ink") + '">' + esc(ent.role_zh || ROLE_FALLBACK_ZH[rk] || rk) + "：" + esc(nm) + "</span>";
      })
      .join("");

    const stmts = (c.defendant_statements || [])
      .slice(-4)
      .map((s) => '<div class="cg-stmt-line"><b>' + esc(s.topic || "供词") + "</b>：" + esc(s.text || "") + (s.exposed ? ' <span class="cg-tag cg-tag-warn">已被戳破</span>' : "") + "</div>")
      .join("");

    // 左侧证物卷宗卡片栏 + 人物健康页签
    const allEvList = c.evidence || [];
    const susNameById = {};
    (pc.suspects || []).forEach((sx) => { susNameById[sx.id] = sx.name; });
    const evFilter = G.courtEvFilter || "all";
    const filteredEvs = allEvList.filter((e) => {
      if (evFilter === "presented") return Boolean(e.presented && !e.ruled_excluded);
      if (evFilter === "unpresented") return !e.presented;
      if (evFilter === "flawed") return Boolean(e.unlawful_ev || e.ruled_excluded);
      return true;
    });
    const evCardsHtml = filteredEvs.length
      ? filteredEvs.map((e) => {
          const isSel = G.courtDraft.evidence_id === e.eid;
          const isExp = Boolean(G.expandedEvIds[e.eid]);
          const fact = String(e.fact_text || "（无详细记述）");
          const needMore = fact.length > 72;
          const shownFact = isExp || !needMore ? fact : fact.slice(0, 72) + "……";
          const stBadges = [];
          if (e.ruled_excluded) stBadges.push('<span class="cg-tag cg-tag-bad">已排除</span>');
          else if (e.presented) stBadges.push('<span class="cg-tag cg-tag-ok">已呈堂</span>');
          else stBadges.push('<span class="cg-tag">未呈堂</span>');
          if (e.unlawful_ev) stBadges.push('<span class="cg-tag cg-tag-warn">瑕疵取证</span>');
          if (e.sealed) stBadges.push('<span class="cg-tag cg-badge-meta">火漆封存</span>');
          const subjName = e.subject_id && susNameById[e.subject_id] ? susNameById[e.subject_id] : "";
          return (
            '<div class="cg-ev-card' + (isSel ? " selected" : "") + (e.ruled_excluded ? " excluded" : "") + '">' +
            '<div class="cg-ev-card-head"><strong>' + esc(e.label) + '</strong></div>' +
            '<div class="cg-ev-card-badges">' + stBadges.join("") + '</div>' +
            '<div class="cg-ev-card-meta">' +
            '<span class="cg-tag">' + esc(AXIS_ZH[e.axis] || e.axis || "证物") + '</span>' +
            '<span class="cg-tag">强度 ' + esc(e.strength != null ? e.strength : 1) + '</span>' +
            '<span class="cg-tag">可信 ' + esc(e.reliability != null ? e.reliability : 80) + '%</span>' +
            (subjName ? '<span class="cg-tag">涉：' + esc(subjName) + '</span>' : "") +
            '</div>' +
            '<div class="cg-ev-card-body">' + esc(shownFact) +
            (needMore ? ' <button type="button" class="cg-btn-link" data-cg-ev-expand="' + esc(e.eid) + '">' + (isExp ? "收起" : "全文") + '</button>' : "") +
            '</div>' +
            '<div class="cg-ev-card-foot">' +
            '<button type="button" class="cg-btn cg-btn-sm ' + (isSel ? "cg-btn-primary" : "") + '" data-cg-ev-pick="' + esc(e.eid) + '" ' + (G.busy ? "disabled" : "") + '>' +
            (isSel ? "✓ 已选为本轮证物" : "选用此证物") + '</button>' +
            '</div></div>'
          );
        }).join("")
      : '<p class="cg-muted">当前筛选下暂无证物。</p>';

    const hCards = c.health_cards || {};
    const courtHealthHtml =
      (hCards.defendant ? renderHealthCard(hCards.defendant, "在押被告") : "") +
      (hCards.victim ? renderHealthCard(hCards.victim, "受害事主") : "") +
      (Array.isArray(hCards.witnesses) ? hCards.witnesses.map((wh) => renderHealthCard(wh, "证人")).join("") : "");

    const leftEvSidebarHtml =
      '<aside class="cg-panel cg-court-ev-side">' +
      '<div class="cg-chat-head">' +
      '<div class="cg-side-tabs">' +
      '<button type="button" class="cg-side-tab' + (G.courtLeftTab !== "health" ? " active" : "") + '" data-cg-cltab="evidence">证物卷宗（' + allEvList.length + '）</button>' +
      '<button type="button" class="cg-side-tab' + (G.courtLeftTab === "health" ? " active" : "") + '" data-cg-cltab="health">人物健康</button>' +
      '</div></div>' +
      (G.courtLeftTab === "health"
        ? '<div class="cg-left-scroll">' + (courtHealthHtml || '<p class="cg-muted">暂无人物健康记录。</p>') + '</div>'
        : '<div class="cg-ev-filters">' +
          [["all", "全部"], ["presented", "已呈堂"], ["unpresented", "未呈堂"], ["flawed", "瑕疵·排除"]]
            .map(([fk, fl]) => '<button type="button" class="cg-filter-chip' + (evFilter === fk ? " active" : "") + '" data-cg-evfilter="' + fk + '">' + fl + '</button>')
            .join("") +
          '</div>' +
          '<div class="cg-left-scroll cg-ev-cards-list">' + evCardsHtml + '</div>') +
      '</aside>';

    return (
      '<div class="cg-court-topbar">' +
      '<div><strong>升堂审理 · 被告：' + esc(c.arrested_name || "（未指名）") + "</strong>" +
      '<span class="cg-tag">已审 ' + esc(c.turns_done) + "/" + esc(c.max_turns) + " 轮</span>" +
      '<span class="cg-tag">公开审理：' + esc(flags.open_court || "公开") + "</span>" +
      '<span class="cg-tag ' + (v.can_verdict ? "cg-tag-ok" : "") + '">' + (v.can_verdict ? "已满足落槌轮次" : esc(v.lock_reason || "未满落槌轮次")) + "</span></div>" +
      '<div class="cg-court-topbtns">' +
      '<button type="button" class="cg-btn cg-btn-sm" data-cg-act="toggle-verdict-panel">落槌宣判面板</button>' +
      '<button type="button" class="cg-btn cg-btn-sm cg-btn-danger" data-cg-act="verdict-unsolved-quick" ' + (G.busy ? "disabled" : "") + ">存疑结作悬案</button>" +
      "</div></div>" +
      '<div class="cg-roster-row">' + rosterHtml + "</div>" +
      '<div class="cg-court-layout">' +
      leftEvSidebarHtml +
      '<div class="cg-court-main">' +
      (G.verdictOpen ? renderVerdictPanel() : "") +
      barsHtml +
      '<div class="cg-panel"><h4 class="cg-h4">常规庭审行动（' + normalActs.length + " 项）</h4><div class=\"cg-act-grid cg-trial-grid\">" +
      normalActs.map(actCardHtml).join("") + "</div></div>" +
      '<div class="cg-panel cg-judge-panel"><h4 class="cg-h4">法官强权（依现行法律解锁，可助控方取得优势但损士绅观感）</h4><div class="cg-act-grid cg-trial-grid">' +
      judgeActs.map(actCardHtml).join("") + "</div></div>" +
      execBarHtml + "</div>" +
      '<aside class="cg-panel cg-chat-side"><div class="cg-chat-head"><h4>法庭记录卷轴（' + turns.length + " 轮）</h4>" +
      '<button type="button" class="cg-btn cg-btn-sm" data-cg-act="scroll-chat-bottom">回到最新</button></div>' +
      '<div class="cg-turns-list cg-chat-stream" data-cg-stream="court" data-turn-count="' + turns.length + '">' +
      (stmts ? '<details class="cg-stmts-box"><summary>被告堂上供词摘要（' + (c.defendant_statements || []).length + "）</summary>" + stmts + "</details>" : "") +
      (turnsHtml || '<p class="cg-muted">堂鼓已响，尚未发问。选择左侧行动开始第一轮审理。</p>') + skeletonTail + "</div></aside>" +
      "</div>"
    );
  };

  const renderVerdictPanel = () => {
    syncVerdictDraft();
    const sess = G.sess || {};
    const pc = sess.public_case || (G.replayOutcome ? {} : {});
    const court = sess.court || {};
    const v = sess.verdict || {};
    const vd = G.vDraft;
    const suspects = pc.suspects || [];
    const effAcc = vd.accused_id || court.arrest_id || "unsolved";
    const isUnsolved = effAcc === "unsolved" || effAcc === "none";
    const canNow = isUnsolved || Boolean(court.can_verdict) || Boolean(v.can_verdict);
    const labels = pc.tier_labels || {};
    const tiers = pc.allowed_tiers || ["standard"];
    const menu = court.sentencing_menu || (pc.sentencing_menu || {});
    const menuForAcc = menu[vd.accused_id] || {};
    const steps = ((menuForAcc[vd.tier] || {}).steps) || [];

    const accOpts =
      suspects
        .map((s) => '<option value="' + esc(s.id) + '"' + (vd.accused_id === s.id ? " selected" : "") + ">" + esc(s.name) + "</option>")
        .join("") +
      '<option value="unsolved"' + (vd.accused_id === "unsolved" ? " selected" : "") + ">存疑悬案（人犯在逃 / 不定罪于人）</option>";

    const reasonBoxes = (pc.reason_tags || [])
      .map((r) => {
        const checked = (vd.reasons || []).indexOf(r.label) >= 0;
        return (
          '<label class="cg-check-pill' + (checked ? " checked" : "") + '">' +
          '<input type="checkbox" data-cg-reason="' + esc(r.label) + '" ' + (checked ? "checked" : "") + ">" + esc(r.label) + "</label>"
        );
      })
      .join("");

    const riders = (pc.ui && pc.ui.riders) || [];
    const riderBoxes = riders
      .map((r) => {
        const checked = (vd.riders || []).indexOf(r) >= 0;
        return (
          '<label class="cg-check-pill' + (checked ? " checked" : "") + '">' +
          '<input type="checkbox" data-cg-rider="' + esc(r) + '" ' + (checked ? "checked" : "") + ">" + esc(r) + "</label>"
        );
      })
      .join("");

    const sc = court.sentencing_config || (pc.sentencing_config || {});
    const forms = Array.isArray(sc.forms) && sc.forms.length ? sc.forms : [];
    const curMode = vd.sentence_mode === "custom" ? "custom" : "structured";
    const curForm = forms.find((f) => f.id === vd.sentence_form) || forms[0] || { id: "imprisonment", label: "监禁", unit_zh: "年", min: 1, max: 30, default: 8, allow_life: true };
    if (forms.length && !forms.some((f) => f.id === vd.sentence_form)) {
      vd.sentence_form = curForm.id;
      vd.sentence_amount = curForm.default || curForm.min || 0;
    }

    let guiltySentenceHtml = "";
    if (!isUnsolved && vd.guilty !== false) {
      const modeTabsHtml =
        '<div class="cg-vmode-tabs">' +
        '<button type="button" class="cg-vmode-tab' + (curMode === "structured" ? " active" : "") + '" data-cg-vmode="structured">自由组合刑罚</button>' +
        '<button type="button" class="cg-vmode-tab' + (curMode === "custom" ? " active" : "") + '" data-cg-vmode="custom">手写自由判词</button>' +
        (sc.advisor_note ? '<span class="cg-muted cg-vadv-note">' + esc(sc.advisor_note) + '</span>' : "") +
        '</div>';

      if (curMode === "structured") {
        const formBtns = forms.map((fm) => {
          const active = vd.sentence_form === fm.id;
          const badge = fm.extra_legal
            ? '<small class="cg-fm-warn">越制</small>'
            : (fm.fits_framework ? '<small class="cg-fm-fit">合律</small>' : "");
          return (
            '<button type="button" class="cg-fm-btn' + (active ? " active" : "") + (fm.extra_legal ? " extra-legal" : "") + '" data-cg-vform="' + esc(fm.id) + '">' +
            '<span>' + esc(fm.label) + '</span>' + badge + '</button>'
          );
        }).join("");

        let paramHtml = "";
        if (curForm.id === "death") {
          const methods = sc.death_methods || ["斩决", "绞刑", "枪决"];
          paramHtml =
            '<div class="cg-field"><span>处决方式：</span><div class="cg-tone-row">' +
            methods.map((mt) => '<button type="button" class="cg-tone-btn' + ((vd.death_method || "斩决") === mt ? " active" : "") + '" data-cg-dmethod="' + esc(mt) + '">' + esc(mt) + '</button>').join("") +
            '</div>' + (curForm.extra_legal ? '<div class="cg-flag-warn">提示：' + esc(curForm.note || "强判极刑可能影响审案操守与社会舆论") + '，仍可落槌宣判。</div>' : "") + '</div>';
        } else if (curForm.max > curForm.min) {
          const amtVal = Math.max(curForm.min, Math.min(curForm.max, Number(vd.sentence_amount) || curForm.default || curForm.min));
          paramHtml =
            '<div class="cg-field"><span>刑度设定（' + (vd.sentence_life ? "已勾选终身" : esc(amtVal) + " " + esc(curForm.unit_zh || "")) + '）：</span>' +
            '<div class="cg-slider-row">' +
            '<input type="range" class="cg-range" min="' + curForm.min + '" max="' + curForm.max + '" value="' + amtVal + '" data-cg-vfield="sentence_amount" ' + (vd.sentence_life ? "disabled" : "") + '>' +
            '<span class="cg-slider-val">' + (vd.sentence_life ? "终身" : esc(amtVal) + esc(curForm.unit_zh || "")) + '</span>' +
            (curForm.allow_life ? '<label class="cg-check-pill' + (vd.sentence_life ? " checked" : "") + '"><input type="checkbox" data-cg-vlife="1" ' + (vd.sentence_life ? "checked" : "") + '>终身</label>' : "") +
            '</div></div>';
        }

        const extraFineHtml = curForm.id !== "fine"
          ? '<div class="cg-field"><span>附加刑 · 并处罚金（' + (Number(vd.extra_fine_months) > 0 ? esc(vd.extra_fine_months) + " 个月月薪" : "无") + '）：</span>' +
            '<input type="range" class="cg-range" min="0" max="60" step="2" value="' + (Number(vd.extra_fine_months) || 0) + '" data-cg-vfield="extra_fine_months"></div>'
          : "";

        guiltySentenceHtml =
          modeTabsHtml +
          '<div class="cg-field"><span>自由选择刑种：</span><div class="cg-fm-grid">' + formBtns + '</div></div>' +
          paramHtml + extraFineHtml +
          '<div class="cg-vpreview">拟宣判词：<strong>' + esc(previewStructuredSentence(sc)) + '</strong></div>';
      } else {
        const presets = Array.isArray(sc.custom_presets) ? sc.custom_presets : [];
        const sev = Number(vd.custom_severity != null ? vd.custom_severity : 52);
        const sevLbl = sev >= 85 ? "极刑重典" : (sev >= 65 ? "从重严惩" : (sev >= 40 ? "常规适中" : "从轻宽宥"));
        guiltySentenceHtml =
          modeTabsHtml +
          '<div class="cg-field"><span>主审手写判词（2~120 字，将原样写入堂谕与杂志增刊）：</span>' +
          '<textarea class="cg-textarea" rows="2" maxlength="120" placeholder="例如：判处充军边陲十五年，并查封私产抚恤苦主。" data-cg-vfield="custom_sentence">' + esc(vd.custom_sentence || "") + '</textarea>' +
          (presets.length
            ? '<div class="cg-tone-row">' + presets.map((p, i) => '<button type="button" class="cg-btn cg-btn-sm" data-cg-vpreset="' + i + '">示例：' + esc(p.label) + '</button>').join("") + '</div>'
            : "") +
          '</div>' +
          '<div class="cg-field"><span>严厉度自定（用于与本案罪责比对评分）：<strong>' + esc(sev) + ' 分 · ' + esc(sevLbl) + '</strong></span>' +
          '<div class="cg-slider-row">' +
          '<input type="range" class="cg-range" min="0" max="100" value="' + esc(sev) + '" data-cg-vfield="custom_severity">' +
          [[25, "从轻 25"], [52, "常例 52"], [74, "从重 74"], [95, "极刑 95"]].map(([sv, sl]) => '<button type="button" class="cg-btn cg-btn-sm" data-cg-vsev="' + sv + '">' + sl + '</button>').join("") +
          '</div></div>';
      }
    }

    return (
      '<div class="cg-verdict-panel">' +
      '<div class="cg-verdict-head"><h4>落槌宣判面板</h4>' +
      '<span class="cg-tag ' + (canNow ? "cg-tag-ok" : "") + '">' + (canNow ? "现在即可落槌" : esc(v.lock_reason || "须满规定轮次")) + "</span></div>" +
      '<div class="cg-drawer-grid">' +
      '<label class="cg-field"><span>裁决对象：</span><select class="cg-select" data-cg-vfield="accused_id">' + accOpts + "</select></label>" +
      (isUnsolved
        ? ""
        : '<label class="cg-field"><span>罪名成立与否：</span><select class="cg-select" data-cg-vfield="guilty">' +
          '<option value="true"' + (vd.guilty !== false ? " selected" : "") + ">有罪（依律科刑）</option>" +
          '<option value="false"' + (vd.guilty === false ? " selected" : "") + ">无罪（当庭开释）</option></select></label>") +
      "</div>" +
      guiltySentenceHtml +
      (!isUnsolved && vd.guilty !== false
        ? '<div class="cg-field"><span>判词援引理由（服务端按堂上证据核验）：</span><div class="cg-pill-box">' + reasonBoxes + "</div></div>"
        : "") +
      '<div class="cg-field"><span>附随裁量事项（依本案细罪名白名单）：</span><div class="cg-pill-box">' + (riderBoxes || '<span class="cg-muted">本案无附加裁量项</span>') + "</div></div>" +
      '<div class="cg-drawer-btns">' +
      '<button type="button" class="cg-btn cg-btn-primary" data-cg-act="confirm-verdict" ' + (G.busy || !canNow ? "disabled" : "") + ">落槌宣判</button>" +
      '<button type="button" class="cg-btn cg-btn-sm" data-cg-act="toggle-verdict-panel">收起面板</button>' +
      (isUnsolved || !canNow
        ? '<span class="cg-muted">' + (isUnsolved ? "悬案收束不受落槌轮次限制。" : "可先用庭审行动推进轮次或依法行使法官强权。") + "</span>"
        : "") +
      "</div></div>"
    );
  };

  const renderAct3 = (outcome, mdSource, recResult, isReplay) => {
    const oc = outcome || {};
    const ev = oc.evaluation || {};
    const sections = splitDossierSections(mdSource || "");
    const solveLabel =
      oc.solve_tier === "wrongful" || (oc.miscarriage === "wrongful" && oc.solve_tier !== "acquitted")
        ? "错判成案（案后昭雪）"
        : oc.miscarriage === "framed"
        ? "蒙冤开释 · 真凶脱法"
        : (SOLVE_ZH[oc.solve_tier] || "审结归档");

    const items = (Array.isArray(ev.items) ? ev.items : [])
      .map(
        (it) =>
          '<div class="cg-score-item"><div class="cg-score-top"><strong>' + esc(it.label || it.key) + "</strong>" +
          '<span>' + esc(it.score) + " / " + esc(it.max) + "</span></div>" +
          barHtml("", Math.round(Number(it.score) || 0), Number(it.max) || 100, "cg-fill-score") +
          (it.note ? '<div class="cg-score-note">' + esc(it.note) + "</div>" : "") +
          "</div>"
      )
      .join("");

    const gl = ev.grade_lines || {};
    const gradeLines = ["甲", "乙", "丙"]
      .filter((k) => gl[k] != null)
      .map((k) => "<li>" + esc(k) + " 等线：总分 ≥ " + esc(gl[k]) + "</li>")
      .join("") + "<li>丁 等：低于丙等线</li>";
    const capsInfo = (Array.isArray(ev.caps_applied) && ev.caps_applied.length)
      ? '<div class="cg-flag-warn">触发总分封顶：' + ev.caps_applied.map((c) => esc(c.key) + " 封顶 " + esc(c.cap) + " 分").join("；") + "</div>"
      : "";
    const riders = (oc.riders || []).map((r) => '<span class="cg-tag">' + esc(r) + "</span>").join(" ");

    const tabs = ["全文", "侦讯笔录", "法庭记录", "案件影响"];
    const activeTab = tabs.indexOf(G.docTab) >= 0 ? G.docTab : "全文";
    const tabMd = activeTab === "全文" ? (mdSource || "").replace(/^##\s+[^\n]+\n/, "") : sections[activeTab];
    const docHtml = tabMd && tabMd.trim()
      ? mdToHtmlLite(tabMd)
      : '<p class="cg-muted">成稿尚未落印生成。点击上方「落印入志」后，这里将呈现侦讯笔录、法庭记录与案件影响三节全文。</p>';

    const trickHtml = oc.trick && oc.trick.name
      ? '<div class="cg-truth-row"><b>案中隐情 / 诡计：</b>' + esc(oc.trick.name) + " — " + esc(oc.trick.desc || "") + "</div>"
      : "";

    return (
      '<div class="cg-act3-banner">' +
      '<div class="cg-verdict-seal ' + (oc.solve_tier === "convicted" ? "good" : oc.solve_tier === "wrongful" ? "bad" : "mid") + '">' + esc(solveLabel) + "</div>" +
      '<div class="cg-truth-box">' +
      '<div class="cg-truth-row"><b>真凶揭晓：</b>' + esc(oc.culprit_name || "（未能查明）") + (oc.accused_name ? '　<b>受审被告：</b>' + esc(oc.accused_name) : "") + "</div>" +
      '<div class="cg-truth-row"><b>堂谕判词：</b>' + esc(oc.verdict_line || oc.declared_sentence || "") + "</div>" +
      (oc.final_sentence && oc.final_sentence !== oc.declared_sentence ? '<div class="cg-truth-row"><b>实际执行：</b>' + esc(oc.final_sentence) + "</div>" : "") +
      (oc.final_sentence_note ? '<div class="cg-truth-row cg-muted"><b>案后注记：</b>' + esc(oc.final_sentence_note) + "</div>" : "") +
      (Array.isArray(oc.invalid_reasons) && oc.invalid_reasons.length ? '<div class="cg-truth-row cg-muted"><b>判词未采信理由：</b>' + esc(oc.invalid_reasons.join("、")) + "</div>" : "") +
      (oc.reason_text ? '<div class="cg-truth-row"><b>判词理由：</b>' + esc(oc.reason_text) + "</div>" : "") +
      (riders ? '<div class="cg-truth-row"><b>裁量事项：</b>' + riders + "</div>" : "") +
      trickHtml +
      "</div></div>" +
      (!isReplay
        ? '<div class="cg-finalize-bar">' +
          '<button type="button" class="cg-btn cg-btn-primary" data-cg-act="finalize" ' + (G.busy || !G.protocolOk ? "disabled" : "") + ">" +
          (recResult ? "重新核校成稿" : "落印入志（生成案件影响并写入杂志）") + "</button>" +
          (recResult ? '<span class="cg-tag cg-tag-ok">已入志 · 第 ' + esc(recResult.attempts || 1) + " 次审结</span>" : '<span class="cg-muted">前两节笔录由程序原样汇编（0 次模型调用），「案件影响」仅调用模型 1 次。</span>') +
          "</div>"
        : "") +
      '<div class="cg-act3-grid">' +
      '<div class="cg-panel cg-eval-card"><h4 class="cg-h4">办案评价评分卡</h4>' +
      (ev.grade
        ? '<div class="cg-grade-hero"><span class="cg-grade-big">' + esc(ev.grade) + '</span><span class="cg-grade-score">' + esc(ev.score) + ' 分</span></div>' +
          items + capsInfo +
          (gradeLines ? '<ul class="cg-grade-lines">' + gradeLines + "</ul>" : "")
        : '<p class="cg-muted">本局未生成评分卡。</p>') +
      "</div>" +
      '<div class="cg-panel cg-doc-preview"><h4 class="cg-h4">增刊成稿预览</h4>' +
      '<div class="cg-doc-tabs">' +
      tabs.map((t) => '<button type="button" class="cg-doc-tab' + (activeTab === t ? " active" : "") + '" data-cg-tab="' + esc(t) + '">' + esc(t) + "</button>").join("") +
      "</div>" +
      '<div class="cg-doc-body">' + docHtml + "</div></div>" +
      "</div>"
    );
  };

  const renderModalBody = () => {
    if (G.replayMode) {
      return (
        renderServerBanner() +
        (G.statusMsg ? '<div class="cg-status cg-status-' + esc(G.statusType || "ok") + '">' + esc(G.statusMsg) + "</div>" : "") +
        renderAct3(G.replayOutcome, G.replayMd, { attempts: 1 }, true)
      );
    }
    if (!G.sess) {
      return (
        renderServerBanner() +
        '<div class="cg-status-wrap">' +
        (G.busy
          ? skeletonHtml("正在从本地服务载入卷宗与建立会话……")
          : '<div class="cg-panel"><p>' + esc(G.statusMsg || "请选择案件开始侦审。") + "</p>" +
            '<button type="button" class="cg-btn cg-btn-primary" data-cg-act="retry-open" ' + (G.busy ? "disabled" : "") + ">重新尝试开启</button></div>") +
        "</div>"
      );
    }
    const phase = G.sess.phase;
    const banner = renderServerBanner();
    const status = G.statusMsg
      ? '<div class="cg-status cg-status-' + esc(G.statusType || "") + '">' + esc(G.statusMsg) + "</div>"
      : "";
    const stepsNav =
      '<div class="cg-steps-nav">' +
      '<span class="cg-step-pill' + (phase === "recon" ? " active" : "") + '">第一幕 · 侦讯取证</span>' +
      '<span class="cg-step-pill' + (phase === "trial" ? " active" : "") + '">第二幕 · 公堂审理</span>' +
      '<span class="cg-step-pill' + (phase === "verdict" ? " active" : "") + '">第三幕 · 判词与增刊</span>' +
      '<span class="cg-srv-inline">' + (G.protocolOk ? "● v2 本地会话已同步" : "○ 本地服务未连接") + "</span>" +
      "</div>";

    let body = "";
    if (phase === "recon") body = renderRecon();
    else if (phase === "trial") body = renderCourt();
    else body = renderAct3(G.sess.outcome, G.articleMd || (G.sess.result && G.sess.result.article_md) || "", G.sess.result, false);

    return banner + stepsNav + status + body;
  };

  const renderModal = () => {
    if (!G.overlayEl) return;
    const box = G.overlayEl.querySelector(".cg-modal-v2");
    if (!box) return;
    const oldScroll = box.querySelector(".cg-modal-scroll");
    const oldTop = oldScroll ? oldScroll.scrollTop : 0;
    const oldStream = box.querySelector(".cg-chat-stream");
    const oldStreamKey = oldStream ? oldStream.getAttribute("data-cg-stream") : "";
    const oldTurnCount = oldStream ? Number(oldStream.getAttribute("data-turn-count")) : -1;
    const oldStreamTop = oldStream ? oldStream.scrollTop : 0;
    const oldNearBottom = oldStream
      ? oldStream.scrollHeight - oldStream.scrollTop - oldStream.clientHeight <= 80
      : true;

    const title = G.replayMode
      ? G.replayTitle || "已成稿增刊"
      : G.sess && G.sess.public_case && G.sess.public_case.summary
      ? G.sess.public_case.summary.crime_zh + "案 · 卷宗侦审（" + (G.year || "") + " 年）"
      : "罪案与法网 · 互动侦审（" + (G.year || "") + " 年）";

    box.innerHTML =
      '<div class="cg-modal-top">' +
      '<div class="cg-modal-title">⚖ ' + esc(title) + "</div>" +
      '<div class="cg-modal-top-btns">' +
      (G.sess && G.sess.phase === "verdict" && G.protocolOk
        ? '<button type="button" class="cg-btn cg-btn-sm" data-cg-act="force-replay" ' + (G.busy ? "disabled" : "") + ">重玩新局</button>"
        : "") +
      '<button type="button" class="cg-btn cg-btn-sm" data-cg-act="close-modal">关闭</button>' +
      "</div></div>" +
      '<div class="cg-modal-scroll">' + renderModalBody() + "</div>";

    const newScroll = box.querySelector(".cg-modal-scroll");
    if (newScroll) newScroll.scrollTop = oldTop;
    const newStream = box.querySelector(".cg-chat-stream");
    if (newStream) {
      const newKey = newStream.getAttribute("data-cg-stream");
      const newCount = Number(newStream.getAttribute("data-turn-count"));
      const sameStream = oldStream && oldStreamKey === newKey;
      const jumpBottom =
        !sameStream ||
        oldTurnCount !== newCount ||
        G.pendingSkeleton ||
        oldNearBottom;
      const applyPos = () => {
        newStream.scrollTop = jumpBottom ? newStream.scrollHeight : oldStreamTop;
      };
      applyPos();
      if (typeof requestAnimationFrame === "function") requestAnimationFrame(applyPos);
    }
  };

  const renderModalIfOpen = () => {
    if (G.overlayEl) renderModal();
  };

  const ensureOverlay = () => {
    if (G.overlayEl && document.body.contains(G.overlayEl)) return;
    const ov = document.createElement("div");
    ov.className = "cg-overlay cg-overlay-v2";
    ov.innerHTML = '<div class="cg-modal cg-modal-v2" role="dialog" aria-modal="true"></div>';
    ov.addEventListener("click", (e) => {
      const target = e.target;
      if (!target || typeof target.closest !== "function") return;
      if (target === ov) {
        closeModal();
        return;
      }
      const btn = target.closest("[data-cg-act], [data-cg-move], [data-cg-drawer], [data-cg-quick-act], [data-cg-quick-court], [data-cg-torture-method], [data-cg-rtab], [data-cg-cltab], [data-cg-evfilter], [data-cg-ev-pick], [data-cg-ev-expand], [data-cg-htoggle], [data-cg-vmode], [data-cg-vform], [data-cg-dmethod], [data-cg-vpreset], [data-cg-vsev], [data-cg-ast-mode], [data-cg-tone], [data-cg-court-act], [data-cg-retry], [data-cg-tab]");
      if (!btn || btn.disabled) return;
      handleModalClick(btn);
    });
    ov.addEventListener("change", (e) => {
      const el = e.target;
      if (!el || typeof el.getAttribute !== "function") return;
      handleModalChange(el);
    });
    ov.addEventListener("input", (e) => {
      const el = e.target;
      if (!el || typeof el.getAttribute !== "function") return;
      const vf = el.getAttribute("data-cg-vfield");
      if (el.getAttribute("data-cg-field") === "free_text") {
        G.drawer.free_text = el.value.slice(0, 120);
        writeDraft();
      } else if (el.getAttribute("data-cg-cfield") === "free_text") {
        G.courtDraft.free_text = el.value.slice(0, 120);
      } else if (el.getAttribute("data-cg-afield") === "question") {
        G.assistantInput = el.value.slice(0, 160);
      } else if (vf === "custom_sentence") {
        G.vDraft.custom_sentence = el.value.slice(0, 120);
      } else if (vf === "sentence_amount" || vf === "extra_fine_months" || vf === "custom_severity") {
        G.vDraft[vf] = Number(el.value) || 0;
        renderModal();
      }
    });
    document.body.appendChild(ov);
    G.overlayEl = ov;
  };

  const closeModal = () => {
    G.reqToken += 1;
    G.busy = false;
    G.pendingSkeleton = false;
    G.retryingTurnSeq = null;
    if (G.overlayEl) {
      G.overlayEl.remove();
      G.overlayEl = null;
    }
  };

  const handleModalClick = (btn) => {
    const act = btn.getAttribute("data-cg-act");
    const moveId = btn.getAttribute("data-cg-move");
    const drawerId = btn.getAttribute("data-cg-drawer");
    const quickActId = btn.getAttribute("data-cg-quick-act");
    const quickCourtId = btn.getAttribute("data-cg-quick-court");
    const tMethod = btn.getAttribute("data-cg-torture-method");
    const rTab = btn.getAttribute("data-cg-rtab");
    const clTab = btn.getAttribute("data-cg-cltab");
    const evFilter = btn.getAttribute("data-cg-evfilter");
    const evPick = btn.getAttribute("data-cg-ev-pick");
    const evExpand = btn.getAttribute("data-cg-ev-expand");
    const hToggle = btn.getAttribute("data-cg-htoggle");
    const vMode = btn.getAttribute("data-cg-vmode");
    const vForm = btn.getAttribute("data-cg-vform");
    const dMethod = btn.getAttribute("data-cg-dmethod");
    const vPreset = btn.getAttribute("data-cg-vpreset");
    const vSev = btn.getAttribute("data-cg-vsev");
    const astMode = btn.getAttribute("data-cg-ast-mode");
    const tone = btn.getAttribute("data-cg-tone");
    const courtAct = btn.getAttribute("data-cg-court-act");
    const retrySeq = btn.getAttribute("data-cg-retry");
    const tab = btn.getAttribute("data-cg-tab");

    if (clTab) { G.courtLeftTab = clTab; renderModal(); return; }
    if (evFilter) { G.courtEvFilter = evFilter; renderModal(); return; }
    if (evExpand) { G.expandedEvIds[evExpand] = !G.expandedEvIds[evExpand]; renderModal(); return; }
    if (evPick) {
      G.courtDraft.evidence_id = evPick;
      const curA = ((G.sess && G.sess.court && G.sess.court.actions) || []).find((a) => a.id === G.courtActionId);
      if (!curA || (curA.evidence_kind || "none") === "none") {
        G.courtActionId = "t_present_evidence";
      }
      G.statusMsg = "已从左侧卷宗栏选用该证物，可在中栏直接出示、质询或裁定。";
      G.statusType = "ok";
      renderModal();
      return;
    }
    if (hToggle) { G.openHealthKey = G.openHealthKey === hToggle ? "" : hToggle; renderModal(); return; }
    if (vMode) { G.vDraft.sentence_mode = vMode; renderModal(); return; }
    if (vForm) {
      G.vDraft.sentence_form = vForm;
      const sc = ((G.sess && G.sess.court && G.sess.court.sentencing_config) || ((G.sess && G.sess.public_case) || {}).sentencing_config || {});
      const fm = (sc.forms || []).find((f) => f.id === vForm);
      if (fm) G.vDraft.sentence_amount = fm.default || fm.min || 0;
      G.vDraft.sentence_life = false;
      renderModal();
      return;
    }
    if (dMethod) { G.vDraft.death_method = dMethod; renderModal(); return; }
    if (vPreset != null) {
      const sc = ((G.sess && G.sess.court && G.sess.court.sentencing_config) || ((G.sess && G.sess.public_case) || {}).sentencing_config || {});
      const p = (sc.custom_presets || [])[Number(vPreset)];
      if (p) {
        G.vDraft.custom_sentence = p.text || "";
        G.vDraft.custom_severity = Number(p.severity) || 52;
      }
      renderModal();
      return;
    }
    if (vSev != null) { G.vDraft.custom_severity = Number(vSev) || 52; renderModal(); return; }

    if (rTab) {
      G.rightTab = rTab;
      renderModal();
      return;
    }
    if (tMethod) {
      G.drawer.torture_method = tMethod;
      renderModal();
      return;
    }
    if (quickActId) {
      runMutation(
        "/api/crime/step",
        { action_id: quickActId, topic: "行踪", tone: "官腔", free_text: "" },
        { skeleton: true, busyMsg: "正在快速执行查办……", okMsg: "" }
      );
      return;
    }
    if (quickCourtId) {
      runMutation(
        "/api/crime/trial_step",
        { action_id: quickCourtId },
        { skeleton: false, busyMsg: "堂上正在办理……", okMsg: "" }
      );
      return;
    }
    if (astMode) {
      G.rightTab = "assistant";
      runMutation(
        "/api/crime/assistant",
        { mode: astMode },
        { skeleton: false, busyMsg: "师爷正在梳理公开卷宗……", okMsg: "师爷已作答（未消耗行动点）。" }
      );
      return;
    }

    if (moveId) {
      if (G.busy || moveId === (G.sess && G.sess.recon && G.sess.recon.room_id)) {
        if (!G.busy && G.sess && G.sess.recon) {
          G.activeRoomId = moveId;
          G.drawerActionId = null;
          renderModal();
        }
        return;
      }
      G.activeRoomId = moveId;
      G.drawerActionId = null;
      runMutation("/api/crime/move", { room_id: moveId }, { okMsg: "已移步换房（0 AP）。", skeleton: false });
      return;
    }
    if (drawerId) {
      if (G.drawerActionId === drawerId) {
        G.drawerActionId = null;
      } else {
        G.drawerActionId = drawerId;
        const room = (G.sess.recon.rooms || []).find((rm) => rm.room_id === G.activeRoomId);
        const spec = room && (room.actions || []).find((a) => a.id === drawerId);
        const tk = (spec && spec.target_kind) || "none";
        const susArr = G.sess.recon.suspects || [];
        const witArr = G.sess.recon.witnesses || [];
        const evArr = G.sess.recon.evidence || [];
        if (tk === "suspect" || tk === "suspect_evidence") {
          const ids = susArr.map((s) => s.id);
          if (drawerId === "safe_ask_informant") {
            const sur = susArr.find((s) => s.surveilled || s.has_surveil_log);
            if (sur) G.drawer.target_id = sur.id;
          } else if (drawerId === "emg_plea_break") {
            const br = susArr.find((s) => Number(s.contra || 0) >= 1 && (s.open_label === "松动" || s.open_label === "畅所欲言"));
            if (br) G.drawer.target_id = br.id;
          } else if (drawerId === "emg_alibi_spot_check") {
            const hintEv = evArr.find((e) => (e.tag === "alibi_hint" || e.tag === "alibi_lead") && e.subject_id);
            if (hintEv) G.drawer.target_id = hintEv.subject_id;
          }
          if (ids.indexOf(G.drawer.target_id) < 0) G.drawer.target_id = ids[0] || "";
        } else if (tk === "suspect_opt") {
          G.drawer.target_id = "";
        } else if (tk === "witness") {
          const ids = witArr.map((w) => w.id);
          if (drawerId === "emg_safe_escort") {
            const scared = witArr.find((w) => w.fear_label === "神色慌张");
            if (scared) G.drawer.target_id = scared.id;
          }
          if (ids.indexOf(G.drawer.target_id) < 0) G.drawer.target_id = ids[0] || "";
        }
        if (tk === "suspect_evidence" && evArr.length && !evArr.some((e) => e.eid === G.drawer.evidence_id)) {
          G.drawer.evidence_id = evArr[0].eid;
        }
        if (tk === "two_evidence_opt" && evArr.length >= 2) {
          if (!evArr.some((e) => e.eid === G.drawer.evidence_id)) G.drawer.evidence_id = evArr[0].eid;
          if (!evArr.some((e) => e.eid === G.drawer.evidence_id2) || G.drawer.evidence_id2 === G.drawer.evidence_id) {
            const other = evArr.find((e) => e.eid !== G.drawer.evidence_id);
            if (other) G.drawer.evidence_id2 = other.eid;
          }
        }
        if (!G.drawer.topic) G.drawer.topic = "行踪";
        if (spec && spec.uses_tone && G.lastTones[drawerId] && TONES.indexOf(G.lastTones[drawerId]) >= 0) G.drawer.tone = G.lastTones[drawerId];
        else if (spec && !spec.uses_tone) G.drawer.tone = "官腔";
      }
      renderModal();
      return;
    }
    if (tone) {
      G.drawer.tone = tone;
      G.lastTones[G.drawerActionId || ""] = tone;
      writeDraft();
      renderModal();
      return;
    }
    if (courtAct) {
      G.courtActionId = courtAct;
      renderModal();
      return;
    }
    if (retrySeq) {
      runMutation(
        "/api/crime/retry_line",
        { turn_seq: Number(retrySeq) },
        { retryTurnSeq: Number(retrySeq), busyMsg: "正在重说此句……", okMsg: "该段台词已原地重说更新。" }
      );
      return;
    }
    if (tab) {
      G.docTab = tab;
      renderModal();
      return;
    }

    switch (act) {
      case "reconnect":
        checkHealth().then((ok) => {
          if (ok && !G.sess && !G.replayMode && G.caseId) openCase(G.year, G.caseId, false);
          else renderModalIfOpen();
        });
        break;
      case "close-modal":
        closeModal();
        break;
      case "retry-open":
        openCase(G.year, G.caseId, false);
        break;
      case "force-replay":
        openCase(G.year, G.caseId, true);
        break;
      case "close-drawer":
        G.drawerActionId = null;
        renderModal();
        break;
      case "ast-send": {
        const q = String(G.assistantInput || "").trim();
        if (!q) {
          G.statusMsg = "请先写下想向师爷请教的问题。";
          G.statusType = "warn";
          renderModal();
          break;
        }
        G.rightTab = "assistant";
        runMutation(
          "/api/crime/assistant",
          { mode: "ask", question: q },
          { skeleton: true, busyMsg: "师爷正在思忖对策（0 AP）……", okMsg: "师爷已作答（未消耗行动点）。", onOk: () => { G.assistantInput = ""; renderModalIfOpen(); } }
        );
        break;
      }
      case "goto-combine": {
        G.activeRoomId = "room_evidence";
        G.drawerActionId = "ev_lab_chain";
        if (G.sess && G.sess.recon && G.sess.recon.room_id !== "room_evidence") {
          runMutation("/api/crime/move", { room_id: "room_evidence" }, { okMsg: "已赴证物库房，请选择两件证物印证合卷（拼错退 AP）。" });
        } else {
          renderModal();
        }
        break;
      }
      case "run-recon": {
        const d = G.drawer;
        const room = (G.sess.recon.rooms || []).find((rm) => rm.room_id === G.activeRoomId);
        const spec = room && (room.actions || []).find((a) => a.id === G.drawerActionId);
        const tk = (spec && spec.target_kind) || "none";
        const usesTopic = Boolean(spec && (spec.uses_topic || (Array.isArray(spec.topics) && spec.topics.length)));
        const usesTone = Boolean(spec && spec.uses_tone);
        const usesFreeText = !spec || spec.uses_free_text !== false;
        const payload = { action_id: G.drawerActionId };
        if (tk === "suspect" || tk === "suspect_evidence" || tk === "suspect_opt" || tk === "witness") {
          if (d.target_id) payload.target_id = d.target_id;
        }
        if (tk === "suspect_evidence" || tk === "evidence_opt" || tk === "two_evidence_opt") {
          if (d.evidence_id) payload.evidence_id = d.evidence_id;
        }
        if (tk === "two_evidence_opt" && d.evidence_id2) payload.evidence_id2 = d.evidence_id2;
        if (usesTopic) payload.topic = d.topic || "行踪";
        if (usesTone) {
          payload.tone = d.tone || "试探";
          G.lastTones[payload.action_id] = payload.tone;
        }
        if (usesFreeText && d.free_text) payload.free_text = d.free_text.slice(0, 120);
        if (G.drawerActionId === "torture" && d.torture_method) payload.torture_method = d.torture_method;
        G.rightTab = "turns";
        runMutation("/api/crime/step", payload, {
          skeleton: true,
          busyMsg: "发问已递出，正在等候对方回应……",
          okMsg: "",
          onOk: () => {
            G.drawer.free_text = "";
            writeDraft();
          },
        });
        break;
      }
      case "arrest":
        runMutation("/api/crime/arrest", { arrest_id: G.arrestId || "unsolved" }, { okMsg: "人犯已押至公堂，正式升堂。" });
        break;
      case "arrest-unsolved":
        if (window.confirm("确定不指名缉拿，以存疑卷宗开堂审阅吗？")) {
          runMutation("/api/crime/arrest", { arrest_id: "unsolved" }, { okMsg: "未指名缉拿，开堂审阅卷内悬案。" });
        }
        break;
      case "unsolved-direct":
        if (window.confirm("确定不指名定罪、将本案直接结作悬案（人犯在逃）吗？")) {
          runMutation(
            "/api/crime/verdict",
            { verdict: { accused_id: "unsolved" } },
            { okMsg: "本案暂以悬案归档。" }
          );
        }
        break;
      case "scroll-chat-bottom": {
        const stream = G.overlayEl && G.overlayEl.querySelector(".cg-chat-stream");
        if (stream) stream.scrollTop = stream.scrollHeight;
        break;
      }
      case "run-trial": {
        const c = (G.sess && G.sess.court) || {};
        const curAct = (c.actions || []).find((a) => a.id === G.courtActionId);
        const cd = G.courtDraft;
        const payload = { action_id: G.courtActionId };
        const targetKind = (curAct && curAct.target_kind) || "none";
        const evKind = (curAct && curAct.evidence_kind) || "none";
        const extraField = (curAct && curAct.extra_field) || "";
        const usesTopic = Boolean(curAct && curAct.uses_topic);
        const usesFreeText = !curAct || curAct.uses_free_text !== false;
        if (targetKind === "pressure" && cd.pressure_target_id) payload.target_id = cd.pressure_target_id;
        else if (targetKind === "summon" && cd.summon_target_id) payload.target_id = cd.summon_target_id;
        else if (targetKind === "present" && cd.present_target_id) payload.target_id = cd.present_target_id;
        if (evKind !== "none" && cd.evidence_id) payload.evidence_id = cd.evidence_id;
        if (evKind === "ruling") payload.mode = cd.ruling_mode === "admit" ? "admit" : "exclude";
        if (extraField === "open_court") payload.open_court = cd.open_court || "公开";
        if (usesTopic && cd.topic) payload.topic = cd.topic;
        if (usesFreeText && cd.free_text) payload.free_text = cd.free_text.slice(0, 120);
        runMutation("/api/crime/trial_step", payload, {
          skeleton: !curAct || !curAct.quick_exec,
          busyMsg: "堂上正在应答，法庭记录即将落笔……",
          okMsg: "",
          onOk: () => {
            G.courtDraft.free_text = "";
          },
        });
        break;
      }
      case "toggle-verdict-panel":
        G.verdictOpen = !G.verdictOpen;
        renderModal();
        break;
      case "verdict-unsolved-quick":
        if (window.confirm("确定不指名定罪、将本案结作悬案（人犯在逃）吗？")) {
          runMutation("/api/crime/verdict", { verdict: { accused_id: "unsolved" } }, { okMsg: "本案以悬案收束。" });
        }
        break;
      case "confirm-verdict": {
        syncVerdictDraft();
        const vd = G.vDraft;
        const court = (G.sess && G.sess.court) || {};
        const effAcc = (vd.accused_id && vd.accused_id !== "none") ? vd.accused_id : (court.arrest_id || "unsolved");
        if (effAcc === "unsolved" && !window.confirm("裁决对象当前为「存疑悬案（人犯在逃）」，确定要以此归档吗？如需判真凶有罪，请把裁决对象改为嫌疑人。")) {
          break;
        }
        const verdict = {
          accused_id: effAcc,
          guilty: effAcc === "unsolved" ? false : vd.guilty !== false,
          tier: vd.tier || "standard",
          step: Number(vd.step) || 0,
          reasons: (vd.reasons && vd.reasons.length ? vd.reasons : ["依律常例"]),
          riders: vd.riders || [],
        };
        if (verdict.guilty) {
          verdict.sentence_mode = vd.sentence_mode === "custom" ? "custom" : "structured";
          if (verdict.sentence_mode === "custom") {
            verdict.custom_sentence = String(vd.custom_sentence || "").trim();
            if (verdict.custom_sentence.length < 2) {
              G.statusMsg = "请先填写至少 2 个字的自由判词。";
              G.statusType = "warn";
              renderModal();
              break;
            }
            verdict.custom_severity = Number(vd.custom_severity != null ? vd.custom_severity : 52);
          } else {
            verdict.sentence_form = vd.sentence_form || "imprisonment";
            verdict.sentence_amount = Number(vd.sentence_amount) || 0;
            verdict.sentence_life = Boolean(vd.sentence_life);
            verdict.death_method = vd.death_method || "斩决";
            verdict.extra_fine_months = Number(vd.extra_fine_months) || 0;
          }
        }
        runMutation("/api/crime/verdict", { verdict: verdict }, { okMsg: "惊堂木落，判词已宣。可落印入志生成增刊。" });
        break;
      }
      case "finalize":
        runMutation(
          "/api/crime/generate",
          { force_new_article: Boolean(G.sess && G.sess.result) },
          {
            busyMsg: "正在汇编侦讯笔录与法庭记录，并撰写案件影响……",
            okMsg: "增刊已写入当年杂志并生成完成！",
          }
        ).then((ok) => {
          if (ok && G.sess && G.sess.result) {
            const recs = (G.data.records || {})[String(G.year)] || {};
            recs[G.caseId] = G.sess.result;
            if (!G.data.records) G.data.records = {};
            G.data.records[String(G.year)] = recs;
          }
        });
        break;
      default:
        break;
    }
  };

  const handleModalChange = (el) => {
    const field = el.getAttribute("data-cg-field");
    const cfield = el.getAttribute("data-cg-cfield");
    const vfield = el.getAttribute("data-cg-vfield");
    const reason = el.getAttribute("data-cg-reason");
    const rider = el.getAttribute("data-cg-rider");
    const vlife = el.getAttribute("data-cg-vlife");

    if (vlife) {
      G.vDraft.sentence_life = Boolean(el.checked);
      renderModal();
      return;
    }

    if (field) {
      if (field === "arrest_id") G.arrestId = el.value;
      else G.drawer[field] = el.value;
      if (field === "free_text") writeDraft();
      if (field !== "free_text") renderModal();
      return;
    }
    if (cfield) {
      G.courtDraft[cfield] = el.value;
      if (cfield !== "free_text") renderModal();
      return;
    }
    if (vfield) {
      if (vfield === "guilty") G.vDraft.guilty = el.value === "true";
      else if (vfield === "step" || vfield === "sentence_amount" || vfield === "extra_fine_months" || vfield === "custom_severity") G.vDraft[vfield] = Number(el.value) || 0;
      else G.vDraft[vfield] = el.value;
      if (vfield === "accused_id") G.vDraftTouched = true;
      if (vfield === "accused_id" && el.value !== "unsolved") {
        G.vDraft.step = 0;
      }
      if (vfield !== "custom_sentence") renderModal();
      return;
    }
    if (reason) {
      const cur = G.vDraft.reasons || [];
      const idx = cur.indexOf(reason);
      if (el.checked && idx < 0) cur.push(reason);
      else if (!el.checked && idx >= 0) cur.splice(idx, 1);
      G.vDraft.reasons = cur;
      renderModal();
      return;
    }
    if (rider) {
      const cur = G.vDraft.riders || [];
      const idx = cur.indexOf(rider);
      if (el.checked && idx < 0) cur.push(rider);
      else if (!el.checked && idx >= 0) cur.splice(idx, 1);
      G.vDraft.riders = cur;
      renderModal();
    }
  };

  const renderEntryCardContent = (card, year) => {
    const bundle = (G.data.years || {})[String(year)] || null;
    const recs = (G.data.records || {})[String(year)] || {};
    const cases = (bundle && bundle.cases) || [];
    const isStaleYear = (G.data.stale_years || []).map(Number).indexOf(Number(year)) >= 0;
    const defaultCase = cases.find((c) => !recs[c.case_id]) || cases[0] || null;

    let rowsHtml = "";
    if (cases.length) {
      rowsHtml =
        '<div class="cg-case-list">' +
        cases
          .map((c, idx) => {
            const r = recs[c.case_id];
            const summary = c.summary || {};
            const badge = r
              ? '<span class="cg-entry-badge">' + esc(SOLVE_ZH[(r.outcome || {}).solve_tier] || "已结案") + "</span>" +
                ((r.outcome || {}).evaluation && r.outcome.evaluation.grade ? '<span class="cg-grade-badge">' + esc(r.outcome.evaluation.grade) + " 等</span>" : "")
              : '<span class="cg-entry-badge cg-muted">未审结</span>';
            return (
              '<div class="cg-case-row">' +
              '<div class="cg-case-row-info"><strong>第 ' + (idx + 1) + " 案 · " + esc(summary.crime_zh || "刑案") + "（" + esc(summary.place || "") + "）</strong>" +
              (c.variant_label ? '<span class="cg-tag">' + esc(c.variant_label) + "</span>" : "") + badge +
              (r ? "<span class=\"cg-case-title\">《" + esc(r.title || "增刊") + "》</span>" : "") +
              "</div>" +
              '<div class="cg-case-row-btns">' +
              '<button type="button" class="cg-btn cg-btn-sm cg-btn-primary" data-cg-open="' + esc(c.case_id) + '">' + (r ? "查看本局 / 重开续玩" : "开始侦审此案") + "</button>" +
              (r && r.article_md ? '<button type="button" class="cg-btn cg-btn-sm" data-cg-read="' + esc(c.case_id) + '">离线读增刊</button>' : "") +
              (r || G.protocolOk ? '<button type="button" class="cg-btn cg-btn-sm" data-cg-fresh="' + esc(c.case_id) + '">重玩新局</button>' : "") +
              (r ? '<button type="button" class="cg-btn cg-btn-sm cg-btn-danger" data-cg-del="' + esc(c.case_id) + '">删除增刊</button>' : "") +
              "</div></div>"
            );
          })
          .join("") +
        "</div>";
    }

    const selHtml = cases.length
      ? '<div class="cg-entry-actions">' +
        '<select class="cg-select" data-cg-entry-select>' +
        cases
          .map(
            (c) =>
              '<option value="' + esc(c.case_id) + '"' + (defaultCase && c.case_id === defaultCase.case_id ? " selected" : "") + ">" +
              esc((c.summary || {}).crime_zh || "刑案") + " · " + esc((c.summary || {}).place || "") +
              (recs[c.case_id] ? "（已审结）" : "") + "</option>"
          )
          .join("") +
        "</select>" +
        '<button type="button" class="cg-btn cg-btn-primary" data-cg-entry-start>开启所选案件侦审</button></div>'
      : '<p class="cg-entry-desc">' +
        (isStaleYear
          ? "本年卷宗包为旧版格式。请先游玩并生成新年份的存档期次（自动附 v2 多案卷宗包），或使用已落盘的 v2 成稿增刊。"
          : "本年暂无 v2 互动卷宗包。重新生成该年内容后将自动附带 5 桩可独立侦审的案件。") +
        "</p>";

    card.innerHTML =
      '<div class="cg-entry-head">' +
      '<span class="cg-entry-title">⚖ 本年卷宗 · 互动侦审与法庭笔录（' + esc(year) + " 年）</span>" +
      '<span class="cg-entry-badge">' + (G.protocolOk ? "本地服务已就绪" : "需启动本地服务游玩") + "</span>" +
      "</div>" +
      '<p class="cg-entry-desc">第一幕多场所动态侦讯（随案型、伤害分级、时代科技与现行法律动态装配，附 0 AP 贴身师爷与证物印证合卷）；第二幕公堂多角色过堂与法官强权；第三幕落槌揭晓真相与评分，一键生成「侦讯笔录 · 法庭记录 · 案件影响」三节增刊。游玩请保持 <code>启动审案游戏.bat</code> 窗口开启。</p>' +
      (isStaleYear ? '<div class="cg-status cg-status-warn">提示：检测到本地内嵌数据含旧版卷宗年份 ' + esc(year) + "。</div>" : "") +
      rowsHtml +
      selHtml;

    if (!card.__cgBound) {
      card.__cgBound = true;
      card.addEventListener("click", (e) => {
        const t = e.target;
        if (!t || typeof t.closest !== "function") return;
        const openBtn = t.closest("[data-cg-open]");
        const readBtn = t.closest("[data-cg-read]");
        const freshBtn = t.closest("[data-cg-fresh]");
        const delBtn = t.closest("[data-cg-del]");
        const startBtn = t.closest("[data-cg-entry-start]");
        if (openBtn) openCase(year, openBtn.getAttribute("data-cg-open"), false);
        else if (readBtn) openOfflineRecord(year, readBtn.getAttribute("data-cg-read"));
        else if (freshBtn) openCase(year, freshBtn.getAttribute("data-cg-fresh"), true);
        else if (delBtn) deleteCase(year, delBtn.getAttribute("data-cg-del"));
        else if (startBtn) {
          const sel = card.querySelector("[data-cg-entry-select]");
          openCase(year, sel && sel.value ? sel.value : (defaultCase && defaultCase.case_id), false);
        }
      });
    }
  };

  const deleteCase = (year, caseId) => {
    if (typeof confirm === "function" && !confirm("确定移除本案的增刊标记块、游玩记录与本地会话吗？")) return Promise.resolve(false);
    if (!G.protocolOk) {
      if (typeof alert === "function") alert("请先双击「启动审案游戏.bat」启动本地服务后再删除增刊。");
      return Promise.resolve(false);
    }
    return apiPost("/api/crime/reset", {
      folder: G.data.folder,
      year: Number(year),
      case_id: caseId,
    })
      .then(({ body: j }) => {
        if (!j || !j.ok) {
          if (typeof alert === "function") alert("删除失败：" + ((j && j.error) || "未知原因"));
          return false;
        }
        G.data.records[String(year)] = j.records || {};
        if (typeof location !== "undefined" && location.reload) location.reload();
        return true;
      })
      .catch((e) => {
        if (typeof alert === "function") alert("删除请求失败：" + e);
        return false;
      });
  };

  const CrimeGame = {
    init: (cfg) => {
      G.data = cfg || null;
      if (G.data) {
        checkHealth().then(() => {
          document.querySelectorAll(".cg-entry-card[data-cg-year]").forEach((el) => {
            renderEntryCardContent(el, el.getAttribute("data-cg-year"));
          });
        });
      }
    },
    mountCard: (paperEl, year) => {
      if (!paperEl || !G.data) return;
      G.paperEl = paperEl;
      const old = paperEl.querySelector(".cg-entry-card");
      if (old) old.remove();
      const card = document.createElement("section");
      card.className = "cg-entry-card";
      card.setAttribute("data-cg-year", String(year));
      renderEntryCardContent(card, year);
      paperEl.appendChild(card);
    },
    open: (year, caseId, fresh) => openCase(year, caseId, Boolean(fresh)),
    close: () => closeModal(),
    _debugState: () => G,
  };

  if (typeof window !== "undefined") window.CrimeGame = CrimeGame;
  if (typeof module !== "undefined" && module.exports) module.exports = CrimeGame;
})();
