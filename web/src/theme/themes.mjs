// Fixed themes of the design system: three base colors each following 60-30-10 (background, cards and bars, accent) and the desired glass values.
// Everything else (text, border, status and glass colors, contrast check) is derived from these by derivation.mjs. Shared source for all apps.
// Base colors exactly per the original color cards (source: social media post): accents original HEX, background and card measured from the example images (approx.).
// Chocolate: own choice (Dark Chocolate, Oat Milk, Fresh Mint). Order of the keys = order in the generated CSS.
export const THEMES = {
  tahini:    { name: "Tahini Cream", cardName: "Thunder Navy", accentName: "Tangerine Blitz", base: "#DBD3BC", card: "#1D2137", accent: "#FF6216", source: ["measured", "measured", "Original-HEX"] },
  anthrazit: { name: "Anthracite Grey", cardName: "Oyster Suede", accentName: "Polar Cyan", base: "#232528", card: "#C9C0B0", accent: "#00E2F2", source: ["measured", "measured (range #B3ADA1 to #D1C7B8)", "Original-HEX"] },
  pomelo:    { name: "Pomelo Pink", cardName: "Spruce Night", accentName: "Canary Volt", base: "#DD8EA3", card: "#223532", accent: "#FFE01A", source: ["measured", "measured", "Original-HEX"] },
  cherry:    { name: "Jet Black", cardName: "Smoke Grey", accentName: "Cherry Red", base: "#0B0B0C", card: "#8A8D93", accent: "#C8102E", source: ["Original-HEX", "Original-HEX", "Original-HEX"] },
  ivory:     { name: "Warm Ivory", cardName: "Deep Teal", accentName: "Coral Orange", base: "#F3ECE9", card: "#234E4B", accent: "#EC6745", source: ["Original-HEX", "Original-HEX", "Original-HEX"] },
  chocolate: { name: "Dark Chocolate", cardName: "Oat Milk", accentName: "Fresh Mint", base: "#3B2A22", card: "#E8DCC8", accent: "#7FE3C2", source: ["own choice", "own choice", "own choice"] },
};
// Glass per theme: desired opacity (the derivation raises it until every text color passes against the worst-case blend color), blur in px, saturation.
export const GLASS = {
  tahini:    { panel: 0.75, overlay: 0.85, menu: 0.85, blur: 16, sat: 1.3 },
  anthrazit: { panel: 0.75, overlay: 0.85, menu: 0.85, blur: 20, sat: 1.4 },
  pomelo:    { panel: 0.75, overlay: 0.85, menu: 0.85, blur: 18, sat: 1.35 },
  cherry:    { panel: 0.75, overlay: 0.85, menu: 0.85, blur: 20, sat: 1.3 },
  ivory:     { panel: 0.75, overlay: 0.85, menu: 0.85, blur: 18, sat: 1.3 },
  chocolate: { panel: 0.72, overlay: 0.84, menu: 0.84, blur: 20, sat: 1.4 },
};
/** Opacity of the glass surfaces without backdrop-filter and with reduced transparency */
export const FALLBACK = 0.94;
/** Display order in the picker (light and dark alternating) */
export const ORDER = ["tahini", "anthrazit", "pomelo", "chocolate", "cherry", "ivory"];
export const STANDARD_THEME = "tahini";
/** Styles: Open (default, no card surfaces), Glass (transparent cards over a soft background), Tiles (tiles in the background color with a fine border) */
export const STYLES = [
  { id: "open", name: "Open" },
  { id: "glass", name: "Glass" },
  { id: "tiles", name: "Tiles" },
];
export const DEFAULT_STYLE = "open";
/** Input for derive() of a fixed theme */
export const inputFixed = (id) => { const b = THEMES[id]; return { base: b.base, card: b.card, accent: b.accent, glass: { ...GLASS[id], fallback: FALLBACK } }; };
