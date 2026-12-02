#!/usr/bin/env node
/**
 * Screenshots für das öffentliche README: baut eine Wegwerf-Instanz mit erfundenen Beispieldaten auf und nimmt fünf PNG-Bilder auf.
 *
 *   node web/dev/screenshots.mjs <ausgabeordner> [--behalten]
 *
 * Bilder (englische Oberfläche, Zeitzone Europe/Berlin):
 *   dashboard.png      Dashboard „Home“ mit Kennzahlen und vier Diagrammen, Breite 1280
 *   comparison.png     Dashboard „Comparison“: Diagramme mit Zeitraumvergleich (7 Tage gegen Vorwoche), Breite 1280
 *   topics.png         Topic-Baum der Seite „Topics“ mit ausgewählten Topics, Breite 1280
 *   theme-designer.png Theme-Designer (Settings › Appearance › Theme designer), Breite 1280
 *   mobile.png         Dashboard am Telefon, Breite 390
 *
 * Ablauf (dieselbe Technik wie tests/run.sh, tests/stack.sh und tests/test_oberflaeche.py):
 *   1. Container mit Präfix mqttstat-test-shots (Datenbank, MQTT-Broker) über tests/stack.sh starten.
 *   2. Oberfläche bauen, falls web/dist fehlt (npm ci nur, wenn node_modules fehlt).
 *   3. web/dev/screenshots-daten.py init: Schema der Wegwerf-Datenbank neu aufsetzen.
 *   4. Collector und API (uvicorn, Oberfläche aus web/dist, METR_LANGUAGE=en) als Prozesse starten.
 *   5. web/dev/screenshots-daten.py befuellen: Broker, Reihen, 15 Tage Verlauf, Preisreihe, zwei Dashboards.
 *   6. Live-Werte per MQTT senden (damit der Topic-Baum gefüllt ist), Seiten aufrufen, Bilder speichern.
 *   7. Prozesse beenden und Container entfernen (stack.sh down), auch nach einem Fehler.
 *
 * Idempotent: Container und Datenbank werden vor jedem Lauf neu aufgesetzt; Bilder werden überschrieben.
 * Exit 0 = fünf Bilder geschrieben, 1 = Fehler bei der Aufnahme, 2 = Aufruf- oder Umgebungsfehler (Docker, Python, Build).
 *
 * Umgebung (alle optional): METR_TEST_DOCKER (Standard „sudo -n docker“), METR_TEST_VENV (Python-Umgebung der Tests),
 *   SHOTS_APP_PORT (Standard 58895), SHOTS_DB_PORT (55832), SHOTS_MQTT_PORT (51983), SHOTS_PRAEFIX (mqttstat-test-shots).
 *
 * Bei Designänderungen anzupassen:
 *   - Seitenwahl: HASH_* und die Routen unten (src/router.ts: dashboard, topics, settings/darstellung/designer).
 *   - Elemente werden über Rollen und sichtbare englische Texte gewählt (BEREIT_*, Text „Theme designer“ usw.); ändert sich eine
 *     Beschriftung in src/texte/en.ts, die Konstante TEXT_* anpassen.
 *   - Das Bild „topics“ klappt Ebenen des Topic-Baums über den Text der Zeilen auf (AUFKLAPPEN).
 *   - Beispieldaten, Reihen- und Dashboardnamen stehen in web/dev/screenshots-daten.py (REIHEN, befuellen).
 *   - Wartezeiten: Diagramme gelten als fertig, wenn alle Canvas-Elemente der Kacheln Pixel haben und 1,5 s nichts mehr lädt.
 */
import { chromium } from "playwright";
import { spawn, spawnSync } from "node:child_process";
import { existsSync, mkdirSync } from "node:fs";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { sende } from "./mqtt-senden.mjs";

