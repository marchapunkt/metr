import { useSyncExternalStore } from "react";
import { derive, setCustomTheme, themeCss, type Input } from "./theme/derivation.mjs";

export const THEMES = ["tahini", "anthrazit", "pomelo", "chocolate", "cherry", "ivory"] as const;
export type FixedTheme = (typeof THEMES)[number];
/** Id of a built-in theme or a custom one (custom-…, from the theme designer) */
export type ThemeId = string;
export const STANDARD_THEME: FixedTheme = "tahini";
export const KEY = "metr.theme";   // the same string is in the script in index.html (theme before the first render)
export const CSS_KEY = "metr.custom.css";   // CSS of the selected custom theme for the script in index.html (no flicker)
export const PREVIEW_ID = "custom-preview";   // live preview in the designer, never saved

export const STYLES = ["open", "glass", "tiles"] as const;   // open: no card surfaces (default); glass: transparent cards over the background; tiles: tiles in the background color with a fine border
export type StyleId = (typeof STYLES)[number];
export const DEFAULT_STYLE: StyleId = "open";
export const STYLE_KEY = "metr.style";   // the same string is in the script in index.html
const styleValid = (t: unknown): t is StyleId => typeof t === "string" && (STYLES as readonly string[]).includes(t);
/** Finish: light, depth and character on top of theme and style (attribute data-finish; values in the design system style/depth.css, rules in depth.css).
 *  flat = no addition (look before 02.12.2026). Installation default: measuring instrument (instrument). Same list in app/api/system.py (FINISHES). */
export const FINISHES = ["flat", "layers", "material", "instrument"] as const;
export type FinishId = (typeof FINISHES)[number];
export const DEFAULT_FINISH: FinishId = "instrument";
export const FINISH_KEY = "metr.finish";   // the same string is in the script in index.html
export const finishValid = (t: unknown): t is FinishId => typeof t === "string" && (FINISHES as readonly string[]).includes(t);

/** Custom theme: three colors by 60-30-10 (background, foreground, accent), saved on the server. */
export interface CustomTheme { id: string; name: string; base: string; card: string; accent: string }
export const isFixed = (t: unknown): t is FixedTheme => typeof t === "string" && (THEMES as readonly string[]).includes(t);

// Custom themes: first from the JSON the server embeds in index.html, then from /api/darstellung
let customThemes: CustomTheme[] = (() => {
  try { const el = document.getElementById("metr-custom-themes"); return el ? (JSON.parse(el.textContent || "[]") as CustomTheme[]) : []; } catch { return []; }
})();
let previewState = 0;   // counts every preview change so charts redraw
const valid = (t: unknown): t is ThemeId => isFixed(t) || (typeof t === "string" && customThemes.some((e) => e.id === t));
const listeners = new Set<() => void>();

const report = () => listeners.forEach((h) => h());
const subscription = (h: () => void) => { listeners.add(h); return () => { listeners.delete(h); }; };

export const getCustomThemes = (): CustomTheme[] => customThemes;
export const customTheme = (id: string): CustomTheme | undefined => customThemes.find((e) => e.id === id);
const input = (e: Pick<CustomTheme, "base" | "card" | "accent">): Input => ({ base: e.base, card: e.card, accent: e.accent });
/** CSS of a custom theme (derived in the browser; same result as the server embeds). */
export const customCss = (id: string, e: Pick<CustomTheme, "base" | "card" | "accent">): string => themeCss(id, derive(input(e)), { glassFromBase: true, depth: true });

function setCssActive(id: string | null): void {
  let el = document.getElementById("metr-custom-active");
  const t = id ? customTheme(id) : undefined;
  if (!t) { el?.remove(); return; }
  if (!el) { el = document.createElement("style"); el.id = "metr-custom-active"; document.head.appendChild(el); }
  el.textContent = customCss(t.id, t);
}
function rememberCss(id: string): void {
  try {
    const t = customTheme(id);
    if (t) localStorage.setItem(CSS_KEY, customCss(t.id, t)); else localStorage.removeItem(CSS_KEY);
  } catch { /* storage blocked */ }
}

