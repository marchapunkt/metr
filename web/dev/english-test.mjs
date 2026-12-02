#!/usr/bin/env node
/**
 * Interaction patterns in English: the built UI with browser language en-US on an installation without METR_LANGUAGE.
 * Checks per page, menu and dialog that no German leftovers are visible (text, aria-label, title, placeholder, options),
 * number, date and time format by language, the language switch without reload and the CSV export (separator and decimal character).
 * User data (topics, series, dashboard and chart names) does not count as UI text.
 *   node dev/english-test.mjs --api <URL> [--images <folder>]
 * Exit 0 = all passed, 1 = failure, 2 = usage error. Called by tests/test_ui.py (builds stack and data).
 */
import { chromium } from "playwright";
import { mkdir, readFile } from "node:fs/promises";
import { germanLeftovers } from "./detect-german.mjs";

const arg = (n) => { const i = process.argv.indexOf(n); return i > 0 ? process.argv[i + 1] : undefined; };
const API = arg("--api")?.replace(/\/$/, ""), IMAGES = arg("--images");
if (!API) { console.error("Usage: node dev/english-test.mjs --api <URL> [--images <folder>]"); process.exit(2); }
let passed = 0, error = 0;
const ok = (name, bed, info = "") => { if (bed) { passed++; console.log("  passed:", name); } else { error++; console.log("  FAILED:", name, info); } };
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
async function end(fn, ms = 15000, step = 250) {
  const endAt = Date.now() + ms;
  for (;;) { try { const v = await fn(); if (v) return v; } catch { /* retry */ } if (Date.now() > endAt) return false; await wait(step); }
}
const j = async (path) => { const r = await fetch(API + path); if (!r.ok) throw new Error(`${path}: ${r.status}`); return r.json(); };
if (IMAGES) await mkdir(IMAGES, { recursive: true });
const image = async (page, name) => { if (IMAGES) await page.screenshot({ path: `${IMAGES}/${name}.png`, fullPage: false }); };

// ---------- User data: does not come from the dictionaries and stays the same in every language ----------
const data = new Set();
for (const r of await j("/api/series")) for (const x of [r.name, r.topic, r.field, r.unit, r.room, r.description, ...(r.tags ?? [])]) if (x) data.add(String(x));
for (const d of await j("/api/dashboards")) { data.add(d.name); for (const k of d.layout?.tiles ?? []) data.add(k.title); }
for (const b of await j("/api/broker")) {
  data.add(b.name); data.add(b.host);
  try { for (const t of (await j(`/api/broker/${b.id}/tree`)).topics) { data.add(t.topic); for (const s of t.topic.split("/")) data.add(s); for (const f of Object.keys(t.fields ?? {})) data.add(f); if (t.value) data.add(String(t.value)); } } catch { /* without tree */ }
}
const user = [...data].filter((x) => x.length > 1).sort((a, b) => b.length - a.length);
const withoutData = (t) => { let s = t; for (const x of user) s = s.split(x).join(" "); return s; };

/** Visible UI text of the page: text, labels for assistive technology, tooltips, placeholders and select options. */
const visible = (page, root = "body") => page.evaluate((w) => {
  const el = document.querySelector(w); if (!el) return "";
  const parts = [el.innerText];
  for (const x of el.querySelectorAll("[aria-label],[title],[placeholder]")) for (const a of ["aria-label", "title", "placeholder"]) { const v = x.getAttribute(a); if (v) parts.push(v); }
  for (const o of el.querySelectorAll("option")) parts.push(o.textContent ?? "");
  for (const d of el.querySelectorAll("dialog[open]")) parts.push(d.innerText);
  return parts.join("\n");
}, root);
async function withoutGerman(page, name, root = "body") {
  const text = withoutData(await visible(page, root));
  const rest = germanLeftovers(text);
  // Locations for debugging: the lines with leftovers
  const table_rows = rest.length ? text.split("\n").filter((z) => germanLeftovers(z).length).slice(0, 6).join(" | ") : "";
  ok(`${name}: no German leftovers`, rest.length === 0, `${rest.join(", ")} in: ${table_rows}`);
}