const WEB = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const PROJEKT = resolve(WEB, "..");
const E = process.env;
const PRAEFIX = E.SHOTS_PRAEFIX ?? "mqttstat-test-shots";
const DB_PORT = E.SHOTS_DB_PORT ?? "55832", MQTT_PORT = E.SHOTS_MQTT_PORT ?? "51983", APP_PORT = E.SHOTS_APP_PORT ?? "58895";
const COLLECTOR_PORT = String(+APP_PORT + 1);
const DB_URL = `postgresql://test:test@127.0.0.1:${DB_PORT}/test`;
const MQTT = `127.0.0.1:${MQTT_PORT}`;
const API = `http://127.0.0.1:${APP_PORT}`;
const stackEnv = { ...E, METR_TEST_PREFIX: PRAEFIX, METR_TEST_DB_PORT: DB_PORT, METR_TEST_MQTT_PORT: MQTT_PORT };

const ausgabe = process.argv[2], behalten = process.argv.includes("--behalten");
if (!ausgabe || ausgabe.startsWith("--")) { console.error("Aufruf: node web/dev/screenshots.mjs <ausgabeordner> [--behalten]"); process.exit(2); }
const ZIEL = resolve(ausgabe);

const warte = (ms) => new Promise((r) => setTimeout(r, ms));
const log = (...a) => console.log("[screenshots]", ...a);
class Umgebungsfehler extends Error {}
async function bis(fn, ms, was) {
  const ende = Date.now() + ms;
  for (;;) { try { const v = await fn(); if (v) return v; } catch { /* erneut */ } if (Date.now() > ende) throw new Umgebungsfehler("Zeitüberschreitung: " + was); await warte(300); }
}
const lauf = (cmd, args, opt = {}) => spawnSync(cmd, args, { encoding: "utf8", cwd: PROJEKT, env: stackEnv, ...opt });

const kinder = [];
function starte(name, cmd, args, env, logDatei) {
  const p = spawn(cmd, args, { cwd: PROJEKT, env, stdio: ["ignore", "pipe", "pipe"] });
  let ende = "";
  for (const s of [p.stdout, p.stderr]) s.on("data", (d) => { ende = (ende + d).slice(-3000); });
  p.on("exit", (c) => { if (c) log(`${name} beendet mit ${c}: ${ende.slice(-600)}`); });
  kinder.push(p);
  return p;
}

let browser, live, tmp;
async function aufraeumen() {
  clearInterval(live);
  try { await browser?.close(); } catch { /* egal */ }
  for (const p of kinder) { try { p.kill("SIGTERM"); } catch { /* egal */ } }
  await warte(800);
  for (const p of kinder) { try { if (p.exitCode === null) p.kill("SIGKILL"); } catch { /* egal */ } }
  if (!behalten) lauf("bash", [join(PROJEKT, "tests/stack.sh"), "down"]);
  if (tmp) await rm(tmp, { recursive: true, force: true });
}

