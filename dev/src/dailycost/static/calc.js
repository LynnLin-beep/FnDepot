/*!
 * 日摊 · 前端计算镜像
 *
 * 与 Python 端 src/dailycost/calc.py 保持同一套公式，用于表单里的实时预览
 * （保存后仍以服务端计算结果为准）。tests/js_calc.test.mjs 会用同一组
 * 测试向量校验两边是否一致。
 */
(function (root, factory) {
  if (typeof module === "object" && module.exports) {
    module.exports = factory();
  } else {
    root.DailyCostCalc = factory();
  }
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  var CATEGORIES = {
    digital: "数码",
    appliance: "家电",
    furniture: "家具",
    kitchen: "厨具",
    clothing: "服饰",
    transport: "交通",
    sport: "运动",
    entertainment: "娱乐",
    other: "其他",
  };
  var LIFE_UNITS = { day: "天", month: "个月", year: "年" };
  var MONTH_DAYS = 30.4375;
  var MAX_LIFE_DAYS = 365 * 200;

  var DEFAULT_TARIFF_SEGMENTS = [
    { label: "谷", start: "00:00", end: "08:00", price: 0.30 },
    { label: "峰", start: "08:00", end: "12:00", price: 1.00 },
    { label: "平", start: "12:00", end: "17:00", price: 0.65 },
    { label: "峰", start: "17:00", end: "21:00", price: 1.00 },
    { label: "平", start: "21:00", end: "24:00", price: 0.65 },
  ];


  function parseHHMM(value, allow24) {
    if (value === null || value === undefined || value === "") return null;
    var match = /^\s*(\d{1,2}):(\d{2})\s*$/.exec(String(value));
    if (!match) return null;
    var hour = Number(match[1]);
    var minute = Number(match[2]);
    if (minute > 59) return null;
    if (hour === 24 && minute === 0 && allow24) return 1440;
    if (hour >= 0 && hour < 24) return hour * 60 + minute;
    return null;
  }

  function formatHHMM(minutes) {
    if (minutes === null || minutes === undefined || minutes < 0 || minutes > 1440) return null;
    var h = Math.floor(minutes / 60);
    var m = minutes % 60;
    return String(h).padStart(2, "0") + ":" + String(m).padStart(2, "0");
  }

  function prepareTariff(raw) {
    if (!raw || !raw.enabled || !Array.isArray(raw.segments)) return { enabled: false, segments: [] };
    var segments = [];
    raw.segments.forEach(function (segment) {
      if (!segment || typeof segment !== "object") return;
      var start = parseHHMM(segment.start, false);
      var end = parseHHMM(segment.end, true);
      var price = num(segment.price, -1);
      if (start === null || end === null || start >= end || price < 0) return;
      segments.push({ label: String(segment.label || "平"), start: start, end: end, price: price });
    });
    segments.sort(function (a, b) { return a.start - b.start; });
    return { enabled: segments.length > 0, segments: segments };
  }

  function tariffAveragePrice(segments) {
    var total = 0;
    var weighted = 0;
    segments.forEach(function (segment) {
      var minutes = segment.end - segment.start;
      total += minutes;
      weighted += minutes * segment.price;
    });
    return total > 0 ? weighted / total : 0;
  }

  function overlapMinutes(start, duration, segmentStart, segmentEnd) {
    duration = Math.max(0, Math.min(1440, duration));
    if (!duration) return 0;
    var intervals = [[start, Math.min(start + duration, 1440)]];
    if (start + duration > 1440) intervals.push([0, start + duration - 1440]);
    var total = 0;
    intervals.forEach(function (pair) {
      total += Math.max(0, Math.min(pair[1], segmentEnd) - Math.max(pair[0], segmentStart));
    });
    return total;
  }

  function num(value, fallback) {
    if (fallback === undefined) fallback = 0;
    if (value === null || value === undefined || value === "") return fallback;
    if (typeof value === "boolean") return value ? 1 : 0;
    var n = Number(value);
    return isFinite(n) ? n : fallback;
  }

  function clamp(value, low, high) {
    return Math.max(low, Math.min(high, value));
  }

  function money(value) {
    var rounded = Math.round((Number(value) + 1e-9) * 100) / 100;
    return rounded === 0 ? 0 : rounded;
  }

  function ratio(value, digits) {
    var factor = Math.pow(10, digits === undefined ? 4 : digits);
    return Math.round((Number(value) + 1e-9) * factor) / factor;
  }

  function parseDate(value) {
    if (!value) return null;
    if (value instanceof Date && !isNaN(value.getTime())) {
      return { y: value.getFullYear(), m: value.getMonth() + 1, d: value.getDate() };
    }
    var match = /^\s*(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})/.exec(String(value));
    if (!match) return null;
    return { y: Number(match[1]), m: Number(match[2]), d: Number(match[3]) };
  }

  function utc(date) {
    return Date.UTC(date.y, date.m - 1, date.d);
  }

  function daysBetween(a, b) {
    return Math.round((utc(b) - utc(a)) / 86400000);
  }

  function daysInMonth(y, m) {
    return new Date(Date.UTC(y, m, 0)).getUTCDate();
  }

  function addMonths(date, months) {
    var total = date.y * 12 + (date.m - 1) + Math.trunc(months);
    var y = Math.floor(total / 12);
    var m = (total % 12 + 12) % 12 + 1;
    return { y: y, m: m, d: Math.min(date.d, daysInMonth(y, m)) };
  }

  function iso(date) {
    if (!date) return null;
    return (
      String(date.y).padStart(4, "0") +
      "-" +
      String(date.m).padStart(2, "0") +
      "-" +
      String(date.d).padStart(2, "0")
    );
  }

  function lifeToDays(purchase, value, unit) {
    var amount = num(value, 0);
    var days;
    if (unit === "month") {
      days = daysBetween(purchase, addMonths(purchase, Math.round(amount)));
    } else if (unit === "year") {
      days = daysBetween(purchase, addMonths(purchase, Math.round(amount * 12)));
    } else {
      days = Math.round(amount);
    }
    return Math.max(1, Math.min(days, MAX_LIFE_DAYS));
  }

  function todayParts() {
    var now = new Date();
    return { y: now.getFullYear(), m: now.getMonth() + 1, d: now.getDate() };
  }

  /**
   * 计算单件物品。返回 { ...item, calc: {...} }。
   * 与服务端字段名保持一致，方便直接把结果塞进界面。
   */
  function computeItem(raw, todayISO, settings) {
    raw = raw || {};
    settings = settings || {};
    var today = parseDate(todayISO) || todayParts();
    var purchase = parseDate(raw.purchase_date) || today;

    var price = Math.max(0, num(raw.price, 0));
    var residual = clamp(num(raw.residual, 0), 0, price);
    var depreciable = Math.max(0, price - residual);

    var lifeValue = Math.max(0, num(raw.life_value, 0));
    var lifeUnit = raw.life_unit || "day";
    var expected = lifeToDays(purchase, lifeValue, lifeUnit);
    var endObj = new Date(utc(purchase) + (expected - 1) * 86400000);
    var endDate = { y: endObj.getUTCFullYear(), m: endObj.getUTCMonth() + 1, d: endObj.getUTCDate() };

    var elapsed = 0;
    if (utc(today) >= utc(purchase)) {
      elapsed = daysBetween(purchase, today) + 1;
    }
    elapsed = Math.max(0, elapsed);
    var remaining = Math.max(0, expected - elapsed);
    var overdue = Math.max(0, elapsed - expected);
    var usageRatio = expected ? elapsed / expected : 0;

    var dailyDep = expected ? depreciable / expected : 0;
    var accruedDep = Math.min(dailyDep * elapsed, depreciable);
    var bookValue = Math.max(0, price - accruedDep);
    var depRatio = depreciable > 0 ? accruedDep / depreciable : 1;

    var elec = raw.electricity;
    if (!elec || typeof elec !== "object") {
      elec = {
        enabled: !!raw.electricity_enabled,
        power_w: raw.power_w,
        hours_per_day: raw.hours_per_day,
        days_per_week: raw.days_per_week,
        standby_w: raw.standby_w,
        price: raw.electricity_price,
        start_time: raw.electricity_start_time,
      };
    }
    var elecEnabled = !!elec.enabled;
    var powerW = Math.max(0, num(elec.power_w, 0));
    var hours = clamp(num(elec.hours_per_day, 0), 0, 24);
    var dpw = clamp(num(elec.days_per_week, 7), 0, 7);
    var standbyW = Math.max(0, num(elec.standby_w, 0));
    var flatOverride = !(elec.price === null || elec.price === undefined || elec.price === "");
    var flatPrice = flatOverride ? num(elec.price, 0.6) : num(settings.electricity_price, 0.6);

    var tariff = prepareTariff(settings.tariff);
    var averageTariff = tariff.enabled ? tariffAveragePrice(tariff.segments) : flatPrice;
    var startMinutes = parseHHMM(elec.start_time, false);

    var runKwh = 0;
    var standbyKwh = 0;
    var dailyKwh = 0;
    if (elecEnabled) {
      var weeklyRun = hours * dpw;
      var weeklyStandby = Math.max(0, 168 - weeklyRun);
      runKwh = powerW * weeklyRun / 1000 / 7;
      standbyKwh = standbyW * weeklyStandby / 1000 / 7;
      dailyKwh = runKwh + standbyKwh;
    }

    var useTou = elecEnabled && tariff.enabled && !flatOverride && tariff.segments.length > 0;
    var breakdown = [];
    var runCost = 0;
    var standbyCost = 0;
    var dailyElecCost = 0;
    var tariffMode = "off";
    if (elecEnabled && useTou) {
      if (startMinutes !== null && hours > 0) {
        var duration = Math.min(1440, Math.round(hours * 60));
        tariff.segments.forEach(function (segment) {
          var overlap = overlapMinutes(startMinutes, duration, segment.start, segment.end);
          if (overlap <= 0) return;
          var segmentKwh = powerW / 1000 * (overlap / 60) * dpw / 7;
          var segmentCost = segmentKwh * segment.price;
          runCost += segmentCost;
          breakdown.push({
            label: segment.label,
            minutes: overlap,
            kwh: Math.round(segmentKwh * 10000) / 10000,
            cost: money(segmentCost),
          });
        });
        tariffMode = "tou-window";
      } else {
        runCost = runKwh * averageTariff;
        tariffMode = "tou-average";
      }
      standbyCost = standbyKwh * averageTariff;
      dailyElecCost = runCost + standbyCost;
    } else if (elecEnabled) {
      runCost = runKwh * flatPrice;
      standbyCost = standbyKwh * flatPrice;
      dailyElecCost = runCost + standbyCost;
      tariffMode = "flat";
      if (dailyKwh > 0) {
        breakdown = [{ label: "固定", minutes: 0, kwh: Math.round(dailyKwh * 10000) / 10000, cost: money(dailyElecCost) }];
      }
    }
    var pricePerKwh = dailyKwh > 0 ? dailyElecCost / dailyKwh : (useTou ? averageTariff : flatPrice);
    var monthlyKwh = dailyKwh * MONTH_DAYS;

    var otherDaily = Math.max(0, num(raw.other_daily_cost, 0));
    var dailyRunning = dailyElecCost + otherDaily;
    var dailyTotal = dailyDep + dailyRunning;
    var accruedTotal = accruedDep + dailyRunning * elapsed;
    var lifetimeTotal = price - residual + dailyRunning * expected;

    var mode = raw.payback_mode || settings.payback_mode || "usage";
    if (mode !== "saving") mode = "usage";
    var altDaily = Math.max(0, num(raw.alt_daily_cost, 0));
    var netDailySaving = altDaily - dailyRunning;
    var savingsToDate = netDailySaving * elapsed;

    var paidBack = accruedDep;
    var paybackRatio = depRatio;
    var paybackDate = endDate;
    if (mode === "saving") {
      paidBack = price > 0 ? clamp(savingsToDate, 0, price) : Math.max(0, price);
      paybackRatio = price > 0 ? paidBack / price : 1;
      if (netDailySaving > 0 && price > 0) {
        var daysNeeded = Math.max(1, Math.ceil(price / netDailySaving - 1e-9));
        var ms = utc(purchase) + (daysNeeded - 1) * 86400000;
        var dt = new Date(ms);
        paybackDate = { y: dt.getUTCFullYear(), m: dt.getUTCMonth() + 1, d: dt.getUTCDate() };
      } else if (price <= 0) {
        paybackDate = purchase;
      } else {
        paybackDate = null;
      }
    } else if (price <= 0 || depreciable <= 0) {
      paybackRatio = 1;
      paybackDate = purchase;
    }

    var paybackDaysLeft = 0;
    if (paybackDate) {
      paybackDaysLeft = Math.max(0, daysBetween(today, paybackDate) + 1);
    }
    paybackRatio = clamp(paybackRatio, 0, 1);

    var status = "active";
    if (raw.archived) status = "archived";
    else if (utc(today) < utc(purchase)) status = "upcoming";
    else if (paybackRatio >= 1 - 1e-9) status = "paid_off";
    else if (overdue > 0) status = "overdue";

    var calc = {
      today: iso(today),
      days_owned: elapsed,
      days_expected: expected,
      days_remaining: remaining,
      days_overdue: overdue,
      usage_ratio: ratio(usageRatio),
      end_date: iso(endDate),
      purchase_date: iso(purchase),
      upcoming: utc(today) < utc(purchase),
      status: status,
      depreciable: money(depreciable),
      daily_depreciation: money(dailyDep),
      accrued_depreciation: money(accruedDep),
      book_value: money(bookValue),
      depreciation_ratio: ratio(depRatio),
      electricity_enabled: elecEnabled,
      electricity_price: Math.round(pricePerKwh * 10000) / 10000,
      electricity_flat_price: Math.round(flatPrice * 10000) / 10000,
      tariff_enabled: tariff.enabled,
      tariff_mode: tariffMode,
      electricity_start_time: formatHHMM(startMinutes),
      run_kwh: Math.round(runKwh * 10000) / 10000,
      standby_kwh: Math.round(standbyKwh * 10000) / 10000,
      daily_kwh: Math.round(dailyKwh * 10000) / 10000,
      daily_electricity_cost: money(dailyElecCost),
      accrued_electricity_cost: money(dailyElecCost * elapsed),
      monthly_kwh: Math.round(monthlyKwh * 100) / 100,
      yearly_electricity_cost: money(dailyElecCost * 365),
      tariff: {
        mode: tariffMode,
        enabled: tariff.enabled,
        start_time: formatHHMM(startMinutes),
        average_price: Math.round(pricePerKwh * 10000) / 10000,
        plan_average: Math.round(averageTariff * 10000) / 10000,
        run_kwh: Math.round(runKwh * 10000) / 10000,
        standby_kwh: Math.round(standbyKwh * 10000) / 10000,
        run_cost: money(runCost),
        standby_cost: money(standbyCost),
        breakdown: breakdown,
      },
      other_daily_cost: money(otherDaily),
      daily_running_cost: money(dailyRunning),
      daily_total_cost: money(dailyTotal),
      accrued_total_cost: money(accruedTotal),
      lifetime_total_cost: money(lifetimeTotal),
      monthly_total_cost: money(dailyTotal * MONTH_DAYS),
      payback_mode: mode,
      paid_back_amount: money(paidBack),
      payback_ratio: ratio(paybackRatio),
      payback_date: iso(paybackDate),
      payback_days_left: paybackDaysLeft,
      net_daily_saving: money(netDailySaving),
      savings_to_date: money(savingsToDate),
      alt_daily_cost: money(altDaily),
    };

    var result = {};
    Object.keys(raw).forEach(function (key) {
      result[key] = raw[key];
    });
    result.calc = calc;
    return result;
  }

  function summarize(items) {
    var list = (items || []).filter(function (item) {
      return item && item.calc && item.calc.status !== "archived";
    });
    var totals = {
      count: list.length,
      active_count: 0,
      paid_off_count: 0,
      total_invested: 0,
      total_residual: 0,
      total_book_value: 0,
      total_daily_cost: 0,
      total_daily_depreciation: 0,
      total_daily_electricity: 0,
      total_daily_other: 0,
      total_accrued_cost: 0,
      total_paid_back: 0,
      total_daily_kwh: 0,
    };
    var categories = {};
    list.forEach(function (item) {
      var c = item.calc;
      if (c.status === "active") totals.active_count += 1;
      if (c.status === "paid_off") totals.paid_off_count += 1;
      totals.total_invested += num(item.price);
      totals.total_residual += num(item.residual);
      totals.total_book_value += num(c.book_value);
      totals.total_daily_cost += num(c.daily_total_cost);
      totals.total_daily_depreciation += num(c.daily_depreciation);
      totals.total_daily_electricity += num(c.daily_electricity_cost);
      totals.total_daily_other += num(c.other_daily_cost);
      totals.total_accrued_cost += num(c.accrued_total_cost);
      totals.total_paid_back += num(c.paid_back_amount);
      totals.total_daily_kwh += num(c.daily_kwh);
      var key = item.category || "other";
      if (!categories[key]) {
        categories[key] = { key: key, label: CATEGORIES[key] || "其他", count: 0, invested: 0, daily_cost: 0 };
      }
      categories[key].count += 1;
      categories[key].invested += num(item.price);
      categories[key].daily_cost += num(c.daily_total_cost);
    });
    totals.total_invested = money(totals.total_invested);
    totals.total_residual = money(totals.total_residual);
    totals.total_book_value = money(totals.total_book_value);
    totals.total_daily_cost = money(totals.total_daily_cost);
    totals.total_daily_depreciation = money(totals.total_daily_depreciation);
    totals.total_daily_electricity = money(totals.total_daily_electricity);
    totals.total_daily_other = money(totals.total_daily_other);
    totals.total_accrued_cost = money(totals.total_accrued_cost);
    totals.total_paid_back = money(totals.total_paid_back);
    totals.total_daily_kwh = Math.round(totals.total_daily_kwh * 1000) / 1000;
    totals.monthly_total_cost = money(totals.total_daily_cost * MONTH_DAYS);
    totals.yearly_total_cost = money(totals.total_daily_cost * 365);
    totals.categories = Object.keys(categories)
      .map(function (key) {
        var bucket = categories[key];
        bucket.invested = money(bucket.invested);
        bucket.daily_cost = money(bucket.daily_cost);
        return bucket;
      })
      .sort(function (a, b) {
        return b.daily_cost - a.daily_cost;
      });
    totals.top_items = list
      .slice()
      .sort(function (a, b) {
        return b.calc.daily_total_cost - a.calc.daily_total_cost;
      })
      .slice(0, 5)
      .map(function (item) {
        return {
          id: item.id,
          name: item.name,
          daily_total_cost: item.calc.daily_total_cost,
          payback_ratio: item.calc.payback_ratio,
        };
      });
    return totals;
  }

  return {
    CATEGORIES: CATEGORIES,
    LIFE_UNITS: LIFE_UNITS,
    DEFAULT_TARIFF_SEGMENTS: DEFAULT_TARIFF_SEGMENTS,
    MONTH_DAYS: MONTH_DAYS,
    computeItem: computeItem,
    summarize: summarize,
    lifeToDays: lifeToDays,
    parseDate: parseDate,
  };
});