const browser = await chromium.launch();
try {
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: "en-US", timezoneId: "UTC", acceptDownloads: true });
  const page = await ctx.newPage();
  page.on("pageerror", (e) => ok("no page errors", false, e.message));
  await page.goto(API + "/#/dashboard");
  await page.waitForSelector(".app");
  await page.waitForSelector(".tile .chart", { timeout: 20000 }).catch(() => {});

  console.log("\nLanguage from the browser (installation without METR_LANGUAGE)");
  ok("html lang is en", (await page.evaluate(() => document.documentElement.lang)) === "en");
  const left = await page.locator(".sidebar nav a").allInnerTexts();
  ok("Menu: Dashboard, Topics, Settings", left.map((t) => t.trim()).join(",") === "Dashboard,Topics,Settings", left.join(","));
  ok("Page title in English", /^Dashboard – METR$/.test(await page.title()), await page.title());

  console.log("\nDashboard");
  await end(async () => (await page.locator(".metric-value").count()) > 0, 15000);
  await end(async () => /\d/.test(await page.locator("#as-of").innerText()), 15000);
  const asOf = await page.locator("#as-of").innerText();
  ok("Time in 12-hour format (en-US)", /^\d{1,2}:\d{2}:\d{2}\s?(AM|PM)$/.test(asOf.trim()), asOf);
  const values = await page.locator(".metric-value").allInnerTexts();
  ok("Metrics with decimal point or on/off", values.length > 0 && values.every((w) => w === "–" || /^(on|off)$/.test(w) || /^−?[\d,]+(\.\d+)?( \S+)?$/.test(w)), values.join(" | "));
  ok("Metrics without decimal comma", values.every((w) => !/\d,\d{1,2}( |$)/.test(w)), values.join(" | "));
  await withoutGerman(page, "Dashboard");
  await image(page, "dashboard-en");
  // Periods: month and week in English notation
  await page.locator('[data-range="month"]').click();
  ok("Month: English month name", await end(async () => /^[A-Z][a-z]+ \d{4}$/.test((await page.locator(".timeline-text").innerText()).trim()), 5000), await page.locator(".timeline-text").innerText());
  await page.locator('[data-range="week"]').click();
  const week = await end(async () => { const t = (await page.locator(".timeline-text").innerText()).trim(); return /^W\d{1,2} \d{4}, [A-Z][a-z]{2} \d{1,2}, \d{4} to [A-Z][a-z]{2} \d{1,2}, \d{4}$/.test(t) && t; }, 5000);
  ok("Week: W<n> <year>, date to date", !!week, await page.locator(".timeline-text").innerText());
  await withoutGerman(page, "Dashboard, week timeline");
  await page.locator('[data-range="24h"]').click();
  // Tile menu and series menu
  const tile = page.locator(".tile").first();
  await tile.locator(".tile-header .button-icon").last().click();
  await page.waitForSelector(".menu");
  await withoutGerman(page, "Tile menu", ".menu");
  ok("Tile menu: Export as CSV", (await page.locator(".menu").innerText()).includes("Export as CSV"));
  await page.keyboard.press("Escape");
  await tile.locator(".chip").first().click();
  await page.waitForSelector(".menu");
  await withoutGerman(page, "Series menu", ".menu");
  await page.keyboard.press("Escape");
  // New dashboard: dialog
  await page.locator(".tab-newValue").click();
  await page.waitForSelector("dialog[open]");
  ok("New dashboard dialog in English", (await page.locator("dialog[open] h2").innerText()) === "New dashboard");
  await withoutGerman(page, "New dashboard dialog", "dialog[open]");
  await page.keyboard.press("Escape");

  console.log("\nCSV export by language");
  const loadCsv = async () => {
    await tile.locator(".tile-header .button-icon").last().click();
    const [dl] = await Promise.all([page.waitForEvent("download", { timeout: 15000 }), page.getByRole("menuitem", { name: "Export as CSV" }).click()]);
    return { url: dl.url(), text: await readFile(await dl.path(), "utf8") };
  };
  const c1 = await loadCsv();
  ok("CSV URL: comma, point, language en", /separator=comma/.test(c1.url) && /decimal=point/.test(c1.url) && /language=en/.test(c1.url), c1.url);
  const z1 = c1.text.replace(/^﻿/, "").split("\n");
  ok("CSV en: header in English, comma separated", /^Time \(/.test(z1[0]) && z1[0].includes(","), z1[0]);
  ok("CSV en: decimal point", z1.slice(1, 50).some((z) => /,-?\d+\.\d+/.test(z)) && !z1.slice(1, 50).some((z) => /;\d+,\d+/.test(z)), z1.slice(1, 3).join(" | "));
  ok("CSV en: no German leftovers in the header", germanLeftovers(withoutData(z1[0])).length === 0, z1[0]);

  console.log("\nTopics");
  await page.goto(API + "/#/topics");
  await page.waitForSelector(".tree-row[data-leaf='yes']", { timeout: 20000 });
  await withoutGerman(page, "Topics");
  await page.locator(".tree-row[data-leaf='yes'] .tree-action .button-icon").first().click();
  await page.waitForSelector(".menu");
  await withoutGerman(page, "Topic menu", ".menu");
  await page.keyboard.press("Escape");
  await page.locator("input[type=search]").fill("x");
  await withoutGerman(page, "Topics with filter");
  await page.locator("input[type=search]").fill("");

  console.log("\nSettings");
  for (const u of ["broker", "ingest", "homeassistant", "seriesList", "metadata", "retention", "system", "appearance"]) {
    await page.goto(API + "/#/settings/" + u);
    await page.waitForSelector(".settings-content .panel h2");
    await end(async () => !(await page.locator("[role=status]").filter({ hasText: /Loading/ }).count()), 5000);
    await withoutGerman(page, "Settings › " + u);
    if (u === "system") await image(page, "settings-system-en");
  }
  // Add broker: dialog and API error message in English
  await page.goto(API + "/#/settings/broker");
  await page.getByRole("button", { name: "Add broker" }).click();
  await page.waitForSelector("dialog[open]");
  await withoutGerman(page, "Dialog Add broker", "dialog[open]");
  await page.keyboard.press("Escape");
  // Connect Home Assistant: dialog with check (no address reachable: API error message in English)
  await page.goto(API + "/#/settings/homeassistant");
  await page.getByRole("button", { name: "Connect Home Assistant" }).first().click();
  await page.waitForSelector("dialog[open]");
  await page.locator("dialog[open] input").nth(1).fill("http://127.0.0.1:9");
  await page.locator("dialog[open] input[type=password]").fill("x".repeat(40));
  await page.getByRole("button", { name: "Test connection" }).click();
  await end(async () => (await page.locator("dialog[open] [data-checkResult=error]").count()) > 0, 15000);
  await withoutGerman(page, "Dialog Connect Home Assistant", "dialog[open]");
  await page.keyboard.press("Escape");
  const errorText = await page.evaluate(async () => { const r = await fetch("/api/series/987654", { headers: { "accept-language": "en" } }); return (await r.json()).detail ?? ""; });
  ok("API error text in English", typeof errorText === "string" && errorText.length > 0 && germanLeftovers(errorText).length === 0, errorText);

  console.log("\nLanguage switch without reload (Settings › Darstellung)");
  await page.goto(API + "/#/settings/appearance");
  await page.waitForSelector("[data-language-choice]");
  await image(page, "settings-appearance-en");
  await page.evaluate(() => { window.__withoutReload = 1; });
  await page.locator('[data-language-choice="de"]').click();
  ok("Switch to German: lang de, heading Sprache", await end(async () => (await page.evaluate(() => document.documentElement.lang)) === "de" && (await page.locator("#language-title").innerText()) === "Sprache", 3000));
  ok("Menu immediately in German (Darstellung)", (await page.locator(".submenu a[aria-current=page]").innerText()) === "Darstellung");
  ok("no reload", (await page.evaluate(() => window.__withoutReload)) === 1);
  ok("Choice saved (metr.sprache)", (await page.evaluate(() => localStorage.getItem("metr.language"))) === "de");
  await page.goto(API + "/#/dashboard");
  await page.waitForSelector("#as-of");
  ok("German: time in 24 hours", await end(async () => /^\d{2}:\d{2}:\d{2}$/.test((await page.locator("#as-of").innerText()).trim()), 5000), await page.locator("#as-of").innerText());
  await page.goto(API + "/#/settings/appearance");
  await page.waitForSelector("[data-language-choice]");
  await page.locator('[data-language-choice=""]').click();
  ok("Back to installation: browser language en", await end(async () => (await page.evaluate(() => document.documentElement.lang)) === "en" && (await page.locator("#language-title").innerText()) === "Language", 3000));
  ok("own choice removed", (await page.evaluate(() => localStorage.getItem("metr.language"))) === null);
  // CSV format selectable: semicolon in English
  await page.locator("[data-csv-separator]").selectOption("semicolon");
  await page.goto(API + "/#/dashboard");
  await page.waitForSelector(".tile .chart");
  const c2 = await loadCsv();
  const k2 = c2.text.replace(/^﻿/, "").split("\n")[0];
  ok("CSV with chosen semicolon", /separator=semicolon/.test(c2.url) && k2.includes(";") && /^Time \(/.test(k2), k2);
  await page.evaluate(() => localStorage.removeItem("metr.csv"));

  console.log("\nDesigner");
  await page.goto(API + "/#/settings/appearance/designer");
  await page.waitForSelector("#designer-title");
  ok("Designer title in English", (await page.locator("#designer-title").innerText()) === "Custom theme");
  const groups = await page.locator("select option").allInnerTexts();
  ok("Palette groups in English", groups.includes("Sunset and warmth") && groups.includes("Ocean and cool"), groups.join(","));
  await withoutGerman(page, "Designer");
  { const k = await page.locator("main").innerText(); ok("Designer: contrast values with decimal point", /\d\.\d:1/.test(k) && !/\d,\d:1/.test(k), k.match(/.{0,12}:1.{0,6}/)?.[0] ?? "no contrast value"); }
  await image(page, "designer-en");
  ok("Palette name translated (Clear Modern)", (await page.locator('[data-palette="clear-modern"] .palettes-name').count()) === 0 || (await page.locator('[data-palette="clear-modern"] .palettes-name').innerText()) === "Clear Modern");
  await ctx.close();

  console.log("\nPhone");
  const tel = await browser.newContext({ viewport: { width: 390, height: 844 }, locale: "en-US", timezoneId: "UTC", isMobile: true, hasTouch: true });
  const p2 = await tel.newPage();
  await p2.goto(API + "/#/dashboard");
  await p2.waitForSelector(".app");
  await p2.waitForSelector(".tile .chart", { timeout: 20000 }).catch(() => {});
  ok("Phone: no horizontal scrolling", await p2.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
  await withoutGerman(p2, "Phone Dashboard");
  await image(p2, "phone-dashboard-en");
  await p2.goto(API + "/#/topics");
  await p2.waitForSelector(".tree", { timeout: 20000 });
  await withoutGerman(p2, "Phone Topics");
  await image(p2, "phone-topics-en");
  await tel.close();
} catch (e) { error++; console.log("  FAILED: flow", e.message); }
finally { await browser.close(); }
console.log(`\n${passed} passed, ${error} failed`);
process.exit(error ? 1 : 0);
