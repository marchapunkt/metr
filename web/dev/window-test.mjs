#!/usr/bin/env node
/** Time window test without a browser: day boundary, summer/winter time days, calendar week/month/year, leap year, free choice,
 *  comparison at the same calendar position, paging, resolution, build-up from the first value. Run: node dev/window-test.mjs */
import { windowFor as ff, startOfDay, leftEdge, MIN_SPAN, setWindowTimezone, periodStart, shift, browse, layerFor, fromDate, dateText, sectionEnd, intervalFor, intervalEnd, intervalMiddle, intervalStart, minComparison, matchingComparisons, matchingComparison, comparisonLevel } from "../src/window.ts";
// Short form as before: windowFor(id, now, comparison on/off) with previous day
const windowFor = (id, _ms, now, comparison = false) => ff({ range: id }, now, comparison ? "previous_day" : null);

let n = 0, failed = 0;
const ok = (name, bed, info = "") => { n++; if (bed) console.log("  passed:", name); else { failed++; console.log("  FAILED:", name, info); } };
const z = (iso) => Date.parse(iso);
const iso = (ms) => new Date(ms).toISOString();
const equal = (name, a, b) => ok(name, a === b, `${iso(a)} instead of ${iso(b)}`);

console.log("Day boundary (Berlin time)");
equal("Noon winter time: day starts 0:00 = 23:00 UTC on the previous day", startOfDay(z("2026-12-01T11:00:00Z")), z("2026-11-30T23:00:00Z"));
equal("23:59:59 Berlin still belongs to the day", startOfDay(z("2026-12-01T22:59:59Z")), z("2026-11-30T23:00:00Z"));
equal("0:00:00 Berlin starts the new day", startOfDay(z("2026-12-01T23:00:00Z")), z("2026-12-01T23:00:00Z"));
equal("0:00:01 Berlin in the new day", startOfDay(z("2026-12-01T23:00:01Z")), z("2026-12-01T23:00:00Z"));
// "Yesterday" is the previous day in the installation time zone, not in UTC or the browser time zone (the Node process may run in either)
equal("Just after midnight Berlin (23:30 UTC still the old UTC day): yesterday starts on the previous Berlin day", shift(startOfDay(z("2026-12-02T23:30:00Z")), "day", -1), z("2026-12-01T23:00:00Z"));
equal("Just after midnight Berlin: today starts 23:00 UTC", startOfDay(z("2026-12-02T23:30:00Z")), z("2026-12-02T23:00:00Z"));
equal("Just before midnight Berlin (22:30 UTC): yesterday starts on the previous Berlin day", shift(startOfDay(z("2026-12-02T22:30:00Z")), "day", -1), z("2026-11-30T23:00:00Z"));
equal("Just after midnight Berlin: yesterday as a date", dateText(shift(z("2026-12-02T23:30:00Z"), "day", -1)), "2026-12-02");
equal("Midday Berlin: yesterday as a date", dateText(shift(z("2026-12-03T11:00:00Z"), "day", -1)), "2026-12-02");
equal("Summer time: 0:00 = 22:00 UTC on the previous day", startOfDay(z("2026-07-15T10:00:00Z")), z("2026-07-14T22:00:00Z"));

console.log("Summer/winter time days");
const spring = startOfDay(z("2026-03-29T10:00:00Z")), afterwards = startOfDay(z("2026-03-30T10:00:00Z"));
equal("Spring change (2026-03-29): day starts 0:00 winter time", spring, z("2026-03-28T23:00:00Z"));
ok("Spring day has 23 hours", afterwards - spring === 23 * 3600e3, (afterwards - spring) / 3600e3 + " h");
const autumn = startOfDay(z("2026-10-25T12:00:00Z")), to = startOfDay(z("2026-10-26T12:00:00Z"));
equal("Autumn change (2026-10-25): day starts 0:00 summer time", autumn, z("2026-10-24T22:00:00Z"));
ok("Autumn day has 25 hours", to - autumn === 25 * 3600e3, (to - autumn) / 3600e3 + " h");
equal("Time in the middle of the doubled hour (01:30 UTC = 3:30 Berlin winter time) stays in the same day", startOfDay(z("2026-10-25T01:30:00Z")), autumn);

