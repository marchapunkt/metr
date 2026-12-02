#!/usr/bin/env node
/**
 * Bedienmuster in Englisch: die gebaute Oberfläche mit Browser-Sprache en-US an einer Installation ohne METR_LANGUAGE.
 * Prüft je Seite, Menü und Dialog, dass keine deutschen Reste sichtbar sind (Text, aria-label, title, placeholder, Optionen),
 * Zahlen-, Datums- und Zeitformat nach Sprache, den Sprachwechsel ohne Neuladen und den CSV-Export (Trenn- und Dezimalzeichen).
 * Nutzerdaten (Topics, Reihen-, Dashboard- und Diagrammnamen) zählen nicht als Oberflächentext.
 *   node dev/englisch-test.mjs --api <URL> [--bilder <Ordner>]
 * Exit 0 = alle bestanden, 1 = Fehlschlag, 2 = Aufruffehler. Aufruf durch tests/test_oberflaeche.py (baut Stack und Daten auf).
 */
import { chromium } from "playwright";
import { mkdir, readFile } from "node:fs/promises";
import { deutscheReste } from "./deutsch-erkennen.mjs";

const arg = (n) => { const i = process.argv.indexOf(n); return i > 0 ? process.argv[i + 1] : undefined; };
const API = arg("--api")?.replace(/\/$/, ""), BILDER = arg("--bilder");
if (!API) { console.error("Aufruf: node dev/englisch-test.mjs --api <URL> [--bilder <Ordner>]"); process.exit(2); }
let bestanden = 0, fehler = 0;
const ok = (name, bed, info = "") => { if (bed) { bestanden++; console.log("  bestanden:", name); } else { fehler++; console.log("  FEHLGESCHLAGEN:", name, info); } };
const warte = (ms) => new Promise((r) => setTimeout(r, ms));
async function bis(fn, ms = 15000, schritt = 250) {
  const ende = Date.now() + ms;
  for (;;) { try { const v = await fn(); if (v) return v; } catch { /* erneut */ } if (Date.now() > ende) return false; await warte(schritt); }
}
const j = async (pfad) => { const r = await fetch(API + pfad); if (!r.ok) throw new Error(`${pfad}: ${r.status}`); return r.json(); };
if (BILDER) await mkdir(BILDER, { recursive: true });
const bild = async (page, name) => { if (BILDER) await page.screenshot({ path: `${BILDER}/${name}.png`, fullPage: false }); };

// ---------- Nutzerdaten: kommen nicht aus den Wörterbüchern und bleiben in jeder Sprache gleich ----------
const daten = new Set();
for (const r of await j("/api/reihen")) for (const x of [r.name, r.topic, r.feld, r.einheit, r.raum, r.beschreibung, ...(r.tags ?? [])]) if (x) daten.add(String(x));
for (const d of await j("/api/dashboards")) { daten.add(d.name); for (const k of d.layout?.kacheln ?? []) daten.add(k.titel); }
for (const b of await j("/api/broker")) {
  daten.add(b.name); daten.add(b.host);
  try { for (const t of (await j(`/api/broker/${b.id}/baum`)).topics) { daten.add(t.topic); for (const s of t.topic.split("/")) daten.add(s); for (const f of Object.keys(t.felder ?? {})) daten.add(f); if (t.wert) daten.add(String(t.wert)); } } catch { /* ohne Baum */ }
}
const nutzer = [...daten].filter((x) => x.length > 1).sort((a, b) => b.length - a.length);
const ohneDaten = (t) => { let s = t; for (const x of nutzer) s = s.split(x).join(" "); return s; };

/** Sichtbarer Oberflächentext der Seite: Text, Beschriftungen für Hilfstechnik, Tooltips, Platzhalter und Auswahl-Optionen. */
const sichtbar = (page, wurzel = "body") => page.evaluate((w) => {
  const el = document.querySelector(w); if (!el) return "";
  const teile = [el.innerText];
  for (const x of el.querySelectorAll("[aria-label],[title],[placeholder]")) for (const a of ["aria-label", "title", "placeholder"]) { const v = x.getAttribute(a); if (v) teile.push(v); }
  for (const o of el.querySelectorAll("option")) teile.push(o.textContent ?? "");
  for (const d of el.querySelectorAll("dialog[open]")) teile.push(d.innerText);
  return teile.join("\n");
}, wurzel);
async function ohneDeutsch(page, name, wurzel = "body") {
  const text = ohneDaten(await sichtbar(page, wurzel));
  const reste = deutscheReste(text);
  // Fundstellen zur Fehlersuche: die Zeilen mit Resten
  const zeilen = reste.length ? text.split("\n").filter((z) => deutscheReste(z).length).slice(0, 6).join(" | ") : "";
  ok(`${name}: keine deutschen Reste`, reste.length === 0, `${reste.join(", ")} in: ${zeilen}`);
}

