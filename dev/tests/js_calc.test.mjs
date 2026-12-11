/**
 * Python ↔ JavaScript 计算一致性测试。
 * 运行：node tests/js_calc.test.mjs
 */
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const Calc = require("../src/dailycost/static/calc.js");

const here = path.dirname(fileURLToPath(import.meta.url));
const vectors = JSON.parse(fs.readFileSync(path.join(here, "fixtures", "calc_vectors.json"), "utf8"));

const INT_FIELDS = new Set([
  "days_owned",
  "days_expected",
  "days_remaining",
  "days_overdue",
  "payback_days_left",
]);
const MONEY_FIELDS = new Set([
  "depreciable",
  "daily_depreciation",
  "accrued_depreciation",
  "book_value",
  "daily_electricity_cost",
  "accrued_electricity_cost",
  "yearly_electricity_cost",
  "other_daily_cost",
  "daily_running_cost",
  "daily_total_cost",
  "accrued_total_cost",
  "lifetime_total_cost",
  "monthly_total_cost",
  "paid_back_amount",
  "net_daily_saving",
  "savings_to_date",
  "alt_daily_cost",
]);
const RATIO_FIELDS = new Set(["usage_ratio", "depreciation_ratio", "payback_ratio"]);
const KWH_FIELDS = new Set(["daily_kwh", "monthly_kwh", "electricity_price"]);
const EXACT_FIELDS = new Set([
  "today",
  "end_date",
  "purchase_date",
  "upcoming",
  "status",
  "electricity_enabled",
  "payback_mode",
  "payback_date",
]);

function tolerance(field) {
  if (INT_FIELDS.has(field)) return 0;
  if (MONEY_FIELDS.has(field)) return 0.011;
  if (RATIO_FIELDS.has(field)) return 0.0002;
  if (KWH_FIELDS.has(field)) return 0.0003;
  if (EXACT_FIELDS.has(field)) return 0;
  return 0.0001;
}

let failures = 0;
let checks = 0;

function compare(label, expected, got) {
  checks += 1;
  if (typeof expected === "number" && typeof got === "number") {
    const tol = tolerance(label);
    if (Math.abs(expected - got) <= tol + 1e-12) return;
    failures += 1;
    console.error(`[${label}] python=${expected} js=${got} (tol ${tol})`);
    return;
  }
  if (Array.isArray(expected) || Array.isArray(got)) {
    if (!Array.isArray(expected) || !Array.isArray(got) || expected.length !== got.length) {
      failures += 1;
      console.error(`[${label}] array mismatch: ${JSON.stringify(expected)} vs ${JSON.stringify(got)}`);
      return;
    }
    expected.forEach((value, index) => compare(label, value, got[index]));
    return;
  }
  if (expected && got && typeof expected === "object" && typeof got === "object") {
    const keys = new Set([...Object.keys(expected), ...Object.keys(got)]);
    for (const key of keys) compare(key, expected[key], got[key]);
    return;
  }
  if (expected === got) return;
  failures += 1;
  console.error(`[${label}] python=${JSON.stringify(expected)} js=${JSON.stringify(got)}`);
}

for (const vector of vectors) {
  const actual = Calc.computeItem(vector.input, vector.today, vector.settings).calc;
  for (const key of Object.keys(vector.calc)) {
    compare(key, vector.calc[key], actual[key]);
  }
}

if (failures) {
  console.error(`\n${failures} / ${checks} 项不一致`);
  process.exit(1);
}
console.log(`✓ ${vectors.length} 组向量、${checks} 项字段与 Python 完全一致`);
