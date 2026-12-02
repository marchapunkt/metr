// Ableitung eines vollständigen Themes aus drei Grundfarben (60 % Hintergrund, 30 % Karten und Leisten, 10 % Akzent).
// Reine Funktionen ohne Abhängigkeiten: laufen im Build (dev/themes-mqtt.mjs) und zur Laufzeit im Browser (späterer Theme-Designer).
// Aufruf: ableite({ grund, karte, akzent, ueberschreibe?, glas? }) -> { g, k, glas, struktur, pruef, anpassung, fehler }
//   g = Variablen-Satz für Hintergrund und Seite, k = Satz für Karten und Leisten (Text dunkel oder hell je nach Karte).
//   ueberschreibe: { g?, k? } setzt einzelne Felder von Hand (die festen Themes behalten so ihre abgenommenen Farben);
//   die Kontrastanpassung läuft danach trotzdem und schiebt nur Farben, die gegen die ungünstigste Mischfarbe durchfallen.
// themeCss(id, ergebnis) liefert den CSS-Text (gleich dem des Generators), setzeEigenesTheme() hängt ihn im Browser an.
// Gemeinsames Modul des Designsystems (Quelle). Apps mit eigener Klassenstruktur geben themeCss() Optionen mit: eigene Selektoren je Glas-Gruppe
// (gruppen), der Leiste (seitenleiste) und Zusatzvariablen je Satz (zusatz). Ohne Optionen ist die Ausgabe unverändert.

