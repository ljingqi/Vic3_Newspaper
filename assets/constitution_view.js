/* V3 Journal 宪法与法典演进专页交互引擎 (assets/constitution_view.js)
   Légifrance 风格：Sommaire 目录 / Version en vigueur / 单条 Versions 沿革 /
   ChronoLégi 全史时间轴 / Comparer 双年对比 / 单条与全文一键复制。
   完全离线 file:// 可用，数据直接取自页面内嵌的 CONSTITUTIONS 字典。 */
(function () {
  "use strict";

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  function copyText(text, btn) {
    function markOk() {
      if (!btn) return;
      var orig = btn.dataset.origText || btn.textContent;
      btn.dataset.origText = orig;
      btn.textContent = "已复制";
      btn.classList.add("copied");
      setTimeout(function () {
        btn.textContent = orig;
        btn.classList.remove("copied");
      }, 1500);
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(markOk, function () {
        fallbackCopy(text, markOk);
      });
    } else {
      fallbackCopy(text, markOk);
    }
  }

  function fallbackCopy(text, onDone) {
    var ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.left = "-9999px";
    document.body.appendChild(ta);
    ta.select();
    try {
      document.execCommand("copy");
      if (onDone) onDone();
    } catch (e) {}
    document.body.removeChild(ta);
  }

  function flattenBasicMap(payload) {
    var map = {};
    if (!payload || !Array.isArray(payload.groups)) return map;
    payload.groups.forEach(function (g) {
      var laws = g.laws || [];
      var lawSig = laws.map(function (l) {
        var amSig = (l.amendments || []).map(function (a) {
          return (a.type || a.name || "") + ":" + (a.desc || "");
        }).join("|");
        return (l.key || "") + "::" + (l.clause || "") + "::" + amSig;
      }).join(";;");
      var keys = laws.map(function (l) { return l.key || ""; }).join(",");
      var names = laws.map(function (l) { return l.zh || l.key || ""; }).join("、");
      map[g.key] = {
        key: g.key,
        title: g.title || g.key,
        chapter: g.chapter || null,
        no: g.no || null,
        laws: laws,
        keys: keys,
        names: names,
        sig: lawSig,
      };
    });
    return map;
  }

  function flattenMinorMap(payload) {
    var map = {};
    if (!payload || !Array.isArray(payload.minor_law_groups)) return map;
    payload.minor_law_groups.forEach(function (cg) {
      (cg.laws || []).forEach(function (ml) {
        map[ml.id] = {
          id: ml.id,
          category: cg.key,
          category_title: cg.title,
          chain_name: ml.chain_name || ml.title,
          stage: ml.stage || 1,
          title: ml.title || "",
          clause: ml.clause || "",
          trigger_zh: ml.trigger_zh || "",
          sig: (ml.stage || 1) + "::" + (ml.title || "") + "::" + (ml.clause || ""),
        };
      });
    });
    return map;
  }

  function buildEvolutionIndex(constitutions) {
    var years = Object.keys(constitutions || {})
      .map(function (k) { return Number(k); })
      .filter(function (y) { return !isNaN(y); })
      .sort(function (a, b) { return a - b; });

    var basicByYear = {};
    var minorByYear = {};
    var basicHistory = {};   // groupKey -> [{startYear, endYear, names, keys, laws, sig, prevNames}]
    var minorHistory = {};   // minorId  -> [{startYear, endYear, stage, title, clause, trigger_zh, sig}]
    var yearDelta = {};      // year -> {basicStatus:{gk:status}, minorStatus:{id:status}, events:[...], repealedBasic:[], repealedMinor:[]}

    years.forEach(function (y) {
      basicByYear[y] = flattenBasicMap(constitutions[String(y)]);
      minorByYear[y] = flattenMinorMap(constitutions[String(y)]);
    });

    // 构建每条基本法组与每条单行法的连续版本段
    var allGroupKeys = [];
    var allGroupSet = {};
    var allMinorIds = [];
    var allMinorSet = {};
    years.forEach(function (y) {
      Object.keys(basicByYear[y]).forEach(function (gk) {
        if (!allGroupSet[gk]) { allGroupSet[gk] = true; allGroupKeys.push(gk); }
      });
      Object.keys(minorByYear[y]).forEach(function (mid) {
        if (!allMinorSet[mid]) { allMinorSet[mid] = true; allMinorIds.push(mid); }
      });
    });

    allGroupKeys.forEach(function (gk) {
      var segs = [];
      years.forEach(function (y) {
        var cur = basicByYear[y][gk];
        if (!cur) return;
        var last = segs.length ? segs[segs.length - 1] : null;
        if (last && last.sig === cur.sig) {
          last.endYear = y;
        } else {
          segs.push({
            startYear: y,
            endYear: y,
            title: cur.title,
            chapter: cur.chapter,
            keys: cur.keys,
            names: cur.names,
            laws: cur.laws,
            sig: cur.sig,
            prevNames: last ? last.names : null,
            prevKeys: last ? last.keys : null,
          });
        }
      });
      basicHistory[gk] = segs;
    });

    allMinorIds.forEach(function (mid) {
      var segs = [];
      years.forEach(function (y) {
        var cur = minorByYear[y][mid];
        if (!cur) return;
        var last = segs.length ? segs[segs.length - 1] : null;
        if (last && last.sig === cur.sig) {
          last.endYear = y;
        } else {
          segs.push({
            startYear: y,
            endYear: y,
            category: cur.category,
            category_title: cur.category_title,
            chain_name: cur.chain_name,
            stage: cur.stage,
            title: cur.title,
            clause: cur.clause,
            trigger_zh: cur.trigger_zh,
            sig: cur.sig,
            prevTitle: last ? last.title : null,
            prevStage: last ? last.stage : null,
          });
        }
      });
      minorHistory[mid] = segs;
    });

    // 逐年对比计算当年变动与 ChronoLégi 事件
    years.forEach(function (y, idx) {
      var curP = constitutions[String(y)] || {};
      var prevY = idx > 0 ? years[idx - 1] : null;
      var prevP = prevY != null ? (constitutions[String(prevY)] || {}) : null;
      var curB = basicByYear[y];
      var prevB = prevY != null ? basicByYear[prevY] : null;
      var curM = minorByYear[y];
      var prevM = prevY != null ? minorByYear[prevY] : null;

      var delta = {
        prevYear: prevY,
        basicStatus: {},
        minorStatus: {},
        events: [],
        repealedBasic: [],
        repealedMinor: [],
        addedCount: 0,
        modifiedCount: 0,
        repealedCount: 0,
      };

      if (prevP == null) {
        // 首年建制基准
        delta.events.push({
          kind: "regime",
          badge: "建制基准",
          cls: "steady",
          title: "确立《" + (curP.doc_title || "现行宪法") + "》",
          desc: "收录基本法 " + (curP.law_count || 0) + " 条"
            + (curP.minor_law_count ? "、单行法规 " + curP.minor_law_count + " 部" : ""),
          anchor: null,
        });
      } else {
        if ((curP.doc_title || "") !== (prevP.doc_title || "") || (curP.govt || "") !== (prevP.govt || "")) {
          delta.events.push({
            kind: "regime",
            badge: "国体/法典更迭",
            cls: "modified",
            title: "法典总题或政体变更为《" + (curP.doc_title || "现行宪法") + "》",
            desc: (prevP.govt || "") + " → " + (curP.govt || ""),
            anchor: null,
          });
        }

        // 基本法组对比
        Object.keys(curB).forEach(function (gk) {
          var c = curB[gk];
          var p = prevB[gk];
          if (!p) {
            delta.basicStatus[gk] = "added";
            delta.addedCount++;
            delta.events.push({
              kind: "basic",
              badge: "基本法新颁",
              cls: "added",
              title: c.title + "：颁行《" + c.names + "》",
              desc: "",
              anchor: "art-basic-" + gk,
            });
          } else if (c.keys !== p.keys) {
            delta.basicStatus[gk] = "modified";
            delta.modifiedCount++;
            delta.events.push({
              kind: "basic",
              badge: "基本法修订",
              cls: "modified",
              title: c.title + "：废止《" + p.names + "》，改行《" + c.names + "》",
              desc: "",
              anchor: "art-basic-" + gk,
            });
          } else if (c.sig !== p.sig) {
            delta.basicStatus[gk] = "modified";
            delta.modifiedCount++;
            // 检查是否因修正案增删引起
            var prevAms = [];
            (p.laws || []).forEach(function (l) {
              (l.amendments || []).forEach(function (a) { prevAms.push(a.name || a.type || ""); });
            });
            var curAms = [];
            (c.laws || []).forEach(function (l) {
              (l.amendments || []).forEach(function (a) { curAms.push(a.name || a.type || ""); });
            });
            var addedAms = curAms.filter(function (x) { return prevAms.indexOf(x) < 0; });
            var remAms = prevAms.filter(function (x) { return curAms.indexOf(x) < 0; });
            var amNote = [];
            if (addedAms.length) amNote.push("增修《" + addedAms.join("》《") + "》");
            if (remAms.length) amNote.push("废除《" + remAms.join("》《") + "》");
            delta.events.push({
              kind: amNote.length ? "amendment" : "basic",
              badge: amNote.length ? "附则修订" : "条文修订",
              cls: "modified",
              title: c.title + "《" + c.names + "》条文更新",
              desc: amNote.join("；") || "随国体词槽或关联法条联动更新",
              anchor: "art-basic-" + gk,
            });
          }
        });

        Object.keys(prevB).forEach(function (gk) {
          if (!curB[gk]) {
            delta.repealedBasic.push(prevB[gk]);
            delta.repealedCount++;
            delta.events.push({
              kind: "basic",
              badge: "基本法废止",
              cls: "repealed",
              title: prevB[gk].title + "《" + prevB[gk].names + "》废止",
              desc: "",
              anchor: null,
            });
          }
        });

        // 单行小法律对比
        Object.keys(curM).forEach(function (mid) {
          var c = curM[mid];
          var p = prevM[mid];
          if (!p) {
            delta.minorStatus[mid] = "added";
            delta.addedCount++;
            delta.events.push({
              kind: "minor",
              badge: "单行法新颁",
              cls: "added",
              title: "《" + c.title + "》（" + c.category_title + "）",
              desc: c.trigger_zh || "",
              anchor: "art-minor-" + mid,
            });
          } else if (c.stage !== p.stage || c.title !== p.title) {
            delta.minorStatus[mid] = "modified";
            delta.modifiedCount++;
            var mlUp = c.stage > p.stage;
            delta.events.push({
              kind: "minor",
              badge: mlUp ? "单行法升级" : "单行法改制",
              cls: "modified",
              title: "《" + p.title + "》" + (mlUp ? "修订升级为" : "修订改制为") + "《" + c.title + "》（第" + c.stage + "版）",
              desc: c.trigger_zh || "",
              anchor: "art-minor-" + mid,
            });
          } else if (c.sig !== p.sig) {
            delta.minorStatus[mid] = "modified";
            delta.modifiedCount++;
            delta.events.push({
              kind: "minor",
              badge: "单行法修订",
              cls: "modified",
              title: "《" + c.title + "》条文因国体文体变迁更新",
              desc: "",
              anchor: "art-minor-" + mid,
            });
          }
        });

        Object.keys(prevM).forEach(function (mid) {
          if (!curM[mid]) {
            delta.repealedMinor.push(prevM[mid]);
            delta.repealedCount++;
            delta.events.push({
              kind: "minor",
              badge: "单行法废止",
              cls: "repealed",
              title: "《" + prevM[mid].title + "》废止",
              desc: "原适用条件已随制度变更终止",
              anchor: null,
            });
          }
        });
      }

      yearDelta[y] = delta;
    });

    return {
      years: years,
      latestYear: years.length ? years[years.length - 1] : null,
      basicByYear: basicByYear,
      minorByYear: minorByYear,
      basicHistory: basicHistory,
      minorHistory: minorHistory,
      yearDelta: yearDelta,
    };
  }

  function formatFullPlainText(p) {
    if (!p) return "";
    var out = [];
    out.push("《" + (p.doc_title || "现行宪法") + "》");
    var sub = [p.country || "", p.govt || "", (p.year || "") + "年"].filter(Boolean).join("｜");
    if (sub) out.push(sub);
    var meta = [];
    if (p.official_languages && p.official_languages.length) {
      meta.push("官方语言：" + p.official_languages.join("、"));
    }
    if (p.law_count) meta.push("基本法 " + p.law_count + " 条");
    if (p.minor_law_count) meta.push("社会与经济单行法规 " + p.minor_law_count + " 部");
    if (meta.length) out.push(meta.join("｜"));
    out.push("");
    out.push("【第一编 国家根本法与基本法典】");
    (p.groups || []).forEach(function (g) {
      var h = (g.chapter ? "第" + g.chapter + "章 " : "") + (g.title || "");
      out.push("\n" + h);
      (g.laws || []).forEach(function (l) {
        out.push("《" + (l.zh || l.key) + "》");
        if (l.clause) out.push(l.clause);
        var merged = (l.amendments || []).filter(function (a) { return a && a.merged; });
        var stand = (l.amendments || []).filter(function (a) { return a && !a.merged; });
        if (merged.length) {
          out.push("（已并入附则：" + merged.map(function (a) {
            return (a.name || "附则") + (a.added_date_zh ? "·" + a.added_date_zh : "");
          }).join("；") + "）");
        }
        stand.forEach(function (a) {
          var dt = a.added_date_zh ? "（自" + a.added_date_zh + "起施行）" : "";
          out.push("  - " + (a.name || "附则") + "：" + (a.desc || "") + dt);
        });
      });
    });
    if (p.other_amendments && p.other_amendments.length) {
      out.push("\n其他现行附则");
      p.other_amendments.forEach(function (a) {
        var dt = a.added_date_zh ? "（自" + a.added_date_zh + "起施行）" : "";
        out.push("  - " + (a.name || "附则") + "：" + (a.desc || "") + dt);
      });
    }
    if (p.minor_law_groups && p.minor_law_groups.length) {
      out.push("\n【第二编 社会与经济单行法规】");
      p.minor_law_groups.forEach(function (cg) {
        out.push("\n" + (cg.title || ""));
        (cg.laws || []).forEach(function (ml) {
          out.push("《" + ml.title + "》（第" + (ml.stage || 1) + "版）");
          if (ml.clause) out.push(ml.clause);
          if (ml.trigger_zh) out.push("  [立法动因] " + ml.trigger_zh);
        });
      });
    }
    return out.join("\n");
  }

  function formatBasicArticleText(g) {
    var out = [(g.chapter ? "第" + g.chapter + "章 " : "") + (g.title || "")];
    (g.laws || []).forEach(function (l) {
      out.push("《" + (l.zh || l.key) + "》");
      if (l.clause) out.push(l.clause);
      (l.amendments || []).filter(function (a) { return a && !a.merged; }).forEach(function (a) {
        var dt = a.added_date_zh ? "（自" + a.added_date_zh + "起施行）" : "";
        out.push("附则·" + (a.name || "附则") + "：" + (a.desc || "") + dt);
      });
    });
    return out.join("\n");
  }

  function formatMinorArticleText(ml, catTitle) {
    var out = [(catTitle ? catTitle + "｜" : "") + "《" + ml.title + "》（第" + (ml.stage || 1) + "版）"];
    if (ml.clause) out.push(ml.clause);
    if (ml.trigger_zh) out.push("立法动因：" + ml.trigger_zh);
    return out.join("\n");
  }

  var state = {
    constitutions: {},
    index: null,
    viewMode: "code",      // "code" | "chrono" | "compare"
    onlyChanged: false,
    showRepealed: false,
    searchQuery: "",
    chronoFilter: "all",   // "all" | "basic" | "amendment" | "minor" | "regime"
    chronoDesc: true,
    compareA: null,
    compareB: null,
    compareOnlyDiff: true,
    onSelectYear: null,
    stageEl: null,
    curYear: null,
  };

  function statusBadgeHtml(st) {
    if (st === "added") return '<span class="lf-badge added">本年新颁</span>';
    if (st === "modified") return '<span class="lf-badge modified">本年修订</span>';
    if (st === "repealed") return '<span class="lf-badge repealed">本年废止</span>';
    return '<span class="lf-badge en-vigueur">现行有效</span>';
  }

  function amendHtml(a, inChapter) {
    var isNote = a.display_kind === "note";
    var cls = isNote ? "lf-amend-note" : "lf-amend";
    var head = a.kind === "concession"
      ? "<b>" + esc(a.name || "政治让步") + "</b>"
      : "<b>《" + esc(a.name || "法律附则") + "》</b>";
    var where = inChapter
      ? (isNote ? "（附注）" : "（增修条款）")
      : (a.law_zh ? "（附于《" + esc(a.law_zh) + "》）" : "");
    var date = a.added_date_zh
      ? '<span class="lf-date">自' + esc(a.added_date_zh) + "起施行</span>" : "";
    var desc = a.desc ? "：" + esc(a.desc) : "";
    return '<div class="' + cls + '">' + head + where + desc + date + "</div>";
  }

  function mergedTagsHtml(list) {
    if (!list || !list.length) return "";
    var parts = list.map(function (a) {
      var label = esc(a.name || "法律附则") + (a.added_date_zh ? "（" + esc(a.added_date_zh) + "）" : "");
      var tip = a.desc ? ' title="' + esc(a.desc) + '"' : "";
      return '<span class="lf-merged-tag"' + tip + ">" + label + "</span>";
    });
    return '<div class="lf-merged">已并入附则：' + parts.join(" · ") + "</div>";
  }

  function renderProvenanceBasic(segs, curYear) {
    if (!segs || !segs.length) return "";
    var lines = [];
    var first = segs[0];
    lines.push('<div class="lf-prov-line"><strong>设立：</strong>'
      + esc(first.startYear) + " 年（《" + esc(first.names) + "》）</div>");
    for (var i = 1; i < segs.length; i++) {
      var s = segs[i];
      if (s.startYear > curYear) break;
      var msg = s.prevNames && s.prevNames !== s.names
        ? "废止《" + esc(s.prevNames) + "》，改行《" + esc(s.names) + "》"
        : "《" + esc(s.names) + "》条文或附则修订";
      lines.push('<div class="lf-prov-line"><strong>修订（' + esc(s.startYear) + " 年）：</strong>" + msg + "</div>");
    }
    return '<div class="lf-provenance">' + lines.join("") + "</div>";
  }

  function renderProvenanceMinor(segs, curYear, triggerZh) {
    var lines = [];
    if (triggerZh) {
      lines.push('<div class="lf-prov-line"><strong>立法动因：</strong>' + esc(triggerZh) + "</div>");
    }
    if (segs && segs.length) {
      var trail = [];
      segs.forEach(function (s) {
        if (s.startYear > curYear) return;
        trail.push(esc(s.startYear) + " 年《" + esc(s.title) + "》（第" + esc(s.stage) + "版）");
      });
      if (trail.length) {
        lines.push('<div class="lf-prov-line"><strong>演进轨迹：</strong>' + trail.join(" → ") + "</div>");
      }
    }
    return lines.length ? '<div class="lf-provenance">' + lines.join("") + "</div>" : "";
  }

  function renderBasicVersionsDrawer(gk, segs, curYear) {
    if (!segs || segs.length <= 1) return "";
    var rows = segs.slice().reverse().map(function (s) {
      var isCur = curYear >= s.startYear && curYear <= s.endYear;
      var period = s.startYear === s.endYear
        ? s.startYear + " 年"
        : s.startYear + "–" + s.endYear + " 年";
      var badge = isCur
        ? '<span class="lf-badge added">当前查看版本</span>'
        : (s.endYear === state.index.latestYear
          ? '<span class="lf-badge en-vigueur">最新有效</span>'
          : '<span class="lf-badge repealed">历史版本</span>');
      var clauses = (s.laws || []).map(function (l) {
        return '<p class="lf-ver-clause"><b>《' + esc(l.zh || l.key) + "》</b>：" + esc(l.clause || "") + "</p>";
      }).join("");
      var jumpBtn = isCur ? ""
        : '<button type="button" class="lf-ver-jump" data-jump-year="' + s.startYear + '" data-jump-anchor="art-basic-' + esc(gk) + '">切换至 ' + s.startYear + " 年</button>";
      return '<div class="lf-ver-row' + (isCur ? " current" : "") + '">'
        + '<div class="lf-ver-head"><span class="lf-ver-period">' + esc(period) + " · 《" + esc(s.names) + "》</span>"
        + '<span>' + badge + " " + jumpBtn + "</span></div>"
        + clauses + "</div>";
    }).join("");
    return '<div class="lf-versions hidden" data-versions="basic-' + esc(gk) + '">'
      + '<div class="lf-ver-title">版本沿革（共 ' + segs.length + " 版）</div>" + rows + "</div>";
  }

  function renderMinorVersionsDrawer(mid, segs, curYear) {
    if (!segs || segs.length <= 1) return "";
    var rows = segs.slice().reverse().map(function (s) {
      var isCur = curYear >= s.startYear && curYear <= s.endYear;
      var period = s.startYear === s.endYear
        ? s.startYear + " 年"
        : s.startYear + "–" + s.endYear + " 年";
      var badge = isCur
        ? '<span class="lf-badge added">当前查看版本</span>'
        : '<span class="lf-badge stage">第' + esc(s.stage) + "版</span>";
      var jumpBtn = isCur ? ""
        : '<button type="button" class="lf-ver-jump" data-jump-year="' + s.startYear + '" data-jump-anchor="art-minor-' + esc(mid) + '">切换至 ' + s.startYear + " 年</button>";
      return '<div class="lf-ver-row' + (isCur ? " current" : "") + '">'
        + '<div class="lf-ver-head"><span class="lf-ver-period">' + esc(period) + " · 《" + esc(s.title) + "》</span>"
        + '<span>' + badge + " " + jumpBtn + "</span></div>"
        + '<p class="lf-ver-clause">' + esc(s.clause || "") + "</p>"
        + (s.trigger_zh ? '<div class="lf-prov-line" style="margin-top:4px">动因：' + esc(s.trigger_zh) + "</div>" : "")
        + "</div>";
    }).join("");
    return '<div class="lf-versions hidden" data-versions="minor-' + esc(mid) + '">'
      + '<div class="lf-ver-title">演进版本沿革（共 ' + segs.length + " 版）</div>" + rows + "</div>";
  }

  function renderBanner(p, y) {
    var idx = state.index;
    var isLatest = y === idx.latestYear;
    var statusHtml = isLatest
      ? '<span class="lf-status-pill current">现行有效版本 · 截至 ' + esc(y) + " 年</span>"
      : '<span class="lf-status-pill historic">历史归档版本 · ' + esc(y) + " 年（最新为 " + esc(idx.latestYear) + " 年）</span>";

    var meta = [];
    if (p.country) meta.push("<span>国别：" + esc(p.country) + "</span>");
    if (p.govt) meta.push("<span>政体：" + esc(p.govt) + "</span>");
    if (p.official_languages && p.official_languages.length) {
      meta.push("<span>官方语言：" + esc(p.official_languages.join("、")) + "</span>");
    }
    if (p.style_name) meta.push("<span>法典文体：" + esc(p.style_name) + "</span>");
    meta.push("<span>基本法 " + esc(p.law_count || 0) + " 条"
      + (p.minor_law_count ? " · 单行法规 " + esc(p.minor_law_count) + " 部" : "") + "</span>");

    var d = idx.yearDelta[y] || {};
    var deltaBits = [];
    if (d.prevYear == null) {
      deltaBits.push('<span class="lf-delta-chip steady">首年建制基准（' + esc(y) + " 年）</span>");
    } else if (!d.addedCount && !d.modifiedCount && !d.repealedCount) {
      deltaBits.push('<span class="lf-delta-chip steady">较 ' + esc(d.prevYear) + " 年无立法变动</span>");
    } else {
      deltaBits.push("<span>较 " + esc(d.prevYear) + " 年立法动态：</span>");
      if (d.addedCount) deltaBits.push('<span class="lf-delta-chip added">新颁 +' + d.addedCount + "</span>");
      if (d.modifiedCount) deltaBits.push('<span class="lf-delta-chip modified">修订 ' + d.modifiedCount + "</span>");
      if (d.repealedCount) deltaBits.push('<span class="lf-delta-chip repealed">废止 -' + d.repealedCount + "</span>");
    }

    return '<header class="lf-banner">'
      + '<div class="lf-banner-top">'
      + '  <div class="lf-doc-head">'
      + '    <div class="lf-doc-kicker"><span>官方宪法与法典公报</span>' + statusHtml + "</div>"
      + '    <h1 class="lf-doc-title">' + esc(p.doc_title || "现行宪法") + "</h1>"
      + '    <div class="lf-doc-meta">' + meta.join("") + "</div>"
      + "  </div>"
      + '  <div class="lf-banner-actions">'
      + '    <div class="lf-view-tabs" role="tablist">'
      + '      <button type="button" class="lf-tab-btn' + (state.viewMode === "code" ? " active" : "") + '" data-view="code">法典正文</button>'
      + '      <button type="button" class="lf-tab-btn' + (state.viewMode === "chrono" ? " active" : "") + '" data-view="chrono">演变编年</button>'
      + '      <button type="button" class="lf-tab-btn' + (state.viewMode === "compare" ? " active" : "") + '" data-view="compare">版本对比</button>'
      + "    </div>"
      + '    <button type="button" class="lf-btn" id="lf-copy-all">复制当期全文</button>'
      + "  </div>"
      + "</div>"
      + '<div class="lf-year-delta">'
      + '  <div class="lf-delta-summary">' + deltaBits.join("") + "</div>"
      + (d.events && d.events.length && d.prevYear != null
        ? '  <button type="button" class="lf-btn" data-view="chrono">查看当年 ' + d.events.length + " 项变动 ›</button>"
        : "")
      + "</div>"
      + "</header>";
  }

  function renderCodeView(p, y) {
    var idx = state.index;
    var delta = idx.yearDelta[y] || { basicStatus: {}, minorStatus: {}, repealedBasic: [], repealedMinor: [] };
    var q = (state.searchQuery || "").trim().toLowerCase();

    function matchQuery(text) {
      if (!q) return true;
      return String(text || "").toLowerCase().indexOf(q) >= 0;
    }

    var tocBasicHtml = "";
    var mainBasicHtml = "";
    var shownBasic = 0;

    (p.groups || []).forEach(function (g) {
      var st = delta.basicStatus[g.key] || "";
      if (state.onlyChanged && !st) return;
      var combined = (g.title || "") + " " + (g.laws || []).map(function (l) {
        return (l.zh || "") + " " + (l.clause || "") + " " + (l.amendments || []).map(function (a) {
          return (a.name || "") + " " + (a.desc || "");
        }).join(" ");
      }).join(" ");
      if (!matchQuery(combined)) return;

      shownBasic++;
      var artId = "art-basic-" + g.key;
      var label = (g.chapter ? "第" + g.chapter + "章 " : "") + (g.title || "");
      var dot = st === "added" ? '<span class="lf-dot added">新</span>'
        : (st === "modified" ? '<span class="lf-dot modified">修</span>' : "");
      tocBasicHtml += '<a class="lf-toc-item" href="#' + esc(artId) + '" data-scroll="' + esc(artId) + '">'
        + '<span class="lf-toc-label">' + esc(label) + "</span>" + dot + "</a>";

      var segs = idx.basicHistory[g.key] || [];
      var verBtn = segs.length > 1
        ? '<button type="button" class="lf-mini-btn" data-toggle-ver="basic-' + esc(g.key) + '">版本沿革 (' + segs.length + " 版)</button>"
        : "";

      var bodyHtml = (g.laws || []).map(function (law) {
        var allAms = law.amendments || [];
        var mergedAms = allAms.filter(function (a) { return a && a.merged; });
        var standAms = allAms.filter(function (a) { return a && !a.merged; });
        var h = "";
        if ((g.laws || []).length > 1) {
          h += '<div style="font-weight:700;margin:4px 0">《' + esc(law.zh || law.key) + "》</div>";
        }
        if (law.clause) h += '<p class="lf-clause">' + esc(law.clause) + "</p>";
        if (mergedAms.length) h += mergedTagsHtml(mergedAms);
        standAms.forEach(function (a) { h += amendHtml(a, true); });
        return h;
      }).join("");

      var lawNames = (g.laws || []).map(function (l) { return "《" + (l.zh || l.key) + "》"; }).join("、");
      var cardCls = "lf-article" + (g.chapter ? " is-chapter" : "") + (st ? " chg-" + st : "");

      mainBasicHtml += '<section class="' + cardCls + '" id="' + esc(artId) + '">'
        + '<div class="lf-article-head">'
        + '  <div class="lf-article-title-wrap">'
        + '    <span class="lf-art-code">' + esc(label) + "</span>"
        + '    <span class="lf-art-name">' + esc(lawNames) + "</span>"
        + statusBadgeHtml(st)
        + "  </div>"
        + '  <div class="lf-article-tools">'
        + verBtn
        + '    <button type="button" class="lf-mini-btn" data-copy-basic="' + esc(g.key) + '">复制条文</button>'
        + "  </div>"
        + "</div>"
        + '<div class="lf-article-body">' + bodyHtml + "</div>"
        + renderProvenanceBasic(segs, y)
        + renderBasicVersionsDrawer(g.key, segs, y)
        + "</section>";
    });

    if (p.other_amendments && p.other_amendments.length && !state.onlyChanged) {
      var otherHtml = p.other_amendments.map(function (a) { return amendHtml(a, false); }).join("");
      if (matchQuery(otherHtml)) {
        mainBasicHtml += '<section class="lf-article" id="art-other-amendments">'
          + '<div class="lf-article-head"><div class="lf-article-title-wrap">'
          + '<span class="lf-art-code">附编</span><span class="lf-art-name">其他现行附则</span></div></div>'
          + '<div class="lf-article-body">' + otherHtml + "</div></section>";
        tocBasicHtml += '<a class="lf-toc-item" href="#art-other-amendments" data-scroll="art-other-amendments">'
          + '<span class="lf-toc-label">其他现行附则</span></a>';
      }
    }

    // 第二编：社会与经济单行法规
    var tocMinorHtml = "";
    var mainMinorHtml = "";
    var shownMinor = 0;

    (p.minor_law_groups || []).forEach(function (cg) {
      var catCards = "";
      var catToc = "";
      (cg.laws || []).forEach(function (ml) {
        var st = delta.minorStatus[ml.id] || "";
        if (state.onlyChanged && !st) return;
        if (!matchQuery(ml.title + " " + ml.clause + " " + ml.trigger_zh + " " + cg.title)) return;

        shownMinor++;
        var artId = "art-minor-" + ml.id;
        var dot = st === "added" ? '<span class="lf-dot added">新</span>'
          : (st === "modified" ? '<span class="lf-dot modified">升</span>' : "");
        catToc += '<a class="lf-toc-item" href="#' + esc(artId) + '" data-scroll="' + esc(artId) + '">'
          + '<span class="lf-toc-label">' + esc(ml.title) + "</span>" + dot + "</a>";

        var segs = idx.minorHistory[ml.id] || [];
        var verBtn = segs.length > 1
          ? '<button type="button" class="lf-mini-btn" data-toggle-ver="minor-' + esc(ml.id) + '">版本沿革 (' + segs.length + " 版)</button>"
          : "";
        var cardCls = "lf-article is-minor" + (st ? " chg-" + st : "");
        catCards += '<section class="' + cardCls + '" id="' + esc(artId) + '">'
          + '<div class="lf-article-head">'
          + '  <div class="lf-article-title-wrap">'
          + '    <span class="lf-art-name">《' + esc(ml.title) + "》</span>"
          + '    <span class="lf-badge stage">第' + esc(ml.stage || 1) + "版</span>"
          + statusBadgeHtml(st)
          + "  </div>"
          + '  <div class="lf-article-tools">'
          + verBtn
          + '    <button type="button" class="lf-mini-btn" data-copy-minor="' + esc(ml.id) + '">复制条文</button>'
          + "  </div>"
          + "</div>"
          + '<div class="lf-article-body"><p class="lf-clause">' + esc(ml.clause || "") + "</p></div>"
          + renderProvenanceMinor(segs, y, ml.trigger_zh)
          + renderMinorVersionsDrawer(ml.id, segs, y)
          + "</section>";
      });
      if (catCards) {
        tocMinorHtml += '<div class="lf-toc-cat">' + esc(cg.title) + "</div>" + catToc;
        mainMinorHtml += '<div class="lf-cat-heading">' + esc(cg.title) + "</div>" + catCards;
      }
    });

    // 本年已废止条文区（勾选显示已废止时或存在废止项时）
    var repealedHtml = "";
    if (state.showRepealed && ((delta.repealedBasic && delta.repealedBasic.length) || (delta.repealedMinor && delta.repealedMinor.length))) {
      var repCards = "";
      (delta.repealedBasic || []).forEach(function (rb) {
        repCards += '<section class="lf-article chg-repealed">'
          + '<div class="lf-article-head"><div class="lf-article-title-wrap">'
          + '<span class="lf-art-code">' + esc(rb.title) + "</span>"
          + '<span class="lf-art-name">《' + esc(rb.names) + "》</span>"
          + statusBadgeHtml("repealed") + "</div></div>"
          + (rb.laws || []).map(function (l) {
            return '<p class="lf-clause">' + esc(l.clause || "") + "</p>";
          }).join("") + "</section>";
      });
      (delta.repealedMinor || []).forEach(function (rm) {
        repCards += '<section class="lf-article chg-repealed">'
          + '<div class="lf-article-head"><div class="lf-article-title-wrap">'
          + '<span class="lf-art-code">' + esc(rm.category_title) + "</span>"
          + '<span class="lf-art-name">《' + esc(rm.title) + "》</span>"
          + statusBadgeHtml("repealed") + "</div></div>"
          + '<p class="lf-clause">' + esc(rm.clause || "") + "</p></section>";
      });
      repealedHtml = '<div class="lf-part-banner part-minor"><h2>本年废止条文</h2>'
        + '<span class="lf-part-sub">于 ' + esc(y) + " 年停止施行的旧法</span></div>" + repCards;
    }

    var sidebar = '<aside class="lf-sidebar">'
      + '<div class="lf-sidebar-head">'
      + '  <div class="lf-sidebar-title"><span>法典目录 · Sommaire</span>'
      + '    <span style="font-size:12px;font-weight:400">' + esc(y) + " 年</span></div>"
      + '  <input type="search" class="lf-search" id="lf-search-input" placeholder="检索法名或条文关键词…" value="' + esc(state.searchQuery) + '">'
      + '  <div class="lf-sidebar-filters">'
      + '    <button type="button" class="lf-filter-chip' + (state.onlyChanged ? " active" : "") + '" id="lf-filter-changed">仅看本年变动</button>'
      + '    <button type="button" class="lf-filter-chip' + (state.showRepealed ? " active" : "") + '" id="lf-filter-repealed">含本年废止</button>'
      + "  </div>"
      + "</div>"
      + '<nav class="lf-toc-scroll" aria-label="法典目录">'
      + '<div class="lf-toc-part">第一编 · 国家根本法与基本法典</div>'
      + (tocBasicHtml || '<div class="lf-empty-box" style="padding:12px">无匹配基本法</div>')
      + (p.minor_law_groups && p.minor_law_groups.length
        ? '<div class="lf-toc-part">第二编 · 社会与经济单行法规</div>'
          + (tocMinorHtml || '<div class="lf-empty-box" style="padding:12px">无匹配单行法规</div>')
        : "")
      + "</nav></aside>";

    var mainContent = '<div class="lf-main" id="lf-code-body">'
      + '<div class="lf-part-banner"><h2>第一编 · 国家根本法与基本法典</h2>'
      + '<span class="lf-part-sub">共显示 ' + shownBasic + " / " + (p.groups ? p.groups.length : 0) + " 项</span></div>"
      + (mainBasicHtml || '<div class="lf-empty-box">当前筛选条件下无匹配的基本法条文。</div>');

    if (p.minor_law_groups && p.minor_law_groups.length) {
      mainContent += '<div class="lf-part-banner part-minor"><h2>第二编 · 社会与经济单行法规</h2>'
        + '<span class="lf-part-sub">随经济发展与社会科技演进 · 共显示 ' + shownMinor + " / " + (p.minor_law_count || 0) + " 部</span></div>"
        + (mainMinorHtml || '<div class="lf-empty-box">当前筛选条件下无匹配的单行法规。</div>');
    }

    mainContent += repealedHtml + "</div>";
    return '<div class="lf-layout">' + sidebar + mainContent + "</div>";
  }

  function renderChronoView(curYear) {
    var idx = state.index;
    var yrs = idx.years.slice();
    if (state.chronoDesc) yrs.reverse();

    var filters = [
      ["all", "全部演变"],
      ["basic", "基本法更迭"],
      ["minor", "单行小法律"],
      ["amendment", "修正案附则"],
      ["regime", "国体与法典总题"],
    ];
    var filterHtml = filters.map(function (f) {
      return '<button type="button" class="lf-filter-chip' + (state.chronoFilter === f[0] ? " active" : "")
        + '" data-chrono-filter="' + f[0] + '">' + f[1] + "</button>";
    }).join("");

    var nodesHtml = "";
    yrs.forEach(function (y) {
      var d = idx.yearDelta[y] || { events: [] };
      var evs = (d.events || []).filter(function (e) {
        return state.chronoFilter === "all" || e.kind === state.chronoFilter;
      });
      if (!evs.length) return;
      var cp = state.constitutions[String(y)] || {};
      var sm = cp.society_metrics || {};
      var mBits = [];
      if (cp.govt) mBits.push(cp.govt);
      if (cp.law_count) mBits.push("基本法 " + cp.law_count + " 条");
      if (cp.minor_law_count) mBits.push("单行法规 " + cp.minor_law_count + " 部");
      if (sm.literacy_pct != null) mBits.push("识字率 " + sm.literacy_pct + "%");

      var evHtml = evs.map(function (e) {
        var jump = e.anchor
          ? '<button type="button" class="lf-chrono-link" data-jump-year="' + y + '" data-jump-anchor="' + esc(e.anchor) + '">直达条文 ›</button>'
          : '<button type="button" class="lf-chrono-link" data-jump-year="' + y + '" data-jump-anchor="">查看该年法典 ›</button>';
        return '<li class="lf-chrono-ev">'
          + '<span class="lf-badge ' + esc(e.cls) + '">' + esc(e.badge) + "</span>"
          + "<span>" + esc(e.title) + "</span>"
          + (e.desc ? '<span class="lf-chrono-ev-desc">— ' + esc(e.desc) + "</span>" : "")
          + jump + "</li>";
      }).join("");

      nodesHtml += '<div class="lf-chrono-year' + (y === curYear ? " selected" : "") + '">'
        + '<span class="lf-chrono-dot"></span>'
        + '<div class="lf-chrono-card">'
        + '  <div class="lf-chrono-yhead">'
        + '    <span class="lf-chrono-ytitle">' + esc(y) + " 年 · 《" + esc(cp.doc_title || "现行宪法") + "》</span>"
        + '    <span class="lf-chrono-ymeta">' + esc(mBits.join("｜")) + "</span>"
        + "  </div>"
        + '  <ul class="lf-chrono-events">' + evHtml + "</ul>"
        + "</div></div>";
    });

    return '<div class="lf-chrono-wrap" id="lf-code-body">'
      + '<div class="lf-chrono-bar">'
      + '  <div class="lf-chrono-filters">' + filterHtml + "</div>"
      + '  <button type="button" class="lf-mini-btn" id="lf-chrono-order">'
      + (state.chronoDesc ? "按年份倒序 ↓" : "按年份正序 ↑") + "</button>"
      + "</div>"
      + (nodesHtml
        ? '<div class="lf-timeline">' + nodesHtml + "</div>"
        : '<div class="lf-empty-box">该筛选类别下暂无跨年立法变动记录。</div>')
      + "</div>";
  }

  function renderCompareView(curYear) {
    var idx = state.index;
    var yrs = idx.years;
    if (yrs.length < 2) {
      return '<div class="lf-compare-wrap"><div class="lf-empty-box">当前仅收录 1 个年份的宪法数据，积累多年后即可并排对比版本差异。</div></div>';
    }
    if (state.compareB == null || yrs.indexOf(state.compareB) < 0) {
      state.compareB = curYear;
    }
    if (state.compareA == null || yrs.indexOf(state.compareA) < 0) {
      state.compareA = yrs[0] === state.compareB ? yrs[Math.max(0, yrs.length - 2)] : yrs[0];
    }
    var yA = state.compareA;
    var yB = state.compareB;
    var pA = state.constitutions[String(yA)] || {};
    var pB = state.constitutions[String(yB)] || {};
    var bA = idx.basicByYear[yA] || {};
    var bB = idx.basicByYear[yB] || {};
    var mA = idx.minorByYear[yA] || {};
    var mB = idx.minorByYear[yB] || {};

    var optsA = yrs.map(function (y) {
      return '<option value="' + y + '"' + (y === yA ? " selected" : "") + ">" + y + " 年</option>";
    }).join("");
    var optsB = yrs.map(function (y) {
      return '<option value="' + y + '"' + (y === yB ? " selected" : "") + ">" + y + " 年</option>";
    }).join("");

    var diffsBasic = 0;
    var diffsMinor = 0;
    var itemsHtml = "";

    // 总题/政体对比
    if ((pA.doc_title || "") !== (pB.doc_title || "") || (pA.govt || "") !== (pB.govt || "")) {
      itemsHtml += '<div class="lf-diff-item"><div class="lf-diff-head"><span>宪法总题与政体</span>'
        + '<span class="lf-badge modified">更迭</span></div>'
        + '<div class="lf-diff-grid">'
        + '<div class="lf-diff-col old"><div class="lf-diff-col-lbl">' + yA + ' 年</div>'
        + '<div class="lf-diff-lawname">《' + esc(pA.doc_title || "现行宪法") + "》</div>"
        + "<div>政体：" + esc(pA.govt || "") + "｜文体：" + esc(pA.style_name || "") + "</div></div>"
        + '<div class="lf-diff-col new"><div class="lf-diff-col-lbl">' + yB + ' 年</div>'
        + '<div class="lf-diff-lawname">《' + esc(pB.doc_title || "现行宪法") + "》</div>"
        + "<div>政体：" + esc(pB.govt || "") + "｜文体：" + esc(pB.style_name || "") + "</div></div>"
        + "</div></div>";
    }

    // 基本法组并集对比
    var gKeys = [];
    var seenG = {};
    Object.keys(bB).concat(Object.keys(bA)).forEach(function (k) {
      if (!seenG[k]) { seenG[k] = true; gKeys.push(k); }
    });
    gKeys.forEach(function (gk) {
      var a = bA[gk];
      var b = bB[gk];
      var same = a && b && a.sig === b.sig;
      if (!same) diffsBasic++;
      if (state.compareOnlyDiff && same) return;
      var tag = !a ? '<span class="lf-badge added">新增</span>'
        : (!b ? '<span class="lf-badge repealed">废止</span>'
          : (same ? '<span class="lf-badge en-vigueur">无变动</span>'
            : '<span class="lf-badge modified">修订</span>'));
      var title = (b && b.title) || (a && a.title) || gk;
      var colA = a
        ? '<div class="lf-diff-lawname">《' + esc(a.names) + "》</div>"
          + (a.laws || []).map(function (l) { return "<p>" + esc(l.clause || "") + "</p>"; }).join("")
        : '<div style="color:var(--ink-soft)">（该年尚未设立）</div>';
      var colB = b
        ? '<div class="lf-diff-lawname">《' + esc(b.names) + "》</div>"
          + (b.laws || []).map(function (l) { return "<p>" + esc(l.clause || "") + "</p>"; }).join("")
        : '<div style="color:var(--ink-soft)">（该年已废止）</div>';
      itemsHtml += '<div class="lf-diff-item"><div class="lf-diff-head"><span>基本法 · ' + esc(title) + "</span>" + tag + "</div>"
        + '<div class="lf-diff-grid">'
        + '<div class="lf-diff-col ' + (same ? "same" : "old") + '"><div class="lf-diff-col-lbl">' + yA + " 年</div>" + colA + "</div>"
        + '<div class="lf-diff-col ' + (same ? "same" : "new") + '"><div class="lf-diff-col-lbl">' + yB + " 年</div>" + colB + "</div>"
        + "</div></div>";
    });

    // 单行法规并集对比
    var mIds = [];
    var seenM = {};
    Object.keys(mB).concat(Object.keys(mA)).forEach(function (k) {
      if (!seenM[k]) { seenM[k] = true; mIds.push(k); }
    });
    mIds.forEach(function (mid) {
      var a = mA[mid];
      var b = mB[mid];
      var same = a && b && a.sig === b.sig;
      if (!same) diffsMinor++;
      if (state.compareOnlyDiff && same) return;
      var tag = !a ? '<span class="lf-badge added">新颁单行法</span>'
        : (!b ? '<span class="lf-badge repealed">已废止</span>'
          : (same ? '<span class="lf-badge en-vigueur">无变动</span>'
            : '<span class="lf-badge modified">演进升级</span>'));
      var title = (b && b.chain_name) || (a && a.chain_name) || mid;
      var colA = a
        ? '<div class="lf-diff-lawname">《' + esc(a.title) + "》（第" + esc(a.stage) + "版）</div><p>" + esc(a.clause || "") + "</p>"
        : '<div style="color:var(--ink-soft)">（尚未颁行）</div>';
      var colB = b
        ? '<div class="lf-diff-lawname">《' + esc(b.title) + "》（第" + esc(b.stage) + "版）</div><p>" + esc(b.clause || "") + "</p>"
        : '<div style="color:var(--ink-soft)">（已废止）</div>';
      itemsHtml += '<div class="lf-diff-item"><div class="lf-diff-head"><span>单行法规 · ' + esc(title) + "</span>" + tag + "</div>"
        + '<div class="lf-diff-grid">'
        + '<div class="lf-diff-col ' + (same ? "same" : "old") + '"><div class="lf-diff-col-lbl">' + yA + " 年</div>" + colA + "</div>"
        + '<div class="lf-diff-col ' + (same ? "same" : "new") + '"><div class="lf-diff-col-lbl">' + yB + " 年</div>" + colB + "</div>"
        + "</div></div>";
    });

    return '<div class="lf-compare-wrap" id="lf-code-body">'
      + '<div class="lf-compare-bar">'
      + '  <label>基准年份：<select id="lf-cmp-a">' + optsA + "</select></label>"
      + "  <span>对比</span>"
      + '  <label>目标年份：<select id="lf-cmp-b">' + optsB + "</select></label>"
      + '  <button type="button" class="lf-filter-chip' + (state.compareOnlyDiff ? " active" : "") + '" id="lf-cmp-onlydiff">仅看变动项</button>'
      + '  <span class="lf-compare-summary">基本法变动 ' + diffsBasic + " 项 · 单行法规变动 " + diffsMinor + " 项</span>"
      + "</div>"
      + (itemsHtml || '<div class="lf-empty-box">所选两个年份的法典条文完全一致，无差异项。</div>')
      + "</div>";
  }

  function bindEvents(container, p, y) {
    // 模式切换
    container.querySelectorAll("[data-view]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        state.viewMode = btn.dataset.view;
        renderCurrent();
      });
    });

    // 复制全文
    var copyAllBtn = container.querySelector("#lf-copy-all");
    if (copyAllBtn) {
      copyAllBtn.addEventListener("click", function () {
        copyText(formatFullPlainText(p), copyAllBtn);
      });
    }

    // 复制单条基本法
    container.querySelectorAll("[data-copy-basic]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        var gk = btn.dataset.copyBasic;
        var g = (p.groups || []).find(function (x) { return x.key === gk; });
        if (g) copyText(formatBasicArticleText(g), btn);
      });
    });

    // 复制单条单行法规
    container.querySelectorAll("[data-copy-minor]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        var mid = btn.dataset.copyMinor;
        var found = null, catTitle = "";
        (p.minor_law_groups || []).forEach(function (cg) {
          (cg.laws || []).forEach(function (ml) {
            if (ml.id === mid) { found = ml; catTitle = cg.title || ""; }
          });
        });
        if (found) copyText(formatMinorArticleText(found, catTitle), btn);
      });
    });

    // 版本沿革抽屉展开/收起
    container.querySelectorAll("[data-toggle-ver]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        var key = btn.dataset.toggleVer;
        var box = container.querySelector('[data-versions="' + key + '"]');
        if (!box) return;
        var open = box.classList.toggle("hidden") === false;
        btn.classList.toggle("active", open);
      });
    });

    // 目录平滑跳转
    container.querySelectorAll("[data-scroll]").forEach(function (a) {
      a.addEventListener("click", function (ev) {
        ev.preventDefault();
        var id = a.dataset.scroll;
        var target = document.getElementById(id);
        if (!target) return;
        target.scrollIntoView({ behavior: "smooth", block: "start" });
        target.classList.add("flash-focus");
        setTimeout(function () { target.classList.remove("flash-focus"); }, 1200);
        container.querySelectorAll(".lf-toc-item").forEach(function (x) {
          x.classList.toggle("active", x === a);
        });
      });
    });

    // 检索与筛选
    var searchInp = container.querySelector("#lf-search-input");
    if (searchInp) {
      searchInp.addEventListener("input", function () {
        state.searchQuery = searchInp.value;
        var pos = searchInp.selectionStart;
        renderCurrent();
        var nextInp = state.stageEl && state.stageEl.querySelector("#lf-search-input");
        if (nextInp) {
          nextInp.focus();
          try { nextInp.setSelectionRange(pos, pos); } catch (e) {}
        }
      });
    }
    var chgBtn = container.querySelector("#lf-filter-changed");
    if (chgBtn) {
      chgBtn.addEventListener("click", function () {
        state.onlyChanged = !state.onlyChanged;
        renderCurrent();
      });
    }
    var repBtn = container.querySelector("#lf-filter-repealed");
    if (repBtn) {
      repBtn.addEventListener("click", function () {
        state.showRepealed = !state.showRepealed;
        renderCurrent();
      });
    }

    // ChronoLégi 筛选与排序
    container.querySelectorAll("[data-chrono-filter]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        state.chronoFilter = btn.dataset.chronoFilter;
        renderCurrent();
      });
    });
    var ordBtn = container.querySelector("#lf-chrono-order");
    if (ordBtn) {
      ordBtn.addEventListener("click", function () {
        state.chronoDesc = !state.chronoDesc;
        renderCurrent();
      });
    }

    // 跨年跳转按钮（沿革抽屉 & 时间轴）
    container.querySelectorAll("[data-jump-year]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        var targetY = Number(btn.dataset.jumpYear);
        var anchor = btn.dataset.jumpAnchor || "";
        state.viewMode = "code";
        state.onlyChanged = false;
        if (state.onSelectYear && !isNaN(targetY)) {
          state.onSelectYear(targetY);
        } else {
          state.curYear = targetY;
          renderCurrent();
        }
        if (anchor) {
          setTimeout(function () {
            var el = document.getElementById(anchor);
            if (el) {
              el.scrollIntoView({ behavior: "smooth", block: "start" });
              el.classList.add("flash-focus");
              setTimeout(function () { el.classList.remove("flash-focus"); }, 1400);
            }
          }, 50);
        }
      });
    });

    // Comparer 控件
    var cmpA = container.querySelector("#lf-cmp-a");
    var cmpB = container.querySelector("#lf-cmp-b");
    if (cmpA) {
      cmpA.addEventListener("change", function () {
        state.compareA = Number(cmpA.value);
        renderCurrent();
      });
    }
    if (cmpB) {
      cmpB.addEventListener("change", function () {
        state.compareB = Number(cmpB.value);
        renderCurrent();
      });
    }
    var cmpOnly = container.querySelector("#lf-cmp-onlydiff");
    if (cmpOnly) {
      cmpOnly.addEventListener("click", function () {
        state.compareOnlyDiff = !state.compareOnlyDiff;
        renderCurrent();
      });
    }
  }

  function renderCurrent() {
    if (!state.stageEl || !state.index) return;
    var y = state.curYear;
    var p = (y != null) ? state.constitutions[String(y)] : null;
    if (!p) {
      state.stageEl.innerHTML = '<div class="lf-shell"><div class="lf-main"><div class="lf-empty-box">该年份暂无宪法数据。</div></div></div>';
      return;
    }
    var bodyHtml = "";
    if (state.viewMode === "chrono") {
      bodyHtml = renderChronoView(y);
    } else if (state.viewMode === "compare") {
      bodyHtml = renderCompareView(y);
    } else {
      bodyHtml = renderCodeView(p, y);
    }
    state.stageEl.innerHTML = '<div class="lf-shell">' + renderBanner(p, y) + bodyHtml + "</div>";
    bindEvents(state.stageEl, p, y);
  }

  window.ConstitutionView = {
    init: function (constitutions, opts) {
      state.constitutions = constitutions || {};
      state.index = buildEvolutionIndex(state.constitutions);
      state.onSelectYear = (opts && opts.onSelectYear) || null;
    },
    years: function () {
      return state.index ? state.index.years.slice() : [];
    },
    mount: function (stageEl, year) {
      state.stageEl = stageEl;
      state.curYear = Number(year);
      if (state.index && state.compareB == null) {
        state.compareB = state.curYear;
      }
      renderCurrent();
    },
    selectAllNode: function (stageEl) {
      return (stageEl && stageEl.querySelector("#lf-code-body")) || stageEl;
    },
  };
})();