console.log("Window");
const f24 = windowFor("24h", 86400e3, z("2026-12-01T10:00:00Z"));
equal("24 h: left edge = now minus 24 h", f24.start, z("2026-11-30T10:00:00Z"));
equal("24 h: right edge = now", f24.axisEnd, z("2026-12-01T10:00:00Z"));
ok("24 h: yesterday = same window 24 h earlier, offset 24 h", f24.gStart === f24.start - 86400e3 && f24.offset === 86400e3 && !f24.tag);
const ft = windowFor("day", 86400e3, z("2026-12-01T10:00:00Z"));
equal("Day: left edge = today 0:00 Berlin", ft.start, z("2026-11-30T23:00:00Z"));
equal("Day: right edge = now", ft.axisEnd, z("2026-12-01T10:00:00Z"));
equal("Day: yesterday starts at 0:00 of the previous day", ft.gStart, z("2026-11-29T23:00:00Z"));
equal("Day: yesterday ends today 0:00 (whole calendar day of yesterday)", ft.gEnd, ft.start);
const fv = windowFor("day", 86400e3, z("2026-12-01T10:00:00Z"), true);
equal("Day with comparison: axis reaches the end of the day so the whole of yesterday is visible", fv.axisEnd, z("2026-12-01T23:00:00Z"));
const fd = windowFor("day", 86400e3, z("2026-03-29T10:00:00Z"));
ok("Change day: yesterday has 24 hours, offset 24 h", fd.offset === 24 * 3600e3, fd.offset / 3600e3 + " h");
const fd2 = windowFor("day", 86400e3, z("2026-03-30T10:00:00Z"));
ok("Day after the spring change: yesterday has 23 hours, offset 23 h", fd2.offset === 23 * 3600e3, fd2.offset / 3600e3 + " h");
const fd3 = windowFor("day", 86400e3, z("2026-10-26T10:00:00Z"));
ok("Day after the autumn change: yesterday has 25 hours, offset 25 h", fd3.offset === 25 * 3600e3, fd3.offset / 3600e3 + " h");
const midnight = windowFor("day", 86400e3, z("2026-12-01T23:00:00Z"));
equal("At midnight the window jumps to the new day", midnight.start, z("2026-12-01T23:00:00Z"));

console.log("Build-up from the first value");
const end = z("2026-12-01T05:00:00Z"), start = startOfDay(end);   // 6:00 Berlin
equal("Day in the morning: first value 4:30 Berlin = left edge (builds from the left)", leftEdge(start, end, z("2026-12-01T03:30:00Z")), z("2026-12-01T03:30:00Z"));
equal("Day: first value already yesterday: left edge = 0:00 today", leftEdge(start, end, z("2026-11-30T20:00:00Z")), start);
equal("Only one value 2 minutes ago: minimum span 10 minutes", leftEdge(start, end, end - 120e3), end - MIN_SPAN);
equal("No value: window start", leftEdge(start, end, Infinity), start);
equal("Shortly after midnight (0:03): minimum span, never zero width", leftEdge(z("2026-12-01T23:00:00Z"), z("2026-12-01T23:03:00Z"), Infinity), z("2026-12-01T23:03:00Z") - MIN_SPAN);
const b24 = z("2026-12-01T10:00:00Z");
equal("24 h with only 3 hours of data: build-up from the first value", leftEdge(b24 - 86400e3, b24, b24 - 3 * 3600e3), b24 - 3 * 3600e3);
equal("24 h with 50 hours of data: window full, slides as before", leftEdge(b24 - 86400e3, b24, b24 - 50 * 3600e3), b24 - 86400e3);

