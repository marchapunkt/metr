// Product name, language and visible UI texts in one place.
// The texts themselves live per language in i18n/de.ts and i18n/en.ts (same keys, the type enforces completeness).
// Backend counterpart: app/i18n.py, in the package: package/product.env. Terms: glossar.md in the project folder.
//
// Language: this browser's own choice (Settings › Appearance) before the installation default (METR_LANGUAGE in .env, delivered as
// data-language-default in the <html> tag and in /api/info) before the browser language; otherwise English. Switching without reload:
// T and I18N are live bindings (export let), useLanguage() triggers the re-render.
import { useSyncExternalStore } from "react";
import { T_DE, I18N_DE, type I18n, type I18nUi } from "./i18n/de";
import { T_EN, I18N_EN } from "./i18n/en";

export const PRODUCT = { name: "metr", display: "METR", lang: "Measurement, Evaluation, Tracking & Recording", logo: "M" } as const;

export type Language = "de" | "en";
export const LANGUAGES: readonly Language[] = ["de", "en"];
const WORDS: Record<Language, { t: I18n; ui: I18nUi; locale: string }> = {
  de: { t: T_DE, ui: I18N_DE, locale: "de-DE" },
  en: { t: T_EN, ui: I18N_EN, locale: "en-US" },
};
export const LANGUAGE_KEY = "metr.language";   // this browser's own choice (localStorage)

const valid = (s: unknown): s is Language => s === "de" || s === "en";
const fromTag = (tag: string | null | undefined): Language | null => { const s = (tag ?? "").trim().toLowerCase().slice(0, 2); return valid(s) ? s : null; };

let installation: Language | null = typeof document !== "undefined" ? fromTag(document.documentElement.getAttribute("data-language-default")) : null;
const browserChoice = (): Language | null => { try { return fromTag(localStorage.getItem(LANGUAGE_KEY)); } catch { return null; } };
/** First supported language of the browser, otherwise English. */
export const browserLanguage = (): Language => {
  const items = typeof navigator !== "undefined" ? (navigator.languages?.length ? navigator.languages : [navigator.language]) : [];
  for (const l of items) { const s = fromTag(l); if (s) return s; }
  return "en";
};
/** Default without own choice: installation, otherwise browser language. */
export const defaultLanguage = (): Language => installation ?? browserLanguage();
// Without localStorage (private window) a choice is kept in memory until reload
let transient: Language | null = null;
const effective = (): Language => browserChoice() ?? transient ?? defaultLanguage();

let current: Language = effective();
export let T: I18n = WORDS[current].t;
export let I18N: I18nUi = WORDS[current].ui;
const listeners = new Set<() => void>();

function apply() {
  const s = effective();
  if (typeof document !== "undefined") document.documentElement.lang = s;
  if (s === current) return;
  current = s; T = WORDS[s].t; I18N = WORDS[s].ui;
  for (const f of listeners) f();
}
apply();

export const language = (): Language => current;
/** Locale for Intl (de-DE or en-US). */
export const locale = (): string => WORDS[current].locale;
/** This browser's own choice or null (= like the installation). */
export const customLanguage = (): Language | null => browserChoice() ?? transient;
export const installationLanguage = (): Language | null => installation;
/** Set the own choice (null = like the installation); takes effect at once, without reload. */
export function setLanguage(s: Language | null) {
  try { if (s) localStorage.setItem(LANGUAGE_KEY, s); else localStorage.removeItem(LANGUAGE_KEY); } catch { /* the volatile value applies */ }
  transient = s;
  apply();
}
/** Installation default from /api/info (empty = browser language). */
export function setInstallationLanguage(s: string | null | undefined) {
  installation = fromTag(s);
  apply();
}
const subscription = (f: () => void) => { listeners.add(f); return () => { listeners.delete(f); }; };
/** Current language as a React value; components with their own intermediate state (charts) include it in their dependencies. */
export const useLanguage = (): Language => useSyncExternalStore(subscription, language, language);
