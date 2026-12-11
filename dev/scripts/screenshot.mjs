/**
 * 开发期视觉检查：截图主要页面，收集控制台错误。
 * 用法：PLAYWRIGHT_BROWSERS_PATH=./.browsers node scripts/screenshot.mjs [baseUrl]
 */
import { chromium } from "playwright";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const base = process.argv[2] || "http://127.0.0.1:8897";
const outDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "screenshots");
fs.mkdirSync(outDir, { recursive: true });

const browser = await chromium.launch();
const errors = [];

async function shoot(page, name, fullPage = false) {
  await page.waitForTimeout(450);
  await page.screenshot({ path: path.join(outDir, name + ".png"), fullPage });
  console.log("shot", name);
}

function watch(page, label) {
  page.on("console", (msg) => {
    if (msg.type() === "error") errors.push(`[${label}] console: ${msg.text()}`);
  });
  page.on("pageerror", (err) => errors.push(`[${label}] pageerror: ${err.message}`));
  page.on("requestfailed", (req) => errors.push(`[${label}] requestfailed: ${req.url()} ${req.failure()?.errorText}`));
}

const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, deviceScaleFactor: 2 });
const page = await context.newPage();
watch(page, "desktop");
await page.goto(base + "/#/", { waitUntil: "networkidle" });
await page.waitForSelector(".hero-number strong");
await shoot(page, "01-overview");
await shoot(page, "01-overview-full", true);

await page.click('[data-nav="items"]');
await page.waitForSelector(".item-grid");
await shoot(page, "02-items");

const applianceCard = page.locator('a.card:has-text("一级能效变频空调")');
if (await applianceCard.count()) {
  await applianceCard.first().click();
} else {
  await page.click(".item-grid .card");
}
await page.waitForSelector(".ring");
await shoot(page, "03-detail");
await shoot(page, "03-detail-full", true);

await page.click('.detail-actions a[href$="/edit"]');
await page.waitForSelector("#item-form");
await shoot(page, "04-form");
await page.click("#f-purchase-trigger");
await page.waitForSelector("#date-popover:not([hidden])");
await shoot(page, "04-form-date-picker");
await page.click("#f-purchase-trigger");
await page.click("#f-subcat");
await page.waitForSelector("#subcat-options:not([hidden])");
await shoot(page, "04-form-tag-options");
await page.keyboard.press("Escape");
await shoot(page, "04-form-full", true);

await page.goto(base + "/#/settings", { waitUntil: "networkidle" });
await shoot(page, "05-settings");
await shoot(page, "05-settings-full", true);

await page.goto(base + "/#/about", { waitUntil: "networkidle" });
await shoot(page, "06-about");

await page.goto(base + "/#/", { waitUntil: "networkidle" });
await page.evaluate(() => localStorage.setItem("dailycost.theme", "dark"));
await page.reload({ waitUntil: "networkidle" });
await page.waitForSelector(".hero-number strong");
await shoot(page, "07-overview-dark");

const mobile = await browser.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true });
const mpage = await mobile.newPage();
watch(mpage, "mobile");
await mpage.goto(base + "/#/", { waitUntil: "networkidle" });
await mpage.waitForSelector(".hero-number strong");
await shoot(mpage, "08-mobile-overview");
await mpage.goto(base + "/#/items", { waitUntil: "networkidle" });
await mpage.waitForSelector(".item-grid");
await shoot(mpage, "09-mobile-items");
await mpage.goto(base + "/#/item/" + (await mpage.evaluate(() => document.querySelector(".item-grid .card").getAttribute("href").split("/").pop())), { waitUntil: "networkidle" });
await shoot(mpage, "10-mobile-detail");
await mpage.goto(base + "/#/new", { waitUntil: "networkidle" });
await shoot(mpage, "11-mobile-form");

console.log(errors.length ? "ERRORS:\n" + errors.join("\n") : "no console errors");
await browser.close();
if (errors.length) process.exitCode = 1;
