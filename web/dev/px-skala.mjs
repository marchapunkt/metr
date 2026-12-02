// Grundskala der Gestaltung; bei Änderungen dort nachziehen.
// Vite-Plugin: übersetzt im Quell-CSS jede Pixelangabe > 2 px in calc(N * var(--px)).
// --px = 1px * Grundskala (src/theme/skala.css). Ausgenommen: Medien-/Container-Bedingungen, Kommentare, Zeichenketten, url(), 0-2 px (Haarlinien).
// Untergrenzen: `max(Npx, …)` bleibt wörtlich (feste Untergrenze, z. B. Kartenabstand 12 px laut Slop-Liste S20).
// Kein CSS-zoom: Fokus, Scrollen und Messwerte bleiben unverändert.
export function pxZuSkala(css) {
  const sperr = [];
  for (const re of [/\/\*[\s\S]*?\*\//g, /"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'/g, /url\([^)]*\)/g, /@(?:media|container|supports)\b[^{;]*/g, /--(?:px|skala)\s*:[^;}]*/g]) {
    for (const m of css.matchAll(re)) sperr.push([m.index, m.index + m[0].length]);
  }
  return css.replace(/(?<![\w.-])(?<!max\()(-?)(\d*\.?\d+)px\b/g, (voll, minus, zahl, pos) => {
    const n = Number(zahl);
    if (n <= 2 || sperr.some(([a, b]) => pos >= a && pos < b)) return voll;
    const wert = `calc(${minus}${zahl} * var(--px))`;
    // Schriftgrößen: Untergrenze 12 px (lesbar auch bei 75 %), nur an der Größenstelle (nicht Zeilenhöhe hinter "/")
    const kopf = css.slice(Math.max(css.lastIndexOf(";", pos), css.lastIndexOf("{", pos), css.lastIndexOf("}", pos)) + 1, pos);
    if (/^\s*(?:font-size|font|--font-groesse-[\w-]+|--text-[a-z0-9]+)\s*:[^/]*$/.test(kopf) && !/\/\s*$/.test(kopf)) return `max(12px, ${wert})`;
    // Slop-Liste S20 (Innenabstand Karten >= 16 px, Kartenabstand >= 12 px): padding ab 16 px, gap ab 12 px und die Abstands-Tokens space-3/4/5 fallen nicht darunter.
    const eig = /([\w-]+)\s*:[^:;{}]*$/.exec(kopf)?.[1] ?? "";
    // Schatten, Leuchten, Glas-Unschärfe: Weichzeichnung bleibt in Pixeln wie entworfen (Slop-Liste S09: Blur >= 8 px).
    if (/shadow|schatten|lichtrand|glanz|leuchten|unschaerfe|blur/.test(eig)) return voll;
    // Radien (S01: Karten >= 16 px): 16 bis 21 px fallen nicht darunter.
    if (!minus && /^(border(-[a-z]+)*-radius|--radius-[\w-]+)$/.test(eig) && n >= 16 && n <= 21) return `max(16px, ${wert})`;
    if (!minus && ((/^padding(-[a-z]+)*$/.test(eig) && n >= 16 && n <= 21) || (/^--space-\d+$/.test(eig) && n >= 16 && n <= 21))) return `max(16px, ${wert})`;
    if (!minus && ((/^(gap|row-gap|column-gap)$/.test(eig) && n >= 12 && n <= 15) || (/^--space-\d+$/.test(eig) && n >= 12 && n <= 15))) return `max(12px, ${wert})`;
    return wert;
  });
}
export default function pxSkala() {
  return { name: "px-skala", enforce: "pre", transform(code, id) { return /\.css($|\?)/.test(id) && !id.includes("node_modules") ? { code: pxZuSkala(code), map: null } : null; } };
}
