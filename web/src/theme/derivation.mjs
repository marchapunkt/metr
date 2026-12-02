// Derives a complete theme from three base colors (60% background, 30% cards and bars, 10% accent).
// Pure functions without dependencies: they run in the build (dev/themes-mqtt.mjs) and at runtime in the browser (later theme designer).
// Usage: derive({ base, card, accent, override?, glass? }) -> { g, k, glass, structure, check, adjustment, error }
//   g = variable set for background and page, k = set for cards and bars (text dark or light depending on the card).
//   override: { g?, k? } sets individual fields by hand (so the fixed themes keep their approved colors);
//   the contrast adjustment still runs afterwards and only shifts colors that fail against the worst-case blend color.
// themeCss(id, result) returns the CSS text (identical to the generator output), setCustomTheme() attaches it in the browser.
// Shared module of the design system (source). Apps with their own class structure pass options to themeCss(): own selectors per glass group
// (groups), for the bar (sidebar) and extra variables per set (extras). Without options the output is unchanged.

export const WHITE = [255, 255, 255], BLACK = [0, 0, 0];
export const rgb = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));
const lin = (c) => { c /= 255; return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4; };
export const lumA = (c) => { const [r, g, b] = c.map(lin); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
export const contrastA = (x, y) => { const [p, q] = [lumA(x), lumA(y)].sort((m, n) => n - m); return (p + 0.05) / (q + 0.05); };
export const hex = (c) => "#" + c.map((v) => Math.round(Math.min(255, Math.max(0, v))).toString(16).padStart(2, "0")).join("").toUpperCase();
export const mix = (x, y, p) => x.map((v, i) => v * (1 - p) + y[i] * p);        // Share p of y
export const over = (fg, al, bg) => fg.map((v, i) => v * al + bg[i] * (1 - al)); // Glass color fg with opacity al over bg
export const contrastHex = (a, b) => contrastA(rgb(a), rgb(b));
export const isDark = (c) => contrastA(c, WHITE) > contrastA(c, BLACK);
const a = (c, al) => `rgba(${c.map((v) => Math.round(v)).join(",")},${al})`;

export const DEFAULT_GLASS = { panel: 0.75, overlay: 0.85, menu: 0.85, blur: 18, sat: 1.35, fallback: 0.94 };
/** Open style: opacity of the tint under charts (30% color over the background) */
export const TINT = 0.06;
export const SCRIM = { color: [8, 9, 14], opacity: 0.6 };   // dark scrim behind dialogs (tokens.css, oklch 0.1 / 0.6)

// Surface colors per page: card = the 30% color itself (base = recess for inputs), background = the 60% color
function surfaces(c, dark, card) {
  if (card) return { base: mix(c, dark ? BLACK : WHITE, dark ? 0.2 : 0.25), panel: c, raised: mix(c, WHITE, dark ? 0.06 : 0.12), overlay: mix(c, WHITE, dark ? 0.04 : 0.18) };
  return { base: c, panel: mix(c, WHITE, dark ? 0.05 : 0.55), raised: dark ? mix(c, WHITE, 0.10) : mix(c, BLACK, 0.06), overlay: mix(c, WHITE, dark ? 0.14 : 0.75) };
}

// Raw values of a page (before the contrast adjustment): text from the opposite side's color, status colors from fixed base tones
function raw(c, dark, other, accentHex, card, g2, minS1 = 10) {
  const pole = dark ? WHITE : BLACK, f = surfaces(c, dark, card), acc = rgb(accentHex);
  // Text hierarchy: primary text as far from the background as needed (toward white/black, with the hue of the 30% color); the 30% color itself is the
  // secondary text (the contrast adjustment shifts it only if it falls below 4.5:1), muted lies in between and the surface
  const opp = other && isDark(other) !== dark, colorCast = opp ? other : mix(pole, c, 0.12);
  let s1 = colorCast; for (let p = 0; contrastA(s1, c) < minS1 && p < 0.9;) { p = Math.round((p + 0.02) * 100) / 100; s1 = mix(colorCast, pole, p); }
  const s2 = opp ? other : mix(s1, c, 0.3), s3 = mix(s2, c, 0.3);
  const dk = mix(lumA(g2[0]) < lumA(g2[1]) ? g2[0] : g2[1], BLACK, 0.45), hl = mix(lumA(g2[0]) > lumA(g2[1]) ? g2[0] : g2[1], WHITE, 0.9);
  // Hover: lighter; if the text on the lighter hover is too weak (dark accent like Cherry Red), the hover becomes slightly darker
  const better = (h) => Math.max(contrastA(dk, h), contrastA(hl, h));
  const hover = better(mix(acc, WHITE, 0.15)) >= 4.5 || better(mix(acc, BLACK, 0.15)) < better(mix(acc, WHITE, 0.15)) ? mix(acc, WHITE, 0.15) : mix(acc, BLACK, 0.15);
  const good = (x) => Math.min(contrastA(x, acc), contrastA(x, hover));
  return { scheme: dark ? "dark" : "light", base: hex(f.base), panel: hex(f.panel), raised: hex(f.raised), overlay: hex(f.overlay),
    s1: hex(s1), s2: hex(s2), s3: hex(s3), edge: rgb(hex(s1)), edge2: hex(mix(c, s1, 0.45)),
    accent: accentHex.toUpperCase(), hover: hex(hover), onAccent: hex(good(dk) >= good(hl) ? dk : hl), accentText: accentHex.toUpperCase(), focus: accentHex.toUpperCase(), accentBorder: "transparent",
    ok: "#2E9E64", warn: "#D9A21B", err: "#E5483C", info: "#3F8FD6", shadow: dark ? mix(c, BLACK, 0.75).map(Math.round) : rgb(hex(s1)) };
}

// Check text colors, focus and borders and shift them toward the page pole (hue stays) until they pass against every surface in the list
const FIELDS = [["s1", 4.5], ["s2", 4.5], ["s3", 4.5], ["accentText", 4.5], ["ok", 4.5], ["warn", 4.5], ["err", 4.5], ["info", 4.5], ["focus", 3], ["edge2", 3]];
function adjust(t, surfaceList, log, withoutEdgeNew, limit = {}) {
  const pole = t.scheme === "dark" ? WHITE : BLACK, ok = (c, min) => surfaceList.every((m) => contrastA(c, m) >= min + 0.05);
  for (const [field, min] of FIELDS) {
    const c0 = rgb(t[field]); let p = 0, c = c0;
    const pmax = limit[field] ?? 1;
    while (!ok(c, min) && p < pmax) { p = Math.round((p + 0.02) * 100) / 100; c = mix(c0, pole, p); }
    if (p) { log.push(`${field} ${t[field]} -> ${hex(c)}`); t[field] = hex(c); }
  }
  // Hierarchy: primary and secondary at least 1.4:1 apart (contrast ratio): first move the primary text further toward the pole, then the secondary toward the surface
  const middle = average(surfaceList);
  for (let n = 0; n < 10 && contrastA(rgb(t.s1), rgb(t.s2)) < MIN_HIERARCHY; n++) { t.s1 = hex(mix(rgb(t.s1), pole, 0.25)); log.push(`s1 further toward the pole (hierarchy) -> ${t.s1}`); }
  for (let n = 0; n < 40 && contrastA(rgb(t.s1), rgb(t.s2)) < MIN_HIERARCHY; n++) { const s2n = mix(rgb(t.s2), middle, 0.04); if (!ok(s2n, 4.5)) break; t.s2 = hex(s2n); }
  if (contrastA(rgb(t.s3), middle) > contrastA(rgb(t.s2), middle)) t.s3 = t.s2;
  if (t.accentBorder === "transparent" ? !ok(rgb(t.accent), 3) : !ok(rgb(t.accentBorder), 3)) { t.accentBorder = t.s1; log.push(`accentBorder -> ${t.s1}`); }
  if (!withoutEdgeNew) t.edge = rgb(t.s1);
}
// Check list (field, target) for glass and card
/** Minimum contrast ratio between primary and secondary text */
export const MIN_HIERARCHY = 1.2;   // 1.4 together with 4.5:1 text is not reachable with a 30% color near black or white (Cherry: Smoke Grey as card surface)
export const checkList = (t) => [["Text primary", t.s1, 4.5], ["Text secondary", t.s2, 4.5], ["Text muted", t.s3, 4.5], ["Accent-Schrift", t.accentText, 4.5],
  ["Status ok", t.ok, 4.5], ["Status warning", t.warn, 4.5], ["Status error", t.err, 4.5], ["Status info", t.info, 4.5],
  ["Fokusring", t.focus, 3], ["Eingaberand", t.edge2, 3], ["Button-/Schalterkante", t.accentBorder === "transparent" ? t.accent : t.accentBorder, 3]];

/** Soft color areas in the page background: base color, two mixes with the accent (low saturation), one shift toward the text color. Fixed, not animated. */
export function structure(g) {
  const base = rgb(g.base), bl = [mix(base, rgb(g.accent), 0.30), mix(base, rgb(g.accent), 0.16), mix(base, rgb(g.s1), 0.14)];
  const css = `radial-gradient(ellipse 55% 45% at 10% 6%, ${hex(bl[0])} 0%, transparent 70%), radial-gradient(ellipse 50% 50% at 94% 38%, ${hex(bl[1])} 0%, transparent 70%), radial-gradient(ellipse 60% 45% at 38% 104%, ${hex(bl[2])} 0%, transparent 70%)`;
  return { points: [base, ...bl], css };
}
/** Groups of glass surfaces with their own text: cards/bars, dialogs (always over a dark scrim), menus/messages (without scrim, over page and cards). */
export const GROUPS = { card: [".panel", ".sidebar"], dialog: [".dialog"], menu: [".menu", ".notice"] };
const average = (l) => l[0].map((_, i) => l.reduce((s, c) => s + c[i], 0) / l.length);
/** Points over which the glass surface of the group can lie (background; for dialog/menu also card glass underneath; for dialog with scrim). */
function pointsGroup(erg, group, alCard) {
  const st = structure(erg.g), kp = rgb(erg.k.panel);
  const bg = st.points, cards = bg.map((p) => over(kp, alCard, p));
  if (group === "card") return bg;
  const all = [...bg, ...cards];
  return group === "dialog" ? all.map((p) => over(SCRIM.color, SCRIM.opacity, p)) : all;
}
/** Blend colors of the glass surface of a group at opacity al (alCard: opacity of the cards underneath). */
export function mixColors(erg, group, al, alCard = al) {
  const glass = rgb(group === "card" ? erg.k.panel : erg.k.overlay);
  return pointsGroup(erg, group, alCard).map((p) => over(glass, al, p));
}
const missing = (t, ms) => [...(contrastA(rgb(t.s1), rgb(t.s2)) < MIN_HIERARCHY ? [["Hierarchy primary/secondary", t.s1, MIN_HIERARCHY]] : []), ...checkList(t).filter(([, fg, min]) => ms.some((m) => contrastA(rgb(fg), m) < min))];

// On glass a color may be shifted toward the pole by at most this share, otherwise it loses its hue (status turns white/black); then the opacity rises
const LIMIT = { s2: 0.95, s3: 0.95, ok: 0.92, warn: 0.92, err: 0.92, info: 0.92, accentText: 0.92, focus: 1, edge2: 1 };
// Set of a glass group: text derived from the blend color; the polarity (light or dark text) follows the blend color and may differ from the card
function glassSet(erg, group, start, alCard, accent, gc, kc, kd) {
  const g2 = [gc, kc];
  for (let al = start; ; al = Math.round((al + 0.01) * 100) / 100) {
    const ms = mixColors(erg, group, al, group === "card" ? al : alCard), middle = average(ms), natural = isDark(middle);
    for (const dark of [natural, !natural]) {
      const other = [gc, kc].find((c) => isDark(c) !== dark) || null, t = raw(middle, dark, other, accent, true, g2), l = [];
      adjust(t, [...ms, rgb(t.base), rgb(t.panel), rgb(t.raised)], l, false, LIMIT);
      if (!missing(t, ms).length) return { bundle: t, alpha: al, change: dark !== kd, log: l, ms };
    }
    if (al >= 0.96) { const dark = natural, t = raw(middle, dark, null, accent, true, g2), l = []; adjust(t, ms, l, false, LIMIT); return { bundle: t, alpha: al, change: dark !== kd, log: l, ms, open: true }; }
  }
}

/** Complete theme from three base colors. */
export function derive({ base, card, accent, override = {}, glass = {}, withStructure = false }) {
  const gl = { ...DEFAULT_GLASS, ...glass }, gc = rgb(base), kc = rgb(card), adjustment = [];
  const gd = isDark(gc), kd = isDark(kc);
  const tint = over(kc, TINT, gc), atmos = mix(gc, kc, 0.07), glow = over(rgb(accent), 0.08, gc), chip = over(kc, 0.18, gc);   // Tiles: accent glow and soft chips   // atmos: lightest spot of the soft background gradient (Open style)   // Open style: 30% color as a very light tint under charts
  const g = { ...raw(gc, gd, kc, accent, false, [gc, kc]), ...(override.g || {}) };
  const gList = [rgb(g.base), rgb(g.panel), rgb(g.raised), tint, atmos, glow, chip];
  const log = []; adjust(g, gList, log, !!override.g?.edge);
  // withStructure: also check the page text on the soft color areas of the glass background (text outside the cards in the Glass style).
  // The surfaces depend on the text (third surface); therefore up to three rounds. Without the option the derivation stays unchanged.
  if (withStructure) {
    for (let n = 0; n < 3; n++) { const l = []; adjust(g, [...gList, ...structure(g).points.slice(1)], l, !!override.g?.edge); log.push(...l); if (!l.length) break; }
    gList.push(...structure(g).points.slice(1));
  }
  adjustment.push(...log.map((x) => "Background " + x));
  // Tiles style: border of the tiles in the 30% color; it is the only card boundary and needs 3:1 against the background (otherwise a stronger step of the same color)
  let border = kc; for (let p = 0; contrastA(border, gc) < 3.05 && p < 1; p = Math.round((p + 0.02) * 100) / 100) border = mix(kc, gd ? WHITE : BLACK, p + 0.02);
  if (contrastA(border, gc) < 3) adjustment.push("Border: 3:1 not reachable");
  if (hex(border) !== hex(kc)) adjustment.push(`Border ${hex(kc)} -> ${hex(border)}`);
  // Base set of the card (fully opaque: fallback without backdrop-filter, reduced transparency): text against card and 94% blend colors
  const k = { ...raw(kc, kd, gc, accent, true, [gc, kc]), ...(override.k || {}) };
  const e0 = { g, k }, msB = [...mixColors(e0, "card", gl.fallback), ...mixColors(e0, "dialog", gl.fallback), ...mixColors(e0, "menu", gl.fallback), rgb(k.base), rgb(k.panel), rgb(k.raised), rgb(k.overlay)];
  const l2 = []; adjust(k, msB, l2, !!override.k?.edge); adjustment.push(...l2.map((x) => "Card (opaque) " + x));
  const erg0 = { g, k }, bundles = {};
  const cardS = glassSet(erg0, "card", gl.panel, gl.panel, accent, gc, kc, kd);
  bundles.card = cardS;
  bundles.dialog = glassSet(erg0, "dialog", gl.overlay, cardS.alpha, accent, gc, kc, kd);
  bundles.menu = glassSet(erg0, "menu", gl.menu, cardS.alpha, accent, gc, kc, kd);
  const hell = (m) => m.slice().sort((x, y) => lumA(y) - lumA(x)), pf = (m) => { const h = hell(m); return [hex(h[0]), hex(h[h.length - 1])]; };
  const groups = {}, error = [...missing(k, msB).map(([n]) => "opaque: " + n), ...missing(g, gList).map(([n]) => "Background: " + n)];
  for (const [n, r] of Object.entries(bundles)) {
    groups[n] = { k: r.bundle, alpha: r.alpha, change: r.change, check: pf(r.ms), ms: r.ms };
    adjustment.push(...r.log.map((x) => `Glass ${n} ${x}`)); if (r.change) adjustment.push(`Glass ${n}: polarity switched (${kd ? "light" : "dark"} text of the card -> ${kd ? "dark" : "light"} text)`);
    if (r.open) error.push("Glass " + n + ": contrast open");
  }
  const checkB = pf(msB);
  return { g, k, groups, checkBase: checkB, tint: hex(tint), atmos: hex(atmos), glow: hex(glow), chip: hex(chip), border: hex(border), checkOpen: [hex(gc), hex(tint), hex(atmos)], checkTiles: [hex(gc), hex(glow), hex(chip)], cardRgb: kc, glass: { ...gl, panel: bundles.card.alpha, overlay: bundles.dialog.alpha, menu: bundles.menu.alpha, desiredPanel: gl.panel, desiredOverlay: gl.overlay, desiredMenu: gl.menu }, structure: structure(g), adjustment, error };
}

/** Variables of a set as a list [name without --, value] (color-scheme without prefix). */
export function variableSet(t) { return variableSetBase(t); }
function variableSetBase(t) {
  const hx = (h, al) => a(rgb(h), al);
  return [
    ["color-scheme", t.scheme],
    ["base", t.base], ["surface-panel", t.panel], ["surface-raised", t.raised], ["surface-overlay", t.overlay],
    ["surface-1", t.base], ["surface-2", t.panel], ["surface-3", t.raised],
    ["text-1", t.s1], ["text-2", t.s2], ["text-3", t.s3],
    ["edge-1", a(t.edge, 0.18)], ["edge-2", t.edge2],
    ["accent", t.accent], ["accent-hover", t.hover], ["accent-soft", hx(t.accent, 0.22)], ["accent-text", t.accentText],
    ["on-accent", t.onAccent], ["accent-edge", t.accentBorder], ["focus", t.focus],
    ["positive", t.ok], ["positive-soft", hx(t.ok, 0.16)], ["negative", t.err], ["negative-soft", hx(t.err, 0.16)],
    ["warning", t.warn], ["warning-soft", hx(t.warn, 0.16)], ["info", t.info], ["info-soft", hx(t.info, 0.16)],
    ["color-text-primary", t.s1], ["color-text-secondary", t.s2], ["color-accent-default", t.accent],
    ["color-profit", t.ok], ["color-loss", t.err],
    ["shadow-1", `0 1px 2px ${a(t.shadow, 0.12)}, 0 4px 12px ${a(t.shadow, 0.14)}`],
    ["shadow-2", `0 2px 4px ${a(t.shadow, 0.12)}, 0 10px 24px ${a(t.shadow, 0.2)}`],
    ["shadow-3", `0 4px 8px ${a(t.shadow, 0.14)}, 0 18px 40px ${a(t.shadow, 0.26)}`],
  ];
}
const rowText = (items) => items.map(([k, x]) => `  ${k === "color-scheme" ? k : "--" + k}: ${x};`).join("\n");
/** Menu buttons of the side menu (variant 1, 02.12.2026): button surface in the 60% color, text and icon in the accent color; the selected entry is inverted
 *  (surface accent, text 60% color). The accent is shifted only in lightness toward the pole of the button surface (hue stays) until it reaches 4.5:1 against the surface
 *  and its hover; for the selected entry the text (60% color) is shifted toward the pole of the accent surface. The values are absolute (no var reference)
 *  and therefore apply in every set (bar in the 30% color, glass). Returns: list [name without --, value] and the contrast values for checking. */
export function menuTokens(erg) {
  const fl = rgb(erg.g.base), acc = rgb(erg.g.accent);
  const move = (c0, surfaces, min = 4.5) => {
    const pole = surfaces.every((f) => isDark(f)) ? WHITE : BLACK; let p = 0, c = c0;
    while (!surfaces.every((f) => contrastA(c, f) >= min + 0.05) && p < 1) { p = Math.round((p + 0.01) * 100) / 100; c = mix(c0, pole, p); }
    return c;
  };
  // Hover of the button surface: tinted toward the accent (12%), not lighter or darker than needed
  const hov = mix(fl, acc, 0.12);
  const text = move(acc, [fl, hov]);
  // Selected: surface = accent (hover: 14% toward the text), text = 60% color, checked against both surfaces
  const gl = acc, gHov0 = mix(acc, isDark(acc) ? WHITE : BLACK, 0.14);
  const gText = move(fl, [gl, gHov0]);
  // Border of the selected button: if the accent surface does not stand out 3:1 from the bar (light bar, light accent), the text color of the surface draws a frame
  const edge = contrastA(gl, rgb(erg.k.panel)) >= 3.05 ? gl : gText;
  const items = [["menu-surface", hex(fl)], ["menu-surface-hover", hex(hov)], ["menu-text", hex(text)],
    ["menu-selected-surface", hex(gl)], ["menu-selected-surface-hover", hex(gHov0)], ["menu-selected-text", hex(gText)], ["menu-selected-edge", hex(edge)]];
  const k = { normal: contrastA(text, fl), hover: contrastA(text, hov), selected: contrastA(gText, gl), selectedHover: contrastA(gText, gHov0),
    surfaceToBar: contrastA(fl, rgb(erg.k.panel)), selectedToBar: contrastA(gl, rgb(erg.k.panel)), edgeToBar: contrastA(edge, rgb(erg.k.panel)) };
  return Object.assign(items, { contrasts: k });
}
/** Depth (finish, 02.12.2026, attribute data-finish = layers, material, instrument; recipes in style/depth-values.css): color values per theme, absolute (no var reference).
 *  depth-tone: shadow color from the theme (light background: the 30% color, dark: the 60% color near black), depth-strength: opacity factor (stronger when dark);
 *  depth-tone-k/-strength-k: the same for shadows on the 30% surface (bar).
 *  depth-light: lightest spot of the light from the top left (A); as strong as possible (at most 9% toward white) as long as every text on the page keeps its target.
 *  depth-plate: raised surface without a tile (A, chart in the Open style), lighter than the background, same check.
 *  depth-level: surface of the tiles in A (dark background: slightly lighter, otherwise the 60% color). depth-menu-top/-bottom: gradient of the menu buttons (B).
 *  depth-accent-top/-bottom: gradient on accent surfaces (B), both ends hold 4.5:1 with the text on the accent and that of the selected menu button.
 *  depth-border-g/-k: light edge (1 px on top) on the 60% and the 30% surface. depth-gloss: opacity of the gloss on glass (B), the text of each glass group keeps its target.
 *  Returns: list [name without --, value] with the check values in .contrasts (smallest value per check). */
export function depthTokens(erg) {
  const g = erg.g, gr = rgb(g.base), dark = isDark(gr), kc = erg.cardRgb ?? rgb(erg.k.panel);
  const tone = dark ? mix(gr, BLACK, 0.7) : (isDark(kc) ? kc : rgb(g.s1));
  const checkG = (fl) => checkList(g).every(([, fg, min]) => contrastA(rgb(fg), fl) >= min + 0.05);
  let pL = 0.09; while (pL > 0 && !checkG(mix(gr, WHITE, pL))) pL = Math.round((pL - 0.01) * 100) / 100;
  const light = mix(gr, WHITE, pL);
  // Plate (A, raised surface without a tile): lighter than the background as far as the page text allows (light at most 45%, dark 14% toward white)
  let pP = dark ? 0.14 : 0.45; while (pP > 0 && !checkG(mix(gr, WHITE, pP))) pP = Math.round((pP - 0.01) * 100) / 100;
  const plate = mix(gr, WHITE, pP);
  // Level (A, tiles on a dark background): lighter is higher, because shadows hardly carry there; light background: stays the 60% color (shadows carry)
  const level = dark ? mix(gr, WHITE, Math.min(pP, 0.06)) : gr;
  // Menu buttons (B): gradient of the button surface (60% color) slightly light to dark; both ends hold 4.5:1 with the menu text
  const mt = Object.fromEntries(menuTokens(erg)), mfl = rgb(mt["menu-surface"]), msch = rgb(mt["menu-text"]), mOk = (c) => contrastA(msch, c) >= 4.55;
  let pMo = 0.22; while (pMo > 0 && !mOk(mix(mfl, WHITE, pMo))) pMo = Math.round((pMo - 0.01) * 100) / 100;
  let pMu = 0.1; while (pMu > 0 && !mOk(mix(mfl, BLACK, pMu))) pMu = Math.round((pMu - 0.01) * 100) / 100;
  // Accent gradient: holds the text on the accent (buttons, switches) and the text of the selected menu button (menuTokens)
  const gText = rgb(Object.fromEntries(menuTokens(erg))["menu-selected-text"]);
  const acc = rgb(g.accent), on = rgb(g.onAccent), holds = (c) => contrastA(on, c) >= 4.55 && contrastA(gText, c) >= 4.55;
  let pO = 0.16; while (pO > 0 && !holds(mix(acc, WHITE, pO))) pO = Math.round((pO - 0.01) * 100) / 100;
  let pU = 0.12; while (pU > 0 && !holds(mix(acc, BLACK, pU))) pU = Math.round((pU - 0.01) * 100) / 100;
  const top = mix(acc, WHITE, pO), bottom = mix(acc, BLACK, pU);
  // Gloss on glass: white gradient over the worst-case blend color of each group; opacity as high as possible (at most 0.10)
  const glossOk = (al) => Object.values(erg.groups ?? {}).every((r) => checkList(r.k).every(([, fg, min]) => r.ms.every((m) => contrastA(rgb(fg), over(WHITE, al, m)) >= min + 0.05)));
  let gloss = 0.1; while (gloss > 0 && !glossOk(gloss)) gloss = Math.round((gloss - 0.01) * 100) / 100;
  const border = (c) => (isDark(c) ? a(WHITE, 0.14) : a(WHITE, 0.7));
  const minG = (fl) => Math.min(...checkList(g).map(([, fg, min]) => contrastA(rgb(fg), fl) / min * 4.5));
  // Shadow on the 30% surface (bar, glass): dark card -> its color toward black; light card -> dark background or the card toward black
  const kd = isDark(kc), tonK = kd ? mix(kc, BLACK, 0.6) : dark ? mix(gr, BLACK, 0.3) : mix(kc, BLACK, 0.55);
  const items = [["depth-tone", hex(tone)], ["depth-strength", dark ? "2.4" : "1"], ["depth-tone-k", hex(tonK)], ["depth-strength-k", kd ? "2.6" : "1.5"], ["depth-light", hex(light)], ["depth-plate", hex(plate)], ["depth-level", hex(level)],
    ["depth-menu-top", hex(mix(mfl, WHITE, pMo))], ["depth-menu-bottom", hex(mix(mfl, BLACK, pMu))],
    ["depth-accent-top", hex(top)], ["depth-accent-bottom", hex(bottom)], ["depth-border-g", border(gr)], ["depth-border-k", border(kc)], ["depth-gloss", String(gloss)]];
  const k = { light: pL, lightText: minG(light), plate: pP, plateText: minG(plate), layerText: minG(level),
    menuTop: contrastA(msch, mix(mfl, WHITE, pMo)), menuBottom: contrastA(msch, mix(mfl, BLACK, pMu)), accentTop: Math.min(contrastA(on, top), contrastA(gText, top)), accentBottom: Math.min(contrastA(on, bottom), contrastA(gText, bottom)), gloss };
  return Object.assign(items, { contrasts: k });
}
/** Elements of the card surface (30%); everything inside inherits the card's text, border and status colors */
export const CARDS = [".panel", ".sidebar", ".dialog", ".menu", ".notice"];  // = all glass groups
/** CSS of a theme: variables for page and background structure; base set of the cards (fully opaque); one own set per glass group only with backdrop-filter;
 *  with prefers-reduced-transparency the base set applies again. */
export function themeCss(id, erg, options = {}) {
  const GR = options.groups ?? GROUPS, bar = options.sidebar ?? [".sidebar"], plus = options.extras ?? (() => []);
  const table_rows = (items) => rowText(items), variableSet = (t) => [...variableSetBase(t), ...plus(t)], vor = (p) => bar.map((k) => `${p} ${k}`).join(", ");
  const w = `:root[data-theme="${id}"]`, ws = `${w}[data-style="glass"]`, gl = erg.glass, sel = (l) => l.map((k) => `${ws} ${k}`).join(", "), all = Object.values(GR).flat();
  const kc = erg.cardRgb, sch = (x1, x2, x3, x4, y1, y2) => [`0 1px 2px ${a(kc, x1)}, 0 4px 12px ${a(kc, x2)}`, `0 2px 4px ${a(kc, x3)}, 0 10px 24px ${a(kc, x4)}`, `0 4px 8px ${a(kc, y1)}, 0 18px 40px ${a(kc, y2)}`];
  const so = sch(0.05, 0.06, 0.06, 0.08, 0.08, 0.12);
  // Open style (default): shadow, tint and check surfaces in the 30% color; card surfaces are omitted (rules in the file below)
  const open = `${w}:not([data-style="glass"]):not([data-style="tiles"]) {\n  --shadow-1: ${so[0]};\n  --shadow-2: ${so[1]};\n  --shadow-3: ${so[2]};\n  --tint: ${a(kc, TINT)};\n  --atmos: radial-gradient(ellipse 70% 55% at 18% 0%, ${erg.atmos} 0%, transparent 70%);\n${erg.checkOpen.map((x, i) => `  --surface-check-${i + 1}: ${x};`).join("\n")}\n}\n${vor(`${w}:not([data-style="glass"]):not([data-style="tiles"])`)} {\n${table_rows(variableSet(erg.k))}\n  color: var(--text-1);\n}\n`;
  // Tile shadow: light and soft, tinted in the 30% color; on a dark background as a darker shadow so that it stays visible
  const sf = isDark(rgb(erg.g.base)) ? [0, 0, 0] : kc, sa = isDark(rgb(erg.g.base)) ? [0.4, 0.3] : [0.12, 0.08];
  const sk = [`0 2px 8px ${a(sf, sa[0])}, 0 1px 2px ${a(sf, sa[1])}`, `0 4px 14px ${a(sf, sa[0])}, 0 1px 3px ${a(sf, sa[1])}`, `0 8px 28px ${a(sf, sa[0] + 0.06)}, 0 2px 6px ${a(sf, sa[1])}`];
  const wk = `${w}[data-style="tiles"]`;
  // Tiles style: tiles in the 60% color with a fine border in the 30% color; sidebar fully in the 30% color (card set, fully opaque)
  const tiles = `${wk} {\n  --border: ${erg.border};\n  --shadow-1: ${sk[0]};\n  --shadow-2: ${sk[1]};\n  --shadow-3: ${sk[2]};\n  --chip: ${a(kc, 0.18)};\n  --glow: radial-gradient(ellipse 60% 45% at 85% 0%, ${a(rgb(erg.g.accent), 0.08)} 0%, transparent 70%);\n${erg.checkTiles.map((x, i) => `  --surface-check-${i + 1}: ${x};`).join("\n")}\n}\n${vor(wk)} {\n${table_rows(variableSet(erg.k))}\n  color: var(--text-1);\n}\n`;
  const page = `  --hg-structure: ${erg.structure.css};\n  --glass-blur: ${gl.blur}px;\n  --glass-sat: ${gl.sat};\n`;
  const rk = (t, panel, overlay, pf) => `  --glass-panel: ${a(rgb(t.panel), panel)};\n  --glass-overlay: ${a(rgb(t.overlay), overlay)};\n  --glass-edge: ${a(t.edge, 0.28)};\n  --glass-border: ${a(t.edge, 0.14)};\n${pf.map((m, i) => `  --surface-check-${i + 1}: ${m};`).join("\n")}\n`;
  const basis = `${ws} {\n${page}}\n${sel(all)} {\n${table_rows(variableSet(erg.k))}\n${rk(erg.k, gl.fallback, gl.fallback, erg.checkBase)}  color: var(--text-1);\n}\n`;
  // glassFromBase: glass surface in the card color (as checked in blendColors()) instead of in the blend color of the set; without the option the previous output stays
  const glassColor = (t) => (options.glassFromBase ? { ...t, panel: erg.k.panel, overlay: erg.k.overlay } : t);
  const groups = Object.entries(GR).map(([n, l]) => { const r = erg.groups[n], t = r.k; return `${sel(l)} {\n${table_rows(variableSet(t))}\n${rk(glassColor(t), n === "card" ? r.alpha : gl.fallback, n === "card" ? gl.fallback : r.alpha, r.check)}  color: var(--text-1);\n}\n`; }).join("");
  const reduced = `@media (prefers-reduced-transparency: reduce) {\n${sel(all)} {\n${table_rows(variableSet(erg.k))}\n${rk(erg.k, gl.fallback, gl.fallback, erg.checkBase)}  color: var(--text-1);\n}\n}\n`;
  // depth: true appends the depth color values (depthTokens) to the page block; without the option the output stays unchanged
  return `${w} {\n${table_rows(variableSet(erg.g))}\n${table_rows(menuTokens(erg))}\n${options.depth ? table_rows(depthTokens(erg)) + "\n" : ""}}\n${open}${tiles}${basis}@supports (backdrop-filter: blur(1px)) or (-webkit-backdrop-filter: blur(1px)) {\n${groups}}\n${reduced}`;
}
/** Browser: derive a custom theme (three colors) (style: "open" or "glass", optional), attach it as a style element and activate it. Returns the result with the check values. */
export function setCustomTheme(id, input, style, options = {}) {
  const erg = derive(input), elId = options.elementId ?? "metr-custom-theme";
  if (typeof document !== "undefined") {
    let el = document.getElementById(elId);
    if (!el) { el = document.createElement("style"); el.id = elId; document.head.appendChild(el); }
    el.textContent = themeCss(id, erg, options); document.documentElement.setAttribute("data-theme", id); if (style) document.documentElement.setAttribute("data-style", style);
  }
  return erg;
}
