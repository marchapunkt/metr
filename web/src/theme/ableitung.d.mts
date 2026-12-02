export type Satz = { scheme: "light" | "dark"; grund: string; panel: string; erhoben: string; overlay: string; s1: string; s2: string; s3: string; rand: number[]; rand2: string;
  akzent: string; hover: string; aufAkzent: string; akzentSchrift: string; fokus: string; akzentRand: string; ok: string; warn: string; err: string; info: string; schatten: number[] };
export type Glas = { panel: number; overlay: number; menue: number; blur: number; sat: number; fallback: number };
export type Eingabe = { grund: string; karte: string; akzent: string; ueberschreibe?: { g?: Partial<Satz>; k?: Partial<Satz> }; glas?: Partial<Glas>; mitStruktur?: boolean };
export type Gruppe = "karte" | "dialog" | "menue";
export type GlasSatz = { k: Satz; alpha: number; wechsel: boolean; pruef: string[]; ms: number[][] };
export type Ableitung = { g: Satz; k: Satz; gruppen: Record<Gruppe, GlasSatz>; pruefBasis: string[]; glas: Glas & { wunschPanel: number; wunschOverlay: number; wunschMenue: number }; toenung: string; glow: string; chip: string; kante: string; pruefKacheln: string[]; atmos: string; pruefOffen: string[]; karteRgb: number[]; struktur: { punkte: number[][]; css: string }; anpassung: string[]; fehler: string[] };
export const GRUPPEN: Record<Gruppe, string[]>;
export function ableite(e: Eingabe): Ableitung;
/** Optionen für Apps mit eigener Klassenstruktur; ohne Optionen gelten GRUPPEN und ".seitenleiste". */
export type CssOptionen = { gruppen?: Record<Gruppe, string[]>; seitenleiste?: string[]; zusatz?: (t: Satz) => [string, string][]; elementId?: string; glasAusBasis?: boolean; tiefe?: boolean };
export function themeCss(id: string, erg: Ableitung, optionen?: CssOptionen): string;
export function variablenSet(t: Satz): [string, string][];
export function setzeEigenesTheme(id: string, e: Eingabe, stil?: "offen" | "glas" | "kacheln", optionen?: CssOptionen): Ableitung;
export function mischfarben(erg: Pick<Ableitung, "g" | "k">, gruppe: Gruppe, al: number, alKarte?: number): number[][];
export const TOENUNG: number;
export const KARTEN: string[];
export function kontrastHex(a: string, b: string): number;
export const WEISS: number[];
export const SCHWARZ: number[];
export function rgb(h: string): number[];
export function hex(c: number[]): string;
export function misch(x: number[], y: number[], p: number): number[];
export function lumA(c: number[]): number;
export function kontrastA(x: number[], y: number[]): number;
export function istDunkel(c: number[]): boolean;
export type MenueKontraste = { normal: number; hover: number; gewaehlt: number; gewaehltHover: number; flaecheZuLeiste: number; gewaehltZuLeiste: number; randZuLeiste: number };
/** Tokens der Menüknöpfe (Seitenmenü): [Name ohne --, Wert] plus Kontrastwerte. */
export function menueTokens(erg: Pick<Ableitung, "g" | "k">): [string, string][] & { kontraste: MenueKontraste };
export type TiefeKontraste = { licht: number; lichtSchrift: number; platte: number; platteSchrift: number; ebeneSchrift: number; menueOben: number; menueUnten: number; akzentOben: number; akzentUnten: number; glanz: number };
/** Farbwerte der Tiefe (Attribut data-wirkung, Rezepte in stil/tiefe.css): [Name ohne --, Wert] plus Prüfwerte. */
export function tiefeTokens(erg: Ableitung): [string, string][] & { kontraste: TiefeKontraste };
