/* V3 Journal 电影剧本互动工坊前端引擎 (assets/movie_studio.js)
   左边排列组合（零区本年史料 + 12大类188元素 + HAC式实时协同评算），右边剧场呈现。 */

(function () {
  "use strict";

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  const CN_NUM = ["一", "二", "三", "四", "五", "六", "七", "八", "九", "十", "十一", "十二"];
  const MIX_COLORS = ["#8a3b22", "#2d5a7b", "#5c6f3e"];

  const MovieStudio = {
    data: null,
    byId: {},
    byCat: {},
    synPairs: new Set(),
    year: null,
    recipe: null,
    locked: new Set(),
    collapsed: {},
    hoverEl: null,
    searchQuery: "",
    scriptsByYear: {},
    activeScriptId: null,     // null => 右侧显示蓝图预览；非空 => 显示该剧本
    serverPreview: null,      // /api/movie/preview 返回的详细 StoryBible
    serverState: "offline",   // checking | online | nokey | offline
    serverModel: "",
    generating: false,
    genStartMs: 0,
    genTimer: null,
    bannerMsg: null,          // {kind: "warn"|"err", html: "..."}
    mountEl: null,

    init: function (studioData) {
      this.data = studioData || {};
      this.byId = {};
      this.byCat = {};
      this.synPairs = new Set();

      const cat = this.data.catalog || {};
      (cat.categories || []).forEach((c) => {
        this.byCat[c.key] = [];
        this.collapsed[c.key] = !c.default_open;
      });
      this.collapsed["_year"] = false;

      (cat.elements || []).forEach((e) => {
        this.byId[e.id] = e;
        if (!this.byCat[e.category]) this.byCat[e.category] = [];
        this.byCat[e.category].push(e);
      });
      (cat.trait_synergies || []).forEach((pair) => {
        if (pair && pair.length >= 2) {
          this.synPairs.add(pair[0] + "|" + pair[1]);
          this.synPairs.add(pair[1] + "|" + pair[0]);
        }
      });

      this.scriptsByYear = {};
      const rawScripts = this.data.scripts || {};
      Object.keys(rawScripts).forEach((yk) => {
        this.scriptsByYear[Number(yk)] = (rawScripts[yk] || []).slice();
      });

      // 不在页面加载/刷新时主动探测 127.0.0.1，避免 file:// 阅读页触发浏览器
      // 「尝试访问设备上的其他应用和服务」权限弹窗；仅同源本地服务在切入工坊页签时检测。
      this.serverState = this.isLocalServerPage() ? "checking" : "offline";
    },

    isLocalServerPage: function () {
      try {
        return (
          (window.location.protocol === "http:" || window.location.protocol === "https:") &&
          (window.location.hostname === "127.0.0.1" || window.location.hostname === "localhost")
        );
      } catch (e) {
        return false;
      }
    },

    apiBase: function () {
      if (this.isLocalServerPage()) {
        return window.location.origin;
      }
      const port = (this.data && this.data.server_port) || 18360;
      return "http://127.0.0.1:" + port;
    },

    checkHealth: function () {
      const ctrl = typeof AbortController !== "undefined" ? new AbortController() : null;
      const tid = ctrl ? setTimeout(() => ctrl.abort(), 2200) : null;
      return fetch(this.apiBase() + "/api/health", {
        method: "GET",
        signal: ctrl ? ctrl.signal : undefined,
      })
        .then((r) => r.json())
        .then((j) => {
          if (tid) clearTimeout(tid);
          if (j && j.ok) {
            this.serverState = j.has_api_key ? "online" : "nokey";
            this.serverModel = j.model || "";
          } else {
            this.serverState = "offline";
          }
          this.updateStatusBadge();
          return this.serverState;
        })
        .catch(() => {
          if (tid) clearTimeout(tid);
          this.serverState = "offline";
          this.updateStatusBadge();
          return "offline";
        });
    },

    syncScriptsFromServer: function (yr) {
      if (this.serverState !== "online" && this.serverState !== "nokey") return;
      const folder = (this.data && this.data.folder) || "";
      const url =
        this.apiBase() +
        "/api/movie/list?folder=" +
        encodeURIComponent(folder) +
        "&year=" +
        encodeURIComponent(yr);
      fetch(url)
        .then((r) => r.json())
        .then((j) => {
          if (j && j.ok && Array.isArray(j.scripts) && this.year === yr) {
            this.scriptsByYear[yr] = j.scripts;
            if (this.activeScriptId && !j.scripts.some((s) => s.id === this.activeScriptId)) {
              this.activeScriptId = j.scripts.length ? j.scripts[j.scripts.length - 1].id : null;
            }
            this.renderRight();
          }
        })
        .catch(() => {});
    },

    yearCtx: function (yr) {
      const y = yr != null ? yr : this.year;
      return ((this.data && this.data.years) || {})[String(y)] || null;
    },

    draftKey: function (yr) {
      const f = (this.data && this.data.folder) || "default";
      return "v3j_movie_draft_" + f + "_" + yr;
    },

    saveDraft: function () {
      if (this.year == null || !this.recipe) return;
      try {
        localStorage.setItem(this.draftKey(this.year), JSON.stringify(this.recipe));
      } catch (e) {}
    },

    loadDraftOrDefault: function (yr) {
      const yctx = this.yearCtx(yr);
      try {
        const raw = localStorage.getItem(this.draftKey(yr));
        if (raw) {
          const parsed = JSON.parse(raw);
          if (parsed && typeof parsed === "object") {
            return this.normalizeRecipe(parsed, yctx);
          }
        }
      } catch (e) {}
      if (yctx && yctx.presets && yctx.presets.length) {
        return this.normalizeRecipe(JSON.parse(JSON.stringify(yctx.presets[0].recipe)), yctx);
      }
      return this.normalizeRecipe({}, yctx);
    },

    balanceGenrePcts: function (genres) {
      const arr = (genres || []).slice(0, 3).map((g) => ({
        id: typeof g === "string" ? g : g.id,
        pct: typeof g === "string" ? 0 : Math.max(0, Math.round(Number(g.pct) || 0)),
      }));
      const uniq = [];
      const seen = new Set();
      arr.forEach((g) => {
        if (g.id && !seen.has(g.id)) {
          seen.add(g.id);
          uniq.push(g);
        }
      });
      if (!uniq.length) return [];
      const total = uniq.reduce((s, g) => s + g.pct, 0);
      if (total <= 0) {
        const base = Math.floor(100 / uniq.length);
        uniq.forEach((g, i) => {
          g.pct = base + (i === 0 ? 100 - base * uniq.length : 0);
        });
        return uniq;
      }
      const scaled = uniq.map((g) => Math.max(10, Math.round((g.pct * 100) / total)));
      const diff = 100 - scaled.reduce((a, b) => a + b, 0);
      scaled[0] = Math.max(10, scaled[0] + diff);
      uniq.forEach((g, i) => {
        g.pct = scaled[i];
      });
      return uniq;
    },

    normalizeRecipe: function (r, yctx) {
      const src = r && typeof r === "object" ? r : {};
      const validIds = (val, cat, limit) => {
        const arr = Array.isArray(val) ? val : val ? [val] : [];
        const out = [];
        for (let i = 0; i < arr.length; i++) {
          const eid = typeof arr[i] === "object" && arr[i] ? arr[i].id : arr[i];
          if (eid && this.byId[eid] && this.byId[eid].category === cat && !out.includes(eid)) {
            out.push(eid);
            if (out.length >= limit) break;
          }
        }
        return out;
      };
      const rawGenres = src.genres || src.genre || [];
      const gList = (Array.isArray(rawGenres) ? rawGenres : [rawGenres]).filter((g) => {
        const id = typeof g === "object" && g ? g.id : g;
        return id && this.byId[id] && this.byId[id].category === "genre";
      });
      const states = (yctx && yctx.states) || [];
      const validEv = new Set(((yctx && yctx.events) || []).map((e) => e.id));
      const validFg = new Set(((yctx && yctx.figures) || []).map((f) => f.id));

      let anchorState = src.anchor_state || "";
      if ((!anchorState || !states.some((s) => s.name === anchorState)) && states.length) {
        anchorState = states[0].name;
      }
      const yrEv = Array.isArray(src.year_events)
        ? src.year_events.filter((id) => validEv.has(id)).slice(0, 5)
        : ((yctx && yctx.events) || []).filter((e) => e.default_checked).map((e) => e.id).slice(0, 3);
      const yrFg = Array.isArray(src.year_figures)
        ? src.year_figures.filter((id) => validFg.has(id)).slice(0, 2)
        : [];

      return {
        genres: this.balanceGenrePcts(gList),
        setting: validIds(src.setting, "setting", 2),
        protagonist: validIds(src.protagonist, "protagonist", 1)[0] || "",
        antagonist: validIds(src.antagonist, "antagonist", 1)[0] || "",
        supporting: validIds(src.supporting, "supporting", 3),
        theme: validIds(src.theme, "theme", 3),
        event: validIds(src.event, "event", 3),
        twist: validIds(src.twist, "twist", 2),
        macguffin: validIds(src.macguffin, "macguffin", 1)[0] || "",
        structure: validIds(src.structure, "structure", 1)[0] || "st_classic",
        tone: validIds(src.tone, "tone", 2),
        finale: validIds(src.finale, "finale", 1)[0] || "",
        anchor_state: anchorState,
        year_events: yrEv,
        year_figures: yrFg,
        medium_override: ["auto", "stage", "silent", "sound"].includes(src.medium_override)
          ? src.medium_override
          : "auto",
        director_note: String(src.director_note || "").slice(0, 120),
      };
    },

    collectIds: function (rec) {
      const ids = [];
      const add = (id) => {
        if (id && !ids.includes(id)) ids.push(id);
      };
      (rec.genres || []).forEach((g) => add(g.id));
      ["setting", "supporting", "theme", "event", "twist", "tone"].forEach((k) => {
        (rec[k] || []).forEach(add);
      });
      ["protagonist", "antagonist", "macguffin", "structure", "finale"].forEach((k) => add(rec[k]));
      return ids;
    },

    evaluate: function (rec, yctx) {
      const cat = this.data.catalog || {};
      const ids = this.collectIds(rec);
      const selSet = new Set(ids);
      const elems = ids.map((id) => this.byId[id]).filter(Boolean);

      const missing = [];
      if (!rec.genres.length) missing.push("类型与配比");
      if (!rec.setting.length) missing.push("舞台场景");
      if (!rec.protagonist) missing.push("主角原型");
      if (!rec.antagonist) missing.push("核心对手");
      if (!rec.finale) missing.push("结局原型");

      const n = elems.length;
      const cap = n <= 4 ? 6.2 : n <= 6 ? 7.4 : n <= 8 ? 8.4 : n <= 10 ? 9.2 : 9.9;

      let pairSum = 0;
      let pairCnt = 0;
      let strongest = null;
      let weakest = null;
      for (let i = 0; i < elems.length; i++) {
        const ti = elems[i].traits || [];
        const tiSet = new Set(ti);
        for (let j = i + 1; j < elems.length; j++) {
          const tj = elems[j].traits || [];
          let shared = 0;
          let synHit = 0;
          for (let a = 0; a < tj.length; a++) {
            if (tiSet.has(tj[a])) shared++;
            for (let b = 0; b < ti.length; b++) {
              if (this.synPairs.has(ti[b] + "|" + tj[a])) synHit++;
            }
          }
          const ps = Math.min(5.0, 2.4 + shared * 0.85 + Math.min(synHit, 3) * 0.4);
          pairSum += ps;
          pairCnt++;
          if (!strongest || ps > strongest.score) {
            strongest = { score: Math.round(ps * 10) / 10, a: elems[i].name, b: elems[j].name };
          }
          if (!weakest || ps < weakest.score) {
            weakest = { score: Math.round(ps * 10) / 10, a: elems[i].name, b: elems[j].name };
          }
        }
      }
      const avgSyn = pairCnt ? Math.round((pairSum / pairCnt) * 100) / 100 : 3.0;

      const goldenHits = [];
      let goldenBonus = 0;
      (cat.golden_combos || []).forEach((gc) => {
        const groups = gc.any_groups || [];
        if (groups.length && groups.every((grp) => grp.some((gid) => selSet.has(gid)))) {
          goldenHits.push(gc);
          goldenBonus += Number(gc.bonus) || 0.7;
        }
      });

      const clashHits = [];
      let clashPen = 0;
      (cat.clashes || []).forEach((cl) => {
        if ((cl.a || []).some((x) => selSet.has(x)) && (cl.b || []).some((y) => selSet.has(y))) {
          clashHits.push(cl);
          clashPen += Number(cl.penalty) || 0.6;
        }
      });

      const gMap = {};
      (rec.genres || []).forEach((g) => {
        gMap[g.id] = g.pct / 100;
      });
      let artNum = 0, artDen = 0, comNum = 0, comDen = 0;
      elems.forEach((e) => {
        const w = gMap[e.id] != null ? 2.2 * gMap[e.id] : 1.0;
        artNum += (Number(e.art) || 3) * w;
        artDen += w;
        comNum += (Number(e.commercial) || 3) * w;
        comDen += w;
      });
      let art = artDen ? Math.round((artNum / artDen) * 20) : 50;
      let com = comDen ? Math.round((comNum / comDen) * 20) : 50;
      art = Math.max(10, Math.min(100, art + goldenHits.length * 4));
      com = Math.max(10, Math.min(100, com + goldenHits.length * 3 - clashHits.length * 5));

      let positioning = "口碑与票房兼顾 · 均衡佳作";
      if (clashHits.length && art >= 65) positioning = "午夜邪典实验片";
      else if (art >= 76 && com >= 76) positioning = "叫好又叫座 · 影史双料";
      else if (art - com >= 12) positioning = "影评人宠儿 · 艺术佳作";
      else if (com - art >= 12) positioning = "大众热捧 · 商业卖座片";

      let eraStars = 3;
      let eraNote = "已融合当年基础时代风貌与器物质感";
      let eraBonus = 0;
      if (yctx) {
        const evSet = new Set(rec.year_events || []);
        const evTraits = new Set();
        (yctx.events || []).forEach((ev) => {
          if (evSet.has(ev.id)) (ev.traits || []).forEach((t) => evTraits.add(t));
        });
        const elTraits = new Set();
        elems.forEach((e) => (e.traits || []).forEach((t) => elTraits.add(t)));
        let overlap = 0;
        evTraits.forEach((t) => {
          if (elTraits.has(t)) overlap++;
        });
        const evN = evSet.size;
        const fgN = (rec.year_figures || []).length;
        if (evN === 0 && fgN === 0) {
          eraStars = 2;
          eraNote = "勾选上方本年大事件可大幅提升历史沉浸感";
        } else if (overlap >= 4 || (overlap >= 2 && fgN >= 1)) {
          eraStars = 5;
          eraBonus = 0.45;
          eraNote = "构思与本年核心时局高度共振";
        } else if (overlap >= 2 || evN >= 2) {
          eraStars = 4;
          eraBonus = 0.25;
          eraNote = "自然揉合了本年多项真实时事";
        } else {
          eraStars = 3;
          eraBonus = 0.1;
          eraNote = "已锚定本年历史舞台";
        }
      }

      const riskPts = elems.reduce((s, e) => s + (Number(e.censor_risk) || 0), 0);
      const fsl = (yctx && yctx.free_speech_law) || "";
      let censorLevel = "none";
      let censorTag = (yctx && yctx.censorship_tag) || "当季剧场演出本";
      let censorMsg = "言论环境宽松，剧作可自由针砭时弊";
      if (fsl === "law_outlawed_dissent" || fsl === "law_censorship") {
        const lawNm = fsl === "law_outlawed_dissent" ? "禁止异见" : "新闻审查";
        const hi = fsl === "law_outlawed_dissent" ? 6 : 8;
        const md = fsl === "law_outlawed_dissent" ? 3 : 4;
        if (riskPts >= hi) {
          censorLevel = "high";
          censorTag = "民间密传删节本 · 暗讽时局";
          censorMsg = `《${lawNm}》高审检预警：将以地下传抄与曲笔暗讽风味呈现`;
        } else if (riskPts >= md) {
          censorLevel = "watch";
          censorTag = "官署审检删改本";
          censorMsg = `《${lawNm}》审检关注：戏里戏外更具言论张力`;
        } else {
          censorMsg = `《${lawNm}》核准通过：选题稳妥`;
        }
      }

      const overload = n > 16;
      const overloadPen = overload ? (n - 16) * 0.25 : 0;
      const rawScore =
        4.2 +
        (avgSyn - 2.4) * 1.45 +
        Math.min(goldenBonus, 2.2) +
        eraBonus -
        Math.min(clashPen, 1.8) -
        overloadPen -
        missing.length * 0.6;
      const score = Math.round(Math.max(1.0, Math.min(cap, rawScore)) * 10) / 10;

      let grade = "奇趣实验 · 挑人邪典";
      if (missing.length) grade = "立项筹备中（尚缺必填项）";
      else if (score >= 9.0) grade = "影史留名 · 殿堂级";
      else if (score >= 8.0) grade = "院线王牌 · 必看佳作";
      else if (score >= 7.0) grade = "口碑上乘 · 精良制作";
      else if (score >= 5.8) grade = "中规中矩 · 稳健商业";

      return {
        score, cap, grade, art, commercial: com, positioning, avgSyn,
        eraStars, eraNote, goldenHits, clashHits,
        censorship: { level: censorLevel, tag: censorTag, message: censorMsg, riskPts },
        strongest, weakest, missing, totalCount: n, overload,
      };
    },

    pickRandom: function (arr) {
      return arr[Math.floor(Math.random() * arr.length)];
    },

    randomize: function () {
      const yctx = this.yearCtx();
      const rec = this.normalizeRecipe({}, yctx);
      const rpick = (cat) => this.pickRandom(this.byCat[cat]).id;
      const g1 = rpick("genre");
      let g2 = rpick("genre");
      while (g2 === g1) g2 = rpick("genre");
      rec.genres = Math.random() < 0.72
        ? [{ id: g1, pct: 60 }, { id: g2, pct: 40 }]
        : [{ id: g1, pct: 100 }];
      rec.setting = [rpick("setting")];
      if (Math.random() < 0.55) {
        const s2 = rpick("setting");
        if (s2 !== rec.setting[0]) rec.setting.push(s2);
      }
      rec.protagonist = rpick("protagonist");
      rec.antagonist = rpick("antagonist");
      rec.supporting = [rpick("supporting")];
      if (Math.random() < 0.6) {
        const c2 = rpick("supporting");
        if (c2 !== rec.supporting[0]) rec.supporting.push(c2);
      }
      rec.theme = [rpick("theme")];
      if (Math.random() < 0.55) {
        const th2 = rpick("theme");
        if (th2 !== rec.theme[0]) rec.theme.push(th2);
      }
      rec.event = [rpick("event")];
      if (Math.random() < 0.5) {
        const ev2 = rpick("event");
        if (ev2 !== rec.event[0]) rec.event.push(ev2);
      }
      rec.twist = [rpick("twist")];
      rec.macguffin = rpick("macguffin");
      rec.structure = rpick("structure");
      rec.tone = [rpick("tone")];
      rec.finale = rpick("finale");

      if (yctx && yctx.events && yctx.events.length) {
        const shuf = yctx.events.slice().sort(() => Math.random() - 0.5);
        rec.year_events = shuf.slice(0, Math.min(3, shuf.length)).map((e) => e.id);
      }
      this.recipe = rec;
      this.locked.clear();
      this.serverPreview = null;
      this.activeScriptId = null;
      this.saveDraft();
      this.renderAll();
    },

    optimizeLocal: function () {
      const yctx = this.yearCtx();
      const rpick = (cat) => this.pickRandom(this.byCat[cat]).id;
      const cur = JSON.parse(JSON.stringify(this.recipe));
      if (!cur.genres.length) cur.genres = [{ id: rpick("genre"), pct: 100 }];
      if (!cur.setting.length) cur.setting = [rpick("setting")];
      if (!cur.protagonist) cur.protagonist = rpick("protagonist");
      if (!cur.antagonist) cur.antagonist = rpick("antagonist");
      if (!cur.finale) cur.finale = rpick("finale");
      if (!cur.supporting.length) cur.supporting = [rpick("supporting")];
      if (!cur.theme.length) cur.theme = [rpick("theme")];
      if (!cur.event.length) cur.event = [rpick("event")];
      if (!cur.twist.length) cur.twist = [rpick("twist")];
      if (!cur.macguffin) cur.macguffin = rpick("macguffin");
      if (!cur.tone.length) cur.tone = [rpick("tone")];

      const obj = (r) => {
        const ev = this.evaluate(r, yctx);
        return ev.score + ev.eraStars * 0.25 + ev.goldenHits.length * 0.4 - ev.clashHits.length * 0.85;
      };

      let best = cur;
      let bestVal = obj(best);
      const singles = ["protagonist", "antagonist", "macguffin", "structure", "finale"];
      const multis = ["setting", "supporting", "theme", "event", "twist", "tone"];

      for (let step = 0; step < 140; step++) {
        const cand = JSON.parse(JSON.stringify(best));
        const kind = this.pickRandom(["genre", "single", "multi", "multi"]);
        if (kind === "genre") {
          const unlocked = cand.genres
            .map((g, i) => (this.locked.has(g.id) ? -1 : i))
            .filter((i) => i >= 0);
          if (unlocked.length) {
            const idx = this.pickRandom(unlocked);
            const used = new Set(cand.genres.map((g) => g.id));
            const pool = this.byCat.genre.filter((e) => !used.has(e.id));
            if (pool.length) cand.genres[idx].id = this.pickRandom(pool).id;
          } else if (cand.genres.length < 2 && Math.random() < 0.4) {
            const used = new Set(cand.genres.map((g) => g.id));
            const pool = this.byCat.genre.filter((e) => !used.has(e.id));
            if (pool.length) {
              cand.genres.push({ id: this.pickRandom(pool).id, pct: 40 });
              cand.genres = this.balanceGenrePcts(cand.genres);
            }
          }
        } else if (kind === "single") {
          const slot = this.pickRandom(singles);
          if (!this.locked.has(cand[slot])) {
            cand[slot] = rpick(slot);
          }
        } else {
          const slot = this.pickRandom(multis);
          const arr = cand[slot] || [];
          const unlocked = arr.map((id, i) => (this.locked.has(id) ? -1 : i)).filter((i) => i >= 0);
          if (unlocked.length) {
            const idx = this.pickRandom(unlocked);
            const pool = this.byCat[slot].filter((e) => !arr.includes(e.id));
            if (pool.length) arr[idx] = this.pickRandom(pool).id;
          }
        }
        const v = obj(cand);
        if (v > bestVal) {
          best = cand;
          bestVal = v;
        }
      }
      this.recipe = best;
      this.serverPreview = null;
      this.activeScriptId = null;
      this.saveDraft();
      this.renderAll();
    },

    clearRecipe: function () {
      const yctx = this.yearCtx();
      this.recipe = this.normalizeRecipe({
        anchor_state: this.recipe ? this.recipe.anchor_state : "",
        year_events: this.recipe ? this.recipe.year_events : [],
        year_figures: [],
        structure: "st_classic",
      }, yctx);
      this.locked.clear();
      this.serverPreview = null;
      this.activeScriptId = null;
      this.saveDraft();
      this.renderAll();
    },

    toggleElement: function (id) {
      const el = this.byId[id];
      if (!el) return;
      const cat = el.category;
      const spec = (this.data.catalog.categories || []).find((c) => c.key === cat);
      const maxN = spec ? spec.max : 1;

      if (cat === "genre") {
        const idx = this.recipe.genres.findIndex((g) => g.id === id);
        if (idx >= 0) {
          this.recipe.genres.splice(idx, 1);
          this.locked.delete(id);
          this.recipe.genres = this.balanceGenrePcts(this.recipe.genres);
        } else {
          if (this.recipe.genres.length >= maxN) {
            const rem = this.recipe.genres.pop();
            if (rem) this.locked.delete(rem.id);
          }
          this.recipe.genres.push({ id: id, pct: 35 });
          this.recipe.genres = this.balanceGenrePcts(this.recipe.genres);
        }
      } else if (maxN === 1) {
        if (this.recipe[cat] === id) {
          if (!spec || !spec.required) {
            this.recipe[cat] = "";
            this.locked.delete(id);
          }
        } else {
          if (this.recipe[cat]) this.locked.delete(this.recipe[cat]);
          this.recipe[cat] = id;
        }
      } else {
        const arr = this.recipe[cat] || [];
        const idx = arr.indexOf(id);
        if (idx >= 0) {
          arr.splice(idx, 1);
          this.locked.delete(id);
        } else {
          if (arr.length >= maxN) {
            const popped = arr.shift();
            if (popped) this.locked.delete(popped);
          }
          arr.push(id);
        }
        this.recipe[cat] = arr;
      }

      this.hoverEl = el;
      this.serverPreview = null;
      this.saveDraft();
      this.renderAll();
    },

    setGenrePct: function (id, newPct) {
      const gs = this.recipe.genres || [];
      if (gs.length <= 1) return;
      const idx = gs.findIndex((g) => g.id === id);
      if (idx < 0) return;
      const minOther = (gs.length - 1) * 10;
      const clamped = Math.max(10, Math.min(100 - minOther, Math.round(Number(newPct) || 50)));
      const rem = 100 - clamped;
      const others = gs.filter((_, i) => i !== idx);
      const otherSum = others.reduce((s, g) => s + g.pct, 0) || others.length;
      let acc = 0;
      others.forEach((g, k) => {
        if (k === others.length - 1) {
          g.pct = Math.max(10, rem - acc);
        } else {
          g.pct = Math.max(10, Math.round((rem * g.pct) / otherSum));
          acc += g.pct;
        }
      });
      gs[idx].pct = 100 - others.reduce((s, g) => s + g.pct, 0);
      this.saveDraft();
      this.renderLeft();
      if (!this.activeScriptId) this.renderRight();
    },

    requestPreview: function () {
      const ev = this.evaluate(this.recipe, this.yearCtx());
      if (ev.missing.length) {
        this.bannerMsg = {
          kind: "warn",
          html: "尚缺必填项：<b>" + esc(ev.missing.join("、")) + "</b>。请先在左侧补齐或点击「随机 / 智能凑局」。",
        };
        this.activeScriptId = null;
        this.renderRight();
        return;
      }
      this.bannerMsg = null;
      this.activeScriptId = null;
      this.checkHealth().then((st) => {
        if (st === "offline") {
          this.serverPreview = null;
          this.renderRight();
          return;
        }
        fetch(this.apiBase() + "/api/movie/preview", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            folder: this.data.folder,
            year: this.year,
            recipe: this.recipe,
          }),
        })
          .then((r) => r.json())
          .then((j) => {
            if (j && j.ok && j.preview) {
              this.serverPreview = j.preview;
            } else if (j && j.error) {
              this.bannerMsg = { kind: "err", html: esc(j.error) };
            }
            this.renderRight();
          })
          .catch(() => {
            this.renderRight();
          });
      });
    },

    startGenerate: function () {
      if (this.generating) return;
      const ev = this.evaluate(this.recipe, this.yearCtx());
      if (ev.missing.length) {
        this.bannerMsg = {
          kind: "warn",
          html: "尚缺必填项：<b>" + esc(ev.missing.join("、")) + "</b>。补齐后即可开拍生成！",
        };
        this.activeScriptId = null;
        this.renderRight();
        return;
      }

      this.bannerMsg = null;
      this.checkHealth().then((st) => {
        if (st === "offline") {
          this.bannerMsg = {
            kind: "warn",
            html:
              "<b>未检测到本地剧本工坊服务</b>（当前为纯离线静态阅读页）。<br>" +
              "请双击仓库根目录的 <code>启动剧本工坊.bat</code>（或保持 <code>启动监控.bat</code> / <code>启动续传.bat</code> 运行），" +
              "待左上角状态灯变绿后再次点击「开始生成梗概」即可一键落盘！",
          };
          this.renderRight();
          return;
        }
        if (st === "nokey") {
          this.bannerMsg = {
            kind: "err",
            html: "本地服务已连接，但 <code>config.json</code> 中尚未配置有效的 <code>deepseek_api_key</code>。",
          };
          this.renderRight();
          return;
        }

        this.generating = true;
        this.genStartMs = Date.now();
        this.activeScriptId = null;
        this.renderAll();

        if (this.genTimer) clearInterval(this.genTimer);
        this.genTimer = setInterval(() => {
          const el = document.getElementById("ms-gen-elapsed");
          if (el) {
            const sec = Math.floor((Date.now() - this.genStartMs) / 1000);
            el.textContent = sec + " 秒";
          }
        }, 500);

        const targetYear = this.year;
        fetch(this.apiBase() + "/api/movie/generate", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            folder: this.data.folder,
            year: targetYear,
            recipe: this.recipe,
          }),
        })
          .then((r) => r.json())
          .then((j) => {
            this.generating = false;
            if (this.genTimer) {
              clearInterval(this.genTimer);
              this.genTimer = null;
            }
            if (j && j.ok && j.script) {
              this.scriptsByYear[targetYear] = j.scripts || [j.script];
              this.activeScriptId = j.script.id;
              this.serverPreview = null;
              this.bannerMsg = null;
            } else {
              this.bannerMsg = {
                kind: "err",
                html: "生成失败：" + esc(String((j && j.error) || "未知错误").replace(/^生成失败\s*[:：]\s*/, "")),
              };
            }
            this.renderAll();
          })
          .catch((err) => {
            this.generating = false;
            if (this.genTimer) {
              clearInterval(this.genTimer);
              this.genTimer = null;
            }
            this.bannerMsg = {
              kind: "err",
              html: "请求本地服务异常：" + esc(err && err.message ? err.message : String(err)),
            };
            this.renderAll();
          });
      });
    },

    deleteScript: function (scriptId) {
      if (!scriptId || this.generating) return;
      if (!window.confirm("确定删除这部电影梗概草稿吗？删除后将从磁盘移除该文件。")) return;
      this.checkHealth().then((st) => {
        if (st === "offline") {
          this.bannerMsg = {
            kind: "warn",
            html: "删除磁盘文件需要连接本地服务（双击 <code>启动剧本工坊.bat</code>）。",
          };
          this.renderRight();
          return;
        }
        const targetYear = this.year;
        fetch(this.apiBase() + "/api/movie/delete", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            folder: this.data.folder,
            year: targetYear,
            script_id: scriptId,
          }),
        })
          .then((r) => r.json())
          .then((j) => {
            if (j && j.ok) {
              this.scriptsByYear[targetYear] = j.scripts || [];
              const arr = this.scriptsByYear[targetYear];
              this.activeScriptId = arr.length ? arr[arr.length - 1].id : null;
              this.bannerMsg = null;
            } else {
              this.bannerMsg = { kind: "err", html: esc((j && j.error) || "删除失败") };
            }
            this.renderRight();
          })
          .catch((err) => {
            this.bannerMsg = { kind: "err", html: esc(String(err)) };
            this.renderRight();
          });
      });
    },

    mount: function (container, yr) {
      this.mountEl = container;
      const changedYear = this.year !== yr;
      this.year = yr;
      if (changedYear || !this.recipe) {
        this.recipe = this.loadDraftOrDefault(yr);
        this.locked.clear();
        this.serverPreview = null;
        this.bannerMsg = null;
        const list = this.scriptsByYear[yr] || [];
        this.activeScriptId = list.length ? list[list.length - 1].id : null;
      }

      container.innerHTML =
        '<div class="ms-shell">' +
        '<aside class="ms-left" id="ms-left"></aside>' +
        '<section class="ms-right" id="ms-right"></section>' +
        "</div>";

      this.renderAll();
      if (this.isLocalServerPage()) {
        this.serverState = "checking";
        this.updateStatusBadge();
        this.checkHealth().then(() => this.syncScriptsFromServer(yr));
      }
    },

    renderAll: function () {
      this.renderLeft();
      this.renderRight();
    },

    updateStatusBadge: function () {
      const el = document.getElementById("ms-status-pill");
      if (!el) return;
      el.className = "ms-status " + this.serverState;
      const txt =
        this.serverState === "online"
          ? "工坊已就绪"
          : this.serverState === "nokey"
          ? "未填 API Key"
          : this.serverState === "checking"
          ? "连接检测中…"
          : "离线预览模式";
      el.innerHTML = "<i></i><span>" + esc(txt) + "</span>";
    },

    renderLeft: function () {
      const box = document.getElementById("ms-left");
      if (!box) return;
      const prevScrollEl = box.querySelector(".ms-scroll");
      const prevScrollTop = prevScrollEl ? prevScrollEl.scrollTop : 0;

      const yctx = this.yearCtx();
      const ev = this.evaluate(this.recipe, yctx);
      const cats = (this.data.catalog && this.data.catalog.categories) || [];

      const statusText =
        this.serverState === "online"
          ? "工坊已就绪"
          : this.serverState === "nokey"
          ? "未填 API Key"
          : this.serverState === "checking"
          ? "连接检测中…"
          : "离线预览模式";

      let presetsHtml = "";
      if (yctx && yctx.presets && yctx.presets.length) {
        presetsHtml =
          '<div class="ms-presets"><span class="ms-presets-lbl">本年灵感：</span>' +
          yctx.presets
            .map(
              (pr, idx) =>
                `<button type="button" class="ms-preset-btn" data-preset="${idx}" title="${esc(pr.badge || "")}">${esc(pr.name)}</button>`
            )
            .join("") +
          "</div>";
      }

      // 搜索匹配结果
      let searchResHtml = "";
      const q = (this.searchQuery || "").trim().toLowerCase();
      if (q) {
        const matches = (this.data.catalog.elements || [])
          .filter((e) => e.name.toLowerCase().includes(q) || (e.desc || "").toLowerCase().includes(q))
          .slice(0, 12);
        const catNameMap = {};
        cats.forEach((c) => { catNameMap[c.key] = c.short || c.name; });
        const selSet = new Set(this.collectIds(this.recipe));
        searchResHtml =
          '<div class="ms-search-res">' +
          (matches.length
            ? matches
                .map(
                  (m) =>
                    `<div class="ms-search-item" data-pick="${esc(m.id)}">` +
                    `<span>${selSet.has(m.id) ? "✓ " : "+ "}<b>${esc(m.name)}</b> <small style="color:#776644">${esc(m.desc)}</small></span>` +
                    `<span class="ms-search-cat">${esc(catNameMap[m.category] || m.category)}</span></div>`
                )
                .join("")
            : '<div style="font-size:12px;color:#8a7a55;padding:4px">未找到匹配元素</div>') +
          "</div>";
      }

      // 实时评估仪表盘
      const stars = "★".repeat(ev.eraStars) + "☆".repeat(5 - ev.eraStars);
      let metaPills = `<span class="ms-pill era" title="${esc(ev.eraNote)}">时局 ${stars}</span>`;
      if (ev.censorship.level === "high") {
        metaPills += `<span class="ms-pill censor-high" title="${esc(ev.censorship.message)}">⚠ 高审检预警</span>`;
      } else if (ev.censorship.level === "watch") {
        metaPills += `<span class="ms-pill censor-watch" title="${esc(ev.censorship.message)}">⚠ 审检关注</span>`;
      }
      ev.goldenHits.forEach((gc) => {
        metaPills += `<span class="ms-pill gold" title="${esc(gc.desc)}">✨ ${esc(gc.name)}</span>`;
      });
      ev.clashHits.forEach((cl) => {
        metaPills += `<span class="ms-pill clash" title="${esc(cl.desc)}">⚡ ${esc(cl.name)}</span>`;
      });
      if (ev.overload) {
        metaPills += '<span class="ms-pill clash">元素过载（建议精简至 16 项内）</span>';
      }
      if (ev.strongest && ev.totalCount >= 3) {
        metaPills += `<span class="ms-pill pair">最佳火花：${esc(ev.strongest.a)} × ${esc(ev.strongest.b)}</span>`;
      }

      // 零区：当年历史锚点
      let yearBoxHtml = "";
      if (yctx) {
        const curSt = (yctx.states || []).find((s) => s.name === this.recipe.anchor_state) || (yctx.states || [])[0];
        const stOpts = (yctx.states || [])
          .map(
            (s) =>
              `<option value="${esc(s.name)}"${curSt && s.name === curSt.name ? " selected" : ""}>${esc(s.name)}${s.hub && s.hub !== s.name ? " · " + esc(s.hub) : ""}</option>`
          )
          .join("");
        const medOpts = [
          ["auto", `随当年时代（推荐：${yctx.medium_label}）`],
          ["stage", "舞台新剧（话剧布景）"],
          ["silent", "默片影戏（字幕卡配乐）"],
          ["sound", "有声电影（现代银幕）"],
        ]
          .map(
            (pair) =>
              `<option value="${pair[0]}"${this.recipe.medium_override === pair[0] ? " selected" : ""}>${esc(pair[1])}</option>`
          )
          .join("");

        const evSet = new Set(this.recipe.year_events || []);
        const evChips = (yctx.events || [])
          .map(
            (e) =>
              `<button type="button" class="ms-ev-chip${evSet.has(e.id) ? " on" : ""}" data-yev="${esc(e.id)}" title="${esc(e.detail)}">` +
              `<span class="ms-ev-badge">${esc(e.badge)}</span>${esc(e.title)}</button>`
          )
          .join("");

        const fgSet = new Set(this.recipe.year_figures || []);
        const fgChips = (yctx.figures || [])
          .map(
            (f) =>
              `<button type="button" class="ms-ev-chip${fgSet.has(f.id) ? " on" : ""}" data-yfg="${esc(f.id)}" title="${esc(f.label)}">${esc(f.name)}<span class="ms-ev-badge">${esc(f.ig)}</span></button>`
          )
          .join("");

        const yCol = this.collapsed["_year"] ? " collapsed" : "";
        yearBoxHtml =
          `<div class="ms-acc year-box${yCol}">` +
          `<div class="ms-acc-head" data-acc="_year">` +
          `<span class="ms-acc-title">〇、${esc(yctx.year)}年 ${esc(yctx.country_name)} 历史锚点</span>` +
          `<span class="ms-acc-cnt">已勾 ${evSet.size} 事 / ${fgSet.size} 人</span></div>` +
          `<div class="ms-acc-body">` +
          `<div class="ms-yr-row">` +
          `<div class="ms-yr-field"><label>主舞台州邑</label><select id="ms-anchor-state">${stOpts}</select></div>` +
          `<div class="ms-yr-field"><label>演出媒介形态</label><select id="ms-medium-ov">${medOpts}</select></div></div>` +
          (curSt && curSt.flavor ? `<div class="ms-state-flavor">${esc(curSt.flavor)}</div>` : "") +
          (evChips ? `<div class="ms-yr-sub">本年真实时事（勾选 1–3 项揉入剧情）</div><div class="ms-ev-list">${evChips}</div>` : "") +
          (fgChips ? `<div class="ms-yr-sub">本年真实人物客串（可选 0–2 位）</div><div class="ms-ev-list">${fgChips}</div>` : "") +
          `</div></div>`;
      }

      // 12 大类手风琴
      const selSetAll = new Set(this.collectIds(this.recipe));
      const catBlocks = cats
        .map((c, idx) => {
          const items = this.byCat[c.key] || [];
          const picked =
            c.key === "genre"
              ? this.recipe.genres.map((g) => g.id)
              : c.max === 1
              ? this.recipe[c.key]
                ? [this.recipe[c.key]]
                : []
              : this.recipe[c.key] || [];
          const previewNames = picked
            .map((id) => (this.byId[id] ? this.byId[id].name : ""))
            .filter(Boolean)
            .join(" / ");
          const colCls = this.collapsed[c.key] ? " collapsed" : "";

          let slidersHtml = "";
          if (c.key === "genre" && this.recipe.genres.length > 1) {
            slidersHtml =
              '<div class="ms-genre-sliders">' +
              this.recipe.genres
                .map((g) => {
                  const el = this.byId[g.id];
                  return (
                    `<div class="ms-g-row">` +
                    `<span><b>${esc(el ? el.name : g.id)}</b></span>` +
                    `<input type="range" min="10" max="90" step="5" value="${g.pct}" data-gpct="${esc(g.id)}">` +
                    `<span class="ms-g-pct">${g.pct}%</span>` +
                    `<button type="button" class="ms-lock-btn" data-lock="${esc(g.id)}" title="锁定此项（智能凑局时不替换）">${this.locked.has(g.id) ? "📌" : "📍"}</button>` +
                    `</div>`
                  );
                })
                .join("") +
              "</div>";
          }

          const chipsHtml = items
            .map((e) => {
              const on = selSetAll.has(e.id);
              const lkd = on && this.locked.has(e.id);
              const riskDot = e.censor_risk >= 2 ? '<span class="ms-risk-dot" title="较高审检敏感度">●</span>' : "";
              const lockBtn = on
                ? `<span class="ms-lock-btn" data-lock="${esc(e.id)}" title="${lkd ? "已锁定" : "点击锁定"}">${lkd ? "📌" : "○"}</span>`
                : "";
              return (
                `<button type="button" class="ms-chip${on ? " on" : ""}${lkd ? " locked" : ""}" data-el="${esc(e.id)}" title="${esc(e.desc)}（艺术${e.art}/商业${e.commercial}）">` +
                `${esc(e.name)}${riskDot}${lockBtn}</button>`
              );
            })
            .join("");

          const hoverDesc =
            this.hoverEl && this.hoverEl.category === c.key
              ? `<b>${esc(this.hoverEl.name)}</b>：${esc(this.hoverEl.desc)}（艺术 ${this.hoverEl.art}/5 · 商业 ${this.hoverEl.commercial}/5）`
              : esc(c.hint);

          return (
            `<div class="ms-acc${colCls}">` +
            `<div class="ms-acc-head" data-acc="${esc(c.key)}">` +
            `<span class="ms-acc-title">${CN_NUM[idx] || idx + 1}、${esc(c.name)}` +
            (c.required ? '<span class="ms-acc-req">必填</span>' : "") +
            `</span>` +
            `<span class="ms-acc-preview">${esc(previewNames)}</span>` +
            `<span class="ms-acc-cnt">${picked.length}/${c.max}</span></div>` +
            `<div class="ms-acc-body">` +
            slidersHtml +
            `<div class="ms-chips">${chipsHtml}</div>` +
            `<div class="ms-desc-bar">${hoverDesc}</div>` +
            `</div></div>`
          );
        })
        .join("");

      const noteHtml =
        `<div class="ms-note-box">` +
        `<label for="ms-director-note">导演一句话补充构想（可选）</label>` +
        `<input id="ms-director-note" type="text" maxlength="120" placeholder="例如：把关键对峙放在暴雨中的塞纳河渡口…" value="${esc(this.recipe.director_note || "")}">` +
        `</div>`;

      box.innerHTML =
        `<div class="ms-left-head">` +
        `<div class="ms-head-top"><span class="ms-title">🎬 电影梗概工坊</span>` +
        `<span id="ms-status-pill" class="ms-status ${this.serverState}" title="${this.isLocalServerPage() ? "点击重新检测本地工坊服务" : "离线预览模式：点击尝试连接本地工坊服务，或通过 启动剧本工坊.bat 打开"}" style="cursor:pointer"><i></i><span>${esc(statusText)}</span></span></div>` +
        `<div class="ms-tools">` +
        `<input id="ms-search" class="ms-search" type="search" placeholder="快搜 188 个元素（如 侦探/列车/反转）…" value="${esc(this.searchQuery)}">` +
        `<button type="button" class="ms-tbtn" id="ms-btn-rnd" title="随机抽取一套元素灵感">🎲 随机</button>` +
        `<button type="button" class="ms-tbtn" id="ms-btn-opt" title="固定已锁定(📌)元素，自动爬山优化高协同配方">⚖ 优化</button>` +
        `<button type="button" class="ms-tbtn" id="ms-btn-clr" title="清空当前组合">清空</button>` +
        `</div>` +
        presetsHtml +
        `</div>` +
        searchResHtml +
        `<div class="ms-dash">` +
        `<div class="ms-dash-row">` +
        `<div class="ms-score-box"><div class="ms-score-num">${ev.score.toFixed(1)}</div><div class="ms-score-cap">封顶 ${ev.cap.toFixed(1)}</div></div>` +
        `<div class="ms-bars">` +
        `<div class="ms-grade-line"><span class="ms-grade">${esc(ev.grade)}</span><span class="ms-pos">${esc(ev.positioning)}</span></div>` +
        `<div class="ms-meter"><span>艺术</span><div class="ms-meter-track"><div class="ms-meter-fill art" style="width:${ev.art}%"></div></div><span>${ev.art}</span></div>` +
        `<div class="ms-meter"><span>商业</span><div class="ms-meter-track"><div class="ms-meter-fill com" style="width:${ev.commercial}%"></div></div><span>${ev.commercial}</span></div>` +
        `</div></div>` +
        `<div class="ms-dash-meta">${metaPills}</div>` +
        `</div>` +
        `<div class="ms-scroll">${yearBoxHtml}${catBlocks}${noteHtml}</div>` +
        `<div class="ms-footer">` +
        `<button type="button" class="ms-btn-sec" id="ms-btn-preview" ${this.generating ? "disabled" : ""}>👁 预演蓝图</button>` +
        `<button type="button" class="ms-btn-gen" id="ms-btn-gen" ${this.generating ? "disabled" : ""}>` +
        (this.generating ? "⏳ 正在撰写电影梗概…" : `🎬 开始生成 ${esc(this.year)} 年梗概`) +
        `</button></div>`;

      const newScrollEl = box.querySelector(".ms-scroll");
      if (newScrollEl) newScrollEl.scrollTop = prevScrollTop;

      this.bindLeftEvents(box);
    },

    bindLeftEvents: function (box) {
      const sInput = box.querySelector("#ms-search");
      if (sInput) {
        sInput.addEventListener("input", (e) => {
          this.searchQuery = e.target.value;
          const pos = sInput.selectionStart;
          this.renderLeft();
          const s2 = document.getElementById("ms-search");
          if (s2) {
            s2.focus();
            try { s2.setSelectionRange(pos, pos); } catch (err) {}
          }
        });
      }

      box.querySelectorAll("[data-pick]").forEach((el) => {
        el.addEventListener("click", () => {
          const id = el.dataset.pick;
          const obj = this.byId[id];
          if (obj) this.collapsed[obj.category] = false;
          this.searchQuery = "";
          this.toggleElement(id);
        });
      });

      const pill = box.querySelector("#ms-status-pill");
      if (pill) {
        pill.addEventListener("click", () => {
          this.serverState = "checking";
          this.updateStatusBadge();
          this.checkHealth().then(() => this.syncScriptsFromServer(this.year));
        });
      }

      const btnRnd = box.querySelector("#ms-btn-rnd");
      if (btnRnd) btnRnd.addEventListener("click", () => this.randomize());
      const btnOpt = box.querySelector("#ms-btn-opt");
      if (btnOpt) btnOpt.addEventListener("click", () => this.optimizeLocal());
      const btnClr = box.querySelector("#ms-btn-clr");
      if (btnClr) btnClr.addEventListener("click", () => this.clearRecipe());

      box.querySelectorAll("[data-preset]").forEach((b) => {
        b.addEventListener("click", () => {
          const yctx = this.yearCtx();
          const pr = yctx && yctx.presets && yctx.presets[Number(b.dataset.preset)];
          if (!pr) return;
          this.recipe = this.normalizeRecipe(JSON.parse(JSON.stringify(pr.recipe)), yctx);
          this.locked.clear();
          this.serverPreview = null;
          this.activeScriptId = null;
          this.saveDraft();
          this.renderAll();
        });
      });

      box.querySelectorAll("[data-acc]").forEach((h) => {
        h.addEventListener("click", () => {
          const k = h.dataset.acc;
          this.collapsed[k] = !this.collapsed[k];
          this.renderLeft();
        });
      });

      const stSel = box.querySelector("#ms-anchor-state");
      if (stSel) {
        stSel.addEventListener("change", () => {
          this.recipe.anchor_state = stSel.value;
          this.serverPreview = null;
          this.saveDraft();
          this.renderAll();
        });
      }
      const medSel = box.querySelector("#ms-medium-ov");
      if (medSel) {
        medSel.addEventListener("change", () => {
          this.recipe.medium_override = medSel.value;
          this.serverPreview = null;
          this.saveDraft();
          this.renderAll();
        });
      }

      box.querySelectorAll("[data-yev]").forEach((b) => {
        b.addEventListener("click", () => {
          const id = b.dataset.yev;
          const arr = this.recipe.year_events || [];
          const i = arr.indexOf(id);
          if (i >= 0) arr.splice(i, 1);
          else if (arr.length < 5) arr.push(id);
          this.recipe.year_events = arr;
          this.serverPreview = null;
          this.saveDraft();
          this.renderAll();
        });
      });

      box.querySelectorAll("[data-yfg]").forEach((b) => {
        b.addEventListener("click", () => {
          const id = b.dataset.yfg;
          const arr = this.recipe.year_figures || [];
          const i = arr.indexOf(id);
          if (i >= 0) arr.splice(i, 1);
          else {
            if (arr.length >= 2) arr.shift();
            arr.push(id);
          }
          this.recipe.year_figures = arr;
          this.serverPreview = null;
          this.saveDraft();
          this.renderAll();
        });
      });

      box.querySelectorAll("[data-el]").forEach((b) => {
        b.addEventListener("click", (e) => {
          const lockTarget = e.target.closest("[data-lock]");
          if (lockTarget) {
            e.stopPropagation();
            const lid = lockTarget.dataset.lock;
            if (this.locked.has(lid)) this.locked.delete(lid);
            else this.locked.add(lid);
            this.renderLeft();
            return;
          }
          this.toggleElement(b.dataset.el);
        });
        b.addEventListener("mouseenter", () => {
          const el = this.byId[b.dataset.el];
          if (el) {
            this.hoverEl = el;
            const bar = b.closest(".ms-acc-body") && b.closest(".ms-acc-body").querySelector(".ms-desc-bar");
            if (bar) {
              bar.innerHTML = `<b>${esc(el.name)}</b>：${esc(el.desc)}（艺术 ${el.art}/5 · 商业 ${el.commercial}/5）`;
            }
          }
        });
      });

      box.querySelectorAll(".ms-g-row [data-lock]").forEach((b) => {
        b.addEventListener("click", () => {
          const lid = b.dataset.lock;
          if (this.locked.has(lid)) this.locked.delete(lid);
          else this.locked.add(lid);
          this.renderLeft();
        });
      });

      box.querySelectorAll("[data-gpct]").forEach((inp) => {
        inp.addEventListener("change", () => {
          this.setGenrePct(inp.dataset.gpct, inp.value);
        });
      });

      const noteInp = box.querySelector("#ms-director-note");
      if (noteInp) {
        noteInp.addEventListener("input", () => {
          this.recipe.director_note = noteInp.value.slice(0, 120);
          this.saveDraft();
        });
      }

      const btnPrev = box.querySelector("#ms-btn-preview");
      if (btnPrev) btnPrev.addEventListener("click", () => this.requestPreview());
      const btnGen = box.querySelector("#ms-btn-gen");
      if (btnGen) btnGen.addEventListener("click", () => this.startGenerate());
    },

    renderRight: function () {
      const box = document.getElementById("ms-right");
      if (!box) return;

      const list = this.scriptsByYear[this.year] || [];
      const activeScript = this.activeScriptId ? list.find((s) => s.id === this.activeScriptId) : null;

      // 顶部本年多版本作品架
      const tabsHtml =
        list
          .map(
            (sc) =>
              `<button type="button" class="ms-sc-tab${activeScript && activeScript.id === sc.id ? " active" : ""}" data-scid="${esc(sc.id)}">《${esc(sc.title)}》</button>`
          )
          .join("") +
        `<button type="button" class="ms-sc-tab${!activeScript ? " active" : ""}" data-scid="">＋ 新构思蓝图</button>`;

      let actionsHtml = "";
      if (activeScript) {
        if (activeScript.recipe) {
          actionsHtml += `<button type="button" class="ms-mini-btn" id="ms-load-rec" title="把这部剧本的配方载入左侧继续微调">♻ 载入配方</button>`;
        }
        actionsHtml += `<button type="button" class="ms-mini-btn danger" id="ms-del-sc">🗑 删除</button>`;
      }

      const shelfHtml =
        `<div class="ms-shelf">` +
        `<span class="ms-shelf-lbl">${esc(this.year)} 年剧目（${list.length}）</span>` +
        tabsHtml +
        `<div class="ms-sc-actions">${actionsHtml}</div></div>`;

      const bannerHtml = this.bannerMsg
        ? `<div class="ms-banner ${this.bannerMsg.kind}">${this.bannerMsg.html}</div>`
        : "";

      let bodyHtml = "";
      if (this.generating) {
        const gLabel = (this.recipe.genres || [])
          .map((g) => (this.byId[g.id] ? this.byId[g.id].name + " " + g.pct + "%" : ""))
          .filter(Boolean)
          .join(" / ");
        bodyHtml =
          `<article class="paper view-movie"><div class="ms-loading">` +
          `<div class="ms-clapper">🎬</div>` +
          `<h2>片场立项 · 正在撰写 ${esc(this.year)} 年电影梗概</h2>` +
          `<p>类型配比：<b>${esc(gLabel || "筹备中")}</b> ｜ 主舞台：<b>${esc(this.recipe.anchor_state || "")}</b></p>` +
          `<p>正在融合当年史料、构建人物关系网并一次性撰写完整三幕剧情梗概（通常需 20–45 秒）…</p>` +
          `<p>已耗时：<b id="ms-gen-elapsed">0 秒</b></p>` +
          `</div></article>`;
      } else if (activeScript) {
        let recipeBar = "";
        if (activeScript.recipe) {
          const names = this.collectIds(activeScript.recipe)
            .map((id) => (this.byId[id] ? this.byId[id].name : ""))
            .filter(Boolean);
          const scScore = activeScript.scores && activeScript.scores.score != null
            ? ` ｜ 配方潜力 <b>${activeScript.scores.score.toFixed(1)}</b>/9.9`
            : "";
          recipeBar =
            `<div class="ms-recipe-bar"><b>所用元素配方：</b>${esc(names.join(" · "))}` +
            `${scScore}${activeScript.created_at ? " ｜ 生成于 " + esc(activeScript.created_at) : ""}</div>`;
        }
        bodyHtml =
          `<article class="paper view-movie">${recipeBar}${activeScript.html || '<p class="empty">剧本内容为空</p>'}</article>`;
      } else {
        bodyHtml = this.renderBlueprintHtml();
      }

      box.innerHTML = shelfHtml + bannerHtml + bodyHtml;

      box.querySelectorAll("[data-scid]").forEach((b) => {
        b.addEventListener("click", () => {
          this.activeScriptId = b.dataset.scid || null;
          this.renderRight();
        });
      });

      const btnLoad = box.querySelector("#ms-load-rec");
      if (btnLoad && activeScript && activeScript.recipe) {
        btnLoad.addEventListener("click", () => {
          this.recipe = this.normalizeRecipe(JSON.parse(JSON.stringify(activeScript.recipe)), this.yearCtx());
          this.locked.clear();
          this.serverPreview = null;
          this.saveDraft();
          this.renderAll();
        });
      }

      const btnDel = box.querySelector("#ms-del-sc");
      if (btnDel && activeScript) {
        btnDel.addEventListener("click", () => this.deleteScript(activeScript.id));
      }
    },

    renderBlueprintHtml: function () {
      const yctx = this.yearCtx();
      const ev = this.evaluate(this.recipe, yctx);
      const pv = this.serverPreview;

      const nameOf = (id) => (id && this.byId[id] ? this.byId[id].name : "（未选）");
      const listNames = (arr) =>
        (arr && arr.length ? arr.map((id) => nameOf(id)).join("、") : "（未选）");

      const medLabel =
        this.recipe.medium_override === "stage"
          ? "舞台新剧"
          : this.recipe.medium_override === "silent"
          ? "默片影戏"
          : this.recipe.medium_override === "sound"
          ? "有声电影"
          : (yctx && yctx.medium_label) || "舞台新剧";

      const mixBar = this.recipe.genres.length
        ? '<div class="ms-gmix-bar">' +
          this.recipe.genres
            .map(
              (g, i) =>
                `<div class="ms-gmix-seg" style="width:${g.pct}%;background:${MIX_COLORS[i % MIX_COLORS.length]}">${esc(nameOf(g.id))} ${g.pct}%</div>`
            )
            .join("") +
          "</div>"
        : "";

      const chosenEvs = ((yctx && yctx.events) || []).filter((e) => (this.recipe.year_events || []).includes(e.id));
      const chosenFgs = ((yctx && yctx.figures) || []).filter((f) => (this.recipe.year_figures || []).includes(f.id));

      let histHtml = "";
      if (chosenEvs.length || chosenFgs.length) {
        histHtml =
          '<div class="ms-bp-sec"><h3>将揉合的 ' +
          esc(this.year) +
          " 年真实时局</h3><ul>" +
          chosenEvs.map((e) => `<li><b>[${esc(e.badge)}] ${esc(e.title)}</b>：${esc(e.detail)}</li>`).join("") +
          chosenFgs.map((f) => `<li><b>[客串人物]</b> ${esc(f.label)}</li>`).join("") +
          "</ul></div>";
      }

      let serverCastHtml = "";
      if (pv && pv.cast && pv.cast.length) {
        serverCastHtml =
          '<div class="ms-bp-sec"><h3>预演登场人物网（地道本国命名）</h3><ul>' +
          pv.cast
            .map(
              (c) =>
                `<li><b>${esc(c.name)}</b>（${esc(c.role_label)} · ${esc(c.age_band)}，${esc(c.identity)}｜${esc(c.life_texture)}）：${esc(c.want)}</li>`
            )
            .join("") +
          "</ul></div>" +
          '<div class="ms-bp-sec"><h3>预演三幕七节拍骨架</h3><ol>' +
          (pv.beats || []).map((b) => `<li>${esc(b)}</li>`).join("") +
          "</ol></div>";
      }

      return (
        `<article class="paper view-movie ms-blueprint">` +
        `<div class="bp-head">` +
        `<div class="bp-kicker">片场立项蓝图 · 尚未开拍</div>` +
        `<h1 class="bp-title">${esc(this.year)} 年 · ${esc((yctx && yctx.country_name) || "")}新剧构思</h1>` +
        `<div class="bp-sub">媒介：<b>${esc(medLabel)}</b>（${esc(ev.censorship.tag)}）　|　主舞台：<b>${esc(this.recipe.anchor_state || "都城")}</b>　|　潜力：<b>${ev.score.toFixed(1)}</b> / ${ev.cap.toFixed(1)}（${esc(ev.grade)}）</div>` +
        `</div>` +
        mixBar +
        `<div class="ms-bp-grid">` +
        `<div class="ms-bp-card"><h4>舞台场景与结构</h4>场景：<b>${esc(listNames(this.recipe.setting))}</b><br>结构：<b>${esc(nameOf(this.recipe.structure))}</b><br>基调：<b>${esc(listNames(this.recipe.tone))}</b></div>` +
        `<div class="ms-bp-card"><h4>核心卡司原型</h4>主角：<b>${esc(nameOf(this.recipe.protagonist))}</b><br>对手：<b>${esc(nameOf(this.recipe.antagonist))}</b><br>配角：<b>${esc(listNames(this.recipe.supporting))}</b></div>` +
        `<div class="ms-bp-card"><h4>戏肉事件与母题</h4>事件：<b>${esc(listNames(this.recipe.event))}</b><br>母题：<b>${esc(listNames(this.recipe.theme))}</b><br>道具：<b>${esc(nameOf(this.recipe.macguffin))}</b></div>` +
        `<div class="ms-bp-card"><h4>反转与终局落点</h4>反转：<b>${esc(listNames(this.recipe.twist))}</b><br>结局：<b>${esc(nameOf(this.recipe.finale))}</b>` +
        (this.recipe.director_note ? `<br>手记：${esc(this.recipe.director_note)}` : "") +
        `</div></div>` +
        histHtml +
        serverCastHtml +
        `<div class="ms-bp-cta">👈 在左侧自由增删元素、拖动类型配比、勾选本年真事；点「<b>预演蓝图</b>」可免费查看人物命名与节拍，满意后点「<b>开始生成 ${esc(this.year)} 年梗概</b>」正式成稿！</div>` +
        `</article>`
      );
    },
  };

  window.MovieStudio = MovieStudio;
})();