// The browser test (interaction-test.mjs) works with data that the stack creates live, so its clock cannot be set to
// "just after midnight" without losing the data. The window rules behind those minutes are therefore tested here with a given "now".
console.log("\nJust after midnight, first of the month, Monday (00:05 Berlin)");
{
  const after = (iso, range, comparison = null) => ff({ range }, z(iso), comparison);
  const mid = z("2026-12-02T23:05:00Z");   // Thursday 2026-12-03 00:05 Berlin
  equal("00:05: day starts at 0:00 (5 minutes ago)", after("2026-12-02T23:05:00Z", "day").start, z("2026-12-02T23:00:00Z"));
  equal("00:05: yesterday is the whole previous calendar day", after("2026-12-02T23:05:00Z", "day", "previous_day").gStart, z("2026-12-01T23:00:00Z"));
  equal("00:05: left edge never closer to now than the minimum span", leftEdge(z("2026-12-02T23:00:00Z"), mid, Infinity), mid - MIN_SPAN);
  equal("00:05: 24 h window is unaffected", after("2026-12-02T23:05:00Z", "24h").start, mid - 86400e3);
  const monday = after("2026-11-29T23:05:00Z", "week", "previous_week");   // Monday 2026-11-30 00:05 Berlin
  equal("Monday 00:05: the week starts 5 minutes ago", monday.start, z("2026-11-29T23:00:00Z"));
  equal("Monday 00:05: previous week starts a week earlier", monday.gStart, z("2026-11-22T23:00:00Z"));
  const first = after("2026-11-30T23:05:00Z", "month", "previous_month");   // Tuesday 2026-12-01 00:05 Berlin
  equal("First of the month 00:05: the month starts 5 minutes ago", first.start, z("2026-11-30T23:00:00Z"));
  equal("First of the month 00:05: previous month starts 2026-11-01 0:00 Berlin", first.gStart, z("2026-10-31T23:00:00Z"));
  const jan = after("2026-12-31T23:05:00Z", "year", "previous_year");   // Friday 2027-01-01 00:05 Berlin
  equal("New year 00:05: the year starts 5 minutes ago", jan.start, z("2026-12-31T23:00:00Z"));
  equal("New year 00:05: previous year starts 2026-01-01 0:00 Berlin", jan.gStart, z("2025-12-31T23:00:00Z"));
  const dstMonday = after("2026-10-25T23:05:00Z", "week", "previous_week");   // Monday 2026-10-26 00:05 Berlin, day after the autumn change
  equal("Monday after the autumn change: the week starts 0:00 winter time", dstMonday.start, z("2026-10-25T23:00:00Z"));
  equal("Monday after the autumn change: previous week starts 0:00 summer time", dstMonday.gStart, z("2026-10-18T22:00:00Z"));
}

