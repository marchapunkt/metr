// Installation time zone (from /api/info, default Europe/Berlin); setTimezone() before the first render.
// All formats follow the UI language via Intl (de-DE: 01.12.2026 14:30, 21,5; en-US: Dec 1, 2026, 2:30 PM, 21.5).
import { setWindowTimezone } from "./window";
import { locale, T } from "./i18n";
let TZ = "Europe/Berlin";
const formats = (l: string) => {
  const de = l.startsWith("de");
  return {
    fTime: new Intl.DateTimeFormat(l, { timeZone: TZ, hour: de ? "2-digit" : "numeric", minute: "2-digit", second: "2-digit", hour12: de ? false : undefined }),
    fShort: new Intl.DateTimeFormat(l, { timeZone: TZ, hour: de ? "2-digit" : "numeric", minute: "2-digit", hour12: de ? false : undefined }),
    fDate: new Intl.DateTimeFormat(l, de ? { timeZone: TZ, day: "2-digit", month: "2-digit", year: "numeric" } : { timeZone: TZ, month: "short", day: "numeric", year: "numeric" }),
    fDayShort: new Intl.DateTimeFormat(l, de ? { timeZone: TZ, day: "2-digit", month: "2-digit" } : { timeZone: TZ, month: "short", day: "numeric" }),
    fMonth: new Intl.DateTimeFormat(l, { timeZone: TZ, month: "short", year: "numeric" }),
    fMonthLong: new Intl.DateTimeFormat(l, { timeZone: TZ, month: "long", year: "numeric" }),
    fYear: new Intl.DateTimeFormat(l, { timeZone: TZ, year: "numeric" }),
    fHour: new Intl.DateTimeFormat("en-GB", { timeZone: TZ, hour: "2-digit", minute: "2-digit", hourCycle: "h23" }),
    fWeekday: new Intl.DateTimeFormat(l, de ? { timeZone: TZ, weekday: "short", day: "2-digit", month: "2-digit", year: "numeric" } : { timeZone: TZ, weekday: "short", month: "short", day: "numeric", year: "numeric" }),
  };
};
let cacheKey = "", F = formats("de-DE");
/** Formats of the current language and time zone (rebuilt when either changes). */
const f = () => { const k = `${locale()}|${TZ}`; if (k !== cacheKey) { F = formats(locale()); cacheKey = k; } return F; };
export function setTimezone(tz: string) {
  try { new Intl.DateTimeFormat("de-DE", { timeZone: tz }); } catch { return; }
  TZ = tz; cacheKey = "";
  setWindowTimezone(tz);
}
export const timezone = () => TZ;
/** Readable name for notes ("Berlin time"), otherwise the IANA name of the time zone. */
export const timezoneName = () => (TZ === "Europe/Berlin" ? T.a.timezoneBerlin : T.a.timezone(TZ));
/** All displays in the installation time zone (default Europe/Berlin); internally milliseconds since epoch (UTC) are fine. */
export const time = (ms: number) => f().fTime.format(ms);
export const timeShort = (ms: number) => f().fShort.format(ms);
export const date = (ms: number) => f().fDate.format(ms);
export const dateTime = (ms: number) => (locale().startsWith("de") ? `${f().fDate.format(ms)} ${f().fTime.format(ms)}` : `${f().fDate.format(ms)}, ${f().fTime.format(ms)}`);
/** Label of the time axis by visible span: time, date with time, date, month. */
/** Minutes since midnight in the installation time zone. */
const minutes = (ms: number) => { const [h, m] = f().fHour.format(ms).split(":").map(Number); return h * 60 + m; };
export const axisTime = (ms: number, span: number) => {
  const { fMonth, fDayShort, fShort } = f();
  if (span > 150 * 86400e3) return fMonth.format(ms);
  if (span > 8 * 86400e3) return fDayShort.format(ms);
  // Several days: day boundaries only with a date (not "00:00" or "12:00 AM"); up to three hours distance counts as a day boundary,
  // because the axis places its ticks in the browser time zone (if it differs from the installation, the tick is slightly off)
  if (span > 36 * 3600e3) {
    const min = minutes(ms);
    if (min <= 180) return fDayShort.format(ms);
    if (min >= 1260) return fDayShort.format(ms + (1440 - min) * 60e3);   // shortly before midnight: date of the day that begins
    return `${fDayShort.format(ms)} ${fShort.format(ms)}`;
  }
  return fShort.format(ms);
};
export const monthYear = (ms: number) => f().fMonthLong.format(ms);
export const year = (ms: number) => f().fYear.format(ms);
export const weekdayDate = (ms: number) => f().fWeekday.format(ms);
export const csvTime = (ms: number) => {
  const p = Object.fromEntries(new Intl.DateTimeFormat("sv-SE", { timeZone: TZ, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false }).formatToParts(ms).map((x) => [x.type, x.value]));
  return `${p.year}-${p.month}-${p.day} ${p.hour}:${p.minute}:${p.second}`;
};
const fNumber = (n: number, d: number) => new Intl.NumberFormat(locale(), { minimumFractionDigits: d, maximumFractionDigits: d }).format(n).replace("-", "−");
export const number = (n: number, d = 1) => fNumber(n, d);
/** Number with up to `max` decimal places (topic tree, prices). */
export const numberFree = (n: number, max = 3, min = 0) => new Intl.NumberFormat(locale(), { minimumFractionDigits: min, maximumFractionDigits: max }).format(n).replace("-", "−");
/** Euro rounded to cent commercially (0.005 upward, negative amounts mirrored); de: 1.234,50 €, en: €1,234.50. */
export function euroText(amount: number | null | undefined): string {
  if (amount == null || !Number.isFinite(amount)) return "–";
  const cent = Math.sign(amount) * Math.round(Math.abs(amount) * 100 + 1e-7);
  const v = cent / 100 || 0;
  if (locale().startsWith("de")) return new Intl.NumberFormat("de-DE", { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(v).replace("-", "−") + " €";
  return new Intl.NumberFormat(locale(), { style: "currency", currency: "EUR", minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(v).replace("-", "−");
}
/** Number from an input: comma or dot as decimal separator, spaces and thousands dots (de) or commas (en) are dropped. */
export function readNumber(t: string): number | null {
  let x = t.trim().replace(/\s/g, "");
  if (!x) return null;
  if (x.includes(",") && x.includes(".")) x = locale().startsWith("de") ? x.replace(/\./g, "").replace(",", ".") : x.replace(/,/g, "");
  else x = x.replace(",", ".");
  const n = Number(x);
  return Number.isFinite(n) ? n : null;
}
/** Number for an input field in the notation of the language (without thousands separator). */
export const numberInput = (v: number | null) => (v == null ? "" : locale().startsWith("de") ? String(v).replace(".", ",") : String(v));
