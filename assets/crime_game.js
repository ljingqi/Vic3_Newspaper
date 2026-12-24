/* 罪案与法网 · 互动侦审小游戏前端 (assets/crime_game.js)
 * 支持：
 * 1. 纯离线（file://）游玩两幕侦审（第一幕警察侦办 → 第二幕法官审理 → 真相揭晓）；
 * 2. 同一年多案池（默认 5 桩各不相同的案件），可连续游玩并逐篇追加到当年杂志末尾；
 * 3. 连接本地服务（127.0.0.1:18360）后一键调用杂志原管线生成 5 板块特稿并刷新阅读页。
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

  const SOLVE_ZH = {
    convicted: "破案定罪",
    acquitted: "无罪开释",
    unsolved: "悬案收束",
  };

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
      if (window.location && /^https?:$/.test(window.location.protocol)) {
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
          + '<p class="cg-entry-desc" style="margin:0">新生成的年份将自动附带多桩可互动卷宗，玩家可分别扮演警察侦办与法官审理，结案后按杂志原管线生成特稿追加至此。</p>';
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
          return '<div class="cg-case-row">'
            + '<div class="cg-case-row-info">'
            + '<strong>第' + (idx + 1) + '案 · ' + esc(c.summary.crime_zh) + '案</strong>'
            + '<span class="cg-entry-badge">' + esc(badge) + '</span>'
            + '<span>《' + esc(r.title || "") + '》' + (sent ? ' — ' + esc(sent) : '') + '</span>'
            + '</div>'
            + '<div class="cg-case-row-btns">'
            + '<button type="button" class="cg-btn cg-btn-sm" data-cg-play="' + esc(c.case_id) + '">重审（覆盖）</button>'
            + '<button type="button" class="cg-btn cg-btn-sm cg-btn-danger" data-cg-del="' + esc(c.case_id) + '">删除增刊</button>'
            + '</div>'
            + '</div>';
        }).join("") + '</div>';
      }

      const optHtml = cases.map(function (c, idx) {
        const doneMark = recs[c.case_id] ? " [已审结]" : " [未侦办]";
        return '<option value="' + esc(c.case_id) + '"' + (c.case_id === nextCase.case_id ? " selected" : "") + '>'
          + '第' + (idx + 1) + '案：' + esc(c.summary.crime_zh) + '案（' + esc(c.summary.place) + '）' + doneMark
          + '</option>';
      }).join("");

      card.innerHTML =
        '<div class="cg-entry-head">'
        + '<span class="cg-entry-title">⚖ 本年卷宗 · 互动侦办与审理（' + esc(year) + '年）</span>'
        + '<span class="cg-entry-badge">已审结 ' + playedCount + ' / ' + cases.length + ' 案</span>'
        + '</div>'
        + '<p class="cg-entry-desc">第一幕扮演捕头勘验取证、识破诡计并缉拿疑犯；第二幕扮演主审官依本年刑法框架定罪量刑。结案后一键生成 5 板块特稿追加在本期杂志下方，同一年可连玩多案。</p>'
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

      const draft = fresh ? null : this._loadDraft(year, caseObj.case_id);
      if (fresh) this._clearDraft(year, caseObj.case_id);

      const defaultTier = (caseObj.penal.allowed_tiers || ["standard"]).indexOf("standard") >= 0
        ? "standard" : (caseObj.penal.allowed_tiers[0] || "standard");

      this.state = {
        year: Number(year),
        caseId: caseObj.case_id,
        caseObj: caseObj,
        act: (draft && draft.act) || 1,
        actions: (draft && Array.isArray(draft.actions)) ? draft.actions : [],
        arrestId: (draft && draft.arrestId) || null,
        guilty: (draft && typeof draft.guilty === "boolean") ? draft.guilty : true,
        tier: (draft && draft.tier) || defaultTier,
        stepIdx: (draft && typeof draft.stepIdx === "number") ? draft.stepIdx : 2,
        reasons: (draft && Array.isArray(draft.reasons)) ? draft.reasons : ["依律常例"],
        generating: false,
        statusMsg: "",
        statusType: "",
        generatedRec: null,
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
      const map = {};
      (st.caseObj.actions || []).forEach(function (a) { map[a.id] = a.cost; });
      return st.actions.reduce(function (acc, id) { return acc + (map[id] || 0); }, 0);
    },

    _renderModal: function () {
      if (!this.overlayEl || !this.state) return;
      const st = this.state;
      const c = st.caseObj;
      const modal = this.overlayEl.querySelector(".cg-modal");
      const act = st.act;

      const headHtml =
        '<div class="cg-modal-head">'
        + '<div class="cg-modal-title">⚖ ' + esc(st.year) + '年 · ' + esc(c.summary.crime_zh) + '案（' + esc(c.summary.place) + '）</div>'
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

    _renderAct1: function () {
      const st = this.state;
      const c = st.caseObj;
      const spent = this._spentDays();
      const left = Math.max(0, c.max_days - spent);
      const doneSet = {};
      st.actions.forEach(function (id) { doneSet[id] = true; });

      // 行动分组
      const groups = ["现场", "人证", "专项", "嫌疑人", "非常"];
      let actsHtml = "";
      groups.forEach(function (g) {
        const list = (c.actions || []).filter(function (a) { return a.group === g; });
        if (!list.length) return;
        actsHtml += '<div class="cg-act-group-lbl">' + esc(g) + '</div>';
        list.forEach(function (a) {
          const isDone = Boolean(doneSet[a.id]);
          const cantAfford = (!isDone && a.cost > left);
          const cls = "cg-btn cg-act-btn"
            + (isDone ? " done" : "")
            + (g === "非常" ? " torture" : "");
          actsHtml += '<button type="button" class="' + cls + '" data-cg-act="' + esc(a.id) + '"'
            + ((isDone || cantAfford) ? ' disabled' : '') + '>'
            + '<span class="cg-act-btn-top"><span>' + (isDone ? '✓ ' : '') + esc(a.label) + '</span>'
            + '<span>' + (a.cost === 0 ? '免费' : (a.cost + '日')) + '</span></span>'
            + '<span class="cg-act-btn-desc">' + esc(a.desc) + '</span>'
            + '</button>';
        });
      });

      // 线索墙
      let cluesHtml = "";
      if (!st.actions.length) {
        cluesHtml = '<p style="color:var(--muted,#777);font-size:0.86rem">尚未展开侦办。建议先点击左侧「勘验现场」（不耗差役日），再结合证人、物证与在场证明锁定真凶。</p>';
      } else {
        cluesHtml = st.actions.slice().reverse().map(function (aid) {
          const cl = c.clues[aid];
          if (!cl) return "";
          return '<div class="cg-clue-card" data-tag="' + esc(cl.tag) + '">'
            + '<div class="cg-clue-head"><span>' + esc(cl.title) + '</span>'
            + '<span class="cg-tag">' + esc(cl.tag) + '</span></div>'
            + '<div>' + esc(cl.text) + '</div>'
            + '</div>';
        }).join("");
      }

      // 嫌疑对象板
      const suspectsHtml = (c.suspects || []).map(function (s) {
        const tags = [];
        st.actions.forEach(function (aid) {
          const cl = c.clues[aid];
          if (cl && cl.target === s.id) tags.push(cl.tag);
        });
        const tagLine = tags.length
          ? '<div style="margin-bottom:0.4rem">' + tags.map(function (t) {
            return '<span class="cg-tag" style="margin-right:0.25rem">' + esc(t) + '</span>';
          }).join("") + '</div>'
          : '';
        return '<div class="cg-suspect-card">'
          + '<div class="cg-suspect-name">' + esc(s.name) + '</div>'
          + '<div class="cg-suspect-meta">'
          + esc([s.culture_zh, s.religion_zh, s.job_zh, s.class_zh, s.state_zh, s.literacy_tier].filter(Boolean).join(" · "))
          + '</div>'
          + tagLine
          + '<button type="button" class="cg-btn cg-btn-primary cg-btn-sm" data-cg-arrest="' + esc(s.id) + '">🔒 缉拿归案，移送公堂</button>'
          + '</div>';
      }).join("");

      return '<div class="cg-brief-bar">'
        + '<div><strong>案情简报：</strong>' + esc(c.summary.case_head) + '</div>'
        + '<div><strong>受害者：</strong>' + esc(c.summary.victim_brief) + '</div>'
        + (c.summary.ransom_line ? '<div><strong>赎金：</strong>' + esc(c.summary.ransom_line) + '</div>' : '')
        + '<div class="cg-days-bar">'
        + '<span>' + esc(c.police.police_card) + '</span>'
        + '<span>剩余差役日：<span class="cg-days-num">' + left + ' / ' + c.max_days + '</span></span>'
        + '</div>'
        + '</div>'
        + '<div class="cg-act1-grid">'
        + '<div class="cg-panel"><h4 class="cg-panel-title">侦办行动（捕头）</h4>' + actsHtml + '</div>'
        + '<div class="cg-panel"><h4 class="cg-panel-title">案卷线索墙（' + st.actions.length + '条）</h4>' + cluesHtml + '</div>'
        + '<div class="cg-panel"><h4 class="cg-panel-title">嫌疑对象与收网</h4>'
        + suspectsHtml
        + '<div style="margin-top:0.8rem;padding-top:0.65rem;border-top:1px dashed var(--border,#cbbba0)">'
        + '<button type="button" class="cg-btn cg-btn-sm" style="width:100%" data-cg-unsolved>📁 证据难继，存疑结案（悬案）</button>'
        + '</div>'
        + '</div>'
        + '</div>';
    },

    _renderAct2: function () {
      const st = this.state;
      const c = st.caseObj;
      const accused = (c.suspects || []).find(function (s) { return s.id === st.arrestId; }) || c.suspects[0];
      const menu = (c.sentencing && c.sentencing[accused.id]) || {};
      const tiers = c.penal.allowed_tiers || Object.keys(menu);
      const curTier = menu[st.tier] ? st.tier : (tiers[0] || "standard");
      const tierObj = menu[curTier] || { label: TIER_ZH[curTier] || curTier, steps: [{ severity: 50, sentence: "判处刑罚。" }] };
      const steps = tierObj.steps || [];
      const idx = Math.max(0, Math.min(steps.length - 1, st.stepIdx));
      const curStep = steps[idx] || { severity: 50, sentence: "判处刑罚。" };

      // 汇总第一幕线索
      const cluesHtml = st.actions.length
        ? st.actions.map(function (aid) {
          const cl = c.clues[aid];
          if (!cl) return "";
          const mark = cl.target === accused.id ? "【关联被告】" : "";
          return '<div class="cg-clue-card" data-tag="' + esc(cl.tag) + '">'
            + '<div class="cg-clue-head"><span>' + esc(mark + cl.title) + '</span>'
            + '<span class="cg-tag">' + esc(cl.tag) + '</span></div>'
            + '<div>' + esc(cl.text) + '</div></div>';
        }).join("")
        : '<p style="color:var(--muted,#777);font-size:0.86rem">侦办阶段未提交有效物证或人证。</p>';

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
        return '<button type="button" class="cg-chip' + (sel ? ' selected' : '') + '" data-cg-reason="' + esc(rt.label) + '">'
          + esc(rt.label) + '</button>';
      }).join("");

      return '<div class="cg-act2-grid">'
        + '<div class="cg-panel">'
        + '<h4 class="cg-panel-title">公堂案卷与被告陈词</h4>'
        + '<div style="font-size:0.9rem"><strong>在押被告：</strong>' + esc(accused.name)
        + '（' + esc([accused.culture_zh, accused.religion_zh, accused.job_zh, accused.class_zh].filter(Boolean).join("·")) + '）</div>'
        + '<div class="cg-quote-box"><strong>被告当庭辩白：</strong>' + esc(accused.defense) + '</div>'
        + '<div style="font-size:0.84rem;color:var(--muted,#555);margin-bottom:0.7rem">'
        + '<div><strong>现行刑法框架：</strong>' + esc(c.penal.framework) + (c.penal.basis ? '（依据：' + esc(c.penal.basis) + '）' : '') + '</div>'
        + (c.impact_ctx.state_line ? '<div>' + esc(c.impact_ctx.state_line) + '</div>' : '')
        + (c.impact_ctx.slogan_line ? '<div>' + esc(c.impact_ctx.slogan_line) + '</div>' : '')
        + '</div>'
        + '<h4 class="cg-panel-title">已移送证据（' + st.actions.length + '项）</h4>'
        + cluesHtml
        + '</div>'
        + '<div class="cg-panel">'
        + '<h4 class="cg-panel-title">主审官裁决台（法官）</h4>'
        + '<div class="cg-tier-row">'
        + '<button type="button" class="cg-btn cg-tier-btn' + (st.guilty ? ' selected' : '') + '" data-cg-guilty="1">⚖ 裁定有罪</button>'
        + '<button type="button" class="cg-btn cg-tier-btn' + (!st.guilty ? ' selected' : '') + '" data-cg-guilty="0">🕊 宣告无罪开释</button>'
        + '</div>'
        + sentPanelHtml
        + '<div style="margin-top:0.6rem"><strong style="font-size:0.84rem">判词理由（可选 1–3 项）：</strong>'
        + '<div class="cg-chips">' + chipsHtml + '</div></div>'
        + '<div style="display:flex;gap:0.5rem;margin-top:0.9rem">'
        + '<button type="button" class="cg-btn" data-cg-back>← 返回侦办</button>'
        + '<button type="button" class="cg-btn cg-btn-primary" style="flex:1" data-cg-gavel>🔨 落槌宣判，揭晓真相</button>'
        + '</div>'
        + '</div>'
        + '</div>';
    },

    _renderAct3: function () {
      const st = this.state;
      const c = st.caseObj;
      const truth = decodeTruth(c.truth_b64);
      const accused = st.arrestId
        ? (c.suspects || []).find(function (s) { return s.id === st.arrestId; })
        : null;
      const isRight = Boolean(accused && accused.id === truth.culprit_id);

      let verdictHeadline = "";
      let sentenceText = "";
      if (!accused) {
        verdictHeadline = "悬案未破 · 卷宗归档";
        sentenceText = "案件未移送公堂，真凶逍遥法外。";
      } else if (st.guilty) {
        const menu = (c.sentencing && c.sentencing[accused.id]) || {};
        const tObj = menu[st.tier] || { steps: [{ sentence: "判处刑罚。" }] };
        const step = tObj.steps[Math.max(0, Math.min(tObj.steps.length - 1, st.stepIdx))] || tObj.steps[0];
        sentenceText = step.sentence;
        verdictHeadline = isRight
          ? ("破案定罪 · 真凶伏法（" + esc(accused.name) + "）")
          : ("错判冤案 · 误拿无辜（" + esc(accused.name) + "）");
      } else {
        sentenceText = "当庭宣告无罪开释。";
        verdictHeadline = isRight
          ? ("无罪开释 · 疑犯脱网（" + esc(accused.name) + "）")
          : ("无罪开释 · 洗清蒙冤（" + esc(accused.name) + "）");
      }

      const bundle = this._yearBundle(st.year);
      const recs = this._yearRecords(st.year);
      const nextUnplayed = bundle && bundle.cases
        ? bundle.cases.find(function (x) { return x.case_id !== st.caseId && !recs[x.case_id]; })
        : null;

      let statusHtml = "";
      if (st.statusMsg) {
        statusHtml = '<div class="cg-status-msg ' + esc(st.statusType) + '">' + esc(st.statusMsg) + '</div>';
      }

      return '<div class="cg-reveal-box">'
        + '<div class="cg-reveal-verdict">' + verdictHeadline + '</div>'
        + '<div class="cg-reveal-row"><strong>你的判决：</strong>' + esc(sentenceText) + '</div>'
        + '<div class="cg-reveal-row"><strong>卷宗真相：</strong>真凶实为 <strong>' + esc(truth.culprit_name || "未知") + '</strong>；作案动机：' + esc(truth.motive_text || "—") + '</div>'
        + (truth.trick_name
          ? '<div class="cg-reveal-row"><strong>嫌疑人诡计：</strong>' + esc(truth.trick_name) + '（' + esc(truth.trick_desc || "") + '）</div>'
          : '<div class="cg-reveal-row"><strong>嫌疑人诡计：</strong>本案未施展额外诡计。</div>')
        + '<div class="cg-reveal-row" style="color:var(--muted,#666)"><strong>刑名师爷拟议参考：</strong>原引擎破案分 '
        + esc((truth.engine_ref && truth.engine_ref.solve_score) || "—")
        + '，参考量刑档：' + esc(TIER_ZH[(truth.engine_ref && truth.engine_ref.verdict_tier)] || "—") + '</div>'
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

    _bindModalEvents: function (modal) {
      const self = this;
      const st = this.state;

      const closeBtn = modal.querySelector("[data-cg-close]");
      if (closeBtn) closeBtn.addEventListener("click", function () { self.close(); });

      modal.querySelectorAll("[data-cg-act]").forEach(function (btn) {
        btn.addEventListener("click", function () {
          const aid = btn.getAttribute("data-cg-act");
          if (st.actions.indexOf(aid) >= 0) return;
          st.actions.push(aid);
          self._saveDraft();
          self._renderModal();
        });
      });

      modal.querySelectorAll("[data-cg-arrest]").forEach(function (btn) {
        btn.addEventListener("click", function () {
          st.arrestId = btn.getAttribute("data-cg-arrest");
          st.act = 2;
          self._saveDraft();
          self._renderModal();
        });
      });

      const unBtn = modal.querySelector("[data-cg-unsolved]");
      if (unBtn) {
        unBtn.addEventListener("click", function () {
          st.arrestId = null;
          st.act = 3;
          self._saveDraft();
          self._renderModal();
        });
      }

      modal.querySelectorAll("[data-cg-guilty]").forEach(function (btn) {
        btn.addEventListener("click", function () {
          st.guilty = btn.getAttribute("data-cg-guilty") === "1";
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
          const r = btn.getAttribute("data-cg-reason");
          const i = st.reasons.indexOf(r);
          if (i >= 0) st.reasons.splice(i, 1);
          else if (st.reasons.length < 3) st.reasons.push(r);
          self._saveDraft();
          self._renderModal();
        });
      });

      const backBtn = modal.querySelector("[data-cg-back]");
      if (backBtn) {
        backBtn.addEventListener("click", function () {
          st.act = 1;
          self._saveDraft();
          self._renderModal();
        });
      }

      const gavelBtn = modal.querySelector("[data-cg-gavel]");
      if (gavelBtn) {
        gavelBtn.addEventListener("click", function () {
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

    _submitGenerate: function () {
      const self = this;
      const st = this.state;
      if (!st || st.generating) return;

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
          const steps = (((st.caseObj.sentencing || {})[st.arrestId] || {})[st.tier] || {}).steps || [];
          const step = steps[Math.max(0, Math.min(steps.length - 1, st.stepIdx))] || steps[0];
          if (step) sev = step.severity;
        }
        const payload = {
          folder: self.data.folder,
          year: st.year,
          case_id: st.caseId,
          actions: st.actions,
          arrest_id: st.arrestId,
          verdict: st.arrestId ? {
            guilty: st.guilty,
            tier: st.tier,
            severity: sev,
            reasons: st.reasons,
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
            self._clearDraft(st.year, st.caseId);
            st.statusMsg = "特稿《" + ((j.record && j.record.title) || "罪案增刊")
              + "》已追加至 " + st.year + " 年杂志末尾并重建阅读页！"
              + (j.warning ? "（提示：" + j.warning + "）" : "");
            st.statusType = "ok";

            // 立即刷新页面上的杂志正文，无需整页重刷即可看到新特稿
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
  };

  window.CrimeGame = CrimeGame;
})();
