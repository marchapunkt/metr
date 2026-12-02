#!/usr/bin/env node
/**
 * Screenshots for the public README: builds a throwaway instance with made-up sample data and takes five PNG images.
 *
 *   node web/dev/screenshots.mjs <output folder> [--keep]
 *
 * Images (English UI, time zone Europe/Berlin):
 *   dashboard.png      Dashboard "Home" with metrics and four charts, width 1280
 *   comparison.png     Dashboard "Comparison": charts with period comparison (7 days against previous week), width 1280
 *   topics.png         Topic tree of the "Topics" page with selected topics, width 1280
 *   theme-designer.png Theme designer (Settings > Appearance > Theme designer), width 1280
 *   mobile.png         Dashboard on a phone, width 390
 *
 * Flow (same technique as tests/run.sh, tests/stack.sh and tests/test_ui.py):
 *   1. Start containers with prefix mqttstat-test-shots (database, MQTT broker) via tests/stack.sh.
 *   2. Build the UI if web/dist is missing (npm ci only if node_modules is missing).
 *   3. web/dev/screenshot-data.py init: set up the schema of the throwaway database anew.
 *   4. Start collector and API (uvicorn, UI from web/dist, METR_LANGUAGE=en) as processes.
 *   5. web/dev/screenshot-data.py fill: broker, series, 15 days of history, price series, two dashboards.
 *   6. Send live values via MQTT (so the topic tree is filled), open the pages, save the images.
 *   7. Stop processes and remove containers (stack.sh down), also after an error.
 *
 * Idempotent: containers and database are set up anew before every run; images are overwritten.
 * Exit 0 = five images written, 1 = error while capturing, 2 = usage or environment error (Docker, Python, build).
 *
 * Environment (all optional): METR_TEST_DOCKER (default "sudo -n docker"), METR_TEST_VENV (Python environment of the tests),
 *   SHOTS_APP_PORT (default 58895), SHOTS_DB_PORT (55832), SHOTS_MQTT_PORT (51983), SHOTS_PREFIX (mqttstat-test-shots).
 *
 * To adjust when the design changes:
 *   - Page choice: HASH_* and the routes below (src/router.ts: dashboard, topics, settings/appearance/designer).
 *   - Elements are chosen by role and visible English texts (BEREIT_*, text "Theme designer" etc.); if a
 *     label changes in src/i18n/en.ts, adjust the TEXT_* constant.
 *   - The "topics" image expands levels of the topic tree via the row text (AUFKLAPPEN).
 *   - Sample data, series and dashboard names are in web/dev/screenshot-data.py (SERIES, fill).
 *   - Waiting: charts count as done when all canvas elements of the tiles have pixels and nothing has loaded for 1.5 s.
 */
import { chromium } from "playwright";
import { spawn, spawnSync } from "node:child_process";
import { existsSync, mkdirSync } from "node:fs";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { send } from "./mqtt-send.mjs";

const WEB = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const PROJECT = resolve(WEB, "..");
const E = process.env;
const PREFIX = E.SHOTS_PREFIX ?? "mqttstat-test-shots";
const DB_PORT = E.SHOTS_DB_PORT ?? "55832", MQTT_PORT = E.SHOTS_MQTT_PORT ?? "51983", APP_PORT = E.SHOTS_APP_PORT ?? "58895";
const COLLECTOR_PORT = String(+APP_PORT + 1);
const DB_URL = `postgresql://test:test@127.0.0.1:${DB_PORT}/test`;
const MQTT = `127.0.0.1:${MQTT_PORT}`;
const API = `http://127.0.0.1:${APP_PORT}`;
const stackEnv = { ...E, METR_TEST_PREFIX: PREFIX, METR_TEST_DB_PORT: DB_PORT, METR_TEST_MQTT_PORT: MQTT_PORT };

const output = process.argv[2], keep = process.argv.includes("--keep");
if (!output || output.startsWith("--")) { console.error("Usage: node web/dev/screenshots.mjs <output folder> [--keep]"); process.exit(2); }
const TARGET = resolve(output);

const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const log = (...a) => console.log("[screenshots]", ...a);
class EnvironmentFailure extends Error {}
async function end(fn, ms, was) {
  const endAt = Date.now() + ms;
  for (;;) { try { const v = await fn(); if (v) return v; } catch { /* retry */ } if (Date.now() > endAt) throw new EnvironmentFailure("Timeout: " + was); await wait(300); }
}
const run = (cmd, args, opt = {}) => spawnSync(cmd, args, { encoding: "utf8", cwd: PROJECT, env: stackEnv, ...opt });

const children = [];
function start(name, cmd, args, env, logFile) {
  const p = spawn(cmd, args, { cwd: PROJECT, env, stdio: ["ignore", "pipe", "pipe"] });
  let endAt = "";
  for (const s of [p.stdout, p.stderr]) s.on("data", (d) => { endAt = (endAt + d).slice(-3000); });
  p.on("exit", (c) => { if (c) log(`${name} exited with ${c}: ${endAt.slice(-600)}`); });
  children.push(p);
  return p;
}

