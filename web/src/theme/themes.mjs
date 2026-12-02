// Feste Themes des Designsystems: je drei Grundfarben nach 60-30-10 (Hintergrund, Karten und Leisten, Akzent) und die Glas-Wunschwerte.
// Alles Übrige (Schrift-, Rand-, Status-, Glasfarben, Kontrastprüfung) leitet ableitung.mjs daraus ab. Gemeinsame Quelle für alle Apps.
// Grundfarben je Theme fest gewählt (Akzente exakt, Hintergrund und Karte gemessen).
// Chocolate: eigene Wahl (Dark Chocolate, Oat Milk, Fresh Mint). Reihenfolge der Schlüssel = Reihenfolge im erzeugten CSS.
export const THEMES = {
  tahini:    { name: "Tahini Cream", karteName: "Thunder Navy", akzentName: "Tangerine Blitz", grund: "#DBD3BC", karte: "#1D2137", akzent: "#FF6216", quelle: ["gemessen", "gemessen", "Original-HEX"] },
  anthrazit: { name: "Anthracite Grey", karteName: "Oyster Suede", akzentName: "Polar Cyan", grund: "#232528", karte: "#C9C0B0", akzent: "#00E2F2", quelle: ["gemessen", "gemessen (Spanne #B3ADA1 bis #D1C7B8)", "Original-HEX"] },
  pomelo:    { name: "Pomelo Pink", karteName: "Spruce Night", akzentName: "Canary Volt", grund: "#DD8EA3", karte: "#223532", akzent: "#FFE01A", quelle: ["gemessen", "gemessen", "Original-HEX"] },
  cherry:    { name: "Jet Black", karteName: "Smoke Grey", akzentName: "Cherry Red", grund: "#0B0B0C", karte: "#8A8D93", akzent: "#C8102E", quelle: ["Original-HEX", "Original-HEX", "Original-HEX"] },
  ivory:     { name: "Warm Ivory", karteName: "Deep Teal", akzentName: "Coral Orange", grund: "#F3ECE9", karte: "#234E4B", akzent: "#EC6745", quelle: ["Original-HEX", "Original-HEX", "Original-HEX"] },
  chocolate: { name: "Dark Chocolate", karteName: "Oat Milk", akzentName: "Fresh Mint", grund: "#3B2A22", karte: "#E8DCC8", akzent: "#7FE3C2", quelle: ["eigene Wahl", "eigene Wahl", "eigene Wahl"] },
};
// Glas je Theme: Wunsch-Deckkraft (die Ableitung erhöht sie, bis jede Textfarbe gegen die ungünstigste Mischfarbe besteht), blur in px, Sättigung.
export const GLAS = {
  tahini:    { panel: 0.75, overlay: 0.85, menue: 0.85, blur: 16, sat: 1.3 },
  anthrazit: { panel: 0.75, overlay: 0.85, menue: 0.85, blur: 20, sat: 1.4 },
  pomelo:    { panel: 0.75, overlay: 0.85, menue: 0.85, blur: 18, sat: 1.35 },
  cherry:    { panel: 0.75, overlay: 0.85, menue: 0.85, blur: 20, sat: 1.3 },
  ivory:     { panel: 0.75, overlay: 0.85, menue: 0.85, blur: 18, sat: 1.3 },
  chocolate: { panel: 0.72, overlay: 0.84, menue: 0.84, blur: 20, sat: 1.4 },
};
/** Deckkraft der Glasflächen ohne backdrop-filter und bei reduzierter Transparenz */
export const FALLBACK = 0.94;
/** Anzeigereihenfolge in der Auswahl (hell, dunkel im Wechsel) */
export const REIHENFOLGE = ["tahini", "anthrazit", "pomelo", "chocolate", "cherry", "ivory"];
export const STANDARD_THEME = "tahini";
/** Stile: Offen (Standard, keine Kartenflächen), Glas (transparente Karten über weichem Hintergrund), Kacheln (Kacheln in der Hintergrundfarbe mit feinem Rand) */
export const STILE = [
  { id: "offen", name: "Offen" },
  { id: "glas", name: "Glas" },
  { id: "kacheln", name: "Kacheln" },
];
export const STANDARD_STIL = "offen";
/** Eingabe für ableite() eines festen Themes */
export const eingabeFest = (id) => { const b = THEMES[id]; return { grund: b.grund, karte: b.karte, akzent: b.akzent, glas: { ...GLAS[id], fallback: FALLBACK } }; };
