/**
 * 端到端交互测试：真实浏览器里走一遍「新建 → 详情 → 编辑 → 设置 → 归档 → 删除 → 示例」。
 * 用法：PLAYWRIGHT_BROWSERS_PATH=./.browsers node tests/ui_e2e.mjs http://127.0.0.1:18899
 */
import { chromium } from "playwright";
import assert from "node:assert/strict";

const base = process.argv[2] || "http://127.0.0.1:18899";
const errors = [];

function watch(page, label) {
  page.on("console", (msg) => {
    if (msg.type() === "error") errors.push(`[${label}] console: ${msg.text()}`);
  });
  page.on("pageerror", (err) => errors.push(`[${label}] pageerror: ${err.message}`));
  page.on("requestfailed", (req) => errors.push(`[${label}] requestfailed: ${req.url()} ${req.failure()?.errorText}`));
}

async function text(page, selector) {
  return (await page.locator(selector).first().innerText()).trim();
}

const browser = await chromium.launch();
const context = await browser.newContext({ viewport: { width: 1360, height: 950 } });
const page = await context.newPage();
watch(page, "desktop");

await page.goto(base + "/#/", { waitUntil: "networkidle" });
assert.match(await text(page, "#main"), /还没有记下任何东西/);
console.log("✓ 空状态");

await page.click('a[href="#/new"]');
await page.waitForSelector("#f-name");
await page.fill("#f-name", "测试咖啡机");
await page.click('[data-cat="kitchen"]');
await page.fill("#f-subcat", "咖啡机");
await page.waitForSelector("#subcat-options:not([hidden])");
await page.click('#subcat-options [data-tag-value="咖啡机"]');
assert.equal(await page.inputValue("#f-subcat"), "咖啡机");
console.log("✓ 二级标签下拉选择");

// 自定义日期选择器：切到上个月并选 1 号
await page.click("#f-purchase-trigger");
await page.waitForSelector("#date-popover:not([hidden])");
assert.ok(await page.isVisible(".date-grid"));
await page.click('[data-date-nav="-1"]');
await page.click(".date-day:not(.is-outside)");
assert.match(await text(page, "#f-purchase-label"), /年.*月.*日/);
console.log("✓ 自定义日期选择器");
await page.fill("#f-price", "2400");
await page.fill("#f-residual", "400");
await page.fill("#f-life", "4");
await page.selectOption("#f-life-unit", "year");
await page.fill("#f-other", "2");
await page.evaluate(() => {
  const el = document.querySelector("#f-elec");
  el.checked = true;
  el.dispatchEvent(new Event("change", { bubbles: true }));
});
await page.fill("#f-power", "1350");
await page.fill("#f-hours", "0.5");
await page.fill("#f-days", "6");
await page.fill("#f-standby", "2");
await page.click('[data-mode="saving"]');
await page.fill("#f-alt", "20");
await page.waitForTimeout(250);

const preview = await text(page, "#preview-total");
assert.notEqual(preview, "待填写");
assert.match(preview, /^[\d,]+\.\d{2}$/);
console.log("✓ 实时预览", preview);