export const WEISS = [255, 255, 255], SCHWARZ = [0, 0, 0];
export const rgb = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));
const lin = (c) => { c /= 255; return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4; };
export const lumA = (c) => { const [r, g, b] = c.map(lin); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
export const kontrastA = (x, y) => { const [p, q] = [lumA(x), lumA(y)].sort((m, n) => n - m); return (p + 0.05) / (q + 0.05); };
export const hex = (c) => "#" + c.map((v) => Math.round(Math.min(255, Math.max(0, v))).toString(16).padStart(2, "0")).join("").toUpperCase();
export const misch = (x, y, p) => x.map((v, i) => v * (1 - p) + y[i] * p);        // Anteil p von y
export const ueber = (fg, al, bg) => fg.map((v, i) => v * al + bg[i] * (1 - al)); // Glasfarbe fg mit Deckkraft al über bg
export const kontrastHex = (a, b) => kontrastA(rgb(a), rgb(b));
export const istDunkel = (c) => kontrastA(c, WEISS) > kontrastA(c, SCHWARZ);
const a = (c, al) => `rgba(${c.map((v) => Math.round(v)).join(",")},${al})`;

export const STANDARD_GLAS = { panel: 0.75, overlay: 0.85, menue: 0.85, blur: 18, sat: 1.35, fallback: 0.94 };
/** Stil Offen: Deckkraft der Tönung unter Diagrammen (30-%-Farbe über dem Hintergrund) */
export const TOENUNG = 0.06;
export const SCRIM = { farbe: [8, 9, 14], deckkraft: 0.6 };   // dunkle Abdeckung hinter Dialogen (tokens.css, oklch 0.1 / 0.6)

// Flächenfarben je Seite: Karte = die 30-%-Farbe selbst (grund = Vertiefung für Eingaben), Hintergrund = die 60-%-Farbe
function flaechen(c, dunkel, karte) {
  if (karte) return { grund: misch(c, dunkel ? SCHWARZ : WEISS, dunkel ? 0.2 : 0.25), panel: c, erhoben: misch(c, WEISS, dunkel ? 0.06 : 0.12), overlay: misch(c, WEISS, dunkel ? 0.04 : 0.18) };
  return { grund: c, panel: misch(c, WEISS, dunkel ? 0.05 : 0.55), erhoben: dunkel ? misch(c, WEISS, 0.10) : misch(c, SCHWARZ, 0.06), overlay: misch(c, WEISS, dunkel ? 0.14 : 0.75) };
}

// Rohwerte einer Seite (vor der Kontrastanpassung): Schrift aus der Farbe der Gegenseite, Statusfarben aus festen Grundtönen
function roh(c, dunkel, andere, akzentHex, karte, g2, minS1 = 10) {
  const pol = dunkel ? WEISS : SCHWARZ, f = flaechen(c, dunkel, karte), akz = rgb(akzentHex);
  // Schrift-Hierarchie: Hauptschrift so weit vom Hintergrund weg wie nötig (Richtung Weiß/Schwarz mit dem Farbstich der 30-%-Farbe), die 30-%-Farbe selbst ist die
  // sekundäre Schrift (die Kontrastanpassung schiebt sie nur, wenn sie unter 4,5:1 liegt), gedämpft liegt dazwischen und der Fläche
  const opp = andere && istDunkel(andere) !== dunkel, farbstich = opp ? andere : misch(pol, c, 0.12);
  let s1 = farbstich; for (let p = 0; kontrastA(s1, c) < minS1 && p < 0.9;) { p = Math.round((p + 0.02) * 100) / 100; s1 = misch(farbstich, pol, p); }
  const s2 = opp ? andere : misch(s1, c, 0.3), s3 = misch(s2, c, 0.3);
  const dk = misch(lumA(g2[0]) < lumA(g2[1]) ? g2[0] : g2[1], SCHWARZ, 0.45), hl = misch(lumA(g2[0]) > lumA(g2[1]) ? g2[0] : g2[1], WEISS, 0.9);
  // Hover: heller; ist der Text auf dem helleren Hover zu schwach (dunkler Akzent wie Cherry Red), wird der Hover etwas dunkler
  const besser = (h) => Math.max(kontrastA(dk, h), kontrastA(hl, h));
  const hover = besser(misch(akz, WEISS, 0.15)) >= 4.5 || besser(misch(akz, SCHWARZ, 0.15)) < besser(misch(akz, WEISS, 0.15)) ? misch(akz, WEISS, 0.15) : misch(akz, SCHWARZ, 0.15);
  const gut = (x) => Math.min(kontrastA(x, akz), kontrastA(x, hover));
  return { scheme: dunkel ? "dark" : "light", grund: hex(f.grund), panel: hex(f.panel), erhoben: hex(f.erhoben), overlay: hex(f.overlay),
    s1: hex(s1), s2: hex(s2), s3: hex(s3), rand: rgb(hex(s1)), rand2: hex(misch(c, s1, 0.45)),
    akzent: akzentHex.toUpperCase(), hover: hex(hover), aufAkzent: hex(gut(dk) >= gut(hl) ? dk : hl), akzentSchrift: akzentHex.toUpperCase(), fokus: akzentHex.toUpperCase(), akzentRand: "transparent",
    ok: "#2E9E64", warn: "#D9A21B", err: "#E5483C", info: "#3F8FD6", schatten: dunkel ? misch(c, SCHWARZ, 0.75).map(Math.round) : rgb(hex(s1)) };
}

// Textfarben, Fokus und Ränder prüfen und zum Pol der Seite schieben (Farbton bleibt), bis sie gegen jede Fläche der Liste bestehen
const FELDER = [["s1", 4.5], ["s2", 4.5], ["s3", 4.5], ["akzentSchrift", 4.5], ["ok", 4.5], ["warn", 4.5], ["err", 4.5], ["info", 4.5], ["fokus", 3], ["rand2", 3]];
function anpassen(t, flaechenListe, log, ohneRandNeu, grenze = {}) {
  const pol = t.scheme === "dark" ? WEISS : SCHWARZ, ok = (c, min) => flaechenListe.every((m) => kontrastA(c, m) >= min + 0.05);
  for (const [feld, min] of FELDER) {
    const c0 = rgb(t[feld]); let p = 0, c = c0;
    const pmax = grenze[feld] ?? 1;
    while (!ok(c, min) && p < pmax) { p = Math.round((p + 0.02) * 100) / 100; c = misch(c0, pol, p); }
    if (p) { log.push(`${feld} ${t[feld]} -> ${hex(c)}`); t[feld] = hex(c); }
  }
  // Hierarchie: primär und sekundär mindestens 1,4:1 auseinander (Kontrastverhältnis): zuerst die Hauptschrift weiter zum Pol, dann die sekundäre zur Fläche
  const mitte = mitteln(flaechenListe);
  for (let n = 0; n < 10 && kontrastA(rgb(t.s1), rgb(t.s2)) < MIN_HIERARCHIE; n++) { t.s1 = hex(misch(rgb(t.s1), pol, 0.25)); log.push(`s1 weiter zum Pol (Hierarchie) -> ${t.s1}`); }
  for (let n = 0; n < 40 && kontrastA(rgb(t.s1), rgb(t.s2)) < MIN_HIERARCHIE; n++) { const s2n = misch(rgb(t.s2), mitte, 0.04); if (!ok(s2n, 4.5)) break; t.s2 = hex(s2n); }
  if (kontrastA(rgb(t.s3), mitte) > kontrastA(rgb(t.s2), mitte)) t.s3 = t.s2;
  if (t.akzentRand === "transparent" ? !ok(rgb(t.akzent), 3) : !ok(rgb(t.akzentRand), 3)) { t.akzentRand = t.s1; log.push(`akzentRand -> ${t.s1}`); }
  if (!ohneRandNeu) t.rand = rgb(t.s1);
}
// Prüfliste (Feld, Soll) für Glas und Karte
/** Mindest-Kontrastverhältnis zwischen primärer und sekundärer Schrift */
export const MIN_HIERARCHIE = 1.2;   // 1,4 ist bei einer 30-%-Farbe nahe Schwarz oder Weiß (Cherry: Smoke Grey als Kartenfläche) zusammen mit 4,5:1 Text nicht erreichbar
export const pruefListe = (t) => [["Text primär", t.s1, 4.5], ["Text sekundär", t.s2, 4.5], ["Text gedämpft", t.s3, 4.5], ["Akzent-Schrift", t.akzentSchrift, 4.5],
  ["Status ok", t.ok, 4.5], ["Status Warnung", t.warn, 4.5], ["Status Fehler", t.err, 4.5], ["Status Info", t.info, 4.5],
  ["Fokusring", t.fokus, 3], ["Eingaberand", t.rand2, 3], ["Knopf-/Schalterkante", t.akzentRand === "transparent" ? t.akzent : t.akzentRand, 3]];

/** Weiche Farbflächen im Seitenhintergrund: Grundfarbe, zwei Mischungen mit dem Akzent (geringe Sättigung), eine Verschiebung zur Textfarbe. Fest, nicht animiert. */
export function struktur(g) {
  const grund = rgb(g.grund), bl = [misch(grund, rgb(g.akzent), 0.30), misch(grund, rgb(g.akzent), 0.16), misch(grund, rgb(g.s1), 0.14)];
  const css = `radial-gradient(ellipse 55% 45% at 10% 6%, ${hex(bl[0])} 0%, transparent 70%), radial-gradient(ellipse 50% 50% at 94% 38%, ${hex(bl[1])} 0%, transparent 70%), radial-gradient(ellipse 60% 45% at 38% 104%, ${hex(bl[2])} 0%, transparent 70%)`;
  return { punkte: [grund, ...bl], css };
}
/** Gruppen der Glasflächen mit eigener Schrift: Karten/Leisten, Dialoge (immer über dunkler Abdeckung), Menüs/Meldungen (ohne Abdeckung, über Seite und Karten). */
export const GRUPPEN = { karte: [".panel", ".seitenleiste"], dialog: [".dialog"], menue: [".menue", ".meldung"] };
const mitteln = (l) => l[0].map((_, i) => l.reduce((s, c) => s + c[i], 0) / l.length);
/** Punkte, über denen die Glasfläche der Gruppe liegen kann (Hintergrund, bei Dialog/Menü auch Karten-Glas darunter, bei Dialog mit Abdeckung). */
function punkteGruppe(erg, gruppe, alKarte) {
  const st = struktur(erg.g), kp = rgb(erg.k.panel);
  const bg = st.punkte, karten = bg.map((p) => ueber(kp, alKarte, p));
  if (gruppe === "karte") return bg;
  const alle = [...bg, ...karten];
  return gruppe === "dialog" ? alle.map((p) => ueber(SCRIM.farbe, SCRIM.deckkraft, p)) : alle;
}
/** Mischfarben der Glasfläche einer Gruppe bei Deckkraft al (alKarte: Deckkraft der Karten darunter). */
export function mischfarben(erg, gruppe, al, alKarte = al) {
  const glas = rgb(gruppe === "karte" ? erg.k.panel : erg.k.overlay);
  return punkteGruppe(erg, gruppe, alKarte).map((p) => ueber(glas, al, p));
}
const fehlt = (t, ms) => [...(kontrastA(rgb(t.s1), rgb(t.s2)) < MIN_HIERARCHIE ? [["Hierarchie primär/sekundär", t.s1, MIN_HIERARCHIE]] : []), ...pruefListe(t).filter(([, fg, min]) => ms.some((m) => kontrastA(rgb(fg), m) < min))];

// Auf Glas darf eine Farbe höchstens zu diesem Anteil zum Pol geschoben werden, sonst verliert sie ihren Farbton (Status wird weiß/schwarz); dann steigt die Deckkraft
const GRENZE = { s2: 0.95, s3: 0.95, ok: 0.92, warn: 0.92, err: 0.92, info: 0.92, akzentSchrift: 0.92, fokus: 1, rand2: 1 };
// Satz einer Glas-Gruppe: Schrift aus der Mischfarbe abgeleitet; die Polarität (helle oder dunkle Schrift) folgt der Mischfarbe und darf von der Karte abweichen
function glasSatz(erg, gruppe, start, alKarte, akzent, gc, kc, kd) {
  const g2 = [gc, kc];
  for (let al = start; ; al = Math.round((al + 0.01) * 100) / 100) {
    const ms = mischfarben(erg, gruppe, al, gruppe === "karte" ? al : alKarte), mitte = mitteln(ms), natuerlich = istDunkel(mitte);
    for (const dunkel of [natuerlich, !natuerlich]) {
      const andere = [gc, kc].find((c) => istDunkel(c) !== dunkel) || null, t = roh(mitte, dunkel, andere, akzent, true, g2), l = [];
      anpassen(t, [...ms, rgb(t.grund), rgb(t.panel), rgb(t.erhoben)], l, false, GRENZE);
      if (!fehlt(t, ms).length) return { satz: t, alpha: al, wechsel: dunkel !== kd, log: l, ms };
    }
    if (al >= 0.96) { const dunkel = natuerlich, t = roh(mitte, dunkel, null, akzent, true, g2), l = []; anpassen(t, ms, l, false, GRENZE); return { satz: t, alpha: al, wechsel: dunkel !== kd, log: l, ms, offen: true }; }
  }
}

/** Vollständiges Theme aus drei Grundfarben. */
export function ableite({ grund, karte, akzent, ueberschreibe = {}, glas = {}, mitStruktur = false }) {
  const gl = { ...STANDARD_GLAS, ...glas }, gc = rgb(grund), kc = rgb(karte), anpassung = [];
  const gd = istDunkel(gc), kd = istDunkel(kc);
  const toenung = ueber(kc, TOENUNG, gc), atmos = misch(gc, kc, 0.07), glow = ueber(rgb(akzent), 0.08, gc), chip = ueber(kc, 0.18, gc);   // Kacheln: Akzent-Schein und weiche Chips   // atmos: hellste Stelle des weichen Hintergrundverlaufs (Stil Offen)   // Stil Offen: 30-%-Farbe als sehr leichte Tönung unter Diagrammen
  const g = { ...roh(gc, gd, kc, akzent, false, [gc, kc]), ...(ueberschreibe.g || {}) };
  const gListe = [rgb(g.grund), rgb(g.panel), rgb(g.erhoben), toenung, atmos, glow, chip];
  const log = []; anpassen(g, gListe, log, !!ueberschreibe.g?.rand);
  // mitStruktur: Schrift der Seite auch auf den weichen Farbflächen des Glas-Hintergrunds prüfen (Text außerhalb der Karten im Stil Glas).
  // Die Flächen hängen von der Schrift ab (dritte Fläche); daher bis zu drei Runden. Ohne Option bleibt die Ableitung unverändert.
  if (mitStruktur) {
    for (let n = 0; n < 3; n++) { const l = []; anpassen(g, [...gListe, ...struktur(g).punkte.slice(1)], l, !!ueberschreibe.g?.rand); log.push(...l); if (!l.length) break; }
    gListe.push(...struktur(g).punkte.slice(1));
  }
  anpassung.push(...log.map((x) => "Hintergrund " + x));
  // Stil Kacheln: Rand der Kacheln in der 30-%-Farbe; er ist die einzige Kartengrenze und braucht 3:1 gegen den Hintergrund (sonst kräftigere Stufe derselben Farbe)
  let kante = kc; for (let p = 0; kontrastA(kante, gc) < 3.05 && p < 1; p = Math.round((p + 0.02) * 100) / 100) kante = misch(kc, gd ? WEISS : SCHWARZ, p + 0.02);
  if (kontrastA(kante, gc) < 3) anpassung.push("Kante: 3:1 nicht erreichbar");
  if (hex(kante) !== hex(kc)) anpassung.push(`Kante ${hex(kc)} -> ${hex(kante)}`);
  // Basissatz der Karte (voll gedeckt: Rückfall ohne backdrop-filter, reduzierte Transparenz): Schrift gegen Karte und 94-%-Mischfarben
  const k = { ...roh(kc, kd, gc, akzent, true, [gc, kc]), ...(ueberschreibe.k || {}) };
  const e0 = { g, k }, msB = [...mischfarben(e0, "karte", gl.fallback), ...mischfarben(e0, "dialog", gl.fallback), ...mischfarben(e0, "menue", gl.fallback), rgb(k.grund), rgb(k.panel), rgb(k.erhoben), rgb(k.overlay)];
  const l2 = []; anpassen(k, msB, l2, !!ueberschreibe.k?.rand); anpassung.push(...l2.map((x) => "Karte (gedeckt) " + x));
  const erg0 = { g, k }, saetze = {};
  const karteS = glasSatz(erg0, "karte", gl.panel, gl.panel, akzent, gc, kc, kd);
  saetze.karte = karteS;
  saetze.dialog = glasSatz(erg0, "dialog", gl.overlay, karteS.alpha, akzent, gc, kc, kd);
  saetze.menue = glasSatz(erg0, "menue", gl.menue, karteS.alpha, akzent, gc, kc, kd);
  const hell = (m) => m.slice().sort((x, y) => lumA(y) - lumA(x)), pf = (m) => { const h = hell(m); return [hex(h[0]), hex(h[h.length - 1])]; };
  const gruppen = {}, fehler = [...fehlt(k, msB).map(([n]) => "gedeckt: " + n), ...fehlt(g, gListe).map(([n]) => "Hintergrund: " + n)];
  for (const [n, r] of Object.entries(saetze)) {
    gruppen[n] = { k: r.satz, alpha: r.alpha, wechsel: r.wechsel, pruef: pf(r.ms), ms: r.ms };
    anpassung.push(...r.log.map((x) => `Glas ${n} ${x}`)); if (r.wechsel) anpassung.push(`Glas ${n}: Polarität gewechselt (${kd ? "helle" : "dunkle"} Schrift der Karte -> ${kd ? "dunkle" : "helle"} Schrift)`);
    if (r.offen) fehler.push("Glas " + n + ": Kontrast offen");
  }
  const pruefB = pf(msB);
  return { g, k, gruppen, pruefBasis: pruefB, toenung: hex(toenung), atmos: hex(atmos), glow: hex(glow), chip: hex(chip), kante: hex(kante), pruefOffen: [hex(gc), hex(toenung), hex(atmos)], pruefKacheln: [hex(gc), hex(glow), hex(chip)], karteRgb: kc, glas: { ...gl, panel: saetze.karte.alpha, overlay: saetze.dialog.alpha, menue: saetze.menue.alpha, wunschPanel: gl.panel, wunschOverlay: gl.overlay, wunschMenue: gl.menue }, struktur: struktur(g), anpassung, fehler };
}

/** Variablen eines Satzes als Liste [Name ohne --, Wert] (color-scheme ohne Präfix). */
export function variablenSet(t) { return variablenSetBasis(t); }
function variablenSetBasis(t) {
  const hx = (h, al) => a(rgb(h), al);
  return [
    ["color-scheme", t.scheme],
    ["grund", t.grund], ["flaeche-panel", t.panel], ["flaeche-erhoben", t.erhoben], ["flaeche-overlay", t.overlay],
    ["flaeche-1", t.grund], ["flaeche-2", t.panel], ["flaeche-3", t.erhoben],
    ["schrift-1", t.s1], ["schrift-2", t.s2], ["schrift-3", t.s3],
    ["rand-1", a(t.rand, 0.18)], ["rand-2", t.rand2],
    ["akzent", t.akzent], ["akzent-hover", t.hover], ["akzent-weich", hx(t.akzent, 0.22)], ["akzent-schrift", t.akzentSchrift],
    ["auf-akzent", t.aufAkzent], ["akzent-rand", t.akzentRand], ["fokus", t.fokus],
    ["positiv", t.ok], ["positiv-weich", hx(t.ok, 0.16)], ["negativ", t.err], ["negativ-weich", hx(t.err, 0.16)],
    ["warnung", t.warn], ["warnung-weich", hx(t.warn, 0.16)], ["info", t.info], ["info-weich", hx(t.info, 0.16)],
    ["color-text-primaer", t.s1], ["color-text-sekundaer", t.s2], ["color-akzent-standard", t.akzent],
    ["farbe-gewinn", t.ok], ["farbe-verlust", t.err],
    ["schatten-1", `0 1px 2px ${a(t.schatten, 0.12)}, 0 4px 12px ${a(t.schatten, 0.14)}`],
    ["schatten-2", `0 2px 4px ${a(t.schatten, 0.12)}, 0 10px 24px ${a(t.schatten, 0.2)}`],
    ["schatten-3", `0 4px 8px ${a(t.schatten, 0.14)}, 0 18px 40px ${a(t.schatten, 0.26)}`],
  ];
}
const zeilenText = (liste) => liste.map(([k, x]) => `  ${k === "color-scheme" ? k : "--" + k}: ${x};`).join("\n");
/** Menüknöpfe des Seitenmenüs (Variante 1, 02.12.2026): Knopffläche in der 60-%-Farbe, Schrift und Symbol in der Akzentfarbe; der gewählte Eintrag ist invertiert
 *  (Fläche Akzent, Schrift 60-%-Farbe). Der Akzent wird nur in der Helligkeit zum Pol der Knopffläche geschoben (Farbton bleibt), bis er 4,5:1 gegen die Fläche
 *  und ihren Hover erreicht; beim gewählten Eintrag wird die Schrift (60-%-Farbe) zum Pol der Akzentfläche geschoben. Die Werte sind absolut (kein var-Bezug)
 *  und gelten deshalb in jedem Satz (Leiste in der 30-%-Farbe, Glas). Rückgabe: Liste [Name ohne --, Wert] und die Kontrastwerte zur Prüfung. */
export function menueTokens(erg) {
  const fl = rgb(erg.g.grund), akz = rgb(erg.g.akzent);
  const schiebe = (c0, flaechen, min = 4.5) => {
    const pol = flaechen.every((f) => istDunkel(f)) ? WEISS : SCHWARZ; let p = 0, c = c0;
    while (!flaechen.every((f) => kontrastA(c, f) >= min + 0.05) && p < 1) { p = Math.round((p + 0.01) * 100) / 100; c = misch(c0, pol, p); }
    return c;
  };
  // Hover der Knopffläche: Richtung Akzent getönt (12 %), nicht heller oder dunkler als nötig
  const hov = misch(fl, akz, 0.12);
  const schrift = schiebe(akz, [fl, hov]);
  // Gewählt: Fläche = Akzent (Hover: 14 % zur Schrift), Schrift = 60-%-Farbe, gegen beide Flächen geprüft
  const gl = akz, gHov0 = misch(akz, istDunkel(akz) ? WEISS : SCHWARZ, 0.14);
  const gSchrift = schiebe(fl, [gl, gHov0]);
  // Rand des gewählten Knopfs: hebt sich die Akzentfläche nicht 3:1 von der Leiste ab (helle Leiste, heller Akzent), zeichnet die Schrift der Fläche einen Rahmen
  const rand = kontrastA(gl, rgb(erg.k.panel)) >= 3.05 ? gl : gSchrift;
  const liste = [["menue-flaeche", hex(fl)], ["menue-flaeche-hover", hex(hov)], ["menue-schrift", hex(schrift)],
    ["menue-gewaehlt-flaeche", hex(gl)], ["menue-gewaehlt-flaeche-hover", hex(gHov0)], ["menue-gewaehlt-schrift", hex(gSchrift)], ["menue-gewaehlt-rand", hex(rand)]];
  const k = { normal: kontrastA(schrift, fl), hover: kontrastA(schrift, hov), gewaehlt: kontrastA(gSchrift, gl), gewaehltHover: kontrastA(gSchrift, gHov0),
    flaecheZuLeiste: kontrastA(fl, rgb(erg.k.panel)), gewaehltZuLeiste: kontrastA(gl, rgb(erg.k.panel)), randZuLeiste: kontrastA(rand, rgb(erg.k.panel)) };
  return Object.assign(liste, { kontraste: k });
}
/** Tiefe (Wirkung, 02.12.2026, Attribut data-wirkung = ebenen, material, messgeraet; Rezepte in stil/tiefe.css): Farbwerte je Theme, absolut (kein var-Bezug).
 *  tiefe-ton: Schattenfarbe aus dem Theme (heller Hintergrund: die 30-%-Farbe, dunkler: die 60-%-Farbe nahe Schwarz), tiefe-staerke: Faktor der Deckkraft (dunkel stärker);
 *  tiefe-ton-k/-staerke-k: dasselbe für Schatten auf der 30-%-Fläche (Leiste).
 *  tiefe-licht: hellste Stelle des Lichts von oben links (A); so stark wie möglich (höchstens 9 % zu Weiß), solange jede Schrift der Seite ihr Soll hält.
 *  tiefe-platte: erhabene Fläche ohne Kachel (A, Diagramm im Stil Offen), heller als der Hintergrund, gleiche Prüfung.
 *  tiefe-ebene: Fläche der Kacheln in A (dunkler Hintergrund: leicht heller, sonst die 60-%-Farbe). tiefe-menue-oben/-unten: Verlauf der Menütasten (B).
 *  tiefe-akzent-oben/-unten: Verlauf auf Akzentflächen (B), beide Enden halten 4,5:1 mit der Schrift auf dem Akzent und der des gewählten Menüknopfs.
 *  tiefe-kante-g/-k: Lichtkante (1 px oben) auf der 60-%- und der 30-%-Fläche. tiefe-glanz: Deckkraft des Glanzes auf Glas (B), Schrift jeder Glas-Gruppe hält ihr Soll.
 *  Rückgabe: Liste [Name ohne --, Wert] mit den Prüfwerten in .kontraste (kleinster Wert je Prüfung). */
export function tiefeTokens(erg) {
  const g = erg.g, gr = rgb(g.grund), dunkel = istDunkel(gr), kc = erg.karteRgb ?? rgb(erg.k.panel);
  const ton = dunkel ? misch(gr, SCHWARZ, 0.7) : (istDunkel(kc) ? kc : rgb(g.s1));
  const pruefG = (fl) => pruefListe(g).every(([, fg, min]) => kontrastA(rgb(fg), fl) >= min + 0.05);
  let pL = 0.09; while (pL > 0 && !pruefG(misch(gr, WEISS, pL))) pL = Math.round((pL - 0.01) * 100) / 100;
  const licht = misch(gr, WEISS, pL);
  // Platte (A, erhabene Fläche ohne Kachel): heller als der Hintergrund, so weit die Schrift der Seite es erlaubt (hell höchstens 45 %, dunkel 14 % zu Weiß)
  let pP = dunkel ? 0.14 : 0.45; while (pP > 0 && !pruefG(misch(gr, WEISS, pP))) pP = Math.round((pP - 0.01) * 100) / 100;
  const platte = misch(gr, WEISS, pP);
  // Ebene (A, Kacheln auf dunklem Hintergrund): heller ist höher, weil Schatten dort kaum tragen; heller Hintergrund: bleibt die 60-%-Farbe (Schatten tragen)
  const ebene = dunkel ? misch(gr, WEISS, Math.min(pP, 0.06)) : gr;
  // Menütasten (B): Verlauf der Knopffläche (60-%-Farbe) leicht hell nach dunkel; beide Enden halten 4,5:1 mit der Menüschrift
  const mt = Object.fromEntries(menueTokens(erg)), mfl = rgb(mt["menue-flaeche"]), msch = rgb(mt["menue-schrift"]), mOk = (c) => kontrastA(msch, c) >= 4.55;
  let pMo = 0.22; while (pMo > 0 && !mOk(misch(mfl, WEISS, pMo))) pMo = Math.round((pMo - 0.01) * 100) / 100;
  let pMu = 0.1; while (pMu > 0 && !mOk(misch(mfl, SCHWARZ, pMu))) pMu = Math.round((pMu - 0.01) * 100) / 100;
  // Akzentverlauf: hält die Schrift auf dem Akzent (Knöpfe, Schalter) und die Schrift des gewählten Menüknopfs (menueTokens)
  const gSchrift = rgb(Object.fromEntries(menueTokens(erg))["menue-gewaehlt-schrift"]);
  const akz = rgb(g.akzent), auf = rgb(g.aufAkzent), haelt = (c) => kontrastA(auf, c) >= 4.55 && kontrastA(gSchrift, c) >= 4.55;
  let pO = 0.16; while (pO > 0 && !haelt(misch(akz, WEISS, pO))) pO = Math.round((pO - 0.01) * 100) / 100;
  let pU = 0.12; while (pU > 0 && !haelt(misch(akz, SCHWARZ, pU))) pU = Math.round((pU - 0.01) * 100) / 100;
  const oben = misch(akz, WEISS, pO), unten = misch(akz, SCHWARZ, pU);
  // Glanz auf Glas: weißer Verlauf über der ungünstigsten Mischfarbe jeder Gruppe; Deckkraft so hoch wie möglich (höchstens 0,10)
  const glanzOk = (al) => Object.values(erg.gruppen ?? {}).every((r) => pruefListe(r.k).every(([, fg, min]) => r.ms.every((m) => kontrastA(rgb(fg), ueber(WEISS, al, m)) >= min + 0.05)));
  let glanz = 0.1; while (glanz > 0 && !glanzOk(glanz)) glanz = Math.round((glanz - 0.01) * 100) / 100;
  const kante = (c) => (istDunkel(c) ? a(WEISS, 0.14) : a(WEISS, 0.7));
  const minG = (fl) => Math.min(...pruefListe(g).map(([, fg, min]) => kontrastA(rgb(fg), fl) / min * 4.5));
  // Schatten auf der 30-%-Fläche (Leiste, Glas): dunkle Karte -> ihre Farbe zu Schwarz; helle Karte -> dunkler Hintergrund oder die Karte zu Schwarz
  const kd = istDunkel(kc), tonK = kd ? misch(kc, SCHWARZ, 0.6) : dunkel ? misch(gr, SCHWARZ, 0.3) : misch(kc, SCHWARZ, 0.55);
  const liste = [["tiefe-ton", hex(ton)], ["tiefe-staerke", dunkel ? "2.4" : "1"], ["tiefe-ton-k", hex(tonK)], ["tiefe-staerke-k", kd ? "2.6" : "1.5"], ["tiefe-licht", hex(licht)], ["tiefe-platte", hex(platte)], ["tiefe-ebene", hex(ebene)],
    ["tiefe-menue-oben", hex(misch(mfl, WEISS, pMo))], ["tiefe-menue-unten", hex(misch(mfl, SCHWARZ, pMu))],
    ["tiefe-akzent-oben", hex(oben)], ["tiefe-akzent-unten", hex(unten)], ["tiefe-kante-g", kante(gr)], ["tiefe-kante-k", kante(kc)], ["tiefe-glanz", String(glanz)]];
  const k = { licht: pL, lichtSchrift: minG(licht), platte: pP, platteSchrift: minG(platte), ebeneSchrift: minG(ebene),
    menueOben: kontrastA(msch, misch(mfl, WEISS, pMo)), menueUnten: kontrastA(msch, misch(mfl, SCHWARZ, pMu)), akzentOben: Math.min(kontrastA(auf, oben), kontrastA(gSchrift, oben)), akzentUnten: Math.min(kontrastA(auf, unten), kontrastA(gSchrift, unten)), glanz };
  return Object.assign(liste, { kontraste: k });
}
/** Elemente der Kartenfläche (30 %); alles darin erbt Text-, Rand- und Statusfarben der Karte */
export const KARTEN = [".panel", ".seitenleiste", ".dialog", ".menue", ".meldung"];  // = alle Glas-Gruppen
/** CSS eines Themes: Variablen für Seite und Hintergrundstruktur; Basissatz der Karten (voll gedeckt); je Glas-Gruppe ein eigener Satz nur mit backdrop-filter;
 *  bei prefers-reduced-transparency gilt wieder der Basissatz. */
export function themeCss(id, erg, optionen = {}) {
  const GR = optionen.gruppen ?? GRUPPEN, leiste = optionen.seitenleiste ?? [".seitenleiste"], plus = optionen.zusatz ?? (() => []);
  const zeilen = (liste) => zeilenText(liste), variablenSet = (t) => [...variablenSetBasis(t), ...plus(t)], vor = (p) => leiste.map((k) => `${p} ${k}`).join(", ");
  const w = `:root[data-theme="${id}"]`, ws = `${w}[data-stil="glas"]`, gl = erg.glas, sel = (l) => l.map((k) => `${ws} ${k}`).join(", "), alle = Object.values(GR).flat();
  const kc = erg.karteRgb, sch = (x1, x2, x3, x4, y1, y2) => [`0 1px 2px ${a(kc, x1)}, 0 4px 12px ${a(kc, x2)}`, `0 2px 4px ${a(kc, x3)}, 0 10px 24px ${a(kc, x4)}`, `0 4px 8px ${a(kc, y1)}, 0 18px 40px ${a(kc, y2)}`];
  const so = sch(0.05, 0.06, 0.06, 0.08, 0.08, 0.12);
  // Stil Offen (Standard): Schatten, Tönung und Prüfflächen in der 30-%-Farbe; Flächen der Karten entfallen (Regeln in der Datei unten)
  const offen = `${w}:not([data-stil="glas"]):not([data-stil="kacheln"]) {\n  --schatten-1: ${so[0]};\n  --schatten-2: ${so[1]};\n  --schatten-3: ${so[2]};\n  --tint: ${a(kc, TOENUNG)};\n  --atmos: radial-gradient(ellipse 70% 55% at 18% 0%, ${erg.atmos} 0%, transparent 70%);\n${erg.pruefOffen.map((x, i) => `  --flaeche-pruef-${i + 1}: ${x};`).join("\n")}\n}\n${vor(`${w}:not([data-stil="glas"]):not([data-stil="kacheln"])`)} {\n${zeilen(variablenSet(erg.k))}\n  color: var(--schrift-1);\n}\n`;
  // Kachel-Schatten: leicht und weich, in der 30-%-Farbe getönt; auf dunklem Hintergrund als dunklerer Schatten, damit er sichtbar bleibt
  const sf = istDunkel(rgb(erg.g.grund)) ? [0, 0, 0] : kc, sa = istDunkel(rgb(erg.g.grund)) ? [0.4, 0.3] : [0.12, 0.08];
  const sk = [`0 2px 8px ${a(sf, sa[0])}, 0 1px 2px ${a(sf, sa[1])}`, `0 4px 14px ${a(sf, sa[0])}, 0 1px 3px ${a(sf, sa[1])}`, `0 8px 28px ${a(sf, sa[0] + 0.06)}, 0 2px 6px ${a(sf, sa[1])}`];
  const wk = `${w}[data-stil="kacheln"]`;
  // Stil Kacheln: Kacheln in der 60-%-Farbe mit feinem Rand in der 30-%-Farbe; Seitenleiste voll in der 30-%-Farbe (Satz der Karte, voll gedeckt)
  const kacheln = `${wk} {\n  --kante: ${erg.kante};\n  --schatten-1: ${sk[0]};\n  --schatten-2: ${sk[1]};\n  --schatten-3: ${sk[2]};\n  --chip: ${a(kc, 0.18)};\n  --glow: radial-gradient(ellipse 60% 45% at 85% 0%, ${a(rgb(erg.g.akzent), 0.08)} 0%, transparent 70%);\n${erg.pruefKacheln.map((x, i) => `  --flaeche-pruef-${i + 1}: ${x};`).join("\n")}\n}\n${vor(wk)} {\n${zeilen(variablenSet(erg.k))}\n  color: var(--schrift-1);\n}\n`;
  const seite = `  --hg-struktur: ${erg.struktur.css};\n  --glas-blur: ${gl.blur}px;\n  --glas-sat: ${gl.sat};\n`;
  const rk = (t, panel, overlay, pf) => `  --glas-panel: ${a(rgb(t.panel), panel)};\n  --glas-overlay: ${a(rgb(t.overlay), overlay)};\n  --glas-rand: ${a(t.rand, 0.28)};\n  --glas-kante: ${a(t.rand, 0.14)};\n${pf.map((m, i) => `  --flaeche-pruef-${i + 1}: ${m};`).join("\n")}\n`;
  const basis = `${ws} {\n${seite}}\n${sel(alle)} {\n${zeilen(variablenSet(erg.k))}\n${rk(erg.k, gl.fallback, gl.fallback, erg.pruefBasis)}  color: var(--schrift-1);\n}\n`;
  // glasAusBasis: Glasfläche in der Kartenfarbe (wie in mischfarben() geprüft) statt in der Mischfarbe des Satzes; ohne Option bleibt die bisherige Ausgabe
  const glasFarbe = (t) => (optionen.glasAusBasis ? { ...t, panel: erg.k.panel, overlay: erg.k.overlay } : t);
  const gruppen = Object.entries(GR).map(([n, l]) => { const r = erg.gruppen[n], t = r.k; return `${sel(l)} {\n${zeilen(variablenSet(t))}\n${rk(glasFarbe(t), n === "karte" ? r.alpha : gl.fallback, n === "karte" ? gl.fallback : r.alpha, r.pruef)}  color: var(--schrift-1);\n}\n`; }).join("");
  const reduziert = `@media (prefers-reduced-transparency: reduce) {\n${sel(alle)} {\n${zeilen(variablenSet(erg.k))}\n${rk(erg.k, gl.fallback, gl.fallback, erg.pruefBasis)}  color: var(--schrift-1);\n}\n}\n`;
  // tiefe: true hängt die Farbwerte der Tiefe (tiefeTokens) an den Block der Seite; ohne Option bleibt die Ausgabe unverändert
  return `${w} {\n${zeilen(variablenSet(erg.g))}\n${zeilen(menueTokens(erg))}\n${optionen.tiefe ? zeilen(tiefeTokens(erg)) + "\n" : ""}}\n${offen}${kacheln}${basis}@supports (backdrop-filter: blur(1px)) or (-webkit-backdrop-filter: blur(1px)) {\n${gruppen}}\n${reduziert}`;
}
/** Browser: eigenes Theme (drei Farben) ableiten (stil: "offen" oder "glas", optional), als Style-Element anhängen und aktivieren. Gibt das Ergebnis mit den Prüfwerten zurück. */
export function setzeEigenesTheme(id, eingabe, stil, optionen = {}) {
  const erg = ableite(eingabe), elId = optionen.elementId ?? "metr-eigenes-theme";
  if (typeof document !== "undefined") {
    let el = document.getElementById(elId);
    if (!el) { el = document.createElement("style"); el.id = elId; document.head.appendChild(el); }
    el.textContent = themeCss(id, erg, optionen); document.documentElement.setAttribute("data-theme", id); if (stil) document.documentElement.setAttribute("data-stil", stil);
  }
  return erg;
}
