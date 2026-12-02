#!/usr/bin/env node
// Erzeugt src/theme/mqtt-themes.css (Farb-Overrides der vier METR-Themes) und prüft die Kontraste nach WCAG AA.
// Die Ableitung aus drei Grundfarben (60 % Hintergrund, 30 % Karten und Leisten als Glas, 10 % Akzent) steckt in src/theme/ableitung.mjs
// und läuft auch im Browser (späterer Theme-Designer). Layout, Formen, Typografie bleiben in tokens.css/styles.css; hier ändern sich nur Farben.
// Aufruf: npm run themes (--doku schreibt tasks/themes/kontraste.md)
import { readFileSync, writeFileSync, mkdirSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { ableite, MIN_HIERARCHIE, themeCss, mischfarben, pruefListe, rgb, hex, kontrastA, kontrastHex as kontrast, lumA } from "../src/theme/ableitung.mjs";
// Drei Grundfarben je Theme (60-30-10) und Glas-Wunschwerte: gemeinsames Designsystem (src/theme/themes.mjs, Kopie der Quelle)
import { THEMES as BASIS, GLAS, FALLBACK } from "../src/theme/themes.mjs";
const hier = path.dirname(fileURLToPath(import.meta.url));

export const LOGO = { farbe: "#1FFF6B", grund: "#0B1410" };   // fest in allen Themes (eigene Wahl: Neon-Grün, Farbton ca. 140°)
export { kontrast };

// Feste Linienpalette (gleich web/src/farbe.ts LINIEN und app/farben.py); nur Bericht, kein Fehler: schwache Farben kennzeichnet der Farbwähler
export const LINIEN = { blau: "#7db4ff", orange: "#ffa45c", gruen: "#4fe39a", rosa: "#ff7a93", violett: "#c995ff", gelb: "#ffd35a", tuerkis: "#4fd8e8", oliv: "#b9c76b",
  dunkelblau: "#1d4ed8", dunkelrot: "#b42318", dunkelgruen: "#13703a", dunkelviolett: "#6d28d9" };

const T = Object.fromEntries(Object.entries(BASIS).map(([id, b]) => [id, { ...b, ...ableite({ grund: b.grund, karte: b.karte, akzent: b.akzent, glas: { ...GLAS[id], fallback: FALLBACK } }) }]));
const ANPASSUNG = Object.fromEntries(Object.entries(T).map(([i, t]) => [i, t.anpassung]));
// Selbsttest: dieselben Grundfarben ganz ohne Handwerte ableiten; zeigt, ob die Ableitung allein für jedes feste Theme besteht
const ohneHand = Object.entries(BASIS).map(([i, b]) => { const e = ableite({ grund: b.grund, karte: b.karte, akzent: b.akzent, glas: { ...GLAS[i], fallback: FALLBACK } }); return `${i}: ${e.fehler.length ? "offen " + e.fehler.join(",") : "besteht"}`; });
const hue = (h) => { const [r, g, b] = rgb(h).map((v) => v / 255); const mx = Math.max(r, g, b), mn = Math.min(r, g, b), d = mx - mn; if (!d) return 0; const x = mx === r ? ((g - b) / d) % 6 : mx === g ? (b - r) / d + 2 : (r - g) / d + 4; return Math.round(((x * 60) + 360) % 360); };

const kopf = `/* Erzeugt durch dev/themes-mqtt.mjs aus src/theme/ableitung.mjs (vier METR-Themes nach 60-30-10: Hintergrund, Karten und Leisten als Glas, Akzent). Nicht von Hand ändern; Farben und Kontrastprüfung stehen im Skript.
   Nur Farben. Layout, Formen und Typografie bleiben in tokens.css und styles.css. Umschaltung: Attribut data-theme am Wurzelelement. */
:root { --logo: ${LOGO.farbe}; --logo-grund: ${LOGO.grund}; }
`;
const fuss = `
/* Primäre Bedienelemente und eingeschaltete Schalter bekommen einen Rand, wenn der Akzent auf hellem Grund unter 3:1 bleibt */
:root .knopf-primaer, :root .schalter[aria-checked="true"]::before { border-color: var(--akzent-rand); }
:root .seitenleiste a[aria-current="page"]::before { background: var(--fokus); }

/* Stil Offen: Regeln in src/theme/stil-offen.css (Formensprache), Farben und Variablen (--tint, --atmos, Schatten) stehen oben in den Theme-Blöcken. */

/* Stil Glas (data-stil="glas"): Karten und Leisten (30 %) liegen mit Transparenz über dem Seitenhintergrund (60 %) mit weichen, festen Farbflächen.
   blur nur auf Karten, Leisten, Dialogen, Menüs und Meldungen, nicht auf Tabellenzeilen; Text und Diagramm-Canvas bleiben scharf.
   Ohne backdrop-filter bleibt die höhere Deckkraft aus dem Theme-Block, bei prefers-reduced-transparency sind alle Flächen voll gedeckt. */
:root[data-stil="glas"] body::before { content: ""; position: fixed; inset: 0; z-index: -1; pointer-events: none; background: var(--hg-struktur); }
:root[data-stil="glas"] .panel, :root[data-stil="glas"] .seitenleiste { background: var(--glas-panel); border-color: var(--glas-rand); box-shadow: var(--schatten-1), inset 0 1px 0 var(--glas-kante); }
:root[data-stil="glas"] .dialog, :root[data-stil="glas"] .menue, :root[data-stil="glas"] .meldung { background: var(--glas-overlay); border-color: var(--glas-rand); box-shadow: var(--schatten-3), inset 0 1px 0 var(--glas-kante); }
@media (max-width: 640px) { :root[data-stil="glas"] .filter-oben { background: var(--glas-overlay); } }
@supports (backdrop-filter: blur(1px)) or (-webkit-backdrop-filter: blur(1px)) {
  :root[data-stil="glas"] .panel, :root[data-stil="glas"] .seitenleiste, :root[data-stil="glas"] .dialog, :root[data-stil="glas"] .menue, :root[data-stil="glas"] .meldung { -webkit-backdrop-filter: blur(var(--glas-blur)) saturate(var(--glas-sat)); backdrop-filter: blur(var(--glas-blur)) saturate(var(--glas-sat)); }
  @media (max-width: 640px) { :root[data-stil="glas"] .filter-oben { -webkit-backdrop-filter: blur(8px); backdrop-filter: blur(8px); } }
}
@media (prefers-reduced-transparency: reduce) {
  :root[data-stil="glas"] body::before { display: none; }
  :root[data-stil="glas"] .panel, :root[data-stil="glas"] .seitenleiste { background: var(--flaeche-panel); border-color: var(--rand-1); box-shadow: none; -webkit-backdrop-filter: none; backdrop-filter: none; }
  :root[data-stil="glas"] .dialog, :root[data-stil="glas"] .menue, :root[data-stil="glas"] .meldung { background: var(--flaeche-overlay); border-color: var(--rand-1); box-shadow: var(--schatten-3); -webkit-backdrop-filter: none; backdrop-filter: none; }
  @media (max-width: 640px) { :root[data-stil="glas"] .filter-oben { background: var(--flaeche-panel); -webkit-backdrop-filter: none; backdrop-filter: none; } }
}
`;
writeFileSync(path.resolve(hier, "../src/theme/mqtt-themes.css"), kopf + Object.entries(T).map(([i, t]) => themeCss(i, t, { glasAusBasis: true, tiefe: true })).join("") + fuss);

// Prüfung
const kanteZ = [], offenZ = [], schwaechster = {}, glasLinienM = {};
const quellZ = Object.entries(T).map(([i, t]) => `| ${i} | ${t.name} ${t.grund} (${t.quelle[0]}) | ${t.karteName} ${t.karte} (${t.quelle[1]}) | ${t.akzentName} ${t.akzent} (${t.quelle[2]}) |`);
const zeilen = [], linienZ = [], glasZ = [], glasKante = [], glasLinien = []; let fehler = 0;
const pruef = (th, was, fg, bg, min) => { const k = kontrast(fg, bg); const ok = k >= min; if (!ok) fehler++; zeilen.push(`| ${th} | ${was} | ${fg} auf ${bg} | ${k.toFixed(2)} | ${min} | ${ok ? "ok" : "ZU NIEDRIG"} |`); };
for (const [id, th] of Object.entries(T)) {
  for (const [fn, t] of [["Hintergrund", th.g], ["Karte", th.k]]) {
    for (const [bn, bg] of [["Fläche", fn === "Karte" ? t.panel : t.grund], ["Vertiefung", t.grund], ["Erhoben", t.erhoben], ...(fn === "Hintergrund" ? [["Tönung (Stil Offen)", th.toenung], ["Atmosphäre (Stil Offen)", th.atmos], ["Schein (Stil Kacheln)", th.glow], ["weiche Chips (Stil Kacheln)", th.chip]] : [])]) {
      if (fn === "Hintergrund" && bn === "Vertiefung") continue;
      const w = `${fn}/${bn}`;
      pruef(id, `Text primär auf ${w}`, t.s1, bg, 4.5); pruef(id, `Text sekundär auf ${w}`, t.s2, bg, 4.5); pruef(id, `Text gedämpft auf ${w}`, t.s3, bg, 4.5);
      pruef(id, `Akzent-Schrift auf ${w}`, t.akzentSchrift, bg, 4.5);
      pruef(id, `Status ok auf ${w}`, t.ok, bg, 4.5); pruef(id, `Status Warnung auf ${w}`, t.warn, bg, 4.5); pruef(id, `Status Fehler auf ${w}`, t.err, bg, 4.5); pruef(id, `Status Info auf ${w}`, t.info, bg, 4.5);
    }
    pruef(id, `Hierarchie primär/sekundär (${fn}), Mindestverhältnis`, t.s1, t.s2, MIN_HIERARCHIE);
    const flaeche = fn === "Karte" ? t.panel : t.grund;
    pruef(id, `Text auf Akzent (Knopf, ${fn})`, t.aufAkzent, t.akzent, 4.5); pruef(id, `Text auf Akzent (Hover, ${fn})`, t.aufAkzent, t.hover, 4.5);
    pruef(id, `Fokusring auf ${fn}`, t.fokus, flaeche, 3); pruef(id, `Eingaberand auf ${fn}`, t.rand2, flaeche, 3);
    pruef(id, `Knopf-/Schalterkante auf ${fn}`, t.akzentRand === "transparent" ? t.akzent : t.akzentRand, flaeche, 3);
  }
  { const k = kontrast(th.kante, th.g.grund); kanteZ.push(`| ${id} | Kachel-Rand ${th.kante} (30-%-Farbe ${th.karte}) auf Hintergrund ${th.g.grund} | ${k.toFixed(2)} | 3 | ${k >= 3 ? "ok" : "ZU NIEDRIG"} |`); if (k < 3) fehler++; }
  pruef(id, "Karte gegen Hintergrund (Fläche erkennbar)", th.k.panel, th.g.grund, 3);
  // Glas: jede Prüfung gegen die ungünstigste Mischfarbe (Minimum über alle Punkte des Hintergrunds; Dialoge unter der Abdeckung, Dialoge/Menüs auch über Karten-Glas)
  const NAMEN = { karte: "Karte/Leiste", dialog: "Dialog", menue: "Menü/Meldung" };
  for (const [gr, r] of Object.entries(th.gruppen)) {
    const name = NAMEN[gr], pol = r.wechsel ? "Schrift-Polarität gewechselt" : "Polarität der Karte";
    for (const [satz, ms, text] of [[r.k, r.ms, `Glas ${r.alpha} (${pol})`], [th.k, mischfarben(th, gr, FALLBACK), `Rückfall ${FALLBACK} (Basissatz)`]]) {
      { const hv = kontrast(satz.s1, satz.s2); if (hv < MIN_HIERARCHIE) fehler++; glasZ.push(`| ${id} | ${name}, ${text} | Hierarchie primär/sekundär | ${satz.s1} zu ${satz.s2} | ${hv.toFixed(2)} | ${MIN_HIERARCHIE} | ${hv >= MIN_HIERARCHIE ? "ok" : "ZU NIEDRIG"} |`); }
      for (const [was, fg, min] of pruefListe(satz)) {
        const w = ms.map((m) => [kontrastA(rgb(fg), m), m]).sort((x, y) => x[0] - y[0])[0];
        const ok = w[0] >= min; if (!ok) fehler++;
        if (text.startsWith("Glas")) schwaechster[id] = Math.min(schwaechster[id] ?? 99, w[0] / min * 4.5 > 0 ? w[0] : w[0]);
        glasZ.push(`| ${id} | ${name}, ${text} | ${was} | ${fg} auf ${hex(w[1])} | ${w[0].toFixed(2)} | ${min} | ${ok ? "ok" : "ZU NIEDRIG"} |`);
      }
    }
    const hg = th.struktur.punkte, wk = { karte: "wunschPanel", dialog: "wunschOverlay", menue: "wunschMenue" }[gr];
    glasKante.push(`| ${id} | ${name} | ${th.glas.blur} px / ${th.glas.sat} | ${th.glas[wk]} | ${r.alpha} | ${r.wechsel ? "ja" : "nein"} | ${Math.min(...r.ms.map((m, i) => kontrastA(m, hg[i % hg.length]))).toFixed(2)} |`);
    for (const [n, c] of Object.entries(LINIEN)) { const k = Math.min(...r.ms.map((m) => kontrastA(rgb(c), m))); glasLinienM[n] = Math.min(glasLinienM[n] ?? 99, k); }
  }
  for (const [n, c] of Object.entries(LINIEN)) { const k = glasLinienM[n]; glasLinien.push(`| ${id} | ${n} | ${c} | ${k.toFixed(2)} | ${k >= 3 ? "ok" : "schwach (im Farbwähler gekennzeichnet)"} |`); delete glasLinienM[n]; }
  // Achsen- und Gitterfarben des Diagramms: Text sekundär (Achsen) steht oben in der Glas-Prüfung; Gitter ist Zierlinie (Rand 18 %), kein Informationsträger
  for (const [n, c] of Object.entries(LINIEN)) { const k = Math.min(kontrast(c, th.g.grund), kontrast(c, th.toenung), kontrast(c, th.atmos), kontrast(c, th.glow), kontrast(c, th.chip)); offenZ.push(`| ${id} | ${n} | ${c} auf ${th.g.grund} / ${th.toenung} | ${k.toFixed(2)} | ${k >= 3 ? "ok" : "schwach (im Farbwähler gekennzeichnet)"} |`); }
  for (const [n, c] of Object.entries(LINIEN)) { const k = kontrast(c, th.k.panel); linienZ.push(`| ${id} | ${n} | ${c} auf ${th.k.panel} | ${k.toFixed(2)} | ${k >= 3 ? "ok" : "schwach (im Farbwähler gekennzeichnet)"} |`); }
}
const logoZ = [];
for (const [id, t] of Object.entries(T)) {
  logoZ.push(`| ${id} | Logo-Schrift auf Logo-Grund | ${kontrast(LOGO.farbe, LOGO.grund).toFixed(2)} | Logo-Grund auf Leiste ${kontrast(LOGO.grund, t.k.panel).toFixed(2)} | Farbton-Abstand Logo zu Akzent ${Math.min(Math.abs(hue(LOGO.farbe) - hue(t.k.akzent)), 360 - Math.abs(hue(LOGO.farbe) - hue(t.k.akzent)))} Grad (Logo ${hue(LOGO.farbe)}, Akzent ${hue(t.k.akzent)}) |`);
}
console.log(linienZ.filter((z) => z.includes("schwach")).length + " Linienfarben schwach auf einer Kartenfläche (nur Hinweis)");
console.log(zeilen.filter((z) => z.includes("ZU NIEDRIG")).join("\n") || "Alle Kontrastprüfungen bestanden");
console.log(logoZ.join("\n"));
console.log("Anpassung: " + JSON.stringify(ANPASSUNG));
console.log("Offene Prüfungen der Ableitung: " + JSON.stringify(Object.fromEntries(Object.entries(T).map(([i, t]) => [i, t.fehler]))));
console.log("Ableitung ohne Handwerte: " + ohneHand.join("; "));
console.log("Schwächster Glas-Kontrast: " + JSON.stringify(Object.fromEntries(Object.entries(schwaechster).map(([i, v]) => [i, +v.toFixed(2)]))));
console.log("Wechsel: " + JSON.stringify(Object.fromEntries(Object.entries(T).map(([i, t]) => [i, Object.entries(t.gruppen).filter(([, r]) => r.wechsel).map(([n]) => n)]))));
console.log("Glas: " + Object.entries(T).map(([i, t]) => `${i} Karte ${t.glas.panel} / Dialog ${t.glas.overlay} / Menü ${t.glas.menue}`).join("; "));
// Paletten des Theme-Designers (src/theme/paletten.json): die Gruppe METR muss exakt die drei Grundfarben der festen Themes tragen
{
  const pal = JSON.parse(readFileSync(path.resolve(hier, "../src/theme/paletten.json"), "utf8"));
  const metr = pal.gruppen.find((g) => g.id === "metr")?.paletten ?? [];
  const abw = Object.entries(BASIS).filter(([i, b]) => { const p = metr.find((x) => x.id === i); return !p || p.farben.join() !== [b.grund, b.karte, b.akzent].join(); }).map(([i]) => i);
  if (abw.length || metr.length !== Object.keys(BASIS).length) { fehler++; console.log("Paletten: Gruppe METR weicht von den festen Themes ab: " + (abw.join(", ") || "Anzahl")); }
  else console.log(`Paletten: ${pal.gruppen.reduce((n, g) => n + g.paletten.length, 0)} in ${pal.gruppen.length} Gruppen, Gruppe METR stimmt mit den festen Themes überein`);
}
if (process.argv.includes("--doku")) {
  const d = path.resolve(hier, "../../tasks/themes"); mkdirSync(d, { recursive: true });
  writeFileSync(path.join(d, "kontraste.md"), `# Kontraste der METR-Themes (WCAG AA)\n\nErzeugt durch web/dev/themes-mqtt.mjs --doku. Die Grundfarben sind je Theme fest gewählt; Schrift-, Rand-, Akzent-Text-, Fokus- und Statusfarben sind daraus abgeleitet.\n\n## Grundfarben und Quelle\n\n| Theme | 60 % Hintergrund | 30 % Karte (Glas) | 10 % Akzent |\n|---|---|---|---|\n${quellZ.join("\n")}\n\n Text mindestens 4,5:1, Bedienelemente und große Flächen mindestens 3:1.\n\n| Theme | Prüfung | Farben | Kontrast | Soll | Ergebnis |\n|---|---|---|---|---|---|\n${zeilen.join("\n")}\n\n## Logo\n\n| Theme | Prüfung | Kontrast | Plakette | Unterscheidung |\n|---|---|---|---|---|\n${logoZ.join("\n")}\n\n## Stil Kacheln: Rand der Kacheln (einzige Kartengrenze, mindestens 3:1 gegen den Hintergrund; Seitenleiste und Texte siehe Basissatz und Hintergrund)\n\n| Theme | Prüfung | Kontrast | Soll | Ergebnis |\n|---|---|---|---|---|\n${kanteZ.join("\n")}\n\n## Linienfarben im Stil Offen (Hintergrund und leichte Tönung; mindestens 3:1, sonst im Farbwähler gekennzeichnet)\n\n| Theme | Farbe | Farben | Kontrast min. | Ergebnis |\n|---|---|---|---|---|\n${offenZ.join("\n")}\n\n## Stil Glas: Prüfung gegen die ungünstigste Mischfarbe\n\nGlasfarbe mit Deckkraft über jedem Punkt des Hintergrunds (Grundfarbe und die drei Farbflächen; bei Dialog/Menü zusätzlich unter der dunklen Abdeckung). Je Zeile die schlechteste Mischfarbe.\n\n| Theme | Fläche | Prüfung | Farben | Kontrast | Soll | Ergebnis |\n|---|---|---|---|---|---|---|\n${glasZ.join("\n")}\n\n## Stil Glas: Einstellungen und Abgrenzung\n\nKontrast Glasfläche gegen den Hintergrund darunter (kleinster Wert, nur zur Einordnung; die Kante liefern Rand, Schatten und Blur).\n\n| Theme | Fläche | blur / Sättigung | Wunsch-Deckkraft | Deckkraft | Schrift-Polarität gewechselt | Abgrenzung min. |\n|---|---|---|---|---|---|---|\n${glasKante.join("\n")}\n\n## Stil Glas: Linienfarben gegen die Mischfarben (mindestens 3:1, sonst im Farbwähler gekennzeichnet)\n\n| Theme | Farbe | Farbwert | Kontrast min. | Ergebnis |\n|---|---|---|---|---|\n${glasLinien.join("\n")}\n\n## Linienfarben auf der Kartenfläche (Basissatz, voll gedeckt) (mindestens 3:1, sonst im Farbwähler gekennzeichnet)\n\n| Theme | Farbe | Farben | Kontrast | Ergebnis |\n|---|---|---|---|---|\n${linienZ.join("\n")}\n`);
}
process.exit(fehler ? 1 : 0);
