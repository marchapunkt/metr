#!/usr/bin/env node
/**
 * Bedienmuster-Test: je Bedienmuster Assertionen gegen die gebaute Oberfläche an der echten API.
 *   node dev/bedienmuster-test.mjs --api <URL> --mqtt <host:port> [--stack <stack.sh>]
 * Erwartet einen laufenden Test-Stack mit Daten (Aufruf durch tests/test_oberflaeche.py, das ihn aufbaut und befüllt).
 * Exit 0 = alle Assertionen bestanden, 1 = Fehlschlag, 2 = Aufruf- oder Umgebungsfehler.
 */
import { chromium } from "playwright";
import { execFileSync } from "node:child_process";
import { readFile } from "node:fs/promises";
import { sende } from "./mqtt-senden.mjs";
import { linkerRand, tagesanfang, periodenAnfang, verschiebe, datumText } from "../src/fenster.ts";

const arg = (n) => { const i = process.argv.indexOf(n); return i > 0 ? process.argv[i + 1] : undefined; };
const API = arg("--api"), MQTT = arg("--mqtt"), STACK = arg("--stack");
if (!API || !MQTT) { console.error("Aufruf: node dev/bedienmuster-test.mjs --api <URL> --mqtt <host:port> [--stack <stack.sh>]"); process.exit(2); }
const DROSSEL = Number(process.env.BEDIENMUSTER_DROSSEL || 1);   // CPU throttling factor for the browser (development aid, simulates slow CI runners)
const BASIS = API.replace(/\/$/, "");
// Die Feldreihenfolge von <input type=date> bei Tastatureingabe (TT MM JJJJ oder MM TT JJJJ) richtet sich in Chromium nach der Sprache des Prozesses
// (LANGUAGE/LANG), nicht nach der Kontext-Locale. Ohne feste Sprache hängt der Test sonst vom Rechner ab (GitHub-Runner: en-US, Lab: de-DE).
const browser = await chromium.launch({ args: ["--lang=de-DE"], env: { ...process.env, LANGUAGE: "de_DE" } });
let bestanden = 0, fehler = 0;
const ok = (name, bed, info = "") => { if (bed) { bestanden++; console.log("  bestanden:", name); } else { fehler++; console.log("  FEHLGESCHLAGEN:", name, info); } };
const NUR = arg("--nur") || process.env.BEDIENMUSTER_NUR;   // nur Gruppen, deren Überschrift diesen Text enthält (Entwicklungshilfe)
const gruppe = (n) => { if (NUR && !n.includes(NUR)) return false; console.log("\n" + n); return true; };
const warte = (ms) => new Promise((r) => setTimeout(r, ms));
async function bis(fn, ms = 15000, schritt = 250) {
  const ende = Date.now() + ms;
  for (;;) { try { const v = await fn(); if (v) return v; } catch { /* erneut */ } if (Date.now() > ende) return false; await warte(schritt); }
}
const j = async (pfad, opt) => { const r = await fetch(BASIS + pfad, opt); if (!r.ok && r.status !== 204) throw new Error(`${pfad}: ${r.status}`); return r.status === 204 ? null : r.json(); };
const sj = (methode, pfad, body) => j(pfad, { method: methode, headers: { "content-type": "application/json" }, body: JSON.stringify(body) });

// ---------- Grundzustand je Gruppe: dieselben fünf Reihen und zwei Dashboards wie im Prototyp ----------
const BASIS_REIHEN = [
  ["quelle-a/gruppe-1/temperatur", "", "Temperatur 1", "°C", "momentwert", "Raum 1", ["klima"]],
  ["quelle-b/gruppe-2/leistung", "", "Leistung 2", "W", "momentwert", "Gewerk 1", ["energie"]],
  ["quelle-b/gruppe-2/energie", "", "Energie 3", "kWh", "zaehler", "Gewerk 1", ["energie"]],
  ["quelle-a/gruppe-3/status", "", "Zustand 4", "", "momentwert", "Raum 2", []],
  ["quelle-a/gruppe-1/daten", "feuchte", "Feuchte 5", "%", "momentwert", "Raum 1", ["klima"]],
];
async function grundzustand() {
  const reihen = await j("/api/reihen");
  const basis = new Set(BASIS_REIHEN.map((b) => b[0] + "|" + b[1]));
  // erst die Auswahl beenden, dann die Reihe löschen: sonst legt der Collector sie mit der nächsten Nachricht neu an
  for (const a of await j("/api/auswahl")) if (!basis.has(a.muster + "|" + a.feld)) await j(`/api/auswahl/${a.id}`, { method: "DELETE" });
  await warte(2500);   // der Collector liest die Auswahl alle 0,5 bis 2 s neu
  for (const r of reihen) if (!basis.has(r.topic + "|" + r.feld)) await j(`/api/reihen/${r.id}`, { method: "DELETE" });
  const id = {};
  for (const [topic, feld, name, einheit, art, raum, tags] of BASIS_REIHEN) {
    const r = (await j("/api/reihen")).find((x) => x.topic === topic && x.feld === feld);
    if (!r) throw new Error("Basisreihe fehlt: " + topic);
    await sj("PATCH", `/api/reihen/${r.id}`, { name, einheit, art, raum, tags, beschreibung: "" });
    if (r.pausiert && r.auswahl_id) await sj("PATCH", `/api/auswahl/${r.auswahl_id}`, { aktiv: true });
    id[name] = String(r.id);
  }
  for (const d of await j("/api/dashboards")) await j(`/api/dashboards/${d.id}`, { method: "DELETE" });
  const f = (reihe, farbe, achse = "auto", glatt = false) => ({ reiheId: id[reihe], farbe: `var(--diagramm-${farbe})`, achse, glatt });
  await sj("POST", "/api/dashboards", { name: "Übersicht", layout: { kacheln: [
    { id: "k1", titel: "Temperatur und Leistung", breit: true, vergleich: false, reihen: [f("Temperatur 1", 1), f("Leistung 2", 3)] },
    { id: "k2", titel: "Energie", breit: false, vergleich: false, reihen: [f("Energie 3", 2)] },
    { id: "k3", titel: "Feuchte und Zustand", breit: false, vergleich: false, reihen: [f("Feuchte 5", 4, "auto", true), f("Zustand 4", 5, "rechts")] },
  ] } });
  await sj("POST", "/api/dashboards", { name: "Vergleich", layout: { kacheln: [
    { id: "k4", titel: "Heute gegen gestern", breit: true, vergleich: true, reihen: [f("Temperatur 1", 1)] },
  ] } });
  return id;
}

async function neu(breite = 1440, hoehe = 900, hash = "dashboard") {
  await grundzustand();
  const ctx = await browser.newContext({ viewport: { width: breite, height: hoehe }, acceptDownloads: true, locale: "de-DE", timezoneId: "UTC" });
  const page = await ctx.newPage();
  if (DROSSEL > 1) await (await ctx.newCDPSession(page)).send("Emulation.setCPUThrottlingRate", { rate: DROSSEL });   // slow-runner simulation
  page.on("pageerror", (e) => ok("keine Seitenfehler", false, e.message));
  await page.goto(BASIS + "/#/" + hash);
  await page.waitForSelector(".app");
  if (hash === "dashboard") await page.waitForSelector('[data-kachel-id="k1"] .diagramm');
  return { ctx, page };
}
const reihenZahl = (page, kid) => page.locator(`[data-kachel-id="${kid}"] .diagramm`).getAttribute("data-reihen");
const achsen = (page, kid) => page.locator(`[data-kachel-id="${kid}"] .diagramm`).getAttribute("data-achsen");
/** Ziehen mit Zwischenschritten wie von Hand (ein einziger Sprung löst in Chromium kein dragstart aus, wenn das Ziel ein Canvas ist). */
async function ziehe(page, quelle, ziel) {
  await ziel.scrollIntoViewIfNeeded();   // Ziel muss im Bild liegen (die Maus verlässt den Sichtbereich nicht)
  const a = await quelle.boundingBox(), t = await ziel.boundingBox();
  await page.mouse.move(a.x + a.width / 2, a.y + a.height / 2); await page.mouse.down();
  await page.mouse.move(a.x + a.width / 2 - 20, a.y + a.height / 2, { steps: 3 });
  await page.mouse.move(t.x + t.width / 2, t.y + t.height / 2, { steps: 12 }); await page.mouse.up();
}
const menueEintrag = (page, name) => page.getByRole("menuitem", { name, exact: true });
const berlinHM = (ms) => new Intl.DateTimeFormat("en-GB", { timeZone: "Europe/Berlin", hour: "2-digit", minute: "2-digit", hour12: false }).format(ms).split(":").reduce((h, m) => h * 60 + +m);
const berlin = (ms, opt) => new Intl.DateTimeFormat("de-DE", { timeZone: "Europe/Berlin", ...opt }).format(ms);