console.log("\nCalendar periods (week from Monday, month, year) in Berlin time");
const j = z("2026-12-01T10:00:00Z");   // Tuesday, 2026-12-01 11:00 Berlin
const fw = ff({ range: "week" }, j);
equal("Week: starts Monday 11-30 0:00 Berlin", fw.start, z("2026-11-29T23:00:00Z"));
ok("Week running: right edge now, build-up from the first value", fw.axisEnd === j && fw.running && fw.calendar === "week");
equal("Week with comparison: axis to Sunday 24:00", ff({ range: "week" }, j, "previous_week").axisEnd, z("2026-12-06T23:00:00Z"));
equal("Sunday 23:59 Berlin belongs to the week starting the Monday before", periodStart(z("2026-12-06T22:59:00Z"), "week"), z("2026-11-29T23:00:00Z"));
equal("Monday 0:00 Berlin starts the new week", periodStart(z("2026-12-06T23:00:00Z"), "week"), z("2026-12-06T23:00:00Z"));
equal("Week across the autumn change: Mon 10-19 0:00 summer time", periodStart(z("2026-10-25T12:00:00Z"), "week"), z("2026-10-18T22:00:00Z"));
ok("Week across the autumn change has 7 days plus 1 hour", shift(z("2026-10-18T22:00:00Z"), "week", 1) - z("2026-10-18T22:00:00Z") === 7 * 86400e3 + 3600e3);
const fm = ff({ range: "month" }, j);
equal("Month: 12-01 0:00 Berlin (winter time)", fm.start, z("2026-11-30T23:00:00Z"));
equal("Month with comparison: axis to 01-01 0:00", ff({ range: "month" }, j, "previous_month").axisEnd, z("2026-12-31T23:00:00Z"));
const fo = ff({ range: "month", start: "2026-10-15" }, j);
equal("October (paged back): 10-01 0:00 summer time", fo.start, z("2026-09-30T22:00:00Z"));
equal("October ends 11-01 0:00 winter time (31 days + 1 hour)", fo.end, z("2026-10-31T23:00:00Z"));
ok("past month: not running, axis to month end", !fo.running && fo.axisEnd === fo.end);
const fmMarch = ff({ range: "month", start: "2026-03-01" }, j);
ok("March 2026: 31 days minus 1 hour (spring change)", fmMarch.end - fmMarch.start === 31 * 86400e3 - 3600e3, (fmMarch.end - fmMarch.start) / 3600e3 + " h");
const fj = ff({ range: "year" }, j);
equal("Year: 2026-01-01 0:00 Berlin", fj.start, z("2025-12-31T23:00:00Z"));
ok("Year running: daily metrics only with comparison (axis to year end), otherwise by span", ff({ range: "year" }, j, "previous_year").level === "day" && fj.level === "day");
const fs = ff({ range: "year", start: "2028-06-01" }, z("2029-01-10T10:00:00Z"));
ok("Leap year 2028 has 366 days", fs.end - fs.start === 366 * 86400e3, (fs.end - fs.start) / 86400e3 + " days");
const fFeb = ff({ range: "month", start: "2028-02-10" }, z("2029-01-10T10:00:00Z"));
ok("February 2028 has 29 days", fFeb.end - fFeb.start === 29 * 86400e3);
equal("February 2027 has 28 days", ff({ range: "month", start: "2027-02-10" }, z("2029-01-10T10:00:00Z")).end, z("2027-02-28T23:00:00Z"));
ok("2027-02-29 is not a valid date", Number.isNaN(fromDate("2027-02-29")) && Number.isFinite(fromDate("2028-02-29")));
ok("Date in the future: running period", ff({ range: "month", start: "2027-05-01" }, j).start === fm.start);

console.log("\nSliding periods 30 and 365 days, free choice");
const f30 = ff({ range: "30d" }, j);
equal("30 days: same time of day 30 calendar days ago", f30.start, z("2026-11-01T10:00:00Z"));
equal("30 days across the autumn change: 11:00 Berlin stays 11:00 (one hour more)", ff({ range: "30d" }, z("2026-11-10T10:00:00Z")).start, z("2026-10-11T09:00:00Z"));
equal("365 days: same time of day on the same date of the previous year", ff({ range: "365d" }, j).start, z("2025-12-01T10:00:00Z"));
const fr = ff({ range: "free", start: "2026-11-01", end: "2026-11-15" }, j);
equal("free: from 11-01 0:00 Berlin", fr.start, z("2026-10-31T23:00:00Z"));
equal("free: up to and including 11-15 (11-16 0:00)", fr.end, z("2026-11-15T23:00:00Z"));
ok("free past: not running, hourly metrics (15 days)", !fr.running && fr.level === "hour");
const freeToday = ff({ range: "free", start: "2026-11-30", end: "2026-12-01" }, j);
ok("free until today: ends now (running)", freeToday.running && freeToday.end === j && freeToday.level === "raw");
equal("free swapped: from and to are swapped", ff({ range: "free", start: "2026-11-15", end: "2026-11-01" }, j).start, fr.start);
ok("free without valid dates: fallback 24 h", ff({ range: "free", start: "", end: "x" }, j).start === j - 86400e3);