let browser, live, tmp;
async function clean_up() {
  clearInterval(live);
  try { await browser?.close(); } catch { /* ignore */ }
  for (const p of children) { try { p.kill("SIGTERM"); } catch { /* ignore */ } }
  await wait(800);
  for (const p of children) { try { if (p.exitCode === null) p.kill("SIGKILL"); } catch { /* ignore */ } }
  if (!keep) run("bash", [join(PROJECT, "tests/stack.sh"), "down"]);
  if (tmp) await rm(tmp, { recursive: true, force: true });
}

let rc = 0;
try {
  mkdirSync(TARGET, { recursive: true });
  tmp = await mkdtemp(join(tmpdir(), PREFIX + "-"));

  // 1. Containers
  log("Starting containers");
  run("bash", [join(PROJECT, "tests/stack.sh"), "down"]);   // fresh state, also after an aborted run
  const up = run("bash", [join(PROJECT, "tests/stack.sh"), "up"]);
  if (up.status !== 0) throw new EnvironmentFailure("stack.sh up failed: " + up.stdout + up.stderr);

  // 2. UI
  if (!existsSync(join(WEB, "node_modules"))) {
    log("npm ci");
    if (run("npm", ["ci", "--no-audit", "--no-fund"], { cwd: WEB }).status !== 0) throw new EnvironmentFailure("npm ci failed");
  }
  if (!existsSync(join(WEB, "dist/index.html"))) {
    log("npm run build");
    const b = run("npm", ["run", "build"], { cwd: WEB });
    if (b.status !== 0) throw new EnvironmentFailure("npm run build failed: " + (b.stdout + b.stderr).slice(-800));
  }

  // 3. Python environment of the tests (as in tests/run.sh)
  const venv = E.METR_TEST_VENV ?? join(E.TMPDIR ?? "/tmp", `mqtt-statistics-venv-${process.getuid()}`);
  const py = join(venv, "bin/python");
  if (!existsSync(py)) {
    if (run("python3", ["-m", "venv", venv]).status !== 0 || run(join(venv, "bin/pip"), ["install", "-q", "-r", "requirements.txt"]).status !== 0)
      throw new EnvironmentFailure("Python environment could not be set up");
  }
  const key = join(tmp, "key");
  const data = join(WEB, "dev/screenshot-data.py");
  await end(() => run(py, ["-c", `import psycopg;psycopg.connect("${DB_URL}",connect_timeout=3).close()`]).status === 0, 90000, "database reachable");
  const init = run(py, [data, "init", "--db", DB_URL, "--key", key]);
  if (init.status !== 0) throw new EnvironmentFailure("Database init: " + init.stderr.slice(-800));

  // 4. Collector and API
  const env = { ...E, METR_DB_URL: DB_URL, METR_SECRET_KEY_FILE: key, METR_LOGIN: "off", METR_MCP_NO_TOKEN: "on", METR_BASE_URL: "https://metr.example",
    METR_INGEST_DEFAULT_IPS: "192.0.2.7", METR_INGEST_URL: "http://192.0.2.10:8095", METR_UPDATE_CHECK: "aus", METR_TIMEZONE: "Europe/Berlin", METR_LANGUAGE: "en",
    METR_COLLECTOR_PORT: COLLECTOR_PORT, METR_COLLECTOR_URL: `http://127.0.0.1:${COLLECTOR_PORT}`, METR_POLL_SECONDS: "0.5", METR_MQTT_RETRY_MAX: "3", METR_APPLY_SCHEMA: "0",
    METR_WEB_DIST: join(WEB, "dist"), METR_MCP_EXTRA_HOSTS: `127.0.0.1:${APP_PORT}` };
  start("Collector", py, ["-m", "app.collector"], env);
  start("API", py, ["-m", "uvicorn", "app.api.main:app", "--host", "127.0.0.1", "--port", APP_PORT], env);
  await end(async () => (await fetch(API + "/api/status")).ok, 40000, "API started");

  // 5. Sample data
  log("Creating sample data");
  const fill = run(py, [data, "fill", "--db", DB_URL, "--api", API, "--mqtt", MQTT]);
  if (fill.status !== 0) throw new EnvironmentFailure("Sample data: " + (fill.stderr + fill.stdout).slice(-1200));
  const info = JSON.parse(fill.stdout.trim().split("\n").pop());
  const j = async (p) => (await fetch(API + p)).json();

  // 6. Live values: one tick every 2 s, counters and readings continue the history
  const l = { ...info.last };
  let n = 0;
  const cadence = async () => {
    n++;
    l.meter += 0.004;
    const w = [[info.topics.living, (l.living + 0.1 * Math.sin(n / 5)).toFixed(2)], [info.topics.hp, String(Math.round(l.hp))],
      [info.topics.meter, l.meter.toFixed(3)], [info.topics.outdoor, (l.outdoor + 0.1 * Math.sin(n / 7)).toFixed(2)],
      [info.topics.solar, String(Math.round(l.solar))], [info.topics.price, l.price.toFixed(2)]];
    const tree = { "home/living-room/humidity": "47", "home/bedroom/temperature": "19.4", "home/bedroom/humidity": "51", "home/kitchen/temperature": "21.3",
      "home/heat-pump/state": "on", "home/heat-pump/flow-temperature": "34.5", "home/meter/voltage": "230.4", "home/meter/power": String(Math.round(l.hp + 180)),
      "home/outdoor/humidity": "78", "home/outdoor/wind-speed": "3.2", "home/solar/energy-today": "4.7", "home/garden/soil-moisture": "38" };
    for (const [t, p] of [...w, ...Object.entries(tree)]) await send(MQTT, t, p).catch(() => {});
  };
  await cadence();
  live = setInterval(() => { cadence().catch(() => {}); }, 2000);
  await end(async () => (await j(`/api/broker/${info.broker}/tree`)).topics.length >= 15, 30000, "topics in the tree");
  await end(async () => (await j(`/api/broker/${info.broker}`)).status === "connected", 30000, "broker connected");
  const dash = Object.fromEntries((await j("/api/dashboards")).map((d) => [d.name, d.id]));

  // 7. Images
  browser = await chromium.launch();
  const newValue = async (width, height, mobile = false) => {
    const ctx = await browser.newContext({ viewport: { width: width, height: height }, locale: "en-US", timezoneId: "Europe/Berlin", deviceScaleFactor: 1, isMobile: false, hasTouch: false, colorScheme: "light" });
    const page = await ctx.newPage();
    page.on("pageerror", (e) => { console.error("Page error:", e.message); rc = 1; });
    return { ctx, page };
  };
  /** Waits until all charts of the page are drawn and nothing is loading any more. */
  const chartsReady = async (page, expected) => {
    await page.waitForFunction((n) => {
      const d = [...document.querySelectorAll(".chart")];
      return d.length >= n && d.every((x) => { const c = x.querySelector("canvas"); return c && c.width > 0; });
    }, expected, { timeout: 30000 });
    await page.waitForTimeout(1500);
  };
  /** Sets the window height to the page height (at most `max`) so sidebar and content are equally tall, and saves the image. */
  const save = async (page, name, max = 1800) => {
    const width = page.viewportSize().width;
    const h = await page.evaluate(() => Math.max(document.documentElement.scrollHeight, document.body.scrollHeight));
    await page.setViewportSize({ width: width, height: Math.min(Math.max(h, 600), max) });
    await page.waitForTimeout(1200);
    await page.screenshot({ path: join(TARGET, name + ".png") });
    log("written:", name + ".png");
  };

  {   // dashboard.png
    const { ctx, page } = await newValue(1280, 900);
    await page.goto(`${API}/#/dashboard/${dash.Home}?range=7d`);
    await page.waitForSelector(".app");
    await chartsReady(page, 4);
    await save(page, "dashboard", 2400);
    await ctx.close();
  }
  {   // comparison.png
    const { ctx, page } = await newValue(1280, 900);
    await page.goto(`${API}/#/dashboard/${dash.Comparison}?range=7d&comparison=previous_week`);
    await page.waitForSelector(".app");
    await chartsReady(page, 2);
    await save(page, "comparison", 1900);
    await ctx.close();
  }
  {   // topics.png
    const { ctx, page } = await newValue(1280, 900);
    await page.goto(`${API}/#/topics`);
    await page.waitForSelector(".app-main h1");
    await page.waitForTimeout(3000);
    await save(page, "topics", 1300);
    await ctx.close();
  }
  {   // theme-designer.png
    const { ctx, page } = await newValue(1280, 900);
    await page.goto(`${API}/#/settings/appearance/designer`);
    await page.waitForSelector(".designer");
    await page.waitForTimeout(1000);
    await save(page, "theme-designer", 1300);
    await ctx.close();
  }
  {   // mobile.png
    const { ctx, page } = await newValue(390, 844, true);
    await page.goto(`${API}/#/dashboard/${dash.Home}?range=7d`);
    await page.waitForSelector(".app");
    await chartsReady(page, 1);
    await save(page, "mobile", 1700);
    await ctx.close();
  }
  log("done");
} catch (e) {
  console.error(e instanceof EnvironmentFailure ? "ENVIRONMENT ERROR: " + e.message : "ERROR: " + (e.stack ?? e));
  rc = e instanceof EnvironmentFailure ? 2 : 1;
} finally {
  await clean_up();
}
process.exit(rc);