try {
  if (gruppe("Rahmen: Menü links, kein Rahmensprung")) {
    const { ctx, page } = await neu();
    const boxen = [];
    for (const h of ["dashboard", "topics", "settings/broker", "settings/system"]) {
      await page.goto(BASIS + "/#/" + h); await page.waitForSelector(".seitenleiste");
      boxen.push(await page.locator(".seitenleiste").boundingBox());
    }
    const links = await page.locator(".seitenleiste nav a").allInnerTexts();
    ok("Menü links mit Dashboard, Topics, Einstellungen", links.map((t) => t.trim()).join(",") === "Dashboard,Topics,Einstellungen", links.join(","));
    ok("Seitenleiste bleibt auf allen Seiten gleich (x, y, Breite, Höhe)", boxen.every((b) => b.x === boxen[0].x && b.y === boxen[0].y && b.width === boxen[0].width && b.height === boxen[0].height), JSON.stringify(boxen));
    const hauptX = [];
    for (const h of ["dashboard", "topics", "settings/aufbewahrung"]) { await page.goto(BASIS + "/#/" + h); await page.waitForSelector(".app-haupt h1"); hauptX.push((await page.locator(".app-haupt").boundingBox()).x); }
    ok("Hauptbereich beginnt auf allen Seiten an derselben Stelle", hauptX.every((x) => x === hauptX[0]), hauptX.join(","));
    await ctx.close();
  }

  if (gruppe("(1) mehrere Reihen übereinander, (2) zweite Achse bei verschiedenen Einheiten")) {
    const { ctx, page } = await neu();
    ok("(1) Diagramm mit zwei Reihen übereinander", (await reihenZahl(page, "k1")) === "2");
    ok("(2) verschiedene Einheiten: zweite Reihe bekommt rechte Achse", (await achsen(page, "k1")) === "links,rechts", await achsen(page, "k1"));
    ok("(2) eine Einheit: nur linke Achse", (await achsen(page, "k2")) === "links");
    await page.locator('[aria-label="Reihe zu Energie hinzufügen"]').selectOption({ label: "Temperatur 1" });
    ok("(1) Reihe per Auswahl in zweites Diagramm gelegt", (await reihenZahl(page, "k2")) === "2");
    ok("(2) neue Einheit im Diagramm bekommt rechte Achse", (await achsen(page, "k2")) === "links,rechts", await achsen(page, "k2"));
    const gespeichert = await bis(async () => (await j("/api/dashboards"))[0].layout.kacheln.find((k) => k.id === "k2").reihen.length === 2, 5000);
    ok("Änderung ist beim Server gespeichert (Layout als JSON)", gespeichert);
    await ctx.close();
  }

  if (gruppe("(3) zwei Zeiträume vergleichen")) {
    const { ctx, page } = await neu();
    ok("Vergleich zu Beginn aus", (await page.locator('[data-kachel-id="k2"] .diagramm').getAttribute("data-vergleich")) === "nein");
    await page.getByRole("button", { name: "Menü Diagramm Energie" }).click();
    await menueEintrag(page, "Vergleich wie Dashboard (Vortag)").click();
    ok("Vergleich an: gegen Vortag (Auswahl im Dashboard)", (await page.locator('[data-kachel-id="k2"] .diagramm').getAttribute("data-vergleich")) === "ja");
    ok("Marke „gegen Vortag“ sichtbar", await page.locator('[data-kachel-id="k2"] .marke', { hasText: "gegen Vortag" }).isVisible());
    await page.getByRole("tab", { name: "Vergleich" }).click();
    ok("gespeichertes Vergleichs-Dashboard zeigt Vergleich", (await page.locator('[data-kachel-id="k4"] .diagramm').getAttribute("data-vergleich")) === "ja");
    await ctx.close();
  }

  if (gruppe("(4) Zoomen und Zeitbereich ziehen")) {
    const { ctx, page } = await neu();
    const d = page.locator('[data-kachel-id="k1"] .diagramm'), b = await d.boundingBox();
    ok("Zoom zu Beginn leer", (await d.getAttribute("data-zoom")) === "");
    await page.mouse.move(b.x + b.width * 0.35, b.y + b.height * 0.4); await page.mouse.down();
    await page.mouse.move(b.x + b.width * 0.55, b.y + b.height * 0.4, { steps: 8 }); await page.mouse.move(b.x + b.width * 0.7, b.y + b.height * 0.4, { steps: 8 }); await page.mouse.up();
    await page.waitForTimeout(500);
    const z = await d.getAttribute("data-zoom");
    ok("Zeitbereich per Ziehen gewählt", /^\d+-\d+$/.test(z ?? ""), String(z));
    const reset = page.locator('[data-kachel-id="k1"] .kachel-fuss button', { hasText: "Zoom" });
    ok("Zoom-Knopf zeigt den Bereich in Berliner Zeit", (await reset.count()) === 1 && /\d{2}:\d{2}:\d{2} bis \d{2}:\d{2}:\d{2}/.test(await reset.innerText()));
    await reset.click();
    ok("Zoom zurückgesetzt", (await d.getAttribute("data-zoom")) === "");
    await ctx.close();
  }

  if (gruppe("(5) Kacheln per Drag-and-Drop anordnen")) {
    const { ctx, page } = await neu();
    const reihenfolge = () => page.locator(".kachel").evaluateAll((els) => els.map((e) => e.getAttribute("data-kachel-id")));
    const vorher = await reihenfolge();
    await page.getByRole("button", { name: "Kachel Feuchte und Zustand verschieben" }).dragTo(page.locator('[data-kachel-id="k1"]'));
    const nachher = await reihenfolge();
    ok("Reihenfolge per Ziehen geändert", vorher.join() === "k1,k2,k3" && nachher.join() === "k3,k1,k2", `${vorher} -> ${nachher}`);
    await page.getByRole("button", { name: "Menü Diagramm Feuchte und Zustand" }).click();
    await menueEintrag(page, "Nach hinten").click();
    ok("Alternative ohne Maus: Menü „Nach hinten“", (await reihenfolge()).join() === "k1,k3,k2");
    await page.waitForTimeout(1200);
    await page.reload(); await page.waitForSelector('[data-kachel-id="k1"] .diagramm');
    ok("Reihenfolge bleibt nach Neuladen (beim Server gespeichert)", (await reihenfolge()).join() === "k1,k3,k2", (await reihenfolge()).join());
    await ctx.close();
  }

  if (gruppe("(6) Reihe aus dem Topic-Baum auf ein Diagramm ziehen")) {
    const { ctx, page } = await neu();
    await page.getByRole("button", { name: "Topic-Baum" }).click();
    await page.waitForSelector('.baum-panel [data-topic="quelle-a/gruppe-3/status"]');
    ok("Topic-Baum als Seitenfläche offen", await page.locator(".baum-panel").isVisible());
    await ziehe(page, page.locator('.baum-panel [data-topic="quelle-a/gruppe-3/status"]'), page.locator('[data-kachel-id="k2"] .diagramm'));
    ok("aufgezeichnetes Topic per Ziehen im Diagramm", await bis(async () => (await reihenZahl(page, "k2")) === "2", 5000));
    const vorher = (await j("/api/reihen")).length;
    await ziehe(page, page.locator('.baum-panel [data-topic="quelle-b/gruppe-2/spannung"]'), page.locator('[data-kachel-id="k2"] .diagramm'));
    ok("Ziehen eines noch nicht aufgezeichneten Topics legt die Reihe an und fügt sie ein", await bis(async () => (await reihenZahl(page, "k2")) === "3" && (await j("/api/reihen")).length === vorher + 1, 8000));
    ok("Meldung nennt den Start der Aufzeichnung", (await page.locator(".meldung", { hasText: "Aufzeichnung gestartet" }).count()) >= 1);
    await ctx.close();
  }

  if (gruppe("(7) Kontextmenü an Diagramm und Reihe (Farbe, Achse, Glättung, entfernen)")) {
    const { ctx, page } = await neu();
    const chip = page.locator('[data-kachel-id="k2"] .chip').first();
    await chip.click({ button: "right" });
    ok("Reihenmenü: Farbe ändern, Achsen, Glättung, Entfernen", (await page.getByRole("menu").getByRole("menuitem").allInnerTexts()).join("|").includes("Achse rechts") && await menueEintrag(page, "Farbe ändern").isVisible() && await menueEintrag(page, "Glättung").isVisible() && await menueEintrag(page, "Aus Diagramm entfernen").isVisible());
    {   // Linienfarbe je Reihe: feste Palette (nicht vom Theme), gilt in allen Diagrammen, „Automatisch“ setzt zurück
      const rid = await chip.getAttribute("data-reihe");
      const vorher = await chip.locator(".chip-farbe").getAttribute("data-farbe");
      ok("Linien ohne eigene Farbe in der Originalpalette (nicht vom Theme)", ["#7db4ff", "#ffa45c", "#4fe39a", "#ff7a93", "#c995ff", "#ffd35a", "#4fd8e8", "#b9c76b"].includes(vorher), vorher);
      await menueEintrag(page, "Farbe ändern").click();
      const dlg = page.getByRole("dialog", { name: "Linienfarbe" });
      ok("Farbwähler mit 12 Farbfeldern", (await dlg.getByRole("radio").count()) === 12);
      ok("Tahini (Stil Offen, heller Hintergrund): Gelb als schwach gekennzeichnet, Dunkelblau nicht", (await dlg.locator('[data-farbe="gelb"]').getAttribute("data-schwach")) === "ja" && (await dlg.locator('[data-farbe="dunkelblau"]').getAttribute("data-schwach")) === "nein", await dlg.locator(".farb-wahl").evaluate((e) => [1, 2, 3, 4].map((n) => getComputedStyle(e).getPropertyValue("--flaeche-pruef-" + n)).join(" ") + " | " + [...e.querySelectorAll("[data-farbe]")].map((b) => b.getAttribute("data-farbe") + ":" + b.getAttribute("title")).join(", ")));
      await dlg.getByRole("radio", { name: /^Rosa/ }).click();
      ok("Farbe der Reihe gespeichert (API)", await bis(async () => (await j(`/api/reihen/${rid}`)).farbe === "#ff7a93", 4000));
      ok("Farbe im Diagramm und in jedem Diagramm mit dieser Reihe", await bis(async () => (await page.locator(`.chip[data-reihe="${rid}"] .chip-farbe`).evaluateAll((l) => l.map((e) => e.getAttribute("data-farbe")))).every((f) => f === "#ff7a93"), 4000));
      await page.evaluate(() => { document.documentElement.setAttribute("data-theme", "anthrazit"); });
      await chip.click({ button: "right" }); await menueEintrag(page, "Farbe ändern").click();
      ok("Anthrazit (Stil Offen, dunkler Hintergrund): Dunkelblau als schwach gekennzeichnet, aber wählbar, Gelb nicht", (await dlg.locator('[data-farbe="dunkelblau"]').getAttribute("data-schwach")) === "ja" && await dlg.locator('[data-farbe="dunkelblau"]').isEnabled() && (await dlg.locator('[data-farbe="gelb"]').getAttribute("data-schwach")) === "nein", await dlg.locator(".farb-wahl").evaluate((e) => [1, 2, 3, 4].map((n) => getComputedStyle(e).getPropertyValue("--flaeche-pruef-" + n)).join(" ") + " | " + [...e.querySelectorAll("[data-farbe]")].map((b) => b.getAttribute("data-farbe") + ":" + b.getAttribute("title")).join(", ")));
      ok("Linienfarbe bleibt beim Theme-Wechsel gleich", (await chip.locator(".chip-farbe").getAttribute("data-farbe")) === "#ff7a93");
      await dlg.getByRole("button", { name: "Automatisch" }).click();
      ok("Automatisch setzt die Farbe der Reihe zurück", await bis(async () => (await j(`/api/reihen/${rid}`)).farbe === null, 4000));
      await page.evaluate(() => { document.documentElement.setAttribute("data-theme", "tahini"); });
      {   // Kennzahlen: ohne Wahl die ersten vier Reihen, Vergleich mit gestern, Zustand "seit", Wahl im Legendenmenü, Reihenfolge per Ziehen, bleibt nach Neuladen
        await page.goto(BASIS + "/#/dashboard"); await page.waitForSelector(".kennzahl");
        const ids = () => page.locator(".kennzahl").evaluateAll((l) => l.map((e) => e.getAttribute("data-reihe")));
        const vor = await ids();
        ok("Kennzahlen: ohne Wahl die ersten vier Reihen", vor.length === 4, vor.join(","));
        ok("Kennzahl mit Vergleich zu gestern (Differenz mit Vorzeichen)", await bis(async () => (await page.locator('.kennzahl[data-zustand="nein"] .kennzahl-diff').allInnerTexts()).some((t) => /^[+−]\d/.test(t)), 6000) && /gestern/.test(await page.locator('.kennzahl[data-zustand="nein"] .kennzahl-meta').first().innerText()));
        ok("Kennzahl eines Zustands: ohne Differenz, dafür seit hh:mm", await bis(async () => /seit \d\d:\d\d/.test(await page.locator('.kennzahl[data-zustand="ja"] .kennzahl-meta').first().innerText()), 6000) && (await page.locator('.kennzahl[data-zustand="ja"] .kennzahl-diff').count()) === 0);
        await page.locator(".chip").first().click({ button: "right" }); await menueEintrag(page, "Nicht mehr als Kennzahl").click();
        const nach = await bis(async () => (await ids()).length === 3, 3000);
        ok("Legendenmenü: Nicht mehr als Kennzahl", nach && !(await ids()).includes(vor[0]), (await ids()).join(","));
        await page.locator(".chip", { hasText: "Feuchte" }).first().click({ button: "right" }); await menueEintrag(page, "Als Kennzahl anzeigen").click();
        ok("Legendenmenü: Als Kennzahl anzeigen (hinten angefügt)", await bis(async () => { const l = await ids(); return l.length === 4 && !vor.includes(l[3]); }, 3000), (await ids()).join(","));
        const reihenfolge = await ids();
        await page.locator(".kennzahl").last().dragTo(page.locator(".kennzahl").first());
        ok("Reihenfolge per Ziehen", await bis(async () => (await ids())[0] === reihenfolge[3], 3000), (await ids()).join(","));
        const gezogen = await ids();
        ok("Auswahl im Dashboard gespeichert (Server)", await bis(async () => ((await j("/api/dashboards"))[0].layout.kennzahlen ?? []).join(",") === gezogen.join(","), 5000));
        await page.reload(); await page.waitForSelector(".kennzahl");
        ok("Kennzahlen bleiben nach Neuladen in gleicher Reihenfolge", (await ids()).join(",") === gezogen.join(","), (await ids()).join(","));
        const telefon = await browser.newContext({ viewport: { width: 375, height: 800 } }), tp = await telefon.newPage();
        await tp.goto(BASIS + "/#/dashboard"); await tp.waitForSelector(".kennzahl");
        const spalten = await tp.locator(".kennzahlen").evaluate((e) => getComputedStyle(e).gridTemplateColumns.split(" ").length);
        ok("Stil Offen auf dem Telefon: Kennzahlen zweispaltig, ohne Kachelfläche", spalten === 2 && (await tp.locator(".kennzahl").first().evaluate((e) => getComputedStyle(e).backgroundColor)) === "rgba(0, 0, 0, 0)");
        await telefon.close();
      }
      await chip.click({ button: "right" });
    }
    await chip.click({ button: "right" }); await menueEintrag(page, "Achse rechts").click();
    ok("Achse rechts gesetzt", (await achsen(page, "k2")) === "rechts");
    await chip.click({ button: "right" }); await menueEintrag(page, "Glättung").click();
    await chip.click({ button: "right" });
    ok("Glättung eingeschaltet (Haken im Menü)", (await menueEintrag(page, "Glättung").innerText()).includes("✓"));
    await page.keyboard.press("Escape");
    ok("Escape schließt das Menü", (await page.getByRole("menu").count()) === 0);
    await page.locator('[data-kachel-id="k3"] .diagramm').click({ button: "right", position: { x: 80, y: 80 } });
    ok("Diagrammmenü per Rechtsklick mit Export, Vergleich, Entfernen", await menueEintrag(page, "Als CSV exportieren").isVisible() && await menueEintrag(page, "Diagramm entfernen").isVisible());
    await page.keyboard.press("Escape");
    await chip.click({ button: "right" }); await menueEintrag(page, "Aus Diagramm entfernen").click();
    ok("Reihe entfernt, Diagramm leer", (await page.locator('[data-kachel-id="k2"] .leer').count()) === 1);
    await page.getByRole("button", { name: "Menü Diagramm Temperatur und Leistung" }).click(); await menueEintrag(page, "Diagramm entfernen").click();
    ok("Diagramm entfernt", (await page.locator('[data-kachel-id="k1"]').count()) === 0);
    await ctx.close();
  }

  if (gruppe("(8) mehrere gespeicherte Dashboards")) {
    const { ctx, page } = await neu();
    ok("zwei gespeicherte Dashboards als Reiter", (await page.getByRole("tab").filter({ hasNot: page.locator(".tab-neu") }).count()) >= 2);
    await page.getByRole("button", { name: "Neues Dashboard" }).click();
    await page.getByRole("dialog").getByLabel("Name").fill("Eigenes Dashboard");
    await page.getByRole("button", { name: "Übernehmen" }).click();
    ok("neues Dashboard angelegt und gewählt", await bis(() => page.getByRole("tab", { name: "Eigenes Dashboard", selected: true }).isVisible(), 5000));
    ok("neues Dashboard zeigt Leerzustand", await bis(() => page.getByText("Dieses Dashboard ist leer").isVisible(), 5000));
    ok("neues Dashboard steht in der Datenbank", await bis(async () => (await j("/api/dashboards")).some((d) => d.name === "Eigenes Dashboard"), 5000));
    await page.getByRole("tab", { name: "Eigenes Dashboard" }).click({ button: "right" });
    await menueEintrag(page, "Löschen").click();
    ok("Dashboard per Kontextmenü gelöscht", await bis(async () => (await page.getByRole("tab", { name: "Eigenes Dashboard" }).count()) === 0 && !(await j("/api/dashboards")).some((d) => d.name === "Eigenes Dashboard"), 5000));
    await page.getByRole("tab", { name: "Vergleich" }).click();
    await page.reload(); await page.waitForSelector(".app");
    ok("Auswahl bleibt nach Neuladen", await bis(() => page.getByRole("tab", { name: "Vergleich", selected: true }).isVisible(), 5000));
    await sj("POST", "/api/dashboards", { name: "Von woanders", layout: { kacheln: [] } });
    await page.evaluate(() => dispatchEvent(new Event("focus")));
    ok("Dashboard aus einem zweiten Fenster erscheint beim Zurückkehren", await bis(() => page.getByRole("tab", { name: "Von woanders" }).isVisible(), 5000));
    await ctx.close();
  }

  if (gruppe("Agenten: Aufzeichnung und Diagramm über MCP, Direktlink öffnet das Dashboard, Kennzeichnung")) {
    const { ctx, page } = await neu();
    const mcp = async (name, args) => {
      const r = await fetch(BASIS + "/mcp", { method: "POST", headers: { accept: "application/json, text/event-stream", "content-type": "application/json" },
        body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "tools/call", params: { name, arguments: args } }) });
      const x = await r.json(); return x.result.structuredContent ?? JSON.parse(x.result.content[0].text);
    };
    const zweck = "Helligkeit gegen Temperatur";
    const st = await mcp("aufzeichnung_starten", { agent: "testagent", topic: "quelle-b/gruppe-4/helligkeit", zweck, einheit: "lx" });
    ok("Agent startet eine Aufzeichnung über MCP (gekennzeichnet)", st.reihe_id > 0 && st.angelegt_von === "agent/testagent", JSON.stringify(st));
    const temp = (await j("/api/reihen")).find((r) => r.name === "Temperatur 1");
    const dg = await mcp("diagramm_anlegen", { agent: "testagent", zweck, titel: "Helligkeit und Temperatur", reihen: [st.reihe_id, temp.id], zeitraum: "6h" });
    ok("diagramm_anlegen gibt den Link <BASIS_URL>/#/dashboard/<id> zurück", new RegExp(`^https://statistik\\.example:3563/#/dashboard/${dg.dashboard_id}\\?zeitraum=6h$`).test(dg.link ?? ""), JSON.stringify(dg));
    ok("Achsen nach Einheit: lx links, °C rechts", dg.achsen?.lx === "links" && dg.achsen?.["°C"] === "rechts", JSON.stringify(dg.achsen));
    // Link in einem frischen Browser öffnen (kein Browser-Speicher): genau dieses Dashboard, Zeitraum aus dem Link
    const ctx2 = await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: "de-DE", timezoneId: "UTC" });
    const p2 = await ctx2.newPage();
    p2.on("pageerror", (e) => ok("keine Seitenfehler", false, e.message));
    await p2.goto(BASIS + "/" + dg.link.slice(dg.link.indexOf("#")));
    ok("Link öffnet genau dieses Dashboard (Reiter gewählt)", await bis(() => p2.locator(`[role=tab][data-dashboard="${dg.dashboard_id}"][aria-selected="true"]`).isVisible(), 8000));
    ok("Diagramm des Agenten mit Abzeichen „von Agent angelegt“ und Zweck", await bis(async () => (await p2.locator(`[data-kachel-id="${dg.kachel_id}"] [data-agent="testagent"]`).count()) === 1
      && (await p2.locator(`[data-kachel-id="${dg.kachel_id}"] .agent-zweck`).innerText()).includes(zweck), 8000));
    ok("Diagramm zeigt beide Reihen auf zwei Achsen", await bis(async () => (await reihenZahl(p2, dg.kachel_id)) === "2" && (await achsen(p2, dg.kachel_id)) === "links,rechts", 10000));
    ok("Zeitraum aus dem Link gewählt (6 Std)", await p2.getByRole("radio", { name: "6 Std" }).getAttribute("aria-checked") === "true");
    ok("Hinweis über dem Dashboard: von Agent angelegt", (await p2.locator(`[data-agent-dashboard="testagent"]`).innerText()).includes(zweck));
    await p2.getByRole("tab", { name: "Übersicht" }).click();
    const uebersicht = (await j("/api/dashboards")).find((d) => d.name === "Übersicht").id;
    ok("Reiterwechsel schreibt die Adresse (#/dashboard/<id>)", await bis(() => p2.evaluate(() => location.hash).then((h) => h.startsWith(`#/dashboard/${uebersicht}`)), 5000));
    await p2.reload(); await p2.waitForSelector(".app");
    ok("Neuladen behält das Dashboard aus der Adresse", await bis(() => p2.getByRole("tab", { name: "Übersicht", selected: true }).isVisible(), 5000));
    await p2.evaluate((h) => { location.hash = h; }, `#/dashboard/${dg.dashboard_id}`);
    ok("Link im offenen Fenster wechselt das Dashboard", await bis(() => p2.locator(`[role=tab][data-dashboard="${dg.dashboard_id}"][aria-selected="true"]`).isVisible(), 5000));
    await p2.evaluate(() => { location.hash = "#/dashboard/999999"; });
    ok("Unbekannte Dashboard-Id: Meldung statt Fehler", await bis(() => p2.locator(".meldung").filter({ hasText: "999999" }).isVisible(), 5000));
    await p2.goto(BASIS + "/#/settings/reihen"); await p2.waitForSelector(`tr[data-reihe="${st.reihe_id}"]`);
    const zeile = await p2.locator(`tr[data-reihe="${st.reihe_id}"]`).innerText();
    ok("Einstellungen, Reihen: „von Agent angelegt“ mit Zweck", zeile.includes("von Agent angelegt") && zeile.includes(zweck), zeile);
    await p2.goto(BASIS + "/#/settings/metadaten"); await p2.waitForSelector("#m-titel");
    await p2.locator("form.formular select").first().selectOption(String(st.reihe_id));
    ok("Metadaten: Einheit trägt „vom Agenten“", await bis(async () => (await p2.locator("label.feld", { hasText: "Einheit" }).innerText()).includes("vom Agenten"), 5000));
    await p2.locator("label.feld", { hasText: "Einheit" }).locator("input").fill("Lux");
    await p2.getByRole("button", { name: "Speichern" }).click();
    ok("Der Nutzer ändert die Einheit: danach gehört sie ihm, der Agent kann sie nicht mehr setzen", await bis(async () => {
      const r = await mcp("metadaten_setzen", { agent: "testagent", reihe_id: st.reihe_id, einheit: "lx" });
      return r.abgelehnt?.einheit && (await j(`/api/reihen/${st.reihe_id}`)).einheit === "Lux";
    }, 8000));
    await ctx2.close();
    await ctx.close();
  }

  if (gruppe("(9) Export als CSV (Zeitstempel in Berliner Zeit, vom Server)")) {
    const { ctx, page } = await neu();
    await page.getByRole("button", { name: "Menü Diagramm Energie" }).click();
    const [dl] = await Promise.all([page.waitForEvent("download"), menueEintrag(page, "Als CSV exportieren").click()]);
    const text = await readFile(await dl.path(), "utf8");
    const z = text.replace(/^﻿/, "").split("\n");
    ok("CSV-Datei mit Kopf in Berliner Zeit und Werten", z[0].startsWith("Zeit (Europe/Berlin);Energie 3 [kWh]") && z.length > 20 && /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2};\d/.test(z[1]), z.slice(0, 2).join(" // "));
    ok("Dateiname aus Diagrammtitel", dl.suggestedFilename() === "diagramm-Energie.csv", dl.suggestedFilename());
    const r = (await j("/api/reihen")).find((x) => x.name === "Energie 3");
    const roh = await j(`/api/reihen/${r.id}/werte?limit=3`);
    const ms = Date.parse(roh[0].zeit), erwartet = `${berlin(ms, { year: "numeric", month: "2-digit", day: "2-digit" }).split(".").reverse().join("-")} ${berlin(ms, { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false })}`;
    const ersteZeile = (await fetch(BASIS + `/api/export.csv?reihen=${r.id}&name=x`).then((x) => x.text())).replace(/^﻿/, "").split("\n")[1];
    ok("Zeitstempel der CSV stimmen mit Berliner Zeit überein (unabhängig berechnet)", ersteZeile.startsWith(erwartet + ";"), `${ersteZeile} gegen ${erwartet}`);
    await ctx.close();
  }

  if (gruppe("(10) Live-Aktualisierung über SSE")) {
    const { ctx, page } = await neu();
    const a = await page.locator("#stand").innerText();
    await page.waitForTimeout(4500);
    const b = await page.locator("#stand").innerText();
    ok("Live: Stand rückt von selbst vor", a !== b, `${a} -> ${b}`);
    await page.getByRole("switch", { name: "Live-Aktualisierung" }).click();
    const c = await page.locator("#stand").innerText(); await page.waitForTimeout(4500);
    ok("Live aus: Stand bleibt stehen", c === (await page.locator("#stand").innerText()));
    ok("Zeitbereich umschaltbar (1 Std)", await (async () => { await page.getByRole("radio", { name: "1 Std" }).click(); return (await page.getByRole("radio", { name: "1 Std" }).getAttribute("aria-checked")) === "true"; })());
    const sse = await page.evaluate(() => new Promise((ok) => { const es = new EventSource("/api/live"); es.addEventListener("tick", (e) => { es.close(); ok(JSON.parse(e.data)); }); setTimeout(() => ok(null), 6000); }));
    ok("Strom /api/live liefert Broker-Status und letzte Werte", !!sse && Object.keys(sse.reihen).length >= 5 && Object.values(sse.brokers).some((x) => x.status === "verbunden"), JSON.stringify(sse)?.slice(0, 200));
    await ctx.close();
  }

  if (gruppe("(11) Einstellungen mit Untermenüs, Kontextmenüs, Passwortfeld")) {
    const { ctx, page } = await neu(1440, 900, "settings");
    const unter = (await page.locator(".untermenue a").allInnerTexts()).map((t) => t.trim());
    ok("Untermenüs: Broker, HTTP-Eingang, Home Assistant, Topics und Reihen, Metadaten, Aufbewahrung, System, Darstellung", unter.join(",") === "Broker,HTTP-Eingang,Home Assistant,Topics und Reihen,Metadaten,Aufbewahrung,System,Darstellung", unter.join(","));
    {   // Themes: Standard Tahini, Umschalten wirkt sofort, bleibt nach Neuladen ohne Flackern (Attribut schon vor dem ersten Rendern)
      ok("Theme-Standard ist Tahini", (await page.evaluate(() => document.documentElement.getAttribute("data-theme"))) === "tahini");
      await page.goto(BASIS + "/#/settings/darstellung");
      await page.getByRole("radio", { name: /Anthrazit/ }).click();
      ok("Theme Anthrazit wirkt sofort (dunkel)", await bis(async () => (await page.evaluate(() => getComputedStyle(document.body).backgroundColor)) === "rgb(35, 37, 40)", 3000));
      await page.reload();
      ok("Theme bleibt nach Neuladen", (await page.evaluate(() => document.documentElement.getAttribute("data-theme"))) === "anthrazit" && (await page.getByRole("radio", { name: /Anthrazit/ }).getAttribute("aria-checked")) === "true");
      await page.getByRole("radio", { name: /Tahini/ }).click();
      ok("zurück auf Tahini", await bis(async () => (await page.evaluate(() => document.documentElement.getAttribute("data-theme"))) === "tahini", 3000));
      {   // Stil: Offen (Standard, keine Kartenflächen) und Glas (transparente Karten), wirkt sofort und bleibt nach Neuladen
        const panelFarbe = () => page.locator(".panel").first().evaluate((e) => getComputedStyle(e).backgroundColor);
        const alpha = (f) => { const m = /rgba\(([^)]+)\)/.exec(f); return m ? +m[1].split(",")[3] : 1; };
        ok("Stil-Standard ist Offen, Karten ohne Fläche", (await page.evaluate(() => document.documentElement.getAttribute("data-stil"))) === "offen" && alpha(await panelFarbe()) === 0);
        await page.getByRole("radio", { name: /Glas/ }).click();
        ok("Stil Glas wirkt sofort (Karte transparent, aber nicht leer)", await bis(async () => { const al = alpha(await panelFarbe()); return al > 0.3 && al < 0.95; }, 3000));
        await page.reload();
        ok("Stil bleibt nach Neuladen", (await page.evaluate(() => document.documentElement.getAttribute("data-stil"))) === "glas" && (await page.getByRole("radio", { name: /Glas/ }).getAttribute("aria-checked")) === "true");
        await page.getByRole("radio", { name: /Offen/ }).click();
        ok("zurück auf Offen", await bis(async () => alpha(await panelFarbe()) === 0, 3000));
      }
      // Standard pro Installation: Pomelo als Standard setzen; ein Browser ohne eigene Wahl startet damit, eigene Wahl hat Vorrang
      await page.getByRole("radio", { name: /Pomelo/ }).click();
      await page.getByRole("button", { name: "Als Standard für alle setzen" }).click();
      ok("Standard für alle gespeichert", await bis(async () => (await j("/api/darstellung")).standard === "pomelo", 3000));
      await page.getByRole("button", { name: "Eigene Wahl entfernen" }).click();
      ok("eigene Wahl entfernt, Standard gilt", (await page.evaluate(() => localStorage.getItem("metr.theme"))) === null && (await page.evaluate(() => document.documentElement.getAttribute("data-theme"))) === "pomelo");
      {
        const c2 = await browser.newContext({ viewport: { width: 1280, height: 800 } }), p2 = await c2.newPage();
        const roh = await (await fetch(BASIS + "/")).text();
        ok("Startseite trägt den Standard schon im HTML (kein Flackern)", roh.includes('data-theme="pomelo"'), roh.match(/<html[^>]*>/)?.[0]);
        await p2.goto(BASIS + "/#/dashboard");
        ok("neuer Browser ohne Wahl: Pomelo", (await p2.evaluate(() => document.documentElement.getAttribute("data-theme"))) === "pomelo");
        await p2.evaluate(() => localStorage.setItem("metr.theme", "anthrazit")); await p2.reload();
        ok("Browserwahl hat Vorrang vor dem Standard", (await p2.evaluate(() => document.documentElement.getAttribute("data-theme"))) === "anthrazit");
        await c2.close();
      }
      await page.getByRole("radio", { name: /Tahini/ }).click();
      await page.getByRole("button", { name: "Als Standard für alle setzen" }).click();
      ok("Standard zurück auf Tahini", await bis(async () => (await j("/api/darstellung")).standard === "tahini", 3000));
      ok("Seitenleiste zeigt METR, nicht MQTT-Statistik", !(await page.locator(".marke-kopf").innerText()).includes("MQTT-Statistik") && (await page.title()).endsWith("METR"), await page.title());
      ok("Logo METR mit gespiegeltem letztem R", (await page.locator("svg.logo").getAttribute("aria-label")) === "METR" && (await page.locator("svg.logo text[transform*=\"scale(-1\"]").textContent()) === "R");
      await page.goto(BASIS + "/#/settings/broker");
    }
    await page.waitForSelector("tr[data-broker]");
    ok("Broker: Passwort nur als „gesetzt“ oder „nicht gesetzt“, kein Eingabefeld", (await page.locator("tbody tr").first().innerText()).includes("gesetzt") && (await page.locator('input[type="password"]').count()) === 0);
    const vorher = await page.locator("tr[data-broker]").count();
    await page.getByRole("button", { name: "Broker hinzufügen" }).click();
    const d = page.getByRole("dialog");
    const [h, p] = MQTT.split(":");
    await d.getByLabel("Name").fill("Broker 2"); await d.getByLabel("Host").fill(h); await d.getByLabel("Port").fill(p); await d.getByLabel("Benutzer").fill("leser2");
    await d.locator('input[type="password"]').fill("geheim-nur-im-test");
    await d.getByRole("button", { name: "Speichern" }).click();
    const zeile = page.locator("tr[data-broker]", { hasText: "Broker 2" });
    await zeile.waitFor();
    ok("neuer Broker angelegt", (await page.locator("tr[data-broker]").count()) === vorher + 1);
    ok("Broker meldet binnen 30 Sekunden „verbunden“ (A)", await bis(async () => (await zeile.locator("[data-status]").getAttribute("data-status")) === "verbunden", 30000));
    ok("Passwort nach dem Speichern nirgends sichtbar, auch nicht in der API", !(await page.content()).includes("geheim-nur-im-test") && (await zeile.innerText()).includes("gesetzt") && !JSON.stringify(await j("/api/broker")).includes("geheim-nur-im-test"));
    await zeile.click({ button: "right" }); await menueEintrag(page, "Bearbeiten").click();
    ok("Bearbeiten: Passwort „gesetzt“ mit Knopf „ändern“, kein Eingabefeld", await page.getByRole("dialog").getByText("gesetzt").isVisible() && (await page.locator('dialog input[type="password"]').count()) === 0);
    await page.getByRole("button", { name: "ändern" }).click();
    ok("„ändern“ öffnet ein leeres Passwortfeld", (await page.locator('dialog input[type="password"]').inputValue()) === "");
    await page.getByRole("button", { name: "Abbrechen" }).click();
    // Bearbeiten sendet nur Geändertes; Host-/Port-Wechsel warnt vor dem Passwortverlust und meldet ehrlich, was geschah
    const patches = []; page.on("request", (rq) => { if (rq.method() === "PATCH" && /\/api\/broker\/\d+$/.test(rq.url())) patches.push(JSON.parse(rq.postData() || "{}")); });
    const bid2 = (await j("/api/broker")).find((x) => x.name === "Broker 2").id;
    await zeile.click({ button: "right" }); await menueEintrag(page, "Bearbeiten").click();
    await d.getByLabel("Benutzer").fill("leser3");
    ok("Benutzer geändert, Host und Port gleich: keine Passwort-Warnung", (await d.getByText("Passwort neu eingeben").count()) === 0 && (await page.locator('dialog input[type="password"]').count()) === 0);
    await d.getByRole("button", { name: "Speichern" }).click();
    await bis(async () => patches.length === 1, 5000);
    ok("PATCH enthält nur das geänderte Feld (kein Host, kein Port, kein Passwort)", JSON.stringify(Object.keys(patches[0] ?? {})) === '["benutzer"]', JSON.stringify(patches[0]));
    ok("Meldung ohne Passwortverlust, Passwort bleibt gesetzt", await bis(async () => (await page.locator(".meldung", { hasText: "Broker gespeichert." }).count()) >= 1 && (await page.locator(".meldung", { hasText: "verworfen" }).count()) === 0 && (await j(`/api/broker/${bid2}`)).passwort_gesetzt === true, 5000));
    await zeile.click({ button: "right" }); await menueEintrag(page, "Bearbeiten").click();
    await d.getByLabel("Port").fill("1999");
    ok("Port geändert bei gesetztem Passwort: Passwortfeld und Hinweis erscheinen", await bis(async () => (await page.locator('dialog input[type="password"]').count()) === 1 && (await d.getByText("Host oder Port geändert: Passwort neu eingeben, sonst wird es gelöscht.").isVisible()), 3000));
    await d.getByRole("button", { name: "Speichern" }).click();
    await bis(async () => patches.length === 2, 5000);
    ok("PATCH enthält nur den Port (kein Host, kein Name, kein Passwort)", JSON.stringify(Object.keys(patches[1] ?? {})) === '["port"]', JSON.stringify(patches[1]));
    ok("Meldung sagt ehrlich, dass das Passwort verworfen wurde", await bis(async () => (await page.locator(".meldung", { hasText: "Passwort wurde verworfen" }).count()) === 1, 5000));
    ok("Server hat das Passwort tatsächlich verworfen", (await j(`/api/broker/${bid2}`)).passwort_gesetzt === false);
    await zeile.click({ button: "right" }); await menueEintrag(page, "Bearbeiten").click();
    await d.getByLabel("Port").fill(p);
    ok("Ohne gesetztes Passwort kein Passwort-Hinweis bei Portwechsel", (await d.getByText("Passwort neu eingeben").count()) === 0);
    await d.getByRole("button", { name: "Speichern" }).click();
    await bis(async () => patches.length === 3, 5000);
    ok("Nach Rückwechsel ohne Passwort bleibt es ungesetzt, Meldung ohne „verworfen“", JSON.stringify(Object.keys(patches[2] ?? {})) === '["port"]' && (await bis(async () => (await page.locator(".meldung", { hasText: "Broker gespeichert." }).count()) >= 1, 4000)));
    await zeile.click({ button: "right" }); await menueEintrag(page, "Verbindung trennen").click();
    ok("Kontextmenü am Broker: trennen setzt „inaktiv“", await bis(async () => (await zeile.locator("[data-status]").getAttribute("data-status")) === "inaktiv", 8000));
    await zeile.click({ button: "right" }); await menueEintrag(page, "Entfernen").click();
    ok("Entfernen warnt, dass Werte des Brokers gelöscht werden", (await page.getByRole("dialog").innerText()).includes("gespeicherten Werte"));
    await page.getByRole("dialog").getByRole("button", { name: "Entfernen" }).click();
    ok("Broker per Kontextmenü entfernt (mit Rückfrage)", await bis(async () => (await page.locator("tr[data-broker]").count()) === vorher, 8000));
    // Reihen
    await page.getByRole("link", { name: "Topics und Reihen" }).click(); await page.waitForSelector("#r-titel");
    ok("Topics und Reihen: Tabelle mit Reihen", await bis(async () => (await page.locator("tr[data-reihe]").count()) === 5, 5000));
    const rz = page.locator("tr[data-reihe]", { hasText: "Temperatur 1" }); await rz.click({ button: "right" });
    ok("Kontextmenü an Reihe: Metadaten, pausieren, beenden", await menueEintrag(page, "Metadaten bearbeiten").isVisible() && await menueEintrag(page, "Aufzeichnung pausieren").isVisible() && await menueEintrag(page, "Aufzeichnung beenden").isVisible());
    await menueEintrag(page, "Aufzeichnung pausieren").click();
    ok("Reihe pausiert (in der Datenbank und in der Anzeige)", await bis(async () => (await rz.innerText()).includes("pausiert") && (await j("/api/reihen")).find((x) => x.name === "Temperatur 1").pausiert, 5000));
    // Metadaten
    await rz.click({ button: "right" }); await menueEintrag(page, "Metadaten bearbeiten").click();
    ok("Metadaten: Kontextmenü führt zur Reihe", page.url().endsWith("settings/metadaten") && (await page.getByLabel("Alias", { exact: true }).inputValue()) === "Temperatur 1");
    await page.getByLabel("Einheit").fill("K"); await page.getByLabel("Tags, durch Komma getrennt").fill("a, b"); await page.getByLabel("Raum oder Gewerk").fill("Raum 9");
    await page.getByRole("radio", { name: "Zähler" }).click();
    await page.getByRole("button", { name: "Speichern" }).click();
    const meta = await bis(async () => { const r = (await j("/api/reihen")).find((x) => x.topic === "quelle-a/gruppe-1/temperatur"); return r.einheit === "K" && r.art === "zaehler" && r.raum === "Raum 9" && r.tags.join() === "a,b" ? r : false; }, 5000);
    ok("Metadaten gespeichert (Name, Einheit, Raum, Tags, Art) und beim Server angekommen", !!meta && await bis(async () => (await page.locator(".meldung", { hasText: "Metadaten gespeichert" }).count()) === 1 && (await page.getByRole("button", { name: "Speichern" }).isDisabled()), 4000));
    // Aufbewahrung
    await page.getByRole("link", { name: "Aufbewahrung" }).click(); await page.waitForSelector("#a-titel");
    await bis(async () => (await page.locator(".settings-inhalt").innerText()).includes("Datenbankgröße"), 5000);
    const aufb = await page.locator(".settings-inhalt").innerText();
    ok("Aufbewahrung: Rohwerte 90 Tage, Kennzahlen unbegrenzt, Datenbankgröße", aufb.includes("90 Tage") && aufb.includes("unbegrenzt") && /Datenbankgröße\s*\d+,\d+ (MB|GB)/.test(aufb), aufb.slice(0, 300));
    // System, Broker weg und wieder da (F: sichtbar „getrennt“)
    await page.getByRole("link", { name: "System" }).click(); await page.waitForSelector("#s-titel");
    await bis(async () => (await page.locator(".settings-inhalt").innerText()).includes("vorhanden"), 5000);
    const sys = await page.locator(".settings-inhalt").innerText();
    ok("System: Collector-Status, Schlüssel vorhanden, Ereignisse", sys.includes("läuft") && sys.includes("vorhanden") && (await page.locator(".ereignisse li").count()) >= 2, sys.slice(0, 300));
    ok("System: Ereignisse mit Zeit in Berliner Zeit", /\d{2}\.\d{2}\.\d{4} \d{2}:\d{2}:\d{2}/.test(await page.locator(".ereignisse li").first().innerText()));
    if (STACK) {
      await page.getByRole("link", { name: "Broker" }).click(); await page.waitForSelector("tr[data-broker]");
      const eins = page.locator("tr[data-broker]").first();
      execFileSync("bash", [STACK, "stop", "mosquitto"]);
      ok("Broker nicht erreichbar: Oberfläche zeigt „getrennt“ (F)", await bis(async () => (await eins.locator("[data-status]").getAttribute("data-status")) === "getrennt", 30000));
      execFileSync("bash", [STACK, "start", "mosquitto"]);
      ok("Broker wieder da: Collector verbindet sich selbst neu, Status „verbunden“ (F)", await bis(async () => (await eins.locator("[data-status]").getAttribute("data-status")) === "verbunden", 40000));
      await page.getByRole("link", { name: "System" }).click(); await page.waitForSelector("#e-titel");
      await page.getByRole("radio", { name: "Warnungen" }).click();
      ok("System: Ereignisse filterbar, „getrennt“ steht als Warnung", await bis(async () => (await page.locator(".ereignisse li").count()) >= 1 && (await page.locator('.ereignisse li[data-stufe="info"]').count()) === 0, 8000));
    } else ok("Broker-Ausfall (F) ohne --stack nicht geprüft", false, "--stack fehlt");
    await ctx.close();
  }

  if (gruppe("Topics: Baum live, Zeit in Berliner Zeit, Auswahl, Muster, Kontextmenü")) {
    const { ctx, page } = await neu(1440, 900, "topics");
    await page.waitForSelector('[data-topic="quelle-b/gruppe-4/helligkeit"]');
    const zeile = await page.locator('[data-topic="quelle-b/gruppe-4/helligkeit"]').innerText();
    ok("Baum zeigt letzten Wert und Zeit (hh:mm:ss, Berliner Zeit)", /\d{2}:\d{2}:\d{2}/.test(zeile) && Math.abs(+zeile.match(/(\d{2}):(\d{2}):\d{2}/)[1] * 60 + +zeile.match(/(\d{2}):(\d{2}):\d{2}/)[2] - berlinHM(Date.now())) <= 2, zeile);
    ok("JSON-Nachricht zerlegt in einzeln wählbare Felder", (await page.locator('[data-feld="feuchte"]').count()) === 1 && (await page.locator('[data-feld="druck"]').count()) === 1);
    ok("reiner Text ist nicht aufzeichenbar", (await page.locator('[data-topic="quelle-a/gruppe-3/meldung"] [role="switch"]').count()) === 0);
    ok("Textfeld im JSON ist nur Anzeige", (await page.locator('[data-feld="modus"] [role="switch"]').count()) === 0);
    const status = (await j("/api/reihen")).find((r) => r.topic === "quelle-a/gruppe-3/status");
    await sj("PATCH", `/api/auswahl/${status.auswahl_id}`, { aktiv: false });
    await page.reload(); await page.waitForSelector('[data-topic="quelle-a/gruppe-3/status"]');
    const swStatus = page.getByRole("switch", { name: "Aufzeichnen quelle-a/gruppe-3/status" });
    ok("pausierte Reihe zeigt den Schalter aus", await bis(async () => (await swStatus.getAttribute("aria-checked")) === "false", 8000));
    await swStatus.click();
    ok("Klick auf den Schalter setzt die pausierte Aufzeichnung fort (beendet sie nicht)", await bis(async () => (await swStatus.getAttribute("aria-checked")) === "true" && (await j("/api/reihen")).find((r) => r.id === status.id).pausiert === false, 8000));
    const sw = page.getByRole("switch", { name: "Aufzeichnen quelle-b/gruppe-4/helligkeit" });
    ok("Auswahl zu Beginn aus", (await sw.getAttribute("aria-checked")) === "false");
    await sw.click();
    ok("Topic einzeln zur Aufzeichnung gewählt (Reihe beim Server angelegt)", await bis(async () => (await sw.getAttribute("aria-checked")) === "true" && (await j("/api/reihen")).some((r) => r.topic === "quelle-b/gruppe-4/helligkeit"), 8000));
    await page.getByLabel("Muster", { exact: true }).fill("quelle-b/gruppe-4/#");
    ok("Muster mit # zeigt Treffer", (await page.getByTestId("muster-treffer").innerText()).includes("2 Topics passen"));
    await page.getByLabel("Muster", { exact: true }).fill("quelle-b/+/spannung");
    ok("Muster mit + trifft genau eine Ebene", (await page.getByTestId("muster-treffer").innerText()).includes("1 Topics passen"));
    await page.getByLabel("Muster", { exact: true }).fill("a/#/b");
    ok("ungültiges Muster wird erklärt", (await page.getByTestId("muster-treffer").innerText()).includes("Ungültiges Muster"));
    await page.getByLabel("Muster", { exact: true }).fill("quelle-b/+/spannung");
    await page.getByRole("button", { name: "Muster aufzeichnen" }).click();
    ok("Muster aufgezeichnet und gespeichert", await bis(async () => (await page.locator(".muster-liste li", { hasText: "quelle-b/+/spannung" }).count()) === 1 && (await page.getByRole("switch", { name: "Aufzeichnen quelle-b/gruppe-2/spannung" }).getAttribute("aria-checked")) === "true" && (await j("/api/auswahl")).some((a) => a.muster === "quelle-b/+/spannung"), 8000));
    await page.locator('[data-topic="quelle-a/gruppe-1/temperatur"]').click({ button: "right" });
    ok("Kontextmenü am Topic: Aufzeichnung beenden, Metadaten, Muster, kopieren", await menueEintrag(page, "Aufzeichnung beenden").isVisible() && await menueEintrag(page, "Metadaten bearbeiten").isVisible() && await menueEintrag(page, "Als Muster übernehmen").isVisible() && await menueEintrag(page, "Topic kopieren").isVisible());
    await menueEintrag(page, "Als Muster übernehmen").click();
    ok("„Als Muster übernehmen“ füllt das Musterfeld", (await page.getByLabel("Muster", { exact: true }).inputValue()) === "quelle-a/gruppe-1/temperatur");
    await page.getByLabel("Topics filtern").fill("helligkeit");
    ok("Filter reduziert den Baum", (await page.locator(".baum-zeile[data-blatt='ja']").count()) === 1);
    await page.getByLabel("Topics filtern").fill("");
    // live: Wert ändert sich, neues Topic erscheint ohne Neuladen
    const wertA = await page.locator('[data-topic="quelle-a/gruppe-1/temperatur"] .baum-wert').innerText();
    ok("Baum live: letzter Wert ändert sich von selbst", await bis(async () => (await page.locator('[data-topic="quelle-a/gruppe-1/temperatur"] .baum-wert').innerText()) !== wertA, 15000), wertA);
    const neuesTopic = `quelle-c/neu/wert-${Date.now() % 100000}`;
    await sende(MQTT, neuesTopic, "42");
    ok("Baum live: neues Topic erscheint ohne Neuladen", await bis(() => page.locator(`[data-topic="${neuesTopic}"]`).count().then((n) => n === 1), 15000), neuesTopic);
    await ctx.close();
  }

  if (gruppe("Topics: Suche, Schnellfilter, Quelle, Trefferzahl, Zurücksetzen, Erhalt beim Seitenwechsel, alle sichtbaren aufzeichnen")) {
    const { ctx, page } = await neu(1440, 900, "topics");
    await page.waitForSelector('[data-topic="quelle-c/18/total"]');
    const brokerId = (await j("/api/broker"))[0].id;
    const baumApi = async () => (await j(`/api/broker/${brokerId}/baum`)).topics;
    const zahlText = () => page.getByTestId("filter-zahl").innerText();
    const blaetter = () => page.locator(".baum-zeile[data-blatt='ja']:not([data-feld])");
    const gesamt = (await baumApi()).length;
    ok("Trefferzahl ohne Filter: „n von n“", await bis(async () => { const m = (await zahlText()).match(/^(\d+) von (\d+)$/); return m && m[1] === m[2] && +m[2] >= gesamt; }, 8000), await zahlText());
    const suche = page.getByLabel("Topics filtern");
    await suche.fill("TEMPERATUR  Gruppe-1");
    ok("Suche: mehrere Wörter, Groß-/Kleinschreibung egal, Trefferzahl „1 von n“", await bis(async () => /^1 von \d+$/.test(await zahlText()), 5000) && (await blaetter().count()) === 1 && (await page.locator('[data-topic="quelle-a/gruppe-1/temperatur"]').count()) === 1, await zahlText());
    ok("Suche: Treffer sind aufgeklappt, der Rest ist ausgeblendet", await page.locator('[data-topic="quelle-b/gruppe-2/leistung"]').count() === 0 && await page.locator('[data-topic="quelle-a/gruppe-1/temperatur"]').isVisible());
    await suche.fill("temperatur zzz-gibt-es-nicht");
    ok("Suche ohne Treffer: „0 von n“ und Hinweis", await bis(async () => /^0 von/.test(await zahlText()) && (await page.locator(".baum-leer").count()) === 1, 5000));
    await page.getByRole("button", { name: "Filter zurücksetzen" }).click();
    ok("Zurücksetzen leert das Suchfeld und zeigt wieder alles", await suche.inputValue() === "" && await bis(async () => { const m = (await zahlText()).match(/^(\d+) von (\d+)$/); return m && m[1] === m[2]; }, 5000));
    ok("Zurücksetzen ist ohne Filter ausgegraut", await page.getByRole("button", { name: "Filter zurücksetzen" }).isDisabled());

    const chip = (n) => page.getByRole("button", { name: n, exact: true });
    await chip("Nur Zahlen und Zustände").click();
    ok("„Nur Zahlen und Zustände“ blendet reinen Text aus", await bis(async () => (await page.locator('[data-topic="quelle-a/gruppe-3/meldung"]').count()) === 0 && (await page.locator('[data-topic="quelle-b/gruppe-4/helligkeit"]').count()) === 1, 5000) && (await chip("Nur Zahlen und Zustände").getAttribute("aria-pressed")) === "true");
    await page.getByRole("button", { name: "Filter zurücksetzen" }).click();
    await chip("Nur aufgezeichnete").click();
    const stande = async () => blaetter().evaluateAll((els) => els.map((e) => e.getAttribute("data-aufgezeichnet")));
    ok("„Nur aufgezeichnete“ zeigt nur aufgezeichnete (inkl. Temperatur)", await bis(async () => { const s = await stande(); return s.length >= 3 && s.every((x) => x === "ja"); }, 6000) && await page.locator('[data-topic="quelle-a/gruppe-1/temperatur"]').count() === 1);
    await chip("Nur nicht aufgezeichnete").click();
    ok("„Nur nicht aufgezeichnete“ löst die andere Marke ab und zeigt nur nicht aufgezeichnete", await bis(async () => { const s = await stande(); return s.length >= 3 && s.every((x) => x === "nein"); }, 6000) && (await chip("Nur aufgezeichnete").getAttribute("aria-pressed")) === "false" && await page.locator('[data-topic="quelle-a/gruppe-1/temperatur"]').count() === 0);
    await page.getByRole("button", { name: "Filter zurücksetzen" }).click();

    // „Aktiv in den letzten …“: ein Topic bekommt über eine abgefangene Antwort einen alten Zeitstempel
    await page.route(/\/api\/broker\/\d+\/baum/, async (route) => {
      const r = await route.fetch(); const d = await r.json();
      for (const t of d.topics) if (t.topic === "quelle-b/gruppe-4/schalter") t.zeit = new Date(Date.now() - 3 * 3600e3).toISOString();
      await route.fulfill({ response: r, json: d });
    });
    await page.reload(); await page.waitForSelector('[data-topic="quelle-b/gruppe-4/schalter"]');
    await chip("5 min").click();
    ok("„Aktiv in den letzten 5 min“ blendet das seit 3 h stille Topic aus", await bis(async () => (await page.locator('[data-topic="quelle-b/gruppe-4/schalter"]').count()) === 0 && (await page.locator('[data-topic="quelle-b/gruppe-4/helligkeit"]').count()) === 1, 6000));
    await chip("24 h").click();
    ok("Die Zeitstufen sind einzeln wählbar: bei 24 h ist das Topic wieder da", await bis(async () => (await page.locator('[data-topic="quelle-b/gruppe-4/schalter"]').count()) === 1, 6000) && (await chip("5 min").getAttribute("aria-pressed")) === "false");
    await page.getByRole("button", { name: "Filter zurücksetzen" }).click();

    // Quelle
    await page.getByLabel("Quelle (erste Ebene)").selectOption("quelle-c");
    ok("Quelle: nur die gewählte erste Ebene bleibt", await bis(async () => (await page.locator('[data-topic^="quelle-c/"]').count()) >= 4 && (await page.locator('[data-topic^="quelle-a/"]').count()) === 0, 6000));
    await page.getByRole("button", { name: "Filter zurücksetzen" }).click();
    await page.locator('.baum-zeile[data-blatt="nein"]', { has: page.locator('.baum-text[title="quelle-b"]') }).click({ button: "right" });
    await menueEintrag(page, "Nur diese Quelle zeigen").click();
    ok("Kontextmenü am Ast: „Nur diese Quelle zeigen“ setzt die Quelle", await bis(async () => (await page.getByLabel("Quelle (erste Ebene)").inputValue()) === "quelle-b" && (await page.locator('[data-topic^="quelle-a/"]').count()) === 0, 5000));
    await page.getByRole("button", { name: "Filter zurücksetzen" }).click();

    // Topic-Kontextmenü bleibt, auch mit Filter
    await suche.fill("temperatur");
    await page.locator('[data-topic="quelle-a/gruppe-1/temperatur"]').click({ button: "right" });
    ok("Kontextmenü am Topic bleibt bei aktivem Filter", await menueEintrag(page, "Topic kopieren").isVisible());
    await page.keyboard.press("Escape");

    // Erhalt beim Seitenwechsel und beim Neuladen der Seite
    await chip("Nur Zahlen und Zustände").click();
    await page.getByLabel("Quelle (erste Ebene)").selectOption("quelle-a");
    await page.getByRole("link", { name: "Einstellungen", exact: true }).click(); await page.waitForSelector(".app-haupt h1");
    await page.getByRole("link", { name: "Topics", exact: true }).click(); await page.waitForSelector('[data-testid="filter-zahl"]');
    ok("Filter bleiben beim Seitenwechsel erhalten", await suche.inputValue() === "temperatur" && (await chip("Nur Zahlen und Zustände").getAttribute("aria-pressed")) === "true" && (await page.getByLabel("Quelle (erste Ebene)").inputValue()) === "quelle-a");
    await page.reload(); await page.waitForSelector('[data-testid="filter-zahl"]');
    ok("Filter bleiben in der Sitzung auch nach dem Neuladen erhalten", await suche.inputValue() === "temperatur" && (await page.getByLabel("Quelle (erste Ebene)").inputValue()) === "quelle-a");
    await page.getByRole("button", { name: "Filter zurücksetzen" }).click();
    ok("Zurücksetzen löscht alle Filter (Text, Marken, Quelle)", await suche.inputValue() === "" && (await chip("Nur Zahlen und Zustände").getAttribute("aria-pressed")) === "false" && (await page.getByLabel("Quelle (erste Ebene)").inputValue()) === "");

    // Alle sichtbaren aufzeichnen
    const alle = page.getByRole("button", { name: "Alle sichtbaren aufzeichnen", exact: true });
    ok("„Alle sichtbaren aufzeichnen“ ist ohne Filter nicht möglich", await alle.isDisabled());
    await suche.fill("quelle-c");
    const neuErwartet = (await baumApi()).filter((t) => t.topic.startsWith("quelle-c/") && (t.typ === "zahl" || t.typ === "zustand")).length;
    const vorher = (await j("/api/reihen")).length;
    await alle.click();
    const text = await page.getByTestId("aufz-dialog-text").innerText();
    ok("Bestätigungsdialog nennt die Zahl der neuen Reihen", text.includes(`${neuErwartet} neue Reihen`) && neuErwartet >= 4, text + " erwartet " + neuErwartet);
    await page.getByRole("button", { name: "Abbrechen" }).click();
    ok("Abbrechen legt nichts an", (await j("/api/reihen")).length === vorher);
    await alle.click();
    await page.getByRole("button", { name: `${neuErwartet} Reihen anlegen` }).click();
    ok("Bestätigen legt genau diese Reihen an", await bis(async () => (await j("/api/reihen")).length === vorher + neuErwartet, 20000), `${(await j("/api/reihen")).length} statt ${vorher + neuErwartet}`);
    ok("Danach sind alle sichtbaren Topics aufgezeichnet (Schalter an)", await bis(async () => (await page.getByRole("switch", { name: "Aufzeichnen quelle-c/18/total" }).getAttribute("aria-checked")) === "true", 8000));
    // mehr als 200: viele erfundene Topics über eine abgefangene Antwort
    await page.route(/\/api\/broker\/\d+\/baum/, async (route) => {
      const r = await route.fetch(); const d = await r.json();
      for (let i = 0; i < 230; i++) d.topics.push({ topic: `masse/${i}/wert`, wert: String(i), zeit: new Date().toISOString(), typ: "zahl", felder: null, anzahl: 1 });
      await route.fulfill({ response: r, json: d });
    });
    await page.reload(); await page.waitForSelector('[data-testid="filter-zahl"]');
    await suche.fill("masse");
    await bis(async () => /^230 von/.test(await zahlText()), 8000);
    await alle.click();
    ok("Mehr als 200 Reihen: Hinweis, Bestätigen gesperrt", await page.getByRole("alert").isVisible() && await page.getByRole("button", { name: "230 Reihen anlegen" }).isDisabled());
    await page.getByRole("button", { name: "Abbrechen" }).click();
    await ctx.close();
  }

  for (const breite of [375, 390]) {
    if (!gruppe(`Topics am Telefon (${breite} px): Liste, kompakte Zeilen, natürliche Sortierung, zusammengefasste Ebenen`)) continue;
    const { ctx, page } = await neu(breite, 844, "topics");
    await page.waitForSelector(".liste-gruppe, .baum-zeile-gruppe");
    const w = () => page.evaluate(() => [document.documentElement.scrollWidth, innerWidth]);
    ok(`${breite} px: Suchfeld und Filter oben sichtbar, kein Überlauf`, await page.getByLabel("Topics filtern").isVisible() && (await w())[0] <= (await w())[1]);
    ok(`${breite} px: standardmäßig nur die erste Ebene (Äste zugeklappt, keine Blattzeilen in den Ästen)`, (await page.locator(".baum-zeile-gruppe").count()) >= 3 && (await page.locator(".liste-gruppe .baum-zeile-liste").count()) === 0);
    await page.locator(".gruppe-kopf", { hasText: "quelle-c" }).click();
    await page.waitForSelector('.baum-zeile-liste[data-topic="quelle-c/18/total"]');
    const reihenfolge = await page.locator('.baum-zeile-liste[data-topic^="quelle-c/"]:not([data-feld])').evaluateAll((e) => e.map((x) => x.getAttribute("data-topic")));
    const num = reihenfolge.filter((t) => /^quelle-c\/\d+\/total$/.test(t)).map((t) => +t.split("/")[1]);
    ok(`${breite} px: natürliche Sortierung (2 vor 18 vor 19 vor 20)`, num.length >= 4 && num.every((v, i) => i === 0 || num[i - 1] < v), num.join(","));
    const krume = await page.locator('.baum-zeile-liste[data-topic="quelle-c/18/total"] .krume').innerText();
    ok(`${breite} px: Ebene „18“ mit nur einem Kind ist zu „18/total“ zusammengefasst, Pfad als Brotkrumen`, krume.replace(/\s/g, "") === "…/18/total", krume);
    ok(`${breite} px: voller Pfad im Tooltip`, (await page.locator('.baum-zeile-liste[data-topic="quelle-c/18/total"] .krume').getAttribute("title")) === "quelle-c/18/total");
    await page.locator('.baum-zeile-liste[data-topic="quelle-c/18/total"] .krume').click();
    ok(`${breite} px: Tippen zeigt den vollen Pfad`, (await page.locator('.baum-zeile-liste[data-topic="quelle-c/18/total"] .krume').innerText()).trim() === "18/total" || (await page.locator('.baum-zeile-liste[data-topic="quelle-c/18/total"] .krume').getAttribute("data-voll")) === "ja");
    await page.locator('.baum-zeile-liste[data-topic="quelle-c/18/total"] .krume').click();
    const zeilen = await page.locator(".baum-zeile-liste").all();
    let maxH = 0, bad = "";
    for (const z of zeilen) {
      const b = await z.boundingBox(); if (!b) continue; maxH = Math.max(maxH, b.height);
      const sw = z.locator(".schalter, .marke").first(), menue = z.locator('button[aria-label^="Menü"]'), wert = z.locator(".baum-wert"), zt = z.locator(".baum-zeit"), kr = z.locator(".krume");
      const [bs, bm, bw, bz, bk] = await Promise.all([sw.boundingBox(), menue.boundingBox(), wert.boundingBox(), zt.boundingBox(), kr.boundingBox()]);
      if (!bs || !bm || !bw || !bz || !bk) { bad = "Teil fehlt"; break; }
      if (Math.abs(bw.y - bz.y) > 4) bad = `Wert und Zeit nicht in einer Zeile (${bw.y} / ${bz.y})`;
      else if (bz.y < bk.y + 20) bad = "Zeit unter dem Namen statt in der Zeile darunter";
      else if (Math.abs((bs.y + bs.height / 2) - (bm.y + bm.height / 2)) > 6) bad = "Schalter und Menü nicht in einer Zeile";
      else if (b.x + b.width - (bz.x + bz.width) > 16) bad = "Zeit nicht rechtsbündig";
      else if (!/^\d{2}:\d{2}:\d{2}$/.test((await zt.innerText()).trim())) bad = "Zeit nicht HH:MM:SS";
      else if (bm.width < 44 || bm.height < 44) bad = "Menü unter 44 px";
      if (bad) break;
    }
    ok(`${breite} px: jede Blattzeile höchstens 68 px hoch (größte ${Math.round(maxH)} px)`, zeilen.length >= 4 && maxH <= 68, String(maxH));
    ok(`${breite} px: Wert und Zeit in einer Zeile unter dem Pfad, Zeit rechts, Schalter und Menü in einer Zeile, Tippziele mindestens 44 px`, bad === "", bad);
    const sw1 = await page.getByRole("switch", { name: "Aufzeichnen quelle-c/18/total" }).boundingBox();
    ok(`${breite} px: Schalter mit Tippziel mindestens 44 px`, sw1.width >= 44 && sw1.height >= 44, JSON.stringify(sw1));
    await page.getByLabel("Topics filtern").fill("total");
    await page.waitForSelector('.baum-zeile-liste[data-topic="quelle-c/2/total"]');
    ok(`${breite} px: mit Filter stehen die Treffer offen, Zählung sichtbar`, /^\d+ von \d+$/.test(await page.getByTestId("filter-zahl").innerText()) && (await page.locator(".baum-zeile-liste").count()) >= 4);
    await page.mouse.wheel(0, 400); await page.waitForTimeout(200);
    const oben = await page.getByLabel("Topics filtern").boundingBox();
    ok(`${breite} px: Suchfeld bleibt beim Blättern oben sichtbar`, oben.y >= 0 && oben.y < 80, JSON.stringify(oben));
    ok(`${breite} px: kein seitliches Überlaufen mit Filter`, (await w())[0] <= (await w())[1]);
    await ctx.close();
  }

  if (gruppe("Handy 375 px: kein seitliches Überlaufen, Menü unten")) {
    const { ctx, page } = await neu(375, 812);
    for (const h of ["dashboard", "topics", "settings/broker", "settings/reihen", "settings/metadaten", "settings/aufbewahrung", "settings/system"]) {
      await page.goto(BASIS + "/#/" + h); await page.waitForSelector(".app-haupt h1"); await page.waitForTimeout(600);
      const w = await page.evaluate(() => [document.documentElement.scrollWidth, innerWidth]);
      ok(`375 px ${h}: kein Überlauf`, w[0] <= w[1], w.join(">"));
    }
    const nav = await page.locator(".seitenleiste").boundingBox();
    ok("Menü als Leiste unten", nav.y > 600 && nav.width >= 370);
    await ctx.close();
  }

  if (gruppe("HTTP-Eingang: Quelle anlegen, Schlüssel einmal, Beispiel kopierbar, letzte Eingänge, Namen im Baum")) {
    const { ctx, page } = await neu(1440, 900, "settings/eingang");
    for (const q of await j("/api/broker")) if (q.typ === "http") await j(`/api/broker/${q.id}`, { method: "DELETE" });
    await page.reload(); await page.waitForSelector(".app");
    ok("leere Seite mit Hinweis", await bis(async () => (await page.getByText("Noch keine HTTP-Quelle").count()) === 1, 5000));
    await page.getByRole("button", { name: "Quelle hinzufügen" }).click();
    const d = page.getByRole("dialog");
    ok("Absender ist Pflicht: Speichern erst mit Adresse", await d.getByRole("button", { name: "Speichern" }).isDisabled());
    await d.getByLabel("Name", { exact: true }).fill("Steuerung 1"); await d.getByLabel("Erlaubte Absender").fill("127.0.0.1");
    ok("Neue Namen: Standard ist Kandidat (Schalter aus)", (await d.getByRole("switch").getAttribute("aria-checked")) === "false");
    await d.getByRole("button", { name: "Speichern" }).click();
    const schl = page.locator('dialog code[data-kopier="Schlüssel"]');
    await schl.waitFor();
    const s = (await schl.innerText()).trim();
    ok("Schlüssel wird nach dem Anlegen angezeigt (mind. 32 Zeichen)", s.length >= 32, s.length);
    const befehl = await page.locator('dialog code[data-kopier="Befehl bei EIN (GET)"]').innerText();
    ok("fertiger Befehl für den virtuellen Ausgang mit Schlüssel und <v>", befehl.includes(`/eingang/${s}/`) && befehl.includes("wert=<v>"), befehl);
    ok("Kopierknöpfe für Schlüssel, Adresse und Befehle", (await page.locator("dialog .kopier-zeile button").count()) >= 5);
    await page.getByRole("button", { name: "Notiert, schließen" }).click();
    ok("Schlüssel danach weder in der Seite noch in der API", !(await page.content()).includes(s) && !JSON.stringify(await j("/api/broker")).includes(s));
    ok("Beispiel ohne Schlüssel bleibt sichtbar (Platzhalter)", (await page.locator('code[data-kopier="Befehl bei EIN (GET)"]').innerText()).includes("<schluessel>"));
    const zeile = page.locator("tr[data-quelle]", { hasText: "Steuerung 1" });
    ok("Quelle in der Tabelle: bereit, Kandidat, Limit", await bis(async () => (await zeile.locator("[data-status]").getAttribute("data-status")) === "bereit") && (await zeile.innerText()).includes("als Kandidat") && (await zeile.innerText()).includes("600/min"));
    const r1 = await fetch(`${BASIS}/eingang/${s}/gruppe-9/wert?wert=21,5`);
    ok("GET mit Komma-Dezimal: 202 Kandidat", r1.status === 202 && (await r1.text()) === "OK kandidat");
    const r0 = await fetch(`${BASIS}/eingang/${s.slice(0, -2)}xx/gruppe-9/wert?wert=1`);
    ok("falscher Schlüssel: 401", r0.status === 401);
    ok("letzte Eingänge zeigen den Kandidaten", await bis(async () => (await page.locator('.eingaenge li[data-ergebnis="kandidat"]', { hasText: "gruppe-9/wert = 21,5" }).count()) === 1, 8000));
    await zeile.click({ button: "right" }); await menueEintrag(page, "Namen im Topic-Baum zeigen").click();
    await page.waitForSelector(".app-haupt h1");
    ok("Topic-Baum der HTTP-Quelle zeigt den gesendeten Namen", await bis(async () => (await page.getByText("HTTP-Eingang bereit").count()) === 1 && (await page.getByRole("switch", { name: "Aufzeichnen gruppe-9/wert" }).count()) === 1, 10000));
    await page.getByRole("switch", { name: "Aufzeichnen gruppe-9/wert" }).click();
    ok("Auswahl im Baum legt die Reihe an", await bis(async () => (await j("/api/reihen")).some((r) => r.topic === "gruppe-9/wert"), 5000));
    const r2 = await fetch(`${BASIS}/eingang/${s}/gruppe-9/wert`, { method: "POST", body: "22.5°", headers: { "content-type": "text/xml" } });
    const reihe = (await j("/api/reihen")).find((r) => r.topic === "gruppe-9/wert");
    const w = await j(`/api/reihen/${reihe.id}/werte`);
    ok("POST mit Einheit im Wert wird aufgezeichnet", r2.status === 200 && w.length === 1 && w[0].wert === 22.5 && reihe.einheit === "°C", JSON.stringify([r2.status, w, reihe.einheit]));
    await page.goto(BASIS + "/#/settings/eingang"); await zeile.waitFor();
    await zeile.click({ button: "right" }); await menueEintrag(page, "Schlüssel erneuern").click();
    await page.getByRole("dialog").getByRole("button", { name: "Erneuern" }).click();
    await schl.waitFor();
    const s2 = (await schl.innerText()).trim();
    ok("Schlüssel erneuern zeigt einen neuen; der alte gilt nicht mehr", s2 !== s && (await fetch(`${BASIS}/eingang/${s}/gruppe-9/wert?wert=1`)).status === 401 && (await fetch(`${BASIS}/eingang/${s2}/gruppe-9/wert?wert=1`)).status === 200);
    await page.getByRole("button", { name: "Notiert, schließen" }).click();
    await page.setViewportSize({ width: 375, height: 800 }); await page.waitForTimeout(400);
    const breite = await page.evaluate(() => [document.documentElement.scrollWidth, innerWidth]);
    ok("375 px settings/eingang: kein Überlauf", breite[0] <= breite[1], breite.join(">"));
    for (const q of await j("/api/broker")) if (q.typ === "http") await j(`/api/broker/${q.id}`, { method: "DELETE" });
    await ctx.close();
  }

  if (gruppe("Alias: Legende, Tooltip, Topics-Seite (Desktop und Telefon), Esc, Neuladen")) {
    const BILDER = arg("--bilder");
    const A1 = "quelle-a/gruppe-1/temperatur";
    const { ctx, page } = await neu();
    const reihe = async (topic, feld = "") => (await j("/api/reihen")).find((r) => r.topic === topic && r.feld === feld);
    const r1 = await reihe(A1), r2 = await reihe("quelle-b/gruppe-2/leistung");
    await sj("PATCH", `/api/reihen/${r1.id}`, { name: A1 });          // Standardname: kein Alias gesetzt
    await page.reload(); await page.waitForSelector('[data-kachel-id="k1"] .chip');
    const chip = page.locator(`[data-kachel-id="k1"] .chip[data-reihe="${r1.id}"]`);
    ok("ohne Alias: Legende zeigt den kurzen Standard (letzte Ebene), nicht den ganzen Pfad", (await chip.innerText()).trim() === "temperatur (°C)", await chip.innerText());
    ok("ohne Alias: voller Topic-Pfad im Tooltip der Legende", (await chip.getAttribute("title")) === A1);
    // (a) Legende: Kontextmenü, Esc bricht ab, Enter speichert
    await chip.click({ button: "right" });
    ok("Reihenmenü hat „Alias ändern“", await menueEintrag(page, "Alias ändern").isVisible());
    await menueEintrag(page, "Alias ändern").click();
    const dlg = page.getByRole("dialog", { name: "Alias ändern" });
    ok("Alias-Dialog mit Eingabefeld und Topic-Pfad", await dlg.getByLabel("Alias").isVisible() && (await dlg.innerText()).includes(A1));
    await dlg.getByLabel("Alias").fill("Wird nicht gespeichert"); await page.keyboard.press("Escape");
    ok("Esc bricht ab: Dialog zu, Name unverändert", await bis(async () => (await page.getByRole("dialog").count()) === 0, 3000) && (await reihe(A1)).name === A1 && (await chip.innerText()).trim() === "temperatur (°C)");
    await chip.click({ button: "right" }); await menueEintrag(page, "Alias ändern").click();
    await dlg.getByLabel("Alias").fill("Vorlauf Heizkreis"); await page.keyboard.press("Enter");
    ok("Enter speichert: Legende zeigt den Alias", await bis(async () => (await chip.innerText()).trim() === "Vorlauf Heizkreis (°C)", 5000), await chip.innerText());
    ok("Alias steht per PATCH in der API (Feld name)", (await reihe(A1)).name === "Vorlauf Heizkreis");
    await page.reload(); await page.waitForSelector('[data-kachel-id="k1"] .chip');
    ok("Alias bleibt nach dem Neuladen", (await chip.innerText()).trim() === "Vorlauf Heizkreis (°C)");
    await sj("PATCH", `/api/reihen/${r2.id}`, { name: "Kessel Leistung" });
    await page.reload(); await page.waitForSelector('[data-kachel-id="k1"] .chip'); await page.waitForTimeout(1200);
    // Tooltip im Diagramm: Alias, Wert mit Einheit, Zeit, klein der Topic-Pfad
    const dia = page.locator('[data-kachel-id="k1"] .diagramm'), box = await dia.boundingBox();
    await page.mouse.move(box.x + box.width * 0.6, box.y + box.height * 0.4); await page.mouse.move(box.x + box.width * 0.62, box.y + box.height * 0.42);
    const tip = await bis(async () => { const t = await dia.innerText(); return t.includes("Vorlauf Heizkreis") ? t : false; }, 6000);
    ok("Tooltip: Alias der Reihe", !!tip, String(tip));
    ok("Tooltip: Wert mit Einheit (°C)", /\d,\d\s°C/.test(tip || ""), String(tip));
    ok("Tooltip: Zeit mit Datum und Uhrzeit", /\d{2}\.\d{2}\.\d{4} \d{2}:\d{2}:\d{2}/.test(tip || ""), String(tip));
    ok("Tooltip: Topic-Pfad klein darunter", (tip || "").includes(A1));
    if (BILDER) await page.locator('[data-kachel-id="k1"]').screenshot({ path: BILDER + "/desktop-diagramm-alias.png" });
    // Alias entfernen: leere Eingabe = Standard
    await chip.click({ button: "right" }); await menueEintrag(page, "Alias ändern").click();
    await dlg.getByLabel("Alias").fill(""); await page.keyboard.press("Enter");
    ok("Leerer Alias setzt den Standardnamen zurück", await bis(async () => (await reihe(A1)).name === A1 && (await chip.innerText()).trim() === "temperatur (°C)", 5000));
    // (c) Einstellungen › Reihen: Feld heißt „Alias“
    await page.goto(BASIS + "/#/settings/metadaten"); await page.waitForSelector(".app-haupt h1");
    ok("Einstellungen › Metadaten: das Feld heißt „Alias“", (await page.locator("label.feld > span", { hasText: /^Alias/ }).count()) === 1);
    // (b) Topics-Seite am Desktop: Alias an aufgezeichnetem Topic, Aufzeichnen mit Alias
    await page.goto(BASIS + "/#/topics"); await page.waitForSelector(".baum-zeile");
    await page.getByLabel("Topics filtern").fill("gruppe-");
    const zeile = page.locator(`.baum-zeile[data-topic="${A1}"]`);
    await zeile.waitFor(); await zeile.click({ button: "right" });
    ok("Topics (Desktop): Menü am aufgezeichneten Topic hat „Alias ändern“", await menueEintrag(page, "Alias ändern").isVisible());
    await menueEintrag(page, "Alias ändern").click();
    await dlg.getByLabel("Alias").fill("Raumtemperatur"); await page.keyboard.press("Enter");
    ok("Topics (Desktop): Alias steht an der Zeile, API gleich", await bis(async () => (await zeile.locator(".alias-marke").innerText()) === "Raumtemperatur" && (await reihe(A1)).name === "Raumtemperatur", 5000));
    const neuT = "quelle-b/gruppe-2/spannung", z2 = page.locator(`.baum-zeile[data-topic="${neuT}"]`);
    await z2.waitFor(); await z2.click({ button: "right" });
    ok("Topics (Desktop): Menü an nicht aufgezeichnetem Topic hat „Mit Alias aufzeichnen“", await menueEintrag(page, "Mit Alias aufzeichnen").isVisible());
    await menueEintrag(page, "Mit Alias aufzeichnen").click();
    await page.getByRole("dialog").getByLabel("Alias").fill("Netzspannung"); await page.keyboard.press("Enter");
    ok("Topics (Desktop): Aufzeichnen mit Alias legt die Reihe mit diesem Alias an", await bis(async () => (await reihe(neuT))?.name === "Netzspannung", 8000));
    // Dashboard: die Reihe erscheint mit Alias in der Auswahl
    await page.goto(BASIS + "/#/dashboard"); await page.waitForSelector('[data-kachel-id="k1"] .chip');
    ok("Dashboard: Alias in „Reihe hinzufügen“", (await page.locator('[data-kachel-id="k2"] select option', { hasText: "Netzspannung" }).count()) === 1);
    // Junge Reihe: der linke Rand der Zeitachse ist der erste Wert (mindestens 10 Minuten Spanne), nicht der Fensteranfang
    // linker Rand = erster Wert im Fenster (Messraster der Vorgeschichte 5 Minuten)
    const jetztMs = Date.now(), links24 = +(await page.locator('[data-kachel-id="k1"] .diagramm').getAttribute("data-links"));
    ok("Alte Reihen (50 h Vorgeschichte): Achse beginnt am Fensteranfang (24 h)", (jetztMs - links24) <= 86400e3 + 60e3 && (jetztMs - links24) >= 86400e3 - 6 * 60e3, `${(jetztMs - links24) / 3600e3} h, Zeitraum ${await page.getByRole("radio", { checked: true }).first().innerText()}, ${await page.evaluate(() => location.hash)}`);
    // Zeitraum „Tag“ steht nach „24 Std“; linker Rand = heute 0:00 Berliner Zeit (bzw. 10 Minuten vor jetzt kurz nach Mitternacht)
    const radios = await page.getByRole("radio").allInnerTexts();
    ok("Zeitbereich: „Tag“ steht direkt nach „24 Std“", radios.indexOf("Tag") === radios.indexOf("24 Std") + 1 && radios.indexOf("Tag") > 0, radios.join("|"));
    await page.getByRole("radio", { name: "Tag", exact: true }).click(); await page.waitForTimeout(1200);
    const jetzt2 = Date.now(), erw = linkerRand(tagesanfang(jetzt2), jetzt2, -Infinity), ist = +(await page.locator('[data-kachel-id="k1"] .diagramm').getAttribute("data-links"));
    const tagVon = tagesanfang(jetzt2);   // der Rand ist 0:00 oder, falls der erste Wert des Tages später kommt (Aufbau), dieser Wert (Messraster 5 Minuten)
    ok("Zeitraum Tag: linker Rand = heute 0:00 Berliner Zeit (oder erster Wert des Tages)", ist >= Math.min(erw, tagVon) - 15e3 && ist <= Math.min(tagVon + 6 * 60e3, jetzt2 - 10 * 60e3 + 15e3) && (await page.locator('[data-kachel-id="k1"] .diagramm').getAttribute("data-tag")) === "ja", `${new Date(ist).toISOString()} statt ${new Date(erw).toISOString()}`);
    await page.getByRole("radio", { name: "24 Std", exact: true }).click(); await page.waitForTimeout(800);
    await page.getByRole("button", { name: "Diagramm hinzufügen" }).click();
    const jung = page.locator("article.kachel", { hasText: "Neues Diagramm" }).last();
    await jung.getByLabel(/hinzufügen/).selectOption({ label: "Netzspannung" });
    await jung.locator('.diagramm[data-reihen="1"]').waitFor();
    const lj = async () => +(await jung.locator(".diagramm").getAttribute("data-links"));
    ok("Junge Reihe: linker Rand ist der erste Wert (10 Minuten Mindestspanne), nicht 24 h zurück", await bis(async () => { const d = Date.now() - (await lj()); return d > 9.5 * 60e3 && d < 10.6 * 60e3; }, 15000), String((Date.now() - await lj()) / 60e3));
    const l1 = await lj(); await page.waitForTimeout(3500);
    ok("Live: der linke Rand springt nicht, solange die Spanne unter dem Fenster liegt (bleibt Mindestspanne vor jetzt)", Math.abs((Date.now() - (await lj())) - 10 * 60e3) < 70e3 && (await lj()) >= l1);
    if (BILDER) await page.waitForTimeout(13000);   // Diagramme holen Werte alle 10 Sekunden: erst dann ist die Linie der jungen Reihe im Bild
    if (BILDER) await jung.screenshot({ path: BILDER + "/desktop-junge-reihe.png" });
    await ctx.close();
    // Telefon
    for (const breite of [375, 390]) {
      const t = await neu(breite, 844, "topics");
      const rr = await reihe(A1);
      await sj("PATCH", `/api/reihen/${rr.id}`, { name: breite === 375 ? "Raumtemperatur" : "Raumtemperatur Telefon" });
      await t.page.reload(); await t.page.waitForSelector(".baum-zeile-gruppe, .liste-gruppe");
      await t.page.getByLabel("Topics filtern").fill("gruppe-1");
      const lz = t.page.locator(`.baum-zeile-liste[data-topic="${A1}"]`); await lz.waitFor();
      ok(`${breite} px Topics: Alias unter dem Pfad sichtbar`, await bis(async () => (await lz.locator(".alias-marke").count()) === 1, 5000));
      const w = await t.page.evaluate(() => [document.documentElement.scrollWidth, innerWidth]);
      ok(`${breite} px Topics: kein Überlauf mit Alias`, w[0] <= w[1], w.join(">"));
      await lz.locator('button[aria-label^="Menü"]').click();
      ok(`${breite} px Topics: Menü hat „Alias ändern“`, await menueEintrag(t.page, "Alias ändern").isVisible());
      await menueEintrag(t.page, "Alias ändern").click();
      const d2 = t.page.getByRole("dialog", { name: "Alias ändern" });
      const db = await d2.boundingBox();
      ok(`${breite} px Topics: Alias-Dialog passt in die Breite`, !!db && db.x >= 0 && db.x + db.width <= breite, JSON.stringify(db));
      await d2.getByLabel("Alias").fill("Raum Telefon"); await t.page.keyboard.press("Enter");
      ok(`${breite} px Topics: Alias gespeichert und in der Liste`, await bis(async () => (await lz.locator(".alias-marke").innerText()) === "Raum Telefon" && (await reihe(A1)).name === "Raum Telefon", 5000));
      if (BILDER && breite === 390) await t.page.screenshot({ path: BILDER + "/telefon-topics-alias.png" });
      await t.ctx.close();
    }
  }

  if (gruppe("Theme-Designer: Palette, Ebenen, Lesbarkeit, Speichern, Standard, Neuladen, Löschen, Export und Import")) {
    const aufraeumen = async () => { const d = await j("/api/darstellung"); for (const e of d.eigene) await j(`/api/darstellung/eigene/${e.id}`, { method: "DELETE" }); await sj("PUT", "/api/darstellung", { standard: "tahini", stil: "offen" }); };
    await aufraeumen();
    const { ctx, page } = await neu(1440, 900, "settings/darstellung");
    const rgbVon = (h) => `rgb(${[1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16)).join(", ")})`;
    const hexe = () => page.evaluate(() => Object.fromEntries(["grund", "karte", "akzent"].map((e) => [e, document.querySelector(`[data-hex="${e}"]`).value.toUpperCase()])));
    const koerper = () => page.evaluate(() => getComputedStyle(document.body).backgroundColor);
    const ampel = (id) => page.locator(`[data-pruefung="${id}"]`).getAttribute("data-ampel");
    // wait for an expected end state (not for any change): the hex fields follow the state, a read right after a click can be early on a slow runner
    const hexBis = (erwartet, ms = 3000) => bis(async () => { const h = await hexe(); return Object.keys(erwartet).every((e) => h[e] === erwartet[e]); }, ms);
    const setzeHex = async (e, h) => { await page.locator(`[data-hex="${e}"]`).fill(h); await page.locator(`[data-hex="${e}"]`).blur(); };
    await page.getByRole("button", { name: "Eigenes Theme erstellen" }).click();
    ok("Designer öffnet unter Einstellungen › Darstellung › Eigenes Theme", await bis(async () => (await page.evaluate(() => location.hash)) === "#/settings/darstellung/designer" && (await page.getByRole("heading", { name: "Eigenes Theme" }).count()) === 1, 3000));
    ok("Live-Vorschau aktiv (Startfarben des aktiven Themes Tahini)", (await page.evaluate(() => document.documentElement.getAttribute("data-theme"))) === "eigen-vorschau" && (await hexe()).grund === "#DBD3BC");
    // Palette übernehmen: vier Farben auf drei Ebenen verteilt, die Oberfläche übernimmt sie sofort
    await page.locator("[data-palette-gruppe]").selectOption("ozean");
    const pal = JSON.parse(await readFile(new URL("../src/theme/paletten.json", import.meta.url), "utf8")).gruppen.find((g) => g.id === "ozean").paletten[0];
    await page.locator(`[data-palette="${pal.id}"]`).click();
    await bis(async () => { const h = Object.values(await hexe()); return new Set(h).size === 3 && h.every((x) => pal.farben.includes(x)); }, 3000);
    const h1 = await hexe();
    ok("Palette übernommen: drei verschiedene Farben aus der Palette", new Set(Object.values(h1)).size === 3 && Object.values(h1).every((x) => pal.farben.includes(x)), JSON.stringify(h1));
    ok("ganze Oberfläche zeigt den neuen Hintergrund sofort", await bis(async () => (await koerper()) === rgbVon(h1.grund), 3000), await koerper());
    ok("Alternativen angeboten", (await page.locator("[data-alternative]").count()) >= 2);
    // Regression: a hex field that keeps focus (a tap on a button does not move focus in Safari; a script click never does)
    // must follow a new distribution like the other fields. Before, the focus guard left it on the old value while the page changed.
    await page.locator('[data-hex="akzent"]').focus();
    await page.evaluate(() => document.querySelector('[data-alternative="2"]').click());
    ok("Alternative while a hex field has focus: all three hex fields follow the state", await bis(async () => {
      const h = await hexe(), akzentVar = await page.evaluate(() => getComputedStyle(document.documentElement).getPropertyValue("--akzent").trim().toUpperCase());
      return JSON.stringify(h) !== JSON.stringify(h1) && (await koerper()) === rgbVon(h.grund) && akzentVar === h.akzent;
    }, 3000), JSON.stringify(await hexe()));
    await page.locator('[data-alternative="1"]').click();
    // wait until the fields have changed instead of reading right after the click
    await bis(async () => JSON.stringify(await hexe()) !== JSON.stringify(h1), 3000);
    const h2 = await hexe();
    ok("Alternative gewählt: andere Verteilung", JSON.stringify(h2) !== JSON.stringify(h1));
    await page.locator("[data-tauschen]").click();
    await hexBis({ grund: h2.karte, karte: h2.grund, akzent: h2.akzent });
    const h3 = await hexe();
    ok("Ebenen tauschen: Hintergrund und Vordergrund getauscht", h3.grund === h2.karte && h3.karte === h2.grund && h3.akzent === h2.akzent);
    // Ebene ändern: per Hex-Eingabe und per Farbfeld (auch mit der Tastatur)
    await setzeHex("akzent", "#00b4d8");
    ok("Hex-Eingabe setzt den Akzent sofort (Variable --akzent)", await bis(async () => (await page.evaluate(() => getComputedStyle(document.documentElement).getPropertyValue("--akzent").trim().toUpperCase())) === "#00B4D8", 3000));
    await page.locator('[data-farbe-waehlen="grund"]').click();
    const felder = page.locator('[data-ebene="grund"] [data-farbfeld]');
    ok("Farbfelder der Gruppe sichtbar", (await felder.count()) >= 20, String(await felder.count()));
    await page.locator('[data-ebene="grund"] select').selectOption("pastell");
    const erstes = await felder.first().getAttribute("data-farbfeld");
    await felder.first().click();
    ok("Farbfeld setzt den Hintergrund", await hexBis({ grund: erstes }));
    await felder.first().focus(); await page.keyboard.press("ArrowRight"); await page.keyboard.press("Enter");
    const zweites = await felder.nth(1).getAttribute("data-farbfeld");
    ok("Farbfelder per Tastatur (Pfeil, Enter)", await hexBis({ grund: zweites }), `${(await hexe()).grund} ${zweites}`);
    // Lesbarkeit: Ampel je Kombination, Erklärung und „Lesbar machen“
    await setzeHex("grund", "#ffffff"); await setzeHex("karte", "#f0f0f0"); await setzeHex("akzent", "#ffff00");
    ok("Ampel rot bei Text und Akzent-Text", (await ampel("text")) === "schlecht" && (await ampel("akzentText")) === "schlecht");
    ok("Erklärung zum Problem sichtbar", (await page.locator('[data-pruefung="text"]').innerText()).includes("Ziel 4,5:1"));
    await page.locator('[data-lesbar="text"]').click(); await page.locator('[data-lesbar="akzentText"]').click();
    if (await page.locator('[data-lesbar="rand"]').count()) await page.locator('[data-lesbar="rand"]').click();
    await bis(async () => (await ampel("text")) === "gut" && (await ampel("akzentText")) === "gut", 3000);
    const h4 = await hexe();
    ok("Lesbar machen: Text und Akzent-Text grün, Farben nur abgestuft", (await ampel("text")) === "gut" && (await ampel("akzentText")) === "gut" && h4.grund === "#FFFFFF" && h4.karte !== "#F0F0F0" && h4.akzent !== "#FFFF00", JSON.stringify(h4));
    // Freie Farben: Hex-Code ohne #, dreistellig, mit Leerzeichen aus der Zwischenablage, ungültig, Farbwähler, Kennzeichnung
    {
      const feld = (e) => page.locator(`[data-hex="${e}"]`), meldung = (e) => page.locator(`[data-ebene="${e}"] [data-hex-meldung]`);
      const akz = () => page.evaluate(() => getComputedStyle(document.documentElement).getPropertyValue("--akzent").trim().toUpperCase());
      ok("Hex-Feld sichtbar beschriftet mit Platzhalter, Monospace, breit genug", (await page.locator('[data-ebene="akzent"] label.feld-hex > span').innerText()) === "Hex-Code" && (await feld("akzent").getAttribute("placeholder")) === "#1D2137"
        && (await feld("akzent").evaluate((el) => getComputedStyle(el).fontFamily.toLowerCase().includes("mono") && el.getBoundingClientRect().width >= 120)));
      // Zeichen für Zeichen tippen: das Feld enthält nach jedem Zeichen genau den getippten Text (keine Autovervollständigung, keine Rückschreibung)
      await feld("akzent").fill(""); await feld("akzent").focus();
      let getippt = "", rein = true;
      for (const z of "1d2137") { await page.keyboard.type(z); getippt += z; await page.waitForTimeout(60); if ((await feld("akzent").inputValue()) !== getippt) { rein = false; break; } }
      ok("Tippen Zeichen für Zeichen (1d2137): Feldtext bleibt genau der getippte Text", rein, await feld("akzent").inputValue());
      await feld("akzent").press("Enter");
      ok("Enter übernimmt 1d2137 als #1D2137", await bis(async () => (await akz()) === "#1D2137" && (await feld("akzent").inputValue()) === "#1D2137", 3000));
      await feld("akzent").fill(""); await feld("akzent").focus(); await page.keyboard.type("#abc"); await page.waitForTimeout(150);
      ok("dreistellig wird beim Tippen nicht übernommen und nicht erweitert", (await feld("akzent").inputValue()) === "#abc" && (await akz()) === "#1D2137");
      await feld("akzent").press("Enter");
      ok("#abc + Enter ergibt #AABBCC", await bis(async () => (await akz()) === "#AABBCC", 3000));
      await feld("akzent").fill("#9"); await feld("akzent").focus();
      await page.locator('[data-farbwaehler="akzent"]').evaluate((el) => { const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set; set.call(el, "#778899"); el.dispatchEvent(new Event("input", { bubbles: true })); });
      ok("Farbwähler überschreibt das Feld nicht, solange es den Fokus hat", (await feld("akzent").inputValue()) === "#9" && (await akz()) === "#778899");
      await feld("akzent").fill("ff6216"); await feld("akzent").press("Enter");
      ok("freier Hex ohne # wird übernommen (Enter)", await bis(async () => (await akz()) === "#FF6216", 3000) && (await hexe()).akzent === "#FF6216");
      await feld("akzent").fill("  #0af "); await feld("akzent").press("Enter");
      ok("dreistelliger Hex mit Leerzeichen und # wird erweitert", await bis(async () => (await akz()) === "#00AAFF", 3000) && (await feld("akzent").inputValue()) === "#00AAFF");
      await feld("akzent").fill(" #AbCdEf\t"); await feld("akzent").press("Enter");
      ok("Groß- und Kleinschreibung gemischt, Leerzeichen und Tabulator aus der Zwischenablage", await bis(async () => (await akz()) === "#ABCDEF", 3000));
      await feld("akzent").fill("#12G456");
      ok("ungültiger Hex: klare Meldung am Feld, Feld als ungültig markiert", (await meldung("akzent").getAttribute("data-hex-meldung")) === "fehler" && (await meldung("akzent").innerText()).includes("kein Hex-Code") && (await feld("akzent").getAttribute("aria-invalid")) === "true");
      await feld("akzent").press("Enter");
      ok("ungültiger Hex: alter Wert bleibt, auch nach Enter", (await akz()) === "#ABCDEF");
      await feld("akzent").fill("#12345"); await feld("akzent").press("Enter");
      ok("fünfstelliger Hex wird abgelehnt, Wert bleibt", (await akz()) === "#ABCDEF" && (await meldung("akzent").getAttribute("data-hex-meldung")) === "fehler");
      await feld("akzent").fill("#778899");
      ok("gültiger Wert nimmt die Meldung zurück", (await meldung("akzent").getAttribute("data-hex-meldung")) === "hinweis");
      // Farbwähler (System-Spektrum) und Hex-Feld bleiben synchron
      await page.locator('[data-farbwaehler="akzent"]').fill("#336699");
      ok("Farbwähler setzt die Farbe live und füllt das Hex-Feld", await bis(async () => (await akz()) === "#336699" && (await feld("akzent").inputValue()) === "#336699", 3000));
      await feld("akzent").fill("c0ffee"); await feld("akzent").press("Enter");
      ok("Hex-Eingabe stellt den Farbwähler nach", await bis(async () => (await page.locator('[data-farbwaehler="akzent"]').inputValue()) === "#c0ffee", 3000));
      ok("Vorschau (Farbmuster der Ebene) zeigt die freie Farbe", (await page.locator('[data-ebene="akzent"] .ebene-muster').evaluate((el) => getComputedStyle(el).backgroundColor)) === rgbVon("#C0FFEE"));
      ok("eigene Farbe (nicht aus Palette) gekennzeichnet", (await page.locator('[data-eigene-farbe="akzent"]').innerText()) === "eigene Farbe (nicht aus Palette)");
      await page.locator('[data-farbe-waehlen="akzent"]').click();
      const pf = await page.locator('[data-ebene="akzent"] [data-farbfeld]').first().getAttribute("data-farbfeld");
      await page.locator('[data-ebene="akzent"] [data-farbfeld]').first().click();
      ok("Farbfeld aus der Palette: Kennzeichnung weg, Hex-Feld und Farbwähler folgen", await bis(async () => (await page.locator('[data-eigene-farbe="akzent"]').count()) === 0 && (await feld("akzent").inputValue()) === pf && (await page.locator('[data-farbwaehler="akzent"]').inputValue()) === pf.toLowerCase(), 3000), pf);
      await page.locator('[data-farbe-waehlen="akzent"]').click();
      // Tastatur: Tab von Hex-Feld zu Farbwähler und Knopf
      await feld("akzent").focus(); await page.keyboard.press("Tab");
      ok("Tastatur: nach dem Hex-Feld folgt der Farbwähler", await page.evaluate(() => document.activeElement?.getAttribute("data-farbwaehler")) === "akzent");
    }
    // Speichern mit Namen: erscheint neben den festen Themes, ist die Wahl dieses Browsers
    await page.locator('[data-palette-gruppe]').selectOption("metr");
    await page.locator('[data-palette="ivory"]').click();
    await hexBis({ grund: "#F3ECE9", karte: "#234E4B", akzent: "#EC6745" });
    const hI = await hexe();
    ok("METR-Palette übernimmt die Ebenen exakt", hI.grund === "#F3ECE9" && hI.karte === "#234E4B" && hI.akzent === "#EC6745", JSON.stringify(hI));
    await setzeHex("grund", "#eef2f7"); await setzeHex("karte", "#14213d"); await setzeHex("akzent", "#fca312");
    await page.locator("[data-designer-name]").fill("Test Designer");
    await page.locator("[data-designer-speichern]").click();
    const gesp = await bis(async () => (await j("/api/darstellung")).eigene.find((e) => e.name === "Test Designer"), 3000);
    ok("gespeichert auf dem Server", !!gesp && gesp.grund === "#EEF2F7" && gesp.karte === "#14213D" && gesp.akzent === "#FCA312", JSON.stringify(gesp));
    const id = gesp?.id ?? "";
    ok("Wahl dieses Browsers ist das neue Theme, CSS für das Kopf-Skript gemerkt", await bis(async () => (await page.evaluate(() => localStorage.getItem("metr.theme"))) === id && (await page.evaluate((i) => (localStorage.getItem("metr.eigen.css") || "").startsWith(`:root[data-theme="${i}"]`), id)), 3000));
    // Neuladen ohne Flackern: ohne App-Skript (JS gesperrt) trägt die Seite schon Theme und Farben
    await ctx.route(/\/assets\/.*\.js$/, (r) => r.abort());
    await page.reload(); await page.waitForTimeout(300);
    ok("Neuladen ohne App-Skript: Browserwahl samt Farben schon da (kein Flackern)", (await page.evaluate(() => document.documentElement.getAttribute("data-theme"))) === id && (await koerper()) === rgbVon("#EEF2F7"), await koerper());
    await ctx.unroute(/\/assets\/.*\.js$/);
    await page.goto(BASIS + "/#/settings/darstellung/designer/" + id); await page.reload(); await page.waitForSelector("[data-designer-standard]");
    ok("Bearbeiten lädt das gespeicherte Theme", await bis(async () => (await page.locator("[data-designer-name]").inputValue()) === "Test Designer" && (await hexe()).akzent === "#FCA312", 3000));
    ok("freie Farbe nach Speichern und Neuladen erhalten und als eigene Farbe gekennzeichnet", (await page.locator('[data-eigene-farbe="akzent"]').count()) === 1 && (await page.locator('[data-farbwaehler="akzent"]').inputValue()) === "#fca312");
    // Als Standard für die Installation
    await page.locator("[data-designer-standard]").click();
    ok("als Standard für alle gesetzt", await bis(async () => (await j("/api/darstellung")).standard === id, 3000));
    {
      const roh = await (await fetch(BASIS + "/")).text();
      ok("Startseite bettet Standard, Liste und CSS ein", roh.includes(`data-theme="${id}"`) && roh.includes(`data-themes-eigen="${id}"`) && roh.includes(`<style id="metr-standard-theme">:root[data-theme="${id}"]`), roh.match(/<html[^>]*>/)?.[0]);
      const c2 = await browser.newContext({ viewport: { width: 1280, height: 800 } }); await c2.route(/\/assets\/.*\.js$/, (r) => r.abort());
      const p2 = await c2.newPage(); await p2.goto(BASIS + "/#/dashboard"); await p2.waitForTimeout(300);
      ok("neuer Browser ohne Wahl und ohne App-Skript: eigener Standard sofort", (await p2.evaluate(() => document.documentElement.getAttribute("data-theme"))) === id && (await p2.evaluate(() => getComputedStyle(document.body).backgroundColor)) === rgbVon("#EEF2F7"));
      await c2.close();
    }
    // In der Auswahl neben den festen Themes: Umbenennen und Export über das Kontextmenü
    await page.goto(BASIS + "/#/settings/darstellung");
    const karte = page.getByRole("radio", { name: /Test Designer/ });
    ok("eigenes Theme in der Auswahl, gewählt und als Standard markiert", (await karte.getAttribute("aria-checked")) === "true" && (await karte.innerText()).includes("Standard"));
    ok("Seite Darstellung nach Verlassen des Designers: eigenes Theme aktiv", (await page.evaluate(() => document.documentElement.getAttribute("data-theme"))) === id);
    await karte.click({ button: "right" }); await page.getByRole("menuitem", { name: "Umbenennen" }).click();
    await page.getByRole("dialog").getByRole("textbox").fill("Nordlicht"); await page.getByRole("dialog").getByRole("button", { name: "Umbenennen" }).click();
    ok("umbenannt", await bis(async () => (await j("/api/darstellung")).eigene[0]?.name === "Nordlicht", 3000) && await bis(async () => (await page.getByRole("radio", { name: /Nordlicht/ }).count()) === 1, 3000));
    await page.getByRole("button", { name: "Menü Theme Nordlicht" }).click(); await page.getByRole("menuitem", { name: "Exportieren" }).click();
    const text = await page.locator("[data-export-text]").inputValue();
    let ex = null; try { ex = JSON.parse(text); } catch { /* bleibt null */ }
    ok("Export als kurzer JSON-Text", !!ex && ex.name === "Nordlicht" && ex.grund === "#EEF2F7" && ex.akzent === "#FCA312" && text.length < 200, text);
    await page.getByRole("dialog").getByRole("button", { name: "Schließen" }).last().click();
    // Import im Designer: falscher Text wird erklärt, richtiger übernimmt Name und Farben
    await page.getByRole("button", { name: "Eigenes Theme erstellen" }).click(); await page.waitForSelector("[data-designer-speichern]");
    await page.getByRole("button", { name: "Importieren" }).click();
    await page.locator("[data-import-text]").fill("{kaputt"); await page.locator("[data-import-ok]").click();
    ok("Import erklärt ungültigen Text", (await page.locator("[data-import-text]").getAttribute("aria-invalid")) === "true");
    await page.locator("[data-import-text]").fill(text); await page.locator("[data-import-ok]").click();
    ok("Import übernimmt Name und Farben in den Designer", (await page.locator("[data-designer-name]").inputValue()) === "Nordlicht" && JSON.stringify(await hexe()) === JSON.stringify({ grund: "#EEF2F7", karte: "#14213D", akzent: "#FCA312" }));
    // Löschen: Standard und Browserwahl fallen auf Tahini zurück
    await page.goto(BASIS + "/#/settings/darstellung");
    await page.getByRole("button", { name: "Menü Theme Nordlicht" }).click(); await page.getByRole("menuitem", { name: "Löschen" }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Löschen" }).click();
    ok("gelöscht, Standard wieder Tahini", await bis(async () => { const d = await j("/api/darstellung"); return d.eigene.length === 0 && d.standard === "tahini"; }, 3000));
    ok("Browserwahl entfernt, Tahini aktiv", await bis(async () => (await page.evaluate(() => [localStorage.getItem("metr.theme"), document.documentElement.getAttribute("data-theme")].join("|"))) === "|tahini", 3000), await page.evaluate(() => [localStorage.getItem("metr.theme"), document.documentElement.getAttribute("data-theme")].join("|")));
    await ctx.close();
    {   // Telefonbreite: keine waagrechte Bildlaufleiste, Ebenen und Speichern erreichbar
      const { ctx: c3, page: p3 } = await neu(375, 812, "settings/darstellung/designer");
      await p3.waitForSelector("[data-designer-speichern]");
      ok("Designer auf dem Telefon ohne waagrechtes Scrollen", (await p3.evaluate(() => document.documentElement.scrollWidth)) <= 376, String(await p3.evaluate(() => document.documentElement.scrollWidth)));
      await p3.locator('[data-farbe-waehlen="akzent"]').click();
      ok("Farbfelder auf dem Telefon bedienbar", (await p3.locator('[data-ebene="akzent"] [data-farbfeld]').first().boundingBox())?.width >= 32);
      await c3.close();
    }
    await aufraeumen();
  }
  if (gruppe("Zeiträume: Woche, Monat, Jahr, 30/365 Tage, frei; Pfeile, Auflösung, Band, Vergleich, Link, Telefon, Stile")) {
    const { ctx, page } = await neu();
    const k = (id) => page.locator(`[data-kachel-id="${id}"] .diagramm`);
    const attr = (id, a) => k(id).getAttribute(a);
    const radio = (n) => page.getByRole("radio", { name: n, exact: true });
    const hash = () => page.evaluate(() => decodeURIComponent(location.hash));
    const text = () => page.locator(".zeitleiste-text").innerText();
    const jetzt = Date.now(), monat = (t) => berlin(t, { month: "long", year: "numeric" });
    const radios = await page.getByRole("radio").allInnerTexts();
    ok("Zeitbereiche in der Reihenfolge nach Länge, jeder neben seinem Kalender-Gegenstück",
      radios.join("|") === "1 Std|6 Std|24 Std|Tag|7 Tage|Woche|30 Tage|Monat|365 Tage|Jahr|Frei", radios.join("|"));
    ok("Ohne Kalenderzeitraum keine Pfeile, Text beschreibt den gleitenden Zeitraum", (await page.getByRole("button", { name: "Vorheriger Monat" }).count()) === 0 && (await text()) === "letzte 24 Stunden");
    // Monat (laufend): Aufbau ab erstem Wert, Pfeil vor gesperrt
    await radio("Monat").click();
    ok("Monat: Periode in Worten, Pfeil vor gesperrt, Adresse trägt zeitraum=monat", await bis(async () => (await text()) === monat(jetzt)) && await page.getByRole("button", { name: "Nächster Monat" }).isDisabled() && /\?zeitraum=monat$/.test(await hash()), await text() + " " + await hash());
    ok("Monat laufend: linker Rand ab Monatsanfang, rechter Rand jetzt (ohne Vergleich)", await bis(async () => +(await attr("k1", "data-links")) >= periodenAnfang(jetzt, "monat") - 1000 && Math.abs(+(await attr("k1", "data-achsen-bis")) - Date.now()) < 120e3, 8000));
    // Zurückblättern: voriger Monat ganz, Stundenkennzahlen mit Band
    await page.getByRole("button", { name: "Vorheriger Monat" }).click();
    const vorm = verschiebe(periodenAnfang(jetzt, "monat"), "monat", -1);
    ok("Pfeil zurück: Vormonat in Worten, Adresse mit von=<Monatsanfang>", await bis(async () => (await text()) === monat(vorm) && (await hash()).endsWith(`zeitraum=monat&von=${datumText(vorm)}`), 5000), await text() + " " + await hash());
    ok("Vormonat: Achse vom Monatsanfang bis Monatsende, nicht laufend", await bis(async () => +(await attr("k1", "data-links")) === vorm && +(await attr("k1", "data-achsen-bis")) === periodenAnfang(jetzt, "monat") && (await attr("k1", "data-laufend")) === "nein", 8000), `${await attr("k1", "data-links")} ${vorm}`);
    ok("Vormonat (bis 62 Tage): Stundenkennzahlen, Min/Max-Band hinter der Linie", await bis(async () => (await attr("k1", "data-ebene")) === "stunde" && +(await attr("k1", "data-band")) >= 1, 10000), `${await attr("k1", "data-ebene")} ${await attr("k1", "data-band")}`);
    ok("Kachel nennt die Auflösung", await page.locator('[data-kachel-id="k1"] .kachel-ebene').innerText() === "Stundenkennzahlen");
    ok("Knopf „Aktuell“ in einer vergangenen Periode", await page.getByRole("button", { name: "Aktuell", exact: true }).isVisible());
    await page.getByRole("button", { name: "Nächster Monat" }).click();
    ok("Pfeil vor: zurück in der laufenden Periode, Adresse ohne von", await bis(async () => (await text()) === monat(jetzt) && /\?zeitraum=monat$/.test(await hash()), 5000) && (await page.getByRole("button", { name: "Aktuell", exact: true }).count()) === 0);
    // Woche: Montag bis Sonntag; Tag mit Pfeil
    await radio("Woche").click();
    ok("Woche: KW und Montag bis Sonntag", await bis(async () => /^KW \d+ \d{4}, \d\d\.\d\d\.\d{4} bis \d\d\.\d\d\.\d{4}$/.test(await text())) && (await text()).includes(berlin(periodenAnfang(jetzt, "woche"), { day: "2-digit", month: "2-digit", year: "numeric" })), await text());
    await page.getByRole("button", { name: "Vorherige Woche" }).click();
    ok("Vorherige Woche: Adresse mit von=<Montag>", await bis(async () => (await hash()).endsWith(`von=${datumText(verschiebe(periodenAnfang(jetzt, "woche"), "woche", -1))}`), 5000), await hash());
    await radio("Tag").click(); await page.getByRole("button", { name: "Vorheriger Tag" }).click();
    ok("Vorheriger Tag: ganzer gestriger Kalendertag, Rohwerte", await bis(async () => +(await attr("k1", "data-achsen-bis")) === tagesanfang(jetzt) && (await attr("k1", "data-ebene")) === "roh", 8000));
    // Jahr: Tageskennzahlen, Band, Tooltip mit Min/Max
    await radio("Jahr").click();
    ok("Jahr: Tageskennzahlen mit Band (Reihe mit über einem Jahr Verlauf)", await bis(async () => (await attr("k1", "data-ebene")) === "tag" && +(await attr("k1", "data-band")) >= 1, 15000), `${await attr("k1", "data-ebene")} ${await attr("k1", "data-band")}`);
    ok("Jahr: linker Rand = 1. Januar 0:00 Berliner Zeit (Reihe älter als das Jahr)", +(await attr("k1", "data-links")) === periodenAnfang(jetzt, "jahr"));
    {
      const bb = await k("k1").boundingBox();
      await page.mouse.move(bb.x + bb.width * 0.5, bb.y + bb.height * 0.45);
      const tip = await bis(async () => { const t = await page.locator('[data-kachel-id="k1"] .diagramm > div:not(:first-child)').allInnerTexts(); return t.find((x) => /Min .* · Max /.test(x)); }, 5000);
      ok("Tooltip im Jahr: Tag mit Wochentag, Mittel und Min/Max", !!tip && /^\w\w\., \d\d\.\d\d\.\d{4}/.test(tip), String(tip));
      await page.mouse.move(0, 0);
    }
    ok("Zustand im Jahr: Anteil „ein“ je Tag (Kennzahl, kein Band)", (await attr("k3", "data-ebene")) === "tag");
    await radio("365 Tage").click();
    ok("365 Tage: gleitend, Tageskennzahlen, Text „letzte 365 Tage“", await bis(async () => (await text()) === "letzte 365 Tage" && (await attr("k1", "data-ebene")) === "tag", 10000));
    await radio("30 Tage").click();
    ok("30 Tage: Stundenkennzahlen mit Band", await bis(async () => (await attr("k1", "data-ebene")) === "stunde" && +(await attr("k1", "data-band")) >= 1, 10000));
    // Frei: Datumswähler mit Tastatur, Vorschlag aus dem bisherigen Fenster
    await radio("Frei").click();
    const von = page.getByLabel("Von", { exact: true }), bisF = page.getByLabel("Bis", { exact: true });
    ok("Frei: zwei Datumswähler, vorbelegt mit dem bisher sichtbaren Fenster", await von.isVisible() && (await von.getAttribute("type")) === "date" && (await bisF.inputValue()) === datumText(jetzt) && (await von.inputValue()) === datumText(verschiebe(jetzt, "tag", -30)), `${await von.inputValue()} ${await bisF.inputValue()}`);
    const fv = datumText(verschiebe(jetzt, "tag", -20)), fb = datumText(verschiebe(jetzt, "tag", -6));
    await von.focus(); await page.keyboard.type(fv.slice(8, 10) + fv.slice(5, 7) + fv.slice(0, 4));   // Tastatur: TT MM JJJJ (deutsches Format)
    await bisF.fill(fb);
    ok("Frei: Wahl per Tastatur, Adresse mit von und bis", await bis(async () => (await hash()).endsWith(`zeitraum=frei&von=${fv}&bis=${fb}`), 5000), await hash());
    ok("Frei: Achse vom Von-Tag 0:00 bis Ende des Bis-Tags, Stundenkennzahlen", await bis(async () => +(await attr("k1", "data-links")) === periodenAnfang(Date.parse(fv + "T12:00:00Z"), "tag") && +(await attr("k1", "data-achsen-bis")) === verschiebe(periodenAnfang(Date.parse(fb + "T12:00:00Z"), "tag"), "tag", 1) && (await attr("k1", "data-ebene")) === "stunde", 8000));
    ok("Frei: Bis darf nicht in der Zukunft liegen (max = heute)", (await bisF.getAttribute("max")) === datumText(jetzt));
    await page.reload(); await page.waitForSelector('[data-kachel-id="k1"] .diagramm');
    ok("Frei bleibt nach dem Neuladen (Adresse)", (await radio("Frei").getAttribute("aria-checked")) === "true" && (await page.getByLabel("Von", { exact: true }).inputValue()) === fv);
    // Vergleich: Auswahl Vormonat stellt Kennzahlen und Kacheln „wie Dashboard“ um; feste Wahl je Kachel
    await radio("Monat").click();
    await page.getByLabel("Vergleich", { exact: true }).selectOption("vormonat");
    ok("Vergleich Vormonat: Adresse trägt vergleich=vormonat", await bis(async () => (await hash()).endsWith("zeitraum=monat&vergleich=vormonat"), 5000), await hash());
    ok("Kennzahlen vergleichen mit „vor einem Monat“", await bis(async () => (await page.locator('.kennzahl[data-zustand="nein"] .kennzahl-meta').first().innerText()).includes("vor einem Monat"), 8000), await page.locator('.kennzahl[data-zustand="nein"] .kennzahl-meta').first().innerText());
    await page.getByRole("button", { name: "Menü Diagramm Energie" }).click();
    await menueEintrag(page, "Fest gegen Vorjahr").click();
    ok("Kachel fest gegen Vorjahr: Marke und Diagramm", await bis(async () => (await attr("k2", "data-vergleich-art")) === "vorjahr" && await page.locator('[data-kachel-id="k2"] .marke', { hasText: "gegen Vorjahr" }).isVisible(), 5000));
    ok("feste Wahl ist im Dashboard gespeichert (Server)", await bis(async () => (await j("/api/dashboards"))[0].layout.kacheln.find((x) => x.id === "k2").vergleich === "vorjahr", 5000));
    ok("Monat mit Vergleich: Achse reicht bis Monatsende, Vergleich gestrichelt auf derselben Achse", await bis(async () => +(await attr("k2", "data-achsen-bis")) === verschiebe(periodenAnfang(jetzt, "monat"), "monat", 1) && (await attr("k2", "data-vergleich")) === "ja", 8000));
    await page.getByRole("tab", { name: "Vergleich" }).click();
    ok("Kachel „wie Dashboard“ folgt der Auswahl: gegen Vormonat", await bis(async () => (await attr("k4", "data-vergleich-art")) === "vormonat" && await page.locator('[data-kachel-id="k4"] .marke', { hasText: "gegen Vormonat" }).isVisible(), 8000));
    // Link öffnet Ansicht: zeitraum, von, vergleich
    const vergleichId = (await j("/api/dashboards")).find((d) => d.name === "Vergleich").id;
    const p2 = await ctx.newPage();
    await p2.goto(`${BASIS}/#/dashboard/${vergleichId}?zeitraum=monat&von=${datumText(vorm)}&vergleich=vorwoche`); await p2.waitForSelector('[data-kachel-id="k4"] .diagramm');
    // Vorwoche passt nicht zum Monat: die Auswahl bleibt Vorwoche (Kennzahlen), das Diagramm vergleicht mit dem Vormonat
    ok("Link: Zeitraum Monat, Vormonat und Vergleich Vorwoche übernommen; Diagramm hebt auf Vormonat an", await bis(async () => (await p2.getByRole("radio", { name: "Monat", exact: true }).getAttribute("aria-checked")) === "true" && (await p2.locator(".zeitleiste-text").innerText()) === monat(vorm) && (await p2.getByLabel("Vergleich", { exact: true }).inputValue()) === "vorwoche" && (await p2.locator('[data-kachel-id="k4"] .diagramm').getAttribute("data-vergleich-art")) === "vormonat" && (await p2.locator('[data-kachel-id="k4"] .diagramm').getAttribute("data-vergleich-angehoben")) === "ja", 8000));
    await p2.evaluate(() => { location.hash = "#/dashboard/" + location.hash.split("/")[2].split("?")[0] + "?zeitraum=frei&von=2026-13-01&bis=x"; });
    await p2.waitForTimeout(600);
    ok("Link mit ungültigem Datum: Ansicht bleibt (kein Fehler)", (await p2.getByRole("radio", { name: "Monat", exact: true }).getAttribute("aria-checked")) === "true");
    await p2.close();
    await ctx.close();
    // Telefon: Auswahl in vier Spalten, Datumswähler passen, kein Überlauf
    for (const breite of [375, 390]) {
      const t = await neu(breite, 812);
      await t.page.getByRole("radio", { name: "Frei", exact: true }).click();
      await t.page.getByLabel("Von", { exact: true }).waitFor();
      const w = await t.page.evaluate(() => [document.documentElement.scrollWidth, innerWidth]);
      const spalten = await t.page.locator(".segment-zeitraum").evaluate((e) => getComputedStyle(e).gridTemplateColumns.split(" ").length);
      const box = await t.page.getByLabel("Bis", { exact: true }).boundingBox();
      ok(`${breite} px: Zeitbereiche in vier Spalten, Datumswähler in der Breite, kein Überlauf`, w[0] <= w[1] && spalten === 4 && box && box.x + box.width <= breite && box.height >= 40, `${w} ${spalten} ${JSON.stringify(box)}`);
      await t.page.getByRole("radio", { name: "Monat", exact: true }).click();
      const pf = await t.page.getByRole("button", { name: "Vorheriger Monat" }).boundingBox();
      ok(`${breite} px: Pfeile mindestens 44 px groß`, pf && pf.height >= 44 && pf.width >= 44, JSON.stringify(pf));
      await t.ctx.close();
    }
    // Alle Stile und Themes: Jahr mit Band zeichnet, Zeitleiste lesbar (Text nicht in Hintergrundfarbe), kein Überlauf
    for (const stil of ["offen", "glas", "kacheln"]) for (const theme of ["tahini", "anthrazit", "pomelo", "chocolate", "cherry", "ivory"]) {
      const c2 = await browser.newContext({ viewport: { width: 1280, height: 800 }, locale: "de-DE", timezoneId: "Europe/Berlin" });
      await c2.addInitScript(([th, st]) => { try { localStorage.setItem("metr.theme", th); localStorage.setItem("metr.stil", st); } catch { /* ok */ } }, [theme, stil]);
      const pg = await c2.newPage(); let seitenfehler = "";
      pg.on("pageerror", (e) => { seitenfehler = e.message; });
      await pg.goto(BASIS + "/#/dashboard?zeitraum=jahr"); await pg.waitForSelector('[data-kachel-id="k1"] .diagramm canvas');
      const gut = await bis(async () => +(await pg.locator('[data-kachel-id="k1"] .diagramm').getAttribute("data-band")) >= 1, 10000);
      const farben = await pg.locator(".zeitleiste-text").evaluate((e) => [getComputedStyle(e).color, getComputedStyle(document.body).backgroundColor]);
      ok(`${stil}/${theme}: Jahr mit Band, Zeitleiste lesbar, keine Seitenfehler`, gut && farben[0] !== farben[1] && !seitenfehler, `${farben} ${seitenfehler}`);
      await c2.close();
    }
    // Screenshots (nur mit --zeitraum-bilder <Ordner> oder ZEITRAUM_BILDER)
    const ZB = arg("--zeitraum-bilder") || process.env.ZEITRAUM_BILDER;
    if (ZB) {
      const { mkdirSync } = await import("node:fs"); mkdirSync(ZB, { recursive: true });
      await grundzustand();
      const vid = (await j("/api/dashboards")).find((d) => d.name === "Vergleich").id, uid = (await j("/api/dashboards")).find((d) => d.name === "Übersicht").id;
      const bild = async (name, b, h, hash, stil = "offen", theme = "tahini", vor = null, voll = false) => {
        const c3 = await browser.newContext({ viewport: { width: b, height: h }, locale: "de-DE", timezoneId: "Europe/Berlin", deviceScaleFactor: 1 });
        await c3.addInitScript(([th, st]) => { try { localStorage.setItem("metr.theme", th); localStorage.setItem("metr.stil", st); } catch { /* ok */ } }, [theme, stil]);
        const pg = await c3.newPage();
        await pg.goto(BASIS + "/#/" + hash); await pg.waitForSelector(".diagramm canvas"); await pg.waitForTimeout(2500);
        if (vor) await vor(pg);
        await pg.screenshot({ path: `${ZB}/${name}.png`, fullPage: voll });
        await c3.close();
      };
      const tooltip = async (pg) => { const bb = await pg.locator(".diagramm").first().boundingBox(); await pg.mouse.move(bb.x + bb.width * 0.62, bb.y + bb.height * 0.4); await pg.waitForTimeout(600); };
      await bild("jahr-mit-band-offen-tahini", 1440, 900, `dashboard/${uid}?zeitraum=jahr`, "offen", "tahini", tooltip);
      for (const [st, th] of [["offen", "ivory"], ["glas", "anthrazit"], ["kacheln", "cherry"], ["kacheln", "pomelo"], ["glas", "chocolate"]]) await bild(`jahr-mit-band-${st}-${th}`, 1440, 900, `dashboard/${uid}?zeitraum=jahr`, st, th);
      await bild("monat-vergleich-vormonat", 1440, 900, `dashboard/${vid}?zeitraum=monat&von=${datumText(vorm)}&vergleich=vormonat`, "offen", "tahini", tooltip);
      await bild("monat-vergleich-vormonat-kacheln", 1440, 900, `dashboard/${vid}?zeitraum=monat&von=${datumText(vorm)}&vergleich=vormonat`, "kacheln", "ivory");
      await bild("frei-datumswahl", 1440, 900, `dashboard/${uid}?zeitraum=frei&von=${datumText(verschiebe(jetzt, "tag", -20))}&bis=${datumText(verschiebe(jetzt, "tag", -6))}`, "offen", "tahini", async (pg) => { await pg.getByLabel("Von", { exact: true }).focus(); });
      await bild("telefon-monat", 375, 812, `dashboard/${uid}?zeitraum=monat&von=${datumText(vorm)}`, "offen", "tahini", null, true);
      await bild("telefon-frei-kacheln", 390, 844, `dashboard/${uid}?zeitraum=frei&von=${datumText(verschiebe(jetzt, "tag", -20))}&bis=${datumText(jetzt)}`, "kacheln", "anthrazit", null, true);
      await bild("telefon-jahr-glas", 390, 844, `dashboard/${uid}?zeitraum=jahr`, "glas", "cherry", null, true);
      console.log("Zeitraum-Screenshots in", ZB);
    }
  }

  if (gruppe("Vergleich im Diagramm: Schalter, Laden nur wenn an, Legende, Tooltip, passende Vergleiche, Balken, fehlende Daten")) {
    const { ctx, page } = await neu(1440, 900);   // Grundzustand
    const feuchte = String((await j("/api/reihen")).find((r) => r.name === "Feuchte 5").id);
    const lay = (await j("/api/dashboards")).find((d) => d.name === "Übersicht"), uid = lay.id;
    // Zusätzliche Kachel nur mit Feuchte (50 Stunden Verlauf), Schalter aus, zuletzt Vorjahr: der Vergleich hat keine Daten
    await sj("PUT", `/api/dashboards/${uid}`, { name: lay.name, layout: { ...lay.layout, kacheln: [...lay.layout.kacheln, { id: "k5", titel: "Nur Feuchte", breit: false, vergleich: false, vergleichZuletzt: "vorjahr", reihen: [{ reiheId: feuchte, farbe: "var(--diagramm-4)", achse: "auto", glatt: false }] }] } });
    const k = (kid) => page.locator(`[data-kachel-id="${kid}"] .diagramm`);
    const attr = (kid, a) => k(kid).getAttribute(a);
    const schalter = (kid, titel) => page.locator(`[data-kachel-id="${kid}"]`).getByRole("switch", { name: `Vergleich im Diagramm ${titel} anzeigen` });
    const layout = async (kid) => (await j("/api/dashboards")).find((d) => d.id === uid).layout.kacheln.find((x) => x.id === kid);
    // Abfragen mitschreiben: ohne Vergleich darf nichts vor dem gezeigten Tag geladen werden
    const anfragen = [];
    page.on("request", (r) => { const u = new URL(r.url()); if (/\/api\/(reihen\/\d+\/werte|werte|verbrauch)$/.test(u.pathname) && u.searchParams.get("von")) anfragen.push(Date.parse(u.searchParams.get("von"))); });
    const heute = tagesanfang(Date.now());
    await page.goto(BASIS + `/#/dashboard/${uid}?zeitraum=tag`); await page.reload();
    await page.waitForSelector('[data-kachel-id="k5"] .diagramm canvas'); await page.waitForTimeout(2000);
    const s1 = schalter("k1", "Temperatur und Leistung");
    ok("Schalter am Diagramm, Standard aus, keine Legende", (await s1.getAttribute("aria-checked")) === "false" && (await attr("k1", "data-vergleich")) === "nein" && (await page.locator('[data-kachel-id="k1"] .vergleich-legende').count()) === 0);
    ok("Ohne Vergleich: keine Abfrage vor dem gezeigten Tag (Vergleich wird nicht geladen)", anfragen.length > 0 && anfragen.every((v) => v >= heute - 1000), anfragen.map((v) => new Date(v).toISOString()).join(","));
    anfragen.length = 0;
    await s1.click();
    ok("Schalter an: Vergleich Vortag, zwei Vergleichskurven mit Werten", await bis(async () => (await s1.getAttribute("aria-checked")) === "true" && (await attr("k1", "data-vergleich-art")) === "vortag" && +(await attr("k1", "data-vergleich-punkte")) > 20, 10000), `${await attr("k1", "data-vergleich-punkte")}`);
    ok("Schalter an: Vergleichswerte des Vortags werden geladen", await bis(async () => anfragen.some((v) => Math.abs(v - verschiebe(heute, "tag", -1)) < 1000), 5000), anfragen.map((v) => new Date(v).toISOString()).join(","));
    ok("Schalter an: Zustand im Dashboard gespeichert (Server)", await bis(async () => (await layout("k1")).vergleich === true, 5000));
    const leg = page.locator('[data-kachel-id="k1"] .vergleich-legende');
    const gestern = berlin(verschiebe(heute, "tag", -1), { day: "2-digit", month: "2-digit", year: "numeric" });
    ok("Legende: gestrichelt = Vortag mit echtem Datum, je Reihe Vergleichswert und Differenz", await bis(async () => (await leg.locator(".vergleich-kopf").innerText()).includes("Gestrichelt: Vortag") && (await leg.locator(".vergleich-kopf").innerText()).includes(gestern)
      && (await leg.locator(".vergleich-eintrag").count()) === 2 && (await leg.locator("[data-differenz]").count()) === 2, 8000), await leg.innerText());
    ok("Legende: Vergleichswert trägt Datum und Uhrzeit von gestern", /\d\d:\d\d/.test(await leg.locator(".vergleich-eintrag").first().innerText()) && (await leg.locator(".vergleich-eintrag").first().innerText()).includes(gestern), await leg.locator(".vergleich-eintrag").first().innerText());
    {
      const bb = await k("k1").boundingBox();
      await page.mouse.move(bb.x + bb.width * 0.35, bb.y + bb.height * 0.45);
      const tip = await bis(async () => { const t = await page.locator('[data-kachel-id="k1"] .diagramm > div:not(:first-child)').allInnerTexts(); return t.find((x) => x.includes("(Vortag)")); }, 5000);
      ok("Tooltip: aktueller Wert, Vergleichswert mit echtem Datum von gestern und Differenz", !!tip && tip.includes(gestern) && /Differenz [+−]\d/.test(tip) && tip.indexOf("Temperatur 1 (Vortag)") > tip.indexOf("Temperatur 1"), String(tip));
      await page.mouse.move(0, 0);
    }
    await page.reload(); await page.waitForSelector('[data-kachel-id="k1"] .diagramm');
    ok("Nach dem Neuladen bleibt der Vergleich an", await bis(async () => (await schalter("k1", "Temperatur und Leistung").getAttribute("aria-checked")) === "true" && (await attr("k1", "data-vergleich")) === "ja", 5000));
    // Feste Wahl bleibt beim Aus- und Einschalten gemerkt
    await page.getByRole("button", { name: "Menü Diagramm Temperatur und Leistung" }).click();
    ok("Menü bei Zeitbereich Tag: alle vier festen Vergleiche", await menueEintrag(page, "Fest gegen Vortag").isVisible() && await menueEintrag(page, "Fest gegen Vorjahr").isVisible());
    await menueEintrag(page, "Fest gegen Vorwoche").click();
    ok("Fest gegen Vorwoche", await bis(async () => (await attr("k1", "data-vergleich-art")) === "vorwoche", 5000));
    await schalter("k1", "Temperatur und Leistung").click();
    ok("Schalter aus: Vergleich weg, Legende weg, gespeichert", await bis(async () => (await attr("k1", "data-vergleich")) === "nein" && (await page.locator('[data-kachel-id="k1"] .vergleich-legende').count()) === 0 && (await layout("k1")).vergleich === false, 5000));
    await schalter("k1", "Temperatur und Leistung").click();
    ok("Wieder an: die feste Wahl Vorwoche ist gemerkt", await bis(async () => (await attr("k1", "data-vergleich-art")) === "vorwoche" && (await layout("k1")).vergleich === "vorwoche", 5000));
    // Zeitbereich Monat: nur passende Vergleiche, Vorwoche wird angehoben
    await page.getByRole("radio", { name: "Monat", exact: true }).click();
    ok("Monat: Vorwoche passt nicht, Diagramm vergleicht mit dem Vormonat und sagt das", await bis(async () => (await attr("k1", "data-vergleich-art")) === "vormonat" && (await attr("k1", "data-vergleich-angehoben")) === "ja"
      && (await page.locator('[data-kachel-id="k1"] [data-angehoben="ja"]').innerText()).includes("Vorwoche passt nicht zum Zeitbereich, daher Vormonat"), 8000));
    ok("Monat: Marke nennt den wirksamen Vergleich", await page.locator('[data-kachel-id="k1"] .marke', { hasText: "gegen Vormonat" }).isVisible());
    await page.getByRole("button", { name: "Menü Diagramm Temperatur und Leistung" }).click();
    ok("Monat: Menü bietet nur Vormonat und Vorjahr fest an, „wie Dashboard“ nennt Vormonat", (await menueEintrag(page, "Fest gegen Vortag").count()) === 0 && (await menueEintrag(page, "Fest gegen Vorwoche").count()) === 0
      && await menueEintrag(page, "Fest gegen Vormonat").isVisible() && await menueEintrag(page, "Fest gegen Vorjahr").isVisible() && await menueEintrag(page, "Vergleich wie Dashboard (Vormonat)").isVisible());
    await page.keyboard.press("Escape");
    ok("Monat: Vergleichswerte in Stundenkennzahlen wie die aktuelle Kurve", await bis(async () => (await attr("k1", "data-ebene")) === "stunde" && (await attr("k1", "data-vergleich-ebene")) === "stunde" && +(await attr("k1", "data-vergleich-punkte")) > 100, 10000));
    // Fehlende Vergleichsdaten: Feuchte hat nur 50 Stunden Verlauf
    await schalter("k5", "Nur Feuchte").click();
    ok("Keine Vergleichsdaten (Vorjahr, zuletzt gewählt): klarer Hinweis statt Fehler", await bis(async () => (await page.locator('[data-kachel-id="k5"] .vergleich-legende').getAttribute("data-vergleich-leer")) === "ja"
      && (await page.locator('[data-kachel-id="k5"] .vergleich-leer').innerText()).startsWith("Keine Vergleichsdaten für Vorjahr"), 10000), await page.locator('[data-kachel-id="k5"] .vergleich-legende').innerText().catch(() => ""));
    ok("Keine Vergleichsdaten: kein Fehlertext in der Kachel", (await page.locator('[data-kachel-id="k5"] .fehlertext').count()) === 0);
    // Verbrauchsbalken mit Vergleich (Woche gegen Vorwoche)
    await page.getByRole("radio", { name: "Woche", exact: true }).click();
    await page.getByRole("button", { name: "Menü Diagramm Energie" }).click();
    await menueEintrag(page, "Alle Reihen als Balken (Verbrauch)").click();
    await schalter("k2", "Energie").click();
    ok("Balken mit Vergleich Vorwoche: Vergleichsbalken je Tag, Legende mit Differenz", await bis(async () => (await attr("k2", "data-vergleich-art")) === "vorwoche" && +(await attr("k2", "data-balken-vergleich")) >= 7 && +(await attr("k2", "data-vergleich-punkte")) >= 1
      && (await page.locator('[data-kachel-id="k2"] .vergleich-eintrag [data-differenz]').count()) === 1, 10000), `${await attr("k2", "data-balken-vergleich")} ${await page.locator('[data-kachel-id="k2"] .vergleich-legende').innerText().catch(() => "")}`);
    {
      await k("k2").scrollIntoViewIfNeeded(); await page.waitForTimeout(300);   // Maus erreicht nur sichtbare Stellen
      const bb = await k("k2").boundingBox();
      // Montag (erster Abschnitt der Woche, in jeder laufenden Woche mit aktuellem Balken): Zeichenfläche ohne Achsenbeschriftung links
      await page.mouse.move(bb.x + 56 + (bb.width - 72) * 0.07, bb.y + bb.height * 0.6);
      const tip = await bis(async () => { const t = await page.locator('[data-kachel-id="k2"] .diagramm > div:not(:first-child)').allInnerTexts(); return t.find((x) => x.includes("(Vorwoche)")); }, 5000);
      ok("Balken-Tooltip: Vergleichsbalken mit seinem echten Tag und Differenz", !!tip && /Differenz [+−]\d/.test(tip) && /\w\w\., \d\d\.\d\d\.\d{4}/.test(tip.split("(Vorwoche)")[1] ?? ""), String(tip) + " " + (await page.locator('[data-kachel-id="k2"] .diagramm > div:not(:first-child)').allInnerTexts()).join("|"));
      await page.mouse.move(0, 0);
    }
    // Telefon: Schalter erreichbar (44 px), kein Überlauf
    {
      const t = await browser.newContext({ viewport: { width: 375, height: 812 }, locale: "de-DE", timezoneId: "Europe/Berlin" });
      const pg = await t.newPage();
      await pg.goto(BASIS + `/#/dashboard/${uid}?zeitraum=tag`); await pg.waitForSelector('[data-kachel-id="k1"] .diagramm canvas');
      const sb = await pg.locator('[data-kachel-id="k1"]').getByRole("switch").boundingBox();
      const w = await pg.evaluate(() => [document.documentElement.scrollWidth, innerWidth]);
      ok("375 px: Vergleichsschalter mindestens 44 px hoch, kein waagrechter Überlauf", sb && sb.height >= 44 && w[0] <= w[1], `${JSON.stringify(sb)} ${w}`);
      await t.close();
    }
    await ctx.close();
    // Screenshots (nur mit --vergleich-bilder <Ordner> oder VERGLEICH_BILDER)
    const VB = arg("--vergleich-bilder") || process.env.VERGLEICH_BILDER;
    if (VB) {
      const { mkdirSync } = await import("node:fs"); mkdirSync(VB, { recursive: true });
      const id2 = await grundzustand();
      const ds = await j("/api/dashboards"), vid = ds.find((d) => d.name === "Vergleich").id, ub = ds.find((d) => d.name === "Übersicht");
      // Übersicht: k1 mit Vergleich, k2 Energie als Verbrauchsbalken mit Vergleich
      await sj("PUT", `/api/dashboards/${ub.id}`, { name: ub.name, layout: { ...ub.layout, kacheln: ub.layout.kacheln.map((x) => (x.id === "k1" ? { ...x, vergleich: true } : x.id === "k2" ? { ...x, vergleich: true, breit: true, reihen: x.reihen.map((r) => ({ ...r, art: "verbrauch" })) } : x)) } });
      const vd = ds.find((d) => d.name === "Vergleich");
      const setzeK4 = (an) => sj("PUT", `/api/dashboards/${vid}`, { name: vd.name, layout: { ...vd.layout, kacheln: vd.layout.kacheln.map((x) => ({ ...x, vergleich: an, titel: "Temperatur heute" })) } });
      const bild = async (name, b, h, hash, vor = null, voll = false, auswahl = null) => {
        const c3 = await browser.newContext({ viewport: { width: b, height: h }, locale: "de-DE", timezoneId: "Europe/Berlin", deviceScaleFactor: 1 });
        await c3.addInitScript(() => { try { localStorage.setItem("metr.theme", "tahini"); localStorage.setItem("metr.stil", "offen"); } catch { /* ok */ } });
        const pg = await c3.newPage();
        await pg.goto(BASIS + "/#/" + hash); await pg.waitForSelector(".diagramm canvas"); await pg.waitForTimeout(2500);
        if (vor) await vor(pg);
        if (auswahl) await pg.locator(auswahl).screenshot({ path: `${VB}/${name}.png` });
        else await pg.screenshot({ path: `${VB}/${name}.png`, fullPage: voll });
        await c3.close();
      };
      const zeige = (sel) => async (pg) => { await pg.locator(sel).scrollIntoViewIfNeeded(); await pg.waitForTimeout(400); };
      const tip = (sel, x, y) => async (pg) => { await pg.locator(sel).scrollIntoViewIfNeeded(); const bb = await pg.locator(sel + " .diagramm").boundingBox(); await pg.mouse.move(bb.x + bb.width * x, bb.y + bb.height * y); await pg.waitForTimeout(700); };
      await setzeK4(false);
      await bild("1-tag-vergleich-aus", 1280, 800, `dashboard/${vid}?zeitraum=tag&vergleich=vortag`);
      await setzeK4(true);
      await bild("2-tag-vergleich-vortag-an", 1280, 800, `dashboard/${vid}?zeitraum=tag&vergleich=vortag`);
      await bild("3-zwei-reihen-vergleich", 1280, 900, `dashboard/${ub.id}?zeitraum=tag&vergleich=vortag`, zeige('[data-kachel-id="k1"]'), false);
      await bild("4-tooltip-zwei-reihen", 1280, 900, `dashboard/${ub.id}?zeitraum=tag&vergleich=vortag`, tip('[data-kachel-id="k1"]', 0.38, 0.4));
      await bild("5-verbrauchsbalken-vorwoche", 1280, 900, `dashboard/${ub.id}?zeitraum=woche&vergleich=vorwoche`, tip('[data-kachel-id="k2"]', 0.42, 0.6));
      await bild("6-monat-vortag-angehoben", 1280, 800, `dashboard/${vid}?zeitraum=monat&vergleich=vortag`);
      await bild("7-telefon-tag-vergleich", 375, 812, `dashboard/${vid}?zeitraum=tag&vergleich=vortag`, null, true);
      await bild("8-telefon-tooltip", 375, 812, `dashboard/${vid}?zeitraum=tag&vergleich=vortag`, tip('[data-kachel-id="k4"]', 0.5, 0.4));
      void id2;
      console.log("Vergleich-Screenshots in", VB);
    }
  }

  if (gruppe("Verbrauch und Kosten: Balken je Raster, Vergleich, Preis fest, Kosten-Kennzahlen, Summenzeile, Zähler setzen, Telefon, Stile")) {
    const id = await grundzustand();
    const e3 = id["Energie 3"], f5 = id["Feuchte 5"];
    await sj("PATCH", `/api/reihen/${e3}`, { preis_art: "fest", preis_fest: 0.32 });
    const jetzt = Date.now(), vorm = verschiebe(periodenAnfang(jetzt, "monat"), "monat", -1);
    const { ctx, page } = await neu(1440, 900, `dashboard?zeitraum=monat&von=${datumText(vorm)}&vergleich=vormonat`);
    const k = (kid) => page.locator(`[data-kachel-id="${kid}"] .diagramm`);
    const attr = (kid, a) => k(kid).getAttribute(a);
    await page.goto(BASIS + `/#/dashboard?zeitraum=monat&von=${datumText(vorm)}&vergleich=vormonat`); await page.waitForSelector('[data-kachel-id="k2"] .diagramm canvas');
    ok("Zähler als Linie (wie bisher): keine Balken", (await attr("k2", "data-balken")) === "0");
    await page.locator(`[data-kachel-id="k2"] .chip[data-reihe="${e3}"]`).click();
    ok("Reihenmenü bietet Linie, Balken Verbrauch (empfohlen) und Balken Kosten", await menueEintrag(page, "Balken: Verbrauch (empfohlen)").isVisible() && await menueEintrag(page, "Balken: Kosten").isVisible() && await menueEintrag(page, "Linie").isVisible());
    await menueEintrag(page, "Balken: Verbrauch (empfohlen)").click();
    ok("Balken Verbrauch: Raster automatisch je Tag (Monat), Balken für die Tage", await bis(async () => (await attr("k2", "data-balken")) === "1" && (await attr("k2", "data-raster")) === "tag" && +(await attr("k2", "data-balken-zahl")) >= 28, 15000), `${await attr("k2", "data-raster")} ${await attr("k2", "data-balken-zahl")}`);
    ok("Darstellung je Reihe ist im Dashboard gespeichert (Server)", await bis(async () => (await j("/api/dashboards"))[0].layout.kacheln.find((x) => x.id === "k2").reihen[0].art === "verbrauch", 5000));
    {   // Balkensumme gleich Server-Rechnung
      const bisM = periodenAnfang(jetzt, "monat");
      const v = await j(`/api/verbrauch?reihen=${e3}&von=${encodeURIComponent(new Date(vorm).toISOString())}&bis=${encodeURIComponent(new Date(bisM).toISOString())}&raster=monat`);
      ok("Verbrauch des Vormonats kommt aus der Datenbank (ein Monatsabschnitt, Summe > 0)", v.reihen[e3].zeilen.length === 1 && v.reihen[e3].zeilen[0][1] > 0, JSON.stringify(v.reihen[e3].zeilen));
    }
    await page.getByRole("button", { name: "Menü Diagramm Energie" }).click();
    await menueEintrag(page, "Vergleich wie Dashboard (Vormonat)").click();
    ok("Vergleich Vormonat als zweite, blassere Balkenreihe", await bis(async () => +(await attr("k2", "data-balken-vergleich")) >= 28 && (await attr("k2", "data-vergleich-art")) === "vormonat", 15000), String(await attr("k2", "data-balken-vergleich")));
    await page.getByLabel("Raster der Balken Energie").selectOption("woche");
    ok("Raster wählbar: je Woche", await bis(async () => (await attr("k2", "data-raster")) === "woche" && +(await attr("k2", "data-balken-zahl")) >= 4 && +(await attr("k2", "data-balken-zahl")) <= 6, 10000), `${await attr("k2", "data-raster")} ${await attr("k2", "data-balken-zahl")}`);
    await page.getByLabel("Raster der Balken Energie").selectOption("auto");
    {
      // Erst warten, bis das Diagramm wieder je Tag zeichnet (sonst zeichnet es nach dem Hovern neu und der Tooltip verschwindet),
      // dann die Maus in jedem Versuch neu bewegen: Der Tooltip erscheint nur auf eine Mausbewegung über dem fertigen Diagramm.
      await bis(async () => (await attr("k2", "data-raster")) === "tag" && +(await attr("k2", "data-balken-zahl")) >= 28 && +(await attr("k2", "data-balken-vergleich")) >= 28, 15000);
      let versuch = 0;
      const tip = await bis(async () => {
        const bb = await k("k2").boundingBox(), dx = (versuch++ % 2) * 6;
        await page.mouse.move(bb.x + bb.width * 0.5, bb.y + bb.height * 0.5); await page.mouse.move(bb.x + bb.width * 0.55 + dx, bb.y + bb.height * 0.5);
        const t = await page.locator('[data-kachel-id="k2"] .diagramm > div:not(:first-child)').allInnerTexts(); return t.find((x) => /je Tag/.test(x) && /Verbrauch [\d.,]+ kWh/.test(x));
      }, 10000, 400);
      ok("Tooltip: Tag mit Wochentag, „je Tag“, Verbrauch in kWh, Vergleich", !!tip && /^\w\w\., \d\d\.\d\d\.\d{4}/.test(tip) && /\(Vormonat\)/.test(tip), String(tip));
      await page.mouse.move(0, 0);
    }
    await page.locator(`[data-kachel-id="k2"] .chip[data-reihe="${e3}"]`).click();
    await menueEintrag(page, "Balken: Kosten").click();
    ok("Balken Kosten: Achse und Legende in Euro", await bis(async () => (await attr("k2", "data-balken-art")) === "kosten" && (await page.locator(`[data-kachel-id="k2"] .chip[data-reihe="${e3}"]`).innerText()).includes("(€)"), 8000));
    // Kosten-Kennzahlen: heute, Woche, Monat, Jahr, Vergleich laut Auswahl; Werte wie die API
    const kk = await bis(async () => (await page.locator(".kosten-kennzahl").count()) === 4, 10000);
    // Der Zähler läuft live (Test-Gerät, Kosten wachsen stetig) und die Kacheln laden nur alle 60 s: Seite neu laden, den Wert der Seite zwischen
    // zwei Server-Abfragen lesen. Er muss dazwischen liegen (Kosten wachsen nur), unabhängig von der Dauer der Schritte davor.
    const api0 = await j("/api/kosten/kennzahlen?vergleich=vormonat");
    await page.reload(); await page.waitForSelector(".kosten-kennzahl");
    await bis(async () => (await page.locator(".kosten-kennzahl").count()) === 4, 10000);
    const monatKachel = page.locator('.kosten-kennzahl[data-periode="monat"]');
    const seitenNetto = +(await monatKachel.getAttribute("data-netto"));
    const api = await j("/api/kosten/kennzahlen?vergleich=vormonat");
    ok("Kosten-Kennzahlen: vier Kacheln, Monat in Euro wie die Server-Rechnung, Vergleich Vormonat", kk && seitenNetto >= api0.perioden[2].netto - 0.005 && seitenNetto <= api.perioden[2].netto + 0.005 && (await monatKachel.innerText()).includes("€") && (await monatKachel.getAttribute("data-rueck")) === "1 month", JSON.stringify([api0.perioden[2].netto, seitenNetto, api.perioden[2].netto]) + " " + await monatKachel.innerText());
    ok("Kosten heute gegen gestern, wenn Vergleich Vortag", await (async () => { await page.getByLabel("Vergleich", { exact: true }).selectOption("vortag"); return bis(async () => (await page.locator('.kosten-kennzahl[data-periode="heute"]').getAttribute("data-rueck")) === "1 day" && (await page.locator('.kosten-kennzahl[data-periode="heute"]').innerText()).includes("gestern"), 8000); })());
    await page.getByLabel("Vergleich", { exact: true }).selectOption("vormonat");
    // Tabelle: Kosten im Zeitraum je Zähler mit Preis, Summenzeile
    const summe = page.locator("tfoot .summenzeile");
    ok("Tabelle: Spalte Kosten im Zeitraum und Summenzeile in Euro", await bis(async () => (await summe.isVisible()) && /\d,\d\d €/.test(await summe.innerText()) && +(await summe.getAttribute("data-summe-kosten")) > 0, 8000), await summe.innerText().catch(() => ""));
    ok("Momentwerte: Kosten nicht anwendbar", (await page.locator(`tr[data-reihe="${id["Temperatur 1"]}"] td[data-kosten]`).innerText()) === "nicht anwendbar");
    // Kachel-Menü: alle Reihen als Balken; Momentwert als Balken: Mittel je Abschnitt
    await page.getByRole("button", { name: "Menü Diagramm Temperatur und Leistung" }).click();
    await menueEintrag(page, "Alle Reihen als Balken (Verbrauch)").click();
    ok("Momentwerte als Balken: Mittel je Tag, beide Reihen", await bis(async () => (await attr("k1", "data-balken")) === "2" && +(await attr("k1", "data-balken-zahl")) >= 20, 10000), `${await attr("k1", "data-balken")} ${await attr("k1", "data-balken-zahl")}`);
    await ctx.close();

    // Einstellungen › Reihen: Preis, Zähler und Preis setzen, Art wechseln
    const s2 = await neu(1440, 900, "settings/reihen"), p2 = s2.page;
    await p2.waitForSelector(`tr[data-reihe="${e3}"]`);
    ok("Reihen-Tabelle zeigt den Preis je Zähler", (await p2.locator(`tr[data-reihe="${e3}"] td[data-preis]`).innerText()).includes("0,32 € je kWh"), await p2.locator(`tr[data-reihe="${e3}"] td[data-preis]`).innerText());
    await p2.getByRole("button", { name: "Menü Reihe Energie 3" }).click();
    await menueEintrag(p2, "Zähler und Preis …").click();
    const dlg = p2.getByRole("dialog");
    ok("Dialog Zähler und Preis: Hinweis zum Tageszähler, fester Preis 0,32", await dlg.getByText("Tageszähler mit Rücksetzung um Mitternacht wird erkannt", { exact: false }).isVisible() && (await dlg.getByRole("radio", { name: "Fest", exact: true }).getAttribute("aria-checked")) === "true" && (await dlg.getByLabel("Euro je kWh").inputValue()) === "0,32");
    await dlg.getByLabel("Euro je kWh").fill("0,3549");
    await dlg.getByRole("button", { name: "Speichern" }).click();
    ok("Fester Preis mit Komma gespeichert (0,3549 € je kWh)", await bis(async () => (await j(`/api/reihen/${e3}`)).preis_fest === 0.3549, 5000));
    await p2.getByRole("button", { name: "Menü Reihe Energie 3" }).click();
    await menueEintrag(p2, "Zähler und Preis …").click();
    await dlg.getByRole("radio", { name: "Aus Preisreihe", exact: true }).click();
    await dlg.locator("select").selectOption({ label: "Leistung 2 (W)" });
    ok("Preis aus Reihe: Einheit Cent oder Euro wählbar, Hinweis zur laufenden Stunde", await dlg.getByRole("radio", { name: "Cent je kWh" }).isVisible() && await dlg.getByRole("radio", { name: "Euro je kWh" }).isVisible() && await dlg.getByText("keine Vorschau", { exact: false }).isVisible());
    await dlg.getByRole("radio", { name: "Euro je kWh" }).click();
    await dlg.getByRole("button", { name: "Speichern" }).click();
    ok("Preisreihe gespeichert (Reihe und Einheit Euro)", await bis(async () => { const r = await j(`/api/reihen/${e3}`); return r.preis_art === "reihe" && r.preis_reihe === +id["Leistung 2"] && r.preis_einheit === "eur"; }, 5000));
    await sj("PATCH", `/api/reihen/${e3}`, { preis_art: "fest", preis_fest: 0.32 });
    await p2.getByRole("button", { name: "Menü Reihe Feuchte 5" }).click();
    await menueEintrag(p2, "Als Zähler führen").click();
    ok("Art per Menü: Feuchte als Zähler (vorhandene Werte neu bewertet)", await bis(async () => (await j(`/api/reihen/${f5}`)).art === "zaehler" && (await p2.locator(`tr[data-reihe="${f5}"] td[data-art]`).innerText()) === "Zähler", 8000));
    await p2.getByRole("button", { name: "Menü Reihe Feuchte 5" }).click();
    await menueEintrag(p2, "Als Momentwert führen").click();
    ok("Art zurück auf Momentwert", await bis(async () => (await j(`/api/reihen/${f5}`)).art === "momentwert", 8000));
    await p2.goto(BASIS + "/#/settings/metadaten"); await p2.waitForSelector("#m-titel");
    ok("Metadaten: Hinweis bei der Art", await p2.getByText("Tageszähler mit Rücksetzung um Mitternacht wird erkannt", { exact: false }).isVisible());
    // Aufzeichnen als Zähler aus dem Topic-Baum
    await p2.goto(BASIS + "/#/topics"); await p2.waitForSelector('[data-topic="quelle-c/18/total"]');
    await p2.locator('[data-topic="quelle-c/18/total"]').click({ button: "right" });
    await menueEintrag(p2, "Als Zähler aufzeichnen").click();
    ok("Topic als Zähler aufzeichnen: Reihe mit Art Zähler", await bis(async () => (await j("/api/reihen")).some((r) => r.topic === "quelle-c/18/total" && r.art === "zaehler"), 8000));
    await s2.ctx.close();

    // Telefon: Kosten-Kennzahlen und Balken ohne waagrechtes Scrollen
    for (const breite of [375, 390]) {
      const t = await neu(breite, 812, `dashboard?zeitraum=monat&von=${datumText(vorm)}`);
      await sj("PATCH", `/api/reihen/${e3}`, { preis_art: "fest", preis_fest: 0.32 });
      await t.page.reload(); await t.page.waitForSelector(".kosten-kennzahl");
      const w = await t.page.evaluate(() => [document.documentElement.scrollWidth, innerWidth]);
      ok(`${breite} px: Kosten-Kennzahlen sichtbar, kein Überlauf`, w[0] <= w[1] && (await t.page.locator(".kosten-kennzahl").count()) === 4, String(w));
      await t.ctx.close();
    }
    // Alle Stile und Themes: Balken mit Vergleich zeichnen ohne Seitenfehler
    {
      const d = (await j("/api/dashboards")).find((x) => x.name === "Übersicht");
      d.layout.kacheln = d.layout.kacheln.map((x) => (x.id === "k2" ? { ...x, vergleich: true, breit: true, reihen: x.reihen.map((r) => ({ ...r, art: "verbrauch" })) } : x));
      await sj("PUT", `/api/dashboards/${d.id}`, { name: d.name, layout: d.layout });
      for (const stil of ["offen", "glas", "kacheln"]) for (const theme of ["tahini", "anthrazit", "cherry"]) {
        const c2 = await browser.newContext({ viewport: { width: 1280, height: 800 }, locale: "de-DE", timezoneId: "Europe/Berlin" });
        await c2.addInitScript(([th, st]) => { try { localStorage.setItem("metr.theme", th); localStorage.setItem("metr.stil", st); } catch { /* ok */ } }, [theme, stil]);
        const pg = await c2.newPage(); let seitenfehler = "";
        pg.on("pageerror", (e) => { seitenfehler = e.message; });
        await pg.goto(BASIS + `/#/dashboard/${d.id}?zeitraum=monat&von=${datumText(vorm)}&vergleich=vormonat`); await pg.waitForSelector('[data-kachel-id="k2"] .diagramm canvas');
        const gut = await bis(async () => +(await pg.locator('[data-kachel-id="k2"] .diagramm').getAttribute("data-balken-zahl")) >= 28 && +(await pg.locator('[data-kachel-id="k2"] .diagramm').getAttribute("data-balken-vergleich")) >= 28, 10000);
        ok(`${stil}/${theme}: Balken mit Vormonat, Kosten-Kennzahlen, keine Seitenfehler`, gut && (await pg.locator(".kosten-kennzahl").count()) === 4 && !seitenfehler, seitenfehler);
        await c2.close();
      }
    }
    // Screenshots (nur mit --kosten-bilder <Ordner> oder KOSTEN_BILDER)
    const KB = arg("--kosten-bilder") || process.env.KOSTEN_BILDER;
    if (KB) {
      const { mkdirSync } = await import("node:fs"); mkdirSync(KB, { recursive: true });
      const d = (await j("/api/dashboards")).find((x) => x.name === "Übersicht");
      const bild = async (name, b, h, hash, stil = "offen", theme = "tahini", vor = null, voll = false) => {
        const c3 = await browser.newContext({ viewport: { width: b, height: h }, locale: "de-DE", timezoneId: "Europe/Berlin", deviceScaleFactor: 1 });
        await c3.addInitScript(([th, st]) => { try { localStorage.setItem("metr.theme", th); localStorage.setItem("metr.stil", st); } catch { /* ok */ } }, [theme, stil]);
        const pg = await c3.newPage();
        await pg.goto(BASIS + "/#/" + hash); await pg.waitForSelector(".app-haupt h1"); await pg.waitForTimeout(3000);
        if (vor) await vor(pg);
        await pg.screenshot({ path: `${KB}/${name}.png`, fullPage: voll });
        await c3.close();
      };
      const tooltip = async (pg) => { const bb = await pg.locator('[data-kachel-id="k2"] .diagramm').boundingBox(); await pg.mouse.move(bb.x + bb.width * 0.47, bb.y + bb.height * 0.55); await pg.waitForTimeout(700); };
      const monatHash = `dashboard/${d.id}?zeitraum=monat&von=${datumText(vorm)}&vergleich=vormonat`;
      await bild("monat-verbrauch-balken-vormonat", 1440, 900, monatHash, "offen", "tahini", async (pg) => { await pg.locator('[data-kachel-id="k2"]').scrollIntoViewIfNeeded(); await tooltip(pg); });
      await bild("monat-verbrauch-balken-vormonat-kacheln", 1440, 900, monatHash, "kacheln", "cherry", async (pg) => { await pg.locator('[data-kachel-id="k2"]').scrollIntoViewIfNeeded(); });
      await bild("monat-verbrauch-balken-vormonat-glas", 1440, 900, monatHash, "glas", "anthrazit", async (pg) => { await pg.locator('[data-kachel-id="k2"]').scrollIntoViewIfNeeded(); });
      await bild("kosten-kennzahlen-und-summe", 1440, 900, monatHash, "offen", "tahini", null, true);
      {   // Jahr: Kosten je Monat gegen Vorjahr
        const l = structuredClone(d.layout); l.kacheln = l.kacheln.map((x) => (x.id === "k2" ? { ...x, titel: "Energie Kosten", reihen: x.reihen.map((r) => ({ ...r, art: "kosten" })) } : x));
        await sj("PUT", `/api/dashboards/${d.id}`, { name: d.name, layout: l });
        await bild("jahr-kosten-balken-vorjahr", 1440, 900, `dashboard/${d.id}?zeitraum=jahr&vergleich=vorjahr`, "offen", "ivory", async (pg) => { await pg.locator('[data-kachel-id="k2"]').scrollIntoViewIfNeeded(); });
        await sj("PUT", `/api/dashboards/${d.id}`, { name: d.name, layout: d.layout });
      }
      await bild("einstellung-preis-fest", 1440, 900, "settings/reihen", "offen", "tahini", async (pg) => { await pg.getByRole("button", { name: "Menü Reihe Energie 3" }).click(); await menueEintrag(pg, "Zähler und Preis …").click(); await pg.waitForTimeout(500); });
      {   // Preisreihe fürs Bild: Preis der laufenden Stunde in Cent je kWh
        const b0 = (await j("/api/broker"))[0];
        const pr = await sj("POST", "/api/auswahl", { broker_id: b0.id, muster: "quelle-d/preis/0/total" });
        await sj("PATCH", `/api/reihen/${pr.reihe_id}`, { name: "Strompreis laufende Stunde", einheit: "ct/kWh" });
        await sj("PATCH", `/api/reihen/${e3}`, { preis_art: "reihe", preis_reihe: pr.reihe_id, preis_einheit: "ct" });
      }
      await bild("einstellung-preis-aus-reihe", 1440, 900, "settings/reihen", "offen", "tahini", async (pg) => { await pg.getByRole("button", { name: "Menü Reihe Energie 3" }).click(); await menueEintrag(pg, "Zähler und Preis …").click(); await pg.getByRole("dialog").getByRole("radio", { name: "Aus Preisreihe", exact: true }).click(); await pg.waitForTimeout(500); });
      await sj("PATCH", `/api/reihen/${e3}`, { preis_art: "fest", preis_fest: 0.32 });
      await bild("telefon-monat-balken-kosten", 390, 844, monatHash, "offen", "tahini", null, true);
      await bild("telefon-monat-balken-kacheln", 390, 844, monatHash, "kacheln", "anthrazit", null, true);
      console.log("Kosten-Screenshots in", KB);
    }
    await sj("PATCH", `/api/reihen/${e3}`, { preis_art: "ohne" });
  }
  if (gruppe("Wirkung: Auswahl, Speichern je Browser, Standard der Installation, kein Flackern, alle Werte in allen Themes und Stilen lesbar")) {
    const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
    const page = await ctx.newPage();
    const wirkung = () => page.evaluate(() => [document.documentElement.dataset.wirkung, localStorage.getItem("metr.wirkung") ?? ""].join(","));
    try {
      await sj("PUT", "/api/darstellung", { standard: "tahini", stil: "offen", wirkung: "messgeraet" });
      await page.goto(BASIS + "/#/settings/darstellung");
      ok("Standard der Installation ist Messgerät, ohne eigene Wahl", await bis(async () => (await wirkung()) === "messgeraet,"));
      ok("vier Werte zur Wahl, Standard gekennzeichnet", await bis(async () => (await page.locator("[data-wirkung-wahl]").count()) === 4 && /Standard/.test(await page.locator('[data-wirkung-wahl="messgeraet"]').innerText()), 5000));   // wait: the page renders after the data attribute is set
      await page.locator('[data-wirkung-wahl="ebenen"]').click();
      ok("Wahl wirkt sofort und gilt für diesen Browser", await bis(async () => (await wirkung()) === "ebenen,ebenen") && (await page.locator('[data-wirkung-wahl="ebenen"]').getAttribute("aria-checked")) === "true");
      // Kein Flackern: das Attribut steht nach dem Skript im Kopf, bevor ein Modul läuft (readyState interactive kommt vor den Modulen)
      await page.addInitScript(() => { document.addEventListener("readystatechange", () => { if (document.readyState === "interactive") window.__wirkungFrueh = document.documentElement.dataset.wirkung; }); });
      await page.reload();
      ok("kein Flackern: Browserwahl steht vor dem ersten Modul", (await bis(() => page.evaluate(() => window.__wirkungFrueh))) === "ebenen");
      await sj("PUT", "/api/darstellung", { standard: "tahini", wirkung: "material" });
      await page.reload();
      ok("Vorrang: eigene Wahl vor neuem Standard der Installation", await bis(async () => (await wirkung()) === "ebenen,ebenen"));
      await page.getByRole("button", { name: "Eigene Wahl entfernen" }).click();
      ok("ohne eigene Wahl gilt der Standard der Installation (Material)", await bis(async () => (await wirkung()) === "material,"));
      await page.reload();
      ok("Standard ohne Flackern aus dem <html>-Tag", (await bis(() => page.evaluate(() => window.__wirkungFrueh))) === "material");
      await page.locator('[data-wirkung-wahl="flach"]').click();
      await page.getByRole("button", { name: "Als Standard für alle setzen" }).click();
      ok("Als Standard für alle gespeichert (Server)", await bis(async () => (await j("/api/darstellung")).wirkung === "flach"));
      await page.goto(BASIS + "/#/settings/darstellung/designer");
      await page.locator('[data-designer-wirkung="material"]').click();
      ok("Theme-Designer: Wahl der Wirkung wirkt auf die Vorschau", await bis(async () => (await wirkung()) === "material,material"));
      // Lesbarkeit: alle vier Werte in allen Themes und Stilen auf dem Dashboard; Text gegen die Fläche, auf der er steht
      await sj("PUT", "/api/darstellung", { standard: "tahini", stil: "offen", wirkung: "messgeraet" });
      await page.evaluate(() => localStorage.removeItem("metr.wirkung"));
      await page.goto(BASIS + "/#/dashboard"); await bis(() => page.locator(".kennzahl").count());
      const THEMES = ["tahini", "anthrazit", "pomelo", "chocolate", "cherry", "ivory"], STILE = ["offen", "glas", "kacheln"], WIRK = ["flach", "ebenen", "material", "messgeraet"];
      const schlecht = [];
      await page.addStyleTag({ content: "*, *::before, *::after { transition: none !important; animation: none !important; }" });   // Messung ohne Farbübergänge
      for (const th of THEMES) for (const st of STILE) for (const w of WIRK) {
        await page.evaluate(([th, st, w]) => { const d = document.documentElement; d.dataset.theme = th; d.dataset.stil = st; d.dataset.wirkung = w; }, [th, st, w]);
        await warte(120);
        const f = await page.evaluate(() => {
          const farbe = (x) => { const c = document.createElement("canvas").getContext("2d"); c.fillStyle = "#000"; c.fillStyle = x; c.fillRect(0, 0, 1, 1); return [...c.getImageData(0, 0, 1, 1).data]; };
          const lum = ([r, g, b]) => [r, g, b].map((v) => { v /= 255; return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }).reduce((s, v, i) => s + v * [0.2126, 0.7152, 0.0722][i], 0);
          const k = (a, b) => { const [p, q] = [lum(a), lum(b)].sort((m, n) => n - m); return (p + 0.05) / (q + 0.05); };
          const root = getComputedStyle(document.documentElement), v = (n, el = document.documentElement) => getComputedStyle(el).getPropertyValue(n).trim();
          // Fläche unter einem Element: erste deckende Hintergrundfarbe der Vorfahren; Glas (teildeckend) zählt nicht (dort prüft die Ableitung die Mischfarben)
          const flaeche = (el) => { for (let e = el; e; e = e.parentElement) { const c = farbe(getComputedStyle(e).backgroundColor); if (c[3] === 255) return c; if (c[3] > 0) return null; } return farbe(v("--grund")); };
          const aus = [];
          const pruefe = (name, el, min = 4.5, bg) => { if (!el || !el.offsetParent) return; const g = bg ?? flaeche(el); if (!g) return; const x = k(farbe(getComputedStyle(el).color), g); if (x < min) aus.push(`${name} ${x.toFixed(2)}`); };
          for (const s of [".kennzahl-wert", ".kennzahl-label", ".kennzahl-meta > span", ".kennzahl-einheit", ".status-zeile .marke", ".seitenleiste a", ".knopf-primaer", "h1", ".tab"]) document.querySelectorAll(s).forEach((el, i) => i < 2 && pruefe(s, el));
          const w = document.documentElement.dataset.wirkung;
          if (w === "material") {   // Verläufe: Schrift gegen beide Enden
            for (const n of ["--tiefe-akzent-oben", "--tiefe-akzent-unten"]) { pruefe("Knopf auf " + n, document.querySelector(".knopf-primaer"), 4.5, farbe(root.getPropertyValue(n))); pruefe("gewählter Menüknopf auf " + n, document.querySelector('.seitenleiste a[aria-current="page"]'), 4.5, farbe(root.getPropertyValue(n))); }
            for (const n of ["--tiefe-menue-oben", "--tiefe-menue-unten"]) pruefe("Menüknopf auf " + n, document.querySelector('.seitenleiste a:not([aria-current="page"])'), 4.5, farbe(root.getPropertyValue(n)));
          }
          if (w === "ebenen" && !document.documentElement.dataset.stil.match(/glas|kacheln/)) pruefe("Achsenschrift auf der Platte", document.querySelector(".kennzahl-label"), 4.5, farbe(root.getPropertyValue("--tiefe-platte")));
          return aus;
        });
        if (f.length) schlecht.push(`${th}/${st}/${w}: ${f.join(", ")}`);
      }
      ok("alle vier Wirkungen in 6 Themes und 3 Stilen: Text mindestens 4,5:1", schlecht.length === 0, schlecht.slice(0, 6).join(" | "));
    } finally {
      await sj("PUT", "/api/darstellung", { standard: "tahini", stil: "offen", wirkung: "messgeraet" });
      await ctx.close();
    }
  }

  if (gruppe("Keine konkreten Assets, nur Berliner Zeit, kein Passwort in der Oberfläche")) {
    const { ctx, page } = await neu();
    let alles = "";
    for (const h of ["dashboard", "topics", "settings/broker", "settings/eingang", "settings/reihen", "settings/metadaten", "settings/aufbewahrung", "settings/system"]) {
      await page.goto(BASIS + "/#/" + h); await page.waitForSelector(".app-haupt h1"); await page.waitForTimeout(500);
      alles += await page.evaluate(() => document.body.innerText + " " + [...document.querySelectorAll("input,textarea")].map((i) => i.value + " " + (i.placeholder || "")).join(" "));
    }
    const treffer = alles.match(/ems-?esp|loxone|loxberry|miniserver|192\.168\.|\bUTC\b|\bGMT\b|[+-]00:00/gi);
    ok("keine konkreten Assets, Adressen oder UTC in Texten und Vorbelegungen", !treffer, String(treffer));
    await ctx.close();
  }
  // Screenshots der Themes (nur mit --bilder <Ordner>): Dashboard mit Diagramm, Topics, Settings/Darstellung, je Theme, Desktop und Telefon
  if (arg("--bilder") || process.env.BILDER) {
    const { mkdirSync } = await import("node:fs");
    const ziel = arg("--bilder") || process.env.BILDER; mkdirSync(ziel, { recursive: true });
    await grundzustand();
    // Plan: [Stil, Theme, Größe, Seiten]; Standard Offen für alle sechs Themes, Kacheln für Ivory, Tahini, Cherry, je ein Dialog (Farbwähler)
    const SEITEN = { dashboard: "dashboard", topics: "topics", einstellungen: "settings/darstellung", "einstellungen-broker": "settings/broker" };
    const plan = [];
    for (const st of ["offen", "kacheln"]) for (const th of ["tahini", "cherry", "ivory"]) { plan.push([st, th, "desktop", ["dashboard"]]); plan.push([st, th, "telefon", ["dashboard"]]); }
    plan.push(["offen", "anthrazit", "desktop", ["dashboard"]], ["offen", "tahini", "desktop", ["gescrollt", "farbwaehler"]], ["offen", "tahini", "desktop", ["einstellungen"]]);
    for (const [stil, theme, gr, seiten] of plan) {
      const [b, h] = gr === "desktop" ? [1440, 900] : [375, 812];
      const ctx = await browser.newContext({ viewport: { width: b, height: h }, locale: "de-DE", timezoneId: "Europe/Berlin", deviceScaleFactor: 1 });
      await ctx.addInitScript(([t, st]) => { try { localStorage.setItem("metr.theme", t); localStorage.setItem("metr.stil", st); } catch { /* ok */ } }, [theme, stil]);
      const page = await ctx.newPage();
      for (const name of seiten) {
        if (name === "gescrollt") {
          await page.goto(BASIS + "/#/dashboard"); await page.waitForSelector(".diagramm canvas");
          await page.evaluate(() => window.scrollTo(0, 420)); await page.waitForTimeout(600);
          await page.screenshot({ path: `${ziel}/${stil}-${theme}-${gr}-gescrollt.png` }); continue;
        }
        if (name === "farbwaehler") {
          await page.goto(BASIS + "/#/dashboard"); await page.waitForSelector(".diagramm canvas");
          await page.locator(".chip").first().click({ button: "right" }); await page.getByRole("menuitem", { name: "Farbe ändern" }).click();
          await page.waitForTimeout(400); await page.screenshot({ path: `${ziel}/${stil}-${theme}-${gr}-dialog-farbwaehler.png` }); continue;
        }
        await page.goto(BASIS + "/#/" + SEITEN[name]); await page.waitForSelector(".app-haupt h1");
        if (name === "dashboard") await page.waitForSelector(".diagramm canvas");
        await page.waitForTimeout(1200);
        await page.screenshot({ path: `${ziel}/${stil}-${theme}-${gr}-${name}.png`, fullPage: name !== "dashboard" || gr === "desktop" });
      }
      await ctx.close();
    }
    console.log("Screenshots in", ziel);
  }
  // Screenshots des Theme-Designers (nur mit --designer-bilder <Ordner> oder DESIGNER_BILDER): Designer Desktop und Telefon, ein eigenes Theme in Offen und Kacheln
  const DB = arg("--designer-bilder") || process.env.DESIGNER_BILDER;
  if (DB) {
    const { mkdirSync } = await import("node:fs");
    const { ableite, themeCss } = await import("../src/theme/ableitung.mjs");
    mkdirSync(DB, { recursive: true });
    await grundzustand();
    const f = { grund: "#EEF2F7", karte: "#14213D", akzent: "#FCA311" }, id = "eigen-abnahme1";
    for (const e of (await j("/api/darstellung")).eigene) await j(`/api/darstellung/eigene/${e.id}`, { method: "DELETE" });
    await sj("POST", "/api/darstellung/eigene", { id, name: "Nordlicht", ...f, css: themeCss(id, ableite(f), { glasAusBasis: true }) });
    const bild = async (name, b, h, hash, stil, theme, vor) => {
      const ctx = await browser.newContext({ viewport: { width: b, height: h }, locale: "de-DE", timezoneId: "Europe/Berlin", deviceScaleFactor: 1 });
      await ctx.addInitScript(([t, st]) => { try { if (t) localStorage.setItem("metr.theme", t); localStorage.setItem("metr.stil", st); } catch { /* ok */ } }, [theme, stil]);
      const page = await ctx.newPage();
      await page.goto(BASIS + "/#/" + hash); await page.waitForSelector(".app-haupt h1");
      if (hash === "dashboard") await page.waitForSelector(".diagramm canvas");
      if (vor) await vor(page);
      await page.waitForTimeout(1200);
      await page.screenshot({ path: `${DB}/${name}.png`, fullPage: true });
      await ctx.close();
    };
    const palette = async (page) => { await page.locator("[data-palette-gruppe]").selectOption("ozean"); await page.locator("[data-palette]").nth(3).click(); await page.locator('[data-farbe-waehlen="akzent"]').click(); };
    await bild("designer-desktop", 1440, 900, "settings/darstellung/designer", "offen", null, palette);
    await bild("designer-telefon", 375, 812, "settings/darstellung/designer", "offen", null, palette);
    await bild("designer-hex", 1440, 900, "settings/darstellung/designer", "offen", null, async (page) => {
      await page.locator('[data-hex="akzent"]').fill("c0ffee"); await page.locator('[data-hex="akzent"]').press("Enter");
      await page.locator('[data-hex="grund"]').fill("#12G456"); await page.locator('[data-ebene="akzent"]').scrollIntoViewIfNeeded();
    });
    await bild("eigenes-theme-offen-dashboard", 1440, 900, "dashboard", "offen", id);
    await bild("eigenes-theme-kacheln-dashboard", 1440, 900, "dashboard", "kacheln", id);
    await bild("eigenes-theme-offen-darstellung", 1440, 900, "settings/darstellung", "offen", id);
    await bild("eigenes-theme-kacheln-telefon", 375, 812, "dashboard", "kacheln", id);
    await j(`/api/darstellung/eigene/${id}`, { method: "DELETE" });
    console.log("Designer-Screenshots in", DB);
  }
} finally { await browser.close(); }

console.log(`\n${bestanden} bestanden, ${fehler} fehlgeschlagen`);
process.exit(fehler ? 1 : 0);
