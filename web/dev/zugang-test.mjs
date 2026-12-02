#!/usr/bin/env node
/**
 * Zugang im Browser (Fremdinstallation, METR_LOGIN=on): Anmeldemaske, falsches Passwort, Wechselzwang, System-Seite mit
 * Version und Update-Hinweis, MCP einschalten (Schlüssel einmal sichtbar), Abmelden. Auch in Handy-Breite.
 *   node dev/zugang-test.mjs --api <URL> --pw <neues Passwort> [--neueste 1.1.0] [--sprache de|en] [--bilder <Ordner>]
 * --sprache: Browser-Sprache (Installation ohne METR_LANGUAGE folgt ihr); Standard de.
 * Exit 0 = alle bestanden, 1 = Fehlschlag.
 */
import { chromium } from "playwright";

const arg = (n) => { const i = process.argv.indexOf(n); return i > 0 ? process.argv[i + 1] : undefined; };
const API = arg("--api").replace(/\/$/, ""), PW = arg("--pw"), NEUESTE = arg("--neueste"), SPRACHE = arg("--sprache") || "de", BILDER = arg("--bilder");
const W = {
  de: { anmelden: "Anmelden", falsch: /falsch/, neu: "Neues Passwort", ein: "Einschalten", zu: "Schließen", ab: "Abmelden", kopf: "Kopfzeile", locale: "de-DE" },
  en: { anmelden: "Sign in", falsch: /wrong/i, neu: "new password", ein: "Turn on", zu: "Close", ab: "Sign out", kopf: "Header", locale: "en-US" },
}[SPRACHE];
if (BILDER) { const { mkdir } = await import("node:fs/promises"); await mkdir(BILDER, { recursive: true }); }
let bestanden = 0, fehler = 0;
const ok = (name, bed, info = "") => { if (bed) { bestanden++; console.log("  bestanden:", name); } else { fehler++; console.log("  FEHLGESCHLAGEN:", name, info); } };
const browser = await chromium.launch();
try {
  const page = await (await browser.newContext({ viewport: { width: 375, height: 800 }, locale: W.locale })).newPage();
  await page.goto(API + "/");
  await page.waitForSelector("#zugang-titel");
  ok("Anmeldemaske erscheint ohne Sitzung", (await page.locator("#zugang-titel").innerText()) === W.anmelden);
  ok("html lang " + SPRACHE, (await page.evaluate(() => document.documentElement.lang)) === SPRACHE);
  if (BILDER) await page.screenshot({ path: `${BILDER}/login-${SPRACHE}-telefon.png` });
  ok("Handy-Breite: kein waagrechtes Scrollen", await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await page.fill('input[name="benutzer"]', "admin"); await page.fill('input[name="passwort"]', "falsch");
  await page.click('button[type="submit"]');
  await page.waitForSelector(".fehlertext");
  ok("Falsches Passwort: Meldung", W.falsch.test(await page.locator(".fehlertext").innerText()), await page.locator(".fehlertext").innerText());
  await page.fill('input[name="passwort"]', "admin"); await page.click('button[type="submit"]');
  await page.waitForFunction((n) => document.querySelector("#zugang-titel")?.textContent?.includes(n), W.neu);
  ok("admin/admin: Wechselzwang", true);
  await page.fill('input[name="alt"]', "admin"); await page.fill('input[name="neu"]', PW); await page.fill('input[name="neu2"]', PW + "x");
  ok("Wiederholung verschieden: Knopf aus", await page.locator('button[type="submit"]').isDisabled());
  await page.fill('input[name="neu2"]', PW); await page.click('button[type="submit"]');
  await page.waitForSelector(".seitenleiste");
  ok("Nach dem Wechsel: Anwendung sichtbar", true);
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto(API + "/#/settings/system"); await page.waitForSelector("#v-titel");
  await page.waitForSelector("[data-version]");
  const v = await page.locator("#v-titel").locator("..").locator("..").innerText();
  ok("Version sichtbar", /\d+\.\d+\.\d+/.test(v), v.slice(0, 200));
  if (NEUESTE) ok("Neue Version verfügbar angezeigt", await page.locator('[data-update="verfuegbar"]').filter({ hasText: NEUESTE }).count() === 1, v.slice(0, 300));
  await page.getByRole("button", { name: W.ein }).click();
  await page.waitForSelector("text=Authorization: Bearer");
  const k = await page.locator(`[data-kopier='${W.kopf}']`).innerText();
  ok("MCP eingeschaltet: Schlüssel einmal sichtbar", /^Authorization: Bearer [A-Za-z0-9_-]{40,}$/.test(k), k);
  const r = await fetch(API + "/mcp", { method: "POST", headers: { "content-type": "application/json", accept: "application/json, text/event-stream", authorization: k.split(": ")[1] }, body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "tools/list" }) });
  ok("MCP antwortet mit diesem Schlüssel", r.status === 200, String(r.status));
  await page.locator("button.knopf-primaer", { hasText: W.zu }).click();
  ok("Schlüssel danach nicht mehr sichtbar", (await page.locator("text=Authorization: Bearer").count()) === 0);
  await page.getByRole("button", { name: W.ab }).click();
  await page.waitForSelector("#zugang-titel");
  ok("Abmelden: zurück zur Anmeldemaske", (await page.locator("#zugang-titel").innerText()) === W.anmelden);
  if (BILDER) { await page.setViewportSize({ width: 1280, height: 800 }); await page.screenshot({ path: `${BILDER}/login-${SPRACHE}.png` }); }
} catch (e) { fehler++; console.log("  FEHLGESCHLAGEN: Ablauf", e.message); }
finally { await browser.close(); }
console.log(`\n${bestanden} bestanden, ${fehler} fehlgeschlagen`);
process.exit(fehler ? 1 : 0);
