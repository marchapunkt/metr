#!/usr/bin/env node
/**
 * Access in the browser (foreign installation, METR_LOGIN=on): login form, wrong password, forced password change, system page with
 * version and update notice, turning on MCP (key visible once), sign out. Also at phone width.
 *   node dev/access-test.mjs --api <URL> --pw <new password> [--latest 1.1.0] [--language de|en] [--images <folder>]
 * --language: browser language (an installation without METR_LANGUAGE follows it); default de.
 * Exit 0 = all passed, 1 = failure.
 */
import { chromium } from "playwright";

const arg = (n) => { const i = process.argv.indexOf(n); return i > 0 ? process.argv[i + 1] : undefined; };
const API = arg("--api").replace(/\/$/, ""), PW = arg("--pw"), LATEST = arg("--latest"), LANGUAGE = arg("--language") || "de", IMAGES = arg("--images");
const W = {
  de: { signIn: "Anmelden", wrong: /falsch/, newValue: "Neues Passwort", turnOn: "Einschalten", close: "Schließen", signOut: "Abmelden", header: "Kopfzeile", locale: "de-DE" },
  en: { signIn: "Sign in", wrong: /wrong/i, newValue: "new password", turnOn: "Turn on", close: "Close", signOut: "Sign out", header: "Header", locale: "en-US" },
}[LANGUAGE];
if (IMAGES) { const { mkdir } = await import("node:fs/promises"); await mkdir(IMAGES, { recursive: true }); }
let passed = 0, error = 0;
const ok = (name, bed, info = "") => { if (bed) { passed++; console.log("  passed:", name); } else { error++; console.log("  FAILED:", name, info); } };
const browser = await chromium.launch();
try {
  const page = await (await browser.newContext({ viewport: { width: 375, height: 800 }, locale: W.locale })).newPage();
  await page.goto(API + "/");
  await page.waitForSelector("#access-title");
  ok("Login form appears without a session", (await page.locator("#access-title").innerText()) === W.signIn);
  ok("html lang " + LANGUAGE, (await page.evaluate(() => document.documentElement.lang)) === LANGUAGE);
  if (IMAGES) await page.screenshot({ path: `${IMAGES}/login-${LANGUAGE}-phone.png` });
  ok("Phone width: no horizontal scrolling", await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await page.fill('input[name="username"]', "admin"); await page.fill('input[name="password"]', "wrong");
  await page.click('button[type="submit"]');
  await page.waitForSelector(".error-text");
  ok("Wrong password: message", W.wrong.test(await page.locator(".error-text").innerText()), await page.locator(".error-text").innerText());
  await page.fill('input[name="password"]', "admin"); await page.click('button[type="submit"]');
  await page.waitForFunction((n) => document.querySelector("#access-title")?.textContent?.includes(n), W.newValue);
  ok("admin/admin: forced password change", true);
  await page.fill('input[name="old"]', "admin"); await page.fill('input[name="newValue"]', PW); await page.fill('input[name="newValue2"]', PW + "x");
  ok("Repeat differs: button disabled", await page.locator('button[type="submit"]').isDisabled());
  await page.fill('input[name="newValue2"]', PW); await page.click('button[type="submit"]');
  await page.waitForSelector(".sidebar");
  ok("After the change: application visible", true);
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto(API + "/#/settings/system"); await page.waitForSelector("#v-title");
  await page.waitForSelector("[data-version]");
  const v = await page.locator("#v-title").locator("..").locator("..").innerText();
  ok("Version visible", /\d+\.\d+\.\d+/.test(v), v.slice(0, 200));
  if (LATEST) ok("New version available is shown", await page.locator('[data-update="available"]').filter({ hasText: LATEST }).count() === 1, v.slice(0, 300));
  await page.getByRole("button", { name: W.turnOn }).click();
  await page.waitForSelector("text=Authorization: Bearer");
  const k = await page.locator(`[data-copy='${W.header}']`).innerText();
  ok("MCP turned on: key visible once", /^Authorization: Bearer [A-Za-z0-9_-]{40,}$/.test(k), k);
  const r = await fetch(API + "/mcp", { method: "POST", headers: { "content-type": "application/json", accept: "application/json, text/event-stream", authorization: k.split(": ")[1] }, body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "tools/list" }) });
  ok("MCP answers with this key", r.status === 200, String(r.status));
  await page.locator("button.button-primary", { hasText: W.close }).click();
  ok("Key no longer visible afterwards", (await page.locator("text=Authorization: Bearer").count()) === 0);
  await page.getByRole("button", { name: W.signOut }).click();
  await page.waitForSelector("#access-title");
  ok("Sign out: back to the login form", (await page.locator("#access-title").innerText()) === W.signIn);
  if (IMAGES) { await page.setViewportSize({ width: 1280, height: 800 }); await page.screenshot({ path: `${IMAGES}/login-${LANGUAGE}.png` }); }
} catch (e) { error++; console.log("  FAILED: flow", e.message); }
finally { await browser.close(); }
console.log(`\n${passed} passed, ${error} failed`);
process.exit(error ? 1 : 0);
