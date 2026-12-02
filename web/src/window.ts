/** Time windows of the charts. Deliberately without imports (the Node test dev/window-test.mjs loads the file directly).
 *  All calendar boundaries (day, week from Monday, month, year) apply in the installation time zone; days with 23 or 25 hours are handled correctly. */
let TZ = "Europe/Berlin";   // installation time zone (default; setWindowTimezone from time.ts sets the value from /api/info)
const HOUR = 3600e3, DAY = 86400e3;
/** Shortest visible time span, so that a very young series (one value) does not produce an axis of width zero. */
export const MIN_SPAN = 10 * 60e3;
/** Resolution: up to 2 days raw values (condensed by the server), up to 62 days hourly metrics, above that daily metrics. */
export const RAW_END = 2 * DAY, HOUR_END = 62 * DAY;
export type Level = "raw" | "hour" | "day";
export const layerFor = (span: number): Level => (span <= RAW_END ? "raw" : span <= HOUR_END ? "hour" : "day");
/** Raw values are kept for 90 days (app/schema.sql, add_retention_policy); an older comparison at raw resolution would come back empty.
 *  The comparison then takes the next aggregation (hourly metrics), which is kept indefinitely. One day of margin for the deletion. */
export const RAW_DAYS = 90;
export const comparisonLevel = (level: Level, gStart: number, now: number): Level => (level === "raw" && gStart < now - (RAW_DAYS - 1) * DAY ? "hour" : level);

