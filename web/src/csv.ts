// CSV export: separator and decimal character selectable per browser (Settings › Appearance), default by language
// (de: semicolon and comma, en: comma and dot). The server builds the file (/api/export.csv, parameters separator and decimal).
import { language, type Language } from "./i18n";

export type Separator = "semicolon" | "comma" | "tab";
export type Decimal = "comma" | "point";
export const SEPARATOR: Separator[] = ["semicolon", "comma", "tab"];
export const DECIMAL: Decimal[] = ["comma", "point"];
const KEY = "metr.csv";

export const csvDefault = (s: Language = language()): { separator: Separator; decimal: Decimal } =>
  s === "de" ? { separator: "semicolon", decimal: "comma" } : { separator: "comma", decimal: "point" };

/** This browser's own choice; an empty field follows the language default. */
export function csvChoice(): { separator: Separator | null; decimal: Decimal | null } {
  try {
    const x = JSON.parse(localStorage.getItem(KEY) ?? "{}") as { separator?: unknown; decimal?: unknown };
    return {
      separator: SEPARATOR.includes(x.separator as Separator) ? (x.separator as Separator) : null,
      decimal: DECIMAL.includes(x.decimal as Decimal) ? (x.decimal as Decimal) : null,
    };
  } catch { return { separator: null, decimal: null }; }
}
export function setCsvChoice(w: { separator: Separator | null; decimal: Decimal | null }) {
  try {
    if (!w.separator && !w.decimal) localStorage.removeItem(KEY);
    else localStorage.setItem(KEY, JSON.stringify(w));
  } catch { /* without storage the default applies */ }
}
/** Effective format for the next export. */
export function csvFormat(): { separator: Separator; decimal: Decimal } {
  const w = csvChoice(), s = csvDefault();
  return { separator: w.separator ?? s.separator, decimal: w.decimal ?? s.decimal };
}