const browser = await chromium.launch();
try {
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: "en-US", timezoneId: "UTC", acceptDownloads: true });
  const page = await ctx.newPage();
  page.on("pageerror", (e) => ok("keine Seitenfehler", false, e.message));
  await page.goto(API + "/#/dashboard");
  await page.waitForSelector(".app");
  await page.waitForSelector(".kachel .diagramm", { timeout: 20000 }).catch(() => {});

  console.log("\nSprache aus dem Browser (Installation ohne METR_LANGUAGE)");
  ok("html lang ist en", (await page.evaluate(() => document.documentElement.lang)) === "en");
  const links = await page.locator(".seitenleiste nav a").allInnerTexts();
  ok("Menü: Dashboard, Topics, Settings", links.map((t) => t.trim()).join(",") === "Dashboard,Topics,Settings", links.join(","));
  ok("Seitentitel englisch", /^Dashboard – METR$/.test(await page.title()), await page.title());

  console.log("\nDashboard");
  await bis(async () => (await page.locator(".kennzahl-wert").count()) > 0, 15000);
  await bis(async () => /\d/.test(await page.locator("#stand").innerText()), 15000);
  const stand = await page.locator("#stand").innerText();
  ok("Uhrzeit im 12-Stunden-Format (en-US)", /^\d{1,2}:\d{2}:\d{2}\s?(AM|PM)$/.test(stand.trim()), stand);
  const werte = await page.locator(".kennzahl-wert").allInnerTexts();
  ok("Kennzahlen mit Dezimalpunkt oder on/off", werte.length > 0 && werte.every((w) => w === "–" || /^(on|off)$/.test(w) || /^−?[\d,]+(\.\d+)?( \S+)?$/.test(w)), werte.join(" | "));
  ok("Kennzahlen ohne Dezimalkomma", werte.every((w) => !/\d,\d{1,2}( |$)/.test(w)), werte.join(" | "));
  await ohneDeutsch(page, "Dashboard");
  await bild(page, "dashboard-en");
  // Zeiträume: Monat und Woche in englischer Schreibweise
  await page.locator('[data-zeitraum="monat"]').click();
  ok("Monat: englischer Monatsname", await bis(async () => /^[A-Z][a-z]+ \d{4}$/.test((await page.locator(".zeitleiste-text").innerText()).trim()), 5000), await page.locator(".zeitleiste-text").innerText());
  await page.locator('[data-zeitraum="woche"]').click();
  const woche = await bis(async () => { const t = (await page.locator(".zeitleiste-text").innerText()).trim(); return /^W\d{1,2} \d{4}, [A-Z][a-z]{2} \d{1,2}, \d{4} to [A-Z][a-z]{2} \d{1,2}, \d{4}$/.test(t) && t; }, 5000);
  ok("Woche: W<n> <Jahr>, Datum to Datum", !!woche, await page.locator(".zeitleiste-text").innerText());
  await ohneDeutsch(page, "Dashboard, Zeitleiste Woche");
  await page.locator('[data-zeitraum="24h"]').click();
  // Kachelmenü und Reihenmenü
  const kachel = page.locator(".kachel").first();
  await kachel.locator(".kachel-kopf .knopf-icon").last().click();
  await page.waitForSelector(".menue");
  await ohneDeutsch(page, "Kachelmenü", ".menue");
  ok("Kachelmenü: Export as CSV", (await page.locator(".menue").innerText()).includes("Export as CSV"));
  await page.keyboard.press("Escape");
  await kachel.locator(".chip").first().click();
  await page.waitForSelector(".menue");
  await ohneDeutsch(page, "Reihenmenü", ".menue");
  await page.keyboard.press("Escape");
  // Neues Dashboard: Dialog
  await page.locator(".tab-neu").click();
  await page.waitForSelector("dialog[open]");
  ok("Dialog Neues Dashboard englisch", (await page.locator("dialog[open] h2").innerText()) === "New dashboard");
  await ohneDeutsch(page, "Dialog Neues Dashboard", "dialog[open]");
  await page.keyboard.press("Escape");

  console.log("\nCSV-Export nach Sprache");
  const csvLaden = async () => {
    await kachel.locator(".kachel-kopf .knopf-icon").last().click();
    const [dl] = await Promise.all([page.waitForEvent("download", { timeout: 15000 }), page.getByRole("menuitem", { name: "Export as CSV" }).click()]);
    return { url: dl.url(), text: await readFile(await dl.path(), "utf8") };
  };
  const c1 = await csvLaden();
  ok("CSV-Adresse: Komma, Punkt, Sprache en", /trenner=komma/.test(c1.url) && /dezimal=punkt/.test(c1.url) && /sprache=en/.test(c1.url), c1.url);
  const z1 = c1.text.replace(/^﻿/, "").split("\n");
  ok("CSV en: Kopf englisch, durch Komma getrennt", /^Time \(/.test(z1[0]) && z1[0].includes(","), z1[0]);
  ok("CSV en: Dezimalpunkt", z1.slice(1, 50).some((z) => /,-?\d+\.\d+/.test(z)) && !z1.slice(1, 50).some((z) => /;\d+,\d+/.test(z)), z1.slice(1, 3).join(" | "));
  ok("CSV en: keine deutschen Reste im Kopf", deutscheReste(ohneDaten(z1[0])).length === 0, z1[0]);

  console.log("\nTopics");
  await page.goto(API + "/#/topics");
  await page.waitForSelector(".baum-zeile[data-blatt='ja']", { timeout: 20000 });
  await ohneDeutsch(page, "Topics");
  await page.locator(".baum-zeile[data-blatt='ja'] .baum-aktion .knopf-icon").first().click();
  await page.waitForSelector(".menue");
  await ohneDeutsch(page, "Topic-Menü", ".menue");
  await page.keyboard.press("Escape");
  await page.locator("input[type=search]").fill("x");
  await ohneDeutsch(page, "Topics mit Filter");
  await page.locator("input[type=search]").fill("");

  console.log("\nSettings");
  for (const u of ["broker", "eingang", "homeassistant", "reihen", "metadaten", "aufbewahrung", "system", "darstellung"]) {
    await page.goto(API + "/#/settings/" + u);
    await page.waitForSelector(".settings-inhalt .panel h2");
    await bis(async () => !(await page.locator("[role=status]").filter({ hasText: /Loading/ }).count()), 5000);
    await ohneDeutsch(page, "Settings › " + u);
    if (u === "system") await bild(page, "einstellungen-system-en");
  }
  // Broker anlegen: Dialog und Fehlermeldung der API in Englisch
  await page.goto(API + "/#/settings/broker");
  await page.getByRole("button", { name: "Add broker" }).click();
  await page.waitForSelector("dialog[open]");
  await ohneDeutsch(page, "Dialog Add broker", "dialog[open]");
  await page.keyboard.press("Escape");
  // Home Assistant verbinden: Dialog mit Prüfung (keine Adresse erreichbar: Fehlermeldung der API in Englisch)
  await page.goto(API + "/#/settings/homeassistant");
  await page.getByRole("button", { name: "Connect Home Assistant" }).first().click();
  await page.waitForSelector("dialog[open]");
  await page.locator("dialog[open] input").nth(1).fill("http://127.0.0.1:9");
  await page.locator("dialog[open] input[type=password]").fill("x".repeat(40));
  await page.getByRole("button", { name: "Test connection" }).click();
  await bis(async () => (await page.locator("dialog[open] [data-pruefung=fehler]").count()) > 0, 15000);
  await ohneDeutsch(page, "Dialog Connect Home Assistant", "dialog[open]");
  await page.keyboard.press("Escape");
  const fehlerText = await page.evaluate(async () => { const r = await fetch("/api/reihen/987654", { headers: { "accept-language": "en" } }); return (await r.json()).detail ?? ""; });
  ok("API-Fehlertext englisch", typeof fehlerText === "string" && fehlerText.length > 0 && deutscheReste(fehlerText).length === 0, fehlerText);

  console.log("\nSprachwechsel ohne Neuladen (Settings › Darstellung)");
  await page.goto(API + "/#/settings/darstellung");
  await page.waitForSelector("[data-sprache-wahl]");
  await bild(page, "einstellungen-darstellung-en");
  await page.evaluate(() => { window.__ohneNeuladen = 1; });
  await page.locator('[data-sprache-wahl="de"]').click();
  ok("Wechsel auf Deutsch: lang de, Überschrift Sprache", await bis(async () => (await page.evaluate(() => document.documentElement.lang)) === "de" && (await page.locator("#sprache-titel").innerText()) === "Sprache", 3000));
  ok("Menü sofort deutsch (Darstellung)", (await page.locator(".untermenue a[aria-current=page]").innerText()) === "Darstellung");
  ok("kein Neuladen", (await page.evaluate(() => window.__ohneNeuladen)) === 1);
  ok("Wahl gespeichert (metr.sprache)", (await page.evaluate(() => localStorage.getItem("metr.sprache"))) === "de");
  await page.goto(API + "/#/dashboard");
  await page.waitForSelector("#stand");
  ok("Deutsch: Uhrzeit 24 Stunden", await bis(async () => /^\d{2}:\d{2}:\d{2}$/.test((await page.locator("#stand").innerText()).trim()), 5000), await page.locator("#stand").innerText());
  await page.goto(API + "/#/settings/darstellung");
  await page.waitForSelector("[data-sprache-wahl]");
  await page.locator('[data-sprache-wahl=""]').click();
  ok("Zurück auf Installation: Browser-Sprache en", await bis(async () => (await page.evaluate(() => document.documentElement.lang)) === "en" && (await page.locator("#sprache-titel").innerText()) === "Language", 3000));
  ok("eigene Wahl entfernt", (await page.evaluate(() => localStorage.getItem("metr.sprache"))) === null);
  // CSV-Format wählbar: Semikolon in Englisch
  await page.locator("[data-csv-trenner]").selectOption("semikolon");
  await page.goto(API + "/#/dashboard");
  await page.waitForSelector(".kachel .diagramm");
  const c2 = await csvLaden();
  const k2 = c2.text.replace(/^﻿/, "").split("\n")[0];
  ok("CSV mit gewähltem Semikolon", /trenner=semikolon/.test(c2.url) && k2.includes(";") && /^Time \(/.test(k2), k2);
  await page.evaluate(() => localStorage.removeItem("metr.csv"));

  console.log("\nDesigner");
  await page.goto(API + "/#/settings/darstellung/designer");
  await page.waitForSelector("#designer-titel");
  ok("Designer-Titel englisch", (await page.locator("#designer-titel").innerText()) === "Custom theme");
  const gruppen = await page.locator("select option").allInnerTexts();
  ok("Palettengruppen englisch", gruppen.includes("Sunset and warmth") && gruppen.includes("Ocean and cool"), gruppen.join(","));
  await ohneDeutsch(page, "Designer");
  { const k = await page.locator("main").innerText(); ok("Designer: Kontrastwerte mit Dezimalpunkt", /\d\.\d:1/.test(k) && !/\d,\d:1/.test(k), k.match(/.{0,12}:1.{0,6}/)?.[0] ?? "kein Kontrastwert"); }
  await bild(page, "designer-en");
  ok("Palettenname übersetzt (Clear Modern)", (await page.locator('[data-palette="klar-modern"] .paletten-name').count()) === 0 || (await page.locator('[data-palette="klar-modern"] .paletten-name').innerText()) === "Clear Modern");
  await ctx.close();

  console.log("\nTelefon");
  const tel = await browser.newContext({ viewport: { width: 390, height: 844 }, locale: "en-US", timezoneId: "UTC", isMobile: true, hasTouch: true });
  const p2 = await tel.newPage();
  await p2.goto(API + "/#/dashboard");
  await p2.waitForSelector(".app");
  await p2.waitForSelector(".kachel .diagramm", { timeout: 20000 }).catch(() => {});
  ok("Telefon: kein waagrechtes Scrollen", await p2.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
  await ohneDeutsch(p2, "Telefon Dashboard");
  await bild(p2, "telefon-dashboard-en");
  await p2.goto(API + "/#/topics");
  await p2.waitForSelector(".baum", { timeout: 20000 });
  await ohneDeutsch(p2, "Telefon Topics");
  await bild(p2, "telefon-topics-en");
  await tel.close();
} catch (e) { fehler++; console.log("  FEHLGESCHLAGEN: Ablauf", e.message); }
finally { await browser.close(); }
console.log(`\n${bestanden} bestanden, ${fehler} fehlgeschlagen`);
process.exit(fehler ? 1 : 0);
