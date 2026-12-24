/* V3 Journal 典藏合订本交互引擎 (assets/anthology_view.js)
   支持按「报纸板块（跨时代聚合）/ 杂志文章池专题」+「当时的国号」+「手动勾选年份」
   编选并出版典藏合订本；完全离线 file:// 可用，不发任何 fetch/XHR。 */
(function () {
  "use strict";

  var _data = null;
  var _articles = [];
  var _articleMap = {}; // "报纸:1836" -> article obj
  var _api = {};
  var _stage = null;

  var _state = {
    mode: "picker",          // "picker" | "book"
    sourceFilter: "all",     // "all" | "newspaper" | "magazine"
    selectedKey: "",         // "news:diplo" | "mag:price"
    selectedCountry: "__ALL__",
    checkedYears: {},        // { "1836": true, ... }
    publishedSpec: null,     // { section, country, items, years }
  };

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
      btn.textContent = "已复制全文";
      btn.classList.add("copied");
      setTimeout(function () {
        btn.textContent = orig;
        btn.classList.remove("copied");
      }, 1600);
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

  function allSections() {
    if (!_data) return [];
    var out = [];
    (_data.newspaper_sections || []).forEach(function (s) {
      out.push({
        uid: "news:" + s.key,
        source: "newspaper",
        sourceLabel: "报纸",
        key: s.key,
        name: s.name,
        desc: s.desc || "",
        aliases: s.aliases || [],
        items: s.items || [],
      });
    });
    (_data.magazine_topics || []).forEach(function (t) {
      out.push({
        uid: "mag:" + t.key,
        source: "magazine",
        sourceLabel: "杂志",
        key: t.key,
        name: t.name,
        desc: t.theme || "",
        aliases: [],
        items: t.items || [],
      });
    });
    return out;
  }

  function filteredSections() {
    var list = allSections();
    if (_state.sourceFilter === "all") return list;
    return list.filter(function (s) { return s.source === _state.sourceFilter; });
  }

  function currentSection() {
    var list = filteredSections();
    if (!list.length) return null;
    for (var i = 0; i < list.length; i++) {
      if (list[i].uid === _state.selectedKey) return list[i];
    }
    _state.selectedKey = list[0].uid;
    return list[0];
  }

  function filterItemsByCountry(items, country) {
    if (!country || country === "__ALL__") return items.slice();
    return items.filter(function (it) { return it.country === country; });
  }

  function groupItemsByYear(items) {
    var map = {};
    var order = [];
    items.forEach(function (it) {
      var y = String(it.year);
      if (!map[y]) {
        map[y] = { year: it.year, country: it.country || "", items: [] };
        order.push(y);
      }
      map[y].items.push(it);
    });
    order.sort(function (a, b) { return Number(a) - Number(b); });
    return order.map(function (y) { return map[y]; });
  }

  function formatYearRanges(years) {
    if (!years || !years.length) return "";
    var sorted = years.slice().sort(function (a, b) { return a - b; });
    var ranges = [];
    var start = sorted[0], prev = sorted[0];
    for (var i = 1; i < sorted.length; i++) {
      if (sorted[i] === prev + 1) {
        prev = sorted[i];
      } else {
        ranges.push(start === prev ? String(start) : (start + "–" + prev));
        start = prev = sorted[i];
      }
    }
    ranges.push(start === prev ? String(start) : (start + "–" + prev));
    return ranges.join("、");
  }

  function selectAllAvailableYears() {
    var sec = currentSection();
    _state.checkedYears = {};
    if (!sec) return;
    var items = filterItemsByCountry(sec.items, _state.selectedCountry);
    items.forEach(function (it) {
      _state.checkedYears[String(it.year)] = true;
    });
  }

  function countSelection(yearGroups) {
    var nYears = 0;
    var nArticles = 0;
    yearGroups.forEach(function (g) {
      if (_state.checkedYears[String(g.year)]) {
        nYears++;
        nArticles += g.items.length;
      }
    });
    return { years: nYears, articles: nArticles };
  }

  function clearExternalView() {
    if (_api.disposeCharts) {
      try { _api.disposeCharts(); } catch (e) {}
    }
    if (_api.hideMapTip) {
      try { _api.hideMapTip(); } catch (e) {}
    }
    if (_api.clearToc) {
      try { _api.clearToc(); } catch (e) {}
    }
  }

  // 从 ARTICLES 的完整 HTML 中精准切出第 h2Index 个 <h2> 板块的正文节点（不含 H1 报头与本段 H2 自身）
  function extractSectionFragment(artHtml, h2Index, sourceType, sectionKey) {
    var tmp = document.createElement("div");
    tmp.innerHTML = artHtml || "";
    var h2s = tmp.querySelectorAll("h2");
    if (!h2s || h2Index < 0 || h2Index >= h2s.length) {
      return null;
    }
    var target = h2s[h2Index];
    var nodes = [];
    var cur = target.nextElementSibling;
    while (cur && cur.tagName !== "H2") {
      if (cur.tagName !== "H1") {
        nodes.push(cur);
      }
      cur = cur.nextElementSibling;
    }
    // 清理段首和段尾孤立 <hr>，保留段内子节分隔线
    while (nodes.length && nodes[0].tagName === "HR") {
      nodes.shift();
    }
    while (nodes.length && nodes[nodes.length - 1].tagName === "HR") {
      nodes.pop();
    }

    var wrap = document.createElement("div");
    wrap.className = "anth-entry-body";
    if (sourceType === "newspaper" && (sectionKey === "letters" || sectionKey === "ads")) {
      var box = document.createElement("div");
      box.className = sectionKey === "letters" ? "section-letters-box" : "section-ads-box";
      nodes.forEach(function (n) { box.appendChild(n); });
      wrap.appendChild(box);
    } else {
      nodes.forEach(function (n) { wrap.appendChild(n); });
    }
    return wrap;
  }

  // =========================================================================
  // 渲染：编选室 (Picker)
  // =========================================================================
  function renderPicker() {
    if (!_stage) return;
    clearExternalView();

    var allSecs = allSections();
    if (!allSecs.length) {
      _stage.innerHTML = '<p class="empty">当前战役暂无可编选的报纸或杂志篇章。</p>';
      return;
    }

    var secList = filteredSections();
    var sec = currentSection();
    if (!sec) {
      _state.sourceFilter = "all";
      secList = filteredSections();
      sec = currentSection();
    }

    var newsSecs = secList.filter(function (s) { return s.source === "newspaper"; });
    var magSecs = secList.filter(function (s) { return s.source === "magazine"; });
    var countries = (_data && _data.countries) || [];
    var totalYears = Object.keys((_data && _data.year_country) || {}).length;
    var allYearNums = Object.keys((_data && _data.year_country) || {})
      .map(function (y) { return Number(y); })
      .filter(function (y) { return !isNaN(y); })
      .sort(function (a, b) { return a - b; });
    var allSpanText = allYearNums.length
      ? (allYearNums[0] === allYearNums[allYearNums.length - 1]
          ? String(allYearNums[0])
          : (allYearNums[0] + "–" + allYearNums[allYearNums.length - 1]))
      : "";

    var availItems = filterItemsByCountry(sec.items, _state.selectedCountry);
    var yearGroups = groupItemsByYear(availItems);
    var stats = countSelection(yearGroups);

    // 板块下拉 options
    var secOptsHtml = "";
    if (newsSecs.length) {
      secOptsHtml += '<optgroup label="报纸板块（跨时代聚合）">';
      newsSecs.forEach(function (s) {
        var sel = s.uid === sec.uid ? " selected" : "";
        secOptsHtml += '<option value="' + esc(s.uid) + '"' + sel + '>'
          + esc(s.name) + "（" + s.items.length + "篇）</option>";
      });
      secOptsHtml += "</optgroup>";
    }
    if (magSecs.length) {
      secOptsHtml += '<optgroup label="杂志专题（文章池）">';
      magSecs.forEach(function (t) {
        var sel = t.uid === sec.uid ? " selected" : "";
        secOptsHtml += '<option value="' + esc(t.uid) + '"' + sel + '>'
          + esc(t.name) + "（" + t.items.length + "篇）</option>";
      });
      secOptsHtml += "</optgroup>";
    }

    // 国号下拉 options（附带当前板块在该国号下的可用篇数，便于挑选）
    var countryOptsHtml = '<option value="__ALL__"'
      + (_state.selectedCountry === "__ALL__" ? " selected" : "") + '>'
      + "全部国号（共 " + totalYears + " 年" + (allSpanText ? "，" + allSpanText : "") + "）</option>";
    countries.forEach(function (c) {
      var matchCnt = sec.items.filter(function (it) { return it.country === c.name; }).length;
      var sel = _state.selectedCountry === c.name ? " selected" : "";
      var span = c.range_text ? ("，" + c.range_text) : "";
      countryOptsHtml += '<option value="' + esc(c.name) + '"' + sel + '>'
        + esc(c.name) + "（" + (c.years ? c.years.length : 0) + " 年" + span
        + " · 本栏 " + matchCnt + " 篇）</option>";
    });

    // 板块元信息说明条
    var metaHtml = "";
    if (sec.source === "newspaper") {
      var aliasText = (sec.aliases && sec.aliases.length)
        ? sec.aliases.join(" → ")
        : sec.name;
      metaHtml = '<span class="anth-kind-tag news">报纸板块</span>'
        + '<span><strong>历代栏名：</strong>' + esc(aliasText) + '</span>'
        + (sec.desc ? ('<span>· ' + esc(sec.desc) + '</span>') : "");
    } else {
      metaHtml = '<span class="anth-kind-tag mag">杂志专题</span>'
        + '<span><strong>专题主题：</strong>' + esc(sec.desc || sec.name) + '</span>'
        + '<span>· 全期共收录 ' + sec.items.length + ' 篇</span>';
    }

    // 年份芯片网格
    var gridHtml = "";
    if (!yearGroups.length) {
      gridHtml = '<div class="anth-empty-years">当前板块在所选国号下暂无收录篇章，请切换国号或选择其他板块。</div>';
    } else {
      gridHtml = '<div class="anth-year-grid" id="anth-year-grid">';
      yearGroups.forEach(function (g) {
        var yStr = String(g.year);
        var isChecked = !!_state.checkedYears[yStr];
        var first = g.items[0];
        var multiTag = g.items.length > 1
          ? '<span class="anth-chip-multi">×' + g.items.length + '篇</span>'
          : "";
        var titleText = first.orig_title || "";
        var tipParts = [g.year + "年"];
        if (g.country) tipParts.push(g.country);
        g.items.forEach(function (it) {
          tipParts.push(it.orig_title + (it.summary ? "：" + it.summary : ""));
        });
        gridHtml += '<label class="anth-chip' + (isChecked ? " checked" : "") + '" data-year="' + yStr
          + '" title="' + esc(tipParts.join(" | ")) + '">'
          + '<span class="anth-chip-top">'
          + '<input type="checkbox" value="' + yStr + '"' + (isChecked ? " checked" : "") + '>'
          + '<span class="anth-chip-year">' + yStr + '</span>'
          + multiTag
          + '</span>'
          + '<span class="anth-chip-country">' + esc(g.country || "—") + '</span>'
          + '<span class="anth-chip-title">' + esc(titleText) + '</span>'
          + '</label>';
      });
      gridHtml += "</div>";
    }

    var countryLabel = _state.selectedCountry === "__ALL__" ? "全部国号" : _state.selectedCountry;
    var hasNews = (_data.newspaper_sections || []).length > 0;
    var hasMag = (_data.magazine_topics || []).length > 0;

    var html = '<section class="anth-picker">'
      + '<header class="anth-picker-head">'
      + '<div class="anth-picker-kicker">典藏报刊 · 专题汇编</div>'
      + '<h1 class="anth-picker-title">合订本编选室</h1>'
      + '<p class="anth-picker-sub">从报纸跨时代板块或杂志文章池中挑选专题，按历史国号与年份自由编纂成册。</p>'
      + '</header>'
      + '<div class="anth-source-row">'
      + '<span class="anth-source-label">收录来源：</span>'
      + '<button type="button" class="anth-filter-pill' + (_state.sourceFilter === "all" ? " active" : "") + '" data-src="all">全部（' + allSecs.length + '）</button>'
      + (hasNews ? '<button type="button" class="anth-filter-pill' + (_state.sourceFilter === "newspaper" ? " active" : "") + '" data-src="newspaper">报纸板块（' + (_data.newspaper_sections || []).length + '）</button>' : "")
      + (hasMag ? '<button type="button" class="anth-filter-pill' + (_state.sourceFilter === "magazine" ? " active" : "") + '" data-src="magazine">杂志专题（' + (_data.magazine_topics || []).length + '）</button>' : "")
      + '</div>'
      + '<div class="anth-controls">'
      + '<div class="anth-field">'
      + '<label for="anth-section-select">1. 选择板块 / 杂志专题</label>'
      + '<select id="anth-section-select">' + secOptsHtml + '</select>'
      + '</div>'
      + '<div class="anth-field">'
      + '<label for="anth-country-select">2. 选择当时的国号</label>'
      + '<select id="anth-country-select">' + countryOptsHtml + '</select>'
      + '</div>'
      + '</div>'
      + '<div class="anth-section-meta">' + metaHtml + '</div>'
      + '<div class="anth-year-bar">'
      + '<div class="anth-year-bar-left">'
      + '<span class="anth-year-bar-title">3. 勾选收录年份（' + esc(countryLabel) + ' · 可选 ' + yearGroups.length + ' 年）</span>'
      + '<span class="anth-stat-pill" id="anth-stat-top">已选 ' + stats.years + ' 年 / ' + stats.articles + ' 篇</span>'
      + '</div>'
      + '<div class="anth-year-actions">'
      + '<button type="button" class="anth-btn" id="anth-btn-all">全选</button>'
      + '<button type="button" class="anth-btn" id="anth-btn-inv">反选</button>'
      + '<button type="button" class="anth-btn" id="anth-btn-none">清空</button>'
      + '<button type="button" class="anth-btn anth-btn-primary" id="anth-btn-pub-top"' + (stats.articles ? "" : " disabled") + '>出版</button>'
      + '</div>'
      + '</div>'
      + gridHtml
      + '<div class="anth-publish-footer">'
      + '<div class="anth-publish-summary" id="anth-stat-bottom">'
      + '当前准备出版：<strong>' + esc(sec.name) + '</strong> · ' + esc(countryLabel)
      + ' · <strong>已选 ' + stats.years + ' 年 / ' + stats.articles + ' 篇</strong>'
      + '</div>'
      + '<button type="button" class="anth-btn anth-btn-primary" id="anth-btn-pub-bottom"' + (stats.articles ? "" : " disabled") + '>出版合订本</button>'
      + '</div>'
      + '</section>';

    _stage.innerHTML = html;

    // 绑定事件
    _stage.querySelectorAll(".anth-filter-pill[data-src]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        var nextSrc = btn.dataset.src;
        if (nextSrc === _state.sourceFilter) return;
        _state.sourceFilter = nextSrc;
        var nextList = filteredSections();
        if (nextList.length && !nextList.some(function (s) { return s.uid === _state.selectedKey; })) {
          _state.selectedKey = nextList[0].uid;
          selectAllAvailableYears();
        }
        renderPicker();
      });
    });

    var secSel = _stage.querySelector("#anth-section-select");
    if (secSel) {
      secSel.addEventListener("change", function () {
        _state.selectedKey = secSel.value;
        selectAllAvailableYears();
        renderPicker();
      });
    }

    var countrySel = _stage.querySelector("#anth-country-select");
    if (countrySel) {
      countrySel.addEventListener("change", function () {
        _state.selectedCountry = countrySel.value;
        selectAllAvailableYears();
        renderPicker();
      });
    }

    function refreshStats() {
      var st = countSelection(yearGroups);
      var topEl = _stage.querySelector("#anth-stat-top");
      var botEl = _stage.querySelector("#anth-stat-bottom");
      var pubTop = _stage.querySelector("#anth-btn-pub-top");
      var pubBot = _stage.querySelector("#anth-btn-pub-bottom");
      if (topEl) topEl.textContent = "已选 " + st.years + " 年 / " + st.articles + " 篇";
      if (botEl) {
        botEl.innerHTML = '当前准备出版：<strong>' + esc(sec.name) + '</strong> · '
          + esc(countryLabel) + ' · <strong>已选 ' + st.years + ' 年 / ' + st.articles + ' 篇</strong>';
      }
      if (pubTop) pubTop.disabled = st.articles === 0;
      if (pubBot) pubBot.disabled = st.articles === 0;
    }

    var gridEl = _stage.querySelector("#anth-year-grid");
    if (gridEl) {
      gridEl.addEventListener("change", function (ev) {
        var cb = ev.target;
        if (!cb || cb.type !== "checkbox") return;
        var yStr = cb.value;
        if (cb.checked) _state.checkedYears[yStr] = true;
        else delete _state.checkedYears[yStr];
        var chip = cb.closest(".anth-chip");
        if (chip) chip.classList.toggle("checked", cb.checked);
        refreshStats();
      });
    }

    var btnAll = _stage.querySelector("#anth-btn-all");
    if (btnAll) {
      btnAll.addEventListener("click", function () {
        yearGroups.forEach(function (g) { _state.checkedYears[String(g.year)] = true; });
        if (gridEl) {
          gridEl.querySelectorAll(".anth-chip").forEach(function (chip) {
            chip.classList.add("checked");
            var cb = chip.querySelector('input[type="checkbox"]');
            if (cb) cb.checked = true;
          });
        }
        refreshStats();
      });
    }

    var btnInv = _stage.querySelector("#anth-btn-inv");
    if (btnInv) {
      btnInv.addEventListener("click", function () {
        yearGroups.forEach(function (g) {
          var yStr = String(g.year);
          if (_state.checkedYears[yStr]) delete _state.checkedYears[yStr];
          else _state.checkedYears[yStr] = true;
        });
        if (gridEl) {
          gridEl.querySelectorAll(".anth-chip").forEach(function (chip) {
            var yStr = chip.dataset.year;
            var on = !!_state.checkedYears[yStr];
            chip.classList.toggle("checked", on);
            var cb = chip.querySelector('input[type="checkbox"]');
            if (cb) cb.checked = on;
          });
        }
        refreshStats();
      });
    }

    var btnNone = _stage.querySelector("#anth-btn-none");
    if (btnNone) {
      btnNone.addEventListener("click", function () {
        yearGroups.forEach(function (g) { delete _state.checkedYears[String(g.year)]; });
        if (gridEl) {
          gridEl.querySelectorAll(".anth-chip").forEach(function (chip) {
            chip.classList.remove("checked");
            var cb = chip.querySelector('input[type="checkbox"]');
            if (cb) cb.checked = false;
          });
        }
        refreshStats();
      });
    }

    function doPublish() {
      var chosenItems = [];
      var chosenYears = [];
      yearGroups.forEach(function (g) {
        if (_state.checkedYears[String(g.year)]) {
          chosenYears.push(g.year);
          g.items.forEach(function (it) { chosenItems.push(it); });
        }
      });
      if (!chosenItems.length) return;
      chosenItems.sort(function (a, b) {
        return a.year - b.year || a.h2_index - b.h2_index;
      });
      _state.publishedSpec = {
        section: sec,
        country: _state.selectedCountry,
        items: chosenItems,
        years: chosenYears,
      };
      _state.mode = "book";
      renderBook();
      window.scrollTo({ top: 0, behavior: "smooth" });
    }

    var pubTop = _stage.querySelector("#anth-btn-pub-top");
    var pubBot = _stage.querySelector("#anth-btn-pub-bottom");
    if (pubTop) pubTop.addEventListener("click", doPublish);
    if (pubBot) pubBot.addEventListener("click", doPublish);

    if (_api.updateScrollUi) _api.updateScrollUi();
  }

  // =========================================================================
  // 渲染：合订本出版视图 (Published Book)
  // =========================================================================
  function renderBook() {
    if (!_stage) return;
    clearExternalView();

    var spec = _state.publishedSpec;
    if (!spec || !spec.items || !spec.items.length) {
      _state.mode = "picker";
      renderPicker();
      return;
    }

    var sec = spec.section;
    var items = spec.items;
    var years = spec.years || [];
    var isNews = sec.source === "newspaper";
    var themeCls = isNews ? "view-newspaper" : "view-magazine";
    var artKind = isNews ? "报纸" : "杂志";

    // 计算所选篇章实际涵盖的国号沿革（按出现顺序去重）
    var coveredCountries = [];
    items.forEach(function (it) {
      if (it.country && coveredCountries.indexOf(it.country) === -1) {
        coveredCountries.push(it.country);
      }
    });
    var titleCountryPrefix = spec.country !== "__ALL__"
      ? spec.country
      : (coveredCountries.length === 1 ? coveredCountries[0] : (_data.session || "本馆"));
    var countryTrail = spec.country !== "__ALL__"
      ? spec.country
      : (coveredCountries.length ? coveredCountries.join(" → ") : (_data.session || ""));

    var spanText = years.length
      ? (years[0] === years[years.length - 1]
          ? (years[0] + " 年")
          : (years[0] + " — " + years[years.length - 1] + " 年"))
      : "";
    var rangeDetail = formatYearRanges(years);

    // 历代栏名沿革（仅报纸板块且有多个不同栏名时展示）
    var origTitlesUsed = [];
    items.forEach(function (it) {
      if (it.orig_title && origTitlesUsed.indexOf(it.orig_title) === -1) {
        origTitlesUsed.push(it.orig_title);
      }
    });
    var subLine = "";
    if (isNews && origTitlesUsed.length > 1) {
      subLine = "收录历代栏名沿革：" + origTitlesUsed.join(" · ");
    } else if (!isNews && sec.desc) {
      subLine = "杂志文章池专题 · " + sec.desc;
    } else if (rangeDetail && years.length > 2) {
      subLine = "收录年份：" + rangeDetail;
    }

    // 顶部操作栏
    var bar = document.createElement("div");
    bar.className = "anth-book-bar";
    bar.innerHTML = '<div class="anth-book-bar-info">'
      + '<button type="button" class="anth-btn" id="anth-back-btn">← 返回选编 / 重新挑选</button>'
      + '<span><strong>' + esc(sec.name) + '</strong> · ' + esc(countryTrail)
      + ' · 共 ' + years.length + ' 年 / ' + items.length + ' 篇</span>'
      + '</div>'
      + '<div class="anth-book-bar-btns">'
      + '<button type="button" class="anth-btn" id="anth-copy-btn">复制全文</button>'
      + '<button type="button" class="anth-btn" id="anth-print-btn">打印 / 存为 PDF</button>'
      + '</div>';

    // 合订本纸面主体
    var book = document.createElement("article");
    book.className = "paper anth-book " + themeCls;

    var cover = document.createElement("header");
    cover.className = "anth-cover";
    cover.innerHTML = '<div class="anth-cover-kicker">典藏合订本 · '
      + (isNews ? "报纸专题辑录" : "杂志文章池辑录") + '</div>'
      + '<h1 class="anth-cover-title">' + esc(titleCountryPrefix) + " · " + esc(sec.name) + '合订本</h1>'
      + '<div class="anth-cover-meta">'
      + '<span>国号：' + esc(countryTrail) + '</span>'
      + '<span class="anth-meta-sep">｜</span>'
      + '<span>年份：' + esc(spanText) + '</span>'
      + '<span class="anth-meta-sep">｜</span>'
      + '<span>共收 ' + years.length + ' 年 · ' + items.length + ' 篇</span>'
      + '</div>'
      + (subLine ? '<div class="anth-cover-sub">' + esc(subLine) + '</div>' : "");
    book.appendChild(cover);

    var tocEntries = [];
    var mountedItems = [];

    items.forEach(function (it, idx) {
      var art = _articleMap[artKind + ":" + it.year];
      if (!art) return;
      var bodyFrag = extractSectionFragment(art.html, it.h2_index, sec.source, sec.key);
      if (!bodyFrag) return;

      var entryId = "anth-item-" + idx;
      var secEl = document.createElement("section");
      secEl.className = "anth-entry";
      secEl.id = entryId;
      secEl.dataset.year = String(it.year);

      var issueParts = [];
      if (it.issue_no) issueParts.push(it.issue_no);
      if (it.pub_date) issueParts.push(it.pub_date);
      var issueText = issueParts.join(" · ");

      var headerEl = document.createElement("div");
      headerEl.className = "anth-entry-header";
      headerEl.innerHTML = '<div class="anth-entry-eyebrow">'
        + '<span class="anth-entry-eyebrow-left">'
        + '<span class="anth-year-stamp">' + esc(it.year) + ' 年</span>'
        + (it.country ? '<span class="anth-country-badge">' + esc(it.country) + '</span>' : "")
        + (it.sub_tag ? '<span class="anth-sub-badge">' + esc(it.sub_tag) + '</span>' : "")
        + '</span>'
        + (issueText ? '<span class="anth-issue-meta">' + esc(issueText) + '</span>' : "")
        + '</div>'
        + '<h2 class="anth-entry-title">' + esc(it.orig_title || sec.name) + '</h2>';

      secEl.appendChild(headerEl);
      secEl.appendChild(bodyFrag);
      if (idx < items.length - 1) {
        var sep = document.createElement("hr");
        sep.className = "anth-entry-sep";
        secEl.appendChild(sep);
      }
      book.appendChild(secEl);

      tocEntries.push({
        id: entryId,
        el: secEl,
        label: it.year + " 年 · " + (it.orig_title || sec.name),
      });
      mountedItems.push({ el: secEl, year: it.year });
    });

    var colophon = document.createElement("footer");
    colophon.className = "anth-colophon";
    colophon.textContent = "— " + titleCountryPrefix + " · " + sec.name + "合订本（" + spanText + "，共 " + mountedItems.length + " 篇）完 —";
    book.appendChild(colophon);

    _stage.innerHTML = "";
    _stage.appendChild(bar);
    _stage.appendChild(book);

    // 激活每一篇内部的图表（宏观/股市）与疆域图悬浮提示（按各自年份隔离）
    mountedItems.forEach(function (m) {
      if (_api.renderChartsForYear) {
        try { _api.renderChartsForYear(m.el, m.year, true); } catch (e) {}
      }
      if (_api.bindMapTipsForYear) {
        try { _api.bindMapTipsForYear(m.el, m.year); } catch (e) {}
      }
    });

    // 联动左侧 #toc 目录
    if (_api.buildCustomToc) {
      _api.buildCustomToc("合订本目录", tocEntries);
    }

    // 绑定顶部操作按钮
    var backBtn = bar.querySelector("#anth-back-btn");
    if (backBtn) {
      backBtn.addEventListener("click", function () {
        _state.mode = "picker";
        renderPicker();
        window.scrollTo({ top: 0, behavior: "smooth" });
      });
    }

    var printBtn = bar.querySelector("#anth-print-btn");
    if (printBtn) {
      printBtn.addEventListener("click", function () {
        window.print();
      });
    }

    var copyBtn = bar.querySelector("#anth-copy-btn");
    if (copyBtn) {
      copyBtn.addEventListener("click", function () {
        var txt = (book.innerText || book.textContent || "").trim();
        copyText(txt, copyBtn);
      });
    }

    if (_api.updateScrollUi) _api.updateScrollUi();
  }

  // =========================================================================
  // 公共入口
  // =========================================================================
  function init(anthologyData, articles, api) {
    _data = anthologyData || null;
    _articles = Array.isArray(articles) ? articles : [];
    _api = api || {};
    _articleMap = {};
    _articles.forEach(function (a) {
      if (a && a.type && a.year != null) {
        _articleMap[a.type + ":" + a.year] = a;
      }
    });
    var secs = allSections();
    if (secs.length) {
      _state.selectedKey = secs[0].uid;
      _state.selectedCountry = "__ALL__";
      selectAllAvailableYears();
    }
  }

  function hasData() {
    if (!_data) return false;
    return ((_data.newspaper_sections || []).length + (_data.magazine_topics || []).length) > 0;
  }

  function mount(stageEl) {
    _stage = stageEl;
    if (_state.mode === "book" && _state.publishedSpec) {
      renderBook();
    } else {
      _state.mode = "picker";
      renderPicker();
    }
  }

  function unmount() {
    clearExternalView();
  }

  function selectAllNode(stageEl) {
    if (!stageEl || _state.mode !== "book") return null;
    return stageEl.querySelector(".anth-book");
  }

  window.AnthologyView = {
    init: init,
    hasData: hasData,
    mount: mount,
    unmount: unmount,
    selectAllNode: selectAllNode,
  };
})();
