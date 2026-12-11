/* ==========================================================================
   日摊 · 前端应用（无框架、无构建、无 CDN）
   ========================================================================== */
(function () {
  "use strict";

  var Calc = window.DailyCostCalc;
  var $ = function (selector, root) {
    return (root || document).querySelector(selector);
  };
  var $$ = function (selector, root) {
    return Array.prototype.slice.call((root || document).querySelectorAll(selector));
  };

  var state = {
    meta: null,
    items: [],
    summary: null,
    settings: null,
    loaded: false,
    route: { name: "overview" },
    filter: { q: "", category: "all", subcategory: "all", sort: "daily", archivedOnly: false },
    view: localStorage.getItem("dailycost.view") || "grid",
    theme: localStorage.getItem("dailycost.theme") || "auto",
    formCategory: "digital",
    formMode: "usage",
    formDirty: false,
    detailSeries: {},
    detailId: null,
    dateView: null,
    subcatOptions: [],
    subcatActive: -1,
    subcatSuppress: false,
  };

  // ---------------------------------------------------------------- 工具
  function esc(value) {
    return String(value === null || value === undefined ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function num(value) {
    var n = Number(value);
    return isFinite(n) ? n : 0;
  }

  function fmtNumber(value, digits) {
    var d = digits === undefined ? 2 : digits;
    return num(value).toLocaleString("zh-CN", {
      minimumFractionDigits: d,
      maximumFractionDigits: d,
    });
  }

  function fmtMoney(value, digits) {
    return "¥" + fmtNumber(value, digits === undefined ? 2 : digits);
  }

  function fmtCompact(value) {
    return Math.round(num(value)).toLocaleString("zh-CN");
  }

  function tariffAverage(segments) {
    if (!segments || !segments.length) return 0;
    var total = 0;
    var weighted = 0;
    segments.forEach(function (segment) {
      function minutes(text) {
        var match = /^(\d{1,2}):(\d{2})$/.exec(String(text || ""));
        if (!match) return 0;
        var hour = Number(match[1]);
        var minute = Number(match[2]);
        if (hour === 24 && minute === 0) return 1440;
        return hour * 60 + minute;
      }
      var minutesSpan = minutes(segment.end) - minutes(segment.start);
      if (minutesSpan > 0) {
        total += minutesSpan;
        weighted += minutesSpan * Number(segment.price);
      }
    });
    return total > 0 ? weighted / total : 0;
  }

  function fmtPct(value, digits) {
    var d = digits === undefined ? 1 : digits;
    return (num(value) * 100).toFixed(d) + "%";
  }

  function parseISO(text) {
    if (!text) return null;
    var m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(text));
    if (!m) return null;
    return new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  }

  function fmtDate(text, style) {
    var d = parseISO(text);
    if (!d) return "—";
    var y = d.getFullYear();
    var m = d.getMonth() + 1;
    var day = d.getDate();
    if (style === "long") return y + " 年 " + m + " 月 " + day + " 日";
    if (style === "md") return m + "月" + day + "日";
    return y + "-" + String(m).padStart(2, "0") + "-" + String(day).padStart(2, "0");
  }

  function categoryLabel(key) {
    if (state.meta) {
      var found = state.meta.categories.filter(function (c) {
        return c.key === key;
      })[0];
      if (found) return found.label;
    }
    return Calc.CATEGORIES[key] || "其他";
  }

  function categoryMeta(key) {
    if (!state.meta) return null;
    for (var i = 0; i < state.meta.categories.length; i += 1) {
      if (state.meta.categories[i].key === key) return state.meta.categories[i];
    }
    return null;
  }

  function categoryIcon(key) {
    var meta = categoryMeta(key);
    return icon((meta && meta.icon) || key);
  }

  function categoryRank(key) {
    if (!state.meta) return 99;
    for (var i = 0; i < state.meta.categories.length; i += 1) {
      if (state.meta.categories[i].key === key) return i;
    }
    return 99;
  }

  function api(path, options) {
    options = options || {};
    var init = {
      method: options.method || "GET",
      headers: { Accept: "application/json" },
    };
    if (options.body !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(options.body);
    }
    return fetch(path, init).then(function (response) {
      var contentType = response.headers.get("Content-Type") || "";
      var parse = contentType.indexOf("application/json") >= 0 ? response.json() : response.text();
      return parse.then(function (data) {
        if (!response.ok) {
          var message = (data && data.error) || "请求失败（" + response.status + "）";
          var error = new Error(message);
          error.status = response.status;
          error.fields = (data && data.fields) || {};
          throw error;
        }
        return data;
      });
    });
  }

  function toast(message, type, duration) {
    var region = $("#toast-region");
    var el = document.createElement("div");
    el.className = "toast " + (type || "");
    el.setAttribute("role", "status");
    el.textContent = message;
    region.appendChild(el);
    window.setTimeout(function () {
      el.classList.add("is-leaving");
      window.setTimeout(function () {
        el.remove();
      }, 220);
    }, duration || 2600);
  }

  function confirmDialog(options) {
    return new Promise(function (resolve) {
      var backdrop = document.createElement("div");
      backdrop.className = "modal-backdrop";
      backdrop.innerHTML =
        '<div class="modal" role="dialog" aria-modal="true" aria-labelledby="modal-title">' +
        '<h2 id="modal-title">' +
        esc(options.title) +
        "</h2>" +
        "<p>" +
        esc(options.message) +
        "</p>" +
        '<div class="modal-actions">' +
        '<button type="button" class="btn btn-ghost" data-modal="cancel">' +
        esc(options.cancelText || "取消") +
        "</button>" +
        '<button type="button" class="btn ' +
        (options.danger ? "btn-danger" : "btn-primary") +
        '" data-modal="ok">' +
        esc(options.confirmText || "确定") +
        "</button>" +
        "</div></div>";
      document.body.appendChild(backdrop);
      var previous = document.activeElement;
      var okButton = backdrop.querySelector('[data-modal="ok"]');
      okButton.focus();

      function close(value) {
        backdrop.remove();
        document.removeEventListener("keydown", onKey);
        if (previous && previous.focus) previous.focus();
        resolve(value);
      }

      function onKey(event) {
        if (event.key === "Escape") close(false);
      }

      backdrop.addEventListener("click", function (event) {
        if (event.target === backdrop) close(false);
        var button = event.target.closest("[data-modal]");
        if (!button) return;
        close(button.getAttribute("data-modal") === "ok");
      });
      document.addEventListener("keydown", onKey);
    });
  }

  // ---------------------------------------------------------------- 图标
  var svgOpen = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">';
  var ICONS = {
    digital: svgOpen + '<rect x="3" y="4" width="18" height="12.5" rx="2"/><path d="M8 20.5h8M12 16.5v4"/></svg>',
    appliance: svgOpen + '<rect x="4" y="3" width="16" height="18" rx="2.5"/><circle cx="12" cy="13.5" r="4"/><path d="M4 8h16M8 5.5h.01"/></svg>',
    furniture: svgOpen + '<path d="M6.5 10V6.2A2.2 2.2 0 0 1 8.7 4h6.6a2.2 2.2 0 0 1 2.2 2.2V10"/><rect x="5" y="10" width="14" height="6.5" rx="1.5"/><path d="M7.5 16.5v3M16.5 16.5v3"/></svg>',
    kitchen: svgOpen + '<path d="M5 8.5h11v6.2a4.3 4.3 0 0 1-4.3 4.3H9.3A4.3 4.3 0 0 1 5 14.7z"/><path d="M16 9.5h1.4a2.6 2.6 0 0 1 0 5.2H16M8.5 3v2M12 3v2"/></svg>',
    clothing: svgOpen + '<path d="M9 4 5 6.2 3.6 10l2.6 1.2L7 9.6V20h10V9.6l.8 1.6L20.4 10 19 6.2 15 4a3 3 0 0 1-6 0z"/></svg>',
    transport: svgOpen + '<circle cx="6" cy="17" r="3.2"/><circle cx="18" cy="17" r="3.2"/><path d="M9 17h4.5l4-7H9l-3 7zM13.5 10V7h3"/></svg>',
    sport: svgOpen + '<path d="M7 8v8M17 8v8M4.5 10.5v3M19.5 10.5v3M7 10h10M7 14h10"/></svg>',
    entertainment: svgOpen + '<rect x="3" y="7" width="18" height="10.5" rx="4"/><path d="M8 10.5v3.5M6.3 12.3h3.4M15.5 11.5h.01M17.8 13.5h.01"/></svg>',
    other: svgOpen + '<path d="M4 8.5 12 4l8 4.5v7L12 20l-8-4.5z"/><path d="M4 8.5 12 13l8-4.5M12 13v7"/></svg>',
    search: svgOpen + '<circle cx="11" cy="11" r="6.5"/><path d="m16 16 4 4"/></svg>',
    plus: svgOpen + '<path d="M12 5v14M5 12h14"/></svg>',
    sun: svgOpen + '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M2 12h2M20 12h2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M19.1 4.9l-1.4 1.4M6.3 17.7l-1.4 1.4"/></svg>',
    moon: svgOpen + '<path d="M20 14.5A8.5 8.5 0 1 1 9.5 4a6.8 6.8 0 0 0 10.5 10.5z"/></svg>',
    back: svgOpen + '<path d="M15 5 8 12l7 7"/></svg>',
    edit: svgOpen + '<path d="M4 20h4L19 9l-4-4L4 16z"/><path d="m14.5 5.5 4 4"/></svg>',
    trash: svgOpen + '<path d="M4 7h16M9 7V4.5h6V7M6.5 7l.8 12.5h9.4L17.5 7M10 11v5M14 11v5"/></svg>',
    archive: svgOpen + '<rect x="3.5" y="4.5" width="17" height="4" rx="1"/><path d="M5 8.5V19a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V8.5M10 12h4"/></svg>',
    download: svgOpen + '<path d="M12 3v11M8 10.5l4 4 4-4M4.5 19.5h15"/></svg>',
    upload: svgOpen + '<path d="M12 15V4M8 8l4-4 4 4M4.5 19.5h15"/></svg>',
    chart: svgOpen + '<path d="M4 19V5M4 19h16"/><path d="m7 15 3.5-4 3 2.5L20 7"/></svg>',
    grid: svgOpen + '<rect x="4" y="4" width="6.5" height="6.5" rx="1.4"/><rect x="13.5" y="4" width="6.5" height="6.5" rx="1.4"/><rect x="4" y="13.5" width="6.5" height="6.5" rx="1.4"/><rect x="13.5" y="13.5" width="6.5" height="6.5" rx="1.4"/></svg>',
    list: svgOpen + '<path d="M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01"/></svg>',
    settings: svgOpen + '<circle cx="12" cy="12" r="3"/><path d="M19 12a7 7 0 0 0-.1-1.2l2-1.5-2-3.4-2.3 1a7 7 0 0 0-2-1.2L14.2 3h-4.4l-.4 2.7a7 7 0 0 0-2 1.2l-2.3-1-2 3.4 2 1.5A7 7 0 0 0 5 12c0 .4 0 .8.1 1.2l-2 1.5 2 3.4 2.3-1a7 7 0 0 0 2 1.2l.4 2.7h4.4l.4-2.7a7 7 0 0 0 2-1.2l2.3 1 2-3.4-2-1.5c.1-.4.1-.8.1-1.2z"/></svg>',
    info: svgOpen + '<circle cx="12" cy="12" r="8.5"/><path d="M12 11v5.5M12 7.8h.01"/></svg>',
    calendar: svgOpen + '<rect x="3.5" y="5" width="17" height="15.5" rx="2.5"/><path d="M3.5 10h17M8 3v4M16 3v4"/></svg>',
    home: svgOpen + '<path d="m3.5 10.5 8.5-7 8.5 7"/><path d="M5.5 9v10h13V9M10 19v-5.5h4V19"/></svg>',
    spark: svgOpen + '<path d="M12 3v4M12 17v4M3 12h4M17 12h4M5.6 5.6l2.8 2.8M15.6 15.6l2.8 2.8M18.4 5.6l-2.8 2.8M8.4 15.6l-2.8 2.8"/></svg>',
  };

  function icon(name) {
    return ICONS[name] || ICONS.other;
  }

  // ---------------------------------------------------------------- 主题
  function resolveTheme() {
    if (state.theme === "auto") {
      return window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
    }
    return state.theme;
  }

  function applyTheme() {
    var resolved = resolveTheme();
    document.documentElement.setAttribute("data-theme", resolved);
    var meta = $('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", resolved === "dark" ? "#13120e" : "#f4efe4");
    var button = $("#theme-toggle");
    if (button) {
      button.innerHTML = resolved === "dark" ? icon("sun") : icon("moon");
      button.setAttribute("aria-label", resolved === "dark" ? "切换到浅色" : "切换到深色");
      button.setAttribute("title", resolved === "dark" ? "切换到浅色" : "切换到深色");
    }
  }

  function cycleTheme() {
    state.theme = resolveTheme() === "dark" ? "light" : "dark";
    localStorage.setItem("dailycost.theme", state.theme);
    applyTheme();
  }

  // ---------------------------------------------------------------- 数据
  function loadAll() {
    return api("/api/items?archived=1").then(function (data) {
      state.meta = data.meta;
      state.items = data.items;
      state.summary = data.summary;
      state.settings = data.settings;
      state.loaded = true;
      state.detailSeries = {};
    });
  }

  function findItem(id) {
    for (var i = 0; i < state.items.length; i += 1) {
      if (state.items[i].id === id) return state.items[i];
    }
    return null;
  }

  // ---------------------------------------------------------------- 路由
  function parseRoute() {
    var raw = (location.hash || "").replace(/^#\/?/, "");
    var parts = raw.split("/").filter(Boolean);
    if (!parts.length) return { name: "overview" };
    if (parts[0] === "items") return { name: "items" };
    if (parts[0] === "new") return { name: "form", mode: "new" };
    if (parts[0] === "item" && parts[1]) {
      return { name: parts[2] === "edit" ? "form" : "detail", id: decodeURIComponent(parts[1]), mode: "edit" };
    }
    if (parts[0] === "settings") return { name: "settings" };
    if (parts[0] === "about") return { name: "about" };
    return { name: "overview" };
  }

  function navigate(hash) {
    if (location.hash === hash) {
      route();
    } else {
      location.hash = hash;
    }
  }

  function updateNav() {
    var name = state.route.name;
    if (name === "form") {
      name = state.route.mode === "new" ? "new" : "items";
    }
    if (name === "detail") name = "items";
    $$("[data-nav]").forEach(function (link) {
      link.classList.toggle("is-active", link.getAttribute("data-nav") === name);
    });
    $$(".tabbar a").forEach(function (link) {
      link.classList.toggle("is-active", link.getAttribute("data-tab") === name);
    });
  }

  // ---------------------------------------------------------------- 骨架
  function skeleton() {
    $("#main").innerHTML =
      '<div class="skeleton skeleton-hero"></div>' +
      '<div class="skeleton skeleton-row"></div>'.repeat(3);
  }

  function fatal(error) {
    $("#main").innerHTML =
      '<div class="empty"><div class="empty-mark">!</div><h2>连不上服务</h2>' +
      "<p>" +
      esc(error && error.message ? error.message : "请确认日摊服务正在运行，然后重试。") +
      "</p>" +
      '<div class="empty-actions"><button class="btn btn-primary" data-action="retry">重试</button></div></div>';
  }

  // ---------------------------------------------------------------- 概览
  function renderOverview() {
    var summary = state.summary;
    if (!summary || !summary.count) {
      renderWelcome();
      return;
    }
    var total = summary.total_daily_cost;
    var depShare = total ? summary.total_daily_depreciation / total : 0;
    var elecShare = total ? summary.total_daily_electricity / total : 0;
    var otherShare = total ? summary.total_daily_other / total : 0;
    var top = summary.top_items || [];
    var maxTop = top.length ? Math.max.apply(null, top.map(function (t) { return t.daily_total_cost; })) : 1;
    var recent = state.items.filter(function (item) { return !item.archived; }).slice(0, 5);
    var paidShare = summary.total_invested ? summary.total_paid_back / summary.total_invested : 0;

    var html =
      '<div class="page">' +
      '<div class="hero">' +
      '<div class="hero-copy">' +
      '<div class="hero-kicker">今日生活成本</div>' +
      '<div class="hero-number"><span class="currency">¥</span><strong>' +
      fmtNumber(total) +
      '</strong><span class="per">/ 天</span></div>' +
      '<div class="hero-sub"><span>本月约 <b>' +
      fmtMoney(summary.monthly_total_cost, 0) +
      "</b></span><span>今年约 <b>" +
      fmtMoney(summary.yearly_total_cost, 0) +
      "</b></span><span>在册 <b>" +
      summary.count +
      "</b> 件</span>" +
      (state.settings && state.settings.tariff && state.settings.tariff.enabled
        ? "<span>峰谷均价 <b>¥" + fmtNumber(tariffAverage(state.settings.tariff.segments), 2) + " / 度</b></span>"
        : "") +
      "</div>" +
      "</div>" +
      '<div class="hero-side">' +
      '<div class="hero-side-item"><span>折旧</span><b>' +
      fmtMoney(summary.total_daily_depreciation) +
      "</b></div>" +
      '<div class="hero-side-item"><span>电费</span><b>' +
      fmtMoney(summary.total_daily_electricity) +
      "</b></div>" +
      '<div class="hero-side-item"><span>耗材 / 维护</span><b>' +
      fmtMoney(summary.total_daily_other) +
      "</b></div>" +
      '<div class="hero-side-item"><span>累计已摊</span><b>' +
      fmtMoney(summary.total_accrued_cost, 0) +
      "</b></div>" +
      "</div>" +
      "</div>" +
      '<div class="stat-grid">' +
      '<div class="stat-card accent"><div class="stat-label">总投入</div><div class="stat-value">' +
      fmtMoney(summary.total_invested, 0) +
      '</div><div class="stat-foot">' +
      summary.count +
      " 件物品的购买价合计</div></div>" +
      '<div class="stat-card"><div class="stat-label">账面剩余</div><div class="stat-value">' +
      fmtMoney(summary.total_book_value, 0) +
      '</div><div class="stat-foot">按使用进度折旧后的价值</div></div>' +
      '<div class="stat-card good"><div class="stat-label">已回本</div><div class="stat-value">' +
      fmtMoney(summary.total_paid_back, 0) +
      '</div><div class="stat-foot">占投入 ' +
      fmtPct(paidShare) +
      " · 已回本 " +
      summary.paid_off_count +
      " 件</div></div>" +
      '<div class="stat-card"><div class="stat-label">日均用电</div><div class="stat-value">' +
      fmtNumber(summary.total_daily_kwh, 2) +
      ' <small>度</small></div><div class="stat-foot">约 ' +
      fmtMoney(summary.total_daily_electricity * 30.4375, 0) +
      " / 月电费</div></div>" +
      "</div>" +
      '<div class="grid-2">' +
      '<section class="panel"><div class="panel-head"><div><h2 class="panel-title">成本构成</h2><p class="panel-sub">每一天的钱花在了哪里</p></div></div>' +
      '<div class="panel-body"><div class="comp-bar">' +
      '<div class="comp-seg dep" style="width:' +
      (depShare * 100).toFixed(2) +
      '%"></div>' +
      '<div class="comp-seg elec" style="width:' +
      (elecShare * 100).toFixed(2) +
      '%"></div>' +
      '<div class="comp-seg other" style="width:' +
      (otherShare * 100).toFixed(2) +
      '%"></div>' +
      "</div>" +
      '<div class="legend">' +
      '<span class="legend-item"><i class="dot dep"></i>折旧 <b>' +
      fmtMoney(summary.total_daily_depreciation) +
      "</b></span>" +
      '<span class="legend-item"><i class="dot elec"></i>电费 <b>' +
      fmtMoney(summary.total_daily_electricity) +
      "</b></span>" +
      '<span class="legend-item"><i class="dot other"></i>耗材 <b>' +
      fmtMoney(summary.total_daily_other) +
      "</b></span>" +
      "</div>" +
      '<div class="list" style="margin-top:14px">' +
      (summary.categories || [])
        .slice(0, 5)
        .map(function (cat) {
          var share = total ? cat.daily_cost / total : 0;
          return (
            '<div class="list-row"><div class="list-name">' +
            categoryIcon(cat.key) +
            "<span>" +
            esc(cat.label) +
            '</span><span class="tag">' +
            cat.count +
            " 件</span></div>" +
            '<div class="list-value">' +
            fmtMoney(cat.daily_cost) +
            '<small>' +
            fmtPct(share) +
            " / 天</small></div>" +
            '<div class="list-meta"><div class="mini-bar" style="max-width:none"><div class="mini-bar-fill" style="width:' +
            (share * 100).toFixed(1) +
            '%"></div></div></div></div>'
          );
        })
        .join("") +
      "</div></div></section>" +
      '<section class="panel"><div class="panel-head"><div><h2 class="panel-title">最贵的几件</h2><p class="panel-sub">按日均成本排序</p></div>' +
      '<a class="panel-link" href="#/items">全部物品 →</a></div>' +
      '<div class="panel-body"><div class="list">' +
      top
        .map(function (item) {
          return (
            '<a class="list-row" href="#/item/' +
            esc(item.id) +
            '"><div class="list-name"><span>' +
            esc(item.name) +
            '</span></div>' +
            '<div class="list-value">' +
            fmtMoney(item.daily_total_cost) +
            '<small>' +
            fmtPct(item.payback_ratio) +
            " 已回本</small></div>" +
            '<div class="list-meta"><div class="mini-bar" style="max-width:none"><div class="mini-bar-fill" style="width:' +
            (maxTop ? (item.daily_total_cost / maxTop) * 100 : 0).toFixed(1) +
            '%"></div></div></div></a>'
          );
        })
        .join("") +
      "</div></div></section>" +
      "</div>" +
      '<div class="grid-2">' +
      '<section class="panel"><div class="panel-head"><div><h2 class="panel-title">最近添加</h2><p class="panel-sub">接着上次的地方继续</p></div></div>' +
      '<div class="panel-body"><div class="list">' +
      recent
        .map(function (item) {
          var c = item.calc;
          return (
            '<a class="list-row" href="#/item/' +
            esc(item.id) +
            '"><div class="list-name">' +
            categoryIcon(item.category) +
            "<span>" +
            esc(item.name) +
            '</span><span class="tag">' +
            fmtPct(c.payback_ratio, 0) +
            '</span></div><div class="list-value">' +
            fmtMoney(c.daily_total_cost) +
            "<small>已用 " +
            c.days_owned +
            " 天</small></div></a>"
          );
        })
        .join("") +
      "</div></div></section>" +
      '<section class="panel"><div class="panel-head"><div><h2 class="panel-title">一眼看懂</h2><p class="panel-sub">这几个数字最值得记住</p></div></div>' +
      '<div class="panel-body"><div class="facts" style="margin-top:0;grid-template-columns:1fr 1fr">' +
      '<div class="fact"><div class="fact-label">今天每件东西的平均成本</div><div class="fact-value">' +
      fmtMoney(summary.count ? summary.total_daily_cost / summary.count : 0) +
      '</div></div><div class="fact"><div class="fact-label">已回本比例</div><div class="fact-value">' +
      fmtPct(paidShare) +
      '</div></div><div class="fact"><div class="fact-label">每天用电</div><div class="fact-value">' +
      fmtNumber(summary.total_daily_kwh, 2) +
      ' <small>度</small></div></div><div class="fact"><div class="fact-label">每月合计</div><div class="fact-value">' +
      fmtMoney(summary.monthly_total_cost, 0) +
      "</div></div></div>" +
      '<p class="chart-note" style="margin-top:12px">数字会随着使用天数每天变小——用得越久，越划算。</p>' +
      "</div></section></div>" +
      "</div>";

    $("#main").innerHTML = html;
  }

  function renderWelcome() {
    $("#main").innerHTML =
      '<div class="page">' +
      '<div class="hero"><div class="hero-copy"><div class="hero-kicker">今天开始，把日子算清楚</div>' +
      '<div class="hero-number"><span class="currency">¥</span><strong>0.00</strong><span class="per">/ 天</span></div>' +
      '<div class="hero-sub"><span>记下购买时间、价格和预计使用时长，日摊会告诉你每天的真实成本。</span></div></div>' +
      '<div class="hero-side"><div class="hero-side-item"><span>第 1 步</span><b>记一笔</b></div>' +
      '<div class="hero-side-item"><span>第 2 步</span><b>看日均</b></div>' +
      '<div class="hero-side-item"><span>第 3 步</span><b>等回本</b></div></div></div>' +
      '<div class="empty" style="margin-top:16px"><div class="empty-mark">摊</div><h2>还没有记下任何东西</h2>' +
      "<p>从一件每天都会用到的东西开始：手机、电脑、空调、咖啡机，或者那张坐了很久的椅子。</p>" +
      '<div class="empty-actions"><a class="btn btn-primary" href="#/new">' +
      icon("plus") +
      " 记第一笔</a>" +
      '<button class="btn" data-action="demo">' +
      icon("spark") +
      " 先看看示例</button></div></div>" +
      '<div class="grid-2" style="margin-top:16px">' +
      '<section class="panel"><div class="panel-head"><h2 class="panel-title">日摊怎么算</h2></div><div class="panel-body">' +
      '<div class="formula">' +
      '<div class="formula-row"><span>日均折旧</span><code>(价格 − 残值) ÷ 预计使用天数</code></div>' +
      '<div class="formula-row"><span>日电费</span><code>功率 × 每日小时 × 每周天数 ÷ 7 ÷ 1000 × 电价</code></div>' +
      '<div class="formula-row"><span>日均总成本</span><code>折旧 + 电费 + 耗材 / 维护</code></div>' +
      '<div class="formula-row"><span>已回本</span><code>日均折旧 × 已用天数</code></div>' +
      "</div></div></section>" +
      '<section class="panel"><div class="panel-head"><h2 class="panel-title">两种回本口径</h2></div><div class="panel-body">' +
      '<p class="chart-note" style="font-size:13px;color:var(--muted);line-height:1.7">' +
      "<b>使用进度</b>：用到预计寿命的一半，就算回本 50%。<br>" +
      "<b>替代节省</b>：把它替你省下的钱（比如每天少点一杯外卖咖啡）累计起来，超过购买价才算回本。</p>" +
      '<a class="btn btn-sm" href="#/about" style="margin-top:12px">看完整算法 →</a>' +
      "</div></section></div></div>";
  }

  // ---------------------------------------------------------------- 物品清单
  function filteredItems() {
    var q = state.filter.q.trim().toLowerCase();
    var list = state.items.filter(function (item) {
      if (!!item.archived !== state.filter.archivedOnly) return false;
      if (state.filter.category !== "all" && item.category !== state.filter.category) return false;
      if (state.filter.subcategory !== "all" && (item.subcategory || "") !== state.filter.subcategory) return false;
      if (!q) return true;
      return (
        item.name +
        " " +
        (item.note || "") +
        " " +
        (item.subcategory || "") +
        " " +
        categoryLabel(item.category)
      ).toLowerCase().indexOf(q) >= 0;
    });
    var sort = state.filter.sort;
    list.sort(function (a, b) {
      if (sort === "price") return num(b.price) - num(a.price);
      if (sort === "progress") return num(b.calc.payback_ratio) - num(a.calc.payback_ratio);
      if (sort === "recent") return num(b.created_at) - num(a.created_at);
      if (sort === "name") return String(a.name).localeCompare(String(b.name), "zh-CN");
      return num(b.calc.daily_total_cost) - num(a.calc.daily_total_cost);
    });
    return list;
  }

  function statusTags(item) {
    var c = item.calc;
    var tags = "";
    if (c.electricity_enabled) tags += '<span class="tag tag-warn">电器</span>';
    if (String(c.tariff_mode || "").indexOf("tou") === 0) tags += '<span class="tag tag-warn">峰谷</span>';
    if (c.payback_mode === "saving") tags += '<span class="tag">替代节省</span>';
    if (c.status === "paid_off") tags += '<span class="tag tag-good">已回本</span>';
    if (c.status === "archived") tags += '<span class="tag">已归档</span>';
    if (c.status === "upcoming") tags += '<span class="tag tag-accent">还没开始用</span>';
    if (c.days_overdue > 0 && c.status !== "paid_off") tags += '<span class="tag tag-accent">超期 ' + c.days_overdue + " 天</span>";
    return tags;
  }

  function itemCard(item) {
    var c = item.calc;
    var ratio = Math.min(1, c.payback_ratio);
    return (
      '<a class="card" href="#/item/' +
      esc(item.id) +
      '">' +
      '<div class="card-top">' +
      '<span class="icon-chip">' +
      categoryIcon(item.category) +
      "</span>" +
      '<div class="card-title"><h3>' +
      esc(item.name) +
      "</h3><div class=\"card-cat\">" +
      esc(categoryLabel(item.category)) +
      (item.subcategory ? " · " + esc(item.subcategory) : "") +
      (c.electricity_enabled ? " · " + fmtNumber(c.daily_kwh, 2) + " 度/天" : "") +
      "</div>" +
      '<div class="card-tags">' +
      statusTags(item) +
      "</div></div>" +
      "</div>" +
      '<div class="card-cost"><strong>' +
      fmtMoney(c.daily_total_cost) +
      "</strong><span>/ 天</span></div>" +
      '<div class="card-bar"><div class="card-bar-fill ' +
      (ratio >= 1 ? "is-done" : "") +
      '" style="width:' +
      (ratio * 100).toFixed(1) +
      '%"></div></div>' +
      '<div class="card-foot"><span>已回本 <b>' +
      fmtPct(c.payback_ratio, 0) +
      "</b></span><span>已用 <b>" +
      c.days_owned +
      "</b> / " +
      c.days_expected +
      " 天</span></div>" +
      "</a>"
    );
  }

  function itemRow(item) {
    var c = item.calc;
    return (
      '<tr data-href="#/item/' +
      esc(item.id) +
      '" tabindex="0">' +
      '<td><div class="name-cell">' +
      categoryIcon(item.category) +
      "<span>" +
      esc(item.name) +
      "</span>" +
      (item.subcategory ? '<span class="tag">' + esc(item.subcategory) + "</span>" : "") +
      "</div></td>" +
      '<td class="num">' +
      fmtMoney(item.price, 0) +
      "</td>" +
      '<td class="num">' +
      fmtMoney(c.daily_total_cost) +
      "</td>" +
      '<td class="num">' +
      fmtPct(c.payback_ratio, 0) +
      "</td>" +
      '<td class="num">' +
      c.days_owned +
      " / " +
      c.days_expected +
      "</td>" +
      '<td class="num">' +
      (c.payback_date ? fmtDate(c.payback_date) : "—") +
      "</td>" +
      "</tr>"
    );
  }

  function renderItemsBody() {
    var body = $("#items-body");
    if (!body) return;
    var list = filteredItems();
    if (!list.length) {
      body.innerHTML = state.filter.archivedOnly
        ? '<div class="empty"><div class="empty-mark">箱</div><h2>归档箱是空的</h2>' +
          "<p>不想再看到、但又舍不得删的东西，可以在详情页归档。</p></div>"
        : '<div class="empty"><div class="empty-mark">?</div><h2>没有匹配的物品</h2>' +
          "<p>换个关键词，或者把筛选切回「全部」。</p>" +
          '<div class="empty-actions"><button class="btn" data-action="clear-filter">清除筛选</button></div></div>';
      return;
    }
    if (state.view === "table") {
      body.innerHTML =
        '<div class="table-wrap"><table class="items"><thead><tr>' +
        "<th>名称</th><th class=\"num\">价格</th><th class=\"num\">日均成本</th><th class=\"num\">已回本</th><th class=\"num\">已用 / 预计</th><th class=\"num\">预计回本日</th>" +
        "</tr></thead><tbody>" +
        list.map(itemRow).join("") +
        "</tbody></table></div>";
    } else {
      body.innerHTML = '<div class="item-grid">' + list.map(itemCard).join("") + "</div>";
    }
  }

  function renderItems() {
    var cats = [];
    state.items.forEach(function (item) {
      if (cats.indexOf(item.category) < 0) cats.push(item.category);
    });
    cats.sort(function (a, b) {
      return categoryRank(a) - categoryRank(b);
    });
    var archivedCount = state.items.filter(function (item) {
      return item.archived;
    }).length;

    var html =
      '<div class="page">' +
      '<div class="page-head"><div><div class="eyebrow">Inventory</div><h1 class="page-title">物品清单</h1>' +
      "<p class=\"page-sub\">共 " +
      state.items.length +
      " 件在册，日均合计 " +
      fmtMoney(state.summary ? state.summary.total_daily_cost : 0) +
      "。</p></div>" +
      '<div class="page-actions"><a class="btn btn-primary" href="#/new">' +
      icon("plus") +
      " 记一笔</a></div></div>" +
      '<div class="toolbar">' +
      '<label class="search">' +
      icon("search") +
      '<input type="search" id="search-input" placeholder="搜索名称、备注或标签" value="' +
      esc(state.filter.q) +
      '" aria-label="搜索物品"></label>' +
      '<div class="chips" id="category-chips">' +
      '<button class="chip ' +
      (state.filter.category === "all" && !state.filter.archivedOnly ? "is-active" : "") +
      '" data-category="all">全部<span class="count">' +
      state.items.filter(function (i) { return !i.archived; }).length +
      "</span></button>" +
      cats
        .map(function (key) {
          var count = state.items.filter(function (i) { return i.category === key; }).length;
          return (
            '<button class="chip ' +
            (state.filter.category === key && !state.filter.archivedOnly ? "is-active" : "") +
            '" data-category="' +
            esc(key) +
            '">' +
            esc(categoryLabel(key)) +
            '<span class="count">' +
            count +
            "</span></button>"
          );
        })
        .join("") +
      (archivedCount
        ? '<button class="chip ' +
          (state.filter.archivedOnly ? "is-active" : "") +
          '" data-archived-only="1">归档<span class="count">' +
          archivedCount +
          "</span></button>"
        : "") +
      "</div>" +
      (state.filter.category !== "all" && !state.filter.archivedOnly
        ? (function () {
            var subcats = [];
            state.items.forEach(function (item) {
              if (!item.archived && item.category === state.filter.category && item.subcategory && subcats.indexOf(item.subcategory) < 0) {
                subcats.push(item.subcategory);
              }
            });
            if (!subcats.length) return "";
            return (
              '<div class="chips subchips" id="subcategory-chips">' +
              '<button class="chip ' +
              (state.filter.subcategory === "all" ? "is-active" : "") +
              '" data-subcategory="all">全部二级</button>' +
              subcats
                .map(function (name) {
                  var count = state.items.filter(function (item) {
                    return !item.archived && item.category === state.filter.category && item.subcategory === name;
                  }).length;
                  return (
                    '<button class="chip ' +
                    (state.filter.subcategory === name ? "is-active" : "") +
                    '" data-subcategory="' +
                    esc(name) +
                    '">' +
                    esc(name) +
                    '<span class="count">' +
                    count +
                    "</span></button>"
                  );
                })
                .join("") +
              "</div>"
            );
          })()
        : "") +
      '<select class="select" id="sort-select" aria-label="排序方式">' +
      '<option value="daily"' +
      (state.filter.sort === "daily" ? " selected" : "") +
      ">按日均成本</option>" +
      '<option value="price"' +
      (state.filter.sort === "price" ? " selected" : "") +
      ">按价格</option>" +
      '<option value="progress"' +
      (state.filter.sort === "progress" ? " selected" : "") +
      ">按回本进度</option>" +
      '<option value="recent"' +
      (state.filter.sort === "recent" ? " selected" : "") +
      ">按添加时间</option>" +
      '<option value="name"' +
      (state.filter.sort === "name" ? " selected" : "") +
      ">按名称</option>" +
      "</select>" +
      '<div class="view-toggle" role="group" aria-label="视图切换">' +
      '<button type="button" data-view="grid" class="' +
      (state.view === "grid" ? "is-active" : "") +
      '" aria-label="卡片视图">' +
      icon("grid") +
      "</button>" +
      '<button type="button" data-view="table" class="' +
      (state.view === "table" ? "is-active" : "") +
      '" aria-label="表格视图">' +
      icon("list") +
      "</button>" +
      "</div>" +
      "</div>" +
      '<div id="items-body"></div>' +
      "</div>";
    $("#main").innerHTML = html;
    renderItemsBody();
    bindItems();
  }

  function bindItems() {
    var search = $("#search-input");
    if (search) {
      search.addEventListener("input", function () {
        state.filter.q = search.value;
        renderItemsBody();
      });
    }
    var chips = $("#category-chips");
    if (chips) {
      chips.addEventListener("click", function (event) {
        var button = event.target.closest("[data-category]");
        if (!button) return;
        state.filter.category = button.getAttribute("data-category");
        state.filter.subcategory = "all";
        state.filter.archivedOnly = false;
        renderItems();
      });
    }
    var subchips = $("#subcategory-chips");
    if (subchips) {
      subchips.addEventListener("click", function (event) {
        var button = event.target.closest("[data-subcategory]");
        if (!button) return;
        state.filter.subcategory = button.getAttribute("data-subcategory");
        $$(".chip", subchips).forEach(function (chip) {
          chip.classList.toggle("is-active", chip === button);
        });
        renderItemsBody();
      });
    }
    var archivedChip = chips ? chips.querySelector("[data-archived-only]") : null;
    if (archivedChip) {
      archivedChip.addEventListener("click", function () {
        state.filter.archivedOnly = true;
        state.filter.category = "all";
        state.filter.subcategory = "all";
        renderItems();
      });
    }
    var sort = $("#sort-select");
    if (sort) {
      sort.addEventListener("change", function () {
        state.filter.sort = sort.value;
        renderItemsBody();
      });
    }
    $$("[data-view]").forEach(function (button) {
      button.addEventListener("click", function () {
        state.view = button.getAttribute("data-view");
        localStorage.setItem("dailycost.view", state.view);
        $$("[data-view]").forEach(function (b) {
          b.classList.toggle("is-active", b === button);
        });
        renderItemsBody();
      });
    });
    var body = $("#items-body");
    if (body) {
      body.addEventListener("click", function (event) {
        var row = event.target.closest("tr[data-href]");
        if (row) navigate(row.getAttribute("data-href"));
      });
      body.addEventListener("keydown", function (event) {
        if (event.key !== "Enter") return;
        var row = event.target.closest("tr[data-href]");
        if (row) navigate(row.getAttribute("data-href"));
      });
    }
  }

  // ---------------------------------------------------------------- 详情
  function tariffModeLabel(mode) {
    return {
      "tou-window": "峰谷分时",
      "tou-average": "峰谷平均",
      flat: "固定单价",
      off: "未用电",
    }[mode] || "";
  }

  function tariffBreakdownHtml(c, item) {
    if (!c.electricity_enabled) return "";
    var t = c.tariff || {};
    var rows = "";
    if (c.tariff_mode === "tou-window") {
      (t.breakdown || []).forEach(function (row) {
        rows +=
          '<div class="tariff-row"><span class="tariff-label">' +
          esc(row.label) +
          "</span><span>" +
          fmtNumber(row.minutes / 60, 1) +
          " 小时 · " +
          fmtNumber(row.kwh, 2) +
          " 度</span><b>" +
          fmtMoney(row.cost) +
          "</b></div>";
      });
      if (t.standby_kwh > 0) {
        rows +=
          '<div class="tariff-row"><span class="tariff-label">待机</span><span>' +
          fmtNumber(t.standby_kwh, 2) +
          " 度 · 平均 " +
          fmtMoney(t.plan_average !== undefined ? t.plan_average : t.average_price, 2) +
          " / 度</span><b>" +
          fmtMoney(t.standby_cost) +
          "</b></div>";
      }
      return (
        '<div class="tariff-block"><div class="tariff-head">峰谷明细<span>' +
        (c.electricity_start_time || "") +
        " 起 · 每周 " +
        fmtNumber((Number(item.electricity.hours_per_day) || 0) * (Number(item.electricity.days_per_week) || 0), 1) +
        " 小时</span></div>" +
        rows +
        "</div>"
      );
    }
    if (c.tariff_mode === "tou-average") {
      return (
        '<div class="tariff-block"><div class="tariff-head">峰谷明细<span>未填开始时间，按全天平均</span></div>' +
        '<div class="tariff-row"><span class="tariff-label">平均</span><span>' +
        fmtNumber(c.daily_kwh, 2) +
        " 度 · 平均 " +
        fmtMoney(c.tariff && c.tariff.plan_average !== undefined ? c.tariff.plan_average : c.electricity_price, 2) +
        " / 度</span><b>" +
        fmtMoney(c.daily_electricity_cost) +
        "</b></div></div>"
      );
    }
    return (
      '<div class="tariff-block"><div class="tariff-head">电费单价<span>' +
      (c.tariff_enabled ? "固定单价覆盖峰谷" : "未启用峰谷") +
      "</span></div>" +
      '<div class="tariff-row"><span class="tariff-label">固定</span><span>' +
      fmtNumber(c.daily_kwh, 2) +
      " 度 × " +
      fmtMoney(c.electricity_price, 2) +
      " / 度</span><b>" +
      fmtMoney(c.daily_electricity_cost) +
      "</b></div></div>"
    );
  }

  function renderDetail(item) {
    document.title = item.name + " · 日摊";
    var c = item.calc;
    var ratio = Math.min(1, c.payback_ratio);
    var series = state.detailSeries[item.id] || [];
    var circumference = 2 * Math.PI * 82;
    var dash = (circumference * ratio).toFixed(2);
    var totalDaily = c.daily_total_cost || 0;
    var depShare = totalDaily ? c.daily_depreciation / totalDaily : 0;
    var elecShare = totalDaily ? c.daily_electricity_cost / totalDaily : 0;
    var otherShare = totalDaily ? c.other_daily_cost / totalDaily : 0;

    var paidBase = c.payback_mode === "saving" || c.depreciable <= 0 ? num(item.price) : num(c.depreciable);
    var statusLine =
      c.status === "upcoming"
        ? "还没到购买日"
        : c.days_overdue > 0
        ? "已超过预计寿命 " + c.days_overdue + " 天"
        : "还剩 " + c.days_remaining + " 天到预计寿命";

    var formulaRows =
      '<div class="formula-row"><span>可折旧金额</span><code>' +
      fmtMoney(item.price, 0) +
      " − " +
      fmtMoney(item.residual, 0) +
      " = " +
      fmtMoney(c.depreciable, 0) +
      "</code></div>" +
      '<div class="formula-row"><span>日均折旧</span><code>' +
      fmtMoney(c.depreciable, 0) +
      " ÷ " +
      c.days_expected +
      " 天 = " +
      fmtMoney(c.daily_depreciation) +
      "</code></div>" +
      (c.electricity_enabled
        ? '<div class="formula-row"><span>日电费</span><code>' +
          (c.tariff_mode === "tou-window"
            ? "峰谷运行 " +
              fmtMoney(c.tariff ? c.tariff.run_cost : 0) +
              " + 待机 " +
              fmtMoney(c.tariff ? c.tariff.standby_cost : 0) +
              " = " +
              fmtMoney(c.daily_electricity_cost)
            : c.tariff_mode === "tou-average"
            ? fmtNumber(c.daily_kwh, 2) +
              " 度 × 平均 " +
              fmtMoney(c.electricity_price, 2) +
              " = " +
              fmtMoney(c.daily_electricity_cost)
            : item.electricity.power_w +
              "W × " +
              item.electricity.hours_per_day +
              "h × " +
              item.electricity.days_per_week +
              "天 ÷ 7 ÷ 1000 × " +
              fmtMoney(c.electricity_price, 2) +
              " = " +
              fmtMoney(c.daily_electricity_cost)) +
          "</code></div>"
        : "") +
      '<div class="formula-row"><span>日均总成本</span><code>' +
      fmtMoney(c.daily_depreciation) +
      " + " +
      fmtMoney(c.daily_electricity_cost) +
      " + " +
      fmtMoney(c.other_daily_cost) +
      " = " +
      fmtMoney(c.daily_total_cost) +
      "</code></div>" +
      '<div class="formula-row"><span>已回本</span><code>' +
      (c.payback_mode === "saving"
        ? "(" + fmtMoney(c.alt_daily_cost) + " − " + fmtMoney(c.daily_running_cost) + ") × " + c.days_owned + " 天 = " + fmtMoney(c.paid_back_amount)
        : fmtMoney(c.daily_depreciation) + " × " + c.days_owned + " 天 = " + fmtMoney(c.paid_back_amount)) +
      "</code></div>";

    var html =
      '<div class="page"><a class="back" href="#/items">' +
      icon("back") +
      " 返回清单</a>" +
      '<div class="detail-head"><div class="detail-title"><span class="icon-chip">' +
      categoryIcon(item.category) +
      "</span><div><h1>" +
      esc(item.name) +
      '</h1><div class="card-cat">' +
      esc(categoryLabel(item.category)) +
      (item.subcategory ? " · " + esc(item.subcategory) : "") +
      " · 购于 " +
      fmtDate(item.purchase_date) +
      " · 预计用 " +
      item.life_value +
      (Calc.LIFE_UNITS[item.life_unit] || "天") +
      "</div></div></div>" +
      '<div class="detail-actions">' +
      '<a class="btn" href="#/item/' +
      esc(item.id) +
      '/edit">' +
      icon("edit") +
      " 编辑</a>" +
      '<button class="btn" data-action="archive" data-id="' +
      esc(item.id) +
      '" data-archived="' +
      (item.archived ? "1" : "0") +
      '">' +
      icon("archive") +
      (item.archived ? " 移出归档" : " 归档") +
      "</button>" +
      '<button class="btn btn-danger-outline" data-action="delete" data-id="' +
      esc(item.id) +
      '">' +
      icon("trash") +
      " 删除</button>" +
      "</div></div>" +
      '<div class="detail-grid">' +
      '<section class="panel ring-card">' +
      '<div class="ring" role="img" aria-label="已回本 ' +
      fmtPct(ratio) +
      '"><svg viewBox="0 0 190 190"><defs><linearGradient id="ringGradient" x1="0" y1="0" x2="1" y2="1"><stop offset="0%" stop-color="var(--accent)"/><stop offset="100%" stop-color="var(--good)"/></linearGradient></defs>' +
      '<circle class="ring-track" cx="95" cy="95" r="82"/>' +
      '<circle class="ring-fill" cx="95" cy="95" r="82" stroke-dasharray="' +
      dash +
      " " +
      circumference +
      '"/></svg>' +
      '<div class="ring-center"><b>' +
      fmtPct(ratio, 0).replace("%", "") +
      "<small>%</small></b><span>已回本</span></div></div>" +
      '<div class="ring-sub"><b>' +
      fmtMoney(c.paid_back_amount, 0) +
      "</b> / " +
      fmtMoney(paidBase, 0) +
      " · " +
      (c.payback_mode === "saving" ? "替代节省口径" : "使用进度口径（按可折旧额）") +
      "</div>" +
      '<div class="ring-sub" style="font-size:12px;color:var(--faint)">' +
      statusLine +
      "</div>" +
      "</section>" +
      '<div><div class="metric-grid">' +
      '<div class="metric"><div class="metric-label">日均总成本</div><div class="metric-value">' +
      fmtMoney(c.daily_total_cost) +
      '</div><div class="metric-hint">本月约 ' +
      fmtMoney(c.monthly_total_cost, 0) +
      "</div></div>" +
      '<div class="metric"><div class="metric-label">日均折旧</div><div class="metric-value">' +
      fmtMoney(c.daily_depreciation) +
      '</div><div class="metric-hint">已摊 ' +
      fmtMoney(c.accrued_depreciation, 0) +
      "</div></div>" +
      '<div class="metric"><div class="metric-label">日电费</div><div class="metric-value">' +
      fmtMoney(c.daily_electricity_cost) +
      '</div><div class="metric-hint">' +
      (c.electricity_enabled
        ? fmtNumber(c.daily_kwh, 2) +
          " 度 / 天 · " +
          tariffModeLabel(c.tariff_mode) +
          (c.electricity_start_time ? " " + esc(c.electricity_start_time) + " 起" : "") +
          " · " +
          fmtMoney(c.yearly_electricity_cost, 0) +
          " / 年"
        : "未开启") +
      "</div></div>" +
      '<div class="metric"><div class="metric-label">账面剩余</div><div class="metric-value">' +
      fmtMoney(c.book_value, 0) +
      '</div><div class="metric-hint">已用 ' +
      c.days_owned +
      " 天</div></div>" +
      "</div>" +
      '<div class="facts">' +
      (c.payback_mode === "usage"
        ? '<div class="fact"><div class="fact-label">预计回本日</div><div class="fact-value">' +
          fmtDate(c.end_date) +
          "</div></div>" +
          '<div class="fact"><div class="fact-label">已用天数</div><div class="fact-value">' +
          c.days_owned +
          " / " +
          c.days_expected +
          " <small>天</small></div></div>"
        : '<div class="fact"><div class="fact-label">预计回本日</div><div class="fact-value">' +
          (c.payback_date ? fmtDate(c.payback_date) : "不会回本") +
          (c.payback_days_left && c.payback_ratio < 1 ? ' <small>' + c.payback_days_left + " 天</small>" : "") +
          "</div></div>" +
          '<div class="fact"><div class="fact-label">预计寿命终点</div><div class="fact-value">' +
          fmtDate(c.end_date) +
          "</div></div>") +
      '<div class="fact"><div class="fact-label">累计花费</div><div class="fact-value">' +
      fmtMoney(c.accrued_total_cost, 0) +
      "</div></div>" +
      '<div class="fact"><div class="fact-label">全生命周期成本</div><div class="fact-value">' +
      fmtMoney(c.lifetime_total_cost, 0) +
      "</div></div>" +
      "</div></div></div>" +
      '<section class="panel chart-card"><div class="panel-head chart-head"><div><h2 class="panel-title">累计花费曲线</h2><p class="panel-sub">今天之后是预测；斜率就是每天的成本</p></div>' +
      '<div class="chart-legend"><span><i style="background:var(--accent)"></i>累计花费</span><span><i style="background:var(--good);border-top:1px dashed var(--good);height:0"></i>预计回本</span></div></div>' +
      '<div class="panel-body">' +
      (series.length ? chartMarkup(series, item) : '<p class="chart-note">暂无曲线数据</p>') +
      "</div></section>" +
      '<div class="grid-2">' +
      '<section class="panel"><div class="panel-head"><div><h2 class="panel-title">成本构成</h2><p class="panel-sub">每天 ' +
      fmtMoney(c.daily_total_cost) +
      " 的去向</p></div></div><div class=\"panel-body\">" +
      '<div class="comp-bar"><div class="comp-seg dep" style="width:' +
      (depShare * 100).toFixed(1) +
      '%"></div><div class="comp-seg elec" style="width:' +
      (elecShare * 100).toFixed(1) +
      '%"></div><div class="comp-seg other" style="width:' +
      (otherShare * 100).toFixed(1) +
      '%"></div></div>' +
      '<div class="legend">' +
      '<span class="legend-item"><i class="dot dep"></i>折旧 <b>' +
      fmtMoney(c.daily_depreciation) +
      "</b></span>" +
      '<span class="legend-item"><i class="dot elec"></i>电费 <b>' +
      fmtMoney(c.daily_electricity_cost) +
      "</b></span>" +
      '<span class="legend-item"><i class="dot other"></i>耗材 <b>' +
      fmtMoney(c.other_daily_cost) +
      "</b></span></div>" +
      tariffBreakdownHtml(c, item) +
      '<div class="formula" style="margin-top:14px">' +
      '<div class="formula-row"><span>使用进度</span><code>' +
      c.days_owned +
      " / " +
      c.days_expected +
      " 天（" +
      fmtPct(c.usage_ratio) +
      "）</code></div>" +
      '<div class="formula-row"><span>剩余价值</span><code>' +
      fmtMoney(c.book_value, 0) +
      "（含残值 " +
      fmtMoney(item.residual, 0) +
      "）</code></div>" +
      (c.payback_mode === "saving"
        ? '<div class="formula-row"><span>每天净省</span><code>' +
          fmtMoney(c.alt_daily_cost) +
          " − " +
          fmtMoney(c.daily_running_cost) +
          " = " +
          fmtMoney(c.net_daily_saving) +
          "</code></div>"
        : "") +
      "</div></div></section>" +
      '<section class="panel"><div class="panel-head"><div><h2 class="panel-title">这笔账怎么来的</h2><p class="panel-sub">所有数字都可以复核</p></div></div>' +
      '<div class="panel-body"><div class="formula">' +
      formulaRows +
      "</div>" +
      (item.note ? '<div class="note-block">' + esc(item.note) + "</div>" : "") +
      "</div></section></div></div>";

    $("#main").innerHTML = html;
    bindChart(series);
  }

  function chartMarkup(series, item) {
    var W = 680;
    var H = 240;
    var pad = { l: 56, r: 18, t: 18, b: 30 };
    var innerW = W - pad.l - pad.r;
    var innerH = H - pad.t - pad.b;
    var last = series[series.length - 1];
    var maxDay = Math.max(1, last.day);
    var ticks = 4;

    function niceStep(value, count) {
      var rough = value / count;
      var mag = Math.pow(10, Math.floor(Math.log(rough) / Math.LN10));
      var norm = rough / mag;
      var factor = norm <= 1 ? 1 : norm <= 2 ? 2 : norm <= 2.5 ? 2.5 : norm <= 3 ? 3 : norm <= 4 ? 4 : norm <= 5 ? 5 : 10;
      return factor * mag;
    }

    var step = niceStep(Math.max(1, last.accrued), ticks);
    while (step * ticks < last.accrued) step *= 2;
    var maxY = step * ticks;

    function x(day) {
      return pad.l + (day / maxDay) * innerW;
    }
    function y(value) {
      return pad.t + innerH - (value / maxY) * innerH;
    }

    function pathOf(list) {
      return list
        .map(function (p, i) {
          return (i ? "L" : "M") + x(p.day).toFixed(1) + " " + y(p.accrued).toFixed(1);
        })
        .join(" ");
    }

    var solid = series.filter(function (p) {
      return !p.is_future;
    });
    var future = series.filter(function (p) {
      return p.is_future;
    });
    if (solid.length && future.length) {
      future = [solid[solid.length - 1]].concat(future);
    }
    var line = solid.length ? pathOf(solid) : "";
    var futureLine = future.length > 1 ? pathOf(future) : "";
    var area = "";
    if (solid.length) {
      area =
        line +
        " L" + x(solid[solid.length - 1].day).toFixed(1) + " " + (pad.t + innerH) +
        " L" + x(solid[0].day).toFixed(1) + " " + (pad.t + innerH) + " Z";
    }

    var todayPoint = series.filter(function (p) {
      return p.is_today;
    })[0];
    var todayBand = todayPoint && todayPoint.day > 1
      ? '<rect x="' + pad.l + '" y="' + pad.t + '" width="' + (x(todayPoint.day) - pad.l).toFixed(1) +
        '" height="' + innerH + '" fill="var(--surface-2)" opacity="0.6"/>'
      : "";

    var grid = "";
    for (var g = 0; g <= ticks; g += 1) {
      var value = (maxY / ticks) * g;
      var gy = y(value);
      grid +=
        '<line class="grid-line" x1="' +
        pad.l +
        '" y1="' +
        gy.toFixed(1) +
        '" x2="' +
        (W - pad.r) +
        '" y2="' +
        gy.toFixed(1) +
        '"/>' +
        '<text x="' +
        (pad.l - 8) +
        '" y="' +
        (gy + 3.5).toFixed(1) +
        '" text-anchor="end">¥' +
        fmtCompact(value) +
        "</text>";
    }

    var xLabels = "";
    var longSpan = maxDay > 400;
    [0, 0.25, 0.5, 0.75, 1].forEach(function (frac) {
      var day = Math.round(maxDay * frac) || 1;
      var point = series.reduce(function (best, p) {
        return Math.abs(p.day - day) < Math.abs(best.day - day) ? p : best;
      }, series[0]);
      var label = point.date || "";
      label = longSpan ? label.slice(0, 4) : label.slice(5).replace("-", "/");
      xLabels +=
        '<text x="' +
        x(point.day).toFixed(1) +
        '" y="' +
        (H - 8) +
        '" text-anchor="middle">' +
        label +
        "</text>";
    });

    var markers = "";
    series.forEach(function (p) {
      if (p.is_today) {
        markers +=
          '<line class="marker-line today" x1="' +
          x(p.day).toFixed(1) +
          '" y1="' +
          pad.t +
          '" x2="' +
          x(p.day).toFixed(1) +
          '" y2="' +
          (pad.t + innerH) +
          '"/>' +
          '<text class="marker-label today" x="' +
          (x(p.day) + 5).toFixed(1) +
          '" y="' +
          (pad.t + 10) +
          '">今天</text>';
      }
      if (p.is_payback) {
        markers +=
          '<line class="marker-line" x1="' +
          x(p.day).toFixed(1) +
          '" y1="' +
          pad.t +
          '" x2="' +
          x(p.day).toFixed(1) +
          '" y2="' +
          (pad.t + innerH) +
          '"/>' +
          '<text class="marker-label" x="' +
          Math.min(x(p.day) + 5, W - 60).toFixed(1) +
          '" y="' +
          (pad.t + 24) +
          '">回本</text>';
      }
    });

    return (
      '<div class="chart-wrap">' +
      '<svg class="chart-svg" viewBox="0 0 ' +
      W +
      " " +
      H +
      '" role="img" aria-label="累计花费随使用天数变化">' +
      todayBand +
      "<defs><linearGradient id=\"areaGradient\" x1=\"0\" y1=\"0\" x2=\"0\" y2=\"1\"><stop offset=\"0%\" stop-color=\"var(--accent)\" stop-opacity=\"0.22\"/><stop offset=\"100%\" stop-color=\"var(--accent)\" stop-opacity=\"0\"/></linearGradient></defs>" +
      grid +
      (area ? '<path class="series-area" d="' + area + '"/>' : "") +
      (line ? '<path class="series-line" d="' + line + '"/>' : "") +
      (futureLine ? '<path class="series-line" d="' + futureLine + '" stroke-dasharray="5 5" opacity="0.5"/>' : "") +
      '<line class="axis-line" x1="' +
      pad.l +
      '" y1="' +
      (pad.t + innerH) +
      '" x2="' +
      (W - pad.r) +
      '" y2="' +
      (pad.t + innerH) +
      '"/>' +
      markers +
      xLabels +
      "</svg>" +
      '<div class="chart-tip" id="chart-tip"></div>' +
      '<p class="chart-note">按当前日均 ' +
      fmtMoney(item.calc.daily_total_cost) +
      " 计算；到预计寿命终点累计约 " +
      fmtMoney(item.calc.lifetime_total_cost, 0) +
      "（含购入价）。</p>" +
      "</div>"
    );
  }

  function bindChart(series) {
    var svg = $(".chart-svg");
    var tip = $("#chart-tip");
    if (!svg || !tip || !series.length) return;
    var W = 680;
    var H = 240;
    var pad = { l: 56, r: 18, t: 18, b: 30 };
    var innerW = W - pad.l - pad.r;
    var last = series[series.length - 1];
    var maxDay = Math.max(1, last.day);

    function show(event) {
      var rect = svg.getBoundingClientRect();
      var ratioX = (event.clientX - rect.left) / rect.width;
      var day = Math.round((ratioX * W - pad.l) / innerW * maxDay);
      var nearest = series[0];
      series.forEach(function (p) {
        if (Math.abs(p.day - day) < Math.abs(nearest.day - day)) nearest = p;
      });
      var left = ((pad.l + (nearest.day / maxDay) * innerW) / W) * rect.width;
      var wrapRect = svg.parentNode.getBoundingClientRect();
      tip.innerHTML =
        (nearest.is_future ? "预计 " : "") +
        nearest.date +
        "<br>累计 ¥" +
        fmtNumber(nearest.accrued) +
        " · 日均 ¥" +
        fmtNumber(nearest.average);
      tip.style.left = Math.max(60, Math.min(rect.width - 60, left)) + "px";
      tip.style.top = Math.max(28, event.clientY - wrapRect.top) + "px";
      tip.classList.add("is-visible");
    }

    svg.addEventListener("pointermove", show);
    svg.addEventListener("pointerleave", function () {
      tip.classList.remove("is-visible");
    });
  }

  // ---------------------------------------------------------------- 表单
  function fieldDefaults() {
    return {
      name: "",
      category: "digital",
      subcategory: "",
      purchase_date: state.meta ? state.meta.today : "",
      price: "",
      residual: "",
      life_value: 3,
      life_unit: "year",
      payback_mode: state.settings ? state.settings.payback_mode : "usage",
      alt_daily_cost: "",
      other_daily_cost: "",
      note: "",
      electricity: {
        enabled: false,
        power_w: "",
        hours_per_day: "",
        days_per_week: 7,
        standby_w: "",
        price: null,
        start_time: null,
      },
    };
  }

  function itemToForm(item) {
    return {
      name: item.name,
      category: item.category,
      subcategory: item.subcategory || "",
      purchase_date: item.purchase_date,
      price: item.price,
      residual: item.residual,
      life_value: item.life_value,
      life_unit: item.life_unit,
      payback_mode: item.payback_mode,
      alt_daily_cost: item.alt_daily_cost,
      other_daily_cost: item.other_daily_cost,
      note: item.note,
      electricity: Object.assign({}, item.electricity),
    };
  }

  function dateToISO(value) {
    return (
      String(value.getFullYear()).padStart(4, "0") +
      "-" +
      String(value.getMonth() + 1).padStart(2, "0") +
      "-" +
      String(value.getDate()).padStart(2, "0")
    );
  }

  function renderDatePopover() {
    var popover = $("#date-popover");
    if (!popover) return;
    var view = state.dateView || (function () {
      var selected = parseISO($("#f-purchase") ? $("#f-purchase").value : "") || parseISO(state.meta ? state.meta.today : "") || new Date();
      return { year: selected.getFullYear(), month: selected.getMonth() };
    })();
    state.dateView = view;
    var year = view.year;
    var month = view.month;
    var selected = $("#f-purchase") ? $("#f-purchase").value : "";
    var today = state.meta ? state.meta.today : dateToISO(new Date());
    var first = new Date(year, month, 1);
    var startOffset = (first.getDay() + 6) % 7; // 周一开头
    var cells = [];
    for (var index = 0; index < 42; index += 1) {
      var day = new Date(year, month, 1 - startOffset + index);
      var iso = dateToISO(day);
      var classes = ["date-day"];
      if (day.getMonth() !== month) classes.push("is-outside");
      if (iso === today) classes.push("is-today");
      if (iso === selected) classes.push("is-selected");
      cells.push(
        '<button type="button" class="' +
          classes.join(" ") +
          '" data-date="' +
          iso +
          '" aria-label="' +
          fmtDate(iso, "long") +
          '"' +
          (iso === today ? ' aria-current="date"' : "") +
          ">" +
          day.getDate() +
          "</button>"
      );
    }
    popover.innerHTML =
      '<div class="date-head">' +
      '<div class="date-nav-group"><button type="button" class="date-nav" data-date-nav="-12" aria-label="上一年">«</button>' +
      '<button type="button" class="date-nav" data-date-nav="-1" aria-label="上个月">‹</button></div>' +
      '<span class="date-title">' +
      year +
      " 年 " +
      (month + 1) +
      " 月</span>" +
      '<div class="date-nav-group"><button type="button" class="date-nav" data-date-nav="1" aria-label="下个月">›</button>' +
      '<button type="button" class="date-nav" data-date-nav="12" aria-label="下一年">»</button></div></div>' +
      '<div class="date-week"><span>一</span><span>二</span><span>三</span><span>四</span><span>五</span><span>六</span><span>日</span></div>' +
      '<div class="date-grid">' +
      cells.join("") +
      "</div>" +
      '<div class="date-foot"><button type="button" class="btn btn-sm btn-ghost" data-date-today>今天</button>' +
      '<span class="hint">' +
      (selected ? "已选 " + fmtDate(selected, "long") : "请选择日期") +
      "</span></div>";
  }

  function openDatePicker() {
    var trigger = $("#f-purchase-trigger");
    var popover = $("#date-popover");
    if (!trigger || !popover) return;
    var selected = parseISO($("#f-purchase").value) || parseISO(state.meta ? state.meta.today : "") || new Date();
    state.dateView = { year: selected.getFullYear(), month: selected.getMonth() };
    renderDatePopover();
    popover.hidden = false;
    positionDatePopover();
    trigger.setAttribute("aria-expanded", "true");
    var focusTarget = popover.querySelector(".date-day.is-selected") || popover.querySelector(".date-day.is-today") || popover.querySelector(".date-day");
    if (focusTarget) focusTarget.focus();
  }

  function positionDatePopover() {
    var popover = $("#date-popover");
    var trigger = $("#f-purchase-trigger");
    if (!popover || !trigger || popover.hidden) return;
    popover.classList.remove("drop-up");
    var rect = trigger.getBoundingClientRect();
    var height = popover.offsetHeight;
    if (rect.bottom + 8 + height > window.innerHeight - 8 && rect.top - 8 - height > 8) {
      popover.classList.add("drop-up");
    }
  }

  function closeDatePicker() {
    var trigger = $("#f-purchase-trigger");
    var popover = $("#date-popover");
    if (popover) popover.hidden = true;
    if (trigger) trigger.setAttribute("aria-expanded", "false");
  }

  function selectDate(iso) {
    var input = $("#f-purchase");
    var label = $("#f-purchase-label");
    if (!input || !iso) return;
    input.value = iso;
    if (label) label.textContent = fmtDate(iso, "long");
    state.formDirty = true;
    closeDatePicker();
    updatePreview();
  }

  function renderForm(item) {
    var data = item ? itemToForm(item) : fieldDefaults();
    state.formCategory = data.category;
    state.formMode = data.payback_mode;
    state.formDirty = false;
    var editing = !!item;
    var elec = data.electricity || {};

    var html =
      '<div class="page"><a class="back" href="' +
      (editing ? "#/item/" + esc(item.id) : "#/items") +
      '">' +
      icon("back") +
      " " +
      (editing ? "返回详情" : "返回清单") +
      "</a>" +
      '<div class="page-head"><div><div class="eyebrow">' +
      (editing ? "Edit" : "New entry") +
      '</div><h1 class="page-title">' +
      (editing ? "编辑物品" : "记一笔") +
      '</h1><p class="page-sub">输入购买时间、价格和预计使用时长，旁边会实时算出日均成本与回本进度。</p></div></div>' +
      '<form class="form-layout" id="item-form" novalidate>' +
      '<div class="form-main">' +
      '<section class="section"><div class="section-title"><h2>基本信息</h2><p>先说是件什么东西</p></div>' +
      '<div class="field" data-field="name"><label class="label" for="f-name">名称</label>' +
      '<input class="input" id="f-name" name="name" maxlength="80" placeholder="例如：MacBook Air M3" autocomplete="off" value="' +
      esc(data.name) +
      '"><div class="error" data-error="name"></div></div>' +
      '<div class="field"><span class="label">分类</span><div class="cat-picker" id="cat-picker">' +
      (state.meta.categories || [])
        .map(function (cat) {
          return (
            '<button type="button" class="cat-option ' +
            (cat.key === state.formCategory ? "is-active" : "") +
            '" data-cat="' +
            esc(cat.key) +
            '">' +
            icon(cat.icon || cat.key) +
            esc(cat.label) +
            "</button>"
          );
        })
        .join("") +
      "</div></div>" +
      '<div class="field" data-field="subcategory"><label class="label" for="f-subcat">二级标签 <span class="opt">选填</span></label>' +
      '<div class="tag-select" id="subcat-select">' +
      '<input class="input" id="f-subcat" maxlength="24" autocomplete="off" role="combobox" aria-autocomplete="list" aria-expanded="false" aria-controls="subcat-options" placeholder="例如：电脑 / 空调 / 咖啡机" value="' +
      esc(data.subcategory) +
      '">' +
      '<div class="tag-options" id="subcat-options" role="listbox" aria-label="二级标签建议" hidden></div>' +
      "</div>" +
      '<div class="hint">在一级标签下再细分一层；没有的标签直接输入，保存后会自动加入标签库。</div><div class="error" data-error="subcategory"></div></div>' +
      '<div class="field-row"><div class="field" data-field="purchase_date"><label class="label" for="f-purchase-trigger">购买日期</label>' +
      '<div class="date-field" id="date-field">' +
      '<button type="button" class="input date-trigger" id="f-purchase-trigger" aria-haspopup="dialog" aria-expanded="false">' +
      '<span id="f-purchase-label">' +
      fmtDate(data.purchase_date, "long") +
      "</span>" +
      icon("calendar") +
      "</button>" +
      '<input type="hidden" id="f-purchase" name="purchase_date" value="' +
      esc(data.purchase_date) +
      '">' +
      '<div class="date-popover" id="date-popover" role="dialog" aria-modal="false" aria-label="选择购买日期" hidden></div>' +
      "</div>" +
      '<div class="error" data-error="purchase_date"></div></div>' +
      '<div class="field" data-field="price"><label class="label" for="f-price">购买价格</label>' +
      '<div class="input-group"><input class="input" id="f-price" name="price" type="number" min="0" step="0.01" inputmode="decimal" placeholder="0.00" value="' +
      esc(data.price) +
      '"><span class="suffix">元</span></div><div class="error" data-error="price"></div></div></div>' +
      '<div class="field-row"><div class="field" data-field="residual"><label class="label" for="f-residual">预计残值 <span class="opt">选填</span></label>' +
      '<div class="input-group"><input class="input" id="f-residual" name="residual" type="number" min="0" step="0.01" inputmode="decimal" placeholder="0" value="' +
      esc(data.residual) +
      '"><span class="suffix">元</span></div><div class="hint">用完后还能卖 / 抵多少钱，没有就填 0。</div><div class="error" data-error="residual"></div></div>' +
      '<div class="field" data-field="other_daily_cost"><label class="label" for="f-other">日均耗材 / 维护 <span class="opt">选填</span></label>' +
      '<div class="input-group"><input class="input" id="f-other" name="other_daily_cost" type="number" min="0" step="0.01" inputmode="decimal" placeholder="0" value="' +
      esc(data.other_daily_cost) +
      '"><span class="suffix">元 / 天</span></div><div class="hint">滤芯、刷头、保养、订阅等摊到每天。</div><div class="error" data-error="other_daily_cost"></div></div></div>' +
      "</section>" +
      '<section class="section"><div class="section-title"><h2>预计使用时长</h2><p>决定折旧速度</p></div>' +
      '<div class="field-row"><div class="field" data-field="life_value"><label class="label" for="f-life">打算用多久</label>' +
      '<input class="input" id="f-life" name="life_value" type="number" min="0.1" step="0.1" inputmode="decimal" value="' +
      esc(data.life_value) +
      '"><div class="error" data-error="life_value"></div></div>' +
      '<div class="field"><label class="label" for="f-life-unit">单位</label>' +
      '<select class="select" id="f-life-unit" style="width:100%;padding:9px 34px 9px 13px;border-radius:10px">' +
      '<option value="year"' +
      (data.life_unit === "year" ? " selected" : "") +
      ">年</option>" +
      '<option value="month"' +
      (data.life_unit === "month" ? " selected" : "") +
      ">个月</option>" +
      '<option value="day"' +
      (data.life_unit === "day" ? " selected" : "") +
      ">天</option></select></div></div>" +
      '<div class="presets">' +
      [1, 2, 3, 5, 8, 10]
        .map(function (year) {
          return '<button type="button" class="preset" data-years="' + year + '">' + year + " 年</button>";
        })
        .join("") +
      "</div></section>" +
      '<section class="section"><div class="section-title"><h2>电费</h2><p>电器才需要填</p></div>' +
      '<label class="switch" style="margin-bottom:14px"><input type="checkbox" id="f-elec" ' +
      (elec.enabled ? "checked" : "") +
      '><span class="switch-track"></span><span>这是电器，计算电费<span class="switch-sub">按额定功率与使用时长估算</span></span></label>' +
      '<div id="elec-fields" style="display:' +
      (elec.enabled ? "block" : "none") +
      '">' +
      '<div class="field-row three">' +
      '<div class="field" data-field="power_w"><label class="label" for="f-power">运行功率</label><div class="input-group"><input class="input" id="f-power" type="number" min="0" step="1" inputmode="decimal" placeholder="1200" value="' +
      esc(elec.power_w) +
      '"><span class="suffix">W</span></div><div class="error" data-error="power_w"></div></div>' +
      '<div class="field" data-field="hours_per_day"><label class="label" for="f-hours">每天用</label><div class="input-group"><input class="input" id="f-hours" type="number" min="0" max="24" step="0.1" inputmode="decimal" placeholder="2" value="' +
      esc(elec.hours_per_day) +
      '"><span class="suffix">小时</span></div><div class="error" data-error="hours_per_day"></div></div>' +
      '<div class="field" data-field="days_per_week"><label class="label" for="f-days">每周用</label><div class="input-group"><input class="input" id="f-days" type="number" min="0" max="7" step="0.5" inputmode="decimal" placeholder="7" value="' +
      esc(elec.days_per_week) +
      '"><span class="suffix">天</span></div><div class="error" data-error="days_per_week"></div></div>' +
      "</div>" +
      '<div class="field-row three">' +
      '<div class="field" data-field="standby_w"><label class="label" for="f-standby">待机功率</label><div class="input-group"><input class="input" id="f-standby" type="number" min="0" step="0.1" inputmode="decimal" placeholder="0" value="' +
      esc(elec.standby_w) +
      '"><span class="suffix">W</span></div><div class="error" data-error="standby_w"></div></div>' +
      '<div class="field" data-field="start_time"><label class="label" for="f-elec-start">开始使用时间 <span class="opt">选填</span></label>' +
      '<input class="input" type="time" id="f-elec-start" value="' +
      esc(elec.start_time || "") +
      '"><div class="error" data-error="start_time"></div></div>' +
      '<div class="field" data-field="electricity_price"><label class="label" for="f-elec-price">固定电价 <span class="opt">覆盖峰谷</span></label><div class="input-group"><input class="input" id="f-elec-price" type="number" min="0" step="0.01" inputmode="decimal" placeholder="留空跟峰谷" value="' +
      (elec.price === null || elec.price === undefined ? "" : esc(elec.price)) +
      '"><span class="suffix">元 / 度</span></div><div class="error" data-error="electricity_price"></div></div>' +
      "</div>" +
      '<p class="hint" id="elec-hint">填完功率后显示每天耗电</p>' +
      '<p class="hint" id="tariff-hint">' +
      (state.settings && state.settings.tariff && state.settings.tariff.enabled
        ? "当前启用峰谷电价：填写开始时间后按时段计费；不填则按全天平均电价。填写固定电价可覆盖峰谷方案。"
        : "当前使用固定电价；可在「设置 → 峰谷电价」启用分时计费。") +
      "</p>" +
      '<p class="hint">不确定功率？看电器铭牌或说明书上的「额定功率 / 输入功率」。空调、冰箱这类变频电器按平均功率估即可。</p>' +
      "</div></section>" +
      '<section class="section"><div class="section-title"><h2>回本方式</h2><p>决定「已回本」怎么算</p></div>' +
      '<div class="segmented" id="mode-segmented" role="group" aria-label="回本方式">' +
      '<button type="button" class="segment ' +
      (state.formMode === "usage" ? "is-active" : "") +
      '" data-mode="usage">使用进度</button>' +
      '<button type="button" class="segment ' +
      (state.formMode === "saving" ? "is-active" : "") +
      '" data-mode="saving">替代节省</button>' +
      "</div>" +
      '<p class="hint" id="mode-hint" style="margin-top:8px">' +
      (state.formMode === "saving"
        ? "填一个「如果不买它，每天要花多少钱」的替代方案，累计省下的钱超过购买价就算回本。"
        : "用到预计寿命的一半，就算回本 50%；到寿命终点就是 100%。") +
      "</p>" +
      '<div class="field" id="alt-field" style="margin-top:14px;display:' +
      (state.formMode === "saving" ? "flex" : "none") +
      '" data-field="alt_daily_cost"><label class="label" for="f-alt">替代方案日成本</label>' +
      '<div class="input-group"><input class="input" id="f-alt" type="number" min="0" step="0.01" inputmode="decimal" placeholder="例如每天外卖咖啡 24" value="' +
      esc(data.alt_daily_cost) +
      '"><span class="suffix">元 / 天</span></div>' +
      '<div class="hint">比如每天打车 30 元、每天外卖咖啡 24 元、每天健身房单次 40 元。</div><div class="error" data-error="alt_daily_cost"></div></div>' +
      "</section>" +
      '<section class="section"><div class="section-title"><h2>备注</h2><p>选填</p></div>' +
      '<div class="field" data-field="note"><textarea class="textarea" id="f-note" maxlength="500" placeholder="为什么买它、在哪儿买的、有什么故事…">' +
      esc(data.note) +
      '</textarea><div class="error" data-error="note"></div></div></section>' +
      '<div class="form-actions"><button type="button" class="btn" data-action="cancel-form">取消</button>' +
      '<button type="submit" class="btn btn-primary" id="save-button">' +
      (editing ? "保存修改" : "记下来") +
      "</button></div>" +
      "</div>" +
      '<aside class="form-side"><div class="preview" id="preview">' +
      '<div class="preview-kicker">实时估算</div>' +
      '<div class="preview-number"><strong id="preview-total">—</strong><span id="preview-unit">元 / 天</span></div>' +
      '<div class="preview-sub" id="preview-sub">填好价格和时长就能看到</div>' +
      '<div class="preview-row"><span>日均折旧</span><b id="preview-dep">—</b></div>' +
      '<div class="preview-row"><span>日电费</span><b id="preview-elec">—</b></div>' +
      '<div class="preview-row"><span>已回本</span><b id="preview-paid">—</b></div>' +
      '<div class="preview-row"><span>预计回本日</span><b id="preview-date">—</b></div>' +
      '<div class="preview-bar"><span id="preview-bar" style="width:0%"></span></div>' +
      '<div class="preview-row" style="border-top:none;padding-top:0"><span>回本进度</span><b id="preview-pct">—</b></div>' +
      '<p class="preview-note">保存后以服务端计算为准。所有数据只保存在这台 NAS 上。</p>' +
      "</div></aside>" +
      "</form></div>";

    $("#main").innerHTML = html;
    bindForm(editing ? item : null);
    updatePreview();
  }

  function readForm() {
    function value(id) {
      var el = $("#" + id);
      return el ? el.value : "";
    }
    return {
      name: value("f-name"),
      category: state.formCategory,
      subcategory: value("f-subcat"),
      purchase_date: value("f-purchase"),
      price: value("f-price"),
      residual: value("f-residual") || 0,
      life_value: value("f-life") || 0,
      life_unit: value("f-life-unit") || "year",
      payback_mode: state.formMode,
      alt_daily_cost: value("f-alt") || 0,
      other_daily_cost: value("f-other") || 0,
      note: value("f-note"),
      electricity: {
        enabled: !!($("#f-elec") && $("#f-elec").checked),
        power_w: value("f-power") || 0,
        hours_per_day: value("f-hours") || 0,
        days_per_week: value("f-days") === "" ? 7 : value("f-days"),
        standby_w: value("f-standby") || 0,
        price: value("f-elec-price") === "" ? null : value("f-elec-price"),
        start_time: value("f-elec-start") || null,
      },
    };
  }

  function updatePreview() {
    var totalEl = $("#preview-total");
    if (!totalEl) return;
    var raw = readForm();
    var fake = Calc.computeItem(raw, state.meta ? state.meta.today : null, {
      electricity_price: state.settings ? state.settings.electricity_price : 0.6,
      payback_mode: raw.payback_mode,
      tariff: state.settings ? state.settings.tariff : null,
    });
    var c = fake.calc;
    var hasPrice = Number(raw.price) > 0;
    totalEl.textContent = hasPrice ? fmtNumber(c.daily_total_cost) : "待填写";
    totalEl.parentNode.classList.toggle("is-empty", !hasPrice);
    var unit = $("#preview-unit");
    if (unit) unit.style.visibility = hasPrice ? "visible" : "hidden";
    $("#preview-dep").textContent = hasPrice ? fmtMoney(c.daily_depreciation) : "—";
    $("#preview-elec").textContent = c.electricity_enabled ? fmtMoney(c.daily_electricity_cost) : "—";
    var paidBase = c.payback_mode === "saving" || c.depreciable <= 0 ? Number(raw.price) || 0 : c.depreciable;
    $("#preview-paid").textContent = hasPrice ? fmtMoney(c.paid_back_amount, 0) + " / " + fmtMoney(paidBase, 0) : "—";
    $("#preview-date").textContent = hasPrice && c.payback_date ? fmtDate(c.payback_date) : "—";
    $("#preview-pct").textContent = hasPrice ? fmtPct(c.payback_ratio) : "—";
    $("#preview-bar").style.width = (hasPrice ? Math.min(1, c.payback_ratio) * 100 : 0).toFixed(1) + "%";
    $("#preview-sub").textContent = hasPrice
      ? "共 " +
        c.days_expected +
        " 天 · " +
        (c.payback_mode === "saving" ? "每天净省 " + fmtMoney(c.net_daily_saving) : "每天折旧 " + fmtMoney(c.daily_depreciation))
      : "填好价格和时长就能看到";
    var hint = $("#elec-hint");
    if (hint) {
      var modeLabel = { "tou-window": "峰谷按时段", "tou-average": "峰谷平均", flat: "固定电价", off: "未用电" }[c.tariff_mode] || "";
      hint.textContent = c.electricity_enabled
        ? "约 " +
          fmtNumber(c.daily_kwh, 3) +
          " 度 / 天 · " +
          fmtMoney(c.daily_electricity_cost) +
          " / 天" +
          (modeLabel ? " · " + modeLabel : "")
        : "填完功率后显示每天耗电";
    }
  }

  function subcategoryValues(primary) {
    var meta = categoryMeta(primary);
    var values = ((meta && meta.children) || []).slice();
    state.items.forEach(function (item) {
      if (item.category === primary && item.subcategory && values.indexOf(item.subcategory) < 0) {
        values.push(item.subcategory);
      }
    });
    return values;
  }

  function updateSubcategoryOptions(primary, current) {
    state.subcatOptions = subcategoryValues(primary);
    var input = $("#f-subcat");
    if (input && current && !input.value) input.value = current;
    closeSubcategoryOptions();
  }

  function renderSubcategoryOptions(query) {
    var panel = $("#subcat-options");
    var input = $("#f-subcat");
    if (!panel || !input) return;
    var text = String(query || "").trim();
    var lower = text.toLowerCase();
    var options = state.subcatOptions.filter(function (name) {
      return !lower || name.toLowerCase().indexOf(lower) >= 0;
    });
    var exact = state.subcatOptions.some(function (name) {
      return name === text;
    });
    var html = options
      .map(function (name) {
        return (
          '<button type="button" class="tag-option" role="option" data-tag-value="' +
          esc(name) +
          '">' +
          esc(name) +
          "</button>"
        );
      })
      .join("");
    if (text && !exact) {
      html +=
        '<button type="button" class="tag-option is-new" role="option" data-tag-value="' +
        esc(text) +
        '"><span>新建</span>' +
        esc(text) +
        "</button>";
    }
    if (!html) {
      html = '<div class="tag-option-empty">暂无匹配的二级标签，直接输入即可新建</div>';
    }
    panel.innerHTML = html;
    panel.hidden = false;
    input.setAttribute("aria-expanded", "true");
    state.subcatActive = -1;
    positionTagOptions();
  }

  function positionTagOptions() {
    var panel = $("#subcat-options");
    var input = $("#f-subcat");
    if (!panel || !input || panel.hidden) return;
    panel.classList.remove("drop-up");
    var rect = input.getBoundingClientRect();
    var height = panel.offsetHeight;
    if (rect.bottom + 6 + height > window.innerHeight - 8 && rect.top - 6 - height > 8) {
      panel.classList.add("drop-up");
    }
  }

  function openSubcategoryOptions() {
    var input = $("#f-subcat");
    if (!input) return;
    if (!state.subcatOptions.length) state.subcatOptions = subcategoryValues(state.formCategory);
    renderSubcategoryOptions(input.value);
  }

  function closeSubcategoryOptions() {
    var panel = $("#subcat-options");
    var input = $("#f-subcat");
    if (panel) panel.hidden = true;
    if (input) input.setAttribute("aria-expanded", "false");
    state.subcatActive = -1;
  }

  function chooseSubcategory(value) {
    var input = $("#f-subcat");
    if (!input || !value) return;
    input.value = value;
    state.formDirty = true;
    closeSubcategoryOptions();
    updatePreview();
    state.subcatSuppress = true;
    input.focus();
    window.setTimeout(function () {
      state.subcatSuppress = false;
    }, 0);
  }

  function moveSubcatActive(delta) {
    var panel = $("#subcat-options");
    if (!panel || panel.hidden) return;
    var options = $$("[data-tag-value]", panel);
    if (!options.length) return;
    var next = state.subcatActive + delta;
    if (next < 0) next = options.length - 1;
    if (next >= options.length) next = 0;
    state.subcatActive = next;
    options.forEach(function (option, index) {
      option.classList.toggle("is-active", index === next);
    });
    options[next].scrollIntoView({ block: "nearest" });
  }

  function bindForm(item) {
    var form = $("#item-form");
    if (!form) return;

    form.addEventListener("input", function () {
      state.formDirty = true;
      updatePreview();
    });
    form.addEventListener("change", updatePreview);

    form.addEventListener("submit", function (event) {
      event.preventDefault();
      saveItem(item);
    });

    $("#cat-picker").addEventListener("click", function (event) {
      var button = event.target.closest("[data-cat]");
      if (!button) return;
      state.formCategory = button.getAttribute("data-cat");
      $$(".cat-option", $("#cat-picker")).forEach(function (option) {
        option.classList.toggle("is-active", option === button);
      });
      updateSubcategoryOptions(state.formCategory);
      var subInput = $("#f-subcat");
      if (subInput && subInput.value && state.subcatOptions.indexOf(subInput.value) < 0) {
        subInput.value = "";
        updatePreview();
      }
    });

    $("#mode-segmented").addEventListener("click", function (event) {
      var button = event.target.closest("[data-mode]");
      if (!button) return;
      state.formMode = button.getAttribute("data-mode");
      $$(".segment", $("#mode-segmented")).forEach(function (segment) {
        segment.classList.toggle("is-active", segment === button);
      });
      $("#alt-field").style.display = state.formMode === "saving" ? "flex" : "none";
      $("#mode-hint").textContent =
        state.formMode === "saving"
          ? "填一个「如果不买它，每天要花多少钱」的替代方案，累计省下的钱超过购买价就算回本。"
          : "用到预计寿命的一半，就算回本 50%；到寿命终点就是 100%。";
      updatePreview();
    });

    $("#f-elec").addEventListener("change", function () {
      $("#elec-fields").style.display = $("#f-elec").checked ? "block" : "none";
      updatePreview();
    });

    $$(".preset").forEach(function (button) {
      button.addEventListener("click", function () {
        $("#f-life").value = button.getAttribute("data-years");
        $("#f-life-unit").value = "year";
        updatePreview();
      });
    });

    $$("[data-action='cancel-form']").forEach(function (button) {
      button.addEventListener("click", function () {
        if (state.formDirty) {
          confirmDialog({
            title: "放弃这次修改？",
            message: "已填写的内容不会保存。",
            confirmText: "放弃",
            danger: true,
          }).then(function (ok) {
            if (ok) history.back();
          });
        } else {
          history.back();
        }
      });
    });

    // 阻止数字输入框滚轮误改
    $$("input[type=number]").forEach(function (input) {
      input.addEventListener("wheel", function (event) {
        if (document.activeElement === input) event.preventDefault();
      }, { passive: false });
    });

    var subInput = $("#f-subcat");
    var subPanel = $("#subcat-options");
    if (subInput && subPanel) {
      subInput.addEventListener("focus", function () {
        if (state.subcatSuppress) {
          state.subcatSuppress = false;
          return;
        }
        openSubcategoryOptions();
      });
      subInput.addEventListener("click", openSubcategoryOptions);
      subInput.addEventListener("input", function () {
        renderSubcategoryOptions(subInput.value);
      });
      subInput.addEventListener("keydown", function (event) {
        if (event.key === "ArrowDown") {
          event.preventDefault();
          if (subPanel.hidden) openSubcategoryOptions();
          moveSubcatActive(1);
          return;
        }
        if (event.key === "ArrowUp") {
          event.preventDefault();
          moveSubcatActive(-1);
          return;
        }
        if (event.key === "Escape") {
          closeSubcategoryOptions();
          return;
        }
        if (event.key === "Tab") {
          closeSubcategoryOptions();
          return;
        }
        if (event.key === "Enter" && !subPanel.hidden && state.subcatActive >= 0) {
          var active = $$("[data-tag-value]", subPanel)[state.subcatActive];
          if (active) {
            event.preventDefault();
            chooseSubcategory(active.getAttribute("data-tag-value"));
          }
        }
      });
      subPanel.addEventListener("click", function (event) {
        var option = event.target.closest("[data-tag-value]");
        if (option) chooseSubcategory(option.getAttribute("data-tag-value"));
      });
    }

    var dateTrigger = $("#f-purchase-trigger");
    var datePopover = $("#date-popover");
    if (dateTrigger && datePopover) {
      dateTrigger.addEventListener("click", function () {
        if (datePopover.hidden) openDatePicker();
        else closeDatePicker();
      });
      datePopover.addEventListener("click", function (event) {
        var nav = event.target.closest("[data-date-nav]");
        if (nav) {
          event.stopPropagation();
          var step = Number(nav.getAttribute("data-date-nav"));
          var view = state.dateView || { year: new Date().getFullYear(), month: new Date().getMonth() };
          var next = new Date(view.year, view.month + step, 1);
          state.dateView = { year: next.getFullYear(), month: next.getMonth() };
          renderDatePopover();
          return;
        }
        var day = event.target.closest("[data-date]");
        if (day) {
          selectDate(day.getAttribute("data-date"));
          return;
        }
        if (event.target.closest("[data-date-today]")) selectDate(state.meta.today);
      });
      datePopover.addEventListener("keydown", function (event) {
        if (event.key === "Escape") {
          event.stopPropagation();
          closeDatePicker();
          dateTrigger.focus();
          return;
        }
        if (event.key !== "ArrowLeft" && event.key !== "ArrowRight" && event.key !== "ArrowUp" && event.key !== "ArrowDown") return;
        var days = $$(".date-day", datePopover);
        var current = days.indexOf(document.activeElement);
        if (current < 0) return;
        var delta = event.key === "ArrowLeft" ? -1 : event.key === "ArrowRight" ? 1 : event.key === "ArrowUp" ? -7 : 7;
        var nextIndex = Math.max(0, Math.min(days.length - 1, current + delta));
        days[nextIndex].focus();
        event.preventDefault();
      });
    }

    updateSubcategoryOptions(state.formCategory, item ? item.subcategory : "");
    updatePreview();
  }

  function clearFieldErrors() {
    $$(".has-error").forEach(function (el) {
      el.classList.remove("has-error");
    });
    $$(".error").forEach(function (el) {
      el.textContent = "";
    });
  }

  function showFieldErrors(fields) {
    var map = {
      name: "name",
      subcategory: "subcategory",
      purchase_date: "purchase_date",
      price: "price",
      residual: "residual",
      life_value: "life_value",
      alt_daily_cost: "alt_daily_cost",
      other_daily_cost: "other_daily_cost",
      note: "note",
      power_w: "power_w",
      hours_per_day: "hours_per_day",
      days_per_week: "days_per_week",
      standby_w: "standby_w",
      start_time: "start_time",
      electricity_price: "electricity_price",
    };
    Object.keys(fields || {}).forEach(function (key) {
      var fieldName = map[key] || key;
      var field = document.querySelector('[data-field="' + fieldName + '"]');
      if (!field) return;
      field.classList.add("has-error");
      var error = field.querySelector('[data-error="' + fieldName + '"]');
      if (error) error.textContent = fields[key];
    });
    var first = document.querySelector(".has-error");
    if (first) first.scrollIntoView({ behavior: "smooth", block: "center" });
  }

  function saveItem(item) {
    clearFieldErrors();
    var payload = readForm();
    var button = $("#save-button");
    button.disabled = true;
    var request = item
      ? api("/api/items/" + encodeURIComponent(item.id), { method: "PUT", body: payload })
      : api("/api/items", { method: "POST", body: payload });

    request
      .then(function (response) {
        var saved = response.item || response;
        return loadAll().then(function () {
          toast(item ? "修改已保存" : "已记下这笔", "success");
          state.formDirty = false;
          navigate("#/item/" + saved.id);
        });
      })
      .catch(function (error) {
        button.disabled = false;
        if (error.fields && Object.keys(error.fields).length) {
          showFieldErrors(error.fields);
          toast("有几项需要再检查一下", "error");
        } else {
          toast(error.message || "保存失败", "error");
        }
      });
  }

  // ---------------------------------------------------------------- 设置
  function tariffRowsHtml(segments) {
    var rows = segments && segments.length ? segments : Calc.DEFAULT_TARIFF_SEGMENTS;
    return rows
      .map(function (segment) {
        return (
          '<div class="tariff-row" data-tariff-row>' +
          '<select class="select tariff-label" aria-label="时段类型">' +
          ["尖", "峰", "平", "谷"]
            .map(function (label) {
              return '<option value="' + label + '"' + (segment.label === label ? " selected" : "") + ">" + label + "</option>";
            })
            .join("") +
          "</select>" +
          '<input class="input tariff-time tariff-start" value="' +
          esc(segment.start || "00:00") +
          '" placeholder="HH:MM" aria-label="开始时间">' +
          '<span class="tariff-dash">–</span>' +
          '<input class="input tariff-time tariff-end" value="' +
          esc(segment.end || "24:00") +
          '" placeholder="HH:MM" aria-label="结束时间">' +
          '<input class="input tariff-price" type="number" min="0" max="100" step="0.01" inputmode="decimal" value="' +
          esc(segment.price) +
          '" aria-label="电价（元/度）">' +
          '<button type="button" class="tariff-remove" data-tariff-remove aria-label="删除时段">×</button>' +
          "</div>"
        );
      })
      .join("");
  }

  function tagManagerHtml(tags) {
    return (tags || [])
      .map(function (tag) {
        return (
          '<div class="tag-group" data-tag-key="' +
          esc(tag.key) +
          '" data-tag-label="' +
          esc(tag.label) +
          '" data-tag-icon="' +
          esc(tag.icon || "other") +
          '">' +
          '<div class="tag-group-head"><strong>' +
          esc(tag.label) +
          "</strong><span>" +
          (tag.children || []).length +
          " 个二级标签</span></div>" +
          '<div class="tag-children">' +
          (tag.children || [])
            .map(function (child) {
              return '<span class="tag-chip" data-value="' + esc(child) + '">' + esc(child) + "</span>";
            })
            .join("") +
          "</div>" +
          '<div class="tag-add-row"><input class="input tag-child-input" maxlength="24" placeholder="新增二级标签，如 显卡"><button type="button" class="btn btn-sm" data-tag-add-child>添加</button></div>' +
          "</div>"
        );
      })
      .join("");
  }

  function readTagManager() {
    return $$("#tag-manager [data-tag-key]").map(function (group) {
      return {
        key: group.getAttribute("data-tag-key"),
        label: group.getAttribute("data-tag-label"),
        icon: group.getAttribute("data-tag-icon") || "other",
        children: $$(".tag-chip", group).map(function (chip) {
          return chip.getAttribute("data-value");
        }),
      };
    });
  }

  function readTariffRows() {
    return $$("#tariff-rows [data-tariff-row]").map(function (row) {
      return {
        label: row.querySelector(".tariff-label").value,
        start: row.querySelector(".tariff-start").value.trim(),
        end: row.querySelector(".tariff-end").value.trim(),
        price: row.querySelector(".tariff-price").value,
      };
    });
  }

  function refreshTariffHint() {
    var hint = $("#tariff-hint");
    if (!hint) return;
    var rows = readTariffRows();
    var total = 0;
    var weighted = 0;
    rows.forEach(function (row) {
      function minutes(text) {
        var match = /^(\d{1,2}):(\d{2})$/.exec(text);
        if (!match) return null;
        var hour = Number(match[1]);
        var minute = Number(match[2]);
        if (hour === 24 && minute === 0) return 1440;
        return hour * 60 + minute;
      }
      var start = minutes(row.start);
      var end = minutes(row.end);
      var price = Number(row.price);
      if (start !== null && end !== null && end > start && isFinite(price)) {
        total += end - start;
        weighted += (end - start) * price;
      }
    });
    var avg = total > 0 ? weighted / total : 0;
    hint.textContent =
      "覆盖 " +
      (total / 60).toFixed(1) +
      " / 24 小时 · 平均电价 ¥" +
      avg.toFixed(2) +
      " / 度" +
      (total === 1440 ? "" : "（保存时要求恰好覆盖 24 小时）");
  }

  function renderSettings() {
    var settings = state.settings || {};
    var demoCount = state.items.filter(function (item) {
      return item.is_demo;
    }).length;
    var activeCount = state.items.filter(function (item) {
      return !item.archived;
    }).length;
    var html =
      '<div class="page"><div class="page-head"><div><div class="eyebrow">Preferences</div><h1 class="page-title">设置</h1>' +
      '<p class="page-sub">默认值只影响新记录；已有物品可以单独修改。</p></div></div>' +
      '<div class="settings-stack">' +
      '<section class="panel"><div class="panel-head"><div><h2 class="panel-title">默认值</h2><p class="panel-sub">新建物品时自动带入</p></div></div>' +
      '<div class="panel-body">' +
      '<div class="setting-row"><div class="setting-text"><h3>默认固定电价</h3><p>居民用电大约 0.5–0.7 元/度。峰谷关闭或单件填固定电价时使用。</p></div>' +
      '<div class="setting-control"><input class="input" id="s-price" type="number" min="0" max="100" step="0.01" inputmode="decimal" value="' +
      esc(settings.electricity_price) +
      '"><span class="hint">元 / 度</span></div></div>' +
      '<div class="setting-row"><div class="setting-text"><h3>默认回本口径</h3><p>只影响新物品，已有物品按各自保存的口径计算。</p></div>' +
      '<div class="setting-control"><div class="segmented" id="s-mode">' +
      '<button type="button" class="segment ' +
      (settings.payback_mode === "usage" ? "is-active" : "") +
      '" data-mode="usage">使用进度</button>' +
      '<button type="button" class="segment ' +
      (settings.payback_mode === "saving" ? "is-active" : "") +
      '" data-mode="saving">替代节省</button></div></div></div>' +
      "</div></section>" +
      '<section class="panel"><div class="panel-head"><div><h2 class="panel-title">标签管理</h2><p class="panel-sub">一级标签分组，二级标签细分；都可以自己加</p></div></div>' +
      '<div class="panel-body">' +
      '<div id="tag-manager">' +
      tagManagerHtml(settings.tags || []) +
      "</div>" +
      '<div class="tag-add-primary"><input class="input" id="new-primary-label" maxlength="20" placeholder="新一级标签，如 宠物用品"><button type="button" class="btn btn-sm" data-tag-add-primary>新建一级标签</button></div>' +
      '<p class="notice" style="margin-top:10px">示例：数码 → 手机 / 电脑 / 显卡 / 内存 / CPU / 主板 / 硬盘 / 显示器…；新增二级标签不必先来这里，直接在物品表单里输入并保存也会自动入库。</p>' +
      "</div></section>" +
      '<section class="panel"><div class="panel-head"><div><h2 class="panel-title">峰谷电价</h2><p class="panel-sub">分时计费，让夜间用电更便宜</p></div></div>' +
      '<div class="panel-body">' +
      '<label class="switch" style="margin-bottom:12px"><input type="checkbox" id="s-tariff-enabled" ' +
      (settings.tariff && settings.tariff.enabled ? "checked" : "") +
      '><span class="switch-track"></span><span>启用峰谷电价<span class="switch-sub">关闭时按固定电价计算</span></span></label>' +
      '<div id="tariff-editor">' +
      '<div id="tariff-rows">' +
      tariffRowsHtml(settings.tariff ? settings.tariff.segments : null) +
      "</div>" +
      '<div class="tariff-actions">' +
      '<button type="button" class="btn btn-sm" data-tariff-add>＋ 添加时段</button>' +
      '<button type="button" class="btn btn-sm" data-tariff-preset>恢复典型方案</button>' +
      "</div>" +
      '<p class="hint" id="tariff-hint"></p>' +
      '<p class="notice" style="margin-top:10px">启用后，没有单独填「固定电价」的电器会按用电时段计费；填写了开始时间就精确到窗口，没填则按全天平均电价。待机功耗全天摊开，也按平均电价计算。</p>' +
      '<div class="form-actions" style="margin-top:14px"><span class="hint" style="margin-right:auto">默认值、标签与峰谷方案会一起保存</span><button class="btn btn-primary" data-action="save-settings">保存设置</button></div>' +
      "</div></div></section>" +
      '<section class="panel"><div class="panel-head"><div><h2 class="panel-title">外观</h2><p class="panel-sub">只保存在当前浏览器</p></div></div>' +
      '<div class="panel-body"><div class="setting-row"><div class="setting-text"><h3>主题</h3><p>默认跟随系统；NAS 常常 24 小时亮着，深色更省眼。</p></div>' +
      '<div class="setting-control">' +
      ["auto", "light", "dark"]
        .map(function (value) {
          var label = { auto: "跟随系统", light: "浅色", dark: "深色" }[value];
          return '<button class="btn btn-sm ' + (state.theme === value ? "btn-primary" : "") + '" data-theme-choice="' + value + '">' + label + "</button>";
        })
        .join("") +
      "</div></div></div></section>" +
      '<section class="panel"><div class="panel-head"><div><h2 class="panel-title">数据</h2><p class="panel-sub">' +
      activeCount +
      " 件物品 · 其中示例 " +
      demoCount +
      " 件</p></div></div><div class=\"panel-body\">" +
      '<div class="setting-row"><div class="setting-text"><h3>导出备份</h3><p>JSON 可完整恢复；CSV 方便用 Excel 打开。</p></div>' +
      '<div class="setting-control"><a class="btn btn-sm" href="/api/export" download>' +
      icon("download") +
      " JSON</a>" +
      '<a class="btn btn-sm" href="/api/export.csv" download>' +
      icon("download") +
      " CSV</a></div></div>" +
      '<div class="setting-row"><div class="setting-text"><h3>导入备份</h3><p>从日摊导出的 JSON 文件；默认合并，同 id 覆盖，其余保留。</p></div>' +
      '<div class="setting-control">' +
      '<select class="select" id="import-mode" aria-label="导入方式" style="padding:6px 30px 6px 12px">' +
      '<option value="merge">合并</option><option value="replace">替换</option></select>' +
      '<label class="btn btn-sm" for="import-file" style="cursor:pointer">' +
      icon("upload") +
      ' 选择文件</label><input type="file" id="import-file" accept="application/json,.json" hidden></div></div>' +
      '<div class="setting-row"><div class="setting-text"><h3>示例数据</h3><p>一组贴近生活的示例，随时可以整组移除，不影响自己记的。</p></div>' +
      '<div class="setting-control"><button class="btn btn-sm" data-action="demo">' +
      (demoCount ? "重置示例" : "载入示例") +
      '</button><button class="btn btn-sm" data-action="remove-demo" ' +
      (demoCount ? "" : "disabled") +
      ">移除示例</button></div></div>" +
      '<div class="setting-row"><div class="setting-text"><h3>清空全部数据</h3><p>删除所有物品与设置，无法撤销。建议先导出备份。</p></div>' +
      '<div class="setting-control"><button class="btn btn-sm btn-danger" data-action="reset">清空</button></div></div>' +
      "</div></section>" +
      '<section class="panel"><div class="panel-head"><div><h2 class="panel-title">关于</h2></div></div><div class="panel-body">' +
      '<div class="setting-row"><div class="setting-text"><h3>日摊 ' +
      esc(state.meta ? state.meta.version : "") +
      "</h3><p>数据保存在 NAS 本地，不上传任何服务器。</p></div>" +
      '<div class="setting-control"><a class="btn btn-sm" href="#/about">算法说明</a></div></div>' +
      "</div></section>" +
      "</div></div>";
    $("#main").innerHTML = html;
    bindSettings();
  }

  function bindSettings() {
    var manager = $(".settings-stack");
    if (manager) {
      manager.addEventListener("click", function (event) {
        var addChild = event.target.closest("[data-tag-add-child]");
        if (addChild) {
          var group = addChild.closest("[data-tag-key]");
          var input = group.querySelector(".tag-child-input");
          var value = input.value.trim();
          if (!value) return;
          var exists = $$(".tag-chip", group).some(function (chip) {
            return chip.getAttribute("data-value") === value;
          });
          if (exists) {
            toast("这个二级标签已经存在", "error");
            return;
          }
          group.querySelector(".tag-children").insertAdjacentHTML(
            "beforeend",
            '<span class="tag-chip" data-value="' + esc(value) + '">' + esc(value) + "</span>"
          );
          input.value = "";
          var count = group.querySelector(".tag-group-head span");
          if (count) count.textContent = $$(".tag-chip", group).length + " 个二级标签";
          return;
        }
        var addPrimary = event.target.closest("[data-tag-add-primary]");
        if (addPrimary) {
          var labelInput = $("#new-primary-label");
          var label = labelInput.value.trim();
          if (!label) return;
          var duplicate = $$("#tag-manager [data-tag-key]").some(function (item) {
            return item.getAttribute("data-tag-label") === label;
          });
          if (duplicate) {
            toast("这个一级标签已经存在", "error");
            return;
          }
          var key = "tag-" + Date.now().toString(36) + Math.random().toString(36).slice(2, 5);
          $("#tag-manager").insertAdjacentHTML(
            "beforeend",
            '<div class="tag-group" data-tag-key="' +
              key +
              '" data-tag-label="' +
              esc(label) +
              '" data-tag-icon="other"><div class="tag-group-head"><strong>' +
              esc(label) +
              '</strong><span>0 个二级标签</span></div><div class="tag-children"></div><div class="tag-add-row"><input class="input tag-child-input" maxlength="24" placeholder="新增二级标签，如 显卡"><button type="button" class="btn btn-sm" data-tag-add-child>添加</button></div></div>'
          );
          labelInput.value = "";
        }
      });
    }
    var tariffRows = $("#tariff-rows");
    if (tariffRows) {
      tariffRows.addEventListener("click", function (event) {
        var remove = event.target.closest("[data-tariff-remove]");
        if (remove) {
          var row = remove.closest("[data-tariff-row]");
          if (row) row.remove();
          refreshTariffHint();
        }
      });
      tariffRows.addEventListener("input", refreshTariffHint);
      tariffRows.addEventListener("change", refreshTariffHint);
    }
    var addTariff = $("[data-tariff-add]");
    if (addTariff) {
      addTariff.addEventListener("click", function () {
        if (!tariffRows) return;
        var rows = $$("[data-tariff-row]", tariffRows);
        var last = rows[rows.length - 1];
        var start = last ? last.querySelector(".tariff-end").value.trim() : "00:00";
        if (start === "24:00" || start === "23:59") start = "00:00";
        var html = tariffRowsHtml([{ label: "平", start: start, end: "24:00", price: 0.6 }]);
        tariffRows.insertAdjacentHTML("beforeend", html);
        refreshTariffHint();
      });
    }
    var presetTariff = $("[data-tariff-preset]");
    if (presetTariff) {
      presetTariff.addEventListener("click", function () {
        if (!tariffRows) return;
        tariffRows.innerHTML = tariffRowsHtml(Calc.DEFAULT_TARIFF_SEGMENTS);
        refreshTariffHint();
      });
    }
    refreshTariffHint();

    var modeButton = null;
    var container = $("#s-mode");
    if (container) {
      container.addEventListener("click", function (event) {
        var button = event.target.closest("[data-mode]");
        if (!button) return;
        $$(".segment", container).forEach(function (seg) {
          seg.classList.toggle("is-active", seg === button);
        });
        modeButton = button.getAttribute("data-mode");
      });
    }
    $$("[data-theme-choice]").forEach(function (button) {
      button.addEventListener("click", function () {
        state.theme = button.getAttribute("data-theme-choice");
        localStorage.setItem("dailycost.theme", state.theme);
        applyTheme();
        $$("[data-theme-choice]").forEach(function (b) {
          b.classList.toggle("btn-primary", b.getAttribute("data-theme-choice") === state.theme);
        });
      });
    });
    var save = $("[data-action='save-settings']");
    if (save) {
      save.addEventListener("click", function () {
        var active = container ? container.querySelector(".segment.is-active") : null;
        var payload = {
          electricity_price: $("#s-price") ? $("#s-price").value : 0.6,
          payback_mode: active ? active.getAttribute("data-mode") : "usage",
          tariff: {
            enabled: !!( $("#s-tariff-enabled") && $("#s-tariff-enabled").checked ),
            segments: readTariffRows(),
          },
          tags: readTagManager(),
        };
        save.disabled = true;
        api("/api/settings", { method: "PUT", body: payload })
          .then(function (data) {
            state.settings = data.settings;
            toast("设置已保存", "success");
            // 默认电价会影响所有未单独设价的电器，重新拉一遍计算值。
            return loadAll().then(function () {
              route();
            });
          })
          .catch(function (error) {
            var detail = error.fields && (error.fields.tariff || Object.values(error.fields)[0]);
            toast(detail || error.message || "保存失败", "error");
          })
          .then(function () {
            save.disabled = false;
          });
      });
    }
    var file = $("#import-file");
    if (file) {
      file.addEventListener("change", function () {
        var selected = file.files && file.files[0];
        if (!selected) return;
        var reader = new FileReader();
        reader.onload = function () {
          var data;
          try {
            data = JSON.parse(String(reader.result));
          } catch (error) {
            toast("这个文件不是有效的 JSON", "error");
            return;
          }
          var modeEl = $("#import-mode");
          var mode = modeEl ? modeEl.value : "merge";
          var run = function () {
            api("/api/import", { method: "POST", body: { mode: mode, data: data } })
              .then(function (result) {
                toast("已导入 " + result.imported + " 条", "success");
                return loadAll();
              })
              .then(function () {
                route();
              })
              .catch(function (error) {
                toast(error.message || "导入失败", "error");
              });
          };
          if (mode === "replace") {
            confirmDialog({
              title: "替换全部数据？",
              message: "会先清空现有物品，再导入这份备份。建议先导出当前数据。",
              confirmText: "替换",
              danger: true,
            }).then(function (ok) {
              if (ok) run();
            });
          } else {
            run();
          }
        };
        reader.readAsText(selected);
        file.value = "";
      });
    }
  }

  // ---------------------------------------------------------------- 关于
  function renderAbout() {
    var price = state.settings ? state.settings.electricity_price : 0.6;
    $("#main").innerHTML =
      '<div class="page"><div class="page-head"><div><div class="eyebrow">How it works</div><h1 class="page-title">算法说明</h1>' +
      '<p class="page-sub">没有黑箱。下面每一个数字，都可以用计算器复算。</p></div></div>' +
      '<div class="prose">' +
      "<h2>1. 日均折旧</h2>" +
      "<p>把「购买价 − 预计残值」按预计使用天数平均摊开。购买当天算第 1 天，全部按自然日计算，不受时区与夏令时影响。</p>" +
      '<div class="formula"><div class="formula-row"><span>公式</span><code>日均折旧 = (价格 − 残值) ÷ 预计使用天数</code></div></div>' +
      "<h2>2. 日电费（电器）</h2>" +
      "<p>按额定功率、每天使用小时、每周使用天数和电价估算。未运行的时段按待机功率计；不填待机功率就按 0 算。每月按 30.4375 天折算。</p>" +
      '<div class="formula"><div class="formula-row"><span>公式</span><code>日耗电 = (功率 × 每日小时 × 每周天数 + 待机功率 × (168 − 每日小时 × 每周天数)) ÷ 1000 ÷ 7</code></div></div>' +
      "<p><b>固定电价</b>：日耗电 × 单价（默认 " +
      fmtMoney(price) +
      " / 度）。</p>" +
      "<p><b>峰谷电价</b>：设置里维护一条覆盖 00:00–24:00 的分时方案。填写了「开始使用时间」时，把每天的运行窗口与各时段求重叠，分别计价；没填则按全天时间加权的平均电价。待机功耗全天摊开，按平均电价计。</p>" +
      '<div class="formula"><div class="formula-row"><span>分时运行电费</span><code>Σ(某时段重叠小时 × 功率 ÷ 1000 × 该时段电价)</code></div>' +
      '<div class="formula-row"><span>待机电费</span><code>待机日耗电 × 全天平均电价</code></div></div>' +
      "<h2>3. 日均生活成本</h2>" +
      "<p>折旧 + 电费 + 耗材维护。这是「拥有这件东西，每天要预留多少钱」的答案；它不是当月现金流，而是把一次性支出摊平后的真实成本。</p>" +
      "<h2>4. 已回本：两种口径</h2>" +
      "<p><b>使用进度（默认）</b>：把预计寿命看成 100%，已用天数占多少，就算回本多少。适合手机、电脑、家具这类「用够本就值」的东西。</p>" +
      '<div class="formula"><div class="formula-row"><span>已回本</span><code>日均折旧 × 已用天数</code></div>' +
      '<div class="formula-row"><span>回本日</span><code>购买日 + 预计使用天数 − 1</code></div></div>' +
      "<p><b>替代节省</b>：适合咖啡机、洗碗机、自行车这类「买它是为了替代某项持续支出」的东西。先填一个替代方案日成本，再减去它自己的运行成本，得到每天净省；累计净省超过购买价才算回本。</p>" +
      '<div class="formula"><div class="formula-row"><span>每天净省</span><code>替代日成本 − (日电费 + 日均耗材)</code></div>' +
      '<div class="formula-row"><span>已回本</span><code>每天净省 × 已用天数（封顶于购买价）</code></div>' +
      '<div class="formula-row"><span>回本日</span><code>购买日 + ⌈购买价 ÷ 每天净省⌉ − 1</code></div></div>' +
      "<h2>5. 一二级标签</h2>" +
      "<p><b>一级标签</b>决定图标与首页分组，默认有数码、家电、厨具等九类，也可以在「设置 → 标签管理」里新增；<b>二级标签</b>是可选细分（显卡、内存、CPU、空调、咖啡机等），既可以从建议里选，也可以直接输入新名字，保存物品时会自动加入标签库。清单支持按二级标签继续筛选，搜索也会匹配二级标签。</p>" +
      "<h2>6. 边界与取舍</h2>" +
      "<ul><li>折旧是线性的，现实中的二手价值并不线性；残值由你自己估，估 0 就是「用到报废」。</li>" +
      "<li>电费按铭牌功率估算，变频空调、冰箱的实际功率会随负载变化，结果只适合做量级判断。</li>" +
      "<li>购买日期填未来时间时，物品会显示「还没开始用」，不产生任何已摊成本。</li>" +
      "<li>物品可以归档：归档后不再计入首页汇总，但数据仍然保留。</li></ul>" +
      "<h2>7. 数据与隐私</h2>" +
      "<p>所有数据保存在这台 NAS 的 SQLite 数据库里，前端不加载任何第三方脚本、字体或统计代码。备份就是「设置 → 导出备份」得到的一个 JSON 文件。</p>" +
      '<p style="margin-top:26px"><a class="btn" href="#/">' +
      icon("back") +
      " 回到概览</a></p>" +
      "</div></div>";
  }

  // ---------------------------------------------------------------- 详情加载
  function renderDetailRoute(id) {
    var cached = findItem(id);
    var finish = function (item, series) {
      if (series) state.detailSeries[id] = series;
      renderDetail(item);
    };
    if (cached && state.detailSeries[id]) {
      finish(cached, null);
      return Promise.resolve();
    }
    return api("/api/items/" + encodeURIComponent(id))
      .then(function (data) {
        finish(data.item, data.series);
      })
      .catch(function (error) {
        $("#main").innerHTML =
          '<div class="empty"><div class="empty-mark">?</div><h2>找不到这件东西</h2><p>' +
          esc(error.message || "它可能已经被删除了。") +
          '</p><div class="empty-actions"><a class="btn btn-primary" href="#/items">回到清单</a></div></div>';
      });
  }

  // ---------------------------------------------------------------- 路由渲染
  function route() {
    state.route = parseRoute();
    updateNav();
    updateFooter();
    var titles = {
      overview: "概览",
      items: "物品清单",
      form: state.route.mode === "new" ? "记一笔" : "编辑物品",
      settings: "设置",
      about: "算法说明",
      detail: "物品详情",
    };
    document.title = (titles[state.route.name] || "日摊") + " · 日摊";
    var name = state.route.name;
    if (!state.loaded) {
      skeleton();
      loadAll()
        .then(function () {
          route();
        })
        .catch(fatal);
      return;
    }
    if (name === "overview") {
      renderOverview();
      window.scrollTo({ top: 0, behavior: "auto" });
      return;
    }
    if (name === "items") {
      renderItems();
      window.scrollTo({ top: 0, behavior: "auto" });
      return;
    }
    if (name === "detail") {
      renderDetailRoute(state.route.id).then(function () {
        window.scrollTo({ top: 0, behavior: "auto" });
      });
      return;
    }
    if (name === "form") {
      if (state.route.mode === "edit") {
        var item = findItem(state.route.id);
        if (item) {
          renderForm(item);
        } else {
          api("/api/items/" + encodeURIComponent(state.route.id))
            .then(function (data) {
              renderForm(data.item);
            })
            .catch(function () {
              toast("找不到要编辑的物品", "error");
              navigate("#/items");
            });
        }
      } else {
        renderForm(null);
      }
      window.scrollTo({ top: 0, behavior: "auto" });
      return;
    }
    if (name === "settings") {
      renderSettings();
      window.scrollTo({ top: 0, behavior: "auto" });
      return;
    }
    if (name === "about") {
      renderAbout();
      window.scrollTo({ top: 0, behavior: "auto" });
      return;
    }
    renderOverview();
  }

  function updateFooter() {
    var footer = $("#footer-slot");
    if (!footer) return;
    footer.innerHTML =
      "日摊 · 生活成本账本 " +
      (state.meta ? "v" + esc(state.meta.version) : "") +
      ' · 数据只保存在这台 NAS 上 · <a href="#/about">算法说明</a>';
  }

  // ---------------------------------------------------------------- 全局动作
  function handleAction(action, element) {
    if (action === "retry") {
      state.loaded = false;
      route();
      return;
    }
    if (action === "demo") {
      api("/api/demo", { method: "POST", body: {} })
        .then(function (result) {
          toast("已载入 " + result.seeded + " 条示例", "success");
          return loadAll();
        })
        .then(function () {
          navigate("#/");
        })
        .catch(function (error) {
          toast(error.message || "载入示例失败", "error");
        });
      return;
    }
    if (action === "remove-demo") {
      confirmDialog({
        title: "移除示例数据？",
        message: "只会删除标记为示例的物品，自己记的不受影响。",
        confirmText: "移除",
      }).then(function (ok) {
        if (!ok) return;
        api("/api/demo", { method: "DELETE" })
          .then(function (result) {
            toast("已移除 " + result.removed + " 条示例", "success");
            return loadAll();
          })
          .then(function () {
            route();
          });
      });
      return;
    }
    if (action === "reset") {
      confirmDialog({
        title: "清空全部数据？",
        message: "所有物品和设置都会被删除，且无法恢复。建议先导出备份。",
        confirmText: "全部清空",
        danger: true,
      }).then(function (ok) {
        if (!ok) return;
        api("/api/reset", { method: "POST", body: { confirm: "RESET" } })
          .then(function () {
            toast("已清空", "success");
            return loadAll();
          })
          .then(function () {
            navigate("#/");
          });
      });
      return;
    }
    if (action === "delete") {
      var id = element.getAttribute("data-id");
      confirmDialog({
        title: "删除这件物品？",
        message: "删除后无法恢复。如果只是不想看到它，可以选择归档。",
        confirmText: "删除",
        danger: true,
      }).then(function (ok) {
        if (!ok) return;
        api("/api/items/" + encodeURIComponent(id), { method: "DELETE" })
          .then(function () {
            toast("已删除", "success");
            return loadAll();
          })
          .then(function () {
            navigate("#/items");
          })
          .catch(function (error) {
            toast(error.message || "删除失败", "error");
          });
      });
      return;
    }
    if (action === "archive") {
      var itemId = element.getAttribute("data-id");
      var archived = element.getAttribute("data-archived") === "1";
      api("/api/items/" + encodeURIComponent(itemId) + "/archive", {
        method: "POST",
        body: { archived: !archived },
      })
        .then(function () {
          toast(archived ? "已移出归档" : "已归档", "success");
          return loadAll();
        })
        .then(function () {
          navigate("#/item/" + itemId);
        })
        .catch(function (error) {
          toast(error.message || "操作失败", "error");
        });
      return;
    }
    if (action === "clear-filter") {
      state.filter = { q: "", category: "all", subcategory: "all", sort: "daily", archivedOnly: false };
      renderItems();
      return;
    }
  }

  // ---------------------------------------------------------------- 启动
  function bindGlobal() {
    document.addEventListener("click", function (event) {
      if (!event.target.closest("#date-field")) closeDatePicker();
      if (!event.target.closest("#subcat-select")) closeSubcategoryOptions();
      var actionEl = event.target.closest("[data-action]");
      if (actionEl) {
        handleAction(actionEl.getAttribute("data-action"), actionEl);
        return;
      }
      var themeButton = event.target.closest("#theme-toggle");
      if (themeButton) {
        cycleTheme();
        return;
      }
      var card = event.target.closest("a.card");
      if (card) {
        // 让浏览器按 href 导航即可
        return;
      }
    });

    window.addEventListener("hashchange", route);

    if (window.matchMedia) {
      var media = window.matchMedia("(prefers-color-scheme: dark)");
      if (media.addEventListener) {
        media.addEventListener("change", function () {
          if (state.theme === "auto") applyTheme();
        });
      }
    }

    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape") {
        var open = document.querySelector(".modal-backdrop");
        if (open) return;
      }
      var tag = (event.target.tagName || "").toLowerCase();
      if (tag === "input" || tag === "textarea" || tag === "select" || event.metaKey || event.ctrlKey || event.altKey) {
        return;
      }
      if (event.key === "n" && !event.shiftKey) {
        event.preventDefault();
        navigate("#/new");
      }
    });
  }

  function boot() {
    applyTheme();
    bindGlobal();
    if (!Calc) {
      $("#main").innerHTML = '<div class="empty"><h2>前端脚本加载失败</h2><p>请刷新页面，或检查静态资源是否完整。</p></div>';
      return;
    }
    route();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
