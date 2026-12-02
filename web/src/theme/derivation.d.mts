export type Bundle = { scheme: "light" | "dark"; base: string; panel: string; raised: string; overlay: string; s1: string; s2: string; s3: string; edge: number[]; edge2: string;
  accent: string; hover: string; onAccent: string; accentText: string; focus: string; accentBorder: string; ok: string; warn: string; err: string; info: string; shadow: number[] };
export type Glass = { panel: number; overlay: number; menu: number; blur: number; sat: number; fallback: number };
export type Input = { base: string; card: string; accent: string; override?: { g?: Partial<Bundle>; k?: Partial<Bundle> }; glass?: Partial<Glass>; withStructure?: boolean };
export type Group = "card" | "dialog" | "menu";
export type GlassSet = { k: Bundle; alpha: number; change: boolean; check: string[]; ms: number[][] };
export type Derivation = { g: Bundle; k: Bundle; groups: Record<Group, GlassSet>; checkBase: string[]; glass: Glass & { desiredPanel: number; desiredOverlay: number; desiredMenu: number }; tint: string; glow: string; chip: string; border: string; checkTiles: string[]; atmos: string; checkOpen: string[]; cardRgb: number[]; structure: { points: number[][]; css: string }; adjustment: string[]; error: string[] };
export const GROUPS: Record<Group, string[]>;
export function derive(e: Input): Derivation;
/** Options for apps with their own class structure; without options GROUPS and ".sidebar" apply. */
export type CssOptions = { groups?: Record<Group, string[]>; sidebar?: string[]; extras?: (t: Bundle) => [string, string][]; elementId?: string; glassFromBase?: boolean; depth?: boolean };
export function themeCss(id: string, erg: Derivation, options?: CssOptions): string;
export function variableSet(t: Bundle): [string, string][];
export function setCustomTheme(id: string, e: Input, style?: "open" | "glass" | "tiles", options?: CssOptions): Derivation;
export function mixColors(erg: Pick<Derivation, "g" | "k">, group: Group, al: number, alCard?: number): number[][];
export const TINT: number;
export const CARDS: string[];
export function contrastHex(a: string, b: string): number;
export const WHITE: number[];
export const BLACK: number[];
export function rgb(h: string): number[];
export function hex(c: number[]): string;
export function mix(x: number[], y: number[], p: number): number[];
export function lumA(c: number[]): number;
export function contrastA(x: number[], y: number[]): number;
export function isDark(c: number[]): boolean;
export type MenuContrasts = { normal: number; hover: number; selected: number; selectedHover: number; surfaceToBar: number; selectedToBar: number; edgeToBar: number };
/** Tokens of the menu buttons (side menu): [name without --, value] plus contrast values. */
export function menuTokens(erg: Pick<Derivation, "g" | "k">): [string, string][] & { contrasts: MenuContrasts };
export type DepthContrasts = { light: number; lightText: number; plate: number; plateText: number; layerText: number; menuTop: number; menuBottom: number; accentTop: number; accentBottom: number; gloss: number };
/** Color values of depth (attribute data-finish, recipes in style/depth-values.css): [name without --, value] plus check values. */
export function depthTokens(erg: Derivation): [string, string][] & { contrasts: DepthContrasts };