let rc = 0;
try {
  mkdirSync(ZIEL, { recursive: true });
  tmp = await mkdtemp(join(tmpdir(), PRAEFIX + "-"));

  // 1. Container
  log("Container starten");
  lauf("bash", [join(PROJEKT, "tests/stack.sh"), "down"]);   // frischer Zustand, auch nach einem abgebrochenen Lauf
  const up = lauf("bash", [join(PROJEKT, "tests/stack.sh"), "up"]);
  if (up.status !== 0) throw new Umgebungsfehler("stack.sh up schlug fehl: " + up.stdout + up.stderr);

  // 2. Oberfläche
  if (!existsSync(join(WEB, "node_modules"))) {
    log("npm ci");
    if (lauf("npm", ["ci", "--no-audit", "--no-fund"], { cwd: WEB }).status !== 0) throw new Umgebungsfehler("npm ci schlug fehl");
  }
  if (!existsSync(join(WEB, "dist/index.html"))) {
    log("npm run build");
    const b = lauf("npm", ["run", "build"], { cwd: WEB });
    if (b.status !== 0) throw new Umgebungsfehler("npm run build schlug fehl: " + (b.stdout + b.stderr).slice(-800));
  }

  // 3. Python-Umgebung der Tests (wie tests/run.sh)
  const venv = E.METR_TEST_VENV ?? join(E.TMPDIR ?? "/tmp", `mqtt-statistik-venv-${process.getuid()}`);
  const py = join(venv, "bin/python");
  if (!existsSync(py)) {
    if (lauf("python3", ["-m", "venv", venv]).status !== 0 || lauf(join(venv, "bin/pip"), ["install", "-q", "-r", "requirements.txt"]).status !== 0)
      throw new Umgebungsfehler("Python-Umgebung nicht aufbaubar");
  }
  const schluessel = join(tmp, "schluessel");
  const daten = join(WEB, "dev/screenshots-daten.py");
  await bis(() => lauf(py, ["-c", `import psycopg;psycopg.connect("${DB_URL}",connect_timeout=3).close()`]).status === 0, 90000, "Datenbank erreichbar");
  const init = lauf(py, [daten, "init", "--db", DB_URL, "--schluessel", schluessel]);
  if (init.status !== 0) throw new Umgebungsfehler("Datenbank-Init: " + init.stderr.slice(-800));

  // 4. Collector und API
  const env = { ...E, METR_DB_URL: DB_URL, METR_SECRET_KEY_FILE: schluessel, METR_LOGIN: "off", METR_MCP_NO_TOKEN: "on", METR_BASE_URL: "https://metr.example",
    METR_INGEST_DEFAULT_IPS: "192.0.2.7", METR_INGEST_URL: "http://192.0.2.10:8095", METR_UPDATE_CHECK: "aus", METR_TIMEZONE: "Europe/Berlin", METR_LANGUAGE: "en",
    METR_COLLECTOR_PORT: COLLECTOR_PORT, METR_COLLECTOR_URL: `http://127.0.0.1:${COLLECTOR_PORT}`, METR_POLL_SECONDS: "0.5", METR_MQTT_RETRY_MAX: "3", METR_APPLY_SCHEMA: "0",
    METR_WEB_DIST: join(WEB, "dist"), METR_MCP_EXTRA_HOSTS: `127.0.0.1:${APP_PORT}` };
  starte("Collector", py, ["-m", "app.collector"], env);
  starte("API", py, ["-m", "uvicorn", "app.api.main:app", "--host", "127.0.0.1", "--port", APP_PORT], env);
  await bis(async () => (await fetch(API + "/api/status")).ok, 40000, "API gestartet");

  // 5. Beispieldaten
  log("Beispieldaten anlegen");
  const bef = lauf(py, [daten, "befuellen", "--db", DB_URL, "--api", API, "--mqtt", MQTT]);
  if (bef.status !== 0) throw new Umgebungsfehler("Beispieldaten: " + (bef.stderr + bef.stdout).slice(-1200));
  const info = JSON.parse(bef.stdout.trim().split("\n").pop());
  const j = async (p) => (await fetch(API + p)).json();

  // 6. Live-Werte: ein Takt alle 2 s, Zähler und Messwerte setzen den Verlauf fort
  const l = { ...info.letzte };
  let n = 0;
  const takt = async () => {
    n++;
    l.meter += 0.004;
    const w = [[info.topics.living, (l.living + 0.1 * Math.sin(n / 5)).toFixed(2)], [info.topics.hp, String(Math.round(l.hp))],
      [info.topics.meter, l.meter.toFixed(3)], [info.topics.outdoor, (l.outdoor + 0.1 * Math.sin(n / 7)).toFixed(2)],
      [info.topics.solar, String(Math.round(l.solar))], [info.topics.price, l.price.toFixed(2)]];
    const baum = { "home/living-room/humidity": "47", "home/bedroom/temperature": "19.4", "home/bedroom/humidity": "51", "home/kitchen/temperature": "21.3",
      "home/heat-pump/state": "on", "home/heat-pump/flow-temperature": "34.5", "home/meter/voltage": "230.4", "home/meter/power": String(Math.round(l.hp + 180)),
      "home/outdoor/humidity": "78", "home/outdoor/wind-speed": "3.2", "home/solar/energy-today": "4.7", "home/garden/soil-moisture": "38" };
    for (const [t, p] of [...w, ...Object.entries(baum)]) await sende(MQTT, t, p).catch(() => {});
  };
  await takt();
  live = setInterval(() => { takt().catch(() => {}); }, 2000);
  await bis(async () => (await j(`/api/broker/${info.broker}/baum`)).topics.length >= 15, 30000, "Topics im Baum");
  await bis(async () => (await j(`/api/broker/${info.broker}`)).status === "verbunden", 30000, "Broker verbunden");
  const dash = Object.fromEntries((await j("/api/dashboards")).map((d) => [d.name, d.id]));

  // 7. Bilder
  browser = await chromium.launch();
  const neu = async (breite, hoehe, mobil = false) => {
    const ctx = await browser.newContext({ viewport: { width: breite, height: hoehe }, locale: "en-US", timezoneId: "Europe/Berlin", deviceScaleFactor: 1, isMobile: false, hasTouch: false, colorScheme: "light" });
    const page = await ctx.newPage();
    page.on("pageerror", (e) => { console.error("Seitenfehler:", e.message); rc = 1; });
    return { ctx, page };
  };
  /** Wartet, bis alle Diagramme der Seite gezeichnet sind und nichts mehr lädt. */
  const diagrammeBereit = async (page, erwartet) => {
    await page.waitForFunction((n) => {
      const d = [...document.querySelectorAll(".diagramm")];
      return d.length >= n && d.every((x) => { const c = x.querySelector("canvas"); return c && c.width > 0; });
    }, erwartet, { timeout: 30000 });
    await page.waitForTimeout(1500);
  };
  /** Setzt die Fensterhöhe auf die Seitenhöhe (höchstens `max`), damit Seitenleiste und Inhalt gleich hoch sind, und speichert das Bild. */
  const speichere = async (page, name, max = 1800) => {
    const breite = page.viewportSize().width;
    const h = await page.evaluate(() => Math.max(document.documentElement.scrollHeight, document.body.scrollHeight));
    await page.setViewportSize({ width: breite, height: Math.min(Math.max(h, 600), max) });
    await page.waitForTimeout(1200);
    await page.screenshot({ path: join(ZIEL, name + ".png") });
    log("geschrieben:", name + ".png");
  };

  {   // dashboard.png
    const { ctx, page } = await neu(1280, 900);
    await page.goto(`${API}/#/dashboard/${dash.Home}?zeitraum=7d`);
    await page.waitForSelector(".app");
    await diagrammeBereit(page, 4);
    await speichere(page, "dashboard", 2400);
    await ctx.close();
  }
  {   // comparison.png
    const { ctx, page } = await neu(1280, 900);
    await page.goto(`${API}/#/dashboard/${dash.Comparison}?zeitraum=7d&vergleich=vorwoche`);
    await page.waitForSelector(".app");
    await diagrammeBereit(page, 2);
    await speichere(page, "comparison", 1900);
    await ctx.close();
  }
  {   // topics.png
    const { ctx, page } = await neu(1280, 900);
    await page.goto(`${API}/#/topics`);
    await page.waitForSelector(".app-haupt h1");
    await page.waitForTimeout(3000);
    await speichere(page, "topics", 1300);
    await ctx.close();
  }
  {   // theme-designer.png
    const { ctx, page } = await neu(1280, 900);
    await page.goto(`${API}/#/settings/darstellung/designer`);
    await page.waitForSelector(".designer");
    await page.waitForTimeout(1000);
    await speichere(page, "theme-designer", 1300);
    await ctx.close();
  }
  {   // mobile.png
    const { ctx, page } = await neu(390, 844, true);
    await page.goto(`${API}/#/dashboard/${dash.Home}?zeitraum=7d`);
    await page.waitForSelector(".app");
    await diagrammeBereit(page, 1);
    await speichere(page, "mobile", 1700);
    await ctx.close();
  }
  log("fertig");
} catch (e) {
  console.error(e instanceof Umgebungsfehler ? "UMGEBUNGSFEHLER: " + e.message : "FEHLER: " + (e.stack ?? e));
  rc = e instanceof Umgebungsfehler ? 2 : 1;
} finally {
  await aufraeumen();
}
process.exit(rc);