const formatFor = (tz: string) => new Intl.DateTimeFormat("sv-SE", { timeZone: tz, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
let parts = formatFor(TZ);
/** Time zone of the installation for the calendar boundaries; invalid names leave the previous value in place. */
export function setWindowTimezone(tz: string): void {
  try { parts = formatFor(tz); TZ = tz; } catch { /* invalid: previous time zone stays */ }
}
interface Local { j: number; m: number; t: number; h: number; mi: number; s: number }
/** Time and date in the installation time zone (month 0 to 11). */
function local(t: number): Local {
  const p = Object.fromEntries(parts.formatToParts(t).map((x) => [x.type, x.value]));
  return { j: +p.year, m: +p.month - 1, t: +p.day, h: +p.hour % 24, mi: +p.minute, s: +p.second };
}
/** Offset of the time zone to UTC in ms at time t (summer time: +2 h, winter time: +1 h). */
function offset(t: number): number {
  const p = local(t);
  return Date.UTC(p.j, p.m, p.t, p.h, p.mi, p.s) - Math.floor(t / 1000) * 1000;
}
/** Time for a wall-clock time in the installation time zone; overflows (day 32, month 12) are normalized by Date.UTC. */
export function fromLocal(j: number, m: number, t: number, h = 0, mi = 0, s = 0): number {
  const w = Date.UTC(j, m, t, h, mi, s);
  return w - offset(w - offset(w));
}
/** Start of the calendar day (0:00 in the installation time zone) that contains t. */
export function startOfDay(t: number): number { const p = local(t); return fromLocal(p.j, p.m, p.t); }

export type Unit = "day" | "week" | "month" | "year";
/** Start of the calendar period that contains t (week from Monday 0:00, ISO 8601). */
export function periodStart(t: number, e: Unit): number {
  const p = local(t);
  if (e === "year") return fromLocal(p.j, 0, 1);
  if (e === "month") return fromLocal(p.j, p.m, 1);
  if (e === "week") return fromLocal(p.j, p.m, p.t - ((new Date(Date.UTC(p.j, p.m, p.t)).getUTCDay() + 6) % 7));
  return fromLocal(p.j, p.m, p.t);
}
/** The same wall-clock time n units later (n < 0: earlier). `klemmen`: 31st minus one month becomes the last day of the previous month instead of an overflow. */
export function shift(t: number, e: Unit, n: number, clamp = false): number {
  const p = local(t);
  let { j, m, t: d } = p;
  if (e === "day") d += n; else if (e === "week") d += 7 * n; else if (e === "month") m += n; else j += n;
  if (clamp && (e === "month" || e === "year")) d = Math.min(d, new Date(Date.UTC(j, m + 1, 0)).getUTCDate());
  return fromLocal(j, m, d, p.h, p.mi, p.s) + (t % 1000 + 1000) % 1000;
}
/** Date as YYYY-MM-DD (for address and date picker) in the installation time zone. */
export function dateText(t: number): string { const p = local(t); return `${p.j}-${String(p.m + 1).padStart(2, "0")}-${String(p.t).padStart(2, "0")}`; }
/** YYYY-MM-DD as start of day; invalid input gives NaN. */
export function fromDate(s: string | undefined | null): number {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(s ?? "");
  if (!m) return NaN;
  const [j, mo, d] = [+m[1], +m[2] - 1, +m[3]];
  const check = new Date(Date.UTC(j, mo, d));
  return check.getUTCMonth() === mo && check.getUTCDate() === d ? fromLocal(j, mo, d) : NaN;
}

// ---------- Time ranges ----------
export type Comparison = "previous_day" | "previous_week" | "previous_month" | "previous_year";
export const COMPARISONS: Comparison[] = ["previous_day", "previous_week", "previous_month", "previous_year"];
export const COMPARISON_UNIT: Record<Comparison, Unit> = { previous_day: "day", previous_week: "week", previous_month: "month", previous_year: "year" };
/** Calendar ranges (with back/forward arrows) */
export const CALENDAR: Record<string, Unit> = { day: "day", week: "week", month: "month", year: "year" };
/** Rolling ranges up to now: fixed duration (hours) or calendar days at the same time of day (days, summer-time safe) */
export const ROLLING: Record<string, { ms: number } | { days: number }> = { "1h": { ms: HOUR }, "6h": { ms: 6 * HOUR }, "24h": { ms: DAY }, "7d": { days: 7 }, "30d": { days: 30 }, "365d": { days: 365 } };
export const isRange = (id: string) => id in CALENDAR || id in ROLLING || id === "free";

/** Selected range: id, for calendar ranges optionally a date within the shown period (empty = current),
 *  for "free" from and to (YYYY-MM-DD, to inclusive). */
export interface Choice { range: string; start?: string; end?: string }

export interface TimeWindow {
  /** Window start (time axis left, if values are that old) */
  start: number;
  /** End of the loaded values: now, for past periods their end */
  end: number;
  /** Time axis right: to; with a comparison in a running period its end, so the whole comparison range is visible */
  axisEnd: number;
  /** Comparison window (values placed onto the axis), offset at the window start */
  gStart: number; gEnd: number; offset: number;
  /** Place comparison value t on the axis: same calendar position (wall-clock time, day in month, date in year).
   *  NaN if the day does not occur in the shown range (31 January vs February, 29 February vs a non-leap year). */
  map: (t: number) => number;
  /** Calendar range (day, week, month, year) */
  day: boolean; calendar: Unit | null;
  /** Period contains now (live build-up from the first value); false for past periods */
  running: boolean;
  /** Effective comparison: the chosen one, but at least the one that fits the time range (see matchingComparison) */
  comparison: Comparison;
  /** The chosen comparison did not fit the time range and was raised (month vs previous day: previous month) */
  raised: boolean;
  /** The chosen comparison (null = none) */
  comparisonChosen: Comparison | null;
  /** Resolution for the time axis */
  level: Level;
}

/** Days in month m (0 to 11, overflow allowed) of year j. */
const daysInMonth = (j: number, m: number) => new Date(Date.UTC(j, m + 1, 0)).getUTCDate();
const mapper = (e: Unit) => {
  // Compute once per hour (switches happen on full hours): otherwise noticeably slow with thousands of points.
  const cache = new Map<number, number>();
  return (t: number) => {
    const h = Math.floor(t / HOUR) * HOUR;
    let d = cache.get(h);
    if (d === undefined) {
      // Month and year: do not push a day that does not exist in the target month (31st vs 30 days, Feb 29 vs 28 days) into the following month
      const p = local(h);
      const missing = (e === "month" && p.t > daysInMonth(p.j, p.m + 1)) || (e === "year" && p.t > daysInMonth(p.j + 1, p.m));
      d = missing ? NaN : shift(h, e, 1) - h; cache.set(h, d);
    }
    return t + d;
  };
};

// ---------- Matching comparison for the time range ----------
/** Rank of the comparisons (length of the look-back) */
const RANK: Record<Comparison, number> = { previous_day: 0, previous_week: 1, previous_month: 2, previous_year: 3 };
/** Shortest useful comparison per time range: the look-back must be at least as long as the shown range, otherwise range
 *  and comparison overlap (month vs previous day would be the same on 30 of 31 days). Same rule as for the cost metrics
 *  (app/cost.py, comparison_for). Free: by number of days (1 day, up to 7, up to 31, above). */
export function minComparison(w: Choice): Comparison {
  const z = w.range;
  if (z === "free") {
    const a = fromDate(w.start), b = fromDate(w.end);
    if (!Number.isFinite(a) || !Number.isFinite(b)) return "previous_day";   // invalid: fall back to 24 h as in windowFor
    const days = Math.round(Math.abs(b - a) / DAY) + 1;
    return days <= 1 ? "previous_day" : days <= 7 ? "previous_week" : days <= 31 ? "previous_month" : "previous_year";
  }
  if (z === "week" || z === "7d") return "previous_week";
  if (z === "month" || z === "30d") return "previous_month";
  if (z === "year" || z === "365d") return "previous_year";
  return "previous_day";   // 1, 6, 24 h, day
}
/** Comparisons that fit the time range (selection in the chart menu). */
export const matchingComparisons = (w: Choice): Comparison[] => COMPARISONS.filter((v) => RANK[v] >= RANK[minComparison(w)]);
/** Effective comparison: the chosen one, at least the matching one. */
export const matchingComparison = (w: Choice, v: Comparison): Comparison => (RANK[v] >= RANK[minComparison(w)] ? v : minComparison(w));

/** Window for the choice at time now. comparison: comparison, if the chart shows one (otherwise only for computing ahead);
 *  a comparison that does not fit the time range is raised to the matching one (matchingComparison). */
export function windowFor(w: Choice, now: number, comparison: Comparison | null = null): TimeWindow {
  const kind: Comparison = comparison ? matchingComparison(w, comparison) : "previous_day", ve = COMPARISON_UNIT[kind];
  let start: number, endAt: number;   // endAt: right edge of the period (for rolling ranges now)
  const cal = CALENDAR[w.range] ?? null;
  if (cal) {
    const anchor = fromDate(w.start);
    start = periodStart(Number.isFinite(anchor) && anchor <= now ? anchor : now, cal);
    endAt = shift(start, cal, 1);
  } else if (w.range === "free" && Number.isFinite(fromDate(w.start)) && Number.isFinite(fromDate(w.end))) {
    let a = fromDate(w.start), b = fromDate(w.end);
    if (a > b) [a, b] = [b, a];
    start = Math.min(a, startOfDay(now)); endAt = shift(b, "day", 1);
  } else {
    const g = ROLLING[w.range] ?? ROLLING["24h"];
    start = "ms" in g ? now - g.ms : shift(now, "day", -g.days);
    endAt = now;
  }
  const running = endAt > now, end = Math.min(endAt, now);
  const axisEnd = running && comparison ? endAt : end;
  const gStart = shift(start, ve, -1, true), gEnd = shift(cal || w.range === "free" ? endAt : end, ve, -1);
  return { start, end, axisEnd, gStart, gEnd, offset: start - gStart, map: mapper(ve), day: !!cal, calendar: cal, running, comparison: kind, raised: !!comparison && kind !== comparison, comparisonChosen: comparison, level: layerFor(axisEnd - start) };
}
/** Arrow back (-1) or forward (+1) for calendar ranges: date of the new period, "" for the current one, null if there is no further step (future). */
export function browse(w: Choice, now: number, direction: -1 | 1): string | null {
  const cal = CALENDAR[w.range]; if (!cal) return null;
  const f = windowFor(w, now), newValue = shift(f.start, cal, direction);
  if (newValue > now) return null;
  return shift(newValue, cal, 1) > now ? "" : dateText(newValue);
}
/** Left edge of the time axis: the later of window start and first existing value; at least MIN_SPAN before the right edge. */
export function leftEdge(start: number, end: number, firstValue: number): number {
  const l = Number.isFinite(firstValue) ? Math.max(start, firstValue) : start;
  return Math.min(l, end - MIN_SPAN);
}
/** End of a metric section that starts at t (hour or calendar day). */
export const sectionEnd = (t: number, e: Level) => (e === "day" ? shift(t, "day", 1) : e === "hour" ? t + HOUR : t);

// ---------- Bars: grid per section (hour, calendar day, week from Monday, month, year) ----------
export type Interval = "hour" | "day" | "week" | "month" | "year";
export const INTERVAL: Interval[] = ["hour", "day", "week", "month", "year"];
/** Grid matching the span of the range: up to 2 days hours, up to 62 days days, up to 400 days months, above that years. */
export const intervalFor = (span: number): Interval => (span <= RAW_END ? "hour" : span <= HOUR_END ? "day" : span <= 400 * DAY ? "month" : "year");
/** End of the section that starts at t (calendar boundaries in the installation time zone). */
export const intervalEnd = (t: number, r: Interval): number => (r === "hour" ? t + HOUR : shift(t, r, 1));
/** Middle of the section: the bar sits there on the time axis. */
export const intervalMiddle = (t: number, r: Interval): number => t + (intervalEnd(t, r) - t) / 2;
/** Start of the section that contains t. */
export const intervalStart = (t: number, r: Interval): number => (r === "hour" ? Math.floor(t / HOUR) * HOUR : periodStart(t, r));