export function currentTheme(): ThemeId {
  const t = document.documentElement.getAttribute("data-theme");
  return t === PREVIEW_ID || valid(t) ? (t as string) : STANDARD_THEME;
}
/** Installation default: the server writes it into the <html> tag when serving index.html (data-theme-default). */
export function installationsStandard(): ThemeId {
  const t = document.documentElement.getAttribute("data-theme-default");
  return valid(t) ? t : STANDARD_THEME;
}
export function currentStyle(): StyleId {
  const t = document.documentElement.getAttribute("data-style");
  return styleValid(t) ? t : DEFAULT_STYLE;
}
export function installationStyle(): StyleId {
  const t = document.documentElement.getAttribute("data-style-default");
  return styleValid(t) ? t : DEFAULT_STYLE;
}
export function browserStyle(): StyleId | null {
  try { const t = localStorage.getItem(STYLE_KEY); return styleValid(t) ? t : null; } catch { return null; }
}
export function setStyle(s: StyleId): void {
  document.documentElement.setAttribute("data-style", s);
  try { localStorage.setItem(STYLE_KEY, s); } catch { /* storage blocked */ }
  report();
}
export function setInstallationStyle(s: unknown): void {
  if (!styleValid(s)) return;
  document.documentElement.setAttribute("data-style-default", s);
  if (!browserStyle()) document.documentElement.setAttribute("data-style", s);
  report();
}
export function currentFinish(): FinishId {
  const t = document.documentElement.getAttribute("data-finish");
  return finishValid(t) ? t : DEFAULT_FINISH;
}
export function installationFinish(): FinishId {
  const t = document.documentElement.getAttribute("data-finish-default");
  return finishValid(t) ? t : DEFAULT_FINISH;
}
export function browserFinish(): FinishId | null {
  try { const t = localStorage.getItem(FINISH_KEY); return finishValid(t) ? t : null; } catch { return null; }
}
export function setFinish(w: FinishId): void {
  if (!finishValid(w)) return;
  document.documentElement.setAttribute("data-finish", w);
  try { localStorage.setItem(FINISH_KEY, w); } catch { /* storage blocked */ }
  report();
}
export function setInstallationFinish(w: unknown): void {
  if (!finishValid(w)) return;
  document.documentElement.setAttribute("data-finish-default", w);
  if (!browserFinish()) document.documentElement.setAttribute("data-finish", w);
  report();
}
/** This browser's own choice or null; it takes precedence over the installation default. */
export function browserChoice(): ThemeId | null {
  try { const t = localStorage.getItem(KEY); return valid(t) ? t : null; } catch { return null; }
}
/** Show a theme (without saving): for custom themes, derive the CSS and attach it. */
function show(t: ThemeId): void {
  setCssActive(isFixed(t) ? null : t);
  document.documentElement.setAttribute("data-theme", t);
}
export function setTheme(t: ThemeId): void {
  if (!valid(t)) return;
  show(t);
  try { localStorage.setItem(KEY, t); } catch { /* storage blocked: choice applies only until reload */ }
  if (!isFixed(t)) rememberCss(t);
  report();
}
/** Theme by browser choice or installation default (after the preview in the designer or after deleting). */
export function themeRestore(): void {
  document.getElementById("metr-custom-theme")?.remove();
  show(browserChoice() ?? installationsStandard());
  report();
}
/** Remove the own choice: from now on the installation default applies. */
export function browserChoiceDelete(): void {
  try { localStorage.removeItem(KEY); localStorage.removeItem(STYLE_KEY); localStorage.removeItem(FINISH_KEY); localStorage.removeItem(CSS_KEY); } catch { /* nothing stored */ }
  show(installationsStandard());
  document.documentElement.setAttribute("data-style", installationStyle());
  document.documentElement.setAttribute("data-finish", installationFinish());
  report();
}
/** New installation default (after saving or from /api/info); without an own choice the theme follows. */
export function setInstallationDefault(t: unknown): void {
  if (!valid(t)) return;
  document.documentElement.setAttribute("data-theme-default", t);
  if (!browserChoice() && currentTheme() !== PREVIEW_ID) show(t);
  report();
}
/** Take over the list of custom themes from the server. A deleted, selected theme falls back to the default. */
export function setCustom(items: CustomTheme[]): void {
  customThemes = items;
  document.documentElement.setAttribute("data-themes-custom", items.map((e) => e.id).join(" "));
  try { const w = localStorage.getItem(KEY); if (w && !isFixed(w) && !valid(w)) { localStorage.removeItem(KEY); localStorage.removeItem(CSS_KEY); } } catch { /* ok */ }
  const defaults = document.documentElement.getAttribute("data-theme-default");
  if (defaults && !valid(defaults)) document.documentElement.setAttribute("data-theme-default", STANDARD_THEME);
  const current = document.documentElement.getAttribute("data-theme");
  if (current !== PREVIEW_ID) { const t = browserChoice() ?? installationsStandard(); show(t); if (!isFixed(t) && browserChoice() === t) rememberCss(t); }
  report();
}
/** App start: derive a selected custom theme fresh (the cached CSS may come from an older derivation). */
export function startCustomTheme(): void {
  const t = currentTheme();
  if (!isFixed(t) && t !== PREVIEW_ID) { show(t); if (browserChoice() === t) rememberCss(t); }
}
/** Live preview in the designer: sets the colors at once on the whole UI without saving the choice. */
export function showPreview(e: Pick<CustomTheme, "base" | "card" | "accent">) {
  const erg = setCustomTheme(PREVIEW_ID, input(e), undefined, { glassFromBase: true, depth: true });
  previewState++;
  report();
  return erg;
}
/** Theme and style as a React value (string "theme|style|n"); charts read colors while rendering and need the change as a trigger. */
export function useTheme(): string {
  return useSyncExternalStore(subscription, () => `${currentTheme()}|${currentStyle()}|${currentTheme() === PREVIEW_ID ? previewState : 0}`);
}
/** Theme, installation default and own choice together (for the Appearance page). */
export function useAppearance(): { active: ThemeId; defaultValue: ThemeId; custom: ThemeId | null; style: StyleId; defaultStyle: StyleId; styleCustom: StyleId | null;
  finish: FinishId; defaultFinish: FinishId; finishCustom: FinishId | null; customThemes: CustomTheme[] } {
  const k = useSyncExternalStore(subscription, () => `${currentTheme()}|${installationsStandard()}|${browserChoice() ?? ""}|${currentStyle()}|${installationStyle()}|${browserStyle() ?? ""}|${currentFinish()}|${installationFinish()}|${browserFinish() ?? ""}`);
  const items = useSyncExternalStore(subscription, () => customThemes);
  const [active, defaultValue, custom, style, defaultStyle, styleCustom, finish, defaultFinish, finishCustom] = k.split("|");
  return { active, defaultValue, custom: custom || null, style: style as StyleId, defaultStyle: defaultStyle as StyleId, styleCustom: (styleCustom || null) as StyleId | null,
    finish: finish as FinishId, defaultFinish: defaultFinish as FinishId, finishCustom: (finishCustom || null) as FinishId | null, customThemes: items };
}
