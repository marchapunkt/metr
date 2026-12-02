#!/usr/bin/env node
/**
 * UI dictionaries: every key in both languages, same kind (text, list, function), same parameter count,
 * same length for lists; the English texts contain no German leftovers (umlauts, ß, typical German words).
 *   node dev/i18n-test.mjs        Exit 0 = passed, 1 = failed
 * The check for German leftovers uses the same list as the browser test in English (dev/english-test.mjs).
 */
import { T_DE, I18N_DE } from "../src/i18n/de.ts";
import { T_EN, I18N_EN } from "../src/i18n/en.ts";
import { germanLeftovers } from "./detect-german.mjs";

let passed = 0, error = 0;
const ok = (name, bed, info = "") => { if (bed) passed++; else { error++; console.log("  FAILED:", name, info); } };

// Proper names and technical identifiers that may stay German in English (path in the dictionary)
const EXCEPTIONS = new Set([
  "ingest.unitParam", "ingest.descriptionParam",         // parameter names of the HTTP API (&unit=°C)
  "language.names.de",                                           // name of the language in its own language
  "appearance.themes.anthrazit.name",                          // fixed theme names are proper names
  "designer.importWrong",                                      // field names of the export format (base, card, accent)
]);
// Dictionaries with free keys: English may have entries German does not need (palette names from palettes.json)
const FREE = new Set(["palettes"]);
const EXAMPLE = ["Alpha", "Beta", "Gamma", "Delta", "Epsilon"];
const NUM = [3, 7, 11, 13, 17];

function compare(de, en, path) {
  const kind = (x) => (Array.isArray(x) ? "items" : typeof x);
  ok(`same kind ${path}`, kind(de) === kind(en), `${kind(de)} / ${kind(en)}`);
  if (kind(de) !== kind(en)) return;
  if (typeof de === "function") {
    ok(`same parameter count ${path}`, de.length === en.length, `${de.length} / ${en.length}`);
    // Call the function with sample values: number or text, depending on what the German text makes of it
    for (const args of [NUM.slice(0, de.length), EXAMPLE.slice(0, de.length)]) {
      let d = null, e = null;
      try { d = de(...args); e = en(...args); } catch { continue; }
      if (typeof e === "string") checkText(e, path + "()");
      ok(`result is text ${path}`, typeof d === typeof e);
      break;
    }
    return;
  }
  if (kind(de) === "items") { ok(`same length ${path}`, de.length === en.length); de.forEach((x, i) => compare(x, en[i], `${path}[${i}]`)); return; }
  if (kind(de) === "object") {
    const a = Object.keys(de).sort(), b = Object.keys(en).sort();
    const missingEn = a.filter((k) => !b.includes(k)), missingDe = b.filter((k) => !a.includes(k));
    if (FREE.has(path)) { for (const k of b) if (typeof en[k] === "string") checkText(en[k], `${path}.${k}`); return; }
    ok(`same keys ${path || "(root)"}`, !missingEn.length && !missingDe.length, `missing in en: ${missingEn.join(", ")}; missing in de: ${missingDe.join(", ")}`);
    for (const k of a) if (k in en) compare(de[k], en[k], path ? `${path}.${k}` : k);
    return;
  }
  if (typeof en === "string") checkText(en, path);
}
function checkText(text, path) {
  if (EXCEPTIONS.has(path.replace(/\(\)$/, ""))) return;
  const rest = germanLeftovers(text);
  ok(`no German leftovers in en ${path}`, rest.length === 0, `${JSON.stringify(text)} → ${rest.join(", ")}`);
}

compare(T_DE, T_EN, "");
compare(I18N_DE, I18N_EN, "");
// Counter-check: the detection reacts to German text
ok("Detection finds German leftovers", germanLeftovers(T_DE.dash.emptyText).length > 0 && germanLeftovers(I18N_DE.designer.explanation).length > 0);
console.log(`\n${passed} passed, ${error} failed`);
process.exit(error ? 1 : 0);