await page.click("#save-button");
await page.waitForURL(/#\/item\//);
await page.waitForSelector(".ring");
assert.equal(await text(page, ".detail-title h1"), "测试咖啡机");
assert.match(await text(page, "#main"), /厨具 · 咖啡机/);
const detailDaily = await text(page, ".metric-value");
console.log("✓ 保存并进入详情，日均", detailDaily);

// 详情页数字应与概览一致
await page.click('a[data-nav="overview"]');
await page.waitForSelector(".hero-number strong");
const heroNumber = await text(page, ".hero-number strong");
assert.equal(heroNumber, detailDaily.replace("¥", "").trim(), "概览日均应与详情一致");
console.log("✓ 概览汇总一致");

// 编辑价格
await page.click('a[data-nav="items"]');
await page.waitForSelector(".item-grid .card");
await page.click(".item-grid .card");
await page.waitForSelector(".ring");
await page.click('.detail-actions a[href$="/edit"]');
await page.waitForSelector("#f-price");
await page.fill("#f-price", "3000");
await page.click("#save-button");
await page.waitForFunction(() => !location.hash.endsWith("/edit"));
await page.waitForSelector(".ring");
assert.match(await text(page, "#main"), /¥3,000/);
const itemUrl = page.url();
console.log("✓ 编辑保存");

// 设置默认电价
await page.click('a[data-nav="settings"]');
await page.waitForSelector("#s-price");
await page.fill("#s-price", "0.7");
await page.evaluate(() => {
  const el = document.querySelector("#s-tariff-enabled");
  el.checked = true;
  el.dispatchEvent(new Event("change", { bubbles: true }));
});
// 标签管理：给数码加二级标签，并新建一个一级标签
const digitalGroup = page.locator('[data-tag-key="digital"]');
await digitalGroup.locator(".tag-child-input").fill("测试标签");
await digitalGroup.locator("[data-tag-add-child]").click();
await page.fill("#new-primary-label", "测试分类");
await page.click("[data-tag-add-primary]");
assert.match(await text(page, "#tag-manager"), /测试标签/);
assert.match(await text(page, "#tag-manager"), /测试分类/);
console.log("✓ 标签管理新增");
await page.click('[data-action="save-settings"]');
await page.waitForTimeout(500);
assert.match(await text(page, "#toast-region"), /设置已保存/);
console.log("✓ 设置保存（启用峰谷）");

await page.goto(itemUrl, { waitUntil: "networkidle" });
await page.waitForSelector(".ring");
assert.match(await text(page, "#main"), /峰谷平均/);
assert.match(await text(page, "#main"), /峰谷明细/);
console.log("✓ 峰谷电费明细");

// 刷新后仍在
await page.reload({ waitUntil: "networkidle" });
await page.waitForSelector(".ring");
await page.goto(base + "/#/", { waitUntil: "networkidle" });
await page.waitForSelector(".hero-number strong");
assert.match(await text(page, ".hero-number strong"), /^\d/);
console.log("✓ 刷新后数据仍在");

// 归档
await page.click('a[data-nav="items"]');
await page.waitForSelector(".item-grid .card");
await page.click(".item-grid .card");
await page.waitForSelector(".ring");
await page.click('[data-action="archive"]');
await page.waitForTimeout(600);
assert.match(await text(page, "#toast-region"), /已归档/);
await page.goto(base + "/#/items", { waitUntil: "networkidle" });
assert.match(await text(page, "#main"), /没有匹配的物品|还没有/);
assert.ok(await page.isVisible("[data-archived-only]"), "应出现归档筛选");
await page.click("[data-archived-only]");
await page.waitForSelector(".item-grid .card");
assert.match(await text(page, "#main"), /测试咖啡机/);
console.log("✓ 归档后从清单消失，归档箱可见");

// 移出归档并删除
await page.goto(itemUrl, { waitUntil: "networkidle" });
await page.waitForSelector(".ring");
await page.click('[data-action="archive"]');
await page.waitForTimeout(500);
await page.click('[data-action="delete"]');
await page.waitForSelector(".modal");
await page.click('.modal [data-modal="ok"]');
await page.waitForTimeout(600);
assert.match(await text(page, "#main"), /还没有记下任何东西|没有匹配的物品|归档箱是空的/);
console.log("✓ 删除并回到空账本");

// 示例数据
await page.goto(base + "/#/settings", { waitUntil: "networkidle" });
await page.click('[data-action="demo"]');
await page.waitForFunction(() => location.hash === "#/");
await page.waitForSelector(".hero-number strong");
assert.notEqual(await text(page, ".hero-number strong"), "0.00");
console.log("✓ 示例数据载入");

// 导入备份（覆盖 file input）
await page.goto(base + "/#/settings", { waitUntil: "networkidle" });
await page.setInputFiles("#import-file", {
  name: "backup.json",
  mimeType: "application/json",
  buffer: Buffer.from(
    JSON.stringify({
      items: [
        {
          name: "导入的空气净化器",
          category: "appliance",
          purchase_date: "2026-01-01",
          price: 1299,
          life_value: 5,
          life_unit: "year",
          payback_mode: "usage",
          electricity: { enabled: true, power_w: 45, hours_per_day: 8, days_per_week: 7, standby_w: 0.5 },
        },
      ],
    }),
    "utf8"
  ),
});
await page.waitForTimeout(900);
assert.match(await text(page, "#toast-region"), /已导入 1 条/);
console.log("✓ 导入备份");
await page.goto(base + "/#/items", { waitUntil: "networkidle" });
await page.click('[data-category="all"]');
assert.match(await text(page, "#main"), /导入的空气净化器/);

// 主题切换
const before = await page.getAttribute("html", "data-theme");
await page.click("#theme-toggle");
await page.waitForTimeout(200);
const after = await page.getAttribute("html", "data-theme");
assert.notEqual(before, after);
console.log("✓ 主题切换", before, "→", after);

// 移动端
const mobile = await browser.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });
const mpage = await mobile.newPage();
watch(mpage, "mobile");
await mpage.goto(base + "/#/", { waitUntil: "networkidle" });
assert.ok(await mpage.isVisible(".tabbar"));
await mpage.click('.tabbar a[data-tab="items"]');
await mpage.waitForSelector(".item-grid .card");
await mpage.click(".item-grid .card");
await mpage.waitForSelector(".ring");
assert.ok(await mpage.isVisible(".metric-grid"));
console.log("✓ 移动端导航与详情");

assert.deepEqual(errors, [], "不应有控制台错误/失败请求：\n" + errors.join("\n"));
console.log("\n全部端到端检查通过");
await browser.close();