console.log("\nResolution by span");
ok("up to 2 days raw values", layerFor(2 * 86400e3) === "raw" && layerFor(86400e3) === "raw");
ok("over 2 days up to 62 days hourly metrics", layerFor(2 * 86400e3 + 1) === "hour" && layerFor(31 * 86400e3) === "hour" && layerFor(62 * 86400e3) === "hour");
ok("over 62 days daily metrics", layerFor(63 * 86400e3) === "day" && layerFor(366 * 86400e3) === "day");
equal("Day section on the change day ends after 25 hours", sectionEnd(z("2026-10-24T22:00:00Z"), "day"), z("2026-10-25T23:00:00Z"));

console.log("\nComparison at the same calendar position");
const v1 = ff({ range: "month" }, j, "previous_month");
equal("Month against previous month: comparison from 11-01 0:00", v1.gStart, z("2026-10-31T23:00:00Z"));
equal("Previous month: 11-30 12:00 maps to 12-30 12:00", v1.map(z("2026-11-30T11:00:00Z")), z("2026-12-30T11:00:00Z"));
const vw = ff({ range: "week", start: "2026-10-26" }, j, "previous_week");
equal("Week after the autumn change against previous week: Mon 12:00 summer time maps to Mon 12:00 winter time", vw.map(z("2026-10-19T10:00:00Z")), z("2026-10-26T11:00:00Z"));
const vj = ff({ range: "year", start: "2029-03-01" }, z("2030-01-10T10:00:00Z"), "previous_year");
equal("Previous year: 2028-03-01 maps to 2029-03-01 (leap year before)", vj.map(z("2028-02-29T23:00:00Z")), z("2029-02-28T23:00:00Z"));
equal("Previous year: 2028-02-28 maps to 2029-02-28", vj.map(z("2028-02-27T23:00:00Z")), z("2029-02-27T23:00:00Z"));
const vt = ff({ range: "day" }, j, "previous_year");
equal("Day against previous year: comparison day 2025-12-01", vt.gStart, z("2025-11-30T23:00:00Z"));
equal("Previous month clamped: 03-31 minus one month = 02-28", shift(z("2026-03-30T22:00:00Z"), "month", -1, true), z("2026-02-27T23:00:00Z"));
const v24 = ff({ range: "24h" }, j, "previous_week");
ok("24 h against previous week: window 7 days earlier", v24.gStart === v24.start - 7 * 86400e3 && v24.gEnd === j - 7 * 86400e3);

