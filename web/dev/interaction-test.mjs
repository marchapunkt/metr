#!/usr/bin/env node
/**
 * Interaction-pattern test: assertions per interaction pattern against the built UI on the real API.
 *   node dev/interaction-test.mjs --api <URL> --mqtt <host:port> [--stack <stack.sh>]
 * Expects a running test stack with data (called by tests/test_ui.py, which builds and fills it).
 * Exit 0 = all assertions passed, 1 = failure, 2 = usage or environment error.
 */
import { chromium } from "playwright";
import { execFileSync } from "node:child_process";
import { readFile } from "node:fs/promises";
import { send } from "./mqtt-send.mjs";
import { leftEdge, startOfDay, periodStart, shift, dateText } from "../src/window.ts";

const arg = (n) => { const i = process.argv.indexOf(n); return i > 0 ? process.argv[i + 1] : undefined; };
const API = arg("--api"), MQTT = arg("--mqtt"), STACK = arg("--stack");
if (!API || !MQTT) { console.error("Usage: node dev/interaction-test.mjs --api <URL> --mqtt <host:port> [--stack <stack.sh>]"); process.exit(2); }
const THROTTLE = Number(process.env.INTERACTION_PATTERNS_THROTTLE || 1);   // CPU throttling factor for the browser (development aid, simulates slow CI runners)
const BASIS = API.replace(/\/$/, "");
// The field order of <input type=date> for keyboard input (DD MM YYYY or MM DD YYYY) follows the process language in Chromium
// (LANGUAGE/LANG), not the context locale. Without a fixed language the test depends on the machine (GitHub runner: en-US, lab: de-DE).
const browser = await chromium.launch({ args: ["--lang=de-DE"], env: { ...process.env, LANGUAGE: "de_DE" } });
let passed = 0, error = 0;
const ok = (name, bed, info = "") => { if (bed) { passed++; console.log("  passed:", name); } else { error++; console.log("  FAILED:", name, info); } };
const ONLY = arg("--only") || process.env.INTERACTION_PATTERNS_ONLY;   // only groups whose heading contains this text (development aid)
const group = (n) => { if (ONLY && !n.includes(ONLY)) return false; console.log("\n" + n); return true; };
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
async function end(fn, ms = 15000, step = 250) {
  const endAt = Date.now() + ms;
  for (;;) { try { const v = await fn(); if (v) return v; } catch { /* retry */ } if (Date.now() > endAt) return false; await wait(step); }
}
const j = async (path, opt) => { const r = await fetch(BASIS + path, opt); if (!r.ok && r.status !== 204) throw new Error(`${path}: ${r.status}`); return r.status === 204 ? null : r.json(); };
const sj = (method, path, body) => j(path, { method: method, headers: { "content-type": "application/json" }, body: JSON.stringify(body) });

// ---------- Base state per group: the same five series and two dashboards as in the prototype ----------
const BASE_SERIES = [
  ["source-a/group-1/temperature", "", "Temperatur 1", "°C", "gauge", "Raum 1", ["climate"]],
  ["source-b/group-2/power", "", "Leistung 2", "W", "gauge", "Gewerk 1", ["energy"]],
  ["source-b/group-2/energy", "", "Energie 3", "kWh", "counter", "Gewerk 1", ["energy"]],
  ["source-a/group-3/status", "", "Zustand 4", "", "gauge", "Raum 2", []],
  ["source-a/group-1/data", "humidity", "Feuchte 5", "%", "gauge", "Raum 1", ["climate"]],
];
async function initialState() {
  const seriesList = await j("/api/series");
  const basis = new Set(BASE_SERIES.map((b) => b[0] + "|" + b[1]));
  // end the selection first, then delete the series: otherwise the collector recreates it with the next message
  for (const a of await j("/api/selection")) if (!basis.has(a.pattern + "|" + a.field)) await j(`/api/selection/${a.id}`, { method: "DELETE" });
  await wait(2500);   // the collector re-reads the selection every 0.5 to 2 s
  for (const r of seriesList) if (!basis.has(r.topic + "|" + r.field)) await j(`/api/series/${r.id}`, { method: "DELETE" });
  const id = {};
  for (const [topic, field, name, unit, kind, room, tags] of BASE_SERIES) {
    const r = (await j("/api/series")).find((x) => x.topic === topic && x.field === field);
    if (!r) throw new Error("Base series missing: " + topic);
    await sj("PATCH", `/api/series/${r.id}`, { name, unit, kind, room, tags, description: "" });
    if (r.paused && r.selection_id) await sj("PATCH", `/api/selection/${r.selection_id}`, { active: true });
    id[name] = String(r.id);
  }
  for (const d of await j("/api/dashboards")) await j(`/api/dashboards/${d.id}`, { method: "DELETE" });
  const f = (series, color, axis = "auto", smooth = false) => ({ seriesId: id[series], color: `var(--chart-${color})`, axis, smooth });
  await sj("POST", "/api/dashboards", { name: "Übersicht", layout: { tiles: [
    { id: "k1", title: "Temperatur und Leistung", wide: true, comparison: false, seriesList: [f("Temperatur 1", 1), f("Leistung 2", 3)] },
    { id: "k2", title: "Energie", wide: false, comparison: false, seriesList: [f("Energie 3", 2)] },
    { id: "k3", title: "Feuchte und Zustand", wide: false, comparison: false, seriesList: [f("Feuchte 5", 4, "auto", true), f("Zustand 4", 5, "right")] },
  ] } });
  await sj("POST", "/api/dashboards", { name: "Vergleich", layout: { tiles: [
    { id: "k4", title: "Heute gegen gestern", wide: true, comparison: true, seriesList: [f("Temperatur 1", 1)] },
  ] } });
  return id;
}

async function newValue(width = 1440, height = 900, hash = "dashboard") {
  await initialState();
  const ctx = await browser.newContext({ viewport: { width: width, height: height }, acceptDownloads: true, locale: "de-DE", timezoneId: "UTC" });
  const page = await ctx.newPage();
  if (THROTTLE > 1) await (await ctx.newCDPSession(page)).send("Emulation.setCPUThrottlingRate", { rate: THROTTLE });   // slow-runner simulation
  page.on("pageerror", (e) => ok("no page errors", false, e.message));
  await page.goto(BASIS + "/#/" + hash);
  await page.waitForSelector(".app");
  if (hash === "dashboard") await page.waitForSelector('[data-tile-id="k1"] .chart');
  return { ctx, page };
}
const seriesCount = (page, kid) => page.locator(`[data-tile-id="${kid}"] .chart`).getAttribute("data-seriesList");
const axes = (page, kid) => page.locator(`[data-tile-id="${kid}"] .chart`).getAttribute("data-axes");
/** Drag with intermediate steps like by hand (a single jump does not trigger dragstart in Chromium when the target is a canvas). */
async function drag(page, source, target) {
  await target.scrollIntoViewIfNeeded();   // target must be in view (the mouse does not leave the viewport)
  const a = await source.boundingBox(), t = await target.boundingBox();
  await page.mouse.move(a.x + a.width / 2, a.y + a.height / 2); await page.mouse.down();
  await page.mouse.move(a.x + a.width / 2 - 20, a.y + a.height / 2, { steps: 3 });
  await page.mouse.move(t.x + t.width / 2, t.y + t.height / 2, { steps: 12 }); await page.mouse.up();
}
const menuEntry = (page, name) => page.getByRole("menuitem", { name, exact: true });
const berlinHM = (ms) => new Intl.DateTimeFormat("en-GB", { timeZone: "Europe/Berlin", hour: "2-digit", minute: "2-digit", hour12: false }).format(ms).split(":").reduce((h, m) => h * 60 + +m);
const berlin = (ms, opt) => new Intl.DateTimeFormat("de-DE", { timeZone: "Europe/Berlin", ...opt }).format(ms);

