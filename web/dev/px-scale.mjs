// Base scale of the design; apply changes there too.
// Vite plugin: translates every pixel value > 2 px in the source CSS to calc(N * var(--px)).
// --px = 1px * base scale (src/theme/scale.css). Excluded: media/container conditions, comments, strings, url(), 0-2 px (hairlines).
// Lower bounds: `max(Npx, …)` stays literal (fixed lower bound, e.g. card gap 12 px per slop list S20).
// No CSS zoom: focus, scrolling and measured values stay unchanged.
export function pxToScale(css) {
  const blocked = [];
  for (const re of [/\/\*[\s\S]*?\*\//g, /"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'/g, /url\([^)]*\)/g, /@(?:media|container|supports)\b[^{;]*/g, /--(?:px|scale)\s*:[^;}]*/g]) {
    for (const m of css.matchAll(re)) blocked.push([m.index, m.index + m[0].length]);
  }
  return css.replace(/(?<![\w.-])(?<!max\()(-?)(\d*\.?\d+)px\b/g, (full, minus, number, pos) => {
    const n = Number(number);
    if (n <= 2 || blocked.some(([a, b]) => pos >= a && pos < b)) return full;
    const value = `calc(${minus}${number} * var(--px))`;
    // Font sizes: lower bound 12 px (readable even at 75 %), only at the size position (not line height after "/")
    const header = css.slice(Math.max(css.lastIndexOf(";", pos), css.lastIndexOf("{", pos), css.lastIndexOf("}", pos)) + 1, pos);
    if (/^\s*(?:font-size|font|--font-size-[\w-]+|--text-[a-z0-9]+)\s*:[^/]*$/.test(header) && !/\/\s*$/.test(header)) return `max(12px, ${value})`;
    // Slop list S20 (card padding >= 16 px, card gap >= 12 px): padding from 16 px, gap from 12 px and the spacing tokens space-3/4/5 do not fall below that.
    const prop = /([\w-]+)\s*:[^:;{}]*$/.exec(header)?.[1] ?? "";
    // Shadows, glows, glass blur: blur stays in pixels as designed (slop list S09: blur >= 8 px).
    if (/shadow|schatten|lichtrand|glanz|leuchten|unschaerfe|blur/.test(prop)) return full;
    // Radii (S01: cards >= 16 px): 16 to 21 px do not fall below that.
    if (!minus && /^(border(-[a-z]+)*-radius|--radius-[\w-]+)$/.test(prop) && n >= 16 && n <= 21) return `max(16px, ${value})`;
    if (!minus && ((/^padding(-[a-z]+)*$/.test(prop) && n >= 16 && n <= 21) || (/^--space-\d+$/.test(prop) && n >= 16 && n <= 21))) return `max(16px, ${value})`;
    if (!minus && ((/^(gap|row-gap|column-gap)$/.test(prop) && n >= 12 && n <= 15) || (/^--space-\d+$/.test(prop) && n >= 12 && n <= 15))) return `max(12px, ${value})`;
    return value;
  });
}
export default function pxScale() {
  return { name: "px-scale", enforce: "pre", transform(code, id) { return /\.css($|\?)/.test(id) && !id.includes("node_modules") ? { code: pxToScale(code), map: null } : null; } };
}
