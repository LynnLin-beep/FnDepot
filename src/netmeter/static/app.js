/* 流量哨兵 · NetMeter 前端（零依赖） */
(() => {
  "use strict";

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  const KB = 1024;
  const MB = KB * 1024;
  const GB = MB * 1024;
  const TB = GB * 1024;

  const COLORS = {
    rx: "#38bdf8",
    tx: "#fbbf24",
    ok: "#34d399",
    warn: "#fbbf24",
    high: "#fb923c",
    critical: "#f87171",
    muted: "#647a94",
    grid: "rgba(148,163,184,0.10)",
    text: "#8ca3bd",
  };

  const SCOPE_COLORS = {
    all: { rx: COLORS.rx, tx: COLORS.tx },
    wan: { rx: COLORS.rx, tx: COLORS.tx },
    lan: { rx: "#34d399", tx: "#a78bfa" },
  };
  const SCOPE_NAMES = { all: "全部", wan: "公网", lan: "内网" };

  let AUTH_TOKEN = "";
  try {
    AUTH_TOKEN = window.sessionStorage.getItem("netmeter_token") || "";
  } catch (err) { /* WebView 可能禁用存储，退回内存令牌 */ }
  const urlToken = new URLSearchParams(window.location.search).get("token");
  if (urlToken) AUTH_TOKEN = urlToken;

  function setAuthToken(token) {
    AUTH_TOKEN = String(token || "");
    try { window.sessionStorage.setItem("netmeter_token", AUTH_TOKEN); } catch (err) { /* ignore */ }
  }

  function authHeaders(extra) {
    const headers = Object.assign({}, extra || {});
    if (AUTH_TOKEN) headers["X-Auth-Token"] = AUTH_TOKEN;
    return headers;
  }

  const APP_PREFIX = (() => {
    const marker = "/app/netmeter";
    const path = window.location.pathname;
    return path === marker || path.startsWith(marker + "/") ? marker : "";
  })();
  const appUrl = (path) => APP_PREFIX + path;
  const authQuery = () => (AUTH_TOKEN ? `&token=${encodeURIComponent(AUTH_TOKEN)}` : "");

  const state = {
    iface: null,
    status: null,
    live: null,
    range: { hours: 24, start: null, end: null, bucket: null, custom: false },
    dailyDays: 30,
    monthlyMonths: 12,
    activeTab: "range",
    ports: null,
    risk: null,
    portDetail: null,
    rangeData: null,
    dailyData: null,
    monthlyData: null,
    portSeriesData: null,
    portLookupPort: null,
    services: null,
    servicesWindow: 86400,
    picker: { target: "start", value: null, view: null },
    scope: { live: "all", range: "all", daily: "all", monthly: "all", port: "all" },
    loading: {},
    timers: {},
  };

  function scopeColor(key, direction) {
    return (SCOPE_COLORS[key] || SCOPE_COLORS.all)[direction];
  }

  function rateFor(point, scope, direction) {
    if (!point) return 0;
    if (scope === "wan") return Number(point[direction + "_wan_bps"]) || 0;
    if (scope === "lan") return Number(point[direction + "_lan_bps"]) || 0;
    return Number(point[direction + "_bps"]) || 0;
  }

  function bytesFor(row, scope, direction) {
    if (!row) return 0;
    if (scope === "wan") return Number(row[direction + "_wan_bytes"]) || 0;
    if (scope === "lan") return Number(row[direction + "_lan_bytes"]) || 0;
    return Number(row[direction + "_bytes"]) || 0;
  }

  function splitBytes(row, direction, part) {
    // 旧数据（v1.0）没有分类列：总量存在但公网/内网均为 0 时显示 —— 而不是 0 B
    const wan = Number(row[direction + "_wan_bytes"]) || 0;
    const lan = Number(row[direction + "_lan_bytes"]) || 0;
    const total = Number(row[direction + "_bytes"]) || 0;
    if (total > 0 && wan === 0 && lan === 0) return "—";
    return fmtBytes(part);
  }

  function classTotal(row, direction) {
    if (!row) return 0;
    return (
      (Number(row[direction + "_wan_bytes"]) || 0) +
      (Number(row[direction + "_lan_bytes"]) || 0) +
      (Number(row[direction + "_unclassified_bytes"]) || 0)
    );
  }

  function applyLegend(prefix, scope) {
    const colors = SCOPE_COLORS[scope] || SCOPE_COLORS.all;
    const text = scope === "wan" ? "公网" : scope === "lan" ? "内网" : "";
    const rxSwatch = $("#" + prefix + "SwatchRx");
    const txSwatch = $("#" + prefix + "SwatchTx");
    if (rxSwatch) rxSwatch.style.background = colors.rx;
    if (txSwatch) txSwatch.style.background = colors.tx;
    const rxLabel = $("#" + prefix + "LegendRx");
    const txLabel = $("#" + prefix + "LegendTx");
    if (rxLabel) rxLabel.textContent = text + "下载";
    if (txLabel) txLabel.textContent = text + "上传";
  }

  function scopeNote(scope, available) {
    if (!available && scope !== "all") return "该网卡暂无可用的公网/内网分类数据";
    return "";
  }

  // ------------------------------------------------------------------ format
  function fmtBytes(n, digits = 2) {
    n = Number(n) || 0;
    const abs = Math.abs(n);
    if (abs >= TB) return (n / TB).toFixed(digits) + " TB";
    if (abs >= GB) return (n / GB).toFixed(digits) + " GB";
    if (abs >= MB) return (n / MB).toFixed(digits) + " MB";
    if (abs >= KB) return (n / KB).toFixed(digits) + " KB";
    return Math.round(n) + " B";
  }

  function rateParts(bytesPerSec) {
    const v = Math.max(0, Number(bytesPerSec) || 0);
    if (v >= MB) return { value: (v / MB).toFixed(2), unit: "MB/s", text: (v / MB).toFixed(2) + " MB/s" };
    if (v >= KB) return { value: (v / KB).toFixed(1), unit: "KB/s", text: (v / KB).toFixed(1) + " KB/s" };
    return { value: Math.round(v).toString(), unit: "B/s", text: Math.round(v) + " B/s" };
  }

  function fmtRate(bytesPerSec) {
    return rateParts(bytesPerSec).text;
  }

  function fmtMbps(bytesPerSec) {
    const mbps = (Number(bytesPerSec) || 0) * 8 / 1e6;
    if (mbps >= 1000) return (mbps / 1000).toFixed(2) + " Gbps";
    if (mbps >= 100) return mbps.toFixed(0) + " Mbps";
    if (mbps >= 10) return mbps.toFixed(1) + " Mbps";
    return mbps.toFixed(2) + " Mbps";
  }

  function fmtPct(value, digits = 1) {
    return ((Number(value) || 0) * 100).toFixed(digits) + "%";
  }

  function fmtNum(n) {
    return (Number(n) || 0).toLocaleString("zh-CN");
  }

  function pad2(n) {
    return String(n).padStart(2, "0");
  }

  function fmtDateTime(ts) {
    if (!ts) return "—";
    const d = new Date(ts * 1000);
    return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())} ${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
  }

  function fmtClock(ts) {
    const d = new Date(ts * 1000);
    return `${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
  }

  function fmtDateShort(ts) {
    const d = new Date(ts * 1000);
    return `${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
  }

  function toLocalInput(ts) {
    const d = new Date(ts * 1000);
    return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}T${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
  }

  function fmtMinutes(minutes) {
    const m = Math.round(Number(minutes) || 0);
    if (m < 60) return m + " 分钟";
    const h = m / 60;
    if (h < 48) return h.toFixed(1) + " 小时";
    return (h / 24).toFixed(1) + " 天";
  }

  function levelColor(level) {
    return COLORS[level] || COLORS.ok;
  }

  function escapeHtml(text) {
    return String(text == null ? "" : text)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  // -------------------------------------------------------------------- http
  async function fetchWithTimeout(url, options, timeoutMs) {
    if (typeof AbortController === "undefined") return fetch(url, options);
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs || 15000);
    try {
      return await fetch(url, Object.assign({}, options || {}, { signal: controller.signal }));
    } catch (err) {
      if (err && err.name === "AbortError") throw new Error("连接超时，请确认服务已启动");
      throw err;
    } finally {
      clearTimeout(timer);
    }
  }

  async function api(path) {
    const res = await fetchWithTimeout(
      appUrl(path),
      { headers: authHeaders({ Accept: "application/json" }) },
      15000
    );
    if (!res.ok) {
      if (res.status === 401) showLogin();
      let message = `请求失败（HTTP ${res.status}）`;
      try {
        const body = await res.json();
        if (body && body.error) message = body.error;
      } catch (err) { /* ignore */ }
      throw new Error(message);
    }
    return res.json();
  }

  let toastTimer = null;
  function toast(message, isError = false) {
    const el = $("#toast");
    el.textContent = message;
    el.classList.toggle("error", !!isError);
    el.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove("show"), 3600);
  }

  function ifaceQuery() {
    return state.iface ? `iface=${encodeURIComponent(state.iface)}` : "";
  }

  // ------------------------------------------------------------------ charts
  function prepare(canvas) {
    const rect = canvas.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    const width = Math.max(200, Math.floor(rect.width));
    const height = Math.max(80, Math.floor(rect.height));
    if (canvas.width !== width * dpr || canvas.height !== height * dpr) {
      canvas.width = width * dpr;
      canvas.height = height * dpr;
    }
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, width, height);
    return { ctx, width, height };
  }

  function niceMax(value) {
    if (!value || value <= 0) return 1;
    const exp = Math.floor(Math.log10(value));
    const base = Math.pow(10, exp);
    const scaled = value / base;
    let step = 10;
    if (scaled <= 1) step = 1;
    else if (scaled <= 2) step = 2;
    else if (scaled <= 5) step = 5;
    return step * base;
  }

  function drawGrid(ctx, pad, width, height, maxValue, fmt) {
    const plotW = width - pad.l - pad.r;
    const plotH = height - pad.t - pad.b;
    ctx.save();
    ctx.strokeStyle = COLORS.grid;
    ctx.fillStyle = COLORS.text;
    ctx.font = "11px Inter, system-ui, sans-serif";
    ctx.textAlign = "right";
    ctx.textBaseline = "middle";
    for (let i = 0; i <= 4; i++) {
      const y = pad.t + (plotH * i) / 4;
      ctx.beginPath();
      ctx.moveTo(pad.l, y + 0.5);
      ctx.lineTo(pad.l + plotW, y + 0.5);
      ctx.stroke();
      const value = maxValue * (1 - i / 4);
      ctx.fillText(fmt(value), pad.l - 8, y);
    }
    ctx.restore();
    return { plotW, plotH };
  }

  function axisTime(ts, span) {
    if (span <= 86400) return fmtClock(ts);
    if (span <= 7 * 86400) return fmtDateShort(ts) + " " + pad2(new Date(ts * 1000).getHours()) + "时";
    return fmtDateShort(ts);
  }

  function drawXLabels(ctx, pad, width, items, xOf, height, labelFor) {
    if (!items.length) return;
    ctx.save();
    ctx.fillStyle = COLORS.text;
    ctx.font = "11px Inter, system-ui, sans-serif";
    ctx.textBaseline = "top";
    const count = Math.min(6, items.length);
    const step = Math.max(1, Math.floor(items.length / count));
    for (let i = 0; i < items.length; i += step) {
      const x = xOf(items[i]);
      const label = labelFor ? labelFor(items[i].t) : fmtClock(items[i].t);
      ctx.textAlign = i === 0 ? "left" : i + step >= items.length ? "right" : "center";
      ctx.fillText(label, Math.min(Math.max(x, pad.l), width - pad.r), height - pad.b + 8);
    }
    ctx.restore();
  }

  function drawTimeSeries(canvas, items, series, opts = {}) {
    const { ctx, width, height } = prepare(canvas);
    const pad = { l: 62, r: 14, t: 12, b: 26 };
    if (!items.length) {
      ctx.save();
      ctx.fillStyle = COLORS.text;
      ctx.font = "13px Inter, system-ui, sans-serif";
      ctx.textAlign = "center";
      ctx.fillText("该时段暂无数据", width / 2, height / 2);
      ctx.restore();
      return;
    }
    const fmt = opts.format || fmtRate;
    let maxValue = 0;
    series.forEach((s) => {
      items.forEach((item) => {
        maxValue = Math.max(maxValue, Number(item[s.key]) || 0);
      });
    });
    maxValue = niceMax(maxValue * 1.08);
    const { plotW, plotH } = drawGrid(ctx, pad, width, height, maxValue, fmt);
    const tMin = items[0].t;
    const tMax = items[items.length - 1].t || tMin + 1;
    const span = Math.max(1, tMax - tMin);
    const xOf = (item) => pad.l + ((item.t - tMin) / span) * plotW;
    const yOf = (v) => pad.t + plotH - (Math.max(0, v) / maxValue) * plotH;

    series.forEach((s, idx) => {
      const color = s.color;
      const pts = items.map((item) => ({ x: xOf(item), y: yOf(Number(item[s.key]) || 0) }));
      if (opts.fill !== false) {
        const grad = ctx.createLinearGradient(0, pad.t, 0, pad.t + plotH);
        grad.addColorStop(0, color + "55");
        grad.addColorStop(0.65, color + "12");
        grad.addColorStop(1, color + "00");
        ctx.beginPath();
        ctx.moveTo(pts[0].x, pad.t + plotH);
        pts.forEach((p) => ctx.lineTo(p.x, p.y));
        ctx.lineTo(pts[pts.length - 1].x, pad.t + plotH);
        ctx.closePath();
        ctx.fillStyle = grad;
        ctx.fill();
      }
      ctx.beginPath();
      pts.forEach((p, i) => (i ? ctx.lineTo(p.x, p.y) : ctx.moveTo(p.x, p.y)));
      ctx.strokeStyle = color;
      ctx.lineWidth = idx === 0 ? 2 : 1.6;
      ctx.lineJoin = "round";
      ctx.lineCap = "round";
      ctx.shadowColor = color + "66";
      ctx.shadowBlur = 8;
      ctx.stroke();
      ctx.shadowBlur = 0;
    });

    drawXLabels(ctx, pad, width, items, xOf, height, (t) => axisTime(t, span));
  }

  function drawBars(canvas, rows, opts = {}) {
    const { ctx, width, height } = prepare(canvas);
    const pad = { l: 66, r: 14, t: 14, b: 30 };
    if (!rows.length) {
      ctx.save();
      ctx.fillStyle = COLORS.text;
      ctx.font = "13px Inter, system-ui, sans-serif";
      ctx.textAlign = "center";
      ctx.fillText("暂无数据", width / 2, height / 2);
      ctx.restore();
      return;
    }
    const plotW = width - pad.l - pad.r;
    const plotH = height - pad.t - pad.b;
    let maxValue = 0;
    rows.forEach((r) => {
      maxValue = Math.max(maxValue, r.tx, r.rx);
    });
    maxValue = niceMax(maxValue * 1.1);
    drawGrid(ctx, pad, width, height, maxValue, fmtBytes);
    const groupW = plotW / rows.length;
    const barW = Math.max(2, Math.min(18, groupW * 0.32));
    const colors = opts.colors || { rx: COLORS.rx, tx: COLORS.tx };
    rows.forEach((row, i) => {
      const x = pad.l + groupW * i + groupW / 2;
      [
        { value: row.rx, color: colors.rx },
        { value: row.tx, color: colors.tx },
      ].forEach((bar, j) => {
        const h = Math.max(0, (bar.value / maxValue) * plotH);
        const bx = x + (j === 0 ? -barW - 1 : 1);
        const by = pad.t + plotH - h;
        ctx.fillStyle = bar.color + "cc";
        if (h > 3) {
          ctx.beginPath();
          const r = Math.min(3, barW / 2, h / 2);
          ctx.moveTo(bx, by + h);
          ctx.lineTo(bx, by + r);
          ctx.quadraticCurveTo(bx, by, bx + r, by);
          ctx.lineTo(bx + barW - r, by);
          ctx.quadraticCurveTo(bx + barW, by, bx + barW, by + r);
          ctx.lineTo(bx + barW, by + h);
          ctx.closePath();
          ctx.fill();
        } else if (h > 0) {
          ctx.fillRect(bx, by, barW, h);
        }
      });
    });
    ctx.save();
    ctx.fillStyle = COLORS.text;
    ctx.font = "11px Inter, system-ui, sans-serif";
    ctx.textBaseline = "top";
    const step = Math.max(1, Math.ceil(rows.length / Math.max(3, Math.floor(plotW / 64))));
    rows.forEach((row, i) => {
      if (i % step !== 0 && i !== rows.length - 1) return;
      const x = pad.l + groupW * i + groupW / 2;
      ctx.textAlign = i === 0 ? "left" : i === rows.length - 1 ? "right" : "center";
      ctx.fillText(row.label, x, height - pad.b + 9);
    });
    ctx.restore();
  }

  function drawSpark(canvas, values, color) {
    const { ctx, width, height } = prepare(canvas);
    if (!values.length) return;
    const max = Math.max(1, ...values);
    const step = width / Math.max(1, values.length - 1);
    ctx.beginPath();
    values.forEach((v, i) => {
      const x = i * step;
      const y = height - 3 - (v / max) * (height - 6);
      i ? ctx.lineTo(x, y) : ctx.moveTo(x, y);
    });
    ctx.strokeStyle = color;
    ctx.lineWidth = 1.6;
    ctx.lineJoin = "round";
    ctx.stroke();
    const grad = ctx.createLinearGradient(0, 0, 0, height);
    grad.addColorStop(0, color + "55");
    grad.addColorStop(1, color + "00");
    ctx.lineTo(width, height);
    ctx.lineTo(0, height);
    ctx.closePath();
    ctx.fillStyle = grad;
    ctx.fill();
  }

  function setGauge(el, score, color) {
    const len = 257.6;
    const clamped = Math.max(0, Math.min(100, Number(score) || 0));
    el.style.stroke = color;
    el.setAttribute("stroke", color);
    el.setAttribute("stroke-dasharray", `${(len * clamped) / 100} 999`);
  }

  // ------------------------------------------------------------------- render
  function renderStatus(data) {
    state.status = data;
    const chip = $("#serviceStatus");
    const ok = data.collecting;
    chip.classList.toggle("ok", ok);
    chip.classList.toggle("bad", !ok);
    $("span", chip).textContent = ok ? "采集运行中" : "采样已停止";

    const select = $("#ifaceSelect");
    const current = state.iface || data.iface;
    const allLabel = "全部物理网卡（总计）";
    const shown = data.interfaces
      .slice()
      .sort((a, b) => Number(Boolean(a.virtual)) - Number(Boolean(b.virtual)));
    const names = ["all"].concat(shown.map((i) => i.name));
    select.innerHTML =
      `<option value="all">${allLabel}</option>` +
      shown
        .map((i) => {
          const stateTag = i.state === "up" || i.ipv4 || i.ipv6 ? "" : "（未连接）";
          const virtualTag = i.virtual ? "（虚拟网卡）" : "";
          const ip = i.ipv4 ? ` · ${i.ipv4}` : i.ipv6 ? ` · ${i.ipv6}` : "";
          return `<option value="${escapeHtml(i.name)}">${escapeHtml(i.name + ip + virtualTag + stateTag)}</option>`;
        })
        .join("");
    if (names.includes(current)) select.value = current;
    else if (names.includes(data.iface)) select.value = data.iface;
    else select.value = "all";

    const currentLabel = current === "all" ? allLabel : current || "—";
    $("#liveFootLeft").textContent = `${currentLabel} · 每 ${data.sample_interval} 秒采样 · 端口统计${data.ports_enabled ? "开" : "关"}`;
    const info = current === "all" ? null : data.interfaces.find((i) => i.name === current);
    if (info && info.speed_mbps) {
      const virtualNote = info.virtual ? " · 虚拟网卡，容器/VM 流量按内网估算" : "";
      $("#liveFootRight").textContent = `${info.state} · 链路 ${Math.round(info.speed_mbps)} Mbps${virtualNote} · 数据库 ${fmtBytes(data.db.db_bytes + data.db.wal_bytes)}`;
    } else {
      const virtualNote = info && info.virtual ? " · 虚拟网卡，容器/VM 流量按内网估算" : "";
      $("#liveFootRight").textContent = current === "all"
        ? `全部物理网卡汇总 · 数据库 ${fmtBytes(data.db.db_bytes + data.db.wal_bytes)}`
        : `${info ? info.state : ""}${virtualNote} · 数据库 ${fmtBytes(data.db.db_bytes + data.db.wal_bytes)}`;
    }
    $("#aboutVersion").textContent = data.version;
    updateClassNote();
    $("#aboutDataDir").textContent = data.data_dir;
    $("#aboutDb").textContent = `${data.db.minute_rows} 条分钟记录 · ${fmtBytes(data.db.db_bytes + data.db.wal_bytes)}`;
    $("#aboutSampling").textContent = ok
      ? `运行中，每 ${data.sample_interval} 秒，最近采样 ${fmtDateTime(data.last_sample_ts)}`
      : "未采集";
    $("#aboutTz").textContent = `${data.timezone}（UTC${data.tz_offset_min >= 0 ? "+" : ""}${(data.tz_offset_min / 60).toFixed(0)}）`;
    $("#aboutPorts").textContent = data.class_available
      ? "可用（TCP established，已启用公网/内网分类）"
      : data.ss_available
      ? "部分可用（无连接或分类数据不足）"
      : data.ss_error || "不可用";
  }

  function updateFlowBar(prefix, wan, lan, unknown, colors) {
    const total = wan + lan + unknown;
    const bar = $("#" + prefix + "FlowBar");
    if (!bar) return;
    const segs = Array.from(bar.querySelectorAll(".seg"));
    const widths = total > 0 ? [wan / total, lan / total, unknown / total] : [0, 0, 0];
    const palette = [colors.wan, colors.lan, "#647a94"];
    segs.forEach((seg, i) => {
      seg.style.width = (widths[i] * 100).toFixed(2) + "%";
      seg.style.background = palette[i];
    });
    $("#" + prefix + "FlowTotal").textContent = total > 0 ? fmtRate(total) : "—";
    const parts = [
      { name: "公网", value: wan, color: colors.wan },
      { name: "内网", value: lan, color: colors.lan },
      { name: "未识别", value: unknown, color: "#647a94" },
    ];
    $("#" + prefix + "FlowValues").innerHTML =
      total > 0
        ? parts
            .map(
              (part) =>
                `<span><i class="dot" style="background:${part.color}"></i>${part.name} <b>${fmtRate(part.value)}</b></span>`
            )
            .join("")
        : `<span>暂无流量</span>`;
  }

  function renderFlow(cls, today) {
    const c = cls || {};
    const rxWan = Number(c.rx_wan_bps) || 0;
    const rxLan = Number(c.rx_lan_bps) || 0;
    const rxUnknown = Number(c.rx_unclassified_bps) || 0;
    const txWan = Number(c.tx_wan_bps) || 0;
    const txLan = Number(c.tx_lan_bps) || 0;
    const txUnknown = Number(c.tx_unclassified_bps) || 0;
    updateFlowBar("rx", rxWan, rxLan, rxUnknown, { wan: "#38bdf8", lan: "#34d399" });
    updateFlowBar("tx", txWan, txLan, txUnknown, { wan: "#fbbf24", lan: "#a78bfa" });

    const total = rxWan + rxLan + rxUnknown + txWan + txLan + txUnknown;
    const known = rxWan + rxLan + txWan + txLan;
    const coverageEl = $("#flowCoverage");
    if (!c.available) {
      coverageEl.textContent = "分类不可用";
      $("#flowMeta").textContent =
        "未获得端口级分类数据（需要 ss 与端口统计）。当前只显示公网/内网无法拆分的总量；风险改用网卡全量流量评估。";
      return;
    }
    const pct = total > 0 ? (known / total) * 100 : 0;
    coverageEl.textContent = total > 0 ? `已识别 ${pct.toFixed(0)}%` : "等待流量";
    coverageEl.title = "已识别 = TCP 对端实测归类为公网 + 内网；其余流量保留为未归因";
    const t = today || {};
    const unclassifiedToday = Number(t.tx_unclassified_bytes) || 0;
    $("#flowMeta").textContent =
      `实时流量分类（仅 TCP 对端实测归类，未归因不猜成公网）。今日上行：公网 ${fmtBytes(t.tx_wan_bytes)} · 内网 ${fmtBytes(t.tx_lan_bytes)}` +
      (unclassifiedToday > 0 ? ` · 未识别 ${fmtBytes(unclassifiedToday)}` : "");
  }

  function renderLive(data) {
    state.live = data;
    const now = data.now || {};
    const rx = rateParts(now.rx_bps);
    const tx = rateParts(now.tx_bps);
    $("#rxValue").textContent = rx.value;
    $("#rxUnit").textContent = rx.unit;
    $("#txValue").textContent = tx.value;
    $("#txUnit").textContent = tx.unit;
    $("#rxMbps").textContent = fmtMbps(now.rx_bps);
    $("#txMbps").textContent = fmtMbps(now.tx_bps);
    $("#rxPps").textContent = `${fmtNum(now.rx_pps)} pps`;
    $("#txPps").textContent = `${fmtNum(now.tx_pps)} pps`;
    $("#rxHint").textContent = data.conns != null ? `并发 ${fmtNum(data.conns)}` : "";
    $("#txHint").textContent = data.peers != null ? `对端 ${fmtNum(data.peers)}` : "";

    const series = data.series || [];
    const today = data.today || {};
    renderFlow(data.class || {}, today);

    drawSpark($("#rxSpark"), series.map((p) => p.rx_bps), COLORS.rx);
    drawSpark($("#txSpark"), series.map((p) => p.tx_bps), COLORS.tx);

    $("#todayTx").textContent = ((today.tx_bytes || 0) / GB).toFixed(2);
    $("#todayRx").textContent = ((today.rx_bytes || 0) / GB).toFixed(2);
    $("#todayTxBytes").textContent = `公网 ${fmtBytes(today.tx_wan_bytes)} · 内网 ${fmtBytes(today.tx_lan_bytes)}`;
    $("#todayRxBytes").textContent = `公网 ${fmtBytes(today.rx_wan_bytes)} · 内网 ${fmtBytes(today.rx_lan_bytes)}`;
    $("#todayTxRatio").textContent = today.tx_bytes
      ? `公网上行 ${fmtPct((Number(today.tx_wan_bytes) || 0) / today.tx_bytes)}`
      : "—";
    $("#todayPeakTx").textContent = `峰值 ${fmtRate(today.peak_tx_bps || 0)}`;
    $("#todayTxMeter").style.width = `${Math.min(100, ((today.tx_bytes || 0) / GB / 100) * 100)}%`;
    $("#todayRxMeter").style.width = `${Math.min(100, ((today.rx_bytes || 0) / GB / 200) * 100)}%`;

    const scope = state.scope.live;
    const colors = SCOPE_COLORS[scope] || SCOPE_COLORS.all;
    applyLegend("live", scope);
    const empty = $("#liveEmpty");
    if (series.length >= 2) {
      empty.hidden = true;
      drawTimeSeries(
        $("#liveChart"),
        series.map((p) => ({ t: p.ts, rx: rateFor(p, scope, "rx"), tx: rateFor(p, scope, "tx") })),
        [
          { key: "rx", color: colors.rx },
          { key: "tx", color: colors.tx },
        ]
      );
    } else {
      empty.hidden = false;
    }
    const note = scopeNote(scope, (data.class || {}).available);
    $("#liveMeta").textContent =
      `${state.iface || "—"} · ${SCOPE_NAMES[scope]} · 最近 ${series.length} 个采样点` +
      (note ? ` · ${note}` : "");

    if (data.risk) renderRiskCard(data.risk, false);
    renderPortsLive(data.ports || []);
  }

  function renderPortsLive(ports) {
    const tbody = $("#portsLive tbody");
    if (!ports.length) {
      tbody.innerHTML = `<tr class="empty-row"><td colspan="7">暂无端口数据（需要 ss 或没有 established 连接）</td></tr>`;
      return;
    }
    tbody.innerHTML = ports
      .slice(0, 30)
      .map((p) => {
        const tx = p.tx_bps > 0 ? rateParts(p.tx_bps).text : "—";
        const rx = p.rx_bps > 0 ? rateParts(p.rx_bps).text : "—";
        const txWan = p.tx_wan_bps > 0 ? rateParts(p.tx_wan_bps).text : "—";
        const txLan = p.tx_lan_bps > 0 ? rateParts(p.tx_lan_bps).text : "—";
        return `<tr class="clickable" data-port="${p.port}">
          <td class="port-cell">${p.port}</td>
          <td class="num">${tx}</td>
          <td class="num">${txWan}</td>
          <td class="num">${txLan}</td>
          <td class="num">${rx}</td>
          <td class="num">${fmtNum(p.conns)}</td>
          <td class="num">${fmtNum(p.peers)}</td>
        </tr>`;
      })
      .join("");
  }

  function renderRiskCard(risk, full) {
    // /api/live 只返回精简风险对象；不要用它覆盖完整评估里的概率、置信度和因子。
    if (!Array.isArray(risk.factors) && state.risk && Array.isArray(state.risk.factors)) {
      risk = Object.assign({}, state.risk, risk);
    }
    const score = Number(risk.score) || 0;
    const color = levelColor(risk.level);
    $("#riskScore").textContent = score.toFixed(1);
    setGauge($("#gaugeValue"), score, color);
    const lvl = $("#riskLevel");
    lvl.textContent = risk.level_label || "—";
    lvl.style.color = color;
    lvl.style.background = color + "18";
    lvl.style.borderColor = color + "44";
    $("#riskSummary").textContent = risk.summary || "等待数据…";
    $("#riskConfidence").textContent = risk.confidence_label || "—";
    $("#riskProbability").textContent = `参考判定概率：${risk.probability_band || "—"}`;
    const upper = Number(risk.score_upper);
    const upperEl = $("#riskUpper");
    if (upperEl) {
      const bounded = Boolean(risk.basis && risk.basis.bounded) && Number.isFinite(upper);
      upperEl.hidden = !bounded;
      if (bounded) upperEl.textContent = `分类盲区上限：${upper.toFixed(1)}（未识别全为公网）`;
    }

    const factors = (risk.factors || []).slice().sort((a, b) => b.points - a.points).slice(0, 3);
    $("#riskTopFactors").innerHTML = factors.length
      ? factors
          .map(
            (f) => `<li>
              <span class="rlabel">${escapeHtml(f.label)}</span>
              <span class="rpoints">${f.points.toFixed(1)} 分</span>
              <span class="rbar"><i class="${f.status}" style="width:${Math.round(f.norm * 100)}%"></i></span>
            </li>`
          )
          .join("")
      : `<li><span class="rlabel">暂无足够数据</span></li>`;
    if (full) renderRiskFull(risk);
  }

  function renderRiskFull(risk) {
    state.risk = risk;
    const score = Number(risk.score) || 0;
    const color = levelColor(risk.level);
    $("#riskScoreBig").textContent = score.toFixed(1);
    setGauge($("#gaugeValueBig"), score, color);
    const lvl = $("#riskLevelBig");
    lvl.textContent = risk.level_label || "—";
    lvl.style.color = color;
    lvl.style.background = color + "18";
    lvl.style.borderColor = color + "44";
    $("#riskSummaryBig").textContent = risk.summary || "—";
    $("#riskProbabilityBig").textContent = `参考判定概率：${risk.probability_band || "—"}`;
    const upperBig = Number(risk.score_upper);
    const upperBigEl = $("#riskUpperBig");
    if (upperBigEl) {
      const bounded = Boolean(risk.basis && risk.basis.bounded) && Number.isFinite(upperBig);
      upperBigEl.hidden = !bounded;
      if (bounded) upperBigEl.textContent = `分类盲区上限：${upperBig.toFixed(1)}（若未识别流量全部为公网，风险上限）`;
    }
    $("#riskConfidenceBig").textContent = risk.confidence_label || "—";
    $("#riskDisclaimer").textContent = risk.disclaimer || "";
    const basis = risk.basis || {};
    if (basis.note) {
      const coverage = Number(basis.class_coverage || 0) * 100;
      const classified = Number(basis.classified_share || 0) * 100;
      const scopeText = basis.bounded ? "已识别公网上行（未识别未计入）" : basis.mode === "wan" ? "公网上行" : "网卡全量上行";
      $("#riskBasis").textContent =
        `评估口径：${scopeText} · 分类覆盖 ${coverage.toFixed(0)}% · 已分类流量占比 ${classified.toFixed(0)}%。${basis.note}`;
    } else {
      $("#riskBasis").textContent = "评估口径：网卡全量上行（未获得公网/内网分类）。";
    }

    const m = risk.metrics || {};
    $("#mRatio").textContent = fmtPct(m.uplink_ratio);
    $("#mDaily").textContent = (m.effective_daily_upload_gb || 0).toFixed(1) + " GB";
    $("#mMonth").textContent = (m.effective_month_upload_gb || 0).toFixed(0) + " GB";
    $("#mSustained").textContent = fmtPct(
      (m.sustained_minutes || 0) / Math.max(1, m.sampled_minutes || 1)
    );
    $("#mConns").textContent = fmtNum(m.conns_p95) + " 条";
    $("#mPeers").textContent = fmtNum(m.peers_p95) + " 个";
    $("#mNight").textContent = fmtPct(m.night_share);
    $("#mHours").textContent = (m.hours_of_data || 0).toFixed(1) + " 小时";

    $("#factorList").innerHTML = (risk.factors || [])
      .map((f) => {
        const pct = Math.round(f.norm * 100);
        return `<div class="factor" data-factor="${escapeHtml(f.key)}">
          <div>
            <div class="fname">${escapeHtml(f.label)}</div>
            <div class="fmeasured">实测 ${escapeHtml(f.measured)}</div>
          </div>
          <div>
            <div class="ftrack"><i class="${f.status}" style="width:${pct}%;background:${levelColor(
          f.status === "ok" ? "ok" : f.status === "watch" ? "warn" : f.status === "high" ? "high" : "critical"
        )}"></i></div>
            <span class="fthreshold">阈值：${escapeHtml(f.threshold)}</span>
          </div>
          <div class="fpoints"><strong>${f.points.toFixed(1)}</strong><span>贡献分</span></div>
          <div class="fdetail">${escapeHtml(f.detail)}<br><strong>建议：</strong>${escapeHtml(f.advice)}</div>
        </div>`;
      })
      .join("");

    $("#adviceList").innerHTML = (risk.advice || []).map((a) => `<li>${escapeHtml(a)}</li>`).join("");
    $("#eventsTable tbody").innerHTML = (risk.events || []).length
      ? risk.events
          .map((e) => {
            const levelClass = e.level === "critical" ? COLORS.critical : COLORS.warn;
            return `<tr><td>${fmtDateTime(e.ts)}</td>
              <td><span class="tag" style="color:${levelClass};border-color:${levelClass}55">${e.level === "critical" ? "严重" : "提醒"}</span></td>
              <td>${e.kind === "daily_upload" ? "日上行" : "风险分"}</td>
              <td>${escapeHtml(e.message)}</td></tr>`;
          })
          .join("")
      : `<tr class="empty-row"><td colspan="4">暂无告警</td></tr>`;

    drawRiskHistory(risk.history || []);
  }

  function drawRiskHistory(rows) {
    const canvas = $("#riskHistoryChart");
    if (!rows.length) {
      const { ctx, width, height } = prepare(canvas);
      ctx.fillStyle = COLORS.text;
      ctx.font = "13px Inter, system-ui, sans-serif";
      ctx.textAlign = "center";
      ctx.fillText("暂无历史评估（每小时记录一次）", width / 2, height / 2);
      return;
    }
    const items = rows.map((r) => ({ t: r.ts, v: r.score }));
    const { ctx, width, height } = prepare(canvas);
    const pad = { l: 46, r: 14, t: 14, b: 26 };
    const plotW = width - pad.l - pad.r;
    const plotH = height - pad.t - pad.b;
    const tMin = items[0].t;
    const tMax = items[items.length - 1].t || tMin + 1;
    const span = Math.max(1, tMax - tMin);
    const xOf = (t) => pad.l + ((t - tMin) / span) * plotW;
    const yOf = (v) => pad.t + plotH - (Math.min(100, Math.max(0, v)) / 100) * plotH;

    ctx.save();
    ctx.strokeStyle = COLORS.grid;
    ctx.fillStyle = COLORS.text;
    ctx.font = "11px Inter, system-ui, sans-serif";
    ctx.textAlign = "right";
    ctx.textBaseline = "middle";
    [0, 25, 50, 72, 100].forEach((v) => {
      const y = yOf(v);
      ctx.beginPath();
      ctx.setLineDash(v === 25 || v === 50 || v === 72 ? [4, 4] : []);
      ctx.moveTo(pad.l, y);
      ctx.lineTo(pad.l + plotW, y);
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.fillText(String(v), pad.l - 8, y);
    });
    ctx.restore();

    const grad = ctx.createLinearGradient(0, pad.t, 0, pad.t + plotH);
    grad.addColorStop(0, "rgba(248,113,113,0.28)");
    grad.addColorStop(0.6, "rgba(251,191,36,0.12)");
    grad.addColorStop(1, "rgba(52,211,153,0.02)");
    ctx.beginPath();
    ctx.moveTo(xOf(items[0].t), pad.t + plotH);
    items.forEach((p) => ctx.lineTo(xOf(p.t), yOf(p.v)));
    ctx.lineTo(xOf(items[items.length - 1].t), pad.t + plotH);
    ctx.closePath();
    ctx.fillStyle = grad;
    ctx.fill();

    ctx.beginPath();
    items.forEach((p, i) => {
      const x = xOf(p.t);
      const y = yOf(p.v);
      i ? ctx.lineTo(x, y) : ctx.moveTo(x, y);
    });
    ctx.strokeStyle = COLORS.tx;
    ctx.lineWidth = 2;
    ctx.stroke();
    ctx.save();
    ctx.fillStyle = COLORS.text;
    ctx.font = "11px Inter, system-ui, sans-serif";
    ctx.textBaseline = "top";
    ctx.textAlign = "left";
    ctx.fillText(fmtDateTime(items[0].t), pad.l, height - pad.b + 8);
    ctx.textAlign = "right";
    ctx.fillText(fmtDateTime(items[items.length - 1].t), width - pad.r, height - pad.b + 8);
    ctx.restore();
  }

  function splitText(wan, lan, unclassified) {
    let text = `公网 ${fmtBytes(wan)} · 内网 ${fmtBytes(lan)}`;
    if (unclassified > 0) text += ` · 未识别 ${fmtBytes(unclassified)}`;
    return text;
  }

  function sumField(rows, key) {
    return rows.reduce((sum, row) => sum + (Number(row[key]) || 0), 0);
  }

  function splitRowsText(rows, direction, divisor = 1, prefix = "") {
    if (!rows.length) return "—";
    const total = sumField(rows, direction + "_bytes");
    const wan = sumField(rows, direction + "_wan_bytes");
    const lan = sumField(rows, direction + "_lan_bytes");
    if (total > 0 && wan === 0 && lan === 0) return prefix + "公网/内网未分类";
    return prefix + splitText(wan / divisor, lan / divisor, Math.max(0, total - wan - lan) / divisor);
  }

  function renderRange(data) {
    state.rangeData = data;
    const t = data.totals || {};
    const total = (t.rx_bytes || 0) + (t.tx_bytes || 0);
    $("#rangeTx").textContent = fmtBytes(t.tx_bytes || 0);
    $("#rangeRx").textContent = fmtBytes(t.rx_bytes || 0);
    $("#rangeRatio").textContent = total ? fmtPct((t.tx_bytes || 0) / total) : "—";
    $("#rangePeak").textContent = fmtRate(t.peak_tx_bps || 0);
    const spanSec = Math.max(1, data.end - data.start);
    const spanDays = spanSec / 86400;
    const spanHours = Math.max(1 / 60, spanSec / 3600);
    const perDay = spanDays >= 1;
    const unit = perDay ? "GB/天" : "GB/小时";
    const divisor = perDay ? spanDays : spanHours;
    $("#rangeTxSub").textContent = `约 ${((t.tx_bytes || 0) / GB / divisor).toFixed(2)} ${unit}`;
    $("#rangeRxSub").textContent = `约 ${((t.rx_bytes || 0) / GB / divisor).toFixed(2)} ${unit}`;
    $("#rangeTxSplit").textContent = splitText(
      t.tx_wan_bytes || 0,
      t.tx_lan_bytes || 0,
      t.tx_unclassified_bytes || 0
    );
    $("#rangeRxSplit").textContent = splitText(
      t.rx_wan_bytes || 0,
      t.rx_lan_bytes || 0,
      t.rx_unclassified_bytes || 0
    );
    const wanTotal = (t.rx_wan_bytes || 0) + (t.tx_wan_bytes || 0);
    $("#rangeRatioSplit").textContent = wanTotal
      ? `公网口径 ${fmtPct((t.tx_wan_bytes || 0) / wanTotal)}`
      : "公网口径 —";
    $("#rangeRatioSub").textContent = `总流量 ${fmtBytes(total)}`;
    const avgTx = (t.tx_bytes || 0) / spanSec;
    $("#rangePeakSub").textContent = `区间均值 ${fmtRate(avgTx)} · 全量峰值`;

    const scope = state.scope.range;
    const colors = SCOPE_COLORS[scope] || SCOPE_COLORS.all;
    applyLegend("range", scope);
    const scopeText = SCOPE_NAMES[scope];
    $("#rangeMeta").textContent =
      `${fmtDateTime(data.start)} → ${fmtDateTime(data.end)} · ${data.bucket >= 3600 ? data.bucket / 3600 + " 小时" : data.bucket / 60 + " 分钟"}聚合 · ${scopeText}`;

    const series = (data.series || []).map((p) => ({
      t: p.t,
      rx: bytesFor(p, scope, "rx") / data.bucket,
      tx: bytesFor(p, scope, "tx") / data.bucket,
      rx_bytes: p.rx_bytes,
      tx_bytes: p.tx_bytes,
      rx_wan_bytes: p.rx_wan_bytes,
      tx_wan_bytes: p.tx_wan_bytes,
      rx_lan_bytes: p.rx_lan_bytes,
      tx_lan_bytes: p.tx_lan_bytes,
      peak_tx_bps: p.peak_tx_bps,
    }));
    drawTimeSeries(
      $("#rangeChart"),
      series,
      [
        { key: "rx", color: colors.rx },
        { key: "tx", color: colors.tx },
      ],
      { format: fmtRate }
    );

    const tbody = $("#rangeBuckets tbody");
    tbody.innerHTML = series.length
      ? series
          .slice()
          .reverse()
          .slice(0, 240)
          .map((p) => {
            const tot = p.rx_bytes + p.tx_bytes;
            return `<tr><td>${fmtDateTime(p.t)}</td>
              <td class="num">${fmtBytes(p.rx_bytes)}</td>
              <td class="num">${fmtBytes(p.tx_bytes)}</td>
              <td class="num">${splitBytes(p, "tx", p.tx_wan_bytes)}</td>
              <td class="num">${splitBytes(p, "tx", p.tx_lan_bytes)}</td>
              <td class="num">${tot ? fmtPct(p.tx_bytes / tot) : "—"}</td>
              <td class="num">${fmtRate(p.peak_tx_bps)}</td></tr>`;
          })
          .join("")
      : `<tr class="empty-row"><td colspan="7">该时段没有采样数据</td></tr>`;

    const ports = (data.ports || []).slice(0, 40);
    $("#rangePorts tbody").innerHTML = ports.length
      ? ports
          .map(
            (p) => `<tr class="clickable" data-port="${p.port}"><td class="port-cell">${p.port}</td>
              <td class="num">${fmtBytes(p.tx_bytes)}</td>
              <td class="num">${splitBytes(p, "tx", p.tx_wan_bytes)}</td>
              <td class="num">${splitBytes(p, "tx", p.tx_lan_bytes)}</td>
              <td class="num">${fmtBytes(p.rx_bytes)}</td>
              <td class="num">${fmtNum(p.conns)}</td>
              <td class="num">${fmtNum(p.peers)}</td>
              <td class="num">${fmtRate(p.peak_tx_bps)}</td></tr>`
          )
          .join("")
      : `<tr class="empty-row"><td colspan="8">该时段没有端口级数据（端口统计仅保留近 7 天）</td></tr>`;

    $("#exportRange").href = `${appUrl("/api/export.csv")}?${ifaceQuery()}&start=${data.start}&end=${data.end}&granularity=minute${authQuery()}`;
    filterPortRows();
    if (state.portLookupPort) {
      fetchPortLookup(state.portLookupPort, data.start, data.end, true);
    }
  }

  function renderDaily(data) {
    state.dailyData = data;
    const rows = data.rows || [];
    const scope = state.scope.daily;
    const colors = SCOPE_COLORS[scope] || SCOPE_COLORS.all;
    const totalTx = rows.reduce((sum, r) => sum + bytesFor(r, scope, "tx"), 0);
    const totalRx = rows.reduce((sum, r) => sum + bytesFor(r, scope, "rx"), 0);
    const wanTx = rows.reduce((sum, r) => sum + (Number(r.tx_wan_bytes) || 0), 0);
    const lanTx = rows.reduce((sum, r) => sum + (Number(r.tx_lan_bytes) || 0), 0);
    const wanRx = rows.reduce((sum, r) => sum + (Number(r.rx_wan_bytes) || 0), 0);
    const lanRx = rows.reduce((sum, r) => sum + (Number(r.rx_lan_bytes) || 0), 0);
    const activeDays = rows.length || 1;
    $("#dailyTxTotal").textContent = fmtBytes(totalTx);
    $("#dailyRxTotal").textContent = fmtBytes(totalRx);
    $("#dailyTxAvg").textContent = `日均 ${fmtBytes(totalTx / activeDays)} · 公网日均 ${fmtBytes(
      wanTx / activeDays
    )}`;
    $("#dailyRxAvg").textContent = `日均 ${fmtBytes(totalRx / activeDays)} · 公网日均 ${fmtBytes(
      wanRx / activeDays
    )}`;
    const maxRow = rows.reduce(
      (best, r) => (!best || bytesFor(r, scope, "tx") > bytesFor(best, scope, "tx") ? r : best),
      null
    );
    $("#dailyMax").textContent = maxRow ? fmtBytes(bytesFor(maxRow, scope, "tx")) : "—";
    $("#dailyMaxDay").textContent = maxRow ? maxRow.day : "—";
    $("#dailyOver").textContent = `${rows.filter((r) => bytesFor(r, scope, "tx") > 50 * GB).length} 天`;

    drawBars(
      $("#dailyChart"),
      rows.map((r) => ({
        label: r.day.slice(5),
        tx: bytesFor(r, scope, "tx"),
        rx: bytesFor(r, scope, "rx"),
      })),
      { colors }
    );

    $("#dailyTable tbody").innerHTML = rows.length
      ? rows
          .slice()
          .reverse()
          .map((r) => {
            const total = r.rx_bytes + r.tx_bytes;
            const nightShare = r.tx_bytes ? r.night_tx_bytes / r.tx_bytes : 0;
            return `<tr><td>${r.day}</td>
              <td class="num">${fmtBytes(r.tx_bytes)}</td>
              <td class="num">${splitBytes(r, "tx", r.tx_wan_bytes)}</td>
              <td class="num">${splitBytes(r, "tx", r.tx_lan_bytes)}</td>
              <td class="num">${fmtBytes(r.rx_bytes)}</td>
              <td class="num">${total ? fmtPct(r.tx_bytes / total) : "—"}</td>
              <td class="num">${fmtPct(nightShare)}</td>
              <td class="num">${fmtRate(r.peak_tx_bps)}</td>
              <td class="num">${fmtMinutes(r.minutes)}</td></tr>`;
          })
          .join("")
      : `<tr class="empty-row"><td colspan="9">暂无每日数据</td></tr>`;
    const nowSec = Math.floor(Date.now() / 1000);
    $("#exportDaily").href = `${appUrl("/api/export.csv")}?${ifaceQuery()}&granularity=day&start=${nowSec - 400 * 86400}&end=${nowSec}${authQuery()}`;
    // 让汇总行的小字与当前口径一致
    $("#dailyStats").classList.toggle("scope-lan", scope === "lan");
  }

  function updateClassNote() {
    const note = $("#classNote");
    if (!note) return;
    const base = "总量取自物理网卡计数器；TCP 对端按实测地址归类，接口总量与已识别分类的差额保留为未归因，不再按接口角色猜成公网或内网。";
    const totals = state.rangeData && state.rangeData.totals;
    let coverage = "";
    if (totals && Number(totals.tx_bytes) > 0) {
      const classified = (Number(totals.tx_wan_bytes) || 0) + (Number(totals.tx_lan_bytes) || 0);
      coverage = ` 当前上行分类覆盖 ${fmtPct(classified / totals.tx_bytes)}。`;
    }
    note.textContent = base + coverage;
  }

  function renderMonthly(data) {
    state.monthlyData = data;
    const rows = data.rows || [];
    const scope = state.scope.monthly;
    const colors = SCOPE_COLORS[scope] || SCOPE_COLORS.all;
    const year = new Date().getFullYear();
    const thisYear = rows.filter((r) => r.month.startsWith(String(year)));
    const yearTx = thisYear.reduce((sum, r) => sum + bytesFor(r, scope, "tx"), 0);
    const yearRx = thisYear.reduce((sum, r) => sum + bytesFor(r, scope, "rx"), 0);
    $("#yearTx").textContent = fmtBytes(yearTx);
    $("#yearRx").textContent = fmtBytes(yearRx);
    $("#yearTxSub").textContent = `${year} 年 · ${thisYear.length} 个月 · ${SCOPE_NAMES[scope]}`;
    $("#yearRxSub").textContent = `${year} 年累计`;
    $("#yearTxSplit").textContent = splitRowsText(thisYear, "tx");
    $("#yearRxSplit").textContent = splitRowsText(thisYear, "rx");
    const monthAvg = rows.length
      ? rows.reduce((sum, r) => sum + bytesFor(r, scope, "tx"), 0) / rows.length
      : 0;
    $("#monthAverage").textContent = fmtBytes(monthAvg);
    $("#monthAverageSplit").textContent = rows.length
      ? "月均 " + splitRowsText(rows, "tx", rows.length)
      : "—";
    const maxRow = rows.reduce(
      (best, r) => (!best || bytesFor(r, scope, "tx") > bytesFor(best, scope, "tx") ? r : best),
      null
    );
    $("#monthMax").textContent = maxRow ? fmtBytes(bytesFor(maxRow, scope, "tx")) : "—";
    $("#monthMaxName").textContent = maxRow ? maxRow.month : "—";
    $("#monthMaxSplit").textContent = maxRow ? splitRowsText([maxRow], "tx") : "—";

    drawBars(
      $("#monthlyChart"),
      rows.map((r) => ({
        label: r.month,
        tx: bytesFor(r, scope, "tx"),
        rx: bytesFor(r, scope, "rx"),
      })),
      { colors }
    );

    let totalRow = "";
    if (rows.length) {
      const totalTx = sumField(rows, "tx_bytes");
      const totalRx = sumField(rows, "rx_bytes");
      const totalTxWan = sumField(rows, "tx_wan_bytes");
      const totalTxLan = sumField(rows, "tx_lan_bytes");
      const totalMinutes = sumField(rows, "minutes");
      const totalPeak = rows.reduce((peak, r) => Math.max(peak, Number(r.peak_tx_bps) || 0), 0);
      totalRow = `<tr class="total-row"><td>合计</td>
        <td class="num">${fmtBytes(totalTx)}</td>
        <td class="num">${splitBytes({ tx_bytes: totalTx, tx_wan_bytes: totalTxWan, tx_lan_bytes: totalTxLan }, "tx", totalTxWan)}</td>
        <td class="num">${splitBytes({ tx_bytes: totalTx, tx_wan_bytes: totalTxWan, tx_lan_bytes: totalTxLan }, "tx", totalTxLan)}</td>
        <td class="num">${fmtBytes(totalRx)}</td>
        <td class="num">${totalTx + totalRx ? fmtPct(totalTx / (totalTx + totalRx)) : "—"}</td>
        <td class="num">${fmtRate(totalPeak)}</td>
        <td class="num">${(totalMinutes / 1440).toFixed(1)} 天</td></tr>`;
    }
    $("#monthlyTable tbody").innerHTML = rows.length
      ? totalRow +
        rows
          .slice()
          .reverse()
          .map((r) => {
            const total = r.rx_bytes + r.tx_bytes;
            return `<tr><td>${r.month}</td>
              <td class="num">${fmtBytes(r.tx_bytes)}</td>
              <td class="num">${splitBytes(r, "tx", r.tx_wan_bytes)}</td>
              <td class="num">${splitBytes(r, "tx", r.tx_lan_bytes)}</td>
              <td class="num">${fmtBytes(r.rx_bytes)}</td>
              <td class="num">${total ? fmtPct(r.tx_bytes / total) : "—"}</td>
              <td class="num">${fmtRate(r.peak_tx_bps)}</td>
              <td class="num">${(r.minutes / 1440).toFixed(1)} 天</td></tr>`;
          })
          .join("")
      : `<tr class="empty-row"><td colspan="8">暂无每月数据</td></tr>`;
    const nowSec = Math.floor(Date.now() / 1000);
    $("#exportMonthly").href = `${appUrl("/api/export.csv")}?${ifaceQuery()}&granularity=month&start=${nowSec - 400 * 86400}&end=${nowSec}${authQuery()}`;
  }

  function renderPorts(data) {
    state.ports = data;
    const range = data.range || [];
    renderPortsLive(data.live || []);
    $("#portsLiveMeta").textContent = state.iface === "all"
      ? "全部网卡模式不提供实时端口明细，请选择单网卡查看"
      : `${fmtNum(data.conns)} 并发连接 · ${fmtNum(data.peers)} 个对端`;
    $("#portsNote").textContent = data.ss_error
      ? `端口级统计不可用：${data.ss_error}`
      : state.iface === "all"
        ? "端口速率来自 ss 的 tcp_info 差值；全部网卡模式下下方为全局端口历史，实时端口明细需选择单网卡。"
        : "端口速率来自 ss 的 tcp_info 差值；公网/内网按对端 IP 归类，仅覆盖 TCP established 连接。";
    $("#portsRange tbody").innerHTML = range.length
      ? range
          .map(
            (p) => `<tr class="clickable" data-port="${p.port}"><td class="port-cell">${p.port}</td>
              <td class="num">${fmtBytes(p.tx_bytes)}</td>
              <td class="num">${splitBytes(p, "tx", p.tx_wan_bytes)}</td>
              <td class="num">${splitBytes(p, "tx", p.tx_lan_bytes)}</td>
              <td class="num">${fmtBytes(p.rx_bytes)}</td>
              <td class="num">${fmtRate(p.peak_tx_bps)}</td>
              <td class="num">${fmtNum(p.conns)}</td></tr>`
          )
          .join("")
      : `<tr class="empty-row"><td colspan="7">暂无端口数据</td></tr>`;
  }

  function renderPortChart(data) {
    const scope = state.scope.port;
    const colors = SCOPE_COLORS[scope] || SCOPE_COLORS.all;
    const series = (data.series || []).map((p) => ({
      t: p.t,
      tx: bytesFor(p, scope, "tx") / data.bucket,
      rx: bytesFor(p, scope, "rx") / data.bucket,
    }));
    drawTimeSeries(
      $("#portChart"),
      series,
      [
        { key: "tx", color: colors.tx },
        { key: "rx", color: colors.rx },
      ],
      { format: fmtRate }
    );
    $("#portDetailMeta").textContent = `最近 6 小时 · 每分钟聚合 · ${SCOPE_NAMES[scope]}`;
  }

  async function showPortDetail(port) {
    const panel = $("#portDetail");
    panel.hidden = false;
    $("#portDetailTitle").textContent = port;
    $("#portDetailMeta").textContent = "最近 6 小时 · 每分钟聚合";
    try {
      const data = await api(`/api/port_series?port=${port}&hours=6`);
      state.portSeriesData = data;
      renderPortChart(data);
      panel.scrollIntoView({ behavior: "smooth", block: "nearest" });
    } catch (err) {
      toast(err.message, true);
    }
  }

  // ------------------------------------------------------------------- loads
  let loadToken = 0;
  async function loadStatus() {
    const data = await api("/api/status");
    if (!state.iface) state.iface = data.iface;
    renderStatus(data);
    return data;
  }

  async function loadLive() {
    if (!state.iface) return;
    try {
      const data = await api(`/api/live?${ifaceQuery()}`);
      renderLive(data);
      const chip = $("#serviceStatus");
      chip.classList.add("ok");
      chip.classList.remove("bad");
      $("span", chip).textContent = "采集运行中";
    } catch (err) {
      const chip = $("#serviceStatus");
      chip.classList.remove("ok");
      chip.classList.add("bad");
      $("span", chip).textContent = "连接中断";
    }
  }

  // -------------------------------------------------------------- date picker
  function rangeLabel(ts) {
    const d = new Date(ts * 1000);
    const sameYear = d.getFullYear() === new Date().getFullYear();
    const date = sameYear
      ? `${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`
      : `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
    return `${date} ${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
  }

  function updateRangeLabels() {
    const startEl = $("#startLabel");
    const endEl = $("#endLabel");
    if (startEl && state.range.start) {
      startEl.textContent = rangeLabel(state.range.start);
      startEl.parentElement.title = fmtDateTime(state.range.start);
    }
    if (endEl && state.range.end) {
      endEl.textContent = rangeLabel(state.range.end);
      endEl.parentElement.title = fmtDateTime(state.range.end);
    }
  }

  function setRangeValues(start, end, custom) {
    state.range.start = Math.floor(start);
    state.range.end = Math.floor(end);
    state.range.custom = !!custom;
    updateRangeLabels();
  }

  function sameDay(a, b) {
    return (
      a.getFullYear() === b.getFullYear() &&
      a.getMonth() === b.getMonth() &&
      a.getDate() === b.getDate()
    );
  }

  function fillPickerSelects() {
    const hour = $("#pickHour");
    const minute = $("#pickMinute");
    if (!hour.options.length) {
      for (let i = 0; i < 24; i += 1) hour.add(new Option(String(i).padStart(2, "0"), String(i)));
      for (let i = 0; i < 60; i += 1) minute.add(new Option(String(i).padStart(2, "0"), String(i)));
    }
    hour.value = String(state.picker.value.getHours());
    minute.value = String(state.picker.value.getMinutes());
  }

  function renderCalendar() {
    const view = state.picker.view;
    const year = view.getFullYear();
    const month = view.getMonth();
    $("#calMonth").textContent = `${year} 年 ${month + 1} 月`;
    const first = new Date(year, month, 1);
    const offset = (first.getDay() + 6) % 7; // 周一作为一周起点
    const gridStart = new Date(year, month, 1 - offset);
    const today = new Date();
    const selected = state.picker.value;
    const cells = [];
    for (let i = 0; i < 42; i += 1) {
      const day = new Date(gridStart.getFullYear(), gridStart.getMonth(), gridStart.getDate() + i);
      const classes = ["cal-day"];
      if (day.getMonth() !== month) classes.push("out");
      if (sameDay(day, today)) classes.push("today");
      if (sameDay(day, selected)) classes.push("selected");
      cells.push(
        `<button type="button" class="${classes.join(" ")}" data-date="${day.getFullYear()}-${pad2(
          day.getMonth() + 1
        )}-${pad2(day.getDate())}">${day.getDate()}</button>`
      );
    }
    $("#calGrid").innerHTML = cells.join("");
  }

  function openPicker(target) {
    state.picker.target = target;
    const ts = state.range[target] || Math.floor(Date.now() / 1000);
    state.picker.value = new Date(ts * 1000);
    state.picker.view = new Date(state.picker.value.getFullYear(), state.picker.value.getMonth(), 1);
    $("#dateTitle").textContent = target === "start" ? "选择开始时间" : "选择结束时间";
    fillPickerSelects();
    renderCalendar();
    $("#dateModal").hidden = false;
  }

  function closePicker() {
    $("#dateModal").hidden = true;
  }

  function shiftMonth(delta) {
    const view = state.picker.view;
    state.picker.view = new Date(view.getFullYear(), view.getMonth() + delta, 1);
    renderCalendar();
  }

  function confirmPicker() {
    const value = state.picker.value;
    const ts = Math.floor(
      new Date(
        value.getFullYear(),
        value.getMonth(),
        value.getDate(),
        Number($("#pickHour").value),
        Number($("#pickMinute").value),
        0
      ).getTime() / 1000
    );
    if (state.picker.target === "start") {
      if (state.range.end && ts >= state.range.end) {
        toast("开始时间必须早于结束时间", true);
        return;
      }
      state.range.start = ts;
    } else {
      if (state.range.start && ts <= state.range.start) {
        toast("结束时间必须晚于开始时间", true);
        return;
      }
      state.range.end = ts;
    }
    state.range.custom = true;
    $$("#rangePresets button").forEach((b) => b.classList.remove("active"));
    updateRangeLabels();
    closePicker();
    loadRange().catch((err) => toast(err.message, true));
  }

  // -------------------------------------------------------------- port lookup
  function filterPortRows() {
    const query = ($("#portSearch").value || "").trim();
    $$("#rangePorts tbody tr[data-port]").forEach((row) => {
      const port = row.dataset.port || "";
      const visible = !query || port.includes(query);
      row.style.display = visible ? "" : "none";
      row.classList.toggle("match", !!query && port === query);
    });
  }

  function renderPortLookup(data) {
    const panel = $("#portLookup");
    panel.hidden = false;
    $("#portSearchClear").hidden = false;
    state.portLookupPort = data.port;
    $("#lookupPort").textContent = data.port;
    $("#lookupMeta").textContent = `${fmtDateTime(data.start)} → ${fmtDateTime(data.end)} · 仅统计 TCP established · 端口数据保留 7 天`;
    const empty = $("#lookupEmpty");
    const grid = panel.querySelector(".lookup-grid");
    const chart = panel.querySelector(".lookup-chart");
    if (!data.found) {
      empty.hidden = false;
      grid.style.display = "none";
      chart.style.display = "none";
      filterPortRows();
      return;
    }
    empty.hidden = true;
    grid.style.display = "";
    chart.style.display = "";
    $("#lookupTx").textContent = fmtBytes(data.tx_bytes);
    $("#lookupTxSplit").textContent = splitText(
      data.tx_wan_bytes || 0,
      data.tx_lan_bytes || 0,
      data.tx_unclassified_bytes || 0
    );
    $("#lookupRx").textContent = fmtBytes(data.rx_bytes);
    $("#lookupRxSplit").textContent = splitText(
      data.rx_wan_bytes || 0,
      data.rx_lan_bytes || 0,
      data.rx_unclassified_bytes || 0
    );
    $("#lookupPeak").textContent = fmtRate(data.peak_tx_bps || 0);
    $("#lookupShare").textContent = fmtPct(data.share_of_port_tx || 0);
    $("#lookupConns").textContent = `${fmtNum(data.conns)} / ${fmtNum(data.peers)}`;
    $("#lookupMinutes").textContent = fmtMinutes(data.minutes);
    const series = (data.series || []).map((p) => ({
      t: p.t,
      tx: p.tx_bytes / data.bucket,
      rx: p.rx_bytes / data.bucket,
    }));
    drawTimeSeries(
      $("#lookupChart"),
      series,
      [
        { key: "tx", color: COLORS.tx },
        { key: "rx", color: COLORS.rx },
      ],
      { format: fmtRate }
    );
    filterPortRows();
  }

  async function fetchPortLookup(port, start, end, silent) {
    try {
      const data = await api(
        `/api/port_range?port=${encodeURIComponent(port)}&start=${start}&end=${end}`
      );
      renderPortLookup(data);
    } catch (err) {
      if (!silent) toast(err.message, true);
    }
  }

  function lookupPort() {
    const raw = ($("#portSearch").value || "").trim();
    if (!raw) {
      clearPortLookup();
      return;
    }
    if (!/^\d+$/.test(raw)) {
      toast("请输入数字端口号", true);
      return;
    }
    const port = Number(raw);
    if (port < 1 || port > 65535) {
      toast("端口号需在 1~65535 之间", true);
      return;
    }
    const { start, end } = currentRange();
    fetchPortLookup(port, start, end, false);
  }

  function clearPortLookup() {
    state.portLookupPort = null;
    $("#portLookup").hidden = true;
    $("#portSearchClear").hidden = true;
    $("#portSearch").value = "";
    filterPortRows();
  }

  function currentRange() {
    if (state.range.custom && state.range.start && state.range.end) {
      return { start: state.range.start, end: state.range.end };
    }
    const end = Math.floor(Date.now() / 1000);
    return { start: end - state.range.hours * 3600, end };
  }

  async function loadRange() {
    const { start, end } = currentRange();
    $("#rangeStats").classList.add("loading");
    try {
      const data = await api(`/api/range?${ifaceQuery()}&start=${start}&end=${end}`);
      renderRange(data);
      updateClassNote();
    } finally {
      $("#rangeStats").classList.remove("loading");
    }
  }

  async function loadDaily() {
    const data = await api(`/api/daily?${ifaceQuery()}&days=${state.dailyDays}`);
    renderDaily(data);
  }

  async function loadMonthly() {
    const data = await api(`/api/monthly?${ifaceQuery()}&months=${state.monthlyMonths}`);
    renderMonthly(data);
  }

  async function loadPorts() {
    const data = await api(`/api/ports?${ifaceQuery()}&window=3600`);
    renderPorts(data);
  }

  function serviceDetail(row) {
    const parts = [];
    if (row.user) parts.push(`用户 ${row.user}${row.uid != null ? ` (UID ${row.uid})` : ""}`);
    else if (row.uid != null) parts.push(`UID ${row.uid}`);
    if (row.process) parts.push(`进程 ${row.process}`);
    if (row.pids && row.pids.length) parts.push(`PID ${row.pids.slice(0, 4).join(", ")}`);
    if (row.cgroup) parts.push(row.cgroup);
    return parts.join(" · ");
  }

  function renderServices(data) {
    state.services = data;
    const live = data.live || [];
    const range = data.range || [];
    const liveMap = new Map(live.map((row) => [row.service_key, row]));
    const rangeMap = new Map(range.map((row) => [row.service_key, row]));
    const keys = new Set([...liveMap.keys(), ...rangeMap.keys()]);
    const rows = Array.from(keys).map((key) => {
      const l = liveMap.get(key) || {};
      const r = rangeMap.get(key) || {};
      return {
        key,
        label: l.label || r.label || "未归属",
        user: l.user || r.user || "",
        uid: l.uid != null ? l.uid : r.uid,
        cgroup: l.cgroup || r.cgroup || "",
        process: l.process || r.process || "",
        pids: (l.pids && l.pids.length ? l.pids : r.pids) || [],
        ports: (l.ports && l.ports.length ? l.ports : r.ports) || [],
        liveTx: Number(l.tx_bps) || 0,
        liveRx: Number(l.rx_bps) || 0,
        liveWan: Number(l.tx_wan_bps) || 0,
        liveLan: Number(l.tx_lan_bps) || 0,
        conns: Number(l.conns) || 0,
        rangeTx: Number(r.tx_bytes) || 0,
        rangeRx: Number(r.rx_bytes) || 0,
      };
    });
    rows.sort((a, b) => b.liveTx - a.liveTx || b.rangeTx - a.rangeTx);

    const liveTx = Number(data.live_tx_bps) || 0;
    const ifaceTx = Number(data.iface_tx_bps) || 0;
    $("#serviceLiveTx").textContent = fmtRate(liveTx);
    $("#serviceLiveShare").textContent = data.live_coverage != null
      ? `占网卡上传 ${fmtPct(data.live_coverage)}`
      : "等待实时流量";
    $("#serviceIfaceTx").textContent = fmtRate(ifaceTx);
    const unattributed = Math.max(0, ifaceTx - liveTx);
    $("#serviceUnattributed").textContent = ifaceTx > 0
      ? `未归因 ${fmtRate(unattributed)}`
      : "—";
    $("#serviceRangeTx").textContent = fmtBytes(data.range_attributed_tx_bytes || 0);
    $("#serviceRangeShare").textContent = data.range_coverage != null
      ? `占网卡上传 ${fmtPct(data.range_coverage)}`
      : "区间内暂无上传";
    $("#serviceOwnerState").textContent = data.owner_supported ? "UID / cgroup" : "不可用";

    const windows = { 3600: "近 1 小时", 86400: "近 24 小时", 604800: "近 7 天" };
    $("#servicesMeta").textContent =
      `当前实时速率 + ${windows[data.window] || "区间"}累计 · 按 ss 的 UID / cgroup / 进程归属聚合`;
    const tbody = $("#servicesTable tbody");
    if (!rows.length) {
      tbody.innerHTML = `<tr class="empty-row"><td colspan="9">暂无可归属的 TCP 连接（可能当前没有 established 连接，或该区间还没有数据）</td></tr>`;
    } else {
      tbody.innerHTML = rows
        .slice(0, 80)
        .map((row) => {
          const detail = serviceDetail(row);
          const ports = row.ports.slice(0, 6).join(", ") + (row.ports.length > 6 ? " …" : "");
          return `<tr>
            <td><div class="service-name"><strong>${escapeHtml(row.label)}</strong>${detail ? `<small>${escapeHtml(detail)}</small>` : ""}</div></td>
            <td class="num">${row.liveTx > 0 ? fmtRate(row.liveTx) : "—"}</td>
            <td class="num">${row.liveRx > 0 ? fmtRate(row.liveRx) : "—"}</td>
            <td class="num">${row.liveWan > 0 ? fmtRate(row.liveWan) : "—"}</td>
            <td class="num">${row.liveLan > 0 ? fmtRate(row.liveLan) : "—"}</td>
            <td class="num">${fmtNum(row.conns)}</td>
            <td class="port-cell">${escapeHtml(ports || "—")}</td>
            <td class="num">${row.rangeTx > 0 ? fmtBytes(row.rangeTx) : "—"}</td>
            <td class="num">${row.rangeRx > 0 ? fmtBytes(row.rangeRx) : "—"}</td>
          </tr>`;
        })
        .join("");
    }
    let note;
    if (data.ss_error) {
      note = `服务归属不可用：${data.ss_error}`;
    } else if (!data.owner_supported) {
      note = "当前 ss 没有返回 UID/cgroup/进程归属信息，无法按服务统计。请确认系统 iproute2 的 ss 支持 -e/-p 参数。";
    } else {
      note = `归属来自 ss -tiniepH 的 UID、cgroup 与进程信息（普通权限即可读取其他服务的 UID/cgroup）。仅覆盖当前网络命名空间的 TCP established 连接；UDP/QUIC、短连接、Docker 内独立网络命名空间不会出现在列表里，其字节保留在网卡总量的“未归因”部分。`;
    }
    $("#serviceNote").textContent = note;
  }

  async function loadServices() {
    const data = await api(`/api/services?${ifaceQuery()}&window=${state.servicesWindow}`);
    renderServices(data);
  }

  async function loadRisk() {
    const data = await api(`/api/risk?${ifaceQuery()}&history_hours=72`);
    renderRiskFull(data);
    renderRiskCard(data, false);
  }

  function loadTab(name) {
    const map = { range: loadRange, daily: loadDaily, monthly: loadMonthly, ports: loadPorts, services: loadServices, risk: loadRisk };
    if (!map[name]) return;
    map[name]().catch((err) => toast(err.message, true));
  }

  // --------------------------------------------------------------- settings
  function splitNumbers(text, count, label) {
    const values = String(text || "")
      .split(/[,，\s]+/)
      .filter(Boolean)
      .map((v) => Number(v));
    if (values.length !== count || values.some((v) => !isFinite(v) || v < 0)) {
      throw new Error(`${label}需要 ${count} 个非负数字，用逗号分隔`);
    }
    return values;
  }

  function fillSettings(data) {
    const cfg = data.config;
    const select = $("#settingsIface");
    const current = cfg.iface || "auto";
    select.innerHTML =
      `<option value="auto">自动（默认路由网卡）</option>` +
      (data.interfaces || []).map((i) => `<option value="${escapeHtml(i.name)}">${escapeHtml(i.name)}</option>`).join("");
    select.value = current === "auto" || (data.interfaces || []).some((i) => i.name === current) ? current : "auto";

    const form = $("#settingsForm");
    form.elements["sample_interval"].value = String(cfg.sample_interval || 5);
    form.elements["ports_enabled"].checked = !!cfg.ports_enabled;
    form.elements["raw_retention_days"].value = cfg.raw_retention_days || 3;
    form.elements["minute_retention_days"].value = cfg.minute_retention_days || 400;
    form.elements["port_retention_days"].value = cfg.port_retention_days || 7;

    const risk = cfg.risk || {};
    const th = risk.thresholds || {};
    form.elements["th_daily"].value = (th.daily_upload_gb || [30, 80, 150]).join(",");
    form.elements["th_month"].value = (th.monthly_upload_gb || [300, 800, 1500]).join(",");
    form.elements["th_ratio"].value = (th.uplink_ratio || [0.35, 0.55, 0.7]).join(",");
    form.elements["th_conns"].value = (th.conns || [300, 800, 1500]).join(",");
    form.elements["th_peers"].value = (th.peers || [150, 400, 800]).join(",");
    form.elements["th_night"].value = (th.night_share || [0.15, 0.3, 0.45]).join(",");
    form.elements["sustained_mbps"].value = risk.sustained_tx_mbps != null ? risk.sustained_tx_mbps : 8;
    form.elements["level_cuts"].value = [risk.level_watch || 25, risk.level_high || 50, risk.level_critical || 72].join(",");

    const alerts = cfg.alerts || {};
    form.elements["alert_daily"].value = alerts.daily_upload_gb || 60;
    form.elements["alert_score"].value = alerts.risk_score || 55;
    form.elements["alert_cooldown"].value = alerts.cooldown_minutes || 180;
  }

  async function loadSettings() {
    const [data] = await Promise.all([api("/api/config"), loadStatus()]);
    data.interfaces = (state.status && state.status.interfaces) || [];
    fillSettings(data);
  }

  async function changePassword() {
    const current = String($("#passwordCurrent").value || "").trim();
    const next = String($("#passwordNew").value || "").trim();
    const confirm = String($("#passwordConfirm").value || "").trim();
    const hint = $("#passwordHint");
    hint.classList.remove("error");
    const fail = (message) => {
      hint.classList.add("error");
      hint.textContent = message;
      throw new Error(message);
    };
    try {
      if (!current) fail("请输入当前访问密码");
      if (next.length < 6 || !/[A-Za-z]/.test(next) || !/[0-9]/.test(next)) {
        fail("新访问密码至少 6 位，且必须同时包含字母和数字");
      }
      if (next !== confirm) fail("两次输入的新密码不一致");
      if (next === current) fail("新密码不能与当前密码相同");
      hint.textContent = "修改中…";
      const res = await fetch(appUrl("/api/password"), {
        method: "POST",
        headers: authHeaders({ "Content-Type": "application/json", Accept: "application/json" }),
        body: JSON.stringify({ current, new: next }),
      });
      const body = await res.json().catch(() => ({}));
      if (res.status === 401) showLogin();
      if (!res.ok) throw new Error(body.error || "修改失败");
      setAuthToken(next);
      $("#passwordCurrent").value = "";
      $("#passwordNew").value = "";
      $("#passwordConfirm").value = "";
      hint.textContent = "访问密码已修改，当前登录已更新";
      toast("访问密码已修改");
    } catch (err) {
      if (!hint.textContent || hint.textContent === "修改中…") {
        hint.classList.add("error");
        hint.textContent = err.message;
      }
    }
  }

  async function saveSettings(event) {
    event.preventDefault();
    const form = $("#settingsForm");
    const hint = $("#saveHint");
    hint.classList.remove("error");
    hint.textContent = "保存中…";
    try {
      const cuts = splitNumbers(form.elements["level_cuts"].value, 3, "风险等级分界");
      if (!(cuts[0] < cuts[1] && cuts[1] < cuts[2])) throw new Error("风险等级分界必须递增");
      const patch = {
        iface: form.elements["iface"].value,
        sample_interval: Number(form.elements["sample_interval"].value),
        ports_enabled: form.elements["ports_enabled"].checked,
        raw_retention_days: Number(form.elements["raw_retention_days"].value),
        minute_retention_days: Number(form.elements["minute_retention_days"].value),
        port_retention_days: Number(form.elements["port_retention_days"].value),
        risk: {
          level_watch: cuts[0],
          level_high: cuts[1],
          level_critical: cuts[2],
          sustained_tx_mbps: Number(form.elements["sustained_mbps"].value) || 0,
          thresholds: {
            daily_upload_gb: splitNumbers(form.elements["th_daily"].value, 3, "日上行阈值"),
            monthly_upload_gb: splitNumbers(form.elements["th_month"].value, 3, "月上行阈值"),
            uplink_ratio: splitNumbers(form.elements["th_ratio"].value, 3, "上行占比阈值"),
            conns: splitNumbers(form.elements["th_conns"].value, 3, "并发连接阈值"),
            peers: splitNumbers(form.elements["th_peers"].value, 3, "对端阈值"),
            night_share: splitNumbers(form.elements["th_night"].value, 3, "夜间占比阈值"),
          },
        },
        alerts: {
          enabled: true,
          daily_upload_gb: Number(form.elements["alert_daily"].value) || 60,
          risk_score: Number(form.elements["alert_score"].value) || 55,
          cooldown_minutes: Number(form.elements["alert_cooldown"].value) || 180,
        },
      };
      const res = await fetch(appUrl("/api/config"), {
        method: "POST",
        headers: authHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify(patch),
      });
      const body = await res.json();
      if (!res.ok) throw new Error(body.error || "保存失败");
      hint.textContent = "已保存，采样参数将在下一次采样时生效";
      toast("设置已保存");
      if (patch.iface !== "auto") {
        state.iface = patch.iface;
      } else {
        state.iface = null;
      }
      await loadStatus();
      loadLive();
      loadTab(state.activeTab);
    } catch (err) {
      hint.classList.add("error");
      hint.textContent = err.message;
    }
  }

  // -------------------------------------------------------------------- tabs
  function switchTab(name, scroll = false) {
    state.activeTab = name;
    $$(".tab").forEach((tab) => tab.classList.toggle("active", tab.dataset.tab === name));
    $$(".tab-panel").forEach((panel) => panel.classList.toggle("active", panel.id === `tab-${name}`));
    if (scroll) $(".tabs").scrollIntoView({ behavior: "smooth", block: "start" });
    if (name === "settings") {
      loadSettings().catch((err) => toast(err.message, true));
    } else {
      loadTab(name);
    }
  }

  function bindScope(containerId, key, render) {
    const box = $(containerId);
    if (!box) return;
    box.addEventListener("click", (event) => {
      const btn = event.target.closest("button");
      if (!btn) return;
      state.scope[key] = btn.dataset.scope;
      $$("button", box).forEach((b) => {
        b.classList.toggle("active", b === btn);
        b.setAttribute("aria-pressed", b === btn ? "true" : "false");
      });
      render();
    });
  }

  function bindEvents() {
    bindScope("#liveScope", "live", () => state.live && renderLive(state.live));
    bindScope("#rangeScope", "range", () => state.rangeData && renderRange(state.rangeData));
    bindScope("#dailyScope", "daily", () => state.dailyData && renderDaily(state.dailyData));
    bindScope("#monthlyScope", "monthly", () => state.monthlyData && renderMonthly(state.monthlyData));
    bindScope("#portScope", "port", () => state.portSeriesData && renderPortChart(state.portSeriesData));

    $$(".tab").forEach((tab) =>
      tab.addEventListener("click", () => switchTab(tab.dataset.tab))
    );
    $$("[data-tab]").forEach((el) => {
      if (el.classList.contains("tab")) return;
      el.addEventListener("click", () => switchTab(el.dataset.tab, true));
    });

    $("#ifaceSelect").addEventListener("change", (event) => {
      state.iface = event.target.value;
      const nowSec = Math.floor(Date.now() / 1000);
      setRangeValues(nowSec - state.range.hours * 3600, nowSec, false);
      loadLive();
      loadStatus().catch(() => {});
      if (state.activeTab !== "settings") loadTab(state.activeTab);
      else loadSettings().catch(() => {});
    });

    $("#btnRefresh").addEventListener("click", () => {
      loadStatus().catch(() => {});
      loadLive();
      if (state.activeTab !== "settings") loadTab(state.activeTab);
    });

    $("#rangePresets").addEventListener("click", (event) => {
      const btn = event.target.closest("button");
      if (!btn) return;
      $$("#rangePresets button").forEach((b) => b.classList.toggle("active", b === btn));
      state.range.hours = Number(btn.dataset.hours) || 24;
      const end = Math.floor(Date.now() / 1000);
      setRangeValues(end - state.range.hours * 3600, end, false);
      loadRange().catch((err) => toast(err.message, true));
    });

    $("#applyRange").addEventListener("click", () => {
      const { start, end } = state.range;
      if (!start || !end || end <= start) {
        toast("请选择有效的起止时间", true);
        return;
      }
      state.range.custom = true;
      $$("#rangePresets button").forEach((b) => b.classList.remove("active"));
      loadRange().catch((err) => toast(err.message, true));
    });

    $("#startBtn").addEventListener("click", () => openPicker("start"));
    $("#endBtn").addEventListener("click", () => openPicker("end"));
    $("#dateClose").addEventListener("click", closePicker);
    $("#dateCancel").addEventListener("click", closePicker);
    $("#dateModal").addEventListener("click", (event) => {
      if (event.target.closest("[data-date-close]") || event.target.closest("#dateCancel")) {
        closePicker();
      }
    });
    $("#calPrev").addEventListener("click", () => shiftMonth(-1));
    $("#calNext").addEventListener("click", () => shiftMonth(1));
    $("#calGrid").addEventListener("click", (event) => {
      const btn = event.target.closest("button[data-date]");
      if (!btn) return;
      const [y, m, d] = btn.dataset.date.split("-").map(Number);
      state.picker.value.setFullYear(y, m - 1, d);
      state.picker.view = new Date(y, m - 1, 1);
      renderCalendar();
    });
    $("#pickHour").addEventListener("change", () => {
      state.picker.value.setHours(Number($("#pickHour").value));
    });
    $("#pickMinute").addEventListener("change", () => {
      state.picker.value.setMinutes(Number($("#pickMinute").value));
    });
    $("#pickToday").addEventListener("click", () => {
      state.picker.value = new Date();
      state.picker.value.setHours(0, 0, 0, 0);
      state.picker.view = new Date(
        state.picker.value.getFullYear(),
        state.picker.value.getMonth(),
        1
      );
      fillPickerSelects();
      renderCalendar();
    });
    $("#pickNow").addEventListener("click", () => {
      state.picker.value = new Date();
      state.picker.view = new Date(
        state.picker.value.getFullYear(),
        state.picker.value.getMonth(),
        1
      );
      fillPickerSelects();
      renderCalendar();
    });
    $("#dateConfirm").addEventListener("click", confirmPicker);
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && !$("#dateModal").hidden) closePicker();
    });

    $("#portSearch").addEventListener("input", filterPortRows);
    $("#portSearch").addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        lookupPort();
      }
    });
    $("#portSearchBtn").addEventListener("click", lookupPort);
    $("#portSearchClear").addEventListener("click", clearPortLookup);
    $("#lookupClose").addEventListener("click", clearPortLookup);
    $("#rangePorts").addEventListener("click", (event) => {
      const row = event.target.closest("tr[data-port]");
      if (!row) return;
      $("#portSearch").value = row.dataset.port;
      lookupPort();
    });

    $("#dailyPresets").addEventListener("click", (event) => {
      const btn = event.target.closest("button");
      if (!btn) return;
      $$("#dailyPresets button").forEach((b) => b.classList.toggle("active", b === btn));
      state.dailyDays = Number(btn.dataset.days) || 30;
      loadDaily().catch((err) => toast(err.message, true));
    });

    $("#monthlyPresets").addEventListener("click", (event) => {
      const btn = event.target.closest("button");
      if (!btn) return;
      $$("#monthlyPresets button").forEach((b) => b.classList.toggle("active", b === btn));
      state.monthlyMonths = Number(btn.dataset.months) || 12;
      loadMonthly().catch((err) => toast(err.message, true));
    });

    $("#refreshPorts").addEventListener("click", () => loadPorts().catch((err) => toast(err.message, true)));
    $("#servicesRange").addEventListener("click", (event) => {
      const btn = event.target.closest("button");
      if (!btn) return;
      $$("#servicesRange button").forEach((b) => b.classList.toggle("active", b === btn));
      state.servicesWindow = Number(btn.dataset.window) || 86400;
      loadServices().catch((err) => toast(err.message, true));
    });

    $("#portsLive").addEventListener("click", (event) => {
      const row = event.target.closest("tr[data-port]");
      if (row) showPortDetail(row.dataset.port);
    });

    $("#closePortDetail").addEventListener("click", () => {
      $("#portDetail").hidden = true;
    });

    $("#factorList").addEventListener("click", (event) => {
      const factor = event.target.closest(".factor");
      if (factor) factor.classList.toggle("open");
    });

    $("#settingsForm").addEventListener("submit", saveSettings);
    $("#changePassword").addEventListener("click", changePassword);
    ["passwordCurrent", "passwordNew", "passwordConfirm"].forEach((id) => {
      const input = $("#" + id);
      if (input) {
        input.addEventListener("keydown", (event) => {
          if (event.key === "Enter") {
            event.preventDefault();
            changePassword();
          }
        });
      }
    });

    window.addEventListener("resize", () => {
      if (state.live) renderLive(state.live);
      if (state.risk) drawRiskHistory(state.risk.history || []);
    });

    document.addEventListener("visibilitychange", () => {
      if (!document.hidden) loadLive();
    });
  }

  function showLogin() {
    AUTH_TOKEN = "";
    try { window.sessionStorage.removeItem("netmeter_token"); } catch (err) { /* ignore */ }
    Object.values(state.timers || {}).forEach((timer) => clearInterval(timer));
    state.timers = {};
    appStarted = false;
    const modal = $("#loginModal");
    if (!modal) return;
    modal.hidden = false;
    const error = $("#loginError");
    if (error) error.hidden = true;
    setTimeout(() => {
      const input = $("#loginForm input[name=token]");
      if (input) input.focus();
    }, 50);
  }

  function hideLogin() {
    const modal = $("#loginModal");
    if (modal) modal.hidden = true;
  }

  async function fetchSession() {
    const res = await fetchWithTimeout(
      appUrl("/api/session"),
      { headers: authHeaders({ Accept: "application/json" }), cache: "no-store" },
      12000
    );
    if (!res.ok) throw new Error(`会话检查失败（HTTP ${res.status}）`);
    return res.json();
  }

  function bindLogin() {
    const form = $("#loginForm");
    if (!form) return;
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const input = form.elements["token"];
      const button = $("#loginSubmit");
      const error = $("#loginError");
      const token = String(input.value || "").trim();
      if (!token) {
        error.textContent = "请输入访问令牌";
        error.hidden = false;
        return;
      }
      button.disabled = true;
      error.hidden = true;
      try {
        const res = await fetchWithTimeout(
          appUrl("/api/login"),
          {
            method: "POST",
            headers: { "Content-Type": "application/json", Accept: "application/json" },
            body: JSON.stringify({ token }),
          },
          15000
        );
        const body = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(body.error || "访问令牌不正确");
        setAuthToken(token);
        input.value = "";
        hideLogin();
        await startApp();
      } catch (err) {
        error.textContent = err.message || "登录失败";
        error.hidden = false;
        input.select();
      } finally {
        button.disabled = false;
      }
    });
  }

  let appStarted = false;

  async function startApp() {
    if (appStarted) return;
    appStarted = true;
    const end = Math.floor(Date.now() / 1000);
    setRangeValues(end - 24 * 3600, end, false);
    try {
      await loadStatus();
      await Promise.all([loadLive(), loadRange(), loadRisk().catch(() => {})]);
    } catch (err) {
      appStarted = false;
      toast(err.message, true);
      return;
    }
    state.timers.live = setInterval(() => {
      if (!document.hidden) loadLive();
    }, 2000);
    state.timers.status = setInterval(() => {
      if (!document.hidden) loadStatus().catch(() => {});
    }, 15000);
    state.timers.tab = setInterval(() => {
      if (document.hidden) return;
      if (state.activeTab === "daily" || state.activeTab === "monthly" || state.activeTab === "ports") {
        loadTab(state.activeTab);
      }
    }, 60000);
    state.timers.services = setInterval(() => {
      if (!document.hidden && state.activeTab === "services") loadServices().catch(() => {});
    }, 5000);
  }

  async function boot() {
    bindEvents();
    bindLogin();
    try {
      const session = await fetchSession();
      if (!session.authenticated) {
        showLogin();
        return;
      }
      hideLogin();
      await startApp();
    } catch (err) {
      const chip = $("#serviceStatus");
      if (chip) {
        chip.classList.remove("ok");
        chip.classList.add("bad");
        const label = $("span", chip);
        if (label) label.textContent = "连接异常";
      }
      showLogin();
      const error = $("#loginError");
      if (error) {
        error.textContent = err.message || "无法连接服务";
        error.hidden = false;
      }
    }
  }

  document.addEventListener("DOMContentLoaded", boot);
})();