try {
  if (group("Frame: menu on the left, no frame jump")) {
    const { ctx, page } = await newValue();
    const boxes = [];
    for (const h of ["dashboard", "topics", "settings/broker", "settings/system"]) {
      await page.goto(BASIS + "/#/" + h); await page.waitForSelector(".sidebar");
      boxes.push(await page.locator(".sidebar").boundingBox());
    }
    const left = await page.locator(".sidebar nav a").allInnerTexts();
    ok("Menu on the left with Dashboard, Topics, Einstellungen", left.map((t) => t.trim()).join(",") === "Dashboard,Topics,Einstellungen", left.join(","));
    ok("Sidebar stays the same on all pages (x, y, width, height)", boxes.every((b) => b.x === boxes[0].x && b.y === boxes[0].y && b.width === boxes[0].width && b.height === boxes[0].height), JSON.stringify(boxes));
    const mainX = [];
    for (const h of ["dashboard", "topics", "settings/retention"]) { await page.goto(BASIS + "/#/" + h); await page.waitForSelector(".app-main h1"); mainX.push((await page.locator(".app-main").boundingBox()).x); }
    ok("Main area starts at the same position on all pages", mainX.every((x) => x === mainX[0]), mainX.join(","));
    await ctx.close();
  }

  if (group("(1) several series stacked, (2) second axis for different units")) {
    const { ctx, page } = await newValue();
    ok("(1) chart with two series stacked", (await seriesCount(page, "k1")) === "2");
    ok("(2) different units: second series gets the right axis", (await axes(page, "k1")) === "left,right", await axes(page, "k1"));
    ok("(2) one unit: left axis only", (await axes(page, "k2")) === "left");
    await page.locator('[aria-label="Reihe zu Energie hinzufügen"]').selectOption({ label: "Temperatur 1" });
    ok("(1) series added to second chart via selection", (await seriesCount(page, "k2")) === "2");
    ok("(2) new unit in the chart gets the right axis", (await axes(page, "k2")) === "left,right", await axes(page, "k2"));
    const saved = await end(async () => (await j("/api/dashboards"))[0].layout.tiles.find((k) => k.id === "k2").seriesList.length === 2, 5000);
    ok("Change is saved on the server (layout as JSON)", saved);
    await ctx.close();
  }

  if (group("(3) compare two time ranges")) {
    const { ctx, page } = await newValue();
    ok("Comparison off at start", (await page.locator('[data-tile-id="k2"] .chart').getAttribute("data-comparison")) === "no");
    await page.getByRole("button", { name: "Menü Diagramm Energie" }).click();
    await menuEntry(page, "Vergleich wie Dashboard (Vortag)").click();
    ok("Comparison on: against previous day (selection in the dashboard)", (await page.locator('[data-tile-id="k2"] .chart').getAttribute("data-comparison")) === "yes");
    ok("Label “gegen Vortag” visible", await page.locator('[data-tile-id="k2"] .badge', { hasText: "gegen Vortag" }).isVisible());
    await page.getByRole("tab", { name: "Vergleich" }).click();
    ok("saved comparison dashboard shows comparison", (await page.locator('[data-tile-id="k4"] .chart').getAttribute("data-comparison")) === "yes");
    await ctx.close();
  }

  if (group("(4) zoom and drag a time range")) {
    const { ctx, page } = await newValue();
    const d = page.locator('[data-tile-id="k1"] .chart'), b = await d.boundingBox();
    ok("Zoom empty at start", (await d.getAttribute("data-zoom")) === "");
    await page.mouse.move(b.x + b.width * 0.35, b.y + b.height * 0.4); await page.mouse.down();
    await page.mouse.move(b.x + b.width * 0.55, b.y + b.height * 0.4, { steps: 8 }); await page.mouse.move(b.x + b.width * 0.7, b.y + b.height * 0.4, { steps: 8 }); await page.mouse.up();
    await page.waitForTimeout(500);
    const z = await d.getAttribute("data-zoom");
    ok("Time range selected by dragging", /^\d+-\d+$/.test(z ?? ""), String(z));
    const reset = page.locator('[data-tile-id="k1"] .tile-footer button', { hasText: "Zoom" });
    ok("Zoom button shows the range in Berlin time", (await reset.count()) === 1 && /\d{2}:\d{2}:\d{2} bis \d{2}:\d{2}:\d{2}/.test(await reset.innerText()));
    await reset.click();
    ok("Zoom reset", (await d.getAttribute("data-zoom")) === "");
    await ctx.close();
  }

  if (group("(5) arrange tiles by drag and drop")) {
    const { ctx, page } = await newValue();
    const order = () => page.locator(".tile").evaluateAll((els) => els.map((e) => e.getAttribute("data-tile-id")));
    const before = await order();
    await page.getByRole("button", { name: "Kachel Feuchte und Zustand verschieben" }).dragTo(page.locator('[data-tile-id="k1"]'));
    const after = await order();
    ok("Order changed by dragging", before.join() === "k1,k2,k3" && after.join() === "k3,k1,k2", `${before} -> ${after}`);
    await page.getByRole("button", { name: "Menü Diagramm Feuchte und Zustand" }).click();
    await menuEntry(page, "Nach hinten").click();
    ok("Alternative without a mouse: menu “Nach hinten”", (await order()).join() === "k1,k3,k2");
    await page.waitForTimeout(1200);
    await page.reload(); await page.waitForSelector('[data-tile-id="k1"] .chart');
    ok("Order persists after reload (saved on the server)", (await order()).join() === "k1,k3,k2", (await order()).join());
    await ctx.close();
  }

  if (group("(6) drag a series from the topic tree onto a chart")) {
    const { ctx, page } = await newValue();
    await page.getByRole("button", { name: "Topic-Baum" }).click();
    await page.waitForSelector('.tree-panel [data-topic="source-a/group-3/status"]');
    ok("Topic tree open as a side panel", await page.locator(".tree-panel").isVisible());
    await drag(page, page.locator('.tree-panel [data-topic="source-a/group-3/status"]'), page.locator('[data-tile-id="k2"] .chart'));
    ok("recorded topic added to the chart by dragging", await end(async () => (await seriesCount(page, "k2")) === "2", 5000));
    const before = (await j("/api/series")).length;
    await drag(page, page.locator('.tree-panel [data-topic="source-b/group-2/voltage"]'), page.locator('[data-tile-id="k2"] .chart'));
    ok("Dragging a topic that is not recorded yet creates the series and adds it", await end(async () => (await seriesCount(page, "k2")) === "3" && (await j("/api/series")).length === before + 1, 8000));
    ok("Message states that recording started", (await page.locator(".notice", { hasText: "Aufzeichnung gestartet" }).count()) >= 1);
    await ctx.close();
  }

  if (group("(7) context menu on chart and series (color, axis, smoothing, remove)")) {
    const { ctx, page } = await newValue();
    const chip = page.locator('[data-tile-id="k2"] .chip').first();
    await chip.click({ button: "right" });
    ok("Series menu: change color, axes, smoothing, remove", (await page.getByRole("menu").getByRole("menuitem").allInnerTexts()).join("|").includes("Achse rechts") && await menuEntry(page, "Farbe ändern").isVisible() && await menuEntry(page, "Glättung").isVisible() && await menuEntry(page, "Aus Diagramm entfernen").isVisible());
    {   // Line color per series: fixed palette (not from the theme), applies in all charts, “Automatisch” resets
      const rid = await chip.getAttribute("data-series");
      const before = await chip.locator(".chip-color").getAttribute("data-color");
      ok("Lines without their own color use the original palette (not the theme)", ["#7db4ff", "#ffa45c", "#4fe39a", "#ff7a93", "#c995ff", "#ffd35a", "#4fd8e8", "#b9c76b"].includes(before), before);
      await menuEntry(page, "Farbe ändern").click();
      const dialog = page.getByRole("dialog", { name: "Linienfarbe" });
      ok("Color picker with 12 swatches", (await dialog.getByRole("radio").count()) === 12);
      ok("Tahini (style Offen, light background): yellow marked as weak, dark blue not", (await dialog.locator('[data-color="yellow"]').getAttribute("data-weak")) === "yes" && (await dialog.locator('[data-color="darkblue"]').getAttribute("data-weak")) === "no", await dialog.locator(".color-choice").evaluate((e) => [1, 2, 3, 4].map((n) => getComputedStyle(e).getPropertyValue("--surface-check-" + n)).join(" ") + " | " + [...e.querySelectorAll("[data-color]")].map((b) => b.getAttribute("data-color") + ":" + b.getAttribute("title")).join(", ")));
      await dialog.getByRole("radio", { name: /^Rosa/ }).click();
      ok("Series color saved (API)", await end(async () => (await j(`/api/series/${rid}`)).color === "#ff7a93", 4000));
      ok("Color in the chart and in every chart with this series", await end(async () => (await page.locator(`.chip[data-series="${rid}"] .chip-color`).evaluateAll((l) => l.map((e) => e.getAttribute("data-color")))).every((f) => f === "#ff7a93"), 4000));
      await page.evaluate(() => { document.documentElement.setAttribute("data-theme", "anthrazit"); });
      await chip.click({ button: "right" }); await menuEntry(page, "Farbe ändern").click();
      ok("Anthrazit (style Offen, dark background): dark blue marked as weak but selectable, yellow not", (await dialog.locator('[data-color="darkblue"]').getAttribute("data-weak")) === "yes" && await dialog.locator('[data-color="darkblue"]').isEnabled() && (await dialog.locator('[data-color="yellow"]').getAttribute("data-weak")) === "no", await dialog.locator(".color-choice").evaluate((e) => [1, 2, 3, 4].map((n) => getComputedStyle(e).getPropertyValue("--surface-check-" + n)).join(" ") + " | " + [...e.querySelectorAll("[data-color]")].map((b) => b.getAttribute("data-color") + ":" + b.getAttribute("title")).join(", ")));
      ok("Line color stays the same when the theme changes", (await chip.locator(".chip-color").getAttribute("data-color")) === "#ff7a93");
      await dialog.getByRole("button", { name: "Automatisch" }).click();
      ok("Automatisch resets the series color", await end(async () => (await j(`/api/series/${rid}`)).color === null, 4000));
      await page.evaluate(() => { document.documentElement.setAttribute("data-theme", "tahini"); });
      {   // Metrics: without a selection the first four series, comparison with yesterday, state "seit", selection in the legend menu, order by dragging, persists after reload
        await page.goto(BASIS + "/#/dashboard"); await page.waitForSelector(".metric");
        const ids = () => page.locator(".metric").evaluateAll((l) => l.map((e) => e.getAttribute("data-series")));
        const prev = await ids();
        ok("Metrics: without a selection the first four series", prev.length === 4, prev.join(","));
        ok("Metric with comparison to yesterday (signed difference)", await end(async () => (await page.locator('.metric[data-state="no"] .metric-diff').allInnerTexts()).some((t) => /^[+−]\d/.test(t)), 6000) && /gestern/.test(await page.locator('.metric[data-state="no"] .metric-meta').first().innerText()));
        ok("Metric of a state: no difference, shows seit hh:mm instead", await end(async () => /seit \d\d:\d\d/.test(await page.locator('.metric[data-state="yes"] .metric-meta').first().innerText()), 6000) && (await page.locator('.metric[data-state="yes"] .metric-diff').count()) === 0);
        await page.locator(".chip").first().click({ button: "right" }); await menuEntry(page, "Nicht mehr als Kennzahl").click();
        const to = await end(async () => (await ids()).length === 3, 3000);
        ok("Legend menu: Nicht mehr als Kennzahl", to && !(await ids()).includes(prev[0]), (await ids()).join(","));
        await page.locator(".chip", { hasText: "Feuchte" }).first().click({ button: "right" }); await menuEntry(page, "Als Kennzahl anzeigen").click();
        ok("Legend menu: Als Kennzahl anzeigen (appended at the end)", await end(async () => { const l = await ids(); return l.length === 4 && !prev.includes(l[3]); }, 3000), (await ids()).join(","));
        const order = await ids();
        await page.locator(".metric").last().dragTo(page.locator(".metric").first());
        ok("Order by dragging", await end(async () => (await ids())[0] === order[3], 3000), (await ids()).join(","));
        const drawn = await ids();
        ok("Selection saved in the dashboard (server)", await end(async () => ((await j("/api/dashboards"))[0].layout.metrics ?? []).join(",") === drawn.join(","), 5000));
        await page.reload(); await page.waitForSelector(".metric");
        ok("Metrics keep their order after reload", (await ids()).join(",") === drawn.join(","), (await ids()).join(","));
        const phone = await browser.newContext({ viewport: { width: 375, height: 800 } }), tp = await phone.newPage();
        await tp.goto(BASIS + "/#/dashboard"); await tp.waitForSelector(".metric");
        const columns = await tp.locator(".metrics").evaluate((e) => getComputedStyle(e).gridTemplateColumns.split(" ").length);
        ok("Style Offen on the phone: metrics in two columns, no tile surface", columns === 2 && (await tp.locator(".metric").first().evaluate((e) => getComputedStyle(e).backgroundColor)) === "rgba(0, 0, 0, 0)");
        await phone.close();
      }
      await chip.click({ button: "right" });
    }
    await chip.click({ button: "right" }); await menuEntry(page, "Achse rechts").click();
    ok("Right axis set", (await axes(page, "k2")) === "right");
    await chip.click({ button: "right" }); await menuEntry(page, "Glättung").click();
    await chip.click({ button: "right" });
    ok("Smoothing on (checkmark in the menu)", (await menuEntry(page, "Glättung").innerText()).includes("✓"));
    await page.keyboard.press("Escape");
    ok("Escape closes the menu", (await page.getByRole("menu").count()) === 0);
    await page.locator('[data-tile-id="k3"] .chart').click({ button: "right", position: { x: 80, y: 80 } });
    ok("Chart menu via right click with export, comparison, remove", await menuEntry(page, "Als CSV exportieren").isVisible() && await menuEntry(page, "Diagramm entfernen").isVisible());
    await page.keyboard.press("Escape");
    await chip.click({ button: "right" }); await menuEntry(page, "Aus Diagramm entfernen").click();
    ok("Series removed, chart empty", (await page.locator('[data-tile-id="k2"] .empty').count()) === 1);
    await page.getByRole("button", { name: "Menü Diagramm Temperatur und Leistung" }).click(); await menuEntry(page, "Diagramm entfernen").click();
    ok("Chart removed", (await page.locator('[data-tile-id="k1"]').count()) === 0);
    await ctx.close();
  }

  if (group("(8) several saved dashboards")) {
    const { ctx, page } = await newValue();
    ok("two saved dashboards as tabs", (await page.getByRole("tab").filter({ hasNot: page.locator(".tab-newValue") }).count()) >= 2);
    await page.getByRole("button", { name: "Neues Dashboard" }).click();
    await page.getByRole("dialog").getByLabel("Name").fill("Eigenes Dashboard");
    await page.getByRole("button", { name: "Übernehmen" }).click();
    ok("new dashboard created and selected", await end(() => page.getByRole("tab", { name: "Eigenes Dashboard", selected: true }).isVisible(), 5000));
    ok("new dashboard shows empty state", await end(() => page.getByText("Dieses Dashboard ist leer").isVisible(), 5000));
    ok("new dashboard is in the database", await end(async () => (await j("/api/dashboards")).some((d) => d.name === "Eigenes Dashboard"), 5000));
    await page.getByRole("tab", { name: "Eigenes Dashboard" }).click({ button: "right" });
    await menuEntry(page, "Löschen").click();
    ok("Dashboard deleted via context menu", await end(async () => (await page.getByRole("tab", { name: "Eigenes Dashboard" }).count()) === 0 && !(await j("/api/dashboards")).some((d) => d.name === "Eigenes Dashboard"), 5000));
    await page.getByRole("tab", { name: "Vergleich" }).click();
    await page.reload(); await page.waitForSelector(".app");
    ok("Selection persists after reload", await end(() => page.getByRole("tab", { name: "Vergleich", selected: true }).isVisible(), 5000));
    await sj("POST", "/api/dashboards", { name: "Von woanders", layout: { tiles: [] } });
    await page.evaluate(() => dispatchEvent(new Event("focus")));
    ok("Dashboard from a second window appears on return", await end(() => page.getByRole("tab", { name: "Von woanders" }).isVisible(), 5000));
    await ctx.close();
  }

  if (group("Agents: recording and chart via MCP, direct link opens the dashboard, labeling")) {
    const { ctx, page } = await newValue();
    const mcp = async (name, args) => {
      const r = await fetch(BASIS + "/mcp", { method: "POST", headers: { accept: "application/json, text/event-stream", "content-type": "application/json" },
        body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "tools/call", params: { name, arguments: args } }) });
      const x = await r.json(); return x.result.structuredContent ?? JSON.parse(x.result.content[0].text);
    };
    const purpose = "Helligkeit gegen Temperatur";
    const st = await mcp("start_recording", { agent: "testagent", topic: "source-b/group-4/brightness", purpose, unit: "lx" });
    ok("Agent starts a recording via MCP (labeled)", st.series_id > 0 && st.created_by === "agent/testagent", JSON.stringify(st));
    const temp = (await j("/api/series")).find((r) => r.name === "Temperatur 1");
    const dg = await mcp("create_chart", { agent: "testagent", purpose, title: "Helligkeit und Temperatur", series_list: [st.series_id, temp.id], range: "6h" });
    ok("create_chart returns the link <BASIS_URL>/#/dashboard/<id>", new RegExp(`^https://statistics\\.example:3563/#/dashboard/${dg.dashboard_id}\\?range=6h$`).test(dg.link ?? ""), JSON.stringify(dg));
    ok("Axes by unit: lx left, °C right", dg.axes?.lx === "left" && dg.axes?.["°C"] === "right", JSON.stringify(dg.axes));
    // Open the link in a fresh browser (no browser storage): exactly this dashboard, time range from the link
    const ctx2 = await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: "de-DE", timezoneId: "UTC" });
    const p2 = await ctx2.newPage();
    p2.on("pageerror", (e) => ok("no page errors", false, e.message));
    await p2.goto(BASIS + "/" + dg.link.slice(dg.link.indexOf("#")));
    ok("Link opens exactly this dashboard (tab selected)", await end(() => p2.locator(`[role=tab][data-dashboard="${dg.dashboard_id}"][aria-selected="true"]`).isVisible(), 8000));
    ok("Agent chart with badge “von Agent angelegt” and purpose", await end(async () => (await p2.locator(`[data-tile-id="${dg.tile_id}"] [data-agent="testagent"]`).count()) === 1
      && (await p2.locator(`[data-tile-id="${dg.tile_id}"] .agent-purpose`).innerText()).includes(purpose), 8000));
    ok("Chart shows both series on two axes", await end(async () => (await seriesCount(p2, dg.tile_id)) === "2" && (await axes(p2, dg.tile_id)) === "left,right", 10000));
    ok("Time range selected from the link (6 Std)", await p2.getByRole("radio", { name: "6 Std" }).getAttribute("aria-checked") === "true");
    ok("Note above the dashboard: created by agent", (await p2.locator(`[data-agent-dashboard="testagent"]`).innerText()).includes(purpose));
    await p2.getByRole("tab", { name: "Übersicht" }).click();
    const overview = (await j("/api/dashboards")).find((d) => d.name === "Übersicht").id;
    ok("Switching tabs writes the address (#/dashboard/<id>)", await end(() => p2.evaluate(() => location.hash).then((h) => h.startsWith(`#/dashboard/${overview}`)), 5000));
    await p2.reload(); await p2.waitForSelector(".app");
    ok("Reload keeps the dashboard from the address", await end(() => p2.getByRole("tab", { name: "Übersicht", selected: true }).isVisible(), 5000));
    await p2.evaluate((h) => { location.hash = h; }, `#/dashboard/${dg.dashboard_id}`);
    ok("Link in the open window switches the dashboard", await end(() => p2.locator(`[role=tab][data-dashboard="${dg.dashboard_id}"][aria-selected="true"]`).isVisible(), 5000));
    await p2.evaluate(() => { location.hash = "#/dashboard/999999"; });
    ok("Unknown dashboard id: message instead of error", await end(() => p2.locator(".notice").filter({ hasText: "999999" }).isVisible(), 5000));
    await p2.goto(BASIS + "/#/settings/seriesList"); await p2.waitForSelector(`tr[data-series="${st.series_id}"]`);
    const row = await p2.locator(`tr[data-series="${st.series_id}"]`).innerText();
    ok("Settings, series: “von Agent angelegt” with purpose", row.includes("von Agent angelegt") && row.includes(purpose), row);
    await p2.goto(BASIS + "/#/settings/metadata"); await p2.waitForSelector("#m-title");
    await p2.locator("form.form select").first().selectOption(String(st.series_id));
    ok("Metadata: unit carries “vom Agenten”", await end(async () => (await p2.locator("label.field", { hasText: "Einheit" }).innerText()).includes("vom Agenten"), 5000));
    await p2.locator("label.field", { hasText: "Einheit" }).locator("input").fill("Lux");
    await p2.getByRole("button", { name: "Speichern" }).click();
    ok("The user changes the unit: it then belongs to the user, the agent can no longer set it", await end(async () => {
      const r = await mcp("set_metadata", { agent: "testagent", series_id: st.series_id, unit: "lx" });
      return r.rejected?.unit && (await j(`/api/series/${st.series_id}`)).unit === "Lux";
    }, 8000));
    await ctx2.close();
    await ctx.close();
  }

  if (group("(9) CSV export (timestamps in Berlin time, from the server)")) {
    const { ctx, page } = await newValue();
    await page.getByRole("button", { name: "Menü Diagramm Energie" }).click();
    const [dl] = await Promise.all([page.waitForEvent("download"), menuEntry(page, "Als CSV exportieren").click()]);
    const text = await readFile(await dl.path(), "utf8");
    const z = text.replace(/^﻿/, "").split("\n");
    ok("CSV file with header in Berlin time and values", z[0].startsWith("Zeit (Europe/Berlin);Energie 3 [kWh]") && z.length > 20 && /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2};\d/.test(z[1]), z.slice(0, 2).join(" // "));
    ok("File name from chart title", dl.suggestedFilename() === "chart-Energie.csv", dl.suggestedFilename());
    const r = (await j("/api/series")).find((x) => x.name === "Energie 3");
    const raw = await j(`/api/series/${r.id}/values?limit=3`);
    const ms = Date.parse(raw[0].time), expected = `${berlin(ms, { year: "numeric", month: "2-digit", day: "2-digit" }).split(".").reverse().join("-")} ${berlin(ms, { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false })}`;
    const firstRow = (await fetch(BASIS + `/api/export.csv?seriesList=${r.id}&name=x`).then((x) => x.text())).replace(/^﻿/, "").split("\n")[1];
    ok("CSV timestamps match Berlin time (computed independently)", firstRow.startsWith(expected + ";"), `${firstRow} against ${expected}`);
    await ctx.close();
  }

  if (group("(10) live update via SSE")) {
    const { ctx, page } = await newValue();
    const a = await page.locator("#as-of").innerText();
    await page.waitForTimeout(4500);
    const b = await page.locator("#as-of").innerText();
    ok("Live: status advances by itself", a !== b, `${a} -> ${b}`);
    await page.getByRole("switch", { name: "Live-Aktualisierung" }).click();
    const c = await page.locator("#as-of").innerText(); await page.waitForTimeout(4500);
    ok("Live off: status stays put", c === (await page.locator("#as-of").innerText()));
    ok("Time range switchable (1 Std)", await (async () => { await page.getByRole("radio", { name: "1 Std" }).click(); return (await page.getByRole("radio", { name: "1 Std" }).getAttribute("aria-checked")) === "true"; })());
    const sse = await page.evaluate(() => new Promise((ok) => { const es = new EventSource("/api/live"); es.addEventListener("tick", (e) => { es.close(); ok(JSON.parse(e.data)); }); setTimeout(() => ok(null), 6000); }));
    ok("Stream /api/live delivers broker status and latest values", !!sse && Object.keys(sse.seriesList).length >= 5 && Object.values(sse.brokers).some((x) => x.status === "connected"), JSON.stringify(sse)?.slice(0, 200));
    await ctx.close();
  }

  if (group("(11) settings with submenus, context menus, password field")) {
    const { ctx, page } = await newValue(1440, 900, "settings");
    const sub = (await page.locator(".submenu a").allInnerTexts()).map((t) => t.trim());
    ok("Submenus: Broker, HTTP-Eingang, Home Assistant, Topics und Reihen, Metadaten, Aufbewahrung, System, Darstellung", sub.join(",") === "Broker,HTTP-Eingang,Home Assistant,Topics und Reihen,Metadaten,Aufbewahrung,System,Darstellung", sub.join(","));
    {   // Themes: default Tahini, switching takes effect immediately, persists after reload without flicker (attribute set before the first render)
      ok("Theme default is Tahini", (await page.evaluate(() => document.documentElement.getAttribute("data-theme"))) === "tahini");
      await page.goto(BASIS + "/#/settings/appearance");
      await page.getByRole("radio", { name: /Anthrazit/ }).click();
      ok("Theme Anthrazit takes effect immediately (dark)", await end(async () => (await page.evaluate(() => getComputedStyle(document.body).backgroundColor)) === "rgb(35, 37, 40)", 3000));
      await page.reload();
      ok("Theme persists after reload", (await page.evaluate(() => document.documentElement.getAttribute("data-theme"))) === "anthrazit" && (await page.getByRole("radio", { name: /Anthrazit/ }).getAttribute("aria-checked")) === "true");
      await page.getByRole("radio", { name: /Tahini/ }).click();
      ok("back to Tahini", await end(async () => (await page.evaluate(() => document.documentElement.getAttribute("data-theme"))) === "tahini", 3000));
      {   // Style: open (default, no card surfaces) and glass (transparent cards), takes effect immediately and persists after reload
        const panelColor = () => page.locator(".panel").first().evaluate((e) => getComputedStyle(e).backgroundColor);
        const alpha = (f) => { const m = /rgba\(([^)]+)\)/.exec(f); return m ? +m[1].split(",")[3] : 1; };
        ok("Style default is Offen, cards without surface", (await page.evaluate(() => document.documentElement.getAttribute("data-style"))) === "open" && alpha(await panelColor()) === 0);
        await page.getByRole("radio", { name: /Glas/ }).click();
        ok("Style Glas takes effect immediately (card transparent but not empty)", await end(async () => { const al = alpha(await panelColor()); return al > 0.3 && al < 0.95; }, 3000));
        await page.reload();
        ok("Style persists after reload", (await page.evaluate(() => document.documentElement.getAttribute("data-style"))) === "glass" && (await page.getByRole("radio", { name: /Glas/ }).getAttribute("aria-checked")) === "true");
        await page.getByRole("radio", { name: /Offen/ }).click();
        ok("back to Offen", await end(async () => alpha(await panelColor()) === 0, 3000));
      }
      // Default per installation: set Pomelo as default; a browser without its own choice starts with it, own choice takes precedence
      await page.getByRole("radio", { name: /Pomelo/ }).click();
      await page.getByRole("button", { name: "Als Standard für alle setzen" }).click();
      ok("Default for all saved", await end(async () => (await j("/api/appearance")).defaultValue === "pomelo", 3000));
      await page.getByRole("button", { name: "Eigene Wahl entfernen" }).click();
      ok("own choice removed, default applies", (await page.evaluate(() => localStorage.getItem("metr.theme"))) === null && (await page.evaluate(() => document.documentElement.getAttribute("data-theme"))) === "pomelo");
      {
        const c2 = await browser.newContext({ viewport: { width: 1280, height: 800 } }), p2 = await c2.newPage();
        const raw = await (await fetch(BASIS + "/")).text();
        ok("Start page carries the default already in the HTML (no flicker)", raw.includes('data-theme="pomelo"'), raw.match(/<html[^>]*>/)?.[0]);
        await p2.goto(BASIS + "/#/dashboard");
        ok("new browser without a choice: Pomelo", (await p2.evaluate(() => document.documentElement.getAttribute("data-theme"))) === "pomelo");
        await p2.evaluate(() => localStorage.setItem("metr.theme", "anthrazit")); await p2.reload();
        ok("Browser choice takes precedence over the default", (await p2.evaluate(() => document.documentElement.getAttribute("data-theme"))) === "anthrazit");
        await c2.close();
      }
      await page.getByRole("radio", { name: /Tahini/ }).click();
      await page.getByRole("button", { name: "Als Standard für alle setzen" }).click();
      ok("Default back to Tahini", await end(async () => (await j("/api/appearance")).defaultValue === "tahini", 3000));
      ok("Sidebar shows METR, not MQTT-Statistik", !(await page.locator(".badge-header").innerText()).includes("MQTT-Statistik") && (await page.title()).endsWith("METR"), await page.title());
      ok("METR logo with mirrored last R", (await page.locator("svg.logo").getAttribute("aria-label")) === "METR" && (await page.locator("svg.logo text[transform*=\"scale(-1\"]").textContent()) === "R");
      await page.goto(BASIS + "/#/settings/broker");
    }
    await page.waitForSelector("tr[data-broker]");
    ok("Broker: password only as “gesetzt” or “nicht gesetzt”, no input field", (await page.locator("tbody tr").first().innerText()).includes("gesetzt") && (await page.locator('input[type="password"]').count()) === 0);
    const before = await page.locator("tr[data-broker]").count();
    await page.getByRole("button", { name: "Broker hinzufügen" }).click();
    const d = page.getByRole("dialog");
    const [h, p] = MQTT.split(":");
    await d.getByLabel("Name").fill("Broker 2"); await d.getByLabel("Host").fill(h); await d.getByLabel("Port").fill(p); await d.getByLabel("Benutzer").fill("reader2");
    await d.locator('input[type="password"]').fill("secret-nur-im-test");
    await d.getByRole("button", { name: "Speichern" }).click();
    const row = page.locator("tr[data-broker]", { hasText: "Broker 2" });
    await row.waitFor();
    ok("new broker created", (await page.locator("tr[data-broker]").count()) === before + 1);
    ok("Broker reports “verbunden” within 30 seconds (A)", await end(async () => (await row.locator("[data-status]").getAttribute("data-status")) === "connected", 30000));
    ok("Password not visible anywhere after saving, not even in the API", !(await page.content()).includes("secret-nur-im-test") && (await row.innerText()).includes("gesetzt") && !JSON.stringify(await j("/api/broker")).includes("secret-nur-im-test"));
    await row.click({ button: "right" }); await menuEntry(page, "Bearbeiten").click();
    ok("Edit: password “gesetzt” with button “ändern”, no input field", await page.getByRole("dialog").getByText("gesetzt").isVisible() && (await page.locator('dialog input[type="password"]').count()) === 0);
    await page.getByRole("button", { name: "ändern" }).click();
    ok("“ändern” opens an empty password field", (await page.locator('dialog input[type="password"]').inputValue()) === "");
    await page.getByRole("button", { name: "Abbrechen" }).click();
    // Edit sends only what changed; changing host/port warns about password loss and reports honestly what happened
    const patches = []; page.on("request", (rq) => { if (rq.method() === "PATCH" && /\/api\/broker\/\d+$/.test(rq.url())) patches.push(JSON.parse(rq.postData() || "{}")); });
    const bid2 = (await j("/api/broker")).find((x) => x.name === "Broker 2").id;
    await row.click({ button: "right" }); await menuEntry(page, "Bearbeiten").click();
    await d.getByLabel("Benutzer").fill("reader3");
    ok("User changed, host and port the same: no password warning", (await d.getByText("Passwort neu eingeben").count()) === 0 && (await page.locator('dialog input[type="password"]').count()) === 0);
    await d.getByRole("button", { name: "Speichern" }).click();
    await end(async () => patches.length === 1, 5000);
    ok("PATCH contains only the changed field (no host, no port, no password)", JSON.stringify(Object.keys(patches[0] ?? {})) === '["username"]', JSON.stringify(patches[0]));
    ok("Message without password loss, password stays set", await end(async () => (await page.locator(".notice", { hasText: "Broker gespeichert." }).count()) >= 1 && (await page.locator(".notice", { hasText: "verworfen" }).count()) === 0 && (await j(`/api/broker/${bid2}`)).password_set === true, 5000));
    await row.click({ button: "right" }); await menuEntry(page, "Bearbeiten").click();
    await d.getByLabel("Port").fill("1999");
    ok("Port changed with password set: password field and note appear", await end(async () => (await page.locator('dialog input[type="password"]').count()) === 1 && (await d.getByText("Host oder Port geändert: Passwort neu eingeben, sonst wird es gelöscht.").isVisible()), 3000));
    await d.getByRole("button", { name: "Speichern" }).click();
    await end(async () => patches.length === 2, 5000);
    ok("PATCH contains only the port (no host, no name, no password)", JSON.stringify(Object.keys(patches[1] ?? {})) === '["port"]', JSON.stringify(patches[1]));
    ok("Message states honestly that the password was discarded", await end(async () => (await page.locator(".notice", { hasText: "Passwort wurde verworfen" }).count()) === 1, 5000));
    ok("Server actually discarded the password", (await j(`/api/broker/${bid2}`)).password_set === false);
    await row.click({ button: "right" }); await menuEntry(page, "Bearbeiten").click();
    await d.getByLabel("Port").fill(p);
    ok("Without a password set, no password note when the port changes", (await d.getByText("Passwort neu eingeben").count()) === 0);
    await d.getByRole("button", { name: "Speichern" }).click();
    await end(async () => patches.length === 3, 5000);
    ok("After switching back without a password it stays unset, message without “verworfen”", JSON.stringify(Object.keys(patches[2] ?? {})) === '["port"]' && (await end(async () => (await page.locator(".notice", { hasText: "Broker gespeichert." }).count()) >= 1, 4000)));
    await row.click({ button: "right" }); await menuEntry(page, "Verbindung trennen").click();
    ok("Context menu on the broker: disconnect sets “inaktiv”", await end(async () => (await row.locator("[data-status]").getAttribute("data-status")) === "inactive", 8000));
    await row.click({ button: "right" }); await menuEntry(page, "Entfernen").click();
    ok("Remove warns that the broker's values are deleted", (await page.getByRole("dialog").innerText()).includes("gespeicherten Werte"));
    await page.getByRole("dialog").getByRole("button", { name: "Entfernen" }).click();
    ok("Broker removed via context menu (with confirmation)", await end(async () => (await page.locator("tr[data-broker]").count()) === before, 8000));
    // Series
    await page.getByRole("link", { name: "Topics und Reihen" }).click(); await page.waitForSelector("#r-title");
    ok("Topics und Reihen: table with series", await end(async () => (await page.locator("tr[data-series]").count()) === 5, 5000));
    const rz = page.locator("tr[data-series]", { hasText: "Temperatur 1" }); await rz.click({ button: "right" });
    ok("Context menu on series: metadata, pause, stop", await menuEntry(page, "Metadaten bearbeiten").isVisible() && await menuEntry(page, "Aufzeichnung pausieren").isVisible() && await menuEntry(page, "Aufzeichnung beenden").isVisible());
    await menuEntry(page, "Aufzeichnung pausieren").click();
    ok("Series paused (in the database and in the display)", await end(async () => (await rz.innerText()).includes("pausiert") && (await j("/api/series")).find((x) => x.name === "Temperatur 1").paused, 5000));
    // Metadata
    await rz.click({ button: "right" }); await menuEntry(page, "Metadaten bearbeiten").click();
    ok("Metadata: context menu leads to the series", page.url().endsWith("settings/metadata") && (await page.getByLabel("Alias", { exact: true }).inputValue()) === "Temperatur 1");
    await page.getByLabel("Einheit").fill("K"); await page.getByLabel("Tags, durch Komma getrennt").fill("a, b"); await page.getByLabel("Raum oder Gewerk").fill("Raum 9");
    await page.getByRole("radio", { name: "Zähler" }).click();
    await page.getByRole("button", { name: "Speichern" }).click();
    const meta = await end(async () => { const r = (await j("/api/series")).find((x) => x.topic === "source-a/group-1/temperature"); return r.unit === "K" && r.kind === "counter" && r.room === "Raum 9" && r.tags.join() === "a,b" ? r : false; }, 5000);
    ok("Metadata saved (name, unit, room, tags, type) and arrived on the server", !!meta && await end(async () => (await page.locator(".notice", { hasText: "Metadaten gespeichert" }).count()) === 1 && (await page.getByRole("button", { name: "Speichern" }).isDisabled()), 4000));
    // Retention
    await page.getByRole("link", { name: "Aufbewahrung" }).click(); await page.waitForSelector("#a-title");
    await end(async () => (await page.locator(".settings-content").innerText()).includes("Datenbankgröße"), 5000);
    const retention = await page.locator(".settings-content").innerText();
    ok("Retention: raw values 90 Tage, metrics unbegrenzt, Datenbankgröße", retention.includes("90 Tage") && retention.includes("unbegrenzt") && /Datenbankgröße\s*\d+,\d+ (MB|GB)/.test(retention), retention.slice(0, 300));
    // System, broker gone and back (F: visibly “getrennt”)
    await page.getByRole("link", { name: "System" }).click(); await page.waitForSelector("#s-title");
    await end(async () => (await page.locator(".settings-content").innerText()).includes("vorhanden"), 5000);
    const sys = await page.locator(".settings-content").innerText();
    ok("System: collector status, key present, events", sys.includes("läuft") && sys.includes("vorhanden") && (await page.locator(".events li").count()) >= 2, sys.slice(0, 300));
    ok("System: events with time in Berlin time", /\d{2}\.\d{2}\.\d{4} \d{2}:\d{2}:\d{2}/.test(await page.locator(".events li").first().innerText()));
    if (STACK) {
      await page.getByRole("link", { name: "Broker" }).click(); await page.waitForSelector("tr[data-broker]");
      const one = page.locator("tr[data-broker]").first();
      execFileSync("bash", [STACK, "stop", "mosquitto"]);
      ok("Broker unreachable: UI shows “getrennt” (F)", await end(async () => (await one.locator("[data-status]").getAttribute("data-status")) === "disconnected", 30000));
      execFileSync("bash", [STACK, "start", "mosquitto"]);
      ok("Broker back: collector reconnects by itself, status “verbunden” (F)", await end(async () => (await one.locator("[data-status]").getAttribute("data-status")) === "connected", 40000));
      await page.getByRole("link", { name: "System" }).click(); await page.waitForSelector("#e-title");
      await page.getByRole("radio", { name: "Warnungen" }).click();
      ok("System: events filterable, “getrennt” appears as a warning", await end(async () => (await page.locator(".events li").count()) >= 1 && (await page.locator('.events li[data-level="info"]').count()) === 0, 8000));
    } else ok("Broker outage (F) NOT CHECKED without --stack", false, "--stack missing");
    await ctx.close();
  }

  if (group("Topics: live tree, time in Berlin time, selection, pattern, context menu")) {
    const { ctx, page } = await newValue(1440, 900, "topics");
    await page.waitForSelector('[data-topic="source-b/group-4/brightness"]');
    const row = await page.locator('[data-topic="source-b/group-4/brightness"]').innerText();
    ok("Tree shows latest value and time (hh:mm:ss, Berlin time)", /\d{2}:\d{2}:\d{2}/.test(row) && Math.abs(+row.match(/(\d{2}):(\d{2}):\d{2}/)[1] * 60 + +row.match(/(\d{2}):(\d{2}):\d{2}/)[2] - berlinHM(Date.now())) <= 2, row);
    ok("JSON message split into individually selectable fields", (await page.locator('[data-field="humidity"]').count()) === 1 && (await page.locator('[data-field="pressure"]').count()) === 1);
    ok("plain text is not recordable", (await page.locator('[data-topic="source-a/group-3/notice"] [role="switch"]').count()) === 0);
    ok("Text field in the JSON is display only", (await page.locator('[data-field="mode"] [role="switch"]').count()) === 0);
    const status = (await j("/api/series")).find((r) => r.topic === "source-a/group-3/status");
    await sj("PATCH", `/api/selection/${status.selection_id}`, { active: false });
    await page.reload(); await page.waitForSelector('[data-topic="source-a/group-3/status"]');
    const swStatus = page.getByRole("switch", { name: "Aufzeichnen source-a/group-3/status" });
    ok("paused series shows the switch off", await end(async () => (await swStatus.getAttribute("aria-checked")) === "false", 8000));
    await swStatus.click();
    ok("Clicking the switch resumes the paused recording (does not end it)", await end(async () => (await swStatus.getAttribute("aria-checked")) === "true" && (await j("/api/series")).find((r) => r.id === status.id).paused === false, 8000));
    const sw = page.getByRole("switch", { name: "Aufzeichnen source-b/group-4/brightness" });
    ok("Selection off at start", (await sw.getAttribute("aria-checked")) === "false");
    await sw.click();
    ok("Single topic selected for recording (series created on the server)", await end(async () => (await sw.getAttribute("aria-checked")) === "true" && (await j("/api/series")).some((r) => r.topic === "source-b/group-4/brightness"), 8000));
    await page.getByLabel("Muster", { exact: true }).fill("source-b/group-4/#");
    ok("Pattern with # shows matches", (await page.getByTestId("pattern-hit").innerText()).includes("2 Topics passen"));
    await page.getByLabel("Muster", { exact: true }).fill("source-b/+/voltage");
    ok("Pattern with + matches exactly one level", (await page.getByTestId("pattern-hit").innerText()).includes("1 Topics passen"));
    await page.getByLabel("Muster", { exact: true }).fill("a/#/b");
    ok("invalid pattern is explained", (await page.getByTestId("pattern-hit").innerText()).includes("Ungültiges Muster"));
    await page.getByLabel("Muster", { exact: true }).fill("source-b/+/voltage");
    await page.getByRole("button", { name: "Muster aufzeichnen" }).click();
    ok("Pattern recorded and saved", await end(async () => (await page.locator(".pattern-items li", { hasText: "source-b/+/voltage" }).count()) === 1 && (await page.getByRole("switch", { name: "Aufzeichnen source-b/group-2/voltage" }).getAttribute("aria-checked")) === "true" && (await j("/api/selection")).some((a) => a.pattern === "source-b/+/voltage"), 8000));
    await page.locator('[data-topic="source-a/group-1/temperature"]').click({ button: "right" });
    ok("Context menu on topic: stop recording, metadata, pattern, copy", await menuEntry(page, "Aufzeichnung beenden").isVisible() && await menuEntry(page, "Metadaten bearbeiten").isVisible() && await menuEntry(page, "Als Muster übernehmen").isVisible() && await menuEntry(page, "Topic kopieren").isVisible());
    await menuEntry(page, "Als Muster übernehmen").click();
    ok("“Als Muster übernehmen” fills the pattern field", (await page.getByLabel("Muster", { exact: true }).inputValue()) === "source-a/group-1/temperature");
    await page.getByLabel("Topics filtern").fill("brightness");
    ok("Filter reduces the tree", (await page.locator(".tree-row[data-leaf='yes']").count()) === 1);
    await page.getByLabel("Topics filtern").fill("");
    // live: value changes, new topic appears without reload
    const valueA = await page.locator('[data-topic="source-a/group-1/temperature"] .tree-value').innerText();
    ok("Live tree: latest value changes by itself", await end(async () => (await page.locator('[data-topic="source-a/group-1/temperature"] .tree-value').innerText()) !== valueA, 15000), valueA);
    const newTopic = `source-c/newValue/value-${Date.now() % 100000}`;
    await send(MQTT, newTopic, "42");
    ok("Live tree: new topic appears without reload", await end(() => page.locator(`[data-topic="${newTopic}"]`).count().then((n) => n === 1), 15000), newTopic);
    await ctx.close();
  }

  if (group("Topics: search, quick filters, source, hit count, reset, persistence across page changes, record all visible")) {
    const { ctx, page } = await newValue(1440, 900, "topics");
    await page.waitForSelector('[data-topic="source-c/18/total"]');
    const brokerId = (await j("/api/broker"))[0].id;
    const treeApi = async () => (await j(`/api/broker/${brokerId}/tree`)).topics;
    const numberText = () => page.getByTestId("filter-number").innerText();
    const leaves = () => page.locator(".tree-row[data-leaf='yes']:not([data-field])");
    const total = (await treeApi()).length;
    ok("Hit count without filter: “n von n”", await end(async () => { const m = (await numberText()).match(/^(\d+) von (\d+)$/); return m && m[1] === m[2] && +m[2] >= total; }, 8000), await numberText());
    const search = page.getByLabel("Topics filtern");
    await search.fill("TEMPERATURE  Group-1");
    ok("Search: several words, case-insensitive, hit count “1 von n”", await end(async () => /^1 von \d+$/.test(await numberText()), 5000) && (await leaves().count()) === 1 && (await page.locator('[data-topic="source-a/group-1/temperature"]').count()) === 1, await numberText());
    ok("Search: matches are expanded, the rest is hidden", await page.locator('[data-topic="source-b/group-2/power"]').count() === 0 && await page.locator('[data-topic="source-a/group-1/temperature"]').isVisible());
    await search.fill("temperature zzz-gibt-es-nicht");
    ok("Search without matches: “0 von n” and a note", await end(async () => /^0 von/.test(await numberText()) && (await page.locator(".tree-empty").count()) === 1, 5000));
    await page.getByRole("button", { name: "Filter zurücksetzen" }).click();
    ok("Reset clears the search field and shows everything again", await search.inputValue() === "" && await end(async () => { const m = (await numberText()).match(/^(\d+) von (\d+)$/); return m && m[1] === m[2]; }, 5000));
    ok("Reset is disabled without a filter", await page.getByRole("button", { name: "Filter zurücksetzen" }).isDisabled());

    const chip = (n) => page.getByRole("button", { name: n, exact: true });
    await chip("Nur Zahlen und Zustände").click();
    ok("“Nur Zahlen und Zustände” hides plain text", await end(async () => (await page.locator('[data-topic="source-a/group-3/notice"]').count()) === 0 && (await page.locator('[data-topic="source-b/group-4/brightness"]').count()) === 1, 5000) && (await chip("Nur Zahlen und Zustände").getAttribute("aria-pressed")) === "true");
    await page.getByRole("button", { name: "Filter zurücksetzen" }).click();
    await chip("Nur aufgezeichnete").click();
    const recordedStates = async () => leaves().evaluateAll((els) => els.map((e) => e.getAttribute("data-recorded")));
    ok("“Nur aufgezeichnete” shows only recorded topics (incl. temperature)", await end(async () => { const s = await recordedStates(); return s.length >= 3 && s.every((x) => x === "yes"); }, 6000) && await page.locator('[data-topic="source-a/group-1/temperature"]').count() === 1);
    await chip("Nur nicht aufgezeichnete").click();
    ok("“Nur nicht aufgezeichnete” replaces the other label and shows only unrecorded topics", await end(async () => { const s = await recordedStates(); return s.length >= 3 && s.every((x) => x === "no"); }, 6000) && (await chip("Nur aufgezeichnete").getAttribute("aria-pressed")) === "false" && await page.locator('[data-topic="source-a/group-1/temperature"]').count() === 0);
    await page.getByRole("button", { name: "Filter zurücksetzen" }).click();

    // “Aktiv in den letzten …”: one topic gets an old timestamp through an intercepted response
    await page.route(/\/api\/broker\/\d+\/tree/, async (route) => {
      const r = await route.fetch(); const d = await r.json();
      for (const t of d.topics) if (t.topic === "source-b/group-4/toggle") t.time = new Date(Date.now() - 3 * 3600e3).toISOString();
      await route.fulfill({ response: r, json: d });
    });
    await page.reload(); await page.waitForSelector('[data-topic="source-b/group-4/toggle"]');
    await chip("5 min").click();
    ok("“Aktiv in den letzten 5 min” hides the topic that has been silent for 3 h", await end(async () => (await page.locator('[data-topic="source-b/group-4/toggle"]').count()) === 0 && (await page.locator('[data-topic="source-b/group-4/brightness"]').count()) === 1, 6000));
    await chip("24 h").click();
    ok("The time steps are individually selectable: at 24 h the topic is back", await end(async () => (await page.locator('[data-topic="source-b/group-4/toggle"]').count()) === 1, 6000) && (await chip("5 min").getAttribute("aria-pressed")) === "false");
    await page.getByRole("button", { name: "Filter zurücksetzen" }).click();

    // Source
    await page.getByLabel("Quelle (erste Ebene)").selectOption("source-c");
    ok("Source: only the selected first level remains", await end(async () => (await page.locator('[data-topic^="source-c/"]').count()) >= 4 && (await page.locator('[data-topic^="source-a/"]').count()) === 0, 6000));
    await page.getByRole("button", { name: "Filter zurücksetzen" }).click();
    await page.locator('.tree-row[data-leaf="no"]', { has: page.locator('.tree-text[title="source-b"]') }).click({ button: "right" });
    await menuEntry(page, "Nur diese Quelle zeigen").click();
    ok("Context menu on the branch: “Nur diese Quelle zeigen” sets the source", await end(async () => (await page.getByLabel("Quelle (erste Ebene)").inputValue()) === "source-b" && (await page.locator('[data-topic^="source-a/"]').count()) === 0, 5000));
    await page.getByRole("button", { name: "Filter zurücksetzen" }).click();

    // Topic context menu stays, even with a filter
    await search.fill("temperature");
    await page.locator('[data-topic="source-a/group-1/temperature"]').click({ button: "right" });
    ok("Context menu on topic stays with an active filter", await menuEntry(page, "Topic kopieren").isVisible());
    await page.keyboard.press("Escape");

    // Persistence across page changes and page reload
    await chip("Nur Zahlen und Zustände").click();
    await page.getByLabel("Quelle (erste Ebene)").selectOption("source-a");
    await page.getByRole("link", { name: "Einstellungen", exact: true }).click(); await page.waitForSelector(".app-main h1");
    await page.getByRole("link", { name: "Topics", exact: true }).click(); await page.waitForSelector('[data-testid="filter-number"]');
    ok("Filters persist across page changes", await search.inputValue() === "temperature" && (await chip("Nur Zahlen und Zustände").getAttribute("aria-pressed")) === "true" && (await page.getByLabel("Quelle (erste Ebene)").inputValue()) === "source-a");
    await page.reload(); await page.waitForSelector('[data-testid="filter-number"]');
    ok("Filters persist in the session even after reload", await search.inputValue() === "temperature" && (await page.getByLabel("Quelle (erste Ebene)").inputValue()) === "source-a");
    await page.getByRole("button", { name: "Filter zurücksetzen" }).click();
    ok("Reset clears all filters (text, labels, source)", await search.inputValue() === "" && (await chip("Nur Zahlen und Zustände").getAttribute("aria-pressed")) === "false" && (await page.getByLabel("Quelle (erste Ebene)").inputValue()) === "");

    // Record all visible
    const all = page.getByRole("button", { name: "Alle sichtbaren aufzeichnen", exact: true });
    ok("“Alle sichtbaren aufzeichnen” is not possible without a filter", await all.isDisabled());
    await search.fill("source-c");
    const newExpected = (await treeApi()).filter((t) => t.topic.startsWith("source-c/") && (t.type === "number" || t.type === "state")).length;
    const before = (await j("/api/series")).length;
    await all.click();
    const text = await page.getByTestId("rec-dialog-text").innerText();
    ok("Confirmation dialog states the number of new series", text.includes(`${newExpected} neue Reihen`) && newExpected >= 4, text + " expected " + newExpected);
    await page.getByRole("button", { name: "Abbrechen" }).click();
    ok("Cancel creates nothing", (await j("/api/series")).length === before);
    await all.click();
    await page.getByRole("button", { name: `${newExpected} Reihen anlegen` }).click();
    ok("Confirming creates exactly these series", await end(async () => (await j("/api/series")).length === before + newExpected, 20000), `${(await j("/api/series")).length} instead of ${before + newExpected}`);
    ok("Afterwards all visible topics are recorded (switch on)", await end(async () => (await page.getByRole("switch", { name: "Aufzeichnen source-c/18/total" }).getAttribute("aria-checked")) === "true", 8000));
    // more than 200: many made-up topics through an intercepted response
    await page.route(/\/api\/broker\/\d+\/tree/, async (route) => {
      const r = await route.fetch(); const d = await r.json();
      for (let i = 0; i < 230; i++) d.topics.push({ topic: `mass/${i}/value`, value: String(i), time: new Date().toISOString(), type: "number", fields: null, count: 1 });
      await route.fulfill({ response: r, json: d });
    });
    await page.reload(); await page.waitForSelector('[data-testid="filter-number"]');
    await search.fill("mass");
    await end(async () => /^230 von/.test(await numberText()), 8000);
    await all.click();
    ok("More than 200 series: note, confirm disabled", await page.getByRole("alert").isVisible() && await page.getByRole("button", { name: "230 Reihen anlegen" }).isDisabled());
    await page.getByRole("button", { name: "Abbrechen" }).click();
    await ctx.close();
  }

  for (const width of [375, 390]) {
    if (!group(`Topics on the phone (${width} px): list, compact rows, natural sort order, collapsed levels`)) continue;
    const { ctx, page } = await newValue(width, 844, "topics");
    await page.waitForSelector(".items-group, .tree-row-group");
    const w = () => page.evaluate(() => [document.documentElement.scrollWidth, innerWidth]);
    ok(`${width} px: search field and filter visible at the top, no overflow`, await page.getByLabel("Topics filtern").isVisible() && (await w())[0] <= (await w())[1]);
    ok(`${width} px: only the first level by default (branches collapsed, no leaf rows in the branches)`, (await page.locator(".tree-row-group").count()) >= 3 && (await page.locator(".items-group .tree-row-items").count()) === 0);
    await page.locator(".group-header", { hasText: "source-c" }).click();
    await page.waitForSelector('.tree-row-items[data-topic="source-c/18/total"]');
    const order = await page.locator('.tree-row-items[data-topic^="source-c/"]:not([data-field])').evaluateAll((e) => e.map((x) => x.getAttribute("data-topic")));
    const num = order.filter((t) => /^source-c\/\d+\/total$/.test(t)).map((t) => +t.split("/")[1]);
    ok(`${width} px: natural sort order (2 before 18 before 19 before 20)`, num.length >= 4 && num.every((v, i) => i === 0 || num[i - 1] < v), num.join(","));
    const breadcrumb = await page.locator('.tree-row-items[data-topic="source-c/18/total"] .breadcrumb').innerText();
    ok(`${width} px: level “18” with a single child is collapsed to “18/total”, path as breadcrumbs`, breadcrumb.replace(/\s/g, "") === "…/18/total", breadcrumb);
    ok(`${width} px: full path in the tooltip`, (await page.locator('.tree-row-items[data-topic="source-c/18/total"] .breadcrumb').getAttribute("title")) === "source-c/18/total");
    await page.locator('.tree-row-items[data-topic="source-c/18/total"] .breadcrumb').click();
    ok(`${width} px: tapping shows the full path`, (await page.locator('.tree-row-items[data-topic="source-c/18/total"] .breadcrumb').innerText()).trim() === "18/total" || (await page.locator('.tree-row-items[data-topic="source-c/18/total"] .breadcrumb').getAttribute("data-full")) === "yes");
    await page.locator('.tree-row-items[data-topic="source-c/18/total"] .breadcrumb').click();
    const table_rows = await page.locator(".tree-row-items").all();
    let maxH = 0, bad = "";
    for (const z of table_rows) {
      const b = await z.boundingBox(); if (!b) continue; maxH = Math.max(maxH, b.height);
      const sw = z.locator(".toggle, .badge").first(), menu = z.locator('button[aria-label^="Menü"]'), value = z.locator(".tree-value"), zt = z.locator(".tree-time"), kr = z.locator(".breadcrumb");
      const [bs, bm, bw, bz, bk] = await Promise.all([sw.boundingBox(), menu.boundingBox(), value.boundingBox(), zt.boundingBox(), kr.boundingBox()]);
      if (!bs || !bm || !bw || !bz || !bk) { bad = "Part missing"; break; }
      if (Math.abs(bw.y - bz.y) > 4) bad = `Value and time not on one line (${bw.y} / ${bz.y})`;
      else if (bz.y < bk.y + 20) bad = "Time below the name instead of on the line underneath";
      else if (Math.abs((bs.y + bs.height / 2) - (bm.y + bm.height / 2)) > 6) bad = "Switch and menu not on one line";
      else if (b.x + b.width - (bz.x + bz.width) > 16) bad = "Time not right-aligned";
      else if (!/^\d{2}:\d{2}:\d{2}$/.test((await zt.innerText()).trim())) bad = "Time not HH:MM:SS";
      else if (bm.width < 44 || bm.height < 44) bad = "Menu under 44 px";
      if (bad) break;
    }
    ok(`${width} px: every leaf row at most 68 px high (largest ${Math.round(maxH)} px)`, table_rows.length >= 4 && maxH <= 68, String(maxH));
    ok(`${width} px: value and time on one line below the path, time on the right, switch and menu on one line, tap targets at least 44 px`, bad === "", bad);
    const sw1 = await page.getByRole("switch", { name: "Aufzeichnen source-c/18/total" }).boundingBox();
    ok(`${width} px: switch with tap target of at least 44 px`, sw1.width >= 44 && sw1.height >= 44, JSON.stringify(sw1));
    await page.getByLabel("Topics filtern").fill("total");
    await page.waitForSelector('.tree-row-items[data-topic="source-c/2/total"]');
    ok(`${width} px: with a filter the matches are open, count visible`, /^\d+ von \d+$/.test(await page.getByTestId("filter-number").innerText()) && (await page.locator(".tree-row-items").count()) >= 4);
    await page.mouse.wheel(0, 400); await page.waitForTimeout(200);
    const top = await page.getByLabel("Topics filtern").boundingBox();
    ok(`${width} px: search field stays visible at the top while scrolling`, top.y >= 0 && top.y < 80, JSON.stringify(top));
    ok(`${width} px: no horizontal overflow with filter`, (await w())[0] <= (await w())[1]);
    await ctx.close();
  }

  if (group("Phone 375 px: no horizontal overflow, menu at the bottom")) {
    const { ctx, page } = await newValue(375, 812);
    for (const h of ["dashboard", "topics", "settings/broker", "settings/seriesList", "settings/metadata", "settings/retention", "settings/system"]) {
      await page.goto(BASIS + "/#/" + h); await page.waitForSelector(".app-main h1"); await page.waitForTimeout(600);
      const w = await page.evaluate(() => [document.documentElement.scrollWidth, innerWidth]);
      ok(`375 px ${h}: no overflow`, w[0] <= w[1], w.join(">"));
    }
    const nav = await page.locator(".sidebar").boundingBox();
    ok("Menu as a bar at the bottom", nav.y > 600 && nav.width >= 370);
    await ctx.close();
  }

  if (group("HTTP input: create source, key shown once, copyable example, latest inputs, names in the tree")) {
    const { ctx, page } = await newValue(1440, 900, "settings/ingest");
    for (const q of await j("/api/broker")) if (q.type === "http") await j(`/api/broker/${q.id}`, { method: "DELETE" });
    await page.reload(); await page.waitForSelector(".app");
    ok("empty page with a note", await end(async () => (await page.getByText("Noch keine HTTP-Quelle").count()) === 1, 5000));
    await page.getByRole("button", { name: "Quelle hinzufügen" }).click();
    const d = page.getByRole("dialog");
    ok("Sender is required: saving only with an address", await d.getByRole("button", { name: "Speichern" }).isDisabled());
    await d.getByLabel("Name", { exact: true }).fill("Steuerung 1"); await d.getByLabel("Erlaubte Absender").fill("127.0.0.1");
    ok("New names: default is candidate (switch off)", (await d.getByRole("switch").getAttribute("aria-checked")) === "false");
    await d.getByRole("button", { name: "Speichern" }).click();
    const keyCode = page.locator('dialog code[data-copy="Schlüssel"]');
    await keyCode.waitFor();
    const s = (await keyCode.innerText()).trim();
    ok("Key is shown after creation (at least 32 characters)", s.length >= 32, s.length);
    const command = await page.locator('dialog code[data-copy="Befehl bei EIN (GET)"]').innerText();
    ok("ready-made command for the virtual output with key and <v>", command.includes(`/ingest/${s}/`) && command.includes("value=<v>"), command);
    ok("Copy buttons for key, address and commands", (await page.locator("dialog .copy-row button").count()) >= 5);
    await page.getByRole("button", { name: "Notiert, schließen" }).click();
    ok("Key afterwards neither in the page nor in the API", !(await page.content()).includes(s) && !JSON.stringify(await j("/api/broker")).includes(s));
    ok("Example without key stays visible (placeholder)", (await page.locator('code[data-copy="Befehl bei EIN (GET)"]').innerText()).includes("<key>"));
    const row = page.locator("tr[data-source]", { hasText: "Steuerung 1" });
    ok("Source in the table: ready, candidate, limit", await end(async () => (await row.locator("[data-status]").getAttribute("data-status")) === "ready") && (await row.innerText()).includes("als Kandidat") && (await row.innerText()).includes("600/min"));
    const r1 = await fetch(`${BASIS}/ingest/${s}/group-9/value?value=21,5`);
    ok("GET with decimal comma: 202 candidate", r1.status === 202 && (await r1.text()) === "OK candidate");
    const r0 = await fetch(`${BASIS}/ingest/${s.slice(0, -2)}xx/group-9/value?value=1`);
    ok("wrong key: 401", r0.status === 401);
    ok("latest inputs show the candidate", await end(async () => (await page.locator('.ingests li[data-result="candidate"]', { hasText: "group-9/value = 21,5" }).count()) === 1, 8000));
    await row.click({ button: "right" }); await menuEntry(page, "Namen im Topic-Baum zeigen").click();
    await page.waitForSelector(".app-main h1");
    ok("Topic tree of the HTTP source shows the sent name", await end(async () => (await page.getByText("HTTP-Eingang bereit").count()) === 1 && (await page.getByRole("switch", { name: "Aufzeichnen group-9/value" }).count()) === 1, 10000));
    await page.getByRole("switch", { name: "Aufzeichnen group-9/value" }).click();
    ok("Selection in the tree creates the series", await end(async () => (await j("/api/series")).some((r) => r.topic === "group-9/value"), 5000));
    const r2 = await fetch(`${BASIS}/ingest/${s}/group-9/value`, { method: "POST", body: "22.5°", headers: { "content-type": "text/xml" } });
    const series = (await j("/api/series")).find((r) => r.topic === "group-9/value");
    const w = await j(`/api/series/${series.id}/values`);
    ok("POST with unit in the value is recorded", r2.status === 200 && w.length === 1 && w[0].value === 22.5 && series.unit === "°C", JSON.stringify([r2.status, w, series.unit]));
    await page.goto(BASIS + "/#/settings/ingest"); await row.waitFor();
    await row.click({ button: "right" }); await menuEntry(page, "Schlüssel erneuern").click();
    await page.getByRole("dialog").getByRole("button", { name: "Erneuern" }).click();
    await keyCode.waitFor();
    const s2 = (await keyCode.innerText()).trim();
    ok("Renewing the key shows a new one; the old one no longer works", s2 !== s && (await fetch(`${BASIS}/ingest/${s}/group-9/value?value=1`)).status === 401 && (await fetch(`${BASIS}/ingest/${s2}/group-9/value?value=1`)).status === 200);
    await page.getByRole("button", { name: "Notiert, schließen" }).click();
    await page.setViewportSize({ width: 375, height: 800 }); await page.waitForTimeout(400);
    const width = await page.evaluate(() => [document.documentElement.scrollWidth, innerWidth]);
    ok("375 px settings/ingest: no overflow", width[0] <= width[1], width.join(">"));
    for (const q of await j("/api/broker")) if (q.type === "http") await j(`/api/broker/${q.id}`, { method: "DELETE" });
    await ctx.close();
  }

  if (group("Alias: legend, tooltip, topics page (desktop and phone), Esc, reload")) {
    const IMAGES = arg("--images");
    const A1 = "source-a/group-1/temperature";
    const { ctx, page } = await newValue();
    const series = async (topic, field = "") => (await j("/api/series")).find((r) => r.topic === topic && r.field === field);
    const r1 = await series(A1), r2 = await series("source-b/group-2/power");
    await sj("PATCH", `/api/series/${r1.id}`, { name: A1 });          // default name: no alias set
    await page.reload(); await page.waitForSelector('[data-tile-id="k1"] .chip');
    const chip = page.locator(`[data-tile-id="k1"] .chip[data-series="${r1.id}"]`);
    ok("without alias: legend shows the short default (last level), not the full path", (await chip.innerText()).trim() === "temperature (°C)", await chip.innerText());
    ok("without alias: full topic path in the legend tooltip", (await chip.getAttribute("title")) === A1);
    // (a) Legend: context menu, Esc cancels, Enter saves
    await chip.click({ button: "right" });
    ok("Series menu has “Alias ändern”", await menuEntry(page, "Alias ändern").isVisible());
    await menuEntry(page, "Alias ändern").click();
    const dialog = page.getByRole("dialog", { name: "Alias ändern" });
    ok("Alias dialog with input field and topic path", await dialog.getByLabel("Alias").isVisible() && (await dialog.innerText()).includes(A1));
    await dialog.getByLabel("Alias").fill("Wird nicht gespeichert"); await page.keyboard.press("Escape");
    ok("Esc cancels: dialog closed, name unchanged", await end(async () => (await page.getByRole("dialog").count()) === 0, 3000) && (await series(A1)).name === A1 && (await chip.innerText()).trim() === "temperature (°C)");
    await chip.click({ button: "right" }); await menuEntry(page, "Alias ändern").click();
    await dialog.getByLabel("Alias").fill("Vorlauf Heizkreis"); await page.keyboard.press("Enter");
    ok("Enter saves: legend shows the alias", await end(async () => (await chip.innerText()).trim() === "Vorlauf Heizkreis (°C)", 5000), await chip.innerText());
    ok("Alias is in the API via PATCH (field name)", (await series(A1)).name === "Vorlauf Heizkreis");
    await page.reload(); await page.waitForSelector('[data-tile-id="k1"] .chip');
    ok("Alias persists after reload", (await chip.innerText()).trim() === "Vorlauf Heizkreis (°C)");
    await sj("PATCH", `/api/series/${r2.id}`, { name: "Kessel Leistung" });
    await page.reload(); await page.waitForSelector('[data-tile-id="k1"] .chip'); await page.waitForTimeout(1200);
    // Tooltip in the chart: alias, value with unit, time, topic path in small type
    const chartEl = page.locator('[data-tile-id="k1"] .chart'), box = await chartEl.boundingBox();
    await page.mouse.move(box.x + box.width * 0.6, box.y + box.height * 0.4); await page.mouse.move(box.x + box.width * 0.62, box.y + box.height * 0.42);
    const tip = await end(async () => { const t = await chartEl.innerText(); return t.includes("Vorlauf Heizkreis") ? t : false; }, 6000);
    ok("Tooltip: series alias", !!tip, String(tip));
    ok("Tooltip: value with unit (°C)", /\d,\d\s°C/.test(tip || ""), String(tip));
    ok("Tooltip: time with date and clock time", /\d{2}\.\d{2}\.\d{4} \d{2}:\d{2}:\d{2}/.test(tip || ""), String(tip));
    ok("Tooltip: topic path in small type below", (tip || "").includes(A1));
    if (IMAGES) await page.locator('[data-tile-id="k1"]').screenshot({ path: IMAGES + "/desktop-chart-alias.png" });
    // Remove alias: empty input = default
    await chip.click({ button: "right" }); await menuEntry(page, "Alias ändern").click();
    await dialog.getByLabel("Alias").fill(""); await page.keyboard.press("Enter");
    ok("Empty alias resets the default name", await end(async () => (await series(A1)).name === A1 && (await chip.innerText()).trim() === "temperature (°C)", 5000));
    // (c) Settings › Series: field is called “Alias”
    await page.goto(BASIS + "/#/settings/metadata"); await page.waitForSelector(".app-main h1");
    ok("Settings › Metadata: the field is called “Alias”", (await page.locator("label.field > span", { hasText: /^Alias/ }).count()) === 1);
    // (b) Topics page on desktop: alias on a recorded topic, recording with alias
    await page.goto(BASIS + "/#/topics"); await page.waitForSelector(".tree-row");
    await page.getByLabel("Topics filtern").fill("group-");
    const row = page.locator(`.tree-row[data-topic="${A1}"]`);
    await row.waitFor(); await row.click({ button: "right" });
    ok("Topics (desktop): menu on the recorded topic has “Alias ändern”", await menuEntry(page, "Alias ändern").isVisible());
    await menuEntry(page, "Alias ändern").click();
    await dialog.getByLabel("Alias").fill("RoomTemperature"); await page.keyboard.press("Enter");
    ok("Topics (desktop): alias is on the row, API matches", await end(async () => (await row.locator(".alias-badge").innerText()) === "RoomTemperature" && (await series(A1)).name === "RoomTemperature", 5000));
    const newT = "source-b/group-2/voltage", z2 = page.locator(`.tree-row[data-topic="${newT}"]`);
    await z2.waitFor(); await z2.click({ button: "right" });
    ok("Topics (desktop): menu on an unrecorded topic has “Mit Alias aufzeichnen”", await menuEntry(page, "Mit Alias aufzeichnen").isVisible());
    await menuEntry(page, "Mit Alias aufzeichnen").click();
    await page.getByRole("dialog").getByLabel("Alias").fill("GridVoltage"); await page.keyboard.press("Enter");
    ok("Topics (desktop): recording with alias creates the series with this alias", await end(async () => (await series(newT))?.name === "GridVoltage", 8000));
    // Dashboard: the series appears with its alias in the selection
    await page.goto(BASIS + "/#/dashboard"); await page.waitForSelector('[data-tile-id="k1"] .chip');
    ok("Dashboard: alias in “Reihe hinzufügen”", (await page.locator('[data-tile-id="k2"] select option', { hasText: "GridVoltage" }).count()) === 1);
    // Young series: the left edge of the time axis is the first value (at least 10 minutes span), not the window start
    // left edge = first value in the window (history sampling grid 5 minutes)
    const nowMs = Date.now(), left24 = +(await page.locator('[data-tile-id="k1"] .chart').getAttribute("data-left"));
    ok("Old series (50 h of history): axis starts at the window start (24 h)", (nowMs - left24) <= 86400e3 + 60e3 && (nowMs - left24) >= 86400e3 - 6 * 60e3, `${(nowMs - left24) / 3600e3} h, time range ${await page.getByRole("radio", { checked: true }).first().innerText()}, ${await page.evaluate(() => location.hash)}`);
    // Time range “Tag” comes after “24 Std”; left edge = today 0:00 Berlin time (or 10 minutes before now shortly after midnight)
    const radios = await page.getByRole("radio").allInnerTexts();
    ok("Time range: “Tag” comes directly after “24 Std”", radios.indexOf("Tag") === radios.indexOf("24 Std") + 1 && radios.indexOf("Tag") > 0, radios.join("|"));
    await page.getByRole("radio", { name: "Tag", exact: true }).click(); await page.waitForTimeout(1200);
    const now2 = Date.now(), exp = leftEdge(startOfDay(now2), now2, -Infinity), isSet = +(await page.locator('[data-tile-id="k1"] .chart').getAttribute("data-left"));
    const dayStart = startOfDay(now2);   // the edge is 0:00 or, if the first value of the day comes later (build-up), that value (sampling grid 5 minutes)
    ok("Time range Tag: left edge = today 0:00 Berlin time (or first value of the day)", isSet >= Math.min(exp, dayStart) - 15e3 && isSet <= Math.min(dayStart + 6 * 60e3, now2 - 10 * 60e3 + 15e3) && (await page.locator('[data-tile-id="k1"] .chart').getAttribute("data-tag")) === "yes", `${new Date(isSet).toISOString()} instead of ${new Date(exp).toISOString()}`);
    await page.getByRole("radio", { name: "24 Std", exact: true }).click(); await page.waitForTimeout(800);
    await page.getByRole("button", { name: "Diagramm hinzufügen" }).click();
    const young = page.locator("article.tile", { hasText: "Neues Diagramm" }).last();
    await young.getByLabel(/hinzufügen/).selectOption({ label: "GridVoltage" });
    await young.locator('.chart[data-seriesList="1"]').waitFor();
    const lj = async () => +(await young.locator(".chart").getAttribute("data-left"));
    ok("Young series: left edge is the first value (10 minutes minimum span), not 24 h back", await end(async () => { const d = Date.now() - (await lj()); return d > 9.5 * 60e3 && d < 10.6 * 60e3; }, 15000), String((Date.now() - await lj()) / 60e3));
    const l1 = await lj(); await page.waitForTimeout(3500);
    ok("Live: the left edge does not jump while the span is below the window (stays at the minimum span before now)", Math.abs((Date.now() - (await lj())) - 10 * 60e3) < 70e3 && (await lj()) >= l1);
    if (IMAGES) await page.waitForTimeout(13000);   // charts fetch values every 10 seconds: only then is the line of the young series in the picture
    if (IMAGES) await young.screenshot({ path: IMAGES + "/desktop-junge-series.png" });
    await ctx.close();
    // Phone
    for (const width of [375, 390]) {
      const t = await newValue(width, 844, "topics");
      const rr = await series(A1);
      await sj("PATCH", `/api/series/${rr.id}`, { name: width === 375 ? "RoomTemperature" : "Raumtemperatur Telefon" });
      await t.page.reload(); await t.page.waitForSelector(".tree-row-group, .items-group");
      await t.page.getByLabel("Topics filtern").fill("group-1");
      const lz = t.page.locator(`.tree-row-items[data-topic="${A1}"]`); await lz.waitFor();
      ok(`${width} px Topics: alias visible below the path`, await end(async () => (await lz.locator(".alias-badge").count()) === 1, 5000));
      const w = await t.page.evaluate(() => [document.documentElement.scrollWidth, innerWidth]);
      ok(`${width} px Topics: no overflow with alias`, w[0] <= w[1], w.join(">"));
      await lz.locator('button[aria-label^="Menü"]').click();
      ok(`${width} px Topics: menu has “Alias ändern”`, await menuEntry(t.page, "Alias ändern").isVisible());
      await menuEntry(t.page, "Alias ändern").click();
      const d2 = t.page.getByRole("dialog", { name: "Alias ändern" });
      const db = await d2.boundingBox();
      ok(`${width} px Topics: alias dialog fits the width`, !!db && db.x >= 0 && db.x + db.width <= width, JSON.stringify(db));
      await d2.getByLabel("Alias").fill("Raum Telefon"); await t.page.keyboard.press("Enter");
      ok(`${width} px Topics: alias saved and in the list`, await end(async () => (await lz.locator(".alias-badge").innerText()) === "Raum Telefon" && (await series(A1)).name === "Raum Telefon", 5000));
      if (IMAGES && width === 390) await t.page.screenshot({ path: IMAGES + "/phone-topics-alias.png" });
      await t.ctx.close();
    }
  }

  if (group("Theme designer: palette, layers, legibility, save, default, reload, delete, export and import")) {
    const clean_up = async () => { const d = await j("/api/appearance"); for (const e of d.customThemes) await j(`/api/appearance/customThemes/${e.id}`, { method: "DELETE" }); await sj("PUT", "/api/appearance", { defaultValue: "tahini", style: "open" }); };
    await clean_up();
    const { ctx, page } = await newValue(1440, 900, "settings/appearance");
    const rgbFrom = (h) => `rgb(${[1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16)).join(", ")})`;
    const hexes = () => page.evaluate(() => Object.fromEntries(["base", "card", "accent"].map((e) => [e, document.querySelector(`[data-hex="${e}"]`).value.toUpperCase()])));
    const body = () => page.evaluate(() => getComputedStyle(document.body).backgroundColor);
    const rating = (id) => page.locator(`[data-checkResult="${id}"]`).getAttribute("data-rating");
    // wait for an expected end state (not for any change): the hex fields follow the state, a read right after a click can be early on a slow runner
    const hexEnd = (expected, ms = 3000) => end(async () => { const h = await hexes(); return Object.keys(expected).every((e) => h[e] === expected[e]); }, ms);
    const setHex = async (e, h) => { await page.locator(`[data-hex="${e}"]`).fill(h); await page.locator(`[data-hex="${e}"]`).blur(); };
    await page.getByRole("button", { name: "Eigenes Theme erstellen" }).click();
    ok("Designer opens under Einstellungen › Darstellung › Eigenes Theme", await end(async () => (await page.evaluate(() => location.hash)) === "#/settings/appearance/designer" && (await page.getByRole("heading", { name: "Eigenes Theme" }).count()) === 1, 3000));
    ok("Live preview active (start colors of the active theme Tahini)", (await page.evaluate(() => document.documentElement.getAttribute("data-theme"))) === "custom-preview" && (await hexes()).base === "#DBD3BC");
    // Apply palette: four colors distributed over three layers, the UI applies them immediately
    await page.locator("[data-palette-group]").selectOption("ocean");
    const pal = JSON.parse(await readFile(new URL("../src/theme/palettes.json", import.meta.url), "utf8")).groups.find((g) => g.id === "ocean").palettes[0];
    await page.locator(`[data-palette="${pal.id}"]`).click();
    await end(async () => { const h = Object.values(await hexes()); return new Set(h).size === 3 && h.every((x) => pal.colors.includes(x)); }, 3000);
    const h1 = await hexes();
    ok("Palette applied: three different colors from the palette", new Set(Object.values(h1)).size === 3 && Object.values(h1).every((x) => pal.colors.includes(x)), JSON.stringify(h1));
    ok("whole UI shows the new background immediately", await end(async () => (await body()) === rgbFrom(h1.base), 3000), await body());
    ok("Alternatives offered", (await page.locator("[data-alternative]").count()) >= 2);
    // Regression: a hex field that keeps focus (a tap on a button does not move focus in Safari; a script click never does)
    // must follow a new distribution like the other fields. Before, the focus guard left it on the old value while the page changed.
    await page.locator('[data-hex="accent"]').focus();
    await page.evaluate(() => document.querySelector('[data-alternative="2"]').click());
    ok("Alternative while a hex field has focus: all three hex fields follow the state", await end(async () => {
      const h = await hexes(), accentVar = await page.evaluate(() => getComputedStyle(document.documentElement).getPropertyValue("--accent").trim().toUpperCase());
      return JSON.stringify(h) !== JSON.stringify(h1) && (await body()) === rgbFrom(h.base) && accentVar === h.accent;
    }, 3000), JSON.stringify(await hexes()));
    await page.locator('[data-alternative="1"]').click();
    // wait until the fields have changed instead of reading right after the click
    await end(async () => JSON.stringify(await hexes()) !== JSON.stringify(h1), 3000);
    const h2 = await hexes();
    ok("Alternative selected: different distribution", JSON.stringify(h2) !== JSON.stringify(h1));
    await page.locator("[data-swap]").click();
    await hexEnd({ base: h2.card, card: h2.base, accent: h2.accent });
    const h3 = await hexes();
    ok("Swap layers: background and foreground swapped", h3.base === h2.card && h3.card === h2.base && h3.accent === h2.accent);
    // Change layer: via hex input and via color swatch (also with the keyboard)
    await setHex("accent", "#00b4d8");
    ok("Hex input sets the accent immediately (variable --accent)", await end(async () => (await page.evaluate(() => getComputedStyle(document.documentElement).getPropertyValue("--accent").trim().toUpperCase())) === "#00B4D8", 3000));
    await page.locator('[data-color-choose="base"]').click();
    const fields = page.locator('[data-level="base"] [data-swatch]');
    ok("Swatches of the group visible", (await fields.count()) >= 20, String(await fields.count()));
    await page.locator('[data-level="base"] select').selectOption("pastel");
    const first = await fields.first().getAttribute("data-swatch");
    await fields.first().click();
    ok("Swatch sets the background", await hexEnd({ base: first }));
    await fields.first().focus(); await page.keyboard.press("ArrowRight"); await page.keyboard.press("Enter");
    const second = await fields.nth(1).getAttribute("data-swatch");
    ok("Swatches via keyboard (arrow, Enter)", await hexEnd({ base: second }), `${(await hexes()).base} ${second}`);
    // Legibility: traffic light per combination, explanation and “Lesbar machen”
    await setHex("base", "#ffffff"); await setHex("card", "#f0f0f0"); await setHex("accent", "#ffff00");
    ok("Traffic light red for text and accent text", (await rating("text")) === "poor" && (await rating("accentTextCheck")) === "poor");
    ok("Explanation of the problem visible", (await page.locator('[data-checkResult="text"]').innerText()).includes("Ziel 4,5:1"));
    await page.locator('[data-legible="text"]').click(); await page.locator('[data-legible="accentTextCheck"]').click();
    if (await page.locator('[data-legible="edge"]').count()) await page.locator('[data-legible="edge"]').click();
    await end(async () => (await rating("text")) === "good" && (await rating("accentTextCheck")) === "good", 3000);
    const h4 = await hexes();
    ok("Make legible: text and accent text green, colors only graded", (await rating("text")) === "good" && (await rating("accentTextCheck")) === "good" && h4.base === "#FFFFFF" && h4.card !== "#F0F0F0" && h4.accent !== "#FFFF00", JSON.stringify(h4));
    // Free colors: hex code without #, three-digit, with whitespace from the clipboard, invalid, color picker, labeling
    {
      const field = (e) => page.locator(`[data-hex="${e}"]`), notice = (e) => page.locator(`[data-level="${e}"] [data-hex-notice]`);
      const acc = () => page.evaluate(() => getComputedStyle(document.documentElement).getPropertyValue("--accent").trim().toUpperCase());
      ok("Hex field visibly labeled with placeholder, monospace, wide enough", (await page.locator('[data-level="accent"] label.field-hex > span').innerText()) === "Hex-Code" && (await field("accent").getAttribute("placeholder")) === "#1D2137"
        && (await field("accent").evaluate((el) => getComputedStyle(el).fontFamily.toLowerCase().includes("mono") && el.getBoundingClientRect().width >= 120)));
      // Type character by character: after each character the field contains exactly the typed text (no autocomplete, no write-back)
      await field("accent").fill(""); await field("accent").focus();
      let typed = "", clean = true;
      for (const z of "1d2137") { await page.keyboard.type(z); typed += z; await page.waitForTimeout(60); if ((await field("accent").inputValue()) !== typed) { clean = false; break; } }
      ok("Typing character by character (1d2137): field text stays exactly the typed text", clean, await field("accent").inputValue());
      await field("accent").press("Enter");
      ok("Enter applies 1d2137 as #1D2137", await end(async () => (await acc()) === "#1D2137" && (await field("accent").inputValue()) === "#1D2137", 3000));
      await field("accent").fill(""); await field("accent").focus(); await page.keyboard.type("#abc"); await page.waitForTimeout(150);
      ok("three-digit value is not applied or expanded while typing", (await field("accent").inputValue()) === "#abc" && (await acc()) === "#1D2137");
      await field("accent").press("Enter");
      ok("#abc + Enter gives #AABBCC", await end(async () => (await acc()) === "#AABBCC", 3000));
      await field("accent").fill("#9"); await field("accent").focus();
      await page.locator('[data-color-picker="accent"]').evaluate((el) => { const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set; set.call(el, "#778899"); el.dispatchEvent(new Event("input", { bubbles: true })); });
      ok("Color picker does not overwrite the field while it has focus", (await field("accent").inputValue()) === "#9" && (await acc()) === "#778899");
      await field("accent").fill("ff6216"); await field("accent").press("Enter");
      ok("free hex without # is applied (Enter)", await end(async () => (await acc()) === "#FF6216", 3000) && (await hexes()).accent === "#FF6216");
      await field("accent").fill("  #0af "); await field("accent").press("Enter");
      ok("three-digit hex with whitespace and # is expanded", await end(async () => (await acc()) === "#00AAFF", 3000) && (await field("accent").inputValue()) === "#00AAFF");
      await field("accent").fill(" #AbCdEf\t"); await field("accent").press("Enter");
      ok("Mixed case, spaces and tab from the clipboard", await end(async () => (await acc()) === "#ABCDEF", 3000));
      await field("accent").fill("#12G456");
      ok("invalid hex: clear message at the field, field marked invalid", (await notice("accent").getAttribute("data-hex-notice")) === "error" && (await notice("accent").innerText()).includes("kein Hex-Code") && (await field("accent").getAttribute("aria-invalid")) === "true");
      await field("accent").press("Enter");
      ok("invalid hex: old value stays, even after Enter", (await acc()) === "#ABCDEF");
      await field("accent").fill("#12345"); await field("accent").press("Enter");
      ok("five-digit hex is rejected, value stays", (await acc()) === "#ABCDEF" && (await notice("accent").getAttribute("data-hex-notice")) === "error");
      await field("accent").fill("#778899");
      ok("valid value clears the message", (await notice("accent").getAttribute("data-hex-notice")) === "hint");
      // Color picker (system spectrum) and hex field stay in sync
      await page.locator('[data-color-picker="accent"]').fill("#336699");
      ok("Color picker sets the color live and fills the hex field", await end(async () => (await acc()) === "#336699" && (await field("accent").inputValue()) === "#336699", 3000));
      await field("accent").fill("c0ffee"); await field("accent").press("Enter");
      ok("Hex input updates the color picker", await end(async () => (await page.locator('[data-color-picker="accent"]').inputValue()) === "#c0ffee", 3000));
      ok("Preview (color sample of the layer) shows the free color", (await page.locator('[data-level="accent"] .level-pattern').evaluate((el) => getComputedStyle(el).backgroundColor)) === rgbFrom("#C0FFEE"));
      ok("own color (not from palette) labeled", (await page.locator('[data-custom-color="accent"]').innerText()) === "eigene Farbe (nicht aus Palette)");
      await page.locator('[data-color-choose="accent"]').click();
      const pf = await page.locator('[data-level="accent"] [data-swatch]').first().getAttribute("data-swatch");
      await page.locator('[data-level="accent"] [data-swatch]').first().click();
      ok("Swatch from the palette: label gone, hex field and color picker follow", await end(async () => (await page.locator('[data-custom-color="accent"]').count()) === 0 && (await field("accent").inputValue()) === pf && (await page.locator('[data-color-picker="accent"]').inputValue()) === pf.toLowerCase(), 3000), pf);
      await page.locator('[data-color-choose="accent"]').click();
      // Keyboard: Tab from hex field to color picker and button
      await field("accent").focus(); await page.keyboard.press("Tab");
      ok("Keyboard: the color picker follows the hex field", await page.evaluate(() => document.activeElement?.getAttribute("data-color-picker")) === "accent");
    }
    // Save with a name: appears next to the built-in themes, is this browser's choice
    await page.locator('[data-palette-group]').selectOption("metr");
    await page.locator('[data-palette="ivory"]').click();
    await hexEnd({ base: "#F3ECE9", card: "#234E4B", accent: "#EC6745" });
    const hI = await hexes();
    ok("METR palette applies the layers exactly", hI.base === "#F3ECE9" && hI.card === "#234E4B" && hI.accent === "#EC6745", JSON.stringify(hI));
    await setHex("base", "#eef2f7"); await setHex("card", "#14213d"); await setHex("accent", "#fca312");
    await page.locator("[data-designer-name]").fill("Test Designer");
    await page.locator("[data-designer-save]").click();
    const saved = await end(async () => (await j("/api/appearance")).customThemes.find((e) => e.name === "Test Designer"), 3000);
    ok("saved on the server", !!saved && saved.base === "#EEF2F7" && saved.card === "#14213D" && saved.accent === "#FCA312", JSON.stringify(saved));
    const id = saved?.id ?? "";
    ok("This browser's choice is the new theme, CSS remembered for the head script", await end(async () => (await page.evaluate(() => localStorage.getItem("metr.theme"))) === id && (await page.evaluate((i) => (localStorage.getItem("metr.custom.css") || "").startsWith(`:root[data-theme="${i}"]`), id)), 3000));
    // Reload without flicker: without the app script (JS blocked) the page already carries theme and colors
    await ctx.route(/\/assets\/.*\.js$/, (r) => r.abort());
    await page.reload(); await page.waitForTimeout(300);
    ok("Reload without app script: browser choice with colors already present (no flicker)", (await page.evaluate(() => document.documentElement.getAttribute("data-theme"))) === id && (await body()) === rgbFrom("#EEF2F7"), await body());
    await ctx.unroute(/\/assets\/.*\.js$/);
    await page.goto(BASIS + "/#/settings/appearance/designer/" + id); await page.reload(); await page.waitForSelector("[data-designer-default]");
    ok("Edit loads the saved theme", await end(async () => (await page.locator("[data-designer-name]").inputValue()) === "Test Designer" && (await hexes()).accent === "#FCA312", 3000));
    ok("free color kept after saving and reload and labeled as own color", (await page.locator('[data-custom-color="accent"]').count()) === 1 && (await page.locator('[data-color-picker="accent"]').inputValue()) === "#fca312");
    // As default for the installation
    await page.locator("[data-designer-default]").click();
    ok("set as default for all", await end(async () => (await j("/api/appearance")).defaultValue === id, 3000));
    {
      const raw = await (await fetch(BASIS + "/")).text();
      ok("Start page embeds default, list and CSS", raw.includes(`data-theme="${id}"`) && raw.includes(`data-themes-custom="${id}"`) && raw.includes(`<style id="metr-default-theme">:root[data-theme="${id}"]`), raw.match(/<html[^>]*>/)?.[0]);
      const c2 = await browser.newContext({ viewport: { width: 1280, height: 800 } }); await c2.route(/\/assets\/.*\.js$/, (r) => r.abort());
      const p2 = await c2.newPage(); await p2.goto(BASIS + "/#/dashboard"); await p2.waitForTimeout(300);
      ok("new browser without a choice and without app script: own default immediately", (await p2.evaluate(() => document.documentElement.getAttribute("data-theme"))) === id && (await p2.evaluate(() => getComputedStyle(document.body).backgroundColor)) === rgbFrom("#EEF2F7"));
      await c2.close();
    }
    // In the selection next to the built-in themes: rename and export via the context menu
    await page.goto(BASIS + "/#/settings/appearance");
    const card = page.getByRole("radio", { name: /Test Designer/ });
    ok("own theme in the selection, selected and marked as default", (await card.getAttribute("aria-checked")) === "true" && (await card.innerText()).includes("Standard"));
    ok("Appearance page after leaving the designer: own theme active", (await page.evaluate(() => document.documentElement.getAttribute("data-theme"))) === id);
    await card.click({ button: "right" }); await page.getByRole("menuitem", { name: "Umbenennen" }).click();
    await page.getByRole("dialog").getByRole("textbox").fill("Nordlicht"); await page.getByRole("dialog").getByRole("button", { name: "Umbenennen" }).click();
    ok("renamed", await end(async () => (await j("/api/appearance")).customThemes[0]?.name === "Nordlicht", 3000) && await end(async () => (await page.getByRole("radio", { name: /Nordlicht/ }).count()) === 1, 3000));
    await page.getByRole("button", { name: "Menü Theme Nordlicht" }).click(); await page.getByRole("menuitem", { name: "Exportieren" }).click();
    const text = await page.locator("[data-export-text]").inputValue();
    let ex = null; try { ex = JSON.parse(text); } catch { /* stays null */ }
    ok("Export as short JSON text", !!ex && ex.name === "Nordlicht" && ex.base === "#EEF2F7" && ex.accent === "#FCA312" && text.length < 200, text);
    await page.getByRole("dialog").getByRole("button", { name: "Schließen" }).last().click();
    // Import in the designer: wrong text is explained, correct text applies name and colors
    await page.getByRole("button", { name: "Eigenes Theme erstellen" }).click(); await page.waitForSelector("[data-designer-save]");
    await page.getByRole("button", { name: "Importieren" }).click();
    await page.locator("[data-import-text]").fill("{broken"); await page.locator("[data-import-ok]").click();
    ok("Import explains invalid text", (await page.locator("[data-import-text]").getAttribute("aria-invalid")) === "true");
    await page.locator("[data-import-text]").fill(text); await page.locator("[data-import-ok]").click();
    ok("Import applies name and colors to the designer", (await page.locator("[data-designer-name]").inputValue()) === "Nordlicht" && JSON.stringify(await hexes()) === JSON.stringify({ base: "#EEF2F7", card: "#14213D", accent: "#FCA312" }));
    // Delete: default and browser choice fall back to Tahini
    await page.goto(BASIS + "/#/settings/appearance");
    await page.getByRole("button", { name: "Menü Theme Nordlicht" }).click(); await page.getByRole("menuitem", { name: "Löschen" }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Löschen" }).click();
    ok("deleted, default back to Tahini", await end(async () => { const d = await j("/api/appearance"); return d.customThemes.length === 0 && d.defaultValue === "tahini"; }, 3000));
    ok("Browser choice removed, Tahini active", await end(async () => (await page.evaluate(() => [localStorage.getItem("metr.theme"), document.documentElement.getAttribute("data-theme")].join("|"))) === "|tahini", 3000), await page.evaluate(() => [localStorage.getItem("metr.theme"), document.documentElement.getAttribute("data-theme")].join("|")));
    await ctx.close();
    {   // Phone width: no horizontal scroll bar, layers and save reachable
      const { ctx: c3, page: p3 } = await newValue(375, 812, "settings/appearance/designer");
      await p3.waitForSelector("[data-designer-save]");
      ok("Designer on the phone without horizontal scrolling", (await p3.evaluate(() => document.documentElement.scrollWidth)) <= 376, String(await p3.evaluate(() => document.documentElement.scrollWidth)));
      await p3.locator('[data-color-choose="accent"]').click();
      ok("Swatches usable on the phone", (await p3.locator('[data-level="accent"] [data-swatch]').first().boundingBox())?.width >= 32);
      await c3.close();
    }
    await clean_up();
  }
  if (group("Time ranges: week, month, year, 30/365 days, custom; arrows, resolution, band, comparison, link, phone, styles")) {
    const { ctx, page } = await newValue();
    const k = (id) => page.locator(`[data-tile-id="${id}"] .chart`);
    const attr = (id, a) => k(id).getAttribute(a);
    const radio = (n) => page.getByRole("radio", { name: n, exact: true });
    const hash = () => page.evaluate(() => decodeURIComponent(location.hash));
    const text = () => page.locator(".timeline-text").innerText();
    const now = Date.now(), month = (t) => berlin(t, { month: "long", year: "numeric" });
    const radios = await page.getByRole("radio").allInnerTexts();
    ok("Time ranges ordered by length, each next to its calendar counterpart",
      radios.join("|") === "1 Std|6 Std|24 Std|Tag|7 Tage|Woche|30 Tage|Monat|365 Tage|Jahr|Frei", radios.join("|"));
    ok("Without a calendar period no arrows, text describes the rolling period", (await page.getByRole("button", { name: "Vorheriger Monat" }).count()) === 0 && (await text()) === "letzte 24 Stunden");
    // Month (current): build-up from the first value, forward arrow disabled
    await radio("Monat").click();
    ok("Month: period in words, forward arrow disabled, address carries range=month", await end(async () => (await text()) === month(now)) && await page.getByRole("button", { name: "Nächster Monat" }).isDisabled() && /\?range=month$/.test(await hash()), await text() + " " + await hash());
    ok("Current month: left edge from the start of the month, right edge now (without comparison)", await end(async () => +(await attr("k1", "data-left")) >= periodStart(now, "month") - 1000 && Math.abs(+(await attr("k1", "data-axes-end")) - Date.now()) < 120e3, 8000));
    // Page back: previous month in full, hourly metrics with band
    await page.getByRole("button", { name: "Vorheriger Monat" }).click();
    const prevMonth = shift(periodStart(now, "month"), "month", -1);
    ok("Back arrow: previous month in words, address with von=<month start>", await end(async () => (await text()) === month(prevMonth) && (await hash()).endsWith(`range=month&start=${dateText(prevMonth)}`), 5000), await text() + " " + await hash());
    ok("Previous month: axis from month start to month end, not current", await end(async () => +(await attr("k1", "data-left")) === prevMonth && +(await attr("k1", "data-axes-end")) === periodStart(now, "month") && (await attr("k1", "data-running")) === "no", 8000), `${await attr("k1", "data-left")} ${prevMonth}`);
    ok("Previous month (up to 62 days): hourly metrics, min/max band behind the line", await end(async () => (await attr("k1", "data-level")) === "hour" && +(await attr("k1", "data-band")) >= 1, 10000), `${await attr("k1", "data-level")} ${await attr("k1", "data-band")}`);
    ok("Tile states the resolution", await page.locator('[data-tile-id="k1"] .tile-level').innerText() === "Stundenkennzahlen");
    ok("Button “Aktuell” in a past period", await page.getByRole("button", { name: "Aktuell", exact: true }).isVisible());
    await page.getByRole("button", { name: "Nächster Monat" }).click();
    ok("Forward arrow: back in the current period, address without start", await end(async () => (await text()) === month(now) && /\?range=month$/.test(await hash()), 5000) && (await page.getByRole("button", { name: "Aktuell", exact: true }).count()) === 0);
    // Week: Monday to Sunday; day with arrow
    await radio("Woche").click();
    ok("Week: calendar week and Monday to Sunday", await end(async () => /^KW \d+ \d{4}, \d\d\.\d\d\.\d{4} bis \d\d\.\d\d\.\d{4}$/.test(await text())) && (await text()).includes(berlin(periodStart(now, "week"), { day: "2-digit", month: "2-digit", year: "numeric" })), await text());
    await page.getByRole("button", { name: "Vorherige Woche" }).click();
    ok("Previous week: address with von=<Monday>", await end(async () => (await hash()).endsWith(`start=${dateText(shift(periodStart(now, "week"), "week", -1))}`), 5000), await hash());
    await radio("Tag").click(); await page.getByRole("button", { name: "Vorheriger Tag" }).click();
    ok("Previous day: the whole calendar day of yesterday, raw values", await end(async () => +(await attr("k1", "data-axes-end")) === startOfDay(now) && (await attr("k1", "data-level")) === "raw", 8000));
    // Year: daily metrics, band, tooltip with min/max
    await radio("Jahr").click();
    ok("Year: daily metrics with band (series with more than a year of history)", await end(async () => (await attr("k1", "data-level")) === "day" && +(await attr("k1", "data-band")) >= 1, 15000), `${await attr("k1", "data-level")} ${await attr("k1", "data-band")}`);
    ok("Year: left edge = January 1, 0:00 Berlin time (series older than the year)", +(await attr("k1", "data-left")) === periodStart(now, "year"));
    {
      const bb = await k("k1").boundingBox();
      await page.mouse.move(bb.x + bb.width * 0.5, bb.y + bb.height * 0.45);
      const tip = await end(async () => { const t = await page.locator('[data-tile-id="k1"] .chart > div:not(:first-child)').allInnerTexts(); return t.find((x) => /Min .* · Max /.test(x)); }, 5000);
      ok("Tooltip in the year: day with weekday, mean and min/max", !!tip && /^\w\w\., \d\d\.\d\d\.\d{4}/.test(tip), String(tip));
      await page.mouse.move(0, 0);
    }
    ok("State in the year: share of “ein” per day (metric, no band)", (await attr("k3", "data-level")) === "day");
    await radio("365 Tage").click();
    ok("365 Tage: rolling, daily metrics, text “letzte 365 Tage”", await end(async () => (await text()) === "letzte 365 Tage" && (await attr("k1", "data-level")) === "day", 10000));
    await radio("30 Tage").click();
    ok("30 Tage: hourly metrics with band", await end(async () => (await attr("k1", "data-level")) === "hour" && +(await attr("k1", "data-band")) >= 1, 10000));
    // Custom: date pickers with keyboard, suggestion from the previous window
    await radio("Frei").click();
    const start = page.getByLabel("Von", { exact: true }), endFree = page.getByLabel("Bis", { exact: true });
    ok("Frei: two date pickers, prefilled with the previously visible window", await start.isVisible() && (await start.getAttribute("type")) === "date" && (await endFree.inputValue()) === dateText(now) && (await start.inputValue()) === dateText(shift(now, "day", -30)), `${await start.inputValue()} ${await endFree.inputValue()}`);
    const fv = dateText(shift(now, "day", -20)), fb = dateText(shift(now, "day", -6));
    await start.focus(); await page.keyboard.type(fv.slice(8, 10) + fv.slice(5, 7) + fv.slice(0, 4));   // keyboard: DD MM YYYY (German format)
    await endFree.fill(fb);
    ok("Frei: selection via keyboard, address with von and bis", await end(async () => (await hash()).endsWith(`range=free&start=${fv}&end=${fb}`), 5000), await hash());
    ok("Frei: axis from 0:00 of the Von day to the end of the Bis day, hourly metrics", await end(async () => +(await attr("k1", "data-left")) === periodStart(Date.parse(fv + "T12:00:00Z"), "day") && +(await attr("k1", "data-axes-end")) === shift(periodStart(Date.parse(fb + "T12:00:00Z"), "day"), "day", 1) && (await attr("k1", "data-level")) === "hour", 8000));
    ok("Frei: Bis must not be in the future (max = today)", (await endFree.getAttribute("max")) === dateText(now));
    await page.reload(); await page.waitForSelector('[data-tile-id="k1"] .chart');
    ok("Frei persists after reload (address)", (await radio("Frei").getAttribute("aria-checked")) === "true" && (await page.getByLabel("Von", { exact: true }).inputValue()) === fv);
    // Comparison: selecting previous month switches metrics and tiles “wie Dashboard”; fixed choice per tile
    await radio("Monat").click();
    await page.getByLabel("Vergleich", { exact: true }).selectOption("previous_month");
    ok("Comparison previous month: address carries comparison=previous_month", await end(async () => (await hash()).endsWith("range=month&comparison=previous_month"), 5000), await hash());
    ok("Metrics compare with “vor einem Monat”", await end(async () => (await page.locator('.metric[data-state="no"] .metric-meta').first().innerText()).includes("vor einem Monat"), 8000), await page.locator('.metric[data-state="no"] .metric-meta').first().innerText());
    await page.getByRole("button", { name: "Menü Diagramm Energie" }).click();
    await menuEntry(page, "Fest gegen Vorjahr").click();
    ok("Tile fixed against previous year: label and chart", await end(async () => (await attr("k2", "data-comparison-kind")) === "previous_year" && await page.locator('[data-tile-id="k2"] .badge', { hasText: "gegen Vorjahr" }).isVisible(), 5000));
    ok("fixed choice is saved in the dashboard (server)", await end(async () => (await j("/api/dashboards"))[0].layout.tiles.find((x) => x.id === "k2").comparison === "previous_year", 5000));
    ok("Month with comparison: axis extends to month end, comparison dashed on the same axis", await end(async () => +(await attr("k2", "data-axes-end")) === shift(periodStart(now, "month"), "month", 1) && (await attr("k2", "data-comparison")) === "yes", 8000));
    await page.getByRole("tab", { name: "Vergleich" }).click();
    ok("Tile “wie Dashboard” follows the selection: against previous month", await end(async () => (await attr("k4", "data-comparison-kind")) === "previous_month" && await page.locator('[data-tile-id="k4"] .badge', { hasText: "gegen Vormonat" }).isVisible(), 8000));
    // Link opens view: range, start, comparison
    const comparisonId = (await j("/api/dashboards")).find((d) => d.name === "Vergleich").id;
    const p2 = await ctx.newPage();
    await p2.goto(`${BASIS}/#/dashboard/${comparisonId}?range=month&start=${dateText(prevMonth)}&comparison=previous_week`); await p2.waitForSelector('[data-tile-id="k4"] .chart');
    // Previous week does not fit the month: the selection stays previous week (metrics), the chart compares with the previous month
    ok("Link: time range month, previous month and comparison previous week applied; chart raises to previous month", await end(async () => (await p2.getByRole("radio", { name: "Monat", exact: true }).getAttribute("aria-checked")) === "true" && (await p2.locator(".timeline-text").innerText()) === month(prevMonth) && (await p2.getByLabel("Vergleich", { exact: true }).inputValue()) === "previous_week" && (await p2.locator('[data-tile-id="k4"] .chart').getAttribute("data-comparison-kind")) === "previous_month" && (await p2.locator('[data-tile-id="k4"] .chart').getAttribute("data-comparison-raised")) === "yes", 8000));
    await p2.evaluate(() => { location.hash = "#/dashboard/" + location.hash.split("/")[2].split("?")[0] + "?range=free&start=2026-13-01&end=x"; });
    await p2.waitForTimeout(600);
    ok("Link with invalid date: view stays (no error)", (await p2.getByRole("radio", { name: "Monat", exact: true }).getAttribute("aria-checked")) === "true");
    await p2.close();
    await ctx.close();
    // Phone: selection in four columns, date pickers fit, no overflow
    for (const width of [375, 390]) {
      const t = await newValue(width, 812);
      await t.page.getByRole("radio", { name: "Frei", exact: true }).click();
      await t.page.getByLabel("Von", { exact: true }).waitFor();
      const w = await t.page.evaluate(() => [document.documentElement.scrollWidth, innerWidth]);
      const columns = await t.page.locator(".segment-range").evaluate((e) => getComputedStyle(e).gridTemplateColumns.split(" ").length);
      const box = await t.page.getByLabel("Bis", { exact: true }).boundingBox();
      ok(`${width} px: time ranges in four columns, date pickers fit the width, no overflow`, w[0] <= w[1] && columns === 4 && box && box.x + box.width <= width && box.height >= 40, `${w} ${columns} ${JSON.stringify(box)}`);
      await t.page.getByRole("radio", { name: "Monat", exact: true }).click();
      const pf = await t.page.getByRole("button", { name: "Vorheriger Monat" }).boundingBox();
      ok(`${width} px: arrows at least 44 px`, pf && pf.height >= 44 && pf.width >= 44, JSON.stringify(pf));
      await t.ctx.close();
    }
    // All styles and themes: year with band renders, timeline legible (text not in background color), no overflow
    for (const style of ["open", "glass", "tiles"]) for (const theme of ["tahini", "anthrazit", "pomelo", "chocolate", "cherry", "ivory"]) {
      const c2 = await browser.newContext({ viewport: { width: 1280, height: 800 }, locale: "de-DE", timezoneId: "Europe/Berlin" });
      await c2.addInitScript(([th, st]) => { try { localStorage.setItem("metr.theme", th); localStorage.setItem("metr.style", st); } catch { /* ok */ } }, [theme, style]);
      const pg = await c2.newPage(); let pageError = "";
      pg.on("pageerror", (e) => { pageError = e.message; });
      await pg.goto(BASIS + "/#/dashboard?range=year"); await pg.waitForSelector('[data-tile-id="k1"] .chart canvas');
      const good = await end(async () => +(await pg.locator('[data-tile-id="k1"] .chart').getAttribute("data-band")) >= 1, 10000);
      const colors = await pg.locator(".timeline-text").evaluate((e) => [getComputedStyle(e).color, getComputedStyle(document.body).backgroundColor]);
      ok(`${style}/${theme}: year with band, timeline legible, no page errors`, good && colors[0] !== colors[1] && !pageError, `${colors} ${pageError}`);
      await c2.close();
    }
    // Screenshots (only with --range-images <folder> or RANGE_IMAGES)
    const ZB = arg("--range-images") || process.env.RANGE_IMAGES;
    if (ZB) {
      const { mkdirSync } = await import("node:fs"); mkdirSync(ZB, { recursive: true });
      await initialState();
      const vid = (await j("/api/dashboards")).find((d) => d.name === "Vergleich").id, uid = (await j("/api/dashboards")).find((d) => d.name === "Übersicht").id;
      const image = async (name, b, h, hash, style = "open", theme = "tahini", prev = null, full = false) => {
        const c3 = await browser.newContext({ viewport: { width: b, height: h }, locale: "de-DE", timezoneId: "Europe/Berlin", deviceScaleFactor: 1 });
        await c3.addInitScript(([th, st]) => { try { localStorage.setItem("metr.theme", th); localStorage.setItem("metr.style", st); } catch { /* ok */ } }, [theme, style]);
        const pg = await c3.newPage();
        await pg.goto(BASIS + "/#/" + hash); await pg.waitForSelector(".chart canvas"); await pg.waitForTimeout(2500);
        if (prev) await prev(pg);
        await pg.screenshot({ path: `${ZB}/${name}.png`, fullPage: full });
        await c3.close();
      };
      const tooltip = async (pg) => { const bb = await pg.locator(".chart").first().boundingBox(); await pg.mouse.move(bb.x + bb.width * 0.62, bb.y + bb.height * 0.4); await pg.waitForTimeout(600); };
      await image("year-mit-band-open-tahini", 1440, 900, `dashboard/${uid}?range=year`, "open", "tahini", tooltip);
      for (const [st, th] of [["open", "ivory"], ["glass", "anthrazit"], ["tiles", "cherry"], ["tiles", "pomelo"], ["glass", "chocolate"]]) await image(`year-mit-band-${st}-${th}`, 1440, 900, `dashboard/${uid}?range=year`, st, th);
      await image("month-comparison-previous_month", 1440, 900, `dashboard/${vid}?range=month&start=${dateText(prevMonth)}&comparison=previous_month`, "open", "tahini", tooltip);
      await image("month-comparison-previous_month-tiles", 1440, 900, `dashboard/${vid}?range=month&start=${dateText(prevMonth)}&comparison=previous_month`, "tiles", "ivory");
      await image("free-datumswahl", 1440, 900, `dashboard/${uid}?range=free&start=${dateText(shift(now, "day", -20))}&end=${dateText(shift(now, "day", -6))}`, "open", "tahini", async (pg) => { await pg.getByLabel("Von", { exact: true }).focus(); });
      await image("phone-month", 375, 812, `dashboard/${uid}?range=month&start=${dateText(prevMonth)}`, "open", "tahini", null, true);
      await image("phone-free-tiles", 390, 844, `dashboard/${uid}?range=free&start=${dateText(shift(now, "day", -20))}&end=${dateText(now)}`, "tiles", "anthrazit", null, true);
      await image("phone-year-glass", 390, 844, `dashboard/${uid}?range=year`, "glass", "cherry", null, true);
      console.log("Time-range screenshots in", ZB);
    }
  }

  if (group("Comparison in the chart: switch, load only when on, legend, tooltip, matching comparisons, bars, missing data")) {
    const { ctx, page } = await newValue(1440, 900);   // base state
    const humidity = String((await j("/api/series")).find((r) => r.name === "Feuchte 5").id);
    const lay = (await j("/api/dashboards")).find((d) => d.name === "Übersicht"), uid = lay.id;
    // Additional tile with humidity only (50 hours of history), switch off, last choice previous year: the comparison has no data
    await sj("PUT", `/api/dashboards/${uid}`, { name: lay.name, layout: { ...lay.layout, tiles: [...lay.layout.tiles, { id: "k5", title: "Nur Feuchte", wide: false, comparison: false, comparisonLast: "previous_year", seriesList: [{ seriesId: humidity, color: "var(--chart-4)", axis: "auto", smooth: false }] }] } });
    const k = (kid) => page.locator(`[data-tile-id="${kid}"] .chart`);
    const attr = (kid, a) => k(kid).getAttribute(a);
    const toggle = (kid, title) => page.locator(`[data-tile-id="${kid}"]`).getByRole("switch", { name: `Vergleich im Diagramm ${title} anzeigen` });
    const layout = async (kid) => (await j("/api/dashboards")).find((d) => d.id === uid).layout.tiles.find((x) => x.id === kid);
    // Record requests: without comparison nothing before the shown day may be loaded
    const requests = [];
    page.on("request", (r) => { const u = new URL(r.url()); if (/\/api\/(series\/\d+\/values|values|consumption)$/.test(u.pathname) && u.searchParams.get("start")) requests.push(Date.parse(u.searchParams.get("start"))); });
    const today = startOfDay(Date.now());
    await page.goto(BASIS + `/#/dashboard/${uid}?range=day`); await page.reload();
    await page.waitForSelector('[data-tile-id="k5"] .chart canvas'); await page.waitForTimeout(2000);
    const s1 = toggle("k1", "Temperatur und Leistung");
    ok("Switch on the chart, default off, no legend", (await s1.getAttribute("aria-checked")) === "false" && (await attr("k1", "data-comparison")) === "no" && (await page.locator('[data-tile-id="k1"] .comparison-legend').count()) === 0);
    ok("Without comparison: no request before the shown day (comparison is not loaded)", requests.length > 0 && requests.every((v) => v >= today - 1000), requests.map((v) => new Date(v).toISOString()).join(","));
    requests.length = 0;
    await s1.click();
    ok("Switch on: comparison previous day, two comparison curves with values", await end(async () => (await s1.getAttribute("aria-checked")) === "true" && (await attr("k1", "data-comparison-kind")) === "previous_day" && +(await attr("k1", "data-comparison-points")) > 20, 10000), `${await attr("k1", "data-comparison-points")}`);
    ok("Switch on: comparison values of the previous day are loaded", await end(async () => requests.some((v) => Math.abs(v - shift(today, "day", -1)) < 1000), 5000), requests.map((v) => new Date(v).toISOString()).join(","));
    ok("Switch on: state saved in the dashboard (server)", await end(async () => (await layout("k1")).comparison === true, 5000));
    const leg = page.locator('[data-tile-id="k1"] .comparison-legend');
    const yesterday = berlin(shift(today, "day", -1), { day: "2-digit", month: "2-digit", year: "numeric" });
    ok("Legend: dashed = previous day with actual date, comparison value and difference per series", await end(async () => (await leg.locator(".comparison-header").innerText()).includes("Gestrichelt: Vortag") && (await leg.locator(".comparison-header").innerText()).includes(yesterday)
      && (await leg.locator(".comparison-entry").count()) === 2 && (await leg.locator("[data-difference]").count()) === 2, 8000), await leg.innerText());
    ok("Legend: comparison value carries date and time of yesterday", /\d\d:\d\d/.test(await leg.locator(".comparison-entry").first().innerText()) && (await leg.locator(".comparison-entry").first().innerText()).includes(yesterday), await leg.locator(".comparison-entry").first().innerText());
    {
      const bb = await k("k1").boundingBox();
      // The axis always spans the whole day, so a fixed hover position can lie in the future (shortly after midnight there is
      // no current value there, only the comparison, and so no difference). Hover from the left edge to the right edge and take
      // the first position where a current value exists; the expectations stay the same.
      const full = (tip) => !!tip && tip.includes(yesterday) && /Differenz [+−]\d/.test(tip) && tip.indexOf("Temperatur 1 (Vortag)") > tip.indexOf("Temperatur 1");
      let tip;
      for (const f of [0.35, 0.05, 0.12, 0.2, 0.28, 0.45, 0.55, 0.65, 0.75, 0.85, 0.95]) {
        await page.mouse.move(bb.x + bb.width * f, bb.y + bb.height * 0.45);
        tip = await end(async () => { const t = await page.locator('[data-tile-id="k1"] .chart > div:not(:first-child)').allInnerTexts(); return t.find((x) => x.includes("(Vortag)")); }, 2500);
        if (full(tip)) break;
      }
      ok("Tooltip: current value, comparison value with the actual date of yesterday, and difference", full(tip), String(tip));
      await page.mouse.move(0, 0);
    }
    await page.reload(); await page.waitForSelector('[data-tile-id="k1"] .chart');
    ok("After reload the comparison stays on", await end(async () => (await toggle("k1", "Temperatur und Leistung").getAttribute("aria-checked")) === "true" && (await attr("k1", "data-comparison")) === "yes", 5000));
    // Fixed choice is remembered when switching off and on
    await page.getByRole("button", { name: "Menü Diagramm Temperatur und Leistung" }).click();
    ok("Menu for time range Tag: all four fixed comparisons", await menuEntry(page, "Fest gegen Vortag").isVisible() && await menuEntry(page, "Fest gegen Vorjahr").isVisible());
    await menuEntry(page, "Fest gegen Vorwoche").click();
    ok("Fixed against previous week", await end(async () => (await attr("k1", "data-comparison-kind")) === "previous_week", 5000));
    await toggle("k1", "Temperatur und Leistung").click();
    ok("Switch off: comparison gone, legend gone, saved", await end(async () => (await attr("k1", "data-comparison")) === "no" && (await page.locator('[data-tile-id="k1"] .comparison-legend').count()) === 0 && (await layout("k1")).comparison === false, 5000));
    await toggle("k1", "Temperatur und Leistung").click();
    ok("On again: the fixed choice previous week is remembered", await end(async () => (await attr("k1", "data-comparison-kind")) === "previous_week" && (await layout("k1")).comparison === "previous_week", 5000));
    // Time range month: only matching comparisons, previous week is raised
    await page.getByRole("radio", { name: "Monat", exact: true }).click();
    ok("Month: previous week does not fit, chart compares with the previous month and says so", await end(async () => (await attr("k1", "data-comparison-kind")) === "previous_month" && (await attr("k1", "data-comparison-raised")) === "yes"
      && (await page.locator('[data-tile-id="k1"] [data-raised="yes"]').innerText()).includes("Vorwoche passt nicht zum Zeitbereich, daher Vormonat"), 8000));
    ok("Month: label names the effective comparison", await page.locator('[data-tile-id="k1"] .badge', { hasText: "gegen Vormonat" }).isVisible());
    await page.getByRole("button", { name: "Menü Diagramm Temperatur und Leistung" }).click();
    ok("Month: menu offers only previous month and previous year as fixed, “wie Dashboard” names previous month", (await menuEntry(page, "Fest gegen Vortag").count()) === 0 && (await menuEntry(page, "Fest gegen Vorwoche").count()) === 0
      && await menuEntry(page, "Fest gegen Vormonat").isVisible() && await menuEntry(page, "Fest gegen Vorjahr").isVisible() && await menuEntry(page, "Vergleich wie Dashboard (Vormonat)").isVisible());
    await page.keyboard.press("Escape");
    ok("Month: comparison values in hourly metrics like the current curve", await end(async () => (await attr("k1", "data-level")) === "hour" && (await attr("k1", "data-comparison-level")) === "hour" && +(await attr("k1", "data-comparison-points")) > 100, 10000));
    // Missing comparison data: humidity has only 50 hours of history
    await toggle("k5", "Nur Feuchte").click();
    ok("No comparison data (previous year, last selected): clear note instead of error", await end(async () => (await page.locator('[data-tile-id="k5"] .comparison-legend').getAttribute("data-comparison-empty")) === "yes"
      && (await page.locator('[data-tile-id="k5"] .comparison-empty').innerText()).startsWith("Keine Vergleichsdaten für Vorjahr"), 10000), await page.locator('[data-tile-id="k5"] .comparison-legend').innerText().catch(() => ""));
    ok("No comparison data: no error text in the tile", (await page.locator('[data-tile-id="k5"] .error-text').count()) === 0);
    // Consumption bars with comparison (week against previous week)
    await page.getByRole("radio", { name: "Woche", exact: true }).click();
    await page.getByRole("button", { name: "Menü Diagramm Energie" }).click();
    await menuEntry(page, "Alle Reihen als Balken (Verbrauch)").click();
    await toggle("k2", "Energie").click();
    ok("Bars with comparison previous week: comparison bar per day, legend with difference", await end(async () => (await attr("k2", "data-comparison-kind")) === "previous_week" && +(await attr("k2", "data-bar-comparison")) >= 7 && +(await attr("k2", "data-comparison-points")) >= 1
      && (await page.locator('[data-tile-id="k2"] .comparison-entry [data-difference]').count()) === 1, 10000), `${await attr("k2", "data-bar-comparison")} ${await page.locator('[data-tile-id="k2"] .comparison-legend').innerText().catch(() => "")}`);
    {
      await k("k2").scrollIntoViewIfNeeded(); await page.waitForTimeout(300);   // the mouse only reaches visible spots
      const bb = await k("k2").boundingBox();
      // Monday (first section of the week, in every current week with a current bar): drawing area without axis labels on the left
      await page.mouse.move(bb.x + 56 + (bb.width - 72) * 0.07, bb.y + bb.height * 0.6);
      const tip = await end(async () => { const t = await page.locator('[data-tile-id="k2"] .chart > div:not(:first-child)').allInnerTexts(); return t.find((x) => x.includes("(Vorwoche)")); }, 5000);
      ok("Bar tooltip: comparison bar with its actual day and difference", !!tip && /Differenz [+−]\d/.test(tip) && /\w\w\., \d\d\.\d\d\.\d{4}/.test(tip.split("(Vorwoche)")[1] ?? ""), String(tip) + " " + (await page.locator('[data-tile-id="k2"] .chart > div:not(:first-child)').allInnerTexts()).join("|"));
      await page.mouse.move(0, 0);
    }
    // Phone: switch reachable (44 px), no overflow
    {
      const t = await browser.newContext({ viewport: { width: 375, height: 812 }, locale: "de-DE", timezoneId: "Europe/Berlin" });
      const pg = await t.newPage();
      await pg.goto(BASIS + `/#/dashboard/${uid}?range=day`); await pg.waitForSelector('[data-tile-id="k1"] .chart canvas');
      const sb = await pg.locator('[data-tile-id="k1"]').getByRole("switch").boundingBox();
      const w = await pg.evaluate(() => [document.documentElement.scrollWidth, innerWidth]);
      ok("375 px: comparison switch at least 44 px high, no horizontal overflow", sb && sb.height >= 44 && w[0] <= w[1], `${JSON.stringify(sb)} ${w}`);
      await t.close();
    }
    await ctx.close();
    // Screenshots (only with --comparison-images <folder> or COMPARISON_IMAGES)
    const VB = arg("--comparison-images") || process.env.COMPARISON_IMAGES;
    if (VB) {
      const { mkdirSync } = await import("node:fs"); mkdirSync(VB, { recursive: true });
      const id2 = await initialState();
      const ds = await j("/api/dashboards"), vid = ds.find((d) => d.name === "Vergleich").id, ub = ds.find((d) => d.name === "Übersicht");
      // Übersicht: k1 with comparison, k2 Energie as consumption bars with comparison
      await sj("PUT", `/api/dashboards/${ub.id}`, { name: ub.name, layout: { ...ub.layout, tiles: ub.layout.tiles.map((x) => (x.id === "k1" ? { ...x, comparison: true } : x.id === "k2" ? { ...x, comparison: true, wide: true, seriesList: x.seriesList.map((r) => ({ ...r, kind: "consumption" })) } : x)) } });
      const vd = ds.find((d) => d.name === "Vergleich");
      const setK4 = (an) => sj("PUT", `/api/dashboards/${vid}`, { name: vd.name, layout: { ...vd.layout, tiles: vd.layout.tiles.map((x) => ({ ...x, comparison: an, title: "Temperatur heute" })) } });
      const image = async (name, b, h, hash, prev = null, full = false, selection = null) => {
        const c3 = await browser.newContext({ viewport: { width: b, height: h }, locale: "de-DE", timezoneId: "Europe/Berlin", deviceScaleFactor: 1 });
        await c3.addInitScript(() => { try { localStorage.setItem("metr.theme", "tahini"); localStorage.setItem("metr.style", "open"); } catch { /* ok */ } });
        const pg = await c3.newPage();
        await pg.goto(BASIS + "/#/" + hash); await pg.waitForSelector(".chart canvas"); await pg.waitForTimeout(2500);
        if (prev) await prev(pg);
        if (selection) await pg.locator(selection).screenshot({ path: `${VB}/${name}.png` });
        else await pg.screenshot({ path: `${VB}/${name}.png`, fullPage: full });
        await c3.close();
      };
      const show = (sel) => async (pg) => { await pg.locator(sel).scrollIntoViewIfNeeded(); await pg.waitForTimeout(400); };
      const tip = (sel, x, y) => async (pg) => { await pg.locator(sel).scrollIntoViewIfNeeded(); const bb = await pg.locator(sel + " .chart").boundingBox(); await pg.mouse.move(bb.x + bb.width * x, bb.y + bb.height * y); await pg.waitForTimeout(700); };
      await setK4(false);
      await image("1-tag-comparison-aus", 1280, 800, `dashboard/${vid}?range=day&comparison=previous_day`);
      await setK4(true);
      await image("2-tag-comparison-previous_day-an", 1280, 800, `dashboard/${vid}?range=day&comparison=previous_day`);
      await image("3-two-seriesList-comparison", 1280, 900, `dashboard/${ub.id}?range=day&comparison=previous_day`, show('[data-tile-id="k1"]'), false);
      await image("4-tooltip-two-seriesList", 1280, 900, `dashboard/${ub.id}?range=day&comparison=previous_day`, tip('[data-tile-id="k1"]', 0.38, 0.4));
      await image("5-verbrauchsbalken-previous_week", 1280, 900, `dashboard/${ub.id}?range=week&comparison=previous_week`, tip('[data-tile-id="k2"]', 0.42, 0.6));
      await image("6-month-previous_day-raised", 1280, 800, `dashboard/${vid}?range=month&comparison=previous_day`);
      await image("7-phone-tag-comparison", 375, 812, `dashboard/${vid}?range=day&comparison=previous_day`, null, true);
      await image("8-phone-tooltip", 375, 812, `dashboard/${vid}?range=day&comparison=previous_day`, tip('[data-tile-id="k4"]', 0.5, 0.4));
      void id2;
      console.log("Comparison screenshots in", VB);
    }
  }

  if (group("Consumption and cost: bars per grid, comparison, fixed price, cost metrics, total row, set counter, phone, styles")) {
    const id = await initialState();
    const e3 = id["Energie 3"], f5 = id["Feuchte 5"];
    await sj("PATCH", `/api/series/${e3}`, { price_kind: "fixed", price_fixed: 0.32 });
    const now = Date.now(), prevMonth = shift(periodStart(now, "month"), "month", -1);
    const { ctx, page } = await newValue(1440, 900, `dashboard?range=month&start=${dateText(prevMonth)}&comparison=previous_month`);
    const k = (kid) => page.locator(`[data-tile-id="${kid}"] .chart`);
    const attr = (kid, a) => k(kid).getAttribute(a);
    await page.goto(BASIS + `/#/dashboard?range=month&start=${dateText(prevMonth)}&comparison=previous_month`); await page.waitForSelector('[data-tile-id="k2"] .chart canvas');
    ok("Counter as line (as before): no bars", (await attr("k2", "data-bar")) === "0");
    await page.locator(`[data-tile-id="k2"] .chip[data-series="${e3}"]`).click();
    ok("Series menu offers line, bars consumption (recommended) and bars cost", await menuEntry(page, "Balken: Verbrauch (empfohlen)").isVisible() && await menuEntry(page, "Balken: Kosten").isVisible() && await menuEntry(page, "Linie").isVisible());
    await menuEntry(page, "Balken: Verbrauch (empfohlen)").click();
    ok("Bars consumption: grid automatically per day (month), bars for the days", await end(async () => (await attr("k2", "data-bar")) === "1" && (await attr("k2", "data-interval")) === "day" && +(await attr("k2", "data-bar-number")) >= 28, 15000), `${await attr("k2", "data-interval")} ${await attr("k2", "data-bar-number")}`);
    ok("Appearance per series is saved in the dashboard (server)", await end(async () => (await j("/api/dashboards"))[0].layout.tiles.find((x) => x.id === "k2").seriesList[0].kind === "consumption", 5000));
    {   // Bar total equals server calculation
      const endMonth = periodStart(now, "month");
      const v = await j(`/api/consumption?seriesList=${e3}&start=${encodeURIComponent(new Date(prevMonth).toISOString())}&end=${encodeURIComponent(new Date(endMonth).toISOString())}&interval=month`);
      ok("Consumption of the previous month comes from the database (one month section, sum > 0)", v.seriesList[e3].table_rows.length === 1 && v.seriesList[e3].table_rows[0][1] > 0, JSON.stringify(v.seriesList[e3].table_rows));
    }
    await page.getByRole("button", { name: "Menü Diagramm Energie" }).click();
    await menuEntry(page, "Vergleich wie Dashboard (Vormonat)").click();
    ok("Comparison previous month as a second, paler bar series", await end(async () => +(await attr("k2", "data-bar-comparison")) >= 28 && (await attr("k2", "data-comparison-kind")) === "previous_month", 15000), String(await attr("k2", "data-bar-comparison")));
    await page.getByLabel("Raster der Balken Energie").selectOption("week");
    ok("Grid selectable: per week", await end(async () => (await attr("k2", "data-interval")) === "week" && +(await attr("k2", "data-bar-number")) >= 4 && +(await attr("k2", "data-bar-number")) <= 6, 10000), `${await attr("k2", "data-interval")} ${await attr("k2", "data-bar-number")}`);
    await page.getByLabel("Raster der Balken Energie").selectOption("auto");
    {
      // First wait until the chart draws per day again (otherwise it redraws after hovering and the tooltip disappears),
      // then move the mouse anew in every attempt: the tooltip appears only on a mouse movement over the finished chart.
      await end(async () => (await attr("k2", "data-interval")) === "day" && +(await attr("k2", "data-bar-number")) >= 28 && +(await attr("k2", "data-bar-comparison")) >= 28, 15000);
      let attempt = 0;
      const tip = await end(async () => {
        const bb = await k("k2").boundingBox(), dx = (attempt++ % 2) * 6;
        await page.mouse.move(bb.x + bb.width * 0.5, bb.y + bb.height * 0.5); await page.mouse.move(bb.x + bb.width * 0.55 + dx, bb.y + bb.height * 0.5);
        const t = await page.locator('[data-tile-id="k2"] .chart > div:not(:first-child)').allInnerTexts(); return t.find((x) => /je Tag/.test(x) && /Verbrauch [\d.,]+ kWh/.test(x));
      }, 10000, 400);
      ok("Tooltip: day with weekday, “je Tag”, consumption in kWh, comparison", !!tip && /^\w\w\., \d\d\.\d\d\.\d{4}/.test(tip) && /\(Vormonat\)/.test(tip), String(tip));
      await page.mouse.move(0, 0);
    }
    await page.locator(`[data-tile-id="k2"] .chip[data-series="${e3}"]`).click();
    await menuEntry(page, "Balken: Kosten").click();
    ok("Bars cost: axis and legend in euros", await end(async () => (await attr("k2", "data-bar-kind")) === "cost" && (await page.locator(`[data-tile-id="k2"] .chip[data-series="${e3}"]`).innerText()).includes("(€)"), 8000));
    // Cost metrics: today, week, month, year, comparison per selection; values like the API
    const kk = await end(async () => (await page.locator(".cost-metric").count()) === 4, 10000);
    // The counter runs live (test device, costs grow steadily) and the tiles load only every 60 s: reload the page, read the page value between
    // two server queries. It must lie in between (costs only grow), regardless of how long the previous steps took.
    const api0 = await j("/api/cost/metrics?comparison=previous_month");
    await page.reload(); await page.waitForSelector(".cost-metric");
    await end(async () => (await page.locator(".cost-metric").count()) === 4, 10000);
    const monthTile = page.locator('.cost-metric[data-period="month"]');
    const pageNet = +(await monthTile.getAttribute("data-net"));
    const api = await j("/api/cost/metrics?comparison=previous_month");
    ok("Cost metrics: four tiles, month in euros like the server calculation, comparison previous month", kk && pageNet >= api0.periods[2].net - 0.005 && pageNet <= api.periods[2].net + 0.005 && (await monthTile.innerText()).includes("€") && (await monthTile.getAttribute("data-back")) === "1 month", JSON.stringify([api0.periods[2].net, pageNet, api.periods[2].net]) + " " + await monthTile.innerText());
    ok("Cost today against yesterday when comparison is previous day", await (async () => { await page.getByLabel("Vergleich", { exact: true }).selectOption("previous_day"); return end(async () => (await page.locator('.cost-metric[data-period="today"]').getAttribute("data-back")) === "1 day" && (await page.locator('.cost-metric[data-period="today"]').innerText()).includes("gestern"), 8000); })());
    await page.getByLabel("Vergleich", { exact: true }).selectOption("previous_month");
    // Table: cost in the time range per counter with price, total row
    const total = page.locator("tfoot .total-row");
    ok("Table: column cost in the time range and total row in euros", await end(async () => (await total.isVisible()) && /\d,\d\d €/.test(await total.innerText()) && +(await total.getAttribute("data-total-cost")) > 0, 8000), await total.innerText().catch(() => ""));
    ok("Gauges: cost not applicable", (await page.locator(`tr[data-series="${id["Temperatur 1"]}"] td[data-cost]`).innerText()) === "nicht anwendbar");
    // Tile menu: all series as bars; gauge as bars: mean per section
    await page.getByRole("button", { name: "Menü Diagramm Temperatur und Leistung" }).click();
    await menuEntry(page, "Alle Reihen als Balken (Verbrauch)").click();
    ok("Gauges as bars: mean per day, both series", await end(async () => (await attr("k1", "data-bar")) === "2" && +(await attr("k1", "data-bar-number")) >= 20, 10000), `${await attr("k1", "data-bar")} ${await attr("k1", "data-bar-number")}`);
    await ctx.close();

    // Settings › Series: price, set counter and price, change type
    const s2 = await newValue(1440, 900, "settings/seriesList"), p2 = s2.page;
    await p2.waitForSelector(`tr[data-series="${e3}"]`);
    ok("Series table shows the price per counter", (await p2.locator(`tr[data-series="${e3}"] td[data-price]`).innerText()).includes("0,32 € je kWh"), await p2.locator(`tr[data-series="${e3}"] td[data-price]`).innerText());
    await p2.getByRole("button", { name: "Menü Reihe Energie 3" }).click();
    await menuEntry(p2, "Zähler und Preis …").click();
    const dialog = p2.getByRole("dialog");
    ok("Dialog counter and price: note on the daily counter, fixed price 0,32", await dialog.getByText("Tageszähler mit Rücksetzung um Mitternacht wird erkannt", { exact: false }).isVisible() && (await dialog.getByRole("radio", { name: "Fest", exact: true }).getAttribute("aria-checked")) === "true" && (await dialog.getByLabel("Euro je kWh").inputValue()) === "0,32");
    await dialog.getByLabel("Euro je kWh").fill("0,3549");
    await dialog.getByRole("button", { name: "Speichern" }).click();
    ok("Fixed price with decimal comma saved (0,3549 € je kWh)", await end(async () => (await j(`/api/series/${e3}`)).price_fixed === 0.3549, 5000));
    await p2.getByRole("button", { name: "Menü Reihe Energie 3" }).click();
    await menuEntry(p2, "Zähler und Preis …").click();
    await dialog.getByRole("radio", { name: "Aus Preisreihe", exact: true }).click();
    await dialog.locator("select").selectOption({ label: "Leistung 2 (W)" });
    ok("Price from series: unit cent or euro selectable, note on the current hour", await dialog.getByRole("radio", { name: "Cent je kWh" }).isVisible() && await dialog.getByRole("radio", { name: "Euro je kWh" }).isVisible() && await dialog.getByText("keine Vorschau", { exact: false }).isVisible());
    await dialog.getByRole("radio", { name: "Euro je kWh" }).click();
    await dialog.getByRole("button", { name: "Speichern" }).click();
    ok("Price series saved (series and unit euro)", await end(async () => { const r = await j(`/api/series/${e3}`); return r.price_kind === "series" && r.price_series === +id["Leistung 2"] && r.price_unit === "eur"; }, 5000));
    await sj("PATCH", `/api/series/${e3}`, { price_kind: "fixed", price_fixed: 0.32 });
    await p2.getByRole("button", { name: "Menü Reihe Feuchte 5" }).click();
    await menuEntry(p2, "Als Zähler führen").click();
    ok("Type via menu: humidity as counter (existing values re-evaluated)", await end(async () => (await j(`/api/series/${f5}`)).kind === "counter" && (await p2.locator(`tr[data-series="${f5}"] td[data-kind]`).innerText()) === "Zähler", 8000));
    await p2.getByRole("button", { name: "Menü Reihe Feuchte 5" }).click();
    await menuEntry(p2, "Als Momentwert führen").click();
    ok("Type back to gauge", await end(async () => (await j(`/api/series/${f5}`)).kind === "gauge", 8000));
    await p2.goto(BASIS + "/#/settings/metadata"); await p2.waitForSelector("#m-title");
    ok("Metadata: note on the type", await p2.getByText("Tageszähler mit Rücksetzung um Mitternacht wird erkannt", { exact: false }).isVisible());
    // Record as counter from the topic tree
    await p2.goto(BASIS + "/#/topics"); await p2.waitForSelector('[data-topic="source-c/18/total"]');
    await p2.locator('[data-topic="source-c/18/total"]').click({ button: "right" });
    await menuEntry(p2, "Als Zähler aufzeichnen").click();
    ok("Record topic as counter: series with type counter", await end(async () => (await j("/api/series")).some((r) => r.topic === "source-c/18/total" && r.kind === "counter"), 8000));
    await s2.ctx.close();

    // Phone: cost metrics and bars without horizontal scrolling
    for (const width of [375, 390]) {
      const t = await newValue(width, 812, `dashboard?range=month&start=${dateText(prevMonth)}`);
      await sj("PATCH", `/api/series/${e3}`, { price_kind: "fixed", price_fixed: 0.32 });
      await t.page.reload(); await t.page.waitForSelector(".cost-metric");
      const w = await t.page.evaluate(() => [document.documentElement.scrollWidth, innerWidth]);
      ok(`${width} px: cost metrics visible, no overflow`, w[0] <= w[1] && (await t.page.locator(".cost-metric").count()) === 4, String(w));
      await t.ctx.close();
    }
    // All styles and themes: bars with comparison render without page errors
    {
      const d = (await j("/api/dashboards")).find((x) => x.name === "Übersicht");
      d.layout.tiles = d.layout.tiles.map((x) => (x.id === "k2" ? { ...x, comparison: true, wide: true, seriesList: x.seriesList.map((r) => ({ ...r, kind: "consumption" })) } : x));
      await sj("PUT", `/api/dashboards/${d.id}`, { name: d.name, layout: d.layout });
      for (const style of ["open", "glass", "tiles"]) for (const theme of ["tahini", "anthrazit", "cherry"]) {
        const c2 = await browser.newContext({ viewport: { width: 1280, height: 800 }, locale: "de-DE", timezoneId: "Europe/Berlin" });
        await c2.addInitScript(([th, st]) => { try { localStorage.setItem("metr.theme", th); localStorage.setItem("metr.style", st); } catch { /* ok */ } }, [theme, style]);
        const pg = await c2.newPage(); let pageError = "";
        pg.on("pageerror", (e) => { pageError = e.message; });
        await pg.goto(BASIS + `/#/dashboard/${d.id}?range=month&start=${dateText(prevMonth)}&comparison=previous_month`); await pg.waitForSelector('[data-tile-id="k2"] .chart canvas');
        const good = await end(async () => +(await pg.locator('[data-tile-id="k2"] .chart').getAttribute("data-bar-number")) >= 28 && +(await pg.locator('[data-tile-id="k2"] .chart').getAttribute("data-bar-comparison")) >= 28, 10000);
        ok(`${style}/${theme}: bars with previous month, cost metrics, no page errors`, good && (await pg.locator(".cost-metric").count()) === 4 && !pageError, pageError);
        await c2.close();
      }
    }
    // Screenshots (only with --cost-images <folder> or COST_IMAGES)
    const KB = arg("--cost-images") || process.env.COST_IMAGES;
    if (KB) {
      const { mkdirSync } = await import("node:fs"); mkdirSync(KB, { recursive: true });
      const d = (await j("/api/dashboards")).find((x) => x.name === "Übersicht");
      const image = async (name, b, h, hash, style = "open", theme = "tahini", prev = null, full = false) => {
        const c3 = await browser.newContext({ viewport: { width: b, height: h }, locale: "de-DE", timezoneId: "Europe/Berlin", deviceScaleFactor: 1 });
        await c3.addInitScript(([th, st]) => { try { localStorage.setItem("metr.theme", th); localStorage.setItem("metr.style", st); } catch { /* ok */ } }, [theme, style]);
        const pg = await c3.newPage();
        await pg.goto(BASIS + "/#/" + hash); await pg.waitForSelector(".app-main h1"); await pg.waitForTimeout(3000);
        if (prev) await prev(pg);
        await pg.screenshot({ path: `${KB}/${name}.png`, fullPage: full });
        await c3.close();
      };
      const tooltip = async (pg) => { const bb = await pg.locator('[data-tile-id="k2"] .chart').boundingBox(); await pg.mouse.move(bb.x + bb.width * 0.47, bb.y + bb.height * 0.55); await pg.waitForTimeout(700); };
      const monthHash = `dashboard/${d.id}?range=month&start=${dateText(prevMonth)}&comparison=previous_month`;
      await image("month-consumption-bar-previous_month", 1440, 900, monthHash, "open", "tahini", async (pg) => { await pg.locator('[data-tile-id="k2"]').scrollIntoViewIfNeeded(); await tooltip(pg); });
      await image("month-consumption-bar-previous_month-tiles", 1440, 900, monthHash, "tiles", "cherry", async (pg) => { await pg.locator('[data-tile-id="k2"]').scrollIntoViewIfNeeded(); });
      await image("month-consumption-bar-previous_month-glass", 1440, 900, monthHash, "glass", "anthrazit", async (pg) => { await pg.locator('[data-tile-id="k2"]').scrollIntoViewIfNeeded(); });
      await image("cost-metrics-und-total", 1440, 900, monthHash, "open", "tahini", null, true);
      {   // Year: cost per month against previous year
        const l = structuredClone(d.layout); l.tiles = l.tiles.map((x) => (x.id === "k2" ? { ...x, title: "Energie Kosten", seriesList: x.seriesList.map((r) => ({ ...r, kind: "cost" })) } : x));
        await sj("PUT", `/api/dashboards/${d.id}`, { name: d.name, layout: l });
        await image("year-cost-bar-previous_year", 1440, 900, `dashboard/${d.id}?range=year&comparison=previous_year`, "open", "ivory", async (pg) => { await pg.locator('[data-tile-id="k2"]').scrollIntoViewIfNeeded(); });
        await sj("PUT", `/api/dashboards/${d.id}`, { name: d.name, layout: d.layout });
      }
      await image("setting-price-fixed", 1440, 900, "settings/seriesList", "open", "tahini", async (pg) => { await pg.getByRole("button", { name: "Menü Reihe Energie 3" }).click(); await menuEntry(pg, "Zähler und Preis …").click(); await pg.waitForTimeout(500); });
      {   // Price series for the picture: price of the current hour in cents per kWh
        const b0 = (await j("/api/broker"))[0];
        const pr = await sj("POST", "/api/selection", { broker_id: b0.id, pattern: "source-d/price/0/total" });
        await sj("PATCH", `/api/series/${pr.series_id}`, { name: "Strompreis laufende Stunde", unit: "ct/kWh" });
        await sj("PATCH", `/api/series/${e3}`, { price_kind: "series", price_series: pr.series_id, price_unit: "ct" });
      }
      await image("setting-price-aus-series", 1440, 900, "settings/seriesList", "open", "tahini", async (pg) => { await pg.getByRole("button", { name: "Menü Reihe Energie 3" }).click(); await menuEntry(pg, "Zähler und Preis …").click(); await pg.getByRole("dialog").getByRole("radio", { name: "Aus Preisreihe", exact: true }).click(); await pg.waitForTimeout(500); });
      await sj("PATCH", `/api/series/${e3}`, { price_kind: "fixed", price_fixed: 0.32 });
      await image("phone-month-bar-cost", 390, 844, monthHash, "open", "tahini", null, true);
      await image("phone-month-bar-tiles", 390, 844, monthHash, "tiles", "anthrazit", null, true);
      console.log("Cost screenshots in", KB);
    }
    await sj("PATCH", `/api/series/${e3}`, { price_kind: "none" });
  }
  if (group("Finish: selection, saving per browser, installation default, no flicker, all values legible in all themes and styles")) {
    const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
    const page = await ctx.newPage();
    const finish = () => page.evaluate(() => [document.documentElement.dataset.finish, localStorage.getItem("metr.finish") ?? ""].join(","));
    try {
      await sj("PUT", "/api/appearance", { defaultValue: "tahini", style: "open", finish: "instrument" });
      await page.goto(BASIS + "/#/settings/appearance");
      ok("Installation default is Messgerät, without own choice", await end(async () => (await finish()) === "instrument,"));
      ok("four values to choose from, default labeled", await end(async () => (await page.locator("[data-finish-choice]").count()) === 4 && /Standard/.test(await page.locator('[data-finish-choice="instrument"]').innerText()), 5000));   // wait: the page renders after the data attribute is set
      await page.locator('[data-finish-choice="layers"]').click();
      ok("Choice takes effect immediately and applies to this browser", await end(async () => (await finish()) === "layers,layers") && (await page.locator('[data-finish-choice="layers"]').getAttribute("aria-checked")) === "true");
      // No flicker: the attribute is set by the head script before any module runs (readyState interactive comes before the modules)
      await page.addInitScript(() => { document.addEventListener("readystatechange", () => { if (document.readyState === "interactive") window.__finishEarly = document.documentElement.dataset.finish; }); });
      await page.reload();
      ok("no flicker: browser choice is set before the first module", (await end(() => page.evaluate(() => window.__finishEarly))) === "layers");
      await sj("PUT", "/api/appearance", { defaultValue: "tahini", finish: "material" });
      await page.reload();
      ok("Precedence: own choice over new installation default", await end(async () => (await finish()) === "layers,layers"));
      await page.getByRole("button", { name: "Eigene Wahl entfernen" }).click();
      ok("without own choice the installation default applies (Material)", await end(async () => (await finish()) === "material,"));
      await page.reload();
      ok("Default without flicker from the <html> tag", (await end(() => page.evaluate(() => window.__finishEarly))) === "material");
      await page.locator('[data-finish-choice="flat"]').click();
      await page.getByRole("button", { name: "Als Standard für alle setzen" }).click();
      ok("Saved as default for all (server)", await end(async () => (await j("/api/appearance")).finish === "flat"));
      await page.goto(BASIS + "/#/settings/appearance/designer");
      await page.locator('[data-designer-finish="material"]').click();
      ok("Theme designer: choice of finish affects the preview", await end(async () => (await finish()) === "material,material"));
      // Legibility: all four values in all themes and styles on the dashboard; text against the surface it sits on
      await sj("PUT", "/api/appearance", { defaultValue: "tahini", style: "open", finish: "instrument" });
      await page.evaluate(() => localStorage.removeItem("metr.finish"));
      await page.goto(BASIS + "/#/dashboard"); await end(() => page.locator(".metric").count());
      const THEMES = ["tahini", "anthrazit", "pomelo", "chocolate", "cherry", "ivory"], STYLES = ["open", "glass", "tiles"], FINISH = ["flat", "layers", "material", "instrument"];
      const poor = [];
      await page.addStyleTag({ content: "*, *::before, *::after { transition: none !important; animation: none !important; }" });   // measurement without color transitions
      for (const th of THEMES) for (const st of STYLES) for (const w of FINISH) {
        await page.evaluate(([th, st, w]) => { const d = document.documentElement; d.dataset.theme = th; d.dataset.style = st; d.dataset.finish = w; }, [th, st, w]);
        await wait(120);
        const f = await page.evaluate(() => {
          const color = (x) => { const c = document.createElement("canvas").getContext("2d"); c.fillStyle = "#000"; c.fillStyle = x; c.fillRect(0, 0, 1, 1); return [...c.getImageData(0, 0, 1, 1).data]; };
          const lum = ([r, g, b]) => [r, g, b].map((v) => { v /= 255; return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }).reduce((s, v, i) => s + v * [0.2126, 0.7152, 0.0722][i], 0);
          const k = (a, b) => { const [p, q] = [lum(a), lum(b)].sort((m, n) => n - m); return (p + 0.05) / (q + 0.05); };
          const root = getComputedStyle(document.documentElement), v = (n, el = document.documentElement) => getComputedStyle(el).getPropertyValue(n).trim();
          // Surface under an element: first opaque background color of the ancestors; glass (partially opaque) does not count (there the derivation checks the blended colors)
          const surface = (el) => { for (let e = el; e; e = e.parentElement) { const c = color(getComputedStyle(e).backgroundColor); if (c[3] === 255) return c; if (c[3] > 0) return null; } return color(v("--base")); };
          const aus = [];
          const check = (name, el, min = 4.5, bg) => { if (!el || !el.offsetParent) return; const g = bg ?? surface(el); if (!g) return; const x = k(color(getComputedStyle(el).color), g); if (x < min) aus.push(`${name} ${x.toFixed(2)}`); };
          for (const s of [".metric-value", ".metric-label", ".metric-meta > span", ".metric-unit", ".status-row .badge", ".sidebar a", ".button-primary", "h1", ".tab"]) document.querySelectorAll(s).forEach((el, i) => i < 2 && check(s, el));
          const w = document.documentElement.dataset.finish;
          if (w === "material") {   // Gradients: text against both ends
            for (const n of ["--depth-accent-top", "--depth-accent-bottom"]) { check("Button on " + n, document.querySelector(".button-primary"), 4.5, color(root.getPropertyValue(n))); check("selected menu button on " + n, document.querySelector('.sidebar a[aria-current="page"]'), 4.5, color(root.getPropertyValue(n))); }
            for (const n of ["--depth-menu-top", "--depth-menu-bottom"]) check("menu button on " + n, document.querySelector('.sidebar a:not([aria-current="page"])'), 4.5, color(root.getPropertyValue(n)));
          }
          if (w === "layers" && !document.documentElement.dataset.style.match(/glas|kacheln/)) check("axis text on the plate", document.querySelector(".metric-label"), 4.5, color(root.getPropertyValue("--depth-plate")));
          return aus;
        });
        if (f.length) poor.push(`${th}/${st}/${w}: ${f.join(", ")}`);
      }
      ok("all four finishes in 6 themes and 3 styles: text at least 4,5:1", poor.length === 0, poor.slice(0, 6).join(" | "));
    } finally {
      await sj("PUT", "/api/appearance", { defaultValue: "tahini", style: "open", finish: "instrument" });
      await ctx.close();
    }
  }

  if (group("No concrete assets, only Berlin time, no password in the UI")) {
    const { ctx, page } = await newValue();
    let everything = "";
    for (const h of ["dashboard", "topics", "settings/broker", "settings/ingest", "settings/seriesList", "settings/metadata", "settings/retention", "settings/system"]) {
      await page.goto(BASIS + "/#/" + h); await page.waitForSelector(".app-main h1"); await page.waitForTimeout(500);
      everything += await page.evaluate(() => document.body.innerText + " " + [...document.querySelectorAll("input,textarea")].map((i) => i.value + " " + (i.placeholder || "")).join(" "));
    }
    const hit = everything.match(/ems-?esp|loxone|loxberry|miniserver|192\.168\.|\bUTC\b|\bGMT\b|[+-]00:00/gi);
    ok("no concrete assets, addresses or UTC in texts and prefilled values", !hit, String(hit));
    await ctx.close();
  }
  // Theme screenshots (only with --images <folder>): dashboard with chart, topics, settings/appearance, per theme, desktop and phone
  if (arg("--images") || process.env.IMAGES) {
    const { mkdirSync } = await import("node:fs");
    const target = arg("--images") || process.env.IMAGES; mkdirSync(target, { recursive: true });
    await initialState();
    // Plan: [style, theme, size, pages]; default open for all six themes, tiles for Ivory, Tahini, Cherry, one dialog each (color picker)
    const PAGES = { dashboard: "dashboard", topics: "topics", settings: "settings/appearance", "settings-broker": "settings/broker" };
    const plan = [];
    for (const st of ["open", "tiles"]) for (const th of ["tahini", "cherry", "ivory"]) { plan.push([st, th, "desktop", ["dashboard"]]); plan.push([st, th, "phone", ["dashboard"]]); }
    plan.push(["open", "anthrazit", "desktop", ["dashboard"]], ["open", "tahini", "desktop", ["scrolled", "color-picker"]], ["open", "tahini", "desktop", ["settings"]]);
    for (const [style, theme, gr, pages] of plan) {
      const [b, h] = gr === "desktop" ? [1440, 900] : [375, 812];
      const ctx = await browser.newContext({ viewport: { width: b, height: h }, locale: "de-DE", timezoneId: "Europe/Berlin", deviceScaleFactor: 1 });
      await ctx.addInitScript(([t, st]) => { try { localStorage.setItem("metr.theme", t); localStorage.setItem("metr.style", st); } catch { /* ok */ } }, [theme, style]);
      const page = await ctx.newPage();
      for (const name of pages) {
        if (name === "scrolled") {
          await page.goto(BASIS + "/#/dashboard"); await page.waitForSelector(".chart canvas");
          await page.evaluate(() => window.scrollTo(0, 420)); await page.waitForTimeout(600);
          await page.screenshot({ path: `${target}/${style}-${theme}-${gr}-scrolled.png` }); continue;
        }
        if (name === "color-picker") {
          await page.goto(BASIS + "/#/dashboard"); await page.waitForSelector(".chart canvas");
          await page.locator(".chip").first().click({ button: "right" }); await page.getByRole("menuitem", { name: "Farbe ändern" }).click();
          await page.waitForTimeout(400); await page.screenshot({ path: `${target}/${style}-${theme}-${gr}-dialog-color-picker.png` }); continue;
        }
        await page.goto(BASIS + "/#/" + PAGES[name]); await page.waitForSelector(".app-main h1");
        if (name === "dashboard") await page.waitForSelector(".chart canvas");
        await page.waitForTimeout(1200);
        await page.screenshot({ path: `${target}/${style}-${theme}-${gr}-${name}.png`, fullPage: name !== "dashboard" || gr === "desktop" });
      }
      await ctx.close();
    }
    console.log("Screenshots in", target);
  }
  // Theme designer screenshots (only with --designer-images <folder> or DESIGNER_IMAGES): designer desktop and phone, an own theme in open and tiles
  const DB = arg("--designer-images") || process.env.DESIGNER_IMAGES;
  if (DB) {
    const { mkdirSync } = await import("node:fs");
    const { derive, themeCss } = await import("../src/theme/derivation.mjs");
    mkdirSync(DB, { recursive: true });
    await initialState();
    const f = { base: "#EEF2F7", card: "#14213D", accent: "#FCA311" }, id = "custom-acceptance1";
    for (const e of (await j("/api/appearance")).customThemes) await j(`/api/appearance/customThemes/${e.id}`, { method: "DELETE" });
    await sj("POST", "/api/appearance/customThemes", { id, name: "Nordlicht", ...f, css: themeCss(id, derive(f), { glassFromBase: true }) });
    const image = async (name, b, h, hash, style, theme, prev) => {
      const ctx = await browser.newContext({ viewport: { width: b, height: h }, locale: "de-DE", timezoneId: "Europe/Berlin", deviceScaleFactor: 1 });
      await ctx.addInitScript(([t, st]) => { try { if (t) localStorage.setItem("metr.theme", t); localStorage.setItem("metr.style", st); } catch { /* ok */ } }, [theme, style]);
      const page = await ctx.newPage();
      await page.goto(BASIS + "/#/" + hash); await page.waitForSelector(".app-main h1");
      if (hash === "dashboard") await page.waitForSelector(".chart canvas");
      if (prev) await prev(page);
      await page.waitForTimeout(1200);
      await page.screenshot({ path: `${DB}/${name}.png`, fullPage: true });
      await ctx.close();
    };
    const palette = async (page) => { await page.locator("[data-palette-group]").selectOption("ocean"); await page.locator("[data-palette]").nth(3).click(); await page.locator('[data-color-choose="accent"]').click(); };
    await image("designer-desktop", 1440, 900, "settings/appearance/designer", "open", null, palette);
    await image("designer-phone", 375, 812, "settings/appearance/designer", "open", null, palette);
    await image("designer-hex", 1440, 900, "settings/appearance/designer", "open", null, async (page) => {
      await page.locator('[data-hex="accent"]').fill("c0ffee"); await page.locator('[data-hex="accent"]').press("Enter");
      await page.locator('[data-hex="base"]').fill("#12G456"); await page.locator('[data-level="accent"]').scrollIntoViewIfNeeded();
    });
    await image("custom-theme-open-dashboard", 1440, 900, "dashboard", "open", id);
    await image("custom-theme-tiles-dashboard", 1440, 900, "dashboard", "tiles", id);
    await image("custom-theme-open-appearance", 1440, 900, "settings/appearance", "open", id);
    await image("custom-theme-tiles-phone", 375, 812, "dashboard", "tiles", id);
    await j(`/api/appearance/customThemes/${id}`, { method: "DELETE" });
    console.log("Designer screenshots in", DB);
  }
} finally { await browser.close(); }

console.log(`\n${passed} passed, ${error} failed`);
process.exit(error ? 1 : 0);
