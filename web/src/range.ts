import type { Range } from "./types";
import { T } from "./i18n";

/** Order by length: every rolling range sits next to its calendar counterpart ("day" right after "24 h"). */
// day: calendar day from 0:00 in the installation time zone; week: calendar week from Monday; free: from–to via date picker.
// The getter reads the label on every render (language change without reload).
const z = (id: string): Range => ({ id, get label() { return T.range.names[id] ?? id; } });
export const RANGES: Range[] = ["1h", "6h", "24h", "day", "7d", "week", "30d", "month", "365d", "year", "free"].map(z);
export { windowFor, startOfDay, isRange, COMPARISONS, type Comparison, type Choice } from "./window";
