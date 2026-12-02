import type { Selection, Series, TopicEntry } from "./types";
import { mqttMatches } from "./pattern";

/** Filter of the Topics page. It applies to the whole session (browser tab) and survives page changes. */
export interface TopicFilter {
  text: string;                       // several words: all must occur in the topic path
  valuesOnly: boolean;                  // hide plain text
  rec: "all" | "yes" | "no";       // only recorded / only not recorded
  activeMs: number;                    // 0 = any, otherwise: message within the last x milliseconds
  source: string;                     // first level of the tree, empty = all
}
export const EMPTY_FILTER: TopicFilter = { text: "", valuesOnly: false, rec: "all", activeMs: 0, source: "" };
export const ACTIVE_LEVELS = [{ ms: 5 * 60e3, label: "5 min" }, { ms: 3600e3, label: "1 h" }, { ms: 24 * 3600e3, label: "24 h" }] as const;
export const filterActive = (f: TopicFilter) => f.text.trim() !== "" || f.valuesOnly || f.rec !== "all" || f.activeMs > 0 || f.source !== "";

const KEY = "mqttstat.topicfilter.v1";
export const loadFilter = (): TopicFilter => {
  try {
    const x = JSON.parse(sessionStorage.getItem(KEY) ?? "{}") as Partial<TopicFilter>;
    return {
      text: typeof x.text === "string" ? x.text : "", valuesOnly: x.valuesOnly === true,
      rec: x.rec === "yes" || x.rec === "no" ? x.rec : "all",
      activeMs: ACTIVE_LEVELS.some((a) => a.ms === x.activeMs) ? (x.activeMs as number) : 0,
      source: typeof x.source === "string" ? x.source : "",
    };
  } catch { return EMPTY_FILTER; }
};
export const saveFilter = (f: TopicFilter) => { try { sessionStorage.setItem(KEY, JSON.stringify(f)); } catch { /* ok */ } };

/** Does anything record this topic or one of its fields (single selection or pattern)? */
export function recordedSet(seriesList: Series[], selection: Selection[], topics: TopicEntry[]): Set<string> {
  const active = new Set(seriesList.filter((r) => !r.ended).map((r) => r.broker + "\u0000" + r.topic));
  const pattern = selection.filter((a) => a.active && /[+#]/.test(a.pattern));
  const out = new Set<string>();
  for (const t of topics) if (active.has(t.broker + "\u0000" + t.topic) || pattern.some((a) => a.broker === t.broker && mqttMatches(a.pattern, t.topic))) out.add(t.broker + "\u0000" + t.topic);
  return out;
}

export function topicMatches(t: TopicEntry, f: TopicFilter, recorded: boolean, now: number): boolean {
  const path = [t.path ?? t.topic, t.name ?? ""].join(" ").toLowerCase();   // Home Assistant: also area and display name
  for (const w of f.text.toLowerCase().split(/\s+/)) if (w && !path.includes(w)) return false;
  if (f.source && (t.path ?? t.topic).split("/")[0] !== f.source) return false;
  if (f.valuesOnly && t.type === "text") return false;
  if (f.rec === "yes" && !recorded) return false;
  if (f.rec === "no" && recorded) return false;
  if (f.activeMs > 0 && now - t.time > f.activeMs) return false;
  return true;
}