console.log("\nComparison in the chart: month end, leap year, time change (axis of the shown period)");
{
  const later = z("2030-01-10T10:00:00Z");
  // February 2027 against January 2027: 01-28 maps to 02-28; 01-29 to 01-31 have no counterpart in February (do not push into March)
  const feb = ff({ range: "month", start: "2027-02-01" }, later, "previous_month");
  equal("Month end: 01-28 12:00 maps to 02-28 12:00", feb.map(z("2027-01-28T11:00:00Z")), z("2027-02-28T11:00:00Z"));
  ok("Month end: 01-29, 01-30 and 01-31 drop out (February has 28 days)", [29, 30, 31].every((d) => Number.isNaN(feb.map(z(`2027-01-${d}T11:00:00Z`)))));
  ok("Month end: 01-31 23:59 Berlin time drops out, 02-01 0:00 not in the comparison", Number.isNaN(feb.map(z("2027-01-31T22:59:00Z"))));
  // April (30 days) against March (31 days): 03-31 is missing, 03-30 maps to 04-30
  const apr = ff({ range: "month", start: "2027-04-01" }, later, "previous_month");
  ok("Month end: 03-31 has no counterpart in April", Number.isNaN(apr.map(z("2027-03-31T10:00:00Z"))));
  equal("Month end: 03-30 12:00 (summer time) maps to 04-30 12:00", apr.map(z("2027-03-30T10:00:00Z")), z("2027-04-30T10:00:00Z"));
  // March against February: all February days have a counterpart; the comparison ends on 03-28 (03-29 to 03-31 without comparison)
  const mar = ff({ range: "month", start: "2027-03-01" }, later, "previous_month");
  equal("March against February: comparison 02-01 to 03-01 0:00", mar.gEnd, z("2027-02-28T23:00:00Z"));
  equal("March against February: 02-28 23:00 winter time maps to 03-28 23:00 summer time", mar.map(z("2027-02-28T22:00:00Z")), z("2027-03-28T21:00:00Z"));
  // Leap year
  const j29 = ff({ range: "year", start: "2029-01-01" }, later, "previous_year");
  ok("Leap year: 2028-02-29 has no counterpart in 2029", Number.isNaN(j29.map(z("2028-02-29T11:00:00Z"))));
  equal("Leap year: 2028-02-28 maps to 2029-02-28", j29.map(z("2028-02-28T11:00:00Z")), z("2029-02-28T11:00:00Z"));
  const j28 = ff({ range: "year", start: "2028-01-01" }, later, "previous_year");
  equal("Leap year: 2027-03-01 maps to 2028-03-01 (2028-02-29 without comparison)", j28.map(z("2027-03-01T11:00:00Z")), z("2028-03-01T11:00:00Z"));
  const m28 = ff({ range: "month", start: "2028-02-01" }, later, "previous_year");
  ok("February 2028 against previous year: comparison 2027-02-01 to 2027-03-01, 2027-02-28 maps to 2028-02-28", m28.gStart === z("2027-01-31T23:00:00Z") && m28.gEnd === z("2027-02-28T23:00:00Z") && m28.map(z("2027-02-28T11:00:00Z")) === z("2028-02-28T11:00:00Z"));
  // Time change: same wall-clock time (the distance is 23 or 25 hours)
  const fr = ff({ range: "day", start: "2026-03-29" }, later, "previous_day");
  equal("Spring: 03-28 01:00 maps to 03-29 01:00 (before the change, 24 h)", fr.map(z("2026-03-28T00:00:00Z")), z("2026-03-29T00:00:00Z"));
  equal("Spring: 03-28 04:00 maps to 03-29 04:00 summer time (23 h)", fr.map(z("2026-03-28T03:00:00Z")), z("2026-03-29T02:00:00Z"));
  ok("Spring: 03-28 02:30 (hour missing on 03-29) lands in the change hour, not in the previous or next day", (() => { const a = fr.map(z("2026-03-28T01:30:00Z")); return a >= z("2026-03-29T00:00:00Z") && a <= z("2026-03-29T01:30:00Z"); })());
  const he = ff({ range: "day", start: "2026-10-25" }, later, "previous_day");
  equal("Autumn: 10-24 12:00 summer time maps to 10-25 12:00 winter time (25 h)", he.map(z("2026-10-24T10:00:00Z")), z("2026-10-25T11:00:00Z"));
  equal("Autumn: 10-24 01:00 maps to 10-25 01:00 (before the change, 24 h)", he.map(z("2026-10-23T23:00:00Z")), z("2026-10-24T23:00:00Z"));
  const afterAutumn = ff({ range: "day", start: "2026-10-26" }, later, "previous_day");
  equal("Day after the autumn change: 10-25 23:00 winter time maps to 10-26 23:00", afterAutumn.map(z("2026-10-25T22:00:00Z")), z("2026-10-26T22:00:00Z"));
  const wo = ff({ range: "week", start: "2026-03-30" }, later, "previous_week");
  equal("Previous week across the spring change: Wed 03-25 12:00 winter time maps to Wed 04-01 12:00 summer time", wo.map(z("2026-03-25T11:00:00Z")), z("2026-04-01T10:00:00Z"));
  // Other time zone of the installation
  setWindowTimezone("America/New_York");
  const ny = ff({ range: "day", start: "2026-11-01" }, later, "previous_day");
  equal("New York (change 2026-11-01): 10-31 12:00 EDT maps to 11-01 12:00 EST", ny.map(z("2026-10-31T16:00:00Z")), z("2026-11-01T17:00:00Z"));
  setWindowTimezone("Europe/Berlin");
}

