#!/usr/bin/env node
/**
 * Wörterbücher der Oberfläche: jeder Schlüssel in beiden Sprachen, gleiche Art (Text, Liste, Funktion), gleiche Parameterzahl,
 * gleiche Länge bei Listen; die englischen Texte enthalten keine deutschen Reste (Umlaute, ß, typische deutsche Wörter).
 *   node dev/texte-test.mjs        Exit 0 = bestanden, 1 = Fehlschlag
 * Die Prüfung auf deutsche Reste nutzt dieselbe Liste wie der Browser-Test in Englisch (dev/englisch-test.mjs).
 */
import { T_DE, TEXTE_DE } from "../src/texte/de.ts";
import { T_EN, TEXTE_EN } from "../src/texte/en.ts";
import { deutscheReste } from "./deutsch-erkennen.mjs";

let bestanden = 0, fehler = 0;
const ok = (name, bed, info = "") => { if (bed) bestanden++; else { fehler++; console.log("  FEHLGESCHLAGEN:", name, info); } };

// Eigennamen und technische Bezeichner, die im Englischen deutsch bleiben dürfen (Pfad im Wörterbuch)
const AUSNAHMEN = new Set([
  "eingang.einheitParam", "eingang.beschreibungParam",         // Parameternamen der HTTP-API (&einheit=°C)
  "sprache.namen.de",                                           // Name der Sprache in ihrer eigenen Sprache
  "darstellung.themes.anthrazit.name",                          // feste Theme-Namen sind Eigennamen
  "designer.importFalsch",                                      // Feldnamen des Export-Formats (grund, karte, akzent)
]);
// Wörterbücher mit freien Schlüsseln: Englisch darf Einträge haben, die Deutsch nicht braucht (Palettennamen aus paletten.json)
const FREI = new Set(["paletten"]);
const BEISPIEL = ["Alpha", "Beta", "Gamma", "Delta", "Epsilon"];
const NUM = [3, 7, 11, 13, 17];

function vergleiche(de, en, pfad) {
  const art = (x) => (Array.isArray(x) ? "liste" : typeof x);
  ok(`gleiche Art ${pfad}`, art(de) === art(en), `${art(de)} / ${art(en)}`);
  if (art(de) !== art(en)) return;
  if (typeof de === "function") {
    ok(`gleiche Parameterzahl ${pfad}`, de.length === en.length, `${de.length} / ${en.length}`);
    // Funktion mit Beispielwerten aufrufen: Zahl oder Text, je nachdem, was der deutsche Text daraus macht
    for (const args of [NUM.slice(0, de.length), BEISPIEL.slice(0, de.length)]) {
      let d = null, e = null;
      try { d = de(...args); e = en(...args); } catch { continue; }
      if (typeof e === "string") pruefeText(e, pfad + "()");
      ok(`Ergebnis ist Text ${pfad}`, typeof d === typeof e);
      break;
    }
    return;
  }
  if (art(de) === "liste") { ok(`gleiche Länge ${pfad}`, de.length === en.length); de.forEach((x, i) => vergleiche(x, en[i], `${pfad}[${i}]`)); return; }
  if (art(de) === "object") {
    const a = Object.keys(de).sort(), b = Object.keys(en).sort();
    const fehlenEn = a.filter((k) => !b.includes(k)), fehlenDe = b.filter((k) => !a.includes(k));
    if (FREI.has(pfad)) { for (const k of b) if (typeof en[k] === "string") pruefeText(en[k], `${pfad}.${k}`); return; }
    ok(`gleiche Schlüssel ${pfad || "(Wurzel)"}`, !fehlenEn.length && !fehlenDe.length, `fehlt in en: ${fehlenEn.join(", ")}; fehlt in de: ${fehlenDe.join(", ")}`);
    for (const k of a) if (k in en) vergleiche(de[k], en[k], pfad ? `${pfad}.${k}` : k);
    return;
  }
  if (typeof en === "string") pruefeText(en, pfad);
}
function pruefeText(text, pfad) {
  if (AUSNAHMEN.has(pfad.replace(/\(\)$/, ""))) return;
  const reste = deutscheReste(text);
  ok(`keine deutschen Reste in en ${pfad}`, reste.length === 0, `${JSON.stringify(text)} → ${reste.join(", ")}`);
}

vergleiche(T_DE, T_EN, "");
vergleiche(TEXTE_DE, TEXTE_EN, "");
// Gegenprobe: die Erkennung schlägt bei deutschem Text an
ok("Erkennung findet deutsche Reste", deutscheReste(T_DE.dash.leerText).length > 0 && deutscheReste(TEXTE_DE.designer.erklaerung).length > 0);
console.log(`\n${bestanden} bestanden, ${fehler} fehlgeschlagen`);
process.exit(fehler ? 1 : 0);