console.log("\nFitting comparison for the time range (at least as long as the period)");
ok("1, 6, 24 h and day: from previous day", ["1h", "6h", "24h", "day"].every((x) => minComparison({ range: x }) === "previous_day"));
ok("7 days and week: from previous week", minComparison({ range: "7d" }) === "previous_week" && minComparison({ range: "week" }) === "previous_week");
ok("30 days and month: from previous month", minComparison({ range: "30d" }) === "previous_month" && minComparison({ range: "month" }) === "previous_month");
ok("365 days and year: previous year only", minComparison({ range: "365d" }) === "previous_year" && matchingComparisons({ range: "year" }).join() === "previous_year");
ok("Month offers previous month and previous year", matchingComparisons({ range: "month" }).join() === "previous_month,previous_year");
ok("Day offers all four", matchingComparisons({ range: "day" }).length === 4);
ok("free by days: 1 day previous day, 5 days previous week, 20 days previous month, 60 days previous year",
  minComparison({ range: "free", start: "2026-11-05", end: "2026-11-05" }) === "previous_day" && minComparison({ range: "free", start: "2026-11-01", end: "2026-11-05" }) === "previous_week"
  && minComparison({ range: "free", start: "2026-11-01", end: "2026-11-20" }) === "previous_month" && minComparison({ range: "free", start: "2026-09-01", end: "2026-10-30" }) === "previous_year");
ok("free across the time change: 7 days stay previous week", minComparison({ range: "free", start: "2026-10-22", end: "2026-10-28" }) === "previous_week");
ok("Month with previous day chosen: effective previous month, marked as raised", (() => { const f = ff({ range: "month" }, j, "previous_day"); return f.comparison === "previous_month" && f.raised && f.comparisonChosen === "previous_day"; })());
ok("24 h with previous week: stays previous week, not raised", (() => { const f = ff({ range: "24h" }, j, "previous_week"); return f.comparison === "previous_week" && !f.raised; })());
ok("matchingComparison never lifts off", matchingComparison({ range: "day" }, "previous_year") === "previous_year" && matchingComparison({ range: "week" }, "previous_day") === "previous_week");

console.log("\nComparison at the same resolution, raw values older than retention: hourly metrics");
ok("Day against previous day: raw values", comparisonLevel("raw", j - 2 * 86400e3, j) === "raw");
ok("Day against previous year: raw values no longer exist, hourly metrics", comparisonLevel("raw", j - 366 * 86400e3, j) === "hour");
ok("Metrics stay at their resolution", comparisonLevel("day", j - 800 * 86400e3, j) === "day" && comparisonLevel("hour", j - 400 * 86400e3, j) === "hour");

console.log("\nArrows forward/back");
ok("Month back: November", browse({ range: "month" }, j, -1) === "2026-11-01");
ok("Month forward in the running period: not possible", browse({ range: "month" }, j, 1) === null);
ok("November forward: running month again (empty)", browse({ range: "month", start: "2026-11-01" }, j, 1) === "");
ok("Week back: Monday of the previous week", browse({ range: "week" }, j, -1) === "2026-11-23");
ok("Year back twice: 2024", browse({ range: "year", start: browse({ range: "year" }, j, -1) }, j, -1) === "2024-01-01");
ok("Day back: yesterday", browse({ range: "day" }, j, -1) === "2026-11-30");
ok("Sliding periods have no arrows", browse({ range: "30d" }, j, -1) === null);
ok("Date as text in Berlin time (23:30 UTC is already the next day)", dateText(z("2026-11-30T23:30:00Z")) === "2026-12-01");

console.log("\nBars: grid fitting the period, sections in Berlin time");
{
  const now = z("2026-12-01T10:00:00Z"), sp = (w) => { const f = ff(w, now); return (f.calendar ? shift(f.start, f.calendar, 1) : f.axisEnd) - f.start; };
  ok("Grid automatic: 24 h and day per hour, week and month per day, year and 365 days per month",
    intervalFor(sp({ range: "24h" })) === "hour" && intervalFor(sp({ range: "day" })) === "hour" && intervalFor(sp({ range: "week" })) === "day"
    && intervalFor(sp({ range: "month" })) === "day" && intervalFor(sp({ range: "30d" })) === "day" && intervalFor(sp({ range: "year" })) === "month"
    && intervalFor(sp({ range: "365d" })) === "month" && intervalFor(3 * 365 * 86400e3) === "year");
  const autumnDay = startOfDay(z("2026-10-25T12:00:00Z"));
  ok("Grid day: section on the autumn change day has 25 hours, bar in the middle", intervalEnd(autumnDay, "day") - autumnDay === 25 * 3600e3 && intervalMiddle(autumnDay, "day") === autumnDay + 12.5 * 3600e3);
  equal("Grid week: starts Monday 0:00 Berlin", intervalStart(z("2026-12-03T12:00:00Z"), "week"), z("2026-11-29T23:00:00Z"));
  equal("Grid month: December ends on January 1 0:00 Berlin", intervalEnd(intervalStart(z("2026-12-15T12:00:00Z"), "month"), "month"), z("2026-12-31T23:00:00Z"));
  equal("Grid year: starts January 1 0:00 Berlin", intervalStart(z("2026-06-15T12:00:00Z"), "year"), z("2025-12-31T23:00:00Z"));
  equal("Grid hour: full hour", intervalStart(z("2026-12-01T10:42:13Z"), "hour"), z("2026-12-01T10:00:00Z"));
  // Comparison previous month: daily bars of the previous month sit over the same day of the month (same calendar position)
  const fm = ff({ range: "month" }, now, "previous_month"), nov5 = fromDate("2026-11-05");
  ok("Previous month: bar of November 5 sits at December 5", intervalMiddle(fm.map(nov5), "day") === intervalMiddle(fromDate("2026-12-05"), "day"));
  const fj = ff({ range: "year" }, now, "previous_year");
  ok("Previous year: month bar March 2025 sits at March 2026", intervalMiddle(fj.map(fromDate("2025-03-01")), "month") === intervalMiddle(fromDate("2026-03-01"), "month"));
}

console.log("\nTime zone of the installation (METR_TIMEZONE from /api/info)");
setWindowTimezone("America/New_York");
equal("New York: day starts 0:00 local time = 05:00 UTC (winter time)", startOfDay(z("2026-12-01T12:00:00Z")), z("2026-12-01T05:00:00Z"));
equal("New York: 03:00 UTC still belongs to the previous day", startOfDay(z("2026-12-01T03:00:00Z")), z("2026-11-30T05:00:00Z"));
setWindowTimezone("Keine/Zone");
equal("invalid time zone: previous one stays", startOfDay(z("2026-12-01T12:00:00Z")), z("2026-12-01T05:00:00Z"));
setWindowTimezone("Europe/Berlin");
equal("back to Berlin", startOfDay(z("2026-12-01T11:00:00Z")), z("2026-11-30T23:00:00Z"));

console.log(`\n${n - failed} passed, ${failed} failed`);
process.exit(failed ? 1 : 0);
